from __future__ import annotations

import argparse
import hashlib
import json
import logging
import zipfile
from pathlib import Path

import pytest

from launcher.app import StartupRunner, finish_launcher_update
from launcher.fsutil import sha256_file
from launcher.engines import EngineError
from launcher.paths import LauncherPaths
from launcher.state import LauncherState


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_app_zip(path: Path, version: str) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("server.py", f"print('server {version}')\n")
        zf.writestr("frontend/index.html", f"<html>{version}</html>")
        zf.writestr("cortes/__init__.py", f"__version__ = '{version}'\n")
        zf.writestr("cortes/bootstrap.py", "print('bootstrap')\n")


def _setup(tmp_path: Path, monkeypatch) -> tuple[LauncherPaths, LauncherState]:
    base = tmp_path / "install"
    env = {
        "CORTES_INSTALL_DIR": base,
        "CORTES_DATA_DIR": tmp_path / "data",
        "CORTES_ENGINES_DIR": base / "engines",
        "CORTES_MODELS_DIR": base / "models",
        "CORTES_STATE_DIR": base / "state",
        "CORTES_CACHE_DIR": base / "cache",
        "CORTES_LOGS_DIR": base / "logs",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, str(value))
    paths = LauncherPaths.from_env()
    paths.ensure()
    old = paths.app_root / "0.1.0"
    _write_app_zip(old.with_suffix(".zip.tmp"), "0.1.0")
    with zipfile.ZipFile(old.with_suffix(".zip.tmp")) as zf:
        zf.extractall(old)
    old.with_suffix(".zip.tmp").unlink()
    state = LauncherState(installed_version="0.1.0", last_good_version="0.1.0")
    state.save(paths.state_file)
    return paths, state


def _args(manifest_url: str) -> argparse.Namespace:
    return argparse.Namespace(
        manifest_url=manifest_url,
        no_update=False,
        no_ytdlp_update=True,
        no_browser=True,
        no_ui=True,
        no_tray=True,
        verbose=False,
    )


def test_prepare_skips_all_updates_while_existing_server_busy(tmp_path: Path, monkeypatch) -> None:
    paths, state = _setup(tmp_path, monkeypatch)
    state.server_url = "http://127.0.0.1:8123"
    state.control_token = "tok"
    state.save(paths.state_file)
    monkeypatch.setattr(
        "launcher.app.get_health",
        lambda url, timeout=1.5: {"ok": True, "service": "cortes-turbo", "busy": True, "version": "0.1.0"},
    )

    def boom(*args, **kwargs):
        raise AssertionError("não deve buscar manifesto durante job ativo")

    monkeypatch.setattr("launcher.app.fetch_update_manifest", boom)
    runner = StartupRunner(paths, _args("http://example.test/update.json"), logging.getLogger("test.startup"), lambda *a: None, lambda *a: None)
    result = runner.prepare()
    assert result.attached_url == "http://127.0.0.1:8123"
    assert result.context is None
    assert not result.exited_for_update
    loaded = LauncherState.load(paths.state_file)
    assert loaded.server_url == "http://127.0.0.1:8123"
    assert loaded.installed_version == "0.1.0"


def test_prepare_rolls_back_app_when_engine_provision_fails(tmp_path: Path, monkeypatch, serve_dir) -> None:
    paths, state = _setup(tmp_path, monkeypatch)
    remote = tmp_path / "remote"
    remote.mkdir()
    app_zip = remote / "app.zip"
    _write_app_zip(app_zip, "0.2.0")
    manifest = {
        "schema": 1,
        "version": "0.2.0",
        "min_launcher": "0.1.0",
        "app": {
            "url": "app.zip",
            "sha256": _sha(app_zip.read_bytes()),
            "size": app_zip.stat().st_size,
        },
    }
    (remote / "update.json").write_text(json.dumps(manifest), encoding="utf-8")
    base, _httpd = serve_dir(remote)

    runner = StartupRunner(paths, _args(base + "/update.json"), logging.getLogger("test.startup"), lambda *a: None, lambda *a: None)
    monkeypatch.setattr(runner, "_ensure_runtime", lambda engines, m: tmp_path / "python.exe")
    monkeypatch.setattr(runner, "_ensure_ytdlp", lambda engines, m: tmp_path / "yt-dlp.exe")

    def fail_ffmpeg(engines, m):
        # App novo já foi ativado neste ponto.
        assert LauncherState.load(paths.state_file).installed_version == "0.2.0"
        raise EngineError("falha simulada no FFmpeg")

    monkeypatch.setattr(runner, "_ensure_ffmpeg", fail_ffmpeg)
    with pytest.raises(EngineError):
        runner.prepare()

    loaded = LauncherState.load(paths.state_file)
    assert loaded.installed_version == "0.1.0"
    assert loaded.last_good_version == "0.1.0"
    assert loaded.previous_version == ""
    assert (paths.app_root / "0.1.0" / "server.py").is_file()
    assert (paths.app_root / "0.2.0" / "server.py").is_file()


def _serve_new_manifest(tmp_path: Path, serve_dir, version: str = "0.2.0") -> str:
    remote = tmp_path / "remote"
    remote.mkdir()
    app_zip = remote / "app.zip"
    _write_app_zip(app_zip, version)
    manifest = {
        "schema": 1,
        "version": version,
        "min_launcher": "0.1.0",
        "app": {"url": "app.zip", "sha256": _sha(app_zip.read_bytes()), "size": app_zip.stat().st_size},
    }
    (remote / "update.json").write_text(json.dumps(manifest), encoding="utf-8")
    base, _ = serve_dir(remote)
    return base + "/update.json"


def _engine_stubs(monkeypatch, runner, tmp_path: Path, *, ffmpeg_fail: bool = False) -> None:
    monkeypatch.setattr(runner, "_ensure_runtime", lambda engines, m: tmp_path / "python.exe")
    monkeypatch.setattr(runner, "_ensure_ytdlp", lambda engines, m: tmp_path / "yt-dlp.exe")
    if ffmpeg_fail:

        def fail(engines, m):
            raise EngineError("falha simulada no FFmpeg")

        monkeypatch.setattr(runner, "_ensure_ffmpeg", fail)
    else:
        ff = tmp_path / "ffmpeg.exe"
        fp = tmp_path / "ffprobe.exe"
        monkeypatch.setattr(runner, "_ensure_ffmpeg", lambda engines, m: (ff, fp))
    monkeypatch.setattr(runner, "_ensure_whisper", lambda *a, **k: None)


def test_prepare_adopts_busy_server_and_rolls_back_activated_app(tmp_path: Path, monkeypatch, serve_dir) -> None:
    paths, state = _setup(tmp_path, monkeypatch)
    state.server_url = "http://127.0.0.1:8123"
    state.save(paths.state_file)
    manifest_url = _serve_new_manifest(tmp_path, serve_dir)

    calls = {"n": 0}

    def health(url, timeout=1.5):
        calls["n"] += 1
        return {"ok": True, "service": "cortes-turbo", "busy": calls["n"] >= 2, "version": "0.1.0"}

    monkeypatch.setattr("launcher.app.get_health", health)
    runner = StartupRunner(paths, _args(manifest_url), logging.getLogger("test.startup"), lambda *a: None, lambda *a: None)
    _engine_stubs(monkeypatch, runner, tmp_path)

    result = runner.prepare()
    assert result.attached_url == ""
    context = result.context
    assert context is not None
    assert context.adopted is True
    assert context.controller is None
    assert context.server_url == "http://127.0.0.1:8123"
    assert context.version == "0.1.0"
    loaded = LauncherState.load(paths.state_file)
    assert loaded.installed_version == "0.1.0"
    assert loaded.previous_version == ""
    assert loaded.server_url == "http://127.0.0.1:8123"


def test_prepare_skips_ytdlp_update_and_browser_in_fixture(tmp_path: Path, monkeypatch, serve_dir) -> None:
    paths, state = _setup(tmp_path, monkeypatch)
    manifest_url = _serve_new_manifest(tmp_path, serve_dir)

    opened: list[str] = []
    monkeypatch.setattr("launcher.process.open_browser", lambda url: opened.append(url))
    monkeypatch.setattr("launcher.app.get_health", lambda url, timeout=1.5: None)
    runner = StartupRunner(paths, _args(manifest_url), logging.getLogger("test.startup"), lambda *a: None, lambda *a: None)
    _engine_stubs(monkeypatch, runner, tmp_path)

    class FakeProc:
        pid = 4321

        def poll(self):
            return None

    class FakeServer:
        def __init__(self, *a, **k):
            self.proc = None
            self.base_url = ""
            self.started_args = None

        def start(self, **kwargs):
            self.started_args = kwargs
            self.proc = FakeProc()
            self.base_url = "http://127.0.0.1:8123"
            return self.base_url

        def wait_ready(self, timeout=75.0):
            return {"ok": True, "service": "cortes-turbo", "busy": False, "version": "0.2.0"}

        def stop_running(self):
            self.proc = None

    monkeypatch.setattr("launcher.app.ServerProcess", FakeServer)
    result = runner.prepare()
    assert result.context is not None
    assert result.context.adopted is False
    assert result.context.version == "0.2.0"
    assert result.context.server_url == "http://127.0.0.1:8123"
    assert result.context.app_dir == paths.app_root / "0.2.0"
    assert result.context.controller.started_args["app_dir"] == paths.app_root / "0.2.0"
    assert opened == []
    loaded = LauncherState.load(paths.state_file)
    assert loaded.installed_version == "0.2.0"
    assert loaded.last_good_version == "0.2.0"
    assert loaded.server_url == "http://127.0.0.1:8123"
    assert loaded.server_pid == 4321


def test_prepare_rolls_back_to_previous_app_when_new_server_fails(tmp_path: Path, monkeypatch, serve_dir) -> None:
    paths, state = _setup(tmp_path, monkeypatch)
    manifest_url = _serve_new_manifest(tmp_path, serve_dir)
    monkeypatch.setattr("launcher.app.get_health", lambda url, timeout=1.5: None)
    runner = StartupRunner(paths, _args(manifest_url), logging.getLogger("test.startup"), lambda *a: None, lambda *a: None)
    _engine_stubs(monkeypatch, runner, tmp_path)

    started: list[dict] = []

    class FakeProc:
        pid = 5000 + len(started)

        def poll(self):
            return None

    class FakeServer:
        def __init__(self, *a, **k):
            self.proc = None
            self.base_url = ""

        def start(self, **kwargs):
            started.append(kwargs)
            self.proc = FakeProc()
            self.base_url = f"http://127.0.0.1:{7000 + len(started)}"
            return self.base_url

        def wait_ready(self, timeout=75.0):
            if len(started) == 1:
                from launcher.process import ServerStartError

                raise ServerStartError("nova versão não subiu")
            return {"ok": True, "service": "cortes-turbo", "busy": False, "version": "0.1.0"}

        def stop_running(self):
            self.proc = None

    monkeypatch.setattr("launcher.app.ServerProcess", FakeServer)
    result = runner.prepare()
    context = result.context
    assert context is not None
    assert context.version == "0.1.0"
    assert context.app_dir == paths.app_root / "0.1.0"
    assert context.server_url == "http://127.0.0.1:7002"
    assert [item["app_dir"].name for item in started] == ["0.2.0", "0.1.0"]
    loaded = LauncherState.load(paths.state_file)
    assert loaded.installed_version == "0.1.0"
    assert loaded.last_good_version == "0.1.0"
    assert loaded.server_url == "http://127.0.0.1:7002"


def test_prepare_raises_when_new_server_and_rollback_both_fail(tmp_path: Path, monkeypatch, serve_dir) -> None:
    from launcher.process import ServerStartError

    paths, _state = _setup(tmp_path, monkeypatch)
    manifest_url = _serve_new_manifest(tmp_path, serve_dir)
    monkeypatch.setattr("launcher.app.get_health", lambda url, timeout=1.5: None)
    runner = StartupRunner(paths, _args(manifest_url), logging.getLogger("test.startup"), lambda *a: None, lambda *a: None)
    _engine_stubs(monkeypatch, runner, tmp_path)

    class FakeProc:
        pid = 6000

        def poll(self):
            return None

    class FailingServer:
        def __init__(self, *a, **k):
            self.proc = None
            self.base_url = "http://127.0.0.1:7000"

        def start(self, **kwargs):
            self.proc = FakeProc()
            return self.base_url

        def wait_ready(self, timeout=75.0):
            raise ServerStartError("startup falhou")

        def stop_running(self):
            self.proc = None

    monkeypatch.setattr("launcher.app.ServerProcess", FailingServer)
    with pytest.raises(ServerStartError):
        runner.prepare()
    loaded = LauncherState.load(paths.state_file)
    assert loaded.installed_version == "0.1.0"
    assert loaded.last_good_version == "0.1.0"


def _reset_launcher_logger() -> None:
    logger = logging.getLogger("cortes.launcher")
    for h in list(logger.handlers):
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass


def test_finish_launcher_update_rejects_invalid_target(tmp_path: Path, monkeypatch) -> None:
    _reset_launcher_logger()
    install = tmp_path / "install"
    data = tmp_path / "data"
    for k, v in {
        "CORTES_INSTALL_DIR": install,
        "CORTES_DATA_DIR": data,
        "CORTES_ENGINES_DIR": install / "engines",
        "CORTES_MODELS_DIR": install / "models",
        "CORTES_STATE_DIR": install / "state",
        "CORTES_CACHE_DIR": install / "cache",
        "CORTES_LOGS_DIR": install / "logs",
    }.items():
        monkeypatch.setenv(k, str(v))
    paths = LauncherPaths.from_env()
    paths.ensure()

    source = tmp_path / "CortesTURBO.update.exe"
    source.write_bytes(b"novo-binario")
    target = tmp_path / "fora-do-lugar.exe"
    target.write_bytes(b"original")

    rc = finish_launcher_update(
        0,
        target,
        [],
        expected_sha256=sha256_file(source),
        canonical_target=paths.launcher_exe,
        source_exe=source,
    )
    assert rc != 0
    assert target.read_bytes() == b"original"
    assert not target.with_name(target.name + ".new").exists()
    log = (paths.logs_dir / "launcher.log").read_text(encoding="utf-8", errors="replace")
    assert "alvo não canônico" in log.lower() or "alvo nao canonico" in log.lower()


def test_finish_launcher_update_rejects_hash_mismatch(tmp_path: Path, monkeypatch) -> None:
    _reset_launcher_logger()
    install = tmp_path / "install"
    data = tmp_path / "data"
    for k, v in {
        "CORTES_INSTALL_DIR": install,
        "CORTES_DATA_DIR": data,
        "CORTES_ENGINES_DIR": install / "engines",
        "CORTES_MODELS_DIR": install / "models",
        "CORTES_STATE_DIR": install / "state",
        "CORTES_CACHE_DIR": install / "cache",
        "CORTES_LOGS_DIR": install / "logs",
    }.items():
        monkeypatch.setenv(k, str(v))
    paths = LauncherPaths.from_env()
    paths.ensure()

    source = tmp_path / "CortesTURBO.update.exe"
    source.write_bytes(b"novo-binario")
    target = paths.launcher_exe
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"original")

    rc = finish_launcher_update(
        0,
        target,
        [],
        expected_sha256="0" * 64,
        canonical_target=paths.launcher_exe,
        source_exe=source,
    )
    assert rc != 0
    assert target.read_bytes() == b"original"
    log = (paths.logs_dir / "launcher.log").read_text(encoding="utf-8", errors="replace")
    assert "sha-256 divergente" in log.lower() or "sha256 divergente" in log.lower()


def test_finish_launcher_update_applies_valid_hash_to_canonical_target(tmp_path: Path, monkeypatch) -> None:
    _reset_launcher_logger()
    install = tmp_path / "install"
    data = tmp_path / "data"
    for k, v in {
        "CORTES_INSTALL_DIR": install,
        "CORTES_DATA_DIR": data,
        "CORTES_ENGINES_DIR": install / "engines",
        "CORTES_MODELS_DIR": install / "models",
        "CORTES_STATE_DIR": install / "state",
        "CORTES_CACHE_DIR": install / "cache",
        "CORTES_LOGS_DIR": install / "logs",
    }.items():
        monkeypatch.setenv(k, str(v))
    paths = LauncherPaths.from_env()
    paths.ensure()

    source = tmp_path / "CortesTURBO.update.exe"
    source.write_bytes(b"novo-binario")
    target = paths.launcher_exe
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"original")

    # Evita reabrir processo real no teste.
    popen_calls = []
    monkeypatch.setattr("launcher.app.subprocess.Popen", lambda *a, **k: popen_calls.append((a, k)) or type("P", (), {"pid": 1})())

    rc = finish_launcher_update(
        0,
        target,
        ["--no-ui"],
        expected_sha256=sha256_file(source),
        canonical_target=paths.launcher_exe,
        source_exe=source,
    )
    assert rc == 0
    assert target.read_bytes() == b"novo-binario"
    assert not target.with_name(target.name + ".new").exists()
    assert popen_calls
    cmd = popen_calls[0][0][0]
    assert str(target) == cmd[0]
    assert cmd[1:] == ["--no-ui"]

def test_finish_launcher_update_rejects_missing_or_bad_hash_format(tmp_path: Path, monkeypatch) -> None:
    _reset_launcher_logger()
    install = tmp_path / "install"
    data = tmp_path / "data"
    for k, v in {
        "CORTES_INSTALL_DIR": install,
        "CORTES_DATA_DIR": data,
        "CORTES_ENGINES_DIR": install / "engines",
        "CORTES_MODELS_DIR": install / "models",
        "CORTES_STATE_DIR": install / "state",
        "CORTES_CACHE_DIR": install / "cache",
        "CORTES_LOGS_DIR": install / "logs",
    }.items():
        monkeypatch.setenv(k, str(v))
    paths = LauncherPaths.from_env()
    paths.ensure()

    source = tmp_path / "CortesTURBO.update.exe"
    source.write_bytes(b"novo-binario")
    target = paths.launcher_exe
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"original")

    # hash ausente/curto/inválido
    for bad in ("", "abc", "z" * 64, "g" * 64):
        rc = finish_launcher_update(
            0, target, [], expected_sha256=bad,
            canonical_target=paths.launcher_exe, source_exe=source,
        )
        assert rc != 0
        assert target.read_bytes() == b"original"

    # source ausente
    rc = finish_launcher_update(
        0, target, [], expected_sha256=sha256_file(source),
        canonical_target=paths.launcher_exe, source_exe=tmp_path / "missing.exe",
    )
    assert rc != 0
    assert target.read_bytes() == b"original"

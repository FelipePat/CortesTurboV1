from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import zipfile
from pathlib import Path

import pytest

from launcher.engines import EngineError, EngineLocations, EngineManager
from launcher.paths import LauncherPaths
from launcher.state import LauncherState


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_paths(tmp_path: Path, monkeypatch) -> LauncherPaths:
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
    return paths


def _asset(base: str, filename: str, path: Path) -> dict:
    data = path.read_bytes()
    return {"url": f"{base}/{filename}", "sha256": _sha(data), "size": len(data)}


def test_ensure_ffmpeg_installs_and_cleans_old_version(tmp_path: Path, monkeypatch, serve_dir) -> None:
    paths = _make_paths(tmp_path, monkeypatch)
    state = LauncherState.load(paths.state_file)
    remote = tmp_path / "remote"
    remote.mkdir()
    base, httpd = serve_dir(remote)
    suffix = ".exe" if os.name == "nt" else ""

    def make_ffmpeg_zip(name: str, version: str) -> Path:
        p = remote / name
        with zipfile.ZipFile(p, "w") as zf:
            inner = f"ffmpeg-{version}/bin"
            zf.writestr(f"{inner}/ffmpeg{suffix}", f"ffmpeg-{version}".encode())
            zf.writestr(f"{inner}/ffprobe{suffix}", f"ffprobe-{version}".encode())
            zf.writestr(f"ffmpeg-{version}/LICENSE", "license")
        return p

    zip1 = make_ffmpeg_zip("ffmpeg-9.1.zip", "9.1")
    spec1 = {"version": "9.1", **_asset(base, zip1.name, zip1)}
    statuses: list[str] = []
    engine = EngineManager(paths, state, logger=logging.getLogger("test.engines"), status_cb=statuses.append)
    ffmpeg, ffprobe = engine.ensure_ffmpeg(spec1)
    assert ffmpeg.is_file() and ffprobe.is_file()
    assert ffmpeg.read_bytes() == b"ffmpeg-9.1"
    assert state.ffmpeg_version == "9.1"
    assert (paths.engines_root / "ffmpeg" / "9.1" / ".ready").read_text(encoding="utf-8").strip() == spec1["sha256"]
    assert statuses
    req_count = len(httpd.request_log)
    assert engine.ensure_ffmpeg(spec1) == (ffmpeg, ffprobe)
    assert len(httpd.request_log) == req_count

    zip2 = make_ffmpeg_zip("ffmpeg-9.2.zip", "9.2")
    spec2 = {"version": "9.2", **_asset(base, zip2.name, zip2)}
    ffmpeg2, _ = engine.ensure_ffmpeg(spec2)
    assert ffmpeg2.is_file() and state.ffmpeg_version == "9.2"
    assert not (paths.engines_root / "ffmpeg" / "9.1").exists()
    assert (paths.engines_root / "ffmpeg" / "9.2").is_dir()


def test_ensure_ytdlp_and_update_latest_with_fallback(tmp_path: Path, monkeypatch, serve_dir) -> None:
    paths = _make_paths(tmp_path, monkeypatch)
    state = LauncherState.load(paths.state_file)
    remote = tmp_path / "remote"
    remote.mkdir()
    base, httpd = serve_dir(remote)
    engine = EngineManager(paths, state, logger=logging.getLogger("test.engines"))
    binary_name = engine._ytdlp_binary_name()

    initial = remote / "yt-dlp-initial.bin"
    initial.write_bytes(b"yt-dlp-initial")
    spec = {"version": "2026.12.6", **_asset(base, initial.name, initial)}
    installed = engine.ensure_ytdlp(spec)
    assert installed == paths.engines_root / "yt-dlp" / "2026.12.6" / binary_name
    assert installed.read_bytes() == b"yt-dlp-initial"
    assert state.ytdlp_version == "2026.12.6"

    new_bytes = b"yt-dlp-new-release"
    new_sha = _sha(new_bytes)
    (remote / "yt-dlp-new.bin").write_bytes(new_bytes)
    (remote / "SHA2-256SUMS").write_text(f"{'0' * 64}  outro.exe\n{new_sha}  {binary_name}\n", encoding="utf-8")
    release = {
        "tag_name": "2026.12.12",
        "assets": [
            {"name": binary_name, "browser_download_url": f"{base}/yt-dlp-new.bin", "size": len(new_bytes)},
            {"name": "SHA2-256SUMS", "browser_download_url": f"{base}/SHA2-256SUMS"},
        ],
    }
    (remote / "release.json").write_text(json.dumps(release), encoding="utf-8")

    updated = engine.update_ytdlp_latest(api_url=f"{base}/release.json")
    assert updated is not None
    assert updated == paths.engines_root / "yt-dlp" / "2026.12.12" / binary_name
    assert updated.read_bytes() == new_bytes
    assert state.ytdlp_version == "2026.12.12"
    assert not (paths.engines_root / "yt-dlp" / "2026.12.6").exists()

    req_count = len(httpd.request_log)
    same = engine.update_ytdlp_latest(api_url=f"{base}/release.json")
    assert same == updated
    new_requests = httpd.request_log[req_count:]
    assert all(r["path"] != f"/{binary_name}" and r["path"] != "/yt-dlp-new.bin" for r in new_requests)
    assert all(r["path"] != "/SHA2-256SUMS" for r in new_requests)

    # Falha de rede/API mantém a versão já instalada.
    fallback = engine.update_ytdlp_latest(api_url=f"{base}/nao-existe.json")
    assert fallback == updated
    assert state.ytdlp_version == "2026.12.12"

    empty_state = LauncherState()
    empty_engine = EngineManager(paths, empty_state, logger=logging.getLogger("test.engines"))
    with pytest.raises(EngineError):
        empty_engine.update_ytdlp_latest(api_url=f"{base}/nao-existe.json")


def test_ensure_runtime_extracts_validates_and_switches(tmp_path: Path, monkeypatch, serve_dir) -> None:
    paths = _make_paths(tmp_path, monkeypatch)
    state = LauncherState.load(paths.state_file)
    remote = tmp_path / "remote"
    remote.mkdir()
    base, _ = serve_dir(remote)
    calls: list[tuple[list[str], dict]] = []

    def fake_run(cmd, **kwargs):
        calls.append((list(cmd), kwargs))
        return subprocess.CompletedProcess(cmd, 0, stdout="Python 3.12.16\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    engine = EngineManager(paths, state, logger=logging.getLogger("test.engines"))
    suffix = ".exe" if os.name == "nt" else ""

    def make_runtime_zip(name: str, version: str) -> Path:
        p = remote / name
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr(f"python/python{suffix}", f"python-{version}".encode())
            zf.writestr("python/Lib/os.py", "# fake stdlib\n")
        return p

    zip1 = make_runtime_zip("rt1.zip", "1")
    spec1 = {"id": "rt-one", **_asset(base, zip1.name, zip1)}
    python1 = engine.ensure_runtime(spec1)
    assert python1.is_file()
    assert python1.read_bytes() == b"python-1"
    assert python1.parent.parent.name == "rt-one" or "rt-one" in python1.parts
    assert state.runtime_id == "rt-one"
    assert state.runtime_sha256 == spec1["sha256"]
    assert (paths.runtime_root / "rt-one" / ".ready").read_text(encoding="utf-8").strip() == spec1["sha256"]
    assert len(calls) == 1
    assert Path(calls[0][1]["cwd"]).name == "python"
    assert Path(calls[0][1]["cwd"]).is_relative_to(paths.staging_dir)

    assert engine.ensure_runtime(spec1) == python1
    assert len(calls) == 1

    zip2 = make_runtime_zip("rt2.zip", "2")
    spec2 = {"id": "rt-two", **_asset(base, zip2.name, zip2)}
    python2 = engine.ensure_runtime(spec2)
    assert python2.is_file() and python2.read_bytes() == b"python-2"
    assert state.runtime_id == "rt-two"
    assert not (paths.runtime_root / "rt-one").exists()
    assert (paths.runtime_root / "rt-two").is_dir()


def test_ensure_whisper_model_and_build_server_env(tmp_path: Path, monkeypatch) -> None:
    paths = _make_paths(tmp_path, monkeypatch)
    state = LauncherState.load(paths.state_file)
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    runtime_python = tmp_path / "python.exe"
    calls: list[tuple[list[str], dict]] = []

    def fake_run(cmd, **kwargs):
        calls.append((list(cmd), kwargs))
        if "download-whisper" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"ok": True, "model": "small"}) + "\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    engine = EngineManager(paths, state, logger=logging.getLogger("test.engines"))
    assert not engine.has_whisper_model("small")
    engine.ensure_whisper_model(runtime_python, app_dir, "small")
    marker = paths.models_root / "whisper" / ".ready-small"
    assert marker.is_file()
    assert len(calls) == 1
    assert calls[0][1]["cwd"] == str(app_dir)
    assert paths.models_root / "whisper" in marker.parents or marker.parent == paths.models_root / "whisper"
    engine.ensure_whisper_model(runtime_python, app_dir, "small")
    assert len(calls) == 1

    locations = EngineLocations(
        runtime_python=runtime_python,
        ffmpeg=tmp_path / "engines" / "ffmpeg" / "9.1" / "bin" / "ffmpeg.exe",
        ffprobe=tmp_path / "engines" / "ffmpeg" / "9.1" / "bin" / "ffprobe.exe",
        ytdlp=tmp_path / "engines" / "yt-dlp" / "2026.12.12" / "yt-dlp.exe",
    )
    monkeypatch.setenv("PYTHONHOME", "deve-ser-removido")
    monkeypatch.setenv("PATH", "/caminho/antigo")
    env = engine.build_server_env(app_dir, runtime_python, locations, "token-secreto")
    assert "PYTHONHOME" not in env
    assert env["PYTHONPATH"] == str(app_dir)
    assert env["CORTES_FFMPEG"] == str(locations.ffmpeg)
    assert env["CORTES_FFPROBE"] == str(locations.ffprobe)
    assert env["CORTES_YTDLP"] == str(locations.ytdlp)
    assert env["CORTES_DATA_DIR"] == str(paths.data_dir)
    assert env["CORTES_MODELS_DIR"] == str(paths.models_root)
    assert env["CORTES_CONTROL_TOKEN"] == "token-secreto"
    assert env["PYTHONUTF8"] == "1"
    path_parts = env["PATH"].split(os.pathsep)
    assert str(locations.ffmpeg.parent) in path_parts[:2]
    assert path_parts[-1] == "/caminho/antigo"

def test_find_file_is_deterministic_picks_shallowest_then_shortest(tmp_path: Path) -> None:
    from launcher.engines import _find_file
    root = tmp_path / "root"
    # candidatos em profundidades/nomes diferentes
    (root / "deep" / "nested" / "bin").mkdir(parents=True)
    (root / "bin").mkdir(parents=True)
    deep = root / "deep" / "nested" / "bin" / "tool.exe"
    shallow = root / "bin" / "tool.exe"
    deep.write_bytes(b"deep")
    shallow.write_bytes(b"shallow")

    # deve escolher o mais raso (menos partes relativas)
    assert _find_file(root, "tool.exe") == shallow

    # empate em profundidade: menor caminho string
    root2 = tmp_path / "root2"
    (root2 / "b-dir").mkdir(parents=True)
    (root2 / "a-dir").mkdir(parents=True)
    b = root2 / "b-dir" / "tool.exe"
    a = root2 / "a-dir" / "tool.exe"
    b.write_bytes(b"b")
    a.write_bytes(b"a")
    picked = _find_file(root2, "tool.exe")
    assert picked == a
    # determinismo: chamadas repetidas retornam o mesmo
    assert _find_file(root2, "tool.exe") == picked
    assert _find_file(tmp_path / "missing", "tool.exe") is None


def test_runtime_ready_marker_sha_mismatch_forces_reinstall(tmp_path: Path, monkeypatch, serve_dir) -> None:
    # monta runtime v1 instalado
    paths = _make_paths(tmp_path, monkeypatch)
    state = LauncherState.load(paths.state_file)
    remote = tmp_path / "remote"
    remote.mkdir()
    base, httpd = serve_dir(remote)

    calls: list[tuple[list[str], dict]] = []
    def fake_run(cmd, **kwargs):
        calls.append((list(cmd), kwargs))
        return subprocess.CompletedProcess(cmd, 0, stdout="Python 3.12.16\\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    engine = EngineManager(paths, state, logger=logging.getLogger("test.engines"))
    suffix = ".exe" if os.name == "nt" else ""

    def make_runtime_zip(name: str, version: str) -> Path:
        p = remote / name
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr(f"python/python{suffix}", f"python-{version}".encode())
        return p

    zip1 = make_runtime_zip("rt1.zip", "1")
    spec1 = {"id": "rt-one", **_asset(base, zip1.name, zip1)}
    p1 = engine.ensure_runtime(spec1)
    assert p1.is_file()

    # corrompe marker (.ready) para sha errado -> current_runtime_python deve recusar
    marker = paths.runtime_root / "rt-one" / ".ready"
    marker.write_text("b" * 64 + "\\n", encoding="utf-8")
    assert engine.current_runtime_python() is None

    # ensure_runtime deve reinstalar porque marker nao confere (download pode vir de cache local)
    calls_before = len(calls)
    p2 = engine.ensure_runtime(spec1)
    assert p2.is_file()
    assert marker.read_text(encoding="utf-8").strip() == spec1["sha256"]
    # reinstalou (revalidou runtime via subprocess), mesmo com download em cache
    assert len(calls) > calls_before


def test_ffmpeg_missing_ready_marker_forces_reinstall(tmp_path: Path, monkeypatch, serve_dir) -> None:
    paths = _make_paths(tmp_path, monkeypatch)
    state = LauncherState.load(paths.state_file)
    remote = tmp_path / "remote"
    remote.mkdir()
    base, httpd = serve_dir(remote)
    engine = EngineManager(paths, state, logger=logging.getLogger("test.engines"))
    suffix = ".exe" if os.name == "nt" else ""

    def make_ffmpeg_zip(name: str, version: str) -> Path:
        p = remote / name
        with zipfile.ZipFile(p, "w") as zf:
            inner = f"ffmpeg-{version}/bin"
            zf.writestr(f"{inner}/ffmpeg{suffix}", f"ffmpeg-{version}".encode())
            zf.writestr(f"{inner}/ffprobe{suffix}", f"ffprobe-{version}".encode())
        return p

    zip1 = make_ffmpeg_zip("ffmpeg-9.1.zip", "9.1")
    spec1 = {"version": "9.1", **_asset(base, zip1.name, zip1)}
    ff1, _ = engine.ensure_ffmpeg(spec1)
    assert ff1.is_file()

    # remove marker: current_ffmpeg deve recusar e ensure deve reinstalar
    marker = paths.engines_root / "ffmpeg" / "9.1" / ".ready"
    marker.unlink()
    assert engine.current_ffmpeg() is None

    ff2, _ = engine.ensure_ffmpeg(spec1)
    assert ff2.is_file()
    assert marker.read_text(encoding="utf-8").strip() == spec1["sha256"]


def test_ffmpeg_ready_sha_written_but_not_revalidated_when_state_matches(tmp_path: Path, monkeypatch, serve_dir) -> None:
    # Documenta comportamento atual: current_ffmpeg() só checa existência do .ready + versão no state.
    # Revalidação de SHA/tamanho do .ready (CA10/T30) ainda não aplicada para ffmpeg/yt-dlp.
    paths = _make_paths(tmp_path, monkeypatch)
    state = LauncherState.load(paths.state_file)
    remote = tmp_path / "remote"
    remote.mkdir()
    base, _httpd = serve_dir(remote)
    engine = EngineManager(paths, state, logger=logging.getLogger("test.engines"))
    suffix = ".exe" if os.name == "nt" else ""

    p = remote / "ffmpeg-9.1.zip"
    with zipfile.ZipFile(p, "w") as zf:
        inner = "ffmpeg-9.1/bin"
        zf.writestr(f"{inner}/ffmpeg{suffix}", b"ffmpeg-9.1")
        zf.writestr(f"{inner}/ffprobe{suffix}", b"ffprobe-9.1")
    spec = {"version": "9.1", **_asset(base, p.name, p)}
    engine.ensure_ffmpeg(spec)
    marker = paths.engines_root / "ffmpeg" / "9.1" / ".ready"
    marker.write_text("corrompido\n", encoding="utf-8")
    # comportamento atual: retorna binário mesmo com marker corrompido (state ainda aponta versão)
    found = engine.current_ffmpeg()
    assert found is not None
    assert found[0].is_file()

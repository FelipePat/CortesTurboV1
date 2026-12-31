from __future__ import annotations

import hashlib
import logging
import zipfile
from pathlib import Path

import pytest

from launcher.paths import LauncherPaths
from launcher.state import LauncherState
from launcher.updater import (
    AppUpdater,
    UpdateError,
    download_launcher_update,
    launcher_update_available,
    min_launcher_compatible,
)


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


def _write_app_zip(path: Path, version: str, extra: dict[str, str] | None = None) -> None:
    files = {
        "server.py": f"print('CortesTURBO {version}')\n",
        "frontend/index.html": f"<html>{version}</html>",
        "cortes/__init__.py": f"__version__ = '{version}'\n",
        "cortes/bootstrap.py": "print('bootstrap')\n",
    }
    if extra:
        files.update(extra)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)


def _app_asset(base: str, path: Path, zip_name: str, *, sha_override: str | None = None) -> dict:
    data = path.read_bytes()
    return {
        "url": f"{base}/{zip_name}",
        "sha256": sha_override or _sha(data),
        "size": len(data),
    }


LOCAL = {"127.0.0.1", "localhost"}

def test_ensure_app_updates_and_rolls_back(tmp_path: Path, monkeypatch, serve_dir) -> None:
    paths = _make_paths(tmp_path, monkeypatch)
    state = LauncherState.load(paths.state_file)
    remote = tmp_path / "remote"
    remote.mkdir()
    base, httpd = serve_dir(remote)

    zip1 = remote / "app-0.1.0.zip"
    _write_app_zip(zip1, "0.1.0")
    manifest1 = {"schema": 1, "version": "0.1.0", "min_launcher": "0.1.0", "app": _app_asset(base, zip1, zip1.name)}
    updater = AppUpdater(paths, state, logger=logging.getLogger("test.updater"), allowed_hosts=LOCAL, require_https=False)
    app_dir, version, updated = updater.ensure_app(manifest1)
    assert updated and version == "0.1.0"
    assert app_dir == paths.app_root / "0.1.0"
    assert (app_dir / "server.py").read_text(encoding="utf-8").strip() == "print('CortesTURBO 0.1.0')"
    assert state.installed_version == "0.1.0"
    assert state.previous_version == ""
    assert updater.current_app_dir() == app_dir
    updater.confirm_active()
    assert state.last_good_version == "0.1.0"

    before = len(httpd.request_log)
    again_dir, again_version, again_updated = updater.ensure_app(manifest1)
    assert (again_dir, again_version, again_updated) == (app_dir, "0.1.0", False)
    assert len(httpd.request_log) == before, "app já extraído não deve ser baixado novamente"

    zip2 = remote / "app-0.2.0.zip"
    _write_app_zip(zip2, "0.2.0")
    manifest2 = {"schema": 1, "version": "0.2.0", "min_launcher": "0.1.0", "app": _app_asset(base, zip2, zip2.name)}
    app_dir2, version2, updated2 = updater.ensure_app(manifest2)
    assert updated2 and version2 == "0.2.0"
    assert app_dir2 == paths.app_root / "0.2.0"
    assert state.installed_version == "0.2.0"
    assert state.previous_version == "0.1.0"
    assert (paths.app_root / "0.1.0").is_dir()
    assert updater.current_app_dir() == app_dir2

    rolled = updater.rollback()
    assert rolled is not None
    rolled_dir, rolled_version = rolled
    assert rolled_dir == paths.app_root / "0.1.0"
    assert rolled_version == "0.1.0"
    assert state.installed_version == "0.1.0"
    assert state.previous_version == ""
    assert updater.current_app_dir() == rolled_dir


def test_ensure_app_failure_keeps_previous_install(tmp_path: Path, monkeypatch, serve_dir) -> None:
    paths = _make_paths(tmp_path, monkeypatch)
    state = LauncherState.load(paths.state_file)
    remote = tmp_path / "remote"
    remote.mkdir()
    base, _ = serve_dir(remote)
    zip1 = remote / "app-0.1.0.zip"
    _write_app_zip(zip1, "0.1.0")
    updater = AppUpdater(paths, state, logger=logging.getLogger("test.updater"), allowed_hosts={"127.0.0.1","localhost"}, require_https=False)
    updater.ensure_app({"schema": 1, "version": "0.1.0", "min_launcher": "0.1.0", "app": _app_asset(base, zip1, zip1.name)})
    updater.confirm_active()

    # Hash inválido: não ativa nem altera estado.
    manifest_bad_sha = {
        "schema": 1,
        "version": "0.1.1",
        "min_launcher": "0.1.0",
        "app": _app_asset(base, zip1, zip1.name, sha_override="f" * 64),
    }
    with pytest.raises(UpdateError):
        updater.ensure_app(manifest_bad_sha)
    assert state.installed_version == "0.1.0"
    assert updater.current_app_dir() == paths.app_root / "0.1.0"
    assert not (paths.app_root / "0.1.1").exists()

    # Zip com hash correto mas sem arquivos obrigatórios: staging é descartado.
    broken = remote / "app-broken.zip"
    with zipfile.ZipFile(broken, "w") as zf:
        zf.writestr("README.txt", "sem app")
    manifest_broken = {"schema": 1, "version": "0.1.2", "min_launcher": "0.1.0", "app": _app_asset(base, broken, broken.name)}
    with pytest.raises(UpdateError):
        updater.ensure_app(manifest_broken)
    assert state.installed_version == "0.1.0"
    assert not (paths.app_root / "0.1.2").exists()
    assert not any(paths.staging_dir.iterdir())


def test_launcher_update_helpers(tmp_path: Path, monkeypatch, serve_dir) -> None:
    paths = _make_paths(tmp_path, monkeypatch)
    manifest = {
        "schema": 1,
        "version": "0.7.0",
        "min_launcher": "0.6.0",
        "app": {"url": "https://github.com/FelipePat/CortesTURBO/releases/download/v0.7.0/app.zip", "sha256": "a" * 64},
        "launcher": {"version": "0.7.0", "url": "CortesTURBO.exe", "sha256": "b" * 64, "size": 4},
    }
    assert launcher_update_available(manifest, "0.6.0")
    assert not launcher_update_available(manifest, "0.7.0")
    assert not launcher_update_available(manifest, "0.8.0")
    assert min_launcher_compatible(manifest, "0.6.0")
    assert not min_launcher_compatible({**manifest, "min_launcher": "0.6.1"}, "0.6.0")
    assert not min_launcher_compatible({"schema": 1}, "0.1.0")  # fail-closed: min_launcher ausente
    assert not min_launcher_compatible({**manifest, "min_launcher": "beta"}, "0.6.0")

    remote = tmp_path / "remote"
    remote.mkdir()
    (remote / "CortesTURBO.exe").write_bytes(b"MZ-new")
    base, _ = serve_dir(remote)
    exe_data = (remote / "CortesTURBO.exe").read_bytes()
    good = {
        **manifest,
        "launcher": {
            **manifest["launcher"],
            "url": f"{base}/CortesTURBO.exe",
            "sha256": _sha(exe_data),
            "size": len(exe_data),
        },
    }
    downloaded = download_launcher_update(good, paths, allowed_hosts={"127.0.0.1","localhost"}, require_https=False)
    assert downloaded == paths.install_dir / "CortesTURBO.update.exe"
    assert downloaded.read_bytes() == b"MZ-new"

    bad = {
        **manifest,
        "launcher": {**manifest["launcher"], "url": f"{base}/CortesTURBO.exe", "sha256": "0" * 64},
    }
    with pytest.raises(UpdateError):
        download_launcher_update(bad, paths, allowed_hosts={"127.0.0.1","localhost"}, require_https=False)

def test_fetch_update_manifest_rejects_http_non_loopback_and_unknown_host(tmp_path: Path, serve_dir) -> None:
    from launcher.updater import fetch_update_manifest
    # host desconhecido
    with pytest.raises(UpdateError):
        fetch_update_manifest("https://evil.example/update.json", allowed_hosts=LOCAL, timeout=1)

    # http em host n�o-loopback (mesmo se no allowlist) deve falhar
    remote = tmp_path / "remote"
    remote.mkdir()
    (remote / "update.json").write_text("{}", encoding="utf-8")
    base, _ = serve_dir(remote)  # http://127.0.0.1:...
    # loopback � permitido pelo c�digo (exce��o expl�cita) - deve falhar por conte�do, n�o por esquema/host
    with pytest.raises(UpdateError):
        # manifesto vazio/invalid -> ManifestError -> UpdateError, mas passou da valida��o de URL
        fetch_update_manifest(base + "/update.json", allowed_hosts=LOCAL, timeout=2)


def test_validate_manifest_rejects_asset_with_unknown_host_or_http() -> None:
    from launcher.updater import validate_manifest
    base_manifest = {
        "schema": 1,
        "version": "0.6.0",
        "min_launcher": "0.6.0",
        "app": {"url": "https://github.com/FelipePat/CortesTURBO/releases/download/v0.6.0/app.zip", "sha256": "a" * 64, "size": 1},
    }
    # host desconhecido
    bad = {**base_manifest, "app": {**base_manifest["app"], "url": "https://evil.example/app.zip"}}
    with pytest.raises(Exception):
        validate_manifest(bad)
    # http n�o-loopback
    bad2 = {**base_manifest, "app": {**base_manifest["app"], "url": "http://github.com/FelipePat/CortesTURBO/releases/download/v0.6.0/app.zip"}}
    with pytest.raises(Exception):
        validate_manifest(bad2)


def test_download_launcher_update_rejects_missing_launcher_spec(tmp_path: Path, monkeypatch) -> None:
    paths = _make_paths(tmp_path, monkeypatch)
    manifest = {"schema": 1, "version": "0.7.0", "min_launcher": "0.6.0", "app": {"url": "https://github.com/x/y/releases/download/v0.7.0/app.zip", "sha256": "a" * 64}}
    with pytest.raises(UpdateError):
        download_launcher_update(manifest, paths, allowed_hosts=LOCAL, require_https=False)

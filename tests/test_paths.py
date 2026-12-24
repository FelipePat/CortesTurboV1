from __future__ import annotations

from pathlib import Path

from cortes.paths import get_paths, resolve_bgm_dir
from launcher.paths import LauncherPaths


def test_get_paths_env_overrides(tmp_path: Path, monkeypatch) -> None:
    base = tmp_path / "root"
    env = {
        "CORTES_DATA_DIR": base / "data",
        "CORTES_APP_DIR": base / "app",
        "CORTES_INSTALL_DIR": base / "install",
        "CORTES_ENGINES_DIR": base / "engines",
        "CORTES_MODELS_DIR": base / "models",
        "CORTES_STATE_DIR": base / "state",
        "CORTES_CACHE_DIR": base / "cache",
        "CORTES_LOGS_DIR": base / "logs",
        "CORTES_ASSETS_DIR": base / "assets-custom",
        "CORTES_BGM_DIR": base / "bgm-custom",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, str(value))

    paths = get_paths()
    assert paths.code_dir == (base / "app").resolve()
    assert paths.data_dir == base / "data"
    assert paths.output_dir == base / "data" / "output"
    assert paths.jobs_dir == base / "data" / "jobs"
    assert paths.assets_dir == base / "assets-custom"
    assert paths.bgm_dir == base / "bgm-custom"
    assert paths.install_dir == base / "install"
    assert paths.engines_dir == base / "engines"
    assert paths.models_dir == base / "models"
    assert paths.state_dir == base / "state"
    assert paths.cache_dir == base / "cache"
    assert paths.logs_dir == base / "logs"
    assert paths.frontend_dir == (base / "app").resolve() / "frontend"
    assert paths.whisper_models_dir == base / "models" / "whisper"

    paths.ensure_data_dirs()
    for directory in (paths.data_dir, paths.output_dir, paths.jobs_dir, paths.bgm_dir):
        assert directory.is_dir()
    paths.ensure_runtime_dirs()
    for directory in (paths.install_dir, paths.state_dir, paths.cache_dir, paths.logs_dir):
        assert directory.is_dir()


def test_resolve_bgm_dir_is_relative_to_user_data(tmp_path: Path, monkeypatch) -> None:
    data_dir = tmp_path / "Documentos" / "CortesTURBO"
    monkeypatch.setenv("CORTES_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CORTES_ASSETS_DIR", str(data_dir / "assets"))
    monkeypatch.delenv("CORTES_BGM_DIR", raising=False)

    assert resolve_bgm_dir("") == data_dir / "assets" / "musicas"
    assert resolve_bgm_dir("assets/musicas") == (data_dir / "assets" / "musicas").resolve()
    absolute = tmp_path / "outra-pasta"
    assert resolve_bgm_dir(str(absolute)) == absolute
    assert get_paths().bgm_dir == data_dir / "assets" / "musicas"


def test_launcher_paths_from_env(tmp_path: Path, monkeypatch) -> None:
    base = tmp_path / "install"
    env = {
        "CORTES_INSTALL_DIR": base,
        "CORTES_DATA_DIR": tmp_path / "data",
        "CORTES_ENGINES_DIR": base / "custom-engines",
        "CORTES_MODELS_DIR": base / "custom-models",
        "CORTES_STATE_DIR": base / "custom-state",
        "CORTES_CACHE_DIR": base / "custom-cache",
        "CORTES_LOGS_DIR": base / "custom-logs",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, str(value))

    paths = LauncherPaths.from_env()
    assert paths.install_dir == base
    assert paths.data_dir == tmp_path / "data"
    assert paths.app_root == base / "app"
    assert paths.runtime_root == base / "runtime"
    assert paths.engines_root == base / "custom-engines"
    assert paths.models_root == base / "custom-models"
    assert paths.state_dir == base / "custom-state"
    assert paths.cache_dir == base / "custom-cache"
    assert paths.logs_dir == base / "custom-logs"
    assert paths.state_file == base / "custom-state" / "state.json"
    assert paths.launcher_exe == base / "CortesTURBO.exe"
    assert paths.output_dir == tmp_path / "data" / "output"
    assert paths.jobs_dir == tmp_path / "data" / "jobs"
    assert paths.bgm_dir == tmp_path / "data" / "assets" / "musicas"
    assert paths.downloads_dir == base / "custom-cache" / "downloads"
    assert paths.staging_dir == base / "custom-cache" / "staging"

    paths.ensure()
    for directory in (
        paths.install_dir,
        paths.data_dir,
        paths.output_dir,
        paths.jobs_dir,
        paths.bgm_dir,
        paths.app_root,
        paths.runtime_root,
        paths.engines_root,
        paths.models_root,
        paths.state_dir,
        paths.downloads_dir,
        paths.staging_dir,
        paths.logs_dir,
    ):
        assert directory.is_dir()

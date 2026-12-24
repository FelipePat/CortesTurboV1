from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from cortes.paths import APP_NAME, user_documents_dir, user_local_appdata_dir


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    if not value:
        return None
    return Path(value).expanduser()


@dataclass(frozen=True, slots=True)
class LauncherPaths:
    install_dir: Path
    data_dir: Path
    app_root: Path
    runtime_root: Path
    engines_root: Path
    models_root: Path
    state_dir: Path
    cache_dir: Path
    logs_dir: Path

    @classmethod
    def from_env(cls) -> "LauncherPaths":
        install_dir = _env_path("CORTES_INSTALL_DIR") or (user_local_appdata_dir() / APP_NAME)
        data_dir = _env_path("CORTES_DATA_DIR") or (user_documents_dir() / APP_NAME)
        return cls(
            install_dir=install_dir,
            data_dir=data_dir,
            app_root=install_dir / "app",
            runtime_root=install_dir / "runtime",
            engines_root=_env_path("CORTES_ENGINES_DIR") or (install_dir / "engines"),
            models_root=_env_path("CORTES_MODELS_DIR") or (install_dir / "models"),
            state_dir=_env_path("CORTES_STATE_DIR") or (install_dir / "state"),
            cache_dir=_env_path("CORTES_CACHE_DIR") or (install_dir / "cache"),
            logs_dir=_env_path("CORTES_LOGS_DIR") or (install_dir / "logs"),
        )

    @property
    def state_file(self) -> Path:
        return self.state_dir / "state.json"

    @property
    def downloads_dir(self) -> Path:
        return self.cache_dir / "downloads"

    @property
    def staging_dir(self) -> Path:
        return self.cache_dir / "staging"

    @property
    def output_dir(self) -> Path:
        return self.data_dir / "output"

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def bgm_dir(self) -> Path:
        return self.data_dir / "assets" / "musicas"

    @property
    def launcher_exe(self) -> Path:
        return self.install_dir / "CortesTURBO.exe"

    def ensure(self) -> None:
        for path in (
            self.install_dir,
            self.data_dir,
            self.output_dir,
            self.jobs_dir,
            self.bgm_dir,
            self.app_root,
            self.runtime_root,
            self.engines_root,
            self.models_root,
            self.state_dir,
            self.cache_dir,
            self.downloads_dir,
            self.staging_dir,
            self.logs_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)

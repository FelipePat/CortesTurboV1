from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "CortesTURBO"


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    if not value:
        return None
    return Path(value).expanduser()


def user_documents_dir() -> Path:
    """Retorna a pasta Documentos real do usuario (respeita OneDrive/redirecionamento)."""
    override = _env_path("CORTES_DOCUMENTS_DIR")
    if override is not None:
        return override

    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            # CSIDL_PERSONAL = 5, SHGFP_TYPE_CURRENT = 0
            result = ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf)
            if result == 0 and buf.value:
                return Path(buf.value)
        except Exception:  # noqa: BLE001
            pass

    return Path.home() / "Documents"


def user_local_appdata_dir() -> Path:
    override = _env_path("CORTES_LOCALAPPDATA_DIR")
    if override is not None:
        return override
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local)
    if os.name == "nt":
        return Path.home() / "AppData" / "Local"
    return Path.home() / ".local" / "share"


def default_code_dir() -> Path:
    # cortes/paths.py -> raiz do projeto/pacote app
    return _env_path("CORTES_APP_DIR") or Path(__file__).resolve().parent.parent


@dataclass(frozen=True, slots=True)
class AppPaths:
    code_dir: Path
    data_dir: Path
    output_dir: Path
    jobs_dir: Path
    assets_dir: Path
    bgm_dir: Path
    install_dir: Path
    engines_dir: Path
    models_dir: Path
    state_dir: Path
    cache_dir: Path
    logs_dir: Path

    @property
    def frontend_dir(self) -> Path:
        return self.code_dir / "frontend"

    @property
    def whisper_models_dir(self) -> Path:
        return self.models_dir / "whisper"

    def ensure_data_dirs(self) -> None:
        for path in (self.data_dir, self.output_dir, self.jobs_dir, self.bgm_dir):
            path.mkdir(parents=True, exist_ok=True)

    def ensure_runtime_dirs(self) -> None:
        for path in (self.install_dir, self.state_dir, self.cache_dir, self.logs_dir):
            path.mkdir(parents=True, exist_ok=True)


def get_paths() -> AppPaths:
    """Resolve todos os diretorios do app.

    Pode ser sobrescrito por ambiente:
      CORTES_DATA_DIR, CORTES_APP_DIR, CORTES_INSTALL_DIR, CORTES_ENGINES_DIR,
      CORTES_MODELS_DIR, CORTES_STATE_DIR, CORTES_CACHE_DIR, CORTES_LOGS_DIR.
    """
    code_dir = default_code_dir()
    data_dir = _env_path("CORTES_DATA_DIR") or (user_documents_dir() / APP_NAME)
    install_dir = _env_path("CORTES_INSTALL_DIR") or (user_local_appdata_dir() / APP_NAME)
    engines_dir = _env_path("CORTES_ENGINES_DIR") or (install_dir / "engines")
    models_dir = _env_path("CORTES_MODELS_DIR") or (install_dir / "models")
    state_dir = _env_path("CORTES_STATE_DIR") or (install_dir / "state")
    cache_dir = _env_path("CORTES_CACHE_DIR") or (install_dir / "cache")
    logs_dir = _env_path("CORTES_LOGS_DIR") or (install_dir / "logs")
    assets_dir = _env_path("CORTES_ASSETS_DIR") or (data_dir / "assets")
    bgm_dir = _env_path("CORTES_BGM_DIR") or (assets_dir / "musicas")
    return AppPaths(
        code_dir=code_dir,
        data_dir=data_dir,
        output_dir=data_dir / "output",
        jobs_dir=data_dir / "jobs",
        assets_dir=assets_dir,
        bgm_dir=bgm_dir,
        install_dir=install_dir,
        engines_dir=engines_dir,
        models_dir=models_dir,
        state_dir=state_dir,
        cache_dir=cache_dir,
        logs_dir=logs_dir,
    )


def resolve_bgm_dir(value: str | Path | None = None) -> Path:
    """Resolve uma pasta de BGM relativa dentro da pasta de dados."""
    paths = get_paths()
    raw = str(value or "").strip()
    if not raw:
        return paths.bgm_dir
    candidate = Path(raw).expanduser()
    if candidate.is_absolute():
        return candidate
    # "assets/musicas" e o valor padrao do config; aponta para os dados do usuario.
    return (paths.data_dir / candidate).resolve()


def resolve_broll_dir(value: str | Path | None = None) -> Path:
    """Resolve uma pasta de B-roll relativa dentro da pasta de dados."""
    paths = get_paths()
    raw = str(value or "").strip()
    if not raw:
        candidate = Path("assets/broll")
    else:
        candidate = Path(raw).expanduser()
    if candidate.is_absolute():
        return candidate
    return (paths.data_dir / candidate).resolve()

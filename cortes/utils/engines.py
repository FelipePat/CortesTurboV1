from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from ..paths import get_paths


def _existing(path: Path | None) -> Path | None:
    if path is None:
        return None
    try:
        if path.exists() and path.is_file():
            return path
    except OSError:
        return None
    return None


def _managed_binary(name: str) -> Path | None:
    """Procura binario gerenciado em %LOCALAPPDATA%/CortesTURBO/engines."""
    engines_dir = get_paths().engines_dir
    exe_names = [f"{name}.exe", name] if os.name == "nt" else [name]
    if name == "ffmpeg":
        roots = [engines_dir / "ffmpeg"]
    elif name == "ffprobe":
        roots = [engines_dir / "ffmpeg"]
    elif name == "yt-dlp":
        roots = [engines_dir / "yt-dlp"]
    else:
        roots = [engines_dir / name]

    found: list[Path] = []
    for root in roots:
        if not root.exists():
            continue
        for exe_name in exe_names:
            try:
                found.extend(root.rglob(exe_name))
            except OSError:
                continue
    files = [p for p in found if p.is_file()]
    if not files:
        return None
    # Prefere a versao mais recentemente instalada/modificada.
    files.sort(key=lambda p: (p.stat().st_mtime, str(p)), reverse=True)
    return files[0]


def _env_or_managed(env_var: str, name: str) -> Path | None:
    env_path = _existing(Path(os.environ.get(env_var, "").strip())) if os.environ.get(env_var, "").strip() else None
    if env_path is not None:
        return env_path
    return _managed_binary(name)


def ffmpeg_exe() -> str:
    path = _env_or_managed("CORTES_FFMPEG", "ffmpeg")
    if path is not None:
        return str(path)
    return "ffmpeg"


def ffprobe_exe() -> str:
    path = _env_or_managed("CORTES_FFPROBE", "ffprobe")
    if path is not None:
        return str(path)
    return "ffprobe"


def yt_dlp_exe() -> Path | None:
    return _env_or_managed("CORTES_YTDLP", "yt-dlp")


def detect_js_runtime() -> str | None:
    """Detecta runtime JS suportado pelo yt-dlp para YouTube (preferência: node, deno, bun)."""
    for name in ("node", "deno", "bun"):
        try:
            if shutil.which(name):
                return name
        except Exception:  # noqa: BLE001
            continue
    return None


def yt_dlp_base_cmd() -> list[str]:
    """Comando para invocar yt-dlp: gerenciado > PATH > modulo Python."""
    managed = yt_dlp_exe()
    if managed is not None:
        return [str(managed)]
    on_path = shutil.which("yt-dlp")
    if on_path:
        return [on_path]
    try:
        import yt_dlp  # type: ignore  # noqa: F401
    except Exception:  # noqa: BLE001
        pass
    else:
        return [sys.executable, "-m", "yt_dlp"]
    # Mantem o comportamento de erro claro em tempo de execucao.
    if on_path:
        return [on_path]
    return [sys.executable, "-m", "yt_dlp"]


def ensure_managed_path() -> None:
    """Coloca binarios gerenciados no inicio do PATH do processo."""
    dirs: list[str] = []
    for path in (
        _env_or_managed("CORTES_FFMPEG", "ffmpeg"),
        _env_or_managed("CORTES_FFPROBE", "ffprobe"),
        yt_dlp_exe(),
    ):
        if path is not None and path.parent.exists():
            value = str(path.parent)
            if value not in dirs:
                dirs.append(value)
    if not dirs:
        return
    current = os.environ.get("PATH", "")
    parts = [p for p in current.split(os.pathsep) if p]
    new_parts = dirs + [p for p in parts if p not in dirs]
    os.environ["PATH"] = os.pathsep.join(new_parts)


def probe_command(name: str) -> list[str]:
    if name == "ffmpeg":
        return [ffmpeg_exe()]
    if name == "ffprobe":
        return [ffprobe_exe()]
    raise ValueError(f"Binario desconhecido: {name}")


def run_quick(cmd: list[str], timeout: int = 30) -> subprocess.CompletedProcess[str]:
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(cmd, **kwargs)

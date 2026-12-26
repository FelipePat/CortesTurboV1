from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from .engines import detect_js_runtime, ffmpeg_exe, ffprobe_exe, yt_dlp_base_cmd, yt_dlp_exe
from .subprocessx import run_cmd


@dataclass(slots=True)
class DepStatus:
    name: str
    path: str | None
    version: str
    ok: bool
    error: str = ""


def _version_line(text: str) -> str:
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line
    return ""


def check_binary(name: str, version_args: list[str] | None = None) -> DepStatus:
    if name == "ffmpeg":
        resolved = ffmpeg_exe()
    elif name == "ffprobe":
        resolved = ffprobe_exe()
    else:
        resolved = shutil.which(name) or name

    path = resolved if os.path.isabs(resolved) else shutil.which(resolved)
    if not path or not Path(path).exists():
        return DepStatus(
            name=name,
            path=None,
            version="",
            ok=False,
            error=f"{name} não encontrado nos motores gerenciados nem no PATH",
        )
    args = [resolved] + (version_args or ["-version"])
    try:
        res = run_cmd(args, timeout=30)
    except Exception as e:  # noqa: BLE001
        return DepStatus(name=name, path=path, version="", ok=False, error=str(e))
    text = res.stdout or res.stderr
    version = _version_line(text)
    if res.returncode != 0:
        return DepStatus(name=name, path=path, version=version, ok=False, error=(res.output or f"falha ao executar {name}"))
    return DepStatus(name=name, path=path, version=version, ok=True)


def check_yt_dlp() -> DepStatus:
    base = yt_dlp_base_cmd()
    managed = yt_dlp_exe()
    if managed is not None:
        label = str(managed)
    elif base[0] != sys.executable:
        label = base[0]
    else:
        label = f"{sys.executable} -m yt_dlp"
    try:
        res = run_cmd(base + ["--version"], timeout=30)
    except Exception as e:  # noqa: BLE001
        return DepStatus(name="yt-dlp", path=None, version="", ok=False, error=str(e))
    version = _version_line(res.stdout or res.stderr)
    if res.returncode == 0:
        return DepStatus(name="yt-dlp", path=label, version=version, ok=True)
    return DepStatus(
        name="yt-dlp",
        path=None,
        version="",
        ok=False,
        error="yt-dlp não encontrado nos motores gerenciados, no PATH nem como módulo Python (yt_dlp)",
    )


def check_python_module(module: str, package_label: str | None = None) -> DepStatus:
    name = package_label or module
    try:
        mod = __import__(module)
        version = str(getattr(mod, "__version__", "")) or "instalado"
        return DepStatus(name=name, path=module, version=version, ok=True)
    except Exception as e:  # noqa: BLE001
        return DepStatus(name=name, path=None, version="", ok=False, error=str(e))


def check_faster_whisper() -> DepStatus:
    try:
        import faster_whisper  # type: ignore

        version = str(getattr(faster_whisper, "__version__", "")) or "instalado"
        try:
            import av  # type: ignore

            av_version = str(getattr(av, "__version__", ""))
        except Exception as e:  # noqa: BLE001
            return DepStatus(name="faster-whisper", path="faster_whisper", version=version, ok=False, error=f"PyAV indisponível: {e}")
        return DepStatus(name="faster-whisper", path="faster_whisper", version=f"{version} (av {av_version})", ok=True)
    except Exception as e:  # noqa: BLE001
        return DepStatus(
            name="faster-whisper",
            path=None,
            version="",
            ok=False,
            error=f"não instalado ({e}). Instale: .\\.venv\\Scripts\\python.exe -m pip install faster-whisper \"av<14\"",
        )


def check_opencv() -> DepStatus:
    try:
        import cv2  # type: ignore

        ver = str(getattr(cv2, "__version__", ""))
        cascade_ok = False
        try:
            cascade_path = getattr(getattr(cv2, "data", None), "haarcascades", "") + "haarcascade_frontalface_default.xml"
            cascade = cv2.CascadeClassifier(cascade_path)
            cascade_ok = bool(cascade_path) and not cascade.empty()
        except Exception:  # noqa: BLE001
            cascade_ok = False
        note = " + haarcascade" if cascade_ok else " (sem haarcascade)"
        return DepStatus(name="opencv-python", path="cv2", version=ver + note, ok=True)
    except Exception as e:  # noqa: BLE001
        return DepStatus(
            name="opencv-python",
            path=None,
            version="",
            ok=False,
            error=f"não instalado ({e}). Instale: .\\.venv\\Scripts\\python.exe -m pip install opencv-python",
        )


def check_mediapipe() -> DepStatus:
    try:
        import mediapipe as mp  # type: ignore

        ver = str(getattr(mp, "__version__", "")) or "instalado"
        has_fd = hasattr(getattr(mp, "solutions", None), "face_detection")
        if not has_fd:
            return DepStatus(name="mediapipe", path="mediapipe", version=ver, ok=False, error="instalado, mas sem solutions.face_detection")
        return DepStatus(name="mediapipe", path="mediapipe", version=ver, ok=True)
    except Exception as e:  # noqa: BLE001
        return DepStatus(
            name="mediapipe",
            path=None,
            version="",
            ok=False,
            error=f"não instalado ({e}). Instale: .\\.venv\\Scripts\\python.exe -m pip install mediapipe opencv-python",
        )


def check_js_runtime() -> DepStatus:
    name = detect_js_runtime()
    if name:
        resolved = shutil.which(name) or name
        version = ""
        try:
            res = run_cmd([resolved, "--version"], timeout=15)
            version = _version_line(res.stdout or res.stderr)
        except Exception:
            version = ""
        detail = f"{name} detectado para YouTube/yt-dlp"
        if version:
            detail = f"{detail} ({version})"
        return DepStatus(name="js-runtime", path=resolved, version=detail, ok=True)
    return DepStatus(
        name="js-runtime",
        path=None,
        version="",
        ok=False,
        error="nenhum runtime JS (node/deno/bun) detectado; necessário para alguns downloads do YouTube via yt-dlp",
    )


def check_all() -> list[DepStatus]:
    return [
        check_binary("ffmpeg", ["-version"]),
        check_binary("ffprobe", ["-version"]),
        check_yt_dlp(),
    ]


def check_optional() -> list[DepStatus]:
    return [
        check_js_runtime(),
        check_faster_whisper(),
        check_opencv(),
        check_mediapipe(),
    ]


def missing_required(statuses: list[DepStatus]) -> list[DepStatus]:
    return [s for s in statuses if not s.ok]


def _command_available(cmd0: str) -> bool:
    try:
        if os.path.isabs(cmd0):
            return Path(cmd0).exists()
    except OSError:
        return False
    return bool(shutil.which(cmd0))


def quick_engine_status() -> dict[str, bool]:
    """Checagem barata (sem executar processos), para /health."""
    ff = ffmpeg_exe()
    fp = ffprobe_exe()
    yt = yt_dlp_exe()
    yt_ok = False
    if yt is not None and Path(yt).exists():
        yt_ok = True
    elif shutil.which("yt-dlp"):
        yt_ok = True
    elif importlib.util.find_spec("yt_dlp") is not None:
        yt_ok = True
    return {
        "ffmpeg": _command_available(ff),
        "ffprobe": _command_available(fp),
        "yt-dlp": yt_ok,
    }

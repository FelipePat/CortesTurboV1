from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .fsutil import (
    DownloadError,
    ManifestError,
    atomic_write_text,
    download_file,
    fetch_json,
    fetch_text,
    normalize_version,
    rmtree_safe,
    safe_extract_zip,
)
from .paths import LauncherPaths
from .state import LauncherState

DEFAULT_YTDLP_API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"


class EngineError(RuntimeError):
    pass


@dataclass(slots=True)
class EngineLocations:
    runtime_python: Path
    ffmpeg: Path
    ffprobe: Path
    ytdlp: Path


def _safe_component(value: str) -> str:
    text = normalize_version(value).strip()
    text = re.sub(r"[^A-Za-z0-9._+-]+", "_", text)
    text = text.strip(" .")
    if not text or text in {".", ".."}:
        raise EngineError(f"Identificador de versão inválido: {value!r}")
    return text


def _no_window_kwargs() -> dict[str, Any]:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def _find_file(root: Path, name: str) -> Path | None:
    if not root.exists():
        return None
    candidates: list[Path] = []
    direct = root / name
    if direct.is_file():
        return direct
    for path in root.rglob(name):
        if path.is_file():
            candidates.append(path)
    if not candidates:
        return None
    candidates.sort(key=lambda p: (len(p.relative_to(root).parts), len(str(p))))
    return candidates[0]


def _extract_dir(paths: LauncherPaths, prefix: str) -> Path:
    staging = paths.staging_dir / f"{prefix}-{uuid.uuid4().hex[:10]}"
    if staging.exists():
        rmtree_safe(staging)
    staging.mkdir(parents=True, exist_ok=True)
    return staging


def _move_dir(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        rmtree_safe(dst)
    try:
        os.replace(src, dst)
    except OSError:
        shutil.move(str(src), str(dst))


class EngineManager:
    def __init__(
        self,
        paths: LauncherPaths,
        state: LauncherState,
        *,
        logger: logging.Logger | None = None,
        status_cb: Callable[[str], None] | None = None,
        progress_cb: Callable[[int, int], None] | None = None,
    ) -> None:
        self.paths = paths
        self.state = state
        self.log = logger or logging.getLogger("cortes.launcher")
        self.status_cb = status_cb or (lambda _msg: None)
        self.progress_cb = progress_cb

    # ---------- runtime Python ----------
    def runtime_dir(self, runtime_id: str) -> Path:
        return self.paths.runtime_root / _safe_component(runtime_id)

    def find_runtime_python(self, runtime_id: str) -> Path | None:
        root = self.runtime_dir(runtime_id)
        if not (root / ".ready").is_file():
            return None
        return _find_file(root, "python.exe" if os.name == "nt" else "python")

    def current_runtime_python(self) -> Path | None:
        runtime_id = self.state.runtime_id
        if not runtime_id:
            return None
        python = self.find_runtime_python(runtime_id)
        if python is None:
            return None
        if self.state.runtime_sha256 and (self.runtime_dir(runtime_id) / ".ready").read_text(encoding="utf-8").strip() != self.state.runtime_sha256:
            return None
        return python

    def ensure_runtime(self, spec: dict[str, Any]) -> Path:
        runtime_id = _safe_component(str(spec.get("id") or spec.get("sha256", "")[:16]))
        sha = str(spec.get("sha256") or "").lower()
        if not sha:
            raise EngineError("Runtime sem SHA-256 no manifesto.")
        target = self.runtime_dir(runtime_id)
        marker = target / ".ready"
        current = self.current_runtime_python()
        if current is not None and self.state.runtime_id == runtime_id and self.state.runtime_sha256 == sha:
            return current
        if marker.is_file() and marker.read_text(encoding="utf-8").strip() == sha:
            python = self.find_runtime_python(runtime_id)
            if python is not None:
                self.state.runtime_id = runtime_id
                self.state.runtime_sha256 = sha
                self.state.save(self.paths.state_file)
                return python

        self.status_cb("Preparando runtime Python...")
        archive = self.paths.downloads_dir / f"runtime-{sha[:12]}.zip"
        try:
            download_file(
                spec["url"],
                archive,
                expected_sha256=sha,
                expected_size=spec.get("size"),
                progress=self.progress_cb,
            )
        except DownloadError as e:
            raise EngineError(f"Falha ao baixar runtime Python: {e}") from e

        staging = _extract_dir(self.paths, f"runtime-{runtime_id}")
        try:
            safe_extract_zip(archive, staging)
        except Exception as e:  # noqa: BLE001
            rmtree_safe(staging)
            raise EngineError(f"Falha ao extrair runtime Python: {e}") from e
        python = _find_file(staging, "python.exe" if os.name == "nt" else "python")
        if python is None:
            rmtree_safe(staging)
            raise EngineError("Runtime Python inválido: python não encontrado no pacote.")
        try:
            check_env = os.environ.copy()
            for key in ("PYTHONHOME", "PYTHONPATH"):
                check_env.pop(key, None)
            check_env.update({"PYTHONNOUSERSITE": "1", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
            check = subprocess.run(
                [str(python), "-c", "import sys; print(sys.version)"],
                cwd=str(python.parent),
                env=check_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                **_no_window_kwargs(),
            )
            if check.returncode != 0:
                raise EngineError(f"Runtime Python não executou: {(check.stderr or check.stdout).strip()[:300]}")
        except EngineError:
            rmtree_safe(staging)
            raise
        except Exception as e:  # noqa: BLE001
            rmtree_safe(staging)
            raise EngineError(f"Runtime Python não executou: {e}") from e

        atomic_write_text(staging / ".ready", sha + "\n")
        _move_dir(staging, target)
        self.state.runtime_id = runtime_id
        self.state.runtime_sha256 = sha
        self.state.save(self.paths.state_file)
        self._cleanup_siblings(self.paths.runtime_root, keep=target.name)
        return _find_file(target, "python.exe" if os.name == "nt" else "python") or target

    # ---------- FFmpeg / ffprobe ----------
    def ffmpeg_dir(self, version: str) -> Path:
        return self.paths.engines_root / "ffmpeg" / _safe_component(version)

    def _find_ffmpeg(self, root: Path) -> tuple[Path, Path] | None:
        ffmpeg = _find_file(root, "ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        ffprobe = _find_file(root, "ffprobe.exe" if os.name == "nt" else "ffprobe")
        if ffmpeg is None or ffprobe is None:
            return None
        return ffmpeg, ffprobe

    def current_ffmpeg(self) -> tuple[Path, Path] | None:
        version = self.state.ffmpeg_version
        if not version:
            return None
        target = self.ffmpeg_dir(version)
        if not (target / ".ready").is_file():
            return None
        return self._find_ffmpeg(target)

    def ensure_ffmpeg(self, spec: dict[str, Any]) -> tuple[Path, Path]:
        version = str(spec.get("version") or "").strip()
        safe_version = _safe_component(version)
        sha = str(spec.get("sha256") or "").lower()
        if not safe_version or not sha:
            raise EngineError("Especificação de FFmpeg inválida no manifesto.")
        target = self.ffmpeg_dir(version)
        marker = target / ".ready"
        current = self.current_ffmpeg()
        if current is not None and self.state.ffmpeg_version == version:
            return current
        if marker.is_file() and marker.read_text(encoding="utf-8").strip() == sha:
            found = self._find_ffmpeg(target)
            if found:
                self.state.ffmpeg_version = version
                self.state.save(self.paths.state_file)
                return found

        self.status_cb("Preparando FFmpeg...")
        archive = self.paths.downloads_dir / f"ffmpeg-{sha[:12]}.zip"
        try:
            download_file(
                spec["url"],
                archive,
                expected_sha256=sha,
                expected_size=spec.get("size"),
                progress=self.progress_cb,
            )
        except DownloadError as e:
            raise EngineError(f"Falha ao baixar FFmpeg: {e}") from e

        staging = _extract_dir(self.paths, f"ffmpeg-{safe_version}")
        try:
            safe_extract_zip(archive, staging)
        except Exception as e:  # noqa: BLE001
            rmtree_safe(staging)
            raise EngineError(f"Falha ao extrair FFmpeg: {e}") from e
        if self._find_ffmpeg(staging) is None:
            rmtree_safe(staging)
            raise EngineError("Pacote do FFmpeg inválido: ffmpeg/ffprobe não encontrados.")
        atomic_write_text(staging / ".ready", sha + "\n")
        _move_dir(staging, target)
        found = self._find_ffmpeg(target)
        if found is None:
            raise EngineError("FFmpeg não encontrado após ativação.")
        self.state.ffmpeg_version = version
        self.state.save(self.paths.state_file)
        self._cleanup_siblings(self.paths.engines_root / "ffmpeg", keep=target.name)
        return found

    # ---------- yt-dlp ----------
    def ytdlp_dir(self, version: str) -> Path:
        return self.paths.engines_root / "yt-dlp" / _safe_component(version)

    def _ytdlp_binary_name(self) -> str:
        return "yt-dlp.exe" if os.name == "nt" else "yt-dlp"

    def current_ytdlp(self) -> Path | None:
        version = self.state.ytdlp_version
        if not version:
            return None
        root = self.ytdlp_dir(version)
        if not (root / ".ready").is_file():
            return None
        binary = root / self._ytdlp_binary_name()
        return binary if binary.is_file() else None

    def _install_ytdlp(self, version: str, source: Path, sha: str | None) -> Path:
        target_dir = self.ytdlp_dir(version)
        target_dir.mkdir(parents=True, exist_ok=True)
        final = target_dir / self._ytdlp_binary_name()
        tmp = target_dir / (self._ytdlp_binary_name() + ".new")
        shutil.copy2(source, tmp)
        os.replace(tmp, final)
        atomic_write_text(target_dir / ".ready", (sha or "installed") + "\n")
        self.state.ytdlp_version = version
        self.state.save(self.paths.state_file)
        self._cleanup_siblings(self.paths.engines_root / "yt-dlp", keep=target_dir.name)
        return final

    def ensure_ytdlp(self, spec: dict[str, Any]) -> Path:
        version = str(spec.get("version") or "").strip()
        safe_version = _safe_component(version)
        sha = str(spec.get("sha256") or "").lower()
        if not safe_version or not sha:
            raise EngineError("Especificação de yt-dlp inválida no manifesto.")
        current = self.current_ytdlp()
        if current is not None and self.state.ytdlp_version == version:
            return current
        marker = self.ytdlp_dir(version) / ".ready"
        candidate = self.ytdlp_dir(version) / self._ytdlp_binary_name()
        if candidate.is_file() and marker.is_file() and marker.read_text(encoding="utf-8").strip() == sha:
            self.state.ytdlp_version = version
            self.state.save(self.paths.state_file)
            return candidate

        self.status_cb("Preparando yt-dlp...")
        archive = self.paths.downloads_dir / f"yt-dlp-{sha[:12]}.exe"
        try:
            download_file(
                spec["url"],
                archive,
                expected_sha256=sha,
                expected_size=spec.get("size"),
                progress=self.progress_cb,
            )
        except DownloadError as e:
            raise EngineError(f"Falha ao baixar yt-dlp: {e}") from e
        return self._install_ytdlp(version, archive, sha)

    def update_ytdlp_latest(self, *, api_url: str | None = None) -> Path | None:
        """Atualiza yt-dlp pelo release mais recente (best-effort se já houver um instalado)."""
        url = api_url or os.environ.get("CORTES_YTDLP_API") or DEFAULT_YTDLP_API
        current = self.current_ytdlp()
        try:
            release = fetch_json(url, timeout=6.0, retries=1)
            version = normalize_version(release.get("tag_name"))
            if not version:
                raise EngineError("Release do yt-dlp sem tag.")
            if current is not None and self.state.ytdlp_version == version:
                return current
            assets = release.get("assets") if isinstance(release.get("assets"), list) else []
            exe_asset = next((a for a in assets if isinstance(a, dict) and a.get("name") == self._ytdlp_binary_name()), None)
            sums_asset = next((a for a in assets if isinstance(a, dict) and a.get("name") == "SHA2-256SUMS"), None)
            if not exe_asset or not exe_asset.get("browser_download_url"):
                raise EngineError("Asset do yt-dlp não encontrado no release.")
            if not sums_asset or not sums_asset.get("browser_download_url"):
                raise EngineError("SHA2-256SUMS do yt-dlp não encontrado no release.")
            sums_text = fetch_text(str(sums_asset["browser_download_url"]), timeout=8.0)
            expected_sha = ""
            for line in sums_text.splitlines():
                parts = line.strip().split()
                if len(parts) >= 2 and parts[-1].lstrip("*") == self._ytdlp_binary_name():
                    expected_sha = parts[0].lower()
                    break
            if len(expected_sha) != 64:
                raise EngineError("Não foi possível obter o SHA-256 do yt-dlp.")
            self.status_cb(f"Atualizando yt-dlp ({version})...")
            cache = self.paths.downloads_dir / f"yt-dlp-latest-{expected_sha[:12]}.exe"
            download_file(
                str(exe_asset["browser_download_url"]),
                cache,
                expected_sha256=expected_sha,
                expected_size=exe_asset.get("size"),
                progress=self.progress_cb,
            )
            return self._install_ytdlp(version, cache, expected_sha)
        except Exception as e:  # noqa: BLE001
            self.log.warning("Falha ao atualizar yt-dlp: %s", e)
            if current is not None:
                return current
            raise EngineError(f"yt-dlp não instalado e atualização falhou: {e}") from e

    # ---------- modelo Whisper ----------
    def whisper_marker(self, model: str) -> Path:
        return self.paths.models_root / "whisper" / f".ready-{_safe_component(model)}"

    def has_whisper_model(self, model: str = "small") -> bool:
        return self.whisper_marker(model).is_file()

    def ensure_whisper_model(self, runtime_python: Path, app_dir: Path, model: str = "small") -> None:
        marker = self.whisper_marker(model)
        if marker.is_file():
            return
        self.status_cb(f"Baixando modelo Whisper ({model})...")
        whisper_dir = self.paths.models_root / "whisper"
        whisper_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.update(
            {
                "CORTES_APP_DIR": str(app_dir),
                "CORTES_MODELS_DIR": str(self.paths.models_root),
                "PYTHONPATH": str(app_dir),
                "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8",
                "PYTHONNOUSERSITE": "1",
                "HF_HUB_DISABLE_TELEMETRY": "1",
            }
        )
        env.pop("PYTHONHOME", None)
        try:
            res = subprocess.run(
                [str(runtime_python), "-m", "cortes.bootstrap", "download-whisper", "--model", model, "--models-dir", str(whisper_dir)],
                cwd=str(app_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=1800,
                env=env,
                **_no_window_kwargs(),
            )
        except Exception as e:  # noqa: BLE001
            raise EngineError(f"Falha ao baixar modelo Whisper: {e}") from e
        if res.returncode != 0:
            output = (res.stdout or "") + "\n" + (res.stderr or "")
            raise EngineError(f"Falha ao baixar modelo Whisper: {output.strip()[-600:]}")
        try:
            payload = json.loads((res.stdout or "").strip().splitlines()[-1])
            if not payload.get("ok"):
                raise EngineError(f"Bootstrap Whisper falhou: {payload.get('error')}")
        except EngineError:
            raise
        except Exception:  # noqa: BLE001
            # Sem JSON no stdout, mas processo retornou 0; considere concluído.
            pass
        atomic_write_text(marker, model + "\n")
        self.log.info("Modelo Whisper %s disponível em %s", model, whisper_dir)

    # ---------- utilidades ----------
    def _cleanup_siblings(self, root: Path, *, keep: str) -> None:
        try:
            for child in root.iterdir():
                if child.is_dir() and child.name != keep and not child.name.startswith("."):
                    rmtree_safe(child)
        except OSError:
            pass

    def build_server_env(
        self,
        app_dir: Path,
        runtime_python: Path,
        locations: EngineLocations,
        control_token: str,
    ) -> dict[str, str]:
        env = os.environ.copy()
        env.update(
            {
                "CORTES_APP_DIR": str(app_dir),
                "CORTES_DATA_DIR": str(self.paths.data_dir),
                "CORTES_INSTALL_DIR": str(self.paths.install_dir),
                "CORTES_ENGINES_DIR": str(self.paths.engines_root),
                "CORTES_MODELS_DIR": str(self.paths.models_root),
                "CORTES_STATE_DIR": str(self.paths.state_dir),
                "CORTES_CACHE_DIR": str(self.paths.cache_dir),
                "CORTES_LOGS_DIR": str(self.paths.logs_dir),
                "CORTES_FFMPEG": str(locations.ffmpeg),
                "CORTES_FFPROBE": str(locations.ffprobe),
                "CORTES_YTDLP": str(locations.ytdlp),
                "CORTES_CONTROL_TOKEN": control_token,
                "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8",
                "PYTHONNOUSERSITE": "1",
                "PYTHONPATH": str(app_dir),
                "HF_HUB_DISABLE_TELEMETRY": "1",
            }
        )
        env.pop("PYTHONHOME", None)
        extra_dirs = []
        for binary in (locations.ffmpeg, locations.ffprobe, locations.ytdlp):
            value = str(binary.parent)
            if value not in extra_dirs:
                extra_dirs.append(value)
        current_path = env.get("PATH", "")
        parts = [p for p in current_path.split(os.pathsep) if p]
        env["PATH"] = os.pathsep.join(extra_dirs + [p for p in parts if p not in extra_dirs])
        return env

from __future__ import annotations

import logging
import os
import shutil
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin

from . import __version__ as LAUNCHER_VERSION
from .fsutil import (
    ALLOWED_UPDATE_HOSTS,
    DownloadError,
    ManifestError,
    download_file,
    fetch_json,
    is_newer,
    is_stable_version,
    normalize_version,
    rmtree_safe,
    safe_extract_zip,
    validate_update_url,
)
from .paths import LauncherPaths
from .state import LauncherState


class UpdateError(RuntimeError):
    pass


REQUIRED_APP_FILES = ("server.py", "frontend/index.html", "cortes/__init__.py")


def _resolve_url(value: Any, base_url: str | None) -> str:
    url = str(value or "").strip()
    if not url:
        return ""
    if base_url and not url.startswith(("http://", "https://")):
        return urljoin(base_url, url)
    return url


def _normalize_asset(
    spec: Any,
    base_url: str | None,
    *,
    require_sha: bool = True,
    allowed_hosts: set[str] | None = None,
) -> dict[str, Any] | None:
    if not isinstance(spec, dict):
        return None
    out = dict(spec)
    out["url"] = _resolve_url(spec.get("url"), base_url)
    if not out["url"]:
        return None
    try:
        out["url"] = validate_update_url(out["url"], allowed_hosts=allowed_hosts, require_https=True, label="URL do manifesto/asset")
    except DownloadError as e:
        raise ManifestError(str(e)) from e
    sha = str(spec.get("sha256") or "").strip().lower()
    if require_sha and len(sha) != 64:
        raise ManifestError("Manifesto inválido: sha256 ausente ou malformado.")
    if sha:
        out["sha256"] = sha
    size = spec.get("size")
    if size is not None:
        try:
            out["size"] = int(size)
        except (TypeError, ValueError):
            out.pop("size", None)
    return out


def validate_manifest(
    data: Any,
    manifest_url: str | None = None,
    *,
    allowed_hosts: set[str] | None = None,
) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ManifestError("Manifesto inválido.")
    if manifest_url:
        try:
            manifest_url = validate_update_url(manifest_url, allowed_hosts=allowed_hosts, require_https=True, label="URL do manifesto")
        except DownloadError as e:
            raise ManifestError(str(e)) from e
    try:
        schema = int(data.get("schema") or 0)
    except (TypeError, ValueError):
        schema = 0
    if schema != 1:
        raise ManifestError("Manifesto com schema não suportado.")
    if data.get("prerelease"):
        raise ManifestError("Canal beta/prerelease não é aceito; apenas releases estáveis.")
    version = normalize_version(data.get("version"))
    if not is_stable_version(version):
        raise ManifestError(f"Versão não estável no manifesto: {data.get('version')!r}")
    min_launcher = normalize_version(data.get("min_launcher") or "")
    if not is_stable_version(min_launcher):
        raise ManifestError("Manifesto sem min_launcher válido (fail-closed).")
    out = dict(data)
    out["version"] = version
    out["min_launcher"] = min_launcher

    app = _normalize_asset(data.get("app"), manifest_url, require_sha=True, allowed_hosts=allowed_hosts)
    if not app:
        raise ManifestError("Manifesto sem pacote 'app'.")
    out["app"] = app

    runtime = _normalize_asset(data.get("runtime"), manifest_url, require_sha=True, allowed_hosts=allowed_hosts) if data.get("runtime") else None
    if runtime is not None:
        runtime_id = str(runtime.get("id") or runtime["sha256"][:16]).strip()
        if not runtime_id:
            raise ManifestError("Runtime sem id.")
        runtime["id"] = runtime_id
        out["runtime"] = runtime
    else:
        out.pop("runtime", None)

    launcher = _normalize_asset(data.get("launcher"), manifest_url, require_sha=True, allowed_hosts=allowed_hosts) if data.get("launcher") else None
    if launcher is not None:
        launcher["version"] = normalize_version(launcher.get("version")) or version
        out["launcher"] = launcher
    else:
        out.pop("launcher", None)

    engines_in = data.get("engines") if isinstance(data.get("engines"), dict) else {}
    engines_out: dict[str, Any] = {}
    for name in ("ffmpeg", "ytdlp"):
        spec = _normalize_asset(engines_in.get(name), manifest_url, require_sha=True, allowed_hosts=allowed_hosts) if engines_in.get(name) else None
        if spec is not None:
            version_value = normalize_version(spec.get("version"))
            if not version_value:
                raise ManifestError(f"Motor '{name}' sem versão.")
            spec["version"] = version_value
            engines_out[name] = spec
    out["engines"] = engines_out
    out["notes"] = str(data.get("notes") or "")
    return out


def fetch_update_manifest(
    url: str,
    *,
    timeout: float = 6.0,
    allowed_hosts: set[str] | None = None,
) -> dict[str, Any]:
    # Permite loopback apenas quando o próprio manifesto é loopback (testes locais/offline).
    # Em produção, manifestos/assets devem ser HTTPS em hosts permitidos (GitHub).
    eff_hosts = set(ALLOWED_UPDATE_HOSTS) if allowed_hosts is None else set(allowed_hosts)
    try:
        from urllib.parse import urlparse as _urlparse
        host = (_urlparse(str(url or "")).hostname or "").strip().lower()
        if host in {"127.0.0.1", "localhost", "::1"}:
            eff_hosts.update({"127.0.0.1", "localhost", "::1"})
    except Exception:
        pass
    try:
        data = fetch_json(url, timeout=timeout, retries=1, allowed_hosts=eff_hosts, require_https=True)
    except (DownloadError, ManifestError) as e:
        raise UpdateError(str(e)) from e
    try:
        return validate_manifest(data, manifest_url=url, allowed_hosts=eff_hosts)
    except ManifestError as e:
        raise UpdateError(str(e)) from e


def app_launcher_version() -> str:
    return LAUNCHER_VERSION


class AppUpdater:
    def __init__(
        self,
        paths: LauncherPaths,
        state: LauncherState,
        *,
        logger: logging.Logger | None = None,
        status_cb: Callable[[str], None] | None = None,
        progress_cb: Callable[[int, int], None] | None = None,
        allowed_hosts: set[str] | None = None,
        require_https: bool = True,
    ) -> None:
        self.paths = paths
        self.state = state
        self.log = logger or logging.getLogger("cortes.launcher")
        self.status_cb = status_cb or (lambda _msg: None)
        self.progress_cb = progress_cb
        self.allowed_hosts = allowed_hosts
        self.require_https = require_https

    def app_dir_for(self, version: str) -> Path:
        return self.paths.app_root / normalize_version(version)

    def is_valid_app_dir(self, path: Path) -> bool:
        return path.is_dir() and all((path / rel).is_file() for rel in REQUIRED_APP_FILES)

    def current_app_dir(self) -> Path | None:
        version = self.state.installed_version
        if not version:
            return None
        path = self.app_dir_for(version)
        return path if self.is_valid_app_dir(path) else None

    def ensure_app(self, manifest: dict[str, Any]) -> tuple[Path, str, bool]:
        version = manifest["version"]
        target = self.app_dir_for(version)
        if self.is_valid_app_dir(target):
            changed = self.state.installed_version != version
            if changed:
                previous = self._rollback_candidate(exclude=version)
                self.state.previous_version = previous
                self.state.installed_version = version
                self.state.save(self.paths.state_file)
            return target, version, changed

        spec = manifest["app"]
        self.status_cb(f"Baixando atualização v{version}...")
        archive_name = f"app-{version}.zip"
        archive = self.paths.downloads_dir / archive_name
        try:
            download_file(
                spec["url"],
                archive,
                expected_sha256=spec.get("sha256"),
                expected_size=spec.get("size"),
                progress=self.progress_cb,
                allowed_hosts=self.allowed_hosts,
                require_https=self.require_https,
            )
        except DownloadError as e:
            raise UpdateError(f"Falha ao baixar o pacote do app: {e}") from e

        staging = self.paths.staging_dir / f"app-{version}-{uuid.uuid4().hex[:8]}"
        if staging.exists():
            rmtree_safe(staging)
        staging.mkdir(parents=True, exist_ok=True)
        try:
            safe_extract_zip(archive, staging)
        except Exception as e:  # noqa: BLE001
            rmtree_safe(staging)
            raise UpdateError(f"Falha ao extrair o pacote do app: {e}") from e

        if not self.is_valid_app_dir(staging):
            rmtree_safe(staging)
            raise UpdateError("Pacote do app inválido (arquivos obrigatórios ausentes).")

        previous = self._rollback_candidate(exclude=version)
        if target.exists():
            rmtree_safe(target)
        self.paths.app_root.mkdir(parents=True, exist_ok=True)
        os.replace(staging, target)
        if not self.is_valid_app_dir(target):
            raise UpdateError("Falha ao ativar o pacote do app.")
        self.state.previous_version = previous
        self.state.installed_version = version
        self.state.save(self.paths.state_file)
        self.log.info("App %s preparado (anterior=%s)", version, previous or "-")
        return target, version, True

    def _rollback_candidate(self, exclude: str) -> str:
        candidates = [
            self.state.installed_version,
            self.state.last_good_version,
            self.state.previous_version,
        ]
        for version in candidates:
            if version and version != exclude and self.is_valid_app_dir(self.app_dir_for(version)):
                return version
        return ""

    def rollback(self) -> tuple[Path, str] | None:
        previous = self.state.previous_version or self.state.last_good_version
        if not previous or previous == self.state.installed_version:
            return None
        path = self.app_dir_for(previous)
        if not self.is_valid_app_dir(path):
            return None
        self.log.warning("Rollback do app para v%s", previous)
        self.state.installed_version = previous
        self.state.previous_version = ""
        self.state.save(self.paths.state_file)
        return path, previous

    def confirm_active(self) -> None:
        version = self.state.installed_version
        if not version:
            return
        changed = self.state.last_good_version != version or bool(self.state.previous_version)
        self.state.last_good_version = version
        self.state.previous_version = ""
        if changed:
            self.state.save(self.paths.state_file)
        self.cleanup_old_versions()

    def cleanup_old_versions(self) -> None:
        keep = {self.state.installed_version, self.state.last_good_version, self.state.previous_version}
        keep.discard("")
        try:
            for child in self.paths.app_root.iterdir():
                if child.is_dir() and child.name not in keep and not child.name.startswith("."):
                    rmtree_safe(child)
        except OSError:
            pass


def launcher_update_available(manifest: dict[str, Any], current_version: str = LAUNCHER_VERSION) -> bool:
    spec = manifest.get("launcher")
    if not isinstance(spec, dict):
        return False
    target = normalize_version(spec.get("version") or manifest.get("version"))
    return is_newer(target, current_version)


def download_launcher_update(
    manifest: dict[str, Any],
    paths: LauncherPaths,
    *,
    progress_cb: Callable[[int, int], None] | None = None,
    logger: logging.Logger | None = None,
    allowed_hosts: set[str] | None = None,
    require_https: bool = True,
) -> Path:
    spec = manifest.get("launcher")
    if not isinstance(spec, dict) or not spec.get("url"):
        raise UpdateError("Manifesto não informa pacote do lançador.")
    target = paths.install_dir / "CortesTURBO.update.exe"
    try:
        download_file(
            spec["url"],
            target,
            expected_sha256=spec.get("sha256"),
            expected_size=spec.get("size"),
            progress=progress_cb,
            retries=3,
            allowed_hosts=allowed_hosts,
            require_https=require_https,
        )
    except DownloadError as e:
        raise UpdateError(f"Falha ao baixar atualização do lançador: {e}") from e
    (logger or logging.getLogger("cortes.launcher")).info("Lançador atualizado baixado em %s", target)
    return target


def min_launcher_compatible(manifest: dict[str, Any], current_version: str = LAUNCHER_VERSION) -> bool:
    minimum = normalize_version(manifest.get("min_launcher") or "")
    if not minimum or not is_stable_version(minimum):
        return False
    try:
        return not is_newer(minimum, current_version)
    except Exception:  # noqa: BLE001
        return False

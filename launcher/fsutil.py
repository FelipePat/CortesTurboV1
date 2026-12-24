from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

USER_AGENT = "CortesTURBO-Updater/0.6"
STABLE_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


class DownloadError(RuntimeError):
    pass


class ManifestError(RuntimeError):
    pass


def normalize_version(value: Any) -> str:
    text = str(value or "").strip()
    if text.lower().startswith("v"):
        text = text[1:]
    return text


def is_stable_version(value: Any) -> bool:
    return bool(STABLE_VERSION_RE.fullmatch(normalize_version(value)))


def version_key(value: Any) -> tuple[int, int, int]:
    text = normalize_version(value)
    match = STABLE_VERSION_RE.fullmatch(text)
    if not match:
        raise ValueError(f"Versão estável inválida: {value!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def is_newer(candidate: Any, current: Any) -> bool:
    try:
        return version_key(candidate) > version_key(current)
    except ValueError:
        return False


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def atomic_write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def fetch_text(url: str, *, timeout: float = 8.0, retries: int = 1) -> str:
    headers = {
        "User-Agent": USER_AGENT,
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }
    last_error: Exception | None = None
    attempts = max(1, retries)
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                charset = resp.headers.get_content_charset() or "utf-8"
                return raw.decode(charset, errors="replace")
        except Exception as e:  # noqa: BLE001
            last_error = e
            if attempt + 1 < attempts:
                time.sleep(0.5 * (attempt + 1))
    raise DownloadError(f"Falha ao buscar {url}: {last_error}")


def fetch_json(url: str, *, timeout: float = 8.0, retries: int = 1) -> dict[str, Any]:
    text = fetch_text(url, timeout=timeout, retries=retries)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ManifestError(f"Resposta não é JSON válido ({url}): {e}") from e
    if not isinstance(data, dict):
        raise ManifestError(f"JSON inválido em {url}: esperado objeto.")
    return data


def _remove_file(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def _valid_download(path: Path, expected_sha256: str | None, expected_size: int | None) -> bool:
    if not path.exists() or not path.is_file():
        return False
    if expected_size is not None:
        try:
            if path.stat().st_size != int(expected_size):
                return False
        except (OSError, ValueError, TypeError):
            return False
    if expected_sha256:
        try:
            return sha256_file(path).lower() == str(expected_sha256).strip().lower()
        except OSError:
            return False
    return True


def download_file(
    url: str,
    dest: Path,
    *,
    expected_sha256: str | None = None,
    expected_size: int | None = None,
    progress: Callable[[int, int], None] | None = None,
    retries: int = 3,
    timeout: float = 30.0,
    chunk_size: int = 256 * 1024,
    resume: bool = True,
) -> Path:
    """Baixa para dest via .part com retomada, tamanho e SHA-256 opcionais."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and _valid_download(dest, expected_sha256, expected_size):
        if progress:
            try:
                progress(dest.stat().st_size, expected_size or dest.stat().st_size)
            except Exception:  # noqa: BLE001
                pass
        return dest

    part = dest.with_name(dest.name + ".part")
    if not resume and part.exists():
        _remove_file(part)

    last_error: Exception | None = None
    attempts = max(1, retries)
    for attempt in range(attempts):
        try:
            existing = part.stat().st_size if part.exists() else 0
            headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
            if existing and resume:
                headers["Range"] = f"bytes={existing}-"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                append = False
                if existing and status == 206:
                    append = True
                    total = expected_size or 0
                    content_range = resp.headers.get("Content-Range", "")
                    m = re.search(r"/(\d+)$", content_range)
                    if m:
                        total = int(m.group(1))
                    downloaded = existing
                    mode = "ab"
                else:
                    downloaded = 0
                    length = resp.headers.get("Content-Length")
                    total = int(length) if length and length.isdigit() else (expected_size or 0)
                    mode = "wb"
                if expected_size and total and total != int(expected_size):
                    # Pode ser apenas o tamanho restante em um 206; validamos no final.
                    pass
                with part.open(mode) as out:
                    while True:
                        chunk = resp.read(chunk_size)
                        if not chunk:
                            break
                        out.write(chunk)
                        downloaded += len(chunk)
                        if progress:
                            try:
                                progress(downloaded, total or expected_size or 0)
                            except Exception:  # noqa: BLE001
                                pass

            if expected_sha256:
                actual = sha256_file(part)
                if actual.lower() != str(expected_sha256).strip().lower():
                    _remove_file(part)
                    raise DownloadError(f"SHA-256 inválido para {dest.name}: obtido {actual}")
            if expected_size is not None:
                actual_size = part.stat().st_size
                if actual_size != int(expected_size):
                    raise DownloadError(
                        f"Tamanho inválido para {dest.name}: obtido {actual_size}, esperado {expected_size}"
                    )
            os.replace(part, dest)
            return dest
        except urllib.error.HTTPError as e:
            if e.code == 416 and part.exists():
                # Range inválido: arquivo local pode já estar completo.
                if _valid_download(part, expected_sha256, expected_size):
                    os.replace(part, dest)
                    return dest
                _remove_file(part)
            last_error = e
            if e.code in {400, 401, 403, 404}:
                break
        except DownloadError as e:
            last_error = e
        except Exception as e:  # noqa: BLE001
            last_error = e
        if attempt + 1 < attempts:
            time.sleep(0.75 * (attempt + 1))
    raise DownloadError(f"Falha ao baixar {url}: {last_error}")


def safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    """Extrai zip impedindo path traversal, caminhos absolutos e symlinks."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    base = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            name = info.filename
            if not name:
                continue
            normalized = name.replace("\\", "/")
            if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
                raise ManifestError(f"Zip contém caminho absoluto: {name}")
            if ".." in Path(normalized).parts:
                raise ManifestError(f"Zip contém caminho inválido: {name}")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == stat.S_IFLNK:
                raise ManifestError(f"Zip contém symlink não permitido: {name}")
            target = (base / normalized).resolve()
            try:
                target.relative_to(base)
            except ValueError as e:
                raise ManifestError(f"Zip contém caminho fora do destino: {name}") from e
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)


def rmtree_safe(path: Path) -> None:
    def _onerror(func, p, exc_info):  # noqa: ANN001
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except Exception:  # noqa: BLE001
            pass

    if path.exists():
        shutil.rmtree(path, onerror=_onerror)

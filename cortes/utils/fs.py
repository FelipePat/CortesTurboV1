from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any


INVALID_WIN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _win_long_path_str(path: Path | str) -> str:
    r"""Retorna caminho compativel com APIs do Windows para paths longos (>260).

    No Windows, prefixa caminhos absolutos com \\?\ (ou \\?\UNC\ para UNC).
    Em outros SOs, retorna str(path) sem alteracao.
    """
    s = str(path)
    if os.name != "nt":
        return s
    if s.startswith("\\\\?\\"):
        return s
    # Caminho absoluto de drive: C:\...
    if re.match(r"^[A-Za-z]:[\\/]", s):
        abs_s = os.path.abspath(s)
        if abs_s.startswith("\\\\?\\"):
            return abs_s
        return "\\\\?\\" + abs_s
    # UNC: \\server\share\...
    if s.startswith("\\\\"):
        abs_s = os.path.abspath(s)
        if abs_s.startswith("\\\\?\\"):
            return abs_s
        return "\\\\?\\UNC\\" + abs_s.lstrip("\\")
    return s


def _path_for_os(path: Path | str) -> str:
    return _win_long_path_str(path)


def path_exists(path: Path | str) -> bool:
    try:
        return os.path.exists(_path_for_os(path))
    except OSError:
        return False


def path_is_file(path: Path | str) -> bool:
    try:
        return os.path.isfile(_path_for_os(path))
    except OSError:
        return False


def path_is_dir(path: Path | str) -> bool:
    try:
        return os.path.isdir(_path_for_os(path))
    except OSError:
        return False


def path_size(path: Path | str) -> int:
    return os.stat(_path_for_os(path)).st_size


def path_unlink(path: Path | str, *, missing_ok: bool = True) -> None:
    p = _path_for_os(path)
    try:
        os.unlink(p)
    except FileNotFoundError:
        if not missing_ok:
            raise
    except OSError:
        if missing_ok and not os.path.exists(p):
            return
        raise


def path_replace(src: Path | str, dst: Path | str) -> None:
    os.replace(_path_for_os(src), _path_for_os(dst))


def ensure_dir(path: Path) -> Path:
    os.makedirs(_path_for_os(path), exist_ok=True)
    return path


def slugify(text: str, max_len: int = 50, default: str = "clip") -> str:
    text = (text or "").strip().lower()
    text = re.sub(r"\s+", "-", text)
    text = INVALID_WIN.sub("", text)
    text = re.sub(r"[^a-z0-9\-_.]+", "-", text, flags=re.IGNORECASE)
    text = re.sub(r"-{2,}", "-", text).strip("-._")
    if not text:
        text = default
    # Limite defensivo para evitar MAX_PATH no Windows (pasta + arquivo + sufixos).
    max_len = max(16, min(int(max_len), 80))
    return text[:max_len].rstrip("-._") or default


def safe_filename(name: str, max_len: int = 120) -> str:
    name = INVALID_WIN.sub("", (name or "").strip())
    name = re.sub(r"\s+", " ", name).strip()
    if not name:
        name = "arquivo"
    max_len = max(16, min(int(max_len), 150))
    return name[:max_len].rstrip(" .") or "arquivo"


def read_text(path: Path) -> str:
    with open(_path_for_os(path), 'r', encoding='utf-8-sig') as f:
        return f.read()


def write_text_atomic(path: Path, content: str) -> None:
    ensure_dir(path.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name[:40] + ".", dir=_path_for_os(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        path_replace(tmp, path)
    finally:
        if path_exists(tmp):
            try:
                path_unlink(tmp, missing_ok=True)
            except OSError:
                pass


def write_json_atomic(path: Path, data: Any) -> None:
    write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def read_json(path: Path) -> Any:
    return json.loads(read_text(path))


def path_copy2(src: Path | str, dst: Path | str) -> str:
    return shutil.copy2(_path_for_os(src), _path_for_os(dst))


def path_rmtree(path: Path | str, *, ignore_errors: bool = False) -> None:
    shutil.rmtree(_path_for_os(path), ignore_errors=ignore_errors)


def path_read_bytes(path: Path | str) -> bytes:
    with open(_path_for_os(path), "rb") as f:
        return f.read()


def path_open_read_binary(path: Path | str):
    return open(_path_for_os(path), "rb")


def file_size(path: Path) -> int:
    try:
        return path_size(path)
    except OSError as e:
        # Não mascara erro como "arquivo vazio": caller precisa do contexto
        # (ex.: WinError 3 por MAX_PATH quando o arquivo existe no disco).
        raise OSError(f"não foi possível obter tamanho de {path}: {e}") from e


def file_size_or_zero(path: Path) -> int:
    """Retorna 0 apenas quando o arquivo não existe/inacessível sem contexto crítico."""
    try:
        return path_size(path)
    except OSError:
        return 0


def has_disk_space(path: Path, min_bytes: int = 500 * 1024 * 1024) -> bool:
    try:
        usage = shutil.disk_usage(_path_for_os(path))
        return usage.free >= min_bytes
    except OSError:
        return True

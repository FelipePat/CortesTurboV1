from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("cortes_build_runtime", ROOT / "packaging" / "build_runtime.py")
assert _SPEC and _SPEC.loader
_build_runtime = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_build_runtime)
_find_python_exe = _build_runtime._find_python_exe
_safe_extract_tar_gz = _build_runtime._safe_extract_tar_gz
_zip_tree_deterministic = _build_runtime._zip_tree_deterministic


def test_find_python_exe_prefers_top_level_over_venv_scripts(tmp_path: Path) -> None:
    top = tmp_path / "python" / "python.exe"
    nested = tmp_path / "python" / "Lib" / "venv" / "scripts" / "nt" / "python.exe"
    top.parent.mkdir(parents=True)
    nested.parent.mkdir(parents=True)
    top.write_bytes(b"top")
    nested.write_bytes(b"nested")
    assert _find_python_exe(tmp_path) == top
    top.unlink()
    assert _find_python_exe(tmp_path) == nested


def test_safe_extract_tar_rejects_traversal_and_links(tmp_path: Path) -> None:
    import io
    import tarfile

    def make_tar(path: Path, kind: str) -> None:
        with tarfile.open(path, "w:gz") as tf:
            info = tarfile.TarInfo("evil.txt" if kind == "traversal" else "link.txt")
            if kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = "target"
            elif kind == "traversal":
                info.name = "../evil.txt"
                info.size = 0
            tf.addfile(info, io.BytesIO(b"") if info.isfile() else None)

    for kind in ("traversal", "symlink"):
        archive = tmp_path / f"{kind}.tar.gz"
        make_tar(archive, kind)
        with pytest.raises(Exception):
            _safe_extract_tar_gz(archive, tmp_path / f"out-{kind}")
        assert not (tmp_path / "evil.txt").exists()

    good = tmp_path / "good.tar.gz"
    with tarfile.open(good, "w:gz") as tf:
        data = b"print('ok')"
        info = tarfile.TarInfo("python/python.exe")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    dest = tmp_path / "good-out"
    _safe_extract_tar_gz(good, dest)
    assert (dest / "python" / "python.exe").read_bytes() == b"print('ok')"


def test_zip_tree_deterministic(tmp_path: Path) -> None:
    src = tmp_path / "src"
    (src / "b").mkdir(parents=True)
    (src / "a.txt").write_text("a", encoding="utf-8")
    (src / "b" / "c.txt").write_text("c", encoding="utf-8")
    z1 = tmp_path / "z1.zip"
    z2 = tmp_path / "z2.zip"
    _zip_tree_deterministic(src, z1)
    _zip_tree_deterministic(src, z2)
    assert z1.read_bytes() == z2.read_bytes()
    import zipfile

    with zipfile.ZipFile(z1) as zf:
        assert zf.namelist() == ["a.txt", "b/", "b/c.txt"]

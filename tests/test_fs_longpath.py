from __future__ import annotations

import os
from pathlib import Path

import pytest

from cortes.utils import fs
from cortes.utils.fs import _win_long_path_str, file_size, path_exists, path_size, slugify


def test_slugify_caps_long_titles() -> None:
    slug = slugify('A' * 300, max_len=50)
    assert len(slug) <= 50
    assert slug


def test_slugify_default_is_safe_for_windows_paths() -> None:
    slug = slugify('Palavra ' * 80)
    assert 16 <= len(slug) <= 80


def test_safe_filename_caps_length() -> None:
    name = fs.safe_filename('nome ' * 100, max_len=120)
    assert len(name) <= 120
    assert name


def test_win_long_path_str_prefixes_drive_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fs.os, 'name', 'nt', raising=False)
    p = r'D:\very\long\path\file.tmp.mp4'
    got = _win_long_path_str(p)
    assert got.startswith('\\\\?\\')
    assert got.endswith('file.tmp.mp4')


def test_win_long_path_str_prefixes_unc_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fs.os, 'name', 'nt', raising=False)
    got = _win_long_path_str(r'\\server\share\pasta\arquivo.mp4')
    assert got.startswith('\\\\?\\UNC\\')
    assert got.endswith('arquivo.mp4')


def test_win_long_path_str_noop_on_non_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fs.os, 'name', 'posix', raising=False)
    p = '/tmp/arquivo.mp4'
    assert _win_long_path_str(p) == p


def test_path_exists_uses_long_path_helper(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, str] = {}

    def fake_exists(p: str) -> bool:
        seen['p'] = p
        return True

    monkeypatch.setattr(fs.os.path, 'exists', fake_exists)
    monkeypatch.setattr(fs, '_win_long_path_str', lambda p: 'XXLONG:' + str(p))
    assert path_exists(Path('abc')) is True
    assert seen['p'] == 'XXLONG:abc'


def test_file_size_uses_long_path_helper(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, str] = {}

    class S:
        st_size = 123

    def fake_stat(p: str):
        seen['p'] = p
        return S()

    monkeypatch.setattr(fs.os, 'stat', fake_stat)
    monkeypatch.setattr(fs, '_win_long_path_str', lambda p: 'XXLONG:' + str(p))
    assert path_size('abc') == 123
    assert seen['p'] == 'XXLONG:abc'


def test_file_size_raises_with_context(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    target = tmp_path / 'nao_existe.mp4'

    def boom(p: str):
        raise OSError(3, 'path not found', p)

    monkeypatch.setattr(fs.os, 'stat', boom)
    with pytest.raises(OSError) as exc:
        file_size(target)
    msg = str(exc.value)
    assert 'não foi possível obter tamanho' in msg
    assert str(target) in msg


def test_ensure_dir_uses_long_path_helper(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, object] = {}
    real_makedirs = os.makedirs

    def fake_makedirs(p: str, exist_ok: bool = False):
        seen['p'] = p
        seen['exist_ok'] = exist_ok
        return real_makedirs(tmp_path, exist_ok=True)

    monkeypatch.setattr(fs.os, 'makedirs', fake_makedirs)
    monkeypatch.setattr(fs, '_win_long_path_str', lambda p: 'XXLONG:' + str(p))
    fs.ensure_dir(Path('sub/dir'))
    assert str(seen['p']).replace('\\', '/').endswith('sub/dir')
    assert str(seen['p']).startswith('XXLONG:')
    assert seen['exist_ok'] is True

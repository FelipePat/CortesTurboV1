from __future__ import annotations

import logging
from pathlib import Path

import pytest

from launcher.migrate import DataImportError, import_legacy_data


def test_import_legacy_data_copies_without_deleting_or_overwriting(tmp_path: Path) -> None:
    src = tmp_path / "repo"
    (src / "output" / "job1").mkdir(parents=True)
    (src / "output" / "job1" / "manifest.json").write_text('{"a": 1}', encoding="utf-8")
    (src / "output" / "job1" / "copy.mp4").write_bytes(b"video")
    (src / "jobs").mkdir()
    (src / "jobs" / "prompt.txt").write_text("prompt", encoding="utf-8")
    (src / "assets" / "musicas").mkdir(parents=True)
    (src / "assets" / "musicas" / "bgm.mp3").write_bytes(b"mp3")
    (src / "assets" / "musicas" / "existente.mp3").write_bytes(b"novo")

    data = tmp_path / "data"
    data.mkdir()
    (data / "assets" / "musicas").mkdir(parents=True)
    # Destino existente não pode ser sobrescrito.
    (data / "assets" / "musicas" / "existente.mp3").write_bytes(b"antigo")

    stats = import_legacy_data(src, data, logging.getLogger("test.migrate"))
    assert stats["found_dirs"] == ["output", "jobs", "assets"]
    assert stats["copied"] == 4
    assert stats["skipped"] == 1
    assert stats["failed"] == 0
    assert stats["bytes"] == len(b'{"a": 1}') + len(b"video") + len(b"prompt") + len(b"mp3")
    assert (data / "output" / "job1" / "manifest.json").read_text(encoding="utf-8") == '{"a": 1}'
    assert (data / "assets" / "musicas" / "existente.mp3").read_bytes() == b"antigo"
    # Originais intactos.
    assert (src / "output" / "job1" / "copy.mp4").read_bytes() == b"video"
    assert (src / "jobs" / "prompt.txt").read_text(encoding="utf-8") == "prompt"

    again = import_legacy_data(src, data)
    assert again["copied"] == 0
    assert again["skipped"] == 5


def test_import_legacy_data_rejects_missing_source(tmp_path: Path) -> None:
    with pytest.raises(DataImportError):
        import_legacy_data(tmp_path / "nao-existe", tmp_path / "data")

from __future__ import annotations

import os
from pathlib import Path

from cortes.utils.deps import quick_engine_status
from cortes.utils.engines import (
    ensure_managed_path,
    ffmpeg_exe,
    ffprobe_exe,
    probe_command,
    yt_dlp_base_cmd,
    yt_dlp_exe,
)


def _clear_engine_env(monkeypatch) -> None:
    for key in ("CORTES_FFMPEG", "CORTES_FFPROBE", "CORTES_YTDLP"):
        monkeypatch.delenv(key, raising=False)


def test_managed_engines_are_resolved(tmp_path: Path, monkeypatch) -> None:
    _clear_engine_env(monkeypatch)
    engines = tmp_path / "engines"
    monkeypatch.setenv("CORTES_ENGINES_DIR", str(engines))
    ffdir = engines / "ffmpeg" / "9.1" / "bin"
    ytdir = engines / "yt-dlp" / "2026.12.12"
    ffdir.mkdir(parents=True)
    ytdir.mkdir(parents=True)
    suffix = ".exe" if os.name == "nt" else ""
    ffmpeg = ffdir / f"ffmpeg{suffix}"
    ffprobe = ffdir / f"ffprobe{suffix}"
    ytdlp = ytdir / f"yt-dlp{suffix}"
    for p in (ffmpeg, ffprobe, ytdlp):
        p.write_bytes(b"fake")

    assert Path(ffmpeg_exe()) == ffmpeg
    assert Path(ffprobe_exe()) == ffprobe
    assert yt_dlp_exe() == ytdlp
    assert probe_command("ffmpeg") == [str(ffmpeg)]
    assert probe_command("ffprobe") == [str(ffprobe)]
    assert yt_dlp_base_cmd() == [str(ytdlp)]
    assert quick_engine_status() == {"ffmpeg": True, "ffprobe": True, "yt-dlp": True}


def test_env_override_has_priority(tmp_path: Path, monkeypatch) -> None:
    engines = tmp_path / "engines"
    managed_dir = engines / "ffmpeg" / "9.1" / "bin"
    managed_dir.mkdir(parents=True)
    suffix = ".exe" if os.name == "nt" else ""
    (managed_dir / f"ffmpeg{suffix}").write_bytes(b"managed")
    (managed_dir / f"ffprobe{suffix}").write_bytes(b"managed-probe")
    override = tmp_path / "custom-ffmpeg"
    override.write_bytes(b"override")
    monkeypatch.setenv("CORTES_ENGINES_DIR", str(engines))
    monkeypatch.setenv("CORTES_FFMPEG", str(override))
    monkeypatch.setenv("CORTES_FFPROBE", "")
    monkeypatch.delenv("CORTES_YTDLP", raising=False)

    assert ffmpeg_exe() == str(override)
    assert Path(ffprobe_exe()) == managed_dir / f"ffprobe{suffix}"
    # yt-dlp não existe: cai no fallback (PATH ou módulo Python), nunca vazio.
    assert yt_dlp_base_cmd()


def test_missing_engines_fall_back_to_command_name(tmp_path: Path, monkeypatch) -> None:
    _clear_engine_env(monkeypatch)
    monkeypatch.setenv("CORTES_ENGINES_DIR", str(tmp_path / "empty"))
    assert ffmpeg_exe() == "ffmpeg"
    assert ffprobe_exe() == "ffprobe"
    assert yt_dlp_exe() is None
    assert yt_dlp_base_cmd()
    assert quick_engine_status()["ffmpeg"] in {True, False}


def test_ensure_managed_path_prepends_dirs_once(tmp_path: Path, monkeypatch) -> None:
    _clear_engine_env(monkeypatch)
    engines = tmp_path / "engines"
    suffix = ".exe" if os.name == "nt" else ""
    ffdir = engines / "ffmpeg" / "9.1" / "bin"
    ytdir = engines / "yt-dlp" / "2026.12.12"
    ffdir.mkdir(parents=True)
    ytdir.mkdir(parents=True)
    for p in (
        ffdir / f"ffmpeg{suffix}",
        ffdir / f"ffprobe{suffix}",
        ytdir / f"yt-dlp{suffix}",
    ):
        p.write_bytes(b"fake")
    monkeypatch.setenv("CORTES_ENGINES_DIR", str(engines))
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "other"), str(ffdir)]))
    ensure_managed_path()
    parts = os.environ["PATH"].split(os.pathsep)
    assert parts[0] == str(ffdir)
    assert parts[1] in {str(ffdir), str(ytdir)}
    assert str(ytdir) in parts[:2]
    assert parts.count(str(ffdir)) == 1
    ensure_managed_path()
    parts2 = os.environ["PATH"].split(os.pathsep)
    assert parts2 == parts

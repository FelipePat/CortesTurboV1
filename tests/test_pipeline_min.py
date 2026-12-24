from __future__ import annotations

from pathlib import Path

from cortes.config import RenderConfig
from cortes.media.ffmpeg import build_cut_command
from cortes.models import VideoJob
from cortes.pipeline.runner import run_job


def test_build_cut_command_long_and_short(tmp_path: Path) -> None:
    src = tmp_path / "src.mp4"
    src.write_bytes(b"")
    out = tmp_path / "out.mp4"
    cfg = RenderConfig()

    long_spec = build_cut_command(
        source=src,
        output=out,
        start_sec=10.0,
        duration_sec=30.0,
        config=cfg,
        kind="long",
        has_audio=True,
    )
    cmd = long_spec.cmd
    assert Path(cmd[0]).name.lower().startswith("ffmpeg")
    assert "-ss" in cmd and "10.000" in cmd
    assert "-t" in cmd and "30.000" in cmd
    assert str(out) == cmd[-1]
    assert not any("1080:1920" in str(x) for x in cmd)

    short_spec = build_cut_command(
        source=src,
        output=out,
        start_sec=5.0,
        duration_sec=20.0,
        config=cfg,
        kind="short",
        has_audio=True,
    )
    scmd = short_spec.cmd
    assert any("1080:1920" in str(x) or "scale=1080:1920" in str(x) for x in scmd)
    assert str(out) == scmd[-1]


def test_run_job_dry_run_parses_clips_without_render(tmp_path: Path) -> None:
    source = tmp_path / "fonte.mp4"
    source.write_bytes(b"fake")
    gemini = tmp_path / "gemini.txt"
    gemini.write_text(
        "## Shorts (9:16)\n"
        "- Título: Teste curto\n"
        "  Tempo: 00:10 - 00:30\n"
        "  Hook: Gancho\n"
        "  Contexto: contexto\n\n"
        "## Cortes longos (16:9)\n"
        "- Título: Teste longo\n"
        "  Tempo: 01:00 - 02:00\n",
        encoding="utf-8",
    )
    out_base = tmp_path / "output"

    job = VideoJob(url="", gemini_text=gemini.read_text(encoding="utf-8"), source_file=str(source), only="all")
    result = run_job(job, output_base=out_base, config=RenderConfig(), dry_run=True, force=False, verbose=False)

    assert result["dry_run"] is True
    assert len(result["clips"]) == 2
    ids = {c["id"] for c in result["clips"]}
    assert ids == {"S001", "L001"}
    assert result["errors"] == []
    assert Path(result["parsed"]).exists()
    mp4s = list(out_base.rglob("*.mp4"))
    assert mp4s == []

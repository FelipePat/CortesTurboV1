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

def test_build_subtitle_burn_command_shares_filter_with_single_pass(tmp_path: Path) -> None:
    from cortes.media.ffmpeg import build_subtitle_burn_command, build_subtitles_filter

    src = tmp_path / "src.mp4"
    out = tmp_path / "out.mp4"
    ass = tmp_path / "clip.ass"
    cfg = RenderConfig()
    spec = build_subtitle_burn_command(src, out, ass, cfg)
    cmd = spec.cmd
    assert Path(cmd[0]).name.lower().startswith("ffmpeg")
    assert str(src) in cmd and str(out) == cmd[-1]
    assert "-c:a" in cmd and cmd[cmd.index("-c:a") + 1] == "copy"
    filt = build_subtitles_filter(ass)
    assert filt.startswith("subtitles=")
    assert any(filt == x for x in cmd)

    cut = build_cut_command(source=src, output=out, start_sec=0.0, duration_sec=5.0, config=cfg, kind="short", subtitles_ass_path=ass)
    assert any(filt in str(x) for x in cut.cmd)


def test_run_job_fallback_2pass_uses_unified_burn_command(tmp_path: Path, monkeypatch) -> None:
    import json

    from cortes.media.probe import MediaInfo
    from cortes.utils.subprocessx import CmdResult
    import cortes.pipeline.runner as runner

    source = tmp_path / "fonte.mp4"
    source.write_bytes(b"fake")
    gemini = tmp_path / "gemini.txt"
    gemini.write_text("## Shorts (9:16)\n- Título: Teste curto\n  Tempo: 00:01 - 00:05\n", encoding="utf-8")
    out_base = tmp_path / "output"

    monkeypatch.setattr(runner, "check_all", lambda: [])
    monkeypatch.setattr(runner, "missing_required", lambda statuses: [])
    monkeypatch.setattr(runner, "probe_media", lambda p: MediaInfo(path=Path(p), duration_sec=30.0, width=854, height=480, fps=30.0, has_audio=True))

    calls: list[list[str]] = []

    def fake_run_ffmpeg(cmd, timeout=3600):
        calls.append(list(cmd))
        out_path = Path(cmd[-1])
        if out_path.suffix == ".wav":
            return CmdResult(cmd=list(cmd), returncode=1, stdout="", stderr="falha na extracao de audio")
        out_path.write_bytes(b"mp4data")
        return CmdResult(cmd=list(cmd), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(runner, "run_ffmpeg", fake_run_ffmpeg)

    def fake_generate_subs(media_path, clip_dir, config):
        ass = Path(clip_dir) / "clip.ass"
        ass.write_text("[Script Info]\n", encoding="utf-8")
        return {"ok": True, "ass_path": str(ass), "words_count": 3}

    monkeypatch.setattr(runner, "generate_subtitles_for_clip", fake_generate_subs)
    monkeypatch.setattr(runner, "run_cmd", lambda cmd, timeout=60: CmdResult(cmd=list(cmd), returncode=0, stdout="{}", stderr=""))

    cfg = RenderConfig(subs_enabled=True, thumbnails_enabled=False, bgm_enabled=False, smart_crop_enabled=False, short_crop="center")
    job = VideoJob(url="", gemini_text=gemini.read_text(encoding="utf-8"), source_file=str(source), only="short")
    result = runner.run_job(job, output_base=out_base, config=cfg, dry_run=False, force=False, verbose=False)

    assert result["processed"] == 1
    assert result["failed"] == 0
    assert len(calls) >= 3
    burn_cmd = calls[-1]
    assert Path(burn_cmd[-1]).name == "clip.subbed.tmp.mp4"
    assert any(str(x).startswith("subtitles=") for x in burn_cmd), burn_cmd
    manifest = json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))
    entry = manifest["clips"]["S001"]
    assert entry["status"] == "done"
    assert entry["shorts_v1"]["subtitles_status"] == "burned_fallback_2pass"
from __future__ import annotations

import json
from pathlib import Path

import pytest

from cortes.config import RenderConfig, SUPPORTED_SHORT_LAYOUT_BOTTOMS, SUPPORTED_SHORT_LAYOUTS
from cortes.media.ffmpeg import (
    build_cut_command,
    build_short_layout_filter_complex,
    escape_drawtext_textfile_text,
    normalize_short_title,
    validate_short_bottom_color,
)
from cortes.media.subtitles import effective_subs_margin_v
from cortes.paths import resolve_broll_dir


def test_split_layout_defaults_preserve_fill() -> None:
    cfg = RenderConfig()
    assert cfg.short_layout == "fill"
    assert cfg.short_layout_bottom == "blur"
    assert cfg.short_broll_dir == "assets/broll"
    assert cfg.short_title_text == ""
    assert cfg.short_title_font == "Arial"
    assert cfg.short_title_fontsize == 72
    assert cfg.short_bottom_color == "black"
    assert "fill" in SUPPORTED_SHORT_LAYOUTS and "split_top" in SUPPORTED_SHORT_LAYOUTS
    assert SUPPORTED_SHORT_LAYOUT_BOTTOMS == {"blur", "broll", "title", "solid"}


def test_resolve_broll_dir_relative_to_data_dir(tmp_path: Path, monkeypatch) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("CORTES_DATA_DIR", str(data_dir))
    monkeypatch.delenv("CORTES_ASSETS_DIR", raising=False)
    monkeypatch.delenv("CORTES_BGM_DIR", raising=False)
    assert resolve_broll_dir("assets/broll") == (data_dir / "assets" / "broll").resolve()
    absdir = tmp_path / "broll_abs"
    assert resolve_broll_dir(str(absdir)) == absdir


def test_fill_filter_complex_unchanged_shape(tmp_path: Path) -> None:
    cfg = RenderConfig()
    fc = build_short_layout_filter_complex(cfg, crop_x_expr=None, crop_y_expr=None)
    assert fc.startswith("[0:v]scale=1080:1920:")
    assert "crop=1080:1920" in fc
    assert "[vout]" in fc
    assert "overlay=" not in fc
    # build_cut_command fill should map single video input and no broll
    src = tmp_path / "src.mp4"; src.write_bytes(b"")
    out = tmp_path / "out.mp4"
    cmd = build_cut_command(src, out, 0.0, 5.0, cfg, kind="short", has_audio=True).cmd
    assert "-filter_complex" in cmd
    assert not any("broll" in str(x).lower() for x in cmd)
    assert cmd.count("-i") == 1


def test_split_top_blur_builds_canvas_and_areas() -> None:
    cfg = RenderConfig(short_layout="split_top", short_layout_bottom="blur")
    fc = build_short_layout_filter_complex(cfg)
    assert "color=c=black:s=1080x1920:r=30" in fc
    assert "scale=1080:960" in fc
    assert "crop=1080:960" in fc
    assert "overlay=0:960" in fc
    assert "overlay=0:0" in fc
    assert "boxblur=20:2" in fc
    assert fc.endswith("[vpre]format=yuv420p[vout]")


def test_split_top_broll_uses_input_and_no_audio_map(tmp_path: Path) -> None:
    cfg = RenderConfig(short_layout="split_top", short_layout_bottom="broll")
    fc = build_short_layout_filter_complex(cfg, broll_input="[1:v]")
    assert "[1:v]scale=1080:960" in fc
    assert "boxblur" not in fc
    src = tmp_path / "src.mp4"; src.write_bytes(b"")
    broll = tmp_path / "broll.mp4"; broll.write_bytes(b"")
    out = tmp_path / "out.mp4"
    cmd = build_cut_command(src, out, 0.0, 5.0, cfg, kind="short", has_audio=True, broll_path=broll).cmd
    # two inputs: source + broll
    assert cmd.count("-i") == 2
    assert str(broll) in cmd
    assert "-map" in cmd
    # only original audio mapped
    maps = [cmd[i+1] for i,x in enumerate(cmd) if x == "-map"]
    assert "0:a:0?" in maps
    assert "1:a" not in " ".join(maps)
    assert "1:a:0?" not in maps


def test_split_top_title_uses_textfile(tmp_path: Path) -> None:
    cfg = RenderConfig(short_layout="split_top", short_layout_bottom="title", short_title_fontsize=72, short_title_font="Arial")
    tf = tmp_path / "title.txt"
    tf.write_text("Ola: \"teste\" 100%", encoding="utf-8")
    fc = build_short_layout_filter_complex(cfg, title_textfile=tf)
    assert "drawtext=" in fc
    assert "textfile='" in fc
    assert "fontsize=72" in fc
    assert "Ola" not in fc  # text is in file, not inline


def test_split_top_solid_validates_color() -> None:
    cfg = RenderConfig(short_layout="split_top", short_layout_bottom="solid", short_bottom_color="#112233")
    fc = build_short_layout_filter_complex(cfg)
    assert "color=c=#112233:s=1080x960" in fc
    with pytest.raises(ValueError):
        validate_short_bottom_color("red;rm -rf")


def test_effective_subs_margin_v_split_and_fill() -> None:
    cfg = RenderConfig(subs_margin_v=320, short_layout="fill")
    mv, clamped = effective_subs_margin_v(cfg, layout="fill", height=1920)
    assert mv == 320 and clamped is False
    mv2, clamped2 = effective_subs_margin_v(cfg, layout="split_top", height=1920)
    assert mv2 == 1280 and clamped2 is False
    cfg2 = RenderConfig(subs_margin_v=900, short_layout="split_top")
    mv3, clamped3 = effective_subs_margin_v(cfg2, layout="split_top", height=1920)
    assert mv3 == 1800 and clamped3 is True


def test_normalize_short_title_limits() -> None:
    assert normalize_short_title("  Ola   mundo  \n") == "Ola mundo"
    long = "a" * 200
    out = normalize_short_title(long, max_len=120)
    assert len(out) == 120
    assert out.endswith("...")


def test_build_cut_command_bgm_index_with_broll(tmp_path: Path) -> None:
    cfg = RenderConfig(short_layout="split_top", short_layout_bottom="broll", bgm_enabled=True)
    src = tmp_path / "src.mp4"; src.write_bytes(b"")
    broll = tmp_path / "broll.mp4"; broll.write_bytes(b"")
    bgm = tmp_path / "bgm.mp3"; bgm.write_bytes(b"")
    out = tmp_path / "out.mp4"
    cmd = build_cut_command(src, out, 0.0, 5.0, cfg, kind="short", has_audio=True, broll_path=broll, bgm_path=bgm).cmd
    # inputs: source, broll, bgm
    assert cmd.count("-i") == 3
    filter_complex = cmd[cmd.index("-filter_complex") + 1]
    assert "[2:a]" in filter_complex  # bgm moved to input 2
    assert "amix" in filter_complex
    maps = [cmd[i+1] for i,x in enumerate(cmd) if x == "-map"]
    assert "[vout]" in maps and "[aout]" in maps
    assert "0:a:0?" not in maps


def test_broll_missing_gives_clear_error_and_no_done(tmp_path: Path, monkeypatch) -> None:
    from cortes.media.probe import MediaInfo
    from cortes.models import VideoJob
    from cortes.pipeline.runner import run_job
    from cortes.utils.subprocessx import CmdResult
    import cortes.pipeline.runner as runner

    source = tmp_path / "fonte.mp4"; source.write_bytes(b"fake")
    gemini = tmp_path / "gemini.txt"
    gemini.write_text("## Shorts (9:16)\n- Titulo: Teste curto\n  Tempo: 00:01 - 00:05\n", encoding="utf-8")
    out_base = tmp_path / "output"
    broll_dir = tmp_path / "broll_empty"; broll_dir.mkdir()

    monkeypatch.setattr(runner, "check_all", lambda: [])
    monkeypatch.setattr(runner, "missing_required", lambda statuses: [])
    monkeypatch.setattr(runner, "probe_media", lambda p: MediaInfo(path=Path(p), duration_sec=30.0, width=854, height=480, fps=30.0, has_audio=True))

    cfg = RenderConfig(short_layout="split_top", short_layout_bottom="broll", short_broll_dir=str(broll_dir), thumbnails_enabled=False, subs_enabled=False)
    job = VideoJob(url="", gemini_text=gemini.read_text(encoding="utf-8"), source_file=str(source), only="short")
    result = run_job(job, output_base=out_base, config=cfg, dry_run=False, force=False, verbose=False)
    assert result["failed"] == 1
    manifest = json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))
    clip = manifest["clips"]["S001"]
    assert clip["status"] == "failed"
    assert "B-roll" in (clip.get("error") or "")
    assert str(broll_dir) in (clip.get("error") or "")
    assert not any(p.suffix == ".mp4" and p.name != "fonte.mp4" for p in out_base.rglob("*.mp4"))


def test_split_manifest_records_layout_and_subs_margin(tmp_path: Path, monkeypatch) -> None:
    from cortes.media.probe import MediaInfo
    from cortes.models import VideoJob
    from cortes.pipeline.runner import run_job
    from cortes.utils.subprocessx import CmdResult
    import cortes.pipeline.runner as runner

    source = tmp_path / "fonte.mp4"; source.write_bytes(b"fake")
    gemini = tmp_path / "gemini.txt"
    gemini.write_text("## Shorts (9:16)\n- Titulo: Teste curto\n  Tempo: 00:01 - 00:05\n", encoding="utf-8")
    out_base = tmp_path / "output"

    monkeypatch.setattr(runner, "check_all", lambda: [])
    monkeypatch.setattr(runner, "missing_required", lambda statuses: [])
    monkeypatch.setattr(runner, "probe_media", lambda p: MediaInfo(path=Path(p), duration_sec=30.0, width=854, height=480, fps=30.0, has_audio=True))

    def fake_run_ffmpeg(cmd, timeout=3600):
        out_path = Path(cmd[-1])
        out_path.write_bytes(b"mp4data")
        return CmdResult(cmd=list(cmd), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(runner, "run_ffmpeg", fake_run_ffmpeg)
    monkeypatch.setattr(runner, "run_cmd", lambda cmd, timeout=60: CmdResult(cmd=list(cmd), returncode=0, stdout="{}", stderr=""))

    cfg = RenderConfig(short_layout="split_top", short_layout_bottom="blur", thumbnails_enabled=False, subs_enabled=False)
    job = VideoJob(url="", gemini_text=gemini.read_text(encoding="utf-8"), source_file=str(source), only="short")
    result = run_job(job, output_base=out_base, config=cfg, dry_run=False, force=False, verbose=False)
    manifest = json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))
    clip = manifest["clips"]["S001"]
    assert clip["status"] == "done"
    assert clip["shorts_v1"]["layout"]["mode"] == "split_top"
    assert clip["shorts_v1"]["layout"]["bottom"] == "blur"
    assert manifest["config"]["short_layout"] == "split_top"
    assert manifest["config"]["short_layout_bottom"] == "blur"

def test_escape_drawtext_textfile_text_escapes_percent_and_backslash() -> None:
    assert escape_drawtext_textfile_text("100%") == "100\\%"
    assert escape_drawtext_textfile_text("a\\b") == "a\\\\b"
    # exemplo da spec / A1
    spec = 'Teste: "ol?" 100% ? caf?/a??o'
    escaped = escape_drawtext_textfile_text(spec)
    assert "100\\%" in escaped
    assert "ol?" in escaped
    assert '"ol?"' in escaped
    assert ":" in escaped
    assert "/a??o" in escaped
    # nenhum % literal sem escape
    import re as _re
    assert not _re.search(r'(?<!\\)%', escaped)


def test_split_title_with_percent_is_escaped_and_rendered(tmp_path: Path, monkeypatch) -> None:
    from cortes.media.probe import MediaInfo
    from cortes.models import VideoJob
    from cortes.pipeline.runner import run_job
    from cortes.utils.subprocessx import CmdResult
    import cortes.pipeline.runner as runner

    source = tmp_path / "fonte.mp4"; source.write_bytes(b"fake")
    gemini = tmp_path / "gemini.txt"
    gemini.write_text('## Shorts (9:16)\n- Titulo: Teste curto\n  Tempo: 00:01 - 00:05\n', encoding="utf-8")
    out_base = tmp_path / "output"

    monkeypatch.setattr(runner, "check_all", lambda: [])
    monkeypatch.setattr(runner, "missing_required", lambda statuses: [])
    monkeypatch.setattr(runner, "probe_media", lambda p: MediaInfo(path=Path(p), duration_sec=30.0, width=854, height=480, fps=30.0, has_audio=True))

    captured = {}

    def fake_run_ffmpeg(cmd, timeout=3600):
        fc = cmd[cmd.index("-filter_complex") + 1]
        import re as _re
        m = _re.search(r"textfile='([^']+)'", fc)
        if m:
            candidates = list((out_base).rglob(".title_*.txt"))
            if candidates:
                captured["textfile_content"] = candidates[0].read_text(encoding="utf-8")
                captured["textfile_name"] = candidates[0].name
        out_path = Path(cmd[-1])
        out_path.write_bytes(b"mp4data")
        return CmdResult(cmd=list(cmd), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(runner, "run_ffmpeg", fake_run_ffmpeg)
    monkeypatch.setattr(runner, "run_cmd", lambda cmd, timeout=60: CmdResult(cmd=list(cmd), returncode=0, stdout="{}", stderr=""))

    cfg = RenderConfig(
        short_layout="split_top",
        short_layout_bottom="title",
        short_title_text='Teste: "ol?" 100% ? caf?/a??o',
        thumbnails_enabled=False,
        subs_enabled=False,
    )
    job = VideoJob(url="", gemini_text=gemini.read_text(encoding="utf-8"), source_file=str(source), only="short")
    result = run_job(job, output_base=out_base, config=cfg, dry_run=False, force=False, verbose=False)
    assert result["failed"] == 0
    assert result["processed"] == 1
    assert captured.get("textfile_content")
    content = captured["textfile_content"]
    assert "100\\%" in content
    assert "ol?" in content
    assert "caf?/a??o" in content
    import re as _re
    assert not _re.search(r'(?<!\\)%', content)
    manifest = json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))
    clip = manifest["clips"]["S001"]
    assert clip["status"] == "done"
    assert "100%" in clip["shorts_v1"]["layout"]["title_text"]

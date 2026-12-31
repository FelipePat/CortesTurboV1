from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from cortes.config import RenderConfig
from cortes.media.bgm import AUDIO_EXTS, build_bgm_audio_filter, list_tracks, pick_track
from cortes.media.ffmpeg import (
    build_cut_command,
    build_subtitle_burn_command,
    build_subtitles_filter,
    build_title_drawtext,
    normalize_short_title,
    run_ffmpeg,
    validate_short_bottom_color,
)
from cortes.media.framing import build_short_video_filter, clamp
from cortes.media.probe import _parse_fps, probe_media
from cortes.media.speaker_crop import (
    FaceSample,
    _escape_ffmpeg_expr,
    _smooth_centers,
    build_crop_x_expression,
    plan_smart_crop,
)
from cortes.media.subtitles import (
    WordTS,
    _group_words,
    _sec_to_ass_time,
    _subs_style,
    ass_path_for_clip,
    build_ass_karaoke,
    effective_subs_margin_v,
    ffmpeg_escape_filter_path,
    generate_subtitles_for_clip,
    transcribe_words,
    words_cache_path_for_clip,
)
from cortes.media.thumbnails import (
    FrameCandidate,
    _candidate_times,
    _parse_signalstats,
    _sanitize_clip_text,
    _score_candidate,
    _suggest_short_text,
    _thumbnail_text_ideas,
    build_thumbnail_prompt,
    prepare_thumbnail,
    select_best_frame,
)
from cortes.models import Clip
from cortes.utils.subprocessx import CmdResult


def _clip(category: str = "short") -> Clip:
    return Clip(id="S001" if category == "short" else "L001", category=category, title="Momento S002 chave", start_sec=1.0, end_sec=5.0, hook="Isso muda tudo", context="Contexto")


class TestProbe:
    def test_parse_fps_variants(self):
        assert _parse_fps("30000/1001") == pytest.approx(29.970029, rel=1e-4)
        assert _parse_fps("30/1") == 30.0
        assert _parse_fps("0/0") == 0.0
        assert _parse_fps("24") == 24.0
        assert _parse_fps("") == 0.0
        assert _parse_fps("bad/0") == 0.0
        assert _parse_fps("nope") == 0.0

    def test_probe_media_parses_json(self, monkeypatch, tmp_path: Path):
        payload = {
            "format": {"duration": "12.5"},
            "streams": [
                {"codec_type": "video", "width": 1920, "height": 1080, "avg_frame_rate": "30/1"},
                {"codec_type": "audio"},
            ],
        }

        def fake_run_cmd(cmd, timeout=60):
            return CmdResult(cmd=list(cmd), returncode=0, stdout=json.dumps(payload), stderr="")

        monkeypatch.setattr("cortes.media.probe.run_cmd", fake_run_cmd)
        monkeypatch.setattr("cortes.media.probe.ffprobe_exe", lambda: "ffprobe")
        info = probe_media(tmp_path / "v.mp4")
        assert info.duration_sec == 12.5
        assert info.width == 1920
        assert info.height == 1080
        assert info.fps == 30.0
        assert info.has_audio is True

    def test_probe_media_raises_on_failure(self, monkeypatch, tmp_path: Path):
        def fake_run_cmd(cmd, timeout=60):
            return CmdResult(cmd=list(cmd), returncode=1, stdout="", stderr="boom")

        monkeypatch.setattr("cortes.media.probe.run_cmd", fake_run_cmd)
        monkeypatch.setattr("cortes.media.probe.ffprobe_exe", lambda: "ffprobe")
        with pytest.raises(RuntimeError, match="ffprobe falhou"):
            probe_media(tmp_path / "v.mp4")


class TestFraming:
    def test_clamp(self):
        assert clamp(5, 0, 1) == 1
        assert clamp(-1, 0, 1) == 0
        assert clamp(0.3, 0, 1) == 0.3

    def test_build_short_video_filter_modes(self):
        cfg = RenderConfig(short_crop="center")
        f = build_short_video_filter(cfg)
        assert "scale=1080:1920:force_original_aspect_ratio=increase" in f
        assert "crop=1080:1920:(in_w-1080)/2:(in_h-1920)/2" in f
        assert f.endswith("fps=30,format=yuv420p")

        cfg_left = RenderConfig(short_crop="left")
        assert "crop=1080:1920:0:" in build_short_video_filter(cfg_left)
        cfg_right = RenderConfig(short_crop="right")
        assert "(in_w-1080)" in build_short_video_filter(cfg_right)
        cfg_custom = RenderConfig(short_crop="custom", short_crop_x=0.25)
        f_custom = build_short_video_filter(cfg_custom)
        assert "0.2500" in f_custom

    def test_invalid_crop_falls_back_to_center(self):
        cfg = RenderConfig(short_crop="weird")
        f = build_short_video_filter(cfg)
        assert "(in_w-1080)/2" in f

    def test_crop_expr_overrides(self):
        cfg = RenderConfig(short_crop="center")
        f = build_short_video_filter(cfg, crop_x_expr="(in_w-out_w)*0.5", crop_y_expr="100")
        assert ":((in_w-out_w)*0.5):100," in f or "(in_w-out_w)*0.5" in f
        assert ":100," in f


class TestSpeakerCrop:
    def test_escape_ffmpeg_expr(self):
        assert _escape_ffmpeg_expr("if(lt(t,1),a,b)") == r"if(lt(t\,1)\,a\,b)"

    def test_build_crop_x_expression_empty_and_points(self):
        assert build_crop_x_expression([], 123.4) == "123.40"
        one = build_crop_x_expression([(0.0, 10.0)], 0.0)
        assert "10.00" in one
        assert r"lt(t\,0.000)" in one
        many = build_crop_x_expression([(0.0, 0.0), (1.0, 100.0), (2.0, 50.0)], 0.0)
        assert "100.00" in many
        assert "50.00" in many
        # no raw (unescaped) commas - ffmpeg filter separators must be escaped
        assert not re.search(r'(?<!\\),', many)

    def test_smooth_centers_no_samples(self):
        pts = _smooth_centers([], duration=2.0, config=RenderConfig(), frame_w=1920, crop_w=1080)
        assert pts[0] == (0.0, (1920 - 1080) / 2)
        assert pts[-1][0] == 2.0

    def test_smooth_centers_with_samples(self):
        samples = [FaceSample(t=0.0, cx=1400, cy=500, w=200, h=200, score=1.0)]
        cfg = RenderConfig(smart_crop_smooth_alpha=1.0, smart_crop_deadzone_px=0, smart_crop_max_pan_speed=99999)
        pts = _smooth_centers(samples, duration=1.0, config=cfg, frame_w=1920, crop_w=1080)
        assert len(pts) >= 2
        # target = cx - crop_w/2 = 1400-540 = 860, clamped to 840 max
        xs = [x for _, x in pts]
        assert max(xs) <= 840.0
        assert max(xs) > 400.0

    def test_plan_smart_crop_fallback_when_no_samples(self, monkeypatch, tmp_path: Path):
        import cortes.media.speaker_crop as sc

        monkeypatch.setattr(sc, "_probe_size", lambda p: (1920, 1080, 10.0))
        monkeypatch.setattr(sc, "_detect_faces_mediapipe", lambda *a, **k: [])
        monkeypatch.setattr(sc, "_detect_faces_opencv", lambda *a, **k: [])
        plan = sc.plan_smart_crop(tmp_path / "v.mp4", RenderConfig(), start_sec=0.0, duration_sec=5.0)
        assert plan["ok"] is True
        assert plan["samples"] == 0
        assert plan["method"] == "fallback-center"
        assert plan["x_expression"] == "(in_w-1080)/2"

    def test_plan_smart_crop_with_samples(self, monkeypatch, tmp_path: Path):
        import cortes.media.speaker_crop as sc

        samples = [
            FaceSample(t=0.0, cx=960, cy=500, w=200, h=200, score=1.0),
            FaceSample(t=1.0, cx=1200, cy=500, w=200, h=200, score=1.0),
        ]
        monkeypatch.setattr(sc, "_probe_size", lambda p: (1920, 1080, 10.0))
        monkeypatch.setattr(sc, "_detect_faces_mediapipe", lambda *a, **k: list(samples))
        monkeypatch.setattr(sc, "_detect_faces_opencv", lambda *a, **k: [])
        plan = sc.plan_smart_crop(tmp_path / "v.mp4", RenderConfig(), start_sec=0.0, duration_sec=2.0)
        assert plan["ok"] is True
        assert plan["method"] == "mediapipe"
        assert plan["samples"] == 2
        assert "in_w-out_w" in plan["x_expression"]
        assert not re.search(r'(?<!\\),', plan["x_expression"])
        assert plan["y_expression"] == "(in_h-out_h)/2"

class TestSubtitles:
    def test_sec_to_ass_time_and_clamp(self):
        assert _sec_to_ass_time(0) == "0:00:00.00"
        assert _sec_to_ass_time(3661.23) == "1:01:01.23"
        assert _sec_to_ass_time(-1) == "0:00:00.00"

    def test_ffmpeg_escape_filter_path(self, tmp_path: Path):
        p = tmp_path / "a b'sub.ass"
        escaped = ffmpeg_escape_filter_path(p)
        # ffmpeg filter escapes: backslashes normalized to /, then ':' and "'" escaped
        assert "\\'" in escaped
        assert "a b" in escaped
        if ":" in str(p.resolve()):
            assert "\\:" in escaped

    def test_group_words_splits_on_punctuation_and_size(self):
        words = [WordTS(0, 0.1, "Oi,"), WordTS(0.1, 0.2, "tudo"), WordTS(0.2, 0.3, "bem"), WordTS(0.3, 0.4, "?")]
        groups = _group_words(words, words_per_line=5, max_lines=2)
        assert groups[0][0].text == "Oi,"
        # punctuation forces break
        assert len(groups) >= 2

    def test_subs_style_presets_and_clamp(self):
        clean = _subs_style(RenderConfig(subs_preset="clean", subs_margin_v=320))
        assert clean["margin_v"] == 320
        minimal = _subs_style(RenderConfig(subs_preset="minimal", subs_margin_v=320))
        assert minimal["shadow"] == 0
        assert minimal["margin_v"] == 340
        karaoke = _subs_style(RenderConfig(subs_preset="karaoke", subs_words_per_line=9))
        assert karaoke["words_per_line"] == 4  # karaoke preset caps to 4, then global clamp 1..6
        # explicit margin_v override respected up to 1800
        ov = _subs_style(RenderConfig(subs_preset="clean", subs_margin_v=320), margin_v_override=2000)
        assert ov["margin_v"] == 1800

    def test_build_ass_karaoke_escapes_and_modes(self):
        words = [WordTS(0.0, 0.5, "Oi"), WordTS(0.5, 1.0, "{mundo}\\")]
        ass = build_ass_karaoke(words, RenderConfig(subs_karaoke=True, subs_words_per_line=3))
        assert "[Script Info]" in ass
        assert "Dialogue:" in ass
        assert r"{\kf" in ass
        assert "(mundo)/" in ass  # braces/backslash sanitized

        ass_plain = build_ass_karaoke(words, RenderConfig(subs_karaoke=False, subs_words_per_line=3))
        assert r"{\kf" not in ass_plain
        assert "Oi (mundo)/" in ass_plain

    def test_effective_subs_margin_v_fill_default(self):
        cfg = RenderConfig(subs_margin_v=320, short_layout="fill")
        mv, clamped = effective_subs_margin_v(cfg)
        assert mv == 320 and clamped is False

    def test_generate_subtitles_for_clip_uses_cache(self, tmp_path: Path, monkeypatch):
        import cortes.media.subtitles as subs

        clip_dir = tmp_path / "clip"
        clip_dir.mkdir()
        cache = words_cache_path_for_clip(clip_dir)
        cache.write_text(json.dumps({"words": [{"start": 0.0, "end": 0.5, "text": "Oi"}]}), encoding="utf-8")

        called = {"n": 0}

        def fake_transcribe(*a, **k):
            called["n"] += 1
            return [WordTS(0, 1, "nope")]

        monkeypatch.setattr(subs, "transcribe_words", fake_transcribe)
        res = generate_subtitles_for_clip(tmp_path / "clip.mp4", clip_dir, RenderConfig(), margin_v=1280)
        assert called["n"] == 0
        assert res["ok"] is True
        assert res["words_count"] == 1
        assert res["margin_v"] == 1280
        ass = ass_path_for_clip(clip_dir).read_text(encoding="utf-8")
        # MarginV value should be present in the Style line
        assert ",1280,1" in ass

    def test_generate_subtitles_for_clip_transcribes_and_writes_cache(self, tmp_path: Path, monkeypatch):
        import cortes.media.subtitles as subs

        clip_dir = tmp_path / "clip2"
        monkeypatch.setattr(subs, "transcribe_words", lambda *a, **k: [WordTS(0.0, 0.4, "Olá"), WordTS(0.4, 0.8, "mundo")])
        res = generate_subtitles_for_clip(tmp_path / "clip.mp4", clip_dir, RenderConfig())
        assert res["words_count"] == 2
        cache = json.loads(words_cache_path_for_clip(clip_dir).read_text(encoding="utf-8"))
        assert len(cache["words"]) == 2
        assert ass_path_for_clip(clip_dir).exists()

    def test_transcribe_words_with_mock_model(self, monkeypatch, tmp_path: Path):
        import cortes.media.subtitles as subs

        class FakeSeg:
            def __init__(self):
                self.start = 0.0
                self.end = 1.0
                self.text = "ola mundo"
                self.words = None

        class FakeModel:
            def transcribe(self, path, **opts):
                return [FakeSeg()], {}

        monkeypatch.setattr(subs, "_get_whisper_model", lambda config: (FakeModel(), "small", "cpu", "int8"))
        words = transcribe_words(tmp_path / "a.wav", RenderConfig())
        assert [w.text for w in words] == ["ola", "mundo"]
        assert words[0].start == 0.0
        assert words[-1].end <= 1.0

class TestFFmpeg:
    def test_validate_short_bottom_color(self):
        assert validate_short_bottom_color("black") == "black"
        assert validate_short_bottom_color("#AAbb00") == "#AAbb00"
        with pytest.raises(ValueError):
            validate_short_bottom_color("")
        with pytest.raises(ValueError):
            validate_short_bottom_color("red;rm")
        with pytest.raises(ValueError):
            validate_short_bottom_color("#12345")

    def test_normalize_short_title(self):
        assert normalize_short_title("  a   b  ") == "a b"
        assert normalize_short_title("x" * 10, max_len=8) == "xxxxx..."

    def test_build_subtitles_filter_escapes_path(self, tmp_path: Path):
        ass = tmp_path / "sub's.ass"
        f = build_subtitles_filter(ass)
        assert f.startswith("subtitles='")
        assert f.endswith("'")
        assert "\\:" in f or ":/" not in f.replace(":/", "")

    def test_build_subtitle_burn_command_maps_and_copy_audio(self, tmp_path: Path):
        src = tmp_path / "in.mp4"
        out = tmp_path / "out.mp4"
        ass = tmp_path / "c.ass"
        spec = build_subtitle_burn_command(src, out, ass, RenderConfig())
        cmd = spec.cmd
        assert spec.mode == "subtitle-burn"
        assert cmd[0].lower().endswith("ffmpeg") or cmd[0] == "ffmpeg"
        assert ["-map", "0:v:0"] == cmd[cmd.index("-map"):cmd.index("-map")+2]
        assert "-c:a" in cmd and cmd[cmd.index("-c:a") + 1] == "copy"
        assert any("subtitles=" in str(x) for x in cmd)
        assert cmd[-1] == str(out)

    def test_build_cut_command_fast_long_copies(self, tmp_path: Path):
        cfg = RenderConfig(mode="fast")
        src = tmp_path / "s.mp4"
        out = tmp_path / "o.mp4"
        spec = build_cut_command(src, out, 1.0, 2.0, cfg, kind="long", has_audio=True)
        cmd = spec.cmd
        assert "-c" in cmd and cmd[cmd.index("-c") + 1] == "copy"
        assert "-avoid_negative_ts" in cmd
        assert spec.mode == "fast"

    def test_build_cut_command_short_never_stream_copy(self, tmp_path: Path):
        cfg = RenderConfig(mode="fast")
        src = tmp_path / "s.mp4"
        out = tmp_path / "o.mp4"
        cmd = build_cut_command(src, out, 1.0, 2.0, cfg, kind="short", has_audio=True).cmd
        assert "copy" not in cmd

    def test_build_cut_command_no_audio(self, tmp_path: Path):
        cfg = RenderConfig()
        src = tmp_path / "s.mp4"
        out = tmp_path / "o.mp4"
        cmd = build_cut_command(src, out, 0.0, 1.0, cfg, kind="long", has_audio=False).cmd
        assert "-an" in cmd
        assert "0:a:0?" not in cmd

    def test_build_cut_command_fill_with_bgm_and_subs(self, tmp_path: Path):
        cfg = RenderConfig(bgm_enabled=True, subs_enabled=True)
        src = tmp_path / "s.mp4"
        out = tmp_path / "o.mp4"
        bgm = tmp_path / "m.mp3"
        ass = tmp_path / "c.ass"
        cmd = build_cut_command(src, out, 0.0, 5.0, cfg, kind="short", has_audio=True, bgm_path=bgm, subtitles_ass_path=ass).cmd
        assert cmd.count("-i") == 2  # source + bgm
        fc = cmd[cmd.index("-filter_complex") + 1]
        assert "subtitles=" in fc
        assert "[aout]" in fc
        maps = [cmd[i+1] for i, x in enumerate(cmd) if x == "-map"]
        assert "[vout]" in maps and "[aout]" in maps

    def test_build_cut_command_invalid_duration(self, tmp_path: Path):
        with pytest.raises(ValueError):
            build_cut_command(tmp_path / "s.mp4", tmp_path / "o.mp4", 0, 0, RenderConfig(), "long")

    def test_build_cut_command_encoders(self, tmp_path: Path):
        src = tmp_path / "s.mp4"; out = tmp_path / "o.mp4"
        nv = RenderConfig(video_encoder="h264_nvenc", video_preset="p5", video_crf=23)
        cmd_nv = build_cut_command(src, out, 0, 1, nv, "long").cmd
        assert "-cq" in cmd_nv and "23" in cmd_nv
        qsv = RenderConfig(video_encoder="h264_qsv", video_crf=21)
        cmd_qsv = build_cut_command(src, out, 0, 1, qsv, "long").cmd
        assert "-global_quality" in cmd_qsv
        amf = RenderConfig(video_encoder="h264_amf", video_crf=22, video_preset="fast")
        cmd_amf = build_cut_command(src, out, 0, 1, amf, "long").cmd
        assert "-qp_i" in cmd_amf and "-quality" in cmd_amf

    def test_build_title_drawtext_font_fallback_and_sanitization(self, tmp_path: Path):
        tf = tmp_path / "t.txt"
        tf.write_text("hi", encoding="utf-8")
        # invalid font name falls back to Arial
        dt = build_title_drawtext(textfile=tf, font="Bad;Name'", fontsize=48, w=1080, h=960, y_offset=960)
        assert "font='Arial'" in dt
        assert "textfile='" in dt
        assert "fontsize=48" in dt
        assert "x=(w-text_w)/2" in dt
        assert "y=960+(960-text_h)/2" in dt

    def test_build_title_drawtext_uses_fontfile_when_exists(self, tmp_path: Path):
        font = tmp_path / "my font.ttf"
        font.write_bytes(b"fake")
        tf = tmp_path / "t.txt"
        tf.write_text("hi", encoding="utf-8")
        dt = build_title_drawtext(textfile=tf, font=str(font), fontsize=50, w=1080, h=960, y_offset=0)
        assert "fontfile='" in dt
        assert "my font.ttf" in dt.replace("\\", "/")

    def test_run_ffmpeg_wrapper(self, monkeypatch):
        import cortes.media.ffmpeg as ff

        seen = {}
        def fake_run_cmd(cmd, timeout=3600):
            seen["cmd"] = cmd
            seen["timeout"] = timeout
            return CmdResult(cmd=cmd, returncode=0, stdout="", stderr="")

        monkeypatch.setattr(ff, "run_cmd", fake_run_cmd)
        res = run_ffmpeg(["ffmpeg", "-version"], timeout=9)
        assert res.ok
        assert seen["timeout"] == 9

class TestThumbnails:
    def test_candidate_times_clamps_and_dedupes(self):
        cfg = RenderConfig(thumb_candidates=4, thumb_offset_sec=1.0, thumb_step_sec=0.0)
        times = _candidate_times(clip_duration=2.0, config=cfg)
        # step becomes 0.5 min, but offset clamps; dedupe keeps unique
        assert times[0] == 1.0
        assert len(times) >= 1
        assert all(0.0 <= t <= 1.5 for t in times)

    def test_parse_signalstats(self):
        out = "lavfi.signalstats.YAVG=123.45\nfoo\nlavfi.signalstats.YMIN=1\nlavfi.signalstats.YAVG=99.0"
        stats = _parse_signalstats(out)
        assert stats["YAVG"] == 99.0
        assert stats["YMIN"] == 1.0

    def test_score_candidate_dark_penalty(self):
        cfg = RenderConfig(thumb_min_brightness=25.0)
        bright = FrameCandidate(index=1, time_sec=1.0, path=Path("a.png"), brightness=80.0, sharpness=20.0)
        dark = FrameCandidate(index=1, time_sec=1.0, path=Path("b.png"), brightness=10.0, sharpness=20.0)
        sb = _score_candidate(bright, cfg, method="ffmpeg")
        sd = _score_candidate(dark, cfg, method="ffmpeg")
        assert bright.dark is False
        assert dark.dark is True
        assert sb > sd

    def test_select_best_frame_prefers_non_dark(self, monkeypatch):
        import cortes.media.thumbnails as th

        # force opencv path to fail so ffmpeg metrics used
        monkeypatch.setattr(th, "_measure_with_opencv", lambda p: (None, None, "no"))
        def fake_brightness(p):
            name = p.name
            return (10.0, "") if "dark" in name else (80.0, "")
        def fake_sharp(p):
            return (30.0, "")
        monkeypatch.setattr(th, "_measure_brightness_ffmpeg", fake_brightness)
        monkeypatch.setattr(th, "_measure_sharpness_ffmpeg", fake_sharp)
        c_dark = FrameCandidate(index=1, time_sec=0.0, path=Path("dark.png"))
        c_ok = FrameCandidate(index=2, time_sec=1.0, path=Path("ok.png"))
        best, method = select_best_frame([c_dark, c_ok], RenderConfig())
        assert best.path.name == "ok.png"
        assert method == "ffmpeg-signalstats"

    def test_sanitize_and_text_ideas(self):
        assert _sanitize_clip_text("S002 - O momento") == "O momento"
        assert _sanitize_clip_text("clip 12: teste") == "teste"
        s = _suggest_short_text("Isso muda tudo agora", "")
        assert s == s.upper()
        assert len(s.split()) <= 4
        ideas = _thumbnail_text_ideas("S002 - Carro voador", "Isso muda tudo")
        assert ideas
        assert all("S002" not in i for i in ideas)

    def test_build_thumbnail_prompt_contains_fields(self):
        clip = _clip("short")
        prompt = build_thumbnail_prompt(clip=clip, video_title="Video X", url="https://youtu.be/x", frame_filename="thumb_base.png")
        assert "9:16 (1080x1920)" in prompt
        assert "Video X" in prompt
        assert "https://youtu.be/x" in prompt
        assert "thumb_base.png" in prompt
        # titulo do clip foi sanitizado (remove id S002) no cabecalho/campos
        assert "T?tulo do corte: Momento chave" in prompt
        assert "Momento S002 chave" not in prompt
        assert "MOMENTO" in prompt.upper()

    def test_prepare_thumbnail_atomic_and_prompt(self, monkeypatch, tmp_path: Path):
        import cortes.media.thumbnails as th

        clip_dir = tmp_path / "clip"
        clip_dir.mkdir()
        video = clip_dir / "clip.mp4"
        video.write_bytes(b"fake")

        monkeypatch.setattr(th, "_probe_duration", lambda p: 5.0)
        def fake_extract(video_path, time_sec, out_path):
            out_path.write_bytes(b"PNGDATA")
            return True, ""
        monkeypatch.setattr(th, "_extract_frame", fake_extract)
        monkeypatch.setattr(th, "_measure_with_opencv", lambda p: (120.0, 500.0, "opencv"))
        res = th.prepare_thumbnail(clip=_clip("short"), clip_video_path=video, clip_dir=clip_dir, config=RenderConfig(thumb_candidates=2), video_title="VT", url="https://u")
        assert res.ok is True
        assert Path(res.thumb_path).name == "thumb_base.png"
        assert Path(res.thumb_path).exists()
        assert Path(res.prompt_path).exists()
        # candidates cleaned up
        assert not list(clip_dir.glob("thumb_candidate_*.png"))
        # atomic: no leftover tmp
        assert not list(clip_dir.glob("*.tmp"))
        assert "PROMPT" in res.prompt_text

    def test_prepare_thumbnail_missing_video(self, tmp_path: Path):
        res = prepare_thumbnail(clip=_clip("short"), clip_video_path=tmp_path / "missing.mp4", clip_dir=tmp_path, config=RenderConfig(), video_title="VT", url="")
        assert res.ok is False
        assert "não encontrado" in (res.error or "").lower()

    def test_prepare_thumbnail_no_valid_frames(self, monkeypatch, tmp_path: Path):
        import cortes.media.thumbnails as th

        clip_dir = tmp_path / "clip"
        clip_dir.mkdir()
        video = clip_dir / "clip.mp4"
        video.write_bytes(b"fake")
        monkeypatch.setattr(th, "_probe_duration", lambda p: 2.0)
        monkeypatch.setattr(th, "_extract_frame", lambda *a, **k: (False, "falhou"))
        res = th.prepare_thumbnail(clip=_clip("short"), clip_video_path=video, clip_dir=clip_dir, config=RenderConfig(thumb_candidates=2), video_title="VT", url="")
        assert res.ok is False
        assert "nenhum frame" in (res.error or "").lower()


class TestBGM:
    def test_list_tracks_filters_and_sorts(self, tmp_path: Path):
        (tmp_path / "b.mp3").write_text("x")
        (tmp_path / "a.wav").write_text("x")
        (tmp_path / "note.txt").write_text("x")
        names = [p.name for p in list_tracks(tmp_path)]
        assert names == ["a.wav", "b.mp3"]

    def test_pick_track_modes(self, tmp_path: Path):
        (tmp_path / "one.mp3").write_text("x")
        (tmp_path / "two.mp3").write_text("x")
        cfg_random = RenderConfig(bgm_dir=str(tmp_path), bgm_mode="random")
        p = pick_track(cfg_random, seed="seed-1")
        assert p is not None and p.name in {"one.mp3", "two.mp3"}
        # deterministic with same seed
        assert pick_track(cfg_random, seed="seed-1") == p

        cfg_fixed = RenderConfig(bgm_dir=str(tmp_path), bgm_mode="fixed", bgm_track="two")
        assert pick_track(cfg_fixed).name == "two.mp3"

        missing = RenderConfig(bgm_dir=str(tmp_path), bgm_mode="fixed", bgm_track="nope")
        assert pick_track(missing) is None

        # absolute path
        abs_track = tmp_path / "abs.mp3"
        abs_track.write_text("x")
        cfg_abs = RenderConfig(bgm_dir=str(tmp_path), bgm_mode="fixed", bgm_track=str(abs_track))
        assert pick_track(cfg_abs) == abs_track

    def test_pick_track_empty_dir(self, tmp_path: Path):
        cfg = RenderConfig(bgm_dir=str(tmp_path / "empty"))
        assert pick_track(cfg) is None

    def test_build_bgm_audio_filter_with_and_without_voice(self):
        cfg = RenderConfig(bgm_volume_db=-20.0, bgm_fade_in=0.5, bgm_fade_out=0.8)
        with_voice = build_bgm_audio_filter(cfg, total_duration=10.0, has_voice=True)
        assert "[1:a]" in with_voice
        assert "sidechaincompress" in with_voice
        assert "amix=inputs=2" in with_voice
        assert "[aout]" in with_voice
        assert "afade=t=out:st=9.200:d=0.800" in with_voice

        no_voice = build_bgm_audio_filter(cfg, total_duration=10.0, has_voice=False)
        assert "sidechaincompress" not in no_voice
        assert "[bgm]anull[aout]" in no_voice


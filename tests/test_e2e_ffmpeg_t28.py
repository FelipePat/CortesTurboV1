from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from cortes.config import RenderConfig
from cortes.models import VideoJob
from cortes.pipeline.runner import run_job
from cortes.utils.deps import check_binary
from cortes.utils.engines import ffmpeg_exe, ffprobe_exe


def _ffmpeg_tools_available() -> bool:
    return check_binary("ffmpeg", ["-version"]).ok and check_binary("ffprobe", ["-version"]).ok


pytestmark = pytest.mark.skipif(
    not _ffmpeg_tools_available(),
    reason="ffmpeg/ffprobe não disponíveis no ambiente (E2E condicional T28)",
)


def _run(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": 180,
    }
    if cwd is not None:
        kwargs["cwd"] = str(cwd)
    if env is not None:
        kwargs["env"] = env
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(cmd, **kwargs)


def _make_source_video(tmp_path: Path, name: str = "fonte.mp4", duration: int = 6) -> Path:
    """Gera vídeo sintético (854x480, 30fps, áudio seno) para E2E offline."""
    out = tmp_path / name
    cmd = [
        ffmpeg_exe(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=size=854x480:rate=30:duration={duration}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:sample_rate=48000:duration={duration}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "28",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        str(out),
    ]
    res = _run(cmd)
    assert res.returncode == 0, f"falha ao gerar fonte sintética: {res.stderr}\n{res.stdout}"
    assert out.exists() and out.stat().st_size > 0
    return out


def _probe_video(path: Path) -> dict:
    cmd = [
        ffprobe_exe(),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_streams",
        "-show_format",
        str(path),
    ]
    res = _run(cmd)
    assert res.returncode == 0, f"ffprobe falhou: {res.stderr}\n{res.stdout}"
    return json.loads(res.stdout)


def _video_stream(info: dict) -> dict:
    for s in info.get("streams", []):
        if s.get("codec_type") == "video":
            return s
    raise AssertionError(f"sem stream de vídeo: {info}")


def _audio_stream(info: dict) -> dict | None:
    for s in info.get("streams", []):
        if s.get("codec_type") == "audio":
            return s
    return None


def _manifest(result: dict) -> dict:
    return json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))


def _base_cfg(**kw) -> RenderConfig:
    defaults = dict(
        mode="accurate",
        margin_before=0.0,
        margin_after=0.0,
        video_encoder="libx264",
        video_preset="ultrafast",
        video_crf=28,
        thumbnails_enabled=False,
        bgm_enabled=False,
        smart_crop_enabled=False,
        subs_enabled=False,
        delete_source_after_done=False,
    )
    defaults.update(kw)
    return RenderConfig(**defaults)


def test_e2e_short_center_1080x1920_and_skip_force(tmp_path: Path) -> None:
    source = _make_source_video(tmp_path)
    output_base = tmp_path / "output"
    job = VideoJob(
        url="",
        gemini_text=(
            "## Shorts (9:16)\n"
            "- Título: E2E short center\n"
            "  Tempo: 00:00 - 00:05\n"
        ),
        source_file=str(source),
        only="short",
    )
    cfg = _base_cfg(short_crop="center")

    first = run_job(job, output_base=output_base, config=cfg, dry_run=False, force=False)
    assert first["processed"] == 1
    assert first["failed"] == 0
    assert first["skipped"] == 0

    manifest = _manifest(first)
    entry = manifest["clips"]["S001"]
    assert entry["status"] == "done"
    out = Path(entry["output_path"])
    assert out.exists() and out.stat().st_size > 0

    info = _probe_video(out)
    vs = _video_stream(info)
    assert int(vs["width"]) == 1080
    assert int(vs["height"]) == 1920
    # duração esperada ~5s (sem margens)
    dur = float(info["format"]["duration"])
    assert 4.5 <= dur <= 5.8

    # skip sem --force
    second = run_job(
        job,
        output_base=output_base,
        config=cfg,
        dry_run=False,
        force=False,
        layout_root=Path(first["layout"]),
    )
    assert second["processed"] == 0
    assert second["skipped"] == 1
    assert second["failed"] == 0
    m2 = _manifest(second)
    assert m2["clips"]["S001"]["status"] == "done"
    assert Path(m2["clips"]["S001"]["output_path"]).exists()

    # reprocesso com --force
    third = run_job(
        job,
        output_base=output_base,
        config=cfg,
        dry_run=False,
        force=True,
        layout_root=Path(first["layout"]),
    )
    assert third["processed"] == 1
    assert third["skipped"] == 0
    assert third["failed"] == 0
    m3 = _manifest(third)
    out3 = Path(m3["clips"]["S001"]["output_path"])
    assert m3["clips"]["S001"]["status"] == "done"
    assert out3.exists() and out3.stat().st_size > 0
    info3 = _probe_video(out3)
    vs3 = _video_stream(info3)
    assert (int(vs3["width"]), int(vs3["height"])) == (1080, 1920)


def test_e2e_long_16x9(tmp_path: Path) -> None:
    source = _make_source_video(tmp_path)
    output_base = tmp_path / "output"
    job = VideoJob(
        url="",
        gemini_text=(
            "## Cortes longos (16:9)\n"
            "- Título: E2E long\n"
            "  Tempo: 00:00 - 00:04\n"
        ),
        source_file=str(source),
        only="long",
    )
    cfg = _base_cfg()

    result = run_job(job, output_base=output_base, config=cfg, dry_run=False, force=False)
    assert result["processed"] == 1
    assert result["failed"] == 0

    manifest = _manifest(result)
    entry = manifest["clips"]["L001"]
    assert entry["status"] == "done"
    out = Path(entry["output_path"])
    assert out.exists() and out.stat().st_size > 0

    info = _probe_video(out)
    vs = _video_stream(info)
    w, h = int(vs["width"]), int(vs["height"])
    assert w > h, f"esperava paisagem 16:9, veio {w}x{h}"
    # fonte é 854x480; reencode preserva tamanho (long não força 1080x1920)
    assert w == 854
    assert h == 480
    dur = float(info["format"]["duration"])
    assert 3.5 <= dur <= 4.8


def test_e2e_smart_crop_fallback_without_detector(tmp_path: Path) -> None:
    """smart crop em fonte sintética sem rosto deve cair em fallback-center sem falhar."""
    source = _make_source_video(tmp_path)
    output_base = tmp_path / "output"
    job = VideoJob(
        url="",
        gemini_text=(
            "## Shorts (9:16)\n"
            "- Título: E2E smart fallback\n"
            "  Tempo: 00:00 - 00:04\n"
        ),
        source_file=str(source),
        only="short",
    )
    cfg = _base_cfg(smart_crop_enabled=True, short_crop="smart", smart_crop_sample_fps=2.0)

    result = run_job(job, output_base=output_base, config=cfg, dry_run=False, force=False)
    assert result["failed"] == 0
    assert result["processed"] == 1

    manifest = _manifest(result)
    entry = manifest["clips"]["S001"]
    assert entry["status"] == "done"
    out = Path(entry["output_path"])
    assert out.exists() and out.stat().st_size > 0

    info = _probe_video(out)
    vs = _video_stream(info)
    assert (int(vs["width"]), int(vs["height"])) == (1080, 1920)

    smart = (entry.get("shorts_v1") or {}).get("smart_crop") or {}
    assert smart.get("ok") is True
    # sem rosto no testsrc => fallback-center (mediapipe/opencv podem não estar instalados, ou não detectam)
    assert smart.get("method") in {"fallback-center", "mediapipe", "opencv-haar"}
    if smart.get("samples", 0) == 0:
        assert smart.get("method") == "fallback-center"
        assert smart.get("x_expression") == "(in_w-1080)/2"


def test_e2e_bgm_random_with_synthetic_track(tmp_path: Path) -> None:
    source = _make_source_video(tmp_path)
    bgm_dir = tmp_path / "assets" / "musicas"
    bgm_dir.mkdir(parents=True)
    bgm_track = bgm_dir / "track.wav"
    # trilha BGM sintética (tom diferente) com duração maior que o clip
    cmd = [
        ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=8",
        "-c:a", "pcm_s16le", str(bgm_track),
    ]
    res = _run(cmd)
    assert res.returncode == 0, f"falha ao gerar bgm sintético: {res.stderr}\n{res.stdout}"
    assert bgm_track.exists()

    output_base = tmp_path / "output"
    job = VideoJob(
        url="",
        gemini_text=(
            "## Shorts (9:16)\n"
            "- Título: E2E bgm\n"
            "  Tempo: 00:00 - 00:04\n"
        ),
        source_file=str(source),
        only="short",
    )
    cfg = _base_cfg(
        bgm_enabled=True,
        bgm_mode="random",
        bgm_dir=str(bgm_dir),
        bgm_volume_db=-18.0,
        short_crop="center",
    )

    result = run_job(job, output_base=output_base, config=cfg, dry_run=False, force=False)
    assert result["failed"] == 0
    assert result["processed"] == 1

    manifest = _manifest(result)
    entry = manifest["clips"]["S001"]
    assert entry["status"] == "done"
    out = Path(entry["output_path"])
    assert out.exists() and out.stat().st_size > 0

    info = _probe_video(out)
    vs = _video_stream(info)
    au = _audio_stream(info)
    assert (int(vs["width"]), int(vs["height"])) == (1080, 1920)
    assert au is not None, "saída com BGM deve ter áudio"

    bgm_meta = (entry.get("shorts_v1") or {}).get("bgm") or {}
    assert bgm_meta.get("path"), f"bgm meta ausente: {bgm_meta}"
    assert Path(bgm_meta["path"]).name == "track.wav"
    assert bgm_meta.get("mode") == "random"


def test_e2e_thumbnails_generated(tmp_path: Path) -> None:
    source = _make_source_video(tmp_path)
    output_base = tmp_path / "output"
    job = VideoJob(
        url="",
        gemini_text=(
            "## Shorts (9:16)\n"
            "- Título: E2E thumbs\n"
            "  Tempo: 00:00 - 00:05\n"
        ),
        source_file=str(source),
        only="short",
    )
    cfg = _base_cfg(
        thumbnails_enabled=True,
        thumb_candidates=2,
        thumb_offset_sec=0.5,
        thumb_step_sec=1.0,
        short_crop="center",
    )

    result = run_job(job, output_base=output_base, config=cfg, dry_run=False, force=False)
    assert result["failed"] == 0
    assert result["processed"] == 1

    manifest = _manifest(result)
    entry = manifest["clips"]["S001"]
    assert entry["status"] == "done"
    out = Path(entry["output_path"])
    clip_dir = out.parent
    thumb = clip_dir / "thumb_base.png"
    prompt = clip_dir / "thumb_prompt.txt"
    assert thumb.exists() and thumb.stat().st_size > 0
    assert prompt.exists() and prompt.read_text(encoding="utf-8").strip()

    assert entry.get("thumbnail_status") == "done"
    thumb_info = entry.get("thumbnail") or {}
    assert thumb_info.get("ok") is True
    assert Path(thumb_info.get("thumb_path", "")).exists()


def test_e2e_cli_run_short_center_1080x1920(tmp_path: Path) -> None:
    """Smoke E2E via CLI real (python -m cortes run) com saída isolada."""
    source = _make_source_video(tmp_path)
    gemini = tmp_path / "gemini.txt"
    gemini.write_text(
        "## Shorts (9:16)\n"
        "- Título: E2E CLI short\n"
        "  Tempo: 00:00 - 00:04\n",
        encoding="utf-8",
    )
    output_base = tmp_path / "output"
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    env = os.environ.copy()
    env["CORTES_DATA_DIR"] = str(data_dir)
    # isola engines/path o mínimo possível; preserva PATH real para ffmpeg
    cmd = [
        sys.executable,
        "-m",
        "cortes",
        "run",
        "--source-file",
        str(source),
        "--gemini",
        str(gemini),
        "--only-shorts",
        "--short-crop",
        "center",
        "--no-thumbs",
        "--no-subs",
        "--no-bgm",
        "--margin-before",
        "0",
        "--margin-after",
        "0",
        "--video-preset",
        "ultrafast",
        "--video-crf",
        "28",
        "--output",
        str(output_base),
    ]
    res = _run(cmd, cwd=Path(__file__).resolve().parents[1], env=env)
    assert res.returncode == 0, f"CLI falhou (rc={res.returncode})\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"

    # localizar manifest/saída
    manifests = list(output_base.rglob("manifest.json"))
    assert manifests, f"nenhum manifest gerado. stdout={res.stdout}\nstderr={res.stderr}"
    manifest = json.loads(manifests[0].read_text(encoding="utf-8"))
    clips = manifest.get("clips", {})
    assert "S001" in clips
    entry = clips["S001"]
    assert entry["status"] == "done"
    out = Path(entry["output_path"])
    assert out.exists() and out.stat().st_size > 0
    info = _probe_video(out)
    vs = _video_stream(info)
    assert (int(vs["width"]), int(vs["height"])) == (1080, 1920)


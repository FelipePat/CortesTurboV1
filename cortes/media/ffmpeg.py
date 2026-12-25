from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..config import RenderConfig
from ..utils.engines import ffmpeg_exe
from ..utils.subprocessx import CmdResult, run_cmd
from .bgm import build_bgm_audio_filter
from .framing import build_short_video_filter
from .subtitles import ffmpeg_escape_filter_path


@dataclass(slots=True)
class RenderCommand:
    cmd: list[str]
    output_path: Path
    mode: str


def _common_audio_args(config: RenderConfig) -> list[str]:
    return [
        "-c:a",
        config.audio_codec,
        "-b:a",
        config.audio_bitrate,
        "-ac",
        "2",
        "-ar",
        str(config.audio_rate),
        "-af",
        "aresample=async=1:first_pts=0",
    ]


def _common_video_args(config: RenderConfig) -> list[str]:
    enc = config.video_encoder
    args = ["-c:v", enc]
    if enc == "libx264":
        args += ["-preset", config.video_preset, "-crf", str(config.video_crf), "-profile:v", "high", "-level", "4.2"]
    elif "nvenc" in enc:
        preset = str(config.video_preset)
        if not preset.startswith("p"):
            preset = "p5"
        args += ["-preset", preset, "-cq", str(config.video_crf), "-b:v", "0"]
    elif "qsv" in enc:
        args += ["-global_quality", str(config.video_crf)]
    elif "amf" in enc:
        quality = "speed" if str(config.video_preset) in {"ultrafast", "veryfast", "fast", "p1", "p2", "p3", "p4"} else "balanced"
        args += ["-quality", quality, "-rc", "cqp", "-qp_i", str(config.video_crf), "-qp_p", str(config.video_crf), "-qp_b", str(config.video_crf)]
    else:
        args += ["-crf", str(config.video_crf)]
    return args


def build_subtitles_filter(ass_path: Path) -> str:
    """Filtro FFmpeg (trecho ``-vf``) que queima o arquivo ASS informado."""
    return f"subtitles='{ffmpeg_escape_filter_path(ass_path)}'"


def build_subtitle_burn_command(source: Path, output: Path, ass_path: Path, config: RenderConfig) -> RenderCommand:
    """Segundo passe (fallback): re-codifica o vídeo queimando o ASS e copia o áudio."""
    cmd: list[str] = [
        ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-vf",
        build_subtitles_filter(ass_path),
    ]
    cmd += _common_video_args(config)
    cmd += ["-c:a", "copy", "-movflags", "+faststart", str(output)]
    return RenderCommand(cmd=cmd, output_path=output, mode="subtitle-burn")


def build_cut_command(
    source: Path,
    output: Path,
    start_sec: float,
    duration_sec: float,
    config: RenderConfig,
    kind: str,  # long|short
    has_audio: bool = True,
    *,
    crop_x_expr: str | None = None,
    crop_y_expr: str | None = None,
    bgm_path: Path | None = None,
    subtitles_ass_path: Path | None = None,
) -> RenderCommand:
    if duration_sec <= 0:
        raise ValueError("duration_sec deve ser > 0")

    cmd: list[str] = [
        ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{start_sec:.3f}",
        "-i",
        str(source),
    ]
    has_bgm = bool(bgm_path and kind == "short")
    if has_bgm and bgm_path is not None:
        cmd += ["-stream_loop", "-1", "-i", str(bgm_path)]

    cmd += ["-t", f"{duration_sec:.3f}"]

    # Fast stream-copy only makes sense for long clips with no filters.
    # Shorts always need at least scale+crop (and possibly bgm/subs/smart crop).
    if config.mode == "fast" and kind != "short" and not has_bgm and not subtitles_ass_path and not crop_x_expr:
        cmd += ["-map", "0:v:0"]
        if has_audio:
            cmd += ["-map", "0:a:0?"]
        cmd += ["-sn", "-dn", "-c", "copy", "-avoid_negative_ts", "make_zero", "-movflags", "+faststart", str(output)]
        return RenderCommand(cmd=cmd, output_path=output, mode=config.mode)

    # Video filter
    if kind == "short":
        vf = build_short_video_filter(config, crop_x_expr=crop_x_expr, crop_y_expr=crop_y_expr)
    else:
        vf = "format=yuv420p"
    if subtitles_ass_path and kind == "short":
        vf = f"{vf},{build_subtitles_filter(subtitles_ass_path)}"

    filter_parts: list[str] = [f"[0:v]{vf}[vout]"]
    if has_bgm:
        filter_parts.append(build_bgm_audio_filter(config, duration_sec, has_voice=has_audio))
        cmd += ["-filter_complex", ";".join(filter_parts), "-map", "[vout]", "-map", "[aout]"]
    else:
        cmd += ["-filter_complex", ";".join(filter_parts), "-map", "[vout]"]
        if has_audio:
            cmd += ["-map", "0:a:0?"]

    cmd += ["-sn", "-dn"] + _common_video_args(config)

    if has_bgm:
        # audio already filtered
        cmd += ["-c:a", config.audio_codec, "-b:a", config.audio_bitrate, "-ac", "2", "-ar", str(config.audio_rate)]
    else:
        if has_audio:
            cmd += _common_audio_args(config)
        else:
            cmd += ["-an"]

    cmd += ["-movflags", "+faststart", str(output)]
    return RenderCommand(cmd=cmd, output_path=output, mode=config.mode)


def run_ffmpeg(cmd: list[str], timeout: int = 3600) -> CmdResult:
    return run_cmd(cmd, timeout=timeout)

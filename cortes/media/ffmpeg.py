from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..config import RenderConfig
from ..utils.engines import ffmpeg_exe
from ..utils.subprocessx import CmdResult, run_cmd
from .bgm import build_bgm_audio_filter
from .framing import build_short_video_filter
from .subtitles import ffmpeg_escape_filter_path

_SAFE_COLOR_RE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9_]*|#[0-9A-Fa-f]{6})$")
_SAFE_FONT_NAME_RE = re.compile(r"^[A-Za-z0-9 _.-]+$")


def validate_short_bottom_color(value: str) -> str:
    color = str(value or "").strip()
    if not color or not _SAFE_COLOR_RE.fullmatch(color):
        raise ValueError("short_bottom_color invÃ¡lida. Use nome seguro (ex.: black, white) ou hex #RRGGBB.")
    return color


def normalize_short_title(text: str, *, max_len: int = 120) -> str:
    normalized = " ".join(str(text or "").replace("\r", " ").replace("\n", " ").split()).strip()
    if len(normalized) > max_len:
        normalized = normalized[: max_len - 3].rstrip() + "..."
    return normalized


def escape_drawtext_textfile_text(text: str) -> str:
    """Escapa conteúdo para o textfile do drawtext do FFmpeg.

    O drawtext interpreta expansões no conteúdo lido de textfile: `%` inicia
    sequência (ex.: `%{pts}`) e '\\' inicia escapes de texto. Para literal,
    usamos '\\%' para percent e '\\\\' para backslash. Aspas/acentos/':' são
    preservados (o conteúdo não passa pelo parser de opções do filtro).
    """
    s = str(text or "")
    s = s.replace("\\", "\\\\")
    s = s.replace("%", "\\%")
    return s


def _escape_drawtext_textfile_path(path: Path) -> str:
    # ffmpeg filter parser: escape backslashes/colons/quotes.
    s = str(path.resolve()).replace("\\", "/")
    s = s.replace(":", "\\:")
    s = s.replace("'", "\\'")
    return s


def _pick_fontfile(font_name: str) -> Path | None:
    name = str(font_name or "").strip()
    if not name:
        return None
    candidate = Path(name).expanduser()
    if candidate.suffix.lower() in {".ttf", ".otf", ".ttc"}:
        return candidate if candidate.exists() else None
    # Windows common fallback for Arial
    lower = name.lower()
    if lower in {"arial", "arial black"}:
        win = Path("C:/Windows/Fonts/arial.ttf")
        if win.exists():
            return win
    return None


def build_title_drawtext(*, textfile: Path, font: str, fontsize: int, w: int, h: int, y_offset: int) -> str:
    # textfile contains UTF-8 text; avoids ffmpeg filter escaping issues.
    fontfile = _pick_fontfile(font)
    if fontfile is not None:
        font_part = f"fontfile='{_escape_drawtext_textfile_path(fontfile)}'"
    else:
        safe_name = str(font or "Arial").strip() or "Arial"
        if not _SAFE_FONT_NAME_RE.fullmatch(safe_name):
            safe_name = "Arial"
        font_part = f"font='{safe_name}'"
    tf = _escape_drawtext_textfile_path(textfile)
    # Center in bottom area: y_offset is top of bottom area.
    x = "(w-text_w)/2"
    y = f"{y_offset}+({h}-text_h)/2"
    return (
        f"drawtext={font_part}:textfile='{tf}':fontsize={int(fontsize)}:"
        f"fontcolor=white:borderw=3:bordercolor=black:shadowcolor=black@0.6:shadowx=2:shadowy=2:"
        f"line_spacing=8:x={x}:y={y}"
    )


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
    """Segundo passe (fallback): re-codifica o vÃ­deo queimando o ASS e copia o Ã¡udio."""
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


def _build_short_top_filter(config: RenderConfig, *, crop_x_expr: str | None = None, crop_y_expr: str | None = None) -> str:
    """Filtro do vídeo principal para a metade superior (1080x960) do layout split_top."""
    w = int(config.short_width)
    h = int(config.short_height) // 2
    fps = max(1, int(config.short_fps))
    if crop_x_expr:
        x_expr = crop_x_expr
    else:
        crop_mode = (config.short_crop or "center").lower()
        if crop_mode == "left":
            x_expr = "0"
        elif crop_mode == "right":
            x_expr = "in_w-out_w"
        elif crop_mode == "custom":
            x_ratio = min(1.0, max(0.0, float(getattr(config, "short_crop_x", 0.5))))
            x_expr = f"(in_w-out_w)*{x_ratio:.4f}"
        else:
            x_expr = "(in_w-out_w)/2"
    y_expr = crop_y_expr or "(in_h-out_h)/2"
    return (
        f"scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h}:{x_expr}:{y_expr},"
        f"setsar=1,fps={fps},format=rgba"
    )


def _build_split_bottom_filter(config: RenderConfig, *, broll_input: str | None, title_textfile: Path | None) -> str:
    w = int(config.short_width)
    h = int(config.short_height) // 2
    fps = max(1, int(config.short_fps))
    bottom = str(getattr(config, "short_layout_bottom", "blur") or "blur").strip().lower()
    if bottom == "blur":
        return (
            f"scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h}:(in_w-out_w)/2:(in_h-out_h)/2,"
            f"boxblur=20:2,setsar=1,fps={fps},format=rgba"
        )
    if bottom == "broll":
        if not broll_input:
            raise ValueError("broll_input ausente para layout_bottom=broll.")
        return (
            f"{broll_input}scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h}:(in_w-out_w)/2:(in_h-out_h)/2,"
            f"setsar=1,fps={fps},format=rgba"
        )
    if bottom == "solid":
        color = validate_short_bottom_color(str(getattr(config, "short_bottom_color", "black") or "black"))
        return f"color=c={color}:s={w}x{h}:r={fps},format=rgba"
    if bottom == "title":
        if title_textfile is None:
            raise ValueError("title_textfile ausente para layout_bottom=title.")
        color = validate_short_bottom_color(str(getattr(config, "short_bottom_color", "black") or "black"))
        draw = build_title_drawtext(
            textfile=title_textfile,
            font=str(getattr(config, "short_title_font", "Arial") or "Arial"),
            fontsize=int(getattr(config, "short_title_fontsize", 72) or 72),
            w=w,
            h=h,
            y_offset=0,
        )
        return f"color=c={color}:s={w}x{h}:r={fps},{draw},format=rgba"
    raise ValueError(f"short_layout_bottom invalido: {bottom!r}")


def build_short_layout_filter_complex(
    config: RenderConfig,
    *,
    crop_x_expr: str | None = None,
    crop_y_expr: str | None = None,
    broll_input: str | None = None,
    title_textfile: Path | None = None,
    subtitles_ass_path: Path | None = None,
) -> str:
    """Monta filter_complex de video para shorts (fill ou split_top)."""
    w = int(config.short_width)
    h = int(config.short_height)
    fps = max(1, int(config.short_fps))
    layout = str(getattr(config, "short_layout", "fill") or "fill").strip().lower()
    if layout == "fill":
        vf = build_short_video_filter(config, crop_x_expr=crop_x_expr, crop_y_expr=crop_y_expr)
        if subtitles_ass_path:
            vf = f"{vf},{build_subtitles_filter(subtitles_ass_path)}"
        return f"[0:v]{vf}[vout]"

    if layout != "split_top":
        raise ValueError(f"short_layout invalido: {layout!r}")

    top_h = h // 2
    parts: list[str] = []
    top_filter = _build_short_top_filter(config, crop_x_expr=crop_x_expr, crop_y_expr=crop_y_expr)
    bottom = str(getattr(config, "short_layout_bottom", "blur") or "blur").strip().lower()
    if bottom == "blur":
        parts.append(f"[0:v]split=2[src_top][src_bg]")
        parts.append(f"[src_top]{top_filter}[top]")
        bg = _build_split_bottom_filter(config, broll_input=None, title_textfile=title_textfile)
        parts.append(f"[src_bg]{bg}[bottom]")
    elif bottom == "broll":
        parts.append(f"[0:v]{top_filter}[top]")
        bg = _build_split_bottom_filter(config, broll_input=broll_input, title_textfile=title_textfile)
        parts.append(f"{bg}[bottom]")
    else:
        parts.append(f"[0:v]{top_filter}[top]")
        bg = _build_split_bottom_filter(config, broll_input=None, title_textfile=title_textfile)
        parts.append(f"{bg}[bottom]")

    parts.append(f"color=c=black:s={w}x{h}:r={fps},format=rgba[canvas]")
    parts.append(f"[canvas][bottom]overlay=0:{top_h}[base]")
    parts.append("[base][top]overlay=0:0[vpre]")
    if subtitles_ass_path:
        parts.append(f"[vpre]{build_subtitles_filter(subtitles_ass_path)},format=yuv420p[vout]")
    else:
        parts.append("[vpre]format=yuv420p[vout]")
    return ";".join(parts)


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
    broll_path: Path | None = None,
    title_textfile: Path | None = None,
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

    layout = str(getattr(config, "short_layout", "fill") or "fill").strip().lower()
    bottom = str(getattr(config, "short_layout_bottom", "blur") or "blur").strip().lower()
    use_broll = bool(kind == "short" and layout == "split_top" and bottom == "broll" and broll_path)
    has_bgm = bool(bgm_path and kind == "short")

    broll_input = None
    bgm_input_index = None
    next_input = 1
    if use_broll and broll_path is not None:
        cmd += ["-stream_loop", "-1", "-i", str(broll_path)]
        broll_input = f"[{next_input}:v]"
        next_input += 1
    if has_bgm and bgm_path is not None:
        cmd += ["-stream_loop", "-1", "-i", str(bgm_path)]
        bgm_input_index = next_input
        next_input += 1

    cmd += ["-t", f"{duration_sec:.3f}"]

    # Fast stream-copy only makes sense for long clips with no filters.
    # Shorts always need at least scale+crop (and possibly bgm/subs/smart crop/layout).
    if config.mode == "fast" and kind != "short" and not has_bgm and not subtitles_ass_path and not crop_x_expr:
        cmd += ["-map", "0:v:0"]
        if has_audio:
            cmd += ["-map", "0:a:0?"]
        cmd += ["-sn", "-dn", "-c", "copy", "-avoid_negative_ts", "make_zero", "-movflags", "+faststart", str(output)]
        return RenderCommand(cmd=cmd, output_path=output, mode=config.mode)

    # Video filter
    if kind == "short":
        vfilter = build_short_layout_filter_complex(
            config,
            crop_x_expr=crop_x_expr,
            crop_y_expr=crop_y_expr,
            broll_input=broll_input,
            title_textfile=title_textfile,
            subtitles_ass_path=subtitles_ass_path,
        )
        filter_parts: list[str] = [vfilter]
    else:
        vf = "format=yuv420p"
        if subtitles_ass_path:
            vf = f"{vf},{build_subtitles_filter(subtitles_ass_path)}"
        filter_parts = [f"[0:v]{vf}[vout]"]

    if has_bgm and bgm_input_index is not None:
        # build_bgm_audio_filter expects bgm as input 1; when b-roll is present bgm is input 2.
        bgm_filter = build_bgm_audio_filter(config, duration_sec, has_voice=has_audio)
        if bgm_input_index != 1:
            bgm_filter = bgm_filter.replace("[1:a]", f"[{bgm_input_index}:a]", 1)
        filter_parts.append(bgm_filter)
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


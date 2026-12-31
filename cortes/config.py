from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class RenderConfig:
    mode: str = "accurate"  # accurate|fast
    profile: str = "quality"  # quality|balanced|turbo|custom
    margin_before: float = 1.5
    margin_after: float = 2.5
    video_encoder: str = "libx264"
    video_preset: str = "medium"
    video_crf: int = 18
    audio_codec: str = "aac"
    audio_bitrate: str = "192k"
    audio_rate: int = 48000
    short_width: int = 1080
    short_height: int = 1920
    short_fps: int = 30
    short_crop: str = "center"  # center|left|right|custom|smart
    short_crop_x: float = 0.5  # used when short_crop=custom (0..1)
    short_crop_y: float = 0.5  # reserved for future use
    max_workers: int = 1
    # Thumbnails (local/free)
    thumbnails_enabled: bool = True
    thumb_candidates: int = 3
    thumb_offset_sec: float = 1.0
    thumb_step_sec: float = 2.0
    thumb_min_brightness: float = 25.0
    thumb_min_sharpness: float = 80.0
    # v0.1 Shorts - smart crop (active speaker tracking)
    smart_crop_enabled: bool = False
    smart_crop_sample_fps: float = 4.0
    smart_crop_smooth_alpha: float = 0.18
    smart_crop_deadzone_px: int = 40
    smart_crop_max_pan_speed: int = 220
    smart_crop_switch_hysteresis_ms: int = 500
    smart_crop_fallback: str = "center"  # center|last_face
    # v0.1 Shorts - BGM
    bgm_enabled: bool = False
    bgm_dir: str = "assets/musicas"
    bgm_mode: str = "random"  # random|fixed
    bgm_track: str = ""
    bgm_volume_db: float = -20.0
    bgm_duck_threshold: float = 0.02
    bgm_duck_ratio: float = 8.0
    bgm_duck_attack_ms: int = 80
    bgm_duck_release_ms: int = 500
    bgm_fade_in: float = 0.5
    bgm_fade_out: float = 0.8
    # v0.1 Shorts - subtitles (karaoke)
    subs_enabled: bool = False
    subs_model: str = "auto"  # auto|small|medium
    subs_device: str = "auto"  # auto|cpu|cuda
    subs_compute_type: str = "auto"  # auto|int8|float16
    subs_words_per_line: int = 3
    subs_max_lines: int = 2
    subs_margin_v: int = 320
    subs_font: str = "Arial Black"
    subs_font_size: int = 74
    subs_karaoke: bool = True
    subs_preset: str = "clean"  # clean|karaoke|minimal
    # Limpeza: remove a fonte baixada (pasta source/ do job) apǭs o job concluir com sucesso.
    # Nunca apaga arquivo local informado pelo usuǭrio (--source-file) fora do output do job.
    # T53 (1.x) - layout do Short 9:16 (default preserva comportamento atual)
    short_layout: str = "fill"  # fill|split_top
    short_layout_bottom: str = "blur"  # blur|broll|title|solid
    short_broll_dir: str = "assets/broll"
    short_title_text: str = ""
    short_title_font: str = "Arial"
    short_title_fontsize: int = 72
    short_bottom_color: str = "black"
    delete_source_after_done: bool = True


DEFAULT_RENDER = RenderConfig()

SUPPORTED_MODES = {"accurate", "fast"}
SUPPORTED_PROFILES = {"quality", "balanced", "turbo", "custom"}
SUPPORTED_CROPS = {"center", "left", "right", "custom", "smart"}
SUPPORTED_SHORT_LAYOUTS = {"fill", "split_top"}
SUPPORTED_SHORT_LAYOUT_BOTTOMS = {"blur", "broll", "title", "solid"}
LONG_MIN_WARN_SEC = 20
LONG_MAX_WARN_SEC = 20 * 60
SHORT_MIN_WARN_SEC = 10
SHORT_MAX_WARN_SEC = 120

# Base presets (CPU/libx264). HW encoders are selected by auto-detect when requested.
PROFILE_PRESETS: dict[str, dict[str, object]] = {
    "quality":  {"video_encoder": "libx264", "video_preset": "medium",   "video_crf": 18},
    "balanced": {"video_encoder": "libx264", "video_preset": "veryfast", "video_crf": 20},
    "turbo":    {"video_encoder": "libx264", "video_preset": "ultrafast","video_crf": 23},
}

_HW_ENCODER_CACHE: dict[str, list[str]] = {}


def detect_hw_encoders() -> list[str]:
    """Return available ffmpeg H.264 hardware encoders (best-effort, cached)."""
    cached = _HW_ENCODER_CACHE.get("encoders")
    if cached is not None:
        return list(cached)
    found: list[str] = []
    try:
        import subprocess

        from .utils.engines import ffmpeg_exe

        res = subprocess.run(
            [ffmpeg_exe(), "-hide_banner", "-encoders"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if __import__("os").name == "nt" else 0,
        )
        out = (res.stdout or "") + "\n" + (res.stderr or "")
        for enc in ("h264_nvenc", "h264_qsv", "h264_amf", "h264_videotoolbox"):
            if enc in out:
                found.append(enc)
    except Exception:
        found = []
    _HW_ENCODER_CACHE["encoders"] = list(found)
    return found


def resolve_profile_encoder(preferred: str = "auto") -> str:
    """Resolve 'auto' to best available H.264 encoder; otherwise return preferred."""
    pref = (preferred or "auto").strip().lower()
    if pref and pref != "auto":
        return preferred
    hw = detect_hw_encoders()
    return hw[0] if hw else "libx264"


def apply_render_profile(config: RenderConfig, profile: str | None = None, *, auto_hw: bool = False) -> RenderConfig:
    """Apply a named profile to config. 'custom' keeps current encoder settings."""
    name = (profile or config.profile or "quality").strip().lower()
    if name not in SUPPORTED_PROFILES:
        name = "quality"
    config.profile = name
    if name == "custom":
        return config
    preset = PROFILE_PRESETS.get(name)
    if not preset:
        return config
    config.video_encoder = str(preset["video_encoder"])
    config.video_preset = str(preset["video_preset"])
    config.video_crf = int(preset["video_crf"])
    if auto_hw:
        hw = detect_hw_encoders()
        if hw:
            config.video_encoder = hw[0]
            # keep preset/crf as hints; ffmpeg builder maps per-encoder
            if "nvenc" in config.video_encoder:
                config.video_preset = "p4" if name == "turbo" else ("p5" if name == "balanced" else "p6")
    return config

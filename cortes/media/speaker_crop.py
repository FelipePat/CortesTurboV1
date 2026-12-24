from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import RenderConfig
from ..utils.engines import ffprobe_exe
from ..utils.subprocessx import run_cmd


@dataclass(slots=True)
class FaceSample:
    t: float
    cx: float  # center x in pixels of source frame
    cy: float
    w: float
    h: float
    score: float


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _probe_size(video_path: Path) -> tuple[int, int, float]:
    cmd = [ffprobe_exe(), "-v", "error", "-show_entries", "stream=width,height", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1", str(video_path)]
    res = run_cmd(cmd, timeout=60)
    w = 1920
    h = 1080
    dur = 0.0
    for line in (res.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("width="):
            try: w = int(float(line.split("=",1)[1]))
            except Exception: pass
        elif line.startswith("height="):
            try: h = int(float(line.split("=",1)[1]))
            except Exception: pass
        elif line.startswith("duration="):
            try: dur = float(line.split("=",1)[1])
            except Exception: pass
    return w, h, dur


def _frame_time(cap, fps: float, start_sec: float, frame_idx: int) -> float:
    # Prefer container timestamp when available; fall back to frame index.
    try:
        pos_ms = float(cap.get(__import__("cv2").CAP_PROP_POS_MSEC) or 0.0)
    except Exception:
        pos_ms = 0.0
    if pos_ms > 0:
        return pos_ms / 1000.0
    fps_safe = fps if fps and fps > 0 else 30.0
    return start_sec + (frame_idx / fps_safe)


def _downscale_for_analysis(frame, max_width: int = 640):
    """Return (frame_for_detection, scale_factor_to_original)."""
    try:
        import cv2  # type: ignore
    except Exception:
        return frame, 1.0
    h, w = frame.shape[:2]
    if w <= max_width or max_width <= 0:
        return frame, 1.0
    scale = max_width / float(w)
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    resized = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_AREA)
    return resized, scale


def _detect_faces_mediapipe(video_path: Path, sample_fps: float, start_sec: float = 0.0, duration_sec: float = 0.0) -> list[FaceSample]:
    try:
        import cv2  # type: ignore
        import mediapipe as mp  # type: ignore
    except Exception:
        return []
    # mediapipe 1.4+ removeu a API antiga mp.solutions; fallback para OpenCV
    mp_fd = getattr(getattr(mp, "solutions", None), "face_detection", None)
    if mp_fd is None:
        return []

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return []
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    step = max(1, int(round(fps / max(0.5, sample_fps))))
    samples: list[FaceSample] = []
    end_sec = (start_sec + duration_sec) if duration_sec > 0 else float("inf")
    if start_sec > 0:
        cap.set(cv2.CAP_PROP_POS_MSEC, start_sec * 1000.0)

    with mp_fd.FaceDetection(model_selection=1, min_detection_confidence=0.5) as fd:
        idx = 0
        while True:
            if idx % step != 0:
                # P0.3: skip decode for non-sampled frames.
                t_est = start_sec + (idx / (fps if fps and fps > 0 else 30.0))
                if t_est > end_sec:
                    break
                if not cap.grab():
                    break
                idx += 1
                continue

            ok, frame = cap.read()
            if not ok:
                break
            t_abs = _frame_time(cap, fps, start_sec, idx)
            if t_abs < start_sec - 0.05:
                idx += 1
                continue
            if t_abs > end_sec:
                break
            t = max(0.0, t_abs - start_sec)
            det_frame, scale = _downscale_for_analysis(frame, max_width=640)
            rgb = cv2.cvtColor(det_frame, cv2.COLOR_BGR2RGB)
            res = fd.process(rgb)
            best = None
            if res.detections:
                ih, iw = det_frame.shape[:2]
                for det in res.detections:
                    bb = det.location_data.relative_bounding_box
                    x = bb.xmin * iw
                    y = bb.ymin * ih
                    ww = bb.width * iw
                    hh = bb.height * ih
                    # Scale back to original frame coordinates.
                    inv = (1.0 / scale) if scale > 0 else 1.0
                    x *= inv; y *= inv; ww *= inv; hh *= inv
                    orig_h, orig_w = frame.shape[:2]
                    cx = x + ww / 2
                    cy = y + hh / 2
                    score = float(det.score[0]) if det.score else 0.5
                    area = (ww * hh) / max(1.0, orig_w * orig_h)
                    center_bias = 1.0 - (abs((cx / max(1.0, orig_w)) - 0.5) * 0.3)
                    total = score * 0.6 + area * 2.0 + center_bias * 0.2
                    cand = FaceSample(t=t, cx=cx, cy=cy, w=ww, h=hh, score=total)
                    if best is None or cand.score > best.score:
                        best = cand
            if best is not None:
                samples.append(best)
            idx += 1
    cap.release()
    return samples


def _detect_faces_opencv(video_path: Path, sample_fps: float, start_sec: float = 0.0, duration_sec: float = 0.0) -> list[FaceSample]:
    try:
        import cv2  # type: ignore
    except Exception:
        return []
    try:
        cascade_path = getattr(getattr(cv2, "data", None), "haarcascades", "") + "haarcascade_frontalface_default.xml"
        if not cascade_path or not hasattr(cv2, "CascadeClassifier"):
            return []
        cascade = cv2.CascadeClassifier(cascade_path)
        if cascade.empty():
            return []
    except Exception:
        return []
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return []
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    step = max(1, int(round(fps / max(0.5, sample_fps))))
    samples: list[FaceSample] = []
    end_sec = (start_sec + duration_sec) if duration_sec > 0 else float("inf")
    if start_sec > 0:
        cap.set(cv2.CAP_PROP_POS_MSEC, start_sec * 1000.0)
    idx = 0
    while True:
        if idx % step != 0:
            # P0.3: skip decode for non-sampled frames.
            t_est = start_sec + (idx / (fps if fps and fps > 0 else 30.0))
            if t_est > end_sec:
                break
            if not cap.grab():
                break
            idx += 1
            continue
        ok, frame = cap.read()
        if not ok:
            break
        t_abs = _frame_time(cap, fps, start_sec, idx)
        if t_abs < start_sec - 0.05:
            idx += 1
            continue
        if t_abs > end_sec:
            break
        t = max(0.0, t_abs - start_sec)
        det_frame, scale = _downscale_for_analysis(frame, max_width=640)
        gray = cv2.cvtColor(det_frame, cv2.COLOR_BGR2GRAY)
        faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(40, 40))
        best = None
        orig_h, orig_w = frame.shape[:2]
        inv = (1.0 / scale) if scale > 0 else 1.0
        for (x, y, ww, hh) in faces:
            x = x * inv; y = y * inv; ww = ww * inv; hh = hh * inv
            cx = x + ww / 2
            cy = y + hh / 2
            area = (ww * hh) / max(1.0, orig_w * orig_h)
            center_bias = 1.0 - (abs((cx / max(1.0, orig_w)) - 0.5) * 0.3)
            total = area * 2.0 + center_bias * 0.2
            cand = FaceSample(t=t, cx=float(cx), cy=float(cy), w=float(ww), h=float(hh), score=float(total))
            if best is None or cand.score > best.score:
                best = cand
        if best is not None:
            samples.append(best)
        idx += 1
    cap.release()
    return samples


def _smooth_centers(samples: list[FaceSample], duration: float, config: RenderConfig, frame_w: int, crop_w: int) -> list[tuple[float, float]]:
    if duration <= 0:
        duration = samples[-1].t if samples else 1.0
    # build key points (t, x_left)
    default_x = (frame_w - crop_w) / 2
    points: list[tuple[float, float]] = []
    last_x = default_x
    alpha = _clamp(config.smart_crop_smooth_alpha, 0.01, 1.0)
    deadzone = max(0, int(config.smart_crop_deadzone_px))
    max_speed = max(10.0, float(config.smart_crop_max_pan_speed))  # px/s

    # If no samples, static center
    if not samples:
        return [(0.0, default_x), (duration, default_x)]

    # sample at 0..duration
    # Create timeline at 0.25s
    step = 0.25
    t = 0.0
    si = 0
    prev_t = 0.0
    while t <= duration + 0.001:
        # nearest sample at or before t
        while si + 1 < len(samples) and samples[si + 1].t <= t:
            si += 1
        s = samples[si] if samples and samples[si].t <= t + 0.5 else None
        if s is None and samples:
            # use first
            s = samples[0]
        if s is None:
            target = default_x
        else:
            target = s.cx - (crop_w / 2)
        target = _clamp(target, 0.0, max(0.0, frame_w - crop_w))

        # deadzone
        if abs(target - last_x) < deadzone:
            target = last_x
        # EMA
        smoothed = (alpha * target) + ((1 - alpha) * last_x)
        # speed limit
        dt = max(0.001, t - prev_t) if t > 0 else step
        max_delta = max_speed * dt
        delta = _clamp(smoothed - last_x, -max_delta, max_delta)
        new_x = _clamp(last_x + delta, 0.0, max(0.0, frame_w - crop_w))
        points.append((round(t, 3), round(new_x, 2)))
        last_x = new_x
        prev_t = t
        t += step
    if points and points[-1][0] < duration:
        points.append((round(duration, 3), points[-1][1]))
    return points


def _escape_ffmpeg_expr(expr: str) -> str:
    """Escape commas for ffmpeg filtergraph option parsing.

    Commas separate filter options in ffmpeg, so expression-level commas
    (e.g. if/lt args) must be escaped as \\,. We pass args via argv (no shell),
    so a single backslash escape is sufficient.
    """
    return expr.replace(",", "\\,")


def build_crop_x_expression(points: list[tuple[float, float]], default_x: float) -> str:
    if not points:
        return f"{default_x:.2f}"
    # Piecewise linear expression using nested if(lt(t,...),...)
    # FFmpeg expression supports: if, lt, lerp, t
    # Build from end to start
    expr = f"{points[-1][1]:.2f}"
    for i in range(len(points) - 2, -1, -1):
        t0, x0 = points[i]
        t1, x1 = points[i + 1]
        if t1 <= t0:
            continue
        # linear interpolation x0 + (x1-x0)*(t-t0)/(t1-t0)
        seg = f"({x0:.2f}+({x1-x0:.2f})*((t-{t0:.3f})/{(t1-t0):.3f}))"
        expr = f"if(lt(t,{t1:.3f}),{seg},{expr})"
    # for t before first point
    expr = f"if(lt(t,{points[0][0]:.3f}),{points[0][1]:.2f},{expr})"
    return _escape_ffmpeg_expr(expr)


def plan_smart_crop(video_path: Path, config: RenderConfig, start_sec: float = 0.0, duration_sec: float = 0.0) -> dict[str, Any]:
    """Analyze a clip and return ffmpeg crop expression + metadata."""
    w, h, dur_src = _probe_size(video_path)
    dur = duration_sec if duration_sec > 0 else dur_src
    crop_w = config.short_width
    crop_h = config.short_height

    try:
        samples = _detect_faces_mediapipe(video_path, config.smart_crop_sample_fps, start_sec=start_sec, duration_sec=dur)
        method = "mediapipe"
    except Exception:
        samples = []
        method = "mediapipe-error"
    if not samples:
        try:
            samples = _detect_faces_opencv(video_path, config.smart_crop_sample_fps, start_sec=start_sec, duration_sec=dur)
            method = "opencv-haar" if samples else "fallback-center"
        except Exception:
            samples = []
            method = "fallback-center"

    if not samples:
        return {
            "ok": True,
            "enabled": True,
            "method": method,
            "samples": 0,
            "x_expression": f"(in_w-{crop_w})/2",
            "y_expression": f"(in_h-{crop_h})/2",
            "note": "Nenhum rosto detectado ou depend?ncia indispon?vel; usando crop central.",
        }

    norm_points: list[tuple[float, float]] = []
    last_norm = 0.5
    alpha = _clamp(config.smart_crop_smooth_alpha, 0.01, 1.0)
    deadzone_norm = max(0.0, config.smart_crop_deadzone_px / max(1, w))
    max_speed_norm = max(0.01, config.smart_crop_max_pan_speed / max(1, w))
    t = 0.0
    step = max(0.1, 1.0 / max(1.0, float(config.smart_crop_sample_fps)))
    si = 0
    prev_t = 0.0
    while t <= (dur + 0.001):
        while si + 1 < len(samples) and samples[si + 1].t <= t:
            si += 1
        s = samples[si] if samples and samples[si].t <= t + step else None
        if s is None and samples:
            s = min(samples, key=lambda it: abs(it.t - t))
        target = (s.cx / w) if s else 0.5
        target = _clamp(target, 0.0, 1.0)
        if abs(target - last_norm) < deadzone_norm:
            target = last_norm
        smoothed = (alpha * target) + ((1 - alpha) * last_norm)
        dt = max(0.001, t - prev_t) if t > 0 else step
        max_delta = max_speed_norm * dt
        delta = _clamp(smoothed - last_norm, -max_delta, max_delta)
        new_norm = _clamp(last_norm + delta, 0.0, 1.0)
        norm_points.append((round(t, 3), round(new_norm, 4)))
        last_norm = new_norm
        prev_t = t
        t += step
    if norm_points and norm_points[-1][0] < dur:
        norm_points.append((round(dur, 3), norm_points[-1][1]))

    # Downsample to keep ffmpeg expression small/stable (nested ifs grow quickly).
    max_points = 24
    if len(norm_points) > max_points:
        keep: list[tuple[float, float]] = []
        last_idx = len(norm_points) - 1
        for i in range(max_points):
            idx = round(i * last_idx / (max_points - 1))
            keep.append(norm_points[idx])
        # ensure last point preserved
        if keep[-1][0] != norm_points[-1][0]:
            keep[-1] = norm_points[-1]
        norm_points = keep

    # Piecewise linear x expression in scaled output space: x = (in_w-out_w)*norm(t)
    expr = f"((in_w-out_w)*{norm_points[-1][1]:.4f})"
    for i in range(len(norm_points) - 2, -1, -1):
        t0, n0 = norm_points[i]
        t1, n1 = norm_points[i + 1]
        if t1 <= t0:
            continue
        seg_norm = f"({n0:.4f}+({n1-n0:.4f})*((t-{t0:.3f})/{(t1-t0):.3f}))"
        seg = f"((in_w-out_w)*{seg_norm})"
        expr = f"if(lt(t,{t1:.3f}),{seg},{expr})"
    expr = f"if(lt(t,{norm_points[0][0]:.3f}),((in_w-out_w)*{norm_points[0][1]:.4f}),{expr})"
    expr = _escape_ffmpeg_expr(expr)

    return {
        "ok": True,
        "enabled": True,
        "method": method,
        "samples": len(samples),
        "duration_sec": dur,
        "x_expression": expr,
        "y_expression": "(in_h-out_h)/2",
        "note": f"Tracking ativo com {len(samples)} amostras ({method}).",
    }

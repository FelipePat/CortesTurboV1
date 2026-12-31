from __future__ import annotations

import argparse
import hmac
import html
import json
import mimetypes
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import shutil
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from cortes import __version__
from cortes.config import RenderConfig
from cortes.models import VideoJob
from cortes.paths import get_paths
from cortes.pipeline.runner import JobError, run_job
from cortes.utils.deps import check_all, check_optional, missing_required, quick_engine_status
from cortes.utils.engines import ensure_managed_path
from cortes.utils.fs import (
    ensure_dir,
    path_exists,
    path_is_dir,
    path_is_file,
    path_open_read_binary,
    path_read_bytes,
    path_replace,
    path_rmtree,
    path_size,
    path_unlink,
    read_json,
    read_text,
    write_json_atomic,
)

ROOT = Path(__file__).resolve().parent
_paths = get_paths()
FRONTEND_DIR = _paths.frontend_dir
DATA_DIR = _paths.data_dir
OUTPUT_DIR = _paths.output_dir
ASSETS_MUSICAS_DIR = _paths.bgm_dir
JOBS_DIR = _paths.jobs_dir
HOST = "127.0.0.1"
PORT = 8000
MAX_GEMINI_CHARS = 200_000
MAX_BODY_BYTES = 2_500_000
_STREAM_CHUNK = 1024 * 1024  # 1 MB por bloco ao servir arquivos
_RANGE_BYTES_RE = re.compile(r"bytes=(\d*)-(\d*)", re.IGNORECASE)
TOKEN_PLACEHOLDER = "__CORTES_CONTROL_TOKEN__"
VERSION_PLACEHOLDER = "__CORTES_VERSION__"
CSP_HEADER = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; media-src 'self'; connect-src 'self'; font-src 'self'; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)
_CONTROL_TOKEN = ""
_CONTROL_TOKEN_EPHEMERAL = False


class _PayloadTooLarge(ValueError):
    pass


def _init_control_token(token: str | None = None) -> str:
    """Define o token de controle da execução (env do launcher ou efêmero por start)."""
    global _CONTROL_TOKEN, _CONTROL_TOKEN_EPHEMERAL
    if token is None:
        token = os.environ.get("CORTES_CONTROL_TOKEN", "")
    token = (token or "").strip()
    if token:
        _CONTROL_TOKEN = token
        _CONTROL_TOKEN_EPHEMERAL = False
    else:
        _CONTROL_TOKEN = secrets.token_urlsafe(32)
        _CONTROL_TOKEN_EPHEMERAL = True
    return _CONTROL_TOKEN


def _refresh_paths(data_dir: str | None = None, frontend_dir: str | None = None) -> None:
    """Reconfigura diretorios em tempo de execucao (--data-dir / testes)."""
    global _paths, FRONTEND_DIR, DATA_DIR, OUTPUT_DIR, ASSETS_MUSICAS_DIR, JOBS_DIR
    if data_dir:
        os.environ["CORTES_DATA_DIR"] = str(Path(data_dir).expanduser())
    if frontend_dir:
        os.environ["CORTES_FRONTEND_DIR"] = str(Path(frontend_dir).expanduser())
    _paths = get_paths()
    override_frontend = os.environ.get("CORTES_FRONTEND_DIR", "").strip()
    FRONTEND_DIR = Path(override_frontend).expanduser() if override_frontend else _paths.frontend_dir
    DATA_DIR = _paths.data_dir
    OUTPUT_DIR = _paths.output_dir
    ASSETS_MUSICAS_DIR = _paths.bgm_dir
    JOBS_DIR = _paths.jobs_dir


def _is_allowed_origin(origin: str, port: int | None = None) -> bool:
    if not origin or not isinstance(origin, str):
        return False
    try:
        parsed = urlparse(origin)
    except Exception:
        return False
    if parsed.scheme != "http":
        return False
    if parsed.username or parsed.password:
        return False
    if parsed.path not in ("", "/") or parsed.params or parsed.query or parsed.fragment:
        return False
    if parsed.hostname not in {"127.0.0.1", "localhost"}:
        return False
    allowed_port = int(port or PORT)
    try:
        return int(parsed.port or 80) == allowed_port
    except (TypeError, ValueError):
        return False


def _is_allowed_host(host: str, port: int) -> bool:
    value = (host or "").strip().lower()
    if not value:
        return False
    allowed = {f"127.0.0.1:{int(port)}", f"localhost:{int(port)}"}
    if int(port) == 80:
        allowed.update({"127.0.0.1", "localhost"})
    return value in allowed


def _parse_byte_range(value: str, total: int) -> tuple[int, int] | None:
    """Interpreta um único intervalo 'bytes=início-fim' (fim inclusivo).

    Retorna None para cabeçalho inválido, multi-range, unidade desconhecida ou
    intervalo insatisfazível (start além do fim, fim antes do início, sufixo 0).
    """
    if total <= 0:
        return None
    match = _RANGE_BYTES_RE.fullmatch((value or "").strip())
    if not match:
        return None
    start_raw, end_raw = match.group(1), match.group(2)
    if not start_raw and not end_raw:
        return None
    if start_raw:
        start = int(start_raw)
        if start >= total:
            return None
        end = int(end_raw) if end_raw else total - 1
        if end < start:
            return None
        return start, min(end, total - 1)
    suffix = int(end_raw)
    if suffix <= 0:
        return None
    return max(0, total - suffix), total - 1


def _render_index_html(raw: bytes) -> bytes:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw
    if TOKEN_PLACEHOLDER in text:
        token = html.escape(_CONTROL_TOKEN, quote=True)
        text = text.replace(TOKEN_PLACEHOLDER, token)
    if VERSION_PLACEHOLDER in text:
        text = text.replace(VERSION_PLACEHOLDER, html.escape(__version__, quote=True))
    return text.encode("utf-8")


def _is_busy() -> bool:
    with _job_lock:
        return any(j.get("status") == "running" for j in _jobs.values())


def _active_job() -> dict | None:
    with _job_lock:
        running = [dict(j) for j in _jobs.values() if j.get("status") == "running"]
        if running:
            job = max(running, key=lambda j: (str(j.get("started_at") or ""), str(j.get("job_id") or "")))
            return _job_public(job)
        interrupted = [dict(j) for j in _jobs.values() if j.get("status") == "interrupted" and str(j.get("manifest") or "")]
    if not interrupted:
        return None
    job = max(interrupted, key=lambda j: (str(j.get("interrupted_at") or j.get("started_at") or ""), str(j.get("job_id") or "")))
    return _job_public(job)


def _health_payload(details: bool = False) -> dict:
    quick = quick_engine_status()
    required_ok = all(quick.get(k, False) for k in ("ffmpeg", "ffprobe", "yt-dlp"))
    payload = {
        "ok": True,
        "service": "cortes-turbo",
        "name": "CortesTURBO",
        "version": __version__,
        "pid": os.getpid(),
        "busy": _is_busy(),
        "data_dir": str(DATA_DIR),
        "ready": required_ok,
        "engines": quick,
    }
    if details:
        statuses = check_all()
        optional = check_optional()
        payload["details"] = {
            "required": [
                {"name": s.name, "ok": s.ok, "path": s.path or "", "version": s.version, "error": s.error}
                for s in statuses
            ],
            "optional": [
                {"name": s.name, "ok": s.ok, "path": s.path or "", "version": s.version, "error": s.error}
                for s in optional
            ],
            "missing": [s.name for s in missing_required(statuses)],
        }
    return payload

_job_lock = threading.Lock()
_jobs: dict[str, dict] = {}
_JOBS_STATE_PATH = None  # type: ignore[assignment]


def _jobs_state_path() -> Path:
    return DATA_DIR / "jobs" / "job_state.json"


def _atomic_write_json_file(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _persist_jobs_state() -> None:
    try:
        with _job_lock:
            snapshot = {jid: dict(job) for jid, job in _jobs.items()}
        _atomic_write_json_file(_jobs_state_path(), {"schema": 1, "updated_at": now_iso(), "jobs": snapshot})
    except Exception:
        # persistência de estado não pode derrubar o servidor
        pass


def _load_jobs_state() -> None:
    path = _jobs_state_path()
    if not path.exists():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, dict):
        return
    loaded: dict[str, dict] = {}
    for jid, job in jobs.items():
        if not isinstance(job, dict):
            continue
        j = dict(job)
        if j.get("status") == "running":
            j["status"] = "interrupted"
            j["phase"] = "interrupted"
            j["error"] = j.get("error") or "Servidor reiniciado durante o job. Use Retomar job para continuar."
            j["interrupted_at"] = now_iso()
            j["eta_sec"] = None
        loaded[str(jid)] = j
    with _job_lock:
        _jobs.clear()
        _jobs.update(loaded)


def _cleanup_orphan_temp_files(root: Path | None = None) -> list[str]:
    """Remove temporários órfãos de render (nunca MP4 finais/publicados)."""
    base = OUTPUT_DIR if root is None else root
    removed: list[str] = []
    if not base.exists():
        return removed
    patterns = ["*.tmp.mp4", "*.tmp.wav", "*.tmp.ass", "*.audio.tmp.wav", "clip.audio.tmp.wav", "clip.subbed.tmp.mp4"]
    for pat in patterns:
        for p in base.rglob(pat):
            try:
                if p.is_file():
                    p.unlink()
                    removed.append(str(p))
            except Exception:
                pass
    # limpa .tmp.json antigos de manifest/metadata só se muito óbvio? não: pode ser write em andamento de outro processo
    return removed


def _json_response(handler: BaseHTTPRequestHandler, status: int, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    origin = handler.headers.get("Origin", "")
    try:
        request_port = handler.server.server_address[1]
    except Exception:
        request_port = PORT
    host_ok = _is_allowed_host(handler.headers.get("Host", ""), request_port)
    if host_ok and _is_allowed_origin(origin, request_port):
        handler.send_header("Access-Control-Allow-Origin", origin)
        handler.send_header("Vary", "Origin")
    if getattr(handler, "close_connection", False):
        handler.send_header("Connection", "close")
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
    handler.send_header("Access-Control-Allow-Headers", "Content-Type, X-Cortes-Token")
    handler.end_headers()
    handler.wfile.write(body)


def _error(handler: BaseHTTPRequestHandler, status: int, message: str) -> None:
    _json_response(handler, status, {"error": message})


def _discard_request_body(handler: BaseHTTPRequestHandler) -> bool:
    """Consome o corpo pendente para fechar a conexão sem RST; False se não for possível drenar."""
    try:
        length = int(handler.headers.get("Content-Length", "0") or "0")
    except (TypeError, ValueError):
        return False
    if length <= 0 or length > MAX_BODY_BYTES:
        return False
    remaining = length
    while remaining > 0:
        chunk = handler.rfile.read(min(remaining, 65536))
        if not chunk:
            break
        remaining -= len(chunk)
    return remaining == 0


def _read_json_body(handler: BaseHTTPRequestHandler) -> dict:
    raw_length = handler.headers.get("Content-Length", "0")
    try:
        length = int(raw_length or "0")
    except (TypeError, ValueError) as e:
        handler.close_connection = True
        raise ValueError("Content-Length inválido.") from e
    if length < 0:
        handler.close_connection = True
        raise ValueError("Content-Length inválido.")
    if length > MAX_BODY_BYTES:
        handler.close_connection = True
        raise _PayloadTooLarge("Corpo da requisição muito grande.")
    raw = handler.rfile.read(length) if length else b""
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        raise ValueError("JSON inválido.") from e
    if not isinstance(data, dict):
        raise ValueError("JSON deve ser um objeto.")
    return data


def _is_youtube_url(url: str) -> bool:
    u = (url or "").strip()
    try:
        p = urlparse(u)
    except Exception:
        return False
    host = (p.netloc or "").lower()
    path = (p.path or "").lower()
    if host not in {"www.youtube.com", "youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}:
        return False
    if host == "youtu.be":
        return len(path.strip("/")) > 0
    return path.startswith("/watch") or path.startswith("/shorts/") or path.startswith("/live/") or path.startswith("/embed/") or path.startswith("/v/")


def _safe_float(value, default: float, min_v: float, max_v: float, name: str) -> float:
    if value is None or value == "":
        return default
    try:
        v = float(value)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"{name} inválido.") from e
    if v < min_v or v > max_v:
        raise ValueError(f"{name} fora da faixa permitida ({min_v}..{max_v}).")
    return v


def _safe_int(value, default: int, min_v: int, max_v: int, name: str) -> int:
    if value is None or value == "":
        return default
    try:
        v = int(value)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"{name} inválido.") from e
    if v < min_v or v > max_v:
        raise ValueError(f"{name} fora da faixa permitida ({min_v}..{max_v}).")
    return v


def _apply_config_payload(data: dict, cfg: RenderConfig) -> RenderConfig:
    """Aplica somente overrides explícitos do payload sobre ``cfg``.

    Campos ausentes preservam o valor atual de ``cfg`` (importante para
    ``/api/resume``, que parte do ``manifest["config"]``).
    """
    from cortes.config import apply_render_profile, SUPPORTED_PROFILES

    explicit_profile = data.get("profile")
    auto_hw = bool(data.get("auto_hw"))
    if explicit_profile is not None and str(explicit_profile).strip():
        profile = str(explicit_profile).strip().lower()
        if profile not in SUPPORTED_PROFILES:
            raise ValueError("profile deve ser quality, balanced, turbo ou custom.")
        apply_render_profile(cfg, profile, auto_hw=auto_hw)
    elif auto_hw:
        apply_render_profile(cfg, cfg.profile, auto_hw=True)
    cfg.margin_before = _safe_float(data.get("margin_before"), cfg.margin_before, 0.0, 10.0, "margin_before")
    cfg.margin_after = _safe_float(data.get("margin_after"), cfg.margin_after, 0.0, 10.0, "margin_after")
    mode = str(data.get("mode") or cfg.mode).strip().lower()
    if mode not in {"accurate", "fast"}:
        raise ValueError("mode deve ser accurate ou fast.")
    cfg.mode = mode
    # Optional explicit overrides
    if data.get("video_encoder"):
        cfg.video_encoder = str(data.get("video_encoder"))
        cfg.profile = "custom"
    if data.get("video_preset"):
        cfg.video_preset = str(data.get("video_preset"))
        cfg.profile = "custom"
    if data.get("video_crf") is not None and data.get("video_crf") != "":
        cfg.video_crf = _safe_int(data.get("video_crf"), cfg.video_crf, 0, 51, "video_crf")
        cfg.profile = "custom"

    short_crop_explicit = bool(data.get("short_crop"))
    short_crop = str(data.get("short_crop") or cfg.short_crop).strip().lower()
    if short_crop not in {"center", "left", "right", "custom", "smart"}:
        raise ValueError("short_crop inválido.")
    cfg.short_crop = short_crop
    if short_crop_explicit and short_crop != "smart":
        cfg.smart_crop_enabled = False
    cfg.short_crop_x = _safe_float(data.get("crop_x"), cfg.short_crop_x, 0.0, 1.0, "crop_x")

    if bool(data.get("smart_crop")) or short_crop == "smart":
        cfg.smart_crop_enabled = True
        cfg.short_crop = "smart"
    if bool(data.get("no_smart_crop")):
        cfg.smart_crop_enabled = False
        if cfg.short_crop == "smart":
            cfg.short_crop = "center"

    bgm = str(data.get("bgm") or "").strip()
    if bgm:
        if bgm.lower() in {"off", "none", "disabled", "false", "0", ""}:
            cfg.bgm_enabled = False
            cfg.bgm_track = ""
        else:
            cfg.bgm_enabled = True
            if bgm.lower() == "random":
                cfg.bgm_mode = "random"
                cfg.bgm_track = ""
            else:
                cfg.bgm_mode = "fixed"
                cfg.bgm_track = bgm
    if bool(data.get("no_bgm")):
        cfg.bgm_enabled = False
    if data.get("bgm_dir"):
        cfg.bgm_dir = str(data.get("bgm_dir"))
    cfg.bgm_volume_db = _safe_float(data.get("bgm_volume_db"), cfg.bgm_volume_db, -60.0, 0.0, "bgm_volume_db")

    if bool(data.get("subs")):
        cfg.subs_enabled = True
    if bool(data.get("no_subs")):
        cfg.subs_enabled = False
    if data.get("subs_model"):
        cfg.subs_model = str(data.get("subs_model")).strip() or cfg.subs_model

    if "no_thumbs" in data:
        cfg.thumbnails_enabled = not bool(data.get("no_thumbs"))
    cfg.thumb_candidates = _safe_int(data.get("thumb_candidates"), cfg.thumb_candidates, 1, 10, "thumb_candidates")
    cfg.thumb_offset_sec = _safe_float(data.get("thumb_offset"), cfg.thumb_offset_sec, 0.0, 30.0, "thumb_offset")
    cfg.thumb_step_sec = _safe_float(data.get("thumb_step"), cfg.thumb_step_sec, 0.5, 30.0, "thumb_step")

    # Limpeza da fonte baixada após concluir com sucesso (default: ligado).
    # Nunca apaga source_file local externo (proteção aplicada no runner).
    if "delete_source" in data:
        cfg.delete_source_after_done = bool(data.get("delete_source"))
    if bool(data.get("no_delete_source")):
        cfg.delete_source_after_done = False
    if bool(data.get("keep_source")):
        cfg.delete_source_after_done = False

    # T53 - layout split (1.x)
    if data.get("short_layout") is not None and str(data.get("short_layout")).strip() != "":
        short_layout = str(data.get("short_layout")).strip().lower()
        if short_layout not in {"fill", "split_top"}:
            raise ValueError("short_layout deve ser fill ou split_top.")
        cfg.short_layout = short_layout
    if data.get("short_layout_bottom") is not None and str(data.get("short_layout_bottom")).strip() != "":
        short_layout_bottom = str(data.get("short_layout_bottom")).strip().lower()
        if short_layout_bottom not in {"blur", "broll", "title", "solid"}:
            raise ValueError("short_layout_bottom deve ser blur, broll, title ou solid.")
        cfg.short_layout_bottom = short_layout_bottom
    if data.get("broll_dir") is not None:
        raw_broll = str(data.get("broll_dir") or "").strip() or cfg.short_broll_dir
        candidate = Path(raw_broll).expanduser()
        is_rel = not candidate.is_absolute()
        if is_rel:
            candidate = (DATA_DIR / candidate)
        try:
            resolved = candidate.resolve()
            resolved.relative_to(DATA_DIR.resolve())
        except Exception as e:
            raise ValueError("broll_dir deve ficar dentro da pasta de dados do CortesTURBO.") from e
        # A8: preservar forma relativa quando entrada for relativa (evita vazar caminho absoluto).
        cfg.short_broll_dir = str(resolved.relative_to(DATA_DIR.resolve())) if is_rel else str(resolved)
    if data.get("short_title") is not None:
        cfg.short_title_text = str(data.get("short_title") or "")
    if data.get("short_title_font") is not None:
        cfg.short_title_font = str(data.get("short_title_font") or "").strip() or cfg.short_title_font
    if data.get("short_title_fontsize") is not None and str(data.get("short_title_fontsize")).strip() != "":
        cfg.short_title_fontsize = _safe_int(data.get("short_title_fontsize"), cfg.short_title_fontsize, 24, 120, "short_title_fontsize")
    if data.get("short_bottom_color") is not None:
        color = str(data.get("short_bottom_color") or "").strip() or cfg.short_bottom_color
        import re as _re
        if not _re.fullmatch(r"(?:[A-Za-z][A-Za-z0-9_]*|#[0-9A-Fa-f]{6})", color):
            raise ValueError("short_bottom_color inválida. Use nome seguro (ex.: black) ou hex #RRGGBB.")
        cfg.short_bottom_color = color
    return cfg


def _validate_common_payload(data: dict, *, require_gemini: bool) -> dict:
    url = str(data.get("url") or "").strip()
    source_file = str(data.get("source_file") or "").strip()
    gemini_text = str(data.get("gemini_text") or "")
    only = str(data.get("only") or "all").strip().lower() or "all"

    if not url and not source_file:
        raise ValueError("Informe a URL do YouTube ou um source_file local.")
    if url and not _is_youtube_url(url):
        raise ValueError("URL inválida. Use um link do YouTube (watch, shorts ou youtu.be).")
    if source_file:
        sf = Path(source_file).expanduser()
        if not sf.exists() or not sf.is_file():
            raise ValueError("source_file não encontrado no disco.")
    if require_gemini and not gemini_text.strip():
        raise ValueError("gemini_text é obrigatório.")
    if len(gemini_text) > MAX_GEMINI_CHARS:
        raise ValueError(f"gemini_text muito grande (máx. {MAX_GEMINI_CHARS} caracteres).")
    if only not in {"all", "long", "short"}:
        raise ValueError("only deve ser all, long ou short.")

    cfg = _apply_config_payload(data, RenderConfig())

    return {
        "url": url,
        "source_file": source_file,
        "gemini_text": gemini_text,
        "only": only,
        "config": cfg,
        "force": bool(data.get("force")),
    }
def _resolve_inside(base: Path, rel: str) -> Path:
    # rel may be URL path like /output/...
    rel = (rel or "").lstrip("/\\")
    candidate = (base / rel).resolve()
    base_resolved = base.resolve()
    try:
        candidate.relative_to(base_resolved)
    except Exception as e:  # noqa: BLE001
        raise PermissionError("Caminho fora do diretório permitido.") from e
    return candidate


def _safe_manifest_path(manifest_value: str) -> Path:
    if not manifest_value:
        raise ValueError("manifest é obrigatório.")
    p = Path(manifest_value)
    if not p.is_absolute():
        p = (DATA_DIR / p).resolve()
    else:
        p = p.resolve()
    try:
        p.relative_to(OUTPUT_DIR.resolve())
    except Exception as e:  # noqa: BLE001
        raise ValueError("manifest deve estar dentro de output/.") from e
    if not p.exists() or not p.is_file() or p.name.lower() != "manifest.json":
        raise ValueError("manifest.json não encontrado em output/.")
    return p


def _job_public(job: dict) -> dict:
    out = {
        "job_id": job.get("job_id"),
        "kind": job.get("kind", "render"),
        "status": job.get("status"),
        "manifest": job.get("manifest", ""),
        "layout": job.get("layout", ""),
        "processed": job.get("processed", 0),
        "skipped": job.get("skipped", 0),
        "failed": job.get("failed", 0),
        "total": job.get("total", 0),
        "errors": job.get("errors", []),
        "warnings": job.get("warnings", []),
        "error": job.get("error", ""),
        "phase": job.get("phase", ""),
        "started_at": job.get("started_at", ""),
        "elapsed_sec": job.get("elapsed_sec", 0),
        "eta_sec": job.get("eta_sec", None),
        "current_clip": job.get("current_clip", ""),
    }
    # resultado de pós-jobs (ex.: youtube-copy) para compatibilidade/polling
    if job.get("result") is not None:
        out["result"] = job.get("result")
    return out


def _start_job(target, *args, kind: str = "render", manifest: str = "", meta: dict | None = None) -> str:
    from cortes.utils.subprocessx import clear_cancel
    with _job_lock:
        for j in _jobs.values():
            if j.get("status") == "running":
                raise RuntimeError("RUNNING")
        job_id = uuid.uuid4().hex[:12]
        job = {
            "job_id": job_id,
            "kind": str(kind or "render"),
            "status": "running",
            "manifest": str(manifest or ""),
            "layout": "",
            "processed": 0,
            "skipped": 0,
            "failed": 0,
            "total": 0,
            "errors": [],
            "warnings": [],
            "error": "",
            "phase": "starting",
            "started_at": now_iso(),
            "elapsed_sec": 0.0,
            "eta_sec": None,
            "current_clip": "",
            "result": None,
        }
        if isinstance(meta, dict):
            for k, v in meta.items():
                if k not in job:
                    job[k] = v
        _jobs[job_id] = job
    clear_cancel()
    _persist_jobs_state()

    def progress_cb(update: dict) -> None:
        with _job_lock:
            cur = _jobs.get(job_id)
            if not cur or cur.get("status") != "running":
                return
            for k in ["phase", "started_at", "elapsed_sec", "eta_sec", "current_clip", "processed", "skipped", "failed", "total", "manifest", "layout", "result"]:
                if k in update and update[k] is not None:
                    cur[k] = update[k]
            _jobs[job_id] = cur

        now = time.time()
        if now - getattr(progress_cb, "_last_persist", 0.0) >= 2.0 or str(update.get("phase") or "") in {"done", "failed", "cancelled"}:
            progress_cb._last_persist = now  # type: ignore[attr-defined]
            _persist_jobs_state()
    progress_cb._last_persist = 0.0  # type: ignore[attr-defined]

    def worker():
        try:
            result = target(*args, progress_cb=progress_cb)
            with _job_lock:
                cur = _jobs.get(job_id, {})
                if cur.get("status") == "cancelled":
                    return
                if isinstance(result, dict) and result.get("cancelled"):
                    cur.update({"status": "cancelled", "phase": "cancelled", "eta_sec": 0.0})
                    if not cur.get("error"):
                        cur["error"] = "Cancelado pelo usuario."
                else:
                    cur.update({"status": "done", "phase": "done", "eta_sec": 0.0})
                if isinstance(result, dict):
                    for k in ["manifest", "layout", "processed", "skipped", "failed", "total", "errors", "warnings", "phase", "started_at", "elapsed_sec", "eta_sec", "current_clip", "result"]:
                        if k in result:
                            cur[k] = result[k]
                _jobs[job_id] = cur
            _persist_jobs_state()
            _cleanup_orphan_temp_files()
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if isinstance(e, JobError):
                msg = str(e)
            with _job_lock:
                cur = _jobs.get(job_id, {})
                was_cancelled = cur.get("status") == "cancelled"
                if not was_cancelled:
                    cur.update({"status": "failed", "error": msg[:1000], "phase": "failed", "eta_sec": None})
                    _jobs[job_id] = cur
            _persist_jobs_state()
            _cleanup_orphan_temp_files()
            if was_cancelled:
                return

    t = threading.Thread(target=worker, daemon=True, name=f"cortes-job-{job_id}")
    t.start()
    return job_id


def _wait_job(job_id: str, timeout_sec: float) -> dict:
    deadline = time.time() + max(1.0, float(timeout_sec))
    while time.time() < deadline:
        with _job_lock:
            job = dict(_jobs.get(job_id) or {})
        if not job:
            return {"status": "missing", "error": "Job nao encontrado."}
        if job.get("status") != "running":
            return job
        time.sleep(0.2)
    with _job_lock:
        job = dict(_jobs.get(job_id) or {})
    return job


def _start_postop_job(kind: str, manifest: str, runner) -> str:
    return _start_job(runner, kind=kind, manifest=str(manifest or ""))


def _run_job_payload(data: dict, dry_run: bool, progress_cb=None) -> dict:
    parsed = _validate_common_payload(data, require_gemini=True)
    job = VideoJob(
        url=parsed["url"],
        gemini_text=parsed["gemini_text"],
        source_file=parsed["source_file"],
        only=parsed["only"],
    )
    return run_job(job, output_base=OUTPUT_DIR, config=parsed["config"], dry_run=dry_run, force=parsed["force"], verbose=False, progress_cb=progress_cb)


def _clips_payload(result: dict) -> list[dict]:
    clips = []
    for c in result.get("clips", []) or []:
        clips.append({
            "id": c.get("id"),
            "category": c.get("category"),
            "title": c.get("title"),
            "start_sec": c.get("start_sec"),
            "end_sec": c.get("end_sec"),
            "duration_sec": c.get("duration_sec"),
            "hook": c.get("hook", ""),
            "context": c.get("context", ""),
            "status": c.get("status", "pending"),
        })
    return clips


def _list_bgm_tracks() -> list[str]:
    exts = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
    if not ASSETS_MUSICAS_DIR.exists():
        return []
    return sorted([p.name for p in ASSETS_MUSICAS_DIR.iterdir() if p.is_file() and p.suffix.lower() in exts])


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00','Z')


def _is_under_root(p: Path) -> bool:
    try:
        p.resolve().relative_to(DATA_DIR.resolve())
        return True
    except Exception:
        return False


def _safe_delete_path(p: Path) -> bool:
    # Only delete files/dirs inside output root
    try:
        rp = p.resolve()
        rp.relative_to(OUTPUT_DIR.resolve())
    except Exception:
        return False
    if not path_exists(rp):
        return False
    if path_is_dir(rp):
        path_rmtree(rp, ignore_errors=False)
    else:
        path_unlink(rp, missing_ok=False)
    return True


def _files_for_manifest(manifest_path: Path) -> list[dict]:
    data = read_json(manifest_path)
    clips = data.get("clips", {}) or {}
    items: list[dict] = []
    def rel_url(p: Path) -> str:
        try:
            rp = p.resolve().relative_to(DATA_DIR.resolve())
        except Exception:
            return ""
        return "/" + rp.as_posix()

    for clip_id, entry in clips.items():
        out = str(entry.get("output_path") or "")
        if not out:
            continue
        clip_mp4 = Path(out)
        if not path_exists(clip_mp4):
            continue
        clip_dir = clip_mp4.parent
        thumb = clip_dir / "thumb_base.png"
        prompt = clip_dir / "thumb_prompt.txt"
        publish = entry.get("publish") if isinstance(entry.get("publish"), dict) else {}
        publish_video = Path(str(publish.get("video") or "")) if publish.get("video") else None
        publish_thumb = Path(str(publish.get("thumb_base.png") or "")) if publish.get("thumb_base.png") else None
        publish_prompt = Path(str(publish.get("thumb_prompt.txt") or "")) if publish.get("thumb_prompt.txt") else None
        meta_path = clip_dir / "metadata.json"
        youtube_copy = None
        if path_exists(meta_path):
            try:
                meta_json = read_json(meta_path)
                y = meta_json.get("youtube")
                if isinstance(y, dict) and (y.get("title") or y.get("description")):
                    youtube_copy = y
            except Exception:
                youtube_copy = None
        items.append({
            "clip_id": clip_id,
            "category": entry.get("category", ""),
            "title": entry.get("title", ""),
            "url": rel_url(clip_mp4),
            "video_url": rel_url(clip_mp4),
            "thumb_url": rel_url(publish_thumb) if publish_thumb and path_exists(publish_thumb) else (rel_url(thumb) if path_exists(thumb) else ""),
            "prompt_url": rel_url(publish_prompt) if publish_prompt and path_exists(publish_prompt) else (rel_url(prompt) if path_exists(prompt) else ""),
            "status": entry.get("status", ""),
            "output_path": str(clip_mp4),
            "publish_path": str(publish_video) if publish_video and path_exists(publish_video) else "",
            "publish_url": rel_url(publish_video) if publish_video and path_exists(publish_video) else "",
            "publish_dir": str((publish_video.parent) if publish_video and path_exists(publish_video) else (manifest_path.parent / "_publicar")),
            "metadata_path": str(meta_path),
            "youtube": youtube_copy,
        })
    items.sort(key=lambda x: (str(x.get("category")), str(x.get("clip_id"))))
    return items
class Handler(BaseHTTPRequestHandler):
    server_version = f"CortesTURBO/{__version__}"

    def end_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP_HEADER)
        super().end_headers()

    def _request_port(self) -> int:
        try:
            return int(self.server.server_address[1])
        except Exception:
            return int(PORT)

    def _host_valid(self) -> bool:
        return _is_allowed_host(self.headers.get("Host", ""), self._request_port())

    def _token_valid(self) -> bool:
        expected = _CONTROL_TOKEN
        supplied = self.headers.get("X-Cortes-Token", "")
        if not expected or not supplied:
            return False
        return hmac.compare_digest(expected.encode("utf-8"), supplied.encode("utf-8"))

    def _reject(self, status: int, message: str) -> None:
        if not _discard_request_body(self):
            self.close_connection = True
        _error(self, status, message)

    def log_message(self, fmt: str, *args) -> None:  # quieter
        msg = fmt % args
        if "/api/jobs/" in msg and "GET" in msg:
            return
        sys.stdout.write(f"[server] {self.address_string()} - {msg}\n")

    def _send_cors_preflight(self) -> None:
        self.send_response(204)
        origin = self.headers.get("Origin", "")
        request_port = self._request_port()
        if _is_allowed_origin(origin, request_port):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Cortes-Token")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_OPTIONS(self) -> None:  # noqa: N802
        if not self._host_valid():
            return _error(self, 403, "Host inválido.")
        self._send_cors_preflight()

    def _serve_file(self, path: Path, *, download: bool = False) -> None:
        if not path_exists(path) or not path_is_file(path):
            return _error(self, 404, "Arquivo n\u00e3o encontrado.")
        try:
            resolved = path.resolve()
            is_index = resolved == (FRONTEND_DIR / "index.html").resolve()
            total = path_size(resolved)
        except OSError:
            return _error(self, 404, "Arquivo n\u00e3o encontrado.")
        ctype, _ = mimetypes.guess_type(str(path))
        ctype = ctype or "application/octet-stream"
        rendered_index: bytes | None = None
        if is_index:
            try:
                rendered_index = _render_index_html(path_read_bytes(resolved))
            except OSError:
                return _error(self, 404, "Arquivo n\u00e3o encontrado.")
            total = len(rendered_index)
            ctype = "text/html; charset=utf-8"

        range_header = (self.headers.get("Range") or "").strip()
        partial = False
        start, end = 0, max(0, total - 1)
        if range_header:
            parsed = _parse_byte_range(range_header, total)
            if parsed is None:
                self.send_response(416)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes */{total}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            start, end = parsed
            partial = True
        length = (end - start + 1) if partial else total

        source = None
        if rendered_index is None:
            try:
                source = path_open_read_binary(resolved)
                source.seek(start)
            except OSError:
                return _error(self, 404, "Arquivo n\u00e3o encontrado.")
        try:
            self.send_response(206 if partial else 200)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if partial:
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            if is_index:
                self.send_header("Cache-Control", "no-store")
            if download:
                self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
            self.end_headers()
            if rendered_index is not None:
                view = memoryview(rendered_index)[start:end + 1] if partial else memoryview(rendered_index)
                for offset in range(0, len(view), _STREAM_CHUNK):
                    self.wfile.write(view[offset:offset + _STREAM_CHUNK])
                return
            remaining = length
            while remaining > 0:
                chunk = source.read(min(_STREAM_CHUNK, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)
        except (ConnectionError, TimeoutError, OSError):
            self.close_connection = True
        finally:
            if source is not None:
                source.close()

    def do_GET(self) -> None:  # noqa: N802
        if not self._host_valid():
            return _error(self, 403, "Host inválido.")
        parsed = urlparse(self.path)
        path = unquote(parsed.path or "/")
        qs = parse_qs(parsed.query or "")

        if path == "/health":
            details = qs.get("details", ["0"])[0] in {"1", "true", "yes"}
            return _json_response(self, 200, _health_payload(details=details))

        if path == "/api/check":
            statuses = check_all()
            optional = check_optional()
            missing = [s.name for s in missing_required(statuses)]
            by = {s.name: s.ok for s in statuses}
            return _json_response(self, 200, {
                "ok": True,
                "version": __version__,
                "ffmpeg": bool(by.get("ffmpeg")),
                "ffprobe": bool(by.get("ffprobe")),
                "ytdlp": bool(by.get("yt-dlp")),
                "missing": missing,
                "required": [{"name": s.name, "ok": s.ok, "path": s.path or "", "version": s.version, "error": s.error} for s in statuses],
                "optional": [{"name": s.name, "ok": s.ok, "version": s.version, "error": s.error} for s in optional],
                "gemini_api_key": bool(os.environ.get("GEMINI_API_KEY", "").strip()),
            })

        if path == "/api/jobs/active":
            job = _active_job()
            return _json_response(self, 200, {"busy": job is not None, "job": job})

        if path == "/api/bgm":
            return _json_response(self, 200, {"tracks": _list_bgm_tracks()})

        m = re.fullmatch(r"/api/jobs/([a-f0-9]{6,32})", path)
        if m:
            job_id = m.group(1)
            with _job_lock:
                job = _jobs.get(job_id)
                if not job:
                    return _error(self, 404, "Job não encontrado.")
                payload = _job_public(dict(job))

            # Enrich progress from manifest.json while job is running/completed.
            manifest = str(payload.get("manifest") or "")
            mp = Path(manifest) if manifest else None
            if (not mp or not mp.exists()) and payload.get("status") == "running":
                # fallback restrito ao layout do próprio job (nunca pegar manifest de outro vídeo)
                try:
                    layout = str(payload.get("layout") or "").strip()
                    if layout:
                        cand = Path(layout) / "manifest.json"
                        if cand.exists():
                            mp = cand
                            payload["manifest"] = str(mp)
                            with _job_lock:
                                if job_id in _jobs:
                                    _jobs[job_id]["manifest"] = str(mp)
                except Exception:
                    mp = None
            if mp and mp.exists():
                try:
                    data = read_json(mp)
                    clips = data.get("clips", {}) or {}
                    if isinstance(clips, dict) and clips:
                        total = len(clips)
                        done = sum(1 for c in clips.values() if isinstance(c, dict) and c.get("status") == "done")
                        failed = sum(1 for c in clips.values() if isinstance(c, dict) and c.get("status") == "failed")
                        skipped = sum(1 for c in clips.values() if isinstance(c, dict) and c.get("status") == "skipped")
                        running = sum(1 for c in clips.values() if isinstance(c, dict) and c.get("status") == "running")
                        # Use manifest counts as fallback/sanity when in-memory is missing.
                        if not payload.get("total"):
                            payload["total"] = total
                        if payload.get("processed", 0) == 0 and done:
                            payload["processed"] = done
                        if payload.get("failed", 0) == 0 and failed:
                            payload["failed"] = failed
                        if payload.get("skipped", 0) == 0 and skipped:
                            payload["skipped"] = skipped
                        payload["running_clips"] = running
                        # If job is running but has no ETA yet, keep phase sensible.
                        if payload.get("status") == "running" and not payload.get("phase"):
                            payload["phase"] = "rendering" if (done + failed + skipped) > 0 else "starting"
                except Exception:
                    pass
            # Fresh elapsed time for running jobs (frontend also ticks locally).
            if payload.get("status") == "running" and payload.get("started_at"):
                try:
                    from datetime import datetime, timezone as _tz
                    s = str(payload["started_at"]).replace("Z", "+00:00")
                    dt = datetime.fromisoformat(s)
                    payload["elapsed_sec"] = max(0.0, (datetime.now(_tz.utc) - dt.astimezone(_tz.utc)).total_seconds())
                except Exception:
                    pass
            return _json_response(self, 200, payload)

        m = re.fullmatch(r"/api/jobs/([a-f0-9]{6,32})/files", path)
        if m:
            job_id = m.group(1)
            with _job_lock:
                job = _jobs.get(job_id)
                if not job:
                    return _error(self, 404, "Job não encontrado.")
                manifest = str(job.get("manifest") or "")
            if not manifest:
                return _json_response(self, 200, [])
            mp = Path(manifest)
            if not mp.exists():
                return _json_response(self, 200, [])
            try:
                files = _files_for_manifest(mp)
            except Exception:
                files = []
            # Frontend expects a plain array; keep compatibility by returning array.
            return _json_response(self, 200, files)

        if path == "/":
            index = FRONTEND_DIR / "index.html"
            if index.exists():
                return self._serve_file(index)
            return _json_response(self, 200, {"ok": True, "service": "CortesTURBO local", "version": __version__})

        if path.startswith("/output/"):
            try:
                rel = path[len("/output/"):]
                fs_path = _resolve_inside(OUTPUT_DIR, rel)
            except PermissionError:
                return _error(self, 403, "Acesso negado.")
            download = qs.get("download", ["0"])[0] in {"1", "true", "yes"}
            return self._serve_file(fs_path, download=download)

        if path.startswith("/frontend/"):
            try:
                rel = path[len("/frontend/"):]
                fs_path = _resolve_inside(FRONTEND_DIR, rel)
            except PermissionError:
                return _error(self, 403, "Acesso negado.")
            return self._serve_file(fs_path)

        # Serve static assets from frontend/ (e.g. /style.css, /app.js)
        if path != "/":
            name = path.lstrip("/")
            if name and "/" not in name and not name.startswith("api"):
                candidate = (FRONTEND_DIR / name).resolve()
                try:
                    candidate.relative_to(FRONTEND_DIR.resolve())
                except Exception:
                    candidate = None
                if candidate and candidate.exists() and candidate.is_file():
                    return self._serve_file(candidate)

        return _error(self, 404, "Rota não encontrada.")

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path or "/")
        if not self._host_valid():
            return self._reject(403, "Host inválido.")
        if not _is_allowed_origin(self.headers.get("Origin", ""), self._request_port()):
            return self._reject(403, "Origin inválido.")
        fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if fetch_site and fetch_site != "same-origin":
            return self._reject(403, "Requisição cross-site bloqueada.")
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            return self._reject(415, "Content-Type deve ser application/json.")
        if not self._token_valid():
            return self._reject(403, "Token de controle inválido.")
        try:
            data = _read_json_body(self)
        except _PayloadTooLarge as e:
            return _error(self, 413, str(e))
        except ValueError as e:
            return _error(self, 400, str(e))

        if path == "/api/shutdown":
            if _is_busy():
                return _error(self, 409, "Há um job em execução. Aguarde ou cancele antes de encerrar.")
            _json_response(self, 200, {"ok": True, "message": "Encerrando servidor."})
            threading.Thread(target=self.server.shutdown, name="cortes-shutdown", daemon=True).start()
            return

        if path == "/api/parse":
            try:
                result = _run_job_payload(data, dry_run=True)
            except ValueError as e:
                return _error(self, 400, str(e))
            except JobError as e:
                return _error(self, 400, str(e))
            except Exception as e:  # noqa: BLE001
                return _error(self, 500, f"Falha no parse: {e}")
            return _json_response(self, 200, {
                "clips": _clips_payload(result),
                "errors": result.get("errors", []),
                "warnings": result.get("warnings", []),
                "layout": result.get("layout", ""),
                "parsed": result.get("parsed", ""),
            })

        if path == "/api/run":
            try:
                # validate before starting thread
                _validate_common_payload(data, require_gemini=True)
                job_id = _start_job(_run_job_payload, data, False)
            except RuntimeError as e:
                if str(e) == "RUNNING":
                    return _error(self, 409, "Já há um job em execução")
                return _error(self, 500, "Falha ao iniciar job.")
            except ValueError as e:
                return _error(self, 400, str(e))
            except JobError as e:
                return _error(self, 400, str(e))
            return _json_response(self, 202, {"job_id": job_id, "status": "running"})

        if path == "/api/resume":
            try:
                manifest = _safe_manifest_path(str(data.get("manifest") or ""))
            except ValueError as e:
                return _error(self, 400, str(e))
            try:
                manifest_data = read_json(manifest)
            except Exception:
                return _error(self, 400, "manifest.json inválido.")
            video = manifest_data.get("video", {}) or {}
            cfg_dict = manifest_data.get("config", {}) or {}
            cfg = RenderConfig()
            for k, v in cfg_dict.items():
                if hasattr(cfg, k):
                    setattr(cfg, k, v)
            try:
                cfg = _apply_config_payload(data, cfg)
            except ValueError as e:
                return _error(self, 400, str(e))
            # simple overrides
            only_ids = {s.strip() for s in str(data.get("only") or "").split(",") if s.strip()} or None
            job = VideoJob(
                url=str(manifest_data.get("url") or video.get("webpage_url") or ""),
                gemini_path=str(manifest_data.get("gemini_path") or ""),
                source_file=str(manifest_data.get("source_file") or video.get("source_path") or ""),
                only="all",
            )
            gemini_raw = manifest.parent / "input" / "gemini_raw.txt"
            if (not job.gemini_path or not Path(job.gemini_path).exists()) and gemini_raw.exists():
                job.gemini_path = str(gemini_raw)
            if not job.url and not job.source_file and not job.gemini_path:
                return _error(self, 400, "Manifest sem dados suficientes para retomar.")
            def do_resume(progress_cb=None):
                return run_job(job, output_base=manifest.parent.parent, config=cfg, dry_run=False, force=bool(data.get("force")), verbose=False, only_ids=only_ids, retry_failed=bool(data.get("retry_failed")), layout_root=manifest.parent, progress_cb=progress_cb)
            try:
                job_id = _start_job(do_resume)
            except RuntimeError as e:
                if str(e) == "RUNNING":
                    return _error(self, 409, "Já há um job em execução")
                return _error(self, 500, "Falha ao iniciar job.")
            return _json_response(self, 202, {"job_id": job_id, "status": "running"})

        if path == "/api/thumbs":
            if _is_busy():
                return _error(self, 409, "Ja ha um job em execucao. Aguarde ou cancele antes de gerar thumbnails.")
            try:
                manifest = _safe_manifest_path(str(data.get("manifest") or ""))
            except ValueError as e:
                return _error(self, 400, str(e))
            cmd = [sys.executable, "-m", "cortes", "thumbs", "--manifest", str(manifest)]
            only = str(data.get("only") or "").strip()
            if only:
                cmd += ["--only", only]
            if bool(data.get("force")):
                cmd += ["--force"]
            def run_thumbs(progress_cb=None):
                if progress_cb:
                    progress_cb({"phase": "thumbs", "manifest": str(manifest), "current_clip": "gerando thumbnails"})
                from cortes.utils.subprocessx import run_cmd
                proc = run_cmd(cmd, cwd=ROOT, timeout=300)
                out = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
                ok = proc.returncode == 0
                return {"ok": ok, "manifest": str(manifest), "phase": "done" if ok else "failed", "error": "" if ok else out[-2000:], "result": {"ok": ok, "output": out[-8000:], "error": "" if ok else out[-2000:]}}
            try:
                job_id = _start_postop_job("thumbs", str(manifest), run_thumbs)
            except RuntimeError as e:
                if str(e) == "RUNNING":
                    return _error(self, 409, "Ja ha um job em execucao. Aguarde ou cancele antes de gerar thumbnails.")
                return _error(self, 500, "Falha ao iniciar job de thumbnails.")
            job = _wait_job(job_id, timeout_sec=300)
            result = job.get("result") if isinstance(job.get("result"), dict) else None
            if job.get("status") == "done" and isinstance(result, dict):
                return _json_response(self, 200, result)
            if job.get("status") == "cancelled":
                return _error(self, 409, "Operacao cancelada.")
            if job.get("status") == "running":
                return _json_response(self, 202, {"job_id": job_id, "status": "running", "kind": "thumbs", "manifest": str(manifest)})
            if isinstance(result, dict):
                return _json_response(self, 200 if result.get("ok") else 500, result)
            return _error(self, 500, str(job.get("error") or "Falha ao gerar thumbnails."))

        if path == "/api/ai-enrich":
            if _is_busy():
                return _error(self, 409, "Ja ha um job em execucao. Aguarde ou cancele antes de enriquecer com Gemini.")
            try:
                manifest = _safe_manifest_path(str((data or {}).get("manifest") or ""))
            except ValueError as e:
                return _error(self, 400, str(e))
            cmd = [sys.executable, "-m", "cortes", "enrich", "--manifest", str(manifest)]
            only = str((data or {}).get("only") or "").strip()
            if only:
                cmd += ["--only", only]
            if bool((data or {}).get("no_copy")):
                cmd += ["--no-copy"]
            if bool((data or {}).get("reuse_copy")):
                cmd += ["--reuse-copy"]
            for key, flag in (("text_model", "--text-model"), ("text_fallbacks", "--text-fallbacks")):
                val = str((data or {}).get(key) or "").strip()
                if val:
                    cmd += [flag, val]
            def run_enrich(progress_cb=None):
                if progress_cb:
                    progress_cb({"phase": "ai-enrich", "manifest": str(manifest), "current_clip": "enriquecendo com Gemini"})
                from cortes.utils.subprocessx import run_cmd
                proc = run_cmd(cmd, cwd=ROOT, timeout=300)
                out = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
                ok = proc.returncode == 0
                return {"ok": ok, "manifest": str(manifest), "phase": "done" if ok else "failed", "error": "" if ok else out[-3000:], "result": {"ok": ok, "output": out[-12000:], "error": "" if ok else out[-3000:]}}
            try:
                job_id = _start_postop_job("ai-enrich", str(manifest), run_enrich)
            except RuntimeError as e:
                if str(e) == "RUNNING":
                    return _error(self, 409, "Ja ha um job em execucao. Aguarde ou cancele antes de enriquecer com Gemini.")
                return _error(self, 500, "Falha ao iniciar job de enriquecimento.")
            job = _wait_job(job_id, timeout_sec=300)
            result = job.get("result") if isinstance(job.get("result"), dict) else None
            if job.get("status") == "done" and isinstance(result, dict):
                return _json_response(self, 200, result)
            if job.get("status") == "cancelled":
                return _error(self, 409, "Operacao cancelada.")
            if job.get("status") == "running":
                return _json_response(self, 202, {"job_id": job_id, "status": "running", "kind": "ai-enrich", "manifest": str(manifest)})
            if isinstance(result, dict):
                return _json_response(self, 200 if result.get("ok") else 500, result)
            return _error(self, 500, str(job.get("error") or "Falha ao enriquecer com Gemini."))

        if path == "/api/youtube-copy":
            if _is_busy():
                return _error(self, 409, "Ja ha um job em execucao. Aguarde antes de gerar copy.")
            manifest_raw = str((data or {}).get("manifest") or "").strip()
            clip_id = str((data or {}).get("clip_id") or "").strip()
            use_gemini = bool((data or {}).get("use_gemini"))
            force = bool((data or {}).get("force"))
            if not manifest_raw or not clip_id:
                return _error(self, 400, "manifest e clip_id sao obrigatorios.")
            try:
                manifest_path = _safe_manifest_path(manifest_raw)
            except Exception as e:
                return _error(self, 400, str(e))
            def run_youtube_copy(progress_cb=None):
                if progress_cb:
                    progress_cb({"phase": "youtube-copy", "manifest": str(manifest_path), "current_clip": clip_id})
                try:
                    manifest_data = read_json(manifest_path)
                except Exception:
                    return {"ok": False, "error": "manifest.json invalido.", "result": {"error": "manifest.json invalido."}}
                clips = manifest_data.get("clips", {}) or {}
                entry = clips.get(clip_id)
                if not isinstance(entry, dict):
                    return {"ok": False, "error": "Clip nao encontrado no manifest.", "result": {"error": "Clip nao encontrado no manifest."}}
                outp = str(entry.get("output_path") or "")
                if not outp:
                    return {"ok": False, "error": "Clip sem output_path no manifest.", "result": {"error": "Clip sem output_path no manifest."}}
                clip_dir = Path(outp).resolve().parent
                try:
                    clip_dir.relative_to(OUTPUT_DIR.resolve())
                except Exception:
                    return {"ok": False, "error": "Caminho do clipe fora de output/.", "result": {"error": "Caminho do clipe fora de output/."}}
                meta_path = clip_dir / "metadata.json"
                meta_obj: dict = {}
                if meta_path.exists():
                    try:
                        meta_obj = read_json(meta_path)
                    except Exception:
                        meta_obj = {}
                video = manifest_data.get("video") if isinstance(manifest_data.get("video"), dict) else {}
                meta_obj.setdefault("clip_id", clip_id)
                meta_obj.setdefault("title", entry.get("title", ""))
                meta_obj.setdefault("category", entry.get("category", ""))
                meta_obj.setdefault("hook", entry.get("hook", ""))
                meta_obj.setdefault("context", entry.get("context", ""))
                meta_obj.setdefault("video_url", manifest_data.get("url", ""))
                meta_obj.setdefault("source_title", video.get("title", ""))
                meta_obj.setdefault("channel", video.get("channel", ""))
                meta_obj.setdefault("video_id", video.get("video_id", ""))
                try:
                    from cortes.outputs.copy_pack import build_youtube_copy, load_youtube_copy, save_youtube_copy_to_metadata_file, improve_with_gemini, youtube_manifest_summary
                    existing = load_youtube_copy(meta_obj)
                    if existing and not force and not use_gemini:
                        return {"ok": True, "manifest": str(manifest_path), "phase": "done", "result": {"ok": True, "clip_id": clip_id, "youtube": existing, "metadata_path": str(meta_path), "cached": True}}
                    youtube_copy = build_youtube_copy(meta_obj)
                    if use_gemini:
                        base = existing if (existing and not force) else youtube_copy
                        if progress_cb:
                            progress_cb({"phase": "youtube-copy", "manifest": str(manifest_path), "current_clip": f"{clip_id} (Gemini)"})
                        youtube_copy = improve_with_gemini(base, meta_obj)
                    from cortes.utils.subprocessx import is_cancelled
                    if is_cancelled():
                        return {"ok": False, "cancelled": True, "error": "Cancelado pelo usuario.", "manifest": str(manifest_path)}
                    meta_saved = save_youtube_copy_to_metadata_file(meta_path, youtube_copy)
                    meta_saved["youtube_status"] = "done"
                    meta_saved["youtube_error"] = ""
                    meta_saved["youtube_updated_at"] = youtube_copy.get("generated_at") or now_iso()
                    _atomic_write_json_file(meta_path, meta_saved)
                    entry["youtube"] = youtube_manifest_summary(youtube_copy)
                    entry["youtube_status"] = "done"
                    entry["youtube_error"] = ""
                    clips[clip_id] = entry
                    manifest_data["clips"] = clips
                    manifest_data["updated_at"] = now_iso()
                    _atomic_write_json_file(manifest_path, manifest_data)
                    return {"ok": True, "manifest": str(manifest_path), "phase": "done", "result": {"ok": True, "clip_id": clip_id, "youtube": youtube_copy, "metadata_path": str(meta_path), "cached": False}}
                except Exception as e:
                    return {"ok": False, "error": str(e), "phase": "failed", "result": {"error": str(e)}}
            try:
                job_id = _start_postop_job("youtube-copy", str(manifest_path), run_youtube_copy)
            except RuntimeError as e:
                if str(e) == "RUNNING":
                    return _error(self, 409, "Ja ha um job em execucao. Aguarde antes de gerar copy.")
                return _error(self, 500, "Falha ao iniciar job de copy.")
            job = _wait_job(job_id, timeout_sec=300)
            result = job.get("result") if isinstance(job.get("result"), dict) else None
            if job.get("status") == "done" and isinstance(result, dict):
                return _json_response(self, 200, result)
            if job.get("status") == "cancelled":
                return _error(self, 409, "Operacao cancelada.")
            if job.get("status") == "running":
                return _json_response(self, 202, {"job_id": job_id, "status": "running", "kind": "youtube-copy", "manifest": str(manifest_path)})
            if isinstance(result, dict) and result.get("error") and not result.get("ok"):
                err = str(result.get("error"))
                if "nao encontrado" in err.lower():
                    return _error(self, 404, err)
                return _error(self, 500, err)
            err = str(job.get("error") or "Falha ao gerar copy.")
            return _error(self, 500, err)

        if path == "/api/cancel":
            from cortes.utils.subprocessx import terminate_current_process, request_cancel
            request_cancel()
            killed = terminate_current_process()
            with _job_lock:
                running = [j for j in _jobs.values() if j.get("status") == "running"]
                for j in running:
                    j["status"] = "cancelled"
                    j["error"] = "Cancelado pelo usuario."
                    j["phase"] = "cancelled"
                    j["eta_sec"] = 0.0
            _persist_jobs_state()
            if not running:
                return _json_response(self, 200, {"ok": True, "message": "Nenhum job em execucao.", "killed_process": killed})
            return _json_response(self, 200, {"ok": True, "message": "Job cancelado. Voce ja pode iniciar outro.", "killed_process": killed})

        if path == "/api/open-path":
            raw = str((data or {}).get("path") or "").strip()
            if not raw:
                return _error(self, 400, "path é obrigatório.")
            try:
                pth = Path(raw)
                if not pth.is_absolute():
                    pth = (DATA_DIR / pth).resolve()
                else:
                    pth = pth.resolve()
                pth.relative_to(DATA_DIR.resolve())
            except Exception:
                return _error(self, 400, "Caminho inválido.")
            if not path_exists(pth):
                return _error(self, 404, "Caminho não encontrado.")
            try:
                if os.name == "nt":
                    if path_is_file(pth):
                        subprocess.Popen(["explorer", "/select,", str(pth)])
                    else:
                        subprocess.Popen(["explorer", str(pth)])
                else:
                    opener = "open" if sys.platform == "darwin" else "xdg-open"
                    subprocess.Popen([opener, str(pth)])
            except Exception as e:
                return _error(self, 500, f"Falha ao abrir caminho: {e}")
            return _json_response(self, 200, {"ok": True, "path": str(pth)})

        if path == "/api/delete-clip":
            manifest_raw = str((data or {}).get("manifest") or "").strip()
            clip_id = str((data or {}).get("clip_id") or "").strip()
            if not manifest_raw or not clip_id:
                return _error(self, 400, "manifest e clip_id são obrigatórios.")
            try:
                manifest_path = _safe_manifest_path(manifest_raw)
            except Exception as e:
                return _error(self, 400, str(e))
            try:
                manifest_data = read_json(manifest_path)
            except Exception:
                return _error(self, 400, "manifest.json inválido.")
            clips = manifest_data.get("clips", {}) or {}
            entry = clips.get(clip_id)
            if not isinstance(entry, dict):
                return _error(self, 404, "Clip não encontrado no manifest.")

            deleted = []
            errors = []

            # Delete clip output directory (contains mp4/thumb/prompt/metadata/temp)
            out = str(entry.get("output_path") or "")
            if out:
                outp = Path(out)
                clip_dir = outp.parent
                try:
                    if _safe_delete_path(clip_dir):
                        deleted.append(str(clip_dir))
                except Exception as e:
                    errors.append(f"Falha ao apagar pasta do clip: {e}")

            # Delete publish copies
            publish = entry.get("publish") if isinstance(entry.get("publish"), dict) else {}
            for key in ["video", "thumb_base.png", "thumb_prompt.txt", "metadata"]:
                pval = str(publish.get(key) or "").strip()
                if not pval:
                    continue
                pp = Path(pval)
                try:
                    if path_exists(pp) and _safe_delete_path(pp):
                        deleted.append(str(pp))
                except Exception as e:
                    errors.append(f"Falha ao apagar publish ({key}): {e}")

            # Also remove common publish sidecars if present
            pub_video = str(publish.get("video") or "")
            if pub_video:
                pv = Path(pub_video)
                for extra in [pv.with_suffix(".thumb.png"), pv.with_suffix(".thumb_prompt.txt"), pv.with_suffix(".metadata.json")]:
                    try:
                        if path_exists(extra) and _safe_delete_path(extra):
                            deleted.append(str(extra))
                    except Exception:
                        pass

            # Update manifest entry (keep history)
            entry["status"] = "deleted"
            entry["deleted_at"] = now_iso()
            entry["output_path"] = ""
            entry["publish"] = {}
            entry["thumbnail"] = entry.get("thumbnail") or {}
            clips[clip_id] = entry
            manifest_data["clips"] = clips
            manifest_data["updated_at"] = now_iso()
            try:
                write_json_atomic(manifest_path, manifest_data)
            except Exception as e:
                return _error(self, 500, f"Falha ao atualizar manifest: {e}")

            return _json_response(self, 200, {"ok": True, "clip_id": clip_id, "deleted": deleted, "errors": errors})

        return _error(self, 404, "Rota não encontrada.")

def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="server.py", description="Servidor local do CortesTURBO.")
    parser.add_argument("--host", default=os.environ.get("CORTES_HOST", HOST))
    parser.add_argument("--port", type=int, default=int(os.environ.get("CORTES_PORT", str(PORT)) or PORT))
    parser.add_argument("--data-dir", default="", help="Pasta de dados (default: Documentos\\CortesTURBO)")
    parser.add_argument("--quiet", action="store_true", help="Não imprime status inicial")
    return parser


def main(argv: list[str] | None = None) -> int:
    global HOST, PORT
    args = _build_arg_parser().parse_args(argv)
    if args.data_dir:
        _refresh_paths(data_dir=args.data_dir)
    ensure_managed_path()
    _init_control_token()
    HOST = str(args.host or HOST)
    PORT = int(args.port or PORT)
    _paths.ensure_data_dirs()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    _load_jobs_state()
    _cleanup_orphan_temp_files()
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as e:
        print(f"Não foi possível abrir {HOST}:{PORT}: {e}", file=sys.stderr)
        return 1
    if not args.quiet:
        statuses = check_all()
        missing = [s.name for s in missing_required(statuses)]
        print(f"CortesTURBO v{__version__} local em http://{HOST}:{PORT}")
        print(f"Dados: {DATA_DIR}")
        for s in statuses:
            mark = "OK" if s.ok else "FALTA"
            print(f"- {s.name}: {mark}")
        if missing:
            print(f"Aviso: dependências faltando: {', '.join(missing)}")
        print("Pressione Ctrl+C para parar.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        if not args.quiet:
            print("\nEncerrando servidor...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

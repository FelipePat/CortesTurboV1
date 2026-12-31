from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from ..config import LONG_MAX_WARN_SEC, LONG_MIN_WARN_SEC, SHORT_MAX_WARN_SEC, SHORT_MIN_WARN_SEC, RenderConfig
from ..download.ytdlp import download_source, get_video_info
from ..media.ffmpeg import (
    build_cut_command,
    build_subtitle_burn_command,
    escape_drawtext_textfile_text,
    normalize_short_title,
    run_ffmpeg,
    validate_short_bottom_color,
)
from ..media.probe import probe_media
from ..media.thumbnails import prepare_thumbnail
from ..media.bgm import pick_track
from ..media.speaker_crop import plan_smart_crop
from ..media.subtitles import effective_subs_margin_v, generate_subtitles_for_clip
from ..models import Clip, VideoJob
from ..outputs.layout import VideoLayout, make_video_root
from ..paths import get_paths, resolve_broll_dir
from ..outputs.metadata import clip_metadata_dict, now_iso, write_clip_metadata, write_summary_csv
from ..parsing.gemini_parser import parse_gemini_text
from ..parsing.timeparse import format_ts
from ..utils.deps import check_all, missing_required
from ..utils.engines import ffmpeg_exe, ffprobe_exe
from ..utils.fs import ensure_dir, file_size, has_disk_space, path_copy2, path_exists, path_is_dir, path_replace, path_rmtree, path_unlink, read_text, slugify, write_json_atomic, write_text_atomic
from ..utils.log import get_logger, setup_logging
from ..utils.subprocessx import is_cancelled, run_cmd
from .checkpoint import init_manifest, load_manifest


class JobError(RuntimeError):
    pass


def _load_gemini_text(job: VideoJob) -> str:
    if job.gemini_text and job.gemini_text.strip():
        return job.gemini_text
    if job.gemini_path:
        return read_text(Path(job.gemini_path))
    raise JobError("ForneÃ§a --gemini <arquivo.txt> com a resposta do Gemini.")


def _select_clips(clips: list[Clip], only: str) -> list[Clip]:
    if only == "all":
        return clips
    return [c for c in clips if c.category == only]


def _publish_dir(layout: VideoLayout, category: str) -> Path:
    # Flat folder for upload/publishing (easy to find files)
    cat = "long" if category == "long" else "short"
    p = layout.root / "_publicar" / cat
    ensure_dir(p)
    return p


def _export_publish_files(*, layout: VideoLayout, clip: Clip, clip_index: int, out_file: Path, clip_dir: Path) -> dict[str, str]:
    import shutil
    pub_dir = _publish_dir(layout, clip.category)
    kind = "LONG" if clip.category == "long" else "SHORT"
    base = f"{clip_index:03d}_{kind}_{slugify(clip.title, max_len=50)}"
    published: dict[str, str] = {}

    pub_mp4 = pub_dir / f"{base}.mp4"
    path_copy2(out_file, pub_mp4)
    published["video"] = str(pub_mp4)

    # copy thumbnail assets if present
    for name, ext in [("thumb_base.png", ".thumb.png"), ("thumb_prompt.txt", ".thumb_prompt.txt")]:
        src = clip_dir / name
        if path_exists(src):
            dst = pub_dir / f"{base}{ext}"
            path_copy2(src, dst)
            published[name] = str(dst)

    # also copy metadata for convenience
    meta_src = clip_dir / "metadata.json"
    if path_exists(meta_src):
        dst = pub_dir / f"{base}.metadata.json"
        path_copy2(meta_src, dst)
        published["metadata"] = str(dst)
    return published


def _validate_clip_bounds(clip: Clip, duration_sec: float, warnings: list[str]) -> Clip:
    if duration_sec > 0 and clip.start_sec >= duration_sec:
        clip.status = "skipped"
        clip.error = f"inÃ­cio ({format_ts(clip.start_sec)}) estÃ¡ fora da duraÃ§Ã£o do vÃ­deo ({format_ts(duration_sec)})"
        return clip
    if duration_sec > 0 and clip.end_sec > duration_sec:
        old = clip.end_sec
        clip.end_sec = duration_sec
        warnings.append(f"{clip.id}: fim {format_ts(old)} excede duraÃ§Ã£o do vÃ­deo; ajustado para {format_ts(clip.end_sec)}")
    if clip.end_sec <= clip.start_sec:
        clip.status = "skipped"
        clip.error = "intervalo invÃ¡lido apÃ³s ajuste de duraÃ§Ã£o"
        return clip

    dur = clip.duration_sec
    if clip.category == "long":
        if dur < LONG_MIN_WARN_SEC:
            warnings.append(f"{clip.id}: corte longo muito curto ({dur:.1f}s)")
        if dur > LONG_MAX_WARN_SEC:
            warnings.append(f"{clip.id}: corte longo muito longo ({dur:.1f}s)")
    elif clip.category == "short":
        if dur < SHORT_MIN_WARN_SEC:
            warnings.append(f"{clip.id}: short muito curto ({dur:.1f}s)")
        if dur > SHORT_MAX_WARN_SEC:
            warnings.append(f"{clip.id}: short muito longo ({dur:.1f}s)")
    return clip


def _is_under_dir(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except Exception:
        return False


def _source_cleanup_reason(*, job: VideoJob, config: RenderConfig, source_path: Path | None, layout: VideoLayout, cancelled: bool, failed: int, dry_run: bool) -> str | None:
    """Retorna motivo para N?O apagar a fonte; None significa que pode apagar."""
    if not config.delete_source_after_done:
        return "disabled"
    if dry_run:
        return "dry_run"
    if cancelled:
        return "cancelled"
    if failed > 0:
        return "has_failures"
    if job.source_file:
        return "user_source_file"
    if source_path is None:
        return "no_source"
    if not _is_under_dir(source_path, layout.source_dir):
        return "outside_job_source_dir"
    if not path_exists(source_path):
        return "already_missing"
    return None


def _delete_downloaded_source(source_path: Path, layout: VideoLayout, logger) -> dict[str, Any]:
    """Apaga apenas arquivos dentro de layout.source_dir. Retorna status."""
    result: dict[str, Any] = {"deleted": False, "path": str(source_path), "files": [], "error": ""}
    source_dir = layout.source_dir.resolve()
    if not _is_under_dir(source_path, source_dir):
        result["error"] = "source fora de source_dir (prote??o de seguran?a)"
        return result
    targets: list[Path] = []
    if path_exists(source_dir) and path_is_dir(source_dir):
        for item in sorted(source_dir.iterdir()):
            # Apenas arquivos diretamente dentro de source_dir (nunca sobe para pais).
            try:
                resolved = item.resolve()
            except Exception:
                resolved = item
            if _is_under_dir(resolved, source_dir) and item.is_file():
                targets.append(item)
    # Fallback: tenta apagar o pr?prio source_path se ele estiver no source_dir.
    if not targets and path_exists(source_path) and _is_under_dir(source_path, source_dir):
        targets = [source_path]
    for item in targets:
        try:
            path_unlink(item, missing_ok=True)
            result["files"].append(str(item))
        except Exception as e:
            result["error"] = f"falha ao apagar {item}: {e}"
            logger.warning("Falha ao apagar fonte baixada %s: %s", item, e)
            return result
    # Remove source_dir se ficou vazio (n?o falha o job se n?o conseguir).
    try:
        if path_exists(source_dir) and path_is_dir(source_dir) and not any(source_dir.iterdir()):
            source_dir.rmdir()
    except Exception:
        pass
    result["deleted"] = True
    return result


def _ensure_source(job: VideoJob, layout: VideoLayout, logger) -> tuple[Path, dict[str, Any]]:
    if job.source_file:
        src = Path(job.source_file).expanduser().resolve()
        if not path_exists(src):
            raise JobError(f"Arquivo de fonte local nÃ£o encontrado: {src}")
        logger.info("Usando fonte local: %s", src)
        return src, {}

    # Reuse existing source if present
    existing = sorted([p for p in layout.source_dir.glob("*") if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}])
    if existing:
        src = existing[0]
        info = {}
        info_json = sorted(layout.source_dir.glob("*.info.json"))
        if info_json:
            try:
                import json

                info = json.loads(info_json[0].read_text(encoding="utf-8"))
            except Exception:
                info = {}
        logger.info("Fonte jÃ¡ existente, reutilizando: %s", src)
        return src, info

    logger.info("Baixando fonte via yt-dlp: %s", job.url)
    dl = download_source(job.url, layout.source_dir)
    if dl.warnings:
        for w in dl.warnings:
            logger.warning("%s", w)
    if not dl.ok or not dl.source_path:
        err = (dl.error or "yt-dlp falhou").strip()
        logger.error("Download falhou: %s", err)
        if err.lower().startswith("falha no download"):
            raise JobError(err)
        raise JobError(f"Falha no download: {err}")
    logger.info("Fonte baixada: %s", dl.source_path)
    return dl.source_path, dl.info or {}


def _video_meta_from_info(info: dict[str, Any], url: str) -> dict[str, Any]:
    video_id = str(info.get("id") or "video")
    title = str(info.get("title") or video_id)
    channel = str(info.get("channel") or info.get("uploader") or "")
    duration = float(info.get("duration") or 0.0)
    webpage_url = str(info.get("webpage_url") or url)
    return {
        "video_id": video_id,
        "title": title,
        "channel": channel,
        "duration_sec": duration,
        "webpage_url": webpage_url,
    }


def _video_id_from_url(url: str) -> str:
    match = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{6,})", url or "")
    return match.group(1) if match else "video"


def _resolve_video_meta(job: VideoJob, logger, *, timeout: int = 180, optional: bool = False) -> tuple[dict[str, Any], str | None]:
    if not job.url:
        return {"video_id": "video_local", "title": "video_local", "channel": "", "duration_sec": 0.0, "webpage_url": ""}, None
    logger.info("Consultando metadados do vÃ­deo...")
    info, res = get_video_info(job.url, timeout=timeout)
    if not res.ok or not info:
        msg = (res.output or "").strip()
        if optional:
            warning = f"Metadados do YouTube indisponÃ­veis (seguindo sem bloquear): {msg[:300]}"
            logger.warning("%s", warning)
        else:
            warning = None
            logger.warning("NÃ£o foi possÃ­vel obter metadados via yt-dlp (%s). Seguindo com dados mÃ­nimos.", msg[:300])
        vid = _video_id_from_url(job.url)
        return {"video_id": vid, "title": vid, "channel": "", "duration_sec": 0.0, "webpage_url": job.url}, warning
    return _video_meta_from_info(info, job.url), None

def run_job(
    job: VideoJob,
    output_base: Path,
    config: RenderConfig,
    *,
    dry_run: bool = False,
    force: bool = False,
    verbose: bool = False,
    only_ids: set[str] | None = None,
    retry_failed: bool = False,
    layout_root: Path | None = None,
    progress_cb=None,
) -> dict[str, Any]:
    if not job.url and not job.source_file:
        raise JobError("Informe --url ou --source-file.")

    job_started_at = time.time()
    job_started_at_iso = now_iso()
    progress_state: dict[str, Any] = {
        "phase": "starting",
        "started_at": job_started_at_iso,
        "elapsed_sec": 0.0,
        "eta_sec": None,
        "current_clip": "",
        "processed": 0,
        "skipped": 0,
        "failed": 0,
        "total": 0,
    }

    def _emit_progress(**updates: Any) -> None:
        progress_state.update(updates)
        progress_state["elapsed_sec"] = max(0.0, time.time() - job_started_at)
        if progress_cb:
            try:
                progress_cb(dict(progress_state))
            except Exception:
                pass

    _emit_progress(phase="starting")

    # Preflight deps
    dep_statuses = check_all()
    missing = missing_required(dep_statuses)
    # For dry-run parsing-only we can relax ffmpeg/yt-dlp? but better enforce for real run.
    if not dry_run:
        missing_effective = [s for s in missing if not (job.source_file and s.name == "yt-dlp")]
        if missing_effective:
            msgs = [f"- {s.name}: {s.error}" for s in missing_effective]
            raise JobError("DependÃªncias ausentes:\n" + "\n".join(msgs))
    else:
        # in dry-run, allow missing yt-dlp only when local source is used and we won't download; ffprobe useful but not mandatory
        pass

    gemini_text = _load_gemini_text(job)
    report = parse_gemini_text(gemini_text)
    _emit_progress(phase="parsing", total=len(report.clips))

    # Resolve metadata (best-effort; do not block dry-run parse)
    _emit_progress(phase="preparing")
    meta_warning = None
    if job.url:
        try:
            meta_timeout = 10 if dry_run else 180
            meta, meta_warning = _resolve_video_meta(job, get_logger(), timeout=meta_timeout, optional=bool(dry_run))
        except Exception:
            vid = _video_id_from_url(job.url)
            meta = {"video_id": vid, "title": vid, "channel": "", "duration_sec": 0.0, "webpage_url": job.url}
            if dry_run:
                meta_warning = "Metadados do YouTube indisponÃ­veis (seguindo sem bloquear). URL serÃ¡ usada sem metadados."
    else:
        meta = {"video_id": "video_local", "title": Path(job.source_file or "video_local").stem, "channel": "", "duration_sec": 0.0, "webpage_url": ""}

    root = layout_root if layout_root is not None else make_video_root(output_base, meta["video_id"], meta["title"])
    layout = VideoLayout(root).ensure()
    logger = setup_logging(layout.logs_dir / f"run_{time.strftime('%Y%m%dT%H%M%S')}.log", verbose=verbose)

    logger.info("VÃ­deo: %s (%s)", meta.get("title"), meta.get("video_id"))
    logger.info("Clipes parseados: %d | Erros de parse: %d | Avisos: %d", len(report.clips), len(report.errors), len(report.warnings))
    for w in report.warnings:
        logger.warning("Parse: %s", w)
    for e in report.errors:
        logger.error("Parse erro: %s | linha=%r | range=%r", e.get("reason"), e.get("line"), e.get("range"))

    # Save inputs
    write_text_atomic(layout.gemini_raw_path, gemini_text)
    parsed_payload = {
        "video": meta,
        "job": job.to_dict(),
        "clips": [c.to_dict() for c in report.clips],
        "errors": report.errors,
        "warnings": report.warnings,
        "created_at": now_iso(),
    }
    write_json_atomic(layout.parsed_path, parsed_payload)

    # Manifest
    from dataclasses import asdict as _asdict

    manifest = load_manifest(layout.manifest_path)
    manifest = init_manifest({
        "job_id": f"{meta['video_id']}_{int(time.time())}",
        "created_at": manifest.data.get("created_at") or now_iso(),
        "updated_at": now_iso(),
        "url": job.url,
        "source_file": job.source_file,
        "video": meta,
        "config": _asdict(config),
        "gemini_path": str(job.gemini_path or ""),
        "clips": manifest.data.get("clips", {}),
    }, manifest)

    # Select clips
    clips = _select_clips(report.clips, job.only)
    if only_ids:
        clips = [c for c in clips if c.id in only_ids]
    if not clips:
        logger.warning("Nenhum clipe selecionado para processar (only=%s).", job.only)

    # Resolve source and duration for validation/render
    source_path: Path | None = None
    source_was_downloaded = False
    duration_sec = float(meta.get("duration_sec") or 0.0)

    # Detecta se algum clipe realmente precisa do source (render). Se todos j?
    # est?o conclu?dos/pulados e n?o h? --force/--retry-failed pendente, evitamos
    # baixar/abrir a fonte ? permite retomar job j? completo mesmo ap?s limpeza
    # autom?tica da fonte baixada.
    def _needs_source_for_selected() -> bool:
        for clip in clips:
            if clip.status == "skipped":
                continue
            prev = manifest.data.get("clips", {}).get(clip.id, {})
            prev_status = prev.get("status")
            prev_output = Path(prev.get("output_path", "")) if prev.get("output_path") else None
            done_ok = (not force and prev_status == "done" and prev_output and path_exists(prev_output) and file_size(prev_output) > 0)
            if done_ok:
                continue
            # Qualquer clipe não concluído (pending/failed/cancelled/running/stale/done-sem-arquivo)
            # precisa da fonte para renderizar. Deve ser consistente com a decisão real do loop abaixo
            # (que só pula skipped e done_ok), inclusive em modo retry_failed.
            return True
        return False

    if not dry_run:
        needs_source = _needs_source_for_selected()
        if not needs_source:
            logger.info("Nenhum clipe pendente de render; fonte n?o ser? baixada/aberta.")
            duration_sec = float(meta.get("duration_sec") or manifest.data.get("video", {}).get("duration_sec") or 0.0)
            # Registra fonte baixada ainda existente (para limpeza final, se aplic?vel).
            existing = sorted([p for p in layout.source_dir.glob("*") if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}])
            if existing and not job.source_file:
                source_path = existing[0]
                source_was_downloaded = True
            _emit_progress(phase='preparing')
        else:
            # Se a fonte baixada foi apagada por limpeza autom?tica e o job ainda
            # precisa dela: com URL dispon?vel, baixa novamente (o run foi pedido explicitamente);
            # sem URL/source local, falha com erro claro.
            if (not job.source_file) and bool(manifest.data.get("source_deleted")) and not any(layout.source_dir.glob("*")):
                if job.url:
                    logger.warning(
                        "Fonte baixada anteriormente foi apagada (limpeza autom?tica); ser? baixada novamente porque h? clipes pendentes."
                    )
                    manifest.data.pop("source_deleted", None)
                    manifest.data.pop("source_deleted_at", None)
                    manifest.data.pop("source_deleted_files", None)
                    manifest.data.pop("source_delete_error", None)
                    manifest.data.pop("source_cleanup", None)
                    manifest.data["updated_at"] = now_iso()
                    manifest.save()
                else:
                    raise JobError(
                        "A fonte baixada deste job foi apagada ap?s a conclus?o anterior (limpeza autom?tica). "
                        "Ainda h? clipes pendentes para renderizar, ent?o a fonte ? necess?ria. "
                        "Reinicie o job informando a URL para baixar novamente, ou use --no-delete-source para manter a fonte em novos jobs."
                    )
            if not has_disk_space(layout.root):
                logger.warning("Pouco espa?o livre em disco no destino: %s", layout.root)
            _emit_progress(phase='downloading', current_clip='')
            source_path, _source_info = _ensure_source(job, layout, logger)
            source_was_downloaded = not bool(job.source_file)
            _emit_progress(phase='preparing')
            probe = probe_media(source_path)
            if probe.duration_sec > 0:
                duration_sec = probe.duration_sec
            meta["duration_sec"] = duration_sec
            meta["source_path"] = str(source_path)
            meta["source_width"] = probe.width
            meta["source_height"] = probe.height
            meta["source_fps"] = probe.fps
            meta["has_audio"] = probe.has_audio
            manifest.data["video"] = meta
            manifest.data["updated_at"] = now_iso()
            manifest.save()

    # Validate clips against duration
    warnings: list[str] = []
    if meta_warning:
        warnings.append(meta_warning)
    for clip in clips:
        _validate_clip_bounds(clip, duration_sec, warnings)
    for w in warnings:
        if w == meta_warning:
            continue  # j? logado em _resolve_video_meta
        logger.warning(w)

    # Dry-run output
    if dry_run:
        print("\n=== DRY RUN / PARSED CLIPS ===")
        for c in clips:
            padded_start = max(0.0, c.start_sec - config.margin_before)
            padded_end = c.end_sec + config.margin_after
            if duration_sec > 0:
                padded_end = min(duration_sec, padded_end)
            print(f"[{c.id}] {c.category:5s} {format_ts(c.start_sec)} -> {format_ts(c.end_sec)}  ({c.duration_sec:.1f}s)  |  margem: {format_ts(padded_start)}-{format_ts(padded_end)}  |  {c.title}")
            if c.hook:
                print(f"      hook: {c.hook}")
            if c.context:
                print(f"      contexto: {c.context}")
            if c.error:
                print(f"      erro: {c.error}")
        if report.errors:
            print("\nErros de parse:")
            for e in report.errors:
                print(f"- {e.get('reason')}: {e.get('line')}")
        print(f"\nParsed JSON: {layout.parsed_path}")
        print(f"Manifest: {layout.manifest_path}")
        return {
            "layout": str(layout.root),
            "parsed": str(layout.parsed_path),
            "clips": [c.to_dict() for c in clips],
            "errors": report.errors,
            "warnings": report.warnings + warnings,
            "dry_run": True,
        }

    # source_path pode ser None quando nada precisa ser renderizado (job j? completo).
    # Nesse caso o loop abaixo s? far? backfill/skip e n?o renderiza.
    summary_rows: list[dict[str, Any]] = []
    processed = 0
    skipped = 0
    failed = 0
    total_clips = len(clips)
    render_samples: list[float] = []
    finalized_count = 0

    def _eta_sec_remaining() -> float | None:
        remaining = max(0, total_clips - finalized_count)
        if not render_samples or remaining <= 0:
            return None if not render_samples else 0.0
        avg = sum(render_samples) / len(render_samples)
        return max(0.0, avg * remaining)

    _emit_progress(phase="rendering", total=total_clips, processed=processed, skipped=skipped, failed=failed, current_clip="", eta_sec=(0.0 if total_clips == 0 else None))

    for idx, clip in enumerate(clips, start=1):
        if is_cancelled():
            logger.warning("Cancelamento solicitado; interrompendo job.")
            manifest.data["status"] = "cancelled"
            manifest.save()
            _emit_progress(phase="cancelled", total=total_clips, processed=processed, skipped=skipped, failed=failed, current_clip="", eta_sec=0.0)
            break
        if clip.status == "skipped":
            manifest.set_clip_status(clip.id, status="skipped", error=clip.error, title=clip.title, category=clip.category)
            summary_rows.append({"clip_id": clip.id, "category": clip.category, "status": "skipped", "title": clip.title, "start": format_ts(clip.start_sec), "end": format_ts(clip.end_sec), "duration_sec": round(clip.duration_sec, 3), "output_file": "", "error": clip.error})
            skipped += 1
            finalized_count += 1
            _emit_progress(phase="rendering", total=total_clips, processed=processed, skipped=skipped, failed=failed, current_clip=clip.id, eta_sec=_eta_sec_remaining())
            continue

        prev = manifest.data.get("clips", {}).get(clip.id, {})
        prev_status = prev.get("status")
        prev_output = Path(prev.get("output_path", "")) if prev.get("output_path") else None
        if not force and prev_status == "done" and prev_output and path_exists(prev_output) and file_size(prev_output) > 0:
            clip.status = "done"
            clip.output_path = str(prev_output)
            # Backfill thumbnail if missing
            thumb_info = prev.get("thumbnail") if isinstance(prev.get("thumbnail"), dict) else {}
            thumb_path = Path(str(thumb_info.get("thumb_path") or ""))
            prompt_path = Path(str(thumb_info.get("prompt_path") or ""))
            needs_thumb = bool(config.thumbnails_enabled) and (not path_exists(thumb_path) or not path_exists(prompt_path))
            if needs_thumb:
                logger.info("Gerando thumbnail pendente para %s", clip.id)
                try:
                    clip_dir = prev_output.parent
                    thumb_res = prepare_thumbnail(
                        clip=clip,
                        clip_video_path=prev_output,
                        clip_dir=clip_dir,
                        config=config,
                        video_title=str(meta.get("title", "")),
                        url=job.url,
                    )
                    if thumb_res.ok:
                        # refresh metadata.json with thumbnail block
                        meta_path = clip_dir / "metadata.json"
                        if path_exists(meta_path):
                            try:
                                import json as _json
                                meta_out = _json.loads(meta_path.read_text(encoding="utf-8"))
                            except Exception:
                                meta_out = {}
                        else:
                            meta_out = {}
                        meta_out.setdefault("clip_id", clip.id)
                        meta_out.setdefault("title", clip.title)
                        meta_out["thumbnail"] = thumb_res.to_dict()
                        from ..outputs.metadata import write_clip_metadata as _write_meta
                        _write_meta(clip_dir, meta_out)
                        manifest.set_clip_status(clip.id, status="done", output_path=str(prev_output), thumbnail=thumb_res.to_dict(), thumbnail_status="done")
                    else:
                        logger.warning("Thumbnail falhou para %s: %s", clip.id, thumb_res.error)
                        manifest.set_clip_status(clip.id, status="done", output_path=str(prev_output), thumbnail={"ok": False, "error": thumb_res.error}, thumbnail_status="failed")
                except Exception as e:  # noqa: BLE001
                    logger.warning("Erro ao gerar thumbnail de %s: %s", clip.id, e)
            else:
                logger.info("Pulando %s (jÃ¡ concluÃ­do): %s", clip.id, prev_output)
            summary_rows.append({"clip_id": clip.id, "category": clip.category, "status": "done", "title": clip.title, "start": format_ts(clip.start_sec), "end": format_ts(clip.end_sec), "duration_sec": round(clip.duration_sec, 3), "output_file": str(prev_output), "error": "", "thumb_path": str(thumb_info.get("thumb_path") or ""), "thumb_prompt_path": str(thumb_info.get("prompt_path") or "")})
            skipped += 1
            finalized_count += 1
            _emit_progress(phase="rendering", total=total_clips, processed=processed, skipped=skipped, failed=failed, current_clip=clip.id, eta_sec=_eta_sec_remaining())
            continue

        # compute padded range
        if source_path is None:
            raise JobError(
                f"Fonte do v?deo indispon?vel para renderizar {clip.id}. "
                "Se a fonte baixada foi apagada por limpeza autom?tica, reinicie o job com a URL para baixar novamente "
                "(ou use --no-delete-source em novos jobs)."
            )
        _emit_progress(phase="rendering", total=total_clips, processed=processed, skipped=skipped, failed=failed, current_clip=clip.id, eta_sec=_eta_sec_remaining())
        clip_started_perf = time.time()
        padded_start = max(0.0, clip.start_sec - config.margin_before)
        padded_end = clip.end_sec + config.margin_after
        if duration_sec > 0:
            padded_end = min(duration_sec, padded_end)
        padded_dur = max(0.0, padded_end - padded_start)
        if padded_dur <= 0.1:
            clip.status = "failed"
            clip.error = "duraÃ§Ã£o invÃ¡lida apÃ³s aplicar margens"
            manifest.set_clip_status(clip.id, status="failed", error=clip.error)
            failed += 1
            finalized_count += 1
            render_samples.append(max(0.0, time.time() - clip_started_perf))
            _emit_progress(phase="rendering", total=total_clips, processed=processed, skipped=skipped, failed=failed, current_clip=clip.id, eta_sec=_eta_sec_remaining())
            continue

        # output paths
        category_dir = layout.long_dir if clip.category == "long" else layout.shorts_dir
        clip_index = int(clip.id[1:]) if len(clip.id) > 1 and clip.id[1:].isdigit() else idx
        title_slug = slugify(clip.title, max_len=50) or clip.id.lower()
        kind = "long" if clip.category == "long" else "short"
        clip_dir = category_dir / f"{clip_index:03d}_{title_slug}"
        ensure_dir(clip_dir)
        # Nome curto dentro da pasta (a pasta já carrega o slug) para evitar MAX_PATH no Windows.
        file_base = f"{clip_index:03d}_{kind}"
        out_file = clip_dir / f"{file_base}.mp4"
        tmp_file = clip_dir / f"{file_base}.tmp.mp4"

        logger.info("Renderizando %s (%s) %s-%s -> %s", clip.id, clip.category, format_ts(padded_start), format_ts(padded_end), out_file)
        manifest.set_clip_status(clip.id, status="running", title=clip.title, category=clip.category, started_at=now_iso(), output_path=str(out_file), error="")

        try:
            crop_x_expr = None
            crop_y_expr = None
            bgm_path = None
            v1_meta: dict[str, Any] = {}

            if clip.category == "short":
                if config.smart_crop_enabled or config.short_crop == "smart":
                    plan = plan_smart_crop(source_path, config, start_sec=padded_start, duration_sec=padded_dur)
                    crop_x_expr = str(plan.get("x_expression")) if plan.get("x_expression") else None
                    crop_y_expr = str(plan.get("y_expression")) if plan.get("y_expression") else None
                    v1_meta["smart_crop"] = plan
                    logger.info("Smart crop (%s): %s", plan.get("method"), plan.get("note"))

                if config.bgm_enabled:
                    bgm_path = pick_track(config, seed=f"{meta.get('video_id','')}-{clip.id}")
                    if bgm_path:
                        v1_meta["bgm"] = {"path": str(bgm_path), "mode": config.bgm_mode, "volume_db": config.bgm_volume_db}
                        logger.info("BGM selecionada: %s", bgm_path.name)
                    else:
                        v1_meta["bgm"] = {"path": "", "note": "nenhuma mÃºsica encontrada"}
                        logger.warning("BGM habilitada, mas nenhuma mÃºsica encontrada em %s", config.bgm_dir)

            # Layout split (T53): prepara b-roll/titulo e margem de legenda efetiva.
            broll_path: Path | None = None
            title_textfile: Path | None = None
            broll_seed = f"{meta.get('video_id','')}-{clip.id}-broll"
            layout_mode = str(getattr(config, 'short_layout', 'fill') or 'fill').strip().lower()
            layout_bottom = str(getattr(config, 'short_layout_bottom', 'blur') or 'blur').strip().lower()
            if layout_mode not in {"fill", "split_top"}:
                raise JobError(f"short_layout invalido: {layout_mode!r}. Use fill ou split_top.")
            if layout_bottom not in {"blur", "broll", "title", "solid"}:
                raise JobError(f"short_layout_bottom invalido: {layout_bottom!r}. Use blur, broll, title ou solid.")
            # valida cor cedo (solid/title usam fundo)
            if layout_mode == "split_top" and layout_bottom in {"solid", "title"}:
                try:
                    validate_short_bottom_color(str(getattr(config, 'short_bottom_color', 'black') or 'black'))
                except ValueError as e:
                    raise JobError(str(e)) from e
            layout_title_text = ""
            subs_margin_v_effective = None
            subs_margin_clamped = False
            if clip.category == "short":
                v1_meta["layout"] = {
                    "mode": layout_mode,
                    "bottom": layout_bottom,
                    "top_area": {"w": int(config.short_width), "h": int(config.short_height) // 2, "x": 0, "y": 0},
                    "bottom_area": {"w": int(config.short_width), "h": int(config.short_height) - int(config.short_height) // 2, "x": 0, "y": int(config.short_height) // 2},
                }
                if layout_mode == "split_top":
                    if layout_bottom == "broll":
                        bdir = resolve_broll_dir(getattr(config, 'short_broll_dir', 'assets/broll'))
                        exts = {'.mp4', '.mov', '.mkv', '.webm', '.m4v'}
                        candidates = []
                        if path_exists(bdir) and path_is_dir(bdir):
                            candidates = sorted([p for p in bdir.iterdir() if p.is_file() and p.suffix.lower() in exts])
                        if not candidates:
                            raise JobError(
                                f"B-roll nao encontrado em {bdir}. Coloque um video (.mp4/.mov/.mkv/.webm/.m4v) na pasta ou use --short-layout-bottom blur/title/solid."
                            )
                        import hashlib as _hashlib
                        _idx = int(_hashlib.sha256(broll_seed.encode('utf-8')).hexdigest(), 16) % len(candidates)
                        broll_path = candidates[_idx]
                        v1_meta["layout"]["broll_path"] = str(broll_path)
                        v1_meta["layout"]["broll_seed"] = broll_seed
                        logger.info("B-roll selecionado para %s: %s (seed=%s)", clip.id, broll_path.name, broll_seed)
                    elif layout_bottom == "title":
                        raw_title = str(getattr(config, 'short_title_text', '') or '').strip() or clip.title or str(meta.get('title') or '') or 'Corte'
                        layout_title_text = normalize_short_title(raw_title, max_len=120) or 'Corte'
                        title_textfile = clip_dir / f".title_{clip.id}.txt"
                        # Escapa %/\ para drawtext (textfile ainda interpreta expansões).
                        write_text_atomic(title_textfile, escape_drawtext_textfile_text(layout_title_text) + "\n")
                        v1_meta["layout"]["title_text"] = layout_title_text
                if config.subs_enabled:
                    mv, clamped = effective_subs_margin_v(config, layout=layout_mode, height=int(config.short_height))
                    subs_margin_v_effective = mv
                    subs_margin_clamped = clamped
                    v1_meta["layout"]["subs_margin_v_effective"] = mv
                    if clamped:
                        logger.warning("MarginV de legenda clampado para %s no layout %s (valor efetivo=%s).", clip.id, layout_mode, mv)
            else:
                # long: registra modo fill por consistencia (nao usado no render)
                v1_meta["layout"] = {"mode": "fill"}

            # Subtitles (P0.2): prepare ASS before the main render so we can burn in a single encode.
            ass_path: Path | None = None
            subs_fallback_second_pass = False
            if config.subs_enabled and clip.category == "short":
                tmp_audio: Path | None = None
                try:
                    if not bool(meta.get("has_audio", True)):
                        v1_meta["subtitles_status"] = "skipped_no_audio"
                        logger.warning("Legenda ignorada para %s: fonte sem Ã¡udio.", clip.id)
                    else:
                        from ..media.subtitles import words_cache_path_for_clip
                        cache_path = words_cache_path_for_clip(clip_dir)
                        transcribe_source: Path | None = None
                        if path_exists(cache_path):
                            # Cache hit: no media source needed for transcription.
                            transcribe_source = source_path
                        else:
                            # Extract only the clip audio segment (fast) instead of rendering video twice.
                            tmp_audio = clip_dir / "clip.audio.tmp.wav"
                            audio_cmd = [
                                ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
                                "-ss", f"{padded_start:.3f}",
                                "-i", str(source_path),
                                "-t", f"{padded_dur:.3f}",
                                "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
                                str(tmp_audio),
                            ]
                            logger.debug("FFmpeg audio-extract cmd: %s", " ".join(audio_cmd))
                            audio_res = run_ffmpeg(audio_cmd, timeout=600)
                            if audio_res.ok and path_exists(tmp_audio) and file_size(tmp_audio) > 0:
                                transcribe_source = tmp_audio
                            else:
                                logger.warning("ExtraÃ§Ã£o de Ã¡udio falhou para %s (%s); usarÃ¡ fallback de 2-pass.", clip.id, (audio_res.output or audio_res.returncode))
                                if path_exists(tmp_audio):
                                    try:
                                        path_unlink(tmp_audio, missing_ok=True)
                                    except OSError:
                                        pass
                                tmp_audio = None
                                transcribe_source = None
                                subs_fallback_second_pass = True

                        if transcribe_source is not None:
                            try:
                                subs = generate_subtitles_for_clip(transcribe_source, clip_dir, config, margin_v=subs_margin_v_effective)
                            except TypeError:
                                subs = generate_subtitles_for_clip(transcribe_source, clip_dir, config)
                            v1_meta["subtitles"] = subs
                            candidate = Path(subs["ass_path"]) if subs.get("ass_path") else None
                            if candidate and path_exists(candidate) and file_size(candidate) > 0 and int(subs.get("words_count", 0)) > 0:
                                ass_path = candidate
                                v1_meta["subtitles_status"] = "ready"
                                logger.info("Legenda pronta para %s (%d palavras, single-pass).", clip.id, int(subs.get("words_count", 0)))
                            else:
                                v1_meta["subtitles_status"] = "empty"
                                logger.warning("Legenda sem palavras/eventos para %s; renderizando sem burn-in.", clip.id)
                except Exception as e:
                    logger.warning("Legenda automÃ¡tica falhou para %s: %s", clip.id, e)
                    v1_meta["subtitles"] = {"ok": False, "error": str(e)}
                    v1_meta["subtitles_status"] = "error"
                    ass_path = None
                finally:
                    if tmp_audio and path_exists(tmp_audio):
                        try:
                            path_unlink(tmp_audio, missing_ok=True)
                        except OSError:
                            pass
            elif config.subs_enabled and clip.category != "short":
                v1_meta["subtitles_status"] = "skipped_non_short"


            cmd_spec = build_cut_command(
                source=source_path,
                output=tmp_file,
                start_sec=padded_start,
                duration_sec=padded_dur,
                config=config,
                kind="short" if clip.category == "short" else "long",
                has_audio=bool(meta.get("has_audio", True)),
                crop_x_expr=crop_x_expr,
                crop_y_expr=crop_y_expr,
                bgm_path=bgm_path,
                subtitles_ass_path=ass_path,
                broll_path=broll_path,
                title_textfile=title_textfile,
            )
            logger.debug("FFmpeg cmd: %s", " ".join(cmd_spec.cmd))
            res = run_ffmpeg(cmd_spec.cmd, timeout=3600)
            if not res.ok:
                raise RuntimeError(res.output or f"ffmpeg retornou cÃ³digo {res.returncode}")
            tmp_exists = path_exists(tmp_file)
            tmp_size = 0
            size_err = None
            if tmp_exists:
                try:
                    tmp_size = file_size(tmp_file)
                except OSError as e:
                    size_err = e
            if (not tmp_exists) or (size_err is not None) or tmp_size == 0:
                details = f"path={tmp_file}"
                if size_err is not None:
                    details += f" | erro_ao_ler_tamanho={size_err}"
                elif not tmp_exists:
                    details += " | arquivo nao encontrado (possivel caminho longo no Windows ou falha do ffmpeg)"
                else:
                    details += " | arquivo vazio (0 bytes)"
                raise RuntimeError(f"ffmpeg finalizou mas o arquivo de saida nao foi criado corretamente ({details})")

            if ass_path and v1_meta.get("subtitles_status") == "ready":
                v1_meta["subtitles_status"] = "burned_single_pass"

            # Fallback: only when audio extraction failed and there was no cache.
            if subs_fallback_second_pass and config.subs_enabled and clip.category == "short":
                try:
                    try:
                        subs = generate_subtitles_for_clip(tmp_file, clip_dir, config, margin_v=subs_margin_v_effective)
                    except TypeError:
                        subs = generate_subtitles_for_clip(tmp_file, clip_dir, config)
                    v1_meta["subtitles"] = subs
                    candidate = Path(subs["ass_path"]) if subs.get("ass_path") else None
                    if candidate and path_exists(candidate) and file_size(candidate) > 0 and int(subs.get("words_count", 0)) > 0:
                        burned_tmp = clip_dir / "clip.subbed.tmp.mp4"
                        burn_spec = build_subtitle_burn_command(tmp_file, burned_tmp, candidate, config)
                        logger.debug("FFmpeg subtitle burn cmd (fallback): %s", " ".join(burn_spec.cmd))
                        sub_res = run_ffmpeg(burn_spec.cmd, timeout=3600)
                        if sub_res.ok and path_exists(burned_tmp) and file_size(burned_tmp) > 0:
                            path_unlink(tmp_file, missing_ok=True)
                            path_replace(burned_tmp, tmp_file)
                            v1_meta["subtitles_status"] = "burned_fallback_2pass"
                            logger.info("Legenda aplicada (fallback 2-pass) em %s (%d palavras).", clip.id, int(subs.get("words_count", 0)))
                        else:
                            logger.warning("Falha ao queimar legendas (fallback) em %s: %s", clip.id, sub_res.output)
                            v1_meta["subtitles_status"] = "burn_failed"
                            v1_meta["subtitles"]["burn_error"] = sub_res.output
                            if path_exists(burned_tmp):
                                path_unlink(burned_tmp, missing_ok=True)
                    else:
                        v1_meta["subtitles_status"] = "empty"
                        logger.warning("Legenda sem palavras/eventos para %s (fallback); mantendo sem burn-in.", clip.id)
                except Exception as e:
                    logger.warning("Legenda automÃ¡tica (fallback) falhou para %s: %s", clip.id, e)
                    v1_meta["subtitles"] = {"ok": False, "error": str(e)}
                    v1_meta["subtitles_status"] = "error"

            # validate output is readable
            probe_out = run_cmd([ffprobe_exe(), "-v", "error", "-show_format", "-of", "json", str(tmp_file)], timeout=60)
            if not probe_out.ok:
                raise RuntimeError(f"saÃ­da gerada, mas ffprobe nÃ£o conseguiu ler: {probe_out.output}")

            path_replace(tmp_file, out_file)
            clip.status = "done"
            clip.output_path = str(out_file)
            if title_textfile and path_exists(title_textfile):
                try:
                    path_unlink(title_textfile, missing_ok=True)
                except OSError:
                    pass

            resolution = f"{config.short_width}x{config.short_height}" if clip.category == "short" else "original"
            crop = config.short_crop if clip.category == "short" else "none"

            thumbnail_dict: dict[str, Any] = {}
            if config.thumbnails_enabled:
                logger.info("Gerando thumbnail/prompt para %s", clip.id)
                thumb_res = prepare_thumbnail(
                    clip=clip,
                    clip_video_path=out_file,
                    clip_dir=clip_dir,
                    config=config,
                    video_title=str(meta.get("title", "")),
                    url=job.url,
                )
                thumbnail_dict = thumb_res.to_dict()
                if thumb_res.ok:
                    logger.info("Thumbnail OK (%s): %s", thumb_res.method, thumb_res.thumb_path)
                else:
                    logger.warning("Thumbnail falhou para %s: %s", clip.id, thumb_res.error)

            meta_out = clip_metadata_dict(
                clip=clip,
                url=job.url,
                video_id=str(meta.get("video_id", "")),
                source_title=str(meta.get("title", "")),
                channel=str(meta.get("channel", "")),
                margin_before=config.margin_before,
                margin_after=config.margin_after,
                padded_start=padded_start,
                padded_end=padded_end,
                render_mode=config.mode,
                resolution=resolution,
                crop=crop,
                encoder=config.video_encoder,
                ffmpeg_cmd=cmd_spec.cmd,
                output_file=str(out_file),
                thumbnail=thumbnail_dict,
                shorts_v1=v1_meta,
            )
            write_clip_metadata(clip_dir, meta_out)
            publish_paths = {}
            try:
                publish_paths = _export_publish_files(layout=layout, clip=clip, clip_index=clip_index, out_file=out_file, clip_dir=clip_dir)
            except Exception as e:  # noqa: BLE001
                logger.warning("Falha ao exportar para pasta _publicar (%s): %s", clip.id, e)
            manifest.set_clip_status(clip.id, status="done", title=clip.title, category=clip.category, output_path=str(out_file), error="", finished_at=now_iso(), command=cmd_spec.cmd, thumbnail=thumbnail_dict, thumbnail_status=("done" if thumbnail_dict.get("ok") else ("failed" if thumbnail_dict else "skipped")), shorts_v1=v1_meta, publish=publish_paths)
            summary_rows.append({"clip_id": clip.id, "category": clip.category, "status": "done", "title": clip.title, "start": format_ts(clip.start_sec), "end": format_ts(clip.end_sec), "duration_sec": round(clip.duration_sec, 3), "output_file": str(out_file), "error": "", "thumb_path": thumbnail_dict.get("thumb_path", ""), "thumb_prompt_path": thumbnail_dict.get("prompt_path", ""), "publish_path": publish_paths.get("video", "")})
            processed += 1
            finalized_count += 1
            render_samples.append(max(0.0, time.time() - clip_started_perf))
            _emit_progress(phase="rendering", total=total_clips, processed=processed, skipped=skipped, failed=failed, current_clip=clip.id, eta_sec=_eta_sec_remaining())
        except Exception as e:  # noqa: BLE001
            err = str(e)
            logger.exception("Falha no clipe %s: %s", clip.id, err)
            if title_textfile and path_exists(title_textfile):
                try:
                    path_unlink(title_textfile, missing_ok=True)
                except OSError:
                    pass
            if path_exists(tmp_file):
                try:
                    path_unlink(tmp_file, missing_ok=True)
                except OSError:
                    pass
            clip.status = "failed"
            clip.error = err
            manifest.set_clip_status(clip.id, status="failed", title=clip.title, category=clip.category, output_path=str(out_file), error=err, finished_at=now_iso())
            summary_rows.append({"clip_id": clip.id, "category": clip.category, "status": "failed", "title": clip.title, "start": format_ts(clip.start_sec), "end": format_ts(clip.end_sec), "duration_sec": round(clip.duration_sec, 3), "output_file": str(out_file), "error": err})
            failed += 1
            finalized_count += 1
            render_samples.append(max(0.0, time.time() - clip_started_perf))
            _emit_progress(phase="rendering", total=total_clips, processed=processed, skipped=skipped, failed=failed, current_clip=clip.id, eta_sec=_eta_sec_remaining())

    # summary
    summary_path = layout.exports_dir / "summary.csv"
    # include parse errors as info rows? no
    write_summary_csv(summary_path, summary_rows)
    manifest.data["updated_at"] = now_iso()
    manifest.data["summary"] = {
        "processed": processed,
        "skipped": skipped,
        "failed": failed,
        "total": len(clips),
        "started_at": job_started_at_iso,
        "elapsed_sec": round(max(0.0, time.time() - job_started_at), 3),
    }
    manifest.save()

    cancelled = is_cancelled()

    # Limpeza da fonte baixada: s? ap?s conclus?o bem-sucedida, nunca em dry-run,
    # nunca em cancelamento/falha (resume pode precisar) e NUNCA para source_file
    # local externo informado pelo usu?rio.
    source_cleanup: dict[str, Any] = {
        "enabled": bool(config.delete_source_after_done),
        "deleted": False,
        "reason": "",
        "path": "",
        "files": [],
        "error": "",
    }
    cleanup_source_path = source_path
    if cleanup_source_path is None and (not job.source_file):
        existing_sources = sorted([p for p in layout.source_dir.glob("*") if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}])
        if existing_sources:
            cleanup_source_path = existing_sources[0]
    reason = _source_cleanup_reason(
        job=job,
        config=config,
        source_path=cleanup_source_path,
        layout=layout,
        cancelled=cancelled,
        failed=failed,
        dry_run=False,
    )
    if reason is None and len(clips) == 0:
        reason = "no_clips_selected"
    if reason is None and cleanup_source_path is not None:
        del_res = _delete_downloaded_source(cleanup_source_path, layout, logger)
        source_cleanup.update(del_res)
        source_cleanup["reason"] = "deleted_after_success" if del_res.get("deleted") else "delete_failed"
        if del_res.get("deleted"):
            logger.info("Fonte baixada apagada ap?s conclus?o do job: %s", cleanup_source_path)
            manifest.data["source_deleted"] = True
            manifest.data["source_deleted_at"] = now_iso()
            manifest.data["source_deleted_files"] = del_res.get("files", [])
        else:
            logger.warning("N?o foi poss?vel apagar a fonte baixada (%s): %s", cleanup_source_path, del_res.get("error"))
            manifest.data["source_delete_error"] = str(del_res.get("error") or "")
    else:
        source_cleanup["reason"] = reason or "unknown"
        if cleanup_source_path is not None:
            source_cleanup["path"] = str(cleanup_source_path)
        if reason == "user_source_file":
            logger.info("Fonte local do usu?rio preservada (n?o ? apagada pelo CortesTURBO): %s", job.source_file)
        elif reason == "has_failures":
            logger.info("Fonte mantida porque houve falhas (permite retomar/reprocessar).")
        elif reason == "cancelled":
            logger.info("Fonte mantida porque o job foi cancelado (permite retomar).")
        elif reason == "disabled":
            logger.info("Limpeza da fonte desativada por configura??o (--no-delete-source).")

    manifest.data["source_cleanup"] = source_cleanup
    manifest.data["updated_at"] = now_iso()
    manifest.save()

    if cancelled:
        logger.warning("Job cancelado pelo usuario. processados=%d pulados=%d falhos=%d", processed, skipped, failed)
    else:
        logger.info("Concluido. processados=%d pulados=%d falhos=%d", processed, skipped, failed)
    logger.info("Manifest: %s", layout.manifest_path)
    logger.info("Resumo CSV: %s", summary_path)

    final_phase = "cancelled" if cancelled else "done"
    final_elapsed = round(max(0.0, time.time() - job_started_at), 3)
    _emit_progress(phase=final_phase, total=len(clips), processed=processed, skipped=skipped, failed=failed, current_clip="", eta_sec=0.0, elapsed_sec=final_elapsed)

    return {
        "layout": str(layout.root),
        "manifest": str(layout.manifest_path),
        "summary_csv": str(summary_path),
        "processed": processed,
        "skipped": skipped,
        "failed": failed,
        "total": len(clips),
        "parse_errors": report.errors,
        "warnings": report.warnings + warnings,
        "cancelled": cancelled,
        "phase": final_phase,
        "started_at": job_started_at_iso,
        "elapsed_sec": final_elapsed,
        "eta_sec": 0.0,
        "current_clip": "",
        "source_cleanup": source_cleanup,
    }


from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from ..utils.fs import read_json, write_json_atomic
from .copy_pack import (
    build_youtube_copy,
    improve_with_gemini,
    load_youtube_copy,
    save_youtube_copy_to_metadata_file,
    youtube_manifest_summary,
)
from .metadata import now_iso, write_clip_metadata


def _load_clip_meta(clip_dir: Path) -> dict[str, Any]:
    meta_path = clip_dir / "metadata.json"
    if meta_path.exists():
        try:
            data = read_json(meta_path)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _clip_dir_for_entry(manifest_root: Path, entry: dict[str, Any]) -> Path | None:
    out = str(entry.get("output_path") or "").strip()
    if not out:
        return None
    out_path = Path(out)
    if not out_path.exists():
        return None
    try:
        resolved = out_path.resolve()
        root = manifest_root.resolve()
        if root != resolved.parent and root not in resolved.parents:
            return None
        rel_parts = resolved.relative_to(root).parts
        if not rel_parts or rel_parts[0] not in {"long", "shorts"}:
            return None
    except Exception:
        return None
    return out_path.parent


def _sync_publish_metadata(entry: dict[str, Any], clip_meta: dict[str, Any]) -> str:
    publish = entry.get("publish")
    if not isinstance(publish, dict):
        return ""
    pub_meta = str(publish.get("metadata") or "").strip()
    if not pub_meta:
        return ""
    path = Path(pub_meta)
    try:
        data: dict[str, Any] = {}
        if path.exists():
            loaded = read_json(path)
            if isinstance(loaded, dict):
                data = loaded
        for key in ("youtube", "youtube_title", "youtube_description"):
            if key in clip_meta:
                data[key] = clip_meta[key]
        data.pop("thumbnail_ai", None)
        data.pop("thumbnail_ai_status", None)
        data["updated_at"] = now_iso()
        write_json_atomic(path, data)
        return str(path)
    except Exception:
        return ""


def enrich_manifest(
    manifest_path: Path,
    *,
    only_ids: set[str] | None = None,
    do_copy: bool = True,
    reuse_copy: bool = False,
    text_model: str | None = None,
    text_fallbacks: list[str] | str | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Gera/atualiza título e descrição YouTube via Gemini.

    A geração de thumbnails continua manual: use `thumb_base.png` + `thumb_prompt.txt`
    (fluxo existente de `prepare_thumbnail`/`thumbs`).
    """
    manifest_path = Path(manifest_path)
    if not manifest_path.exists():
        raise FileNotFoundError(f"Manifest não encontrado: {manifest_path}")
    manifest_data = read_json(manifest_path)
    if not isinstance(manifest_data, dict):
        raise ValueError("manifest.json inválido.")
    manifest_root = manifest_path.parent
    clips = manifest_data.get("clips", {}) or {}
    if not isinstance(clips, dict):
        raise ValueError("manifest.json sem 'clips' válido.")
    video = manifest_data.get("video") if isinstance(manifest_data.get("video"), dict) else {}
    video_url = str(manifest_data.get("url") or video.get("webpage_url") or "")

    results: list[dict[str, Any]] = []
    copy_done = copy_failed = skipped = 0

    def emit(msg: str) -> None:
        if progress_cb:
            try:
                progress_cb(msg)
            except Exception:
                pass

    for clip_id, entry in clips.items():
        if only_ids and clip_id not in only_ids:
            continue
        if not isinstance(entry, dict):
            continue
        clip_dir = _clip_dir_for_entry(manifest_root, entry)
        if clip_dir is None:
            skipped += 1
            results.append(
                {
                    "clip_id": clip_id,
                    "skipped": True,
                    "reason": "output_path ausente/fora de long|shorts ou arquivo inexistente",
                }
            )
            emit(f"[SKIP] {clip_id}: arquivo de saída não encontrado em long/shorts")
            continue

        meta = _load_clip_meta(clip_dir)
        meta.setdefault("clip_id", clip_id)
        meta.setdefault("category", entry.get("category", ""))
        meta.setdefault("title", entry.get("title", ""))
        meta.setdefault("hook", entry.get("hook", ""))
        meta.setdefault("context", entry.get("context", ""))
        meta.setdefault("video_url", video_url)
        meta.setdefault("video_id", video.get("video_id", ""))
        meta.setdefault("source_title", video.get("title", ""))
        meta.setdefault("channel", video.get("channel", ""))
        if not meta.get("title"):
            meta["title"] = entry.get("title", "") or clip_id
        meta_path = clip_dir / "metadata.json"

        clip_result: dict[str, Any] = {
            "clip_id": clip_id,
            "category": str(meta.get("category") or entry.get("category") or ""),
            "clip_dir": str(clip_dir),
            "metadata_path": str(meta_path),
            "updated_files": [],
            "copy_ok": False,
            "copy_error": "",
            "title": "",
            "description_path": "",
        }

        if do_copy:
            try:
                existing = load_youtube_copy(meta)
                if existing and reuse_copy:
                    youtube_copy = existing
                else:
                    base = existing if (existing and not reuse_copy) else build_youtube_copy(meta)
                    youtube_copy = improve_with_gemini(
                        base,
                        meta,
                        model=text_model,
                        fallbacks=text_fallbacks,
                    )
                saved = save_youtube_copy_to_metadata_file(meta_path, youtube_copy)
                meta = saved
                meta["youtube_status"] = "done"
                meta["youtube_error"] = ""
                meta["youtube_updated_at"] = youtube_copy.get("generated_at") or now_iso()
                # Thumbnail generation is manual; remove any legacy AI thumbnail fields.
                meta.pop("thumbnail_ai", None)
                meta.pop("thumbnail_ai_status", None)
                write_json_atomic(meta_path, meta)
                entry["youtube"] = youtube_manifest_summary(youtube_copy)
                entry["youtube_status"] = "done"
                entry["youtube_error"] = ""
                entry.pop("thumbnail_ai", None)
                entry.pop("thumbnail_ai_status", None)
                clip_result["copy_ok"] = True
                clip_result["copy_error"] = ""
                clip_result["title"] = str(youtube_copy.get("title") or "")
                clip_result["description_path"] = str(meta_path)
                clip_result["copy_model"] = str(youtube_copy.get("model") or "")
                clip_result["updated_files"].append(str(meta_path))
                emit(
                    f"[COPY OK] {clip_id}: {clip_result['title']} "
                    f"(modelo={clip_result['copy_model'] or 'n/d'})"
                )
                copy_done += 1
            except Exception as e:
                err = str(e)[:900]
                attempts = getattr(e, "attempts", []) or []
                meta["youtube_status"] = "failed"
                meta["youtube_error"] = err
                meta["youtube_attempts"] = attempts
                write_json_atomic(meta_path, meta)
                entry["youtube_status"] = "failed"
                entry["youtube_error"] = err
                entry["youtube_attempts"] = attempts
                clip_result["copy_ok"] = False
                clip_result["copy_error"] = err
                clip_result["description_path"] = str(meta_path)
                clip_result["updated_files"].append(str(meta_path))
                emit(f"[COPY FAIL] {clip_id}: {err}")
                copy_failed += 1

        try:
            write_clip_metadata(clip_dir, meta)
            if str(clip_dir / "metadata.txt") not in clip_result["updated_files"]:
                clip_result["updated_files"].append(str(clip_dir / "metadata.txt"))
        except Exception:
            pass
        try:
            pub_meta_path = _sync_publish_metadata(entry, meta)
            if pub_meta_path and pub_meta_path not in clip_result["updated_files"]:
                clip_result["updated_files"].append(pub_meta_path)
        except Exception:
            pass

        clips[clip_id] = entry
        manifest_data["clips"] = clips
        manifest_data["updated_at"] = now_iso()
        write_json_atomic(manifest_path, manifest_data)
        results.append(clip_result)

    all_clips = [c for c in clips.values() if isinstance(c, dict)]
    done_count = sum(1 for c in all_clips if c.get("status") == "done")
    failed_count = sum(1 for c in all_clips if c.get("status") == "failed")
    skipped_count = sum(1 for c in all_clips if c.get("status") == "skipped")
    summary = manifest_data.get("summary") if isinstance(manifest_data.get("summary"), dict) else {}
    summary.update(
        {
            "processed": done_count,
            "skipped": skipped_count,
            "failed": failed_count,
            "total": len(all_clips),
            "youtube_copy_done": sum(
                1
                for c in all_clips
                if c.get("youtube_status") == "done"
                or (isinstance(c.get("youtube"), dict) and c.get("youtube", {}).get("title"))
            ),
            "youtube_copy_failed": sum(1 for c in all_clips if c.get("youtube_status") == "failed"),
            "ai_enriched_at": now_iso(),
        }
    )
    summary.pop("thumbnail_ai_done", None)
    summary.pop("thumbnail_ai_failed", None)
    manifest_data["summary"] = summary
    manifest_data["clips"] = clips
    manifest_data["updated_at"] = now_iso()
    write_json_atomic(manifest_path, manifest_data)

    return {
        "manifest": str(manifest_path),
        "summary": summary,
        "results": results,
        "copy_ok": copy_done,
        "copy_failed": copy_failed,
        "skipped": skipped,
    }

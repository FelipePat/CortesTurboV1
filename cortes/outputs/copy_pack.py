from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..gemini import generate_json
from ..parsing.timeparse import format_ts
from ..utils.fs import ensure_dir, write_json_atomic
from .metadata import now_iso


def _clean_text(value: Any, max_len: int = 500) -> str:
    text = str(value or "").strip()
    text = re.sub(r"\s+", " ", text)
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def _clip_text(meta: dict[str, Any]) -> tuple[str, str, str]:
    title = _clean_text(meta.get("title") or meta.get("source_title") or "Corte", 140)
    hook = _clean_text(meta.get("hook") or title, 220)
    context = _clean_text(meta.get("context") or "", 500)
    return title, hook, context


def _hashtags(meta: dict[str, Any]) -> list[str]:
    base = ["#cortes", "#podcast"]
    cat = str(meta.get("category") or "").lower()
    if cat == "short":
        base = ["#shorts", "#cortes", "#podcast"]
    title = str(meta.get("title") or "")
    words = re.findall(r"[A-Za-zÀ-ÿ0-9]{4,}", title.lower())
    stop = {"para", "com", "uma", "uns", "umas", "dos", "das", "por", "isso", "essa", "esse", "este", "esta", "como", "mais", "menos", "muito", "sobre", "quando", "depois", "antes", "porque", "dele", "dela", "eles", "elas", "voce", "você", "num", "numa", "nos", "nas", "que", "aqui", "ali", "ainda"}
    extra: list[str] = []
    for w in words:
        if w in stop:
            continue
        tag = "#" + re.sub(r"[^a-z0-9à-ÿ]", "", w)
        if tag not in base and tag not in extra and len(tag) > 2:
            extra.append(tag)
        if len(extra) >= 4:
            break
    return (base + extra)[:8]


def _youtube_url_at(url: str, start_sec: float | int | None) -> str:
    url = str(url or "").strip()
    if not url:
        return ""
    try:
        sec = max(0, int(float(start_sec or 0)))
    except Exception:
        sec = 0
    if sec <= 0:
        return url
    # Works for youtu.be and youtube watch URLs in most cases.
    sep = "&" if "?" in url else "?"
    if "t=" in url:
        return url
    return f"{url}{sep}t={sec}s"


def build_youtube_copy(meta: dict[str, Any]) -> dict[str, Any]:
    title, hook, context = _clip_text(meta)
    category = str(meta.get("category") or "clip").lower()
    source_title = _clean_text(meta.get("source_title") or "", 180)
    channel = _clean_text(meta.get("channel") or "", 120)
    video_url = str(meta.get("video_url") or "").strip()
    start_sec = meta.get("start_sec")
    end_sec = meta.get("end_sec")
    start = str(meta.get("start") or format_ts(float(start_sec or 0)))
    end = str(meta.get("end") or format_ts(float(end_sec or 0)))
    duration = float(meta.get("duration_sec") or max(0.0, float(end_sec or 0) - float(start_sec or 0)))
    moment_url = _youtube_url_at(video_url, start_sec)

    suffix = " #shorts" if category == "short" else ""
    base_title = title.rstrip(" .!-")
    variants = [
        _clean_text(base_title + suffix, 100),
        _clean_text(hook + suffix, 100),
        _clean_text(f"{base_title} | Corte{suffix}", 100),
    ]
    # Dedupe while preserving order
    seen: set[str] = set()
    title_variants: list[str] = []
    for v in variants:
        k = v.lower().strip()
        if not v or k in seen:
            continue
        seen.add(k)
        title_variants.append(v)
    if not title_variants:
        title_variants = [_clean_text(base_title or "Corte", 100)]

    chosen_title = title_variants[0]
    hashtags = _hashtags(meta)
    hashtags_line = " ".join(hashtags)

    lines: list[str] = []
    lines.append(hook or base_title)
    lines.append("")
    if context:
        lines.append("Contexto:")
        lines.append(context)
        lines.append("")
    lines.append("Momento no vídeo original:")
    lines.append(f"- {start} → {end} ({duration:.1f}s)")
    if moment_url:
        lines.append(f"- Link direto: {moment_url}")
    elif video_url:
        lines.append(f"- Vídeo: {video_url}")
    lines.append("")
    lines.append("Capítulo:")
    lines.append(f"0:00 {base_title}")
    lines.append("")
    if source_title or channel:
        src = source_title
        if channel and channel.lower() not in src.lower():
            src = f"{src} ({channel})" if src else channel
        lines.append(f"Fonte: {src}")
    if video_url:
        lines.append(f"Vídeo completo: {video_url}")
    lines.append("")
    lines.append("CTA:")
    lines.append("Se esse corte foi útil, inscreva-se no canal e compartilhe com alguém que precisa ver isso.")
    lines.append("")
    lines.append(hashtags_line)

    description = "\n".join(lines).strip() + "\n"

    return {
        "title": chosen_title,
        "title_variants": title_variants,
        "description": description,
        "hashtags": hashtags,
        "source": "local",
        "generated_at": now_iso(),
    }


def load_youtube_copy(meta: dict[str, Any]) -> dict[str, Any] | None:
    y = meta.get("youtube")
    if isinstance(y, dict) and (y.get("title") or y.get("description")):
        return y
    # legacy aliases
    title = str(meta.get("youtube_title") or "").strip()
    desc = str(meta.get("youtube_description") or "").strip()
    if title or desc:
        return {"title": title, "description": desc, "title_variants": [title] if title else [], "source": "local"}
    return None


def save_youtube_copy_to_metadata_file(metadata_path: Path, youtube_copy: dict[str, Any]) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    if metadata_path.exists():
        try:
            meta = json.loads(metadata_path.read_text(encoding="utf-8"))
        except Exception:
            meta = {}
    meta["youtube"] = youtube_copy
    meta["youtube_title"] = youtube_copy.get("title", "")
    meta["youtube_description"] = youtube_copy.get("description", "")
    ensure_dir(metadata_path.parent)
    write_json_atomic(metadata_path, meta)
    # also refresh metadata.txt lightly by appending? easier to leave txt as-is; json is source of truth.
    return meta


def _ensure_description_requirements(description: str, meta: dict[str, Any], hashtags: list[str]) -> str:
    text = str(description or "").strip()
    category = str(meta.get("category") or "").strip().lower()
    video_url = str(meta.get("video_url") or "").strip()
    start = str(meta.get("start") or "").strip()
    start_sec = meta.get("start_sec")
    moment_url = _youtube_url_at(video_url, start_sec)
    low = text.lower()

    extras: list[str] = []
    if start and start.lower() not in low and (not moment_url or moment_url.lower() not in low):
        extras.append(f"Momento no vídeo original: {start} → {str(meta.get('end') or '').strip()}")
    if video_url and video_url not in text:
        extras.append(f"Vídeo completo: {video_url}")
    if moment_url and moment_url not in text:
        extras.append(f"Link direto no momento: {moment_url}")
    if not any(tok in low for tok in ("inscreva", "se inscreve", "deixe o like", "curta", "compartilhe", "comenta")):
        extras.append("Se esse corte te prendeu, se inscreva no canal e compartilhe com alguém que precisa ver isso.")
    if category == "short" and "#shorts" not in low:
        tags = ["#shorts"] + [h for h in hashtags if h.lower() != "#shorts"]
        extras.append(" ".join(tags[:8]))
    elif "#" not in text:
        extras.append(" ".join(hashtags[:8]))

    if extras:
        if text:
            text += "\n\n" + "\n".join(extras)
        else:
            text = "\n".join(extras)
    return text


def improve_with_gemini(
    youtube_copy: dict[str, Any],
    meta: dict[str, Any],
    *,
    model: str | None = None,
    fallbacks: list[str] | str | None = None,
) -> dict[str, Any]:
    title = _clean_text(meta.get("title") or "", 160)
    hook = _clean_text(meta.get("hook") or "", 220)
    context = _clean_text(meta.get("context") or "", 700)
    category = str(meta.get("category") or "clip")
    source_title = _clean_text(meta.get("source_title") or "", 180)
    channel = _clean_text(meta.get("channel") or "", 120)
    video_url = str(meta.get("video_url") or "").strip()
    start = str(meta.get("start") or "")
    end = str(meta.get("end") or "")
    duration = meta.get("duration_sec")
    moment_url = _youtube_url_at(video_url, meta.get("start_sec"))
    hashtags = youtube_copy.get("hashtags") or _hashtags(meta)
    hashtags_line = " ".join(hashtags[:8])
    is_short = category.strip().lower() == "short"

    prompt = f"""Você é um especialista em copy para YouTube em PT-BR, focado em alto CTR sem enganar o espectador.
Gere/atualize o TÍTULO e a DESCRIÇÃO prontos para publicar de um corte de podcast.

Objetivo:
- Escreva em português do Brasil impecável, com acentuação, cedilha e pontuação corretas. NUNCA remova acentos gráficos (ex.: "inteligência", "vídeo", "você", "água", "últimos").
- Não invente números, valores, percentuais, nomes ou adjetivos quantitativos (ex.: "bilionário", "milhões") que não apareçam explicitamente nos dados do corte.
- Título clickbait HONESTO e de alto CTR: desperte curiosidade, tensão ou benefício claro em poucas palavras, mas entregue exatamente o que o corte contém. Nada de promessas falsas, sensacionalismo vazio ou fatos inventados.
- Título em português do Brasil, até 100 caracteres (ideal 45–75), sem aspas, sem emojis, sem "corte" no fim. Se for short, pode ser ainda mais direto e magnético.
- Gere 3 variações fortes de título além do principal (podem ser mais curiosas, mas sempre fiéis ao conteúdo).
- Descrição pronta para colar no YouTube, bem espaçada e legível, contendo OBRIGATORIAMENTE:
  1) Gancho de abertura (1–2 linhas) + contexto curto do trecho (sem inventar dados).
  2) Timestamp do momento no vídeo original: {start} → {end} ({duration if duration is not None else ''}s), e o link direto no momento: {moment_url or video_url}.
  3) Link da fonte/vídeo completo: {video_url}
  4) Nome do vídeo fonte e canal: {source_title} ({channel})
  5) CTA natural para inscrição, like e compartilhar/comentar.
  6) Hashtags relevantes ao tema (5–8), começando por #shorts se este corte for short.
- Se a categoria for short, inclua obrigatoriamente #shorts na descrição (inclusive na linha de hashtags).
- Não use markdown, não use blocos de código, não use emojis exagerados.
- Responda SOMENTE com um objeto JSON válido, sem texto fora do JSON, neste formato exato:
{{"title":"...","title_variants":["...","...","..."],"description":"..."}}
Use \\n para quebras de linha dentro da descrição.

Dados do corte:
- Categoria: {category}
- Título atual: {title}
- Hook/gancho falado: {hook}
- Contexto: {context}
- Vídeo fonte: {source_title}
- Canal: {channel}
- URL: {video_url}
- Momento original: {start} -> {end}
- Link com timestamp: {moment_url}
- Hashtags sugeridas: {hashtags_line}

Rascunho atual (use como base, melhore):
Título: {youtube_copy.get('title','')}
Descrição:
{youtube_copy.get('description','')}
"""

    result = generate_json(
        prompt,
        primary_model=model,
        fallbacks=fallbacks,
        temperature=0.8,
        max_output_tokens=4096,
    )
    data = result.data if isinstance(result.data, dict) else {}

    title_out = _clean_text(data.get("title") or youtube_copy.get("title") or title, 100)
    title_out = title_out.strip().strip('"').strip("'").strip()
    variants = data.get("title_variants") or []
    if not isinstance(variants, list):
        variants = []
    clean_variants: list[str] = []
    for v in [title_out] + variants:
        vv = _clean_text(v, 100).strip().strip('"').strip("'").strip()
        if vv and vv.lower() not in {x.lower() for x in clean_variants}:
            clean_variants.append(vv)
    if is_short and clean_variants and "#shorts" not in clean_variants[0].lower() and len(clean_variants[0]) <= 92:
        # Shorts are discovered by title/description/hashtags; keep #shorts in description (mandatory) and optionally title.
        pass

    description = str(data.get("description") or "").strip()
    if not description:
        description = str(youtube_copy.get("description") or "").strip()
    description = _ensure_description_requirements(description, meta, hashtags)
    if not description.endswith("\n"):
        description += "\n"

    return {
        "title": title_out,
        "title_variants": clean_variants[:5],
        "description": description,
        "hashtags": hashtags,
        "source": "gemini",
        "generated_at": now_iso(),
        "model": result.model,
        "fallback_attempts": [
            {"model": a.get("model", ""), "ok": bool(a.get("ok")), "error": a.get("error", "")}
            for a in result.attempts
        ],
    }


def youtube_manifest_summary(youtube_copy: dict[str, Any]) -> dict[str, Any]:
    """Resumo compacto para salvar no manifest.json (mantém compatibilidade com o servidor)."""
    return {
        "title": youtube_copy.get("title", ""),
        "description": youtube_copy.get("description", ""),
        "title_variants": youtube_copy.get("title_variants", []),
        "hashtags": youtube_copy.get("hashtags", []),
        "source": youtube_copy.get("source", "gemini"),
        "model": youtube_copy.get("model", ""),
        "generated_at": youtube_copy.get("generated_at", ""),
    }

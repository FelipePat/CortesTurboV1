from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .config import RenderConfig
from .models import VideoJob
from .pipeline.queue import run_queue
from .pipeline.runner import JobError, run_job
from .utils.deps import check_all
from .utils.engines import ensure_managed_path


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cortes", description="Automação de cortes YouTube (longos 16:9 + shorts 9:16) a partir de resposta do Gemini.")
    p.add_argument("--version", action="version", version=f"cortes {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("check", help="Verifica dependências locais (ffmpeg, ffprobe, yt-dlp)")

    def add_common_render_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--margin-before", type=float, default=1.5, help="Segundos antes do in?cio (default: 1.5)")
        sp.add_argument("--margin-after", type=float, default=2.5, help="Segundos depois do fim (default: 2.5)")
        sp.add_argument("--mode", choices=["accurate", "fast"], default="accurate", help="accurate=re-encode preciso (default), fast=stream copy")
        sp.add_argument("--profile", choices=["quality", "balanced", "turbo", "custom"], default="quality", help="Perfil de render: quality (padr?o), balanced, turbo (mais r?pido), custom")
        sp.add_argument("--auto-hw", action="store_true", help="Usa encoder de hardware automaticamente quando dispon?vel (nvenc/qsv/amf)")
        sp.add_argument("--short-crop", choices=["center", "left", "right", "custom", "smart"], default="center", help="Enquadramento do short 9:16 (smart=foco em falante/rosto)")
        sp.add_argument("--crop-x", type=float, default=0.5, help="Posi??o horizontal do crop custom (0.0=esq, 1.0=dir)")
        sp.add_argument("--short-layout", choices=["fill", "split_top"], default="fill", help="Layout do short 9:16: fill (padrão) ou split_top (vídeo em cima)")
        sp.add_argument("--short-layout-bottom", choices=["blur", "broll", "title", "solid"], default="blur", help="Conteúdo inferior no split_top: blur|broll|title|solid")
        sp.add_argument("--broll-dir", default="assets/broll", help="Pasta de b-roll (relativa ao DATA_DIR quando relativo)")
        sp.add_argument("--short-title", default="", help="Texto do título (bottom=title). Vazio usa o título do corte")
        sp.add_argument("--short-title-font", default="Arial", help="Fonte do título (nome ou caminho .ttf/.otf)")
        sp.add_argument("--short-title-fontsize", type=int, default=72, help="Tamanho da fonte do título (default: 72)")
        sp.add_argument("--short-bottom-color", default="black", help="Cor do fundo inferior (solid/title): nome ou #RRGGBB")
        sp.add_argument("--video-encoder", default=None, help="Encoder de v?deo (ex.: libx264, h264_nvenc). Se omitido, usa o perfil")
        sp.add_argument("--video-preset", default=None, help="Preset do encoder. Se omitido, usa o perfil")
        sp.add_argument("--video-crf", type=int, default=None, help="CRF/CQ de qualidade. Se omitido, usa o perfil")
        sp.add_argument("--only-longs", action="store_true", help="Processa apenas cortes longos")
        sp.add_argument("--only-shorts", action="store_true", help="Processa apenas shorts")
        sp.add_argument("--output", default=None, help="Pasta base de saída (default: Documentos\\CortesTURBO\\output)")
        sp.add_argument("--no-thumbs", action="store_true", help="N?o gerar thumbnail/prompt automaticamente")
        sp.add_argument("--thumb-candidates", type=int, default=3, help="Quantidade de frames candidatos por corte (default: 3)")
        sp.add_argument("--thumb-offset", type=float, default=1.0, help="Offset inicial (s) dentro do clip para o 1? frame (default: 1.0)")
        sp.add_argument("--thumb-step", type=float, default=2.0, help="Intervalo (s) entre candidatos de frame (default: 2.0)")
        # v0.1
        sp.add_argument("--smart-crop", action="store_true", help="Ativa enquadramento din?mico (foco em rosto/falante) nos Shorts")
        sp.add_argument("--no-smart-crop", action="store_true", help="Desativa smart crop")
        sp.add_argument("--bgm", default="", help="M?sica de fundo: 'random', nome do arquivo em assets/musicas, ou vazio para desligar")
        sp.add_argument("--no-bgm", action="store_true", help="Desativa m?sica de fundo")
        sp.add_argument("--bgm-dir", default="assets/musicas", help="Pasta de m?sicas livres (default: assets/musicas)")
        sp.add_argument("--bgm-volume-db", type=float, default=-20.0, help="Volume base da m?sica em dB (default: -20)")
        sp.add_argument("--subs", action="store_true", help="Ativa legendas karaok? (faster-whisper local)")
        sp.add_argument("--no-subs", action="store_true", help="Desativa legendas")
        sp.add_argument("--subs-model", default="auto", help="Modelo whisper: auto|small|medium (default: auto)")

        sp.add_argument("--delete-source", action=argparse.BooleanOptionalAction, default=True, help="Ap?s concluir com sucesso, apaga a fonte baixada em output/<job>/source/ (default: ligado). NUNCA apaga --source-file local externo.")

    sp_parse = sub.add_parser("parse", help="Faz dry-run do parsing do texto Gemini e gera parsed_clips.json")
    sp_parse.add_argument("--url", default="", help="URL do vídeo do YouTube")
    sp_parse.add_argument("--gemini", required=True, help="Arquivo .txt com a resposta do Gemini")
    sp_parse.add_argument("--source-file", default="", help="Arquivo de vídeo local (opcional)")
    sp_parse.add_argument("--out", default="", help="Caminho opcional para salvar JSON parseado")
    add_common_render_args(sp_parse)

    sp_run = sub.add_parser("run", help="Processa um vídeo (download + cortes)")
    sp_run.add_argument("--url", default="", help="URL do vídeo do YouTube")
    sp_run.add_argument("--gemini", required=True, help="Arquivo .txt com a resposta do Gemini")
    sp_run.add_argument("--source-file", default="", help="Usa vídeo local em vez de baixar")
    sp_run.add_argument("--dry-run", action="store_true", help="Não renderiza; só valida/mostra o plano")
    sp_run.add_argument("--force", action="store_true", help="Refaz clipes mesmo se já concluídos")
    sp_run.add_argument("--verbose", action="store_true", help="Log detalhado")
    add_common_render_args(sp_run)

    sp_batch = sub.add_parser("batch", help="Processa uma fila JSON de jobs")
    sp_batch.add_argument("--queue", required=True, help="Arquivo JSON da fila")
    sp_batch.add_argument("--dry-run", action="store_true", help="Não renderiza")
    sp_batch.add_argument("--force", action="store_true", help="Refaz clipes concluídos")
    sp_batch.add_argument("--verbose", action="store_true", help="Log detalhado")
    add_common_render_args(sp_batch)

    sp_resume = sub.add_parser("resume", help="Retoma um job existente pelo manifest.json")
    sp_resume.add_argument("--manifest", required=True, help="Caminho para manifest.json")
    sp_resume.add_argument("--only", default="", help="IDs de clipes (separados por v?rgula), ex.: S001,L002")
    sp_resume.add_argument("--retry-failed", action="store_true", help="Tenta novamente apenas/ inclusive falhos")
    sp_resume.add_argument("--force", action="store_true", help="Refaz tudo")
    sp_resume.add_argument("--verbose", action="store_true", help="Log detalhado")
    # v0.1 overrides
    sp_resume.add_argument("--profile", choices=["quality", "balanced", "turbo", "custom"], default=None, help="Perfil de render para esta retomada")
    sp_resume.add_argument("--auto-hw", action="store_true", help="Auto-detecta encoder de hardware")
    sp_resume.add_argument("--short-crop", choices=["center", "left", "right", "custom", "smart"], default=None)
    sp_resume.add_argument("--crop-x", type=float, default=None)
    sp_resume.add_argument("--short-layout", choices=["fill", "split_top"], default=None)
    sp_resume.add_argument("--short-layout-bottom", choices=["blur", "broll", "title", "solid"], default=None)
    sp_resume.add_argument("--broll-dir", default=None)
    sp_resume.add_argument("--short-title", default=None)
    sp_resume.add_argument("--short-title-font", default=None)
    sp_resume.add_argument("--short-title-fontsize", type=int, default=None)
    sp_resume.add_argument("--short-bottom-color", default=None)
    sp_resume.add_argument("--smart-crop", action="store_true")
    sp_resume.add_argument("--no-smart-crop", action="store_true")
    sp_resume.add_argument("--bgm", default="")
    sp_resume.add_argument("--no-bgm", action="store_true")
    sp_resume.add_argument("--bgm-dir", default=None, help="Sobrescreve a pasta de músicas do manifest (default: preserva)")
    sp_resume.add_argument("--bgm-volume-db", type=float, default=None, help="Sobrescreve o volume da música em dB (default: preserva)")
    sp_resume.add_argument("--subs", action="store_true")
    sp_resume.add_argument("--no-subs", action="store_true")
    sp_resume.add_argument("--subs-model", default=None, help="Sobrescreve o modelo de legenda (default: preserva)")
    sp_resume.add_argument("--no-thumbs", action="store_true")

    sp_resume.add_argument("--delete-source", action=argparse.BooleanOptionalAction, default=None, help="Sobrescreve a limpeza da fonte baixada (default: preserva o manifest)")

    sp_thumbs = sub.add_parser("thumbs", help="Gera/rega thumbnails e prompts para clipes já renderizados")
    sp_thumbs.add_argument("--manifest", required=True, help="Caminho para manifest.json")
    sp_thumbs.add_argument("--only", default="", help="IDs de clipes (separados por vírgula), ex.: S001,L002")
    sp_thumbs.add_argument("--force", action="store_true", help="Regera mesmo se já existir")
    sp_thumbs.add_argument("--thumb-candidates", type=int, default=3, help="Quantidade de frames candidatos por corte (default: 3)")
    sp_thumbs.add_argument("--thumb-offset", type=float, default=1.0, help="Offset inicial (s) dentro do clip (default: 1.0)")
    sp_thumbs.add_argument("--thumb-step", type=float, default=2.0, help="Intervalo (s) entre candidatos (default: 2.0)")
    sp_thumbs.add_argument("--verbose", action="store_true", help="Log detalhado")

    sp_enrich = sub.add_parser("enrich", help="Gera/atualiza copy YouTube via Gemini API para clipes de um manifest (thumbnails continuam manuais)")
    sp_enrich.add_argument("--manifest", required=True, help="Caminho para manifest.json")
    sp_enrich.add_argument("--only", default="", help="IDs de clipes (separados por vírgula), ex.: S001,L002")
    sp_enrich.add_argument("--no-copy", action="store_true", help="Não gera/atualiza título e descrição YouTube")
    sp_enrich.add_argument("--reuse-copy", action="store_true", help="Reaproveita copy existente em metadata.json sem chamar o Gemini")
    sp_enrich.add_argument("--text-model", default="", help="Modelo Gemini de texto principal (default: GEMINI_MODEL/GEMINI_TEXT_MODEL ou gemini-3-flash-preview)")
    sp_enrich.add_argument("--text-fallbacks", default="", help="Modelos de texto de fallback separados por vírgula")
    sp_enrich.add_argument("--verbose", action="store_true", help="Log detalhado")

    return p


def _config_from_args(args: argparse.Namespace) -> RenderConfig:
    from .config import apply_render_profile

    cfg = RenderConfig()
    profile = str(getattr(args, "profile", cfg.profile) or cfg.profile)
    auto_hw = bool(getattr(args, "auto_hw", False))
    apply_render_profile(cfg, profile, auto_hw=auto_hw)

    if hasattr(args, "margin_before"):
        cfg.margin_before = float(args.margin_before)
    if hasattr(args, "margin_after"):
        cfg.margin_after = float(args.margin_after)
    if hasattr(args, "mode"):
        cfg.mode = str(args.mode)
    if hasattr(args, "short_crop"):
        cfg.short_crop = str(args.short_crop)
    if hasattr(args, "crop_x"):
        cfg.short_crop_x = float(args.crop_x)
    if hasattr(args, "short_layout") and getattr(args, "short_layout", None) is not None:
        cfg.short_layout = str(args.short_layout)
    if hasattr(args, "short_layout_bottom") and getattr(args, "short_layout_bottom", None) is not None:
        cfg.short_layout_bottom = str(args.short_layout_bottom)
    if hasattr(args, "broll_dir") and getattr(args, "broll_dir", None) is not None:
        cfg.short_broll_dir = str(args.broll_dir)
    if hasattr(args, "short_title") and getattr(args, "short_title", None) is not None:
        cfg.short_title_text = str(args.short_title)
    if hasattr(args, "short_title_font") and getattr(args, "short_title_font", None) is not None:
        cfg.short_title_font = str(args.short_title_font)
    if hasattr(args, "short_title_fontsize") and getattr(args, "short_title_fontsize", None) is not None:
        v = int(args.short_title_fontsize)
        if v < 24 or v > 120:
            raise ValueError("--short-title-fontsize deve estar entre 24 e 120.")
        cfg.short_title_fontsize = v
    if hasattr(args, "short_bottom_color") and getattr(args, "short_bottom_color", None) is not None:
        cfg.short_bottom_color = str(args.short_bottom_color)
    # Explicit encoder args override profile.
    if getattr(args, "video_encoder", None):
        cfg.video_encoder = str(args.video_encoder)
        cfg.profile = "custom"
    if getattr(args, "video_preset", None):
        cfg.video_preset = str(args.video_preset)
        cfg.profile = "custom"
    if getattr(args, "video_crf", None) is not None:
        cfg.video_crf = int(args.video_crf)
        cfg.profile = "custom"
    if hasattr(args, "no_thumbs"):
        cfg.thumbnails_enabled = not bool(args.no_thumbs)

    delete_source = getattr(args, "delete_source", None)
    if delete_source is not None:
        cfg.delete_source_after_done = bool(delete_source)
    if hasattr(args, "thumb_candidates"):
        cfg.thumb_candidates = max(1, int(args.thumb_candidates))
    if hasattr(args, "thumb_offset"):
        cfg.thumb_offset_sec = float(args.thumb_offset)
    if hasattr(args, "thumb_step"):
        cfg.thumb_step_sec = float(args.thumb_step)

    # v0.1
    if getattr(args, "smart_crop", False) or str(getattr(args, "short_crop", "")) == "smart":
        cfg.smart_crop_enabled = True
        cfg.short_crop = "smart"
    if getattr(args, "no_smart_crop", False):
        cfg.smart_crop_enabled = False
        if cfg.short_crop == "smart":
            cfg.short_crop = "center"

    bgm = str(getattr(args, "bgm", "") or "").strip()
    if bgm:
        if bgm.lower() in {"off", "none", "disabled", "false", "0"}:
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
    if getattr(args, "no_bgm", False):
        cfg.bgm_enabled = False
    if hasattr(args, "bgm_dir"):
        cfg.bgm_dir = str(getattr(args, "bgm_dir") or cfg.bgm_dir)
    if hasattr(args, "bgm_volume_db"):
        cfg.bgm_volume_db = float(getattr(args, "bgm_volume_db"))

    if getattr(args, "subs", False):
        cfg.subs_enabled = True
    if getattr(args, "no_subs", False):
        cfg.subs_enabled = False
    if hasattr(args, "subs_model"):
        cfg.subs_model = str(getattr(args, "subs_model") or "auto")
    return cfg


def _only_from_args(args: argparse.Namespace) -> str:
    only_longs = bool(getattr(args, "only_longs", False))
    only_shorts = bool(getattr(args, "only_shorts", False))
    if only_longs and only_shorts:
        return "all"
    if only_longs:
        return "long"
    if only_shorts:
        return "short"
    return "all"


def cmd_check() -> int:
    from .utils.deps import check_optional
    statuses = check_all()
    optional = check_optional()
    print("Depend?ncias (obrigat?rias):")
    ok = True
    for s in statuses:
        mark = "OK" if s.ok else "FALTA"
        loc = s.path or "-"
        ver = s.version or s.error
        print(f"- [{mark}] {s.name}: {loc}")
        if ver:
            print(f"       {ver}")
        if not s.ok:
            ok = False
    print("\nDepend?ncias (motores opcionais):")
    for s in optional:
        mark = "OK" if s.ok else "OFF"
        loc = s.path or "-"
        ver = s.version or s.error
        print(f"- [{mark}] {s.name}: {loc}")
        if ver:
            print(f"       {ver}")
    if not ok:
        print("\nDica: instale ffmpeg/ffprobe e yt-dlp e garanta que estejam no PATH.")
        print("Ex.: pip install -r requirements.txt (para yt-dlp via Python)")
        return 1
    print("\nTudo pronto (obrigat?rios).")
    return 0


def _output_base(args: argparse.Namespace) -> Path:
    from .paths import get_paths

    raw = getattr(args, "output", None)
    if raw:
        return Path(raw).expanduser()
    return get_paths().output_dir


def cmd_parse(args: argparse.Namespace) -> int:
    cfg = _config_from_args(args)
    job = VideoJob(url=args.url, gemini_path=args.gemini, source_file=args.source_file, only=_only_from_args(args))
    try:
        res = run_job(job, output_base=_output_base(args), config=cfg, dry_run=True, force=False, verbose=False)
    except JobError as e:
        print(f"Erro: {e}", file=sys.stderr)
        return 2
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"JSON salvo em: {out}")
    return 0 if not res.get("errors") else 1


def cmd_run(args: argparse.Namespace) -> int:
    cfg = _config_from_args(args)
    job = VideoJob(url=args.url, gemini_path=args.gemini, source_file=args.source_file, only=_only_from_args(args))
    try:
        res = run_job(job, output_base=_output_base(args), config=cfg, dry_run=bool(args.dry_run), force=bool(args.force), verbose=bool(args.verbose))
    except JobError as e:
        print(f"Erro: {e}", file=sys.stderr)
        return 2
    if args.dry_run:
        return 0 if not res.get("errors") else 1
    print("\nResumo:")
    print(json.dumps({k: res.get(k) for k in ["layout", "manifest", "summary_csv", "processed", "skipped", "failed", "total"]}, ensure_ascii=False, indent=2))
    return 0 if int(res.get("failed", 0)) == 0 else 1


def cmd_batch(args: argparse.Namespace) -> int:
    cfg = _config_from_args(args)
    res = run_queue(Path(args.queue), output_base=_output_base(args), default_config=cfg, dry_run=bool(args.dry_run), force=bool(args.force), verbose=bool(args.verbose))
    print("\nResumo da fila:")
    print(json.dumps({"total_jobs": res["total_jobs"], "failed_jobs": res["failed_jobs"]}, ensure_ascii=False, indent=2))
    return 0 if int(res.get("failed_jobs", 0)) == 0 else 1


def cmd_resume(args: argparse.Namespace) -> int:
    manifest_path = Path(args.manifest)
    if not manifest_path.exists():
        print(f"Manifest não encontrado: {manifest_path}", file=sys.stderr)
        return 2
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    video = data.get("video", {}) or {}
    cfg_dict = data.get("config", {}) or {}
    cfg = RenderConfig()
    for k, v in cfg_dict.items():
        if hasattr(cfg, k):
            setattr(cfg, k, v)
    # apply CLI overrides
    if getattr(args, "profile", None):
        from .config import apply_render_profile
        apply_render_profile(cfg, str(args.profile), auto_hw=bool(getattr(args, "auto_hw", False)))
    elif bool(getattr(args, "auto_hw", False)):
        from .config import apply_render_profile
        apply_render_profile(cfg, cfg.profile, auto_hw=True)
    if getattr(args, "short_crop", None):
        cfg.short_crop = str(args.short_crop)
        cfg.smart_crop_enabled = cfg.short_crop == "smart"
    if getattr(args, "crop_x", None) is not None:
        cfg.short_crop_x = float(args.crop_x)
    if getattr(args, "short_layout", None):
        cfg.short_layout = str(args.short_layout)
    if getattr(args, "short_layout_bottom", None):
        cfg.short_layout_bottom = str(args.short_layout_bottom)
    if getattr(args, "broll_dir", None):
        cfg.short_broll_dir = str(args.broll_dir)
    if getattr(args, "short_title", None) is not None:
        cfg.short_title_text = str(args.short_title)
    if getattr(args, "short_title_font", None):
        cfg.short_title_font = str(args.short_title_font)
    if getattr(args, "short_title_fontsize", None) is not None:
        v = int(args.short_title_fontsize)
        if v < 24 or v > 120:
            raise ValueError("--short-title-fontsize deve estar entre 24 e 120.")
        cfg.short_title_fontsize = v
    if getattr(args, "short_bottom_color", None):
        cfg.short_bottom_color = str(args.short_bottom_color)
    if getattr(args, "smart_crop", False):
        cfg.smart_crop_enabled = True
        cfg.short_crop = "smart"
    if getattr(args, "no_smart_crop", False):
        cfg.smart_crop_enabled = False
        if cfg.short_crop == "smart":
            cfg.short_crop = "center"
    bgm = str(getattr(args, "bgm", "") or "").strip()
    if bgm:
        if bgm.lower() in {"off", "none", "disabled", "false", "0"}:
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
    if getattr(args, "no_bgm", False):
        cfg.bgm_enabled = False
    if getattr(args, "bgm_dir", None):
        cfg.bgm_dir = str(args.bgm_dir)
    if getattr(args, "bgm_volume_db", None) is not None:
        cfg.bgm_volume_db = float(args.bgm_volume_db)
    if getattr(args, "subs", False):
        cfg.subs_enabled = True
    if getattr(args, "no_subs", False):
        cfg.subs_enabled = False
    if getattr(args, "subs_model", None):
        cfg.subs_model = str(args.subs_model)
    if getattr(args, "no_thumbs", False):
        cfg.thumbnails_enabled = False

    job = VideoJob(
        url=str(data.get("url") or video.get("webpage_url") or ""),
        gemini_path=str(data.get("gemini_path") or ""),
        source_file=str(data.get("source_file") or video.get("source_path") or ""),
        only="all",
    )
    # gemini raw fallback
    layout_root = manifest_path.parent
    gemini_raw = layout_root / "input" / "gemini_raw.txt"
    if (not job.gemini_path or not Path(job.gemini_path).exists()) and gemini_raw.exists():
        job.gemini_path = str(gemini_raw)

    only_ids = {s.strip() for s in str(args.only).split(",") if s.strip()} or None
    try:
        res = run_job(job, output_base=layout_root.parent, config=cfg, dry_run=False, force=bool(args.force), verbose=bool(args.verbose), only_ids=only_ids, retry_failed=bool(args.retry_failed), layout_root=layout_root)
    except JobError as e:
        print(f"Erro: {e}", file=sys.stderr)
        return 2
    print(json.dumps({k: res.get(k) for k in ["manifest", "processed", "skipped", "failed", "total"]}, ensure_ascii=False, indent=2))
    return 0 if int(res.get("failed", 0)) == 0 else 1


def cmd_thumbs(args: argparse.Namespace) -> int:
    from .media.thumbnails import prepare_thumbnail
    from .models import Clip
    from .outputs.metadata import write_clip_metadata
    from .utils.fs import read_json, write_json_atomic

    manifest_path = Path(args.manifest)
    if not manifest_path.exists():
        print(f"Manifest não encontrado: {manifest_path}", file=sys.stderr)
        return 2
    data = read_json(manifest_path)
    video = data.get("video", {}) or {}
    clips = data.get("clips", {}) or {}
    only_ids = {s.strip() for s in str(args.only).split(",") if s.strip()} or None

    cfg = RenderConfig()
    cfg.thumbnails_enabled = True
    cfg.thumb_candidates = max(1, int(args.thumb_candidates))
    cfg.thumb_offset_sec = float(args.thumb_offset)
    cfg.thumb_step_sec = float(args.thumb_step)

    ok_count = 0
    fail_count = 0
    skip_count = 0
    for clip_id, entry in clips.items():
        if only_ids and clip_id not in only_ids:
            continue
        output_path = Path(str(entry.get("output_path") or ""))
        if not output_path.exists():
            print(f"[SKIP] {clip_id}: clip.mp4 não encontrado")
            skip_count += 1
            continue
        clip_dir = output_path.parent
        thumb_path = clip_dir / "thumb_base.png"
        prompt_path = clip_dir / "thumb_prompt.txt"
        if not args.force and thumb_path.exists() and prompt_path.exists():
            print(f"[OK]   {clip_id}: thumbnail já existe")
            skip_count += 1
            continue

        # Build clip object from manifest entry + metadata if available
        meta_path = clip_dir / "metadata.json"
        meta = {}
        if meta_path.exists():
            try:
                meta = read_json(meta_path)
            except Exception:
                meta = {}
        start_raw = meta.get("start_sec", entry.get("start_sec"))
        end_raw = meta.get("end_sec", entry.get("end_sec"))
        if start_raw is None or end_raw is None or str(start_raw).strip() == "" or str(end_raw).strip() == "":
            print(f"[FAIL] {clip_id}: início/fim ausentes em metadata/manifest (não vou usar 0.0 silenciosamente)")
            fail_count += 1
            entry["thumbnail_status"] = "failed"
            entry["thumbnail"] = {"ok": False, "error": "start/end ausentes no metadata/manifest"}
            continue
        try:
            start_sec = float(start_raw)
            end_sec = float(end_raw)
        except Exception:
            print(f"[FAIL] {clip_id}: início/fim inválidos em metadata/manifest")
            fail_count += 1
            entry["thumbnail_status"] = "failed"
            entry["thumbnail"] = {"ok": False, "error": "start/end inválidos no metadata/manifest"}
            continue
        clip = Clip(
            id=clip_id,
            category=str(meta.get("category") or entry.get("category") or "unknown"),
            title=str(meta.get("title") or entry.get("title") or clip_id),
            start_sec=start_sec,
            end_sec=end_sec,
            hook=str(meta.get("hook") or ""),
            context=str(meta.get("context") or ""),
        )
        res = prepare_thumbnail(
            clip=clip,
            clip_video_path=output_path,
            clip_dir=clip_dir,
            config=cfg,
            video_title=str(video.get("title") or ""),
            url=str(data.get("url") or video.get("webpage_url") or ""),
        )
        if res.ok:
            if meta:
                meta["thumbnail"] = res.to_dict()
                write_clip_metadata(clip_dir, meta)
            entry["thumbnail"] = res.to_dict()
            entry["thumbnail_status"] = "done"
            print(f"[OK]   {clip_id}: {res.thumb_path} (método={res.method}, t={res.selected_time_sec}s)")
            ok_count += 1
        else:
            entry["thumbnail"] = {"ok": False, "error": res.error}
            entry["thumbnail_status"] = "failed"
            print(f"[FAIL] {clip_id}: {res.error}")
            fail_count += 1

    data["clips"] = clips
    data["updated_at"] = __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds")
    write_json_atomic(manifest_path, data)
    print(f"\nResumo thumbs: ok={ok_count} falhos={fail_count} pulados={skip_count}")
    return 0 if fail_count == 0 else 1


def cmd_enrich(args: argparse.Namespace) -> int:
    from .outputs.ai_enrich import enrich_manifest

    manifest_path = Path(args.manifest)
    if not manifest_path.exists():
        print(f"Manifest não encontrado: {manifest_path}", file=sys.stderr)
        return 2
    only_ids = {s.strip() for s in str(args.only or "").split(",") if s.strip()} or None
    try:
        res = enrich_manifest(
            manifest_path,
            only_ids=only_ids,
            do_copy=not bool(args.no_copy),
            reuse_copy=bool(args.reuse_copy),
            text_model=str(args.text_model or "").strip() or None,
            text_fallbacks=str(args.text_fallbacks or "").strip() or None,
            progress_cb=print,
        )
    except Exception as e:
        print(f"Erro: {e}", file=sys.stderr)
        return 2
    print("\nResumo Gemini enrich:")
    print(
        json.dumps(
            {
                "manifest": res.get("manifest", ""),
                "copy_ok": res.get("copy_ok", 0),
                "copy_failed": res.get("copy_failed", 0),
                "skipped": res.get("skipped", 0),
                "summary": res.get("summary", {}),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    failed = int(res.get("copy_failed", 0))
    return 0 if failed == 0 else 1


def main(argv: list[str] | None = None) -> int:
    ensure_managed_path()
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "check":
        return cmd_check()
    if args.command == "parse":
        return cmd_parse(args)
    if args.command == "run":
        return cmd_run(args)
    if args.command == "batch":
        return cmd_batch(args)
    if args.command == "resume":
        return cmd_resume(args)
    if args.command == "thumbs":
        return cmd_thumbs(args)
    if args.command == "enrich":
        return cmd_enrich(args)
    parser.print_help()
    return 2

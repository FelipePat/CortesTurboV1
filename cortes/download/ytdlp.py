from __future__ import annotations

import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from ..utils.engines import detect_js_runtime, yt_dlp_base_cmd
from ..utils.subprocessx import CmdResult, run_cmd


@dataclass(slots=True)
class DownloadResult:
    ok: bool
    source_path: Path | None
    info_path: Path | None
    info: dict
    error: str = ""
    command: list[str] | None = None
    warnings: list[str] | None = None


def _yt_dlp_base_cmd() -> list[str]:
    return yt_dlp_base_cmd()


def _js_runtime_args() -> tuple[list[str], list[str]]:
    runtime = detect_js_runtime()
    if runtime:
        # --remote-components ejs:github habilita o solver EJS exigido pelo YouTube
        # em versões recentes do yt-dlp (evita HTTP 403 por challenge JS não resolvido).
        return ["--js-runtimes", runtime, "--remote-components", "ejs:github"], []
    return [], [
        "Runtime JS para YouTube não detectado (node/deno/bun). "
        "O yt-dlp pode falhar em alguns vídeos; instale Node.js ou Deno."
    ]


def summarize_ytdlp_error(raw: str, *, runtime_missing: bool = False) -> str:
    text = (raw or "").strip()
    lower = text.lower()
    causes: list[str] = []
    if "no supported javascript runtime could be found" in lower or (
        "javascript runtime" in lower and "yt-dlp" not in lower.splitlines()[-1].lower() if lower else False
    ):
        causes.append("runtime JS ausente para o yt-dlp (instale Node.js ou Deno e tente novamente)")
    elif runtime_missing and ("http error 403" in lower or "403" in lower):
        causes.append("runtime JS ausente pode ter impedido a extração do YouTube (instale Node.js ou Deno)")
    if "http error 403" in lower or "403: forbidden" in lower:
        causes.append("YouTube retornou HTTP 403 (acesso bloqueado/temporário)")
    if "sign in to confirm" in lower or "confirm you" in lower and "bot" in lower:
        causes.append("YouTube exigiu verificação anti-bot")
    if "video unavailable" in lower:
        causes.append("vídeo indisponível")
    if "private video" in lower:
        causes.append("vídeo privado")
    if "unsupported url" in lower:
        causes.append("URL não suportada pelo yt-dlp")
    if not causes:
        # first meaningful line
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            if line.lower().startswith("warning:"):
                continue
            causes.append(line[:220])
            break
        if not causes:
            causes.append("falha desconhecida no download")

    summary = "Falha no download do YouTube: " + "; ".join(dict.fromkeys(causes)) + "."
    if text:
        summary += f"\nDetalhe técnico: {text[:4000]}"
    return summary


def get_video_info(url: str, *, timeout: int = 180) -> tuple[dict, CmdResult]:
    js_args, _warnings = _js_runtime_args()
    cmd = _yt_dlp_base_cmd() + ["--dump-single-json", "--no-playlist", *js_args, url]
    res = run_cmd(cmd, timeout=timeout)
    if not res.ok:
        return {}, res
    try:
        info = json.loads(res.stdout)
    except json.JSONDecodeError as e:
        # sometimes extra lines; try last json-like line
        info = {}
        for line in reversed(res.stdout.splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    info = json.loads(line)
                    break
                except json.JSONDecodeError:
                    continue
        if not info:
            raise ValueError(f"Falha ao parsear JSON do yt-dlp: {e}") from e
    return info, res


def download_source(url: str, source_dir: Path) -> DownloadResult:
    source_dir.mkdir(parents=True, exist_ok=True)
    out_tpl = str(source_dir / "%(id)s.%(ext)s")
    js_args, runtime_warnings = _js_runtime_args()
    cmd = _yt_dlp_base_cmd() + [
        "--no-playlist",
        "-f",
        "bv*+ba/best",
        "--merge-output-format",
        "mp4",
        *js_args,
        "-o",
        out_tpl,
        "--write-info-json",
        "--write-thumbnail",
        "--no-overwrites",
        "--retries",
        "5",
        "--fragment-retries",
        "5",
        "--print",
        "after_move:filepath",
        url,
    ]
    res = run_cmd(cmd, timeout=3600)
    if not res.ok:
        raw = (res.output or "yt-dlp falhou").strip()
        return DownloadResult(
            False,
            None,
            None,
            {},
            error=summarize_ytdlp_error(raw, runtime_missing=not js_args),
            command=cmd,
            warnings=runtime_warnings or None,
        )

    # Determine output file from printed filepath or by scanning dir
    source_path: Path | None = None
    for line in reversed((res.stdout or "").splitlines()):
        line = line.strip().strip('"')
        if not line:
            continue
        p = Path(line)
        if p.exists() and p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}:
            source_path = p
            break
    if source_path is None:
        candidates = [p for p in source_dir.iterdir() if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}]
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        if candidates:
            source_path = candidates[0]
    if source_path is None:
        return DownloadResult(False, None, None, {}, error="Download concluído mas arquivo de vídeo não localizado.", command=cmd)

    info_path = None
    # yt-dlp may name info json as <id>.info.json
    possible = list(source_dir.glob("*.info.json"))
    if possible:
        possible.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        info_path = possible[0]
    info: dict = {}
    if info_path and info_path.exists():
        try:
            info = json.loads(info_path.read_text(encoding="utf-8"))
        except Exception:
            info = {}
    return DownloadResult(True, source_path, info_path, info, command=cmd, warnings=runtime_warnings or None)

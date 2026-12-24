from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def download_whisper(model: str, models_dir: Path) -> dict:
    from faster_whisper.utils import download_model  # type: ignore

    models_dir.mkdir(parents=True, exist_ok=True)
    model_path = download_model(model, cache_dir=str(models_dir))
    return {"ok": True, "model": model, "path": str(model_path)}


def _cmd_download_whisper(args: argparse.Namespace) -> int:
    try:
        result = download_whisper(args.model, Path(args.models_dir))
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"ok": False, "model": args.model, "error": str(e)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cortes.bootstrap", description="Prepara motores locais do CortesTURBO.")
    sub = parser.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("download-whisper", help="Baixa um modelo Whisper para a pasta gerenciada")
    sp.add_argument("--model", default="small")
    sp.add_argument("--models-dir", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "download-whisper":
        return _cmd_download_whisper(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

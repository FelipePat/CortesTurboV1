from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cortes import __version__ as CORTES_VERSION  # noqa: E402
from launcher import __version__ as LAUNCHER_VERSION  # noqa: E402
from launcher.fsutil import (  # noqa: E402
    is_stable_version,
    normalize_version,
    sha256_file,
)
from launcher.updater import validate_manifest  # noqa: E402

DEFAULT_ASSET_BASE = "https://github.com/FelipePat/CortesTURBO/releases/download/v{version}"
DEFAULT_MANIFEST_URL = "https://github.com/FelipePat/CortesTURBO/releases/latest/download/update.json"
FIXED_ZIP_DATE = (2020, 1, 1, 0, 0, 0)
APP_ROOT_FILES = ("server.py",)
APP_ROOT_DIRS = ("cortes", "frontend")


class ReleaseBuildError(RuntimeError):
    pass


_EXCLUDED_DIRS = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".git",
    ".venv",
    "venv",
    "docs",
    "tests",
    "jobs",
    "build",
    "dist",
}
_EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".pyd", ".log", ".tmp", ".md", ".bak", ".part"}


def _included(rel: Path) -> bool:
    name = rel.name
    if any(part in _EXCLUDED_DIRS for part in rel.parts):
        return False
    if name == ".env" or name.startswith(".env."):
        return False
    if name in {".DS_Store", "Thumbs.db"}:
        return False
    if rel.suffix.lower() in _EXCLUDED_SUFFIXES:
        return False
    return True


def collect_app_files(root: Path | None = None) -> list[Path]:
    root = (root or ROOT).resolve()
    files: list[Path] = []
    for name in APP_ROOT_FILES:
        path = root / name
        if not path.is_file():
            raise ReleaseBuildError(f"Arquivo obrigatório ausente: {path}")
        files.append(path)
    for dirname in APP_ROOT_DIRS:
        base = root / dirname
        if not base.is_dir():
            raise ReleaseBuildError(f"Diretório obrigatório ausente: {base}")
        for path in sorted(base.rglob("*")):
            if path.is_file() and _included(path.relative_to(root)):
                files.append(path)
    required = {
        "server.py",
        "cortes/__init__.py",
        "cortes/bootstrap.py",
        "frontend/index.html",
    }
    present = {p.relative_to(root).as_posix() for p in files}
    missing = sorted(required - present)
    if missing:
        raise ReleaseBuildError(f"Arquivos obrigatórios ausentes no app.zip: {', '.join(missing)}")
    return files


def write_app_zip(zip_path: Path, root: Path | None = None) -> dict[str, Any]:
    root = (root or ROOT).resolve()
    zip_path = zip_path.resolve()
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    files = collect_app_files(root)
    tmp = zip_path.with_name(zip_path.name + ".tmp")
    if tmp.exists():
        tmp.unlink()
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in files:
            rel = path.relative_to(root).as_posix()
            info = zipfile.ZipInfo(rel, date_time=FIXED_ZIP_DATE)
            info.external_attr = 0o100644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            with path.open("rb") as src, zf.open(info, "w", force_zip64=True) as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
    os.replace(tmp, zip_path)
    return {
        "path": zip_path,
        "sha256": sha256_file(zip_path),
        "size": zip_path.stat().st_size,
        "files": [p.relative_to(root).as_posix() for p in files],
    }


def _normalize_engine(spec: dict[str, Any], name: str) -> dict[str, Any]:
    if not isinstance(spec, dict):
        raise ReleaseBuildError(f"engine_sources.json sem motor '{name}'.")
    url = str(spec.get("url") or "").strip()
    sha = str(spec.get("sha256") or "").strip().lower()
    version = str(spec.get("version") or "").strip()
    if not url or len(sha) != 64 or not version:
        raise ReleaseBuildError(f"Motor '{name}' inválido em engine_sources.json (url/sha256/version).")
    out: dict[str, Any] = {"version": version, "url": url, "sha256": sha}
    if spec.get("size") is not None:
        try:
            out["size"] = int(spec["size"])
        except (TypeError, ValueError) as e:
            raise ReleaseBuildError(f"Tamanho inválido para motor '{name}'.") from e
    return out


def build_release(
    *,
    version: str,
    runtime_info_path: Path,
    launcher_exe: Path,
    engine_sources_path: Path,
    out_dir: Path,
    min_launcher: str | None = None,
    asset_base_url: str = DEFAULT_ASSET_BASE,
    notes: str = "",
    app_root: Path | None = None,
) -> dict[str, Any]:
    version = normalize_version(version)
    if not is_stable_version(version):
        raise ReleaseBuildError(f"Versão deve ser estável X.Y.Z (sem beta/prerelease): {version!r}")
    code_version = normalize_version(CORTES_VERSION)
    launcher_version = normalize_version(LAUNCHER_VERSION)
    if version != code_version:
        raise ReleaseBuildError(
            f"Versão do release ({version}) diverge de cortes.__version__ ({code_version}); "
            "atualize cortes/__init__.py ou use a versão correspondente."
        )
    if version != launcher_version:
        raise ReleaseBuildError(
            f"Versão do release ({version}) diverge de launcher.__version__ ({launcher_version}); "
            "atualize launcher/__init__.py ou use a versão correspondente."
        )
    if min_launcher is None or not str(min_launcher).strip():
        raise ReleaseBuildError(
            "Informe explicitamente --min-launcher (versão mínima do launcher, X.Y.Z); "
            "o campo não é copiado automaticamente de launcher.__version__."
        )
    min_launcher_version = normalize_version(str(min_launcher))
    if not is_stable_version(min_launcher_version):
        raise ReleaseBuildError(f"min_launcher deve ser estável X.Y.Z: {min_launcher!r}")

    runtime_info_path = Path(runtime_info_path).resolve()
    launcher_exe = Path(launcher_exe).resolve()
    engine_sources_path = Path(engine_sources_path).resolve()
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    if not runtime_info_path.is_file():
        raise ReleaseBuildError(f"runtime-info.json não encontrado: {runtime_info_path}")
    if not launcher_exe.is_file():
        raise ReleaseBuildError(f"Executável do lançador não encontrado: {launcher_exe}")

    runtime_info = json.loads(runtime_info_path.read_text(encoding="utf-8"))
    runtime_sha = str(runtime_info.get("sha256") or "").strip().lower()
    runtime_id = str(runtime_info.get("id") or runtime_sha[:16]).strip()
    runtime_filename = str(runtime_info.get("filename") or f"runtime-{runtime_id}.zip")
    if (
        Path(runtime_filename).name != runtime_filename
        or not runtime_filename.startswith("runtime-")
        or not runtime_filename.endswith(".zip")
    ):
        raise ReleaseBuildError(f"Nome de runtime inválido em runtime-info.json: {runtime_filename!r}")
    runtime_src = runtime_info_path.parent / runtime_filename
    if len(runtime_sha) != 64 or not runtime_id or not runtime_src.is_file():
        raise ReleaseBuildError(f"Runtime inválido/ausente: {runtime_src}")
    if sha256_file(runtime_src).lower() != runtime_sha:
        raise ReleaseBuildError("SHA-256 do runtime não confere com runtime-info.json.")

    runtime_dst = out_dir / runtime_filename
    if runtime_src.resolve() != runtime_dst.resolve():
        shutil.copy2(runtime_src, runtime_dst)
    for old in out_dir.glob("runtime-*.zip"):
        if old.name != runtime_filename:
            try:
                old.unlink()
            except OSError:
                pass

    launcher_dst = out_dir / "CortesTURBO.exe"
    if launcher_exe.resolve() != launcher_dst.resolve():
        shutil.copy2(launcher_exe, launcher_dst)

    app_info = write_app_zip(out_dir / "app.zip", root=app_root)
    sources = json.loads(engine_sources_path.read_text(encoding="utf-8"))
    engines_in = sources.get("engines") if isinstance(sources, dict) else None
    if not isinstance(engines_in, dict):
        raise ReleaseBuildError("engine_sources.json sem seção 'engines'.")
    engines = {
        "ffmpeg": _normalize_engine(engines_in.get("ffmpeg"), "ffmpeg"),
        "ytdlp": _normalize_engine(engines_in.get("ytdlp"), "ytdlp"),
    }

    base = asset_base_url.format(version=version).rstrip("/") + "/"
    manifest: dict[str, Any] = {
        "schema": 1,
        "version": version,
        "tag": f"v{version}",
        "notes": notes or f"CortesTURBO v{version}",
        "app": {
            "url": base + "app.zip",
            "sha256": app_info["sha256"],
            "size": app_info["size"],
        },
        "runtime": {
            "id": runtime_id,
            "filename": runtime_filename,
            "url": base + runtime_filename,
            "sha256": runtime_sha,
            "size": int(runtime_info.get("size") or runtime_dst.stat().st_size),
        },
        "launcher": {
            "version": launcher_version,
            "url": base + "CortesTURBO.exe",
            "sha256": sha256_file(launcher_dst),
            "size": launcher_dst.stat().st_size,
        },
        "engines": engines,
        "min_launcher": min_launcher_version,
    }
    validate_manifest(manifest, manifest_url=DEFAULT_MANIFEST_URL)
    manifest_path = out_dir / "update.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Monta os assets e o update.json de um release estável do CortesTURBO.")
    parser.add_argument("--version", required=True, help="Versão estável X.Y.Z (sem prefixo v)")
    parser.add_argument("--runtime-info", required=True)
    parser.add_argument("--launcher-exe", required=True)
    parser.add_argument("--engine-sources", default=str(ROOT / "packaging" / "engine_sources.json"))
    parser.add_argument("--out-dir", required=True)
    parser.add_argument(
        "--min-launcher",
        required=True,
        help="Versão mínima do launcher X.Y.Z (explícita; não é copiada de launcher.__version__)",
    )
    parser.add_argument("--asset-base-url", default=DEFAULT_ASSET_BASE)
    parser.add_argument("--notes", default="")
    parser.add_argument("--notes-file", default="")
    args = parser.parse_args(argv)
    notes = args.notes
    if args.notes_file:
        try:
            notes = Path(args.notes_file).read_text(encoding="utf-8").strip() or notes
        except OSError as e:
            print(f"ERRO: falha ao ler --notes-file: {e}", file=sys.stderr)
            return 1
    try:
        manifest = build_release(
            version=args.version,
            runtime_info_path=Path(args.runtime_info),
            launcher_exe=Path(args.launcher_exe),
            engine_sources_path=Path(args.engine_sources),
            out_dir=Path(args.out_dir),
            min_launcher=args.min_launcher,
            asset_base_url=args.asset_base_url,
            notes=notes,
        )
    except (ReleaseBuildError, OSError, ValueError) as e:
        print(f"ERRO: {e}", file=sys.stderr)
        return 1
    print(f"Release v{manifest['version']} preparado em {Path(args.out_dir).resolve()}")
    for key in ("app", "runtime", "launcher"):
        spec = manifest[key]
        print(f"- {key}: {spec.get('size', '?')} bytes, sha256={spec['sha256']}")
    for name, spec in manifest["engines"].items():
        print(f"- engine {name}: v{spec['version']} ({spec['url']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

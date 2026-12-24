from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from launcher.fsutil import DownloadError, download_file, rmtree_safe, sha256_file  # noqa: E402

FIXED_ZIP_DATE = (2020, 1, 1, 0, 0, 0)


class BuildError(RuntimeError):
    pass


def _load_sources(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        raise BuildError(f"Não foi possível ler {path}: {e}") from e
    runtime = data.get("runtime") if isinstance(data, dict) else None
    if not isinstance(runtime, dict) or not runtime.get("url") or not runtime.get("sha256"):
        raise BuildError("engine_sources.json sem 'runtime.url'/'runtime.sha256'.")
    return data


def _find_python_exe(root: Path) -> Path:
    candidates = [p for p in root.rglob("python.exe") if p.is_file()] if os.name == "nt" else [p for p in root.rglob("python") if p.is_file()]
    if not candidates:
        raise BuildError(f"python.exe não encontrado em {root}")
    candidates.sort(key=lambda p: (len(p.relative_to(root).parts), len(str(p))))
    return candidates[0]


def _safe_extract_tar_gz(archive: Path, dest: Path) -> None:
    dest = dest.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:gz") as tf:
        for member in tf.getmembers():
            name = member.name.replace("\\", "/")
            if not name or name == ".":
                continue
            if name.startswith("/") or re.match(r"^[A-Za-z]:", name) or ".." in PurePosixPath(name).parts:
                raise BuildError(f"Pacote Python contém caminho inválido: {member.name}")
            if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                raise BuildError(f"Pacote Python contém entrada não suportada: {member.name}")
            target = (dest / name).resolve()
            try:
                target.relative_to(dest)
            except ValueError as e:
                raise BuildError(f"Pacote Python contém caminho fora do destino: {member.name}") from e
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            src = tf.extractfile(member)
            if src is None:
                raise BuildError(f"Não foi possível extrair {member.name}")
            with src, target.open("wb") as out:
                shutil.copyfileobj(src, out, length=1024 * 1024)


def _subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "PIP_NO_INPUT": "1",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_NO_COLOR": "1",
            "PIP_REQUIRE_VIRTUALENV": "0",
        }
    )
    for key in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "PIP_USER", "PIP_TARGET", "PYTHONUSERBASE"):
        env.pop(key, None)
    return env


def _run(cmd: list[str], *, env: dict[str, str], capture: bool = False, timeout: int = 2400) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(cmd), flush=True)
    try:
        return subprocess.run(
            cmd,
            env=env,
            capture_output=capture,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as e:
        raise BuildError(f"Comando excedeu {timeout}s: {' '.join(cmd)}") from e
    except OSError as e:
        raise BuildError(f"Falha ao executar {' '.join(cmd)}: {e}") from e


def _ensure_pip(python: Path, env: dict[str, str]) -> None:
    probe = _run([str(python), "-m", "pip", "--version"], env=env, capture=True, timeout=120)
    if probe.returncode == 0:
        print((probe.stdout or "").strip(), flush=True)
        return
    print("pip ausente no runtime; executando ensurepip...", flush=True)
    res = _run([str(python), "-m", "ensurepip", "--upgrade", "--default-pip"], env=env, timeout=300)
    if res.returncode != 0:
        raise BuildError("ensurepip falhou; não foi possível preparar o pip no runtime.")
    probe = _run([str(python), "-m", "pip", "--version"], env=env, capture=True, timeout=120)
    if probe.returncode != 0:
        raise BuildError("pip continua indisponível no runtime após ensurepip.")


def _install_requirements(python: Path, requirements: Path, env: dict[str, str]) -> None:
    res = _run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--no-compile",
            "--no-cache-dir",
            "--no-warn-script-location",
            "--only-binary=:all:",
            "-r",
            str(requirements),
        ],
        env=env,
        timeout=3600,
    )
    if res.returncode != 0:
        raise BuildError("pip install das dependências de runtime falhou.")


def _sanity_import(python: Path, env: dict[str, str]) -> None:
    code = (
        "import faster_whisper, ctranslate2, av, cv2, mediapipe, numpy, sounddevice, huggingface_hub; "
        "print('runtime ok:', faster_whisper.__version__, numpy.__version__)"
    )
    res = _run([str(python), "-c", code], env=env, capture=True, timeout=300)
    if res.returncode != 0:
        raise BuildError(f"Falha no teste de importação do runtime:\n{res.stdout}\n{res.stderr}")


def _zip_tree_deterministic(root: Path, zip_path: Path) -> None:
    root = root.resolve()
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    entries = sorted(root.rglob("*"), key=lambda p: p.relative_to(root).as_posix())
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in entries:
            rel = path.relative_to(root).as_posix()
            if path.is_dir():
                info = zipfile.ZipInfo(rel + "/", date_time=FIXED_ZIP_DATE)
                info.external_attr = (0o40755 << 16) | 0x10
                info.compress_type = zipfile.ZIP_STORED
                zf.writestr(info, b"")
            elif path.is_file():
                info = zipfile.ZipInfo(rel, date_time=FIXED_ZIP_DATE)
                info.external_attr = 0o100644 << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                with path.open("rb") as src, zf.open(info, "w", force_zip64=True) as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)


def build_runtime(
    *,
    sources_path: Path,
    requirements_path: Path,
    out_dir: Path,
    cache_dir: Path,
    keep_build: bool = False,
) -> dict:
    sources = _load_sources(sources_path)
    runtime_spec = sources["runtime"]
    out_dir = out_dir.resolve()
    cache_dir = cache_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    archive_name = Path(str(runtime_spec["url"]).split("?", 1)[0]).name or "python-runtime.tar.gz"
    archive = cache_dir / archive_name
    print(f"Baixando Python relocável: {runtime_spec['url']}", flush=True)
    try:
        download_file(
            str(runtime_spec["url"]),
            archive,
            expected_sha256=str(runtime_spec["sha256"]),
            retries=4,
        )
    except DownloadError as e:
        raise BuildError(f"Falha ao baixar Python relocável: {e}") from e

    build_root = cache_dir / f"runtime-build-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    tmp_zip = out_dir / f".runtime-{os.getpid()}-{uuid.uuid4().hex[:8]}.zip"
    started = time.time()
    try:
        build_root.mkdir(parents=True, exist_ok=True)
        print("Extraindo runtime...", flush=True)
        _safe_extract_tar_gz(archive, build_root)
        python = _find_python_exe(build_root)
        env = _subprocess_env()
        _ensure_pip(python, env)
        print("Instalando dependências Python no runtime (pode demorar)...", flush=True)
        _install_requirements(python, requirements_path.resolve(), env)
        _sanity_import(python, env)

        print("Compactando runtime...", flush=True)
        _zip_tree_deterministic(build_root, tmp_zip)
        sha = sha256_file(tmp_zip)
        runtime_id = sha[:16]
        filename = f"runtime-{runtime_id}.zip"
        final_zip = out_dir / filename
        if final_zip.exists():
            final_zip.unlink()
        os.replace(tmp_zip, final_zip)
        size = final_zip.stat().st_size
        info = {
            "id": runtime_id,
            "filename": filename,
            "sha256": sha,
            "size": size,
            "python": str(runtime_spec.get("python") or ""),
            "release": str(runtime_spec.get("release") or ""),
        }
        info_path = out_dir / "runtime-info.json"
        info_path.write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            f"Runtime pronto: {final_zip} ({size / (1024 * 1024):.1f} MB, id={runtime_id}, {time.time() - started:.1f}s)",
            flush=True,
        )
        return info
    finally:
        if tmp_zip.exists():
            try:
                tmp_zip.unlink()
            except OSError:
                pass
        if not keep_build:
            rmtree_safe(build_root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gera o runtime Python relocável do CortesTURBO.")
    parser.add_argument("--sources", default=str(ROOT / "packaging" / "engine_sources.json"))
    parser.add_argument("--requirements", default=str(ROOT / "requirements-runtime.txt"))
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--cache-dir", default=str(ROOT / "dist" / "cache"))
    parser.add_argument("--keep-build", action="store_true")
    args = parser.parse_args(argv)
    try:
        build_runtime(
            sources_path=Path(args.sources),
            requirements_path=Path(args.requirements),
            out_dir=Path(args.out_dir),
            cache_dir=Path(args.cache_dir),
            keep_build=bool(args.keep_build),
        )
    except BuildError as e:
        print(f"ERRO: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

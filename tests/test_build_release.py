from __future__ import annotations

import hashlib
import importlib.util
import json
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("cortes_build_release", ROOT / "packaging" / "build_release.py")
assert SPEC and SPEC.loader
build_release_mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build_release_mod)

from launcher import __version__ as LAUNCHER_VERSION  # noqa: E402
from launcher.updater import validate_manifest  # noqa: E402


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_fake_repo(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    repo = tmp_path / "repo"
    (repo / "cortes" / "__pycache__").mkdir(parents=True)
    (repo / "frontend").mkdir(parents=True)
    (repo / "server.py").write_text("print('server')\n", encoding="utf-8")
    (repo / "cortes" / "__init__.py").write_text("__version__ = '0.6.0'\n", encoding="utf-8")
    (repo / "cortes" / "bootstrap.py").write_text("print('bootstrap')\n", encoding="utf-8")
    (repo / "cortes" / "mod.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "cortes" / "__pycache__" / "junk.pyc").write_bytes(b"junk")
    (repo / "frontend" / "index.html").write_text("<html></html>", encoding="utf-8")
    (repo / "frontend" / "app.js").write_text("console.log('ok')\n", encoding="utf-8")

    runtime_dir = tmp_path / "runtime-in"
    runtime_dir.mkdir()
    runtime_zip = runtime_dir / "runtime-abcdef0123456789.zip"
    runtime_zip.write_bytes(b"runtime-zip-bytes")
    runtime_info = {
        "id": "abcdef0123456789",
        "filename": runtime_zip.name,
        "sha256": _sha(runtime_zip.read_bytes()),
        "size": runtime_zip.stat().st_size,
        "python": "3.12.16",
    }
    runtime_info_path = runtime_dir / "runtime-info.json"
    runtime_info_path.write_text(json.dumps(runtime_info), encoding="utf-8")

    launcher_exe = tmp_path / "CortesTURBO.exe"
    launcher_exe.write_bytes(b"MZ-launcher-fake")

    sources = tmp_path / "engine_sources.json"
    sources.write_text(
        json.dumps(
            {
                "schema": 1,
                "engines": {
                    "ffmpeg": {
                        "version": "9.1",
                        "url": "https://example.test/ffmpeg.zip",
                        "sha256": "d" * 64,
                        "size": 10,
                    },
                    "ytdlp": {
                        "version": "2026.12.12",
                        "url": "https://example.test/yt-dlp.exe",
                        "sha256": "e" * 64,
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    return repo, runtime_info_path, launcher_exe, sources


def test_build_release_creates_assets_and_stable_manifest(tmp_path: Path) -> None:
    repo, runtime_info, launcher_exe, sources = _make_fake_repo(tmp_path)
    out = tmp_path / "out"
    kwargs = dict(
        version="v0.6.0",
        runtime_info_path=runtime_info,
        launcher_exe=launcher_exe,
        engine_sources_path=sources,
        out_dir=out,
        asset_base_url="https://example.test/releases/download/v{version}",
        notes="Notas de teste",
        app_root=repo,
    )
    manifest = build_release_mod.build_release(**kwargs)
    assert manifest["schema"] == 1
    assert manifest["version"] == "0.6.0"
    assert manifest["tag"] == "v0.6.0"
    assert manifest["notes"] == "Notas de teste"
    assert manifest["app"]["url"] == "https://example.test/releases/download/v0.6.0/app.zip"
    assert manifest["runtime"]["url"] == "https://example.test/releases/download/v0.6.0/runtime-abcdef0123456789.zip"
    assert manifest["runtime"]["id"] == "abcdef0123456789"
    assert manifest["launcher"]["version"] == LAUNCHER_VERSION
    assert manifest["launcher"]["url"] == "https://example.test/releases/download/v0.6.0/CortesTURBO.exe"
    assert manifest["min_launcher"] == LAUNCHER_VERSION
    assert manifest["engines"]["ffmpeg"]["version"] == "9.1"
    assert manifest["engines"]["ytdlp"]["version"] == "2026.12.12"

    for name in ("app.zip", "runtime-abcdef0123456789.zip", "CortesTURBO.exe", "update.json"):
        assert (out / name).is_file(), name
    assert (out / "CortesTURBO.exe").read_bytes() == b"MZ-launcher-fake"
    written = json.loads((out / "update.json").read_text(encoding="utf-8"))
    assert written == manifest
    validated = validate_manifest(written, manifest_url="https://example.test/update.json")
    assert validated["version"] == "0.6.0"
    assert validated["app"]["url"].startswith("https://example.test/")

    with zipfile.ZipFile(out / "app.zip") as zf:
        names = sorted(zf.namelist())
        assert zf.read("server.py").decode("utf-8").strip() == "print('server')"
        assert zf.read("cortes/bootstrap.py").decode("utf-8").strip() == "print('bootstrap')"
    assert names == [
        "cortes/__init__.py",
        "cortes/bootstrap.py",
        "cortes/mod.py",
        "frontend/app.js",
        "frontend/index.html",
        "server.py",
    ]
    assert not any("__pycache__" in n or n.endswith(".pyc") for n in names)

    # Segunda execução é determinística para o app.zip e para o manifesto.
    first_sha = _sha((out / "app.zip").read_bytes())
    first_manifest = (out / "update.json").read_text(encoding="utf-8")
    build_release_mod.build_release(**kwargs)
    assert _sha((out / "app.zip").read_bytes()) == first_sha
    assert (out / "update.json").read_text(encoding="utf-8") == first_manifest


def test_build_release_rejects_prerelease_and_bad_runtime(tmp_path: Path) -> None:
    repo, runtime_info, launcher_exe, sources = _make_fake_repo(tmp_path)
    out = tmp_path / "out"
    for bad_version in ("0.7.0-beta.1", "0.7.0-rc.1", "0.5b", "1.2"):
        with pytest.raises(build_release_mod.ReleaseBuildError):
            build_release_mod.build_release(
                version=bad_version,
                runtime_info_path=runtime_info,
                launcher_exe=launcher_exe,
                engine_sources_path=sources,
                out_dir=out,
                app_root=repo,
            )
    info = json.loads(runtime_info.read_text(encoding="utf-8"))
    info["sha256"] = "0" * 64
    runtime_info.write_text(json.dumps(info), encoding="utf-8")
    with pytest.raises(build_release_mod.ReleaseBuildError):
        build_release_mod.build_release(
            version="0.6.0",
            runtime_info_path=runtime_info,
            launcher_exe=launcher_exe,
            engine_sources_path=sources,
            out_dir=out,
            app_root=repo,
        )

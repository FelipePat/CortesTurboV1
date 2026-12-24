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
                        "url": "https://github.com/FelipePat/CortesTURBO/releases/download/engines/ffmpeg.zip",
                        "sha256": "d" * 64,
                        "size": 10,
                    },
                    "ytdlp": {
                        "version": "2026.12.12",
                        "url": "https://github.com/FelipePat/CortesTURBO/releases/download/engines/yt-dlp.exe",
                        "sha256": "e" * 64,
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    return repo, runtime_info_path, launcher_exe, sources


def test_build_release_creates_assets_and_stable_manifest(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(build_release_mod, "CORTES_VERSION", "0.6.0")
    monkeypatch.setattr(build_release_mod, "LAUNCHER_VERSION", "0.6.0")
    repo, runtime_info, launcher_exe, sources = _make_fake_repo(tmp_path)
    out = tmp_path / "out"
    kwargs = dict(
        version="v0.6.0",
        runtime_info_path=runtime_info,
        launcher_exe=launcher_exe,
        engine_sources_path=sources,
        out_dir=out,
        min_launcher="0.5.0",
        asset_base_url="https://github.com/FelipePat/CortesTURBO/releases/download/v{version}",
        notes="Notas de teste",
        app_root=repo,
    )
    manifest = build_release_mod.build_release(**kwargs)
    assert manifest["schema"] == 1
    assert manifest["version"] == "0.6.0"
    assert manifest["tag"] == "v0.6.0"
    assert manifest["notes"] == "Notas de teste"
    assert manifest["app"]["url"] == "https://github.com/FelipePat/CortesTURBO/releases/download/v0.6.0/app.zip"
    assert manifest["runtime"]["url"] == "https://github.com/FelipePat/CortesTURBO/releases/download/v0.6.0/runtime-abcdef0123456789.zip"
    assert manifest["runtime"]["id"] == "abcdef0123456789"
    assert manifest["launcher"]["version"] == "0.6.0"
    assert manifest["launcher"]["url"] == "https://github.com/FelipePat/CortesTURBO/releases/download/v0.6.0/CortesTURBO.exe"
    assert manifest["min_launcher"] == "0.5.0"
    assert manifest["engines"]["ffmpeg"]["version"] == "9.1"
    assert manifest["engines"]["ytdlp"]["version"] == "2026.12.12"

    for name in ("app.zip", "runtime-abcdef0123456789.zip", "CortesTURBO.exe", "update.json"):
        assert (out / name).is_file(), name
    assert (out / "CortesTURBO.exe").read_bytes() == b"MZ-launcher-fake"
    written = json.loads((out / "update.json").read_text(encoding="utf-8"))
    assert written == manifest
    validated = validate_manifest(written, manifest_url="https://github.com/FelipePat/CortesTURBO/releases/download/v0.6.0/update.json")
    assert validated["version"] == "0.6.0"
    assert validated["app"]["url"].startswith("https://github.com/")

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


def test_build_release_rejects_prerelease_and_bad_runtime(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(build_release_mod, "CORTES_VERSION", "0.6.0")
    monkeypatch.setattr(build_release_mod, "LAUNCHER_VERSION", "0.6.0")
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
                min_launcher="0.5.0",
                app_root=repo,
            )
    info = json.loads(runtime_info.read_text(encoding="utf-8"))
    info["sha256"] = "0" * 64
    runtime_info.write_text(json.dumps(info), encoding="utf-8")
    with pytest.raises(build_release_mod.ReleaseBuildError, match="SHA-256"):
        build_release_mod.build_release(
            version="0.6.0",
            runtime_info_path=runtime_info,
            launcher_exe=launcher_exe,
            engine_sources_path=sources,
            out_dir=out,
            min_launcher="0.5.0",
            app_root=repo,
        )


def test_build_release_rejects_version_mismatch_with_packages(tmp_path: Path, monkeypatch, capsys) -> None:
    repo, runtime_info, launcher_exe, sources = _make_fake_repo(tmp_path)
    out = tmp_path / "out"
    common = dict(
        runtime_info_path=runtime_info,
        launcher_exe=launcher_exe,
        engine_sources_path=sources,
        out_dir=out,
        min_launcher="0.6.0",
        app_root=repo,
    )
    monkeypatch.setattr(build_release_mod, "CORTES_VERSION", "0.6.5")
    monkeypatch.setattr(build_release_mod, "LAUNCHER_VERSION", "0.6.5")
    with pytest.raises(build_release_mod.ReleaseBuildError) as exc:
        build_release_mod.build_release(version="1.0.0", **common)
    assert "cortes.__version__" in str(exc.value)
    assert "0.6.5" in str(exc.value)

    # CLI retorna exit != 0 e mensagem clara (não apenas stacktrace).
    code = build_release_mod.main(
        [
            "--version", "1.0.0",
            "--runtime-info", str(runtime_info),
            "--launcher-exe", str(launcher_exe),
            "--engine-sources", str(sources),
            "--out-dir", str(out),
            "--min-launcher", "0.6.0",
        ]
    )
    assert code == 1
    err = capsys.readouterr().err
    assert "ERRO:" in err and "cortes.__version__" in err

    monkeypatch.setattr(build_release_mod, "CORTES_VERSION", "0.6.5")
    monkeypatch.setattr(build_release_mod, "LAUNCHER_VERSION", "0.6.4")
    with pytest.raises(build_release_mod.ReleaseBuildError) as exc2:
        build_release_mod.build_release(version="0.6.5", **common)
    assert "launcher.__version__" in str(exc2.value)
    assert "0.6.4" in str(exc2.value)


def test_build_release_requires_explicit_min_launcher(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(build_release_mod, "CORTES_VERSION", "0.6.0")
    monkeypatch.setattr(build_release_mod, "LAUNCHER_VERSION", "0.6.0")
    repo, runtime_info, launcher_exe, sources = _make_fake_repo(tmp_path)
    out = tmp_path / "out"
    common = dict(
        version="0.6.0",
        runtime_info_path=runtime_info,
        launcher_exe=launcher_exe,
        engine_sources_path=sources,
        out_dir=out,
        app_root=repo,
    )
    for missing in (None, "", "   "):
        with pytest.raises(build_release_mod.ReleaseBuildError) as exc:
            build_release_mod.build_release(min_launcher=missing, **common)
        assert "--min-launcher" in str(exc.value)
    with pytest.raises(build_release_mod.ReleaseBuildError):
        build_release_mod.build_release(min_launcher="beta", **common)


def test_app_zip_excludes_env_docs_tests_and_caches(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(build_release_mod, "CORTES_VERSION", "0.6.0")
    monkeypatch.setattr(build_release_mod, "LAUNCHER_VERSION", "0.6.0")
    repo, runtime_info, launcher_exe, sources = _make_fake_repo(tmp_path)
    (repo / "frontend" / "style.css").write_text("body{}\n", encoding="utf-8")
    forbidden = [
        repo / ".env",
        repo / ".env.local",
        repo / ".env.example",
        repo / "cortes" / ".env",
        repo / "cortes" / ".env.local",
        repo / "cortes" / ".env.example",
        repo / "cortes" / "README.md",
        repo / "frontend" / "notes.md",
        repo / "cortes" / "rascunho.tmp",
        repo / "cortes" / "process.log",
        repo / "cortes" / "backup.bak",
        repo / "cortes" / "tests" / "test_x.py",
        repo / "cortes" / "docs" / "guia.md",
        repo / "cortes" / "jobs" / "job.json",
        repo / "frontend" / ".DS_Store",
        repo / "frontend" / "Thumbs.db",
    ]
    for path in forbidden:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("nao deve entrar no app.zip", encoding="utf-8")

    out = tmp_path / "out"
    build_release_mod.build_release(
        version="0.6.0",
        runtime_info_path=runtime_info,
        launcher_exe=launcher_exe,
        engine_sources_path=sources,
        out_dir=out,
        min_launcher="0.5.0",
        app_root=repo,
    )
    with zipfile.ZipFile(out / "app.zip") as zf:
        names = sorted(zf.namelist())
    assert names == [
        "cortes/__init__.py",
        "cortes/bootstrap.py",
        "cortes/mod.py",
        "frontend/app.js",
        "frontend/index.html",
        "frontend/style.css",
        "server.py",
    ]
    for name in names:
        assert ".env" not in name
        assert not name.endswith((".md", ".tmp", ".log", ".bak", ".pyc"))
        assert not name.startswith(("docs/", "tests/", "jobs/"))
    for rel in (
        Path("cortes/.env"),
        Path("cortes/.env.example"),
        Path("cortes/licenca.md"),
        Path("cortes/x.log"),
        Path("cortes/x.tmp"),
        Path("docs/a.md"),
        Path("tests/a.py"),
        Path("jobs/a.json"),
    ):
        assert build_release_mod._included(rel) is False, rel


def test_gitignore_and_env_example_hygiene() -> None:
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in [line.strip() for line in gitignore]
    assert ".env.*" in [line.strip() for line in gitignore]
    assert "!.env.example" in [line.strip() for line in gitignore]

    example_lines = [
        line.strip()
        for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    names = []
    for line in example_lines:
        assert line.count("=") == 1, line
        name, value = line.split("=", 1)
        assert name.isupper() and name.replace("_", "").isalnum(), line
        assert value == "", f"valor não pode estar no .env.example: {line}"
        names.append(name)
    assert len(names) == len(set(names))
    for expected in (
        "GEMINI_API_KEY",
        "CORTES_CONTROL_TOKEN",
        "CORTES_DATA_DIR",
        "CORTES_UPDATE_URL",
        "CORTES_PORT",
        "CORTES_HOST",
    ):
        assert expected in names

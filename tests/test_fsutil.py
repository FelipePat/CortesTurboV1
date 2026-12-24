from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from launcher.fsutil import (
    DownloadError,
    ManifestError,
    download_file,
    fetch_json,
    fetch_text,
    is_newer,
    is_stable_version,
    normalize_version,
    safe_extract_zip,
    sha256_file,
    version_key,
)
from launcher.updater import UpdateError, fetch_update_manifest, validate_manifest


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_semver_stable_rules() -> None:
    assert normalize_version("v0.6.0") == "0.6.0"
    assert normalize_version(" 1.2.3 ") == "1.2.3"
    for good in ("0.6.0", "v1.2.3", "10.20.30", "0.0.1"):
        assert is_stable_version(good), good
    for bad in ("", "v0.5b", "0.5b", "1.2", "1.2.3.4", "1.2.3-beta.1", "1.2.3+meta", "beta", None):
        assert not is_stable_version(bad), bad

    assert version_key("v1.10.0") == (1, 10, 0)
    assert is_newer("0.10.0", "0.9.9")
    assert is_newer("1.0.0", "0.6.0")
    assert not is_newer("0.6.0", "0.6.0")
    assert not is_newer("0.5.9", "0.6.0")
    assert not is_newer("0.6.0", "0.5b")
    with pytest.raises(ValueError):
        version_key("0.5b")


def test_fetch_json_and_text(serve_dir, tmp_path: Path) -> None:
    (tmp_path / "data.json").write_text(json.dumps({"ok": True, "n": 3}), encoding="utf-8")
    (tmp_path / "bad.json").write_text("não é json", encoding="utf-8")
    (tmp_path / "text.txt").write_text("olá", encoding="utf-8")
    base, _ = serve_dir(tmp_path)
    assert fetch_json(base + "/data.json") == {"ok": True, "n": 3}
    assert fetch_text(base + "/text.txt") == "olá"
    with pytest.raises(ManifestError):
        fetch_json(base + "/bad.json")
    with pytest.raises(DownloadError):
        fetch_json(base + "/missing.json", retries=1, timeout=2)


def test_download_file_resumes_with_range(serve_dir, tmp_path: Path) -> None:
    content = bytes(range(256)) * 1000  # 256 KB
    remote = tmp_path / "remote"
    remote.mkdir()
    (remote / "payload.bin").write_bytes(content)
    base, httpd = serve_dir(remote)

    dest = tmp_path / "downloads" / "payload.bin"
    dest.parent.mkdir(parents=True)
    part = dest.with_name(dest.name + ".part")
    part.write_bytes(content[:1000])

    progress: list[tuple[int, int]] = []
    result = download_file(
        base + "/payload.bin",
        dest,
        expected_sha256=_sha(content),
        expected_size=len(content),
        progress=lambda done, total: progress.append((done, total)),
        chunk_size=32 * 1024,
        retries=1,
    )
    assert result == dest
    assert dest.read_bytes() == content
    assert not part.exists()
    assert any(r["range"] == "bytes=1000-" for r in httpd.request_log)
    assert progress and progress[-1] == (len(content), len(content))

    before = len(httpd.request_log)
    download_file(
        base + "/payload.bin",
        dest,
        expected_sha256=_sha(content),
        expected_size=len(content),
        retries=1,
    )
    assert len(httpd.request_log) == before, "arquivo já válido não deve ser baixado de novo"


def test_download_file_rejects_bad_sha_and_removes_part(serve_dir, tmp_path: Path) -> None:
    remote = tmp_path / "remote"
    remote.mkdir()
    (remote / "payload.bin").write_bytes(b"conteudo")
    base, _ = serve_dir(remote)
    dest = tmp_path / "payload.bin"
    with pytest.raises(DownloadError):
        download_file(
            base + "/payload.bin",
            dest,
            expected_sha256="0" * 64,
            expected_size=8,
            retries=1,
            timeout=2,
        )
    assert not dest.exists()
    assert not dest.with_name(dest.name + ".part").exists()


def test_safe_extract_zip_allows_normal_and_blocks_traversal(tmp_path: Path) -> None:
    good = tmp_path / "good.zip"
    with zipfile.ZipFile(good, "w") as zf:
        zf.writestr("server.py", "print('ok')")
        zf.writestr("frontend/", "")
        zf.writestr("frontend/index.html", "<html></html>")
    dest = tmp_path / "out"
    safe_extract_zip(good, dest)
    assert (dest / "server.py").read_text(encoding="utf-8") == "print('ok')"
    assert (dest / "frontend" / "index.html").read_text(encoding="utf-8") == "<html></html>"

    bad_names = ["../evil.txt", "/abs.txt", "C:/evil.txt", "a/../../evil.txt"]
    for idx, name in enumerate(bad_names):
        bad = tmp_path / f"bad-{idx}.zip"
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr(name, "evil")
        with pytest.raises(ManifestError):
            safe_extract_zip(bad, tmp_path / f"bad-out-{idx}")
        assert not (tmp_path / "evil.txt").exists()

    symlink = tmp_path / "symlink.zip"
    with zipfile.ZipFile(symlink, "w") as zf:
        info = zipfile.ZipInfo("link.txt")
        info.external_attr = 0o120777 << 16
        zf.writestr(info, "target")
    with pytest.raises(ManifestError):
        safe_extract_zip(symlink, tmp_path / "symlink-out")


def _valid_manifest() -> dict:
    return {
        "schema": 1,
        "version": "0.6.0",
        "app": {"url": "app.zip", "sha256": "a" * 64, "size": 123},
        "runtime": {"url": "runtime-abc.zip", "sha256": "b" * 64, "size": 456},
        "launcher": {"version": "0.6.0", "url": "CortesTURBO.exe", "sha256": "c" * 64},
        "engines": {
            "ffmpeg": {"version": "9.1", "url": "https://example.test/ffmpeg.zip", "sha256": "d" * 64, "size": 10},
            "ytdlp": {"version": "2026.12.12", "url": "https://example.test/yt-dlp.exe", "sha256": "e" * 64},
        },
    }


def test_validate_manifest_resolves_urls_and_ids() -> None:
    manifest = validate_manifest(_valid_manifest(), manifest_url="https://example.test/releases/v0.6.0/update.json")
    assert manifest["version"] == "0.6.0"
    assert manifest["app"]["url"] == "https://example.test/releases/v0.6.0/app.zip"
    assert manifest["runtime"]["url"] == "https://example.test/releases/v0.6.0/runtime-abc.zip"
    assert manifest["runtime"]["id"] == "b" * 16
    assert manifest["launcher"]["url"] == "https://example.test/releases/v0.6.0/CortesTURBO.exe"
    assert manifest["engines"]["ffmpeg"]["version"] == "9.1"
    assert manifest["engines"]["ytdlp"]["version"] == "2026.12.12"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update({"schema": 2}),
        lambda d: d.update({"schema": "abc"}),
        lambda d: d.update({"version": "0.6.0-beta.1"}),
        lambda d: d.update({"version": "0.5b"}),
        lambda d: d.update({"prerelease": True}),
        lambda d: d.pop("app"),
        lambda d: d["app"].update({"sha256": "curto"}),
        lambda d: d["engines"]["ffmpeg"].update({"sha256": ""}),
        lambda d: d["engines"]["ytdlp"].pop("version"),
    ],
)
def test_validate_manifest_rejects_invalid_or_prerelease(mutate) -> None:
    data = _valid_manifest()
    mutate(data)
    with pytest.raises(ManifestError):
        validate_manifest(data, manifest_url="https://example.test/update.json")


def test_fetch_update_manifest_filters_prerelease(serve_dir, tmp_path: Path) -> None:
    data = _valid_manifest()
    (tmp_path / "update.json").write_text(json.dumps(data), encoding="utf-8")
    (tmp_path / "beta.json").write_text(json.dumps({**data, "version": "0.7.0-rc.1", "prerelease": True}), encoding="utf-8")
    base, _ = serve_dir(tmp_path)
    manifest = fetch_update_manifest(base + "/update.json", timeout=3)
    assert manifest["version"] == "0.6.0"
    with pytest.raises(UpdateError):
        fetch_update_manifest(base + "/beta.json", timeout=3)
    with pytest.raises(UpdateError):
        fetch_update_manifest(base + "/missing.json", timeout=3)


def test_sha256_file(tmp_path: Path) -> None:
    p = tmp_path / "x.bin"
    data = b"cortes-turbo"
    p.write_bytes(data)
    assert sha256_file(p) == _sha(data)

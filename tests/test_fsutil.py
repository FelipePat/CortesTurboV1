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
    validate_update_url,
    version_key,
)
from launcher.updater import UpdateError, fetch_update_manifest, validate_manifest


LOCAL_HOSTS = {"127.0.0.1", "localhost"}
TEST_HOSTS = {"github.com", "objects.githubusercontent.com", "github-releases.githubusercontent.com", "release-assets.githubusercontent.com", "example.test"}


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
    opts = dict(allowed_hosts=LOCAL_HOSTS, require_https=False)
    assert fetch_json(base + "/data.json", **opts) == {"ok": True, "n": 3}
    assert fetch_text(base + "/text.txt", **opts) == "olá"
    with pytest.raises(ManifestError):
        fetch_json(base + "/bad.json", **opts)
    with pytest.raises(DownloadError):
        fetch_json(base + "/missing.json", retries=1, timeout=2, **opts)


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
        allowed_hosts=LOCAL_HOSTS,
        require_https=False,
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
        allowed_hosts=LOCAL_HOSTS,
        require_https=False,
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
            allowed_hosts=LOCAL_HOSTS,
            require_https=False,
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
        "min_launcher": "0.6.0",
        "app": {"url": "app.zip", "sha256": "a" * 64, "size": 123},
        "runtime": {"url": "runtime-abc.zip", "sha256": "b" * 64, "size": 456},
        "launcher": {"version": "0.6.0", "url": "CortesTURBO.exe", "sha256": "c" * 64},
        "engines": {
            "ffmpeg": {"version": "9.1", "url": "https://github.com/FelipePat/CortesTURBO/releases/download/engines/ffmpeg.zip", "sha256": "d" * 64, "size": 10},
            "ytdlp": {"version": "2026.12.12", "url": "https://github.com/FelipePat/CortesTURBO/releases/download/engines/yt-dlp.exe", "sha256": "e" * 64},
        },
    }


def test_validate_manifest_resolves_urls_and_ids() -> None:
    manifest = validate_manifest(_valid_manifest(), manifest_url="https://github.com/FelipePat/CortesTURBO/releases/download/v0.6.0/update.json")
    assert manifest["version"] == "0.6.0"
    assert manifest["app"]["url"] == "https://github.com/FelipePat/CortesTURBO/releases/download/v0.6.0/app.zip"
    assert manifest["runtime"]["url"] == "https://github.com/FelipePat/CortesTURBO/releases/download/v0.6.0/runtime-abc.zip"
    assert manifest["runtime"]["id"] == "b" * 16
    assert manifest["launcher"]["url"] == "https://github.com/FelipePat/CortesTURBO/releases/download/v0.6.0/CortesTURBO.exe"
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
        lambda d: d.pop("min_launcher"),
        lambda d: d.update({"min_launcher": "beta"}),
        lambda d: d.update({"min_launcher": ""}),
    ],
)
def test_validate_manifest_rejects_invalid_or_prerelease(mutate) -> None:
    data = _valid_manifest()
    mutate(data)
    with pytest.raises(ManifestError):
        validate_manifest(data, manifest_url="https://github.com/FelipePat/CortesTURBO/releases/download/v0.6.0/update.json")


def test_fetch_update_manifest_filters_prerelease(serve_dir, tmp_path: Path) -> None:
    data = _valid_manifest()
    (tmp_path / "update.json").write_text(json.dumps(data), encoding="utf-8")
    (tmp_path / "beta.json").write_text(json.dumps({**data, "version": "0.7.0-rc.1", "prerelease": True}), encoding="utf-8")
    base, _ = serve_dir(tmp_path)
    manifest = fetch_update_manifest(base + "/update.json", timeout=3, allowed_hosts=LOCAL_HOSTS | TEST_HOSTS)
    assert manifest["version"] == "0.6.0"
    with pytest.raises(UpdateError):
        fetch_update_manifest(base + "/beta.json", timeout=3, allowed_hosts=LOCAL_HOSTS | TEST_HOSTS)
    with pytest.raises(UpdateError):
        fetch_update_manifest(base + "/missing.json", timeout=3, allowed_hosts=LOCAL_HOSTS | TEST_HOSTS)


def test_sha256_file(tmp_path: Path) -> None:
    p = tmp_path / "x.bin"
    data = b"cortes-turbo"
    p.write_bytes(data)
    assert sha256_file(p) == _sha(data)


def test_validate_update_url_rejects_http_and_unknown_host() -> None:
    with pytest.raises(DownloadError):
        validate_update_url("http://github.com/FelipePat/CortesTURBO/releases/download/v1/update.json")
    with pytest.raises(DownloadError):
        validate_update_url("https://evil.example/update.json")
    with pytest.raises(DownloadError):
        validate_update_url("file:///tmp/update.json")
    assert validate_update_url("https://github.com/FelipePat/CortesTURBO/releases/download/v1/update.json").startswith("https://")


def test_fetch_text_rejects_oversized_response(serve_dir, tmp_path: Path) -> None:
    (tmp_path / "big.txt").write_text("x" * 2048, encoding="utf-8")
    base, _ = serve_dir(tmp_path)
    with pytest.raises(DownloadError):
        fetch_text(base + "/big.txt", max_bytes=128, allowed_hosts=LOCAL_HOSTS, require_https=False)


def test_download_file_416_does_not_accept_stale_part_without_proof(serve_dir, tmp_path: Path) -> None:
    # Servidor sempre responde 416 para Range; o .part local antigo não deve ser aceito sem SHA/tamanho.
    content = b"conteudo-novo"
    remote = tmp_path / "remote"
    remote.mkdir()
    (remote / "payload.bin").write_bytes(content)
    base, _ = serve_dir(remote)

    dest = tmp_path / "downloads" / "payload.bin"
    dest.parent.mkdir(parents=True)
    part = dest.with_name(dest.name + ".part")
    part.write_bytes(b"lixo-antigo")  # tamanho diferente e sem SHA

    with pytest.raises(DownloadError):
        download_file(
            base + "/payload.bin",
            dest,
            expected_sha256=_sha(content),
            expected_size=len(content),
            retries=1,
            allowed_hosts=LOCAL_HOSTS,
            require_https=False,
        )
    assert not dest.exists()
    # .part antigo deve ter sido removido
    assert not part.exists() or part.read_bytes() != b"lixo-antigo"


def test_download_file_416_accepts_valid_part_with_strong_proof(serve_dir, tmp_path: Path) -> None:
    content = bytes(range(100)) * 50
    remote = tmp_path / "remote"
    remote.mkdir()
    (remote / "payload.bin").write_bytes(content)
    base, httpd = serve_dir(remote)

    dest = tmp_path / "downloads" / "payload.bin"
    dest.parent.mkdir(parents=True)
    part = dest.with_name(dest.name + ".part")
    # Part já é o arquivo completo correto
    part.write_bytes(content)

    # Força 416: pedir range além do fim
    result = download_file(
        base + "/payload.bin",
        dest,
        expected_sha256=_sha(content),
        expected_size=len(content),
        retries=1,
        allowed_hosts=LOCAL_HOSTS,
        require_https=False,
    )
    assert result.read_bytes() == content

def test_fetch_and_download_reject_non_https_and_unknown_host_by_default() -> None:
    with pytest.raises(DownloadError):
        fetch_text("http://github.com/file.txt")
    with pytest.raises(DownloadError):
        fetch_json("https://evil.example/update.json")
    with pytest.raises(DownloadError):
        download_file("http://github.com/file.bin", Path('x.bin'))


def test_validate_update_url_allows_http_loopback_only() -> None:
    # loopback http � exce��o expl�cita para testes locais/offline
    assert validate_update_url("http://127.0.0.1:8000/update.json").startswith("http://127.0.0.1")
    assert validate_update_url("http://localhost:8000/update.json").startswith("http://localhost")
    # host permitido mas esquema http (n�o-loopback) deve falhar
    with pytest.raises(DownloadError):
        validate_update_url("http://github.com/FelipePat/CortesTURBO/releases/download/v1/update.json")


def test_download_file_restarts_when_server_ignores_range(tmp_path: Path) -> None:
    # Servidor que SEMPRE devolve 200 com corpo completo (ignora Range).
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    content = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ" * 100

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: A003
            return
        def do_GET(self):  # noqa: N802
            self.server.calls = getattr(self.server, 'calls', 0) + 1  # type: ignore[attr-defined]
            self.server.last_range = self.headers.get('Range', '')  # type: ignore[attr-defined]
            body = content
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Accept-Ranges', 'none')
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        dest = tmp_path / "dl" / "payload.bin"
        dest.parent.mkdir(parents=True)
        part = dest.with_name(dest.name + ".part")
        part.write_bytes(content[:100])  # simula retomada parcial
        result = download_file(
            base + "/payload.bin",
            dest,
            expected_sha256=_sha(content),
            expected_size=len(content),
            retries=1,
            allowed_hosts=LOCAL_HOSTS,
            require_https=False,
        )
        assert result.read_bytes() == content
        assert not part.exists()
        assert httpd.last_range == 'bytes=100-'  # pediu range
        # mas servidor ignorou e devolveu 200; c�digo deve ter reiniciado (mode wb)
    finally:
        httpd.shutdown(); httpd.server_close(); t.join(timeout=5)


def test_download_file_416_removes_part_when_no_strong_proof(serve_dir, tmp_path: Path) -> None:
    # 416 sem expected_sha256/size => sem prova forte, deve remover .part e falhar.
    content = b"conteudo"
    remote = tmp_path / "remote"
    remote.mkdir()
    (remote / "payload.bin").write_bytes(content)
    base, _ = serve_dir(remote)

    dest = tmp_path / "downloads" / "payload.bin"
    dest.parent.mkdir(parents=True)
    part = dest.with_name(dest.name + ".part")
    part.write_bytes(b"antigo-maior-que-o-remoto")  # maior que o remoto -> Range gera 416

    with pytest.raises(DownloadError) as exc:
        download_file(
            base + "/payload.bin",
            dest,
            # sem sha/size (sem prova forte)
            retries=1,
            allowed_hosts=LOCAL_HOSTS,
            require_https=False,
        )
    assert '416' in str(exc.value) or 'validado' in str(exc.value).lower()
    assert not dest.exists()
    assert not part.exists()

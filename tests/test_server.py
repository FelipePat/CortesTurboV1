from __future__ import annotations

import json
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import pytest

import server
from cortes import __version__
from cortes.utils.deps import DepStatus

TEST_TOKEN = "token-controle-teste"
MUTATING_ROUTES = [
    "/api/parse",
    "/api/run",
    "/api/resume",
    "/api/cancel",
    "/api/thumbs",
    "/api/ai-enrich",
    "/api/youtube-copy",
    "/api/open-path",
    "/api/delete-clip",
    "/api/shutdown",
]
_DEFAULT = object()


@pytest.fixture
def live_server(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("CORTES_DATA_DIR", str(data_dir))
    for key in ("CORTES_ASSETS_DIR", "CORTES_BGM_DIR", "CORTES_FRONTEND_DIR"):
        monkeypatch.delenv(key, raising=False)
    saved_token = server._CONTROL_TOKEN
    saved_ephemeral = server._CONTROL_TOKEN_EPHEMERAL
    monkeypatch.setenv("CORTES_CONTROL_TOKEN", TEST_TOKEN)
    server._refresh_paths(data_dir=str(data_dir))
    server._init_control_token()
    server._paths.ensure_data_dirs()
    server.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    server.JOBS_DIR.mkdir(parents=True, exist_ok=True)
    saved_jobs = dict(server._jobs)
    server._jobs.clear()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        yield base, httpd, thread, data_dir
    finally:
        server._jobs.clear()
        server._jobs.update(saved_jobs)
        if thread.is_alive():
            httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        server._CONTROL_TOKEN = saved_token
        server._CONTROL_TOKEN_EPHEMERAL = saved_ephemeral


def _header(headers: dict[str, str], name: str) -> str | None:
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            return value
    return None


def _request(
    base: str,
    path: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict | None = None,
    raw: bytes | None = None,
    text: bool = False,
):
    data = raw
    req_headers = dict(headers or {})
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = Request(base + path, data=data, headers=req_headers, method=method)
    try:
        with urlopen(req, timeout=5) as resp:
            body = resp.read()
            status = resp.status
            hdrs = dict(resp.headers)
    except HTTPError as e:
        body = e.read()
        status = e.code
        hdrs = dict(e.headers)
    if text:
        return status, hdrs, body.decode("utf-8", errors="replace")
    return status, hdrs, json.loads(body.decode("utf-8")) if body else {}


def _post(
    base: str,
    path: str,
    *,
    payload: dict | None = None,
    token: str | None = TEST_TOKEN,
    origin=_DEFAULT,
    content_type: str | None = "application/json",
    extra_headers: dict[str, str] | None = None,
):
    headers: dict[str, str] = {}
    if origin is _DEFAULT:
        headers["Origin"] = base
    elif origin is not None:
        headers["Origin"] = origin
    if content_type is not None:
        headers["Content-Type"] = content_type
    if token is not None:
        headers["X-Cortes-Token"] = token
    if extra_headers:
        headers.update(extra_headers)
    raw = json.dumps({} if payload is None else payload).encode("utf-8")
    return _request(base, path, method="POST", headers=headers, raw=raw)


def test_health_reflects_service_and_engines(live_server, monkeypatch) -> None:
    base, httpd, _thread, data_dir = live_server
    monkeypatch.setattr(server, "quick_engine_status", lambda: {"ffmpeg": True, "ffprobe": True, "yt-dlp": True})
    origin = f"http://127.0.0.1:{httpd.server_address[1]}"
    code, headers, body = _request(base, "/health", headers={"Origin": origin})
    assert code == 200
    assert _header(headers, "Access-Control-Allow-Origin") == origin
    assert body["ok"] is True
    assert body["service"] == "cortes-turbo"
    assert body["version"] == __version__
    assert body["busy"] is False
    assert body["ready"] is True
    assert body["engines"] == {"ffmpeg": True, "ffprobe": True, "yt-dlp": True}
    assert Path(body["data_dir"]) == data_dir
    assert body["pid"] > 0

    # Origin de outra porta não recebe CORS liberado.
    code2, headers2, body2 = _request(base, "/health", headers={"Origin": "http://127.0.0.1:9999"})
    assert code2 == 200 and _header(headers2, "Access-Control-Allow-Origin") is None
    assert body2["service"] == "cortes-turbo"


def test_health_details_and_api_check(live_server, monkeypatch) -> None:
    base, _httpd, _thread, _data = live_server
    required = [
        DepStatus(name="ffmpeg", path="ffmpeg.exe", version="9.1", ok=True),
        DepStatus(name="ffprobe", path=None, version="", ok=False, error="faltando"),
        DepStatus(name="yt-dlp", path="yt-dlp.exe", version="2026.12.12", ok=True),
    ]
    optional = [DepStatus(name="faster-whisper", path="faster_whisper", version="1.2.1", ok=True)]
    monkeypatch.setattr(server, "quick_engine_status", lambda: {"ffmpeg": True, "ffprobe": False, "yt-dlp": True})
    monkeypatch.setattr(server, "check_all", lambda: required)
    monkeypatch.setattr(server, "check_optional", lambda: optional)

    code, _headers, body = _request(base, "/health?details=1")
    assert code == 200 and body["ready"] is False
    assert body["details"]["missing"] == ["ffprobe"]
    assert body["details"]["required"][1]["error"] == "faltando"
    assert body["details"]["optional"][0]["name"] == "faster-whisper"

    code, _headers, body = _request(base, "/api/check")
    assert code == 200
    assert body["ok"] is True
    assert body["version"] == __version__
    assert body["ffmpeg"] is True and body["ffprobe"] is False and body["ytdlp"] is True
    assert body["missing"] == ["ffprobe"]
    assert [item["name"] for item in body["required"]] == ["ffmpeg", "ffprobe", "yt-dlp"]
    assert body["optional"][0]["ok"] is True


def test_shutdown_requires_token_and_idle(live_server) -> None:
    base, _httpd, thread, _data = live_server

    code, _h, body = _post(base, "/api/shutdown", token="errado")
    assert code == 403 and body.get("error")
    assert thread.is_alive()

    code, _h, body = _post(base, "/api/shutdown", token=None)
    assert code == 403 and body.get("error")
    assert thread.is_alive()

    for bad_origin in (None, "http://evil.example"):
        code, _h, body = _post(base, "/api/shutdown", origin=bad_origin)
        assert code == 403 and body.get("error"), (bad_origin, code, body)
        assert thread.is_alive()

    server._jobs["job-1"] = {"job_id": "job-1", "status": "running"}
    code, _h, body = _post(base, "/api/shutdown")
    assert code == 409
    assert "job" in body.get("error", "").lower()
    assert thread.is_alive()

    server._jobs["job-1"]["status"] = "cancelled"
    code, _h, body = _post(base, "/api/shutdown")
    assert code == 200 and body["ok"] is True
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_active_job_endpoint_and_cancel(live_server, monkeypatch) -> None:
    base, _httpd, _thread, _data = live_server
    killed = []
    import cortes.utils.subprocessx as subprocessx

    monkeypatch.setattr(subprocessx, "terminate_current_process", lambda: killed.append(True) or True)

    code, _h, body = _request(base, "/api/jobs/active")
    assert code == 200
    assert body == {"busy": False, "job": None}

    server._jobs["abc123def456"] = {
        "job_id": "abc123def456",
        "status": "running",
        "phase": "rendering",
        "manifest": "C:/tmp/manifest.json",
        "processed": 2,
        "total": 5,
        "errors": [],
        "warnings": [],
        "error": "",
        "started_at": "2026-12-23T12:00:00Z",
        "elapsed_sec": 12.5,
        "eta_sec": 30.0,
        "current_clip": "S002",
    }
    code, _h, body = _request(base, "/api/jobs/active")
    assert code == 200
    assert body["busy"] is True
    assert body["job"]["job_id"] == "abc123def456"
    assert body["job"]["phase"] == "rendering"
    assert body["job"]["current_clip"] == "S002"

    code, _h, body = _post(base, "/api/cancel", payload={})
    assert code == 200 and body["ok"] is True
    assert killed == [True]
    assert server._jobs["abc123def456"]["status"] == "cancelled"
    code, _h, body = _request(base, "/api/jobs/active")
    assert code == 200
    assert body == {"busy": False, "job": None}


def test_data_paths_respect_data_dir(live_server) -> None:
    _base, _httpd, _thread, data_dir = live_server
    assert Path(server.DATA_DIR) == data_dir
    assert Path(server.OUTPUT_DIR) == data_dir / "output"
    assert Path(server.OUTPUT_DIR) != server.ROOT / "output"

    job_dir = Path(server.OUTPUT_DIR) / "job-teste"
    job_dir.mkdir(parents=True)
    manifest = job_dir / "manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    assert server._safe_manifest_path("output/job-teste/manifest.json") == manifest.resolve()
    assert server._safe_manifest_path(str(manifest)) == manifest.resolve()
    with pytest.raises(ValueError):
        server._safe_manifest_path("../manifest.json")

    assert server._is_under_root(manifest) is True
    outside = data_dir.parent / "fora.txt"
    outside.write_text("x", encoding="utf-8")
    assert server._is_under_root(outside) is False
    assert server._safe_delete_path(outside) is False
    assert outside.exists()
    assert server._safe_delete_path(manifest) is True
    assert not manifest.exists()


@pytest.mark.parametrize("path", MUTATING_ROUTES)
def test_all_mutating_routes_reject_missing_or_wrong_token(live_server, path: str) -> None:
    base, _httpd, thread, _data = live_server
    code, _h, body = _post(base, path, token=None)
    assert code == 403 and body.get("error")
    code, _h, body = _post(base, path, token="token-errado")
    assert code == 403 and body.get("error")
    assert thread.is_alive()


def test_mutating_route_accepts_valid_token(live_server) -> None:
    base, _httpd, _thread, _data = live_server
    code, _h, body = _post(base, "/api/cancel", payload={})
    assert code == 200 and body["ok"] is True
    code, _h, body = _post(base, "/api/open-path", payload={"path": "nao-existe"})
    assert code == 404
    code, _h, body = _post(base, "/api/delete-clip", payload={})
    assert code == 400


def test_post_requires_json_content_type(live_server) -> None:
    base, _httpd, thread, _data = live_server
    for ctype in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data", None):
        code, _h, body = _post(base, "/api/cancel", content_type=ctype)
        assert code == 415, (ctype, code, body)
    assert thread.is_alive()
    code, _h, body = _post(base, "/api/cancel", content_type="application/json; charset=utf-8")
    assert code == 200 and body["ok"] is True


def test_post_requires_loopback_origin_same_port(live_server) -> None:
    base, httpd, thread, _data = live_server
    port = httpd.server_address[1]
    bad_origins = [
        None,
        "",
        "null",
        "http://evil.example",
        f"http://evil.example:{port}",
        "http://127.0.0.1:9999",
        f"https://127.0.0.1:{port}",
        f"http://127.0.0.1.evil.example:{port}",
        f"http://user@127.0.0.1:{port}",
    ]
    for origin in bad_origins:
        code, _h, body = _post(base, "/api/cancel", origin=origin)
        assert code == 403, (origin, code, body)
    assert thread.is_alive()
    for origin in (base, f"http://localhost:{port}"):
        code, _h, body = _post(base, "/api/cancel", origin=origin)
        assert code == 200 and body["ok"] is True


def test_sec_fetch_site_blocks_cross_site_and_same_site(live_server) -> None:
    base, _httpd, _thread, _data = live_server
    for site in ("cross-site", "same-site", "CROSS-SITE", "none", "junk"):
        code, _h, body = _post(base, "/api/cancel", extra_headers={"Sec-Fetch-Site": site})
        assert code == 403, (site, code, body)
    code, _h, body = _post(base, "/api/cancel")
    assert code == 200
    code, _h, body = _post(base, "/api/cancel", extra_headers={"Sec-Fetch-Site": "same-origin"})
    assert code == 200


def test_host_guard_blocks_non_loopback_and_wrong_port(live_server) -> None:
    base, httpd, thread, _data = live_server
    port = httpd.server_address[1]
    bad_hosts = [
        "evil.example",
        f"evil.example:{port}",
        f"127.0.0.1:{port + 1}",
        "localhost",
        "127.0.0.1.evil.example:" + str(port),
        "",
    ]
    for host in bad_hosts:
        headers = {"Host": host}
        code, _h, body = _request(base, "/health", headers=headers)
        assert code == 403, (host, code, body)
        code, _h, body = _request(base, "/", headers=headers, text=True)
        assert code == 403, (host, code)
        code, _h, body = _request(base, "/frontend/app.js", headers=headers, text=True)
        assert code == 403, (host, code)
        code, _h, body = _post(base, "/api/cancel", extra_headers={"Host": host})
        assert code == 403, (host, code, body)
    assert thread.is_alive()
    for host in (f"127.0.0.1:{port}", f"localhost:{port}"):
        code, _h, body = _request(base, "/health", headers={"Host": host})
        assert code == 200, (host, code, body)


def test_delete_clip_csrf_attempt_does_not_delete(live_server) -> None:
    base, _httpd, thread, data_dir = live_server
    job_dir = data_dir / "output" / "job1"
    clip_dir = job_dir / "shorts" / "001_clip"
    clip_dir.mkdir(parents=True)
    clip_mp4 = clip_dir / "001_clip.mp4"
    clip_mp4.write_bytes(b"video")
    pub_dir = job_dir / "_publicar" / "short"
    pub_dir.mkdir(parents=True)
    pub_mp4 = pub_dir / "001_clip.mp4"
    pub_mp4.write_bytes(b"video")
    pub_thumb = pub_dir / "001_clip.thumb.png"
    pub_thumb.write_bytes(b"png")
    manifest = job_dir / "manifest.json"
    original = {
        "clips": {
            "S001": {
                "category": "short",
                "title": "Clipe",
                "status": "done",
                "output_path": str(clip_mp4),
                "publish": {
                    "video": str(pub_mp4),
                    "thumb_base.png": str(pub_thumb),
                },
            }
        }
    }
    manifest.write_text(json.dumps(original), encoding="utf-8")
    body_payload = {"manifest": "output/job1/manifest.json", "clip_id": "S001"}

    # Ataque clássico: página externa com POST simples text/plain e sem token.
    code, _h, body = _post(
        base,
        "/api/delete-clip",
        payload=body_payload,
        origin="http://evil.example",
        content_type="text/plain",
        token=None,
    )
    assert code in (403, 415)
    assert clip_mp4.exists() and pub_mp4.exists() and pub_thumb.exists()
    assert json.loads(manifest.read_text(encoding="utf-8")) == original

    # Origin válida, mas Content-Type errado -> 415.
    code, _h, body = _post(base, "/api/delete-clip", payload=body_payload, content_type="text/plain")
    assert code == 415
    # JSON + token, mas Origin externo -> 403.
    code, _h, body = _post(base, "/api/delete-clip", payload=body_payload, origin="http://evil.example")
    assert code == 403
    # Sem token -> 403.
    code, _h, body = _post(base, "/api/delete-clip", payload=body_payload, token=None)
    assert code == 403
    assert clip_mp4.exists() and pub_mp4.exists() and pub_thumb.exists()
    assert json.loads(manifest.read_text(encoding="utf-8")) == original
    assert thread.is_alive()

    # Fluxo legítimo continua funcionando.
    code, _h, body = _post(base, "/api/delete-clip", payload=body_payload)
    assert code == 200 and body["ok"] is True
    assert not clip_mp4.exists() and not clip_dir.exists()
    assert not pub_mp4.exists() and not pub_thumb.exists()
    updated = json.loads(manifest.read_text(encoding="utf-8"))
    assert updated["clips"]["S001"]["status"] == "deleted"


def test_body_limit_invalid_json_and_non_object(live_server) -> None:
    base, _httpd, thread, _data = live_server
    headers = {
        "Origin": base,
        "Content-Type": "application/json",
        "X-Cortes-Token": TEST_TOKEN,
        "Content-Length": str(server.MAX_BODY_BYTES + 1),
    }
    code, _h, body = _request(base, "/api/cancel", method="POST", headers=headers, raw=b"{}")
    assert code == 413
    assert thread.is_alive()

    code, _h, body = _request(
        base,
        "/api/cancel",
        method="POST",
        headers={"Origin": base, "Content-Type": "application/json", "X-Cortes-Token": TEST_TOKEN},
        raw=b"{invalido",
    )
    assert code == 400 and body.get("error")
    code, _h, body = _request(
        base,
        "/api/cancel",
        method="POST",
        headers={"Origin": base, "Content-Type": "application/json", "X-Cortes-Token": TEST_TOKEN},
        raw=b"[]",
    )
    assert code == 400
    assert thread.is_alive()


def test_security_headers_on_html_json_files_and_errors(live_server, monkeypatch) -> None:
    base, _httpd, _thread, data_dir = live_server
    monkeypatch.setattr(server, "quick_engine_status", lambda: {"ffmpeg": True, "ffprobe": True, "yt-dlp": True})
    (data_dir / "output" / "amostra.txt").write_text("ok", encoding="utf-8")

    responses = [
        _request(base, "/health")[1],
        _request(base, "/", text=True)[1],
        _request(base, "/frontend/app.js", text=True)[1],
        _request(base, "/output/amostra.txt", text=True)[1],
        _request(base, "/api/inexistente")[1],
        _post(base, "/api/cancel", token=None)[1],
        _request(base, "/api/cancel", method="OPTIONS", headers={"Origin": base})[1],
    ]
    for headers in responses:
        assert _header(headers, "X-Content-Type-Options") == "nosniff"
        assert _header(headers, "X-Frame-Options") == "DENY"
        assert _header(headers, "Referrer-Policy") == "no-referrer"
        csp = _header(headers, "Content-Security-Policy") or ""
        assert "default-src 'self'" in csp
        assert "script-src 'self'" in csp
        assert "object-src 'none'" in csp
        assert "frame-ancestors 'none'" in csp
        assert "unsafe-eval" not in csp
        assert "http://" not in csp and "https://" not in csp


def test_cors_only_loopback_same_port(live_server) -> None:
    base, httpd, _thread, _data = live_server
    port = httpd.server_address[1]
    evil = "http://evil.example"
    for path in ("/health", "/api/jobs/active"):
        code, headers, _body = _request(base, path, headers={"Origin": evil})
        assert code == 200
        assert _header(headers, "Access-Control-Allow-Origin") is None
    code, headers, _body = _request(base, "/health", headers={"Origin": f"http://localhost:{port}"})
    assert code == 200 and _header(headers, "Access-Control-Allow-Origin") == f"http://localhost:{port}"
    code, headers, _body = _request(base, "/health", headers={"Origin": f"http://127.0.0.1:{port + 1}"})
    assert code == 200 and _header(headers, "Access-Control-Allow-Origin") is None

    code, headers, _body = _request(base, "/api/run", method="OPTIONS", headers={"Origin": evil})
    assert _header(headers, "Access-Control-Allow-Origin") is None
    code, headers, _body = _request(base, "/api/run", method="OPTIONS", headers={"Origin": base})
    assert _header(headers, "Access-Control-Allow-Origin") == base
    code, headers, _body = _request(
        base,
        "/api/run",
        method="OPTIONS",
        headers={"Origin": base, "Host": "evil.example"},
    )
    assert code == 403
    assert _header(headers, "Access-Control-Allow-Origin") is None


def test_index_injects_active_env_token_for_frontend(live_server) -> None:
    base, _httpd, _thread, _data = live_server
    code, headers, html = _request(base, "/", text=True)
    assert code == 200
    assert f'name="cortes-control-token" content="{TEST_TOKEN}"' in html
    assert "__CORTES_CONTROL_TOKEN__" not in html
    assert _header(headers, "Cache-Control") == "no-store"
    code, _h, html_front = _request(base, "/frontend/index.html", text=True)
    assert code == 200 and TEST_TOKEN in html_front
    code, _h, body = _request(base, "/health")
    assert TEST_TOKEN not in json.dumps(body)


def test_ephemeral_token_only_in_index_and_shutdown_always_authenticated(live_server, monkeypatch, capsys) -> None:
    base, _httpd, thread, _data = live_server
    monkeypatch.delenv("CORTES_CONTROL_TOKEN", raising=False)
    token = server._init_control_token()
    assert token and token != TEST_TOKEN
    assert server._CONTROL_TOKEN_EPHEMERAL is True

    code, headers, html = _request(base, "/", text=True)
    assert code == 200
    assert f'name="cortes-control-token" content="{token}"' in html
    assert "__CORTES_CONTROL_TOKEN__" not in html
    assert _header(headers, "Cache-Control") == "no-store"

    monkeypatch.setattr(server, "quick_engine_status", lambda: {"ffmpeg": True, "ffprobe": True, "yt-dlp": True})
    monkeypatch.setattr(server, "check_all", lambda: [])
    monkeypatch.setattr(server, "check_optional", lambda: [])
    code, _h, health_text = _request(base, "/health", text=True)
    assert code == 200 and token not in health_text
    code, _h, check_text = _request(base, "/api/check", text=True)
    assert code == 200 and token not in check_text
    code, _h, body = _request(base, "/api/jobs/active", text=True)
    assert code == 200 and token not in body

    code, headers, body = _post(base, "/api/shutdown", token=None)
    assert code == 403 and token not in json.dumps(body)
    assert all(token not in value for value in headers.values())
    assert thread.is_alive()
    code, _h, body = _post(base, "/api/shutdown", token="errado")
    assert code == 403 and token not in json.dumps(body)
    assert thread.is_alive()

    code, _h, body = _post(base, "/api/shutdown", token=token)
    assert code == 200 and body["ok"] is True
    thread.join(timeout=5)
    assert not thread.is_alive()

    captured = capsys.readouterr()
    assert token not in captured.out and token not in captured.err


def test_frontend_files_use_control_token_placeholder() -> None:
    root = Path(server.__file__).resolve().parent
    html = (root / "frontend" / "index.html").read_text(encoding="utf-8")
    js = (root / "frontend" / "app.js").read_text(encoding="utf-8")
    assert 'name="cortes-control-token"' in html
    assert server.TOKEN_PLACEHOLDER in html
    assert "cortes-control-token" in js
    assert "X-Cortes-Token" in js


def _fetch_raw(base: str, path: str, headers: dict[str, str] | None = None):
    req = Request(base + path, headers=dict(headers or {}))
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except HTTPError as e:
        return e.code, dict(e.headers), e.read()


def test_serve_file_range_206_416_and_accept_ranges(live_server) -> None:
    base, _httpd, _thread, data_dir = live_server
    data = bytes(range(64))
    (data_dir / "output" / "amostra.bin").write_bytes(data)

    code, headers, body = _fetch_raw(base, "/output/amostra.bin")
    assert code == 200
    assert body == data
    assert _header(headers, "Accept-Ranges") == "bytes"
    assert _header(headers, "Content-Length") == "64"
    assert _header(headers, "Content-Range") is None
    assert _header(headers, "X-Content-Type-Options") == "nosniff"
    assert "default-src 'self'" in (_header(headers, "Content-Security-Policy") or "")

    code, headers, body = _fetch_raw(base, "/output/amostra.bin", {"Range": "bytes=0-15"})
    assert code == 206
    assert body == data[:16]
    assert _header(headers, "Content-Range") == "bytes 0-15/64"
    assert _header(headers, "Content-Length") == "16"
    assert _header(headers, "Accept-Ranges") == "bytes"
    assert _header(headers, "X-Content-Type-Options") == "nosniff"

    code, headers, body = _fetch_raw(base, "/output/amostra.bin", {"Range": "bytes=10-"})
    assert code == 206 and body == data[10:]
    assert _header(headers, "Content-Range") == "bytes 10-63/64"
    assert _header(headers, "Content-Length") == "54"

    code, headers, body = _fetch_raw(base, "/output/amostra.bin", {"Range": "bytes=-16"})
    assert code == 206 and body == data[-16:]
    assert _header(headers, "Content-Range") == "bytes 48-63/64"

    code, headers, body = _fetch_raw(base, "/output/amostra.bin", {"Range": "bytes=60-200"})
    assert code == 206 and body == data[60:]
    assert _header(headers, "Content-Range") == "bytes 60-63/64"

    for invalid in (
        "bytes=64-",
        "bytes=10-5",
        "bytes=-0",
        "bytes=-",
        "bytes=abc",
        "bytes=0-1,4-5",
        "items=0-15",
    ):
        code, headers, body = _fetch_raw(base, "/output/amostra.bin", {"Range": invalid})
        assert code == 416, (invalid, code)
        assert _header(headers, "Content-Range") == "bytes */64", invalid
        assert _header(headers, "Accept-Ranges") == "bytes", invalid
        assert _header(headers, "X-Content-Type-Options") == "nosniff", invalid


def test_serve_file_range_preserves_download_header(live_server) -> None:
    base, _httpd, _thread, data_dir = live_server
    data = b"conteudo-para-download-com-range"
    (data_dir / "output" / "video.mp4").write_bytes(data)

    code, headers, body = _fetch_raw(base, "/output/video.mp4?download=1")
    assert code == 200 and body == data
    assert _header(headers, "Content-Disposition") == 'attachment; filename="video.mp4"'

    code, headers, body = _fetch_raw(base, "/output/video.mp4?download=1", {"Range": "bytes=0-7"})
    assert code == 206 and body == data[:8]
    assert _header(headers, "Content-Disposition") == 'attachment; filename="video.mp4"'
    assert _header(headers, "Content-Range") == f"bytes 0-7/{len(data)}"


def test_serve_file_streams_chunks_without_read_bytes(live_server, monkeypatch) -> None:
    base, _httpd, _thread, data_dir = live_server
    data = bytes((i * 37) % 256 for i in range(10_000))
    (data_dir / "output" / "grande.bin").write_bytes(data)
    monkeypatch.setattr(server, "_STREAM_CHUNK", 4096)

    def _fail_read_bytes(self):
        raise AssertionError("read_bytes() não deve ser usado para servir arquivos comuns")

    monkeypatch.setattr(Path, "read_bytes", _fail_read_bytes)
    code, headers, body = _fetch_raw(base, "/output/grande.bin")
    assert code == 200 and body == data
    assert _header(headers, "Content-Length") == "10000"

    code, headers, body = _fetch_raw(base, "/output/grande.bin", {"Range": "bytes=4000-9000"})
    assert code == 206 and body == data[4000:9001]
    assert _header(headers, "Content-Range") == "bytes 4000-9000/10000"


def test_serve_file_empty_and_index_range(live_server) -> None:
    base, _httpd, _thread, data_dir = live_server
    (data_dir / "output" / "vazio.bin").write_bytes(b"")
    code, headers, body = _fetch_raw(base, "/output/vazio.bin")
    assert code == 200 and body == b"" and _header(headers, "Content-Length") == "0"
    code, headers, _body = _fetch_raw(base, "/output/vazio.bin", {"Range": "bytes=0-0"})
    assert code == 416 and _header(headers, "Content-Range") == "bytes */0"

    code, headers, html = _fetch_raw(base, "/")
    assert code == 200 and _header(headers, "Content-Length") == str(len(html))
    total = len(html)
    code, headers, part = _fetch_raw(base, "/", {"Range": "bytes=0-9"})
    assert code == 206 and part == html[:10]
    assert _header(headers, "Content-Range") == f"bytes 0-9/{total}"
    assert _header(headers, "Cache-Control") == "no-store"


def _wait_job_done(base: str, job_id: str, timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        code, _h, body = _request(base, f"/api/jobs/{job_id}")
        if code == 200 and body.get("status") != "running":
            return body
        time.sleep(0.02)
    raise AssertionError(f"Job {job_id} não terminou em {timeout}s")


def test_api_resume_preserves_manifest_config_and_only_applies_explicit_overrides(live_server, monkeypatch) -> None:
    base, _httpd, _thread, data_dir = live_server
    job_dir = data_dir / "output" / "job-resume"
    job_dir.mkdir(parents=True)
    manifest = job_dir / "manifest.json"
    cfg_dict = {
        "profile": "custom",
        "bgm_enabled": True,
        "bgm_dir": "minhas/musicas",
        "bgm_mode": "fixed",
        "bgm_track": "tema.mp3",
        "bgm_volume_db": -11.5,
        "subs_enabled": True,
        "subs_model": "small",
        "short_crop": "left",
        "short_crop_x": 0.3,
        "smart_crop_enabled": False,
        "video_encoder": "libx264",
        "video_preset": "veryfast",
        "video_crf": 21,
        "margin_before": 1.25,
        "margin_after": 2.75,
        "thumbnails_enabled": False,
    }
    manifest.write_text(
        json.dumps(
            {
                "schema": 1,
                "url": "https://www.youtube.com/watch?v=abc123",
                "config": cfg_dict,
                "clips": {},
            }
        ),
        encoding="utf-8",
    )
    captured: list[dict] = []

    def fake_run_job(job, **kwargs):
        captured.append({"job": job, **kwargs})
        return {"manifest": str(manifest), "processed": 0, "skipped": 0, "failed": 0, "total": 0}

    monkeypatch.setattr(server, "run_job", fake_run_job)

    code, _h, body = _post(base, "/api/resume", payload={"manifest": "output/job-resume/manifest.json"})
    assert code == 202 and body.get("job_id")
    done = _wait_job_done(base, body["job_id"])
    assert done["status"] == "done"
    cfg = captured[0]["config"]
    for key, value in cfg_dict.items():
        assert getattr(cfg, key) == value, key
    assert captured[0]["force"] is False and captured[0]["retry_failed"] is False
    assert captured[0]["only_ids"] is None
    assert captured[0]["layout_root"] == manifest.parent

    code, _h, body = _post(
        base,
        "/api/resume",
        payload={
            "manifest": "output/job-resume/manifest.json",
            "only": "S001, L002",
            "force": True,
            "retry_failed": True,
            "bgm_dir": "outra/pasta",
            "bgm_volume_db": -6.0,
            "subs_model": "medium",
            "short_crop": "center",
        },
    )
    assert code == 202
    _wait_job_done(base, body["job_id"])
    cfg2 = captured[1]["config"]
    assert cfg2.bgm_dir == "outra/pasta"
    assert cfg2.bgm_volume_db == -6.0
    assert cfg2.subs_model == "medium"
    assert cfg2.short_crop == "center"
    # O resto continua vindo do manifest.
    assert cfg2.bgm_enabled is True
    assert cfg2.bgm_mode == "fixed"
    assert cfg2.bgm_track == "tema.mp3"
    assert cfg2.subs_enabled is True
    assert cfg2.video_crf == 21
    assert cfg2.margin_before == 1.25
    assert cfg2.thumbnails_enabled is False
    assert captured[1]["only_ids"] == {"S001", "L002"}
    assert captured[1]["force"] is True and captured[1]["retry_failed"] is True

    code, _h, body = _post(
        base,
        "/api/resume",
        payload={"manifest": "output/job-resume/manifest.json", "bgm_volume_db": 99},
    )
    assert code == 400 and body.get("error")


def test_job_state_reconciled_on_boot_and_active_endpoint(live_server):
    base, httpd, thread, data_dir = live_server
    # simula um manifest existente
    output = data_dir / "output" / "video_teste"
    output.mkdir(parents=True, exist_ok=True)
    manifest = output / "manifest.json"
    manifest.write_text(json.dumps({"job_id": "job123", "status": "running", "clips": {}}), encoding="utf-8")
    # simula estado persistido de job em andamento
    state = {
        "schema": 1,
        "updated_at": "2026-01-01T00:00:00Z",
        "jobs": {
            "job123": {
                "job_id": "job123",
                "status": "running",
                "manifest": str(manifest),
                "phase": "rendering",
                "started_at": "2026-01-01T00:00:00Z",
                "processed": 1,
                "total": 3,
            }
        },
    }
    jobs_state = data_dir / "jobs" / "job_state.json"
    jobs_state.parent.mkdir(parents=True, exist_ok=True)
    jobs_state.write_text(json.dumps(state), encoding="utf-8")

    # "reinicia" o servidor: recarrega estado sobre o mesmo DATA_DIR
    with server._job_lock:
        server._jobs.clear()
    server._load_jobs_state()

    status, _hdrs, body = _request(base, "/api/jobs/active")
    assert status == 200
    # endpoint retorna {"busy": bool, "job": {...}}; aceita também formato direto defensivamente
    job = body.get("job") if isinstance(body.get("job"), dict) else body
    assert body.get("busy") is True or job.get("status") == "interrupted"
    assert job["job_id"] == "job123"
    assert job["status"] == "interrupted"
    assert job["manifest"] == str(manifest)
    assert "interrompido" in (job.get("error") or "").lower() or job.get("phase") == "interrupted"

    # manifest continua válido
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["job_id"] == "job123"


def test_cleanup_orphan_temp_files_on_boot(live_server):
    base, httpd, thread, data_dir = live_server
    out = data_dir / "output" / "video_teste" / "shorts" / "001_clip"
    out.mkdir(parents=True, exist_ok=True)
    # temporários órfãos
    tmp_mp4 = out / "001_clip.tmp.mp4"
    tmp_audio = out / "clip.audio.tmp.wav"
    tmp_ass = out / "subs.tmp.ass"
    tmp_mp4.write_bytes(b"tmp")
    tmp_audio.write_bytes(b"tmp")
    tmp_ass.write_bytes(b"tmp")
    # final não deve ser apagado
    final_mp4 = out / "001_clip.mp4"
    final_mp4.write_bytes(b"final")

    removed = server._cleanup_orphan_temp_files(server.OUTPUT_DIR)
    assert not tmp_mp4.exists()
    assert not tmp_audio.exists()
    assert not tmp_ass.exists()
    assert final_mp4.exists()
    assert str(tmp_mp4) in removed


def test_parse_dry_run_local_source_offline_no_yt_dlp(live_server, tmp_path: Path, monkeypatch):
    """T13/CA6: parse dry-run com fonte local não deve chamar yt-dlp e responde offline."""
    base, _, _, _ = live_server
    src = tmp_path / "fonte.mp4"
    src.write_bytes(b"fake")
    gemini = (
        "## Shorts (9:16)\n"
        "- Título: Clip teste\n"
        "  Tempo: 00:10 - 00:40\n"
        "  Por que funciona: teste\n"
    )

    calls = {}

    def fake_get_video_info(url, *, timeout=180):
        calls["called"] = calls.get("called", 0) + 1
        calls["timeout"] = timeout
        return {}, type("R", (), {"ok": False, "output": "should not be called"})()

    monkeypatch.setattr("cortes.pipeline.runner.get_video_info", fake_get_video_info)

    status, _, payload = _post(
        base,
        "/api/parse",
        payload={"source_file": str(src), "gemini_text": gemini, "only": "all"},
    )
    assert status == 200
    assert calls.get("called", 0) == 0
    assert isinstance(payload.get("clips"), list)
    assert len(payload["clips"]) == 1
    assert payload["clips"][0]["id"] == "S001"
    assert payload.get("errors") == []


def test_parse_dry_run_url_uses_short_timeout_and_warns(live_server, tmp_path: Path, monkeypatch):
    """T13/CA6: parse com URL usa timeout curto (<=10s) e não bloqueia quando yt-dlp falha."""
    base, _, _, _ = live_server
    gemini = (
        "## Shorts (9:16)\n"
        "- Título: Clip teste\n"
        "  Tempo: 00:10 - 00:40\n"
        "  Por que funciona: teste\n"
    )

    seen = {}

    def fake_get_video_info(url, *, timeout=180):
        seen["timeout"] = timeout
        seen["url"] = url
        return {}, type("R", (), {"ok": False, "output": "network down"})()

    monkeypatch.setattr("cortes.pipeline.runner.get_video_info", fake_get_video_info)

    status, _, payload = _post(
        base,
        "/api/parse",
        payload={"url": "https://www.youtube.com/watch?v=VIDEO_ID", "gemini_text": gemini, "only": "all"},
    )
    assert status == 200
    assert seen.get("timeout") == 10
    assert len(payload.get("clips", [])) == 1
    assert payload.get("errors") == []
    warnings = payload.get("warnings") or []
    assert any("indispon" in str(w).lower() for w in warnings), warnings


def test_postops_return_409_when_job_running(live_server):
    """T14/CA7: thumbs/ai-enrich/youtube-copy bloqueiam com 409 quando há job ativo."""
    base, _, _, _ = live_server
    with server._job_lock:
        server._jobs["jobrunning"] = {"job_id": "jobrunning", "status": "running", "phase": "rendering"}
    try:
        for path, payload in [
            ("/api/thumbs", {"manifest": "output/x/manifest.json"}),
            ("/api/ai-enrich", {"manifest": "output/x/manifest.json"}),
            ("/api/youtube-copy", {"manifest": "output/x/manifest.json", "clip_id": "S001"}),
        ]:
            status, _, body = _post(base, path, payload=payload)
            assert status == 409, (path, status, body)
    finally:
        with server._job_lock:
            server._jobs.pop("jobrunning", None)


def test_thumb_base_written_atomically(tmp_path, monkeypatch):
    """T17: thumb_base.png usa escrita atômica (.tmp + replace)."""
    from cortes.media import thumbnails as th

    # cria um frame candidato falso
    clip_dir = tmp_path / "clip"
    clip_dir.mkdir()
    clip_mp4 = clip_dir / "clip.mp4"
    clip_mp4.write_bytes(b"fake")

    # monkeypatch probe/extract/select
    monkeypatch.setattr(th, "_probe_duration", lambda p: 10.0)
    def fake_extract(src, t, out):
        out.write_bytes(b"PNGDATA")
        return True, ""
    monkeypatch.setattr(th, "_extract_frame", fake_extract)

    replaced = []
    real_replace = th.os.replace
    def spy_replace(src, dst):
        replaced.append((str(src), str(dst)))
        return real_replace(src, dst)
    monkeypatch.setattr(th.os, "replace", spy_replace)

    from cortes.models import Clip
    clip = Clip(id="S001", category="short", title="t", start_sec=0.0, end_sec=5.0, hook="", context="")
    from cortes.config import RenderConfig
    config = RenderConfig()
    config.thumb_candidates = 1
    config.thumb_offset_sec = 1.0
    config.thumb_step_sec = 2.0
    res = th.prepare_thumbnail(clip=clip, clip_video_path=clip_mp4, clip_dir=clip_dir, config=config, video_title="v", url="")
    assert res.ok is True
    assert (clip_dir / "thumb_base.png").exists()
    thumb_repls = [(src, dst) for src, dst in replaced if dst.endswith("thumb_base.png")]
    assert thumb_repls, replaced
    src, dst = thumb_repls[-1]
    assert src.endswith(".tmp")
    assert not (clip_dir / "thumb_base.png.tmp").exists()


def test_gemini_retry_backoff_respects_retry_after(monkeypatch):
    """T18: retry/backoff exponencial para 429/5xx/timeout respeitando Retry-After."""
    import io
    import urllib.error
    from cortes.gemini import client as gc

    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    sleeps = []
    monkeypatch.setattr(gc._post_generate_content.__globals__["_time"] if False else __import__("time"), "sleep", lambda s: sleeps.append(s))

    calls = {"n": 0}

    class FakeResp:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def read(self):
            return b'{"candidates":[{"content":{"parts":[{"text":"{\\"ok\\":true}"}]}}]}'

    def fake_urlopen(req, timeout=90):
        calls["n"] += 1
        if calls["n"] == 1:
            raise urllib.error.HTTPError(req.full_url, 429, "rate", hdrs={"Retry-After": "1"}, fp=io.BytesIO(b'{"error":{"message":"slow down"}}'))
        return FakeResp()

    monkeypatch.setattr(gc.urllib.request, "urlopen", fake_urlopen)
    data = gc._post_generate_content(model="m", api_key="fake-key", body={"contents": []}, timeout=1)
    assert data["candidates"][0]["content"]["parts"][0]["text"] == '{"ok":true}'
    assert calls["n"] == 2
    assert sleeps == [1.0]


def _make_manifest(data_dir: Path) -> Path:
    out = data_dir / "output" / "vid" / "shorts" / "S001_demo"
    out.mkdir(parents=True, exist_ok=True)
    (out / "S001_demo.mp4").write_bytes(b"fake")
    meta = out / "metadata.json"
    meta.write_text(json.dumps({"clip_id": "S001", "title": "Demo", "category": "short", "hook": "h", "context": "c"}, ensure_ascii=False), encoding="utf-8")
    manifest = data_dir / "output" / "vid" / "manifest.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({
        "url": "https://example.com/v",
        "video": {"title": "Video", "channel": "Canal", "video_id": "abc"},
        "clips": {"S001": {"id": "S001", "category": "short", "title": "Demo", "hook": "h", "context": "c", "output_path": str(out / "S001_demo.mp4"), "status": "done"}},
    }, ensure_ascii=False), encoding="utf-8")
    return manifest


def test_postop_routes_return_409_when_render_job_running(live_server):
    base, *_ = live_server
    with server._job_lock:
        server._jobs["run123"] = {"job_id": "run123", "kind": "render", "status": "running", "started_at": server.now_iso(), "manifest": "", "layout": ""}
    try:
        manifest = str(_make_manifest(Path(base) and __import__('pathlib').Path(server.DATA_DIR)))
        for path, payload in [
            ("/api/thumbs", {"manifest": manifest}),
            ("/api/ai-enrich", {"manifest": manifest}),
            ("/api/youtube-copy", {"manifest": manifest, "clip_id": "S001"}),
        ]:
            status, _, body = _post(base, path, payload=payload)
            assert status == 409, (path, body)
            assert "job" in str(body.get("error", "")).lower() or "execucao" in str(body.get("error", "")).lower() or "execu" in str(body.get("error", "")).lower()
    finally:
        with server._job_lock:
            server._jobs.pop("run123", None)


def test_postop_job_visible_in_active_and_completes(live_server, monkeypatch):
    base, _, _, data_dir = live_server
    manifest = _make_manifest(data_dir)

    started = threading.Event()
    release = threading.Event()

    def fake_run_cmd(cmd, cwd=None, timeout=None):
        started.set()
        release.wait(timeout=5)
        class R:
            returncode = 0
            stdout = "ok"
            stderr = ""
        return R()

    import cortes.utils.subprocessx as subprocessx
    monkeypatch.setattr(subprocessx, "run_cmd", fake_run_cmd)

    results = {}
    def call():
        status, _, body = _post(base, "/api/thumbs", payload={"manifest": str(manifest)})
        results["resp"] = (status, body)

    t = threading.Thread(target=call, daemon=True)
    t.start()
    assert started.wait(timeout=3)

    status, _, body = _request(base, "/api/jobs/active")
    assert status == 200
    assert body["busy"] is True
    assert body["job"]["kind"] == "thumbs"
    assert body["job"]["status"] == "running"
    assert body["job"]["manifest"] == str(manifest)

    # enquanto roda, outro postop deve receber 409
    status2, _, body2 = _post(base, "/api/ai-enrich", payload={"manifest": str(manifest)})
    assert status2 == 409

    release.set()
    t.join(timeout=5)
    status3, body3 = results["resp"]
    assert status3 == 200
    assert body3.get("ok") is True


def test_youtube_copy_postop_visible_and_manifest_integrity(live_server, monkeypatch):
    base, _, _, data_dir = live_server
    manifest = _make_manifest(data_dir)

    started = threading.Event()
    release = threading.Event()

    def fake_build_youtube_copy(meta):
        started.set()
        release.wait(timeout=5)
        return {"title": "Titulo", "description": "Desc", "generated_at": "2026-01-01T00:00:00Z", "source": "local"}

    import cortes.outputs.copy_pack as copy_pack
    monkeypatch.setattr(copy_pack, "build_youtube_copy", fake_build_youtube_copy)
    # avoid depending on real implementation details beyond what route uses
    monkeypatch.setattr(copy_pack, "load_youtube_copy", lambda meta: None)
    monkeypatch.setattr(copy_pack, "save_youtube_copy_to_metadata_file", lambda p, y: {"clip_id": "S001", "youtube": y})
    monkeypatch.setattr(copy_pack, "youtube_manifest_summary", lambda y: {"title": y.get("title", "")})

    results = {}
    def call():
        status, _, body = _post(base, "/api/youtube-copy", payload={"manifest": str(manifest), "clip_id": "S001"})
        results["resp"] = (status, body)

    t = threading.Thread(target=call, daemon=True)
    t.start()
    assert started.wait(timeout=3)

    status, _, body = _request(base, "/api/jobs/active")
    assert status == 200
    assert body["busy"] is True
    assert body["job"]["kind"] == "youtube-copy"
    assert body["job"]["status"] == "running"

    release.set()
    t.join(timeout=5)
    status3, body3 = results["resp"]
    assert status3 == 200
    assert body3.get("ok") is True
    assert body3.get("youtube", {}).get("title") == "Titulo"

    # manifest deve continuar JSON valido e conter o resumo
    saved = json.loads(manifest.read_text(encoding="utf-8"))
    assert saved["clips"]["S001"]["youtube"]["title"] == "Titulo"


def test_delete_clip_uses_long_path_helpers(live_server, monkeypatch) -> None:
    base, _httpd, _thread, data_dir = live_server
    long_name = "clip_longo_teste"
    job_dir = data_dir / "output" / "job_longo_teste"
    clip_dir = job_dir / "shorts" / long_name
    clip_dir.mkdir(parents=True)
    clip_mp4 = clip_dir / f"{long_name}.mp4"
    clip_mp4.write_bytes(b"video")
    pub_dir = job_dir / "_publicar" / "short"
    pub_dir.mkdir(parents=True)
    pub_mp4 = pub_dir / f"{long_name}.mp4"
    pub_mp4.write_bytes(b"video")
    manifest = job_dir / "manifest.json"
    manifest.write_text(json.dumps({
        "clips": {
            "S001": {
                "category": "short",
                "title": "Clipe longo",
                "status": "done",
                "output_path": str(clip_mp4),
                "publish": {"video": str(pub_mp4)},
            }
        }
    }), encoding="utf-8")

    calls = {"exists": [], "is_dir": [], "rmtree": [], "unlink": [], "read_json": 0, "write_json_atomic": 0}
    real_exists = server.path_exists
    real_is_dir = server.path_is_dir
    real_rmtree = server.path_rmtree
    real_unlink = server.path_unlink
    real_read_json = server.read_json
    real_write_json_atomic = server.write_json_atomic

    def spy_exists(p):
        calls["exists"].append(str(p))
        return real_exists(p)

    def spy_is_dir(p):
        calls["is_dir"].append(str(p))
        return real_is_dir(p)

    def spy_rmtree(p, ignore_errors=False):
        calls["rmtree"].append(str(p))
        return real_rmtree(p, ignore_errors=ignore_errors)

    def spy_unlink(p, missing_ok=True):
        calls["unlink"].append(str(p))
        return real_unlink(p, missing_ok=missing_ok)

    def spy_read_json(p):
        calls["read_json"] += 1
        return real_read_json(p)

    def spy_write_json_atomic(p, data):
        calls["write_json_atomic"] += 1
        return real_write_json_atomic(p, data)

    monkeypatch.setattr(server, "path_exists", spy_exists)
    monkeypatch.setattr(server, "path_is_dir", spy_is_dir)
    monkeypatch.setattr(server, "path_rmtree", spy_rmtree)
    monkeypatch.setattr(server, "path_unlink", spy_unlink)
    monkeypatch.setattr(server, "read_json", spy_read_json)
    monkeypatch.setattr(server, "write_json_atomic", spy_write_json_atomic)

    code, _h, body = _post(base, "/api/delete-clip", payload={"manifest": str(manifest), "clip_id": "S001"})
    assert code == 200 and body["ok"] is True
    assert not clip_dir.exists()
    assert not pub_mp4.exists()
    assert calls["read_json"] >= 1
    assert calls["write_json_atomic"] >= 1
    assert any(str(clip_dir) in p for p in calls["exists"])
    assert any(str(clip_dir) in p for p in calls["rmtree"]) or any(str(pub_mp4) in p for p in calls["unlink"])


def test_delete_clip_long_path_windows_style(live_server, monkeypatch) -> None:
    """Simula cen?rio de caminho longo: delete usa helpers long-path e remove a pasta do clipe."""
    base, _httpd, _thread, data_dir = live_server
    job_dir = data_dir / "output" / "job-long"
    clip_dir = job_dir / "shorts" / ("x" * 40)
    clip_dir.mkdir(parents=True)
    clip_mp4 = clip_dir / (("y" * 40) + ".mp4")
    clip_mp4.write_bytes(b"video")
    manifest = job_dir / "manifest.json"
    manifest.write_text(json.dumps({
        "clips": {"S001": {"status": "done", "output_path": str(clip_mp4), "publish": {}}}
    }), encoding="utf-8")

    seen = {"rmtree": [], "exists": []}
    real_exists = server.path_exists
    real_rmtree = server.path_rmtree

    monkeypatch.setattr(server, "path_exists", lambda p: (seen["exists"].append(str(p)), real_exists(p))[1])
    monkeypatch.setattr(server, "path_rmtree", lambda p, ignore_errors=False: (seen["rmtree"].append(str(p)), real_rmtree(p, ignore_errors=ignore_errors))[1])

    code, _h, body = _post(base, "/api/delete-clip", payload={"manifest": str(manifest), "clip_id": "S001"})
    assert code == 200 and body["ok"] is True
    assert not clip_dir.exists()
    assert seen["rmtree"], "delete-clip deve usar path_rmtree (long-path safe)"


def test_open_path_uses_long_path_helpers(live_server, monkeypatch) -> None:
    base, _httpd, _thread, data_dir = live_server
    target = data_dir / "output" / ("pasta_" + ("z" * 80))
    target.mkdir(parents=True)

    calls = {"exists": [], "is_file": []}
    real_exists = server.path_exists
    real_is_file = server.path_is_file

    monkeypatch.setattr(server, "path_exists", lambda p: (calls["exists"].append(str(p)), real_exists(p))[1])
    monkeypatch.setattr(server, "path_is_file", lambda p: (calls["is_file"].append(str(p)), real_is_file(p))[1])

    opened = {}

    class _P:
        def __init__(self, *args, **kwargs):
            opened["args"] = args
            opened["kwargs"] = kwargs

    monkeypatch.setattr(server.subprocess, "Popen", _P)

    code, _h, body = _post(base, "/api/open-path", payload={"path": str(target)})
    assert code == 200 and body["ok"] is True
    assert calls["exists"], "open-path deve usar path_exists (long-path safe)"
    assert calls["is_file"], "open-path deve usar path_is_file (long-path safe)"
    assert opened["args"][0][0] in ("explorer", "xdg-open", "open")


def test_open_path_missing_uses_long_path_helper(live_server, monkeypatch) -> None:
    base, _httpd, _thread, data_dir = live_server
    missing = data_dir / "output" / ("nao_existe_" + ("n" * 80))
    calls = []
    real_exists = server.path_exists
    monkeypatch.setattr(server, "path_exists", lambda p: (calls.append(str(p)), real_exists(p))[1])

    code, _h, body = _post(base, "/api/open-path", payload={"path": str(missing)})
    assert code == 404
    assert calls, "open-path deve consultar exist?ncia via helper long-path"

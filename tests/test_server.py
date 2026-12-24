from __future__ import annotations

import json
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

import server
from cortes import __version__
from cortes.utils.deps import DepStatus


@pytest.fixture
def live_server(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("CORTES_DATA_DIR", str(data_dir))
    for key in ("CORTES_ASSETS_DIR", "CORTES_BGM_DIR", "CORTES_FRONTEND_DIR"):
        monkeypatch.delenv(key, raising=False)
    server._refresh_paths(data_dir=str(data_dir))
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


def _request(base: str, path: str, *, method: str = "GET", headers: dict[str, str] | None = None, payload: dict | None = None):
    data = None
    req_headers = dict(headers or {})
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = Request(base + path, data=data, headers=req_headers, method=method)
    try:
        with urlopen(req, timeout=5) as resp:
            raw = resp.read()
            return resp.status, dict(resp.headers), json.loads(raw.decode("utf-8")) if raw else {}
    except HTTPError as e:
        raw = e.read()
        return e.code, dict(e.headers), json.loads(raw.decode("utf-8")) if raw else {}


def test_health_reflects_service_and_engines(live_server, monkeypatch) -> None:
    base, httpd, _thread, data_dir = live_server
    monkeypatch.setattr(server, "quick_engine_status", lambda: {"ffmpeg": True, "ffprobe": True, "yt-dlp": True})
    origin = f"http://127.0.0.1:{httpd.server_address[1]}"
    code, headers, body = _request(base, "/health", headers={"Origin": origin})
    assert code == 200
    assert headers.get("Access-Control-Allow-Origin") == origin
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
    assert code2 == 200 and "Access-Control-Allow-Origin" not in headers2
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


def test_shutdown_requires_token_and_idle(live_server, monkeypatch) -> None:
    base, _httpd, thread, _data = live_server
    monkeypatch.setenv("CORTES_CONTROL_TOKEN", "segredo-local")

    code, _h, body = _request(base, "/api/shutdown", method="POST", headers={"X-Cortes-Token": "errado"}, payload={})
    assert code == 403 and body.get("error")
    assert thread.is_alive()

    server._jobs["job-1"] = {"job_id": "job-1", "status": "running"}
    code, _h, body = _request(base, "/api/shutdown", method="POST", headers={"X-Cortes-Token": "segredo-local"}, payload={})
    assert code == 409
    assert "job" in body.get("error", "").lower()
    assert thread.is_alive()

    server._jobs["job-1"]["status"] = "cancelled"
    code, _h, body = _request(base, "/api/shutdown", method="POST", headers={"X-Cortes-Token": "segredo-local"}, payload={})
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

    code, _h, body = _request(base, "/api/cancel", method="POST", payload={})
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

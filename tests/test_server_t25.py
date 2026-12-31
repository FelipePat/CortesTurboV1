from __future__ import annotations

import json
import os
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

import server

TEST_TOKEN = "token-t25"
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


def _request(base: str, path: str, *, method: str = "GET", headers: dict[str, str] | None = None, payload: dict | None = None, raw: bytes | None = None, text: bool = False):
    data = raw
    req_headers = dict(headers or {})
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = Request(base + path, data=data, headers=req_headers, method=method)
    try:
        with urlopen(req, timeout=5) as resp:
            body = resp.read()
            return resp.status, dict(resp.headers), (body.decode("utf-8", errors="replace") if text else (json.loads(body.decode("utf-8")) if body else {}))
    except HTTPError as e:
        body = e.read()
        return e.code, dict(e.headers), (body.decode("utf-8", errors="replace") if text else (json.loads(body.decode("utf-8")) if body else {}))


def _post(base: str, path: str, *, payload: dict | None = None, token: str | None = TEST_TOKEN, origin=_DEFAULT, content_type: str | None = "application/json", extra_headers: dict[str, str] | None = None):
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


def _fetch_raw(base: str, path: str, headers: dict[str, str] | None = None):
    req = Request(base + path, headers=dict(headers or {}))
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except HTTPError as e:
        return e.code, dict(e.headers), e.read()


def _make_manifest(data_dir: Path, name: str = "job-t25") -> Path:
    job_dir = data_dir / "output" / name
    clip_dir = job_dir / "shorts" / "001_clip"
    clip_dir.mkdir(parents=True, exist_ok=True)
    clip_mp4 = clip_dir / "001_clip.mp4"
    clip_mp4.write_bytes(b"video")
    manifest = job_dir / "manifest.json"
    manifest.write_text(json.dumps({
        "schema": 1,
        "job_id": name,
        "url": "https://www.youtube.com/watch?v=abc123",
        "config": {},
        "clips": {
            "S001": {"category": "short", "title": "Clipe", "status": "done", "output_path": str(clip_mp4), "publish": {}}
        }
    }, ensure_ascii=False), encoding="utf-8")
    return manifest

def test_range_single_byte_and_not_found(live_server) -> None:
    base, _httpd, _thread, data_dir = live_server
    (data_dir / "output" / "bytes.bin").write_bytes(b"abcde")
    code, headers, body = _fetch_raw(base, "/output/bytes.bin", {"Range": "bytes=0-0"})
    assert code == 206
    assert body == b"a"
    assert _header(headers, "Content-Range") == "bytes 0-0/5"
    assert _header(headers, "Content-Length") == "1"

    code, headers, body = _fetch_raw(base, "/output/bytes.bin", {"Range": "bytes=4-4"})
    assert code == 206 and body == b"e"
    assert _header(headers, "Content-Range") == "bytes 4-4/5"

    code, headers, body = _fetch_raw(base, "/output/nope.bin", {"Range": "bytes=0-1"})
    assert code == 404
    assert body  # json error


def test_output_traversal_blocked(live_server) -> None:
    base, _httpd, _thread, data_dir = live_server
    secret = data_dir.parent / "secret.txt"
    secret.write_text("segredo", encoding="utf-8")
    inside = data_dir / "output" / "ok.txt"
    inside.write_text("ok", encoding="utf-8")

    # sanity
    code, _h, body = _fetch_raw(base, "/output/ok.txt")
    assert code == 200 and body == b"ok"

    for bad in (
        "/output/../secret.txt",
        "/output/%2e%2e/secret.txt",
        "/output/..%2fsecret.txt",
        "/output/sub/../../secret.txt",
    ):
        code, _h, body = _fetch_raw(base, bad)
        assert code in (403, 404), (bad, code, body)
        assert b"segredo" not in body

    # direct absolute-like path is not served under /output route
    code, _h, body = _fetch_raw(base, "/output/C:/Windows/win.ini")
    assert code in (403, 404)

def test_open_path_rejects_outside_data_dir(live_server) -> None:
    base, _httpd, _thread, data_dir = live_server
    outside = data_dir.parent / "fora.txt"
    outside.write_text("x", encoding="utf-8")
    inside = data_dir / "output" / "ok.txt"
    inside.write_text("ok", encoding="utf-8")

    for bad in (
        str(outside),
        str(data_dir / "output" / ".." / ".." / "fora.txt"),
        "../fora.txt",
        "output/../../fora.txt",
    ):
        code, _h, body = _post(base, "/api/open-path", payload={"path": bad})
        assert code == 400, (bad, code, body)
        assert outside.exists()

    # missing inside data dir is 404
    code, _h, body = _post(base, "/api/open-path", payload={"path": "output/nao-existe"})
    assert code == 404


def test_delete_clip_rejects_invalid_manifest_and_missing_clip(live_server) -> None:
    base, _httpd, _thread, data_dir = live_server
    outside_manifest = data_dir.parent / "manifest.json"
    outside_manifest.write_text("{}", encoding="utf-8")

    for bad in (
        str(outside_manifest),
        "../manifest.json",
        "output/../manifest.json",
        "output/sub/../../manifest.json",
    ):
        code, _h, body = _post(base, "/api/delete-clip", payload={"manifest": bad, "clip_id": "S001"})
        assert code == 400, (bad, code, body)

    # valid manifest but missing clip
    manifest = _make_manifest(data_dir)
    code, _h, body = _post(base, "/api/delete-clip", payload={"manifest": str(manifest), "clip_id": "S999"})
    assert code == 404

    # invalid manifest json
    bad_manifest = data_dir / "output" / "job-t25" / "manifest.json"
    bad_manifest.write_text("{broken", encoding="utf-8")
    code, _h, body = _post(base, "/api/delete-clip", payload={"manifest": str(bad_manifest), "clip_id": "S001"})
    assert code == 400


def test_delete_clip_does_not_delete_outside_output_paths(live_server) -> None:
    base, _httpd, _thread, data_dir = live_server
    outside_dir = data_dir.parent / "outside_dir"
    outside_dir.mkdir(parents=True, exist_ok=True)
    outside_file = outside_dir / "victim.mp4"
    outside_file.write_bytes(b"victim")
    outside_pub = data_dir.parent / "victim_pub.mp4"
    outside_pub.write_bytes(b"victim")

    job_dir = data_dir / "output" / "job-evil"
    job_dir.mkdir(parents=True, exist_ok=True)
    manifest = job_dir / "manifest.json"
    manifest.write_text(json.dumps({
        "clips": {
            "S001": {
                "category": "short",
                "title": "Evil",
                "status": "done",
                "output_path": str(outside_file),
                "publish": {"video": str(outside_pub)},
            }
        }
    }), encoding="utf-8")

    code, _h, body = _post(base, "/api/delete-clip", payload={"manifest": str(manifest), "clip_id": "S001"})
    # endpoint pode retornar 200 (marca deleted) mas NÃO deve apagar fora do output
    assert code == 200, (code, body)
    assert outside_file.exists(), "não deve apagar arquivo fora de output/"
    assert outside_dir.exists(), "não deve apagar dir fora de output/"
    assert outside_pub.exists(), "não deve apagar publish fora de output/"
    # manifest é atualizado (comportamento atual) - apenas confirma que não houve traversal de delete
    saved = json.loads(manifest.read_text(encoding="utf-8"))
    assert saved["clips"]["S001"]["status"] == "deleted"

def test_run_and_resume_return_409_when_job_running(live_server, tmp_path: Path) -> None:
    base, _httpd, _thread, data_dir = live_server
    src = tmp_path / "src.mp4"
    src.write_bytes(b"fake")
    gemini = "## Shorts (9:16)\n- Titulo: T\n  Tempo: 00:00 - 00:05\n"
    manifest = _make_manifest(data_dir, name="job-resume-409")

    with server._job_lock:
        server._jobs["running1"] = {
            "job_id": "running1",
            "status": "running",
            "phase": "rendering",
            "started_at": server.now_iso(),
            "manifest": str(manifest),
            "layout": "",
        }
    try:
        status, _h, body = _post(base, "/api/run", payload={
            "source_file": str(src),
            "gemini_text": gemini,
            "only": "all",
        })
        assert status == 409, (status, body)
        assert "execu" in str(body.get("error", "")).lower()

        status, _h, body = _post(base, "/api/resume", payload={"manifest": str(manifest)})
        assert status == 409, (status, body)
        assert "execu" in str(body.get("error", "")).lower()
    finally:
        with server._job_lock:
            server._jobs.pop("running1", None)

def test_persist_and_reconcile_job_state(live_server) -> None:
    base, _httpd, _thread, data_dir = live_server
    manifest = _make_manifest(data_dir, name="job-persist")
    state_path = data_dir / "jobs" / "job_state.json"

    # persist writes schema and jobs
    with server._job_lock:
        server._jobs.clear()
        server._jobs["j1"] = {
            "job_id": "j1",
            "status": "running",
            "manifest": str(manifest),
            "phase": "rendering",
            "started_at": "2026-01-01T00:00:00Z",
            "processed": 1,
            "total": 3,
        }
    server._persist_jobs_state()
    assert state_path.exists()
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["schema"] == 1
    assert saved["jobs"]["j1"]["status"] == "running"
    assert saved["jobs"]["j1"]["manifest"] == str(manifest)

    # simulate reboot: load should mark running as interrupted
    with server._job_lock:
        server._jobs.clear()
    server._load_jobs_state()
    with server._job_lock:
        j1 = dict(server._jobs["j1"])
    assert j1["status"] == "interrupted"
    assert j1["phase"] == "interrupted"
    assert (j1.get("error") or "").strip()
    assert "retomar" in (j1.get("error") or "").lower()
    assert j1.get("interrupted_at")
    assert j1.get("eta_sec") is None

    # active endpoint exposes interrupted job for resume
    status, _h, body = _request(base, "/api/jobs/active")
    assert status == 200
    assert body["busy"] is True
    assert body["job"]["job_id"] == "j1"
    assert body["job"]["status"] == "interrupted"


def test_load_jobs_state_tolerates_corrupt_or_invalid(live_server) -> None:
    _base, _httpd, _thread, data_dir = live_server
    state_path = data_dir / "jobs" / "job_state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)

    with server._job_lock:
        server._jobs.clear()
        server._jobs["keep"] = {"job_id": "keep", "status": "done"}

    # corrupt json
    state_path.write_text("{broken", encoding="utf-8")
    server._load_jobs_state()
    with server._job_lock:
        assert "keep" in server._jobs  # unchanged on parse error

    # invalid structure
    state_path.write_text(json.dumps({"schema": 1, "jobs": []}), encoding="utf-8")
    server._load_jobs_state()
    with server._job_lock:
        assert "keep" in server._jobs

    # missing jobs key
    state_path.write_text(json.dumps({"schema": 1}), encoding="utf-8")
    server._load_jobs_state()
    with server._job_lock:
        assert "keep" in server._jobs


def test_interrupted_job_without_manifest_not_active(live_server) -> None:
    base, _httpd, _thread, data_dir = live_server
    state_path = data_dir / "jobs" / "job_state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps({
        "schema": 1,
        "jobs": {
            "orphan": {
                "job_id": "orphan",
                "status": "running",
                "manifest": "",  # sem manifest -> não deve aparecer como active
                "phase": "rendering",
            }
        }
    }), encoding="utf-8")

    with server._job_lock:
        server._jobs.clear()
    server._load_jobs_state()

    with server._job_lock:
        assert server._jobs["orphan"]["status"] == "interrupted"

    status, _h, body = _request(base, "/api/jobs/active")
    assert status == 200
    assert body["busy"] is False
    assert body["job"] is None

def test_output_host_guard_and_cors(live_server) -> None:
    base, httpd, _thread, data_dir = live_server
    (data_dir / "output" / "a.txt").write_text("ok", encoding="utf-8")
    port = httpd.server_address[1]

    # Host inválido bloqueia GET /output
    code, _h, body = _request(base, "/output/a.txt", headers={"Host": "evil.example"})
    assert code == 403

    # Origin externa não recebe CORS em /output
    code, headers, body = _fetch_raw(base, "/output/a.txt", {"Origin": "http://evil.example"})
    assert code == 200
    assert body == b"ok"
    assert _header(headers, "Access-Control-Allow-Origin") is None

    # Resposta de arquivo estático não precisa expor CORS; importante: não vazar para origem externa.
    code, headers, body = _fetch_raw(base, "/output/a.txt", {"Origin": f"http://127.0.0.1:{port}"})
    assert code == 200
    assert body == b"ok"


def test_frontend_traversal_blocked(live_server) -> None:
    base, _httpd, _thread, data_dir = live_server
    # tenta escapar do frontend dir
    for bad in (
        "/frontend/../server.py",
        "/frontend/%2e%2e/server.py",
        "/frontend/..%5cserver.py",
    ):
        code, _h, body = _fetch_raw(base, bad)
        assert code in (403, 404), (bad, code)
        assert b"def do_POST" not in body


def test_open_path_missing_required_and_delete_missing_fields(live_server) -> None:
    base, _httpd, _thread, _data_dir = live_server
    code, _h, body = _post(base, "/api/open-path", payload={})
    assert code == 400
    code, _h, body = _post(base, "/api/delete-clip", payload={"manifest": "output/x/manifest.json"})
    assert code == 400
    code, _h, body = _post(base, "/api/delete-clip", payload={"clip_id": "S001"})
    assert code == 400

def test_read_json_body_invalid_content_length_unit() -> None:
    class FakeHeaders:
        def __init__(self, cl):
            self._cl = cl
        def get(self, k, default=None):
            if k.lower() == "content-length":
                return self._cl
            return default
    class FakeRfile:
        def read(self, n=-1):
            return b"{}"

    h = type("H", (), {"headers": FakeHeaders("abc"), "rfile": FakeRfile(), "close_connection": False})()
    with pytest.raises(ValueError) as exc:
        server._read_json_body(h)
    assert "content-length" in str(exc.value).lower()
    assert h.close_connection is True

    h2 = type("H", (), {"headers": FakeHeaders("-1"), "rfile": FakeRfile(), "close_connection": False})()
    with pytest.raises(ValueError):
        server._read_json_body(h2)
    assert h2.close_connection is True


def test_post_host_mismatch_rejected(live_server) -> None:
    base, httpd, _thread, _data_dir = live_server
    port = httpd.server_address[1]
    code, _h, body = _request(
        base,
        "/api/cancel",
        method="POST",
        headers={
            "Host": f"127.0.0.1:{port + 9}",
            "Origin": base,
            "Content-Type": "application/json",
            "X-Cortes-Token": TEST_TOKEN,
        },
        raw=b"{}",
    )
    assert code == 403

def test_symlink_escape_blocked_when_supported(live_server) -> None:
    base, _httpd, _thread, data_dir = live_server
    outside = data_dir.parent / "outside_secret.txt"
    outside.write_text("TOPSECRET", encoding="utf-8")

    link = data_dir / "output" / "leak.txt"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError) as e:
        pytest.skip(f"symlink não suportado neste ambiente: {e}")

    # GET /output/leak.txt deve resolver para fora e bloquear
    code, _h, body = _fetch_raw(base, "/output/leak.txt")
    assert code in (403, 404)
    assert b"TOPSECRET" not in body

    # open-path também deve bloquear symlink que escapa DATA_DIR
    code, _h, body = _post(base, "/api/open-path", payload={"path": "output/leak.txt"})
    assert code == 400
    assert outside.exists()

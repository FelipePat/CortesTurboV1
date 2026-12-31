from __future__ import annotations

import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

import server

TEST_TOKEN = "token-split-test"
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
        yield base, data_dir
    finally:
        server._jobs.clear()
        server._jobs.update(saved_jobs)
        if thread.is_alive():
            httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        server._CONTROL_TOKEN = saved_token
        server._CONTROL_TOKEN_EPHEMERAL = saved_ephemeral


def _post(base: str, path: str, *, payload: dict | None = None, token: str | None = TEST_TOKEN, origin=_DEFAULT):
    headers: dict[str, str] = {}
    if origin is _DEFAULT:
        headers["Origin"] = base
    elif origin is not None:
        headers["Origin"] = origin
    headers["Content-Type"] = "application/json"
    if token is not None:
        headers["X-Cortes-Token"] = token
    raw = json.dumps({} if payload is None else payload).encode("utf-8")
    req = Request(base + path, data=raw, headers=headers, method="POST")
    try:
        with urlopen(req, timeout=5) as resp:
            body = resp.read(); status = resp.status
    except HTTPError as e:
        body = e.read(); status = e.code
    return status, json.loads(body.decode("utf-8")) if body else {}


def test_api_rejects_invalid_short_layout(live_server, tmp_path: Path) -> None:
    base, _ = live_server
    src = tmp_path / "src.mp4"; src.write_bytes(b"fake")
    status, body = _post(base, "/api/parse", payload={
        "source_file": str(src), "gemini_text": "## Shorts (9:16)\n- T: a\n  Tempo: 00:00 - 00:05", "short_layout": "diagonal"
    })
    assert status == 400
    assert "short_layout" in str(body.get("error", ""))


def test_api_rejects_invalid_short_layout_bottom(live_server, tmp_path: Path) -> None:
    base, _ = live_server
    src = tmp_path / "src.mp4"; src.write_bytes(b"fake")
    status, body = _post(base, "/api/parse", payload={
        "source_file": str(src), "gemini_text": "## Shorts (9:16)\n- T: a\n  Tempo: 00:00 - 00:05", "short_layout_bottom": "video"
    })
    assert status == 400
    assert "short_layout_bottom" in str(body.get("error", ""))


def test_api_rejects_invalid_short_bottom_color(live_server, tmp_path: Path) -> None:
    base, _ = live_server
    src = tmp_path / "src.mp4"; src.write_bytes(b"fake")
    status, body = _post(base, "/api/parse", payload={
        "source_file": str(src), "gemini_text": "## Shorts (9:16)\n- T: a\n  Tempo: 00:00 - 00:05", "short_bottom_color": "red;rm -rf"
    })
    assert status == 400
    assert "short_bottom_color" in str(body.get("error", ""))


def test_api_rejects_broll_dir_outside_data_dir(live_server, tmp_path: Path) -> None:
    base, data_dir = live_server
    outside = data_dir.parent / "outside_broll"
    outside.mkdir()
    src = tmp_path / "src.mp4"; src.write_bytes(b"fake")
    status, body = _post(base, "/api/parse", payload={
        "source_file": str(src), "gemini_text": "## Shorts (9:16)\n- T: a\n  Tempo: 00:00 - 00:05", "broll_dir": str(outside)
    })
    assert status == 400
    assert "broll_dir" in str(body.get("error", ""))


def test_api_accepts_valid_split_payload(live_server, tmp_path: Path) -> None:
    base, data_dir = live_server
    broll = data_dir / "assets" / "broll"
    broll.mkdir(parents=True, exist_ok=True)
    (broll / "bg.mp4").write_bytes(b"fake")
    src = tmp_path / "src.mp4"; src.write_bytes(b"fake")
    gemini = "## Shorts (9:16)\n- Título: Teste\n  Tempo: 00:00 - 00:05\n"
    status, body = _post(base, "/api/parse", payload={
        "source_file": str(src),
        "gemini_text": gemini,
        "short_layout": "split_top",
        "short_layout_bottom": "broll",
        "broll_dir": "assets/broll",
        "short_title": "Meu titulo",
        "short_title_fontsize": 72,
        "short_bottom_color": "#112233",
    })
    # parse dry-run will proceed (may warn about ffprobe/source) but should not be 400 for layout
    assert status != 400 or "short_layout" not in str(body.get("error", ""))

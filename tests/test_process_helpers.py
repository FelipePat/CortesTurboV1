from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from launcher.process import (
    ServerBusyError,
    ServerStartError,
    SingleInstance,
    get_health,
    http_json,
    pick_free_port,
    request_shutdown,
    terminate_process,
    wait_for_pid_exit,
)


class _ShutdownHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # noqa: A003
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        state = self.server.state  # type: ignore[attr-defined]
        state["calls"] = state.get("calls", 0) + 1
        if self.path != "/api/shutdown":
            body = {"ok": False, "error": "not found"}
            status = 404
        elif self.headers.get("X-Cortes-Token") != "good":
            body = {"ok": False, "error": "token inválido"}
            status = 401
        elif self.headers.get("X-Cortes-Busy") == "1":
            body = {"ok": False, "error": "Há um job em execução."}
            status = 409
        else:
            body = {"ok": True}
            status = 200
        raw = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass


@pytest.fixture
def shutdown_server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _ShutdownHandler)
    httpd.state = {"calls": 0}  # type: ignore[attr-defined]
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}", httpd
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_http_json_get_and_connection_error(serve_dir, tmp_path: Path) -> None:
    root = tmp_path / "www"
    root.mkdir()
    (root / "health.json").write_text(json.dumps({"ok": True}), encoding="utf-8")
    base, _ = serve_dir(root)
    code, body = http_json(base + "/health.json")
    assert code == 200
    assert body == {"ok": True}

    code, body = http_json(base + "/health.json", method="POST", payload={"a": 1})
    assert code in {200, 501}
    assert code != 0

    code, body = http_json("http://127.0.0.1:1/inexistente", timeout=0.5)
    assert (code, body) == (0, None)


def test_get_health_requires_service_marker(serve_dir, tmp_path: Path) -> None:
    root = tmp_path / "www"
    root.mkdir()
    (root / "health").write_text(json.dumps({"ok": True, "service": "cortes-turbo", "busy": False}), encoding="utf-8")
    base, _ = serve_dir(root)
    health = get_health(base)
    assert health is not None and health["service"] == "cortes-turbo"

    (root / "health").write_text(json.dumps({"ok": True, "service": "outro"}), encoding="utf-8")
    assert get_health(base) is None

    (root / "health").unlink()
    assert get_health(base) is None


def test_request_shutdown_success_and_bad_token(shutdown_server) -> None:
    base, httpd = shutdown_server
    assert request_shutdown(base, "good", timeout=2.0) is True

    with pytest.raises(ServerStartError):
        request_shutdown(base, "errado", timeout=2.0)
    assert httpd.state["calls"] >= 2


def test_request_shutdown_busy_raises(monkeypatch) -> None:
    def fake_http_json(url, **kwargs):
        assert url.endswith("/api/shutdown")
        assert kwargs["method"] == "POST"
        assert kwargs["headers"]["X-Cortes-Token"] == "tok"
        return 409, {"ok": False, "error": "job em execução"}

    monkeypatch.setattr("launcher.process.http_json", fake_http_json)
    with pytest.raises(ServerBusyError):
        request_shutdown("http://127.0.0.1:8123", "tok")


def test_request_shutdown_unreachable_is_idempotent() -> None:
    assert request_shutdown("http://127.0.0.1:1", "token", timeout=0.5) is True


def test_pick_free_port_skips_occupied() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        busy_port = occupied.getsockname()[1]
        picked = pick_free_port(busy_port, attempts=5)
        assert picked != busy_port
        assert busy_port < picked <= busy_port + 4
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as check:
            check.bind(("127.0.0.1", picked))


def test_single_instance_mutex_blocks_second_windows() -> None:
    name = f"Local\\CortesTURBO_pytest_{os.getpid()}_{threading.get_ident()}"
    first = SingleInstance(name)
    second = SingleInstance(name)
    assert first.acquire() is True
    try:
        if os.name == "nt":
            assert second.acquire() is False
        first.release()
        if os.name == "nt":
            assert second.acquire() is True
    finally:
        first.release()
        second.release()


def test_wait_for_pid_exit_and_terminate_process() -> None:
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.4)"])
    try:
        assert wait_for_pid_exit(proc.pid, timeout=5.0) is True
        assert proc.wait(timeout=5) == 0
    finally:
        terminate_process(proc)

    assert wait_for_pid_exit(0, timeout=0.2) is True
    assert wait_for_pid_exit(999999, timeout=0.3) is True

    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    terminate_process(sleeper, timeout=3.0)
    assert sleeper.poll() is not None

from __future__ import annotations

import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _heavy_tests_enabled() -> bool:
    value = (os.environ.get("CORTES_HEAVY_TESTS") or "").strip().lower()
    return value in {"1", "true", "yes", "on"}


def _heavy_explicitly_selected(config: pytest.Config) -> bool:
    markexpr = (getattr(config.option, "markexpr", "") or "").lower()
    # Habilita quando o usuário selecionou explicitamente o marker.
    return "heavy" in markexpr or "online" in markexpr


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if _heavy_tests_enabled() or _heavy_explicitly_selected(config):
        return
    skip_heavy = pytest.mark.skip(
        reason=(
            "teste heavy/online desabilitado por padrão; "
            "habilite com CORTES_HEAVY_TESTS=1 (ou selecione -m heavy/online explicitamente)."
        )
    )
    for item in items:
        keywords = item.keywords
        if "heavy" in keywords or "online" in keywords:
            item.add_marker(skip_heavy)


class _StaticRangeHandler(BaseHTTPRequestHandler):
    server_version = "CortesTestHTTP/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        return

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        rel = unquote(parsed.path or "/").lstrip("/")
        root: Path = self.server.root  # type: ignore[attr-defined]
        log: list[dict[str, Any]] = self.server.request_log  # type: ignore[attr-defined]
        log.append({"path": parsed.path, "range": self.headers.get("Range", "")})
        target = (root / rel).resolve()
        try:
            target.relative_to(root.resolve())
        except ValueError:
            self.send_error(403)
            return
        if not target.is_file():
            self.send_error(404)
            return
        data = target.read_bytes()
        total = len(data)
        range_header = self.headers.get("Range", "")
        status = 200
        start = 0
        end = total - 1
        if range_header:
            m = re.fullmatch(r"bytes=(\d+)-(\d*)", range_header.strip())
            if not m:
                self.send_error(416)
                return
            start = int(m.group(1))
            if start >= total:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{total}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if m.group(2):
                end = min(int(m.group(2)), total - 1)
            status = 206
        body = data[start : end + 1] if status == 206 else data
        self.send_response(status)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Type", "application/octet-stream")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


@pytest.fixture
def serve_dir():
    """Fábrica de servidor HTTP local com suporte a Range e log de requisições."""
    servers: list[tuple[ThreadingHTTPServer, threading.Thread]] = []

    def _serve(root: Path) -> tuple[str, ThreadingHTTPServer]:
        root = Path(root).resolve()
        root.mkdir(parents=True, exist_ok=True)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _StaticRangeHandler)
        httpd.root = root  # type: ignore[attr-defined]
        httpd.request_log = []  # type: ignore[attr-defined]
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        servers.append((httpd, thread))
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        return base, httpd

    yield _serve

    for httpd, thread in servers:
        try:
            httpd.shutdown()
        except Exception:  # noqa: BLE001
            pass
        try:
            httpd.server_close()
        except Exception:  # noqa: BLE001
            pass
        thread.join(timeout=5)

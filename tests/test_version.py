from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

import cortes
import server
from launcher import __version__ as LAUNCHER_VERSION
from launcher.app import _parse_args as launcher_parse_args

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def version_server(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("CORTES_DATA_DIR", str(data_dir))
    for key in ("CORTES_ASSETS_DIR", "CORTES_BGM_DIR", "CORTES_FRONTEND_DIR"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(server, "quick_engine_status", lambda: {"ffmpeg": True, "ffprobe": True, "yt-dlp": True})
    saved = {
        name: getattr(server, name)
        for name in ("DATA_DIR", "OUTPUT_DIR", "ASSETS_MUSICAS_DIR", "JOBS_DIR", "FRONTEND_DIR", "_paths")
    }
    server._refresh_paths(data_dir=str(data_dir))
    server._paths.ensure_data_dirs()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        for name, value in saved.items():
            setattr(server, name, value)


def _get(url: str) -> tuple[int, dict[str, str], str]:
    try:
        with urlopen(url, timeout=5) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", errors="replace")
    except HTTPError as e:
        return e.code, dict(e.headers), e.read().decode("utf-8", errors="replace")


def test_package_versions_are_equal_and_stable() -> None:
    assert cortes.__version__ == LAUNCHER_VERSION
    assert re.fullmatch(r"\d+\.\d+\.\d+", cortes.__version__)


def test_cli_version_flag_prints_package_version() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "cortes", "--version"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert cortes.__version__ in (proc.stdout or "")
    assert "Traceback" not in (proc.stderr or "")


def test_launcher_version_flag_prints_package_version(capsys) -> None:
    with pytest.raises(SystemExit) as exc:
        launcher_parse_args(["--version"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert cortes.__version__ in out
    assert LAUNCHER_VERSION in out


def test_index_html_has_no_hardcoded_version_and_renders_placeholder() -> None:
    raw = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert server.VERSION_PLACEHOLDER in raw
    assert cortes.__version__ not in raw
    assert not re.search(r"\bv\d+\.\d+\.\d+\b", raw)
    assert "ATUALIZAÇÃO A CADA 1,2 SEGUNDOS" in raw
    assert "3 SEGUNDOS" not in raw

    rendered = server._render_index_html(raw.encode("utf-8")).decode("utf-8")
    assert server.VERSION_PLACEHOLDER not in rendered
    assert f"v{cortes.__version__}" in rendered

    js = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
    assert "setTimeout(poll, 1200)" in js


def test_health_ui_and_root_fallback_show_same_version(version_server: str, monkeypatch, tmp_path: Path) -> None:
    base = version_server
    code, _headers, health_text = _get(base + "/health")
    assert code == 200
    health = json.loads(health_text)
    assert health["version"] == cortes.__version__

    code, _headers, html = _get(base + "/")
    assert code == 200
    assert f"v{cortes.__version__}" in html
    assert server.VERSION_PLACEHOLDER not in html

    # Fallback de "/" quando index.html não existe: nunca "v0.1".
    monkeypatch.setattr(server, "FRONTEND_DIR", tmp_path / "frontend-ausente")
    code, _headers, fallback_text = _get(base + "/")
    assert code == 200
    fallback = json.loads(fallback_text)
    assert fallback["ok"] is True
    assert fallback["service"] == "CortesTURBO local"
    assert fallback["version"] == cortes.__version__
    assert fallback["version"] != "v0.1"


def test_server_and_frontend_have_no_legacy_hardcoded_versions() -> None:
    server_src = (ROOT / "server.py").read_text(encoding="utf-8")
    assert '"v0.1"' not in server_src
    assert "0.6.5" not in server_src
    for rel in ("frontend/index.html", "frontend/app.js", "frontend/style.css"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "0.6.5" not in text, rel
        assert "v0.1" not in text, rel

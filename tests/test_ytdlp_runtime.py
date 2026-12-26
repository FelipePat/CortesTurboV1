from __future__ import annotations

from pathlib import Path

from cortes.download.ytdlp import download_source, get_video_info, summarize_ytdlp_error
from cortes.utils.deps import check_js_runtime
from cortes.utils.subprocessx import CmdResult


def test_get_video_info_includes_js_runtime(monkeypatch):
    captured = {}

    def fake_detect():
        return "node"

    def fake_run(cmd, timeout=180):
        captured["cmd"] = cmd
        captured["timeout"] = timeout
        return CmdResult(cmd=cmd, returncode=0, stdout='{"id":"abc","title":"t"}', stderr="")

    monkeypatch.setattr("cortes.download.ytdlp.detect_js_runtime", fake_detect)
    monkeypatch.setattr("cortes.download.ytdlp.run_cmd", fake_run)

    info, res = get_video_info("https://www.youtube.com/watch?v=abc")

    assert res.ok
    assert info["id"] == "abc"
    assert "--js-runtimes" in captured["cmd"]
    idx = captured["cmd"].index("--js-runtimes")
    assert captured["cmd"][idx + 1] == "node"


def test_download_source_includes_js_runtime_and_returns_path(monkeypatch, tmp_path: Path):
    captured = {}

    def fake_detect():
        return "node"

    def fake_run(cmd, timeout=3600):
        captured["cmd"] = cmd
        out = tmp_path / "video.mp4"
        out.write_bytes(b"mp4")
        return CmdResult(cmd=cmd, returncode=0, stdout=str(out) + "\n", stderr="")

    monkeypatch.setattr("cortes.download.ytdlp.detect_js_runtime", fake_detect)
    monkeypatch.setattr("cortes.download.ytdlp.run_cmd", fake_run)

    result = download_source("https://www.youtube.com/watch?v=abc", tmp_path)

    assert result.ok is True
    assert result.source_path == tmp_path / "video.mp4"
    cmd = captured["cmd"]
    assert "--js-runtimes" in cmd
    idx = cmd.index("--js-runtimes")
    assert cmd[idx + 1] == "node"
    # runtime arg should appear before URL
    assert idx < cmd.index("https://www.youtube.com/watch?v=abc")


def test_download_source_without_js_runtime_warns_but_runs(monkeypatch, tmp_path: Path):
    captured = {}

    def fake_detect():
        return None

    def fake_run(cmd, timeout=3600):
        captured["cmd"] = cmd
        out = tmp_path / "video.mp4"
        out.write_bytes(b"mp4")
        return CmdResult(cmd=cmd, returncode=0, stdout=str(out) + "\n", stderr="")

    monkeypatch.setattr("cortes.download.ytdlp.detect_js_runtime", fake_detect)
    monkeypatch.setattr("cortes.download.ytdlp.run_cmd", fake_run)

    result = download_source("https://www.youtube.com/watch?v=abc", tmp_path)

    assert result.ok is True
    assert "--js-runtimes" not in captured["cmd"]
    assert result.warnings
    assert any("Runtime JS" in w for w in result.warnings)


def test_download_source_error_message_is_summarized(monkeypatch, tmp_path: Path):
    def fake_detect():
        return None

    def fake_run(cmd, timeout=3600):
        stderr = (
            "WARNING: [youtube] No supported JavaScript runtime could be found. "
            "Only deno is enabled by default; to use another runtime add --js-runtimes RUNTIME[:PATH] ...\n"
            "ERROR: unable to download video data: HTTP Error 403: Forbidden"
        )
        return CmdResult(cmd=cmd, returncode=1, stdout="", stderr=stderr)

    monkeypatch.setattr("cortes.download.ytdlp.detect_js_runtime", fake_detect)
    monkeypatch.setattr("cortes.download.ytdlp.run_cmd", fake_run)

    result = download_source("https://www.youtube.com/watch?v=abc", tmp_path)

    assert result.ok is False
    assert result.error
    assert "Falha no download do YouTube" in result.error
    assert "runtime js ausente" in result.error.lower()
    assert "http 403" in result.error.lower()
    assert "Detalhe técnico:" in result.error
    # detalhe bruto preservado
    assert "No supported JavaScript runtime could be found" in result.error
    assert "HTTP Error 403: Forbidden" in result.error


def test_summarize_ytdlp_error_keeps_raw_detail():
    raw = "ERROR: unable to download video data: HTTP Error 403: Forbidden"
    msg = summarize_ytdlp_error(raw, runtime_missing=False)
    assert msg.startswith("Falha no download do YouTube:")
    assert "HTTP 403" in msg
    assert "Detalhe técnico:" in msg
    assert raw in msg


def test_check_js_runtime_reports_detected_node(monkeypatch):
    monkeypatch.setattr("cortes.utils.deps.detect_js_runtime", lambda: "node")
    monkeypatch.setattr("cortes.utils.deps.shutil.which", lambda name: r"C:\Program Files\nodejs\node.exe" if name == "node" else None)
    monkeypatch.setattr(
        "cortes.utils.deps.run_cmd",
        lambda cmd, timeout=15: CmdResult(cmd=cmd, returncode=0, stdout="v24.22.0\n", stderr=""),
    )

    status = check_js_runtime()

    assert status.ok is True
    assert status.name == "js-runtime"
    assert "node" in (status.path or "").lower()
    assert "node detectado" in status.version.lower()
    assert "v24.22.0" in status.version


def test_check_js_runtime_reports_missing(monkeypatch):
    monkeypatch.setattr("cortes.utils.deps.detect_js_runtime", lambda: None)
    monkeypatch.setattr("cortes.utils.deps.shutil.which", lambda name: None)

    status = check_js_runtime()

    assert status.ok is False
    assert status.name == "js-runtime"
    assert status.path is None
    assert "node/deno/bun" in (status.error or "")

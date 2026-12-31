from __future__ import annotations

import json
from pathlib import Path

from cortes.config import RenderConfig
from cortes.models import VideoJob
from cortes.utils.subprocessx import CmdResult


def _fake_media_deps(monkeypatch, runner, *, has_audio: bool = True, duration_sec: float = 30.0):
    from cortes.media.probe import MediaInfo

    monkeypatch.setattr(runner, "check_all", lambda: [])
    monkeypatch.setattr(runner, "missing_required", lambda statuses: [])
    monkeypatch.setattr(
        runner,
        "probe_media",
        lambda p: MediaInfo(path=Path(p), duration_sec=duration_sec, width=854, height=480, fps=30.0, has_audio=has_audio),
    )
    monkeypatch.setattr(runner, "run_cmd", lambda cmd, timeout=60: CmdResult(cmd=list(cmd), returncode=0, stdout="{}", stderr=""))
    # Evita rede/yt-dlp real nos testes.
    monkeypatch.setattr(
        runner,
        "get_video_info",
        lambda url, timeout=180: ({"id": "abc123", "title": "Video", "duration": duration_sec, "channel": "Canal", "webpage_url": url}, CmdResult(cmd=["yt-dlp"], returncode=0, stdout="{}", stderr="")),
    )

    def fake_run_ffmpeg(cmd, timeout=3600):
        out_path = Path(cmd[-1])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"mp4data")
        return CmdResult(cmd=list(cmd), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(runner, "run_ffmpeg", fake_run_ffmpeg)


def _gemini_one_short() -> str:
    return "## Shorts (9:16)\n- T?tulo: Teste curto\n  Tempo: 00:01 - 00:05\n"


def test_downloaded_source_is_deleted_after_successful_job(tmp_path: Path, monkeypatch) -> None:
    import cortes.pipeline.runner as runner
    from cortes.download.ytdlp import DownloadResult

    _fake_media_deps(monkeypatch, runner)
    out_base = tmp_path / "output"

    def fake_download_source(url: str, source_dir: Path) -> DownloadResult:
        source_dir.mkdir(parents=True, exist_ok=True)
        src = source_dir / "abc123.mp4"
        src.write_bytes(b"fake-source")
        (source_dir / "abc123.info.json").write_text("{}", encoding="utf-8")
        return DownloadResult(True, src, source_dir / "abc123.info.json", {"id": "abc123", "title": "Video", "duration": 30}, command=["yt-dlp"], warnings=[])

    monkeypatch.setattr(runner, "download_source", fake_download_source)

    cfg = RenderConfig(thumbnails_enabled=False, bgm_enabled=False, smart_crop_enabled=False, subs_enabled=False, delete_source_after_done=True)
    job = VideoJob(url="https://www.youtube.com/watch?v=abc123", gemini_text=_gemini_one_short(), source_file="", only="short")
    result = runner.run_job(job, output_base=out_base, config=cfg, dry_run=False, force=False, verbose=False)

    assert result["processed"] == 1
    assert result["failed"] == 0
    assert result["source_cleanup"]["deleted"] is True
    assert result["source_cleanup"]["reason"] == "deleted_after_success"

    manifest = json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))
    assert manifest["source_deleted"] is True
    assert manifest["source_cleanup"]["deleted"] is True

    # source dir should be empty/gone
    source_dir = Path(result["layout"]) / "source"
    remaining = list(source_dir.glob("*")) if source_dir.exists() else []
    assert remaining == []


def test_user_local_source_file_is_never_deleted(tmp_path: Path, monkeypatch) -> None:
    import cortes.pipeline.runner as runner

    _fake_media_deps(monkeypatch, runner)
    out_base = tmp_path / "output"
    external_source = tmp_path / "meus_videos" / "original.mp4"
    external_source.parent.mkdir(parents=True, exist_ok=True)
    external_source.write_bytes(b"original-do-usuario")

    cfg = RenderConfig(thumbnails_enabled=False, bgm_enabled=False, smart_crop_enabled=False, subs_enabled=False, delete_source_after_done=True)
    job = VideoJob(url="", gemini_text=_gemini_one_short(), source_file=str(external_source), only="short")
    result = runner.run_job(job, output_base=out_base, config=cfg, dry_run=False, force=False, verbose=False)

    assert result["processed"] == 1
    assert result["failed"] == 0
    assert external_source.exists(), "source local externo do usu?rio NUNCA deve ser apagado"
    assert result["source_cleanup"]["deleted"] is False
    assert result["source_cleanup"]["reason"] == "user_source_file"

    manifest = json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))
    assert manifest["source_cleanup"]["reason"] == "user_source_file"
    assert not manifest.get("source_deleted")


def test_source_not_deleted_when_job_has_failures(tmp_path: Path, monkeypatch) -> None:
    import cortes.pipeline.runner as runner
    from cortes.download.ytdlp import DownloadResult

    _fake_media_deps(monkeypatch, runner)
    out_base = tmp_path / "output"

    def fake_download_source(url: str, source_dir: Path) -> DownloadResult:
        source_dir.mkdir(parents=True, exist_ok=True)
        src = source_dir / "abc123.mp4"
        src.write_bytes(b"fake-source")
        return DownloadResult(True, src, None, {"id": "abc123", "title": "Video", "duration": 30}, command=["yt-dlp"], warnings=[])

    monkeypatch.setattr(runner, "download_source", fake_download_source)

    def failing_run_ffmpeg(cmd, timeout=3600):
        out_path = Path(cmd[-1])
        # Simula falha: n?o cria sa?da v?lida
        return CmdResult(cmd=list(cmd), returncode=1, stdout="", stderr="erro ffmpeg")

    monkeypatch.setattr(runner, "run_ffmpeg", failing_run_ffmpeg)

    cfg = RenderConfig(thumbnails_enabled=False, bgm_enabled=False, smart_crop_enabled=False, subs_enabled=False, delete_source_after_done=True)
    job = VideoJob(url="https://www.youtube.com/watch?v=abc123", gemini_text=_gemini_one_short(), source_file="", only="short")
    result = runner.run_job(job, output_base=out_base, config=cfg, dry_run=False, force=False, verbose=False)

    assert result["failed"] == 1
    assert result["source_cleanup"]["deleted"] is False
    assert result["source_cleanup"]["reason"] == "has_failures"

    # source file must remain for resume/retry
    layout_source = Path(result["layout"]) / "source" / "abc123.mp4"
    assert layout_source.exists()


def test_retry_failed_with_pending_clip_still_needs_source(tmp_path: Path, monkeypatch) -> None:
    """Regressão: retry_failed=True não deve pular clipes pendentes/não-failed na
    detecção de necessidade de fonte. Antes, needs_source retornava False e o loop
    falhava com 'Fonte do vídeo indisponível...'."""
    import json
    import cortes.pipeline.runner as runner
    from cortes.download.ytdlp import DownloadResult

    _fake_media_deps(monkeypatch, runner)
    out_base = tmp_path / "output"
    dl_calls = {"n": 0}

    def fake_download_source(url: str, source_dir: Path) -> DownloadResult:
        dl_calls["n"] += 1
        source_dir.mkdir(parents=True, exist_ok=True)
        src = source_dir / "abc123.mp4"
        src.write_bytes(b"fake-source")
        return DownloadResult(True, src, None, {"id": "abc123", "title": "Video", "duration": 30}, command=["yt-dlp"], warnings=[])

    monkeypatch.setattr(runner, "download_source", fake_download_source)

    gemini2 = """## Shorts (9:16)
- Titulo: Clip um
  Tempo: 00:01 - 00:05
- Titulo: Clip dois
  Tempo: 00:06 - 00:10
"""
    cfg = RenderConfig(thumbnails_enabled=False, bgm_enabled=False, smart_crop_enabled=False, subs_enabled=False, delete_source_after_done=False)
    job = VideoJob(url="https://www.youtube.com/watch?v=abc123", gemini_text=gemini2, source_file="", only="short")
    # primeiro run processa só S001
    result1 = runner.run_job(job, output_base=out_base, config=cfg, dry_run=False, force=False, verbose=False, only_ids={"S001"})
    assert result1["processed"] == 1
    manifest_path = Path(result1["manifest"])
    m = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert m["clips"]["S001"]["status"] == "done"
    assert "S002" not in m["clips"]

    # segundo run com retry_failed=True: S002 nunca foi processado (pending/ausente) => deve baixar fonte e renderizar
    job2 = VideoJob(url="https://www.youtube.com/watch?v=abc123", gemini_text=gemini2, source_file="", only="short")
    result2 = runner.run_job(job2, output_base=out_base, config=cfg, dry_run=False, force=False, verbose=False, retry_failed=True, layout_root=Path(result1["layout"]))
    assert result2["failed"] == 0
    assert result2["processed"] == 1
    assert result2["skipped"] == 1
    m2 = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert m2["clips"]["S002"]["status"] == "done"


def test_resume_completed_job_after_source_deleted_does_not_require_source(tmp_path: Path, monkeypatch) -> None:
    import cortes.pipeline.runner as runner
    from cortes.download.ytdlp import DownloadResult

    _fake_media_deps(monkeypatch, runner)
    out_base = tmp_path / "output"

    def fake_download_source(url: str, source_dir: Path) -> DownloadResult:
        source_dir.mkdir(parents=True, exist_ok=True)
        src = source_dir / "abc123.mp4"
        src.write_bytes(b"fake-source")
        return DownloadResult(True, src, None, {"id": "abc123", "title": "Video", "duration": 30}, command=["yt-dlp"], warnings=[])

    monkeypatch.setattr(runner, "download_source", fake_download_source)

    cfg = RenderConfig(thumbnails_enabled=False, bgm_enabled=False, smart_crop_enabled=False, subs_enabled=False, delete_source_after_done=True)
    job = VideoJob(url="https://www.youtube.com/watch?v=abc123", gemini_text=_gemini_one_short(), source_file="", only="short")
    result = runner.run_job(job, output_base=out_base, config=cfg, dry_run=False, force=False, verbose=False)
    assert result["source_cleanup"]["deleted"] is True
    assert not list((Path(result["layout"]) / "source").glob("*"))

    # Resume sem force: job j? completo, source apagado -> deve pular sem erro.
    job2 = VideoJob(url="https://www.youtube.com/watch?v=abc123", gemini_text=_gemini_one_short(), source_file="", only="short")
    result2 = runner.run_job(job2, output_base=out_base, config=cfg, dry_run=False, force=False, verbose=False, layout_root=Path(result["layout"]))
    assert result2["skipped"] == 1
    assert result2["failed"] == 0


def test_resume_incomplete_job_after_source_deleted_redownloads_when_url_available(tmp_path: Path, monkeypatch) -> None:
    """Bug real: depois de concluir e apagar a fonte (default), um novo corte/retry do mesmo
    vídeo com URL deve re-baixar a fonte automaticamente (não falhar com erro confuso)."""
    import json
    import cortes.pipeline.runner as runner
    from cortes.download.ytdlp import DownloadResult

    _fake_media_deps(monkeypatch, runner)
    out_base = tmp_path / "output"
    dl_calls = {"n": 0}

    def fake_download_source(url: str, source_dir: Path) -> DownloadResult:
        dl_calls["n"] += 1
        source_dir.mkdir(parents=True, exist_ok=True)
        src = source_dir / "abc123.mp4"
        src.write_bytes(b"fake-source")
        return DownloadResult(True, src, None, {"id": "abc123", "title": "Video", "duration": 30}, command=["yt-dlp"], warnings=[])

    monkeypatch.setattr(runner, "download_source", fake_download_source)

    # Primeiro run falha => source mantida
    def failing_run_ffmpeg(cmd, timeout=3600):
        return CmdResult(cmd=list(cmd), returncode=1, stdout="", stderr="erro ffmpeg")

    monkeypatch.setattr(runner, "run_ffmpeg", failing_run_ffmpeg)
    cfg = RenderConfig(thumbnails_enabled=False, bgm_enabled=False, smart_crop_enabled=False, subs_enabled=False, delete_source_after_done=True)
    job = VideoJob(url="https://www.youtube.com/watch?v=abc123", gemini_text=_gemini_one_short(), source_file="", only="short")
    result = runner.run_job(job, output_base=out_base, config=cfg, dry_run=False, force=False, verbose=False)
    assert result["failed"] == 1
    assert (Path(result["layout"]) / "source" / "abc123.mp4").exists()

    # Simula limpeza manual/prévia + marca manifest como apagado, e mantém clipe como failed.
    for p in (Path(result["layout"]) / "source").glob("*"):
        p.unlink()
    manifest_path = Path(result["manifest"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["source_deleted"] = True
    manifest["source_cleanup"] = {"deleted": True}
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    # Com URL disponível, deve re-baixar e concluir (não deve levantar "fonte apagada").
    def ok_run_ffmpeg(cmd, timeout=3600):
        out_path = Path(cmd[-1])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"mp4data")
        return CmdResult(cmd=list(cmd), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(runner, "run_ffmpeg", ok_run_ffmpeg)
    job2 = VideoJob(url="https://www.youtube.com/watch?v=abc123", gemini_text=_gemini_one_short(), source_file="", only="short")
    result2 = runner.run_job(job2, output_base=out_base, config=cfg, dry_run=False, force=False, verbose=False, retry_failed=True, layout_root=Path(result["layout"]))
    assert result2["failed"] == 0
    assert result2["processed"] == 1
    assert dl_calls["n"] >= 2  # baixou de novo

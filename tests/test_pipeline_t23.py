from __future__ import annotations

import json
from pathlib import Path

import pytest

from cortes.config import RenderConfig
from cortes.models import VideoJob
from cortes.utils.subprocessx import CmdResult


GEMINI_TWO_SHORTS = """## Shorts (9:16)
- Título: Primeiro corte
  Tempo: 00:01 - 00:05
- Título: Segundo corte
  Tempo: 00:06 - 00:10
"""

GEMINI_MIXED = """## Shorts (9:16)
- Título: Clip curto
  Tempo: 00:01 - 00:05

## Cortes longos (16:9)
- Título: Clip longo
  Tempo: 00:10 - 00:40
"""


def _fake_media(monkeypatch, runner, *, duration: float = 30.0, has_audio: bool = True):
    from cortes.media.probe import MediaInfo

    monkeypatch.setattr(runner, "check_all", lambda: [])
    monkeypatch.setattr(runner, "missing_required", lambda statuses: [])
    monkeypatch.setattr(
        runner,
        "probe_media",
        lambda p: MediaInfo(path=Path(p), duration_sec=duration, width=854, height=480, fps=30.0, has_audio=has_audio),
    )
    monkeypatch.setattr(runner, "run_cmd", lambda cmd, timeout=60: CmdResult(cmd=list(cmd), returncode=0, stdout="{}", stderr=""))


def _fake_ffmpeg_ok(monkeypatch, runner, calls: list[list[str]] | None = None):
    def fake_run_ffmpeg(cmd, timeout=3600):
        if calls is not None:
            calls.append(list(cmd))
        out_path = Path(cmd[-1])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"mp4data-" + out_path.name.encode())
        return CmdResult(cmd=list(cmd), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(runner, "run_ffmpeg", fake_run_ffmpeg)
    return fake_run_ffmpeg


def _base_cfg(**kw):
    defaults = dict(
        thumbnails_enabled=False,
        bgm_enabled=False,
        smart_crop_enabled=False,
        subs_enabled=False,
        delete_source_after_done=False,
    )
    defaults.update(kw)
    return RenderConfig(**defaults)


def _job(source: Path, gemini: str = GEMINI_TWO_SHORTS, only: str = "short") -> VideoJob:
    return VideoJob(url="", gemini_text=gemini, source_file=str(source), only=only)


def _make_source(tmp_path: Path) -> Path:
    source = tmp_path / "fonte.mp4"
    source.write_bytes(b"fake-source")
    return source


def _read_manifest(result: dict) -> dict:
    return json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))


# ---------------------- skip / force / retry_failed ----------------------


def test_run_job_skips_done_clip_without_force(tmp_path: Path, monkeypatch) -> None:
    import cortes.pipeline.runner as runner

    _fake_media(monkeypatch, runner)
    calls: list[list[str]] = []
    _fake_ffmpeg_ok(monkeypatch, runner, calls)
    source = _make_source(tmp_path)
    out_base = tmp_path / "output"
    job = _job(source)

    first = runner.run_job(job, output_base=out_base, config=_base_cfg(), dry_run=False)
    assert first["processed"] == 2
    assert first["skipped"] == 0
    assert first["failed"] == 0
    calls_after_first = len(calls)
    assert calls_after_first >= 2

    # segundo run: sem force, deve pular os 2 já done
    second = runner.run_job(job, output_base=out_base, config=_base_cfg(), dry_run=False, layout_root=Path(first["layout"]))
    assert second["processed"] == 0
    assert second["skipped"] == 2
    assert second["failed"] == 0
    assert len(calls) == calls_after_first  # nenhum ffmpeg novo

    manifest = _read_manifest(second)
    assert manifest["clips"]["S001"]["status"] == "done"
    assert manifest["clips"]["S002"]["status"] == "done"
    # output_path preservado
    assert Path(manifest["clips"]["S001"]["output_path"]).exists()


def test_run_job_force_reprocesses_done_clip(tmp_path: Path, monkeypatch) -> None:
    import cortes.pipeline.runner as runner

    _fake_media(monkeypatch, runner)
    calls: list[list[str]] = []
    _fake_ffmpeg_ok(monkeypatch, runner, calls)
    source = _make_source(tmp_path)
    out_base = tmp_path / "output"
    job = _job(source, gemini="""## Shorts (9:16)
- Título: Unico
  Tempo: 00:01 - 00:05
""")

    first = runner.run_job(job, output_base=out_base, config=_base_cfg(), dry_run=False)
    assert first["processed"] == 1
    out1 = Path(_read_manifest(first)["clips"]["S001"]["output_path"])
    assert out1.exists()
    size1 = out1.stat().st_size
    calls_first = len(calls)

    second = runner.run_job(job, output_base=out_base, config=_base_cfg(), dry_run=False, force=True, layout_root=Path(first["layout"]))
    assert second["processed"] == 1
    assert second["skipped"] == 0
    assert second["failed"] == 0
    assert len(calls) > calls_first  # ffmpeg rodou de novo

    manifest = _read_manifest(second)
    entry = manifest["clips"]["S001"]
    assert entry["status"] == "done"
    out2 = Path(entry["output_path"])
    assert out2.exists()
    assert out2.stat().st_size > 0
    # arquivo final continua válido (mesmo path)
    assert out2 == out1
    assert size1 > 0


def test_run_job_retry_failed_reprocesses_only_failed(tmp_path: Path, monkeypatch) -> None:
    import cortes.pipeline.runner as runner

    _fake_media(monkeypatch, runner)
    source = _make_source(tmp_path)
    out_base = tmp_path / "output"

    state = {"fail_ids": {"S001"}}

    def fake_run_ffmpeg(cmd, timeout=3600):
        out_path = Path(cmd[-1])
        # identifica o clip pelo diretório/nome (001_short / 002_short)
        cmd_str = " ".join(cmd)
        if "001_short" in cmd_str and "S001" in state["fail_ids"]:
            return CmdResult(cmd=list(cmd), returncode=1, stdout="", stderr="falha simulada S001")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"mp4data")
        return CmdResult(cmd=list(cmd), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(runner, "run_ffmpeg", fake_run_ffmpeg)

    job = _job(source)
    first = runner.run_job(job, output_base=out_base, config=_base_cfg(), dry_run=False)
    assert first["processed"] == 1
    assert first["failed"] == 1
    manifest1 = _read_manifest(first)
    assert manifest1["clips"]["S001"]["status"] == "failed"
    assert "falha simulada" in manifest1["clips"]["S001"]["error"]
    assert manifest1["clips"]["S002"]["status"] == "done"

    # retry_failed: S001 deve ser reprocessado, S002 deve pular (já done)
    state["fail_ids"] = set()  # agora passa
    calls2: list[list[str]] = []
    real_ok = fake_run_ffmpeg

    def tracking(cmd, timeout=3600):
        calls2.append(list(cmd))
        return real_ok(cmd, timeout)

    monkeypatch.setattr(runner, "run_ffmpeg", tracking)
    second = runner.run_job(job, output_base=out_base, config=_base_cfg(), dry_run=False, retry_failed=True, layout_root=Path(first["layout"]))
    assert second["failed"] == 0
    assert second["processed"] == 1
    assert second["skipped"] == 1

    # só S001 foi re-renderizado
    rendered = " ".join(" ".join(c) for c in calls2)
    assert "001_short" in rendered
    assert "002_short" not in rendered

    manifest2 = _read_manifest(second)
    assert manifest2["clips"]["S001"]["status"] == "done"
    assert manifest2["clips"]["S001"]["error"] == ""
    assert manifest2["clips"]["S002"]["status"] == "done"

# ---------------------- cancel ----------------------


def test_run_job_cancel_preserves_done_clips_and_manifest_valid(tmp_path: Path, monkeypatch) -> None:
    import cortes.pipeline.runner as runner
    import cortes.utils.subprocessx as subprocessx

    _fake_media(monkeypatch, runner)
    source = _make_source(tmp_path)
    out_base = tmp_path / "output"
    subprocessx.clear_cancel()

    ffmpeg_calls = {"n": 0}

    def fake_run_ffmpeg(cmd, timeout=3600):
        ffmpeg_calls["n"] += 1
        out_path = Path(cmd[-1])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"mp4data")
        # após o primeiro clipe renderizado com sucesso, pede cancelamento
        if ffmpeg_calls["n"] == 1:
            subprocessx.request_cancel()
        return CmdResult(cmd=list(cmd), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(runner, "run_ffmpeg", fake_run_ffmpeg)
    monkeypatch.setattr(runner, "is_cancelled", lambda: subprocessx.is_cancelled())

    try:
        result = runner.run_job(_job(source), output_base=out_base, config=_base_cfg(), dry_run=False)
    finally:
        subprocessx.clear_cancel()

    assert result["cancelled"] is True
    assert result["phase"] == "cancelled"
    assert result["processed"] == 1
    # segundo clipe não deve ter sido processado (cancelado antes do próximo)
    assert result["failed"] == 0

    manifest = _read_manifest(result)
    assert manifest["status"] == "cancelled"
    assert manifest["clips"]["S001"]["status"] == "done"
    # S002 pode estar ausente (nem iniciou) ou não-done; o importante é não estar "done" falso
    s002 = manifest["clips"].get("S002", {})
    assert s002.get("status") != "done"

    # manifest é JSON válido (já leu acima) e arquivo do clipe 1 existe
    assert Path(manifest["clips"]["S001"]["output_path"]).exists()


def test_run_job_cancel_before_first_clip_marks_cancelled(tmp_path: Path, monkeypatch) -> None:
    import cortes.pipeline.runner as runner
    import cortes.utils.subprocessx as subprocessx

    _fake_media(monkeypatch, runner)
    source = _make_source(tmp_path)
    out_base = tmp_path / "output"
    subprocessx.clear_cancel()

    # cancela já no início: is_cancelled retorna True sempre
    monkeypatch.setattr(runner, "is_cancelled", lambda: True)

    calls: list[list[str]] = []
    _fake_ffmpeg_ok(monkeypatch, runner, calls)

    try:
        result = runner.run_job(_job(source), output_base=out_base, config=_base_cfg(), dry_run=False)
    finally:
        subprocessx.clear_cancel()

    assert result["cancelled"] is True
    assert result["processed"] == 0
    assert calls == []
    manifest = _read_manifest(result)
    assert manifest["status"] == "cancelled"


# ---------------------- resume / layout_root / manifest config ----------------------


def test_run_job_resume_with_layout_root_preserves_manifest_config_and_created_at(tmp_path: Path, monkeypatch) -> None:
    import cortes.pipeline.runner as runner

    _fake_media(monkeypatch, runner)
    _fake_ffmpeg_ok(monkeypatch, runner)
    source = _make_source(tmp_path)
    out_base = tmp_path / "output"

    cfg1 = _base_cfg(margin_before=1.5, margin_after=2.5, video_crf=20)
    job = _job(source, gemini="""## Shorts (9:16)
- Título: Unico
  Tempo: 00:01 - 00:05
""")
    first = runner.run_job(job, output_base=out_base, config=cfg1, dry_run=False)
    m1 = _read_manifest(first)
    created_at = m1["created_at"]
    assert m1["config"]["margin_before"] == 1.5
    assert m1["config"]["video_crf"] == 20

    # "resume" via layout_root com config diferente (simula CLI/server passando config mesclada)
    cfg2 = _base_cfg(margin_before=9.0, margin_after=9.0, video_crf=30)
    second = runner.run_job(job, output_base=out_base, config=cfg2, dry_run=False, layout_root=Path(first["layout"]))
    m2 = _read_manifest(second)

    # config do run atual é gravada (runner grava a config recebida) - isso é esperado;
    # o importante é que created_at foi preservado e clips existentes foram mantidos.
    assert m2["created_at"] == created_at
    assert m2["clips"]["S001"]["status"] == "done"
    # o layout root é o mesmo
    assert second["layout"] == first["layout"]
    # config reflete o que foi passado (runner não decide merge; CLI/server fazem)
    assert m2["config"]["margin_before"] == 9.0
    assert m2["config"]["video_crf"] == 30


def test_run_job_resume_only_missing_clips_after_partial_done(tmp_path: Path, monkeypatch) -> None:
    import cortes.pipeline.runner as runner

    _fake_media(monkeypatch, runner)
    source = _make_source(tmp_path)
    out_base = tmp_path / "output"

    # primeiro: processa só S001
    calls: list[list[str]] = []
    _fake_ffmpeg_ok(monkeypatch, runner, calls)
    job1 = _job(source)
    first = runner.run_job(job1, output_base=out_base, config=_base_cfg(), dry_run=False, only_ids={"S001"})
    assert first["processed"] == 1
    assert first["total"] == 1
    m1 = _read_manifest(first)
    assert m1["clips"]["S001"]["status"] == "done"
    assert "S002" not in m1["clips"]

    # segundo: resume no mesmo layout, sem only_ids => S001 pula, S002 processa
    calls.clear()
    second = runner.run_job(job1, output_base=out_base, config=_base_cfg(), dry_run=False, layout_root=Path(first["layout"]))
    assert second["processed"] == 1
    assert second["skipped"] == 1
    rendered = " ".join(" ".join(c) for c in calls)
    assert "002_short" in rendered
    assert "001_short" not in rendered

    m2 = _read_manifest(second)
    assert m2["clips"]["S001"]["status"] == "done"
    assert m2["clips"]["S002"]["status"] == "done"
    assert Path(m2["clips"]["S001"]["output_path"]).exists()
    assert Path(m2["clips"]["S002"]["output_path"]).exists()

# ---------------------- manifest / checkpoint consistency & atomicity ----------------------


def test_write_json_atomic_creates_valid_json_without_tmp_leftovers(tmp_path: Path) -> None:
    from cortes.utils.fs import write_json_atomic

    target = tmp_path / "state" / "manifest.json"
    payload = {"schema": 1, "clips": {"S001": {"status": "done"}}, "unicode": "ção"}
    write_json_atomic(target, payload)

    assert target.exists()
    loaded = json.loads(target.read_text(encoding="utf-8"))
    assert loaded == payload
    # sem sobras .tmp no diretório
    leftovers = list(target.parent.glob("*.tmp")) + list(target.parent.glob("manifest.json.*"))
    assert leftovers == []


def test_write_json_atomic_preserves_original_on_replace_failure(tmp_path: Path, monkeypatch) -> None:
    import cortes.utils.fs as fs
    from cortes.utils.fs import write_json_atomic

    target = tmp_path / "manifest.json"
    original = {"schema": 1, "status": "original", "clips": {"S001": {"status": "done"}}}
    write_json_atomic(target, original)

    def boom(src, dst):
        raise OSError("replace falhou simulado")

    monkeypatch.setattr(fs, "path_replace", boom)
    with pytest.raises(OSError, match="replace falhou"):
        write_json_atomic(target, {"schema": 1, "status": "corrompido"})

    # original intacto
    loaded = json.loads(target.read_text(encoding="utf-8"))
    assert loaded == original


def test_manifest_save_and_set_clip_status_are_atomic_and_persist(tmp_path: Path) -> None:
    from cortes.pipeline.checkpoint import Manifest

    path = tmp_path / "manifest.json"
    m = Manifest(path=path, data={"schema": 1, "clips": {}})
    m.save()
    assert json.loads(path.read_text(encoding="utf-8"))["schema"] == 1

    m.set_clip_status("S001", status="running", title="A")
    m.set_clip_status("S001", status="done", output_path="x.mp4")
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert loaded["clips"]["S001"]["status"] == "done"
    assert loaded["clips"]["S001"]["title"] == "A"
    assert loaded["clips"]["S001"]["output_path"] == "x.mp4"
    # sem temporários
    assert list(tmp_path.glob("*.tmp")) == []


def test_init_manifest_preserves_existing_clips_and_created_at(tmp_path: Path) -> None:
    from cortes.pipeline.checkpoint import Manifest, init_manifest

    path = tmp_path / "manifest.json"
    existing = Manifest(path=path, data={
        "created_at": "2026-01-01T00:00:00Z",
        "job_id": "old",
        "config": {"video_crf": 18},
        "clips": {"S001": {"status": "done", "output_path": "old.mp4"}},
        "source_deleted": True,
    })
    existing.save()

    # Caso 1: base sem created_at -> preserva o original (contrato real de init_manifest).
    merged = init_manifest({
        "job_id": "new-job",
        "updated_at": "2026-12-31T00:00:00Z",
        "config": {"video_crf": 23},
        "clips": {},
    }, existing)
    assert merged.data["created_at"] == "2026-01-01T00:00:00Z"  # preservado
    assert merged.data["job_id"] == "new-job"  # atualizado
    assert merged.data["config"]["video_crf"] == 23
    assert merged.data["clips"]["S001"]["status"] == "done"  # clips preservados
    assert merged.data["source_deleted"] is True  # metadata preservada
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["clips"]["S001"]["status"] == "done"

    # Caso 2: runner passa created_at já resolvido (existente ou now) -> mantém o valor passado.
    existing2 = Manifest(path=tmp_path / "m2.json", data={"created_at": "2026-01-01T00:00:00Z", "clips": {}})
    existing2.save()
    merged2 = init_manifest({"created_at": existing2.data.get("created_at") or "2026-12-31T00:00:00Z", "clips": {}}, existing2)
    assert merged2.data["created_at"] == "2026-01-01T00:00:00Z"


def test_run_job_dry_run_writes_manifest_and_parsed_without_mp4(tmp_path: Path, monkeypatch) -> None:
    import cortes.pipeline.runner as runner

    _fake_media(monkeypatch, runner)
    # ffmpeg não deve ser chamado
    monkeypatch.setattr(runner, "run_ffmpeg", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ffmpeg não deve rodar no dry-run")))
    source = _make_source(tmp_path)
    out_base = tmp_path / "output"

    result = runner.run_job(_job(source), output_base=out_base, config=_base_cfg(), dry_run=True)
    assert result["dry_run"] is True
    manifest_path = Path(result["layout"]) / "manifest.json"
    parsed_path = Path(result["parsed"])
    assert manifest_path.exists()
    assert parsed_path.exists()

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    parsed = json.loads(parsed_path.read_text(encoding="utf-8"))
    # manifest mínimo válido e consistente (dry-run)
    assert manifest["job_id"]
    assert manifest["created_at"]
    assert manifest["updated_at"]
    assert manifest["video"]["video_id"] == "video_local"
    assert manifest["config"]["delete_source_after_done"] is False
    assert isinstance(manifest.get("clips"), dict)
    # parsed JSON consistente
    assert len(parsed["clips"]) == 2
    assert parsed["errors"] == []
    assert parsed["video"]["video_id"] == "video_local"
    # sem mp4 renderizado
    assert list(out_base.rglob("*.mp4")) == []


def test_run_job_manifest_records_running_then_done_per_clip(tmp_path: Path, monkeypatch) -> None:
    """Manifest deve refletir status final done e conter command/output_path após sucesso."""
    import cortes.pipeline.runner as runner

    _fake_media(monkeypatch, runner)
    _fake_ffmpeg_ok(monkeypatch, runner)
    source = _make_source(tmp_path)
    out_base = tmp_path / "output"

    result = runner.run_job(_job(source, gemini="""## Shorts (9:16)
- Título: Unico
  Tempo: 00:01 - 00:05
"""), output_base=out_base, config=_base_cfg(), dry_run=False)

    manifest = _read_manifest(result)
    entry = manifest["clips"]["S001"]
    assert entry["status"] == "done"
    assert entry["output_path"]
    assert Path(entry["output_path"]).exists()
    assert entry["finished_at"]
    assert entry["command"][0]
    assert manifest["summary"]["processed"] == 1
    assert manifest["summary"]["failed"] == 0
    assert manifest["summary"]["total"] == 1

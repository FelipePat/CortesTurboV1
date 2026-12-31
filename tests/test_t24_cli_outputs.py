from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import cortes.cli as cli
from cortes.config import RenderConfig
from cortes.models import Clip
from cortes.outputs import ai_enrich, copy_pack, metadata
from cortes.pipeline.runner import JobError


@pytest.fixture
def no_managed_path(monkeypatch):
    monkeypatch.setattr(cli, "ensure_managed_path", lambda: None)


def _write_resume_manifest(tmp_path: Path, config: dict | None = None) -> Path:
    layout_root = tmp_path / "data" / "output" / "job-resume"
    (layout_root / "input").mkdir(parents=True, exist_ok=True)
    manifest = layout_root / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "schema": 1,
                "url": "https://www.youtube.com/watch?v=abc123",
                "gemini_path": str(layout_root / "input" / "gemini_raw.txt"),
                "config": config or {"profile": "quality"},
                "video": {"source_path": str(tmp_path / "source.mp4"), "title": "Titulo", "webpage_url": "https://youtu.be/abc123"},
                "clips": {},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return manifest


def _make_clip() -> Clip:
    return Clip(
        id="S001",
        category="short",
        title="Titulo do Corte",
        start_sec=10.0,
        end_sec=40.0,
        hook="Gancho forte",
        context="Contexto importante",
    )


def _base_meta() -> dict:
    return {
        "clip_id": "S001",
        "category": "short",
        "title": "Titulo do Corte",
        "hook": "Gancho forte",
        "context": "Contexto importante",
        "start": "00:00:10",
        "end": "00:00:40",
        "start_sec": 10.0,
        "end_sec": 40.0,
        "duration_sec": 30.0,
        "video_url": "https://www.youtube.com/watch?v=abc123",
        "source_title": "Video Fonte",
        "channel": "Canal X",
        "output_file": "clip.mp4",
    }


# ---------------- CLI: parse ----------------

def test_parse_saves_json_and_returns_zero(tmp_path: Path, monkeypatch, no_managed_path, capsys):
    out = tmp_path / "parsed.json"
    captured = {}

    def fake_run_job(job, **kwargs):
        captured["job"] = job
        captured.update(kwargs)
        return {"errors": [], "clips": [{"id": "S001"}]}

    monkeypatch.setattr(cli, "run_job", fake_run_job)
    code = cli.main(["parse", "--gemini", "g.txt", "--source-file", "v.mp4", "--out", str(out), "--only-shorts"])
    assert code == 0
    assert out.exists()
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["clips"][0]["id"] == "S001"
    assert captured["dry_run"] is True
    assert captured["force"] is False
    assert captured["verbose"] is False
    assert captured["job"].only == "short"
    assert captured["job"].gemini_path == "g.txt"
    assert captured["job"].source_file == "v.mp4"
    assert "JSON salvo em:" in capsys.readouterr().out


def test_parse_returns_1_when_errors(tmp_path: Path, monkeypatch, no_managed_path):
    monkeypatch.setattr(cli, "run_job", lambda *a, **k: {"errors": ["bad"]})
    code = cli.main(["parse", "--gemini", "g.txt"])
    assert code == 1


def test_parse_returns_2_on_job_error(monkeypatch, no_managed_path, capsys):
    def boom(*a, **k):
        raise JobError("gemini invalido")

    monkeypatch.setattr(cli, "run_job", boom)
    code = cli.main(["parse", "--gemini", "g.txt"])
    err = capsys.readouterr().err
    assert code == 2
    assert "gemini invalido" in err


# ---------------- CLI: run ----------------

def test_run_returns_0_prints_summary_and_passes_flags(tmp_path: Path, monkeypatch, no_managed_path, capsys):
    captured = {}
    out = tmp_path / "out"

    def fake_run_job(job, **kwargs):
        captured["job"] = job
        captured.update(kwargs)
        return {
            "layout": str(out),
            "manifest": str(out / "manifest.json"),
            "summary_csv": str(out / "summary.csv"),
            "processed": 2,
            "skipped": 1,
            "failed": 0,
            "total": 3,
        }

    monkeypatch.setattr(cli, "run_job", fake_run_job)
    code = cli.main([
        "run", "--gemini", "g.txt", "--url", "https://youtu.be/x", "--output", str(out),
        "--only-longs", "--force", "--verbose", "--profile", "turbo",
    ])
    out_text = capsys.readouterr().out
    assert code == 0
    assert '"failed": 0' in out_text
    assert '"processed": 2' in out_text
    assert captured["output_base"] == out
    assert captured["dry_run"] is False
    assert captured["force"] is True
    assert captured["verbose"] is True
    assert captured["job"].only == "long"
    assert captured["job"].url == "https://youtu.be/x"
    assert isinstance(captured["config"], RenderConfig)
    assert captured["config"].profile == "turbo"


def test_run_returns_1_when_failed(monkeypatch, no_managed_path):
    monkeypatch.setattr(cli, "run_job", lambda *a, **k: {"failed": 1, "processed": 0, "skipped": 0, "total": 1})
    code = cli.main(["run", "--gemini", "g.txt"])
    assert code == 1


def test_run_dry_run_returns_0_or_1_based_on_errors(monkeypatch, no_managed_path):
    monkeypatch.setattr(cli, "run_job", lambda *a, **k: {"errors": []})
    assert cli.main(["run", "--gemini", "g.txt", "--dry-run"]) == 0
    monkeypatch.setattr(cli, "run_job", lambda *a, **k: {"errors": ["x"]})
    assert cli.main(["run", "--gemini", "g.txt", "--dry-run"]) == 1


def test_run_returns_2_on_job_error(monkeypatch, no_managed_path, capsys):
    monkeypatch.setattr(cli, "run_job", lambda *a, **k: (_ for _ in ()).throw(JobError("boom")))
    code = cli.main(["run", "--gemini", "g.txt"])
    assert code == 2
    assert "boom" in capsys.readouterr().err


# ---------------- CLI: batch ----------------

def test_batch_returns_1_when_failed_jobs(monkeypatch, no_managed_path, capsys):
    captured = {}

    def fake_run_queue(queue_path, **kwargs):
        captured["queue_path"] = queue_path
        captured.update(kwargs)
        return {"total_jobs": 2, "failed_jobs": 1, "results": []}

    monkeypatch.setattr(cli, "run_queue", fake_run_queue)
    code = cli.main(["batch", "--queue", "fila.json", "--output", "outdir", "--dry-run"])
    out = capsys.readouterr().out
    assert code == 1
    assert '"failed_jobs": 1' in out
    assert str(captured["queue_path"]) == "fila.json"
    assert str(captured["output_base"]) == "outdir"
    assert captured["dry_run"] is True


# ---------------- CLI: resume ----------------

def test_resume_missing_manifest_returns_2(tmp_path: Path, no_managed_path, capsys):
    missing = tmp_path / "nope.json"
    code = cli.main(["resume", "--manifest", str(missing)])
    err = capsys.readouterr().err
    assert code == 2
    assert "Manifest" in err


def test_resume_uses_gemini_raw_fallback_and_passes_flags(tmp_path: Path, monkeypatch, no_managed_path, capsys):
    manifest = _write_resume_manifest(tmp_path)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["gemini_path"] = str(tmp_path / "missing-gemini.txt")
    data["url"] = ""
    data["video"]["webpage_url"] = "https://youtu.be/from-video"
    manifest.write_text(json.dumps(data), encoding="utf-8")
    gemini_raw = manifest.parent / "input" / "gemini_raw.txt"
    gemini_raw.write_text("conteudo", encoding="utf-8")

    captured = {}

    def fake_run_job(job, **kwargs):
        captured["job"] = job
        captured.update(kwargs)
        return {"manifest": str(manifest), "processed": 1, "skipped": 0, "failed": 0, "total": 1}

    monkeypatch.setattr(cli, "run_job", fake_run_job)
    code = cli.main(["resume", "--manifest", str(manifest), "--only", "S001, L002", "--retry-failed", "--verbose"])
    out = capsys.readouterr().out
    assert code == 0
    assert '"failed": 0' in out
    assert captured["job"].gemini_path == str(gemini_raw)
    assert captured["job"].url == "https://youtu.be/from-video"
    assert captured["only_ids"] == {"S001", "L002"}
    assert captured["retry_failed"] is True
    assert captured["force"] is False
    assert captured["verbose"] is True
    assert captured["layout_root"] == manifest.parent


def test_resume_returns_1_when_failed_and_2_on_job_error(tmp_path: Path, monkeypatch, no_managed_path, capsys):
    manifest = _write_resume_manifest(tmp_path)
    monkeypatch.setattr(cli, "run_job", lambda *a, **k: {"manifest": str(manifest), "processed": 0, "skipped": 0, "failed": 2, "total": 2})
    assert cli.main(["resume", "--manifest", str(manifest)]) == 1

    monkeypatch.setattr(cli, "run_job", lambda *a, **k: (_ for _ in ()).throw(JobError("falhou")))
    assert cli.main(["resume", "--manifest", str(manifest)]) == 2
    assert "falhou" in capsys.readouterr().err


def test_resume_applies_bgm_none_and_delete_source_override(tmp_path: Path, monkeypatch, no_managed_path):
    manifest = _write_resume_manifest(tmp_path, {"profile": "quality", "bgm_enabled": True, "bgm_track": "x.mp3", "delete_source_after_done": True})
    captured = {}

    def fake_run_job(job, **kwargs):
        captured["config"] = kwargs["config"]
        return {"manifest": str(manifest), "processed": 0, "skipped": 0, "failed": 0, "total": 0}

    monkeypatch.setattr(cli, "run_job", fake_run_job)
    code = cli.main(["resume", "--manifest", str(manifest), "--bgm", "none", "--delete-source"])
    assert code == 0
    cfg = captured["config"]
    assert cfg.bgm_enabled is False
    assert cfg.bgm_track == ""
    assert cfg.delete_source_after_done is True

# ---------------- CLI: thumbs ----------------

def _write_thumbs_manifest(tmp_path: Path, *, with_output: bool = True, with_meta: bool = True, start_end: bool = True) -> Path:
    layout = tmp_path / "output" / "job1"
    clip_dir = layout / "shorts" / "S001_titulo"
    clip_dir.mkdir(parents=True, exist_ok=True)
    out_path = clip_dir / "clip.mp4"
    if with_output:
        out_path.write_bytes(b"mp4")
    if with_meta:
        meta = {"clip_id": "S001", "title": "Titulo", "category": "short"}
        if start_end:
            meta.update({"start_sec": 1.0, "end_sec": 5.0})
        (clip_dir / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    manifest = layout / "manifest.json"
    manifest.write_text(json.dumps({
        "video": {"title": "Video", "webpage_url": "https://youtu.be/x"},
        "url": "https://youtu.be/x",
        "clips": {
            "S001": {
                "category": "short",
                "title": "Titulo",
                "output_path": str(out_path),
                "start_sec": 1.0 if start_end else None,
                "end_sec": 5.0 if start_end else None,
            }
        },
    }, ensure_ascii=False), encoding="utf-8")
    return manifest


def test_thumbs_missing_manifest_returns_2(tmp_path: Path, no_managed_path, capsys):
    code = cli.main(["thumbs", "--manifest", str(tmp_path / "missing.json")])
    assert code == 2
    assert "Manifest" in capsys.readouterr().err


def test_thumbs_generates_and_updates_manifest(tmp_path: Path, monkeypatch, no_managed_path, capsys):
    manifest = _write_thumbs_manifest(tmp_path)
    calls = {}

    def fake_prepare_thumbnail(**kwargs):
        calls.update(kwargs)
        thumb_path = kwargs["clip_dir"] / "thumb_base.png"
        prompt_path = kwargs["clip_dir"] / "thumb_prompt.txt"
        thumb_path.write_bytes(b"png")
        prompt_path.write_text("prompt", encoding="utf-8")
        return SimpleNamespace(
            ok=True,
            thumb_path=str(thumb_path),
            prompt_path=str(prompt_path),
            method="middle",
            selected_time_sec=2.0,
            candidates=[str(thumb_path)],
            to_dict=lambda: {"ok": True, "thumb_path": str(thumb_path), "prompt_path": str(prompt_path), "method": "middle", "selected_time_sec": 2.0},
            error="",
        )

    monkeypatch.setattr("cortes.media.thumbnails.prepare_thumbnail", fake_prepare_thumbnail)
    code = cli.main(["thumbs", "--manifest", str(manifest), "--thumb-candidates", "5", "--thumb-offset", "0.5", "--thumb-step", "1.5"])
    out = capsys.readouterr().out
    assert code == 0
    assert "[OK]   S001" in out
    assert "falhos=0" in out
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["clips"]["S001"]["thumbnail_status"] == "done"
    assert data["clips"]["S001"]["thumbnail"]["ok"] is True
    assert calls["config"].thumb_candidates == 5
    assert calls["config"].thumb_offset_sec == 0.5
    assert calls["config"].thumb_step_sec == 1.5


def test_thumbs_skips_existing_without_force(tmp_path: Path, monkeypatch, no_managed_path, capsys):
    manifest = _write_thumbs_manifest(tmp_path)
    clip_dir = manifest.parent / "shorts" / "S001_titulo"
    (clip_dir / "thumb_base.png").write_bytes(b"x")
    (clip_dir / "thumb_prompt.txt").write_text("x", encoding="utf-8")
    called = {"n": 0}

    def fake_prepare_thumbnail(**kwargs):
        called["n"] += 1
        return SimpleNamespace(ok=True, error="", to_dict=lambda: {})

    monkeypatch.setattr("cortes.media.thumbnails.prepare_thumbnail", fake_prepare_thumbnail)
    code = cli.main(["thumbs", "--manifest", str(manifest)])
    out = capsys.readouterr().out
    assert code == 0
    assert called["n"] == 0
    assert "thumbnail j" in out


def test_thumbs_force_regenerates(tmp_path: Path, monkeypatch, no_managed_path):
    manifest = _write_thumbs_manifest(tmp_path)
    clip_dir = manifest.parent / "shorts" / "S001_titulo"
    (clip_dir / "thumb_base.png").write_bytes(b"x")
    (clip_dir / "thumb_prompt.txt").write_text("x", encoding="utf-8")
    called = {"n": 0}

    def fake_prepare_thumbnail(**kwargs):
        called["n"] += 1
        return SimpleNamespace(
            ok=True,
            error="",
            thumb_path=str(kwargs["clip_dir"] / "thumb_base.png"),
            method="middle",
            selected_time_sec=1.0,
            to_dict=lambda: {"ok": True, "thumb_path": str(kwargs["clip_dir"] / "thumb_base.png"), "method": "middle", "selected_time_sec": 1.0},
        )

    monkeypatch.setattr("cortes.media.thumbnails.prepare_thumbnail", fake_prepare_thumbnail)
    code = cli.main(["thumbs", "--manifest", str(manifest), "--force"])
    assert code == 0
    assert called["n"] == 1


def test_thumbs_missing_output_skips_and_missing_times_fails(tmp_path: Path, monkeypatch, no_managed_path, capsys):
    # missing output
    manifest = _write_thumbs_manifest(tmp_path, with_output=False)
    monkeypatch.setattr("cortes.media.thumbnails.prepare_thumbnail", lambda **k: (_ for _ in ()).throw(AssertionError("should not be called")))
    code = cli.main(["thumbs", "--manifest", str(manifest)])
    out = capsys.readouterr().out
    assert code == 0
    assert "[SKIP] S001" in out

    # missing start/end
    manifest2 = _write_thumbs_manifest(tmp_path / "m2", with_output=True, with_meta=False, start_end=False)
    code2 = cli.main(["thumbs", "--manifest", str(manifest2)])
    out2 = capsys.readouterr().out
    assert code2 == 1
    assert "[FAIL] S001" in out2
    data = json.loads(manifest2.read_text(encoding="utf-8"))
    assert data["clips"]["S001"]["thumbnail_status"] == "failed"
    assert "ausentes" in data["clips"]["S001"]["thumbnail"]["error"]


# ---------------- CLI: enrich ----------------

def test_enrich_missing_manifest_returns_2(tmp_path: Path, no_managed_path, capsys):
    code = cli.main(["enrich", "--manifest", str(tmp_path / "missing.json")])
    assert code == 2
    assert "Manifest" in capsys.readouterr().err


def test_enrich_success_passes_args_and_prints_summary(tmp_path: Path, monkeypatch, no_managed_path, capsys):
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    captured = {}

    def fake_enrich(manifest_path, **kwargs):
        captured["manifest_path"] = manifest_path
        captured.update(kwargs)
        return {"manifest": str(manifest_path), "copy_ok": 2, "copy_failed": 0, "skipped": 1, "summary": {"total": 3}}

    monkeypatch.setattr("cortes.outputs.ai_enrich.enrich_manifest", fake_enrich)
    code = cli.main([
        "enrich", "--manifest", str(manifest), "--only", "S001,L001", "--no-copy",
        "--reuse-copy", "--text-model", "m1", "--text-fallbacks", "m2,m3",
    ])
    out = capsys.readouterr().out
    assert code == 0
    assert '"copy_ok": 2' in out
    assert captured["manifest_path"] == manifest
    assert captured["only_ids"] == {"S001", "L001"}
    assert captured["do_copy"] is False
    assert captured["reuse_copy"] is True
    assert captured["text_model"] == "m1"
    assert captured["text_fallbacks"] == "m2,m3"


def test_enrich_returns_1_on_failures_and_2_on_exception(tmp_path: Path, monkeypatch, no_managed_path, capsys):
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}", encoding="utf-8")

    monkeypatch.setattr("cortes.outputs.ai_enrich.enrich_manifest", lambda *a, **k: {"copy_failed": 1, "copy_ok": 0, "skipped": 0, "summary": {}})
    assert cli.main(["enrich", "--manifest", str(manifest)]) == 1

    def boom(*a, **k):
        raise RuntimeError("api off")

    monkeypatch.setattr("cortes.outputs.ai_enrich.enrich_manifest", boom)
    assert cli.main(["enrich", "--manifest", str(manifest)]) == 2
    assert "api off" in capsys.readouterr().err

# ---------------- outputs: metadata ----------------

def test_clip_metadata_dict_and_write_clip_metadata(tmp_path: Path):
    clip = _make_clip()
    meta = metadata.clip_metadata_dict(
        clip=clip,
        url="https://youtu.be/abc123",
        video_id="abc123",
        source_title="Video Fonte",
        channel="Canal X",
        margin_before=1.5,
        margin_after=2.5,
        padded_start=8.5,
        padded_end=42.5,
        render_mode="accurate",
        resolution="1080x1920",
        crop="center",
        encoder="libx264",
        ffmpeg_cmd=["ffmpeg", "-i", "in.mp4", "out.mp4"],
        output_file="clip.mp4",
        thumbnail={"thumb_path": "thumb_base.png", "prompt_path": "thumb_prompt.txt", "selected_time_sec": 2.0},
        shorts_v1={"layout": "fill"},
    )
    assert meta["clip_id"] == "S001"
    assert meta["category"] == "short"
    assert meta["start_sec"] == 10.0
    assert meta["end_sec"] == 40.0
    assert meta["duration_sec"] == 30.0
    assert meta["padded_start_sec"] == 8.5
    assert meta["padded_end_sec"] == 42.5
    assert meta["render"]["resolution"] == "1080x1920"
    assert meta["thumbnail"]["thumb_path"] == "thumb_base.png"
    assert meta["shorts_v1"]["layout"] == "fill"
    assert "created_at" in meta

    clip_dir = tmp_path / "clipdir"
    meta_with_yt = dict(meta)
    meta_with_yt["youtube"] = {"title": "YT titulo", "description": "YT desc"}
    meta_with_yt["error"] = "algo deu errado"
    metadata.write_clip_metadata(clip_dir, meta_with_yt)

    saved = json.loads((clip_dir / "metadata.json").read_text(encoding="utf-8"))
    assert saved["youtube"]["title"] == "YT titulo"
    txt = (clip_dir / "metadata.txt").read_text(encoding="utf-8")
    assert "Thumbnail: thumb_base.png" in txt
    assert "Prompt thumbnail: thumb_prompt.txt" in txt
    assert "Thumbnail frame (s): 2.0" in txt
    assert "YT titulo" in txt
    assert "YT desc" in txt
    assert "Erro: algo deu errado" in txt


# ---------------- outputs: copy_pack ----------------

def test_build_youtube_copy_short_has_required_elements():
    meta = _base_meta()
    copy = copy_pack.build_youtube_copy(meta)
    assert copy["title"]
    assert "#shorts" in copy["title"].lower() or any("#shorts" in v.lower() for v in copy["title_variants"])
    assert copy["title_variants"][0] == copy["title"]
    assert "#shorts" in " ".join(copy["hashtags"]).lower()
    desc = copy["description"]
    assert "00:00:10" in desc
    assert "00:00:40" in desc
    assert "t=10s" in desc
    assert "https://www.youtube.com/watch?v=abc123" in desc
    assert "CTA:" in desc
    assert "inscreva-se" in desc.lower()
    assert copy["source"] == "local"
    assert "generated_at" in copy


def test_build_youtube_copy_dedupes_title_variants_and_limits_hashtags():
    meta = _base_meta()
    meta["title"] = "Mesma Coisa"
    meta["hook"] = "Mesma Coisa"
    copy = copy_pack.build_youtube_copy(meta)
    lowered = [t.lower() for t in copy["title_variants"]]
    assert len(lowered) == len(set(lowered))
    assert len(copy["hashtags"]) <= 8


def test_load_youtube_copy_variants():
    assert copy_pack.load_youtube_copy({"youtube": {"title": "T", "description": "D"}})["title"] == "T"
    legacy = copy_pack.load_youtube_copy({"youtube_title": "LT", "youtube_description": "LD"})
    assert legacy["title"] == "LT"
    assert legacy["description"] == "LD"
    assert legacy["source"] == "local"
    assert copy_pack.load_youtube_copy({}) is None


def test_save_youtube_copy_to_metadata_file_preserves_existing(tmp_path: Path):
    meta_path = tmp_path / "metadata.json"
    meta_path.write_text(json.dumps({"clip_id": "S001", "title": "Original"}), encoding="utf-8")
    saved = copy_pack.save_youtube_copy_to_metadata_file(meta_path, {"title": "Novo", "description": "Desc"})
    assert saved["clip_id"] == "S001"
    assert saved["title"] == "Original"
    assert saved["youtube"]["title"] == "Novo"
    assert saved["youtube_title"] == "Novo"
    on_disk = json.loads(meta_path.read_text(encoding="utf-8"))
    assert on_disk["youtube_description"] == "Desc"


def test_ensure_description_requirements_adds_missing_items():
    meta = _base_meta()
    fixed = copy_pack._ensure_description_requirements("Texto simples", meta, ["#shorts", "#cortes"])
    assert "Momento no v" in fixed
    assert "https://www.youtube.com/watch?v=abc123" in fixed
    assert "t=10s" in fixed
    assert "inscreva" in fixed.lower()
    assert "#shorts" in fixed.lower()


def test_improve_with_gemini_success_and_fallback(monkeypatch):
    meta = _base_meta()
    base = copy_pack.build_youtube_copy(meta)

    def fake_generate_json(prompt, **kwargs):
        assert "Responda SOMENTE com um objeto JSON" in prompt
        assert kwargs["primary_model"] == "m1"
        assert kwargs["fallbacks"] == "m2"
        return SimpleNamespace(
            data={"title": "Titulo IA", "title_variants": ["Var 1", "Var 2"], "description": "Gancho\n\nContexto"},
            model="m1",
            attempts=[{"model": "m1", "ok": True, "error": ""}],
        )

    monkeypatch.setattr(copy_pack, "generate_json", fake_generate_json)
    out = copy_pack.improve_with_gemini(base, meta, model="m1", fallbacks="m2")
    assert out["title"] == "Titulo IA"
    assert out["title_variants"][0] == "Titulo IA"
    assert "Var 1" in out["title_variants"]
    assert out["source"] == "gemini"
    assert out["model"] == "m1"
    assert out["fallback_attempts"][0]["model"] == "m1"
    # requirements enforced
    assert "https://www.youtube.com/watch?v=abc123" in out["description"]
    assert "#shorts" in out["description"].lower()

    # invalid/empty response falls back to base content but keeps requirements
    monkeypatch.setattr(copy_pack, "generate_json", lambda *a, **k: SimpleNamespace(data="oops", model="m2", attempts=[]))
    out2 = copy_pack.improve_with_gemini(base, meta)
    assert out2["title"]  # fallback to base/meta
    assert out2["description"].strip()
    assert out2["model"] == "m2"


def test_youtube_manifest_summary_compact():
    summary = copy_pack.youtube_manifest_summary({
        "title": "T",
        "description": "D",
        "title_variants": ["T"],
        "hashtags": ["#shorts"],
        "source": "gemini",
        "model": "m1",
        "generated_at": "2026-01-01T00:00:00Z",
        "extra": "ignore",
    })
    assert summary == {
        "title": "T",
        "description": "D",
        "title_variants": ["T"],
        "hashtags": ["#shorts"],
        "source": "gemini",
        "model": "m1",
        "generated_at": "2026-01-01T00:00:00Z",
    }

# ---------------- outputs: ai_enrich ----------------

def _make_enrich_manifest(tmp_path: Path, *, include_publish: bool = False, outside: bool = False, missing_file: bool = False) -> Path:
    layout = tmp_path / "job"
    clip_dir = layout / "shorts" / "S001_demo"
    clip_dir.mkdir(parents=True, exist_ok=True)
    output = clip_dir / "clip.mp4"
    if not missing_file:
        output.write_bytes(b"mp4")
    (clip_dir / "metadata.json").write_text(json.dumps(_base_meta(), ensure_ascii=False), encoding="utf-8")
    publish_meta = ""
    if include_publish:
        pub_dir = layout / "_publicar"
        pub_dir.mkdir(parents=True, exist_ok=True)
        publish_meta = str(pub_dir / "S001_demo.metadata.json")
        Path(publish_meta).write_text(json.dumps({"legacy": True}), encoding="utf-8")

    out_path = str(output)
    if outside:
        outside_path = tmp_path / "outside" / "clip.mp4"
        outside_path.parent.mkdir(parents=True, exist_ok=True)
        outside_path.write_bytes(b"mp4")
        out_path = str(outside_path)

    manifest = layout / "manifest.json"
    manifest.write_text(json.dumps({
        "url": "https://www.youtube.com/watch?v=abc123",
        "video": {"title": "Video Fonte", "channel": "Canal X", "video_id": "abc123", "webpage_url": "https://youtu.be/abc123"},
        "clips": {
            "S001": {
                "category": "short",
                "title": "Titulo do Corte",
                "status": "done",
                "output_path": out_path,
                "publish": {"metadata": publish_meta} if include_publish else {},
            }
        },
        "summary": {},
    }, ensure_ascii=False), encoding="utf-8")
    return manifest


def test_enrich_manifest_input_validation(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        ai_enrich.enrich_manifest(tmp_path / "nope.json")

    bad = tmp_path / "bad.json"
    bad.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError):
        ai_enrich.enrich_manifest(bad)

    # clips como lista (falsy) e tratado como vazio pelo codigo atual (nao levanta)
    bad2 = tmp_path / "bad2.json"
    bad2.write_text(json.dumps({"clips": []}), encoding="utf-8")
    res = ai_enrich.enrich_manifest(bad2, do_copy=False)
    assert res["skipped"] == 0
    assert res["copy_ok"] == 0

    bad3 = tmp_path / "bad3.json"
    bad3.write_text(json.dumps({"clips": "invalido"}), encoding="utf-8")
    with pytest.raises(ValueError):
        ai_enrich.enrich_manifest(bad3)


def test_enrich_manifest_skips_missing_or_outside_output(tmp_path: Path, monkeypatch):
    manifest = _make_enrich_manifest(tmp_path, outside=True)
    # should not call gemini
    monkeypatch.setattr(ai_enrich, "improve_with_gemini", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no call")))
    res = ai_enrich.enrich_manifest(manifest, do_copy=True)
    assert res["skipped"] == 1
    assert res["copy_ok"] == 0
    assert res["results"][0]["skipped"] is True

    manifest2 = _make_enrich_manifest(tmp_path / "m2", missing_file=True)
    res2 = ai_enrich.enrich_manifest(manifest2, do_copy=True)
    assert res2["skipped"] == 1


def test_enrich_manifest_success_updates_metadata_manifest_and_publish(tmp_path: Path, monkeypatch):
    manifest = _make_enrich_manifest(tmp_path, include_publish=True)
    calls = {}

    def fake_improve(base, meta, **kwargs):
        calls["base"] = base
        calls["meta"] = meta
        calls["kwargs"] = kwargs
        return {
            "title": "Titulo Gemini",
            "title_variants": ["Titulo Gemini", "Var"],
            "description": "Descricao\nhttps://www.youtube.com/watch?v=abc123\n#shorts\n",
            "hashtags": ["#shorts", "#cortes"],
            "source": "gemini",
            "generated_at": "2026-01-01T00:00:00+00:00",
            "model": "gemini-test",
        }

    monkeypatch.setattr(ai_enrich, "improve_with_gemini", fake_improve)
    msgs = []
    res = ai_enrich.enrich_manifest(manifest, text_model="m1", text_fallbacks=["m2"], progress_cb=msgs.append)

    assert res["copy_ok"] == 1
    assert res["copy_failed"] == 0
    assert res["skipped"] == 0
    assert res["summary"]["youtube_copy_done"] == 1
    assert calls["kwargs"]["model"] == "m1"
    assert calls["kwargs"]["fallbacks"] == ["m2"]
    assert any("[COPY OK]" in m for m in msgs)

    data = json.loads(manifest.read_text(encoding="utf-8"))
    entry = data["clips"]["S001"]
    assert entry["youtube_status"] == "done"
    assert entry["youtube"]["title"] == "Titulo Gemini"
    assert entry["youtube"]["model"] == "gemini-test"
    assert "thumbnail_ai" not in entry

    clip_meta = json.loads((manifest.parent / "shorts" / "S001_demo" / "metadata.json").read_text(encoding="utf-8"))
    assert clip_meta["youtube_status"] == "done"
    assert clip_meta["youtube_title"] == "Titulo Gemini"
    assert clip_meta["youtube_description"].startswith("Descricao")
    assert "thumbnail_ai" not in clip_meta

    pub_meta = json.loads((manifest.parent / "_publicar" / "S001_demo.metadata.json").read_text(encoding="utf-8"))
    assert pub_meta["legacy"] is True
    assert pub_meta["youtube_title"] == "Titulo Gemini"
    assert "updated_at" in pub_meta


def test_enrich_manifest_reuse_copy_and_only_ids(tmp_path: Path, monkeypatch):
    manifest = _make_enrich_manifest(tmp_path)
    # seed existing youtube copy
    meta_path = manifest.parent / "shorts" / "S001_demo" / "metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["youtube"] = {"title": "Existente", "description": "Desc existente", "title_variants": ["Existente"], "hashtags": ["#shorts"], "source": "gemini", "model": "old"}
    meta_path.write_text(json.dumps(meta), encoding="utf-8")

    monkeypatch.setattr(ai_enrich, "improve_with_gemini", lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not call")))
    res = ai_enrich.enrich_manifest(manifest, reuse_copy=True, only_ids={"S001"})
    assert res["copy_ok"] == 1
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["clips"]["S001"]["youtube"]["title"] == "Existente"

    # only_ids excludes
    res2 = ai_enrich.enrich_manifest(manifest, reuse_copy=True, only_ids={"OTHER"})
    assert res2["copy_ok"] == 0
    assert res2["skipped"] == 0
    assert res2["results"] == []


def test_enrich_manifest_copy_failure_marks_error_but_writes_manifest(tmp_path: Path, monkeypatch):
    manifest = _make_enrich_manifest(tmp_path)

    def boom(*a, **k):
        raise RuntimeError("falha gemini")

    monkeypatch.setattr(ai_enrich, "improve_with_gemini", boom)
    msgs = []
    res = ai_enrich.enrich_manifest(manifest, progress_cb=msgs.append)
    assert res["copy_ok"] == 0
    assert res["copy_failed"] == 1
    assert any("[COPY FAIL]" in m for m in msgs)

    data = json.loads(manifest.read_text(encoding="utf-8"))
    entry = data["clips"]["S001"]
    assert entry["youtube_status"] == "failed"
    assert "falha gemini" in entry["youtube_error"]
    assert data["summary"]["youtube_copy_failed"] == 1

    clip_meta = json.loads((manifest.parent / "shorts" / "S001_demo" / "metadata.json").read_text(encoding="utf-8"))
    assert clip_meta["youtube_status"] == "failed"
    assert "falha gemini" in clip_meta["youtube_error"]

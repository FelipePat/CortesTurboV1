from __future__ import annotations

import json
from pathlib import Path

import pytest

import cortes.cli as cli
from cortes.config import RenderConfig


@pytest.fixture
def no_managed_path(monkeypatch):
    monkeypatch.setattr(cli, "ensure_managed_path", lambda: None)


def _write_manifest(tmp_path: Path, config: dict) -> Path:
    layout_root = tmp_path / "data" / "output" / "job-resume"
    layout_root.mkdir(parents=True)
    manifest = layout_root / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "schema": 1,
                "url": "https://www.youtube.com/watch?v=abc123",
                "config": config,
                "clips": {},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return manifest


def _manifest_config() -> dict:
    return {
        "profile": "balanced",
        "bgm_enabled": True,
        "bgm_dir": "minhas/musicas",
        "bgm_mode": "fixed",
        "bgm_track": "tema.mp3",
        "bgm_volume_db": -12.5,
        "subs_enabled": True,
        "subs_model": "medium",
        "short_crop": "left",
        "short_crop_x": 0.25,
        "smart_crop_enabled": False,
        "video_encoder": "libx264",
        "video_preset": "veryfast",
        "video_crf": 21,
        "margin_before": 1.25,
        "margin_after": 2.75,
        "thumbnails_enabled": False,
        "thumb_candidates": 5,
    }


def test_resume_preserves_manifest_config_without_overrides(tmp_path: Path, monkeypatch, no_managed_path) -> None:
    manifest = _write_manifest(tmp_path, _manifest_config())
    captured: dict = {}

    def fake_run_job(job, **kwargs):
        captured["job"] = job
        captured.update(kwargs)
        return {"manifest": str(manifest), "processed": 0, "skipped": 1, "failed": 0, "total": 1}

    monkeypatch.setattr(cli, "run_job", fake_run_job)
    assert cli.main(["resume", "--manifest", str(manifest), "--only", "S001", "--force"]) == 0

    cfg: RenderConfig = captured["config"]
    assert cfg.bgm_enabled is True
    assert cfg.bgm_dir == "minhas/musicas"
    assert cfg.bgm_mode == "fixed"
    assert cfg.bgm_track == "tema.mp3"
    assert cfg.bgm_volume_db == -12.5
    assert cfg.subs_enabled is True
    assert cfg.subs_model == "medium"
    assert cfg.short_crop == "left"
    assert cfg.short_crop_x == 0.25
    assert cfg.smart_crop_enabled is False
    assert cfg.profile == "balanced"
    assert cfg.video_encoder == "libx264"
    assert cfg.video_preset == "veryfast"
    assert cfg.video_crf == 21
    assert cfg.margin_before == 1.25
    assert cfg.margin_after == 2.75
    assert cfg.thumbnails_enabled is False
    assert cfg.thumb_candidates == 5
    assert captured["only_ids"] == {"S001"}
    assert captured["force"] is True
    assert captured["retry_failed"] is False
    assert captured["layout_root"] == manifest.parent


def test_resume_explicit_flags_override_only_what_was_passed(tmp_path: Path, monkeypatch, no_managed_path) -> None:
    manifest = _write_manifest(tmp_path, _manifest_config())
    captured: dict = {}

    def fake_run_job(job, **kwargs):
        captured["config"] = kwargs["config"]
        captured.update(kwargs)
        return {"manifest": str(manifest), "processed": 0, "skipped": 0, "failed": 0, "total": 1}

    monkeypatch.setattr(cli, "run_job", fake_run_job)
    code = cli.main(
        [
            "resume",
            "--manifest",
            str(manifest),
            "--bgm-dir",
            "outra/pasta",
            "--bgm-volume-db",
            "-7.5",
            "--subs-model",
            "small",
            "--short-crop",
            "right",
            "--crop-x",
            "0.8",
            "--no-bgm",
            "--no-subs",
            "--no-thumbs",
            "--profile",
            "turbo",
        ]
    )
    assert code == 0
    cfg: RenderConfig = captured["config"]
    assert cfg.bgm_dir == "outra/pasta"
    assert cfg.bgm_volume_db == -7.5
    assert cfg.subs_model == "small"
    assert cfg.short_crop == "right"
    assert cfg.short_crop_x == 0.8
    assert cfg.bgm_enabled is False
    assert cfg.subs_enabled is False
    assert cfg.thumbnails_enabled is False
    assert cfg.profile == "turbo"
    assert cfg.video_preset == "ultrafast"
    assert cfg.video_crf == 23
    # Campos não passados explicitamente continuam vindo do manifest.
    assert cfg.bgm_mode == "fixed"
    assert cfg.bgm_track == "tema.mp3"
    assert cfg.margin_before == 1.25
    assert cfg.margin_after == 2.75
    assert cfg.thumb_candidates == 5


def test_resume_explicit_short_crop_disables_smart_crop_from_manifest(tmp_path: Path, monkeypatch, no_managed_path) -> None:
    config = _manifest_config()
    config.update({"short_crop": "smart", "smart_crop_enabled": True})
    manifest = _write_manifest(tmp_path, config)
    captured: dict = {}

    def fake_run_job(job, **kwargs):
        captured["config"] = kwargs["config"]
        return {"manifest": str(manifest), "processed": 0, "skipped": 0, "failed": 0, "total": 1}

    monkeypatch.setattr(cli, "run_job", fake_run_job)
    assert cli.main(["resume", "--manifest", str(manifest), "--short-crop", "center"]) == 0
    cfg: RenderConfig = captured["config"]
    assert cfg.short_crop == "center"
    assert cfg.smart_crop_enabled is False


def test_batch_defaults_match_render_config_and_accepts_run_overrides(tmp_path: Path, monkeypatch, no_managed_path) -> None:
    queue = tmp_path / "fila.json"
    queue.write_text(json.dumps({"jobs": []}), encoding="utf-8")
    out = tmp_path / "saida"
    calls: list[dict] = []

    def fake_run_queue(queue_path, **kwargs):
        calls.append({"queue_path": queue_path, **kwargs})
        return {"total_jobs": 0, "failed_jobs": 0, "results": []}

    monkeypatch.setattr(cli, "run_queue", fake_run_queue)
    assert cli.main(["batch", "--queue", str(queue)]) == 0
    first = calls[-1]
    assert first["queue_path"] == queue
    assert first["output_base"] == cli._output_base(cli._build_parser().parse_args(["batch", "--queue", str(queue)]))
    assert first["default_config"] == RenderConfig()
    assert first["dry_run"] is False and first["force"] is False and first["verbose"] is False

    code = cli.main(
        [
            "batch",
            "--queue",
            str(queue),
            "--output",
            str(out),
            "--profile",
            "turbo",
            "--short-crop",
            "left",
            "--crop-x",
            "0.2",
            "--margin-before",
            "3.0",
            "--margin-after",
            "4.0",
            "--mode",
            "fast",
            "--no-bgm",
            "--subs",
            "--subs-model",
            "small",
            "--no-thumbs",
            "--bgm-dir",
            "minhas",
            "--bgm-volume-db",
            "-10",
            "--force",
            "--dry-run",
            "--verbose",
        ]
    )
    assert code == 0
    second = calls[-1]
    cfg: RenderConfig = second["default_config"]
    assert cfg.profile == "turbo"
    assert cfg.video_encoder == "libx264"
    assert cfg.video_preset == "ultrafast"
    assert cfg.video_crf == 23
    assert cfg.short_crop == "left"
    assert cfg.short_crop_x == 0.2
    assert cfg.margin_before == 3.0
    assert cfg.margin_after == 4.0
    assert cfg.mode == "fast"
    assert cfg.bgm_enabled is False
    assert cfg.subs_enabled is True
    assert cfg.subs_model == "small"
    assert cfg.thumbnails_enabled is False
    assert cfg.bgm_dir == "minhas"
    assert cfg.bgm_volume_db == -10.0
    assert second["output_base"] == out
    assert second["force"] is True and second["dry_run"] is True and second["verbose"] is True


def test_batch_per_job_overrides_still_win_over_cli_defaults(tmp_path: Path, monkeypatch, no_managed_path) -> None:
    from cortes.pipeline.queue import run_queue

    queue = tmp_path / "fila.json"
    queue.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "url": "https://www.youtube.com/watch?v=abc123",
                        "gemini": "x.txt",
                        "short_crop": "right",
                        "video_crf": 28,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    captured: list[RenderConfig] = []

    def fake_run_job(job, **kwargs):
        captured.append(kwargs["config"])
        return {"manifest": "", "processed": 0, "skipped": 0, "failed": 0, "total": 0}

    monkeypatch.setattr("cortes.pipeline.queue.run_job", fake_run_job)
    res = run_queue(
        queue,
        tmp_path / "out",
        RenderConfig(short_crop="left", video_crf=19),
        dry_run=True,
    )
    assert res["total_jobs"] == 1 and res["failed_jobs"] == 0
    assert captured[0].short_crop == "right"
    assert captured[0].video_crf == 28

def test_parse_run_batch_accept_layout_flags(no_managed_path) -> None:
    parser = cli._build_parser()
    args = parser.parse_args([
        "parse", "--gemini", "g.txt",
        "--short-layout", "split_top",
        "--short-layout-bottom", "title",
        "--broll-dir", "assets/broll",
        "--short-title", "Oi",
        "--short-title-font", "Arial",
        "--short-title-fontsize", "64",
        "--short-bottom-color", "#112233",
    ])
    assert args.short_layout == "split_top"
    assert args.short_layout_bottom == "title"
    assert args.broll_dir == "assets/broll"
    assert args.short_title == "Oi"
    assert args.short_title_font == "Arial"
    assert args.short_title_fontsize == 64
    assert args.short_bottom_color == "#112233"
    cfg = cli._config_from_args(args)
    assert cfg.short_layout == "split_top"
    assert cfg.short_layout_bottom == "title"
    assert cfg.short_broll_dir == "assets/broll"
    assert cfg.short_title_text == "Oi"
    assert cfg.short_title_font == "Arial"
    assert cfg.short_title_fontsize == 64
    assert cfg.short_bottom_color == "#112233"

    args_run = parser.parse_args(["run", "--gemini", "g.txt", "--short-layout", "split_top", "--short-layout-bottom", "broll"])
    assert args_run.short_layout == "split_top"
    assert args_run.short_layout_bottom == "broll"
    cfg_run = cli._config_from_args(args_run)
    assert cfg_run.short_layout == "split_top"
    assert cfg_run.short_layout_bottom == "broll"

    args_batch = parser.parse_args(["batch", "--queue", "q.json", "--short-layout", "split_top"])
    assert args_batch.short_layout == "split_top"
    cfg_batch = cli._config_from_args(args_batch)
    assert cfg_batch.short_layout == "split_top"


def test_resume_preserves_and_overrides_layout(tmp_path: Path, monkeypatch, no_managed_path) -> None:
    config = _manifest_config()
    config.update({
        "short_layout": "split_top",
        "short_layout_bottom": "blur",
        "short_broll_dir": "assets/broll",
        "short_title_text": "Titulo",
        "short_title_font": "Arial",
        "short_title_fontsize": 72,
        "short_bottom_color": "black",
    })
    manifest = _write_manifest(tmp_path, config)
    captured: dict = {}

    def fake_run_job(job, **kwargs):
        captured["config"] = kwargs["config"]
        return {"manifest": str(manifest), "processed": 0, "skipped": 0, "failed": 0, "total": 1}

    monkeypatch.setattr(cli, "run_job", fake_run_job)

    # sem override: preserva
    assert cli.main(["resume", "--manifest", str(manifest)]) == 0
    cfg = captured["config"]
    assert cfg.short_layout == "split_top"
    assert cfg.short_layout_bottom == "blur"
    assert cfg.short_title_text == "Titulo"

    # override expl?cito: aplica
    assert cli.main(["resume", "--manifest", str(manifest), "--short-layout", "fill", "--short-layout-bottom", "title", "--short-title", "Novo"]) == 0
    cfg2 = captured["config"]
    assert cfg2.short_layout == "fill"
    assert cfg2.short_layout_bottom == "title"
    assert cfg2.short_title_text == "Novo"

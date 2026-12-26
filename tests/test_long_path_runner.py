from __future__ import annotations

import json
from pathlib import Path

from cortes.config import RenderConfig
from cortes.models import VideoJob
from cortes.media.probe import MediaInfo
from cortes.utils.subprocessx import CmdResult
import cortes.pipeline.runner as runner


def _base_job(tmp_path: Path, title: str) -> tuple[VideoJob, Path]:
    source = tmp_path / 'fonte.mp4'
    source.write_bytes(b'fake')
    gemini = tmp_path / 'gemini.txt'
    gemini.write_text(
        f"## Shorts (9:16)\n- Título: {title}\n  Tempo: 00:01 - 00:05\n",
        encoding='utf-8',
    )
    job = VideoJob(url='', gemini_text=gemini.read_text(encoding='utf-8'), source_file=str(source), only='short')
    return job, tmp_path / 'output'


def _patch_common(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(runner, 'check_all', lambda: [])
    monkeypatch.setattr(runner, 'missing_required', lambda statuses: [])
    monkeypatch.setattr(runner, 'probe_media', lambda p: MediaInfo(path=Path(p), duration_sec=30.0, width=854, height=480, fps=30.0, has_audio=True))
    monkeypatch.setattr(runner, 'run_cmd', lambda cmd, timeout=60: CmdResult(cmd=list(cmd), returncode=0, stdout='{}', stderr=''))


def test_run_job_uses_short_output_names_for_long_titles(tmp_path: Path, monkeypatch) -> None:
    long_title = 'Historia incrivel sobre tecnologia e carros ' * 20 + ' com muitas palavras repetidas'
    job, out_base = _base_job(tmp_path, long_title)
    _patch_common(monkeypatch, tmp_path)

    seen_cmds: list[list[str]] = []

    def fake_run_ffmpeg(cmd, timeout=3600):
        seen_cmds.append(list(cmd))
        Path(cmd[-1]).write_bytes(b'mp4data')
        return CmdResult(cmd=list(cmd), returncode=0, stdout='', stderr='')

    monkeypatch.setattr(runner, 'run_ffmpeg', fake_run_ffmpeg)
    cfg = RenderConfig(subs_enabled=False, thumbnails_enabled=False, bgm_enabled=False, smart_crop_enabled=False, short_crop='center')
    result = runner.run_job(job, output_base=out_base, config=cfg, dry_run=False, force=False, verbose=False)

    assert result['processed'] == 1
    manifest = json.loads(Path(result['manifest']).read_text(encoding='utf-8'))
    out_path = Path(manifest['clips']['S001']['output_path'])
    assert out_path.name == '001_short.mp4'
    # pasta tem slug curto (sem repetição exagerada no nome do arquivo)
    assert len(out_path.parent.name) <= 60
    # o tmp também deve ser curto (não contém o título inteiro)
    ffmpeg_out = Path(seen_cmds[-1][-1])
    assert ffmpeg_out.name == '001_short.tmp.mp4'


def test_run_job_reports_diagnostic_when_output_missing_with_long_path(tmp_path: Path, monkeypatch) -> None:
    long_title = 'Historia incrivel sobre tecnologia e carros ' * 30
    job, out_base = _base_job(tmp_path, long_title)
    _patch_common(monkeypatch, tmp_path)

    def fake_run_ffmpeg(cmd, timeout=3600):
        # Simula ffmpeg "ok" mas arquivo não visível (caso MAX_PATH/WinError 3).
        return CmdResult(cmd=list(cmd), returncode=0, stdout='', stderr='')

    monkeypatch.setattr(runner, 'run_ffmpeg', fake_run_ffmpeg)
    cfg = RenderConfig(subs_enabled=False, thumbnails_enabled=False, bgm_enabled=False, smart_crop_enabled=False, short_crop='center')
    result = runner.run_job(job, output_base=out_base, config=cfg, dry_run=False, force=False, verbose=False)

    assert result['failed'] == 1
    manifest = json.loads(Path(result['manifest']).read_text(encoding='utf-8'))
    err = manifest['clips']['S001']['error']
    assert 'nao foi criado corretamente' in err
    assert '001_short.tmp.mp4' in err
    assert ('arquivo nao encontrado' in err) or ('possível caminho longo' in err) or ('path=' in err)


def test_run_job_reports_size_error_context(tmp_path: Path, monkeypatch) -> None:
    job, out_base = _base_job(tmp_path, 'Titulo normal')
    _patch_common(monkeypatch, tmp_path)

    def fake_run_ffmpeg(cmd, timeout=3600):
        Path(cmd[-1]).write_bytes(b'mp4data')
        return CmdResult(cmd=list(cmd), returncode=0, stdout='', stderr='')

    real_exists = runner.path_exists
    real_file_size = runner.file_size

    def flaky_exists(p):
        # finge que o tmp existe, mas o stat vai falhar (simula WinError 3 em stat)
        return real_exists(p)

    def flaky_file_size(p):
        if str(p).endswith('.tmp.mp4'):
            raise OSError(3, 'caminho longo simulado', str(p))
        return real_file_size(p)

    monkeypatch.setattr(runner, 'run_ffmpeg', fake_run_ffmpeg)
    monkeypatch.setattr(runner, 'path_exists', flaky_exists)
    monkeypatch.setattr(runner, 'file_size', flaky_file_size)

    cfg = RenderConfig(subs_enabled=False, thumbnails_enabled=False, bgm_enabled=False, smart_crop_enabled=False, short_crop='center')
    result = runner.run_job(job, output_base=out_base, config=cfg, dry_run=False, force=False, verbose=False)

    assert result['failed'] == 1
    manifest = json.loads(Path(result['manifest']).read_text(encoding='utf-8'))
    err = manifest['clips']['S001']['error']
    assert 'erro_ao_ler_tamanho' in err
    assert 'caminho longo simulado' in err

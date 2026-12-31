"""Esqueletos T29 (Fase 1): testes pesados/online marcados.

Pulados por padrão. Para habilitar a coleta/execução destes markers:
  - defina CORTES_HEAVY_TESTS=1, OU
  - selecione o marker explicitamente: pytest -m heavy / -m online

Mesmo habilitados, cada teste só executa quando o pré-requisito real do
ambiente está presente (URL/chave/binário/modelo); caso contrário, faz skip
com motivo claro. Nenhum teste aqui faz rede/build real por conta própria.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def _require_env(name: str, what: str) -> str:
    value = _env(name)
    if not value:
        pytest.skip(f"pré-requisito ausente: defina {name} para {what}")
    return value


def _require_bin(name: str) -> str:
    path = shutil.which(name)
    if not path:
        pytest.skip(f"pré-requisito ausente: binário '{name}' não encontrado no PATH")
    return path


@pytest.mark.online
@pytest.mark.heavy
def test_youtube_download_real_t29(tmp_path: Path) -> None:
    """YouTube download real (rede + yt-dlp/ffmpeg)."""
    url = _require_env("CORTES_TEST_YOUTUBE_URL", "testar download real do YouTube")
    _require_bin("yt-dlp")
    _require_bin("ffmpeg")
    # Placeholder seguro: não dispara rede/build automaticamente.
    pytest.skip(
        "placeholder T29: esqueleto pronto; implementar download real quando o "
        f"ambiente estiver autorizado (url={url!r}, tmp={tmp_path})."
    )


@pytest.mark.online
@pytest.mark.heavy
def test_whisper_real_t29(tmp_path: Path) -> None:
    """Transcrição/legenda real com faster-whisper + modelo real."""
    model = _env("CORTES_TEST_WHISPER_MODEL") or "small"
    try:
        import faster_whisper  # noqa: F401
    except Exception:
        pytest.skip("pré-requisito ausente: faster-whisper não instalado")
    _require_bin("ffmpeg")
    # Placeholder seguro: não baixa modelo nem processa mídia real automaticamente.
    pytest.skip(
        "placeholder T29: esqueleto pronto; implementar validação Whisper real "
        f"(model={model!r}, tmp={tmp_path})."
    )


@pytest.mark.heavy
def test_smart_crop_tracking_real_t29() -> None:
    """Smart crop com detector/tracking real (mediapipe ou OpenCV haarcascade)."""
    has_cv2 = False
    has_mediapipe = False
    try:
        import cv2  # noqa: F401

        has_cv2 = True
    except Exception:
        pass
    try:
        import mediapipe  # noqa: F401

        has_mediapipe = True
    except Exception:
        pass
    if not (has_cv2 or has_mediapipe):
        pytest.skip("pré-requisito ausente: instale opencv-contrib-python e/ou mediapipe")
    pytest.skip(
        "placeholder T29: esqueleto pronto; implementar validação de tracking real "
        f"(cv2={has_cv2}, mediapipe={has_mediapipe})."
    )


@pytest.mark.online
def test_gemini_real_t29() -> None:
    """Chamada real à API Gemini (requer chave e rede)."""
    _require_env("GEMINI_API_KEY", "testar integração real com Gemini")
    model = _env("GEMINI_MODEL") or "(default)"
    pytest.skip(
        "placeholder T29: esqueleto pronto; implementar chamada real Gemini "
        f"(model={model!r}) sem expor segredo."
    )


@pytest.mark.heavy
def test_build_real_t29() -> None:
    """Build real (runtime/PyInstaller/build_release) em ambiente com espaço."""
    _require_env("CORTES_TEST_BUILD", "autorizar build real (ex.: CORTES_TEST_BUILD=1)")
    _require_bin("pyinstaller")
    pytest.skip(
        "placeholder T29: esqueleto pronto; implementar build real fora do HD externo "
        "(build_runtime.py + PyInstaller + build_release.py)."
    )


@pytest.mark.heavy
def test_exe_updater_browser_real_t29() -> None:
    """Validação real do .exe/updater/navegador (ambiente Windows dedicado)."""
    _require_env(
        "CORTES_TEST_EXE",
        "autorizar validação real de .exe/updater/navegador",
    )
    pytest.skip(
        "placeholder T29: esqueleto pronto; implementar validação real de "
        "instalação/atualização/rollback/UI no navegador."
    )

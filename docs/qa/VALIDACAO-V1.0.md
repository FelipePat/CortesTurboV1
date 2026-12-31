# Validação real V1.0 (T27/T29) — registro de evidências

> Documento de registro (não é laudo QA). Preencher com evidências reais quando os testes pesados/online forem executados. Itens não executados devem ficar como **NÃO VERIFICADO** com motivo — nunca marcar como aprovado por inferência.

- Projeto: `Projetos/2026/cortes-turbo`
- Versão alvo: v1.0.0
- Atualizado em: 2026-12-31
- Responsável pelo registro: (preencher)

## Como habilitar os testes marcados (T29)

Os testes pesados/online ficam **pulados por padrão**. Para habilitar:

```powershell
$env:CORTES_HEAVY_TESTS = "1"
python -m pytest -q -m "heavy or online" tests/test_heavy_online_t29.py
```

Também é possível selecionar o marker explicitamente (`-m heavy` / `-m online`); o gate do projeto aceita seleção explícita ou `CORTES_HEAVY_TESTS=1`.
Mesmo habilitados, os esqueletos só executam quando os pré-requisitos do ambiente estão presentes (variáveis/binários/modelos) e, por enquanto, permanecem como placeholder seguro.

## Pré-requisitos (registrar quando executar)

| Item | Valor |
|---|---|
| Data/hora |  |
| Máquina/OS |  |
| Python |  |
| FFmpeg/ffprobe |  |
| yt-dlp |  |
| faster-whisper/modelo |  |
| Detector (mediapipe/opencv) |  |
| GEMINI_API_KEY configurada? | (sim/não, sem expor valor) |
| Espaço em disco (build) |  |

## Registro por item

| ID | Item | Status | Comando / evidência | Resultado / observações |
|---|---|---|---|---|
| V-01 | Download real YouTube (curto) | NÃO VERIFICADO | `CORTES_HEAVY_TESTS=1` + `CORTES_TEST_YOUTUBE_URL=<url> pytest -m online -k youtube_download_real_t29` |  |
| V-02 | Whisper real (legenda queimada) | NÃO VERIFICADO | `CORTES_HEAVY_TESTS=1` pytest -m heavy -k whisper_real_t29` (requer faster-whisper + modelo + ffmpeg) |  |
| V-03 | Smart crop com tracking real | NÃO VERIFICADO | `CORTES_HEAVY_TESTS=1` pytest -m heavy -k smart_crop_tracking_real_t29` (requer mediapipe/opencv) |  |
| V-04 | Gemini real | NÃO VERIFICADO | `CORTES_HEAVY_TESTS=1` + `GEMINI_API_KEY` pytest -m online -k gemini_real_t29` |  |
| V-05 | Build real (runtime/PyInstaller/build_release) | NÃO VERIFICADO | `CORTES_HEAVY_TESTS=1` + `CORTES_TEST_BUILD=1` pytest -m heavy -k build_real_t29` (preferir CI/máquina com espaço) |  |
| V-06 | .exe / updater / navegador | NÃO VERIFICADO | `CORTES_HEAVY_TESTS=1` + `CORTES_TEST_EXE=1` pytest -m heavy -k exe_updater_browser_real_t29` |  |
| V-07 | CI / workflow release no GitHub | NÃO VERIFICADO | (link do run / evidência) |  |

## Limitações

- (preencher durante a validação real)

# Laudo QA - T53 Split Layout Shorts 9:16 (1.x) - RE-HOMOLOGAÇÃO

- **Data:** 2026-12-31
- **Projeto:** `Projetos/2026/cortes-turbo`
- **Agente:** QA (homologação independente, somente leitura de código)
- **Escopo:** Re-homologação do T53 / CA-S1..CA-S12 (`docs/SPEC-SPLIT-LAYOUT.md`) após correções dos achados P1 do laudo `LAUDO-QA-T53-split-layout-2026-12-31.md`.
- **Base inspecionada:** working tree local (não commitado), branch `main` @ `c26fa06` (HEAD). Sem push/commit/tag.
- **Veredito:** **APROVADO COM RESSALVAS**

## 1) Resumo executivo

Os três bloqueios P1 do laudo anterior foram corrigidos e confirmados por evidência: (A1) título com `% " ' : \` e acentos não quebra mais o `drawtext` com `textfile` (escape de `%`/`\` implementado; E2E real ffmpeg passou com o exemplo da spec); (A2) flags de layout expostas em `add_common_render_args` e aceitas por `parse/run/batch/resume` (help + testes); (A3) regressão do prompt Gemini restaurada e suíte completa verde. Smoke E2E real revalidou CA-S1/S2/S4/S5 e o caso de título (CA-S6). Ressalvas remanescentes: drift de source-cleanup fora do T53 no working tree (A4, decisão pendente), sem E2E real com Whisper/legendas queimadas (CA-S3 parcial), smart crop com tracking real não comprovado (mediapipe ausente), concorrência (CA-S12) não testada, pipeline 16:9 não reexecutado nesta rodada.

## 2) Ambiente / ferramentas

- OS: Windows (workspace `D:\`; projeto em `D:\Projetos\2026\cortes-turbo`).
- Python: `C:\Users\FelipePamplona\AppData\Local\Programs\Python\Python312\python.exe` (3.12)
- Node: `C:\Program Files\nodejs\node.exe`
- FFmpeg/ffprobe: disponíveis no PATH (usados no E2E real).
- Rede: não usada. Whisper/modelo não executado.

## 3) Confirmação dos fixes P1

### A1 (P1, CA-S6) — CORRIGIDO
- **Código:** `cortes/media/ffmpeg.py` adiciona `escape_drawtext_textfile_text()` que escapa `\` -> `\\` e `%` -> `\%` para o conteúdo do `textfile` do drawtext; `build_title_drawtext()` usa `textfile=` (sem `text=` inline). `cortes/pipeline/runner.py` grava o título com `escape_drawtext_textfile_text(layout_title_text)` antes de escrever o `.title_<clip>.txt`.
- **Teste alvo:** incluído na suíte (28 passed no subconjunto informado; suíte completa 251 passed).
- **E2E real (ffmpeg, sintético, temp/CORTES_DATA_DIR temp):** `short_layout=split_top`, `short_layout_bottom=title`, `short_title_text='Teste: "olá" 100% — café/ação \ fim'` (contém `%`, aspas, acentos, dois-pontos, barra, barra invertida, espaço). Resultado: `processed=1 failed=0`, output `1080x1920`, duração `6.00s`, `1` stream de áudio. Manifest (`clips.S001.shorts_v1.layout`): `mode=split_top`, `bottom=title`, `top_area=1080x960@0,0`, `bottom_area=1080x960@0,960`, `title_text='Teste: "olá" 100% — café/ação \ fim'`. Comando ffmpeg registrou `drawtext=...:textfile='.../.title_S001.txt':...` (sem `text=` inline). Sem leftover `.title_S001.txt` nem `*.tmp.mp4` após sucesso.

### A2 (P1, T53.7) — CORRIGIDO
- **CLI help:** `python -m cortes run --help` lista `--short-layout`, `--short-layout-bottom`, `--broll-dir`, `--short-title`, `--short-title-font`, `--short-title-fontsize`, `--short-bottom-color`. `parse --help` e `batch --help` também listam as flags de layout.
- **Wiring:** flags em `add_common_render_args` (parse/run/batch), `_config_from_args` mapeia os campos, `resume` aceita overrides (default None preserva manifest) e `cmd_resume` aplica.
- **Testes:** `tests/test_cli.py` cobre parse/run/batch aceitando as flags e `resume` preservando/overriding layout (28 passed no subconjunto).

### A3 (P1, regressão) — CORRIGIDO
- `python -m pytest -q tests/test_split_layout.py tests/test_split_layout_server.py tests/test_cli.py tests/test_gemini_prompt.py` => **28 passed** (1.02s).
- `node --check frontend/app.js` => **OK** (exit 0).
- `python -m pytest -q` (suíte completa) => **251 passed in 16.79s** (0 failed).

### A5 (P2) — COBERTO
- Teste de resume preserve/override layout presente em `tests/test_cli.py` (passa).

### A8 (P3) — CORRIGIDO (inspeção)
- `server.py` resolve `broll_dir` dentro de `DATA_DIR` e preserva forma relativa quando a entrada é relativa (`str(resolved.relative_to(DATA_DIR.resolve()))`), evitando vazar caminho absoluto no manifest/config nesse caso.

## 4) Smoke E2E real (ffmpeg) — revalidação

Fonte sintética: `testsrc 854x480@30 + sine 440Hz`, 6s. B-roll sintético: `color 640x360 + sine 220Hz`, 2s. Gemini mínimo (1 short 00:00-00:05). Execução via `run_job` (Python) em `%TEMP%\cortes-qa-t53-rehom` com `CORTES_DATA_DIR` temp.

| Caso | Config | Resultado | ffprobe | Layout manifest |
|---|---|---|---|---|
| A. Fill default (CA-S1) | default (`fill`) | processed=1 failed=0 | 1080x1920, 6.00s, 1 áudio (aac) | `mode=fill`, `bottom=blur`, top/bottom 1080x960@0,0/0,960 |
| B. Split blur (CA-S2) | `split_top/blur` | processed=1 failed=0 | 1080x1920, 6.00s, 1 áudio | `mode=split_top`, `bottom=blur`, áreas 1080x960/1080x960 |
| D. Split title chars especiais (CA-S6/A1) | `split_top/title`, title=`Teste: "olá" 100% — café/ação \ fim` | processed=1 failed=0 | 1080x1920, 6.00s, 1 áudio | `mode=split_top`, `bottom=title`, `title_text` preservado |
| C. Split b-roll (CA-S4) | `split_top/broll`, broll_dir temp | processed=1 failed=0 | 1080x1920, 6.00s, 1 áudio | `mode=split_top`, `bottom=broll`, `broll_path` + `broll_seed` presentes |
| E. Split solid | `split_top/solid`, `#112233` | processed=1 failed=0 | 1080x1920, 6.00s, 1 áudio | `mode=split_top`, `bottom=solid` |
| S5. B-roll ausente (CA-S5) | `split_top/broll`, dir inexistente | processed=0 failed=1 | sem MP4 | erro claro: `B-roll nao encontrado em ... Coloque um video ... ou use --short-layout-bottom blur/title/solid.` |

Observações: b-roll (caso C) produziu 1 stream de áudio (sem áudio do b-roll). Limpeza de temporários OK (sem `.title_*.txt` / `*.tmp.mp4` remanescentes no caso D).

## 5) Reavaliação por critério (foco pedido)

| CA | Status | Evidência |
|---|---|---|
| CA-S1 Default preservado (`fill`) | **PASS** | E2E caso A: 1080x1920, 6s, 1 áudio, `short_layout=fill`. Suíte verde. |
| CA-S2 Split blur padrão | **PASS** | E2E caso B: 1080x1920, `split_top/blur`, áreas 960/960. |
| CA-S3 Legenda ancorada no topo | **PASS parcial (cálculo/wiring) / LIMITADO (Whisper real)** | Não reexecutado E2E com Whisper/ASS queimado (sem rede/modelo). Código/testes de margem efetiva já presentes na base (laudo anterior) e suíte verde; sem evidência de regressão. |
| CA-S4 B-roll loop mudo | **PASS** | E2E caso C: 6.00s (loop), 1 áudio, manifest com `broll_path`/`broll_seed`. |
| CA-S5 B-roll ausente falha claramente | **PASS** | E2E caso S5: failed=1, erro claro com caminho e alternativas; nenhum MP4. |
| CA-S6 Título com escaping seguro | **PASS** | E2E caso D com `% " ' : \` e acentos: render OK 1080x1920; `textfile` usado; título preservado no manifest. A1 corrigido. |
| CA-S7 Compatibilidade smart crop + BGM + split | **LIMITADO (não reexecutado)** | Não re-smoke nesta rodada. Cobertura anterior + suíte verde; risco residual baixo, mas sem nova evidência E2E real. |
| CA-S8 Resume preserva/override layout | **PASS** | Teste dedicado `test_resume_preserves_and_overrides_layout` passa; lógica de resume/merge preservada. |
| CA-S9 API valida enums | **PASS** | `tests/test_split_layout_server.py` passa no subconjunto (28 passed) e na suíte completa (251). |
| CA-S10 Sem regressão na suíte leve | **PASS** | `python -m pytest -q` => 251 passed; `node --check frontend/app.js` OK. |
| CA-S11 Segurança/validação | **PASS (itens verificados)** | Validação de enum/cor/broll_dir dentro de DATA_DIR coberta por testes/inspeção (A8). Sem nova evidência de travessia além do já coberto. |
| CA-S12 Temporários/concorrência | **PASS parcial** | Limpeza de temp confirmada no caso D (sem leftovers). Concorrência não testada. |

## 6) Drift A4 (source-cleanup, fora do T53)

- **Confirmado como drift isolado de source-cleanup:** `cortes/pipeline/checkpoint.py` alterado para preservar metadados existentes (ex.: `source_deleted`) ao mesclar base — comentário e lógica referem `source_deleted` (feature de limpeza de fonte), não layout split. `tests/test_source_cleanup.py` (novo, untracked) cobre `delete_source_after_done`/limpeza de fonte baixada.
- **Conflito com T53:** não observado. A suíte completa (que inclui `test_source_cleanup.py`) passou (251 passed). O diff de T53 (layout) e o diff de source-cleanup coexistem no working tree, mas são funcionalidades distintas.
- **Ressalva:** o working tree permanece com escopo misturado (source-cleanup + T53). Isso não bloqueia a correção técnica do T53, mas exige decisão do dono/Dev sobre commit/isolamento antes de release.

## 7) Achados remanescentes

### P2 (médio)
- **R1 - Escopo misturado no working tree:** alterações de source-cleanup (`config/cli/server/runner/frontend/checkpoint` + `tests/test_source_cleanup.py`) convivem com T53 sem isolamento de commit/PR. Risco de aceite/release confuso.
- **R2 - CA-S3 sem E2E real de Whisper/ASS queimado:** margem efetiva validada por cálculo/wiring/testes, mas sem render real com legendas.
- **R3 - CA-S7 sem re-smoke E2E nesta rodada:** compatibilidade split+BGM+smart-crop não reexecutada (suíte verde).
- **R4 - Concorrência (CA-S12) não testada.**

### P3 (baixo)
- **R5 - Manifest de `fill` registra bloco de layout com áreas/bottom:** inofensivo e até útil para diagnóstico, mas levemente além do mínimo "omitir ou registrar mode=fill".
- **R6 - Pipeline 16:9 (longos) não reexecutado em E2E real nesta rodada.**

## 8) Limitações (não aprovadas por inferência)

- Sem E2E com Whisper real / legendas queimadas (CA-S3 parcial).
- Sem smart crop com tracking real (mediapipe ausente; haarcascade não comprovado no ambiente).
- Sem teste de concorrência (CA-S12).
- Sem E2E real de pipeline longo 16:9 nesta rodada.
- Nenhum CAs V1.0 (CA1-CA28) foi marcado/revalidado como concluído nesta re-homologação.

## 9) Veredito

**APROVADO COM RESSALVAS** para a correção dos P1 do T53 (A1/A2/A3/A5/A8), com ressalvas R1-R6 acima.

- Bloqueios P1 anteriores: **resolvidos** (A1/A2/A3 confirmados).
- Suíte completa: **251 passed, 0 failed**. `node --check frontend/app.js`: OK.
- E2E real ffmpeg (A1/CA-S6, CA-S1/S2/S4/S5): **PASS**.

Recomendação antes de considerar a feature "pronta para fechar": (1) dono/Dev decidir isolamento/commit do drift source-cleanup (R1); (2) quando houver ambiente/modelo, rodar 1 E2E real com `--subs` no split (R2); (3) opcional smoke split+BGM+smart-crop real (R3).

## 10) Linha sugerida para PLANO.md (não aplicada pelo QA)

> **2026-12-31 - QA re-homologação T53 (split layout):** APROVADO COM RESSALVAS. P1 A1/A2/A3 corrigidos e confirmados (E2E ffmpeg com título contendo `% " ' : \` => 1080x1920 ok; CLI parse/run/batch aceitam flags; suíte 251 passed, node --check ok). Ressalvas: drift source-cleanup fora do T53 ainda no working tree (decisão de isolamento/commit pendente), sem E2E Whisper real (CA-S3 parcial), sem smart-crop tracking real, sem teste de concorrência. CAs V1.0 não marcados.

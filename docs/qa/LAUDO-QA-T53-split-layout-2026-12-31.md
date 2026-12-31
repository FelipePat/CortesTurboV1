# Laudo QA - T53 Split Layout Shorts 9:16 (1.x)

- **Data:** 2026-12-31
- **Projeto:** `Projetos/2026/cortes-turbo`
- **Agente:** QA (homologação independente, somente leitura de código)
- **Escopo:** T53 / CA-S1..CA-S12 (`docs/SPEC-SPLIT-LAYOUT.md`) - Split Layout para Shorts 9:16
- **Base inspecionada:** working tree local (não commitado), branch `main` @ `c26fa06` (HEAD). Sem push/commit/tag.
- **Veredito:** **REPROVADO**

## 1) Resumo executivo

A implementação entrega o núcleo do layout split (filter_complex, áreas 960/960, blur/broll/solid, ancoragem de legenda, API de validação, manifest/layout) e a suíte-alvo reportada pelo Dev passa (17 testes). Porém há **bloqueios P1**: (1) CA-S6 falha no E2E real com o próprio exemplo da spec (`%` em título quebra `drawtext` mesmo com `textfile`), (2) as flags CLI de layout foram adicionadas apenas no `resume`, **não** em `run`/`batch`/`parse` (contraria T53.7 e os exemplos da spec/CA-S1/CA-S2), e (3) a suíte completa falha por regressão introduzida no working tree (`tests/test_gemini_prompt.py`), contrariando a alegação do Dev de "falha preexistente não relacionada".

## 2) Ambiente / ferramentas

- OS: Windows (workspace `D:\`; projeto em `D:\Projetos\2026\cortes-turbo`).
- Python: `C:\Users\FelipePamplona\AppData\Local\Programs\Python\Python312\python.exe` (3.12)
- Node: `C:\Program Files\nodejs\node.exe`
- FFmpeg: `ffmpeg version 9.1-full_build-www.gyan.dev` (WinGet Gyan.FFmpeg) - `ffmpeg`/`ffprobe` OK.
- `python -m cortes check`: ffmpeg/ffprobe/yt-dlp/js-runtime/faster-whisper 1.2.1/opencv 5.1.0 OK; `mediapipe` ausente; `opencv` sem haarcascade (smart crop real com tracking não comprovado; fallback esperado).
- Rede: não usada nos testes. Modelos Whisper não baixados/executados no E2E.

## 3) Inspeção de diff / escopo

`git status --short`: M `PLANO.md, README.md, cortes/cli.py, cortes/config.py, cortes/media/ffmpeg.py, cortes/media/subtitles.py, cortes/paths.py, cortes/pipeline/checkpoint.py, cortes/pipeline/runner.py, frontend/app.js, frontend/index.html, server.py`; ?? `docs/SPEC-SPLIT-LAYOUT.md, tests/test_source_cleanup.py, tests/test_split_layout.py, tests/test_split_layout_server.py`.

### Drift fora do escopo T53 (confirmado)
- `cortes/pipeline/checkpoint.py`: **mudança fora do escopo T53**. Alterou merge de manifest (`merged = dict(existing.data); merged.update(base)`) para preservar metadados (ex.: `source_deleted`). Comentário cita `source_deleted` (feature de limpeza de fonte), não layout split.
- `tests/test_source_cleanup.py`: **arquivo novo fora do escopo T53**. Cobre `delete_source_after_done`/limpeza de fonte baixada; sem relação com layout split.
- **Escopo misturado no working tree:** `config.delete_source_after_done` + CLI `--delete-source` + server `delete_source/no_delete_source/keep_source` + runner (`_source_cleanup_reason/_delete_downloaded_source`, re-download/limpeza) + frontend checkbox "Excluir fonte baixada..." + `checkpoint.py`. Isso é feature/ajuste de limpeza de fonte, **não T53**. Não foi homologado funcionalmente além da execução da suíte.
- `frontend/app.js`: além do T53 (payload layout), houve **reescrita grande do prompt Gemini** (`geminiPromptTemplate`) e mudança de textos. Isso **quebra** `tests/test_gemini_prompt.py` (A3).

## 4) Testes executados (evidência)

| Comando | Resultado |
|---|---|
| `python -m pytest -q tests/test_split_layout.py tests/test_split_layout_server.py` | **17 passed** (1.67s) |
| `node --check frontend/app.js` | **OK** (exit 0, sem saída) |
| `python -m pytest -q` (suíte completa) | **246 passed, 1 failed** (18.05s) |

Falha da suíte completa:
- `tests/test_gemini_prompt.py::test_ask_gemini_prompt_has_title_and_description_rules` — `AssertionError` (`'REGRAS DE T?TULO'` não encontrado no template atual). O teste existe no commit `c26fa06` e o `frontend/app.js` foi modificado no working tree atual; portanto a falha é **regressão do working tree atual**, não preexistente.

## 5) E2E real FFmpeg (sintético, temp + `CORTES_DATA_DIR` temp)

Fonte: `testsrc 854x480@30 + sine 440Hz`, 6s (`fonte.mp4`), em `%TEMP%\cortes-qa-t53-b05314bc`. B-roll sintético: `color 640x360 + sine 220Hz`, 2s. Gemini mínimo (1 short 00:00-00:05). Saídas em `%TEMP%` (nenhum uso de `Documentos\CortesTURBO`).

| Caso | Config | Resultado | ffprobe | Layout manifest |
|---|---|---|---|---|
| A. Fill default (CA-S1) | `run_job` sem layout (default) | processed=1 failed=0 | 1080x1920, 6.0s, 1 áudio (aac) | `config.short_layout=fill`; clip layout `mode=fill,bottom=blur,top=1080x960@0,0,bottom=1080x960@0,960` |
| B. split_top + blur (CA-S2) | `short_layout=split_top`, bottom blur | processed=1 failed=0 | 1080x1920, 6.0s, 1 áudio | `mode=split_top,bottom=blur`, áreas 1080x960/1080x960 (y=0/y=960) |
| C. split_top + broll (CA-S4) | `short_layout_bottom=broll`, `short_broll_dir=<tmp>` | processed=1 failed=0 | 1080x1920, 6.0s, **1 áudio** (aac) | `mode=split_top,bottom=broll`, `broll_path` preenchido, `broll_seed=video_local-S001-broll` |
| D. split_top + title (CA-S6) | `bottom=title`, título `Teste: "olá" 100% — café/ação` | **FAILED** (ffmpeg) | n/a (sem MP4) | falha antes de gravar layout final; erro: `Stray % near ' ? caf?/a??o'` (drawtext) |
| D'. title sem `%` (controle) | mesmo caso sem `100%` | processed=1 failed=0 | 1080x1920, 6.0s, 1 áudio | `title_text='Teste: "ol?" caf?/a??o'` registrado; render ok |
| E. split_top + solid | `bottom=solid`, color `#112233` | processed=1 failed=0 | 1080x1920, 6.0s, 1 áudio | `mode=split_top,bottom=solid`, áreas 960/960 |
| F. split + BGM + smart_crop (CA-S7) | `split_top/blur + bgm_enabled(random) + smart_crop_enabled` (BGM sintético em DATA_DIR temp) | processed=1 failed=0 | 1080x1920, 6.0s, 1 áudio | layout split_top/blur; manifest registrou `bgm` e `smart_crop` (tracking real não comprovado: sem mediapipe/haarcascade) |

Observações E2E:
- CA-S4: duração 6.0s (b-roll 2s => loop preenchido). Áudio único (`0:a:0?`), sem áudio do b-roll (comando debug mostrou 2 inputs, sem map de áudio do input 1; ffprobe confirmou 1 stream).
- E2E executado via `run_job` (Python) porque a CLI `run` **não aceita** as flags de layout (A2). Pipeline validado; lacuna de CLI confirmada.

## 6) Verificação por critério (CA-S1..CA-S12)

| CA | Status | Evidência |
|---|---|---|
| CA-S1 Default preservado (`fill`) | **PASS (parcial por CLI)** | E2E caso A: 1080x1920, config `short_layout=fill`, layout registrado. `build_cut_command` fill mapeia 1 input. Shape confirmada por `test_fill_filter_complex_unchanged_shape`. **Ressalva:** flags não expostas em run/batch/parse (A2). |
| CA-S2 Split blur padrão | **PASS (pipeline/API)** | E2E caso B: 1080x1920, `split_top/blur`, áreas 960/960. `test_split_top_blur_builds_canvas_and_areas`. |
| CA-S3 Legenda ancorada no topo | **PASS (cálculo/unit+wiring) / LIMITADO (Whisper real)** | `effective_subs_margin_v`: fill=320, split=1280, clamp=1800 (testes). Runner passa `margin_v` efetivo em 1ª e 2ª passada e registra `subs_margin_v_effective`. **Sem E2E real com Whisper/ASS queimado** (modelo/rede não usados). |
| CA-S4 B-roll loop mudo | **PASS** | E2E caso C: 6.0s, 1 áudio aac, `broll_path`+`broll_seed`. Teste confirma 2 inputs, sem map de áudio b-roll, filtro `[1:v]`. |
| CA-S5 B-roll ausente falha claramente | **PASS** | `test_broll_missing_gives_clear_error_and_no_done`: failed=1, erro contém "B-roll" e caminho; nenhum MP4. `JobError` antes do encode. |
| CA-S6 Título com escaping seguro | **REPROVADO** | E2E caso D (exemplo da spec: `Teste: "olá" 100% — café/ação`) falha: ffmpeg `Stray % near ...`. Código usa `textfile` mas não escapa `%` (`%%`) para expansão do drawtext. Teste atual só verifica `textfile=`/não-inline, não cobre `%`. Caso sem `%` passa. |
| CA-S7 Compatibilidade smart crop + BGM + split | **PASS parcial** | E2E caso F: split+bgm+smart_crop rodou; saída 1080x1920. Teste confirma BGM no input 2 (`[2:a]`, `amix`) e mapeamento `[vout]/[aout]`. Smart crop com tracking real **não comprovado** (mediapipe ausente; opencv sem haarcascade). |
| CA-S8 Resume preserva/override layout | **PASS parcial (manual), sem teste dedicado** | Manual: manifest salva `split_top/blur`; carregar config do manifest preserva; override explícito `--short-layout fill` (lógica `cmd_resume`) resulta em `fill`. Sem teste automatizado dedicado. |
| CA-S9 API valida enums | **PASS** | Server tests: layout inválido=>400; bottom inválido=>400; cor inválida=>400; `broll_dir` fora DATA_DIR=>400; payload split válido aceito (não-400 por layout). |
| CA-S10 Sem regressão suíte leve | **REPROVADO (regressão no working tree)** | `node --check frontend/app.js` OK. `python -m pytest -q` => 246 passed, **1 failed** (`test_gemini_prompt.py`) por mudança atual no prompt do `app.js`. |
| CA-S11 Segurança/validação | **PASS (itens testados)** | Cor inválida rejeitada (test + `validate_short_bottom_color`). `broll_dir` fora de `DATA_DIR` rejeitado. Travessia `..` rejeitada (ValueError). **Junction/symlink escape** (Windows `mklink /J` para fora de DATA_DIR) **rejeitado** após `resolve()+relative_to(DATA_DIR)`. |
| CA-S12 Temporários/concorrência | **PASS parcial** | Cleanup observado: falha D não deixou `.title_S001.txt` nem `.tmp.mp4`; sucesso também limpo. Nome de temp determinístico por clip/dir. **Concorrência não testada**. |

## 7) Integridade V1.0 (não-regressão)

- **Fill default preservado:** confirmado (E2E A, 1 input, 1080x1920).
- **CAs CA1-CA28 V1.0:** não revalidados individualmente (escopo T53). Nenhum arquivo de `docs/qa/` da V1.0 foi alterado.
- **Suíte completa:** 246 passed / 1 failed. A falha é regressão do working tree atual (prompt Gemini no frontend), não evidência de quebra funcional dos CAs V1.0 conhecidos; porém a árvore **não está verde**.
- **Pipeline de longos (16:9):** não reexecutado em E2E real nesta rodada; mudanças tocam runner/ffmpeg (ramos short/layout). Sem evidência de quebra, mas não homologado aqui.

## 8) Achados

### P1 (alto/bloqueador)
- **A1 - CA-S6 REPROVADO:** título com `%` quebra render. Exemplo da spec (`Teste: "olá" 100% — café/ação`) falha com `ffmpeg drawtext: Stray % near ...`. Causa: `build_title_drawtext` usa `textfile=` mas não escapa `%` (`%%`) para expansão do drawtext. Arquivos: `cortes/media/ffmpeg.py` (`build_title_drawtext`), `cortes/pipeline/runner.py` (escrita do textfile). Reprodução: `run_job` com `short_layout=split_top,bottom=title,short_title_text='Teste: "olá" 100% — café/ação'` (fonte sintética 6s).
- **A2 - T53.7/CLI incompleto:** flags de layout existem apenas no subcomando `resume`; **ausentes em `add_common_render_args`** (parse/run/batch). Evidência: `python -m cortes run --help` não lista `--short-layout*`; `run --short-layout split_top ...` => `unrecognized arguments` (exit 2). Contraria T53.7 e exemplos da spec.
- **A3 - Regressão de teste no working tree:** `tests/test_gemini_prompt.py::test_ask_gemini_prompt_has_title_and_description_rules` falha (246/1). Causada por reescrita do prompt Gemini em `frontend/app.js` neste diff. A alegação "preexistente não relacionada" é incorreta.

### P2 (médio)
- **A4 - Escopo misturado/drift:** mudanças de "delete source after done" (`config/cli/server/runner/frontend/checkpoint` + `tests/test_source_cleanup.py`) não pertencem ao T53; aumentam risco e dificultam aceite isolado.
- **A5 - CA-S8 sem teste automatizado dedicado:** preservação/override de resume verificada manualmente; falta teste.
- **A6 - CA-S12 concorrência não validada:** cleanup ok; concorrência não testada.
- **A7 - E2E subs real não executado:** margem efetiva validada por unit/wiring, sem render real com Whisper.

### P3 (baixo)
- **A8 - `broll_dir` absoluto no config/manifest:** server resolve dentro de `DATA_DIR` (seguro) mas persiste caminho absoluto. Consistente com padrão atual, porém vaza caminho local.
- **A9 - Teste de título não cobre `%`:** `test_split_top_title_uses_textfile` não cobre `%`/expansão drawtext.

## 9) Limitações (não aprovadas por inferência)

- Sem E2E com Whisper real (legendas queimadas no split) - faster-whisper instalado, mas modelo/rede não executados; CA-S3 parcial.
- Sem smart crop com tracking real (mediapipe ausente; opencv sem haarcascade) - caso F em fallback.
- Sem teste de concorrência (CA-S12).
- Sem E2E CLI `run --short-layout ...` bem-sucedido (flags ausentes no run) - A2.
- Pipeline de longos (16:9) não reexecutado em E2E real.

## 10) Veredito

**REPROVADO**.

Motivos objetivos:
1. CA-S6 falha no E2E real com caso da própria spec (caractere `%`).
2. T53.7/CLI incompleto para `run`/`batch`/`parse` (flags só no `resume`).
3. Suíte completa não está verde (regressão introduzida no working tree).

Para re-homologação (mínimo): corrigir escape de `%` no título (e cobrir com teste/E2E), expor flags de layout em `add_common_render_args` (parse/run/batch) + teste CLI, restaurar/ajustar prompt Gemini para satisfazer `test_gemini_prompt.py` (ou atualizar teste com decisão registrada), separar/explicitar mudanças de source-cleanup fora do T53, e rerodar suíte completa + E2E real.
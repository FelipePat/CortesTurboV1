# Plano de Testes — CortesTURBO v0.6.5

- **Projeto:** `D:\Projetos\2026\cortes-turbo` (CortesTURBO)
- **Commit de referência:** `117c927` (branch local `sync/v0.6.5`) — ver ressalvas de rastreabilidade no laudo
- **Data:** 2026-12-24
- **Base dos critérios:** o projeto **não possui `PLANO.md`, `docs/BRIEFING.md`, `docs/ARQUITETURA.md` nem `AGENTS.md`**. Os critérios abaixo foram derivados do `README.md` v0.6.5 (especificação declarada atual), do código e dos testes existentes.
- **Escopo:** fluxos críticos declarados no README (download YouTube, fonte local, parse/validação Gemini, fila/retomada/cancelamento, render longo 16:9 e short 9:16, smart crop, legendas karaokê, BGM, thumbnails/prompt, copy YouTube/enrich, servidor local e segurança, launcher/updater/migração, empacotamento/release, higiene do Git).
- **Fora do escopo desta rodada:** upload automático (não existe), baixa de modelos grandes (Whisper), publicação real de release, acesso a credenciais.

## Ambiente de referência

- Windows; Python 3.12.10; pytest 9.2.0; Node v24.22.0 (usado só para `node --check`)
- FFmpeg/ffprobe 9.1 (gerenciado em `%LOCALAPPDATA%\CortesTURBO\engines\ffmpeg\9.1\...`, também no PATH)
- yt-dlp 2026.12.12 (gerenciado); 2026.12.06 no PATH
- Python do sistema: `faster_whisper` 1.2.1, `ctranslate2`, `av`, `cv2` 5.1.0 (sem haarcascade), `numpy`, `PIL` presentes; **`mediapipe` ausente**; `sounddevice` ausente
- Todo teste que grava arquivos deve usar diretório temporário via `CORTES_DATA_DIR` / `--data-dir` / `--output` (não sujar o repositório nem `Documentos\CortesTURBO` real).

## Legenda

- **Tipo:** `automatizado` = coberto por teste existente no repositório (`pytest`) ou por comando/script executável sem julgamento manual; `manual` = exige inspeção/execução assistida (rede, UI, build pesado).
- **Status esperado:** conforme README v0.6.5.
- **Severidade em caso de falha:** P0/P1/P2/P3 (ver laudo).

## 1) Funcional — núcleo e CLI

| ID | Critério / CA | Tipo | Pré-condições | Passos / comando | Resultado esperado |
|---|---|---|---|---|---|
| CT-01 | `check` informa dependências obrigatórias e opcionais | automatizado | repo no commit avaliado; ffmpeg/ffprobe/yt-dlp disponíveis | `python -m cortes check` | Exit 0; lista ffmpeg, ffprobe, yt-dlp como OK; opcionais (faster-whisper/opencv/mediapipe) reportados sem falhar o comando |
| CT-02 | Parse da resposta do Gemini gera clipes L/S com tempos e títulos | automatizado | `jobs/resposta_gemini.exemplo.txt` | `python -m cortes parse --url "https://www.youtube.com/watch?v=VIDEO_ID" --gemini jobs/resposta_gemini.exemplo.txt --out <tmp>/parsed.json` (com `CORTES_DATA_DIR=<tmp>`) | JSON com 4 clipes (L001, L002, S001, S002), `errors=[]`; títulos/hook/contexto preservados |
| CT-03 | Validação de cronômetros inválidos e formato alternativo (`Título:`, `Minutagem:`, `Descrição:`) | automatizado | entradas sintéticas | `python -m pytest -q tests/test_gemini_prompt.py` + casos manuais de `parse` | Parser aceita `Descrição` como contexto e rejeita/avisa intervalos inválidos (início ≥ fim, fora do vídeo) |
| CT-04 | Dry-run com fonte local não baixa e não renderiza | automatizado | vídeo local curto; `CORTES_DATA_DIR=<tmp>` | `python -m cortes run --source-file <tmp>/fonte.mp4 --gemini <tmp>/gemini.txt --only-shorts --dry-run --output <tmp>/output` | Exit 0; imprime plano; cria apenas layout/inputs/manifest, sem MP4 |
| CT-05 | Dry-run/`parse` com URL depende de rede (yt-dlp) para metadados | manual | rede instável/offline | `python -m cortes parse --url <youtube> --gemini ...` | Documentado se bloqueia; laudo trata como achado se não houver fallback rápido |
| CT-06 | Render de short 9:16 (1080x1920) a partir de fonte local | automatizado | vídeo 6s 854x480 com áudio; Gemini com S001 00:00–00:05; `CORTES_DATA_DIR=<tmp>` | `python -m cortes run --source-file <vid> --gemini <gem> --only-shorts --short-crop center --no-thumbs --no-subs --no-bgm --output <out>` | Exit 0; `processed=1/failed=0`; MP4 1080x1920 H.264+AAC; `manifest.json` com clipe `done` e cópia em `_publicar/short` |
| CT-07 | Render de corte longo 16:9 a partir de fonte local | automatizado | mesmo vídeo; Gemini com L001 00:00–00:05 | `python -m cortes run --source-file <vid> --gemini <gem> --only-longs --no-thumbs --no-subs --no-bgm --output <out>` | Exit 0; MP4 16:9 (mantém proporção da fonte) com áudio; manifest `done` |
| CT-08 | Reexecução sem `--force` pula clipes já concluídos | automatizado | job do CT-06 já renderizado | repetir o comando do CT-06 sem `--force` | Exit 0; `processed=0`, `skipped=1`, `failed=0`; arquivo não é re-renderizado |
| CT-09 | `--force` refaz o clipe | automatizado | job do CT-06 | repetir com `--force` | `processed=1`; MP4 regravado; status `done` |
| CT-10 | Retomada por `--only` e `--retry-failed` | automatizado | manifest com clipes em estados variados | `python -m cortes resume --manifest <manifest> --only S001` / `--retry-failed` | Apenas IDs alvo são processados; falhos são reprocessados quando solicitado |
| CT-11 | Cancelamento de job em andamento | automatizado | job em execução | `python -m pytest -q tests/test_server.py -k "active_job_and_cancel"` e POST `/api/cancel` | Job marcado `cancelled`; processo/loop interrompido; manifest não fica inconsistente |
| CT-12 | Fila JSON (`batch`) valida e processa jobs | automatizado | `jobs/exemplo.queue.json` | `python -m cortes batch --queue jobs/exemplo.queue.json --dry-run` | Aceita lista de jobs ou objeto com chave `jobs`; rejeita itens não-objeto com erro claro |
| CT-13 | Vínculo de thumbnail: gera `thumb_base.png` e `thumb_prompt.txt` e atualiza manifest/metadata | automatizado | clipe curto já renderizado em `<tmp>` | `python -m cortes thumbs --manifest <manifest> --thumb-candidates 2` | Exit 0; `thumb_base.png` e `thumb_prompt.txt` criados; manifest/metadata atualizados |
| CT-14 | `thumbs` não sobrescreve por padrão; `--force` regenera | automatizado | thumbnails já existentes | repetir `thumbs` sem e com `--force` | Sem `--force`: pula existentes (`pulados>0`); com `--force`: regenera |
| CT-15 | BGM: `random` seleciona faixa da pasta de músicas e aplica no short | automatizado | `assets/musicas/bgm.mp3` no diretório de dados; `--bgm random --force` | `python -m cortes run ... --short-crop smart --bgm random --force` | `shorts_v1.bgm.path` preenchido; render final continua com vídeo 9:16 e áudio válido |
| CT-16 | BGM desligada por padrão / `--no-bgm` / `bgm=off` | automatizado | configuração padrão | `python -m cortes run ... --no-bgm` (e UI com BGM "Desligado") | Nenhuma faixa aplicada; `bgm_enabled=false` no manifest |
| CT-17 | Smart crop em short | automatizado | `--short-crop smart`; checar dependências (mediapipe/opencv-haarcascade) | `python -m cortes run ... --short-crop smart --force` | Sem detector disponível: fallback central registrado em `shorts_v1.smart_crop.method=fallback-center` sem falhar; com detector: tracking por rosto |
| CT-18 | Legendas karaokê (faster-whisper) queimadas no short | manual | `faster-whisper` instalado e modelo `small`/`medium` disponível; áudio no clipe | `python -m cortes run ... --short-crop smart --subs --subs-model auto` | `shorts_v1.subtitles_status=burned_single_pass` (ou `burned_fallback_2pass`); ASS gerado; vídeo com legendas |
| CT-19 | Legendas em clipe sem áudio são ignoradas sem falhar | automatizado | fonte sem faixa de áudio | `python -m cortes run ... --subs` | `subtitles_status=skipped_no_audio`; render conclui `done` |
| CT-20 | `status=skipped_no_audio` e erros de legenda não derrubam o job | automatizado | falha simulada no import do whisper | executar com `faster-whisper` ausente | `subtitles_status=error`; MP4 ainda é gerado; clipe `done` |
| CT-21 | Copy YouTube via Gemini (`youtube-copy`/`enrich`) | manual | `GEMINI_API_KEY` válida; rede; job com clipes | `python -m cortes enrich --manifest <manifest>` / POST `/api/youtube-copy` com `use_gemini=true` | `metadata.json` recebe `youtube`, `youtube_title`, `youtube_description`; falhas de modelo tentam fallbacks e são registradas sem expor a chave |
| CT-22 | `enrich` sem chave falha com mensagem clara | automatizado | `GEMINI_API_KEY` ausente | `python -m cortes enrich --manifest <manifest>` | Exit ≠ 0 com mensagem `GEMINI_API_KEY não configurada`; não corrompe manifest |
| CT-23 | Exportação `_publicar` e `summary.csv` | automatizado | job renderizado | inspecionar `<out>/<job>/_publicar/**` e `exports/summary.csv` | Cópia do MP4 e sidecars em `_publicar/long|short` com prefixo `NNN_LONG|SHORT_slug`; CSV com uma linha por clipe |
| CT-24 | Manifest atômico e retomável | automatizado | interromper/retomar job | `python -m pytest -q` + inspeção de `manifest.json` | JSON válido, sem `.tmp` residual; campos `clips[id].status` coerentes |
| CT-25 | Nome do arquivo do clipe usa slug do título | automatizado | título com acentos/símbolos | render de teste | Nome seguro (`NNN_slug.mp4`) sem caracteres inválidos do Windows |

## 2) Borda e erro

| ID | Critério / CA | Tipo | Pré-condições | Passos / comando | Resultado esperado |
|---|---|---|---|---|---|
| CT-26 | Gemini sem URL e sem fonte local | automatizado | `parse` sem `--url`/`--source-file` | `python -m cortes parse --gemini <arquivo>` | Exit 2 com `Informe --url ou --source-file`; sem stacktrace |
| CT-27 | Resposta Gemini vazia ou inválida | automatizado | arquivo vazio/lixo | `parse`/`run` com arquivo vazio | Erro claro/lista de erros de parse; sem criar job inconsistente |
| CT-28 | Intervalos fora do vídeo ou invertidos | automatizado | fonte de 6s; Gemini com 00:05–00:04 e 00:00–00:20 | `parse`/`run` | Erros/avisos registrados no manifest; clipes inválidos não renderizam |
| CT-29 | Clipe curto demais / longo demais | automatizado | short 5s e long >20min | `run` com avisos | Avisos `short muito curto`/`long ...` sem abortar; limites documentados |
| CT-30 | Fonte local inexistente | automatizado | caminho inválido | `python -m cortes run --source-file <nao_existe> ...` | Erro claro; exit ≠ 0; manifest não fica `done` |
| CT-31 | Retomada/lista de job inexistente ou manifest inválido | automatizado | manifest inexistente ou JSON quebrado | `resume`/`thumbs`/`enrich` com caminho inválido | Exit 2/erro 400 com mensagem; sem exceção não tratada |
| CT-32 | Retomada com `only_ids` inexistente | automatizado | manifest sem `X999` | `resume --only X999` | Nenhum clipe processado; resumo coerente (`total=0`/skipped) |
| CT-33 | BGM habilitada sem faixas disponíveis | automatizado | pasta `assets/musicas` vazia | `run --bgm random` | Aviso `nenhuma música encontrada`; render segue sem BGM |
| CT-34 | Dependências obrigatórias ausentes | automatizado | PATH sem ffmpeg (simulado) | `python -m cortes run ...` | `JobError` listando dependências faltantes; sem render parcial |
| CT-35 | Pouco espaço em disco no destino | manual | disco quase cheio (simular/observar) | `run` com destino sem espaço | Aviso de pouco espaço e falha tratada no clipe (não no meio de escrita do manifest) |
| CT-36 | `--dry-run` com `--force`/`--only` | automatizado | fonte local | `run --dry-run` combinações | Dry-run apenas exibe plano; não altera MP4 existente |

## 3) Servidor local, UI e segurança

| ID | Critério / CA | Tipo | Pré-condições | Passos / comando | Resultado esperado |
|---|---|---|---|---|---|
| CT-37 | `/health` e `/api/check` respondem | automatizado | `python server.py --data-dir <tmp> --port <livre> --quiet` | `GET /health`, `GET /api/check` | 200; `/health` com `ok=true`, `service=cortes-turbo`, `version=0.6.5`, `ready=true`; `/api/check` com deps e `gemini_api_key` |
| CT-38 | `/api/parse` retorna clipes e erros | automatizado | servidor local; payload com `gemini` | `POST /api/parse` | 200 com `clips`, `errors`, `warnings`; valida `url` YouTube |
| CT-39 | `/api/run` rejeita URL que não é YouTube | automatizado | servidor local | `POST /api/run` com `url=http://evil.example/x` | 400 `URL inválida` |
| CT-40 | `/api/run`/`/api/jobs/*`/`/api/jobs/active` | automatizado | servidor local | `POST /api/run` válido (fonte local, se suportado) + `GET /api/jobs/<id>` | 202 com `job_id`; status/progresso/ETA coerentes; 409 se já houver job |
| CT-41 | UI reconecta a job ativo e trata 409 | automatizado | `frontend/app.js` | `node --check frontend/app.js` + inspeção de `restoreActiveJob`/`poll` | Sintaxe válida; `restoreActiveJob` e tratamento de 409 presentes |
| CT-42 | `cancel` e `shutdown` protegidos quando há token | automatizado | `CORTES_CONTROL_TOKEN` definido; servidor local | POST `/api/shutdown` sem token e com `X-Cortes-Token` válido; job ativo → 409 | 403 sem token; 200 com token; 409 com job em andamento |
| CT-43 | `shutdown` sem token configurado | automatizado | servidor iniciado via `python server.py` sem `CORTES_CONTROL_TOKEN` | POST `/api/shutdown` | Comportamento esperado: **deve exigir proteção**; se aceitar anônimo, registrar achado |
| CT-44 | Path traversal em `/output/` e `/frontend/` | automatizado | servidor local | `GET /output/..%2f..%2fserver.py`; `GET /frontend/../server.py` | 403/404; nunca servir arquivo fora das raízes |
| CT-45 | `/api/open-path` e `delete-clip` restritos a `DATA_DIR`/`OUTPUT_DIR` | automatizado | servidor local | POST `/api/open-path` com caminho externo; `delete-clip` com manifest fora de `output/` | 400/403; nada fora das raízes é aberto/apagado |
| CT-46 | CSRF: POST cross-origin simples (`text/plain` ou `application/x-www-form-urlencoded`) | automatizado | servidor local; `Origin: http://evil.example`; `Content-Type: text/plain` | POST `/api/shutdown`, `/api/run`, `/api/delete-clip` com esse cabeçalho | **Rejeitar** (403/415) ou exigir token; nunca executar a ação |
| CT-47 | CORS não libera origem arbitrária | automatizado | servidor local | GET com `Origin: http://evil.example` | Sem `Access-Control-Allow-Origin` para origem não permitida |
| CT-48 | Download de vídeo (`/output/...`) suporta `Range`/seek | automatizado | arquivo MP4 grande em `output/` | `GET /output/<arquivo>` com `Range: bytes=0-15` | 206 com `Content-Range` e `Accept-Ranges: bytes` (ou justificativa documentada) |
| CT-49 | Headers básicos de segurança em respostas HTML/JSON | manual | servidor local | inspecionar cabeçalhos | `X-Content-Type-Options: nosniff`, CSP compatível com assets locais (ou justificativa) |
| CT-50 | Endpoints longos (`thumbs`, `ai-enrich`, `youtube-copy`) não travam a UI | manual | job com vários clipes; rede | acionar pela UI e observar | Progresso/feedback; timeout do frontend compatível com tempo do servidor; não concorre com job ativo |
| CT-51 | UI: `loadFiles`, ETA, botão "Ver thumbnail", prompt Gemini | automatizado | `frontend/app.js`/`index.html` | `node --check frontend/app.js`; grep por `loadFiles`, `thumb_url`/`Ver thumbnail`, `geminiPromptTemplate` | Funções presentes e usadas; sem `eta is not defined` (ETA renderizado por `renderEta`) |
| CT-52 | Servidor serve `index.html` e estáticos do frontend | automatizado | servidor local | `GET /`, `GET /app.js`, `GET /style.css` | 200 com `Content-Type` correto |

## 4) Launcher, updater, migração e empacotamento

| ID | Critério / CA | Tipo | Pré-condições | Passos / comando | Resultado esperado |
|---|---|---|---|---|---|
| CT-53 | Validação estável de versão e manifesto de update | automatizado | fixtures | `python -m pytest -q tests/test_fsutil.py tests/test_updater.py` | Aceita apenas `vX.Y.Z` estável; rejeita prerelease/URL inválida/SHA errado |
| CT-54 | Download com `.part`, retomada por Range e verificação SHA-256/tamanho | automatizado | servidor HTTP fake | `pytest -q tests/test_fsutil.py -k download_file` | Retoma `.part`; rejeita SHA inválido removendo parcial |
| CT-55 | Extração segura de zip/tar (sem traversal/symlink) | automatizado | fixtures maliciosas | `pytest -q tests/test_fsutil.py -k extract` e `tests/test_build_runtime_helpers.py` | Bloqueia `../`, absolutos e links |
| CT-56 | Atualização do app com rollback e adoção de servidor ocupado | automatizado | fixtures | `pytest -q tests/test_updater.py tests/test_launcher_startup.py` | Rollback restaura versão anterior; job ativo não é interrompido |
| CT-57 | Importação de dados antigos sem apagar/sobrescrever | automatizado | árvore antiga com `output/jobs/assets` | `pytest -q tests/test_migrate.py` | Copia apenas as três pastas; origem intacta; destino existente preservado |
| CT-58 | Instância única e porta livre | automatizado | dois lançamentos / porta ocupada | `pytest -q tests/test_process_helpers.py` | Mutex bloqueia segunda instância; `pick_free_port` pula porta ocupada |
| CT-59 | `build_release.py` valida runtime/SHA, gera `app.zip` determinístico, `update.json` estável e layout de assets | automatizado | fixtures/temp | `pytest -q tests/test_build_release.py` | Assets e manifesto válidos; rejeita prerelease e runtime inválido |
| CT-60 | `engine_sources.json` fixa fontes com SHA-256/tamanho e runtime Python 3.12 | automatizado | arquivo versionado | inspecionar `packaging/engine_sources.json` e `requirements-runtime.txt` | Versões fixadas; coerente com `build_runtime.py` |
| CT-61 | Build real do `.exe` (PyInstaller) e do runtime relocável | manual | ambiente limpo com `requirements-build.txt`; rede; ~1 GB | `pyinstaller ...` + `python packaging\build_runtime.py` + `build_release.py` | Gera `CortesTURBO.exe`, `app.zip`, `runtime-<id>.zip`, `update.json` |
| CT-62 | Workflow de release a partir de tag `vX.Y.Z` | manual | repositório remoto com push de tag | seguir README (`git tag v0.6.5`; `git push origin v0.6.5`) | Workflow existe no commit tagueado, roda testes, publica assets e release estável; **tags atuais não satisfazem** |

## 5) Documentação, rastreabilidade e higiene

| ID | Critério / CA | Tipo | Pré-condições | Passos / comando | Resultado esperado |
|---|---|---|---|---|---|
| CT-63 | Critérios de aceite formais e arquitetura versionados | manual | repositório | verificar `PLANO.md`, `docs/BRIEFING.md`, `docs/ARQUITETURA.md`, `AGENTS.md` | Arquivos existem e permitem derivar CA rastreáveis |
| CT-64 | README reflete versão, caminhos e comandos executáveis | manual | leitura + execução em PowerShell | conferir seção de instalação (`pip install -r requirements.txt`), bloco `%LOCALAPPDATA%` (linha 71), `cd ...\cortesgamerturbo` (linha 156), comandos `git tag v0.6.5` (linhas 107/364) | Instruções funcionam como escritas no PowerShell e batem com o repositório atual |
| CT-65 | Dependências para recursos anunciados (legendas/smart crop) documentadas | manual | instalação limpa | seguir README e rodar `python -m cortes check` | Usuário consegue instalar o necessário para legendas e smart crop só com o README (ou limitação explícita) |
| CT-66 | Cobertura de testes automatizados dos fluxos críticos | automatizado | `pytest --collect-only` | listar testes e comparar com módulos do pipeline | Existem testes para runner/parser/ffmpeg/subtitles/thumbnails/smart crop/BGM/CLI/gemini (não só launcher/server) |
| CT-67 | CI executa testes em push/PR (não só em tag) | manual | inspecionar `.github/workflows/` | listar workflows e gatilhos | Testes rodam antes da tag, reduzindo regressão |
| CT-68 | Segredos não versionados e `.env` ignorado | automatizado | repositório + histórico | `git ls-files`, `git grep` por padrões de chave, `Get-ChildItem -Force` por `.env*`, ler `.gitignore` | Nenhum segredo no Git/histórico; `.env`/`.env.*` no `.gitignore`; `.env.example` presente se aplicável |
| CT-69 | `app.zip` não inclui artefatos indevidos (cache, log, `.env`, tmp) | automatizado | `packaging/build_release.py` | `pytest -q tests/test_build_release.py` + inspeção de `_included` | Exclui caches/logs/tmp; se `.env` existisse na árvore, não entraria no pacote |
| CT-70 | Working tree limpo e artefatos de build fora do Git | automatizado | repositório | `git status --short --branch`; `git ls-files` filtrado | Sem modificações pendentes; `dist/`, `build/`, `.venv/`, caches e outputs não versionados |
| CT-71 | Tamanho/duplicação de saídas e limpeza de temporários | manual | job renderizado | medir `shorts/`, `_publicar/`, `source/` e temporários | Sem duplicação desnecessária relevante para HD externo; temporários removidos após sucesso |
| CT-72 | Atualização de progresso intra-clipe e ETA | manual | clipe longo em render | observar UI/`/api/jobs/<id>` | Progresso/ETA atualizam durante o clipe ou limitação documentada |

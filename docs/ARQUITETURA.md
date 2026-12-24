# Arquitetura — CortesTURBO

- **Atualizado em:** 2026-12-24
- **Base:** `docs/BRIEFING.md`, `PLANO.md`, `docs/qa/LAUDO-QA-2026-12-24.md`, `docs/REVISAO-TECNICA-2026-12-24.md`
- **Versão de partida:** v0.6.5 (branch local `sync/v0.6.5`, commit base `117c927`)
- **Versão alvo:** v1.0.0

> Preenchido pelo **Criador** (skill `arquitetar-projeto`). A arquitetura-alvo **mantém a stack atual** e concentra mudanças em segurança, confiabilidade, persistência de estado, testes, CI e release. Se algo mudar durante a implementação, registre em `## Decisões` no `PLANO.md` e atualize este arquivo.

## 1. Stack escolhida e por quê

- **Linguagem/runtime:** Python 3.12 (núcleo em biblioteca padrão; empacotado em runtime relocável para o `.exe`).
- **Servidor/UI:** `server.py` com `http.server.ThreadingHTTPServer` (stdlib) em `127.0.0.1` + frontend estático (`frontend/index.html`, `app.js`, `style.css`), sem framework e sem build de Node.
- **Mídia:** FFmpeg/ffprobe (binários gerenciados, versão fixada em `packaging/engine_sources.json`), yt-dlp (binário gerenciado), `faster-whisper`/`ctranslate2`/`av` para legendas, `opencv-contrib-python`/`mediapipe` para smart crop.
- **Desktop/updater:** launcher PyInstaller (`CortesTURBO.exe`), runtime relocável, `packaging/build_runtime.py`, `packaging/build_release.py`, `launcher/` (estado, engines, updater, fsutil, migração, bandeja).
- **CI/release:** GitHub Actions (`.github/workflows/`), `pytest` para testes, `node --check frontend/app.js` para validar o JS.
- **Justificativa curta (trade-offs):** é a stack que já roda no uso diário e cobre o fluxo ponta a ponta sem serviços externos; trocar por framework web/banco/Electron aumentaria dependências, tamanho no HD e superfície de manutenção sem ganho para a V1.0, cujo objetivo é confiabilidade e rastreabilidade.

## 2. Princípios de projeto

1. **Simplicidade primeiro:** biblioteca padrão quando bastar; um único processo de servidor, um único job ativo por vez, estado em arquivos JSON com escrita atômica — sem banco, fila externa ou daemon.
2. **Portabilidade:** nunca assumir letra de unidade; caminhos resolvidos por `cortes/paths.py` e `launcher/paths.py`, com overrides por ambiente (`CORTES_DATA_DIR`, `CORTES_APP_DIR`, `CORTES_INSTALL_DIR`, `CORTES_ENGINES_DIR`, `CORTES_MODELS_DIR`, `CORTES_STATE_DIR`, `CORTES_CACHE_DIR`, `CORTES_LOGS_DIR`, `CORTES_ASSETS_DIR`, `CORTES_BGM_DIR`, `CORTES_FRONTEND_DIR`, `CORTES_DOCUMENTS_DIR`, `CORTES_LOCALAPPDATA_DIR`).
3. **Segurança por padrão:** servidor só em loopback, token de controle em toda rota mutante, validação de `Origin`/`Host`/`Content-Type`, confinamento de caminhos, updater só HTTPS com hash/tamanho e alvo canônico no helper de atualização.
4. **Rastreabilidade:** versão única validada no build, `main` como fonte, tag `vX.Y.Z` imutável ligada a um commit, CI em push/PR, artefatos com SHA-256 publicados e `app.zip` determinístico.
5. **Testabilidade em camadas:** suíte leve, offline e rápida por padrão; integração com FFmpeg sintético quando disponível; itens pesados/online (YouTube, Whisper real, build, `.exe`, navegador) marcados e condicionais, com evidência em `docs/qa/`.
6. **Cuidado com o HD externo USB:** sem `.venv`, `node_modules`, `dist/`, `build/` ou mídias grandes permanentes no projeto; testes gravam só em diretórios temporários (`tmp_path`, `CORTES_DATA_DIR`, `--data-dir`, `--output`); builds rodam em CI ou máquina com espaço.
7. **Compatibilidade de dados:** `Documentos\CortesTURBO` nunca é apagado por update/importação; manifest e config existentes continuam legíveis; `resume` preserva a configuração gravada.

## 3. Estrutura de pastas (alvo)

```text
cortes-turbo/
├── AGENTS.md                 # regras locais dos agentes (criado na V1.0)
├── PLANO.md                  # objetivo, CAs, marcos, backlog, decisões
├── README.md                 # manual do usuário/desenvolvedor (corrigido na V1.0)
├── OTIMIZACOES_PENDENTES.md  # migrado para o backlog do PLANO.md (Fase 3)
├── .env.example              # nomes de variáveis, sem valores (novo)
├── requirements.txt          # deps opcionais do modo código-fonte
├── requirements-runtime.txt  # pins do runtime empacotado
├── requirements-build.txt    # ferramentas de build/teste
├── server.py                 # servidor HTTP local + API
├── launcher_app.py           # entry point do .exe
├── docs/
│   ├── BRIEFING.md
│   ├── ARQUITETURA.md
│   ├── qa/                   # plano de testes, laudos e validação real
│   ├── tela-*.jpg            # capturas atualizadas (v1.0)
│   └── REVISAO-TECNICA-2026-12-24.md  # baseline histórico
├── frontend/                 # index.html, app.js, style.css
├── cortes/
│   ├── cli.py, config.py, models.py, paths.py, __main__.py
│   ├── pipeline/             # runner.py, checkpoint.py, queue.py
│   ├── media/                # ffmpeg.py, probe.py, subtitles.py, bgm.py, framing.py, speaker_crop.py, thumbnails.py
│   ├── parsing/              # gemini_parser.py, normalize.py, timeparse.py
│   ├── outputs/              # layout.py, metadata.py, copy_pack.py, ai_enrich.py
│   ├── download/ytdlp.py
│   ├── gemini/client.py
│   ├── utils/                # deps.py, engines.py, fs.py, log.py, subprocessx.py
│   └── bootstrap.py
├── launcher/                 # app.py, engines.py, updater.py, fsutil.py, process.py, paths.py, state.py, migrate.py, ui.py
├── packaging/                # build_runtime.py, build_release.py, cortes_launcher.spec, engine_sources.json
├── jobs/                     # exemplos de resposta Gemini e fila
├── assets/musicas/           # exemplo/placeholder (dados reais vão em DATA_DIR/assets/musicas)
├── tests/                    # unitários, integração leve, segurança, condicionais (heavy/online)
└── .github/workflows/        # ci.yml (novo) + release.yml (endurecido)
```

## 4. Componentes e camadas

| Camada | Arquivos | Papel | Mudanças-alvo da V1.0 |
|---|---|---|---|
| Lançador desktop | `launcher_app.py`, `launcher/app.py`, `packaging/cortes_launcher.spec` | Instância única, auto-instalação, atualização, garantia de motores, subida do servidor, bandeja, encerramento | `--finish-launcher-update` restrito + hash; `SingleInstance` com `use_last_error`; parada de órfão validando imagem do PID; sem bandeja com aviso/log; falha de update visível; rollback confiável |
| Updater/engines | `launcher/updater.py`, `launcher/engines.py`, `launcher/fsutil.py`, `launcher/state.py`, `launcher/process.py`, `launcher/paths.py`, `launcher/migrate.py`, `launcher/ui.py` | Manifesto de update, download `.part` com Range + SHA-256/tamanho, extração segura, runtime/ffmpeg/yt-dlp/Whisper, estado, migração | Somente HTTPS + hosts permitidos; limite de resposta em `fetch_text`/`fetch_json`; 416 verificado; `min_launcher` fail-closed e definido explicitamente; `rmtree_safe` reporta falhas; `_find_file` determinístico; `.ready` com sha/tamanho; yt-dlp pinado com retenção anterior; `state.json` com schema; assinatura Ed25519 condicional (D2) |
| Servidor local + UI | `server.py`, `frontend/*` | HTTP em `127.0.0.1`, estáticas, API JSON, fila de jobs em thread, arquivos de saída | Middleware de segurança em todas as rotas; token de sessão; headers `nosniff`/CSP/`X-Frame-Options`; streaming + `Range`; job persistido/reconciliado; pós-job no mesmo mecanismo de fila/lock; parse sem rede bloqueante; timeouts alinhados; token injetado no HTML quando não há env; versão sem hard-code |
| Núcleo de pipeline | `cortes/pipeline/runner.py`, `checkpoint.py`, `queue.py`, `cortes/outputs/layout.py` | Orquestra `run_job`, manifest atômico, seleção de clipes, dry-run, render, publicação, cancelamento | Extrair funções (burn-in único, sem blocos mortos/`__import__`); progresso intra-FFmpeg; limpeza de temporários; nomes amigáveis; opção de não duplicar `_publicar`/descartar `source/`; config preservada no resume; `batch` com paridade de overrides |
| Mídia | `cortes/media/ffmpeg.py`, `probe.py`, `subtitles.py`, `bgm.py`, `framing.py`, `speaker_crop.py`, `thumbnails.py` | Comandos FFmpeg (corte, crop 9:16, legendas karaokê, BGM), transcrição Whisper, thumbnails, detecção de rosto | Funções puras testáveis (args de FFmpeg, geometria, ASS/escape, seleção BGM); `thumb_base.png` atômico; avisos explícitos quando libs opcionais faltam; detector (haarcascade/mediapipe) verificado no `check` |
| Entrada/parsing | `cortes/parsing/gemini_parser.py`, `normalize.py`, `timeparse.py`, `cortes/download/ytdlp.py` | Converte o relatório de texto do "Ask Gemini" em `Clip`s; baixa a fonte | Matriz de formatos/erros testada; `timeparse` sem falso positivo de "a"; `get_video_info` com timeout curto/opcional no dry-run; extração segura |
| Saídas/IA | `cortes/outputs/metadata.py`, `copy_pack.py`, `ai_enrich.py`, `cortes/gemini/client.py` | `metadata.json`, copy YouTube/Shorts, enriquecimento opcional | Retry/backoff para 429/5xx/timeout com `Retry-After`; redação de chave preservada; testes com mock HTTP |
| CLI | `cortes/cli.py`, `cortes/__main__.py`, `cortes/bootstrap.py` | `check`, `parse`, `run`, `batch`, `resume`, `thumbs`, `enrich`, `download-whisper` | `resume` preserva `manifest["config"]`; `thumbs` sem fallback 0.0 silencioso; `batch` com overrides do `run`; mensagens/ajuda com acentos corretos |
| Infra/comum | `cortes/config.py`, `models.py`, `paths.py`, `utils/*` | `RenderConfig`, `VideoJob`, caminhos, cancelamento de subprocesso, escrita atômica, detecção de engines/deps | Perfis de qualidade/leveza; limpeza de temporários; mensagens PT-BR corretas |
| Empacotamento/release | `packaging/build_release.py`, `build_runtime.py`, `engine_sources.json`, `.github/workflows/*` | `app.zip` determinístico, `update.json`, runtime relocável, release estável | Validação de versão no build; `app.zip` com allowlist/denylist (sem `.env*`, docs, testes); CI em push/PR; release só por tag validada; `SHA256SUMS`; pip do runtime pinado; cache inclui scripts de build |

## 5. Fluxo de um job (alvo)

```text
Navegador (frontend/app.js)
  │  GET / (recebe index.html + token de sessão injetado quando aplicável)
  │  POST /api/parse  {url|source_file, gemini, opções}      [JSON + Origin + token]
  ▼
server.py (ThreadingHTTPServer em 127.0.0.1)
  ├─ guarda de segurança (Host loopback, Content-Type JSON, Origin loopback, token, limite 2,5 MB)
  ├─ /api/parse: run_job(dry_run=True) na thread HTTP, mas SEM rede bloqueante
  │     (metadados via yt-dlp só se essencial, timeout curto ≤10 s, fallback + aviso)
  ├─ /api/run: valida payload → _start_job(...) → 202 {job_id} (ou 409 se já houver job running)
  │     registra job em memória + persiste registro em DATA_DIR/jobs/ (atômico, throttled)
  │     worker (thread) → run_job(...) com progress_cb
  ├─ GET /api/jobs/active, GET /api/jobs/<id> → estado + progresso/ETA + manifest enriquecido
  ├─ POST /api/cancel → sinaliza cancelamento e encerra o subprocesso FFmpeg atual
  └─ POST /api/resume → recarrega manifest + config gravada e enfileira retomada
  ▼
cortes/pipeline/runner.py — run_job
  1. preflight de dependências (relaxado em dry-run; avisos de opcionais)
  2. lê texto Gemini → parse_gemini_text (clipes L/S com títulos/tempos)
  3. resolve metadados/fonte: arquivo local, vídeo reutilizado em source/ ou yt-dlp
  4. layout do job (output/<video>/...) + input/gemini_raw.txt + parsed_clips.json
  5. manifest.json (escrita atômica) com config, clipes e status
  6. para cada clipe elegível (only/only_ids/skip/force/retry_failed):
       - valida limites (início<fim, dentro do vídeo; avisos de duração)
       - short + --subs: extrai áudio do trecho → faster-whisper → ASS (cache por clipe)
       - FFmpeg (build_cut_command) para .tmp.mp4 → ffprobe valida → os.replace para final
       - thumbnails (thumb_base.png atômico + thumb_prompt.txt) e metadata.json
       - copia/vincula para _publicar/long|short (NNN_slug.mp4)
       - atualiza manifest (atômico) e emite progresso/ETA (inclui intra-FFmpeg)
  7. resumo final: processados/pulados/falhos, erros/avisos, cancelled
  ▼
Saídas: output/<job>/{manifest.json, long/, shorts/, _publicar/, exports/summary.csv, ...}
Pós-job: thumbs / ai-enrich / youtube-copy entram na MESMA fila/lock (409 se ocupado),
         com progresso e cancelamento, sem rodar síncronos na thread do handler.
```

- **Unidade de verdade por vídeo:** `manifest.json` (atômico) guarda `config`, clipes, caminhos, status (`pending`, `running`, `done`, `failed`, `cancelled`, `deleted`), `publish`, `smart_crop`, `subtitles_status`, `bgm`.
- **Cancelamento:** sinalizado em memória + término do subprocesso atual; o worker grava estado consistente no manifest antes de sair; clipes concluídos permanecem `done` e são pulados na retomada.
- **Retomada:** `resume` carrega `config` do manifest (CLI e web), permitindo overrides explícitos; clipes `done` são pulados, `failed` só com `--retry-failed`/`force`.

## 6. Modelo de segurança

### 6.1 Servidor local

- **Exposição:** escuta em `127.0.0.1` (porta 8000 ou próxima livre na UI); `--host` fora de loopback é recusado na V1.0 para manter o modelo de segurança.
- **Guarda em toda requisição (GET e POST):** `Host` precisa ser `127.0.0.1:<porta>` ou `localhost:<porta>` (fecha DNS rebinding); requisições com outro `Host` recebem 403.
- **Guarda em todo POST (rotas mutantes e caras):**
  1. `Content-Type` precisa ser `application/json` (aceito `application/json; charset=utf-8`); qualquer outro (ex.: `text/plain`, form) → **415** — elimina o "POST simples" cross-origin sem preflight.
  2. `Origin` precisa existir e ser loopback com a **mesma porta** do servidor (`http://127.0.0.1:<porta>` ou `http://localhost:<porta>`); ausente ou estranho → **403**. Se `Sec-Fetch-Site` vier presente, precisa ser `same-origin` (nunca `cross-site`/`same-site`). Clientes não-navegador (launcher, testes, CLI) enviam `Origin` e `Content-Type` explicitamente.
  3. Token de controle: header `X-Cortes-Token` comparado com `hmac.compare_digest` ao token do servidor; ausente/errado → **403**.
  4. Corpo limitado a 2,5 MB → **413**; JSON inválido/não-objeto → **400**.
- **Token de controle:**
  - Launcher: já gera token aleatório por execução e passa em `CORTES_CONTROL_TOKEN` ao servidor; continua sendo a fonte quando o app é aberto pelo `.exe`.
  - `python server.py` direto (modo documentado no README): se `CORTES_CONTROL_TOKEN` não existir, o servidor gera um token efêmero com `secrets.token_urlsafe(32)` no start e o injeta no `index.html` servido (placeholder preenchido na resposta, somente same-origin); o frontend envia o header em todas as chamadas mutantes. O launcher envia o token ao chamar `/api/shutdown`.
  - O token nunca aparece em `/health`, `/api/check`, logs ou mensagens de erro.
- **Rotas:**
  - **GET (somente leitura, sem token; sujeitas a `Host` e sem CORS para origem externa):** `/`, `/frontend/*`, `/output/*` (dentro de `OUTPUT_DIR`), `/health`, `/api/check`, `/api/jobs/active`, `/api/jobs/<id>`, `/api/jobs/<id>/files`, `/api/bgm`.
  - **POST (JSON + `Origin` + token):** `/api/parse`, `/api/run`, `/api/resume`, `/api/cancel`, `/api/thumbs`, `/api/ai-enrich`, `/api/youtube-copy`, `/api/open-path`, `/api/delete-clip`, `/api/shutdown`. `shutdown` nunca é aceito sem token, mesmo sem `CORTES_CONTROL_TOKEN` no ambiente.
  - `/api/shutdown` continua respondendo 409 quando há job ativo; `/api/run`/`/api/resume`/pós-job respondem 409 quando já existe job ativo (fila única).
- **Headers de resposta:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` e CSP compatível com os assets locais (sem origens externas e sem `unsafe-eval`; ajustar diretivas de inline/estilo conforme o HTML real). `Access-Control-Allow-Origin` só para origem loopback com a porta correta; preflight nunca libera origem externa.
- **Confinamento de caminhos:** `_resolve_inside` em `/output` e `/frontend`; `_safe_manifest_path`/`_is_under_root`/`_safe_delete_path` para manifest e ações; rejeitar `..`, traversal codificado, caminhos absolutos fora das raízes e symlinks que escapem; `/api/open-path` só abre caminho dentro de `DATA_DIR`; `/api/delete-clip` só apaga dentro de `OUTPUT_DIR` (e nunca apaga fora do job/manifest indicado).
- **Arquivos e streaming:** `_serve_file` lê em blocos (ex.: 1 MB), envia `Accept-Ranges: bytes` e `Content-Length`; `Range` de intervalo único → **206** + `Content-Range: bytes início-fim/total`; intervalo inválido/insatisfatível → **416** + `Content-Range: bytes */total`; `download=1` mantém `Content-Disposition`; desconexão do cliente não gera traceback. Nunca carregar o arquivo inteiro em memória.
- **Limites e timeouts:** corpo 2,5 MB; texto Gemini ≤ 200.000 caracteres; timeouts de subprocesso do servidor (thumbs/enrich etc.) alinhados aos do frontend; operações longas não rodam soltas na thread do handler (ver §7).

### 6.2 Updater e launcher

- **Canal:** `update.json` padrão em `https://github.com/FelipePat/CortesTURBO/releases/latest/download/update.json`; `--manifest-url`/`CORTES_UPDATE_URL` só aceitos com `https://` e host permitido (GitHub e hosts de download de assets do canal de release); `http://` e hosts estranhos são rejeitados em `fetch_update_manifest`/`validate_manifest`.
- **Integridade:** todo asset (app, runtime, launcher, engines) exige `sha256` (64 hex) e, quando informado, `tamanho`; `schema == 1`; somente versão estável `X.Y.Z` sem prerelease; `min_launcher` ausente/inválido → incompatível (fail-closed) e definido explicitamente no build (não copiado automaticamente da versão do launcher em todo release).
- **Download:** `.part` com retomada por `Range`, retries com limites, verificação de SHA-256/tamanho antes de usar; em **HTTP 416**, validar o tamanho remoto (`Content-Range`) ou reiniciar o download — nunca aceitar `.part` antigo como completo sem conferir tamanho+SHA esperados. `fetch_text`/`fetch_json` rejeitam respostas acima de um limite (ex.: 2 MB).
- **Extração/instalação:** `safe_extract_zip`/`_safe_extract_tar_gz` bloqueiam `..`, caminhos absolutos e links; runtime validado antes da troca; versão anterior mantida até a nova subir com sucesso (rollback); `rmtree_safe`/limpeza reportam falhas em log em vez de silenciar; `_find_file` escolhe engine por versão/mtime de forma determinística; marcador `.ready` grava e confere sha/tamanho; atualização do app é adiada se houver job ativo; auto-update do yt-dlp segue versão fixada no manifesto/`engine_sources.json` e mantém a anterior para rollback.
- **`--finish-launcher-update` (helper do update do exe):** só é aceito quando `target` é o alvo canônico de instalação (`LauncherPaths.launcher_exe`, isto é `%LOCALAPPDATA%\CortesTURBO\CortesTURBO.exe`) e o SHA-256 do executável em execução (cópia `CortesTURBO.update.exe`) confere com o hash esperado informado pelo updater (vindo do manifesto verificado); grava via `.new` + `os.replace`; qualquer divergência retorna código diferente de 0, registra em `launcher.log` e não escreve nada.
- **Processos/estado:** `SingleInstance` usa `ctypes.WinDLL("kernel32", use_last_error=True)` + `ctypes.get_last_error()`; encerramento de órfão valida imagem/caminho do PID antes de matar (nunca `taskkill /PID` cego); `state.json` tem `schema` versionado e token com ACL restrita ao usuário; sem bandeja (`--no-tray`/falha) gera aviso/log claro em vez de processo invisível.
- **Assinatura (D2):** se o dono aprovar, `update.json` leva assinatura Ed25519 verificada com chave pública embutida no launcher (build/CI assina com chave privada em segredo); assinatura ausente/inválida rejeita a atualização. Sem aprovação, o canal fica em HTTPS + SHA-256 + `SHA256SUMS` publicado. Code-signing Authenticode do `.exe` fica condicionado a D3 (1.x).

### 6.3 Segredos e dados

- `GEMINI_API_KEY` é lida do ambiente/registro do Windows, redigida em erros e nunca devolvida pela API (só booleano em `/api/check`); `.env`/`.env.*` ignorados pelo Git e excluídos do `app.zip`; `.env.example` lista apenas nomes de variáveis (ex.: `GEMINI_API_KEY=`), sem valores.
- Sem telemetria e sem upload de dados; logs locais (`logs/launcher.log`, `logs/server.log`) não registram token nem chave.

## 7. Persistência de estado e jobs

- **Dados do usuário:** `Documentos\CortesTURBO\` (override `CORTES_DATA_DIR`/`--data-dir`): `output\`, `jobs\`, `assets\musicas\`. Programa/runtime/estado em `%LOCALAPPDATA%\CortesTURBO\`.
- **Por vídeo (`output\<video>_<slug>\`):** `source/`, `input/` (`gemini_raw.txt`, `parsed_clips.json`), `long/`, `shorts/`, `_publicar/{long,short}/`, `logs/`, `exports/summary.csv`, `manifest.json`; cada clipe tem sua pasta com MP4, `metadata.json`, `thumb_base.png`, `thumb_prompt.txt`.
- **Manifest:** fonte de verdade do job por vídeo; JSON UTF-8 escrito atomicamente (`*.tmp` + `os.replace`); guarda `config`, clipes e status (`pending`, `running`, `done`, `failed`, `cancelled`, `deleted`), caminhos reais, `publish`, `smart_crop`, `subtitles_status`, `bgm`, tamanhos; lido no `resume` (CLI e web preservam `config`, só flags explícitas sobrescrevem).
- **Registro de jobs do servidor:** `_jobs` em memória para progresso ao vivo + registro persistido em `DATA_DIR\jobs\job_state.json` (escrita atômica nas transições e a cada poucos segundos), com `job_id`, `kind` (`render`, `resume`, `thumbs`, `enrich`, `youtube-copy`), `status`, `phase`, `manifest`, `layout`, contadores, timestamps, `heartbeat_at`, erro e snapshot da requisição sem segredos.
  - **Boot/reconciliação:** ao subir, se o registro estava `running` e não há worker vivo, vira `interrupted`; `GET /api/jobs/active` o expõe com o caminho do manifest para a UI oferecer "Retomar job" (`/api/resume`); clipes já `done` não são refeitos. Entradas antigas são podadas (últimos N).
  - **Limpeza no boot e ao fim do job:** remove temporários órfãos (`*.tmp.mp4`, áudio temporário, ASS temporário) dentro das pastas de saída; nunca apaga MP4 finais nem `_publicar`.
  - **Concorrência:** apenas um job ativo por vez (render ou pós-job); pós-job (`thumbs`, `ai-enrich`, `youtube-copy`) usam o mesmo registro/fila e a mesma trava de manifest para evitar *lost update*; 409 quando ocupado.
- **Estado do launcher:** `%LOCALAPPDATA%\CortesTURBO\state\state.json` com `schema`, token (ACL do usuário), PIDs, versões instaladas/ativa, última checagem de update; migração explícita de estado antigo.

## 8. Estratégia de testes em camadas

| Camada | O que cobre | Onde roda | Condição |
|---|---|---|---|
| **L0 estático** | `node --check frontend/app.js`; regressão de encoding (`letra?letra`); coerência de versão (`cortes.__version__`, `launcher.__version__`, HTML/`/health`); sanidade de YAML/workflows; ids referenciados no frontend existem no HTML | Local e CI | Sempre, offline |
| **L1 unitário** | Parser/normalize/`timeparse` (matriz de formatos e erros); `build_cut_command`, ASS/escape/cache, geometria de framing/speaker_crop, thumbnails (atomicidade/fallback), BGM, probe; config/paths; launcher/updater/fsutil (semver, manifest, SHA, `.part`/Range/416, limites de resposta, zip/tar seguros, `--finish-launcher-update`, `ensure_app` rollback); build_release (determinismo, versão divergente, `.env` excluído); cliente Gemini com mock HTTP; redação de chave | Local e CI | Sempre, offline, mocks |
| **L2 integração** | Servidor HTTP com `CORTES_DATA_DIR` temporário: `/health`, `/api/check`, todas as rotas mutantes com `Origin`/`Content-Type`/token (CSRF, Host inválido, sem token), headers, CORS, body limit, traversal, `Range`/206/416; persistência/reconciliação de job após "reinício"; pós-job 409/lock; `/api/parse` com `get_video_info` mockado; `run_job` dry-run/skip/`retry_failed`/cancel com mídia mockada; rotas de thumbnails/enrich com `subprocess` mockado | Local e CI | Sempre, offline |
| **L3 E2E leve** | FFmpeg local com vídeo sintético de 6 s (gerado por `ffmpeg`): short 1080×1920 H.264+AAC, long 16:9, smart crop fallback, BGM `random`, thumbnails, skip/`--force`; cancel/resume quando aplicável | Local (máquina com FFmpeg) | Condicional: pula com motivo explícito se `ffmpeg`/`ffprobe` ausentes |
| **L4 pesado/online** | Download real do YouTube; Whisper real (modelo + burn-in); smart crop com tracking (mediapipe/OpenCV); Gemini real (`GEMINI_API_KEY`); build real (`build_runtime.py`, PyInstaller, `build_release.py`); `.exe` instalar/atualizar/rollback/`--import-data-from`; UI em navegador (player/seek, thumbnail, reload/reconexão, cancelar); workflow no GitHub | CI dedicada/máquina com rede e espaço | Marcado (`heavy`/`online`, `CORTES_HEAVY_TESTS=1`) e pulado por padrão; resultado registrado em `docs/qa/VALIDACAO-V1.0.md` |

- **Regras da suíte:** padrão `python -m pytest -q` roda L0–L2 e L3 quando o FFmpeg local existe, sem rede e em menos de ~1–2 min; nenhum teste grava em `Documentos\CortesTURBO` real — sempre `tmp_path`/`CORTES_DATA_DIR`/`--data-dir`/`--output`; sem `.venv` obrigatório no HD (Python 3.12 + pytest do sistema); servidor fake local para downloads/redirects; nenhum teste depende de chave ou segredo.
- **Evidência para o QA:** cada CA do `PLANO.md` aponta comando/arquivo de teste; itens condicionais devem declarar "não verificado nesta rodada" com motivo, nunca "aprovado por inferência".

## 9. Versionamento, CI, tags e release

- **Versionamento:** SemVer `MAJOR.MINOR.PATCH` (estável `X.Y.Z`, tag `vX.Y.Z`). Fontes: `cortes/__init__.py` (`__version__`) e `launcher/__init__.py` (`__version__`), expostas por `python -m cortes --version` e `CortesTURBO.exe --version` (flags novas da V1.0) e por `GET /health`; `packaging/build_release.py --version X` **falha** se qualquer uma divergir; o HTML não fixa versão à mão (placeholder preenchido no build ou exibição via `/health`/`__version__`); fallback de `/` no servidor usa `__version__` (nunca `"v0.1"`). `min_launcher` é campo explícito do build (só sobe quando o launcher precisa mudar).
- **Git:** `main` = linha estável; trabalho em branch/PR; nenhuma tag aponta para commit que não esteja em `main`. Antes do commit de release: `python -m pytest -q` verde no CI. Push, merge, correção/recriação de tags e publicação de release dependem de confirmação explícita do dono (D1). Estado atual: `sync/v0.6.5` local (código v0.6.5) e tags públicas `v0.6.0`–`v0.6.5` em `5243d43` (v0.5b) — corrigir conforme D1 antes de qualquer release.
- **CI (`ci.yml`, novo):** dispara em `push` e `pull_request`; roda `python -m pytest -q` (L0–L2 + L3 quando FFmpeg disponível no runner), `node --check frontend/app.js`, regressão de encoding e teste de coerência de versão; Windows (o produto é Windows). Opcional leve: `ruff` + `pip-audit` para `requirements-build.txt`.
- **Release (`release.yml`, endurecido):** dispara somente em tag `v[0-9]+.[0-9]+.[0-9]+`; passos: validar semver + `cortes.__version__`/`launcher.__version__` iguais à tag + tag ancestral de `main`; rodar testes; PyInstaller; `build_runtime.py` (cache key inclui `hashFiles('requirements-runtime.txt', 'packaging/engine_sources.json', 'packaging/build_runtime.py', 'packaging/*.py')`; pip do runtime fixado); `build_release.py`; validar `update.json` com `validate_manifest`; publicar release estável com `CortesTURBO.exe`, `app.zip`, `runtime-<id>.zip`, `update.json` e `SHA256SUMS` (e assinatura Ed25519 se D2); conferir hashes dos assets enviados antes de tirar de draft. `release.yml` só publica depois de tudo verde.
- **Empacotamento:** `app.zip` determinístico (data fixa, ordem estável) contendo apenas `server.py`, `cortes/`, `frontend/` com allowlist/denylist explícita — exclui `.env*`, `*.md`, `*.bak`, caches, logs, `*.tmp`, testes e docs — com teste que falha se arquivo inesperado entrar; `update.json` schema 1 com SHA-256/tamanho de app, runtime, launcher e engines; runtime com `id` derivado de `sha[:16]`; `engine_sources.json` fixa URLs/versões/SHA-256 das fontes.
- **Fluxo oficial único (documentado no README):** bump de versão nos arquivos-fonte → commit/PR → merge em `main` → CI verde → tag `vX.Y.Z` no commit de `main` → `git push origin vX.Y.Z` → workflow publica o release → verificação pós-release (baixar `update.json`/`app.zip`, conferir `SHA256SUMS`, testar update em máquina limpa).
- **Rollback:** releases estáveis anteriores continuam disponíveis; o launcher só aceita atualização para frente e faz rollback local se o app novo falhar ao subir; o canal ignora prerelease/tags fora de `vX.Y.Z`.

## 10. Como rodar e testar

A partir da raiz do projeto (PowerShell), sem letra de unidade fixa:

```powershell
# Dependências obrigatórias/opcionais
python -m cortes check

# Suíte leve (offline; L3 roda se houver ffmpeg local)
python -m pytest -q

# Validação estática do frontend
node --check frontend/app.js

# Servidor local (dados reais em Documentos\CortesTURBO)
python server.py
# Servidor isolado para testes manuais
python server.py --data-dir "$env:TEMP\cortes-teste" --port 8011 --quiet

# Parse dry-run com fonte local (sem rede)
python -m cortes parse --source-file "C:\videos\fonte.mp4" --gemini jobs\resposta_gemini.exemplo.txt --out "$env:TEMP\parsed.json"

# Render E2E curto isolado (ver AGENTS.md para gerar a fonte sintética com ffmpeg)
$env:CORTES_DATA_DIR = "$env:TEMP\cortes-e2e\data"
python -m cortes run --source-file "$env:TEMP\cortes-e2e\fonte.mp4" --gemini "$env:TEMP\cortes-e2e\gemini.txt" --only-shorts --short-crop center --no-thumbs --no-subs --no-bgm --output "$env:TEMP\cortes-e2e\output"

# Testes pesados/online (quando implementados; pulados por padrão)
$env:CORTES_HEAVY_TESTS = "1"; python -m pytest -q -m heavy

# Build/release (Windows com requirements-build.txt; preferir CI ou máquina com espaço, não o HD externo)
pyinstaller --noconfirm --clean --distpath dist\launcher --workpath build\launcher packaging\cortes_launcher.spec
python packaging\build_runtime.py --out-dir dist\runtime --cache-dir dist\cache
python packaging\build_release.py --version 1.0.0 --runtime-info dist\runtime\runtime-info.json --launcher-exe dist\launcher\CortesTURBO.exe --out-dir dist\release
```

## 11. Decisões de arquitetura (ADR resumida)

| Data | Contexto | Decisão | Consequência |
|---|---|---|---|
| 2026-12-24 | Diagnóstico QA/Dev da v0.6.5 | **Manter a stack atual** (Python 3.12 stdlib + frontend estático + FFmpeg/yt-dlp + launcher PyInstaller); V1.0 sem features novas | Menor risco para o uso diário; esforço vai para segurança, testes, release e docs |
| 2026-12-24 | CSRF local (ACH-01/P0-1) e DNS rebinding | Servidor loopback com `Host` validado; todo POST exige `Content-Type: application/json`, `Origin` loopback da mesma porta e `X-Cortes-Token`; `shutdown` sempre autenticado; token efêmero injetado no HTML quando `python server.py` sem env | Fecha o vetor prático de CSRF sem login/contas; clientes não-navegador precisam enviar `Origin`/`Content-Type`/token (launcher e testes atualizados) |
| 2026-12-24 | Header `CSP`/`X-Frame-Options`/`nosniff` ausentes (ACH-11/CT-49) | Headers de segurança em HTML/JSON/arquivos e CORS só para loopback | Mitiga clickjacking/sniffing; CSP ajustada aos assets locais |
| 2026-12-24 | Vídeos grandes e `_serve_file` em memória (ACH-05/P1-3) | Streaming em blocos com `Range`/206/416 e `Accept-Ranges` | Seek no player e RAM controlada; testes com arquivo maior que o chunk |
| 2026-12-24 | Job só em memória (P1-4/ROB-1) | Registro persistido em `DATA_DIR/jobs/job_state.json` reconciliado com `manifest.json` no boot; temporários órfãos limpos | Reinício não perde rastreabilidade; UI oferece retomada; sem banco/fila externa |
| 2026-12-24 | Pós-job e parse travando a UI (ACH-06/ACH-04) | Pós-job na mesma fila/lock (409 se ocupado); dry-run sem rede bloqueante (ou timeout curto com aviso) e timeouts do frontend alinhados | UI responsiva e sem corrupção por escrita concorrente |
| 2026-12-24 | `resume` CLI sobrescrevendo config (P1-6) | `resume` preserva `manifest["config"]`; só flags explícitas sobrescrevem | Retomada fiel ao job original |
| 2026-12-24 | Updater aceitando HTTP e `--finish-launcher-update` sem alvo/hash (P0-2/P0-3) | HTTPS obrigatório + allowlist de hosts; SHA-256/tamanho + limite de resposta + correção do 416; `--finish-launcher-update` restrito ao alvo canônico com hash conferido e log; Ed25519 condicionado a D2 | Cadeia de atualização não troca mais manifesto/executável via HTTP nem grava em alvo arbitrário |
| 2026-12-24 | Rastreabilidade quebrada (ACH-02/P0-4) | `main` como fonte, CI em push/PR, release só por tag validada contra versão e ancestralidade, `SHA256SUMS`, `app.zip` com allowlist; tags antigas tratadas conforme D1 | Release reproduzível e auditável; ação no remoto depende do dono |
| 2026-12-24 | Testes concentrados no launcher (ACH-08/P1-8) | Camadas L0–L4: leves/offline no CI; E2E com FFmpeg sintético condicional; pesados/online marcados e registrados em `docs/qa/VALIDACAO-V1.0.md` | Cobertura do núcleo sem exigir rede/`.venv`/mídia no HD |
| 2026-12-24 | HD externo USB (~111 GB) e workspace portátil | Sem `.venv`/`node_modules`/`dist`/`build` permanentes; testes em `tmp_path`/`CORTES_DATA_DIR`; builds em CI/máquina com espaço | Projeto leve e portátil; validação pesada fora do HD |
| 2026-12-24 | `OTIMIZACOES_PENDENTES.md` e UX (ACH-12/P3) | V1.0 inclui presets de leveza, nomes amigáveis, limpeza/tamanho e progresso intra-FFmpeg; encolher runtime (~323 MB) fica para 1.x (T52) | Ganho percebido no uso diário sem colocar em risco a estabilidade da V1.0 |
| 2026-12-24 | Dependências pesadas (D4) | V1.0 mantém `mediapipe`/OpenCV/Whisper no runtime empacotado; modo código-fonte documenta extras e avisos explícitos quando faltarem | Smart crop/legendas funcionam no `.exe`; auditoria do runtime fica para 1.x |

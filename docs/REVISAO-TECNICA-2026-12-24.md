# Revisão Técnica — CortesTURBO v0.6.5

- **Data:** 2026-12-24
- **Alvo:** `D:\Projetos\2026\cortes-turbo` — branch `sync/v0.6.5`, commit `117c927`
- **Modo:** revisão somente leitura (nenhum código-fonte alterado; único arquivo criado foi este relatório)
- **Objetivo:** embasar a evolução do projeto para V1.0
- **Autor:** Dev (HD iamDr1l)

---

## 0. Escopo, método e baseline

O que foi feito:

- Leitura estática de todo o código relevante: `server.py`, `cortes/` (pipeline, mídia, CLI, parsing, utils, outputs, download, gemini), `launcher/`, `packaging/`, `.github/workflows/release.yml`, `frontend/`, `tests/`, `README.md`, `OTIMIZACOES_PENDENTES.md`, `requirements*.txt`, `.gitignore`.
- Execução da suíte local: `python -m pytest -q` → **60 passed** (rodado duas vezes: 9,17 s e 9,44 s; Python 3.12.10, pytest 9.2.0).
- Inspeção do estado do Git (branches, tags, remoto, `git show v0.6.5:...`).
- Conferência do release público `v0.6.5` via API do GitHub e download, para `%TEMP%\cortes-review` (fora do projeto), de `update.json` e `app.zip`, com comparação de sha256 arquivo a arquivo contra o commit local.
- Varreduras automatizadas (linhas por área, imports, `?` no lugar de acentos, ocorrências de rotas e de helpers).

O que **não** foi verificado (não afirmo nada além da evidência):

- Execução real do `CortesTURBO.exe`/launcher, updater contra o GitHub, render com ffmpeg/Whisper e comportamento em navegador real (o achado de CSRF/`no-cors` foi deduzido do código, não reproduzido em browser).
- Não baixei `runtime-*.zip` nem ffmpeg (só `update.json` e `app.zip`).
- Não existe `PLANO.md`, `docs/BRIEFING.md`, `docs/ARQUITETURA.md` nem `docs/qa/` no início desta revisão; `docs/` tinha apenas 2 imagens (`tela-completa-v0.5b.jpg`, `tela-topo-v0.5b.jpg`).
- Nota: no decorrer desta revisão apareceu neste diretório `docs/qa/LAUDO-QA-2026-12-24.md` (veredito **REPROVADO**; P0=1, P1=1, P2=8, P3=3), produzido por outra sessão/agente e **não alterado por mim**. Ele corrobora o achado P0-1 (CSRF local, reproduzido lá em navegador/requisição real) e o achado P0-4 (divergência entre commit/tags e o que foi publicado).

Tamanho do código versionado (contagem de linhas por área):

| Área | Linhas |
|---|---:|
| `cortes/` | 5.519 |
| `launcher/` | 2.799 |
| `tests/` | 2.006 |
| raiz (`server.py`, `launcher_app.py`, reqs, README…) | 1.566 |
| `frontend/` | 815 |
| `packaging/` | 562 |
| outros (`jobs/`, `assets/`, `docs/`, `.github/`) | 167 |
| **Total** | **13.434** |

Arquivos versionados: 85 (38 em `cortes/`, 14 em `tests/`, 10 em `launcher/`, 8 na raiz, 4 em `packaging/`, 3 em `frontend/`, 3 em `jobs/`, 2 em `assets/`, 2 em `docs/`, 1 em `.github/`).

---

## 1. Mapa da arquitetura e fluxo do job

### 1.1 Camadas

| Camada | Arquivos | Papel |
|---|---|---|
| Lançador desktop (exe PyInstaller) | `launcher_app.py`, `launcher/app.py`, `packaging/cortes_launcher.spec` | Instância única, instalação/migração, atualização (app/launcher), garantia dos motores, sobe o servidor, bandeja e ciclo de vida |
| Gerenciadores do launcher | `launcher/engines.py`, `launcher/updater.py`, `launcher/fsutil.py`, `launcher/process.py`, `launcher/paths.py`, `launcher/state.py`, `launcher/migrate.py`, `launcher/ui.py` | Runtime Python relocável, ffmpeg/ffprobe, yt-dlp, modelo Whisper; download com sha256/tamanho e retomada; extração segura; mutex; estado |
| Servidor local + UI | `server.py` (1.097 linhas), `frontend/index.html`, `frontend/app.js`, `frontend/style.css` | HTTP em `127.0.0.1`, estáticas da UI, API JSON, execução de jobs em thread, arquivos de saída |
| Núcleo de processamento | `cortes/pipeline/runner.py` (753 linhas), `cortes/pipeline/checkpoint.py`, `cortes/pipeline/queue.py`, `cortes/outputs/layout.py` | Orquestra o job, manifest, render de cada clipe, publicação em `_publicar/` |
| Mídia | `cortes/media/ffmpeg.py`, `probe.py`, `subtitles.py`, `bgm.py`, `framing.py`, `speaker_crop.py`, `thumbnails.py` | Comandos FFmpeg (corte, crop 9:16, legendas, BGM), transcrição Whisper, thumbnails, detecção de rosto (mediapipe/OpenCV) |
| Entrada/parsing | `cortes/parsing/gemini_parser.py`, `normalize.py`, `cortes/utils/timeparse.py`, `cortes/download/ytdlp.py` | Converte o relatório de texto do "Ask Gemini" em `Clip`s; baixa a fonte |
| Saídas/IA | `cortes/outputs/metadata.py`, `copy_pack.py`, `ai_enrich.py`, `cortes/gemini/client.py` | `metadata.json` por clipe, copy para YouTube/Shorts, enriquecimento opcional via Gemini |
| CLI | `cortes/cli.py`, `cortes/__main__.py`, `cortes/bootstrap.py` | `parse`, `run`, `batch`, `resume`, `thumbs`, `enrich`, `download-whisper` |
| Infra/comum | `cortes/config.py`, `models.py`, `paths.py`, `utils/{subprocessx,fs,engines,deps,log}.py` | `RenderConfig`, `VideoJob`, caminhos, cancelamento de subprocesso, fs atômico, resolução de engines |
| Empacotamento/release | `packaging/build_release.py`, `build_runtime.py`, `engine_sources.json`, `.github/workflows/release.yml` | Monta `app.zip` determinístico + `update.json`; monta runtime Python relocável; CI por tag |

### 1.2 Fluxo do launcher (boot, atualização, encerramento)

1. `launcher/app.py:828` (`main`) trata primeiro `--finish-launcher-update <pid> <target>` (830-838) e depois segue o fluxo normal.
2. Fluxo normal: paths/estado → instância única (`SingleInstance`, `launcher/process.py:241-258`) → migração/auto-instalação (`maybe_self_install`, `app.py:127-168`) → atualização (manifesto → validação em `updater.py:64-115` → `ensure_app` → `download_launcher_update`) → garantia de runtime/ffmpeg/yt-dlp/modelo Whisper (`engines.py`) → `ServerProcess.start` (`process.py:175-195`) sobe `server.py --host 127.0.0.1 --port <porta> --data-dir <pasta>` com env de `build_server_env` (`engines.py:442-480`: `CORTES_CONTROL_TOKEN`, `PYTHONPATH`, caminhos dos motores) → espera `/health` → abre o navegador → bandeja (tray).
3. Rollback de app em falha de inicialização (`app.py:350-356`, `539-573`); encerramento gracioso via `/api/shutdown` com token; se o servidor antigo estiver ocupado (job rodando), a atualização é adiada (`app.py:229-234`).
4. Atualização do próprio launcher: baixa o novo exe, executa como `CortesTURBO.update.exe` com `--finish-launcher-update <pid_antigo> <caminho_alvo>`; a cópia espera o PID antigo sair, copia `sys.executable` para `alvo.new` e faz `os.replace` (`app.py:92-124`).

### 1.3 Fluxo do job pela UI/servidor

1. `GET /` serve `frontend/index.html` (`server.py:688-692`); estáticas em `/frontend/...` e na raiz (`703-721`); saídas em `/output/...` (`694-701`), sempre via `_serve_file` (`561-573`).
2. Usuário cola a URL do YouTube + o texto do relatório do Ask Gemini; `POST /api/parse` (`744-759`) chama `_run_job_payload(data, dry_run=True)` (`419-427`) → `run_job(..., dry_run=True)`; resposta traz `clips`, `errors`, `warnings`, `layout`, `parsed`.
3. `POST /api/run` (`761-774`) valida o payload com `_validate_common_payload`, chama `_start_job(_run_job_payload, data, False)` (`348-416`) e devolve `202 {job_id}`. Concorrência: só um job `running` por vez (`350-353` → 409). O worker é uma `threading.Thread(daemon=True)` (`414-415`); o progresso chega por `progress_cb` (`375-383`) e é consultado em `GET /api/jobs/<hex>` (`608-666`), que também enriquece contadores lendo o `manifest.json` (632-656) — com fallback por "manifest mais recente em `output/*`" se o job ainda não tiver manifest (620-631).
4. `GET /api/jobs/<id>/files` (`668-686`) lista os arquivos do manifest. Ações pós-job: `/api/resume` (`776-812`, recarrega a config do manifest), `/api/thumbs` (`814-830`, roda `python -m cortes thumbs` em `subprocess.run`, timeout 600 s), `/api/ai-enrich` (`832-854`, `python -m cortes enrich`, timeout 3600 s), `/api/youtube-copy` (`856-933`, gera copy local ou com Gemini e grava em `metadata.json`/manifest), `/api/cancel` (`935-945`), `/api/open-path` (`947-972`), `/api/delete-clip` (`974-1046`), `/api/shutdown` (`733-742`).
5. Outras rotas de leitura: `/health` (`580-582`), `/api/check` (`584-599`), `/api/jobs/active` (`601-603`), `/api/bgm` (`605-606`).

### 1.4 Pipeline `run_job` passo a passo

1. Preflight de dependências: `check_all()`; em `dry_run` relaxa (`runner.py:214-225`).
2. Lê o texto Gemini (`_load_gemini_text`, `runner.py:32`; em `227`) e faz o parse (`parse_gemini_text`, `228`). **Os clipes vêm do relatório de texto do Gemini, não de transcrição automática**; o Whisper é usado para as legendas dos Shorts.
3. Resolve metadados do vídeo via yt-dlp (`_resolve_video_meta`, `157-170`), monta/reutiliza o layout (`make_video_root` / `VideoLayout(root).ensure()`, `245-246`; `outputs/layout.py`) e grava `input/` + `parsed.json` (`256-266`).
4. `dry_run` imprime os clipes e retorna (`325-353`).
5. Inicializa o manifest (`271-282`, `pipeline/checkpoint.py`: escrita atômica) e seleciona clipes (`only`, `only_ids`, `285-289`).
6. Resolve a fonte (`_ensure_source`, `110-139`): arquivo local, reutiliza qualquer vídeo de `source/` (119-132) ou baixa via yt-dlp.
7. Para cada clipe (`373+`): valida limites (`320-323`, `82-108`); pula `done` existente (salvo `force`/`retry_failed`, `391-440`); calcula faixa com margens (`451-455`); define pasta/arquivo/tmp (`466-473`).
8. Para Shorts com legendas: extrai só o áudio do trecho via FFmpeg (`519-530`), transcreve/gera ASS (`generate_subtitles_for_clip`, `545`) para queimar em single-pass; se a extração falhar, fallback 2-pass depois do render (`593-631`). Cache de palavras por clipe (`513-517`).
9. Monta e executa FFmpeg (`build_cut_command` + `run_ffmpeg(timeout=3600)`, `570-588`), valida saída com ffprobe (`634-636`), troca `tmp → final` (`638`).
10. Gera thumbnail/metadata (`prepare_thumbnail`; `687-703`), copia para `_publicar/long|short` (`_export_publish_files`, `54-79`), atualiza manifest (`687`, `703`) e emite progresso/ETA (`364-369`, `203-210`). Cancelamento é checado entre clipes (`is_cancelled()`, `374-379`) e via término do processo atual (`utils/subprocessx.py`).

### 1.5 CLI

`cortes/cli.py` expõe `parse`, `run`, `batch`, `resume`, `thumbs`, `enrich` (além de `bootstrap.py` para `download-whisper`). O servidor usa a CLI para `thumbs`/`enrich` (`server.py:819`, `837`); o launcher expõe `launcher_app.py` como entry point do exe.

### 1.6 Estado e dados

- **Dados do usuário** (`cortes/paths.py`; `--data-dir`/`CORTES_DATA_DIR`): `output/<video>/...` com `source/`, `input/`, `logs/`, pastas de clipes, `_publicar/`, `manifest.json`, `parsed.json`; `jobs/`; BGM.
- **Estado do launcher/updater:** `state.json` em `LauncherPaths` (token de controle, PIDs, versão de app, dados de update) (`launcher/app.py:336-338`, `launcher/state.py`).
- **Estado do servidor:** `_jobs` em memória (`server.py:118-119`), protegido por `_job_lock`; única fonte persistente é o `manifest.json` (escrita atômica via `write_json_atomic`).
- **Configuração de render:** `RenderConfig` (`cortes/config.py`); não há arquivo de perfil persistente — UI/CLI passam campos no payload.

### 1.7 Empacotamento e atualização (resumo; detalhes na seção 4)

- `build_runtime.py` monta um runtime Python relocável a partir de `requirements-runtime.txt` e `engine_sources.json` (Python 3.12.16, ffmpeg 9.1, yt-dlp 2026.12.12, tudo com sha256 fixado) → `runtime-<sha[:16]>.zip` + `runtime-info.json`.
- `build_release.py` empacota `cortes/`, `frontend/`, `server.py` em `app.zip` determinístico e gera `update.json` (schema 1) com sha256/tamanho de app, runtime, launcher e engines; `validate_manifest` valida o manifesto no fim (`build_release.py:210`).
- No cliente, `launcher/updater.py` valida o manifesto (`schema == 1`, sem prerelease, versão estável, sha256 obrigatório em app/runtime/launcher/engines), baixa e extrai app em `app/<versão>`, limpa versões antigas, baixa o launcher novo se necessário; os downloads usam `.part`, retomada por `Range` e retries (`launcher/fsutil.py`).

---

## 2. Dívida técnica e riscos

Legenda de severidade (detalhada na seção 5): **P0** bloqueia a V1.0 (segurança, perda de dados, release irreprodutível); **P1** alto; **P2** médio; **P3** baixo. Todas as referências são `arquivo:linha` do commit `117c927`.

### 2.1 Segurança

- **SEG-1 (P0) — POSTs sem validação de Origin/Host/Content-Type e sem token obrigatório (CSRF local + DNS rebinding).** `do_POST` (`server.py:725-731`) não chama `_is_allowed_origin` nem confere `Origin`/`Sec-Fetch-Site`/`Host`; `_is_allowed_origin` só é usado para *emitir* o header CORS (`server.py:130` e `551`, únicos usos). `_read_json_body` (`server.py:144-159`) aceita JSON com qualquer `Content-Type`. Consequência deduzida do código (não reproduzida em navegador): uma página aberta pelo usuário pode fazer `fetch("http://127.0.0.1:8000/api/shutdown", {method:"POST", mode:"no-cors", headers:{"Content-Type":"text/plain"}, body:"{}"})` e desligar o servidor, chamar `/api/cancel` (`935-945`), `/api/run` (`761-774`), `/api/open-path` com caminho relativo dentro de `DATA_DIR` (`947-972`) etc. Como o servidor não valida `Host`, DNS rebinding também dá acesso same-origin completo. O token `CORTES_CONTROL_TOKEN` só é exigido em `/api/shutdown` (`733-737`) e apenas quando a variável existe.
- **SEG-2 (P0) — Cadeia de atualização aceita HTTP e não é assinada.** `--manifest-url`/`CORTES_UPDATE_URL` não exigem HTTPS (`launcher/app.py:219`, `815`); o manifesto é validado só por schema/versão/sha256 (`launcher/updater.py:64-115`), com o sha256 vindo do próprio manifesto. Num manifesto servido por HTTP (ou num host comprometido), um atacante em rede troca manifesto + executável. O padrão é HTTPS do GitHub (`build_release.py:24-25`), mas a opção insegura existe e não há assinatura Ed25519/credencial de origem.
- **SEG-3 (P0) — `--finish-launcher-update <pid> <target>` grava o executável em alvo arbitrário sem validação.** `launcher/app.py:830-838` aceita `target` livre e `finish_launcher_update` (`92-124`) copia `sys.executable` para `target` com `os.replace`; não há checagem de que o alvo é o `CortesTURBO.exe` instalado nem revalidação de sha256 do `.update.exe` contra o manifesto. Qualquer execução desse modo (ex.: atalho/linha forjada) sobrescreve um arquivo `.exe` escolhido; falhas retornam 1 sem log (`115-116`).
- **SEG-4 (P1) — `taskkill /PID` cego no PID salvo.** `_adopt_or_stop_orphan` (`launcher/app.py:433-443`) mata `state.server_pid` sem validar imagem/caminho; reuso de PID pode encerrar um processo não relacionado.
- **SEG-5 (P1) — `.gitignore` não cobre `.env`.** O arquivo (`.gitignore:1-21`) ignora `.venv/` mas não `.env`/`.env.*`; hoje não há `.env` versionado, e a API key é lida do ambiente (`cortes/gemini/client.py:41`). Se alguém criar `.env` com `GEMINI_API_KEY`, um `git add .` pode commitar segredo.
- **SEG-6 (P2) — Token de controle em `state.json` sem proteção explícita.** `launcher/app.py:336-338` guarda o token em claro em `state.json` (permissão herdada do perfil do usuário; risco local baixo, mas deveria ser restrito/por execução).
- **SEG-7 (P2) — Sem code-signing.** Nenhum passo de assinatura Authenticode no CI (`release.yml:79-87`); o usuário recebe alerta do SmartScreen e não há verificação de integridade independente do canal HTTPS.
- **Controles bons já presentes:** `safe_extract_zip` bloqueia traversal/symlink/absoluto (`launcher/fsutil.py:245-273`); `_safe_extract_tar_gz` idem (`build_runtime.py:50-77`); download valida sha256 e tamanho (`launcher/fsutil.py`); `_safe_manifest_path`, `_resolve_inside`, `_safe_delete_path` restringem caminhos a `DATA_DIR`/`OUTPUT_DIR` (usados em `server.py:694-709`, `974-1046`); `validate_manifest` exige sha256 de 64 chars e rejeita prerelease (`launcher/updater.py:64-115`); corpo JSON limitado a 2,5 MB (`server.py:148-149`).

### 2.2 Confiabilidade, concorrência e dados

- **ROB-1 (P1) — Jobs só em memória; thread daemon.** `_jobs`/`_job_lock` globais (`server.py:118-119`), worker daemon (`414-415`). Se o servidor/processo reinicia ou quebra no meio de um render, o job some; `GET /api/jobs/<id>` passa a responder 404 (`613-614`) e a UI não oferece retomada a partir do estado perdido (o `manifest.json` continua no disco, mas a associação se perde). Em saída abrupta, os `*.tmp.mp4` e `clip.audio.tmp.wav` ficam no disco (não há limpeza no boot).
- **ROB-2 (P1) — `_serve_file` lê o arquivo inteiro e ignora `Range`.** `server.py:561-573` faz `path.read_bytes()` (566), responde sempre 200 com `Content-Length` total. Vídeos de corte longo com 200 MB+ (ver `OTIMIZACOES_PENDENTES.md`) são carregados inteiros na RAM por requisição; o elemento `<video>` não consegue buscar (`seek`) sem rebaixar tudo, e players baixam o arquivo a cada seek/abertura. Com `ThreadingHTTPServer`, acessos concorrentes multiplicam memória; sem `Accept-Ranges`/206.
- **ROB-3 (P1) — Mutex de instância única usa `GetLastError` de forma não confiável.** `SingleInstance` (`launcher/process.py:241-258`) chama `ctypes.windll.kernel32.GetLastError()`; `ctypes.windll` não usa `use_last_error=True`, então o "last error" capturado por `ctypes.get_last_error()`/`WinDLL(..., use_last_error=True)` é o mecanismo seguro. Com o código atual o erro pode ser sobrescrito entre `CreateMutexW` e `GetLastError()`, fazendo o launcher achar que já existe (ou não) instância; em caso de falha de detecção, dois launchers/servidores podem disputar a mesma pasta de dados/estado (não reproduzido neste review).
- **ROB-4 (P2) — `pick_free_port` tem TOCTOU.** `launcher/process.py:104-117` escolhe porta livre e libera o socket antes de o servidor fazer bind; outro processo pode ocupar a porta no intervalo (mitigado se `ServerProcess.start` detectar porta ocupada e falhar? Não há retry evidente).
- **ROB-5 (P2) — `rmtree_safe` engole erros.** `launcher/fsutil.py:276-285`: o handler `onerror` ignora falhas (ex.: arquivo em uso no Windows, comum com antivírus FFmpeg), então a limpeza é reportada como sucesso e versões antigas de runtime/app acumulam no disco; `_cleanup_siblings` (`engines.py`) também pode falhar com processo em uso.
- **ROB-6 (P2) — Escolha de arquivo instalado por profundidade/tamanho de caminho.** `_find_file` (`launcher/engines.py:59-72`) ordena por profundidade e comprimento do caminho, não por versão/mtime; se houver duas versões de ffmpeg/yt-dlp no diretório (limpeza falhou), pode escolher a errada.
- **ROB-7 (P2) — Marcadores `.ready` confiam sem re-verificação.** `launcher/engines.py:140, 235, 315` tratam `.ready` como instalação válida; não re-hasham o conteúdo. Runtime/engine corrompido por disco/antivírus passa batido até falhar no uso.
- **ROB-8 (P2) — `min_launcher_compatible` faz fail-open.** `launcher/updater.py:296-303`: se `min_launcher` falta ou é inválido, retorna `True`; e `build_release.py:208` grava `min_launcher = launcher_version` em **todo** release, mesmo quando o launcher não mudou — ou seja, cada release de app força atualização do exe (18,9 MB) e, se o exe não for atualizado, a compatibilidade fica dependente desse fail-open.
- **ROB-9 (P2) — Fallback de manifest por mtime.** `server.py:620-631`: quando o job ainda não tem manifest, pega `output/*/manifest.json` mais recente; pode exibir clipes de outro vídeo (janela pequena, mas confunde).
- **ROB-10 (P2) — `/api/thumbs` e `/api/ai-enrich` bloqueiam a thread do handler e concorrem com render.** `server.py:814-854` usam `subprocess.run` síncrono (timeouts 600 s e 3.600 s) sem checar `_is_busy()` e sem lock de manifest; podem rodar durante um job e disputar CPU/GPU e escrita concorrente em `manifest.json`/`metadata.json` (escrita atômica evita corrupção, mas há risco de *lost update*: o processo do runner sobrescreve campos salvos pela CLI e vice-versa).
- **ROB-11 (P2) — `/api/parse` é síncrono e pode chamar rede.** `server.py:744-759` executa `run_job(dry_run=True)` na thread do handler; `run_job` chama `_resolve_video_meta` → `yt-dlp get_video_info` (`runner.py:161`) e, em `dry_run` não há timeout curto no código. A UI fica presa até o yt-dlp responder.
- **ROB-12 (P2) — Thumbnail não atômica.** `cortes/media/thumbnails.py:380` (`thumb_path.write_bytes(data)`) pode deixar PNG parcial se a UI ler durante a escrita (o `prompt.txt` em `392` usa `write_text_atomic`; inconsistência).
- **ROB-13 (P2) — Cliente Gemini sem retry/backoff.** `cortes/gemini/client.py:128+` usa `urllib.request.urlopen` com timeout e fallback de modelo; 429/5xx/timeout transitórios viram erro para o usuário (não verifiquei todas as exceções; há redação de API key em `_redact`, `102`).
- **ROB-14 (P2) — Auto-update do yt-dlp a cada boot, sem rollback evidente.** `launcher/engines.py:334-375` baixa o release mais recente do GitHub a cada abertura e valida `SHA2-256SUMS`; falha é silenciosa se já instalado. O conjunto de engines deixa de ser reprodutível (o manifesto fixa uma versão, mas o boot troca por "latest") e uma release ruim do yt-dlp atinge todos os usuários de uma vez; não vi retenção da versão anterior para voltar.
- **Bom:** `subprocessx` usa processo atual global e `terminate_current_process` (single job por processo é coerente com a validação em `server.py:350-353`); manifest com escrita atômica (`pipeline/checkpoint.py:19-28`); `download_file` com `.part` + Range + sha (testado).

### 2.3 Funcionalidade / UX

- **FUN-1 (P1) — `resume` pela CLI sobrescreve a config gravada no manifest com defaults.** `cortes/cli.py:80-94` define defaults de `--bgm-dir` (`assets/musicas`), `--subs-model` (`auto`), `--bgm-volume-db` (`-20.0`); `cmd_resume` (`324-333`) monta `RenderConfig` com esses defaults em vez de preservar o que está em `manifest["config"]` (a rota web `/api/resume` faz certo, `server.py:785-790`). Resultado: retomar pela CLI pode ligar/desligar BGM, mudar volume ou modelo de legenda sem o usuário pedir.
- **FUN-2 (P2) — `cmd_thumbs` usa fallback 0.0 para início/fim.** `cortes/cli.py:407-415` lê `start`/`end` de `metadata.json` e cai para 0.0 quando ausente; thumbnail pode sair do primeiro frame do clipe errado ou do início do vídeo.
- **FUN-3 (P2) — Encoding degradado: `?` no lugar de acentos em strings visíveis.** Todos os arquivos abaixo são UTF-8 válidos (0 `U+FFFD`), mas há `?` embutido no lugar de letras acentuadas (perda em alguma conversão anterior). Contagens de ocorrências `letra?letra`: `README.md` 80; `cortes/media/thumbnails.py` 31; `cortes/cli.py` 17; `frontend/app.js` 8; `cortes/pipeline/runner.py` 7; `cortes/media/subtitles.py` 3; `cortes/media/speaker_crop.py` 2; `frontend/index.html` 1; `tests/test_server.py` 1; `jobs/exemplo.queue.json` 1. Exemplos: `runner.py:222` (`Depend?ncias ausentes`), `runner.py:510` (`fonte sem ?udio`), `runner.py:534/556/586/588/629`, `cli.py:23` (`help="Segundos antes do in?cio..."`), `frontend/app.js:141` (`Parece que voc? ainda est? com o prompt (n?o a resposta do Gemini)`), `README.md:17` (`## O que h? de novo na v0.5b`). Afeta mensagens de erro/ajuda e documentação visível ao usuário.
- **FUN-4 (P2) — Cache da UI não invalida thumbnail/copy.** `frontend/app.js:356-358`: `renderFiles` usa assinatura/`data-src` com chave `[url, clip_id]`, então thumbnail ou copy regenerada (`/api/thumbs`, `/api/youtube-copy`) continua exibindo a versão antiga até recarregar; apagar um corte (`app.js:424-436`) não limpa `copyCache`.
- **FUN-5 (P2) — `frontend/index.html` e fallback hard-coded com versão.** `frontend/index.html:7,15` fixam `v0.6.5` (título e `h1`), fora do controle de `cortes/__init__.py`; `server.py:692` devolve `"version": "v0.1"` no fallback sem `index.html`. Qualquer release exige edição manual de HTML e não há teste de coerência.
- **FUN-6 (P2) — `cmd_batch` não aplica perfis/overrides do `run`.** O caminho de fila (`cortes/cli.py`, `cmd_batch`) processa os itens sem o mesmo conjunto de overrides opcionais do comando `run`; divergência de comportamento entre os dois caminhos.
- **FUN-7 (P2) — `get_video_info`/parse dependem de rede sem timeout curto no caminho síncrono** — ver ROB-11.
- **FUN-8 (P3) — Polling sem backoff e restauração limitada.** `frontend/app.js:511-521` repete o polling a cada ~1,2 s em erro não-404 (sem backoff/limite); `restoreActiveJob` (`app.js:529`) só restaura quando `status === 'running'` (hoje o servidor mantém `running` desde o início em `server.py:357`, então ok, mas qualquer estado intermediário novo quebra).
- **FUN-9 (P3) — `timeparse` aceita `a` como separador de intervalo.** `cortes/utils/timeparse.py`; revisar falsos positivos em texto livre (ex.: tokens com "a" entre números).
- **FUN-10 (P3) — Estilo/“cheiros” de código.** `__import__("re")` em `runner.py:166`, `238`; `__import__('cortes.media.subtitles', ...)` em `runner.py:601`; `__import__("datetime")` em `cli.py:439`; `__import__("os")` em `config.py:100`; `__import__("cv2")` em `speaker_crop.py:49`; estado global mutável (`_refresh_paths`, `server.py:40-53`; `_HW_ENCODER_CACHE`, `config.py`; cache global de modelo Whisper, `subtitles.py`).
- **Bom:** mensagens de erro HTTP em JSON consistente (`_json_response`/`_error`, `server.py:122-141`); validação de payload com faixas (`_safe_float`/`_safe_int`, `177-205`); `open-path` restrito a `DATA_DIR`; `delete-clip` mantém histórico com `status="deleted"` (`server.py:1030-1038`).

### 2.4 Manutenção

- **MAN-1 (P2) — `runner.py` com blocos mortos e lógica duplicada.** `runner.py:441-446` são dois `if ...: pass` consecutivos sem efeito; o fallback de burn-in (`593-631`) reimplementa um comando FFmpeg fora de `build_cut_command`; o pipeline de legendas ocupa ~130 linhas dentro do loop (`502-631`). Extrair funções reduziria regressões na V1.0.
- **MAN-2 (P2) — Build não valida coerência de versão.** `build_release.py` recebe `--version` e não compara com `cortes/__init__.py` (incluído como arquivo no zip, `collect_app_files`, `35-71`) nem com `launcher/__init__.py`/HTML; um erro de digitação gera manifesto/versão divergentes.
- **MAN-3 (P2) — `collect_app_files` inclui tudo de `cortes/` e `frontend/` (menos caches/extensões).** `packaging/build_release.py:35-71`: qualquer arquivo esquecido (`.env`, `.md`, script de rascunho) vai para o `app.zip` e, sem assinatura do repo, sai no release.
- **MAN-4 (P2) — Dependências de build sem pin exato.** `requirements-build.txt` usa `>=` (`pyinstaller>=6.10`, `pystray>=0.19.5`, `Pillow>=10.0`, `pytest>=8.0`) enquanto o runtime é fixado; `requirements.txt` usa `yt-dlp>=2024.08.06` (divergente do yt-dlp 2026.12.12 do runtime). Builds do launcher não são reprodutíveis byte a byte.
- **MAN-5 (P2) — `runtime` de 338.867.783 bytes (≈323 MB) com bibliotecas não importadas diretamente.** Em `requirements-runtime.txt` aparecem `jax`, `matplotlib`, `scipy`, `sounddevice`, `onnxruntime` — a varredura de imports em `cortes/` + `server.py` + `bootstrap.py` mostra 0 importações diretas delas (podem ser transitivas/opcionais de mediapipe/faster-whisper; não verifiquei a cadeia). O `runtime.id` é derivado do hash do zip (`build_runtime.py:226-243`), então qualquer mudança força download de ~323 MB. Alinhado ao objetivo de ocupar menos espaço no HD e ao item 1 de `OTIMIZACOES_PENDENTES.md`.
- **MAN-6 (P2) — `runtime` com pip sem pin, cache de CI incompleto e sem lint/audit.** `build_runtime.py:131-149` instala com `--only-binary=:all:` (bom) mas sem fixar a versão do próprio pip; `release.yml:50` usa cache key `hashFiles('requirements-runtime.txt', 'packaging/engine_sources.json')` e não inclui `build_runtime.py`; não há ruff/typecheck/`pip-audit`/SBOM no CI.
- **MAN-7 (P3) — `OTIMIZACOES_PENDENTES.md` desatualizado e ausência de documentos de processo.** O item de `/health` "404 antigo" já está resolvido (`server.py:580`); não há `PLANO.md`, `docs/BRIEFING.md`, `docs/ARQUITETURA.md` nem `docs/qa/`; `docs/` só tem 2 JPEGs. Não há `LICENSE` nem `THIRD-PARTY` no repositório (o launcher baixa ffmpeg essentials do gyan.dev, build GPL — redistribuição/atribuição precisa ser documentada).

---

## 3. Qualidade dos 60 testes e casos faltantes

### 3.1 Distribuição (60 testes em 13 arquivos)

| Arquivo | Testes | Foco |
|---|---:|---|
| `tests/test_fsutil.py` | 17 | semver estável, `fetch_json`/`fetch_text`, download com Range, rejeição de sha inválido + remoção do `.part`, `safe_extract_zip` (traversal), `validate_manifest` (URLs/ids/rejeições), filtro de prerelease, `rmtree_safe` etc. |
| `tests/test_process_helpers.py` | 8 | helpers de `launcher/process.py` (porta livre, PID, linha de comando etc.) |
| `tests/test_launcher_startup.py` | 6 | fluxo de subida do launcher (estado, variáveis, chamadas de update/rollback com mocks) |
| `tests/test_server.py` | 5 | `/health` (CORS por `Origin`), `/api/check`, `/api/shutdown` com token (403/409/200), `/api/jobs/active`, `/api/cancel` (mock de `terminate_current_process`), data dir/caminhos seguros/delete seguro |
| `tests/test_engine_manager.py` | 4 | `ensure_ffmpeg` + limpeza de versão antiga, `ensure_ytdlp`/`update_latest` com fallback, `ensure_runtime` (extrai/valida/troca), Whisper + `build_server_env` |
| `tests/test_engines_resolver.py` | 4 | resolução de engines gerenciados, override por env, fallback para comando, `ensure_managed_path` |
| `tests/test_updater.py` | 3 | validação/manifesto, checagem de update do launcher, compatibilidade |
| `tests/test_build_runtime_helpers.py` | 3 | `_find_python_exe`, `_safe_extract_tar_gz` (traversal/links), zip determinístico |
| `tests/test_paths.py` | 3 | resolução de caminhos/`CORTES_DATA_DIR` |
| `tests/test_build_release.py` | 2 | gera assets + manifesto estável; rejeita prerelease/runtime inválido |
| `tests/test_gemini_prompt.py` | 2 | 1 do parser (`Descrição:` como contexto); 1 que lê `frontend/app.js` e espelha regras do prompt |
| `tests/test_migrate.py` | 2 | migração de dados/estado |
| `tests/test_launcher_state.py` | 1 | estado do launcher |
| **Total** | **60** | |

### 3.2 O que está bem coberto

- **Cadeia de suprimentos do launcher (bom):** validação de manifesto (schema, prerelease, versão estável, sha256), rejeição de sha errado com limpeza do `.part`, retomada por Range, zip-slip em zip e tar.gz, determinismo de zips, extração/validação/troca de runtime, resolução de engines por env vs. gerenciado, limpeza de versões antigas de ffmpeg.
- **Servidor (básico):** autenticação do `/api/shutdown` com token (403/409/200), CORS do `/health` restrito a origins locais, `/api/check`, `/api/jobs/active`, `/api/cancel` com mock, segurança de caminhos/remoção.
- **Manifesto/geração:** `test_build_release` verifica que o `update.json` gerado passa em `validate_manifest` e é estável/determinístico.

### 3.3 Lacunas (o que não tem teste)

Não há **nenhum** teste para: `cortes/pipeline/runner.py`, `media/ffmpeg.py` (`build_cut_command`), `media/subtitles.py` (ASS/escape/geração), `media/framing.py`, `media/speaker_crop.py`, `media/thumbnails.py`, `media/bgm.py`, `media/probe.py`, `download/ytdlp.py`, `gemini/client.py`, `outputs/*` (`metadata`, `copy_pack`, `ai_enrich`, `layout`), `parsing/normalize.py`, `utils/timeparse.py`, `cortes/cli.py`, e para as rotas mutantes do servidor.

Lacunas priorizadas (viram o backlog de testes da V1.0):

1. **POST sem `Origin`/token (SEG-1):** nenhum teste garante que `/api/cancel`, `/api/shutdown`, `/api/delete-clip`, `/api/run`, `/api/open-path` rejeitam chamadas cross-origin/sem `Content-Type: application/json`/sem token. Corrigir e testar.
2. **Rotas mutantes:** `/api/run` (202 + 409 concorrente + 400 payload), `/api/resume` (config do manifest preservada), `/api/thumbs`, `/api/ai-enrich` (mock `subprocess.run`), `/api/youtube-copy` (cache/force), `/api/delete-clip` (histórico/erros), `/api/open-path` (fora de `DATA_DIR`), `/api/parse`. `test_server.py` hoje cobre só 5 rotas.
3. **Pipeline `run_job`:** dry-run com relatório Gemini de exemplo (parse → clipes, bounds, `only`, `only_ids`), skip de `done`, `retry_failed`, cancelamento entre clipes (`is_cancelled` mockado), manifest final, `_publicar`, e “manifest recuperado do disco”.
4. **Mídia:** `build_cut_command` (args por categoria, filtros de crop/legenda/BGM, escape de caminho), `generate_subtitles_for_clip` (cache hit, falha, palavras), `timeparse`, `normalize`, `framing`/`speaker_crop` (funções puras de geometria), `thumbnails` (fallback de frame/escrita atômica), `bgm` (seleção/volume), `copy_pack`/`metadata`.
5. **`_serve_file`:** resposta com `Range`/206 e arquivo maior que o chunk (depois da correção).
6. **Release:** `build_release` deve falhar com `--version` divergente de `cortes.__version__`/`launcher.__version__`/HTML; `validate_manifest` deve rejeitar URL não-HTTPS; `min_launcher` fail-closed; `--finish-launcher-update` deve rejeitar alvo inesperado/hash divergente.
7. **Updater/engines:** `ensure_app` (swap, falha no meio, rollback), `download_launcher_update` com falha de rede/retries, `cleanup_old_versions` com arquivo em uso (erro), `.ready` corrompido, `_find_file` com duas versões instaladas, `update_ytdlp_latest` falhando silenciosamente.
8. **Launcher:** `SingleInstance` (teste unitário possível com mutex real no Windows), `pick_free_port`, `_adopt_or_stop_orphan` (não matar PID de imagem diferente, após correção), `wait_for_pid_exit`.
9. **CLI:** `cmd_resume` preservando config (FUN-1), `cmd_thumbs` sem fallback silencioso (FUN-2), códigos de saída de `parse`/`run`, `cmd_batch`.
10. **Regressão de encoding:** teste simples que varre fontes versionados e falha se encontrar `letra?letra` em string (evita a reincidência de FUN-3).
11. **`/health` legado:** o `tests/test_server.py` já verifica `/health`; falta documentar no README que o 404 antigo foi resolvido (o `OTIMIZACOES_PENDENTES.md` ainda cobra).
12. **Frontend:** não há testes de JS. Sem Playwright (pesado para o HD), no mínimo extrair funções puras de `app.js` para testar com `node --test`, ou um teste que valide que todos os `id` referenciados em `app.js` existem em `index.html`.

### 3.4 Avaliação qualitativa

- **Pontos fortes:** os testes de segurança do updater são reais (não só smoke), com mocks de servidor HTTP Range (`tests/conftest.py`), arquivos temporários e asserções de sha/zip; a suíte é rápida (~9 s) e sem dependências além de pytest.
- **Pontos fracos:** a pirâmide está invertida — muito teste de “infra do launcher”, zero no núcleo de maior risco (runner/mídia); `test_gemini_prompt.py` lê `frontend/app.js` como texto (acopla teste a refactor de UI — frágil e não verifica comportamento); o fixture `serve_dir` do `conftest.py` também lê o arquivo inteiro em memória (`range` fake), o que espelha o defeito de `_serve_file`; não há teste de integração com FFmpeg real (nem fake) para `run_job`.
- **Conclusão:** 60 testes dão boa rede para o launcher/atualização, mas **não** sustentam uma V1.0 do produto: o caminho main (pipeline de render) e as rotas que mudam estado no servidor estão sem cobertura.

---

## 4. Riscos de empacotamento, release, updater e CI

### 4.1 Evidências do estado atual (Git × GitHub)

- `git log --all --oneline --decorate`:
  - `117c927 (HEAD -> sync/v0.6.5) v0.6.5: sincroniza fonte local (launcher, runtime, updater, empacotamento, testes, CI)` — commit mais novo, 2026-12-24 01:30, aparenta ser **somente local** (não há `origin/sync/v0.6.5`; `origin/main` = `5243d43`).
  - `5243d43 (tag: v0.6.5, v0.6.4, v0.6.3, v0.6.2, v0.6.1, v0.6.0, v0.5b, origin/main, origin/HEAD, main) v0.5b: corrige shorts...`.
- `git ls-remote --tags origin`: `v0.6.0` … `v0.6.5` todos apontam para `5243d43017e05f946ab10823ca7f8ddd78a79925`; `v0.5b` é tag anotada que resolve para o mesmo commit; `v0.4`→`0080ecd`, `v0.3`→`ea02392`.
- `git show v0.6.5:cortes/__init__.py` → `__version__ = "0.1.0"`; o tree de `v0.6.5` **não tem** `launcher/`, `packaging/`, `tests/` nem `.github/workflows/release.yml`.
- Release público `v0.6.5` (API do GitHub): existe; baixei `update.json` e `app.zip` para `%TEMP%\cortes-review`:
  - `update.json`: `schema 1`, `version 0.6.5`, `tag v0.6.5`, `app.sha256 0ab6aac4…`, `app.size 95.974`, `runtime.id 2a335943a4ed5c24`, `runtime.size 338.867.783`, `launcher.version 0.6.5`, `launcher.size 18.915.327`, `engines.ffmpeg.version 9.1`.
  - `app.zip`: 42 arquivos; **42/42 com sha256 idêntico** aos arquivos do commit local `sync/v0.6.5`, incluindo `cortes/__init__.py` com `0.6.5`, `cortes/gemini/client.py` e `cortes/bootstrap.py`; `launcher/` não vai no `app.zip`; `server.py` publicado tem `/health` e `_is_allowed_origin`.
- **Conclusão:** o release v0.6.5 publicado foi construído a partir do commit local `117c927` (não publicado), enquanto as tags públicas `v0.6.0`–`v0.6.5` apontam para um commit antigo que declara `0.1.0` e não tem launcher/empacotamento/testes. Consequências: (a) não é possível reproduzir o release a partir do Git público; (b) o código-fonte da versão publicada só existe neste HD/sessão local (risco de perda — regra 3-2-1); (c) disparar o CI pela tag atual reconstruiria código antigo; (d) auditoria/rollback ficam sem referência.

### 4.2 Riscos técnicos

1. **REL-1 (P0) — Tag/commit/versão divergentes** (descrito em 4.1). Ação mínima: publicar `sync/v0.6.5` (push para o remoto), criar uma tag nova coerente (não mover tags públicas já usadas por releases) e reexecutar o CI a partir dela; validar que o `app.zip` gerado bate com o publicado (o build é determinístico, `write_app_zip`, `build_release.py:74-96`).
2. **REL-2 (P1) — Sem verificação de coerência de versão no build.** `build_release.py` usa `--version` (CI: `release.yml:59-64`) sem confrontar `cortes/__init__.py` (hoje `0.6.5`), `launcher/__init__.py` (`0.6.5`) nem `frontend/index.html` (hard-coded `v0.6.5` em `7,15`); `--version 0.6.7` com código 0.6.5 gera manifesto “0.6.7” e app com `__version__` 0.6.5. Além disso `server.py:692` tem `"version": "v0.1"` no fallback.
3. **REL-3 (P1) — Manifesto/artefatos sem assinatura e com opção HTTP.** Ver SEG-2/SEG-3; `validate_manifest` valida o sha256 contra o próprio manifesto, o que protege contra download corrompido, não contra manifesto forjado em HTTP ou origem comprometida.
4. **REL-4 (P1) — `min_launcher` acoplado à versão do launcher em todo release.** `build_release.py:208` grava `min_launcher = launcher_version` (0.6.5 no release atual). Como `launcher.version` só muda quando o `launcher/__init__.py` muda, qualquer release de app sem mexer no launcher continua com `min_launcher` = versão antiga se o arquivo não for bumpado — porém não há validação de que `launcher.version` <= `min_launcher` de forma semântica; e o fail-open de `min_launcher_compatible` (`updater.py:296-303`) mascara manifesto sem o campo. O desenho atual não distingue “mudança só de app” de “mudança que exige launcher novo”.
5. **REL-5 (P1) — Sem code-signing / SmartScreen.** `release.yml:79-87` publica com `gh release create --draft` → upload → `edit --draft=false --latest`; nenhum passo de assinatura Authenticode nem de `SHA256SUMS`/assinatura destacada. Usuário do Windows verá alerta e não tem como verificar o exe fora do canal.
6. **REL-6 (P2) — Runtime de ~323 MB e id derivado do zip inteiro.** `update.json` mostra `runtime.size 338.867.783`; `build_runtime.py:226-243` gera `runtime-info.json` com id `sha[:16]`. Qualquer mudança (mesmo um doc único no runtime) invalida o cache de todos os usuários e força novo download de ~323 MB. Bibliotecas não importadas diretamente (jax, matplotlib, scipy, sounddevice, onnxruntime) são candidatas a corte/extra — ver MAN-5.
7. **REL-7 (P2) — CI:** cache do runtime sem `build_runtime.py` na key (`release.yml:50`); `pip install -r requirements-build.txt` sem hashes e com `>=` (`release.yml:37`); roda `pytest -q` (`40`) mas não roda lint/typecheck/audit; `pyinstaller` (`43`) sem pin exato; não há validação de que o `CortesTURBO.exe` gerado em `dist/` é o mesmo empacotado; não há SBOM. Pontos positivos: trigger por tag `vX.Y.Z` (`3-6`), validação da tag com regex (`26-30`), build determinístico do app zip, `validate_manifest` no fim do `build_release` (`210`), `--only-binary=:all:` e sanity import no runtime (`build_runtime.py:131-159`), hashes fixados em `engine_sources.json`.
8. **REL-8 (P2) — `collect_app_files` empacota todo `cortes/` + `frontend/`** (`build_release.py:35-71`): risco de vazar arquivo esquecido (`.env`, rascunho, `*.md`) no `app.zip`; usar allowlist ou denylist explícita + teste do conteúdo do zip.
9. **REL-9 (P2) — Atualização do app troca o diretório sem hash do launcher/compatibilidade aferida antes.** `ensure_app` baixa, extrai para `app/<version>` e troca; `cleanup_old_versions` (`updater.py:251-259`) remove versões antigas; a falha de inicialização tem rollback (`app.py:350-356`, `539-573`), mas o rollback depende de a versão anterior ainda existir. Se `cleanup_old_versions` tiver removido a anterior (com `rmtree_safe` engolindo erro, ROB-5), o rollback pode não ter para onde voltar.
10. **REL-10 (P2) — Atualização do launcher silenciosa em falha.** `finish_launcher_update` (`app.py:92-124`) tenta por 20×0,5 s e retorna 1 sem log/UI (`115-116`); `download_launcher_update` (`updater.py:270-293`) tem 3 tentativas; se a troca falhar depois que o launcher antigo saiu, o usuário fica sem saber (o próximo boot continua na versão antiga).
11. **REL-11 (P2) — Auto-update do yt-dlp no boot** (ROB-14): além do risco de regressão, varia o conjunto de engines entre instalações, contrariando o pin do `engine_sources.json`.
12. **REL-12 (P3) — `DEFAULT_ASSET_BASE` fixa o repositório `FelipePat/CortesTURBO`** (`build_release.py:24-25`) e o README descreve um fluxo de release manual; o workflow por tag já cobre o caminho automático — documentar qual é o oficial para evitar releases “meio manuais”.
13. **REL-13 (P3) — `state.json`/estado de update sem schema versionado explícito** (não vi validação de schema em `launcher/state.py`; `test_launcher_state` cobre 1 caso). Migrações futuras de estado podem quebrar instalações antigas.

---

## 5. Backlog priorizado (P0–P3)

Legenda de esforço: **P** = até 1 dia; **M** = 2 a 5 dias; **G** = mais de 5 dias (inclui validação/ajustes). Cada item tem resultado esperado testável; critérios de aceite formais só após o QA.

### P0 — bloqueiam a V1.0 (segurança, perda de dados, release irreprodutível)

| ID | Achado | Evidência (arquivo:linha) | Esforço | Resultado esperado |
|---|---|---|---|---|
| P0-1 | POSTs sem checagem de `Origin`/`Host`/`Content-Type` e sem token → CSRF local + DNS rebinding | `server.py:725-731`, `144-159`, `56-71` (só usado em `130` e `551`), `935-945`, `733-742`, `761-774`, `974-1046` | M | `do_POST` rejeita (403) `Origin` externo/`Sec-Fetch-Site: cross-site` e `Content-Type` diferente de `application/json`; `Host` restrito a `127.0.0.1`/`localhost:<porta>`; endpoints mutantes exigem `X-Cortes-Token` (comparação em tempo constante) quando há token; testes cobrindo `/api/cancel`, `/api/shutdown`, `/api/run`, `/api/delete-clip` |
| P0-2 | Atualização: HTTP permitido para manifesto/artefatos e manifesto sem assinatura | `launcher/app.py:219`, `815`; `launcher/updater.py:64-115` | M | `--manifest-url`/`CORTES_UPDATE_URL`/URLs de assets só `https://` (hosts permitidos); `update.json` assinado com Ed25519 (chave pública embutida no launcher) verificado em `fetch_update_manifest`/`validate_manifest`; testes de rejeição de HTTP e de assinatura inválida |
| P0-3 | `--finish-launcher-update` grava exe em `target` arbitrário, sem validar alvo nem hash | `launcher/app.py:92-124`, `830-838` | P | Só aceita o alvo de instalação esperado (caminho canônico do `CortesTURBO.exe` ao lado do estado) e confere sha256 do `.update.exe` contra o valor passado pelo updater; caso contrário, retorna erro com log e não escreve |
| P0-4 | Código-fonte do release v0.6.5 fora do Git público; tags v0.6.0–v0.6.5 em `5243d43` (`__version__ 0.1.0`) | `git log --all --decorate`, `git show v0.6.5:cortes/__init__.py`, API de releases + comparação do `app.zip` (42/42 arquivos = `sync/v0.6.5`) | P | `sync/v0.6.5` publicado no remoto; tag nova (ex.: `v0.6.6`) criada a partir dele; CI gerando o mesmo `app.zip`/`update.json`; rotina de backup do HD cobre o repositório (3-2-1) |

### P1 — altos (corrigir antes da V1.0 ou aceitar formalmente)

| ID | Achado | Evidência (arquivo:linha) | Esforço | Resultado esperado |
|---|---|---|---|---|
| P1-1 | `taskkill /PID` cego em `state.server_pid` | `launcher/app.py:433-443` | P | Validar nome/caminho do processo (ex.: `QueryFullProcessImageName`/WMI) antes de matar; se não for o `python.exe/server.py`/launcher esperado, ignorar e registrar; teste com PID de outro processo |
| P1-2 | `SingleInstance` lê `GetLastError()` sem `use_last_error=True` | `launcher/process.py:241-258` | P | `ctypes.WinDLL("kernel32", use_last_error=True)` + `ctypes.get_last_error()`; teste que cria duas instâncias e garante a detecção |
| P1-3 | `_serve_file` lê o arquivo inteiro e não suporta `Range` | `server.py:561-573` | M | Resposta em blocos (`shutil.copyfileobj`/chunks de 1 MB), `Accept-Ranges: bytes`, `206 Partial Content` para `Range` válido, `416` para inválido; teste com arquivo > chunk e com `Range` |
| P1-4 | Jobs só em memória; thread daemon; restart perde o job | `server.py:118-119`, `414-415`, `601-666` | M | Registro do job persistido em disco (`job.json` em `DATA_DIR`/`jobs`) e reconciliado no boot com `manifest.json`; `GET /api/jobs/active` retoma o job em andamento após restart; UI restaura; teste de reinício simulado |
| P1-5 | `.gitignore` não ignora `.env` | `.gitignore:1-21` | P | Ignorar `.env` e `.env.*` (exceto `.env.example`), criar `.env.example` sem valor; teste/verificação de que `.env` não é rastreado |
| P1-6 | `resume` CLI sobrescreve config do manifest com defaults | `cortes/cli.py:80-94`, `324-333` | P | Só sobrescrever campos cujas flags foram passadas explicitamente; demais vêm de `manifest["config"]`; teste com manifest com BGM/modelo/volume customizados |
| P1-7 | Build não valida coerência de versão; versão hard-coded no HTML; fallback `v0.1` | `packaging/build_release.py:35-71`, `196-212`; `frontend/index.html:7,15`; `server.py:692` | P | `build_release --version X` falha se `cortes.__version__`/`launcher.__version__` != X; HTML com placeholder de versão preenchido no build (ou sem versão fixa); fallback do servidor usa `__version__`; teste no CI |
| P1-8 | Cobertura de testes insuficiente no pipeline de mídia e nas rotas mutantes | §3.3 (itens 1–8) | M | Suíte mínima adicionada (dry-run de `run_job`, `build_cut_command`, `timeparse`, rotas POST, `ensure_app` swap/rollback, `_serve_file` Range) rodando no CI; gate de `pytest -q` verde |

### P2 — médios

| ID | Achado | Evidência (arquivo:linha) | Esforço | Resultado esperado |
|---|---|---|---|---|
| P2-1 | `min_launcher_compatible` fail-open; `min_launcher = launcher_version` em todo release | `launcher/updater.py:296-303`; `packaging/build_release.py:208` | P | `min_launcher` ausente/inválido → incompatível (fail-closed); definir `min_launcher` explicitamente no build (só sobe quando o launcher precisa mudar); testes |
| P2-2 | Sem code-signing / verificação independente do exe | `.github/workflows/release.yml:79-87` | G | Exe assinado (Authenticode) ou, no mínimo, `SHA256SUMS` + assinatura destacada e instruções de verificação no README; alerta do SmartScreen documentado |
| P2-3 | `rmtree_safe` engole erros; limpeza de versões antigas pode falhar em silêncio e levar o rollback junto | `launcher/fsutil.py:276-285`; `launcher/updater.py:251-259`; `launcher/app.py:350-356`, `539-573` | P | Coletar/retornar falhas e logar; manter sempre a versão anterior até a nova subir com sucesso; teste com arquivo bloqueado (Windows) |
| P2-4 | `_find_file` ordena por profundidade/tamanho do caminho, não por versão/mtime | `launcher/engines.py:59-72` | P | Ordenar por versão semântica (ou mtime) com desempate estável; logar o caminho escolhido; teste com duas versões |
| P2-5 | Marcador `.ready` confiado sem re-verificação | `launcher/engines.py:140`, `235`, `315` | P | Gravar sha/tamanho no marcador e conferir (ou re-hash) na resolução; se divergir, reinstalar; teste com marker adulterado |
| P2-6 | Auto-update do yt-dlp a cada boot, sem pin/rollback | `launcher/engines.py:334-375` | M | Atualizar só quando o manifesto/engine_sources indicar versão diferente; manter a anterior para rollback; testes |
| P2-7 | `/api/thumbs` e `/api/ai-enrich` bloqueiam a thread do handler e concorrem com job/render | `server.py:814-854` | M | Rodar como job assíncrono (mesmo registro de `_jobs`, com 409 se ocupado) ou bloquear durante render; lock de manifest; testes |
| P2-8 | `/api/parse` síncrono e com chamada de rede (yt-dlp) | `server.py:744-759`; `cortes/pipeline/runner.py:157-170` | M | Medir/limitar tempo (timeout) ou mover o parse para job com polling; UI não congela; teste com `get_video_info` mockado |
| P2-9 | Fallback de manifest por `mtime` pega o mais recente de qualquer vídeo | `server.py:620-631` | P | Restringir ao layout do vídeo/job (ex.: pasta derivada da URL/`video_id`) ou remover o fallback; teste |
| P2-10 | Cache de UI (`[url, clip_id]`) não invalida thumbnail/copy; `copyCache` não é limpo ao apagar | `frontend/app.js:356-358`, `424-436` | P | Chave incluir `updated_at`/`sha` ou `cache-buster` na URL; limpar cache do clipe apagado; comportamento esperado descrito em teste/checklist |
| P2-11 | `thumb_base.png` escrito sem atomicidade | `cortes/media/thumbnails.py:380` | P | Escrever em `.tmp` + `os.replace` (como `write_text_atomic` em `392`); teste |
| P2-12 | Cliente Gemini sem retry/backoff para 429/5xx/timeout | `cortes/gemini/client.py:128+` | P | Retry exponencial com limite/jitter e respeito a `Retry-After`; testes com mock HTTP |
| P2-13 | `cmd_thumbs` usa início/fim `0.0` quando faltam em `metadata.json` | `cortes/cli.py:407-415` | P | Falhar com mensagem clara ou obter do manifest/clipe; nunca silenciosamente 0.0; teste |
| P2-14 | Encoding degradado (`?` no lugar de acentos) em mensagens, UI e README | `cortes/cli.py`, `cortes/media/thumbnails.py` (~31), `frontend/app.js`, `cortes/pipeline/runner.py`, `cortes/media/subtitles.py`, `cortes/media/speaker_crop.py`, `frontend/index.html`, `README.md`, `jobs/exemplo.queue.json`, `tests/test_server.py` | M | Strings corrigidas (ex.: `runner.py:222,510,534,556,586,588,629`; `cli.py:23`; `app.js:141`; `README.md:17`); teste de regressão simples (`letra?letra`) no CI |
| P2-15 | Runtime de ~323 MB com libs sem import direto (`jax`, `matplotlib`, `scipy`, `sounddevice`, `onnxruntime`) e `id` derivado do zip inteiro | `requirements-runtime.txt`; `update.json` v0.6.5; `packaging/build_runtime.py:226-243` | G | Auditoria da cadeia de deps e remoção/movimentação para extra opcional seguro; runtime menor e `id` estável; ganho de download e de HD (alinhado a `OTIMIZACOES_PENDENTES.md`) |
| P2-16 | CI: cache sem `build_runtime.py`, sem lint/audit/SBOM, `requirements-build.txt` com `>=` e instalação sem hash | `.github/workflows/release.yml:37`, `50`; `requirements-build.txt` | M | Cache key com `hashFiles('packaging/*.py')`; pins exatos (ou `pip-tools`/hashes); `ruff` + `pip-audit` (leves) no CI; testes verdes |
| P2-17 | `runner.py`: blocos mortos, `__import__` dinâmico, fallback 2-pass duplicando comando FFmpeg | `cortes/pipeline/runner.py:441-446`, `590-631`, `166`, `238`, `601` | M | Remover código morto; imports estáticos; extrair função única de burn-in; teste do fallback |
| P2-18 | `collect_app_files` empacota tudo de `cortes/` e `frontend/` | `packaging/build_release.py:35-71` | P | Allowlist (ou denylist explícita: `.env*`, `*.md`, `*.bak`, caches) + teste que falha se arquivo inesperado entrar no `app.zip` |
| P2-19 | Sem bandeja → processo headless em loop sem UI/aviso (`--no-tray` idem) | `launcher/app.py:919-927`, `894-909` | P | Fallback com notificação/log claro e abertura do navegador; ou encerrar com mensagem; teste do caminho sem tray |
| P2-20 | Duplicação de mp4 em `_publicar/` e fonte em `source/` sem limpeza | `cortes/pipeline/runner.py:54-79`, `118-132`; `OTIMIZACOES_PENDENTES.md` | M | Opção de hardlink/limpeza pós-job e remoção de temporários; medir espaço antes/depois; alinhado ao item 1 das otimizações |
| P2-21 | `cmd_batch` não aplica perfis/overrides do `run` | `cortes/cli.py` (`cmd_batch`) | P | Compartilhar a mesma montagem de `RenderConfig`/flags entre `run` e `batch`; teste de paridade |
| P2-22 | Teste acoplado ao texto de `frontend/app.js` | `tests/test_gemini_prompt.py` | P | Extrair regras do prompt para fonte única (módulo/arquivo gerado) e testar comportamento/dados, não o texto do JS |

### P3 — baixos (organização, robustez fina, documentação)

| ID | Achado | Evidência (arquivo:linha) | Esforço | Resultado esperado |
|---|---|---|---|---|
| P3-1 | `pick_free_port` TOCTOU (escolhe e libera a porta antes do bind) | `launcher/process.py:104-117` | P | Retry no bind em caso de colisão, ou `port=0` com leitura da porta real do servidor |
| P3-2 | Token de controle em `state.json` em claro | `launcher/app.py:336-338` | P | Restringir ACL do arquivo ao usuário atual; avaliar token por execução |
| P3-3 | `timeparse` aceita `a` como separador de intervalo | `cortes/utils/timeparse.py` | P | Revisar regra com casos reais e testes (evitar falso positivo) |
| P3-4 | Polling sem backoff em erro não-404 | `frontend/app.js:511-521` | P | Backoff exponencial e parada após N falhas com aviso |
| P3-5 | `restoreActiveJob` só restaura `status === 'running'` | `frontend/app.js:529` | P | Alinhar com o conjunto de estados do servidor (ou documentar que só existe `running`) |
| P3-6 | `requirements.txt` sem pin (`yt-dlp>=2024.08.06`) | `requirements.txt` | P | Alinhar com a versão do runtime (2026.12.12) ou explicitar política |
| P3-7 | `OTIMIZACOES_PENDENTES.md` desatualizado (`/health` já existe) | `OTIMIZACOES_PENDENTES.md`; `server.py:580` | P | Migrar para `PLANO.md` com o item resolvido marcado |
| P3-8 | Sem `PLANO.md`/`BRIEFING`/`ARQUITETURA`/`docs/qa` | `docs/` (só 2 JPEGs) | P | Aplicar skills do HD (Criador → arquitetura/plano; QA → plano de testes/laudo) antes da V1.0 |
| P3-9 | `__import__`, imports locais e estado global mutável | `runner.py:166,238,601`; `cli.py:439`; `config.py:100`; `speaker_crop.py:49`; `server.py:40-53`; `config.py` (`_HW_ENCODER_CACHE`); `subtitles.py` (cache de modelo) | P | Imports estáticos; injetar estado onde fizer sentido; sem regressão |
| P3-10 | Servidor antigo ocupado adia atualização sem avisar | `launcher/app.py:229-234` | P | Informar o usuário na UI/bandeja e tentar novamente ao fim do job |
| P3-11 | Sem `LICENSE` / `THIRD-PARTY` no repositório | raiz (8 arquivos versionados) | P | Adicionar licença do projeto e avisos de licenças de terceiros (ffmpeg GPL do gyan.dev, yt-dlp, runtime) |
| P3-12 | `state.json` sem schema versionado | `launcher/state.py` | P | Campo `schema` + migração explícita; teste de leitura de estado antigo |
| P3-13 | README com fluxo de release manual convivendo com CI por tag | `README.md`; `.github/workflows/release.yml:3-6` | P | Documentar um único fluxo oficial (tag → CI) e passos de verificação pós-release |

**Resumo do backlog:** P0 = 4, P1 = 8, P2 = 22, P3 = 13 (total 47 itens).

---

## 6. Definição de pronto sugerida para V1.0

Proposta para discussão com o Criador/QA (curta, verificável):

1. **Segurança**: P0-1 a P0-3 corrigidos e testados (POST autenticado/validado contra CSRF e DNS rebinding; atualização só HTTPS + assinada; `--finish-launcher-update` restrito e com hash validado); P1-1 e P1-2 corrigidos; `.env` ignorado.
2. **Release reproduzível e rastreável**: P0-4 resolvido — o commit da versão está no remoto, tag `vX.Y.Z` aponta para ele, o CI gera assets a partir da tag e `update.json`/`app.zip` publicados têm hash conferido; versões coerentes entre `cortes/__init__.py`, `launcher/__init__.py`, `frontend/index.html` e `--version` (P1-7); `min_launcher` fail-closed (P2-1).
3. **Confiabilidade do servidor**: jobs persistidos/reconciliados após restart (P1-4); `_serve_file` com streaming e `Range` (P1-3); `/api/parse`, `/api/thumbs` e `/api/ai-enrich` não prendem a UI nem concorrem com render (P2-7, P2-8); rotas mutantes cobertas por testes.
4. **Pipeline**: `run_job` coberto por testes (dry-run + skip/retry + cancel + manifest) e helpers de mídia testados (`build_cut_command`, `timeparse`, subtitles, framing, thumbnails) — P1-8; `resume` CLI preserva config (P1-6); encoding corrigido com teste de regressão (P2-14).
5. **Launcher/updater**: limpeza que reporta erro (P2-3); escolha de versão determinística (P2-4); engines verificadas (P2-5, P2-6); rollback de app/launcher comprovado em teste; falha de atualização visível ao usuário.
6. **Qualidade e processo**: `pytest -q` verde no CI; lint mínimo + audit das deps de build; `PLANO.md`, `docs/BRIEFING.md`, `docs/ARQUITETURA.md` e `docs/qa/PLANO-DE-TESTES.md` criados; laudo do QA **APROVADO** ou **APROVADO COM RESSALVAS** para a versão 1.0.0; `OTIMIZACOES_PENDENTES.md` migrado para o plano; `LICENSE`/terceiros documentados; backup 3-2-1 do repositório (Git remoto + cópia local no HD).
7. **Fora da V1.0 (pode ser 1.x)**: P2-2 (code-signing, esforço G), P2-15 (encolher runtime, esforço G), P3 e itens de conforto da UI — registrar no plano com prazo.

---

## Apêndice A — Evidências de comandos

- `python -m pytest -q` (raiz do projeto): `60 passed in 9.44s` (e `60 passed in 9.17s` na primeira execução).
- `git branch -vv --all`: `main 5243d43 [origin/main]`; `* sync/v0.6.5 117c927` (sem upstream); `origin/HEAD -> origin/main`.
- `git for-each-ref refs/tags`: `v0.6.0`…`v0.6.5` → `5243d43`; `v0.5b` → anotada `507c3da` (→ `5243d43`); `v0.4` → `0080ecd`; `v0.3` → `75b2d93` (→ `ea02392`).
- `git show v0.6.5:cortes/__init__.py`: `__version__ = "0.1.0"`; `git ls-tree -r --name-only v0.6.5` não lista `launcher/`, `packaging/`, `tests/`, `.github/`.
- `git ls-remote --tags origin`: mesmos sha dos itens `v0.6.0`…`v0.6.5` → `5243d43…`.
- API GitHub `repos/FelipePat/CortesTURBO/releases`: release `v0.6.5` existe; `update.json` baixado: `app.size 95974`, `runtime.size 338867783`, `launcher.size 18915327`, `engines.ffmpeg 9.1`.
- `app.zip` do release v0.6.5: 42 arquivos, 42/42 com sha256 igual aos arquivos do diretório local `sync/v0.6.5`; contém `cortes/__init__.py` (`0.6.5`), `cortes/bootstrap.py`, `cortes/gemini/client.py`; `server.py` com `/health` e `_is_allowed_origin`.
- Varredura de acentos: 0 `U+FFFD` nos fontes; ocorrências de `letra?letra`: `README.md` 80, `cortes/media/thumbnails.py` 31, `cortes/cli.py` 17, `frontend/app.js` 8, `cortes/pipeline/runner.py` 7, `cortes/media/subtitles.py` 3, `cortes/media/speaker_crop.py` 2, `frontend/index.html` 1, `tests/test_server.py` 1, `jobs/exemplo.queue.json` 1.
- `_is_allowed_origin` em `server.py`: definido em `56`; usado apenas em `130` (header de resposta) e `551` (preflight).
- Imports diretos (varredura em `cortes/`, `server.py`, `cortes/bootstrap.py`): `matplotlib` 0, `jax` 0, `sounddevice` 0, `onnxruntime` 0, `scipy` 0; `mediapipe` 2, `cv2` 5, `av` 2.
- Contagens de testes por arquivo: `test_fsutil.py` 17, `test_process_helpers.py` 8, `test_launcher_startup.py` 6, `test_server.py` 5, `test_engine_manager.py` 4, `test_engines_resolver.py` 4, `test_updater.py` 3, `test_build_runtime_helpers.py` 3, `test_paths.py` 3, `test_build_release.py` 2, `test_gemini_prompt.py` 2, `test_migrate.py` 2, `test_launcher_state.py` 1.
- Downloads de conferência feitos em `%TEMP%\cortes-review` (fora do projeto); nenhum arquivo do projeto foi alterado além deste relatório.

*Relatório gerado em modo revisão (read-only), 2026-12-24.*


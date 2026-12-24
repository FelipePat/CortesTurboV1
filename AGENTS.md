# AGENTS.md — CortesTURBO

Regras locais deste projeto para os agentes do OpenCode (Dril, Criador, Dev, QA e especialistas).

## Contexto

- **Projeto:** CortesTURBO (`cortes-turbo`)
- **Descrição:** ferramenta local para Windows que transforma um vídeo longo do YouTube (ou arquivo local) em cortes longos 16:9 e Shorts 9:16 com legendas karaokê, smart crop, BGM e thumbnails, a partir da resposta do "Ask Gemini". Servidor HTTP local (stdlib) + frontend estático + FFmpeg/yt-dlp + launcher/updater PyInstaller.
- **Template:** — (migrado do repositório GitHub `FelipePat/CortesTURBO`; base do workspace `Modelos/base`)
- **Versão de partida:** v0.6.5 → **alvo da V1.0:** v1.0.0
- **Estado do Git:** branch local `sync/v0.6.5` (commit base `117c927` + docs do laudo/revisão). `main`, `origin/main` e as tags públicas `v0.6.0`–`v0.6.5` ainda apontam para `5243d43` (v0.5b) — ver ACH-02 e `## Decisões pendentes` no `PLANO.md`. **Não fazer push, merge, tag ou release sem confirmação explícita do dono.**
- **Raiz do HD:** pasta que contém `.opencode/` e `PROJETOS.md` (pode ser `D:`, `E:` etc.). Nunca fixe letra de unidade; use caminhos relativos à raiz do projeto.

## Antes de trabalhar

1. Leia este arquivo, `PLANO.md`, `README.md`, `docs/BRIEFING.md` e `docs/ARQUITETURA.md`.
2. Leia o laudo mais recente em `docs/qa/` (baseline: `docs/qa/LAUDO-QA-2026-12-24.md`, veredito `REPROVADO`) e a revisão técnica `docs/REVISAO-TECNICA-2026-12-24.md`.
3. Confira `OTIMIZACOES_PENDENTES.md` (itens de Fase 3) e o estado do Git (`git status --short --branch`).

## Comandos do projeto

Todos a partir da raiz do projeto, no PowerShell (Windows, Python 3.12):

| Ação | Comando |
|---|---|
| Verificar dependências | `python -m cortes check` |
| Rodar servidor local | `python server.py` (sobe em `http://127.0.0.1:8000`; se a porta estiver ocupada, use `--port <outra>`) |
| Servidor isolado (teste manual) | `python server.py --data-dir "$env:TEMP\cortes-teste" --port 8011 --quiet` |
| Testar (suíte leve, offline) | `python -m pytest -q` |
| Teste específico | `python -m pytest -q tests/test_server.py` |
| Validar JS | `node --check frontend/app.js` |
| Parse dry-run (offline, fonte local) | `python -m cortes parse --source-file "<video.mp4>" --gemini jobs\resposta_gemini.exemplo.txt --out "$env:TEMP\parsed.json"` |
| Ajuda/CLI | `python -m cortes --help` (subcomandos `check`, `parse`, `run`, `batch`, `resume`, `thumbs`, `enrich`) |
| Testes pesados/online (condicionais, quando implementados) | `$env:CORTES_HEAVY_TESTS = "1"; python -m pytest -q -m heavy` |

> A suíte padrão (`python -m pytest -q`) deve rodar sem rede e sem `.venv` no HD; testes com FFmpeg local são condicionais e pulam com motivo explícito se `ffmpeg`/`ffprobe` faltarem. Nenhum teste grava em `Documentos\CortesTURBO` real — use `CORTES_DATA_DIR`, `--data-dir` ou `--output` apontando para diretório temporário.

### Render E2E curto isolado (PowerShell)

```powershell
$tmp = Join-Path $env:TEMP "cortes-e2e"; New-Item -ItemType Directory -Force $tmp | Out-Null
# fonte sintética de 6 s (854x480 + áudio)
ffmpeg -y -f lavfi -i "testsrc=size=854x480:rate=30" -f lavfi -i "sine=frequency=440" -t 6 -c:v libx264 -pix_fmt yuv420p -c:a aac "$tmp\fonte.mp4"
# gemini.txt com o bloco: "## Shorts (9:16)" / "- Título: Teste" / "  Tempo: 00:00 - 00:05"
$env:CORTES_DATA_DIR = "$tmp\data"
python -m cortes run --source-file "$tmp\fonte.mp4" --gemini "$tmp\gemini.txt" --only-shorts --short-crop center --no-thumbs --no-subs --no-bgm --output "$tmp\output"
```

### Build e release (Windows com `requirements-build.txt`)

Evite rodar no HD externo (gera `dist\`/`build\` pesados e baixa ~1 GB de pacotes); prefira CI ou máquina com espaço. Comandos completos no `README.md` (seção de build/release) e em `docs/ARQUITETURA.md`:

```powershell
python packaging\build_runtime.py --out-dir dist\runtime --cache-dir dist\cache
pyinstaller --noconfirm --clean --distpath dist\launcher --workpath build\launcher packaging\cortes_launcher.spec
python packaging\build_release.py --version 0.6.5 --min-launcher 0.6.5 --runtime-info dist\runtime\runtime-info.json --launcher-exe dist\launcher\CortesTURBO.exe --out-dir dist\release
```

> Atualize esta tabela quando a stack ou os comandos mudarem. Todos os comandos devem funcionar a partir da raiz do projeto, sem caminho absoluto.

## Regras locais

- Siga o `AGENTS.md` da raiz do HD (princípios gerais) e as regras abaixo.
- **Papéis:** **Criador** define briefing, arquitetura e critérios de aceite; **Dev** implementa e testa; **QA** homologa com evidências e não altera código-fonte; **Dril** cuida do índice, backup e handoff.
- Critérios de aceite (CA1–CA28 do `PLANO.md`) só ficam concluídos após laudo do QA (`APROVADO` ou `APROVADO COM RESSALVAS`). O Dev marca tarefas técnicas, não CAs finais.
- Mudou o escopo? Registre em `## Decisões` no `PLANO.md` e avise o usuário. Não altere `docs/qa/` da rodada v0.6.5 nem critérios já acordados sem registro.
- **Segredos:** `GEMINI_API_KEY` só no ambiente local; nunca versionar `.env`/`.env.*` nem chaves em docs, logs ou respostas. `.env.example` lista apenas nomes de variáveis, sem valores. `app.zip` não pode incluir `.env*`.
- **Segurança:** não enfraquecer as guardas do servidor (Origin/Host/Content-Type/token em rotas mutantes), o confinamento de caminhos, o HTTPS obrigatório do updater nem o alvo canônico do `--finish-launcher-update`. Não adicionar atalhos "unsafe" sem decisão registrada.
- **HD externo USB:** evite `.venv`, `node_modules`, `dist/`, `build/`, caches e mídias grandes permanentes dentro do projeto; use biblioteca padrão quando bastar; testes sempre em diretórios temporários.
- **Offline por padrão:** testes leves não acessam rede (mocks/fixtures/HTTP local); FFmpeg local é condicional; YouTube/Whisper/Gemini/build/`.exe`/navegador são validação pesada marcada e registrada em `docs/qa/VALIDACAO-V1.0.md`.
- **Encoding:** todo texto novo (código, UI, docs, mensagens) em UTF-8 com acentos corretos; não reintroduzir `?` no lugar de acentos (há teste de regressão `letra?letra`).
- **Versão:** manter coerência entre `cortes/__init__.py`, `launcher/__init__.py`, HTML/`/health` e tag; não fazer bump manual fora do fluxo de release acordado.
- **Git/release:** nunca apagar, mover em massa, reescrever histórico, mover tags públicas, fazer commit/push, criar tag ou publicar release sem confirmação explícita do dono (ver D1 no `PLANO.md`). O fluxo oficial é PR → `main` → CI verde → tag `vX.Y.Z` no commit de `main` → workflow.
- **Dados do usuário:** `Documentos\CortesTURBO\` nunca é apagado por update/importação; preservar `output`, `jobs`, `assets`; `resume` preserva a config do manifest.
- Nomes de arquivos e pastas novos: minúsculos, sem acento, separados por hífen.
- Documentos de governança vivem na raiz (`PLANO.md`, `AGENTS.md`) e em `docs/` (`BRIEFING.md`, `ARQUITETURA.md`, `qa/`); relatórios de QA não são editados por Dev/Criador.

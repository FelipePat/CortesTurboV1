# Briefing — CortesTURBO

- **Projeto:** `cortes-turbo`
- **Criado em:** 2026-12-24
- **Atualizado em:** 2026-12-24
- **Template:** — (migrado do repositório GitHub `FelipePat/CortesTURBO`; base do workspace `Modelos/base`)
- **Versão de partida:** v0.6.5 (branch local `sync/v0.6.5`, commit base `117c927` + commit de docs com laudo/revisão)
- **Versão alvo:** v1.0.0

> Preenchido pelo **Criador** a partir do diagnóstico já concluído por QA (`docs/qa/LAUDO-QA-2026-12-24.md`, `docs/qa/PLANO-DE-TESTES.md`) e Dev (`docs/REVISAO-TECNICA-2026-12-24.md`), do `README.md` v0.6.5, do `OTIMIZACOES_PENDENTES.md` e do código. O que depende de confirmação do dono está em **Premissas** e em **Decisões pendentes** no `PLANO.md`.

## 1. Problema / oportunidade

O CortesTURBO já resolve o fluxo diário de transformar um vídeo longo do YouTube em cortes (longos 16:9 e Shorts 9:16, com legendas karaokê, smart crop, BGM e thumbnails), mas hoje passa uma impressão "amadora" e tem riscos concretos:

- o servidor local aceita POSTs cross-origin capazes de apagar cortes e encerrar o processo (CSRF, P0 — ACH-01);
- o código da v0.6.5 só existe em branch local e as tags públicas `v0.6.0`–`v0.6.5` apontam para o commit antigo da v0.5b (P1 — ACH-02);
- a suíte de 60 testes não cobre o pipeline de render nem as rotas mutantes;
- o `parse`/"Validar cortes" pode travar a UI por chamada de rede do yt-dlp (timeout 180 s no servidor × 15 s no frontend);
- job ativo vive só em memória (reinício perde o acompanhamento), `_serve_file` carrega o vídeo inteiro na RAM sem `Range`, e faltam documentos de governança (briefing, arquitetura, plano, `AGENTS.md`).

A oportunidade da V1.0 é fechar essas lacunas **sem mudar o produto que o dono já usa**: mesma stack, mesmas telas e mesmo fluxo (Gemini → colar resposta → validar → processar), agora confiável, seguro, testado e com release reproduzível e rastreável.

## 2. Público-alvo

O próprio dono (uso pessoal, individual, diário), no Windows, gerando cortes para YouTube (longos 16:9 e Shorts 9:16). O desenvolvimento e a manutenção acontecem no HD externo `iamDr1l`; o uso diário roda com dados em `Documentos\CortesTURBO\` e programa/runtime em `%LOCALAPPDATA%\CortesTURBO\`.

## 3. Proposta de valor

Continuar usando a mesma ferramenta de cortes todos os dias, agora com a confiança de que ela não perde dados nem é derrubada por uma aba aberta, que render/cancelamento/retomada se comportam de forma previsível e que cada atualização publicada é rastreável até o commit e os artefatos verificados.

## 4. Escopo da V1.0 / entregáveis

- [ ] **Servidor local seguro:** validação de `Origin`/`Host`/`Content-Type` e token de controle em todas as rotas mutantes (CSRF/DNS rebinding fechados), `shutdown` nunca anônimo, headers de segurança, CORS só loopback, limites de corpo e streaming com `Range` nos arquivos.
- [ ] **Jobs confiáveis:** fila única, cancelamento/retomada/`skip`/`retry_failed` com manifest consistente, persistência do job em disco reconciliada após reinício e limpeza de temporários órfãos; operações pós-job (`thumbs`, `ai-enrich`, `youtube-copy`) enfileiradas ou bloqueadas quando há job ativo.
- [ ] **Fluxo diário perfeito:** parse/validar sem travar a UI; render de long 16:9 e Short 9:16 (fonte local ou YouTube); BGM e thumbnails; legendas karaokê e smart crop com dependências documentadas, avisos explícitos quando faltarem e validação real registrada; progresso intra-clipe e ETA contínuos.
- [ ] **Updater e launcher seguros:** atualização somente HTTPS + hosts permitidos + SHA-256/tamanho + limite de resposta; `--finish-launcher-update` restrito ao alvo canônico e com hash conferido; rollback, instância única, PID de órfão validado, engines determinísticas; assinatura do manifesto (Ed25519) condicionada ao dono.
- [ ] **Release rastreável:** versão coerente entre código, HTML, `/health` e `--version`; CI em `push`/`pull_request`; release somente por tag `vX.Y.Z` validada contra versão e ancestralidade em `main`; `app.zip` determinístico e sem `.env`/docs/testes; `update.json` + `SHA256SUMS` conferidos.
- [ ] **Higiene e governança:** `.env`/`.env.*` no `.gitignore`, `.env.example` sem valores, `app.zip` sem `.env`; `README.md` correto para PowerShell; `PLANO.md`, `docs/BRIEFING.md`, `docs/ARQUITETURA.md`, `AGENTS.md`; plano de testes/laudo da V1.0; `LICENSE`/documentação de terceiros conforme decisão do dono.
- [ ] **Testes e validação real:** suíte leve offline cobrindo pipeline, mídia, parser, servidor, launcher/updater e build; testes pesados/online marcados e condicionais; validação em ambiente real (YouTube, Whisper, smart crop, `.exe`/updater, build, UI em navegador) registrada em `docs/qa/VALIDACAO-V1.0.md`.
- [ ] **Otimizações de uso diário (`OTIMIZACOES_PENDENTES.md`):** presets de qualidade/leveza, nomes de arquivo com título, limpeza de temporários/source opcional, tamanho no manifest/UI e progresso intra-FFmpeg.
- [ ] **Homologação QA da v1.0.0:** laudo final `APROVADO` ou `APROVADO COM RESSALVAS` e release `v1.0.0` publicada conforme decisão do dono.

## 5. Fora de escopo

- Novas funcionalidades de produto: detecção automática de highlights (sem colar resposta do Gemini), upload automático para YouTube/TikTok, diarização real de locutor, redesenho visual da UI, contas/múltiplos usuários, sincronização em nuvem, banco de dados.
- Migração de stack (não trocar Python/stdlib HTTP, frontend estático, FFmpeg/yt-dlp, PyInstaller).
- APIs pagas no pipeline (o enriquecimento opcional via Gemini API continua opcional e fora do caminho principal).
- Suporte a macOS/Linux no launcher/updater empacotado (o núcleo Python continua portável, mas o foco é Windows).
- Enxugamento do runtime (~323 MB) e remoção de libs pesadas como projeto da V1.0 — fica para 1.x, salvo decisão contrária do dono.
- Code-signing Authenticode do `.exe` e assinatura Ed25519 do manifesto — condicionados às Decisões pendentes D2/D3; se não aprovados, ficam para 1.x.
- Alterar os documentos da rodada de QA da v0.6.5 (`docs/qa/LAUDO-QA-2026-12-24.md`, `docs/qa/PLANO-DE-TESTES.md`); a V1.0 terá nova rodada e novos arquivos.

## 6. Métricas de sucesso

- Todos os critérios de aceite (CA1–CA28 do `PLANO.md`) homologados pelo QA com evidência; nenhum achado P0/P1 aberto.
- Fluxo diário completo sem contorno manual: colar resposta do Gemini → Validar cortes (responde rápido, mesmo offline com fonte local) → Processar → acompanhar progresso → obter long/short em `_publicar\` com thumbnail/prompt.
- `python -m pytest -q` verde e offline na suíte leve; testes pesados/online marcados e registrados; cobertura nova dos módulos hoje sem teste (runner, mídia, parser, CLI, rotas mutantes, `ensure_app`).
- Atualização/rollback e `.exe` funcionando com evidência real; release `v1.0.0` com tag apontando para commit em `main` e assets cujos hashes conferem com o build.
- Nenhum segredo versionado; `.env` ignorado e fora do `app.zip`; documentação executável em PowerShell.
- Tempo de resposta do parse/validação sem URL externa ≤ 10 s; render sintético de 6 s (short e long) conclui com `done` e `ffprobe` coerente; `Range` devolve `206` com seek no player.

## 7. Riscos e perguntas em aberto

- **Ação do dono no remoto (D1):** sem push/merge em `main` e correção das tags, a rastreabilidade (CA25) não pode ser homologada; o workflow de release pode reconstruir código antigo.
- **Dependências pesadas (D4):** `mediapipe`/OpenCV/Whisper são pesados; no ambiente de homologação o `mediapipe` estava ausente e o `cv2` sem haarcascade (só fallback central verificado). Sem detector real, o smart crop "com tracking" não é comprovado.
- **Validação real depende de rede e binários:** download real do YouTube (yt-dlp muda com frequência), modelo Whisper, Gemini API, build PyInstaller/runtime (~1 GB de pacotes) e execução do `.exe`/updater contra o GitHub não foram verificados na rodada v0.6.5.
- **Assinatura/code-signing (D2/D3):** HTTPS + SHA-256 protege contra corrupção e HTTP, mas não contra comprometimento do repositório/conta; Authenticode evita alerta do SmartScreen, mas exige certificado pago.
- **HD externo USB:** não criar `.venv`/`node_modules`/builds pesados permanentes no projeto; testes pesados e builds rodam em CI ou máquina com espaço, com evidência registrada.
- **Scope creep:** a V1.0 é confiabilidade; features novas e "encolher runtime" competem com o prazo e ficam para 1.x.
- **Encoding:** fontes e README atuais têm `?` no lugar de acentos (FUN-3); a correção é ampla e precisa de teste de regressão para não voltar.

## 8. Restrições

- Windows + PowerShell; Python 3.12; FFmpeg/ffprobe, yt-dlp, faster-whisper/OpenCV/mediapipe e PyInstaller conforme ambiente; raiz do HD pode mudar de letra (nunca fixar `D:`).
- HD externo USB (~111 GB): guardar código/docs/configuração; evitar `.venv`, `node_modules`, caches, builds e mídias grandes permanentes/versionados; preferir biblioteca padrão.
- Testes leves devem rodar sem rede, com mocks/fixtures/FFmpeg local quando disponível; testes pesados/online condicionais e marcados.
- Sem segredos em Git, docs ou respostas; `GEMINI_API_KEY` só em ambiente local; `.env` ignorado e `.env.example` só com nomes.
- Push, merge, tags e releases no GitHub dependem de confirmação explícita do dono; nunca reescrever histórico/tags públicas sem autorização.
- Não alterar `docs/qa/` da rodada v0.6.5 nem critérios já acordados sem registro em `## Decisões` no `PLANO.md`.

## 9. Premissas a validar

- **Premissa:** o uso é pessoal, individual e com um único job ativo por vez (a fila global única é suficiente).
- **Premissa:** o fluxo de entrada continua sendo o texto do "Ask Gemini" colado na UI/CLI (sem detecção automática de cortes) e o enriquecimento por Gemini API é opcional.
- **Premissa:** os dados do usuário continuam em `Documentos\CortesTURBO\` (`output`, `jobs`, `assets`), com override por `CORTES_DATA_DIR`/`--data-dir`; o programa/runtime em `%LOCALAPPDATA%\CortesTURBO\`.
- **Premissa:** a stack atual é mantida; o trabalho da V1.0 é endurecer, testar, documentar e rastrear, sem reescrita.
- **Premissa:** o dono aceita que itens de otimização de espaço (`OTIMIZACOES_PENDENTES.md`) entrem na Fase 3, mas reduzir o runtime e assinatura Authenticode fiquem para 1.x salvo decisão contrária.
- **Premissa:** o dono fornecerá/confirmará um ambiente Windows com rede, FFmpeg, modelo Whisper e (se possível) `mediapipe` para a validação real da Fase 4, e autorizará o push/merge/tag no repositório `FelipePat/CortesTURBO`.
- **Premissa:** os CAs que dependem de rede/ambiente real serão verificados com evidência registrada; o que não puder ser executado fica explicitamente como limitação no laudo, sem ser declarado "aprovado por inferência".
- **Premissa:** a licença do projeto e os avisos de terceiros (FFmpeg GPL do gyan.dev, yt-dlp, runtime/modelos) serão definidos pelo dono antes da publicação da V1.0.

# CortesTURBO (v0.6.5)

Ferramenta local (Windows + Python + FFmpeg) para transformar um v?deo longo do YouTube em:
- **Cortes longos (16:9)** com qualidade alta e propor??o original preservada
- **Shorts (9:16, 1080x1920)** com crop central/autom?tico (smart crop)
- **Legendas karaok?** (opcional, Whisper local)
- **Thumbnail + prompt** por corte (pronto para usar no Gemini)

> Tudo roda no seu PC. Sem API paga no pipeline.

![Tela do CortesTURBO v0.5b](docs/tela-topo-v0.5b.jpg)

![Tela completa do CortesTURBO v0.5b](docs/tela-completa-v0.5b.jpg)

---

## O que h? de novo na v0.5b


- Corre??o do **smart crop** nos Shorts (express?o do FFmpeg escapada e simplificada) ? resolve falha de renderiza??o dos shorts.
- Modo `fast` n?o usa `copy` em shorts (preserva 9:16).
- `bgm=off/none/false/0` agora desativa BGM corretamente (CLI/UI).
- Vers?o marcada como **v0.5b** (refer?ncia para rollback).

---

## O que há de novo na v0.6.5
- **Prompt do Ask Gemini melhorado:** texto em PT-BR corrigido (sem acentos corrompidos), regras fortes de título (45–75 caracteres, específico, curioso e honesto) e de descrição/contexto (2–4 frases prontas para publicação), mantendo o formato que o app interpreta.

## O que há de novo na v0.6.4
- **Correcao v0.6.4:** restaura o botão "Ver thumbnail" nos resultados, abrindo o frame capturado do vídeo (`thumb_base.png`).

## O que há de novo na v0.6.3
- **Correcao v0.6.3:** restaura `loadFiles()` no frontend e corrige o erro "loadFiles is not defined".

## O que há de novo na v0.6.2
- **Correcao v0.6.2:** a interface retoma automaticamente o job em execucao ao recarregar/abrir a pagina, mostra o progresso e o botao Cancelar job; resposta 409 de job ativo tambem reconecta ao job existente.

- **Correcao v0.6.1:** corrige erro de JavaScript "eta is not defined" na tela de progresso (ETA/Decorrido).
- **Executável pessoal `CortesTURBO.exe`** (lançador leve) para Windows: baixa e prepara os motores na primeira abertura e se atualiza sozinho pelos releases estáveis do GitHub.
- Runtime Python relocável + `faster-whisper`/`ctranslate2`/PyAV/OpenCV/MediaPipe, FFmpeg/ffprobe, yt-dlp e modelo Whisper `small` pré-baixados em pastas gerenciadas.
- **Dados do usuário** separados do programa em `Documentos\CortesTURBO` (`output`, `jobs`, `assets`), com importação opcional dos dados antigos do repositório sem apagar os originais.
- Job ativo nunca é interrompido por atualização; falha ao atualizar o app faz rollback; sem internet o app usa a última instalação válida.
- Instância única: abrir o `.exe` de novo com o app aberto apenas abre a interface existente.
- Perfis de render (`quality`, `balanced`, `turbo`) e `--auto-hw` para escolher encoder de hardware disponível.

---

## Executável pronto (uso pessoal, Windows)

1. Baixe `CortesTURBO.exe` no release estável mais recente em **Releases** do GitHub e dê duplo clique.
2. Na primeira execução o `.exe` se copia para `%LOCALAPPDATA%\CortesTURBO\CortesTURBO.exe` e baixa o necessário (Python relocável, FFmpeg/ffprobe, yt-dlp, bibliotecas locais e modelo Whisper `small`). É preciso internet apenas nessa primeira preparação; acompanhe o progresso na janela inicial e depois use o ícone da bandeja.
3. A interface abre automaticamente em `http://127.0.0.1:8000` (ou próxima porta livre). Para encerrar de verdade, use **Sair** no menu do ícone da bandeja.

### Onde ficam os arquivos

- **Dados e resultados (seus arquivos):** `Documentos\CortesTURBO\`
  - `output\` — renders, clipes, thumbnails, manifests e exports.
  - `jobs\` — prompts/respostas do Gemini e filas locais.
  - `assets\musicas\` — músicas de fundo (BGM) locais.
- **Programa, runtime e motores:** `%LOCALAPPDATA%\CortesTURBO\`
  - `app\<versão>` — pacote do app daquela versão.
  - `runtime\<id>` — Python relocável com as dependências locais.
  - `engines\ffmpeg\...`, `engines\yt-dlp\...` — binários gerenciados.
  - `models\whisper\` — modelos baixados pelo Whisper (`small` na primeira abertura; `medium` sob demanda).
  - `state\state.json`, `logs\launcher.log` e `logs\server.log` — estado e diagnóstico.

Atualizações e a importação nunca apagam `Documentos\CortesTURBO` (nem os dados antigos do repositório). Para trazer dados de uma instalação antiga do repositório sem remover os originais:

```powershell
"%LOCALAPPDATA%\CortesTURBO\CortesTURBO.exe" --import-data-from "C:\caminho\para\cortesgamerturbo"
```

Também é possível importar definindo `CORTES_IMPORT_DATA_FROM`; arquivos já existentes no destino são preservados (ignorados, nunca sobrescritos). A importação copia apenas `output\`, `jobs\` e `assets\` e mantém a origem intacta.

### Atualização automática e modo offline

- A cada abertura o lançador consulta `https://github.com/FelipePat/CortesTURBO/releases/latest/download/update.json` e aceita somente releases estáveis `vX.Y.Z` (nunca `main`, beta ou prerelease).
- O lançador, o pacote do app, o runtime e os motores têm SHA-256/tamanho conferidos; downloads usam `.part` com retomada.
- O yt-dlp é atualizado independentemente pelo release mais recente do projeto `yt-dlp/yt-dlp` (com `SHA2-256SUMS`); se falhar, a versão já instalada é mantida.
- **Nunca atualiza com job ativo:** se o servidor atual estiver processando, o lançador apenas abre a interface existente. Se a nova versão do app ou o servidor falhar, o app volta para a versão anterior.
- **Sem internet:** se já houver instalação válida, o app abre usando a última versão boa; só a primeira instalação exige conexão.
- Opções de diagnóstico: `--no-update`, `--no-ytdlp-update`, `--no-browser`, `--no-ui`, `--no-tray`, `--manifest-url <url>`, `--verbose`.

### Gerar build e publicar release (desenvolvimento)

Requisitos: Windows, Python 3.12 e Git.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-build.txt

# 1) Gera runtime Python relocável + dependências (primeira vez baixa ~1 GB de pacotes)
python packaging\build_runtime.py --out-dir dist\runtime --cache-dir dist\cache

# 2) Empacota o lançador em um .exe (onefile, sem console)
pyinstaller --noconfirm --clean --distpath dist\launcher --workpath build\launcher packaging\cortes_launcher.spec

# 3) Monta app.zip, CortesTURBO.exe, runtime-<id>.zip e update.json
python packaging\build_release.py --version 0.6.5 --runtime-info dist\runtime\runtime-info.json --launcher-exe dist\launcher\CortesTURBO.exe --out-dir dist\release
```

Os arquivos gerados em `dist\release` (`CortesTURBO.exe`, `app.zip`, `runtime-<id>.zip` e `update.json`) são publicados como assets de um release estável. O workflow `.github/workflows/release.yml` faz isso automaticamente ao enviar uma tag no formato `vX.Y.Z`:

```powershell
git tag v0.6.5
git push origin v0.6.5
```

O workflow roda os testes (`python -m pytest -q`), usa cache do runtime por hash de `requirements-runtime.txt` + `packaging/engine_sources.json`, publica o release como estável (não draft/prerelease) e valida a tag com regex `^v\d+\.\d+\.\d+$`. Fontes fixadas (URLs, SHA-256 e tamanhos) ficam em `packaging\engine_sources.json`; dependências do runtime em `requirements-runtime.txt` e ferramentas de build/teste em `requirements-build.txt`.

---

## 1) Pr?-requisitos (Windows)

Instale e deixe no PATH:
- **Python 3.11+**
- **FFmpeg** (inclui `ffmpeg` e `ffprobe`)
- **yt-dlp** (pode ser instalado via `pip` no venv)

Verifica??o r?pida (PowerShell):
```powershell
python --version
ffmpeg -version
ffprobe -version
yt-dlp --version
```

---

## 2) Instala??o

```powershell
git clone https://github.com/FelipePat/CortesTURBO.git
cd CortesTURBO

python -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -r requirements.txt

python -m cortes check
```

O comando `check` mostra se `ffmpeg`, `ffprobe` e `yt-dlp` foram encontrados.

---

## 3) Como usar (passo a passo) ? UI local

### Passo A ? Abrir o programa

```powershell
cd C:\Users\SEU_USUARIO\cortesgamerturbo
.\.venv\Scripts\Activate.ps1
python server.py
```

Abra no navegador: **http://127.0.0.1:8000**

> Deixe o terminal do `python server.py` aberto enquanto estiver processando. Fechar o terminal interrompe o job.

### Passo B ? Gerar os cortes no Gemini

1. Na se??o **01 NOVO CORTE**, clique em **Copiar prompt**.
2. Cole o prompt no **Ask Gemini** do v?deo no YouTube.
3. Copie a resposta do Gemini.
4. Cole a resposta no campo **Prompt / Resposta do Gemini**.

### Passo C ? Configurar e validar

1. Cole a **URL do YouTube** (ou informe um arquivo local).
2. Ajuste as op??es (se??o **02 OP??ES**).
3. Clique em **Validar cortes** para conferir a fila.
4. Clique em **Processar cortes** para iniciar.

### Passo D ? Acompanhar e baixar

- Acompanhe na se??o **03 FILA / PROGRESSO**.
- Os resultados aparecem na se??o **04 RESULTADO** (assistir, baixar MP4, copiar prompt da thumbnail, abrir pasta, apagar).
- Arquivos finais para publicar ficam em: `output\<video>\_publicar\short\` e `output\<video>\_publicar\long\`.

---

## 4) Manual da interface (cada bot?o/?cone)

### Topo
- **DEPEND?NCIAS (ffmpeg / ffprobe / yt-dlp)**: mostra se cada ferramenta est? instalada (`OK` ou `FALTA`).
- **Verificar conex?o**: testa novamente as depend?ncias no seu PC.

### 01 ? NOVO CORTE
- **URL do YouTube**: link do v?deo (watch/shorts/youtu.be). Pode ficar vazio se usar arquivo local.
- **Arquivo local (opcional)**: caminho completo de um v?deo no seu PC (ex.: `C:\Videos\video.mp4`). Use quando n?o quiser baixar do YouTube.
- **Copiar prompt**: copia o prompt pronto para colar no Ask Gemini do YouTube.
- **Restaurar prompt**: volta o prompt padr?o no campo de texto.
- **Prompt / Resposta do Gemini** *(obrigat?rio)*: cole aqui a resposta do Gemini com os cortes.

### 02 ? OP??ES
- **Gerar**:
  - `Todos`: gera longs + shorts.
  - `S? longs`: gera apenas cortes 16:9.
  - `S? shorts`: gera apenas cortes 9:16.
- **Modo de corte**:
  - `accurate`: mais preciso (re-encode). Recomendado.
  - `fast`: mais r?pido (copy quando poss?vel). *Para shorts, o corte visual 9:16 sempre ? renderizado.*
- **Margem antes (s)**: segundos extras antes do in?cio do corte (padr?o 1.5).
- **Margem depois (s)**: segundos extras depois do fim do corte (padr?o 2.5).
- **Crop do Short**: enquadramento do 9:16.
  - `center`: centralizado.
  - `left` / `right`: desloca o corte.
  - `custom`: usa a posi??o X.
  - `smart`: enquadramento inteligente (tenta acompanhar o rosto/falante).
- **Posi??o X (custom)**: posi??o horizontal do crop (0 = esquerda, 1000 = direita; usado no modo `custom`).
- **M?sica de fundo (BGM)**:
  - `Desligado`: sem m?sica.
  - `random`: escolhe uma m?sica da pasta `assets/musicas/`.
  - `Nome do arquivo`: usa o arquivo informado.
- **Arquivo em assets/musicas/**: nome do arquivo de m?sica (quando BGM = Nome do arquivo).
- **Smart crop**: liga o enquadramento inteligente nos shorts (acompanha rosto/falante quando detectado).
- **Legendas karaok?**: gera legenda autom?tica local (Whisper/faster-whisper) e queima no short.
- **Modelo de legenda**: `auto`, `small` ou `medium` (maior = mais pesado/lento, pode ficar melhor).

### Bot?es de a??o (barra inferior da se??o 02)
- **Cancelar job**: cancela o processamento em andamento.
- **Validar cortes**: faz o parse (n?o renderiza) e mostra a fila para confer?ncia.
- **Processar cortes**: inicia o processamento (download/fonte + render + thumbnails).

### 03 ? FILA / PROGRESSO
- **Tabela da fila**: t?tulo, in?cio/fim, dura??o, tipo e status de cada corte.
- **Barra de progresso**: progresso geral do job.
- **Retomar job**: continua um job anterior (usa o manifest do job atual).
- **Regerar thumbnails**: refaz thumbnails/prompts dos clipes j? renderizados.

### 04 ? RESULTADO
Para cada corte pronto:
- **Player de v?deo**: pr?via do clipe.
- **Baixar MP4**: baixa o arquivo do corte.
- **Ver thumbnail**: abre a thumbnail gerada.
- **Copiar prompt**: copia o prompt da thumbnail.
- **Copiar caminho**: copia o caminho do arquivo no disco.
- **Abrir pasta**: abre a pasta no Explorer.
- **Apagar**: remove os arquivos do corte do disco (com confirma??o).

### 05 ? LOTE
- ?rea reservada para processamento em lote (`queue.json`) ? **em breve** na UI.

---

## 5) Como usar (CLI / PowerShell)

### Checar depend?ncias
```powershell
python -m cortes check
```

### Validar o parse (dry-run, sem render)
```powershell
python -m cortes parse --url "https://www.youtube.com/watch?v=VIDEO_ID" --gemini ".\jobs\meu_video.txt"
```

### Processar (renderizar)
```powershell
python -m cortes run --url "https://www.youtube.com/watch?v=VIDEO_ID" --gemini ".\jobs\meu_video.txt"
```

### S? shorts (com smart crop)
```powershell
python -m cortes run --url "https://www.youtube.com/watch?v=VIDEO_ID" --gemini ".\jobs\meu_video.txt" --only-shorts --short-crop smart
```

### S? shorts com legenda karaok?
```powershell
python -m cortes run --url "https://www.youtube.com/watch?v=VIDEO_ID" --gemini ".\jobs\meu_video.txt" --only-shorts --smart-crop --subs --subs-model auto
```

### Shorts com layout split (1.x)

Split layout (opcional) mostra o video na metade de cima (1080x960) e conteudo na metade de baixo (1080x960) em um canvas 9:16 (1080x1920).

- `--short-layout fill` (padrao): comportamento atual, tela cheia.
- `--short-layout split_top`: ativa layout dividido.
- `--short-layout-bottom blur|broll|title|solid` (padrao: `blur`).
- `--broll-dir`: pasta de b-roll (default `assets/broll`, relativa a `DATA_DIR`; extensoes: `.mp4/.mov/.mkv/.webm/.m4v`). No modo `broll`, um video e escolhido de forma deterministica e repetido em loop; o audio do b-roll e descartado.
- `--short-title`: texto do rodape no modo `title` (vazio usa o titulo do corte).
- `--short-bottom-color`: cor do fundo inferior (`black` ou `#RRGGBB`) nos modos `solid`/`title`.

Exemplos:

```powershell
# Split com fundo blur (padrao do split)
python -m cortes run --url "https://www.youtube.com/watch?v=SEU_VIDEO" --gemini .\jobs\resposta_gemini.txt --only-shorts --short-layout split_top

# Split com b-roll (coloque videos em Documentos\CortesTURBO\assets\broll)
python -m cortes run --url "https://www.youtube.com/watch?v=SEU_VIDEO" --gemini .\jobs\resposta_gemini.txt --only-shorts --short-layout split_top --short-layout-bottom broll --broll-dir assets\broll

# Split com titulo
python -m cortes run --url "https://www.youtube.com/watch?v=SEU_VIDEO" --gemini .\jobs\resposta_gemini.txt --only-shorts --short-layout split_top --short-layout-bottom title --short-title "MINHA FRASE"
```

Limitacoes: o b-roll e local e de responsabilidade do usuario (direitos/licenca). No modo API, `broll_dir` e restrito a pasta de dados do CortesTURBO por seguranca.

### Usar v?deo local (sem baixar)
```powershell
python -m cortes run --source-file "C:\Videos\meu-video.mp4" --gemini ".\jobs\meu_video.txt" --only-shorts --dry-run
```

> **Limpeza da fonte (padrão):** após concluir os cortes com sucesso, o CortesTURBO apaga o vídeo bruto baixado em output/<job>/source/ para economizar espaço. Isso **não** acontece em dry-run, em cancelamento/falha (para permitir retomar) e **nunca** apaga arquivo local informado por --source-file. Para manter a fonte baixada, use --no-delete-source.

### Retomar um job interrompido
```powershell
python -m cortes resume --manifest "output\<pasta_do_job>\manifest.json"
```

### Regerar thumbnails
```powershell
python -m cortes thumbs --manifest "output\<pasta_do_job>\manifest.json"
```

### Gerar copy YouTube (título + descrição) com Gemini API para um job existente
```powershell
python -m cortes enrich --manifest "output\<pasta_do_job>\manifest.json"
```
- Gera/atualiza título e descrição em `metadata.json` (`youtube`, `youtube_title`, `youtube_description`) e o resumo em `manifest.json`.
- A criação de thumbnails continua **manual**: cada corte mantém `thumb_base.png` + `thumb_prompt.txt` (copie o prompt no Gemini com a imagem anexada, ou use `python -m cortes thumbs` para regerar os arquivos base).
- Requer `GEMINI_API_KEY` no ambiente (ou nas variáveis de usuário do Windows).
- Modelos configuráveis: `--text-model`, `--text-fallbacks` ou variáveis `GEMINI_MODEL`/`GEMINI_TEXT_MODEL`/`GEMINI_FALLBACK_MODELS`/`GEMINI_TEXT_FALLBACK_MODELS`. Se um modelo falhar (nome/quota), tenta os fallbacks e registra o erro em `metadata.json`/`manifest.json`.
- Opções úteis: `--only L001,S002`, `--no-copy`, `--reuse-copy`.

---

## 6) Formato do texto do Gemini

O parser aceita formatos flex?veis (timestamps `MM:SS` ou `HH:MM:SS`, `-` ou `at?`, campos como `T?tulo/Gancho/Hook/Contexto`).

Exemplo:
```txt
## Cortes longos (16:9)
1. T?tulo: O bug que derrubou o servidor
   Tempo: 00:03:12 - 00:05:45
   Gancho: Um deploy parecia normal, at? tudo apagar.
   Contexto: Explica a causa raiz e o impacto.

## Shorts (9:16)
- T?tulo: O momento exato da falha
  Tempo: 03:58 - 04:25
  Hook: O segundo em que tudo quebrou.
```

---

## 7) Estrutura de sa?da

```text
output/
  <video_id>_<slug>/
    source/                  # v?deo baixado (quando aplic?vel)
    input/
      gemini_raw.txt
      parsed_clips.json
    long/
    shorts/
    _publicar/
      long/
      short/
    logs/
    exports/
      summary.csv
    manifest.json
```

Cada corte tamb?m gera `metadata.json`, `thumb_base.png` e `thumb_prompt.txt`.

---

## 8) Dicas e solu??o de problemas

- **O job ?s? fez 2 cortes? / parou no meio**: normalmente o terminal/servidor foi fechado ou o job foi cancelado. Use `resume` com o `manifest.json` do job.
- **Short falhou com smart crop**: na v0.5b isso foi corrigido. Atualize o c?digo e rode `resume --retry-failed`.
- **Sem BGM**: use `--no-bgm` (CLI) ou deixe BGM em `Desligado`.
- **Legenda n?o gerada**: verifique se `faster-whisper` est? instalado no venv e se o modelo consegue ser baixado na primeira execu??o.
- **Depend?ncia faltando**: rode `python -m cortes check` e instale o item marcado como `FALTA`.

---

## 9) Vers?o / rollback

- Vers?o atual: **v0.6.5**
- Releases estáveis usam tags `vX.Y.Z` (ex.: `v0.6.5`); tags antigas como `v0.5b` são apenas histórico. Para publicar a versão atual pelo workflow:
  ```powershell
  git tag v0.6.5
  git push origin v0.6.5
  ```
- O canal de atualização do executável ignora tags fora de `vX.Y.Z`, então rollback manual no GitHub deve usar um release estável anterior (ou baixar o `.exe` de um release estável anterior).

---

## Limita??es (MVP)

- Heur?sticas simples (sem detec??o autom?tica de highlights).
- Sem upload autom?tico para YouTube/TikTok.
- Sem diariza??o real de locutor (smart crop usa detec??o visual de rosto/falante).

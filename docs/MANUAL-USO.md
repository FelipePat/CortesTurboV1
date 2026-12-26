# Manual de Uso — CortesTURBO

> Manual passo a passo para usar o CortesTURBO no dia a dia (Windows).
> Projeto em evolução para v1.0.0 (branch `v1.0.0-dev`).

---

## 1) O que o CortesTURBO faz

O CortesTURBO pega um **vídeo longo** (link do YouTube ou arquivo local) e a **resposta do Ask Gemini** com os cortes sugeridos, e gera:

- **Cortes longos (16:9)** na proporção original;
- **Shorts (9:16, 1080x1920)** com crop central ou automático (smart crop);
- **Legendas karaokê** (opcional, Whisper local);
- **Thumbnail + prompt** por corte;
- Arquivos organizados em pastas de saída (`_publicar/`, `exports/`, `manifest.json`).

Tudo roda no seu PC. O fluxo principal não depende de API paga.

---

## 2) Pré-requisitos

### Obrigatório
- **Windows** (fluxo testado em PowerShell).
- **Python 3.11+** (recomendado 3.12).
- **FFmpeg** no PATH (precisa ter `ffmpeg` e `ffprobe`).

### Opcional (conforme o uso)
- **yt-dlp** — necessário para baixar vídeo do YouTube.
- **faster-whisper** + modelo — para legendas karaokê (`--subs`).
- **OpenCV/mediapipe** — para smart crop com detecção de rosto/falante.
- **GEMINI_API_KEY** no ambiente local — só para recursos que chamam Gemini (ex.: enrich/copy quando usado). Não coloque a chave em arquivos versionados.

### Verificar dependências
Na raiz do projeto:

```powershell
python -m cortes check
```

O comando mostra o que está disponível e o que falta.

---

## 3) Preparar o ambiente (primeira vez)

Abra o PowerShell na **raiz do projeto** (a pasta que contém `server.py`, `cortes/`, `frontend/`).

```powershell
# (opcional, recomendado) criar ambiente virtual FORA do HD externo
python -m venv $env:TEMP\cortes-venv
& "$env:TEMP\cortes-venv\Scripts\Activate.ps1"

# instalar dependências do seu fluxo, se necessário
# python -m pip install -r requirements.txt
```

> Dica: neste workspace o HD é externo/USB. Evite deixar `.venv`, caches e builds pesados dentro do projeto.

---

## 4) Iniciar a interface (modo recomendado)

1. Na raiz do projeto, rode:

```powershell
python server.py
```

2. Abra no navegador:

```text
http://127.0.0.1:8000
```

3. Se a porta 8000 estiver ocupada:

```powershell
python server.py --port 8010
```

4. Para usar uma pasta de dados isolada (teste seguro):

```powershell
python server.py --data-dir "$env:TEMP\cortes-teste" --port 8011
```

Para parar o servidor: `Ctrl+C` no terminal (ou use o fluxo de saída da própria UI/launcher quando aplicável).

---

## 5) Fluxo de uso pela interface (passo a passo)

### Passo 1 — Escolha a fonte do vídeo
- Cole a **URL do YouTube**, ou
- Informe um **arquivo local**.

### Passo 2 — Gere os cortes no Gemini
- Na UI, copie o prompt/modelo de pedido de cortes (Ask Gemini).
- Cole no Gemini com o vídeo/assunto.
- Copie a resposta do Gemini.

### Passo 3 — Cole a resposta do Gemini
- Cole o texto no campo de resposta.
- Confira se os blocos de **Cortes longos** e **Shorts** foram reconhecidos.

### Passo 4 — Validar cortes
- Clique em **Validar cortes** (dry-run/parse).
- O app mostra os clipes encontrados, avisos e erros.
- Corrija a resposta se houver intervalo inválido.

### Passo 5 — Ajustar opções
- Perfil de render/qualidade (conforme disponível na UI).
- Legendas (`--subs`) se o Whisper estiver instalado.
- Smart crop (`smart`/`center`) para shorts.
- BGM (música de fundo) se houver faixas em `assets/musicas`.

### Passo 6 — Processar
- Clique em **Processar**.
- Acompanhe o progresso do job.
- Você pode cancelar; o job e o manifest são mantidos de forma consistente.

### Passo 7 — Conferir resultados
- Abra a pasta de saída pelo botão/atalho da UI.
- Revise os MP4 em `_publicar/long` e `_publicar/short`.
- Confira thumbnails, exports e o `manifest.json`.

---

## 6) Uso por linha de comando (CLI)

Todos os comandos abaixo devem ser executados na **raiz do projeto**.

### Ver ajuda
```powershell
python -m cortes --help
```

### Verificar dependências
```powershell
python -m cortes check
```

### Parse (validar resposta do Gemini sem render)
```powershell
python -m cortes parse --source-file "C:\videos\fonte.mp4" --gemini "jobs\resposta_gemini.exemplo.txt" --out "$env:TEMP\parsed.json"
```

### Render completo (exemplo)
```powershell
python -m cortes run --source-file "C:\videos\fonte.mp4" --gemini "jobs\resposta_gemini.txt" --output "$env:TEMP\cortes-output"
```

### Só shorts / só longs
```powershell
python -m cortes run --source-file "C:\videos\fonte.mp4" --gemini "jobs\resposta_gemini.txt" --only-shorts --output "$env:TEMP\cortes-output"
python -m cortes run --source-file "C:\videos\fonte.mp4" --gemini "jobs\resposta_gemini.txt" --only-longs  --output "$env:TEMP\cortes-output"
```

### Retomar um job interrompido
```powershell
python -m cortes resume --manifest "C:\caminho\para\output\manifest.json"
```

### Gerar thumbnails depois
```powershell
python -m cortes thumbs --manifest "C:\caminho\para\output\manifest.json"
```

### Enriquecer com IA (requer GEMINI_API_KEY)
```powershell
$env:GEMINI_API_KEY = "SUA_CHAVE_LOCAL"
python -m cortes enrich --manifest "C:\caminho\para\output\manifest.json"
```

---

## 7) Onde ficam os arquivos

Depende de como você roda:

- **Servidor com `--data-dir`**: tudo fica dentro da pasta informada.
- **Uso normal/local**: a pasta de dados padrão é configurada pelo app (no modo launcher, `Documentos\CortesTURBO\`).

Estrutura típica de saída:

```text
output/
  <video_id>/
    manifest.json
    metadata.json
    exports/summary.csv
    clips/
      long/
      short/
    _publicar/
      long/
      short/
    thumbs/
    subs/
    logs/
```

---

## 8) Dicas de uso

- **Valide antes de processar:** o “Validar cortes” evita gastar tempo renderizando resposta mal formatada.
- **Teste com trecho curto:** para conferir legenda/crop, rode um clipe curto primeiro.
- **Sem internet/rede instável:** o parse com arquivo local deve funcionar offline; download do YouTube precisa de rede.
- **Legendas:** se `faster-whisper` não estiver instalado, o app deve avisar (não é erro silencioso).
- **Smart crop:** sem detector disponível, o app cai para `center` com aviso.
- **Jobs interrompidos:** use “Retomar job” na UI ou `python -m cortes resume --manifest ...`.

---

## 9) Solução de problemas

### `ffmpeg`/`ffprobe` não encontrado
- Instale o FFmpeg e confirme que está no PATH.
- Teste: `ffmpeg -version` e `ffprobe -version`.

### Porta 8000 ocupada
- Rode com outra porta: `python server.py --port 8010`.

### “Validar cortes” falha
- Confira se a resposta do Gemini contém os tempos no formato esperado (ex.: `00:00 - 00:30`).
- Use o exemplo `jobs/resposta_gemini.exemplo.txt` como referência.

### Download do YouTube falha
- Verifique conexão e se o `yt-dlp` está instalado/atualizado.
- Tente usar arquivo local como alternativa.

### Legendas não geradas
- Rode `python -m cortes check`.
- Instale `faster-whisper` e o modelo necessário.

### Smart crop não ativou
- Rode `python -m cortes check`.
- Confirme OpenCV/mediapipe/haarcascade disponíveis.

### Job travou/interrompido
- Reabra a UI e use **Retomar job**.
- Ou use `python -m cortes resume --manifest <manifest.json>`.

---

## 10) Segurança e boas práticas

- Não compartilhe seu `.env` nem sua `GEMINI_API_KEY`.
- O servidor é local (loopback). Não exponha para a internet.
- Não apague `Documentos\CortesTURBO` sem backup.
- Antes de publicar release/push, confirme que não há segredos no Git (`git status`, revisar diff).

---

## 11) Comandos rápidos (cola)

```powershell
# 1) Checar ambiente
python -m cortes check

# 2) Subir UI
python server.py

# 3) Validar resposta do Gemini (offline, arquivo local)
python -m cortes parse --source-file "C:\videos\fonte.mp4" --gemini "jobs\resposta_gemini.exemplo.txt" --out "$env:TEMP\parsed.json"

# 4) Rodar cortes
python -m cortes run --source-file "C:\videos\fonte.mp4" --gemini "jobs\resposta_gemini.txt" --output "$env:TEMP\cortes-output"
```

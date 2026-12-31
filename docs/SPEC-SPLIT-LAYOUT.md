# SPEC — Split Layout para Shorts 9:16 (T53)

- **Projeto:** `cortes-turbo`
- **Status:** DRAFT (especificação; sem implementação)
- **Criado em:** 2026-12-31
- **Autor:** Criador
- **Relacionado:** `PLANO.md` (T53, backlog 1.x), decisão 2026-12-31
- **Versão alvo:** 1.x (pós-V1.0). **Não altera os CAs CA1–CA28 da V1.0.**

## 1. Objetivo

Adicionar um modo opcional de layout para Shorts 9:16 em que o vídeo fonte (horizontal) ocupa a **metade superior** do frame vertical e a **metade inferior** exibe conteúdo secundário configurável. O objetivo é reduzir o "crop agressivo" em fontes horizontais e abrir espaço para branding/contexto, sem quebrar o fluxo atual.

## 2. Não objetivos (fora desta spec)

- Não alterar o render de clipes longos (16:9).
- Não alterar CAs da V1.0.
- Não adicionar upload automático, edição manual por keyframe, nem templates visuais complexos.
- Não adicionar áudio do b-roll (b-roll é sempre mudo).
- Não mudar o padrão global atual (`fill`) — compatibilidade retroativa é obrigatória.

## 3. Termos

- **Frame final:** canvas do short, fixo `1080x1920` (9:16), conforme `config.short_width`/`short_height`.
- **Layout `fill` (atual):** o vídeo preenche o frame inteiro 1080x1920 (scale+crop), comportamento existente.
- **Layout `split_top`:** vídeo na metade de cima; conteúdo secundário na metade de baixo.
- **Área de vídeo (top):** retângulo onde o vídeo fonte é renderizado no modo split.
- **Área inferior (bottom):** retângulo inferior com conteúdo secundário.

## 4. Configuração (modelo de dados)

Adicionar campos em `cortes/config.py` (`RenderConfig`) e manter defaults compatíveis:

| Campo | Tipo | Valores | Default | Observação |
|---|---|---:|---:|---|
| `short_layout` | str | `fill` \| `split_top` | `fill` | `fill` preserva comportamento atual. |
| `short_layout_bottom` | str | `blur` \| `broll` \| `title` \| `solid` | `blur` | Usado apenas quando `short_layout=split_top`. |
| `short_broll_dir` | str | caminho (rel/abs) | `assets/broll` | Resolvido como BGM: relativo a `DATA_DIR` (ver §7). |
| `short_title_text` | str | texto livre (opcional) | `""` | Vazio = usar `clip.title` (fallback: título do vídeo). |
| `short_title_font` | str | nome/arquivo | `Arial` | Usado por `drawtext`; ver §8 e riscos de fonte. |
| `short_title_fontsize` | int | px | `72` | Deve caber na área inferior com wrap. |
| `short_bottom_color` | str | cor FFmpeg (`black`, `#RRGGBB`) | `black` | Só para `solid`. |

Constantes novas (sugestão): `SUPPORTED_SHORT_LAYOUTS = {"fill", "split_top"}`, `SUPPORTED_SHORT_LAYOUT_BOTTOMS = {"blur", "broll", "title", "solid"}`.

**Regra de normalização:** valor inválido => erro de validação claro (`ValueError` no CLI/config builder; `400` na API) com mensagem listando valores aceitos. Não fazer fallback silencioso para outro modo.

## 5. Comportamento padrão e compatibilidade

- **Padrão global (sem flags novas):** `short_layout=fill` — idêntico ao comportamento atual (CA13/fluxo existente não muda).
- **Quando `short_layout=split_top` e `short_layout_bottom` omitido:** usar `blur`.
- **`fill` + qualquer `short_layout_bottom`:** o bottom é ignorado (sem erro), mas o valor normalizado é preservado no config/manifest para inspeção; log em DEBUG opcional. (Premissa: evita quebrar configs antigas; alternativa seria erro — escolher e registrar; recomendação: ignorar com aviso apenas se o usuário passou bottom explicitamente junto com fill.)
- **Compatibilidade com crop/smart crop:** mantida. `short_crop` (`center/left/right/custom/smart`) e `smart_crop` continuam controlando o enquadramento horizontal do vídeo fonte **dentro da área de topo**. `crop_x_expr`/`crop_y_expr` gerados por `speaker_crop` continuam válidos (coordenadas relativas ao frame escalado antes do crop da área de topo).
- **Compatibilidade com BGM:** mantida. BGM é mixado no áudio da saída (apenas shorts) exatamente como hoje; independe do layout. B-roll nunca contribui áudio.
- **Compatibilidade com legendas:** mantida, com ajuste de posicionamento (ver §9).
- **Compatibilidade com thumbnails:** mantida. Thumbnail continua extraída do vídeo renderizado (ou frame do source conforme implementação atual) — sem mudança de contrato.
- **Compatibilidade com modo `accurate/fast`:** `fast` (stream copy) só se aplica a longos sem filtros, como hoje; shorts continuam reencode por exigirem filtros. Nenhuma mudança.
- **Compatibilidade com `resume`:** `manifest["config"]` deve conter os novos campos; `resume` preserva (regra já existente CA18). CLI/API de resume passam a aceitar overrides explícitos dos novos campos.
- **Compatibilidade com jobs antigos:** manifest sem campos novos => assumir `short_layout=fill` e defaults acima.

## 6. Layout exato (geometria)

Frame de saída: `W=1080`, `H=1920`.

### 6.1 `fill` (referência, sem mudança)
- Área de vídeo: `1080x1920` em `(0,0)`.
- Filtro: o atual `scale=W:H:force_original_aspect_ratio=increase,crop=W:H:<x_expr>:<y_expr>`.

### 6.2 `split_top`
- Área de topo (vídeo): `W=1080`, `H_top=960`, posição `(0,0)`.
- Área inferior (conteúdo): `W=1080`, `H_bottom=960`, posição `(0,960)`.
- Proporção: 50/50 exata (`H_top = H_bottom = H/2`).
- O vídeo fonte é escalado para **preencher** `1080x960` preservando aspecto e depois cortado (mesma semântica do `fill`, apenas com alvo `960` de altura):

  `scale=1080:960:force_original_aspect_ratio=increase,crop=1080:960:<x_expr>:<y_expr>,setsar=1,fps=<short_fps>,format=yuv420p`

  Onde `<x_expr>/<y_expr>` seguem as mesmas regras de `build_short_video_filter` (center/left/right/custom/smart). `y_expr` default `(in_h-960)/2` (centralizado verticalmente dentro do crop de topo), coerente com o comportamento atual.

- O conteúdo inferior é composto para exatamente `1080x960` e sobreposto em `x=0:y=960`.

### 6.3 Composição (filter_complex) — esboço normativo

A implementação deve usar um único `filter_complex` (uma passada de encode) quando possível.

Entradas:
- `[0:v]` = fonte principal (vídeo).
- `[1:v]` = b-roll (apenas quando `bottom=broll`).
- BGM (áudio) permanece como hoje: entrada de áudio adicional, mixada em `[aout]`; índice depende de haver b-roll.

Saídas nomeadas: `[vout]` e `[aout]` (compatível com o código atual).

**`split_top` + `blur` (padrão do split, sem input extra):**
1. `[0:v]split=2[src_top][src_bg]`
2. `[src_top]scale=1080:960:force_original_aspect_ratio=increase,crop=1080:960:<x>:<y>,setsar=1,fps=30,format=rgba[top]`
3. `[src_bg]scale=1080:960:force_original_aspect_ratio=increase,crop=1080:960:(in_w-1080)/2:(in_h-960)/2,boxblur=20:2,setsar=1,fps=30,format=rgba[bg]`
4. `[bg][top]overlay=0:0[base]`  (topo sobre fundo borrado ocupa o frame 1080x960? **Atenção**: o canvas final precisa ser 1080x1920.)
5. Construir canvas: `color=c=black:s=1080x1920:r=30[canvas]; [canvas][bg]overlay=0:960[tmp]; [tmp][top]overlay=0:0[vpre]`
6. Se legendas: `[vpre]subtitles='...'[vout]` senão `[vpre]format=yuv420p[vout]`.

> Nota de implementação: a ordem dos filtros pode variar, mas o resultado visual/geometria deve ser equivalente. A implementação pode também escalar o blur para preencher 1080x1920 e sobrepor o topo (equivalente visual), porém a forma canônica acima é preferida por ser explícita.

**`split_top` + `broll`:**
1. Topo igual ao item 2 acima => `[top]`.
2. `[1:v]scale=1080:960:force_original_aspect_ratio=increase,crop=1080:960:(in_w-1080)/2:(in_h-960)/2,setsar=1,fps=30,format=rgba[bg]` (loop vem do input `-stream_loop -1`).
3. Compor em canvas 1080x1920 como acima.
4. Áudio do b-roll NÃO é mapeado (`-map` apenas áudio da fonte/BGM conforme regras atuais).

**`split_top` + `title`:**
1. Topo igual.
2. Bottom: `color=c=black:s=1080x960:r=30,drawtext=...` (ver §8) => `[bg]`.
3. Compor em canvas 1080x1920.

**`split_top` + `solid`:**
1. Topo igual.
2. Bottom: `color=c=<short_bottom_color>:s=1080x960:r=30[bg]`.
3. Compor em canvas 1080x1920.

## 7. Regras de b-roll

- **Pasta:** `short_broll_dir` (default `assets/broll`). Resolução de caminho:
  - absoluto: usar como está.
  - relativo: resolver dentro de `DATA_DIR` (mesmo padrão de `bgm_dir` / `resolve_bgm_dir`), **não** relativo ao CWD.
  - Propor helper análogo: `resolve_broll_dir(value)` em `cortes/paths.py`.
- **Extensões aceitas:** `.mp4`, `.mov`, `.mkv`, `.webm`, `.m4v` (case-insensitive). Ignorar outros arquivos.
- **Seleção:** aleatória entre os arquivos válidos da pasta. **Premissa (recomendação):** seleção determinística por semente `f"{video_id}-{clip_id}-broll"` (mesmo padrão de BGM) para reprodutibilidade em resume/debug; documentar no manifest o arquivo escolhido. Se o dono preferir aleatoriedade real, trocar seed por RNG não determinístico — registrar como decisão.
- **Loop:** sim, `-stream_loop -1` na entrada do b-roll. O corte termina pelo `-t <duration>` da saída (comportamento já usado no BGM).
- **Áudio:** nunca mapear áudio do b-roll. Apenas áudio da fonte original e, se habilitado, BGM.
- **Ausência de pasta / pasta vazia:** quando `short_layout=split_top` e `short_layout_bottom=broll`:
  - se a pasta não existir ou não contiver vídeo válido => **erro claro** antes do encode: `JobError`/`ValueError` com mensagem acionável (ex.: `"B-roll não encontrado em <path>. Coloque um vídeo na pasta ou use layout_bottom=blur/title/solid."`).
  - **Sem fallback silencioso** para blur (evita surpresa). (Premissa: erro explícito; alternativa seria fallback com warning — se preferir fallback, registrar decisão.)
- **B-roll com áudio/codec estranho:** não importa, pois áudio é descartado; vídeo será reescalado/recodificado.
- **Performance:** um input extra + scale/crop; aceitável. Documentar no README/ajuda.

## 8. Regras de título (`bottom=title`)

- **Fonte do texto (prioridade):** `config.short_title_text` (se não vazio) > `clip.title` > `meta["title"]` (título do vídeo) > `"Corte"`.
- **Normalização:** trim; colapsar whitespace; remover quebras de linha.
- **Limite:** máximo **120 caracteres** após normalização (cortar com reticências `…` se exceder). Premissa: limite para caber em 2-3 linhas com fonte 72.
- **Quebra de linha:** usar `drawtext` com `text` + `line_spacing` e/ou inserir quebras manuais a cada ~22-28 caracteres por linha (algoritmo determinístico de wrap por palavras). Premissa: wrap simples por palavras, sem lib externa.
- **Escapamento (obrigatório):** escapar para o filtro `drawtext` do FFmpeg na ordem correta:
  - `\` -> `\\` (path/text escape) conforme contexto; para texto literal em `drawtext`: escapar `\`, `'`, `:`, `%` (`%%`), e `[`/`]` quando necessário.
  - Usar arquivo de texto (`textfile=`) temporário quando o texto contiver caracteres problemáticos, OU implementar escaping robusto. **Recomendação:** usar `textfile` temporário UTF-8 por clip (escrito em `clip_dir/`, limpo ao final) para evitar problemas de escaping de shell/ffmpeg; isso também resolve acentos/emoji melhor. Se usar `text=`, aplicar escape completo.
- **Fonte:** `short_title_font` default `Arial`. Resolução recomendada:
  - se for um caminho existente (`.ttf`/`.otf`), usar `fontfile=`.
  - se for nome, tentar `font='Arial'` (funciona quando fontconfig encontra) e no Windows tentar fallback para `C:/Windows/Fonts/arial.ttf`/`arialbd.ttf` se existir.
  - documentar dependência de fonte no Windows (risco conhecido).
- **Posicionamento:** centralizado na área inferior (`x=(w-text_w)/2`, `y=960 + (960-text_h)/2`), cor branca, borda preta (`borderw=3`/`shadow`) para legibilidade.
- **Sem texto utilizável:** se resultado vazio após normalização, usar `"Corte"`.

## 9. Legendas no layout split

- **Problema:** hoje `subs_margin_v` é distância do fundo do frame (1920). No `split_top`, o vídeo visível termina em `y=960`.
- **Regra:** quando `short_layout=split_top`, ancorar legendas à área de topo.
  - `effective_margin_v = subs_margin_v + (H - H_top) = subs_margin_v + 960` (distância a partir do fundo do frame total), mantendo o mesmo afastamento visual em relação ao fundo do vídeo.
  - Alternativa equivalente: reduzir `MarginV` dentro de um sub-canvas — mas como usamos ASS/`subtitles` sobre o frame completo, o ajuste por offset é o caminho simples.
- **Limites:** se `effective_margin_v` ficar maior que `H - 120` (legendariam fora do topo), clamp para `H - 120` e registrar warning no manifest/log.
- **`fill`:** sem mudança (`effective_margin_v = subs_margin_v`).
- **Aplicação:** `generate_subtitles_for_clip`/config de ASS precisa receber o margin efetivo (ou o runner calcula e passa). A spec recomenda adicionar parâmetro `margin_v_override` ou calcular no runner antes de gerar ASS; o Dev escolhe a forma menos invasiva, mas o resultado deve obedecer a regra acima.
- **Queima (burn-in):** inalterada (single-pass com fallback 2-pass), pois o filtro `subtitles=` é aplicado sobre `[vout]`/`vpre` já composto.

## 10. Campos novos no manifest

### 10.1 `manifest.config` (por job)
Persistir todos os campos novos de config (automático ao serializar `RenderConfig`): `short_layout`, `short_layout_bottom`, `short_broll_dir`, `short_title_text`, `short_title_font`, `short_title_fontsize`, `short_bottom_color`.

### 10.2 `manifest.clips.<id>` (por clipe, dentro de `v1_meta`/campos existentes)
Adicionar bloco `layout` (apenas para shorts; opcional para longos):

```json
{
  "layout": {
    "mode": "split_top",
    "bottom": "blur",
    "top_area": {"w": 1080, "h": 960, "x": 0, "y": 0},
    "bottom_area": {"w": 1080, "h": 960, "x": 0, "y": 960},
    "broll_path": "",
    "broll_seed": "videoid-S001-broll",
    "title_text": "Título usado",
    "subs_margin_v_effective": 1280
  }
}
```

Regras:
- `broll_path` preenchido só quando `bottom=broll`.
- `title_text` preenchido só quando `bottom=title` (texto final após normalização/wrap).
- `subs_margin_v_effective` preenchido quando legendas ativas.
- Para `layout=fill`, pode omitir o bloco ou registrar `{"mode":"fill"}` (preferir registrar modo para diagnósticos).

## 11. CLI

Novas flags (em `add_common_render_args`, logo após `--crop-x`):

| Flag | Valores | Default | Notas |
|---|---|---:|---|
| `--short-layout` | `fill`, `split_top` | `fill` | Layout do short. |
| `--short-layout-bottom` | `blur`, `broll`, `title`, `solid` | `blur` | Conteúdo da metade inferior (só split). |
| `--broll-dir` | caminho | `assets/broll` | Pasta de b-roll (relativa a DATA_DIR). |
| `--short-title` | texto | `""` | Override do título no bottom=title. |
| `--short-title-fontsize` | int | `72` | Tamanho da fonte do título. |
| `--short-bottom-color` | cor | `black` | Cor do bottom=solid. |

**Resume (`cortes resume`):** aceitar as mesmas flags como override opcional (default `None` = preservar manifest), mesmo padrão de `--short-crop`/`--bgm-dir`.

**Validação CLI:** rejeitar valor inválido com exit code 2 (argparse choices já cobre enums; paths/cores validados no builder).

**Exemplos (documentar no README quando implementar):**
- `python -m cortes run ... --only-shorts --short-layout split_top` (blur padrão)
- `python -m cortes run ... --only-shorts --short-layout split_top --short-layout-bottom broll --broll-dir assets/broll`
- `python -m cortes run ... --only-shorts --short-layout split_top --short-layout-bottom title --short-title "MINHA FRASE"`

## 12. API (`server.py`)

### 12.1 Request (`/api/run`, `/api/parse` dry-run config, `/api/resume` override)
Aceitar campos JSON:
- `short_layout` (string)
- `short_layout_bottom` (string)
- `broll_dir` (string) — mapeia para `config.short_broll_dir`
- `short_title` (string) — mapeia para `config.short_title_text`
- `short_title_fontsize` (int)
- `short_bottom_color` (string)

Validação em `_apply_config_payload` (mesmo padrão dos campos existentes):
- enums validados contra conjuntos suportados; inválido => `ValueError` (vira 400).
- `short_title_fontsize` clamp/validação (ex.: 24..120).
- `broll_dir`/`short_title` string trim; sem path traversal especial além do já existente (b-roll é lido localmente pelo ffmpeg; não é servido por HTTP).

### 12.2 Response / estado
- `/api/jobs/<id>` e manifest enriquecido já expõem `config`; os novos campos aparecerão naturalmente.
- Nenhum segredo/absoluto sensível novo além de caminhos locais já presentes (broll_dir). Manter coerência com o comportamento atual de paths no manifest.

## 13. UI (frontend)

Adicionar controles na seção de opções (próximo a Crop do Short):
- **Layout do Short** (`select#short-layout`): `fill — padrão (tela cheia)` (default), `split_top — vídeo em cima / conteúdo embaixo`.
- **Conteúdo inferior** (`select#short-layout-bottom`): `blur — borrado (recomendado)`, `broll — vídeo da pasta`, `title — título`, `solid — cor sólida`. Visível/habilitado só quando layout = `split_top`.
- **Pasta de b-roll** (`input#broll-dir`, texto) visível quando bottom=`broll` (default `assets/broll`).
- **Título inferior** (`input#short-title`, texto, placeholder "Usa o título do corte") visível quando bottom=`title`.
- **Cor inferior** (`input#short-bottom-color`, texto pequeno) visível quando bottom=`solid` (default `black`).

Comportamento JS:
- payload inclui os novos campos.
- toggling layout mostra/esconde campos de bottom.
- manter acessibilidade (`label for`, `disabled/hidden` coerente).

*Nota:* UI é parte da implementação (Dev). O QA valida por evidência (payload/resultado). Não adicionar complexidade visual desnecessária.

## 14. Critérios de aceite (CA-S1...) — verificação pelo QA

> CAs da feature T53 (1.x). Independentes dos CA1–CA28 da V1.0. Evidência deve ser reprodutível a partir da raiz do projeto.

- **CA-S1 — Default preservado (`fill`).** Sem passar `--short-layout`, um render short (`--only-shorts`, fonte sintética 6 s 854x480) produz MP4 1080x1920 com comportamento idêntico ao atual (sem split), e o manifest registra `config.short_layout="fill"` (ou ausência tratada como fill). **Evidência:** comando E2E + `ffprobe` (1080x1920) + `manifest.json` + comparação estrutural com comando antes da feature (teste de regressão de args).

- **CA-S2 — Split blur padrão.** `--short-layout split_top` (sem bottom explícito) gera MP4 1080x1920; `ffprobe` confirma vídeo 1080x1920; o manifest registra `layout.mode="split_top"` e `layout.bottom="blur"` e área superior/inferior 1080x960. **Evidência:** E2E + `ffprobe` + manifest.

- **CA-S3 — Geometria/legenda ancorada no topo.** Com `--short-layout split_top --subs` (transcrição mockada/fixture), o ASS gerado usa `MarginV` efetivo = `subs_margin_v + 960` (ou equivalente conforme §9) e a legenda não fica no meio do frame (fica ancorada ao terço inferior da área de topo). **Evidência:** teste unitário do cálculo de margin + inspeção do `.ass` gerado + (validação real opcional) frame do vídeo.

- **CA-S4 — B-roll loop mudo.** Com `--short-layout split_top --short-layout-bottom broll --broll-dir <tmp com broll.mp4>` (b-roll mais curto que o corte), o render conclui, o output tem duração do corte (não do b-roll), 1080x1920, e contém apenas o áudio esperado (fonte/BGM conforme config) — sem áudio do b-roll. **Evidência:** E2E com 2 inputs sintéticos + `ffprobe` (duração, streams de áudio = 1) + manifest com `layout.broll_path`.

- **CA-S5 — B-roll ausente falha claramente.** Com `bottom=broll` e pasta inexistente/vazia, o comando falha antes do encode com mensagem clara indicando a pasta e as alternativas (`blur/title/solid`); exit != 0; nenhum MP4 parcial "done". **Evidência:** teste CLI/integration + mensagem.

- **CA-S6 — Título renderiza com escaping seguro.** Com `bottom=title` e título contendo aspas, dois-pontos, acentos e `%'` (ex.: `Teste: "olá" 100% — café`), o render conclui (ou o texto é saneado de forma documentada) sem injeção de filtro/erro de parse do FFmpeg; manifest registra `layout.title_text`. **Evidência:** teste unitário de escaping/wrap + E2E sintético.

- **CA-S7 — Compatibilidade smart crop + BGM + split.** `--short-layout split_top --smart-crop` (ou crop custom) com BGM habilitada: o comando FFmpeg gerado contém filter_complex com composição split e mix de BGM; o manifest registra `smart_crop` e `bgm` e `layout`. **Evidência:** teste de montagem de comando (unitário, sem executar ffmpeg) + E2E condicional.

- **CA-S8 — Resume preserva/override layout.** Um job com `short_layout=split_top` retomado sem flags mantém o layout; retomado com `--short-layout fill` (override explícito) usa fill. **Evidência:** teste de CLI resume/config merge.

- **CA-S9 — API valida enums.** `POST /api/run` com `short_layout="invalido"` retorna 400 com mensagem clara; com `split_top` válido aceita e persiste no manifest. **Evidência:** teste `tests/test_server.py`.

- **CA-S10 — Sem regressão na suíte leve.** `python -m pytest -q` continua verde e offline; `node --check frontend/app.js` ok. **Evidência:** saída dos comandos.

## 15. Subtarefas sugeridas (para o Dev, quando autorizado)

1. **Config/modelo:** campos novos em `RenderConfig`, constantes suportadas, defaults, normalização.
2. **Paths:** `resolve_broll_dir()` e (opcional) helper de listagem de b-roll.
3. **Framing/layout:** evoluir `build_short_video_filter` ou criar builder de layout (`build_short_layout_filter_complex`) que retorne peças do filter_complex para `fill|split_top` (topo, bottom, composição, dimensões). Manter função antiga compatível.
4. **FFmpeg command:** estender `build_cut_command` para aceitar layout/b-roll/title (inputs extras, filter_complex). Garantir mapeamento correto de áudio quando houver b-roll como input de vídeo.
5. **Subtitles:** margin efetivo por layout (parâmetro/override) + teste.
6. **Runner:** selecionar b-roll (seed), validar pasta b-roll, montar `v1_meta["layout"]`, passar dados ao builder.
7. **CLI:** flags run/batch/resume + `_config_from_args` + help.
8. **Server/API:** `_apply_config_payload`, payload/validação, defaults.
9. **Frontend:** campos + payload + toggles.
10. **Testes:** unitários (config/filter/escaping/margin/resume) + integração server + E2E condicional ffmpeg.
11. **Docs:** README/AGENTS comandos de exemplo, nota de fonte Windows/b-roll.

## 16. Riscos e pendências

- **Fonte `drawtext` no Windows/FFmpeg empacotado:** FFmpeg pode não achar fonte por nome sem fontconfig. Mitigação: aceitar `fontfile` e/ou fallback para `C:/Windows/Fonts/arial.ttf` (quando existir) + mensagem clara se drawtext falhar; testar no ambiente real Windows.
- **Escaping de texto:** título com `: ' % \` quebra filtro. Mitigação: preferir `textfile=` temporário UTF-8 por clip; cobrir com teste.
- **Performance:** split + blur + legendas + BGM aumenta complexidade do filter_complex (ainda 1 encode). Em máquinas fracas pode ser mais lento que `fill`. Mitigação: manter `fill` como padrão; documentar.
- **B-roll do usuário (licença/direitos):** o sistema não valida licença. Mitigação: doc deixar explícito que b-roll é de responsabilidade do usuário (pasta local).
- **Interação com smart crop:** crop dinâmico já gera `x_expression` por tempo; funciona no topo, mas precisa ser aplicado ao filtro do topo (não ao canvas). Mitigação: testes CA-S7.
- **Resolução do b-roll:** vídeos verticais/baixa resolução serão escalados/cropados para 1080x960; pode ficar pixelado. Mitigação: doc recomenda b-roll horizontal 720p+.
- **Caminhos longos (Windows):** b-roll path absoluto pode entrar no comando; FFmpeg recebe path normal (não o `\\?\` do Python) — ok, mas evitar nomes absurdos. Já existe proteção no projeto.
- **Áudio do b-roll:** nunca mapear; risco de mapear errado ao adicionar 2º input de vídeo. Mitigação: teste CA-S4 verifica stream de áudio.
- **Contraste do título:** texto sobre cor sólida/blur pode ficar ilegível. Mitigação: borda/sombra no drawtext; default blur é seguro.
- **Compat retroativa:** campos ausentes em manifests antigos. Mitigação: defaults no loader/config builder.

## 17. Premissas (validar com o dono)

1. `fill` permanece como padrão global; split é opt-in.
2. No split, bottom padrão é `blur` (sem asset extra).
3. B-roll ausente/vazio com `bottom=broll` = erro claro (não fallback silencioso).
4. Seleção de b-roll determinística por seed (`video_id+clip_id`) para reprodutibilidade.
5. Título usa `clip.title` por padrão; override por config/flag.
6. `drawtext` com `textfile` temporário para robustez de acentos/escaping.
7. `solid` é aceito como valor de bottom (simples, útil); se não quiser, remover do enum antes de implementar.
8. Nenhuma mudança em CAs da V1.0; feature entra em 1.x.

## 18. Definição de pronto (para implementação futura)

- Todos os CA-S1..CA-S10 aprovados pelo QA.
- README/ajuda CLI atualizados.
- `node --check frontend/app.js` ok.
- `python -m pytest -q` verde.
- Sem regressão em jobs/manifests antigos (`fill`).

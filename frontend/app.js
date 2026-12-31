(function () {
  'use strict';
  const BASE = window.location.origin; // mesma origem (servido por server.py)
  const tokenMeta = document.querySelector('meta[name="cortes-control-token"]');
  const CONTROL_TOKEN = tokenMeta ? String(tokenMeta.content || '') : '';
  const CONNECTION_ERROR = 'Sem conexão com o backend local (servidor parado ou recusou a conexão). Abra o CortesTURBO ou rode `python server.py` na pasta do projeto e clique em "Verificar conexão".';
  const $ = (id) => document.getElementById(id);
  let jobId = null;
  let manifest = null;
  let timer = null;
  let busy = false;
  let polling = false;
  let activeJob = false;
  let fileSignature = '';
  let etaTickTimer = null;
  let etaSnapshot = { etaSec: null, elapsedSec: 0, receivedAt: 0, phase: '', status: '' };
  let geminiApiKeyAvailable = false;
  const copyCache = new Map();
  const copyInflight = new Set();

  function fmtClock(totalSec) {
    const sec = Math.max(0, Math.floor(Number(totalSec) || 0));
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    if (h > 0) return String(h).padStart(2, '0') + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
    return String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
  }

  function phaseLabel(phase, status) {
    if (status === 'done' || status === 'completed') return 'Concluído';
    if (status === 'failed') return 'Falhou';
    if (status === 'cancelled') return 'Cancelado';
    switch (phase) {
      case 'starting': return 'Iniciando';
      case 'preparing': return 'Preparando';
      case 'downloading': return 'Baixando fonte';
      case 'rendering': return 'Renderizando';
      case 'done': return 'Concluído';
      case 'cancelled': return 'Cancelado';
      case 'failed': return 'Falhou';
      default: return status ? ('Job: ' + status) : 'Aguardando';
    }
  }

  function stopEtaTick() { if (etaTickTimer) { clearInterval(etaTickTimer); etaTickTimer = null; } }

  function renderEta() {
    const etaEl = $('eta-text');
    const elapsedEl = $('elapsed-text');
    if (!etaEl || !elapsedEl) return;
    const snap = etaSnapshot;
    const ageSec = snap.receivedAt ? Math.max(0, (Date.now() - snap.receivedAt) / 1000) : 0;
    const elapsed = (Number(snap.elapsedSec) || 0) + ageSec;
    elapsedEl.textContent = 'Decorrido: ' + fmtClock(elapsed);

    if (snap.status && ['done', 'completed'].includes(snap.status)) {
      etaEl.textContent = 'ETA: concluído';
      return;
    }
    if (snap.status === 'cancelled') { etaEl.textContent = 'ETA: cancelado'; return; }
    if (snap.status === 'failed') { etaEl.textContent = 'ETA: falhou'; return; }

    if (snap.phase === 'downloading') {
      etaEl.textContent = 'ETA: baixando fonte...';
      return;
    }
    if (snap.phase === 'starting' || snap.phase === 'preparing') {
      etaEl.textContent = 'ETA: calculando...';
      return;
    }

    if (snap.etaSec === null || snap.etaSec === undefined || snap.etaSec === '') {
      if (snap.status === 'running' || snap.phase) {
        etaEl.textContent = 'ETA: calculando...';
      } else {
        etaEl.textContent = 'ETA: --:--';
      }
      return;
    }

    const remaining = Math.max(0, Number(snap.etaSec) - ageSec);
    etaEl.textContent = 'ETA restante: ' + fmtClock(remaining);
  }

  function startEtaTick() {
    stopEtaTick();
    renderEta();
    etaTickTimer = setInterval(renderEta, 1000);
  }
  const statuses = { pending: 'pending', running: 'running', done: 'done', failed: 'failed' };

  function notice(text, kind = '') {
    $('notice').textContent = text;
    $('notice').className = 'notice ' + kind;
    $('notice').hidden = !text;
  }
  async function api(path, body) {
    let response;
    const isPost = body !== undefined;
    const headers = isPost ? { 'Content-Type': 'application/json', 'X-Cortes-Token': CONTROL_TOKEN } : undefined;
    try {
      response = await fetch(BASE + path, {
        method: isPost ? 'POST' : 'GET',
        ...(isPost ? { headers, body: JSON.stringify(body) } : {}),
        signal: AbortSignal.timeout(['/api/run', '/api/resume', '/api/thumbs', '/api/parse', '/api/youtube-copy', '/api/ai-enrich'].includes(path) ? 300000 : 15000)
      });
    } catch (_) { throw new Error(CONNECTION_ERROR); }
    if (!response.ok) {
      let detail = '';
      try { const data = await response.json(); detail = typeof data.detail === 'string' ? data.detail : typeof data.error === 'string' ? data.error : ''; } catch (_) { /* HTTP status remains available. */ }
      const error = new Error(detail || 'O servidor retornou um erro (HTTP ' + response.status + ').');
      error.status = response.status;
      throw error;
    }
    try { return await response.json(); } catch (_) { throw new Error('O servidor retornou uma resposta inválida.'); }
  }
  function lock(value) {
    busy = value;
    $('parse').disabled = value || activeJob;
    $('run').disabled = value || activeJob;
    $('resume').disabled = value || activeJob || !manifest;
    $('thumbs').disabled = value || activeJob || !manifest;
    const cancel = document.getElementById('cancel-job');
    if (cancel) cancel.hidden = !activeJob;
    $('form-state').textContent = value ? '[ AGUARDE O SERVIDOR ]' : activeJob ? '[ PROCESSANDO NO SEU PC ]' : '[ PRONTO PARA COMEÇAR ]';
  }
    function payload() {
    if (!$('cut-form').reportValidity()) return null;
    const urlRaw = $('url').value.trim();
    const sourceFile = (($('source-file') && $('source-file').value) || '').trim();
    if (!urlRaw && !sourceFile) { notice('Informe uma URL do YouTube ou um arquivo local.', 'error'); return null; }
    if (urlRaw) {
      try {
        const url = new URL(urlRaw);
        const hosts = ['youtube.com', 'www.youtube.com', 'm.youtube.com', 'youtu.be', 'www.youtu.be', 'music.youtube.com'];
        if (!hosts.includes(url.hostname) || !['http:', 'https:'].includes(url.protocol)) {
          notice('Informe uma URL válida do YouTube.', 'error'); return null;
        }
      } catch (_) { notice('Informe uma URL válida do YouTube.', 'error'); return null; }
    }
    const geminiVal = $('gemini').value.trim();
    if (!geminiVal) { notice('Cole a resposta do Gemini antes de continuar.', 'error'); return null; }
    if (geminiVal.includes('Responda exatamente neste formato') && !/\bIntervalo:\s*\d{1,2}:\d{2}/.test(geminiVal)) {
      notice('Parece que voc? ainda est? com o prompt (n?o a resposta do Gemini). Copie o prompt, cole no Ask Gemini do YouTube e depois cole a resposta aqui.', 'error');
      return null;
    }
    return {
      url: urlRaw, source_file: sourceFile, gemini_text: $('gemini').value.trim(),
      only: document.querySelector('input[name="only"]:checked').value,
      margin_before: Number($('margin-before').value), margin_after: Number($('margin-after').value),
      mode: $('mode').value, short_crop: $('crop').value, crop_x: Number($('crop-x').value),
      smart_crop: $('smart-crop').checked, bgm: $('bgm').value === 'file' ? $('bgm-file').value.trim() : $('bgm').value,
      subs: $('subs').checked, subs_model: $('subs-model').value,
      delete_source: $('delete-source') ? $('delete-source').checked : true,
      short_layout: ($('short-layout') && $('short-layout').value) || 'fill',
      short_layout_bottom: ($('short-layout-bottom') && $('short-layout-bottom').value) || 'blur',
      broll_dir: ($('broll-dir') && $('broll-dir').value.trim()) || 'assets/broll',
      short_title: ($('short-title') && $('short-title').value) || '',
      short_title_fontsize: Number(($('short-title-fontsize') && $('short-title-fontsize').value) || 72),
      short_bottom_color: ($('short-bottom-color') && $('short-bottom-color').value.trim()) || 'black'
    };
  }
  function time(seconds) {
    const n = Math.max(0, Math.floor(Number(seconds) || 0));
    return [Math.floor(n / 3600), Math.floor(n / 60) % 60, n % 60].map((v) => String(v).padStart(2, '0')).join(':');
  }
  function renderClips(clips) {
    $('clips').replaceChildren();
    $('clip-count').textContent = clips.length + ' CORTES';
    $('queue-empty').hidden = clips.length > 0;
    clips.forEach((clip) => {
      const tr = document.createElement('tr');
      const values = [clip.title || 'Sem título', time(clip.start_sec) + ' → ' + time(clip.end_sec), (Number(clip.duration_sec) || 0).toFixed(1) + 's', clip.category || '—'];
      values.forEach((value) => { const td = document.createElement('td'); td.textContent = value; tr.append(td); });
      const td = document.createElement('td'); const badge = document.createElement('span');
      const status = statuses[clip.status] || 'pending'; badge.className = 'status ' + status; badge.textContent = status;
      td.append(badge); tr.append(td); $('clips').append(tr);
    });
  }
  function outputURL(value) {
    if (typeof value !== 'string') return null;
    try {
      const url = new URL(value, BASE);
      return url.origin === BASE && url.pathname.startsWith('/output/') ? url.href : null;
    } catch (_) { return null; }
  }
  function filename(url) { try { return decodeURIComponent(new URL(url).pathname.split('/').pop()); } catch (_) { return 'arquivo.mp4'; } }
  function button(text, action, disabled = false) {
    const node = document.createElement('button'); node.type = 'button'; node.className = 'small-button'; node.textContent = text; node.disabled = disabled;
    if (action) node.addEventListener('click', action); return node;
  }
  async function requestYoutubeCopy(item, opts) {
    const options = opts || {};
    if (!manifest || !item.clip_id) throw new Error('Manifest/clip não identificado para gerar copy.');
    const key = String(manifest) + '::' + String(item.clip_id);
    if (!options.force && !options.use_gemini && copyCache.has(key)) return copyCache.get(key);
    if (copyInflight.has(key) && !options.force && !options.use_gemini) return null;
    copyInflight.add(key);
    try {
      const data = await api('/api/youtube-copy', {
        manifest: manifest,
        clip_id: item.clip_id,
        force: !!options.force,
        use_gemini: !!options.use_gemini,
      });
      const y = (data && data.youtube) ? data.youtube : null;
      if (y) {
        copyCache.set(key, y);
        item.youtube = y;
      }
      return y;
    } finally {
      copyInflight.delete(key);
    }
  }

  function fillCopyBlock(block, youtube) {
    if (!block) return;
    const titleInput = block.querySelector('[data-copy-title]');
    const descInput = block.querySelector('[data-copy-desc]');
    const meta = block.querySelector('[data-copy-meta]');
    if (titleInput) titleInput.value = (youtube && youtube.title) ? String(youtube.title) : '';
    if (descInput) descInput.value = (youtube && youtube.description) ? String(youtube.description) : '';
    if (meta) {
      const src = youtube && youtube.source ? String(youtube.source) : 'local';
      const when = youtube && youtube.generated_at ? String(youtube.generated_at) : '';
      meta.textContent = youtube ? ('Copy: ' + src + (when ? ' • ' + when : '')) : 'Copy: não gerada';
    }
  }

  function buildCopyBlock(item) {
    const wrap = document.createElement('div');
    wrap.className = 'copy-block';
    wrap.style.marginTop = '10px';
    wrap.style.borderTop = '1px solid #d7dacf';
    wrap.style.paddingTop = '10px';

    const labelTitle = document.createElement('label');
    labelTitle.textContent = 'Título YouTube';
    labelTitle.style.display = 'block';
    labelTitle.style.fontSize = '10px';
    labelTitle.style.marginBottom = '4px';
    const titleInput = document.createElement('input');
    titleInput.type = 'text';
    titleInput.maxLength = 120;
    titleInput.placeholder = 'Título sugerido...';
    titleInput.setAttribute('data-copy-title', '1');
    titleInput.style.width = '100%';
    titleInput.style.marginBottom = '8px';

    const labelDesc = document.createElement('label');
    labelDesc.textContent = 'Descrição YouTube';
    labelDesc.style.display = 'block';
    labelDesc.style.fontSize = '10px';
    labelDesc.style.marginBottom = '4px';
    const descInput = document.createElement('textarea');
    descInput.rows = 7;
    descInput.placeholder = 'Descrição pronta...';
    descInput.setAttribute('data-copy-desc', '1');
    descInput.style.width = '100%';
    descInput.style.marginBottom = '8px';

    const meta = document.createElement('p');
    meta.className = 'hint';
    meta.setAttribute('data-copy-meta', '1');
    meta.style.margin = '0 0 8px 0';
    meta.textContent = 'Copy: não gerada';

    const actions = document.createElement('div');
    actions.style.display = 'flex';
    actions.style.flexWrap = 'wrap';
    actions.style.gap = '6px';

    const bCopyTitle = button('Copiar título', async () => {
      const v = titleInput.value.trim();
      if (!v) { notice('Sem título para copiar.', 'error'); return; }
      try { await navigator.clipboard.writeText(v); notice('Título copiado.', 'success'); }
      catch (_) { titleInput.focus(); titleInput.select(); notice('Não foi possível copiar automaticamente.', 'error'); }
    });

    const bCopyDesc = button('Copiar descrição', async () => {
      const v = descInput.value.trim();
      if (!v) { notice('Sem descrição para copiar.', 'error'); return; }
      try { await navigator.clipboard.writeText(v); notice('Descrição copiada.', 'success'); }
      catch (_) { descInput.focus(); descInput.select(); notice('Não foi possível copiar automaticamente.', 'error'); }
    });

    const bGen = button('Gerar copy', async () => {
      bGen.disabled = true;
      const old = bGen.textContent;
      bGen.textContent = 'Gerando...';
      try {
        const y = await requestYoutubeCopy(item, { force: true, use_gemini: false });
        fillCopyBlock(wrap, y);
        notice('Copy gerada localmente.', 'success');
      } catch (e) {
        notice(e.message || String(e), 'error');
      } finally {
        bGen.disabled = false;
        bGen.textContent = old;
      }
    });

    actions.append(bCopyTitle, bCopyDesc, bGen);

    if (geminiApiKeyAvailable) {
      const bGem = button('Melhorar c/ Gemini', async () => {
        bGem.disabled = true;
        const old = bGem.textContent;
        bGem.textContent = 'Gemini...';
        try {
          const y = await requestYoutubeCopy(item, { force: false, use_gemini: true });
          fillCopyBlock(wrap, y);
          notice('Copy melhorada com Gemini.', 'success');
        } catch (e) {
          notice(e.message || String(e), 'error');
        } finally {
          bGem.disabled = false;
          bGem.textContent = old;
        }
      });
      actions.append(bGem);
    }

    wrap.append(labelTitle, titleInput, labelDesc, descInput, meta, actions);
    fillCopyBlock(wrap, item.youtube || null);

    // Auto-generate local copy once when missing (fast/offline).
    if (!item.youtube && manifest && item.clip_id) {
      const key = String(manifest) + '::' + String(item.clip_id);
      if (!copyInflight.has(key) && !copyCache.has(key)) {
        requestYoutubeCopy(item, { force: false, use_gemini: false }).then((y) => {
          if (y) fillCopyBlock(wrap, y);
        }).catch(() => { /* silencioso: usuário pode clicar em Gerar copy */ });
      }
    }

    return wrap;
  }

  function renderFiles(files) {
    // Supports both legacy URL strings and rich objects from /api/jobs/{id}/files
    const items = (files || []).map((file) => {
      if (typeof file === 'string') {
        const url = outputURL(file);
        return url ? { url, title: filename(url), category: '', clip_id: '', thumb_url: '', prompt_url: '', output_path: '', publish_path: '', publish_dir: '', metadata_path: '', youtube: null } : null;
      }
      const url = outputURL(file.url || file.video_url || file.publish_url);
      if (!url) return null;
      return {
        url,
        title: file.title || filename(url),
        category: file.category || '',
        clip_id: file.clip_id || '',
        thumb_url: outputURL(file.thumb_url || ''),
        prompt_url: outputURL(file.prompt_url || ''),
        output_path: file.output_path || '',
        publish_path: file.publish_path || '',
        publish_dir: file.publish_dir || '',
        metadata_path: file.metadata_path || '',
        youtube: file.youtube || null,
      };
    }).filter(Boolean);

    // Keep signature stable to avoid wiping user edits in copy fields.
    const signature = JSON.stringify(items.map(i => [i.url, i.clip_id, i.thumb_url, i.prompt_url, i.publish_url, i.status]));
    if (signature === fileSignature) return;
    fileSignature = signature;
    $('results').replaceChildren();
    $('results-empty').hidden = items.length > 0;
    $('file-count').textContent = items.length + ' ARQUIVOS';

    items.forEach((item) => {
      const card = document.createElement('article'); card.className = 'result';
      const video = document.createElement('video'); video.controls = true; video.preload = 'none'; video.playsInline = true; video.src = item.url; video.setAttribute('aria-label', item.title || filename(item.url));
      const title = document.createElement('h3');
      const badge = item.category ? `[${String(item.category).toUpperCase()}] ` : '';
      title.textContent = (item.clip_id ? `${item.clip_id} ` : '') + badge + (item.title || filename(item.url));
      const meta = document.createElement('p');
      meta.className = 'hint';
      meta.style.margin = '6px 0 0 0';
      const pub = item.publish_path ? `Publicado: ${item.publish_path}` : '';
      meta.textContent = pub ? pub : filename(item.url);

      const actions = document.createElement('div'); actions.className = 'result-actions';
      const download = document.createElement('a');
      download.className = 'button';
      download.href = item.url;
      download.download = '';
      download.textContent = 'Baixar';
      actions.append(download);

      if (item.thumb_url) {
        const link = document.createElement('a');
        link.className = 'button';
        link.textContent = 'Ver thumbnail';
        link.title = 'Abrir o frame capturado do vídeo';
        link.href = item.thumb_url;
        link.target = '_blank';
        link.rel = 'noopener';
        actions.append(link);
      }

      actions.append(button(item.prompt_url ? 'Copiar prompt' : 'Prompt ?', async () => {
        try {
          let response;
          try { response = await fetch(item.prompt_url); } catch (_) { throw new Error(CONNECTION_ERROR); }
          if (!response.ok) throw new Error('N?o foi poss?vel ler o prompt da thumbnail.');
          const text = await response.text();
          try { await navigator.clipboard.writeText(text); notice('Prompt da thumbnail copiado.', 'success'); }
          catch (_) { $('prompt-text').value = text; $('prompt-dialog').showModal(); $('prompt-text').select(); }
        } catch (error) { notice(error.message, 'error'); }
      }, !item.prompt_url));

      const copyPathValue = item.publish_path || item.output_path;
      actions.append(button('Copiar caminho', async () => {
        try {
          await navigator.clipboard.writeText(copyPathValue);
          notice('Caminho copiado.', 'success');
        } catch (_) {
          notice('N?o foi poss?vel copiar o caminho.', 'error');
        }
      }, !copyPathValue));

      const openTarget = item.publish_dir || (item.publish_path ? item.publish_path : item.output_path);
      actions.append(button('Abrir pasta', async () => {
        try {
          await api('/api/open-path', { path: openTarget });
        } catch (error) {
          notice(error.message, 'error');
        }
      }, !openTarget));

      actions.append(button('Apagar', async () => {
        if (!manifest || !item.clip_id) { notice('Manifest/clip não identificado para apagar.', 'error'); return; }
        const ok = window.confirm(`Apagar este corte do disco?\n\n${item.title || item.clip_id}\n\nEssa ação remove o MP4/thumb/prompt do HD.`);
        if (!ok) return;
        try {
          await api('/api/delete-clip', { manifest, clip_id: item.clip_id });
          copyCache.delete(item.clip_id);
          notice('Corte apagado do disco.', 'success');
          fileSignature = '';
          await loadFiles();
        } catch (error) {
          notice(error.message, 'error');
        }
      }, !(manifest && item.clip_id)));

      const copyBlock = buildCopyBlock(item);
      card.append(video, title, meta, actions, copyBlock);
      $('results').append(card);
    });
  }

  async function loadFiles() {
    if (!jobId) return;
    const data = await api('/api/jobs/' + encodeURIComponent(jobId) + '/files');
    const files = Array.isArray(data) ? data : (data && Array.isArray(data.files) ? data.files : null);
    if (!Array.isArray(files)) throw new Error('A lista de arquivos retornada pelo servidor é inválida.');
    renderFiles(files);
  }

  function stopPolling() { clearTimeout(timer); timer = null; }
  function schedule() { stopPolling(); timer = setTimeout(poll, 1200); }
  async function poll() {
    if (!jobId || polling) return;
    const requestedJobId = jobId;
    polling = true;
    try {
      const data = await api('/api/jobs/' + encodeURIComponent(requestedJobId));
      if (jobId !== requestedJobId) return;
      if (data && data.manifest) manifest = data.manifest;
      if (Array.isArray(data.clips)) renderClips(data.clips);
      const total = Number(data.total) || 0;
      const processed = Number(data.processed) || 0;
      const failed = Number(data.failed) || 0;
      const skipped = Number(data.skipped) || 0;
      const runningClips = Number(data.running_clips) || 0;
      const phase = String(data.phase || '');
      const status = String(data.status || 'pending');
      $('progress-area').hidden = false;
      const doneCount = processed + failed + skipped;
      const isIndeterminate = status === 'running' && (phase === 'downloading' || phase === 'starting' || phase === 'preparing' || total <= 0);
      if (isIndeterminate) {
        $('progress').removeAttribute('value');
        $('progress').max = 1;
      } else {
        $('progress').max = total || 1;
        $('progress').value = Math.min(total || 1, doneCount + ((status === 'running' && doneCount < (total || 0)) ? 0.25 : 0));
      }
      const parts = [processed + ' prontos / ' + (total || '?')];
      if (skipped) parts.push(skipped + ' pulados');
      if (runningClips) parts.push(runningClips + ' em processamento');
      parts.push(failed + ' falhas');
      if (data.current_clip) parts.push('atual: ' + data.current_clip);
      $('progress-text').textContent = parts.join(' - ');
      $('job-status').textContent = phaseLabel(phase, status);

      etaSnapshot = {
        etaSec: (data.eta_sec === null || data.eta_sec === undefined) ? null : Number(data.eta_sec),
        elapsedSec: Number(data.elapsed_sec) || 0,
        receivedAt: Date.now(),
        phase: phase,
        status: status,
      };
      startEtaTick();

      const finished = ['done', 'completed', 'failed', 'cancelled'].includes(status) || (total > 0 && doneCount >= total && status !== 'running');
      activeJob = !finished; lock(busy);
      await loadFiles();
      if (finished) {
        stopPolling();
        renderEta();
        stopEtaTick();
        const msg = status === 'cancelled'
          ? 'Job cancelado.'
          : (failed ? 'Processamento encerrado com ' + failed + ' falha(s). Consulte a fila.' : 'Processamento concluído. Seus arquivos estão na seção Resultado.');
        notice(msg, (failed || status === 'cancelled') ? 'error' : 'success');
      } else {
        schedule();
      }
    } catch (error) {
      if (error.status === 404) {
        stopPolling();
        stopEtaTick();
        jobId = null;
        activeJob = false;
        lock(false);
        notice('O job não existe mais no servidor. Você já pode iniciar outro.', 'error');
        return;
      }
      pollFailures += 1;
      if (pollFailures >= POLL_MAX_FAILURES) {
        stopPolling();
        activeJob = false;
        lock(false);
        notice('Perdi a conexão com o servidor após várias tentativas. Verifique se o CortesTURBO está aberto e clique em Retomar.', 'error');
        return;
      }
      const backoff = Math.min(15000, 1200 * Math.pow(2, Math.max(0, pollFailures - 1)));
      notice(error.message + ` (tentativa ${pollFailures}/${POLL_MAX_FAILURES})`, 'error');
      schedule(backoff);
    }
    finally { polling = false; }
  }
  async function restoreActiveJob(announce = false) {
    try {
      const data = await api('/api/jobs/active');
      const job = data && data.job;
      if (!job || !job.job_id) return false;
      const status = String(job.status || '');
      if (job.manifest) manifest = job.manifest;
      jobId = String(job.job_id);

      if (status === 'running') {
        stopPolling();
        activeJob = true;
        lock(false);
        $('progress-area').hidden = false;
        $('job-status').textContent = phaseLabel(job.phase || 'starting', job.status);
        etaSnapshot = {
          etaSec: (job.eta_sec === null || job.eta_sec === undefined) ? null : Number(job.eta_sec),
          elapsedSec: Number(job.elapsed_sec) || 0,
          receivedAt: Date.now(),
          phase: String(job.phase || 'starting'),
          status: String(job.status || 'running'),
        };
        startEtaTick();
        if (announce) notice('Já existe um job em execução. Retomando o acompanhamento...', 'success');
        poll();
        return true;
      }

      if (status === 'interrupted') {
        stopPolling();
        activeJob = false;
        lock(false);
        $('progress-area').hidden = false;
        $('job-status').textContent = 'Interrompido (servidor reiniciado)';
        $('progress-text').textContent = 'Job interrompido. Você pode retomar pelo manifest.';
        $('eta-text').textContent = 'ETA: interrompido';
        $('elapsed-text').textContent = 'Decorrido: --:--';
        if (announce) notice('Job interrompido detectado. Clique em "Retomar" para continuar.', 'error');
        try { await loadFiles(); } catch (_) { /* best effort */ }
        return true;
      }

      // outros estados finais conhecidos: apenas restaura manifest/arquivos
      if (['done', 'completed', 'failed', 'cancelled'].includes(status)) {
        activeJob = false;
        lock(false);
        if (job.manifest) {
          try { await loadFiles(); } catch (_) { /* best effort */ }
        }
        return false;
      }
      return false;
    } catch (_) {
      return false;
    }
  }

  async function execute(kind) {
    if (busy || activeJob) return;
    const body = payload(); if (!body) return;
    lock(true); notice(kind === 'parse' ? 'Validando os cortes no servidor local...' : 'Processando no seu PC. Isso pode levar alguns minutos.');
    try {
      const data = await api('/api/' + kind, body);
      if (kind === 'parse') {
        if (!Array.isArray(data.clips)) throw new Error('O servidor não retornou uma lista de cortes válida.');
        renderClips(data.clips);
        const errors = Array.isArray(data.errors) ? data.errors : [];
        notice(errors.length ? errors.map((error) => typeof error === 'string' ? error : JSON.stringify(error)).join('\n') : data.clips.length + ' corte(s) validado(s). Confira a fila e clique em Processar cortes.', errors.length ? 'error' : 'success');
      } else {
        if (data.job_id === undefined || data.job_id === null) throw new Error('O servidor não retornou o identificador do job.');
        stopPolling(); jobId = String(data.job_id); manifest = data.manifest || null; activeJob = true;
        fileSignature = ''; $('results').replaceChildren(); $('results-empty').hidden = false; $('file-count').textContent = '0 ARQUIVOS';
        etaSnapshot = { etaSec: null, elapsedSec: 0, receivedAt: Date.now(), phase: 'starting', status: 'running' };
        $('progress-area').hidden = false;
        $('progress').removeAttribute('value');
        $('job-status').textContent = 'Iniciando';
        $('progress-text').textContent = '0 prontos / ?';
        startEtaTick();
        notice('Job iniciado. Acompanhando o processamento local...', 'success'); schedule();
      }
    } catch (error) {
      if (kind === 'run' && error.status === 409) {
        const restored = await restoreActiveJob(true);
        if (!restored) notice(error.message, 'error');
      } else {
        notice(error.message, 'error');
      }
    }
    finally { lock(false); }
  }
  async function check(options) {
    const silent = !!(options && options.silent);
    $('check').disabled = true;
    try {
      const data = await api('/api/check');
      ['ffmpeg', 'ffprobe', 'ytdlp'].forEach((id) => { $(id).textContent = data[id] ? 'OK' : 'FALTA'; $(id).className = 'dep ' + (data[id] ? 'ok' : 'missing'); });
      geminiApiKeyAvailable = !!data.gemini_api_key;
      if (!silent) notice('Servidor local conectado. ' + (data.ffmpeg && data.ffprobe && data.ytdlp ? 'Todas as dependências estão disponíveis.' : 'Instale as dependências marcadas como FALTA.'), data.ffmpeg && data.ffprobe && data.ytdlp ? 'success' : 'error');
    } catch (error) {
      ['ffmpeg', 'ffprobe', 'ytdlp'].forEach((id) => { $(id).textContent = '—'; $(id).className = 'dep unknown'; }); notice(error.message, 'error');
    } finally { $('check').disabled = false; }
  }
  $('cut-form').addEventListener('submit', (event) => { event.preventDefault(); execute('parse'); });
  $('run').addEventListener('click', () => execute('run'));
  const cancelBtn = document.getElementById('cancel-job');
  if (cancelBtn) cancelBtn.addEventListener('click', async () => {
    if (!confirm('Cancelar o job em execução?')) return;
    try {
      const data = await api('/api/cancel', {});
      stopPolling();
      stopEtaTick();
      jobId = null;
      activeJob = false;
      lock(false);
      notice((data && data.message) || 'Job cancelado.', 'success');
    } catch (error) {
      notice(error.message, 'error');
    }
  });
  function resetUiForNewCut() {
    stopPolling();
    stopEtaTick();
    jobId = null;
    manifest = null;
    activeJob = false;
    busy = false;
    polling = false;
    pollFailures = 0;
    fileSignature = '';
    etaSnapshot = { etaSec: null, elapsedSec: 0, receivedAt: 0, phase: '', status: '' };
    copyCache.clear();
    copyInflight.clear();

    $('clip-count').textContent = '0 CORTES';
    $('clips').replaceChildren();
    $('queue-empty').hidden = false;
    $('results').replaceChildren();
    $('results-empty').hidden = false;
    $('file-count').textContent = '0 ARQUIVOS';
    $('progress-area').hidden = true;
    $('progress').value = 0;
    $('progress').max = 1;
    $('job-status').textContent = 'Aguardando';
    $('progress-text').textContent = '0 / 0';
    $('eta-text').textContent = 'ETA: --:--';
    $('elapsed-text').textContent = 'Decorrido: 00:00';
    $('resume').disabled = true;
    $('thumbs').disabled = true;

    $('url').value = '';
    $('source-file').value = '';
    setGeminiPrompt();

    lock(false);
    notice('Pronto para um novo corte. Os arquivos anteriores n\u00e3o foram apagados.', 'success');
  }

  const newCutBtn = document.getElementById('new-cut');
  if (newCutBtn) newCutBtn.addEventListener('click', () => {
    if (activeJob || busy) {
      const ok = confirm('H\u00e1 um job em andamento ou opera\u00e7\u00e3o ativa. Limpar a tela para iniciar um novo corte? (os arquivos n\u00e3o ser\u00e3o apagados)');
      if (!ok) return;
    }
    resetUiForNewCut();
  });

  $('check').addEventListener('click', () => check());
  $('crop').addEventListener('change', () => { $('crop-x').disabled = $('crop').value !== 'custom'; });
  function syncShortLayoutUi() {
    const layout = $('short-layout') ? $('short-layout').value : 'fill';
    const bottom = $('short-layout-bottom') ? $('short-layout-bottom').value : 'blur';
    const split = layout === 'split_top';
    if ($('short-layout-bottom')) $('short-layout-bottom').disabled = !split;
    const showBroll = split && bottom === 'broll';
    const showTitle = split && bottom === 'title';
    const showColor = split && (bottom === 'solid' || bottom === 'title');
    if ($('broll-dir-wrap')) $('broll-dir-wrap').hidden = !showBroll;
    if ($('short-title-wrap')) $('short-title-wrap').hidden = !showTitle;
    if ($('short-bottom-color-wrap')) $('short-bottom-color-wrap').hidden = !showColor;
  }
  if ($('short-layout')) $('short-layout').addEventListener('change', syncShortLayoutUi);
  if ($('short-layout-bottom')) $('short-layout-bottom').addEventListener('change', syncShortLayoutUi);
  syncShortLayoutUi();
  $('bgm').addEventListener('change', () => { $('bgm-file').disabled = $('bgm').value !== 'file'; $('bgm-file').required = $('bgm').value === 'file'; });
  $('subs').addEventListener('change', () => { $('subs-model').disabled = !$('subs').checked; });
  ['resume', 'thumbs'].forEach((kind) => $(kind).addEventListener('click', async () => {
    if (!manifest || busy || activeJob) return;
    lock(true);
    try {
      await api('/api/' + kind, { manifest });
      notice(kind === 'resume' ? 'Retomada solicitada. Consultando o job existente.' : 'Thumbnails solicitadas. Atualizando os arquivos.', 'success');
      if (kind === 'resume') { activeJob = true; schedule(); } else { copyCache.clear(); fileSignature = ''; await loadFiles(); }
    } catch (error) {
      if (error.status === 409) {
        const restored = await restoreActiveJob(true);
        if (!restored) notice(error.message, 'error');
      } else {
        notice(error.message, 'error');
      }
    }
    finally { lock(false); }
  }));
  const dialog = document.createElement('dialog'); dialog.id = 'prompt-dialog';
  const label = document.createElement('label'); label.htmlFor = 'prompt-text'; label.textContent = 'Prompt da thumbnail - selecione e copie';
  const text = document.createElement('textarea'); text.id = 'prompt-text'; text.readOnly = true; text.rows = 10;
  dialog.append(label, text, button('Fechar', () => dialog.close())); document.body.append(dialog);
  const GEMINI_PROMPT_CONTRACT = {
    sectionTitle: 'REGRAS DE TÍTULO',
    sectionContext: 'REGRAS DE GANCHO E DESCRIÇÃO',
    titleLength: '45 a 75 caracteres',
    contextLength: '2 a 4 frases',
    noInventedFacts: 'NÃO invente números, valores, nomes, fatos ou adjetivos que não apareçam no vídeo.',
    contextFormat: 'Contexto: descrição do corte',
  };

  function geminiPromptTemplate() {
    const url = ($('url') && $('url').value.trim()) || '{{URL_DO_VIDEO}}';
    return `Você é um editor especialista em cortes de alta retenção para YouTube e Shorts em português do Brasil.
Analise este vídeo do YouTube e selecione os melhores momentos para transformar em cortes.
Vídeo: ${url}

OBJETIVO
- Gerar cortes com alto potencial de retenção no YouTube (longos e Shorts).
- Priorizar gancho forte, conflito, revelação, história completa, emoção ou curiosidade.
- Criar títulos realmente atraentes e descrições claras para cada corte, sempre fiéis ao que é dito no vídeo.

QUANTIDADE E TIPOS
- 4 a 6 cortes LONGOS (16:9).
- 8 a 12 SHORTS (9:16).
- Para cada tema forte: 1 longo + no máximo 2 shorts (somente se forem momentos DIFERENTES do mesmo tema).

${GEMINI_PROMPT_CONTRACT.sectionTitle} (MUITO IMPORTANTE)
- Escreva em português do Brasil impecável, com acentuação, cedilha e pontuação corretas.
- Cada título deve ser específico, curioso e direto, com ${GEMINI_PROMPT_CONTRACT.titleLength} (máximo 100).
- Use o conflito, a consequência ou a pergunta central do trecho; evite títulos genéricos como "Ótima reflexão" ou "Você precisa ver isso".
- Pode despertar curiosidade e tensão, mas NUNCA prometa algo que o corte não entrega.
- ${GEMINI_PROMPT_CONTRACT.noInventedFacts}
- Não use aspas, emojis, CAIXA ALTA, numeração, ponto final, "corte", "clip" ou "parte 1/parte 2".
- Não repita o mesmo título ou a mesma ideia entre cortes.

${GEMINI_PROMPT_CONTRACT.sectionContext} (CONTEXTO)
- Gancho: uma frase curta e impactante, de preferência com as palavras ditas no próprio trecho, que faça o espectador querer assistir.
- Contexto: uma descrição pronta para publicação com ${GEMINI_PROMPT_CONTRACT.contextLength} (até 350 caracteres), explicando o momento e por que ele prende atenção.
- Escreva o contexto de forma natural, clara e concreta, sem inventar informação, sem emojis e sem repetir o título.
- O contexto será usado como base da descrição do vídeo; capriche na qualidade do texto.

REGRAS DE CORTE
- Longo: 6 a 10 minutos (passe de 10 s se for necessário para fechar a história).
- Short: 20 a 160 segundos.
- Comece no gancho (sem introdução, sem "bom dia", sem enrolação).
- Termine em ponto natural (frase concluída, punchline ou desfecho). NUNCA corte no meio de uma fala.
- SHORTS: cada short precisa ser 100% autocontido (início, meio e fim do momento NO MESMO CLIPE).
- NÃO divida o mesmo assunto em 2 shorts em sequência (nada de parte 1/parte 2). Se o momento for grande, escolha UMA única janela melhor ou faça um longo.
- Não repita o mesmo trecho/assunto entre shorts; evite sobreposição de timestamps.
- Evite propaganda, leitura de comentários sem contexto e despedida.
- Use timestamps reais do vídeo no formato MM:SS ou HH:MM:SS, sempre com início menor que fim.

FORMATO DE RESPOSTA (obrigatório, sem texto antes ou depois)
Responda exatamente neste formato, repetindo um bloco por corte:

CORTES LONGOS

L001 - Título objetivo do corte (sem numeração no título)
Intervalo: MM:SS - MM:SS
Gancho: frase curta com o gancho
${GEMINI_PROMPT_CONTRACT.contextFormat} em ${GEMINI_PROMPT_CONTRACT.contextLength}

SHORTS

S001 - Título objetivo do corte (sem numeração no título)
Intervalo: MM:SS - MM:SS
Gancho: frase curta com o gancho
${GEMINI_PROMPT_CONTRACT.contextFormat} em ${GEMINI_PROMPT_CONTRACT.contextLength}`;
  }

    function setGeminiPrompt() {
    $('gemini').value = geminiPromptTemplate();
  }

  async function copyGeminiPrompt() {
    const text = geminiPromptTemplate();
    $('gemini').value = text;
    try {
      await navigator.clipboard.writeText(text);
      notice('Prompt copiado. Cole no Ask Gemini do YouTube e depois volte para colar a resposta aqui.', 'success');
    } catch (_) {
      $('gemini').focus();
      $('gemini').select();
      notice('Prompt pronto (não deu para copiar automaticamente). Selecione e copie manualmente.', 'error');
    }
  }

  const copyPromptBtn = $('btn-copy-prompt');
  const restorePromptBtn = $('btn-restore-prompt');
  if (copyPromptBtn) copyPromptBtn.addEventListener('click', copyGeminiPrompt);
  if (restorePromptBtn) restorePromptBtn.addEventListener('click', () => { setGeminiPrompt(); notice('Prompt restaurado.', 'success'); });
  if ($('gemini') && !$('gemini').value.trim()) setGeminiPrompt();

  window.addEventListener('pagehide', stopPolling);
  (async function init() {
    const restored = await restoreActiveJob();
    await check({ silent: restored });
  }());
}());

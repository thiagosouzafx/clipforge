"""HTML/CSS/JS local UI do Painel de Revisão Visual do ClipForge (B2)."""

from __future__ import annotations

REVIEW_PANEL_HTML = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>ClipForge Studio · Revisão Visual</title>
<style>
  :root {
    --bg: #080c15;
    --panel: #101726;
    --card: #161f33;
    --border: rgba(255,255,255,0.10);
    --text: #f1f5f9;
    --muted: #94a3b8;
    --accent: #fb923c;
    --blue: #38bdf8;
    --green: #34d399;
    --amber: #fbbf24;
    --red: #f87171;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    line-height: 1.4;
  }
  header {
    display: flex; align-items: center; justify-content: space-between;
    padding: 12px 20px; border-bottom: 1px solid var(--border);
    background: #0b1120; position: sticky; top: 0; z-index: 20;
  }
  header h1 { margin: 0; font-size: 16px; font-weight: 700; letter-spacing: 0.02em; }
  .brand-tag { color: var(--accent); font-size: 12px; text-transform: uppercase; letter-spacing: 0.1em; margin-right: 8px; }
  .layout { display: grid; grid-template-columns: 270px 1fr 350px; min-height: calc(100vh - 53px); }
  aside, main, section.inspector { padding: 16px; border-right: 1px solid var(--border); overflow-y: auto; max-height: calc(100vh - 53px); }
  section.inspector { border-right: none; background: #0c1220; }
  .clip-item {
    background: var(--panel); border: 1px solid var(--border); border-radius: 10px;
    padding: 12px; margin-bottom: 10px; cursor: pointer; transition: border-color .15s;
  }
  .clip-item.active { border-color: var(--accent); background: #182238; }
  .clip-title { font-size: 13px; font-weight: 600; margin: 4px 0 8px; }
  .badges { display: flex; flex-wrap: wrap; gap: 6px; }
  .pill {
    display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600;
    border: 1px solid var(--border); color: var(--muted);
  }
  .pill.on-saved { color: var(--amber); border-color: rgba(251,191,36,.4); background: rgba(251,191,36,.12); }
  .pill.on-applied { color: var(--blue); border-color: rgba(56,189,248,.4); background: rgba(56,189,248,.12); }
  .pill.on-preview { color: var(--green); border-color: rgba(52,211,153,.4); background: rgba(52,211,153,.12); }
  .pill.on-stale { color: var(--red); border-color: rgba(248,113,113,.45); background: rgba(248,113,113,.15); }
  .video-wrap {
    background: #050811; border: 1px solid var(--border); border-radius: 12px; overflow: hidden;
  }
  video { width: 100%; max-height: 360px; display: block; background: #000; }
  .video-bar {
    display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
    padding: 10px 14px; background: var(--panel); border-top: 1px solid var(--border); font-size: 12px;
  }
  .tabs { display: flex; gap: 8px; margin: 16px 0 12px; border-bottom: 1px solid var(--border); padding-bottom: 8px; }
  .tab-btn {
    background: transparent; color: var(--muted); border: 1px solid transparent;
    padding: 6px 12px; border-radius: 8px; font-size: 13px; font-weight: 600; cursor: pointer;
  }
  .tab-btn.active { background: var(--card); color: var(--text); border-color: var(--border); }
  .sample-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(175px, 1fr)); gap: 12px; }
  .sample-card {
    background: var(--panel); border: 2px solid var(--border); border-radius: 10px;
    padding: 10px; cursor: pointer; display: flex; flex-direction: column; gap: 6px;
  }
  .sample-card.selected { border-color: var(--accent); background: #1a243b; }
  .sample-card img, .sample-card video { width: 100%; border-radius: 6px; max-height: 250px; object-fit: contain; background: #050811; }
  .sample-card .name { font-size: 13px; font-weight: 700; }
  .sample-card .desc { font-size: 11px; color: var(--muted); }
  .word-bank {
    display: flex; flex-wrap: wrap; gap: 6px; padding: 12px; background: var(--panel);
    border: 1px solid var(--border); border-radius: 10px; margin-top: 10px;
  }
  .word-chip {
    padding: 4px 8px; border-radius: 6px; background: var(--card); border: 1px solid var(--border);
    font-size: 12px; cursor: pointer; color: var(--text);
  }
  .word-chip.active { background: rgba(251,146,60,.22); border-color: var(--accent); color: #fed7aa; font-weight: 700; }
  .word-chip small { color: var(--muted); font-size: 10px; margin-left: 4px; }
  label { display: block; font-size: 12px; color: var(--muted); margin: 10px 0 4px; font-weight: 600; }
  input, select, textarea {
    width: 100%; background: var(--panel); border: 1px solid var(--border); color: var(--text);
    border-radius: 8px; padding: 8px 10px; font-size: 13px;
  }
  textarea { min-height: 82px; resize: vertical; }
  .row-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
  button.btn {
    border: none; border-radius: 8px; padding: 8px 12px; font-size: 12px; font-weight: 700;
    cursor: pointer; background: var(--card); color: var(--text); border: 1px solid var(--border);
  }
  button.btn.primary { background: var(--accent); color: #111827; border-color: var(--accent); }
  button.btn.blue { background: rgba(56,189,248,.16); color: var(--blue); border-color: rgba(56,189,248,.4); }
  button.btn.green { background: rgba(52,211,153,.16); color: var(--green); border-color: rgba(52,211,153,.4); }
  .actions-col { display: flex; flex-direction: column; gap: 8px; margin-top: 14px; }
  .reconcile-box {
    margin-top: 12px; padding: 12px; border-radius: 10px;
    background: rgba(248,113,113,.12); border: 1px solid rgba(248,113,113,.45); font-size: 12px;
  }
  .sheet-img { width: 100%; border-radius: 10px; border: 1px solid var(--border); background: #050811; }
  .status-msg { margin-top: 10px; font-size: 12px; color: var(--green); min-height: 18px; }
</style>
</head>
<body>
<header>
  <div><span class="brand-tag">ClipForge Studio</span><h1 style="display:inline" id="projectTitle">Revisão Visual por Lote</h1></div>
  <div class="badges" id="globalBadges"></div>
</header>
<div class="layout">
  <aside id="clipList"></aside>
  <main>
    <div class="video-wrap">
      <video id="proxyVideo" controls preload="metadata"></video>
      <audio id="sfxAudio" preload="metadata" style="display:none"></audio>
      <div class="video-bar">
        <span id="timeReadout">Fonte: -- s</span>
        <div style="display:flex;gap:6px">
          <button class="btn" onclick="markPoint('start')">Marcar início aqui</button>
          <button class="btn" onclick="markPoint('end')">Marcar fim aqui</button>
          <button class="btn blue" onclick="seekToClipStart()">Ir para entrada do corte</button>
        </div>
      </div>
    </div>

    <div class="tabs">
      <button class="tab-btn active" onclick="switchTab('captions', this)">Legendas (5)</button>
      <button class="tab-btn" onclick="switchTab('hooks', this)">Hooks (4)</button>
      <button class="tab-btn" onclick="switchTab('styles', this)">Estilos (5)</button>
      <button class="tab-btn" onclick="switchTab('sheet', this)">Contact Sheet (B1)</button>
    </div>

    <div id="tab-captions">
      <div class="sample-grid" id="captionSamplesGrid"></div>
      <div style="display:flex;align-items:center;justify-content:space-between;margin-top:14px">
        <strong style="font-size:13px">Ênfases ancoradas por ocorrência (`emphasisWords`):</strong>
        <select id="emphasisRole" style="width:auto">
          <option value="core">role: core</option>
          <option value="negation">role: negation</option>
          <option value="contrast">role: contrast</option>
          <option value="number">role: number</option>
          <option value="accent">role: accent</option>
        </select>
      </div>
      <div class="word-bank" id="wordBank"></div>
    </div>

    <div id="tab-hooks" style="display:none">
      <div class="sample-grid" id="hookSamplesGrid"></div>
      <label>Linhas do OpeningHook (1 por linha, máx 3)</label>
      <textarea id="hookLinesInput" style="min-height:66px"></textarea>
    </div>

    <div id="tab-styles" style="display:none">
      <div class="sample-grid" id="styleSamplesGrid"></div>
    </div>

    <div id="tab-sheet" style="display:none">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px">
        <span style="font-size:12px;color:var(--muted)">Inspeção rápida de quadros-chave — prévia em movimento continua referência de ritmo.</span>
        <button class="btn blue" onclick="refreshSamples()">Gerar Amostras Remotion Reais</button>
      </div>
      <div id="sheetContainer"></div>
    </div>
  </main>
  <section class="inspector">
    <h3 style="margin:0 0 6px;font-size:14px" id="inspectorClipId">Selecione um corte</h3>
    <div class="badges" id="clipStateBadges" style="margin-bottom:10px"></div>

    <label>Modelo de Hook</label>
    <select id="hookModelSelect">
      <option value="podcast">podcast</option>
      <option value="impacto">impacto</option>
      <option value="editorial">editorial</option>
      <option value="minimal">minimal</option>
    </select>

    <label>Preset de Legenda</label>
    <select id="captionPresetSelect">
      <option value="widescreen-clean">widescreen-clean</option>
      <option value="karaoke-rise">karaoke-rise</option>
      <option value="stacked">stacked</option>
      <option value="scatter">scatter</option>
      <option value="editorial-spotlight">editorial-spotlight</option>
    </select>

    <label>Estilo Editorial (opcional)</label>
    <select id="editStyleSelect">
      <option value="">(nenhum / natural)</option>
      <option value="virada">virada</option>
      <option value="evidencia">evidencia</option>
      <option value="dialogo">dialogo</option>
      <option value="relato">relato</option>
      <option value="cadencia">cadencia</option>
    </select>

    <div class="row-2">
      <div><label>Intervalo marcado · início (s)</label><input id="markStartInput" type="number" step="0.01" /></div>
      <div><label>Intervalo marcado · fim (s)</label><input id="markEndInput" type="number" step="0.01" /></div>
    </div>

    <label>Nota editorial / pedido de ajuste</label>
    <textarea id="noteInput" placeholder="Ex.: destacar 1ª ocorrência de 'não' em laranja e puxar fim 0.2s"></textarea>

    <div id="reconcileBox" class="reconcile-box" style="display:none"></div>

    <div class="actions-col">
      <button class="btn" onclick="saveDraft()">1. Salvar Nota / Rascunho (Salvo)</button>
      <button class="btn primary" onclick="applyChanges(false)">2. Aplicar Ajuste no Plano (Aplicado → nova versão)</button>
      <button class="btn green" onclick="refreshPreview()">3. Atualizar Prévia & Contact Sheet (Prévia Atualizada)</button>
    </div>
    <div class="status-msg" id="statusMsg"></div>
  </section>
</div>
<script>
let STATE = null;
let ACTIVE_ID = null;
let OPENED_VERSION = null;
let PENDING_PRES = null;

const HOOKS = [
  {id: 'podcast', name: 'Podcast', desc: 'Tangerina contrastado sobre gradiente'},
  {id: 'impacto', name: 'Impacto', desc: 'Carmim alto contraste'},
  {id: 'editorial', name: 'Editorial', desc: 'Verde petróleo sóbrio'},
  {id: 'minimal', name: 'Minimal', desc: 'Tipografia limpa sem tarja'}
];
const CAPTIONS = [
  {id: 'widescreen-clean', name: 'Widescreen Clean', desc: 'Sóbria e discreta para cultos'},
  {id: 'karaoke-rise', name: 'Karaoke Rise', desc: 'Cinética por palavra com sublinhado'},
  {id: 'stacked', name: 'Stacked', desc: 'Multi-fonte + serifa itálica + PencilOutline'},
  {id: 'scatter', name: 'Scatter', desc: 'Serifa literária Lora com destaque'},
  {id: 'editorial-spotlight', name: 'Editorial Spotlight', desc: 'Vidro translúcido limpo'}
];
const STYLES = [
  {id: 'virada', name: 'Virada', desc: 'Borda coral + zoom 8.5%'},
  {id: 'evidencia', name: 'Evidência', desc: 'Tarja menta objetiva'},
  {id: 'dialogo', name: 'Réplica', desc: 'Alternância esquerda/direita'},
  {id: 'relato', name: 'Relato', desc: 'Serifa itálica quente'},
  {id: 'cadencia', name: 'Cadência', desc: 'Ênfase em caixa alta'}
];

function getClip(id) { return (STATE?.clips || []).find(c => c.id === id); }

async function loadState(preserveSelection = true) {
  const res = await fetch('/api/state');
  STATE = await res.json();
  document.getElementById('projectTitle').textContent = STATE.project_id || 'ClipForge Studio';
  if (!preserveSelection || !getClip(ACTIVE_ID)) {
    ACTIVE_ID = STATE.clips[0]?.id || null;
  }
  renderClipList();
  if (ACTIVE_ID) selectClip(ACTIVE_ID);
}

function stateBadgesHtml(clip) {
  const st = clip.review_status || {};
  const pills = [];
  if (st.saved) pills.push('<span class="pill on-saved">Salvo</span>');
  if (st.applied) pills.push(`<span class="pill on-applied">Aplicado v${clip.version}</span>`);
  if (st.preview_updated) pills.push('<span class="pill on-preview">Prévia Atualizada</span>');
  if (st.reconciliation_required) pills.push('<span class="pill on-stale">Reconciliar Versão</span>');
  if (!pills.length) pills.push(`<span class="pill">v${clip.version}</span>`);
  return pills.join('');
}

function renderClipList() {
  const box = document.getElementById('clipList');
  box.innerHTML = '';
  for (const c of STATE.clips) {
    const div = document.createElement('div');
    div.className = 'clip-item' + (c.id === ACTIVE_ID ? ' active' : '');
    div.onclick = () => selectClip(c.id);
    div.innerHTML = `<div style="font-size:11px;color:var(--muted)">${c.id} · v${c.version} (${c.duration_seconds.toFixed(1)}s)</div>
      <div class="clip-title">${c.title}</div>
      <div class="badges">${stateBadgesHtml(c)}</div>`;
    box.appendChild(div);
  }
}

function selectClip(id) {
  ACTIVE_ID = id;
  const c = getClip(id);
  if (!c) return;
  OPENED_VERSION = c.version;
  const draft = c.note_record?.draft || c.note_record?.reconciliation_pending;
  PENDING_PRES = JSON.parse(JSON.stringify(draft?.presentation || c.presentation || {}));
  document.getElementById('inspectorClipId').textContent = `${c.id} (aberta v${OPENED_VERSION})`;
  document.getElementById('clipStateBadges').innerHTML = stateBadgesHtml(c);

  const vid = document.getElementById('proxyVideo');
  const wantedSrc = `/media/${encodeURIComponent(c.id)}`;
  if (!vid.src.endsWith(wantedSrc)) { vid.src = wantedSrc; }
  vid.dataset.headStart = c.proxy_headroom_start ?? c.source_start_seconds;
  vid.dataset.clipStart = c.source_start_seconds;
  vid.dataset.clipEnd = c.source_end_seconds;
  document.getElementById('timeReadout').textContent = `Fonte: ${(Number(vid.dataset.headStart) + (vid.currentTime || 0)).toFixed(2)} s`;
  const sfx = document.getElementById('sfxAudio');
  if (c.sfx_url) {
    if (!sfx.src.endsWith(c.sfx_url)) sfx.src = c.sfx_url;
  } else {
    sfx.removeAttribute('src');
    sfx.load();
  }

  document.getElementById('hookModelSelect').value = PENDING_PRES.openingHook?.model || 'podcast';
  document.getElementById('hookLinesInput').value = (PENDING_PRES.openingHook?.lines || []).join('\n');
  document.getElementById('captionPresetSelect').value = PENDING_PRES.captionPreset || 'widescreen-clean';
  document.getElementById('editStyleSelect').value = PENDING_PRES.editStyle?.style || '';

  const interval = draft?.interval || [c.source_start_seconds, c.source_end_seconds];
  document.getElementById('markStartInput').value = interval[0];
  document.getElementById('markEndInput').value = interval[1];
  document.getElementById('noteInput').value = draft?.note || '';

  const rec = c.note_record?.reconciliation_pending;
  const rBox = document.getElementById('reconcileBox');
  if (rec && c.review_status?.reconciliation_required) {
    rBox.style.display = 'block';
    rBox.innerHTML = `<strong>Versão desatualizada detectada</strong><br/>Nota preservada da v${rec.base_version}; o plano já está na v${c.version}.
      <br/><button class="btn primary" style="margin-top:8px" onclick="applyChanges(true)">Reconciliar com v${c.version} e Aplicar</button>`;
  } else { rBox.style.display = 'none'; }

  renderClipList();
  renderSampleGrids(c);
  renderWordBank(c);
  renderContactSheet(c);
}

function sampleThumbHtml(samplesMap, kind, id) {
  const s = samplesMap?.[`${kind}:${id}`];
  if (!s) return '<div style="height:110px;display:flex;align-items:center;justify-content:center;color:var(--muted);font-size:11px;background:#0a0f1c;border-radius:6px">Clique em Gerar Amostras</div>';
  if (s.video_url) return `<video src="${s.video_url}" controls muted loop playsinline></video>`;
  return `<img src="${s.image_url}" alt="${id}" />`;
}

function renderSampleGrids(c) {
  const sm = c.samples_map || {};
  const capGrid = document.getElementById('captionSamplesGrid');
  capGrid.innerHTML = CAPTIONS.map(p => `<div class="sample-card ${(PENDING_PRES.captionPreset||'widescreen-clean')===p.id?'selected':''}"
    onclick="choosePreset('${p.id}')">${sampleThumbHtml(sm,'caption',p.id)}<div class="name">${p.name}</div><div class="desc">${p.desc}</div></div>`).join('');

  const hookGrid = document.getElementById('hookSamplesGrid');
  hookGrid.innerHTML = HOOKS.map(h => `<div class="sample-card ${(PENDING_PRES.openingHook?.model||'podcast')===h.id?'selected':''}"
    onclick="chooseHook('${h.id}')">${sampleThumbHtml(sm,'hook',h.id)}<div class="name">${h.name}</div><div class="desc">${h.desc}</div></div>`).join('');

  const styleGrid = document.getElementById('styleSamplesGrid');
  styleGrid.innerHTML = STYLES.map(s => `<div class="sample-card ${(PENDING_PRES.editStyle?.style||'')===s.id?'selected':''}"
    onclick="chooseStyle('${s.id}')">${sampleThumbHtml(sm,'style',s.id)}<div class="name">${s.name}</div><div class="desc">${s.desc}</div></div>`).join('');
}

function _escHtml(s) {
  return String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function renderWordBank(c) {
  const bank = document.getElementById('wordBank');
  const words = c.transcript_words || [];
  const emph = PENDING_PRES.emphasisWords || [];
  bank.innerHTML = words.map((w, idx) => {
    const label = String(w.text ?? w.word ?? '').trim() || '(palavra)';
    const active = emph.some(e => e.segmentId === w.segmentId && e.wordIndex === w.wordIndex);
    return `<button type="button" class="word-chip ${active ? 'active' : ''}" onclick="toggleEmphasis(${idx})">${_escHtml(label)}<small>${w.segmentId}:${w.wordIndex}</small></button>`;
  }).join('') || '<span style="color:var(--muted);font-size:12px">Sem palavras indexadas no intervalo.</span>';
}

function toggleEmphasis(wordPos) {
  const c = getClip(ACTIVE_ID);
  const w = (c?.transcript_words || [])[wordPos];
  if (!w) return;
  const rawLabel = String(w.text ?? w.word ?? '').trim();
  const cleanWord = rawLabel.replace(/^[.,!?;:"'()«»—-]+|[.,!?;:"'()«»—-]+$/g, '') || rawLabel;
  const list = PENDING_PRES.emphasisWords || [];
  const idx = list.findIndex(e => e.segmentId === w.segmentId && e.wordIndex === w.wordIndex);
  if (idx >= 0) list.splice(idx, 1);
  else list.push({
    segmentId: w.segmentId,
    wordIndex: w.wordIndex,
    word: cleanWord,
    sourceStart: w.start,
    role: document.getElementById('emphasisRole').value || 'core'
  });
  PENDING_PRES.emphasisWords = list;
  renderWordBank(c);
}

function choosePreset(id) {
  PENDING_PRES.captionPreset = id;
  document.getElementById('captionPresetSelect').value = id;
  renderSampleGrids(getClip(ACTIVE_ID));
}
function chooseHook(id) {
  PENDING_PRES.openingHook = {...(PENDING_PRES.openingHook || {lines:['DESTAQUE']}), model: id};
  document.getElementById('hookModelSelect').value = id;
  renderSampleGrids(getClip(ACTIVE_ID));
}
function chooseStyle(id) {
  const cues = PENDING_PRES.editStyle?.cues || [{startFrame: 24, endFrame: 84, text: getClip(ACTIVE_ID).title.slice(0,36)}];
  PENDING_PRES.editStyle = {style: id, cues};
  document.getElementById('editStyleSelect').value = id;
  renderSampleGrids(getClip(ACTIVE_ID));
}

function collectPresentation() {
  const hookLines = document.getElementById('hookLinesInput').value.split('\n').map(s => s.trim()).filter(Boolean).slice(0,3);
  if (PENDING_PRES.openingHook || hookLines.length) {
    PENDING_PRES.openingHook = {
      ...(PENDING_PRES.openingHook || {}),
      model: document.getElementById('hookModelSelect').value,
      lines: hookLines.length ? hookLines : (PENDING_PRES.openingHook?.lines || ['CORTE'])
    };
  }
  PENDING_PRES.captionPreset = document.getElementById('captionPresetSelect').value;
  const stVal = document.getElementById('editStyleSelect').value;
  if (stVal) {
    PENDING_PRES.editStyle = {
      style: stVal,
      cues: PENDING_PRES.editStyle?.cues || [{startFrame: 24, endFrame: 84, text: getClip(ACTIVE_ID).title.slice(0,36)}]
    };
  } else {
    delete PENDING_PRES.editStyle;
  }
  return PENDING_PRES;
}

function markPoint(side) {
  const vid = document.getElementById('proxyVideo');
  const h = parseFloat(vid.dataset.headStart || '0');
  const t = (h + (vid.currentTime || 0)).toFixed(2);
  document.getElementById(side === 'start' ? 'markStartInput' : 'markEndInput').value = t;
}
function seekToClipStart() {
  const vid = document.getElementById('proxyVideo');
  const h = parseFloat(vid.dataset.headStart || '0');
  const s = parseFloat(vid.dataset.clipStart || '0');
  vid.currentTime = Math.max(0, s - h);
}
function _syncSfxToVideo() {
  const vid = document.getElementById('proxyVideo');
  const sfx = document.getElementById('sfxAudio');
  if (!sfx.getAttribute('src')) return;
  const h = parseFloat(vid.dataset.headStart || '0');
  const cs = parseFloat(vid.dataset.clipStart || '0');
  const ce = parseFloat(vid.dataset.clipEnd || '0');
  const clipRel = (h + (vid.currentTime || 0)) - cs;
  const dur = Math.max(0, ce - cs);
  if (clipRel >= 0 && clipRel <= dur) {
    if (Math.abs((sfx.currentTime || 0) - clipRel) > 0.04) sfx.currentTime = clipRel;
    sfx.playbackRate = vid.playbackRate || 1;
    if (!vid.paused && sfx.paused) sfx.play().catch(() => {});
    if (vid.paused && !sfx.paused) sfx.pause();
  } else if (!sfx.paused) {
    sfx.pause();
  }
}
const _pv = document.getElementById('proxyVideo');
_pv.addEventListener('timeupdate', () => {
  const h = parseFloat(_pv.dataset.headStart || '0');
  document.getElementById('timeReadout').textContent = `Fonte: ${(h + _pv.currentTime).toFixed(2)} s`;
  _syncSfxToVideo();
});
_pv.addEventListener('play', _syncSfxToVideo);
_pv.addEventListener('pause', () => document.getElementById('sfxAudio').pause());
_pv.addEventListener('seeked', _syncSfxToVideo);
_pv.addEventListener('ratechange', _syncSfxToVideo);

function switchTab(name, btn) {
  for (const t of ['captions', 'hooks', 'styles', 'sheet']) {
    document.getElementById('tab-' + t).style.display = t === name ? 'block' : 'none';
  }
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
}

function renderContactSheet(c) {
  const el = document.getElementById('sheetContainer');
  if (c.contact_sheet_url) {
    el.innerHTML = `<img class="sheet-img" src="${c.contact_sheet_url}?t=${Date.now()}" alt="Contact sheet" />`;
  } else {
    el.innerHTML = '<div style="padding:20px;color:var(--muted);background:var(--panel);border-radius:10px">Contact sheet desta versão ainda não gerado. Clique em "Atualizar Prévia & Contact Sheet".</div>';
  }
}

async function saveDraft() {
  const body = {
    clipId: ACTIVE_ID,
    baseVersion: OPENED_VERSION,
    interval: [parseFloat(document.getElementById('markStartInput').value), parseFloat(document.getElementById('markEndInput').value)],
    note: document.getElementById('noteInput').value,
    presentation: collectPresentation()
  };
  const res = await fetch('/api/draft', {method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(body)});
  const data = await res.json();
  document.getElementById('statusMsg').textContent = data.message || 'Nota salva.';
  await loadState(true);
}

async function applyChanges(forceReconciled) {
  const c = getClip(ACTIVE_ID);
  const expectedVersion = forceReconciled ? c.version : OPENED_VERSION;
  const body = {
    clipId: ACTIVE_ID,
    expectedVersion,
    interval: [parseFloat(document.getElementById('markStartInput').value), parseFloat(document.getElementById('markEndInput').value)],
    note: document.getElementById('noteInput').value,
    presentation: collectPresentation()
  };
  const res = await fetch('/api/apply', {method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(body)});
  const data = await res.json();
  if (res.status === 409) {
    document.getElementById('statusMsg').textContent = 'Conflito de versão: nota preservada para reconciliação.';
  } else {
    document.getElementById('statusMsg').textContent = data.message || 'Aplicado no plano.';
  }
  await loadState(true);
}

async function refreshPreview() {
  document.getElementById('statusMsg').textContent = 'Atualizando legendas, Root.tsx e contact sheet...';
  const res = await fetch('/api/refresh-preview', {method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({clipId: ACTIVE_ID})});
  const data = await res.json();
  document.getElementById('statusMsg').textContent = data.message || 'Prévia atualizada.';
  await loadState(true);
}

async function refreshSamples() {
  document.getElementById('statusMsg').textContent = 'Renderizando amostras reais no Remotion (hooks, legendas e estilos)...';
  const res = await fetch('/api/generate-samples', {method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({clipId: ACTIVE_ID})});
  const data = await res.json();
  document.getElementById('statusMsg').textContent = data.message || 'Amostras Remotion atualizadas.';
  await loadState(true);
}

loadState(false);
</script>
</body>
</html>
"""

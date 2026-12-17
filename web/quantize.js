/* The Quantize page. It talks to the local server only (same origin). */
'use strict';

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
};

const ui = {
  srcMode: 'local',
  mode: 'type',
  type: 'Q4_K_M',
  imatrix: true,
  keep: false,
  calibration: '',
  model: null,
  presets: [],
  tools: null,
  demo: false,
  polling: null,
  cancelArmed: null,
  inspectSeq: 0,
};

// ---- server -------------------------------------------------------------------------------------

async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Quantizer': '1' },
    body: JSON.stringify(body),
  };
  const r = await fetch(path, opts);
  let data = {};
  try { data = await r.json(); } catch (e) { /* empty */ }
  if (!r.ok) throw new Error(data.error || `Error ${r.status}`);
  return data;
}

// ---- formatting ---------------------------------------------------------------------------------

function fmtBytes(n) {
  if (n == null) return '–';
  if (n >= 1e12) return `${(n / 1e12).toFixed(2)} TB`;
  if (n >= 1e9) return `${(n / 1e9).toFixed(n >= 1e11 ? 0 : 1)} GB`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(0)} MB`;
  return `${Math.max(1, Math.round(n / 1e3))} KB`;
}
function fmtParams(n) {
  if (!n) return null;
  if (n >= 1e9) return `${(n / 1e9).toFixed(n >= 1e10 ? 0 : 1)}B weights`;
  return `${Math.round(n / 1e6)}M weights`;
}
function fmtClock(s) {
  s = Math.max(0, Math.round(s || 0));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(x).padStart(2, '0')}` : `${m}:${String(x).padStart(2, '0')}`;
}
function fmtLeft(s) {
  if (s == null) return null;
  if (s < 45) return 'Under a minute';
  const m = Math.round(s / 60);
  if (m < 60) return `About ${m} min`;
  const h = Math.floor(m / 60), r = m % 60;
  return r ? `About ${h} h ${r} min` : `About ${h} h`;
}
function fmtShortLeft(s) {
  if (s == null) return '';
  if (s < 45) return '<1 min';
  const m = Math.round(s / 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
}
function fmtEnd(s) {
  if (s == null) return '–';
  const d = new Date(Date.now() + s * 1000);
  const t = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  return d.toDateString() === new Date().toDateString() ? t : `${d.toLocaleDateString([], { weekday: 'short' })} ${t}`;
}

// ---- icons --------------------------------------------------------------------------------------

const SVG = 'http://www.w3.org/2000/svg';
function loader() {
  const w = el('span', 'loader-sm');
  w.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12.7 2.9 21.1 11.3H12.7z"/><path d="M21.1 12.7 12.7 21.1V12.7z"/><path d="M11.3 21.1 2.9 12.7H11.3z"/><path d="M2.9 11.3 11.3 2.9V11.3z"/></svg>';
  return w;
}
function tick() {
  const w = el('span', 'st-tick');
  w.innerHTML = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 8.5l3 3 6-7"/></svg>';
  return w;
}
function cross() {
  const w = el('span', 'st-x');
  w.innerHTML = '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3 3l6 6M9 3l-6 6"/></svg>';
  return w;
}

// ---- theme --------------------------------------------------------------------------------------

function applyTheme(t) {
  localStorage.setItem('quantizer-theme', t);
  const light = t === 'light' || (t === 'system' && matchMedia('(prefers-color-scheme: light)').matches);
  document.documentElement.classList.toggle('light', light);
  const label = light ? 'Switch to dark mode' : 'Switch to light mode';
  $('themeBtn').setAttribute('aria-label', label);
  $('themeBtn').title = label;
  document.querySelectorAll('#themeSeg .zsegb').forEach((b) => b.classList.toggle('on', b.dataset.theme === t));
}
$('themeBtn').addEventListener('click', () => {
  const apply = () => applyTheme(document.documentElement.classList.contains('light') ? 'dark' : 'light');
  // light/dark in a wave of triangles out of the button (triangles.js), or at once
  if (typeof window.themeWave === 'function') window.themeWave($('themeBtn'), apply);
  else apply();
});
matchMedia('(prefers-color-scheme: light)').addEventListener('change', () => {
  if ((localStorage.getItem('quantizer-theme') || 'system') === 'system') applyTheme('system');
});

// ---- setup: the model ---------------------------------------------------------------------------

function segSelect(container, attr, value) {
  container.querySelectorAll('.zsegb').forEach((b) => {
    const on = b.dataset[attr] === value;
    b.classList.toggle('on', on);
    b.setAttribute('aria-selected', on ? 'true' : 'false');
  });
}

document.querySelectorAll('[data-src]').forEach((b) => b.addEventListener('click', () => {
  ui.srcMode = b.dataset.src;
  segSelect(b.parentElement, 'src', ui.srcMode);
  $('localRow').hidden = ui.srcMode !== 'local';
  $('hfRow').hidden = ui.srcMode !== 'hf';
  const v = currentSource();
  if (v) inspect(v); else clearModel();
}));

function currentSource() {
  return (ui.srcMode === 'local' ? $('sourceLocal') : $('sourceHf')).value.trim();
}

function clearModel() {
  ui.model = null;
  ui.presets = [];
  $('model').hidden = true;
  $('modelErr').hidden = true;
  renderTypes();
  refreshStart();
}

async function inspect(source, saved) {
  const seq = ++ui.inspectSeq;
  $('model').hidden = false;
  $('modelErr').hidden = true;
  $('modelName').textContent = 'Reading…';
  $('modelTags').replaceChildren();
  $('modelNotes').replaceChildren();
  $('gate').hidden = true;
  $('modelLoading').hidden = false;
  $('modelLoading').replaceChildren(loader().firstChild);
  try {
    const r = await api('/api/inspect', saved ? { source, saved } : { source });
    if (seq !== ui.inspectSeq) return;
    ui.model = r.model;
    ui.presets = r.presets;
    renderModel();
  } catch (e) {
    if (seq !== ui.inspectSeq) return;
    ui.model = null;
    ui.presets = [];
    if (e.data && e.data.code === 'gated') {
      // Hugging Face hides this model's details until there is access: show the steps in the card
      $('modelName').textContent = e.data.repo;
      showGate(e.data.repo, e.data.access);
    } else {
      $('model').hidden = true;
      $('modelErr').textContent = e.message;
      $('modelErr').hidden = false;
    }
  } finally {
    if (seq === ui.inspectSeq) $('modelLoading').hidden = true;
    renderTypes();
    refreshStart();
  }
}

function renderModel() {
  const m = ui.model;
  $('modelName').textContent = m.name;
  const tags = $('modelTags');
  tags.replaceChildren();
  const kinds = { safetensors: 'Safetensors', gguf: 'GGUF', hf: 'Hugging Face' };
  const add = (text, cls) => { if (text) tags.append(el('span', `t ${cls || ''}`, text)); };
  add(kinds[m.kind], 't-acc');
  add(m.precision, m.quantized ? 't-yel' : '');
  add(fmtParams(m.params));
  add(fmtBytes(m.bytes));
  if (m.files > 1) add(`${m.files} files`);
  add(m.architecture);
  const notes = $('modelNotes');
  notes.replaceChildren(...(m.notes || []).map((n) => el('li', null, n)));
  if (m.kind === 'hf' && m.access && m.access !== 'ok') showGate(m.source, m.access);
  else $('gate').hidden = true;
}

// ---- gated Hugging Face models: accept the terms, add a token, check again ------------------------

function showGate(repo, access) {
  $('gate').hidden = false;
  $('gateOpen').href = `https://huggingface.co/${repo}`;
  const signed = access === 'terms';
  $('gateSign').classList.toggle('done', signed);
  $('gateTokenRow').hidden = signed;
  $('gateSignText').textContent = signed
    ? `Signed in to Hugging Face${ui.hfUser ? ` as ${ui.hfUser}` : ''}.`
    : 'Add a Hugging Face token that can read.';
  $('gateStatus').textContent = signed ? 'Accept the terms, then check again.' : '';
}

async function saveHfToken(token) {
  const r = await api('/api/hf/token', { token });
  ui.hfUser = r.user || '';
  renderHf();
  return r.user;
}

function renderHf() {
  const s = $('hfStatus');
  s.className = `status ${ui.hfUser ? 'ok' : ''}`;
  s.textContent = ui.hfUser ? `Signed in as ${ui.hfUser}` : 'Not signed in. Needed only for gated models.';
  $('hfTokenSet').value = ui.hfUser ? 'set' : '';
}

$('gateSave').addEventListener('click', async () => {
  const token = $('gateToken').value.trim();
  if (!token) return;
  $('gateSave').disabled = true;
  $('gateStatus').textContent = 'Checking the token…';
  try {
    await saveHfToken(token);
    $('gateToken').value = '';
    inspect(currentSource());
  } catch (e) {
    $('gateStatus').textContent = e.message;
  } finally {
    $('gateSave').disabled = false;
  }
});
$('gateToken').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('gateSave').click(); });
$('gateCheck').addEventListener('click', () => inspect(currentSource()));

let localTimer = null;
$('sourceLocal').addEventListener('input', () => {
  clearTimeout(localTimer);
  const v = $('sourceLocal').value.trim();
  if (!v) return clearModel();
  localTimer = setTimeout(() => inspect(v), 450);
});
$('sourceHf').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('hfCheck').click(); });
$('hfCheck').addEventListener('click', () => { const v = $('sourceHf').value.trim(); if (v) inspect(v); });

async function pick(kind, start) {
  try {
    const r = await api('/api/pick', { kind, start: start || '' });
    return r.path || '';
  } catch (e) {
    flash($('modelErr'), e.message);
    return '';
  }
}
function flash(node, text) {
  node.textContent = text;
  node.hidden = false;
}
$('pickFolder').addEventListener('click', async () => {
  const p = await pick('folder', $('sourceLocal').value);
  if (p) { $('sourceLocal').value = p; inspect(p); }
});
$('pickFile').addEventListener('click', async () => {
  const p = await pick('file', $('sourceLocal').value);
  if (p) { $('sourceLocal').value = p; inspect(p); }
});

// ---- setup: the size ----------------------------------------------------------------------------

document.querySelectorAll('[data-mode]').forEach((b) => b.addEventListener('click', () => {
  ui.mode = b.dataset.mode;
  segSelect(b.parentElement, 'mode', ui.mode);
  $('typeList').hidden = ui.mode !== 'type';
  $('sizeBox').hidden = ui.mode !== 'size';
  if (ui.mode === 'size') $('sizeGb').focus();
  refreshStart();
}));

function renderTypes() {
  const list = $('typeList');
  const rows = (ui.presets.length ? ui.presets : ui.allPresets || []);
  list.replaceChildren();
  for (const p of rows) {
    const b = el('button', 'choice');
    b.type = 'button';
    b.setAttribute('role', 'radio');
    const locked = p.needs_imatrix && !ui.imatrix;
    b.disabled = locked;
    const on = p.type === ui.type;
    b.classList.toggle('on', on);
    b.setAttribute('aria-checked', on ? 'true' : 'false');
    b.append(el('span', 'dotc'), el('b', null, p.type), el('span', null, locked ? `${p.quality} · needs the importance matrix` : p.quality),
      el('span', 'sz', p.bytes ? fmtBytes(p.bytes) : `${p.bpw.toFixed(1)} bits`));
    b.addEventListener('click', () => { ui.type = p.type; renderTypes(); refreshStart(); });
    list.append(b);
  }
}

$('sizeGb').addEventListener('input', refreshStart);

// ---- setup: quality and output ------------------------------------------------------------------

function setSwitch(node, on) {
  node.classList.toggle('on', on);
  node.setAttribute('aria-checked', on ? 'true' : 'false');
}
$('imatrixSw').addEventListener('click', () => {
  ui.imatrix = !ui.imatrix;
  setSwitch($('imatrixSw'), ui.imatrix);
  $('calibRow').classList.toggle('off', !ui.imatrix);
  $('chunkRow').classList.toggle('off', !ui.imatrix);
  $('pickCalib').disabled = !ui.imatrix;
  $('chunks').disabled = !ui.imatrix;
  const p = (ui.presets.length ? ui.presets : ui.allPresets || []).find((x) => x.type === ui.type);
  if (!ui.imatrix && p && p.needs_imatrix) ui.type = 'Q4_K_M';
  renderTypes();
  refreshStart();
});
$('keepSw').addEventListener('click', () => { ui.keep = !ui.keep; setSwitch($('keepSw'), ui.keep); });
$('pickCalib').addEventListener('click', async () => {
  const p = await pick('file', ui.calibration);
  if (!p) return;
  ui.calibration = p;
  $('calibName').textContent = p;
  $('resetCalib').hidden = false;
});
$('resetCalib').addEventListener('click', () => {
  ui.calibration = '';
  $('calibName').textContent = 'Built-in: code and English';
  $('resetCalib').hidden = true;
});
$('pickOut').addEventListener('click', async () => {
  const p = await pick('folder', $('outDir').value);
  if (p) { $('outDir').value = p; refreshStart(); refreshFound(); }
});
$('outDir').addEventListener('input', () => { refreshStart(); refreshFound(); });

// ---- start --------------------------------------------------------------------------------------

function toolsReadyFor(model) {
  if (ui.demo) return true;
  const t = ui.tools;
  if (!t || !model) return false;
  return model.kind === 'gguf' ? t.ready_gguf : t.ready_convert;
}

function refreshStart() {
  const m = ui.model;
  let hint = '';
  let ok = !!m && !!$('outDir').value.trim();
  if (ui.mode === 'size') {
    const gb = parseFloat($('sizeGb').value);
    ok = ok && gb > 0;
    if (m && m.params && gb > 0) {
      const bpw = (gb * 8e9) / m.params;
      $('sizeHint').textContent = `${bpw.toFixed(2)} bits per weight`;
      hint = `About ${fmtBytes(gb * 1e9)}`;
    } else {
      $('sizeHint').textContent = '';
    }
  } else if (m) {
    const p = ui.presets.find((x) => x.type === ui.type);
    if (p && p.bytes) hint = `About ${fmtBytes(p.bytes)}`;
  }
  if (m && !toolsReadyFor(m)) {
    ok = false;
    hint = m.kind === 'gguf' ? 'llama.cpp not found' : 'llama.cpp converter not ready';
  }
  if (m && m.access && m.access !== 'ok') {
    ok = false;
    hint = 'Get access first';
  }
  $('goHint').textContent = hint;
  $('startBtn').disabled = !ok;
  refreshSaved();
}

function startBody() {
  return {
    source: currentSource(),
    output_dir: $('outDir').value.trim(),
    mode: ui.mode,
    type: ui.type,
    size_gb: ui.mode === 'size' ? parseFloat($('sizeGb').value) : null,
    imatrix: ui.imatrix,
    calibration: ui.calibration,
    chunks: parseInt($('chunks').value, 10) || 128,
    keep_work: ui.keep,
  };
}

// ---- progress saved by an earlier run of the same model into the same folder ----------------------

const LAST = { failed: 'stopped with an error', cancelled: 'was cancelled', paused: 'was paused', running: 'was interrupted' };

function refreshSaved() {
  clearTimeout(ui.savedTimer);
  ui.savedTimer = setTimeout(async () => {
    const box = $('savedBox');
    if (!ui.model || !$('outDir').value.trim()) { box.hidden = true; ui.saved = null; return renderGo(); }
    try {
      const r = await api('/api/saved', startBody());
      ui.saved = r.saved;
    } catch (e) {
      ui.saved = null;
    }
    const s = ui.saved;
    box.hidden = !s;
    if (s) {
      $('savedTitle').textContent = s.next ? `Carries on from ${s.next}` : 'Saved from an earlier run';
      const parts = [];
      if (s.last && s.last.title && LAST[s.last.state]) parts.push(`The last run ${LAST[s.last.state]} at ${s.last.title}.`);
      if (s.saved.length) parts.push(`Saved: ${s.saved.join(', ')}.`);
      else if (s.last && s.last.stage === 'download') parts.push('The download carries on where it stopped.');
      parts.push(`${fmtBytes(s.bytes) || 'Nothing'} kept in ${s.work_dir}`);
      $('savedText').textContent = parts.join(' ');
      const d = $('savedDiscard');
      d.textContent = 'Discard';
      d.classList.remove('danger');
    }
    renderGo();
  }, 250);
}

// ---- models already on the disk: in the output folder, and in a folder chosen with Look in… --------

function parentOf(p) {
  const i = Math.max(p.lastIndexOf('/'), p.lastIndexOf('\\'));
  return i > 0 ? p.slice(0, i) : p;
}

function refreshFound() {
  clearTimeout(ui.foundTimer);
  ui.foundTimer = setTimeout(async () => {
    const dir = $('outDir').value.trim();
    let r = { found: [] };
    if (dir || ui.modelDir) {
      try { r = await api('/api/found', { dir, extra: ui.modelDir || '' }); } catch (e) { r = { found: [], error: e.message }; }
    }
    renderFound(r, dir);
  }, 300);
}

function foundRow(f) {
  const row = el('div', 'zli');
  const t = el('div', 'zli-t');
  const parts = [];
  let tag = '';
  let label = 'Use';
  if (f.kind === 'saved') {
    tag = 'Saved job';
    label = 'Continue';
    t.append(el('b', '', f.source));
    parts.push(f.downloaded ? 'Downloaded' : 'Download not finished');
    const more = f.done_titles.filter((x) => x !== 'Download');
    if (more.length) parts.push(`saved: ${more.join(', ')}`);
    if (f.last && f.last.title && f.last.state !== 'done') parts.push(`stopped at ${f.last.title}`);
    parts.push(fmtBytes(f.bytes));
  } else {
    tag = f.kind === 'gguf' ? 'GGUF' : 'Folder';
    t.append(el('b', '', f.name));
    if (f.kind === 'folder') parts.push(`${f.files} file${f.files === 1 ? '' : 's'}`);
    parts.push(fmtBytes(f.bytes));
    if (!f.complete) parts.push(f.missing ? `${f.missing} file${f.missing === 1 ? '' : 's'} missing` : 'not complete');
  }
  t.append(el('span', '', parts.join(' · ')));
  t.append(el('span', 'where', f.path));
  row.append(t, el('span', `t ${f.kind === 'saved' ? 't-acc' : ''}`, tag));
  const b = el('button', `zb${f.kind === 'saved' ? ' zgo' : ''}`, label);
  b.type = 'button';
  b.addEventListener('click', () => useFound(f));
  row.append(b);
  return row;
}

function renderFound(r, dir) {
  const list = $('foundList');
  list.replaceChildren();
  const found = r.found || [];
  if (!found.length) {
    const where = [dir, ui.modelDir].filter(Boolean).join(' and ');
    list.append(el('div', 'found-empty', where ? `No models found in ${where}. Click Look in… to choose another folder.`
      : 'Choose an output folder below, or click Look in… to choose a folder with models.'));
    return;
  }
  const shown = ui.foundAll ? found : found.slice(0, 6);
  shown.forEach((f) => list.append(foundRow(f)));
  if (found.length > shown.length) {
    const more = el('button', 'found-more', `Show all ${found.length}`);
    more.type = 'button';
    more.addEventListener('click', () => { ui.foundAll = true; renderFound(r, dir); });
    list.append(more);
  }
  if (r.complete === false) list.append(el('div', 'found-empty', 'The folder is large: only part of it was searched.'));
}

function setSourceMode(mode, value) {
  ui.srcMode = mode;
  segSelect(document.querySelector('[data-src]').parentElement, 'src', mode);
  $('localRow').hidden = mode !== 'local';
  $('hfRow').hidden = mode !== 'hf';
  (mode === 'local' ? $('sourceLocal') : $('sourceHf')).value = value;
}

function useFound(f) {
  if (f.kind === 'saved') {
    // carry on the saved job: the same model into the same output folder finds what it saved
    $('outDir').value = parentOf(f.path);
    const hf = !/^([A-Za-z]:|[\\/])/.test(f.source);
    setSourceMode(hf ? 'hf' : 'local', f.source);
    inspect(f.source, f.path);
  } else {
    setSourceMode('local', f.path);
    inspect(f.path);
  }
  $('model').scrollIntoView({ behavior: 'smooth', block: 'center' });
}

$('foundLook').addEventListener('click', async () => {
  const p = await pick('folder', ui.modelDir || $('outDir').value);
  if (p) { ui.modelDir = p; ui.foundAll = false; refreshFound(); }
});

function renderGo() {
  $('startBtn').textContent = ui.saved ? 'Continue' : 'Quantize';
}

$('savedDiscard').addEventListener('click', async () => {
  const d = $('savedDiscard');
  if (!d.classList.contains('danger')) {
    d.textContent = 'Discard now';
    d.classList.add('danger');
    setTimeout(() => { d.textContent = 'Discard'; d.classList.remove('danger'); }, 4000);
    return;
  }
  try {
    await api('/api/saved/discard', startBody());
  } catch (e) {
    flash($('startErr'), e.message);
  }
  refreshSaved();
});

$('startBtn').addEventListener('click', async () => {
  $('startErr').hidden = true;
  $('startBtn').disabled = true;
  try {
    const r = await api('/api/start', startBody());
    showRun(r.job);
  } catch (e) {
    flash($('startErr'), e.message);
    refreshStart();
  }
});

// ---- the run ------------------------------------------------------------------------------------

function showRun(job) {
  $('setup').hidden = true;
  $('run').hidden = false;
  $('log').textContent = '';
  renderJob(job);
  clearInterval(ui.polling);
  ui.polling = setInterval(poll, 500);
}

async function poll() {
  try {
    const r = await api('/api/job');
    if (!r.job) return backToSetup();
    renderJob(r.job);
    if (r.job.state !== 'running') { clearInterval(ui.polling); ui.polling = null; }
  } catch (e) {
    $('runErr').textContent = 'Lost the connection to Enkefalos IQ. Is it still running?';
    $('runErr').hidden = false;
  }
}

const STATE = {
  running: ['Running', 't-acc'],
  done: ['Done', 't-green'],
  failed: ['Failed', 't-red'],
  cancelled: ['Cancelled', ''],
  paused: ['Paused', 't-acc'],
};

function unitText(s) {
  if (s.unit === 'bytes' && s.total) {
    let t = `${fmtBytes(s.done)} of ${fmtBytes(s.total)}`;
    if (s.rate) t += ` · ${fmtBytes(s.rate)}/s`;
    return t;
  }
  if (s.unit === 'chunks' && s.total) {
    let t = `${Math.round(s.done)} of ${Math.round(s.total)} pieces`;
    if (s.rate) t += ` · ${s.rate >= 1 ? `${s.rate.toFixed(1)} a second` : `${(1 / s.rate).toFixed(1)} s each`}`;
    return t;
  }
  if (s.fraction != null) return `${Math.floor(s.fraction * 100)}%`;
  return '';
}

function renderJob(j) {
  const m = j.model;
  const o = j.options;
  const label = o.mode === 'size' ? `${o.size_gb} GB` : o.type;
  const st = STATE[j.state] || STATE.running;
  $('runTitle').textContent = j.state === 'done' ? 'Done' : j.state === 'failed' ? 'Stopped by an error'
    : j.state === 'cancelled' ? 'Cancelled' : j.state === 'paused' ? 'Paused' : `Quantizing ${m.name}`;
  $('runSub').textContent = `${m.name} → ${label} · ${o.output_dir}`;
  const tag = $('runState');
  tag.className = `t ${st[1]}`;
  tag.textContent = st[0];

  const pct = Math.floor((j.fraction || 0) * 100);
  $('pct').textContent = `${j.state === 'done' ? 100 : pct}%`;
  const bar = $('bar');
  bar.querySelector('i').style.width = `${j.state === 'done' ? 100 : (j.fraction || 0) * 100}%`;
  bar.setAttribute('aria-valuenow', String(pct));
  bar.className = `bar big ${j.state === 'running' ? 'live' : j.state === 'failed' ? 'failed' : j.state === 'cancelled' || j.state === 'paused' ? 'stopped' : ''}`;
  const cur = j.stages.find((s) => s.state === 'running');
  $('heroPhase').textContent = cur ? (cur.phase ? `${cur.title} · ${cur.phase}` : cur.title) : '';

  $('tElapsed').textContent = fmtClock(j.elapsed);
  $('tEndL').textContent = j.state === 'running' ? 'Finishes at' : 'Finished at';
  if (j.state === 'running') {
    $('tLeft').textContent = fmtLeft(j.left) || 'Estimating…';
    $('tEnd').textContent = fmtEnd(j.left);
  } else {
    $('tLeft').textContent = j.state === 'done' ? 'None' : '–';
    $('tEnd').textContent = j.state === 'done'
      ? new Date((j.started_wall + j.elapsed) * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '–';
  }
  $('tOut').textContent = j.output.bytes ? fmtBytes(j.output.bytes) : j.output.expected ? `~${fmtBytes(j.output.expected)}` : '–';
  document.title = j.state === 'running' ? `${pct}% · Enkefalos IQ` : `${st[0]} · Enkefalos IQ`;

  renderStages(j.stages);
  renderLog(j.log);

  const done = j.state === 'done';
  $('result').hidden = !done;
  if (done && j.output.path) {
    const name = j.output.path.split(/[\\/]/).pop();
    $('resultTitle').textContent = name;
    $('resultPath').textContent = j.output.path;
    const nums = $('resultNums');
    nums.replaceChildren(el('span', 't t-green', fmtBytes(j.output.bytes)));
    if (j.output.bytes && m.bytes) nums.append(el('span', 't', `${(m.bytes / j.output.bytes).toFixed(1)}× smaller`));
    nums.append(el('span', 't', `Took ${fmtClock(j.elapsed)}`));
  }
  $('runErr').hidden = j.state !== 'failed';
  if (j.state === 'failed') $('runErr').textContent = j.error || 'It stopped.';
  const stopped = j.state === 'failed' || j.state === 'cancelled' || j.state === 'paused';
  $('runNote').hidden = !stopped || j.demo;
  if (j.state === 'paused') {
    const at = j.stages.find((s) => s.state === 'paused');
    $('runNote').textContent = `Progress is saved in ${j.work_dir}. You can close the app. Resume carries on${at ? ` from ${at.title}` : ''}.`;
  } else if (stopped) {
    $('runNote').textContent = `What finished is saved in ${j.work_dir}. Start the same model into the same folder to carry on.`;
  }

  const live = j.state === 'running';
  $('cancelBtn').hidden = !live;
  $('pauseBtn').hidden = !live || ui.pausing;
  $('resumeBtn').hidden = j.state !== 'paused';
  $('againBtn').hidden = live;
  $('againBtn').textContent = done ? 'Quantize another' : 'Back';
  $('openBtn').hidden = !done || j.demo;
}

function renderStages(stages) {
  const box = $('stages');
  box.replaceChildren();
  for (const s of stages) {
    const row = el('div', `stage ${s.state}`);
    const icon = el('span', 'st-i');
    if (s.state === 'running') icon.append(loader());
    else if (s.state === 'done' || s.state === 'skipped') icon.append(tick());
    else if (s.state === 'failed') icon.append(cross());
    else icon.append(el('span', 'st-dot'));
    const title = el('div', 'st-t');
    title.append(el('b', null, s.title));
    if (s.state === 'running' && s.phase) title.append(el('span', 't', s.phase));
    if (s.state === 'cancelled') title.append(el('span', 't', 'Cancelled'));
    if (s.state === 'paused') title.append(el('span', 't t-acc', 'Paused'));
    if (s.state === 'skipped') title.append(el('span', 't', 'Saved earlier'));
    let right = '';
    if (s.state === 'done') right = fmtClock(s.elapsed);
    else if (s.state === 'running') right = s.left != null ? `${fmtClock(s.elapsed)} · ${fmtShortLeft(s.left)} left` : fmtClock(s.elapsed);
    else if (s.state === 'waiting' && s.guess != null) right = s.guess < 45 ? '<1 min' : `~${fmtShortLeft(s.guess)}`;
    row.append(icon, title, el('span', 'st-r', right));
    if (s.state === 'running' || s.state === 'failed') {
      const d = el('div', 'st-d');
      const b = el('div', `bar ${s.state === 'running' ? 'live' : 'failed'}`);
      const fill = el('i');
      fill.style.width = `${(s.fraction || 0) * 100}%`;
      b.append(fill);
      d.append(b);
      const t = unitText(s);
      if (t) d.append(el('span', null, t));
      row.append(d);
    }
    box.append(row);
  }
}

function renderLog(lines) {
  const pre = $('log');
  const atEnd = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 24;
  const text = (lines || []).join('\n');
  if (pre.textContent !== text) {
    pre.textContent = text;
    if (atEnd) pre.scrollTop = pre.scrollHeight;
  }
}

$('cancelBtn').addEventListener('click', async () => {
  const b = $('cancelBtn');
  if (!ui.cancelArmed) {
    b.textContent = 'Cancel now';
    b.classList.add('danger');
    ui.cancelArmed = setTimeout(() => { b.textContent = 'Cancel'; b.classList.remove('danger'); ui.cancelArmed = null; }, 4000);
    return;
  }
  clearTimeout(ui.cancelArmed);
  ui.cancelArmed = null;
  b.textContent = 'Cancel';
  b.classList.remove('danger');
  await api('/api/cancel', {}).catch(() => {});
  poll();
});

$('pauseBtn').addEventListener('click', async () => {
  const b = $('pauseBtn');
  b.disabled = true;
  b.textContent = 'Pausing…';
  ui.pausing = true;
  try {
    const r = await api('/api/pause', {});
    if (r.job) renderJob(r.job);
  } catch (e) {
    flash($('runErr'), e.message);
  }
  ui.pausing = false;
  b.disabled = false;
  b.textContent = 'Pause';
  poll();
});

async function resume(button) {
  button.disabled = true;
  try {
    const r = await api('/api/resume', {});
    showRun(r.job);
  } catch (e) {
    flash($('runErr').hidden ? $('startErr') : $('runErr'), e.message);
  }
  button.disabled = false;
}
$('resumeBtn').addEventListener('click', () => resume($('resumeBtn')));
$('pausedResume').addEventListener('click', () => resume($('pausedResume')));

// a job paused earlier (in this run of the app or before it was closed): Resume stays until it is started again
async function refreshPaused() {
  let p = null;
  try { p = (await api('/api/paused')).paused; } catch (e) { p = null; }
  const box = $('pausedBox');
  box.hidden = !p;
  if (!p) return;
  const o = p.options;
  const label = o.mode === 'size' ? `${o.size_gb} GB` : o.type;
  $('pausedTitle').textContent = `Paused: ${p.model.name} → ${label}`;
  const parts = [];
  if (p.stage) parts.push(`It stopped at ${p.stage}.`);
  if (p.fraction) parts.push(`${Math.floor(p.fraction * 100)}% done.`);
  parts.push(`Saved in ${p.work_dir}`);
  $('pausedText').textContent = parts.join(' ');
  const d = $('pausedDiscard');
  d.textContent = 'Discard';
  d.classList.remove('danger');
}

$('pausedDiscard').addEventListener('click', async () => {
  const d = $('pausedDiscard');
  if (!d.classList.contains('danger')) {
    d.textContent = 'Discard now';
    d.classList.add('danger');
    setTimeout(() => { d.textContent = 'Discard'; d.classList.remove('danger'); }, 4000);
    return;
  }
  try {
    await api('/api/paused/discard', {});
  } catch (e) {
    flash($('startErr'), e.message);
  }
  refreshPaused();
  refreshSaved();
});

async function backToSetup() {
  clearInterval(ui.polling);
  ui.polling = null;
  await api('/api/clear', {}).catch(() => {});
  $('run').hidden = true;
  $('setup').hidden = false;
  document.title = 'Quantize · Enkefalos IQ';
  refreshStart();
  refreshPaused();
  refreshFound();
}
$('againBtn').addEventListener('click', backToSetup);
$('openBtn').addEventListener('click', async () => {
  const p = $('resultPath').textContent;
  if (p) await api('/api/open', { path: p }).catch((e) => flash($('runErr'), e.message));
});

// ---- settings -----------------------------------------------------------------------------------

function renderTools(t) {
  ui.tools = t;
  const status = (node, ok, yes, no) => {
    node.className = `status ${ok ? 'ok' : 'no'}`;
    node.textContent = ok ? yes : no;
  };
  status($('binStatus'), !!t.bin, `Found: ${t.bin}`, 'Not found: llama-quantize and llama-imatrix');
  status($('srcStatus'), !!t.src, `Found: ${t.src}`, 'Not found: convert_hf_to_gguf.py (needed for safetensors and Hugging Face)');
  const noPython = t.converter_missing === 'python';
  status($('pyStatus'), !t.converter_missing, `Python: ${t.python}`,
    noPython ? 'Converter not set up' : `Python is missing ${t.converter_missing}`);
  // the converter's own environment: made on request (the installed app has no Python of its own)
  $('convSetup').hidden = !((t.src && t.converter_missing) || ui.convPolling);
  const notice = $('toolsNotice');
  if (ui.demo || (t.bin && t.src && !t.converter_missing)) {
    notice.hidden = true;
  } else {
    notice.hidden = false;
    $('toolsTitle').textContent = !t.bin ? 'llama.cpp not found' : 'Converter not ready';
    $('toolsText').textContent = !t.bin ? 'Enkefalos IQ needs llama.cpp to do the work.'
      : 'GGUF files work. Folders and Hugging Face need the converter.';
  }
  refreshStart();
}

async function pollConverter() {
  const btn = $('convSetupBtn');
  const text = $('convSetupText');
  try {
    const c = await api('/api/converter');
    if (c.state === 'running') {
      btn.disabled = true;
      btn.textContent = 'Setting up…';
      text.textContent = c.step + (c.lines.length ? ` · ${c.lines[c.lines.length - 1]}` : '');
      ui.convPolling = setTimeout(pollConverter, 1000);
      return;
    }
    ui.convPolling = null;
    btn.disabled = false;
    btn.textContent = 'Set up converter';
    if (c.state === 'failed') text.textContent = c.error;
    if (c.state === 'done') {
      const s = await api('/api/state');
      renderTools(s.tools);
    }
  } catch (e) {
    ui.convPolling = null;
    btn.disabled = false;
    text.textContent = e.message;
  }
}
$('convSetupBtn').addEventListener('click', async () => {
  $('convSetupBtn').disabled = true;
  try {
    await api('/api/converter/setup', {});
  } catch (e) {
    $('convSetupText').textContent = e.message;
  }
  pollConverter();
});

function openSettings() {
  $('veil').hidden = false;
  applyTheme(localStorage.getItem('quantizer-theme') || 'system');
  $('binDir').focus();
}
function closeSettings() { $('veil').hidden = true; }
$('settingsBtn').addEventListener('click', openSettings);
document.querySelectorAll('[data-open-settings]').forEach((b) => b.addEventListener('click', openSettings));
$('closeSettings').addEventListener('click', closeSettings);
$('veil').addEventListener('click', (e) => { if (e.target === $('veil')) closeSettings(); });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !$('veil').hidden) closeSettings(); });
document.querySelectorAll('#themeSeg .zsegb').forEach((b) => b.addEventListener('click', () => applyTheme(b.dataset.theme)));
document.querySelectorAll('[data-pick-into]').forEach((b) => b.addEventListener('click', async () => {
  const input = $(b.dataset.pickInto);
  const p = await pick('folder', input.value);
  if (p) input.value = p;
}));
$('saveSettings').addEventListener('click', async () => {
  try {
    const r = await api('/api/settings', { llama_bin: $('binDir').value.trim(), llama_src: $('srcDir').value.trim() });
    renderTools(r.tools);
    const token = $('hfTokenSet').value.trim();
    if (token !== 'set' && (token || ui.hfUser)) {
      try {
        await saveHfToken(token);
      } catch (e) {
        flash($('hfStatus'), e.message);
        return;
      }
    }
    closeSettings();
  } catch (e) {
    flash($('srcStatus'), e.message);
  }
});

// ---- start up -----------------------------------------------------------------------------------

(async function boot() {
  applyTheme(localStorage.getItem('quantizer-theme') || 'system');
  try {
    const s = await api('/api/state');
    ui.demo = s.demo;
    ui.allPresets = s.presets;
    $('binDir').value = s.settings.llama_bin || '';
    $('srcDir').value = s.settings.llama_src || '';
    ui.hfUser = s.settings.hf_token ? (s.settings.hf_user || 'your account') : '';
    renderHf();
    if (s.settings.last_output) $('outDir').value = s.settings.last_output;
    ui.modelDir = s.settings.model_dir || '';
    renderTools(s.tools);
    renderTypes();
    pollConverter();
    if (s.job) showRun(s.job);
    else refreshPaused();
    refreshFound();
  } catch (e) {
    flash($('startErr'), 'Could not reach Enkefalos IQ. Close it and open it again.');
  }
})();

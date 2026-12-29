/* The Create page: images and videos with stable-diffusion.cpp. It talks to the local server only. */
'use strict';

wireTheme();

const ui = {
  kind: localStorage.getItem('create-kind') || 'image',
  sets: [],
  chosen: JSON.parse(localStorage.getItem('create-sets') || '{}'),   // kind -> set id
  engine: null,
  download: null,
  gen: null,
  gallery: [],
  start: null,          // start image for a video: {data, w, h}
  edit: null,           // image to change, on the Image tab: {data, w, h}
  showing: null,        // the gallery item in the viewer
  timer: null,
  settings: {},
  wasBusy: false,
};

const SIZES = [
  ['Square', 1, 1], ['Portrait 4:5', 4, 5], ['Portrait 2:3', 2, 3], ['Tall 9:16', 9, 16],
  ['Landscape 5:4', 5, 4], ['Landscape 3:2', 3, 2], ['Wide 16:9', 16, 9],
];
const SECONDS = [1, 2, 3, 4, 5, 6, 8, 10];
// the engine's stage names, in words; the engine reports a stage, never a made-up percentage
const STAGES = {
  starting: 'Starting the image engine', sending: 'Sending the request', queued: 'Waiting for the engine',
  waiting: 'Waiting for the engine', preparing: 'Loading the model', conditioning: 'Encoding the prompt',
  sampling: 'Sampling', vae_encode: 'Encoding the image (VAE)', vae_decode: 'Decoding with the VAE',
  audio_decode: 'Decoding the audio', upscaling: 'Upscaling', adetailer: 'Fixing details (ADetailer)',
  encoding: 'Saving the file', downloading: 'Downloading', converting: 'Converting to MP4',
};
const DETAILS = {
  negative_prompt: 'Encoding the negative prompt', image_condition: 'Encoding the image',
  high_noise: 'high-noise pass', low_noise: 'low-noise pass',
};

function stageName(g) {
  if (g.stopping) return 'Stopping';
  const p = g.progress || {};
  if (p.stage === 'conditioning' && DETAILS[p.detail]) return DETAILS[p.detail];
  if (p.stage === 'encoding') return g.kind === 'video' ? 'Encoding the video file' : 'Saving the image';
  if (p.stage === 'downloading' && p.detail === 'ffmpeg') return 'Downloading FFmpeg (for MP4)';
  let name = STAGES[p.stage] || (p.stage ? p.stage.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase()) : 'Working');
  if (p.stage === 'sampling' && (p.detail === 'high_noise' || p.detail === 'low_noise')) name += ` (${DETAILS[p.detail]})`;
  return name;
}

// the measured numbers for this stage: [text, fraction for the bar or null]
function stageDetail(g) {
  const p = g.progress || {};
  if (g.stopping && ['converting', 'downloading'].includes(p.stage)) return ['The video is saved. The app keeps it as WebM.', null];
  if (g.stopping) return ['If the engine has not stopped within 5 seconds, the app ends it.', null];
  if (p.stage === 'converting') return ['The video is saved as WebM. FFmpeg is writing the MP4 (H.264 video, AAC sound).', null];
  if (p.unit === 'steps' && p.total) {
    let t = `Step ${p.completed || 0} of ${p.total}`;
    if (p.completed > 0 && p.stage_elapsed_ms) {
      const per = p.stage_elapsed_ms / 1000 / p.completed;
      t += ` · ${per < 10 ? per.toFixed(1) : Math.round(per)} s per step`;
      if (p.completed < p.total) t += ` · about ${fmtClock(per * (p.total - p.completed))} left`;
    }
    return [t, (p.completed || 0) / p.total];
  }
  if (p.unit === 'bytes' && p.total) return [`${fmtBytes(p.completed)} of ${fmtBytes(p.total)}`, p.completed / p.total];
  const io = g.io;
  if (io && io.read > 0 && p.stage !== 'sampling') {
    const rate = io.rate && io.rate > 1e6 ? ` · ${fmtBytes(io.rate)}/s` : '';
    if (io.total) {
      const read = Math.min(io.read, io.total);
      return [`${fmtBytes(read)} of ${fmtBytes(io.total)} of model files read${rate}`, read / io.total];
    }
    return [`${fmtBytes(io.read)} of model files read${rate}`, null];
  }
  if (p.stage === 'preparing') return ['The engine gives no count while it loads. Hard disks take longest.', null];
  return ['', null];
}

const pic = () => (ui.kind === 'video' ? ui.start : ui.edit);
const set = () => ui.sets.find((s) => s.id === ui.chosen[ui.kind] && s.kind === ui.kind)
  || ui.sets.find((s) => s.kind === ui.kind && s.ready) || ui.sets.find((s) => s.kind === ui.kind);
const improving = () => ui.improve && ['loading', 'writing'].includes(ui.improve.state);
const busy = () => ui.gen && ['starting', 'running'].includes(ui.gen.state);
const downloading = () => ui.download && ui.download.state === 'downloading';
const media = (f) => `/api/create/media/${encodeURIComponent(f)}`;

function showErr(id, msg) {
  const e = $(id);
  e.textContent = msg || '';
  e.hidden = !msg;
}

// ---- state ----------------------------------------------------------------------------------------

async function load() {
  const st = await api('/api/create/state');
  ui.sets = st.sets;
  ui.engine = st.engine;
  ui.download = st.download;
  ui.gen = st.gen;
  ui.improve = st.improve;
  ui.settings = st.settings;
  ui.dirs = { models: st.model_dir, out: st.out_dir };
  $('engineNotice').hidden = !!st.engine.found;
  $('nvidiaNotice').hidden = !st.engine.no_nvidia;
  renderKind();
  renderSets();
  renderDownload();
  renderRun();
  renderImprove();
  if (busy() || downloading() || improving()) poll();
}

async function loadGallery() {
  try {
    ui.gallery = (await api('/api/create/gallery')).items;
  } catch (e) { ui.gallery = []; }
  renderGallery();
  if (!ui.showing && ui.gallery.length && !busy()) show(ui.gallery[0]);
}

function poll() {
  clearTimeout(ui.timer);
  ui.timer = setTimeout(async () => {
    try {
      const p = await api('/api/create/progress');
      const was = ui.download && ui.download.state;
      const wasImp = improving();
      ui.gen = p.gen;
      ui.download = p.download;
      ui.improve = p.improve;
      renderImprove();
      if (wasImp && !improving()) improved();
      renderRun();
      renderDownload();
      if (was === 'downloading' && p.download.state !== 'downloading') await load();
      if (ui.wasBusy && !busy()) finished();
      ui.wasBusy = busy();
    } catch (e) { /* the next poll tries again */ }
    if (busy() || downloading() || improving()) poll();
  }, 600);
}

// ---- improve prompt (the chat model from Infer rewrites the prompt) ------------------------------------

const improveMode = () => (ui.kind === 'video' ? (ui.start ? 'video' : 'video_text') : ui.edit ? 'edit' : 'image');

function renderImprove() {
  const m = ui.improve;
  const btn = $('improveBtn');
  const text = $('improveText');
  text.classList.remove('bad');
  if (!m) { $('improveRow').hidden = true; return; }
  $('improveRow').hidden = false;
  if (improving()) {
    btn.textContent = 'Stop';
    btn.disabled = false;
    const who = m.model ? ` (${m.model})` : '';
    text.textContent = m.state === 'loading'
      ? `Loading the chat model${who}${m.phase ? ': ' + m.phase : ''} · ${fmtClock(m.stage_elapsed)}`
      : `Writing a more detailed prompt${who} · ${fmtClock(m.stage_elapsed)}`;
    if (m.state === 'writing' && m.result) $('prompt').value = m.result;
    $('prompt').readOnly = true;
    return;
  }
  $('prompt').readOnly = false;
  btn.textContent = 'Improve prompt';
  btn.disabled = busy();
  btn.title = busy() ? 'Wait for the image or video to finish.'
    : 'Rewrites your prompt in the form this model reads best, with the chat model from Infer';
  if (!ui.improveNote) text.textContent = '';
}

function improved() {
  const m = ui.improve;
  const text = $('improveText');
  if (m.state === 'done') {
    ui.undo = m.original;
    $('prompt').value = m.result;
    $('improveUndo').hidden = false;
    ui.improveNote = true;
    text.textContent = `Rewritten by ${m.model || 'the chat model'}. Check it, then make the image. The image engine loads again first.`;
  } else {
    $('prompt').value = m.original || $('prompt').value;
    ui.improveNote = true;
    text.textContent = m.state === 'failed' ? m.error : 'Stopped. Your prompt is unchanged.';
    text.classList.toggle('bad', m.state === 'failed');
  }
  renderGo();
}

$('improveBtn').addEventListener('click', async () => {
  if (improving()) {
    await api('/api/create/improve/cancel', {});
    poll();
    return;
  }
  ui.improveNote = false;
  $('improveUndo').hidden = true;
  $('improveText').classList.remove('bad');
  try {
    ui.improve = await api('/api/create/improve', { mode: improveMode(), prompt: $('prompt').value, sound: wantSound() });
    renderImprove();
    renderGo();
    poll();
  } catch (e) {
    ui.improveNote = true;
    $('improveText').textContent = e.message;
    $('improveText').classList.add('bad');
  }
});

$('improveUndo').addEventListener('click', () => {
  if (ui.undo != null) $('prompt').value = ui.undo;
  ui.undo = null;
  $('improveUndo').hidden = true;
  ui.improveNote = false;
  $('improveText').textContent = '';
});

function note(text) {
  $('genNote').textContent = text;
  $('genNote').hidden = !text;
}

function finished() {
  const g = ui.gen;
  if (g.state === 'done' && g.result) {
    loadGallery().then(() => show(g.result));
  } else {
    if (g.state === 'failed') showErr('genErr', g.error || 'The generation failed.');
    else if (g.state === 'cancelled' && g.error) showErr('genErr', g.error);
    else if (g.state === 'cancelled') note(g.unloaded
      ? 'Stopped. The app ended the engine to stop at once, so the model loads again next time.' : 'Stopped.');
    // no new result: show what was there before
    const back = ui.before || ui.gallery[0];
    if (back) show(back);
    else { $('viewMedia').replaceChildren(el('p', 'zq view-empty', 'Your picture or video shows here.')); $('viewInfo').hidden = true; }
  }
  renderRun();
}

// ---- kind and model sets --------------------------------------------------------------------------

function renderKind() {
  document.querySelectorAll('#kindSeg .zsegb').forEach((b) => {
    const on = b.dataset.kind === ui.kind;
    b.classList.toggle('on', on);
    b.setAttribute('aria-selected', String(on));
  });
  document.querySelectorAll('.vid').forEach((n) => { n.hidden = ui.kind !== 'video'; });
  renderSound();
  promptHint();
  applyDefaults();
}

function applyDefaults() {
  const s = set();
  const d = (s && s.defaults) || {};
  $('steps').value = d.steps ?? 20;
  $('cfg').value = d.cfg ?? 1;
  $('fps').value = d.fps ?? 16;
  renderSizes(true);
  renderFrames(true);
  renderStart();
  renderSound();
}

function renderSound() {
  const s = set();
  $('soundRow').hidden = !(ui.kind === 'video' && s && s.has_sound);
}

const wantSound = () => { const s = set(); return ui.kind === 'video' && !!s && !!s.has_sound && $('sound').checked; };

function promptHint() {
  $('prompt').placeholder = ui.kind === 'video' ? 'Describe what happens in the video'
    : ui.edit ? 'Describe the change, for example: make it night, add a red scarf' : 'Describe the picture';
}

function renderSizes(reset = false) {      // reset: the set changed, so use its default size
  const s = set();
  const d = (s && s.defaults) || {};
  const w0 = d.width || 1024, h0 = d.height || 1024, area = w0 * h0;
  const mult = d.multiple || (ui.kind === 'video' ? 16 : 32);
  const sel = $('size');
  const was = sel.value;
  sel.replaceChildren();
  const add = (label, w, h) => {
    const o = el('option', null, `${label} · ${w}×${h}`);
    o.value = `${w}x${h}`;
    sel.append(o);
  };
  const p = pic();
  if (p) {
    const [w, h] = fitArea(p.w / p.h, area, mult);
    add(ui.kind === 'video' ? 'Like the start image' : 'Like the image to change', w, h);
  }
  add('Model default', w0, h0);
  for (const [label, a, b] of SIZES) {
    const [w, h] = fitArea(a / b, area, mult);
    if (w === w0 && h === h0) continue;
    add(label, w, h);
  }
  if (!reset && [...sel.options].some((o) => o.value === was) && !p) sel.value = was;
}

function fitArea(ratio, area, mult) {
  let w = Math.sqrt(area * ratio), h = w / ratio;
  w = Math.max(mult, Math.round(w / mult) * mult);
  h = Math.max(mult, Math.round(h / mult) * mult);
  return [w, h];
}

function renderFrames(reset = false) {     // reset: the set changed, so use its default length
  const sel = $('frames');
  const fps = Math.max(1, +$('fps').value || 16);
  const s = set();
  const want = (s && s.defaults && s.defaults.frames) || 49;
  const step = (s && s.defaults && s.defaults.frame_step) || 4;   // Wan wants 4n + 1 frames, LTX 8n + 1
  const was = sel.value;
  sel.replaceChildren();
  for (const sec of SECONDS) {
    const n = Math.round((sec * fps) / step) * step + 1;
    const o = el('option', null, `${sec} s · ${n} frames`);
    o.value = String(n);
    sel.append(o);
  }
  const vals = [...sel.options].map((o) => +o.value);
  const pick = !reset && was && vals.includes(+was) ? +was : vals.reduce((a, b) => (Math.abs(b - want) < Math.abs(a - want) ? b : a));
  sel.value = String(pick);
}

function renderSets() {
  const list = $('setList');
  list.replaceChildren();
  const mine = ui.sets.filter((s) => s.kind === ui.kind);
  const cur = set();
  for (const s of mine) {
    const row = el('div', 'cset' + (cur && cur.id === s.id ? ' on' : ''));
    row.setAttribute('role', 'radio');
    row.setAttribute('aria-checked', String(!!(cur && cur.id === s.id)));
    row.tabIndex = 0;
    const dot = el('span', 'dotc');
    const t = el('div', 'cset-t');
    t.append(el('b', null, s.name));
    if (s.note) t.append(el('span', null, s.note));
    const tag = el('span', 't ' + (s.ready ? 't-green' : 't-yel'),
      s.ready ? 'Ready' : s.custom ? `${s.missing} file${s.missing === 1 ? '' : 's'} missing` : `${fmtBytes(s.left)} to download`);
    const side = el('div', 'cset-a');
    side.append(tag);
    row.append(dot, t, side);
    if (!s.ready && !s.custom) {
      const b = el('button', 'zb small', 'Download');
      b.type = 'button';
      b.disabled = downloading();
      b.addEventListener('click', (e) => { e.stopPropagation(); startDownload(s, b); });
      side.append(b);
    }
    if (s.custom) {
      const x = iconButton('bin', `Remove ${s.name}`, 'zb zib small');
      x.addEventListener('click', async (e) => {
        e.stopPropagation();
        if (!x.dataset.armed) { x.dataset.armed = '1'; x.title = 'Click again to remove'; x.classList.add('danger'); return; }
        await api('/api/create/sets/delete', { id: s.id });
        await load();
      });
      side.append(x);
    }
    const choose = () => {
      ui.chosen[ui.kind] = s.id;
      localStorage.setItem('create-sets', JSON.stringify(ui.chosen));
      renderSets();
      applyDefaults();
    };
    row.addEventListener('click', choose);
    row.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); choose(); } });
    list.append(row);
    if (cur && cur.id === s.id && s.links && s.links.length) {
      const links = el('div', 'cset-links');
      for (const u of s.links) {
        const a = el('a', null, u.replace('https://huggingface.co/', ''));
        a.href = u; a.target = '_blank'; a.rel = 'noopener noreferrer';
        links.append(a);
      }
      list.append(links);
    }
  }
  if (!mine.length) list.append(el('p', 'zq pad', 'No model sets for this yet.'));
  renderGo();
}

async function startDownload(s, btn, edit = false) {
  btn.disabled = true;
  try {
    ui.download = await api('/api/create/download', { set: s.id, edit });
    renderDownload();
    renderSets();
    poll();
  } catch (e) {
    btn.disabled = false;
    showErr('genErr', e.message);
  }
}

function renderDownload() {
  const d = ui.download;
  const box = $('dlBox');
  if (!d || d.state === 'idle' || (d.state === 'done' && !box.dataset.seen)) { box.hidden = true; return; }
  box.hidden = false;
  const s = ui.sets.find((x) => x.id === d.set);
  const pct = d.total ? Math.min(100, (100 * d.done) / d.total) : 0;
  $('dlBar').firstElementChild.style.width = `${pct}%`;
  $('dlBar').classList.toggle('live', d.state === 'downloading');
  $('dlBar').classList.toggle('failed', d.state === 'failed');
  $('dlCancel').hidden = d.state !== 'downloading';
  if (d.state === 'downloading') {
    box.dataset.seen = '1';
    $('dlTitle').textContent = `Downloading ${s ? s.name : ''}`;
    const left = d.left ? ` · ${fmtClock(d.left)} left` : '';
    const rate = d.rate ? ` · ${fmtBytes(d.rate)}/s` : '';
    $('dlText').textContent = `${fmtBytes(d.done)} of ${fmtBytes(d.total)}${rate}${left}`;
    $('dlFile').textContent = d.file ? d.file.split('/').pop() : '';
  } else if (d.state === 'done') {
    $('dlTitle').textContent = 'Downloaded';
    $('dlText').textContent = s ? s.name : '';
    $('dlFile').textContent = '';
  } else {
    $('dlTitle').textContent = d.state === 'cancelled' ? 'Download cancelled' : 'Download stopped';
    $('dlText').textContent = d.state === 'failed' ? (d.error || '') : 'Download again to carry on from where it stopped.';
    $('dlFile').textContent = '';
  }
}

$('dlCancel').addEventListener('click', () => api('/api/create/download/cancel', {}));

// ---- start image (video) and image to change (image) ---------------------------------------------------

function renderStart() {
  const s = set();
  const p = pic();
  const video = ui.kind === 'video';
  $('startBox').hidden = !video && !(s && s.can_edit) && !p;
  $('startImg').hidden = !p;
  $('startClear').hidden = !p;
  $('startHint').hidden = !!p;
  if (p) $('startImg').src = p.data;
  $('startHint').textContent = video
    ? (s && s.needs_image ? 'Start image (needed): drop an image here, or choose one'
      : 'Start image (optional): drop an image here, or choose one')
    : 'Image to change (optional): drop an image here, or choose one';
  $('startDrop').setAttribute('aria-label', video ? 'Start image: choose or drop an image' : 'Image to change: choose or drop an image');
  // editing needs one more file (the vision projector)
  const need = $('editNeed');
  need.replaceChildren();
  need.hidden = true;
  if (!video && p && s) {
    if (!s.can_edit) {
      need.append(el('span', 'zq small', 'This model set cannot edit images. Choose a Qwen-Image set.'));
      need.hidden = false;
    } else if (s.ready && !s.edit_ready) {
      need.append(el('span', 'zq small', `Editing needs one more file: ${fmtBytes(s.edit_left)}.`
        + (downloading() ? ' You can download it when the current download ends.' : '')));
      const b = el('button', 'zb small', 'Download');
      b.type = 'button';
      b.disabled = downloading();
      b.addEventListener('click', () => startDownload(s, b, true));
      need.append(b);
      need.hidden = false;
    }
  }
  promptHint();
  renderGo();
}

function readImage(blob) {
  return new Promise((resolve, reject) => {
    if (!/^image\/(png|jpeg|webp)$/.test(blob.type)) { reject(new Error('Choose a PNG, JPEG or WebP picture.')); return; }
    const r = new FileReader();
    r.onload = () => {
      const img = new Image();
      img.onload = () => resolve({ data: r.result, w: img.naturalWidth, h: img.naturalHeight });
      img.onerror = () => reject(new Error('That picture cannot be read.'));
      img.src = r.result;
    };
    r.onerror = () => reject(new Error('That picture cannot be read.'));
    r.readAsDataURL(blob);
  });
}

async function setStart(blob) {
  try {
    const img = await readImage(blob);
    if (ui.kind === 'video') ui.start = img; else ui.edit = img;
    showErr('genErr', '');
  } catch (e) { showErr('genErr', e.message); }
  renderSizes();
  renderStart();
}

$('startPick').addEventListener('click', () => $('startFile').click());
$('startDrop').addEventListener('click', () => $('startFile').click());
$('startDrop').addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('startFile').click(); } });
$('startFile').addEventListener('change', (e) => { if (e.target.files[0]) setStart(e.target.files[0]); e.target.value = ''; });
$('startClear').addEventListener('click', () => {
  if (ui.kind === 'video') ui.start = null; else ui.edit = null;
  renderSizes();
  renderStart();
});
$('startDrop').addEventListener('dragover', (e) => { e.preventDefault(); $('startDrop').classList.add('over'); });
$('startDrop').addEventListener('dragleave', () => $('startDrop').classList.remove('over'));
$('startDrop').addEventListener('drop', (e) => {
  e.preventDefault();
  $('startDrop').classList.remove('over');
  const f = e.dataTransfer.files[0];
  if (f) setStart(f);
});

// ---- generate ---------------------------------------------------------------------------------------

function renderGo() {
  const s = set();
  const go = $('goBtn');
  const editing = ui.kind === 'image' && !!ui.edit;
  go.textContent = ui.kind === 'video' ? 'Make video' : editing ? 'Edit image' : 'Make image';
  go.hidden = busy();
  $('cancelBtn').hidden = !busy();
  const why = goBlocked(s, editing);
  go.disabled = !!why;
  $('goWhy').textContent = why;
  $('goWhy').hidden = !why || busy();
}

// why the button cannot run now, in words; '' when it can
function goBlocked(s, editing) {
  if (!s) return 'Choose a model set.';
  if (!ui.engine || !ui.engine.found) return 'stable-diffusion.cpp was not found. Set its folder in Settings.';
  if (!(s.files_ready ?? s.ready)) {
    if (downloading() && ui.download.set === s.id) return 'This model set is downloading.';
    return s.custom ? 'Some files of this model set are missing.' : 'Download this model set first.';
  }
  if (improving()) return 'Wait for Improve prompt to finish.';
  if (ui.kind === 'video' && s.needs_image && !ui.start) return 'Add a start image.';
  if (wantSound() && !s.ffmpeg) {
    if (downloading() && ui.download.set === s.id) return 'FFmpeg is downloading. Wait for it, or turn Sound off.';
    return s.custom ? 'Video with sound needs FFmpeg. Put ffmpeg on the PATH, or turn Sound off.'
      : `Video with sound needs FFmpeg (${fmtBytes(s.left)}). Download it, or turn Sound off.`;
  }
  if (editing && !s.can_edit) return 'This model set cannot edit images.';
  if (editing && !s.edit_ready) return 'Download the file that editing needs first.';
  return '';
}

async function generate() {
  const s = set();
  if (!s) return;
  showErr('genErr', '');
  note('');
  const [w, h] = $('size').value.split('x').map(Number);
  const body = {
    set: s.id, prompt: $('prompt').value, negative: $('negative').value, width: w, height: h,
    steps: $('steps').value, cfg: $('cfg').value, seed: $('seed').value === '' ? -1 : $('seed').value,
  };
  if (ui.kind === 'video') {
    body.frames = $('frames').value;
    body.sound = wantSound();
    body.fps = $('fps').value;
    if (ui.start) body.init_image = ui.start.data;
  } else if (ui.edit) {
    body.ref_image = ui.edit.data;
  }
  $('goBtn').disabled = true;
  try {
    ui.gen = await api('/api/create/generate', body);
    ui.wasBusy = true;
    ui.before = ui.showing;
    ui.showing = null;
    renderRun();
    poll();
  } catch (e) {
    showErr('genErr', e.message);
  }
  renderGo();
}

$('goBtn').addEventListener('click', generate);
async function stop() {
  ui.gen.stopping = true;
  renderRun();
  try { await api('/api/create/cancel', {}); } catch (e) { showErr('genErr', e.message); }
  poll();
}
$('cancelBtn').addEventListener('click', stop);
$('stopBtn').addEventListener('click', stop);
$('prompt').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !$('goBtn').disabled && !$('goBtn').hidden) generate();
});
$('seedRand').addEventListener('click', () => { $('seed').value = ''; });
$('fps').addEventListener('change', () => renderFrames());
$('sound').addEventListener('change', renderGo);

function renderRun() {
  const g = ui.gen;
  const run = busy();
  $('viewRun').hidden = !run;
  renderGo();
  if (!run) return;
  const p = g.progress || {};
  const stage = stageName(g);
  $('runStage').textContent = stage;
  const inStage = p.stage_elapsed_ms != null ? p.stage_elapsed_ms / 1000 : g.stage_elapsed;
  $('runText').textContent = `${fmtClock(inStage)} in this stage · ${fmtClock(g.elapsed)} in all`;
  const [detail, frac] = stageDetail(g);
  $('runDetail').textContent = detail;
  $('runDetail').hidden = !detail;
  $('runSilent').hidden = !(g.silent > 5);
  $('runSilent').textContent = g.silent > 5 ? `No answer from the engine for ${Math.round(g.silent)} s.` : '';
  $('runBar').hidden = frac == null;
  $('runBar').firstElementChild.style.width = `${Math.min(100, 100 * (frac || 0))}%`;
  $('stopBtn').disabled = !!g.stopping;
  $('stopBtn').textContent = g.stopping ? 'Stopping…' : 'Stop';
  $('cancelBtn').disabled = !!g.stopping;
  $('cancelBtn').textContent = g.stopping ? 'Stopping…' : 'Stop';
  const box = $('viewMedia');
  if (g.preview && g.preview.b64) {
    let img = box.querySelector('img.preview');
    if (!img) {
      box.replaceChildren();
      img = el('img', 'preview');
      img.alt = 'Preview of the picture being made';
      box.append(img);
    }
    img.src = `data:image/png;base64,${g.preview.b64}`;
  } else if (!box.querySelector('img.preview')) {
    let w = box.querySelector('.view-wait');
    if (!w) { w = el('div', 'view-wait'); box.replaceChildren(w); }
    const before = !g.stopping && !['sampling', 'vae_decode', 'audio_decode', 'upscaling', 'adetailer', 'encoding'].includes(p.stage);
    w.textContent = `${stage}.` + (before ? ' The preview appears when sampling starts.' : '');
  }
  $('viewInfo').hidden = true;
}

// ---- viewer and gallery -------------------------------------------------------------------------------

function metaText(item) {
  const bits = [item.set_name, `${item.width}×${item.height}`, `${item.steps} steps`, `CFG ${item.cfg}`, `seed ${item.seed}`];
  if (item.kind === 'video') bits.push(`${item.frames} frames at ${item.fps} fps`);
  if (item.kind === 'video' && item.sound) bits.push('with sound');
  if (item.note) bits.push(item.note);
  if (item.edited) bits.push('edited from an image');
  if (item.seconds) bits.push(`made in ${fmtClock(item.seconds)}`);
  return bits.filter(Boolean).join(' · ');
}

// ---- preview popup: the full-size image or video, with the previous and next gallery items -------------

function preview(item) {
  ui.lb = item;
  const box = $('lbMedia');
  box.replaceChildren();
  if (/\.(webm|mp4)$/.test(item.file)) {
    const v = el('video');
    v.src = media(item.file);
    v.controls = true; v.loop = true; v.autoplay = true; v.playsInline = true;
    box.append(v);
  } else {
    const img = el('img');
    img.src = media(item.file);
    img.alt = item.prompt;
    box.append(img);
  }
  $('lbPrompt').textContent = item.prompt;
  $('lbPrompt').title = item.prompt;
  const i = ui.gallery.findIndex((g) => g.file === item.file);
  $('lbMeta').textContent = (i >= 0 ? `${i + 1} of ${ui.gallery.length} · ` : '') + metaText(item);
  $('lbPrev').disabled = i <= 0;
  $('lbNext').disabled = i < 0 || i >= ui.gallery.length - 1;
  if ($('lbVeil').hidden) {
    $('lbVeil').hidden = false;
    $('lbVeil').querySelector('[data-close]').focus();
  }
}

function previewStep(d) {
  if (!ui.lb || $('lbVeil').hidden) return;
  const i = ui.gallery.findIndex((g) => g.file === ui.lb.file);
  const next = ui.gallery[i + d];
  if (next) preview(next);
}

// the image fills the space (letterboxed), so a click on it or on the space around it closes, as on the veil
$('lbMedia').addEventListener('click', (e) => { if (e.target.tagName !== 'VIDEO') $('lbVeil').hidden = true; });
$('lbVeil').querySelector('.lb-box').addEventListener('click', (e) => { if (e.target.classList.contains('lb-box')) $('lbVeil').hidden = true; });
$('lbPrev').addEventListener('click', () => previewStep(-1));
$('lbNext').addEventListener('click', () => previewStep(1));
// a closed popup stops its video
new MutationObserver(() => { if ($('lbVeil').hidden) { $('lbMedia').replaceChildren(); ui.lb = null; } })
  .observe($('lbVeil'), { attributes: true, attributeFilter: ['hidden'] });
document.addEventListener('keydown', (e) => {
  if ($('lbVeil').hidden) return;
  if (e.key === 'ArrowLeft') { e.preventDefault(); previewStep(-1); }
  if (e.key === 'ArrowRight') { e.preventDefault(); previewStep(1); }
});
$('viewMedia').addEventListener('click', (e) => {   // a video's own controls take its clicks: it has a Preview button
  if (ui.showing && e.target.matches('img:not(.preview)')) preview(ui.showing);
});

function show(item) {
  ui.showing = item;
  const box = $('viewMedia');
  box.replaceChildren();
  if (/\.(webm|mp4)$/.test(item.file)) {
    const v = el('video');
    v.src = media(item.file);
    v.controls = true; v.loop = true; v.autoplay = true; v.muted = true; v.playsInline = true;
    box.append(v);
  } else {
    const img = el('img');
    img.src = media(item.file);
    img.alt = item.prompt;
    box.append(img);
  }
  $('viewInfo').hidden = false;
  $('viewPrompt').textContent = item.prompt;
  $('viewMeta').textContent = metaText(item);
  const acts = $('viewActs');
  acts.replaceChildren();
  const btn = (label, fn, cls = 'zb small') => {
    const b = el('button', cls, label);
    b.type = 'button';
    b.addEventListener('click', () => fn(b));
    acts.append(b);
    return b;
  };
  if (item.kind === 'image') {
    btn('Edit', () => editItem(item));
    btn('Animate', () => animate(item));
  }
  btn('Preview', () => preview(item));
  btn('Use settings', () => reuse(item));
  btn('Copy prompt', (b) => copyText(item.prompt, b));
  const del = btn('Delete', async (b) => {
    if (!b.dataset.armed) { b.dataset.armed = '1'; b.textContent = 'Click again to delete'; b.classList.add('danger'); return; }
    await api('/api/create/delete', { file: item.file });
    ui.showing = null;
    $('viewMedia').replaceChildren(el('p', 'zq view-empty', 'Deleted.'));
    $('viewInfo').hidden = true;
    loadGallery();
  });
  del.classList.add('right');
  renderGallery();
}

async function editItem(item) {
  const blob = await (await fetch(media(item.file))).blob();
  ui.kind = 'image';
  localStorage.setItem('create-kind', ui.kind);
  const s = set();
  if (!s || !s.can_edit) {   // choose a set that can edit
    const e = ui.sets.find((x) => x.kind === 'image' && x.can_edit && x.id === item.set) || ui.sets.find((x) => x.kind === 'image' && x.can_edit);
    if (e) { ui.chosen.image = e.id; localStorage.setItem('create-sets', JSON.stringify(ui.chosen)); }
  }
  await setStart(blob);
  renderKind();
  renderSets();
  $('prompt').value = '';
  promptHint();
  $('prompt').focus();
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

async function animate(item) {
  const blob = await (await fetch(media(item.file))).blob();
  ui.kind = 'video';
  localStorage.setItem('create-kind', ui.kind);
  await setStart(blob);
  renderKind();
  renderSets();
  $('prompt').value = '';
  $('prompt').placeholder = 'Describe what happens: the movement, the camera';
  $('prompt').focus();
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function reuse(item) {
  const s = ui.sets.find((x) => x.id === item.set);
  if (s && s.kind !== ui.kind) { ui.kind = s.kind; localStorage.setItem('create-kind', ui.kind); }
  if (s) { ui.chosen[s.kind] = s.id; localStorage.setItem('create-sets', JSON.stringify(ui.chosen)); }
  renderKind();
  renderSets();
  $('prompt').value = item.prompt;
  $('negative').value = item.negative || '';
  $('steps').value = item.steps;
  $('cfg').value = item.cfg;
  $('seed').value = item.seed;
  const v = `${item.width}x${item.height}`;
  if (![...$('size').options].some((o) => o.value === v)) {
    const o = el('option', null, `As before · ${item.width}×${item.height}`);
    o.value = v;
    $('size').prepend(o);
  }
  $('size').value = v;
  if (item.kind === 'video') {
    $('fps').value = item.fps;
    renderFrames();
    if (![...$('frames').options].some((o) => +o.value === +item.frames)) {
      const o = el('option', null, `${item.frames} frames`);
      o.value = String(item.frames);
      $('frames').prepend(o);
    }
    $('frames').value = String(item.frames);
  }
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function renderGallery() {
  const g = $('gallery');
  g.replaceChildren();
  for (const item of ui.gallery) {
    const b = el('button', 'gal-i' + (ui.showing && ui.showing.file === item.file ? ' on' : ''));
    b.type = 'button';
    b.title = item.prompt;
    b.setAttribute('aria-label', `${item.kind === 'video' ? 'Video' : 'Picture'}: ${item.prompt}`);
    if (item.kind === 'video') {
      const v = el('video');
      v.src = `${media(item.file)}#t=0.1`;
      v.muted = true; v.preload = 'metadata'; v.playsInline = true;
      b.append(v, el('span', 'gal-tag', 'Video'));
    } else {
      const img = el('img');
      img.src = media(item.file);
      img.loading = 'lazy';
      img.alt = '';
      b.append(img);
    }
    b.addEventListener('click', () => {
      if (!busy()) show(item);
      preview(item);
    });
    g.append(b);
  }
  $('galEmpty').hidden = ui.gallery.length > 0;
}

$('openOut').addEventListener('click', () => api('/api/create/open', { what: 'outputs' }).catch((e) => showErr('genErr', e.message)));
$('openModels').addEventListener('click', () => api('/api/create/open', { what: 'models' }).catch((e) => showErr('genErr', e.message)));

document.querySelectorAll('#kindSeg .zsegb').forEach((b) => b.addEventListener('click', () => {
  ui.kind = b.dataset.kind;
  localStorage.setItem('create-kind', ui.kind);
  renderKind();
  renderSets();
}));

// ---- settings ---------------------------------------------------------------------------------------

function openVeil(id) {
  $(id).hidden = false;
  const f = $(id).querySelector('input, select, textarea, button:not([data-close])');
  if (f) f.focus();
}
document.querySelectorAll('.veil').forEach((v) => {
  v.addEventListener('click', (e) => { if (e.target === v) v.hidden = true; });
  v.querySelectorAll('[data-close]').forEach((b) => b.addEventListener('click', () => { v.hidden = true; }));
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') document.querySelectorAll('.veil').forEach((v) => { v.hidden = true; });
});

function openSettings() {
  const s = ui.settings || {};
  $('sCreateDir').value = s.create_dir || '';
  $('sCreateDir').placeholder = ui.dirs ? ui.dirs.models : '';
  $('sCreateOut').value = s.create_out || '';
  $('sCreateOut').placeholder = ui.dirs ? ui.dirs.out : '';
  $('sSdArgs').value = s.sd_args || '';
  $('sSdBin').value = s.sd_bin || '';
  $('sMp4').checked = s.create_mp4 !== '0';
  const st = $('sSdStatus');
  st.className = 'status ' + (ui.engine && ui.engine.found ? 'ok' : 'no');
  st.textContent = ui.engine && ui.engine.found ? `Found: ${ui.engine.found}` : 'sd-server not found';
  openVeil('veil');
}
$('settingsBtn').addEventListener('click', openSettings);
document.querySelectorAll('[data-open-settings]').forEach((b) => b.addEventListener('click', openSettings));
document.querySelectorAll('[data-pick-into]').forEach((b) => b.addEventListener('click', async () => {
  const input = $(b.dataset.pickInto);
  try {
    const r = await api('/api/pick', { kind: 'folder', start: input.value || input.placeholder || '' });
    if (r.path) input.value = r.path;
  } catch (e) { input.focus(); }
}));
$('saveSettings').addEventListener('click', async () => {
  await api('/api/settings', {
    create_dir: $('sCreateDir').value.trim(), create_out: $('sCreateOut').value.trim(),
    sd_args: $('sSdArgs').value.trim(), sd_bin: $('sSdBin').value.trim(), create_mp4: $('sMp4').checked ? '1' : '0',
  });
  $('veil').hidden = true;
  await load();
  loadGallery();
});

// ---- custom model set ---------------------------------------------------------------------------------

const SLOT_FOLDER = {
  model: 'checkpoints', diffusion_model: 'diffusion_models', high_noise_diffusion_model: 'diffusion_models',
  llm: 'text_encoders', llm_vision: 'text_encoders', t5xxl: 'text_encoders', clip_l: 'text_encoders',
  clip_g: 'text_encoders', umt5: 'text_encoders', vae: 'vae', tae: 'vae', clip_vision: 'clip_vision',
};
const SLOT_NAME = {
  model: 'Checkpoint (all in one)', diffusion_model: 'Diffusion model', high_noise_diffusion_model: 'High-noise diffusion model',
  llm: 'Text encoder', llm_vision: 'Vision projector', t5xxl: 'Text encoder (T5)', clip_l: 'CLIP-L', clip_g: 'CLIP-G',
  vae: 'VAE', tae: 'Tiny VAE', clip_vision: 'CLIP vision',
};
let catalog = null;

async function openCustom() {
  openVeil('setVeil');
  showErr('csErr', '');
  $('csSave').disabled = true;
  const body = $('csBody');
  body.replaceChildren(el('p', 'zq', 'Reading the models folder…'));
  try {
    catalog = await api('/api/create/catalog');
  } catch (e) {
    body.replaceChildren();
    showErr('csErr', e.message);
    return;
  }
  const field = (label, node) => {
    body.append(el('label', 'set-l', label), node);
    return node;
  };
  body.replaceChildren();
  const name = field('Name', el('input', 'zin'));
  name.id = 'csName';
  name.placeholder = 'e.g. My SDXL model';
  const kind = field('Makes', el('select', 'zin'));
  kind.id = 'csKind';
  for (const k of ['image', 'video']) { const o = el('option', null, k === 'image' ? 'Images' : 'Videos'); o.value = k; kind.append(o); }
  kind.value = ui.kind;
  const recipe = field('Model family (recipe)', el('select', 'zin'));
  recipe.id = 'csRecipe';
  for (const r of catalog.recipes) { const o = el('option', null, r.name || r.id); o.value = r.id; recipe.append(o); }
  const slots = el('div', 'cs-slots');
  body.append(slots);
  const lora = field('LoRA (optional)', el('select', 'zin'));
  lora.id = 'csLora';
  const loraMul = field('LoRA strength', el('input', 'zin num'));
  loraMul.id = 'csLoraMul';
  loraMul.type = 'number'; loraMul.step = '0.05'; loraMul.value = '1';
  const opts = el('div', 'grid cs-grid');
  const num = (label, id, val) => {
    const l = el('label', 'f');
    const i = el('input', 'zin num');
    i.id = id; i.type = 'number'; i.value = val ?? '';
    l.append(el('span', null, label), i);
    opts.append(l);
    return i;
  };
  body.append(el('span', 'set-l', 'Defaults'), opts);
  const needs = el('label', 'check');
  const needsBox = el('input');
  needsBox.type = 'checkbox'; needsBox.id = 'csNeeds';
  needs.append(needsBox, el('span', null, 'Needs a start image (image-to-video models)'));
  body.append(needs);

  const fill = () => {
    const r = catalog.recipes.find((x) => x.id === recipe.value) || {};
    slots.replaceChildren();
    for (const sl of r.slots || []) {
      const folder = SLOT_FOLDER[sl.id];
      if (!folder) continue;
      const sel = el('select', 'zin');
      sel.dataset.slot = sl.id;
      const none = el('option', null, sl.required ? 'Choose a file' : 'None');
      none.value = '';
      sel.append(none);
      for (const f of catalog.files.filter((f) => f.id.startsWith(folder + '/'))) {
        const o = el('option', null, f.name || f.id);
        o.value = f.id;
        sel.append(o);
      }
      const label = `${sl.label || SLOT_NAME[sl.id] || sl.id}${sl.required ? '' : ' (optional)'} · ${folder}`;
      slots.append(el('label', 'set-l', label), sel);
      sel.addEventListener('change', check);
    }
    lora.replaceChildren(el('option', null, 'None'));
    lora.firstChild.value = '';
    for (const f of catalog.files.filter((f) => f.id.startsWith('loras/'))) {
      const o = el('option', null, f.name || f.id); o.value = f.id; lora.append(o);
    }
    const d = r.defaults || {};
    opts.replaceChildren();
    num('Steps', 'csSteps', d.steps);
    num('CFG', 'csCfg', d.cfg_scale);
    num('Width', 'csW', d.width);
    num('Height', 'csH', d.height);
    if (kind.value === 'video') { num('Frames', 'csFrames', d.video_frames); num('FPS', 'csFps', d.fps); }
    needsBox.checked = /i2v|flf2v|img2vid/i.test(r.id || '');
    check();
  };
  const check = () => {
    const r = catalog.recipes.find((x) => x.id === recipe.value) || {};
    const missing = (r.slots || []).filter((sl) => sl.required && SLOT_FOLDER[sl.id]
      && !slots.querySelector(`[data-slot="${sl.id}"]`).value);
    $('csSave').disabled = !name.value.trim() || missing.length > 0;
  };
  recipe.addEventListener('change', fill);
  kind.addEventListener('change', fill);
  name.addEventListener('input', check);
  if (!catalog.files.length) showErr('csErr', `No model files yet. Put them in ${ui.dirs.models}, in the folder for each kind of file.`);
  fill();
  name.focus();
}

$('newSet').addEventListener('click', openCustom);
$('csSave').addEventListener('click', async () => {
  const slots = {};
  $('csBody').querySelectorAll('[data-slot]').forEach((s) => { if (s.value) slots[s.dataset.slot] = s.value; });
  const val = (id) => ($(id) ? $(id).value : '');
  const body = {
    name: $('csName').value.trim(), kind: $('csKind').value, recipe: $('csRecipe').value, slots,
    loras: $('csLora').value ? [{ path: $('csLora').value, multiplier: +$('csLoraMul').value || 1 }] : [],
    defaults: { steps: val('csSteps'), cfg: val('csCfg'), width: val('csW'), height: val('csH'),
      frames: val('csFrames'), fps: val('csFps') },
    needs_image: $('csNeeds').checked,
  };
  try {
    const s = await api('/api/create/sets', body);
    ui.chosen[s.kind] = s.id;
    ui.kind = s.kind;
    localStorage.setItem('create-sets', JSON.stringify(ui.chosen));
    localStorage.setItem('create-kind', ui.kind);
    $('setVeil').hidden = true;
    await load();
  } catch (e) { showErr('csErr', e.message); }
});

// ---- start ------------------------------------------------------------------------------------------

load().then(loadGallery).catch((e) => showErr('genErr', e.message));

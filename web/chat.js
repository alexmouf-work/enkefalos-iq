/* Infer: chats with a local model. Sidebar, threads that stream, tools, approvals, projects, workspaces, memory. */
'use strict';

wireTheme();

const S = {
  state: null,          // /api/infer/state
  chats: [],
  route: { view: 'new' },
  chat: null,           // the open chat
  rows: [],             // its messages
  nodes: new Map(),     // message id -> DOM node
  live: null,           // the running turn: { floor, n, abort, status, started }
  atts: [],             // files waiting in the composer
  draftRepos: [],       // workspaces chosen before a new chat exists
  draftProject: null,
  follow: true,
  searchSeq: 0,
};

// ---- small helpers ------------------------------------------------------------------------------

function clear(n) { while (n.firstChild) n.firstChild.remove(); return n; }
function btn(text, cls = 'zb', onClick) {
  const b = el('button', cls, text);
  b.type = 'button';
  if (onClick) b.addEventListener('click', onClick);
  return b;
}
function tag(text, cls = '') { return el('span', `t ${cls}`.trim(), text); }
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }
function shortPath(p) { return (p || '').split(/[\\/]/).filter(Boolean).slice(-2).join('/'); }
function modelName(p) { return (p || '').split(/[\\/]/).pop().replace(/\.gguf$/i, ''); }
function toast(text) {
  const t = el('div', 'err-l toast', text);
  Object.assign(t.style, { position: 'fixed', left: '50%', bottom: '24px', transform: 'translateX(-50%)', zIndex: 80, maxWidth: '90vw' });
  document.body.append(t);
  setTimeout(() => t.remove(), 5000);
}

// ---- menus --------------------------------------------------------------------------------------

let openMenu = null;
function closeMenu() { if (openMenu) { openMenu.remove(); openMenu = null; } }
function menu(anchor, items, { align = 'left', above = false } = {}) {
  closeMenu();
  const m = el('div', 'menu');
  m.setAttribute('role', 'menu');
  for (const it of items) {
    if (it === '-') { m.append(el('hr')); continue; }
    if (it.label && !it.run) { m.append(el('div', 'menu-l', it.label)); continue; }
    const b = el('button', it.cls || '');
    b.type = 'button';
    b.setAttribute('role', 'menuitem');
    if (it.icon) b.append(icon(it.icon));
    const t = el('span', 'mi');
    t.append(el('b', null, it.text));
    if (it.sub) t.append(el('span', 'sub', it.sub));
    b.append(t);
    if (it.on) { b.classList.add('on'); b.append(icon('check')); }
    b.addEventListener('click', (e) => { e.stopPropagation(); closeMenu(); it.run(); });
    m.append(b);
  }
  m.anchor = anchor;   // the click that opened the menu also reaches the document: it must not close it
  document.body.append(m);
  const r = anchor.getBoundingClientRect();
  const w = m.offsetWidth, h = m.offsetHeight;
  let x = align === 'right' ? r.right - w : r.left;
  x = Math.max(8, Math.min(x, innerWidth - w - 8));
  let y = above || r.bottom + h + 8 > innerHeight ? r.top - h - 6 : r.bottom + 6;
  m.style.left = `${x}px`;
  m.style.top = `${Math.max(8, y)}px`;
  openMenu = m;
  setTimeout(() => m.querySelector('button')?.focus(), 0);
  return m;
}
document.addEventListener('click', (e) => {
  if (openMenu && !openMenu.contains(e.target) && !(openMenu.anchor && openMenu.anchor.contains(e.target))) closeMenu();
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') { closeMenu(); if (!$('settingsVeil').hidden) closeSettings(); if (S.hubUi) S.hubUi.close(); }
});

function ask(title, { value = '', placeholder = '', okText = 'Save', multiline = false, danger = false, text = '' } = {}) {
  return new Promise((resolve) => {
    const veil = el('div', 'veil');
    const d = el('div', 'dialog zcard');
    const h = el('div', 'dialog-h');
    h.append(el('h2', null, title));
    d.append(h);
    if (text) d.append(el('p', 'zq', text));
    let input = null;
    if (value !== null) {
      input = el(multiline ? 'textarea' : 'input', 'zin');
      input.value = value;
      input.placeholder = placeholder;
      if (multiline) input.rows = 6;
      d.append(input);
    }
    const f = el('div', 'dialog-f');
    const done = (v) => { veil.remove(); resolve(v); };
    f.append(btn('Cancel', 'zb', () => done(null)), btn(okText, danger ? 'zb danger' : 'zb zgo', () => done(input ? input.value : true)));
    d.append(f);
    veil.append(d);
    veil.addEventListener('click', (e) => { if (e.target === veil) done(null); });
    d.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') done(null);
      if (e.key === 'Enter' && !multiline && input) { e.preventDefault(); done(input.value); }
    });
    document.body.append(veil);
    (input || f.lastChild).focus();
    if (input && !multiline) input.select();
  });
}

// ---- state and the model chip -------------------------------------------------------------------

async function loadState() {
  if (!S.hub) pollHub();
  try {
    S.state = await api('/api/infer/state');
  } catch (e) {
    return;
  }
  renderChip();
  renderSideTools();
  return S.state;
}
let statePoll = null;
function pollState() {
  clearTimeout(statePoll);
  const loading = S.state && S.state.runtime.state === 'loading';
  statePoll = setTimeout(async () => { await loadState(); pollState(); }, loading ? 1000 : 8000);
}

function currentModel() {
  return (S.chat && S.chat.model) || (S.state && S.state.settings.model) || '';
}

function renderChip() {
  const chip = clear($('runtimeChip'));
  const rt = S.state.runtime;
  const d = el('i', `dot ${rt.state}`);
  let text;
  if (!S.state.server_found) text = 'Set up llama.cpp';
  else if (rt.state === 'ready') text = modelName(rt.model);
  else if (rt.state === 'loading') text = `${rt.phase || 'Loading'} · ${fmtClock(rt.elapsed)}`;
  else if (rt.state === 'failed') text = 'Model did not load';
  else text = currentModel() ? `${modelName(currentModel())} · not loaded` : 'Choose a model';
  chip.append(d, el('span', null, text), icon('up'));
  chip.title = rt.error || text;
}
$('runtimeChip').addEventListener('click', (e) => modelMenu(e.currentTarget, true));

function modelMenu(anchor, above, onPick) {
  const st = S.state;
  const items = [];
  if (!st.server_found) {
    items.push({ icon: 'info', text: 'llama.cpp not found', sub: 'Set its programs folder', run: () => openSettings('model') });
  }
  if (st.runtime.state === 'failed') items.push({ icon: 'info', text: 'Last load failed', sub: st.runtime.error.slice(0, 140), cls: 'danger', run: () => openSettings('model') });
  items.push({ label: 'Models' });
  if (!st.models.length) items.push({ icon: 'folder', text: 'No models found', sub: 'Set a models folder', run: () => openSettings('model') });
  const cur = currentModel();
  for (const m of st.models) {
    const loaded = st.runtime.model === m.path && st.runtime.state === 'ready';
    items.push({
      icon: 'spark', text: m.name, on: m.path === cur,
      sub: [fmtParams(m.params) && `${fmtParams(m.params)} weights`, m.precision, fmtBytes(m.bytes), loaded ? 'loaded' : ''].filter(Boolean).join(' · '),
      run: () => (onPick ? onPick(m.path) : chooseModel(m.path)),
    });
  }
  items.push('-');
  if (st.runtime.state === 'ready' || st.runtime.state === 'loading') {
    items.push({ icon: 'x', text: 'Unload the model', sub: 'Frees its memory', run: async () => { await api('/api/infer/unload', {}); loadState(); } });
  }
  const dl = S.hub;
  if (dl && dl.state === 'downloading') {
    const pct = dl.total ? Math.floor((100 * dl.done) / dl.total) : 0;
    items.push({ icon: 'dl', text: `Downloading ${dl.name}`, sub: `${pct}% · ${fmtBytes(dl.done)} of ${fmtBytes(dl.total)}`, run: () => openHub() });
  }
  items.push({ icon: 'dl', text: 'Download from Hugging Face…', run: () => openHub() });
  items.push({ icon: 'folder', text: 'Models folder…', run: () => openSettings('model') });
  menu(anchor, items, { above });
}

async function chooseModel(path) {
  try {
    if (S.chat) await api(`/api/chats/${S.chat.id}`, { model: path });
    if (S.chat) S.chat.model = path;
    await api('/api/infer/load', { model: path });
  } catch (e) { toast(e.message); }
  await loadState();
  pollState();
  if (S.route.view === 'chat' || S.route.view === 'new') renderComposerChips();
}

// ---- download a model from Hugging Face -----------------------------------------------------------

const FIT = {
  gpu: ['Fits on the graphics card', 't-green'],
  split: ['Graphics card and memory', 't-yel'],
  cpu: ['Memory only', 't-yel'],
  too_big: ['Too large for this computer', 't-red'],
};

let hubPoll = null;
async function pollHub() {
  clearTimeout(hubPoll);
  try { S.hub = await api('/api/infer/hub'); } catch (e) { return; }
  if (S.hubUi) renderHubStatus();
  if (S.hub.state === 'downloading') hubPoll = setTimeout(pollHub, 1000);
  else if (S.hubWasRunning) { S.hubWasRunning = false; loadState(); }
  if (S.hub.state === 'downloading') S.hubWasRunning = true;
}

function openHub(start) {
  if (S.hubUi) return;
  const veil = el('div', 'veil');
  const d = el('div', 'dialog zcard wide hub');
  d.setAttribute('role', 'dialog');
  d.setAttribute('aria-modal', 'true');
  const h = el('div', 'dialog-h');
  h.append(el('h2', null, 'Download from Hugging Face'));
  const x = iconButton('x', 'Close');
  h.append(x);
  const row = el('div', 'field-row');
  const q = el('input', 'zin');
  q.placeholder = 'Search, or paste owner/name';
  q.spellcheck = false;
  const go = btn('Search', 'zb');
  row.append(q, go);
  const status = el('div', 'hub-status');
  const body = el('div', 'hub-body');
  const where = el('p', 'zq small hub-where');
  d.append(h, row, status, body, where);
  veil.append(d);
  document.body.append(veil);
  const close = () => { veil.remove(); S.hubUi = null; };
  S.hubUi = { veil, q, body, status, where, close };
  x.addEventListener('click', close);
  veil.addEventListener('click', (e) => { if (e.target === veil) close(); });
  const run = () => {
    const v = q.value.trim();
    if (!v) return;
    if (/^(https:\/\/huggingface\.co\/)?[\w.-]+\/[\w.-]+\/?$/.test(v)) hubFiles(v.replace(/^https:\/\/huggingface\.co\//, '').replace(/\/$/, ''));
    else hubSearch(v);
  };
  go.addEventListener('click', run);
  q.addEventListener('keydown', (e) => { if (e.key === 'Enter') run(); });
  q.focus();
  body.append(el('p', 'zq hub-hint', 'Search for a model, for example "abliterated GGUF", or paste a name like owner/name. Only repositories with GGUF files are listed.'));
  pollHub();
  if (start) { q.value = start; run(); }
}

function hubBusy(text) {
  const b = clear(S.hubUi.body);
  const r = el('div', 'hub-wait');
  r.append(loader(), el('span', 'zq', text));
  b.append(r);
}

async function hubSearch(text) {
  if (!S.hubUi) return;
  hubBusy('Searching…');
  let r;
  try { r = await api('/api/infer/hub/search', { q: text }); } catch (e) { return hubError(e.message); }
  if (!S.hubUi) return;
  const b = clear(S.hubUi.body);
  if (!r.results.length) { b.append(el('p', 'zq hub-hint', 'Nothing found. Try other words.')); return; }
  const list = el('div', 'zcard hub-list');
  for (const m of r.results) {
    const it = el('button', 'zli hub-item');
    it.type = 'button';
    const t = el('div', 'zli-t');
    t.append(el('b', null, m.repo), el('span', null,
      [`${fmtCount(m.downloads)} downloads`, `${fmtCount(m.likes)} likes`, m.updated && `updated ${m.updated}`].filter(Boolean).join(' · ')));
    it.append(t, icon('right'));
    it.addEventListener('click', () => hubFiles(m.repo, text));
    list.append(it);
  }
  b.append(list);
}

function fmtCount(n) {
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(0)}k`;
  return String(n || 0);
}

function hubError(text) {
  if (!S.hubUi) return;
  const b = clear(S.hubUi.body);
  b.append(el('p', 'err', text));
}

async function hubFiles(repo, back) {
  if (!S.hubUi) return;
  hubBusy(`Reading ${repo}…`);
  let r;
  try { r = await api('/api/infer/hub/files', { repo }); } catch (e) { return hubError(e.message); }
  if (!S.hubUi) return;
  const b = clear(S.hubUi.body);
  const head = el('div', 'hub-head');
  if (back) head.append(btn('Back', 'zb small', () => hubSearch(back)));
  const t = el('div', 'hub-title');
  const a = el('a', null, r.repo);
  a.href = r.card;
  a.target = '_blank';
  a.rel = 'noopener';
  t.append(a);
  const facts = [r.params && `${fmtParams(r.params)} weights`, r.architecture].filter(Boolean);
  const mine = [r.vram ? `${fmtBytes(r.vram)} graphics card` : 'no graphics card found', r.ram && `${fmtBytes(r.ram)} memory`].filter(Boolean);
  t.append(el('span', 'zq', facts.join(' · ')));
  t.append(el('span', 'zq', 'This computer: ' + mine.join(', ')));
  head.append(t);
  b.append(head);
  const list = el('div', 'zcard hub-list');
  for (const c of r.choices) {
    const row = el('div', 'zli');
    const tt = el('div', 'zli-t');
    tt.append(el('b', null, c.quant), el('span', null,
      [fmtBytes(c.bytes), c.lookup ? `${fmtBytes(c.lookup)} of it is a lookup table, read as needed` : '',
        c.parts > 1 ? `${c.parts} parts` : '', c.folder, !c.complete ? 'parts missing' : ''].filter(Boolean).join(' · ')));
    const f = FIT[c.fit] || FIT.split;
    row.append(tt, tag(f[0], f[1]));
    const dl = btn('Download', c.fit === 'too_big' ? 'zb' : 'zb zgo', async () => {
      dl.disabled = true;
      try { S.hub = await api('/api/infer/hub/download', { repo: r.repo, choice: c.key }); } catch (err) { toast(err.message); }
      dl.disabled = false;
      pollHub();
    });
    dl.disabled = !c.complete;
    row.append(dl);
    list.append(row);
  }
  b.append(list);
}

function renderHubStatus() {
  const u = S.hubUi;
  const h = S.hub;
  clear(u.status);
  u.where.textContent = h.models_dir ? `Models go to ${h.models_dir}. You can change the models folder in Settings.` : '';
  if (!h || h.state === 'idle') return;
  const box = el('div', 'zcard hub-dl');
  const top = el('div', 'hub-dl-t');
  const title = el('b', null, h.name || h.repo);
  const pct = h.total ? Math.floor((100 * h.done) / h.total) : 0;
  let sub = '';
  if (h.state === 'downloading') {
    sub = `${fmtBytes(h.done)} of ${fmtBytes(h.total)}${h.rate ? ` · ${fmtBytes(h.rate)}/s` : ''}${h.left ? ` · ${fmtShortLeft(h.left)} left` : ''}`;
  } else if (h.state === 'done') sub = 'Downloaded. It is in the model list.';
  else if (h.state === 'cancelled') sub = 'Cancelled. Download it again to carry on where it stopped.';
  else if (h.state === 'failed') sub = h.error || 'The download stopped.';
  const tx = el('div', 'zli-t');
  tx.append(title, el('span', h.state === 'failed' ? 'err-l' : null, sub));
  top.append(tx);
  if (h.state === 'downloading') top.append(btn('Cancel', 'zb', async () => { await api('/api/infer/hub/cancel', {}); pollHub(); }));
  if (h.state === 'done' && h.path) top.append(btn('Load it', 'zb zgo', async () => {
    const veil = u.veil; veil.remove(); S.hubUi = null; await loadState(); chooseModel(h.path);
  }));
  box.append(top);
  if (h.state === 'downloading') {
    const bar = el('div', 'bar live');
    const i = el('i');
    i.style.width = `${pct}%`;
    bar.append(i);
    box.append(bar);
  }
  u.status.append(box);
}

function fmtShortLeft(s) {
  if (s < 90) return `${Math.max(1, Math.round(s))} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  return `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
}

// ---- sidebar ------------------------------------------------------------------------------------

function renderSideTools() {
  const t = clear($('sideTools'));
  const th = iconButton('moon', 'Switch theme');
  th.setAttribute('data-theme-toggle', '');
  th.addEventListener('click', () => switchTheme(th, () => applyTheme(document.documentElement.classList.contains('light') ? 'dark' : 'light')));
  const set = iconButton('more', 'Settings');
  set.addEventListener('click', () => openSettings());
  t.append(th, set);
  applyTheme(localStorage.getItem('quantizer-theme') || 'system');
}

function renderNav() {
  const nb = clear($('newChat'));
  nb.append(icon('plus'), el('span', null, 'New chat'));
  const nav = clear($('sideNav'));
  const items = [['projects', 'Projects', 'folder'], ['workspaces', 'Workspaces', 'codei'], ['memory', 'Memory', 'brain']];
  for (const [view, text, ic] of items) {
    const a = el('a', `nav-i${S.route.view === view || (view === 'projects' && S.route.view === 'project') ? ' on' : ''}`);
    a.href = `#/${view}`;
    a.append(icon(ic), el('span', null, text));
    nav.append(a);
  }
}
$('newChat').addEventListener('click', () => { S.draftProject = null; S.draftRepos = []; location.hash = '#/new'; closeSideOnPhone(); });

async function refreshChats() {
  try { S.chats = (await api('/api/chats')).chats; } catch (e) { return; }
  if (!$('search').value.trim()) renderChatList();
}

function renderChatList() {
  const list = clear($('sideList'));
  const busy = new Set((S.state && S.state.busy) || []);
  if (S.live && S.chat) busy.add(S.chat.id);
  let group = null;
  for (const c of S.chats) {
    const g = dayGroup(c.updated);
    if (g !== group) { list.append(el('div', 'side-g', g)); group = g; }
    const a = el('a', `side-c${S.chat && S.chat.id === c.id && S.route.view === 'chat' ? ' on' : ''}`);
    a.href = `#/c/${c.id}`;
    a.append(el('span', null, c.title || 'New chat'));
    if (busy.has(c.id)) a.append(el('i', 'busy-dot'));
    a.addEventListener('click', closeSideOnPhone);
    list.append(a);
  }
  if (!S.chats.length) list.append(el('div', 'side-g', 'No chats yet'));
}

$('search').addEventListener('input', debounce(async () => {
  const q = $('search').value.trim();
  if (!q) { renderChatList(); return; }
  const seq = ++S.searchSeq;
  const { results } = await api(`/api/search?q=${encodeURIComponent(q)}`);
  if (seq !== S.searchSeq) return;
  const list = clear($('sideList'));
  list.append(el('div', 'side-g', results.length ? 'Results' : 'No matches'));
  for (const r of results) {
    const a = el('a', 'side-hit');
    a.href = `#/c/${r.chat_id}`;
    const sn = el('span');
    sn.innerHTML = esc(r.snippet || '').replace(/\[(.*?)\]/g, '<b style="display:inline;color:var(--t1)">$1</b>');
    a.append(el('b', null, r.title || 'New chat'), sn);
    list.append(a);
  }
}, 250));

function closeSideOnPhone() { $('shell').classList.remove('side-open'); }
function sideToggle() {
  const b = iconButton('sidebar', 'Show or hide the sidebar', 'zb zib sm');
  b.addEventListener('click', () => {
    if (innerWidth <= 860) $('shell').classList.toggle('side-open');
    else $('shell').classList.toggle('no-side');
  });
  return b;
}

// ---- routing ------------------------------------------------------------------------------------

function parseRoute() {
  const h = location.hash.replace(/^#\/?/, '');
  let m;
  if ((m = h.match(/^c\/(\w+)/))) return { view: 'chat', id: m[1] };
  if ((m = h.match(/^p\/(\w+)/))) return { view: 'project', id: m[1] };
  if (['projects', 'workspaces', 'memory'].includes(h)) return { view: h };
  return { view: 'new' };
}

async function route() {
  const r = parseRoute();
  if (S.live && !(r.view === 'chat' && S.chat && r.id === S.chat.id)) detachLive();
  S.route = r;
  renderNav();
  renderChatList();
  if (r.view === 'chat') return openChat(r.id);
  S.chat = null;
  if (r.view === 'new') return renderNew();
  if (r.view === 'projects') return renderProjects();
  if (r.view === 'project') return renderProject(r.id);
  if (r.view === 'workspaces') return renderWorkspaces();
  if (r.view === 'memory') return renderMemory();
}
window.addEventListener('hashchange', route);

// ---- the top bar --------------------------------------------------------------------------------

function renderBar(title, extra = []) {
  const bar = clear($('bar'));
  const t = el('div', 'topbar-t');
  t.append(sideToggle());
  if (title instanceof Node) t.append(title); else t.append(el('h1', null, title));
  bar.append(t, ...extra);
}

function chatBar() {
  const c = S.chat;
  const h = el('h1', null, c.title || 'New chat');
  h.title = 'Rename';
  h.addEventListener('click', () => renameChat());
  const wrap = el('div', 'topbar-t-in');
  wrap.style.cssText = 'display:flex;align-items:center;gap:8px;min-width:0';
  wrap.append(h);
  if (c.project) {
    const p = el('a', 't t-acc', c.project.name);
    p.href = `#/p/${c.project.id}`;
    p.style.textDecoration = 'none';
    wrap.append(p);
  }
  const extra = [];
  const ctx = el('div', 'ctx');
  ctx.id = 'ctx';
  extra.push(ctx);
  const changed = (c.workspaces || []).filter((w) => w.changed > 0);
  if (changed.length) {
    const b = btn('', 'chip', () => showChanges(changed));
    b.append(icon('branch'), el('span', null, `${changed.reduce((a, w) => a + w.changed, 0)} changed`));
    b.title = 'Changes in the workspace';
    extra.push(b);
  }
  if (c.inside !== 'allow' || c.outside !== 'ask' || (c.grants || []).length) {
    const tg = tag(c.outside === 'allow' || (c.grants || []).includes('outside') ? 'Edits anywhere' : c.inside !== 'allow' ? 'Asks first' : 'Custom', 't-yel');
    extra.push(tg);
  }
  const more = iconButton('more', 'Chat options', 'zb zib sm');
  more.addEventListener('click', () => chatMenu(more));
  extra.push(more);
  renderBar(wrap, extra);
  updateCtx();
}

function updateCtx(used, limit) {
  const box = $('ctx');
  if (!box) return;
  if (used == null) {
    const last = [...S.rows].reverse().find((m) => m.role === 'assistant' && m.meta && m.meta.context);
    if (last) { used = last.meta.context; limit = last.meta.limit; }
  }
  clear(box);
  if (!used || !limit) return;
  const f = Math.min(1, used / limit);
  const b = el('div', 'bar');
  const i = el('i');
  i.style.width = `${(f * 100).toFixed(1)}%`;
  b.append(i);
  box.classList.toggle('warm', f > 0.75);
  box.append(b, el('span', null, `${fmtTokens(used)} / ${fmtTokens(limit)}`));
  box.title = `Context: ${used.toLocaleString()} of ${limit.toLocaleString()} tokens. The chat compacts when it is nearly full.`;
}

function chatMenu(anchor) {
  const c = S.chat;
  const grants = new Set(c.grants || []);
  const outsideOn = c.outside === 'allow' || grants.has('outside');
  menu(anchor, [
    { icon: 'pencil', text: 'Rename', run: renameChat },
    { icon: 'folder', text: 'Move to a project', run: () => moveChat(anchor) },
    { icon: 'notes', text: 'Compact now', sub: 'Summarize the chat to free the context', run: compactNow },
    '-',
    { label: 'In the workspace' },
    { icon: 'check', text: 'Edit and run without asking', on: c.inside === 'allow', run: () => setPerm({ inside: 'allow' }) },
    { icon: 'info', text: 'Ask before edits and commands', on: c.inside !== 'allow', run: () => setPerm({ inside: 'ask' }) },
    { label: 'Outside the workspace' },
    { icon: 'info', text: 'Ask first', on: !outsideOn, run: () => setPerm({ outside: 'ask', grants: [...grants].filter((g) => g !== 'outside') }) },
    { icon: 'check', text: 'Allow without asking', on: outsideOn, run: () => setPerm({ outside: 'allow' }) },
    ...([...grants].some((g) => g.startsWith('mcp:')) ? [{ icon: 'plug', text: 'Ask again for tool servers', run: () => setPerm({ grants: [...grants].filter((g) => !g.startsWith('mcp:')) }) }] : []),
    '-',
    { icon: 'bin', text: 'Delete chat', cls: 'danger', run: deleteChat },
  ], { align: 'right' });
}

async function setPerm(fields) {
  const v = await api(`/api/chats/${S.chat.id}`, fields);
  S.chat = v.chat;
  chatBar();
}
async function renameChat() {
  const t = await ask('Rename chat', { value: S.chat.title || '' });
  if (t == null) return;
  const v = await api(`/api/chats/${S.chat.id}`, { title: t.trim() });
  S.chat = v.chat;
  chatBar();
  refreshChats();
}
async function moveChat(anchor) {
  const { projects } = await api('/api/projects');
  menu(anchor, [
    { icon: 'x', text: 'No project', on: !S.chat.project_id, run: () => doMove(null) },
    ...projects.map((p) => ({ icon: 'folder', text: p.name, on: S.chat.project_id === p.id, run: () => doMove(p.id) })),
  ], { align: 'right' });
}
async function doMove(pid) {
  const v = await api(`/api/chats/${S.chat.id}`, { project_id: pid });
  S.chat = v.chat;
  chatBar();
}
async function deleteChat() {
  const ok = await ask('Delete this chat?', { value: null, okText: 'Delete', danger: true, text: 'Its messages are deleted. Memories it saved stay.' });
  if (!ok) return;
  await api(`/api/chats/${S.chat.id}/delete`, {});
  S.chat = null;
  await refreshChats();
  location.hash = '#/new';
}
async function compactNow() {
  try {
    await api(`/api/chats/${S.chat.id}/compact`, {});
    attachLive({ floor: Infinity, n: 0 });
  } catch (e) { toast(e.message); }
}

// ---- the chat view ------------------------------------------------------------------------------

function chatScaffold(empty) {
  const view = clear($('view'));
  const thread = el('div', 'thread');
  thread.id = 'thread';
  const inner = el('div', 'thread-in');
  inner.id = 'threadIn';
  thread.append(inner);
  const live = el('div', 'live-row');
  live.id = 'liveRow';
  live.hidden = true;
  const jump = btn('', 'zb jump', () => { S.follow = true; scrollDown(true); });
  jump.id = 'jump';
  jump.hidden = true;
  jump.append(icon('down'), el('span', null, 'Latest'));
  const comp = composer();
  if (empty) {
    const e = el('div', 'empty');
    const h = el('div', 'empty-h');
    const img = el('img');
    img.src = '/logo-256.png'; img.srcset = '/logo-256.png 1x, /logo-512.png 2x'; img.width = 96; img.height = 96; img.alt = '';
    const stand = el('span', 'logo-stand');
    stand.append(img);
    h.append(stand, el('h1', null, S.draftProject ? S.draftProject.name : 'New chat'));
    e.append(h, comp);
    view.append(e);
  } else {
    view.append(thread, jump, live, comp);
    thread.addEventListener('scroll', () => {
      const near = thread.scrollHeight - thread.scrollTop - thread.clientHeight < 80;
      S.follow = near;
      $('jump').hidden = near;
    });
  }
  wireDrop(view);
}

async function renderNew() {
  renderBar(S.draftProject ? S.draftProject.name : 'New chat');
  chatScaffold(true);
  $('input').focus();
}

async function openChat(id) {
  let v;
  try { v = await api(`/api/chats/${id}`); } catch (e) {
    renderBar('Chat not found');
    clear($('view')).append(el('div', 'empty', 'This chat was not found.'));
    return;
  }
  if (S.route.view !== 'chat' || S.route.id !== id) return;
  S.chat = v.chat;
  S.rows = v.messages;
  S.atts = [];
  chatBar();
  chatScaffold(false);
  renderChatList();
  if (v.turn) {
    S.rows = S.rows.filter((m) => m.id < v.turn.floor);
    renderThread();
    attachLive({ floor: v.turn.floor, n: 0 });
  } else {
    renderThread();
  }
  S.follow = true;
  scrollDown(true);
  $('input').focus();
}

// a summary sits after the last message it covers
const placeKey = (m) => (m.role === 'summary' ? ((m.meta && m.meta.upto) ?? m.id) + 0.5 : m.id);
function coveredUpTo() {
  const s = [...S.rows].reverse().find((r) => r.role === 'summary');
  return s ? ((s.meta && s.meta.upto) ?? s.id) : -1;
}

function renderThread() {
  clear($('threadIn'));
  S.nodes.clear();
  S.rows.sort((a, b) => placeKey(a) - placeKey(b));
  for (const m of S.rows) addNode(m);
  markTurnEnds();
}

function scrollDown(force) {
  const t = $('thread');
  if (!t) return;
  if (force || S.follow) t.scrollTop = t.scrollHeight;
}

function addNode(m) {
  let n;
  if (m.role === 'user') n = userNode(m);
  else if (m.role === 'assistant') n = aiNode(m);
  else if (m.role === 'tool') n = toolNode(m);
  else if (m.role === 'summary') n = summaryNode(m);
  else return null;
  n.dataset.id = m.id;
  S.nodes.set(m.id, n);
  $('threadIn').append(n);
  return n;
}

function replaceNode(m) {
  const old = S.nodes.get(m.id);
  const i = S.rows.findIndex((r) => r.id === m.id);
  if (i >= 0) S.rows[i] = m; else S.rows.push(m);
  if (!old) return addNode(m);
  const wasOpen = old.classList.contains('open');
  const n = m.role === 'tool' ? toolNode(m, wasOpen) : m.role === 'assistant' ? aiNode(m) : m.role === 'user' ? userNode(m) : summaryNode(m);
  n.dataset.id = m.id;
  old.replaceWith(n);
  S.nodes.set(m.id, n);
  return n;
}

// which assistant rows end a turn: they get the copy and retry buttons
function markTurnEnds() {
  const rows = S.rows;
  let lastEnd = null;
  rows.forEach((m, i) => {
    if (m.role !== 'assistant') return;
    let j = i + 1;
    while (j < rows.length && rows[j].role === 'tool') j++;
    const end = (j >= rows.length || rows[j].role === 'user' || rows[j].role === 'summary') && !(m.tool_calls || []).length;
    const node = S.nodes.get(m.id);
    if (!node) return;
    const acts = node.querySelector('.msg-acts');
    if (acts) acts.hidden = !end || (m.meta && m.meta.state === 'streaming');
    node.classList.remove('last');
    if (end) lastEnd = node;
  });
  const latest = rows[rows.length - 1];
  for (const m of rows) {
    const p = m.role === 'assistant' && S.nodes.get(m.id) && S.nodes.get(m.id)._parts;
    if (p) p.ed.hidden = !(m === latest && m.reasoning && !S.live && m.meta && m.meta.state !== 'streaming');
  }
  if (lastEnd && !S.live) {
    lastEnd.classList.add('last');
    lastEnd.querySelector('.retry')?.removeAttribute('hidden');
  }
}

// ---- message nodes ------------------------------------------------------------------------------

function userNode(m) {
  const n = el('div', 'msg user');
  if ((m.attachments || []).length) {
    const a = el('div', 'atts');
    for (const f of m.attachments) { const c = el('span', 'att'); c.append(icon('paper'), el('span', null, f.name)); a.append(c); }
    n.append(a);
  }
  if (m.content) n.append(el('div', 'bubble', m.content));
  const acts = el('div', 'msg-acts');
  const cp = el('button', 'act');
  cp.type = 'button'; cp.title = 'Copy'; cp.setAttribute('aria-label', 'Copy');
  cp.append(icon('copy'), icon('check', 'ic ok'));
  cp.addEventListener('click', () => copyText(m.content, cp));
  acts.append(cp);
  if (m.id > coveredUpTo()) {
    const ed = el('button', 'act');
    ed.type = 'button'; ed.title = 'Edit'; ed.setAttribute('aria-label', 'Edit');
    ed.append(icon('pencil'));
    ed.addEventListener('click', () => editMessage(m, n));
    acts.append(ed);
  }
  n.append(acts);
  return n;
}

function editMessage(m, node) {
  if (S.live) return;
  const box = el('div', 'edit-box');
  const ta = el('textarea', 'zin');
  ta.value = m.content;
  const row = el('div', 'row');
  row.append(btn('Cancel', 'zb', () => box.replaceWith(node)), btn('Send', 'zb zgo', async () => {
    try {
      await api(`/api/chats/${S.chat.id}/edit`, { message_id: m.id, text: ta.value });
    } catch (e) { toast(e.message); return; }
    m.content = ta.value;
    const i = S.rows.findIndex((r) => r.id === m.id);
    for (const r of S.rows.slice(i + 1)) S.nodes.get(r.id)?.remove();
    S.rows = S.rows.slice(0, i + 1);
    box.replaceWith(node);
    replaceNode(m);
    attachLive({ floor: m.id + 1, n: 0 });
  }));
  box.append(ta, row);
  node.replaceWith(box);
  ta.focus();
  ta.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) row.lastChild.click(); });
}

function aiNode(m) {
  const n = el('div', 'msg ai');
  const streaming = m.meta && m.meta.state === 'streaming';
  const think = el('details', 'think');
  const sum = el('summary');
  sum.append(icon('right'), el('span', null, streaming && !m.content ? 'Thinking' : 'Thought'));
  // while it streams the thought has its own small scroll box; finished, it has its full height, so a
  // drag-selection moves only the chat (two scroll boxes at once made the selection jump)
  const tmd = el('div', `md${streaming ? ' live' : ''}`);
  tmd.tabIndex = -1;
  tmd.addEventListener('keydown', (e) => {
    if (e.key.toLowerCase() === 'a' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); selectAll(tmd); }
  });
  tmd.addEventListener('mousedown', () => tmd.focus({ preventScroll: true }));
  think.append(sum, tmd);
  think.hidden = !m.reasoning;
  if (m.reasoning) tmd.innerHTML = renderMarkdown(m.reasoning);
  if (streaming && !m.content && m.reasoning) think.open = true;
  const md = el('div', `md${streaming ? ' live' : ''}`);
  md.innerHTML = renderMarkdown(m.content);
  md.hidden = !m.content && !streaming;
  const prep = el('div', 'notice-l prep');
  prep.hidden = true;
  // Pause while the model thinks; Edit thought on the latest reply (markTurnEnds shows it)
  const tbar = el('div', 'think-bar');
  const pz = btn('', 'act think-pause', pauseThinking);
  pz.append(icon('pause'), el('span', null, 'Pause'));
  pz.title = 'Pause the thinking, to edit it';
  pz.hidden = !(streaming && !m.content);
  // in the header, so it is in view for a long thought and works with the thought closed
  const cpt = btn('', 'act think-copy', (e) => { e.preventDefault(); e.stopPropagation(); copyText(n._buf.reasoning, cpt); });
  cpt.append(icon('copy'), icon('check', 'ic ok'), el('span', null, 'Copy'));
  cpt.title = 'Copy the whole thought';
  cpt.hidden = !m.reasoning || streaming;
  sum.append(cpt);
  const ed = btn('', 'act think-edit', () => editThought(m, n));
  ed.append(icon('pencil'), el('span', null, 'Edit thought'));
  ed.title = 'Change the thought, then let the model continue from it';
  ed.hidden = true;
  tbar.append(pz, ed);
  n.append(think, tbar, md, prep);
  if (m.meta && m.meta.state === 'stopped') n.append(el('div', 'notice-l', 'Stopped'));
  if (m.meta && m.meta.state === 'paused') n.append(el('div', 'notice-l', 'Paused. Edit the thought, then continue.'));
  const acts = el('div', 'msg-acts');
  const cp = el('button', 'act');
  cp.type = 'button'; cp.title = 'Copy'; cp.setAttribute('aria-label', 'Copy');
  cp.append(icon('copy'), icon('check', 'ic ok'));
  cp.addEventListener('click', () => copyText(turnText(m.id), cp));
  const rt = el('button', 'act retry');
  rt.type = 'button'; rt.title = 'Retry'; rt.setAttribute('aria-label', 'Retry');
  rt.append(icon('undo'));
  rt.hidden = true;
  rt.addEventListener('click', retry);
  acts.append(cp, rt);
  const meta = m.meta || {};
  if (meta.tps) acts.append(el('span', 'stats-l', `${meta.tokens || 0} tokens · ${meta.tps.toFixed(1)} per s`));
  acts.hidden = true;
  n.append(acts);
  // a reply that only called tools takes no room
  if (!streaming && !m.content && !m.reasoning && !(m.meta && ['stopped', 'paused'].includes(m.meta.state))) n.hidden = true;
  n._parts = { think, tmd, md, prep, sum, pz, ed, cpt };
  n._buf = { content: m.content || '', reasoning: m.reasoning || '' };
  return n;
}

// a turn's text: every assistant reply from its user message to here
function turnText(id) {
  const i = S.rows.findIndex((r) => r.id === id);
  let j = i;
  while (j > 0 && S.rows[j - 1].role !== 'user') j--;
  return S.rows.slice(j, i + 1).filter((r) => r.role === 'assistant' && r.content).map((r) => r.content).join('\n\n');
}

const TOOL_ICON = {
  list_files: 'folder', read_file: 'paper', search_files: 'search', write_file: 'pencil', edit_file: 'pencil',
  run_command: 'terminal', web_search: 'globe', web_fetch: 'globe', update_plan: 'checklist', remember: 'brain',
  update_memory: 'brain', forget: 'brain', search_chats: 'history', read_chat: 'history',
};

function toolNode(m, open) {
  const meta = m.meta || {};
  const state = meta.state || 'done';
  if (m.name === 'update_plan' && state !== 'waiting') return planNode(m);
  if (state === 'waiting') return approvalNode(m);
  const n = el('div', `tool ${state}${open ? ' open' : ''}`);
  const h = el('div', 'tool-h');
  h.setAttribute('role', 'button');
  h.tabIndex = 0;
  const st = el('span', 'state');
  if (state === 'running') st.append(loader());
  else if (state === 'done') st.append(icon('check'));
  else if (state === 'error') st.append(icon('x'));
  else st.append(icon('x'));
  h.append(st, icon(TOOL_ICON[m.name] || 'plug'), el('span', 'ti', meta.title || m.name));
  if (meta.added != null && (m.name === 'write_file' || m.name === 'edit_file')) {
    const nn = el('span', 'n');
    nn.innerHTML = `<span class="plus">+${meta.added}</span> <span class="minus">−${meta.removed}</span>`;
    h.append(nn);
  }
  if (state === 'denied') h.append(tag('Denied'));
  if (state === 'stopped') h.append(tag('Stopped'));
  if (meta.seconds >= 1) h.append(el('span', 'n zq', `${meta.seconds.toFixed(meta.seconds < 10 ? 1 : 0)} s`));
  h.append(icon('right', 'ic chev'));
  const body = el('div', 'tool-body');
  body.hidden = !open;
  n.append(h, body);
  const fill = () => {
    clear(body);
    if (m.name === 'write_file' || m.name === 'edit_file') {
      const d = meta.diff || meta.detail;
      if (d) { const pre = el('pre', 'diff'); pre.innerHTML = highlight(d, 'diff'); body.append(pre); }
      if (state !== 'done') body.append(el('pre', null, m.content));
    } else if (m.name === 'run_command') {
      const pre = el('pre');
      pre.textContent = `$ ${meta.command || ''}\n${meta.output || m.content || ''}`;
      body.append(pre);
    } else if (m.name === 'web_search' && meta.results) {
      const ul = el('ul', 'results');
      for (const r of meta.results) {
        const li = el('li');
        const a = el('a', null, r.title || r.url);
        const u = safeUrl(r.url || '');
        if (u) { a.href = u; a.target = '_blank'; a.rel = 'noopener noreferrer'; }
        li.append(a, el('span', null, r.snippet));
        ul.append(li);
      }
      body.append(ul);
    } else {
      body.append(el('pre', null, m.content || 'Working…'));
    }
  };
  if (open) fill();
  const toggle = () => {
    n.classList.toggle('open');
    body.hidden = !n.classList.contains('open');
    if (!body.hidden) fill();
  };
  h.addEventListener('click', toggle);
  h.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(); } });
  n._body = body;
  n._open = () => { if (!n.classList.contains('open')) toggle(); };
  return n;
}

function planNode(m) {
  const n = el('div', 'plan');
  n.append(el('b', null, 'Plan'));
  for (const s of (m.meta && m.meta.steps) || []) {
    const r = el('div', `plan-i ${s.status}`);
    r.append(el('i'), el('span', null, s.text));
    n.append(r);
  }
  return n;
}

function approvalNode(m) {
  const meta = m.meta;
  const n = el('div', 'approve');
  const h = el('div', 'approve-h');
  h.append(icon(TOOL_ICON[m.name] || 'plug'), el('b', null, meta.title || m.name), tag(meta.reason || 'Needs approval', 't-yel'));
  n.append(h);
  if (meta.detail) {
    const pre = el('pre', m.name === 'run_command' ? '' : 'diff');
    if (m.name === 'run_command') { pre.textContent = `$ ${meta.detail}\n  in ${meta.cwd || meta.path || ''}`; pre.style.padding = '12px 14px'; pre.style.margin = '0'; pre.style.fontFamily = 'var(--code)'; pre.style.fontSize = '13px'; }
    else pre.innerHTML = highlight(meta.detail, m.name.startsWith('mcp__') ? 'json' : 'diff');
    n.append(pre);
  }
  const f = el('div', 'approve-f');
  const note = el('input', 'zin');
  note.placeholder = 'Say why, or what to do instead';
  const decide = async (decision) => {
    f.querySelectorAll('button').forEach((b) => { b.disabled = true; });
    try {
      await api(`/api/chats/${S.chat.id}/approve`, { call_id: m.tool_call_id, decision, note: note.value });
    } catch (e) { toast(e.message); f.querySelectorAll('button').forEach((b) => { b.disabled = false; }); }
  };
  const allow = btn('Allow', 'zb zgo', () => decide('allow'));
  const always = btn(meta.grant === 'outside' ? 'Allow outside for this chat' : meta.grant === 'inside' ? 'Allow all for this chat' : 'Allow for this chat', 'zb', () => decide('always'));
  const deny = btn('Deny', 'zb danger', () => decide('deny'));
  f.append(allow, always, deny, note);
  n.append(f);
  setTimeout(() => allow.focus(), 0);
  return n;
}

function summaryNode(m) {
  const n = el('div', 'summary');
  const h = el('div', 'summary-h');
  const meta = m.meta || {};
  const label = el('span', null, `Compacted${meta.manual ? '' : ' automatically'} · ${meta.covered || 0} messages${meta.before ? ` · ${fmtTokens(meta.before)} tokens` : ''}`);
  const show = el('button', null, 'Summary');
  show.type = 'button';
  const md = el('div', 'md');
  md.innerHTML = renderMarkdown(m.content);
  md.hidden = true;
  show.addEventListener('click', () => { md.hidden = !md.hidden; });
  h.append(label, show);
  n.append(h, md);
  return n;
}

// ---- live turn: events streamed from the server ------------------------------------------------

function setLiveRow(text) {
  const r = $('liveRow');
  if (!r) return;
  if (!text) { r.hidden = true; clear(r); return; }
  if (!r.firstChild) r.append(loader(), el('span'), el('span', 'zq'));
  r.hidden = false;
  r.children[1].textContent = text;
}
setInterval(() => {
  if (S.live && $('liveRow') && !$('liveRow').hidden) $('liveRow').children[2].textContent = fmtClock((Date.now() - S.live.started) / 1000);
}, 500);

function detachLive() {
  if (S.live && S.live.abort) S.live.abort.abort();
  S.live = null;
}

function attachLive(live) {
  detachLive();
  S.live = Object.assign({ started: Date.now(), pending: new Map() }, live);
  setLiveRow('Starting');
  renderSendButton();
  readStream(S.live);
  renderChatList();
}

async function readStream(live) {
  const abort = new AbortController();
  live.abort = abort;
  const chatId = S.chat.id;
  let ended = false;
  for (let attempt = 0; attempt < 30 && !ended; attempt++) {
    try {
      const r = await fetch(`/api/chats/${chatId}/stream?after=${live.n}`, { signal: abort.signal });
      const reader = r.body.getReader();
      const dec = new TextDecoder();
      let buf = '';
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let k;
        while ((k = buf.indexOf('\n')) >= 0) {
          const line = buf.slice(0, k);
          buf = buf.slice(k + 1);
          if (!line.trim()) continue;
          const ev = JSON.parse(line);
          if (ev.t === 'ping') continue;
          if (ev.t === 'idle') { ended = true; break; }
          live.n++;
          if (S.live !== live) return;
          onEvent(ev);
          if (ev.t === 'end') ended = true;
        }
        if (ended) break;
      }
    } catch (e) {
      if (abort.signal.aborted) return;
      await new Promise((res) => setTimeout(res, 1000));
    }
  }
  if (S.live === live) finishLive();
}

async function finishLive() {
  S.live = null;
  setLiveRow('');
  renderSendButton();
  if (S.chat) {
    try {
      const v = await api(`/api/chats/${S.chat.id}`);
      S.chat = v.chat;
      const keep = $('thread') ? $('thread').scrollTop : 0;
      S.rows = v.messages;
      renderThread();
      chatBar();
      openPausedEditor();
      if (S.follow) scrollDown(true); else $('thread').scrollTop = keep;
    } catch (e) { /* the next action will show it */ }
  }
  refreshChats();
  loadState();
}

const renderQueue = new Set();
let renderScheduled = false;
function scheduleRender(node) {
  renderQueue.add(node);
  if (renderScheduled) return;
  renderScheduled = true;
  requestAnimationFrame(() => {
    renderScheduled = false;
    for (const n of renderQueue) {
      const p = n._parts;
      if (!p) continue;
      if (n._buf.reasoning && selectingIn(p.tmd)) { later.add(n); continue; }
      if (n._buf.reasoning) {
        p.think.hidden = false;
        p.tmd.innerHTML = renderMarkdown(n._buf.reasoning);
        if (!n._buf.content) { p.think.open = true; p.tmd.scrollTop = p.tmd.scrollHeight; }
      }
      if (n._buf.content) {
        if (p.pz) p.pz.hidden = true;
        p.md.hidden = false;
        p.md.innerHTML = renderMarkdown(n._buf.content);
        if (p.think.open && !n._thinkClosed) { p.think.open = false; n._thinkClosed = true; p.sum.lastChild.textContent = 'Thought'; }
      }
    }
    renderQueue.clear();
    // a node skipped for a selection waits until the selection ends
    if (later.size) setTimeout(() => { for (const n of later) scheduleRender(n); later.clear(); }, 300);
    scrollDown();
  });
}
const later = new Set();

function selectingIn(node) {
  const s = window.getSelection();
  return !!(s && !s.isCollapsed && s.anchorNode && node.contains(s.anchorNode));
}

function selectAll(node) {
  const r = document.createRange();
  r.selectNodeContents(node);
  const s = window.getSelection();
  s.removeAllRanges();
  s.addRange(r);
}

function onEvent(ev) {
  switch (ev.t) {
    case 'status': setLiveRow(ev.text); break;
    case 'runtime': S.state && (S.state.runtime = ev.runtime) && renderChip(); break;
    case 'context': updateCtx(ev.used, ev.limit); break;
    case 'assistant': {
      // a continued thought streams into its own reply again
      if (S.nodes.has(ev.message.id)) replaceNode(ev.message);
      else { S.rows.push(ev.message); addNode(ev.message); }
      scrollDown();
      break;
    }
    case 'delta': {
      const n = S.nodes.get(ev.id);
      if (!n) break;
      if (ev.content) n._buf.content += ev.content;
      if (ev.reasoning) n._buf.reasoning += ev.reasoning;
      if (ev.calls) {
        const c = ev.calls[ev.calls.length - 1];
        n._parts.prep.hidden = false;
        n._parts.prep.textContent = `Preparing ${c.name || 'a tool call'}${c.size > 400 ? ` · ${fmtBytes(c.size)}` : ''}`;
      }
      scheduleRender(n);
      break;
    }
    case 'final': {
      replaceNode(ev.message);
      markTurnEnds();
      updateCtx(ev.message.meta.context, ev.message.meta.limit);
      scrollDown();
      break;
    }
    case 'tool': {
      const n = replaceNode(ev.message);
      if (ev.message.name === 'run_command' && ev.message.meta.state === 'running' && n._open) n._open();
      if (ev.message.meta.state === 'waiting') S.follow = true;
      scrollDown();
      break;
    }
    case 'output': {
      const n = S.nodes.get(ev.id);
      if (n && n._body && !n._body.hidden) {
        let pre = n._body.querySelector('pre');
        if (!pre) { pre = el('pre'); n._body.append(pre); }
        if (pre.textContent === 'Working…') pre.textContent = '';
        pre.textContent += ev.text;
        n._body.scrollTop = n._body.scrollHeight;
      }
      break;
    }
    case 'compacting': setLiveRow('Compacting'); break;
    case 'compacted': {
      S.rows.push(ev.message);
      const n = addNode(ev.message);
      const after = S.nodes.get(ev.message.meta.upto);
      if (n && after) after.after(n);
      S.rows.sort((a, b) => placeKey(a) - placeKey(b));
      scrollDown();
      break;
    }
    case 'title': {
      if (S.chat) { S.chat.title = ev.title; chatBar(); }
      refreshChats();
      break;
    }
    case 'notice': $('threadIn').append(el('div', 'notice-l', ev.text)); scrollDown(); break;
    case 'error': $('threadIn').append(el('div', 'err-l', ev.text)); scrollDown(); break;
    default: break;
  }
}

// ---- pause and edit the thinking ----------------------------------------------------------------

async function pauseThinking() {
  if (!S.live) return;
  S.pauseWanted = true;
  try { await api(`/api/chats/${S.chat.id}/stop`, { pause: true }); } catch (e) { S.pauseWanted = false; toast(e.message); }
}

// after a pause, open the editor on the paused reply by itself
function openPausedEditor() {
  if (!S.pauseWanted) return;
  S.pauseWanted = false;
  const m = S.rows[S.rows.length - 1];
  if (m && m.role === 'assistant' && m.meta && m.meta.state === 'paused' && S.nodes.get(m.id)) editThought(m, S.nodes.get(m.id));
}

function editThought(m, node) {
  if (S.live || node._editing) return;
  node._editing = true;
  const p = node._parts;
  const box = el('div', 'think-editor');
  const ta = el('textarea', 'zin');
  ta.value = m.reasoning || '';
  ta.rows = Math.min(14, Math.max(4, Math.ceil(ta.value.length / 90)));
  const note = el('span', 'zq small', 'The model continues from the end of this text. The reply after it is written again.');
  const row = el('div', 'row');
  const close = () => { box.remove(); p.think.hidden = !m.reasoning; p.ed.hidden = false; node._editing = false; };
  const go = btn('Continue thinking', 'zb zgo', async () => {
    if (!ta.value.trim()) { toast('Write the thought to continue from.'); return; }
    go.disabled = true;
    try {
      await api(`/api/chats/${S.chat.id}/think`, { message_id: m.id, reasoning: ta.value });
    } catch (e) { toast(e.message); go.disabled = false; return; }
    box.remove();
    node._editing = false;
    S.follow = true;
    attachLive({ floor: m.id, n: 0 });
  });
  row.append(note, btn('Cancel', 'zb', close), go);
  box.append(ta, row);
  p.think.hidden = true;
  p.ed.hidden = true;
  p.think.after(box);
  ta.focus();
  ta.setSelectionRange(ta.value.length, ta.value.length);
  ta.scrollTop = ta.scrollHeight;
  ta.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) go.click();
    if (e.key === 'Escape') { e.stopPropagation(); close(); }
  });
}

async function retry() {
  if (S.live) return;
  try { await api(`/api/chats/${S.chat.id}/retry`, {}); } catch (e) { toast(e.message); return; }
  const lastUser = [...S.rows].reverse().find((r) => r.role === 'user');
  for (const r of S.rows.filter((r) => r.id > lastUser.id)) S.nodes.get(r.id)?.remove();
  S.rows = S.rows.filter((r) => r.id <= lastUser.id);
  attachLive({ floor: lastUser.id + 1, n: 0 });
}

// ---- composer -----------------------------------------------------------------------------------

function composer() {
  const wrap = el('div', 'composer-wrap');
  const c = el('div', 'composer');
  const atts = el('div', 'comp-atts');
  atts.id = 'compAtts';
  const ta = el('textarea');
  ta.id = 'input';
  ta.rows = 1;
  ta.placeholder = S.chat ? 'Reply' : 'Ask, or give the model a task in a workspace';
  ta.setAttribute('aria-label', 'Message');
  ta.addEventListener('input', autosize);
  ta.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
  });
  ta.addEventListener('paste', (e) => {
    const files = [...(e.clipboardData?.files || [])];
    if (files.length) { e.preventDefault(); addFiles(files); }
  });
  const row = el('div', 'comp-row');
  row.id = 'compRow';
  c.append(atts, ta, row);
  wrap.append(c);
  setTimeout(() => { renderComposerChips(); renderAtts(); autosize(); }, 0);
  return wrap;
}

function autosize() {
  const ta = $('input');
  if (!ta) return;
  ta.style.height = 'auto';
  ta.style.height = `${Math.min(ta.scrollHeight, innerHeight * 0.4)}px`;
}

function currentRepos() {
  if (S.chat) return S.chat.workspaces || [];
  return S.draftRepos;
}

function renderComposerChips() {
  const row = $('compRow');
  if (!row) return;
  clear(row);
  const plus = el('button', 'zb round');
  plus.type = 'button';
  plus.title = 'Add files or a workspace';
  plus.setAttribute('aria-label', 'Add files or a workspace');
  plus.append(icon('plus'));
  plus.addEventListener('click', () => plusMenu(plus));
  row.append(plus);
  for (const w of currentRepos()) {
    const ch = btn('', 'chip on ws', () => workspaceChipMenu(ch, w));
    ch.append(icon('codei'), el('span', null, w.name));
    ch.title = `${w.path}${w.branch ? ` · ${w.branch}` : ''}`;
    row.append(ch);
  }
  const settings = (S.state && S.state.settings) || {};
  const think = btn('', `chip think${settings.thinking !== '0' ? ' on' : ''}`, async () => {
    const v = settings.thinking !== '0' ? '0' : '1';
    await api('/api/settings', { thinking: v });
    settings.thinking = v;
    renderComposerChips();
  });
  think.append(icon('spark'), el('span', null, 'Thinking'));
  think.title = 'Let the model think before it answers, when it can';
  row.append(think);
  row.append(el('span', 'grow'));
  const mc = btn('', 'chip', () => modelMenu(mc, true));
  mc.append(el('span', null, currentModel() ? modelName(currentModel()) : 'Choose a model'), icon('down'));
  row.append(mc);
  const sb = el('span');
  sb.id = 'sendSlot';
  row.append(sb);
  renderSendButton();
}

function renderSendButton() {
  const slot = $('sendSlot');
  if (!slot) return;
  clear(slot);
  if (S.live) {
    const b = el('button', 'zb round stopb');
    b.type = 'button'; b.title = 'Stop'; b.setAttribute('aria-label', 'Stop');
    b.append(icon('stop'));
    b.addEventListener('click', async () => { try { await api(`/api/chats/${S.chat.id}/stop`, {}); } catch (e) { toast(e.message); } });
    slot.append(b);
  } else {
    const b = el('button', 'zb zgo round send');
    b.type = 'button'; b.title = 'Send'; b.setAttribute('aria-label', 'Send');
    b.append(icon('arrowUp'));
    b.addEventListener('click', send);
    slot.append(b);
  }
}

async function plusMenu(anchor) {
  let repos = [];
  try { repos = (await api('/api/repos')).repos; } catch (e) { /* none */ }
  const chosen = new Set(currentRepos().map((w) => w.id));
  const items = [{ icon: 'clip', text: 'Attach files', sub: 'Text and code files', run: () => $('filePick').click() }, '-', { label: 'Workspaces' }];
  for (const r of repos) {
    items.push({ icon: 'codei', text: r.name, sub: shortPath(r.path) + (r.branch ? ` · ${r.branch}` : ''), on: chosen.has(r.id), run: () => toggleRepo(r) });
  }
  items.push({ icon: 'plus', text: 'Clone or add a workspace…', run: () => { location.hash = '#/workspaces'; } });
  menu(anchor, items, { above: true });
}

function workspaceChipMenu(anchor, w) {
  menu(anchor, [
    { icon: 'ext', text: 'Open folder', sub: w.path, run: () => api(`/api/repos/${w.id}/open`, {}) },
    ...(w.changed ? [{ icon: 'branch', text: 'Changes', sub: `${w.changed} files`, run: () => showChanges([w]) }] : []),
    { icon: 'x', text: 'Remove from this chat', run: () => toggleRepo(w) },
  ], { above: true });
}

async function toggleRepo(r) {
  if (!S.chat) {
    const has = S.draftRepos.some((x) => x.id === r.id);
    S.draftRepos = has ? S.draftRepos.filter((x) => x.id !== r.id) : [...S.draftRepos, r];
    renderComposerChips();
    return;
  }
  const ids = (S.chat.repos || []).map((x) => x.id);
  const next = ids.includes(r.id) ? ids.filter((x) => x !== r.id) : [...ids, r.id];
  const v = await api(`/api/chats/${S.chat.id}`, { repos: next });
  S.chat = v.chat;
  chatBar();
  renderComposerChips();
}

$('filePick').addEventListener('change', (e) => { addFiles([...e.target.files]); e.target.value = ''; });

async function addFiles(files) {
  for (const f of files) {
    if (f.size > 400000) { toast(`${f.name} is too large (over 400 KB).`); continue; }
    const buf = new Uint8Array(await f.slice(0, 8192).arrayBuffer());
    if (buf.includes(0)) { toast(`${f.name} is not a text file.`); continue; }
    S.atts.push({ name: f.name, text: await f.text() });
  }
  renderAtts();
}

function renderAtts() {
  const box = $('compAtts');
  if (!box) return;
  clear(box);
  S.atts.forEach((a, i) => {
    const c = el('span', 'att');
    const x = el('button');
    x.type = 'button'; x.title = 'Remove'; x.setAttribute('aria-label', `Remove ${a.name}`);
    x.append(icon('x'));
    x.addEventListener('click', () => { S.atts.splice(i, 1); renderAtts(); });
    c.append(icon('paper'), el('span', null, a.name), x);
    box.append(c);
  });
  box.hidden = !S.atts.length;
}

function wireDrop(view) {
  let hint = null;
  view.addEventListener('dragover', (e) => {
    if (![...(e.dataTransfer?.types || [])].includes('Files')) return;
    e.preventDefault();
    if (!hint) { hint = el('div', 'drop-hint', 'Drop files to attach'); view.append(hint); }
  });
  view.addEventListener('dragleave', (e) => { if (e.target === view || !view.contains(e.relatedTarget)) { hint?.remove(); hint = null; } });
  view.addEventListener('drop', (e) => {
    e.preventDefault();
    hint?.remove(); hint = null;
    addFiles([...(e.dataTransfer?.files || [])]);
  });
}

async function send() {
  if (S.live) return;
  const ta = $('input');
  const text = ta.value;
  if (!text.trim() && !S.atts.length) return;
  if (!currentModel()) {
    toast('Choose a model first.');
    modelMenu($('compRow').querySelector('.chip:last-of-type') || $('runtimeChip'), true);
    return;
  }
  const atts = S.atts;
  try {
    if (!S.chat) {
      const v = await api('/api/chats', { project_id: S.draftProject ? S.draftProject.id : null, model: currentModel(), repos: S.draftRepos.map((r) => r.id) });
      S.chat = v.chat;
      S.rows = [];
      S.route = { view: 'chat', id: S.chat.id };
      history.replaceState(null, '', `#/c/${S.chat.id}`);
      chatBar();
      chatScaffold(false);
      S.draftRepos = [];
      S.draftProject = null;
    }
    ta.value = '';
    S.atts = [];
    const r = await api(`/api/chats/${S.chat.id}/send`, { text, attachments: atts });
    S.rows.push(r.message);
    addNode(r.message);
    $('input').value = '';
    renderAtts();
    autosize();
    S.follow = true;
    scrollDown(true);
    attachLive({ floor: r.message.id + 1, n: 0 });
    refreshChats();
  } catch (e) {
    $('input').value = text;
    S.atts = atts;
    renderAtts();
    toast(e.message);
  }
}

// ---- changes in a workspace ---------------------------------------------------------------------

async function showChanges(list) {
  const veil = el('div', 'veil');
  const d = el('div', 'dialog zcard wide');
  const h = el('div', 'dialog-h');
  const x = iconButton('x', 'Close');
  x.addEventListener('click', () => veil.remove());
  h.append(el('h2', null, 'Changes'), x);
  const body = el('div', 'set-body changes');
  d.append(h, body);
  veil.append(d);
  veil.addEventListener('click', (e) => { if (e.target === veil) veil.remove(); });
  document.body.append(veil);
  for (const w of list) {
    let changes = [];
    try { changes = (await api(`/api/repos/${w.id}/changes`)).changes; } catch (e) { body.append(el('div', 'err-l', e.message)); continue; }
    body.append(el('div', 'set-l', `${w.name}${w.branch ? ` · ${w.branch}` : ''}`));
    if (!changes.length) body.append(el('div', 'zq', 'No changes since the last commit.'));
    for (const c of changes) {
      const det = el('details', 'change-f');
      const s = el('summary');
      s.append(tag(c.status === 'new' ? 'New' : c.status === 'deleted' ? 'Deleted' : 'Changed', c.status === 'new' ? 't-green' : c.status === 'deleted' ? 't-red' : 't-yel'), el('span', null, c.path));
      const pre = el('pre', 'diff');
      pre.innerHTML = highlight(c.diff || '(binary or large file)', 'diff');
      det.append(s, pre);
      body.append(det);
    }
  }
}

// ---- projects -----------------------------------------------------------------------------------

async function renderProjects() {
  const nb = btn('', 'zb zgo', newProject);
  nb.append(icon('plus'), el('span', null, 'New project'));
  renderBar('Projects', [nb]);
  const view = clear($('view'));
  const page = el('div', 'page');
  const inner = el('div', 'page-in');
  page.append(inner);
  view.append(page);
  const { projects } = await api('/api/projects');
  if (!projects.length) {
    const c = el('div', 'zcard empty-card', 'Projects keep chats, instructions, workspaces and memory together.');
    inner.append(c);
    return;
  }
  const grid = el('div', 'proj-grid');
  for (const p of projects) {
    const a = el('a', 'zcard proj-card');
    a.href = `#/p/${p.id}`;
    a.append(el('b', null, p.name), el('span', null, (p.instructions || '').slice(0, 120)), el('span', 'zq', `${p.chats} chat${p.chats === 1 ? '' : 's'} · ${fmtWhen(p.updated)}`));
    grid.append(a);
  }
  inner.append(grid);
}

async function newProject() {
  const name = await ask('New project', { value: '', placeholder: 'Name', okText: 'Create' });
  if (!name || !name.trim()) return;
  const { project } = await api('/api/projects', { name });
  location.hash = `#/p/${project.id}`;
}

async function renderProject(id) {
  let data;
  try { data = await api(`/api/projects/${id}`); } catch (e) { renderBar('Project not found'); clear($('view')); return; }
  const p = data.project;
  const go = btn('', 'zb zgo', () => { S.draftProject = p; S.draftRepos = []; location.hash = '#/new'; });
  go.append(icon('plus'), el('span', null, 'New chat'));
  const more = iconButton('more', 'Project options', 'zb zib sm');
  more.addEventListener('click', () => menu(more, [
    { icon: 'pencil', text: 'Rename', run: async () => { const n = await ask('Rename project', { value: p.name }); if (n) { await api(`/api/projects/${p.id}`, { name: n }); renderProject(id); } } },
    { icon: 'bin', text: 'Delete project', cls: 'danger', run: async () => {
      if (await ask('Delete this project?', { value: null, okText: 'Delete', danger: true, text: 'Its chats stay, outside any project. Its memories are deleted.' })) {
        await api(`/api/projects/${p.id}/delete`, {}); location.hash = '#/projects';
      }
    } },
  ], { align: 'right' }));
  renderBar(p.name, [go, more]);
  const view = clear($('view'));
  const page = el('div', 'page');
  const inner = el('div', 'page-in');
  page.append(inner);
  view.append(page);

  // instructions
  const sec = el('div', 'zsec');
  const lab = el('h2', null, 'Instructions');
  const ta = el('textarea', 'zin');
  ta.rows = 6;
  ta.placeholder = 'How the model should work in this project.';
  ta.value = p.instructions;
  const note = el('span', 'zq small');
  ta.addEventListener('input', debounce(async () => {
    await api(`/api/projects/${p.id}`, { instructions: ta.value });
    note.textContent = 'Saved';
    setTimeout(() => { note.textContent = ''; }, 1500);
  }, 600));
  sec.append(lab, ta, note);
  inner.append(sec);

  // workspaces
  const wsec = el('div', 'zsec');
  const wh = el('div', 'page-h');
  wh.append(el('h2', null, 'Workspaces'));
  const add = btn('', 'zb', async () => {
    const { repos } = await api('/api/repos');
    const ids = new Set(p.repos.map((r) => r.id));
    menu(add, [...repos.map((r) => ({ icon: 'codei', text: r.name, sub: shortPath(r.path), on: ids.has(r.id), run: async () => {
      const next = ids.has(r.id) ? [...ids].filter((x) => x !== r.id) : [...ids, r.id];
      await api(`/api/projects/${p.id}`, { repos: next });
      renderProject(id);
    } })), '-', { icon: 'plus', text: 'Clone or add a workspace…', run: () => { location.hash = '#/workspaces'; } }], { align: 'right' });
  });
  add.append(icon('plus'), el('span', null, 'Add'));
  wh.append(add);
  wsec.append(wh);
  const wl = el('div', 'zcard list');
  if (!p.repos.length) wl.append(el('div', 'empty-card', 'Every chat in this project can work in these.'));
  for (const r of p.repos) wl.append(repoRow(r, false));
  wsec.append(wl);
  inner.append(wsec);

  // memory
  const msec = el('div', 'zsec');
  msec.append(el('h2', null, 'Project memory'));
  msec.append(memoryList(data.memories, p.id, () => renderProject(id)));
  inner.append(msec);

  // chats
  const csec = el('div', 'zsec');
  csec.append(el('h2', null, 'Chats'));
  const cl = el('div', 'zcard list');
  if (!data.chats.length) cl.append(el('div', 'empty-card', 'No chats yet.'));
  for (const c of data.chats) {
    const a = el('a', 'zli');
    a.href = `#/c/${c.id}`;
    const t = el('span', 'zli-t');
    t.append(el('b', null, c.title || 'New chat'), el('span', null, fmtWhen(c.updated)));
    a.append(t);
    cl.append(a);
  }
  csec.append(cl);
  inner.append(csec);
}

// ---- workspaces ---------------------------------------------------------------------------------

let clonePoll = null;
async function renderWorkspaces() {
  renderBar('Workspaces');
  const view = clear($('view'));
  const page = el('div', 'page');
  const inner = el('div', 'page-in');
  page.append(inner);
  view.append(page);

  const intro = el('p', 'zq', 'The model reads, edits and runs commands in a workspace by itself. Changes outside it ask first.');
  inner.append(intro);

  // clone
  const csec = el('div', 'zsec');
  csec.append(el('h2', null, 'Clone a repository'));
  const cc = el('div', 'zcard pad');
  const cr = el('div', 'form-row');
  const url = el('input', 'zin');
  url.placeholder = 'https://github.com/owner/repo.git';
  url.spellcheck = false;
  const cerr = el('div', 'err');
  cerr.hidden = true;
  const cb = btn('Clone', 'zb zgo', async () => {
    cerr.hidden = true;
    try { await api('/api/repos/clone', { url: url.value }); url.value = ''; refreshWorkspaces(list, clones); } catch (e) { cerr.textContent = e.message; cerr.hidden = false; }
  });
  url.addEventListener('keydown', (e) => { if (e.key === 'Enter') cb.click(); });
  cr.append(url, cb);
  cc.append(cr, cerr, el('span', 'zq small', 'Private repositories use the sign-in of Git on this computer.'));
  const clones = el('div', 'zcard list');
  clones.hidden = true;
  csec.append(cc, clones);
  inner.append(csec);

  // add a folder
  const asec = el('div', 'zsec');
  asec.append(el('h2', null, 'Add a folder'));
  const ac = el('div', 'zcard pad');
  const ar = el('div', 'form-row');
  const path = el('input', 'zin');
  path.placeholder = 'A folder on this computer';
  path.spellcheck = false;
  const aerr = el('div', 'err');
  aerr.hidden = true;
  const pick = btn('Folder…', 'zb', async () => {
    try { const r = await api('/api/pick', { kind: 'folder', start: path.value }); if (r.path) path.value = r.path; } catch (e) { aerr.textContent = e.message; aerr.hidden = false; }
  });
  const ab = btn('Add', 'zb', async () => {
    aerr.hidden = true;
    try { await api('/api/repos/add', { path: path.value }); path.value = ''; refreshWorkspaces(list, clones); } catch (e) { aerr.textContent = e.message; aerr.hidden = false; }
  });
  ar.append(path, pick, ab);
  ac.append(ar, aerr);
  asec.append(ac);
  inner.append(asec);

  // list
  const lsec = el('div', 'zsec');
  lsec.append(el('h2', null, 'Your workspaces'));
  const list = el('div', 'zcard list');
  lsec.append(list);
  inner.append(lsec);
  if (S.state && !S.state.git) inner.prepend(el('div', 'err-l', 'Git was not found. Install Git to clone repositories. Folders work without it.'));
  refreshWorkspaces(list, clones);
}

async function refreshWorkspaces(list, clones) {
  clearTimeout(clonePoll);
  if (S.route.view !== 'workspaces') return;
  let data;
  try { data = await api('/api/repos'); } catch (e) { return; }
  clear(list);
  if (!data.repos.length) list.append(el('div', 'empty-card', 'No workspaces yet.'));
  for (const r of data.repos) list.append(repoRow(r, true, () => refreshWorkspaces(list, clones)));
  clear(clones);
  clones.hidden = !data.clones.length;
  let running = false;
  for (const c of data.clones) {
    const row = el('div', 'clone-row');
    const top = el('div', 'top');
    top.append(el('b', null, c.name));
    if (c.state === 'running') {
      running = true;
      top.append(el('span', null, `${c.phase} · ${Math.round(c.percent)}% · ${fmtClock(c.elapsed)}`));
      top.append(btn('Cancel', 'zb', async () => { await api(`/api/repos/clones/${c.id}/cancel`, {}); refreshWorkspaces(list, clones); }));
    } else {
      top.append(tag(c.state === 'done' ? 'Cloned' : c.state === 'failed' ? 'Failed' : 'Cancelled', c.state === 'done' ? 't-green' : c.state === 'failed' ? 't-red' : ''));
      top.append(iconButton('x', 'Clear')); top.lastChild.addEventListener('click', async () => { await api(`/api/repos/clones/${c.id}/clear`, {}); refreshWorkspaces(list, clones); });
    }
    const bar = el('div', `bar${c.state === 'running' ? ' live' : c.state === 'failed' ? ' failed' : ''}`);
    const i = el('i');
    i.style.width = `${c.percent}%`;
    bar.append(i);
    row.append(top, bar);
    if (c.error) row.append(el('div', 'err', c.error));
    clones.append(row);
  }
  if (running) clonePoll = setTimeout(() => refreshWorkspaces(list, clones), 700);
}

function repoRow(r, full, refresh) {
  const row = el('div', 'row-card');
  row.append(icon(r.git ? 'branch' : 'folder'));
  const g = el('div', 'grow');
  g.append(el('b', null, r.name));
  const bits = [r.path];
  if (r.branch) bits.push(r.branch);
  if (r.head) bits.push(r.head);
  g.append(el('span', 'zq', bits.join(' · ')));
  row.append(g);
  if (!r.exists) row.append(tag('Missing', 't-red'));
  else if (r.changed) {
    const ch = btn('', 'chip', () => showChanges([r]));
    ch.append(el('span', null, `${r.changed} changed`));
    row.append(ch);
  }
  if (full) {
    const acts = el('div', 'acts');
    if (r.git && r.url) {
      const pull = btn('Update', 'zb', async () => {
        pull.disabled = true;
        try { const res = await api(`/api/repos/${r.id}/pull`, {}); toast(res.message); } catch (e) { toast(e.message); }
        refresh && refresh();
      });
      acts.append(pull);
    }
    const more = iconButton('more', 'More');
    more.addEventListener('click', () => menu(more, [
      { icon: 'ext', text: 'Open folder', run: () => api(`/api/repos/${r.id}/open`, {}) },
      { icon: 'x', text: 'Remove from the list', sub: 'The files stay', run: async () => { await api(`/api/repos/${r.id}/delete`, {}); refresh && refresh(); } },
      ...(r.managed ? [{ icon: 'bin', text: 'Remove and delete the files', cls: 'danger', run: async () => {
        if (await ask(`Delete ${r.name}?`, { value: null, okText: 'Delete', danger: true, text: `The folder ${r.path} and all changes in it are deleted.` })) {
          await api(`/api/repos/${r.id}/delete`, { files: true }); refresh && refresh();
        }
      } }] : []),
    ], { align: 'right' }));
    acts.append(more);
    row.append(acts);
  }
  return row;
}

// ---- memory -------------------------------------------------------------------------------------

async function renderMemory() {
  renderBar('Memory');
  const view = clear($('view'));
  const page = el('div', 'page');
  const inner = el('div', 'page-in');
  page.append(inner);
  view.append(page);
  const s = (S.state && S.state.settings) || {};
  inner.append(el('p', 'zq', s.memory_on === '0'
    ? 'Memory is off. Turn it on in Settings, Tools.'
    : 'The model saves lasting facts here and reads them in every chat. Project memories stay in their project.'));
  const { memories } = await api('/api/memory');
  inner.append(memoryList(memories, null, renderMemory));
}

function memoryList(memories, projectId, refresh) {
  const box = el('div', 'zcard list');
  const add = el('div', 'mem-row');
  const input = el('input', 'zin');
  input.placeholder = 'Add a memory';
  const ab = btn('Add', 'zb', async () => {
    if (!input.value.trim()) return;
    await api('/api/memory', { text: input.value, project_id: projectId });
    refresh();
  });
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') ab.click(); });
  const g = el('div', 'grow');
  g.append(input);
  add.append(g, ab);
  box.append(add);
  for (const m of memories) {
    const row = el('div', 'mem-row');
    const t = el('div', 'grow');
    t.append(el('p', null, m.text));
    const bits = [fmtWhen(m.updated)];
    if (m.project) bits.push(m.project);
    t.append(el('span', 'zq', bits.join(' · ')));
    const ed = iconButton('pencil', 'Edit');
    ed.addEventListener('click', async () => {
      const v = await ask('Edit memory', { value: m.text, multiline: true });
      if (v != null) { await api(`/api/memory/${m.id}`, { text: v }); refresh(); }
    });
    const del = iconButton('bin', 'Delete');
    del.addEventListener('click', async () => { await api(`/api/memory/${m.id}/delete`, {}); refresh(); });
    row.append(t, ed, del);
    box.append(row);
  }
  return box;
}

// ---- settings -----------------------------------------------------------------------------------

const SW_DEFAULT = { web_on: '1', memory_on: '1', chats_on: '1', auto_compact: '1', mcp_on: '1', mcp_ask: '1', tools_on: '1' };
const draft = {};

function openSettings(tab = 'model') {
  const s = (S.state && S.state.settings) || {};
  $('sModelsDir').value = s.models_dir || '';
  $('sCtx').value = s.ctx_size || '';
  $('sTemp').value = s.temperature || '';
  $('sArgs').value = s.server_args || '';
  $('sBin').value = s.llama_bin || '';
  $('sSearch').value = s.search_provider || 'duckduckgo';
  $('sBrave').value = s.brave_key ? 'set' : '';
  $('sSearx').value = s.searxng_url || '';
  $('sMcp').value = s.mcp_servers || '';
  $('sSteps').value = s.max_steps || '';
  $('sPrefs').value = s.preferences || '';
  $('sSystem').value = s.system_prompt || S.state.default_prompt || '';
  $('sPromptView').hidden = true;
  $('sPromptShow').textContent = 'Show';
  for (const b of document.querySelectorAll('[data-set]')) {
    const k = b.dataset.set;
    draft[k] = (s[k] ?? SW_DEFAULT[k]) === '1';
    b.classList.toggle('on', draft[k]);
  }
  searchRows();
  const st = S.state;
  const bs = $('sBinStatus');
  bs.className = `status ${st && st.server_found ? 'ok' : 'no'}`;
  bs.textContent = st && st.server_found ? `Found: ${st.bin}` : 'llama-server not found';
  const ms = clear($('sMcpStatus'));
  for (const m of (st && st.mcp) || []) {
    const l = el('span', `status ${m.error ? 'no' : 'ok'}`, `${m.name}: ${m.error || `${m.tools.length} tools`}`);
    ms.append(l);
  }
  $('sData').textContent = 'Chats, memory and settings stay on this computer.';
  selectTab(tab);
  $('saveNote').textContent = '';
  $('settingsVeil').hidden = false;
}
function closeSettings() { $('settingsVeil').hidden = true; }
$('closeSettings').addEventListener('click', closeSettings);
$('settingsVeil').addEventListener('click', (e) => { if (e.target === $('settingsVeil')) closeSettings(); });
function selectTab(tab) {
  document.querySelectorAll('#setTabs .zsegb').forEach((b) => b.classList.toggle('on', b.dataset.tab === tab));
  document.querySelectorAll('.set-tab').forEach((t) => { t.hidden = t.dataset.tab !== tab; });
}
document.querySelectorAll('#setTabs .zsegb').forEach((b) => b.addEventListener('click', () => selectTab(b.dataset.tab)));
document.querySelectorAll('[data-set]').forEach((b) => b.addEventListener('click', () => {
  draft[b.dataset.set] = !draft[b.dataset.set];
  b.classList.toggle('on', draft[b.dataset.set]);
}));
// the default prompt is saved as empty, so a later app version can improve it
function systemDraft() {
  const v = $('sSystem').value.trim();
  return v === ((S.state && S.state.default_prompt) || '').trim() ? '' : v;
}
$('sSystemReset').addEventListener('click', () => { $('sSystem').value = (S.state && S.state.default_prompt) || ''; });
$('sPromptShow').addEventListener('click', async () => {
  const view = $('sPromptView');
  const b = $('sPromptShow');
  b.disabled = true;
  try {
    const sw = {};
    for (const k of Object.keys(SW_DEFAULT)) sw[k] = draft[k] ? '1' : '0';
    const r = await api('/api/infer/prompt', {
      chat: S.route.view === 'chat' ? S.route.id : null,
      settings: { ...sw, system_prompt: systemDraft(), preferences: $('sPrefs').value },
    });
    view.textContent = r.system + '\n\n— Tools: ' + (r.tools.length ? r.tools.join(', ') : 'none');
    view.hidden = false;
    b.textContent = 'Refresh';
    $('sPromptNote').textContent = S.route.view === 'chat' ? 'For this chat, with the settings in this window.' : 'For a new chat, with the settings in this window.';
  } catch (e) { $('saveNote').textContent = e.message; }
  b.disabled = false;
});
function searchRows() {
  $('sBraveRow').hidden = $('sSearch').value !== 'brave';
  $('sSearxRow').hidden = $('sSearch').value !== 'searxng';
}
$('sSearch').addEventListener('change', searchRows);
document.querySelectorAll('[data-pick]').forEach((b) => b.addEventListener('click', async () => {
  const input = $(b.dataset.pick);
  try { const r = await api('/api/pick', { kind: 'folder', start: input.value }); if (r.path) input.value = r.path; } catch (e) { $('saveNote').textContent = e.message; }
}));

$('saveSettings').addEventListener('click', async () => {
  const before = (S.state && S.state.settings) || {};
  const body = {
    models_dir: $('sModelsDir').value, ctx_size: $('sCtx').value, temperature: $('sTemp').value, server_args: $('sArgs').value,
    llama_bin: $('sBin').value, search_provider: $('sSearch').value, searxng_url: $('sSearx').value, mcp_servers: $('sMcp').value,
    max_steps: $('sSteps').value, preferences: $('sPrefs').value, system_prompt: systemDraft(),
  };
  if ($('sBrave').value !== 'set') body.brave_key = $('sBrave').value;
  for (const k of Object.keys(SW_DEFAULT)) body[k] = draft[k] ? '1' : '0';
  if (body.mcp_servers.trim()) {
    try { JSON.parse(body.mcp_servers); } catch (e) { $('saveNote').textContent = 'MCP servers: not valid JSON.'; selectTab('tools'); return; }
  }
  try {
    await api('/api/settings', body);
    if ((before.mcp_servers || '') !== body.mcp_servers || before.mcp_on !== body.mcp_on) await api('/api/infer/mcp', {});
  } catch (e) { $('saveNote').textContent = e.message; return; }
  await loadState();
  closeSettings();
  if (S.route.view === 'chat' || S.route.view === 'new') renderComposerChips();
});

// ---- start --------------------------------------------------------------------------------------

(async () => {
  renderNav();
  await loadState();
  pollState();
  await refreshChats();
  await route();
  if (S.state && !S.state.server_found) setTimeout(() => openSettings('model'), 300);
})();

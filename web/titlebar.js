// The desktop window's own title bar, in the manner of Claude for Desktop: a menu, back and forward on the left;
// minimise, maximise and close on the right. The rest of the bar moves the window (Windows' own move and Snap,
// through window.pywebview.api.begin). The edges resize it. Only in the desktop window (html.desktop).
(function () {
  const root = document.documentElement;
  if (!root.classList.contains('desktop')) return;

  const NS = 'http://www.w3.org/2000/svg';
  const PATHS = {
    menu: 'M3 5h14M3 10h14M3 15h14',
    back: 'M12.5 4.5 7 10l5.5 5.5',
    fwd: 'M7.5 4.5 13 10l-5.5 5.5',
    min: 'M5 10h10',
    max: 'M5.5 5.5h9v9h-9z',
    restore: 'M7.5 7.5h7v7h-7zM5.5 12.5v-7h7',
    close: 'M5.5 5.5l9 9M14.5 5.5l-9 9',
  };
  function svg(name) {
    const s = document.createElementNS(NS, 'svg');
    s.setAttribute('viewBox', '0 0 20 20');
    s.setAttribute('aria-hidden', 'true');
    const p = document.createElementNS(NS, 'path');
    p.setAttribute('d', PATHS[name]);
    s.append(p);
    return s;
  }
  function button(id, name, label, cls) {
    const b = document.createElement('button');
    b.type = 'button';
    b.id = id;
    b.className = cls;
    b.title = label;
    b.setAttribute('aria-label', label);
    b.append(svg(name));
    return b;
  }
  const win = () => (window.pywebview && window.pywebview.api) || null;
  const call = (name, ...args) => { const a = win(); return a && a[name] ? a[name](...args) : Promise.resolve(null); };

  // ---- the bar ----
  const bar = document.createElement('div');
  bar.className = 'tb';
  bar.id = 'eiqTitlebar';
  const left = document.createElement('div');
  left.className = 'tb-l';
  const menuBtn = button('tbMenu', 'menu', 'Menu', 'tb-b');
  const backBtn = button('tbBack', 'back', 'Back', 'tb-b');
  const fwdBtn = button('tbFwd', 'fwd', 'Forward', 'tb-b');
  left.append(menuBtn, backBtn, fwdBtn);
  const drag = document.createElement('div');
  drag.className = 'tb-drag';
  const right = document.createElement('div');
  right.className = 'tb-r';
  const minBtn = button('tbMin', 'min', 'Minimise', 'tb-w');
  const maxBtn = button('tbMax', 'max', 'Maximise', 'tb-w');
  const closeBtn = button('tbClose', 'close', 'Close', 'tb-w tb-close');
  right.append(minBtn, maxBtn, closeBtn);
  bar.append(left, drag, right);
  document.body.prepend(bar);

  // ---- the edges and corners that resize ----
  const edges = document.createElement('div');
  edges.className = 'tb-edges';
  for (const e of ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw']) {
    const d = document.createElement('div');
    d.className = `tb-edge tb-edge-${e}`;
    d.addEventListener('mousedown', (ev) => { if (ev.button === 0) { ev.preventDefault(); call('begin', e); } });
    edges.append(d);
  }
  document.body.append(edges);

  // ---- maximised or not ----
  function setMax(on) {
    root.classList.toggle('maximized', !!on);
    maxBtn.replaceChildren(svg(on ? 'restore' : 'max'));
    const label = on ? 'Restore' : 'Maximise';
    maxBtn.title = label;
    maxBtn.setAttribute('aria-label', label);
  }
  window.eiqTitlebar = { setMax };

  // ---- moving: press on the bar; a second press soon after maximises, as on a Windows title bar ----
  let lastDown = 0;
  bar.addEventListener('mousedown', (ev) => {
    if (ev.button !== 0 || ev.target.closest('button')) return;
    ev.preventDefault();
    const now = Date.now();
    if (now - lastDown < 450) {
      lastDown = 0;
      call('toggle_maximize').then((m) => { if (m !== null) setMax(m); });
      return;
    }
    lastDown = now;
    call('begin', 'move');
  });

  minBtn.addEventListener('click', () => call('minimize'));
  maxBtn.addEventListener('click', () => call('toggle_maximize').then((m) => { if (m !== null) setMax(m); }));
  closeBtn.addEventListener('click', () => call('close'));

  // ---- back and forward ----
  function refreshNav() {
    const nav = window.navigation;
    backBtn.disabled = nav && 'canGoBack' in nav ? !nav.canGoBack : history.length < 2;
    fwdBtn.disabled = nav && 'canGoForward' in nav ? !nav.canGoForward : false;
  }
  backBtn.addEventListener('click', () => history.back());
  fwdBtn.addEventListener('click', () => history.forward());
  refreshNav();
  if (window.navigation) window.navigation.addEventListener('currententrychange', refreshNav);

  // ---- zoom (WebView2's own) ----
  const ZOOMS = [0.67, 0.75, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2];
  let zoom = parseFloat(localStorage.getItem('eiq-zoom') || '1') || 1;
  function setZoom(z) {
    zoom = z;
    localStorage.setItem('eiq-zoom', String(z));
    call('set_zoom', z);
  }
  function stepZoom(dir) {
    let i = ZOOMS.findIndex((z) => Math.abs(z - zoom) < 0.001);
    if (i < 0) i = ZOOMS.indexOf(1);
    setZoom(ZOOMS[Math.max(0, Math.min(ZOOMS.length - 1, i + dir))]);
  }

  // ---- the menu ----
  const menu = document.createElement('div');
  menu.className = 'tb-menu';
  menu.hidden = true;
  menu.setAttribute('role', 'menu');
  document.body.append(menu);
  const updateNote = document.createElement('span');

  function item(label, keys, run) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'tb-mi';
    b.setAttribute('role', 'menuitem');
    const l = document.createElement('span');
    l.textContent = label;
    b.append(l);
    if (keys) {
      const k = document.createElement('kbd');
      k.textContent = keys;
      b.append(k);
    }
    b.addEventListener('click', () => { closeMenu(); run(); });
    return b;
  }
  function sep() { return document.createElement('hr'); }
  const here = location.pathname;
  function go(path) { if (here !== path) location.href = path; }

  async function checkUpdates() {
    openMenu();
    updateNote.textContent = 'Checking…';
    try {
      await fetch('/api/update/check', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Quantizer': '1' }, body: '{}' });
      for (let i = 0; i < 20; i++) {
        await new Promise((r) => setTimeout(r, 500));
        const u = await (await fetch('/api/update')).json();
        if (u.state === 'checking') continue;
        if (!u.enabled) updateNote.textContent = 'Updates come with the installed app';
        else if (u.state === 'error') updateNote.textContent = 'Could not check. Try again later.';
        else if (u.state === 'downloading') updateNote.textContent = `Downloading ${u.latest}`;
        else if (u.state === 'ready') updateNote.textContent = `${u.latest} is ready`;
        else updateNote.textContent = `Up to date (${u.current})`;
        return;
      }
    } catch (e) {
      updateNote.textContent = 'Could not check.';
    }
  }

  function build() {
    const ver = document.createElement('div');
    ver.className = 'tb-ver';
    ver.textContent = 'Enkefalos IQ';
    fetch('/api/update').then((r) => r.json()).then((u) => { ver.textContent = `Enkefalos IQ ${u.current}`; }).catch(() => {});
    const upd = item('Check for updates', '', checkUpdates);
    updateNote.className = 'tb-note';
    upd.firstChild.append(updateNote);
    menu.replaceChildren(
      item('Home', '', () => go('/')),
      item('Infer', '', () => go('/chat')),
      item('Quantize', '', () => go('/quantize')),
      item('Create', '', () => go('/create')),
      sep(),
      item('Reload', 'Ctrl+R', () => location.reload()),
      item('Zoom in', 'Ctrl+=', () => stepZoom(1)),
      item('Zoom out', 'Ctrl+−', () => stepZoom(-1)),
      item('Actual size', 'Ctrl+0', () => setZoom(1)),
      sep(),
      upd,
      sep(),
      item('Quit', 'Alt+F4', () => call('close')),
      ver,
    );
  }
  function openMenu() {
    if (!menu.childElementCount) build();
    const r = menuBtn.getBoundingClientRect();
    menu.style.left = `${r.left}px`;
    menu.style.top = `${r.bottom + 4}px`;
    menu.hidden = false;
    menuBtn.classList.add('on');
  }
  function closeMenu() {
    menu.hidden = true;
    menuBtn.classList.remove('on');
  }
  menuBtn.addEventListener('click', () => (menu.hidden ? openMenu() : closeMenu()));
  document.addEventListener('mousedown', (e) => {
    if (!menu.hidden && !menu.contains(e.target) && !menuBtn.contains(e.target)) closeMenu();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !menu.hidden) { closeMenu(); return; }
    if (!e.ctrlKey || e.altKey) return;
    if (e.key === '=' || e.key === '+') { e.preventDefault(); stepZoom(1); }
    else if (e.key === '-') { e.preventDefault(); stepZoom(-1); }
    else if (e.key === '0') { e.preventDefault(); setZoom(1); }
  });

  // ---- once the window's API is there: its state, and the saved zoom ----
  function ready() {
    call('is_maximized').then((m) => { if (m !== null) setMax(m); });
    if (Math.abs(zoom - 1) > 0.001) call('set_zoom', zoom);
  }
  if (win()) ready();
  else window.addEventListener('pywebviewready', ready, { once: true });
})();

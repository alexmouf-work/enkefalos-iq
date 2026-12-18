// The update bar: shown on every page while a new version downloads or is ready to install.
(function () {
  let hidden = sessionStorage.getItem('eiq-update-later') || '';
  let bar = null;

  function post(path) {
    return fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Quantizer': '1' }, body: '{}' })
      .then(async (r) => { const d = await r.json().catch(() => ({})); if (!r.ok) throw new Error(d.error || `Error ${r.status}`); return d; });
  }

  function make() {
    bar = document.createElement('div');
    bar.className = 'upd';
    bar.setAttribute('role', 'status');
    bar.innerHTML = '<span class="upd-t"></span><span class="upd-meter" hidden><i></i></span>'
      + '<button class="zb upd-later" type="button">Later</button>'
      + '<button class="zb zgo upd-go" type="button">Restart now</button>';
    bar.querySelector('.upd-later').addEventListener('click', () => {
      hidden = bar.dataset.v || '';
      sessionStorage.setItem('eiq-update-later', hidden);
      bar.hidden = true;
      room();
    });
    bar.querySelector('.upd-go').addEventListener('click', async (e) => {
      const b = e.currentTarget;
      b.disabled = true;
      try {
        await post('/api/update/install');
        bar.querySelector('.upd-t').textContent = 'Installing the update. Enkefalos IQ opens again when it is done.';
      } catch (err) {
        bar.querySelector('.upd-t').textContent = err.message;
        b.disabled = false;
      }
    });
    document.body.appendChild(bar);
  }

  // the page keeps the room the bar takes, so the bar never covers a button (app.css: --upd)
  function room() {
    const h = bar && !bar.hidden ? bar.getBoundingClientRect().height + 40 : 0;
    document.documentElement.style.setProperty('--upd', `${Math.ceil(h)}px`);
  }
  window.addEventListener('resize', room);

  function render(u) {
    const show = u && u.enabled && (u.state === 'downloading' || u.state === 'ready') && u.latest && u.latest !== hidden;
    if (!show) { if (bar && u && u.state !== 'installing') bar.hidden = true; room(); return; }
    if (!bar) make();
    bar.hidden = false;
    bar.dataset.v = u.latest;
    const t = bar.querySelector('.upd-t');
    const meter = bar.querySelector('.upd-meter');
    const go = bar.querySelector('.upd-go');
    if (u.state === 'downloading') {
      const pct = u.total ? Math.floor((100 * u.done) / u.total) : null;
      t.textContent = `Downloading Enkefalos IQ ${u.latest}${pct === null ? '' : ` · ${pct}%`}`;
      meter.hidden = pct === null;
      if (pct !== null) meter.firstChild.style.width = `${pct}%`;
      go.hidden = true;
    } else {
      t.textContent = u.needs_admin
        ? `Version ${u.latest} is ready. The app is installed for all users, so Windows asks for permission to install it.`
        : `Version ${u.latest} is ready. It installs when you close the app.`;
      meter.hidden = true;
      go.hidden = false;
    }
    room();
  }

  // the running version, very small at the foot on the right (app.css .vtag)
  function tag(u) {
    if (!u || !u.current) return;
    let t = document.querySelector('.vtag');
    if (!t) {
      t = document.createElement('span');
      t.className = 'vtag';
      document.body.appendChild(t);
    }
    t.textContent = `v${u.current}`;
  }

  async function poll() {
    try {
      const r = await fetch('/api/update');
      if (r.ok) { const u = await r.json(); tag(u); render(u); }
    } catch (e) { /* the app is closing */ }
  }

  poll();
  setInterval(poll, 5000);
})();

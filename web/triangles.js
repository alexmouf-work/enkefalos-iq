/* LEMMA's tessellated triangles (lemma src/look/triangles/), in plain JavaScript for every page.

   - The field (field.ts, run.ts): one canvas over the window. Nothing at rest; under the pointer a dome of faint
     triangle outlines, streaming behind it like a comet while it moves; a press pushes the sheet under and lets a
     wave roll out. It keeps clear of every line of text and of an open dialog (style rules: S521, S528, S530). On a
     hovered accent button (.zgo) it draws the button's moving facets over the CSS rest texture (app.css).
   - The home page's background (restLattice.ts; LEMMA's getting started): the lattice's faint outlines with a few
     triangles filled, each brightening and fading at its own pace; the field lies behind the page there
     (`<body data-tri-under>`).
   - A popup's veil (VeilTriangles.tsx, veilSweep.ts): every shown `.veil` carries the lattice, light on the dark in
     both themes; the veil fades in, and once it is closed its ghost fades out.
   - The light/dark switch (themeWave.ts): the new theme spreads out of the button pressed, a triangle at a time.
     `themeWave(button, apply)` is called by the pages' theme buttons.

   With reduced motion asked for, the field lies still, the lattice is drawn once, the veil and the theme change at
   once. Frames are asked for only while something moves, never while the tab is hidden. */
'use strict';

(function () {
  const TURN = (Math.PI * 2) / 3;
  const reducedMotion = () => !!window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
  const isLight = () => document.documentElement.classList.contains('light');
  const smooth = (e0, e1, x) => {
    const t = Math.min(1, Math.max(0, (x - e0) / (e1 - e0)));
    return t * t * (3 - 2 * t);
  };
  const ease = (a, b, k) => a + (b - a) * k;
  function roundRect(g, x, y, w, h, r) {
    if (g.roundRect) g.roundRect(x, y, w, h, r);
    else g.rect(x, y, w, h);
  }

  // ---- frames (framesState.ts): asked for only while something moves, none while the tab is hidden ----------------

  function framesStep(s, e) {
    if (s.at === 'ended') return s;
    switch (e) {
      case 'end': return { at: 'ended' };
      case 'stir': return s.at === 'hidden' ? { at: 'hidden', wanted: true } : { at: 'running' };
      case 'still': return s.at === 'hidden' ? { at: 'hidden', wanted: false } : { at: 'resting' };
      case 'hide': return s.at === 'hidden' ? s : { at: 'hidden', wanted: s.at === 'running' };
      case 'show': return s.at !== 'hidden' ? s : s.wanted ? { at: 'running' } : { at: 'resting' };
    }
    return s;
  }
  class Frames {
    constructor(draw) {
      this.draw = draw;
      this.id = 0;
      this.status = document.hidden ? { at: 'hidden', wanted: false } : { at: 'resting' };
      this.frame = (now) => {
        if (this.status.at !== 'running') return;
        if (this.draw(now)) this.id = requestAnimationFrame(this.frame);
        else this.status = framesStep(this.status, 'still');
      };
    }
    send(e) {
      const from = this.status;
      this.status = framesStep(from, e);
      if (from.at !== 'running' && this.status.at === 'running') this.id = requestAnimationFrame(this.frame);
      else if (from.at === 'running' && this.status.at !== 'running') cancelAnimationFrame(this.id);
    }
  }

  // ---- the field's triangles (field.ts) ----------------------------------------------------------------------------

  /** Over the whole app: nothing at rest, about 4 % at the top of the dome, the dome about 120 px. */
  const APP_LOOK = { side: 14, base: 0, rise: 0.042, reach: 120, grow: 0.14 };
  /** A hovered accent button: its facets stronger all over, a larger, higher dome round the pointer. */
  const BUTTON_LOOK = { side: 9, base: 0.12, rise: 0.4, reach: 84, grow: 0.32 };
  const WAVE_SPEED = 0.45;
  const WAVE_LIFE = 2600;
  const WAVE_WIDTH = 30;
  const REVEAL_SPEED = 1.4;
  const STEP_MS = 1000 / 60;
  const TRAIL_MS = 340;
  const SPINE = 16;
  const STILL = 0.002;

  /** The lattice covering w × h, a row and a column beyond each edge; a triangle points up when (place + row) is even. */
  function lattice(w, h, side) {
    const rh = (side * Math.sqrt(3)) / 2;
    const out = [];
    for (let j = -1; j * rh < h + rh; j++)
      for (let k = -1; (k * side) / 2 < w + side; k++) {
        const up = (((k + j) % 2) + 2) % 2 === 0;
        out.push({
          x: (k * side) / 2, y: j * rh + (up ? (2 * rh) / 3 : rh / 3), up,
          show: 0, z: 0, vz: 0, rot: 0, rotTo: 0, hit: 0, fade: 1,
        });
      }
    return out;
  }

  /** Where the sheet wants to be at distance d from the cursor: a broad low dome; under while pressing. */
  function dome(d, reach, pressing) {
    const f = 1 - smooth(0, reach, d);
    return pressing ? -1.1 * f * f : f * f;
  }

  const trimTrail = (trail, now) => trail.filter((p) => now - p.t <= TRAIL_MS);

  /** The comet over the cursor's recent path: the head at the newest point, the tail one shape back along it. */
  function comet(trail, now, reach) {
    const kept = trimTrail(trail, now);
    const head = kept[kept.length - 1];
    if (!head) return null;
    const back = [{ p: head, s: 0 }];
    for (let i = kept.length - 2; i >= 0; i--) {
      const a = back[back.length - 1], p = kept[i];
      back.push({ p, s: a.s + Math.hypot(p.x - a.p.x, p.y - a.p.y) });
    }
    const total = back[back.length - 1].s;
    const m = smooth(0, 60, total);
    const headReach = reach * (1 - 0.2 * m);
    const tail = [];
    if (total > 2)
      for (let i = 0, j = 0; i <= SPINE; i++) {
        const s = (total * i) / SPINE;
        while (j < back.length - 2 && back[j + 1].s < s) j++;
        const a = back[j], b = back[j + 1] || a;
        const k = b.s > a.s ? Math.min(1, (s - a.s) / (b.s - a.s)) : 0;
        const u = i / SPINE;
        const age = a.p.t + (b.p.t - a.p.t) * k;
        tail.push({
          x: a.p.x + (b.p.x - a.p.x) * k,
          y: a.p.y + (b.p.y - a.p.y) * k,
          r: headReach * (0.5 + 0.55 * u),
          lift: 0.9 * m * (1 - u) ** 1.2 * (1 - smooth(0, TRAIL_MS, now - age)),
        });
      }
    let l = head.x - headReach, t = head.y - headReach, r = head.x + headReach, b = head.y + headReach;
    for (const c of tail) {
      l = Math.min(l, c.x - c.r);
      t = Math.min(t, c.y - c.r);
      r = Math.max(r, c.x + c.r);
      b = Math.max(b, c.y + c.r);
    }
    return { x: head.x, y: head.y, reach: headReach, m, tail, box: { l, t, r, b } };
  }

  /** The tail's lift at (x, y): one shape that narrows and fades evenly. */
  function tailLift(x, y, tail) {
    let z = 0;
    for (let i = 1; i < tail.length; i++) {
      const a = tail[i - 1], b = tail[i];
      const rr = Math.max(a.r, b.r);
      if (x < Math.min(a.x, b.x) - rr || x > Math.max(a.x, b.x) + rr || y < Math.min(a.y, b.y) - rr || y > Math.max(a.y, b.y) + rr)
        continue;
      const vx = b.x - a.x, vy = b.y - a.y, len2 = vx * vx + vy * vy;
      const k = len2 > 0 ? Math.max(0, Math.min(1, ((x - a.x) * vx + (y - a.y) * vy) / len2)) : 0;
      const r = a.r + (b.r - a.r) * k;
      const dx = x - (a.x + vx * k), dy = y - (a.y + vy * k);
      const d2 = dx * dx + dy * dy;
      if (d2 >= r * r) continue;
      const g = 1 - smooth(0, r, Math.sqrt(d2));
      z = Math.max(z, (a.lift + (b.lift - a.lift) * k) * g * g);
    }
    return z;
  }

  function cometLift(x, y, c, pressing) {
    if (x < c.box.l || x > c.box.r || y < c.box.t || y > c.box.b) return 0;
    const d = Math.hypot(x - c.x, y - c.y);
    if (pressing) return dome(d, c.reach, true);
    const f = 1 - smooth(0, c.reach, d);
    return Math.max(f ** (2 - 0.6 * c.m), tailLift(x, y, c.tail));
  }

  /** A press's wave at distance d, age ms after it: each triangle sinks, then lifts, as the front passes. */
  function waveLift(age, d) {
    const x = (d - age * WAVE_SPEED) / WAVE_WIDTH;
    if (Math.abs(x) >= 2) return 0;
    return -Math.sin(x * Math.PI) * 0.8 * Math.exp(-age / 900) * (1 - Math.abs(x) / 2);
  }
  const wavePassed = (age, d) => d < age * WAVE_SPEED;

  /** One step of the spring towards `to`: it overshoots and settles, as paper on water does. */
  function stepTri(t, zTo, want, reduce) {
    if (reduce) {
      t.z = 0; t.vz = 0; t.show = want; t.rot = t.rotTo = 0;
      return false;
    }
    const v = (t.vz + (zTo - t.z) * 0.12) * 0.8;
    t.z += v;
    t.vz = v;
    t.show = ease(t.show, want, want > t.show ? 0.22 : 0.07);
    t.rot = ease(t.rot, t.rotTo, 0.12);
    const moving = Math.abs(t.vz) > STILL || Math.abs(t.z - zTo) > STILL || Math.abs(t.show - want) > STILL
      || Math.abs(t.rot - t.rotTo) > STILL;
    if (!moving) {
      t.z = zTo; t.vz = 0; t.show = want;
      t.rot = t.rotTo = 0;
    }
    return moving;
  }

  /** One triangle as drawn: brighter, larger and higher where lifted, leaning away from the cursor; or null. */
  function triLook(t, look, dx, dy, facet) {
    const z = t.z, up = Math.max(0, z), dn = Math.max(0, -z);
    const alpha = (look.base + up * look.rise) * (1 - 0.55 * Math.min(1, dn)) * t.show * t.fade;
    if (t.show < 0.01 || alpha < 0.005) return null;
    const sc = (facet ? 0.93 : 0.8) * (0.6 + 0.4 * t.show) * (1 + look.grow * z);
    const d = Math.hypot(dx, dy);
    const push = d > 0 ? (1.2 * up) / d : 0;
    return {
      alpha,
      cx: t.x + dx * push,
      cy: t.y + dy * push - 1.1 * z,
      r: (look.side / Math.sqrt(3)) * sc,
      rot: t.rot + (1 - t.show) * -TURN * 0.5 + (t.up ? 0 : Math.PI),
      lift: up,
    };
  }

  /** The places in `lattice(w, h, side)` of the triangles whose centres fall in `box` (and a row and a column more). */
  function latticeIn(w, h, side, box) {
    const rh = (side * Math.sqrt(3)) / 2;
    const kMax = Math.ceil((2 * (w + side)) / side) - 1;
    const jMax = Math.ceil((h + rh) / rh) - 1;
    const cols = kMax + 2;
    const j0 = Math.max(-1, Math.floor(box.t / rh) - 1), j1 = Math.min(jMax, Math.ceil(box.b / rh) + 1);
    const k0 = Math.max(-1, Math.floor((2 * box.l) / side) - 1), k1 = Math.min(kMax, Math.ceil((2 * box.r) / side) + 1);
    const out = [];
    for (let j = j0; j <= j1; j++) for (let k = k0; k <= k1; k++) out.push((j + 1) * cols + (k + 1));
    return out;
  }

  /** A facet's own fill: the up ones darker than the down ones, like the faces of small pyramids. */
  const facetAlpha = (l, up) => Math.min(1, l.alpha * (up ? 1.15 : 0.45));

  /** Near words the triangles fade over about 22 px: to `floor` of their strength, the field's to nothing. */
  function fadeNear(x, y, boxes, floor = 0.1) {
    let f = 1;
    for (const [x0, y0, x1, y1] of boxes) {
      const ox = Math.max(x0 - x, 0, x - x1), oy = Math.max(y0 - y, 0, y - y1);
      if (ox < 24 && oy < 24) f = Math.min(f, floor + (1 - floor) * smooth(0, 22, Math.hypot(ox, oy)));
    }
    return f;
  }

  /** Boxes in cells 48 px square, so a triangle looks only at those near it. */
  function boxGrid(boxes) {
    const C = 48, cells = new Map();
    for (const bx of boxes)
      for (let cx = Math.floor((bx[0] - 24) / C); cx <= Math.floor((bx[2] + 24) / C); cx++)
        for (let cy = Math.floor((bx[1] - 24) / C); cy <= Math.floor((bx[3] + 24) / C); cy++) {
          const k = cx * 100003 + cy;
          let cell = cells.get(k);
          if (!cell) cells.set(k, (cell = []));
          cell.push(bx);
        }
    const none = [];
    return (x, y) => cells.get(Math.floor(x / C) * 100003 + Math.floor(y / C)) || none;
  }

  const stepsFor = (ms) => Math.max(1, Math.min(4, Math.round(ms / STEP_MS)));

  // ---- the pointer (pointerState.ts) -------------------------------------------------------------------------------

  function pointerStep(s, e) {
    switch (e.type) {
      case 'move': return { at: s.at === 'pressing' ? 'pressing' : 'over', x: e.x, y: e.y };
      case 'down': return { at: 'pressing', x: e.x, y: e.y };
      case 'up': return { at: 'over', x: e.x, y: e.y };
      case 'cancel': return s.at === 'pressing' ? { at: 'over', x: s.x, y: s.y } : s;
      case 'leave': return { at: 'away' };
    }
    return s;
  }
  const waveFrom = (from, e) => (from.at === 'pressing' && e.type === 'up' ? { x: e.x, y: e.y } : null);

  // ---- what the field reads from the page (scene.ts) ---------------------------------------------------------------

  const meets = (q, g) => q.right >= g.l && q.left <= g.r && q.bottom >= g.t && q.top <= g.b;

  /** Every line of text shown inside the region, as [x0, y0, x1, y1] in the window. */
  function textBoxes(region, skip) {
    const out = [];
    const range = document.createRange();
    const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
      acceptNode(n) {
        if (n.nodeType === Node.TEXT_NODE)
          return n.nodeValue && n.nodeValue.trim() ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP;
        if (n === skip || /^(SCRIPT|STYLE|NOSCRIPT|CANVAS|svg)$/.test(n.nodeName)) return NodeFilter.FILTER_REJECT;
        const q = n.getBoundingClientRect();
        if (q.width === 0 && q.height === 0) return NodeFilter.FILTER_SKIP;
        return meets(q, region) ? NodeFilter.FILTER_SKIP : NodeFilter.FILTER_REJECT;
      },
    });
    for (let n = walk.nextNode(); n; n = walk.nextNode()) {
      range.selectNodeContents(n);
      for (const q of range.getClientRects())
        if (q.width >= 2 && q.height >= 2 && meets(q, region)) out.push([q.left, q.top, q.right, q.bottom]);
    }
    return out;
  }

  /** The backdrops that dim the page under a dialog, and the dialogs over them (chat.js makes some without a role). */
  const VEILS = '[class*="veil"]';
  const DIALOGS = '[role="dialog"], [role="alertdialog"], [aria-modal="true"], dialog[open], .veil > .dialog';

  /** While a backdrop dims most of the window, the boxes of the dialogs over it; else none. */
  function dialogHoles() {
    const W = innerWidth, H = innerHeight;
    const dimmed = [...document.querySelectorAll(VEILS)].some((v) => {
      const q = v.getBoundingClientRect();
      return q.width * q.height > 0.5 * W * H;
    });
    if (!dimmed) return [];
    const out = [];
    for (const d of document.querySelectorAll(DIALOGS)) {
      const q = d.getBoundingClientRect();
      if (q.width < 1 || q.height < 1 || (q.width >= W * 0.98 && q.height >= H * 0.98)) continue;
      out.push({ x: q.left, y: q.top, w: q.width, h: q.height, radius: parseFloat(getComputedStyle(d).borderTopLeftRadius) || 0 });
    }
    return out;
  }

  // ---- where a hovered button's facets may be drawn (shownArea.ts) -------------------------------------------------

  const meet = (a, b) => ({
    left: Math.max(a.left, b.left), top: Math.max(a.top, b.top),
    right: Math.min(a.right, b.right), bottom: Math.min(a.bottom, b.bottom),
  });
  const empty = (b) => b.right <= b.left || b.bottom <= b.top;
  const inside = (b, x, y) => x >= b.left && x <= b.right && y >= b.top && y <= b.bottom;
  function shownArea(el, clips, covers) {
    const box = clips.reduce(meet, el);
    if (empty(box)) return null;
    return { box, covers: covers.map((c) => meet(c, box)).filter((c) => !empty(c)) };
  }
  const onShown = (a, x, y) => !!a && inside(a.box, x, y) && !a.covers.some((c) => inside(c, x, y));

  // ---- the field drawn (run.ts) ------------------------------------------------------------------------------------

  /** The accent buttons: their rest texture is CSS (app.css .zgo::before); the field draws only their hover. */
  const BUTTONS = '.zgo';
  const SCENE_MS = 200;
  const SLACK = 160;
  const LIGHT_INK = '248,248,247';
  const DARK_INK = '23,20,15';

  /** Each triangle traced into one path per strength, so a still field is one stroke. */
  class Batches {
    constructor() { this.paths = new Map(); }
    add(l, alpha, width) {
      const key = Math.round(alpha * 500) * 8 + Math.round(width * 2);
      let p = this.paths.get(key);
      if (!p) this.paths.set(key, (p = new Path2D()));
      for (let i = 0; i < 4; i++) {
        const a = l.rot - Math.PI / 2 + (i % 3) * TURN;
        const x = l.cx + l.r * Math.cos(a), y = l.cy + l.r * Math.sin(a);
        if (i) p.lineTo(x, y);
        else p.moveTo(x, y);
      }
    }
    stroke(g, ink) {
      g.lineCap = 'round';
      for (const [key, p] of this.paths) {
        g.strokeStyle = `rgba(${ink},${Math.floor(key / 8) / 500})`;
        g.lineWidth = (key % 8) / 2;
        g.stroke(p);
      }
    }
    fill(g, ink) {
      for (const [key, p] of this.paths) {
        g.fillStyle = `rgba(${ink},${Math.floor(key / 8) / 500})`;
        g.fill(p);
      }
    }
  }

  const rgbOf = (css) => {
    const m = css.match(/[\d.]+/g);
    return m && m.length >= 3 ? m.slice(0, 3).join(',') : DARK_INK;
  };

  /** Moves a field's triangles one frame on; returns whether any still moves. */
  function stepField(tris, steps, now, waves, lift, want, reduce, awake) {
    let moving = !reduce && waves.length > 0;
    for (const t of tris) {
      let zTo = 0;
      if (lift && !reduce) zTo = lift(t.x, t.y);
      if (!reduce)
        for (const w of waves) {
          const age = now - w.t, d = Math.hypot(t.x - w.x, t.y - w.y);
          zTo += waveLift(age, d);
          if (t.hit < w.id && wavePassed(age, d)) {
            t.hit = w.id;
            t.rotTo += TURN;
          }
        }
      const show = want(t);
      let m = false;
      for (let s = 0; s < steps; s++) m = stepTri(t, zTo, show, reduce);
      moving = moving || m;
      if (awake) {
        if (m || t.z !== 0) awake.add(t);
        else awake.delete(t);
      }
    }
    return moving;
  }

  function startField(canvas) {
    const g = canvas.getContext('2d');
    if (!g) return;
    const motion = matchMedia('(prefers-reduced-motion: reduce)');
    let pointer = { at: 'away' };
    let w = 0, h = 0, tris = [], waves = [], wid = 0, last = 0, buttons = [];
    const awake = new Set();
    let drawn = null;
    let dirty = { l: Infinity, t: Infinity, r: -Infinity, b: -Infinity };
    let paused = false;
    let trail = [];
    let scene = null;
    const mark = (l, t, r, b) => {
      dirty = { l: Math.min(dirty.l, l), t: Math.min(dirty.t, t), r: Math.max(dirty.r, r), b: Math.max(dirty.b, b) };
    };
    const pick = (near) => {
      if (!near) return [...awake];
      const out = new Set(awake);
      for (const i of latticeIn(w, h, APP_LOOK.side, near)) {
        const t = tris[i];
        if (t) out.add(t);
      }
      return [...out];
    };

    const frames = new Frames(draw);
    const stir = () => frames.send('stir');

    function resize() {
      // the field's hairlines at the screen's own pixels, as LEMMA's run.ts draws them
      const dpr = devicePixelRatio || 1;
      w = innerWidth;
      h = innerHeight;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      tris = lattice(w, h, APP_LOOK.side);
      scene = null;
      awake.clear();
      drawn = null;
      for (const t of tris) t.show = 1;
      stir();
    }

    function clipsOf(el) {
      const out = [];
      for (let a = el.parentElement; a; a = a.parentElement) {
        const s = getComputedStyle(a);
        if (s.overflowX !== 'visible' || s.overflowY !== 'visible') out.push(a);
      }
      return out;
    }

    function addButton(el) {
      if (buttons.some((b) => b.el === el)) return;
      const cs = getComputedStyle(el);
      const bw = el.offsetWidth, bh = el.offsetHeight;
      if (!bw || !bh) return;
      const bt = lattice(bw, bh, BUTTON_LOOK.side);
      for (const t of bt) {
        t.x += el.clientLeft;
        t.y += el.clientTop;
      }
      buttons.push({
        el, w: bw, h: bh, tris: bt, ink: rgbOf(cs.color), radius: parseFloat(cs.borderTopLeftRadius) || 0,
        enter: null, waves: [], labels: [], frame: 0, clips: clipsOf(el),
      });
    }

    /** The label's lines and its pictures in the button's own pixels: its facets fade near them. */
    function labelsOf(b, r, k) {
      const out = [];
      const add = (q) => {
        if (q.width && q.height) out.push([(q.left - r.left) / k, (q.top - r.top) / k, (q.right - r.left) / k, (q.bottom - r.top) / k]);
      };
      const range = document.createRange();
      const walk = document.createTreeWalker(b.el, NodeFilter.SHOW_TEXT);
      for (let n = walk.nextNode(); n; n = walk.nextNode()) {
        if (!n.nodeValue || !n.nodeValue.trim()) continue;
        range.selectNodeContents(n);
        for (const q of range.getClientRects()) add(q);
      }
      for (const p of b.el.querySelectorAll('img, svg, canvas')) add(p.getBoundingClientRect());
      return out;
    }

    function drawButton(b, now, steps, reduce) {
      if (!b.el.isConnected) return false;
      const r = b.el.getBoundingClientRect();
      const k = r.width / b.w || 1;
      const shown = shownArea(
        r,
        b.clips.map((a) => a.getBoundingClientRect()),
        [...document.querySelectorAll('[data-covers-accent]')].map((c) => c.getBoundingClientRect()),
      );
      const over = pointer.at !== 'away' ? pointer : null;
      const on = !!over && onShown(shown, over.x, over.y) && !b.el.disabled;
      const local = over ? { x: (over.x - r.left) / k, y: (over.y - r.top) / k } : null;
      if (on && !b.enter && local) b.enter = { x: local.x, y: local.y, t: now };
      if (!on) b.enter = null;
      b.waves = b.waves.filter((v) => now - v.t < WAVE_LIFE);
      if (b.frame++ % 6 === 0) b.labels = labelsOf(b, r, k);
      const enter = b.enter;
      const moving = stepField(
        b.tris, steps, now, b.waves,
        on && local ? (x, y) => dome(Math.hypot(x - local.x, y - local.y), BUTTON_LOOK.reach, pointer.at === 'pressing') : null,
        (t) => (enter && (now - enter.t) * REVEAL_SPEED > Math.hypot(t.x - enter.x, t.y - enter.y) ? 1 : 0),
        reduce,
      );
      const batch = new Batches();
      for (const t of b.tris) {
        t.fade = fadeNear(t.x, t.y, b.labels);
        const l = triLook(t, BUTTON_LOOK, local ? t.x - local.x : 0, local ? t.y - local.y : 0, true);
        if (l) batch.add(l, facetAlpha(l, t.up), 0);
      }
      mark(r.left - 2, r.top - 2, r.right + 2, r.bottom + 2);
      if (!shown) return on || moving;
      g.save();
      g.beginPath();
      for (const q of [shown.box, ...shown.covers]) g.rect(q.left, q.top, q.right - q.left, q.bottom - q.top);
      g.clip('evenodd');
      g.translate(r.left, r.top);
      g.scale(k, k);
      g.beginPath();
      roundRect(g, 0, 0, b.w, b.h, b.radius);
      g.clip();
      batch.fill(g, b.ink);
      g.restore();
      return on || moving;
    }

    function readScene(now, lifted) {
      const want = waves.length > 0 || !lifted
        ? { l: 0, t: 0, r: w, b: h }
        : { l: lifted.box.l - 24, t: lifted.box.t - 24, r: lifted.box.r + 24, b: lifted.box.b + 24 };
      const held = scene && scene.region;
      if (scene && held && now - scene.at < SCENE_MS && want.l >= held.l && want.t >= held.t && want.r <= held.r && want.b <= held.b)
        return scene;
      const region = want.r - want.l >= w ? want : { l: want.l - SLACK, t: want.t - SLACK, r: want.r + SLACK, b: want.b + SLACK };
      scene = { near: boxGrid(textBoxes(region, canvas)), holes: dialogHoles(), at: now, region };
      return scene;
    }

    function draw(now) {
      const steps = last ? stepsFor(now - last) : 1;
      last = now;
      const reduce = motion.matches;
      const ink = isLight() ? DARK_INK : LIGHT_INK;
      waves = waves.filter((v) => now - v.t < WAVE_LIFE);
      if (drawn) g.clearRect(drawn.l, drawn.t, drawn.r - drawn.l, drawn.b - drawn.t);
      drawn = null;
      dirty = { l: Infinity, t: Infinity, r: -Infinity, b: -Infinity };
      if (paused && !buttons.length) {
        // the page scrolled under the cursor: the field lies flat until it moves again
        for (const t of awake) {
          t.z = t.vz = 0;
          t.rot = t.rotTo = 0;
        }
        awake.clear();
        waves = [];
        last = 0;
        return false;
      }
      const over = pointer.at !== 'away' ? pointer : null;
      trail = trimTrail(trail, now);
      const lifted = over ? comet(reduce ? [] : trail, now, APP_LOOK.reach) : null;
      const pressing = pointer.at === 'pressing';
      const reach = APP_LOOK.reach + 2 * APP_LOOK.side;
      const near = over && !reduce
        ? lifted
          ? { l: lifted.box.l - 2 * APP_LOOK.side, t: lifted.box.t - 2 * APP_LOOK.side, r: lifted.box.r + 2 * APP_LOOK.side, b: lifted.box.b + 2 * APP_LOOK.side }
          : { l: over.x - reach, t: over.y - reach, r: over.x + reach, b: over.y + reach }
        : null;
      const live = waves.length ? tris : pick(near);
      let moving = stepField(
        live, steps, now, waves,
        over
          ? lifted
            ? (x, y) => cometLift(x, y, lifted, pressing)
            : (x, y) => dome(Math.hypot(x - over.x, y - over.y), APP_LOOK.reach, pressing)
          : null,
        () => 1, reduce, awake,
      );
      moving = moving || (!reduce && trail.length > 1);
      const batch = new Batches();
      let seen = null;
      for (const t of live) {
        const l = triLook(t, APP_LOOK, over ? t.x - over.x : 0, over ? t.y - over.y : 0, false);
        if (!l) continue;
        if (!seen) seen = readScene(now, lifted);
        // a clear space round every line of text
        const alpha = l.alpha * fadeNear(t.x, t.y, seen.near(t.x, t.y), 0);
        if (alpha >= 0.005) {
          batch.add(l, alpha, 0.8 + 0.3 * l.lift);
          mark(l.cx - l.r - 2, l.cy - l.r - 2, l.cx + l.r + 2, l.cy + l.r + 2);
        }
      }
      batch.stroke(g, ink);
      // not over a dialog the page is dimmed under
      if (seen && seen.holes.length) {
        g.save();
        g.globalCompositeOperation = 'destination-out';
        for (const o of seen.holes) {
          g.beginPath();
          roundRect(g, o.x, o.y, o.w, o.h, o.radius);
          g.fill();
        }
        g.restore();
      }
      buttons = buttons.filter((b) => {
        const keep = drawButton(b, now, steps, reduce);
        moving = moving || (keep && !reduce);
        return keep;
      });
      if (dirty.l < dirty.r) drawn = dirty;
      if (!moving) last = 0;
      return moving;
    }

    const send = (e) => {
      const from = pointer;
      pointer = pointerStep(from, e);
      if (pointer.at === 'away') trail = [];
      else if (e.type === 'move') {
        const t = performance.now();
        trail.push({ x: e.x, y: e.y, t });
        while (trail.length && t - trail[0].t > TRAIL_MS) trail.shift();
      }
      if (e.type === 'move') paused = false;
      const at = waveFrom(from, e);
      if (at && !motion.matches) {
        const t = performance.now();
        waves.push({ x: at.x, y: at.y, t, id: ++wid });
        for (const b of buttons) {
          const r = b.el.getBoundingClientRect();
          if (at.x < r.left || at.x > r.right || at.y < r.top || at.y > r.bottom) continue;
          const k = r.width / b.w || 1;
          b.waves.push({ x: (at.x - r.left) / k, y: (at.y - r.top) / k, t, id: ++wid });
        }
      }
      // with reduced motion the field lies still: only a button's facets answer the cursor
      if (!motion.matches || buttons.length) stir();
    };
    const opts = { passive: true };
    addEventListener('pointermove', (e) => send({ type: 'move', x: e.clientX, y: e.clientY }), opts);
    addEventListener('pointerdown', (e) => send({ type: 'down', x: e.clientX, y: e.clientY }), opts);
    addEventListener('pointerup', (e) => send({ type: 'up', x: e.clientX, y: e.clientY }), opts);
    addEventListener('pointercancel', () => send({ type: 'cancel' }), opts);
    addEventListener('blur', () => send({ type: 'leave' }));
    document.addEventListener('pointerout', (e) => { if (!e.relatedTarget) send({ type: 'leave' }); }, opts);
    document.addEventListener('pointerover', (e) => {
      const el = e.target instanceof Element ? e.target.closest(BUTTONS) : null;
      if (el && !el.disabled) {
        addButton(el);
        stir();
      }
    }, opts);
    document.addEventListener('visibilitychange', () => frames.send(document.hidden ? 'hide' : 'show'));
    addEventListener('resize', resize);
    addEventListener('scroll', () => {
      scene = null;
      if (buttons.length) stir();
      else if (pointer.at !== 'away' && (drawn || awake.size)) {
        // not a frame a scroll step: the comet goes, and comes back with the cursor's next move
        paused = true;
        trail = [];
        stir();
      }
    }, { passive: true, capture: true });
    // the theme switched: the triangles take the other ink
    new MutationObserver(stir).observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    motion.addEventListener('change', stir);
    resize();
  }

  // ---- the resting lattice (restLattice.ts): the home page's background and a popup's veil -------------------------

  const SIDE = APP_LOOK.side;
  const HEIGHT = (SIDE * Math.sqrt(3)) / 2;
  const FILL_ALPHA = 0.045;
  const FILL_EVERY = 22;
  const LIFE_MIN = 1800;
  const LIFE_MAX = 3600;
  const FRAME_MS = 1000 / 30;

  /** Triangle `col` of row `row` on the outlines' lattice (the CSS background in triangles.css). */
  function cellTri(col, row, side = SIDE) {
    const hh = (side * Math.sqrt(3)) / 2;
    const top = row * hh;
    const x = (row % 2) * (side / 2) + Math.floor(col / 2) * side;
    return col % 2 === 0
      ? [[x, top], [x + side / 2, top + hh], [x - side / 2, top + hh]]
      : [[x, top], [x + side, top], [x + side / 2, top + hh]];
  }

  const pulse = (age, life) => (age <= 0 || age >= life ? 0 : Math.sin((Math.PI * age) / life) ** 2);

  function light(cols, rows, now, spread) {
    const life = LIFE_MIN + Math.random() * (LIFE_MAX - LIFE_MIN);
    return {
      col: Math.floor(Math.random() * cols),
      row: Math.floor(Math.random() * rows),
      life,
      born: spread ? now - Math.random() * life : now,
    };
  }

  /** Starts the lattice's filled triangles on `canvas`; returns its stop. `box`: fill the canvas's own box. */
  function startLattice(canvas, look = {}) {
    const ctx = canvas.getContext('2d');
    if (!ctx) return () => {};
    const still = reducedMotion();
    let w = 0, h = 0, grid = { cols: 0, rows: 0 }, lit = [], frame = 0, last = 0;
    const size = () => {
      const dpr = Math.min(1.5, window.devicePixelRatio || 1);
      w = look.box ? canvas.clientWidth : window.innerWidth;
      h = look.box ? canvas.clientHeight : window.innerHeight;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      grid = { cols: Math.ceil((w * 2) / SIDE) + 2, rows: Math.ceil(h / HEIGHT) + 1 };
      const count = Math.round((grid.cols * grid.rows) / FILL_EVERY);
      const now = performance.now();
      lit = Array.from({ length: count }, () => light(grid.cols, grid.rows, now, true));
    };
    const ink = () => look.ink || (isLight() ? '28,27,26' : '248,248,247');
    const most = FILL_ALPHA * (look.strength || 1);
    const STEPS = 8;
    const draw = (now) => {
      ctx.clearRect(0, 0, w, h);
      const paths = Array.from({ length: STEPS }, () => new Path2D());
      for (let i = 0; i < lit.length; i++) {
        const l = lit[i];
        const age = now - l.born;
        if (age >= l.life) {
          lit[i] = light(grid.cols, grid.rows, now, false);
          continue;
        }
        const a = still ? 0.6 : pulse(age, l.life);
        if (a < 0.04) continue;
        const [p, q, r] = cellTri(l.col - 1, l.row);
        const path = paths[Math.min(STEPS - 1, Math.floor(a * STEPS))];
        path.moveTo(p[0], p[1]);
        path.lineTo(q[0], q[1]);
        path.lineTo(r[0], r[1]);
        path.closePath();
      }
      const rgb = ink();
      paths.forEach((path, step) => {
        ctx.fillStyle = `rgba(${rgb},${(most * (step + 1)) / STEPS})`;
        ctx.fill(path);
      });
    };
    const tick = (now) => {
      frame = requestAnimationFrame(tick);
      if (now - last < FRAME_MS) return;
      last = now;
      draw(now);
    };
    const go = () => {
      cancelAnimationFrame(frame);
      frame = 0;
      if (document.hidden) return;
      if (still) draw(performance.now());
      else frame = requestAnimationFrame(tick);
    };
    const resized = () => { size(); go(); };
    // still, the theme's switch redraws it in the other ink
    const themed = new MutationObserver(() => { if (still) go(); });
    themed.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    size();
    go();
    const seen = look.box && window.ResizeObserver ? new ResizeObserver(resized) : null;
    if (seen) seen.observe(canvas);
    window.addEventListener('resize', resized);
    document.addEventListener('visibilitychange', go);
    return () => {
      cancelAnimationFrame(frame);
      themed.disconnect();
      if (seen) seen.disconnect();
      window.removeEventListener('resize', resized);
      document.removeEventListener('visibilitychange', go);
    };
  }

  // ---- a popup's veil fading in and out (veilSweep.ts, veilSweepState.ts) ------------------------------------------

  const ENTER_MS = 180;
  const LEAVE_MS = 140;
  const SPARE_MS = 120;

  const opened = (now, still) => (still ? { at: 'shown' } : { at: 'entering', since: now });
  function enteredBy(s, now) {
    if (s.at === 'entering') return Math.min(1, Math.max(0, (now - s.since) / ENTER_MS));
    if (s.at === 'leaving') return s.entered;
    return s.at === 'shown' ? 1 : 0;
  }
  function leftBy(s, now) {
    if (s.at === 'leaving') return Math.min(1, Math.max(0, (now - s.since) / LEAVE_MS));
    return s.at === 'gone' ? 1 : 0;
  }
  function sweepStep(s, e) {
    if (s.at === 'gone') return s;
    if (e.type === 'close') {
      if (e.still) return { at: 'gone' };
      if (s.at === 'leaving') return s;
      return { at: 'leaving', since: e.now, entered: enteredBy(s, e.now) };
    }
    if (s.at === 'entering' && e.now - s.since >= ENTER_MS) return { at: 'shown' };
    if (s.at === 'leaving' && e.now - s.since >= LEAVE_MS) return { at: 'gone' };
    return s;
  }
  const easeIn = (x) => (x <= 0 ? 0 : x >= 1 ? 1 : x * x * (3 - 2 * x));
  const shadeOf = (entered, left) => easeIn(entered) * (1 - easeIn(left));
  function rgbaOf(css) {
    const m = css.match(/rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)(?:[\s,/]+([\d.]+%?))?\s*\)/);
    if (!m) return { rgb: '0,0,0', a: 0 };
    const a = m[4] === undefined ? 1 : m[4].endsWith('%') ? parseFloat(m[4]) / 100 : parseFloat(m[4]);
    return { rgb: `${m[1]},${m[2]},${m[3]}`, a };
  }

  function sized(canvas, w, h) {
    const ctx = canvas.getContext('2d');
    if (!ctx) return null;
    const dpr = Math.min(1.5, window.devicePixelRatio || 1);
    canvas.width = Math.max(1, Math.round(w * dpr));
    canvas.height = Math.max(1, Math.round(h * dpr));
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return ctx;
  }
  function paintVeil(ctx, w, h, veil, shade) {
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = `rgba(${veil.rgb},${veil.a * shade})`;
    ctx.fillRect(0, 0, w, h);
  }
  /** The z-index the veil is drawn at among the page's own layers: its outermost positioned ancestor's. */
  function pageZ(el) {
    let z = 'auto';
    for (let e = el; e && e !== document.body; e = e.parentElement) {
      const cs = getComputedStyle(e);
      if (cs.position !== 'static' && cs.zIndex !== 'auto') z = cs.zIndex;
    }
    return z;
  }
  function run(ms, step, done) {
    let frame = 0, over = false, spare = 0;
    const end = () => {
      if (over) return;
      over = true;
      cancelAnimationFrame(frame);
      clearTimeout(spare);
      done();
    };
    const tick = (now) => {
      if (step(now)) end();
      else frame = requestAnimationFrame(tick);
    };
    spare = setTimeout(end, ms + SPARE_MS);
    frame = requestAnimationFrame(tick);
    return end;
  }

  /** The veil's ghost, over where it was, taking no presses, fading out from as far as the entry had come. */
  function ghost(at, from) {
    const { rect: r, veil, z } = at;
    if (r.width < 1 || r.height < 1 || veil.a <= 0) return;
    const canvas = document.createElement('canvas');
    canvas.className = 'vtri-ghost';
    canvas.setAttribute('aria-hidden', 'true');
    Object.assign(canvas.style, { left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px`, height: `${r.height}px`, zIndex: z });
    const ctx = sized(canvas, r.width, r.height);
    if (!ctx) return;
    let status = from;
    const draw = (now) => {
      status = sweepStep(status, { type: 'frame', now });
      paintVeil(ctx, r.width, r.height, veil, shadeOf(enteredBy(status, now), leftBy(status, now)));
      return status.at === 'gone';
    };
    draw(performance.now());
    document.body.appendChild(canvas);
    run(LEAVE_MS, draw, () => canvas.remove());
  }

  /** Sweeps the veil `host` in, drawing on `canvas`; returns its close, which leaves the ghost behind. */
  function veilSweep(canvas, host, lattice) {
    // where the veil is and how dark, kept for the ghost: once closed it is hidden or gone from the page
    const at = { rect: host.getBoundingClientRect(), veil: rgbaOf(getComputedStyle(host).backgroundColor), z: pageZ(host) };
    let status = opened(performance.now(), reducedMotion());
    let stop = () => {};
    const w = host.clientWidth, h = host.clientHeight;
    const ctx = status.at === 'entering' ? sized(canvas, w, h) : null;
    if (ctx && w >= 1 && h >= 1 && at.veil.a > 0) {
      host.classList.add('vtri-host-in');
      const draw = (now) => {
        status = sweepStep(status, { type: 'frame', now });
        if (status.at === 'entering') {
          const shade = shadeOf(enteredBy(status, now), 0);
          paintVeil(ctx, w, h, at.veil, shade);
          lattice.style.setProperty('opacity', String(shade));
        }
        return status.at !== 'entering';
      };
      draw(performance.now());
      stop = run(ENTER_MS, draw, () => {
        if (status.at === 'entering') status = { at: 'shown' };
        host.classList.remove('vtri-host-in');
        lattice.style.removeProperty('opacity');
        ctx.clearRect(0, 0, w, h);
      });
    } else status = { at: 'shown' };
    return {
      /** The theme switched while it was open: the ghost takes the veil's new darkness. */
      reread() {
        if (!host.classList.contains('vtri-host-in')) at.veil = rgbaOf(getComputedStyle(host).backgroundColor);
      },
      close() {
        const now = performance.now();
        const leaving = sweepStep(status, { type: 'close', now, still: reducedMotion() });
        status = { at: 'gone' };
        stop();
        if (at.rect.width >= innerWidth * 0.98 && at.rect.height >= innerHeight * 0.98)
          at.rect = { left: 0, top: 0, width: innerWidth, height: innerHeight };
        if (leaving.at === 'leaving') ghost(at, leaving);
      },
    };
  }

  /** Every shown `.veil` gets the lattice and the sweep (VeilTriangles.tsx); hidden or taken away, its ghost. */
  function watchVeils() {
    const veils = document.getElementsByClassName('veil');
    const on = new Map();
    const shown = (v) => v.isConnected && !v.hidden && v.getClientRects().length > 0;
    const open = (host) => {
      const lat = document.createElement('canvas');
      lat.className = 'vtri';
      lat.setAttribute('aria-hidden', 'true');
      const sweep = document.createElement('canvas');
      sweep.className = 'vtri-sweep';
      sweep.setAttribute('aria-hidden', 'true');
      host.prepend(lat, sweep);
      host.classList.add('vtri-on');
      const stopLattice = startLattice(lat, { box: true, ink: '248,248,247', strength: 2 });
      const s = veilSweep(sweep, host, lat);
      on.set(host, { lat, sweep, stopLattice, s });
    };
    const close = (host) => {
      const v = on.get(host);
      on.delete(host);
      v.s.close();
      v.stopLattice();
      v.lat.remove();
      v.sweep.remove();
      host.classList.remove('vtri-on', 'vtri-host-in');
    };
    const scan = () => {
      for (const host of [...on.keys()]) if (!shown(host)) close(host);
      for (const host of veils) if (!on.has(host) && shown(host)) open(host);
    };
    // a mutation's callback runs before the next paint, so the veil's darkness is taken off before it first shows
    new MutationObserver(scan).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['hidden'] });
    new MutationObserver(() => { for (const v of on.values()) v.s.reread(); })
      .observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    scan();
  }

  // ---- light/dark in a wave out of the button pressed (themeWave.ts, themeWaveFront.ts, darkWave.ts) ---------------

  const WAVE_MS = 720;
  const WAVE_BAND = 90;
  const WAVE_SIDE = SIDE * 2;
  const WAVE_STEPS = 6;

  const jitterOf = (col, row) => (((Math.sin(col * 12.9898 + row * 78.233) * 43758.5453) % 1) + 1) % 1;
  const lobes = (angle, seed) => 1 + 0.22 * Math.sin(3 * angle + seed * 6.1) + 0.14 * Math.sin(5 * angle + seed * 11.7)
    + 0.08 * Math.sin(8 * angle + seed * 17.3);
  const turnOf = (d, angle, seed, jitter) => d / lobes(angle, seed) + jitter * 34;
  function oldShown(turn, front) {
    const x = (front - turn) / WAVE_BAND;
    return x <= 0 ? 1 : x >= 1 ? 0 : 1 - x * x * (3 - 2 * x);
  }

  /** Every triangle of a w × h window, for a wave out of (cx, cy) shaped by `seed`. */
  function waveGrid(cx, cy, w, h, seed, side = WAVE_SIDE) {
    const height = (side * Math.sqrt(3)) / 2;
    const cols = Math.ceil((w * 2) / side) + 3;
    const count = Math.ceil(h / height) + 1;
    const rows = [];
    for (let row = 0; row < count; row++) {
      const line = [];
      for (let col = -1; col < cols; col++) {
        const tri = cellTri(col, row, side);
        const mx = (tri[0][0] + tri[1][0] + tri[2][0]) / 3;
        const my = (tri[0][1] + tri[1][1] + tri[2][1]) / 3;
        line.push({
          tri,
          pts: tri.flatMap(([x, y]) => [mx + (x - mx) * 1.06, my + (y - my) * 1.06]),
          turn: turnOf(Math.hypot(mx - cx, my - cy), Math.atan2(my - cy, mx - cx), seed, jitterOf(col, row)),
        });
      }
      rows.push(line);
    }
    const byTurn = rows.flat().sort((a, b) => a.turn - b.turn);
    return { rows, byTurn, last: byTurn[byTurn.length - 1].turn + WAVE_BAND };
  }
  const frontAt = (ms, last) => (Math.max(0, Math.min(WAVE_MS, ms)) / WAVE_MS) * last;
  const passed = (c, front) => c.turn < front;
  function passing(grid, front) {
    const out = [];
    for (const cell of grid.byTurn) {
      if (!passed(cell, front)) break;
      const shown = oldShown(cell.turn, front);
      if (shown > 0) out.push({ cell, shown });
    }
    return out;
  }
  const xy = ([x, y]) => `${Math.round(x * 10) / 10} ${Math.round(y * 10) / 10}`;
  /** The outline of every triangle the front has passed, as a CSS path(): each run along a row one piece. */
  function revealPath(grid, front) {
    const parts = [];
    for (const line of grid.rows) {
      let from = -1;
      for (let i = 0; i <= line.length; i++) {
        const on = i < line.length && passed(line[i], front);
        if (on && from < 0) from = i;
        if (on || from < 0) continue;
        const a = line[from].tri;
        const b = line[i - 1].tri;
        const up = b[1][1] > b[0][1];
        const [topRight, bottomRight] = up ? [b[0], b[1]] : [b[1], b[2]];
        parts.push(`M${xy(a[0])}L${xy(topRight)}L${xy(bottomRight)}L${xy(a[2])}Z`);
        from = -1;
      }
    }
    return `path('${parts.join('') || 'M0 0Z'}')`;
  }

  /** The colour drawn behind `el`: its own background, else the nearest one behind it. */
  function drawnBackground(el) {
    for (let e = el; e; e = e.parentElement) {
      const bg = getComputedStyle(e).backgroundColor;
      if (bg && !/^(transparent|rgba\(.*,\s*0\))$/.test(bg.replace(/\s+/g, ' ').trim())) return bg;
    }
    return null;
  }

  let waving = 0;
  let waves = 0;

  /** Switches the theme with `apply`, in a wave out of `from` (the button), or at once. */
  function themeWave(from, apply) {
    if (reducedMotion() || !document.startViewTransition) {
      apply();
      return;
    }
    const html = document.documentElement;
    const w = window.innerWidth, h = window.innerHeight;
    const r = from && from.getBoundingClientRect();
    const cx = r ? r.left + r.width / 2 : w - 24;
    const cy = r ? r.top + r.height / 2 : 24;
    const seed = Math.random();
    const old = drawnBackground(document.querySelector('.app, .shell') || document.body) || (isLight() ? '#e7e5e1' : '#0e0d0c');
    const grid = waveGrid(cx, cy, w, h, seed);
    const canvas = document.createElement('canvas');
    canvas.className = 'theme-wave-cells';
    canvas.setAttribute('aria-hidden', 'true');
    const ctx = canvas.getContext('2d');
    const dpr = Math.min(1.5, window.devicePixelRatio || 1);
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    if (ctx) ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const id = ++waves;
    waving = id;
    html.classList.add('theme-wave');
    let t;
    try {
      t = document.startViewTransition(() => {
        apply();
        document.body.appendChild(canvas);
      });
    } catch (e) {
      html.classList.remove('theme-wave');
      apply();
      return;
    }
    let frame = 0;
    t.ready.then(() => {
      const none = revealPath(grid, 0);
      const reveal = html.animate([{ clipPath: none }, { clipPath: none }], {
        duration: WAVE_MS,
        pseudoElement: '::view-transition-new(root)',
      });
      const effect = reveal.effect instanceof KeyframeEffect ? reveal.effect : null;
      const draw = () => {
        const front = frontAt(Number(reveal.currentTime == null ? WAVE_MS : reveal.currentTime), grid.last);
        const outline = front >= grid.last ? 'none' : revealPath(grid, front);
        if (effect) effect.setKeyframes([{ clipPath: outline }, { clipPath: outline }]);
        if (ctx) {
          ctx.clearRect(0, 0, w, h);
          const paths = Array.from({ length: WAVE_STEPS }, () => new Path2D());
          for (const { cell, shown } of passing(grid, front)) {
            if (shown <= 0.02) continue;
            const p = paths[Math.min(WAVE_STEPS - 1, Math.ceil(shown * WAVE_STEPS) - 1)];
            const q = cell.pts;
            p.moveTo(q[0], q[1]);
            p.lineTo(q[2], q[3]);
            p.lineTo(q[4], q[5]);
            p.closePath();
          }
          ctx.fillStyle = old;
          paths.forEach((p, s) => {
            ctx.globalAlpha = (s + 1) / WAVE_STEPS;
            ctx.fill(p);
          });
          ctx.globalAlpha = 1;
        }
        if (reveal.playState !== 'finished') frame = requestAnimationFrame(draw);
      };
      draw();
    }).catch(() => { /* skipped by a newer wave; finished below tidies up */ });
    t.finished.catch(() => {}).finally(() => {
      cancelAnimationFrame(frame);
      canvas.remove();
      if (waving === id) {
        waving = 0;
        html.classList.remove('theme-wave');
      }
    });
  }
  window.themeWave = themeWave;

  // ---- on the page -------------------------------------------------------------------------------------------------

  function mount() {
    // the home page: the lattice behind the page and the field behind its elements (LEMMA's getting started)
    const under = document.body.hasAttribute('data-tri-under');
    if (under) {
      const rest = document.createElement('canvas');
      rest.className = 'ztri-rest';
      rest.setAttribute('aria-hidden', 'true');
      document.body.append(rest);
      startLattice(rest);
    }
    const field = document.createElement('canvas');
    field.className = under ? 'ztri ztri-under' : 'ztri';
    field.setAttribute('aria-hidden', 'true');
    document.body.append(field);
    startField(field);
    watchVeils();
  }
  if (document.body) mount();
  else document.addEventListener('DOMContentLoaded', mount);
})();

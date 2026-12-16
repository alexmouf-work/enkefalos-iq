// Layout check: every page at seven window sizes, with and without the title bar.
// Run the app (python -m quantizer.desktop --headless --port 8881), then: S=<folder for screenshots> node packaging/layout_check.cjs
const { chromium } = require('playwright');
const S = process.env.S;
const SIZES = [[820, 560], [1024, 700], [1280, 800], [1366, 768], [1600, 900], [1920, 1080], [2560, 1440]];
const PAGES = ['/', '/chat', '/quantize'];
(async () => {
  const b = await chromium.launch();
  const problems = [];
  for (const desktop of [true, false]) {
    for (const [w, h] of SIZES) {
      for (const path of PAGES) {
        const ctx = await b.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: 1 });
        const p = await ctx.newPage();
        p.on('pageerror', (e) => problems.push(`${path} ${w}x${h}: page error ${e.message}`));
        await p.route('**/api/update', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ enabled: true, state: 'ready', current: '0.1.2', latest: '0.1.3', done: 1, total: 1 }) }));
        await p.goto(`http://127.0.0.1:8881${path}${desktop ? '?shell=1' : ''}`);
        await p.waitForTimeout(900);
        // close the first-run settings dialog on the chat page, if it opened
        const audit = await p.evaluate(() => {
          const out = [];
          const de = document.documentElement;
          if (de.scrollWidth > de.clientWidth + 1) out.push(`page scrolls sideways (${de.scrollWidth} > ${de.clientWidth})`);
          const tb = document.getElementById('eiqTitlebar');
          const tbBottom = tb ? tb.getBoundingClientRect().bottom : 0;
          const vis = (el) => { const s = getComputedStyle(el); const r = el.getBoundingClientRect(); return s.visibility !== 'hidden' && s.display !== 'none' && r.width > 0 && r.height > 0 && !el.closest('[hidden]'); };
          const interactive = [...document.querySelectorAll('button, a, input, select, textarea, h1, h2, .zcard')].filter(vis);
          for (const el of interactive) {
            if (tb && tb.contains(el)) continue;
            if (el.closest('.tb-menu')) continue;
            const r = el.getBoundingClientRect();
            const name = (el.id ? '#' + el.id : el.tagName.toLowerCase() + '.' + [...el.classList].join('.')) + ` "${(el.textContent || el.placeholder || '').trim().slice(0, 24)}"`;
            const drawer = el.closest('.side');
            if (drawer && innerWidth <= 860 && !el.closest('.side-open')) continue;   // the closed drawer, by design
            if (r.left < -1 || r.right > innerWidth + 1) out.push(`${name} outside the window sideways (${Math.round(r.left)}..${Math.round(r.right)})`);
            if (tb && r.top < tbBottom - 1 && r.bottom > 0 && getComputedStyle(el).position !== 'fixed') out.push(`${name} under the title bar (top ${Math.round(r.top)})`);
            if (el.matches('button, a.zb') && el.scrollWidth > el.clientWidth + 2) out.push(`${name} text cut off`);
          }
          // the update bar must not cover a button
          const upd = document.querySelector('.upd:not([hidden])');
          if (upd) {
            const u = upd.getBoundingClientRect();
            if (u.left < 0 || u.right > innerWidth) out.push(`update bar outside the window (${Math.round(u.left)}..${Math.round(u.right)})`);
            for (const el of interactive) {
              if (upd.contains(el) || el.closest('.upd')) continue;
              const r = el.getBoundingClientRect();
              if (!el.matches('button, a') || !(r.right > u.left && r.left < u.right && r.bottom > u.top && r.top < u.bottom)) continue;
              const top = document.elementFromPoint((Math.max(r.left, u.left) + Math.min(r.right, u.right)) / 2, (Math.max(r.top, u.top) + Math.min(r.bottom, u.bottom)) / 2);
              if (!top || !upd.contains(top)) continue;                 // something else is on top (a dialog)
              // a page that scrolls can bring it clear: only a problem when it cannot
              const de = document.scrollingElement;
              const scroller = el.closest('.thread, .set-body, .main, main') || de;
              const canScroll = de.scrollHeight > de.clientHeight + 4 && (de.scrollHeight - de.clientHeight - de.scrollTop) >= (r.bottom - u.top);
              if (!canScroll) out.push(`update bar covers ${el.id || el.textContent.trim().slice(0, 20)} and the page cannot scroll it clear`);
            }
          }
          return out;
        });
        if (path === '/') {
          const hidden = await p.evaluate(() => {
            const u = document.querySelector('.upd:not([hidden])');
            const top = u ? u.getBoundingClientRect().top : innerHeight;
            return [...document.querySelectorAll('.home-go')].filter((b) => b.getBoundingClientRect().bottom > top - 4).map((b) => b.textContent);
          });
          for (const h of hidden) problems.push(`${desktop ? 'window' : 'browser'} ${w}x${h} /: ${h} not in view above the update bar`);
        }
        for (const a of audit) problems.push(`${desktop ? 'window' : 'browser'} ${w}x${h} ${path}: ${a}`);
        if (desktop && ([820, 1366, 2560].includes(w))) await p.screenshot({ path: `${S}/rs/${path.replace(/\//g, '') || 'home'}-${w}x${h}.png` });
        await ctx.close();
      }
    }
  }
  console.log(problems.length ? problems.join('\n') : 'no problems found');
  await b.close();
})();

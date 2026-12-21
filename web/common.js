/* Shared by the home and chat pages: icons, the server helper, theme, formatting, Markdown. */
'use strict';

const $ = (id) => document.getElementById(id);
function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}

// ---- icons: LEMMA's drawn set (lemma src/ui/icons.ts) -------------------------------------------

const ICON = {
  home: '<path d="M3 11l9-7 9 7"/><path d="M5 10v10h14V10"/>',
  tasks: '<path d="M10 6h10M10 12h10M10 18h10"/><path d="M4 6l1.2 1.2L7.5 5M4 12l1.2 1.2L7.5 11M4 18l1.2 1.2L7.5 17"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  search: '<circle cx="11" cy="11" r="6"/><path d="M20 20l-4.5-4.5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  checklist: '<rect x="3.5" y="4.5" width="5" height="5" rx="1"/><path d="M3.8 15.6l1.5 1.5 2.9-3"/><path d="M11.5 7H20M11.5 15.5H20"/>',
  sidebar: '<rect x="3" y="4.5" width="18" height="15" rx="3.5"/><path d="M7.5 8.5v7" stroke-width="2.6"/>',
  down: '<path d="M6 9l6 6 6-6"/>',
  dl: '<path d="M12 4v11"/><path d="M7 10.5l5 5 5-5"/><path d="M5 20h14"/>',
  up: '<path d="M6 15l6-6 6 6"/>',
  right: '<path d="M9 5l7 7-7 7"/>',
  moon: '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  pencil: '<path d="M4 20l4-1 11-11-3-3L5 16z"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  clip: '<path d="M20 11.5l-7.9 7.9a5 5 0 0 1-7.1-7.1l8.5-8.5a3.3 3.3 0 0 1 4.7 4.7l-8.5 8.5a1.7 1.7 0 0 1-2.4-2.4l7.8-7.8"/>',
  more: '<circle cx="5.5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="18.5" cy="12" r="1.2"/>',
  link: '<path d="M10 14a4.2 4.2 0 0 0 6 0l3-3a4.2 4.2 0 0 0-6-6l-1.2 1.2"/><path d="M14 10a4.2 4.2 0 0 0-6 0l-3 3a4.2 4.2 0 0 0 6 6l1.2-1.2"/>',
  paper: '<path d="M6 3h9l4 4v14H6z"/><path d="M15 3v4h4M9 10h7M9 13.5h7M9 17h5"/>',
  codei: '<path d="M8.5 7L3.5 12l5 5M15.5 7l5 5-5 5"/>',
  spark: '<path d="M12 3.5l1.9 5.1 5.1 1.9-5.1 1.9L12 17.5l-1.9-5.1L5 10.5l5.1-1.9z"/><path d="M18.5 16.5l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z"/>',
  history: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  bin: '<path d="M4 7h16M9.5 7V4.5h5V7"/><path d="M6 7l1 13h10l1-13"/><path d="M10 11v5.5M14 11v5.5"/>',
  ext: '<path d="M14 4h6v6M20 4l-9 9"/><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6"/><path d="M12 7.6v.1"/>',
  undo: '<path d="M9 14L4 9l5-5"/><path d="M4 9h11a5 5 0 0 1 0 10h-3"/>',
  note: '<path d="M6 3h9l4 4v14H6z"/><path d="M15 3v4h4M9 11h7M9 14.5h7M9 18h4"/>',
  notes: '<path d="M6 3h9l4 4v14H6z"/><path d="M15 3v4h4"/><path d="M9 18l.7-2.6 5.2-5.2a1.3 1.3 0 0 1 1.9 1.9l-5.2 5.2z"/><path d="M13.9 11.2l1.9 1.9"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
  pause: '<path d="M9 6v12M15 6v12" stroke-width="2.4"/>',
  stop: '<rect x="7" y="7" width="10" height="10" rx="1.5" fill="currentColor" stroke="none"/>',
  arrowUp: '<path d="M12 19V5M6 11l6-6 6 6"/>',
  globe: '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c2.5 2.6 3.6 5.4 3.6 8.5s-1.1 5.9-3.6 8.5c-2.5-2.6-3.6-5.4-3.6-8.5s1.1-5.9 3.6-8.5z"/>',
  terminal: '<rect x="3" y="4.5" width="18" height="15" rx="2.5"/><path d="M7 9.5l3 2.5-3 2.5M12.5 15h4.5"/>',
  branch: '<circle cx="7" cy="6" r="2"/><circle cx="7" cy="18" r="2"/><circle cx="17" cy="8" r="2"/><path d="M7 8v8M17 10c0 3-3 4-10 6"/>',
  brain: '<path d="M9 4.5a3 3 0 0 0-3 3 3 3 0 0 0-2 5 3 3 0 0 0 2 5 3 3 0 0 0 6 1V6.5a2 2 0 0 0-3-2z"/><path d="M15 4.5a3 3 0 0 1 3 3 3 3 0 0 1 2 5 3 3 0 0 1-2 5 3 3 0 0 1-6 1"/>',
  plug: '<path d="M9 3v5M15 3v5M7 8h10v3a5 5 0 0 1-10 0z"/><path d="M12 16v5"/>',
};

function icon(name, cls = 'ic') {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', cls);
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  svg.innerHTML = ICON[name] || '';
  return svg;
}

function iconButton(name, label, cls = 'zb zib') {
  const b = el('button', cls);
  b.type = 'button';
  b.setAttribute('aria-label', label);
  b.title = label;
  b.append(icon(name));
  return b;
}

// LEMMA's loader: a diamond of four triangles that take turns
function loader(cls = 'loader-sm') {
  const s = el('span', cls);
  s.setAttribute('aria-hidden', 'true');
  s.innerHTML = '<svg viewBox="0 0 24 24"><path d="M12.7 2.9 21.1 11.3H12.7z"/><path d="M21.1 12.7 12.7 21.1V12.7z"/>'
    + '<path d="M11.3 21.1 2.9 12.7H11.3z"/><path d="M2.9 11.3 11.3 2.9V11.3z"/></svg>';
  return s;
}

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
  if (!r.ok) {
    const err = new Error(data.error || `Error ${r.status}`);
    err.data = data;
    throw err;
  }
  return data;
}

// ---- theme --------------------------------------------------------------------------------------

function applyTheme(t) {
  localStorage.setItem('quantizer-theme', t);
  const light = t === 'light' || (t === 'system' && matchMedia('(prefers-color-scheme: light)').matches);
  document.documentElement.classList.toggle('light', light);
  const label = light ? 'Switch to dark mode' : 'Switch to light mode';
  document.querySelectorAll('[data-theme-toggle]').forEach((b) => { b.setAttribute('aria-label', label); b.title = label; });
  document.querySelectorAll('[data-theme-seg] .zsegb').forEach((b) => b.classList.toggle('on', b.dataset.theme === t));
}
// light/dark in a wave of triangles out of the button pressed (triangles.js), or at once
function switchTheme(button, apply) {
  if (typeof window.themeWave === 'function') window.themeWave(button, apply);
  else apply();
}
function wireTheme() {
  document.querySelectorAll('[data-theme-toggle]').forEach((b) => b.addEventListener('click', () => {
    switchTheme(b, () => applyTheme(document.documentElement.classList.contains('light') ? 'dark' : 'light'));
  }));
  document.querySelectorAll('[data-theme-seg] .zsegb').forEach((b) => b.addEventListener('click', () => applyTheme(b.dataset.theme)));
  matchMedia('(prefers-color-scheme: light)').addEventListener('change', () => {
    if ((localStorage.getItem('quantizer-theme') || 'system') === 'system') applyTheme('system');
  });
  applyTheme(localStorage.getItem('quantizer-theme') || 'system');
}

// ---- formatting ---------------------------------------------------------------------------------

function fmtBytes(n) {
  if (n == null) return '–';
  if (n >= 1e12) return `${(n / 1e12).toFixed(2)} TB`;
  if (n >= 1e9) return `${(n / 1e9).toFixed(n >= 1e11 ? 0 : 1)} GB`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(0)} MB`;
  return n > 0 ? `${Math.max(1, Math.round(n / 1e3))} KB` : '0 KB';
}
function fmtParams(n) {
  if (!n) return '';
  if (n >= 1e9) return `${(n / 1e9).toFixed(n >= 1e10 ? 0 : 1)}B`;
  return `${Math.round(n / 1e6)}M`;
}
function fmtTokens(n) {
  if (n == null) return '–';
  return n >= 1000 ? `${(n / 1000).toFixed(n >= 1e5 ? 0 : 1)}k` : String(n);
}
function fmtClock(s) {
  s = Math.max(0, Math.round(s || 0));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(x).padStart(2, '0')}` : `${m}:${String(x).padStart(2, '0')}`;
}
function fmtWhen(t) {
  const d = new Date(t * 1000), now = new Date();
  const days = Math.floor((new Date(now.toDateString()) - new Date(d.toDateString())) / 864e5);
  if (days === 0) return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  if (days === 1) return 'Yesterday';
  if (days < 7) return d.toLocaleDateString([], { weekday: 'long' });
  return d.toLocaleDateString([], { day: 'numeric', month: 'short', year: d.getFullYear() === now.getFullYear() ? undefined : 'numeric' });
}
function dayGroup(t) {
  const d = new Date(t * 1000), now = new Date();
  const days = Math.floor((new Date(now.toDateString()) - new Date(d.toDateString())) / 864e5);
  if (days === 0) return 'Today';
  if (days === 1) return 'Yesterday';
  if (days < 7) return 'Previous 7 days';
  if (days < 30) return 'Previous 30 days';
  return d.toLocaleDateString([], { month: 'long', year: 'numeric' });
}

async function copyText(text, btn) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (e) {
    const t = el('textarea'); t.value = text; document.body.append(t); t.select();
    document.execCommand('copy'); t.remove();
  }
  if (btn) {
    btn.classList.add('done');
    setTimeout(() => btn.classList.remove('done'), 1200);
  }
}

// ---- Markdown -----------------------------------------------------------------------------------
// A small renderer: escapes everything, then adds the structure. An unclosed code fence (a reply still
// streaming) renders as a code block that grows.

const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

function safeUrl(u) {
  const t = u.trim();
  return /^(https?:|mailto:)/i.test(t) ? t : null;
}

function inline(src) {
  const held = [];
  const hold = (html) => `\u0000${held.push(html) - 1}\u0000`;
  let s = src.replace(/(`+)([^`]|[^`][\s\S]*?[^`])\1(?!`)/g, (_, __, code) => hold(`<code>${esc(code.replace(/^ (.*) $/, '$1'))}</code>`));
  s = s.replace(/\[([^\]]+)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g, (m, text, url) => {
    const u = safeUrl(url);
    return u ? hold(`<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${inlineText(text)}</a>`) : m;
  });
  s = s.replace(/<(https?:\/\/[^>\s]+)>/g, (m, url) => hold(`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(url)}</a>`));
  s = s.replace(/(^|[\s(])(https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/g, (m, pre, url) => pre + hold(`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(url)}</a>`));
  s = esc(s);
  s = s.replace(/\*\*(?=\S)([\s\S]*?\S)\*\*/g, '<strong>$1</strong>').replace(/__(?=\S)([\s\S]*?\S)__/g, '<strong>$1</strong>');
  s = s.replace(/(^|[^*\w])\*(?=\S)([^*]*?\S)\*(?!\*)/g, '$1<em>$2</em>').replace(/(^|[^_\w])_(?=\S)([^_]*?\S)_(?![_\w])/g, '$1<em>$2</em>');
  s = s.replace(/~~(?=\S)([\s\S]*?\S)~~/g, '<del>$1</del>');
  return s.replace(/\u0000(\d+)\u0000/g, (_, i) => held[+i]);
}
function inlineText(t) { return inline(t); }

const FENCE = /^ {0,3}(`{3,}|~{3,})\s*([^`\s]*)[^`]*$/;
const LIST = /^( {0,12})([-*+]|\d{1,9}[.)])( +|$)(.*)$/;
const TABLE_SEP = /^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$/;

function renderMarkdown(text, opts = {}) {
  const lines = String(text || '').replace(/\r\n?/g, '\n').split('\n');
  return blocks(lines, opts);
}

function blocks(lines, opts) {
  let out = '', i = 0;
  const para = [];
  const flush = () => {
    if (para.length) { out += `<p>${inline(para.join('\n')).replace(/\n/g, '<br>')}</p>`; para.length = 0; }
  };
  while (i < lines.length) {
    const line = lines[i];
    let m;
    if ((m = line.match(FENCE))) {
      flush();
      const fence = m[1], lang = m[2].toLowerCase();
      const body = [];
      i++;
      let closed = false;
      while (i < lines.length) {
        const l = lines[i];
        if (l.trim().startsWith(fence[0].repeat(fence.length)) && l.trim().replace(new RegExp(`^\\${fence[0]}+`), '').trim() === '') { closed = true; i++; break; }
        body.push(l); i++;
      }
      out += codeBlock(body.join('\n'), lang, !closed);
      continue;
    }
    if (!line.trim()) { flush(); i++; continue; }
    if ((m = line.match(/^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$/))) {
      flush();
      out += `<h${m[1].length}>${inline(m[2])}</h${m[1].length}>`;
      i++; continue;
    }
    if (/^ {0,3}([-*_])(\s*\1){2,}\s*$/.test(line)) { flush(); out += '<hr>'; i++; continue; }
    if (/^ {0,3}>/.test(line)) {
      flush();
      const q = [];
      while (i < lines.length && /^ {0,3}>/.test(lines[i])) { q.push(lines[i].replace(/^ {0,3}> ?/, '')); i++; }
      out += `<blockquote>${blocks(q, opts)}</blockquote>`;
      continue;
    }
    if (line.includes('|') && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1]) && lines[i + 1].includes('-')) {
      flush();
      const cells = (l) => l.trim().replace(/^\|/, '').replace(/\|$/, '').split(/(?<!\\)\|/).map((c) => c.trim());
      const head = cells(line);
      const aligns = cells(lines[i + 1]).map((c) => (c.startsWith(':') && c.endsWith(':') ? 'center' : c.endsWith(':') ? 'right' : ''));
      i += 2;
      let t = '<div class="md-table"><table><thead><tr>' + head.map((c, k) => `<th${aligns[k] ? ` style="text-align:${aligns[k]}"` : ''}>${inline(c)}</th>`).join('') + '</tr></thead><tbody>';
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
        const row = cells(lines[i]);
        t += '<tr>' + head.map((_, k) => `<td${aligns[k] ? ` style="text-align:${aligns[k]}"` : ''}>${inline(row[k] || '')}</td>`).join('') + '</tr>';
        i++;
      }
      out += t + '</tbody></table></div>';
      continue;
    }
    if ((m = line.match(LIST)) && (para.length === 0 || m[2].length === 1 || m[2].startsWith('1'))) {
      flush();
      const ordered = /\d/.test(m[2]);
      const base = m[1].length;
      const items = [];
      let cur = null;
      while (i < lines.length) {
        const l = lines[i];
        const lm = l.match(LIST);
        if (lm && lm[1].length <= base + 1 && /\d/.test(lm[2]) === ordered) {
          cur = { lines: [lm[4]], start: lm[2] };
          items.push(cur); i++; continue;
        }
        if (!l.trim()) {
          const next = lines[i + 1];
          if (next !== undefined && (/^\s{2,}/.test(next) || (next.match(LIST) && next.match(LIST)[1].length <= base + 1))) {
            cur.lines.push(''); i++; continue;
          }
          break;
        }
        if (/^\s+/.test(l) || (lm && lm[1].length > base + 1)) {
          cur.lines.push(l.replace(new RegExp(`^ {0,${base + Math.max(2, (cur.start || '').length + 1)}}`), '')); i++; continue;
        }
        if (lm || FENCE.test(l) || /^#{1,6}\s/.test(l)) break;
        cur.lines.push(l); i++;
      }
      const startAt = ordered ? parseInt(items[0].start, 10) : 1;
      out += ordered ? `<ol${startAt !== 1 ? ` start="${startAt}"` : ''}>` : '<ul>';
      for (const it of items) {
        let html = blocks(it.lines, opts);
        if (!it.lines.includes('')) html = html.replace(/^<p>([\s\S]*?)<\/p>/, '$1');
        out += `<li>${html}</li>`;
      }
      out += ordered ? '</ol>' : '</ul>';
      continue;
    }
    para.push(line.trim() === '' ? '' : line.replace(/^ {0,3}/, ''));
    i++;
  }
  flush();
  return out;
}

function codeBlock(code, lang, open) {
  const name = LANG_NAMES[lang] || lang || 'code';
  return `<div class="code${open ? ' open' : ''}"><div class="code-h"><span>${esc(name)}</span>`
    + '<button type="button" class="code-copy" aria-label="Copy code" title="Copy code">'
    + `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">${ICON.copy}</svg><svg class="ic ok" viewBox="0 0 24 24" aria-hidden="true">${ICON.check}</svg></button></div>`
    + `<pre><code>${highlight(code, lang)}</code></pre></div>`;
}

// ---- syntax colours: comments, strings, numbers, keywords, calls -----------------------------------

const LANG_NAMES = { py: 'python', js: 'javascript', ts: 'typescript', sh: 'shell', bash: 'shell', zsh: 'shell', ps1: 'powershell', yml: 'yaml', rs: 'rust', rb: 'ruby', md: 'markdown', cs: 'c#', cpp: 'c++', kt: 'kotlin', tsx: 'tsx', jsx: 'jsx' };
const HASH_COMMENTS = new Set(['python', 'py', 'shell', 'sh', 'bash', 'zsh', 'ruby', 'rb', 'yaml', 'yml', 'toml', 'r', 'perl', 'powershell', 'ps1', 'dockerfile', 'make', 'makefile', 'cmake', 'ini', 'conf', 'nix']);
const DASH_COMMENTS = new Set(['sql', 'lua', 'haskell', 'hs']);
const KEYWORDS = new Set(('and as assert async await break case catch class const continue def default del delete do elif else enum '
  + 'export extends false finally fn for from func function go if impl import in interface is lambda let loop match mod mut new '
  + 'nil none not null or package pass private protected pub public raise return self static struct super switch this throw '
  + 'trait true try type typeof undefined use var void where while with yield True False None int str float bool char '
  + 'select insert update from where join on group by order limit into values create table begin end then local elseif echo '
  + 'fi done esac until unless module require include template typename namespace using auto unsigned long short double').split(' '));

function highlight(code, lang) {
  lang = (lang || '').toLowerCase();
  if (lang === 'diff' || lang === 'patch') {
    return code.split('\n').map((l) => {
      const c = l.startsWith('+') && !l.startsWith('+++') ? 'tk-add' : l.startsWith('-') && !l.startsWith('---') ? 'tk-del' : l.startsWith('@@') ? 'tk-c' : '';
      return c ? `<span class="${c}">${esc(l)}</span>` : esc(l);
    }).join('\n');
  }
  if (!lang || ['text', 'txt', 'plain', 'output', 'console', 'markdown', 'md', 'log'].includes(lang) || code.length > 120000) return esc(code);
  const hash = HASH_COMMENTS.has(lang), dash = DASH_COMMENTS.has(lang);
  const parts = [
    hash ? '#[^\\n]*' : dash ? '--[^\\n]*' : '\\/\\/[^\\n]*|\\/\\*[\\s\\S]*?(?:\\*\\/|$)',
    lang === 'python' || lang === 'py' ? '"""[\\s\\S]*?(?:"""|$)|\'\'\'[\\s\\S]*?(?:\'\'\'|$)' : null,
    '"(?:[^"\\\\\\n]|\\\\.)*"?|\'(?:[^\'\\\\\\n]|\\\\.)*\'?|`(?:[^`\\\\]|\\\\.)*`?',
    '\\b\\d[\\d_]*(?:\\.\\d+)?(?:e[+-]?\\d+)?\\b|\\b0x[\\da-f]+\\b',
    '[A-Za-z_$][\\w$]*',
  ].filter(Boolean);
  const rx = new RegExp(parts.join('|'), 'gi');
  let out = '', last = 0, m;
  while ((m = rx.exec(code))) {
    const t = m[0];
    out += esc(code.slice(last, m.index));
    last = m.index + t.length;
    let cls = '';
    const c0 = t[0];
    if (c0 === '#' || t.startsWith('//') || t.startsWith('/*') || (dash && t.startsWith('--'))) cls = 'tk-c';
    else if (c0 === '"' || c0 === "'" || c0 === '`') cls = 'tk-s';
    else if (/^\d/.test(t)) cls = 'tk-n';
    else if (KEYWORDS.has(t) || KEYWORDS.has(t.toLowerCase()) && (lang === 'sql')) cls = 'tk-k';
    else if (code[last] === '(') cls = 'tk-f';
    out += cls ? `<span class="${cls}">${esc(t)}</span>` : esc(t);
    if (t.length === 0) rx.lastIndex++;
  }
  return out + esc(code.slice(last));
}

// copy buttons inside rendered Markdown
document.addEventListener('click', (e) => {
  const b = e.target.closest('.code-copy');
  if (!b) return;
  const code = b.closest('.code').querySelector('code');
  copyText(code.textContent, b);
});

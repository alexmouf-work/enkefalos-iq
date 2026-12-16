/* The home page: the two things the app does, and the latest chats. */
'use strict';

wireTheme();

(async () => {
  try {
    const s = await api('/api/infer/state');
    const n = s.models.length;
    const rt = s.runtime;
    $('inferMeta').textContent = rt.state === 'ready' ? `Loaded: ${rt.model.split(/[\\/]/).pop()}`
      : !s.server_found ? 'Set up llama.cpp first' : n ? `${n} model${n === 1 ? '' : 's'}` : 'No models yet';
    const j = await api('/api/state');
    $('quantMeta').textContent = j.job && j.job.state === 'running' ? 'Running' : j.tools.bin ? 'Ready' : 'Set up llama.cpp first';
    const { chats } = await api('/api/chats');
    const list = $('recentList');
    for (const c of chats.filter((c) => c.title).slice(0, 5)) {
      const a = el('a', 'zli');
      a.href = `/chat#/c/${c.id}`;
      const t = el('span', 'zli-t');
      t.append(el('b', null, c.title), el('span', null, fmtWhen(c.updated)));
      a.append(t);
      list.append(a);
    }
    $('recent').hidden = !list.children.length;
  } catch (e) {
    $('inferMeta').textContent = '';
  }
})();

/* The home page: the two things the app does, and the latest chats. */
'use strict';

wireTheme();

(async () => {
  try {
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
    /* no recent chats to show */
  }
})();

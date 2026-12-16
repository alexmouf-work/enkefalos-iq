// theme before first paint: the saved choice, else the system's
(function () {
  var t = localStorage.getItem('quantizer-theme') || 'system';
  var light = t === 'light' || (t === 'system' && matchMedia('(prefers-color-scheme: light)').matches);
  document.documentElement.classList.toggle('light', light);
})();

// the desktop window draws its own title bar (titlebar.js): mark the page before first paint
(function () {
  try {
    if (location.search.indexOf('shell=1') >= 0) sessionStorage.setItem('eiq-shell', '1');
    if (sessionStorage.getItem('eiq-shell') === '1') document.documentElement.classList.add('desktop');
  } catch (e) { /* no storage */ }
})();

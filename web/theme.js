// theme before first paint: the saved choice, else the system's
(function () {
  var t = localStorage.getItem('quantizer-theme') || 'system';
  var light = t === 'light' || (t === 'system' && matchMedia('(prefers-color-scheme: light)').matches);
  document.documentElement.classList.toggle('light', light);
})();

// 首帧前决定主题，避免深色系统下先闪一下浅色。
// 只读 localStorage 里的 soloco-theme（light / dark）；没有就不设，由 CSS 跟随系统。
(function () {
  try {
    var t = localStorage.getItem('soloco-theme');
    if (t === 'light' || t === 'dark') document.documentElement.setAttribute('data-theme', t);
  } catch (e) {}
})();

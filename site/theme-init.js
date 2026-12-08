// 首帧前决定主题：默认浅色，不跟随系统；只有 localStorage 的 soloco-theme 记着 dark 才用深色。
// 记着 light 也写上 data-theme，和点按钮后的状态一致。theme-color 跟页面实际主题走。
(function () {
  try {
    var t = localStorage.getItem('soloco-theme');
    if (t === 'light' || t === 'dark') document.documentElement.setAttribute('data-theme', t);
    if (t === 'dark') {
      var m = document.getElementById('theme-color');
      if (m) m.setAttribute('content', '#111113');
    }
  } catch (e) {}
})();

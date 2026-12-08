// SoloCo 官网的两处交互：右上角深浅切换、复制安装指令。问答用原生 <details>，不需要脚本。
(function () {
  'use strict';

  // ---------- 深浅切换 ----------
  // 没选过：浅色（不看系统设置）。点一下切到深色。
  // 选过：data-theme 写死，并存进 localStorage 的 soloco-theme（只存这一项）。
  // 地址栏颜色（theme-color）跟着页面实际主题改。
  var KEY = 'soloco-theme';
  var COLORS = { light: '#ffffff', dark: '#111113' };
  var root = document.documentElement;
  var btn = document.getElementById('theme-btn');
  var meta = document.getElementById('theme-color');

  function current() {
    return root.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
  }
  function sync() {
    var t = current();
    var label = t === 'dark' ? '切换到浅色' : '切换到深色';
    btn.setAttribute('aria-label', label);
    btn.setAttribute('title', label);
    if (meta) meta.setAttribute('content', COLORS[t]);
  }
  if (btn) {
    btn.addEventListener('click', function () {
      var next = current() === 'dark' ? 'light' : 'dark';
      root.setAttribute('data-theme', next);
      try { localStorage.setItem(KEY, next); } catch (e) {}
      sync();
    });
    sync();
  }

  // ---------- 复制安装指令（只在首屏一处） ----------
  // 复制的就是页面上 <pre> 里的文字，和 README“最快上手”代码块逐字相同。
  // 剪贴板可用：按钮变“已复制”，2 秒后复原；不可用或被拒：选中整段，提示手动复制，6 秒后复原。
  var box = document.getElementById('install');
  var button = box && box.querySelector('.copy-btn');
  var pre = box && box.querySelector('pre');
  var msg = box && box.querySelector('.copy-msg');
  if (!button || !pre) return;
  var isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || '');
  var STATES = {
    idle: { icon: '⧉', label: '复制', msg: '' },
    done: { icon: '✓', label: '已复制', msg: '已复制，粘贴给你的 AI 就行。' },
    manual: { icon: '⌘', label: '已选中', msg: '已帮你选中这段话，按 ' + (isMac ? '⌘C' : 'Ctrl+C') + ' 复制。' }
  };
  var timer = null;

  function set(state, ms) {
    var st = STATES[state];
    button.setAttribute('data-state', state);
    pre.setAttribute('data-state', state);
    button.querySelector('.ico').textContent = st.icon;
    button.querySelector('.lbl').textContent = st.label;
    if (msg) { msg.setAttribute('data-state', state); msg.textContent = st.msg; }
    clearTimeout(timer);
    if (ms) timer = setTimeout(function () { set('idle'); }, ms);
  }
  function manual() {
    try {
      var r = document.createRange();
      r.selectNodeContents(pre);
      var sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(r);
    } catch (e) {}
    set('manual', 6000);
  }
  button.addEventListener('click', function () {
    var text = pre.textContent;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(function () { set('done', 2000); }, manual);
      } else {
        manual();
      }
    } catch (e) { manual(); }
  });
})();

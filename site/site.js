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

  // ---------- 复制安装指令（只在首屏安装框里） ----------
  // 每个复制按钮用 data-copy 指向一个 <pre>，复制的就是那个 <pre> 里的文字：
  // 两条 /plugin 命令各一个按钮（和 README“最快上手”第一个代码块的两行相同），发给 AI 的那句话一个按钮。
  // 提示语按 data-kind 分：cmd 是粘贴到 Claude Code 对话框，ai 是粘贴给 AI；写进 data-msg 指向的那一行。
  // 剪贴板可用：按钮变“已复制”，2 秒后复原；不可用或被拒：选中整段，提示手动复制，6 秒后复原。
  var box = document.getElementById('install');
  if (!box) return;
  var isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || '');
  var DONE = { cmd: '已复制，粘贴到 Claude Code 对话框。', ai: '已复制，粘贴给你的 AI 就行。' };
  var MANUAL = { cmd: '已帮你选中这条命令，按 ', ai: '已帮你选中这段话，按 ' };
  var buttons = box.querySelectorAll('.copy-btn');
  var all = [];

  function wire(button) {
    var pre = document.getElementById(button.getAttribute('data-copy'));
    var msg = document.getElementById(button.getAttribute('data-msg'));
    var kind = button.getAttribute('data-kind') === 'cmd' ? 'cmd' : 'ai';
    if (!pre) return;
    var STATES = {
      idle: { icon: '⧉', label: '复制', msg: '' },
      done: { icon: '✓', label: '已复制', msg: DONE[kind] },
      manual: { icon: '⌘', label: '已选中', msg: MANUAL[kind] + (isMac ? '⌘C' : 'Ctrl+C') + ' 复制。' }
    };
    var timer = null;

    // quiet：别的按钮被点时把自己复原，不去清共用的那行提示（那行归刚点的按钮写）。
    function set(state, ms, quiet) {
      var st = STATES[state];
      button.setAttribute('data-state', state);
      pre.setAttribute('data-state', state);
      button.querySelector('.ico').textContent = st.icon;
      button.querySelector('.lbl').textContent = st.label;
      if (msg && !quiet) { msg.setAttribute('data-state', state); msg.textContent = st.msg; }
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
    all.push(function (except) { if (except !== button) set('idle', 0, true); });
    button.addEventListener('click', function () {
      var i;
      for (i = 0; i < all.length; i++) all[i](button);
      var others = box.querySelectorAll('.copy-msg');
      for (i = 0; i < others.length; i++) if (others[i] !== msg) { others[i].textContent = ''; others[i].setAttribute('data-state', 'idle'); }
      var text = pre.textContent;
      try {
        if (navigator.clipboard && window.isSecureContext) {
          navigator.clipboard.writeText(text).then(function () { set('done', 2000); }, manual);
        } else {
          manual();
        }
      } catch (e) { manual(); }
    });
  }
  for (var n = 0; n < buttons.length; n++) wire(buttons[n]);
})();

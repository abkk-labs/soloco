// SoloCo 官网的两处交互：右上角深浅切换、复制安装指令。问答用原生 <details>，不需要脚本。
(function () {
  'use strict';

  // ---------- 深浅切换 ----------
  // 没选过：不设 data-theme，跟随系统（系统切换时页面跟着变）。
  // 选过：data-theme 写死，并存进 localStorage 的 soloco-theme（只存这一项）。
  var KEY = 'soloco-theme';
  var root = document.documentElement;
  var mq = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
  var btn = document.getElementById('theme-btn');

  function current() {
    var t = root.getAttribute('data-theme');
    if (t === 'light' || t === 'dark') return t;
    return mq && mq.matches ? 'dark' : 'light';
  }
  function syncButton() {
    var label = current() === 'dark' ? '切换到浅色' : '切换到深色';
    btn.setAttribute('aria-label', label);
    btn.setAttribute('title', label);
  }
  if (btn) {
    btn.addEventListener('click', function () {
      var next = current() === 'dark' ? 'light' : 'dark';
      root.setAttribute('data-theme', next);
      try { localStorage.setItem(KEY, next); } catch (e) {}
      syncButton();
    });
    if (mq) {
      var onChange = function () { syncButton(); };
      if (mq.addEventListener) mq.addEventListener('change', onChange);
      else if (mq.addListener) mq.addListener(onChange);
    }
    syncButton();
  }

  // ---------- 复制安装指令 ----------
  // 复制的就是页面上 <pre> 里的文字，和 README“最快上手”代码块逐字相同。
  // 剪贴板可用：按钮变“已复制”，2 秒后复原；不可用或被拒：选中整段，提示手动复制，6 秒后复原。
  var isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || '');
  var STATES = {
    idle: { icon: '⧉', label: '复制', msg: '' },
    done: { icon: '✓', label: '已复制', msg: '已复制，粘贴给你的 AI 就行。' },
    manual: { icon: '⌘', label: '已选中', msg: '已帮你选中这段话，按 ' + (isMac ? '⌘C' : 'Ctrl+C') + ' 复制。' }
  };

  Array.prototype.forEach.call(document.querySelectorAll('[data-copy]'), function (box) {
    var button = box.querySelector('.copy-btn');
    var pre = box.querySelector('pre');
    var msg = box.querySelector('.copy-msg');
    var timer = null;
    if (!button || !pre) return;

    function set(state, ms) {
      var s = STATES[state];
      button.setAttribute('data-state', state);
      pre.setAttribute('data-state', state);
      button.querySelector('.ico').textContent = s.icon;
      button.querySelector('.lbl').textContent = s.label;
      if (msg) { msg.setAttribute('data-state', state); msg.textContent = s.msg; }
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
  });
})();

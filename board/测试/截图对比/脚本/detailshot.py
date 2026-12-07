"""详情面板截图对比：DetailDemo（设计稿）和服务模式页面，同一宽度、同一场景各截一张，再比面板区域的差异。

前提（都在 $SHOT_DIR 下，见 board/开发说明 和 B08 开发说明）：
  1. python3 mkdetail.py                      生成场景状态卡 $SHOT_DIR/detail/
  2. $SHOT_DIR/ddemo/ 里有 DetailDemo.dc.html、Board.dc.html、support.js（本脚本会复制）
  3. python3 -m http.server --directory "$SHOT_DIR" 8790     demo 从 unpkg 取 React，需要联网
  4. 两个看板服务（临时端口，--now 固定时间）：
       python3 board/serve.py --port 8792 --config $SHOT_DIR/detail/config.json --now "2026-12-07 21:23"
       python3 board/serve.py --port 8793 --config $SHOT_DIR/detail/config-longname.json --now "2026-12-07 21:23"
输出：$SHOT_DIR/dshots/<场景>-<宽>-{demo,gen}.png，$SHOT_DIR/dcmp/<场景>-<宽>.png（demo | 页面 | 差异），$SHOT_DIR/dcmp/summary.json。
只用 Python 标准库：通过 Chrome DevTools 协议（自带的极简 WebSocket 客户端）驱动无头 Chrome。
"""
import base64
import html
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pngio  # noqa: E402

S = os.environ.get('SHOT_DIR') or os.path.join(tempfile.gettempdir(), 'soloco-shots')
CH = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
DESIGN = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', '设计稿')
PORT = 9334
GEN, GEN_LONG, DEMO = 'http://127.0.0.1:8792', 'http://127.0.0.1:8793', 'http://localhost:8790'


class WS:
    """够用就好的 WebSocket 客户端（只连本机 DevTools）。"""

    def __init__(self, url):
        u = urllib.parse.urlsplit(url)
        self.s = socket.create_connection((u.hostname, u.port))
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f'GET {u.path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                        f'Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
        buf = b''
        while b'\r\n\r\n' not in buf:
            buf += self.s.recv(4096)
        self.rest = buf.split(b'\r\n\r\n', 1)[1]
        self.id = 0
        self.events = []

    def _read(self, n):
        while len(self.rest) < n:
            chunk = self.s.recv(1 << 20)
            if not chunk:
                raise ConnectionError('closed')
            self.rest += chunk
        out, self.rest = self.rest[:n], self.rest[n:]
        return out

    def recv(self):
        data = b''
        while True:
            b0, b1 = self._read(2)
            n = b1 & 127
            if n == 126:
                n = struct.unpack('>H', self._read(2))[0]
            elif n == 127:
                n = struct.unpack('>Q', self._read(8))[0]
            data += self._read(n)
            if b0 & 0x80:
                return json.loads(data)

    def send(self, obj):
        p = json.dumps(obj).encode()
        mask = os.urandom(4)
        n = len(p)
        hdr = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack('>H', n) if n < 65536 else bytes([0x80 | 127]) + struct.pack('>Q', n))
        self.s.sendall(hdr + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(p)))

    def call(self, method, **params):
        self.id += 1
        my = self.id
        self.send({'id': my, 'method': method, 'params': params})
        while True:
            m = self.recv()
            if m.get('id') == my:
                if 'error' in m:
                    raise RuntimeError(f'{method}: {m["error"]}')
                return m.get('result', {})
            self.events.append(m)

    def pump(self, seconds, handler=None):
        """等一会儿，同时处理事件（Fetch.requestPaused 等）。"""
        end = time.time() + seconds
        self.s.settimeout(0.05)
        while time.time() < end:
            for m in self.events:
                handler and handler(self, m)
            self.events = []
            try:
                m = self.recv()
            except (socket.timeout, BlockingIOError):
                continue
            finally:
                pass
            if 'id' not in m and handler:
                handler(self, m)
        self.s.settimeout(None)

    def js(self, expr):
        r = self.call('Runtime.evaluate', expression=expr, returnByValue=True, awaitPromise=True)
        return r.get('result', {}).get('value')


def new_page():
    req = urllib.request.Request(f'http://127.0.0.1:{PORT}/json/new?about:blank', method='PUT')
    t = json.load(urllib.request.urlopen(req))
    ws = WS(t['webSocketDebuggerUrl'])
    ws.tid = t['id']
    return ws


def close_page(ws):
    try:
        urllib.request.urlopen(f'http://127.0.0.1:{PORT}/json/close/{ws.tid}')
    except OSError:
        pass


def shot(ws, path, clip=None):
    params = {'format': 'png'}
    if clip:
        params['clip'] = dict(clip, scale=1)
    data = ws.call('Page.captureScreenshot', **params)['data']
    with open(path, 'wb') as fh:
        fh.write(base64.b64decode(data))


def prep_demo():
    d = os.path.join(S, 'ddemo')
    os.makedirs(d, exist_ok=True)
    for name in ('Board.dc.html', 'support.js'):
        shutil.copy(os.path.join(DESIGN, name), d)
    return open(os.path.join(DESIGN, 'DetailDemo.dc.html'), encoding='utf-8').read()


def demo_page(src, key, w):
    m = re.search(r'data-props="([^"]*)"', src)
    props = json.loads(html.unescape(m.group(1)))
    props['width']['default'] = w
    props['initial']['default'] = key
    out = src.replace(m.group(0), 'data-props="' + html.escape(json.dumps(props, ensure_ascii=False), quote=True) + '"')
    name = f'{key}-{w}.html'
    with open(os.path.join(S, 'ddemo', name), 'w', encoding='utf-8') as fh:
        fh.write(out)
    return f'{DEMO}/ddemo/{name}'


def frame_h(w):
    return 960 if w < 900 else 860


def shoot_demo(src, key, w, out):
    ws = new_page()
    try:
        ws.call('Emulation.setDeviceMetricsOverride', width=w + 80, height=frame_h(w) + 400, deviceScaleFactor=1, mobile=False)
        ws.call('Page.enable')
        ws.call('Page.navigate', url=demo_page(src, key, w))
        rect = None
        for _ in range(60):
            ws.pump(0.5)
            rect = ws.js(f'''(function(){{var d=[].slice.call(document.querySelectorAll('div')).filter(function(x){{return x.style.position==='relative'&&x.style.width==='{w}px';}})[0];
              if(!d||!d.querySelector('[role=dialog]'))return null;var r=d.getBoundingClientRect();return {{x:r.left,y:r.top,w:r.width,h:r.height}};}})()''')
            if rect:
                break
        if not rect:
            raise RuntimeError(f'demo 没渲染出来：{key}-{w}')
        # demo 的控制区高度带小数，画框落在半像素上，文字会错 1px；把整页往下推到整数像素
        ws.js(f"""(function(){{var d=[].slice.call(document.querySelectorAll('div')).filter(function(x){{return x.style.position==='relative'&&x.style.width==='{w}px';}})[0];
          var f=d.getBoundingClientRect().top%1;if(f)document.body.style.marginTop=(8+1-f)+'px';}})()""")
        ws.pump(1.0)
        rect = ws.js(f"""(function(){{var d=[].slice.call(document.querySelectorAll('div')).filter(function(x){{return x.style.position==='relative'&&x.style.width==='{w}px';}})[0];var r=d.getBoundingClientRect();return {{x:r.left,y:r.top}};}})()""")
        print('  demo 画框位置', rect, flush=True)
        if key == 'long':  # demo 的标题区是按场景名找的；这里只确认滚动在顶部
            ws.js("document.querySelectorAll('[role=dialog] > div')[1].scrollTop=0")
        ws.js('document.activeElement&&document.activeElement.blur&&document.activeElement.blur()')
        shot(ws, out, {'x': rect['x'], 'y': rect['y'], 'width': w, 'height': frame_h(w)})
    finally:
        close_page(ws)


CARD_DIR = {}  # 场景 → 状态卡路径（mkdetail.py 的布局）


def card_path(key):
    base = {'normal2': 'normal', 'offline': 'normal', 'loading': 'normal'}.get(key, key)
    root = os.path.join(S, 'detail', base)
    sub = [d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d))][0]
    return os.path.realpath(os.path.join(root, sub, '状态.md'))


def shoot_gen(key, w, out):
    ws = new_page()
    path = card_path(key)
    try:
        ws.call('Emulation.setDeviceMetricsOverride', width=w, height=frame_h(w), deviceScaleFactor=1, mobile=False)
        ws.call('Page.enable')
        ws.call('Network.enable')
        ws.call('Network.setCacheDisabled', cacheDisabled=True)
        handler = None
        if key in ('offline', 'loading'):
            ws.call('Fetch.enable', patterns=[{'urlPattern': '*/detail?*'}])

            def handler(ws_, m):
                if m.get('method') == 'Fetch.requestPaused' and key == 'offline':
                    ws_.send({'id': 99999, 'method': 'Fetch.failRequest', 'params': {'requestId': m['params']['requestId'], 'errorReason': 'ConnectionRefused'}})
                # loading：一直不放行，面板停在骨架
        base = GEN_LONG if key == 'longname' else GEN
        ws.call('Page.navigate', url=base + '/')
        ws.pump(1.5, handler)
        ws.js('try{sessionStorage.clear()}catch(e){}')
        if key == 'gone':
            os.remove(path)
        # 用真实的鼠标点击打开（和人点卡片一样），焦点环规则也和真实使用一致
        pos = ws.js(f'''(function(){{var p={json.dumps(path)};var as=[].slice.call(document.querySelectorAll('a[href^="/?card="]')).filter(function(a){{return a.offsetParent!==null&&new URLSearchParams(a.getAttribute('href').slice(1)).get('card')===p;}});
          if(!as.length)return null;as[0].scrollIntoView({{block:'center'}});var r=as[0].getBoundingClientRect();return {{x:r.left+Math.min(20,r.width/2),y:r.top+r.height/2}};}})()''')
        if not pos:
            raise RuntimeError(f'看板上找不到这张卡：{key}')
        for t in ('mousePressed', 'mouseReleased'):
            ws.call('Input.dispatchMouseEvent', type=t, x=pos['x'], y=pos['y'], button='left', clickCount=1)
        ws.call('Input.dispatchMouseEvent', type='mouseMoved', x=1, y=1)  # 鼠标移开，免得面板里正好在指针下的链接显示悬停下划线
        ws.pump(1.0, handler)
        if key == 'updated':  # 模拟自动刷新：LIVE_SCRIPT 在重新加载前会写滚动位置
            ws.js("sessionStorage.setItem('soloco-board-scroll','0');location.reload()")
            ws.pump(2.0, handler)
        shot(ws, out)
    finally:
        close_page(ws)


def panel_w(w):
    return 640 if w >= 1600 else round(w * .4) if w >= 1180 else 480 if w >= 900 else w


def compare(tag, w):
    H = frame_h(w)
    a = pngio.read(f'{S}/dshots/{tag}-demo.png')
    b = pngio.read(f'{S}/dshots/{tag}-gen.png')
    pw = panel_w(w)
    x0 = w - pw
    da, db = pngio.crop(a, x0, 0, pw, H)[2], pngio.crop(b, x0, 0, pw, H)[2]
    n = 0
    rows = set()
    diff = bytearray(len(da))
    for i in range(0, len(da), 3):
        if max(abs(da[i + j] - db[i + j]) for j in range(3)) > 24:
            n += 1
            rows.add(i // 3 // pw)
            diff[i] = 255
        else:
            v = 200 + (da[i] + da[i + 1] + da[i + 2]) // 3 * 55 // 255
            diff[i] = diff[i + 1] = diff[i + 2] = v
    bands = []
    for r in sorted(rows):
        if bands and r <= bands[-1][1] + 3:
            bands[-1][1] = r
        else:
            bands.append([r, r])
    gap = b'\xff' * (3 * 8)
    pngio.write(f'{S}/dcmp/{tag}.png', pw * 3 + 16, H,
                b''.join(da[y * pw * 3:(y + 1) * pw * 3] + gap + db[y * pw * 3:(y + 1) * pw * 3] + gap + bytes(diff[y * pw * 3:(y + 1) * pw * 3]) for y in range(H)))
    return {'panel_w': pw, 'diff_px': n, 'pct': round(100 * n / (pw * H), 3), 'bands': bands[:12]}


STATES = ['normal', 'long', 'nobody', 'longname', 'todo', 'normal2', 'wait', 'rework', 'done', 'stuckRw', 'stuckDays', 'stuckBoth',
          'waitStuck', 'errMissing', 'errValue', 'errNoFm', 'readfail', 'gone', 'offline', 'loading', 'updated']
JOBS = [('normal', w) for w in (1920, 1440, 1024, 768)] + [(k, 1280) for k in STATES]


def main():
    only = set(sys.argv[1:])
    for d in ('dshots', 'dcmp'):
        os.makedirs(os.path.join(S, d), exist_ok=True)
    src = prep_demo()
    chrome = subprocess.Popen([CH, '--headless', '--disable-gpu', '--hide-scrollbars', '--force-device-scale-factor=1', '--no-first-run',
                               f'--remote-debugging-port={PORT}', f'--user-data-dir={S}/ud/detail', 'about:blank'],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(f'http://127.0.0.1:{PORT}/json/version')
                break
            except OSError:
                time.sleep(0.2)
        summary = {}
        for key, w in JOBS:
            tag = f'{key}-{w}'
            if only and tag not in only and key not in only:
                continue
            shoot_demo(src, 'normal' if key == 'normal2' else key, w, f'{S}/dshots/{tag}-demo.png')
            shoot_gen(key, w, f'{S}/dshots/{tag}-gen.png')
            summary[tag] = compare(tag, w)
            print(tag, summary[tag], flush=True)
        old_path = f'{S}/dcmp/summary.json'
        old = json.load(open(old_path)) if os.path.exists(old_path) else {}
        old.update(summary)
        json.dump(old, open(old_path, 'w'), indent=1, ensure_ascii=False)
    finally:
        chrome.terminate()


if __name__ == '__main__':
    main()

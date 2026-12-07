#!/usr/bin/env python3
"""SoloCo 进度看板 · 本地小服务：每次打开都现读最新的状态卡，页面开着时自动刷新。

只读：不修改任何状态卡，也不保存数据。只用 Python 标准库。
用法：
    python3 board/serve.py                 启动，访问 http://127.0.0.1:8787/
    python3 board/serve.py --port 9000     换端口
    python3 board/serve.py --open          启动后用浏览器打开
    python3 board/serve.py --config <路径>  指定配置文件（同 build.py；默认先读 config.local.json，没有就读 config.json）
按 Ctrl+C 退出。

接口：
    GET /             看板页面（每次请求都重读配置文件和全部状态卡）
    GET /fingerprint  状态卡指纹（纯文本）；页面每 30 秒问一次，变了才重新加载
    GET /card?path=…  某张 状态.md 的原文（text/plain）。只放行 config 里项目目录下、
                      文件名为 状态.md 的文件；路径先规范化（解析 .. 和符号链接）再判断，其余一律 404

安全：只监听 127.0.0.1；Host 头不是 127.0.0.1 / localhost 的请求一律拒绝（防 DNS 重绑定）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import threading
import unicodedata
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402

HOST = "127.0.0.1"
DEFAULT_PORT = 8787
POLL_MS = 30000
SCROLL_KEY = "soloco-board-scroll"

# 页尾追加的脚本：前台时每 30 秒问一次指纹，变了先记下滚动位置再重新加载；后台标签页不问，切回前台时立刻问一次。
# 三项选择由 build.py 原有脚本用 localStorage 记住，重新加载后照旧。
LIVE_SCRIPT = """(function(){var FP='__FP__',K='__SK__',busy=false;
try{var y=sessionStorage.getItem(K);if(y!==null){sessionStorage.removeItem(K);window.scrollTo(0,parseInt(y,10)||0);}}catch(e){}
function check(){if(document.hidden||busy)return;busy=true;
fetch('/fingerprint',{cache:'no-store'}).then(function(r){return r.ok?r.text():null;}).then(function(t){busy=false;
if(t&&t.trim()!==FP){try{sessionStorage.setItem(K,String(Math.round(window.scrollY||0)));}catch(e){}location.reload();}
}).catch(function(){busy=false;});}
setInterval(check,__MS__);
document.addEventListener('visibilitychange',function(){if(!document.hidden)check();});})();"""


class ConfigError(Exception):
    pass


def load_config(path: Path) -> dict:
    """每次请求都重读；读不了时抛 ConfigError（不像 build.load_config 那样直接退出进程）。"""
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"找不到配置文件：{path}")
    except (OSError, UnicodeDecodeError, ValueError) as e:
        raise ConfigError(f"配置文件读不了：{path}（{e}）")
    if not isinstance(config, dict) or not isinstance(config.get("projects", []), list):
        raise ConfigError(f"配置文件格式不对：{path}")
    return config


def project_roots(config: dict, config_path: Path) -> list[Path]:
    roots = []
    for project in config.get("projects", []):
        if isinstance(project, dict) and isinstance(project.get("path"), str):
            roots.append(build.resolve(project["path"], config_path.parent))
    return roots


def fingerprint(config_path: Path) -> str:
    """指纹 = 配置文件内容 + 各状态卡的路径、修改时间、大小（+ 哪些项目目录不存在）。"""
    h = hashlib.sha256()
    try:
        raw = config_path.read_bytes()
    except OSError as e:
        h.update(f"config-unreadable:{e}".encode())
        return h.hexdigest()[:16]
    h.update(raw)
    try:
        config = load_config(config_path)
    except ConfigError:
        return h.hexdigest()[:16]
    for root in project_roots(config, config_path):
        h.update(f"\0root:{root}".encode())
        if not root.exists():
            h.update(b"\0missing")
            continue
        for p in build.find_cards(root):
            try:
                st = p.stat()
                h.update(f"\0{p}\0{st.st_mtime_ns}\0{st.st_size}".encode())
            except OSError:
                h.update(f"\0{p}\0gone".encode())
    return h.hexdigest()[:16]


def card_link(path: Path) -> str:
    return "/card?path=" + quote(str(path), safe="")


def render_page(config_path: Path, now: datetime | None = None) -> str:
    now = now or datetime.now()
    fp = fingerprint(config_path)  # 先算指纹再读卡：读卡期间有变化，下一次轮询会发现
    config = load_config(config_path)
    cards, missing = build.scan(config, config_path, tolerant=True)
    good = [c for c in cards if not c.errors]
    bad = [c for c in cards if c.errors]
    script = LIVE_SCRIPT.replace("__FP__", fp).replace("__SK__", SCROLL_KEY).replace("__MS__", str(POLL_MS))
    return build.render(good, bad, config, now, missing, link=card_link,
                        stamp=f"更新于 {now.strftime('%H:%M')} · 只读 · 自动刷新", extra_script=script)


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _inside(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:
        return False


def allowed_card(raw: str, config_path: Path) -> Path | None:
    """返回允许读取的状态卡真实路径；不允许就返回 None。默认拒绝。"""
    if not raw or "\0" in raw or not os.path.isabs(raw):
        return None
    try:
        real = os.path.realpath(raw)  # 解析 .. 和符号链接
    except (OSError, ValueError):
        return None
    if _nfc(os.path.basename(real)) != build.CARD_NAME or not os.path.isfile(real):
        return None
    try:
        config = load_config(config_path)
    except ConfigError:
        return None
    real_n = _nfc(real)
    for root in project_roots(config, config_path):
        if not root.exists():
            continue
        root_real = _nfc(os.path.realpath(root))
        if not _inside(real_n, root_real):
            continue
        # 还得是看板扫描得到的卡（跳过 node_modules 等目录、不跟随目录符号链接，与看板一致）
        for p in build.find_cards(root):
            if _nfc(os.path.realpath(p)) == real_n:
                return Path(real)
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "SoloCoBoard"
    sys_version = ""
    config_path: Path = build.CONFIG_PATH
    now: datetime | None = None

    def log_message(self, format: str, *args) -> None:  # 安静一点：只记错误
        pass

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        port = self.server.server_address[1]
        return host in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _send(self, code: int, body: bytes, ctype: str, head_only: bool = False) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def _text(self, code: int, text: str, head_only: bool = False) -> None:
        self._send(code, text.encode("utf-8"), "text/plain; charset=utf-8", head_only)

    def do_HEAD(self) -> None:
        self._route(head_only=True)

    def do_GET(self) -> None:
        self._route(head_only=False)

    def _route(self, head_only: bool) -> None:
        if not self._host_ok():
            self._text(403, "只允许通过 127.0.0.1 或 localhost 访问", head_only)
            return
        url = urlsplit(self.path)
        try:
            if url.path == "/":
                page = render_page(self.config_path, self.now)
                self._send(200, page.encode("utf-8"), "text/html; charset=utf-8", head_only)
            elif url.path == "/fingerprint":
                self._text(200, fingerprint(self.config_path), head_only)
            elif url.path == "/card":
                values = parse_qs(url.query, keep_blank_values=True).get("path", [])
                real = allowed_card(values[0], self.config_path) if len(values) == 1 else None
                if real is None:
                    self._text(404, "找不到", head_only)
                    return
                self._send(200, real.read_bytes(), "text/plain; charset=utf-8", head_only)
            else:
                self._text(404, "找不到", head_only)
        except ConfigError as e:
            self._text(500, str(e), head_only)
        except Exception as e:  # 服务不能因为一次请求出错就停
            sys.stderr.write(f"[serve] 处理 {url.path} 出错：{type(e).__name__}: {e}\n")
            try:
                self._text(500, f"看板生成出错：{type(e).__name__}: {e}", head_only)
            except OSError:
                pass


def make_server(port: int, config_path: Path, now: datetime | None = None) -> ThreadingHTTPServer:
    handler = type("BoardHandler", (Handler,), {"config_path": config_path, "now": now})
    server = ThreadingHTTPServer((HOST, port), handler)
    server.daemon_threads = True
    return server


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="SoloCo 进度看板本地小服务（只监听 127.0.0.1）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"端口，默认 {DEFAULT_PORT}")
    parser.add_argument("--open", action="store_true", help="启动后用浏览器打开")
    parser.add_argument("--config", help="指定配置文件（同 build.py）")
    parser.add_argument("--now", help=argparse.SUPPRESS)  # 测试用：固定“现在”，格式 YYYY-MM-DD HH:MM
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    config_path = Path(args.config).expanduser().resolve() if args.config else build.default_config_path()
    now = None
    if args.now:
        try:
            now = datetime.strptime(args.now, build.TIME_FORMAT)
        except ValueError:
            sys.exit(f"--now 格式应为 YYYY-MM-DD HH:MM，现在是「{args.now}」")
    try:
        load_config(config_path)
    except ConfigError as e:
        sys.exit(str(e))
    try:
        server = make_server(args.port, config_path, now)
    except OSError as e:
        sys.exit(f"端口 {args.port} 用不了：{e}（换一个：--port 9000）")
    url = f"http://{HOST}:{server.server_address[1]}/"
    print(f"SoloCo 看板已启动：{url}")
    print(f"配置文件：{config_path}")
    print("只监听本机；页面开着时每 30 秒检查一次状态卡变化。按 Ctrl+C 退出。")
    sys.stdout.flush()
    if args.open:
        threading.Timer(0.3, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        print("\n看板服务已停止。")


if __name__ == "__main__":
    main()

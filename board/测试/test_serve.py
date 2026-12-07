"""board/serve.py 的单元测试（只用标准库）。

    python3 -m unittest discover -s board/测试 -v

每个测试在临时目录里放状态卡和 config.json，服务起在 127.0.0.1 的随机端口上。
"""

from __future__ import annotations

import http.client
import json
import os
import re
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, unquote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build  # noqa: E402
import serve  # noqa: E402

NOW = datetime(2026, 12, 7, 21, 23)
FIELDS = {"项目": "Meadow", "任务": "任务", "档位": "中", "当前环节": "工程师", "状态": "进行中", "返工次数": "0", "等你决定": "无", "更新时间": "2026-12-07 10:00"}


def card_text(**over) -> str:
    fields = dict(FIELDS, **over)
    return "---\n" + "".join(f"{k}: {v}\n" for k, v in fields.items()) + "---\n\n正文\n"


class ServeBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self.tmp.name))
        self.proj = self.root / "proj"
        self.outside = self.root / "outside"
        self.outside.mkdir()
        self.write_card("2026-12-01-A01-甲", 任务="甲")
        self.write_card("2026-12-02-A02-乙", 任务="乙", 状态="等你决定", 等你决定="选 A 还是 B")
        (self.proj / "2026-12-01-A01-甲" / "开发说明.md").write_text("不是状态卡", encoding="utf-8")
        (self.outside / "状态.md").write_text(card_text(任务="外面"), encoding="utf-8")
        (self.outside / "secret.txt").write_text("secret", encoding="utf-8")
        self.config_path = self.root / "config.json"
        self.write_config([{"name": "Meadow", "path": "proj"}])
        self.server = serve.make_server(0, self.config_path, NOW)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def write_card(self, folder: str, **over) -> Path:
        path = self.proj / folder / "状态.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(card_text(**over), encoding="utf-8")
        return path

    def write_config(self, projects) -> None:
        self.config_path.write_text(json.dumps({"stale_days": 3, "projects": projects}, ensure_ascii=False), encoding="utf-8")

    def get(self, path: str, host: str | None = None) -> tuple[int, dict, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest("GET", path, skip_host=True)
        conn.putheader("Host", host or f"127.0.0.1:{self.port}")
        conn.endheaders()
        r = conn.getresponse()
        body = r.read()
        conn.close()
        return r.status, dict(r.getheaders()), body

    def static_html(self) -> str:
        config = build.load_config(self.config_path)
        cards, missing = build.scan(config, self.config_path)
        return build.render([c for c in cards if not c.errors], [c for c in cards if c.errors], config, NOW, missing)


class PageTest(ServeBase):
    def test_listens_on_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_page_same_as_static_except_stamp_links_script(self):
        status, headers, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        live = body.decode("utf-8")
        self.assertIn("更新于 21:23 · 只读 · 自动刷新", live)
        self.assertNotIn("重新运行脚本刷新", live)
        self.assertNotIn("file://", live)
        static = self.static_html()
        norm_live = re.sub(r'href="/card\?path=[^"]*"', 'href="#"', live)
        norm_live = norm_live.replace("更新于 21:23 · 只读 · 自动刷新", "STAMP")
        norm_live = re.sub(r"</div><script>\(function\(\)\{var FP=.*?</script></body>", "</div></body>", norm_live, flags=re.S)
        norm_static = re.sub(r'href="file://[^"]*"', 'href="#"', static).replace("生成于 2026-12-07 21:23 · 只读 · 重新运行脚本刷新", "STAMP")
        self.assertEqual(norm_live, norm_static)

    def test_rereads_cards_and_config_each_request(self):
        self.assertNotIn("丙", self.get("/")[2].decode())
        self.write_card("2026-12-03-A03-丙", 任务="丙")
        self.assertIn("丙", self.get("/")[2].decode())
        other = self.root / "other" / "x"
        other.mkdir(parents=True)
        (other / "状态.md").write_text(card_text(项目="Birch", 任务="丁"), encoding="utf-8")
        self.write_config([{"name": "Meadow", "path": "proj"}, {"name": "Birch", "path": "other"}])
        page = self.get("/")[2].decode()
        self.assertIn("丁", page)
        self.assertIn('title="Birch"', page)

    def test_bad_card_does_not_crash(self):
        bad = self.proj / "2026-12-04-A04-坏" / "状态.md"
        bad.parent.mkdir()
        bad.write_bytes(b"\xff\xfe\x00---\n")
        status, _, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("读取失败：不是 UTF-8 文本", body.decode())
        self.write_card("2026-12-05-A05-错", 档位="中等")
        self.assertIn("档位 写成了「中等」", self.get("/")[2].decode())

    def test_broken_config_then_fixed(self):
        self.config_path.write_text("{oops", encoding="utf-8")
        status, _, body = self.get("/")
        self.assertEqual(status, 500)
        self.assertIn("配置文件读不了", body.decode())
        self.assertEqual(self.get("/fingerprint")[0], 200)
        self.write_config([{"name": "Meadow", "path": "proj"}])
        self.assertEqual(self.get("/")[0], 200)

    def test_rejects_foreign_host(self):
        self.assertEqual(self.get("/", host="evil.example:%d" % self.port)[0], 403)
        self.assertEqual(self.get("/fingerprint", host="evil.example")[0], 403)
        self.assertEqual(self.get("/", host=f"localhost:{self.port}")[0], 200)

    def test_unknown_path_404(self):
        self.assertEqual(self.get("/" + quote("看板.html"))[0], 404)
        self.assertEqual(self.get("/config.json")[0], 404)


class FingerprintTest(ServeBase):
    def fp(self) -> str:
        status, _, body = self.get("/fingerprint")
        self.assertEqual(status, 200)
        return body.decode()

    def test_stable_without_change(self):
        self.assertEqual(self.fp(), self.fp())

    def test_page_embeds_current_fingerprint(self):
        page = self.get("/")[2].decode()
        self.assertIn(f"var FP='{self.fp()}'", page)
        self.assertIn("document.hidden", page)
        self.assertIn("30000", page)

    def test_changes_when_card_edited_added_or_removed(self):
        a = self.fp()
        path = self.proj / "2026-12-01-A01-甲" / "状态.md"
        path.write_text(card_text(任务="甲", 状态="返工中"), encoding="utf-8")
        st = path.stat()
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
        b = self.fp()
        self.assertNotEqual(a, b)
        new = self.write_card("2026-12-09-A09-新")
        c = self.fp()
        self.assertNotEqual(b, c)
        new.unlink()
        self.assertNotEqual(c, self.fp())

    def test_changes_when_config_changes(self):
        a = self.fp()
        self.write_config([{"name": "Meadow", "path": "proj"}, {"name": "官网", "path": "nope"}])
        self.assertNotEqual(a, self.fp())


class CardTest(ServeBase):
    def card_url(self, raw: str) -> str:
        return "/card?path=" + quote(raw, safe="")

    def test_serves_card_text(self):
        path = self.proj / "2026-12-01-A01-甲" / "状态.md"
        status, headers, body = self.get(self.card_url(str(path)))
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/plain; charset=utf-8")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(body, path.read_bytes())

    def test_page_links_work(self):
        page = self.get("/")[2].decode()
        links = sorted(set(re.findall(r'href="(/card\?path=[^"]*)"', page)))
        self.assertEqual(len(links), 2)
        for link in links:
            status, _, body = self.get(link.replace("&amp;", "&"))
            self.assertEqual(status, 200)
            self.assertTrue(body.startswith("---\n项目: Meadow".encode()))

    def test_error_card_link_works(self):
        self.write_card("2026-12-05-A05-错", 档位="中等")
        page = self.get("/")[2].decode()
        self.assertIn(quote(str(self.proj / "2026-12-05-A05-错" / "状态.md"), safe=""), page)

    def assert_404(self, path: str):
        status, _, body = self.get(path)
        self.assertEqual(status, 404, path)
        self.assertNotIn(b"secret", body)
        self.assertNotIn(b"root:", body)

    def test_traversal_and_bypass_are_404(self):
        card = self.proj / "2026-12-01-A01-甲" / "状态.md"
        # ../ 跳出项目目录（终点是配置外的 状态.md）
        self.assert_404(self.card_url(str(self.proj) + "/../outside/状态.md"))
        self.assert_404(self.card_url(str(card.parent) + "/../../outside/状态.md"))
        # 绝对路径：系统文件、配置外的 状态.md、配置文件本身
        self.assert_404(self.card_url("/etc/passwd"))
        self.assert_404(self.card_url(str(self.outside / "状态.md")))
        self.assert_404(self.card_url(str(self.config_path)))
        # 相对路径
        self.assert_404(self.card_url("proj/2026-12-01-A01-甲/状态.md"))
        self.assert_404(self.card_url("../outside/状态.md"))
        # 编码绕过：双重编码、%2e%2e、反斜杠、NUL
        self.assert_404("/card?path=" + quote(quote(str(card), safe=""), safe=""))
        self.assert_404("/card?path=" + quote(str(self.proj), safe="") + "%2f%2e%2e%2foutside%2f%E7%8A%B6%E6%80%81.md")
        self.assert_404("/card?path=" + quote(str(self.proj) + "\\..\\outside\\状态.md", safe=""))
        self.assert_404("/card?path=" + quote(str(card), safe="") + "%00")
        self.assert_404("/card?path=" + quote(str(card), safe="") + "%00.txt")
        # 非 状态.md
        self.assert_404(self.card_url(str(card.parent / "开发说明.md")))
        self.assert_404(self.card_url(str(card.parent)))
        # 缺参数、空参数、两个 path
        self.assert_404("/card")
        self.assert_404("/card?path=")
        self.assert_404(self.card_url(str(card)) + "&path=" + quote(str(card), safe=""))
        # 路径里绕到其他地方再回来也必须落在允许的卡上才放行
        self.assertEqual(self.get(self.card_url(str(self.proj) + "/../proj/2026-12-01-A01-甲/状态.md"))[0], 200)

    def test_symlinks_are_resolved_before_check(self):
        # 项目里的 状态.md 是指向配置外文件的符号链接
        evil = self.proj / "2026-12-06-A06-链接" / "状态.md"
        evil.parent.mkdir()
        evil.symlink_to(self.outside / "secret.txt")
        self.assert_404(self.card_url(str(evil)))
        evil2 = self.proj / "2026-12-07-A07-链接二" / "状态.md"
        evil2.parent.mkdir()
        evil2.symlink_to(self.outside / "状态.md")
        self.assert_404(self.card_url(str(evil2)))
        # 项目里的目录符号链接指向外面
        (self.proj / "link-out").symlink_to(self.outside, target_is_directory=True)
        self.assert_404(self.card_url(str(self.proj / "link-out" / "状态.md")))

    def test_skipped_dirs_not_served(self):
        hidden = self.proj / "node_modules" / "x" / "状态.md"
        hidden.parent.mkdir(parents=True)
        hidden.write_text(card_text(), encoding="utf-8")
        self.assert_404(self.card_url(str(hidden)))

    def test_project_removed_from_config_is_404(self):
        card = self.proj / "2026-12-01-A01-甲" / "状态.md"
        self.assertEqual(self.get(self.card_url(str(card)))[0], 200)
        self.write_config([])
        self.assert_404(self.card_url(str(card)))


class ArgsTest(unittest.TestCase):
    def test_defaults(self):
        a = serve.parse_args([])
        self.assertEqual((a.port, a.open, a.config), (8787, False, None))

    def test_options(self):
        a = serve.parse_args(["--port", "9000", "--open", "--config", "x.json"])
        self.assertEqual((a.port, a.open, a.config), (9000, True, "x.json"))


class StaticUnchangedTest(unittest.TestCase):
    def test_render_defaults_are_static_mode(self):
        out = build.render([], [], {"stale_days": 3, "projects": []}, NOW, [])
        self.assertIn("生成于 2026-12-07 21:23 · 只读 · 重新运行脚本刷新", out)
        self.assertEqual(out.count("<script>"), 1)

    def test_favicon_inline_in_both_modes(self):
        out = build.render([], [], {"stale_days": 3, "projects": []}, NOW, [])
        head = out.split("</head>", 1)[0]
        self.assertEqual(head.count('<link rel="icon"'), 1)
        self.assertIn('href="data:image/svg+xml,', head)
        self.assertEqual(out.count("<link"), 1)  # 只有图标这一个 link，不引用外部样式
        self.assertIsNone(re.search(r"https?://", out))  # SVG 的 xmlns 已百分号编码
        svg = unquote(build.FAVICON_LINK.split("data:image/svg+xml,", 1)[1].split('"', 1)[0])
        self.assertIn('fill="#ff9500"', svg)  # 与页面 LOGO 同色：橙块、白块、深灰渐变
        self.assertIn('fill="#ffffff" fill-opacity=".7"', svg)
        self.assertIn("#3a3a3c", svg)
        self.assertIn("#1d1d1f", svg)
        self.assertEqual(svg.count("<rect"), 9)  # 底 + 8 个方块


class FaviconLiveTest(ServeBase):
    def test_live_page_has_same_favicon(self):
        page = self.get("/")[2].decode()
        self.assertEqual(page.count(build.FAVICON_LINK), 1)
        self.assertLess(page.index(build.FAVICON_LINK), page.index("</head>"))


if __name__ == "__main__":
    unittest.main()

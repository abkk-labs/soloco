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
from urllib.parse import parse_qs, quote, unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build  # noqa: E402
import serve  # noqa: E402

NOW = datetime(2026, 12, 7, 21, 23)
FIELDS = {"项目": "Meadow", "任务": "任务", "档位": "中", "当前环节": "工程师", "状态": "进行中", "返工次数": "0", "等你决定": "无", "更新时间": "2026-12-07 10:00"}


def model_of(page: str) -> dict:
    """页面里嵌的数据（B50 起三栏由页面脚本按它画）。"""
    return json.loads(page.split('<script type="application/json" id="board-data">', 1)[1].split("</script>", 1)[0])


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

    def model(self, path: str = "/") -> dict:
        return model_of(self.get(path)[2].decode("utf-8"))

    def static_model(self) -> dict:
        config = build.load_config(self.config_path)
        cards, missing = build.scan(config, self.config_path)
        return build.board_model([c for c in cards if not c.errors], [c for c in cards if c.errors], config, NOW, missing)

    def static_html(self) -> str:
        config = build.load_config(self.config_path)
        cards, missing = build.scan(config, self.config_path)
        return build.render([c for c in cards if not c.errors], [c for c in cards if c.errors], config, NOW, missing)


class PageTest(ServeBase):
    def test_listens_on_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_page_same_as_static_except_stamp_links_details(self):
        # 两种模式同一个页面、同一份数据；只差：模式、时间戳文字、指纹、卡片链接写法，静态模式另把详情嵌进去
        status, headers, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        live_page = body.decode("utf-8")
        self.assertNotIn("重新运行脚本刷新", live_page)
        self.assertNotIn("file://", live_page)
        live, static = model_of(live_page), self.static_model()
        self.assertEqual((live["mode"], static["mode"]), ("live", "static"))
        self.assertEqual(live["stamp"], "更新于 21:23 · 只读 · 自动刷新")
        self.assertEqual(live["fp"], serve.fingerprint(self.config_path))
        self.assertNotIn("details", live)
        for m in (live, static):
            for t in m["tasks"] + m["problems"]:
                t["href"] = "#"
        static.pop("details")
        for k in ("mode", "stamp", "fp"):
            live.pop(k), static.pop(k)
        self.assertEqual(live, static)
        self.assertEqual(live_page.split('id="board-data">', 1)[1].split("</script>", 1)[1], self.static_html().split('id="board-data">', 1)[1].split("</script>", 1)[1])

    def test_theme_set_in_head_and_no_reload(self):
        # B26：主题由 head 里的脚本在画页面前定好；B50 起自动刷新是局部更新，页面不再整页重新加载
        live = self.get("/")[2].decode("utf-8")
        head = live.split("</head>", 1)[0]
        self.assertIn(":root[data-theme=\"dark\"]{", head)
        self.assertIn("localStorage.getItem('soloco-board-theme')", head)
        self.assertIn(".det{", head)  # 详情的样式也在同一张样式表里，用同一套变量
        self.assertNotIn("location.reload", live)

    def test_rereads_cards_and_config_each_request(self):
        self.assertNotIn("丙", self.get("/")[2].decode())
        self.write_card("2026-12-03-A03-丙", 任务="丙")
        self.assertIn("丙", self.get("/")[2].decode())
        other = self.root / "other" / "x"
        other.mkdir(parents=True)
        (other / "状态.md").write_text(card_text(项目="Birch", 任务="丁"), encoding="utf-8")
        self.write_config([{"name": "Meadow", "path": "proj"}, {"name": "Birch", "path": "other"}])
        m = self.model()
        self.assertIn("丁", [t["n"] for t in m["tasks"]])
        self.assertEqual([p["name"] for p in m["projects"]], ["Birch", "Meadow"])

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
        self.assertEqual(model_of(page)["fp"], self.fp())
        self.assertIn("document.hidden", page)
        self.assertIn("setInterval(check,30000)", page)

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


class DataTest(ServeBase):
    """GET /data（B50）：页面局部更新用的数据，和页面里嵌的是同一份。"""

    def data(self) -> dict:
        status, headers, body = self.get("/data")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(headers["Cache-Control"], "no-store")
        return json.loads(body)

    def test_same_as_page(self):
        self.assertEqual(self.data(), self.model())

    def test_rereads_and_fingerprint(self):
        a = self.data()
        self.write_card("2026-12-03-A03-丙", 任务="丙")
        b = self.data()
        self.assertEqual(len(b["tasks"]), len(a["tasks"]) + 1)
        self.assertNotEqual(a["fp"], b["fp"])
        self.assertEqual(b["fp"], serve.fingerprint(self.config_path))

    def test_foreign_host_and_no_details(self):
        self.assertEqual(self.get("/data", host="evil.example")[0], 403)
        self.assertEqual(self.get("/data", host=f"evil.example:{self.port}")[0], 403)
        self.assertNotIn("details", self.data())  # 正文不随 /data 出去，只有点开的那张卡走 /detail
        self.assertNotIn(b"secret", self.get("/data")[2])

    def test_broken_config_is_500(self):
        self.config_path.write_text("{oops", encoding="utf-8")
        self.assertEqual(self.get("/data")[0], 500)


class CardLinkTest(ServeBase):
    """B17：原文页 /card 去掉；卡片链接改成看板页带 card 参数，加载后自动打开这张卡的面板。"""

    def links(self, page: str) -> list[str]:
        m = model_of(page)
        return sorted({t["href"] for t in m["tasks"] + m["problems"]})

    def test_card_endpoint_removed(self):
        card = self.proj / "2026-12-01-A01-甲" / "状态.md"
        for url in ("/card?path=" + quote(str(card), safe=""), "/card", "/card?path="):
            status, _, body = self.get(url)
            self.assertEqual(status, 404, url)
            self.assertNotIn("项目: Meadow".encode(), body)
        self.assertNotIn("/card?", self.get("/")[2].decode())

    def test_page_links_point_to_board_with_card_param(self):
        page = self.get("/")[2].decode()
        links = self.links(page)
        self.assertEqual(len(links), 2)
        for link in links:
            self.assertTrue(link.startswith("/?card="))
            raw = parse_qs(urlsplit(link).query)["card"]
            self.assertEqual(len(raw), 1)
            self.assertTrue(raw[0].endswith("/状态.md"))
            # 链接本身打开的是看板页；面板数据从 /detail 取，同一个路径能取到
            status, headers, body = self.get(link)
            self.assertEqual((status, headers["Content-Type"]), (200, "text/html; charset=utf-8"))
            self.assertEqual(self.get("/detail?path=" + quote(raw[0], safe=""))[0], 200)

    def test_error_card_link_uses_same_form(self):
        self.write_card("2026-12-05-A05-错", 档位="中等")
        page = self.get("/")[2].decode()
        self.assertIn("/?card=" + quote(str(self.proj / "2026-12-05-A05-错" / "状态.md"), safe=""), [e["href"] for e in model_of(page)["problems"]])
        self.assertEqual(len(self.links(page)), 3)

    def test_card_param_page_same_as_plain_page(self):
        # 带参数的地址只是看板本身；参数不合法也照样返回看板，不读出任何文件
        plain = self.get("/")[2]
        for raw in ("/etc/passwd", str(self.outside / "状态.md"), str(self.proj) + "/../outside/状态.md", "x"):
            status, _, body = self.get("/?card=" + quote(raw, safe=""))
            self.assertEqual(status, 200, raw)
            self.assertEqual(body, plain, raw)
            self.assertNotIn(b"secret", body)
        self.assertEqual(self.get("/?card=x", host="evil.example")[0], 403)

    def test_script_opens_panel_from_param_and_cleans_url(self):
        # 行为在 test_build 的 StaticDetailTest 里用假 DOM 跑过；这里只核对服务模式用的是同一个页面脚本
        js = build.PAGE_JS
        self.assertIn("new URLSearchParams(location.search).get('card')", js)
        self.assertIn("var want=urlCard();if(want)open(want,null,true);", js)
        self.assertNotIn("pushState", js)  # 不新增历史记录，后退键行为不变
        close = js.split("function close(){", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn("dropUrlCard();", close)


class AllowRulesTest(ServeBase):
    """/detail 的放行规则（原来同时管 /card；B17 去掉 /card 后这些用例改测 /detail）。"""

    def card_url(self, raw: str) -> str:
        return "/detail?path=" + quote(raw, safe="")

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
        self.assert_404("/detail?path=" + quote(quote(str(card), safe=""), safe=""))
        self.assert_404("/detail?path=" + quote(str(self.proj), safe="") + "%2f%2e%2e%2foutside%2f%E7%8A%B6%E6%80%81.md")
        self.assert_404("/detail?path=" + quote(str(self.proj) + "\\..\\outside\\状态.md", safe=""))
        self.assert_404("/detail?path=" + quote(str(card), safe="") + "%00")
        self.assert_404("/detail?path=" + quote(str(card), safe="") + "%00.txt")
        # 非 状态.md
        self.assert_404(self.card_url(str(card.parent / "开发说明.md")))
        self.assert_404(self.card_url(str(card.parent)))
        # 缺参数、空参数、两个 path
        self.assert_404("/detail")
        self.assert_404("/detail?path=")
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


class DetailTest(ServeBase):
    """GET /detail：详情面板的数据接口。"""

    def url(self, raw: str) -> str:
        return "/detail?path=" + quote(raw, safe="")

    def detail(self, path: Path) -> dict:
        status, headers, body = self.get(self.url(str(path)))
        self.assertEqual(status, 200, path)
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["Cache-Control"], "no-store")
        return json.loads(body)

    def test_normal_card(self):
        card = self.proj / "2026-12-01-A01-甲" / "状态.md"
        d = self.detail(card)
        self.assertEqual(d["kind"], "ok")
        self.assertEqual((d["p"], d["n"]), ("Meadow", "甲"))
        self.assertEqual(d["fields"]["更新时间"], "2026-12-07 10:00")
        self.assertEqual(d["fieldErr"], {})
        self.assertEqual(d["errors"], [])
        self.assertEqual((d["stuck"], d["done"], d["stale"]), ("", False, False))
        self.assertEqual(d["ago"], "11 小时前")
        self.assertEqual(d["body"], "正文")
        self.assertEqual(d["rel"], "2026-12-01-A01-甲/状态.md")
        self.assertEqual(d["full"], str(card))
        self.assertEqual(d["now"], "21:23")

    def test_legacy_stage_same_as_new(self):
        # B16：旧值“总负责人”和新值“项目负责人”在详情面板里显示一致
        old = self.detail(self.write_card("2026-12-03-A03-旧", 任务="旧", 当前环节="总负责人"))
        new = self.detail(self.write_card("2026-12-03-A04-新", 任务="新", 当前环节="项目负责人"))
        for d in (old, new):
            self.assertEqual(d["kind"], "ok")
            self.assertEqual(d["fields"]["当前环节"], "项目负责人")
            self.assertEqual((d["fieldErr"], d["errors"]), ({}, []))
        self.assertEqual(self.model()["roles"][0][:2], ["项目负责人", "项"])

    def test_ops_role_card(self):
        # B34：运营岗位的卡能打开详情面板；头像首字表由 build.ROLE_INITIAL 注入，含运营岗位
        d = self.detail(self.write_card("2026-12-03-A05-审", 任务="审", 当前环节="审核", 返工次数="2"))
        self.assertEqual(d["kind"], "ok")
        self.assertEqual(d["fields"]["当前环节"], "审核")
        self.assertEqual((d["fieldErr"], d["errors"]), ({}, []))
        self.assertEqual(d["stuck"], "已返工 2 次")
        ri = {r[0]: r[1] for r in self.model()["roles"]}
        self.assertEqual(ri, build.ROLE_INITIAL)
        self.assertEqual(ri["审核"], "审")

    def test_timeline_parsed_same_as_static(self):
        path = self.write_card("2026-12-03-A06-线", 任务="线")
        path.write_text(card_text(任务="线").replace("正文\n", "- 12-07 09:00 项目负责人 → 工程师：派活\n- 12-07 10:00 测试：返工，<b>不对</b>\n"), encoding="utf-8")
        d = self.detail(path)
        self.assertEqual([(e["kind"], e["text"], e["tone"]) for e in d["tl"]], [("say", "返工，<b>不对</b>", "red"), ("hand", "派活", "")])
        static = self.static_model()["details"][str(path)]
        self.assertEqual(d["tl"], static["tl"])
        for k in ("p", "n", "errors", "fields", "fieldErr", "stuck", "done", "ago", "stale", "body", "raw", "kind"):
            self.assertEqual(d[k], static[k], k)

    def test_sibling_files_names_and_mtime_only(self):
        folder = self.proj / "2026-12-01-A01-甲"
        os.utime(folder / "开发说明.md", (datetime(2026, 12, 5, 11, 0).timestamp(),) * 2)
        (folder / "任务包.md").write_text("TOP-SECRET-CONTENT", encoding="utf-8")
        os.utime(folder / "任务包.md", (datetime(2026, 12, 1, 10, 20).timestamp(),) * 2)
        (folder / ".DS_Store").write_bytes(b"x")
        (folder / "子目录").mkdir()
        (folder / "链接.md").symlink_to(self.outside / "secret.txt")
        status, _, body = self.get(self.url(str(folder / "状态.md")))
        self.assertEqual(status, 200)
        self.assertNotIn(b"TOP-SECRET-CONTENT", body)
        self.assertNotIn(b"secret", body)
        d = json.loads(body)
        self.assertEqual(d["files"], [{"name": "任务包.md", "mt": "12-01 10:20"}, {"name": "开发说明.md", "mt": "12-05 11:00"}])
        self.assertEqual(self.detail(self.proj / "2026-12-02-A02-乙" / "状态.md")["files"], [])

    def test_stuck_and_wait_use_board_rules(self):
        path = self.write_card("2026-12-03-A03-丙", 任务="丙", 状态="返工中", 返工次数="2", 更新时间="2026-12-02 09:30")
        d = self.detail(path)
        card = build.read_card(path)
        self.assertEqual(d["stuck"], " · ".join(build.stuck_reasons(card, NOW, 3)))
        self.assertEqual(d["stuck"], "已返工 2 次 · 5 天没更新")
        self.assertTrue(d["stale"])
        self.assertEqual(d["ago"], "5 天前")
        # 正好 3 天不算卡住；已完成不算卡住
        self.assertEqual(self.detail(self.write_card("x1", 更新时间="2026-12-04 21:23"))["stuck"], "")
        done = self.detail(self.write_card("x2", 状态="已完成", 返工次数="3", 更新时间="2026-11-01 10:00", 等你决定="还写着"))
        self.assertEqual((done["stuck"], done["done"], done["stale"]), ("", True, False))
        self.assertEqual(done["fields"]["等你决定"], "还写着")

    def test_format_errors_same_as_board(self):
        path = self.write_card("2026-12-04-A04-错", 状态="做完了", 返工次数="两次", 档位="中等")
        d = self.detail(path)
        self.assertEqual(d["kind"], "ok")
        self.assertEqual(d["errors"], build.read_card(path).errors)
        self.assertEqual(d["fieldErr"], {"状态": "不在可选范围", "返工次数": "不是整数", "档位": "不在可选范围"})
        self.assertEqual(d["stuck"], "")
        # 缺字段
        path.write_text("---\n项目: Meadow\n任务: 错\n当前环节: 工程师\n状态: 进行中\n返工次数: 2\n等你决定: 无\n---\n\n- 记录\n", encoding="utf-8")
        d = self.detail(path)
        self.assertEqual(d["errors"], ["缺少字段：档位、更新时间"])
        self.assertEqual(d["fieldErr"], {"档位": "缺失", "更新时间": "缺失"})
        self.assertEqual((d["stuck"], d["ago"]), ("", ""))
        self.assertEqual(d["body"], "- 记录")

    def test_no_front_matter_returns_raw(self):
        path = self.proj / "2026-12-05-A05-原文" / "状态.md"
        path.parent.mkdir()
        path.write_text("项目: Birch\n档位 中\n", encoding="utf-8")
        (path.parent / "任务包.md").write_text("x", encoding="utf-8")
        d = self.detail(path)
        self.assertEqual(d["kind"], "raw")
        self.assertEqual(d["raw"], "项目: Birch\n档位 中\n")
        self.assertEqual(d["errors"], ["开头缺少 --- 包住的字段区"])
        self.assertEqual((d["p"], d["n"]), ("Meadow", "2026-12-05-A05-原文"))  # 项目用配置名，任务用文件夹名
        self.assertEqual([f["name"] for f in d["files"]], ["任务包.md"])
        path.write_text("", encoding="utf-8")
        d = self.detail(path)
        self.assertEqual((d["kind"], d["raw"], d["errors"]), ("raw", "", ["文件为空"]))

    def test_loose_card_same_as_static(self):
        # B62：少了开头 ---、更新时间只有日期的卡，/data 和 /detail 都当正常卡，和静态页同一份结果
        path = self.proj / "2026-12-05-A07-宽松" / "状态.md"
        path.parent.mkdir()
        path.write_text(card_text(任务="宽松", 更新时间="2026-12-03").split("---\n", 1)[1] + "\n- 12-03 09:00 工程师：开工\n", encoding="utf-8")
        self.assertFalse(path.read_text(encoding="utf-8").startswith("---"))
        data = json.loads(self.get("/data")[2])
        static = self.static_model()
        self.assertEqual(data["problems"], [])
        self.assertEqual(static["problems"], [])
        (t,) = [t for t in data["tasks"] if t["n"] == "宽松"]
        (st,) = [t for t in static["tasks"] if t["n"] == "宽松"]
        self.assertEqual({k: v for k, v in t.items() if k != "href"}, {k: v for k, v in st.items() if k != "href"})
        self.assertEqual((t["u"], t["days"], t["stale"]), ("2026-12-03", 4, True))
        d = self.detail(path)
        self.assertEqual((d["kind"], d["errors"], d["fieldErr"], d["stuck"]), ("ok", [], {}, "4 天没更新"))
        self.assertEqual(d["body"], "正文\n\n- 12-03 09:00 工程师：开工")
        sd = static["details"][str(path)]
        self.assertEqual({k: d[k] for k in ("kind", "errors", "fieldErr", "stuck", "body", "fields", "tl")},
                         {k: sd[k] for k in ("kind", "errors", "fieldErr", "stuck", "body", "fields", "tl")})
        # 没有收尾 --- 的仍按原文显示并报错
        path.write_text(path.read_text(encoding="utf-8").replace("---\n", ""), encoding="utf-8")
        d = self.detail(path)
        self.assertEqual((d["kind"], d["errors"]), ("raw", ["开头缺少 --- 包住的字段区"]))

    def test_read_failure(self):
        path = self.proj / "2026-12-06-A06-坏" / "状态.md"
        path.parent.mkdir()
        path.write_bytes(b"\xff\xfe\x00---\n")
        (path.parent / "任务包.md").write_text("x", encoding="utf-8")
        d = self.detail(path)
        self.assertEqual(d["kind"], "readfail")
        self.assertEqual(d["errors"], ["读取失败：不是 UTF-8 文本"])
        self.assertEqual((d["files"], d["body"], d["raw"]), ([], "", ""))

    def test_deleted_card_is_404(self):
        path = self.write_card("2026-12-07-A07-删")
        self.assertEqual(self.get(self.url(str(path)))[0], 200)
        path.unlink()
        self.assertEqual(self.get(self.url(str(path)))[0], 404)

    def test_same_allow_rules_as_card(self):
        card = self.proj / "2026-12-01-A01-甲" / "状态.md"
        bad = [
            self.url(str(self.proj) + "/../outside/状态.md"),
            self.url(str(card.parent) + "/../../outside/状态.md"),
            self.url("/etc/passwd"), self.url(str(self.outside / "状态.md")), self.url(str(self.config_path)),
            self.url("proj/2026-12-01-A01-甲/状态.md"), self.url("../outside/状态.md"),
            "/detail?path=" + quote(quote(str(card), safe=""), safe=""),
            "/detail?path=" + quote(str(self.proj), safe="") + "%2f%2e%2e%2foutside%2f%E7%8A%B6%E6%80%81.md",
            "/detail?path=" + quote(str(card), safe="") + "%00",
            self.url(str(card.parent / "开发说明.md")), self.url(str(card.parent)),
            "/detail", "/detail?path=", self.url(str(card)) + "&path=" + quote(str(card), safe=""),
        ]
        evil = self.proj / "2026-12-08-A08-链接" / "状态.md"
        evil.parent.mkdir()
        evil.symlink_to(self.outside / "状态.md")
        bad.append(self.url(str(evil)))
        (self.proj / "link-out").symlink_to(self.outside, target_is_directory=True)
        bad.append(self.url(str(self.proj / "link-out" / "状态.md")))
        for path in bad:
            status, _, body = self.get(path)
            self.assertEqual(status, 404, path)
            self.assertNotIn(b"secret", body)
            self.assertNotIn("外面".encode(), body)
        self.assertEqual(self.get(self.url(str(card)), host="evil.example")[0], 403)
        self.assertEqual(self.get(self.url(str(card)), host=f"evil.example:{self.port}")[0], 403)
        self.assertEqual(self.get(self.url(str(card)), host=f"localhost:{self.port}")[0], 200)

    def test_read_only(self):
        card = self.proj / "2026-12-01-A01-甲" / "状态.md"
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", self.url(str(card)), body=b"x")
        self.assertEqual(conn.getresponse().status, 501)
        conn.close()


class PanelPageTest(ServeBase):
    def test_card_names_cannot_break_out_of_script(self):
        self.write_card("2026-12-09-A09-坏名", 任务="</script><img src=x onerror=alert(1)>")
        page = self.get("/")[2].decode()
        self.assertNotIn("</script><img", page)
        self.assertIn("\\u003c/script\\u003e", page)
        self.assertIn("</script><img src=x onerror=alert(1)>", [t["n"] for t in model_of(page)["tasks"]])

    def test_body_children_do_not_shrink(self):
        # 详情正文是 column flex + overflow:auto，子项（字段格、时间线、文件列表）不许被压扁
        self.assertIn(".dbody>*{flex:none}", build.CSS)

    def test_done_card_rework_not_red(self):
        self.assertIn("hot=rw>=2&&!d.done", build.CORE_JS)

    def test_no_external_resources(self):
        page = self.get("/")[2].decode()
        self.assertIsNone(re.search(r"<(script|img|iframe)[^>]*\ssrc=", page))
        self.assertEqual(page.count("<link"), 1)
        self.assertIsNone(re.search(r"url\(\s*['\"]?https?:", page))
        self.assertNotIn("@import", page)

    def test_static_mode_reads_no_server(self):
        # 静态模式：详情从页面里嵌的数据取，不发请求、不轮询（页面脚本按 mode 分支）
        self.assertEqual(model_of(self.static_html())["mode"], "static")
        self.assertIn("var D=JSON.parse(document.getElementById('board-data').textContent),LIVE=D.mode==='live'", build.PAGE_JS)
        self.assertIn("function loadDetail(path,refresh){if(!LIVE)return;", build.PAGE_JS)
        self.assertIn("if(LIVE){var busy=false", build.PAGE_JS)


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
        self.assertEqual(out.count("<script>"), 2)  # head 里的主题脚本 + 页面脚本（数据另在 type="application/json" 里）

    def test_favicon_inline_in_both_modes(self):
        out = build.render([], [], {"stale_days": 3, "projects": []}, NOW, [])
        head = out.split("</head>", 1)[0]
        self.assertEqual(head.count('<link rel="icon"'), 1)
        self.assertIn('href="data:image/svg+xml,', head)
        self.assertEqual(out.count("<link"), 1)  # 只有图标这一个 link，不引用外部样式
        self.assertIsNone(re.search(r"https?://", out))  # SVG 的 xmlns 已百分号编码
        svg = unquote(build.FAVICON_LINK.split("data:image/svg+xml,", 1)[1].split('"', 1)[0])
        # 定稿方案 C（B43）：深色圆角底、左上橙点、6 白点、2 灰点，与页面 LOGO 同色
        self.assertIn('<rect width="100" height="100" rx="22" fill="#161618"/>', svg)
        self.assertEqual(svg.count('fill="#ff9500"'), 1)
        self.assertEqual(svg.count('fill="#ffffff"'), 6)
        self.assertEqual(svg.count('fill="#5c5c60"'), 2)
        self.assertEqual(svg.count("<rect"), 1)
        self.assertEqual(svg.count("<circle"), 9)


class FaviconLiveTest(ServeBase):
    def test_live_page_has_same_favicon(self):
        page = self.get("/")[2].decode()
        self.assertEqual(page.count(build.FAVICON_LINK), 1)
        self.assertLess(page.index(build.FAVICON_LINK), page.index("</head>"))


if __name__ == "__main__":
    unittest.main()

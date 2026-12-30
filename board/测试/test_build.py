"""board/build.py 的单元测试（只用标准库）。

    python3 -m unittest discover -s board/测试 -v

不写 board/看板.html：直接调用 render() / board_model()，状态卡放在临时目录。
页面脚本（B50 起三栏都由脚本画）用 node + 假 DOM 跑，见 假页面.py；本机没有 node 时这部分跳过。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build  # noqa: E402
import 假页面  # noqa: E402

NOW = datetime(2026, 12, 7, 21, 23)
FIELDS = {"项目": "Meadow", "任务": "任务", "档位": "中", "当前环节": "工程师", "状态": "进行中", "返工次数": "0", "等你决定": "无", "更新时间": "2026-12-07 10:00"}


F = "。这里只写岗位名（例如“项目负责人”“运维”）；等你拍板的事写进“等你决定”，卡住的原因写进进展记录"  # B58：当前环节写错时报错后面的改法


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def card(self, folder: str, source: str = "Meadow", **over) -> build.Card:
        fields = dict(FIELDS, **over)
        path = self.root / folder / "状态.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("---\n" + "".join(f"{k}: {v}\n" for k, v in fields.items() if v is not None) + "---\n", encoding="utf-8")
        return build.read_card(path, source)

    def render(self, cards, config=None, missing=()):
        config = config or {"stale_days": 3, "projects": [{"name": "Meadow", "path": str(self.root)}]}
        good = [c for c in cards if not c.errors]
        bad = [c for c in cards if c.errors]
        return build.render(good, bad, config, NOW, list(missing))


class InitialsTest(unittest.TestCase):
    def test_same_first_letter_uses_two(self):
        got = build.project_initials(["Meadow", "Marble", "Birch", "官网", "官方"])
        self.assertEqual(got, {"Meadow": "Me", "Marble": "Ma", "Birch": "B", "官网": "官网", "官方": "官方"})

    def test_case_insensitive(self):
        self.assertEqual(build.project_initials(["meadow", "Marble"]), {"meadow": "Me", "Marble": "Ma"})

    def test_unique_first(self):
        self.assertEqual(build.project_initials(["Meadow", "Driftwood"]), {"Meadow": "M", "Driftwood": "D"})


class ValidationTest(Base):
    def test_stage_fix_from_role_list(self):
        # B58：当前环节写错时给改法；岗位数来自 STAGES，例子里的岗位名来自 SECTOR_ROLES，不写死
        msg = self.card("s1", 当前环节="等测试回话（Meadow 首页）").errors[0]
        self.assertEqual(msg, f"当前环节「等测试回话（Meadow 首页）」不是 {len(build.STAGES)} 个岗位之一。{build.STAGE_FIX}")
        self.assertIn(f"“{build.LEAD_ROLE[0]}”“{build.SECTOR_ROLES[0][1][-1][0]}”", build.STAGE_FIX)
        self.assertIn("等你决定", build.STAGE_FIX)
        self.assertIn("进展记录", build.STAGE_FIX)
        self.assertIn(f"“{build.LEAD_ROLE[0]}”“{build.SECTOR_ROLES[0][1][-1][0]}”", build.STAGE_HINT)
        # 换一份岗位名单，文案跟着变
        with mock.patch.object(build, "STAGES", build.STAGES + ["占位岗"]):
            self.assertIn("不是 13 个岗位之一", self.card("s2", 当前环节="卡住（等 Birch 日志）").errors[0])

    def test_missing_stage_hint_only_when_stage_missing(self):
        self.assertEqual(self.card("m1", 任务=None, 当前环节=None).errors, [f"缺少字段：任务、当前环节。{build.STAGE_HINT}"])
        self.assertEqual(self.card("m2", 任务=None).errors, ["缺少字段：任务"])
        self.assertEqual(self.card("m3", 当前环节="").errors, [f"缺少字段：当前环节。{build.STAGE_HINT}"])

    def test_messages(self):
        self.assertEqual(self.card("a", 档位="中等").errors, ["档位 写成了「中等」，应为 小 / 中 / 大"])
        self.assertEqual(self.card("b", 当前环节=None).errors, ["缺少字段：当前环节。当前环节只写岗位名（例如“项目负责人”“运维”）"])
        self.assertEqual(self.card("c", 更新时间="12月6日").errors, ["更新时间 格式不对：「12月6日」，应为 YYYY-MM-DD HH:MM"])
        self.assertEqual(self.card("d", 状态="暂停").errors, ["状态 取值「暂停」不在可选范围内"])
        self.assertEqual(self.card("e", 返工次数="两次").errors, ["返工次数 不是整数：「两次」"])
        self.assertEqual(self.card("f", 当前环节="前端").errors, ["当前环节「前端」不是 12 个岗位之一"+F])
        self.assertEqual(self.card("g", 项目=None, 任务=None).errors, ["缺少字段：项目、任务"])
        empty = self.root / "h" / "状态.md"
        empty.parent.mkdir()
        empty.write_text("\n", encoding="utf-8")
        self.assertEqual(build.read_card(empty).errors, ["文件为空"])

    def test_field_errors_follow_errors(self):
        # 详情面板标红用的字段 → 短原因，和 errors 在同一处写入
        self.assertEqual(self.card("a", 档位="中等").field_errors, {"档位": "不在可选范围"})
        self.assertEqual(self.card("b", 当前环节=None, 更新时间=None).field_errors, {"当前环节": "缺失", "更新时间": "缺失"})
        self.assertEqual(self.card("c", 更新时间="12月6日").field_errors, {"更新时间": "格式不对"})
        self.assertEqual(self.card("d", 状态="暂停", 返工次数="两次").field_errors, {"状态": "不在可选范围", "返工次数": "不是整数"})
        self.assertEqual(self.card("e", 当前环节="前端").field_errors, {"当前环节": "不是岗位之一"})
        self.assertEqual(self.card("f").field_errors, {})

    def test_ago_text(self):
        self.assertEqual([build.ago_text(m) for m in (0, 59, 60, 1439, 1440, 7200)],
                         ["1 分钟前", "59 分钟前", "1 小时前", "23 小时前", "1 天前", "5 天前"])

    def test_stuck_rule_unchanged(self):
        # 返工 ≥ 2，或超过 stale_days 天未更新（天数 = 相差的整天数，向下取整；kk 拍板：正好 3 天不算）
        self.assertEqual(build.stuck_reasons(self.card("a", 返工次数="2"), NOW, 3), ["已返工 2 次"])
        self.assertEqual(build.stuck_reasons(self.card("b", 更新时间="2026-12-04 21:23"), NOW, 3), [])  # 正好 3 天
        self.assertEqual(build.stuck_reasons(self.card("c", 更新时间="2026-12-04 21:24"), NOW, 3), [])
        self.assertEqual(build.stuck_reasons(self.card("d", 状态="已完成", 返工次数="5"), NOW, 3), [])

    def test_stale_boundary(self):
        # 3 天多 1 分钟：整天数仍是 3，不算卡住；满 4 天才算
        self.assertEqual(build.stuck_reasons(self.card("e", 更新时间="2026-12-04 21:22"), NOW, 3), [])
        self.assertEqual(build.stuck_reasons(self.card("f", 更新时间="2026-12-03 21:24"), NOW, 3), [])  # 3 天 23 小时 59 分
        self.assertEqual(build.stuck_reasons(self.card("g", 更新时间="2026-12-03 21:23"), NOW, 3), ["4 天没更新"])  # 正好 4 天
        self.assertEqual(build.stuck_reasons(self.card("h", 更新时间="2026-12-04 21:23", 返工次数="2"), NOW, 3), ["已返工 2 次"])


class LooseFormatTest(Base):
    """B62：两种意思清楚的常见写法照常认——字段区少了开头那行 ---、更新时间只写了日期。"""

    BODY = "\n- 12-07 10:00 项目负责人 → 工程师：派开发\n"

    def raw(self, folder: str, text: str) -> build.Card:
        path = self.root / folder / "状态.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return build.read_card(path, "Meadow")

    def lines(self, **over) -> str:
        return "".join(f"{k}: {v}\n" for k, v in dict(FIELDS, **over).items() if v is not None)

    def test_missing_opening_fence_ok(self):
        card = self.raw("a", self.lines() + "---\n" + self.BODY)
        self.assertEqual(card.errors, [])
        self.assertEqual(card.fields, FIELDS)
        self.assertEqual(card.updated, datetime(2026, 12, 7, 10, 0))
        self.assertEqual(build.split_body(card.text), self.BODY.strip("\n"))
        # 和标准写法读出来的一样
        std = self.raw("b", "---\n" + self.lines() + "---\n" + self.BODY)
        self.assertEqual((std.errors, std.fields, build.split_body(std.text)), ([], card.fields, build.split_body(card.text)))
        # BOM、开头空行、全角冒号、值里带冒号都不影响
        card = self.raw("c", "\ufeff\n\n" + self.lines(等你决定="选A：还是B 12:30").replace("项目: ", "项目：") + "---\n")
        self.assertEqual((card.errors, card.fields["项目"], card.fields["等你决定"]), ([], "Meadow", "选A：还是B 12:30"))

    def test_missing_opening_fence_still_validates(self):
        self.assertEqual(self.raw("a", self.lines(档位="中等") + "---\n").errors, ["档位 写成了「中等」，应为 小 / 中 / 大"])
        self.assertEqual(self.raw("b", self.lines(任务=None) + "---\n").errors, ["缺少字段：任务"])

    def test_still_errors_without_field_block(self):
        no = ["开头缺少 --- 包住的字段区"]
        for name, text in [
            ("没有收尾", self.lines() + self.BODY),
            ("开头是正文", "这张卡记 Meadow 首页改版\n" + self.lines() + "---\n"),
            ("开头是标题", "# 状态：进行中\n" + self.lines() + "---\n"),
            ("开头是进展记录", "- 12-07 10:00 项目负责人：先记一条\n---\n"),
            ("字段中间夹正文", self.lines() + "下面是进展\n---\n"),
            ("字段中间夹空行", "项目: Meadow\n\n" + self.lines(项目=None) + "---\n"),
            ("只有一行分隔线", "---\n"),
            ("标准写法没有收尾", "---\n" + self.lines()),
        ]:
            with self.subTest(name):
                card = self.raw(name, text)
                self.assertEqual((card.errors, card.fields), (no, {}))
                self.assertEqual(build.split_body(card.text), "")

    def test_date_only_is_midnight(self):
        card = self.card("a", 更新时间="2026-12-06")
        self.assertEqual((card.errors, card.field_errors), ([], {}))
        self.assertEqual(card.updated, datetime(2026, 12, 6, 0, 0))
        self.assertEqual(card.fields["更新时间"], "2026-12-06")  # 字段原样显示，不补时分

    def test_other_time_spellings_still_error(self):
        for i, bad in enumerate(["12月6日", "2026/12/06", "2026-12-06 10点", "2026-12-06T10:00", "2026-13-01", "2026-12-6", "12-06 10:00", "昨天"]):
            with self.subTest(bad):
                card = self.card(f"t{i}", 更新时间=bad)
                self.assertEqual(card.errors, [f"更新时间 格式不对：「{bad}」，应为 YYYY-MM-DD HH:MM"])
                self.assertEqual(card.field_errors, {"更新时间": "格式不对"})

    def test_date_only_stale_counts_from_midnight(self):
        # NOW = 12-07 21:23，stale_days = 3：从当天 00:00 起算整天数
        self.assertEqual(build.stuck_reasons(self.card("a", 更新时间="2026-12-04"), NOW, 3), [])  # 3 天 21 小时
        self.assertEqual(build.stuck_reasons(self.card("b", 更新时间="2026-12-03"), NOW, 3), ["4 天没更新"])  # 4 天 21 小时
        # 边界：now 正好是 00:00 时满 4 个整天才算
        self.assertEqual(build.stuck_reasons(self.card("c", 更新时间="2026-12-03"), datetime(2026, 12, 6, 23, 59), 3), [])
        self.assertEqual(build.stuck_reasons(self.card("d", 更新时间="2026-12-03"), datetime(2026, 12, 7, 0, 0), 3), ["4 天没更新"])

    def test_both_not_in_bad_list(self):
        loose = self.raw("x", self.lines(任务="宽松", 更新时间="2026-12-03") + "---\n" + self.BODY)
        config = {"stale_days": 3, "projects": [{"name": "Meadow", "path": str(self.root)}]}
        m = build.board_model([loose], [], config, NOW, [])
        self.assertEqual(loose.errors, [])
        self.assertEqual(m["problems"], [])
        (t,) = m["tasks"]
        self.assertEqual((t["n"], t["u"], t["days"], t["ago"], t["stale"]), ("宽松", "2026-12-03", 4, "4 天前", True))
        d = build.detail_data(loose, loose.text, NOW, 3)
        self.assertEqual((d["kind"], d["errors"], d["fieldErr"], d["stuck"]), ("ok", [], {}, "4 天没更新"))
        self.assertEqual(d["body"], self.BODY.strip("\n"))
        self.assertEqual(len(d["tl"]), 1)


def model_of(page: str) -> dict:
    """从生成的页面里取出嵌进去的数据。"""
    raw = page.split('<script type="application/json" id="board-data">', 1)[1].split("</script>", 1)[0]
    return json.loads(raw)


class PageBase(Base):
    """B50：页面由脚本按数据画，测试分两层：board_model 的数据，和用 node + 假 DOM 跑出来的页面。"""

    def model(self, cards, config=None, missing=(), now=NOW, **kw):
        config = config or {"stale_days": 3, "projects": [{"name": "Meadow", "path": str(self.root)}]}
        good = [c for c in cards if not c.errors]
        bad = [c for c in cards if c.errors]
        return build.board_model(good, bad, config, now, list(missing), **kw)

    def page(self, cards, steps, config=None, missing=(), **kw):
        return 假页面.run_page(self, self.model(cards, config, missing), steps, **kw)["r"]


class RenderTest(PageBase):
    def test_escape_and_no_external(self):
        evil = '<img src=x onerror=alert(1)>"\''
        out = self.render([self.card("a", 任务=evil, 项目=evil, 状态="等你决定", 等你决定=evil)])
        self.assertNotIn("<img", out)
        self.assertIn("\\u003cimg src=x onerror=alert(1)\\u003e", out)
        self.assertIsNone(re.search(r"https?://", out))
        self.assertNotIn("innerHTML", out)  # 所有文字都走 textContent / 文本节点
        # 页面上它只是文字
        r = self.page([self.card("a", 任务=evil, 项目=evil, 状态="等你决定", 等你决定=evil)],
                      "return {img:document.querySelectorAll('img').length,name:txt($('.rname')),ask:txt($('.ask'))};")
        self.assertEqual(r, {"img": 0, "name": evil, "ask": evil})

    def test_project_names_in_script_are_safe(self):
        out = self.render([self.card("a", 项目="</script><b>x")])
        data = out.split('id="board-data">', 1)[1].split("</script>", 1)[0]
        self.assertNotIn("<", data)
        self.assertIn("\\u003c/script\\u003e", data)
        self.assertEqual(build.json_for_script("a\u2028b\u2029"), '"a\\u2028b\\u2029"')
        self.assertEqual(model_of(out)["tasks"][0]["p"], "</script><b>x")

    def test_localstorage_only_three_choices(self):
        out = self.render([self.card("a")])
        script = out.split('id="board-data">', 1)[1].split("<script>", 1)[1]
        # 三处写入：视图 / 项目 / 已完成范围存在 soloco-board，主题单独存在 soloco-board-theme（B26），
        # 被隐藏的项目名存在 soloco-board-hidden（B63，只在点开关时写，见 test_hidden.py）
        self.assertEqual(script.count("localStorage.setItem"), 3)
        self.assertEqual(script.count("localStorage.setItem(HK,"), 1)
        self.assertEqual(script.count("localStorage.setItem(K,"), 1)
        self.assertIn("localStorage.setItem('soloco-board-theme',t)", script)
        r = 假页面.run_page(self, self.model([self.card("a"), self.card("b", 状态="已完成")]),
                         "click($('.vbtn[data-v=\"done\"]'));click($('[data-act=\"range\"][data-r=\"7d\"]'));"
                         "click($('.psel[data-p=\"Meadow\"]'));return null;")
        self.assertEqual(set(r["store"]), {"soloco-board"})
        self.assertEqual(json.loads(r["store"]["soloco-board"]), {"view": "overview", "project": "Meadow", "range": "7d"})

    def test_waiting_row_shows_role_and_ask(self):
        r = self.page([self.card("a", 状态="等你决定", 当前环节="设计师", 等你决定="选 A 还是 B")],
                      "var row=$('#sec-wait a.row');return {role:txt(row.querySelector('.rrole')),ask:txt(row.querySelector('.ask'))};")
        self.assertEqual(r, {"role": "设设计师", "ask": "选 A 还是 B"})  # 首字头像 + 岗位名

    def test_stats_match_terminal_definition(self):
        cards = [
            self.card("a", 状态="等你决定", 返工次数="3"),   # 等你决定且卡住：只算等你决定
            self.card("b", 返工次数="2"),                     # 卡住
            self.card("c", 状态="已完成"),
        ]
        r = self.page(cards, "return {n:$$('.stat .n').map(txt),reason:txt($('#sec-wait .reason')),stuck:$$('#sec-stuck a.row').length,"
                             "side:$$('.vbtn[data-v=\"overview\"] .pill').map(txt)};")
        self.assertEqual(r["n"], ["1", "1", "2", "1"])
        self.assertEqual(r["reason"], "也卡住：已返工 3 次")
        self.assertEqual(r["stuck"], 1)
        self.assertEqual(r["side"], ["1", "1"])

    def test_missing_project(self):
        r = self.page([self.card("a")], "var b=byText('.psel','官网');click($('.errbtn'));"
                      "return {dis:b.disabled,title:b.getAttribute('title'),err:txt($('.erow.miss'))};", missing=[build.Missing("官网", "/nope/官网")])
        self.assertEqual(r["title"], "找不到路径：/nope/官网")
        self.assertTrue(r["dis"])
        self.assertEqual(r["err"], "找不到路径/nope/官网项目「官网」的目录不存在，检查配置里的路径")


class LegacyStageTest(PageBase):
    """B16：旧岗位名“总负责人”照常识别，按“项目负责人”显示和归列。"""

    def test_old_name_is_valid_and_normalized(self):
        old = self.card("a", 当前环节="总负责人")
        self.assertEqual(old.errors, [])
        self.assertEqual(old.field_errors, {})
        self.assertEqual(old.fields["当前环节"], "项目负责人")
        self.assertEqual(self.card("b", 当前环节="项目负责人").errors, [])

    def test_old_and_new_land_in_same_column(self):
        cards = [self.card("a", 任务="旧卡", 当前环节="总负责人"), self.card("b", 任务="新卡", 当前环节="项目负责人")]
        self.assertEqual({t["r"] for t in self.model(cards)["tasks"]}, {"项目负责人"})
        r = self.page(cards, "click($('.vbtn[data-v=\"stages\"]'));var c=$('.col[data-role=\"项目负责人\"]');"
                             "return {n:c.querySelectorAll('a.card .ctitle').map(txt).sort(),cnt:txt(c.querySelector('.ccnt')),"
                             "av:txt(c.querySelector('.av')),all:document.body.textContent.indexOf('总负责人')};")
        self.assertEqual(r, {"n": ["新卡", "旧卡"], "cnt": "2", "av": "项", "all": -1})
        self.assertNotIn("总负责人", self.render(cards))

    def test_old_name_waiting_shows_new_name(self):
        r = self.page([self.card("a", 当前环节="总负责人", 状态="等你决定", 等你决定="选 A 还是 B")],
                      "return txt($('#sec-wait .rrole'));")
        self.assertEqual(r, "项项目负责人")


class DoneStageTest(PageBase):
    """B29：状态为“已完成”时，当前环节写什么都放行；未完成或状态写错时照旧校验。"""

    def test_done_with_any_stage_is_valid(self):
        for i, stage in enumerate(("完成", "已完成", "—")):
            c = self.card(f"a{i}", 状态="已完成", 当前环节=stage)
            self.assertEqual(c.errors, [])
            self.assertEqual(c.field_errors, {})
            self.assertEqual(c.fields["当前环节"], stage)

    def test_open_with_done_stage_still_errors(self):
        c = self.card("b", 当前环节="完成")
        self.assertEqual(c.errors, ["当前环节「完成」不是 12 个岗位之一"+F])
        self.assertEqual(c.field_errors, {"当前环节": "不是岗位之一"})

    def test_bad_status_does_not_release_stage(self):
        c = self.card("c", 状态="完成了", 当前环节="完成")
        self.assertEqual(c.errors, ["当前环节「完成」不是 12 个岗位之一"+F, "状态 取值「完成了」不在可选范围内"])
        self.assertEqual(c.field_errors, {"当前环节": "不是岗位之一", "状态": "不在可选范围"})

    def test_done_card_listed_not_in_columns(self):
        cards = [self.card("a", 任务="做完了", 状态="已完成", 当前环节="完成并归档"), self.card("b", 任务="在做")]
        r = self.page(cards, "click($('.vbtn[data-v=\"stages\"]'));var w=$$('a.card .ctitle').map(txt);"
                             "click($('.vbtn[data-v=\"done\"]'));var row=$('a.drow');"
                             "return {wall:w,done:$$('a.drow .dl').map(txt),role:txt(row.querySelector('.rrole')),mid:txt(row.querySelector('.nw'))};")
        # 已完成卡不校验“当前环节”：不是岗位名时照样显示，首字取第一个字
        self.assertEqual(r, {"wall": ["在做"], "done": ["✓做完了"], "role": "完完成并归档", "mid": "中档"})


class WaitMismatchTest(PageBase):
    """B59：“等你决定”字段和状态对不上时也提示。判断只在 build.wait_info 一处，总览、左栏、卡片、详情用同一份结果。"""

    def cards(self):
        return [
            self.card("a", 任务="甲", 状态="进行中", 等你决定="要不要换数据库？"),   # 状态没改，字段写了问题：算
            self.card("b", 任务="乙", 状态="等你决定", 等你决定="无"),               # 状态是等你决定，字段写“无”：算，显示固定提示
            self.card("c", 任务="丙", 状态="已完成", 等你决定="还写着"),             # 已完成：不算，残留内容不提示
            self.card("d", 任务="丁", 状态="等你决定", 等你决定="选 A 还是 B"),      # 两边对得上：照旧
            self.card("e", 任务="戊", 状态="进行中", 等你决定="无"),                 # 普通进行中：不算
        ]

    def test_wait_info_single_rule(self):
        got = [build.wait_info(c) for c in self.cards()]
        self.assertEqual(got, [(True, "要不要换数据库？"), (True, build.WAIT_HINT), (False, ""), (True, "选 A 还是 B"), (False, "")])
        self.assertNotIn("无", build.WAIT_HINT)
        # 字段缺失（这张卡本身进“格式有误”）也不显示空白；返工中写了问题同样算
        self.assertEqual(build.wait_info(self.card("f", 状态="等你决定", 等你决定=None)), (True, build.WAIT_HINT))
        self.assertEqual(build.wait_info(self.card("g", 状态="返工中", 等你决定="先修哪个")), (True, "先修哪个"))

    def test_no_ask_spellings(self):
        # 去掉首尾空白和结尾标点（。.！!）后是这些写法之一（不分大小写）都当成没有内容
        for v in (None, "", "  ", "无", " 无 ", "无。", "无.", "无！", "无!", "暂无", "暂无。", "没有", "没有了。", "-", "—", "/",
                  "N/A", "n/a", "N/a.", "none", "None", "NONE!", "。", "无 。"):
            self.assertFalse(build.has_ask(v), repr(v))
            self.assertEqual(build.wait_info(self.card("p", 状态="进行中", 等你决定=v)), (False, ""), repr(v))
        self.assertEqual(build.wait_info(self.card("q", 状态="等你决定", 等你决定="暂无。")), (True, build.WAIT_HINT))
        for v in ("无法登录，要不要回滚？", "没有预算了，砍哪块", "选 A 还是 B", "A/B", "none of them?", "要不要换数据库。", "？"):
            self.assertTrue(build.has_ask(v), v)
            self.assertEqual(build.wait_info(self.card("r", 状态="进行中", 等你决定=v)), (True, v), v)

    def test_model_and_detail_agree(self):
        m = self.model(self.cards())
        by = {t["n"]: t for t in m["tasks"]}
        self.assertEqual({n: (t["wait"], t["ask"]) for n, t in by.items()}, {
            "甲": (True, "要不要换数据库？"), "乙": (True, build.WAIT_HINT), "丙": (False, ""),
            "丁": (True, "选 A 还是 B"), "戊": (False, "")})
        for n, t in by.items():  # 详情和卡片是同一份结果
            d = m["details"][t["k"]]
            self.assertEqual((d["wait"], d["ask"]), (t["wait"], t["ask"]), n)
        self.assertEqual(m["details"][by["丙"]["k"]]["fields"]["等你决定"], "还写着")  # 字段原文照常给，只是不提示

    def test_page_overview_side_card_detail_agree(self):
        steps = ("var o={};o.stat=txt($('.stat .n'));o.sh=txt($('[data-num=\"sh-w\"]'));o.side=$$('.vbtn[data-v=\"overview\"] .pill').map(txt);"
                 "o.rows=$$('#sec-wait a.row').map(function(r){return txt(r.querySelector('.rname'))+'|'+txt(r.querySelector('.ask'));}).sort();"
                 "o.proj=$$('.pill.sm').map(function(e){return e.className+'='+txt(e);});"
                 "o.det={};['甲','乙'].forEach(function(n){click(byText('#sec-wait a.row',n));o.det[n]=txt($('.dwait .q'));});"
                 "click($('.vbtn[data-v=\"stages\"]'));o.mk={};o.dw={};['甲','乙','丙','丁','戊'].forEach(function(n){var c=byText('a.card',n);"
                 "if(!c){o.mk[n]=null;return;}var k=c.querySelector('.mk');o.mk[n]=k?txt(k):'';click(c);o.dw[n]=$('.dwait')?txt($('.dwait .q')):'';});return o;")
        r = self.page(self.cards(), steps)
        self.assertEqual((r["stat"], r["sh"], r["side"]), ("3", "3", ["3"]))
        self.assertEqual(r["rows"], sorted(["甲|要不要换数据库？", "乙|" + build.WAIT_HINT, "丁|选 A 还是 B"]))
        self.assertEqual(r["proj"], ["pill sm w=3"])
        self.assertEqual(r["det"], {"甲": "要不要换数据库？", "乙": build.WAIT_HINT})
        self.assertEqual(r["mk"], {"甲": "等你决定", "乙": "等你决定", "丙": None, "丁": "等你决定", "戊": ""})
        self.assertEqual(r["dw"], {"甲": "要不要换数据库？", "乙": build.WAIT_HINT, "丁": "选 A 还是 B", "戊": ""})

    def test_done_card_detail_has_no_wait_block(self):
        r = self.page([self.card("c", 任务="丙", 状态="已完成", 等你决定="还写着")],
                      "var n=txt($('.stat .n'));click($('.vbtn[data-v=\"done\"]'));click(byText('a','丙'));return {open:!!$('.det'),wait:!!$('.dwait'),n:n};")
        self.assertEqual(r, {"open": True, "wait": False, "n": "0"})

    def test_wait_card_not_counted_stuck(self):
        # 字段有内容、状态没改、又返工 2 次：只算等你决定（和状态写对时一样），卡片标“也卡住”
        r = self.page([self.card("a", 任务="甲", 返工次数="2", 等你决定="要不要换数据库？")],
                      "var o={n:$$('.stat .n').map(txt).slice(0,2),stuck:$$('#sec-stuck a.row').length,reason:txt($('#sec-wait .reason'))};"
                      "click($('.vbtn[data-v=\"stages\"]'));o.mk=txt($('a.card .mk'));return o;")
        self.assertEqual(r, {"n": ["1", "0"], "stuck": 0, "reason": "也卡住：已返工 2 次", "mk": "等你决定 · 也卡住"})

    def test_page_script_does_not_judge_again(self):
        # 页面脚本不再自己看字段和“无”，只用数据里的 wait / ask
        page = build.render([], [], {"projects": []}, NOW, [])
        self.assertNotIn("!=='无'", page)
        self.assertNotIn("f['等你决定']", page)
        self.assertIn("d.wait", page)


class SectorTest(PageBase):
    """B34：运营板块的 5 个岗位；B50 起卡片墙按当前范围（全部 / 某个项目）里有卡的板块分组。"""

    OPS = ["用户运营", "内容运营", "活动运营", "数据运营", "审核"]
    WALL = ("var g=$$('.grp').map(function(s){return {label:s.querySelector('.glabel')?s.querySelector('.glabel span').textContent:null,"
            "cols:s.querySelectorAll('.col').map(function(c){return c.getAttribute('data-role');}),"
            "empty:s.querySelectorAll('.col.e').map(function(c){return c.getAttribute('data-role');})};});")

    def wall(self, cards, config=None, proj=None):
        go = f"click($('.psel[data-p={json.dumps(proj, ensure_ascii=False)}]'));" if proj else "click($('.vbtn[data-v=\"stages\"]'));"
        return self.page(cards, go + self.WALL + "return g;", config)

    def test_stage_list_single_source(self):
        self.assertEqual(build.STAGES, ["项目负责人", "产品经理", "设计师", "架构师", "工程师", "测试", "运维"] + self.OPS)
        self.assertEqual([r for _, rs in build.SECTORS for r in rs], build.STAGES[1:])
        self.assertEqual(list(build.ROLE_INITIAL), build.STAGES)
        self.assertEqual([build.ROLE_INITIAL[r] for r in self.OPS], ["用", "内", "活", "数", "审"])
        m = self.model([self.card("a")])
        self.assertEqual([r[0] for r in m["roles"]], build.STAGES)
        self.assertEqual({r[0]: r[1] for r in m["roles"]}, build.ROLE_INITIAL)  # 页面头像首字也来自这一处
        self.assertEqual(m["sectors"], [[n, rs] for n, rs in build.SECTORS])

    def test_ops_roles_pass_validation(self):
        for i, role in enumerate(self.OPS):
            self.assertEqual(self.card(f"o{i}", 当前环节=role).errors, [], role)

    def test_other_names_still_rejected(self):
        for i, role in enumerate(["运营", "前端", "审核员", "用户"]):
            self.assertEqual(self.card(f"x{i}", 当前环节=role).errors, [f"当前环节「{role}」不是 12 个岗位之一"+F], role)

    def test_dev_only_one_group_no_label(self):
        g = self.wall([self.card("a"), self.card("b", 当前环节="项目负责人", 状态="等你决定", 等你决定="选")])
        self.assertEqual(g, [{"label": None, "cols": build.STAGES[:7], "empty": ["产品经理", "设计师", "架构师", "测试", "运维"]}])

    def test_no_open_cards_message(self):
        r = self.page([self.card("a", 状态="已完成")], "click($('.vbtn[data-v=\"stages\"]'));return {box:txt($('.ct .box')),cols:$$('.col').length};")
        self.assertEqual(r, {"box": "没有未完成的任务。", "cols": 0})

    def test_both_sectors_two_groups(self):
        g = self.wall([
            self.card("a"),
            self.card("b", 当前环节="审核", 返工次数="2"),
            self.card("c", 当前环节="用户运营", 状态="等你决定", 等你决定="选哪个"),
        ])
        self.assertEqual([x["label"] for x in g], ["开发板块", "运营板块"])
        self.assertEqual(g[0]["cols"] + g[1]["cols"], build.STAGES[:7] + [build.LEAD] + self.OPS)  # B53：两组最前各一列项目负责人
        self.assertEqual(g[1]["empty"], ["项目负责人", "内容运营", "活动运营", "数据运营"])  # 没挂到运营的负责人卡：照常一列空列

    def test_ops_only_shows_lead_plus_ops(self):
        g = self.wall([self.card("a", 当前环节="内容运营"), self.card("b", 当前环节="项目负责人")])
        self.assertEqual(g, [{"label": None, "cols": ["项目负责人"] + self.OPS, "empty": ["用户运营", "活动运营", "数据运营", "审核"]}])

    def test_sector_detection(self):
        # 已完成卡写“完成”不算任何板块；已完成卡写运营岗位名算运营
        m = self.model([self.card("a", 当前环节="项目负责人"), self.card("b", 当前环节="完成", 状态="已完成"),
                        self.card("c", 当前环节="审核", 状态="已完成"), self.card("d", 当前环节="测试")])
        # B53：项目负责人卡没有进展记录、项目里两个板块都有卡 → 归开发
        self.assertEqual([t["sec"] for t in m["tasks"]], ["开发", "", "运营", "开发"])

    def test_groups_follow_selected_project(self):
        # 设计稿：只有一个板块有卡时只显示该板块。切到只有开发卡的项目时只有一组；“全部”时两组
        config = {"stale_days": 3, "projects": [{"name": "Meadow", "path": str(self.root)}, {"name": "Birch", "path": str(self.root)}]}
        cards = [self.card("a"), self.card("b", 项目="Birch", 当前环节="审核")]
        self.assertEqual([x["label"] for x in self.wall(cards, config)], ["开发板块", "运营板块"])
        self.assertEqual([x["cols"][:2] for x in self.wall(cards, config, "Meadow")], [["项目负责人", "产品经理"]])
        self.assertEqual([x["cols"][:2] for x in self.wall(cards, config, "Birch")], [["项目负责人", "用户运营"]])

    def test_mixed_dataset(self):
        data = Path(__file__).resolve().parent / "数据" / "mixed" / "config.json"
        config = build.load_config(data)
        cards, missing = build.scan(config, data)
        good = [c for c in cards if not c.errors]
        bad = [c for c in cards if c.errors]
        self.assertEqual([c.errors for c in bad], [["当前环节「前端」不是 12 个岗位之一"+F]])
        roles = {c.fields["当前环节"] for c in good}
        self.assertTrue(set(self.OPS) <= roles)
        m = build.board_model(good, bad, config, NOW, missing)
        r = 假页面.run_page(self, m, "click($('.vbtn[data-v=\"stages\"]'));" + self.WALL + "return g.map(function(x){return x.label;});")["r"]
        self.assertEqual(r, ["开发板块", "运营板块"])
        # B53：两张项目负责人卡，一张靠同项目只有开发卡挂开发，一张靠进展记录挂运营
        self.assertEqual({t["n"]: t["sec"] for t in m["tasks"] if t["r"] == build.LEAD and not t["done"]},
                         {"数据源接入规范": "开发", "社群分层复盘": "运营"})


class LeadSectorTest(PageBase):
    """B53：项目负责人卡按场景挂到开发或运营板块（只靠推断：进展记录 → 同项目其他卡 → 归开发），每张卡只出现一次。"""

    WALL = SectorTest.WALL

    def lead(self, folder: str, body: str = "", **over) -> build.Card:
        c = self.card(folder, **dict({"任务": folder, "当前环节": "项目负责人"}, **over))
        if body:
            c.path.write_text(c.path.read_text(encoding="utf-8") + "\n" + body + "\n", encoding="utf-8")
            c = build.read_card(c.path, c.source)
        return c

    def secs(self, cards, config=None):
        return {t["n"]: t["sec"] for t in self.model(cards, config)["tasks"]}

    def test_function_steps(self):
        tl = lambda body: build.parse_timeline(body, NOW)
        f = build.lead_sector
        self.assertEqual(f(tl("12-07 10:00 工程师 → 项目负责人：交回"), {"运营"}), "开发")  # 第 1 步：记录压过项目
        self.assertEqual(f(tl("12-07 10:00 项目负责人 → 用户运营：派活"), {"开发"}), "运营")  # 交接先看“交给谁”
        self.assertEqual(f(tl("12-07 10:00 审核 → 项目负责人：交回"), set()), "运营")  # 交给负责人时看“谁交的”
        self.assertEqual(f(tl("12-07 10:00 内容运营：写好了"), set()), "运营")  # 发言
        # 从新往旧：最新一条可用的说了算；只有负责人自己的记录、旧写法、普通行都跳过
        body = "12-06 09:00 测试 → 项目负责人：通过\n12-07 09:00 数据运营：数据好了\n12-07 10:00 项目负责人：想一想\n12-07：旧写法 工程师\n随便一行"
        self.assertEqual(f(tl(body), set()), "运营")
        self.assertEqual(f(tl("12-07 10:00 项目负责人：只有自己"), {"运营", "lead", ""}), "运营")  # 第 2 步：只有一个板块
        self.assertEqual(f([], {"开发", "运营"}), "开发")  # 第 3 步：两个板块都有
        self.assertEqual(f([], set()), "开发")  # 第 3 步：没有别的卡
        self.assertEqual(f([], {"lead", ""}), build.SECTORS[0][0])  # 默认取第一个板块，不写死

    def test_legacy_name(self):
        c = self.lead("旧卡", "- 12-07 10:00 总负责人 → 审核：派活", 当前环节="总负责人")
        self.assertEqual(self.secs([c, self.card("x")]), {"旧卡": "运营", "任务": "开发"})
        c2 = self.lead("旧二", "- 12-07 10:00 总负责人：只有自己")  # 旧名也算负责人，跳过，落到第 2 步
        self.assertEqual(self.secs([c2, self.card("y", 当前环节="审核")])["旧二"], "运营")

    def test_step2_project_only_and_done_cards_count(self):
        config = {"stale_days": 3, "projects": [{"name": "Meadow", "path": str(self.root)}, {"name": "Birch", "path": str(self.root)}]}
        cards = [self.lead("甲"), self.card("a", 当前环节="内容运营", 状态="已完成"),  # Meadow 只有运营卡（已完成也算）
                 self.lead("乙", 项目="Birch"), self.card("b", 项目="Birch", 当前环节="架构师")]
        self.assertEqual({k: v for k, v in self.secs(cards, config).items() if k in "甲乙"}, {"甲": "运营", "乙": "开发"})

    def test_two_groups_each_card_once_and_counts(self):
        cards = [self.lead("负责人开发", "- 12-07 10:00 架构师 → 项目负责人：方案好了"),
                 self.lead("负责人运营", "- 12-07 10:00 项目负责人 → 活动运营：派活", 状态="等你决定", 等你决定="选"),
                 self.card("a", 任务="开发卡"), self.card("b", 任务="运营卡", 当前环节="审核")]
        r = self.page(cards, "click($('.vbtn[data-v=\"stages\"]'));" + self.WALL +
                      "return {g:g,lead:$$('.grp').map(function(s){return s.querySelector('.col').querySelectorAll('a.card .ctitle').map(txt);}),"
                      "cnt:$$('.glabel .tn').map(txt),colcnt:$$('.col[data-role=\"项目负责人\"] .ccnt').map(txt),"
                      "cards:$$('a.card .ctitle').map(txt).sort()};")
        self.assertEqual([x["label"] for x in r["g"]], ["开发板块", "运营板块"])
        self.assertEqual([x["cols"][0] for x in r["g"]], ["项目负责人", "项目负责人"])
        self.assertEqual(r["lead"], [["负责人开发"], ["负责人运营"]])
        self.assertEqual(r["cards"], sorted(["负责人开发", "负责人运营", "开发卡", "运营卡"]))  # 每张卡只出现一次
        self.assertEqual((r["cnt"], r["colcnt"]), (["2", "2"], ["1", "1"]))  # 组计数含本组负责人卡，不重复计

    def test_empty_lead_column_in_other_group(self):
        cards = [self.lead("负责人", "- 12-07 10:00 工程师 → 项目负责人：交回"), self.card("b", 当前环节="审核")]
        g = self.page(cards, "click($('.vbtn[data-v=\"stages\"]'));" + self.WALL + "return g;")
        self.assertEqual(g[1]["cols"][0], "项目负责人")
        self.assertIn("项目负责人", g[1]["empty"])
        self.assertNotIn("项目负责人", g[0]["empty"])

    def test_single_sector_no_other_group(self):
        # 只有负责人卡、推断到运营：只出运营一组（负责人卡也算“有卡”），不出开发组
        g = self.page([self.lead("甲", "- 12-07 10:00 用户运营 → 项目负责人：交回")],
                      "click($('.vbtn[data-v=\"stages\"]'));" + self.WALL + "return g;")
        self.assertEqual(g, [{"label": None, "cols": ["项目负责人", "用户运营", "内容运营", "活动运营", "数据运营", "审核"],
                              "empty": ["用户运营", "内容运营", "活动运营", "数据运营", "审核"]}])

    def test_narrow_groups_follow_same_rule(self):
        cards = [self.lead("负责人运营", "- 12-07 10:00 审核 → 项目负责人：交回"), self.card("a", 任务="开发卡")]
        r = self.page(cards, "click($('.segt.nv button[data-v=\"stages\"]'));"
                      "return $$('.grp').map(function(s){return [txt(s.querySelector('.glabel span')),s.querySelectorAll('a.card .ctitle').map(txt)];});",
                      width=375)
        self.assertEqual(r, [["开发板块", ["开发卡"]], ["运营板块", ["负责人运营"]]])

    def test_detail_shows_inferred_sector(self):
        cards = [self.lead("甲", "- 12-07 10:00 项目负责人 → 数据运营：派活"), self.card("a", 任务="开发卡")]
        r = self.page(cards, "click($('.vbtn[data-v=\"stages\"]'));var out=[];['甲','开发卡'].forEach(function(n){click(byText('a.card',n));"
                      "out.push($$('.fc').filter(function(c){return txt(c.querySelector('.k'))==='板块';}).map(function(c){return txt(c.querySelector('.v'));})[0]);});"
                      "return out;")
        self.assertEqual(r, ["运营", "开发"])
        self.assertNotIn("协调", build.page_html("{}"))

    def test_refresh_moves_same_node_between_groups(self):
        cfg = {"stale_days": 3, "projects": [{"name": "Meadow", "path": str(self.root)}]}
        link = lambda p: "/?card=" + quote(str(p), safe="")
        others = [self.card("a", 任务="开发卡"), self.card("b", 任务="运营卡", 当前环节="审核")]
        m1 = self.model([self.lead("甲", "- 12-07 10:00 工程师 → 项目负责人：交回")] + others, cfg, live=True, fp="fp1", link=link)
        m2 = self.model([self.lead("甲", "- 12-07 10:00 工程师 → 项目负责人：交回\n- 12-07 21:00 数据运营 → 项目负责人：交回",
                                   更新时间="2026-12-07 21:00")] + others, cfg, live=True, fp="fp2", link=link)
        r = 假页面.run_page(self, m1, f"FETCH['/data']={json.dumps(m2, ensure_ascii=False)};"
                                   "click($('.vbtn[data-v=\"stages\"]'));var c=byText('a.card','甲'),before=c.parentNode.getAttribute('data-k');"
                                   "(LD.visibilitychange||[]).forEach(function(f){f();});await tick(20);"
                                   "var now=byText('a.card','甲');return {before:before,same:now===c,after:now.parentNode.getAttribute('data-k'),"
                                   "n:$$('a.card .ctitle').map(txt).filter(function(t){return t==='甲';}).length};",
                         fetch={"/fingerprint": "fp2"})["r"]
        self.assertEqual(r, {"before": "col-项目负责人-开发", "same": True, "after": "col-项目负责人-运营", "n": 1})


class ProjectOrderTest(PageBase):
    """B13：项目列表按名字字母顺序（不区分大小写），与配置书写顺序无关。"""

    def config(self, *names):
        return {"stale_days": 3, "projects": [{"name": n, "path": str(self.root / n)} for n in names]}

    SIDE = "return $$('.psel').map(function(b){return b.getAttribute('title');});"

    def test_config_order_does_not_matter(self):
        # birch 小写开头：按码位会排在 Summit 后面，不区分大小写才排在前面
        for order in (("Summit", "birch"), ("birch", "Summit")):
            with self.subTest(order=order):
                cards = [self.card(f"{n}/a", source=n, 项目=n) for n in order]
                self.assertEqual(build.project_list(self.config(*order), cards, set()), ["birch", "Summit"])
                self.assertEqual(self.page(cards, self.SIDE, self.config(*order)), ["birch", "Summit"])

    def test_case_insensitive_and_stable(self):
        cfg = self.config("Beta", "alpha", "Alpha", "ALPHA")
        self.assertEqual(build.project_list(cfg, [], set()), ["ALPHA", "Alpha", "alpha", "Beta"])

    def test_unconfigured_name_sorted_in(self):
        cards = [
            self.card("m/a", source="Summit", 项目="Summit"),
            self.card("m/b", source="Birch", 项目="Birch"),
            self.card("m/c", source="Summit", 项目="Marble"),  # 配置里没有的项目名
        ]
        self.assertEqual(self.page(cards, self.SIDE, self.config("Summit", "Birch")), ["Birch", "Marble", "Summit"])

    def test_non_ascii_by_code_point(self):
        cfg = self.config("运维", "Meadow", "看板")
        # 不做拼音排序：按码位，看(U+770B) < 运(U+8FD0)，ASCII 在前
        self.assertEqual(build.project_list(cfg, [], set()), ["Meadow", "看板", "运维"])

    def test_missing_dir_excluded(self):
        self.assertEqual(build.project_list(self.config("Summit", "Birch"), [], {"Birch"}), ["Summit"])

    def test_narrow_bar_and_rail_follow_same_order(self):
        cards = [self.card(f"{n}/a", source=n, 项目=n) for n in ("Summit", "Birch")]
        cfg = self.config("Summit", "Birch")
        self.assertEqual(self.page(cards, "return $$('.pj-sc .seg .pj-n').map(txt);", cfg, width=375), ["Birch", "Summit"])
        self.assertEqual(self.page(cards, "return $$('.rproj').map(function(b){return b.getAttribute('title');});", cfg, width=1000), ["Birch", "Summit"])


class DoneViewTest(PageBase):
    """“已完成”视图（B50）：左栏的一个视图，按完成时间倒序，范围 最近 10 条 / 最近 7 天 / 今天；项目页的“已完成 N”只算该项目。"""

    def done_cards(self):
        cards = []
        # Meadow：12 条，今天 2 条、7 天内 5 条
        times = ["2026-12-07 09:00", "2026-12-07 08:00"] + [f"2026-12-0{d} 10:00" for d in (6, 5, 3)] + [f"2026-11-2{d} 10:00" for d in range(7)]
        for i, u in enumerate(times):
            cards.append(self.card(f"m{i}", 任务=f"Meadow完成{i:02d}", 状态="已完成", 更新时间=u))
        # Birch：3 条，今天 1 条、7 天内 2 条
        for i, u in enumerate(("2026-12-07 12:00", "2026-12-04 10:00", "2026-11-01 10:00")):
            cards.append(self.card(f"b{i}", 项目="Birch", 任务=f"Birch完成{i:02d}", 状态="已完成", 更新时间=u))
        cards.append(self.card("open", 任务="还在做"))
        return cards

    CONFIG = None

    def cfg(self):
        return {"stale_days": 3, "projects": [{"name": "Meadow", "path": str(self.root)}, {"name": "Birch", "path": str(self.root)}]}

    STEPS = ("click($('.vbtn[data-v=\"done\"]'));var out={};['10','7d','today'].forEach(function(r){click($('[data-act=\"range\"][data-r=\"'+r+'\"]'));"
             "out[r]={rows:$$('a.drow .dl .ell').map(txt),note:txt($('.sh .note')),empty:txt($('.panel .empty')),"
             "on:$('[data-act=\"range\"][aria-pressed=\"true\"]').getAttribute('data-r')};});return out;")

    def test_rows_and_notes_each_range(self):
        r = self.page(self.done_cards(), self.STEPS, self.cfg())
        self.assertEqual({k: len(v["rows"]) for k, v in r.items()}, {"10": 10, "7d": 7, "today": 3})
        self.assertEqual(r["10"]["rows"][:3], ["Birch完成00", "Meadow完成00", "Meadow完成01"])  # 两个项目按时间混排
        self.assertEqual({k: v["note"] for k, v in r.items()}, {"10": "显示最近 10 条，共 15 条", "7d": "最近 7 天 7 条", "today": "今天 3 条"})
        self.assertEqual({k: v["on"] for k, v in r.items()}, {"10": "10", "7d": "7d", "today": "today"})

    def test_empty_range(self):
        cards = [self.card("b", 项目="Birch", 任务="Birch完成00", 状态="已完成", 更新时间="2026-10-01 10:00")]
        r = self.page(cards, self.STEPS, self.cfg())
        self.assertEqual(r["10"]["rows"], ["Birch完成00"])
        self.assertEqual((r["7d"]["rows"], r["7d"]["empty"]), ([], "最近 7 天没有完成的任务。"))
        self.assertEqual((r["today"]["rows"], r["today"]["empty"]), ([], "今天还没有完成的任务。"))
        self.assertEqual(r["10"]["note"], "按完成时间倒序")

    def test_project_chip_counts_only_project(self):
        steps = "var o={};['Meadow','Birch'].forEach(function(p){click($('.psel[data-p=\"'+p+'\"]'));o[p]=$$('.chips .chip').map(txt);});return o;"
        r = self.page(self.done_cards(), steps, self.cfg())
        self.assertEqual(r, {"Meadow": ["未完成 1", "已完成 12"], "Birch": ["未完成 0", "已完成 3"]})

    def test_project_done_list_under_wall(self):
        # 扩范围（B50）：项目页“已完成 N”可点，在卡片墙下方列出这个项目的已完成任务，范围分段同全局；全局视图不受影响
        steps = ("click($('.psel[data-p=\"Birch\"]'));var o={before:!!$('#sec-pdone')};var b=$('[data-act=\"pdone\"]');o.tag=b.tagName;click(b);"
                 "o.exp=$('[data-act=\"pdone\"]').getAttribute('aria-expanded');o.rows={};['10','7d','today'].forEach(function(r){"
                 "click($('#sec-pdone [data-act=\"range\"][data-r=\"'+r+'\"]'));o.rows[r]=$$('#sec-pdone a.drow .dl .ell').map(txt);});"
                 "o.badge=$$('#sec-pdone .rpj').length;o.note=txt($('#sec-pdone .note'));click($('.psel[data-p=\"Meadow\"]'));o.meadow=$$('#sec-pdone a.drow').length;"
                 "click($('[data-act=\"pdone\"]'));o.closed=!$('#sec-pdone');click($('.vbtn[data-v=\"done\"]'));o.global=$$('a.drow').length;return o;")
        out = 假页面.run_page(self, self.model(self.done_cards(), self.cfg()), steps)
        self.assertEqual(out["log"]["scrollInto"], ["sec pdone"])  # 展开时把列表滚进视野（假 DOM 记的是 class）
        r = out["r"]
        self.assertEqual((r["before"], r["tag"], r["exp"]), (False, "BUTTON", "true"))
        self.assertEqual(r["rows"], {"10": ["Birch完成00", "Birch完成01", "Birch完成02"], "7d": ["Birch完成00", "Birch完成01"], "today": ["Birch完成00"]})
        self.assertEqual(r["badge"], 0)  # 项目页里不重复写项目名
        self.assertEqual(r["note"], "今天 1 条")
        self.assertEqual(r["meadow"], 2)  # 换项目时保持展开、范围仍是“今天”，换成 Meadow 今天的 2 条
        self.assertTrue(r["closed"])
        self.assertEqual(r["global"], 3)  # 全局“已完成”仍是全部项目（范围“今天”：3 条）

    def test_done_row_role_and_mid(self):
        r = self.page([self.card("a", 任务="甲完成", 状态="已完成", 当前环节="运维"),
                       self.card("b", 任务="乙完成", 状态="已完成", 当前环节="工程师", 返工次数="2", 档位="大")],
                      "click($('.vbtn[data-v=\"done\"]'));return $$('a.drow').map(function(r){return [txt(r.querySelector('.dl .ell')),"
                      "txt(r.querySelector('.rrole')),txt(r.querySelector('.nw')),txt(r.querySelector('.dtime'))];});")
        self.assertEqual(sorted(r), [["乙完成", "工工程师", "大档 · 返工 2 次", "12-07 10:00"], ["甲完成", "运运维", "中档", "12-07 10:00"]])

    def test_choice_stored_by_project_name(self):
        # 选择按项目名存，刷新后项目顺序变了（加了新项目）也还原到同一个项目；已完成范围也还原
        store = {"soloco-board": json.dumps({"view": "overview", "project": "Birch", "range": "today"})}
        r = 假页面.run_page(self, self.model(self.done_cards(), self.cfg()),
                         "var o={view:app.getAttribute('data-view'),h:txt($('.phead h1'))};click($('.vbtn[data-v=\"done\"]'));"
                         "o.range=$('[data-act=\"range\"][aria-pressed=\"true\"]').getAttribute('data-r');return o;", store=store)["r"]
        self.assertEqual(r, {"view": "project", "h": "Birch", "range": "today"})
        # 存的项目已经不在了：回到总览
        store = {"soloco-board": json.dumps({"view": "stages", "project": "Driftwood", "range": "bad"})}
        r = 假页面.run_page(self, self.model(self.done_cards(), self.cfg()), "return app.getAttribute('data-view');", store=store)["r"]
        self.assertEqual(r, "stages")


class ArgsTest(unittest.TestCase):
    def test_defaults(self):
        a = build.parse_args([])
        self.assertFalse(a.open)
        self.assertIsNone(a.config)
        self.assertIsNone(a.now)

    def test_test_only_args(self):
        a = build.parse_args(["--config", "x.json", "--now", "2026-12-07 21:23", "--open"])
        self.assertEqual((a.config, a.now, a.open), ("x.json", "2026-12-07 21:23", True))


class ColonTest(unittest.TestCase):
    """B07：每行按最先出现的冒号（半角或全角）切开，值里的冒号原样保留。"""

    def parse(self, line: str) -> dict[str, str]:
        return build.parse_front_matter(f"---\n{line}\n---\n")

    def test_half_key_keeps_full_in_value(self):
        self.assertEqual(self.parse("等你决定: 选A：还是B"), {"等你决定": "选A：还是B"})

    def test_full_key_keeps_half_in_value(self):
        self.assertEqual(self.parse("等你决定：选A:还是B"), {"等你决定": "选A:还是B"})

    def test_many_colons_in_value(self):
        self.assertEqual(self.parse("等你决定: 甲：乙:丙：丁 12:30"), {"等你决定": "甲：乙:丙：丁 12:30"})
        self.assertEqual(self.parse("等你决定：甲:乙：丙"), {"等你决定": "甲:乙：丙"})

    def test_full_width_key_colon(self):
        self.assertEqual(self.parse("档位：中"), {"档位": "中"})
        self.assertEqual(self.parse("更新时间：2026-12-07 10:00"), {"更新时间": "2026-12-07 10:00"})

    def test_card_shows_value_with_colon(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "a" / "状态.md"
            path.parent.mkdir()
            text = "---\n" + "".join(f"{k}: {v}\n" for k, v in dict(FIELDS, 状态="等你决定", 等你决定="选A：还是B").items()) + "---\n"
            path.write_text(text, encoding="utf-8")
            card = build.read_card(path, "Meadow")
            self.assertEqual(card.errors, [])
            out = build.render([card], [], {"stale_days": 3, "projects": [{"name": "Meadow", "path": d}]}, NOW, [])
            self.assertIn("选A：还是B", out)
            self.assertNotIn("选A:还是B", out)


class StaticUnreadableTest(unittest.TestCase):
    """B07：静态模式碰到读不了的卡（没权限、不是 UTF-8）照常生成看板，卡列进“格式有误”区。

    把 build.py 复制到临时目录再跑，输出写在临时目录，不碰 board/看板.html。
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        shutil.copy(Path(build.__file__), self.root / "build.py")
        self.proj = self.root / "proj"
        good = self.proj / "2026-12-01-A01-好" / "状态.md"
        good.parent.mkdir(parents=True)
        good.write_text("---\n" + "".join(f"{k}: {v}\n" for k, v in FIELDS.items()) + "---\n", encoding="utf-8")
        (self.root / "config.json").write_text(json.dumps({"stale_days": 3, "projects": [{"name": "Meadow", "path": "proj"}]}), encoding="utf-8")

    def tearDown(self):
        for p in self.proj.rglob("状态.md"):
            p.chmod(0o644)
        self.tmp.cleanup()

    def add(self, folder: str, data: bytes, mode: int | None = None) -> None:
        path = self.proj / folder / "状态.md"
        path.parent.mkdir()
        path.write_bytes(data)
        if mode is not None:
            path.chmod(mode)

    def run_build(self) -> tuple[subprocess.CompletedProcess, str]:
        r = subprocess.run([sys.executable, "-B", str(self.root / "build.py"), "--config", str(self.root / "config.json"),
                            "--now", "2026-12-07 21:23"], capture_output=True, text=True)
        page = (self.root / "看板.html").read_text(encoding="utf-8") if r.returncode == 0 else ""
        return r, page

    def test_non_utf8(self):
        self.add("2026-12-02-A02-乱码", b"\xff\xfe\x00---\n")
        r, page = self.run_build()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("读取失败：不是 UTF-8 文本", page)
        self.assertIn("状态卡 2 张：正常 1，格式有误 1", r.stdout)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root 无视文件权限")
    def test_no_permission_and_non_utf8(self):
        self.add("2026-12-02-A02-乱码", b"\xff\xfe\x00---\n")
        self.add("2026-12-03-A03-无权限", ("---\n" + "".join(f"{k}: {v}\n" for k, v in FIELDS.items()) + "---\n").encode(), 0o000)
        r, page = self.run_build()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("读取失败：没有读取权限", page)
        self.assertIn("读取失败：不是 UTF-8 文本", page)
        self.assertEqual(len(model_of(page)["problems"]), 2)
        self.assertIn("状态卡 3 张：正常 1，格式有误 2", r.stdout)

    def test_same_cards_as_serve_mode(self):
        # 两种模式共用 scan()：同一批卡读出的错误一模一样
        self.add("2026-12-02-A02-乱码", b"\xff\xfe\x00---\n")
        cards, _ = build.scan({"projects": [{"name": "Meadow", "path": "proj"}]}, self.root / "config.json")
        self.assertEqual([c.errors for c in cards], [[], ["读取失败：不是 UTF-8 文本"]])


class OtherNamesOrderTest(PageBase):
    """B14：目录不存在的项目、空状态提示里的项目名也按字母顺序（与 project_list 同一规则 name_sort_key）。"""

    ORDERS = (("Summit", "birch"), ("birch", "Summit"))  # birch 小写：按码位会排在 Summit 后面

    def config(self, *names):
        return {"stale_days": 3, "projects": [{"name": n, "path": str(self.root / n)} for n in names]}

    def test_sort_key(self):
        self.assertEqual(sorted(["Summit", "birch", "Birch"], key=build.name_sort_key), ["Birch", "birch", "Summit"])

    def test_missing_sorted_everywhere(self):
        # Meadow 目录存在、有一张卡；Summit、birch 目录不存在。build.py 复制到临时目录跑，不碰 board/看板.html
        shutil.copy(Path(build.__file__), self.root / "build.py")
        card = self.root / "Meadow" / "2026-12-01-A01-好" / "状态.md"
        card.parent.mkdir(parents=True)
        card.write_text("---\n" + "".join(f"{k}: {v}\n" for k, v in FIELDS.items()) + "---\n", encoding="utf-8")
        real = self.root.resolve()  # 配置路径解析后的真实路径（macOS 的临时目录是符号链接，解析后前缀不同）
        for order in self.ORDERS:
            with self.subTest(order=order):
                cfg = self.root / "config.json"
                cfg.write_text(json.dumps({"stale_days": 3, "projects": [{"name": n, "path": n} for n in ("Meadow",) + order]}), encoding="utf-8")
                _, missing = build.scan(json.loads(cfg.read_text(encoding="utf-8")), cfg)
                self.assertEqual([m.name for m in missing], ["birch", "Summit"])

                r = subprocess.run([sys.executable, "-B", str(self.root / "build.py"), "--config", str(cfg),
                                    "--now", "2026-12-07 21:23"], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
                skipped = [line for line in r.stdout.splitlines() if line.startswith("找不到项目路径")]
                self.assertEqual(skipped, [f"找不到项目路径，已跳过：{real / n}" for n in ("birch", "Summit")])
                m = model_of((self.root / "看板.html").read_text(encoding="utf-8"))
                self.assertEqual(m["missing"], [{"name": n, "path": str(real / n)} for n in ("birch", "Summit")])
                # 左栏：可用项目在前，目录不存在的禁用按钮在后；格式有误视图里的“找不到路径”行同序
                got = 假页面.run_page(self, m, "var s=$$('.psel').map(function(b){return [b.getAttribute('title'),b.disabled];});"
                                     "click($('.errbtn'));return {side:s,err:$$('.erow.miss .emsg').map(txt)};")["r"]
                self.assertEqual(got["side"], [["Meadow", False], [f"找不到路径：{real / 'birch'}", True], [f"找不到路径：{real / 'Summit'}", True]])
                self.assertEqual(got["err"], [f"项目「{n}」的目录不存在，检查配置里的路径" for n in ("birch", "Summit")])

    def test_render_sorts_missing_passed_directly(self):
        cards = [self.card("Meadow/a", source="Meadow")]
        for order in self.ORDERS:
            with self.subTest(order=order):
                m = self.model(cards, self.config("Meadow", *order), missing=[build.Missing(n, f"/nope/{n}") for n in order])
                self.assertEqual([x["name"] for x in m["missing"]], ["birch", "Summit"])

    def test_empty_hint_sorted(self):
        for order in (("Summit", "Marble", "birch"), ("birch", "Marble", "Summit")):
            with self.subTest(order=order):
                for n in order:
                    (self.root / n).mkdir(exist_ok=True)
                r = self.page([], "return txt($('.hello span'));", self.config(*order))
                self.assertEqual(r, "在 birch、Marble、Summit 的任务文件夹里放入 状态.md，然后重新运行脚本。")


# ---------------------------------------------------------------- 进展记录 → 接力时间线（B50）

class TimelineTest(unittest.TestCase):
    NOW = datetime(2026, 12, 9, 18, 30)

    def tl(self, body):
        return build.parse_timeline(body, self.NOW)

    def test_new_formats(self):
        got = self.tl("- 12-09 11:05 测试 → 工程师：打回修复\n- 12-09 17:20 工程师：提示条完成\n* 12-08 09:00 项目负责人->产品经理: 派活")
        self.assertEqual([(e["kind"], e["a"], e["b"], e["hm"], e["day"], e["text"]) for e in got], [
            ("say", "工程师", "", "17:20", "12-09 · 今天", "提示条完成"),  # 新的日子在上；同一天内是文件顺序倒过来
            ("hand", "测试", "工程师", "11:05", "12-09 · 今天", "打回修复"),
            ("hand", "项目负责人", "产品经理", "09:00", "12-08 · 昨天", "派活"),  # 写在后面但日期更早：排到下面
        ])
        self.assertEqual(got[1]["tone"], "red")
        self.assertEqual(got[1]["tag"], "返工")

    def test_undated_lines_between_dated_lines_grouped_once(self):
        # 返工 1：认不出日期的行夹在有日期的行中间，也不会把同一天切成几段；“未注明时间”只有一组，在最下面
        body = "\n".join(["- 12-08 09:00 项目负责人 → 工程师：派活", "随手记一句", "- 12-08 15:00 工程师：做了一半",
                          "另一句", "- 12-09 10:00 工程师 → 测试：提交", "第三句", "- 12-08 18:00 工程师：补记昨天的"])
        got = self.tl(body)
        days = [e["day"] for e in got]
        self.assertEqual([d for i, d in enumerate(days) if i == 0 or d != days[i - 1]], ["12-09 · 今天", "12-08 · 昨天", "未注明时间"])
        self.assertEqual([e["text"] for e in got], ["提交", "补记昨天的", "做了一半", "派活", "第三句", "另一句", "随手记一句"])
        # 页面上每个分组标题只出现一次
        r = 假页面.run_page(self, {"mode": "static", "now": "2026-12-09 18:30", "stamp": "", "fp": "", "stale": 3, "lead": "项目负责人",
                                  "roles": [[r, build.ROLE_INITIAL[r], ""] for r in build.STAGES], "sectors": [[n, rs] for n, rs in build.SECTORS],
                                  "projects": [{"name": "Meadow", "pi": "M"}], "missing": [], "cfgNames": ["Meadow"], "tasks": [], "problems": [],
                                  "details": {"/x/状态.md": {"p": "Meadow", "n": "甲", "errors": [], "fields": dict(FIELDS), "fieldErr": {}, "stuck": "",
                                                            "done": False, "ago": "", "stale": False, "body": body, "raw": "", "tl": got, "kind": "ok",
                                                            "full": "/x/状态.md", "rel": "x/状态.md", "file": "file:///x/%E7%8A%B6%E6%80%81.md"}}},
                         "return $$('.tsep').map(function(e){return txt(e.firstChild);});", search="?card=%2Fx%2F%E7%8A%B6%E6%80%81.md")["r"]
        self.assertEqual(r, ["12-09 · 今天", "12-08 · 昨天", "未注明时间"])

    def test_year_inferred(self):
        # 没写年份的日期按今年算；比今天晚超过一天的当作去年（跨年时看去年 12 月的记录）
        got = build.parse_timeline("- 12-30 10:00 工程师：去年底\n- 01-02 09:00 工程师：今年初", datetime(2027, 1, 3, 9, 0))
        self.assertEqual([(e["text"], e["day"]) for e in got], [("今年初", "01-02 · 昨天"), ("去年底", "2026-12-30")])

    YEAR_END = "- 12-30 10:00 工程师：甲\n- 12-31 10:00 工程师：乙\n- 01-01 10:00 工程师：丙"

    def test_year_on_dec_31(self):
        # 返工 2：12-31 当天“明天”是下一年的 01-01，不能把今年的记录都当成去年
        got = build.parse_timeline(self.YEAR_END, datetime(2026, 12, 31, 18, 0))
        self.assertEqual([(e["text"], e["day"]) for e in got], [("乙", "12-31 · 今天"), ("甲", "12-30 · 昨天"), ("丙", "01-01")])

    def test_year_on_jan_1(self):
        got = build.parse_timeline(self.YEAR_END, datetime(2027, 1, 1, 9, 0))
        self.assertEqual([(e["text"], e["day"]) for e in got], [("丙", "01-01 · 今天"), ("乙", "12-31 · 昨天"), ("甲", "2026-12-30")])

    def test_feb_29_in_common_year(self):
        # 平年里不带年份的 02-29：退到最近一个有 2-29 的年份，不报错；闰年 3-1 看是“昨天”
        body = "- 02-29 10:00 工程师：闰日\n- 02-28 09:00 工程师：前一天"
        got = build.parse_timeline(body, datetime(2027, 3, 1, 8, 0))
        self.assertEqual([(e["text"], e["day"]) for e in got], [("前一天", "02-28 · 昨天"), ("闰日", "2024-02-29")])
        got = build.parse_timeline(body, datetime(2028, 3, 1, 8, 0))
        self.assertEqual([(e["text"], e["day"]) for e in got], [("闰日", "02-29 · 昨天"), ("前一天", "02-28")])
        self.assertEqual(build.parse_timeline("- 0000-01-01：零", datetime(2027, 3, 1))[0]["day"], "未注明时间")

    def test_legacy_role_and_ops_roles(self):
        got = self.tl("- 12-01 10:00 总负责人 → 用户运营：派活\n- 12-01 11:00 审核：验收通过")
        self.assertEqual([(e["kind"], e["a"], e["b"]) for e in got], [("say", "审核", ""), ("hand", "项目负责人", "用户运营")])
        self.assertEqual((got[0]["tone"], got[0]["tag"]), ("green", "通过"))

    def test_old_formats_are_plain(self):
        got = self.tl("- 2026-12-01 10:20：派活\n- 12-02：补充\n- 2025-12-03 08:00: 去年的\n- 12-04 09:30：等你决定：选哪个")
        self.assertEqual([(e["kind"], e["hm"], e["day"], e["text"]) for e in got], [
            ("plain", "09:30", "12-04", "等你决定：选哪个"),
            ("plain", "—", "12-02", "补充"),
            ("plain", "10:20", "12-01", "派活"),
            ("plain", "08:00", "2025-12-03", "去年的"),  # 按日期排：去年的在最下
        ])
        self.assertEqual((got[0]["tone"], got[0]["tag"]), ("orange", "等你决定"))

    def test_abnormal_lines_never_error(self):
        body = "\n".join(["", "```", "随手记一句", "- 13-40 25:99 工程师：日期不对", "- 12-09 10:00 前端：不是岗位",
                          "- 02-30：没有这天", "12-09 10:00 工程师", "- 12-09 10:00 工程师：同一行", "- 12-09 10:00 工程师：同一行", "```"])
        got = self.tl(body)
        self.assertEqual(len(got), 7)  # 空行、``` 行跳过
        self.assertEqual([e["kind"] for e in got], ["say", "say", "plain", "plain", "plain", "plain", "plain"])
        self.assertEqual(got[-1], {"k": got[-1]["k"], "kind": "plain", "hm": "—", "a": "", "b": "", "text": "随手记一句",
                                   "tone": "", "tag": "", "day": "未注明时间"})
        self.assertEqual(got[2]["text"], "12-09 10:00 工程师")
        self.assertEqual(got[3]["text"], "02-30：没有这天")  # 日期不存在：整行当普通文字
        self.assertEqual(got[4]["text"], "12-09 10:00 前端：不是岗位")
        # 内容相同的两行 key 不同；追加新行后旧条目的 key 不变（刷新时只有新条目淡入）
        self.assertNotEqual(got[0]["k"], got[1]["k"])
        more = self.tl(body + "\n- 12-09 18:00 测试：新的一条")
        self.assertEqual([e["k"] for e in more[1:]], [e["k"] for e in got])
        self.assertEqual(self.tl(""), [])

    def test_colon_variants(self):
        got = self.tl("- 12-08 01:19 ： 甲\n- 12-08:乙\n- 2026-12-08  09:00 : 丙")
        self.assertEqual([(e["hm"], e["day"], e["text"]) for e in got], [("09:00", "12-08 · 昨天", "丙"), ("—", "12-08 · 昨天", "乙"), ("01:19", "12-08 · 昨天", "甲")])

    def test_not_time(self):
        got = self.tl("- 12-08 开会\n- 13-45：甲\n- 99-99：乙\n- 12-00：丙\n- 12-08 25:00：丁\n- 2026-13-01：戊\n- 12-8：己")
        self.assertEqual({e["day"] for e in got}, {"未注明时间"})
        self.assertEqual(got[-1]["text"], "12-08 开会")
        self.assertEqual(got[-2]["text"], "13-45：甲")

    def test_day_by_month(self):
        # B12 的规矩照旧：日期按月份校验；不带年份的 02-29 放行，带年份按闰年判断
        ok = ["02-29", "2028-02-29", "2000-02-29", "01-31", "12-31", "04-30", "2027-02-28"]
        bad = ["2027-02-29", "1900-02-29", "02-30", "04-31", "06-31", "09-31", "11-31", "02-31", "01-32"]
        got = self.tl("\n".join("- " + x + "：甲" + x for x in ok + bad))
        undated = {e["text"] for e in got if e["day"] == "未注明时间"}
        self.assertEqual(undated, {x + "：甲" + x for x in bad})  # 日期不存在：整行当普通文字
        self.assertEqual(len(got), len(ok) + len(bad))
        got = self.tl("- 02-29 23:59：甲\n- 04-31 09:00：乙\n- 2028-02-29 00:00：丙")
        self.assertEqual({e["text"]: e["hm"] for e in got}, {"甲": "23:59", "04-31 09:00：乙": "—", "丙": "00:00"})

    def test_text_escaped_on_page(self):
        # 内容原样进数据，页面用 textContent 显示；嵌进 <script> 的 JSON 里 < > & 都转义
        evil = "- 12-09 10:00 工程师：<img src=x onerror=alert(1)> & </script>"
        got = self.tl(evil)
        self.assertEqual(got[0]["text"], "<img src=x onerror=alert(1)> & </script>")
        self.assertNotIn("<", build.json_for_script(got))


class StaticDetailTest(PageBase):
    """静态模式（B50）：每张卡的详情（含时间线）嵌进页面，点卡片打开右栏；?card= 打开；Esc / × 关闭并去掉参数。"""

    def cards(self):
        a = self.card("a", 任务="甲", 状态="等你决定", 等你决定="选 A 还是 B", 返工次数="2")
        a.path.write_text(a.path.read_text(encoding="utf-8") + "\n- 12-07 09:00 项目负责人 → 工程师：派活\n- 12-07 10:00 工程师：做完了\n", encoding="utf-8")
        return [build.read_card(a.path, "Meadow"), self.card("b", 任务="乙"), self.card("c", 任务="丙", 档位="特大")]

    def test_model_embeds_details(self):
        m = self.model(self.cards())
        self.assertEqual(set(m["details"]), {t["k"] for t in m["tasks"]} | {p["k"] for p in m["problems"]})
        d = m["details"][m["tasks"][0]["k"]]
        self.assertEqual([e["text"] for e in d["tl"]], ["做完了", "派活"])
        self.assertTrue(d["file"].startswith("file://"))
        self.assertTrue(d["rel"].startswith("…/"))
        self.assertNotIn("details", self.model(self.cards(), live=True))  # 服务模式不嵌，点开时现读 /detail

    STEPS = ("var o={};var a=byText('#sec-wait a.row','甲');o.href=a.getAttribute('href');var ev=click(a);o.prevented=ev.defaultPrevented;"
             "o.title=txt($('.dtitle'));o.wait=txt($('.dwait .q'));o.stuck=txt($('.dstuck'));o.tl=$$('.tl .fp').map(function(e){return e.className;});"
             "o.loc=$('.loc a').getAttribute('href').slice(0,8);o.files=!!byText('.fsh','同目录文件');o.sel=$('#sec-wait a.row').className;"
             "o.mod=click(byText('#sec-wait a.row','甲'),{meta:true}).defaultPrevented;o.mid=click(byText('#sec-wait a.row','甲'),{button:1}).defaultPrevented;"
             "var e=key('Escape');o.esc=e.defaultPrevented;o.closed=!$('.det');o.after=key('Escape').defaultPrevented;return o;")

    def test_click_opens_and_esc_closes(self):
        r = self.page(self.cards(), self.STEPS)
        self.assertTrue(r["href"].startswith("?card="))  # 没脚本、Cmd / 中键点击时照样能用
        self.assertTrue(r["prevented"])
        self.assertEqual((r["title"], r["wait"], r["stuck"]), ("甲", "选 A 还是 B", "!卡住 · 已返工 2 次"))
        self.assertEqual(r["tl"], ["ts fp", "th fp"])  # 最新在上：先发言（后写的），再交接
        self.assertEqual(r["loc"], "file:///")
        self.assertFalse(r["files"])  # 静态模式不列同目录文件
        self.assertEqual(r["sel"], "row fp on")
        self.assertFalse(r["mod"])  # 修饰键、中键交给浏览器开新标签页
        self.assertFalse(r["mid"])
        self.assertTrue(r["esc"] and r["closed"])
        self.assertFalse(r["after"])  # 没开着详情时 Esc 不拦

    def test_card_param_opens_then_close_drops_it(self):
        m = self.model(self.cards())
        k = m["tasks"][1]["k"]
        r = 假页面.run_page(self, m, "var o={t:txt($('.dtitle')),sel:app.className==='app has-sel pad'};click($('.dx'));o.closed=!$('.det');return o;",
                         search="?card=" + quote(k, safe="") + "&x=1")
        self.assertEqual(r["r"], {"t": "乙", "sel": True, "closed": True})
        self.assertEqual(r["log"]["replace"], ["/?x=1"])  # replaceState 去掉 card，别的参数保留，不加历史
        self.assertEqual(r["log"]["scrollInto"], [])  # 打开时不滚动页面

    def test_format_error_card_detail(self):
        m = self.model(self.cards())
        r = 假页面.run_page(self, m, "click($('.errbtn'));click($('a.erow'));return {t:txt($('.dtitle')),err:txt($('.derr')),"
                                   "bad:$$('.fc .v.red').map(txt)};")["r"]
        self.assertEqual(r["t"], "丙")
        self.assertEqual(r["err"], "!格式有误 1 处档位 写成了「特大」，应为 小 / 中 / 大")
        self.assertEqual(r["bad"], ["特大"])

    def test_esc_from_panel_focus_back_without_scroll(self):
        # B48：在详情里按 Esc（或点 ×）关掉，焦点回到原来的卡，不滚动；原来的卡不在了就落到内容区
        steps = ("var a=byText('#sec-wait a.row','甲');a.focus();click(a);$('.dx').focus();window.scrollY=300;$('.sc').scrollTop=120;key('Escape');"
                 "var o={back:document.activeElement===a,y:window.scrollY,sc:$('.sc').scrollTop};"
                 "click(byText('#sec-wait a.row','甲'));$('.dx').focus();click($('.vbtn[data-v=\"done\"]'));click($('.dx'));"
                 "o.fallback=document.activeElement.className;o.tab=$('.ct').getAttribute('tabindex');return o;")
        r = 假页面.run_page(self, self.model(self.cards()), steps)
        self.assertEqual(r["r"], {"back": True, "y": 300, "sc": 120, "fallback": "ct", "tab": "-1"})
        self.assertEqual([f["ps"] for f in r["log"]["focus"]], [False, False, True, False, True])  # 关详情时的两次都带 preventScroll

    def test_gone_card(self):
        r = 假页面.run_page(self, self.model(self.cards()), "return txt($('.dstate b'));", search="?card=%2Fnope%2F状态.md")["r"]
        self.assertEqual(r, "这张状态卡已经不在了")


class JumpTest(PageBase):
    """总览统计格跳到区块：页内滚动，不往地址栏加锚点，也不加历史（B19 的规矩）。"""

    def test_jump_without_hash_or_history(self):
        out = self.render([self.card("a")])
        self.assertNotIn("pushState", out)
        self.assertNotIn('href="#', out)
        r = 假页面.run_page(self, self.model([self.card("a", 状态="等你决定", 等你决定="x"), self.card("b", 返工次数="2")]),
                         "click($('.stat[data-to=\"stuck\"]'));return document.activeElement.getAttribute('id');")
        self.assertEqual(r["r"], "sec-stuck")
        self.assertEqual(r["log"]["replace"], [])
        self.assertEqual(r["log"]["focus"], [{"k": "sec", "ps": True}])  # 焦点跟过去，但不让浏览器再滚一次

    def test_old_hash_cleared(self):
        self.assertIn("if(location.hash)try{history.replaceState(history.state,'',location.pathname+location.search);}", build.PAGE_JS)


class LiveRefreshTest(PageBase):
    """服务模式（B50）：指纹变了只取 /data 局部更新，不整页重载；滚动、展开、选中、已完成范围都保留；换位置的卡滑过去、新卡淡入。"""

    def models(self):
        cfg = {"stale_days": 3, "projects": [{"name": "Meadow", "path": str(self.root)}, {"name": "Birch", "path": str(self.root)}]}
        cards = [self.card("a", 任务="甲", 当前环节="工程师"), self.card("b", 任务="乙", 当前环节="测试"),
                 self.card("d", 任务="丁", 状态="已完成"), self.card("e", 项目="Birch", 任务="戊")]
        m1 = self.model(cards, cfg, live=True, fp="fp1", link=lambda p: "/?card=" + quote(str(p), safe=""))
        cards[0] = self.card("a", 任务="甲", 当前环节="测试", 更新时间="2026-12-07 21:00")  # 甲交给测试
        cards.append(self.card("f", 任务="己", 当前环节="工程师"))  # 新卡
        m2 = self.model(cards, cfg, live=True, fp="fp2", link=lambda p: "/?card=" + quote(str(p), safe=""))
        return m1, m2

    def test_poll_updates_in_place(self):
        m1, m2 = self.models()
        k = m1["tasks"][0]["k"]
        detail = {"p": "Meadow", "n": "甲", "errors": [], "fields": dict(FIELDS, 任务="甲"), "fieldErr": {}, "stuck": "", "done": False, "ago": "1 小时前",
                  "stale": False, "body": "", "raw": "", "kind": "ok", "full": k, "rel": "a/状态.md", "files": [], "now": "21:23",
                  "tl": [{"k": "x-0", "kind": "say", "hm": "10:00", "a": "工程师", "b": "", "text": "开工", "tone": "", "tag": "", "day": "12-07 · 今天"}]}
        detail2 = dict(detail, tl=[dict(detail["tl"][0], k="y-0", text="交给测试")] + detail["tl"])
        steps = (
            "click($('.psel[data-p=\"Meadow\"]'));click($('.pexp[data-p=\"Meadow\"]'));"
            "var card=byText('a.card','甲'),sc=$('.sc');sc.scrollTop=321;click(card);await tick(5);"
            "var before={col:card.parentNode.getAttribute('data-k'),tl:$$('.tl .fp').length};"
            "FETCH['/fingerprint']='fp2';FETCH['/data']=NEW;FETCH['/detail']=DET2;LOG.anim=[];"
            "document.hidden=false;(LD.visibilitychange||[]).forEach(function(f){f();});await tick(20);"
            "var after=byText('a.card','甲');"
            "return {before:before,same:after===card,col:after.parentNode.getAttribute('data-k'),on:after.className,scroll:$('.sc').scrollTop,"
            "view:app.getAttribute('data-view'),exp:$('.pexp[data-p=\"Meadow\"]').getAttribute('aria-expanded'),det:txt($('.dtitle')),"
            "tl:$$('.tl .fp').map(txt),anim:LOG.anim.map(function(a){return [a.k.slice(0,5),a.kf.length&&('opacity' in a.kf[0])?'fade':'move',a.d];}),"
            "fetch:LOG.fetch,reload:typeof location.reload};")
        code = f"var NEW={json.dumps(m2, ensure_ascii=False)},DET2={json.dumps(detail2, ensure_ascii=False)};" + steps
        r = 假页面.run_page(self, m1, code, fetch={"/detail": detail})["r"]
        self.assertEqual(r["before"], {"col": "col-工程师", "tl": 1})
        self.assertTrue(r["same"])  # 同一个 DOM 节点搬到新列（焦点、选中跟着走）
        self.assertEqual(r["col"], "col-测试")
        self.assertEqual(r["on"], "card fp on")
        self.assertEqual(r["scroll"], 321)
        self.assertEqual((r["view"], r["exp"], r["det"]), ("project", "true", "甲"))
        self.assertEqual(len(r["tl"]), 2)
        self.assertEqual(r["fetch"][-3:], ["/fingerprint", "/data", "/detail?path=" + quote(k, safe="")])
        # 假 DOM 没有排版，位置都一样，不做移动动画；新出现的卡和新时间线条目淡入（240ms），变了的数字 200ms
        fades = [a for a in r["anim"] if a[1] == "fade"]
        self.assertTrue(any(a[0] == "card-" for a in fades))
        self.assertTrue(any(a[0] == "tl-y-" for a in fades))
        self.assertTrue(all(a[2] == 240 for a in fades if a[0] in ("card-", "tl-y-", "kid-/")))
        self.assertIn(["ch-o", "fade", 200], r["anim"])  # “未完成 N”变了：数字轻轻换上

    def test_card_moves_into_empty_column(self):
        # 设计稿第 3 版：空列也是正常宽度的列，卡片换进来时就落在这一列里（同一个节点，“没有任务”换成卡片）
        cfg = {"stale_days": 3, "projects": [{"name": "Meadow", "path": str(self.root)}]}
        link = lambda p: "/?card=" + quote(str(p), safe="")
        m1 = self.model([self.card("a", 任务="甲", 当前环节="工程师")], cfg, live=True, fp="fp1", link=link)
        m2 = self.model([self.card("a", 任务="甲", 当前环节="测试", 更新时间="2026-12-07 21:00")], cfg, live=True, fp="fp2", link=link)
        r = 假页面.run_page(self, m1, f"FETCH['/data']={json.dumps(m2, ensure_ascii=False)};"
                                   "click($('.vbtn[data-v=\"stages\"]'));var col=$('[data-k=\"col-测试\"]'),"
                                   "before=[col.className,txt(col.querySelector('.cnone'))];"
                                   "(LD.visibilitychange||[]).forEach(function(f){f();});await tick(20);"
                                   "var now=$('[data-k=\"col-测试\"]');return {before:before,same:now===col,cls:now.className,"
                                   "none:!!now.querySelector('.cnone'),cards:now.querySelectorAll('a.card').map(txt).length,"
                                   "n:txt(now.querySelector('.ccnt')),eng:$('[data-k=\"col-工程师\"]').className};",
                         fetch={"/fingerprint": "fp2"})["r"]
        self.assertEqual(r, {"before": ["col e", "没有任务"], "same": True, "cls": "col", "none": False, "cards": 1, "n": "1", "eng": "col e"})

    def test_same_fingerprint_no_data_fetch(self):
        m1, _ = self.models()
        r = 假页面.run_page(self, m1, "(LD.visibilitychange||[]).forEach(function(f){f();});await tick(10);return txt($('.check'));",
                         fetch={"/fingerprint": "fp1"})
        self.assertEqual(r["log"]["fetch"], ["/fingerprint"])
        self.assertRegex(r["r"], r"^每 30 秒检查一次 · 上次 \d\d:\d\d$")

    def test_reduced_motion_no_animation(self):
        m1, m2 = self.models()
        r = 假页面.run_page(self, m1, f"FETCH['/data']={json.dumps(m2, ensure_ascii=False)};"
                                   "click($('.vbtn[data-v=\"stages\"]'));(LD.visibilitychange||[]).forEach(function(f){f();});await tick(20);"
                                   "return $$('a.card').length;", fetch={"/fingerprint": "fp2"}, reduce=True)
        self.assertEqual(r["r"], 4)
        self.assertEqual(r["log"]["anim"], [])

    def test_range_kept_after_refresh(self):
        m1, m2 = self.models()
        r = 假页面.run_page(self, m1, f"FETCH['/data']={json.dumps(m2, ensure_ascii=False)};"
                                   "click($('.vbtn[data-v=\"done\"]'));click($('[data-act=\"range\"][data-r=\"today\"]'));"
                                   "(LD.visibilitychange||[]).forEach(function(f){f();});await tick(20);"
                                   "return $('[data-act=\"range\"][aria-pressed=\"true\"]').getAttribute('data-r');", fetch={"/fingerprint": "fp2"})
        self.assertEqual(r["r"], "today")

    def test_detail_offline_and_gone(self):
        m1, _ = self.models()
        r = 假页面.run_page(self, m1, "click($('.vbtn[data-v=\"stages\"]'));click(byText('a.card','甲'));await tick(5);var a=txt($('.dstate b'));"
                                   "FETCH['/detail']=404;click($('[data-act=\"retry\"]'));await tick(5);return [a,txt($('.dstate b'))];")
        self.assertEqual(r["r"], ["连接不上本地服务", "这张状态卡已经不在了"])


class LayoutStateTest(PageBase):
    """三档宽度（B50）：≥ 1200 三栏；900–1199 左侧首字图标栏 + 覆盖式详情；< 900 单栏、详情全屏。"""

    def test_overlay_focus_and_inert(self):
        cards = [self.card("a", 任务="甲"), self.card("b", 任务="乙", 返工次数="2")]
        steps = ("click($('.rbtn[data-v=\"stages\"]'));var c=byText('a.card','甲');c.focus();click(c);"
                 "var o={role:$('.det').getAttribute('role'),modal:$('.det').getAttribute('aria-modal'),focus:document.activeElement.className,"
                 "inert:$('.mid').hasAttribute('inert'),scrim:!!$('.scrim')};click($('.scrim'));"
                 "o.closed=!$('.det');o.back=document.activeElement===c;o.inert2=$('.mid').hasAttribute('inert');return o;")
        r = 假页面.run_page(self, self.model(cards), steps, width=1000)
        self.assertEqual(r["r"], {"role": "dialog", "modal": "true", "focus": "dx", "inert": True, "scrim": True,
                                  "closed": True, "back": True, "inert2": False})
        self.assertEqual(r["log"]["focus"][-1], {"k": "card-" + str(cards[0].path), "ps": True})  # 回到原来的卡，不滚页面

    def test_wide_detail_floats_without_scrim(self):
        """B54：≥ 1200 详情浮在中间内容上，不加遮罩、中间不 inert；卡片墙末尾留出浮层宽度（pad），关详情后去掉（B56）。"""
        r = 假页面.run_page(self, self.model([self.card("a", 任务="甲", 当前环节="运维"), self.card("b", 任务="乙", 当前环节="测试")]),
                         "click($('.vbtn[data-v=\"stages\"]'));click(byText('a.card','甲'));"
                         "var o={role:$('.det').getAttribute('role'),inert:$('.mid').hasAttribute('inert'),scrim:!!$('.scrim'),app:app.className};"
                         "click(byText('a.card','乙'));o.t=txt($('.dtitle'));o.on=txt($('.card.on .ctitle'));"
                         "key('Escape');o.closed=app.className;click($('.vbtn[data-v=\"overview\"]'));o.after=app.className;return o;")
        self.assertEqual(r["r"], {"role": "complementary", "inert": False, "scrim": False, "app": "app has-sel pad",
                                  "t": "乙", "on": "乙", "closed": "app", "after": "app"})
        self.assertEqual(r["log"]["scrollInto"], [])  # 不再用 scrollIntoView（它会把整列滚进视野，可能仍被浮层挡住）

    # B56：关详情时卡片墙滚回打开前的横向位置再去掉末尾空白。假 DOM 没有排版，这里手工给 scrollWidth / clientWidth，
    # 并用 getComputedStyle 假装空白宽 410、列间距 8（去掉空白后最右处 = 2000 - 800 - 418 = 782）。
    # 打开后直接改 scrollLeft = 程序自己的滚动（模拟打开时自动把卡滚出来，或滚到一半）；USER = 一次横向滚轮，之后墙真的滚了（scroll 事件）。
    # 假 DOM 不会自己发 scroll / scrollend：ev(类型, 属性) 交给 app 上的监听，dev(类型) 交给 document 上的监听。
    UNPAD = ("window.getComputedStyle=function(e,p){return p?{width:'410px'}:{columnGap:'8px'};};"
             "function ev(t,o){o=o||{};o.target=o.target||w;(app._L[t]||[]).forEach(function(f){f(o);});}"
             "function dev(t){(LD[t]||[]).forEach(function(f){f({});});}"
             "function wheel(el){ev('wheel',{target:el,deltaX:30,shiftKey:false});}"
             "click($('.vbtn[data-v=\"stages\"]'));var w=$('.wall');w.scrollWidth=2000;w.clientWidth=800;w.scrollLeft=STARTX;"
             "click(byText('a.card','甲'));var o={open:app.className};USERw.scrollLeft=OPENX;")

    def unpad(self, start, during, close, reduce, user=False, more=""):
        steps = (self.UNPAD.replace("STARTX", str(start)).replace("OPENX", str(during)).replace("USER", "wheel(w);ev('scroll');" if user else "")
                 + more + close + "o.now=app.className;o.x=w.scrollLeft;await tick(1000);o.end=app.className;o.x2=w.scrollLeft;return o;")
        return 假页面.run_page(self, self.model([self.card("a", 任务="甲", 当前环节="运维")]), steps, reduce=reduce)["r"]

    def test_close_restores_wall_and_drops_pad_reduced(self):
        # 减少动态效果：打开时自动滚到 582，关的同时直接回到打开前的 120，空白立刻去掉
        r = self.unpad(120, 582, "key('Escape');", True)
        self.assertEqual((r["open"], r["now"], r["x"], r["end"], r["x2"]), ("app has-sel pad", "app", 120, "app", 120))

    def test_close_smooth_then_drop_pad(self):
        # 正常：按 × 关闭，先平滑滚回 0（假 DOM 的 scrollTo 立刻到位、没有 scrollend），滚完（兜底计时）才去掉空白
        r = self.unpad(0, 582, "click($('.dx'));", False)
        self.assertEqual((r["now"], r["x"], r["end"], r["x2"]), ("app pad", 0, "app", 0))
        r = self.unpad(120, 120, "click($('.dx'));", False)  # 不用滚：空白立刻去掉
        self.assertEqual((r["now"], r["end"], r["x2"]), ("app", "app", 120))

    def test_close_during_auto_scroll_goes_back(self):
        # 返工 1 问题 1：打开后自动滚动才走到一半（318）就关：不算用户滚过，回到打开前的 0
        r = self.unpad(0, 318, "key('Escape');", False)
        self.assertEqual((r["x"], r["end"], r["x2"]), (0, "app", 0))
        r = self.unpad(0, 318, "key('Escape');", True)
        self.assertEqual((r["x"], r["end"]), (0, "app"))

    def test_close_user_scrolled_clamped(self):
        # 打开期间用户自己滚到 1000（超过去掉空白后的最右处 782）：停在 782，不回打开前的 120
        r = self.unpad(120, 1000, "key('Escape');", True, user=True)
        self.assertEqual((r["x"], r["end"]), (782, "app"))
        r = self.unpad(120, 300, "key('Escape');", True, user=True)  # 用户滚到的位置在范围内：留在原处
        self.assertEqual((r["x"], r["end"]), (300, "app"))
        r = self.unpad(120, 300, "key('Escape');", True, more="ev('wheel',{deltaX:0,shiftKey:false});ev('scroll');")
        self.assertEqual(r["x"], 120)  # 纵向滚轮（没有横向分量）不算横向滚过

    def test_user_scroll_needs_real_scroll(self):
        """B56 返工 2：用户操作只算预备，之后墙真的滚了才算“用户滚过”。"""
        cases = [
            ("ev('pointerdown',{pointerType:'mouse'});dev('pointerup');", 120),          # 点空白处 / 按下滚动条不拖：没滚，回打开前
            ("ev('pointerdown',{pointerType:'mouse'});ev('scroll');dev('pointerup');", 300),  # 拖滚动条：按住期间滚了
            ("ev('pointerdown',{pointerType:'mouse'});dev('pointerup');ev('scroll');", 300),  # 松开后 150ms 内收到最后一次 scroll
            ("ev('wheel',{deltaX:0,shiftKey:true});", 120),                             # Shift 滚轮但没滚动
            ("ev('keydown',{key:'ArrowLeft',target:$('a.card')});", 120),                # 方向键但没滚动（比如已经到头）
            ("ev('keydown',{key:'ArrowLeft',target:$('a.card')});ev('scroll');", 300),   # 方向键滚了
            ("ev('touchstart');dev('touchend');ev('scroll');", 300),                     # 手指甩一下，抬起后惯性滚动
            ("ev('touchstart');dev('touchend');", 120),                                  # 手指点一下
            ("ev('scroll');", 120),                                                      # 没有任何用户操作的滚动（程序滚的）
            ("key('Tab');ev('scroll');", 300),                                           # Tab 把焦点移到被挡住的卡，浏览器滚了墙
            ("key('Tab');", 120),                                                        # Tab 但墙没滚
        ]
        for more, want in cases:
            with self.subTest(more=more):
                r = self.unpad(120, 300, "key('Escape');", True, more=more)
                self.assertEqual((r["x"], r["end"]), (want, "app"))

    def test_program_scroll_vs_user_takeover(self):
        """B56 返工 2：打开时程序自己把卡滚出来（prog）期间的 scroll 不算用户；滚完位置不是目标、又刚有用户操作，才算被用户接管。
        这里给卡片、卡片墙、浮层假的位置，让打开时真的要滚 66（目标 66）。"""
        geo = ("var gb=P.getBoundingClientRect;P.getBoundingClientRect=function(){var c=this.getAttribute('class')||'';"
               "if(/(^| )card( |$)/.test(c))return {left:900,right:1084,top:0,bottom:100,width:184,height:100};"
               "if(/(^| )wall( |$)/.test(c))return {left:0,right:1144,top:0,bottom:300,width:1144,height:300};"
               "if(/(^| )det( |$)/.test(c))return {left:1030,right:1430,top:10,bottom:890,width:400,height:880};return gb.call(this);};")
        cases = [
            # 程序滚动途中按了方向键（墙已到头，没接管），scroll 照来、最后停在目标：不算用户，关后回 0
            ("ev('keydown',{key:'ArrowLeft',target:$('a.card')});ev('scroll');ev('scrollend');", 0),
            # 程序滚动途中用户滚轮接管，停在 30（不是目标 66）：算用户，关后留在 30
            ("ev('wheel',{deltaX:-30});w.scrollLeft=30;ev('scroll');ev('scrollend');", 30),
            # 程序滚动途中点了空白处，没接管：不算
            ("ev('pointerdown',{pointerType:'mouse'});dev('pointerup');ev('scroll');ev('scrollend');", 0),
            # 程序滚完以后用户再滚：算
            ("ev('scrollend');ev('wheel',{deltaX:-30});w.scrollLeft=40;ev('scroll');", 40),
        ]
        for more, want in cases:
            with self.subTest(more=more):
                steps = (geo + self.UNPAD.replace("STARTX", "0").replace("USER", "").replace("w.scrollLeft=OPENX;", "")
                         + "o.auto=w.scrollLeft;" + more + "key('Escape');o.x=w.scrollLeft;return o;")
                r = 假页面.run_page(self, self.model([self.card("a", 任务="甲", 当前环节="运维")]), steps, reduce=True)["r"]
                self.assertEqual((r["auto"], r["x"]), (66, want))

    def test_reopen_during_close_keeps_pad(self):
        steps = (self.UNPAD.replace("STARTX", "120").replace("OPENX", "120").replace("USER", "") + "click($('.dx'));click(byText('a.card','甲'));"
                 "await tick(1000);return app.className;")
        r = 假页面.run_page(self, self.model([self.card("a", 任务="甲", 当前环节="运维")]), steps)["r"]
        self.assertEqual(r, "app has-sel pad")  # 滚回途中又打开：兜底计时到了也不去掉空白

    def test_reopen_during_close_keeps_original_start(self):
        # 返工 1 问题 2：起点 0，开（自动滚到 582）→ 关（滚回途中停在 200）→ 又开（自动滚到 8）→ 关：回到最初的 0，不是半路的 200
        steps = (self.UNPAD.replace("STARTX", "0").replace("OPENX", "582").replace("USER", "")
                 + "click($('.dx'));w.scrollLeft=200;click(byText('a.card','甲'));w.scrollLeft=8;key('Escape');"
                   "o.x=w.scrollLeft;await tick(1000);o.end=app.className;o.x2=w.scrollLeft;return o;")
        r = 假页面.run_page(self, self.model([self.card("a", 任务="甲", 当前环节="运维")]), steps)["r"]
        self.assertEqual((r["x"], r["end"], r["x2"]), (0, "app", 0))

    def test_reveal_delta(self):
        """选中卡挪到浮层左边要滚的量：[a,b] 挪进 [lo,hi]，放不下时起点对齐 lo。"""
        node = 假页面.node_or_skip(self)
        cases = [[100, 284, 0, 600], [700, 884, 0, 600], [-50, 134, 0, 600], [0, 900, 100, 600], [500, 684, 272, 1018], [0, 10, 8, 2]]
        code = build.CORE_JS + "process.stdout.write(JSON.stringify(" + json.dumps(cases) + ".map(function(c){return revealDelta(c[0],c[1],c[2],c[3]);})));"
        out = subprocess.run([node, "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), [0, 284, -50, -100, 0, 0])

    def test_detail_float_css(self):
        """B54 设计第 4 版：浮层距右上下 10、圆角 16、边框、阴影走变量；1200–1359 宽 360，其余 400；< 900 全屏无圆角无阴影。"""
        css = build.CSS
        self.assertIn(".det{position:absolute;top:10px;right:10px;bottom:10px;height:calc(100% - 20px);width:400px;", css)
        self.assertIn("border:1px solid var(--line);border-radius:16px;box-shadow:var(--sh-det)", css)
        self.assertIn("@media (min-width:1200px) and (max-width:1359.98px){.det{width:360px}", css)
        self.assertIn(".det{position:fixed;inset:0;width:100%;max-width:none;height:100%;border:0;border-radius:0;box-shadow:none}", css)
        self.assertNotIn("grid-template-columns:248px minmax(0,1fr) 400px", css)  # 中间不因详情打开而变窄
        self.assertEqual(build.THEME_LIGHT["sh-det"], "0 16px 48px rgba(0,0,0,.16),0 2px 6px rgba(0,0,0,.06)")

    def test_narrow_bar_and_hidden_empty_columns(self):
        r = self.page([self.card("a", 任务="甲")], "click($('.segt.nv button[data-v=\"stages\"]'));"
                      "return {note:txt($('.gnote')),seg:$$('.pj-track .seg').map(function(b){return b.getAttribute('data-k');}),"
                      "pressed:$('.segt.nv [aria-pressed=\"true\"]').getAttribute('data-v')};", width=375)
        self.assertEqual(r["note"], "没有任务：项目负责人、产品经理、设计师、架构师、测试、运维")
        self.assertEqual(r["seg"], ["p0", "p1"])
        self.assertEqual(r["pressed"], "stages")

    def test_empty_columns_same_width_with_header(self):
        # 设计稿第 3 版：空岗位列不再收窄，和有卡的列同宽（B53 起 184），列头照常（头像、岗位名、0），正文一行“没有任务”
        r = self.page([self.card("a", 任务="甲", 当前环节="工程师")], "click($('.vbtn[data-v=\"stages\"]'));"
                      "var c=$('.col.e[data-k=\"col-测试\"]');"
                      "return {head:[txt(c.querySelector('.av')),txt(c.querySelector('.cname')),txt(c.querySelector('.ccnt'))],"
                      "body:txt(c.querySelector('.cnone')),cards:c.querySelectorAll('a.card').length,"
                      "order:$$('.col').map(function(x){return x.getAttribute('data-role');})};")
        self.assertEqual(r["head"], [build.ROLE_INITIAL["测试"], "测试", "0"])
        self.assertEqual((r["body"], r["cards"]), ("没有任务", 0))
        self.assertEqual(r["order"], list(build.STAGES[:7]))  # 流水线顺序不变，空列也占位
        css = build.CSS
        self.assertIn(".col{flex:none;width:184px;", css)  # B53 设计第 4 版：所有列统一 184
        self.assertNotRegex(css, r"\.col\.e\{[^}]*width")  # 宽屏下空列没有单独的宽度
        self.assertIn(".col.e{display:none}", css)  # < 900 空岗位照旧合成一行

    def test_card_bottom_row_wraps_not_truncates(self):
        # B53 返工 1：列宽 184 时卡片底行放不下就换行（时间掉到第二行靠右），标记也换行；返工次数、时间、卡住原因都不用省略号截。
        # 假 DOM 没有排版，真实溢出由浏览器逐卡检查（见 B53 开发说明“返工 1”）；这里锁住样式和结构
        css = build.CSS
        self.assertRegex(css, r"\.cmeta\{[^}]*flex-wrap:wrap")
        self.assertIn(".cmeta .ago{margin-left:auto}", css)
        self.assertRegex(css, r"\.ago\{white-space:nowrap")
        self.assertRegex(css, r"\.rw\{[^}]*white-space:nowrap")
        r = self.page([self.card("a", 任务="甲", 状态="等你决定", 等你决定="选", 返工次数="12", 更新时间="2026-11-01 09:00")],
                      "click($('.vbtn[data-v=\"stages\"]'));var c=byText('a.card','甲');"
                      "return {mk:c.querySelector('.mk').className,txt:txt(c.querySelector('.mk')),rw:txt(c.querySelector('.rw')),"
                      "ago:txt(c.querySelector('.ago')),ell:c.querySelectorAll('.cmeta .ell').length};")
        self.assertEqual(r, {"mk": "mk w", "txt": "等你决定 · 也卡住", "rw": "返工 12", "ago": "36 天前", "ell": 0})

    def test_focus_ring_keyboard_only(self):
        css = build.CSS
        self.assertIn(":focus{outline:none}:focus-visible{outline:2px solid var(--blue);outline-offset:-2px}", css)
        # 选中的卡是灰色描边（阴影），不是蓝色焦点框；换列（局部刷新）不会冒出蓝框
        self.assertIn(".card.on{box-shadow:var(--sh-sel)}", css)
        for theme in (build.THEME_LIGHT, build.THEME_DARK):
            self.assertNotIn(theme["blue"], theme["sh-sel"])
        self.assertIsNone(re.search(r"\.card\.on[^{]*\{[^}]*outline", css))
        self.assertNotIn(":focus{", css.replace(":focus{outline:none}", ""))


# 假项目栏：滑动区屏幕左边 100、可视宽 VIEW；按钮宽 WIDTHS，间距 2，滑动区内边距 3。只用 node 跑项目栏脚本 pjBar。
PJ_HARNESS = r"""
var SL=100,L={tr:{},sc:{},doc:{},win:{}},log=[];
function cl(){var c={};return {toggle:function(k,v){if(v)c[k]=1;else delete c[k];},contains:function(k){return !!c[k];}};}
function on(m){return function(t,f){(m[t]=m[t]||[]).push(f);};}
function fire(m,t,e){(m[t]||[]).forEach(function(f){f(e);});}
var sc={_x:0,children:[],style:{},clientWidth:VIEW,classList:cl(),addEventListener:on(L.sc)};
Object.defineProperty(sc,'scrollWidth',{get:function(){var w=6;WIDTHS.forEach(function(x,i){w+=x+(i?2:0);});return w;}});
Object.defineProperty(sc,'scrollLeft',{get:function(){return this._x;},set:function(v){var m=Math.max(0,this.scrollWidth-this.clientWidth);
  log.push(this.style.scrollBehavior==='auto'?'instant':'smooth');this._x=Math.max(0,Math.min(m,v));}});
sc.getBoundingClientRect=function(){return {left:SL,right:SL+VIEW,width:VIEW,top:0,bottom:24};};
sc.contains=function(e){return sc.children.indexOf(e)>=0;};
sc.querySelector=function(q){var m=/data-k="([^"]+)"/.exec(q);return sc.children.filter(function(c){return c._k===m[1];})[0]||null;};
WIDTHS.forEach(function(w,i){var off=3;for(var j=0;j<i;j++)off+=WIDTHS[j]+2;
  var n={scrollWidth:NAMEW[i],clientWidth:Math.min(NAMEW[i],w-30),textContent:'名'+i};
  var it={_k:'p'+(i+1),classList:{contains:function(k){return k==='seg';}},getAttribute:function(k){return k==='data-k'?this._k:null;},
    closest:function(q){return q==='.seg'?it:null;},contains:function(e){return e===it;},matches:function(q){return q===':focus-visible'?FV:true;},
    querySelector:function(){return n;},getBoundingClientRect:function(){var l=SL+off-sc._x;return {left:l,right:l+w,width:w,top:0,bottom:24};}};
  sc.children.push(it);});
function arr(d){var a={'data-dir':String(d)};return {getAttribute:function(k){return a[k];},setAttribute:function(k,v){a[k]=v;},
  closest:function(q){return q==='.pj-arr'?this:null;}};}
var aL=arr(-1),aR=arr(1);
var tr={classList:cl(),addEventListener:on(L.tr),contains:function(e){return e===aL||e===aR||sc.contains(e);},
  querySelector:function(q){return q==='.pj-sc'?sc:q.indexOf('"-1"')>0?aL:aR;}};
var attrs={'data-view':'mixed','data-project':SEL,'data-range':'10'};
var tip={style:{},setAttribute:function(){},offsetWidth:120,hidden:false};
var document={readyState:'complete',body:{getAttribute:function(k){return attrs[k];},setAttribute:function(k,v){attrs[k]=v;},appendChild:function(){}},
  documentElement:{clientWidth:1200},activeElement:null,addEventListener:on(L.doc),getElementById:function(){return null;},
  querySelector:function(q){return q==='.pj-track'?tr:null;},createElement:function(){return tip;}};
var window={addEventListener:on(L.win),scrollTo:function(){}},location={pathname:'/',search:'',hash:''},history={state:null,replaceState:function(){}};
var localStorage={getItem:function(){return null;},setItem:function(){}};
function requestAnimationFrame(f){f();return 0;}
eval(PJ);pjBar(tr);
function st(){var v=sc.children.filter(function(c){var r=c.getBoundingClientRect();return r.left>=SL-.5&&r.right<=SL+VIEW+.5;}).map(function(c){return c._k;});
  return {x:sc._x,ov:tr.classList.contains('ov'),fl:sc.classList.contains('fl'),fr:sc.classList.contains('fr'),
    l:aL.getAttribute('aria-disabled'),r:aR.getAttribute('aria-disabled'),vis:v,
    first:sc.children.map(function(c){return c.getBoundingClientRect().left-SL;}).filter(function(x){return x>=0;})[0]};}
function click(a){fire(L.tr,'click',{target:a});fire(L.sc,'scroll',{});return st();}
var FV=MODE!=='mouse';
var out={load:st(),loadLog:log.slice(),right:[],left:[]};
for(var i=0;i<30&&aR.getAttribute('aria-disabled')!=='true';i++)out.right.push(click(aR));
for(i=0;i<30&&aL.getAttribute('aria-disabled')!=='true';i++)out.left.push(click(aL));
var it=sc.children[FOCUS],other=sc.children[FOCUS+1];
function tp(){return {hidden:tip.hidden,text:tip.textContent||''};}
function over(b,from){fire(L.tr,'mouseover',{target:b,relatedTarget:from||null});}
function leave(b,to){fire(L.tr,'mouseout',{target:b,relatedTarget:to||null});}
function steps(a,done){if(!a.length)return done();var s=a.shift();s[0]();setTimeout(function(){steps(a,done);},s[1]);}
if(MODE==='mouse'){
  // 鼠标：悬停出提示，点击（按钮得焦点但不是 :focus-visible），移开再悬停再移开，提示必须收掉
  tip.hidden=true;out.m=[];
  steps([[function(){over(it);},450],[function(){out.m.push(tp());document.activeElement=it;fire(L.sc,'focusin',{target:it});fire(L.tr,'focusin',{target:it});fire(L.tr,'click',{target:it});},250],
    [function(){out.m.push(tp());leave(it);},50],[function(){out.m.push(tp());over(it);},450],[function(){out.m.push(tp());leave(it);},250],
    [function(){out.m.push(tp());},0]],function(){console.log(JSON.stringify(out));});
}else{
  document.activeElement=it;fire(L.sc,'focusin',{target:it});fire(L.tr,'focusin',{target:it});fire(L.sc,'scroll',{});
  out.focus=st();
  // 键盘聚焦期间鼠标从别的按钮上经过再移开：回到聚焦按钮的提示
  steps([[function(){},300],[function(){out.tip=tp();over(other);},450],[function(){out.over=tp();leave(other);},50],[function(){out.after=tp();},0]],
    function(){console.log(JSON.stringify(out));});
}
"""


class ProjectBarTest(PageBase):
    """B48 / B49：< 900 页头的项目栏一行，“全部”固定最左，放不下时 ‹ › 翻一屏；名字被截断才出提示。B50 起只在窄屏用。"""

    def test_structure(self):
        names = ["Meadow", "Birch", "Summit Driftwood Marble Birch Meadow"]
        config = {"stale_days": 3, "projects": [{"name": n, "path": str(self.root / n)} for n in names]}
        cards = [self.card(f"{n}/a", source=n, 项目=n) for n in names]
        steps = ("var tr=$('.pj-track');return tr.children.map(function(c){return {cls:c.className,k:c.getAttribute('data-k'),dir:c.getAttribute('data-dir'),"
                 "label:c.getAttribute('aria-label'),dis:c.getAttribute('aria-disabled'),"
                 "kids:c.className==='pj-sc'?c.children.map(function(b){return [b.getAttribute('data-k'),b.getAttribute('title'),b.disabled,txt(b)];}):null};});")
        r = self.page(cards, steps, config, [build.Missing("Driftwood", "/nope")], width=375)
        self.assertEqual([c["cls"] for c in r], ["seg on", "pj-arr", "pj-sc", "pj-arr"])  # 全部在滑动区外、‹ 紧跟其后
        self.assertEqual((r[1]["dir"], r[1]["label"], r[1]["dis"]), ("-1", "项目栏向左翻", "true"))  # 用 aria-disabled，焦点不丢
        self.assertEqual((r[3]["dir"], r[3]["label"], r[3]["dis"]), ("1", "项目栏向右翻", "true"))
        kids = r[2]["kids"]
        self.assertEqual([k[0] for k in kids], ["p1", "p2", "p3", None])
        self.assertEqual([k[1] for k in kids], [None, None, None, "找不到路径：/nope"])  # 项目按钮不用原生 title（自制提示）
        self.assertEqual(kids[-1][2:], [True, "Driftwood⚠"])  # 目录不存在的排最后

    def test_css(self):
        css = build.CSS
        self.assertIn(".pj-arr{display:none;", css)  # 放得下时不出箭头
        self.assertIn(".pj-track.ov .pj-arr{display:flex}", css)
        self.assertIn('.pj-arr[aria-disabled="true"]{color:var(--fg4);', css)
        self.assertIn("@media (prefers-reduced-motion:no-preference){.pj-sc{scroll-behavior:smooth}}", css)
        self.assertIn(".pj-tip{position:fixed;", css)

    def run_js(self, widths, view, sel="p0", focus=0, namew=None, mode="") -> dict:
        node = 假页面.node_or_skip(self)
        namew = namew or [40] * len(widths)
        code = (f"var PJ={json.dumps(build.PJ_JS)},WIDTHS={json.dumps(widths)},VIEW={view},SEL={json.dumps(sel)},"
                f"FOCUS={focus},NAMEW={json.dumps(namew)},MODE={json.dumps(mode)};" + PJ_HARNESS)
        r = subprocess.run([node, "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_fits_no_arrows(self):
        out = self.run_js([60, 60, 60], 400)
        self.assertEqual({k: out["load"][k] for k in ("ov", "fl", "fr", "l", "r")},
                         {"ov": False, "fl": False, "fr": False, "l": "true", "r": "true"})
        self.assertEqual(out["right"], [])

    def test_page_right_aligns_half_visible_button(self):
        # 18 个 100 宽的按钮、可视 600：第 6 个（left 513）露一半，翻页后它变成最左一个，留 24 渐隐区
        out = self.run_js([100] * 18, 600)
        load = out["load"]
        self.assertEqual((load["ov"], load["fl"], load["fr"], load["l"], load["r"]), (True, False, True, "true", "false"))
        first = out["right"][0]
        self.assertEqual(first["x"], 513 - 24)
        self.assertEqual(first["vis"][0], "p6")
        self.assertEqual((first["fl"], first["fr"], first["l"], first["r"]), (True, True, "false", "false"))
        last = out["right"][-1]
        self.assertEqual((last["fr"], last["r"], last["l"]), (False, "true", "false"))  # 到头：› 变灰、右侧渐隐消失
        self.assertIn("p18", last["vis"])
        xs = [s["x"] for s in out["right"]]
        self.assertEqual(xs, sorted(set(xs)))  # 每次都往前走
        back = out["left"][-1]
        self.assertEqual((back["x"], back["l"], back["fl"]), (0, "true", False))
        self.assertEqual(out["loadLog"], [])  # 选“全部”时打开不滚

    def test_button_wider_than_view_never_stuck(self):
        # 375 宽时可视区可能比一个按钮还窄：翻页退化成“下一个按钮”，不能原地不动
        out = self.run_js([160] * 6, 150)
        xs = [s["x"] for s in out["right"]]
        self.assertTrue(xs and xs == sorted(set(xs)), xs)
        self.assertEqual(out["right"][-1]["r"], "true")
        ys = [s["x"] for s in out["left"]]
        self.assertTrue(ys and ys == sorted(set(ys), reverse=True), ys)
        self.assertEqual(ys[-1], 0)

    def test_selected_scrolled_in_on_load(self):
        # 记住的是第 15 个：打开就瞬间滚到它，离边缘留 24
        out = self.run_js([100] * 18, 600, sel="p15")
        self.assertIn("p15", out["load"]["vis"])
        self.assertEqual(out["loadLog"], ["instant"])

    def test_focus_scrolls_in_and_tip_only_when_truncated(self):
        out = self.run_js([100] * 18, 600, focus=10, namew=[40] * 10 + [200] + [40] * 7)
        self.assertIn("p11", out["focus"]["vis"])
        self.assertEqual(out["tip"], {"hidden": False, "text": "名10"})
        out = self.run_js([100] * 18, 600, focus=10)
        self.assertTrue(out["tip"]["hidden"])  # 名字没截断：不出提示

    def test_keyboard_focus_tip_survives_mouse_passing(self):
        # B49：Tab 聚焦（:focus-visible）出提示；鼠标经过别的截断按钮时换成它的，移开后回到聚焦按钮
        out = self.run_js([100] * 18, 600, focus=10, namew=[40] * 10 + [200, 200] + [40] * 6)
        self.assertEqual(out["tip"], {"hidden": False, "text": "名10"})
        self.assertEqual(out["over"], {"hidden": False, "text": "名11"})
        self.assertEqual(out["after"], {"hidden": False, "text": "名10"})

    def test_mouse_click_then_leave_hides_tip(self):
        # B49：鼠标点过（按钮有焦点但不是 :focus-visible）后，悬停再移开，提示必须消失
        out = self.run_js([100] * 18, 600, focus=10, namew=[40] * 10 + [200] + [40] * 7, mode="mouse")
        hover, clicked, left, rehover, final = out["m"]
        self.assertEqual(hover, {"hidden": False, "text": "名10"})  # 悬停 0.4 秒出
        self.assertTrue(clicked["hidden"])  # 点击得焦点：不当作键盘聚焦
        self.assertTrue(left["hidden"])
        self.assertEqual(rehover, {"hidden": False, "text": "名10"})
        self.assertTrue(final["hidden"])


THEME_HARNESS = r"""
var store=STORE,attrs={},sets=[];
var root={getAttribute:function(k){return k in attrs?attrs[k]:null;},setAttribute:function(k,v){attrs[k]=v;}};
var localStorage={getItem:function(k){return k in store?store[k]:null;},setItem:function(k,v){store[k]=String(v);sets.push(k);}};
var document={documentElement:root};
eval(HEAD);var out={afterHead:root.getAttribute('data-theme')};
eval(THEME);
setTheme();out.click1=root.getAttribute('data-theme');out.saved1=store[TK];
setTheme();out.click2=root.getAttribute('data-theme');out.saved2=store[TK];
setTheme('dark');setTheme('dark');out.pick=root.getAttribute('data-theme');
out.keys=sets.filter(function(k,i){return sets.indexOf(k)===i;});
console.log(JSON.stringify(out));
"""


def luminance(hex_color: str) -> float:
    def ch(v: int) -> float:
        c = v / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def blend(base: str, rgba: str) -> str:
    """半透明颜色叠在实底上得到的颜色。"""
    m = re.match(r"rgba\((\d+),(\d+),(\d+),([\d.]+)\)", rgba)
    a = float(m[4])
    return "#" + "".join(f"{round(int(base[i:i + 2], 16) * (1 - a) + int(m[j]) * a):02x}" for i, j in ((1, 1), (3, 2), (5, 3)))


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


class ThemeTest(PageBase):
    def test_both_themes_in_css(self):
        out = self.render([self.card("a")])
        style = out.split("<style>", 1)[1].split("</style>", 1)[0]
        self.assertIn(":root{color-scheme:light;--bg:#f5f5f7;", style)
        self.assertNotIn("prefers-color-scheme", out)  # 默认浅色，不跟随系统（B27）
        self.assertIn(':root[data-theme="dark"]{color-scheme:dark;--bg:#1c1c1e;', style)
        self.assertEqual(set(build.THEME_LIGHT), set(build.THEME_DARK))

    def test_every_var_defined(self):
        import serve  # noqa: F401  服务模式也用同一个页面
        out = self.render([self.card("a", 状态="等你决定", 等你决定="x"), self.card("b", 返工次数="3"), self.card("c", 状态="已完成")])
        used = set(re.findall(r"var\(--([a-z0-9-]+)\)", out + build.LOGO))
        self.assertTrue(len(used) > 20)
        self.assertEqual(used - set(build.THEME_LIGHT), set())

    def test_no_hardcoded_colors_left(self):
        # 主题变量以外只允许彩色图标上的白字；页面脚本里不写颜色；页头图标的颜色全走 --logo-*（B43）
        self.assertEqual(set(re.findall(r"#[0-9a-fA-F]{3,8}\b", build.CSS)), {"#ffffff"})
        self.assertEqual(set(re.findall(r"rgba?\([^)]*\)", build.CSS)), set())
        out = self.render([self.card("a")])
        body = out.split("</head>", 1)[1].split('id="board-data">', 1)[1].split("</script>", 1)[1]
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{6}\b|rgba?\(", body))

    def test_logo_new_icon_uses_theme_vars(self):
        # B43：页头图标（深色圆角底、3×3 圆点、左上橙点），颜色只用变量；B50 起放成 <symbol>，三处用 <use> 引用
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", build.LOGO))
        self.assertEqual(build.LOGO.count("<circle"), 9)
        self.assertEqual(set(re.findall(r"var\(--([a-z0-9-]+)\)", build.LOGO)),
                         {"logo-bg", "logo-ring", "logo-org", "logo-dot", "logo-dim"})
        out = self.render([self.card("a")])
        self.assertEqual(out.count(build.LOGO), 1)
        self.assertIn('<symbol id="soloco-logo"', out)
        for k in ("logo-bg", "logo-dot", "logo-dim", "logo-org"):  # 图形本身两套主题同色，和标签页图标一致
            self.assertEqual(build.THEME_LIGHT[k], build.THEME_DARK[k])
            self.assertIn(f'fill="{build.THEME_LIGHT[k]}"', build.FAVICON_SVG)
        self.assertEqual(build.THEME_LIGHT["logo-ring"], "rgba(255,255,255,0)")
        self.assertEqual(build.THEME_DARK["logo-ring"], "rgba(255,255,255,.22)")
        r = self.page([self.card("a")], "return [$$('.brand use').length,$$('.rail use').length];")
        self.assertEqual(r, [1, 1])

    def test_head_script_sets_theme_before_body(self):
        out = self.render([self.card("a")])
        head = out.split("</head>", 1)[0]
        self.assertIn("localStorage.getItem('soloco-board-theme')", head)
        self.assertIn("document.documentElement.setAttribute('data-theme',t)", head)
        self.assertLess(head.index("<style>"), head.index("<script>"))

    def test_toggle_buttons(self):
        # 宽屏左栏底部“浅色 / 深色”分段；图标栏和窄屏页头是一个切换按钮
        r = 假页面.run_page(self, self.model([self.card("a")]),
                         "var o={seg:$$('.side .segt button').map(function(b){return [txt(b),b.getAttribute('aria-pressed')];})};"
                         "click($('.side .segt button[data-t=\"dark\"]'));o.dark=document.documentElement.getAttribute('data-theme');"
                         "o.seg2=$('.side .segt [aria-pressed=\"true\"]').getAttribute('data-t');o.rail=$('.rail .thm').getAttribute('aria-label');"
                         "click($('.rail .thm'));o.back=document.documentElement.getAttribute('data-theme');return o;")
        self.assertEqual(r["r"], {"seg": [["浅色", "true"], ["深色", "false"]], "dark": "dark", "seg2": "dark", "rail": "切换到浅色", "back": "light"})
        self.assertEqual(r["store"], {"soloco-board-theme": "light"})

    def run_theme(self, store: dict) -> dict:
        node = 假页面.node_or_skip(self)
        head = build.THEME_HEAD_SCRIPT.replace("__TK__", build.THEME_KEY)
        theme = build.THEME_JS.replace("__TK__", build.THEME_KEY)
        code = (f"var HEAD={json.dumps(head)},THEME={json.dumps(theme)},STORE={json.dumps(store)},TK={json.dumps(build.THEME_KEY)};" + THEME_HARNESS)
        r = subprocess.run([node, "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_default_light_then_toggle(self):
        # 没选过：浅色（不看系统），第一次切换到深色（B27）
        out = self.run_theme({})
        self.assertIsNone(out["afterHead"])  # 不写属性，CSS 默认就是浅色
        self.assertEqual((out["click1"], out["saved1"]), ("dark", "dark"))
        self.assertEqual((out["click2"], out["saved2"]), ("light", "light"))
        self.assertEqual(out["pick"], "dark")
        self.assertEqual(out["keys"], ["soloco-board-theme"])  # 只写主题这一个 key

    def test_dark_system_unset_is_not_dark(self):
        page = self.render([self.card("a")])
        self.assertNotIn("prefers-color-scheme", page)
        style = page.split("<style>", 1)[1].split("</style>", 1)[0]
        self.assertEqual(style.count("color-scheme:dark"), 1)
        self.assertNotIn("matchMedia('(prefers-color", page)

    def test_saved_choice_restored(self):
        out = self.run_theme({"soloco-board-theme": "dark"})
        self.assertEqual((out["afterHead"], out["click1"]), ("dark", "light"))
        out = self.run_theme({"soloco-board-theme": "<bad>"})
        self.assertIsNone(out["afterHead"])  # 无效值忽略，按没选过：浅色
        self.assertEqual(out["click1"], "dark")
        out = self.run_theme({"soloco-board-theme": "light"})
        self.assertEqual((out["afterHead"], out["click1"]), ("light", "dark"))

    def test_text_contrast(self):
        # 正文和状态文字在两套主题里都 ≥ 4.5:1；占位灰（fg4）照设计稿原值，不在此列
        for theme in (build.THEME_LIGHT, build.THEME_DARK):
            for fg, bg in (("fg", "bg"), ("fg", "card"), ("fg", "col"), ("fg", "side"), ("fg2", "card"), ("fg2", "bg"), ("fg2", "col"),
                           ("fg3", "card"), ("fg3", "bg"), ("ask-ink", "ask-bg"), ("red-ink", "red-bg"), ("green-ink", "green-bg"),
                           ("red-ink", "card"), ("inv-fg", "inv-bg"), ("blue-t", "card")):
                self.assertGreaterEqual(contrast(theme[fg], theme[bg]), 4.5, (fg, bg, theme[fg], theme[bg]))
            # 返工 1：辅助文字（时间线时间、“最新在上”、空状态、左栏 / 列头计数）都用 fg3，连半透明底叠出来的颜色也要 ≥ 4.5
            for bg in ("bg", "side", "col", "card", "hover", "ask-bg", "red-bg", "green-bg"):
                self.assertGreaterEqual(contrast(theme["fg3"], theme[bg]), 4.5, ("fg3", bg))
            for base, top in (("side", "sel"), ("bg", "seg"), ("side", "seg"), ("bg", "sel")):
                self.assertGreaterEqual(contrast(theme["fg3"], blend(theme[base], theme[top])), 4.5, ("fg3", base, top))
        # fg4 只留给图形和禁用的控件，不再给文字用
        css = build.CSS
        for rule in re.findall(r"([^{}]+)\{([^{}]*color:var\(--fg4\)[^{}]*)\}", css):
            self.assertRegex(rule[0].strip(), r"pj-arr\[aria-disabled|^\.tb\[aria-disabled=.true.\]$", rule)


if __name__ == "__main__":
    unittest.main()

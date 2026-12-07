"""board/build.py 的单元测试（只用标准库）。

    python3 -m unittest discover -s board/测试 -v

不写 board/看板.html：直接调用 render()，状态卡放在临时目录。
"""

from __future__ import annotations

import re
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build  # noqa: E402

NOW = datetime(2026, 12, 7, 21, 23)
FIELDS = {"项目": "Meadow", "任务": "任务", "档位": "中", "当前环节": "工程师", "状态": "进行中", "返工次数": "0", "等你决定": "无", "更新时间": "2026-12-07 10:00"}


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
    def test_messages(self):
        self.assertEqual(self.card("a", 档位="中等").errors, ["档位 写成了「中等」，应为 小 / 中 / 大"])
        self.assertEqual(self.card("b", 当前环节=None).errors, ["缺少字段：当前环节"])
        self.assertEqual(self.card("c", 更新时间="12月6日").errors, ["更新时间 格式不对：「12月6日」，应为 YYYY-MM-DD HH:MM"])
        self.assertEqual(self.card("d", 状态="暂停").errors, ["状态 取值「暂停」不在可选范围内"])
        self.assertEqual(self.card("e", 返工次数="两次").errors, ["返工次数 不是整数：「两次」"])
        self.assertEqual(self.card("f", 当前环节="前端").errors, ["当前环节「前端」不是 7 个岗位之一"])
        self.assertEqual(self.card("g", 项目=None, 任务=None).errors, ["缺少字段：项目、任务"])
        empty = self.root / "h" / "状态.md"
        empty.parent.mkdir()
        empty.write_text("\n", encoding="utf-8")
        self.assertEqual(build.read_card(empty).errors, ["文件为空"])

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


class RenderTest(Base):
    def test_escape_and_no_external(self):
        evil = '<img src=x onerror=alert(1)>"\''
        out = self.render([self.card("a", 任务=evil, 项目=evil, 状态="等你决定", 等你决定=evil)])
        self.assertNotIn("<img", out)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", out)
        self.assertIsNone(re.search(r"https?://", out))

    def test_project_names_in_script_are_safe(self):
        out = self.render([self.card("a", 项目="</script><b>x")])
        script = out.split("<script>", 1)[1].split("</script>", 1)[0]
        self.assertNotIn("</script", script)
        self.assertIn("\\u003c/script\\u003e", script)

    def test_localstorage_only_three_choices(self):
        out = self.render([self.card("a")])
        script = out.split("<script>", 1)[1].split("</script>", 1)[0]
        self.assertEqual(script.count("localStorage.setItem"), 1)
        self.assertIn("{view:b.getAttribute('data-view'),project:", script)
        self.assertIn("range:b.getAttribute('data-range')}", script)

    def test_waiting_counts_in_lead_column(self):
        out = self.render([self.card("a", 状态="等你决定", 当前环节="设计师", 等你决定="选 A 还是 B")])
        self.assertIn("含等你决定 1（停在各环节）", out)
        self.assertIn(">设计师</span></a>", out)  # 引用行右侧写原环节

    def test_stats_match_terminal_definition(self):
        cards = [
            self.card("a", 状态="等你决定", 返工次数="3"),   # 等你决定且卡住：只算等你决定
            self.card("b", 返工次数="2"),                     # 卡住
            self.card("c", 状态="已完成"),
        ]
        out = self.render(cards)
        main = out.split('data-p="p0"', 1)[1].split("</main>", 1)[0]
        nums = re.findall(r"letter-spacing:-\.01em;[^>]*>(\d+)</span>", main)
        self.assertEqual(nums[:4], ["1", "1", "2", "1"])
        self.assertIn("也卡住：<span>已返工 3 次</span>", main)

    def test_missing_project(self):
        out = self.render([self.card("a")], missing=[build.Missing("官网", "/nope/官网")])
        self.assertIn("找不到路径：/nope/官网", out)
        self.assertIn("项目「<span>官网</span>」的目录不存在", out)
        self.assertIn("disabled", out)


class ArgsTest(unittest.TestCase):
    def test_defaults(self):
        a = build.parse_args([])
        self.assertFalse(a.open)
        self.assertIsNone(a.config)
        self.assertIsNone(a.now)

    def test_test_only_args(self):
        a = build.parse_args(["--config", "x.json", "--now", "2026-12-07 21:23", "--open"])
        self.assertEqual((a.config, a.now, a.open), ("x.json", "2026-12-07 21:23", True))


if __name__ == "__main__":
    unittest.main()

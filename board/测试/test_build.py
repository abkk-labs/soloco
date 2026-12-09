"""board/build.py 的单元测试（只用标准库）。

    python3 -m unittest discover -s board/测试 -v

不写 board/看板.html：直接调用 render()，状态卡放在临时目录。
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
        self.assertEqual(self.card("f", 当前环节="前端").errors, ["当前环节「前端」不是 12 个岗位之一"])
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


class RenderTest(Base):
    def test_escape_and_no_external(self):
        evil = '<img src=x onerror=alert(1)>"\''
        out = self.render([self.card("a", 任务=evil, 项目=evil, 状态="等你决定", 等你决定=evil)])
        self.assertNotIn("<img", out)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", out)
        self.assertIsNone(re.search(r"https?://", out))

    def test_project_names_in_script_are_safe(self):
        out = self.render([self.card("a", 项目="</script><b>x")])
        script = out.split("</head>", 1)[1].split("<script>", 1)[1].split("</script>", 1)[0]  # body 开头的脚本
        self.assertNotIn("</script", script)
        self.assertIn("\\u003c/script\\u003e", script)

    def test_localstorage_only_three_choices(self):
        out = self.render([self.card("a")])
        script = out.split("</head>", 1)[1].split("<script>", 1)[1].split("</script>", 1)[0]
        # 两处写入：三项选择存在 soloco-board，主题单独存在 soloco-board-theme（B26）
        self.assertEqual(script.count("localStorage.setItem"), 2)
        self.assertEqual(script.count("localStorage.setItem(K,"), 1)
        self.assertIn("localStorage.setItem('soloco-board-theme',nx)", script)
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


class LegacyStageTest(Base):
    """B16：旧岗位名“总负责人”照常识别，按“项目负责人”显示和归列。"""

    def test_old_name_is_valid_and_normalized(self):
        old = self.card("a", 当前环节="总负责人")
        self.assertEqual(old.errors, [])
        self.assertEqual(old.field_errors, {})
        self.assertEqual(old.fields["当前环节"], "项目负责人")
        self.assertEqual(self.card("b", 当前环节="项目负责人").errors, [])

    def test_old_and_new_land_in_same_column(self):
        cards = [self.card("a", 任务="旧卡", 当前环节="总负责人"), self.card("b", 任务="新卡", 当前环节="项目负责人")]
        tasks = [build.make_task(c, NOW, 3, {}) for c in cards]
        cols = build.build_columns(tasks, {"wait": "w", "stuck": "s"})
        self.assertEqual(cols[0].role, "项目负责人")
        self.assertEqual(sorted(t.n for t in cols[0].reg), ["新卡", "旧卡"])
        self.assertEqual(sum(c.count for c in cols), 2)
        out = self.render(cards)
        self.assertNotIn("总负责人", out)
        self.assertIn("等你决定计入项目负责人", out)
        self.assertIn(">项</span>", out)  # 列头头像

    def test_old_name_waiting_shows_new_name(self):
        out = self.render([self.card("a", 当前环节="总负责人", 状态="等你决定", 等你决定="选 A 还是 B")])
        self.assertIn("含等你决定 1（停在各环节）", out)
        self.assertNotIn("总负责人", out)
        self.assertIn(">项</span>项目负责人</span>", out)  # 等你决定行的岗位徽标


class DoneStageTest(Base):
    """B29：状态为“已完成”时，当前环节写什么都放行；未完成或状态写错时照旧校验。"""

    def test_done_with_any_stage_is_valid(self):
        for i, stage in enumerate(("完成", "已完成", "—")):
            c = self.card(f"a{i}", 状态="已完成", 当前环节=stage)
            self.assertEqual(c.errors, [])
            self.assertEqual(c.field_errors, {})
            self.assertEqual(c.fields["当前环节"], stage)

    def test_open_with_done_stage_still_errors(self):
        c = self.card("b", 当前环节="完成")
        self.assertEqual(c.errors, ["当前环节「完成」不是 12 个岗位之一"])
        self.assertEqual(c.field_errors, {"当前环节": "不是岗位之一"})

    def test_bad_status_does_not_release_stage(self):
        c = self.card("c", 状态="完成了", 当前环节="完成")
        self.assertEqual(c.errors, ["当前环节「完成」不是 12 个岗位之一", "状态 取值「完成了」不在可选范围内"])
        self.assertEqual(c.field_errors, {"当前环节": "不是岗位之一", "状态": "不在可选范围"})

    def test_done_card_listed_not_in_columns(self):
        cards = [self.card("a", 任务="做完了", 状态="已完成", 当前环节="完成"), self.card("b", 任务="在做")]
        tasks = [build.make_task(c, NOW, 3, {}) for c in cards]
        cols = build.build_columns([t for t in tasks if not t.done], {"wait": "w", "stuck": "s"})
        self.assertEqual(sum(c.count for c in cols), 1)
        out = self.render(cards)
        done = out.split('-done"', 1)[1]
        self.assertIn("做完了", done)
        self.assertEqual([c for c in cards if c.errors], [])


class SectorTest(Base):
    """B34：运营板块的 5 个岗位；“按环节”按板块分组，只显示有卡的板块。"""

    OPS = ["用户运营", "内容运营", "活动运营", "数据运营", "审核"]

    def board(self, out: str) -> str:
        """“全部 + 混排”的“按环节”区。"""
        main = out.split('data-p="p0"', 1)[1].split("</main>", 1)[0]
        return main.split('<div class="v-mixed" style="display:contents;">', 1)[1].split('<div class="v-project"', 1)[0]

    def heads(self, html: str) -> list[str]:
        """列头 / 泳道头里的岗位名（头像后紧跟的名字）。"""
        return re.findall(r'flex:none;">.</span><span style="font-weight:600;color:var\(--fg[0-9]?\);[^"]*">([^<]+)</span>', html)

    def test_stage_list_single_source(self):
        self.assertEqual(build.STAGES, ["项目负责人", "产品经理", "设计师", "架构师", "工程师", "测试", "运维"] + self.OPS)
        self.assertEqual([r for _, rs in build.SECTORS for r in rs], build.STAGES[1:])
        self.assertEqual(list(build.ROLE_INITIAL), build.STAGES)
        self.assertEqual([build.ROLE_INITIAL[r] for r in self.OPS], ["用", "内", "活", "数", "审"])

    def test_ops_roles_pass_validation(self):
        for i, role in enumerate(self.OPS):
            self.assertEqual(self.card(f"o{i}", 当前环节=role).errors, [], role)

    def test_other_names_still_rejected(self):
        for i, role in enumerate(["运营", "前端", "审核员", "用户"]):
            self.assertEqual(self.card(f"x{i}", 当前环节=role).errors, [f"当前环节「{role}」不是 12 个岗位之一"], role)

    def test_dev_only_unchanged_structure(self):
        out = self.render([self.card("a"), self.card("b", 当前环节="项目负责人", 状态="等你决定", 等你决定="选")])
        self.assertNotIn("data-sector", out)
        board = self.board(out)
        self.assertEqual(board.count("grid-template-columns:repeat(7,minmax(0,1fr))"), 1)
        self.assertNotIn("repeat(5,", board)
        heads = self.heads(board)
        self.assertEqual(heads, build.STAGES[:7] * 2)  # 宽屏网格 + 窄屏泳道
        for role in self.OPS:
            self.assertNotIn(role, out)

    def test_no_open_cards_message_counts_shown_roles(self):
        out = self.render([self.card("a", 状态="已完成")])
        self.assertIn("7 位员工手上都是空的", out)
        out = self.render([self.card("a", 状态="已完成", 当前环节="审核")])
        self.assertIn("6 位员工手上都是空的", out)

    def test_both_sectors_two_groups(self):
        out = self.render([
            self.card("a"),
            self.card("b", 当前环节="审核", 返工次数="2"),
            self.card("c", 当前环节="用户运营", 状态="等你决定", 等你决定="选哪个"),
        ])
        board = self.board(out)
        wide = board.split('<div class="only-ml"', 1)[0]
        narrow = board.split('<div class="only-ml"', 1)[1]
        for part in (wide, narrow):
            self.assertEqual(re.findall(r'data-sector="([^"]+)"', part), ["开发", "运营"])
        self.assertIn("grid-template-columns:repeat(7,minmax(0,1fr))", wide)
        self.assertIn("grid-template-columns:repeat(5,minmax(0,1fr))", wide)
        heads = self.heads(board)
        self.assertEqual(heads, build.STAGES * 2)
        self.assertEqual(heads.count("项目负责人"), 2)  # 宽屏、窄屏各一次，不重复
        # 运营组排在开发组之后
        self.assertLess(wide.index('data-sector="开发"'), wide.index('data-sector="运营"'))
        # 等你决定 / 卡住 引用运营岗位：首字头像能显示
        self.assertIn(">用</span>用户运营</span>", out)
        self.assertIn(">审</span>审核</span>", out)
        self.assertIn(">用户运营</span></a>", out)  # 项目负责人列里的等你决定引用写原环节

    def test_ops_only_shows_lead_plus_ops(self):
        out = self.render([self.card("a", 当前环节="内容运营"), self.card("b", 当前环节="项目负责人")])
        self.assertNotIn("data-sector", out)
        board = self.board(out)
        self.assertIn("grid-template-columns:repeat(6,minmax(0,1fr))", board)
        self.assertEqual(self.heads(board), (["项目负责人"] + self.OPS) * 2)
        for role in ("产品经理", "工程师", "运维"):
            self.assertNotIn(role, board)

    def test_sector_detection(self):
        # 已完成卡写“完成”不算任何板块；已完成卡写运营岗位名算运营；只有项目负责人的卡按开发显示
        groups = lambda cards: [n for n, _ in build.board_groups([build.make_task(c, NOW, 3, {}) for c in cards])]
        self.assertEqual(groups([]), ["开发"])
        self.assertEqual(groups([self.card("a", 当前环节="项目负责人")]), ["开发"])
        self.assertEqual(groups([self.card("b", 当前环节="完成", 状态="已完成")]), ["开发"])
        self.assertEqual(groups([self.card("c", 当前环节="审核", 状态="已完成")]), ["运营"])
        self.assertEqual(groups([self.card("d", 当前环节="审核"), self.card("e", 当前环节="测试", 状态="已完成")]), ["开发", "运营"])

    def test_groups_follow_all_projects_when_filtered(self):
        # 分组按配置里全部项目的卡定，切到只有开发卡的项目时也是两组（页面不随筛选重排）
        config = {"stale_days": 3, "projects": [{"name": "Meadow", "path": str(self.root)}, {"name": "Birch", "path": str(self.root)}]}
        out = self.render([self.card("a"), self.card("b", 项目="Birch", 当前环节="审核")], config)
        p1 = out.split('data-p="p1"', 1)[1].split("</main>", 1)[0]
        self.assertIn('data-sector="运营"', p1)

    def test_mixed_dataset(self):
        data = Path(__file__).resolve().parent / "数据" / "mixed" / "config.json"
        config = build.load_config(data)
        cards, missing = build.scan(config, data)
        good = [c for c in cards if not c.errors]
        bad = [c for c in cards if c.errors]
        self.assertEqual([c.errors for c in bad], [["当前环节「前端」不是 12 个岗位之一"]])
        roles = {c.fields["当前环节"] for c in good}
        self.assertTrue(set(self.OPS) <= roles)
        out = build.render(good, bad, config, NOW, missing)
        self.assertEqual(re.findall(r'data-sector="([^"]+)"', self.board(out)), ["开发", "运营"] * 2)


class ProjectOrderTest(Base):
    """B13：项目筛选按名字字母顺序（不区分大小写），“全部”固定第一，与配置书写顺序无关。"""

    def config(self, *names):
        return {"stale_days": 3, "projects": [{"name": n, "path": str(self.root / n)} for n in names]}

    def seg_names(self, out):
        return re.findall(r'data-set="project" data-k="p\d+" title="([^"]*)"', out)

    def test_config_order_does_not_matter(self):
        # birch 小写开头：按码位会排在 Summit 后面，不区分大小写才排在前面
        for order in (("Summit", "birch"), ("birch", "Summit")):
            with self.subTest(order=order):
                cards = [self.card(f"{n}/a", source=n, 项目=n) for n in order]
                self.assertEqual(build.project_list(self.config(*order), cards, set()), ["birch", "Summit"])
                out = self.render(cards, self.config(*order))
                self.assertEqual(self.seg_names(out), ["全部", "birch", "Summit"])

    def test_case_insensitive_and_stable(self):
        cfg = self.config("Beta", "alpha", "Alpha", "ALPHA")
        self.assertEqual(build.project_list(cfg, [], set()), ["ALPHA", "Alpha", "alpha", "Beta"])

    def test_unconfigured_name_sorted_in(self):
        cards = [
            self.card("m/a", source="Summit", 项目="Summit"),
            self.card("m/b", source="Birch", 项目="Birch"),
            self.card("m/c", source="Summit", 项目="Marble"),  # 配置里没有的项目名
        ]
        out = self.render(cards, self.config("Summit", "Birch"))
        self.assertEqual(self.seg_names(out), ["全部", "Birch", "Marble", "Summit"])

    def test_non_ascii_by_code_point(self):
        cfg = self.config("运维", "Meadow", "看板")
        # 不做拼音排序：按码位，看(U+770B) < 运(U+8FD0)，ASCII 在前
        self.assertEqual(build.project_list(cfg, [], set()), ["Meadow", "看板", "运维"])

    def test_missing_dir_excluded(self):
        self.assertEqual(build.project_list(self.config("Summit", "Birch"), [], {"Birch"}), ["Summit"])

    def test_project_boards_follow_same_order(self):
        cards = [self.card(f"{n}/a", source=n, 项目=n) for n in ("Summit", "Birch")]
        main = self.render(cards, self.config("Summit", "Birch")).split('data-p="p0"', 1)[1].split("</main>", 1)[0]
        board = main.split('class="v-project"', 1)[1]
        titles = re.findall(r'<span title="([^"]*)" style="font-size:13px;font-weight:600;', board)
        self.assertEqual(titles, ["Birch", "Summit"])


class DoneByProjectTest(Base):
    """B38：页头的项目筛选也管“已完成”区——选中项目后三个时间范围的行和计数都只算该项目。"""

    def done_cards(self):
        cards = []
        # Meadow：12 条（超过 10 条才出现“显示最近 10 条，共 N 条”），今天 2 条、7 天内 5 条
        times = ["2026-12-07 09:00", "2026-12-07 08:00"] + [f"2026-12-0{d} 10:00" for d in (6, 5, 3)] + [f"2026-11-2{d} 10:00" for d in range(7)]
        for i, u in enumerate(times):
            cards.append(self.card(f"m{i}", 任务=f"Meadow完成{i:02d}", 状态="已完成", 更新时间=u))
        # Birch：3 条，今天 1 条、7 天内 2 条
        for i, u in enumerate(("2026-12-07 12:00", "2026-12-04 10:00", "2026-11-01 10:00")):
            cards.append(self.card(f"b{i}", 项目="Birch", 任务=f"Birch完成{i:02d}", 状态="已完成", 更新时间=u))
        cards.append(self.card("open", 任务="还在做"))
        return cards

    def done_section(self, out, key):
        main = out.split(f'<main class="pv r-main" data-p="{key}"', 1)[1].split("</main>", 1)[0]
        return main.split(f'id="{key}-done"', 1)[1].split("</section>", 1)[0]

    def rows(self, section, r):
        block = section.split(f'<div class="rg" data-r="{r}" style="display:contents;">', 1)[1].split('<div class="rg"', 1)[0]
        return re.findall(r'<span title="([^"]*完成\d\d)"', block)

    def notes(self, section):
        return dict(re.findall(r'<span class="rg" data-r="(\w+)">([^<]*)</span>', section))

    def render2(self):
        config = {"stale_days": 3, "projects": [{"name": "Meadow", "path": str(self.root)}, {"name": "Birch", "path": str(self.root)}]}
        out = self.render(self.done_cards(), config)
        keys = dict(re.findall(r'data-set="project" data-k="(p\d+)" title="([^"]*)"', out))
        self.assertEqual(keys, {"p0": "全部", "p1": "Birch", "p2": "Meadow"})
        return out

    def test_filtered_rows_each_range(self):
        out = self.render2()
        want = {
            "p1": {"10": 3, "7d": 2, "today": 1},
            "p2": {"10": 10, "7d": 5, "today": 2},
            "p0": {"10": 10, "7d": 7, "today": 3},
        }
        for key, ranges in want.items():
            sec = self.done_section(out, key)
            for r, n in ranges.items():
                with self.subTest(key=key, r=r):
                    got = self.rows(sec, r)
                    self.assertEqual(len(got), n)
                    if key == "p1":
                        self.assertTrue(all(t.startswith("Birch") for t in got))
                    if key == "p2":
                        self.assertTrue(all(t.startswith("Meadow") for t in got))
        # “全部”的最近 10 条是两个项目按时间混排
        self.assertEqual(self.rows(self.done_section(out, "p0"), "10")[:3], ["Birch完成00", "Meadow完成00", "Meadow完成01"])

    def test_filtered_counts(self):
        out = self.render2()
        self.assertEqual(self.notes(self.done_section(out, "p0")), {"10": "显示最近 10 条，共 15 条", "7d": "最近 7 天 7 条", "today": "今天 3 条"})
        self.assertEqual(self.notes(self.done_section(out, "p2")), {"10": "显示最近 10 条，共 12 条", "7d": "最近 7 天 5 条", "today": "今天 2 条"})
        self.assertEqual(self.notes(self.done_section(out, "p1")), {"10": "按完成时间倒序", "7d": "最近 7 天 2 条", "today": "今天 1 条"})
        # 统计格和区头数字也是筛选后的数
        for key, n in (("p0", 15), ("p1", 3), ("p2", 12)):
            main = out.split(f'<main class="pv r-main" data-p="{key}"', 1)[1]
            self.assertRegex(main, rf'已完成</span><span style="font-size:28px[^>]*>{n}</span>')

    def test_empty_range_after_filter(self):
        # Birch 只有一条很久以前完成的：选 Birch 时“今天”“最近 7 天”给空提示，不借别的项目的行
        config = {"stale_days": 3, "projects": [{"name": "Meadow", "path": str(self.root)}, {"name": "Birch", "path": str(self.root)}]}
        cards = [self.card("m", 任务="Meadow完成00", 状态="已完成", 更新时间="2026-12-07 09:00"),
                 self.card("b", 项目="Birch", 任务="Birch完成00", 状态="已完成", 更新时间="2026-10-01 10:00")]
        sec = self.done_section(self.render(cards, config), "p1")
        self.assertEqual(self.rows(sec, "10"), ["Birch完成00"])
        self.assertEqual(self.rows(sec, "7d"), [])
        self.assertEqual(self.rows(sec, "today"), [])
        self.assertIn("最近 7 天没有完成的任务。", sec)
        self.assertIn("今天还没有完成的任务。", sec)

    def test_choice_stored_by_project_name(self):
        # 选择按项目名存，刷新后项目顺序变了（加了新项目）也还原到同一个项目
        out = self.render2()
        self.assertIn('"Birch": "p1"', out)
        self.assertIn("project:N[b.getAttribute('data-project')]", out)
        self.assertIn("b.setAttribute('data-project',M[s.project])", out)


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
        self.assertIn("2 处格式有误或读取失败", page)
        self.assertIn("状态卡 3 张：正常 1，格式有误 2", r.stdout)

    def test_same_cards_as_serve_mode(self):
        # 两种模式共用 scan()：同一批卡读出的错误一模一样
        self.add("2026-12-02-A02-乱码", b"\xff\xfe\x00---\n")
        cards, _ = build.scan({"projects": [{"name": "Meadow", "path": "proj"}]}, self.root / "config.json")
        self.assertEqual([c.errors for c in cards], [[], ["读取失败：不是 UTF-8 文本"]])


class OtherNamesOrderTest(Base):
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
                # 命令行输出
                skipped = [line for line in r.stdout.splitlines() if line.startswith("找不到项目路径")]
                self.assertEqual(skipped, [f"找不到项目路径，已跳过：{real / n}" for n in ("birch", "Summit")])
                page = (self.root / "看板.html").read_text(encoding="utf-8")
                # 筛选栏：可用项目在前，目录不存在的红色禁用按钮在后，之间按字母序
                seg = re.findall(r'class="seg"(?: data-set="project" data-k="p\d+"| disabled) title="([^"]*)"', page)
                self.assertEqual(seg, ["全部", "Meadow", f"找不到路径：{real / 'birch'}", f"找不到路径：{real / 'Summit'}"])
                # 格式有误区的“找不到路径”行（每个筛选视图各一份，顺序都一样）
                rows = re.findall(r"项目「<span>([^<]*)</span>」的目录不存在", page)
                self.assertTrue(rows)
                self.assertEqual(rows, ["birch", "Summit"] * (len(rows) // 2))

    def test_render_sorts_missing_passed_directly(self):
        cards = [self.card("Meadow/a", source="Meadow")]
        for order in self.ORDERS:
            with self.subTest(order=order):
                out = self.render(cards, self.config("Meadow", *order), missing=[build.Missing(n, f"/nope/{n}") for n in order])
                self.assertEqual(re.findall(r'disabled title="找不到路径：/nope/([^"]*)"', out), ["birch", "Summit"])

    def test_empty_hint_sorted(self):
        for order in (("Summit", "Marble", "birch"), ("birch", "Marble", "Summit")):
            with self.subTest(order=order):
                for n in order:
                    (self.root / n).mkdir(exist_ok=True)
                out = self.render([], self.config(*order))
                self.assertIn("在 birch、Marble、Summit 的任务文件夹里放入 状态.md", out)


# 用 node 跑页面脚本，document / location / history 用最小的假对象顶替；本机没有 node 时跳过。
ANCHOR_HARNESS = r"""
var L={doc:{},win:{}},log={scroll:[],focus:[],replace:[],push:0};
function el(id){var a={};return {id:id,scrollIntoView:function(){log.scroll.push(id);},
  hasAttribute:function(k){return k in a;},setAttribute:function(k,v){a[k]=v;},getAttribute:function(k){return a[k];},
  focus:function(o){log.focus.push([id,!!(o&&o.preventScroll),a.tabindex]);}};}
var els={'p0-wait':el('p0-wait'),'p0-stuck':el('p0-stuck')};
var body=el('body');body.setAttribute('data-view','mixed');body.setAttribute('data-project','p0');body.setAttribute('data-range','10');
var location=Object.assign({pathname:'/',search:'',hash:''},INIT);
var history={state:null,replaceState:function(s,t,u){log.replace.push(u);var m=/^([^?#]*)(\?[^#]*)?(#.*)?$/.exec(u);
  location.pathname=m[1];location.search=m[2]||'';location.hash=m[3]||'';},pushState:function(){log.push++;}};
var document={body:body,readyState:'loading',getElementById:function(i){return els[i]||null;},
  addEventListener:function(t,f){(L.doc[t]=L.doc[t]||[]).push(f);}};
var window={scrollTo:function(x,y){log.scroll.push('top:'+x+','+y);},addEventListener:function(t,f){(L.win[t]=L.win[t]||[]).push(f);}};
var localStorage={getItem:function(){return null;},setItem:function(){}};
eval(SCRIPT);
function fire(map,t,e){(map[t]||[]).forEach(function(f){f(e);});}
function click(href,mods){var a={getAttribute:function(){return href;}};var e=Object.assign({button:0,defaultPrevented:false,
  target:{closest:function(sel){return sel.indexOf('a[href^="#"]')>=0&&href.charAt(0)==='#'?a:null;}},
  preventDefault:function(){e.defaultPrevented=true;}},mods||{});fire(L.doc,'click',e);return e.defaultPrevented;}
var out={};
out.beforeReady=log.scroll.slice();document.readyState='interactive';fire(L.doc,'DOMContentLoaded');
out.afterLoad={scroll:log.scroll.slice(),focus:log.focus.slice(),replace:log.replace.slice(),url:location.pathname+location.search+location.hash};
out.top=click('#');out.plain=click('#p0-stuck');out.metaPrevented=click('#p0-wait',{metaKey:true});out.missing=click('#nope');
out.afterClick={scroll:log.scroll.slice(),focus:log.focus.slice(),replace:log.replace.slice(),push:log.push};
location.hash='#p0-wait';fire(L.win,'hashchange');
out.afterHashchange={scroll:log.scroll.slice(),url:location.pathname+location.search+location.hash};
console.log(JSON.stringify(out));
"""


class AnchorTest(Base):
    """B19：页内跳转不在地址栏留锚点；旧锚点打开时先滚到目标再清掉。"""

    def test_links_keep_href_and_targets_exist(self):
        # href 保留 #id：没脚本时照常跳，Tab 能聚焦、回车能触发
        out = self.render([self.card("a", 状态="等你决定", 等你决定="选方案"), self.card("b", 返工次数="2"), self.card("c", 状态="已完成")])
        hrefs = set(re.findall(r'href="#([^"]+)"', out))
        self.assertEqual(hrefs, {f"p{i}-{k}" for i in (0, 1) for k in ("wait", "stuck", "done")})
        for h in hrefs:
            self.assertEqual(out.count(f'id="{h}"'), 1, h)

    def test_script_never_pushes_history(self):
        self.assertNotIn("pushState", build.SCRIPT)
        self.assertIn("history.replaceState(history.state,'',location.pathname+location.search)", build.SCRIPT)

    def run_js(self, init: dict) -> dict:
        node = shutil.which("node")
        if not node:
            self.skipTest("本机没有 node，跳过页面脚本测试")
        script = build.SCRIPT.replace("__MAP__", '{"全部":"p0"}').replace("__KEY__", "k")
        code = f"var SCRIPT={json.dumps(script)},INIT={json.dumps(init)};" + ANCHOR_HARNESS
        r = subprocess.run([node, "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_old_hash_scrolls_then_cleared(self):
        out = self.run_js({"hash": "#p0-wait", "search": "?card=%2Fx%2F%E7%8A%B6%E6%80%81.md"})
        self.assertEqual(out["beforeReady"], [])  # 等 DOM 好了再滚
        self.assertEqual(out["afterLoad"]["scroll"], ["p0-wait"])
        self.assertEqual(out["afterLoad"]["focus"], [])  # 打开时不抢焦点（可能有 ?card= 面板）
        self.assertEqual(out["afterLoad"]["url"], "/?card=%2Fx%2F%E7%8A%B6%E6%80%81.md")  # 只去锚点，?card= 保留

    def test_no_hash_no_replace(self):
        out = self.run_js({})
        self.assertEqual(out["afterLoad"], {"scroll": [], "focus": [], "replace": [], "url": "/"})

    def test_click_scrolls_without_hash_or_history(self):
        out = self.run_js({})
        self.assertTrue(out["top"])  # “未完成”格的 href="#"：回页顶，不留 “#”
        self.assertTrue(out["plain"])
        self.assertFalse(out["metaPrevented"])  # 修饰键交给浏览器（新标签页）
        self.assertTrue(out["missing"])  # 目标不存在也不往地址栏加锚点
        self.assertEqual(out["afterClick"]["scroll"], ["top:0,0", "p0-stuck"])
        self.assertEqual(out["afterClick"]["focus"], [["p0-stuck", True, "-1"]])
        self.assertEqual(out["afterClick"]["replace"], [])
        self.assertEqual(out["afterClick"]["push"], 0)

    def test_hashchange_also_cleared(self):
        out = self.run_js({})
        self.assertEqual(out["afterHashchange"], {"scroll": ["top:0,0", "p0-stuck", "p0-wait"], "url": "/"})



# ---------------------------------------------------------------- 已完成区的项目下拉（B40）

PICKER_HARNESS = r"""
var store={},sets=[],log={scrollBy:[],focus:[]},L={};
function attrs(o){var a=o||{};return {getAttribute:function(k){return k in a?a[k]:null;},setAttribute:function(k,v){a[k]=String(v);}};}
var body=attrs({'data-view':'mixed','data-project':'p0','data-range':'10'});
function sel(self,top){var s=attrs({'data-self':self});s.value=self;s.matches=function(q){return q==='select.dproj-sel';};
  s.focus=function(o){log.focus.push([self,!!(o&&o.preventScroll)]);};
  s.closest=function(q){return q==='section'?secs[self]:null;};return s;}
var secs={},sels={};
TOPS.forEach(function(kt){var k=kt[0];sels[k]=sel(k);secs[k]={getBoundingClientRect:function(){return {top:kt[1]};},
  querySelector:function(q){return q==='select.dproj-sel'?sels[k]:null;}};});
var document={body:body,readyState:'complete',getElementById:function(i){var m=/^(p\d+)-done$/.exec(i);return m&&secs[m[1]]||null;},
  addEventListener:function(t,f){(L[t]=L[t]||[]).push(f);}};
var window={scrollTo:function(){},scrollBy:function(x,y){log.scrollBy.push([x,y]);},addEventListener:function(){}};
var location={pathname:'/',search:'',hash:''},history={state:null,replaceState:function(){}};
var localStorage={getItem:function(k){return k in store?store[k]:null;},setItem:function(k,v){store[k]=String(v);sets.push(k);}};
eval(SCRIPT);
function change(from,to){var s=sels[from];s.value=to;(L.change||[]).forEach(function(f){f({target:s});});
  return {project:body.getAttribute('data-project'),own:s.value,saved:store.K?JSON.parse(store.K):null};}
var out={a:change('p0','p3')};out.b=change('p3','p1');out.bad=change('p1','p9');out.disabled=change('p1','');
out.other=(function(){var x=attrs();x.matches=function(){return false;};(L.change||[]).forEach(function(f){f({target:x});});return body.getAttribute('data-project');})();
out.log=log;out.sets=sets;
console.log(JSON.stringify(out));
"""


class DoneProjectPickerTest(Base):
    """B40：已完成区区头的“项目”下拉，和页头“项目”是同一个筛选（body[data-project]）。"""

    def multi(self, missing=()):
        config = {"stale_days": 3, "projects": [{"name": "Meadow", "path": str(self.root)}, {"name": "Birch", "path": str(self.root)},
                                                {"name": "Summit", "path": str(self.root)}]}
        cards = [self.card("m", 任务="Meadow完成", 状态="已完成"), self.card("b", 项目="Birch", 任务="Birch完成", 状态="已完成"),
                 self.card("s", 项目="Summit", 任务="Summit 进行中"), self.card("o", 任务="还在做")]
        return self.render(cards, config, missing)

    def head(self, out, key):
        main = out.split(f'<main class="pv r-main" data-p="{key}"', 1)[1].split("</main>", 1)[0]
        sec = main.split(f'id="{key}-done"', 1)[1].split("</section>", 1)[0]
        return sec.split('<div style="background:var(--card)', 1)[0]

    def test_each_variant_selects_itself(self):
        out = self.multi()
        keys = dict(re.findall(r'data-set="project" data-k="(p\d+)" title="([^"]*)"', out))
        self.assertEqual(keys, {"p0": "全部", "p1": "Birch", "p2": "Meadow", "p3": "Summit"})
        for key, name in keys.items():
            with self.subTest(key=key):
                head = self.head(out, key)
                self.assertEqual(head.count('<select class="dproj-sel"'), 1)
                self.assertIn(f'data-self="{key}"', head)
                self.assertEqual(re.findall(r'<option value="(p\d+)" selected>', head), [key])
                # 选项顺序和页头一致
                self.assertEqual(re.findall(r'<option value="(p\d+)"', head), list(keys))
                self.assertIn(f'<span class="dproj-v">{name}</span>', head)
                self.assertIn(f'<label class="dproj{"" if key == "p0" else " on"}" title="{name}">', head)
                self.assertIn('autocomplete="off"', head)
                self.assertNotIn("data-set", head.split('<select', 1)[1].split("</select>", 1)[0])  # 不走按钮那条路
                # 下拉在范围分段前面，两者包在同一个容器里
                self.assertLess(head.index('class="dproj-tail"'), head.index("<label"))
                self.assertLess(head.index("</label>"), head.index('data-set="range"'))

    def test_single_project_no_picker_head_unchanged(self):
        out = self.render([self.card("a", 状态="已完成"), self.card("b")])
        self.assertEqual(re.findall(r'data-set="project" data-k="(p\d+)"', out), ["p0", "p1"])
        body = out.split("</head>", 1)[1]
        body = re.sub(r"<script>.*?</script>", "", body, flags=re.S)
        self.assertNotIn("dproj", body)
        for key in ("p0", "p1"):
            head = self.head(out, key)
            self.assertIn(f'<span style="flex:1;"></span><div style="{build.SEG_TRACK}"><button type="button" class="seg" data-set="range" data-k="10"', head)
            self.assertTrue(head.endswith("今天</button></div></div>"), head[-80:])
        # 一个可选项目 + 一个找不到路径的：可选的不到 2 个，也不出下拉
        out = self.render([self.card("a", 状态="已完成")], missing=[build.Missing("Birch", "/nope")])
        self.assertNotIn("dproj", re.sub(r"<script>.*?</script>", "", out.split("</head>", 1)[1], flags=re.S))

    def test_missing_project_listed_but_disabled(self):
        out = self.multi(missing=[build.Missing("Driftwood", "/nope")])
        for key in ("p0", "p2"):
            head = self.head(out, key)
            self.assertIn("<option disabled>Driftwood（找不到路径）</option></select>", head)
            self.assertNotIn('value="Driftwood"', head)

    def test_names_escaped(self):
        config = {"stale_days": 3, "projects": [{"name": "Meadow", "path": str(self.root)}]}
        cards = [self.card("a", 状态="已完成"), self.card("b", 项目='<b>"x"&', 状态="已完成")]
        out = self.render(cards, config, missing=[build.Missing("<i>", "/nope")])
        self.assertNotIn("<b>", out)
        self.assertNotIn("<i>", out)
        self.assertIn('<option value="p1">&lt;b&gt;&quot;x&quot;&amp;</option>', out)
        self.assertIn("<option disabled>&lt;i&gt;（找不到路径）</option>", out)

    def test_no_color_literals_in_picker(self):
        out = self.multi(missing=[build.Missing("Driftwood", "/nope")])
        heads = "".join(re.findall(r'<label class="dproj.*?</label>', "".join(self.head(out, k) for k in ("p0", "p1"))))
        self.assertIn("dproj", heads)  # 只看下拉本身（区头的绿色 ✓ 图标本来就有白字）
        self.assertEqual(re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", heads), [])
        css = "".join(l for l in build.CSS.splitlines() if "dproj" in l)
        self.assertEqual(re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", css), [])
        used = set(re.findall(r"var\(--([a-z0-9-]+)\)", css))
        self.assertEqual(used, {"seg-track", "fg2", "fg3", "blue-a", "blue-t", "press1", "press2", "focus"})
        for theme in (build.THEME_LIGHT, build.THEME_DARK):
            self.assertEqual(used - set(theme), set())

    def test_class_names_do_not_clash_with_panel(self):
        import serve  # noqa: E402  服务模式的详情面板占用了 .dp / .dp-*
        self.assertIsNone(re.search(r"\.dp(?![a-z])", build.CSS))
        self.assertNotIn("dproj", serve.PANEL_CSS + serve.PANEL_SCRIPT)

    def test_done_rows_narrow_columns(self):
        out = self.multi()
        row = re.search(r'<a class="hv-row r-done".*?</a>', out).group(0)
        for cls in ("d-pname", "d-tier", "d-rw", "d-time"):
            self.assertEqual(row.count(f'class="{cls}"'), 1, cls)
        css = build.CSS
        narrow = css.split("@media (min-width:900px){", 1)[0]
        wide = css.split("@media (min-width:900px){", 1)[1]
        self.assertIn(".r-done{grid-template-columns:minmax(0,1fr) auto auto}", narrow)
        self.assertIn("@media (max-width:899.98px){", narrow)
        self.assertIn(".d-pname,.d-tier,.d-rw{display:none!important}}", narrow)
        self.assertIn(".d-time{white-space:nowrap}", css)
        self.assertIn(".r-done{grid-template-columns:minmax(0,1fr) minmax(0,200px) 40px 72px 100px}", wide)  # ≥ 900 不变

    def run_picker(self) -> dict:
        node = shutil.which("node")
        if not node:
            self.skipTest("本机没有 node，跳过页面脚本测试")
        names = {"全部": "p0", "Birch": "p1", "Meadow": "p2", "Summit": "p3"}
        script = build.SCRIPT.replace("__MAP__", json.dumps(names)).replace("__KEY__", "K").replace("__TK__", "T")
        tops = [["p0", 500], ["p1", 300], ["p2", 900], ["p3", 650]]
        code = f"var SCRIPT={json.dumps(script)},TOPS={json.dumps(tops)};" + PICKER_HARNESS
        r = subprocess.run([node, "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_change_sets_project_and_saves(self):
        out = self.run_picker()
        # 全部 → Summit：改 data-project、save() 按项目名存、本下拉复位成自己
        self.assertEqual(out["a"], {"project": "p3", "own": "p0", "saved": {"view": "mixed", "project": "Summit", "range": "10"}})
        self.assertEqual(out["b"], {"project": "p1", "own": "p3", "saved": {"view": "mixed", "project": "Birch", "range": "10"}})
        # 不认识的值、找不到路径的空值：不改状态，下拉照样复位
        self.assertEqual(out["bad"], {"project": "p1", "own": "p1", "saved": {"view": "mixed", "project": "Birch", "range": "10"}})
        self.assertEqual(out["disabled"]["project"], "p1")
        self.assertEqual(out["other"], "p1")  # 别的 change 事件不管
        # 新显示的那份已完成区滚回原来的屏幕位置（新 top − 旧 top），焦点移到它的下拉，不滚动
        self.assertEqual(out["log"]["scrollBy"], [[0, 650 - 500], [0, 300 - 650]])
        self.assertEqual(out["log"]["focus"], [["p3", True], ["p1", True]])
        self.assertEqual(set(out["sets"]), {"K"})


# ---------------------------------------------------------------- 暗色主题（B26）

THEME_HARNESS = r"""
var store=STORE,attrs={},dark=DARK,sets=[];
var root={getAttribute:function(k){return k in attrs?attrs[k]:null;},setAttribute:function(k,v){attrs[k]=v;}};
var localStorage={getItem:function(k){return k in store?store[k]:null;},setItem:function(k,v){store[k]=String(v);sets.push(k);}};
var L={};
var body={getAttribute:function(){return null;},setAttribute:function(){}};
var document={documentElement:root,body:body,readyState:'complete',getElementById:function(){return null;},
  addEventListener:function(t,f){(L[t]=L[t]||[]).push(f);}};
function matchMedia(q){return {matches:q.indexOf('dark')>=0&&dark};}
var window={matchMedia:matchMedia,addEventListener:function(){},scrollTo:function(){}};
var location={pathname:'/',search:'',hash:''},history={state:null,replaceState:function(){}};
eval(HEAD);var out={afterHead:root.getAttribute('data-theme')};
eval(SCRIPT);
var btn={disabled:false,getAttribute:function(k){return k==='data-act'?'theme':null;}};
function click(){(L.click||[]).forEach(function(f){f({target:{closest:function(s){return s==='button'?btn:null;}},button:0,defaultPrevented:false});});}
click();out.click1=root.getAttribute('data-theme');out.saved1=store[TK];
click();out.click2=root.getAttribute('data-theme');out.saved2=store[TK];
out.keys=sets.filter(function(k,i){return sets.indexOf(k)===i;});
console.log(JSON.stringify(out));
"""


def luminance(hex_color: str) -> float:
    def ch(v: int) -> float:
        c = v / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


class ThemeTest(Base):
    def test_both_themes_in_css(self):
        out = self.render([self.card("a")])
        style = out.split("<style>", 1)[1].split("</style>", 1)[0]
        self.assertIn(":root{color-scheme:light;--bg:#f5f5f7;--fg:#1d1d1f;", style)
        self.assertNotIn("prefers-color-scheme", out)  # 默认浅色，不跟随系统（B27）
        self.assertIn(':root[data-theme="dark"]{color-scheme:dark;--bg:#1c1c1e;', style)
        self.assertEqual(set(build.THEME_LIGHT), set(build.THEME_DARK))

    def test_every_var_defined(self):
        import serve  # noqa: E402  看板页 + 详情面板用到的变量都要在两套主题里有值
        out = self.render([self.card("a", 状态="等你决定", 等你决定="x"), self.card("b", 返工次数="3"), self.card("c", 状态="已完成")])
        used = set(re.findall(r"var\(--([a-z0-9-]+)\)", out + serve.PANEL_CSS + serve.PANEL_SCRIPT))
        self.assertTrue(used)
        self.assertEqual(used - set(build.THEME_LIGHT), set())

    def test_no_hardcoded_colors_left(self):
        # 主题变量以外只允许：彩色图标上的白字、#8e8e93（深浅稿同色）；页头图标的颜色全走 --logo-*（B43）
        out = self.render([self.card("a", 状态="等你决定", 等你决定="x"), self.card("b", 返工次数="3"), self.card("c", 状态="已完成")],
                          missing=[build.Missing("Birch", "/nope")])
        body = out.split("</head>", 1)[1]
        self.assertEqual(set(re.findall(r"#[0-9a-fA-F]{6}\b", body)), {"#ffffff", "#8e8e93"})
        self.assertEqual(set(re.findall(r"rgba\([^)]*\)", body)), set())

    def test_logo_new_icon_uses_theme_vars(self):
        # B43：页头图标换成定稿方案 C（深色圆角底、3×3 圆点、左上橙点），颜色只用变量
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", build.LOGO))
        self.assertEqual(build.LOGO.count("<circle"), 9)
        self.assertEqual(set(re.findall(r"var\(--([a-z0-9-]+)\)", build.LOGO)),
                         {"logo-bg", "logo-ring", "logo-org", "logo-dot", "logo-dim"})
        out = self.render([self.card("a")])
        self.assertEqual(out.count(build.LOGO), 1)
        for k in ("logo-bg", "logo-dot", "logo-dim", "logo-org"):  # 图形本身两套主题同色，和标签页图标一致
            self.assertEqual(build.THEME_LIGHT[k], build.THEME_DARK[k])
            self.assertIn(f'fill="{build.THEME_LIGHT[k]}"', build.FAVICON_SVG)
        # 只有描边不同：浅色不描边，深色有一圈看得见的淡白边，底板不和深色页头连成一片
        self.assertEqual(build.THEME_LIGHT["logo-ring"], "rgba(255,255,255,0)")
        self.assertEqual(build.THEME_DARK["logo-ring"], "rgba(255,255,255,.22)")

    def test_head_script_sets_theme_before_body(self):
        out = self.render([self.card("a")])
        head = out.split("</head>", 1)[0]
        self.assertIn("localStorage.getItem('soloco-board-theme')", head)
        self.assertIn("document.documentElement.setAttribute('data-theme',t)", head)
        self.assertLess(head.index("<style>"), head.index("<script>"))

    def test_toggle_button_in_header(self):
        out = self.render([self.card("a")])
        header = out.split("<header", 1)[1].split("</header>", 1)[0]
        self.assertEqual(header.count('data-act="theme"'), 1)
        self.assertIn('aria-label="切换深色 / 浅色"', header)
        self.assertIn("background:linear-gradient(90deg,currentColor 50%,transparent 50%)", header)

    def run_theme(self, store: dict, dark: bool) -> dict:
        node = shutil.which("node")
        if not node:
            self.skipTest("本机没有 node，跳过页面脚本测试")
        head = build.THEME_HEAD_SCRIPT.replace("__TK__", build.THEME_KEY)
        script = build.SCRIPT.replace("__MAP__", '{"全部":"p0"}').replace("__KEY__", "soloco-board").replace("__TK__", build.THEME_KEY)
        code = (f"var HEAD={json.dumps(head)},SCRIPT={json.dumps(script)},STORE={json.dumps(store)},"
                f"DARK={json.dumps(dark)},TK={json.dumps(build.THEME_KEY)};" + THEME_HARNESS)
        r = subprocess.run([node, "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_default_light_then_toggle(self):
        # 没选过：不管系统深浅都是浅色，第一次点击切到深色（B27）
        for dark in (True, False):
            out = self.run_theme({}, dark=dark)
            self.assertIsNone(out["afterHead"])  # 不写属性，CSS 默认就是浅色
            self.assertEqual((out["click1"], out["saved1"]), ("dark", "dark"))
            self.assertEqual((out["click2"], out["saved2"]), ("light", "light"))
            self.assertEqual(out["keys"], ["soloco-board-theme"])  # 只写主题这一个 key

    def test_dark_system_unset_is_not_dark(self):
        # 深色系统 + 没选过 → 不是深色：head 脚本不设 dark，CSS 里也没有按系统切深色的规则
        out = self.run_theme({}, dark=True)
        self.assertNotEqual(out["afterHead"], "dark")
        page = self.render([self.card("a")])
        self.assertNotIn("prefers-color-scheme", page)
        self.assertNotIn("matchMedia", page)
        style = page.split("<style>", 1)[1].split("</style>", 1)[0]
        self.assertEqual(style.count("color-scheme:dark"), 1)
        self.assertIn(':root[data-theme="dark"]{color-scheme:dark;', style)

    def test_saved_choice_restored(self):
        out = self.run_theme({"soloco-board-theme": "dark"}, dark=False)
        self.assertEqual(out["afterHead"], "dark")
        self.assertEqual(out["click1"], "light")
        out = self.run_theme({"soloco-board-theme": "<bad>"}, dark=True)
        self.assertIsNone(out["afterHead"])  # 无效值忽略，按没选过：浅色
        self.assertEqual(out["click1"], "dark")
        out = self.run_theme({"soloco-board-theme": "light"}, dark=True)
        self.assertEqual(out["afterHead"], "light")  # 选过浅色：深色系统下也是浅色
        self.assertEqual(out["click1"], "dark")

    def test_text_contrast(self):
        # 正文和状态文字在两套主题里都 ≥ 4.5:1；占位灰（fg4）、蓝色按钮字照设计稿原值，不在此列
        for theme in (build.THEME_LIGHT, build.THEME_DARK):
            for fg, bg in (("fg", "bg"), ("fg", "card"), ("fg", "lane"), ("fg2", "card"), ("fg2", "bg"), ("fg3", "card"), ("fg3", "bg"),
                           ("red-t", "card"), ("red-t", "red-bg"), ("ask-fg", "ask-bg"), ("org-h", "ask-bg"), ("red-h", "red-bg"),
                           ("inv-fg", "inv-bg")):
                self.assertGreaterEqual(contrast(theme[fg], theme[bg]), 4.5, (fg, bg, theme[fg], theme[bg]))
        for fg, bg in (("org-t", "card"), ("org-t", "lane"), ("fg3", "lane")):  # 浅色稿原值低于 4.5，暗色要达标
            self.assertGreaterEqual(contrast(build.THEME_DARK[fg], build.THEME_DARK[bg]), 4.5, (fg, bg))


if __name__ == "__main__":
    unittest.main()

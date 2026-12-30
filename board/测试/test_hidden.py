"""自己选要看哪些项目（B63）的测试：隐藏名单只在页面脚本里起作用，Python 的数据模型不变。

页面脚本用 node + 假 DOM 跑（见 假页面.py），本机没有 node 时跳过。项目名只用中性虚构名。
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402
import 假页面  # noqa: E402
from test_build import PageBase  # noqa: E402  只借它的建卡和建模型工具，它自己没有测试方法

HK = build.HIDDEN_KEY
# 一次读出页面上和隐藏有关的全部数：总览四个数字和两张清单、左栏三个视图按钮、项目列表、已隐藏入口、格式有误入口
SNAP = r"""
function num(k){var e=$('[data-num="'+k+'"]');return e?+txt(e):0;}
function snap(){click($('.vbtn[data-v="overview"]'));
  var o={stats:[num('st-w'),num('st-s'),num('st-o'),num('st-d')],wait:$$('#sec-wait a.row .rname').map(txt),stuck:$$('#sec-stuck a.row .rname').map(txt),
    nav:[num('v-w'),num('v-s'),num('v-stages'),num('v-done')],plN:num('pl-n'),
    projs:$$('.psel').map(function(b){return b.getAttribute('data-p')||'!'+txt(b.querySelector('.ell'));}),
    sq:$$('.psel .sq').map(txt),phid:txt($('.phid .fx')),err:txt($('.errbtn .fx'))};
  click($('.vbtn[data-v="stages"]'));o.cards=$$('a.card .ctitle').map(txt).sort();o.groups=$$('.glabel').map(function(g){return txt(g.querySelector('span'));});
  click($('.vbtn[data-v="done"]'));o.done={};['10','7d','today'].forEach(function(r){click($('[data-act="range"][data-r="'+r+'"]'));o.done[r]=$$('a.drow .dl').map(function(e){return txt(e).slice(1);}).sort();});
  click($('[data-act="range"][data-r="10"]'));o.doneN=num('sh-d');
  if($('.errbtn')){click($('.errbtn'));o.errs=$$('.erow .emsg').length;o.errPaths=$$('a.erow .epath').map(txt);}else{o.errs=0;o.errPaths=[];}
  return o;}
function sw(name){click($('.plb'));click($('.sw[data-p="'+name+'"]'));}
"""


class HiddenBase(PageBase):
    def cfg(self):
        return {"stale_days": 3, "projects": [{"name": "Meadow", "path": str(self.root)}]}

    def cards(self):
        c = self.card
        return [
            c("m1", 任务="M进行"), c("m2", 任务="M等", 状态="等你决定", 等你决定="选哪个"), c("m3", 任务="M完", 状态="已完成"),
            c("b1", 项目="Birch", 任务="B等", 状态="等你决定", 等你决定="上不上"), c("b2", 项目="Birch", 任务="B卡", 当前环节="内容运营", 返工次数="2"),
            c("b3", 项目="Birch", 任务="B完", 状态="已完成", 更新时间="2026-12-01 10:00"), c("b4", 项目="Birch", 任务="B进行", 当前环节="审核"),
            c("s1", 项目="Summit", 任务="S卡", 返工次数="3"), c("s2", 项目="Summit", 任务="S完", 状态="已完成"),
            # 格式有误：一张写了 Birch、一张认不出项目（没写项目，所在文件夹的配置名也不是看板上的项目）
            c("x1", 项目="Birch", 任务="坏B", 状态="乱写"), c("x2", "Nowhere", 项目=None, 任务="坏无名", 状态="乱写"),
        ]

    def data(self, **kw):
        return self.model(self.cards(), self.cfg(), [build.Missing("Driftwood", "/nope/Driftwood")], **kw)

    def run_steps(self, steps, data=None, **kw):
        return 假页面.run_page(self, data or self.data(), SNAP + steps, **kw)

    def expect(self, m, hidden=()):
        """去掉 hidden 这些项目的卡之后，按模型手算页面应该显示的数。"""
        ts = [t for t in m["tasks"] if t["p"] not in hidden]
        op = [t for t in ts if not t["done"]]
        dn = [t for t in ts if t["done"]]
        wait = [t for t in op if t["wait"]]
        stuck = [t for t in op if t["stuck"] and not t["wait"]]
        probs = [e for e in m["problems"] if e["p"] not in hidden]
        return {"stats": [len(wait), len(stuck), len(op), len(dn)], "wait": sorted(t["n"] for t in wait), "stuck": sorted(t["n"] for t in stuck),
                "nav": [len(wait), len(stuck), len(op), len(dn)], "cards": sorted(t["n"] for t in op), "doneN": len(dn),
                "done10": sorted(t["n"] for t in dn), "errs": len(probs) + len(m["missing"]),
                "projs": [p["name"] for p in m["projects"] if p["name"] not in hidden] + ["!" + x["name"] for x in m["missing"]]}

    def check(self, got, want):
        self.assertEqual(got["stats"], want["stats"])
        self.assertEqual(sorted(got["wait"]), want["wait"])
        self.assertEqual(sorted(got["stuck"]), want["stuck"])
        self.assertEqual(got["nav"], want["nav"])
        self.assertEqual(got["cards"], want["cards"])
        self.assertEqual(got["doneN"], want["doneN"])
        self.assertEqual(got["done"]["10"], want["done10"])
        self.assertEqual(got["errs"], want["errs"])
        self.assertEqual(got["projs"], want["projs"])
        self.assertEqual(got["plN"], len([p for p in want["projs"] if not p.startswith("!")]))


class HideCountsTest(HiddenBase):
    def test_model_unchanged_and_owner(self):
        m = self.data()
        self.assertEqual([p["name"] for p in m["projects"]], ["Birch", "Meadow", "Summit"])
        self.assertEqual(sorted((e["n"], e["p"]) for e in m["problems"]), [("坏B", "Birch"), ("坏无名", "")])
        self.assertNotIn("hidden", json.dumps(m))  # 隐藏不进数据模型

    def test_hide_birch_everywhere_then_restore(self):
        # 验收 2–6、8：关掉 Birch 后各处的数 = 去掉 Birch 的卡手算的结果；再打开全部恢复
        m = self.data()
        out = self.run_steps("var a=snap();sw('Birch');var b=snap();sw('Birch');var c=snap();return {a:a,b:b,c:c};", m)
        r = out["r"]
        self.check(r["a"], self.expect(m))
        self.check(r["b"], self.expect(m, {"Birch"}))
        self.assertEqual(r["a"]["stats"], [2, 2, 6, 3])
        self.assertEqual(r["b"]["stats"], [1, 1, 3, 2])
        self.assertEqual((r["a"]["phid"], r["b"]["phid"]), (None, "已隐藏 1 个"))
        # 4：Birch 是唯一有运营卡的项目，隐藏后不再分组
        self.assertEqual((r["a"]["groups"], r["b"]["groups"]), (["开发板块", "运营板块"], []))
        # 5：三种范围都没有 Birch 的任务
        for rng in ("10", "7d", "today"):
            self.assertIn("B完", r["a"]["done"]["10"])
            self.assertNotIn("B完", r["b"]["done"][rng])
        self.assertEqual(r["b"]["done"]["7d"], ["M完", "S完"])
        # 6：写了 Birch 的格式有误卡跟着隐藏；认不出项目的和“找不到路径”一直在
        self.assertEqual((r["a"]["err"], r["b"]["err"]), ("格式有误 3 处", "格式有误 2 处"))
        self.assertEqual((len(r["a"]["errPaths"]), len(r["b"]["errPaths"])), (2, 1))
        self.assertTrue(r["b"]["errPaths"][0].endswith("x2/状态.md"))
        self.assertEqual(r["c"], r["a"])
        self.assertEqual(json.loads(out["store"][HK]), [])

    def test_show_all(self):
        r = self.run_steps("click($('.plb'));var d0=($('[data-act=\"showall\"]').getAttribute('aria-disabled')==='true');click($('[data-act=\"showall\"]'));var a=snap();"
                           "sw('Birch');click($('.sw[data-p=\"Summit\"]'));var note=txt($('[data-num=\"sel-n\"]')),d1=($('[data-act=\"showall\"]').getAttribute('aria-disabled')==='true');var b=snap();"
                           "click($('.phid'));var v=app.getAttribute('data-view');click($('[data-act=\"showall\"]'));"
                           "var d2=($('[data-act=\"showall\"]').getAttribute('aria-disabled')==='true'),sws=$$('.sw').map(function(x){return x.getAttribute('aria-checked');});"
                           "return {a:a,b:b,c:snap(),d:[d0,d1,d2],note:note,v:v,sws:sws};")
        m, r, store = self.data(), r["r"], r["store"]
        self.assertEqual(r["d"], [True, False, True])  # 没有隐藏时“全部显示”不可点
        self.assertEqual(r["note"], "显示 1 · 隐藏 2")
        self.assertEqual(r["v"], "select")  # “已隐藏 N 个”进的是同一个视图
        self.check(r["b"], self.expect(m, {"Birch", "Summit"}))
        self.assertEqual(r["b"]["phid"], "已隐藏 2 个")
        self.assertEqual(r["sws"], ["true", "true", "true"])
        self.assertEqual(r["c"], r["a"])
        self.assertEqual(json.loads(store[HK]), [])

    def test_other_projects_keep_square_and_key(self):
        # 验收 7：项目方块的字、窄屏项目栏的 key（决定选中态和颜色序号）按全部项目算，隐藏别的项目不变
        cards = [self.card("a", 项目="Marble"), self.card("b", 项目="Meadow"), self.card("c", 项目="Summit")]
        steps = ("function g(){return {sq:$$('.psel').map(function(b){return [b.getAttribute('data-p'),txt(b.querySelector('.sq'))];}),"
                 "seg:$$('.pj-sc .seg').map(function(b){return [b.getAttribute('data-k'),b.getAttribute('data-p')];}),"
                 "rail:$$('.rproj').map(function(b){return [b.getAttribute('data-p'),b.childNodes[0].textContent];})};}"
                 "var a=g();sw('Marble');var b=g();click($('.psel[data-p=\"Summit\"]'));return {a:a,b:b,body:document.body.getAttribute('data-project')};")
        r = self.run_steps(steps, self.model(cards, self.cfg()))["r"]
        self.assertEqual(r["a"]["sq"], [["Marble", "Ma"], ["Meadow", "Me"], ["Summit", "S"]])
        self.assertEqual(r["b"]["sq"], [["Meadow", "Me"], ["Summit", "S"]])
        self.assertEqual(r["b"]["rail"], [["Meadow", "Me"], ["Summit", "S"]])
        self.assertEqual(r["a"]["seg"], [["p1", "Marble"], ["p2", "Meadow"], ["p3", "Summit"]])
        self.assertEqual(r["b"]["seg"], [["p2", "Meadow"], ["p3", "Summit"]])
        self.assertEqual(r["body"], "p3")


class SelectViewTest(HiddenBase):
    def test_entries_at_three_widths(self):
        # 验收 1：三种宽度都有看得见的入口，点开是“选择项目”视图；目录不存在的项目不在里面，顺序同左栏
        for width, sel in ((1280, ".plb"), (1000, ".rsel"), (800, ".nsel")):
            with self.subTest(width=width):
                r = self.run_steps(f"var e=$('{sel}'),vis=e.getClientRects().length,others=['.plb','.rsel','.nsel'].filter(function(s){{return $(s).getClientRects().length;}});"
                                   "click(e);return {vis:vis,others:others,tag:e.nodeName,view:app.getAttribute('data-view'),crumb:txt($('.crcur')),h:txt($('.sh h2')),"
                                   "rows:$$('.srow').map(function(x){return txt(x.querySelector('.sl .ell'));}),note:txt($('.snote')),"
                                   "meta:$$('.srow .smeta').map(txt),store:STORE['soloco-board']};", width=width)["r"]
                self.assertEqual((r["vis"], r["others"], r["tag"]), (1, [sel], "BUTTON"))
                self.assertEqual((r["view"], r["crumb"], r["h"]), ("select", "选择项目", "选择项目"))
                self.assertEqual(r["rows"], ["Birch", "Meadow", "Summit"])
                self.assertIn("只影响这台电脑上的这个浏览器", r["note"])
                self.assertEqual(r["meta"], ["未完成 3等你决定 1卡住 1已完成 1", "未完成 2等你决定 1已完成 1", "未完成 1卡住 1已完成 1"])
                self.assertEqual(json.loads(r["store"])["view"], "overview")  # 不记进上次停留的视图

    def test_entry_labels_with_hidden(self):
        store = {HK: json.dumps(["Birch", "Summit"])}
        for width, sel, want in ((1280, ".phid .fx", "已隐藏 2 个"), (1000, ".rsel", "隐藏 2"), (800, ".nsel", "已隐藏 2 个 ›")):
            with self.subTest(width=width):
                r = self.run_steps(f"var e=$('{sel}');return [e.getClientRects().length,e.textContent.replace(/隐藏的项目里.*$/,''),$('.rsel').getAttribute('aria-label')];",
                                   width=width, store=store)["r"]
                self.assertEqual(r, [1, want, "已隐藏 2 个，隐藏的项目里有 1 件等你决定"])

    def test_switch_is_button_and_keeps_node(self):
        # 验收 15：开关是真正的按钮（Enter / 空格由浏览器转成 click），带状态；切换后还是同一个节点（焦点不丢），行不挪位置
        r = self.run_steps("click($('.plb'));var b=$('.sw[data-p=\"Birch\"]');b.focus();var a=[b.nodeName,b.getAttribute('type'),b.getAttribute('role'),b.getAttribute('aria-checked'),b.getAttribute('aria-label'),txt(b)];"
                           "var rows=$$('.srow').map(function(x){return x.getAttribute('data-k');});click(b);var b2=$('.sw[data-p=\"Birch\"]');"
                           "return {a:a,same:b2===b,focus:document.activeElement===b,after:[b2.getAttribute('aria-checked'),b2.getAttribute('aria-label'),txt(b2)],"
                           "rows:rows,rows2:$$('.srow').map(function(x){return x.getAttribute('data-k');}),off:$$('.srow').map(function(x){return x.className;}),view:app.getAttribute('data-view')};")["r"]
        self.assertEqual(r["a"], ["BUTTON", "button", "switch", "true", "Birch，显示", "显示"])
        self.assertEqual(r["after"], ["false", "Birch，隐藏", "隐藏"])
        self.assertTrue(r["same"] and r["focus"])
        self.assertEqual(r["rows"], r["rows2"])
        self.assertEqual(r["off"], ["srow off", "srow", "srow"])
        self.assertEqual(r["view"], "select")

    def test_css(self):
        css = build.CSS
        for need in (".sw[aria-checked=\"true\"] i{background:var(--blue)}", ".hid:focus-visible .htip,.hid:focus-visible~.htip{display:block;visibility:visible}",
                     "@media (hover:hover){.hid:hover .htip,.hid:hover~.htip{display:block;visibility:visible}}",
                     ".tb[aria-disabled=\"true\"]{color:var(--fg4)", ".srow.off .sl{color:var(--fg3)}"):
            self.assertIn(need, css)
        # 开关不只靠颜色：文字（显示 / 隐藏）和圆点位置都变
        self.assertIn('.sw[aria-checked="true"] i::after{transform:translateX(12px)}', css)
        new = "".join(re.findall(r"\.(?:sw|srow|sl|smeta|snote|plb|phid|phw|htip|hid|rsel|nsel)\b[^{}]*\{[^{}]*\}", css))
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", new))
        self.assertNotIn("innerHTML", build.page_html("{}"))


class ReworkTest(HiddenBase):
    """测试报告建议 1、5、2 / 3（B63 返工 1）。"""

    OPEN = "click($('.vbtn[data-v=\"stages\"]'));click(byText('a.card','M进行'));"

    def test_entering_select_closes_detail(self):
        # 建议 1：详情开着时进“选择项目”，先关详情（宽屏浮层会盖住开关和“全部显示”）；两个入口都一样。进别的视图不关
        for sel in (".plb", ".phid"):
            with self.subTest(entry=sel):
                r = self.run_steps(self.OPEN + "var o={open:!!$('.det')};click($('.vbtn[data-v=\"done\"]'));o.other=!!$('.det');"
                                   f"click($('{sel}'));o.det=!!$('.det');o.cls=app.className;o.view=app.getAttribute('data-view');"
                                   "click($('.sw[data-p=\"Meadow\"]'));o.sw=$('.sw[data-p=\"Meadow\"]').getAttribute('aria-checked');return o;",
                                   store={HK: '["Summit"]'}, reduce=True)["r"]
                self.assertEqual(r, {"open": True, "other": True, "det": False, "cls": "app", "view": "select", "sw": "false"})
        # 格式有误视图不关详情：那里的行本来就是用来开详情的，详情只挡住行的右半截，行照样点得到
        r = self.run_steps(self.OPEN + "click($('.errbtn'));var a=!!$('.det');click($('a.erow'));return [a,app.getAttribute('data-view'),txt($('.dtitle'))];")["r"]
        self.assertEqual(r[:2], [True, "errors"])
        self.assertIn(r[2], ("坏B", "坏无名"))

    def test_card_param_then_select_closes_and_drops_param(self):
        m = self.data()
        k = [t["k"] for t in m["tasks"] if t["n"] == "B等"][0]
        out = self.run_steps("var a=!!$('.det');click($('.plb'));return [a,!!$('.det'),location.search,app.getAttribute('data-view')];",
                             m, search="?card=" + quote(k, safe=""), store={HK: '["Birch"]'})
        self.assertEqual(out["r"], [True, False, "", "select"])
        self.assertEqual(out["store"][HK], '["Birch"]')

    def test_show_all_keeps_focusable_button(self):
        # 建议 5：“全部显示”不可点时不用 disabled（那样键盘焦点会掉到页面上），用 aria-disabled；按完还是同一个按钮、焦点还在上面，再按没有反应
        out = self.run_steps("sw('Birch');var b=$('[data-act=\"showall\"]');b.focus();var a=[b.hasAttribute('disabled'),b.getAttribute('aria-disabled')];click(b);"
                             "var b2=$('[data-act=\"showall\"]'),o={a:a,same:b2===b,focus:document.activeElement===b2,dis:b2.hasAttribute('disabled'),aria:b2.getAttribute('aria-disabled'),"
                             "sws:$$('.sw').map(function(x){return x.getAttribute('aria-checked');})};STORE['soloco-board-hidden']='x';click(b2);o.store=STORE['soloco-board-hidden'];return o;")
        self.assertEqual(out["r"], {"a": [False, None], "same": True, "focus": True, "dis": False, "aria": "true", "sws": ["true"] * 3, "store": "x"})
        self.assertNotIn("disabled:", build.CORE_JS.split("function selectView", 1)[1].split("// ---- 详情", 1)[0])

    def test_tip_takes_space_and_no_touch_hover(self):
        # 建议 2 / 3：宽左栏和窄屏的提示是入口后面占位置的一行（不是盖在别处的气泡），读屏不重复读；悬停只在有鼠标的设备上生效
        r = self.run_steps("sw('Birch');click($('.vbtn[data-v=\"overview\"]'));function par(e){return e&&e.parentNode.className;}"
                           "var w=$('.phw .htip'),n=$('.nmeta .htip');return {w:[par(w),txt(w),w.getAttribute('aria-hidden'),w.parentNode.childNodes.indexOf(w)-w.parentNode.childNodes.indexOf($('.phid'))],"
                           "n:[par(n),txt(n),n.getAttribute('aria-hidden'),n.parentNode.childNodes.indexOf(n)===n.parentNode.childNodes.length-1],"
                           "inBtn:[!!$('.phid .htip'),!!$('.nsel .htip'),!!$('.rsel .htip')],"
                           "label:[txt($('.phid')),txt($('.nsel')),$('.nsel').getAttribute('aria-label')]};")["r"]
        tip = "隐藏的项目里有 1 件等你决定"
        self.assertEqual(r["w"], ["phw", tip, "true", 1])
        self.assertEqual(r["n"], ["nmeta", tip, "true", True])
        self.assertEqual(r["inBtn"], [False, False, True])
        self.assertEqual(r["label"], ["已隐藏 1 个›", "已隐藏 1 个 ›", "已隐藏 1 个，" + tip])
        css = build.CSS
        self.assertIn("@media (hover:hover){.hid:hover .htip,.hid:hover~.htip{display:block;visibility:visible}}", css)
        self.assertIn(".phw .htip{display:block;visibility:hidden;", css)  # 宽左栏一直留着这一行的位置，出现时入口不挪动
        self.assertEqual(len(re.findall(r":hover[^{},]*\.htip", css)), 2)  # 悬停规则只在上面那一处
        self.assertNotIn("position:absolute", re.search(r"\.htip\{[^}]*\}", css).group(0))  # 默认是占位置的一行
        self.assertIn(".nmeta .htip{flex-basis:100%}", css)
        self.assertRegex(css, r"\.rsel \.htip\{position:absolute;[^}]*left:100%;top:0;")
        # 没有等你决定时没有提示
        r = self.run_steps("sw('Summit');return [$$('.htip').length,!!$('.phid')];")["r"]
        self.assertEqual(r, [0, True])


class HiddenEdgeTest(HiddenBase):
    def test_all_hidden_and_truly_empty(self):
        # 验收 12
        store = {HK: json.dumps(["Birch", "Meadow", "Summit"])}
        r = self.run_steps("var o={hello:txt($('.hello b')),btn:txt($('.hello .tb')),ov2:!!$('.ov2'),s:snap()};click($('.vbtn[data-v=\"overview\"]'));"
                           "click($('.hello .tb'));o.view=app.getAttribute('data-view');return o;", store=store)["r"]
        self.assertEqual((r["hello"], r["btn"], r["ov2"], r["view"]), ("所有项目都被隐藏了", "选择项目", False, "select"))
        self.assertEqual(r["s"]["stats"], [0, 0, 0, 0])
        self.assertEqual(r["s"]["projs"], ["!Driftwood"])
        self.assertEqual(r["s"]["phid"], "已隐藏 3 个")
        self.assertEqual(r["s"]["cards"], [])
        empty = self.model([], self.cfg())
        for st in ({}, {HK: json.dumps(["Meadow"])}):
            r = self.run_steps("return txt($('.hello b'));", empty, store=st)["r"]
            self.assertEqual(r, "还没有读到任何任务")

    def test_wait_dot_only_for_waiting(self):
        # 验收 13：隐藏的项目里有等你决定 → 入口有小圆点和文字，总览不计；只有卡住没有等你决定 → 没有
        r = self.run_steps("function g(){return {dot:!!$('.phid .kdot'),tip:txt($('.phw .htip')),aria:$('.phid').getAttribute('aria-label'),rdot:!!$('.rsel .rdot'),rtitle:$('.rsel').getAttribute('title'),"
                           "ndot:!!$('.nsel .kdot'),w:+txt($('[data-num=\"st-w\"]'))};}sw('Birch');click($('.vbtn[data-v=\"overview\"]'));var a=g();"
                           "sw('Birch');click($('.sw[data-p=\"Summit\"]'));click($('.vbtn[data-v=\"overview\"]'));return {a:a,b:g()};")["r"]
        self.assertEqual(r["a"], {"dot": True, "tip": "隐藏的项目里有 1 件等你决定", "aria": "已隐藏 1 个，隐藏的项目里有 1 件等你决定",
                                  "rdot": True, "rtitle": None, "ndot": True, "w": 1})
        self.assertEqual(r["b"], {"dot": False, "tip": None, "aria": "已隐藏 1 个", "rdot": False, "rtitle": "已隐藏 1 个", "ndot": False, "w": 2})

    def test_persist_and_selected_project_hidden(self):
        # 验收 9、14：隐藏名单存在 soloco-board-hidden；上次选中的项目已被隐藏，刷新后停在总览
        out = self.run_steps("sw('Birch');return null;")
        self.assertEqual(json.loads(out["store"][HK]), ["Birch"])
        store = {HK: out["store"][HK], "soloco-board": json.dumps({"view": "overview", "project": "Birch", "range": "10"})}
        r = self.run_steps("var v=app.getAttribute('data-view');return {v:v,s:snap()};", store=store)["r"]
        self.assertEqual(r["v"], "overview")
        self.check(r["s"], self.expect(self.data(), {"Birch"}))

    def test_bad_or_blocked_storage(self):
        # 验收 17 和任务包：读不了、内容坏了都当成都不隐藏，不报错；存不了时本次打开期间仍然有效
        m = self.data()
        for raw in ("{oops", '"Birch"', '{"Birch":true}', "null", "[1,null,{}]"):
            with self.subTest(raw=raw):
                self.assertEqual(self.run_steps("return snap().projs;", store={HK: raw})["r"], self.expect(m)["projs"])
        self.assertEqual(self.run_steps("return snap().projs;", store={HK: '[1,"Birch",null]'})["r"], self.expect(m, {"Birch"})["projs"])
        out = self.run_steps("var a=snap().projs;sw('Birch');return {a:a,b:snap()};", store={HK: '["Birch"]'}, no_storage=True)
        self.assertEqual(out["r"]["a"], self.expect(m)["projs"])  # 读不了：都不隐藏
        self.check(out["r"]["b"], self.expect(m, {"Birch"}))  # 存不了：这次打开期间照样隐藏
        self.assertEqual(out["store"], {HK: '["Birch"]'})  # 什么都没写进去

    def test_card_param_opens_hidden_project_card(self):
        # 边界 6：?card= 指向隐藏项目的卡，详情照常打开，隐藏名单不变；面包屑上的项目名不能点（点了会进一个被隐藏的项目）
        m = self.data()
        k = [t["k"] for t in m["tasks"] if t["n"] == "B等"][0]
        out = self.run_steps("return {t:txt($('.dtitle')),crumb:$('.dcrumb').nodeName,act:$('.dcrumb').getAttribute('data-act'),wait:txt($('.dwait .q')),projs:$$('.psel').map(function(b){return b.getAttribute('data-p');})};",
                             m, search="?card=" + quote(k, safe=""), store={HK: '["Birch"]'})
        self.assertEqual(out["r"], {"t": "B等", "crumb": "SPAN", "act": None, "wait": "上不上", "projs": ["Meadow", "Summit", None]})
        self.assertEqual(out["store"][HK], '["Birch"]')

    def test_other_tab_changes(self):
        # 边界 5、6、8：别的标签页改了名单（storage 事件）——选中的项目被隐藏回总览；开着的详情属于刚被隐藏的项目就关掉；别的项目的详情不动
        r = self.run_steps("click($('.psel[data-p=\"Birch\"]'));click(byText('a.card','B进行'));var o={open:!!$('.det')};"
                           "storageEvent('soloco-board-hidden','[\"Summit\"]');o.keep=[!!$('.det'),app.getAttribute('data-view')];"
                           "storageEvent('soloco-board-hidden','[\"Summit\",\"Birch\"]');o.after=[!!$('.det'),app.getAttribute('data-view')];"
                           "o.saved=JSON.parse(STORE['soloco-board']).project;o.projs=$$('.psel').map(function(b){return b.getAttribute('data-p');});"
                           "storageEvent('soloco-board','{}');o.other=$$('.psel').length;storageEvent('soloco-board-hidden',null);o.back=$$('.psel').length;return o;")["r"]
        self.assertEqual(r, {"open": True, "keep": [True, "project"], "after": [False, "overview"], "saved": "全部",
                             "projs": ["Meadow", None], "other": 2, "back": 4})


class HiddenRefreshTest(HiddenBase):
    """服务模式局部刷新（验收 10、11）。"""

    def live(self, cards, fp="fp1"):
        link = lambda p: "/?card=" + quote(str(p), safe="")  # noqa: E731
        return self.model(cards, self.cfg(), live=True, fp=fp, link=link)

    REFRESH = "FETCH['/fingerprint']=NEW.fp;FETCH['/data']=NEW;document.hidden=false;(LD.visibilitychange||[]).forEach(function(f){f();});await tick(20);"

    def test_refresh_keeps_hidden_and_select_view(self):
        cards = self.cards()
        m1 = self.live(cards)
        m2 = self.live(cards + [self.card("b5", 项目="Birch", 任务="B新"), self.card("m4", 任务="M新")], "fp2")
        steps = (f"var NEW={json.dumps(m2, ensure_ascii=False)};sw('Birch');var row=$('.srow[data-k=\"sel-Birch\"]'),before=$$('.srow .smeta').map(txt);" + self.REFRESH
                 + "var o={view:app.getAttribute('data-view'),same:$('.srow[data-k=\"sel-Birch\"]')===row,before:before,after:$$('.srow .smeta').map(txt),"
                   "checked:$$('.sw').map(function(x){return x.getAttribute('aria-checked');})};o.s=snap();return o;")
        out = self.run_steps(steps, m1)
        r = out["r"]
        self.assertEqual((r["view"], r["same"]), ("select", True))
        self.assertEqual(r["before"][:2], ["未完成 3等你决定 1卡住 1已完成 1", "未完成 2等你决定 1已完成 1"])
        self.assertEqual(r["after"][:2], ["未完成 4等你决定 1卡住 1已完成 1", "未完成 3等你决定 1已完成 1"])
        self.assertEqual(r["checked"], ["false", "true", "true"])
        self.check(r["s"], dict(self.expect(m2, {"Birch"}), projs=["Meadow", "Summit"]))
        self.assertEqual(json.loads(out["store"][HK]), ["Birch"])

    def test_new_project_shown_and_rename(self):
        # 新项目 Driftwood 默认显示；Birch 的卡改名成 Marble：Marble 默认显示，“已隐藏”不再数 Birch，旧名字留在名单里
        cards = self.cards()
        m1 = self.live(cards)
        renamed = [self.card(c.path.parent.name, 项目="Marble", 任务=c.fields["任务"], 状态=c.fields["状态"], 等你决定=c.fields.get("等你决定", "无"))
                   if c.fields.get("项目") == "Birch" and not c.errors else c for c in cards if c.path.parent.name != "x1"]
        m2 = self.live(renamed + [self.card("d1", 项目="Driftwood", 任务="D新")], "fp2")
        self.assertEqual([p["name"] for p in m2["projects"]], ["Driftwood", "Marble", "Meadow", "Summit"])
        steps = (f"var NEW={json.dumps(m2, ensure_ascii=False)};sw('Birch');click($('.vbtn[data-v=\"overview\"]'));var a=txt($('.phid .fx'));" + self.REFRESH
                 + "var o={a:a,phid:txt($('.phid .fx')),s:snap()};click($('.plb'));o.note=txt($('[data-num=\"sel-n\"]'));o.dis=($('[data-act=\"showall\"]').getAttribute('aria-disabled')==='true');return o;")
        out = self.run_steps(steps, m1)
        r = out["r"]
        self.assertEqual((r["a"], r["phid"]), ("已隐藏 1 个", None))
        self.assertEqual(r["s"]["projs"], ["Driftwood", "Marble", "Meadow", "Summit"])
        self.assertEqual(r["s"]["stats"], self.expect(m2)["stats"])
        self.assertEqual((r["note"], r["dis"]), ("显示 4 · 隐藏 0", True))
        self.assertEqual(json.loads(out["store"][HK]), ["Birch"])  # 旧名字不清理

    def test_card_param_survives_refresh(self):
        # ?card= 打开的隐藏项目的卡：局部刷新后详情还开着
        cards = self.cards()
        m1 = self.live(cards)
        m2 = self.live(cards + [self.card("m4", 任务="M新")], "fp2")
        k = [t["k"] for t in m1["tasks"] if t["n"] == "B等"][0]
        detail = {"p": "Birch", "n": "B等", "errors": [], "fields": dict(self.cards()[3].fields), "fieldErr": {}, "stuck": "", "done": False, "ago": "1 小时前",
                  "stale": False, "body": "", "raw": "", "kind": "ok", "full": k, "rel": "b1/状态.md", "files": [], "now": "21:23", "wait": True, "ask": "上不上", "tl": []}
        steps = f"var NEW={json.dumps(m2, ensure_ascii=False)};await tick(5);var a=txt($('.dtitle'));" + self.REFRESH + "await tick(5);return [a,txt($('.dtitle')),$$('.psel').length];"
        out = self.run_steps(steps, m1, search="?card=" + quote(k, safe=""), store={HK: '["Birch"]'}, fetch={"/detail": detail})
        self.assertEqual(out["r"], ["B等", "B等", 2])  # 左栏只有 Meadow、Summit


if __name__ == "__main__":
    unittest.main()

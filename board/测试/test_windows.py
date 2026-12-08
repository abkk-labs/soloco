"""Windows 适配的模拟测试（B23）。本机没有 Windows 和 PowerShell，所以：

- 路径判断用 ntpath 按 Windows 规则模拟；
- 打开浏览器、os.startfile 等系统调用全部 mock 掉，不真的打开任何东西；
- PowerShell 脚本只做静态检查（BOM、5.1 不支持的语法、和 .sh 对齐的提示与退出码）。

这些测试过了不等于 Windows 上能用。在 Windows 10/11、自带 PowerShell 5.1、普通用户的电脑上实测时至少要看：

- link-skills.ps1：中文不乱码、建出的是 Junction、重复运行不报错；错名退出 1、参数不对退出 2；
  同名普通文件夹跳过不动，断链能替换；从 Git Bash 用 -File 调用时路径转换正常；
- 自启动/安装.ps1：-DryRun 不改系统；普通用户能注册、无黑窗口、127.0.0.1:8787 返回 200、日志中文正常；
  非法端口退出 1 且旧任务不变；端口被占时日志每 30 秒一条；结束 pythonw 后能被拉起；
  重新登录后自动启动、超过 72 小时不被杀；卸载.ps1 可重复运行、日志保留；
- build.py --open：能打开浏览器（没有 .html 关联时给出提示），代码页 936 和管道输出下中文不报错；
- serve.py /detail：项目里的卡返回 200（大小写不同也一样）；..、别的盘、UNC、长路径前缀、目录联接后面的卡、
  8.3 短名、尾随点或空格、备用数据流都返回 404 或正是同一张卡，且对 UNC 不发起 SMB 连接；
- 带 BOM 的状态卡正常显示；中文和空格路径、应用商店 Python 的 pythonw.exe 能用；
- 照安装说明.md 的 Windows 分支从头装一遍，记下实际输出和文档不一致的地方。
"""

from __future__ import annotations

import importlib.util
import io
import json
import ntpath
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from unittest import mock

BOARD = Path(__file__).resolve().parent.parent
REPO = BOARD.parent
sys.path.insert(0, str(BOARD))
import build  # noqa: E402
import serve  # noqa: E402

_spec = importlib.util.spec_from_file_location("win_task", BOARD / "自启动" / "win_task.py")
win_task = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(win_task)

PS_FILES = [REPO / "scripts" / "link-skills.ps1", BOARD / "自启动" / "安装.ps1", BOARD / "自启动" / "卸载.ps1"]


class OpenInBrowserTest(unittest.TestCase):
    """build.py --open 三个平台的分支。"""

    def setUp(self):
        self.path = Path("/tmp/x/看板.html")

    def test_macos_uses_open_command_as_before(self):
        with mock.patch.object(build.subprocess, "run") as run:
            build.open_in_browser(self.path, "darwin")
        run.assert_called_once_with(["open", str(self.path)], check=False)

    def test_windows_uses_startfile(self):
        with mock.patch.object(build.os, "startfile", create=True) as start, \
                mock.patch.object(build.subprocess, "run") as run:
            build.open_in_browser(self.path, "win32")
        start.assert_called_once_with(str(self.path))
        run.assert_not_called()

    def test_windows_startfile_failure_prints_hint(self):
        out = io.StringIO()
        err = OSError(1155, "没有应用程序与此操作的指定文件有关联")
        with mock.patch.object(build.os, "startfile", create=True, side_effect=err), mock.patch("sys.stdout", out):
            build.open_in_browser(self.path, "win32")
        self.assertIn("没能自动打开浏览器（没有应用程序与此操作的指定文件有关联）", out.getvalue())
        self.assertIn(f"请手动用浏览器打开：{self.path}", out.getvalue())

    def test_linux_uses_xdg_open(self):
        with mock.patch.object(build.shutil, "which", return_value="/usr/bin/xdg-open"), \
                mock.patch.object(build.subprocess, "run") as run, \
                mock.patch.object(build.webbrowser, "open") as web:
            build.open_in_browser(self.path, "linux")
        run.assert_called_once_with(["/usr/bin/xdg-open", str(self.path)], check=False)
        web.assert_not_called()

    def test_linux_without_xdg_open_falls_back_to_webbrowser(self):
        out = io.StringIO()
        with mock.patch.object(build.shutil, "which", return_value=None), \
                mock.patch.object(build.subprocess, "run") as run, \
                mock.patch.object(build.webbrowser, "open", return_value=False) as web, \
                mock.patch("sys.stdout", out):
            build.open_in_browser(self.path, "linux")
        run.assert_not_called()
        web.assert_called_once_with(self.path.as_uri())
        self.assertIn("请手动打开", out.getvalue())

    def test_default_platform_is_current(self):
        with mock.patch.object(build.sys, "platform", "darwin"), mock.patch.object(build.subprocess, "run") as run:
            build.open_in_browser(self.path)
        run.assert_called_once_with(["open", str(self.path)], check=False)

    def test_main_open_calls_open_in_browser_with_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            cfg.write_text('{"projects": []}', encoding="utf-8")
            out = Path(tmp) / "看板.html"
            with mock.patch.object(build, "OUTPUT_PATH", out), \
                    mock.patch.object(build, "open_in_browser") as opener, \
                    mock.patch("sys.stdout", io.StringIO()):
                build.main(["--config", str(cfg), "--now", "2026-12-07 21:23", "--open"])
            opener.assert_called_once_with(out)
            self.assertTrue(out.is_file())


class FileHrefTest(unittest.TestCase):
    """静态页卡片链接 file://：Windows 路径要变成 file:///C:/… 而不是 file://C:%5C…"""

    def test_windows_drive_path(self):
        p = PureWindowsPath(r"C:\Users\Birch\proj\A 01\状态.md")
        self.assertEqual(build.file_href(p, windows=True),
                         "file:///C:/Users/Birch/proj/A%2001/%E7%8A%B6%E6%80%81.md")

    def test_windows_unc_path(self):
        p = PureWindowsPath(r"\\nas\share\proj\状态.md")
        self.assertEqual(build.file_href(p, windows=True), "file://nas/share/proj/%E7%8A%B6%E6%80%81.md")

    def test_posix_unchanged(self):
        p = Path("/home/birch/proj/状态.md")
        self.assertEqual(build.file_href(p, windows=False), "file:///home/birch/proj/%E7%8A%B6%E6%80%81.md")


class JunctionSkipTest(unittest.TestCase):
    """Windows 的目录联接：os.walk 会钻进去，看板要和 macOS 不跟随目录符号链接一样跳过它。"""

    def test_not_windows_is_never_junction(self):
        with mock.patch.object(build.os, "name", "posix"):
            self.assertFalse(build.is_junction(str(BOARD)))

    def test_find_cards_skips_junction_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for d in ("A01", "联接"):
                (root / d).mkdir()
                (root / d / "状态.md").write_text("x", encoding="utf-8")
            with mock.patch.object(build, "is_junction", side_effect=lambda p: os.path.basename(p) == "联接"):
                found = build.find_cards(root)
        self.assertEqual([p.parent.name for p in found], ["A01"])


class Utf8StdioTest(unittest.TestCase):
    """Windows 上输出被管道接走时改成 UTF-8，免得打印中文报 UnicodeEncodeError。"""

    def fake(self, enc):
        s = mock.Mock()
        s.encoding = enc
        return s

    def test_windows_non_utf8_reconfigured(self):
        out, err = self.fake("cp1252"), self.fake("utf-8")
        with mock.patch.object(build.os, "name", "nt"), mock.patch.object(build.sys, "stdout", out), \
                mock.patch.object(build.sys, "stderr", err):
            build.utf8_stdio()
        out.reconfigure.assert_called_once_with(encoding="utf-8", errors="replace")
        err.reconfigure.assert_not_called()

    def test_windows_pythonw_none_streams_ok(self):
        with mock.patch.object(build.os, "name", "nt"), mock.patch.object(build.sys, "stdout", None), \
                mock.patch.object(build.sys, "stderr", None):
            build.utf8_stdio()

    def test_other_systems_untouched(self):
        out = self.fake("ascii")
        with mock.patch.object(build.os, "name", "posix"), mock.patch.object(build.sys, "stdout", out):
            build.utf8_stdio()
        out.reconfigure.assert_not_called()


class BomTest(unittest.TestCase):
    """Windows 上记事本、PowerShell 5.1 的 Set-Content -Encoding UTF8 存的文件带 BOM，配置和状态卡都要照常读。"""

    CARD = ("---\n项目: Meadow\n任务: 任务\n档位: 中\n当前环节: 工程师\n状态: 进行中\n返工次数: 0\n"
            "等你决定: 无\n更新时间: 2026-12-07 10:00\n---\n\n正文\n")

    def test_card_and_config_with_bom(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            card = root / "proj" / "A01" / "状态.md"
            card.parent.mkdir(parents=True)
            card.write_bytes(b"\xef\xbb\xbf" + self.CARD.replace("\n", "\r\n").encode("utf-8"))
            cfg = root / "config.json"
            cfg.write_bytes(b"\xef\xbb\xbf" + json.dumps({"projects": [{"name": "Meadow", "path": "proj"}]}).encode("utf-8"))
            c = build.read_card(card, "Meadow")
            self.assertEqual(c.errors, [])
            self.assertEqual(c.fields["项目"], "Meadow")
            self.assertEqual(build.load_config(cfg)["projects"][0]["name"], "Meadow")
            self.assertEqual(serve.load_config(cfg)["projects"][0]["name"], "Meadow")
            real = serve.allowed_card(str(card), cfg)
            self.assertIsNotNone(real)
            detail = serve.card_detail(real, cfg)
            self.assertEqual(detail["kind"], "ok")
            self.assertEqual(detail["body"], "正文")


class WindowsDetailPathTest(unittest.TestCase):
    """/detail 的路径判断在 Windows 规则下（ntpath 模拟）。

    allowed_card 在 Windows 上分两层：
    1. windows_raw_ok：碰文件系统前的纯字符串检查，只放行盘符绝对路径和“字面上在配置的 UNC 项目目录里”的 UNC；
    2. realpath 后用 _inside 判断在项目目录里，再要求和看板扫描到的卡逐字相等。
    这里用 ntpath.normpath 代替 realpath 的“解析 ..”那一半来模拟第 2 层。
    """

    ROOT = r"C:\Users\Birch\proj\docs\reports"

    def second_layer(self, raw: str, root: str = ROOT) -> bool:
        return serve._inside(ntpath.normpath(raw), ntpath.normpath(root), ntpath)

    def test_card_inside_project_passes(self):
        raw = self.ROOT + r"\2026-12-08-A01\状态.md"
        self.assertTrue(serve.windows_raw_ok(raw, [self.ROOT]))
        self.assertTrue(self.second_layer(raw))
        self.assertTrue(serve.windows_raw_ok(raw.replace("\\", "/"), [self.ROOT]))  # 正斜杠写法也是盘符绝对路径

    def test_dotdot_escape_denied(self):
        for raw in (self.ROOT + r"\..\..\secret\状态.md", self.ROOT + r"\A01\..\..\状态.md",
                    self.ROOT + r"/../outside/状态.md"):
            with self.subTest(raw=raw):
                self.assertFalse(self.second_layer(raw))

    def test_other_drive_denied(self):
        self.assertFalse(self.second_layer(r"D:\Users\Birch\proj\docs\reports\A01\状态.md"))
        self.assertFalse(self.second_layer(r"D:\状态.md"))

    def test_case_variant_denied_lexically(self):
        # 字面上大小写不同就不算在项目里（偏严）；真实 Windows 上 realpath 会把存在的路径规范成同一种大小写
        self.assertFalse(self.second_layer(r"c:\users\birch\PROJ\docs\reports\A01\状态.md"))

    def test_prefix_sibling_denied(self):
        self.assertFalse(self.second_layer(self.ROOT + r"-evil\A01\状态.md"))

    def test_unc_and_device_paths_denied_before_filesystem(self):
        for raw in (r"\\evil\share\状态.md", "//evil/share/状态.md", r"\/evil\share\状态.md", r"/\evil\share\状态.md",
                    r"\\?\C:\Users\Birch\proj\docs\reports\A01\状态.md", r"\\.\C:\Users\Birch\proj\docs\reports\A01\状态.md",
                    r"\\?\UNC\evil\share\状态.md", r"\??\UNC\evil\share\状态.md", r"\Users\Birch\proj\状态.md",
                    r"C:Users\Birch\状态.md", "状态.md", ""):
            with self.subTest(raw=raw):
                self.assertFalse(serve.windows_raw_ok(raw, [self.ROOT]))

    def test_unc_allowed_only_inside_configured_unc_root(self):
        root = r"\\nas\share\proj\docs\reports"
        self.assertTrue(serve.windows_raw_ok(root + r"\A01\状态.md", [root]))
        self.assertTrue(serve.windows_raw_ok(r"\\NAS\Share\proj\docs\reports\A01\状态.md", [root]))
        self.assertFalse(serve.windows_raw_ok(root + r"\..\..\other\状态.md", [root]))
        self.assertFalse(serve.windows_raw_ok(r"\\nas\other\状态.md", [root]))
        self.assertFalse(serve.windows_raw_ok(r"\\evil\share\proj\docs\reports\A01\状态.md", [root]))
        self.assertFalse(serve.windows_raw_ok(r"\\?\UNC\nas\share\proj\docs\reports\A01\状态.md", [root]))

    def test_allowed_card_runs_string_check_before_touching_filesystem(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "proj"
            (proj / "A01").mkdir(parents=True)
            card = proj / "A01" / "状态.md"
            card.write_text("---\n---\n", encoding="utf-8")
            cfg = Path(tmp) / "config.json"
            cfg.write_text(json.dumps({"projects": [{"name": "Meadow", "path": str(proj)}]}), encoding="utf-8")
            self.assertIsNotNone(serve.allowed_card(str(card), cfg))  # 对照：非 Windows 照常放行
            with mock.patch.object(serve, "IS_WINDOWS", True), \
                    mock.patch.object(serve, "windows_raw_ok", return_value=False) as check, \
                    mock.patch.object(serve.os.path, "realpath", side_effect=AssertionError("不该碰文件系统")) as real:
                self.assertIsNone(serve.allowed_card(str(card), cfg))
            check.assert_called_once()
            self.assertEqual(check.call_args[0][1], [str(proj)])
            real.assert_not_called()


class WinTaskTest(unittest.TestCase):
    """board/自启动/win_task.py：任务 XML 和后台运行循环。"""

    def test_port_rules_match_macos(self):
        for ok in ("1024", "8787", "9000", "65535"):
            self.assertTrue(win_task.valid_port(ok), ok)
        for bad in ("", "0", "08", "08787", "1023", "65536", "99999", "123456", "abc", "8787x", " 8787",
                    "8787\n", "+8787", "-1", "８７８７", "87.0"):
            self.assertFalse(win_task.valid_port(bad), repr(bad))

    def test_ps1_port_regex_same_as_python(self):
        text = (BOARD / "自启动" / "安装.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("-cmatch '^[1-9][0-9]{0,4}\\z'", text)
        self.assertIn("-lt 1024", text)
        self.assertIn("-gt 65535", text)
        self.assertEqual(win_task._PORT.pattern, "[1-9][0-9]{0,4}")

    def xml(self, **over):
        args = dict(pythonw=r"C:\Program Files\Python312\pythonw.exe", port="8787",
                    log=r"C:\Users\Birch\AppData\Local\SoloCo\soloco-board.log", user=r"PC\Birch & Co",
                    launcher=r"C:\soloco\board\自启动\win_task.py", workdir=r"C:\soloco\board")
        args.update(over)
        return win_task.task_xml(**args)

    def test_xml_is_ascii_and_current_user_without_admin(self):
        x = self.xml()
        x.encode("ascii")
        self.assertIn("<LogonType>InteractiveToken</LogonType>", x)
        self.assertIn("<RunLevel>LeastPrivilege</RunLevel>", x)
        self.assertNotIn("HighestAvailable", x)
        self.assertEqual(x.count("<UserId>PC\\Birch &amp; Co</UserId>"), 2)  # 登录触发器和运行身份都是当前用户
        self.assertIn("<LogonTrigger>", x)

    def test_xml_settings(self):
        x = self.xml()
        self.assertIn("<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>", x)  # 默认 72 小时会被杀，必须关掉
        self.assertIn("<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>", x)
        self.assertIn("<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>", x)
        self.assertIn("<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>", x)
        self.assertRegex(x, r"<RestartOnFailure>\s*<Interval>PT1M</Interval>\s*<Count>999</Count>")

    def test_xml_action(self):
        x = self.xml()
        self.assertIn("<Command>\"C:\\Program Files\\Python312\\pythonw.exe\"</Command>", x)
        self.assertIn("<WorkingDirectory>C:\\soloco\\board</WorkingDirectory>", x)
        m = re.search(r"<Arguments>(.*)</Arguments>", x)
        args = m.group(1)
        self.assertIn("C:\\soloco\\board\\&#33258;&#21551;&#21160;\\win_task.py run --port 8787 --log ", args)
        self.assertIn("C:\\Users\\Birch\\AppData\\Local\\SoloCo\\soloco-board.log", args)

    def test_xml_rejects_bad_port(self):
        with self.assertRaises(ValueError):
            self.xml(port="08")

    @unittest.skipUnless(shutil.which("xmllint"), "没有 xmllint，跳过 XML 格式校验")
    def test_xml_well_formed_as_utf16(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "task.xml"
            f.write_bytes(self.xml().encode("utf-16"))
            r = subprocess.run(["xmllint", "--noout", str(f)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_quote_arg_windows_rules(self):
        q = win_task.quote_arg
        self.assertEqual(q(r"C:\a\b.py"), r"C:\a\b.py")
        self.assertEqual(q(r"C:\Program Files\x.exe"), r'"C:\Program Files\x.exe"')
        self.assertEqual(q("C:\\a b\\"), '"C:\\a b\\\\"')  # 结尾的反斜杠要成对，否则会把引号转义掉
        self.assertEqual(q(""), '""')
        self.assertEqual(q('a"b'), '"a\\"b"')

    def test_run_logs_and_restarts_after_30s(self):
        calls, sleeps = [], []

        def fake_serve(argv):
            calls.append(argv)
            if len(calls) == 1:
                raise SystemExit("端口 8787 用不了：[WinError 10048] 地址已在使用（换一个：--port 9000）")
            raise RuntimeError("意外")

        old = sys.stdout, sys.stderr
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "SoloCo" / "soloco-board.log"
            try:
                win_task.run("8787", str(log), serve_main=fake_serve, sleep=sleeps.append, max_runs=2)
            finally:
                sys.stdout.close()
                sys.stdout, sys.stderr = old
            text = log.read_text(encoding="utf-8")
        self.assertEqual(calls, [["--port", "8787"], ["--port", "8787"]])
        self.assertEqual(sleeps, [30])
        self.assertEqual(text.count("任务计划程序启动看板服务"), 2)
        self.assertIn("端口 8787 用不了", text)
        self.assertIn("RuntimeError: 意外", text)
        self.assertIn("30 秒后重新启动", text)

    def test_main_rejects_bad_port(self):
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            code = win_task.main(["xml", "--python", "p", "--port", "80", "--log", "l", "--user", "u"])
        self.assertEqual(code, 1)
        self.assertIn("1024–65535", err.getvalue())


class PowerShellStaticTest(unittest.TestCase):
    """PowerShell 脚本的静态检查（本机没有 PowerShell，不能真跑）。"""

    def code_lines(self, path: Path) -> list[str]:
        text = path.read_text(encoding="utf-8-sig")
        return [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]

    def test_utf8_with_bom(self):
        for p in PS_FILES:
            with self.subTest(p=p.name):
                raw = p.read_bytes()
                self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "Windows PowerShell 5.1 要 BOM 才按 UTF-8 读")
                raw[3:].decode("utf-8")

    def test_no_powershell7_only_syntax(self):
        banned = [(r"\?\?", "?? 运算符"), (r"\?\.", "?. 运算符"), (r"&&", "&& 管道链"), (r"\|\|", "|| 管道链"),
                  (r"-Parallel\b", "ForEach-Object -Parallel"), (r"-AsHashtable\b", "ConvertFrom-Json -AsHashtable"),
                  (r"\$PSStyle\b", "$PSStyle"), (r"\bclean\s*\{", "clean 块"), (r"\s\?\s.*\s:\s", "三元运算符"),
                  (r"SymbolicLink'?\s*-", "符号链接（要管理员或开发者模式）"), (r"\bsudo\b", "sudo"),
                  (r"\$env:PORT\b", "通用 PORT 变量")]
        for p in PS_FILES:
            code = "\n".join(self.code_lines(p))
            for pat, what in banned:
                with self.subTest(p=p.name, what=what):
                    self.assertIsNone(re.search(pat, code), f"{p.name} 用了 {what}")

    def test_link_skills_aligned_with_sh(self):
        ps = (REPO / "scripts" / "link-skills.ps1").read_text(encoding="utf-8-sig")
        sh = (REPO / "scripts" / "link-skills.sh").read_text(encoding="utf-8")
        for msg in ("已链接 ", "已存在且不是链接，请手动处理", "错误：没有这些岗位：", "可用岗位：", "没有链接任何员工。",
                    "错误：不认识的参数 ", "错误：只能指定一个技能目录，多出来的是 ", "看起来是目录，是不是漏写了岗位名？"):
            with self.subTest(msg=msg):
                self.assertIn(msg, sh)
                self.assertIn(msg, ps)
        self.assertIn("lead、pm、designer、architect、engineer、qa、ops", ps)
        self.assertIn("New-Item -ItemType Junction", ps)
        self.assertIn("Quit 1", ps)  # 错名
        self.assertIn("Quit 2", ps)  # 参数不对
        self.assertIn("-ccontains", ps)  # 岗位名区分大小写，和 .sh 一致
        self.assertIn(r"'.claude\skills'", ps)
        self.assertNotIn("Remove-Item", ps)  # 5.1 的 Remove-Item 删联接可能连带删掉指向的内容
        # 先全部校验再动手：校验错误（Quit 1）出现在建目录和建联接之前
        self.assertLess(ps.index("Quit 1"), ps.index("New-Item -ItemType Directory"))
        self.assertLess(ps.index("New-Item -ItemType Directory"), ps.index("New-Item -ItemType Junction"))

    def test_autostart_scripts_aligned(self):
        inst = (BOARD / "自启动" / "安装.ps1").read_text(encoding="utf-8-sig")
        uninst = (BOARD / "自启动" / "卸载.ps1").read_text(encoding="utf-8-sig")
        for text in (inst, uninst):
            self.assertIn("$TaskName = 'SoloCoBoard'", text)
        self.assertEqual(win_task.TASK_NAME, "SoloCoBoard")
        self.assertIn("SOLOCO_PORT", inst)
        self.assertIn("$env:DRY_RUN -eq '1'", inst)  # 只认 1，和 macOS 版一致
        self.assertIn("pythonw.exe", inst)
        # 端口校验在动系统之前；演练在动系统之前退出
        first_change = inst.index("Unregister-ScheduledTask")
        self.assertLess(inst.index("-cmatch"), first_change)
        self.assertLess(inst.index("if ($Dry)"), first_change)
        self.assertLess(inst.index("Unregister-ScheduledTask"), inst.index("Register-ScheduledTask -TaskName"))
        self.assertIn("Unregister-ScheduledTask", uninst)
        self.assertNotIn("Remove-Item", uninst)  # 日志保留


if __name__ == "__main__":
    unittest.main()

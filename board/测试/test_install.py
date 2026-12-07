"""board/自启动/安装.sh 的测试（B19 起支持 SOLOCO_PORT=）。

不碰本机 launchd：HOME 指向临时目录，PATH 前面放一个假的 launchctl，只记录被调用的参数。
需要 macOS 的 plutil 校验 plist，没有时跳过。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "自启动" / "安装.sh"
LABEL = "com.soloco.board"


@unittest.skipUnless(shutil.which("plutil"), "没有 plutil（非 macOS），跳过安装脚本测试")
class InstallPortTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.home = root / "home"
        self.home.mkdir()
        bindir = root / "bin"
        bindir.mkdir()
        self.calls = root / "launchctl.log"
        fake = bindir / "launchctl"
        fake.write_text(f'#!/bin/sh\necho "$*" >> "{self.calls}"\n', encoding="utf-8")
        fake.chmod(0o755)
        self.env = dict(os.environ, HOME=str(self.home), PATH=f"{bindir}:{os.environ['PATH']}", PYTHON=sys.executable)
        for k in ("SOLOCO_PORT", "PORT", "DRY_RUN"):
            self.env.pop(k, None)
        self.plist = self.home / "Library" / "LaunchAgents" / f"{LABEL}.plist"

    def tearDown(self):
        self.tmp.cleanup()

    def run_sh(self, **env):
        return subprocess.run(["bash", str(SCRIPT)], env=dict(self.env, **env), capture_output=True, text=True, timeout=30)

    def launchctl(self) -> list[str]:
        return self.calls.read_text(encoding="utf-8").splitlines() if self.calls.exists() else []

    @staticmethod
    def port_in(xml: str) -> str:
        m = re.search(r"<string>--port</string><string>([^<]*)</string>", xml)
        return m.group(1) if m else ""

    def test_default_port_8787(self):
        r = self.run_sh()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.port_in(self.plist.read_text(encoding="utf-8")), "8787")
        self.assertIn("访问：http://127.0.0.1:8787/", r.stdout)
        self.assertIn("端口 8787", r.stdout)
        cmds = [c.split()[0] for c in self.launchctl()]
        self.assertEqual(cmds, ["bootout", "enable", "bootstrap"])

    def test_custom_port(self):
        r = self.run_sh(SOLOCO_PORT="9123")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.port_in(self.plist.read_text(encoding="utf-8")), "9123")
        self.assertIn("访问：http://127.0.0.1:9123/", r.stdout)
        self.assertIn("端口 9123", r.stdout)

    def test_boundaries_accepted(self):
        for port in ("1024", "65535"):
            with self.subTest(port=port):
                r = self.run_sh(SOLOCO_PORT=port, DRY_RUN="1")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.port_in(r.stdout), port)

    def test_invalid_port_changes_nothing(self):
        # 先装一份 9123，再用坏端口重装：必须报错退出，plist 和服务都不动
        self.assertEqual(self.run_sh(SOLOCO_PORT="9123").returncode, 0)
        before = self.plist.read_text(encoding="utf-8")
        n = len(self.launchctl())
        for port in ("0", "80", "1023", "65536", "99999999999", "abc", "9000x", " 9000", "-1", "08080", "1e4"):
            with self.subTest(port=port):
                r = self.run_sh(SOLOCO_PORT=port)
                self.assertEqual(r.returncode, 1)
                self.assertIn("SOLOCO_PORT 必须是 1024–65535 的整数", r.stderr)
                self.assertEqual(self.plist.read_text(encoding="utf-8"), before)
                self.assertEqual(len(self.launchctl()), n)  # 没调 launchctl，旧服务没被卸

    def test_reinstall_with_new_port_replaces_old(self):
        self.assertEqual(self.run_sh(SOLOCO_PORT="9123").returncode, 0)
        r = self.run_sh(SOLOCO_PORT="9124")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.port_in(self.plist.read_text(encoding="utf-8")), "9124")
        self.assertEqual(os.listdir(self.plist.parent), [f"{LABEL}.plist"])  # 只有一份
        # 第二次安装先卸掉同一标签的旧服务再加载新的
        second = [c.split()[0] for c in self.launchctl()][3:]
        self.assertEqual(second, ["bootout", "enable", "bootstrap"])
        self.assertTrue(all(LABEL in c for c in self.launchctl()[3:5]))

    def test_dry_run_touches_nothing(self):
        r = self.run_sh(SOLOCO_PORT="9200", DRY_RUN="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.port_in(r.stdout), "9200")
        self.assertIn(f"<key>Label</key><string>{LABEL}</string>", r.stdout)
        self.assertEqual(self.launchctl(), [])
        self.assertEqual(list(self.home.iterdir()), [])  # HOME 下什么都没写

    def test_generic_port_env_ignored(self):
        # 终端里常见的 PORT=3000 不影响安装；SOLOCO_PORT 为空也按默认
        for env in ({"PORT": "3000"}, {"PORT": "3000", "SOLOCO_PORT": ""}):
            with self.subTest(env=env):
                r = self.run_sh(DRY_RUN="1", **env)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.port_in(r.stdout), "8787")

    def test_only_dry_run_1_is_dry(self):
        # DRY_RUN=0、空值都按真实安装：写 plist、调用 launchctl
        for i, val in enumerate(("0", "")):
            with self.subTest(DRY_RUN=val):
                r = self.run_sh(DRY_RUN=val, SOLOCO_PORT=str(9300 + i))
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertNotIn("<plist", r.stdout)
                self.assertIn(f"访问：http://127.0.0.1:{9300 + i}/", r.stdout)
                self.assertEqual(self.port_in(self.plist.read_text(encoding="utf-8")), str(9300 + i))
                self.assertEqual([c.split()[0] for c in self.launchctl()][-3:], ["bootout", "enable", "bootstrap"])
                self.assertEqual(len(self.launchctl()), 3 * (i + 1))

    def test_install_hint_mentions_soloco_port(self):
        r = self.run_sh()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("SOLOCO_PORT=", r.stdout)


if __name__ == "__main__":
    unittest.main()

"""Claude Code 插件清单的测试（B30）。

只读仓库根目录的 .claude-plugin/plugin.json 和 marketplace.json，不调用 claude 命令，不碰本机配置。
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
PLUGIN = ROOT / ".claude-plugin" / "plugin.json"
MARKETPLACE = ROOT / ".claude-plugin" / "marketplace.json"
CHANGELOG = ROOT / "更新记录.md"
# 开发板块 7 位 + 运营板块 5 位（B35）。写成名单而不是只看磁盘：多出、少了、改名一个目录都会报出来。
ROLES = {
    "lead", "pm", "designer", "architect", "engineer", "qa", "ops",
    "user", "content", "campaign", "data", "review",
}


def load(path: Path) -> dict:
    with path.open(encoding="utf-8") as f:
        return json.load(f)


class PluginManifestTest(unittest.TestCase):
    def test_both_manifests_parse(self):
        self.assertIsInstance(load(PLUGIN), dict)
        self.assertIsInstance(load(MARKETPLACE), dict)

    def test_skills_match_role_dirs(self):
        skills = load(PLUGIN)["skills"]
        on_disk = {p.name for p in ROOT.glob("soloco-*") if p.is_dir()}
        self.assertEqual({f"soloco-{r}" for r in ROLES}, on_disk)
        self.assertEqual(len(skills), len(on_disk))
        self.assertEqual(len(set(skills)), len(skills), "skills 里有重复")
        listed = set()
        for entry in skills:
            self.assertTrue(entry.startswith("./"), entry)
            name = entry[2:].rstrip("/")
            listed.add(name)
            self.assertTrue((ROOT / name / "SKILL.md").is_file(), f"{name} 缺 SKILL.md")
        self.assertEqual(listed, on_disk)

    def test_names_and_marketplace_entry(self):
        plugin = load(PLUGIN)
        market = load(MARKETPLACE)
        self.assertEqual(plugin["name"], "soloco")
        self.assertEqual(market["name"], "soloco")
        entries = [p for p in market["plugins"] if p["name"] == "soloco"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["source"], "./")

    def test_no_personal_identity(self):
        # 只写组织名，不写个人名字和邮箱
        plugin = load(PLUGIN)
        market = load(MARKETPLACE)
        self.assertEqual(plugin["author"]["name"], "abkk-labs")
        self.assertEqual(market["owner"]["name"], "abkk-labs")
        for path in (PLUGIN, MARKETPLACE):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("@", text, f"{path.name} 里不该有邮箱")
            self.assertNotIn('"email"', text)


class VersionTest(unittest.TestCase):
    """B36：plugin.json 标了 version 后，用户只在版本号变了时才收到更新。
    发版忘改版本号，或更新记录没跟上，用户就收不到更新、或看不到更新了什么。"""

    def test_plugin_has_version(self):
        version = load(PLUGIN).get("version")
        self.assertIsInstance(version, str)
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")

    def test_changelog_top_version_matches_plugin(self):
        text = CHANGELOG.read_text(encoding="utf-8")
        headings = re.findall(r"^## ([0-9][0-9A-Za-z.-]*)", text, flags=re.MULTILINE)
        self.assertTrue(headings, "更新记录.md 里没有版本小节")
        self.assertEqual(headings[0], load(PLUGIN)["version"],
                         "更新记录.md 最上面的版本号要和 plugin.json 的 version 一致")

    def test_marketplace_has_no_version(self):
        # 版本只在 plugin.json 写一处；marketplace 里再写一份容易两边不一致
        for entry in load(MARKETPLACE)["plugins"]:
            self.assertNotIn("version", entry)


class RoleCountTextTest(unittest.TestCase):
    """B60：链接脚本头部注释（--help 打印的就是它）和安装说明里写的岗位数、岗位短名，
    要和磁盘上的员工一致。加岗位时这几处容易漏改。"""

    def setUp(self):
        self.on_disk = {p.name[len("soloco-"):] for p in ROOT.glob("soloco-*") if p.is_dir()}

    def header(self, name: str) -> str:
        lines = (ROOT / "scripts" / name).read_text(encoding="utf-8-sig").splitlines()
        out = []
        for line in lines:
            if not line.startswith("#"):
                break
            out.append(line)
        return "\n".join(out)

    def test_link_script_headers(self):
        for name in ("link-skills.sh", "link-skills.ps1"):
            head = self.header(name)
            counts = re.findall(r"(\d+) 位", head)
            self.assertTrue(counts, f"{name} 头部注释没写岗位数")
            self.assertEqual({int(n) for n in counts}, {len(self.on_disk)}, name)
            # 头部列的岗位短名：取“短名”那一行起的英文小写词，去掉示例里的命令和扩展名
            start = head.index("岗位短名")
            end = head.index("写错岗位名")
            listed = set(re.findall(r"[a-z]+", head[start:end])) - {"sh"}
            self.assertEqual(listed, self.on_disk, name)

    def test_install_doc_role_count(self):
        text = (ROOT / "安装说明.md").read_text(encoding="utf-8")
        counts = re.findall(r"(\d+) 位员工", text)
        self.assertTrue(counts, "安装说明.md 里没写岗位数")
        self.assertEqual({int(n) for n in counts}, {len(self.on_disk)})
        # “只用看板”字段表的“当前环节”一行：开头写的岗位数和列出的岗位个数都要对
        row = re.search(r"^\s*\| 当前环节 \| (\d+) 个岗位之一：(.+?) \|$", text, flags=re.MULTILINE)
        self.assertIsNotNone(row, "安装说明.md 字段表里找不到“当前环节”一行")
        names = [n for n in re.split(r"[；/]", re.sub(r"(开发|运营)板块", "", row.group(2))) if n.strip()]
        self.assertEqual(int(row.group(1)), len(self.on_disk))
        self.assertEqual(len(names), len(self.on_disk))


if __name__ == "__main__":
    unittest.main()

"""Claude Code 插件清单的测试（B30）。

只读仓库根目录的 .claude-plugin/plugin.json 和 marketplace.json，不调用 claude 命令，不碰本机配置。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
PLUGIN = ROOT / ".claude-plugin" / "plugin.json"
MARKETPLACE = ROOT / ".claude-plugin" / "marketplace.json"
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


if __name__ == "__main__":
    unittest.main()

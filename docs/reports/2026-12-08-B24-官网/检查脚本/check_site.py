#!/usr/bin/env python3
"""B24 官网静态检查。用法（在仓库根目录）：

    python3 -B docs/reports/2026-12-08-B24-官网/检查脚本/check_site.py

检查：
1. 页面上的安装指令（定稿 v2 起只有首屏一段）和 README“最快上手”代码块逐字相同；
2. site/ 里除 GitHub 仓库链接外没有任何 http(s) 外链，也没有 // 开头的协议相对地址
   （og:url / og:image 指向本站最终地址，单独列出，不算外部资源）；
3. 禁用词、本机路径、邮箱；示例名只用 Meadow / Birch / Summit / Driftwood / Marble 之外的不检查；
4. 每个文件大小和页面首屏要下载的总量。
任何一条不过，退出码 1。
"""
import html
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[4]
SITE = ROOT / "site"
fails = []


def readme_text():
    s = (ROOT / "README.md").read_text(encoding="utf-8")
    m = re.search(r"## 最快上手.*?```text\n(.*?)\n```", s, re.S)
    return m.group(1) if m else None


# 1. 复制文字
index = (SITE / "index.html").read_text(encoding="utf-8")
pres = [html.unescape(re.sub(r"<[^>]+>", "", p)) for p in re.findall(r"<pre[^>]*>(.*?)</pre>", index, re.S)]
want = readme_text()
print("README 最快上手：", want)
for i, p in enumerate(pres, 1):
    ok = p == want
    print(f"页面第 {i} 段安装指令与 README 逐字相同：{'是' if ok else '否'}")
    if not ok:
        fails.append(f"第 {i} 段安装指令和 README 不一致")
if len(pres) != 1:
    fails.append(f"安装指令应有 1 段，实际 {len(pres)}")

# 2. 外链
OWN_SITE = "https://soloco.pages.dev/"
text_files = [p for p in SITE.rglob("*") if p.suffix in {".html", ".css", ".js", ".svg"}]
for f in text_files:
    s = f.read_text(encoding="utf-8")
    for url in re.findall(r"""(?:https?:)?//[^\s"'<>)]+""", s):
        if url.startswith("http://www.w3.org/2000/svg"):
            continue  # SVG 命名空间，不是请求
        if url.startswith("https://github.com/abkk-labs/soloco"):
            continue
        if url.startswith(OWN_SITE) and f.name == "index.html":
            print(f"  本站地址（分享卡片元信息）：{url}")
            continue
        fails.append(f"{f.relative_to(ROOT)} 有外部地址：{url}")
    if re.search(r"@import|url\(\s*['\"]?https?:", s):
        fails.append(f"{f.relative_to(ROOT)} 有外部 CSS 引用")

# 3. 禁用词、路径、个人信息
BANNED = ["小白", "新手", "零基础", "Claude", "Codex", "Cursor", "ChatGPT", "OpenAI", "Anthropic", "Gemini", "Copilot"]
PATTERNS = [
    (r"/Users/", "本机路径"), (r"/home/", "本机路径"), (r"[A-Za-z]:\\\\Users", "本机路径"),
    (r"/private/tmp|/var/folders", "临时目录"), (r"[\w.+-]+@[\w-]+\.[\w.]+", "邮箱"),
    (r"document\.cookie|gtag|analytics|googletagmanager|plausible|umami", "统计或 Cookie"),
]
for f in text_files:
    s = f.read_text(encoding="utf-8")
    for w in BANNED:
        if w in s:
            fails.append(f"{f.relative_to(ROOT)} 出现禁用词：{w}")
    for pat, what in PATTERNS:
        for m in re.findall(pat, s):
            fails.append(f"{f.relative_to(ROOT)} 疑似{what}：{m}")

# 4. 大小
total = 0
print("\n文件大小：")
for f in sorted(SITE.rglob("*")):
    if f.is_file():
        n = f.stat().st_size
        total += n
        flag = "  超过 300KB" if f.suffix in {".png", ".webp", ".jpg"} and n > 300 * 1024 else ""
        print(f"  {f.relative_to(SITE)}  {n / 1024:.1f} KB{flag}")
        if flag:
            fails.append(f"{f.name} 超过 300KB")
page = sum((SITE / p).stat().st_size for p in ["index.html", "style.css", "site.js", "theme-init.js", "favicon.svg", "assets/board.webp"])
print(f"  site/ 合计 {total / 1024:.1f} KB；打开页面实际下载 {page / 1024:.1f} KB（og.png 只给分享卡片用，页面不加载）")

print("\n结果：" + ("通过" if not fails else "不通过"))
for x in fails:
    print("  - " + x)
sys.exit(1 if fails else 0)

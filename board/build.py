#!/usr/bin/env python3
"""SoloCo 进度看板：读取各项目里的状态卡（状态.md），生成一个本地网页。

只读：不修改任何状态卡，也不保存数据。
用法：
    python3 board/build.py          生成 board/看板.html
    python3 board/build.py --open   生成后用浏览器打开
项目路径在配置文件里：先读 board/config.local.json（本机真实配置，不进仓库），
没有就读 board/config.json（仓库里的公开示例）。

只用于测试的参数：
    --config <路径>              指定配置文件（相对路径按配置文件所在目录解析）
    --now "YYYY-MM-DD HH:MM"     固定“现在”的时间

实时刷新的本地小服务见 board/serve.py，它复用这里的 scan() 和 render()。
"""

from __future__ import annotations

import argparse
import html
import json
import os
import shutil
import stat
import subprocess
import sys
import unicodedata
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable
from urllib.parse import quote

BOARD_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BOARD_DIR / "config.json"            # 公开示例配置（进仓库）
CONFIG_LOCAL_PATH = BOARD_DIR / "config.local.json"  # 本机真实配置（不进仓库，见 .gitignore）
OUTPUT_PATH = BOARD_DIR / "看板.html"

CARD_NAME = "状态.md"
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "dist", "build", "__pycache__", ".next", ".turbo"}

# 岗位名的唯一来源：按板块列出（岗位名, 头像首字）。项目负责人两个板块共用，单独列在最前（B34）。
# STAGES（校验用的全部岗位）、ROLE_INITIAL（头像首字）、SECTORS（看板分组）都由这里派生，别处不再写岗位名。
LEAD_ROLE = ("项目负责人", "项")
SECTOR_ROLES = (
    ("开发", (("产品经理", "产"), ("设计师", "设"), ("架构师", "架"), ("工程师", "工"), ("测试", "测"), ("运维", "运"))),
    ("运营", (("用户运营", "用"), ("内容运营", "内"), ("活动运营", "活"), ("数据运营", "数"), ("审核", "审"))),
)
LEAD = LEAD_ROLE[0]
SECTORS = [(name, [r for r, _ in roles]) for name, roles in SECTOR_ROLES]  # [(板块名, [岗位名…])]，不含项目负责人
STAGES = [LEAD] + [r for _, roles in SECTORS for r in roles]
ROLE_INITIAL = dict([LEAD_ROLE] + [pair for _, roles in SECTOR_ROLES for pair in roles])
# 改名前的旧岗位名 → 现名。旧卡照常识别、按现名显示和归列，不算格式有误（B16）
LEGACY_STAGES = {"总负责人": "项目负责人"}
STATUSES = ["待开始", "进行中", "等你决定", "返工中", "已完成"]
TIERS = ["小", "中", "大"]
REQUIRED = ["项目", "任务", "档位", "当前环节", "状态", "返工次数", "等你决定", "更新时间"]
TIME_FORMAT = "%Y-%m-%d %H:%M"
STORAGE_KEY = "soloco-board"
THEME_KEY = "soloco-board-theme"  # 只存手动选的主题：light / dark；没有就是浅色，不跟随系统（B26，B27 改默认浅色）


@dataclass
class Card:
    path: Path
    fields: dict[str, str]
    errors: list[str] = field(default_factory=list)
    updated: datetime | None = None
    rework: int = 0
    source: str = ""  # config.json 里的项目名（这张卡从哪个项目目录读到的）
    field_errors: dict[str, str] = field(default_factory=dict)  # 字段 → 短原因（详情面板标红用），和 errors 同时写入

    @property
    def done(self) -> bool:
        return self.fields.get("状态") == "已完成"


def default_config_path() -> Path:
    """没给 --config 时用的配置：有 config.local.json 就用它，否则用 config.json。"""
    return CONFIG_LOCAL_PATH if CONFIG_LOCAL_PATH.is_file() else CONFIG_PATH


def load_config(path: Path) -> dict:
    if not path.exists():
        sys.exit(f"找不到配置文件：{path}")
    return json.loads(path.read_text(encoding="utf-8-sig"))  # 容忍 Windows 编辑器加的 BOM


def resolve(path_text: str, base: Path = BOARD_DIR) -> Path:
    path = Path(os.path.expanduser(path_text))
    return path if path.is_absolute() else (base / path).resolve()


def is_junction(path: str) -> bool:
    """Windows 的目录联接（junction）。os.walk 只认符号链接，会钻进联接里；
    看板和 macOS 上一样不跟随目录链接，所以联接要自己挑出来跳过。非 Windows 恒为 False。"""
    if os.name != "nt":
        return False
    check = getattr(os.path, "isjunction", None)  # Python 3.12+
    if check is not None:
        return check(path)
    try:  # 3.8–3.11：看重解析标签
        st = os.lstat(path)
    except OSError:
        return False
    return bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT) \
        and getattr(st, "st_reparse_tag", None) == stat.IO_REPARSE_TAG_MOUNT_POINT


def find_cards(root: Path) -> list[Path]:
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if d not in SKIP_DIRS and not is_junction(os.path.join(dirpath, d))]
        for name in filenames:
            if unicodedata.normalize("NFC", name) == CARD_NAME:
                found.append(Path(dirpath) / name)
    return sorted(found)


def parse_front_matter(text: str) -> dict[str, str] | None:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    fields: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return fields
        # 按最先出现的冒号（半角或全角都算）切开；值里的冒号原样保留
        cut = min((i for i in (line.find(":"), line.find("：")) if i != -1), default=-1)
        if cut != -1:
            fields[line[:cut].strip()] = line[cut + 1:].strip()
    return None


def read_card(path: Path, source: str = "") -> Card:
    # utf-8-sig：Windows 上记事本、PowerShell 5.1 存的 UTF-8 文件可能带 BOM，不去掉的话第一行就不是 ---
    text = path.read_text(encoding="utf-8-sig")
    if not text.strip():
        return Card(path, {}, ["文件为空"], source=source)
    fields = parse_front_matter(text)
    if fields is None:
        return Card(path, {}, ["开头缺少 --- 包住的字段区"], source=source)
    card = Card(path, fields, source=source)
    fe = card.field_errors
    missing = [key for key in REQUIRED if not fields.get(key)]
    if missing:
        card.errors.append(f"缺少字段：{'、'.join(missing)}")
        fe.update((key, "缺失") for key in missing)
    if fields.get("当前环节") in LEGACY_STAGES:
        fields["当前环节"] = LEGACY_STAGES[fields["当前环节"]]
    tier, stage, status = fields.get("档位"), fields.get("当前环节"), fields.get("状态")
    if tier and tier not in TIERS:
        card.errors.append(f"档位 写成了「{tier}」，应为 {' / '.join(TIERS)}")
        fe["档位"] = "不在可选范围"
    # 已完成的任务不在任何人手上，当前环节写什么（“完成”“—”等）都放行（B29）；状态写错时不放行
    if stage and stage not in STAGES and status != "已完成":
        card.errors.append(f"当前环节「{stage}」不是 {len(STAGES)} 个岗位之一")
        fe["当前环节"] = "不是岗位之一"
    if status and status not in STATUSES:
        card.errors.append(f"状态 取值「{status}」不在可选范围内")
        fe["状态"] = "不在可选范围"
    if fields.get("返工次数"):
        try:
            card.rework = int(fields["返工次数"])
        except ValueError:
            card.errors.append(f"返工次数 不是整数：「{fields['返工次数']}」")
            fe["返工次数"] = "不是整数"
    if fields.get("更新时间"):
        try:
            card.updated = datetime.strptime(fields["更新时间"], TIME_FORMAT)
        except ValueError:
            card.errors.append(f"更新时间 格式不对：「{fields['更新时间']}」，应为 YYYY-MM-DD HH:MM")
            fe["更新时间"] = "格式不对"
    return card


def stuck_reasons(card: Card, now: datetime, stale_days: int) -> list[str]:
    """卡住：未完成，且返工 ≥ 2 次或超过 stale_days 天未更新（天数按整天向下取整，正好 stale_days 天不算）。"""
    if card.done:
        return []
    reasons = []
    if card.rework >= 2:
        reasons.append(f"已返工 {card.rework} 次")
    if card.updated and (now - card.updated).days > stale_days:
        reasons.append(f"{(now - card.updated).days} 天没更新")
    return reasons


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def file_href(path: Path, windows: bool = os.name == "nt") -> str:
    # 与 JS 的 encodeURI 一致的保留字符
    safe = "/:;,?@&=+$-_.!~*'()#"
    if windows:  # C:\a\b → file:///C:/a/b；\\server\share\a → file://server/share/a
        text = str(path).replace("\\", "/")
        return ("file:" if text.startswith("//") else "file:///") + quote(text, safe=safe)
    return "file://" + quote(str(path), safe=safe)


def utf8_stdio() -> None:
    """Windows 上输出被管道或文件接走、又没开 UTF-8 模式时，Python 用本地代码页（英文系统是 cp1252），
    打印中文会直接报 UnicodeEncodeError。统一改成 UTF-8。其他系统不动。"""
    if os.name != "nt":
        return
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure") \
                and (stream.encoding or "").lower().replace("-", "") != "utf8":
            stream.reconfigure(encoding="utf-8", errors="replace")


def open_in_browser(path: Path, platform: str | None = None) -> None:
    """--open：按平台用默认浏览器打开生成的页面。macOS 仍用 open 命令（行为不变）。"""
    platform = platform or sys.platform
    if platform == "darwin":
        subprocess.run(["open", str(path)], check=False)
    elif platform == "win32":
        try:
            os.startfile(str(path))  # noqa: 只有 Windows 有；按 .html 的文件关联打开（一般是默认浏览器）
        except OSError as e:  # 没有 .html 文件关联等情况
            print(f"没能自动打开浏览器（{getattr(e, 'strerror', None) or e}），请手动用浏览器打开：{path}")
    else:
        opener = shutil.which("xdg-open")
        if opener:
            subprocess.run([opener, str(path)], check=False)
        elif not webbrowser.open(path.as_uri()):
            print(f"没能自动打开浏览器，请手动打开：{path}")


def initial(name: str, two: bool = False) -> str:
    text = name.strip()
    if not text:
        return "?"
    part = text[:2] if two else text[0]
    first = part[0]
    if first.isascii() and first.isalpha():
        part = first.upper() + part[1:]
    return part


def project_initials(names: list[str]) -> dict[str, str]:
    """项目方块里的字：默认取首字；首字相同的项目都改用前两个字（设计确认 Q3）。"""
    groups: dict[str, list[str]] = {}
    for name in names:
        groups.setdefault(initial(name), []).append(name)
    result = {}
    for key, members in groups.items():
        for name in members:
            result[name] = initial(name, two=len(members) > 1)
    return result


# ---------------------------------------------------------------- 视图模型

TIER_SIZE = {"小": 1, "中": 2, "大": 3}
STATUS_ICON = {
    "待开始": ("#8e8e93", "0%", "dashed"),
    "进行中": ("var(--blue)", "50%", "solid"),
    "等你决定": ("var(--orange)", "100%", "solid"),
    "返工中": ("var(--red)", "25%", "solid"),
    "已完成": ("var(--green)", "100%", "solid"),
}
COLUMN_ORDER = {"返工中": 0, "进行中": 1, "待开始": 2}
SEP = "1px solid var(--sep)"
PANEL_SHADOW = "var(--sh-panel)"


@dataclass
class Task:
    card: Card
    p: str
    n: str
    s: str
    r: str
    st: str
    rw: int
    ask: str
    u: str
    dt: datetime
    mins: int
    days: int
    done: bool
    reasons: list[str]
    pi: str
    href: str  # 卡片链接：静态模式是 file://，服务模式由 serve.py 给出

    @property
    def stuck(self) -> bool:
        return bool(self.reasons)

    @property
    def reason(self) -> str:
        return " · ".join(self.reasons)

    @property
    def is_wait(self) -> bool:
        return not self.done and self.st == "等你决定"

    @property
    def path(self) -> str:
        return str(self.card.path)

    @property
    def time_short(self) -> str:
        return self.u[5:]

    @property
    def ago(self) -> str:
        return ago_text(self.mins)


def ago_text(mins: int) -> str:
    """相对时间文字（看板卡片和详情面板共用）：mins = 距更新时间的分钟数。"""
    if mins >= 1440:
        return f"{mins // 1440} 天前"
    if mins >= 60:
        return f"{mins // 60} 小时前"
    return f"{max(mins, 1)} 分钟前"


def make_task(card: Card, now: datetime, stale_days: int, initials: dict[str, str],
              link: Callable[[Path], str] = file_href) -> Task:
    f = card.fields
    dt = card.updated or now
    mins = int((now - dt).total_seconds() // 60)
    return Task(
        card=card, p=f["项目"], n=f["任务"], s=f["档位"], r=f["当前环节"], st=f["状态"], rw=card.rework,
        ask=f.get("等你决定", ""), u=f["更新时间"], dt=dt, mins=mins, days=mins // 1440, done=card.done,
        reasons=stuck_reasons(card, now, stale_days), pi=initials.get(f["项目"], initial(f["项目"])),
        href=link(card.path),
    )


# ---------------------------------------------------------------- HTML 片段
# 结构和内联样式数值照抄看板设计稿（Board.dc.html，设计稿不进仓库）；随宽度变化的部分用 class + @media。

SEG_TRACK = "display:inline-flex;padding:2px;border-radius:7px;background:var(--seg-track);gap:2px;"
SEG_BTN = "appearance:none;border:0;height:22px;border-radius:5px;font:inherit;font-size:12px;font-weight:500;"
PROJ_SQ16 = "width:16px;height:16px;border-radius:4px;background:var(--chip);color:var(--fg2);font-size:10px;font-weight:600;display:flex;align-items:center;justify-content:center;flex:none;"

# 页头图标（B43 换成定稿方案 C）：深色圆角底、3×3 圆点、左上橙点，图形照 board/设计稿/icon/favicon.svg（设计稿不进仓库）。
# 颜色都走主题变量（logo-*），两套主题取值相同，只有描边 --logo-ring 不同：浅色不描边，深色加一圈淡白边，
# 免得深色底板和深色页头连成一片（做法同官网页头 .ring）。
LOGO = (
    '<svg viewBox="0 0 100 100" width="28" height="28" aria-hidden="true" focusable="false" style="display:block;flex:none;">'
    '<rect width="100" height="100" rx="22" style="fill:var(--logo-bg)"></rect>'
    '<rect x="1.5" y="1.5" width="97" height="97" rx="20.5" style="fill:none;stroke:var(--logo-ring);stroke-width:3"></rect>'
    '<circle cx="28" cy="28" r="7.5" style="fill:var(--logo-org)"></circle>'
    '<g style="fill:var(--logo-dot)"><circle cx="50" cy="28" r="7.5"></circle><circle cx="72" cy="28" r="7.5"></circle>'
    '<circle cx="28" cy="50" r="7.5"></circle><circle cx="72" cy="50" r="7.5"></circle>'
    '<circle cx="28" cy="72" r="7.5"></circle><circle cx="50" cy="72" r="7.5"></circle></g>'
    '<g style="fill:var(--logo-dim)"><circle cx="50" cy="50" r="7.5"></circle><circle cx="72" cy="72" r="7.5"></circle></g></svg>'
)

# 标签页图标：和上面 LOGO 同形同色，原样用定稿 SVG（不描边），内联成 data URI，不引用外部文件。
FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100" rx="22" fill="#161618"/>'
    '<circle cx="28" cy="28" r="7.5" fill="#ff9500"/><circle cx="50" cy="28" r="7.5" fill="#ffffff"/>'
    '<circle cx="72" cy="28" r="7.5" fill="#ffffff"/><circle cx="28" cy="50" r="7.5" fill="#ffffff"/>'
    '<circle cx="50" cy="50" r="7.5" fill="#5c5c60"/><circle cx="72" cy="50" r="7.5" fill="#ffffff"/>'
    '<circle cx="28" cy="72" r="7.5" fill="#ffffff"/><circle cx="50" cy="72" r="7.5" fill="#ffffff"/>'
    '<circle cx="72" cy="72" r="7.5" fill="#5c5c60"/></svg>'
)
FAVICON_LINK = f'<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,{quote(FAVICON_SVG, safe="")}">'


_CHEV = '<svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true" focusable="false" style="display:block;"><path d="{d}" style="fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round"></path></svg>'
PJ_ARROW_L = '<button type="button" class="pj-arr" data-dir="-1" aria-label="项目栏向左翻" aria-disabled="true">' + _CHEV.format(d="M7.5 2.5 4 6l3.5 3.5") + '</button>'
PJ_ARROW_R = '<button type="button" class="pj-arr" data-dir="1" aria-label="项目栏向右翻" aria-disabled="true">' + _CHEV.format(d="M4.5 2.5 8 6l-3.5 3.5") + '</button>'


def pi_cls(pi: str) -> str:
    return ' class="pi2"' if len(pi) > 1 else ""


def proj_badge16(t: Task) -> str:
    return (
        f'<span class="r-pb" title="{esc(t.p)}" style="display:inline-flex;align-items:center;gap:6px;max-width:140px;min-width:0;">'
        f'<span{pi_cls(t.pi)} style="{PROJ_SQ16}">{esc(t.pi)}</span>'
        f'<span class="d-pname" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">{esc(t.p)}</span></span>'
    )


def role_badge(t: Task) -> str:
    return (
        '<span class="d-role" style="display:inline-flex;align-items:center;gap:5px;width:84px;flex:none;">'
        '<span style="width:16px;height:16px;border-radius:50%;background:var(--card);box-shadow:0 0 0 .5px var(--ring20);color:var(--fg2);font-size:9px;font-weight:600;display:flex;align-items:center;justify-content:center;">'
        f'{esc(ROLE_INITIAL[t.r])}</span>{esc(t.r)}</span>'
    ) if t.r in ROLE_INITIAL else (
        # 已完成卡不校验“当前环节”（B29），可能不是岗位名：首字取第一个字，名字超宽省略（B48 已完成行加了岗位列）
        '<span class="d-role" title="' + esc(t.r) + '" style="display:inline-flex;align-items:center;gap:5px;width:84px;flex:none;min-width:0;">'
        '<span style="width:16px;height:16px;border-radius:50%;background:var(--card);box-shadow:0 0 0 .5px var(--ring20);color:var(--fg2);font-size:9px;font-weight:600;display:flex;align-items:center;justify-content:center;flex:none;">'
        f'{esc(t.r[:1])}</span><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0;">{esc(t.r)}</span></span>'
    )


def row_meta(t: Task) -> str:
    return (
        '<span class="r-meta" style="display:flex;align-items:center;gap:10px;font-size:12px;color:var(--fg3);min-width:0;">'
        f'{proj_badge16(t)}{role_badge(t)}'
        f'<span style="width:76px;flex:none;text-align:right;font-variant-numeric:tabular-nums;">{esc(t.time_short)}</span></span>'
    )


def ring(t: Task, size: int) -> str:
    color, fill, dash = STATUS_ICON[t.st]
    if size == 16:
        outer = f"width:16px;height:16px;border-radius:50%;border:1.5px {dash} {color};box-sizing:border-box;padding:2px;"
    else:
        outer = f"width:12px;height:12px;border-radius:50%;border:1.5px {dash} {color};box-sizing:border-box;padding:1.5px;flex:none;"
    return (
        f'<span style="{outer}"><span style="display:block;width:100%;height:100%;border-radius:50%;'
        f'background:conic-gradient({color} {fill}, transparent 0);"></span></span>'
    )


def wait_row(t: Task, i: int) -> str:
    also = ""
    if t.stuck:
        also = (
            '<span style="flex:none;font-size:11px;line-height:18px;padding:0 6px;border-radius:9px;background:var(--red-bg);color:var(--red-t);">'
            f'也卡住：<span>{esc(t.reason)}</span></span>'
        )
    return (
        f'<a class="hv-row r-wrow" href="{esc(t.href)}" title="{esc(t.path)}" style="display:grid;column-gap:10px;row-gap:6px;align-items:center;padding:10px 14px;border-top:{SEP if i else "0"};text-decoration:none;color:var(--fg);">'
        '<span style="width:16px;height:16px;border-radius:50%;border:1.5px solid var(--orange);box-sizing:border-box;padding:2px;"><span style="display:block;width:100%;height:100%;border-radius:50%;background:var(--orange);"></span></span>'
        '<span style="display:flex;align-items:center;gap:8px;min-width:0;">'
        f'<span title="{esc(t.n)}" style="font-size:13px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0;">{esc(t.n)}</span>{also}</span>'
        f'{row_meta(t)}'
        f'<span style="grid-column:2 / -1;font-size:13px;color:var(--ask-fg);background:var(--ask-bg);border-radius:6px;padding:7px 10px;text-wrap:pretty;">{esc(t.ask)}</span>'
        '</a>'
    )


def stuck_row(t: Task, i: int) -> str:
    return (
        f'<a class="hv-row r-srow" href="{esc(t.href)}" title="{esc(t.path)}" style="display:grid;column-gap:10px;row-gap:4px;align-items:center;padding:10px 14px;border-top:{SEP if i else "0"};text-decoration:none;color:var(--fg);">'
        f'{ring(t, 16)}'
        f'<span title="{esc(t.n)}" style="font-size:13px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0;">{esc(t.n)}</span>'
        f'<span class="r-mcol" style="font-size:12px;font-weight:600;color:var(--red-t);white-space:nowrap;">{esc(t.reason)}</span>'
        f'{row_meta(t)}'
        '</a>'
    )


def section_head(icon: str, title: str, title_color: str, num: object, num_color: str, note: str, tail: str = "") -> str:
    color = f"color:{title_color};" if title_color else ""
    return (
        '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:0 4px;">'
        f'{icon}<span style="font-size:15px;font-weight:600;{color}">{esc(title)}</span>'
        f'<span style="font-size:15px;font-weight:600;color:{num_color};font-variant-numeric:tabular-nums;">{esc(num)}</span>'
        f'<span style="font-size:12px;color:var(--fg3);">{note}</span>{tail}</div>'
    )


def board_card(t: Task, extra_cls: str = "") -> str:
    on, off = "var(--fg2)", "var(--off)"
    z = TIER_SIZE[t.s]
    b2, b3 = (on if z >= 2 else off), (on if z >= 3 else off)
    rework = f"返工 {t.rw}" if t.rw > 0 else ""
    cls = f"hv-card{(' ' + extra_cls) if extra_cls else ''}"
    return (
        f'<a class="{cls}" href="{esc(t.href)}" title="{esc(t.path)}" style="display:flex;flex-direction:column;gap:6px;background:var(--card);border-radius:8px;padding:8px 10px;text-decoration:none;color:var(--fg);box-shadow:var(--sh-card);min-width:0;">'
        '<div style="display:flex;align-items:center;gap:6px;font-size:11px;color:var(--fg3);min-width:0;">'
        f'<span{pi_cls(t.pi)} style="width:14px;height:14px;border-radius:4px;background:var(--chip);color:var(--fg2);font-size:9px;font-weight:600;display:flex;align-items:center;justify-content:center;flex:none;">{esc(t.pi)}</span>'
        f'<span title="{esc(t.p)}" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0;flex:1;">{esc(t.p)}</span>'
        f'<span title="{esc(t.s)}档" style="flex:none;display:flex;align-items:flex-end;gap:1.5px;height:10px;">'
        f'<span style="width:3px;height:4px;border-radius:1px;background:{on};"></span>'
        f'<span style="width:3px;height:7px;border-radius:1px;background:{b2};"></span>'
        f'<span style="width:3px;height:10px;border-radius:1px;background:{b3};"></span></span></div>'
        f'<div title="{esc(t.n)}" style="font-size:13px;line-height:1.4;font-weight:500;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;">{esc(t.n)}</div>'
        '<div style="display:flex;align-items:center;gap:6px;font-size:11px;color:var(--fg3);min-width:0;">'
        f'{ring(t, 12)}<span style="white-space:nowrap;">{esc(t.st)}</span>'
        f'<span style="font-weight:600;color:var(--red-t);white-space:nowrap;">{esc(rework)}</span><span style="flex:1;"></span>'
        f'<span title="{esc(t.u)}" style="color:#8e8e93;font-variant-numeric:tabular-nums;white-space:nowrap;">{esc(t.ago)}</span></div>'
        '</a>'
    )


@dataclass
class Column:
    role: str
    count: int
    refs: list[dict]
    reg: list[Task]
    is_max: bool
    waits: int
    stuck_n: int
    max_n: int


Groups = list[tuple[str, list[str]]]  # [(板块名, [岗位名…])]，第一组开头是项目负责人


def board_groups(tasks: list[Task]) -> Groups:
    """“按环节”要显示的分组（B34）：只显示有卡的板块，项目负责人放在第一组开头、不重复。

    板块“有卡” = 有任何一张卡（含已完成）的当前环节属于这个板块；已完成卡写“完成”等非岗位名不算，
    只在项目负责人手上的卡也不算。一个板块都没有卡时按只有开发处理，和 B34 之前的页面逐字节一致。
    """
    roles = {t.r for t in tasks}
    used = [(name, rs) for name, rs in SECTORS if roles & set(rs)] or [SECTORS[0]]
    return [(name, ([LEAD] if i == 0 else []) + rs) for i, (name, rs) in enumerate(used)]


def build_columns(tasks: list[Task], ids: dict[str, str], roles: list[str] | None = None) -> list[Column]:
    """roles = 要显示的列（按顺序）；不给时是项目负责人 + 开发板块，和 B34 之前一样。"""
    per = []
    for role in roles or [LEAD] + SECTORS[0][1]:
        own = [t for t in tasks if t.r == role and not t.is_wait]
        waits = [t for t in tasks if t.is_wait] if role == LEAD else []
        per.append((role, own, waits, len(own) + len(waits)))
    max_n = max([0] + [p[3] for p in per])
    cols = []
    for role, own, waits, count in per:
        stuck_own = [t for t in own if t.stuck]
        refs = [
            {"n": t.n, "anchor": ids["wait"], "tag": "等你决定", "dot": "var(--orange)", "tc": "var(--org-t)", "side": "等你决定" if t.r == role else t.r}
            for t in waits
        ] + [
            {"n": t.n, "anchor": ids["stuck"], "tag": "卡住", "dot": "var(--red)", "tc": "var(--red-t)", "side": "卡住 ↑"}
            for t in stuck_own
        ]
        reg = sorted((t for t in own if not t.stuck), key=lambda t: (COLUMN_ORDER.get(t.st, 9), -t.dt.timestamp()))
        cols.append(Column(role, count, refs, reg, max_n >= 2 and count == max_n, len(waits), len(stuck_own), max_n))
    return cols


def col_head_parts(c: Column) -> dict[str, str]:
    av_bg = "var(--inv-bg)" if c.is_max else "var(--card)"
    av_fg = "var(--inv-fg)" if c.is_max else ("var(--fg2)" if c.count else "var(--fg4)")
    name_fg = "var(--fg)" if c.count else "var(--fg4)"
    num_fg = ("var(--fg)" if c.is_max else "var(--fg3)") if c.count else "var(--mute)"
    num_w = "700" if c.is_max else "400"

    def pc(n: int) -> str:
        if not c.max_n:
            return "0%"
        v = n / c.max_n * 100  # 与 JS 的数字转字符串一致
        return f"{int(v) if v == int(v) else repr(v)}%"

    avatar = (
        f'<span style="width:20px;height:20px;border-radius:50%;background:{av_bg};color:{av_fg};box-shadow:0 0 0 .5px var(--ring15);font-size:10px;font-weight:600;display:flex;align-items:center;justify-content:center;flex:none;">{esc(ROLE_INITIAL[c.role])}</span>'
    )
    num = f'<span style="color:{num_fg};font-variant-numeric:tabular-nums;font-weight:{num_w};">{c.count}</span>'
    bar_inner = (
        f'<span style="width:{pc(c.waits)};background:var(--orange);"></span>'
        f'<span style="width:{pc(c.stuck_n)};background:var(--red);"></span>'
        f'<span style="width:{pc(c.count - c.waits - c.stuck_n)};background:var(--other);"></span>'
    )
    note = f'<span style="font-size:11px;color:var(--org-t);"><span>含等你决定 {c.waits}（停在各环节）</span></span>' if c.waits else ""
    return {"avatar": avatar, "name_fg": name_fg, "num": num, "bar": bar_inner, "note": note}


def more_button(n: int, style: str, cls: str = "") -> str:
    return (
        f'<button type="button" class="tb{(" " + cls) if cls else ""}" data-act="more" style="{style}">'
        f'<span class="lb-more">还有 {n} 张 ›</span><span class="lb-less">收起</span></button>'
    )


def group_title(name: str) -> str:
    return f'<div style="font-size:12px;font-weight:600;color:var(--fg2);padding:0 4px;">{esc(name)}</div>'


def split_groups(cols: list[Column], groups: Groups) -> list[tuple[str, list[Column]]]:
    out, i = [], 0
    for name, roles in groups:
        out.append((name, cols[i:i + len(roles)]))
        i += len(roles)
    return out


def cols_board(parts: list[tuple[str, list[Column]]], min_h: str) -> str:
    """宽屏：每组一行网格。只有一组时不加小标题，结构和 B34 之前一样。"""
    if len(parts) == 1:
        return cols_grid(parts[0][1], min_h, ' class="only-l"')
    out = ['<div class="only-l" style="display:flex;flex-direction:column;gap:12px;">']
    for name, cols in parts:
        out.append(f'<div data-sector="{esc(name)}" style="display:flex;flex-direction:column;gap:6px;">{group_title(name)}{cols_grid(cols, min_h)}</div>')
    out.append("</div>")
    return "".join(out)


def cols_grid(cols: list[Column], min_h: str, cls: str = "") -> str:
    out = [f'<div{cls} style="display:grid;grid-template-columns:repeat({len(cols)},minmax(0,1fr));gap:8px;align-items:start;">']
    for c in cols:
        h = col_head_parts(c)
        badge = '<span style="font-size:10px;line-height:16px;font-weight:600;color:var(--inv-fg);background:var(--inv-bg);border-radius:8px;padding:0 6px;white-space:nowrap;">最多</span>' if c.is_max else ""
        out.append(
            f'<div class="fold" style="background:var(--lane);border-radius:10px;padding:6px;display:flex;flex-direction:column;gap:6px;min-width:0;min-height:{min_h};box-sizing:border-box;">'
            '<div style="padding:5px 5px 3px;display:flex;flex-direction:column;gap:6px;">'
            f'<div style="display:flex;align-items:center;gap:6px;">{h["avatar"]}'
            f'<span style="font-weight:600;color:{h["name_fg"]};white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0;">{esc(c.role)}</span>'
            f'{h["num"]}<span style="flex:1;"></span>{badge}</div>'
            f'<div style="height:3px;border-radius:2px;background:var(--track);display:flex;overflow:hidden;">{h["bar"]}</div>{h["note"]}</div>'
        )
        for r in c.refs:
            out.append(
                f'<a class="hv-ref" href="#{esc(r["anchor"])}" title="{esc(r["n"])}（{esc(r["tag"])}，见上方）" style="display:flex;align-items:center;gap:6px;padding:4px 8px;border:1px dashed var(--mute);border-radius:6px;font-size:12px;color:var(--fg2);text-decoration:none;min-width:0;">'
                f'<span style="width:6px;height:6px;border-radius:50%;flex:none;background:{r["dot"]};"></span>'
                f'<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0;flex:1;">{esc(r["n"])}</span>'
                f'<span style="flex:none;font-size:11px;color:{r["tc"]};white-space:nowrap;">{esc(r["side"])}</span></a>'
            )
        for i, t in enumerate(c.reg):
            out.append(board_card(t, "f6" if i >= 6 else ""))
        if c.count == 0:
            out.append('<div style="font-size:12px;color:var(--fg4);padding:2px 5px 4px;">无</div>')
        if len(c.reg) > 6:
            out.append(more_button(len(c.reg) - 6, "appearance:none;border:0;background:transparent;border-radius:6px;padding:5px 6px;font:inherit;font-size:12px;font-weight:500;color:var(--blue);cursor:pointer;text-align:left;"))
        out.append("</div>")
    out.append("</div>")
    return "".join(out)


def lanes_board(parts: list[tuple[str, list[Column]]]) -> str:
    """中窄屏：竖排泳道。多组时每组前加小标题（同一列竖排，不挤）；只有一组时结构和 B34 之前一样。"""
    out = ['<div class="only-ml" style="display:flex;flex-direction:column;gap:6px;">']
    btn = "align-self:flex-start;appearance:none;border:0;background:transparent;border-radius:6px;padding:4px 6px;font:inherit;font-size:12px;font-weight:500;color:var(--blue);cursor:pointer;"
    multi = len(parts) > 1
    for gi, (name, cols) in enumerate(parts):
        if multi:
            out.append(f'<div data-sector="{esc(name)}" style="padding-top:{"0" if gi == 0 else "6px"};">{group_title(name)}</div>')
        out.extend(lane(c, btn) for c in cols)
    out.append("</div>")
    return "".join(out)


def lane(c: Column, btn: str) -> str:
    out = []
    h = col_head_parts(c)
    badge = '<span style="font-size:10px;line-height:16px;font-weight:600;color:var(--inv-fg);background:var(--inv-bg);border-radius:8px;padding:0 6px;">最多</span>' if c.is_max else ""
    out.append(
        '<div class="fold r-lane" style="display:grid;gap:10px 12px;background:var(--lane);border-radius:10px;padding:10px;align-items:start;">'
        '<div style="display:flex;flex-direction:column;gap:6px;padding:2px 2px 0;">'
        f'<div style="display:flex;align-items:center;gap:6px;">{h["avatar"]}<span style="font-weight:600;color:{h["name_fg"]};">{esc(c.role)}</span>{h["num"]}{badge}</div>'
        f'<div style="height:3px;border-radius:2px;background:var(--track);display:flex;overflow:hidden;max-width:200px;">{h["bar"]}</div>{h["note"]}</div>'
        '<div style="display:flex;flex-direction:column;gap:8px;min-width:0;">'
    )
    if c.refs:
        out.append('<div style="display:flex;flex-wrap:wrap;gap:6px;">')
        for r in c.refs:
            out.append(
                f'<a class="hv-ref" href="#{esc(r["anchor"])}" title="{esc(r["n"])}（{esc(r["tag"])}，见上方）" style="display:flex;align-items:center;gap:6px;max-width:260px;padding:3px 8px;border:1px dashed var(--mute);border-radius:6px;font-size:12px;color:var(--fg2);text-decoration:none;">'
                f'<span style="width:6px;height:6px;border-radius:50%;flex:none;background:{r["dot"]};"></span>'
                f'<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0;">{esc(r["n"])}</span>'
                f'<span style="flex:none;font-size:11px;color:{r["tc"]};">{esc(r["side"])}</span></a>'
            )
        out.append("</div>")
    if c.reg:
        out.append('<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:8px;">')
        for i, t in enumerate(c.reg):
            cls = " ".join(x for x in ("f6" if i >= 6 else "", "f8" if i >= 8 else "") if x)
            out.append(board_card(t, cls))
        out.append("</div>")
    if c.count == 0:
        out.append('<div style="font-size:12px;color:var(--fg4);padding-top:2px;">无</div>')
    if len(c.reg) > 6:
        out.append(more_button(len(c.reg) - 6, btn, "only-s"))
    if len(c.reg) > 8:
        out.append(more_button(len(c.reg) - 8, btn, "only-m"))
    out.append("</div></div>")
    return "".join(out)


def one_board(tasks: list[Task], ids: dict[str, str], min_h: str, groups: Groups, title: str = "", pi: str = "", sub: str = "", first: bool = True) -> str:
    # “最多”按所有显示的列一起比
    parts = split_groups(build_columns(tasks, ids, [r for _, rs in groups for r in rs]), groups)
    head = ""
    if title:
        head = (
            f'<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:6px 4px 0;border-top:{"0" if first else "1px solid var(--line)"};">'
            f'<span{pi_cls(pi)} style="width:20px;height:20px;border-radius:5px;background:var(--chip);color:var(--fg2);font-size:11px;font-weight:600;display:flex;align-items:center;justify-content:center;flex:none;">{esc(pi)}</span>'
            f'<span title="{esc(title)}" style="font-size:13px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:480px;">{esc(title)}</span>'
            f'<span style="font-size:12px;color:var(--fg3);">{esc(sub)}</span></div>'
        )
    return f'<div style="display:flex;flex-direction:column;gap:10px;">{head}{cols_board(parts, min_h)}{lanes_board(parts)}</div>'


def stat_cell(label: str, n: int, href: str, kind: str) -> str:
    if kind == "wait" and n:
        bg, sh, dot, lc, fg = "var(--ask-bg)", "0 0 0 1px var(--wait-bd)", "var(--orange)", "var(--org-h)", "var(--org-t)"
    elif kind == "stuck" and n:
        bg, sh, dot, lc, fg = "var(--red-bg)", "0 0 0 1px var(--red-bd)", "var(--red)", "var(--red-h)", "var(--red-t)"
    elif kind in ("wait", "stuck"):
        bg, sh, dot, lc, fg = "var(--card)", PANEL_SHADOW, "var(--off)", "var(--fg3)", "var(--mute)"
    else:
        dot = "var(--blue)" if kind == "open" else "var(--green)"
        bg, sh, lc, fg = "var(--card)", PANEL_SHADOW, "var(--fg3)", ("var(--fg)" if n else "var(--mute)")
    return (
        f'<a class="hv-stat" href="{esc(href)}" style="display:flex;flex-direction:column;gap:6px;padding:12px 16px;border-radius:12px;background:{bg};box-shadow:{sh};text-decoration:none;min-width:0;">'
        f'<span style="display:flex;align-items:center;gap:6px;font-size:12px;font-weight:500;color:{lc};"><span style="width:8px;height:8px;border-radius:50%;background:{dot};"></span>{esc(label)}</span>'
        f'<span style="font-size:28px;line-height:1.1;font-weight:600;letter-spacing:-.01em;font-variant-numeric:tabular-nums;color:{fg};">{n}</span></a>'
    )


@dataclass
class Problem:
    path: Path
    msg: str
    project: str  # 归属的项目名（用于项目筛选），空 = 只在“全部”下显示
    href: str = ""


@dataclass
class Missing:
    name: str
    path: str


def render_variant(key: str, sel: str | None, all_tasks: list[Task], projects: list[str], initials: dict[str, str],
                   problems: list[Problem], missing: list[Missing], config_names: list[str], now: datetime,
                   groups: Groups) -> tuple[str, str]:
    """渲染一个项目筛选值（sel=None 表示全部）下的整页内容；返回 (main HTML, 筛选栏里的问题链接)。"""
    ids = {k: f"{key}-{k}" for k in ("wait", "stuck", "done", "err")}
    tasks = all_tasks if sel is None else [t for t in all_tasks if t.p == sel]
    open_ = [t for t in tasks if not t.done]
    waiting = sorted((t for t in open_ if t.is_wait), key=lambda t: t.dt)
    stuck = sorted((t for t in open_ if t.stuck and not t.is_wait), key=lambda t: -(t.rw * 2 + t.days))
    done_all = sorted((t for t in tasks if t.done), key=lambda t: t.dt, reverse=True)
    errs = problems if sel is None else [e for e in problems if e.project == sel]
    problem_n = len(errs) + len(missing)
    is_empty = not all_tasks
    W, Sn = len(waiting), len(stuck)
    out = [f'<main class="pv r-main" data-p="{key}" style="display:flex;flex-direction:column;gap:24px;">']

    out.append('<div class="r-stats" style="display:grid;gap:12px;">')
    out.append(stat_cell("等你决定", W, "#" + ids["wait"], "wait"))
    out.append(stat_cell("卡住", Sn, "#" + ids["stuck"], "stuck"))
    out.append(stat_cell("未完成", len(open_), "#", "open"))
    out.append(stat_cell("已完成", len(done_all), "#" + ids["done"], "done"))
    out.append("</div>")

    if is_empty:
        out.append(
            f'<div style="background:var(--card);border-radius:12px;box-shadow:{PANEL_SHADOW};padding:56px 24px;display:flex;flex-direction:column;align-items:center;gap:6px;text-align:center;">'
            '<span style="width:36px;height:36px;border-radius:50%;border:2px dashed var(--mute);"></span>'
            '<div style="font-size:15px;font-weight:600;margin-top:8px;">还没有读到任何任务</div>'
            f'<div style="font-size:12px;color:var(--fg3);max-width:420px;text-wrap:pretty;">在 {esc("、".join(config_names))} 的任务文件夹里放入 状态.md，然后重新运行脚本。</div></div>'
        )
    elif not (W + Sn):
        out.append(
            f'<div style="background:var(--card);border-radius:10px;box-shadow:{PANEL_SHADOW};padding:12px 14px;display:flex;align-items:center;gap:10px;color:var(--fg2);">'
            '<span style="width:16px;height:16px;border-radius:50%;background:var(--green);color:#ffffff;font-size:10px;font-weight:700;display:flex;align-items:center;justify-content:center;flex:none;">✓</span>没有等你拍板或卡住的任务。</div>'
        )
    if W + Sn:
        panel = f'<div style="background:var(--card);border-radius:10px;box-shadow:{PANEL_SHADOW};overflow:hidden;">'
        out.append('<div class="r-attn" style="display:grid;gap:20px;align-items:start;">')
        out.append(f'<section id="{ids["wait"]}" style="display:flex;flex-direction:column;gap:8px;min-width:0;">')
        out.append(section_head(
            '<span style="width:16px;height:16px;border-radius:50%;background:var(--orange);color:#ffffff;font-size:11px;font-weight:700;display:flex;align-items:center;justify-content:center;flex:none;">!</span>',
            "等你决定", "var(--org-h)", W, "var(--org-t)", "停在你这里，拍板后才能往下走"))
        out.append(panel)
        if not W:
            out.append('<div style="padding:11px 14px;color:var(--fg4);">没有等你拍板的事。</div>')
        out.extend(wait_row(t, i) for i, t in enumerate(waiting))
        out.append("</div></section>")
        out.append(f'<section id="{ids["stuck"]}" style="display:flex;flex-direction:column;gap:8px;min-width:0;">')
        out.append(section_head(
            '<span style="width:16px;height:16px;border-radius:4px;background:var(--red);color:#ffffff;font-size:11px;font-weight:700;display:flex;align-items:center;justify-content:center;flex:none;">!</span>',
            "卡住", "var(--red-h)", Sn, "var(--red-t)", "返工太多或太久没动"))
        out.append(panel)
        if not Sn:
            out.append('<div style="padding:11px 14px;color:var(--fg4);">没有卡住的任务。</div>')
        out.extend(stuck_row(t, i) for i, t in enumerate(stuck))
        out.append("</div></section></div>")

    if not is_empty:
        # 按环节
        legend = (
            '<span style="display:flex;gap:12px;font-size:11px;color:var(--fg3);">'
            '<span style="display:flex;align-items:center;gap:4px;"><span style="width:10px;height:3px;border-radius:2px;background:var(--orange);"></span>等你决定</span>'
            '<span style="display:flex;align-items:center;gap:4px;"><span style="width:10px;height:3px;border-radius:2px;background:var(--red);"></span>卡住</span>'
            '<span style="display:flex;align-items:center;gap:4px;"><span style="width:10px;height:3px;border-radius:2px;background:var(--other);"></span>其他</span></span>'
        )
        out.append('<section style="display:flex;flex-direction:column;gap:12px;">')
        out.append(
            '<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:0 4px;"><span style="font-size:15px;font-weight:600;">按环节</span>'
            '<span class="v-mixed" style="font-size:12px;color:var(--fg3);">列头数字 = 该员工手上的未完成任务；等你决定计入项目负责人</span>'
            '<span class="v-project" style="font-size:12px;color:var(--fg3);">每个项目一块看板，列头数字 = 该员工手上的未完成任务</span>'
            f'<span style="flex:1;"></span>{legend}</div>'
        )
        if not open_:
            out.append(f'<div style="background:var(--lane);border-radius:10px;padding:14px;color:var(--fg3);">当前没有未完成的任务，{sum(len(rs) for _, rs in groups)} 位员工手上都是空的。</div>')
        else:
            out.append(f'<div class="v-mixed" style="display:contents;">{one_board(open_, ids, "120px", groups)}</div>')
            boards = []
            names = [p for p in projects if (sel is None or p == sel) and any(t.p == p for t in open_)]
            for i, name in enumerate(names):
                lst = [t for t in open_ if t.p == name]
                w = sum(t.is_wait for t in lst)
                s = sum(t.stuck and not t.is_wait for t in lst)
                sub = f"未完成 {len(lst)}" + (f" · 等你决定 {w}" if w else "") + (f" · 卡住 {s}" if s else "")
                boards.append(one_board(lst, ids, "64px", groups, name, initials.get(name, initial(name)), sub, i == 0))
            out.append(f'<div class="v-project" style="display:contents;">{"".join(boards)}</div>')
        out.append("</section>")

        # 已完成
        today = now.strftime("%Y-%m-%d")
        ranges = {
            "10": done_all[:10],
            "7d": [t for t in done_all if t.days < 7],
            "today": [t for t in done_all if t.u[:10] == today],
        }
        notes = {
            "10": f"显示最近 10 条，共 {len(done_all)} 条" if len(done_all) > 10 else "按完成时间倒序",
            "7d": f"最近 7 天 {len(ranges['7d'])} 条",
            "today": f"今天 {len(ranges['today'])} 条",
        }
        empty_text = {"10": "还没有已完成的任务。", "7d": "最近 7 天没有完成的任务。", "today": "今天还没有完成的任务。"}
        seg = "".join(
            f'<button type="button" class="seg" data-set="range" data-k="{k}" style="{SEG_BTN}padding:0 10px;cursor:pointer;">{label}</button>'
            for k, label in (("10", "最近 10 条"), ("7d", "最近 7 天"), ("today", "今天"))
        )
        note_html = "".join(f'<span class="rg" data-r="{k}">{esc(v)}</span>' for k, v in notes.items())
        tail = f'<div style="{SEG_TRACK}">{seg}</div>'
        out.append(f'<section id="{ids["done"]}" style="display:flex;flex-direction:column;gap:8px;">')
        out.append(section_head(
            '<span style="width:16px;height:16px;border-radius:50%;background:var(--green);color:#ffffff;font-size:10px;font-weight:700;display:flex;align-items:center;justify-content:center;">✓</span>',
            "已完成", "", len(done_all), "var(--fg3)", note_html,
            f'<span style="flex:1;"></span>{tail}'))
        out.append(f'<div style="background:var(--card);border-radius:10px;box-shadow:{PANEL_SHADOW};overflow:hidden;">')
        for k, items in ranges.items():
            out.append(f'<div class="rg" data-r="{k}" style="display:contents;">')
            if not items:
                out.append(f'<div style="padding:11px 14px;color:var(--fg4);">{empty_text[k]}</div>')
            for i, t in enumerate(items):
                mid = f"{t.s}档" + (f" · 返工 {t.rw} 次" if t.rw > 0 else "")
                out.append(
                    f'<a class="hv-row r-done" href="{esc(t.href)}" title="{esc(t.path)}" style="display:grid;column-gap:10px;align-items:center;padding:8px 14px;border-top:{SEP if i else "0"};text-decoration:none;color:var(--fg3);font-size:12px;">'
                    '<span style="width:14px;height:14px;border-radius:50%;background:var(--green);color:#ffffff;font-size:8px;font-weight:700;display:flex;align-items:center;justify-content:center;justify-self:center;">✓</span>'
                    f'<span title="{esc(t.n)}" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--fg);font-size:13px;min-width:0;">{esc(t.n)}</span>'
                    f'<span class="d-mid" style="white-space:nowrap;">{esc(mid)}</span>'
                    f'{row_meta(t)}</a>'
                )
            out.append("</div>")
        out.append("</div></section>")

    if problem_n:
        out.append(f'<section id="{ids["err"]}" style="display:flex;flex-direction:column;gap:8px;">')
        out.append(section_head(
            '<span style="width:16px;height:16px;border-radius:4px;background:var(--red);color:#ffffff;font-size:11px;font-weight:700;display:flex;align-items:center;justify-content:center;">!</span>',
            "格式有误", "", problem_n, "var(--red-t)", "这些没有上看板，改好后重新运行脚本"))
        out.append(f'<div class="fold" style="background:var(--card);border-radius:10px;box-shadow:{PANEL_SHADOW};overflow:hidden;">')
        for m in missing:
            out.append(
                '<div class="r-err" style="display:grid;gap:4px 16px;padding:8px 14px;border-bottom:1px solid var(--sep);font-size:12px;align-items:baseline;background:var(--red-bg);">'
                '<span style="display:flex;gap:8px;align-items:baseline;min-width:0;"><span style="flex:none;font-size:11px;line-height:18px;padding:0 7px;border-radius:9px;background:var(--red);color:#ffffff;font-weight:500;">找不到路径</span>'
                f'<span title="{esc(m.path)}" style="font-family:ui-monospace,\'SF Mono\',Menlo,monospace;color:var(--fg2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">{esc(m.path)}</span></span>'
                f'<span style="color:var(--red-t);">项目「<span>{esc(m.name)}</span>」的目录不存在，检查脚本里配置的路径</span></div>'
            )
        for i, e in enumerate(errs):
            short = "…/" + "/".join(e.path.parts[-3:])
            out.append(
                f'<a class="hv-row r-err{" f5" if i >= 5 else ""}" href="{esc(e.href)}" title="{esc(e.path)}" style="display:grid;gap:4px 16px;padding:8px 14px;border-top:{SEP if i else "0"};font-size:12px;text-decoration:none;align-items:baseline;">'
                f'<span style="font-family:ui-monospace,\'SF Mono\',Menlo,monospace;color:var(--fg2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">{esc(short)}</span>'
                f'<span style="color:var(--red-t);text-wrap:pretty;">{esc(e.msg)}</span></a>'
            )
        if len(errs) > 5:
            out.append(
                '<button type="button" class="tb tb-row" data-act="more" style="display:block;width:100%;appearance:none;border:0;border-top:1px solid var(--sep);background:transparent;padding:8px 14px;font:inherit;font-size:12px;font-weight:500;color:var(--blue);cursor:pointer;text-align:left;">'
                f'<span class="lb-more">还有 {len(errs) - 5} 条 ›</span><span class="lb-less">收起</span></button>'
            )
        out.append("</div></section>")

    out.append("</main>")
    link = ""
    if problem_n:
        link = f'<a class="pv lk" data-p="{key}" href="#{ids["err"]}" style="color:var(--red-t);text-decoration:none;font-weight:500;"><span>{problem_n} 处格式有误或读取失败</span> ›</a>'
    return "".join(out), link


def name_sort_key(name: str) -> tuple[str, str]:
    """项目名的排序键（项目筛选、目录不存在的项目、空状态提示共用）。

    按名字字母顺序，不区分大小写（str.casefold）；折叠后相同的再按原文排，保证稳定。
    非 ASCII 名字（如中文）不做拼音排序，按折叠后的 Unicode 码位排。与配置里的书写顺序无关。
    """
    return (name.casefold(), name)


def project_list(config: dict, good: list[Card], missing_names: set[str]) -> list[str]:
    """项目筛选里的项目（不含“全部”，它由调用方固定放第一）。

    收哪些名字：目录里读到状态卡就用卡上的「项目」，一张都没有就用配置里的项目名；目录不存在的配置项不收；
    卡上写了配置里没有的项目名也收。
    顺序：见 name_sort_key。
    """
    names: list[str] = []
    for project in config.get("projects", []):
        cfg_name = project.get("name", project.get("path", ""))
        if cfg_name in missing_names:
            continue
        values = [c.fields["项目"] for c in good if c.source == cfg_name]
        if not values:
            values = [cfg_name]
        elif cfg_name in values:
            values = [cfg_name] + values
        for v in values:
            if v not in names:
                names.append(v)
    for c in good:
        if c.fields["项目"] not in names:
            names.append(c.fields["项目"])
    return sorted(names, key=name_sort_key)


def render(cards: list[Card], bad: list[Card], config: dict, now: datetime, missing: list[Missing], *,
           link: Callable[[Path], str] = file_href, stamp: str | None = None, extra_script: str = "",
           extra_css: str = "") -> str:
    """生成整页 HTML。默认参数就是静态模式（B26 起颜色改成主题变量，结构与 B01 一致）。

    服务模式（serve.py）传入：link = 状态卡链接，stamp = 顶部那行小字，extra_script = 追加在页尾的脚本，
    extra_css = 追加在样式表末尾的规则（详情面板）。
    """
    if stamp is None:
        stamp = f"生成于 {now.strftime(TIME_FORMAT)} · 只读 · 重新运行脚本刷新"
    stale_days = int(config.get("stale_days", 3))
    config_names = sorted((p.get("name", p.get("path", "")) for p in config.get("projects", [])), key=name_sort_key)
    # scan 已排过；这里再排一次，直接传列表调用 render 的（测试等）也是同一顺序
    missing = sorted(missing, key=lambda m: name_sort_key(m.name))
    projects = project_list(config, cards, {m.name for m in missing})
    initials = project_initials(projects)
    tasks = [make_task(c, now, stale_days, initials, link) for c in cards]
    groups = board_groups(tasks)  # 按所有项目的卡定一次，筛选项目时分组不变
    problems = []
    for c in bad:
        owner = c.fields.get("项目") or ""
        if owner not in projects:
            owner = c.source if c.source in projects else ""
        problems.append(Problem(c.path, "；".join(c.errors), owner, link(c.path)))

    keys = {"全部": "p0"}
    for i, name in enumerate(projects, 1):
        keys[name] = f"p{i}"
    mains, links = [], []
    for name, key in keys.items():
        main, link = render_variant(key, None if key == "p0" else name, tasks, projects, initials, problems, missing, config_names, now, groups)
        mains.append(main)
        links.append(link)

    # 筛选栏
    seg_proj = []
    open_all = [t for t in tasks if not t.done]
    for name, key in keys.items():
        count = len(open_all) if key == "p0" else sum(t.p == name for t in open_all)
        seg_proj.append(
            f'<button type="button" class="seg" data-set="project" data-k="{key}" style="{SEG_BTN}padding:0 10px;cursor:pointer;display:inline-flex;align-items:center;gap:6px;max-width:160px;flex:none;">'
            f'<span class="pj-n" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0;">{esc(name)}</span>'
            f'<span style="flex:none;color:#8e8e93;font-variant-numeric:tabular-nums;font-weight:400;">{count}</span></button>'
        )
    for m in missing:
        seg_proj.append(
            f'<button type="button" class="seg" disabled title="找不到路径：{esc(m.path)}" style="{SEG_BTN}padding:0 10px;cursor:not-allowed;color:var(--red-t);display:inline-flex;align-items:center;gap:6px;max-width:160px;flex:none;">'
            f'<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0;">{esc(m.name)}</span>'
            '<span style="flex:none;color:var(--red-t);font-variant-numeric:tabular-nums;font-weight:400;">⚠</span></button>'
        )
    seg_view = "".join(
        f'<button type="button" class="seg" data-set="view" data-k="{k}" style="{SEG_BTN}padding:0 12px;cursor:pointer;">{label}</button>'
        for k, label in (("mixed", "混排"), ("project", "按项目"))
    )
    header = (
        '<header style="background:var(--bg);box-shadow:inset 0 0 0 9999px var(--header);border-bottom:1px solid var(--line);">'
        f'<div class="r-h1" style="display:flex;align-items:center;gap:12px;flex-wrap:wrap;min-height:52px;box-sizing:border-box;">{LOGO}'
        '<div style="display:flex;flex-direction:column;min-width:0;"><span style="font-size:15px;line-height:1.2;"><span style="font-weight:700;">SoloCo</span> <span style="font-weight:500;color:var(--fg2);">看板</span></span>'
        f'<span style="font-size:11px;color:var(--fg3);font-variant-numeric:tabular-nums;">{esc(stamp)}</span></div>'
        '<span style="flex:1;"></span>'
        f'<div style="display:flex;align-items:center;gap:8px;"><span style="font-size:12px;color:var(--fg3);">视图</span><div style="{SEG_TRACK}">{seg_view}</div>{THEME_BUTTON}</div></div>'
        '<div class="r-h2" style="display:flex;align-items:center;gap:10px 16px;flex-wrap:wrap;">'
        '<div class="pj" style="display:flex;align-items:center;gap:8px;flex:1 1 0;"><span style="font-size:12px;color:var(--fg3);flex:none;">项目</span>'
        '<div class="pj-track" style="display:flex;align-items:center;padding:2px;border-radius:7px;background:var(--seg-track);gap:2px;min-width:0;max-width:100%;">'
        f'{seg_proj[0]}{PJ_ARROW_L}<div class="pj-sc">{"".join(seg_proj[1:])}</div>{PJ_ARROW_R}</div></div>'
        f'<div style="font-size:11px;color:var(--fg3);display:flex;gap:8px;flex-wrap:wrap;"><span>卡住 = 未完成，且返工 ≥ 2 次或超过 {stale_days} 天没更新</span>{"".join(links)}</div>'
        '</div></header>'
    )

    pv_rules = "".join(f'body[data-project="{k}"] .pv:not([data-p="{k}"])' + "{display:none!important}" for k in keys.values())
    sel_rules = ",".join(
        [f'body[data-view="{v}"] .seg[data-set="view"][data-k="{v}"]' for v in ("mixed", "project")]
        + [f'body[data-project="{k}"] .seg[data-set="project"][data-k="{k}"]' for k in keys.values()]
        + [f'body[data-range="{r}"] .seg[data-set="range"][data-k="{r}"]' for r in ("10", "7d", "today")]
    )
    css = THEME_CSS + CSS + pv_rules + sel_rules + "{background:var(--card);color:var(--fg);box-shadow:var(--sh-seg)}" + extra_css
    name_map = json.dumps({name: key for name, key in keys.items()}, ensure_ascii=True)
    name_map = name_map.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    script = SCRIPT.replace("__MAP__", name_map).replace("__KEY__", STORAGE_KEY).replace("__TK__", THEME_KEY)

    return (
        '<!DOCTYPE html>\n<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>SoloCo 看板</title>{FAVICON_LINK}<style>{css}</style><script>{THEME_HEAD_SCRIPT.replace("__TK__", THEME_KEY)}</script></head>'
        '<body data-view="mixed" data-project="p0" data-range="10">'
        f'<script>{script}</script>'
        "<div style=\"width:100%;background:var(--bg);color:var(--fg);font:13px/1.45 -apple-system,BlinkMacSystemFont,'SF Pro Text','PingFang SC','Helvetica Neue',sans-serif;-webkit-font-smoothing:antialiased;\">"
        f'{header}{"".join(mains)}</div>{f"<script>{extra_script}</script>" if extra_script else ""}</body></html>\n'
    )


# 断点与设计说明 2.3 一致：S < 900 ≤ M < 1180 ≤ L < 1600 ≤ XL；这里先写 S 的值，再按宽度覆盖。
CSS = """
html{background:var(--bg)}body{margin:0}
.r-h1{padding:8px 16px}.r-h2{padding:0 16px 10px}.r-main{padding:20px 16px 32px}
.r-stats{grid-template-columns:repeat(2,minmax(0,1fr))}.r-attn{grid-template-columns:minmax(0,1fr)}
.r-wrow,.r-srow{grid-template-columns:16px minmax(0,1fr)}
.r-meta,.r-mcol{grid-column:2}.r-meta{justify-content:flex-start}
.r-lane{grid-template-columns:minmax(0,1fr)}
.r-done{grid-template-columns:16px minmax(0,1fr) auto}.r-done .r-meta{grid-column:auto}.r-err{grid-template-columns:minmax(0,1fr)}
@media (max-width:899.98px){.only-m{display:none!important}.fold:not(.ex) .f6{display:none!important}.r-done .d-pname,.r-done .d-role,.d-mid{display:none!important}}
@media (min-width:900px){
.r-h1{padding:8px 20px}.r-h2{padding:0 20px 10px}.r-main{padding:20px 20px 32px}
.r-h1{height:52px}header{position:sticky;top:-44px;z-index:10}
.r-stats{grid-template-columns:repeat(4,minmax(0,1fr))}
.r-wrow{grid-template-columns:16px minmax(0,1fr) 330px}.r-srow{grid-template-columns:16px minmax(0,1fr) 130px 330px}
.r-meta,.r-mcol{grid-column:auto}.r-meta{justify-content:flex-end}.r-pb{width:140px;flex:none}
.r-lane{grid-template-columns:132px minmax(0,1fr)}
.r-done{grid-template-columns:16px minmax(0,1fr) 130px 330px}.r-err{grid-template-columns:minmax(0,1.3fr) minmax(0,1fr)}
.only-s{display:none!important}.r-lane.fold:not(.ex) .f8{display:none!important}
}
@media (max-width:1179.98px){.only-l{display:none!important}}
@media (min-width:1180px){.only-ml{display:none!important}.fold:not(.ex) .f6{display:none!important}}
@media (min-width:1600px){
.r-h1{padding:8px 28px}.r-h2{padding:0 28px 10px}.r-main{padding:20px 28px 32px}
.r-attn{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}
}
.fold:not(.ex) .f5{display:none!important}
.lb-less,.ex .lb-more{display:none}.ex .lb-less{display:inline}
body[data-view="mixed"] .v-project,body[data-view="project"] .v-mixed{display:none!important}
body[data-range="10"] .rg:not([data-r="10"]),body[data-range="7d"] .rg:not([data-r="7d"]),body[data-range="today"] .rg:not([data-r="today"]){display:none!important}
.seg{background:transparent;color:var(--fg2);box-shadow:none}
.seg:not(:disabled):hover{background:var(--press1)}.seg:not(:disabled):active{background:var(--press2)}
.seg:focus-visible,.tb:focus-visible,.thm:focus-visible,a:focus-visible{outline:none;box-shadow:0 0 0 3px var(--focus)!important}
.tb:hover{background:var(--blue-a)!important}.tb:active{color:var(--blue-t)!important}.tb-row:hover{background:var(--hover)!important}
.hv-row:hover{background:var(--hover)!important}.hv-card:hover{box-shadow:var(--sh-hover)!important}
.hv-stat:hover{filter:var(--stat-hover)}.hv-ref:hover{background:var(--bg)}.lk:hover{text-decoration:underline!important}
.thm:hover{background:var(--seg-track)!important}.thm:active{background:var(--press2)!important}
.pi2{width:auto!important;min-width:14px;padding:0 2px;box-sizing:border-box}
section[tabindex="-1"]:focus{outline:none}
.pj{min-width:100%}@media (min-width:900px){.pj{min-width:320px}}
.pj-sc{display:flex;gap:2px;min-width:0;overflow-x:auto;overflow-y:hidden;scrollbar-width:none;overscroll-behavior-x:contain;padding:3px;margin:-3px}
.pj-sc::-webkit-scrollbar{display:none}
@media (prefers-reduced-motion:no-preference){.pj-sc{scroll-behavior:smooth}}
.pj-sc.fl{-webkit-mask-image:linear-gradient(90deg,transparent 3px,black 27px);mask-image:linear-gradient(90deg,transparent 3px,black 27px)}
.pj-sc.fr{-webkit-mask-image:linear-gradient(270deg,transparent 3px,black 27px);mask-image:linear-gradient(270deg,transparent 3px,black 27px)}
.pj-sc.fl.fr{-webkit-mask-image:linear-gradient(90deg,transparent 3px,black 27px,black calc(100% - 27px),transparent calc(100% - 3px));mask-image:linear-gradient(90deg,transparent 3px,black 27px,black calc(100% - 27px),transparent calc(100% - 3px))}
.pj-arr{display:none;appearance:none;border:0;background:transparent;width:22px;height:22px;border-radius:5px;padding:0;flex:none;align-items:center;justify-content:center;color:var(--fg2);cursor:pointer}
.pj-track.ov .pj-arr{display:flex}
.pj-arr:hover{background:var(--press1)}.pj-arr:active{background:var(--press2)}
.pj-arr[aria-disabled="true"]{color:var(--fg4);cursor:default;background:transparent!important}
.pj-arr:focus-visible{outline:none;box-shadow:0 0 0 3px var(--focus)}
.pj-tip{position:fixed;z-index:20;max-width:320px;padding:4px 8px;border-radius:6px;background:var(--inv-bg);color:var(--inv-fg);font-size:12px;line-height:1.4;pointer-events:none;overflow-wrap:anywhere;box-shadow:var(--sh-seg)}
"""

# 深浅两套颜色（B26）。暗色值照抄 BoardDark 稿；稿里没有的（详情面板、按下、焦点环、遮罩等）按同一规律推，见开发说明。
# 页面上所有颜色都写 var(--名字)；标签页图标（FAVICON_SVG）和彩色图标上的白字不随主题变。
THEME_LIGHT = {
    "bg": "#f5f5f7", "fg": "#1d1d1f", "fg2": "#3a3a3c", "fg3": "#6e6e73", "fg4": "#aeaeb2",
    "mute": "#c7c7cc", "off": "#d1d1d6", "other": "#636366", "card": "#ffffff",
    "inv-bg": "#1d1d1f", "inv-fg": "#ffffff", "chip": "#e5e5ea", "lane": "#ebebef", "track": "#d8d8dd",
    "sep": "#f2f2f5", "line": "#dcdce1", "hover": "#fafafc", "header": "rgba(246,246,248,.94)",
    "seg-track": "rgba(118,118,128,.12)",
    "logo-bg": "#161618", "logo-dot": "#ffffff", "logo-dim": "#5c5c60", "logo-org": "#ff9500", "logo-ring": "rgba(255,255,255,0)",
    "orange": "#ff9500", "red": "#ff3b30", "green": "#28cd41", "blue": "#007aff", "blue-t": "#0062cc",
    "blue-a": "rgba(0,122,255,.08)", "focus": "rgba(0,122,255,.35)",
    "red-t": "#d70015", "red-h": "#b0000f", "org-t": "#c45a00", "org-h": "#a14a00",
    "ask-fg": "#5c3200", "ask-bg": "#fff5e6", "red-bg": "#fff0ef", "wait-bd": "#ffd8a8", "red-bd": "#ffc9c5",
    "sh-panel": "0 0 0 .5px rgba(0,0,0,.08),0 1px 3px rgba(0,0,0,.05)",
    "sh-card": "0 0 0 .5px rgba(0,0,0,.10),0 1px 2px rgba(0,0,0,.06)",
    "sh-hover": "0 0 0 .5px rgba(0,0,0,.16),0 4px 12px rgba(0,0,0,.10)",
    "sh-seg": "0 1px 2px rgba(0,0,0,.12),0 0 0 .5px rgba(0,0,0,.06)",
    "ring20": "rgba(0,0,0,.2)", "ring15": "rgba(0,0,0,.15)", "ring08": "rgba(0,0,0,.08)",
    "press1": "rgba(0,0,0,.05)", "press2": "rgba(0,0,0,.09)", "scrim": "rgba(0,0,0,.09)",
    "stat-hover": "brightness(.98)",
}
THEME_DARK = {
    "bg": "#1c1c1e", "fg": "#f5f5f7", "fg2": "#d1d1d6", "fg3": "#98989d", "fg4": "#636366",
    "mute": "#545458", "off": "#48484a", "other": "#aeaeb2", "card": "#2c2c2e",
    "inv-bg": "#f5f5f7", "inv-fg": "#1c1c1e", "chip": "#3a3a3c", "lane": "#242426", "track": "#3a3a3c",
    "sep": "#38383a", "line": "#3a3a3c", "hover": "#323235", "header": "rgba(36,36,38,.94)",
    "seg-track": "rgba(118,118,128,.24)",
    "logo-bg": "#161618", "logo-dot": "#ffffff", "logo-dim": "#5c5c60", "logo-org": "#ff9500", "logo-ring": "rgba(255,255,255,.22)",
    "orange": "#ff9f0a", "red": "#ff453a", "green": "#32d74b", "blue": "#0a84ff", "blue-t": "#409cff",
    "blue-a": "rgba(10,132,255,.16)", "focus": "rgba(10,132,255,.5)",
    "red-t": "#ff6961", "red-h": "#ff6961", "org-t": "#ffb340", "org-h": "#ffb340",
    "ask-fg": "#ffd9a0", "ask-bg": "#3a2a12", "red-bg": "#3a1f1e", "wait-bd": "#6b4a1a", "red-bd": "#6b2a27",
    "sh-panel": "0 0 0 .5px rgba(255,255,255,.08),0 1px 3px rgba(0,0,0,.3)",
    "sh-card": "0 0 0 .5px rgba(255,255,255,.10),0 1px 2px rgba(0,0,0,.3)",
    "sh-hover": "0 0 0 .5px rgba(255,255,255,.16),0 4px 12px rgba(0,0,0,.4)",
    "sh-seg": "0 1px 2px rgba(0,0,0,.4),0 0 0 .5px rgba(255,255,255,.06)",
    "ring20": "rgba(255,255,255,.2)", "ring15": "rgba(255,255,255,.15)", "ring08": "rgba(255,255,255,.08)",
    "press1": "rgba(255,255,255,.06)", "press2": "rgba(255,255,255,.1)", "scrim": "rgba(0,0,0,.4)",
    "stat-hover": "brightness(1.12)",
}


def theme_vars(theme: dict[str, str], scheme: str) -> str:
    return f"color-scheme:{scheme};" + "".join(f"--{k}:{v};" for k, v in theme.items())


# 默认浅色，不看系统设置；只有 <html data-theme="dark">（手动选了深色）才用深色（B27）。
THEME_CSS = (
    ":root{" + theme_vars(THEME_LIGHT, "light") + "}"
    ':root[data-theme="dark"]{' + theme_vars(THEME_DARK, "dark") + "}"
)

# 放在 <head> 里、样式表之后：页面画出来之前就定好主题，刷新（含服务模式 30 秒自动重载）不闪。
THEME_HEAD_SCRIPT = (
    "(function(){try{var t=localStorage.getItem('__TK__');"
    "if(t==='light'||t==='dark')document.documentElement.setAttribute('data-theme',t);}catch(e){}})();"
)

# 切换按钮：图形照官网稿（Site.dc.html）右上角的半圆图标。点一下换成和当前相反的主题并记住。
THEME_BUTTON = (
    '<button type="button" class="thm" data-act="theme" aria-label="切换深色 / 浅色" title="切换深色 / 浅色" '
    'style="appearance:none;border:0;background:transparent;width:36px;height:36px;border-radius:999px;cursor:pointer;'
    'display:flex;align-items:center;justify-content:center;flex:none;color:var(--fg2);padding:0;">'
    '<span style="width:16px;height:16px;border-radius:50%;box-shadow:inset 0 0 0 1.5px currentColor;'
    'background:linear-gradient(90deg,currentColor 50%,transparent 50%);"></span></button>'
)

# 只存三项选择（视图、项目、已完成范围）；读不到或值无效时用默认值。
# 页内跳转（href="#…"）：普通点击由脚本滚动并把焦点移到目标区块，不改地址栏、不加历史记录；
# “#” 和 “#top” 照浏览器原本的规矩回到页顶（“未完成”格就是 href="#"）；带修饰键的点击交给浏览器。带旧锚点打开或手动改锚点时，先滚到目标，再用 replaceState 去掉锚点。
# 宽屏（≥ 900）页头 sticky、top 为负，只留项目行固定在顶上（B46）；跳转时让出固定栏的可见高度（页头总高 + 负 top）再加 12px，
# 实时量，项目行换行变高也对；窄屏页头不是 sticky，偏移为 0。
# 项目栏（B48）：一行放不下时出 ‹ ›，一次翻一屏并对齐到按钮边；有内容的一侧渐隐；选中项和聚焦项自动滚入；名字被截断才出提示。
# 提示（B49）：鼠标悬停 0.4 秒出、移开就收，点击带来的焦点不算；只有键盘聚焦（:focus-visible）时聚焦期间一直出，鼠标从别的按钮移开后回到聚焦按钮的提示。
# 本脚本在 <body> 开头运行、页头还没生成，项目栏部分等 DOMContentLoaded 再跑。平滑滚动交给 CSS（.pj-sc 只在
# prefers-reduced-motion:no-preference 时 scroll-behavior:smooth），脚本里不用 matchMedia；瞬间跳时临时改成 auto。
SCRIPT = """(function(){var b=document.body,K='__KEY__',M=__MAP__,N={};for(var k in M)N[M[k]]=k;
try{var s=JSON.parse(localStorage.getItem(K)||'{}')||{};if(s.view==='mixed'||s.view==='project')b.setAttribute('data-view',s.view);
if(typeof s.project==='string'&&Object.prototype.hasOwnProperty.call(M,s.project))b.setAttribute('data-project',M[s.project]);
if(s.range==='10'||s.range==='7d'||s.range==='today')b.setAttribute('data-range',s.range);}catch(e){}
function save(){try{localStorage.setItem(K,JSON.stringify({view:b.getAttribute('data-view'),project:N[b.getAttribute('data-project')]||'全部',range:b.getAttribute('data-range')}));}catch(e){}}
document.addEventListener('click',function(e){var t=e.target.closest&&e.target.closest('button');if(!t||t.disabled)return;
var set=t.getAttribute('data-set');if(set){b.setAttribute('data-'+set,t.getAttribute('data-k'));save();return;}
if(t.getAttribute('data-act')==='more'){var f=t.closest('.fold');if(f)f.classList.toggle('ex');}
if(t.getAttribute('data-act')==='theme'){var r=document.documentElement,nx=r.getAttribute('data-theme')==='dark'?'light':'dark';r.setAttribute('data-theme',nx);try{localStorage.setItem('__TK__',nx);}catch(e){}}});
function jump(id,focus){if(!id||id==='top'){window.scrollTo(0,0);return;}var el=document.getElementById(id);if(!el)return;
var hd=document.querySelector('header'),o=0;
if(hd){var cs=getComputedStyle(hd);if(cs.position==='sticky')o=hd.offsetHeight+(parseFloat(cs.top)||0)+12;}
window.scrollTo(0,el.getBoundingClientRect().top+window.pageYOffset-o);
if(focus){if(!el.hasAttribute('tabindex'))el.setAttribute('tabindex','-1');try{el.focus({preventScroll:true});}catch(e){}}}
function hid(h){try{return decodeURIComponent(h);}catch(e){return h;}}
document.addEventListener('click',function(e){if(e.defaultPrevented||e.button!==0||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
var a=e.target.closest&&e.target.closest('a[href^="#"]');if(!a)return;e.preventDefault();jump(hid(a.getAttribute('href').slice(1)),true);});
function dropHash(){if(!location.hash)return;jump(hid(location.hash.slice(1)),false);
try{history.replaceState(history.state,'',location.pathname+location.search);}catch(e){}}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',dropHash);else dropHash();
window.addEventListener('hashchange',dropHash);
function pj(){var tr=document.querySelector('.pj-track');if(!tr)return;var sc=tr.querySelector('.pj-sc'),aL=tr.querySelector('.pj-arr[data-dir="-1"]'),aR=tr.querySelector('.pj-arr[data-dir="1"]'),F=24;
function upd(){var max=sc.scrollWidth-sc.clientWidth,x=sc.scrollLeft,ov=max>1,l=ov&&x>1,r=ov&&x<max-1;
tr.classList.toggle('ov',ov);sc.classList.toggle('fl',l);sc.classList.toggle('fr',r);aL.setAttribute('aria-disabled',l?'false':'true');aR.setAttribute('aria-disabled',r?'false':'true');}
function go(d,smooth){if(Math.abs(d)<1)return;if(smooth){sc.scrollLeft+=d;return;}sc.style.scrollBehavior='auto';sc.scrollLeft+=d;sc.style.scrollBehavior='';}
function ensure(el,smooth){if(!el||!sc.contains(el))return;var s=sc.getBoundingClientRect(),e=el.getBoundingClientRect();
if(e.left<s.left+F)go(e.left-(s.left+F),smooth);else if(e.right>s.right-F)go(Math.min(e.right-(s.right-F),e.left-(s.left+F)),smooth);}
function page(dir){var s=sc.getBoundingClientRect(),it=[].slice.call(sc.children),k,e;
if(dir>0){for(k=0;k<it.length;k++){e=it[k].getBoundingClientRect();if(e.right>s.right-F+.5&&e.left>s.left+F+1){go(e.left-(s.left+F),true);return;}}}
else{for(k=it.length-1;k>=0;k--){e=it[k].getBoundingClientRect();if(e.left<s.left+F-.5&&e.right<s.right-F-1){go(e.width>s.width-2*F?e.left-(s.left+F):e.right-(s.right-F),true);return;}}}
go(dir*(sc.clientWidth-2*F),true);}
var raf=0,ft=0;function kb(){var a=document.activeElement;if(a&&tr.contains(a)&&a.classList.contains('seg')&&a.matches(':focus-visible'))show(a);}
function later(){clearTimeout(ft);ft=setTimeout(kb,150);}
sc.addEventListener('scroll',function(){hide();later();if(!raf)raf=requestAnimationFrame(function(){raf=0;upd();});},{passive:true});
if(window.ResizeObserver)new ResizeObserver(upd).observe(sc);else window.addEventListener('resize',upd);
tr.addEventListener('click',function(e){var a=e.target.closest('.pj-arr');if(a){if(a.getAttribute('aria-disabled')!=='true')page(+a.getAttribute('data-dir'));return;}
var bt=e.target.closest('.seg');if(bt)ensure(bt,true);});
sc.addEventListener('focusin',function(e){ensure(e.target.closest('.seg'),true);});
function sel(){return sc.querySelector('.seg[data-k="'+b.getAttribute('data-project')+'"]');}
upd();ensure(sel(),false);
var tip=document.createElement('div'),tt=0;tip.className='pj-tip';tip.setAttribute('aria-hidden','true');tip.hidden=true;document.body.appendChild(tip);
function hide(){clearTimeout(tt);tip.hidden=true;}
function show(bt){var n=bt.querySelector('.pj-n');if(!n||n.scrollWidth<=n.clientWidth)return;tip.textContent=n.textContent;tip.hidden=false;
var r=bt.getBoundingClientRect(),w=tip.offsetWidth,x=Math.max(8,Math.min(r.left,document.documentElement.clientWidth-w-8));tip.style.left=x+'px';tip.style.top=(r.bottom+6)+'px';}
tr.addEventListener('mouseover',function(e){var bt=e.target.closest('.seg');if(!bt||bt.contains(e.relatedTarget))return;clearTimeout(tt);tt=setTimeout(function(){show(bt);},400);});
tr.addEventListener('mouseout',function(e){var bt=e.target.closest('.seg');if(bt&&!bt.contains(e.relatedTarget)){hide();kb();}});
tr.addEventListener('focusin',function(e){var bt=e.target.closest('.seg');hide();if(bt)later();});
tr.addEventListener('focusout',hide);document.addEventListener('keydown',function(e){if(e.key==='Escape')hide();});window.addEventListener('scroll',hide,{passive:true});}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',pj);else pj();})();"""


def read_card_safe(path: Path, source: str = "") -> Card:
    """读不了的卡（没权限、不是 UTF-8 等）记成“读取失败”，不抛异常。静态模式和服务模式都用它，一张卡坏了不影响整张看板。"""
    try:
        return read_card(path, source)
    except UnicodeDecodeError:
        reason = "不是 UTF-8 文本"
    except PermissionError:
        reason = "没有读取权限"
    except OSError as e:
        reason = e.strerror or type(e).__name__
    return Card(path, {}, [f"读取失败：{reason}"], source=source)


def scan(config: dict, config_path: Path) -> tuple[list[Card], list[Missing]]:
    """按配置扫描所有项目目录，读出全部状态卡。单张卡读失败记成“读取失败”，不抛异常（两种模式一致）。"""
    cards: list[Card] = []
    missing: list[Missing] = []
    for project in config.get("projects", []):
        name = project.get("name", project.get("path", ""))
        root = resolve(project["path"], config_path.parent)
        if not root.exists():
            missing.append(Missing(name, str(root)))
            continue
        cards.extend(read_card_safe(p, name) for p in find_cards(root))
    # 同分时的先后：按任务文件夹名（日期-编号-名称，约等于创建顺序）
    cards.sort(key=lambda c: (c.path.parent.name, str(c.path)))
    # 目录不存在的项目按名字字母顺序（筛选栏红色按钮、格式有误区、命令行输出共用这份顺序）
    missing.sort(key=lambda m: name_sort_key(m.name))
    return cards, missing


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="生成 SoloCo 进度看板 board/看板.html")
    parser.add_argument("--open", action="store_true", help="生成后用浏览器打开")
    parser.add_argument("--config", help="指定配置文件（测试用）")
    parser.add_argument("--now", help='固定当前时间，格式 "YYYY-MM-DD HH:MM"（测试用）')
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    utf8_stdio()
    args = parse_args(sys.argv[1:] if argv is None else argv)
    config_path = Path(args.config).expanduser().resolve() if args.config else default_config_path()
    config = load_config(config_path)
    if args.now:
        try:
            now = datetime.strptime(args.now, TIME_FORMAT)
        except ValueError:
            sys.exit(f"--now 格式应为 YYYY-MM-DD HH:MM，现在是「{args.now}」")
    else:
        now = datetime.now()
    cards, missing = scan(config, config_path)
    good = [c for c in cards if not c.errors]
    bad = [c for c in cards if c.errors]
    OUTPUT_PATH.write_text(render(good, bad, config, now, missing), encoding="utf-8")

    stale_days = int(config.get("stale_days", 3))
    waiting = [c for c in good if c.fields.get("状态") == "等你决定"]
    stuck = [c for c in good if c.fields.get("状态") != "等你决定" and stuck_reasons(c, now, stale_days)]
    print(f"已生成：{OUTPUT_PATH}")
    print(f"状态卡 {len(cards)} 张：正常 {len(good)}，格式有误 {len(bad)}")
    print(f"等你决定 {len(waiting)}，卡住 {len(stuck)}")
    for m in missing:
        print(f"找不到项目路径，已跳过：{m.path}")
    if args.open:
        open_in_browser(OUTPUT_PATH)


if __name__ == "__main__":
    main()

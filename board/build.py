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
import hashlib
import html
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import unicodedata
import webbrowser
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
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
# 当前环节写错 / 没写时报错后面跟的改法（B58）。例子取项目负责人和第一个板块的最后一个岗位（运维），不写死岗位名
STAGE_HINT = f"当前环节只写岗位名（例如“{LEAD}”“{SECTORS[0][1][-1]}”）"
STAGE_FIX = f"这里只写岗位名（例如“{LEAD}”“{SECTORS[0][1][-1]}”）；等你拍板的事写进“等你决定”，卡住的原因写进进展记录"


def lead_sector(timeline: list[dict], project_sectors: set[str]) -> str:
    """项目负责人卡挂在哪个板块（B53，只靠自动推断，不加状态卡字段）。按顺序：

    1. 进展记录（parse_timeline 的结果，新的在前）里从新往旧第一条新写法记录中的非项目负责人岗位：
       交接先看“交给谁”，不是负责人就用它，否则看“谁交的”；发言看发言岗位。归它所属的板块。
    2. 没有可用记录：同一项目其他卡（含已完成）的板块只有一个，就归它。
    3. 还定不了，归第一个板块（开发）。
    板块只从 SECTOR_ROLES 派生。"""
    for e in timeline:
        if e.get("kind") not in ("hand", "say"):
            continue
        for role in ((e.get("b"), e.get("a")) if e.get("kind") == "hand" else (e.get("a"),)):
            sec = sector_of(role or "")
            if sec and sec != LEAD_SECTOR:
                return sec
    known = {s for s in project_sectors if s and s != LEAD_SECTOR}
    if len(known) == 1:
        return known.pop()
    return SECTORS[0][0]


# 改名前的旧岗位名 → 现名。旧卡照常识别、按现名显示和归列，不算格式有误（B16）
LEGACY_STAGES = {"总负责人": "项目负责人"}
STATUSES = ["待开始", "进行中", "等你决定", "返工中", "已完成"]
TIERS = ["小", "中", "大"]
REQUIRED = ["项目", "任务", "档位", "当前环节", "状态", "返工次数", "等你决定", "更新时间"]
TIME_FORMAT = "%Y-%m-%d %H:%M"
STORAGE_KEY = "soloco-board"
HIDDEN_KEY = "soloco-board-hidden"  # 自己选要看哪些项目（B63）：只存被隐藏的项目名列表（JSON 数组）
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
    text: str | None = None  # 文件原文（B50：静态模式把详情嵌进页面要用）；读取失败时为 None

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


def field_cut(line: str) -> int:
    """最先出现的冒号（半角或全角都算）的位置，没有返回 -1；值里的冒号原样保留。"""
    return min((i for i in (line.find(":"), line.find("：")) if i != -1), default=-1)


def is_field_line(line: str) -> bool:
    """像不像一行「字段: 值」：冒号前是不含空白的字段名，且不是列表、标题、引用、表格这类正文行。
    只用来认缺开头 --- 的字段区（B62）；进展记录「- 12-08 15:30 岗位：内容」冒号前有空格，不会被认成字段。"""
    cut = field_cut(line)
    key = line[:cut].strip() if cut != -1 else ""
    return bool(key) and not any(ch.isspace() for ch in key) and key[0] not in "-*#>|`"


def front_matter_span(lines: list[str]) -> tuple[int, int] | None:
    """字段区在哪：返回（第一行字段的下标，收尾 --- 的下标）；认不出返回 None。
    标准写法是两行 --- 包住。少了开头那行 --- 也认（B62）：第一行就是字段行，往下连续都是字段行，直到一行 --- 收尾；
    中间夹了别的行（含空行）或没有收尾的不认。开头的空行都跳过。"""
    start = next((i for i, line in enumerate(lines) if line.strip()), None)
    if start is None:
        return None
    if lines[start].strip() == "---":
        for i in range(start + 1, len(lines)):
            if lines[i].strip() == "---":
                return start + 1, i
        return None
    for i in range(start, len(lines)):
        if lines[i].strip() == "---":
            return (start, i) if i > start else None
        if not is_field_line(lines[i]):
            return None
    return None


def parse_front_matter(text: str) -> dict[str, str] | None:
    lines = text.lstrip("\ufeff").splitlines()
    span = front_matter_span(lines)
    if span is None:
        return None
    fields: dict[str, str] = {}
    for line in lines[span[0]:span[1]]:
        cut = field_cut(line)
        if cut != -1:
            fields[line[:cut].strip()] = line[cut + 1:].strip()
    return fields


def parse_updated(value: str) -> datetime:
    """更新时间：标准写法 YYYY-MM-DD HH:MM；只写了日期（YYYY-MM-DD）按当天 00:00 算（B62）。其他写法抛 ValueError。"""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return datetime.strptime(value, "%Y-%m-%d")
    return datetime.strptime(value, TIME_FORMAT)


def read_card(path: Path, source: str = "") -> Card:
    # utf-8-sig：Windows 上记事本、PowerShell 5.1 存的 UTF-8 文件可能带 BOM，不去掉的话第一行就不是 ---
    text = path.read_text(encoding="utf-8-sig")
    if not text.strip():
        return Card(path, {}, ["文件为空"], source=source, text=text)
    fields = parse_front_matter(text)
    if fields is None:
        return Card(path, {}, ["开头缺少 --- 包住的字段区"], source=source, text=text)
    card = Card(path, fields, source=source, text=text)
    fe = card.field_errors
    missing = [key for key in REQUIRED if not fields.get(key)]
    if missing:
        card.errors.append(f"缺少字段：{'、'.join(missing)}" + (f"。{STAGE_HINT}" if "当前环节" in missing else ""))
        fe.update((key, "缺失") for key in missing)
    if fields.get("当前环节") in LEGACY_STAGES:
        fields["当前环节"] = LEGACY_STAGES[fields["当前环节"]]
    tier, stage, status = fields.get("档位"), fields.get("当前环节"), fields.get("状态")
    if tier and tier not in TIERS:
        card.errors.append(f"档位 写成了「{tier}」，应为 {' / '.join(TIERS)}")
        fe["档位"] = "不在可选范围"
    # 已完成的任务不在任何人手上，当前环节写什么（“完成”“—”等）都放行（B29）；状态写错时不放行
    if stage and stage not in STAGES and status != "已完成":
        card.errors.append(f"当前环节「{stage}」不是 {len(STAGES)} 个岗位之一。{STAGE_FIX}")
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
            card.updated = parse_updated(fields["更新时间"])
        except ValueError:
            card.errors.append(f"更新时间 格式不对：「{fields['更新时间']}」，应为 YYYY-MM-DD HH:MM")
            fe["更新时间"] = "格式不对"
    return card


WAIT_HINT = "没写要你决定什么，请让项目负责人补上"
NO_ASK = {"", "无", "暂无", "没有", "没有了", "-", "—", "/", "n/a", "none"}  # “等你决定”字段里表示“没有要决定的事”的写法


def has_ask(value: str | None) -> bool:
    """“等你决定”字段有没有实际内容：去掉首尾空白和结尾的 。.！! 后，是 NO_ASK 之一（不分大小写）就算没有。"""
    core = (value or "").strip().rstrip("。.！! \t").strip()
    return core.casefold() not in NO_ASK


def wait_info(card: Card) -> tuple[bool, str]:
    """算不算“等你决定”、问题显示什么——只在这一处判断（B59），总览、左栏、卡片、详情都用这份结果。

    未完成的卡，状态是“等你决定”或“等你决定”字段有实际内容（has_ask）都算；
    状态是“等你决定”但字段没写内容时，问题处显示固定提示 WAIT_HINT，不显示“无”。已完成的卡不算。"""
    if card.done:
        return False, ""
    ask = (card.fields.get("等你决定") or "").strip()
    has = has_ask(ask)
    if has or card.fields.get("状态") == "等你决定":
        return True, ask if has else WAIT_HINT
    return False, ""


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
    """项目方块里的字：默认取首字；首字相同的项目都改用两个字（设计确认 Q3）：
    名字有第二个词时取“首字 + 第二个词的首字”（Meadow 官网 → M官，B50 设计），否则取前两个字（Meadow → Me）。"""
    groups: dict[str, list[str]] = {}
    for name in names:
        groups.setdefault(initial(name), []).append(name)
    result = {}
    for key, members in groups.items():
        for name in members:
            words = name.split()
            if len(members) > 1 and len(words) > 1:
                result[name] = initial(name) + words[1][0]
            else:
                result[name] = initial(name, two=len(members) > 1)
    return result


# ---------------------------------------------------------------- 数据模型（B50）
# 页面改成“Python 算数据、页面脚本画三栏”：卡住、等你决定、格式有误、时间线解析都在这里算，
# 页面脚本只负责显示和局部刷新。模型以 JSON 嵌进页面（服务模式另有 GET /data 返回同一份）。

TIER_SIZE = {"小": 1, "中": 2, "大": 3}
LEAD_SECTOR = "lead"  # sector_of(项目负责人) 的返回值：岗位本身不属于任何板块；挂哪个板块由 lead_sector 按卡推断（B53）


@dataclass
class Task:
    card: Card
    p: str
    n: str
    s: str
    r: str
    st: str
    rw: int
    ask: str  # 等你决定的问题（wait_info 给出；不算等你决定时为空）
    is_wait: bool
    u: str
    dt: datetime
    mins: int
    days: int
    done: bool
    reasons: list[str]
    pi: str
    href: str  # 卡片链接：静态模式 ?card=…，服务模式 /?card=…（serve.py 给出）

    @property
    def stuck(self) -> bool:
        return bool(self.reasons)

    @property
    def reason(self) -> str:
        return " · ".join(self.reasons)

    @property
    def path(self) -> str:
        return str(self.card.path)

    @property
    def ago(self) -> str:
        return ago_text(self.mins)


def ago_text(mins: int) -> str:
    """相对时间文字（卡片和详情共用）：mins = 距更新时间的分钟数。"""
    if mins >= 1440:
        return f"{mins // 1440} 天前"
    if mins >= 60:
        return f"{mins // 60} 小时前"
    return f"{max(mins, 1)} 分钟前"


def static_link(path: Path) -> str:
    """静态模式卡片链接：同一个页面带 card 参数（Cmd / 中键新标签页打开也能直接弹出详情）。"""
    return "?card=" + quote(str(path), safe="")


def make_task(card: Card, now: datetime, stale_days: int, initials: dict[str, str],
              link: Callable[[Path], str] = static_link) -> Task:
    f = card.fields
    dt = card.updated or now
    mins = int((now - dt).total_seconds() // 60)
    is_wait, ask = wait_info(card)
    return Task(
        card=card, p=f["项目"], n=f["任务"], s=f["档位"], r=f["当前环节"], st=f["状态"], rw=card.rework,
        ask=ask, is_wait=is_wait, u=f["更新时间"], dt=dt, mins=mins, days=mins // 1440, done=card.done,
        reasons=stuck_reasons(card, now, stale_days), pi=initials.get(f["项目"], initial(f["项目"])),
        href=link(card.path),
    )


def sector_of(role: str) -> str:
    if role == LEAD:
        return LEAD_SECTOR
    for name, roles in SECTORS:
        if role in roles:
            return name
    return ""


# ---------------------------------------------------------------- 进展记录 → 接力时间线（设计第 6 节）

_ROLE_ALT = "|".join(re.escape(r) for r in sorted([*STAGES, *LEGACY_STAGES], key=len, reverse=True))
# 新写法：MM-DD HH:MM 岗位A → 岗位B：内容（交接）／ MM-DD HH:MM 岗位：内容（发言）。行首的列表符号先去掉。
TL_NEW = re.compile(rf"^(\d{{2}})-(\d{{2}})[ \t]+(\d{{2}}):(\d{{2}})[ \t]+({_ROLE_ALT})"
                    rf"(?:[ \t]*(?:→|->)[ \t]*({_ROLE_ALT}))?[ \t]*[：:][ \t]*(.*)$")
# 旧写法：(YYYY-)MM-DD( HH:MM)：内容
TL_OLD = re.compile(r"^(?:(\d{4})-)?(\d{2})-(\d{2})(?:[ \t]+(\d{2}):(\d{2}))?[ \t]*[：:][ \t]*(.*)$")
TL_MARK = re.compile(r"^\s*(?:[-*+]|\d{1,3}[.、)])[ \t]+")
TL_TONES = (("red", re.compile("返工|卡住|打回")), ("green", re.compile("验收通过|已完成")), ("orange", re.compile("等你决定")))
DAYS_IN = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def _valid_day(year: str | None, mo: str, d: str) -> bool:
    m, day = int(mo), int(d)
    if not 1 <= m <= 12 or day < 1 or (year is not None and int(year) < 1):  # 0000 年不是日期（返工 2）
        return False
    if m == 2 and year is not None:
        y = int(year)
        return day <= (29 if (y % 4 == 0 and y % 100 != 0) or y % 400 == 0 else 28)
    return day <= DAYS_IN[m - 1]


def _valid_clock(hh: str | None, mm: str | None) -> bool:
    return hh is None or (int(hh) <= 23 and int(mm) <= 59)


def _tone(text: str) -> tuple[str, str]:
    for name, rx in TL_TONES:
        if rx.search(text):
            if name == "red":
                return name, "卡住" if "卡住" in text else "返工"
            if name == "green":
                return name, "已完成" if "已完成" in text else "通过"
            return name, "等你决定"
    return "", ""


def parse_timeline(body: str, now: datetime) -> list[dict]:
    """状态卡正文 → 时间线条目，按天分组、新的日子在上（组内按文件里的顺序倒过来），每条带所在日的分组标题。

    一行一条，空行跳过，``` 行跳过。认得出的新写法记为交接（hand）或发言（say）；旧写法和其余任何行都是
    普通条目（plain），认不出时间的时间写“—”，归到“未注明时间”。不报错。正文原样返回，由页面用 textContent 显示。
    key = 行内容的摘要 + 同样内容第几次出现，追加新行时旧条目的 key 不变（刷新时只有新条目淡入）。
    """
    seen: dict[str, int] = {}
    items = []
    for raw in (body or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("```"):
            continue
        n = seen.get(line, 0)
        seen[line] = n + 1
        key = hashlib.sha1(line.encode("utf-8")).hexdigest()[:10] + f"-{n}"
        text = TL_MARK.sub("", line, count=1).strip() or line
        e = {"k": key, "kind": "plain", "md": "", "year": None, "hm": "—", "a": "", "b": "", "text": text}
        m = TL_NEW.match(text)
        if m and _valid_day(None, m[1], m[2]) and _valid_clock(m[3], m[4]):
            a, b = LEGACY_STAGES.get(m[5], m[5]), LEGACY_STAGES.get(m[6], m[6]) if m[6] else ""
            e.update(kind="hand" if b else "say", md=f"{m[1]}-{m[2]}", hm=f"{m[3]}:{m[4]}", a=a, b=b, text=m[7])
        else:
            m = TL_OLD.match(text)
            if m and _valid_day(m[1], m[2], m[3]) and _valid_clock(m[4], m[5]):
                e.update(md=f"{m[2]}-{m[3]}", year=m[1], hm=f"{m[4]}:{m[5]}" if m[4] else "—", text=m[6])
        e["tone"], e["tag"] = _tone(e["text"])
        items.append(e)
    # 分组（B50 返工 1）：有日期的按天归组，每天只出现一次，新的日子在上；认不出日期的统一放最下面的“未注明时间”组。
    # 组内保持原文相对顺序的倒序。
    # 年份（返工 2）：没写年份的先拼成今年的完整日期，比“今天 + 1 天”的完整日期晚才往前退一年（1 月初看去年 12 月的记录）。
    # 不带年份的 02-29 在平年里不存在：一直往前退到最近一个“有 2-29、又不晚于明天”的年份，不报错。
    today_d = now.date()
    tomorrow = today_d + timedelta(days=1)
    groups: dict[tuple, list[dict]] = {}
    for e in reversed(items):
        md, year = e.pop("md"), e.pop("year")
        if not md:
            key, day = (0, ""), "未注明时间"
        else:
            mo, dd = int(md[:2]), int(md[3:])
            if year:
                d = date(int(year), mo, dd)
            else:
                y = now.year
                while True:
                    if _valid_day(str(y), md[:2], md[3:]) and date(y, mo, dd) <= tomorrow:
                        break
                    y -= 1
                d = date(y, mo, dd)
            key = (1, d.isoformat())
            if d == today_d:
                day = md + " · 今天"
            elif d == today_d - timedelta(days=1):
                day = md + " · 昨天"
            elif d.year != now.year:
                day = d.isoformat()
            else:
                day = md
        e["day"] = day
        groups.setdefault(key, []).append(e)
    return [e for key in sorted(groups, reverse=True) for e in groups[key]]


def split_body(text: str) -> str:
    """状态卡正文：字段区后面的部分（字段区怎么认见 front_matter_span）。没有字段区时返回空串。"""
    lines = text.lstrip("\ufeff").splitlines()
    span = front_matter_span(lines)
    if span is None:
        return ""
    return "\n".join(lines[span[1] + 1:]).strip("\n")


def detail_data(card: Card, text: str | None, now: datetime, stale_days: int) -> dict:
    """详情要的数据（静态模式嵌进页面，服务模式 /detail 返回，两边同一个函数）。
    格式错误、卡住原因都用看板同一套规则（read_card / stuck_reasons）算。"""
    p = card.fields.get("项目") or card.source
    n = card.fields.get("任务") or card.path.parent.name
    data = {
        "p": p, "n": n, "errors": list(card.errors), "fields": {}, "fieldErr": {}, "stuck": "", "done": False, "wait": False, "ask": "",
        "ago": "", "stale": False, "body": "", "raw": "", "tl": [], "kind": "ok",
    }
    if text is None or (card.errors and card.errors[0].startswith("读取失败：")):
        data["kind"] = "readfail"
        return data
    if not card.fields and card.errors:  # 文件为空，或开头缺少字段区
        data.update(kind="raw", raw=text)
        return data
    body = split_body(text)
    data.update(fields={k: card.fields.get(k, "") for k in REQUIRED}, fieldErr=dict(card.field_errors),
                body=body, done=card.done, tl=parse_timeline(body, now))
    if card.updated:
        mins = int((now - card.updated).total_seconds() // 60)
        data["ago"] = ago_text(mins)
        data["stale"] = not card.done and (now - card.updated).days > stale_days
    data["wait"], data["ask"] = wait_info(card)
    if not card.errors:  # 字段有误时不判断卡住（看板也不把这类卡算作任务）
        data["stuck"] = " · ".join(stuck_reasons(card, now, stale_days))
    return data


@dataclass
class Problem:
    path: Path
    msg: str
    project: str  # 归属的项目名，空 = 认不出属于哪个项目
    href: str = ""


@dataclass
class Missing:
    name: str
    path: str


def name_sort_key(name: str) -> tuple[str, str]:
    """项目名的排序键（项目列表、目录不存在的项目、空状态提示共用）。

    按名字字母顺序，不区分大小写（str.casefold）；折叠后相同的再按原文排，保证稳定。
    非 ASCII 名字（如中文）不做拼音排序，按折叠后的 Unicode 码位排。与配置里的书写顺序无关。
    """
    return (name.casefold(), name)


def project_list(config: dict, good: list[Card], missing_names: set[str]) -> list[str]:
    """项目列表里的项目。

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


def short_path(path: Path) -> str:
    return "…/" + "/".join(path.parts[-3:])


def board_model(cards: list[Card], bad: list[Card], config: dict, now: datetime, missing: list[Missing], *,
                link: Callable[[Path], str] = static_link, live: bool = False, stamp: str = "", fp: str = "") -> dict:
    """页面要的全部数据。静态模式（live=False）把每张卡的详情（含解析好的时间线）一起嵌进去；
    服务模式不嵌，点卡片时由 /detail 现读。"""
    stale_days = int(config.get("stale_days", 3))
    config_names = sorted((p.get("name", p.get("path", "")) for p in config.get("projects", [])), key=name_sort_key)
    missing = sorted(missing, key=lambda m: name_sort_key(m.name))
    projects = project_list(config, cards, {m.name for m in missing})
    initials = project_initials(projects)
    proj_secs: dict[str, set[str]] = {}  # 项目 → 其他卡（非负责人，含已完成）所在的板块，给 lead_sector 第 2 步用
    for c in cards:
        proj_secs.setdefault(c.fields["项目"], set()).add(sector_of(c.fields["当前环节"]))
    tasks = []
    for c in cards:
        t = make_task(c, now, stale_days, initials, link)
        sec = sector_of(t.r)
        if sec == LEAD_SECTOR:
            sec = lead_sector(parse_timeline(split_body(c.text or ""), now), proj_secs.get(t.p, set()))
        tasks.append({
            "k": t.path, "href": t.href, "p": t.p, "n": t.n, "s": t.s, "r": t.r, "st": t.st, "rw": t.rw,
            "ask": t.ask, "u": t.u, "ago": t.ago, "days": t.days, "done": t.done,
            "wait": t.is_wait, "stuck": t.stuck, "reason": t.reason, "stale": not t.done and t.days > stale_days,
            "sec": sec,
        })
    problems = []
    for c in bad:
        owner = c.fields.get("项目") or ""
        if owner not in projects:
            owner = c.source if c.source in projects else ""
        problems.append({"k": str(c.path), "href": link(c.path), "short": short_path(c.path), "p": owner,
                         "n": c.fields.get("任务") or c.path.parent.name, "msg": "；".join(c.errors)})
    model = {
        "mode": "live" if live else "static",
        "now": now.strftime(TIME_FORMAT),
        "stamp": stamp or f"生成于 {now.strftime(TIME_FORMAT)} · 只读 · 重新运行脚本刷新",
        "fp": fp,
        "stale": stale_days,
        "lead": LEAD,
        "roles": [[LEAD, ROLE_INITIAL[LEAD], LEAD_SECTOR]] + [[r, ROLE_INITIAL[r], name] for name, rs in SECTORS for r in rs],
        "sectors": [[name, rs] for name, rs in SECTORS],
        "projects": [{"name": n, "pi": initials[n]} for n in projects],
        "missing": [{"name": m.name, "path": m.path} for m in missing],
        "cfgNames": config_names,
        "tasks": tasks,
        "problems": problems,
    }
    if not live:
        details = {}
        for c in [*cards, *bad]:
            d = detail_data(c, c.text, now, stale_days)
            d.update(full=str(c.path), rel=short_path(c.path), file=file_href(c.path))
            details[str(c.path)] = d
        model["details"] = details
    return model


def json_for_script(value: object) -> str:
    """嵌进 <script> 的 JSON：< > & 和 U+2028/2029 转义，正文里写什么都不会提前结束标签。"""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    for a, b in (("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026"), (" ", "\\u2028"), (" ", "\\u2029")):
        text = text.replace(a, b)
    return text


def render(cards: list[Card], bad: list[Card], config: dict, now: datetime, missing: list[Missing], *,
           link: Callable[[Path], str] = static_link, live: bool = False, stamp: str = "", fp: str = "") -> str:
    """生成整页 HTML。默认参数就是静态模式；服务模式（serve.py）传 live=True、link、stamp、fp。

    页面只有外壳：样式、主题脚本、数据 JSON 和页面脚本。三栏由页面脚本按数据画出来（B50）。
    """
    model = board_model(cards, bad, config, now, missing, link=link, live=live, stamp=stamp, fp=fp)
    return page_html(json_for_script(model))


def page_html(data_json: str) -> str:
    script = (PAGE_JS.replace("/*@CORE@*/", CORE_JS).replace("/*@PJ@*/", PJ_JS).replace("/*@THEME@*/", THEME_JS)
              .replace("__KEY__", STORAGE_KEY).replace("__HK__", HIDDEN_KEY).replace("__TK__", THEME_KEY).replace("__POLL__", str(POLL_MS)))
    return (
        '<!DOCTYPE html>\n<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>SoloCo 看板</title>{FAVICON_LINK}<style>{THEME_CSS}{CSS}</style>'
        f'<script>{THEME_HEAD_SCRIPT.replace("__TK__", THEME_KEY)}</script></head>'
        f'<body data-project="p0">{LOGO_SYMBOL}<div id="app" class="app"></div>'
        '<noscript><p style="padding:24px;">看板需要浏览器开启 JavaScript。</p></noscript>'
        f'<script type="application/json" id="board-data">{data_json}</script>'
        f'<script>{script}</script></body></html>\n'
    )


POLL_MS = 30000  # 服务模式：前台时每 30 秒问一次指纹


# ---------------------------------------------------------------- 图标

# 页头图标（B43 定稿方案 C）：深色圆角底、3×3 圆点、左上橙点。颜色都走主题变量（logo-*），只有描边 --logo-ring 两套不同。
# B50 起页面由脚本画，图形放成 <symbol>，三处（左栏、图标栏、窄屏页头）用 <use> 引用。
LOGO = (
    '<rect width="100" height="100" rx="22" style="fill:var(--logo-bg)"></rect>'
    '<rect x="1.5" y="1.5" width="97" height="97" rx="20.5" style="fill:none;stroke:var(--logo-ring);stroke-width:3"></rect>'
    '<circle cx="28" cy="28" r="7.5" style="fill:var(--logo-org)"></circle>'
    '<g style="fill:var(--logo-dot)"><circle cx="50" cy="28" r="7.5"></circle><circle cx="72" cy="28" r="7.5"></circle>'
    '<circle cx="28" cy="50" r="7.5"></circle><circle cx="72" cy="50" r="7.5"></circle>'
    '<circle cx="28" cy="72" r="7.5"></circle><circle cx="50" cy="72" r="7.5"></circle></g>'
    '<g style="fill:var(--logo-dim)"><circle cx="50" cy="50" r="7.5"></circle><circle cx="72" cy="72" r="7.5"></circle></g>'
)
LOGO_SYMBOL = ('<svg width="0" height="0" style="position:absolute" aria-hidden="true" focusable="false">'
               f'<symbol id="soloco-logo" viewBox="0 0 100 100">{LOGO}</symbol></svg>')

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


# ---------------------------------------------------------------- 样式（B50 分层设计稿）
# 断点：≥ 1200 两栏（左栏 248 + 中间），详情是浮在中间内容上的卡片（B54 设计第 4 版：距右上下 10px、圆角 16，
# 宽 400，1200–1359 时 360；不加遮罩，中间照常可滚可点）；900–1199 左栏收成 64 的首字栏、详情同样浮着但有遮罩；
# < 900 单栏（横向项目栏翻页，详情铺满）。详情打开时中间不变窄；卡片墙末尾留出详情宽度的空白，好把最右的卡滚到浮层左边。中间栏宽度用容器查询（总览两张清单 ≥ 960 并排、四个数字 < 640 两列）。
CSS = """
html,body{margin:0;background:var(--bg)}
body{color:var(--fg);font:13px/1.45 -apple-system,BlinkMacSystemFont,'SF Pro Text','PingFang SC','Helvetica Neue',sans-serif;-webkit-font-smoothing:antialiased}
button{font:inherit;color:inherit;margin:0}a{color:inherit;text-decoration:none}h1,h2{margin:0}
:focus{outline:none}:focus-visible{outline:2px solid var(--blue);outline-offset:-2px}
[tabindex="-1"]:focus-visible{outline:none}
.logo{display:block;flex:none}
.ell{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}
.fx{flex:1}.nw{white-space:nowrap}.tn{font-variant-numeric:tabular-nums}
.app{position:relative;height:100vh;height:100dvh;display:grid;grid-template-columns:248px minmax(0,1fr);grid-template-rows:minmax(0,1fr);overflow:hidden;background:var(--bg);overflow-wrap:anywhere}
.side{min-height:0;background:var(--side);border-right:1px solid var(--line);display:flex;flex-direction:column}
.brand{flex:none;display:flex;align-items:center;gap:10px;height:52px;padding:0 16px;font-size:15px}
.brand b{font-weight:700}.brand span{font-weight:500;color:var(--fg2)}
.vnav{flex:none;display:flex;flex-direction:column;gap:2px;padding:4px 8px 14px}
.vbtn{appearance:none;border:0;background:transparent;cursor:pointer;display:flex;align-items:center;gap:6px;height:32px;padding:0 10px;border-radius:8px;font-size:13px;font-weight:500;text-align:left}
.vbtn:hover,.vbtn.on{background:var(--sel)}.vbtn.on{font-weight:600}.vbtn .lb{flex:1}
.pill{min-width:18px;height:18px;padding:0 6px;box-sizing:border-box;border-radius:9px;font-size:11px;font-weight:600;display:inline-flex;align-items:center;justify-content:center;font-variant-numeric:tabular-nums;flex:none}
.pill.sm{min-width:16px;height:16px;padding:0 5px;border-radius:8px;font-size:10px}
.pill.w{background:var(--ask-bg);color:var(--ask-ink)}.pill.s{background:var(--red-bg);color:var(--red-ink)}
.c3{color:var(--fg3);font-variant-numeric:tabular-nums}
.plh{flex:none;display:flex;align-items:center;gap:6px;padding:0 18px 6px;font-size:11px;font-weight:600;color:var(--fg3)}
.plb{appearance:none;border:0;background:transparent;cursor:pointer;height:20px;padding:0 6px;margin:-4px -6px -4px 0;border-radius:6px;font-size:11px;font-weight:500;color:var(--fg3)}
.plb:hover,.plb.on{background:var(--sel);color:var(--fg)}
/* B63：项目列表按内容高度排，放不下才滚；“已隐藏 N 个”紧跟在列表后面、不跟着滚，下面的空白归 .phw */
.plist{flex:0 1 auto;min-height:0;overflow:auto;padding:0 8px 4px;display:flex;flex-direction:column;gap:1px}
.phw{flex:1 0 auto;display:flex;flex-direction:column;padding:0 8px 8px}
.phid{appearance:none;border:0;background:transparent;cursor:pointer;flex:none;display:flex;align-items:center;gap:7px;height:30px;padding:0 10px 0 24px;border-radius:8px;font-size:12px;font-weight:500;color:var(--fg3);text-align:left}
.phid:hover,.phid.on{background:var(--sel);color:var(--fg)}
/* 入口上“隐藏的项目里有 N 件等你决定”的提示：宽左栏和窄屏是入口后面占位置的一行小字（出现时把下面的内容推开，不盖住别的东西）；
   收窄左栏放不下，是按钮右侧的气泡（在按钮这一行，盖不到下面的格式有误按钮）。键盘聚焦时出现；悬停只在有鼠标的设备上生效，触屏点完不残留。
   宽左栏这一行的位置一直留着（visibility），不然项目多、列表占满时它一出现入口就被顶上去，鼠标底下的入口跑了、提示又消失，来回闪 */
.hid{position:relative}
.htip{display:none;font-size:11px;font-weight:400;line-height:1.4;color:var(--fg3)}
.phw .htip{display:block;visibility:hidden;padding:2px 10px 0 24px}
.rsel .htip{position:absolute;z-index:35;left:100%;top:0;margin-left:6px;white-space:nowrap;padding:4px 8px;border-radius:6px;background:var(--inv-bg);color:var(--inv-fg);font-size:12px;pointer-events:none;box-shadow:var(--sh-seg)}
.hid:focus-visible .htip,.hid:focus-visible~.htip{display:block;visibility:visible}
@media (hover:hover){.hid:hover .htip,.hid:hover~.htip{display:block;visibility:visible}}
.pblk{display:flex;flex-direction:column;flex:none}
.prow{display:flex;align-items:center;border-radius:8px}.prow:hover,.prow.on{background:var(--sel)}
.pexp{appearance:none;border:0;background:transparent;cursor:pointer;width:22px;height:32px;flex:none;display:flex;align-items:center;justify-content:center;border-radius:6px;padding:0}
.pexp i{width:5px;height:5px;border-right:1.5px solid var(--fg3);border-bottom:1.5px solid var(--fg3);transform:rotate(-45deg)}
.pexp[aria-expanded="true"] i{transform:rotate(45deg) translate(-1px,-1px)}
.psel{appearance:none;border:0;background:transparent;cursor:pointer;flex:1;min-width:0;display:flex;align-items:center;gap:7px;height:32px;padding:0 8px 0 2px;font-size:13px;font-weight:500;text-align:left;border-radius:6px}
.prow.on .psel{font-weight:600}.psel>.ell{flex:1}
.psel:disabled{cursor:default;color:var(--red-ink)}
.sq{width:18px;height:18px;border-radius:5px;background:var(--card);box-shadow:var(--sh);color:var(--fg2);font-size:10px;font-weight:600;display:flex;align-items:center;justify-content:center;flex:none;white-space:nowrap;letter-spacing:-.04em;box-sizing:border-box}
.sq2{width:auto;min-width:18px;padding:0 2px}
.popen{flex:none;color:var(--fg3);font-variant-numeric:tabular-nums;min-width:14px;text-align:right}
.kids{display:flex;flex-direction:column;gap:1px;padding:2px 0 6px}
.kid{display:flex;align-items:center;gap:8px;height:28px;padding:0 8px 0 30px;border-radius:6px;font-size:12px;color:var(--fg2)}
.kid:hover,.kid.on{background:var(--sel)}.kid>.ell{flex:1}
.kdot{width:6px;height:6px;border-radius:50%;flex:none}.kdot.w{background:var(--orange)}.kdot.s{background:var(--red)}
.nokids{padding:4px 8px 4px 30px;font-size:12px;color:var(--fg3)}
.sfoot{flex:none;border-top:1px solid var(--line);padding:10px 12px 12px;display:flex;flex-direction:column;gap:10px}
.errbtn{appearance:none;border:0;cursor:pointer;display:flex;align-items:center;gap:8px;height:30px;padding:0 10px;border-radius:8px;background:transparent;color:var(--red-ink);font-size:12px;font-weight:500;text-align:left}
.errbtn:hover,.errbtn.on{background:var(--red-bg)}
.ebang{width:14px;height:14px;border-radius:4px;background:var(--red);color:#ffffff;font-size:10px;font-weight:700;display:flex;align-items:center;justify-content:center;flex:none}
.segt{display:flex;padding:2px;border-radius:8px;background:var(--seg);gap:2px}
.segt button{flex:1;appearance:none;border:0;cursor:pointer;height:24px;padding:0 10px;border-radius:6px;background:transparent;font-size:12px;font-weight:500;white-space:nowrap}
.segt button[aria-pressed="true"]{background:var(--card);box-shadow:var(--sh-seg)}
.segt.in{display:inline-flex}
.rail{display:none;min-height:0;background:var(--side);border-right:1px solid var(--line);flex-direction:column;align-items:center;gap:4px;padding:12px 0}
.rail>.logo{margin-bottom:8px}
.rbtn{appearance:none;border:0;cursor:pointer;flex:none;width:48px;height:34px;border-radius:8px;background:transparent;font-size:11px;font-weight:500;position:relative;padding:0}
.rbtn:hover,.rbtn.on{background:var(--sel)}.rbtn.on{font-weight:600}
.rdot{position:absolute;top:5px;right:5px;width:7px;height:7px;border-radius:50%}
.rdot.w,.rpd.w{background:var(--orange)}.rdot.s,.rpd.s{background:var(--red)}
.rsep{flex:none;width:28px;height:1px;background:var(--line);margin:8px 0}
.rlist{flex:1;min-height:0;overflow:auto;display:flex;flex-direction:column;align-items:center;gap:8px;padding:4px 0;width:100%}
.rproj{appearance:none;border:0;cursor:pointer;flex:none;width:36px;height:36px;border-radius:9px;background:var(--card);box-shadow:var(--sh);font-size:13px;font-weight:600;position:relative;white-space:nowrap;letter-spacing:-.02em;padding:0}
.rproj.two{font-size:12px}.rproj.on{box-shadow:0 0 0 1.5px var(--fg2)}.rproj:disabled{cursor:default;color:var(--red-ink)}
.rpd{position:absolute;top:-3px;right:-3px;width:10px;height:10px;border-radius:50%;box-shadow:0 0 0 2px var(--side)}
.rerr{appearance:none;border:0;cursor:pointer;flex:none;width:40px;height:26px;border-radius:7px;background:var(--red-bg);color:var(--red-ink);font-size:11px;font-weight:700;padding:0}
.rsel{appearance:none;border:0;cursor:pointer;flex:none;width:48px;height:26px;border-radius:7px;background:transparent;color:var(--fg3);font-size:11px;font-weight:500;padding:0;white-space:nowrap}
.rsel:hover,.rsel.on{background:var(--sel);color:var(--fg)}.rsel .rdot{top:2px;right:2px}
.thm{appearance:none;border:0;cursor:pointer;flex:none;width:36px;height:36px;border-radius:9px;background:transparent;color:var(--fg2);display:flex;align-items:center;justify-content:center;padding:0}
.thm:hover{background:var(--sel)}
.thm i{width:14px;height:14px;border-radius:50%;border:1.5px solid currentColor;box-sizing:border-box;background:linear-gradient(90deg,currentColor 50%,transparent 50%)}
.mid{min-width:0;min-height:0;display:flex;flex-direction:column}
.top{flex:none;display:flex;align-items:center;gap:6px;height:52px;padding:0 20px;border-bottom:1px solid var(--line);min-width:0;box-sizing:border-box}
.crumb{appearance:none;border:0;background:transparent;cursor:pointer;font-size:13px;color:var(--fg3);padding:4px 6px;border-radius:6px;flex:none}
.crumb:hover{background:var(--sel);color:var(--fg)}
.crsep{color:var(--fg3);flex:none}.crcur{font-size:13px;font-weight:600;padding:4px 6px}
.check{font-size:12px;color:var(--fg3);white-space:nowrap;font-variant-numeric:tabular-nums}
.sc{flex:1;min-height:0;overflow:auto;container-type:inline-size}
html,.sc,.dbody,.plist,.wall{overflow-anchor:none}
.ct{padding:20px 24px 40px;display:flex;flex-direction:column;gap:22px}
.ntop{display:none}
.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}
@container (max-width:639.98px){.stats{grid-template-columns:repeat(2,minmax(0,1fr))}}
.stat{appearance:none;border:0;cursor:pointer;text-align:left;display:flex;flex-direction:column;gap:6px;padding:12px 16px;border-radius:12px;background:var(--card);box-shadow:var(--sh);min-width:0}
.stat:hover{box-shadow:var(--sh-hi)}
.stat .lb{display:flex;align-items:center;gap:6px;font-size:12px;font-weight:500;color:var(--fg3)}
.stat .dot{width:8px;height:8px;border-radius:50%;background:var(--line)}
.stat .n{font-size:28px;line-height:1.1;font-weight:600;letter-spacing:-.01em;font-variant-numeric:tabular-nums;color:var(--fg)}
.stat.zero .n{color:var(--fg3)}
.stat.w{background:var(--ask-bg)}.stat.w .lb,.stat.w .n{color:var(--ask-ink)}.stat.w .dot{background:var(--orange)}
.stat.s{background:var(--red-bg)}.stat.s .lb,.stat.s .n{color:var(--red-ink)}.stat.s .dot{background:var(--red)}
.stat.o .dot{background:var(--blue)}.stat.d .dot{background:var(--green)}
.ov2{display:grid;grid-template-columns:minmax(0,1fr);gap:20px;align-items:start}
@container (min-width:960px){.ov2{grid-template-columns:repeat(2,minmax(0,1fr))}}
.sec{display:flex;flex-direction:column;gap:8px;min-width:0}
.sh{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:0 4px}
.sh h2{font-size:15px;font-weight:600}.sh .n{font-size:15px;font-weight:600;font-variant-numeric:tabular-nums;color:var(--fg3)}
.sh .n.w{color:var(--ask-ink)}.sh .n.s{color:var(--red-ink)}.sh .note{font-size:12px;color:var(--fg3)}
.ic{width:16px;height:16px;color:#ffffff;font-size:11px;font-weight:700;display:flex;align-items:center;justify-content:center;flex:none}
.ic.w{border-radius:50%;background:var(--orange)}.ic.s{border-radius:4px;background:var(--red)}.ic.g{border-radius:50%;background:var(--green);font-size:10px}
.panel{background:var(--card);border-radius:12px;box-shadow:var(--sh);overflow:hidden}
.empty{padding:12px 14px;color:var(--fg3)}
.box{background:var(--card);border-radius:12px;box-shadow:var(--sh);padding:16px;color:var(--fg3)}
.hello{padding:56px 24px;display:flex;flex-direction:column;align-items:center;gap:6px;text-align:center}
.hello b{font-size:15px;color:var(--fg)}.hello i{width:36px;height:36px;border-radius:50%;border:2px dashed var(--fg4);margin-bottom:8px}
.row{display:flex;flex-direction:column;gap:8px;padding:12px 14px;border-top:1px solid var(--line)}
.row:first-child,.drow:first-child,.erow:first-child{border-top:0}
.row:hover,.drow:hover,a.erow:hover{background:var(--hover)}.row.on,.drow.on,.erow.on{background:var(--sel)}
.row.s{gap:6px}
.rtop{display:flex;align-items:center;gap:6px 12px;flex-wrap:wrap;min-width:0}
.rname{flex:1 1 140px;font-size:14px;font-weight:600}
.rmeta{display:flex;align-items:center;gap:10px;font-size:12px;color:var(--fg3);min-width:0;max-width:100%}
.rpj{display:inline-flex;align-items:center;gap:6px;max-width:170px;min-width:0}
.sq16{width:16px;height:16px;border-radius:4px;background:var(--col);color:var(--fg2);font-size:9px;font-weight:600;display:flex;align-items:center;justify-content:center;flex:none;white-space:nowrap;box-sizing:border-box}
.sq14{width:14px;height:14px;border-radius:4px;background:var(--col);color:var(--fg2);font-size:8px;font-weight:600;display:flex;align-items:center;justify-content:center;flex:none;white-space:nowrap;box-sizing:border-box}
.sq16.sq2,.sq14.sq2{width:auto;min-width:16px;padding:0 2px}
.rrole{display:inline-flex;align-items:center;gap:5px;white-space:nowrap}
.av{width:18px;height:18px;border-radius:50%;background:var(--card);box-shadow:0 0 0 1px var(--line);color:var(--fg2);font-size:10px;font-weight:600;display:flex;align-items:center;justify-content:center;flex:none}
.av.l{width:22px;height:22px;font-size:11px}.av.m{width:20px;height:20px}
.ago{white-space:nowrap;font-variant-numeric:tabular-nums}.ago.red{color:var(--red-ink)}
.ask{font-size:13px;line-height:1.55;color:var(--fg);background:var(--ask-bg);border-radius:8px;padding:8px 10px}
.reason{font-size:12px;font-weight:600;color:var(--red-ink);white-space:nowrap}
.phead{display:flex;flex-direction:column;gap:8px}
.ptitle{display:flex;align-items:flex-start;gap:12px}
.sq32{width:32px;height:32px;border-radius:9px;background:var(--card);box-shadow:var(--sh);font-size:14px;font-weight:600;display:flex;align-items:center;justify-content:center;flex:none;white-space:nowrap;letter-spacing:-.02em}
.ptitle h1{flex:1 1 0;font-size:20px;line-height:1.35;font-weight:700;letter-spacing:-.01em;min-width:0}
.chips{display:flex;flex-wrap:wrap;gap:6px}
.chip{height:22px;padding:0 9px;border-radius:11px;background:var(--card);color:var(--fg2);font-size:12px;font-weight:500;display:inline-flex;align-items:center;font-variant-numeric:tabular-nums}
.chip.w{background:var(--ask-bg);color:var(--ask-ink)}.chip.s{background:var(--red-bg);color:var(--red-ink)}.chip.d{color:var(--fg3)}
.chip.tg{appearance:none;border:0;font-family:inherit;cursor:pointer;gap:5px;box-shadow:var(--sh)}.chip.tg:hover{color:var(--fg)}.chip.tg.on{background:var(--inv-bg);color:var(--inv-fg);box-shadow:none}
.chip.tg i{width:5px;height:5px;border-right:1.5px solid currentColor;border-bottom:1.5px solid currentColor;transform:translateY(-1px) rotate(45deg)}.chip.tg.on i{transform:translateY(1px) rotate(-135deg)}
.sec.pdone{margin-top:24px}
.grp{display:flex;flex-direction:column;gap:8px;min-width:0}
.glabel{display:flex;align-items:center;gap:8px;font-size:12px;font-weight:600;color:var(--fg3);padding:0 2px}
.gline{flex:1;height:1px;background:var(--line)}
.wall{display:flex;gap:8px;overflow-x:auto;padding-bottom:4px;align-items:flex-start}
.app.pad .wall::after{content:'';flex:none;width:410px;height:1px}
.col{flex:none;width:184px;min-height:168px;background:var(--col);border-radius:12px;padding:8px;display:flex;flex-direction:column;gap:8px;box-sizing:border-box}
.cnone{padding:2px 3px;font-size:12px;color:var(--fg3)}
.chead{display:flex;align-items:center;gap:6px;padding:2px 3px}
.cname{font-weight:600;font-size:13px}
.ccnt{color:var(--fg3);font-variant-numeric:tabular-nums}
.gnote{display:none;font-size:12px;color:var(--fg3);padding:0 2px}
.card{display:flex;flex-direction:column;gap:7px;background:var(--card);border-radius:10px;padding:10px 11px;box-shadow:var(--sh);min-width:0;width:100%;box-sizing:border-box}
.card:hover{box-shadow:var(--sh-hi)}.card.on{box-shadow:var(--sh-sel)}
.mk{align-self:flex-start;max-width:100%;overflow-wrap:anywhere;font-size:11px;line-height:18px;font-weight:600;padding:0 7px;border-radius:6px;box-sizing:border-box}
.mk.w{background:var(--ask-bg);color:var(--ask-ink)}.mk.s{background:var(--red-bg);color:var(--red-ink)}
.cproj{display:flex;align-items:center;gap:6px;font-size:11px;color:var(--fg3);min-width:0}
.ctitle{font-size:13px;line-height:1.4;font-weight:500;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
/* B53 返工 1：列宽 184 时底行可能放不下，整行允许换行，更新时间掉到第二行靠右；不截断返工次数和时间 */
.cmeta{display:flex;flex-wrap:wrap;align-items:center;gap:4px 7px;font-size:11px;color:var(--fg3);min-width:0}.cmeta .ago{margin-left:auto}
.rw{font-weight:600;color:var(--red-ink);white-space:nowrap}
.ring{width:12px;height:12px;border-radius:50%;border:1.5px solid var(--blue);box-sizing:border-box;padding:1.5px;flex:none}
.ring i{display:block;width:100%;height:100%;border-radius:50%;background:conic-gradient(var(--blue) 50%,transparent 0)}
.ring.r0{border:1.5px dashed var(--fg4)}.ring.r0 i{background:none}
.ring.r2{border-color:var(--orange)}.ring.r2 i{background:var(--orange)}
.ring.r3{border-color:var(--red)}.ring.r3 i{background:conic-gradient(var(--red) 25%,transparent 0)}
.ring.r4{border-color:var(--green)}.ring.r4 i{background:var(--green)}
.ring.k{width:10px;height:10px;padding:1px}
.tier{flex:none;display:flex;align-items:flex-end;gap:1.5px;height:10px}
.tier i{width:3px;border-radius:1px;background:var(--fg2)}.tier i:nth-child(1){height:4px}.tier i:nth-child(2){height:7px}.tier i:nth-child(3){height:10px}
.tier.t1 i:nth-child(n+2),.tier.t2 i:nth-child(3){background:var(--line)}
.drow{display:flex;align-items:center;gap:6px 12px;flex-wrap:wrap;padding:10px 14px;border-top:1px solid var(--line)}
.dl{display:flex;align-items:center;gap:8px;flex:1 1 180px;min-width:0;font-size:13px}
.ck{width:14px;height:14px;border-radius:50%;background:var(--green);color:#ffffff;font-size:8px;font-weight:700;display:flex;align-items:center;justify-content:center;flex:none}
.dtime{width:76px;text-align:right}
.erow{display:flex;flex-direction:column;gap:3px;padding:10px 14px;border-top:1px solid var(--line)}
.erow.miss{background:var(--red-bg)}
.epath{font:12px/1.5 ui-monospace,'SF Mono',Menlo,monospace;color:var(--fg2);overflow-wrap:anywhere;word-break:break-all}
.emsg{font-size:12px;color:var(--red-ink)}
.mtag{display:inline-block;font-size:11px;line-height:18px;padding:0 7px;border-radius:9px;background:var(--red);color:#ffffff;font-weight:500;margin-right:8px}
.scrim{display:none;position:absolute;inset:0;background:var(--scrim);z-index:29}
.det{position:absolute;top:10px;right:10px;bottom:10px;height:calc(100% - 20px);width:400px;max-width:calc(100% - 20px);min-width:0;background:var(--card);border:1px solid var(--line);border-radius:16px;box-shadow:var(--sh-det);overflow:hidden;display:flex;flex-direction:column;box-sizing:border-box;z-index:30}
@media (min-width:1200px) and (max-width:1359.98px){.det{width:360px}.app.pad .wall::after{width:370px}}
.dhead{flex:none;display:flex;align-items:center;gap:4px;height:52px;padding:0 10px 0 14px;border-bottom:1px solid var(--line);min-width:0;box-sizing:border-box}
.dcrumb{appearance:none;border:0;background:transparent;cursor:pointer;font-size:12px;color:var(--fg3);padding:4px 6px;border-radius:6px;max-width:48%;flex:none}
.dcrumb:hover{background:var(--sel);color:var(--fg)}
.dname{flex:1;font-size:12px;font-weight:600;padding:4px}
.dx{appearance:none;border:0;background:transparent;width:28px;height:28px;border-radius:6px;position:relative;cursor:pointer;flex:none;padding:0}
.dx:hover{background:var(--sel)}
.dx i{position:absolute;left:8px;top:13px;width:12px;height:1.5px;border-radius:1px;background:var(--fg2);transform:rotate(45deg)}.dx i+i{transform:rotate(-45deg)}
.dbody{flex:1;min-height:0;overflow:auto;overscroll-behavior:contain;padding:18px 20px 32px;display:flex;flex-direction:column;gap:16px}
.dbody>*{flex:none}
.dtitle{font-size:17px;line-height:1.4;font-weight:600}
.dwait{background:var(--ask-bg);border-radius:12px;padding:12px 14px;display:flex;flex-direction:column;gap:6px;box-shadow:inset 0 0 0 1px var(--ask-bd)}
.dwait .t{display:flex;align-items:center;gap:6px;font-size:12px;font-weight:600;color:var(--ask-ink)}
.dwait .t i{width:8px;height:8px;border-radius:50%;background:var(--orange)}
.dwait .q{font-size:15px;line-height:1.55;font-weight:500;color:var(--fg)}
.dwait .h{font-size:11px;color:var(--fg3)}
.dstuck{background:var(--red-bg);border-radius:12px;padding:10px 14px;display:flex;align-items:center;gap:8px;font-size:13px;font-weight:600;color:var(--red-ink)}
.derr{background:var(--red-bg);border-radius:12px;padding:10px 14px;display:flex;flex-direction:column;gap:4px;font-size:12px;line-height:1.5;color:var(--red-ink)}
.derr b{display:flex;align-items:center;gap:8px;font-size:13px}
.fgrid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:1px;background:var(--line);border-radius:10px;overflow:hidden;box-shadow:0 0 0 1px var(--line)}
.fc{background:var(--card);padding:9px 11px;display:flex;flex-direction:column;gap:4px;min-width:0}
.fc .k{font-size:11px;color:var(--fg3)}
.fc .v{display:flex;align-items:center;gap:6px;font-size:13px;font-weight:500;min-width:0;font-variant-numeric:tabular-nums}
.fc .sub{font-size:11px;color:var(--fg3);font-variant-numeric:tabular-nums}
.fc .v.red,.fc .sub.red{color:var(--red-ink)}.fc .v.red{font-weight:600}.fc .v.mute{color:var(--fg3)}
.tl{display:flex;flex-direction:column;gap:10px}
.tlh,.fsh{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}.tlh b,.fsh b{font-size:13px;font-weight:600}
.tlh .c,.fsh .c{font-size:12px;color:var(--fg3);font-variant-numeric:tabular-nums}.tlh .o,.fsh .o{font-size:11px;color:var(--fg3)}
.tll{display:flex;flex-direction:column;gap:8px}
.tsep{display:flex;align-items:center;gap:8px;margin-top:6px;font-size:11px;font-weight:600;color:var(--fg3);font-variant-numeric:tabular-nums;white-space:nowrap}
.hm{font-variant-numeric:tabular-nums;color:var(--fg3);padding-top:1px;white-space:nowrap}
.th{display:grid;grid-template-columns:38px auto minmax(0,1fr);column-gap:8px;align-items:start;padding:2px;font-size:12px;line-height:1.5;color:var(--fg3)}
.hav{display:flex;align-items:center;gap:4px}.th .av{color:var(--fg3)}.arr{color:var(--fg3);font-size:11px}
.htx{min-width:0;padding-top:1px}.hwho{color:var(--fg2)}
.ts{border-radius:10px;background:var(--bg);padding:10px 12px;display:flex;flex-direction:column;gap:6px}
.tsh{display:flex;align-items:center;gap:7px;min-width:0}.who{font-size:12px;font-weight:600;white-space:nowrap}
.tag{font-size:10px;line-height:16px;font-weight:600;padding:0 6px;border-radius:8px;background:var(--card);white-space:nowrap}
.ts .hm{font-size:11px;color:var(--fg3);padding:0}
.ttext{font-size:13px;line-height:1.55;color:var(--fg)}
.tp{display:grid;grid-template-columns:38px 6px minmax(0,1fr);column-gap:8px;align-items:start;padding:2px;font-size:13px;line-height:1.55}
.tp .hm{font-size:12px}.tdot{width:6px;height:6px;border-radius:50%;background:var(--fg4);margin-top:7px}.ptext{color:var(--fg2);min-width:0}
.ts.red{background:var(--red-bg)}.ts.green{background:var(--green-bg)}.ts.orange{background:var(--ask-bg)}
.red .htext,.ts.red .who,.ts.red .tag,.tp.red .ptext{color:var(--red-ink)}
.green .htext,.ts.green .who,.ts.green .tag,.tp.green .ptext{color:var(--green-ink)}
.orange .htext,.ts.orange .who,.ts.orange .tag,.tp.orange .ptext{color:var(--ask-ink)}
.tp.red .tdot{background:var(--red)}.tp.green .tdot{background:var(--green)}.tp.orange .tdot{background:var(--orange)}
.fsec{display:flex;flex-direction:column;gap:8px}
.flist{border-radius:10px;box-shadow:0 0 0 1px var(--line);overflow:hidden}
.frow{display:flex;align-items:center;gap:8px;padding:7px 12px;border-top:1px solid var(--line);font-size:13px;color:var(--fg2)}.frow:first-child{border-top:0}
.fico{width:10px;height:12px;border-radius:2px;box-shadow:inset 0 0 0 1.2px var(--fg4);flex:none}
.loc{display:flex;align-items:center;gap:8px;flex-wrap:wrap;background:var(--bg);border-radius:8px;padding:6px 6px 6px 10px}
.mono{font:12px/1.5 ui-monospace,'SF Mono',Menlo,monospace;color:var(--fg2);overflow-wrap:anywhere;flex:1 1 220px;min-width:0}
.raw{margin:0;padding:10px 12px;background:var(--bg);border-radius:8px;font:12px/1.6 ui-monospace,'SF Mono',Menlo,monospace;color:var(--fg2);white-space:pre-wrap;overflow-wrap:anywhere}
.tb{appearance:none;border:0;background:transparent;border-radius:6px;padding:5px 6px;font-size:12px;font-weight:500;color:var(--blue-t);cursor:pointer;white-space:nowrap}
.tb:hover{background:var(--blue-a)}
.tb[aria-disabled="true"]{color:var(--fg4);cursor:default;background:transparent}
.snote{font-size:12px;color:var(--fg3);padding:0 4px;margin-top:-2px}
.srow{display:flex;align-items:center;gap:6px 12px;flex-wrap:wrap;padding:8px 10px 8px 14px;border-top:1px solid var(--line)}.srow:first-child{border-top:0}
.sl{display:flex;align-items:center;gap:8px;flex:1 1 160px;min-width:0;font-size:13px;font-weight:500}
.smeta{display:flex;align-items:center;gap:4px 10px;flex-wrap:wrap;font-size:12px;color:var(--fg3);font-variant-numeric:tabular-nums}
.srow.off .sl{color:var(--fg3)}.srow.off .sq16{opacity:.5}
.sw{appearance:none;border:0;background:transparent;cursor:pointer;flex:none;display:inline-flex;align-items:center;gap:8px;height:28px;padding:0 6px 0 8px;border-radius:8px;font-size:12px;font-weight:500;color:var(--fg2)}
.sw:hover{background:var(--sel)}.sw[aria-checked="false"]{color:var(--fg3)}
.sw i{width:30px;height:18px;border-radius:9px;background:var(--fg4);position:relative;flex:none;transition:background .15s}
.sw i::after{content:'';position:absolute;top:2px;left:2px;width:14px;height:14px;border-radius:50%;background:var(--card);box-shadow:var(--sh-seg);transition:transform .15s}
.sw[aria-checked="true"] i{background:var(--blue)}.sw[aria-checked="true"] i::after{transform:translateX(12px)}
.hello .tb{margin-top:6px}
.dcrumb.nb{cursor:default}.dcrumb.nb:hover{background:transparent;color:var(--fg3)}
.skel{display:flex;flex-direction:column;gap:10px}.skel i{display:block;height:10px;border-radius:4px;background:var(--line)}.skel i:first-child{height:58px;border-radius:10px}
.dstate{display:flex;flex-direction:column;align-items:flex-start;gap:8px;padding:12px 0}
.dstate b{font-size:15px}.dstate p{margin:0;font-size:13px;line-height:1.6;color:var(--fg2)}
.pj-tip{position:fixed;z-index:40;max-width:320px;padding:4px 8px;border-radius:6px;background:var(--inv-bg);color:var(--inv-fg);font-size:12px;line-height:1.4;pointer-events:none;overflow-wrap:anywhere;box-shadow:var(--sh-seg)}
@media (max-width:1199.98px){
.app,.app.has-sel{grid-template-columns:64px minmax(0,1fr)}
.side{display:none}.rail{display:flex}
.scrim{display:block}
}
@media (max-width:899.98px){
.app,.app.has-sel{display:block;height:auto;overflow:visible}
.rail,.top,.scrim{display:none}
.sc{overflow:visible}
.ntop{display:flex;flex-direction:column;gap:12px;padding:12px 16px 4px;border-bottom:1px solid var(--line);background:var(--side)}
.nhead{display:flex;align-items:center;gap:10px;font-size:15px}.nhead b{font-weight:700}.nhead span{font-weight:500;color:var(--fg2)}
.nhead .thm{width:32px;height:32px;border-radius:8px;background:var(--card);box-shadow:var(--sh)}
.segt.nv button{height:30px;font-size:13px}
.nmeta{display:flex;align-items:center;flex-wrap:wrap;gap:4px 12px;font-size:11px;color:var(--fg3);padding-bottom:8px}
.nmeta .tb{font-size:11px;color:var(--red-ink);padding:0}
.nmeta .tb.nsel{color:var(--fg2)}.nsel .kdot{display:inline-block;margin-right:5px;vertical-align:1px}
.nmeta .htip{flex-basis:100%}
/* 窄屏“选择项目”：名字和开关在第一行，数字换到第二行 */
.srow .sl{flex:1 1 0}.srow .smeta{order:3;flex-basis:100%}
.ct{padding:16px 16px 32px}
.stats{grid-template-columns:repeat(2,minmax(0,1fr))}
.wall{flex-direction:column;overflow:visible}
.col{width:100%;min-height:0}.col.e{display:none}.gnote{display:block}
.det{position:fixed;inset:0;width:100%;max-width:none;height:100%;border:0;border-radius:0;box-shadow:none}
.app.pad .wall::after{display:none}
}
.pj{display:flex;align-items:center;min-width:0}
.pj-track{display:flex;align-items:center;padding:2px;border-radius:8px;background:var(--seg);gap:2px;min-width:0;max-width:100%;flex:1}
.pj .seg{appearance:none;border:0;height:28px;border-radius:6px;font-size:13px;font-weight:500;padding:0 10px;cursor:pointer;display:inline-flex;align-items:center;gap:6px;max-width:160px;flex:none;background:transparent;color:var(--fg2)}
.pj .seg.on{background:var(--card);color:var(--fg);box-shadow:var(--sh-seg)}
.pj .seg:not(:disabled):not(.on):hover{background:var(--sel)}.pj .seg:disabled{cursor:not-allowed;color:var(--red-ink)}
.pj .seg .c3{font-weight:400}.pj .pdot{width:7px;height:7px;border-radius:50%;flex:none}.pj .pdot.w{background:var(--orange)}.pj .pdot.s{background:var(--red)}
.pj-sc{display:flex;gap:2px;min-width:0;overflow-x:auto;overflow-y:hidden;scrollbar-width:none;overscroll-behavior-x:contain;padding:3px;margin:-3px}
.pj-sc::-webkit-scrollbar{display:none}
@media (prefers-reduced-motion:no-preference){.pj-sc{scroll-behavior:smooth}}
.pj-sc.fl{-webkit-mask-image:linear-gradient(90deg,transparent 3px,black 27px);mask-image:linear-gradient(90deg,transparent 3px,black 27px)}
.pj-sc.fr{-webkit-mask-image:linear-gradient(270deg,transparent 3px,black 27px);mask-image:linear-gradient(270deg,transparent 3px,black 27px)}
.pj-sc.fl.fr{-webkit-mask-image:linear-gradient(90deg,transparent 3px,black 27px,black calc(100% - 27px),transparent calc(100% - 3px));mask-image:linear-gradient(90deg,transparent 3px,black 27px,black calc(100% - 27px),transparent calc(100% - 3px))}
.pj-arr{display:none;appearance:none;border:0;background:transparent;width:26px;height:28px;border-radius:6px;padding:0;flex:none;align-items:center;justify-content:center;color:var(--fg2);cursor:pointer}
.pj-track.ov .pj-arr{display:flex}
.pj-arr:hover{background:var(--sel)}
.pj-arr[aria-disabled="true"]{color:var(--fg4);cursor:default;background:transparent}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{transition:none!important;animation:none!important;scroll-behavior:auto!important}}
"""

# 深浅两套颜色（B26 起；B50 按分层设计稿换成新的一套）。页面上所有颜色都写 var(--名字)；
# 标签页图标（FAVICON_SVG）和彩色图标上的白字（#ffffff）不随主题变。
THEME_LIGHT = {
    "bg": "#f5f5f7", "side": "#efeff2", "card": "#ffffff", "col": "#ebebef", "hover": "#fafafc",
    "fg": "#1d1d1f", "fg2": "#3a3a3c", "fg3": "#616166", "fg4": "#aeaeb2", "line": "#dcdce1",
    "sel": "rgba(0,0,0,.06)", "seg": "rgba(118,118,128,.14)", "scrim": "rgba(0,0,0,.18)",
    "orange": "#ff9500", "red": "#ff3b30", "green": "#28cd41", "blue": "#007aff", "blue-t": "#0062cc", "blue-a": "rgba(0,122,255,.08)",
    "ask-bg": "#fff5e6", "red-bg": "#fff0ef", "green-bg": "#eaf8ed", "ask-bd": "#ffd8a8",
    "ask-ink": "#a14a00", "red-ink": "#d70015", "green-ink": "#1d7a34",
    "inv-bg": "#1d1d1f", "inv-fg": "#ffffff",
    "sh": "0 0 0 .5px rgba(0,0,0,.08),0 1px 2px rgba(0,0,0,.05)",
    "sh-hi": "0 0 0 .5px rgba(0,0,0,.14),0 4px 12px rgba(0,0,0,.10)",
    "sh-sel": "0 0 0 1.5px #6e6e73,0 4px 12px rgba(0,0,0,.08)",
    "sh-seg": "0 1px 2px rgba(0,0,0,.14),0 0 0 .5px rgba(0,0,0,.06)",
    "sh-det": "0 16px 48px rgba(0,0,0,.16),0 2px 6px rgba(0,0,0,.06)",
    "logo-bg": "#161618", "logo-dot": "#ffffff", "logo-dim": "#5c5c60", "logo-org": "#ff9500", "logo-ring": "rgba(255,255,255,0)",
}
THEME_DARK = {
    "bg": "#1c1c1e", "side": "#202022", "card": "#2c2c2e", "col": "#242426", "hover": "#323235",
    "fg": "#f5f5f7", "fg2": "#d1d1d6", "fg3": "#a3a3a8", "fg4": "#636366", "line": "#3a3a3c",
    "sel": "rgba(255,255,255,.08)", "seg": "rgba(118,118,128,.24)", "scrim": "rgba(0,0,0,.45)",
    "orange": "#ff9f0a", "red": "#ff453a", "green": "#32d74b", "blue": "#0a84ff", "blue-t": "#409cff", "blue-a": "rgba(10,132,255,.16)",
    "ask-bg": "#3a2a12", "red-bg": "#3a1f1e", "green-bg": "#1e3323", "ask-bd": "#6b4a1a",
    "ask-ink": "#ffb340", "red-ink": "#ff6961", "green-ink": "#4ade6b",
    "inv-bg": "#f5f5f7", "inv-fg": "#1c1c1e",
    "sh": "0 0 0 .5px rgba(255,255,255,.08),0 1px 2px rgba(0,0,0,.3)",
    "sh-hi": "0 0 0 .5px rgba(255,255,255,.16),0 4px 12px rgba(0,0,0,.45)",
    "sh-sel": "0 0 0 1.5px #98989d,0 4px 12px rgba(0,0,0,.4)",
    "sh-seg": "0 1px 2px rgba(0,0,0,.4),0 0 0 .5px rgba(255,255,255,.06)",
    "sh-det": "0 16px 48px rgba(0,0,0,.5),0 2px 6px rgba(0,0,0,.3)",
    "logo-bg": "#161618", "logo-dot": "#ffffff", "logo-dim": "#5c5c60", "logo-org": "#ff9500", "logo-ring": "rgba(255,255,255,.22)",
}


def theme_vars(theme: dict[str, str], scheme: str) -> str:
    return f"color-scheme:{scheme};" + "".join(f"--{k}:{v};" for k, v in theme.items())


# 默认浅色，不看系统设置；只有 <html data-theme="dark">（手动选了深色）才用深色（B27）。
THEME_CSS = (
    ":root{" + theme_vars(THEME_LIGHT, "light") + "}"
    ':root[data-theme="dark"]{' + theme_vars(THEME_DARK, "dark") + "}"
)

# 放在 <head> 里、样式表之后：页面画出来之前就定好主题，不闪。
THEME_HEAD_SCRIPT = (
    "(function(){try{var t=localStorage.getItem('__TK__');"
    "if(t==='light'||t==='dark')document.documentElement.setAttribute('data-theme',t);}catch(e){}})();"
)


# ---------------------------------------------------------------- 页面脚本（B50）
# CORE_JS：画页面（view）和按 key 的局部更新（morph），只用 document.createElement / createTextNode，
# 测试里用 node + 最小假 DOM 直接跑这一段。所有文字都走 textContent / 文本节点，不用 innerHTML。
# key（data-k）：卡片 card-<路径>、总览行 row-、已完成行 done-、格式有误行 err-、左栏任务 kid-、时间线条目 tl-、列 col-<岗位>。
# 带 class="fp" 的元素参与 FLIP（刷新时换位置的滑过去、新出现的淡入）。
CORE_JS = r"""
function h(tag,a,kids){var e=document.createElement(tag),k,v;
  if(a)for(k in a){v=a[k];if(v===null||v===undefined||v===false)continue;if(k==='text')e.textContent=String(v);else e.setAttribute(k,v===true?'':String(v));}
  if(kids)add(e,kids);return e;}
function add(e,kids){for(var i=0;i<kids.length;i++){var c=kids[i];if(c===null||c===undefined||c===false||c==='')continue;
  if(Array.isArray(c))add(e,c);else e.appendChild(typeof c==='object'?c:document.createTextNode(String(c)));}}
function logo(size){var ns='http:/'+'/www.w3.org/2000/svg',s=document.createElementNS(ns,'svg'),u=document.createElementNS(ns,'use');
  s.setAttribute('class','logo');s.setAttribute('width',size);s.setAttribute('height',size);s.setAttribute('viewBox','0 0 100 100');s.setAttribute('aria-hidden','true');s.setAttribute('focusable','false');
  u.setAttribute('href','#soloco-logo');s.appendChild(u);return s;}
function keyOf(n){return n.nodeType===1?n.getAttribute('data-k'):null;}
// 用新树 to 更新页面上的旧树 from：属性和文字逐个比较，只改变了的；带 data-k 的元素在整页范围按 key 配对，
// 换了父元素也搬同一个节点（滚动、焦点、展开都跟着），没有配上的才新建或删除。
function morph(from,to){var keys={},all=from.querySelectorAll('[data-k]'),i;
  for(i=0;i<all.length;i++)keys[all[i].getAttribute('data-k')]=all[i];sync(from,to,keys);}
function sync(f,t,keys){
  if(f.nodeType!==1){if(f.nodeValue!==t.nodeValue)f.nodeValue=t.nodeValue;return;}
  var fa=f.attributes,ta=t.attributes,i,n;
  for(i=fa.length-1;i>=0;i--){n=fa[i].name;if(!t.hasAttribute(n))f.removeAttribute(n);}
  for(i=0;i<ta.length;i++){n=ta[i].name;if(f.getAttribute(n)!==ta[i].value)f.setAttribute(n,ta[i].value);}
  kids(f,t,keys);}
function same(a,b){return a.nodeType===b.nodeType&&(a.nodeType!==1||a.nodeName===b.nodeName);}
function claim(keys,n){var k=keyOf(n),o=k&&keys[k];if(o&&o.nodeName===n.nodeName){delete keys[k];return o;}return null;}
function kids(f,t,keys){var nk=[],c,i,n,o,cur=f.firstChild;for(c=t.firstChild;c;c=c.nextSibling)nk.push(c);
  for(i=0;i<nk.length;i++){n=nk[i];o=null;
    if(keyOf(n))o=claim(keys,n);else if(cur&&!keyOf(cur)&&same(cur,n))o=cur;
    if(o){if(o===cur)cur=cur.nextSibling;else f.insertBefore(o,cur);sync(o,n,keys);}
    else{f.insertBefore(n,cur);adopt(n,keys);}}
  while(cur){c=cur.nextSibling;f.removeChild(cur);cur=c;}}
// 新插入的整棵子树里，凡是旧页面上有同 key 的元素，换回旧节点
function adopt(n,keys){if(n.nodeType!==1)return;var ds=n.querySelectorAll('[data-k]'),i,d,o,p;
  for(i=0;i<ds.length;i++){d=ds[i];for(p=d.parentNode;p&&p!==n;p=p.parentNode){}if(p!==n)continue;
    o=claim(keys,d);if(o){d.parentNode.replaceChild(o,d);sync(o,d,keys);}}}

var STC={'待开始':'r0','进行中':'r1','等你决定':'r2','返工中':'r3','已完成':'r4'};
function ring(st,k){return h('span',{'class':'ring '+(STC[st]||'r1')+(k?' k':''),title:st},[h('i')]);}
function tier(s){var z={'小':1,'中':2,'大':3}[s]||1;return h('span',{'class':'tier t'+z,title:s+'档'},[h('i'),h('i'),h('i')]);}
function sqc(base,pi){return base+(pi.length>1?' sq2':'');}
function cmpU(a,b){return a.u<b.u?1:a.u>b.u?-1:0;}
function sev(t){return t.wait?0:t.stuck?1:t.st==='返工中'?2:t.st==='进行中'?3:4;}
function bySev(a,b){return sev(a)-sev(b)||cmpU(a,b);}
// 派生数据：按任务分好的几组，挂在 D 上只算一次（数据换了 D 就是新对象）
// 自己选项目（B63）：hid = 被隐藏的项目名（名字 → true，只在浏览器里记）。被隐藏项目的卡在各处都当作不存在，过滤只在这里做一次：
// projs / open / wait / stuck / done / probs 只含显示中的；task（详情用）、pi、stat（“选择项目”视图里每个项目自己的数）按全部算。
// projs 里的 i 是项目在 D.projects 里的序号，窄屏项目栏的 key（p1、p2…）用它，隐藏别的项目时不变。
// 格式有误：归到隐藏项目的跟着隐藏；认不出项目的（p 为空）和“找不到路径”一直显示。
function prep(D,hid){hid=hid||{};var sig=JSON.stringify(Object.keys(hid).sort());if(D._p&&D._p.sig===sig)return D._p;
  var P={sig:sig,hid:hid,ri:{},sec:{},pi:{},stat:{},projs:[],open:[],wait:[],stuck:[],done:[],task:{},hidN:0,hidWait:0};
  function off(n){return hid[n]===true;}
  D.roles.forEach(function(r){P.ri[r[0]]=r[1];P.sec[r[0]]=r[2];});
  D.projects.forEach(function(p,i){P.pi[p.name]=p.pi;P.stat[p.name]={o:0,w:0,s:0,d:0};if(off(p.name))P.hidN++;else P.projs.push({name:p.name,pi:p.pi,i:i});});
  D.tasks.forEach(function(t){P.task[t.k]=t;var st=Object.prototype.hasOwnProperty.call(P.stat,t.p)?P.stat[t.p]:null,x=off(t.p);
    if(t.done){if(st)st.d++;if(!x)P.done.push(t);return;}
    if(st){st.o++;if(t.wait)st.w++;else if(t.stuck)st.s++;}
    if(x){if(t.wait)P.hidWait++;return;}
    P.open.push(t);if(t.wait)P.wait.push(t);else if(t.stuck)P.stuck.push(t);});
  P.wait.sort(function(a,b){return -cmpU(a,b);});
  P.stuck.sort(function(a,b){return (b.rw*2+b.days)-(a.rw*2+a.days);});
  P.done.sort(cmpU);P.probs=D.problems.filter(function(e){return !off(e.p);});P.errN=P.probs.length+D.missing.length;
  D._p=P;return P;}
// “选择项目”入口上的字：没有隐藏时是“选择项目”，有隐藏时是“已隐藏 N 个”（只数当前存在的项目）；
// 隐藏的项目里有等你决定时另有一句提示（入口上的小圆点 + 悬停 / 键盘聚焦时的文字），卡住不提示
function hidLabel(P){return P.hidN?'已隐藏 '+P.hidN+' 个':'选择项目';}
function hidTip(P){return P.hidWait?'隐藏的项目里有 '+P.hidWait+' 件等你决定':'';}
function hidAria(P){var t=hidTip(P);return hidLabel(P)+(t?'，'+t:'');}
function piOf(P,p){if(Object.prototype.hasOwnProperty.call(P.pi,p))return P.pi[p];var c=(p||'?').trim().charAt(0)||'?';return /[a-z]/i.test(c)?c.toUpperCase():c;}
function ri(P,r){return Object.prototype.hasOwnProperty.call(P.ri,r)?P.ri[r]:(r||'?').charAt(0);}
// 卡片墙的分组：只显示范围内有未完成卡的板块（一个都没有时按第一个板块）。t.sec 是卡所在的板块，
// 项目负责人卡的板块由 Python 推断（B53）。每组最前都有一列项目负责人，只放挂到本组的负责人卡
function groupsOf(D,P,scope){var has={},out=[];scope.forEach(function(t){has[t.sec]=1;});
  D.sectors.forEach(function(s){if(has[s[0]])out.push({key:s[0],roles:[D.lead].concat(s[1])});});
  if(!out.length)out.push({key:D.sectors[0][0],roles:[D.lead].concat(D.sectors[0][1])});
  return out;}
function doneOf(P,proj){return proj?P.done.filter(function(t){return t.p===proj;}):P.done;}
function doneSel(D,P,range,proj){var today=D.now.slice(0,10),all=doneOf(P,proj);
  if(range==='7d')return all.filter(function(t){return t.days<7;});
  if(range==='today')return all.filter(function(t){return t.u.slice(0,10)===today;});
  return all.slice(0,10);}
// 把区间 [a,b] 挪进 [lo,hi] 要滚动的量（正数 = 往后滚）；放不下时让起点对齐 lo；可见区不存在（hi ≤ lo）时不滚。详情打开时让选中卡露在浮层左边用（B54）
function revealDelta(a,b,lo,hi){if(hi<=lo)return 0;var d=b>hi?b-hi:0;if(a-d<lo)d=a-lo;return d;}
function projKey(D,name){for(var i=0;i<D.projects.length;i++)if(D.projects[i].name===name)return 'p'+(i+1);return 'p0';}

function openA(cls,key,t,kids,extra){var a={'class':cls,'data-k':key,href:t.href,'data-act':'open','data-path':t.k};if(extra)for(var x in extra)a[x]=extra[x];return h('a',a,kids);}
function projBadge(P,p,cls){var pi=piOf(P,p);return h('span',{'class':'rpj',title:p},[h('span',{'class':sqc(cls||'sq16',pi)},[pi]),h('span',{'class':'ell'},[p])]);}
function roleBadge(P,r){return h('span',{'class':'rrole'},[h('span',{'class':'av'},[ri(P,r)]),r]);}

function card(S,P,t,showProj){var on=S.sel===t.k;
  return openA('card fp'+(on?' on':''),'card-'+t.k,t,[
    (t.wait||t.stuck)?h('span',{'class':'mk '+(t.wait?'w':'s')},[t.wait?(t.stuck?'等你决定 · 也卡住':'等你决定'):'卡住 · '+t.reason]):null,
    showProj?h('span',{'class':'cproj',title:t.p},[h('span',{'class':sqc('sq14',piOf(P,t.p))},[piOf(P,t.p)]),h('span',{'class':'ell'},[t.p])]):null,
    h('span',{'class':'ctitle',title:t.n},[t.n]),
    h('span',{'class':'cmeta'},[ring(t.st),h('span',{'class':'nw'},[t.st]),tier(t.s),t.rw>0?h('span',{'class':'rw'},['返工 '+t.rw]):null,
      h('span',{'class':'fx'}),h('span',{'class':'ago'+(t.stale?' red':''),title:t.u},[t.ago])])],
    {'aria-label':t.n+'，'+t.st+(t.wait?'，等你决定':'')+(t.stuck?'，卡住：'+t.reason:''),'aria-current':on?'true':null});}

function sideView(S,D,P,v){var W=P.wait.length,Sn=P.stuck.length;
  var views=[['overview','总览'],['stages','按环节'],['done','已完成']].map(function(x){var on=S.view===x[0];
    return h('button',{type:'button','class':'vbtn'+(on?' on':''),'data-act':'view','data-v':x[0],'aria-current':on?'page':null},[h('span',{'class':'lb'},[x[1]]),
      x[0]==='overview'?[W?h('span',{'class':'pill w',title:'等你决定','data-num':'v-w'},[W]):null,Sn?h('span',{'class':'pill s',title:'卡住','data-num':'v-s'},[Sn]):null]
      :h('span',{'class':'c3','data-num':'v-'+x[0]},[x[0]==='stages'?P.open.length:P.done.length])]);});
  var tip=hidTip(P),selOn=S.view==='select';
  var list=P.projs.map(function(p){var l=P.open.filter(function(t){return t.p===p.name;}),w=0,s=0,exp=!!S.exp[p.name],cur=S.view==='project'&&S.proj===p.name;
    l.forEach(function(t){if(t.wait)w++;else if(t.stuck)s++;});
    var ks=l.filter(function(t){return t.st!=='待开始';}).sort(bySev);
    return h('div',{'class':'pblk'},[h('div',{'class':'prow'+(cur?' on':'')},[
        h('button',{type:'button','class':'pexp','data-act':'exp','data-p':p.name,'aria-expanded':exp?'true':'false','aria-label':(exp?'收起 ':'展开 ')+p.name},[h('i')]),
        h('button',{type:'button','class':'psel','data-act':'proj','data-p':p.name,title:p.name,'aria-current':cur?'page':null},[
          h('span',{'class':sqc('sq',p.pi)},[p.pi]),h('span',{'class':'ell'},[p.name]),
          w?h('span',{'class':'pill sm w',title:'等你决定'},[w]):null,s?h('span',{'class':'pill sm s',title:'卡住'},[s]):null,
          h('span',{'class':'popen',title:'未完成','data-num':'po-'+p.name},[l.length])])]),
      exp?h('div',{'class':'kids'},ks.length?ks.map(function(t){var on=S.sel===t.k;
          return openA('kid fp'+(on?' on':''),'kid-'+t.k,t,[ring(t.st,1),h('span',{'class':'ell'},[t.n]),(t.wait||t.stuck)?h('span',{'class':'kdot '+(t.wait?'w':'s')}):null],{title:t.n});})
        :[h('div',{'class':'nokids'},['没有进行中的任务'])]):null]);});
  var miss=D.missing.map(function(m){return h('div',{'class':'pblk'},[h('div',{'class':'prow'},[h('span',{'class':'pexp'}),
    h('button',{type:'button','class':'psel',disabled:true,title:'找不到路径：'+m.path},[h('span',{'class':'sq'},['!']),h('span',{'class':'ell'},[m.name]),h('span',{'class':'popen'},['⚠'])])])]);});
  return h('aside',{'class':'side','aria-label':'导航'},[
    h('div',{'class':'brand'},[logo(24),h('b',null,['SoloCo']),h('span',null,['看板'])]),
    h('nav',{'class':'vnav','aria-label':'视图'},views),
    h('div',{'class':'plh'},[h('span',null,['项目']),h('span',{'class':'tn','data-num':'pl-n'},[P.projs.length]),h('span',{'class':'fx'}),
      h('button',{type:'button','class':'plb'+(selOn?' on':''),'data-act':'view','data-v':'select',title:'选择要看哪些项目','aria-label':'选择项目','aria-current':selOn?'page':null},['选择'])]),
    h('div',{'class':'plist','data-k':'plist'},[list,miss]),
    h('div',{'class':'phw'},[P.hidN?h('button',{type:'button','class':'phid hid'+(selOn?' on':''),'data-act':'view','data-v':'select','aria-label':hidAria(P)},[
      h('span',{'class':'fx'},[hidLabel(P)]),tip?h('span',{'class':'kdot w'}):null,'›']):null,
      P.hidN&&tip?h('span',{'class':'htip','aria-hidden':'true'},[tip]):null]),
    h('div',{'class':'sfoot'},[P.errN?h('button',{type:'button','class':'errbtn'+(S.view==='errors'?' on':''),'data-act':'view','data-v':'errors'},[h('span',{'class':'ebang'},['!']),h('span',{'class':'fx'},['格式有误 '+P.errN+' 处']),'›']):null,
      h('div',{'class':'segt',role:'group','aria-label':'主题'},[['light','浅色'],['dark','深色']].map(function(o){return h('button',{type:'button','data-act':'theme','data-t':o[0],'aria-pressed':v.theme===o[0]?'true':'false'},[o[1]]);}))])]);}

function railView(S,D,P,v){var W=P.wait.length,Sn=P.stuck.length,tip=hidTip(P);
  return h('aside',{'class':'rail','aria-label':'导航'},[logo(28),
    [['overview','总览'],['stages','环节'],['done','完成']].map(function(x){var on=S.view===x[0];
      return h('button',{type:'button','class':'rbtn'+(on?' on':''),'data-act':'view','data-v':x[0],title:{overview:'总览',stages:'按环节',done:'已完成'}[x[0]],'aria-current':on?'page':null},[x[1],
        x[0]==='overview'&&W+Sn?h('span',{'class':'rdot '+(W?'w':'s')}):null]);}),
    h('span',{'class':'rsep'}),
    h('div',{'class':'rlist','data-k':'rlist'},P.projs.map(function(p){var l=P.open.filter(function(t){return t.p===p.name;}),w=l.some(function(t){return t.wait;}),s=l.some(function(t){return t.stuck;}),on=S.view==='project'&&S.proj===p.name;
      return h('button',{type:'button','class':'rproj'+(p.pi.length>1?' two':'')+(on?' on':''),'data-act':'proj','data-p':p.name,title:p.name,'aria-label':p.name,'aria-current':on?'page':null},[p.pi,(w||s)?h('span',{'class':'rpd '+(w?'w':'s')}):null]);})),
    h('button',{type:'button','class':'rsel hid'+(S.view==='select'?' on':''),'data-act':'view','data-v':'select',title:tip?null:hidLabel(P),'aria-label':hidAria(P)},[
      P.hidN?'隐藏 '+P.hidN:'选择',tip?h('span',{'class':'rdot w'}):null,tip?h('span',{'class':'htip'},[tip]):null]),
    P.errN?h('button',{type:'button','class':'rerr','data-act':'view','data-v':'errors',title:'格式有误 '+P.errN+' 处'},['! '+P.errN]):null,
    h('button',{type:'button','class':'thm','data-act':'theme',title:v.theme==='dark'?'切换到浅色':'切换到深色','aria-label':v.theme==='dark'?'切换到浅色':'切换到深色'},[h('i')])]);}

function narrowTop(S,D,P,v){var cur=S.view==='project'?projKey(D,S.proj):'p0',tip=hidTip(P);
  var seg=function(key,name,count,dot,act){var on=key===cur;return h('button',{type:'button','class':'seg'+(on?' on':''),'data-k':key,'data-act':'proj','data-p':act,'aria-pressed':on?'true':'false'},[
    h('span',{'class':'pj-n ell'},[name]),dot?h('span',{'class':'pdot '+dot}):null,h('span',{'class':'c3'},[count])]);};
  var segs=P.projs.map(function(p){var l=P.open.filter(function(t){return t.p===p.name;});
    return seg('p'+(p.i+1),p.name,l.length,l.some(function(t){return t.wait;})?'w':l.some(function(t){return t.stuck;})?'s':'',p.name);});
  D.missing.forEach(function(m){segs.push(h('button',{type:'button','class':'seg',disabled:true,title:'找不到路径：'+m.path},[h('span',{'class':'ell'},[m.name]),'⚠']));});
  var chev=function(d,dir,label){return h('button',{type:'button','class':'pj-arr','data-dir':dir,'aria-label':label,'aria-disabled':'true'},[h('span',{text:d})]);};
  return h('div',{'class':'ntop'},[
    h('div',{'class':'nhead'},[logo(24),h('b',null,['SoloCo']),h('span',null,['看板']),h('span',{'class':'fx'}),
      h('button',{type:'button','class':'thm','data-act':'theme','aria-label':v.theme==='dark'?'切换到浅色':'切换到深色',title:v.theme==='dark'?'切换到浅色':'切换到深色'},[h('i')])]),
    h('div',{'class':'segt nv',role:'group','aria-label':'视图'},[['overview','总览'],['stages','按环节'],['done','已完成']].map(function(x){
      return h('button',{type:'button','data-act':'view','data-v':x[0],'aria-pressed':S.view===x[0]?'true':'false'},[x[1]]);})),
    h('div',{'class':'pj'},[h('div',{'class':'pj-track','data-k':'pj-track'},[seg('p0','全部',P.open.length,'',''),chev('‹','-1','项目栏向左翻'),
      h('div',{'class':'pj-sc','data-k':'pj-sc'},segs),chev('›','1','项目栏向右翻')])]),
    h('div',{'class':'nmeta'},[h('span',{'class':'tn'},[v.check]),h('span',{'class':'fx'}),
      h('button',{type:'button','class':'tb nsel hid','data-act':'view','data-v':'select','aria-label':hidAria(P)},[tip?h('span',{'class':'kdot w'}):null,hidLabel(P)+' ›']),
      P.errN?h('button',{type:'button','class':'tb','data-act':'view','data-v':'errors'},['格式有误 '+P.errN+' 处 ›']):null,
      tip?h('span',{'class':'htip','aria-hidden':'true'},[tip]):null])]);}

function overview(S,D,P){var W=P.wait.length,Sn=P.stuck.length,Ws='停在你这里，拍板后才能往下走';
  var stat=function(kind,label,n,act,arg){var hot=(kind==='w'||kind==='s')?(n?' '+kind:''):' '+kind;
    return h('button',{type:'button','class':'stat'+hot+(n?'':' zero'),'data-act':act,'data-v':arg,'data-to':arg},[
    h('span',{'class':'lb'},[h('span',{'class':'dot'}),label]),h('span',{'class':'n','data-num':'st-'+kind},[n])]);};
  var out=[h('div',{'class':'stats'},[stat('w','等你决定',W,'jump','wait'),stat('s','卡住',Sn,'jump','stuck'),
    stat('o','未完成',P.open.length,'view','stages'),stat('d','已完成',P.done.length,'view','done')])];
  if(!D.tasks.length){out.push(h('div',{'class':'box hello'},[h('i'),h('b',null,['还没有读到任何任务']),
    h('span',null,['在 '+D.cfgNames.join('、')+' 的任务文件夹里放入 状态.md'+(D.mode==='live'?'，看板会自动出现。':'，然后重新运行脚本。')])]));return out;}
  // 有任务，但项目全被隐藏了（B63）：和上面“真的没有任务”分开提示
  if(!P.projs.length&&P.hidN){out.push(h('div',{'class':'box hello'},[h('i'),h('b',null,['所有项目都被隐藏了']),
    h('span',null,['看板上的 '+P.hidN+' 个项目都被关掉了，打开想看的项目就能看到任务。']),
    h('button',{type:'button','class':'tb','data-act':'view','data-v':'select'},['选择项目'])]));return out;}
  out.push(h('div',{'class':'ov2'},[
    h('section',{'class':'sec',id:'sec-wait',tabindex:'-1','aria-label':'等你决定'},[
      h('div',{'class':'sh'},[h('span',{'class':'ic w'},['!']),h('h2',null,['等你决定']),h('span',{'class':'n w','data-num':'sh-w'},[W]),h('span',{'class':'note'},[Ws])]),
      h('div',{'class':'panel'},W?P.wait.map(function(t){return openA('row fp'+(S.sel===t.k?' on':''),'row-'+t.k,t,[
        h('span',{'class':'rtop'},[h('span',{'class':'rname ell',title:t.n},[t.n]),h('span',{'class':'rmeta'},[projBadge(P,t.p),roleBadge(P,t.r),h('span',{'class':'ago'+(t.stale?' red':'')},[t.ago])])]),
        t.stuck?h('span',{'class':'reason'},['也卡住：'+t.reason]):null,
        h('span',{'class':'ask'},[t.ask])]);}):[h('div',{'class':'empty'},['没有等你拍板的事。'])])]),
    h('section',{'class':'sec',id:'sec-stuck',tabindex:'-1','aria-label':'卡住'},[
      h('div',{'class':'sh'},[h('span',{'class':'ic s'},['!']),h('h2',null,['卡住']),h('span',{'class':'n s','data-num':'sh-s'},[Sn]),h('span',{'class':'note'},['返工 2 次以上，或超过 '+D.stale+' 天没更新'])]),
      h('div',{'class':'panel'},Sn?P.stuck.map(function(t){return openA('row s fp'+(S.sel===t.k?' on':''),'row-'+t.k,t,[
        h('span',{'class':'rtop'},[h('span',{'class':'rname ell',title:t.n},[t.n]),h('span',{'class':'reason'},[t.reason])]),
        h('span',{'class':'rmeta'},[projBadge(P,t.p),roleBadge(P,t.r),h('span',{'class':'nw'},[t.st])])]);}):[h('div',{'class':'empty'},['没有卡住的任务。'])])])]));
  return out;}

function wallView(S,D,P,narrow){var proj=S.view==='project'?S.proj:null;
  var scope=P.open.filter(function(t){return !proj||t.p===proj;}),w=0,s=0;scope.forEach(function(t){if(t.wait)w++;else if(t.stuck)s++;});
  var dn=proj?P.done.filter(function(t){return t.p===proj;}).length:P.done.length,pi=proj?piOf(P,proj):'';
  var out=[h('div',{'class':'phead'},[h('div',{'class':'ptitle'},[proj?h('span',{'class':'sq32'},[pi]):null,h('h1',null,[proj||'按环节 · 全部项目'])]),
    h('div',{'class':'chips'},[h('span',{'class':'chip','data-num':'ch-o'},['未完成 '+scope.length]),w?h('span',{'class':'chip w'},['等你决定 '+w]):null,
      s?h('span',{'class':'chip s'},['卡住 '+s]):null,
      // 项目页的“已完成 N”可点：在卡片墙下方展开这个项目的已完成任务（B50 扩范围；全局“已完成”视图不变）
      proj?h('button',{type:'button','class':'chip d tg'+(S.pdone?' on':''),'data-act':'pdone','aria-expanded':S.pdone?'true':'false','aria-controls':'sec-pdone'},['已完成 '+dn,h('i')])
        :h('span',{'class':'chip d'},['已完成 '+dn])])])];
  var pd=proj&&S.pdone?doneSection(S,D,P,proj):null;
  if(!scope.length){out.push(h('div',{'class':'box'},['没有未完成的任务。']));if(pd)out.push(pd);return out;}
  var gs=groupsOf(D,P,scope),multi=gs.length>1;
  gs.forEach(function(g){var cnt=0,empties=[];
    var cols=g.roles.map(function(role){var lead=role===D.lead,ck='col-'+role+(lead?'-'+g.key:''),
      cs=scope.filter(function(t){return t.r===role&&(!lead||t.sec===g.key);}).sort(bySev);cnt+=cs.length;
      if(!cs.length)empties.push(role);
      // 空列和有卡的列同宽（设计稿第 3 版）：列头照常，正文一行“没有任务”；卡片换进来时列还是同一个节点，落点不变
      // 两组各有一列项目负责人，列的 data-k 带上板块名才唯一（负责人卡换组时卡片节点 card-… 不变，照样滑过去）
      return h('div',{'class':'col'+(cs.length?'':' e'),'data-k':ck,'data-role':role},[h('div',{'class':'chead'},[h('span',{'class':'av l'},[ri(P,role)]),h('span',{'class':'cname ell'},[role]),h('span',{'class':'ccnt','data-num':ck},[cs.length])]),
        cs.length?cs.map(function(t){return card(S,P,t,!proj);}):h('div',{'class':'cnone'},['没有任务'])]);});
    out.push(h('section',{'class':'grp','aria-label':g.key+'板块'},[
      multi?h('div',{'class':'glabel'},[h('span',null,[g.key+'板块']),h('span',{'class':'tn','data-num':'grp-'+g.key},[cnt]),h('span',{'class':'gline'})]):null,
      h('div',{'class':'wall','data-k':'wall-'+g.key},cols),
      empties.length?h('div',{'class':'gnote'},['没有任务：'+empties.join('、')]):null]));});
  if(pd)out.push(pd);
  return out;}

function doneView(S,D,P){return [doneSection(S,D,P,null)];}
// 已完成列表：全局视图（proj 为空）和项目页下方共用；行样式、范围分段一样，项目页里不重复写项目名
function doneSection(S,D,P,proj){var list=doneSel(D,P,S.range,proj),n=doneOf(P,proj).length;
  var note=S.range==='10'?(n>10?'显示最近 10 条，共 '+n+' 条':'按完成时间倒序'):S.range==='7d'?'最近 7 天 '+list.length+' 条':'今天 '+list.length+' 条';
  var empty={'10':'还没有已完成的任务。','7d':'最近 7 天没有完成的任务。','today':'今天还没有完成的任务。'}[S.range];
  return h('section',{'class':'sec'+(proj?' pdone':''),id:proj?'sec-pdone':null,tabindex:proj?'-1':null,'aria-label':proj?proj+' 已完成':'已完成'},[h('div',{'class':'sh'},[h('span',{'class':'ic g'},['✓']),h('h2',null,[proj?'这个项目已完成':'已完成']),h('span',{'class':'n','data-num':proj?'sh-pd':'sh-d'},[n]),h('span',{'class':'note'},[note]),h('span',{'class':'fx'}),
      h('div',{'class':'segt in',role:'group','aria-label':'范围'},[['10','最近 10 条'],['7d','最近 7 天'],['today','今天']].map(function(o){return h('button',{type:'button','data-act':'range','data-r':o[0],'aria-pressed':S.range===o[0]?'true':'false'},[o[1]]);}))]),
    h('div',{'class':'panel'},list.length?list.map(function(t){return openA('drow fp'+(S.sel===t.k?' on':''),'done-'+t.k,t,[
      h('span',{'class':'dl'},[h('span',{'class':'ck'},['✓']),h('span',{'class':'ell',title:t.n},[t.n])]),
      h('span',{'class':'rmeta'},[proj?null:projBadge(P,t.p),roleBadge(P,t.r),h('span',{'class':'nw'},[t.s+'档'+(t.rw?' · 返工 '+t.rw+' 次':'')]),h('span',{'class':'dtime tn'},[t.u.slice(5)])])]);})
      :[h('div',{'class':'empty'},[empty])])]);}

function errorsView(S,D,P){var n=P.errN;
  return [h('section',{'class':'sec'},[h('div',{'class':'sh'},[h('span',{'class':'ic s'},['!']),h('h2',null,['格式有误']),h('span',{'class':'n s'},[n]),h('span',{'class':'note'},['这些状态卡没有上看板，改好后'+(D.mode==='live'?'下一次检查会自动出现':'重新运行脚本')])]),
    h('div',{'class':'panel'},n?[D.missing.map(function(m){return h('div',{'class':'erow miss'},[h('span',{'class':'epath'},[h('span',{'class':'mtag'},['找不到路径']),m.path]),h('span',{'class':'emsg'},['项目「'+m.name+'」的目录不存在，检查配置里的路径'])]);}),
      P.probs.map(function(e){return openA('erow fp'+(S.sel===e.k?' on':''),'err-'+e.k,e,[h('span',{'class':'epath',title:e.k},[e.short]),h('span',{'class':'emsg'},[e.msg])]);})]
      :[h('div',{'class':'empty'},['没有格式有误的状态卡。'])])])];}

// “选择项目”视图（B63）：列出全部目录存在的项目（顺序同左栏，行不挪位置），每行一个开关，点了立即生效。
// 每行的数是这个项目自己的（隐藏的也照实显示）。目录不存在的项目不在这里（要去改配置，不该藏起来）。
function selectView(S,D,P){var n=D.projects.length,hn=P.hidN;
  return [h('section',{'class':'sec','aria-label':'选择项目'},[h('div',{'class':'sh'},[h('h2',null,['选择项目']),h('span',{'class':'note','data-num':'sel-n'},['显示 '+(n-hn)+' · 隐藏 '+hn]),h('span',{'class':'fx'}),
      h('button',{type:'button','class':'tb','data-act':'showall','aria-disabled':hn?null:'true'},['全部显示'])]),
    h('div',{'class':'snote'},['不想看的项目可以关掉，只影响这台电脑上的这个浏览器。']),
    h('div',{'class':'panel'},n?D.projects.map(function(p){var off=P.hid[p.name]===true,st=P.stat[p.name];
      return h('div',{'class':'srow'+(off?' off':''),'data-k':'sel-'+p.name},[
        h('span',{'class':'sl'},[h('span',{'class':sqc('sq16',p.pi)},[p.pi]),h('span',{'class':'ell',title:p.name},[p.name])]),
        h('span',{'class':'smeta'},[h('span',null,['未完成 '+st.o]),st.w?h('span',{'class':'pill sm w'},['等你决定 '+st.w]):null,
          st.s?h('span',{'class':'pill sm s'},['卡住 '+st.s]):null,st.d?h('span',null,['已完成 '+st.d]):null]),
        h('button',{type:'button','class':'sw',role:'switch','aria-checked':off?'false':'true','aria-label':p.name+'，'+(off?'隐藏':'显示'),'data-act':'hide','data-p':p.name},[
          h('span',{'class':'st'},[off?'隐藏':'显示']),h('i')])]);})
      :[h('div',{'class':'empty'},['还没有项目。'])])])];}

// ---- 详情
function fcell(label,val,o){o=o||{};return h('div',{'class':'fc'},[h('span',{'class':'k'},[label]),h('span',{'class':'v'+(o.cls?' '+o.cls:'')},[o.icon||null,h('span',{'class':'ell',title:o.title||null},[val])]),o.sub?h('span',{'class':'sub'+(o.subRed?' red':'')},[o.sub]):null]);}
function fieldsView(P,d,t){var f=d.fields,fe=d.fieldErr,c=[];
  var bad=function(k){return fcell(k,fe[k]==='缺失'?'缺失':f[k],{cls:'red',sub:fe[k]==='缺失'?'':fe[k],subRed:true});};
  c.push(fe['状态']?bad('状态'):fcell('状态',f['状态'],{icon:ring(f['状态'])}));
  c.push(fe['当前环节']?bad('当前环节'):fcell('当前环节',f['当前环节'],{icon:h('span',{'class':'av'},[ri(P,f['当前环节'])])}));
  c.push(fe['档位']?bad('档位'):fcell('档位',f['档位']+'档',{icon:tier(f['档位'])}));
  if(fe['返工次数'])c.push(bad('返工次数'));else{var rw=parseInt(f['返工次数'],10),hot=rw>=2&&!d.done;c.push(fcell('返工次数',rw+' 次',{cls:hot?'red':rw===0?'mute':'',sub:hot?'达到卡住条件':''}));}
  c.push(fe['更新时间']?bad('更新时间'):fcell('更新时间',f['更新时间'].slice(5),{title:f['更新时间'],sub:d.stale?d.ago.replace('天前','天没更新'):d.ago,subRed:d.stale}));
  // 板块：看板上的任务用卡片所在的板块（项目负责人卡是推断出的开发 / 运营，B53）；不在看板上的卡按岗位查
  var sec=t?t.sec:P.sec[f['当前环节']];c.push(fcell('板块',sec&&sec!=='lead'?sec:'—'));
  return h('div',{'class':'fgrid'},c);}
function tlView(P,d){var last=null,rows=[];
  d.tl.forEach(function(e){if(e.day!==last){last=e.day;rows.push(h('div',{'class':'tsep'},[h('span',null,[e.day]),h('span',{'class':'gline'})]));}
    var tone=e.tone?' '+e.tone:'',k='tl-'+e.k;
    if(e.kind==='hand')rows.push(h('div',{'class':'th fp'+tone,'data-k':k},[h('span',{'class':'hm'},[e.hm]),
      h('span',{'class':'hav'},[h('span',{'class':'av',title:e.a},[ri(P,e.a)]),h('span',{'class':'arr'},['→']),h('span',{'class':'av',title:e.b},[ri(P,e.b)])]),
      h('span',{'class':'htx'},[h('span',{'class':'hwho'},[e.a+' 交给 '+e.b]),h('span',{'class':'htext'},['：'+e.text])])]));
    else if(e.kind==='say')rows.push(h('div',{'class':'ts fp'+tone,'data-k':k},[h('span',{'class':'tsh'},[h('span',{'class':'av m'},[ri(P,e.a)]),h('span',{'class':'who'},[e.a]),
      e.tag?h('span',{'class':'tag'},[e.tag]):null,h('span',{'class':'fx'}),h('span',{'class':'hm'},[e.hm])]),h('span',{'class':'ttext'},[e.text])]));
    else rows.push(h('div',{'class':'tp fp'+tone,'data-k':k},[h('span',{'class':'hm'},[e.hm]),h('span',{'class':'tdot'}),h('span',{'class':'ptext'},[e.text])]));});
  return h('section',{'class':'tl','aria-label':'接力记录'},[h('div',{'class':'tlh'},[h('b',null,['接力记录']),h('span',{'class':'c'},[d.tl.length+' 条']),h('span',{'class':'fx'}),h('span',{'class':'o'},['最新在上'])]),
    h('div',{'class':'tll'},rows.length?rows:[h('div',{'class':'empty'},['状态卡里还没有进展记录。'])])]);}
function locView(D,d){return h('section',{'class':'fsec'},[h('div',{'class':'fsh'},[h('b',null,['文件位置'])]),
  h('div',{'class':'loc'},[h('span',{'class':'mono',title:d.full},[d.rel]),D.mode==='live'?null:h('a',{'class':'tb',href:d.file,target:'_blank',rel:'noopener'},['打开原文件']),
    h('button',{type:'button','class':'tb','data-act':'copy','data-path':d.full},['复制完整路径'])])]);}
function filesView(files){return h('section',{'class':'fsec'},[h('div',{'class':'fsh'},[h('b',null,['同目录文件']),h('span',{'class':'c'},[files.length?files.length+' 个':'']),h('span',{'class':'o'},['只列出，不能打开'])]),
  files.length?h('div',{'class':'flist'},files.map(function(f){return h('div',{'class':'frow'},[h('span',{'class':'fico'}),h('span',{'class':'ell',title:f.name},[f.name]),h('span',{'class':'fx'}),h('span',{'class':'c3'},[f.mt])]);}))
    :h('div',{'class':'empty'},['这个任务文件夹里只有 状态.md。'])]);}
function detailBody(S,D,P,info){var st=S.det||{},d=st.data;
  if(D.mode!=='live'){d=(D.details||{})[S.sel];st={state:d?'ok':'gone'};}
  var out=[h('h2',{'class':'dtitle'},[d?d.n:info.n])];
  if(st.state==='loading'){if(st.skel)out.push(h('div',{'class':'skel'},[h('i'),h('i',{style:'width:40%'}),h('i',{style:'width:92%'}),h('i',{style:'width:84%'})]));return out;}
  if(st.state==='gone'||st.state==='offline'){var gone=st.state==='gone';
    out.push(h('div',{'class':'dstate'},[h('b',null,[gone?'这张状态卡已经不在了':'连接不上本地服务']),
      h('p',null,[gone?'它可能已被删除，或任务文件夹被改名、移走。下一次检查时看板会更新。':'看板服务可能已经停止。重新启动服务后点“重试”；看板仍能看，只是不会自动刷新。']),
      h('div',null,[gone?null:h('button',{type:'button','class':'tb','data-act':'retry'},['重试']),h('button',{type:'button','class':'tb','data-act':'close'},['关闭详情'])])]));return out;}
  if(d.kind==='ok'&&d.wait)out.push(h('div',{'class':'dwait'},[h('span',{'class':'t'},[h('i'),'等你决定']),h('span',{'class':'q'},[d.ask]),h('span',{'class':'h'},['看板只读，请在项目负责人的对话里回复。'])]));
  if(d.stuck)out.push(h('div',{'class':'dstuck'},[h('span',{'class':'ebang'},['!']),'卡住 · '+d.stuck]));
  if(d.errors.length){var rf=d.kind==='readfail';out.push(h('div',{'class':'derr'},[h('b',null,[h('span',{'class':'ebang'},['!']),rf?'读取失败':'格式有误 '+d.errors.length+' 处']),
    d.errors.map(function(t){return h('span',null,[rf?t.replace(/^读取失败：/,''):t]);})]));}
  if(d.kind==='ok'){out.push(fieldsView(P,d,P.task[S.sel]));out.push(tlView(P,d));}
  if(d.kind==='raw'&&d.raw.trim())out.push(h('section',{'class':'fsec'},[h('div',{'class':'fsh'},[h('b',null,['文件原文']),h('span',{'class':'c'},['解析不出字段，按原样显示'])]),h('pre',{'class':'raw'},[d.raw])]));
  if(D.mode==='live'&&d.kind!=='readfail')out.push(filesView(d.files||[]));
  out.push(locView(D,d));return out;}
function detailView(S,D,P,v){var t=P.task[S.sel],info=t||null;
  if(!info)D.problems.forEach(function(e){if(e.k===S.sel)info=e;});
  if(!info){var d0=(S.det&&S.det.data)||(D.details||{})[S.sel];info={p:d0?d0.p:'',n:d0?d0.n:(S.sel.split(/[\\/]/).slice(-2,-1)[0]||'')};}
  return h('aside',{'class':'det',role:v.overlay?'dialog':'complementary','aria-modal':v.overlay?'true':null,'aria-label':'任务详情：'+info.n},[
    h('div',{'class':'dhead'},[!info.p?null:P.hid[info.p]===true?h('span',{'class':'dcrumb nb ell',title:info.p+'（已隐藏）'},[info.p])
        :h('button',{type:'button','class':'dcrumb ell','data-act':'proj','data-p':info.p,title:info.p},[info.p]),info.p?h('span',{'class':'crsep'},['›']):null,
      h('span',{'class':'dname ell',title:info.n},[info.n]),h('button',{type:'button','class':'dx','data-act':'close','aria-label':'关闭详情（Esc）',title:'关闭（Esc）'},[h('i'),h('i')])]),
    h('div',{'class':'dbody','data-k':'dbody'},detailBody(S,D,P,info))]);}

// 整页。v = 和数据无关的显示条件：theme、overlay（详情是否覆盖式）、check（检查状态文字）
function view(S,D,v){var P=prep(D,S.hid),body;
  if(S.view==='overview')body=overview(S,D,P);else if(S.view==='done')body=doneView(S,D,P);else if(S.view==='errors')body=errorsView(S,D,P);else if(S.view==='select')body=selectView(S,D,P);else body=wallView(S,D,P);
  var cur=S.view==='project'?S.proj:{overview:'总览',stages:'按环节',done:'已完成',errors:'格式有误',select:'选择项目'}[S.view];
  var hide=v.overlay&&S.sel?{inert:true,'aria-hidden':'true'}:{};
  // pad：卡片墙末尾留出浮层宽度的空白。详情开着时有；关详情时先把卡片墙滚回去，滚完才去掉（B56，见页面脚本 unpad）
  return h('div',{id:'app','class':'app'+(S.sel?' has-sel':'')+(S.sel||S.pad?' pad':''),'data-view':S.view},[
    sideView(S,D,P,v),railView(S,D,P,v),
    h('main',{'class':'mid',inert:hide.inert,'aria-hidden':hide['aria-hidden']},[
      h('div',{'class':'top'},[S.view==='overview'?h('span',{'class':'crcur'},['全部项目']):[h('button',{type:'button','class':'crumb','data-act':'view','data-v':'overview'},['全部项目']),h('span',{'class':'crsep'},['›']),h('span',{'class':'crcur ell',title:cur},[cur])],
        h('span',{'class':'fx'}),h('span',{'class':'check'},[v.check])]),
      h('div',{'class':'sc','data-k':'sc'},[narrowTop(S,D,P,v),h('div',{'class':'ct'},body)])]),
    S.sel&&v.overlay?h('div',{'class':'scrim','data-act':'close'}):null,
    S.sel?detailView(S,D,P,v):null]);}
"""

# 窄屏项目栏（B48 / B49 原样保留，改成对传入的 .pj-track 工作）：一行放不下时出 ‹ ›，一次翻一屏并对齐到按钮边；有内容的一侧渐隐；
# 选中项和聚焦项自动滚入；名字被截断才出提示（鼠标悬停 0.4 秒出、移开就收；键盘聚焦时一直出）。
PJ_JS = r"""
function pjBar(tr){var b=document.body;var sc=tr.querySelector('.pj-sc'),aL=tr.querySelector('.pj-arr[data-dir="-1"]'),aR=tr.querySelector('.pj-arr[data-dir="1"]'),F=24;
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
tr.addEventListener('focusout',hide);document.addEventListener('keydown',function(e){if(e.key==='Escape')hide();});window.addEventListener('scroll',hide,{passive:true});
var last=b.getAttribute('data-project');
return {sync:function(){upd();var k=b.getAttribute('data-project');if(k!==last){last=k;ensure(sel(),true);}}};}
"""

# 主题：默认浅色、不跟系统；手动选的存在 localStorage 的 soloco-board-theme（只存 light / dark）。
THEME_JS = r"""
function curTheme(){return document.documentElement.getAttribute('data-theme')==='dark'?'dark':'light';}
function setTheme(t){if(t!=='light'&&t!=='dark')t=curTheme()==='dark'?'light':'dark';document.documentElement.setAttribute('data-theme',t);try{localStorage.setItem('__TK__',t);}catch(e){}}
"""

# 页面脚本主体：状态、事件、详情、刷新。
# 状态（视图、选中项目、选中卡、展开的项目、已完成范围）都在内存里；视图、项目、范围三项另存 localStorage 的 soloco-board。
# 被隐藏的项目名（B63）另存 soloco-board-hidden（JSON 数组，只存名字）；读不了或内容坏了当成都不隐藏，存不了时只在本次打开期间有效。
# 服务模式：前台时每 30 秒问 /fingerprint，变了才取 /data，按 key 局部更新并做 FLIP；详情开着时同时重取 /detail。
# 页面不再整页重新加载。prefers-reduced-motion: reduce 时所有动画都不做。
PAGE_JS = r"""(function(){
/*@CORE@*/
/*@PJ@*/
/*@THEME@*/
var D=JSON.parse(document.getElementById('board-data').textContent),LIVE=D.mode==='live',K='__KEY__',HK='__HK__';
var app=document.getElementById('app'),body=document.body;
// 隐藏名单按名字记：新出现的项目默认显示；已经不存在的名字留着不清理（项目可能只是暂时读不到），“全部显示”才清空
function loadHid(){var o=Object.create(null);try{var a=JSON.parse(localStorage.getItem(HK)||'[]');if(Array.isArray(a))a.forEach(function(n){if(typeof n==='string'&&n)o[n]=true;});}catch(e){}return o;}
function saveHid(){try{localStorage.setItem(HK,JSON.stringify(Object.keys(S.hid)));}catch(e){}}
var S={view:'overview',proj:null,sel:null,exp:{},range:'10',pdone:false,det:null,opener:null,pad:false,wsl:{},wuser:{},wto:{},hid:loadHid()},checked=D.now.slice(11),seq=0,pj=null;
var mqO=window.matchMedia('(max-width:1199.98px)'),mqN=window.matchMedia('(max-width:899.98px)'),mqR=window.matchMedia('(prefers-reduced-motion: reduce)');
function hasProj(n){return S.hid[n]!==true&&D.projects.some(function(p){return p.name===n;});}  // 存在而且没被隐藏
try{var s=JSON.parse(localStorage.getItem(K)||'{}')||{};
  if(s.view==='overview'||s.view==='stages'||s.view==='done')S.view=s.view;
  if(typeof s.project==='string'&&s.project!=='全部'&&hasProj(s.project)){S.view='project';S.proj=s.project;}
  if(s.range==='10'||s.range==='7d'||s.range==='today')S.range=s.range;}catch(e){}
function save(){try{localStorage.setItem(K,JSON.stringify({view:S.view==='project'||S.view==='errors'||S.view==='select'?'overview':S.view,project:S.view==='project'?S.proj:'全部',range:S.range}));}catch(e){}}
function vis(){return {theme:curTheme(),overlay:mqO.matches,check:LIVE?'每 30 秒检查一次 · 上次 '+checked:D.stamp};}
// 局部更新时滚动位置不变：morph 只搬节点，滚动一般会留着；浏览器的滚动锚定（scroll anchoring）在卡片换列时会挪滚动条，
// 这里先记下各滚动区和整页的位置，换完再放回去（样式里也关了 overflow-anchor）
function render(){var keep=[].map.call(app.querySelectorAll('.sc,.dbody,.plist,.rlist,.wall,.pj-sc'),function(e){return [e,e.scrollTop,e.scrollLeft];}),wy=window.scrollY,wx=window.scrollX;
  morph(app,view(S,D,vis()));body.setAttribute('data-project',S.view==='project'?projKey(D,S.proj):'p0');
  keep.forEach(function(k){if(app.contains(k[0])){if(k[0].scrollTop!==k[1])k[0].scrollTop=k[1];if(k[0].scrollLeft!==k[2])k[0].scrollLeft=k[2];}});
  if(window.scrollY!==wy||window.scrollX!==wx)window.scrollTo(wx,wy);if(pj)pj.sync();}
function scroller(){return mqN.matches?null:app.querySelector('.sc');}
function toTop(){var sc=scroller();if(sc)sc.scrollTop=0;[].forEach.call(app.querySelectorAll('.wall'),function(w){w.scrollLeft=0;});}  // 换视图 / 换项目：回到顶部、卡片墙回到最左
// 进“选择项目”先关掉详情：宽屏的详情浮层会盖住右边的开关和“全部显示”，鼠标点不到（别的视图里行和卡片本来就是用来开详情的，不关）
function go(v){if(v==='select'&&S.sel)close();S.view=v;S.pad=false;if(v!=='project')S.proj=null;save();render();toTop();}
function pick(p){S.pad=false;if(!p){S.proj=null;if(S.view==='project')S.view='overview';}else{S.view='project';S.proj=p;}save();render();toTop();}
function fixState(){if(S.view==='project'&&!hasProj(S.proj)){S.view='overview';S.proj=null;}}
// 隐藏名单变了之后（点开关，或别的标签页改了）：正选中的项目被隐藏就回总览；开着的详情属于“刚被隐藏”的项目就关掉。
// 用 ?card= 直接打开的隐藏项目的卡不受影响：它的项目不是这一次才被隐藏的。
function ownerOf(k){var i;for(i=0;i<D.tasks.length;i++)if(D.tasks[i].k===k)return D.tasks[i].p;for(i=0;i<D.problems.length;i++)if(D.problems[i].k===k)return D.problems[i].p;return '';}
function hidChanged(old){var o=S.sel?ownerOf(S.sel):'';if(S.view==='project'&&!hasProj(S.proj)){fixState();save();}
  if(o&&S.hid[o]===true&&old[o]!==true)close();else render();}
// FLIP：fn 前后量 .fp[data-k] 的位置和 [data-num] 的数字
function flip(fn){if(mqR.matches||!app.animate){fn();return;}var R={},N={},els=app.querySelectorAll('.fp[data-k]'),i,r,k,el;
  for(i=0;i<els.length;i++){r=els[i].getBoundingClientRect();if(r.width||r.height)R[els[i].getAttribute('data-k')]=r;}
  els=app.querySelectorAll('[data-num]');for(i=0;i<els.length;i++)N[els[i].getAttribute('data-num')]=els[i].textContent;
  fn();
  els=app.querySelectorAll('.fp[data-k]');
  for(i=0;i<els.length;i++){el=els[i];k=el.getAttribute('data-k');r=el.getBoundingClientRect();if(!r.width&&!r.height)continue;
    if(R[k]){var dx=R[k].left-r.left,dy=R[k].top-r.top;if(Math.abs(dx)+Math.abs(dy)>1)el.animate([{transform:'translate('+dx+'px,'+dy+'px)'},{transform:'none'}],{duration:280,easing:'cubic-bezier(.2,.8,.2,1)'});}
    else el.animate([{opacity:0,transform:'translateY(-4px)'},{opacity:1,transform:'none'}],{duration:240,easing:'ease-out'});}
  els=app.querySelectorAll('[data-num]');for(i=0;i<els.length;i++){el=els[i];k=el.getAttribute('data-num');
    if(k in N&&N[k]!==el.textContent)el.animate([{opacity:.3,transform:'translateY(4px)'},{opacity:1,transform:'none'}],{duration:200,easing:'ease-out'});}}
function urlCard(){try{return new URLSearchParams(location.search).get('card');}catch(e){return null;}}
function dropUrlCard(){try{var q=new URLSearchParams(location.search);if(!q.has('card'))return;q.delete('card');q=q.toString();
  history.replaceState(history.state,'',location.pathname+(q?'?'+q:'')+location.hash);}catch(e){}}
function loadDetail(path,refresh){if(!LIVE)return;var my=++seq;
  if(!refresh){S.det={path:path,state:'loading'};setTimeout(function(){if(my===seq&&S.det&&S.det.state==='loading'){S.det.skel=true;render();}},150);}
  fetch('/detail?path='+encodeURIComponent(path),{cache:'no-store'}).then(function(r){if(r.status===404)return null;if(!r.ok)throw new Error(String(r.status));return r.json();})
  .then(function(d){if(my!==seq||S.sel!==path)return;var nd=d?{path:path,state:'ok',data:d}:{path:path,state:'gone'};
    if(refresh)flip(function(){S.det=nd;render();});else{S.det=nd;render();}})
  .catch(function(){if(my!==seq||S.sel!==path)return;if(!refresh){S.det={path:path,state:'offline'};render();}});}
function byKey(k){if(!k)return null;var els=app.querySelectorAll('[data-k]');for(var i=0;i<els.length;i++)if(els[i].getAttribute('data-k')===k)return els[i];return null;}
function shown(el){return !!(el&&el.getClientRects().length);}
// 打开前记下各卡片墙的横向位置（wsl），关闭时滚回去。wuser 记哪面墙在详情开着时被用户自己滚过，判断见下面“用户滚动”一段。
// 关闭的滚回还没走完（pad 还在）又打开：沿用那次关闭要回到的位置（wto），不在半路重新记。
function wallPos(){var o={};[].forEach.call(app.querySelectorAll('.wall'),function(w){o[w.getAttribute('data-k')]=w.scrollLeft;});return o;}
function open(path,el,restore){var was=S.sel;if(urlCard()!==path)dropUrlCard();
  if(!was){var cur=wallPos(),k;if(S.pad){for(k in S.wto)cur[k]=S.wto[k];}S.wsl=cur;S.wuser={};S.wto={};padSeq++;}
  S.sel=path;S.pad=true;S.opener=el?el.getAttribute('data-k'):null;
  if(was!==path)loadDetail(path,false);render();
  var det=app.querySelector('.det'),db=app.querySelector('.dbody'),ov=mqO.matches,rm=mqR.matches||restore;
  if(was!==path&&db)db.scrollTop=0;
  if(!rm&&det&&det.animate){if(!was)det.animate(ov?[{transform:'translateX(24px)',opacity:0},{transform:'none',opacity:1}]:[{opacity:0},{opacity:1}],{duration:ov?220:150,easing:'cubic-bezier(.2,.8,.2,1)'});
    else if(was!==path&&db)db.animate([{opacity:.35},{opacity:1}],{duration:150,easing:'ease-out'});}
  if(ov){var x=app.querySelector('.dx');if(x)x.focus({preventScroll:true});}
  if(!mqN.matches){var c=byKey('card-'+path);if(!shown(c))c=el&&app.contains(el)&&shown(el)?el:null;if(c)reveal(c,det,rm);}}
// 详情浮在中间内容上（B54）：选中卡被浮层挡住时，卡片墙横向滚到卡露在浮层左边（留 12px），必要时中间纵向滚到卡完整可见
// 浮层的最终左边：打开时有 translateX 入场动画，getBoundingClientRect 会算上位移，这里用不受 transform 影响的 offsetLeft
function detLeft(det){var x=det.offsetLeft;return typeof x==='number'?app.getBoundingClientRect().left+x:det.getBoundingClientRect().left;}
function reveal(c,det,rm){var b=rm?'auto':'smooth',r=c.getBoundingClientRect(),w=c.closest('.wall'),sc=scroller(),dx=0,dy=0,wr,sr;
  if(w){wr=w.getBoundingClientRect();dx=revealDelta(r.left,r.right,wr.left,det?Math.min(wr.right,detLeft(det)-12):wr.right);}
  if(sc&&sc.contains(c)){sr=sc.getBoundingClientRect();dy=revealDelta(r.top,r.bottom,sr.top+8,sr.bottom-8);}
  if(Math.abs(dx)>=1){var to=Math.max(0,Math.min(w.scrollLeft+dx,w.scrollWidth-w.clientWidth));if(Math.abs(to-w.scrollLeft)>=1){prog(w,to);w.scrollTo({left:to,behavior:b});}}
  if(Math.abs(dy)>=1)sc.scrollTo({top:sc.scrollTop+dy,behavior:b});}
// 卡片墙末尾空白占的宽度（::after 的宽 + 列间距）；窄屏空白不显示，宽度算不出就当 0
function padW(w){if(!window.getComputedStyle)return 0;var a=parseFloat(window.getComputedStyle(w,'::after').width);return a>0?a+(parseFloat(window.getComputedStyle(w).columnGap)||0):0;}
// 关详情（B56）：每面卡片墙滚回打开前的位置（打开期间用户自己滚过就留在原处），都不超过去掉空白后的最右处；
// 滚完再去掉空白，横向滚动范围恢复，画面不跳。减少动态效果时直接回去。纵向不动。
var padSeq=0;
function unpad(){if(!S.pad)return;var tok=++padSeq,rm=mqR.matches,left=0,timer=0;
  function fin(){if(tok!==padSeq||S.sel||!S.pad)return;clearTimeout(timer);S.pad=false;render();}
  [].forEach.call(app.querySelectorAll('.wall'),function(w){var k=w.getAttribute('data-k'),cur=w.scrollLeft,max=Math.max(0,w.scrollWidth-w.clientWidth-padW(w)),
      to=(k in S.wsl)&&!S.wuser[k]?S.wsl[k]:cur;to=Math.min(to,max);S.wto[k]=to;
    if(Math.abs(to-cur)<1)return;
    if(rm){w.scrollLeft=to;return;}
    // 打开时的自动滚动可能还在走：先原地停住（instant），再平滑滚回，免得浏览器带着原来的速度先往右冲一段再折回
    prog(w,to);w.scrollTo({left:cur,behavior:'instant'});left++;w.addEventListener('scrollend',function on(){w.removeEventListener('scrollend',on);if(--left<=0)fin();});w.scrollTo({left:to,behavior:'smooth'});});
  if(!left)fin();else timer=setTimeout(fin,900);}  // 没有 scrollend 事件的浏览器靠兜底计时
function close(){if(!S.sel)return;var path=S.sel,det=app.querySelector('.det'),inP=det&&det.contains(document.activeElement),ov=mqO.matches;
  S.sel=null;S.det=null;seq++;dropUrlCard();render();unpad();
  if(!(inP||ov))return;var o=byKey(S.opener);
  if(!shown(o)){o=null;var as=app.querySelectorAll('[data-path]');for(var i=0;i<as.length;i++)if(as[i].tagName==='A'&&as[i].getAttribute('data-path')===path&&shown(as[i])){o=as[i];break;}}
  if(!o){o=app.querySelector('.ct');if(o)o.setAttribute('tabindex','-1');}
  if(o){var y=window.scrollY,sc=scroller(),t=sc?sc.scrollTop:0;try{o.focus({preventScroll:true});}catch(e){o.focus();}
    if(window.scrollY!==y)window.scrollTo(window.scrollX,y);if(sc&&sc.scrollTop!==t)sc.scrollTop=t;}}
function jump(to){var el=app.querySelector('#sec-'+to);if(!el)return;var sc=scroller(),b=mqR.matches?'auto':'smooth';
  if(sc)sc.scrollTo({top:el.getBoundingClientRect().top-sc.getBoundingClientRect().top+sc.scrollTop-16,behavior:b});
  else window.scrollTo({top:el.getBoundingClientRect().top+window.pageYOffset-12,behavior:b});
  try{el.focus({preventScroll:true});}catch(e){}}
function copy(btn){var full=btn.getAttribute('data-path');function done(t){btn.textContent=t;setTimeout(function(){btn.textContent='复制完整路径';},1500);}
  try{navigator.clipboard.writeText(full).then(function(){done('已复制 ✓');},function(){done('复制不了，请手动选取');});}catch(e){done('复制不了，请手动选取');}}
document.addEventListener('click',function(e){var t=e.target.closest&&e.target.closest('[data-act]');if(!t||!app.contains(t))return;var act=t.getAttribute('data-act');
  if(act==='open'){if(e.defaultPrevented||e.button!==0||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;e.preventDefault();open(t.getAttribute('data-path'),t);return;}
  if(t.disabled)return;
  if(act==='view')go(t.getAttribute('data-v'));
  else if(act==='proj')pick(t.getAttribute('data-p'));
  else if(act==='exp'){var p=t.getAttribute('data-p');S.exp[p]=!S.exp[p];render();}
  else if(act==='close')close();
  else if(act==='theme'){setTheme(t.getAttribute('data-t'));render();}
  else if(act==='range'){S.range=t.getAttribute('data-r');save();render();}
  else if(act==='pdone'){S.pdone=!S.pdone;render();if(S.pdone){var ps=app.querySelector('#sec-pdone');if(ps)ps.scrollIntoView({block:'nearest',behavior:mqR.matches?'auto':'smooth'});}}
  else if(act==='jump')jump(t.getAttribute('data-to'));
  else if(act==='retry'&&S.sel){loadDetail(S.sel,false);render();}
  else if(act==='hide'){var hn=t.getAttribute('data-p'),old=Object.create(null),hk;for(hk in S.hid)old[hk]=true;
    if(S.hid[hn]===true)delete S.hid[hn];else S.hid[hn]=true;saveHid();hidChanged(old);}
  else if(act==='showall'){if(t.getAttribute('aria-disabled')==='true')return;S.hid=Object.create(null);saveHid();render();}
  else if(act==='copy')copy(t);});
// 别的标签页改了隐藏名单：这边立刻跟上（同一个网址才共用存储）
window.addEventListener('storage',function(e){if(e&&e.key!=null&&e.key!==HK)return;var old=S.hid;S.hid=loadHid();hidChanged(old);});
document.addEventListener('keydown',function(e){if(e.key!=='Escape'||!S.sel)return;e.preventDefault();close();});
// ---- 用户滚动（B56 返工 2）：详情开着时，卡片墙“真的滚了”而且“是用户滚的”才记 wuser。
// 1. 用户操作只“预备”（arm），不直接算：横向滚轮 / Shift 滚轮（之后 400ms）、焦点在墙里按方向键 / Home / End / PageUp / PageDown（600ms）、
//    在墙上按下鼠标或触控笔（按住期间 + 松开后 150ms，拖滚动条就在这段里）、手指按在墙上（按住期间 + 抬起后 1.5 秒惯性）、
//    按 Tab（所有墙 600ms，焦点移到被挡住的卡时浏览器会滚墙）。
//    点一下空白处、按下滚动条不拖、Shift 滚轮但没滚动，都只有预备、没有滚动，不算。
// 2. 程序自己发起的滚动（打开时把卡滚出来、关闭时滚回）记成 prog（目标位置），进行中的 scroll 事件一律不算；
//    滚完（scrollend）时位置不是目标、而且 1.5 秒内有过用户操作（或还按着），说明中途被用户接管，算用户滚过。
//    用户操作不直接结束 prog：比如墙已经到头时按方向键，程序的滚动还会继续走，不能把它算成用户的。
// 3. 预备期间、没有 prog 时墙发生 scroll，记 wuser。
var WS={};
function wsOf(k){return WS[k]||(WS[k]={arm:0,last:0,down:false,to:null,t:0});}
function armed(s){return s.down||Date.now()<=s.arm;}
function wallKey(e){var w=e.target&&e.target.closest&&e.target.closest('.wall');return w&&app.contains(w)?w.getAttribute('data-k'):null;}
function prog(w,to){var s=wsOf(w.getAttribute('data-k'));s.to=to;clearTimeout(s.t);s.t=setTimeout(function(){s.to=null;},1500);}  // 没有 scrollend 的浏览器靠兜底计时结束
function arm(e,ms){var k=wallKey(e);if(!k)return;var s=wsOf(k),n=Date.now();s.last=n;s.arm=Math.max(s.arm,n+ms);}
function press(e){var k=wallKey(e);if(k){var s=wsOf(k);s.down=true;s.last=Date.now();}}
app.addEventListener('wheel',function(e){if(e.deltaX!==0||e.shiftKey)arm(e,400);},{passive:true});
app.addEventListener('keydown',function(e){if(/^(ArrowLeft|ArrowRight|Home|End|PageUp|PageDown)$/.test(e.key))arm(e,600);});
// Tab 把焦点移到墙里被挡住的卡时，浏览器会把墙滚过去：Tab 按下时所有墙都预备（焦点可能从墙外进来）
document.addEventListener('keydown',function(e){if(e.key!=='Tab')return;var n=Date.now();[].forEach.call(app.querySelectorAll('.wall'),function(w){var s=wsOf(w.getAttribute('data-k'));s.last=n;s.arm=Math.max(s.arm,n+600);});});
app.addEventListener('pointerdown',function(e){if(e.pointerType!=='touch')press(e);});
app.addEventListener('touchstart',press,{passive:true});
function release(ms){return function(){var n=Date.now();for(var k in WS)if(WS[k].down){WS[k].down=false;WS[k].last=n;WS[k].arm=Math.max(WS[k].arm,n+ms);}};}
document.addEventListener('pointerup',release(150));document.addEventListener('pointercancel',release(150));
document.addEventListener('touchend',release(1500));document.addEventListener('touchcancel',release(1500));
app.addEventListener('scroll',function(e){var w=e.target;if(!S.sel||!w||!w.classList||!w.classList.contains('wall'))return;var s=wsOf(w.getAttribute('data-k'));
  if(s.to===null&&armed(s))S.wuser[w.getAttribute('data-k')]=true;},true);
app.addEventListener('scrollend',function(e){var w=e.target;if(!w||!w.classList||!w.classList.contains('wall'))return;var k=w.getAttribute('data-k'),s=wsOf(k);
  if(s.to===null)return;if(S.sel&&Math.abs(w.scrollLeft-s.to)>1&&(s.down||Date.now()-s.last<1500))S.wuser[k]=true;s.to=null;clearTimeout(s.t);},true);
function onMq(){render();}
[mqO,mqN].forEach(function(m){if(m.addEventListener)m.addEventListener('change',onMq);else if(m.addListener)m.addListener(onMq);});
render();
var tr=app.querySelector('.pj-track');if(tr)pj=pjBar(tr);
var want=urlCard();if(want)open(want,null,true);
if(location.hash)try{history.replaceState(history.state,'',location.pathname+location.search);}catch(e){}
if(LIVE){var busy=false,last=Date.now();
  function hhmm(){var d=new Date();return ('0'+d.getHours()).slice(-2)+':'+('0'+d.getMinutes()).slice(-2);}
  function update(nd){flip(function(){D=nd;fixState();render();});if(S.sel)loadDetail(S.sel,true);}
  function check(){if(document.hidden||busy)return;busy=true;
    fetch('/fingerprint',{cache:'no-store'}).then(function(r){return r.ok?r.text():null;}).then(function(t){t=t&&t.trim();checked=hhmm();
      if(t&&(t!==D.fp||Date.now()-last>600000))return fetch('/data',{cache:'no-store'}).then(function(r){return r.ok?r.json():null;}).then(function(nd){if(nd){last=Date.now();update(nd);}});
      render();}).then(function(){busy=false;},function(){busy=false;});}
  setInterval(check,__POLL__);
  document.addEventListener('visibilitychange',function(){if(!document.hidden)check();});}
})();"""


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
    waiting = [c for c in good if wait_info(c)[0]]
    stuck = [c for c in good if not wait_info(c)[0] and stuck_reasons(c, now, stale_days)]
    print(f"已生成：{OUTPUT_PATH}")
    print(f"状态卡 {len(cards)} 张：正常 {len(good)}，格式有误 {len(bad)}")
    print(f"等你决定 {len(waiting)}，卡住 {len(stuck)}")
    for m in missing:
        print(f"找不到项目路径，已跳过：{m.path}")
    if args.open:
        open_in_browser(OUTPUT_PATH)


if __name__ == "__main__":
    main()

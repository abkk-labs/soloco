#!/usr/bin/env python3
"""按看板设计稿 demo（Board.dc.html 里的 data() 函数，设计稿不进仓库）的数据生成四套测试状态卡。

    python3 board/测试/生成测试数据.py

生成到 board/测试/数据/<normal|empty|done|crowded|mixed>/，每套带一个 config.json：
    python3 board/build.py --config board/测试/数据/normal/config.json --now "2026-12-07 21:23"

任务文件夹名用“序号-任务名”，让读取顺序和 demo 的数据顺序一致（看板按文件夹名决定同分时的先后）；
格式有误的状态卡沿用 demo 里的路径，因为“格式有误”区会显示路径后 3 段。
mixed 不来自 demo：开发卡和运营卡混在一起，看板“按环节”分“开发”“运营”两组（B34）。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "数据"

ROLES = ["项目负责人", "产品经理", "设计师", "架构师", "工程师", "测试", "运维"]
NAMES = ["首页消息流", "订阅推送改版", "告警规则导出", "口径字典导出", "消息已读回执", "登录态续期", "指标血缘图", "报表权限分级",
         "推送灰度发布", "夜间模式", "导出任务排队", "搜索联想", "数据核对脚本", "埋点补齐", "图片懒加载", "离线包更新", "崩溃日志上报",
         "配置中心迁移", "多语言文案抽取", "消息回调幂等", "用户画像标签", "活动页模板", "权限缓存失效", "日志脱敏", "接口限流"]
LONG = "把旧版报表导出从同步改成异步队列，并补齐失败重试、进度通知和超过 50 万行时的分片下载"
LONG2 = "首页消息流在弱网下的骨架屏、重试与离线缓存策略统一"
ASKS = ["设计稿定稿，选 A 还是 B", "是否先只接 MySQL，Hive 放到下个迭代", "上线时间定在周四晚还是周日早",
        "要不要顺带把旧接口下线？下线会影响 3 个内部报表，需要提前通知数据组，另外运维那边要多留一个回滚窗口",
        "预算超出 20%，继续还是砍掉导出 PDF"]
TIERS = ["小", "中", "大"]


def pad(n: int) -> str:
    return f"{n:02d}"


def T(p, n, s, r, st, rw, ask, u):
    return {"项目": p, "任务": n, "档位": s, "当前环节": r, "状态": st, "返工次数": str(rw or 0), "等你决定": ask or "无", "更新时间": u}


def card_text(fields: dict[str, str | None], omit: tuple[str, ...] = ()) -> str:
    lines = ["---"] + [f"{k}: {v}" for k, v in fields.items() if k not in omit] + ["---", "", "测试数据：对应设计稿 demo。", ""]
    return "\n".join(lines)


def data(sc: str):
    if sc == "empty":
        return ["Meadow", "Birch"], [], [], []
    if sc == "done":
        tasks = [T("Birch" if i % 2 else "Meadow", NAMES[i], TIERS[i % 3], "运维", "已完成", 1 if i % 4 == 1 else 0, "",
                   f"2026-12-{pad(7 - i // 2)} {pad(18 - i % 8)}:{pad(i * 7 % 60)}") for i in range(14)]
        return ["Meadow", "Birch"], tasks, [], []
    if sc == "crowded":
        pj = ["Meadow", "Birch 数据中台二期 · 指标治理与口径统一子项目", "Summit", "Driftwood"]
        dist = [2, 4, 3, 2, 23, 7, 1]
        tasks = []
        i = 0
        for ri, k in enumerate(dist):
            for _ in range(k):
                p = pj[(i * 7 + ri) % 4]
                n = LONG if i == 13 else LONG2 if i == 20 else NAMES[i % len(NAMES)] + ("（二期）" if i >= len(NAMES) else "")
                st, rw, ask, day = "进行中", 0, "", 7 - (i % 3)
                if i % 9 == 2:
                    st, ask = "等你决定", ASKS[(i // 9) % len(ASKS)]
                elif i % 7 == 3:
                    st, rw = "返工中", 2 + (i % 2)
                elif i % 11 == 6:
                    day = 1 + (i % 3)
                elif i % 4 == 1:
                    st = "待开始"
                elif i % 5 == 0:
                    st, rw = "返工中", 1
                tasks.append(T(p, n, TIERS[(i * 5) % 3], ROLES[ri], st, rw, ask, f"2026-12-0{day} {pad(9 + (i * 3) % 11)}:{pad((i * 13) % 60)}"))
                i += 1
        for k in range(26):
            tasks.append(T(pj[k % 4], NAMES[(k + 5) % len(NAMES)], TIERS[k % 3], "运维", "已完成", 1 if k % 5 == 2 else 0, "",
                           f"2026-12-0{7 - (k % 6)} {pad(10 + k % 9)}:{pad(k * 11 % 60)}"))
        errors = [(pj[k % 4], f"2026-12-0{1 + k % 7}-{'MBSD'[k % 4]}{pad(k + 20)}-{NAMES[(k * 3) % len(NAMES)]}", k % 8) for k in range(12)]
        return pj, tasks, errors, [("官网", "官网")]
    if sc == "mixed":
        tasks = [
            T("Summit", "首页消息流", "中", "工程师", "进行中", 0, "", "2026-12-07 10:00"),
            T("Summit", "夜间模式", "小", "设计师", "返工中", 2, "", "2026-12-07 15:30"),
            T("Summit", "数据源接入规范", "中", "项目负责人", "等你决定", 0, "是否先只接 MySQL，Hive 放到下个迭代", "2026-12-07 09:45"),
            T("Marble", "新人引导私信", "小", "用户运营", "进行中", 0, "", "2026-12-07 11:20"),
            T("Marble", "周末长文选题", "中", "内容运营", "等你决定", 0, "两个选题选哪个", "2026-12-07 16:05"),
            T("Marble", "年末抽奖活动", "大", "活动运营", "返工中", 2, "", "2026-12-06 18:00"),
            T("Marble", "渠道转化周报", "小", "数据运营", "待开始", 0, "", "2026-12-02 09:00"),
            T("Marble", "评论区巡查", "小", "审核", "进行中", 1, "", "2026-12-07 20:10"),
            T("Marble", "活动规则校对", "小", "审核", "进行中", 0, "", "2026-12-07 13:40"),
            T("Marble", "社群欢迎语", "小", "用户运营", "已完成", 0, "", "2026-12-06 17:00"),
            T("Summit", "埋点规范", "小", "运维", "已完成", 0, "", "2026-12-05 19:30"),
        ]
        return ["Summit", "Marble"], tasks, [("Marble", "2026-12-06-O09-错写岗位", 5)], []
    tasks = [
        T("Meadow", "首页消息流", "大", "产品经理", "待开始", 0, "", "2026-12-07 10:00"),
        T("Meadow", "订阅推送改版", "中", "设计师", "等你决定", 0, "设计稿定稿，选 A 还是 B", "2026-12-07 16:20"),
        T("Birch", "告警规则导出", "中", "架构师", "进行中", 0, "", "2026-12-01 09:30"),
        T("Birch", "口径字典导出", "小", "工程师", "返工中", 2, "", "2026-12-07 11:05"),
        T("Meadow", "消息已读回执", "中", "工程师", "进行中", 1, "", "2026-12-07 18:40"),
        T("Meadow", "登录态续期", "小", "工程师", "进行中", 0, "", "2026-12-06 14:10"),
        T("Birch", "指标血缘图", "大", "工程师", "待开始", 0, "", "2026-12-05 09:00"),
        T("Birch", "报表权限分级", "中", "测试", "返工中", 1, "", "2026-12-07 15:02"),
        T("Meadow", "推送灰度发布", "中", "运维", "进行中", 0, "", "2026-12-07 12:30"),
        T("Birch", "数据源接入规范", "中", "项目负责人", "等你决定", 0, "是否先只接 MySQL，Hive 放到下个迭代", "2026-12-07 09:45"),
        T("Meadow", "夜间模式", "小", "设计师", "进行中", 0, "", "2026-12-06 20:15"),
        T("Birch", "导出任务排队", "小", "测试", "待开始", 0, "", "2026-12-07 11:20"),
        T("Meadow", "启动页改版", "中", "运维", "已完成", 0, "", "2026-12-06 17:00"),
        T("Birch", "字段注释同步", "小", "运维", "已完成", 1, "", "2026-12-05 10:12"),
        T("Meadow", "埋点规范", "小", "运维", "已完成", 0, "", "2026-12-01 19:30"),
    ]
    return ["Meadow", "Birch"], tasks, [("Meadow", "2026-12-06-M09-搜索联想", 0)], []


def error_text(project: str, kind: int) -> str:
    """生成会触发 demo 里第 kind 条错误信息的状态卡。"""
    base = T(project, "测试任务", "中", "工程师", "进行中", 0, "", "2026-12-06 10:00")
    if kind == 0:
        base["档位"] = "中等"
    elif kind == 1:
        return card_text(base, omit=("当前环节",))
    elif kind == 2:
        base["更新时间"] = "12月6日"
    elif kind == 3:
        base["状态"] = "暂停"
    elif kind == 4:
        base["返工次数"] = "两次"
    elif kind == 5:
        base["当前环节"] = "前端"
    elif kind == 6:
        return ""
    elif kind == 7:
        return card_text(base, omit=("项目", "任务"))
    return card_text(base)


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    for sc in ["normal", "empty", "done", "crowded", "mixed"]:
        root = OUT / sc
        projects, tasks, errors, missing = data(sc)
        for p in projects:
            (root / p).mkdir(parents=True, exist_ok=True)
        for seq, t in enumerate(tasks):
            folder = root / t["项目"] / f"{seq:03d}-{t['任务'][:16]}"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "状态.md").write_text(card_text(t), encoding="utf-8")
        for p, name, kind in errors:
            folder = root / p / name
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "状态.md").write_text(error_text(p, kind), encoding="utf-8")
        config = {"stale_days": 3, "projects": [{"name": p, "path": p} for p in projects] + [{"name": n, "path": path} for n, path in missing]}
        (root / "config.json").write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"{sc}: 任务 {len(tasks)}，格式有误 {len(errors)}，找不到路径 {len(missing)}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Windows 开机自启的两件事，给 安装.ps1 调用（B23，Windows 未实测）：

    python win_task.py xml --python <pythonw.exe> --port 8787 --log <日志> --user <域\\用户名>
        打印要注册到“任务计划程序”的任务 XML（只含 ASCII，非 ASCII 字符写成 &#x..; 字符引用，
        这样 PowerShell 按什么编码读输出都不会乱码）。安装.ps1 拿它调 Register-ScheduledTask -Xml。

    pythonw win_task.py run --port 8787 --log <日志>
        任务的实际动作：把输出写进日志，在本进程里启动 serve.py；服务退出（端口被占用、配置读不了、
        意外出错）就记一行，30 秒后再起，效果对齐 macOS 版 launchd 的 KeepAlive + ThrottleInterval 30。
        用 pythonw.exe 运行，不弹命令行窗口；pythonw 没有控制台，所以日志必须自己写文件。

端口规则和 macOS 版 安装.sh 一致：1024–65535 的整数，不能以 0 开头。
"""

from __future__ import annotations

import argparse
import re
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Callable
from xml.sax.saxutils import escape

TASK_NAME = "SoloCoBoard"
BOARD_DIR = Path(__file__).resolve().parent.parent
SERVE = BOARD_DIR / "serve.py"
RESTART_DELAY = 30
_PORT = re.compile(r"[1-9][0-9]{0,4}")


def valid_port(text: str) -> bool:
    return bool(_PORT.fullmatch(text)) and 1024 <= int(text) <= 65535


def quote_arg(arg: str) -> str:
    """按 Windows 命令行规则给一个参数加引号（CommandLineToArgvW / MSVC 运行库的解析规则）。"""
    if arg and not any(c in arg for c in ' \t"'):
        return arg
    out, slashes = ['"'], 0
    for c in arg:
        if c == "\\":
            slashes += 1
            continue
        if c == '"':
            out.append("\\" * (slashes * 2 + 1) + '"')
        else:
            out.append("\\" * slashes + c)
        slashes = 0
    out.append("\\" * (slashes * 2) + '"')
    return "".join(out)


def _x(text: str) -> str:
    return escape(text).encode("ascii", "xmlcharrefreplace").decode("ascii")


def task_xml(pythonw: str, port: str, log: str, user: str, launcher: str | None = None,
             workdir: str | None = None) -> str:
    """当前用户登录时启动、只用当前用户权限（不需要管理员）的计划任务。"""
    if not valid_port(port):
        raise ValueError(f"端口必须是 1024–65535 的整数：{port}")
    launcher = launcher or str(Path(__file__).resolve())
    workdir = workdir or str(BOARD_DIR)
    args = " ".join(quote_arg(a) for a in [launcher, "run", "--port", port, "--log", log])
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>{_x("SoloCo 进度看板：登录后在后台启动 board/serve.py（只监听 127.0.0.1）")}</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{_x(user)}</UserId>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{_x(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>999</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{_x(quote_arg(pythonw))}</Command>
      <Arguments>{_x(args)}</Arguments>
      <WorkingDirectory>{_x(workdir)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def run(port: str, log: str, serve_main: Callable[[list[str]], None] | None = None,
        sleep: Callable[[float], None] = time.sleep, max_runs: int | None = None) -> None:
    """一直运行看板服务；退出了就记日志、等 30 秒再起。max_runs 只给测试用。"""
    log_path = Path(log)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    stream = open(log_path, "a", encoding="utf-8", buffering=1)  # 行缓冲：日志随写随见
    sys.stdout = sys.stderr = stream
    if serve_main is None:
        sys.path.insert(0, str(BOARD_DIR))
        import serve  # noqa: E402
        serve_main = serve.main
    runs = 0
    while max_runs is None or runs < max_runs:
        runs += 1
        print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] 任务计划程序启动看板服务")
        try:
            serve_main(["--port", port])
            print("看板服务退出了")
        except SystemExit as e:  # serve.py 端口用不了、配置读不了时用 sys.exit(文字) 退出
            if e.code not in (None, 0):
                print(e.code)
        except Exception:  # noqa: BLE001 —— 任何意外都要记下来并重启，不能让任务就此停掉
            traceback.print_exc()
        if max_runs is not None and runs >= max_runs:
            break
        print(f"{RESTART_DELAY} 秒后重新启动")
        sleep(RESTART_DELAY)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SoloCo 看板 Windows 开机自启辅助脚本")
    sub = parser.add_subparsers(dest="cmd", required=True)
    px = sub.add_parser("xml", help="打印计划任务 XML")
    px.add_argument("--python", required=True, help="pythonw.exe 的绝对路径")
    px.add_argument("--port", required=True)
    px.add_argument("--log", required=True)
    px.add_argument("--user", required=True, help="当前用户，形如 电脑名\\用户名")
    pr = sub.add_parser("run", help="任务的实际动作：运行看板服务，退出后 30 秒重启")
    pr.add_argument("--port", required=True)
    pr.add_argument("--log", required=True)
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if not valid_port(args.port):
        print(f"端口必须是 1024–65535 的整数：{args.port}", file=sys.stderr)
        return 1
    if args.cmd == "xml":
        sys.stdout.write(task_xml(args.python, args.port, args.log, args.user))
        return 0
    run(args.port, args.log)
    return 0


if __name__ == "__main__":
    sys.exit(main())

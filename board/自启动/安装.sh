#!/bin/bash
# 把看板服务（board/serve.py）设为登录后自动启动：当前用户的 LaunchAgent，不需要管理员权限。
# 可重复运行：已装过会先卸掉旧的再装。用法：bash board/自启动/安装.sh
# 指定 Python：PYTHON=/绝对路径/python3 bash board/自启动/安装.sh（默认用 PATH 里的 python3）
# 指定端口：SOLOCO_PORT=9000 bash board/自启动/安装.sh（默认 8787，须是 1024–65535 的整数）
# 不读通用的 PORT：很多终端早就设了 PORT=3000 之类，会让不带参数的安装悄悄换端口
# 演练：DRY_RUN=1 bash board/自启动/安装.sh 只把要生成的 plist 打印出来，不写文件、不动已装的服务（只认 1，0 或空值按真实安装）
set -euo pipefail

LABEL="com.soloco.board"
PORT="${SOLOCO_PORT:-8787}"
BOARD_DIR="$(cd "$(dirname "$0")/.." && pwd -P)"
SERVE="$BOARD_DIR/serve.py"
PY="${PYTHON:-$(command -v python3 || true)}"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/soloco-board.log"
DOMAIN="gui/$(id -u)"

[ -n "$PY" ] && [ -x "$PY" ] || { echo "找不到 python3，用 PYTHON=/绝对路径/python3 指定" >&2; exit 1; }
case "$PY" in /*) ;; *) echo "PYTHON 必须是绝对路径：$PY" >&2; exit 1 ;; esac
[ -f "$SERVE" ] || { echo "找不到 $SERVE" >&2; exit 1; }
# 端口校验放在动任何东西之前：不合法就退出，已装的服务原样保留。
# 只收纯数字且不以 0 开头，避免 08 这类写法被当成八进制或和实际端口对不上。
case "$PORT" in ''|0*|*[!0-9]*) echo "SOLOCO_PORT 必须是 1024–65535 的整数：$PORT" >&2; exit 1 ;; esac
[ "${#PORT}" -le 5 ] && [ "$PORT" -ge 1024 ] && [ "$PORT" -le 65535 ] || { echo "SOLOCO_PORT 必须是 1024–65535 的整数：$PORT" >&2; exit 1; }

if [ "${DRY_RUN:-}" = "1" ]; then
  PLIST="$(mktemp -t soloco-board-plist)"
  trap 'rm -f "$PLIST"' EXIT
else
  mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
  # 先卸掉旧的（没装过就跳过）。标签固定，所以换端口重装时旧端口的服务也会被卸掉，不会留两个。
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
fi

# 生成 plist：XML 手写并转义，再用 plutil 校验。
# 不用 plistlib：有的 Homebrew Python 的 pyexpat 和系统 libexpat 不匹配，导入就报错。
"$PY" - "$PLIST" "$LABEL" "$PY" "$SERVE" "$BOARD_DIR" "$LOG" "$PORT" <<'PYEOF'
import sys
from xml.sax.saxutils import escape
plist, label, py, serve, workdir, log, port = sys.argv[1:]
# 每次启动先在日志里写一行时间，方便看出是什么时候（重新）拉起的
start = 'echo "[$(date "+%Y-%m-%d %H:%M:%S")] launchd 启动看板服务"; exec "$0" "$@"'
s = lambda v: f"<string>{escape(v)}</string>"
args = "".join(s(a) for a in ["/bin/sh", "-c", start, py, serve, "--port", port])
env = "".join(f"<key>{k}</key>{s(v)}" for k, v in [("PYTHONUNBUFFERED", "1"), ("PYTHONIOENCODING", "utf-8"), ("LANG", "en_US.UTF-8")])
xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
<key>Label</key>{s(label)}
<key>ProgramArguments</key><array>{args}</array>
<key>WorkingDirectory</key>{s(workdir)}
<key>RunAtLoad</key><true/>
<key>KeepAlive</key><true/>
<key>ThrottleInterval</key><integer>30</integer>
<key>ProcessType</key><string>Background</string>
<key>StandardOutPath</key>{s(log)}
<key>StandardErrorPath</key>{s(log)}
<key>EnvironmentVariables</key><dict>{env}</dict>
</dict>
</plist>
"""
with open(plist, "w", encoding="utf-8") as f:
    f.write(xml)
PYEOF
plutil -lint "$PLIST" >/dev/null || { echo "生成的 plist 有误：$PLIST" >&2; exit 1; }

if [ "${DRY_RUN:-}" = "1" ]; then
  cat "$PLIST"
  exit 0
fi

launchctl enable "$DOMAIN/$LABEL"
launchctl bootstrap "$DOMAIN" "$PLIST"

echo "已安装：$PLIST"
echo "Python：$PY"
echo "服务：${SERVE}（端口 ${PORT}，只监听 127.0.0.1）"  # 用 ${} 括起来：非 UTF-8 语言环境下 bash 会把全角括号当成变量名的一部分
echo "日志：$LOG"
echo "访问：http://127.0.0.1:$PORT/"
echo "端口被占用时（日志里出现 Address already in use），用 SOLOCO_PORT=其他端口 重新运行本脚本"

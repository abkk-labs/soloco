#!/bin/bash
# 停掉看板自启动服务并删除 LaunchAgent。可重复运行。日志 ~/Library/Logs/soloco-board.log 保留。
set -euo pipefail
LABEL="com.soloco.board"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"

if launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then
  launchctl bootout "$DOMAIN/$LABEL"
  echo "已停止服务：$LABEL"
else
  echo "服务没在运行：$LABEL"
fi
if [ -f "$PLIST" ]; then
  rm -f "$PLIST"
  echo "已删除：$PLIST"
else
  echo "没有 plist：$PLIST"
fi

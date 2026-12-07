#!/usr/bin/env bash
# 把 SoloCo 的 7 位员工链接到 AI 工具的技能目录。
# 员工仓库是正本，技能目录里只放链接，改正本即生效。
#
# 用法：
#   scripts/link-skills.sh                    链接到 Claude Code（~/.claude/skills）
#   scripts/link-skills.sh <技能目录>          链接到其他工具的技能目录
set -euo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"
target="${1:-$HOME/.claude/skills}"
mkdir -p "$target"

for dir in "$repo"/soloco-*/; do
  name="$(basename "$dir")"
  link="$target/$name"
  if [ -e "$link" ] && [ ! -L "$link" ]; then
    echo "跳过 $name：$link 已存在且不是链接，请手动处理"
    continue
  fi
  ln -sfn "${dir%/}" "$link"
  echo "已链接 $name -> ${dir%/}"
done

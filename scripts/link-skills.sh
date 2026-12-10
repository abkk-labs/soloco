#!/usr/bin/env bash
# 把 SoloCo 的员工链接到 AI 工具的技能目录。
# 员工仓库是正本，技能目录里只放链接，改正本即生效。
#
# 用法：
#   scripts/link-skills.sh                              链接全部 12 位员工到 Claude Code（~/.claude/skills）
#   scripts/link-skills.sh <技能目录>                    链接到其他工具的技能目录
#   scripts/link-skills.sh --only lead,qa               只链接列出的员工
#   scripts/link-skills.sh --only lead,qa <技能目录>     两者组合
#
# --only 写岗位短名，逗号分隔。两个板块共 12 位：
#   开发板块 lead、pm、designer、architect、engineer、qa、ops（lead 两个板块共用）；运营板块 user、content、campaign、data、review。
# 写错岗位名时报错并列出可用名字，以非 0 退出，一个都不链接。
# 目标已存在且不是链接时跳过并提示，不覆盖。
set -euo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"

# 打印头部注释里从“用法：”开始、到第一个空注释行为止的那段。
usage() {
  awk '/^# 用法：/{on=1} on&&/^#$/{exit} on{sub(/^# ?/, ""); print}' "$0"
}

# --only 的值像目录（带 / 或以 ~ . 开头）时，多半是漏写了岗位名。
check_only_value() {
  case "$1" in
    */*|~*|.*)
      echo "错误：--only 后面要先写岗位名，再写技能目录，例如 --only lead,qa ~/.codex/skills" >&2
      echo "现在 --only 后面跟的是“$1”，看起来是目录，是不是漏写了岗位名？" >&2
      exit 2
      ;;
  esac
}

only=""
target=""
while [ $# -gt 0 ]; do
  case "$1" in
    --only)
      if [ $# -lt 2 ] || [ -z "$2" ]; then
        echo "错误：--only 后面要写岗位名，例如 --only lead,qa" >&2
        exit 2
      fi
      check_only_value "$2"
      only="$2"
      shift 2
      ;;
    --only=*)
      only="${1#--only=}"
      if [ -z "$only" ]; then
        echo "错误：--only 后面要写岗位名，例如 --only lead,qa" >&2
        exit 2
      fi
      check_only_value "$only"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    -*)
      echo "错误：不认识的参数 $1" >&2
      usage >&2
      exit 2
      ;;
    *)
      if [ -n "$target" ]; then
        echo "错误：只能指定一个技能目录，多出来的是 $1" >&2
        exit 2
      fi
      target="$1"
      shift
      ;;
  esac
done
target="${target:-$HOME/.claude/skills}"

# 可用岗位：仓库里每个 soloco-*/ 目录去掉前缀。
available=""
for dir in "$repo"/soloco-*/; do
  name="$(basename "$dir")"
  available="$available ${name#soloco-}"
done
available="${available# }"

# 要链接的岗位：不带 --only 时是全部；带了就先全部校验，有错就整体退出。
selected=""
if [ -z "$only" ]; then
  selected="$available"
else
  bad=""
  IFS=',' read -r -a wanted <<< "$only"
  for role in ${wanted[@]+"${wanted[@]}"}; do
    role="$(printf '%s' "$role" | tr -d '[:space:]')"
    [ -z "$role" ] && continue
    case " $available " in
      *" $role "*)
        case " $selected " in
          *" $role "*) ;;
          *) selected="${selected:+$selected }$role" ;;
        esac
        ;;
      *) bad="${bad:+$bad、}$role" ;;
    esac
  done
  if [ -n "$bad" ]; then
    echo "错误：没有这些岗位：$bad" >&2
    echo "可用岗位：$(echo "$available" | sed 's/ /、/g')" >&2
    echo "没有链接任何员工。" >&2
    exit 1
  fi
  if [ -z "$selected" ]; then
    echo "错误：--only 里没有岗位名，例如 --only lead,qa" >&2
    exit 2
  fi
fi

mkdir -p "$target"

for role in $selected; do
  name="soloco-$role"
  src="$repo/$name"
  link="$target/$name"
  if [ -e "$link" ] && [ ! -L "$link" ]; then
    echo "跳过 $name：$link 已存在且不是链接，请手动处理"
    continue
  fi
  ln -sfn "$src" "$link"
  echo "已链接 $name -> $src"
done

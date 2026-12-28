#!/usr/bin/env bash
# dev-workflow 的安裝入口。在要使用的專案裡執行；說明見 README.md。
#
#   install.sh --target claude-project|codex-project|claude-user|codex-user [--project <專案>] [--replace]
#   install.sh --dest <任意 Skill 目錄> [--replace]
#   install.sh --check       只看裝在哪裡、版本與舊連結，不改任何檔
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
PYTHON="${PYTHON:-python3}"
usage() { sed -n '4,6s/^#  *//p' "$HERE/install.sh"; }

case "${1:-}" in
  "") usage >&2; exit 64 ;;
  -h|--help) usage; exit 0 ;;
  --uninstall)
    echo "沒有 --uninstall：用 --check 看裝在哪裡與舊連結，再照 README「移除」自己刪" >&2
    exit 64 ;;
esac
command -v "$PYTHON" >/dev/null 2>&1 || { echo "找不到 $PYTHON：需要 Python 3.9 以上，或用 PYTHON=<路徑> 指定" >&2; exit 2; }
exec "$PYTHON" -B "$HERE/.claude/skills/dev-workflow/scripts/devflow.py" install "$@"

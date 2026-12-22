#!/bin/bash
# 校验 announce-intent.sh 注入内容不超过 hook 输出上限，防被 CC 截断。
# CC 判定口径 = JS 字符串 .length（UTF-16 code units），非字节、非 token。
# 2000 leaves room for the conversation-wide rules only; coding rules belong in
# watcher/skills/coding/SKILL.md. Claude Code itself caps one output at 10000.
# Measure the complete stdout, including its trailing newline.
# 每次改 announce-intent.sh 后、提交前跑一遍：过不了不许提交。
set -euo pipefail

CEILING=2000
DIR="$(cd "$(dirname "$0")" && pwd)"
ANNOUNCE="$DIR/../watcher/hooks/announce-intent.sh"

if [ ! -f "$ANNOUNCE" ]; then
  echo "❌ 找不到 announce-intent.sh: $ANNOUNCE"
  exit 2
fi

OUTFILE=$(mktemp)
trap 'rm -f "$OUTFILE"' EXIT

for PLATFORM in claude codex; do
  # The hook treats any argument other than `codex` as Claude Code.
  echo '{"prompt":"x"}' | PLUGIN_DATA= bash "$ANNOUNCE" "$PLATFORM" > "$OUTFILE" 2>/dev/null

  # 优先 node 量真实 .length（UTF-16 code units）；无 node 退 python3 的 utf-16 计数；都没有才退 wc -m。
  if command -v node >/dev/null 2>&1; then
    LEN=$(node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>process.stdout.write(String(s.length)))' < "$OUTFILE")
  elif command -v python3 >/dev/null 2>&1; then
    LEN=$(python3 -c 'import sys; s=sys.stdin.read(); print(len(s.encode("utf-16-le"))//2)' < "$OUTFILE")
  else
    echo "⚠️ 无 node/python3，退回 wc -m（有 emoji 时会低估，announce 正文禁 emoji 以保准）"
    LEN=$(wc -m < "$OUTFILE" | tr -d ' ')
  fi

  if [ "$LEN" -eq 0 ]; then
    echo "❌ announce 的 $PLATFORM 版输出为空"
    exit 1
  fi
  if [ "$LEN" -gt "$CEILING" ]; then
    echo "❌ announce 的 $PLATFORM 版注入 $LEN 字符 > 上限 $CEILING —— 编码规则放 watcher/skills/coding/SKILL.md，这里只留每个对话都用得上的。"
    exit 1
  fi
  echo "✅ announce 的 $PLATFORM 版注入 $LEN 字符 ≤ 上限 $CEILING"
done

#!/usr/bin/env bash
# End-to-end runner for the custom_sql PRD flow. Absolute paths only so it is
# immune to shell cwd resets. Writes the full --json result to OUT.
set -uo pipefail

BASE=$(cd -- "$(dirname -- "$0")" && pwd) || exit 3
PY=$BASE/.venv/bin/python
OUT=${1:-$BASE/e2e_result.json}

export DEMO_TOOL_PROFILE=local_report
export DEMO_AUTO_PUBLISH=true

cd "$BASE" || exit 3

"$PY" -m chatbi_demo_agent \
  "连上PRD数据库，统计近七天不同检查模态下的检查单数量和报告单数量，用折线图进行展示" \
  --json --profile local_report >"$OUT" 2>"$OUT.err"
echo "run_exit=$?"
echo "out_bytes=$(wc -c <"$OUT")"
echo "err_tail:"; tail -c 400 "$OUT.err"

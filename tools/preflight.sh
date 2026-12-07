#!/usr/bin/env bash
# 提交前的 **60 秒预检**（2026-12-07 用户裁定 A③）：只跑"最容易等到门禁才红"的那几类，
# 把返工提前到提交之前。**不替代**票档 / 全量档，也不改任何判据——它是同一批断言的快速入口。
#
# 为什么是这五类：xing-ganning 那单的 4 轮返工全部落在这里——
#   ① 出厂价值表 / 学习池（加武将忘登记、幽灵条目）
#   ② 内置剧本可胜（出厂奖励池一变，固定种子真打输）
#   ③ 泄漏 / 可见性登记（新公开通道没登记）
#   ④ 【杀】族站点登记（新判族站点没登记）
#   ⑤ 47 条金录像（引擎被改坏的唯一便宜探测器）
#
# 用法：bash tools/preflight.sh
set -uo pipefail
cd "$(dirname "$0")/.."

PY=".venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "FAIL: 找不到 $PY（先建虚拟环境，见 tests/run_all.sh 的提示）"
  exit 1
fi

fail=0
run() {
  echo "== $* =="
  "$@" || fail=1
}

run "$PY" -m pytest -q \
  tests/test_script_growth.py \
  tests/test_script_content.py \
  tests/test_m5_no_leak.py \
  tests/test_card_family_sites.py
run bash tools/check_goldens.sh

if [ "$fail" -eq 0 ]; then
  echo "PASS: 预检全绿（票档照常由提交 hook 跑；全量档按批次 / 夜间由用户点名）"
else
  echo "FAIL: 预检有红——先修，别再走到门禁"
fi
exit "$fail"

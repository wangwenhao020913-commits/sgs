#!/usr/bin/env bash
# 校验 AGENTS.md 存在且保留了必守的两段骨架。
# 「每次改动都必须 commit」与「禁止出现 git commit」两条互相打架的历史钉子都已按
# 用户 2026-12-02 裁定 R1/R5 撤掉：本文件只核骨架，不再规定提交措辞。
set -euo pipefail
cd "$(dirname "$0")/.."

fail=0
if [ ! -f AGENTS.md ]; then
  echo "FAIL: AGENTS.md 不存在"
  fail=1
fi

if ! grep -q "## 流程" AGENTS.md; then
  echo "FAIL: 缺少「## 流程」段（流程的唯一口径）"
  fail=1
fi

if ! grep -q "## 注意事项" AGENTS.md; then
  echo "FAIL: 缺少「## 注意事项」段"
  fail=1
fi

if ! grep -q "## Agent skills" AGENTS.md; then
  echo "FAIL: 缺少「## Agent skills」段"
  fail=1
fi

if [ "$fail" -eq 0 ]; then
  echo "PASS: AGENTS.md 校验通过（流程 / 注意事项 / Agent skills 三段齐全）"
fi
exit "$fail"

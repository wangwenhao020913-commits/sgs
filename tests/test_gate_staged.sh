#!/usr/bin/env bash
# 门禁分级器（用户 2026-12-02 裁定 R4-B + 2026-12-13 裁定 A）：**只有会改运行时行为的
# 改动进票档**——引擎 / 数据 / 接入层走 `run_all.sh --tier`；`src/sgs/**` 与 `tests/**`
# 的任何改动**并跑 static 档**（手工冻结清单 + 测试文件覆盖自检）；纯前端、文档、其余工具
# 跳过；未登记的顶层目录回落到全量。用临时 git 仓库 + stub 命令验证，不跑真实门禁。
set -euo pipefail
# 门禁 hook 会导出 GIT_DIR / GIT_WORK_TREE / GIT_INDEX_FILE（linked worktree）。本文件用
# `git -C "$tmp"` 操作临时仓库；GIT_INDEX_FILE 是**相对当前 cwd** 解析的，不隔离就会把
# `add` / `reset` 打到本仓库的暂存区（真踩过：hook 跑门禁时暂存区被 reset）。先清掉。
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_PREFIX GIT_OBJECT_DIRECTORY
unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_COMMON_DIR GIT_NAMESPACE
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

mkdir -p "$tmp/tools/sgs_web/static" "$tmp/tests" "$tmp/src/sgs/engine" "$tmp/开发文档"
cp "$ROOT/tools/gate-staged.sh" "$tmp/tools/gate-staged.sh"

# 族表桩：engine 档登记一个测试文件；其余档为空。真跑只记录 `$*`。
cat > "$tmp/tests/run_all.sh" <<'STUB'
if [ "${1:-}" = "--list-tier" ]; then
  [ "${2:-}" = "engine" ] && echo "tests/test_engine_stub.py"
  exit 0
fi
echo "full $*" >> "$MARKER"
STUB
: > "$tmp/tests/test_engine_stub.py"

git -C "$tmp" init -q
git -C "$tmp" config user.email test@example.com
git -C "$tmp" config user.name test

fail=0
marker="$tmp/marker"
run_in_tmp() {
  ( cd "$tmp" && MARKER="$marker" bash tools/gate-staged.sh "$@" )
}

stage() { # $@ = 要暂存的路径
  git -C "$tmp" read-tree --empty
  local p
  for p in "$@"; do
    mkdir -p "$tmp/$(dirname "$p")"
    : > "$tmp/$p"
    git -C "$tmp" add "$p"
  done
}

expect() { # $1 = 期望分类，其余 = 路径
  local want="$1"
  shift
  stage "$@"
  local got
  got="$(run_in_tmp --classify)"
  [ "$got" = "$want" ] || { echo "FAIL: $* 应分到 $want，实际 $got"; fail=1; }
}

# 1) 分类
expect "tier:engine,static" src/sgs/engine/game.py
expect "tier:engine,static" tests/test_engine_stub.py
expect "tier:static" tests/example.py          # 未登记的测试文件：只跑 static（覆盖自检红）
expect "skip" tools/sgs_web/static/table.js    # 纯前端交人验收
expect "skip" 开发文档/04-AI与交互设计.md
expect "skip" README.md
expect "full" some-new-top-dir/x.py            # 未登记顶层目录：fail-closed

# 2) dry-run 与实际命令
stage src/sgs/engine/game.py
dry="$(run_in_tmp --dry-run)"
grep -q 'run_all.sh --quiet --tier engine --tier static' <<<"$dry" || { echo "FAIL: 引擎档 + static 的 dry-run 不对：$dry"; fail=1; }

stage some-new-top-dir/x.py
dry="$(run_in_tmp --dry-run)"
[ "$dry" = "bash tests/run_all.sh --quiet" ] || { echo "FAIL: 全量档 dry-run 不对：$dry"; fail=1; }

stage README.md
[ "$(run_in_tmp --dry-run)" = "skip" ] || { echo "FAIL: skip dry-run 不是 skip"; fail=1; }

# 3) 执行：引擎档只跑该档；skip 不碰任何命令
: > "$marker"
stage src/sgs/engine/game.py
run_in_tmp --run "门禁 hook" >/dev/null
grep -qx 'full --quiet --tier engine --tier static' "$marker" || { echo "FAIL: 引擎档执行没跑 run_all --tier engine --tier static"; fail=1; }

: > "$marker"
stage tools/sgs_web/static/table.js
out="$(run_in_tmp --run "门禁 hook")"
grep -q '跳过' <<<"$out" || { echo "FAIL: skip 执行没有跳过文案"; fail=1; }
[ ! -s "$marker" ] || { echo "FAIL: skip 执行碰了命令"; fail=1; }

# 4) 失败透出：run_all 的失败摘要必须原样打出来，门禁必须失败
cat > "$tmp/tests/run_all.sh" <<'STUB'
if [ "${1:-}" = "--list-tier" ]; then
  [ "${2:-}" = "engine" ] && echo "tests/test_engine_stub.py"
  exit 0
fi
echo "full $*" >> "$MARKER"
echo "FAIL  test_demo.sh"
echo "FAIL: 演示失败"
exit 1
STUB
: > "$marker"
stage src/sgs/engine/game.py
if out="$(run_in_tmp --run "门禁 hook" 2>&1)"; then
  echo "FAIL: 票档失败时门禁没有失败"; fail=1
fi
grep -q 'FAIL  test_demo.sh' <<<"$out" || { echo "FAIL: run_all 失败摘要没有透出"; fail=1; }
grep -q '门禁失败' <<<"$out" || { echo "FAIL: 失败路径没有门禁失败文案"; fail=1; }

if [ "$fail" -eq 0 ]; then
  echo "PASS: gate-staged 分级与执行命令符合预期"
fi
exit "$fail"

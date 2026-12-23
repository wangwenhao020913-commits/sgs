#!/usr/bin/env bash
# 提交门禁的分级器（用户 2026-12-02 裁定 R4-B；口径在 `AGENTS.md`「流程」第 8 条）。
#
# 只有**会改变运行时行为**的改动才需要门禁：
#
# - 引擎 / 数据面（`src/sgs/**`、`tests/replays/`）      → `run_all.sh --tier engine|content`
# - 接入层（`tools/sgs_web/*.py`、`tools/ai_eval/*` …） → `--tier web`
# - **`src/sgs/**` / `tests/**` 的任何改动**             → **并跑 `--tier static`**
#   （手工冻结清单审计：主公技清单、减上限调用点……；测试文件改 / 新增也走它——
#   `tests/test_gate_tiers.sh` 的覆盖自检要求每个测试文件都登记票档，否则当场红）
# - **纯前端 / 文档 / 其余工具**                          → **跳过**
#   （前端与视觉交人验收：AGENTS.md 流程第 5/6 条）
# - **未登记的顶层目录** → 全量档（fail-closed：新目录的作者先把它登记进族表）
#
# 票档的族表**只住 `tests/run_all.sh` 一处**：本脚本判断"一个被改的测试文件属于哪档"时
# 调 `run_all.sh --list-tier <档>`，不抄第二份表。
#
# 用法：
#   bash tools/gate-staged.sh --classify            # 打印 tier:<档>[,<档>] / full / skip
#   bash tools/gate-staged.sh --dry-run             # 打印将要跑的命令
#   bash tools/gate-staged.sh --run [标签]          # 真跑
set -euo pipefail
ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT"

staged="$(git -c core.quotePath=false diff --cached --name-only)"

# ---- 路径 → 风险面 -------------------------------------------------------
# 只有**登记过的**路径能给票档；认不出来的一律 full。
face_of() {
  case "$1" in
    src/sgs/data/*) echo content ;;
    src/sgs/engine/* | src/sgs/skills/* | src/sgs/state/* | src/sgs/effects/* | \
      src/sgs/resolution/* | src/sgs/timing/* | src/sgs/script/* | src/sgs/agents/* | \
      src/sgs/*.py)
      echo engine
      ;;
    tools/sgs_web/*.py | tools/ai_eval/* | tools/sgs_batch/*) echo web ;;
    tests/replays/*) echo content ;;
    tests/*) tier_of_test "$1" ;;
    # 纯前端 / 文档 / 与运行时无关的工具：跳过（前端交人验收）。
    tools/* | docs/* | 开发文档/* | skills/* | pic/* | packaging/* | examples/* | \
      参考资料/* | .github/* | *.md | README.md | NOTICE | LICENSE | SECURITY.md | \
      CONTRIBUTING.md | CODE_OF_CONDUCT.md | .gitignore | .gitattributes)
      echo skip
      ;;
    # 其余一律 fail-closed：`src/` 下新增的子包、新的顶层目录都走全量档。
    *) echo full ;;
  esac
}

# 被改的测试文件属于哪一票档：族表在 `tests/run_all.sh`（唯一真源）。哪档都不在 ⇒ 跳过。
declare -A TIER_FILES=()
tier_files() {
  if [ -z "${TIER_FILES[$1]+set}" ]; then
    TIER_FILES[$1]="$(bash "$ROOT/tests/run_all.sh" --list-tier "$1" 2>/dev/null || true)"
  fi
  printf '%s\n' "${TIER_FILES[$1]}"
}

tier_of_test() {
  local file="$1" tier
  for tier in engine web content; do
    if tier_files "$tier" | grep -qxF "$file"; then
      echo "$tier"
      return 0
    fi
  done
  echo skip
}

# ---- 汇总：full 压过一切；否则给票档（可并集）；什么都没有就 skip ----
classify() {
  local file face
  local has_full=0
  local has_static=0
  local code=()
  while IFS= read -r file; do
    [ -n "$file" ] || continue
    # 用户 2026-12-13 裁定 A：`src/sgs/**` / `tests/**` 的改动都并跑静态冻结清单档。
    case "$file" in
      src/sgs/* | tests/*) has_static=1 ;;
    esac
    face="$(face_of "$file")"
    case "$face" in
      full) has_full=1 ;;
      skip) ;;
      *) code+=("$face") ;;
    esac
  done <<<"$staged"

  if [ "$has_full" -eq 1 ]; then
    echo full
    return 0
  fi
  if [ "$has_static" -eq 1 ]; then
    code+=(static)
  fi
  if [ "${#code[@]}" -gt 0 ]; then
    echo "tier:$(printf '%s\n' "${code[@]}" | sort -u | paste -sd, -)"
    return 0
  fi
  echo skip
}

run_tiers() {
  local label="$1" tiers="$2" tier
  local args=()
  while IFS= read -r tier; do
    [ -n "$tier" ] || continue
    args+=(--tier "$tier")
  done <<<"$(printf '%s' "$tiers" | tr ',' '\n')"
  echo "$label：跑票档 $tiers（bash tests/run_all.sh --quiet ${args[*]}）……"
  if bash tests/run_all.sh --quiet "${args[@]}"; then
    echo "$label：票档通过（全量档在合并提交时跑）。"
  else
    echo "$label：门禁失败（票档），本次提交被拒。"
    echo "  修好之后再提交。红了一定不能提交；绿了也只代表票档绿，合并前仍要全量。"
    echo "  确要提交未过门禁的状态，用 --no-verify（纪律见 AGENTS.md「流程」第 8 条）。"
    return 1
  fi
}

run_full() {
  local label="$1"
  echo "$label：跑 bash tests/run_all.sh --quiet（全量档，本机实测 ≈8 分钟）……"
  if bash tests/run_all.sh --quiet; then
    echo "$label：通过（全量档）。"
  else
    echo "$label：门禁失败（全量档），本次提交被拒。"
    echo "  修好之后再提交。确要提交未过门禁的状态，用 --no-verify。"
    return 1
  fi
}

mode="${1:---run}"
case "$mode" in
  --classify)
    classify
    ;;
  --dry-run)
    case "$(classify)" in
      full) echo "bash tests/run_all.sh --quiet" ;;
      tier:*)
        tiers="$(classify)"
        tiers="${tiers#tier:}"
        printf 'bash tests/run_all.sh --quiet'
        for t in $(printf '%s' "$tiers" | tr ',' ' '); do
          printf ' --tier %s' "$t"
        done
        printf '\n'
        ;;
      skip) echo "skip" ;;
    esac
    ;;
  --run)
    label="${2:-门禁 hook}"
    verdict="$(classify)"
    case "$verdict" in
      full) run_full "$label" ;;
      tier:*) run_tiers "$label" "${verdict#tier:}" ;;
      skip) echo "$label：本次改动不需要门禁（跳过：纯前端 / 文档 / 测试文件本身）。" ;;
      *)
        echo "内部错误：classify 返回了未知档 '$verdict'" >&2
        exit 2
        ;;
    esac
    ;;
  *)
    echo "用法：bash tools/gate-staged.sh [--classify|--dry-run|--run [标签]]" >&2
    exit 2
    ;;
esac

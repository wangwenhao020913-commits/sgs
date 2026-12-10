#!/usr/bin/env bash
# 票档族表（ADR-030）：票档必须是**全量档的真子集**，统计类**不进票档**，未登记的档名 /
# 未登记的路径一律 fail-closed。
#
# 判据：
#   1) 五个票档都能展开，且每个登记的文件真实存在、都在 `tests/` 下；
#   2) 票档 ⊆ 全量档：票档里的每个文件都在全量档的收集集合里（`find tests -name 'test_*.py'`）；
#   3) 统计类不在任何票档里（它们留在全量档、独立成片、上限 600 s）；
#   4) 未知档名 ⇒ 非零退出（**不许**静默按全量跑，也不许静默跑空）；
#   5) `gate-staged.sh` 按裁定 R4-B 分级：引擎 / 数据 / 接入层进各自票档；`src/sgs/**` 与
#      `tests/**` 的任何改动**并跑 static 档**；纯前端、文档、其余工具跳过（前端交人验收），
#      未登记的顶层目录回落到 full。
#   6) **覆盖自检**（用户 2026-12-13 裁定 A）：每个 `tests/test_*.py` 必须被某票档覆盖，或
#      显式登记为「仅全量档」（`FULL_ONLY`）。两条既存红（主公技清单 / 减上限调用点）正是
#      手工冻结清单、只因不在票档里而漂移到最后才发现；新加测试文件忘了登记 ⇒ 这里当场红。
set -euo pipefail
# hook 会导出 GIT_*（linked worktree）；本文件用 `git -C "$tmp"`，不隔离就会打到本仓暂存区。
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_PREFIX GIT_OBJECT_DIRECTORY
unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_COMMON_DIR GIT_NAMESPACE
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUN_ALL="$ROOT/tests/run_all.sh"
TIERS=(engine web ui content static)
fail=0
bad() {
  echo "FAIL: $*"
  fail=1
}

# ---- 1) 展开 + 文件存在 + 都在 tests/ 下 ----
declare -A TIER_LIST=()
for tier in "${TIERS[@]}"; do
  if ! out="$(bash "$RUN_ALL" --list-tier "$tier")"; then
    bad "票档 $tier 展开失败"
    continue
  fi
  [ -n "$out" ] || bad "票档 $tier 是空的"
  TIER_LIST[$tier]="$out"
  while IFS= read -r f; do
    [ -f "$ROOT/$f" ] || bad "票档 $tier 登记了不存在的文件：$f"
    case "$f" in
      tests/*) ;;
      *) bad "票档 $tier 出现 tests/ 之外的文件：$f" ;;
    esac
  done <<<"$out"
done

# ---- 2) 票档 ⊆ 全量档 ----
mapfile -t all_files < <(cd "$ROOT" && find tests -name 'test_*.py' | sort)
[ "${#all_files[@]}" -gt 0 ] || bad "全量档一个测试文件都没枚举到"
# 成员判定读**一份**字符串而不是 `printf | grep -q`：grep 命中即关管道，`pipefail` 下
# printf 会拿到 SIGPIPE、整条管道因此报假失败（本票实跑撞到过一次）。
all_joined="$(printf '%s\n' "${all_files[@]}")"
for tier in "${TIERS[@]}"; do
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    grep -qxF "$f" <<<"$all_joined" ||
      bad "票档 $tier 的 $f 不在全量档的收集集合里（票档必须是子集，不许新造判据）"
  done <<<"${TIER_LIST[$tier]:-}"
done

# ---- 3) 统计类不进票档 ----
STATS=(tests/test_heuristic_ai.py tests/test_all_ai_games.py)
for heavy in "${STATS[@]}" tests/test_fuzz.py tests/test_determinism.py; do
  for tier in "${TIERS[@]}"; do
    if grep -qxF "$heavy" <<<"${TIER_LIST[$tier]:-}"; then
      bad "$heavy 出现在票档 $tier（统计类 / 慢族只留全量档）"
    fi
  done
done

# ---- 4) 未知档名 fail-closed ----
if bash "$RUN_ALL" --list-tier bogus >/dev/null 2>&1; then
  bad "未知档名 --list-tier bogus 没有失败"
fi
if bash "$RUN_ALL" --tier bogus --quiet >/dev/null 2>&1; then
  bad "未知档名 --tier bogus 没有失败（静默按全量 / 跑空都不行）"
fi

# ---- 5) gate-staged.sh 按风险面给票档（临时仓库；只跑 --classify，不跑门禁的 Python 阶段） ----
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/tools" "$tmp/tests" "$tmp/src/sgs/engine" "$tmp/src/sgs/data" \
  "$tmp/tools/sgs_web/static" "$tmp/开发文档"
cp "$ROOT/tools/gate-staged.sh" "$tmp/tools/gate-staged.sh"
cp "$RUN_ALL" "$tmp/tests/run_all.sh"
# 族表里登记的每个文件都造一个空壳（`--list-tier` 只展开、不跑，空文件足够）
for tier in "${TIERS[@]}"; do
  while IFS= read -r f; do
    mkdir -p "$tmp/$(dirname "$f")"
    : >"$tmp/$f"
  done <<<"${TIER_LIST[$tier]:-}"
done
git -C "$tmp" init -q
git -C "$tmp" config user.email test@example.com
git -C "$tmp" config user.name test

classify_of() { # $@ = 要暂存的路径
  # 清空暂存区：临时仓库还没有任何提交，`git reset` 会因没有 HEAD 而失败。
  git -C "$tmp" read-tree --empty
  for p in "$@"; do
    mkdir -p "$tmp/$(dirname "$p")"
    : >"$tmp/$p"
    git -C "$tmp" add "$p"
  done
  ( cd "$tmp" && bash tools/gate-staged.sh --classify )
}

expect() { # $1 = 期望，其余 = 路径
  local want="$1"
  shift
  local got
  got="$(classify_of "$@")"
  [ "$got" = "$want" ] || bad "$* 应分到 $want，实际 $got"
}

expect "tier:engine,static" src/sgs/engine/game.py
expect "tier:engine,static" src/sgs/skills/active.py
expect "tier:engine,static" tests/test_hero_catalog.py
expect "tier:content,static" src/sgs/data/heroes.json
expect "tier:web" tools/sgs_web/projection.py
# 测试文件本身：显式登记票档的跑那一档 + static；没登记的只跑 static（覆盖自检当场红）
expect "tier:engine,static" tests/test_engine_exchange.py
expect "tier:static" tests/test_web_static.py
expect "tier:static" tests/test_fuzz.py
expect "tier:static" tests/test_identity.py
# 纯前端 / 文档 / 其它工具 / 无关仓根文件 ⇒ 跳过（R4-B）
expect "skip" tools/sgs_web/static/table.js
expect "skip" tools/pool_census.py
expect "skip" AGENTS.md
expect "skip" 开发文档/05-测试与验证策略.md
expect "skip" README.md
# 引擎改动只按引擎档跑（前端不再并进来）
expect "tier:engine,static" src/sgs/engine/game.py tools/sgs_web/static/table.js
# 未登记的顶层目录仍然 fail-closed
expect "full" some-new-top-dir/x.py

# ---- 6) 覆盖自检：每个测试文件必须被某票档覆盖，或登记为「仅全量档」（2026-12-13 裁定 A） ----
# 两条既存红（`test_identity` 的主公技清单 / `test_maxlife_decrease` 的减上限调用点）都是
# 手工冻结清单型审计，只因不在任何票档里，漂移要到全量档才被发现。这里把「新加一个
# `tests/test_*.py` 却忘了登记票档」变成当场红：要么归票档，要么在下面的存量清单里写明
# 它只留全量档（**新增文件不许往这里加**；确有理由的，在清单上方写清楚）。
covered_joined=""
for tier in "${TIERS[@]}"; do
  covered_joined+="${TIER_LIST[$tier]:-}"$'\n'
done
for freeze in tests/test_identity.py tests/test_maxlife_decrease.py; do
  grep -qxF "$freeze" <<<"${TIER_LIST[static]:-}" ||
    bad "冻结清单 $freeze 不在 static 票档（手工冻结清单的漂移会重新变成全量档才发现）"
done
FULL_ONLY=$(cat <<'EOF'
tests/test_acceptance_seed.py
tests/test_ai_adaptation.py
tests/test_ai_cases.py
tests/test_ai_eval.py
tests/test_ai_eval_live.py
tests/test_ai_eval_replay.py
tests/test_ai_streams.py
tests/test_ai_train_fit.py
tests/test_ai_weights_parity.py
tests/test_all_ai_games.py
tests/test_armor.py
tests/test_ask_points.py
tests/test_awakening_condition_flag.py
tests/test_batch_games.py
tests/test_beishui.py
tests/test_borrowed_hand.py
tests/test_cancelled_reads.py
tests/test_card_events.py
tests/test_card_request_windows.py
tests/test_card_usage.py
tests/test_charge.py
tests/test_cli.py
tests/test_damage_events.py
tests/test_damage_prevented_events.py
tests/test_death.py
tests/test_deck_reveal.py
tests/test_deck_search.py
tests/test_deck_shuffle.py
tests/test_deck_top.py
tests/test_determinism.py
tests/test_distance_exempt_window.py
tests/test_dod_m3.py
tests/test_dod_m4.py
tests/test_equipment.py
tests/test_fuzz.py
tests/test_hand_equivalent_zone.py
tests/test_heuristic_ai.py
tests/test_identity_belief.py
tests/test_identity_rosters.py
tests/test_judgment.py
tests/test_judgment_keep.py
tests/test_judgment_reveal.py
tests/test_judgment_termination.py
tests/test_ledger_index.py
tests/test_likelihood_train.py
tests/test_lobby_pool_contract.py
tests/test_m5_ai_military.py
tests/test_m5_attribute_damage.py
tests/test_m5_bugfix_engine.py
tests/test_m5_chain_conduction.py
tests/test_m5_dod.py
tests/test_m5_equipment.py
tests/test_m5_fan.py
tests/test_m5_fire_attack.py
tests/test_m5_iron_chain.py
tests/test_m5_reforge.py
tests/test_m5_supply_shortage.py
tests/test_m5_wine.py
tests/test_move_semantics.py
tests/test_multiplayer.py
tests/test_near_death.py
tests/test_near_death_rollback.py
tests/test_need_card_preconversion.py
tests/test_need_card_relay.py
tests/test_need_card_supply.py
tests/test_negation_sites.py
tests/test_normal_tricks.py
tests/test_npc_skills.py
tests/test_nullify.py
tests/test_position_score.py
tests/test_preactivation_spelling.py
tests/test_pure_virtual_sites.py
tests/test_pve_play.py
tests/test_pve_seats.py
tests/test_qianjie.py
tests/test_queries_views_actions.py
tests/test_relic_skills.py
tests/test_resolution_stack.py
tests/test_response_suits.py
tests/test_rng.py
tests/test_round_limit.py
tests/test_rule_config.py
tests/test_scaffold.py
tests/test_script_board.py
tests/test_script_compile.py
tests/test_script_e2e.py
tests/test_script_editor.py
tests/test_script_library.py
tests/test_script_save.py
tests/test_script_settle.py
tests/test_script_state.py
tests/test_seat_multi_select.py
tests/test_seating.py
tests/test_seed_search.py
tests/test_select_options_query.py
tests/test_serve_position.py
tests/test_skill_level.py
tests/test_stage_caption.py
tests/test_target_set_filter.py
tests/test_turn_loop.py
tests/test_use_and_resolve.py
tests/test_victory.py
tests/test_voice_matching.py
tests/test_web_hero_catalog.py
tests/test_web_prevented_events.py
tests/test_web_skill_catalog.py
tests/test_web_voices.py
tests/test_zones.py
EOF
)
while IFS= read -r f; do
  [ -n "$f" ] || continue
  if grep -qxF "$f" <<<"$covered_joined"; then
    if grep -qxF "$f" <<<"$FULL_ONLY"; then
      bad "$f 同时在票档和「仅全量档」清单里（名单过期）"
    fi
    continue
  fi
  grep -qxF "$f" <<<"$FULL_ONLY" ||
    bad "测试文件 $f 不在任何票档里，也没登记为仅全量档（新增文件必须登记票档；确要只留全量档请在 FULL_ONLY 里写明理由）"
done <<<"$all_joined"
# 名单过期（文件已删 / 改名）也要红：留一条查不到的名字等于给下一个人开后门。
while IFS= read -r f; do
  [ -n "$f" ] || continue
  grep -qxF "$f" <<<"$all_joined" || bad "FULL_ONLY 里的 $f 不存在（名单过期，删掉它）"
done <<<"$FULL_ONLY"

if [ "$fail" -eq 0 ]; then
  echo "PASS: 票档族表是子集、统计类不在票档、未知档名 fail-closed、分级按风险面、每个测试文件都已登记"
fi
exit "$fail"

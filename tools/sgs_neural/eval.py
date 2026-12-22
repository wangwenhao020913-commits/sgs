"""ai-neural-pilot 票 04：开发 / 最终 / 直接交锋评测（spec §4.7）。

评测是**确定性的**：焦点席用模型 argmax（价值头不参与排序），其余座位冻结 v16；每副只换
焦点席 0（直接交锋按副换两条线的座位，但同副两局的牌与身份不变）。

本模块顶层不 import NumPy；重活（模型加载、对局）在 worker 里延迟 import。纯函数的评测计划
与统计汇总可以进门禁测试。
"""

from __future__ import annotations

import json
import math
import multiprocessing
import os
import subprocess
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from . import bc, ppo, preflight, registry, stats, storage
from .collect import new_stop_file, run_bounded_tasks, whiteboard_facts
from .queries import SAME_FACE_POLICY_SEMANTIC_V2

ROOT = Path(__file__).resolve().parents[2]
FOCUS_SEAT = 0
FINAL_ARMS = ("ppo-1", "ppo-2", "bc", "bc_plus")
FINAL2_CONTROL_ARMS = ("ppo-1", "ppo-2")
FINAL2_TREATMENT_ARMS = ("ppo-1-nosnap", "ppo-2-nosnap")
FINAL2_LINE_ARMS = FINAL2_CONTROL_ARMS + FINAL2_TREATMENT_ARMS
FINAL2_ARMS = FINAL2_LINE_ARMS + ("bc", "bc_plus")
FINAL2_PROTOCOL = "ticket08-six-arm-final-v1"
TICKET08_FINAL_PLANNED_SECONDS = 12_292.0
TICKET08_FINAL_CAP_SECONDS = 13_521.2
FINAL2_TECHNICAL_RETRY_PROTOCOL = "ticket08-final2-technical-retry-v1"
FINAL2_TECHNICAL_RETRY_EXCEPTION_KIND = "ticket08_final2_technical_retry_exception"
FINAL2_TECHNICAL_RETRY_TRAINING_COMMIT = (
    "e68de6c74d7204bddedf46d266bef07a9f992a23"
)
FINAL2_TECHNICAL_RETRY_ORIGINAL_RUN_NAME = "neural-final-2-eval"
FINAL2_TECHNICAL_RETRY_ORIGINAL_MARKER_NAME = "consumed-neural-final-2"
FINAL2_TECHNICAL_RETRY_RUN_NAME = "neural-final-2-eval-retry-1"
FINAL2_TECHNICAL_RETRY_MARKER_NAME = "consumed-neural-final-2-retry-1"
FINAL2_TECHNICAL_RETRY_ATTEMPT = 1
FINAL2_TECHNICAL_RETRY_PLANNED_REMAINING_SECONDS = registry.TICKET08_RESERVE_SECONDS
FINAL2_TECHNICAL_RETRY_ALLOWED_PATHS = frozenset(
    {
        "tools/sgs_neural/eval.py",
        "tests/test_sgs_neural_ticket08.py",
    }
)
TICKET08_CONTROL_BEST: dict[str, dict[str, Any]] = {
    "ppo-1": {
        "completed_blocks": 4,
        "weights_sha256": (
            "9fee0bc26e8b09a7fd9f59a41832f4cb61ae226f01d1d66ee6638763afbb974b"
        ),
    },
    "ppo-2": {
        "completed_blocks": 24,
        "weights_sha256": (
            "33162c7cfa7d1e82cb6cbe197f156ca04c047c629efd6333b47003de2225bf71"
        ),
    },
}
"""票 08 复用的旧 mixed control 两线最佳（4k / 24k）；不得换成其他检查点。"""


class EvaluationError(RuntimeError):
    """评测计划 / 对局 / 汇总边界错误（fail-closed）。"""


# ---------------------------------------------------------------------------
# 评测计划（纯 Python）
# ---------------------------------------------------------------------------


def development_game_plan(
    seeds: Sequence[int], arms: Sequence[str], *, focus_seat: int = FOCUS_SEAT
) -> list[dict[str, Any]]:
    """开发批：每副对每个臂各跑一局，焦点席固定 0。"""
    if focus_seat != FOCUS_SEAT:
        raise EvaluationError("开发 / 最终评测只允许焦点席 0")
    if not arms or len(set(arms)) != len(arms):
        raise EvaluationError("评测臂名必须非空且互不重复")
    return [
        {"seed": int(seed), "arm": str(arm), "focus_seat": FOCUS_SEAT}
        for seed in seeds
        for arm in arms
    ]


def final_game_plan(seeds: Sequence[int], arms: Sequence[str]) -> list[dict[str, Any]]:
    """最终批：四臂逐副相同焦点席 0。"""
    if set(arms) != set(FINAL_ARMS):
        raise EvaluationError(f"最终批必须恰好是四臂 {FINAL_ARMS}")
    return development_game_plan(seeds, FINAL_ARMS, focus_seat=FOCUS_SEAT)


def final_game_plan_v2(
    seeds: Sequence[int], arms: Sequence[str] = FINAL2_ARMS
) -> list[dict[str, Any]]:
    """票 08 六臂最终确认：每副六臂同 seed / 属性 / 身份 / 焦点席 0。"""
    if set(arms) != set(FINAL2_ARMS):
        raise EvaluationError(f"六臂最终批必须恰好是 {FINAL2_ARMS}")
    return development_game_plan(seeds, arms, focus_seat=FOCUS_SEAT)


def checkpoint_arm_name(line: str, completed_blocks: int) -> str:
    """检查点臂名：completed_blocks 是已完成 1k 块数（4 → ``ppo-1-4k``）。"""
    if not isinstance(line, str) or not line:
        raise EvaluationError("line 必须是非空字符串")
    if (
        isinstance(completed_blocks, bool)
        or not isinstance(completed_blocks, int)
        or completed_blocks < 1
    ):
        raise EvaluationError(
            f"completed_blocks 必须是正整数：{completed_blocks!r}"
        )
    return f"{line}-{completed_blocks}k"


def direct_deal_seats(seed: int, deal_index: int) -> dict[str, Any]:
    """直接交锋：同副身份不变，PPO / BC 互换地主与农民，v16 固定一个农民。

    v16 按副序号奇偶在两个农民座位间 256/256 均衡；两局同副 v16 座位不变。
    """
    facts = whiteboard_facts(int(seed))
    landlord = int(facts["landlord_seat"])
    positions = tuple(str(item) for item in facts.get("seat_positions") or ())
    if len(positions) != 3:
        raise EvaluationError(f"seed={seed} 缺 seat_positions，不能按相对农民位置均衡")
    first_farmers = [seat for seat, label in enumerate(positions) if label == "first_farmer"]
    second_farmers = [seat for seat, label in enumerate(positions) if label == "second_farmer"]
    if len(first_farmers) != 1 or len(second_farmers) != 1:
        raise EvaluationError(
            f"seed={seed} 的农民相对位置不是恰好 first/second 各一个：{positions!r}"
        )
    first_farmer = int(first_farmers[0])
    second_farmer = int(second_farmers[0])
    if int(deal_index) % 2 == 0:
        v16_seat, other_farmer = first_farmer, second_farmer
    else:
        v16_seat, other_farmer = second_farmer, first_farmer
    return {
        "landlord_seat": landlord,
        "v16_seat": v16_seat,
        "other_farmer_seat": other_farmer,
        "game1": {"ppo_seat": landlord, "bc_seat": other_farmer, "v16_seat": v16_seat},
        "game2": {"ppo_seat": other_farmer, "bc_seat": landlord, "v16_seat": v16_seat},
    }


def direct_game_plan(
    seeds: Sequence[int], lines: Sequence[str] = ("ppo-1", "ppo-2")
) -> list[dict[str, Any]]:
    """512 副 × 2 线 × 互换两局 = 2,048 局；同副保持同一身份与牌。"""
    if not lines or len(set(lines)) != len(lines):
        raise EvaluationError("直接交锋线名必须非空且互不重复")
    plan: list[dict[str, Any]] = []
    for deal_index, seed in enumerate(seeds):
        seats = direct_deal_seats(seed, deal_index)
        for line in lines:
            for game_number, game_key in ((1, "game1"), (2, "game2")):
                seats_for_game = seats[game_key]
                plan.append(
                    {
                        "deal_index": deal_index,
                        "seed": int(seed),
                        "line": str(line),
                        "game": game_number,
                        "ppo_seat": int(seats_for_game["ppo_seat"]),
                        "bc_seat": int(seats_for_game["bc_seat"]),
                        "v16_seat": int(seats_for_game["v16_seat"]),
                    }
                )
    return plan


# ---------------------------------------------------------------------------
# 单局评测（复用 PPO 的对局驱动，但学习座位用确定性 argmax、不记 PPO 轨迹）
# ---------------------------------------------------------------------------


def _facts_for_seat(seed: int, seat: int) -> tuple[str, str]:
    facts = whiteboard_facts(int(seed))
    return str(facts["seat_roles"][seat]), str(facts["seat_positions"][seat])


def _value_stats_for_game(predictions: Sequence[float], outcome: str) -> dict[str, Any]:
    """单局价值头诊断的紧凑累加器（只留 Brier 和与 10 箱计数，不落完整轨迹）。"""
    bins = 10
    target = stats.value_label(str(outcome))
    counts = [0] * bins
    pred_sums = [0.0] * bins
    brier_sum = 0.0
    pred_sum = 0.0
    for value in predictions:
        probability = float(value)
        if not math.isfinite(probability) or not 0.0 <= probability <= 1.0:
            raise EvaluationError(f"价值头输出越界：{value!r}")
        brier_sum += (probability - target) ** 2
        pred_sum += probability
        bucket = min(int(probability * bins), bins - 1)
        counts[bucket] += 1
        pred_sums[bucket] += probability
    return {
        "n": len(predictions),
        "brier_sum": brier_sum,
        "pred_sum": pred_sum,
        "bins": bins,
        "bin_counts": counts,
        "bin_pred_sums": pred_sums,
        "label": target,
    }


def run_eval_game(
    *,
    seed: int,
    arm: str,
    model: Any,
    policy_version: str,
    weights_sha256: str,
    focus_seat: int = FOCUS_SEAT,
    teacher_version: Any | None = None,
    code_commit: str | None = None,
    environment: Mapping[str, Any] | None = None,
    same_face_policy: str = SAME_FACE_POLICY_SEMANTIC_V2,
) -> dict[str, Any]:
    """一局确定性评测：焦点席由模型 argmax，另两席冻结 v16。"""
    if focus_seat != FOCUS_SEAT:
        raise EvaluationError("开发 / 最终评测只允许焦点席 0")
    role, position = _facts_for_seat(seed, focus_seat)
    value_records: list[float] = []
    result = ppo.run_ppo_game(
        seed=int(seed),
        game_index=0,
        learning_seat=focus_seat,
        model=model,
        policy_version=policy_version,
        policy_weights_sha256=weights_sha256,
        teacher_version=teacher_version,
        code_commit=code_commit,
        environment=environment,
        same_face_policy=same_face_policy,
        record_decisions=False,
        deterministic=True,
        value_records=value_records,
    )
    if len(value_records) != int(result["metrics"].get("learning_decisions", 0)):
        raise EvaluationError(
            "价值预测数不等于学习决策数："
            f"{len(value_records)} != {result['metrics'].get('learning_decisions')}"
        )
    non_focus = [seat for seat in range(3) if seat != focus_seat]
    return {
        "seed": int(seed),
        "arm": str(arm),
        "focus_seat": focus_seat,
        "role": role,
        "position": position,
        "outcome": result["outcome"],
        "policy_version": policy_version,
        "weights_sha256": weights_sha256,
        "non_focus_seats": non_focus,
        "non_focus_policy": "ai-v16",
        "metrics": result["metrics"],
        "value_stats": _value_stats_for_game(value_records, result["outcome"]),
        "queries_by_kind": result["queries_by_kind"],
    }


def run_direct_game(
    *,
    seed: int,
    deal_index: int,
    line: str,
    game: int,
    ppo_model: Any,
    ppo_policy_version: str,
    ppo_weights_sha256: str,
    bc_model: Any,
    bc_policy_version: str,
    bc_weights_sha256: str,
    teacher_version: Any | None = None,
    code_commit: str | None = None,
    environment: Mapping[str, Any] | None = None,
    same_face_policy: str = SAME_FACE_POLICY_SEMANTIC_V2,
) -> dict[str, Any]:
    """直接交锋的一局：PPO 与 BC 互换地主 / 农民，v16 固定农民；双方都用确定性 argmax。"""
    if game not in (1, 2):
        raise EvaluationError(f"直接交锋 game 只能是 1 / 2：{game!r}")
    seats = direct_deal_seats(int(seed), int(deal_index))
    game_key = f"game{game}"
    ppo_seat = int(seats[game_key]["ppo_seat"])
    bc_seat = int(seats[game_key]["bc_seat"])
    v16_seat = int(seats[game_key]["v16_seat"])
    facts = whiteboard_facts(int(seed))
    if facts["seat_roles"][v16_seat] != "farmer":
        raise EvaluationError("直接交锋的 v16 必须始终坐农民席")
    result = ppo.run_ppo_game(
        seed=int(seed),
        game_index=int(deal_index),
        learning_seat=ppo_seat,
        model=ppo_model,
        policy_version=ppo_policy_version,
        policy_weights_sha256=ppo_weights_sha256,
        frozen_model=bc_model,
        frozen_seat=bc_seat,
        frozen_policy_version=bc_policy_version,
        frozen_weights_sha256=bc_weights_sha256,
        teacher_version=teacher_version,
        code_commit=code_commit,
        environment=environment,
        same_face_policy=same_face_policy,
        record_decisions=False,
        deterministic=True,
    )
    ppo_outcome = result["outcome"]
    if ppo_outcome == "draw":
        bc_outcome = "draw"
    elif ppo_outcome == "win":
        bc_outcome = "loss"
    elif ppo_outcome == "loss":
        bc_outcome = "win"
    else:
        raise EvaluationError(f"直接交锋终局标签非法：{ppo_outcome!r}")
    return {
        "seed": int(seed),
        "deal_index": int(deal_index),
        "line": str(line),
        "game": int(game),
        "ppo_seat": ppo_seat,
        "bc_seat": bc_seat,
        "v16_seat": v16_seat,
        "ppo_role": str(facts["seat_roles"][ppo_seat]),
        "bc_role": str(facts["seat_roles"][bc_seat]),
        "v16_role": str(facts["seat_roles"][v16_seat]),
        "ppo_position": str(facts["seat_positions"][ppo_seat]),
        "bc_position": str(facts["seat_positions"][bc_seat]),
        "ppo_policy_version": str(ppo_policy_version),
        "ppo_weights_sha256": str(ppo_weights_sha256),
        "bc_policy_version": str(bc_policy_version),
        "bc_weights_sha256": str(bc_weights_sha256),
        "ppo_outcome": ppo_outcome,
        "bc_outcome": bc_outcome,
        "metrics": result["metrics"],
        "queries_by_kind": result["queries_by_kind"],
    }


# ---------------------------------------------------------------------------
# 统计汇总（纯 Python；四臂共用配重采样）
# ---------------------------------------------------------------------------


def _require_focus_rows(rows: Sequence[Mapping[str, Any]]) -> None:
    for index, row in enumerate(rows):
        if row.get("focus_seat") != FOCUS_SEAT:
            raise EvaluationError(
                f"第 {index} 行焦点席不是 0：{row.get('focus_seat')!r}"
            )
        if row.get("non_focus_policy") != "ai-v16":
            raise EvaluationError(
                f"第 {index} 行非焦点席不是 v16：{row.get('non_focus_policy')!r}"
            )
        non_focus = row.get("non_focus_seats")
        if list(non_focus or ()) != [1, 2]:
            raise EvaluationError(
                f"第 {index} 行非焦点席不是 [1, 2]：{non_focus!r}"
            )


def _deal_values(
    rows: Sequence[Mapping[str, Any]], arms: Sequence[str]
) -> tuple[tuple[int, ...], dict[str, tuple[int, ...]]]:
    _require_focus_rows(rows)
    by_seed: dict[int, dict[str, str]] = defaultdict(dict)
    for row in rows:
        arm = str(row.get("arm"))
        seed = int(row.get("seed"))
        if arm in by_seed[seed]:
            raise EvaluationError(f"seed={seed} arm={arm} 重复")
        by_seed[seed][arm] = str(row.get("outcome"))
    seeds = tuple(sorted(by_seed))
    if not seeds:
        raise EvaluationError("评测没有任何副")
    for seed in seeds:
        missing = [arm for arm in arms if arm not in by_seed[seed]]
        if missing:
            raise EvaluationError(f"seed={seed} 缺评测臂 {missing}")
    values = {
        arm: tuple(stats.outcome_indicator(by_seed[seed][arm]) for seed in seeds)
        for arm in arms
    }
    return seeds, values


def _value_diagnostics_from_rows(
    rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """从每局紧凑 value_stats 合并 Brier / ECE；不保存完整决策轨迹。"""
    bins = 10
    total_n = 0
    brier_sum = 0.0
    pred_sum = 0.0
    counts = [0] * bins
    pred_sums = [0.0] * bins
    target_sums = [0.0] * bins
    rows_with = 0
    rows_without = 0
    for index, row in enumerate(rows):
        stats_block = row.get("value_stats")
        if not isinstance(stats_block, Mapping):
            rows_without += 1
            continue
        rows_with += 1
        try:
            n = int(stats_block["n"])
            row_brier = float(stats_block["brier_sum"])
            row_pred = float(stats_block["pred_sum"])
            row_counts = [int(value) for value in stats_block["bin_counts"]]
            row_pred_sums = [float(value) for value in stats_block["bin_pred_sums"]]
        except (KeyError, TypeError, ValueError) as error:
            raise EvaluationError(
                f"第 {index} 行 value_stats 缺字段 / 类型非法：{error}"
            ) from error
        if n < 0 or len(row_counts) != bins or len(row_pred_sums) != bins:
            raise EvaluationError(f"第 {index} 行 value_stats 箱数非法")
        if sum(row_counts) != n:
            raise EvaluationError(f"第 {index} 行 value_stats 箱计数和 != n")
        label = stats.value_label(str(row.get("outcome")))
        total_n += n
        brier_sum += row_brier
        pred_sum += row_pred
        for bucket in range(bins):
            counts[bucket] += row_counts[bucket]
            pred_sums[bucket] += row_pred_sums[bucket]
            target_sums[bucket] += label * row_counts[bucket]
    if total_n == 0:
        return {
            "available": False,
            "n": 0,
            "rows_with_value_stats": rows_with,
            "rows_without_value_stats": rows_without,
            "note": "本次行没有价值预测（旧缓存 / 合成行）；不伪造 Brier / ECE",
        }
    ece = 0.0
    reliability: list[dict[str, Any]] = []
    for bucket in range(bins):
        count = counts[bucket]
        if not count:
            continue
        mean_probability = pred_sums[bucket] / count
        mean_label = target_sums[bucket] / count
        ece += count / total_n * abs(mean_probability - mean_label)
        reliability.append(
            {
                "lo": bucket / bins,
                "hi": (bucket + 1) / bins,
                "count": count,
                "mean_probability": mean_probability,
                "mean_label": mean_label,
            }
        )
    return {
        "available": True,
        "n": total_n,
        "rows_with_value_stats": rows_with,
        "rows_without_value_stats": rows_without,
        "bins": bins,
        "brier": brier_sum / total_n,
        "brier_score": brier_sum / total_n,
        "ece": ece,
        "mean_prediction": pred_sum / total_n,
        "mean_label": sum(target_sums) / total_n,
        "reliability": reliability,
        "method": (
            "Brier = mean((p - y)^2); ECE = sum_b (n_b/n) * |mean_p_b - mean_y_b|; "
            "equal-width bins on [0,1]; bucket = min(int(p * bins), bins - 1); "
            "per-game accumulators merged without storing full trajectories"
        ),
        "note": (
            "价值头诊断只作辅助、不设门、不参与选模或判读；"
            "win/loss/draw -> 1/0/0.5；错误 / 超时不是平局"
        ),
    }


def _value_diagnostics_report(
    rows: Sequence[Mapping[str, Any]], arms: Sequence[str]
) -> dict[str, Any]:
    def grouped(field: str, subset: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        members: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        for row in subset:
            members[str(row.get(field))].append(row)
        return {
            name: _value_diagnostics_from_rows(members[name])
            for name in sorted(members)
        }

    by_arm_role: dict[str, Any] = {}
    for arm in arms:
        arm_rows = [row for row in rows if str(row.get("arm")) == str(arm)]
        by_arm_role[str(arm)] = {
            "overall": _value_diagnostics_from_rows(arm_rows),
            "by_role": grouped("role", arm_rows),
            "by_position": grouped("position", arm_rows),
        }
    overall = _value_diagnostics_from_rows(rows)
    return {
        "available": bool(overall.get("available")),
        "overall": overall,
        "by_role": grouped("role", rows),
        "by_position": grouped("position", rows),
        "by_arm_role": by_arm_role,
        "note": (
            "按角色 / 位置报告价值预测 Brier / ECE；只作辅助、不设门、不进选模；"
            "448 短测各组使用不同种子，不能当作同副配对数据；票 03 的配对结果只可作为"
            "明确标注的敏感性分析，不重采、不并入本评测判据"
        ),
    }


def summarize_final(
    rows: Sequence[Mapping[str, Any]],
    *,
    guardrail_status: str | Mapping[str, Any],
    line_arms: Sequence[str] = ("ppo-1", "ppo-2"),
    bc_arm: str = "bc",
    bc_plus_arm: str = "bc_plus",
    resamples: int = stats.PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = stats.PAIRED_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """最终共同对手主评测：四臂一起重采样，两个共同主判据不做多重性校正。"""
    if len(line_arms) != 2:
        raise EvaluationError("最终评测必须恰好两条 PPO 线")
    required = tuple(line_arms) + (bc_arm, bc_plus_arm)
    if set(required) != set(FINAL_ARMS):
        raise EvaluationError(
            f"最终评测四臂必须是 {FINAL_ARMS}，实得 {required}"
        )
    seeds, raw = _deal_values(rows, required)
    ppo_mean = tuple(
        (raw[line_arms[0]][index] + raw[line_arms[1]][index]) / 2.0
        for index in range(len(seeds))
    )
    deal_values = dict(raw)
    deal_values["ppo"] = ppo_mean
    comparisons = [
        (left, right)
        for left, right in (
            ("ppo", bc_arm),
            ("ppo", bc_plus_arm),
            (line_arms[0], bc_arm),
            (line_arms[1], bc_arm),
            (line_arms[0], bc_plus_arm),
            (line_arms[1], bc_plus_arm),
        )
    ]
    bootstrap = stats.paired_bootstrap(
        deal_values, comparisons, resamples=resamples, seed=seed
    )
    line_directions = {
        line_arms[0]: bootstrap["comparisons"][f"{line_arms[0]}_minus_{bc_arm}"][
            "mean_pp"
        ],
        line_arms[1]: bootstrap["comparisons"][f"{line_arms[1]}_minus_{bc_arm}"][
            "mean_pp"
        ],
    }
    decision = stats.main_decision(
        bootstrap,
        guardrail_status=guardrail_status,
        line_directions=line_directions,
    )
    meta_by_seed: dict[int, tuple[str, str]] = {}
    for row in rows:
        seed_value = int(row["seed"])
        pair = (str(row.get("role")), str(row.get("position")))
        if seed_value in meta_by_seed and meta_by_seed[seed_value] != pair:
            raise EvaluationError(f"seed={seed_value} 的角色 / 位置跨臂不一致")
        meta_by_seed[seed_value] = pair
    deal_rows: list[dict[str, Any]] = []
    for index, seed_value in enumerate(seeds):
        role, position = meta_by_seed[seed_value]
        deal_rows.append(
            {
                "seed": seed_value,
                "role": role,
                "position": position,
                **{
                    arm: deal_values[arm][index]
                    for arm in ("ppo", bc_arm, bc_plus_arm)
                },
            }
        )
    role_risk = stats.role_risk_decision(
        deal_rows,
        [("ppo", bc_arm), ("ppo", bc_plus_arm)],
        resamples=resamples,
        seed=seed,
        group_field="role",
    )
    position_risk = stats.role_risk_decision(
        deal_rows,
        [("ppo", bc_arm), ("ppo", bc_plus_arm)],
        resamples=resamples,
        seed=seed,
        group_field="position",
    )
    outcome_counts = {
        arm: dict(sorted(Counter(str(row["outcome"]) for row in rows if row["arm"] == arm).items()))
        for arm in required
    }
    main_differences = [
        float(deal_values["ppo"][index] - deal_values[bc_arm][index])
        for index in range(len(seeds))
    ]
    main_mean = sum(main_differences) / len(main_differences)
    if len(main_differences) > 1:
        main_variance = sum(
            (value - main_mean) ** 2 for value in main_differences
        ) / (len(main_differences) - 1)
    else:
        main_variance = 0.0
    main_se_pp = (
        math.sqrt(main_variance / len(main_differences)) * 100.0
        if main_differences
        else 0.0
    )
    resolution = {
        "target_pp": 2.0,
        "n_deals": len(main_differences),
        "observed_mean_pp": main_mean * 100.0,
        "observed_variance_pp2": main_variance * 10000.0,
        "observed_se_pp": main_se_pp,
        "approx_95_halfwidth_pp": 1.96 * main_se_pp,
        "note": (
            "2pp 是开跑前用票 02 短测 / 票 03 配对参照估计的分辨能力假设，不是最终数据的事后保证；"
            "448 短测各组使用不同种子，不能当作同副配对数据；票 03 配对结果只作明确标注的敏感性分析"
        ),
    }
    value_diagnostics = _value_diagnostics_report(rows, required)
    return {
        "kind": "final_evaluation_summary",
        "schema_version": 1,
        "n_deals": len(seeds),
        "arms": list(required),
        "bootstrap": bootstrap,
        "comparisons": bootstrap["comparisons"],
        "main_decision": decision,
        "line_directions_pp": line_directions,
        "role_risk": role_risk,
        "position_risk": position_risk,
        "outcome_counts": outcome_counts,
        "value_diagnostics": value_diagnostics,
        "resolution": resolution,
        "note": (
            "四臂共用逐副重采样；相对 BC 与相对 BC+ 是两个共同主判据，"
            "不做多重性校正，两者都必须成立"
        ),
    }


def summarize_final_v2(
    rows: Sequence[Mapping[str, Any]],
    *,
    guardrail_status: str | Mapping[str, Any],
    control_lines: Sequence[str] = FINAL2_CONTROL_ARMS,
    treatment_lines: Sequence[str] = FINAL2_TREATMENT_ARMS,
    bc_arm: str = "bc",
    bc_plus_arm: str = "bc_plus",
    resamples: int = stats.PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = stats.PAIRED_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """票 08 六臂最终确认：原 2pp 主判据 + 单变量 direct 读出。"""
    control = tuple(str(item) for item in control_lines)
    treatment = tuple(str(item) for item in treatment_lines)
    required = control + treatment + (bc_arm, bc_plus_arm)
    if len(control) != 2 or len(treatment) != 2:
        raise EvaluationError("六臂最终确认必须恰好两条 control 与两条 treatment 线")
    if set(required) != set(FINAL2_ARMS) or len(set(required)) != len(required):
        raise EvaluationError(
            f"六臂最终确认必须恰好是 {FINAL2_ARMS}，实得 {required}"
        )
    actual_arms = {str(row.get("arm")) for row in rows if isinstance(row, Mapping)}
    if actual_arms != set(required):
        raise EvaluationError(
            "六臂最终确认行必须恰好覆盖全部六臂；"
            f"缺={sorted(set(required) - actual_arms)} "
            f"多={sorted(actual_arms - set(required))}"
        )
    seeds, raw = _deal_values(rows, required)
    treatment_mean = tuple(
        (raw[treatment[0]][index] + raw[treatment[1]][index]) / 2.0
        for index in range(len(seeds))
    )
    control_mean = tuple(
        (raw[control[0]][index] + raw[control[1]][index]) / 2.0
        for index in range(len(seeds))
    )
    deal_values = dict(raw)
    deal_values["ppo"] = treatment_mean
    deal_values["control"] = control_mean
    comparisons = [
        ("ppo", bc_arm),
        ("ppo", bc_plus_arm),
        (treatment[0], bc_arm),
        (treatment[1], bc_arm),
        (treatment[0], bc_plus_arm),
        (treatment[1], bc_plus_arm),
        ("control", bc_arm),
        ("ppo", "control"),
        (treatment[0], control[0]),
        (treatment[1], control[1]),
    ]
    bootstrap = stats.paired_bootstrap(
        deal_values, comparisons, resamples=resamples, seed=seed
    )
    line_directions = {
        treatment[0]: bootstrap["comparisons"][f"{treatment[0]}_minus_{bc_arm}"][
            "mean_pp"
        ],
        treatment[1]: bootstrap["comparisons"][f"{treatment[1]}_minus_{bc_arm}"][
            "mean_pp"
        ],
    }
    decision = stats.main_decision(
        bootstrap,
        guardrail_status=guardrail_status,
        line_directions=line_directions,
    )
    meta_by_seed: dict[int, tuple[str, str]] = {}
    for row in rows:
        seed_value = int(row["seed"])
        pair = (str(row.get("role")), str(row.get("position")))
        if seed_value in meta_by_seed and meta_by_seed[seed_value] != pair:
            raise EvaluationError(f"seed={seed_value} 的角色 / 位置跨臂不一致")
        meta_by_seed[seed_value] = pair
    deal_rows: list[dict[str, Any]] = []
    for index, seed_value in enumerate(seeds):
        role, position = meta_by_seed[seed_value]
        deal_rows.append(
            {
                "seed": seed_value,
                "role": role,
                "position": position,
                "ppo": deal_values["ppo"][index],
                "control": control_mean[index],
                bc_arm: raw[bc_arm][index],
                bc_plus_arm: raw[bc_plus_arm][index],
                **{
                    arm: raw[arm][index]
                    for arm in control + treatment
                },
            }
        )
    role_risk = stats.role_risk_decision(
        deal_rows,
        [("ppo", bc_arm), ("ppo", bc_plus_arm)],
        resamples=resamples,
        seed=seed,
        group_field="role",
    )
    position_risk = stats.role_risk_decision(
        deal_rows,
        [("ppo", bc_arm), ("ppo", bc_plus_arm)],
        resamples=resamples,
        seed=seed,
        group_field="position",
    )
    outcome_counts = {
        arm: dict(
            sorted(
                Counter(
                    str(row["outcome"]) for row in rows if row["arm"] == arm
                ).items()
            )
        )
        for arm in required
    }

    def _pair(left: str, right: str) -> dict[str, Any]:
        summary = dict(bootstrap["comparisons"][f"{left}_minus_{right}"])
        summary["left"] = left
        summary["right"] = right
        return summary

    direct_contrast = {
        "kind": "single_variable_mechanism_readout",
        "left": "ppo",
        "right": "control",
        "combined": _pair("ppo", "control"),
        "lines": {
            treatment[0]: _pair(treatment[0], control[0]),
            treatment[1]: _pair(treatment[1], control[1]),
        },
        "definition": (
            "同副六臂行的 no-snapshot − mixed control 逐副配对差；"
            "combined 为两线 no-snapshot 均值减两线 mixed control 均值"
        ),
        "note": (
            "direct 读出只作单变量机制读数，不替代、不降低原 2pp 门槛；"
            "区间跨 0 不写“关快照有用”，为负也不能用原门槛通过来掩盖"
        ),
    }
    main_differences = [
        float(treatment_mean[index] - raw[bc_arm][index])
        for index in range(len(seeds))
    ]
    main_mean = sum(main_differences) / len(main_differences)
    if len(main_differences) > 1:
        main_variance = sum(
            (value - main_mean) ** 2 for value in main_differences
        ) / (len(main_differences) - 1)
    else:
        main_variance = 0.0
    main_se_pp = (
        math.sqrt(main_variance / len(main_differences)) * 100.0
        if main_differences
        else 0.0
    )
    resolution = {
        "target_pp": 2.0,
        "n_deals": len(main_differences),
        "observed_mean_pp": main_mean * 100.0,
        "observed_variance_pp2": main_variance * 10000.0,
        "observed_se_pp": main_se_pp,
        "approx_95_halfwidth_pp": 1.96 * main_se_pp,
        "note": (
            "原定 2pp 目标保持不变；六臂只增加对照与 direct 读数，不降低门槛、"
            "不做多重性校正；开发 / 最终确认集不参与选模"
        ),
    }
    return {
        "kind": "final_evaluation_summary_v2",
        "schema_version": 1,
        "protocol": FINAL2_PROTOCOL,
        "batch": "neural-final-2",
        "n_deals": len(seeds),
        "arms": list(FINAL2_ARMS),
        "primary_arms": list(treatment),
        "control_arms": list(control),
        "combined_arms": {"ppo": list(treatment), "control": list(control)},
        "bootstrap": bootstrap,
        "comparisons": bootstrap["comparisons"],
        "main_decision": decision,
        "line_directions_pp": line_directions,
        "direct_contrast": direct_contrast,
        "role_risk": role_risk,
        "position_risk": position_risk,
        "outcome_counts": outcome_counts,
        "value_diagnostics": _value_diagnostics_report(rows, required),
        "resolution": resolution,
        "note": (
            "六臂逐副共用同一组重采样；原两个共同主判据（no-snapshot 两线合并相对 BC "
            "≥2pp 且 95% 下界 >0，相对 BC+ 下界 >0，两线各为正）原样保留；"
            "no-snapshot − mixed control 只作附加单变量机制读数，不替代主判据"
        ),
    }


def summarize_development(
    rows: Sequence[Mapping[str, Any]],
    *,
    checkpoint_arms: Sequence[str],
    bc_arm: str = "bc",
    bc_plus_arm: str = "bc_plus",
    resamples: int = stats.PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = stats.PAIRED_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """开发集：每检查点相对 BC 的逐副配对差（选中线）与 BC+ 控制参照。"""
    if not checkpoint_arms:
        raise EvaluationError("开发集没有检查点臂")
    arms = (bc_arm, bc_plus_arm, *checkpoint_arms)
    seeds, values = _deal_values(rows, arms)
    comparisons = [
        (arm, bc_arm) for arm in arms if arm != bc_arm
    ]
    bootstrap = stats.paired_bootstrap(
        values, comparisons, resamples=resamples, seed=seed
    )
    checkpoints = []
    for arm in checkpoint_arms:
        summary = bootstrap["comparisons"][f"{arm}_minus_{bc_arm}"]
        checkpoints.append(
            {
                "arm": arm,
                "mean_pp": summary["mean_pp"],
                "ci95_pp": summary["ci95_pp"],
            }
        )
    metrics = [item["mean_pp"] for item in checkpoints]
    best_position = stats.select_best_checkpoint(metrics)
    early = stats.early_stop_decision(metrics)
    value_diagnostics = _value_diagnostics_report(rows, arms)
    return {
        "kind": "development_evaluation_summary",
        "schema_version": 1,
        "n_deals": len(seeds),
        "bootstrap": bootstrap,
        "comparisons": bootstrap["comparisons"],
        "checkpoints": checkpoints,
        "best_position": best_position,
        "value_diagnostics": value_diagnostics,
        "best_arm": checkpoint_arms[best_position],
        "early_stop": early,
        "early_stop_triggered": bool(early["stop"]),
        "bc_plus_control": bootstrap["comparisons"][f"{bc_plus_arm}_minus_{bc_arm}"],
        "resolution_note": (
            "2pp 是开跑前用短测 / 票 03 配对参照估计的分辨能力假设，不是事后保证；"
            "448 短测各组使用不同种子，不能当作同副配对数据；票 03 配对结果仅作明确标注的"
            "敏感性分析，不重采"
        ),
        "note": "只有开发入选模；最终结果不得反向参与选出",
    }


def summarize_direct(
    rows: Sequence[Mapping[str, Any]],
    *,
    lines: Sequence[str] = ("ppo-1", "ppo-2"),
    resamples: int = stats.PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = stats.PAIRED_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """直接交锋：按副聚类（每副两局），结果单列、不并入共同对手主指标。"""
    if not lines:
        raise EvaluationError("直接交锋没有线")
    by_line: dict[str, dict[int, list[tuple[int, int]]]] = {
        line: defaultdict(list) for line in lines
    }
    for row in rows:
        line = str(row.get("line"))
        if line not in by_line:
            raise EvaluationError(f"直接交锋出现未知线：{line!r}")
        if "bc_outcome" not in row:
            raise EvaluationError(f"直接交锋行缺 bc_outcome：line={line!r}")
        deal_index = int(row.get("deal_index"))
        by_line[line][deal_index].append(
            (
                stats.outcome_indicator(row["ppo_outcome"]),
                stats.outcome_indicator(row["bc_outcome"]),
            )
        )
    summaries: dict[str, Any] = {}
    for line in lines:
        deals = by_line[line]
        if not deals:
            raise EvaluationError(f"直接交锋线 {line!r} 没有对局")
        for deal_index, outcomes in deals.items():
            if len(outcomes) != 2:
                raise EvaluationError(
                    f"直接交锋 line={line} deal={deal_index} 不是两局：{outcomes!r}"
                )
        ordered = [outcomes for _deal, outcomes in sorted(deals.items())]
        ppo_means = tuple(
            sum(ppo for ppo, _bc in outcomes) / len(outcomes) for outcomes in ordered
        )
        bc_means = tuple(
            sum(bc for _ppo, bc in outcomes) / len(outcomes) for outcomes in ordered
        )
        diff_means = tuple(
            sum(ppo - bc for ppo, bc in outcomes) / len(outcomes)
            for outcomes in ordered
        )
        bootstrap = stats.paired_bootstrap(
            {
                "ppo": ppo_means,
                "bc": bc_means,
                "zero": tuple(0.0 for _ in ppo_means),
            },
            [("ppo", "zero"), ("bc", "zero"), ("ppo", "bc")],
            resamples=resamples,
            seed=seed,
        )
        ppo_summary = bootstrap["comparisons"]["ppo_minus_zero"]
        bc_summary = bootstrap["comparisons"]["bc_minus_zero"]
        diff_summary = bootstrap["comparisons"]["ppo_minus_bc"]
        summaries[line] = {
            "n_deals": len(deals),
            "games": sum(len(outcomes) for outcomes in deals.values()),
            "mean_pp": ppo_summary["mean_pp"],
            "ci95_pp": ppo_summary["ci95_pp"],
            "bc": {
                "mean_pp": bc_summary["mean_pp"],
                "ci95_pp": bc_summary["ci95_pp"],
            },
            "paired": {
                "mean_pp": diff_summary["mean_pp"],
                "ci95_pp": diff_summary["ci95_pp"],
                "note": "每副两局的 PPO 胜指示 − BC 胜指示均值；按副重采样",
            },
            "bootstrap": {
                "ppo_win": ppo_summary,
                "bc_win": bc_summary,
                "paired_delta": diff_summary,
            },
            "outcome_counts": dict(
                sorted(
                    Counter(
                        str(row["ppo_outcome"])
                        for row in rows
                        if row.get("line") == line
                    ).items()
                )
            ),
            "bc_outcome_counts": dict(
                sorted(
                    Counter(
                        str(row["bc_outcome"])
                        for row in rows
                        if row.get("line") == line
                    ).items()
                )
            ),
        }
    return {
        "kind": "direct_confrontation_summary",
        "schema_version": 1,
        "lines": summaries,
        "note": "直接交锋不能替代共同对手主判据；按副聚类，两局共享同一副牌",
    }


# ---------------------------------------------------------------------------
# 最终批前置：BC+ 控制 guardrail
# ---------------------------------------------------------------------------


def validate_final_preconditions(
    reference: Mapping[str, Any], *, allow_control_weak: bool = False
) -> dict[str, Any]:
    """最终批前必须已有 BC+ 控制判定；触发 / 质量门失败不得开最终批。"""
    if reference.get("kind") != "bc_reference" or reference.get("status") != "complete":
        raise EvaluationError("最终批前票 03 配对参照不是完成态")
    guardrail = reference.get("guardrail")
    if not isinstance(guardrail, Mapping):
        raise EvaluationError("最终批前缺 BC+ 控制 guardrail")
    if guardrail.get("triggered") is not False:
        raise EvaluationError("BC+ guardrail 已触发，不得开最终批")
    if guardrail.get("status") == "control_weak" and not allow_control_weak:
        raise EvaluationError("BC+ 控制偏弱，须用户裁定后才能开最终批")
    return dict(guardrail)


# ---------------------------------------------------------------------------
# worker / 有界派发（重活在训练 venv；模型延迟 import）
# ---------------------------------------------------------------------------


def _game_result(
    task: Mapping[str, Any],
    *,
    status: str,
    rows: list[dict[str, Any]],
    games_started: int,
    games_completed: int,
    started: float,
    error: str | None = None,
) -> dict[str, Any]:
    return {
        "status": status,
        "task_id": task.get("task_id"),
        "rows": rows,
        "games_started": games_started,
        "games_completed": games_completed,
        "elapsed_seconds": round(time.perf_counter() - started, 6),
        "peak_rss_mib": storage.peak_rss_mib(),
        "error": error,
    }


def evaluation_arms_task(task: Mapping[str, Any]) -> dict[str, Any]:
    """开发 / 最终批 worker：一批 seed × 全部评测臂（每臂一局）。"""
    bc.configure_single_thread()
    started = time.perf_counter()
    stop_file = Path(task["stop_file"]) if task.get("stop_file") else None
    seeds = list(task["seeds"])
    arms = dict(task["arms"])
    rows: list[dict[str, Any]] = []
    games_started = 0
    games_completed = 0
    status = "failed"
    error_text: str | None = None
    try:
        if stop_file is not None and stop_file.exists():
            return _game_result(
                task, status="stopped", rows=[], games_started=0, games_completed=0, started=started
            )
        if storage.current_rss_mib() > storage.WORKER_MEMORY_LIMIT_MIB:
            raise storage.MemoryLimitError(
                f"worker RSS {storage.current_rss_mib():.1f} MiB 超过上限 "
                f"{storage.WORKER_MEMORY_LIMIT_MIB:.1f} MiB"
            )
        teacher = ppo.teacher_version_for(str(task.get("teacher_ref", "ai-v16")))
        models = {
            arm: ppo.load_checked_model(spec)
            for arm, spec in arms.items()
        }
        status = "complete"
        for seed in seeds:
            if stop_file is not None and stop_file.exists():
                status = "stopped"
                break
            for arm in sorted(models):
                if stop_file is not None and stop_file.exists():
                    status = "stopped"
                    break
                if storage.current_rss_mib() > storage.WORKER_MEMORY_LIMIT_MIB:
                    raise storage.MemoryLimitError(
                        f"worker RSS {storage.current_rss_mib():.1f} MiB 超过上限 "
                        f"{storage.WORKER_MEMORY_LIMIT_MIB:.1f} MiB"
                    )
                games_started += 1
                spec = dict(task["arms"][arm])
                try:
                    row = run_eval_game(
                        seed=int(seed),
                        arm=arm,
                        model=models[arm],
                        policy_version=str(spec.get("policy_version", arm)),
                        weights_sha256=str(spec["sha256"]),
                        focus_seat=FOCUS_SEAT,
                        teacher_version=teacher,
                        code_commit=task.get("code_commit"),
                        environment=task.get("environment") or {},
                        same_face_policy=str(
                            task.get("same_face_policy", SAME_FACE_POLICY_SEMANTIC_V2)
                        ),
                    )
                except Exception as error:  # noqa: BLE001 - 记录已完成计数后停机
                    raise EvaluationError(
                        f"评测局失败（seed={seed} arm={arm}）："
                        f"{type(error).__name__}: {error}"
                    ) from error
                games_completed += 1
                rows.append(row)
            if status == "stopped":
                break
        return _game_result(
            task,
            status=status,
            rows=rows,
            games_started=games_started,
            games_completed=games_completed,
            started=started,
            error=error_text,
        )
    except Exception as error:  # noqa: BLE001
        return _game_result(
            task,
            status="failed",
            rows=rows,
            games_started=games_started,
            games_completed=games_completed,
            started=started,
            error=f"{type(error).__name__}: {error}",
        )


def evaluation_direct_task(task: Mapping[str, Any]) -> dict[str, Any]:
    """直接交锋 worker：一批 deal × 两条线 × 互换两局。"""
    bc.configure_single_thread()
    started = time.perf_counter()
    stop_file = Path(task["stop_file"]) if task.get("stop_file") else None
    deals = list(task["deals"])
    lines = dict(task["lines"])
    bc_spec = dict(task["bc"])
    rows: list[dict[str, Any]] = []
    games_started = 0
    games_completed = 0
    status = "failed"
    error_text: str | None = None
    try:
        if stop_file is not None and stop_file.exists():
            return _game_result(
                task, status="stopped", rows=[], games_started=0, games_completed=0, started=started
            )
        if storage.current_rss_mib() > storage.WORKER_MEMORY_LIMIT_MIB:
            raise storage.MemoryLimitError(
                f"worker RSS {storage.current_rss_mib():.1f} MiB 超过上限 "
                f"{storage.WORKER_MEMORY_LIMIT_MIB:.1f} MiB"
            )
        teacher = ppo.teacher_version_for(str(task.get("teacher_ref", "ai-v16")))
        bc_model = ppo.load_checked_model(bc_spec)
        line_models = {
            line: ppo.load_checked_model(spec)
            for line, spec in lines.items()
        }
        status = "complete"
        for deal in deals:
            if stop_file is not None and stop_file.exists():
                status = "stopped"
                break
            for line in sorted(line_models):
                for game in (1, 2):
                    if stop_file is not None and stop_file.exists():
                        status = "stopped"
                        break
                    if storage.current_rss_mib() > storage.WORKER_MEMORY_LIMIT_MIB:
                        raise storage.MemoryLimitError(
                            f"worker RSS {storage.current_rss_mib():.1f} MiB 超过上限 "
                            f"{storage.WORKER_MEMORY_LIMIT_MIB:.1f} MiB"
                        )
                    games_started += 1
                    spec = dict(lines[line])
                    try:
                        row = run_direct_game(
                            seed=int(deal["seed"]),
                            deal_index=int(deal["deal_index"]),
                            line=line,
                            game=game,
                            ppo_model=line_models[line],
                            ppo_policy_version=str(spec.get("policy_version", line)),
                            ppo_weights_sha256=str(spec["sha256"]),
                            bc_model=bc_model,
                            bc_policy_version=str(bc_spec.get("policy_version", "bc")),
                            bc_weights_sha256=str(bc_spec["sha256"]),
                            teacher_version=teacher,
                            code_commit=task.get("code_commit"),
                            environment=task.get("environment") or {},
                            same_face_policy=str(
                                task.get("same_face_policy", SAME_FACE_POLICY_SEMANTIC_V2)
                            ),
                        )
                    except Exception as error:  # noqa: BLE001
                        raise EvaluationError(
                            f"直接交锋失败（seed={deal['seed']} line={line} game={game}）："
                            f"{type(error).__name__}: {error}"
                        ) from error
                    games_completed += 1
                    rows.append(row)
                if status == "stopped":
                    break
            if status == "stopped":
                break
        return _game_result(
            task,
            status=status,
            rows=rows,
            games_started=games_started,
            games_completed=games_completed,
            started=started,
            error=error_text,
        )
    except Exception as error:  # noqa: BLE001
        return _game_result(
            task,
            status="failed",
            rows=rows,
            games_started=games_started,
            games_completed=games_completed,
            started=started,
            error=f"{type(error).__name__}: {error}",
        )


def _pool_context() -> multiprocessing.context.BaseContext:
    if "fork" in multiprocessing.get_all_start_methods():
        return multiprocessing.get_context("fork")
    return multiprocessing.get_context()


def run_evaluation_tasks(
    tasks: Sequence[Mapping[str, Any]],
    *,
    workers: int,
    stop_file: str | os.PathLike[str],
    task_fn: Any,
    on_result: Any | None = None,
    poll: Any | None = None,
    in_flight_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise EvaluationError(f"workers 必须是正整数：{workers!r}")
    if workers > storage.MAX_WORKERS:
        raise EvaluationError(f"workers={workers} 超过上限 {storage.MAX_WORKERS}")
    with ProcessPoolExecutor(
        max_workers=min(workers, max(1, len(tasks))), mp_context=_pool_context()
    ) as executor:
        return run_bounded_tasks(
            tasks,
            executor=executor,
            task_fn=task_fn,
            max_in_flight=min(workers, max(1, len(tasks))),
            stop_file=stop_file,
            on_result=on_result,
            poll=poll,
            in_flight_state=in_flight_state,
            poll_interval=1.0,
        )


def evaluate_arms(
    *,
    seeds: Sequence[int],
    arms: Mapping[str, Mapping[str, Any]],
    workers: int = 8,
    shard_deals: int = 25,
    run_dir: str | os.PathLike[str],
    code_commit: str | None = None,
    environment: Mapping[str, Any] | None = None,
    same_face_policy: str = SAME_FACE_POLICY_SEMANTIC_V2,
    task_fn: Any = evaluation_arms_task,
    on_result: Any | None = None,
    poll: Any | None = None,
    in_flight_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """按批运行开发 / 最终评测（调用方负责账本 / guard 与一次性授权）。"""
    if isinstance(shard_deals, bool) or not isinstance(shard_deals, int) or shard_deals < 1:
        raise EvaluationError(f"shard_deals 必须是正整数：{shard_deals!r}")
    seed_list = [int(seed) for seed in seeds]
    if not seed_list:
        raise EvaluationError("评测种子不能为空")
    if not arms:
        raise EvaluationError("评测没有臂")
    run_path = Path(run_dir)
    run_path.mkdir(parents=True, exist_ok=True)
    stop_path = new_stop_file(run_path, label="eval")
    chunks = [seed_list[start : start + shard_deals] for start in range(0, len(seed_list), shard_deals)]
    tasks = [
        {
            "task_id": f"eval/{index:05d}",
            "seeds": chunk,
            "arms": {arm: dict(spec) for arm, spec in arms.items()},
            "code_commit": code_commit,
            "environment": dict(environment or {}),
            "same_face_policy": same_face_policy,
            "stop_file": str(stop_path),
            "work_units": len(chunk) * len(arms),
        }
        for index, chunk in enumerate(chunks)
    ]
    scheduler = run_evaluation_tasks(
        tasks,
        workers=workers,
        stop_file=stop_path,
        task_fn=task_fn,
        on_result=on_result,
        poll=poll,
        in_flight_state=in_flight_state,
    )
    rows = [row for result in scheduler["results"] for row in (result.get("rows") or ())]
    return {
        "scheduler": scheduler,
        "rows": rows,
        "expected_games": len(seed_list) * len(arms),
        "games_completed": sum(
            int(result.get("games_completed", 0)) for result in scheduler["results"]
        ),
        "wall_seconds": sum(
            float(result.get("elapsed_seconds", 0.0)) for result in scheduler["results"]
        ),
        "workers_requested": workers,
        "workers_used": min(workers, len(tasks)),
        "stop_file": str(stop_path),
    }


def evaluate_direct(
    *,
    seeds: Sequence[int],
    lines: Mapping[str, Mapping[str, Any]],
    bc_spec: Mapping[str, Any],
    workers: int = 8,
    shard_deals: int = 25,
    run_dir: str | os.PathLike[str],
    code_commit: str | None = None,
    environment: Mapping[str, Any] | None = None,
    same_face_policy: str = SAME_FACE_POLICY_SEMANTIC_V2,
    on_result: Any | None = None,
    poll: Any | None = None,
    in_flight_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """直接交锋：512 副 × 2 线 × 互换两局（调用方负责账本 / guard / 授权）。"""
    deals = [
        {"deal_index": index, "seed": int(seed)}
        for index, seed in enumerate(seeds)
    ]
    if not deals:
        raise EvaluationError("直接交锋种子不能为空")
    run_path = Path(run_dir)
    run_path.mkdir(parents=True, exist_ok=True)
    stop_path = new_stop_file(run_path, label="direct")
    chunks = [
        deals[start : start + shard_deals]
        for start in range(0, len(deals), shard_deals)
    ]
    tasks = [
        {
            "task_id": f"direct/{index:05d}",
            "deals": chunk,
            "lines": {line: dict(spec) for line, spec in lines.items()},
            "bc": dict(bc_spec),
            "code_commit": code_commit,
            "environment": dict(environment or {}),
            "same_face_policy": same_face_policy,
            "stop_file": str(stop_path),
            "work_units": len(chunk) * len(lines) * 2,
        }
        for index, chunk in enumerate(chunks)
    ]
    scheduler = run_evaluation_tasks(
        tasks,
        workers=workers,
        stop_file=stop_path,
        task_fn=evaluation_direct_task,
        on_result=on_result,
        poll=poll,
        in_flight_state=in_flight_state,
    )
    rows = [row for result in scheduler["results"] for row in (result.get("rows") or ())]
    expected = len(deals) * len(lines) * 2
    return {
        "scheduler": scheduler,
        "rows": rows,
        "expected_games": expected,
        "games_completed": sum(
            int(result.get("games_completed", 0)) for result in scheduler["results"]
        ),
        "wall_seconds": sum(
            float(result.get("elapsed_seconds", 0.0)) for result in scheduler["results"]
        ),
        "workers_requested": workers,
        "workers_used": min(workers, len(tasks)),
        "stop_file": str(stop_path),
    }


# ---------------------------------------------------------------------------
# 高层评测阶段：登记 / 执行 / 整批校验 / 报告 / 账本（票 05 调用）
# ---------------------------------------------------------------------------


def _seed_batch(name: str) -> Any:
    from .seeds import derive_neural_batch

    return derive_neural_batch(name)


def _load_rows(path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    target = Path(path)
    try:
        with target.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                payload = json.loads(line)
                if not isinstance(payload, dict):
                    raise EvaluationError(
                        f"评测行第 {line_number} 行不是对象：{target}"
                    )
                rows.append(payload)
    except (OSError, ValueError) as error:
        raise EvaluationError(f"读不到 / 解析不了评测行：{target}：{error}") from error
    return rows


def _load_verified_development_baseline(
    *,
    games_path: str | os.PathLike[str],
    batch: Any,
    run_root: str | os.PathLike[str] | None,
    ledger_root: str | os.PathLike[str] | None,
) -> tuple[list[dict[str, Any]], str, dict[str, Any]]:
    """缓存开发基线：在派发新检查点评测前验证原报告 / 登记 / 种子 / 座位 / 逐臂唯一性。"""
    path = Path(games_path).resolve()
    report_path = path.with_name("report.json")
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise EvaluationError(f"读不到 / 解析不了开发基线报告：{report_path}：{error}") from error
    if not isinstance(report, dict):
        raise EvaluationError("开发基线报告必须是对象")
    expected_games = len(batch.seeds) * 2
    if (
        report.get("kind") != "evaluation_stage"
        or report.get("status") != "complete"
        or report.get("stage") != "dev-baseline"
    ):
        raise EvaluationError("开发基线报告不是已完成的 dev-baseline 阶段")
    if report.get("batch") != "neural-dev-1":
        raise EvaluationError("开发基线报告的 batch 不是 neural-dev-1")
    if report.get("batch_seeds_sha256") != batch.sha256:
        raise EvaluationError("开发基线报告的种子批摘要不符")
    if report.get("seed_count") != len(batch.seeds):
        raise EvaluationError("开发基线报告的副数不符")
    if report.get("expected_games") != expected_games:
        raise EvaluationError("开发基线报告的预期局数不符")
    if report.get("errors") != 0 or report.get("retries") != 0:
        raise EvaluationError("开发基线报告带错误 / 重试，不能作为配对基线")
    if report.get("environment_sha256") != storage.sha256_text(
        storage.canonical_json(report.get("environment") or {})
    ):
        raise EvaluationError("开发基线报告 environment_sha256 与环境内容不一致")
    games_file = report.get("games_file")
    if not isinstance(games_file, dict):
        raise EvaluationError("开发基线报告缺 games_file")
    if Path(str(games_file.get("path"))).resolve() != path:
        raise EvaluationError("开发基线 games_file.path 与传入文件不一致")
    try:
        actual_sha = storage.sha256_file(path)
    except OSError as error:
        raise EvaluationError(f"读不到开发基线 games 文件：{path}：{error}") from error
    if games_file.get("sha256") != actual_sha:
        raise EvaluationError("开发基线 games.jsonl 已被改动（sha256 不符）")
    if games_file.get("count") != expected_games:
        raise EvaluationError("开发基线 games.jsonl 行数不符")
    rows = _load_rows(path)
    if len(rows) != expected_games:
        raise EvaluationError(
            f"开发基线行数 {len(rows)} != {expected_games}；不能作为缓存"
        )
    models = report.get("models")
    if not isinstance(models, dict) or set(models) != {"bc", "bc_plus"}:
        raise EvaluationError("开发基线报告必须恰好含 bc / bc_plus 两臂")
    for arm in ("bc", "bc_plus"):
        spec = models[arm]
        if not isinstance(spec, dict) or not spec.get("sha256") or not spec.get("policy_version"):
            raise EvaluationError(f"开发基线报告 {arm} 模型记录不完整")
    seen: set[tuple[int, str]] = set()
    allowed_seeds = {int(seed) for seed in batch.seeds}
    for index, row in enumerate(rows):
        arm = str(row.get("arm"))
        seed = row.get("seed")
        if arm not in {"bc", "bc_plus"}:
            raise EvaluationError(f"开发基线第 {index} 行臂名非法：{arm!r}")
        if isinstance(seed, bool) or not isinstance(seed, int) or seed not in allowed_seeds:
            raise EvaluationError(f"开发基线第 {index} 行种子不在 neural-dev-1：{seed!r}")
        if (seed, arm) in seen:
            raise EvaluationError(f"开发基线出现重复 seed={seed} arm={arm}")
        seen.add((seed, arm))
        if (
            row.get("focus_seat") != FOCUS_SEAT
            or row.get("non_focus_policy") != "ai-v16"
            or list(row.get("non_focus_seats") or ()) != [1, 2]
        ):
            raise EvaluationError(f"开发基线第 {index} 行焦点席 / 代答座位不符")
        stats.outcome_indicator(str(row.get("outcome")))
        spec = models[arm]
        if (
            row.get("weights_sha256") != spec.get("sha256")
            or row.get("policy_version") != spec.get("policy_version")
        ):
            raise EvaluationError(f"开发基线第 {index} 行模型 / 策略版本与报告不符")
    if len(seen) != expected_games:
        raise EvaluationError(
            f"开发基线逐臂唯一行数 {len(seen)} != {expected_games}"
        )
    expected_identity = registry.build_run_identity(
        batch_name="neural-dev-1",
        batch_seeds_sha256=batch.sha256,
        stage="dev-baseline",
        models={arm: str(models[arm]["sha256"]) for arm in ("bc", "bc_plus")},
        code_commit=str(report.get("code_commit")),
        environment_sha256=str(report.get("environment_sha256")),
    )
    expected_key = registry.run_key(expected_identity)
    registry_record = report.get("registry")
    if not isinstance(registry_record, dict) or registry_record.get("run_key") != expected_key:
        raise EvaluationError("开发基线报告的登记键与报告内容不符")
    execution = report.get("execution")
    if not isinstance(execution, dict):
        raise EvaluationError("开发基线报告缺 execution")
    effective_ledger_root = Path(
        ledger_root if ledger_root is not None else str(execution.get("ledger_root"))
    )
    effective_run_root = Path(
        run_root if run_root is not None else path.parent.parent
    )
    registry_handle = registry.RunRegistry(
        [effective_run_root],
        index_root=effective_ledger_root.parent / "registry",
    )
    primary = registry_handle.find_primary(expected_key)
    if (
        primary is None
        or primary.get("status") != "completed"
        or primary.get("run_id") != report.get("run_name")
    ):
        raise EvaluationError("开发基线登记不是已完成的 primary")
    primary_metadata = primary.get("metadata")
    if isinstance(primary_metadata, dict) and primary_metadata.get("games_completed") not in (
        None,
        expected_games,
    ):
        raise EvaluationError("开发基线登记的完成局数与报告不符")
    ledger = storage.ExecutionLedger(effective_ledger_root)
    matches = [
        record
        for _record_path, record in ledger.attempt_records()
        if record.get("execution_key") == execution.get("key")
        and record.get("attempt") == execution.get("attempt")
    ]
    if len(matches) != 1:
        raise EvaluationError("开发基线的执行账本记录不唯一 / 缺失")
    attempt = matches[0]
    if (
        attempt.get("status") != "completed"
        or attempt.get("games_completed") != expected_games
        or attempt.get("games_started") != expected_games
    ):
        raise EvaluationError("开发基线执行账本未完成或完成局数不符")
    return rows, actual_sha, report


def _verify_development_checkpoint_report(
    *,
    report: Mapping[str, Any],
    line: str,
    completed_blocks: int,
    checkpoint_dir: str | os.PathLike[str],
    weights_sha256: str,
    policy_version: str,
    baseline_rows_path: str | os.PathLike[str],
    run_root: str | os.PathLike[str] | None,
    ledger_root: str | os.PathLike[str] | None,
) -> dict[str, Any]:
    """从磁盘复核一个已完成的 512 副开发检查点评测，验证整批 / 登记 / 账本 / 基线绑定。"""
    if not isinstance(report, Mapping):
        raise EvaluationError("开发检查点报告不是对象")
    batch = _seed_batch("neural-dev-1")
    arm = checkpoint_arm_name(line, completed_blocks)
    canonical_run_name = f"dev-{line}-{completed_blocks:05d}"
    retry_of = report.get("retry_of")
    retry_attempt = report.get("retry_attempt")
    retry_models: dict[str, Any] = {}
    if retry_of is None and retry_attempt is None:
        expected_run_name = canonical_run_name
    else:
        if (
            retry_of != canonical_run_name
            or isinstance(retry_attempt, bool)
            or not isinstance(retry_attempt, int)
            or retry_attempt < 1
            or not isinstance(report.get("rerun_reason"), str)
            or not str(report.get("rerun_reason")).strip()
        ):
            raise EvaluationError("开发检查点补测的 retry_of / retry_attempt / rerun_reason 非法")
        expected_run_name = f"{canonical_run_name}-retry-{retry_attempt:02d}"
        retry_models = {
            "retry_of": canonical_run_name,
            "retry_attempt": retry_attempt,
        }
    expected_games = len(batch.seeds)
    if (
        report.get("kind") != "evaluation_stage"
        or report.get("status") != "complete"
        or report.get("stage") != "dev-checkpoint"
    ):
        raise EvaluationError("开发检查点报告不是已完成的 dev-checkpoint 阶段")
    if report.get("batch") != "neural-dev-1":
        raise EvaluationError("开发检查点报告 batch 不是 neural-dev-1")
    if report.get("batch_seeds_sha256") != batch.sha256:
        raise EvaluationError("开发检查点报告种子批摘要不符")
    if report.get("seed_count") != len(batch.seeds) or report.get("expected_games") != expected_games:
        raise EvaluationError("开发检查点报告副数 / 预期局数不符")
    if report.get("errors") != 0 or report.get("retries") != 0:
        raise EvaluationError("开发检查点报告带错误 / 重试")
    if report.get("environment_sha256") != storage.sha256_text(
        storage.canonical_json(report.get("environment") or {})
    ):
        raise EvaluationError("开发检查点报告 environment_sha256 与环境内容不一致")
    if report.get("run_name") != expected_run_name:
        raise EvaluationError("开发检查点报告 run_name 不符")
    models = report.get("models")
    if not isinstance(models, dict) or set(models) != {arm}:
        raise EvaluationError(f"开发检查点报告必须恰好含检查点臂 {arm}")
    spec = models[arm]
    if not isinstance(spec, dict):
        raise EvaluationError("开发检查点模型记录不是对象")
    expected_dir = (Path(checkpoint_dir) / "model").resolve()
    if Path(str(spec.get("dir"))).resolve() != expected_dir:
        raise EvaluationError("开发检查点模型目录与当前检查点不一致")
    if str(spec.get("sha256")) != str(weights_sha256):
        raise EvaluationError("开发检查点模型 weights_sha256 与权重绑定不符")
    if str(spec.get("policy_version")) != str(policy_version):
        raise EvaluationError("开发检查点模型 policy_version 与当前检查点不符")
    games_file = report.get("games_file")
    if not isinstance(games_file, dict):
        raise EvaluationError("开发检查点报告缺 games_file")
    games_path = Path(str(games_file.get("path"))).resolve()
    try:
        actual_sha = storage.sha256_file(games_path)
    except OSError as error:
        raise EvaluationError(f"读不到开发检查点 games 文件：{games_path}：{error}") from error
    if games_file.get("sha256") != actual_sha:
        raise EvaluationError("开发检查点 games.jsonl 已被改动（sha256 不符）")
    if games_file.get("count") != expected_games:
        raise EvaluationError("开发检查点 games.jsonl 行数不符")
    rows = _load_rows(games_path)
    completed = _validated_arm_deals(
        rows,
        seed_tuple=batch.seeds,
        arms={arm: spec},
        label="dev-checkpoint",
    )
    if len(completed) != expected_games:
        raise EvaluationError("开发检查点整批不完整（缺副 / 重复 / 半批）")
    baseline_rows, baseline_sha, _baseline_report = _load_verified_development_baseline(
        games_path=baseline_rows_path,
        batch=batch,
        run_root=run_root,
        ledger_root=ledger_root,
    )
    summary = report.get("summary")
    if not isinstance(summary, dict):
        raise EvaluationError("开发检查点报告缺 summary")
    if summary.get("checkpoint_arm") != arm:
        raise EvaluationError("开发检查点 summary.checkpoint_arm 不符")
    baseline_note = summary.get("baseline_rows")
    if not isinstance(baseline_note, Mapping):
        raise EvaluationError("开发检查点 summary 缺 baseline_rows 绑定")
    if Path(str(baseline_note.get("path"))).resolve() != Path(baseline_rows_path).resolve():
        raise EvaluationError("开发检查点基线路径与缓存基线不一致")
    if baseline_note.get("sha256") != baseline_sha or baseline_note.get("rows") != len(baseline_rows):
        raise EvaluationError("开发检查点基线 sha / 行数与缓存不一致")
    checkpoints = summary.get("checkpoints")
    if not isinstance(checkpoints, list) or len(checkpoints) != 1:
        raise EvaluationError("开发检查点 summary 必须恰好一个检查点")
    bootstrap = summary.get("bootstrap")
    comparisons = bootstrap.get("comparisons") if isinstance(bootstrap, Mapping) else None
    comparison = comparisons.get(f"{arm}_minus_bc") if isinstance(comparisons, Mapping) else None
    if not isinstance(comparison, Mapping):
        raise EvaluationError("开发检查点 summary 缺相对 BC 配对比较")
    resamples = int(comparison.get("resamples"))
    resample_seed = int(comparison.get("seed"))
    recomputed = summarize_development(
        list(baseline_rows) + list(rows),
        checkpoint_arms=[arm],
        resamples=resamples,
        seed=resample_seed,
    )
    recomputed_checkpoint = recomputed["checkpoints"][0]
    stored_checkpoint = checkpoints[0]
    if stored_checkpoint.get("arm") != arm:
        raise EvaluationError("开发检查点 summary 臂名不符")
    if abs(float(stored_checkpoint.get("mean_pp")) - float(recomputed_checkpoint["mean_pp"])) > 1e-9:
        raise EvaluationError("开发检查点 summary mean_pp 与原始行 / 基线重算不符")
    if [round(float(v), 12) for v in stored_checkpoint.get("ci95_pp", [])] != [
        round(float(v), 12) for v in recomputed_checkpoint["ci95_pp"]
    ]:
        raise EvaluationError("开发检查点 summary ci95_pp 与原始行 / 基线重算不符")
    expected_identity = registry.build_run_identity(
        batch_name="neural-dev-1",
        batch_seeds_sha256=batch.sha256,
        stage="dev-checkpoint",
        models={
            arm: str(spec["sha256"]),
            "baseline_rows_sha256": baseline_sha,
            **retry_models,
        },
        code_commit=str(report.get("code_commit")),
        environment_sha256=str(report.get("environment_sha256")),
    )
    expected_key = registry.run_key(expected_identity)
    registry_record = report.get("registry")
    if not isinstance(registry_record, dict) or registry_record.get("run_key") != expected_key:
        raise EvaluationError("开发检查点报告的登记键与报告内容不符")
    execution = report.get("execution")
    if not isinstance(execution, dict):
        raise EvaluationError("开发检查点报告缺 execution")
    effective_ledger_root = Path(
        ledger_root if ledger_root is not None else str(execution.get("ledger_root"))
    )
    effective_run_root = Path(
        run_root if run_root is not None else games_path.parent.parent
    )
    registry_handle = registry.RunRegistry(
        [effective_run_root],
        index_root=effective_ledger_root.parent / "registry",
    )
    primary = registry_handle.find_primary(expected_key)
    if (
        primary is None
        or primary.get("status") != "completed"
        or primary.get("run_id") != report.get("run_name")
    ):
        raise EvaluationError("开发检查点登记不是已完成的 primary")
    primary_metadata = primary.get("metadata")
    if isinstance(primary_metadata, dict) and primary_metadata.get("games_completed") not in (
        None,
        expected_games,
    ):
        raise EvaluationError("开发检查点登记的完成局数与报告不符")
    if retry_models:
        canonical_identity = registry.build_run_identity(
            batch_name="neural-dev-1",
            batch_seeds_sha256=batch.sha256,
            stage="dev-checkpoint",
            models={
                arm: str(spec["sha256"]),
                "baseline_rows_sha256": baseline_sha,
            },
            code_commit=str(report.get("code_commit")),
            environment_sha256=str(report.get("environment_sha256")),
        )
        canonical_primary = registry_handle.find_primary(
            registry.run_key(canonical_identity)
        )
        if (
            canonical_primary is None
            or canonical_primary.get("run_id") != canonical_run_name
            or canonical_primary.get("status") not in {"failed", "invalid"}
        ):
            raise EvaluationError("开发检查点补测缺少已失败的 canonical 前序登记")
        for prior in range(1, int(retry_attempt)):
            prior_identity = registry.build_run_identity(
                batch_name="neural-dev-1",
                batch_seeds_sha256=batch.sha256,
                stage="dev-checkpoint",
                models={
                    arm: str(spec["sha256"]),
                    "baseline_rows_sha256": baseline_sha,
                    "retry_of": canonical_run_name,
                    "retry_attempt": prior,
                },
                code_commit=str(report.get("code_commit")),
                environment_sha256=str(report.get("environment_sha256")),
            )
            prior_primary = registry_handle.find_primary(
                registry.run_key(prior_identity)
            )
            if (
                prior_primary is None
                or prior_primary.get("run_id")
                != f"{canonical_run_name}-retry-{prior:02d}"
                or prior_primary.get("status") not in {"failed", "invalid"}
            ):
                raise EvaluationError(
                    f"开发检查点补测缺少此前失败 attempt {prior} 的完整登记"
                )
    ledger = storage.ExecutionLedger(effective_ledger_root)
    matches = [
        record
        for _record_path, record in ledger.attempt_records()
        if record.get("execution_key") == execution.get("key")
        and record.get("attempt") == execution.get("attempt")
    ]
    if len(matches) != 1:
        raise EvaluationError("开发检查点的执行账本记录不唯一 / 缺失")
    attempt = matches[0]
    if (
        attempt.get("status") != "completed"
        or attempt.get("games_completed") != expected_games
        or attempt.get("games_started") != expected_games
    ):
        raise EvaluationError("开发检查点执行账本未完成或完成局数不符")
    return dict(report)


def _write_rows(path: Path, rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(storage.canonical_json(dict(row)) + "\n")
    return {
        "path": str(path),
        "count": len(rows),
        "sha256": storage.sha256_file(path),
    }


def _validated_arm_deals(
    rows: Sequence[Mapping[str, Any]],
    *,
    seed_tuple: Sequence[int],
    arms: Mapping[str, Mapping[str, Any]],
    label: str,
) -> list[int]:
    """按实际行核对臂 / 种子 / 模型 / 座位与重复；返回完整副，不用期望清单伪造完成。"""
    expected_arms = set(arms)
    allowed_seeds = {int(seed) for seed in seed_tuple}
    by_seed: dict[int, list[str]] = defaultdict(list)
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise EvaluationError(f"{label} 第 {index} 行不是对象")
        seed = row.get("seed")
        arm = str(row.get("arm"))
        if isinstance(seed, bool) or not isinstance(seed, int) or seed not in allowed_seeds:
            raise EvaluationError(f"{label} 第 {index} 行种子非法：{seed!r}")
        if arm not in expected_arms:
            raise EvaluationError(f"{label} 第 {index} 行臂名非法：{arm!r}")
        _require_focus_rows([row])
        spec = arms[arm]
        if row.get("weights_sha256") != spec.get("sha256"):
            raise EvaluationError(f"{label} seed={seed} arm={arm} 权重与登记不符")
        if row.get("policy_version") != spec.get("policy_version"):
            raise EvaluationError(f"{label} seed={seed} arm={arm} policy_version 与登记不符")
        stats.outcome_indicator(str(row.get("outcome")))
        by_seed[seed].append(arm)
    completed: list[int] = []
    for seed in seed_tuple:
        seen = by_seed.get(int(seed), [])
        if len(seen) != len(set(seen)):
            raise EvaluationError(f"{label} seed={seed} 出现重复臂行")
        if set(seen) == expected_arms:
            completed.append(int(seed))
    return completed


def _validated_direct_deals(
    rows: Sequence[Mapping[str, Any]],
    *,
    seed_tuple: Sequence[int],
    lines: Mapping[str, Mapping[str, Any]],
    bc_spec: Mapping[str, Any],
    label: str,
) -> list[int]:
    """按实际行核对直接交锋每个 deal_index 的 seed、换座、角色 / 位置、模型与重复。"""
    plan = {
        (int(item["deal_index"]), str(item["line"]), int(item["game"])): item
        for item in direct_game_plan(seed_tuple, tuple(lines))
    }
    seen: dict[tuple[int, str, int], Mapping[str, Any]] = {}
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise EvaluationError(f"{label} 第 {index} 行不是对象")
        try:
            key = (
                int(row["deal_index"]),
                str(row["line"]),
                int(row["game"]),
            )
            seed = int(row["seed"])
        except (KeyError, TypeError, ValueError) as error:
            raise EvaluationError(f"{label} 第 {index} 行缺 deal / line / game / seed") from error
        expected = plan.get(key)
        if expected is None:
            raise EvaluationError(f"{label} 出现计划外行：{key!r}")
        if key in seen:
            raise EvaluationError(f"{label} 出现重复行：{key!r}")
        if seed != int(expected["seed"]):
            raise EvaluationError(
                f"{label} deal_index={key[0]} 实际 seed={seed} != {expected['seed']}"
            )
        for field in ("ppo_seat", "bc_seat", "v16_seat"):
            if int(row.get(field)) != int(expected[field]):
                raise EvaluationError(
                    f"{label} {key!r} 的 {field} 不是计划换座：{row.get(field)!r}"
                )
        facts = whiteboard_facts(seed)
        for field, seat in (
            ("ppo_role", "ppo_seat"),
            ("bc_role", "bc_seat"),
            ("v16_role", "v16_seat"),
        ):
            expected_value = str(facts["seat_roles"][int(expected[seat])])
            if str(row.get(field)) != expected_value:
                raise EvaluationError(
                    f"{label} {key!r} 的 {field} 与白板事实不符：{row.get(field)!r}"
                )
        for field, seat in (
            ("ppo_position", "ppo_seat"),
            ("bc_position", "bc_seat"),
        ):
            expected_value = str(facts["seat_positions"][int(expected[seat])])
            if str(row.get(field)) != expected_value:
                raise EvaluationError(
                    f"{label} {key!r} 的 {field} 与白板事实不符：{row.get(field)!r}"
                )
        if str(row.get("v16_role")) != "farmer":
            raise EvaluationError(f"{label} {key!r} 的 v16 不在农民席")
        spec = lines[key[1]]
        if (
            row.get("ppo_weights_sha256") != spec.get("sha256")
            or row.get("ppo_policy_version") != spec.get("policy_version")
        ):
            raise EvaluationError(f"{label} {key!r} 的 PPO 模型绑定不符")
        if (
            row.get("bc_weights_sha256") != bc_spec.get("sha256")
            or row.get("bc_policy_version") != bc_spec.get("policy_version")
        ):
            raise EvaluationError(f"{label} {key!r} 的 BC 模型绑定不符")
        ppo_outcome = str(row.get("ppo_outcome"))
        stats.outcome_indicator(ppo_outcome)
        expected_bc = (
            "draw" if ppo_outcome == "draw" else ("loss" if ppo_outcome == "win" else "win")
        )
        if str(row.get("bc_outcome")) != expected_bc:
            raise EvaluationError(f"{label} {key!r} 的 BC 胜负与 PPO 不互补")
        seen[key] = row
    completed: list[int] = []
    for deal_index in range(len(seed_tuple)):
        if all(
            (deal_index, line, game) in seen
            for line in lines
            for game in (1, 2)
        ):
            completed.append(deal_index)
    return completed


def _consume_evaluation_batch_once(
    registry_handle: Any,
    *,
    resolved_root: Path,
    batch_name: str,
    batch_seeds_sha256: str,
    protocol: str,
    marker_name: str | None = None,
    marker_models: Mapping[str, Any] | None = None,
    marker_metadata: Mapping[str, Any] | None = None,
) -> None:
    """最终确认集只读一次：不随 code / environment 更换身份，消费标记本身组成主键。"""
    marker_name = marker_name or f"consumed-{batch_name}"
    marker_dir = storage.run_directory(resolved_root, marker_name)
    marker_dir.mkdir(parents=True, exist_ok=True)
    marker_metadata = {
        "protocol": protocol,
        "batch": batch_name,
        "one_shot": True,
        **dict(marker_metadata or {}),
    }
    identity = registry.build_run_identity(
        batch_name=batch_name,
        batch_seeds_sha256=batch_seeds_sha256,
        stage="final-batch-consumption",
        models=dict(marker_models or {"protocol": protocol, "one_shot": True}),
        code_commit="consumed-once",
        environment_sha256="consumed-once",
    )
    try:
        record = registry_handle.register(
            run_id=marker_name,
            run_dir=marker_dir,
            identity=identity,
            metadata=dict(marker_metadata),
        )
    except registry.DuplicateRunError as error:
        raise EvaluationError(
            f"{batch_name} 已作为最终确认集消费；只读一次，拒绝再次执行"
        ) from error
    registry_handle.finish(
        marker_name,
        status="completed",
        key=record["run_key"],
        metadata=dict(marker_metadata),
    )


def _execute_evaluation_stage(
    *,
    stage: str,
    run_name: str,
    batch_name: str,
    seeds: Sequence[int],
    arms: Mapping[str, Mapping[str, Any]] | None = None,
    lines: Mapping[str, Mapping[str, Any]] | None = None,
    bc_spec: Mapping[str, Any] | None = None,
    run_root: str | os.PathLike[str] | None = None,
    ledger_root: str | os.PathLike[str] | None = None,
    workers: int = 8,
    shard_deals: int = 25,
    planned_seconds: float,
    cap_seconds: float,
    planned_remaining_seconds: float | None,
    registry_models: Mapping[str, Any],
    expected_games: int,
    summary_builder: Any,
    summary_resamples: int = stats.PAIRED_BOOTSTRAP_RESAMPLES,
    summary_seed: int = stats.PAIRED_BOOTSTRAP_SEED,
    registry_metadata_extra: Mapping[str, Any] | None = None,
    report_extra: Mapping[str, Any] | None = None,
    ledger_metadata_extra: Mapping[str, Any] | None = None,
    protocol: str = "ticket04-evaluation-v1",
    registry_protocol: str | None = None,
    consume_batch_once: bool = False,
    batch_consumption_marker_name: str | None = None,
    batch_consumption_marker_models: Mapping[str, Any] | None = None,
    batch_consumption_marker_metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if not isinstance(stage, str) or not stage:
        raise EvaluationError("stage 必须是非空字符串")
    if not isinstance(protocol, str) or not protocol:
        raise EvaluationError("protocol 必须是非空字符串")
    if registry_protocol is not None and (
        not isinstance(registry_protocol, str) or not registry_protocol
    ):
        raise EvaluationError("registry_protocol 必须是非空字符串或 None")
    effective_registry_protocol = (
        registry.DEFAULT_PROTOCOL if registry_protocol is None else registry_protocol
    )
    if batch_name == "neural-final-2" and not consume_batch_once:
        raise EvaluationError("neural-final-2 必须开启 consume_batch_once")
    if batch_consumption_marker_name is not None and not consume_batch_once:
        raise EvaluationError("消费 marker 覆盖必须同时开启 consume_batch_once")
    if not isinstance(run_name, str) or not run_name:
        raise EvaluationError("run_name 必须是非空字符串")
    batch = _seed_batch(batch_name)
    seed_tuple = tuple(int(seed) for seed in seeds)
    if seed_tuple != tuple(batch.seeds):
        raise EvaluationError(f"评测种子与 {batch_name} 登记种子不一致")
    if (arms is None) == (lines is None):
        raise EvaluationError("arms 与 lines 必须恰好提供一个")
    if arms is not None:
        if not arms:
            raise EvaluationError("评测没有臂")
        expected = len(seed_tuple) * len(arms)
    else:
        if not lines or bc_spec is None:
            raise EvaluationError("直接交锋缺 lines 或 bc 模型")
        expected = len(seed_tuple) * len(lines) * 2
    if expected != expected_games:
        raise EvaluationError(
            f"expected_games={expected_games} != 按批计算 {expected}"
        )
    if isinstance(shard_deals, bool) or not isinstance(shard_deals, int) or shard_deals < 1:
        raise EvaluationError(f"shard_deals 必须是正整数：{shard_deals!r}")
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise EvaluationError(f"workers 必须是正整数：{workers!r}")
    if workers > storage.MAX_WORKERS:
        raise EvaluationError(f"workers={workers} 超过上限 {storage.MAX_WORKERS}")
    task_count = max(1, math.ceil(len(seed_tuple) / shard_deals))
    warmup_task_limit = min(workers, task_count)
    bc.configure_single_thread()
    resolved_root = storage.require_run_root(storage.resolve_run_root(run_root))
    run_dir = storage.run_directory(resolved_root, run_name)
    if run_dir.exists():
        raise EvaluationError(f"评测 run 目录已存在，拒绝覆盖：{run_dir}")
    code = storage.git_state()
    if code.get("dirty"):
        raise EvaluationError("正式评测拒绝 dirty worktree；先提交并保持工作树清洁")
    code_commit = str(code.get("commit") or "unknown")
    environment = storage.environment_summary(
        {
            "mode": f"evaluation-{stage}",
            "same_face_policy": SAME_FACE_POLICY_SEMANTIC_V2,
        }
    )
    environment_sha = storage.sha256_text(storage.canonical_json(environment))
    ledger = storage.ExecutionLedger(ledger_root)
    registry_index_root = Path(ledger.root).parent / "registry"
    registry_handle = registry.RunRegistry(
        [resolved_root],
        index_root=registry_index_root,
        protocol=effective_registry_protocol,
    )
    identity = registry.build_run_identity(
        batch_name=batch_name,
        batch_seeds_sha256=batch.sha256,
        stage=stage,
        models=registry_models,
        code_commit=code_commit,
        environment_sha256=environment_sha,
    )
    run_dir.mkdir(parents=True)
    registry_record = registry_handle.register(
        run_id=run_name,
        run_dir=run_dir,
        identity=identity,
        metadata={
            "protocol": protocol,
            "stage": stage,
            "batch": batch_name,
            "seeds": len(seed_tuple),
            "expected_games": expected,
            **dict(registry_metadata_extra or {}),
        },
    )
    ledger_identity = {
        "protocol": protocol,
        "stage": stage,
        "batch": batch_name,
        "batch_seeds_sha256": batch.sha256,
        "models": dict(registry_models),
        "code_commit": code_commit,
        "environment_sha256": environment_sha,
    }
    ledger_handle = ledger.begin(
        identity=ledger_identity,
        stage=stage,
        run_name=run_name,
        run_dir=run_dir,
        planned_seconds=float(planned_seconds),
        cap_seconds=float(cap_seconds),
        metadata={
            "batch": batch_name,
            "seeds": len(seed_tuple),
            "expected_games": expected,
            **dict(ledger_metadata_extra or {}),
        },
    )
    progress = {
        "games_started": 0,
        "games_completed": 0,
        "worker_seconds": 0.0,
        "peak_rss_worker_mib": 0.0,
    }
    guard: storage.RuntimeGuard | None = None
    started = time.perf_counter()
    started_iso = str(ledger_handle.record.get("started_utc"))
    in_flight_state: dict[str, Any] = {
        "tasks_in_flight": 0,
        "units_in_flight": 0.0,
        "tasks_completed": 0,
    }
    rows: list[dict[str, Any]] = []
    stage_error: BaseException | None = None
    try:
        guard = storage.RuntimeGuard(
            ledger,
            ledger_handle,
            stage=stage,
            planned_seconds=float(planned_seconds),
            cap_seconds=float(cap_seconds),
            planned_overhead_seconds=min(60.0, float(planned_seconds) * 0.1),
            planned_remaining_seconds=planned_remaining_seconds,
        )
        guard.check(completed=0, total=float(expected), label="start")
        guard.begin_work()
        if consume_batch_once:
            # 设置 / 登记 / 账本都就绪后才消费；中途失败按新尝试另签，不静默重跑。
            _consume_evaluation_batch_once(
                registry_handle,
                resolved_root=resolved_root,
                batch_name=batch_name,
                batch_seeds_sha256=batch.sha256,
                protocol=protocol,
                marker_name=batch_consumption_marker_name,
                marker_models=batch_consumption_marker_models,
                marker_metadata=batch_consumption_marker_metadata,
            )

        def on_result(result: Mapping[str, Any]) -> None:
            progress["games_started"] += int(result.get("games_started", 0))
            progress["games_completed"] += int(result.get("games_completed", 0))
            progress["worker_seconds"] += float(result.get("elapsed_seconds", 0.0))
            peak = float(result.get("peak_rss_mib", 0.0))
            progress["peak_rss_worker_mib"] = max(
                float(progress["peak_rss_worker_mib"]), peak
            )
            if peak > storage.WORKER_MEMORY_LIMIT_MIB:
                raise storage.MemoryLimitError(
                    f"worker 峰值 RSS {peak:.1f} MiB 超过上限 "
                    f"{storage.WORKER_MEMORY_LIMIT_MIB:.1f} MiB"
                )
            guard.check(
                completed=float(progress["games_completed"]),
                total=float(expected),
                label=f"task {result.get('task_id', '?')}",
                counts=dict(progress),
                in_flight_units=float(in_flight_state["units_in_flight"]),
                warmup=int(in_flight_state["tasks_completed"]) < warmup_task_limit,
            )

        def poll() -> None:
            guard.check(
                completed=float(progress["games_completed"]),
                total=float(expected),
                label="poll",
                counts=dict(progress),
                in_flight_units=float(in_flight_state["units_in_flight"]),
                warmup=int(in_flight_state["tasks_completed"]) < warmup_task_limit,
            )

        if arms is not None:
            result = evaluate_arms(
                seeds=seed_tuple,
                arms=arms,
                workers=workers,
                shard_deals=shard_deals,
                run_dir=run_dir,
                code_commit=code_commit,
                environment=environment,
                on_result=on_result,
                poll=poll,
                in_flight_state=in_flight_state,
            )
        else:
            result = evaluate_direct(
                seeds=seed_tuple,
                lines=lines or {},
                bc_spec=bc_spec or {},
                workers=workers,
                shard_deals=shard_deals,
                run_dir=run_dir,
                code_commit=code_commit,
                environment=environment,
                on_result=on_result,
                poll=poll,
                in_flight_state=in_flight_state,
            )
        scheduler = result["scheduler"]
        rows = list(result["rows"])
        if (
            scheduler.get("errors")
            or scheduler.get("stop_requested")
            or int(scheduler.get("tasks_completed", 0))
            != int(scheduler.get("tasks_total", -1))
            or int(scheduler.get("tasks_not_submitted", 0)) != 0
            or int(progress["games_completed"]) != expected
        ):
            raise EvaluationError(
                f"评测未完成：errors={scheduler.get('errors')} "
                f"games={progress['games_completed']}/{expected}"
            )
        if arms is not None:
            completed_deals = _validated_arm_deals(
                rows, seed_tuple=seed_tuple, arms=arms, label=stage
            )
            registry.validate_evaluation_batch(
                expected_deals=seed_tuple,
                completed_deals=completed_deals,
                deal_ids=completed_deals,
                expected_deal_sha=registry.deal_sha256(seed_tuple),
            )
        else:
            completed_deals = _validated_direct_deals(
                rows,
                seed_tuple=seed_tuple,
                lines=lines or {},
                bc_spec=bc_spec or {},
                label=stage,
            )
            registry.validate_evaluation_batch(
                expected_deals=list(range(len(seed_tuple))),
                completed_deals=completed_deals,
                deal_ids=completed_deals,
                expected_deal_sha=registry.deal_sha256(tuple(range(len(seed_tuple)))),
            )
        rows_info = _write_rows(run_dir / "games.jsonl", rows)
        summary = summary_builder(rows) if summary_builder is not None else None
        guard.check(
            completed=float(progress["games_completed"]),
            total=float(expected),
            label="summary-complete",
            counts=dict(progress),
        )
        wall_seconds = time.perf_counter() - started
        report: dict[str, Any] = {
            "kind": "evaluation_stage",
            "schema_version": 1,
            "status": "complete",
            "protocol": protocol,
            "registry_protocol": effective_registry_protocol,
            "stage": stage,
            "run_name": run_name,
            "batch": batch_name,
            "batch_seeds_sha256": batch.sha256,
            "seed_count": len(seed_tuple),
            "models": dict(arms or lines or {}),
            "bc_model": dict(bc_spec) if bc_spec else None,
            "code": code,
            "code_commit": code_commit,
            "environment": environment,
            "environment_sha256": environment_sha,
            "expected_games": expected,
            "games_completed": int(progress["games_completed"]),
            "worker_seconds": round(float(progress["worker_seconds"]), 6),
            "parent_peak_rss_mib": storage.peak_rss_mib(),
            "worker_peak_rss_mib": round(
                float(progress["peak_rss_worker_mib"]), 2
            ),
            "errors": 0,
            "retries": 0,
            "duplicate_audit": "registry blocked any duplicate run key",
            "games_file": rows_info,
            "summary": summary,
            "execution": {
                "key": ledger_handle.execution_key,
                "attempt": ledger_handle.attempt,
                "prior_attempts": int(ledger_handle.attempt - 1),
                "planned_seconds": float(planned_seconds),
                "cap_seconds": float(cap_seconds),
                "ledger_root": str(ledger.root),
            },
            "registry": registry_record,
            "guard": guard.last_summary,
            "started_utc": started_iso,
            "finished_utc": storage.now_iso(),
            "wall_seconds": round(wall_seconds, 6),
        }
        if report_extra:
            overlap = set(report_extra) & set(report)
            if overlap:
                raise EvaluationError(f"report_extra 覆盖保留字段：{sorted(overlap)}")
            report.update(dict(report_extra))
        storage.atomic_write_json(run_dir / "report.json", report)
        registry_handle.finish(
            run_name,
            status="completed",
            key=registry_record["run_key"],
            metadata={
                "games_completed": int(progress["games_completed"]),
                "report_path": str(run_dir / "report.json"),
            },
        )
        ledger.finish(
            ledger_handle,
            status="completed",
            wall_seconds=wall_seconds,
            worker_seconds=float(progress["worker_seconds"]),
            games_started=int(progress["games_started"]),
            games_completed=int(progress["games_completed"]),
            extra={"stage": stage, "report_path": str(run_dir / "report.json")},
        )
        return report
    except registry.EvaluationBatchError as error:
        stage_error = error
        if guard is not None:
            guard.check(
                completed=float(progress["games_completed"]),
                total=float(expected),
                label="batch-invalid",
                counts=dict(progress),
            )
        raise
    except BaseException as error:  # noqa: BLE001
        stage_error = error
        raise
    finally:
        if stage_error is not None and not ledger_handle.finished:
            status = (
                "invalid"
                if isinstance(stage_error, registry.EvaluationBatchError)
                else "failed"
            )
            try:
                registry_handle.finish(
                    run_name,
                    status=status,
                    key=registry_record["run_key"],
                    error=f"{type(stage_error).__name__}: {stage_error}",
                )
            except Exception:
                pass
            try:
                ledger.finish(
                    ledger_handle,
                    status="failed",
                    wall_seconds=time.perf_counter() - started,
                    worker_seconds=float(progress["worker_seconds"]),
                    games_started=int(progress["games_started"]),
                    games_completed=int(progress["games_completed"]),
                    error=f"{type(stage_error).__name__}: {stage_error}",
                )
            except Exception:
                pass


def run_development_baseline(
    *,
    bc_run_dir: str | os.PathLike[str],
    run_root: str | os.PathLike[str] | None = None,
    run_name: str = "neural-dev-baseline",
    workers: int = 8,
    shard_deals: int = 25,
    ledger_root: str | os.PathLike[str] | None = None,
    planned_seconds: float = 600.0,
    cap_seconds: float = 660.0,
    planned_remaining_seconds: float | None = None,
) -> dict[str, Any]:
    """开发集 BC / BC+ 两臂基线（512 副 × 2 臂 = 1,024 局；只执行一次）。"""
    frozen = ppo.load_ticket03_models(bc_run_dir)
    batch = _seed_batch("neural-dev-1")
    arms = {
        "bc": {
            **frozen["models"]["bc"],
            "policy_version": "bc",
        },
        "bc_plus": {
            **frozen["models"]["bc_plus"],
            "policy_version": "bc_plus",
        },
    }
    models = {arm: spec["sha256"] for arm, spec in arms.items()}
    return _execute_evaluation_stage(
        stage="dev-baseline",
        run_name=run_name,
        batch_name="neural-dev-1",
        seeds=batch.seeds,
        arms=arms,
        run_root=run_root,
        ledger_root=ledger_root,
        workers=workers,
        shard_deals=shard_deals,
        planned_seconds=planned_seconds,
        cap_seconds=cap_seconds,
        planned_remaining_seconds=planned_remaining_seconds,
        registry_models=models,
        expected_games=len(batch.seeds) * 2,
        summary_builder=lambda rows: {
            "n_deals": len(batch.seeds),
            "arms": ["bc", "bc_plus"],
            "note": "baseline rows cached for later checkpoint pairing",
        },
    )


def _development_checkpoint_canonical_name(line: str, completed_blocks: int) -> str:
    return f"dev-{line}-{completed_blocks:05d}"


def _development_checkpoint_registry_key(
    *,
    arm: str,
    weights_sha256: str,
    baseline_sha256: str,
    retry_of: str | None = None,
    retry_attempt: int | None = None,
) -> str:
    batch = _seed_batch("neural-dev-1")
    code = storage.git_state()
    if code.get("dirty"):
        raise EvaluationError("开发检查点补测拒绝 dirty worktree")
    environment = storage.environment_summary(
        {
            "mode": "evaluation-dev-checkpoint",
            "same_face_policy": SAME_FACE_POLICY_SEMANTIC_V2,
        }
    )
    models: dict[str, Any] = {
        arm: str(weights_sha256),
        "baseline_rows_sha256": str(baseline_sha256),
    }
    if retry_of is not None:
        models["retry_of"] = str(retry_of)
        models["retry_attempt"] = int(retry_attempt or 0)
    identity = registry.build_run_identity(
        batch_name="neural-dev-1",
        batch_seeds_sha256=batch.sha256,
        stage="dev-checkpoint",
        models=models,
        code_commit=str(code.get("commit") or "unknown"),
        environment_sha256=storage.sha256_text(storage.canonical_json(environment)),
    )
    return registry.run_key(identity)


def _development_checkpoint_registry_context(
    run_root: str | os.PathLike[str] | None,
    ledger_root: str | os.PathLike[str] | None,
) -> tuple[Path, Any, Any]:
    resolved_root = storage.require_run_root(storage.resolve_run_root(run_root))
    ledger = storage.ExecutionLedger(ledger_root)
    registry_handle = registry.RunRegistry(
        [resolved_root], index_root=Path(ledger.root).parent / "registry"
    )
    return resolved_root, ledger, registry_handle


def _validate_first_development_checkpoint_dispatch(
    *,
    line: str,
    completed_blocks: int,
    arm: str,
    weights_sha256: str,
    baseline_sha256: str,
    run_root: str | os.PathLike[str] | None,
    ledger_root: str | os.PathLike[str] | None,
    run_name: str | None,
) -> str:
    """公开开发检查点入口的首次派发校验：规范目录、无前序登记、无现存目录。"""
    canonical_name = _development_checkpoint_canonical_name(line, completed_blocks)
    if run_name is not None and run_name != canonical_name:
        raise EvaluationError(
            "公开开发检查点入口只能使用规范目录名；补测必须经过授权前序检查"
        )
    resolved_root, _ledger, registry_handle = _development_checkpoint_registry_context(
        run_root, ledger_root
    )
    canonical_key = _development_checkpoint_registry_key(
        arm=arm, weights_sha256=weights_sha256, baseline_sha256=baseline_sha256
    )
    if registry_handle.find_primary(canonical_key) is not None:
        raise EvaluationError("规范开发检查点已有派发登记；公开入口只允许首次评测")
    retry_prefix = f"{canonical_name}-retry-"
    any_prior = [
        record
        for record in registry_handle.records()
        if (
            record.get("run_id") == canonical_name
            or str(record.get("run_id", "")).startswith(retry_prefix)
        )
        and (record.get("identity") or {}).get("stage") == "dev-checkpoint"
    ]
    if any_prior or any(resolved_root.glob(f"{retry_prefix}*")):
        raise EvaluationError("规范开发检查点已有派发记录；公开入口只允许首次评测")
    canonical_dir = storage.run_directory(resolved_root, canonical_name)
    if canonical_dir.exists():
        raise EvaluationError(f"评测 run 目录已存在，拒绝覆盖：{canonical_dir}")
    return canonical_name


def _validate_development_retry_chain(
    *,
    line: str,
    completed_blocks: int,
    arm: str,
    weights_sha256: str,
    baseline_sha256: str,
    run_root: str | os.PathLike[str] | None,
    ledger_root: str | os.PathLike[str] | None,
    retry_attempt: int,
) -> tuple[str, str]:
    """补测派发前的完整前序校验：规范 canonical 失败、前序逐次失败、本 attempt 未派发。"""
    if (
        isinstance(retry_attempt, bool)
        or not isinstance(retry_attempt, int)
        or retry_attempt < 1
    ):
        raise EvaluationError("开发检查点补测 attempt 必须是正整数")
    canonical_name = _development_checkpoint_canonical_name(line, completed_blocks)
    resolved_root, _ledger, registry_handle = _development_checkpoint_registry_context(
        run_root, ledger_root
    )
    canonical_dir = storage.run_directory(resolved_root, canonical_name)
    if not canonical_dir.is_dir():
        raise EvaluationError("原开发检查点评测目录不存在；不得直接补测")
    if (canonical_dir / "report.json").is_file():
        raise EvaluationError("原开发检查点已有报告；不得新派发补测")
    canonical_key = _development_checkpoint_registry_key(
        arm=arm, weights_sha256=weights_sha256, baseline_sha256=baseline_sha256
    )
    canonical_primary = registry_handle.find_primary(canonical_key)
    if (
        canonical_primary is None
        or canonical_primary.get("run_id") != canonical_name
        or canonical_primary.get("status") not in {"failed", "invalid"}
    ):
        raise EvaluationError("原开发检查点未登记为 failed / invalid；不得补测")
    for prior in range(1, retry_attempt):
        prior_name = f"{canonical_name}-retry-{prior:02d}"
        prior_dir = storage.run_directory(resolved_root, prior_name)
        if not prior_dir.is_dir():
            raise EvaluationError(f"开发检查点补测缺少前序目录 {prior_name}")
        if (prior_dir / "report.json").is_file():
            raise EvaluationError(f"开发检查点补测前序 {prior_name} 已有报告")
        prior_key = _development_checkpoint_registry_key(
            arm=arm,
            weights_sha256=weights_sha256,
            baseline_sha256=baseline_sha256,
            retry_of=canonical_name,
            retry_attempt=prior,
        )
        prior_primary = registry_handle.find_primary(prior_key)
        if (
            prior_primary is None
            or prior_primary.get("run_id") != prior_name
            or prior_primary.get("status") not in {"failed", "invalid"}
        ):
            raise EvaluationError(f"开发检查点补测前序 {prior_name} 未失败或登记不符")
    current_name = f"{canonical_name}-retry-{retry_attempt:02d}"
    current_key = _development_checkpoint_registry_key(
        arm=arm,
        weights_sha256=weights_sha256,
        baseline_sha256=baseline_sha256,
        retry_of=canonical_name,
        retry_attempt=retry_attempt,
    )
    if registry_handle.find_primary(current_key) is not None:
        raise EvaluationError(f"补测 {current_name} 已有登记；不得重复派发")
    current_dir = storage.run_directory(resolved_root, current_name)
    if current_dir.exists():
        raise EvaluationError(f"补测目录 {current_dir} 已存在；不得覆盖或跳号")
    return canonical_name, current_name


def _run_development_checkpoint_impl(
    *,
    line: str,
    completed_blocks: int,
    checkpoint_dir: str | os.PathLike[str],
    policy_version: str,
    weights_sha256: str,
    baseline_rows_path: str | os.PathLike[str],
    run_root: str | os.PathLike[str] | None = None,
    run_name: str | None = None,
    workers: int = 8,
    shard_deals: int = 25,
    ledger_root: str | os.PathLike[str] | None = None,
    planned_seconds: float = 300.0,
    cap_seconds: float = 330.0,
    planned_remaining_seconds: float | None = None,
    resamples: int = stats.PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = stats.PAIRED_BOOTSTRAP_SEED,
    allow_rerun: bool = False,
    retry_of: str | None = None,
    retry_attempt: int | None = None,
    rerun_reason: str | None = None,
    ledger_metadata_extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """首次与授权补测共用的内部执行体；补测必须经过前序校验和显式授权。"""
    batch = _seed_batch("neural-dev-1")
    arm = checkpoint_arm_name(line, completed_blocks)
    canonical_name = _development_checkpoint_canonical_name(line, completed_blocks)
    retry_requested = (
        allow_rerun
        or retry_of is not None
        or retry_attempt is not None
        or rerun_reason is not None
    )
    if retry_requested:
        if (
            not allow_rerun
            or not isinstance(retry_of, str)
            or not retry_of
            or retry_of != canonical_name
            or isinstance(retry_attempt, bool)
            or not isinstance(retry_attempt, int)
            or retry_attempt < 1
            or not isinstance(rerun_reason, str)
            or not rerun_reason.strip()
        ):
            raise EvaluationError(
                "开发检查点补测必须显式 allow_rerun + retry_of / retry_attempt / rerun_reason"
            )
        retry_metadata: dict[str, Any] = {
            "retry_of": retry_of,
            "retry_attempt": int(retry_attempt),
            "rerun_reason": str(rerun_reason),
        }
    else:
        retry_metadata = {}
    child_ledger_metadata = {
        **dict(ledger_metadata_extra or {}),
        **retry_metadata,
    }
    arm_spec = {
        "dir": str(Path(checkpoint_dir) / "model"),
        "sha256": str(weights_sha256),
        "policy_version": str(policy_version),
    }
    baseline_rows, baseline_sha, _baseline_report = _load_verified_development_baseline(
        games_path=baseline_rows_path,
        batch=batch,
        run_root=run_root,
        ledger_root=ledger_root,
    )
    run_name = run_name or canonical_name
    if retry_requested:
        expected_canonical, expected_retry = _validate_development_retry_chain(
            line=line,
            completed_blocks=completed_blocks,
            arm=arm,
            weights_sha256=str(weights_sha256),
            baseline_sha256=baseline_sha,
            run_root=run_root,
            ledger_root=ledger_root,
            retry_attempt=int(retry_attempt),
        )
        if expected_canonical != retry_of or run_name != expected_retry:
            raise EvaluationError("开发检查点补测身份与前序校验不一致")
    else:
        _validate_first_development_checkpoint_dispatch(
            line=line,
            completed_blocks=completed_blocks,
            arm=arm,
            weights_sha256=str(weights_sha256),
            baseline_sha256=baseline_sha,
            run_root=run_root,
            ledger_root=ledger_root,
            run_name=run_name,
        )
    registry_models: dict[str, Any] = {
        arm: arm_spec["sha256"],
        "baseline_rows_sha256": baseline_sha,
        **(
            {
                "retry_of": retry_metadata["retry_of"],
                "retry_attempt": retry_metadata["retry_attempt"],
            }
            if retry_metadata
            else {}
        ),
    }

    def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
        combined = list(baseline_rows) + list(rows)
        summary = summarize_development(
            combined,
            checkpoint_arms=[arm],
            resamples=resamples,
            seed=seed,
        )
        summary["checkpoint_arm"] = arm
        summary["baseline_rows"] = {
            "path": str(baseline_rows_path),
            "sha256": baseline_sha,
            "rows": len(baseline_rows),
        }
        return summary

    return _execute_evaluation_stage(
        stage="dev-checkpoint",
        run_name=run_name,
        batch_name="neural-dev-1",
        seeds=batch.seeds,
        arms={arm: arm_spec},
        run_root=run_root,
        ledger_root=ledger_root,
        workers=workers,
        shard_deals=shard_deals,
        planned_seconds=planned_seconds,
        cap_seconds=cap_seconds,
        planned_remaining_seconds=planned_remaining_seconds,
        registry_models=registry_models,
        expected_games=len(batch.seeds),
        summary_builder=summarize,
        registry_metadata_extra=retry_metadata or None,
        report_extra=retry_metadata or None,
        ledger_metadata_extra=child_ledger_metadata or None,
    )


def run_development_checkpoint(
    *,
    line: str,
    completed_blocks: int,
    checkpoint_dir: str | os.PathLike[str],
    policy_version: str,
    weights_sha256: str,
    baseline_rows_path: str | os.PathLike[str],
    run_root: str | os.PathLike[str] | None = None,
    run_name: str | None = None,
    workers: int = 8,
    shard_deals: int = 25,
    ledger_root: str | os.PathLike[str] | None = None,
    planned_seconds: float = 300.0,
    cap_seconds: float = 330.0,
    planned_remaining_seconds: float | None = None,
    resamples: int = stats.PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = stats.PAIRED_BOOTSTRAP_SEED,
    ledger_metadata_extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """公开入口只允许首次开发检查点评测；补测只能经授权前序检查的内部入口。"""
    return _run_development_checkpoint_impl(
        line=line,
        completed_blocks=completed_blocks,
        checkpoint_dir=checkpoint_dir,
        policy_version=policy_version,
        weights_sha256=weights_sha256,
        baseline_rows_path=baseline_rows_path,
        run_root=run_root,
        run_name=run_name,
        workers=workers,
        shard_deals=shard_deals,
        ledger_root=ledger_root,
        planned_seconds=planned_seconds,
        cap_seconds=cap_seconds,
        planned_remaining_seconds=planned_remaining_seconds,
        resamples=resamples,
        seed=seed,
        allow_rerun=False,
        ledger_metadata_extra=ledger_metadata_extra,
    )


def _resolve_formal_ppo_models(
    *,
    line_run_dirs: Mapping[str, str | os.PathLike[str]] | None,
    ppo_models: Mapping[str, Mapping[str, Any]] | None,
    expected_lines: tuple[str, ...] = ("ppo-1", "ppo-2"),
    current_code_lines: Sequence[str] | None = None,
    expected_code_commit: str | None = None,
) -> dict[str, dict[str, Any]]:
    """正式最终 / 直接交锋：只从已完成 line manifest 取开发最佳并核对冻结代码 / 环境。

    ``current_code_lines`` 为 None 时所有线都必须与当前代码 / 环境一致（旧四臂最终与直接
    交锋）；票 08 六臂只要求两条新 treatment 线对应当前代码，旧 mixed control 作为历史
    control 保留其原 commit / 环境（其 4k 前缀复用资格由对照等价预检单独把关）。
    """
    if line_run_dirs is None:
        raise EvaluationError(
            "正式评测必须提供 line-run 目录以核对完成 / 早停、开发最佳检查点及权重；"
            "不能只信 ppo_models"
        )
    if set(line_run_dirs) != set(expected_lines):
        raise EvaluationError(
            f"正式评测 line_run_dirs 必须恰好是 {list(expected_lines)}：{sorted(line_run_dirs)}"
        )
    require_current = set(
        expected_lines if current_code_lines is None else current_code_lines
    )
    if not require_current <= set(expected_lines):
        raise EvaluationError(
            f"current_code_lines 必须是 {list(expected_lines)} 的子集：{sorted(require_current)}"
        )
    code = storage.git_state()
    if not isinstance(code, Mapping) or code.get("dirty"):
        raise EvaluationError("正式评测拒绝 dirty worktree；必须先提交并保持工作树清洁")
    current_commit = code.get("commit")
    required_training_commit = (
        current_commit if expected_code_commit is None else expected_code_commit
    )
    resolved: dict[str, dict[str, Any]] = {}
    for line in expected_lines:
        info = ppo.best_checkpoint_model_from_line(line_run_dirs[line], line)
        if line in require_current:
            if info.get("code_commit") != required_training_commit:
                raise EvaluationError(
                    f"{line} 的训练代码 commit {info.get('code_commit')!r} 与预期 "
                    f"{required_training_commit!r} 不一致"
                )
            current_environment = ppo.training_environment_summary(line)
            current_environment_sha = storage.sha256_text(
                storage.canonical_json(current_environment)
            )
            if info.get("environment_sha256") != current_environment_sha:
                raise EvaluationError(f"{line} 的训练环境摘要与当前不一致")
        resolved[line] = info
    if ppo_models is not None:
        if set(ppo_models) != set(expected_lines):
            raise EvaluationError(
                f"ppo_models 必须恰好含 {list(expected_lines)}"
            )
        for line in expected_lines:
            supplied = ppo_models[line]
            expected = resolved[line]["model"]
            if str(supplied.get("sha256")) != expected["sha256"]:
                raise EvaluationError(f"{line} 传入模型权重与 line 最佳检查点不符")
            if Path(str(supplied.get("dir"))).resolve() != Path(expected["dir"]).resolve():
                raise EvaluationError(f"{line} 传入模型目录与 line 最佳检查点不符")
            if (
                "policy_version" in supplied
                and str(supplied.get("policy_version")) != expected["policy_version"]
            ):
                raise EvaluationError(f"{line} 传入 policy_version 与 line 最佳检查点不符")
    return {line: info["model"] for line, info in resolved.items()}


def _ticket03_sensitivity_reference(bc_run_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """票 03 已有配对结果：只作明确标注的方差 / 2pp 敏感性分析，不重采、不并入判据。"""
    path = Path(bc_run_dir) / "reference" / "results.json"
    try:
        reference = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise EvaluationError(f"读不到票 03 配对参照：{path}：{error}") from error
    summary = reference.get("summary") if isinstance(reference, Mapping) else None
    comparisons = summary.get("comparisons") if isinstance(summary, Mapping) else None
    comparison = (
        comparisons.get("bc_plus_minus_bc")
        if isinstance(comparisons, Mapping)
        else None
    )
    if not isinstance(comparison, Mapping):
        raise EvaluationError("票 03 配对参照缺 bc_plus_minus_bc 比较")
    return {
        "source": str(path),
        "label": "ticket03_reference_sensitivity_only",
        "n_deals": int(summary.get("n_deals")) if summary.get("n_deals") is not None else None,
        "n_games": 2 * int(summary.get("n_deals")) if summary.get("n_deals") is not None else None,
        "bc_plus_minus_bc": dict(comparison),
        "note": (
            "票 03 的 1,000 副 BC / BC+ 配对参照；只用于 2pp 分辨能力 / 方差的敏感性说明，"
            "不是票 04 的 448 短测（短测各组使用不同种子，不能当同副配对），"
            "不重采、不并入最终主判据或选模"
        ),
    }


def run_final_evaluation(
    *,
    bc_run_dir: str | os.PathLike[str],
    ppo_models: Mapping[str, Mapping[str, Any]] | None = None,
    line_run_dirs: Mapping[str, str | os.PathLike[str]] | None = None,
    run_root: str | os.PathLike[str] | None = None,
    run_name: str = "neural-final-eval",
    workers: int = 8,
    shard_deals: int = 25,
    ledger_root: str | os.PathLike[str] | None = None,
    planned_seconds: float = 9_000.0,
    cap_seconds: float = 9_900.0,
    planned_remaining_seconds: float | None = None,
    resamples: int = stats.PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = stats.PAIRED_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """最终共同对手主评测：4,096 副 × 4 臂 = 16,384 局；只读一次。"""
    frozen = ppo.load_ticket03_models(bc_run_dir)
    resolved_models = _resolve_formal_ppo_models(
        line_run_dirs=line_run_dirs,
        ppo_models=ppo_models,
    )
    batch = _seed_batch("neural-final-1")
    arms = {
        "ppo-1": dict(resolved_models["ppo-1"]),
        "ppo-2": dict(resolved_models["ppo-2"]),
        "bc": {
            **frozen["models"]["bc"],
            "policy_version": "bc",
        },
        "bc_plus": {
            **frozen["models"]["bc_plus"],
            "policy_version": "bc_plus",
        },
    }
    models = {arm: spec["sha256"] for arm, spec in arms.items()}

    def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
        summary = summarize_final(
            rows,
            guardrail_status=frozen["guardrail"],
            resamples=resamples,
            seed=seed,
        )
        summary["sensitivity_ticket03"] = _ticket03_sensitivity_reference(bc_run_dir)
        return summary

    return _execute_evaluation_stage(
        stage="final",
        run_name=run_name,
        batch_name="neural-final-1",
        seeds=batch.seeds,
        arms=arms,
        run_root=run_root,
        ledger_root=ledger_root,
        workers=workers,
        shard_deals=shard_deals,
        planned_seconds=planned_seconds,
        cap_seconds=cap_seconds,
        planned_remaining_seconds=planned_remaining_seconds,
        registry_models=models,
        expected_games=len(batch.seeds) * 4,
        summary_builder=summarize,
    )


def _verify_ticket08_control_best(
    line_run_dirs: Mapping[str, str | os.PathLike[str]],
) -> None:
    """六臂复用旧 mixed control 时，两线最佳必须仍是冻结的 4k / 24k。"""
    for line, expected in TICKET08_CONTROL_BEST.items():
        if line not in line_run_dirs:
            raise EvaluationError(f"六臂最终确认缺旧 control 线 {line}")
        info = ppo.best_checkpoint_model_from_line(line_run_dirs[line], line)
        if int(info.get("best_checkpoint")) != int(expected["completed_blocks"]):
            raise EvaluationError(
                f"旧 control {line} 最佳检查点不是冻结值 "
                f"{expected['completed_blocks']}k"
            )
        if str((info.get("model") or {}).get("sha256")) != expected["weights_sha256"]:
            raise EvaluationError(f"旧 control {line} 最佳权重不是冻结值")


def _execute_final2_stage(
    *,
    bc_run_dir: str | os.PathLike[str],
    frozen: Mapping[str, Any],
    resolved_models: Mapping[str, Mapping[str, Any]],
    preflight_evidence: Mapping[str, Any],
    run_root: str | os.PathLike[str] | None,
    run_name: str,
    workers: int,
    shard_deals: int,
    ledger_root: str | os.PathLike[str] | None,
    planned_seconds: float,
    cap_seconds: float,
    planned_remaining_seconds: float | None,
    resamples: int,
    seed: int,
    batch_consumption_marker_name: str | None = None,
    batch_consumption_marker_models: Mapping[str, Any] | None = None,
    batch_consumption_marker_metadata: Mapping[str, Any] | None = None,
    report_extra: Mapping[str, Any] | None = None,
    registry_metadata_extra: Mapping[str, Any] | None = None,
    ledger_metadata_extra: Mapping[str, Any] | None = None,
    summary_extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """六臂 final-2 的共享执行尾段；默认入口与一次性技术重试共用。"""
    batch = _seed_batch("neural-final-2")
    arms = {
        line: dict(resolved_models[line]) for line in FINAL2_LINE_ARMS
    }
    arms["bc"] = {
        **frozen["models"]["bc"],
        "policy_version": "bc",
    }
    arms["bc_plus"] = {
        **frozen["models"]["bc_plus"],
        "policy_version": "bc_plus",
    }
    models = {arm: spec["sha256"] for arm, spec in arms.items()}

    def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
        summary = summarize_final_v2(
            rows,
            guardrail_status=frozen["guardrail"],
            resamples=resamples,
            seed=seed,
        )
        summary["sensitivity_ticket03"] = _ticket03_sensitivity_reference(bc_run_dir)
        summary["control_best"] = {
            line: dict(expected)
            for line, expected in TICKET08_CONTROL_BEST.items()
        }
        summary["control_preflight"] = preflight_evidence
        if summary_extra:
            overlap = set(summary_extra) & set(summary)
            if overlap:
                raise EvaluationError(f"summary_extra 覆盖保留字段：{sorted(overlap)}")
            summary.update(dict(summary_extra))
        return summary

    registry_extra: dict[str, Any] = {
        "protocol_detail": FINAL2_PROTOCOL,
        "final_arms": list(FINAL2_ARMS),
        "control_preflight": {
            "protocol": preflight_evidence["protocol"],
            "status": preflight_evidence["status"],
            "semantic_sha256": {
                line: preflight_evidence["lines"][line]["semantic_sha256"]
                for line in FINAL2_CONTROL_ARMS
            },
        },
    }
    if registry_metadata_extra:
        overlap = set(registry_extra) & set(registry_metadata_extra)
        if overlap:
            raise EvaluationError(
                f"registry_metadata_extra 覆盖保留字段：{sorted(overlap)}"
            )
        registry_extra.update(dict(registry_metadata_extra))

    return _execute_evaluation_stage(
        stage="final",
        run_name=run_name,
        batch_name="neural-final-2",
        seeds=batch.seeds,
        arms=arms,
        run_root=run_root,
        ledger_root=ledger_root,
        workers=workers,
        shard_deals=shard_deals,
        planned_seconds=planned_seconds,
        cap_seconds=cap_seconds,
        planned_remaining_seconds=planned_remaining_seconds,
        registry_models=models,
        expected_games=len(batch.seeds) * len(FINAL2_ARMS),
        summary_builder=summarize,
        protocol=FINAL2_PROTOCOL,
        registry_protocol=registry.TICKET08_PROTOCOL,
        consume_batch_once=True,
        batch_consumption_marker_name=batch_consumption_marker_name,
        batch_consumption_marker_models=batch_consumption_marker_models,
        batch_consumption_marker_metadata=batch_consumption_marker_metadata,
        report_extra=report_extra,
        registry_metadata_extra=registry_extra,
        ledger_metadata_extra=ledger_metadata_extra,
    )


def run_final_evaluation_v2(
    *,
    bc_run_dir: str | os.PathLike[str],
    line_run_dirs: Mapping[str, str | os.PathLike[str]],
    control_preflight_run_dirs: Mapping[str, str | os.PathLike[str]],
    ppo_models: Mapping[str, Mapping[str, Any]] | None = None,
    run_root: str | os.PathLike[str] | None = None,
    run_name: str = "neural-final-2-eval",
    workers: int = 8,
    shard_deals: int = 25,
    ledger_root: str | os.PathLike[str] | None = None,
    planned_seconds: float = TICKET08_FINAL_PLANNED_SECONDS,
    cap_seconds: float = TICKET08_FINAL_CAP_SECONDS,
    planned_remaining_seconds: float | None = None,
    resamples: int = stats.PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = stats.PAIRED_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """票 08 六臂最终确认：`neural-final-2` 4,096 副 × 6 臂 = 24,576 局，只读一次。

    必须提供两条 snapshot-on preflight run 目录；本函数现场重算语义基准等价并对照冻结
    基准，失败即停，不能靠调用方自填 pass 字段。
    """
    frozen = ppo.load_ticket03_models(bc_run_dir)
    if not isinstance(line_run_dirs, Mapping):
        raise EvaluationError("六臂最终确认必须提供四条线的 line-run 目录")
    if set(line_run_dirs) != set(FINAL2_LINE_ARMS):
        raise EvaluationError(
            f"六臂最终确认 line_run_dirs 必须恰好是 {list(FINAL2_LINE_ARMS)}"
        )
    _verify_ticket08_control_best(line_run_dirs)
    resolved_models = _resolve_formal_ppo_models(
        line_run_dirs=line_run_dirs,
        ppo_models=ppo_models,
        expected_lines=FINAL2_LINE_ARMS,
        current_code_lines=FINAL2_TREATMENT_ARMS,
    )
    code = storage.git_state()
    if not isinstance(code, Mapping) or code.get("dirty"):
        raise EvaluationError("正式评测拒绝 dirty worktree；必须先提交并保持工作树清洁")
    current_commit = code.get("commit")
    if not isinstance(current_commit, str) or not current_commit:
        raise EvaluationError("无法确定当前代码 commit，不能校验预检时效")
    expected_preflight_env = {
        source_line: storage.sha256_text(
            storage.canonical_json(
                ppo.training_environment_summary(
                    ppo.PPO_PREFLIGHT_LINES[source_line]
                )
            )
        )
        for source_line in FINAL2_CONTROL_ARMS
    }
    preflight_evidence = preflight.validate_control_preflight(
        control_run_dirs={
            line: line_run_dirs[line] for line in FINAL2_CONTROL_ARMS
        },
        preflight_run_dirs=control_preflight_run_dirs,
        expected_code_commit=current_commit,
        expected_environment_sha256=expected_preflight_env,
    )
    return _execute_final2_stage(
        bc_run_dir=bc_run_dir,
        frozen=frozen,
        resolved_models=resolved_models,
        preflight_evidence=preflight_evidence,
        run_root=run_root,
        run_name=run_name,
        workers=workers,
        shard_deals=shard_deals,
        ledger_root=ledger_root,
        planned_seconds=planned_seconds,
        cap_seconds=cap_seconds,
        planned_remaining_seconds=planned_remaining_seconds,
        resamples=resamples,
        seed=seed,
    )


def _final2_retry_required_mapping(value: Any, *, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise EvaluationError(f"{label} 必须是对象")
    return value


def _final2_retry_budget(
    *,
    ledger_root: str | os.PathLike[str],
    training_code_commit: str,
    evaluation_code_commit: str,
) -> dict[str, float]:
    """票 08 技术重试预算：必须合并 training + evaluation 两个 commit 的已用时间。"""
    ledger = storage.ExecutionLedger(ledger_root)
    by_commit = {training_code_commit: 0.0, evaluation_code_commit: 0.0}
    for _path, record in ledger.attempt_records():
        commit = (record.get("code") or {}).get("commit")
        if commit in by_commit:
            by_commit[commit] += float(record.get("wall_seconds") or 0.0)
    training_used = by_commit[training_code_commit]
    evaluation_used = by_commit[evaluation_code_commit]
    ticket08_committed = training_used + evaluation_used
    planned = float(TICKET08_FINAL_PLANNED_SECONDS)
    reserve = float(FINAL2_TECHNICAL_RETRY_PLANNED_REMAINING_SECONDS)
    global_committed = float(ledger.committed_seconds())
    return {
        "training_code_commit_committed_seconds": training_used,
        "evaluation_code_commit_committed_seconds": evaluation_used,
        "ticket08_committed_seconds": ticket08_committed,
        "final2_planned_seconds": planned,
        "reserve_seconds": reserve,
        "ticket08_projected_seconds": ticket08_committed + planned + reserve,
        "ticket08_cap_seconds": float(registry.TICKET08_CAP_SECONDS),
        "global_committed_seconds": global_committed,
        "global_projected_seconds": global_committed + planned + reserve,
    }


def _final2_retry_bindings(
    *,
    line_run_dirs: Mapping[str, str | os.PathLike[str]],
    control_preflight_run_dirs: Mapping[str, str | os.PathLike[str]],
    preflight_evidence: Mapping[str, Any],
    frozen: Mapping[str, Any],
    resolved_models: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    models = {line: str(resolved_models[line]["sha256"]) for line in FINAL2_LINE_ARMS}
    models["bc"] = str(frozen["models"]["bc"]["sha256"])
    models["bc_plus"] = str(frozen["models"]["bc_plus"]["sha256"])
    line_manifests: dict[str, Any] = {}
    for line in FINAL2_LINE_ARMS:
        run_dir = Path(str(line_run_dirs[line])).resolve()
        manifest_path = run_dir / "line-manifest.json"
        if not manifest_path.is_file():
            raise EvaluationError(f"{line} 缺 line manifest：{manifest_path}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        line_manifests[line] = {
            "path": str(manifest_path),
            "sha256": storage.sha256_file(manifest_path),
            "code_commit": manifest.get("code_commit"),
            "environment_sha256": manifest.get("environment_sha256"),
        }
    preflight_bindings: dict[str, Any] = {}
    for source_line in FINAL2_CONTROL_ARMS:
        run_dir = Path(str(control_preflight_run_dirs[source_line])).resolve()
        manifest_path = run_dir / "line-manifest.json"
        if not manifest_path.is_file():
            raise EvaluationError(f"preflight {source_line} 缺 line manifest：{manifest_path}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        evidence = preflight_evidence["lines"][source_line]
        preflight_bindings[source_line] = {
            "run_dir": str(run_dir),
            "manifest_path": str(manifest_path),
            "manifest_sha256": storage.sha256_file(manifest_path),
            "code_commit": manifest.get("code_commit"),
            "environment_sha256": manifest.get("environment_sha256"),
            "semantic_sha256": evidence["semantic_sha256"],
        }
    return {
        "models": models,
        "line_manifests": line_manifests,
        "preflight": preflight_bindings,
    }


def _final2_retry_has_result_key(value: Any) -> bool:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            lowered = str(key).lower()
            if "outcome" in lowered or "rows" in lowered:
                return True
            if _final2_retry_has_result_key(nested):
                return True
        return False
    if isinstance(value, (list, tuple)):
        return any(_final2_retry_has_result_key(item) for item in value)
    return False


def _final2_retry_verify_commit_scope(
    *, training_code_commit: str, evaluation_code_commit: str
) -> set[str]:
    """重构重试硬约束：evaluation-only commit 只能改 eval + ticket08 测试。"""
    if training_code_commit == evaluation_code_commit:
        raise EvaluationError("final2 技术重试必须是不同于 training commit 的新 commit")

    def run_git(arguments: list[str]) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                ["git", *arguments],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as error:
            raise EvaluationError(f"无法运行 git 校验 evaluation-only commit：{error}") from error

    ancestor = run_git(
        ["merge-base", "--is-ancestor", training_code_commit, evaluation_code_commit]
    )
    if ancestor.returncode != 0:
        raise EvaluationError(
            "final2 技术重试的 evaluation commit 不是 training commit 的后代"
        )
    diff = run_git(
        ["diff", "--name-only", training_code_commit, evaluation_code_commit]
    )
    if diff.returncode != 0:
        raise EvaluationError(
            "无法读取 training→evaluation commit diff："
            f"{diff.stderr.strip() or diff.returncode}"
        )
    changed = {line.strip() for line in diff.stdout.splitlines() if line.strip()}
    if not changed:
        raise EvaluationError("evaluation-only commit 没有任何变更")
    outside = sorted(changed - set(FINAL2_TECHNICAL_RETRY_ALLOWED_PATHS))
    if outside:
        raise EvaluationError(
            f"evaluation-only commit 改了允许范围外的文件：{outside}"
        )
    return changed


def _final2_retry_load_exception(
    *,
    exception_path: str | os.PathLike[str],
    run_root: str | os.PathLike[str],
    ledger_root: str | os.PathLike[str],
    batch_name: str,
    batch_seeds_sha256: str,
    current_code_commit: str,
) -> tuple[dict[str, Any], Path, str, dict[str, float]]:
    path = Path(exception_path).expanduser().resolve()
    if not path.is_file():
        raise EvaluationError(f"final2 技术重试例外记录不存在：{path}")
    record = json.loads(path.read_text(encoding="utf-8"))
    record = dict(_final2_retry_required_mapping(record, label="final2 retry exception"))
    exception_sha = storage.sha256_file(path)
    if record.get("kind") != FINAL2_TECHNICAL_RETRY_EXCEPTION_KIND:
        raise EvaluationError("final2 技术重试例外 kind 不符")
    if record.get("schema_version") != 1:
        raise EvaluationError("final2 技术重试例外 schema_version 不是 1")
    if record.get("protocol") != FINAL2_TECHNICAL_RETRY_PROTOCOL:
        raise EvaluationError("final2 技术重试例外 protocol 不符")
    if record.get("attempt") != FINAL2_TECHNICAL_RETRY_ATTEMPT:
        raise EvaluationError("final2 技术重试只允许 attempt=1")
    if record.get("batch_name") != batch_name:
        raise EvaluationError("final2 技术重试批次不符")
    if record.get("batch_seeds_sha256") != batch_seeds_sha256:
        raise EvaluationError("final2 技术重试种子批 sha 不符")
    training_commit = str(record.get("training_code_commit"))
    evaluation_commit = str(record.get("evaluation_code_commit"))
    if training_commit != FINAL2_TECHNICAL_RETRY_TRAINING_COMMIT:
        raise EvaluationError(
            "final2 技术重试 training commit 不是冻结的 "
            f"{FINAL2_TECHNICAL_RETRY_TRAINING_COMMIT[:8]}"
        )
    if evaluation_commit != current_code_commit:
        raise EvaluationError("final2 技术重试 evaluation commit 与当前代码不符")
    if evaluation_commit == training_commit:
        raise EvaluationError(
            "final2 技术重试 evaluation commit 必须不同于冻结 training commit"
        )
    if record.get("planned_seconds") != TICKET08_FINAL_PLANNED_SECONDS:
        raise EvaluationError("final2 技术重试 planned_seconds 不得改变")
    if record.get("cap_seconds") != TICKET08_FINAL_CAP_SECONDS:
        raise EvaluationError("final2 技术重试 cap_seconds 不得改变")
    if record.get("planned_remaining_seconds") != FINAL2_TECHNICAL_RETRY_PLANNED_REMAINING_SECONDS:
        raise EvaluationError("final2 技术重试 planned_remaining_seconds 不得改变")
    if record.get("no_outcome_read") is not True:
        raise EvaluationError("final2 技术重试必须声明 no_outcome_read=true")
    retry = _final2_retry_required_mapping(record.get("retry"), label="final2 retry.retry")
    if retry.get("run_name") != FINAL2_TECHNICAL_RETRY_RUN_NAME:
        raise EvaluationError("final2 技术重试 run 名不符")
    if retry.get("marker_name") != FINAL2_TECHNICAL_RETRY_MARKER_NAME:
        raise EvaluationError("final2 技术重试 marker 名不符")
    original = _final2_retry_required_mapping(
        record.get("original_failure"), label="final2 retry.original_failure"
    )
    if original.get("run_name") != FINAL2_TECHNICAL_RETRY_ORIGINAL_RUN_NAME:
        raise EvaluationError("final2 技术重试原始失败 run 名不符")
    if original.get("marker_name") != FINAL2_TECHNICAL_RETRY_ORIGINAL_MARKER_NAME:
        raise EvaluationError("final2 技术重试原始失败 marker 名不符")
    if original.get("games_completed") != 682:
        raise EvaluationError("final2 技术重试原始失败局数不符")
    for field in ("report_exists", "games_exists", "ledger_has_outcome_fields"):
        if original.get(field) is not False:
            raise EvaluationError(f"final2 技术重试原始失败 {field} 必须为 false")
    root = Path(run_root).expanduser().resolve()
    expected_failed_dir = root / FINAL2_TECHNICAL_RETRY_ORIGINAL_RUN_NAME
    expected_failed_registry = expected_failed_dir / "run-registry.json"
    expected_original_marker = (
        root / FINAL2_TECHNICAL_RETRY_ORIGINAL_MARKER_NAME / "run-registry.json"
    )
    if Path(str(original.get("run_registry_path"))).expanduser().resolve() != expected_failed_registry:
        raise EvaluationError("final2 技术重试原始失败 registry 路径不符")
    if Path(str(original.get("marker_path"))).expanduser().resolve() != expected_original_marker:
        raise EvaluationError("final2 技术重试原始 marker 路径不符")
    if storage.sha256_file(expected_failed_registry) != original.get("run_registry_sha256"):
        raise EvaluationError("final2 技术重试原始失败 registry sha 不符")
    if storage.sha256_file(expected_original_marker) != original.get("marker_sha256"):
        raise EvaluationError("final2 技术重试原始 marker sha 不符")
    marker = json.loads(expected_original_marker.read_text(encoding="utf-8"))
    if (
        marker.get("protocol") != registry.TICKET08_PROTOCOL
        or marker.get("status") != "completed"
        or marker.get("run_id") != FINAL2_TECHNICAL_RETRY_ORIGINAL_MARKER_NAME
        or (marker.get("identity") or {}).get("batch_name") != batch_name
        or (marker.get("metadata") or {}).get("one_shot") is not True
    ):
        raise EvaluationError("final2 技术重试旧 marker 不是已知的一次性消费记录")
    failed = json.loads(expected_failed_registry.read_text(encoding="utf-8"))
    if (
        failed.get("protocol") != registry.TICKET08_PROTOCOL
        or failed.get("status") != "failed"
        or failed.get("run_id") != FINAL2_TECHNICAL_RETRY_ORIGINAL_RUN_NAME
        or (failed.get("identity") or {}).get("batch_name") != batch_name
    ):
        raise EvaluationError("final2 技术重试旧失败 run 不是已知 failed 记录")
    try:
        failed_entries = {path.name for path in expected_failed_dir.iterdir()}
    except OSError as error:
        raise EvaluationError(f"无法列出失败 run 目录：{expected_failed_dir}") from error
    if failed_entries != {"run-registry.json"}:
        raise EvaluationError(
            "final2 技术重试前提不成立：失败 run 除 run-registry.json 外还有文件 "
            f"{sorted(failed_entries - {'run-registry.json'})}"
        )
    ledger = storage.ExecutionLedger(ledger_root)
    ledger_root_path = Path(ledger.root).resolve()
    ledger_attempt_path = Path(str(original.get("ledger_attempt_path"))).expanduser().resolve()
    try:
        ledger_attempt_path.relative_to(ledger_root_path)
    except ValueError as error:
        raise EvaluationError("final2 技术重试原始失败 ledger attempt 不在账本根") from error
    if storage.sha256_file(ledger_attempt_path) != original.get("ledger_attempt_sha256"):
        raise EvaluationError("final2 技术重试原始失败 ledger attempt sha 不符")
    attempt = json.loads(ledger_attempt_path.read_text(encoding="utf-8"))
    if (
        attempt.get("run_name") != FINAL2_TECHNICAL_RETRY_ORIGINAL_RUN_NAME
        or attempt.get("status") != "failed"
        or attempt.get("kind") != "execution_attempt"
    ):
        raise EvaluationError("final2 技术重试旧 ledger attempt 不是已知 failed 记录")
    if attempt.get("games_completed") != original.get("games_completed"):
        raise EvaluationError("final2 技术重试旧 ledger 完成局数不符")
    if (attempt.get("code") or {}).get("commit") != training_commit:
        raise EvaluationError("final2 技术重试旧 ledger code commit 不符")
    if _final2_retry_has_result_key(attempt):
        raise EvaluationError("final2 技术重试前提不成立：失败 ledger 含结果字段")
    budget = _final2_retry_budget(
        ledger_root=ledger_root,
        training_code_commit=training_commit,
        evaluation_code_commit=evaluation_commit,
    )
    recorded_budget = _final2_retry_required_mapping(
        record.get("budget"), label="final2 retry.budget"
    )
    if dict(recorded_budget) != budget:
        raise EvaluationError("final2 技术重试预算记录与现场重算不符")
    if budget["ticket08_projected_seconds"] > budget["ticket08_cap_seconds"]:
        raise EvaluationError(
            "final2 技术重试 ticket08 预算超过 "
            f"{registry.TICKET08_CAP_SECONDS:,.0f}s cap"
        )
    if budget["global_projected_seconds"] > storage.TOTAL_BUDGET_SECONDS:
        raise EvaluationError("final2 技术重试 24h 预算超限")
    new_marker_dir = root / FINAL2_TECHNICAL_RETRY_MARKER_NAME
    if new_marker_dir.exists():
        raise EvaluationError("final2 技术重试 marker 已存在，拒绝第二次读取")
    if (root / FINAL2_TECHNICAL_RETRY_RUN_NAME).exists():
        raise EvaluationError("final2 技术重试 run 目录已存在，拒绝覆盖")
    return record, path, exception_sha, budget


def run_final_evaluation_v2_technical_retry(
    *,
    bc_run_dir: str | os.PathLike[str],
    line_run_dirs: Mapping[str, str | os.PathLike[str]],
    control_preflight_run_dirs: Mapping[str, str | os.PathLike[str]],
    exception_path: str | os.PathLike[str],
    ppo_models: Mapping[str, Mapping[str, Any]] | None = None,
    run_root: str | os.PathLike[str] | None = None,
    workers: int = 8,
    shard_deals: int = 25,
    ledger_root: str | os.PathLike[str] | None = None,
    resamples: int = stats.PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = stats.PAIRED_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """final-2 一次性技术重试：仅允许锁定 failure 的 evaluation-only 新 commit。"""
    if not isinstance(line_run_dirs, Mapping):
        raise EvaluationError("六臂最终确认必须提供四条线的 line-run 目录")
    if set(line_run_dirs) != set(FINAL2_LINE_ARMS):
        raise EvaluationError(
            f"六臂最终确认 line_run_dirs 必须恰好是 {list(FINAL2_LINE_ARMS)}"
        )
    resolved_root = storage.require_run_root(storage.resolve_run_root(run_root))
    code = storage.git_state()
    if not isinstance(code, Mapping) or code.get("dirty"):
        raise EvaluationError("正式评测拒绝 dirty worktree；必须先提交并保持工作树清洁")
    current_commit = code.get("commit")
    if not isinstance(current_commit, str) or not current_commit:
        raise EvaluationError("无法确定当前代码 commit，不能校验预检时效")
    batch = _seed_batch("neural-final-2")
    record, exception_file, exception_sha, _budget = _final2_retry_load_exception(
        exception_path=exception_path,
        run_root=resolved_root,
        ledger_root=ledger_root,
        batch_name="neural-final-2",
        batch_seeds_sha256=batch.sha256,
        current_code_commit=current_commit,
    )
    training_commit = str(record["training_code_commit"])
    _final2_retry_verify_commit_scope(
        training_code_commit=training_commit,
        evaluation_code_commit=current_commit,
    )
    frozen = ppo.load_ticket03_models(bc_run_dir)
    _verify_ticket08_control_best(line_run_dirs)
    resolved_models = _resolve_formal_ppo_models(
        line_run_dirs=line_run_dirs,
        ppo_models=ppo_models,
        expected_lines=FINAL2_LINE_ARMS,
        current_code_lines=FINAL2_TREATMENT_ARMS,
        expected_code_commit=training_commit,
    )
    bindings = _final2_retry_required_mapping(
        record.get("bindings"), label="final2 retry.bindings"
    )
    preflight_bindings = _final2_retry_required_mapping(
        bindings.get("preflight"), label="final2 retry.bindings.preflight"
    )
    expected_preflight_env: dict[str, str] = {}
    for source_line in FINAL2_CONTROL_ARMS:
        item = _final2_retry_required_mapping(
            preflight_bindings.get(source_line),
            label=f"final2 retry.bindings.preflight.{source_line}",
        )
        env_sha = str(item.get("environment_sha256"))
        expected_preflight_env[source_line] = env_sha
        current_env = storage.sha256_text(
            storage.canonical_json(
                ppo.training_environment_summary(
                    ppo.PPO_PREFLIGHT_LINES[source_line]
                )
            )
        )
        if current_env != env_sha:
            raise EvaluationError(
                f"{source_line} preflight 环境摘要与例外记录不符"
            )
    preflight_evidence = preflight.validate_control_preflight(
        control_run_dirs={line: line_run_dirs[line] for line in FINAL2_CONTROL_ARMS},
        preflight_run_dirs=control_preflight_run_dirs,
        expected_code_commit=training_commit,
        expected_environment_sha256=expected_preflight_env,
    )
    actual_bindings = _final2_retry_bindings(
        line_run_dirs=line_run_dirs,
        control_preflight_run_dirs=control_preflight_run_dirs,
        preflight_evidence=preflight_evidence,
        frozen=frozen,
        resolved_models=resolved_models,
    )
    if actual_bindings != dict(bindings):
        raise EvaluationError("final2 技术重试 bindings 与例外记录不符")
    retry_info = {
        "protocol": FINAL2_TECHNICAL_RETRY_PROTOCOL,
        "attempt": FINAL2_TECHNICAL_RETRY_ATTEMPT,
        "training_code_commit": training_commit,
        "evaluation_code_commit": current_commit,
        "exception_path": str(exception_file),
        "exception_sha256": exception_sha,
        "original_failure": dict(record["original_failure"]),
        "retry_run_name": FINAL2_TECHNICAL_RETRY_RUN_NAME,
        "retry_marker_name": FINAL2_TECHNICAL_RETRY_MARKER_NAME,
        "no_outcome_read": True,
        "bindings": dict(bindings),
        "budget": dict(record["budget"]),
    }
    retry_extra = {
        "training_code_commit": training_commit,
        "evaluation_code_commit": current_commit,
        "technical_retry": retry_info,
    }
    marker_models = {
        "protocol": FINAL2_PROTOCOL,
        "one_shot": True,
        "retry_protocol": FINAL2_TECHNICAL_RETRY_PROTOCOL,
        "attempt": FINAL2_TECHNICAL_RETRY_ATTEMPT,
        "training_code_commit": training_commit,
        "evaluation_code_commit": current_commit,
        "exception_sha256": exception_sha,
    }
    marker_metadata = {
        "retry_protocol": FINAL2_TECHNICAL_RETRY_PROTOCOL,
        "attempt": FINAL2_TECHNICAL_RETRY_ATTEMPT,
        "training_code_commit": training_commit,
        "evaluation_code_commit": current_commit,
        "original_run_name": FINAL2_TECHNICAL_RETRY_ORIGINAL_RUN_NAME,
        "original_marker_name": FINAL2_TECHNICAL_RETRY_ORIGINAL_MARKER_NAME,
        "exception_path": str(exception_file),
        "exception_sha256": exception_sha,
        "no_outcome_read": True,
    }
    return _execute_final2_stage(
        bc_run_dir=bc_run_dir,
        frozen=frozen,
        resolved_models=resolved_models,
        preflight_evidence=preflight_evidence,
        run_root=run_root,
        run_name=FINAL2_TECHNICAL_RETRY_RUN_NAME,
        workers=workers,
        shard_deals=shard_deals,
        ledger_root=ledger_root,
        planned_seconds=TICKET08_FINAL_PLANNED_SECONDS,
        cap_seconds=TICKET08_FINAL_CAP_SECONDS,
        planned_remaining_seconds=FINAL2_TECHNICAL_RETRY_PLANNED_REMAINING_SECONDS,
        resamples=resamples,
        seed=seed,
        batch_consumption_marker_name=FINAL2_TECHNICAL_RETRY_MARKER_NAME,
        batch_consumption_marker_models=marker_models,
        batch_consumption_marker_metadata=marker_metadata,
        report_extra=retry_extra,
        registry_metadata_extra=retry_extra,
        ledger_metadata_extra={"technical_retry": retry_info},
        summary_extra=retry_extra,
    )


def run_direct_evaluation(
    *,
    bc_run_dir: str | os.PathLike[str],
    ppo_models: Mapping[str, Mapping[str, Any]] | None = None,
    line_run_dirs: Mapping[str, str | os.PathLike[str]] | None = None,
    run_root: str | os.PathLike[str] | None = None,
    run_name: str = "neural-direct-eval",
    workers: int = 8,
    shard_deals: int = 25,
    ledger_root: str | os.PathLike[str] | None = None,
    planned_seconds: float = 1_800.0,
    cap_seconds: float = 1_980.0,
    planned_remaining_seconds: float | None = None,
    resamples: int = stats.PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = stats.PAIRED_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """直接交锋：512 副 × 2 线 × 互换两局 = 2,048 局。"""
    frozen = ppo.load_ticket03_models(bc_run_dir)
    resolved_models = _resolve_formal_ppo_models(
        line_run_dirs=line_run_dirs,
        ppo_models=ppo_models,
    )
    batch = _seed_batch("neural-direct-1")
    lines = {
        "ppo-1": dict(resolved_models["ppo-1"]),
        "ppo-2": dict(resolved_models["ppo-2"]),
    }
    bc_spec = {
        **frozen["models"]["bc"],
        "policy_version": "bc",
    }
    models = {
        "ppo-1": str(lines["ppo-1"]["sha256"]),
        "ppo-2": str(lines["ppo-2"]["sha256"]),
        "bc": str(bc_spec["sha256"]),
    }

    def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return summarize_direct(
            rows, lines=("ppo-1", "ppo-2"), resamples=resamples, seed=seed
        )

    return _execute_evaluation_stage(
        stage="direct",
        run_name=run_name,
        batch_name="neural-direct-1",
        seeds=batch.seeds,
        lines=lines,
        bc_spec=bc_spec,
        run_root=run_root,
        ledger_root=ledger_root,
        workers=workers,
        shard_deals=shard_deals,
        planned_seconds=planned_seconds,
        cap_seconds=cap_seconds,
        planned_remaining_seconds=planned_remaining_seconds,
        registry_models=models,
        expected_games=len(batch.seeds) * 2 * 2,
        summary_builder=summarize,
    )


class DevCheckpointEvaluator:
    """`run_ppo_line` 的检查点回调：每检查点跑 512 副并在独立账本记 512 局。"""

    def __init__(
        self,
        *,
        baseline_rows_path: str | os.PathLike[str],
        run_root: str | os.PathLike[str] | None = None,
        workers: int = 8,
        shard_deals: int = 25,
        ledger_root: str | os.PathLike[str] | None = None,
        planned_seconds: float = 300.0,
        cap_seconds: float = 330.0,
        planned_remaining_seconds: (
            float
            | Mapping[int, float]
            | Callable[[str, int], float]
            | None
        ) = None,
        parent_line_projection_seconds: float = ppo.PPO_LINE_PROJECTED_SECONDS,
        resamples: int = stats.PAIRED_BOOTSTRAP_RESAMPLES,
        seed: int = stats.PAIRED_BOOTSTRAP_SEED,
    ) -> None:
        self.baseline_rows_path = str(baseline_rows_path)
        self.run_root = run_root
        self.workers = workers
        self.shard_deals = shard_deals
        self.ledger_root = ledger_root
        self.planned_seconds = planned_seconds
        self.cap_seconds = cap_seconds
        self.planned_remaining_seconds = planned_remaining_seconds
        self.parent_line_projection_seconds = float(parent_line_projection_seconds)
        self.resamples = resamples
        self.seed = seed

    def _resolved_root(self) -> Path:
        return storage.require_run_root(storage.resolve_run_root(self.run_root))

    def _canonical_run_name(self, line: str, completed_blocks: int) -> str:
        return f"dev-{line}-{completed_blocks:05d}"

    def _run_dir(self, line: str, completed_blocks: int) -> Path:
        resolved_root = self._resolved_root()
        return storage.run_directory(
            resolved_root, self._canonical_run_name(line, completed_blocks)
        )

    def _candidate_report_dirs(self, line: str, completed_blocks: int) -> list[Path]:
        root = self._resolved_root()
        canonical = self._canonical_run_name(line, completed_blocks)
        candidates: list[Path] = []
        canonical_dir = root / canonical
        if canonical_dir.is_dir():
            candidates.append(canonical_dir)
        for path in sorted(root.glob(f"{canonical}-retry-*")):
            if path.is_dir():
                candidates.append(path)
        return candidates

    def _validate_parent_ledger_root(
        self, parent_ledger_root: str | os.PathLike[str] | None
    ) -> None:
        if parent_ledger_root is None:
            return
        own = storage.ExecutionLedger(self.ledger_root).root
        parent = Path(parent_ledger_root).expanduser().resolve(strict=False)
        if own != parent:
            raise EvaluationError(
                f"开发检查点账本根与父训练线不一致：{own} != {parent}"
            )

    def _evaluation_run_key(
        self,
        *,
        arm: str,
        weights_sha256: str,
        baseline_sha256: str,
        retry_of: str | None = None,
        retry_attempt: int | None = None,
    ) -> str:
        return _development_checkpoint_registry_key(
            arm=arm,
            weights_sha256=weights_sha256,
            baseline_sha256=baseline_sha256,
            retry_of=retry_of,
            retry_attempt=retry_attempt,
        )

    def _select_planned_remaining(
        self, line: str, completed_blocks: int
    ) -> float | None:
        planned_remaining = self.planned_remaining_seconds
        if isinstance(planned_remaining, Mapping):
            if completed_blocks in planned_remaining:
                planned_remaining = planned_remaining[completed_blocks]
            elif str(completed_blocks) in planned_remaining:
                planned_remaining = planned_remaining[str(completed_blocks)]
            else:
                raise EvaluationError(
                    f"开发检查点 {completed_blocks} 没有动态剩余预算配置"
                )
        elif callable(planned_remaining):
            planned_remaining = planned_remaining(line, completed_blocks)
        return None if planned_remaining is None else float(planned_remaining)

    @staticmethod
    def _payload(report: Mapping[str, Any]) -> dict[str, Any]:
        summary = report["summary"]
        checkpoint = summary["checkpoints"][0]
        return {
            "mean_pp": checkpoint["mean_pp"],
            "ci95_pp": checkpoint["ci95_pp"],
            "checkpoint_arm": checkpoint["arm"],
            "dev_report": dict(report),
        }

    def recover(
        self,
        *,
        line: str,
        block_index: int,
        completed_blocks: int,
        checkpoint_dir: str | os.PathLike[str],
        checkpoint_binding: Mapping[str, Any],
        policy_version: str,
    ) -> dict[str, Any] | None:
        """若已落盘的 512 副整批评测验真通过则复用；不新跑、不补半批。"""
        payloads: list[dict[str, Any]] = []
        for run_dir in self._candidate_report_dirs(line, completed_blocks):
            report_path = run_dir / "report.json"
            if not report_path.is_file():
                continue
            try:
                report = json.loads(report_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                raise EvaluationError(
                    f"已落盘开发检查点报告读不回：{report_path}：{error}"
                ) from error
            verified = _verify_development_checkpoint_report(
                report=report,
                line=line,
                completed_blocks=completed_blocks,
                checkpoint_dir=checkpoint_dir,
                weights_sha256=str(checkpoint_binding["weights_sha256"]),
                policy_version=policy_version,
                baseline_rows_path=self.baseline_rows_path,
                run_root=self.run_root,
                ledger_root=self.ledger_root,
            )
            payloads.append(self._payload(verified))
        if not payloads:
            return None
        if len(payloads) != 1:
            raise EvaluationError(
                f"开发检查点 {line} {completed_blocks}k 有多个完整报告；拒绝猜测复用"
            )
        return payloads[0]

    def verify_result(
        self,
        entry: Mapping[str, Any],
        *,
        line: str,
        block_index: int,
        completed_blocks: int,
        checkpoint_dir: str | os.PathLike[str],
        checkpoint_binding: Mapping[str, Any],
        policy_version: str,
    ) -> None:
        """复核 manifest 中已有 dev_report 的磁盘证据（整批 / 登记 / 账本 / 基线）。"""
        report = entry.get("dev_report") if isinstance(entry, Mapping) else None
        if not isinstance(report, Mapping):
            raise EvaluationError("已存开发检查点结果缺 dev_report")
        _verify_development_checkpoint_report(
            report=report,
            line=line,
            completed_blocks=completed_blocks,
            checkpoint_dir=checkpoint_dir,
            weights_sha256=str(checkpoint_binding["weights_sha256"]),
            policy_version=policy_version,
            baseline_rows_path=self.baseline_rows_path,
            run_root=self.run_root,
            ledger_root=self.ledger_root,
        )

    def _run_authorized_retry(
        self,
        *,
        line: str,
        completed_blocks: int,
        checkpoint_binding: Mapping[str, Any],
        rerun_reason: str,
        common: Mapping[str, Any],
    ) -> dict[str, Any]:
        batch = _seed_batch("neural-dev-1")
        arm = checkpoint_arm_name(line, completed_blocks)
        weights_sha256 = str(checkpoint_binding["weights_sha256"])
        _baseline_rows, baseline_sha, _baseline_report = (
            _load_verified_development_baseline(
                games_path=self.baseline_rows_path,
                batch=batch,
                run_root=self.run_root,
                ledger_root=self.ledger_root,
            )
        )
        resolved_root = self._resolved_root()
        ledger = storage.ExecutionLedger(self.ledger_root)
        registry_handle = registry.RunRegistry(
            [resolved_root], index_root=Path(ledger.root).parent / "registry"
        )
        canonical_name = self._canonical_run_name(line, completed_blocks)
        canonical_key = self._evaluation_run_key(
            arm=arm,
            weights_sha256=weights_sha256,
            baseline_sha256=baseline_sha,
        )
        canonical_primary = registry_handle.find_primary(canonical_key)
        if canonical_primary is None:
            raise EvaluationError(
                "找不到当前代码 / 环境下的已派发开发检查点登记；拒绝补测"
            )
        if canonical_primary.get("run_id") != canonical_name:
            raise EvaluationError("开发检查点失败登记 run_id 不符")
        canonical_status = canonical_primary.get("status")
        if canonical_status == "registered":
            raise EvaluationError("前一个开发检查点执行仍在运行 / 未结束，拒绝并发补测")
        if canonical_status not in {"failed", "invalid"}:
            raise EvaluationError(
                f"开发检查点原登记状态 {canonical_status!r} 不满足授权补测条件"
            )
        for attempt in range(1, 65):
            retry_name = f"{canonical_name}-retry-{attempt:02d}"
            retry_key = self._evaluation_run_key(
                arm=arm,
                weights_sha256=weights_sha256,
                baseline_sha256=baseline_sha,
                retry_of=canonical_name,
                retry_attempt=attempt,
            )
            existing = registry_handle.find_primary(retry_key)
            retry_dir = storage.run_directory(resolved_root, retry_name)
            if existing is None and not retry_dir.exists():
                report = _run_development_checkpoint_impl(
                    run_name=retry_name,
                    retry_of=canonical_name,
                    retry_attempt=attempt,
                    rerun_reason=rerun_reason,
                    allow_rerun=True,
                    **dict(common),
                )
                return report
            if existing is not None:
                if existing.get("status") == "registered":
                    raise EvaluationError(
                        f"补测 {retry_name} 仍在运行，拒绝并发执行"
                    )
                if existing.get("status") == "completed":
                    raise EvaluationError(
                        f"补测 {retry_name} 已登记完成但缺有效报告；拒绝重复补测"
                    )
                if existing.get("status") not in {"failed", "invalid"}:
                    raise EvaluationError(
                        f"补测 {retry_name} 状态不允许继续：{existing.get('status')!r}"
                    )
                continue
            raise EvaluationError(f"补测目录 {retry_dir} 存在但无登记；拒绝覆盖")
        raise EvaluationError("开发检查点授权补测次数已达上限")

    def __call__(
        self,
        *,
        line: str,
        block_index: int,
        completed_blocks: int,
        checkpoint_dir: str | os.PathLike[str],
        checkpoint_binding: Mapping[str, Any],
        policy_version: str,
        allow_rerun: bool = False,
        rerun_reason: str | None = None,
        parent_wall_seconds: float | None = None,
        parent_ledger_root: str | os.PathLike[str] | None = None,
        parent_execution_key: str | None = None,
    ) -> dict[str, Any]:
        self._validate_parent_ledger_root(parent_ledger_root)
        planned_remaining = self._select_planned_remaining(line, completed_blocks)
        if parent_wall_seconds is not None:
            if (
                isinstance(parent_wall_seconds, bool)
                or not isinstance(parent_wall_seconds, (int, float))
                or not math.isfinite(float(parent_wall_seconds))
                or float(parent_wall_seconds) < 0.0
            ):
                raise EvaluationError(f"父线已用墙钟非法：{parent_wall_seconds!r}")
            if planned_remaining is not None:
                planned_remaining = max(
                    0.0,
                    planned_remaining
                    - min(
                        float(parent_wall_seconds),
                        self.parent_line_projection_seconds,
                    ),
                )
        ledger_extra = (
            {"budget_parent_execution_key": str(parent_execution_key)}
            if isinstance(parent_execution_key, str) and parent_execution_key
            else None
        )
        common = dict(
            line=line,
            completed_blocks=completed_blocks,
            checkpoint_dir=checkpoint_dir,
            policy_version=policy_version,
            weights_sha256=str(checkpoint_binding["weights_sha256"]),
            baseline_rows_path=self.baseline_rows_path,
            run_root=self.run_root,
            workers=self.workers,
            shard_deals=self.shard_deals,
            ledger_root=self.ledger_root,
            planned_seconds=self.planned_seconds,
            cap_seconds=self.cap_seconds,
            planned_remaining_seconds=planned_remaining,
            resamples=self.resamples,
            seed=self.seed,
            ledger_metadata_extra=ledger_extra,
        )
        canonical_name = self._canonical_run_name(line, completed_blocks)
        canonical_dir = self._run_dir(line, completed_blocks)
        if canonical_dir.exists():
            if not (
                allow_rerun
                and isinstance(rerun_reason, str)
                and rerun_reason.strip()
            ):
                raise EvaluationError(
                    f"评测 run 目录已存在，拒绝覆盖：{canonical_dir}"
                )
            reused = self.recover(
                line=line,
                block_index=block_index,
                completed_blocks=completed_blocks,
                checkpoint_dir=checkpoint_dir,
                checkpoint_binding=checkpoint_binding,
                policy_version=policy_version,
            )
            if reused is not None:
                return reused
            return self._payload(
                self._run_authorized_retry(
                    line=line,
                    completed_blocks=completed_blocks,
                    checkpoint_binding=checkpoint_binding,
                    rerun_reason=str(rerun_reason),
                    common=common,
                )
            )
        retry_dirs = [
            path
            for path in self._candidate_report_dirs(line, completed_blocks)
            if path.name != canonical_name
        ]
        if retry_dirs:
            reused = self.recover(
                line=line,
                block_index=block_index,
                completed_blocks=completed_blocks,
                checkpoint_dir=checkpoint_dir,
                checkpoint_binding=checkpoint_binding,
                policy_version=policy_version,
            )
            if reused is not None:
                return reused
            raise EvaluationError("存在补测目录但没有完整有效报告；拒绝静默继续")
        report = run_development_checkpoint(run_name=canonical_name, **common)
        return self._payload(report)


__all__ = [
    "DevCheckpointEvaluator",
    "EvaluationError",
    "FINAL_ARMS",
    "FINAL2_ARMS",
    "FINAL2_LINE_ARMS",
    "FINAL2_PROTOCOL",
    "FINAL2_TECHNICAL_RETRY_MARKER_NAME",
    "FINAL2_TECHNICAL_RETRY_PROTOCOL",
    "FINAL2_TECHNICAL_RETRY_RUN_NAME",
    "FINAL2_TECHNICAL_RETRY_TRAINING_COMMIT",
    "FOCUS_SEAT",
    "TICKET08_CONTROL_BEST",
    "checkpoint_arm_name",
    "development_game_plan",
    "direct_deal_seats",
    "direct_game_plan",
    "evaluate_arms",
    "evaluate_direct",
    "evaluation_arms_task",
    "evaluation_direct_task",
    "final_game_plan",
    "final_game_plan_v2",
    "run_development_baseline",
    "run_development_checkpoint",
    "run_direct_evaluation",
    "run_direct_game",
    "run_eval_game",
    "run_final_evaluation",
    "run_final_evaluation_v2",
    "run_final_evaluation_v2_technical_retry",
    "summarize_development",
    "summarize_direct",
    "summarize_final",
    "summarize_final_v2",
    "validate_final_preconditions",
]

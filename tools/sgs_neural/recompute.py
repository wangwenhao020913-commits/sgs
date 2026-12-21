"""ai-neural-pilot 票 06：独立复算与继续 / 停止建议（纯 Python，标准库优先）。

本模块是**票 04 统计面的独立复算器**，不 import ``sgs_neural.stats`` / ``eval`` / ``ppo``，
门禁测试也不 import NumPy / torch、不读 ``.scratch`` 产物。它只读已落盘的原始逐副结果、
运行账本、登记表、冻结摘要与可见查询快照；不跑对局、不改模型 / 参数 / 门槛、不覆盖原始
产物。所有判定 fail-closed：错误 / 超时 / 未终局不是平局，区间未跨零不能替代门槛。

公开口径：

- 重采样单位 = 副；每个 replicate 只抽一组副索引，四臂共用；10,000 次、seed ``20261220``；
  双侧 95% 区间取 2.5 / 97.5 分位并做线性插值；逐副差均值 ×100 为百分点。
- 两个共同主判据（不做多重性校正）：相对 BC 的 mean ≥ 2pp 且下界 > 0；相对 BC+ 的下界 > 0；
  两条 PPO 线各自相对 BC 的点估计为正。
- BC+ 控制 guardrail：BC+ − BC 点估计 ≤ −2pp 且上界 < 0 才触发；点估计为负但未触发只标
  “控制偏弱”。它不是非劣检验，也不能证明 BC+ 与 BC 等价。
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import os
import random
import shutil
import struct
import sys
import tempfile
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_ROOT = REPO_ROOT / "tools"
if __package__ in (None, "") and str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))

__all__ = [
    "BC_PLUS_GUARDRAIL_PP",
    "EARLY_STOP_PP",
    "MAIN_MIN_IMPROVEMENT_PP",
    "MAX_DEV_CHECKPOINTS",
    "PAIRED_BOOTSTRAP_RESAMPLES",
    "PAIRED_BOOTSTRAP_SEED",
    "ROLE_RISK_PP",
    "FORMAL_GROUP_GAMES",
    "RecomputeError",
    "audit_development_selection",
    "audit_frozen_file",
    "audit_guardrail_precondition",
    "audit_hyperparameters",
    "audit_ppo_game_rows",
    "audit_registry_records",
    "audit_snapshot_schema",
    "audit_training_line",
    "assert_disjoint_seed_batches",
    "build_recompute_report",
    "compare_mappings",
    "duplicate_attempts",
    "duplicate_file_digests",
    "expected_opponent_mix",
    "early_stop_decision",
    "guardrail_decision",
    "main",
    "main_decision",
    "outcome_value",
    "paired_bootstrap",
    "percentile",
    "recompute_development_score",
    "recompute_direct",
    "recompute_final",
    "recompute_reference",
    "recompose_budget",
    "render_summary_markdown",
    "scan_registry_records",
    "select_best_checkpoint",
    "summarize_attempts",
    "training_snapshot_pool",
    "verify_feature_cache_sample",
    "verify_feature_row",
    "verify_model_directory",
    "verify_stop_a_file",
    "stop_a_external_verification",
    "recompute_value_diagnostics",
]

PAIRED_BOOTSTRAP_SEED = 20261220
PAIRED_BOOTSTRAP_RESAMPLES = 10_000
MAIN_MIN_IMPROVEMENT_PP = 2.0
BC_PLUS_GUARDRAIL_PP = -2.0
EARLY_STOP_PP = -5.0
ROLE_RISK_PP = -2.0
MAX_DEV_CHECKPOINTS = 6

FINAL_ARMS = ("ppo-1", "ppo-2", "bc", "bc_plus")
FORMAL_GROUP_GAMES = {"A": 12_000, "B": 56_552, "C": 19_048}
SHORT_TEST_GAMES = 512
TOTAL_PLANNED_GAMES = 88_112
FORMAL_GAMES = 87_600
BOOTSTRAP_METHOD = "paired percentile bootstrap (linear interpolation)"

# 票 05 执行前冻结 / 票 03 冻结输入（票 06 只读复核用）。
EXPECTED_TICKET05_COMMIT = "4bda74ff15ca51c8e9908ef3ab05ca0abad9b174"
EXPECTED_TICKET03_COMMIT = "4bad353b706c150257bcad13c385e39dcd2ac2d7"
EXPECTED_REFERENCE_SHA256 = (
    "302b80d544a3a21ea9795a621ec7a544cc6d86cacc19f720fa9606739875f743"
)
EXPECTED_QUALITY_BASELINE_SHA256 = (
    "4a83af53790fd6e9301fc5c0d6d417085b5c1bc054fb330b17533d00e2a5b5e4"
)
EXPECTED_COLLECTION_MANIFEST_SHA256 = (
    "05c05c5c7494d78a09aa97adde4a1c9395514dc886a5c60f2e425340ec723c6d"
)
EXPECTED_TRAIN_CACHE_MANIFEST_SHA256 = (
    "8253358d00eecc38d89076c12c98d3239a7e3e0505464d90917a8fa64161ede4"
)
EXPECTED_AUX_SCHEDULE_SHA256 = (
    "4155f16f132d0f7374d00595bf061031358c1bb9d06ab5325a9e68eab022754d"
)
EXPECTED_RUN_ORDER_SHA256 = (
    "cc50f1f13d5989d81bb46e1bb35ba744c371e5e21941fb3bbd04c3a50ff04b6a"
)
EXPECTED_BC_MODEL_MANIFEST_SHA256 = (
    "8659791eb993e418277fe3bd6b77c70c8dd9f10c57055a906ca98677086990fd"
)
EXPECTED_BC_PLUS_MODEL_MANIFEST_SHA256 = (
    "d1a15f83898224b2a17fdedb84de245f25b79b7b56cf4ae8453a0b5167e2eb8a"
)
EXPECTED_BC_WEIGHTS_SHA256 = (
    "78c44718927320160a411ca62f3767d2659423a6f15b10b6ba6fd0a528246d90"
)
EXPECTED_BC_PLUS_WEIGHTS_SHA256 = (
    "0dc0f88d851ec1c9ee59d9f82518937f268eb9a37623e4cf4ea919a2e44076e9"
)
EXPECTED_PPO1_BEST_WEIGHTS_SHA256 = (
    "9fee0bc26e8b09a7fd9f59a41832f4cb61ae226f01d1d66ee6638763afbb974b"
)
EXPECTED_PPO2_BEST_WEIGHTS_SHA256 = (
    "33162c7cfa7d1e82cb6cbe197f156ca04c047c629efd6333b47003de2225bf71"
)
EXPECTED_SHORT_REMAINING_SHA256 = (
    "e330992eea2e3ed00ec00d18c96dc3c9a70e202af0f991560c986424e779ef51"
)
EXPECTED_SEED_BATCH_SHA256 = {
    "neural-short-1": "c53915f8c44c34d3d6b290c35e888599e70c74276654cbe8d74d46b5ba0953c2",
    "neural-bc-1": "8611b56b80e45fae15ace8c4f15a8415f81c2070a1219ded757a20d47f0771b1",
    "neural-ppo-1": "9baa491e02bcd0f0225559cd02c0bc4c7f69c4a470caa225c97cb6342c342896",
    "neural-ppo-2": "b70159554ffcf047401671a8248b08d0fd5562d75977a97b439d48d37aa66e27",
    "neural-dev-1": "170bf7472ccf94669c07b1fa663e743fe0246aa7c688b491e3d43fac555fbb85",
    "neural-final-1": "34e6b16759db12faff1c0a75bde32fdaf1251387074a15dcbfc4aa2a4157f888",
    "neural-direct-1": "07bb692f47d81c41e3e6e8f313fd3fa9e90e80bdf9a035de246c384a5ee8278e",
    "neural-final-2": "4c80db3dae9c743083b31e9ab2eb98b5d3dcf1243c45b1cef3c7a5618f352f4e",
}
EXPECTED_PPO_HYPERPARAMS = {
    "games_per_line": 24_000,
    "block_games": 1_000,
    "epochs_per_block": 4,
    "batch_size": 256,
    "lr": 0.0003,
    "weight_decay": 0.0001,
    "betas": (0.9, 0.999),
    "eps": 1e-8,
    "max_grad_norm": 0.5,
    "clip": 0.2,
    "value_coef": 0.5,
    "aux_games": 4_000,
    "dev_games": (4_000, 8_000, 12_000, 16_000, 20_000, 24_000),
    "snapshot_blocks": (4, 8, 12, 16, 20),
    "bootstrap_seed": PAIRED_BOOTSTRAP_SEED,
    "bootstrap_resamples": PAIRED_BOOTSTRAP_RESAMPLES,
    "main_min_improvement_pp": MAIN_MIN_IMPROVEMENT_PP,
    "guardrail_pp": BC_PLUS_GUARDRAIL_PP,
    "early_stop_pp": EARLY_STOP_PP,
    "max_dev_checkpoints": MAX_DEV_CHECKPOINTS,
}
EXPECTED_DEV_CHECKPOINT_GAMES = (4_000, 8_000, 12_000, 16_000, 20_000, 24_000)
EXPECTED_SNAPSHOT_BLOCKS = (4, 8, 12, 16, 20)
EXPECTED_BC_HYPERPARAMS = {
    "optimizer": "AdamW",
    "lr": 0.001,
    "weight_decay": 0.0001,
    "batch_size": 256,
    "betas": [0.9, 0.999],
    "eps": 1e-8,
    "max_grad_norm": 0.5,
    "max_epochs": 50,
    "patience": 5,
    "early_stop_metric": "validation_multi_candidate_nll",
    "value_head_trained": False,
}
EXPECTED_BC_PLUS_HYPERPARAMS = {
    "optimizer": "AdamW",
    "lr": 0.0003,
    "weight_decay": 0.0001,
    "batch_size": 256,
    "betas": [0.9, 0.999],
    "eps": 1e-8,
    "max_grad_norm": 0.5,
    "new_optimizer_state": True,
    "validation_used": False,
    "value_head_trained": False,
}
EXPECTED_SNAPSHOT_INDEXES = (3, 7, 11, 15, 19)
_OUTCOME_VALUES = {"win": 1.0, "loss": 0.0, "draw": 0.0}
STOP_A_TOOL_NOT_VERIFIED = "工具未核验"
STOP_A_VERIFIED = "已核验外部文件"
STOP_A_MISMATCH = "外部文件摘要不符"
STOP_A_MISSING = "外部文件不存在"


class RecomputeError(RuntimeError):
    """输入非法 / 数据无效 / 证据不一致（fail-closed）。"""


# ---------------------------------------------------------------------------
# 基础校验
# ---------------------------------------------------------------------------


def _require_numeric(value: Any, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RecomputeError(f"{label} 必须是数值：{value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise RecomputeError(f"{label} 必须是有限数值：{value!r}")
    return number


def _require_positive_int(value: Any, *, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise RecomputeError(f"{label} 必须是正整数：{value!r}")
    return value


def _require_nonnegative_int(value: Any, *, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RecomputeError(f"{label} 必须是非负整数：{value!r}")
    return value


def _require_nonempty_string(value: Any, *, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise RecomputeError(f"{label} 必须是非空字符串：{value!r}")
    return value


def _numeric_sequence(value: Any, *, label: str) -> tuple[float, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise RecomputeError(f"{label} 必须是数值序列")
    return tuple(
        _require_numeric(item, label=f"{label}[{index}]")
        for index, item in enumerate(value)
    )


def outcome_value(label: Any) -> float:
    """胜指示值：win=1，loss/draw=0；错误 / 超时 / 未知标签一律拒绝。"""
    if not isinstance(label, str) or label not in _OUTCOME_VALUES:
        raise RecomputeError(
            f"终局标签非法：{label!r}（error / timeout / unfinished 不是平局）"
        )
    return _OUTCOME_VALUES[label]


def percentile(sorted_values: Sequence[float], probability: float) -> float:
    """升序样本的线性插值分位；拒绝空样本 / 乱序 / 越界概率。"""
    values = _numeric_sequence(sorted_values, label="sorted_values")
    if not values:
        raise RecomputeError("percentile 的样本为空")
    for index in range(1, len(values)):
        if values[index] < values[index - 1]:
            raise RecomputeError(
                f"percentile 的样本必须升序：index {index} "
                f"({values[index - 1]!r} > {values[index]!r})"
            )
    probability_value = _require_numeric(probability, label="probability")
    if not 0.0 <= probability_value <= 1.0:
        raise RecomputeError(f"probability 越界：{probability!r}")
    if len(values) == 1:
        return values[0]
    position = (len(values) - 1) * probability_value
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return values[lower]
    fraction = position - lower
    return values[lower] * (1.0 - fraction) + values[upper] * fraction


def _parse_comparisons(
    comparisons: Any, *, arms: Mapping[str, Sequence[float]]
) -> tuple[tuple[str, str, str], ...]:
    if isinstance(comparisons, (str, bytes, bytearray)) or not isinstance(
        comparisons, Sequence
    ):
        raise RecomputeError("comparisons 必须是 (left, right) 序列")
    if not comparisons:
        raise RecomputeError("comparisons 不能为空")
    parsed: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for index, item in enumerate(comparisons):
        if (
            isinstance(item, (str, bytes, bytearray))
            or not isinstance(item, Sequence)
            or len(item) != 2
        ):
            raise RecomputeError(
                f"comparisons[{index}] 必须是 (left, right) 二元组：{item!r}"
            )
        left, right = item
        for name in (left, right):
            if not isinstance(name, str) or not name:
                raise RecomputeError(
                    f"comparisons[{index}] 的臂名必须是非空字符串：{name!r}"
                )
            if name not in arms:
                raise RecomputeError(
                    f"比较引用了未知臂 {name!r}；可用臂={sorted(arms)}"
                )
        key = f"{left}_minus_{right}"
        if key in seen:
            raise RecomputeError(f"重复的配对比对：{key}")
        seen.add(key)
        parsed.append((key, left, right))
    return tuple(parsed)


def paired_bootstrap(
    deal_values: Mapping[str, Sequence[float]],
    comparisons: Sequence[tuple[str, str]],
    *,
    resamples: int = PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = PAIRED_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """逐副配对差 + 共用副索引的双侧 95% percentile bootstrap。

    重采样复现票 04 冻结口径：``random.Random(seed)``，每个 replicate 先抽一组副索引，
    所有臂共用；再逐比较计算左减右。该实现不 import 票 04 的统计模块。
    """
    if not isinstance(deal_values, Mapping):
        raise RecomputeError("deal_values 必须是臂名 → 逐副数值序列的映射")
    if not deal_values:
        raise RecomputeError("deal_values 不能为空")
    resample_count = _require_positive_int(resamples, label="resamples")
    random_seed = _require_nonnegative_int(seed, label="seed")

    arms: dict[str, tuple[float, ...]] = {}
    for arm, values in deal_values.items():
        arm_name = _require_nonempty_string(arm, label="臂名")
        sequence = _numeric_sequence(values, label=f"臂 {arm_name!r}")
        if not sequence:
            raise RecomputeError(f"臂 {arm_name!r} 的逐副数值序列为空")
        arms[arm_name] = sequence
    lengths = {len(sequence) for sequence in arms.values()}
    if len(lengths) != 1:
        detail = "，".join(f"{arm}={len(sequence)}" for arm, sequence in arms.items())
        raise RecomputeError(f"各臂逐副数值长度不一致：{detail}")
    n = lengths.pop()

    parsed = _parse_comparisons(comparisons, arms=arms)
    differences = {
        key: tuple(arms[left][index] - arms[right][index] for index in range(n))
        for key, left, right in parsed
    }
    observed = {
        key: sum(values) / n * 100.0 for key, values in differences.items()
    }

    rng = random.Random(random_seed)
    estimates: dict[str, list[float]] = {key: [] for key, _left, _right in parsed}
    for _ in range(resample_count):
        indices = [rng.randrange(n) for _ in range(n)]
        for key, _left, _right in parsed:
            diff = differences[key]
            estimates[key].append(
                sum(diff[index] for index in indices) / n * 100.0
            )

    summaries: dict[str, dict[str, Any]] = {}
    for key, left, right in parsed:
        samples = estimates[key]
        samples.sort()
        summaries[key] = {
            "left": left,
            "right": right,
            "n": n,
            "mean_pp": observed[key],
            "ci95_pp": [
                percentile(samples, 0.025),
                percentile(samples, 0.975),
            ],
            "resamples": resample_count,
            "seed": random_seed,
            "method": BOOTSTRAP_METHOD,
        }
    return {
        "n": n,
        "comparisons": summaries,
        "resamples": resample_count,
        "seed": random_seed,
        "method": BOOTSTRAP_METHOD,
        "arms_share_resamples": True,
    }


# ---------------------------------------------------------------------------
# 判定：guardrail / 两个共同主判据 / 开发早停
# ---------------------------------------------------------------------------


def _comparison_summary(value: Any, *, label: str) -> tuple[float, float, float]:
    if not isinstance(value, Mapping):
        raise RecomputeError(f"{label} 必须是含 mean_pp / ci95_pp 的对象")
    mean_pp = _require_numeric(value.get("mean_pp"), label=f"{label}.mean_pp")
    ci = value.get("ci95_pp")
    if (
        isinstance(ci, (str, bytes, bytearray))
        or not isinstance(ci, Sequence)
        or len(ci) != 2
    ):
        raise RecomputeError(f"{label}.ci95_pp 必须是 [下界, 上界] 二元序列")
    lower = _require_numeric(ci[0], label=f"{label}.ci95_pp[0]")
    upper = _require_numeric(ci[1], label=f"{label}.ci95_pp[1]")
    if lower > upper:
        raise RecomputeError(f"{label}.ci95_pp 下界大于上界：{lower!r} > {upper!r}")
    return mean_pp, lower, upper


_GUARDRAIL_STATUSES = frozenset(
    {"guardrail_triggered", "control_weak", "not_triggered"}
)


def guardrail_decision(summary: Mapping[str, Any]) -> dict[str, Any]:
    """BC+ 控制 guardrail（不是非劣检验）；BC+ − BC 的配对差摘要 → 状态。"""
    mean_pp, _lower, upper = _comparison_summary(summary, label="guardrail summary")
    triggered = mean_pp <= BC_PLUS_GUARDRAIL_PP and upper < 0.0
    if triggered:
        status = "guardrail_triggered"
    elif mean_pp < 0.0:
        status = "control_weak"
    else:
        status = "not_triggered"
    return {
        "status": status,
        "triggered": triggered,
        "mean_pp": mean_pp,
        "ci95_upper_pp": upper,
        "threshold_pp": BC_PLUS_GUARDRAIL_PP,
        "note": (
            "BC+ 比 BC 低 ≥2pp 且双侧 95% 上界 <0 ⇒ 触发，停，不进入票 04；"
            "点估计偏低但未触发 ⇒ 控制偏弱，交用户裁定；不是非劣检验"
        ),
    }


def _normalize_guardrail_status(value: Any) -> str:
    if isinstance(value, Mapping):
        value = value.get("status")
    if not isinstance(value, str) or value not in _GUARDRAIL_STATUSES:
        raise RecomputeError(
            f"guardrail_status 非法：{value!r}；可用={sorted(_GUARDRAIL_STATUSES)}"
        )
    return value


_VS_BC_KEYS = (
    "ppo_minus_bc",
    "ppo_vs_bc",
    "mean_ppo_minus_bc",
    "mean_ppo_vs_bc",
    "primary_vs_bc",
    "relative_to_bc",
)
_VS_BC_PLUS_KEYS = (
    "ppo_minus_bc_plus",
    "ppo_minus_bcplus",
    "ppo_vs_bc_plus",
    "ppo_vs_bcplus",
    "mean_ppo_minus_bc_plus",
    "mean_ppo_minus_bcplus",
    "mean_ppo_vs_bc_plus",
    "mean_ppo_vs_bcplus",
    "primary_vs_bc_plus",
    "primary_vs_bcplus",
    "relative_to_bc_plus",
)


def _normalize_key(text: str) -> str:
    return (
        text.strip().lower().replace("-", "_").replace("+", "plus").replace(" ", "_")
    )


def _pick_primary(comparisons: Mapping[str, Any], keys: Sequence[str], label: str):
    normalized: dict[str, tuple[str, Any]] = {}
    for key, value in comparisons.items():
        if not isinstance(key, str) or not key:
            raise RecomputeError(f"比较键必须是非空字符串：{key!r}")
        normalized[_normalize_key(key)] = (key, value)
    matches = [normalized[key] for key in keys if key in normalized]
    if not matches:
        raise RecomputeError(f"缺少{label}主比较；接受键={list(keys)}")
    if len(matches) > 1:
        raise RecomputeError(
            f"{label}主比较键不唯一：{[original for original, _ in matches]}"
        )
    return matches[0]


def main_decision(
    comparisons: Mapping[str, Any],
    *,
    guardrail_status: str | Mapping[str, Any],
    line_directions: Mapping[str, Any],
) -> dict[str, Any]:
    """两个共同主判据 + 两线方向 + guardrail 覆盖；不做多重性校正。"""
    status_in = _normalize_guardrail_status(guardrail_status)
    if not isinstance(comparisons, Mapping):
        raise RecomputeError("comparisons 必须是比较名 → 摘要的映射")
    comparison_map = comparisons.get("comparisons", comparisons)
    if not isinstance(comparison_map, Mapping):
        raise RecomputeError("comparisons.comparisons 必须是映射")
    bc_key, bc_summary = _pick_primary(
        comparison_map, _VS_BC_KEYS, "相对 BC"
    )
    bc_plus_key, bc_plus_summary = _pick_primary(
        comparison_map, _VS_BC_PLUS_KEYS, "相对 BC+"
    )
    mean_bc, lower_bc, upper_bc = _comparison_summary(
        bc_summary, label=f"comparison {bc_key!r}"
    )
    mean_bc_plus, lower_bc_plus, upper_bc_plus = _comparison_summary(
        bc_plus_summary, label=f"comparison {bc_plus_key!r}"
    )
    if not isinstance(line_directions, Mapping) or len(line_directions) != 2:
        raise RecomputeError("line_directions 必须恰好给出两条 PPO 线相对 BC 的点估计")
    line_values: dict[str, float] = {}
    for name, value in line_directions.items():
        line_name = _require_nonempty_string(name, label="line_directions 的线名")
        if isinstance(value, Mapping):
            point = _require_numeric(
                value.get("mean_pp"), label=f"line_directions[{line_name!r}].mean_pp"
            )
        else:
            point = _require_numeric(value, label=f"line_directions[{line_name!r}]")
        line_values[line_name] = point

    bc_mean_ok = mean_bc >= MAIN_MIN_IMPROVEMENT_PP
    bc_lower_ok = lower_bc > 0.0
    bc_passed = bc_mean_ok and bc_lower_ok
    bc_plus_passed = lower_bc_plus > 0.0
    lines_passed = all(value > 0.0 for value in line_values.values())
    primary_passed = bc_passed and bc_plus_passed
    criteria_passed = primary_passed and lines_passed
    guardrail_triggered = status_in == "guardrail_triggered"
    if guardrail_triggered:
        status = "guardrail_triggered"
    elif criteria_passed:
        status = "technically_feasible"
    else:
        status = "criteria_not_met"

    reasons: list[str] = []
    if status_in == "guardrail_triggered":
        reasons.append(
            "BC+ guardrail 触发：控制无效，停止进入正式运行，"
            "不得以优于 BC+ 作为排除继续模仿的证据"
        )
    elif status_in == "control_weak":
        reasons.append("BC+ 控制偏弱：不得作排除继续模仿的结论，须用户裁定")
    if bc_passed:
        reasons.append(
            f"相对 BC 主判据通过：mean_pp={mean_bc:.6g} ≥ "
            f"{MAIN_MIN_IMPROVEMENT_PP:g} 且 95% 下界 {lower_bc:.6g} > 0"
        )
    else:
        reasons.append(
            f"相对 BC 主判据未通过：mean_pp={mean_bc:.6g}（需 ≥ "
            f"{MAIN_MIN_IMPROVEMENT_PP:g}）且 95% 下界 {lower_bc:.6g}（需 > 0）"
        )
    if bc_plus_passed:
        reasons.append(f"相对 BC+ 主判据通过：95% 下界 {lower_bc_plus:.6g} > 0")
    else:
        reasons.append(
            f"相对 BC+ 主判据未通过：95% 下界 {lower_bc_plus:.6g}（需 > 0）"
        )
    line_text = "，".join(f"{name}={value:.6g}" for name, value in line_values.items())
    if lines_passed:
        reasons.append(f"两条 PPO 线相对 BC 的点估计均为正：{line_text}")
    else:
        reasons.append(f"存在 PPO 线相对 BC 点估计不为正：{line_text}")

    note = (
        "两个共同主判据（相对 BC：mean_pp ≥ 2pp 且 95% 下界 > 0；相对 BC+："
        "95% 下界 > 0）同时成立，并检查每条 PPO 线相对 BC 点估计 > 0；均按双侧 95% "
        "配对 bootstrap 区间判定，不做多重性校正；guardrail 不是非劣检验。"
    )
    if guardrail_triggered:
        note += (
            " BC+ guardrail 已触发：控制无效，停止进入正式运行；"
            "不得以优于 BC+ 作为排除继续模仿的证据。"
        )
    elif status_in == "control_weak":
        note += " BC+ 控制偏弱：不得作排除继续模仿的结论，须用户裁定。"
    else:
        note += " BC+ 控制未触发；也不能声称 BC+ 与 BC 等价。"

    return {
        "status": status,
        "passed": status == "technically_feasible",
        "reasons": reasons,
        "note": note,
        "guardrail_status": status_in,
        "guardrail_triggered": guardrail_triggered,
        "control_weak": status_in == "control_weak",
        "technically_feasible": status == "technically_feasible",
        "primary_criteria_met": primary_passed,
        "relative_to_bc": {
            "comparison": bc_key,
            "mean_pp": mean_bc,
            "ci95_pp": [lower_bc, upper_bc],
            "lower_pp": lower_bc,
            "required_mean_pp": MAIN_MIN_IMPROVEMENT_PP,
            "mean_ok": bc_mean_ok,
            "lower_ok": bc_lower_ok,
            "passed": bc_passed,
        },
        "relative_to_bc_plus": {
            "comparison": bc_plus_key,
            "mean_pp": mean_bc_plus,
            "ci95_pp": [lower_bc_plus, upper_bc_plus],
            "lower_pp": lower_bc_plus,
            "passed": bc_plus_passed,
        },
        "line_directions": {
            "values": line_values,
            "passed": lines_passed,
        },
        "multiplicity_correction": "none",
        "criteria_count": 2,
        "alpha": 0.05,
    }


def early_stop_decision(
    history_pp: Sequence[float], *, threshold_pp: float = -EARLY_STOP_PP
) -> dict[str, Any]:
    """按到达顺序选模 / 早停：平分取较早；连续两个检查点低于当时最佳 ≥5pp 即停。"""
    history = _numeric_sequence(history_pp, label="history_pp")
    if not history:
        raise RecomputeError("history_pp 不能为空：还没有检查点")
    threshold = _require_numeric(threshold_pp, label="threshold_pp")
    if threshold <= 0.0:
        raise RecomputeError(f"threshold_pp 必须为正：{threshold_pp!r}")
    best_pp = history[0]
    best_position = 0
    consecutive_below = 0
    for position in range(1, len(history)):
        value = history[position]
        if best_pp - value >= threshold:
            consecutive_below += 1
            continue
        consecutive_below = 0
        if value > best_pp:
            best_pp = value
            best_position = position
    count = len(history)
    limit_reached = count >= MAX_DEV_CHECKPOINTS
    stop = consecutive_below >= 2
    if stop:
        stop_reason = "consecutive_below_threshold"
    elif limit_reached:
        stop_reason = "checkpoint_limit_reached"
    else:
        stop_reason = "none"
    return {
        "checkpoint_count": count,
        "max_checkpoints": MAX_DEV_CHECKPOINTS,
        "limit_reached": limit_reached,
        "best_index": best_position,
        "best_position": best_position,
        "best_pp": best_pp,
        "latest_pp": history[-1],
        "consecutive_below": consecutive_below,
        "stop": stop,
        "stop_reason": stop_reason,
        "threshold_pp": threshold,
    }


def select_best_checkpoint(history_pp: Sequence[float]) -> int:
    return int(early_stop_decision(history_pp)["best_index"])


# ---------------------------------------------------------------------------
# 逐副结果复算（最终 / 直接 / BC 参照）
# ---------------------------------------------------------------------------


def _rows_by_deal(rows: Sequence[Mapping[str, Any]], *, label: str) -> list[Mapping[str, Any]]:
    if isinstance(rows, (str, bytes, bytearray)) or not isinstance(rows, Sequence):
        raise RecomputeError(f"{label} 必须是逐副行序列")
    if not rows:
        raise RecomputeError(f"{label} 不能为空")
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise RecomputeError(f"{label}[{index}] 必须是对象")
    return list(rows)


def _arm_metadata(
    rows: Sequence[Mapping[str, Any]],
    arms: Sequence[str],
    *,
    required_metadata: Sequence[str] = ("role", "position"),
) -> dict[str, Any]:
    deal_meta: dict[Any, dict[str, Any]] = {}
    seen: set[tuple[Any, str]] = set()
    arm_meta: dict[str, dict[str, Any]] = {arm: {} for arm in arms}
    counts = Counter()
    for index, row in enumerate(rows):
        seed = row.get("seed")
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise RecomputeError(f"rows[{index}].seed 必须是整数：{seed!r}")
        arm = row.get("arm")
        if arm not in arms:
            raise RecomputeError(
                f"rows[{index}].arm 非法：{arm!r}；期望 {list(arms)}"
            )
        outcome_value(row.get("outcome"))
        key = (seed, arm)
        if key in seen:
            raise RecomputeError(f"重复的 (seed, arm) 行：seed={seed} arm={arm}")
        seen.add(key)
        if row.get("focus_seat") != 0:
            raise RecomputeError(f"rows[{index}].focus_seat 必须为 0")
        if row.get("non_focus_seats") != [1, 2]:
            raise RecomputeError(f"rows[{index}].non_focus_seats 必须为 [1, 2]")
        if row.get("non_focus_policy") != "ai-v16":
            raise RecomputeError(
                f"rows[{index}].non_focus_policy 必须为 ai-v16：{row.get('non_focus_policy')!r}"
            )
        meta = {field: row.get(field) for field in required_metadata}
        for field, value in meta.items():
            if not isinstance(value, str) or not value:
                raise RecomputeError(f"rows[{index}].{field} 必须是非空字符串")
        if seed in deal_meta and deal_meta[seed] != meta:
            raise RecomputeError(
                f"seed={seed} 的 {required_metadata} 跨臂不一致：{deal_meta[seed]!r} != {meta!r}"
            )
        deal_meta[seed] = meta
        for field in ("policy_version", "weights_sha256"):
            if field in row:
                value = row.get(field)
                if not isinstance(value, str) or not value:
                    raise RecomputeError(
                        f"rows[{index}].{field} 必须是非空字符串：{value!r}"
                    )
                previous = arm_meta[arm].get(field)
                if previous is not None and previous != value:
                    raise RecomputeError(
                        f"臂 {arm} 的 {field} 跨副不一致：{previous!r} != {value!r}"
                    )
                arm_meta[arm][field] = value
        counts[arm] += 1
    missing: list[str] = []
    for seed in deal_meta:
        for arm in arms:
            if (seed, arm) not in seen:
                missing.append(f"seed={seed} arm={arm}")
    if missing:
        raise RecomputeError(f"缺失整臂行：{', '.join(missing[:8])}")
    for arm in arms:
        if counts[arm] != len(deal_meta):
            raise RecomputeError(
                f"臂 {arm} 行数 {counts[arm]} != 副数 {len(deal_meta)}"
            )
    return {"deal_meta": deal_meta, "arm_meta": arm_meta}


def _role_risk(
    deal_rows: Sequence[Mapping[str, Any]],
    comparisons: Sequence[tuple[str, str]],
    *,
    group_field: str,
    resamples: int,
    seed: int,
    threshold_pp: float = -ROLE_RISK_PP,
) -> dict[str, Any]:
    groups_members: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in deal_rows:
        name = row.get(group_field)
        if not isinstance(name, str) or not name:
            raise RecomputeError(f"逐副行缺少非空字符串字段 {group_field!r}")
        groups_members[name].append(row)
    groups: dict[str, dict[str, Any]] = {}
    top_reasons: list[str] = []
    for name in sorted(groups_members):
        members = groups_members[name]
        values = {
            arm: [float(row[arm]) for row in members]
            for arm in sorted({arm for pair in comparisons for arm in pair})
        }
        bootstrap = paired_bootstrap(
            values, comparisons, resamples=resamples, seed=seed
        )
        comparison_rows: dict[str, dict[str, Any]] = {}
        group_reasons: list[str] = []
        for left, right in comparisons:
            key = f"{left}_minus_{right}"
            summary = bootstrap["comparisons"][key]
            mean_pp = summary["mean_pp"]
            lower_pp, upper_pp = summary["ci95_pp"]
            differences_pp = [
                (row[left] - row[right]) * 100.0 for row in members
            ]
            if len(differences_pp) > 1:
                variance_pp2 = sum(
                    (value - mean_pp) ** 2 for value in differences_pp
                ) / (len(differences_pp) - 1)
            else:
                variance_pp2 = 0.0
            standard_error = (
                math.sqrt(variance_pp2 / len(differences_pp))
                if differences_pp
                else 0.0
            )
            risk = mean_pp <= -threshold_pp and upper_pp < 0.0
            reasons: list[str] = []
            if risk:
                reason = (
                    f"{group_field} {name}：{key} mean_pp={mean_pp:.6g} ≤ "
                    f"{-threshold_pp:g} 且 95% 上界 {upper_pp:.6g} < 0，触发角色风险"
                )
                reasons.append(reason)
                group_reasons.append(reason)
                top_reasons.append(reason)
            comparison_rows[key] = {
                **summary,
                "ci95_upper_pp": upper_pp,
                "variance_pp2": variance_pp2,
                "sd_pp": math.sqrt(variance_pp2),
                "standard_error_pp": standard_error,
                "approx_95_halfwidth_pp": 1.96 * standard_error,
                "risk": risk,
                "reasons": reasons,
            }
        groups[name] = {
            "n": len(members),
            "risk": bool(group_reasons),
            "reasons": group_reasons,
            "comparisons": comparison_rows,
        }
    return {
        "group_field": group_field,
        "groups": groups,
        "risk": bool(top_reasons),
        "reasons": top_reasons,
        "threshold_pp": threshold_pp,
        "trigger_pp": -threshold_pp,
        "resamples": resamples,
        "seed": seed,
        "method": BOOTSTRAP_METHOD,
        "note": (
            "角色/位置分层只作辅助：任一层的给定比较 mean_pp ≤ -2pp 且 95% 上界 < 0 "
            "才标角色风险；每层独立重采样、不做多重性校正，不能替代两个共同主判据；"
            "触发只交用户裁定，不得自动扩武将/上云/接产品"
        ),
    }


def _resolution(deal_values: Mapping[str, Sequence[float]], n: int) -> dict[str, Any]:
    differences = [
        deal_values["ppo"][index] - deal_values["bc"][index] for index in range(n)
    ]
    mean = sum(differences) / n
    if n > 1:
        variance = sum((value - mean) ** 2 for value in differences) / (n - 1)
    else:
        variance = 0.0
    se_pp = math.sqrt(variance / n) * 100.0 if n else 0.0
    return {
        "target_pp": MAIN_MIN_IMPROVEMENT_PP,
        "n_deals": n,
        "observed_mean_pp": mean * 100.0,
        "observed_variance_pp2": variance * 10000.0,
        "observed_se_pp": se_pp,
        "approx_95_halfwidth_pp": 1.96 * se_pp,
        "note": (
            "2pp 是开跑前用票 02 短测 / 票 03 配对参照估计的分辨能力假设，不是最终数据的事后保证；"
            "448 短测各组使用不同种子，不能当作同副配对数据；票 03 配对结果只作明确标注的敏感性分析"
        ),
    }


def recompute_final(
    rows: Sequence[Mapping[str, Any]],
    *,
    guardrail_status: str | Mapping[str, Any] = "not_triggered",
    resamples: int = PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = PAIRED_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """最终共同对手：四臂逐副的独立复算。调用方必须传入票 03 的质量参照 guardrail。"""
    row_list = _rows_by_deal(rows, label="final rows")
    arms = FINAL_ARMS
    metadata = _arm_metadata(row_list, arms)
    by_seed: dict[int, dict[str, str]] = defaultdict(dict)
    for row in row_list:
        by_seed[int(row["seed"])][str(row["arm"])] = str(row["outcome"])
    seeds = tuple(sorted(by_seed))
    values = {arm: [] for arm in arms}
    counts = {arm: Counter() for arm in arms}
    for seed_value in seeds:
        arm_outcomes = by_seed[seed_value]
        for arm in arms:
            outcome = arm_outcomes[arm]
            values[arm].append(outcome_value(outcome))
            counts[arm][outcome] += 1
    ppo_mean = tuple(
        (values["ppo-1"][index] + values["ppo-2"][index]) / 2.0
        for index in range(len(seeds))
    )
    deal_values = {**values, "ppo": ppo_mean}
    comparisons = [
        ("ppo", "bc"),
        ("ppo", "bc_plus"),
        ("ppo-1", "bc"),
        ("ppo-2", "bc"),
        ("ppo-1", "bc_plus"),
        ("ppo-2", "bc_plus"),
    ]
    bootstrap = paired_bootstrap(
        deal_values, comparisons, resamples=resamples, seed=seed
    )
    line_directions = {
        "ppo-1": bootstrap["comparisons"]["ppo-1_minus_bc"]["mean_pp"],
        "ppo-2": bootstrap["comparisons"]["ppo-2_minus_bc"]["mean_pp"],
    }
    decision = main_decision(
        bootstrap,
        guardrail_status=guardrail_status,
        line_directions=line_directions,
    )
    deal_rows: list[dict[str, Any]] = []
    for index, seed_value in enumerate(seeds):
        meta = metadata["deal_meta"][seed_value]
        deal_rows.append(
            {
                "seed": seed_value,
                "role": meta["role"],
                "position": meta["position"],
                "ppo": ppo_mean[index],
                "ppo-1": values["ppo-1"][index],
                "ppo-2": values["ppo-2"][index],
                "bc": values["bc"][index],
                "bc_plus": values["bc_plus"][index],
            }
        )
    role_risk = _role_risk(
        deal_rows,
        [("ppo", "bc"), ("ppo", "bc_plus")],
        group_field="role",
        resamples=resamples,
        seed=seed,
    )
    position_risk = _role_risk(
        deal_rows,
        [("ppo", "bc"), ("ppo", "bc_plus")],
        group_field="position",
        resamples=resamples,
        seed=seed,
    )
    legal_draws = {
        arm: int(counts[arm].get("draw", 0)) for arm in arms
    }
    return {
        "kind": "final_evaluation_recompute",
        "schema_version": 1,
        "n_deals": len(seeds),
        "arms": list(arms),
        "arm_values_pp": {
            arm: sum(values[arm]) / len(seeds) * 100.0 for arm in arms
        },
        "legal_draws": legal_draws,
        "legal_draw_denominator": len(seeds),
        "outcome_counts": {
            arm: dict(sorted(counts[arm].items())) for arm in arms
        },
        "bootstrap": bootstrap,
        "comparisons": bootstrap["comparisons"],
        "main_decision": decision,
        "line_directions_pp": line_directions,
        "role_risk": role_risk,
        "position_risk": position_risk,
        "resolution": _resolution(deal_values, len(seeds)),
        "metadata": metadata["arm_meta"],
        "note": (
            "四臂共用逐副重采样；相对 BC 与相对 BC+ 是两个共同主判据，"
            "不做多重性校正，两者都必须成立；合法平局留在分母、值为 0"
        ),
    }


def recompute_direct(
    rows: Sequence[Mapping[str, Any]],
    *,
    lines: Sequence[str] = ("ppo-1", "ppo-2"),
    expected_deals: int | None = None,
    resamples: int = PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = PAIRED_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """直接交锋：每副两局按副聚类，不当成双倍独立牌局。"""
    row_list = _rows_by_deal(rows, label="direct rows")
    if len(set(lines)) != len(lines) or not lines:
        raise RecomputeError("直接交锋 lines 不能重复或为空")
    by_line: dict[str, dict[int, list[Mapping[str, Any]]]] = {
        line: defaultdict(list) for line in lines
    }
    for index, row in enumerate(row_list):
        line = row.get("line")
        if line not in by_line:
            raise RecomputeError(f"direct rows[{index}].line 非法：{line!r}")
        deal_index = row.get("deal_index")
        if isinstance(deal_index, bool) or not isinstance(deal_index, int) or deal_index < 0:
            raise RecomputeError(f"direct rows[{index}].deal_index 必须是非负整数")
        if row.get("game") not in (1, 2):
            raise RecomputeError(f"direct rows[{index}].game 必须是 1 或 2")
        outcome_value(row.get("ppo_outcome"))
        outcome_value(row.get("bc_outcome"))
        by_line[str(line)][deal_index].append(row)

    expected_deal_count = (
        _require_positive_int(expected_deals, label="expected_deals")
        if expected_deals is not None
        else None
    )
    line_seed_sets: dict[str, set[int]] = {}
    summaries: dict[str, Any] = {}
    for line in lines:
        deals = by_line[line]
        if not deals:
            raise RecomputeError(f"直接交锋线 {line!r} 没有对局")
        if expected_deal_count is not None and len(deals) != expected_deal_count:
            raise RecomputeError(
                f"直接交锋线 {line!r} 副数 {len(deals)} != {expected_deal_count}"
            )
        deal_seeds: set[int] = set()
        ordered: list[tuple[Mapping[str, Any], Mapping[str, Any]]] = []
        for deal_index, games in sorted(deals.items()):
            if len(games) != 2:
                raise RecomputeError(
                    f"直接交锋 line={line} deal={deal_index} 不是两局：{len(games)}"
                )
            games_sorted = sorted(games, key=lambda item: int(item["game"]))
            first_game, second_game = games_sorted
            if first_game.get("seed") != second_game.get("seed"):
                raise RecomputeError(
                    f"直接交锋 line={line} deal={deal_index} 两局 seed 不同"
                )
            if {first_game.get("game"), second_game.get("game")} != {1, 2}:
                raise RecomputeError(
                    f"直接交锋 line={line} deal={deal_index} game 编号不完整"
                )
            ppo_seats = {first_game.get("ppo_seat"), second_game.get("ppo_seat")}
            bc_seats = {first_game.get("bc_seat"), second_game.get("bc_seat")}
            if len(ppo_seats) != 2:
                raise RecomputeError(
                    f"直接交锋 line={line} deal={deal_index} 两局没有换座"
                )
            if len(bc_seats) != 2:
                raise RecomputeError(
                    f"直接交锋 line={line} deal={deal_index} BC 两局没有换座"
                )
            seed_value = first_game.get("seed")
            if seed_value in deal_seeds:
                raise RecomputeError(
                    f"直接交锋 line={line} 的 deal seed 重复：{seed_value}"
                )
            deal_seeds.add(int(seed_value))
            v16_seats = {
                first_game.get("v16_seat"),
                second_game.get("v16_seat"),
            }
            if len(v16_seats) != 1:
                raise RecomputeError(
                    f"直接交锋 line={line} deal={deal_index} 两局 v16 座位未保持"
                )
            for game_index, game in enumerate((first_game, second_game), start=1):
                seats = {
                    game.get("ppo_seat"),
                    game.get("bc_seat"),
                    game.get("v16_seat"),
                }
                if seats != {0, 1, 2}:
                    raise RecomputeError(
                        f"直接交锋 line={line} deal={deal_index} game={game_index} "
                        f"seats 不是 0/1/2：{seats!r}"
                    )
                expected_roles = (
                    ("landlord", "farmer") if game_index == 1 else ("farmer", "landlord")
                )
                if (game.get("ppo_role"), game.get("bc_role")) != expected_roles:
                    raise RecomputeError(
                        f"直接交锋 line={line} deal={deal_index} game={game_index} "
                        f"角色没有互换：{game.get('ppo_role')!r}/{game.get('bc_role')!r}"
                    )
                if game.get("v16_role") != "farmer":
                    raise RecomputeError(
                        f"直接交锋 line={line} deal={deal_index} game={game_index} "
                        "v16 不在农民席"
                    )
            ordered.append((first_game, second_game))
        line_seed_sets[line] = deal_seeds
        ppo_means = tuple(
            sum(outcome_value(game["ppo_outcome"]) for game in games) / 2.0
            for games in ordered
        )
        bc_means = tuple(
            sum(outcome_value(game["bc_outcome"]) for game in games) / 2.0
            for games in ordered
        )
        ppo_wins: Counter[str] = Counter()
        bc_wins: Counter[str] = Counter()
        for game in row_list:
            if game.get("line") != line:
                continue
            ppo_wins[str(game["ppo_outcome"])] += 1
            bc_wins[str(game["bc_outcome"])] += 1
        bootstrap = paired_bootstrap(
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
        delta_summary = bootstrap["comparisons"]["ppo_minus_bc"]
        summaries[line] = {
            "n_deals": len(deals),
            "games": sum(len(games) for games in deals.values()),
            "mean_pp": ppo_summary["mean_pp"],
            "ci95_pp": ppo_summary["ci95_pp"],
            "bc": {
                "mean_pp": bc_summary["mean_pp"],
                "ci95_pp": bc_summary["ci95_pp"],
            },
            "paired": {
                "mean_pp": delta_summary["mean_pp"],
                "ci95_pp": delta_summary["ci95_pp"],
                "note": "每副两局的 PPO 胜指示 − BC 胜指示均值；按副重采样",
            },
            "bootstrap": {
                "ppo_win": ppo_summary,
                "bc_win": bc_summary,
                "paired_delta": delta_summary,
            },
            "outcome_counts": dict(sorted(ppo_wins.items())),
            "bc_outcome_counts": dict(sorted(bc_wins.items())),
        }
    if any(line_seed_sets[line] != line_seed_sets[lines[0]] for line in lines):
        raise RecomputeError("直接交锋两条线的 deal seed 集合不一致")
    return {
        "kind": "direct_confrontation_recompute",
        "schema_version": 1,
        "lines": summaries,
        "line_deal_seeds_equal": all(
            line_seed_sets[line] == line_seed_sets[lines[0]] for line in lines
        ),
        "expected_deals_per_line": expected_deal_count,
        "note": "直接交锋不能替代共同对手主判据；按副聚类，两局共享同一副牌",
    }


def recompute_reference(
    result: Mapping[str, Any],
    *,
    resamples: int = PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = PAIRED_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """票 03 的 1,000 副 BC / BC+ / 全 v16 配对参照与 BC+ 控制 guardrail。"""
    if not isinstance(result, Mapping):
        raise RecomputeError("reference result 必须是对象")
    rows = result.get("rows")
    row_list = _rows_by_deal(rows, label="reference rows")
    if "bc" not in row_list[0] or "bc_plus" not in row_list[0] or "v16" not in row_list[0]:
        raise RecomputeError("reference rows 必须含 bc / bc_plus / v16")
    seed_map: dict[int, tuple[str, str, str, str, str]] = {}
    for index, row in enumerate(row_list):
        seed_value = row.get("game_seed", row.get("seed"))
        if isinstance(seed_value, bool) or not isinstance(seed_value, int):
            raise RecomputeError(f"reference rows[{index}] 缺少整数 game_seed")
        if seed_value in seed_map:
            raise RecomputeError(f"reference 中重复的 seed：{seed_value}")
        labels = tuple(
            _require_nonempty_string(row.get(field), label=f"reference {field}")
            for field in ("bc", "bc_plus", "v16")
        )
        for label in labels:
            outcome_value(label)
        seed_map[seed_value] = (
            labels[0],
            labels[1],
            labels[2],
            str(row.get("role")),
            str(row.get("position")),
        )
    seeds = tuple(sorted(seed_map))
    values = {
        "bc": tuple(outcome_value(seed_map[key][0]) for key in seeds),
        "bc_plus": tuple(outcome_value(seed_map[key][1]) for key in seeds),
        "v16": tuple(outcome_value(seed_map[key][2]) for key in seeds),
    }
    comparisons = [("bc", "v16"), ("bc_plus", "v16"), ("bc_plus", "bc")]
    bootstrap = paired_bootstrap(
        values, comparisons, resamples=resamples, seed=seed
    )
    guardrail = guardrail_decision(bootstrap["comparisons"]["bc_plus_minus_bc"])
    counts: dict[str, dict[str, int]] = {}
    for arm, arm_values in values.items():
        counter = Counter(seed_map[key][
            {"bc": 0, "bc_plus": 1, "v16": 2}[arm]
        ] for key in seeds)
        counts[arm] = dict(sorted(counter.items()))
    groups: dict[str, dict[str, Any]] = {}
    for field_index, field in ((3, "role"), (4, "position")):
        members: dict[str, list[int]] = defaultdict(list)
        for key in seeds:
            metadata = seed_map[key]
            if field_index == 3:
                name = metadata[3]
            else:
                name = metadata[4]
            members[name].append(key)
        groups[field] = {
            name: {
                "n": len(keys),
                "bc_minus_v16_pp": (
                    sum(values["bc"][seeds.index(k)] - values["v16"][seeds.index(k)] for k in keys)
                    / len(keys)
                    * 100.0
                ),
                "bc_plus_minus_v16_pp": (
                    sum(values["bc_plus"][seeds.index(k)] - values["v16"][seeds.index(k)] for k in keys)
                    / len(keys)
                    * 100.0
                ),
                "bc_plus_minus_bc_pp": (
                    sum(values["bc_plus"][seeds.index(k)] - values["bc"][seeds.index(k)] for k in keys)
                    / len(keys)
                    * 100.0
                ),
            }
            for name, keys in sorted(members.items())
        }
    return {
        "kind": "bc_reference_recompute",
        "schema_version": 1,
        "n_deals": len(seeds),
        "arms": ["bc", "bc_plus"],
        "comparisons": bootstrap["comparisons"],
        "bootstrap": bootstrap,
        "guardrail": guardrail,
        "outcome_counts": counts,
        "groups": groups,
        "legal_draws": {
            arm: int(counts[arm].get("draw", 0)) for arm in ("bc", "bc_plus", "v16")
        },
        "note": "all-v16 基线复用 12k 示范采集；BC / BC+ 各 1,000 局是新执行",
    }


def summarize_attempts(
    attempts: Sequence[Mapping[str, Any]],
    *,
    early_games: int = 0,
    early_seconds: float = 0.0,
    reserve_seconds: float = 0.0,
) -> dict[str, Any]:
    """按实际落账逐条汇总；失败 / 重试 / 重复验证都不伪装成成功样本。"""
    if isinstance(attempts, (str, bytes, bytearray)) or not isinstance(attempts, Sequence):
        raise RecomputeError("attempts 必须是记录序列")
    rows = []
    for index, attempt in enumerate(attempts):
        if not isinstance(attempt, Mapping):
            raise RecomputeError(f"attempts[{index}] 必须是对象")
        for field in (
            "games_started",
            "games_completed",
            "wall_seconds",
            "worker_seconds",
        ):
            _require_numeric(attempt.get(field), label=f"attempts[{index}].{field}")
        rows.append(attempt)
    status_counts = Counter(str(row.get("status")) for row in rows)
    stage_counts: dict[str, Counter[str]] = defaultdict(Counter)
    for row in rows:
        stage_counts[str(row.get("stage"))][str(row.get("status"))] += 1
    failed = [row for row in rows if row.get("status") == "failed"]
    completed = [row for row in rows if row.get("status") == "completed"]
    retry_rows = [row for row in rows if row.get("authorized_rerun")]
    return {
        "attempts": len(rows),
        "completed_attempts": len(completed),
        "failed_attempts": len(failed),
        "status_counts": dict(sorted(status_counts.items())),
        "stage_counts": {
            stage: dict(sorted(counts.items()))
            for stage, counts in sorted(stage_counts.items())
        },
        "games_started": sum(int(row["games_started"]) for row in rows),
        "games_completed": sum(int(row["games_completed"]) for row in rows),
        "failed_games_started": sum(int(row["games_started"]) for row in failed),
        "failed_games_completed": sum(int(row["games_completed"]) for row in failed),
        "completed_games_started": sum(int(row["games_started"]) for row in completed),
        "completed_games_completed": sum(int(row["games_completed"]) for row in completed),
        "retry_attempts": len(retry_rows),
        "retry_games_started": sum(int(row["games_started"]) for row in retry_rows),
        "retry_games_completed": sum(int(row["games_completed"]) for row in retry_rows),
        "wall_seconds": sum(float(row["wall_seconds"]) for row in rows),
        "failed_wall_seconds": sum(float(row["wall_seconds"]) for row in failed),
        "worker_seconds": sum(float(row["worker_seconds"]) for row in rows),
        "max_parent_rss_mib": max(
            (float(row["max_parent_rss_mib"]) for row in rows if row.get("max_parent_rss_mib") is not None),
            default=0.0,
        ),
        "max_worker_rss_mib": max(
            (float(row["peak_rss_worker_mib"]) for row in rows if row.get("peak_rss_worker_mib") is not None),
            default=0.0,
        ),
        "early_games": int(early_games),
        "early_seconds": float(early_seconds),
        "reserve_seconds": float(reserve_seconds),
        "charged_seconds": (
            sum(float(row["wall_seconds"]) for row in rows)
            + float(early_seconds)
            + float(reserve_seconds)
        ),
    }


# ---------------------------------------------------------------------------
# 报告比对 / I/O 小工具
# ---------------------------------------------------------------------------


def compare_mappings(
    actual: Any,
    expected: Any,
    *,
    path: str = "",
    tolerance: float = 1e-9,
) -> list[str]:
    """递归比较两棵 JSON 对象；返回所有不一致路径（数值按容差）。

    只要求 ``expected`` 出现的字段；额外字段不报错。用于把独立复算结果与票 04 / 票 05
    已写报告逐项对齐，任何一处不等都返回具体路径，绝不静默选一边。
    """
    mismatches: list[str] = []
    if isinstance(expected, Mapping):
        if not isinstance(actual, Mapping):
            return [f"{path or '<root>'}: 实际类型 {type(actual).__name__} != 对象"]
        for key, expected_value in expected.items():
            child = f"{path}.{key}" if path else str(key)
            if key not in actual:
                mismatches.append(f"{child}: 缺失")
                continue
            mismatches.extend(
                compare_mappings(
                    actual[key], expected_value, path=child, tolerance=tolerance
                )
            )
        return mismatches
    if isinstance(expected, Sequence) and not isinstance(
        expected, (str, bytes, bytearray)
    ):
        if not isinstance(actual, Sequence) or isinstance(
            actual, (str, bytes, bytearray)
        ):
            return [f"{path or '<root>'}: 实际类型 {type(actual).__name__} != 序列"]
        if len(actual) != len(expected):
            return [
                f"{path or '<root>'}: 长度 {len(actual)} != {len(expected)}"
            ]
        for index, (actual_item, expected_item) in enumerate(
            zip(actual, expected, strict=True)
        ):
            mismatches.extend(
                compare_mappings(
                    actual_item,
                    expected_item,
                    path=f"{path}[{index}]",
                    tolerance=tolerance,
                )
            )
        return mismatches
    if isinstance(expected, bool):
        if actual is not expected:
            mismatches.append(f"{path or '<root>'}: {actual!r} != {expected!r}")
        return mismatches
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        if isinstance(actual, bool) or not isinstance(actual, (int, float)):
            return [f"{path or '<root>'}: {actual!r} != {expected!r}"]
        if not math.isclose(
            float(actual), float(expected), rel_tol=tolerance, abs_tol=tolerance
        ):
            mismatches.append(f"{path or '<root>'}: {actual!r} != {expected!r}")
        return mismatches
    if actual != expected:
        mismatches.append(f"{path or '<root>'}: {actual!r} != {expected!r}")
    return mismatches


def sha256_file(path: str | os.PathLike[str]) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_stop_a_file(
    path: str | os.PathLike[str], expected_sha256: str
) -> dict[str, Any]:
    """核对外部停点 A 文件摘要；失败时抛 :class:`RecomputeError`，不静默接受。"""
    target = Path(path)
    if not target.is_file():
        raise RecomputeError(f"stop-A 外部文件不存在或不是文件：{target}")
    if not isinstance(expected_sha256, str) or len(expected_sha256) != 64:
        raise RecomputeError(
            f"stop-B 的 stage_A_sha256 不是合法 SHA-256：{expected_sha256!r}"
        )
    actual = sha256_file(target)
    if actual != expected_sha256:
        raise RecomputeError(
            "stop-A 外部文件 SHA-256 与 stop-B 的 stage_A_sha256 不符："
            f"expected={expected_sha256}, actual={actual}"
        )
    return {"file": str(target), "sha256": actual, "verified": True}


def stop_a_external_verification(
    expected_sha256: Any, stop_a_file: str | os.PathLike[str] | None
) -> dict[str, Any]:
    """票 06 补录：可选外部停点 A 文件。未传入时明确写“工具未核验”。"""
    expected = expected_sha256 if isinstance(expected_sha256, str) else None
    base = {
        "expected_sha256": expected,
        "actual_sha256": None,
        "file": None,
        "error": None,
    }
    if stop_a_file is None or str(stop_a_file) == "":
        return {
            **base,
            "verified": False,
            "status": "tool_not_verified",
            "label": STOP_A_TOOL_NOT_VERIFIED,
        }
    if expected is None:
        return {
            **base,
            "verified": False,
            "status": "missing_expected",
            "label": STOP_A_MISMATCH,
            "error": "stop-B 没有可比的 stage_A_sha256",
        }
    try:
        result = verify_stop_a_file(stop_a_file, expected)
    except RecomputeError as error:
        missing = not Path(stop_a_file).is_file()
        return {
            **base,
            "verified": False,
            "status": "missing_file" if missing else "mismatch",
            "label": STOP_A_MISSING if missing else STOP_A_MISMATCH,
            "error": str(error),
        }
    return {
        **base,
        "verified": True,
        "status": "verified",
        "label": STOP_A_VERIFIED,
        "actual_sha256": result["sha256"],
        "file": result["file"],
    }


def read_json(path: str | os.PathLike[str]) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RecomputeError(f"读不到 / 解析不了 JSON：{path}：{error}") from error


def read_jsonl(path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    payload = json.loads(line)
                except ValueError as error:
                    raise RecomputeError(
                        f"{path}:{line_number} 不是合法 JSON：{error}"
                    ) from error
                if not isinstance(payload, dict):
                    raise RecomputeError(f"{path}:{line_number} 不是对象")
                rows.append(payload)
    except OSError as error:
        raise RecomputeError(f"读不到 JSONL：{path}：{error}") from error
    return rows


def atomic_write_json(path: str | os.PathLike[str], payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=f".{target.name}.tmp-", dir=str(target.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise



# ---------------------------------------------------------------------------
# guardrail 时序 / 冻结文件
# ---------------------------------------------------------------------------


def _parse_utc(text: Any, *, label: str) -> datetime:
    if not isinstance(text, str) or not text:
        raise RecomputeError(f"{label} 必须是 ISO UTC 时间字符串：{text!r}")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as error:
        raise RecomputeError(f"{label} 不是合法 ISO 时间：{text!r}") from error
    if parsed.tzinfo is None:
        raise RecomputeError(f"{label} 必须带时区：{text!r}")
    return parsed.astimezone(timezone.utc)


def audit_guardrail_precondition(
    reference: Mapping[str, Any],
    line_manifests: Sequence[Mapping[str, Any]],
    final_report: Mapping[str, Any],
    *,
    reference_sha256: str,
    expected_reference_sha256: str,
) -> dict[str, Any]:
    """核对 BC+ guardrail 在执行 PPO 前已冻结，且最终报告没有改写它。"""
    errors: list[str] = []
    if not isinstance(reference, Mapping):
        raise RecomputeError("reference 必须是对象")
    guardrail = reference.get("guardrail")
    if not isinstance(guardrail, Mapping):
        raise RecomputeError("reference 缺少 guardrail 对象")
    reference_status = guardrail.get("status")
    if reference_status not in _GUARDRAIL_STATUSES:
        errors.append(f"reference guardrail.status 非法：{reference_status!r}")
    if guardrail.get("triggered") is True or reference_status == "guardrail_triggered":
        errors.append("reference guardrail 已触发：不得进入 PPO 正式训练")
    if reference_sha256 != expected_reference_sha256:
        errors.append(
            "reference 结果文件 sha 与冻结值不符："
            f"{reference_sha256!r} != {expected_reference_sha256!r}"
        )
    final_guardrail = final_report.get("main_decision", {})
    if not isinstance(final_guardrail, Mapping) or "guardrail_status" not in final_guardrail:
        summary = final_report.get("summary", {})
        if isinstance(summary, Mapping):
            final_guardrail = summary.get("main_decision", {})
    if not isinstance(final_guardrail, Mapping):
        final_guardrail = {}
    final_status = final_guardrail.get("guardrail_status")
    if final_status is None:
        # 允许直接传 summary 而不是完整 report。
        final_status = final_report.get("guardrail_status")
    if final_status != reference_status:
        errors.append(
            "最终报告的 guardrail_status 与执行前冻结的 reference 不一致："
            f"{final_status!r} != {reference_status!r}"
        )
    line_starts: list[tuple[str, datetime]] = []
    if not isinstance(line_manifests, Sequence) or not line_manifests:
        errors.append("缺少 PPO 线路 manifest，无法核对执行顺序")
    else:
        for index, manifest in enumerate(line_manifests):
            if not isinstance(manifest, Mapping):
                errors.append(f"line_manifests[{index}] 必须是对象")
                continue
            label = str(manifest.get("line") or f"line[{index}]")
            try:
                started = _parse_utc(
                    manifest.get("started_utc"), label=f"{label}.started_utc"
                )
            except RecomputeError as error:
                errors.append(str(error))
                continue
            line_starts.append((label, started))
    finished: datetime | None = None
    try:
        finished = _parse_utc(
            reference.get("finished_utc"), label="reference.finished_utc"
        )
    except RecomputeError as error:
        errors.append(str(error))
    if finished is not None:
        for label, started in line_starts:
            if not finished < started:
                errors.append(
                    f"reference 完成时间 {finished.isoformat()} 不早于 {label} 开始时间 "
                    f"{started.isoformat()}"
                )
    return {
        "valid": not errors,
        "errors": errors,
        "reference_sha256": reference_sha256,
        "expected_reference_sha256": expected_reference_sha256,
        "reference_guardrail_status": reference_status,
        "final_guardrail_status": final_status,
        "reference_finished_utc": finished.isoformat() if finished else None,
        "line_started_utc": {label: started.isoformat() for label, started in line_starts},
    }


def audit_frozen_file(
    path: str | os.PathLike[str], expected_sha256: str
) -> dict[str, Any]:
    target = Path(path)
    if not target.is_file():
        raise RecomputeError(f"冻结文件不存在：{target}")
    actual = sha256_file(target)
    return {
        "valid": actual == expected_sha256,
        "path": str(target),
        "expected_sha256": expected_sha256,
        "actual_sha256": actual,
    }


def audit_registry_records(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """核对注册表镜像、重复 run 键 / run id / 身份与 replicate 标记。"""
    if isinstance(records, (str, bytes, bytearray)) or not isinstance(records, Sequence):
        raise RecomputeError("registry records 必须是序列")
    errors: list[str] = []
    by_run_key: dict[str, set[str]] = defaultdict(set)
    by_run_id: dict[str, set[str]] = defaultdict(set)
    by_identity: dict[str, set[str]] = defaultdict(set)
    mirrors: dict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
    replicate_records: list[str] = []
    primary_missing: list[str] = []
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            errors.append(f"记录 #{index} 不是对象")
            continue
        run_id = record.get("run_id")
        run_key = record.get("run_key")
        if not isinstance(run_id, str) or not run_id:
            errors.append(f"记录 #{index} run_id 非法：{run_id!r}")
            continue
        if not isinstance(run_key, str) or not run_key:
            errors.append(f"记录 #{index} run_key 非法：{run_key!r}")
            continue
        if record.get("primary") is not True:
            primary_missing.append(run_id)
        if record.get("replicate") is not False:
            replicate_records.append(f"{run_id}:{run_key}")
        elif record.get("replicate_of") is not None:
            errors.append(f"非 replicate 记录 {run_id} 带 replicate_of")
        by_run_key[run_key].add(run_id)
        by_run_id[run_id].add(run_key)
        identity = record.get("identity")
        if isinstance(identity, Mapping):
            fingerprint = json.dumps(
                identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
            by_identity[fingerprint].add(f"{run_id}:{run_key}")
        else:
            errors.append(f"记录 {run_id} 缺少 identity 对象")
        mirrors[(run_key, run_id)].append(record)

    for run_key, run_ids in sorted(by_run_key.items()):
        if len(run_ids) > 1:
            errors.append(f"同一 run_key 对应多个 run_id：{run_key}={sorted(run_ids)}")
    for run_id, run_keys in sorted(by_run_id.items()):
        if len(run_keys) > 1:
            errors.append(f"同一 run_id 对应多个 run_key：{run_id}={sorted(run_keys)}")
    for fingerprint, owners in sorted(by_identity.items()):
        if len(owners) > 1:
            errors.append(f"同一运行身份登记了多次：{sorted(owners)}")
    if replicate_records:
        errors.append(
            f"出现 replicate 标记（本轮未授权重复验证）：{sorted(replicate_records)}"
        )
    if primary_missing:
        errors.append(f"存在非 primary 的正式记录：{sorted(set(primary_missing))}")

    mirror_diff: list[str] = []
    compare_fields = (
        "status",
        "identity",
        "primary",
        "replicate",
        "replicate_of",
        "revision",
        "finished_utc",
        "updated_utc",
    )
    for (run_key, run_id), group in sorted(mirrors.items()):
        if len(group) <= 1:
            continue
        snapshots = [
            json.dumps(
                {field: record.get(field) for field in compare_fields},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            for record in group
        ]
        if len(set(snapshots)) > 1:
            mirror_diff.append(f"{run_id}:{run_key}")
    for item in mirror_diff:
        errors.append(f"镜像登记记录不一致：{item}")

    return {
        "valid": not errors,
        "errors": errors,
        "records": len(records),
        "unique_runs": len(mirrors),
        "unique_run_keys": len(by_run_key),
        "mirrored_runs": sorted(
            f"{run_id}:{run_key}"
            for (run_key, run_id), group in mirrors.items()
            if len(group) > 1
        ),
        "mirror_differences": mirror_diff,
        "replicate_records": sorted(set(replicate_records)),
    }


def scan_registry_records(root: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """递归扫描根（含归档 / 其他工作目录），收集全部 run-registry.json。"""
    base = Path(root)
    if not base.is_dir():
        raise RecomputeError(f"登记扫描根不存在或不是目录：{base}")
    records: list[dict[str, Any]] = []
    for path in sorted(base.rglob("run-registry.json")):
        payload = read_json(path)
        if not isinstance(payload, Mapping):
            raise RecomputeError(f"登记记录不是对象：{path}")
        record = dict(payload)
        record["_path"] = str(path)
        records.append(record)
    return records


def duplicate_file_digests(
    paths: Iterable[str | os.PathLike[str]],
) -> dict[str, list[str]]:
    buckets: dict[str, list[str]] = defaultdict(list)
    for path in paths:
        target = Path(path)
        if not target.is_file():
            raise RecomputeError(f"重复文件扫描目标不是文件：{target}")
        buckets[sha256_file(target)].append(str(target))
    return {
        digest: sorted(group)
        for digest, group in sorted(buckets.items())
        if len(group) > 1
    }


def duplicate_attempts(attempts: Sequence[Mapping[str, Any]]) -> list[str]:
    seen: set[tuple[str, str, int]] = set()
    duplicates: set[str] = set()
    for index, attempt in enumerate(attempts):
        if not isinstance(attempt, Mapping):
            raise RecomputeError(f"attempts[{index}] 必须是对象")
        run_name = attempt.get("run_name")
        key = attempt.get("execution_key")
        number = attempt.get("attempt")
        if (
            not isinstance(run_name, str)
            or not isinstance(key, str)
            or isinstance(number, bool)
            or not isinstance(number, int)
        ):
            raise RecomputeError(f"attempts[{index}] 缺少 run_name / execution_key / attempt")
        identity = (run_name, key, number)
        if identity in seen:
            duplicates.add(f"{run_name}:{key}:{number}")
        seen.add(identity)
    return sorted(duplicates)


def recompose_budget(
    per_group_seconds: Mapping[str, Any],
    group_counts: Mapping[str, Any],
    *,
    buckets: Mapping[str, Any],
    budget_seconds: float = 86_400.0,
) -> dict[str, Any]:
    """A/B/C 每局实测秒 × 局数 + 非游戏桶；直接与 86,400 秒比较。"""
    if not isinstance(per_group_seconds, Mapping) or set(per_group_seconds) != {
        "A",
        "B",
        "C",
    }:
        raise RecomputeError("per_group_seconds 必须恰好包含 A / B / C")
    if not isinstance(group_counts, Mapping) or set(group_counts) != {"A", "B", "C"}:
        raise RecomputeError("group_counts 必须恰好包含 A / B / C")
    if not isinstance(buckets, Mapping):
        raise RecomputeError("buckets 必须是映射")
    normalized_rates: dict[str, float] = {}
    normalized_counts: dict[str, int] = {}
    for group in ("A", "B", "C"):
        rate = _require_numeric(
            per_group_seconds[group], label=f"per_group_seconds[{group!r}]"
        )
        if rate < 0:
            raise RecomputeError(f"per_group_seconds[{group!r}] 不能为负")
        normalized_rates[group] = rate
        count = _require_nonnegative_int(
            group_counts[group], label=f"group_counts[{group!r}]"
        )
        normalized_counts[group] = count
    normalized_buckets: dict[str, float] = {}
    for name, value in buckets.items():
        bucket = _require_numeric(value, label=f"buckets[{name!r}]")
        if bucket < 0:
            raise RecomputeError(f"buckets[{name!r}] 不能为负")
        normalized_buckets[str(name)] = bucket
    budget = _require_numeric(budget_seconds, label="budget_seconds")
    if budget <= 0:
        raise RecomputeError("budget_seconds 必须为正")
    group_seconds = {
        group: normalized_counts[group] * normalized_rates[group]
        for group in ("A", "B", "C")
    }
    bucket_seconds = sum(normalized_buckets.values())
    total = sum(group_seconds.values()) + bucket_seconds
    return {
        "per_group_seconds": normalized_rates,
        "group_counts": normalized_counts,
        "group_seconds": group_seconds,
        "buckets": normalized_buckets,
        "bucket_seconds": bucket_seconds,
        "total_seconds": total,
        "budget_seconds": budget,
        "within_budget": total <= budget,
        "remaining_seconds": budget - total,
        "over_by_seconds": max(0.0, total - budget),
    }


def assert_disjoint_seed_batches(
    batches: Mapping[str, Iterable[int]],
) -> dict[str, Any]:
    """命名批两两互斥；批内重复与跨批相交都 fail-closed。"""
    if not isinstance(batches, Mapping) or not batches:
        raise RecomputeError("batches 必须是非空映射")
    owners: dict[int, str] = {}
    counts: dict[str, int] = {}
    overlaps: list[dict[str, Any]] = []
    for name, values in batches.items():
        if not isinstance(name, str) or not name:
            raise RecomputeError(f"批名必须是非空字符串：{name!r}")
        if isinstance(values, (str, bytes, bytearray)):
            raise RecomputeError(f"批 {name} 必须是种子序列")
        batch: list[int] = []
        for seed in values:
            if isinstance(seed, bool) or not isinstance(seed, int):
                raise RecomputeError(f"批 {name} 的种子必须是整数：{seed!r}")
            batch.append(seed)
        if len(set(batch)) != len(batch):
            raise RecomputeError(f"批 {name} 内部有重复种子")
        for seed in batch:
            if seed in owners:
                overlaps.append(
                    {"seed": seed, "left": owners[seed], "right": name}
                )
                raise RecomputeError(
                    f"种子批相交：{owners[seed]} / {name}：seed={seed}"
                )
            owners[seed] = name
        counts[name] = len(batch)
    return {"batches": counts, "overlaps": overlaps}


# ---------------------------------------------------------------------------
# 可见查询快照：字段边界与训练特征重编码
# ---------------------------------------------------------------------------


_REQUIRED_BODY_FIELDS = (
    "view",
    "legal_actions",
    "transform_actions",
    "designation_actions",
    "preactivations",
    "candidates",
    "candidate_sources",
    "candidate_material_signatures",
    "candidate_mask",
    "candidate_counts",
    "preactivation_skills",
    "activate_skill_candidates",
)
_REQUIRED_VIEW_FIELDS = (
    "players",
    "public_counts",
    "public_history",
    "self_card_use_counts",
    "processing",
    "processing_hidden_count",
)
_FORBIDDEN_BODY_KEYS = frozenset(
    {
        "seed",
        "game_seed",
        "card_id",
        "answers_seq",
        "processing_concealed",
        "teacher_action",
        "outcome",
        "winners",
    }
)


def _forbidden_keys(value: Any, *, path: str = "body") -> list[str]:
    found: list[str] = []
    if isinstance(value, Mapping):
        for key, child in value.items():
            if key in _FORBIDDEN_BODY_KEYS:
                found.append(f"{path}.{key}")
            found.extend(_forbidden_keys(child, path=f"{path}.{key}"))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(_forbidden_keys(child, path=f"{path}[{index}]"))
    return found


def audit_snapshot_schema(
    snapshots: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """抽查快照的 exclude 字段、公开视图字段与隐藏字段边界。"""
    if isinstance(snapshots, (str, bytes, bytearray)) or not isinstance(snapshots, Sequence):
        raise RecomputeError("snapshots 必须是序列")
    errors: list[str] = []
    for index, snapshot in enumerate(snapshots):
        if not isinstance(snapshot, Mapping):
            errors.append(f"snapshot[{index}] 不是对象")
            continue
        body = snapshot.get("body")
        if not isinstance(body, Mapping):
            errors.append(f"snapshot[{index}].body 不是对象")
            continue
        missing = [field for field in _REQUIRED_BODY_FIELDS if field not in body]
        if missing:
            errors.append(f"snapshot[{index}].body 缺字段：{missing}")
        view = body.get("view")
        if not isinstance(view, Mapping):
            errors.append(f"snapshot[{index}].body.view 不是对象")
        else:
            missing_view = [field for field in _REQUIRED_VIEW_FIELDS if field not in view]
            if missing_view:
                errors.append(f"snapshot[{index}].body.view 缺字段：{missing_view}")
            players = view.get("players")
            if not isinstance(players, list) or not players:
                errors.append(f"snapshot[{index}].body.view.players 必须是非空数组")
            else:
                for player_index, player in enumerate(players):
                    if not isinstance(player, Mapping) or "gender" not in player:
                        errors.append(
                            f"snapshot[{index}].body.view.players[{player_index}] 缺少 gender"
                        )
            hidden = view.get("processing_hidden_count")
            if isinstance(hidden, bool) or not isinstance(hidden, int) or hidden < 0:
                errors.append(
                    f"snapshot[{index}].body.view.processing_hidden_count 必须是非负整数"
                )
        for forbidden in _forbidden_keys(body):
            errors.append(f"snapshot[{index}] 泄漏禁止字段 {forbidden}")
    return {"valid": not errors, "errors": errors, "snapshots": len(snapshots)}


def _float32_bytes(values: Any, *, label: str) -> bytes:
    sequence = _numeric_sequence(values, label=label)
    try:
        return struct.pack(f"<{len(sequence)}f", *sequence)
    except (OverflowError, struct.error) as error:
        raise RecomputeError(f"{label} 不能编码为 float32：{error}") from error


def _default_state_encoder(snapshot: Mapping[str, Any]):
    from sgs_neural.features import encode_state_features

    return encode_state_features(snapshot)


def _default_action_encoder(snapshot: Mapping[str, Any]):
    from sgs_neural.features import snapshot_action_features

    return snapshot_action_features(snapshot)


def verify_feature_row(
    snapshot: Mapping[str, Any],
    teacher_index: int,
    *,
    state_bytes: bytes,
    action_bytes: Sequence[bytes],
    state_encoder: Any = None,
    action_encoder: Any = None,
) -> dict[str, Any]:
    """把一条可见快照重编码为 float32，与训练缓存中的同一行逐字节比较。"""
    errors: list[str] = []
    if not isinstance(snapshot, Mapping) or not isinstance(snapshot.get("body"), Mapping):
        raise RecomputeError("snapshot 必须是含 body 的对象")
    if not isinstance(state_bytes, bytes):
        raise RecomputeError("state_bytes 必须是 bytes")
    if not isinstance(action_bytes, Sequence) or isinstance(
        action_bytes, (str, bytes, bytearray)
    ):
        raise RecomputeError("action_bytes 必须是 bytes 序列")
    candidates = snapshot["body"].get("candidates")
    if not isinstance(candidates, list):
        raise RecomputeError("snapshot.body.candidates 必须是数组")
    candidate_count = len(candidates)
    if not candidate_count:
        raise RecomputeError("snapshot.body.candidates 不能为空")
    if isinstance(teacher_index, bool) or not isinstance(teacher_index, int):
        raise RecomputeError(f"teacher_index 必须是整数：{teacher_index!r}")
    if not 0 <= teacher_index < candidate_count:
        errors.append(
            f"teacher_index={teacher_index} 不在 [0,{candidate_count})"
        )
    if len(action_bytes) != candidate_count:
        errors.append(
            f"缓存动作行数 {len(action_bytes)} != 快照候选数 {candidate_count}"
        )
    if any(not isinstance(item, bytes) for item in action_bytes):
        errors.append("action_bytes 的每一项必须是 bytes")
    if state_encoder is None:
        state_encoder = _default_state_encoder
    if action_encoder is None:
        action_encoder = _default_action_encoder
    expected_state = _float32_bytes(
        state_encoder(snapshot), label="state_encoder(snapshot)"
    )
    expected_actions = action_encoder(snapshot)
    if isinstance(expected_actions, (str, bytes, bytearray)) or not isinstance(
        expected_actions, Sequence
    ):
        raise RecomputeError("action_encoder(snapshot) 必须返回行序列")
    if len(expected_actions) != candidate_count:
        errors.append(
            f"重编码动作行数 {len(expected_actions)} != 候选数 {candidate_count}"
        )
    state_match = expected_state == state_bytes
    if not state_match:
        errors.append(
            f"状态特征不一致：缓存 {len(state_bytes)} 字节 / 重编码 {len(expected_state)} 字节"
        )
    action_matches = 0
    for index, expected_row in enumerate(expected_actions):
        if index >= len(action_bytes):
            break
        expected = _float32_bytes(
            expected_row, label=f"action_encoder(snapshot)[{index}]"
        )
        if expected == action_bytes[index]:
            action_matches += 1
        else:
            errors.append(f"候选 {index} 的动作特征不一致")
    return {
        "valid": not errors,
        "errors": errors,
        "candidate_count": candidate_count,
        "state_match": state_match,
        "action_matches": action_matches,
        "action_count": len(action_bytes),
    }


_OPPONENT_MIX_TABLE = (
    (4_000, 0, 8, 0),
    (8_000, 2, 8, 1),
    (12_000, 3, 8, 2),
    (16_000, 4, 8, 3),
    (20_000, 4, 8, 4),
    (24_000, 4, 8, 5),
)
_SUBSTREAM_DOMAIN = "sgs/rng/v1"
_OPPONENT_MIX_PURPOSE = "opponent_mix"


def expected_opponent_mix(
    seed: int,
    game_index: int,
    learning_seat: int,
    available_snapshots: Sequence[str],
) -> dict[str, Any]:
    """独立实现的对手混合抽签：是否替换 → 非学习座位均匀 → 当前快照池均匀。

    与训练实现使用相同的冻结随机契约（seed 的 opponent_mix 子流、p 表），但代码独立；
    返回 replace / seat / snapshot / p / pool。用于核对训练逐局账本的 group / frozen_seat /
    frozen_snapshot，而不是再从落盘行反推。
    """
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < (1 << 64):
        raise RecomputeError(f"seed 必须落在 [0, 2**64)：{seed!r}")
    if (
        isinstance(game_index, bool)
        or not isinstance(game_index, int)
        or not 0 <= game_index < 24_000
    ):
        raise RecomputeError(f"game_index 必须落在 [0, 24000)：{game_index!r}")
    if learning_seat not in (0, 1, 2) or isinstance(learning_seat, bool):
        raise RecomputeError(f"learning_seat 必须是 0/1/2：{learning_seat!r}")
    available = tuple(str(item) for item in available_snapshots)
    selected_schedule = None
    for upper, numerator, denominator, pool_size in _OPPONENT_MIX_TABLE:
        if game_index < upper:
            selected_schedule = (numerator, denominator, pool_size)
            break
    if selected_schedule is None:
        raise RecomputeError("game_index 超出对手混合表")
    numerator, denominator, pool_size = selected_schedule
    if len(available) < pool_size:
        raise RecomputeError(
            f"game_index={game_index} 需要 {pool_size} 个快照，实得 {len(available)}"
        )
    pool = available[:pool_size]
    result: dict[str, Any] = {
        "replace": False,
        "seat": None,
        "snapshot": None,
        "p": numerator / denominator,
        "pool": pool,
    }
    if numerator == 0:
        return result
    material = f"{_SUBSTREAM_DOMAIN}:{seed}:{_OPPONENT_MIX_PURPOSE}".encode("utf-8")
    sub_seed = int.from_bytes(hashlib.sha256(material).digest()[:16], "big")
    rng = random.Random(sub_seed)

    def randbelow(bound: int) -> int:
        bits = (bound - 1).bit_length()
        if bits == 0:
            return 0
        while True:
            value = rng.getrandbits(bits)
            if value < bound:
                return value

    if randbelow(denominator) >= numerator:
        return result
    if not pool:
        raise RecomputeError("抽到替换但快照池为空")
    seats = tuple(seat for seat in range(3) if seat != learning_seat)
    seat = seats[randbelow(len(seats))]
    snapshot = pool[randbelow(len(pool))]
    return {
        "replace": True,
        "seat": seat,
        "snapshot": snapshot,
        "p": numerator / denominator,
        "pool": pool,
    }


def training_snapshot_pool(
    game_index: int,
    *,
    block_games: int = 1_000,
    snapshot_every_blocks: int = 4,
    max_snapshots: int = 5,
) -> tuple[str, ...]:
    """训练局序号 → 可用的本线冻结快照 id 前缀；4k 边界后才出现 S1。"""
    if isinstance(game_index, bool) or not isinstance(game_index, int) or game_index < 0:
        raise RecomputeError(f"game_index 必须是非负整数：{game_index!r}")
    blocks = _require_positive_int(block_games, label="block_games")
    every = _require_positive_int(snapshot_every_blocks, label="snapshot_every_blocks")
    maximum = _require_nonnegative_int(max_snapshots, label="max_snapshots")
    count = min((game_index // blocks) // every, maximum)
    return tuple(f"S{index}" for index in range(1, count + 1))


def audit_ppo_game_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    line: str,
    seeds: Sequence[int],
    block_games: int = 1_000,
    snapshot_every_blocks: int = 4,
    max_snapshots: int = 5,
) -> dict[str, Any]:
    """核对一条训练线的逐局账本：种子 / 座位 / B-C 分组 / 快照池边界。"""
    line_name = _require_nonempty_string(line, label="line")
    seed_values = list(seeds)
    if len(set(seed_values)) != len(seed_values):
        raise RecomputeError("seeds 内有重复")
    if isinstance(rows, (str, bytes, bytearray)) or not isinstance(rows, Sequence):
        raise RecomputeError("rows 必须是序列")
    errors: list[str] = []
    seen_indices: set[int] = set()
    group_counts: Counter[str] = Counter()
    snapshot_counts: Counter[str] = Counter()
    if len(rows) != len(seed_values):
        errors.append(f"行数 {len(rows)} != 种子数 {len(seed_values)}")
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            errors.append(f"rows[{index}] 不是对象")
            continue
        if row.get("line") != line_name:
            errors.append(f"rows[{index}].line={row.get('line')!r} != {line_name!r}")
        try:
            outcome_value(row.get("outcome"))
        except RecomputeError as error:
            errors.append(f"rows[{index}] {error}")
        game_index = row.get("game_index")
        if (
            isinstance(game_index, bool)
            or not isinstance(game_index, int)
            or game_index < 0
        ):
            errors.append(f"rows[{index}].game_index 非法：{game_index!r}")
            continue
        if game_index in seen_indices:
            errors.append(f"重复的 game_index：{game_index}")
            continue
        seen_indices.add(game_index)
        if game_index >= len(seed_values):
            errors.append(f"game_index={game_index} 超出种子数 {len(seed_values)}")
            continue
        if row.get("seed") != seed_values[game_index]:
            errors.append(
                f"game_index={game_index} 的 seed={row.get('seed')!r} != "
                f"{seed_values[game_index]!r}"
            )
        expected_seat = game_index % 3
        if row.get("learning_seat") != expected_seat:
            errors.append(
                f"game_index={game_index} 学习座位 {row.get('learning_seat')!r} "
                f"!= {expected_seat}"
            )
        group = row.get("group")
        if group not in ("B", "C"):
            errors.append(f"game_index={game_index} 的 group 非法：{group!r}")
            continue
        group_counts[str(group)] += 1
        frozen = row.get("frozen_snapshot")
        allowed = training_snapshot_pool(
            game_index,
            block_games=block_games,
            snapshot_every_blocks=snapshot_every_blocks,
            max_snapshots=max_snapshots,
        )
        frozen_seat = row.get("frozen_seat")
        if group == "B":
            if frozen is not None:
                errors.append(
                    f"group B 的 game_index={game_index} 不应带快照：{frozen!r}"
                )
            if frozen_seat is not None:
                errors.append(
                    f"group B 的 game_index={game_index} 不应冻结座位：{frozen_seat!r}"
                )
        else:
            if isinstance(frozen, str) and frozen in (
                "bc",
                "bc_plus",
                "v16",
                "ai-v16",
            ):
                errors.append(f"game_index={game_index} 快照池泄漏对照模型：{frozen!r}")
            elif not isinstance(frozen, str) or frozen not in allowed:
                errors.append(
                    f"group C 的 game_index={game_index} 使用了池外快照 "
                    f"{frozen!r}；允许={list(allowed)}"
                )
            else:
                snapshot_counts[frozen] += 1
            if (
                isinstance(frozen_seat, bool)
                or not isinstance(frozen_seat, int)
                or not 0 <= frozen_seat < 3
                or frozen_seat == expected_seat
            ):
                errors.append(
                    f"group C 的 game_index={game_index} frozen_seat 非法："
                    f"{frozen_seat!r}（learning={expected_seat}）"
                )
    missing = sorted(set(range(len(seed_values))) - seen_indices)
    if missing:
        errors.append(f"缺少 game_index：{missing[:8]}（共 {len(missing)} 个）")
    return {
        "valid": not errors,
        "errors": errors,
        "games": len(rows),
        "groups": {"B": int(group_counts["B"]), "C": int(group_counts["C"])},
        "snapshots": dict(sorted(snapshot_counts.items())),
    }


def recompute_development_score(
    checkpoint_rows: Sequence[Mapping[str, Any]],
    baseline_rows: Sequence[Mapping[str, Any]],
    *,
    checkpoint_arm: str,
    bc_arm: str = "bc",
) -> dict[str, Any]:
    """开发检查点相对 BC 的逐副配对差均值（选模 / 早停用）。"""
    arm = _require_nonempty_string(checkpoint_arm, label="checkpoint_arm")
    bc_name = _require_nonempty_string(bc_arm, label="bc_arm")
    if isinstance(checkpoint_rows, (str, bytes, bytearray)) or not isinstance(
        checkpoint_rows, Sequence
    ):
        raise RecomputeError("checkpoint_rows 必须是序列")
    if isinstance(baseline_rows, (str, bytes, bytearray)) or not isinstance(
        baseline_rows, Sequence
    ):
        raise RecomputeError("baseline_rows 必须是序列")
    baseline: dict[int, str] = {}
    for index, row in enumerate(baseline_rows):
        if not isinstance(row, Mapping):
            raise RecomputeError(f"baseline_rows[{index}] 必须是对象")
        if row.get("arm") != bc_name:
            continue
        seed = row.get("seed")
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise RecomputeError(f"baseline_rows[{index}].seed 必须是整数")
        if seed in baseline:
            raise RecomputeError(f"baseline 中重复的 seed：{seed}")
        outcome = row.get("outcome")
        outcome_value(outcome)
        baseline[seed] = str(outcome)
    checkpoint: dict[int, str] = {}
    for index, row in enumerate(checkpoint_rows):
        if not isinstance(row, Mapping):
            raise RecomputeError(f"checkpoint_rows[{index}] 必须是对象")
        if row.get("arm") != arm:
            raise RecomputeError(
                f"checkpoint_rows[{index}].arm={row.get('arm')!r} != {arm!r}"
            )
        seed = row.get("seed")
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise RecomputeError(f"checkpoint_rows[{index}].seed 必须是整数")
        if seed in checkpoint:
            raise RecomputeError(f"checkpoint 中重复的 seed：{seed}")
        outcome = row.get("outcome")
        outcome_value(outcome)
        checkpoint[seed] = str(outcome)
    if not checkpoint:
        raise RecomputeError("checkpoint_rows 不能为空")
    if set(checkpoint) != set(baseline):
        missing = sorted(set(baseline) - set(checkpoint))
        extra = sorted(set(checkpoint) - set(baseline))
        raise RecomputeError(
            f"开发检查点与 BC 基线不是同一批副：缺 {missing[:8]}，多 {extra[:8]}"
        )
    seeds = sorted(checkpoint)
    differences = [
        outcome_value(checkpoint[seed_value]) - outcome_value(baseline[seed_value])
        for seed_value in seeds
    ]
    return {
        "checkpoint_arm": arm,
        "n_deals": len(seeds),
        "mean_pp": sum(differences) / len(seeds) * 100.0,
        "baseline_arm": bc_name,
    }



def _read_npy(payload: bytes, *, label: str) -> tuple[tuple[int, ...], bytes]:
    magic = b"\x93NUMPY"
    if not payload.startswith(magic) or len(payload) < 10:
        raise RecomputeError(f"{label} 不是 .npy")
    major, minor = payload[6], payload[7]
    if major == 1:
        header_length = struct.unpack("<H", payload[8:10])[0]
        offset = 10
    elif major in (2, 3):
        if len(payload) < 12:
            raise RecomputeError(f"{label} 的 .npy 头部截断")
        header_length = struct.unpack("<I", payload[8:12])[0]
        offset = 12
    else:
        raise RecomputeError(f"{label} 的 .npy 版本不支持：{(major, minor)}")
    header_end = offset + header_length
    if header_end > len(payload):
        raise RecomputeError(f"{label} 的 .npy 头部长度越界")
    try:
        header = ast.literal_eval(payload[offset:header_end].decode("ascii"))
    except (SyntaxError, ValueError, UnicodeDecodeError) as error:
        raise RecomputeError(f"{label} 的 .npy 头部非法：{error}") from error
    if not isinstance(header, dict):
        raise RecomputeError(f"{label} 的 .npy 头部不是字典")
    if header.get("descr") not in ("<f8", "=f8"):
        raise RecomputeError(f"{label} 的 dtype 不是 float64：{header.get('descr')!r}")
    if header.get("fortran_order") is not False:
        raise RecomputeError(f"{label} 的 .npy 不是 C 连续")
    shape_value = header.get("shape")
    if not isinstance(shape_value, tuple) or any(
        isinstance(item, bool) or not isinstance(item, int) or item < 0
        for item in shape_value
    ):
        raise RecomputeError(f"{label} 的 shape 非法：{shape_value!r}")
    count = 1
    for size in shape_value:
        count *= size
    data = payload[header_end:]
    if len(data) != count * 8:
        raise RecomputeError(
            f"{label} 的数据长度 {len(data)} != {count * 8}"
        )
    return shape_value, data


def verify_model_directory(directory: str | os.PathLike[str]) -> dict[str, Any]:
    """独立从 arrays.npz + .npy 重算模型数组 hash；不 import NumPy。"""
    target = Path(directory)
    manifest_path = target / "manifest.json"
    arrays_path = target / "arrays.npz"
    if not manifest_path.is_file() or not arrays_path.is_file():
        raise RecomputeError(f"模型目录缺少 manifest.json / arrays.npz：{target}")
    manifest = read_json(manifest_path)
    if not isinstance(manifest, Mapping):
        raise RecomputeError("模型 manifest 不是对象")
    array_names = manifest.get("array_names")
    arrays = manifest.get("arrays")
    if not isinstance(array_names, list) or not isinstance(arrays, list):
        raise RecomputeError("模型 manifest 缺 array_names / arrays")
    by_name = {}
    for entry in arrays:
        if not isinstance(entry, Mapping) or not isinstance(entry.get("name"), str):
            raise RecomputeError("模型 manifest 的 arrays 项非法")
        by_name[entry["name"]] = entry
    errors: list[str] = []
    digest = hashlib.sha256()
    total_parameters = 0
    try:
        archive = zipfile.ZipFile(arrays_path)
    except (OSError, zipfile.BadZipFile) as error:
        raise RecomputeError(f"arrays.npz 读不到：{error}") from error
    with archive:
        names = set(archive.namelist())
        for name in array_names:
            if not isinstance(name, str):
                errors.append(f"array_names 含非字符串：{name!r}")
                continue
            entry = by_name.get(name)
            if entry is None:
                errors.append(f"manifest arrays 缺 {name}")
                continue
            filename = f"{name}.npy"
            if filename not in names:
                errors.append(f"arrays.npz 缺 {filename}")
                continue
            try:
                shape_value, data = _read_npy(
                    archive.read(filename), label=filename
                )
            except RecomputeError as error:
                errors.append(str(error))
                continue
            expected_shape = tuple(int(item) for item in entry.get("shape", []))
            if shape_value != expected_shape:
                errors.append(
                    f"{filename} shape {shape_value} != manifest {expected_shape}"
                )
                continue
            count = 1
            for size in shape_value:
                count *= size
            total_parameters += count
            digest.update(name.encode("utf-8"))
            digest.update(repr(tuple(shape_value)).encode("ascii"))
            digest.update(data)
        extra = sorted(names - {f"{name}.npy" for name in array_names if isinstance(name, str)})
        if extra:
            errors.append(f"arrays.npz 含未登记数组：{extra[:8]}")
    actual = digest.hexdigest()
    expected = manifest.get("weights_sha256")
    if not isinstance(expected, str) or actual != expected:
        errors.append(f"模型数组 hash 与 manifest 不符：{actual!r} != {expected!r}")
    for field in ("parameter_count", "parameter_count_expected"):
        if field in manifest and manifest[field] != total_parameters:
            errors.append(
                f"模型 {field}={manifest[field]!r} != 重算 {total_parameters}"
            )
    return {
        "valid": not errors,
        "errors": errors,
        "weights_sha256": actual,
        "expected_weights_sha256": expected,
        "parameter_count": total_parameters,
    }


def _read_exact(handle, start: int, length: int, *, label: str) -> bytes:
    handle.seek(start)
    payload = handle.read(length)
    if len(payload) != length:
        raise RecomputeError(
            f"{label} 读到 {len(payload)} 字节，期望 {length}"
        )
    return payload


def _read_int64_row(handle, index: int, *, label: str) -> int:
    return int.from_bytes(
        _read_exact(handle, index * 8, 8, label=label), "little", signed=True
    )


def verify_feature_cache_sample(
    collection_dir: str | os.PathLike[str],
    cache_dir: str | os.PathLike[str],
    split: str,
    *,
    sample_per_shard: int = 1,
    state_encoder: Any = None,
    action_encoder: Any = None,
) -> dict[str, Any]:
    """按分片各抽前 N 条决策，把可见快照重编码与 BC 训练缓存逐字节核对。

    这是独立抽查，不代替全量验证；报告会明确 sampled_decisions / cache_rows。
    """
    sample_count = _require_positive_int(sample_per_shard, label="sample_per_shard")
    collection_root = Path(collection_dir)
    cache_root = Path(cache_dir)
    collection_manifest = read_json(collection_root / "manifest.json")
    cache_manifest = read_json(cache_root / "manifest.json")
    errors: list[str] = []
    if cache_manifest.get("split") != split:
        errors.append(
            f"缓存 split={cache_manifest.get('split')!r} != {split!r}"
        )
    source = cache_manifest.get("source")
    if not isinstance(source, Mapping):
        raise RecomputeError("cache manifest 缺 source")
    collection_sha = sha256_file(collection_root / "manifest.json")
    if source.get("collection_manifest_sha256") != collection_sha:
        errors.append("cache manifest 的 collection_manifest_sha256 与实际文件不符")
    collection_shards = collection_manifest.get("splits", {}).get(split, {}).get("shards")
    cache_shards = source.get("shards")
    if not isinstance(collection_shards, list) or not isinstance(cache_shards, list):
        raise RecomputeError("collection / cache manifest 缺 shards 列表")
    if len(collection_shards) != len(cache_shards):
        errors.append(
            f"分片数不符：collection={len(collection_shards)} cache={len(cache_shards)}"
        )
    files = cache_manifest.get("files")
    feature = cache_manifest.get("feature")
    if not isinstance(files, Mapping) or not isinstance(feature, Mapping):
        raise RecomputeError("cache manifest 缺 files / feature")
    state_dim = _require_positive_int(
        feature.get("state_dim"), label="feature.state_dim"
    )
    action_dim = _require_positive_int(
        feature.get("action_dim"), label="feature.action_dim"
    )
    rows = _require_positive_int(cache_manifest.get("rows"), label="cache.rows")
    candidates = _require_positive_int(
        cache_manifest.get("candidates"), label="cache.candidates"
    )
    offsets_path = cache_root / files["offsets"]["path"]
    states_path = cache_root / files["states"]["path"]
    actions_path = cache_root / files["actions"]["path"]
    masks_path = cache_root / files["masks"]["path"]
    chosen_path = cache_root / files["chosen"]["path"]
    with offsets_path.open("rb") as offsets_handle:
        first_offset = _read_int64_row(offsets_handle, 0, label="offsets[0]")
        last_offset = _read_int64_row(
            offsets_handle, rows, label=f"offsets[{rows}]"
        )
    if first_offset != 0 or last_offset != candidates:
        errors.append(
            f"offsets 端点不符：{first_offset}..{last_offset} / candidates={candidates}"
        )
    cumulative_rows = 0
    sampled_shards = 0
    sampled_decisions = 0
    state_matches = 0
    action_matches = 0
    action_count = 0
    schema_errors: list[str] = []
    snapshot_schema = {"valid": True, "errors": [], "snapshots": 0}
    sample_rows: list[dict[str, Any]] = []
    with (
        offsets_path.open("rb") as offsets_handle,
        states_path.open("rb") as states_handle,
        actions_path.open("rb") as actions_handle,
        masks_path.open("rb") as masks_handle,
        chosen_path.open("rb") as chosen_handle,
    ):
        for shard_index, (collection_entry, cache_entry) in enumerate(
            zip(collection_shards, cache_shards, strict=True)
        ):
            if collection_entry.get("path") != cache_entry.get("path"):
                errors.append(
                    f"分片 {shard_index} 路径不符：{collection_entry.get('path')!r} "
                    f"!= {cache_entry.get('path')!r}"
                )
                continue
            if collection_entry.get("sha256") != cache_entry.get("sha256"):
                errors.append(f"分片 {shard_index} sha 与 collection manifest 不符")
            shard_rows = _require_nonnegative_int(
                collection_entry.get("decisions"),
                label=f"shards[{shard_index}].decisions",
            )
            shard_path = collection_root / str(collection_entry["path"])
            if not shard_path.is_file():
                errors.append(f"快照分片不存在：{shard_path}")
                cumulative_rows += shard_rows
                continue
            sampled_shards += 1
            local_decisions = 0
            with shard_path.open("r", encoding="utf-8") as handle:
                for line_number, line in enumerate(handle, start=1):
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line)
                    except ValueError as error:
                        errors.append(f"{shard_path}:{line_number} 非法 JSON：{error}")
                        break
                    if not isinstance(record, Mapping):
                        errors.append(f"{shard_path}:{line_number} 不是对象")
                        break
                    if record.get("kind") != "bc_decision":
                        continue
                    if local_decisions < sample_count:
                        absolute_row = cumulative_rows + local_decisions
                        if absolute_row >= rows:
                            errors.append(
                                f"decision 行 {absolute_row} 超出 cache rows={rows}"
                            )
                            local_decisions += 1
                            continue
                        try:
                            snapshot = record["snapshot"]
                            if not isinstance(snapshot, Mapping):
                                raise RecomputeError("decision 缺 snapshot 对象")
                            from sgs_neural.snapshot import load_snapshot  # local import, pure Python

                            loaded = load_snapshot(snapshot)
                            schema = audit_snapshot_schema([loaded])
                            snapshot_schema["snapshots"] += 1
                            if not schema["valid"]:
                                snapshot_schema["valid"] = False
                                snapshot_schema["errors"].extend(
                                    f"row {absolute_row}: {message}"
                                    for message in schema["errors"]
                                )
                            teacher = record.get("teacher")
                            if not isinstance(teacher, Mapping):
                                raise RecomputeError("decision 缺 teacher")
                            teacher_index = teacher.get("index")
                            if teacher.get("mapping_ok") is not True:
                                errors.append(f"row {absolute_row} teacher.mapping_ok 非 true")
                            offset_start = _read_int64_row(
                                offsets_handle, absolute_row, label="offsets[row]"
                            )
                            offset_end = _read_int64_row(
                                offsets_handle, absolute_row + 1, label="offsets[row+1]"
                            )
                            candidate_count = offset_end - offset_start
                            if candidate_count != len(loaded["body"]["candidates"]):
                                errors.append(
                                    f"row {absolute_row} 候选数 {candidate_count} != "
                                    f"{len(loaded['body']['candidates'])}"
                                )
                            state_bytes = _read_exact(
                                states_handle,
                                absolute_row * state_dim * 4,
                                state_dim * 4,
                                label=f"state row {absolute_row}",
                            )
                            action_blob = _read_exact(
                                actions_handle,
                                offset_start * action_dim * 4,
                                candidate_count * action_dim * 4,
                                label=f"action row {absolute_row}",
                            )
                            action_rows = [
                                action_blob[
                                    index * action_dim * 4 : (index + 1)
                                    * action_dim * 4
                                ]
                                for index in range(candidate_count)
                            ]
                            mask_blob = _read_exact(
                                masks_handle,
                                offset_start,
                                candidate_count,
                                label=f"mask row {absolute_row}",
                            )
                            if any(byte != 1 for byte in mask_blob):
                                errors.append(f"row {absolute_row} 的 mask 并非全 1")
                            chosen = _read_int64_row(
                                chosen_handle,
                                absolute_row,
                                label=f"chosen row {absolute_row}",
                            )
                            if chosen != teacher_index:
                                errors.append(
                                    f"row {absolute_row} chosen={chosen} != "
                                    f"teacher_index={teacher_index}"
                                )
                            result = verify_feature_row(
                                loaded,
                                int(teacher_index),
                                state_bytes=state_bytes,
                                action_bytes=action_rows,
                                state_encoder=state_encoder,
                                action_encoder=action_encoder,
                            )
                            if not result["valid"]:
                                errors.extend(
                                    f"row {absolute_row}: {message}"
                                    for message in result["errors"]
                                )
                            state_matches += int(result["state_match"])
                            action_matches += result["action_matches"]
                            action_count += result["action_count"]
                            sample_rows.append(
                                {
                                    "row": absolute_row,
                                    "shard": shard_index,
                                    "candidate_count": candidate_count,
                                    "teacher_index": teacher_index,
                                    "valid": result["valid"],
                                }
                            )
                        except (KeyError, TypeError, RecomputeError) as error:
                            errors.append(f"row {cumulative_rows + local_decisions}: {error}")
                    local_decisions += 1
                    if local_decisions >= sample_count:
                        break
            if local_decisions < shard_rows:
                # 只读了前 sample 条；分片计数仍按 manifest 前进。
                pass
            cumulative_rows += shard_rows
    if cumulative_rows != rows:
        errors.append(
            f"分片决策数合计 {cumulative_rows} != cache rows {rows}"
        )
    return {
        "valid": not errors and snapshot_schema["valid"],
        "split": split,
        "cache_rows": rows,
        "cache_candidates": candidates,
        "sampled_shards": sampled_shards,
        "sampled_decisions": len(sample_rows),
        "sample_per_shard": sample_count,
        "state_matches": state_matches,
        "action_matches": action_matches,
        "action_count": action_count,
        "snapshot_schema": snapshot_schema,
        "samples": sample_rows,
        "errors": errors,
        "note": (
            "按分片抽前 N 条决策的独立抽查；不声称全量 326,446 行已重编码。"
        ),
    }


def _canonical_sha256(payload: Any) -> str:
    text = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_environment(
    environment: Any, expected_sha256: Any, *, label: str, errors: list[str]
) -> str | None:
    if not isinstance(environment, Mapping):
        errors.append(f"{label}.environment 不是对象")
        return None
    actual = _canonical_sha256(environment)
    if actual != expected_sha256:
        errors.append(
            f"{label}.environment sha={actual} != 记录值 {expected_sha256}"
        )
    return actual


def audit_training_line(
    line: str,
    run_dir: str | os.PathLike[str],
    *,
    seed_batch: Any,
    expected_commit: str = EXPECTED_TICKET05_COMMIT,
    expected_bc_weights_sha256: str = EXPECTED_BC_WEIGHTS_SHA256,
    expected_bc_plus_weights_sha256: str = EXPECTED_BC_PLUS_WEIGHTS_SHA256,
    expected_aux_schedule_sha256: str = EXPECTED_AUX_SCHEDULE_SHA256,
) -> dict[str, Any]:
    """核对一条 PPO 线的 24 个块、逐局账本、快照池与冻结配置。"""
    line_name = _require_nonempty_string(line, label="line")
    target = Path(run_dir)
    manifest = read_json(target / "line-manifest.json")
    if not isinstance(manifest, Mapping):
        raise RecomputeError("line manifest 不是对象")
    errors: list[str] = []
    warnings: list[str] = []
    seeds = list(seed_batch.seeds)
    expected_sha = str(seed_batch.sha256)
    expected_batch = f"neural-{line_name}"

    def check(condition: bool, message: str) -> None:
        if not condition:
            errors.append(message)

    check(manifest.get("line") == line_name, f"line manifest line != {line_name}")
    check(manifest.get("batch") == expected_batch, f"batch != {expected_batch}")
    check(
        manifest.get("batch_seeds_sha256") == expected_sha,
        "batch_seeds_sha256 与派生种子批不符",
    )
    check(manifest.get("code_commit") == expected_commit, "line code_commit 不符")
    check(
        manifest.get("bc_weights_sha256") == expected_bc_weights_sha256,
        "line bc_weights_sha256 不符",
    )
    check(
        manifest.get("aux_schedule_sha256") == expected_aux_schedule_sha256,
        "aux_schedule_sha256 不符",
    )
    check(
        len(manifest.get("block_digests") or ()) == 24,
        "block_digests 不是 24 项",
    )
    check(not manifest.get("block_in_progress"), "line 仍有在途块")
    check(not manifest.get("pending_dev_checkpoint"), "line 仍有待评测开发检查点")
    check(manifest.get("completed_blocks") == 24, "line completed_blocks 不是 24")
    checkpoints = manifest.get("checkpoints")
    if not isinstance(checkpoints, Mapping):
        raise RecomputeError("line manifest 缺 checkpoints")
    expected_block_keys = {str(index) for index in range(24)}
    check(
        set(checkpoints) == expected_block_keys,
        f"checkpoints 键不是 24 个块：{sorted(set(checkpoints) ^ expected_block_keys)}",
    )
    snapshots = manifest.get("snapshots")
    snapshot_weights: dict[str, str] = {}
    snapshot_versions: dict[str, str] = {}
    snapshot_block_indexes: dict[str, int] = {}
    environment_objects: list[dict[str, Any]] = []
    all_rows: list[dict[str, Any]] = []
    block_group_counts: Counter[str] = Counter()
    block_digests: list[str] = []
    total_updates = 0
    total_aux_updates = 0
    total_learning_decisions = 0
    block_summaries: list[dict[str, Any]] = []
    for block_index in range(24):
        cp_entry = checkpoints.get(str(block_index))
        if not isinstance(cp_entry, Mapping):
            continue
        label = f"{line_name}/block-{block_index:04d}"
        block_dir = Path(str(cp_entry.get("block_dir", "")))
        report_path = block_dir / "block-report.json"
        if not report_path.is_file():
            errors.append(f"{label} 缺 block-report.json")
            continue
        report_hash = sha256_file(report_path)
        check(
            report_hash == cp_entry.get("block_report_sha256"),
            f"{label} block-report sha 与 line manifest 不符",
        )
        report = read_json(report_path)
        if not isinstance(report, Mapping):
            errors.append(f"{label} block-report 不是对象")
            continue
        check(report.get("line") == line_name, f"{label} block-report line 不符")
        check(report.get("block_index") == block_index, f"{label} block_index 不符")
        check(report.get("games") == 1_000, f"{label} games != 1000")
        check(
            report.get("completed_blocks") == block_index + 1,
            f"{label} completed_blocks 不符",
        )
        check(
            report.get("block_digest_sha256")
            == (manifest.get("block_digests") or [None] * 24)[block_index],
            f"{label} block_digest 与 manifest 链不符",
        )
        block_digests.append(str(report.get("block_digest_sha256")))
        game_ledger = report.get("game_ledger")
        if not isinstance(game_ledger, Mapping):
            errors.append(f"{label} 缺 game_ledger")
            continue
        games_path = Path(str(game_ledger.get("path", "")))
        if not games_path.is_absolute():
            games_path = block_dir / games_path
        if not games_path.is_file():
            errors.append(f"{label} 缺逐局账本：{games_path}")
            continue
        games_hash = sha256_file(games_path)
        check(
            games_hash == game_ledger.get("sha256"),
            f"{label} games.jsonl sha 与 block-report 不符",
        )
        rows = read_jsonl(games_path)
        check(len(rows) == 1_000, f"{label} 逐局行数 {len(rows)} != 1000")
        for row_index, row in enumerate(rows):
            if not isinstance(row, Mapping):
                errors.append(f"{label} 第 {row_index} 行不是对象")
                continue
            if row.get("policy_weights_sha256") != report.get("weights_before"):
                errors.append(
                    f"{label} 第 {row_index} 行学习策略权重不是块行为策略"
                )
                break
            if row.get("policy_version") != report.get("behavior_policy_version"):
                errors.append(
                    f"{label} 第 {row_index} 行 policy_version 不是块行为版本"
                )
                break
        check(
            game_ledger.get("count") == len(rows),
            f"{label} game_ledger count 不符",
        )
        group_counter = Counter(str(row.get("group")) for row in rows)
        block_group_counts.update(group_counter)
        expected_groups = {
            key: int(value) for key, value in sorted(group_counter.items())
        }
        check(
            report.get("game_groups") == expected_groups,
            f"{label} game_groups {report.get('game_groups')!r} != {expected_groups!r}",
        )
        learning_decisions = sum(
            int(row.get("learning_decisions", 0))
            for row in rows
            if isinstance(row, Mapping)
        )
        total_learning_decisions += learning_decisions
        check(
            report.get("rows") == learning_decisions,
            f"{label} rows {report.get('rows')} != 学习决策 {learning_decisions}",
        )
        update = report.get("update")
        if isinstance(update, Mapping):
            check(
                update.get("epochs") == EXPECTED_PPO_HYPERPARAMS["epochs_per_block"],
                f"{label} update.epochs 不符",
            )
            check(
                update.get("batch_size") == EXPECTED_PPO_HYPERPARAMS["batch_size"],
                f"{label} update.batch_size 不符",
            )
            expected_batches = (
                math.ceil(learning_decisions / EXPECTED_PPO_HYPERPARAMS["batch_size"])
                * EXPECTED_PPO_HYPERPARAMS["epochs_per_block"]
            )
            check(
                update.get("batches") == expected_batches,
                f"{label} batches {update.get('batches')} != {expected_batches}",
            )
            check(
                update.get("updates") == update.get("batches"),
                f"{label} updates != batches",
            )
            total_updates += int(update.get("updates", 0))
            total_aux_updates += int(update.get("aux_updates", 0))
            if block_index < 4:
                check(
                    int(update.get("aux_updates", 0)) > 0,
                    f"{label} 前 4 块应消耗辅助模仿批",
                )
            else:
                check(
                    int(update.get("aux_updates", 0)) == 0,
                    f"{label} 第 5 块起不应再辅助模仿",
                )
        else:
            errors.append(f"{label} block-report 缺 update")
        check(
            report.get("weights_after") == cp_entry.get("weights_sha256"),
            f"{label} weights_after 与 line manifest checkpoint 不符",
        )
        checkpoint_dir = Path(str(cp_entry.get("dir", "")))
        checkpoint_path = checkpoint_dir / "checkpoint.json"
        optimizer_path = checkpoint_dir / "optimizer.json"
        model_manifest_path = checkpoint_dir / "model" / "manifest.json"
        if not checkpoint_path.is_file():
            errors.append(f"{label} 缺 checkpoint.json")
        else:
            checkpoint = read_json(checkpoint_path)
            check(
                checkpoint.get("weights_sha256") == cp_entry.get("weights_sha256"),
                f"{label} checkpoint weights 不符",
            )
            check(
                checkpoint.get("optimizer_sha256") == cp_entry.get("optimizer_sha256"),
                f"{label} checkpoint optimizer 不符",
            )
            check(
                checkpoint.get("code_commit") == expected_commit,
                f"{label} checkpoint code_commit 不符",
            )
            environment = checkpoint.get("environment")
            digest = _check_environment(
                environment,
                manifest.get("environment_sha256"),
                label=f"{label}.checkpoint",
                errors=errors,
            )
            if digest and isinstance(environment, Mapping):
                if environment.get("line") != line_name:
                    errors.append(f"{label} checkpoint environment.line 不符")
                if environment.get("mode") != "ppo-train-line":
                    errors.append(f"{label} checkpoint environment.mode 不符")
                environment_objects.append(dict(environment))
            check(
                checkpoint.get("model_manifest_sha256") == (
                    sha256_file(model_manifest_path)
                    if model_manifest_path.is_file()
                    else None
                ),
                f"{label} model manifest sha 不符",
            )
        if optimizer_path.is_file():
            optimizer = read_json(optimizer_path)
            expected = EXPECTED_PPO_HYPERPARAMS
            check(optimizer.get("lr") == expected["lr"], f"{label} lr 不符")
            check(
                optimizer.get("weight_decay") == expected["weight_decay"],
                f"{label} weight_decay 不符",
            )
            check(
                tuple(optimizer.get("betas", ())) == expected["betas"],
                f"{label} betas 不符",
            )
            check(optimizer.get("eps") == expected["eps"], f"{label} eps 不符")
            check(
                optimizer.get("max_grad_norm") == expected["max_grad_norm"],
                f"{label} max_grad_norm 不符",
            )
        else:
            errors.append(f"{label} 缺 optimizer.json")
        if model_manifest_path.is_file():
            model_manifest = read_json(model_manifest_path)
            check(
                model_manifest.get("weights_sha256") == cp_entry.get("weights_sha256"),
                f"{label} model manifest weights 不符",
            )
            check(
                model_manifest.get("code_commit") == expected_commit,
                f"{label} model manifest code_commit 不符",
            )
        else:
            errors.append(f"{label} 缺 model/manifest.json")
        all_rows.extend(rows)
        block_summaries.append(
            {
                "block_index": block_index,
                "games": len(rows),
                "groups": expected_groups,
                "rows": learning_decisions,
                "updates": int(update.get("updates", 0)) if isinstance(update, Mapping) else 0,
                "block_digest_sha256": report.get("block_digest_sha256"),
                "block_report_sha256": report_hash,
                "weights_after": report.get("weights_after"),
            }
        )
    audit = audit_ppo_game_rows(all_rows, line=line_name, seeds=seeds)
    errors.extend(audit["errors"])
    if not isinstance(snapshots, Mapping) or set(snapshots) != {
        "S1",
        "S2",
        "S3",
        "S4",
        "S5",
    }:
        errors.append("snapshots 不是恰好 S1..S5")
    else:
        for snap_index, (name, entry) in enumerate(sorted(snapshots.items())):
            if not isinstance(entry, Mapping):
                errors.append(f"snapshot {name} 不是对象")
                continue
            expected_block = EXPECTED_SNAPSHOT_INDEXES[snap_index]
            check(
                entry.get("block_index") == expected_block,
                f"snapshot {name} block_index {entry.get('block_index')} != {expected_block}",
            )
            weights = entry.get("sha256")
            snapshot_weights[name] = str(weights)
            snapshot_versions[name] = str(entry.get("policy_version"))
            if isinstance(entry.get("block_index"), int):
                snapshot_block_indexes[name] = int(entry["block_index"])
            check(
                weights not in (expected_bc_weights_sha256, expected_bc_plus_weights_sha256),
                f"snapshot {name} 与 BC / BC+ 权重相同",
            )
            check(
                weights == checkpoints.get(str(expected_block), {}).get("weights_sha256"),
                f"snapshot {name} 权重不等于 S{snap_index + 1} 边界检查点",
            )
            snapshot_dir = Path(str(entry.get("dir", "")))
            if snapshot_dir.is_dir():
                verified = verify_model_directory(snapshot_dir)
                if not verified["valid"]:
                    errors.extend(
                        f"snapshot {name}: {message}"
                        for message in verified["errors"]
                    )
            else:
                errors.append(f"snapshot {name} 模型目录不存在：{snapshot_dir}")
        if len(set(snapshot_weights.values())) != len(snapshot_weights):
            errors.append("S1..S5 快照权重不互异")
    ordered_snapshots = tuple(
        name
        for name, _entry in sorted(
            snapshots.items(),
            key=lambda item: int(item[1].get("block_index", -1))
            if isinstance(item[1], Mapping)
            else -1,
        )
    ) if isinstance(snapshots, Mapping) else ()
    for index, row in enumerate(all_rows):
        game_index = row.get("game_index")
        expected_mix = None
        if isinstance(game_index, int) and not isinstance(game_index, bool):
            block_index = game_index // 1_000
            available = tuple(
                name
                for name in ordered_snapshots
                if snapshot_block_indexes.get(name, 999) < block_index
            )
            try:
                expected_mix = expected_opponent_mix(
                    int(row.get("seed")),
                    int(game_index),
                    int(row.get("learning_seat")),
                    available,
                )
            except (RecomputeError, TypeError, ValueError) as error:
                errors.append(f"row {index} 对手混合无法复算：{error}")
        if row.get("group") == "C":
            snapshot_name = row.get("frozen_snapshot")
            if snapshot_name not in snapshot_weights:
                errors.append(f"row {index} group C 缺合法 frozen_snapshot")
                continue
            if row.get("frozen_weights_sha256") != snapshot_weights[snapshot_name]:
                errors.append(f"row {index} frozen_weights_sha256 与 {snapshot_name} 不符")
            if row.get("frozen_policy_version") != snapshot_versions[snapshot_name]:
                errors.append(f"row {index} frozen_policy_version 与 {snapshot_name} 不符")
        elif row.get("group") == "B":
            if row.get("frozen_snapshot") is not None:
                errors.append(f"row {index} group B 意外绑定冻结快照")
        if expected_mix is not None:
            if expected_mix["replace"]:
                if row.get("group") != "C":
                    errors.append(f"row {index} 应替换对手却标为 group B")
                if row.get("frozen_seat") != expected_mix["seat"]:
                    errors.append(
                        f"row {index} frozen_seat={row.get('frozen_seat')} "
                        f"!= 复算 {expected_mix['seat']}"
                    )
                if row.get("frozen_snapshot") != expected_mix["snapshot"]:
                    errors.append(
                        f"row {index} frozen_snapshot={row.get('frozen_snapshot')!r} "
                        f"!= 复算 {expected_mix['snapshot']!r}"
                    )
            else:
                if row.get("group") != "B":
                    errors.append(f"row {index} 不应替换对手却标为 group C")
                if row.get("frozen_seat") is not None or row.get("frozen_snapshot") is not None:
                    errors.append(f"row {index} group B 不应带冻结座位 / 快照")
    if len(all_rows) != 24_000:
        errors.append(f"逐局账本总行数 {len(all_rows)} != 24,000")
    if len(set(int(row.get("seed", -1)) for row in all_rows)) != 24_000:
        errors.append("训练逐局账本的种子不唯一")
    return {
        "line": line_name,
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "status": manifest.get("status"),
        "status_detail": manifest.get("status_detail"),
        "completed_blocks": manifest.get("completed_blocks"),
        "best_checkpoint": manifest.get("best_checkpoint"),
        "dev_history": manifest.get("dev_history"),
        "environment_sha256": manifest.get("environment_sha256"),
        "environment": environment_objects[0] if environment_objects else None,
        "groups": {
            "B": int(block_group_counts["B"]),
            "C": int(block_group_counts["C"]),
        },
        "snapshots": {
            name: {
                "block_index": snapshots[name].get("block_index"),
                "weights_sha256": snapshot_weights.get(name),
                "policy_version": snapshot_versions.get(name),
            }
            for name in sorted(snapshots)
            if isinstance(snapshots.get(name), Mapping)
        },
        "games": len(all_rows),
        "learning_decisions": total_learning_decisions,
        "updates": total_updates,
        "aux_updates": total_aux_updates,
        "block_digests": block_digests,
        "block_summaries": block_summaries,
        "snapshot_pool_audit": audit,
    }


def audit_development_selection(
    line: str,
    manifest: Mapping[str, Any],
    *,
    baseline_rows: Sequence[Mapping[str, Any]],
    dev_seeds: Sequence[int],
    final_report: Mapping[str, Any],
    direct_report: Mapping[str, Any],
    expected_commit: str = EXPECTED_TICKET05_COMMIT,
    expected_dev_seed_sha256: str = EXPECTED_SEED_BATCH_SHA256["neural-dev-1"],
) -> dict[str, Any]:
    """用开发集原始逐副结果复算六检查点、选模与早停，并核对最终选中的权重。"""
    errors: list[str] = []
    dev_results = manifest.get("dev_results")
    if not isinstance(dev_results, Mapping):
        raise RecomputeError("line manifest 缺 dev_results")
    expected_keys = [str(value // 1_000) for value in EXPECTED_DEV_CHECKPOINT_GAMES]
    if set(dev_results) != set(expected_keys):
        errors.append(
            f"dev_results 键 {sorted(dev_results)} != {sorted(expected_keys)}"
        )
    history: list[float] = []
    details: list[dict[str, Any]] = []
    seed_set = {int(value) for value in dev_seeds}
    for checkpoint in EXPECTED_DEV_CHECKPOINT_GAMES:
        key = str(checkpoint // 1_000)
        entry = dev_results.get(key)
        if not isinstance(entry, Mapping):
            errors.append(f"缺 dev_results[{key}]")
            continue
        arm = entry.get("checkpoint_arm")
        dev_report = entry.get("dev_report")
        if not isinstance(arm, str) or not isinstance(dev_report, Mapping):
            errors.append(f"dev_results[{key}] 缺 checkpoint_arm / dev_report")
            continue
        games_file = dev_report.get("games_file")
        games_path = None
        if isinstance(games_file, Mapping):
            games_path = Path(str(games_file.get("path", "")))
        if games_path is None or not games_path.is_file():
            errors.append(f"dev_results[{key}] 缺 games.jsonl")
            continue
        rows = read_jsonl(games_path)
        if len(rows) != 512:
            errors.append(f"dev_results[{key}] games 行数 {len(rows)} != 512")
        if {int(row.get("seed", -1)) for row in rows} != seed_set:
            errors.append(f"dev_results[{key}] 的 seeds 不等于 neural-dev-1")
        if dev_report.get("batch_seeds_sha256") != expected_dev_seed_sha256:
            errors.append(f"dev_results[{key}] batch_seeds_sha256 不符")
        if dev_report.get("code_commit") != expected_commit:
            errors.append(f"dev_results[{key}] code_commit 不符")
        if dev_report.get("status") != "complete":
            errors.append(f"dev_results[{key}] status 非 complete")
        score = recompute_development_score(
            rows, baseline_rows, checkpoint_arm=arm
        )
        if abs(float(entry.get("mean_pp")) - score["mean_pp"]) > 1e-9:
            errors.append(
                f"dev_results[{key}] mean_pp={entry.get('mean_pp')} "
                f"!= 复算 {score['mean_pp']}"
            )
        summary = dev_report.get("summary")
        if isinstance(summary, Mapping):
            comparisons = summary.get("comparisons")
            if isinstance(comparisons, Mapping):
                reported = comparisons.get(f"{arm}_minus_bc")
                if isinstance(reported, Mapping) and (
                    abs(float(reported.get("mean_pp")) - score["mean_pp"]) > 1e-9
                ):
                    errors.append(f"dev_results[{key}] 报告 comparison mean_pp 不符")
        checkpoint_block = checkpoint // 1_000 - 1
        cp_entry = manifest.get("checkpoints", {}).get(str(checkpoint_block))
        if not isinstance(cp_entry, Mapping):
            errors.append(f"dev_results[{key}] 对应 checkpoint 缺失")
        else:
            binding = entry.get("_binding")
            if isinstance(binding, Mapping):
                if binding.get("checkpoint_weights_sha256") != cp_entry.get("weights_sha256"):
                    errors.append(f"dev_results[{key}] binding weights 不符")
                if binding.get("line") != line:
                    errors.append(f"dev_results[{key}] binding line 不符")
            models = dev_report.get("models")
            if isinstance(models, Mapping):
                model_entry = models.get(arm)
                if not isinstance(model_entry, Mapping) or (
                    model_entry.get("sha256") != cp_entry.get("weights_sha256")
                ):
                    errors.append(f"dev_results[{key}] model sha 与 checkpoint 不符")
        history.append(score["mean_pp"])
        details.append(
            {
                "completed_blocks": checkpoint // 1_000,
                "checkpoint": checkpoint // 1_000,
                "checkpoint_games": checkpoint,
                "arm": arm,
                "mean_pp": score["mean_pp"],
                "baseline_arm": "bc",
                "games": len(rows),
                "games_path": str(games_path),
            }
        )
    early = early_stop_decision(history) if history else None
    best_index = int(early["best_index"]) if early else None
    best_checkpoint = (
        EXPECTED_DEV_CHECKPOINT_GAMES[best_index] // 1_000
        if best_index is not None
        else None
    )
    expected_status = (
        "early_stopped" if (early and early["stop"]) else "completed"
    )
    if manifest.get("status") != expected_status:
        errors.append(
            f"line status={manifest.get('status')!r} != 复算 {expected_status!r}"
        )
    if best_checkpoint is not None:
        if manifest.get("best_checkpoint") != best_checkpoint:
            errors.append(
                f"line best_checkpoint={manifest.get('best_checkpoint')} "
                f"!= 复算 {best_checkpoint}"
            )
        reported_history = manifest.get("dev_history")
        if reported_history != [
            {"checkpoint": item["checkpoint"], "mean_pp": item["mean_pp"]}
            for item in details
        ]:
            errors.append("line dev_history 与复算检查点均值不符")
    selected_entry = None
    if best_checkpoint is not None:
        block_index = best_checkpoint - 1
        selected_entry = manifest.get("checkpoints", {}).get(str(block_index))
    selected_sha = (
        selected_entry.get("weights_sha256") if isinstance(selected_entry, Mapping) else None
    )
    selected_dir = (
        str(Path(str(selected_entry.get("dir"))) / "model")
        if isinstance(selected_entry, Mapping)
        else None
    )
    for label, report in (("final", final_report), ("direct", direct_report)):
        models = report.get("models") if isinstance(report, Mapping) else None
        if not isinstance(models, Mapping) or line not in models:
            errors.append(f"{label} report 缺 {line} 模型")
            continue
        model = models.get(line)
        if not isinstance(model, Mapping):
            errors.append(f"{label} report 的 {line} 模型不是对象")
            continue
        if model.get("sha256") != selected_sha:
            errors.append(f"{label} report 的 {line} 权重不等于开发最佳")
        if str(model.get("dir")) != selected_dir:
            errors.append(f"{label} report 的 {line} 模型目录不等于开发最佳")
    return {
        "valid": not errors,
        "errors": errors,
        "line": line,
        "checkpoints": details,
        "history_pp": history,
        "early_stop": early,
        "best_checkpoint": best_checkpoint,
        "best_checkpoint_weights_sha256": selected_sha,
        "best_checkpoint_dir": selected_dir,
    }


def _value_metric_core(entry: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(entry, Mapping):
        return {}
    fields = (
        "available",
        "bins",
        "n",
        "brier",
        "brier_score",
        "ece",
        "mean_prediction",
        "mean_label",
        "rows_with_value_stats",
        "rows_without_value_stats",
    )
    return {field: entry.get(field) for field in fields if field in entry}


def _value_diag_projection(report: Mapping[str, Any]) -> dict[str, Any]:
    def arm_entry(entry: Any) -> dict[str, Any]:
        if not isinstance(entry, Mapping):
            return {}
        return {
            "overall": _value_metric_core(entry.get("overall")),
            "by_role": {
                name: _value_metric_core(item)
                for name, item in (entry.get("by_role") or {}).items()
            },
            "by_position": {
                name: _value_metric_core(item)
                for name, item in (entry.get("by_position") or {}).items()
            },
        }

    return {
        "available": report.get("available"),
        "overall": _value_metric_core(report.get("overall")),
        "by_role": {
            name: _value_metric_core(entry)
            for name, entry in (report.get("by_role") or {}).items()
        },
        "by_position": {
            name: _value_metric_core(entry)
            for name, entry in (report.get("by_position") or {}).items()
        },
        "by_arm_role": {
            arm: arm_entry(entry)
            for arm, entry in (report.get("by_arm_role") or {}).items()
            if isinstance(entry, Mapping)
        },
    }


def _compare_value_diagnostics(
    recomputed: Mapping[str, Any], reported: Mapping[str, Any]
) -> list[str]:
    return compare_mappings(
        _value_diag_projection(recomputed), _value_diag_projection(reported)
    )


# ---------------------------------------------------------------------------
# 票 05 产物复核（独立读盘 / 不写原始目录）
# ---------------------------------------------------------------------------


def audit_hyperparameters(
    reported: Mapping[str, Any],
    expected: Mapping[str, Any],
    *,
    label: str,
) -> dict[str, Any]:
    if not isinstance(reported, Mapping):
        raise RecomputeError(f"{label} 超参数不是对象")
    mismatches = compare_mappings(
        {key: reported.get(key) for key in expected}, dict(expected)
    )
    return {"valid": not mismatches, "errors": [f"{label}: {item}" for item in mismatches]}


_LINE_RUNS = {"ppo-1": "neural-ppo-1", "ppo-2": "neural-ppo-2"}


def _add_evidence(evidence: dict[str, Any], label: str, path: Path) -> None:
    if not path.is_file():
        raise RecomputeError(f"证据文件不存在：{path}")
    evidence[label] = {
        "path": str(path),
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def build_recompute_report(
    root: str | os.PathLike[str],
    *,
    repo_root: str | os.PathLike[str] | None = None,
    resamples: int = PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = PAIRED_BOOTSTRAP_SEED,
    feature_cache_sample_per_shard: int = 4,
    stop_a_file: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """只读重算票 05 的四臂 / 参照 / 账本 / 冻结证据，输出可复查报告。"""
    base = Path(root)
    repo = Path(repo_root) if repo_root is not None else REPO_ROOT
    runs = base / "runs"
    ledger_root = base / "ledger"
    registry_root = base / "registry"
    bc_run = runs / "neural-bc-1-attempt-0003"
    final_dir = runs / "neural-final-eval"
    direct_dir = runs / "neural-direct-eval"
    dev_baseline_dir = runs / "neural-dev-baseline"
    short_dir = runs / "neural-short-1-remainder"
    evidence: dict[str, Any] = {}
    blocking: list[str] = []
    warnings: list[str] = []
    limitations: list[str] = []

    def add_mismatches(label: str, mismatches: Sequence[str]) -> None:
        for mismatch in mismatches:
            blocking.append(f"{label}: {mismatch}")

    # --- 读取（只读） ------------------------------------------------------
    reference_path = bc_run / "reference" / "results.json"
    quality_baseline_path = bc_run / "quality" / "baseline.json"
    final_report_path = final_dir / "report.json"
    final_games_path = final_dir / "games.jsonl"
    direct_report_path = direct_dir / "report.json"
    direct_games_path = direct_dir / "games.jsonl"
    line_manifest_paths = {
        line: runs / name / "line-manifest.json"
        for line, name in _LINE_RUNS.items()
    }
    line_dirs = {line: runs / name for line, name in _LINE_RUNS.items()}
    final_report = read_json(final_report_path)
    direct_report = read_json(direct_report_path)
    reference = read_json(reference_path)
    quality_baseline = read_json(quality_baseline_path)
    final_rows = read_jsonl(final_games_path)
    direct_rows = read_jsonl(direct_games_path)
    line_manifests = {
        line: read_json(path) for line, path in line_manifest_paths.items()
    }
    baseline_report_path = dev_baseline_dir / "report.json"
    baseline_games_path = dev_baseline_dir / "games.jsonl"
    baseline_report = read_json(baseline_report_path)
    baseline_rows = read_jsonl(baseline_games_path)
    short_report = read_json(short_dir / "short-test" / "report.json")
    collection_manifest_path = bc_run / "collection" / "manifest.json"
    collection_manifest = read_json(collection_manifest_path)
    cache_manifests = {
        split: read_json(bc_run / "cache" / split / "manifest.json")
        for split in ("train", "val")
    }
    aux_schedule = read_json(bc_run / "bc-plus" / "schedule.json")
    aux_schedule_path = bc_run / "bc-plus" / "schedule.json"
    stop_b_path = runs / "ticket05-stop-b" / "stop-b.json"
    stop_b = read_json(stop_b_path) if stop_b_path.is_file() else None
    budget_path = repo / ".scratch" / "ai-neural-pilot" / "ticket04-short" / "budget.json"
    budget = read_json(budget_path) if budget_path.is_file() else None
    run_order_path = repo / ".scratch" / "ai-neural-pilot" / "formal-run-order.md"
    early_path = (
        repo
        / ".scratch"
        / "ai-neural-pilot"
        / "ticket04-short"
        / "ticket02-early-64.json"
    )
    early = read_json(early_path) if early_path.is_file() else None
    early_source_path = repo / ".scratch/ai-neural-pilot/ticket02-early/report.json"
    for label, path in (
        ("reference_results", reference_path),
        ("quality_baseline", quality_baseline_path),
        ("quality_metrics", bc_run / "quality" / "metrics.json"),
        ("final_report", final_report_path),
        ("final_games", final_games_path),
        ("direct_report", direct_report_path),
        ("direct_games", direct_games_path),
        ("dev_baseline_report", baseline_report_path),
        ("dev_baseline_games", baseline_games_path),
        ("short_test_report", short_dir / "short-test" / "report.json"),
        ("collection_manifest", collection_manifest_path),
        ("train_cache_manifest", bc_run / "cache" / "train" / "manifest.json"),
        ("val_cache_manifest", bc_run / "cache" / "val" / "manifest.json"),
        ("bc_aux_schedule", aux_schedule_path),
        ("bc_model_manifest", bc_run / "bc" / "model" / "manifest.json"),
        ("bc_plus_model_manifest", bc_run / "bc-plus" / "model" / "manifest.json"),
        ("bc_training", bc_run / "bc" / "training.json"),
        ("bc_plus_training", bc_run / "bc-plus" / "training.json"),
    ):
        _add_evidence(evidence, label, path)
    for line, path in line_manifest_paths.items():
        _add_evidence(evidence, f"{line}_line_manifest", path)
    if run_order_path.is_file():
        _add_evidence(evidence, "formal_run_order", run_order_path)
    if early_path.is_file():
        _add_evidence(evidence, "ticket02_early_64", early_path)
    if early_source_path.is_file():
        _add_evidence(evidence, "ticket02_early_source", early_source_path)
    if budget_path.is_file():
        _add_evidence(evidence, "ticket04_budget", budget_path)
    if stop_b_path.is_file():
        _add_evidence(evidence, "ticket05_stop_b", stop_b_path)

    for label, expected in (
        ("bc_model_manifest", EXPECTED_BC_MODEL_MANIFEST_SHA256),
        ("bc_plus_model_manifest", EXPECTED_BC_PLUS_MODEL_MANIFEST_SHA256),
        ("quality_baseline", EXPECTED_QUALITY_BASELINE_SHA256),
        ("bc_aux_schedule", EXPECTED_AUX_SCHEDULE_SHA256),
    ):
        if evidence.get(label, {}).get("sha256") != expected:
            blocking.append(f"{label} sha 与冻结值不符")
    if evidence.get("formal_run_order", {}).get("sha256") != EXPECTED_RUN_ORDER_SHA256:
        blocking.append("formal-run-order sha 与冻结值不符")

    from sgs_neural import seeds as seed_module

    # --- 种子批 / 参照成员 / 短测隔离 -------------------------------------
    seed_errors: list[str] = []
    batch_records: dict[str, Any] = {}
    for name in seed_module.NEURAL_BATCH_ORDER:
        batch = seed_module.derive_neural_batch(name)
        expected_batch_sha = EXPECTED_SEED_BATCH_SHA256.get(name)
        batch_records[name] = {
            "deals": batch.deals,
            "sha256": batch.sha256,
            "batch_order": batch.batch_order,
            "expected_sha256": expected_batch_sha,
        }
        if batch.deals != seed_module.NEURAL_BATCHES[name]:
            seed_errors.append(f"{name} deals {batch.deals} != 登记值")
        if batch.sha256 != expected_batch_sha:
            seed_errors.append(f"{name} sha {batch.sha256} != 冻结值")
        if seed_module.NEURAL_BATCH_SHA256.get(name) != expected_batch_sha:
            seed_errors.append(f"{name} 登记表 sha != 冻结值")
    try:
        disjoint = assert_disjoint_seed_batches(
            {name: batch.seeds for name, batch in (
                (n, seed_module.derive_neural_batch(n))
                for n in seed_module.NEURAL_BATCH_ORDER
            )}
        )
    except RecomputeError as error:
        disjoint = {"batches": {}, "overlaps": []}
        seed_errors.append(str(error))
    quality = seed_module.bc_split()
    quality_seeds = set(quality["quality"])
    early_cohort = seed_module.short_early_cohort()
    remaining_short = tuple(seed_module.short_remaining_seeds())
    remaining_sha = _canonical_sha256(list(remaining_short))
    short_evidence = {
        "early_groups": {name: len(values) for name, values in early_cohort.items()},
        "remaining_deals": len(remaining_short),
        "remaining_sha256": remaining_sha,
        "expected_remaining_sha256": EXPECTED_SHORT_REMAINING_SHA256,
    }
    if remaining_sha != EXPECTED_SHORT_REMAINING_SHA256:
        seed_errors.append("448 短测种子 sha 与冻结值不符")
    if len(remaining_short) != 448:
        seed_errors.append("余下短测不是 448 副")
    if sum(len(values) for values in early_cohort.values()) != 64:
        seed_errors.append("票 02 早测不是 64 副")
    early_flat = [value for values in early_cohort.values() for value in values]
    try:
        assert_disjoint_seed_batches(
            {"early": early_flat, "remaining": list(remaining_short)}
        )
    except RecomputeError as error:
        seed_errors.append(str(error))
    if early is not None:
        if early.get("games") != 64 or early.get("groups") != {
            "A": 24,
            "B": 24,
            "C": 16,
        }:
            seed_errors.append("ticket02-early-64.json 的局数 / 分组不符")
        if early.get("source_sha256") != (
            evidence.get("ticket02_early_source", {}).get("sha256")
        ):
            seed_errors.append("票 02 早测来源 sha 不符")
    else:
        seed_errors.append("缺 ticket02-early-64.json")
    collection_splits = collection_manifest.get("splits", {})
    for split_name, expected_seeds in quality.items():
        split = collection_splits.get(split_name)
        if not isinstance(split, Mapping):
            seed_errors.append(f"collection manifest 缺 split {split_name}")
            continue
        if set(split.get("seeds", ())) != set(expected_seeds):
            seed_errors.append(f"collection split {split_name} seeds 与冻结切分不符")
    reference_rows_seeds = {
        int(row.get("game_seed")) for row in reference.get("rows", [])
    }
    if reference_rows_seeds != quality_seeds:
        seed_errors.append("参考批 rows 的 game_seed 不是 quality 子集")
    baseline_deals = quality_baseline.get("deals", [])
    baseline_deal_seeds = {int(deal.get("game_seed")) for deal in baseline_deals}
    if baseline_deal_seeds != quality_seeds:
        seed_errors.append("quality/baseline.json 的 game_seed 不是 quality 子集")
    baseline_by_seed = {
        int(deal.get("game_seed")): str(deal.get("v16")) for deal in baseline_deals
    }
    for row in reference.get("rows", []):
        reference_seed = row.get("game_seed")
        if baseline_by_seed.get(int(reference_seed)) != row.get("v16"):
            seed_errors.append(f"参考批 seed={reference_seed} 的 v16 与 baseline 不符")
            break
    final_batch = seed_module.derive_neural_batch("neural-final-1")
    direct_batch = seed_module.derive_neural_batch("neural-direct-1")
    dev_batch = seed_module.derive_neural_batch("neural-dev-1")
    if {int(row.get("seed")) for row in final_rows} != set(final_batch.seeds):
        seed_errors.append("final games 的 seed 集合不是 neural-final-1")
    if {int(row.get("seed")) for row in direct_rows} != set(direct_batch.seeds):
        seed_errors.append("direct games 的 seed 集合不是 neural-direct-1")
    if {int(row.get("seed")) for row in baseline_rows} != set(dev_batch.seeds):
        seed_errors.append("dev baseline games 的 seed 集合不是 neural-dev-1")
    for label, report, expected_batch_name in (
        ("final", final_report, "neural-final-1"),
        ("direct", direct_report, "neural-direct-1"),
    ):
        batch = seed_module.derive_neural_batch(expected_batch_name)
        if report.get("batch") != expected_batch_name:
            seed_errors.append(f"{label} report batch != {expected_batch_name}")
        if report.get("batch_seeds_sha256") != batch.sha256:
            seed_errors.append(f"{label} report batch_seeds_sha256 不符")
    if baseline_report.get("batch") != "neural-dev-1":
        seed_errors.append("dev baseline report batch != neural-dev-1")
    if baseline_report.get("batch_seeds_sha256") != dev_batch.sha256:
        seed_errors.append("dev baseline report batch_seeds_sha256 不符")
    if short_report.get("batch") != "neural-short-1":
        seed_errors.append("short report batch != neural-short-1")
    if short_report.get("seed_sha256") != EXPECTED_SHORT_REMAINING_SHA256:
        seed_errors.append("short report seed_sha256 不符")
    if {
        int(row.get("seed")) for row in read_jsonl(short_dir / "short-test" / "games.jsonl")
    } != set(remaining_short):
        seed_errors.append("short-test games 的 seed 集合不是余下 448")
    seed_audit = {
        "valid": not seed_errors,
        "errors": seed_errors,
        "batches": batch_records,
        "disjoint": disjoint,
        "bc_splits": {name: len(values) for name, values in quality.items()},
        "quality_seeds": len(quality_seeds),
        "short": short_evidence,
    }
    blocking.extend(seed_errors)

    # --- 参照 / guardrail 时序 / 最终 / 直接 -------------------------------
    reference_recomputed = recompute_reference(
        reference, resamples=resamples, seed=seed
    )
    reference_commit = reference.get("code", {}).get("commit") if isinstance(
        reference.get("code"), Mapping
    ) else reference.get("code_commit")
    if reference_commit != EXPECTED_TICKET03_COMMIT:
        blocking.append(
            f"reference code commit {reference_commit!r} != "
            f"{EXPECTED_TICKET03_COMMIT!r}"
        )
    if reference.get("status") != "complete":
        blocking.append("reference 状态不是 complete")
    if reference.get("quality", {}).get("quality_passed") is not True:
        blocking.append("票 03 quality_passed 非 true")
    if reference.get("executions", {}).get("new") != 2_000:
        blocking.append("参考批新执行数不是 2,000")
    if reference.get("executions", {}).get("baseline_all_v16_reused") != 1_000:
        blocking.append("参考批复用的全 v16 基线不是 1,000")
    add_mismatches(
        "reference summary",
        compare_mappings(
            {
                "n_deals": reference_recomputed["n_deals"],
                "comparisons": reference_recomputed["comparisons"],
                "guardrail": reference_recomputed["guardrail"],
                "outcome_counts": reference_recomputed["outcome_counts"],
                "groups": reference_recomputed["groups"],
            },
            {
                key: reference["summary"][key]
                for key in (
                    "n_deals",
                    "comparisons",
                    "guardrail",
                    "outcome_counts",
                    "groups",
                )
                if key in reference.get("summary", {})
            },
        ),
    )
    add_mismatches(
        "reference guardrail",
        compare_mappings(reference_recomputed["guardrail"], reference["guardrail"]),
    )
    reference_sha = evidence["reference_results"]["sha256"]
    guardrail_precondition = audit_guardrail_precondition(
        reference,
        [line_manifests[line] for line in ("ppo-1", "ppo-2")],
        final_report,
        reference_sha256=reference_sha,
        expected_reference_sha256=EXPECTED_REFERENCE_SHA256,
    )
    if not guardrail_precondition["valid"]:
        blocking.extend(guardrail_precondition["errors"])
    final_recomputed = recompute_final(
        final_rows,
        guardrail_status=reference_recomputed["guardrail"],
        resamples=resamples,
        seed=seed,
    )
    direct_recomputed = recompute_direct(
        direct_rows, expected_deals=512, resamples=resamples, seed=seed
    )
    value_diagnostics = recompute_value_diagnostics(final_rows)
    value_report = final_report.get("summary", {}).get("value_diagnostics")
    value_diagnostics_errors: list[str] = []
    if not isinstance(value_report, Mapping) or value_report.get("available") is not True:
        value_diagnostics_errors.append("final report 缺可用的价值头辅助诊断")
    else:
        value_diagnostics_errors.extend(
            _compare_value_diagnostics(value_diagnostics, value_report)
        )
    if value_diagnostics_errors:
        warnings.extend(
            f"价值头辅助诊断与报告不一致（不设门）：{item}"
            for item in value_diagnostics_errors
        )
    # 终局标签在最终 / 直接原始行里都必须合法，错误 / 超时不能进入任何值。
    for label, rows in (("final", final_rows), ("direct", direct_rows)):
        invalid = [
            index
            for index, row in enumerate(rows)
            if row.get("outcome", row.get("ppo_outcome")) in ("error", "timeout", "unfinished")
        ]
        if invalid:
            blocking.append(f"{label} 原始行含 error/timeout/unfinished：{invalid[:5]}")
    add_mismatches(
        "final summary",
        compare_mappings(
            {
                key: final_recomputed[key]
                for key in (
                    "n_deals",
                    "arms",
                    "bootstrap",
                    "comparisons",
                    "main_decision",
                    "line_directions_pp",
                    "role_risk",
                    "position_risk",
                    "outcome_counts",
                    "resolution",
                )
            },
            {
                key: final_report["summary"][key]
                for key in (
                    "n_deals",
                    "arms",
                    "bootstrap",
                    "comparisons",
                    "main_decision",
                    "line_directions_pp",
                    "role_risk",
                    "position_risk",
                    "outcome_counts",
                    "resolution",
                )
                if key in final_report.get("summary", {})
            },
        ),
    )
    add_mismatches(
        "direct summary",
        compare_mappings(
            {"lines": direct_recomputed["lines"]},
            {"lines": direct_report.get("summary", {}).get("lines")},
        ),
    )
    # 冻结字段与最终报告的元数据。
    expected_final_commit = EXPECTED_TICKET05_COMMIT
    for label, report in (("final", final_report), ("direct", direct_report)):
        if report.get("code_commit") != expected_final_commit:
            blocking.append(f"{label} report code_commit 不符")
        code = report.get("code")
        if not isinstance(code, Mapping) or code.get("commit") != expected_final_commit:
            blocking.append(f"{label} report code.commit 不符")
        if not isinstance(code, Mapping) or code.get("dirty") is not False:
            blocking.append(f"{label} report code.dirty 不是 false")
        if report.get("status") != "complete":
            blocking.append(f"{label} report status 不是 complete")
        if report.get("errors") != 0 or report.get("retries") != 0:
            blocking.append(f"{label} report errors/retries 不是 0/0")
        games = report.get("games_file")
        if not isinstance(games, Mapping) or games.get("sha256") != (
            evidence["final_games"]["sha256"]
            if label == "final"
            else evidence["direct_games"]["sha256"]
        ):
            blocking.append(f"{label} games_file.sha256 与落盘不符")
        expected_games = 16_384 if label == "final" else 2_048
        if report.get("games_completed") != expected_games or report.get("expected_games") != expected_games:
            blocking.append(f"{label} games_completed/expected_games 不是 {expected_games}")
        if report.get("environment_sha256") != _canonical_sha256(report.get("environment")):
            blocking.append(f"{label} environment_sha256 与环境内容不符")
    # 种子批 / 训练预算 / 完整性的其余断言在下方聚合。
    final_models = final_report.get("models", {})
    direct_models = direct_report.get("models", {})
    expected_models = {
        "bc": (EXPECTED_BC_WEIGHTS_SHA256, "bc"),
        "bc_plus": (EXPECTED_BC_PLUS_WEIGHTS_SHA256, "bc_plus"),
        "ppo-1": (EXPECTED_PPO1_BEST_WEIGHTS_SHA256, None),
        "ppo-2": (EXPECTED_PPO2_BEST_WEIGHTS_SHA256, None),
    }
    # 最终 / 直接必须引用各自最佳检查点，不能用最终结果反向换模。
    for line in ("ppo-1", "ppo-2"):
        line_manifest = line_manifests[line]
        best = line_manifest.get("best_checkpoint")
        if not isinstance(best, int):
            blocking.append(f"{line} line manifest 缺 best_checkpoint")
            continue
        checkpoint = line_manifest.get("checkpoints", {}).get(str(best - 1))
        if not isinstance(checkpoint, Mapping):
            blocking.append(f"{line} line manifest 缺最佳检查点对象")
            continue
        expected_sha = (
            EXPECTED_PPO1_BEST_WEIGHTS_SHA256
            if line == "ppo-1"
            else EXPECTED_PPO2_BEST_WEIGHTS_SHA256
        )
        if checkpoint.get("weights_sha256") != expected_sha:
            blocking.append(f"{line} 最佳检查点权重与冻结预期不符")
        for label, models in (("final", final_models), ("direct", direct_models)):
            model = models.get(line) if isinstance(models, Mapping) else None
            if not isinstance(model, Mapping):
                blocking.append(f"{label} report 缺 {line} 模型")
                continue
            if model.get("sha256") != expected_sha:
                blocking.append(f"{label} report 的 {line} sha 不是冻结最佳权重")
    if isinstance(final_models, Mapping):
        for arm, (expected_sha, expected_version) in expected_models.items():
            model = final_models.get(arm)
            if not isinstance(model, Mapping):
                blocking.append(f"final report 缺 {arm} 模型")
                continue
            if model.get("sha256") != expected_sha:
                blocking.append(f"final report 的 {arm} sha 不符")
            if expected_version is not None and model.get("policy_version") != expected_version:
                blocking.append(f"final report 的 {arm} policy_version 不符")
    if isinstance(direct_models, Mapping):
        if direct_report.get("bc_model", {}).get("sha256") != EXPECTED_BC_WEIGHTS_SHA256:
            blocking.append("direct report 的 bc_model sha 不符")
        for arm in ("ppo-1", "ppo-2"):
            model = direct_models.get(arm)
            expected_sha = (
                EXPECTED_PPO1_BEST_WEIGHTS_SHA256
                if arm == "ppo-1"
                else EXPECTED_PPO2_BEST_WEIGHTS_SHA256
            )
            if not isinstance(model, Mapping) or model.get("sha256") != expected_sha:
                blocking.append(f"direct report 的 {arm} sha 不符")
    model_checks: dict[str, Any] = {}
    for label, directory in (
        ("bc", bc_run / "bc" / "model"),
        ("bc_plus", bc_run / "bc-plus" / "model"),
    ):
        verified = verify_model_directory(directory)
        model_checks[label] = verified
        if not verified["valid"]:
            blocking.extend(f"{label} model: {message}" for message in verified["errors"])
        expected_bc_sha = (
            EXPECTED_BC_WEIGHTS_SHA256 if label == "bc" else EXPECTED_BC_PLUS_WEIGHTS_SHA256
        )
        if verified["weights_sha256"] != expected_bc_sha:
            blocking.append(f"{label} 模型实算权重与冻结值不符")
    bc_audit_errors: list[str] = []
    bc_training = read_json(bc_run / "bc" / "training.json")
    bc_plus_training = read_json(bc_run / "bc-plus" / "training.json")
    for label, data, expected_hp, expected_weights, expected_commit in (
        (
            "bc",
            bc_training,
            EXPECTED_BC_HYPERPARAMS,
            EXPECTED_BC_WEIGHTS_SHA256,
            EXPECTED_TICKET03_COMMIT,
        ),
        (
            "bc_plus",
            bc_plus_training,
            EXPECTED_BC_PLUS_HYPERPARAMS,
            EXPECTED_BC_PLUS_WEIGHTS_SHA256,
            EXPECTED_TICKET03_COMMIT,
        ),
    ):
        hyper = audit_hyperparameters(
            data.get("hyperparameters", {}),
            expected_hp,
            label=f"{label}_training.hyperparameters",
        )
        bc_audit_errors.extend(hyper["errors"])
        if data.get("code", {}).get("commit") != expected_commit:
            bc_audit_errors.append(f"{label} training code commit 不符")
        if data.get("code", {}).get("dirty") is not False:
            bc_audit_errors.append(f"{label} training code dirty 不是 false")
        if label == "bc":
            if data.get("best_parameters_sha256") != expected_weights:
                bc_audit_errors.append("BC training best_parameters_sha256 不符")
            if data.get("stopped_by") != "patience":
                bc_audit_errors.append("BC training 不是按验证 patience 早停")
            if not 0 < int(data.get("best_epoch", -1)) <= int(data.get("epochs_run", -1)) <= 50:
                bc_audit_errors.append("BC training best_epoch / epochs_run 越界")
        else:
            if data.get("model", {}).get("weights_sha256") != expected_weights:
                bc_audit_errors.append("BC+ training model weights 不符")
            if data.get("start_weights_sha256") != EXPECTED_BC_WEIGHTS_SHA256:
                bc_audit_errors.append("BC+ training start_weights 不是 BC")
            schedule = data.get("schedule", {})
            schedule_file = data.get("schedule_file", {})
            if not isinstance(schedule, Mapping) or not isinstance(schedule_file, Mapping):
                bc_audit_errors.append("BC+ training 缺 schedule / schedule_file")
            else:
                if schedule_file.get("sha256") != EXPECTED_AUX_SCHEDULE_SHA256:
                    bc_audit_errors.append("BC+ schedule_file.sha256 不符")
                if schedule.get("batch_count") != 1_276:
                    bc_audit_errors.append("BC+ schedule 批数不符")
                if (
                    aux_schedule.get("batch_count") != 1_276
                    or aux_schedule.get("batch_size") != 256
                ):
                    bc_audit_errors.append("BC+ schedule 文件批数 / 批大小不符")
                if schedule.get("decision_count") != int(
                    cache_manifests["train"].get("rows", -1)
                ):
                    bc_audit_errors.append("BC+ schedule decision_count != train cache rows")
        binding = data.get("data_binding", {})
        if isinstance(binding, Mapping):
            if binding.get("collection_manifest_sha256") != EXPECTED_COLLECTION_MANIFEST_SHA256:
                bc_audit_errors.append(f"{label} training collection manifest sha 不符")
            if binding.get("train_cache_manifest_sha256") != EXPECTED_TRAIN_CACHE_MANIFEST_SHA256:
                bc_audit_errors.append(f"{label} training train cache manifest sha 不符")
        else:
            bc_audit_errors.append(f"{label} training 缺 data_binding")
    if bc_plus_training.get("skipped_zero_weight_batches") != 1:
        bc_audit_errors.append("BC+ zero-weight batch 数不符")
    if bc_plus_training.get("updates") != 1_275:
        bc_audit_errors.append("BC+ updates 不是 1,275")
    bc_plus_schedule = bc_plus_training.get("schedule", {})
    if isinstance(bc_plus_schedule, Mapping):
        if bc_plus_schedule.get("seed_text") != "neural-bc-1:aux-imitation:v1":
            bc_audit_errors.append("BC+ schedule seed_text 不符")
        if (
            bc_plus_schedule.get("weights_first") != 0.1
            or bc_plus_schedule.get("weights_last") != 0.0
        ):
            bc_audit_errors.append("BC+ schedule 权重端点不是 0.10→0")
    blocking.extend(bc_audit_errors)
    for arm in ("ppo-1", "ppo-2"):
        model = final_models.get(arm, {}) if isinstance(final_models, Mapping) else {}
        directory = Path(str(model.get("dir", "")))
        verified = verify_model_directory(directory)
        model_checks[arm] = verified
        if not verified["valid"]:
            blocking.extend(f"{arm} model: {message}" for message in verified["errors"])
        if verified["weights_sha256"] != model.get("sha256"):
            blocking.append(f"{arm} model 实算权重与 final report 不符")
    # 直接交锋的逐行模型绑定与位置均衡。
    direct_errors: list[str] = []
    if len(direct_rows) != 2_048:
        direct_errors.append(f"直接交锋原始行数 {len(direct_rows)} != 2,048")
    for line in ("ppo-1", "ppo-2"):
        line_rows = [row for row in direct_rows if row.get("line") == line]
        if len(line_rows) != 1_024:
            direct_errors.append(f"{line} 直接交锋行数 {len(line_rows)} != 1,024")
        first_bc_positions = Counter(
            row.get("bc_position") for row in line_rows if row.get("game") == 1
        )
        second_ppo_positions = Counter(
            row.get("ppo_position") for row in line_rows if row.get("game") == 2
        )
        if first_bc_positions != {"first_farmer": 256, "second_farmer": 256}:
            direct_errors.append(
                f"{line} 第一局 BC 农民位置不均衡：{dict(first_bc_positions)}"
            )
        if second_ppo_positions != {"first_farmer": 256, "second_farmer": 256}:
            direct_errors.append(
                f"{line} 第二局 PPO 农民位置不均衡：{dict(second_ppo_positions)}"
            )
    for index, row in enumerate(direct_rows):
        line = row.get("line")
        if line not in ("ppo-1", "ppo-2"):
            blocking.append(f"direct rows[{index}].line 非法")
            continue
        expected_line_sha = (
            EXPECTED_PPO1_BEST_WEIGHTS_SHA256
            if line == "ppo-1"
            else EXPECTED_PPO2_BEST_WEIGHTS_SHA256
        )
        if row.get("ppo_weights_sha256") != expected_line_sha:
            blocking.append(f"direct rows[{index}] ppo_weights_sha256 不符")
            break
        if row.get("bc_weights_sha256") != EXPECTED_BC_WEIGHTS_SHA256:
            blocking.append(f"direct rows[{index}] bc_weights_sha256 不符")
            break
    if direct_errors:
        blocking.extend(direct_errors)
    if isinstance(reference.get("models"), Mapping):
        if reference["models"].get("bc", {}).get("sha256") != EXPECTED_BC_WEIGHTS_SHA256:
            blocking.append("reference 的 bc 模型 sha 不符")
        if reference["models"].get("bc_plus", {}).get("sha256") != EXPECTED_BC_PLUS_WEIGHTS_SHA256:
            blocking.append("reference 的 bc_plus 模型 sha 不符")
    if reference.get("baseline", {}).get("sha256") != evidence["quality_baseline"]["sha256"]:
        blocking.append("reference baseline sha 与 quality/baseline.json 不符")
    if reference.get("quality", {}).get("metrics_sha256") != (
        evidence.get("quality_metrics", {}).get("sha256", None)
    ):
        blocking.append("reference quality.metrics_sha256 与落盘 metrics.json 不符")
    # 票 03 质量门 / BC+ 控制是否在 PPO 前冻结由 guardrail_precondition 负责；
    # 这里补上“最终报告没有把 guardrail 改写成别的东西”的显式记录。
    if final_report.get("summary", {}).get("main_decision", {}).get(
        "guardrail_status"
    ) != reference_recomputed["guardrail"]["status"]:
        blocking.append("final report 的 guardrail_status 与票 03 冻结状态不一致")

    # --- 两条训练线 / 开发选模 / 环境差异 -------------------------------
    dev_seed_list = list(dev_batch.seeds)
    training_lines: dict[str, Any] = {}
    line_environment: dict[str, Any] = {}
    for line in ("ppo-1", "ppo-2"):
        batch = seed_module.derive_neural_batch(f"neural-{line}")
        training_audit = audit_training_line(
            line, line_dirs[line], seed_batch=batch
        )
        development_audit = audit_development_selection(
            line,
            line_manifests[line],
            baseline_rows=baseline_rows,
            dev_seeds=dev_seed_list,
            final_report=final_report,
            direct_report=direct_report,
        )
        selected_directory = development_audit.get("best_checkpoint_dir")
        selected_check = (
            verify_model_directory(selected_directory)
            if selected_directory
            else {"valid": False, "errors": ["开发最佳模型目录缺失"]}
        )
        expected_line_weights = (
            EXPECTED_PPO1_BEST_WEIGHTS_SHA256
            if line == "ppo-1"
            else EXPECTED_PPO2_BEST_WEIGHTS_SHA256
        )
        if development_audit.get("best_checkpoint_weights_sha256") != expected_line_weights:
            development_audit["errors"].append(
                f"{line} 开发最佳权重与冻结预期不符"
            )
        if selected_check.get("weights_sha256") != expected_line_weights:
            selected_check.setdefault("errors", []).append(
                f"{line} 最佳模型文件实算 hash 与冻结预期不符"
            )
            selected_check["valid"] = False
        for message in [*training_audit["errors"], *development_audit["errors"], *selected_check.get("errors", [])]:
            blocking.append(f"{line}: {message}")
        training_lines[line] = {
            "training": training_audit,
            "development": development_audit,
            "selected_model": selected_check,
        }
        if isinstance(training_audit.get("environment"), Mapping):
            line_environment[line] = dict(training_audit["environment"])
    env_difference: dict[str, Any] = {
        "available": set(line_environment) == {"ppo-1", "ppo-2"},
        "only_line_field_differs": False,
        "mismatches": [],
        "note": "训练环境按线路记录；除 line 字段外应相同。自 4,000 局起两线对手快照不同，"
        "不是同环境逐局配对；该差异来自各线自己的冻结快照池，不是环境噪声。",
    }
    if env_difference["available"]:
        first_env = dict(line_environment["ppo-1"])
        second_env = dict(line_environment["ppo-2"])
        first_env.pop("line", None)
        second_env.pop("line", None)
        mismatches = compare_mappings(first_env, second_env)
        env_difference["mismatches"] = mismatches
        env_difference["only_line_field_differs"] = not mismatches
        if mismatches:
            blocking.extend(f"training environment: {item}" for item in mismatches)
    else:
        blocking.append("未能读取两条训练线的环境摘要")
    try:
        reference_finished_at = _parse_utc(
            reference.get("finished_utc"), label="reference.finished_utc"
        )
        final_started_at = _parse_utc(
            final_report.get("started_utc"), label="final.started_utc"
        )
        direct_started_at = _parse_utc(
            direct_report.get("started_utc"), label="direct.started_utc"
        )
        for line in ("ppo-1", "ppo-2"):
            finished = _parse_utc(
                line_manifests[line].get("finished_utc"),
                label=f"{line}.finished_utc",
            )
            if not reference_finished_at < finished:
                blocking.append(f"{line} 完成时间不晚于票 03 guardrail 冻结时间")
            if not finished < final_started_at:
                blocking.append(f"{line} 完成时间不早于最终批开始时间")
        if not final_started_at < direct_started_at:
            blocking.append("最终批开始时间不早于直接交锋开始时间")
        timeline = {
            "reference_finished_utc": reference_finished_at.isoformat(),
            "line_finished_utc": {
                line: line_manifests[line].get("finished_utc")
                for line in ("ppo-1", "ppo-2")
            },
            "final_started_utc": final_started_at.isoformat(),
            "direct_started_utc": direct_started_at.isoformat(),
        }
    except RecomputeError as error:
        blocking.append(str(error))
        timeline = None

    # --- 实际执行账本 --------------------------------------------------------
    attempt_paths = sorted(ledger_root.rglob("attempt-*.json")) if ledger_root.is_dir() else []
    attempts: list[dict[str, Any]] = []
    attempt_records: list[dict[str, Any]] = []
    if not attempt_paths:
        blocking.append("账本根没有 attempt-*.json")
    for path in attempt_paths:
        attempt = read_json(path)
        if not isinstance(attempt, Mapping):
            blocking.append(f"账本尝试不是对象：{path}")
            continue
        record = dict(attempt)
        attempts.append(record)
        digest = sha256_file(path)
        attempt_records.append(
            {
                "path": str(path.relative_to(base)),
                "sha256": digest,
                "run_name": record.get("run_name"),
                "stage": record.get("stage"),
                "attempt": record.get("attempt"),
                "status": record.get("status"),
            }
        )
        if path.parent.name != record.get("execution_key"):
            blocking.append(f"账本路径与 execution_key 不符：{path}")
        attempt_commit = record.get("code", {}).get("commit")
        attempt_dirty = record.get("code", {}).get("dirty")
        if record.get("status") != "failed":
            if attempt_commit not in (
                EXPECTED_TICKET03_COMMIT,
                EXPECTED_TICKET05_COMMIT,
            ):
                blocking.append(f"已完成账本尝试 code commit 不在冻结集合：{path}")
            if attempt_dirty is not False:
                if record.get("stage") == "short-test":
                    warnings.append(
                        "票 04 448 局短测按运行单记录为 dirty worktree；"
                        "它只用于成本测量，未作为正式结果"
                    )
                else:
                    blocking.append(f"已完成账本尝试 code dirty 不是 false：{path}")
        else:
            warnings.append(
                f"历史失败尝试 {path.name}（stage={record.get('stage')}, "
                f"commit={attempt_commit}）保留在账本中，不计为正式样本"
            )
    duplicated = duplicate_attempts(attempts)
    if duplicated:
        blocking.extend(f"账本尝试身份重复：{item}" for item in duplicated)
    expected_attempt_counts = {
        "collect": 3,
        "build-cache": 1,
        "train": 1,
        "quality": 1,
        "reference": 1,
        "short-test": 1,
        "dev-baseline": 1,
        "ppo-train": 2,
        "dev-checkpoint": 12,
        "final": 1,
        "direct": 1,
    }
    actual_attempt_counts = Counter(str(row.get("stage")) for row in attempts)
    for stage, expected_count in expected_attempt_counts.items():
        if actual_attempt_counts.get(stage, 0) != expected_count:
            blocking.append(
                f"账本 stage={stage} 尝试数 {actual_attempt_counts.get(stage, 0)} "
                f"!= {expected_count}"
            )
    unexpected_stages = sorted(set(actual_attempt_counts) - set(expected_attempt_counts))
    if unexpected_stages:
        blocking.append(f"账本出现未登记阶段：{unexpected_stages}")
    early_games = int(early.get("games", 0)) if isinstance(early, Mapping) else 0
    early_seconds = (
        float(early.get("run_wall_seconds", 0.0))
        if isinstance(early, Mapping)
        else 0.0
    )
    ledger_summary = summarize_attempts(
        attempts,
        early_games=early_games,
        early_seconds=early_seconds,
        reserve_seconds=300.0,
    )
    if ledger_summary["status_counts"].get("failed", 0) != 2:
        blocking.append("账本失败尝试数不是 2")
    if ledger_summary["status_counts"].get("completed", 0) != 23:
        blocking.append("账本完成尝试数不是 23")
    completed_attempts = [row for row in attempts if row.get("status") == "completed"]
    failed_attempts = [row for row in attempts if row.get("status") == "failed"]
    formal_stages = {
        "collect",
        "reference",
        "ppo-train",
        "dev-baseline",
        "dev-checkpoint",
        "final",
        "direct",
    }
    formal_completed = sum(
        int(row.get("games_completed", 0))
        for row in completed_attempts
        if row.get("stage") in formal_stages
    )
    short_completed = sum(
        int(row.get("games_completed", 0))
        for row in completed_attempts
        if row.get("stage") == "short-test"
    )
    reference_games = sum(
        int(row.get("games_completed", 0))
        for row in completed_attempts
        if row.get("stage") == "reference"
    )
    failed_games = sum(int(row.get("games_completed", 0)) for row in failed_attempts)
    retry_attempts = [row for row in attempts if row.get("authorized_rerun") is True]
    retry_games = sum(int(row.get("games_completed", 0)) for row in retry_attempts)
    formal_plus_short = formal_completed + short_completed + early_games
    actual_ledger_games = ledger_summary["games_completed"]
    actual_all_games = actual_ledger_games + early_games
    actual_all_started = ledger_summary["games_started"] + early_games
    accounting = {
        "formal_games": formal_completed,
        "audit_short_games": short_completed + early_games,
        "failure_games": failed_games,
        "retry_attempts": len(retry_attempts),
        "retry_games_completed": retry_games,
        "duplicate_verification_games": 0,
        "actual_ledger_completed": actual_ledger_games,
        "actual_ledger_started": ledger_summary["games_started"],
        "actual_all_completed": actual_all_games,
        "actual_all_started": actual_all_started,
        "planned_official_games": TOTAL_PLANNED_GAMES,
        "planned_formal_plus_short": formal_plus_short,
        "references_included": reference_games,
        "bc_plus_quality_reference_games": 2_000,
        "short_test": {
            "ledger_games": short_completed,
            "ticket02_early_games": early_games,
            "total": short_completed + early_games,
        },
    }
    if formal_completed != 87_600:
        blocking.append(f"账本正式完成局数 {formal_completed} != 87,600")
    if short_completed != 448 or early_games != 64:
        blocking.append("短测不是 448 + 64 = 512")
    if formal_plus_short != TOTAL_PLANNED_GAMES:
        blocking.append(
            f"正式 + 短测 {formal_plus_short} != 计划 {TOTAL_PLANNED_GAMES}"
        )
    if actual_ledger_games != formal_completed + short_completed + failed_games:
        blocking.append("账本完成局数不等于正式 + 短测 + 失败")
    if actual_all_games != TOTAL_PLANNED_GAMES + failed_games:
        blocking.append("实际总局数不等于计划官方局数 + 失败尝试")
    if reference_games != 2_000:
        blocking.append(f"BC/BC+ 质量参照执行 {reference_games} != 2,000")
    if failed_games != 449:
        blocking.append(f"失败尝试完成局数 {failed_games} != 449")
    if ledger_summary["failed_games_started"] - ledger_summary["failed_games_completed"] != 2:
        blocking.append("失败尝试的中断局数不是 2")
    if ledger_summary["max_parent_rss_mib"] > 2_048.0:
        blocking.append("父进程峰值内存超过 2 GiB")
    if ledger_summary["max_worker_rss_mib"] > 1_024.0:
        blocking.append("worker 峰值内存超过 1 GiB")
    disk = shutil.disk_usage(base)
    disk_info = {
        "path": str(base),
        "total_bytes": disk.total,
        "used_bytes": disk.used,
        "free_bytes": disk.free,
    }
    ledger_report = {
        "summary": ledger_summary,
        "accounting": accounting,
        "attempts": attempt_records,
        "disk": disk_info,
        "failures": [
            {
                "run_name": row.get("run_name"),
                "stage": row.get("stage"),
                "attempt": row.get("attempt"),
                "games_started": row.get("games_started"),
                "games_completed": row.get("games_completed"),
                "wall_seconds": row.get("wall_seconds"),
                "authorized_rerun": row.get("authorized_rerun"),
            }
            for row in failed_attempts
        ],
    }

    # --- 512 短测 / 组别成本 / 24 小时预算 ---------------------------------
    short_group_counts: Counter[str] = Counter()
    for group_name, group in (short_report.get("groups") or {}).items():
        if not isinstance(group, Mapping):
            blocking.append(f"short report groups[{group_name}] 不是对象")
            continue
        games = group.get("games")
        if isinstance(games, bool) or not isinstance(games, int) or games < 0:
            blocking.append(f"short report groups[{group_name}].games 非法")
            continue
        short_group_counts[str(group_name)] += games
    if sum(short_group_counts.values()) != 448:
        blocking.append(f"short report 分组局数 {sum(short_group_counts.values())} != 448")
    if short_group_counts.get("C", 0) < 1:
        blocking.append("448 局短测没有覆盖 C（双神经席）")
    for group_name in ("A", "B", "C"):
        if short_group_counts.get(group_name, 0) < 1:
            blocking.append(f"短测分组 {group_name} 为空")
    if short_report.get("total_games") != 448:
        blocking.append("short report total_games != 448")
    short_report_groups = {
        group: {"games": short_group_counts.get(group, 0)}
        for group in ("A", "B", "C")
    }
    for group_name, values in early_cohort.items():
        short_group_counts[group_name] += len(values)
    if sum(short_group_counts.values()) != 512:
        blocking.append(f"64 早测 + 448 短测合计 {sum(short_group_counts.values())} != 512")
    early_groups = {name: len(values) for name, values in early_cohort.items()}
    short_total_groups = {
        group: {
            "ledger_games": short_report_groups[group]["games"],
            "early_games": early_groups.get(group, 0),
            "total": short_group_counts.get(group, 0),
        }
        for group in ("A", "B", "C")
    }
    measured_rates = {
        group: _require_numeric(
            (short_report.get("groups") or {}).get(group, {}).get(
                "per_game_wall_seconds"
            ),
            label=f"short groups[{group}].per_game_wall_seconds",
        )
        for group in ("A", "B", "C")
    }
    fixed_formal = recompose_budget(
        measured_rates, FORMAL_GROUP_GAMES, buckets={}
    )
    # 实际分派：PPO 的 B/C 由逐局账本重算；开发 7,168、最终 16,384、参照 2,000
    # 都在 B；直接交锋 2,048 全部在 C。A 由票 03 的 12,000 局示范组成。
    ppo_b = sum(
        int(training_lines[line]["training"]["groups"]["B"])
        for line in ("ppo-1", "ppo-2")
    )
    ppo_c = sum(
        int(training_lines[line]["training"]["groups"]["C"])
        for line in ("ppo-1", "ppo-2")
    )
    dev_games = sum(
        int(item.get("games", 0))
        for line in ("ppo-1", "ppo-2")
        for item in training_lines[line]["development"].get("checkpoints", [])
    )
    dev_games += len(baseline_rows)
    if dev_games != 7_168:
        blocking.append(f"开发执行 {dev_games} != 7,168")
    actual_groups = {
        "A": 12_000,
        "B": ppo_b + dev_games + 16_384 + 2_000,
        "C": ppo_c + 2_048,
    }
    if sum(actual_groups.values()) != 87_600:
        blocking.append(f"实际正式组别合计 {sum(actual_groups.values())} != 87,600")
    actual_formal = recompose_budget(measured_rates, actual_groups, buckets={})
    planned_actual_delta = {
        group: actual_groups[group] - FORMAL_GROUP_GAMES[group]
        for group in ("A", "B", "C")
    }
    if planned_actual_delta != {"A": 0, "B": 1, "C": -1}:
        blocking.append(
            f"正式 A/B/C 实际分派与计划的差异超出可接受范围：{planned_actual_delta}"
        )
    budget_report: dict[str, Any] = {
        "measured_rates_seconds_per_game": measured_rates,
        "formal_plan": {
            "groups": dict(FORMAL_GROUP_GAMES),
            "games": FORMAL_GAMES,
            "group_game_seconds": fixed_formal["group_seconds"],
            "formal_game_seconds": fixed_formal["total_seconds"],
        },
        "observed": {
            "groups": actual_groups,
            "group_game_seconds": actual_formal["group_seconds"],
            "formal_game_seconds": actual_formal["total_seconds"],
            "dev_games": dev_games,
            "bc_reference_games": 2_000,
            "direct_games": 2_048,
        },
        "planned_vs_observed": planned_actual_delta,
        "short": {
            "groups": short_total_groups,
            "early": early_groups,
            "ledger": {
                group: short_report_groups[group]["games"] for group in ("A", "B", "C")
            },
        },
        "budget_seconds": 86_400.0,
        "actual_charged_seconds": ledger_summary["charged_seconds"],
        "actual_within_budget": ledger_summary["charged_seconds"] <= 86_400.0,
    }
    if not budget_report["actual_within_budget"]:
        blocking.append("实际累计墙钟超过 86,400 秒")
    budget_checks: list[str] = []
    if budget is None:
        warnings.append("没有找到 ticket04-short/budget.json，未复核票 04 的 59,572.05s 投影")
    else:
        measured = budget.get("measured", {})
        if isinstance(measured, Mapping):
            for group, key in (
                ("A", "tA_seconds_per_game"),
                ("B", "tB_seconds_per_game"),
                ("C", "tC_seconds_per_game"),
            ):
                if key in measured and abs(
                    float(measured.get(key, -1.0)) - measured_rates[group]
                ) > 1e-9:
                    budget_checks.append(f"预算 measured.{key} 与短测不符")
        remaining = budget.get("formal_remaining")
        if not isinstance(remaining, Mapping):
            budget_checks.append("预算缺 formal_remaining")
        else:
            games = remaining.get("games")
            if isinstance(games, Mapping):
                expected_remaining_games = {
                    "A": 0,
                    "B": FORMAL_GROUP_GAMES["B"] - 2_000,
                    "C": FORMAL_GROUP_GAMES["C"],
                }
                if {key: int(games.get(key, -1)) for key in ("A", "B", "C")} != expected_remaining_games:
                    budget_checks.append(
                        "预算 formal_remaining.games 不是 B=54,552 / C=19,048 / A=0"
                    )
                expected_game_seconds = (
                    expected_remaining_games["B"] * measured_rates["B"]
                    + expected_remaining_games["C"] * measured_rates["C"]
                )
                if abs(float(remaining.get("game_execution_seconds", -1.0)) - expected_game_seconds) > 1e-6:
                    budget_checks.append("预算 formal_remaining.game_execution_seconds 不符")
            else:
                budget_checks.append("预算 formal_remaining.games 不是对象")
            component_keys = (
                "game_execution_seconds",
                "ppo_feature_cache_seconds",
                "ppo_update_seconds",
                "aux_imitation_seconds",
                "checkpoint_snapshot_seconds",
                "reserve_seconds",
            )
            if not all(key in remaining for key in component_keys):
                budget_checks.append("预算 formal_remaining 缺实测组件")
            else:
                total_components = sum(
                    float(remaining.get(key, 0.0)) for key in component_keys
                )
                if abs(float(remaining.get("total", -1.0)) - total_components) > 1e-6:
                    budget_checks.append("预算 formal_remaining.total 不等于各组件之和")
                if "14400" in json.dumps(remaining):
                    budget_checks.append("预算 formal_remaining 仍含 4h 固定桶")
                budget_report["training_bucket"] = {
                    "measured_cache_update_checkpoint_seconds": sum(
                        float(remaining.get(key, 0.0))
                        for key in (
                            "ppo_feature_cache_seconds",
                            "ppo_update_seconds",
                            "aux_imitation_seconds",
                            "checkpoint_snapshot_seconds",
                        )
                    ),
                    "fixed_4h_bucket_used": False,
                    "source": "票 04 短测实测 cache/update/aux/checkpoint；不是 4h 计划桶",
                }
            decisions = remaining.get("ppo_decisions")
            if decisions is not None and isinstance(measured, Mapping):
                expected_cache = float(decisions) * float(
                    measured.get("ppo_cache_seconds_per_row", float("nan"))
                )
                if abs(float(remaining.get("ppo_feature_cache_seconds", -1.0)) - expected_cache) > 1e-5:
                    budget_checks.append("预算 ppo_feature_cache_seconds 与实测单价不符")
                expected_update = (
                    float(decisions)
                    * 4
                    * float(measured.get("ppo_update_seconds_per_row_epoch", float("nan")))
                )
                if abs(float(remaining.get("ppo_update_seconds", -1.0)) - expected_update) > 1e-5:
                    budget_checks.append("预算 ppo_update_seconds 与实测单价不符")
        actual_before = budget.get("actual_before_formal")
        pre_formal_ledger_seconds = sum(
            float(row.get("wall_seconds", 0.0))
            for row in attempts
            if str(row.get("run_name", "")).startswith("neural-bc-1")
            or row.get("run_name") == "neural-short-1-remainder"
        )
        if isinstance(actual_before, Mapping):
            if abs(
                float(actual_before.get("total", 0.0))
                + float((remaining or {}).get("total", 0.0))
                - float(budget.get("grand_total_seconds", -1.0))
            ) > 1e-6:
                budget_checks.append("预算 grand_total_seconds 不等于已发生 + 剩余")
            budget_report["actual_before_formal_seconds"] = float(
                actual_before.get("total", 0.0)
            )
            if abs(
                float(actual_before.get("ledger_committed_seconds_including_ticket03_attempts_and_ticket04_short", -1.0))
                - pre_formal_ledger_seconds
            ) > 1e-6:
                budget_checks.append("预算 ticket03/short 账本秒数不等于逐条账本之和")
            if abs(
                float(actual_before.get("total", 0.0))
                - (
                    pre_formal_ledger_seconds
                    + early_seconds
                    + 300.0
                )
            ) > 1e-6:
                budget_checks.append("预算已发生小计不等于账本 + 早测 + 数值微基准")
        else:
            budget_checks.append("预算缺 actual_before_formal")
        if isinstance(remaining, Mapping) and isinstance(measured, Mapping):
            independent_projection = (
                pre_formal_ledger_seconds
                + early_seconds
                + 300.0
                + 54_552 * measured_rates["B"]
                + 19_048 * measured_rates["C"]
                + float(remaining.get("ppo_decisions", 0.0))
                * float(measured.get("ppo_cache_seconds_per_row", 0.0))
                + float(remaining.get("ppo_decisions", 0.0))
                * 4
                * float(measured.get("ppo_update_seconds_per_row_epoch", 0.0))
                + 2
                * 1_276
                * float(measured.get("aux_seconds_per_batch_from_BC_plus_actual", 0.0))
                + float(remaining.get("checkpoint_snapshot_seconds", 0.0))
                + float(remaining.get("reserve_seconds", 0.0))
            )
            budget_report["independent_projection_seconds"] = independent_projection
            budget_report["plan_reserve_seconds"] = float(
                remaining.get("reserve_seconds", 0.0)
            )
            if abs(independent_projection - float(budget.get("grand_total_seconds", -1.0))) > 1e-6:
                budget_checks.append(
                    "独立按 A/B/C + 实测 cache/update/aux/checkpoint + reserve 复算"
                    " 与预算 grand_total_seconds 不符"
                )
            if independent_projection > 86_400.0:
                budget_checks.append("独立 24h 投影超过 86,400 秒")
        if float(budget.get("grand_total_seconds", 0.0)) > 86_400.0:
            budget_checks.append("预算 grand_total_seconds 超过 86,400")
        budget_report["ticket04_budget"] = {
            "grand_total_seconds": budget.get("grand_total_seconds"),
            "budget_seconds": budget.get("budget_seconds"),
            "valid": not budget_checks,
            "errors": budget_checks,
        }
        blocking.extend(budget_checks)
    budget_report["verified"] = not budget_checks
    warnings.append(
        f"正式 A/B/C 实际分派 A={actual_groups['A']:,} B={actual_groups['B']:,} "
        f"C={actual_groups['C']:,}（计划 12,000 / 56,552 / 19,048），"
        "差异来自由局 seed 决定的 B/C 对手混合；总正式局数仍为 87,600，"
        "预算按实际分派重算，不影响主判据。"
    )

    # --- 训练数据 schema / 可见快照重编码 / 特征缓存 ---------------------
    from sgs_neural import features as feature_module

    schema_errors: list[str] = []
    expected_encoder = feature_module.FEATURE_ENCODER_SHA
    expected_schema = feature_module.FEATURE_SCHEMA_SHA
    if evidence["collection_manifest"]["sha256"] != EXPECTED_COLLECTION_MANIFEST_SHA256:
        schema_errors.append("collection manifest sha 与冻结值不符")
    if evidence["train_cache_manifest"]["sha256"] != EXPECTED_TRAIN_CACHE_MANIFEST_SHA256:
        schema_errors.append("train cache manifest sha 与冻结值不符")
    collection_batch = collection_manifest.get("batch", {})
    if collection_batch.get("name") != "neural-bc-1":
        schema_errors.append("collection batch 不是 neural-bc-1")
    if collection_batch.get("sha256") != EXPECTED_SEED_BATCH_SHA256["neural-bc-1"]:
        schema_errors.append("collection batch sha 与种子批不符")
    if collection_manifest.get("total_games") != 12_000:
        schema_errors.append("collection total_games != 12,000")
    if collection_manifest.get("code", {}).get("commit") != EXPECTED_TICKET03_COMMIT:
        schema_errors.append("collection code commit 不符")
    if collection_manifest.get("code", {}).get("dirty") is not False:
        schema_errors.append("collection code dirty 不是 false")
    collection_feature = collection_manifest.get("feature", {})
    if (
        collection_feature.get("encoder_sha256") != expected_encoder
        or collection_feature.get("schema_sha256") != expected_schema
        or collection_feature.get("snapshot_schema_version") != 2
    ):
        schema_errors.append("collection feature encoder / schema / snapshot version 不符")
    quality_ref = collection_manifest.get("quality_reference", {})
    if (
        quality_ref.get("executions") != 2_000
        or quality_ref.get("deals") != 1_000
        or quality_ref.get("source_batch") != "neural-bc-1"
        or quality_ref.get("subset") != "quality"
    ):
        schema_errors.append("collection quality_reference 的 2,000 局参照登记不符")
    cache_checks: dict[str, Any] = {}
    for split, manifest in cache_manifests.items():
        cache_root = bc_run / "cache" / split
        split_errors: list[str] = []
        if manifest.get("source", {}).get("collection_manifest_sha256") != (
            evidence["collection_manifest"]["sha256"]
        ):
            split_errors.append("cache source.collection_manifest_sha256 不符")
        if manifest.get("code", {}).get("commit") != EXPECTED_TICKET03_COMMIT:
            split_errors.append("cache code commit 不符")
        if manifest.get("code", {}).get("dirty") is not False:
            split_errors.append("cache code dirty 不是 false")
        feature_meta = manifest.get("feature", {})
        if (
            feature_meta.get("encoder_sha256") != expected_encoder
            or feature_meta.get("schema_sha256") != expected_schema
            or feature_meta.get("state_dim") != 1_847
            or feature_meta.get("action_dim") != 254
        ):
            split_errors.append("cache feature 维度 / 编码器 shas 不符")
        expected_split_seed = collection_manifest.get("splits", {}).get(split, {}).get(
            "seed_sha256"
        )
        if manifest.get("source", {}).get("split_seed_sha256") != expected_split_seed:
            split_errors.append("cache source.split_seed_sha256 不符")
        source_shards = manifest.get("source", {}).get("shards", [])
        for entry in source_shards:
            if not str(entry.get("path", "")).startswith("snapshots/"):
                split_errors.append("训练来源不是可见快照 shard")
                break
        file_errors: list[str] = []
        for key, entry in (manifest.get("files") or {}).items():
            path = cache_root / str(entry.get("path", ""))
            if not path.is_file():
                file_errors.append(f"缺缓存文件 {key}")
                continue
            if path.stat().st_size != int(entry.get("bytes", -1)):
                file_errors.append(f"缓存文件 {key} 字节数与 manifest 不符")
        split_errors.extend(file_errors)
        sample = verify_feature_cache_sample(
            bc_run / "collection",
            cache_root,
            split,
            sample_per_shard=feature_cache_sample_per_shard,
        )
        if not sample["valid"]:
            split_errors.extend(sample["errors"][:20])
        cache_checks[split] = {
            "valid": not split_errors,
            "errors": split_errors,
            "rows": manifest.get("rows"),
            "candidates": manifest.get("candidates"),
            "sample": {
                key: sample[key]
                for key in (
                    "valid",
                    "sampled_shards",
                    "sampled_decisions",
                    "state_matches",
                    "action_matches",
                    "action_count",
                    "snapshot_schema",
                )
            },
        }
        schema_errors.extend(f"{split}: {message}" for message in split_errors)
    schema_report = {
        "valid": not schema_errors,
        "errors": schema_errors,
        "collection": {
            "batch": collection_batch,
            "total_games": collection_manifest.get("total_games"),
            "total_candidates": collection_manifest.get("total_candidates"),
            "feature": collection_feature,
            "quality_reference": quality_ref,
        },
        "caches": cache_checks,
        "feature_encoder_sha256": expected_encoder,
        "feature_schema_sha256": expected_schema,
        "training_source": "snapshots/*.jsonl（可见查询快照），不是默认 QueryRecord 序列化",
        "exclude_fields_checked": sorted(_REQUIRED_BODY_FIELDS),
        "forbidden_fields_checked": sorted(_FORBIDDEN_BODY_KEYS),
        "note": (
            "按每个分片抽前 N 条决策独立重编码（不是全量）；快照全量 schema 由现有"
            " load_snapshot 校验，抽取样本另核对 exclude 字段、候选 / 状态特征与缓存字节。"
        ),
    }
    blocking.extend(schema_errors)
    limitations.append(
        "可见快照重编码按每个分片抽样（train/val 各 "
        f"{feature_cache_sample_per_shard} 条/片），未声称对 359,055 条决策全量重放。"
    )

    # --- 登记表 / 重复执行 / 归档扫描 --------------------------------------
    registry_records = scan_registry_records(base)
    registry_audit = audit_registry_records(registry_records)
    if not registry_audit["valid"]:
        blocking.extend(registry_audit["errors"])
    final_registry = [
        record for record in registry_records if record.get("run_id") == "neural-final-eval"
    ]
    direct_registry = [
        record for record in registry_records if record.get("run_id") == "neural-direct-eval"
    ]
    if not final_registry or not direct_registry:
        blocking.append("登记表缺最终批或直接交锋记录")
    for label, records in (
        ("final", final_registry),
        ("direct", direct_registry),
    ):
        if records:
            for record in records:
                if record.get("status") != "completed":
                    blocking.append(f"{label} registry status 非 completed")
                    break
                if record.get("replicate") is not False or record.get("primary") is not True:
                    blocking.append(f"{label} registry primary/replicate 标记非法")
                    break
    if registry_audit.get("replicate_records"):
        blocking.append("登记表含 replicate 记录")
    expected_registry_run_ids = {
        "neural-short-1-remainder",
        "neural-dev-baseline",
        "neural-ppo-1",
        "neural-ppo-2",
        "neural-final-eval",
        "neural-direct-eval",
    }
    for line in ("ppo-1", "ppo-2"):
        expected_registry_run_ids.update(
            f"dev-{line}-{checkpoint // 1_000:05d}"
            for checkpoint in EXPECTED_DEV_CHECKPOINT_GAMES
        )
    actual_registry_run_ids = {
        str(record.get("run_id"))
        for record in registry_records
        if isinstance(record, Mapping)
    }
    unexpected_runs = sorted(actual_registry_run_ids - expected_registry_run_ids)
    missing_runs = sorted(expected_registry_run_ids - actual_registry_run_ids)
    if unexpected_runs:
        blocking.append(f"发现额外的运行登记（可能已追加训练 / 补测）：{unexpected_runs}")
    if missing_runs:
        blocking.append(f"缺少预期运行登记：{missing_runs}")
    games_files = sorted(runs.rglob("games.jsonl"))
    duplicate_game_files = duplicate_file_digests(games_files)
    if duplicate_game_files:
        blocking.append(
            f"发现内容完全相同的 games.jsonl：{list(duplicate_game_files.values())[:2]}"
        )
    registry_report = {
        "valid": registry_audit["valid"] and not duplicate_game_files,
        "audit": registry_audit,
        "records": len(registry_records),
        "unique_runs": registry_audit["unique_runs"],
        "scanned_root": str(base),
        "archive_scan_note": "递归扫描整个研究根（含归档 / 其他工作目录）中的 run-registry.json",
        "duplicate_games_files": duplicate_game_files,
        "games_files_scanned": len(games_files),
        "expected_run_ids": sorted(expected_registry_run_ids),
        "unexpected_run_ids": unexpected_runs,
        "missing_run_ids": missing_runs,
    }

    # --- 与票 05 停点 B 的摘要 / 账本 / 成本交叉核对 ----------------------
    stop_b_report: dict[str, Any] | None = None
    if stop_b is None:
        warnings.append("缺少 ticket05-stop-b/stop-b.json；未做票 05 报告正文交叉核对")
    else:
        stop_b_errors: list[str] = []

        def stop_b_check(condition: bool, message: str) -> None:
            if not condition:
                stop_b_errors.append(message)

        def file_with_sha(
            root: Path, digest: Any, *, recursive: bool = False
        ) -> str | None:
            if not isinstance(digest, str) or not root.exists():
                return None
            iterator = root.rglob("*") if recursive else root.iterdir()
            for candidate in iterator:
                if candidate.is_file() and sha256_file(candidate) == digest:
                    return str(candidate)
            return None

        def aggregate(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
            return {
                "attempts": len(records),
                "started": sum(int(row.get("games_started", 0)) for row in records),
                "completed": sum(int(row.get("games_completed", 0)) for row in records),
                "wall": sum(float(row.get("wall_seconds", 0.0)) for row in records),
                "worker": sum(float(row.get("worker_seconds", 0.0)) for row in records),
                "max_parent": max(
                    (
                        float(row.get("max_parent_rss_mib", 0.0))
                        for row in records
                        if row.get("max_parent_rss_mib") is not None
                    ),
                    default=0.0,
                ),
                "max_worker": max(
                    (
                        float(row.get("peak_rss_worker_mib", 0.0))
                        for row in records
                        if row.get("peak_rss_worker_mib") is not None
                    ),
                    default=0.0,
                ),
            }

        stop_b_check(stop_b.get("commit") == EXPECTED_TICKET05_COMMIT, "stop-B commit 不符")
        stop_b_weights = stop_b.get("weights")
        expected_weights = {
            "ppo-1": EXPECTED_PPO1_BEST_WEIGHTS_SHA256,
            "ppo-2": EXPECTED_PPO2_BEST_WEIGHTS_SHA256,
            "bc": EXPECTED_BC_WEIGHTS_SHA256,
            "bc_plus": EXPECTED_BC_PLUS_WEIGHTS_SHA256,
        }
        stop_b_check(stop_b_weights == expected_weights, "stop-B weights 与冻结模型不符")
        stop_b_run_order = evidence.get("formal_run_order", {}).get("sha256")
        stop_b_check(
            stop_b.get("run_order_sha256") == stop_b_run_order,
            "stop-B run_order_sha256 与运行单落盘不符",
        )
        stop_b_check(
            stop_b_run_order == EXPECTED_RUN_ORDER_SHA256,
            "运行单 sha 与冻结值不符",
        )
        auth_match = file_with_sha(
            base / "authorizations" / "ticket05",
            stop_b.get("auth_sha256"),
            recursive=True,
        )
        log_match = file_with_sha(
            runs / "ticket05-logs", stop_b.get("log_sha256"), recursive=False
        )
        stop_b_check(auth_match is not None, "stop-B 授权摘要找不到对应落盘文件")
        stop_b_check(log_match is not None, "stop-B 日志摘要找不到对应落盘文件")
        stage_a = stop_a_external_verification(
            stop_b.get("stage_A_sha256"), stop_a_file
        )
        if stage_a["status"] in {"mismatch", "missing_file", "missing_expected"}:
            stop_b_errors.append(
                f"stop-A 外部文件核验未通过：{stage_a['label']}；{stage_a['error']}"
            )
        elif stage_a["status"] == "tool_not_verified":
            limitations.append(
                "stop-B 的 stage_A_sha256 未传入独立文件，工具未核验；"
                "停点 A 的选择已由两份 line manifest 与开发原始行复算。"
            )
        # final / direct 摘要与账本哈希。
        for label, report_dir, block in (
            ("final", final_dir, stop_b.get("final", {})),
            ("direct", direct_dir, stop_b.get("direct", {})),
        ):
            if not isinstance(block, Mapping):
                stop_b_errors.append(f"stop-B {label} 不是对象")
                continue
            games_evidence = evidence[f"{label}_games"]["sha256"]
            report_evidence = evidence[f"{label}_report"]["sha256"]
            attempt_sha = next(
                (
                    entry["sha256"]
                    for entry in attempt_records
                    if entry.get("stage") == label and entry.get("status") == "completed"
                ),
                None,
            )
            stop_b_check(
                block.get("games_sha256") == games_evidence,
                f"stop-B {label} games_sha256 不符",
            )
            stop_b_check(
                block.get("report_sha256") == report_evidence,
                f"stop-B {label} report_sha256 不符",
            )
            stop_b_check(
                block.get("ledger_sha256") == attempt_sha,
                f"stop-B {label} ledger_sha256 不符",
            )
            stop_b_check(
                block.get("games_completed") == block.get("expected_games"),
                f"stop-B {label} games_completed != expected_games",
            )
        stop_b_final = stop_b.get("final", {})
        stop_b_direct = stop_b.get("direct", {})
        final_summary_fields = (
            "n_deals",
            "arms",
            "bootstrap",
            "comparisons",
            "main_decision",
            "line_directions_pp",
            "role_risk",
            "position_risk",
            "outcome_counts",
            "resolution",
            "sensitivity_ticket03",
        )
        stop_b_errors.extend(
            f"final report: {item}"
            for item in compare_mappings(
                {key: final_report.get("summary", {}).get(key) for key in final_summary_fields},
                {key: stop_b_final.get("summary", {}).get(key) for key in final_summary_fields},
            )
        )
        stop_b_errors.extend(
            f"direct report: {item}"
            for item in compare_mappings(
                direct_report.get("summary"), stop_b_direct.get("summary")
            )
        )
        stop_b_check(
            stop_b_final.get("positions")
            == {
                name: group.get("n")
                for name, group in final_recomputed["position_risk"]["groups"].items()
            },
            "stop-B final positions 与逐副重算不符",
        )
        prior = stop_b.get("prior", {})
        if isinstance(prior, Mapping):
            prior_ref = prior.get("ref", {})
            if isinstance(prior_ref, Mapping):
                stop_b_errors.extend(
                    f"prior.ref: {item}"
                    for item in compare_mappings(
                        {
                            key: reference.get("summary", {}).get(key)
                            for key in (
                                "n_deals",
                                "comparisons",
                                "guardrail",
                                "outcome_counts",
                            )
                        },
                        {
                            key: prior_ref.get(key)
                            for key in (
                                "n_deals",
                                "comparisons",
                                "guardrail",
                                "outcome_counts",
                            )
                        },
                    )
                )
            prior_training = prior.get("training", {})
            for line in ("ppo-1", "ppo-2"):
                reported = (
                    prior_training.get(line, {})
                    if isinstance(prior_training, Mapping)
                    else {}
                )
                expected_training = training_lines[line]["training"]
                stop_b_check(
                    reported.get("best") == line_manifests[line].get("best_checkpoint"),
                    f"prior.training[{line}].best 不符",
                )
                stop_b_check(
                    reported.get("n") == expected_training.get("groups"),
                    f"prior.training[{line}].n 不符",
                )
                stop_b_check(
                    reported.get("manifest_sha256")
                    == evidence[f"{line}_line_manifest"]["sha256"],
                    f"prior.training[{line}].manifest_sha256 不符",
                )
            stop_b_check(
                prior.get("class_games") == actual_groups,
                "stop-B prior.class_games 与实际分组不符",
            )
            stop_b_check(
                prior.get("short")
                == {group: short_total_groups[group]["total"] for group in ("A", "B", "C")},
                "stop-B prior.short 与 64+448 分组不符",
            )
            serial_projection = sum(
                actual_groups[group] * measured_rates[group] for group in ("A", "B", "C")
            ) + sum(
                short_total_groups[group]["total"] * measured_rates[group]
                for group in ("A", "B", "C")
            )
            stop_b_check(
                abs(
                    float(prior.get("serial_games_projection", -1.0))
                    - serial_projection
                )
                <= 1e-6,
                "stop-B prior.serial_games_projection 与实测单价复算不符",
            )
        # 成本表（B 在票 05 是停点 B 的 final + direct，不是 A/B/C 的单神经组 B）。
        cost = stop_b.get("cost", {})
        failed_aggregate = aggregate(failed_attempts)
        completed_aggregate = aggregate(completed_attempts)
        all_aggregate = aggregate(attempts)
        stop_b_stages = [
            row
            for row in completed_attempts
            if row.get("stage") in ("final", "direct")
        ]
        stop_b_stage_aggregate = aggregate(stop_b_stages)
        cost_expectations = {
            "all_ledger": all_aggregate,
            "failed": failed_aggregate,
            "success": completed_aggregate,
            "B": stop_b_stage_aggregate,
        }
        for key, expected in cost_expectations.items():
            actual = cost.get(key, {}) if isinstance(cost, Mapping) else {}
            mapping = {
                "attempts": "attempts",
                "started": "started",
                "completed": "completed",
                "wall": "wall",
                "worker": "worker",
                "max_parent": "max_parent",
                "max_worker": "max_worker",
            }
            for sb_key, expected_key in mapping.items():
                stop_b_check(
                    abs(float(actual.get(sb_key, -1.0)) - float(expected[expected_key])) <= 1e-6,
                    f"cost.{key}.{sb_key} 不符",
                )
        stop_b_check(
            abs(float(cost.get("charged", -1.0)) - float(ledger_summary["charged_seconds"])) <= 1e-6,
            "cost.charged 不符",
        )
        stop_b_check(
            abs(
                float(cost.get("remaining", -1.0))
                - (86_400.0 - float(ledger_summary["charged_seconds"]))
            )
            <= 1e-6,
            "cost.remaining 不符",
        )
        stop_b_check(cost.get("early_seconds") == early_seconds, "cost.early_seconds 不符")
        stop_b_check(cost.get("reserve_seconds") == 300.0, "cost.reserve_seconds 不符")
        # stop-B 的 25 条账本索引逐条对 sha，且集合必须等于实际落账文件。
        stop_b_ledger = stop_b.get("ledger", [])
        reported_paths: dict[str, str] = {}
        if isinstance(stop_b_ledger, list):
            for entry in stop_b_ledger:
                if not isinstance(entry, Mapping):
                    stop_b_errors.append("stop-B ledger 项不是对象")
                    continue
                relative = str(entry.get("path", ""))
                target = base / relative
                if not target.is_file():
                    stop_b_errors.append(f"stop-B ledger 文件缺失：{relative}")
                    continue
                actual_sha = sha256_file(target)
                if actual_sha != entry.get("sha256"):
                    stop_b_errors.append(f"stop-B ledger sha 不符：{relative}")
                reported_paths[relative] = actual_sha
        actual_paths = {entry["path"]: entry["sha256"] for entry in attempt_records}
        if set(reported_paths) != set(actual_paths):
            stop_b_errors.append("stop-B ledger 路径集合与实际账本不一致")
        stop_b_report = {
            "valid": not stop_b_errors,
            "errors": stop_b_errors,
            "auth_file": auth_match,
            "log_file": log_match,
            "stage_A_sha256_verified": stage_a["verified"],
            "stage_A_sha256_verification": stage_a["label"],
            "stage_A_sha256_status": stage_a["status"],
            "stage_A_external_file": stage_a["file"],
            "stage_A_external_sha256": stage_a["actual_sha256"],
            "serial_games_projection": sum(
                actual_groups[group] * measured_rates[group] for group in ("A", "B", "C")
            )
            + sum(
                short_total_groups[group]["total"] * measured_rates[group]
                for group in ("A", "B", "C")
            ),
        }
        blocking.extend(stop_b_errors)

    # --- 报告与继续 / 停止建议 ---------------------------------------------
    consistency_ok = not blocking
    decision = final_recomputed["main_decision"]
    if not consistency_ok:
        verdict = "stop_invalid"
        recommendation = {
            "status": "stop_data_or_consistency_failure",
            "headline": "复核发现阻断项，停止扩展并先解决数据 / 一致性问题",
            "additional_training_games": 0,
            "add_complex_generals": False,
            "note": "不补样、不改门槛、不覆盖原始产物；先交异常报告给用户裁定。",
        }
    elif decision["status"] == "guardrail_triggered":
        verdict = "recomputed_guardrail_triggered"
        recommendation = {
            "status": "control_precondition_failed",
            "headline": "BC+ guardrail 触发；控制前提失败，停止扩展，不追加训练局数",
            "additional_training_games": 0,
            "add_complex_generals": False,
            "note": "不得给出技术可行判词；保留完整负结果并交用户裁定。",
        }
    elif decision["status"] == "technically_feasible":
        verdict = "recomputed_technically_feasible"
        recommendation = {
            "status": "technically_feasible",
            "headline": "两个共同主判据与两线方向均成立；但本票只做复算，不启动新试点",
            "additional_training_games": 0,
            "add_complex_generals": False,
            "note": "是否另签简单武将试点由用户决定；本票不追加局数、不加入复杂武将。",
        }
    else:
        verdict = "recomputed_criteria_not_met"
        recommendation = {
            "status": "criteria_not_met_stop_expansion",
            "headline": "未达门槛：保留完整负结果，停止扩展；暂不追加训练局数、不加入复杂武将",
            "additional_training_games": 0,
            "add_complex_generals": False,
            "note": (
                "相对 BC 与相对 BC+ 两个共同主判据未同时成立；两条线方向虽为正，"
                "不能把收益归因于胜负训练。按预注册判读表停止扩展并复盘，"
                "不追加样本、不改门槛、不换最终模型；是否另立新票由用户决定。"
            ),
        }
    recommendation["basis"] = {
        "n_deals": final_recomputed["n_deals"],
        "ppo_minus_bc": final_recomputed["comparisons"]["ppo_minus_bc"],
        "ppo_minus_bc_plus": final_recomputed["comparisons"]["ppo_minus_bc_plus"],
        "line_directions_pp": final_recomputed["line_directions_pp"],
        "main_decision": decision,
        "bc_plus_guardrail": reference_recomputed["guardrail"],
        "direct": direct_recomputed["lines"],
        "two_common_primary_criteria": 2,
        "multiplicity_correction": "none",
        "scope": (
            "标准白板三人斗地主；4,096 副最终共同对手；没有新增训练、没有加入武将、"
            "没有产品 AI / 版本 / 权限改动。"
        ),
    }

    # 占位：由调用方写报告 / 摘要 / sha；本函数不写原始目录。
    report = {
        "kind": "ai_neural_ticket06_recompute_report",
        "schema_version": 1,
        "generated_utc": datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat(),
        "inputs": {
            "root": str(base),
            "repo_root": str(repo),
            "runs": str(runs),
            "ledger": str(ledger_root),
            "registry": str(registry_root),
        },
        "evidence": evidence,
        "seed_audit": seed_audit,
        "guardrail_precondition": guardrail_precondition,
        "reference": {
            "recomputed": reference_recomputed,
            **{"guardrail": reference_recomputed["guardrail"]},
        },
        "final": {
            "recomputed": final_recomputed,
            "models": final_models,
        },
        "direct": {
            "recomputed": direct_recomputed,
            "models": direct_models,
            "audit": {
                "valid": not direct_errors,
                "errors": direct_errors,
                "expected_games": 2_048,
                "per_line_games": 1_024,
                "deals_per_line": 512,
                "farmer_positions_balanced": not any(
                    "位置不均衡" in item for item in direct_errors
                ),
            },
        },
        "bc_training": {
            "valid": not bc_audit_errors,
            "errors": bc_audit_errors,
            "bc_hyperparameters": bc_training.get("hyperparameters"),
            "bc_plus_hyperparameters": bc_plus_training.get("hyperparameters"),
            "bc_stopped_by": bc_training.get("stopped_by"),
            "bc_best_epoch": bc_training.get("best_epoch"),
            "bc_epochs_run": bc_training.get("epochs_run"),
            "bc_plus_updates": bc_plus_training.get("updates"),
            "bc_plus_schedule": bc_plus_schedule,
        },
        "value_diagnostics": value_diagnostics,
        "value_diagnostics_check": {
            "valid": not value_diagnostics_errors,
            "errors": value_diagnostics_errors,
            "note": "价值头诊断只作辅助、不设门、不参与选模或判读。",
        },
        "model_checks": model_checks,
        "training_lines": training_lines,
        "line_environment_difference": env_difference,
        "timeline": timeline,
        "ledger": ledger_report,
        "budget": budget_report,
        "data_schema": schema_report,
        "registry": registry_report,
        "stop_b_cross_check": stop_b_report,
        "blocking_errors": blocking,
        "warnings": warnings,
        "limitations": limitations,
        "recommendation": recommendation,
        "verdict": verdict,
        "consistency_valid": consistency_ok,
    }
    return report


def _pp(value: Any, ci: Any = None) -> str:
    number = float(value)
    if ci is None:
        return f"{number:+.2f}"
    lower, upper = float(ci[0]), float(ci[1])
    return f"{number:+.2f} [{lower:+.2f}, {upper:+.2f}]"


def render_summary_markdown(report: Mapping[str, Any]) -> str:
    """把可复算 JSON 报告压成给用户看的中文摘要；不改变判定。"""
    final = report["final"]["recomputed"]
    direct = report["direct"]["recomputed"]
    reference = report["reference"]["recomputed"]
    recommendation = report["recommendation"]
    lines: list[str] = []
    lines.append("# ai-neural-pilot 票 06：独立复算摘要")
    lines.append("")
    lines.append(f"- 生成时间：{report['generated_utc']}")
    lines.append(
        "- 结果范围：最终共同对手 4,096 副 × 4 臂 + 直接交锋 512 副 × 2 线 × 2 局；"
        "票 03 的 1,000 副 BC / BC+ / 全 v16 配对参照。"
    )
    lines.append(
        f"- 与票 05 原始产物的一致性：{'通过' if report['consistency_valid'] else '未通过'}"
        f"（阻断项 {len(report['blocking_errors'])} 条）。"
    )
    lines.append(f"- 判读：**{recommendation['headline']}**")
    lines.append("")
    lines.append(
        "> 本票只读复核。未追加训练局数，未改模型、参数、门槛或种子，未加入"
        "（复杂或简单）武将，未改产品 AI / 版本 / 发布流程。"
    )
    lines.append("")
    lines.append("## 1. 最终共同对手（主判据）")
    lines.append("")
    lines.append("| 版本 | 胜 | 负 | 平 | 胜值 % |")
    lines.append("|---|---:|---:|---:|---:|")
    for arm in FINAL_ARMS:
        counts = final["outcome_counts"].get(arm, {})
        lines.append(
            f"| {arm} | {counts.get('win', 0)} | {counts.get('loss', 0)} | "
            f"{counts.get('draw', 0)} | {final['arm_values_pp'][arm]:.3f} |"
        )
    lines.append("")
    lines.append(
        "合法平局留在分母、值为 0；错误 / 超时 / 未终局不是平局。"
        f"本次四臂合法平局数：{final['legal_draws']}，分母均为 {final['legal_draw_denominator']}。"
    )
    lines.append("")
    lines.append("| 配对差 | 点估计 / 百分点 | 双侧 95% 区间 |")
    lines.append("|---|---:|---:|")
    for key in (
        "ppo_minus_bc",
        "ppo_minus_bc_plus",
        "ppo-1_minus_bc",
        "ppo-2_minus_bc",
        "ppo-1_minus_bc_plus",
        "ppo-2_minus_bc_plus",
    ):
        item = final["comparisons"][key]
        lines.append(
            f"| {key} | {item['mean_pp']:+.3f} | "
            f"[{item['ci95_pp'][0]:+.3f}, {item['ci95_pp'][1]:+.3f}] |"
        )
    decision = final["main_decision"]
    lines.append("")
    lines.append(
        f"**两个共同主判据：{decision['status']}**（criteria_count=2，"
        f"多重性校正={decision['multiplicity_correction']}）。"
    )
    if report.get("guardrail_precondition", {}).get("valid"):
        lines.append(
            "- guardrail 时序：票 03 质量参照先于两条 PPO 线启动完成并冻结，"
            "最终报告保留同一 guardrail 状态；基准文件 sha 与冻结值一致。"
        )
    for reason in decision["reasons"]:
        lines.append(f"- {reason}")
    lines.append(
        f"- BC+ 控制 guardrail（票 03 质量参照，先于 PPO 冻结）："
        f"{reference['guardrail']['status']}；"
        f"BC+−BC 点估计 {reference['comparisons']['bc_plus_minus_bc']['mean_pp']:+.3f}pp，"
        f"95% 区间 "
        f"[{reference['comparisons']['bc_plus_minus_bc']['ci95_pp'][0]:+.3f}, "
        f"{reference['comparisons']['bc_plus_minus_bc']['ci95_pp'][1]:+.3f}]。它不是非劣检验。"
    )
    lines.append("")
    lines.append("### 角色 / 位置分层")
    lines.append("")
    lines.append("| 层 | 副数 | PPO−BC | PPO−BC+ | 风险 |")
    lines.append("|---|---:|---:|---:|---|")
    for field in ("role_risk", "position_risk"):
        for name, group in final[field]["groups"].items():
            a = group["comparisons"]["ppo_minus_bc"]
            b = group["comparisons"]["ppo_minus_bc_plus"]
            lines.append(
                f"| {field.split('_')[0]}:{name} | {group['n']} | "
                f"{_pp(a['mean_pp'], a['ci95_pp'])} | "
                f"{_pp(b['mean_pp'], b['ci95_pp'])} | "
                f"{'有' if group['risk'] else '无'} |"
            )
    lines.append("")
    lines.append("## 2. 直接交锋（补报，不替代主判据）")
    lines.append("")
    lines.append("| 线 | 副数 | PPO 胜率 | BC 胜率 | 配对差 |")
    lines.append("|---|---:|---:|---:|---:|")
    for line, result in direct["lines"].items():
        lines.append(
            f"| {line} | {result['n_deals']} | {_pp(result['mean_pp'], result['ci95_pp'])} | "
            f"{_pp(result['bc']['mean_pp'], result['bc']['ci95_pp'])} | "
            f"{_pp(result['paired']['mean_pp'], result['paired']['ci95_pp'])} |"
        )
    lines.append("")
    lines.append("直接交锋按副聚类（每副两局），不能替代共同对手的两个共同主判据。")
    lines.append("")
    lines.append("## 3. 票 03 配对参照")
    lines.append("")
    lines.append("| 比较 | 点估计 / 百分点 | 双侧 95% 区间 |")
    lines.append("|---|---:|---:|")
    for key in ("bc_minus_v16", "bc_plus_minus_v16", "bc_plus_minus_bc"):
        item = reference["comparisons"][key]
        lines.append(
            f"| {key} | {item['mean_pp']:+.3f} | "
            f"[{item['ci95_pp'][0]:+.3f}, {item['ci95_pp'][1]:+.3f}] |"
        )
    lines.append("")
    lines.append(
        "全部 v16 基线复用 12,000 局示范采集；BC / BC+ 各 1,000 局是新执行，"
        "合计 2,000 局，已计入 88,112 局计划。"
    )
    lines.append("")
    lines.append("## 4. 训练线 / 开发选模")
    lines.append("")
    lines.append("| 线 | 最佳开发检查点 | 实际 B / C 训练 | updates / aux | 环境 sha256 |")
    lines.append("|---|---:|---|---|---|")
    for line, item in report["training_lines"].items():
        training = item["training"]
        lines.append(
            f"| {line} | {item['development']['best_checkpoint']}k | "
            f"{training['groups']['B']} / {training['groups']['C']} | "
            f"{training['updates']} / {training['aux_updates']} | "
            f"{str(training['environment_sha256'])[:12]}… |"
        )
    lines.append("")
    for line, item in report["training_lines"].items():
        history = "，".join(
            f"{entry['checkpoint']}k {entry['mean_pp']:+.2f}"
            for entry in item["development"]["checkpoints"]
        )
        lines.append(f"- {line} 开发相对 BC：{history}。")
    lines.append(
        "- 两线各自 24,000 局训练、24 块、6 个开发检查点；环境除 line 字段外相同，"
        "但自 4,000 局起对手快照池分别为各自历史版本，因此不是同环境逐局配对。"
    )
    lines.append("")
    lines.append("## 5. 账本 / 资源 / 预算")
    lines.append("")
    accounting = report["ledger"]["accounting"]
    lines.append(
        f"- 计划官方 88,112 局（正式 87,600 + 短测 512）；"
        f"账本实际完成 {accounting['actual_ledger_completed']:,} 局"
        f"（正式 {accounting['formal_games']:,} + 短测账本 "
        f"{accounting['audit_short_games'] - accounting['short_test']['ticket02_early_games']:,}"
        f" + 失败 {accounting['failure_games']:,}）。"
    )
    lines.append(
        f"- 计入票 02 账外 64 局早测后，累计启动 {accounting['actual_all_started']:,}、"
        f"完成 {accounting['actual_all_completed']:,}；2,000 局 BC/BC+ 参照已含在正式账内。"
    )
    lines.append(
        f"- 失败尝试 {accounting['failure_games']} 局；重试尝试 "
        f"{accounting['retry_attempts']} 次（与正式 / 失败分列，不重复加总）；"
        f"重复验证 {accounting['duplicate_verification_games']} 局。"
    )
    summary = report["ledger"]["summary"]
    lines.append(
        f"- 账本墙钟 {summary['wall_seconds']:.2f}s；计入票 02 早测 31s 与数值微基准"
        f"预留 300s 后（1h 计划预留只计入投影，不是已发生墙钟）"
        f"{summary['charged_seconds']:.2f}s / 86,400s；worker 秒 "
        f"{summary['worker_seconds']:.2f}s；父 / worker 峰值 "
        f"{summary['max_parent_rss_mib']:.2f} / {summary['max_worker_rss_mib']:.2f} MiB；"
        f"D 盘剩余 {report['ledger']['disk']['free_bytes'] / (1024**3):.2f} GiB。"
    )
    budget = report["budget"]
    lines.append(
        f"- 正式 A/B/C 计划 12,000 / 56,552 / 19,048（C 含直接交锋 2,048）；"
        f"按 448 局短测分组单价复算，正式对局 "
        f"{budget['formal_plan']['formal_game_seconds'] / 3600:.2f}h。"
    )
    ticket04_budget = budget.get("ticket04_budget")
    if isinstance(ticket04_budget, Mapping):
        lines.append(
            f"- 票 04 保守预算 {float(ticket04_budget.get('grand_total_seconds', 0.0)):.2f}s / "
            f"86,400s：{'通过' if ticket04_budget.get('valid') else '未通过'}。"
        )
    lines.append(
        f"- 实际分派 A/B/C = {budget['observed']['groups']['A']:,} / "
        f"{budget['observed']['groups']['B']:,} / {budget['observed']['groups']['C']:,}；"
        "B/C 与计划差 ±1 局（PPO 对手混合实际分派），总正式局数不变。"
    )
    if report["budget"].get("training_bucket"):
        lines.append(
            "- 票 04 预算没有沿用 4h 固定训练桶；cache / update / aux / checkpoint "
            f"按实测替换（合计 "
            f"{report['budget']['training_bucket']['measured_cache_update_checkpoint_seconds']:.2f}s）。"
        )
    lines.append("")
    lines.append("## 6. 数据 / 快照 / 防重")
    lines.append("")
    data_schema = report["data_schema"]
    lines.append(
        f"- 可见查询快照重编码抽查：{data_schema['valid'] and '通过' or '未通过'}；"
        "每分片抽前 N 条，比较状态特征、动作特征、候选数与 teacher/chosen 映射。"
    )
    lines.append(
        f"- 特征编码器 {data_schema['feature_encoder_sha256'][:12]}…；"
        f"schema {data_schema['feature_schema_sha256'][:12]}…；"
        "训练缓存来源为 snapshots/*.jsonl，不是默认序列化。"
    )
    lines.append(
        "- 抽查发现：transform / designation / preactivations / public_history 等"
        " exclude 字段保留，处理区隐藏牌只以计数出现，禁止字段未出现在快照 body。"
    )
    lines.append(
        "- 价值头诊断（辅助、不设门）：逐局 value_stats 合并复算"
        f"{'通过' if report['value_diagnostics_check']['valid'] else '未通过'}；"
        f"overall Brier={report['value_diagnostics']['overall'].get('brier', float('nan')):.4f}，"
        f"ECE={report['value_diagnostics']['overall'].get('ece', float('nan')):.4f}。"
    )
    registry = report["registry"]
    lines.append(
        f"- 注册表递归扫描 {registry['records']} 条（{registry['unique_runs']} 个唯一运行）："
        f"{'通过' if registry['valid'] else '未通过'}；"
        f"games.jsonl 内容重复组 {len(registry['duplicate_games_files'])} 个。"
    )
    stop_b = report.get("stop_b_cross_check")
    if stop_b is not None:
        verification = stop_b.get("stage_A_sha256_verification", STOP_A_TOOL_NOT_VERIFIED)
        if stop_b.get("stage_A_sha256_verified"):
            stage_a_text = (
                f"stage_A 摘要已由外部文件复核（sha256={stop_b['stage_A_external_sha256']}），通过"
            )
        elif stop_b.get("stage_A_sha256_status") == "tool_not_verified":
            stage_a_text = (
                "stage_A 摘要未传入独立文件，工具未核验（停点 A 已由 line manifest 与开发原始行复算）"
            )
        else:
            stage_a_text = (
                f"stage_A 外部文件核验未通过：{verification}"
            )
        lines.append(
            f"- 与票 05 停点 B 报告 / 账本 / 成本交叉核对："
            f"{'通过' if stop_b['valid'] else '未通过'}；{stage_a_text}。"
        )
    lines.append("")
    lines.append("## 7. 异常、限制与未做")
    lines.append("")
    for warning in report["warnings"]:
        lines.append(f"- 提示：{warning}")
    for limitation in report["limitations"]:
        lines.append(f"- 限制：{limitation}")
    lines.append(
        "- 本票不重训、不调参、不改门槛、不补样、不选新模型、不替换产品 AI / 版本 / "
        "权重；价值头诊断已由逐局 value_stats 独立合并复算（辅助、不设门），"
        "不参与选模或主判据。"
    )
    lines.append("")
    lines.append("## 8. 建议")
    lines.append("")
    lines.append(f"**{recommendation['headline']}**")
    lines.append("")
    lines.append(recommendation["note"])
    lines.append("")
    lines.append("文件 SHA-256 见同目录 `report.json` 的 `evidence`，以及 CLI 输出的 `.sha256` 旁车文件。")
    lines.append("")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="ai-neural-pilot 票 06：只读复算票 05 产物并输出报告 / 摘要 / sha"
    )
    parser.add_argument(
        "--root",
        default="/mnt/d/sgs-neural/ai-neural-pilot",
        help="研究根（含 runs / ledger / registry）",
    )
    parser.add_argument(
        "--repo-root",
        default=str(REPO_ROOT),
        help="仓库根（读取 formal-run-order 与短测证据）",
    )
    parser.add_argument("--output", required=True, help="输出 report.json 路径")
    parser.add_argument("--summary-output", help="可选：输出中文摘要 markdown")
    parser.add_argument("--sha-output", help="可选：输出 report/summary 的 sha256 旁车文件")
    parser.add_argument(
        "--resamples",
        type=int,
        default=PAIRED_BOOTSTRAP_RESAMPLES,
        help="bootstrap 次数（默认 10,000）",
    )
    parser.add_argument(
        "--seed", type=int, default=PAIRED_BOOTSTRAP_SEED, help="bootstrap seed"
    )
    parser.add_argument(
        "--feature-cache-sample-per-shard",
        type=int,
        default=4,
        help="每个 BC 特征缓存分片抽样的决策条数",
    )
    parser.add_argument(
        "--stop-a-file",
        help="可选：外部停点 A 文件；传入时与 stop-B 的 stage_A_sha256 比对",
    )
    arguments = parser.parse_args(list(argv) if argv is not None else None)
    report = build_recompute_report(
        arguments.root,
        repo_root=arguments.repo_root,
        resamples=arguments.resamples,
        seed=arguments.seed,
        feature_cache_sample_per_shard=arguments.feature_cache_sample_per_shard,
        stop_a_file=arguments.stop_a_file,
    )
    report_path = Path(arguments.output).expanduser().resolve()
    atomic_write_json(report_path, report)
    report_sha = sha256_file(report_path)
    sha_lines = [f"{report_sha}  {report_path}"]
    summary_path = None
    if arguments.summary_output:
        summary_path = Path(arguments.summary_output).expanduser().resolve()
        summary = render_summary_markdown(report)
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(summary, encoding="utf-8")
        summary_sha = sha256_file(summary_path)
        sha_lines.append(f"{summary_sha}  {summary_path}")
    if arguments.sha_output:
        sha_path = Path(arguments.sha_output).expanduser().resolve()
        sha_path.parent.mkdir(parents=True, exist_ok=True)
        sha_path.write_text("\n".join(sha_lines) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "report": str(report_path),
                "report_sha256": report_sha,
                "summary": str(summary_path) if summary_path else None,
                "summary_sha256": (
                    sha256_file(summary_path) if summary_path else None
                ),
                "verdict": report["verdict"],
                "consistency_valid": report["consistency_valid"],
                "blocking_errors": len(report["blocking_errors"]),
                "recommendation": report["recommendation"]["status"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report["consistency_valid"] else 2


# ---------------------------------------------------------------------------
# 价值头诊断（辅助，不设门；逐局 value_stats 合并，不重训）
# ---------------------------------------------------------------------------


def _merge_value_stats(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    n = 0
    brier_sum = 0.0
    prediction_sum = 0.0
    label_sum = 0.0
    bin_counts: list[int] | None = None
    bin_prediction_sums: list[float] | None = None
    bin_label_sums: list[float] | None = None
    bins: int | None = None
    rows_with = 0
    rows_without = 0
    for index, row in enumerate(rows):
        stats = row.get("value_stats")
        if not isinstance(stats, Mapping):
            rows_without += 1
            continue
        rows_with += 1
        row_n = stats.get("n")
        if isinstance(row_n, bool) or not isinstance(row_n, int) or row_n < 0:
            raise RecomputeError(f"value_stats[{index}].n 非法：{row_n!r}")
        if row_n == 0:
            continue
        row_bins = stats.get("bins")
        if isinstance(row_bins, bool) or not isinstance(row_bins, int) or row_bins < 1:
            raise RecomputeError(f"value_stats[{index}].bins 非法")
        counts = stats.get("bin_counts")
        predictions = stats.get("bin_pred_sums")
        label = _require_numeric(stats.get("label"), label=f"value_stats[{index}].label")
        if not 0.0 <= label <= 1.0:
            raise RecomputeError(f"value_stats[{index}].label 越界：{label!r}")
        if (
            not isinstance(counts, Sequence)
            or not isinstance(predictions, Sequence)
            or len(counts) != row_bins
            or len(predictions) != row_bins
        ):
            raise RecomputeError(f"value_stats[{index}] 的 bin 序列不完整")
        if bins is None:
            bins = row_bins
            bin_counts = [0] * bins
            bin_prediction_sums = [0.0] * bins
            bin_label_sums = [0.0] * bins
        elif bins != row_bins:
            raise RecomputeError("value_stats 的 bins 不一致")
        assert bin_counts is not None and bin_prediction_sums is not None and bin_label_sums is not None
        for bucket in range(bins):
            count = counts[bucket]
            if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                raise RecomputeError(f"value_stats[{index}] 的 bin 计数非法")
            bucket_prediction_sum = _require_numeric(
                predictions[bucket], label=f"value_stats[{index}].bin_pred_sums[{bucket}]"
            )
            bin_counts[bucket] += count
            bin_prediction_sums[bucket] += bucket_prediction_sum
            bin_label_sums[bucket] += label * count
        n += row_n
        brier_sum += _require_numeric(
            stats.get("brier_sum"), label=f"value_stats[{index}].brier_sum"
        )
        prediction_sum += _require_numeric(
            stats.get("pred_sum"), label=f"value_stats[{index}].pred_sum"
        )
        label_sum += label * row_n
    if n == 0 or bins is None:
        return {
            "available": False,
            "bins": bins,
            "n": 0,
            "rows_with_value_stats": rows_with,
            "rows_without_value_stats": rows_without,
        }
    assert bin_counts is not None and bin_prediction_sums is not None and bin_label_sums is not None
    reliability = []
    ece = 0.0
    for bucket in range(bins):
        count = bin_counts[bucket]
        if not count:
            continue
        mean_prediction = bin_prediction_sums[bucket] / count
        mean_label = bin_label_sums[bucket] / count
        ece += count / n * abs(mean_prediction - mean_label)
        reliability.append(
            {
                "lo": bucket / bins,
                "hi": (bucket + 1) / bins,
                "count": count,
                "mean_probability": mean_prediction,
                "mean_label": mean_label,
            }
        )
    return {
        "available": True,
        "bins": bins,
        "n": n,
        "brier": brier_sum / n,
        "brier_score": brier_sum / n,
        "ece": ece,
        "mean_prediction": prediction_sum / n,
        "mean_label": label_sum / n,
        "reliability": reliability,
        "rows_with_value_stats": rows_with,
        "rows_without_value_stats": rows_without,
    }


def recompute_value_diagnostics(
    rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """独立合并逐局 value_stats（Brier / ECE）；这与胜负判定完全分离。"""
    if isinstance(rows, (str, bytes, bytearray)) or not isinstance(rows, Sequence):
        raise RecomputeError("rows 必须是逐局序列")
    by_role_values: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    by_position_values: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    by_arm: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        if not isinstance(row, Mapping):
            raise RecomputeError("rows 项必须是对象")
        role = row.get("role")
        position = row.get("position")
        arm = row.get("arm")
        if not all(isinstance(item, str) and item for item in (role, position, arm)):
            raise RecomputeError("逐局行缺少 role / position / arm")
        by_role_values[role].append(row)  # type: ignore[index]
        by_position_values[position].append(row)  # type: ignore[index]
        by_arm[arm].append(row)  # type: ignore[index]
    by_arm_report: dict[str, Any] = {}
    for arm, arm_rows in sorted(by_arm.items()):
        arm_roles: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        arm_positions: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        for row in arm_rows:
            arm_roles[str(row["role"])].append(row)
            arm_positions[str(row["position"])].append(row)
        by_arm_report[arm] = {
            "overall": _merge_value_stats(arm_rows),
            "by_role": {
                name: _merge_value_stats(group)
                for name, group in sorted(arm_roles.items())
            },
            "by_position": {
                name: _merge_value_stats(group)
                for name, group in sorted(arm_positions.items())
            },
        }
    return {
        "available": True,
        "overall": _merge_value_stats(rows),
        "by_role": {
            name: _merge_value_stats(group)
            for name, group in sorted(by_role_values.items())
        },
        "by_position": {
            name: _merge_value_stats(group)
            for name, group in sorted(by_position_values.items())
        },
        "by_arm_role": by_arm_report,
    }


if __name__ == "__main__":
    raise SystemExit(main())

"""ai-neural-pilot 票 04 的纯 Python 统计面（spec §4.5–§4.8、§6 的待签-07/11/12/15/18）。

本模块**只用标准库**：不 ``import numpy``、不 ``import torch``，也没有延迟 NumPy 路径。
门禁测试只 import 这个纯 Python 面；正式评测的数值计算（四臂共同重采样、bootstrap 区间、
角色风险、早停/选模与价值头诊断）都走这里，便于纯 Python 复算与审计。

口径（票 04 冻结）：

- 奖励：胜 +1 / 负 −1 / 合法平局 0；价值标签：胜 1 / 负 0 / 合法平局 0.5。
  **错误 / 超时 / 未终局不是平局**，一律 fail-closed。
- 配对 bootstrap：统计单位 = 副；每次按副编号有放回重采样，**所有臂共用同一组副索引**，
  比较为左臂减右臂；10,000 次、seed ``20261220``；双侧 95% 区间取 2.5 / 97.5 分位，
  线性插值；逐副差均值 ×100 为百分点。
- BC+ 控制 guardrail：BC+ 相对 BC 的点估计 ≤ −2pp 且 95% 上界 < 0 才触发；点估计为负但
  未触发只标“控制偏弱”。它**不是非劣检验**，不声称 BC+ 与 BC 等价。
- 两个共同主判据（相对 BC 与相对 BC+）同时成立、两线相对 BC 点估计皆为正；
  **不做多重性校正**。guardrail 触发时不得给“技术可行”判词；控制偏弱时不得作
  “排除继续模仿”的结论，须用户裁定。
- 开发选模：相对 BC 的逐副配对差均值，最高者胜、平分取较早；连续两个检查点低于当时
  历史最佳至少 5pp 则早停（最多 6 个检查点）。
"""

from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence
from typing import Any

__all__ = [
    "BC_PLUS_GUARDRAIL_PP",
    "EARLY_STOP_PP",
    "MAIN_MIN_IMPROVEMENT_PP",
    "MAX_DEV_CHECKPOINTS",
    "PAIRED_BOOTSTRAP_RESAMPLES",
    "PAIRED_BOOTSTRAP_SEED",
    "ROLE_RISK_PP",
    "CheckpointTracker",
    "StatsError",
    "early_stop_decision",
    "guardrail_decision",
    "main_decision",
    "outcome_indicator",
    "paired_bootstrap",
    "percentile",
    "reward",
    "role_risk_decision",
    "select_best_checkpoint",
    "value_diagnostics",
    "value_label",
]

PAIRED_BOOTSTRAP_SEED = 20261220
PAIRED_BOOTSTRAP_RESAMPLES = 10_000
MAIN_MIN_IMPROVEMENT_PP = 2.0
BC_PLUS_GUARDRAIL_PP = -2.0
EARLY_STOP_PP = -5.0
ROLE_RISK_PP = -2.0
MAX_DEV_CHECKPOINTS = 6

PAIRED_BOOTSTRAP_METHOD = "paired percentile bootstrap (linear interpolation)"

# 主判据比较键的同义写法（转小写、- 与空格转 _、+ 转 plus 后匹配）。
_PRIMARY_VS_BC_KEYS = (
    "ppo_minus_bc",
    "ppo_vs_bc",
    "mean_ppo_minus_bc",
    "ppo_mean_minus_bc",
    "avg_ppo_minus_bc",
    "ppo_avg_minus_bc",
    "average_ppo_minus_bc",
    "ppo_average_minus_bc",
    "mean_ppo_vs_bc",
    "ppo_mean_vs_bc",
    "primary_vs_bc",
    "primary_ppo_minus_bc",
    "relative_to_bc",
    "ppo_relative_to_bc",
    "vs_bc",
)
_PRIMARY_VS_BC_PLUS_KEYS = (
    "ppo_minus_bc_plus",
    "ppo_minus_bcplus",
    "ppo_vs_bc_plus",
    "ppo_vs_bcplus",
    "mean_ppo_minus_bc_plus",
    "mean_ppo_minus_bcplus",
    "ppo_mean_minus_bc_plus",
    "ppo_mean_minus_bcplus",
    "avg_ppo_minus_bc_plus",
    "avg_ppo_minus_bcplus",
    "ppo_avg_minus_bc_plus",
    "ppo_avg_minus_bcplus",
    "average_ppo_minus_bc_plus",
    "average_ppo_minus_bcplus",
    "ppo_average_minus_bc_plus",
    "ppo_average_minus_bcplus",
    "mean_ppo_vs_bc_plus",
    "mean_ppo_vs_bcplus",
    "ppo_mean_vs_bc_plus",
    "ppo_mean_vs_bcplus",
    "primary_vs_bc_plus",
    "primary_vs_bcplus",
    "primary_ppo_minus_bc_plus",
    "primary_ppo_minus_bcplus",
    "relative_to_bc_plus",
    "ppo_relative_to_bc_plus",
    "vs_bc_plus",
)


class StatsError(RuntimeError):
    """统计 / 决策输入非法或数据无效（fail-closed）。"""


_OUTCOME_INDICATORS = {"win": 1, "loss": 0, "draw": 0}
_VALUE_LABELS = {"win": 1.0, "loss": 0.0, "draw": 0.5}
_REWARDS = {"win": 1.0, "loss": -1.0, "draw": 0.0}


def _require_outcome_label(label: Any, *, purpose: str) -> str:
    if not isinstance(label, str) or label not in _OUTCOME_INDICATORS:
        raise StatsError(
            f"{purpose} 终局标签非法：{label!r}（error/timeout/unfinished 不是平局）"
        )
    return label


def outcome_indicator(label: str) -> int:
    """终局标签 → 胜指示值：胜 1，负 / 合法平局 0；错误 / 超时 / 未知一律抛错。"""
    return _OUTCOME_INDICATORS[_require_outcome_label(label, purpose="outcome_indicator")]


def value_label(label: str) -> float:
    """终局标签 → 价值目标：胜 1.0，负 0.0，合法平局 0.5；错误 / 超时不是平局。"""
    return _VALUE_LABELS[_require_outcome_label(label, purpose="value_label")]


def reward(label: str) -> float:
    """终局标签 → PPO 奖励：胜 +1.0，负 −1.0，合法平局 0.0；错误 / 超时不是平局。"""
    return _REWARDS[_require_outcome_label(label, purpose="reward")]


def _require_numeric(value: Any, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StatsError(f"{label} 必须是数值：{value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise StatsError(f"{label} 必须是有限数值：{value!r}")
    return number


def _require_numeric_sequence(values: Any, *, label: str) -> tuple[float, ...]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise StatsError(f"{label} 必须是数值序列")
    return tuple(
        _require_numeric(item, label=f"{label}[{index}]")
        for index, item in enumerate(values)
    )


def percentile(sorted_values: Sequence[float], probability: float) -> float:
    """线性插值分位数；``sorted_values`` 必须已升序排列（否则 fail-closed）。"""
    values = _require_numeric_sequence(sorted_values, label="sorted_values")
    if not values:
        raise StatsError("percentile 的样本为空")
    for index in range(1, len(values)):
        if values[index] < values[index - 1]:
            raise StatsError(
                f"percentile 的 sorted_values 必须升序：index {index} "
                f"({values[index - 1]!r} > {values[index]!r})"
            )
    probability_value = _require_numeric(probability, label="probability")
    if not 0.0 <= probability_value <= 1.0:
        raise StatsError(f"probability 越界：{probability!r}")
    if len(values) == 1:
        return values[0]
    position = (len(values) - 1) * probability_value
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return values[lower]
    fraction = position - lower
    return values[lower] * (1.0 - fraction) + values[upper] * fraction


def _require_positive_int(value: Any, *, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise StatsError(f"{label} 必须是正整数：{value!r}")
    return value


def _require_nonnegative_int(value: Any, *, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise StatsError(f"{label} 必须是非负整数：{value!r}")
    return value


def _parse_comparison_specs(
    comparisons: Any,
) -> tuple[tuple[str, str, str], ...]:
    if isinstance(comparisons, (str, bytes, bytearray)) or not isinstance(
        comparisons, Sequence
    ):
        raise StatsError("comparisons 必须是 (left, right) 序列")
    if not comparisons:
        raise StatsError("comparisons 不能为空")
    parsed: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for index, item in enumerate(comparisons):
        if (
            isinstance(item, (str, bytes, bytearray))
            or not isinstance(item, Sequence)
            or len(item) != 2
        ):
            raise StatsError(f"comparisons[{index}] 必须是 (left, right) 二元组：{item!r}")
        left, right = item
        for name in (left, right):
            if not isinstance(name, str) or not name:
                raise StatsError(f"comparisons[{index}] 的臂名必须是非空字符串：{name!r}")
        key = f"{left}_minus_{right}"
        if key in seen:
            raise StatsError(f"重复的配对比对：{key}")
        seen.add(key)
        parsed.append((key, left, right))
    return tuple(parsed)


def _parse_comparisons(
    comparisons: Any, *, arms: Mapping[str, Sequence[float]]
) -> tuple[tuple[str, str, str], ...]:
    parsed = _parse_comparison_specs(comparisons)
    for key, left, right in parsed:
        for name in (left, right):
            if name not in arms:
                raise StatsError(
                    f"比较 {key} 引用了未知臂：{name!r}；可用臂={sorted(arms)}"
                )
    return parsed


def paired_bootstrap(
    deal_values: Mapping[str, Sequence[float]],
    comparisons: Sequence[tuple[str, str]],
    *,
    resamples: int = PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = PAIRED_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """逐副配对差（左臂 − 右臂，百分点）与双侧 95% percentile bootstrap 区间。

    ``deal_values`` 的每个臂都是**逐副**数值序列（胜指示值、PPO 两线逐副均值的胜指示值等）。
    每个 replicate 只抽一组副编号，所有臂共用这组编号，再对每个比较求左减右；比较名称由
    ``f"{left}_minus_{right}"`` 生成。拒绝不等长 / 空数据 / 未知臂 / 非法 resamples 与 seed。
    """
    if not isinstance(deal_values, Mapping):
        raise StatsError("deal_values 必须是臂名 → 逐副数值序列的映射")
    if not deal_values:
        raise StatsError("deal_values 不能为空")
    resample_count = _require_positive_int(resamples, label="resamples")
    random_seed = _require_nonnegative_int(seed, label="seed")

    arms: dict[str, tuple[float, ...]] = {}
    for arm, values in deal_values.items():
        if not isinstance(arm, str) or not arm:
            raise StatsError(f"臂名必须是非空字符串：{arm!r}")
        sequence = _require_numeric_sequence(values, label=f"臂 {arm!r}")
        if not sequence:
            raise StatsError(f"臂 {arm!r} 的逐副数值序列为空")
        arms[arm] = sequence
    lengths = {len(sequence) for sequence in arms.values()}
    if len(lengths) != 1:
        detail = "，".join(f"{arm}={len(sequence)}" for arm, sequence in arms.items())
        raise StatsError(f"各臂逐副数值长度不一致（rag）：{detail}")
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
            total = 0.0
            for index in indices:
                total += diff[index]
            estimates[key].append(total / n * 100.0)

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
            "method": PAIRED_BOOTSTRAP_METHOD,
        }
    return {
        "n": n,
        "comparisons": summaries,
        "resamples": resample_count,
        "seed": random_seed,
        "method": PAIRED_BOOTSTRAP_METHOD,
        "arms_share_resamples": True,
    }


def _require_comparison_summary(
    summary: Any, *, label: str
) -> tuple[float, float, float]:
    if not isinstance(summary, Mapping):
        raise StatsError(f"{label} 必须是含 mean_pp / ci95_pp 的对象")
    mean_pp = _require_numeric(summary.get("mean_pp"), label=f"{label}.mean_pp")
    ci = summary.get("ci95_pp")
    if (
        isinstance(ci, (str, bytes, bytearray))
        or not isinstance(ci, Sequence)
        or len(ci) != 2
    ):
        raise StatsError(f"{label}.ci95_pp 必须是 [下界, 上界] 二元序列")
    lower_pp = _require_numeric(ci[0], label=f"{label}.ci95_pp[0]")
    upper_pp = _require_numeric(ci[1], label=f"{label}.ci95_pp[1]")
    if lower_pp > upper_pp:
        raise StatsError(
            f"{label}.ci95_pp 下界大于上界：{lower_pp!r} > {upper_pp!r}"
        )
    return mean_pp, lower_pp, upper_pp


def guardrail_decision(summary: Mapping[str, Any]) -> dict[str, Any]:
    """BC+ 控制 guardrail（不是非劣检验）；输入 = BC+ − BC 的配对差摘要。

    仅当点估计 ≤ −2pp **且** 双侧 95% 上界 < 0 时触发（停，不进入票 04）；
    点估计 < 0 但未触发只标 ``control_weak``；其余 ``not_triggered``。
    """
    mean_pp, _lower_pp, upper_pp = _require_comparison_summary(
        summary, label="guardrail summary"
    )
    triggered = mean_pp <= BC_PLUS_GUARDRAIL_PP and upper_pp < 0.0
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
        "ci95_upper_pp": upper_pp,
        "threshold_pp": BC_PLUS_GUARDRAIL_PP,
        "note": (
            "BC+ 比 BC 低 ≥2pp 且双侧 95% 上界 <0 ⇒ 触发，停，不进入票 04；"
            "点估计偏低但未触发 ⇒ 控制偏弱，交用户裁定；不是非劣检验"
        ),
    }


def _require_positive_threshold(value: Any, *, label: str) -> float:
    threshold = _require_numeric(value, label=label)
    if threshold <= 0.0:
        raise StatsError(f"{label} 必须为正数：{value!r}")
    return threshold


def early_stop_decision(
    history_pp: Sequence[float], *, threshold_pp: float = -EARLY_STOP_PP
) -> dict[str, Any]:
    """开发早停与选模：按到达顺序检查历史最佳，连续两次低于当时最佳 ≥threshold 即停。

    ``best_index`` 为 ``history_pp`` 中的位置（0 基）；平分取最早。``consecutive_below``
    是末尾连续“低于当时历史最佳至少 threshold_pp”的检查点数；``stop`` 仅在末尾两个
    检查点都满足时为其。历史最佳只在当前检查点严格创新高时更新；达到 6 个检查点
    （``MAX_DEV_CHECKPOINTS``）时 ``limit_reached`` 为真（此时 ``stop_reason`` 在未触发
    早停时为 ``checkpoint_limit_reached``；``stop`` 仍只反映连续退步规则）。
    """
    history = _require_numeric_sequence(history_pp, label="history_pp")
    if not history:
        raise StatsError("history_pp 不能为空：还没有检查点")
    threshold = _require_positive_threshold(threshold_pp, label="threshold_pp")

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

    checkpoint_count = len(history)
    limit_reached = checkpoint_count >= MAX_DEV_CHECKPOINTS
    stop = consecutive_below >= 2
    if stop:
        stop_reason = "consecutive_below_threshold"
    elif limit_reached:
        stop_reason = "checkpoint_limit_reached"
    else:
        stop_reason = "none"
    return {
        "checkpoint_count": checkpoint_count,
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
    """选模：历史最高者（平分取最早），返回 ``history_pp`` 中的 0 基位置。"""
    return int(early_stop_decision(history_pp)["best_index"])


class CheckpointTracker:
    """按到达顺序记录最多 6 个开发检查点；``record`` 返回与纯函数同形的判定。

    ``index`` 是调用方的检查点编号（必须是非负、严格递增的整数）；判定里的
    ``best_index`` 会映射回这个编号，``best_position`` 仍是记录序列中的位置。
    早停一旦触发即锁存，拒绝继续记录；达到 6 个后也拒绝第 7 个。
    """

    def __init__(self, threshold_pp: float = -EARLY_STOP_PP) -> None:
        self.threshold_pp = _require_positive_threshold(
            threshold_pp, label="threshold_pp"
        )
        self._checkpoints: list[tuple[int, float]] = []
        self._stopped = False

    @property
    def checkpoints(self) -> tuple[tuple[int, float], ...]:
        return tuple(self._checkpoints)

    @property
    def history_pp(self) -> tuple[float, ...]:
        return tuple(value for _index, value in self._checkpoints)

    @property
    def stopped(self) -> bool:
        return self._stopped

    def __len__(self) -> int:
        return len(self._checkpoints)

    def record(self, index: int, mean_pp: float) -> dict[str, Any]:
        if self._stopped:
            raise StatsError("已触发早停，不能再记录检查点")
        if len(self._checkpoints) >= MAX_DEV_CHECKPOINTS:
            raise StatsError(f"每条线至多 {MAX_DEV_CHECKPOINTS} 个检查点")
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            raise StatsError(f"检查点 index 必须是非负整数：{index!r}")
        if self._checkpoints and index <= self._checkpoints[-1][0]:
            raise StatsError(
                f"检查点 index 必须严格递增：{index!r} <= "
                f"{self._checkpoints[-1][0]!r}"
            )
        value = _require_numeric(mean_pp, label="mean_pp")
        self._checkpoints.append((index, value))
        decision = early_stop_decision(
            self.history_pp, threshold_pp=self.threshold_pp
        )
        decision["best_index"] = self._checkpoints[decision["best_position"]][0]
        if decision["stop"]:
            self._stopped = True
        return decision


_GUARDRAIL_STATUSES = frozenset(
    {"guardrail_triggered", "control_weak", "not_triggered"}
)


def _normalize_comparison_key(text: str) -> str:
    return (
        text.strip()
        .lower()
        .replace("-", "_")
        .replace("+", "plus")
        .replace(" ", "_")
    )


def _unwrap_comparisons(comparisons: Any) -> Mapping[str, Any]:
    if not isinstance(comparisons, Mapping):
        raise StatsError(
            "comparisons 必须是比较名 → 摘要的映射，或 paired_bootstrap 的完整结果"
        )
    if "comparisons" in comparisons:
        nested = comparisons.get("comparisons")
        if not isinstance(nested, Mapping):
            raise StatsError("comparisons.comparisons 必须是映射")
        return nested
    return comparisons


def _normalized_comparison_items(
    comparisons: Mapping[str, Any],
) -> dict[str, tuple[str, Any]]:
    normalized: dict[str, tuple[str, Any]] = {}
    for key, value in comparisons.items():
        if not isinstance(key, str) or not key:
            raise StatsError(f"比较键必须是非空字符串：{key!r}")
        normalized_key = _normalize_comparison_key(key)
        if not normalized_key:
            raise StatsError(f"比较键规范化后为空：{key!r}")
        if normalized_key in normalized:
            raise StatsError(
                f"比较键规范化后重复：{normalized[normalized_key][0]!r} 与 {key!r}"
            )
        normalized[normalized_key] = (key, value)
    return normalized


def _pick_primary_comparison(
    normalized: Mapping[str, tuple[str, Any]],
    keys: Sequence[str],
    *,
    label: str,
) -> tuple[str, Any]:
    matches: list[tuple[str, Any]] = []
    seen: set[str] = set()
    for key in keys:
        if key in seen:
            continue
        seen.add(key)
        if key in normalized:
            matches.append(normalized[key])
    if not matches:
        raise StatsError(
            f"缺少{label}主比较；接受键={sorted(seen)}"
        )
    if len(matches) > 1:
        names = [original for original, _value in matches]
        raise StatsError(f"{label}主比较键不唯一：{names}")
    return matches[0]


def _normalize_guardrail_status(value: Any) -> str:
    if isinstance(value, Mapping):
        raw = value.get("status")
    elif isinstance(value, str):
        raw = value
    else:
        raise StatsError(
            "guardrail_status 必须是状态字符串或含 status 的 guardrail 结果"
        )
    if not isinstance(raw, str) or raw not in _GUARDRAIL_STATUSES:
        raise StatsError(
            f"guardrail_status 非法：{raw!r}；可用={sorted(_GUARDRAIL_STATUSES)}"
        )
    return raw


def _point_estimate(value: Any, *, label: str) -> float:
    if isinstance(value, Mapping):
        return _require_numeric(value.get("mean_pp"), label=f"{label}.mean_pp")
    return _require_numeric(value, label=label)


def _line_direction_is_vs_bc(name: str) -> bool:
    normalized = _normalize_comparison_key(name)
    return normalized.endswith("_minus_bc") or normalized.endswith("_vs_bc")


def _normalize_line_directions(line_directions: Any) -> dict[str, float]:
    if isinstance(line_directions, Mapping):
        raw_items = list(line_directions.items())
        if len(raw_items) > 2:
            raw_items = [
                (name, value)
                for name, value in raw_items
                if isinstance(name, str) and _line_direction_is_vs_bc(name)
            ]
        items: list[tuple[str, float]] = []
        for name, value in raw_items:
            if not isinstance(name, str) or not name:
                raise StatsError("line_directions 的线名必须是非空字符串")
            items.append(
                (name, _point_estimate(value, label=f"line_directions[{name!r}]"))
            )
        if len(items) != 2:
            raise StatsError(
                "line_directions 必须恰好给出两条 PPO 线相对 BC 的点估计"
            )
        return {name: value for name, value in items}
    if isinstance(line_directions, (str, bytes, bytearray)) or not isinstance(
        line_directions, Sequence
    ):
        raise StatsError(
            "line_directions 必须是线名 → 点估计的映射，或两条点估计的序列"
        )
    if len(line_directions) != 2:
        raise StatsError("line_directions 必须恰好包含两条 PPO 线的点估计")
    return {
        f"line_{index + 1}": _point_estimate(value, label=f"line_directions[{index}]")
        for index, value in enumerate(line_directions)
    }


def main_decision(
    comparisons: Mapping[str, Any],
    *,
    guardrail_status: str | Mapping[str, Any],
    line_directions: Mapping[str, Any] | Sequence[Any],
) -> dict[str, Any]:
    """最终主判据：两个共同主判据（不做多重性校正）+ 两线方向 + guardrail 覆盖。

    ``comparisons`` 可以是 ``paired_bootstrap`` 的完整结果（自动取 ``comparisons`` 子映射），
    也可以是“比较名 → 含 mean_pp / ci95_pp 的摘要”的映射。相对 BC 主比较接受
    ``ppo_minus_bc`` / ``ppo_vs_bc`` / ``mean_ppo_minus_bc`` / ``ppo_mean_minus_bc`` /
    ``avg_ppo_minus_bc`` / ``ppo_avg_minus_bc`` / ``ppo_average_minus_bc`` /
    ``primary_vs_bc`` / ``relative_to_bc`` / ``vs_bc`` 等及大小写/连字符变体；相对 BC+
    对应 ``*_minus_bc_plus`` / ``*_vs_bc_plus`` / ``*_bcplus`` 等同义写法。主比较必须
    已经是“两线合并 PPO 臂”的逐副配对结果，不能从两条线各自的摘要临时拼区间。

    ``guardrail_status`` 接受 ``guardrail_decision`` 的结果或状态字符串。``line_directions``
    接受“线名 → 相对 BC 点估计（数值或含 mean_pp 的摘要）”且恰好两条；若传入多于两条，
    只取键名形如 ``*_minus_bc`` / ``*_vs_bc`` 的两条。也接受恰好两个点估计的序列
    （命名为 ``line_1`` / ``line_2``）。

    判定：相对 BC 的 mean_pp ≥ 2pp 且 95% 下界 > 0；相对 BC+ 的 95% 下界 > 0；两者
    都成立且每条 PPO 线相对 BC 点估计 > 0。guardrail 触发 ⇒ ``status`` 为
    ``guardrail_triggered``、``passed`` 为假；控制偏弱仍按上述判据判定，但输出明确写
    “不得作排除继续模仿的结论，须用户裁定”。
    """
    status_in = _normalize_guardrail_status(guardrail_status)
    comparison_map = _unwrap_comparisons(comparisons)
    normalized = _normalized_comparison_items(comparison_map)
    bc_key, bc_summary = _pick_primary_comparison(
        normalized, _PRIMARY_VS_BC_KEYS, label="相对 BC"
    )
    bc_plus_key, bc_plus_summary = _pick_primary_comparison(
        normalized, _PRIMARY_VS_BC_PLUS_KEYS, label="相对 BC+"
    )
    mean_bc, lower_bc, upper_bc = _require_comparison_summary(
        bc_summary, label=f"comparison {bc_key!r}"
    )
    mean_bc_plus, lower_bc_plus, upper_bc_plus = _require_comparison_summary(
        bc_plus_summary, label=f"comparison {bc_plus_key!r}"
    )
    line_values = _normalize_line_directions(line_directions)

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
    passed = status == "technically_feasible"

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
    line_text = "，".join(
        f"{name}={value:.6g}" for name, value in line_values.items()
    )
    if lines_passed:
        reasons.append(f"两条 PPO 线相对 BC 的点估计均为正：{line_text}")
    else:
        reasons.append(f"存在 PPO 线相对 BC 点估计不为正：{line_text}")

    note = (
        "两个共同主判据（相对 BC：mean_pp ≥ 2pp 且 95% 下界 > 0；相对 BC+："
        "95% 下界 > 0）同时成立，并检查每条 PPO 线相对 BC 点估计 > 0；均按双侧 95% "
        "配对 bootstrap 区间判定，不做多重性校正；guardrail 不是非劣检验。"
    )
    if status_in == "guardrail_triggered":
        note += (
            " BC+ guardrail 已触发：控制无效，status 只能是 guardrail_triggered，"
            "停止进入正式运行；不得以优于 BC+ 作为排除继续模仿的证据。"
        )
    elif status_in == "control_weak":
        note += " BC+ 控制偏弱：不得作排除继续模仿的结论，须用户裁定。"
    else:
        note += " BC+ 控制未触发；也不能声称 BC+ 与 BC 等价。"

    return {
        "status": status,
        "passed": passed,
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


def _row_arm_value(value: Any, *, label: str) -> float:
    if isinstance(value, str):
        return float(outcome_indicator(value))
    return _require_numeric(value, label=label)


def role_risk_decision(
    rows: Sequence[Mapping[str, Any]],
    comparisons: Sequence[tuple[str, str]],
    *,
    threshold_pp: float = -ROLE_RISK_PP,
    resamples: int = PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = PAIRED_BOOTSTRAP_SEED,
    group_field: str | None = None,
) -> dict[str, Any]:
    """角色 / 位置分层风险：任一层存在均值 ≤ −threshold 且 95% 上界 < 0 的比较即报风险。

    ``rows`` 每行是一个映射，含 ``role`` 或 ``position`` 字段（非空字符串）及每个比较臂的
    逐副读数；读数可为 ``win`` / ``loss`` / ``draw`` 标签（错误 / 超时 fail-closed），也可
    直接给数值（两线合并 PPO 臂的逐副均值）。所有 ``comparisons`` 都会在每层内用
    ``paired_bootstrap`` 重采样，左臂减右臂；每层独立重采样，不做多重性校正。

    ``group_field`` 缺省时优先 ``role``、再退回 ``position``；显式传入时只能是这两个字段。
    ``threshold_pp`` 是正的点估计幅度（默认 2.0 = ``-ROLE_RISK_PP``）；风险条件为
    ``mean_pp <= -threshold_pp`` 且 ``ci95_pp[1] < 0``。只要任一层的任一比较触发即
    ``risk=True``；分层结果只作辅助，不能替代两个共同主判据，触发需用户裁定。
    """
    if (
        isinstance(rows, (str, bytes, bytearray))
        or not isinstance(rows, Sequence)
        or not rows
    ):
        raise StatsError("rows 必须是非空的逐副行序列")
    row_list = tuple(rows)
    for index, row in enumerate(row_list):
        if not isinstance(row, Mapping):
            raise StatsError(f"rows[{index}] 必须是映射")
    resample_count = _require_positive_int(resamples, label="resamples")
    random_seed = _require_nonnegative_int(seed, label="seed")
    threshold = _require_positive_threshold(threshold_pp, label="threshold_pp")
    parsed_comparisons = _parse_comparison_specs(comparisons)
    required_arms = sorted(
        {
            arm
            for _key, left, right in parsed_comparisons
            for arm in (left, right)
        }
    )

    def has_field(field: str) -> bool:
        return all(
            isinstance(row.get(field), str) and bool(row.get(field))
            for row in row_list
        )

    if group_field is None:
        if has_field("role"):
            chosen_field = "role"
        elif has_field("position"):
            chosen_field = "position"
        else:
            raise StatsError("每行必须至少有 role 或 position 一个非空字符串字段")
    else:
        if group_field not in ("role", "position"):
            raise StatsError(f"group_field 只能是 role 或 position：{group_field!r}")
        if not has_field(group_field):
            raise StatsError(f"不是所有行都有非空字符串字段 {group_field!r}")
        chosen_field = group_field

    members: dict[str, list[dict[str, float]]] = {}
    for row_index, row in enumerate(row_list):
        group_name = row.get(chosen_field)
        if not isinstance(group_name, str) or not group_name:
            raise StatsError(
                f"rows[{row_index}] 缺少非空字符串字段 {chosen_field!r}"
            )
        arm_values: dict[str, float] = {}
        for arm in required_arms:
            if arm not in row:
                raise StatsError(f"rows[{row_index}] 缺少臂 {arm!r} 的读数")
            arm_values[arm] = _row_arm_value(
                row[arm], label=f"rows[{row_index}].{arm}"
            )
        members.setdefault(group_name, []).append(arm_values)

    groups: dict[str, dict[str, Any]] = {}
    top_reasons: list[str] = []
    any_risk = False
    layer_name = "角色层" if chosen_field == "role" else "位置层"
    for group_name in sorted(members):
        group_rows = members[group_name]
        deal_values = {
            arm: [entry[arm] for entry in group_rows] for arm in required_arms
        }
        bootstrap = paired_bootstrap(
            deal_values,
            comparisons,
            resamples=resample_count,
            seed=random_seed,
        )
        comparison_rows: dict[str, dict[str, Any]] = {}
        group_reasons: list[str] = []
        for key, left, right in parsed_comparisons:
            summary = bootstrap["comparisons"][key]
            mean_pp = summary["mean_pp"]
            lower_pp, upper_pp = summary["ci95_pp"]
            differences_pp = [
                (entry[left] - entry[right]) * 100.0 for entry in group_rows
            ]
            if len(differences_pp) > 1:
                variance_pp2 = sum(
                    (value - mean_pp) ** 2 for value in differences_pp
                ) / (len(differences_pp) - 1)
            else:
                variance_pp2 = 0.0
            standard_error_pp = math.sqrt(
                variance_pp2 / len(differences_pp)
            ) if differences_pp else 0.0
            risk = mean_pp <= -threshold and upper_pp < 0.0
            comparison_reasons: list[str] = []
            if risk:
                reason = (
                    f"{layer_name} {group_name}：{key} mean_pp={mean_pp:.6g} ≤ "
                    f"{-threshold:g} 且 95% 上界 {upper_pp:.6g} < 0，触发角色风险"
                )
                comparison_reasons.append(reason)
                group_reasons.append(reason)
                top_reasons.append(reason)
            comparison_rows[key] = {
                "left": left,
                "right": right,
                "n": summary["n"],
                "mean_pp": mean_pp,
                "ci95_pp": [lower_pp, upper_pp],
                "ci95_upper_pp": upper_pp,
                "variance_pp2": variance_pp2,
                "sd_pp": math.sqrt(variance_pp2),
                "standard_error_pp": standard_error_pp,
                "approx_95_halfwidth_pp": 1.96 * standard_error_pp,
                "risk": risk,
                "reasons": comparison_reasons,
                "resamples": summary["resamples"],
                "seed": summary["seed"],
                "method": summary["method"],
            }
        group_risk = bool(group_reasons)
        any_risk = any_risk or group_risk
        groups[group_name] = {
            "n": len(group_rows),
            "risk": group_risk,
            "reasons": group_reasons,
            "comparisons": comparison_rows,
        }

    return {
        "group_field": chosen_field,
        "groups": groups,
        "risk": any_risk,
        "reasons": top_reasons,
        "threshold_pp": threshold,
        "trigger_pp": -threshold,
        "resamples": resample_count,
        "seed": random_seed,
        "method": PAIRED_BOOTSTRAP_METHOD,
        "note": (
            f"角色/位置分层只作辅助：任一层的给定比较 mean_pp ≤ {-threshold:g}pp "
            "且 95% 上界 < 0 才标角色风险；每层独立重采样、不做多重性校正，"
            "不能替代两个共同主判据；触发只交用户裁定，不得自动扩武将/上云/接产品"
        ),
    }


def _value_target(value: Any, *, field: str) -> float:
    if isinstance(value, str):
        return value_label(value)
    number = _require_numeric(value, label=field)
    if not 0.0 <= number <= 1.0:
        raise StatsError(f"{field} 必须在 [0,1]：{value!r}")
    return number


def value_diagnostics(
    predictions: Sequence[float],
    labels: Sequence[str | float],
    *,
    bins: int = 10,
) -> dict[str, Any]:
    """价值头诊断（辅助，不设门）：Brier 与 ECE，标签胜/负/平 = 1/0/0.5。

    ``predictions`` 是每位价值的胜率预测（[0,1]）；``labels`` 可为 ``win`` / ``loss`` /
    ``draw`` 终局标签（错误 / 超时 fail-closed），也可直接给 [0,1] 软目标数值。ECE 用
    [0,1] 等宽分箱、``bucket = min(int(p * bins), bins - 1)``，按每箱样本数加权
    ``|mean(p) - mean(y)|``；空箱不进 ``reliability``。拒绝长度不一致 / 空样本 / 越界值。
    """
    if isinstance(predictions, (str, bytes, bytearray)) or not isinstance(
        predictions, Sequence
    ):
        raise StatsError("predictions 必须是数值序列")
    if isinstance(labels, (str, bytes, bytearray)) or not isinstance(labels, Sequence):
        raise StatsError("labels 必须是标签或数值序列")
    if len(predictions) != len(labels):
        raise StatsError(
            f"预测数 {len(predictions)} 与标签数 {len(labels)} 不一致"
        )
    if not predictions:
        raise StatsError("value_diagnostics 样本为空：至少需要一个决策")
    bin_count = _require_positive_int(bins, label="bins")

    probabilities = _require_numeric_sequence(predictions, label="predictions")
    for index, probability in enumerate(probabilities):
        if not 0.0 <= probability <= 1.0:
            raise StatsError(
                f"predictions[{index}] 必须在 [0,1]：{predictions[index]!r}"
            )
    targets = tuple(
        _value_target(label, field=f"labels[{index}]")
        for index, label in enumerate(labels)
    )

    n = len(probabilities)
    brier = (
        sum(
            (probability - target) ** 2
            for probability, target in zip(probabilities, targets, strict=True)
        )
        / n
    )
    counts = [0] * bin_count
    probability_sums = [0.0] * bin_count
    target_sums = [0.0] * bin_count
    for probability, target in zip(probabilities, targets, strict=True):
        bucket = min(int(probability * bin_count), bin_count - 1)
        counts[bucket] += 1
        probability_sums[bucket] += probability
        target_sums[bucket] += target

    ece = 0.0
    reliability: list[dict[str, Any]] = []
    for bucket, count in enumerate(counts):
        if not count:
            continue
        mean_probability = probability_sums[bucket] / count
        mean_label = target_sums[bucket] / count
        ece += count / n * abs(mean_probability - mean_label)
        reliability.append(
            {
                "lo": bucket / bin_count,
                "hi": (bucket + 1) / bin_count,
                "count": count,
                "mean_probability": mean_probability,
                "mean_label": mean_label,
            }
        )

    return {
        "n": n,
        "bins": bin_count,
        "brier": brier,
        "brier_score": brier,
        "ece": ece,
        "mean_prediction": sum(probabilities) / n,
        "mean_label": sum(targets) / n,
        "reliability": reliability,
        "method": (
            "Brier = mean((p - y)^2); ECE = sum_b (n_b/n) * |mean_p_b - mean_y_b|; "
            "equal-width bins on [0,1]; bucket = min(int(p * bins), bins - 1)"
        ),
        "note": (
            "价值头诊断只作辅助，不设门、不参与选模或判读；"
            "win/loss/draw -> 1/0/0.5；错误/超时不是平局"
        ),
    }

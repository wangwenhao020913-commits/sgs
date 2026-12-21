"""ai-neural-pilot 票 04：纯 Python 统计面（映射 / 配对 bootstrap / 判据 / 早停 / 角色风险 / 价值诊断）。

本文件只测 ``sgs_neural.stats`` 的纯 Python 面，**不 import NumPy / torch、不读 `.scratch` 产物**。
全部使用合成逐副数据与合成 summary：不跑模型、不跑对局、不做正式训练。bootstrap 测试传较小的
``resamples`` 换速度，正式口径（10,000 次、seed 20261220）由常量钉住。期望值来自手算、现有
``bc`` 纯函数参照或明确的合成边界，不从实现内部反推。
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT / "tools", ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from sgs_neural import bc, stats  # noqa: E402


# ---------------------------------------------------------------------------
# 常量 / 标签映射 / 分位数
# ---------------------------------------------------------------------------


def test_frozen_constants_and_error_type() -> None:
    assert stats.PAIRED_BOOTSTRAP_SEED == 20261220
    assert stats.PAIRED_BOOTSTRAP_RESAMPLES == 10_000
    assert stats.MAIN_MIN_IMPROVEMENT_PP == 2.0
    assert stats.BC_PLUS_GUARDRAIL_PP == -2.0
    assert stats.EARLY_STOP_PP == -5.0
    assert stats.ROLE_RISK_PP == -2.0
    assert issubclass(stats.StatsError, RuntimeError)


def test_outcome_value_and_reward_keep_draw_distinct_from_loss() -> None:
    for label, indicator in (("win", 1), ("loss", 0), ("draw", 0)):
        assert stats.outcome_indicator(label) == indicator
    assert [stats.value_label(label) for label in ("win", "loss", "draw")] == [
        1.0,
        0.0,
        0.5,
    ]
    assert [stats.reward(label) for label in ("win", "loss", "draw")] == [
        1.0,
        -1.0,
        0.0,
    ]
    # 平局不是负：奖励 0 vs −1，价值 0.5 vs 0。
    assert stats.reward("draw") != stats.reward("loss")
    assert stats.value_label("draw") != stats.value_label("loss")


@pytest.mark.parametrize(
    "bad_label", ["error", "timeout", "unfinished", "illegal", "", "WIN", None, 0, True]
)
def test_label_mapping_fails_closed_on_errors_timeouts_and_non_labels(bad_label) -> None:
    for mapping in (stats.outcome_indicator, stats.value_label, stats.reward):
        with pytest.raises(stats.StatsError):
            mapping(bad_label)


def test_outcome_indicator_message_says_errors_are_not_draws() -> None:
    with pytest.raises(stats.StatsError, match="不是平局"):
        stats.outcome_indicator("error")
    with pytest.raises(stats.StatsError, match="不是平局"):
        stats.outcome_indicator("timeout")


def test_percentile_uses_linear_interpolation_at_edges_and_inside() -> None:
    values = [1.0, 2.0, 3.0, 4.0]
    assert stats.percentile(values, 0.0) == 1.0
    assert stats.percentile(values, 0.25) == pytest.approx(1.75)
    assert stats.percentile(values, 0.5) == pytest.approx(2.5)
    assert stats.percentile(values, 1.0) == 4.0
    assert stats.percentile([5.0], 0.3) == 5.0
    with pytest.raises(stats.StatsError):
        stats.percentile([], 0.5)
    with pytest.raises(stats.StatsError):
        stats.percentile(values, -0.1)
    with pytest.raises(stats.StatsError):
        stats.percentile(values, 1.1)


# ---------------------------------------------------------------------------
# 配对 bootstrap：逐副差 / 共同重采样 / 确定性 / 拒绝坏输入
# ---------------------------------------------------------------------------


def _bootstrap_fixture() -> dict[str, list[int]]:
    return {
        "ppo": [1, 0, 1, 1, 0, 1, 0, 0, 1, 0, 1, 1],
        "bc": [0, 0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1],
        "bc_plus": [1, 1, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1],
    }


def test_paired_bootstrap_reports_pp_mean_ci_and_metadata() -> None:
    result = stats.paired_bootstrap(
        {
            "ppo": [1, 1, 0, 1, 0],
            "bc": [0, 0, 0, 1, 0],
            "bc_plus": [1, 1, 1, 1, 0],
        },
        [("ppo", "bc"), ("ppo", "bc_plus")],
        resamples=200,
        seed=3,
    )
    assert result["n"] == 5
    assert result["resamples"] == 200
    assert result["seed"] == 3
    assert result["method"] == "paired percentile bootstrap (linear interpolation)"
    assert result["arms_share_resamples"] is True
    first = result["comparisons"]["ppo_minus_bc"]
    second = result["comparisons"]["ppo_minus_bc_plus"]
    assert first["n"] == 5
    assert first["mean_pp"] == pytest.approx(40.0)
    assert second["mean_pp"] == pytest.approx(-20.0)
    assert first["left"] == "ppo" and first["right"] == "bc"
    assert first["resamples"] == 200
    assert first["seed"] == 3
    assert first["method"] == result["method"]
    for summary in (first, second):
        lower, upper = summary["ci95_pp"]
        assert -100.0 <= lower <= upper <= 100.0


def test_paired_bootstrap_constant_difference_has_degenerate_interval() -> None:
    result = stats.paired_bootstrap(
        {"left": [1, 1, 1, 1], "right": [0, 0, 0, 0]},
        [("left", "right")],
        resamples=50,
        seed=1,
    )
    summary = result["comparisons"]["left_minus_right"]
    assert summary["mean_pp"] == 100.0
    assert summary["ci95_pp"] == [100.0, 100.0]
    single = stats.paired_bootstrap(
        {"left": [1.0], "right": [0.0]},
        [("left", "right")],
        resamples=50,
        seed=1,
    )["comparisons"]["left_minus_right"]
    assert single["n"] == 1
    assert single["mean_pp"] == 100.0
    assert single["ci95_pp"] == [100.0, 100.0]


def test_paired_bootstrap_accepts_fractional_per_deal_arm_values() -> None:
    result = stats.paired_bootstrap(
        {"ppo": [0.5, 1.0], "bc": [0.0, 1.0]},
        [("ppo", "bc")],
        resamples=50,
        seed=2,
    )
    assert result["comparisons"]["ppo_minus_bc"]["mean_pp"] == pytest.approx(25.0)


def test_every_comparison_reuses_the_same_deal_resamples_as_bc_reference() -> None:
    """所有臂共用同一组副索引：单比较的区间必须与 bc.paired_difference_summary 相同。

    若每个比较各自消费 RNG（或各自独立重采样），把比较换个顺序/多带一个比较就会改变区间；
    这里正反两序、并逐项对照 bc 的独立实现（它每次只对一个比较重采样、同 seed 同一副索引）。
    """
    values = _bootstrap_fixture()
    pairs = [("ppo", "bc"), ("ppo", "bc_plus")]
    forward = stats.paired_bootstrap(values, pairs, resamples=137, seed=99)
    reverse = stats.paired_bootstrap(values, list(reversed(pairs)), resamples=137, seed=99)
    for left, right in pairs:
        key = f"{left}_minus_{right}"
        reference = bc.paired_difference_summary(
            values[left], values[right], resamples=137, seed=99
        )
        assert forward["comparisons"][key]["n"] == reference["n"]
        assert forward["comparisons"][key]["mean_pp"] == reference["mean_pp"]
        assert forward["comparisons"][key]["ci95_pp"] == reference["ci95_pp"]
        assert reverse["comparisons"][key]["ci95_pp"] == reference["ci95_pp"]
    assert stats.paired_bootstrap(values, pairs, resamples=137, seed=99) == forward


def test_paired_bootstrap_rejects_ragged_empty_unknown_and_bad_parameter_inputs() -> None:
    base = {"ppo": [1, 0], "bc": [0, 1]}
    with pytest.raises(stats.StatsError):
        stats.paired_bootstrap({}, [("ppo", "bc")], resamples=10)
    with pytest.raises(stats.StatsError):
        stats.paired_bootstrap({"ppo": [], "bc": []}, [("ppo", "bc")], resamples=10)
    with pytest.raises(stats.StatsError):
        stats.paired_bootstrap({"ppo": [1, 0], "bc": [0]}, [("ppo", "bc")], resamples=10)
    with pytest.raises(stats.StatsError):
        stats.paired_bootstrap(
            {"ppo": [1, 0], "bc": [0, 1], "unused": [1]},
            [("ppo", "bc")],
            resamples=10,
        )
    with pytest.raises(stats.StatsError):
        stats.paired_bootstrap(base, [("ppo", "missing")], resamples=10)
    with pytest.raises(stats.StatsError):
        stats.paired_bootstrap(base, [], resamples=10)
    with pytest.raises(stats.StatsError):
        stats.paired_bootstrap(base, [("ppo", "bc")], resamples=0)
    with pytest.raises(stats.StatsError):
        stats.paired_bootstrap(base, [("ppo", "bc")], resamples=-1)
    with pytest.raises(stats.StatsError):
        stats.paired_bootstrap(base, [("ppo", "bc")], resamples=True)
    with pytest.raises(stats.StatsError):
        stats.paired_bootstrap(base, [("ppo", "bc")], resamples=10, seed=-1)
    with pytest.raises(stats.StatsError):
        stats.paired_bootstrap(base, [("ppo", "bc")], resamples=10, seed=True)


def test_paired_bootstrap_rejects_non_numeric_and_non_finite_arm_values() -> None:
    for bad in (True, None, "win", float("nan"), float("inf")):
        with pytest.raises(stats.StatsError):
            stats.paired_bootstrap(
                {"ppo": [1, bad], "bc": [0, 1]},
                [("ppo", "bc")],
                resamples=10,
            )


# ---------------------------------------------------------------------------
# BC+ 控制 guardrail：边界 / 弱控制 / 与 bc 公式一致
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "summary",
    [
        {"mean_pp": -2.0, "ci95_pp": [-5.0, -0.1]},
        {"mean_pp": -2.0001, "ci95_pp": [-5.0, -0.1]},
        {"mean_pp": -2.0, "ci95_pp": [-5.0, 0.0]},
        {"mean_pp": -2.0, "ci95_pp": [-5.0, -1e-12]},
        {"mean_pp": -1.9, "ci95_pp": [-5.0, -0.1]},
        {"mean_pp": -1.0, "ci95_pp": [-3.0, 0.2]},
        {"mean_pp": 0.0, "ci95_pp": [-1.0, -0.1]},
        {"mean_pp": 0.5, "ci95_pp": [-1.0, 2.0]},
    ],
)
def test_guardrail_uses_bc_boundaries_and_trigger_rule(summary) -> None:
    decision = stats.guardrail_decision(summary)
    reference = bc.guardrail_decision(summary)
    assert decision["status"] == reference["status"]
    assert decision["triggered"] == reference["triggered"]
    assert decision["mean_pp"] == float(summary["mean_pp"])
    assert decision["ci95_upper_pp"] == float(summary["ci95_pp"][1])
    assert decision["threshold_pp"] == stats.BC_PLUS_GUARDRAIL_PP == -2.0


def test_guardrail_boundary_is_exactly_minus_two_with_upper_zero_not_triggered() -> None:
    triggered = stats.guardrail_decision({"mean_pp": -2.0, "ci95_pp": [-5.0, -0.001]})
    assert triggered["status"] == "guardrail_triggered"
    assert triggered["triggered"] is True
    boundary = stats.guardrail_decision({"mean_pp": -2.0, "ci95_pp": [-5.0, 0.0]})
    assert boundary["status"] == "control_weak"
    assert boundary["triggered"] is False
    just_above = stats.guardrail_decision({"mean_pp": -1.999, "ci95_pp": [-5.0, -0.1]})
    assert just_above["status"] == "control_weak"
    positive_upper = stats.guardrail_decision({"mean_pp": -2.0, "ci95_pp": [-5.0, 0.1]})
    assert positive_upper["status"] == "control_weak"


def test_guardrail_accepts_paired_bootstrap_comparison_summary() -> None:
    result = stats.paired_bootstrap(
        {"bc_plus": [0, 0, 0, 0], "bc": [1, 1, 1, 1]},
        [("bc_plus", "bc")],
        resamples=20,
        seed=1,
    )
    decision = stats.guardrail_decision(result["comparisons"]["bc_plus_minus_bc"])
    assert decision["status"] == "guardrail_triggered"
    assert decision["triggered"] is True


def test_guardrail_rejects_malformed_summaries() -> None:
    for bad in (
        {},
        {"mean_pp": -2.0},
        {"mean_pp": -2.0, "ci95_pp": [-1.0]},
        {"mean_pp": -2.0, "ci95_pp": [-3.0, 0.0, 1.0]},
        {"mean_pp": "x", "ci95_pp": [-3.0, 0.0]},
        {"mean_pp": -2.0, "ci95_pp": [-3.0, "x"]},
        {"mean_pp": True, "ci95_pp": [-3.0, 0.0]},
        {"mean_pp": -2.0, "ci95_pp": "ab"},
    ):
        with pytest.raises(stats.StatsError):
            stats.guardrail_decision(bad)


# ---------------------------------------------------------------------------
# 开发早停 / 选模：历史最佳、连续退步、平分选早、最多 6 个检查点
# ---------------------------------------------------------------------------


def test_early_stop_triggers_after_two_consecutive_checkpoints_five_pp_below_best() -> None:
    decision = stats.early_stop_decision([10.0, 5.0, 5.0])
    assert decision["stop"] is True
    assert decision["stop_reason"] == "consecutive_below_threshold"
    assert decision["consecutive_below"] == 2
    assert decision["best_index"] == 0
    assert decision["best_position"] == 0
    assert decision["best_pp"] == 10.0
    assert decision["latest_pp"] == 5.0
    assert decision["threshold_pp"] == 5.0
    assert decision["checkpoint_count"] == 3


def test_early_stop_resets_when_a_checkpoint_improves_the_historical_best() -> None:
    decision = stats.early_stop_decision([10.0, 0.0, 11.0, 1.0])
    assert decision["stop"] is False
    assert decision["stop_reason"] == "none"
    assert decision["consecutive_below"] == 1
    assert decision["best_index"] == 2
    assert decision["best_pp"] == 11.0
    assert decision["latest_pp"] == 1.0
    one_below = stats.early_stop_decision([10.0, 5.0])
    assert one_below["stop"] is False
    assert one_below["consecutive_below"] == 1
    # 从 0 回升到 5 是比上一检查点好，但仍比历史最佳 10 低 5pp；连续退步不重置。
    improved_but_still_below = stats.early_stop_decision([10.0, 0.0, 5.0])
    assert improved_but_still_below["stop"] is True
    assert improved_but_still_below["best_index"] == 0
    assert improved_but_still_below["consecutive_below"] == 2


def test_early_stop_uses_five_pp_boundary_exactly() -> None:
    # 10 → 5.001 只低 4.999pp，不算连续退步；下一检查点再低 5pp 只有一次。
    just_above = stats.early_stop_decision([10.0, 5.001, 5.0])
    assert just_above["stop"] is False
    assert just_above["consecutive_below"] == 1
    # 10 → 5.0 正好低 5pp。
    just_below = stats.early_stop_decision([10.0, 5.0])
    assert just_below["consecutive_below"] == 1


def test_select_best_checkpoint_prefers_the_earliest_tie() -> None:
    history = [0.0, 3.0, 3.0, 2.0]
    assert stats.select_best_checkpoint(history) == 1
    decision = stats.early_stop_decision(history)
    assert decision["best_index"] == 1
    assert decision["best_position"] == 1
    assert decision["best_pp"] == 3.0
    assert decision["stop"] is False


def test_six_checkpoints_are_allowed_and_mark_the_limit_reached() -> None:
    history = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]
    decision = stats.early_stop_decision(history)
    assert decision["checkpoint_count"] == 6
    assert decision["max_checkpoints"] == 6
    assert decision["limit_reached"] is True
    assert decision["stop"] is False
    assert decision["stop_reason"] == "checkpoint_limit_reached"
    assert stats.select_best_checkpoint(history) == 5


def test_checkpoint_tracker_tracks_recorded_indexes_and_rejects_a_seventh() -> None:
    tracker = stats.CheckpointTracker()
    assert tracker.history_pp == ()
    decision = tracker.record(4_000, 0.0)
    assert decision["best_index"] == 4_000
    assert decision["best_position"] == 0
    assert decision["best_pp"] == 0.0
    assert len(tracker) == 1
    for checkpoint in range(2, 7):
        decision = tracker.record(checkpoint * 4_000, float(checkpoint - 1))
    assert decision["best_index"] == 24_000
    assert decision["checkpoint_count"] == 6
    assert decision["limit_reached"] is True
    assert decision["stop"] is False
    with pytest.raises(stats.StatsError, match="6"):
        tracker.record(28_000, 6.0)


def test_checkpoint_tracker_latches_early_stop_best_and_rejects_more() -> None:
    tracker = stats.CheckpointTracker()
    first = tracker.record(4_000, 10.0)
    assert first["stop"] is False
    assert tracker.record(8_000, 5.0)["consecutive_below"] == 1
    decision = tracker.record(12_000, 5.0)
    assert decision["stop"] is True
    assert decision["stop_reason"] == "consecutive_below_threshold"
    assert decision["best_index"] == 4_000
    assert tracker.stopped is True
    with pytest.raises(stats.StatsError):
        tracker.record(16_000, 12.0)


def test_checkpoint_tracker_requires_increasing_indexes() -> None:
    tracker = stats.CheckpointTracker()
    tracker.record(4_000, 0.0)
    with pytest.raises(stats.StatsError):
        tracker.record(4_000, 1.0)
    with pytest.raises(stats.StatsError):
        tracker.record(3_000, 1.0)


def test_early_stop_and_select_best_reject_empty_or_bad_history_and_thresholds() -> None:
    with pytest.raises(stats.StatsError):
        stats.early_stop_decision([])
    with pytest.raises(stats.StatsError):
        stats.early_stop_decision([1.0, float("nan")])
    with pytest.raises(stats.StatsError):
        stats.early_stop_decision([1.0, float("inf")])
    with pytest.raises(stats.StatsError):
        stats.early_stop_decision("10.0")
    with pytest.raises(stats.StatsError):
        stats.early_stop_decision([1.0], threshold_pp=0.0)
    with pytest.raises(stats.StatsError):
        stats.early_stop_decision([1.0], threshold_pp=-5.0)
    with pytest.raises(stats.StatsError):
        stats.early_stop_decision([1.0], threshold_pp=True)
    with pytest.raises(stats.StatsError):
        stats.select_best_checkpoint([])


# ---------------------------------------------------------------------------
# 最终主判据：两个共同主判据 + 两线方向 + guardrail 覆盖
# ---------------------------------------------------------------------------


def _main_comparisons() -> dict[str, dict]:
    return {
        "ppo_minus_bc": {"mean_pp": 2.0, "ci95_pp": [0.001, 4.0]},
        "ppo_minus_bc_plus": {"mean_pp": 1.0, "ci95_pp": [0.001, 2.0]},
    }


def _two_lines() -> dict[str, float]:
    return {"ppo-1": 0.5, "ppo-2": 1.5}


def test_main_decision_requires_both_primary_criteria_with_exact_boundaries() -> None:
    passing = stats.main_decision(
        _main_comparisons(),
        guardrail_status="not_triggered",
        line_directions=_two_lines(),
    )
    assert passing["passed"] is True
    assert passing["status"] == "technically_feasible"
    assert passing["guardrail_status"] == "not_triggered"
    assert passing["guardrail_triggered"] is False
    assert passing["control_weak"] is False
    assert passing["relative_to_bc"]["mean_ok"] is True
    assert passing["relative_to_bc"]["lower_ok"] is True
    assert passing["relative_to_bc_plus"]["passed"] is True
    assert passing["line_directions"]["passed"] is True

    mean_short = _main_comparisons()
    mean_short["ppo_minus_bc"] = {"mean_pp": 1.999, "ci95_pp": [0.1, 4.0]}
    assert stats.main_decision(
        mean_short, guardrail_status="not_triggered", line_directions=_two_lines()
    )["status"] == "criteria_not_met"

    lower_zero = _main_comparisons()
    lower_zero["ppo_minus_bc"] = {"mean_pp": 2.0, "ci95_pp": [0.0, 4.0]}
    lower_zero_result = stats.main_decision(
        lower_zero, guardrail_status="not_triggered", line_directions=_two_lines()
    )
    assert lower_zero_result["passed"] is False
    assert lower_zero_result["relative_to_bc"]["mean_ok"] is True
    assert lower_zero_result["relative_to_bc"]["lower_ok"] is False

    bc_plus_zero = _main_comparisons()
    bc_plus_zero["ppo_minus_bc_plus"] = {"mean_pp": 1.0, "ci95_pp": [0.0, 2.0]}
    bc_plus_zero_result = stats.main_decision(
        bc_plus_zero, guardrail_status="not_triggered", line_directions=_two_lines()
    )
    assert bc_plus_zero_result["passed"] is False
    assert bc_plus_zero_result["relative_to_bc_plus"]["passed"] is False

    only_bc = _main_comparisons()
    only_bc["ppo_minus_bc_plus"] = {"mean_pp": 0.5, "ci95_pp": [0.0, 1.0]}
    only_bc_result = stats.main_decision(
        only_bc, guardrail_status="not_triggered", line_directions=_two_lines()
    )
    assert only_bc_result["passed"] is False
    assert only_bc_result["status"] == "criteria_not_met"


def test_main_decision_checks_every_line_direction_against_bc_strictly_positive() -> None:
    zero_line = stats.main_decision(
        _main_comparisons(),
        guardrail_status="not_triggered",
        line_directions={"ppo-1": 0.0, "ppo-2": 1.0},
    )
    assert zero_line["passed"] is False
    assert zero_line["line_directions"]["passed"] is False
    negative_line = stats.main_decision(
        _main_comparisons(),
        guardrail_status="not_triggered",
        line_directions={"ppo-1": -0.1, "ppo-2": 1.0},
    )
    assert negative_line["passed"] is False
    assert negative_line["line_directions"]["passed"] is False
    assert "ppo-1" in negative_line["reasons"][-1] or any(
        "ppo-1" in reason for reason in negative_line["reasons"]
    )


def test_main_decision_does_not_apply_multiplicity_correction() -> None:
    minimal = {
        "ppo_minus_bc": {"mean_pp": 2.0, "ci95_pp": [1e-9, 4.0]},
        "ppo_minus_bc_plus": {"mean_pp": 0.001, "ci95_pp": [1e-9, 2.0]},
    }
    result = stats.main_decision(
        minimal,
        guardrail_status="not_triggered",
        line_directions={"ppo-1": 1e-9, "ppo-2": 1e-9},
    )
    assert result["passed"] is True
    assert result["multiplicity_correction"] == "none"
    assert result["criteria_count"] == 2
    assert "不做多重性校正" in result["note"]


def test_main_decision_guardrail_trigger_overrides_and_weak_control_restricts_claims() -> None:
    triggered = stats.main_decision(
        _main_comparisons(),
        guardrail_status="guardrail_triggered",
        line_directions=_two_lines(),
    )
    assert triggered["status"] == "guardrail_triggered"
    assert triggered["passed"] is False
    assert triggered["technically_feasible"] is False
    assert triggered["guardrail_triggered"] is True
    assert any("guardrail" in reason for reason in triggered["reasons"])

    guardrail_summary = stats.guardrail_decision(
        {"mean_pp": -2.0, "ci95_pp": [-5.0, -0.1]}
    )
    from_summary = stats.main_decision(
        _main_comparisons(),
        guardrail_status=guardrail_summary,
        line_directions=_two_lines(),
    )
    assert from_summary["status"] == "guardrail_triggered"
    assert from_summary["guardrail_status"] == "guardrail_triggered"

    weak = stats.main_decision(
        _main_comparisons(),
        guardrail_status="control_weak",
        line_directions=_two_lines(),
    )
    assert weak["passed"] is True
    assert weak["control_weak"] is True
    assert weak["status"] == "technically_feasible"
    rendered = json.dumps(weak, ensure_ascii=False)
    assert "已排除继续模仿" not in rendered
    assert "排除继续模仿" in rendered
    assert "须用户裁定" in rendered
    assert "不是非劣检验" in weak["note"]


def test_main_decision_accepts_documented_comparison_aliases_and_full_result() -> None:
    aliased = {
        "mean_ppo_minus_bc": {"mean_pp": 2.5, "ci95_pp": [0.2, 4.0]},
        "mean_ppo_minus_bc_plus": {"mean_pp": 1.0, "ci95_pp": [0.1, 2.0]},
    }
    aliased_result = stats.main_decision(
        aliased,
        guardrail_status="not_triggered",
        line_directions={
            "ppo-1": {"mean_pp": 0.5},
            "ppo-2": {"mean_pp": 1.5},
        },
    )
    assert aliased_result["passed"] is True
    assert aliased_result["relative_to_bc"]["comparison"] == "mean_ppo_minus_bc"
    assert aliased_result["line_directions"]["values"] == {
        "ppo-1": 0.5,
        "ppo-2": 1.5,
    }

    full_result = {
        "n": 4,
        "resamples": 10,
        "seed": 1,
        "method": "synthetic",
        "comparisons": _main_comparisons(),
    }
    nested = stats.main_decision(
        full_result,
        guardrail_status="not_triggered",
        line_directions=[1.0, 2.0],
    )
    assert nested["passed"] is True
    assert nested["relative_to_bc"]["comparison"] == "ppo_minus_bc"
    assert nested["line_directions"]["values"] == {"line_1": 1.0, "line_2": 2.0}


def test_main_decision_rejects_missing_primary_keys_and_bad_inputs() -> None:
    with pytest.raises(stats.StatsError):
        stats.main_decision(
            {"ppo_minus_bc": _main_comparisons()["ppo_minus_bc"]},
            guardrail_status="not_triggered",
            line_directions=_two_lines(),
        )
    with pytest.raises(stats.StatsError):
        stats.main_decision(
            {"ppo_minus_bc_plus": _main_comparisons()["ppo_minus_bc_plus"]},
            guardrail_status="not_triggered",
            line_directions=_two_lines(),
        )
    with pytest.raises(stats.StatsError):
        stats.main_decision(
            _main_comparisons(),
            guardrail_status="what",
            line_directions=_two_lines(),
        )
    with pytest.raises(stats.StatsError):
        stats.main_decision(
            _main_comparisons(),
            guardrail_status="not_triggered",
            line_directions={"ppo-1": 1.0},
        )
    with pytest.raises(stats.StatsError):
        stats.main_decision(
            _main_comparisons(),
            guardrail_status="not_triggered",
            line_directions=[1.0, 2.0, 3.0],
        )
    malformed = _main_comparisons()
    malformed["ppo_minus_bc"] = {"mean_pp": "x", "ci95_pp": [0.0, 1.0]}
    with pytest.raises(stats.StatsError):
        stats.main_decision(
            malformed,
            guardrail_status="not_triggered",
            line_directions=_two_lines(),
        )


# ---------------------------------------------------------------------------
# 角色风险：分层报告、-2pp / 上界 0 边界、BC 与 BC+ 两侧、位置字段
# ---------------------------------------------------------------------------


def _negative_rows(
    role: str, count: int, negatives: int, *, arm: str = "bc_plus"
) -> list[dict]:
    rows = []
    for index in range(count):
        row = {
            "role": role,
            "ppo": "loss",
            "bc": "loss",
            "bc_plus": "loss",
        }
        row[arm] = "win" if index < negatives else "loss"
        rows.append(row)
    return rows


def test_role_risk_reports_strata_and_flags_bc_plus_at_minus_two_pp() -> None:
    rows = _negative_rows("landlord", 200, 4) + [
        {
            "role": "farmer",
            "ppo": "win",
            "bc": "win",
            "bc_plus": "win",
        }
        for _ in range(5)
    ]
    result = stats.role_risk_decision(
        rows,
        [("ppo", "bc"), ("ppo", "bc_plus")],
        resamples=1_000,
    )
    assert result["group_field"] == "role"
    assert result["resamples"] == 1_000
    assert result["threshold_pp"] == 2.0
    assert result["trigger_pp"] == -2.0
    assert result["risk"] is True
    assert set(result["groups"]) == {"landlord", "farmer"}
    landlord = result["groups"]["landlord"]
    assert landlord["n"] == 200
    assert landlord["risk"] is True
    bc_comparison = landlord["comparisons"]["ppo_minus_bc"]
    assert bc_comparison["n"] == 200
    assert bc_comparison["mean_pp"] == pytest.approx(0.0)
    assert bc_comparison["risk"] is False
    bc_plus = landlord["comparisons"]["ppo_minus_bc_plus"]
    assert bc_plus["n"] == 200
    assert bc_plus["mean_pp"] == pytest.approx(-2.0)
    assert bc_plus["ci95_pp"][1] < 0.0
    assert bc_plus["ci95_upper_pp"] < 0.0
    assert bc_plus["risk"] is True
    farmer = result["groups"]["farmer"]
    assert farmer["n"] == 5
    assert farmer["risk"] is False
    assert any(
        "landlord" in reason and "ppo_minus_bc_plus" in reason
        for reason in result["reasons"]
    )


def test_role_risk_requires_upper_ci_strictly_below_zero() -> None:
    rows = _negative_rows("landlord", 100, 2, arm="bc")
    result = stats.role_risk_decision(
        rows,
        [("ppo", "bc")],
        resamples=1_000,
    )
    summary = result["groups"]["landlord"]["comparisons"]["ppo_minus_bc"]
    assert summary["mean_pp"] == pytest.approx(-2.0)
    assert summary["ci95_pp"][1] == pytest.approx(0.0)
    assert summary["risk"] is False
    assert result["risk"] is False
    assert result["reasons"] == []


def test_role_risk_requires_mean_at_most_minus_two_pp() -> None:
    rows = _negative_rows("farmer", 400, 4, arm="bc")
    result = stats.role_risk_decision(
        rows,
        [("ppo", "bc")],
        resamples=1_000,
    )
    summary = result["groups"]["farmer"]["comparisons"]["ppo_minus_bc"]
    assert summary["mean_pp"] == pytest.approx(-1.0)
    assert summary["ci95_pp"][1] < 0.0
    assert summary["risk"] is False
    assert result["risk"] is False


def test_role_risk_accepts_numeric_arm_values_and_inclusive_minus_two_boundary() -> None:
    rows = [
        {"role": "farmer", "ppo": 0.0, "bc": 0.02}
        for _ in range(10)
    ]
    result = stats.role_risk_decision(
        rows,
        [("ppo", "bc")],
        resamples=50,
    )
    summary = result["groups"]["farmer"]["comparisons"]["ppo_minus_bc"]
    assert summary["mean_pp"] == pytest.approx(-2.0)
    assert summary["ci95_pp"][1] < 0.0
    assert summary["risk"] is True
    assert result["risk"] is True


def test_role_risk_uses_position_when_role_absent_and_honors_group_field() -> None:
    position_rows = [
        {"position": "landlord", "ppo": "win", "bc": "loss"},
        {"position": "landlord", "ppo": "loss", "bc": "loss"},
        {"position": "first_farmer", "ppo": "win", "bc": "win"},
    ]
    by_position = stats.role_risk_decision(
        position_rows,
        [("ppo", "bc")],
        resamples=50,
    )
    assert by_position["group_field"] == "position"
    assert set(by_position["groups"]) == {"landlord", "first_farmer"}
    assert by_position["groups"]["landlord"]["n"] == 2

    both_fields = [
        {"role": "farmer", "position": "landlord", "ppo": "win", "bc": "win"},
        {"role": "farmer", "position": "second_farmer", "ppo": "loss", "bc": "loss"},
    ]
    by_role = stats.role_risk_decision(both_fields, [("ppo", "bc")], resamples=50)
    assert by_role["group_field"] == "role"
    assert set(by_role["groups"]) == {"farmer"}
    explicit_position = stats.role_risk_decision(
        both_fields,
        [("ppo", "bc")],
        resamples=50,
        group_field="position",
    )
    assert explicit_position["group_field"] == "position"
    assert set(explicit_position["groups"]) == {"landlord", "second_farmer"}


def test_role_risk_rejects_bad_rows_labels_arms_and_options() -> None:
    good = [{"role": "farmer", "ppo": "win", "bc": "loss"}]
    with pytest.raises(stats.StatsError):
        stats.role_risk_decision([], [("ppo", "bc")], resamples=10)
    with pytest.raises(stats.StatsError):
        stats.role_risk_decision(
            [{"ppo": "win", "bc": "loss"}],
            [("ppo", "bc")],
            resamples=10,
        )
    with pytest.raises(stats.StatsError):
        stats.role_risk_decision(
            [{"role": "farmer", "ppo": "win"}],
            [("ppo", "bc")],
            resamples=10,
        )
    with pytest.raises(stats.StatsError):
        stats.role_risk_decision(
            [{"role": "farmer", "ppo": "error", "bc": "loss"}],
            [("ppo", "bc")],
            resamples=10,
        )
    with pytest.raises(stats.StatsError):
        stats.role_risk_decision(
            [{"role": "farmer", "ppo": True, "bc": "loss"}],
            [("ppo", "bc")],
            resamples=10,
        )
    with pytest.raises(stats.StatsError):
        stats.role_risk_decision(good, [("ppo", "bc")], resamples=0)
    with pytest.raises(stats.StatsError):
        stats.role_risk_decision(
            good, [("ppo", "bc")], resamples=10, threshold_pp=0.0
        )
    with pytest.raises(stats.StatsError):
        stats.role_risk_decision(good, [("ppo", "unknown")], resamples=10)
    with pytest.raises(stats.StatsError):
        stats.role_risk_decision(good, [], resamples=10)
    with pytest.raises(stats.StatsError):
        stats.role_risk_decision(
            good, [("ppo", "bc")], resamples=10, group_field="seat"
        )


# ---------------------------------------------------------------------------
# 价值头诊断：Brier / ECE（辅助，不设门）
# ---------------------------------------------------------------------------


def test_value_diagnostics_known_small_example_and_reliability_bins() -> None:
    result = stats.value_diagnostics(
        [0.1, 0.9, 0.4],
        ["loss", "win", "loss"],
        bins=10,
    )
    assert result["n"] == 3
    assert result["bins"] == 10
    assert result["brier"] == pytest.approx(0.06)
    assert result["brier_score"] == pytest.approx(0.06)
    assert result["ece"] == pytest.approx(0.2)
    reliability = {entry["lo"]: entry for entry in result["reliability"]}
    assert set(reliability) == {0.1, 0.4, 0.9}
    assert reliability[0.1]["count"] == 1
    assert reliability[0.1]["mean_probability"] == pytest.approx(0.1)
    assert reliability[0.1]["mean_label"] == pytest.approx(0.0)
    assert reliability[0.9]["hi"] == pytest.approx(1.0)
    assert reliability[0.9]["mean_label"] == pytest.approx(1.0)
    assert reliability[0.4]["mean_probability"] == pytest.approx(0.4)


def test_value_diagnostics_treats_draw_as_half_not_loss() -> None:
    draw = stats.value_diagnostics([0.5], ["draw"], bins=10)
    loss = stats.value_diagnostics([0.5], ["loss"], bins=10)
    assert draw["brier"] == pytest.approx(0.0)
    assert draw["ece"] == pytest.approx(0.0)
    assert draw["reliability"][0]["mean_label"] == pytest.approx(0.5)
    assert loss["brier"] == pytest.approx(0.25)


def test_value_diagnostics_ece_bins_and_numeric_soft_targets() -> None:
    one_bin = stats.value_diagnostics([0.1, 0.2], ["win", "loss"], bins=1)
    ten_bins = stats.value_diagnostics([0.1, 0.2], ["win", "loss"], bins=10)
    for result in (one_bin, ten_bins):
        assert result["brier"] == pytest.approx(0.425)
    assert one_bin["ece"] == pytest.approx(0.35)
    assert ten_bins["ece"] == pytest.approx(0.55)
    numeric = stats.value_diagnostics([0.9, 0.1], [1.0, 0.0], bins=10)
    assert numeric["brier"] == pytest.approx(0.01)
    assert numeric["ece"] == pytest.approx(0.1)


def test_value_diagnostics_rejects_bad_lengths_labels_bins_and_probabilities() -> None:
    with pytest.raises(stats.StatsError):
        stats.value_diagnostics([0.5, 0.5], ["win"])
    with pytest.raises(stats.StatsError):
        stats.value_diagnostics([], [])
    for bad_label in ("error", "timeout", "unfinished", None):
        with pytest.raises(stats.StatsError):
            stats.value_diagnostics([0.5], [bad_label])
    for bad_probability in (1.1, -0.1, float("nan"), float("inf"), True):
        with pytest.raises(stats.StatsError):
            stats.value_diagnostics([bad_probability], ["win"])
    for bad_target in (1.5, -0.1, True):
        with pytest.raises(stats.StatsError):
            stats.value_diagnostics([0.5], [bad_target])
    for bad_bins in (0, -1, True, 1.5):
        with pytest.raises(stats.StatsError):
            stats.value_diagnostics([0.5], ["win"], bins=bad_bins)


# ---------------------------------------------------------------------------
# 门禁：统计面与测试本身不 import NumPy / torch；公共名字齐全
# ---------------------------------------------------------------------------


def _imported_roots(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def test_stats_module_and_this_test_do_not_import_numpy_or_torch() -> None:
    for path in (Path(stats.__file__), Path(__file__)):
        assert {"numpy", "torch"}.isdisjoint(_imported_roots(path))


def test_public_api_names_are_frozen_and_exported() -> None:
    required = (
        "PAIRED_BOOTSTRAP_SEED",
        "PAIRED_BOOTSTRAP_RESAMPLES",
        "MAIN_MIN_IMPROVEMENT_PP",
        "BC_PLUS_GUARDRAIL_PP",
        "EARLY_STOP_PP",
        "ROLE_RISK_PP",
        "StatsError",
        "outcome_indicator",
        "value_label",
        "reward",
        "percentile",
        "paired_bootstrap",
        "guardrail_decision",
        "early_stop_decision",
        "select_best_checkpoint",
        "role_risk_decision",
        "main_decision",
        "value_diagnostics",
    )
    for name in required:
        assert hasattr(stats, name)
        assert name in stats.__all__

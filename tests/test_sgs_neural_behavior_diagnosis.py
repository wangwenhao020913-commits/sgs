"""ai-neural-pilot 票 07：训练行为只读诊断的纯函数测试。

门禁 .venv 不装 NumPy；这里只测候选语义键分类、softmax / 熵 / KL / TV、同副胜负转移
和角色位置函数。真实前向与固定 val 缓存核对在训练 venv 的受控入口跑。
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT / "tools", ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from sgs_neural import behavior_diagnosis as diagnosis  # noqa: E402


def _key(action: dict, material: list[int] | None = None) -> str:
    return json.dumps(
        {"action": action, "material_before": material or [0, 0]},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def test_frozen_diagnosis_constants_and_position_vocabulary() -> None:
    assert diagnosis.EXPECTED_DECISIONS == 32_609
    assert diagnosis.EXPECTED_MULTI_CANDIDATE == 25_409
    assert diagnosis.EXPECTED_SINGLE_CANDIDATE == 7_200
    assert diagnosis.EXPECTED_CANDIDATES == 126_807
    assert diagnosis.CHECKPOINT_GAMES == (4, 8, 12, 16, 20, 24)
    assert tuple(diagnosis.CHECKPOINT_BLOCKS) == diagnosis.CHECKPOINT_GAMES
    assert diagnosis.POSITIONS == ("landlord", "first_farmer", "second_farmer")
    assert diagnosis.TOP_CHANGE_CATEGORIES == (
        "play_to_end",
        "end_to_play",
        "target_only",
        "other_move",
    )


def test_action_change_category_is_target_only_and_semantic_not_card_id() -> None:
    base = {"kind": "UseCard", "targets": [0], "designations": []}
    target = {"kind": "UseCard", "targets": [2], "designations": []}
    assert diagnosis.action_change_category(_key(base), _key(base)) is None
    assert (
        diagnosis.action_change_category(_key(base), _key(target))
        == "target_only"
    )
    # 目标相同但 designation 变了，不是“仅换目标”。
    designation = {"kind": "UseCard", "targets": [0], "designations": [1]}
    assert (
        diagnosis.action_change_category(_key(base), _key(designation))
        == "other_move"
    )
    # 仅公开材料先后不同，也不是“仅换目标”。
    assert (
        diagnosis.action_change_category(_key(base), _key(base, [1, 0]))
        == "other_move"
    )
    # 不同主牌 / 不同构造子。
    different_card = {
        "kind": "UseCard",
        "card": {"type": "slash", "suit": "spade", "rank": 8},
        "targets": [0],
        "designations": [],
    }
    assert (
        diagnosis.action_change_category(_key(base), _key(different_card))
        == "other_move"
    )
    assert json.loads(_key(base))["action"]["targets"] == [0]


def test_action_change_category_separates_play_and_end_phase() -> None:
    play = _key({"kind": "UseCard", "targets": [0], "designations": []})
    end = _key({"kind": "EndPhase"})
    assert diagnosis.action_change_category(play, end) == "play_to_end"
    assert diagnosis.action_change_category(end, play) == "end_to_play"
    assert diagnosis.action_change_category(end, _key({"kind": "EndPhase"})) is None


def test_distribution_stats_has_stable_softmax_entropy_and_ties() -> None:
    uniform = diagnosis.distribution_stats([0.0, 0.0, 0.0], [True, True, True])
    assert uniform["top_index"] == 0
    assert uniform["second_index"] == 1
    assert uniform["margin"] == pytest.approx(0.0)
    assert uniform["entropy"] == pytest.approx(math.log(3.0))
    assert uniform["exact_tie"] is True
    assert uniform["near_tie"] == {"1e-06": True, "0.0001": True, "0.001": True}

    separated = diagnosis.distribution_stats([2.0, 1.0], [True, True])
    assert separated["top_index"] == 0
    assert separated["margin"] == pytest.approx(0.4621171572600098)
    assert separated["exact_tie"] is False
    assert separated["near_tie"]["1e-06"] is False

    single = diagnosis.distribution_stats([4.0], [True])
    assert single["top_index"] == 0
    assert single["second_index"] is None
    assert single["margin"] == 0.0
    assert single["entropy"] == 0.0
    assert single["exact_tie"] is False


def test_distribution_stats_uses_deterministic_first_candidate_for_ties() -> None:
    result = diagnosis.distribution_stats([1.0, 1.0, 0.0], [True, True, True])
    assert result["top_index"] == 0
    assert result["second_index"] == 1
    assert result["margin"] == 0.0
    assert result["exact_tie"] is True


def test_distribution_difference_reports_kl_direction_and_total_variation() -> None:
    left = [math.log(0.5), math.log(0.5)]
    right = [math.log(0.25), math.log(0.75)]
    result = diagnosis.distribution_difference(left, right, [True, True])
    expected_kl = 0.5 * math.log(0.5 / 0.25) + 0.5 * math.log(0.5 / 0.75)
    assert result["kl_left_right"] == pytest.approx(expected_kl)
    assert result["tv"] == pytest.approx(0.25)
    assert result["left_entropy"] == pytest.approx(math.log(2.0))
    reverse = diagnosis.distribution_difference(right, left, [True, True])
    assert reverse["kl_left_right"] != pytest.approx(expected_kl)
    assert reverse["tv"] == pytest.approx(0.25)


def test_dev_transitions_pair_by_seed_and_count_nonwins_as_nonwins() -> None:
    first = {1: "win", 2: "loss", 3: "win", 4: "draw"}
    second = {1: "loss", 2: "win", 3: "win", 4: "loss"}
    result = diagnosis.dev_transitions(first, second)
    assert result == {
        "deals": 4,
        "nonwin_to_win": 1,
        "win_to_nonwin": 1,
        "win_to_win": 1,
        "nonwin_to_nonwin": 1,
        "seeds_match": True,
    }
    with pytest.raises(diagnosis.BehaviorDiagnosisError):
        diagnosis.dev_transitions({1: "win"}, {2: "win"})
    with pytest.raises(diagnosis.BehaviorDiagnosisError):
        diagnosis.dev_transitions({1: "win"}, {1: "error"})


def test_position_from_snapshot_uses_landlord_and_learning_seat() -> None:
    snapshot = {
        "body": {
            "view": {
                "players": [
                    {"seat": 0, "identity": "ally"},
                    {"seat": 1, "identity": "enemy"},
                    {"seat": 2, "identity": "ally"},
                ]
            }
        }
    }
    # 地主座位 1；从地主起顺时针一席（seat 2）为先手农民，seat 0 为后手农民。
    assert diagnosis._position_from_snapshot(snapshot, 2) == "first_farmer"
    assert diagnosis._position_from_snapshot(snapshot, 1) == "landlord"
    assert diagnosis._position_from_snapshot(snapshot, 0) == "second_farmer"
    broken = dict(snapshot)
    broken["body"] = {"view": {"players": [{"seat": 0, "identity": "ally"}]}}
    with pytest.raises(diagnosis.BehaviorDiagnosisError):
        diagnosis._position_from_snapshot(broken, 0)


def _diagnostic_conclusion_input(ppo_changes: int = 120) -> dict:
    checkpoints = []
    models: dict[str, dict] = {}

    def observation(n: int) -> dict:
        categories = {
            "play_to_end": 0,
            "end_to_play": 0,
            "target_only": 0,
            "other_move": n,
        }
        return {
            "vs_bc": {
                "changed": n,
                "unchanged": 1000 - n,
                "denominator": 1000,
                "categories": dict(categories),
                "by_position": {
                    position: {
                        "changed": n,
                        "denominator": 1000,
                        "categories": dict(categories),
                    }
                    for position in diagnosis.POSITIONS
                },
            },
            "vs_line_4k": None,
        }

    models["bc"] = observation(0)
    models["bc_plus"] = observation(67)
    for line in ("ppo-1", "ppo-2"):
        for games in range(4, 25, 4):
            arm = f"{line}-{games}k"
            models[arm] = observation(ppo_changes)
            checkpoints.append(
                {
                    "line": line,
                    "arm": arm,
                    "checkpoint_games": games,
                    "selected": False,
                    "mean_pp": 0.0,
                    "ci95_pp": [-1.0, 1.0],
                    "ci_includes_zero": True,
                }
            )
    return {
        "dev": {
            "checkpoints": checkpoints,
            "all_12_ci_include_zero": True,
        },
        "top_action_changes": {"by_model": models},
    }


def test_development_intervals_alone_never_prove_stable_gain() -> None:
    for count, mean in ((12, -3.0), (1, -3.0), (1, 3.0)):
        data = _diagnostic_conclusion_input()
        data["dev"]["all_12_ci_include_zero"] = False
        for point in data["dev"]["checkpoints"][:count]:
            point.update(
                mean_pp=mean,
                ci95_pp=[mean - 1.0, mean + 1.0],
                ci_includes_zero=False,
            )
        result = diagnosis._conclusion(data)
        assert result["status"] != "stable_gain"
        assert result["status"] == "changed_with_unconfirmed_dev_signal"
        assert "12 个检查点相对 BC 的区间均含零" not in result["mechanism_text"]


def test_bc_plus_only_is_not_ppo_training_drift() -> None:
    result = diagnosis._conclusion(_diagnostic_conclusion_input(ppo_changes=0))
    assert result["material_top_change"] is False
    assert result["max_top_change_fraction"] == 0.0
    assert result["status"] == "few_top_changes"


def test_actual_ppo_drift_is_kept_when_dev_intervals_are_inconclusive() -> None:
    result = diagnosis._conclusion(_diagnostic_conclusion_input())
    assert result["material_top_change"] is True
    assert result["status"] == "changed_but_no_stable_return"
    assert result["dev_interval_zero_count"] == 12
    assert result["final_selected_ci_all_include_zero"] is None


def _all_nonzero_opposite_data() -> dict:
    data = _diagnostic_conclusion_input()
    for point in data["dev"]["checkpoints"]:
        mean = -3.0 if point["line"] == "ppo-1" else 3.0
        point.update(
            mean_pp=mean,
            ci95_pp=[mean - 1.0, mean + 1.0],
            ci_includes_zero=False,
        )
    data["dev"]["all_12_ci_include_zero"] = False
    return data


def _summary_report(data: dict) -> dict:
    top = data["top_action_changes"]["by_model"]
    distributions = {}
    for model_id in top:
        distributions[model_id] = {
            "overall": {
                "n": 25_409,
                "margin": {"mean": 0.5, "median": 0.5},
                "entropy": {"mean": 0.1, "median": 0.01},
                "kl_model_minus_bc": {"mean": 0.1, "median": 0.01},
                "tv": {"mean": 0.1, "median": 0.01},
            },
            "top_changed": {"n": 100},
            "top_unchanged": {
                "n": 25_309,
                "probability_changed": {"n": 20_000, "fraction": 20_000 / 25_309},
            },
            "ties": {
                "exact": 0,
                "near_logit_gap": {"1e-06": 0, "0.0001": 0, "0.001": 0},
            },
        }
    dev = dict(data["dev"])
    dev["transitions_4k_to_24k"] = {
        "ppo-1": {
            "nonwin_to_win": 26,
            "win_to_nonwin": 41,
            "win_to_win": 242,
            "nonwin_to_nonwin": 203,
            "deals": 512,
        },
        "ppo-2": {
            "nonwin_to_win": 34,
            "win_to_nonwin": 29,
            "win_to_win": 253,
            "nonwin_to_nonwin": 196,
            "deals": 512,
        },
    }
    dev["final_context_for_selected"] = {}
    report = {
        "generated_utc": "2026-12-22T00:00:00+00:00",
        "denominators": {
            "decisions": 32_609,
            "multi_candidate": 25_409,
            "single_candidate": 7_200,
        },
        "binding": {
            "rows_reencoded": 32_609,
            "candidates_reencoded": 126_807,
            "float32_vs_double_state_max_abs_diff": 2.38e-7,
            "float32_vs_double_action_max_abs_diff": 5.29e-8,
        },
        "precision": {
            "live_reencoded_sensitivity": {"top_action_differences_total": 0}
        },
        "top_action_changes": data["top_action_changes"],
        "distributions": distributions,
        "dev": dev,
        "training_blocks": {
            "ppo-1": {
                "periods_by_checkpoint": {
                    "4k": {
                        "block_range": [0, 3],
                        "aux_updates": 1275,
                        "snapshot_games": 0,
                        "games": 4000,
                        "snapshot_fraction": 0.0,
                        "clip_fraction_mean": 0.025,
                        "value_loss_mean": 0.52,
                        "grad_norm_max": 12.64,
                    }
                },
                "note": "test training note",
            }
        },
        "limitations": ["test limitation"],
    }
    report["conclusion"] = diagnosis._conclusion(report)
    return report


def test_counterexample_warning_and_mechanism_text_read_actual_24k_cis() -> None:
    data = _all_nonzero_opposite_data()
    result = diagnosis._conclusion(data)
    assert result["status"] == "changed_with_unconfirmed_dev_signal"
    assert result["line_evidence_opposite"] is True
    assert "12 个检查点中 12 个相对 BC 的区间不含零" in result["mechanism_text"]
    assert "12 个检查点相对 BC 的区间均含零" not in result["mechanism_text"]
    assert "区间均含零" not in result["mechanism_text"]
    assert "24k 区间：ppo-1 [-4.000, -2.000]" in result["mechanism_text"]
    assert "ppo-2 [+2.000, +4.000]" in result["mechanism_text"]
    report = {
        "conclusion": result,
        "dev": data["dev"],
        "precision": {
            "live_reencoded_sensitivity": {"top_action_differences_total": 0}
        },
    }
    warnings = diagnosis._warnings(report)
    assert any("24k 区间" in warning for warning in warnings)
    assert all("区间均含零" not in warning for warning in warnings)


def test_warning_keeps_all_zero_phrase_only_when_all_24k_cis_include_zero() -> None:
    data = _diagnostic_conclusion_input()
    for point in data["dev"]["checkpoints"]:
        if point["checkpoint_games"] == 24:
            if point["line"] == "ppo-1":
                point.update(mean_pp=-1.0, ci95_pp=[-2.0, 0.5])
            else:
                point.update(mean_pp=1.0, ci95_pp=[-0.5, 2.0])
    result = diagnosis._conclusion(data)
    report = {
        "conclusion": result,
        "dev": data["dev"],
        "precision": {
            "live_reencoded_sensitivity": {"top_action_differences_total": 0}
        },
    }
    warnings = diagnosis._warnings(report)
    assert any("24k 区间均含零" in warning for warning in warnings)


def test_summary_render_uses_actual_interval_count_and_no_contradiction() -> None:
    data = _all_nonzero_opposite_data()
    report = _summary_report(data)
    summary = diagnosis.render_summary_markdown(report)
    assert "12 个检查点中 12 个相对 BC 的区间不含 0" in summary
    assert "全部包含 0" not in summary
    assert "区间均含零" not in summary
    assert "24k 区间：ppo-1 [-4.000, -2.000]" in summary


def test_dev_interval_note_uses_actual_zero_count() -> None:
    data = _diagnostic_conclusion_input()
    all_zero = diagnosis._dev_interval_note(data["dev"]["checkpoints"])
    assert all_zero == "12 个开发检查点相对 BC 的 95% 区间全部包含 0"
    data = _all_nonzero_opposite_data()
    none_zero = diagnosis._dev_interval_note(data["dev"]["checkpoints"])
    assert none_zero == (
        "12 个开发检查点相对 BC 的 95% 区间中 0 个包含 0、12 个不包含 0"
    )


def test_material_top_change_threshold_is_inclusive_at_one_percent() -> None:
    below = diagnosis._conclusion(_diagnostic_conclusion_input(ppo_changes=9))
    at = diagnosis._conclusion(_diagnostic_conclusion_input(ppo_changes=10))
    assert below["material_top_change"] is False
    assert below["status"] == "few_top_changes"
    assert at["material_top_change"] is True
    assert at["status"] == "changed_but_no_stable_return"
    assert at["material_top_change_threshold_fraction"] == 0.01

"""ai-neural-pilot 票 06：独立复算工具（纯 Python，合成夹具，不读 `.scratch` 产物）。

测试只走 ``sgs_neural.recompute`` 的公开面：标签映射、共同重采样的配对 bootstrap、两个共同
主判据、BC+ guardrail、四臂/直接交锋/参照的逐副复算、账本与预算、冻结摘要、种子批互斥、
注册表重复 / 归档扫描，以及可见快照重编码校验。所有输入都是合成数据；期望值来自手算、
二项分布小例或明确写入的种子读数，不从实现内部反推。
"""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT / "tools", ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from sgs_neural import recompute  # noqa: E402


# ---------------------------------------------------------------------------
# 标签 / 分位数 / 配对 bootstrap 的公开语义
# ---------------------------------------------------------------------------


def test_frozen_statistical_constants_and_error_type() -> None:
    assert recompute.PAIRED_BOOTSTRAP_SEED == 20261220
    assert recompute.PAIRED_BOOTSTRAP_RESAMPLES == 10_000
    assert recompute.MAIN_MIN_IMPROVEMENT_PP == 2.0
    assert recompute.BC_PLUS_GUARDRAIL_PP == -2.0
    assert recompute.EARLY_STOP_PP == -5.0
    assert recompute.ROLE_RISK_PP == -2.0
    assert recompute.MAX_DEV_CHECKPOINTS == 6
    assert issubclass(recompute.RecomputeError, RuntimeError)


def test_win_loss_draw_values_keep_errors_out() -> None:
    assert recompute.outcome_value("win") == 1.0
    assert recompute.outcome_value("loss") == 0.0
    assert recompute.outcome_value("draw") == 0.0
    for bad in ("error", "timeout", "unfinished", "illegal", "", "WIN", None, True):
        with pytest.raises(recompute.RecomputeError):
            recompute.outcome_value(bad)


def test_percentile_is_linear_interpolation_and_rejects_unsorted() -> None:
    values = [1.0, 2.0, 3.0, 4.0]
    assert recompute.percentile(values, 0.0) == 1.0
    assert recompute.percentile(values, 0.25) == pytest.approx(1.75)
    assert recompute.percentile(values, 0.5) == pytest.approx(2.5)
    assert recompute.percentile(values, 1.0) == 4.0
    assert recompute.percentile([5.0], 0.3) == 5.0
    with pytest.raises(recompute.RecomputeError):
        recompute.percentile(values, -0.01)
    with pytest.raises(recompute.RecomputeError):
        recompute.percentile([2.0, 1.0], 0.5)


def test_paired_bootstrap_resamples_deals_not_comparisons() -> None:
    # 手算：每个比较的均值必须是逐副差的均值；同一组 seed 下重复运行必须逐字节一致。
    values = {
        "ppo": [1, 0, 1, 1, 0, 1, 0, 0, 1, 0, 1, 1],
        "bc": [0, 0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1],
        "bc_plus": [1, 1, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1],
    }
    first = recompute.paired_bootstrap(
        values, [("ppo", "bc"), ("ppo", "bc_plus")], resamples=200, seed=3
    )
    second = recompute.paired_bootstrap(
        values, [("ppo", "bc"), ("ppo", "bc_plus")], resamples=200, seed=3
    )
    assert first == second
    assert first["n"] == 12
    assert first["resamples"] == 200
    assert first["seed"] == 3
    assert first["arms_share_resamples"] is True
    assert first["comparisons"]["ppo_minus_bc"]["mean_pp"] == pytest.approx(
        (7 - 4) / 12 * 100.0
    )
    assert first["comparisons"]["ppo_minus_bc_plus"]["mean_pp"] == pytest.approx(
        (7 - 6) / 12 * 100.0
    )
    # 同一批逐副索引：左右互换只是把逐副差取反，区间应精确镜像。
    mirrored = recompute.paired_bootstrap(
        values, [("bc", "ppo"), ("bc_plus", "ppo")], resamples=200, seed=3
    )
    left = first["comparisons"]["ppo_minus_bc"]
    right = mirrored["comparisons"]["bc_minus_ppo"]
    assert right["mean_pp"] == pytest.approx(-left["mean_pp"])
    assert right["ci95_pp"] == pytest.approx(
        [-left["ci95_pp"][1], -left["ci95_pp"][0]]
    )


def test_paired_bootstrap_rejects_misaligned_and_unknown_inputs() -> None:
    values = {"a": [1, 0], "b": [0, 1]}
    with pytest.raises(recompute.RecomputeError):
        recompute.paired_bootstrap(values, [("a", "b")], resamples=0)
    with pytest.raises(recompute.RecomputeError):
        recompute.paired_bootstrap(values, [("a", "missing")], resamples=10)
    with pytest.raises(recompute.RecomputeError):
        recompute.paired_bootstrap({"a": [1], "b": [0, 1]}, [("a", "b")], resamples=10)
    with pytest.raises(recompute.RecomputeError):
        recompute.paired_bootstrap({"a": [1, "x"]}, [("a", "a")], resamples=10)
    with pytest.raises(recompute.RecomputeError):
        recompute.paired_bootstrap(values, [], resamples=10)
    with pytest.raises(recompute.RecomputeError):
        recompute.paired_bootstrap(values, [("a", "b"), ("a", "b")], resamples=10)


# ---------------------------------------------------------------------------
# 四臂最终批：逐副值 / 共同重采样 / 两个主判据 / 角色与位置
# ---------------------------------------------------------------------------


def _final_row(seed: int, arm: str, outcome: str, *, role: str, position: str):
    return {
        "seed": seed,
        "arm": arm,
        "outcome": outcome,
        "role": role,
        "position": position,
        "focus_seat": 0,
        "non_focus_policy": "ai-v16",
        "non_focus_seats": [1, 2],
        "policy_version": "test",
        "weights_sha256": "test",
    }


def _final_rows():
    # 4 副；D3 的 ppo-1 是合法平局，必须留在分母里并取 0。
    outcomes = {
        0: {"ppo-1": "win", "ppo-2": "loss", "bc": "loss", "bc_plus": "loss"},
        1: {"ppo-1": "loss", "ppo-2": "win", "bc": "loss", "bc_plus": "win"},
        2: {"ppo-1": "win", "ppo-2": "win", "bc": "loss", "bc_plus": "win"},
        3: {"ppo-1": "draw", "ppo-2": "loss", "bc": "win", "bc_plus": "loss"},
    }
    meta = {
        0: ("farmer", "first_farmer"),
        1: ("farmer", "second_farmer"),
        2: ("landlord", "landlord"),
        3: ("farmer", "first_farmer"),
    }
    rows = []
    for seed, arm_outcomes in outcomes.items():
        role, position = meta[seed]
        for arm, outcome in arm_outcomes.items():
            rows.append(_final_row(seed, arm, outcome, role=role, position=position))
    return rows


def test_final_recompute_hand_calculation_keeps_draw_in_denominator() -> None:
    result = recompute.recompute_final(_final_rows(), resamples=50, seed=7)
    assert result["n_deals"] == 4
    assert result["arms"] == ["ppo-1", "ppo-2", "bc", "bc_plus"]
    # 四个臂的胜值均值：把 draw 留在分母、值为 0。
    assert result["arm_values_pp"] == pytest.approx(
        {"ppo-1": 50.0, "ppo-2": 50.0, "bc": 25.0, "bc_plus": 50.0}
    )
    assert result["outcome_counts"]["ppo-1"] == {"draw": 1, "loss": 1, "win": 2}
    # PPO 合并臂 = (ppo-1 + ppo-2) / 2；逐副差均值手算如下。
    assert result["comparisons"]["ppo_minus_bc"]["mean_pp"] == pytest.approx(25.0)
    assert result["comparisons"]["ppo_minus_bc_plus"]["mean_pp"] == pytest.approx(0.0)
    assert result["line_directions_pp"] == pytest.approx(
        {"ppo-1": 25.0, "ppo-2": 25.0}
    )
    assert result["main_decision"]["status"] == "criteria_not_met"
    assert result["main_decision"]["relative_to_bc"]["mean_ok"] is True
    assert result["main_decision"]["relative_to_bc"]["lower_ok"] is False
    # 角色 / 位置分层样本数先按每副统计（不是每行），两者都完整保留。
    assert result["role_risk"]["groups"]["farmer"]["n"] == 3
    assert result["role_risk"]["groups"]["landlord"]["n"] == 1
    assert result["position_risk"]["groups"]["first_farmer"]["n"] == 2


def test_final_recompute_rejects_incomplete_duplicate_and_invalid_rows() -> None:
    rows = _final_rows()
    with pytest.raises(recompute.RecomputeError):
        recompute.recompute_final(rows[:-1], resamples=10)
    with pytest.raises(recompute.RecomputeError):
        recompute.recompute_final([*rows, rows[0]], resamples=10)
    bad = [dict(row) for row in rows]
    bad[0]["outcome"] = "error"
    with pytest.raises(recompute.RecomputeError):
        recompute.recompute_final(bad, resamples=10)
    mismatch = [dict(row) for row in rows]
    mismatch[0]["position"] = "landlord"
    with pytest.raises(recompute.RecomputeError):
        recompute.recompute_final(mismatch, resamples=10)


# ---------------------------------------------------------------------------
# 直接交锋 / BC 参照 / 主判据边界
# ---------------------------------------------------------------------------


def _direct_rows():
    rows = []
    for deal, (ppo_1, ppo_2, bc_1, bc_2) in enumerate(
        (("win", "loss", "loss", "win"), ("win", "win", "loss", "loss"))
    ):
        for game, (ppo_outcome, bc_outcome, ppo_seat, bc_seat) in enumerate(
            (
                (ppo_1, bc_1, 0, 1),
                (ppo_2, bc_2, 1, 0),
            ),
            start=1,
        ):
            rows.append(
                {
                    "line": "ppo-1",
                    "deal_index": deal,
                    "game": game,
                    "seed": 100 + deal,
                    "ppo_outcome": ppo_outcome,
                    "bc_outcome": bc_outcome,
                    "ppo_seat": ppo_seat,
                    "bc_seat": bc_seat,
                    "v16_seat": 2,
                    "ppo_role": "landlord" if game == 1 else "farmer",
                    "bc_role": "farmer" if game == 1 else "landlord",
                    "v16_role": "farmer",
                }
            )
    return rows


def test_direct_recompute_clusters_two_games_per_deal() -> None:
    result = recompute.recompute_direct(_direct_rows(), lines=("ppo-1",), resamples=20, seed=5)
    line = result["lines"]["ppo-1"]
    assert line["n_deals"] == 2
    assert line["games"] == 4
    assert line["mean_pp"] == pytest.approx(75.0)
    assert line["bc"]["mean_pp"] == pytest.approx(25.0)
    assert line["paired"]["mean_pp"] == pytest.approx(50.0)
    assert line["outcome_counts"] == {"loss": 1, "win": 3}


def test_direct_recompute_rejects_missing_game_or_no_seat_swap() -> None:
    rows = _direct_rows()
    with pytest.raises(recompute.RecomputeError):
        recompute.recompute_direct(rows[:-1], lines=("ppo-1",), resamples=10)
    no_swap = [dict(row) for row in rows]
    for row in no_swap:
        row["ppo_seat"] = 0
        row["bc_seat"] = 1
    with pytest.raises(recompute.RecomputeError):
        recompute.recompute_direct(no_swap, lines=("ppo-1",), resamples=10)


def _reference_rows():
    return [
        {"game_seed": 1, "bc": "win", "bc_plus": "win", "v16": "loss", "role": "farmer", "position": "first_farmer"},
        {"game_seed": 2, "bc": "win", "bc_plus": "win", "v16": "loss", "role": "landlord", "position": "landlord"},
        {"game_seed": 3, "bc": "win", "bc_plus": "win", "v16": "loss", "role": "farmer", "position": "second_farmer"},
        {"game_seed": 4, "bc": "win", "bc_plus": "win", "v16": "loss", "role": "farmer", "position": "first_farmer"},
    ]


def test_reference_recomputes_bc_and_bc_plus_against_v16_and_guardrail() -> None:
    result = recompute.recompute_reference(
        {"rows": _reference_rows()}, resamples=20, seed=5
    )
    assert result["n_deals"] == 4
    assert result["comparisons"]["bc_minus_v16"]["mean_pp"] == pytest.approx(100.0)
    assert result["comparisons"]["bc_plus_minus_v16"]["mean_pp"] == pytest.approx(100.0)
    assert result["comparisons"]["bc_plus_minus_bc"]["mean_pp"] == pytest.approx(0.0)
    assert result["guardrail"]["status"] == "not_triggered"
    assert result["groups"]["role"]["landlord"]["n"] == 1


def test_bc_plus_guardrail_boundary_is_two_conditions_not_a_noninferiority_test() -> None:
    triggered = recompute.guardrail_decision(
        {"mean_pp": -2.0, "ci95_pp": [-4.0, -0.01]}
    )
    assert triggered["triggered"] is True
    assert triggered["status"] == "guardrail_triggered"
    just_above = recompute.guardrail_decision(
        {"mean_pp": -1.99, "ci95_pp": [-4.0, -0.01]}
    )
    assert just_above["triggered"] is False
    assert just_above["status"] == "control_weak"
    upper_crosses = recompute.guardrail_decision(
        {"mean_pp": -2.0, "ci95_pp": [-4.0, 0.0]}
    )
    assert upper_crosses["triggered"] is False
    positive = recompute.guardrail_decision(
        {"mean_pp": 0.7, "ci95_pp": [-1.2, 2.6]}
    )
    assert positive["status"] == "not_triggered"


def test_main_decision_requires_both_shared_criteria_and_two_positive_lines() -> None:
    comparisons = {
        "ppo_minus_bc": {"mean_pp": 2.0, "ci95_pp": [0.001, 4.0]},
        "ppo_minus_bc_plus": {"mean_pp": 1.8, "ci95_pp": [0.001, 3.5]},
    }
    decision = recompute.main_decision(
        comparisons,
        guardrail_status="not_triggered",
        line_directions={"ppo-1": 0.5, "ppo-2": 0.4},
    )
    assert decision["passed"] is True
    assert decision["status"] == "technically_feasible"
    assert decision["multiplicity_correction"] == "none"
    assert decision["criteria_count"] == 2
    for changed, key, value in (
        ("mean", "ppo_minus_bc", {"mean_pp": 1.999, "ci95_pp": [0.001, 4.0]}),
        ("lower", "ppo_minus_bc_plus", {"mean_pp": 1.8, "ci95_pp": [0.0, 3.5]}),
    ):
        altered = {**comparisons, key: value}
        failed = recompute.main_decision(
            altered,
            guardrail_status="not_triggered",
            line_directions={"ppo-1": 0.5, "ppo-2": 0.4},
        )
        assert failed["passed"] is False, changed
    negative_line = recompute.main_decision(
        comparisons,
        guardrail_status="not_triggered",
        line_directions={"ppo-1": 0.5, "ppo-2": 0.0},
    )
    assert negative_line["passed"] is False
    blocked = recompute.main_decision(
        comparisons,
        guardrail_status="guardrail_triggered",
        line_directions={"ppo-1": 0.5, "ppo-2": 0.4},
    )
    assert blocked["passed"] is False
    assert blocked["status"] == "guardrail_triggered"


def test_early_stop_uses_running_best_and_ties_keep_the_earlier_checkpoint() -> None:
    normal = recompute.early_stop_decision(
        [0.78125, -0.5859375, -0.9765625, -2.1484375, -1.953125, -2.1484375]
    )
    assert normal["best_index"] == 0
    assert normal["stop"] is False
    assert normal["limit_reached"] is True
    stopped = recompute.early_stop_decision([10.0, 4.0, 4.0])
    assert stopped["best_index"] == 0
    assert stopped["stop"] is True
    assert stopped["stop_reason"] == "consecutive_below_threshold"
    tie = recompute.early_stop_decision([2.0, 2.0, 2.0])
    assert tie["best_index"] == 0
    assert tie["stop"] is False


def test_guardrail_must_be_frozen_before_ppo_start() -> None:
    reference = {
        "finished_utc": "2026-12-20T23:54:08+00:00",
        "guardrail": {"status": "not_triggered", "triggered": False},
    }
    lines = [{"started_utc": "2026-12-21T11:18:34+00:00"}]
    final = {"main_decision": {"guardrail_status": "not_triggered"}}
    report = recompute.audit_guardrail_precondition(
        reference,
        lines,
        final,
        reference_sha256="a" * 64,
        expected_reference_sha256="a" * 64,
    )
    assert report["valid"] is True
    tampered = recompute.audit_guardrail_precondition(
        reference,
        lines,
        final,
        reference_sha256="b" * 64,
        expected_reference_sha256="a" * 64,
    )
    assert tampered["valid"] is False
    late_training = recompute.audit_guardrail_precondition(
        reference,
        [{"started_utc": "2026-12-20T20:00:00+00:00"}],
        final,
        reference_sha256="a" * 64,
        expected_reference_sha256="a" * 64,
    )
    assert late_training["valid"] is False
    overwritten = recompute.audit_guardrail_precondition(
        reference,
        lines,
        {"main_decision": {"guardrail_status": "guardrail_triggered"}},
        reference_sha256="a" * 64,
        expected_reference_sha256="a" * 64,
    )
    assert overwritten["valid"] is False


# ---------------------------------------------------------------------------
# 账本 / 计划 / 预算 / 冻结证据 / 防重
# ---------------------------------------------------------------------------


def test_attempt_accounting_separates_failure_and_retry_from_formal() -> None:
    attempts = [
        {
            "run_name": "collect",
            "execution_key": "same",
            "attempt": 1,
            "status": "failed",
            "authorized_rerun": False,
            "games_started": 10,
            "games_completed": 9,
            "wall_seconds": 5.0,
            "worker_seconds": 20.0,
        },
        {
            "run_name": "collect",
            "execution_key": "same",
            "attempt": 2,
            "status": "completed",
            "authorized_rerun": True,
            "games_started": 100,
            "games_completed": 100,
            "wall_seconds": 50.0,
            "worker_seconds": 80.0,
        },
        {
            "run_name": "short",
            "execution_key": "short",
            "attempt": 1,
            "status": "completed",
            "authorized_rerun": False,
            "games_started": 4,
            "games_completed": 4,
            "wall_seconds": 2.0,
            "worker_seconds": 3.0,
        },
    ]
    summary = recompute.summarize_attempts(
        attempts, early_games=64, early_seconds=31.0, reserve_seconds=300.0
    )
    assert summary["attempts"] == 3
    assert summary["failed_attempts"] == 1
    assert summary["failed_games_completed"] == 9
    assert summary["retry_attempts"] == 1
    assert summary["completed_games_completed"] == 104
    assert summary["games_completed"] == 113
    assert summary["charged_seconds"] == pytest.approx(388.0)
    assert summary["status_counts"] == {"completed": 2, "failed": 1}


def test_duplicate_attempt_identities_are_returned() -> None:
    attempts = [
        {"run_name": "line", "execution_key": "key", "attempt": 1},
        {"run_name": "line", "execution_key": "key", "attempt": 1},
    ]
    duplicates = recompute.duplicate_attempts(attempts)
    assert duplicates == ["line:key:1"]


def test_formal_plan_groups_are_frozen_and_budget_compares_to_24h() -> None:
    assert recompute.FORMAL_GROUP_GAMES == {"A": 12_000, "B": 56_552, "C": 19_048}
    budget = recompute.recompose_budget(
        {"A": 1.0, "B": 2.0, "C": 3.0},
        {"A": 2, "B": 4, "C": 6},
        buckets={"reserve": 10.0},
        budget_seconds=100.0,
    )
    assert budget["group_seconds"] == {"A": 2.0, "B": 8.0, "C": 18.0}
    assert budget["total_seconds"] == pytest.approx(38.0)
    assert budget["within_budget"] is True
    over = recompute.recompose_budget(
        {"A": 10.0, "B": 20.0, "C": 30.0},
        {"A": 2, "B": 4, "C": 6},
        buckets={"reserve": 10.0},
        budget_seconds=100.0,
    )
    assert over["within_budget"] is False
    assert over["over_by_seconds"] == pytest.approx(190.0)
    with pytest.raises(recompute.RecomputeError):
        recompute.recompose_budget(
            {"A": 1.0}, {"A": 1}, buckets={}, budget_seconds=100.0
        )


def test_seed_batches_must_be_pairwise_disjoint() -> None:
    ok = recompute.assert_disjoint_seed_batches(
        {"train": [1, 2, 3], "dev": [4, 5], "final": [6]}
    )
    assert ok["overlaps"] == []
    with pytest.raises(recompute.RecomputeError):
        recompute.assert_disjoint_seed_batches({"train": [1, 2], "dev": [2, 3]})
    with pytest.raises(recompute.RecomputeError):
        recompute.assert_disjoint_seed_batches({"train": [1, 1, 2]})


def _registry_record(run_id: str, key: str, identity: Mapping[str, object], **extra):
    return {
        "kind": "run_registry_record",
        "run_id": run_id,
        "run_key": key,
        "identity": dict(identity),
        "primary": True,
        "replicate": False,
        "replicate_of": None,
        "status": "completed",
        **extra,
    }


def test_registry_audit_scans_archives_and_rejects_duplicate_execution(tmp_path) -> None:
    identity = {"batch_name": "neural-final-1", "stage": "final", "models": {"ppo": "a"}}
    record = _registry_record("final", "key-a", identity)
    for relative in (
        "registry/records/key-a/final/run-registry.json",
        "runs/final/run-registry.json",
        "archive/old/final/run-registry.json",
    ):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(record), encoding="utf-8")
    records = recompute.scan_registry_records(tmp_path)
    assert len(records) == 3
    audit = recompute.audit_registry_records(records)
    assert audit["valid"] is True
    assert audit["unique_runs"] == 1
    duplicate_key = [
        record,
        _registry_record("other", "key-a", identity),
    ]
    assert recompute.audit_registry_records(duplicate_key)["valid"] is False
    duplicate_identity = [
        record,
        _registry_record("other", "key-b", identity),
    ]
    assert recompute.audit_registry_records(duplicate_identity)["valid"] is False
    replicate = [
        record,
        _registry_record(
            "replicate",
            "key-b",
            {"batch_name": "replicate", "stage": "final"},
            replicate=True,
            primary=False,
        ),
    ]
    audit_replicate = recompute.audit_registry_records(replicate)
    assert audit_replicate["valid"] is False


def test_duplicate_file_digests_are_detected(tmp_path) -> None:
    first = tmp_path / "one.jsonl"
    second = tmp_path / "nested" / "two.jsonl"
    second.parent.mkdir()
    first.write_text("{}\n", encoding="utf-8")
    second.write_text("{}\n", encoding="utf-8")
    groups = recompute.duplicate_file_digests([first, second])
    assert len(groups) == 1
    assert set(sorted(groups.values(), key=len)[0]) == {str(first), str(second)}


def test_frozen_file_hash_mismatch_is_reported(tmp_path) -> None:
    target = tmp_path / "frozen.json"
    target.write_text("{}", encoding="utf-8")
    digest = recompute.sha256_file(target)
    assert recompute.audit_frozen_file(target, digest)["valid"] is True
    changed = target.with_name("changed.json")
    changed.write_text('{"changed":true}', encoding="utf-8")
    assert recompute.audit_frozen_file(changed, digest)["valid"] is False


# ---------------------------------------------------------------------------
# 可见快照：exclude 字段、禁止字段、重编码分支
# ---------------------------------------------------------------------------


def _raw_snapshot_body():
    return {
        "legal_actions": [],
        "transform_actions": [],
        "designation_actions": [],
        "preactivations": {},
        "candidates": [{"kind": "Pass"}],
        "candidate_sources": [["legal"]],
        "candidate_material_signatures": [[0, 0]],
        "candidate_mask": [True],
        "candidate_counts": {"legal": 1, "transform": 0, "designation": 0, "candidates": 1},
        "preactivation_skills": [],
        "activate_skill_candidates": 0,
        "view": {
            "players": [{"gender": "male"}],
            "public_history": [],
            "public_counts": [],
            "self_card_use_counts": [],
            "processing": [],
            "processing_hidden_count": 1,
        },
    }


def test_snapshot_audit_requires_excluded_fields_and_forbids_hidden_answers() -> None:
    snapshot = {"header": {}, "body": _raw_snapshot_body()}
    assert recompute.audit_snapshot_schema([snapshot])["valid"] is True
    missing = {"header": {}, "body": {**_raw_snapshot_body()}}
    del missing["body"]["transform_actions"]
    assert recompute.audit_snapshot_schema([missing])["valid"] is False
    leaked = {"header": {}, "body": _raw_snapshot_body()}
    leaked["body"]["view"]["players"][0]["card_id"] = 7
    report = recompute.audit_snapshot_schema([leaked])
    assert report["valid"] is False
    assert any("card_id" in error for error in report["errors"])
    real = _real_visible_snapshot()
    assert recompute.audit_snapshot_schema([real])["valid"] is True


def _real_visible_snapshot():
    """用真实引擎构造一张白板可见快照（合成牌局，不读 .scratch）。"""
    from sgs.data import load_content_pack
    from sgs.engine import Engine
    from sgs_doudizhu import DOUDIZHU_DECK_PROFILE
    from sgs_neural.features import FEATURE_SCHEMA_SHA
    from sgs_neural.queries import build_candidate_pool
    from sgs_neural.snapshot import (
        build_visible_snapshot,
        load_snapshot,
        snapshot_json,
    )
    from sgs_neural.whiteboard import whiteboard_deal
    from support import (
        PassPlayer,
        SeatSpec,
        build_state,
        deck_excluding,
        run_queries,
    )

    pack = load_content_pack(deck_profile=DOUDIZHU_DECK_PROFILE)
    deal = whiteboard_deal(0)
    pve = deal.rule_config.pve
    seats = []
    for seat, spec in enumerate(pve.seats):
        seats.append(
            SeatSpec(
                hp=spec.hp,
                hp_max=spec.hp_max + spec.hp_max_bonus,
                identity=pve.identities[seat],
                identity_visible=True,
                gender=spec.gender,
                kingdom=spec.kingdom,
                hand=(),
                equip=(),
            )
        )
    state = build_state(
        pack=pack,
        seats=seats,
        deck=deck_excluding(pack),
        turn_seat=0,
        rule_config=deal.rule_config,
    )
    engine = Engine.from_state(state, seed=0)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), PassPlayer()],
        lambda candidate: candidate.pending is not None
        and candidate.pending.kind == "PLAY_PHASE"
        and candidate.pending.actor == 0,
    )
    query = engine.pending
    assert query is not None and query.kind == "PLAY_PHASE"
    pool = build_candidate_pool(
        query, seed=0, learning_seat=0, engine=engine
    )
    snapshot = build_visible_snapshot(
        query,
        seed=0,
        learning_seat=0,
        candidate_pool=pool,
        teacher_version="ai-v16",
        policy_version="test",
        code_commit="test",
        environment={"test": True},
        feature_encoder_sha="test",
        feature_schema_sha=FEATURE_SCHEMA_SHA,
    )
    return load_snapshot(snapshot_json(snapshot))


def test_feature_row_reencode_uses_production_default_encoders() -> None:
    from sgs_neural.features import (
        encode_state_features,
        snapshot_action_features,
    )

    snapshot = _real_visible_snapshot()
    state_values = encode_state_features(snapshot)
    action_values = snapshot_action_features(snapshot)
    state_bytes = struct.pack(
        f"<{len(state_values)}f", *(float(value) for value in state_values)
    )
    action_bytes = [
        struct.pack(f"<{len(row)}f", *(float(value) for value in row))
        for row in action_values
    ]
    teacher_index = 1
    report = recompute.verify_feature_row(
        snapshot,
        teacher_index=teacher_index,
        state_bytes=state_bytes,
        action_bytes=action_bytes,
    )
    assert report["valid"] is True
    assert report["candidate_count"] == len(action_bytes) > 0
    bad_state = bytearray(state_bytes)
    bad_state[-1] ^= 1
    assert recompute.verify_feature_row(
        snapshot,
        teacher_index=teacher_index,
        state_bytes=bytes(bad_state),
        action_bytes=action_bytes,
    )["valid"] is False
    bad_actions = list(action_bytes)
    changed = bytearray(bad_actions[0])
    changed[-1] ^= 1
    bad_actions[0] = bytes(changed)
    assert recompute.verify_feature_row(
        snapshot,
        teacher_index=teacher_index,
        state_bytes=state_bytes,
        action_bytes=bad_actions,
    )["valid"] is False
    assert recompute.verify_feature_row(
        snapshot,
        teacher_index=len(action_bytes),
        state_bytes=state_bytes,
        action_bytes=action_bytes,
    )["valid"] is False


def test_feature_cache_sample_uses_product_encoders_and_rejects_tampering(tmp_path) -> None:
    from sgs_neural.features import (
        encode_state_features,
        snapshot_action_features,
    )

    snapshot = _real_visible_snapshot()
    state_values = encode_state_features(snapshot)
    action_values = snapshot_action_features(snapshot)
    state_bytes = struct.pack(
        f"<{len(state_values)}f", *(float(value) for value in state_values)
    )
    action_bytes = b"".join(
        struct.pack(f"<{len(row)}f", *(float(value) for value in row))
        for row in action_values
    )
    candidate_count = len(action_values)
    collection = tmp_path / "collection"
    shard = collection / "snapshots" / "train" / "shard-00000.jsonl"
    shard.parent.mkdir(parents=True)
    record = {
        "kind": "bc_decision",
        "snapshot": snapshot,
        "teacher": {"index": 1, "mapping_ok": True},
    }
    shard.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
    collection_manifest = {
        "splits": {
            "train": {
                "shards": [
                    {
                        "path": "snapshots/train/shard-00000.jsonl",
                        "sha256": recompute.sha256_file(shard),
                        "decisions": 1,
                        "games": 1,
                        "candidates": candidate_count,
                    }
                ]
            }
        }
    }
    collection_manifest_path = collection / "manifest.json"
    collection_manifest_path.write_text(
        json.dumps(collection_manifest), encoding="utf-8"
    )
    cache = tmp_path / "cache" / "train"
    cache.mkdir(parents=True)
    (cache / "offsets.i64").write_bytes(
        struct.pack("<qq", 0, candidate_count)
    )
    (cache / "states.f32").write_bytes(state_bytes)
    (cache / "actions.f32").write_bytes(action_bytes)
    (cache / "masks.u8").write_bytes(b"\x01" * candidate_count)
    (cache / "chosen.i64").write_bytes(struct.pack("<q", 1))
    cache_manifest = {
        "split": "train",
        "rows": 1,
        "candidates": candidate_count,
        "feature": {"state_dim": len(state_values), "action_dim": len(action_values[0])},
        "source": {
            "collection_manifest_sha256": recompute.sha256_file(collection_manifest_path),
            "shards": [
                {
                    "path": "snapshots/train/shard-00000.jsonl",
                    "sha256": recompute.sha256_file(shard),
                }
            ],
        },
        "files": {
            "offsets": {"path": "offsets.i64"},
            "states": {"path": "states.f32"},
            "actions": {"path": "actions.f32"},
            "masks": {"path": "masks.u8"},
            "chosen": {"path": "chosen.i64"},
        },
    }
    (cache / "manifest.json").write_text(
        json.dumps(cache_manifest), encoding="utf-8"
    )
    report = recompute.verify_feature_cache_sample(
        collection, cache, "train", sample_per_shard=1
    )
    assert report["valid"] is True
    assert report["sampled_decisions"] == 1
    assert report["state_matches"] == 1
    assert report["action_matches"] == candidate_count
    tampered = bytearray(state_bytes)
    tampered[-1] ^= 1
    (cache / "states.f32").write_bytes(bytes(tampered))
    assert recompute.verify_feature_cache_sample(
        collection, cache, "train", sample_per_shard=1
    )["valid"] is False

def test_role_risk_triggers_at_minus_two_pp_and_negative_upper_bound() -> None:
    rows = []
    for seed in range(8):
        for arm, outcome in (
            ("ppo-1", "loss"),
            ("ppo-2", "loss"),
            ("bc", "win"),
            ("bc_plus", "win"),
        ):
            rows.append(
                _final_row(
                    seed,
                    arm,
                    outcome,
                    role="farmer",
                    position="first_farmer",
                )
            )
    result = recompute.recompute_final(rows, resamples=50, seed=9)
    assert result["role_risk"]["risk"] is True
    assert result["role_risk"]["groups"]["farmer"]["risk"] is True
    assert result["role_risk"]["groups"]["farmer"]["comparisons"]["ppo_minus_bc"]["risk"] is True


def test_training_snapshot_pool_switches_only_at_frozen_boundaries() -> None:
    assert recompute.training_snapshot_pool(0) == ()
    assert recompute.training_snapshot_pool(3_999) == ()
    assert recompute.training_snapshot_pool(4_000) == ("S1",)
    assert recompute.training_snapshot_pool(7_999) == ("S1",)
    assert recompute.training_snapshot_pool(8_000) == ("S1", "S2")
    assert recompute.training_snapshot_pool(20_000) == ("S1", "S2", "S3", "S4", "S5")
    with pytest.raises(recompute.RecomputeError):
        recompute.training_snapshot_pool(-1)


def test_ppo_game_rows_audit_enforces_seed_seat_group_and_snapshot_pool() -> None:
    seeds = [100, 101, 102, 103, 104, 105]
    rows = []
    for index, seed_value in enumerate(seeds):
        if index < 2:
            group, snapshot = "B", None
        elif index < 4:
            group, snapshot = "C", "S1"
        else:
            group, snapshot = "C", "S2"
        rows.append(
            {
                "line": "ppo-1",
                "game_index": index,
                "seed": seed_value,
                "learning_seat": index % 3,
                "group": group,
                "frozen_snapshot": snapshot,
                "frozen_seat": None if group == "B" else (index + 1) % 3,
                "outcome": "win",
            }
        )
    result = recompute.audit_ppo_game_rows(
        rows,
        line="ppo-1",
        seeds=seeds,
        block_games=2,
        snapshot_every_blocks=1,
        max_snapshots=2,
    )
    assert result["valid"] is True
    assert result["groups"] == {"B": 2, "C": 4}
    assert result["snapshots"] == {"S1": 2, "S2": 2}
    wrong_seed = [dict(row) for row in rows]
    wrong_seed[1]["seed"] = 999
    assert recompute.audit_ppo_game_rows(
        wrong_seed,
        line="ppo-1",
        seeds=seeds,
        block_games=2,
        snapshot_every_blocks=1,
        max_snapshots=2,
    )["valid"] is False
    early_snapshot = [dict(row) for row in rows]
    early_snapshot[0]["group"] = "C"
    early_snapshot[0]["frozen_snapshot"] = "S1"
    assert recompute.audit_ppo_game_rows(
        early_snapshot,
        line="ppo-1",
        seeds=seeds,
        block_games=2,
        snapshot_every_blocks=1,
        max_snapshots=2,
    )["valid"] is False
    forbidden_model = [dict(row) for row in rows]
    forbidden_model[2]["frozen_snapshot"] = "bc"
    assert recompute.audit_ppo_game_rows(
        forbidden_model,
        line="ppo-1",
        seeds=seeds,
        block_games=2,
        snapshot_every_blocks=1,
        max_snapshots=2,
    )["valid"] is False
    duplicate = [*rows, dict(rows[0])]
    assert recompute.audit_ppo_game_rows(
        duplicate,
        line="ppo-1",
        seeds=seeds,
        block_games=2,
        snapshot_every_blocks=1,
        max_snapshots=2,
    )["valid"] is False


def test_development_score_pairs_checkpoint_arm_with_cached_bc_rows() -> None:
    baseline = []
    for seed, bc_outcome in ((1, "loss"), (2, "win"), (3, "win")):
        baseline.append({"seed": seed, "arm": "bc", "outcome": bc_outcome})
        baseline.append({"seed": seed, "arm": "bc_plus", "outcome": bc_outcome})
    checkpoint = [
        {"seed": 1, "arm": "ppo-1-4k", "outcome": "win"},
        {"seed": 2, "arm": "ppo-1-4k", "outcome": "loss"},
        {"seed": 3, "arm": "ppo-1-4k", "outcome": "win"},
    ]
    result = recompute.recompute_development_score(
        checkpoint, baseline, checkpoint_arm="ppo-1-4k"
    )
    assert result["n_deals"] == 3
    assert result["mean_pp"] == pytest.approx((1 - 1 + 0) / 3 * 100.0)
    with pytest.raises(recompute.RecomputeError):
        recompute.recompute_development_score(
            checkpoint[:-1], baseline, checkpoint_arm="ppo-1-4k"
        )


def _npy_bytes(values: list[float], shape: tuple[int, ...]) -> bytes:
    header = repr(
        {"descr": "<f8", "fortran_order": False, "shape": shape}
    )
    # .npy v1 header is padded to a multiple of 64 bytes with spaces + newline.
    header_bytes = header.encode("ascii") + b" "
    prefix = b"\x93NUMPY\x01\x00"
    total = len(prefix) + 2 + len(header_bytes) + 1
    pad = (64 - (total % 64)) % 64
    header_bytes = header_bytes + b" " * pad + b"\n"
    return (
        prefix
        + struct.pack("<H", len(header_bytes))
        + header_bytes
        + struct.pack(f"<{len(values)}d", *values)
    )


def test_model_array_hash_is_recomputed_from_npz_not_trusted_from_manifest(tmp_path) -> None:
    import hashlib
    import zipfile

    target = tmp_path / "model"
    target.mkdir()
    raw_a = struct.pack("<2d", 1.0, 2.0)
    raw_b = struct.pack("<1d", 3.0)
    digest = hashlib.sha256()
    digest.update(b"a")
    digest.update(repr((2,)).encode("ascii"))
    digest.update(raw_a)
    digest.update(b"b")
    digest.update(repr((1,)).encode("ascii"))
    digest.update(raw_b)
    manifest = {
        "array_names": ["a", "b"],
        "arrays": [
            {"name": "a", "shape": [2], "dtype": "float64"},
            {"name": "b", "shape": [1], "dtype": "float64"},
        ],
        "weights_sha256": digest.hexdigest(),
        "parameter_count_expected": 3,
        "parameter_count": 3,
    }
    (target / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with zipfile.ZipFile(target / "arrays.npz", "w") as handle:
        handle.writestr("a.npy", _npy_bytes([1.0, 2.0], (2,)))
        handle.writestr("b.npy", _npy_bytes([3.0], (1,)))
    report = recompute.verify_model_directory(target)
    assert report["valid"] is True
    tampered = dict(manifest)
    tampered["weights_sha256"] = "0" * 64
    (target / "manifest.json").write_text(json.dumps(tampered), encoding="utf-8")
    assert recompute.verify_model_directory(target)["valid"] is False


def test_independent_stats_agree_with_ticket04_module() -> None:
    from sgs_neural import stats

    values = {
        "ppo": [1, 0, 1, 1, 0, 1, 0, 0, 1, 0, 1, 1],
        "bc": [0, 0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1],
        "bc_plus": [1, 1, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1],
    }
    comparisons = [("ppo", "bc"), ("ppo", "bc_plus")]
    theirs = stats.paired_bootstrap(
        values, comparisons, resamples=200, seed=3
    )
    ours = recompute.paired_bootstrap(
        values, comparisons, resamples=200, seed=3
    )
    assert recompute.compare_mappings(theirs, ours) == []
    theirs_guardrail = stats.guardrail_decision(
        {"mean_pp": 0.7, "ci95_pp": [-1.2, 2.6]}
    )
    ours_guardrail = recompute.guardrail_decision(
        {"mean_pp": 0.7, "ci95_pp": [-1.2, 2.6]}
    )
    assert recompute.compare_mappings(theirs_guardrail, ours_guardrail) == []
    theirs_decision = stats.main_decision(
        theirs,
        guardrail_status="not_triggered",
        line_directions={"ppo-1": 0.2, "ppo-2": 0.3},
    )
    ours_decision = recompute.main_decision(
        ours,
        guardrail_status="not_triggered",
        line_directions={"ppo-1": 0.2, "ppo-2": 0.3},
    )
    assert recompute.compare_mappings(theirs_decision, ours_decision) == []
    tampered = dict(theirs_decision)
    tampered["relative_to_bc"] = {
        **theirs_decision["relative_to_bc"],
        "mean_pp": 2.5,
    }
    assert recompute.compare_mappings(
        {"main_decision": theirs_decision},
        {"main_decision": tampered},
    )


def test_value_diagnostics_merge_small_example() -> None:
    rows = [
        {
            "arm": "a",
            "role": "farmer",
            "position": "first_farmer",
            "value_stats": {
                "bins": 2,
                "n": 2,
                "label": 1.0,
                "brier_sum": 0.18,
                "pred_sum": 1.0,
                "bin_counts": [1, 1],
                "bin_pred_sums": [0.2, 0.8],
            },
        },
        {
            "arm": "a",
            "role": "farmer",
            "position": "first_farmer",
            "value_stats": {
                "bins": 2,
                "n": 2,
                "label": 0.0,
                "brier_sum": 0.52,
                "pred_sum": 1.0,
                "bin_counts": [1, 1],
                "bin_pred_sums": [0.4, 0.6],
            },
        },
    ]
    result = recompute.recompute_value_diagnostics(rows)
    overall = result["overall"]
    assert overall["n"] == 4
    assert overall["brier"] == pytest.approx(0.175)
    assert overall["ece"] == pytest.approx(0.2)
    assert overall["mean_label"] == pytest.approx(0.5)
    assert overall["mean_prediction"] == pytest.approx(0.5)
    assert result["by_role"]["farmer"]["n"] == 4
    assert result["by_arm_role"]["a"]["overall"]["n"] == 4


def test_short_early_and_remaining_cover_the_short_batch_without_overlap() -> None:
    from sgs_neural import seeds as seed_module

    batch = seed_module.derive_neural_batch("neural-short-1")
    early = seed_module.short_early_cohort()
    early_flat = {value for values in early.values() for value in values}
    remaining = set(seed_module.short_remaining_seeds())
    assert {name: len(values) for name, values in early.items()} == {
        "A": 24,
        "B": 24,
        "C": 16,
    }
    assert len(early_flat) == 64
    assert len(remaining) == 448
    assert early_flat.isdisjoint(remaining)
    assert early_flat | remaining == set(batch.seeds)


def test_opponent_mix_schedule_matches_frozen_golden_values() -> None:
    cases = (
        ((4000, 1, 1, ("S1",)), {"replace": True, "seat": 2, "snapshot": "S1", "p": 0.25}),
        ((8000, 1, 1, ("S1", "S2")), {"replace": True, "seat": 2, "snapshot": "S1", "p": 0.375}),
        ((12000, 1, 1, ("S1", "S2", "S3")), {"replace": True, "seat": 2, "snapshot": "S2", "p": 0.5}),
        ((20000, 1, 1, ("S1", "S2", "S3", "S4", "S5")), {"replace": True, "seat": 2, "snapshot": "S3", "p": 0.5}),
        ((4000, 12345, 0, ("S1",)), {"replace": False, "seat": None, "snapshot": None, "p": 0.25}),
        ((3999, 12345, 0, ()), {"replace": False, "seat": None, "snapshot": None, "p": 0.0}),
    )
    for (game_index, seed, seat, pool), expected in cases:
        result = recompute.expected_opponent_mix(seed, game_index, seat, pool)
        assert {key: result[key] for key in expected} == expected


def test_bc_hyperparameter_audit_rejects_tampered_values() -> None:
    report = recompute.audit_hyperparameters(
        dict(recompute.EXPECTED_BC_HYPERPARAMS),
        recompute.EXPECTED_BC_HYPERPARAMS,
        label="bc",
    )
    assert report["valid"] is True
    tampered = dict(recompute.EXPECTED_BC_HYPERPARAMS)
    tampered["lr"] = 0.0003
    report = recompute.audit_hyperparameters(
        tampered, recompute.EXPECTED_BC_HYPERPARAMS, label="bc"
    )
    assert report["valid"] is False
    assert any("lr" in error for error in report["errors"])


def test_final_recompute_requires_the_two_other_seats_to_be_v16() -> None:
    rows = _final_rows()
    broken = [dict(row) for row in rows]
    del broken[0]["non_focus_policy"]
    with pytest.raises(recompute.RecomputeError):
        recompute.recompute_final(broken, resamples=10)
    other_policy = [dict(row) for row in rows]
    for row in other_policy:
        row["non_focus_policy"] = "bc"
    with pytest.raises(recompute.RecomputeError):
        recompute.recompute_final(other_policy, resamples=10)


def test_direct_recompute_requires_v16_in_a_farmer_seat() -> None:
    rows = _direct_rows()
    for row in rows:
        row["v16_role"] = "landlord"
    with pytest.raises(recompute.RecomputeError):
        recompute.recompute_direct(rows, lines=("ppo-1",), resamples=10)
    rows = _direct_rows()
    rows[0]["v16_seat"] = rows[0]["ppo_seat"]
    with pytest.raises(recompute.RecomputeError):
        recompute.recompute_direct(rows, lines=("ppo-1",), resamples=10)


def test_stop_a_external_verification_is_explicit_when_not_passed(tmp_path) -> None:
    target = tmp_path / "stop-a.json"
    target.write_text('{"title": "stop A"}\n', encoding="utf-8")
    digest = recompute.sha256_file(target)
    pending = recompute.stop_a_external_verification(digest, None)
    assert pending["verified"] is False
    assert pending["status"] == "tool_not_verified"
    assert pending["label"] == "工具未核验"
    verified = recompute.stop_a_external_verification(digest, target)
    assert verified["verified"] is True
    assert verified["status"] == "verified"
    assert verified["actual_sha256"] == digest
    wrong = tmp_path / "wrong.json"
    wrong.write_text('{"title": "other"}\n', encoding="utf-8")
    mismatch = recompute.stop_a_external_verification(digest, wrong)
    assert mismatch["verified"] is False
    assert mismatch["status"] == "mismatch"
    assert mismatch["label"] == "外部文件摘要不符"
    assert "SHA-256" in mismatch["error"]
    missing = recompute.stop_a_external_verification(digest, tmp_path / "missing.json")
    assert missing["status"] == "missing_file"
    assert missing["label"] == "外部文件不存在"
    assert recompute.stop_a_external_verification(None, target)["status"] == "missing_expected"


def test_cli_passes_optional_stop_a_file_to_the_report_builder(monkeypatch, tmp_path) -> None:
    seen: dict[str, object] = {}

    def fake_builder(root, **kwargs):
        seen.update(kwargs)
        return {
            "verdict": "criteria_not_met",
            "consistency_valid": True,
            "blocking_errors": [],
            "recommendation": {"status": "criteria_not_met_stop_expansion"},
        }

    monkeypatch.setattr(recompute, "build_recompute_report", fake_builder)
    stop_a = tmp_path / "stop-a.json"
    stop_a.write_text('{"title": "stop A"}\n', encoding="utf-8")
    output = tmp_path / "report.json"
    exit_code = recompute.main(
        ["--output", str(output), "--stop-a-file", str(stop_a)]
    )
    assert exit_code == 0
    assert seen["stop_a_file"] == str(stop_a)
    assert output.is_file()

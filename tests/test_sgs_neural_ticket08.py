"""ai-neural-pilot 票 08a：4k fork、snapshot-off、前缀登记、final-2 六臂（纯 Python）。

不跑对局 / 训练 / 预检，不读 ``.scratch`` 产物。测试固定的是公开行为与冻结值：
新 seed 批、p=0 / 无快照座位、4k 来源与前缀绑定、六臂同副重采样、原 2pp 主判据不被
direct 读出替换，以及旧 control 作为历史对照的资格边界。
"""

from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT / "tools", ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from sgs_neural import eval as ev, ppo, preflight, registry, seeds, storage  # noqa: E402


# ---------------------------------------------------------------------------
# final-2 种子批与票 08 预算
# ---------------------------------------------------------------------------


def test_neural_final_2_is_appended_with_the_signed_sha_and_old_batches_unchanged() -> None:
    assert seeds.NEURAL_BATCH_ORDER[-1] == "neural-final-2"
    assert seeds.NEURAL_BATCHES["neural-final-2"] == 4_096
    batch = seeds.derive_neural_batch("neural-final-2")
    assert len(batch.seeds) == 4_096
    assert batch.sha256 == (
        "4c80db3dae9c743083b31e9ab2eb98b5d3dcf1243c45b1cef3c7a5618f352f4e"
    )
    assert seeds.NEURAL_BATCH_SHA256["neural-final-2"] == batch.sha256
    # 已登记的前七批仍保持票 02 给定值，不能因追加而改派生次序。
    assert seeds.NEURAL_BATCH_SHA256["neural-final-1"] == (
        "34e6b16759db12faff1c0a75bde32fdaf1251387074a15dcbfc4aa2a4157f888"
    )
    assert seeds.NEURAL_BATCH_SHA256["neural-direct-1"] == (
        "07bb692f47d81c41e3e6e8f313fd3fa9e90e80bdf9a035de246c384a5ee8278e"
    )
    assert "neural-final-1" in seeds.NEURAL_BATCH_ORDER


def test_ticket08_plan_counts_prefix_once_and_keeps_the_2pp_plan_in_balance() -> None:
    assert registry.TICKET08_PLANNED_GAMES == 71_696
    assert registry.TICKET08_PLANNED_SECONDS == 45_477.0
    assert registry.TICKET08_CAP_SECONDS == 50_000.0
    assert registry.TICKET08_BALANCE_AFTER_TICKET05_SECONDS == 66_531.0
    assert registry.TICKET08_GROUPS == {"B": 71_172, "C": 524}
    plan = registry.TICKET08_PLAN
    assert plan["planned_games"] == sum(row["games"] for row in plan["rows"]) == 71_696
    assert plan["planned_seconds"] == pytest.approx(
        sum(row["planned_seconds"] for row in plan["rows"])
    ) == pytest.approx(45_477.0)
    assert plan["planned_seconds"] + plan["remaining_after_plan_seconds"] == pytest.approx(
        plan["balance_after_ticket05_seconds"]
    )
    assert plan["planned_seconds"] < plan["cap_seconds"] < plan["balance_after_ticket05_seconds"]
    assert plan["groups"] == {"B": 71_172, "C": 524}
    assert sum(plan["groups"].values()) == plan["planned_games"]
    # 2×20k 新训练：4k 前缀不重复计局。
    assert plan["fork_prefix_blocks_per_line"] == 4
    assert plan["fork_new_games_per_line"] == 20_000
    assert ppo.line_new_games("ppo-1-nosnap", 24) == 20_000
    assert ppo.line_start_block("ppo-1-nosnap") == 4
    assert ppo.line_new_games("ppo-1", 24) == 24_000
    assert plan["control_equivalence_preflight_games"] == 2_000
    assert plan["final_batch"] == "neural-final-2"
    assert plan["final_arms"] == 6
    assert plan["final_deals"] == 4_096


# ---------------------------------------------------------------------------
# snapshot-off / line RNG
# ---------------------------------------------------------------------------


def test_snapshot_off_has_p_zero_and_no_snapshot_seat_but_keeps_old_rng_identity() -> None:
    batch = ppo.line_seed_batch("ppo-1-nosnap")
    assert batch.name == "neural-ppo-1"
    assert batch.seeds == ppo.line_seed_batch("ppo-1").seeds
    assert ppo.line_rng_id("ppo-1-nosnap") == "ppo-1"
    assert ppo.line_snapshot_mode("ppo-1-nosnap") == "off"
    assert ppo.line_snapshot_mode("ppo-1") == "mixed"
    for block_index in (4, 8, 12, 20, 23):
        assert ppo.line_available_snapshot_ids(block_index, line="ppo-1-nosnap") == ()
        specs = ppo.line_block_game_specs("ppo-1-nosnap", block_index, batch=batch)
        assert len(specs) == 1_000
        assert all("frozen_snapshot" not in game for game in specs)
        assert all("frozen_seat" not in game for game in specs)
    old = ppo.line_seed_batch("ppo-1")
    old_specs = ppo.line_block_game_specs("ppo-1", 4, batch=old)
    new_specs = ppo.line_block_game_specs("ppo-1-nosnap", 4, batch=batch)
    assert any(game.get("frozen_snapshot") == "S1" for game in old_specs)
    assert [(game["seed"], game["learning_seat"], game["game_index"]) for game in new_specs] == [
        (game["seed"], game["learning_seat"], game["game_index"]) for game in old_specs
    ]
    for game_index in (4_000, 8_000, 12_000, 16_000, 20_000, 23_999):
        old_schedule = ppo.opponent_mix_schedule(game_index)
        new_schedule = ppo.line_opponent_mix_schedule("ppo-1-nosnap", game_index)
        assert old_schedule["p"] > 0 or game_index < 4_000
        assert new_schedule["p"] == 0.0
        assert new_schedule["pool_size"] == 0
        assignment = ppo.opponent_assignment(
            123,
            game_index,
            0,
            ("S1",),
            snapshot_mode="off",
        )
        assert assignment["replace"] is False
        assert assignment["snapshot"] is None
    assert ppo.ppo_epoch_order(128, line=ppo.line_rng_id("ppo-1-nosnap"), block_index=4, epoch=0) != (
        ppo.ppo_epoch_order(128, line="ppo-1-nosnap", block_index=4, epoch=0)
    )


# ---------------------------------------------------------------------------
# fork 来源 / 前缀 / 登记
# ---------------------------------------------------------------------------


def _source_manifest(target_line: str) -> dict:
    spec = ppo.PPO_FORK_SPECS[target_line]
    source_line = str(spec["source_line"])
    batch = ppo.line_seed_batch(source_line)
    digests = list(spec["source_prefix_block_digests"])
    checkpoints: dict[str, dict] = {}
    for block_index in range(4):
        if block_index == 3:
            weights = str(spec["source_weights_sha256"])
            optimizer = str(spec["source_optimizer_sha256"])
            policy = str(spec["source_policy_version"])
        else:
            weights = f"{block_index:x}" * 64
            optimizer = f"{block_index + 4:x}" * 64
            policy = f"{source_line}-a{block_index:04d}-{weights[:12]}"
        entry = {
            "dir": f"/fake/{source_line}/checkpoints/block-{block_index:04d}",
            "weights_sha256": weights,
            "optimizer_sha256": optimizer,
            "policy_version": policy,
        }
        binding = registry.checkpoint_binding(
            weights_sha256=weights,
            optimizer_sha256=optimizer,
            batch_seeds_sha256=batch.sha256,
            completed_blocks=block_index + 1,
            completed_blocks_digest=registry.completed_blocks_digest(
                digests[: block_index + 1]
            ),
            policy_version=policy,
        )
        binding.update(
            {
                "line": source_line,
                "batch": batch.name,
                "protocol": "ticket04-ppo-line-v1",
            }
        )
        entry["binding"] = binding
        checkpoints[str(block_index)] = entry
    metric = float(spec["source_dev_4k_mean_pp"])
    _metric, dev_entry = ppo._dev_result_entry(
        line=source_line,
        completed_blocks=4,
        batch_seeds_sha256=batch.sha256,
        checkpoint_entry=checkpoints["3"],
        payload={"mean_pp": metric},
    )
    return {
        "kind": "ppo_line_manifest",
        "schema_version": 1,
        "line": source_line,
        "batch": batch.name,
        "batch_seeds_sha256": batch.sha256,
        "bc_weights_sha256": "b" * 64,
        "aux_schedule_sha256": "a" * 64,
        "code_commit": "c" * 40,
        "environment_sha256": "e" * 64,
        "status": "completed",
        "block_digests": digests,
        "checkpoints": checkpoints,
        "snapshots": {
            "S1": {
                "block_index": 3,
                "dir": f"/fake/{source_line}/snapshots/S1/model",
                "sha256": "s" * 64,
                "policy_version": f"{source_line}-snapshot-S1",
            }
        },
        "dev_history": [{"checkpoint": 4, "mean_pp": metric}],
        "dev_results": {"4": dev_entry},
    }


def _branch_manifest(target_line: str, plan: dict) -> dict:
    batch = ppo.line_seed_batch(target_line)
    payload = dict(plan["dev_payload_4k"])
    payload["inherited_from"] = {
        "source_line": plan["fork"]["source_line"],
        "source_manifest_sha256": plan["fork"]["source_manifest_sha256"],
        "source_checkpoint_block": plan["fork"]["source_checkpoint_block"],
        "prefix_blocks": plan["fork"]["prefix_blocks"],
    }
    _metric, dev_entry = ppo._dev_result_entry(
        line=target_line,
        completed_blocks=4,
        batch_seeds_sha256=batch.sha256,
        checkpoint_entry=plan["checkpoints"]["3"],
        payload=payload,
    )
    return {
        "kind": "ppo_line_manifest",
        "schema_version": 2,
        "line": target_line,
        "batch": batch.name,
        "batch_seeds_sha256": batch.sha256,
        "line_rng_id": plan["fork"]["line_rng_id"],
        "snapshot_mode": plan["fork"]["snapshot_mode"],
        "fork": plan["fork"],
        "block_digests": plan["block_digests"],
        "checkpoints": plan["checkpoints"],
        "snapshots": plan["snapshots"],
        "dev_history": plan["dev_history"],
        "dev_results": {"4": dev_entry},
        "policy_version": plan["fork"]["source_policy_version"],
        "best_checkpoint": 4,
    }


def test_fork_prefix_binds_source_4k_and_rejects_tampering() -> None:
    source = _source_manifest("ppo-1-nosnap")
    plan = ppo.build_fork_prefix_plan(
        source,
        line="ppo-1-nosnap",
        source_manifest_sha256="m" * 64,
        source_manifest_path="/fake/source/line-manifest.json",
        source_run_dir="/fake/source",
    )
    assert plan["fork"]["source_line"] == "ppo-1"
    assert plan["fork"]["prefix_blocks"] == 4
    assert plan["fork"]["source_weights_sha256"] == (
        "9fee0bc26e8b09a7fd9f59a41832f4cb61ae226f01d1d66ee6638763afbb974b"
    )
    assert plan["fork"]["source_optimizer_sha256"] == (
        "10124a5c4234d27faf082962de307978142cc573a842d83254350a31f918edf7"
    )
    assert plan["fork"]["source_optimizer_step"] == 2_072
    assert plan["fork"]["snapshot_mode"] == "off"
    assert plan["dev_metric_4k"] == 0.78125
    assert len(plan["checkpoints"]) == 4
    branch = _branch_manifest("ppo-1-nosnap", plan)
    assert ppo._validate_fork_manifest_prefix(branch, line="ppo-1-nosnap")[
        "prefix_state_sha256"
    ] == plan["fork"]["prefix_state_sha256"]
    bad_prefix = dict(branch)
    bad_prefix["block_digests"] = ["x" * 64] + list(branch["block_digests"][1:])
    with pytest.raises(ppo.PPOError):
        ppo._validate_fork_manifest_prefix(bad_prefix, line="ppo-1-nosnap")
    bad_source = dict(source)
    bad_source["block_digests"] = ["x" * 64] + list(source["block_digests"][1:])
    with pytest.raises(ppo.PPOError):
        ppo.build_fork_prefix_plan(
            bad_source,
            line="ppo-1-nosnap",
            source_manifest_sha256="m" * 64,
            source_manifest_path="/fake/source/line-manifest.json",
            source_run_dir="/fake/source",
        )


def test_fork_registration_identity_binds_source_and_prefix_not_just_branch_name() -> None:
    models = ppo.line_registration_models(
        "ppo-1-nosnap",
        bc_weights_sha256="b" * 64,
        aux_schedule_sha256="a" * 64,
    )
    assert models["line"] == "ppo-1-nosnap"
    assert models["fork_source_line"] == "ppo-1"
    assert models["fork_source_weights_sha256"] == ppo.PPO_FORK_SPECS[
        "ppo-1-nosnap"
    ]["source_weights_sha256"]
    assert models["fork_source_optimizer_sha256"] == ppo.PPO_FORK_SPECS[
        "ppo-1-nosnap"
    ]["source_optimizer_sha256"]
    assert models["fork_prefix_blocks"] == 4
    assert models["fork_prefix_block_digests"] == list(
        ppo.PPO_FORK_SPECS["ppo-1-nosnap"]["source_prefix_block_digests"]
    )
    assert models["fork_snapshot_mode"] == "off"
    assert "fork_source_line" not in ppo.line_registration_models(
        "ppo-1",
        bc_weights_sha256="b" * 64,
        aux_schedule_sha256="a" * 64,
    )
    identity = registry.build_run_identity(
        batch_name="neural-ppo-1",
        batch_seeds_sha256="s" * 64,
        stage="train",
        models=models,
        code_commit="c" * 40,
        environment_sha256="e" * 64,
    )
    changed = dict(models)
    changed["fork_source_optimizer_sha256"] = "x" * 64
    other_identity = registry.build_run_identity(
        batch_name="neural-ppo-1",
        batch_seeds_sha256="s" * 64,
        stage="train",
        models=changed,
        code_commit="c" * 40,
        environment_sha256="e" * 64,
    )
    assert registry.run_key(identity) != registry.run_key(other_identity)


# ---------------------------------------------------------------------------
# 六臂最终确认
# ---------------------------------------------------------------------------


def _row(seed: int, arm: str, outcome: str, *, role: str, position: str) -> dict:
    return {
        "seed": seed,
        "arm": arm,
        "focus_seat": 0,
        "role": role,
        "position": position,
        "outcome": outcome,
        "non_focus_seats": [1, 2],
        "non_focus_policy": "ai-v16",
        "policy_version": arm,
        "weights_sha256": "w" * 64,
    }


def _six_arm_rows(outcomes: dict[str, str], deals: int = 12) -> list[dict]:
    rows = []
    for seed in range(deals):
        role = "landlord" if seed % 3 == 0 else "farmer"
        position = "landlord" if seed % 3 == 0 else (
            "first_farmer" if seed % 2 else "second_farmer"
        )
        for arm in ev.FINAL2_ARMS:
            rows.append(
                _row(seed, arm, outcomes[arm], role=role, position=position)
            )
    return rows


def test_final2_plan_is_six_arms_same_deal_focus_zero() -> None:
    plan = ev.final_game_plan_v2([7, 8])
    assert len(plan) == 12
    assert {item["arm"] for item in plan} == set(ev.FINAL2_ARMS)
    assert all(item["focus_seat"] == 0 for item in plan)
    for seed in (7, 8):
        assert {item["arm"] for item in plan if item["seed"] == seed} == set(
            ev.FINAL2_ARMS
        )
    with pytest.raises(ev.EvaluationError):
        ev.final_game_plan_v2([7], ("ppo-1", "bc"))


def test_final2_summary_retains_primary_2pp_and_reports_direct_contrast_separately() -> None:
    passing = {
        "ppo-1": "draw",
        "ppo-2": "draw",
        "ppo-1-nosnap": "win",
        "ppo-2-nosnap": "win",
        "bc": "loss",
        "bc_plus": "loss",
    }
    summary = ev.summarize_final_v2(
        _six_arm_rows(passing), guardrail_status="not_triggered", resamples=200, seed=123
    )
    assert summary["kind"] == "final_evaluation_summary_v2"
    assert summary["protocol"] == ev.FINAL2_PROTOCOL
    assert summary["batch"] == "neural-final-2"
    assert summary["arms"] == list(ev.FINAL2_ARMS)
    assert summary["n_deals"] == 12
    assert summary["bootstrap"]["arms_share_resamples"] is True
    assert summary["resolution"]["target_pp"] == 2.0
    assert summary["comparisons"]["ppo_minus_bc"]["mean_pp"] == 100.0
    assert summary["comparisons"]["ppo_minus_bc_plus"]["mean_pp"] == 100.0
    assert summary["main_decision"]["passed"] is True
    assert summary["main_decision"]["multiplicity_correction"] == "none"
    assert summary["direct_contrast"]["combined"]["mean_pp"] == 100.0
    assert "ppo_minus_control" in summary["comparisons"]
    assert "ppo-1-nosnap_minus_ppo-1" in summary["comparisons"]
    assert "ppo-2-nosnap_minus_ppo-2" in summary["comparisons"]
    assert summary["direct_contrast"]["lines"]["ppo-1-nosnap"]["mean_pp"] == 100.0
    assert "不替代" in summary["direct_contrast"]["note"]
    assert "2pp" in summary["note"]

    # 六臂主判据只看 no-snapshot 两线合并；mixed control 胜不能代替 treatment 失败。
    failing = {
        "ppo-1": "win",
        "ppo-2": "win",
        "ppo-1-nosnap": "draw",
        "ppo-2-nosnap": "draw",
        "bc": "win",
        "bc_plus": "win",
    }
    failed = ev.summarize_final_v2(
        _six_arm_rows(failing), guardrail_status="not_triggered", resamples=200, seed=123
    )
    assert failed["main_decision"]["passed"] is False
    assert failed["comparisons"]["ppo_minus_bc"]["mean_pp"] == -100.0
    # direct 为正也不能替代主判据。
    direct_positive = {
        "ppo-1": "draw",
        "ppo-2": "draw",
        "ppo-1-nosnap": "win",
        "ppo-2-nosnap": "win",
        "bc": "win",
        "bc_plus": "win",
    }
    positive_direct_failed = ev.summarize_final_v2(
        _six_arm_rows(direct_positive),
        guardrail_status="not_triggered",
        resamples=200,
        seed=123,
    )
    assert positive_direct_failed["main_decision"]["passed"] is False
    assert positive_direct_failed["direct_contrast"]["combined"]["mean_pp"] == 100.0

    # direct 为负也如实报告，不能用主判据通过掩盖。
    negative_direct = {
        "ppo-1": "win",
        "ppo-2": "win",
        "ppo-1-nosnap": "win",
        "ppo-2-nosnap": "win",
        "bc": "loss",
        "bc_plus": "loss",
    }
    negative_rows = _six_arm_rows(negative_direct)
    for row in negative_rows:
        if row["seed"] == 11 and row["arm"].endswith("-nosnap"):
            row["outcome"] = "draw"
    negative = ev.summarize_final_v2(
        negative_rows,
        guardrail_status="not_triggered",
        resamples=200,
        seed=123,
    )
    assert negative["main_decision"]["passed"] is True
    assert negative["direct_contrast"]["combined"]["mean_pp"] < 0.0


def test_final2_summary_rejects_missing_extra_arm_and_keeps_guardrail() -> None:
    outcomes = {arm: "loss" for arm in ev.FINAL2_ARMS}
    rows = _six_arm_rows(outcomes)
    missing = [row for row in rows if not (row["seed"] == 0 and row["arm"] == "bc")]
    with pytest.raises(ev.EvaluationError, match="缺评测臂"):
        ev.summarize_final_v2(
            missing, guardrail_status="not_triggered", resamples=10
        )
    extra = [dict(row) for row in rows]
    extra.append(_row(0, "ppo-3", "win", role="landlord", position="landlord"))
    with pytest.raises(ev.EvaluationError, match="六臂"):
        ev.summarize_final_v2(
            extra, guardrail_status="not_triggered", resamples=10
        )
    guardrail = ev.summarize_final_v2(
        rows, guardrail_status="guardrail_triggered", resamples=10
    )
    assert guardrail["main_decision"]["status"] == "guardrail_triggered"
    assert guardrail["main_decision"]["passed"] is False


# ---------------------------------------------------------------------------
# 旧 control 复用 / 六臂入口
# ---------------------------------------------------------------------------


def test_resolver_requires_current_code_for_treatments_but_accepts_historical_controls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    current = "c" * 40
    monkeypatch.setattr(
        storage, "git_state", lambda *a, **k: {"commit": current, "dirty": False}
    )
    current_env = {"mode": "current"}
    monkeypatch.setattr(
        ev.ppo, "training_environment_summary", lambda line: current_env
    )
    current_env_sha = storage.sha256_text(storage.canonical_json(current_env))

    def fake_best(path, line):
        treatment = line.endswith("-nosnap")
        return {
            "line": line,
            "code_commit": current if treatment else "o" * 40,
            "environment_sha256": current_env_sha if treatment else "old-env",
            "model": {
                "dir": str(Path(path) / "model"),
                "sha256": "w" * 64,
                "policy_version": line,
            },
        }

    monkeypatch.setattr(ev.ppo, "best_checkpoint_model_from_line", fake_best)
    dirs = {
        line: tmp_path / line for line in ev.FINAL2_LINE_ARMS
    }
    resolved = ev._resolve_formal_ppo_models(
        line_run_dirs=dirs,
        ppo_models=None,
        expected_lines=ev.FINAL2_LINE_ARMS,
        current_code_lines=ev.FINAL2_TREATMENT_ARMS,
    )
    assert set(resolved) == set(ev.FINAL2_LINE_ARMS)

    def stale_treatment(path, line):
        info = fake_best(path, line)
        info["code_commit"] = "o" * 40
        return info

    monkeypatch.setattr(ev.ppo, "best_checkpoint_model_from_line", stale_treatment)
    with pytest.raises(ev.EvaluationError):
        ev._resolve_formal_ppo_models(
            line_run_dirs=dirs,
            ppo_models=None,
            expected_lines=ev.FINAL2_LINE_ARMS,
            current_code_lines=ev.FINAL2_TREATMENT_ARMS,
        )


def test_fork_runner_starts_after_4k_keeps_prefix_and_uses_old_rng_without_counting_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    source_dir = runs / "neural-ppo-1"
    source_dir.mkdir()
    source = _source_manifest("ppo-1-nosnap")
    source["aux_schedule_sha256"] = "a" * 64
    source["bc_weights_sha256"] = "b" * 64
    source_path = source_dir / "line-manifest.json"
    source_path.write_text(storage.canonical_json(source), encoding="utf-8")
    source_sha = storage.sha256_file(source_path)

    bc_run = tmp_path / "bc-run"
    (bc_run / "bc-plus").mkdir(parents=True)
    (bc_run / "bc-plus" / "schedule.json").write_text(
        '{"decision_count": 1}', encoding="utf-8"
    )
    schedule_sha = storage.sha256_file(bc_run / "bc-plus" / "schedule.json")
    source["aux_schedule_sha256"] = schedule_sha
    source_path.write_text(storage.canonical_json(source), encoding="utf-8")
    source_sha = storage.sha256_file(source_path)

    model = NS(weights_sha256=lambda: "f" * 64)
    optimizer = NS(state=NS(step=2_072))
    cache = NS(rows=1, close=lambda: None)
    fork_state_calls: list[dict] = []
    train_calls: list[dict] = []

    monkeypatch.setattr(
        ppo,
        "load_ticket03_models",
        lambda *a, **k: {
            "models": {"bc": {"dir": "dummy", "sha256": "b" * 64}}
        },
    )
    monkeypatch.setattr(ppo.bc, "configure_single_thread", lambda: None)
    monkeypatch.setattr(ppo.bc, "validate_aux_schedule", lambda *a: None)
    monkeypatch.setattr(ppo.bc, "load_feature_cache", lambda *a, **k: cache)
    monkeypatch.setattr(
        ppo,
        "_load_fork_source_state",
        lambda **kwargs: (
            fork_state_calls.append(kwargs) or kwargs["prefix_plan"],
            model,
            optimizer,
        ),
    )
    monkeypatch.setattr(ppo, "optimizer_state_sha256", lambda *a: "o" * 64)
    monkeypatch.setattr(ppo, "load_ppo_feature_cache", lambda *a, **k: cache)
    monkeypatch.setattr(ppo, "make_aux_provider", lambda *a, **k: None)
    monkeypatch.setattr(
        ppo,
        "train_ppo_on_cache",
        lambda *a, **k: (train_calls.append(k) or {"updates": 1}),
    )
    monkeypatch.setattr(ppo, "save_snapshot_model", lambda *a, **k: {"dir": "mock", "sha256": "f" * 64})
    monkeypatch.setattr(storage, "git_state", lambda *a, **k: {"commit": "d" * 40, "dirty": False})
    monkeypatch.setattr(storage, "environment_summary", lambda *a, **k: {"test": True})
    monkeypatch.setattr(ppo, "discard_block_artifacts", lambda *a, **k: {})
    monkeypatch.setattr(ppo, "PPO_BLOCK_GAMES", 2)

    def build(task_results, *, output_dir, binding, **kwargs):
        output_dir.mkdir()
        (output_dir / "manifest.json").write_text("{}", encoding="utf-8")
        return {"rows": 1, "candidates": 1}

    monkeypatch.setattr(ppo, "build_ppo_feature_cache", build)

    def save(path, *args, binding, **kwargs):
        return {"binding": dict(binding), "optimizer_sha256": "o" * 64}

    monkeypatch.setattr(ppo, "save_ppo_checkpoint", save)

    def submit(tasks, *, on_result, **kwargs):
        result = {
            "task_id": tasks[0]["task_id"],
            "status": "complete",
            "group": "train",
            "games_started": 2,
            "games_completed": 2,
            "decisions": [],
            "elapsed_seconds": 0.0,
            "peak_rss_mib": 0.0,
        }
        on_result(result)
        return {
            "results": [result],
            "tasks_completed": 1,
            "tasks_total": 1,
            "tasks_not_submitted": 0,
        }

    monkeypatch.setattr(ppo, "run_ppo_tasks", submit)

    class _InheritedDevEvaluator:
        def verify_result(self, **kwargs):
            raise AssertionError("fork 的继承 4k 行不得交给当前 dev evaluator 验真")

    report = ppo.run_ppo_line(
        line="ppo-1-nosnap",
        bc_run_dir=bc_run,
        run_root=runs,
        ledger_root=tmp_path / "ledger",
        max_blocks=5,
        checkpoint_evaluator=_InheritedDevEvaluator(),
        planned_seconds=18_000,
        cap_seconds=28_800,
        planned_remaining_seconds=0,
    )
    assert report["status"] == "completed"
    assert report["completed_blocks"] == 5
    assert source_path.read_text(encoding="utf-8") == storage.canonical_json(source)
    assert storage.sha256_file(source_path) == source_sha
    assert len(train_calls) == 1
    # 训练 / epoch 顺序 / 块报告都保留旧 line 标识；分支名只在 manifest / 登记上。
    assert train_calls[0]["line"] == "ppo-1"
    assert train_calls[0]["block_index"] == 4
    assert len(fork_state_calls) == 1
    assert fork_state_calls[0]["source_manifest"]["line"] == "ppo-1"

    run_dir = runs / "neural-ppo-1-nosnap"
    manifest_payload = json.loads(
        (run_dir / "line-manifest.json").read_text(encoding="utf-8")
    )
    assert manifest_payload["line"] == "ppo-1-nosnap"
    assert manifest_payload["line_rng_id"] == "ppo-1"
    assert manifest_payload["snapshot_mode"] == "off"
    assert manifest_payload["completed_blocks"] == 5
    assert manifest_payload["block_digests"][:4] == source["block_digests"]
    assert set(manifest_payload["checkpoints"]) == {"0", "1", "2", "3", "4"}
    assert manifest_payload["dev_history"] == source["dev_history"]
    assert manifest_payload["fork"]["source_manifest_sha256"] == source_sha
    block_report = json.loads(
        (run_dir / "blocks" / "block-0004-inv-01" / "block-report.json").read_text(
            encoding="utf-8"
        )
    )
    assert block_report["line"] == "ppo-1"
    assert block_report["behavior_policy_version"].startswith("ppo-1-b0004-")
    assert block_report["policy_version"].startswith("ppo-1-a0004-")
    assert manifest_payload["checkpoints"]["4"]["binding"]["line"] == "ppo-1"
    registry_record = json.loads(
        (run_dir / "run-registry.json").read_text(encoding="utf-8")
    )
    assert registry_record["protocol"] == registry.TICKET08_FORK_REGISTRY_PROTOCOL
    assert registry_record["metadata"]["protocol"] == "ticket08-ppo-fork-v1"

    ledger = storage.ExecutionLedger(tmp_path / "ledger")
    records = [record for _path, record in ledger.attempt_records() if record.get("run_name") == "neural-ppo-1-nosnap"]
    assert len(records) == 1
    assert records[0]["games_completed"] == 2
    assert records[0]["metadata"]["reused_prefix_blocks"] == 4
    assert records[0]["metadata"]["reused_prefix_games"] == 8
    # 只新增 1 块 2 局；4k 前缀不进入本次执行的局数。
    assert report["completed_blocks"] - 4 == 1


def test_final2_requires_preflight_run_dirs_as_a_mandatory_keyword() -> None:
    signature = inspect.signature(ev.run_final_evaluation_v2)
    parameter = signature.parameters["control_preflight_run_dirs"]
    assert parameter.default is inspect.Parameter.empty
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY


def test_final2_refuses_when_preflight_validation_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        ev.ppo,
        "load_ticket03_models",
        lambda *a, **k: {
            "models": {
                "bc": {"dir": "/fake/bc", "sha256": "b" * 64},
                "bc_plus": {"dir": "/fake/bc-plus", "sha256": "p" * 64},
            },
            "guardrail": {"triggered": False, "status": "not_triggered"},
        },
    )
    monkeypatch.setattr(ev, "_verify_ticket08_control_best", lambda dirs: None)
    monkeypatch.setattr(
        ev,
        "_resolve_formal_ppo_models",
        lambda **kwargs: {
            line: {
                "dir": f"/fake/{line}/model",
                "sha256": f"{index:x}" * 64,
                "policy_version": line,
            }
            for index, line in enumerate(ev.FINAL2_LINE_ARMS, start=1)
        },
    )
    monkeypatch.setattr(
        storage, "git_state", lambda *a, **k: {"commit": "c" * 40, "dirty": False}
    )
    monkeypatch.setattr(
        ev.ppo, "training_environment_summary", lambda line: {"mode": "preflight-env"}
    )

    def reject(**kwargs):
        raise preflight.PreflightError("preflight failed")

    monkeypatch.setattr(ev.preflight, "validate_control_preflight", reject)
    executed: list[dict] = []
    monkeypatch.setattr(
        ev, "_execute_evaluation_stage", lambda **kwargs: executed.append(kwargs)
    )
    dirs = {line: tmp_path / line for line in ev.FINAL2_LINE_ARMS}
    preflight_dirs = {
        line: tmp_path / f"preflight-{line}" for line in ev.FINAL2_CONTROL_ARMS
    }
    with pytest.raises(preflight.PreflightError, match="preflight failed"):
        ev.run_final_evaluation_v2(
            bc_run_dir=tmp_path / "bc-run",
            line_run_dirs=dirs,
            control_preflight_run_dirs=preflight_dirs,
            run_root=tmp_path / "runs",
            ledger_root=tmp_path / "ledger",
        )
    assert executed == []


def test_final2_controls_must_be_the_frozen_4k_and_24k_best(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def make_info(best: int, sha: str):
        def fake(path, line):
            return {
                "best_checkpoint": best if line == "ppo-1" else 24,
                "model": {
                    "dir": str(Path(path) / "model"),
                    "sha256": sha if line == "ppo-1" else ev.TICKET08_CONTROL_BEST["ppo-2"]["weights_sha256"],
                    "policy_version": line,
                },
            }

        return fake

    dirs = {line: tmp_path / line for line in ev.FINAL2_CONTROL_ARMS}
    monkeypatch.setattr(
        ev.ppo,
        "best_checkpoint_model_from_line",
        make_info(4, ev.TICKET08_CONTROL_BEST["ppo-1"]["weights_sha256"]),
    )
    ev._verify_ticket08_control_best(dirs)
    monkeypatch.setattr(ev.ppo, "best_checkpoint_model_from_line", make_info(8, "x" * 64))
    with pytest.raises(ev.EvaluationError):
        ev._verify_ticket08_control_best(dirs)


def test_final2_batch_consumption_marker_blocks_a_second_consumption(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    handle = registry.RunRegistry(
        [runs],
        index_root=tmp_path / "registry",
        protocol=registry.TICKET08_PROTOCOL,
    )
    ev._consume_evaluation_batch_once(
        handle,
        resolved_root=runs,
        batch_name="neural-final-2",
        batch_seeds_sha256="s" * 64,
        protocol=ev.FINAL2_PROTOCOL,
    )
    with pytest.raises(ev.EvaluationError, match="只读一次"):
        ev._consume_evaluation_batch_once(
            handle,
            resolved_root=runs,
            batch_name="neural-final-2",
            batch_seeds_sha256="s" * 64,
            protocol=ev.FINAL2_PROTOCOL,
        )
    marker = json.loads(
        (runs / "consumed-neural-final-2" / "run-registry.json").read_text(
            encoding="utf-8"
        )
    )
    assert marker["status"] == "completed"
    assert marker["protocol"] == registry.TICKET08_PROTOCOL
    assert marker["identity"]["stage"] == "final-batch-consumption"
    assert marker["metadata"]["one_shot"] is True


def test_final2_execution_registers_under_ticket08_registry_protocol(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = 123
    (tmp_path / "runs").mkdir()
    batch = NS(seeds=(seed,), sha256="s" * 64)
    monkeypatch.setattr(ev, "_seed_batch", lambda name: batch)
    monkeypatch.setattr(
        storage, "git_state", lambda *a, **k: {"commit": "c" * 40, "dirty": False}
    )
    monkeypatch.setattr(ev.bc, "configure_single_thread", lambda: None)
    arms = {
        arm: {
            "dir": f"/fake/{arm}",
            "sha256": f"{index:x}" * 64,
            "policy_version": arm,
        }
        for index, arm in enumerate(ev.FINAL2_ARMS, start=1)
    }
    rows = []
    for arm in ev.FINAL2_ARMS:
        row = _row(seed, arm, "loss", role="landlord", position="landlord")
        row["weights_sha256"] = arms[arm]["sha256"]
        rows.append(row)

    def fake_evaluate_arms(*, on_result, **kwargs):
        result = {
            "task_id": "eval/00000",
            "games_started": len(rows),
            "games_completed": len(rows),
            "rows": rows,
            "elapsed_seconds": 0.0,
            "peak_rss_mib": 0.0,
        }
        on_result(result)
        return {
            "scheduler": {
                "results": [result],
                "tasks_total": 1,
                "tasks_completed": 1,
                "tasks_not_submitted": 0,
                "errors": [],
                "stop_requested": False,
            },
            "rows": rows,
        }

    monkeypatch.setattr(ev, "evaluate_arms", fake_evaluate_arms)
    report = ev._execute_evaluation_stage(
        stage="final",
        run_name="final-2-protocol-test",
        batch_name="neural-final-2",
        seeds=(seed,),
        arms=arms,
        run_root=tmp_path / "runs",
        ledger_root=tmp_path / "ledger",
        planned_seconds=1_000.0,
        cap_seconds=2_000.0,
        planned_remaining_seconds=None,
        registry_models={arm: spec["sha256"] for arm, spec in arms.items()},
        expected_games=len(rows),
        summary_builder=lambda values: {"rows": len(values)},
        protocol=ev.FINAL2_PROTOCOL,
        registry_protocol=registry.TICKET08_PROTOCOL,
        consume_batch_once=True,
    )
    assert report["protocol"] == ev.FINAL2_PROTOCOL
    assert report["registry_protocol"] == registry.TICKET08_PROTOCOL
    assert report["registry"]["protocol"] == registry.TICKET08_PROTOCOL
    assert report["games_completed"] == len(rows)
    record = json.loads(
        (tmp_path / "runs" / "final-2-protocol-test" / "run-registry.json").read_text(
            encoding="utf-8"
        )
    )
    assert record["protocol"] == registry.TICKET08_PROTOCOL
    marker = json.loads(
        (
            tmp_path
            / "runs"
            / "consumed-neural-final-2"
            / "run-registry.json"
        ).read_text(encoding="utf-8")
    )
    assert marker["protocol"] == registry.TICKET08_PROTOCOL
    assert marker["status"] == "completed"


def test_run_final2_uses_final_2_six_arms_and_protocol_without_running_games(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        ev.ppo,
        "load_ticket03_models",
        lambda *a, **k: {
            "models": {
                "bc": {"dir": "/fake/bc", "sha256": "b" * 64},
                "bc_plus": {"dir": "/fake/bc-plus", "sha256": "p" * 64},
            },
            "guardrail": {"triggered": False, "status": "not_triggered"},
        },
    )
    monkeypatch.setattr(ev, "_verify_ticket08_control_best", lambda dirs: None)
    monkeypatch.setattr(ev, "summarize_final_v2", lambda *a, **k: {})
    monkeypatch.setattr(ev, "_ticket03_sensitivity_reference", lambda *a: {})
    monkeypatch.setattr(
        storage, "git_state", lambda *a, **k: {"commit": "c" * 40, "dirty": False}
    )
    monkeypatch.setattr(
        ev.ppo, "training_environment_summary", lambda line: {"mode": "preflight-env"}
    )
    gate_calls: list[dict] = []
    evidence = {
        "kind": "control_equivalence_preflight",
        "protocol": preflight.CONTROL_EQUIVALENCE_PROTOCOL,
        "status": "passed",
        "lines": {
            line: {"semantic_sha256": f"{index}" * 64}
            for index, line in enumerate(ev.FINAL2_CONTROL_ARMS, start=1)
        },
    }

    def fake_gate(**kwargs):
        gate_calls.append(kwargs)
        return evidence

    monkeypatch.setattr(ev.preflight, "validate_control_preflight", fake_gate)
    monkeypatch.setattr(
        ev,
        "_resolve_formal_ppo_models",
        lambda **kwargs: {
            line: {
                "dir": f"/fake/{line}/model",
                "sha256": f"{index:x}" * 64,
                "policy_version": line,
            }
            for index, line in enumerate(ev.FINAL2_LINE_ARMS, start=1)
        },
    )
    captured: dict = {}

    def fake_execute(**kwargs):
        captured.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr(ev, "_execute_evaluation_stage", fake_execute)
    dirs = {line: tmp_path / line for line in ev.FINAL2_LINE_ARMS}
    preflight_dirs = {
        line: tmp_path / f"preflight-{line}" for line in ev.FINAL2_CONTROL_ARMS
    }
    result = ev.run_final_evaluation_v2(
        bc_run_dir=tmp_path / "bc-run",
        line_run_dirs=dirs,
        control_preflight_run_dirs=preflight_dirs,
        run_root=tmp_path / "runs",
        ledger_root=tmp_path / "ledger",
    )
    assert result == {"ok": True}
    expected_env = storage.sha256_text(
        storage.canonical_json({"mode": "preflight-env"})
    )
    assert gate_calls == [
        {
            "control_run_dirs": {
                line: dirs[line] for line in ev.FINAL2_CONTROL_ARMS
            },
            "preflight_run_dirs": preflight_dirs,
            "expected_code_commit": "c" * 40,
            "expected_environment_sha256": {
                line: expected_env for line in ev.FINAL2_CONTROL_ARMS
            },
        }
    ]
    summary = captured["summary_builder"]([])
    assert summary["control_preflight"] == evidence
    assert captured["registry_metadata_extra"]["control_preflight"]["status"] == "passed"
    assert captured["batch_name"] == "neural-final-2"
    assert captured["stage"] == "final"
    assert captured["protocol"] == ev.FINAL2_PROTOCOL
    assert captured["registry_protocol"] == registry.TICKET08_PROTOCOL
    assert captured["consume_batch_once"] is True
    assert captured["expected_games"] == 4_096 * 6
    assert set(captured["arms"]) == set(ev.FINAL2_ARMS)
    assert captured["arms"]["ppo-1"]["sha256"] == "1" * 64
    assert captured["arms"]["ppo-2-nosnap"]["sha256"] == "4" * 64
    assert captured["arms"]["bc"]["policy_version"] == "bc"
    assert captured["arms"]["bc_plus"]["policy_version"] == "bc_plus"
    assert set(captured["registry_models"]) == set(ev.FINAL2_ARMS)


# ---------------------------------------------------------------------------
# final2 守卫：warmup 与 in-flight 单位（票 08 技术重试前置修复）
# ---------------------------------------------------------------------------


def test_evaluation_task_work_units_are_games_for_arms_and_direct(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, list[dict]] = {}

    def fake_run_evaluation_tasks(tasks, **kwargs):
        captured[kwargs["task_fn"].__name__] = [dict(task) for task in tasks]
        return {"results": []}

    monkeypatch.setattr(ev, "run_evaluation_tasks", fake_run_evaluation_tasks)
    seeds = tuple(range(30))
    arms = {f"arm-{index}": {"sha256": "a" * 64} for index in range(6)}
    ev.evaluate_arms(
        seeds=seeds,
        arms=arms,
        workers=8,
        shard_deals=25,
        run_dir=tmp_path / "arms-run",
    )
    ev.evaluate_direct(
        seeds=seeds,
        lines={"ppo-1": {"sha256": "l1"}, "ppo-2": {"sha256": "l2"}},
        bc_spec={"sha256": "b" * 64},
        workers=8,
        shard_deals=25,
        run_dir=tmp_path / "direct-run",
    )
    arms_tasks = captured["evaluation_arms_task"]
    direct_tasks = captured["evaluation_direct_task"]
    assert [task["work_units"] for task in arms_tasks] == [150, 30]
    assert [task["work_units"] for task in direct_tasks] == [100, 20]
    assert arms_tasks[0]["work_units"] == len(arms_tasks[0]["seeds"]) * len(arms)
    assert direct_tasks[0]["work_units"] == (
        len(direct_tasks[0]["deals"]) * 2 * 2
    )


def test_evaluation_guard_warmup_matches_ppo_task_threshold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_guard = storage.RuntimeGuard

    class SpyGuard(real_guard):
        records: list[tuple[dict, dict]] = []

        def check(self, **kwargs):
            summary = super().check(**kwargs)
            type(self).records.append((dict(kwargs), dict(summary)))
            return summary

    SpyGuard.records = []
    monkeypatch.setattr(storage, "RuntimeGuard", SpyGuard)
    monkeypatch.setattr(
        storage, "git_state", lambda *a, **k: {"commit": "e" * 40, "dirty": False}
    )
    clock = [0.0]
    monkeypatch.setattr(storage.time, "perf_counter", lambda: clock[0])
    batch = NS(seeds=tuple(range(4096)), sha256="s" * 64)
    monkeypatch.setattr(ev, "_seed_batch", lambda name: batch)

    def fake_run_evaluation_tasks(tasks, *, on_result, poll, in_flight_state, **kwargs):
        assert len(tasks) == 164
        first_wave = tasks[:8]
        assert [task["work_units"] for task in first_wave] == [150] * 8
        in_flight_state["tasks_in_flight"] = 8
        in_flight_state["units_in_flight"] = float(
            sum(task["work_units"] for task in first_wave)
        )
        in_flight_state["tasks_completed"] = 0
        # 票 08 原始失败的时刻：首轮 8 个 worker 尚未返回结果，已过 58s。
        clock[0] = 58.0
        poll()
        results: list[dict] = []
        for index in range(8):
            in_flight_state["units_in_flight"] -= float(tasks[index]["work_units"])
            in_flight_state["tasks_in_flight"] = 8 - (index + 1)
            in_flight_state["tasks_completed"] = index + 1
            result = {
                "task_id": f"eval/{index:05d}",
                "games_started": 0,
                "games_completed": 0,
                "rows": [],
                "elapsed_seconds": 0.0,
                "peak_rss_mib": 0.0,
            }
            results.append(result)
            on_result(result)
        # 首轮任务完成后 scheduler 会补派下一轮；此时 warmup 必须已经结束。
        in_flight_state["tasks_in_flight"] = 8
        in_flight_state["units_in_flight"] = float(
            sum(task["work_units"] for task in tasks[8:16])
        )
        in_flight_state["tasks_completed"] = 8
        poll()
        return {
            "results": results,
            "errors": [],
            "stop_requested": False,
            "tasks_total": len(tasks),
            "tasks_completed": 8,
            "tasks_submitted": 16,
            "tasks_not_submitted": len(tasks) - 16,
        }

    monkeypatch.setattr(ev, "run_evaluation_tasks", fake_run_evaluation_tasks)
    (tmp_path / "runs").mkdir()
    arms = {f"arm-{index}": {"sha256": "a" * 64} for index in range(6)}
    with pytest.raises(ev.EvaluationError, match="评测未完成"):
        ev._execute_evaluation_stage(
            stage="final",
            run_name="warmup-regression",
            batch_name="fake-batch",
            seeds=batch.seeds,
            arms=arms,
            run_root=tmp_path / "runs",
            ledger_root=tmp_path / "ledger",
            planned_seconds=12_292.0,
            cap_seconds=13_521.2,
            planned_remaining_seconds=3_600.0,
            registry_models={arm: spec["sha256"] for arm, spec in arms.items()},
            expected_games=24_576,
            summary_builder=lambda rows: {},
            consume_batch_once=False,
        )
    records = [item for item in SpyGuard.records]
    checks = [record for record in records if "warmup" in record[0]]
    polls = [record for record in checks if record[0].get("label") == "poll"]
    assert len(polls) == 2
    assert polls[0][0]["warmup"] is True
    assert polls[0][0]["in_flight_units"] == 1_200.0
    assert polls[0][0]["completed"] == 0.0
    assert polls[1][0]["warmup"] is False
    assert polls[1][0]["in_flight_units"] == 1_200.0
    task_calls = [
        record for record in checks if str(record[0].get("label", "")).startswith("task ")
    ]
    assert [record[0]["warmup"] for record in task_calls] == [True] * 7 + [False]
    assert [record[0]["in_flight_units"] for record in task_calls] == [
        1_050.0,
        900.0,
        750.0,
        600.0,
        450.0,
        300.0,
        150.0,
        0.0,
    ]
    assert all(
        record[1]["predicted_stage_seconds"] <= 13_521.2 for record in checks
    )

# ---------------------------------------------------------------------------
# 票 08 final-2 技术重试：守卫修复 + evaluation-only commit + 一次性 marker
# ---------------------------------------------------------------------------


def _write_final2_retry_fixture(tmp_path: Path) -> dict:
    training_commit = ev.FINAL2_TECHNICAL_RETRY_TRAINING_COMMIT
    eval_commit = "f" * 40
    batch_sha = "s" * 64
    runs = tmp_path / "runs"
    ledger_root = tmp_path / "ledger"
    runs.mkdir()
    line_run_dirs = {
        line: runs / f"neural-{line}" for line in ev.FINAL2_LINE_ARMS
    }
    environment_sha = storage.sha256_text(storage.canonical_json({"mode": "dev-env"}))
    for line, run_dir in line_run_dirs.items():
        run_dir.mkdir(parents=True)
        code = training_commit if line in ev.FINAL2_TREATMENT_ARMS else "o" * 40
        (run_dir / "line-manifest.json").write_text(
            storage.canonical_json(
                {
                    "line": line,
                    "code_commit": code,
                    "environment_sha256": environment_sha,
                }
            ),
            encoding="utf-8",
        )
    preflight_dirs = {
        source: runs / f"preflight-{source}" for source in ev.FINAL2_CONTROL_ARMS
    }
    preflight_env = storage.sha256_text(
        storage.canonical_json({"mode": "preflight-env"})
    )
    for source, run_dir in preflight_dirs.items():
        run_dir.mkdir(parents=True)
        (run_dir / "line-manifest.json").write_text(
            storage.canonical_json(
                {
                    "line": f"ppo-{source[-1]}-preflight",
                    "code_commit": training_commit,
                    "environment_sha256": preflight_env,
                }
            ),
            encoding="utf-8",
        )
    marker_dir = runs / ev.FINAL2_TECHNICAL_RETRY_ORIGINAL_MARKER_NAME
    marker_dir.mkdir()
    marker_path = marker_dir / "run-registry.json"
    marker_path.write_text(
        storage.canonical_json(
            {
                "protocol": registry.TICKET08_PROTOCOL,
                "run_id": ev.FINAL2_TECHNICAL_RETRY_ORIGINAL_MARKER_NAME,
                "status": "completed",
                "identity": {"batch_name": "neural-final-2"},
                "metadata": {"one_shot": True},
            }
        ),
        encoding="utf-8",
    )
    failed_dir = runs / ev.FINAL2_TECHNICAL_RETRY_ORIGINAL_RUN_NAME
    failed_dir.mkdir()
    failed_registry_path = failed_dir / "run-registry.json"
    failed_registry_path.write_text(
        storage.canonical_json(
            {
                "protocol": registry.TICKET08_PROTOCOL,
                "run_id": ev.FINAL2_TECHNICAL_RETRY_ORIGINAL_RUN_NAME,
                "status": "failed",
                "identity": {"batch_name": "neural-final-2"},
                "error": "EvaluationError: synthetic known failure",
            }
        ),
        encoding="utf-8",
    )
    protocol_dir = ledger_root / storage.TICKET03_PROTOCOL
    protocol_dir.mkdir(parents=True)

    def write_attempt(key: str, payload: dict) -> Path:
        path = protocol_dir / key / "attempt-0001.json"
        path.parent.mkdir()
        path.write_text(storage.canonical_json(payload), encoding="utf-8")
        return path

    failed_attempt_path = write_attempt(
        "known-failed-attempt",
        {
            "kind": "execution_attempt",
            "protocol": storage.TICKET03_PROTOCOL,
            "run_name": ev.FINAL2_TECHNICAL_RETRY_ORIGINAL_RUN_NAME,
            "status": "failed",
            "games_completed": 682,
            "wall_seconds": 58.29,
            "code": {"commit": training_commit},
            "run_dir": str(failed_dir),
        },
    )
    write_attempt(
        "training-attempt",
        {
            "kind": "execution_attempt",
            "protocol": storage.TICKET03_PROTOCOL,
            "run_name": "neural-ppo-1-nosnap",
            "status": "completed",
            "wall_seconds": 10_800.25,
            "code": {"commit": training_commit},
        },
    )
    write_attempt(
        "evaluation-attempt",
        {
            "kind": "execution_attempt",
            "protocol": storage.TICKET03_PROTOCOL,
            "run_name": "previous-eval-only-attempt",
            "status": "completed",
            "wall_seconds": 4.0,
            "code": {"commit": eval_commit},
        },
    )
    write_attempt(
        "old-attempt",
        {
            "kind": "execution_attempt",
            "protocol": storage.TICKET03_PROTOCOL,
            "run_name": "old-ticket",
            "status": "completed",
            "wall_seconds": 50.0,
            "code": {"commit": "x" * 40},
        },
    )
    evidence = {
        "protocol": preflight.CONTROL_EQUIVALENCE_PROTOCOL,
        "status": "passed",
        "lines": {
            "ppo-1": {"semantic_sha256": "1" * 64},
            "ppo-2": {"semantic_sha256": "2" * 64},
        },
    }
    frozen = {
        "models": {
            "bc": {"dir": "/fake/bc", "sha256": "b" * 64},
            "bc_plus": {"dir": "/fake/bc-plus", "sha256": "p" * 64},
        },
        "guardrail": {"triggered": False, "status": "not_triggered"},
    }
    resolved_models = {
        line: {
            "dir": f"/fake/{line}/model",
            "sha256": f"{index:x}" * 64,
            "policy_version": line,
        }
        for index, line in enumerate(ev.FINAL2_LINE_ARMS, start=1)
    }
    bindings = ev._final2_retry_bindings(
        line_run_dirs=line_run_dirs,
        control_preflight_run_dirs=preflight_dirs,
        preflight_evidence=evidence,
        frozen=frozen,
        resolved_models=resolved_models,
    )
    budget = ev._final2_retry_budget(
        ledger_root=ledger_root,
        training_code_commit=training_commit,
        evaluation_code_commit=eval_commit,
    )
    record = {
        "kind": ev.FINAL2_TECHNICAL_RETRY_EXCEPTION_KIND,
        "schema_version": 1,
        "protocol": ev.FINAL2_TECHNICAL_RETRY_PROTOCOL,
        "attempt": ev.FINAL2_TECHNICAL_RETRY_ATTEMPT,
        "batch_name": "neural-final-2",
        "batch_seeds_sha256": batch_sha,
        "training_code_commit": training_commit,
        "evaluation_code_commit": eval_commit,
        "original_failure": {
            "run_name": ev.FINAL2_TECHNICAL_RETRY_ORIGINAL_RUN_NAME,
            "run_registry_path": str(failed_registry_path),
            "run_registry_sha256": storage.sha256_file(failed_registry_path),
            "marker_name": ev.FINAL2_TECHNICAL_RETRY_ORIGINAL_MARKER_NAME,
            "marker_path": str(marker_path),
            "marker_sha256": storage.sha256_file(marker_path),
            "ledger_attempt_path": str(failed_attempt_path),
            "ledger_attempt_sha256": storage.sha256_file(failed_attempt_path),
            "games_completed": 682,
            "report_exists": False,
            "games_exists": False,
            "ledger_has_outcome_fields": False,
        },
        "retry": {
            "run_name": ev.FINAL2_TECHNICAL_RETRY_RUN_NAME,
            "marker_name": ev.FINAL2_TECHNICAL_RETRY_MARKER_NAME,
        },
        "no_outcome_read": True,
        "planned_seconds": ev.TICKET08_FINAL_PLANNED_SECONDS,
        "cap_seconds": ev.TICKET08_FINAL_CAP_SECONDS,
        "planned_remaining_seconds": ev.FINAL2_TECHNICAL_RETRY_PLANNED_REMAINING_SECONDS,
        "bindings": bindings,
        "budget": budget,
    }
    exception_path = tmp_path / "final2-technical-retry-1.json"
    exception_path.write_text(storage.canonical_json(record) + "\n", encoding="utf-8")
    return {
        "record": record,
        "exception_path": exception_path,
        "line_run_dirs": line_run_dirs,
        "preflight_dirs": preflight_dirs,
        "evidence": evidence,
        "frozen": frozen,
        "resolved_models": resolved_models,
        "runs": runs,
        "ledger_root": ledger_root,
        "training_commit": training_commit,
        "eval_commit": eval_commit,
        "batch_sha": batch_sha,
        "marker_path": marker_path,
        "failed_registry_path": failed_registry_path,
        "failed_attempt_path": failed_attempt_path,
    }


def test_final2_retry_budget_counts_both_commits(tmp_path: Path) -> None:
    fixture = _write_final2_retry_fixture(tmp_path)
    budget = fixture["record"]["budget"]
    assert budget["training_code_commit_committed_seconds"] == pytest.approx(
        10_800.25 + 58.29
    )
    assert budget["evaluation_code_commit_committed_seconds"] == pytest.approx(4.0)
    assert budget["ticket08_committed_seconds"] == pytest.approx(
        10_800.25 + 58.29 + 4.0
    )
    assert budget["ticket08_projected_seconds"] == pytest.approx(
        10_800.25 + 58.29 + 4.0 + ev.TICKET08_FINAL_PLANNED_SECONDS
        + ev.FINAL2_TECHNICAL_RETRY_PLANNED_REMAINING_SECONDS
    )


def test_final2_technical_retry_uses_training_commit_and_new_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = _write_final2_retry_fixture(tmp_path)
    monkeypatch.setattr(
        storage, "git_state", lambda *a, **k: {"commit": fixture["eval_commit"], "dirty": False}
    )
    monkeypatch.setattr(
        ev, "_seed_batch", lambda name: NS(seeds=(1,), sha256=fixture["batch_sha"])
    )
    monkeypatch.setattr(ev.ppo, "load_ticket03_models", lambda *a, **k: fixture["frozen"])
    monkeypatch.setattr(ev, "_verify_ticket08_control_best", lambda dirs: None)
    scope_calls: list[dict] = []

    def fake_scope(**kwargs):
        scope_calls.append(kwargs)
        return set(ev.FINAL2_TECHNICAL_RETRY_ALLOWED_PATHS)

    monkeypatch.setattr(ev, "_final2_retry_verify_commit_scope", fake_scope)
    monkeypatch.setattr(
        ev.ppo, "training_environment_summary", lambda line: {"mode": "preflight-env"}
    )
    resolve_calls: list[dict] = []

    def fake_resolve(**kwargs):
        resolve_calls.append(kwargs)
        return fixture["resolved_models"]

    monkeypatch.setattr(ev, "_resolve_formal_ppo_models", fake_resolve)
    gate_calls: list[dict] = []

    def fake_gate(**kwargs):
        gate_calls.append(kwargs)
        return fixture["evidence"]

    monkeypatch.setattr(ev.preflight, "validate_control_preflight", fake_gate)
    captured: dict = {}

    def fake_execute(**kwargs):
        captured.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr(ev, "_execute_final2_stage", fake_execute)
    result = ev.run_final_evaluation_v2_technical_retry(
        bc_run_dir=tmp_path / "bc",
        line_run_dirs=fixture["line_run_dirs"],
        control_preflight_run_dirs=fixture["preflight_dirs"],
        exception_path=fixture["exception_path"],
        run_root=fixture["runs"],
        ledger_root=fixture["ledger_root"],
    )
    assert result == {"ok": True}
    assert scope_calls == [
        {
            "training_code_commit": fixture["training_commit"],
            "evaluation_code_commit": fixture["eval_commit"],
        }
    ]
    assert resolve_calls[0]["expected_code_commit"] == fixture["training_commit"]
    assert gate_calls[0]["expected_code_commit"] == fixture["training_commit"]
    assert captured["run_name"] == ev.FINAL2_TECHNICAL_RETRY_RUN_NAME
    assert captured["batch_consumption_marker_name"] == (
        ev.FINAL2_TECHNICAL_RETRY_MARKER_NAME
    )
    assert captured["planned_seconds"] == ev.TICKET08_FINAL_PLANNED_SECONDS
    assert captured["cap_seconds"] == ev.TICKET08_FINAL_CAP_SECONDS
    assert captured["planned_remaining_seconds"] == (
        ev.FINAL2_TECHNICAL_RETRY_PLANNED_REMAINING_SECONDS
    )
    assert captured["batch_consumption_marker_models"]["training_code_commit"] == (
        fixture["training_commit"]
    )
    assert captured["batch_consumption_marker_models"]["evaluation_code_commit"] == (
        fixture["eval_commit"]
    )
    assert captured["batch_consumption_marker_models"]["retry_protocol"] == (
        ev.FINAL2_TECHNICAL_RETRY_PROTOCOL
    )
    assert captured["batch_consumption_marker_metadata"]["no_outcome_read"] is True
    assert captured["report_extra"]["training_code_commit"] == fixture["training_commit"]
    assert captured["report_extra"]["evaluation_code_commit"] == fixture["eval_commit"]
    assert captured["report_extra"]["technical_retry"]["original_failure"] == (
        fixture["record"]["original_failure"]
    )
    assert captured["registry_metadata_extra"]["training_code_commit"] == (
        fixture["training_commit"]
    )
    assert captured["registry_metadata_extra"]["evaluation_code_commit"] == (
        fixture["eval_commit"]
    )
    assert captured["registry_metadata_extra"]["technical_retry"]["bindings"] == (
        fixture["record"]["bindings"]
    )
    assert captured["summary_extra"]["training_code_commit"] == fixture["training_commit"]
    assert captured["summary_extra"]["evaluation_code_commit"] == fixture["eval_commit"]
    assert fixture["marker_path"].is_file()
    assert fixture["failed_registry_path"].is_file()


def test_final2_retry_exception_fails_closed_on_second_marker_or_outcome_evidence(
    tmp_path: Path,
) -> None:
    fixture = _write_final2_retry_fixture(tmp_path)
    record, path, _sha, _budget = ev._final2_retry_load_exception(
        exception_path=fixture["exception_path"],
        run_root=fixture["runs"],
        ledger_root=fixture["ledger_root"],
        batch_name="neural-final-2",
        batch_seeds_sha256=fixture["batch_sha"],
        current_code_commit=fixture["eval_commit"],
    )
    assert record["no_outcome_read"] is True
    new_marker = fixture["runs"] / ev.FINAL2_TECHNICAL_RETRY_MARKER_NAME
    new_marker.mkdir()
    with pytest.raises(ev.EvaluationError, match="marker 已存在"):
        ev._final2_retry_load_exception(
            exception_path=fixture["exception_path"],
            run_root=fixture["runs"],
            ledger_root=fixture["ledger_root"],
            batch_name="neural-final-2",
            batch_seeds_sha256=fixture["batch_sha"],
            current_code_commit=fixture["eval_commit"],
        )
    new_marker.rmdir()
    failed_dir = fixture["runs"] / ev.FINAL2_TECHNICAL_RETRY_ORIGINAL_RUN_NAME
    report_path = failed_dir / "report.json"
    report_path.write_text("{}", encoding="utf-8")
    with pytest.raises(ev.EvaluationError, match="失败 run 除"):
        ev._final2_retry_load_exception(
            exception_path=fixture["exception_path"],
            run_root=fixture["runs"],
            ledger_root=fixture["ledger_root"],
            batch_name="neural-final-2",
            batch_seeds_sha256=fixture["batch_sha"],
            current_code_commit=fixture["eval_commit"],
        )
    report_path.unlink()
    games_path = failed_dir / "games.jsonl"
    games_path.write_text("", encoding="utf-8")
    with pytest.raises(ev.EvaluationError, match="失败 run 除"):
        ev._final2_retry_load_exception(
            exception_path=fixture["exception_path"],
            run_root=fixture["runs"],
            ledger_root=fixture["ledger_root"],
            batch_name="neural-final-2",
            batch_seeds_sha256=fixture["batch_sha"],
            current_code_commit=fixture["eval_commit"],
        )
    games_path.unlink()
    attempt = json.loads(
        fixture["failed_attempt_path"].read_text(encoding="utf-8")
    )
    attempt["metadata"] = {"nested": {"outcomes": []}}
    fixture["failed_attempt_path"].write_text(
        storage.canonical_json(attempt), encoding="utf-8"
    )
    record = json.loads(fixture["exception_path"].read_text(encoding="utf-8"))
    record["original_failure"]["ledger_attempt_sha256"] = storage.sha256_file(
        fixture["failed_attempt_path"]
    )
    fixture["exception_path"].write_text(
        storage.canonical_json(record), encoding="utf-8"
    )
    with pytest.raises(ev.EvaluationError, match="含结果字段"):
        ev._final2_retry_load_exception(
            exception_path=fixture["exception_path"],
            run_root=fixture["runs"],
            ledger_root=fixture["ledger_root"],
            batch_name="neural-final-2",
            batch_seeds_sha256=fixture["batch_sha"],
            current_code_commit=fixture["eval_commit"],
        )


def test_final2_retry_exception_rejects_bad_attempt_and_over_cap_budget(
    tmp_path: Path,
) -> None:
    fixture = _write_final2_retry_fixture(tmp_path)
    record = json.loads(fixture["exception_path"].read_text(encoding="utf-8"))
    record["attempt"] = 2
    fixture["exception_path"].write_text(
        storage.canonical_json(record), encoding="utf-8"
    )
    with pytest.raises(ev.EvaluationError, match="attempt=1"):
        ev._final2_retry_load_exception(
            exception_path=fixture["exception_path"],
            run_root=fixture["runs"],
            ledger_root=fixture["ledger_root"],
            batch_name="neural-final-2",
            batch_seeds_sha256=fixture["batch_sha"],
            current_code_commit=fixture["eval_commit"],
        )
    record["attempt"] = 1
    record["no_outcome_read"] = False
    fixture["exception_path"].write_text(
        storage.canonical_json(record), encoding="utf-8"
    )
    with pytest.raises(ev.EvaluationError, match="no_outcome_read"):
        ev._final2_retry_load_exception(
            exception_path=fixture["exception_path"],
            run_root=fixture["runs"],
            ledger_root=fixture["ledger_root"],
            batch_name="neural-final-2",
            batch_seeds_sha256=fixture["batch_sha"],
            current_code_commit=fixture["eval_commit"],
        )
    record["no_outcome_read"] = True
    extra_attempt_path = (
        fixture["ledger_root"] / storage.TICKET03_PROTOCOL / "over-cap" / "attempt-0001.json"
    )
    extra_attempt_path.parent.mkdir()
    extra_attempt_path.write_text(
        storage.canonical_json(
            {
                "kind": "execution_attempt",
                "protocol": storage.TICKET03_PROTOCOL,
                "run_name": "over-cap-attempt",
                "status": "completed",
                "wall_seconds": 60_000.0,
                "code": {"commit": fixture["training_commit"]},
            }
        ),
        encoding="utf-8",
    )
    record["budget"] = ev._final2_retry_budget(
        ledger_root=fixture["ledger_root"],
        training_code_commit=fixture["training_commit"],
        evaluation_code_commit=fixture["eval_commit"],
    )
    fixture["exception_path"].write_text(
        storage.canonical_json(record), encoding="utf-8"
    )
    with pytest.raises(ev.EvaluationError, match="50,000s cap"):
        ev._final2_retry_load_exception(
            exception_path=fixture["exception_path"],
            run_root=fixture["runs"],
            ledger_root=fixture["ledger_root"],
            batch_name="neural-final-2",
            batch_seeds_sha256=fixture["batch_sha"],
            current_code_commit=fixture["eval_commit"],
        )


def test_final2_retry_stage_uses_full_24k_batch_and_new_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = _write_final2_retry_fixture(tmp_path)
    captured: dict = {}

    def fake_execute(**kwargs):
        captured.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr(ev, "_execute_evaluation_stage", fake_execute)
    result = ev._execute_final2_stage(
        bc_run_dir=tmp_path / "bc",
        frozen=fixture["frozen"],
        resolved_models=fixture["resolved_models"],
        preflight_evidence=fixture["evidence"],
        run_root=fixture["runs"],
        run_name=ev.FINAL2_TECHNICAL_RETRY_RUN_NAME,
        workers=8,
        shard_deals=25,
        ledger_root=fixture["ledger_root"],
        planned_seconds=ev.TICKET08_FINAL_PLANNED_SECONDS,
        cap_seconds=ev.TICKET08_FINAL_CAP_SECONDS,
        planned_remaining_seconds=ev.FINAL2_TECHNICAL_RETRY_PLANNED_REMAINING_SECONDS,
        resamples=100,
        seed=7,
        batch_consumption_marker_name=ev.FINAL2_TECHNICAL_RETRY_MARKER_NAME,
    )
    assert result == {"ok": True}
    assert captured["batch_name"] == "neural-final-2"
    assert captured["stage"] == "final"
    assert captured["run_name"] == ev.FINAL2_TECHNICAL_RETRY_RUN_NAME
    assert len(captured["seeds"]) == 4_096
    assert captured["expected_games"] == 24_576
    assert captured["consume_batch_once"] is True
    assert captured["batch_consumption_marker_name"] == (
        ev.FINAL2_TECHNICAL_RETRY_MARKER_NAME
    )
    assert captured["planned_seconds"] == ev.TICKET08_FINAL_PLANNED_SECONDS
    assert captured["cap_seconds"] == ev.TICKET08_FINAL_CAP_SECONDS
    assert captured["planned_remaining_seconds"] == (
        ev.FINAL2_TECHNICAL_RETRY_PLANNED_REMAINING_SECONDS
    )

def test_final2_retry_marker_is_an_additional_one_shot_marker(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    handle = registry.RunRegistry(
        [runs],
        index_root=tmp_path / "registry",
        protocol=registry.TICKET08_PROTOCOL,
    )
    kwargs = {
        "resolved_root": runs,
        "batch_name": "neural-final-2",
        "batch_seeds_sha256": "s" * 64,
        "protocol": ev.FINAL2_PROTOCOL,
        "marker_name": ev.FINAL2_TECHNICAL_RETRY_MARKER_NAME,
        "marker_models": {
            "protocol": ev.FINAL2_PROTOCOL,
            "one_shot": True,
            "retry_protocol": ev.FINAL2_TECHNICAL_RETRY_PROTOCOL,
            "attempt": 1,
            "training_code_commit": ev.FINAL2_TECHNICAL_RETRY_TRAINING_COMMIT,
            "evaluation_code_commit": "f" * 40,
            "exception_sha256": "e" * 64,
        },
        "marker_metadata": {"no_outcome_read": True},
    }
    ev._consume_evaluation_batch_once(handle, **kwargs)
    marker = json.loads(
        (
            runs / ev.FINAL2_TECHNICAL_RETRY_MARKER_NAME / "run-registry.json"
        ).read_text(encoding="utf-8")
    )
    assert marker["status"] == "completed"
    assert marker["identity"]["models"]["retry_protocol"] == (
        ev.FINAL2_TECHNICAL_RETRY_PROTOCOL
    )
    assert marker["metadata"]["no_outcome_read"] is True
    with pytest.raises(ev.EvaluationError, match="只读一次"):
        ev._consume_evaluation_batch_once(handle, **kwargs)
    assert not (runs / ev.FINAL2_TECHNICAL_RETRY_ORIGINAL_MARKER_NAME).exists()


@pytest.mark.parametrize(
    ("fixture_key", "expected_message"),
    [
        ("marker_path", "marker sha"),
        ("failed_registry_path", "registry sha"),
        ("failed_attempt_path", "ledger attempt sha"),
    ],
)
def test_final2_retry_exception_rejects_tampered_known_failure_evidence(
    tmp_path: Path, fixture_key: str, expected_message: str
) -> None:
    fixture = _write_final2_retry_fixture(tmp_path)
    path: Path = fixture[fixture_key]
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ev.EvaluationError, match=expected_message):
        ev._final2_retry_load_exception(
            exception_path=fixture["exception_path"],
            run_root=fixture["runs"],
            ledger_root=fixture["ledger_root"],
            batch_name="neural-final-2",
            batch_seeds_sha256=fixture["batch_sha"],
            current_code_commit=fixture["eval_commit"],
        )



def test_final2_retry_commit_scope_allows_only_eval_and_test(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run(arguments, **kwargs):
        if arguments[1] == "merge-base":
            return NS(returncode=0, stdout="", stderr="")
        return NS(
            returncode=0,
            stdout="tools/sgs_neural/eval.py\ntests/test_sgs_neural_ticket08.py\n",
            stderr="",
        )

    monkeypatch.setattr(ev.subprocess, "run", fake_run)
    changed = ev._final2_retry_verify_commit_scope(
        training_code_commit="a" * 40, evaluation_code_commit="b" * 40
    )
    assert changed == {
        "tools/sgs_neural/eval.py",
        "tests/test_sgs_neural_ticket08.py",
    }

    def outside(arguments, **kwargs):
        if arguments[1] == "merge-base":
            return NS(returncode=0, stdout="", stderr="")
        return NS(returncode=0, stdout="tools/sgs_neural/ppo.py\n", stderr="")

    monkeypatch.setattr(ev.subprocess, "run", outside)
    with pytest.raises(ev.EvaluationError, match="允许范围外的文件"):
        ev._final2_retry_verify_commit_scope(
            training_code_commit="a" * 40, evaluation_code_commit="b" * 40
        )

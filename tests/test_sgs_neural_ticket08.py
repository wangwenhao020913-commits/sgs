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

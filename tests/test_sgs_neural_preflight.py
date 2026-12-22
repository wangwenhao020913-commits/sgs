"""票 08b：snapshot-on 预检路径、语义等价投影、冻结基准与 final-2 门禁（纯 Python）。

不启动预检 / 对局 / 训练；不读 ``.scratch`` 产物。合成 block-0004 测试只证明投影忽略
运行时间 / 代码 / 环境 / 路径 / snapshot 辅助哈希，同时保留训练语义。
"""

from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT / "tools", ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from sgs_neural import ppo, preflight, registry, storage  # noqa: E402


# ---------------------------------------------------------------------------
# snapshot-on 预检线
# ---------------------------------------------------------------------------


def test_preflight_lines_are_snapshot_on_single_block_forks() -> None:
    assert ppo.PPO_PREFLIGHT_LINES == {
        "ppo-1": "ppo-1-preflight",
        "ppo-2": "ppo-2-preflight",
    }
    for source_line, preflight_line in ppo.PPO_PREFLIGHT_LINES.items():
        spec = ppo.ppo_line_spec(preflight_line)
        assert spec["fork"] is True
        assert spec["snapshot_mode"] == "mixed"
        assert spec["line_rng_id"] == source_line
        assert ppo.line_start_block(preflight_line) == 4
        assert ppo.line_new_games(preflight_line, 5) == 1_000
        assert ppo.line_available_snapshot_ids(4, line=preflight_line) == ("S1",)
        assert ppo.line_block_game_specs(preflight_line, 4) == ppo.line_block_game_specs(
            source_line, 4
        )


def test_run_control_preflight_runs_each_line_once_for_one_new_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict] = []

    def fake_run(**kwargs):
        calls.append(kwargs)
        return {
            "status": "completed",
            "completed_blocks": 5,
            "run_dir": str(tmp_path / f"run-{kwargs['line']}"),
        }

    seen: list[dict] = []
    baseline_calls: list[dict] = []

    def fake_validate(**kwargs):
        seen.append(kwargs)
        source_line = kwargs["sources"][0]
        return {
            "lines": {
                source_line: {
                    "semantic_sha256": "a" * 64,
                    "preflight_line": kwargs["sources"][0],
                }
            }
        }

    monkeypatch.setattr(preflight.ppo, "run_ppo_line", fake_run)
    monkeypatch.setattr(
        preflight,
        "validate_control_baseline",
        lambda **kwargs: baseline_calls.append(kwargs),
    )
    monkeypatch.setattr(preflight, "validate_control_preflight", fake_validate)
    control_dirs = {"ppo-1": tmp_path / "control-1", "ppo-2": tmp_path / "control-2"}
    result = preflight.run_control_preflight(
        bc_run_dir=tmp_path / "bc",
        control_run_dirs=control_dirs,
        run_root=tmp_path / "runs",
        ledger_root=tmp_path / "ledger",
        planned_seconds_per_line=700.0,
        cap_seconds_per_line=770.0,
    )
    assert result["status"] == "passed"
    assert set(result["lines"]) == {"ppo-1", "ppo-2"}
    assert baseline_calls == [{"control_run_dirs": control_dirs}]
    assert [call["line"] for call in calls] == [
        "ppo-1-preflight",
        "ppo-2-preflight",
    ]
    for call, source_line in zip(calls, ("ppo-1", "ppo-2"), strict=True):
        assert call["max_blocks"] == 5
        assert call["checkpoint_evaluator"] is None
        assert call["fork_source_run_dir"] == control_dirs[source_line]
        assert call["planned_seconds"] == 700.0
        assert call["cap_seconds"] == 770.0
        assert call["run_name"] == ppo.PPO_FORK_SPECS[call["line"]]["default_run_name"]
    assert len(seen) == 2
    assert [call["sources"] for call in seen] == [("ppo-1",), ("ppo-2",)]
    assert seen[0]["preflight_run_dirs"] == {
        "ppo-1": str(tmp_path / "run-ppo-1-preflight")
    }


def test_run_control_preflight_stops_if_a_line_does_not_complete_one_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        preflight.ppo,
        "run_ppo_line",
        lambda **kwargs: {
            "status": "completed",
            "completed_blocks": 4,
            "run_dir": str(tmp_path / "run"),
        },
    )
    monkeypatch.setattr(
        preflight, "validate_control_baseline", lambda **kwargs: {}
    )
    called: list[dict] = []
    monkeypatch.setattr(
        preflight,
        "validate_control_preflight",
        lambda **kwargs: called.append(kwargs),
    )
    control_dirs = {"ppo-1": tmp_path / "c1", "ppo-2": tmp_path / "c2"}
    with pytest.raises(preflight.PreflightError):
        preflight.run_control_preflight(
            bc_run_dir=tmp_path / "bc",
            control_run_dirs=control_dirs,
            run_root=tmp_path / "runs",
            ledger_root=tmp_path / "ledger",
            planned_seconds_per_line=1.0,
            cap_seconds_per_line=2.0,
        )
    assert called == []


def test_run_control_preflight_stops_before_second_line_when_first_fails_equivalence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def fake_run(**kwargs):
        calls.append(kwargs["line"])
        return {
            "status": "completed",
            "completed_blocks": 5,
            "run_dir": str(tmp_path / kwargs["line"]),
        }

    def fail_first(**kwargs):
        raise preflight.PreflightError("first line mismatch")

    monkeypatch.setattr(preflight.ppo, "run_ppo_line", fake_run)
    monkeypatch.setattr(
        preflight, "validate_control_baseline", lambda **kwargs: {}
    )
    monkeypatch.setattr(preflight, "validate_control_preflight", fail_first)
    control_dirs = {"ppo-1": tmp_path / "c1", "ppo-2": tmp_path / "c2"}
    with pytest.raises(preflight.PreflightError, match="first line mismatch"):
        preflight.run_control_preflight(
            bc_run_dir=tmp_path / "bc",
            control_run_dirs=control_dirs,
            run_root=tmp_path / "runs",
            ledger_root=tmp_path / "ledger",
            planned_seconds_per_line=1.0,
            cap_seconds_per_line=2.0,
        )
    assert calls == ["ppo-1-preflight"]


def test_run_control_preflight_checks_baseline_before_any_games(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def fake_baseline(**kwargs):
        raise preflight.PreflightError("control baseline changed")

    def fake_run(**kwargs):
        calls.append(kwargs["line"])
        return {}

    monkeypatch.setattr(preflight, "validate_control_baseline", fake_baseline)
    monkeypatch.setattr(preflight.ppo, "run_ppo_line", fake_run)
    control_dirs = {"ppo-1": tmp_path / "c1", "ppo-2": tmp_path / "c2"}
    with pytest.raises(preflight.PreflightError, match="control baseline"):
        preflight.run_control_preflight(
            bc_run_dir=tmp_path / "bc",
            control_run_dirs=control_dirs,
            run_root=tmp_path / "runs",
            ledger_root=tmp_path / "ledger",
            planned_seconds_per_line=1.0,
            cap_seconds_per_line=2.0,
        )
    assert calls == []


# ---------------------------------------------------------------------------
# 语义投影
# ---------------------------------------------------------------------------


def _synthetic_block(
    root: Path,
    *,
    source_line: str = "ppo-1",
    manifest_line: str | None = None,
    timing_variant: str = "a",
    loss: float = 0.1,
) -> dict:
    count = preflight.PREFLIGHT_GAME_COUNT
    rows_n = 2
    if count != rows_n:  # 该 helper 固定两局；测试用 monkeypatch 把冻结常量调小。
        raise AssertionError("test must monkeypatch PREFLIGHT_GAME_COUNT to 2")
    root.mkdir(parents=True)
    block_dir = root / "block"
    block_dir.mkdir()
    checkpoint_dir = root / "checkpoint"
    checkpoint_dir.mkdir()
    weights_before = "a" * 64
    weights_after = "b" * 64
    optimizer_after = "c" * 64
    policy_version = f"{source_line}-a0004-{weights_after[:12]}"
    behavior_version = f"{source_line}-b0004-{weights_before[:12]}"
    code_commit = ("e" if timing_variant == "a" else "f") * 40
    environment = {"variant": timing_variant}
    task_id = "train/0004/00000" if timing_variant == "a" else "train/0004/00001"
    rows = []
    for index in range(rows_n):
        group = "B" if index == 0 else "C"
        metrics = {
            "learning_decisions": 1,
            "frozen_decisions": 0 if group == "B" else 2,
            "turns": 10 + index,
            "learning_candidates": 2,
            "learning_single_candidate": 1,
            "max_learning_candidates": 2,
            "teacher_learning_decisions": 0,
            "delegated_queries": 1,
            "wall_seconds": 0.1 if timing_variant == "a" else 9.9,
        }
        if group == "B":
            metrics.pop("frozen_decisions")
        else:
            metrics.update(
                {
                    "frozen_candidates": 3,
                    "frozen_single_candidate": 1,
                    "max_frozen_candidates": 2,
                }
            )
        rows.append(
            {
                "schema_version": 1,
                "line": source_line,
                "block_index": 4,
                "task_id": task_id,
                "game_index": 4000 + index,
                "seed": 1000 + index,
                "learning_seat": index,
                "frozen_seat": None if group == "B" else 0,
                "frozen_snapshot": None if group == "B" else "S1",
                "frozen_policy_version": None
                if group == "B"
                else f"{source_line}-snapshot-S1-" + "a" * 12,
                "frozen_weights_sha256": None if group == "B" else "d" * 64,
                "group": group,
                "outcome": "win" if index == 0 else "loss",
                "policy_version": behavior_version,
                "policy_weights_sha256": weights_before,
                "learning_decisions": 1,
                "frozen_decisions": 0 if group == "B" else 2,
                "queries_by_kind": {"PLAY_PHASE": 1},
                "metrics": metrics,
            }
        )
    games_path = block_dir / "games.jsonl"
    games_path.write_text(
        "".join(storage.canonical_json(row) + "\n" for row in rows), encoding="utf-8"
    )
    game_ledger = {
        "path": str(games_path),
        "count": rows_n,
        "sha256": storage.sha256_file(games_path),
    }
    decisions = [
        {
            "game_index": 4000 + index,
            "chosen_index": 0,
            "old_logprob": -0.1,
            "snapshot_sha256": ("1" if timing_variant == "a" else "2") * 64,
        }
        for index in range(rows_n)
    ]
    compact_path = block_dir / "ledger.jsonl.gz"
    with gzip.open(compact_path, "wt", encoding="utf-8") as handle:
        for decision in decisions:
            handle.write(storage.canonical_json(decision) + "\n")
    compact = {
        "path": str(compact_path),
        "count": len(decisions),
        "sha256": storage.sha256_file(compact_path),
    }
    rows_count = rows_n
    candidates = 4
    feature = {
        "state_dim": ppo.STATE_FEATURE_DIM,
        "action_dim": ppo.ACTION_FEATURE_DIM,
        "encoder_sha256": ppo.FEATURE_ENCODER_SHA,
        "schema_sha256": ppo.FEATURE_SCHEMA_SHA,
    }
    files: dict[str, dict] = {}
    shapes = {
        "states": [rows_count, ppo.STATE_FEATURE_DIM],
        "actions": [candidates, ppo.ACTION_FEATURE_DIM],
        "offsets": [rows_count + 1],
        "masks": [candidates],
        "chosen": [rows_count],
        "old_logprobs": [rows_count],
        "old_values": [rows_count],
        "rewards": [rows_count],
        "value_labels": [rows_count],
        "game_indices": [rows_count],
    }
    for name, dtype in ppo._PPO_CACHE_DTYPES.items():
        files[name] = {
            "path": f"{name}.bin",
            "dtype": dtype,
            "shape": shapes[name],
            "bytes": 1,
            "sha256": hashlib.sha256(name.encode("ascii")).hexdigest(),
        }
    cache_manifest = {
        "kind": "ppo_feature_cache",
        "schema_version": ppo.PPO_CACHE_SCHEMA_VERSION,
        "status": "complete",
        "rows": rows_count,
        "candidates": candidates,
        "feature": feature,
        "files": files,
        "binding": {
            "protocol": "ticket04-ppo-line-v1",
            "line": source_line,
            "batch": "synthetic-batch",
            "block_index": 4,
            "policy_version": behavior_version,
        },
        "source": {
            "task_count": 1 if timing_variant == "a" else 2,
            "reencoded_from_visible_snapshots": True,
            "snapshot_shards": [
                {
                    "task_id": task_id,
                    "count": rows_count,
                    "path": f"/tmp/{timing_variant}/snap-0.jsonl",
                    "bytes": 100 if timing_variant == "a" else 999,
                    "sha256": ("9" if timing_variant == "a" else "8") * 64,
                }
            ],
        },
        "snapshot_sha256s": {
            "path": "snapshot_sha256s.bin",
            "sha256": ("7" if timing_variant == "a" else "6") * 64,
            "rows": rows_count,
        },
        "code": {"commit": code_commit},
        "environment": environment,
        "storage": {"path": str(block_dir)},
        "elapsed_seconds": 1.0 if timing_variant == "a" else 9.0,
        "peak_rss_mib": 100.0 if timing_variant == "a" else 200.0,
        "built_utc": f"2026-12-22T00:00:0{timing_variant}Z",
    }
    cache_path = block_dir / "cache-manifest.json"
    cache_path.write_text(storage.canonical_json(cache_manifest), encoding="utf-8")
    update = {
        "schema_version": 1,
        "stage": "ppo_block_update",
        "line": source_line,
        "block_index": 4,
        "rows": rows_count,
        "candidates": candidates,
        "epochs": 4,
        "batch_size": 256,
        "batches": 4,
        "updates": 4,
        "aux_updates": 0,
        "aux_zero_weight_batches": 0,
        "policy_loss_mean": loss,
        "value_loss_mean": 0.4,
        "total_loss_mean": 0.2,
        "mean_ratio": 1.0,
        "clipped_fraction_mean": 0.0,
        "grad_norm_max": 1.0,
        "elapsed_seconds": 1.0 if timing_variant == "a" else 9.0,
        "peak_rss_mib": 100.0 if timing_variant == "a" else 200.0,
    }
    report = {
        "line": source_line,
        "block_index": 4,
        "completed_blocks": 5,
        "games": rows_count,
        "rows": rows_count,
        "candidates": candidates,
        "weights_before": weights_before,
        "weights_after": weights_after,
        "behavior_policy_version": behavior_version,
        "policy_version": policy_version,
        "game_groups": {"B": 1, "C": 1},
        "game_validation_strict": True,
        "snapshot_id": None,
        "update": update,
        "cache_manifest_copy_sha256": storage.sha256_file(cache_path),
        "cache_manifest_sha256": storage.sha256_file(cache_path),
        "game_ledger": game_ledger,
        "compact_ledger": compact,
        "block_digest_sha256": ("5" if timing_variant == "a" else "4") * 64,
    }
    report_path = block_dir / "block-report.json"
    report_path.write_text(storage.canonical_json(report), encoding="utf-8")
    checkpoint = {
        "kind": "ppo_checkpoint",
        "schema_version": 1,
        "weights_sha256": weights_after,
        "optimizer_sha256": optimizer_after,
        "optimizer_step": 2576,
        "optimizer_config_sha256": "1" * 64,
        "feature_encoder_sha": ppo.FEATURE_ENCODER_SHA,
        "feature_schema_sha": ppo.FEATURE_SCHEMA_SHA,
        "model_parameter_count": 1000,
        "code_commit": code_commit,
        "environment": environment,
        "saved_utc": f"2026-12-22T00:00:0{timing_variant}Z",
        "model_manifest_sha256": ("3" if timing_variant == "a" else "2") * 64,
        "binding": {
            "protocol": "ticket04-ppo-line-v1",
            "line": source_line,
            "batch_seeds_sha256": "f" * 64,
            "completed_blocks": 5,
            "completed_blocks_digest": ("1" if timing_variant == "a" else "2") * 64,
            "policy_version": policy_version,
            "weights_sha256": weights_after,
            "optimizer_sha256": optimizer_after,
            "block_boundary": True,
        },
    }
    (checkpoint_dir / "checkpoint.json").write_text(
        storage.canonical_json(checkpoint), encoding="utf-8"
    )
    manifest = {
        "kind": "ppo_line_manifest",
        "line": manifest_line or source_line,
        "batch": "synthetic-batch",
        "batch_seeds_sha256": "f" * 64,
        "code_commit": code_commit,
        "environment_sha256": ("e" if timing_variant == "a" else "f") * 64,
        "block_digests": ["d" * 64, "e" * 64, "f" * 64, "1" * 64, "2" * 64],
        "checkpoints": {
            "4": {
                "dir": str(checkpoint_dir),
                "block_dir": str(block_dir),
                "weights_sha256": weights_after,
                "optimizer_sha256": optimizer_after,
                "policy_version": policy_version,
            }
        },
    }
    return {"manifest": manifest, "block_dir": block_dir}


def test_semantic_projection_ignores_timings_paths_code_and_snapshot_hashes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(preflight, "PREFLIGHT_GAME_COUNT", 2)
    first = _synthetic_block(tmp_path / "first", timing_variant="a")
    second = _synthetic_block(tmp_path / "second", timing_variant="b")
    left = preflight.semantic_block_projection(
        first["manifest"], source_line="ppo-1"
    )
    right = preflight.semantic_block_projection(
        second["manifest"], source_line="ppo-1"
    )
    assert left == right
    assert left["semantic_sha256"] == right["semantic_sha256"]


def test_semantic_projection_changes_when_training_semantics_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(preflight, "PREFLIGHT_GAME_COUNT", 2)
    base = _synthetic_block(tmp_path / "base", loss=0.1)
    changed = _synthetic_block(tmp_path / "changed", loss=0.2)
    left = preflight.semantic_block_projection(base["manifest"], source_line="ppo-1")
    right = preflight.semantic_block_projection(changed["manifest"], source_line="ppo-1")
    assert left["block_report_sha256"] != right["block_report_sha256"]
    assert left["semantic_sha256"] != right["semantic_sha256"]


def test_frozen_baseline_is_consistent_and_pins_control_block_0004() -> None:
    assert set(preflight.FROZEN_BLOCK_0004_BASELINE) == {"ppo-1", "ppo-2"}
    assert preflight.FROZEN_BLOCK_0004_BASELINE["ppo-1"]["weights_after"] == (
        "885c3fd2a62b1d69177405e401c8f8883df12970e324e3d51fe442776983d24e"
    )
    assert preflight.FROZEN_BLOCK_0004_BASELINE["ppo-2"]["optimizer_step"] == 2532
    for source_line, baseline in preflight.FROZEN_BLOCK_0004_BASELINE.items():
        assert baseline["line"] == source_line
        assert baseline["block_index"] == 4
        assert baseline["completed_blocks"] == 5
        assert baseline["protocol"] == preflight.SEMANTIC_BLOCK_PROTOCOL
        assert sum(baseline["outcome_counts"].values()) == 1_000
        assert sum(baseline["game_groups"].values()) == 1_000
        assert preflight.semantic_block_digest(baseline) == baseline["semantic_sha256"]


# ---------------------------------------------------------------------------
# 等价校验 / final-2 门禁接线
# ---------------------------------------------------------------------------


def _write_line_manifest(root: Path, payload: dict) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / "line-manifest.json"
    path.write_text(storage.canonical_json(payload), encoding="utf-8")
    return path


def _write_gate_inputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    preflight_loss: float = 0.1,
) -> tuple[dict[str, Path], dict[str, Path], dict[str, dict]]:
    monkeypatch.setattr(preflight, "PREFLIGHT_GAME_COUNT", 2)
    monkeypatch.setattr(preflight.ppo, "_validate_fork_manifest_prefix", lambda *a, **k: {})
    monkeypatch.setattr(
        preflight.ppo, "_verify_line_completed_artifacts", lambda *a, **k: None
    )
    controls: dict[str, Path] = {}
    preflights: dict[str, Path] = {}
    baseline: dict[str, dict] = {}
    for source_line in preflight.SOURCE_LINES:
        control_root = tmp_path / f"control-{source_line}"
        control_block = _synthetic_block(
            control_root, source_line=source_line, timing_variant="a", loss=0.1
        )
        control_path = _write_line_manifest(control_root, control_block["manifest"])
        control_sha = storage.sha256_file(control_path)
        baseline[source_line] = preflight.semantic_block_projection(
            control_block["manifest"], source_line=source_line
        )
        preflight_line = ppo.PPO_PREFLIGHT_LINES[source_line]
        preflight_root = tmp_path / f"preflight-{source_line}"
        preflight_block = _synthetic_block(
            preflight_root,
            source_line=source_line,
            manifest_line=preflight_line,
            timing_variant="b",
            loss=preflight_loss,
        )
        preflight_manifest = dict(preflight_block["manifest"])
        preflight_manifest.update(
            {
                "snapshot_mode": "mixed",
                "status": "completed",
                "completed_blocks": 5,
                "block_in_progress": None,
                "pending_dev_checkpoint": None,
                "code_commit": "c" * 40,
                "environment_sha256": "e" * 64,
                "fork": {
                    "source_line": source_line,
                    "source_manifest_sha256": control_sha,
                },
            }
        )
        _write_line_manifest(preflight_root, preflight_manifest)
        (preflight_root / "run-registry.json").write_text(
            storage.canonical_json(
                {
                    "protocol": registry.TICKET08_FORK_REGISTRY_PROTOCOL,
                    "status": "completed",
                    "identity": {
                        "stage": "train",
                        "code_commit": "c" * 40,
                        "environment_sha256": "e" * 64,
                        "batch_name": "synthetic-batch",
                        "batch_seeds_sha256": "f" * 64,
                        "models": {
                            "line": preflight_line,
                            "fork_snapshot_mode": "mixed",
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        controls[source_line] = control_root
        preflights[source_line] = preflight_root
    monkeypatch.setattr(preflight, "FROZEN_BLOCK_0004_BASELINE", baseline)
    return controls, preflights, baseline


def test_validate_control_preflight_runs_real_projection_and_frozen_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controls, preflights, baseline = _write_gate_inputs(tmp_path, monkeypatch)
    report = preflight.validate_control_preflight(
        control_run_dirs=controls, preflight_run_dirs=preflights
    )
    assert report["status"] == "passed"
    assert report["protocol"] == preflight.CONTROL_EQUIVALENCE_PROTOCOL
    assert set(report["lines"]) == set(preflight.SOURCE_LINES)
    assert report["snapshot_mode"] == "mixed"
    for source_line in preflight.SOURCE_LINES:
        line_report = report["lines"][source_line]
        assert line_report["semantic_sha256"] == baseline[source_line]["semantic_sha256"]
        chain = line_report["block_digest_chain"]
        assert chain["prefix_block_digests"] == baseline[source_line][
            "prefix_block_digests"
        ]
        assert chain["block_0004_semantic_digest"] == baseline[source_line][
            "semantic_sha256"
        ]
        assert chain["normalized_chain"] == [
            *baseline[source_line]["prefix_block_digests"],
            baseline[source_line]["semantic_sha256"],
        ]
        assert chain["legacy_block_digest_cross_run_comparable"] is False


def test_validate_control_preflight_rejects_semantic_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controls, preflights, _baseline = _write_gate_inputs(
        tmp_path, monkeypatch, preflight_loss=0.2
    )
    with pytest.raises(preflight.PreflightError, match="预检 block-0004"):
        preflight.validate_control_preflight(
            control_run_dirs=controls, preflight_run_dirs=preflights
        )


def test_validate_control_preflight_binds_expected_code_and_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controls, preflights, _baseline = _write_gate_inputs(tmp_path, monkeypatch)
    expected_env = {line: "e" * 64 for line in preflight.SOURCE_LINES}
    preflight.validate_control_preflight(
        control_run_dirs=controls,
        preflight_run_dirs=preflights,
        expected_code_commit="c" * 40,
        expected_environment_sha256=expected_env,
    )
    with pytest.raises(preflight.PreflightError, match="代码 commit"):
        preflight.validate_control_preflight(
            control_run_dirs=controls,
            preflight_run_dirs=preflights,
            expected_code_commit="d" * 40,
            expected_environment_sha256=expected_env,
        )
    with pytest.raises(preflight.PreflightError, match="环境摘要"):
        preflight.validate_control_preflight(
            control_run_dirs=controls,
            preflight_run_dirs=preflights,
            expected_code_commit="c" * 40,
            expected_environment_sha256={
                line: "0" * 64 for line in preflight.SOURCE_LINES
            },
        )


def test_validate_control_preflight_rejects_wrong_registry_protocol(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controls, preflights, _baseline = _write_gate_inputs(tmp_path, monkeypatch)
    path = preflights["ppo-1"] / "run-registry.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["protocol"] = "ticket04"
    path.write_text(storage.canonical_json(payload), encoding="utf-8")
    with pytest.raises(preflight.PreflightError, match="登记协议"):
        preflight.validate_control_preflight(
            control_run_dirs=controls, preflight_run_dirs=preflights
        )


def test_validate_control_preflight_rejects_rebound_source_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controls, preflights, _baseline = _write_gate_inputs(tmp_path, monkeypatch)
    path = preflights["ppo-1"] / "line-manifest.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["fork"]["source_manifest_sha256"] = "0" * 64
    path.write_text(storage.canonical_json(payload), encoding="utf-8")
    with pytest.raises(preflight.PreflightError, match="来源 manifest"):
        preflight.validate_control_preflight(
            control_run_dirs=controls, preflight_run_dirs=preflights
        )


def test_projection_schema_matches_frozen_baseline_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(preflight, "PREFLIGHT_GAME_COUNT", 2)
    block = _synthetic_block(tmp_path / "block")
    projection = preflight.semantic_block_projection(
        block["manifest"], source_line="ppo-1"
    )
    assert set(projection) == set(preflight.FROZEN_BLOCK_0004_BASELINE["ppo-1"])


def test_preflight_line_registration_caps_training_at_one_new_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert ppo.line_block_limit("ppo-1-preflight") == 5
    assert ppo.line_block_limit("ppo-1") == 24
    captured: dict = {}

    def fake_locked(**kwargs):
        captured.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr(ppo, "_run_ppo_line_locked", fake_locked)
    runs = tmp_path / "runs"
    runs.mkdir()
    result = ppo.run_ppo_line(
        line="ppo-1-preflight",
        bc_run_dir=tmp_path / "bc",
        run_root=runs,
    )
    assert result == {"ok": True}
    assert captured["max_blocks"] == 5
    with pytest.raises(ppo.PPOError, match="max_blocks"):
        ppo.run_ppo_line(
            line="ppo-1-preflight",
            bc_run_dir=tmp_path / "bc",
            run_root=runs,
            max_blocks=24,
        )


def test_semantic_block_digest_excludes_legacy_prefix_chain() -> None:
    baseline = preflight.FROZEN_BLOCK_0004_BASELINE["ppo-1"]
    changed = dict(baseline)
    changed["prefix_block_digests"] = ["0" * 64] * 4
    assert preflight.semantic_block_digest(changed) == baseline["semantic_sha256"]
    assert preflight.semantic_block_digest(baseline) == baseline["semantic_sha256"]


def test_fork_source_verification_manifest_carries_bc_weights_for_block_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """回归：08b 实际预检在 block 0 校验时因 verification manifest 漏 bc 权重失败。"""
    spec = ppo.PPO_FORK_SPECS["ppo-1-nosnap"]
    batch = ppo.line_seed_batch("ppo-1")
    source_manifest = {
        "line": "ppo-1",
        "batch": "neural-ppo-1",
        "batch_seeds_sha256": batch.sha256,
        "bc_weights_sha256": "b" * 64,
        "dev_results": {"4": {}},
    }
    prefix_plan = {
        "block_digests": ["d" * 64, "e" * 64, "f" * 64, "1" * 64],
        "checkpoints": {"3": {"dir": str(tmp_path), "policy_version": spec["source_policy_version"]}},
        "snapshots": {},
        "dev_history": [],
    }
    captured: dict = {}

    def fake_verify(manifest, **kwargs):
        captured["manifest"] = manifest
        captured["kwargs"] = kwargs

    loaded = {
        "model": type("M", (), {"weights_sha256": lambda self: spec["source_weights_sha256"]})(),
        "optimizer": type("O", (), {"state": type("S", (), {"step": spec["source_optimizer_step"]})()})(),
        "checkpoint": {"optimizer_sha256": spec["source_optimizer_sha256"]},
        "optimizer_manifest": {"step": spec["source_optimizer_step"]},
    }
    monkeypatch.setattr(ppo, "_verify_line_completed_artifacts", fake_verify)
    monkeypatch.setattr(ppo, "load_ppo_checkpoint", lambda *a, **k: loaded)
    monkeypatch.setattr(
        ppo, "optimizer_state_sha256", lambda optimizer: spec["source_optimizer_sha256"]
    )
    ppo._load_fork_source_state(
        line="ppo-1-nosnap",
        source_run_dir=tmp_path,
        source_manifest=source_manifest,
        prefix_plan=prefix_plan,
    )
    assert captured["manifest"]["bc_weights_sha256"] == "b" * 64
    assert captured["kwargs"]["line"] == "ppo-1"
    assert captured["kwargs"]["completed_blocks"] == 4


def test_run_control_preflight_uses_explicit_retry_run_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict] = []
    monkeypatch.setattr(
        preflight, "validate_control_baseline", lambda **kwargs: {}
    )

    def fake_run(**kwargs):
        calls.append(kwargs)
        return {
            "status": "completed",
            "completed_blocks": 5,
            "run_dir": str(tmp_path / kwargs["run_name"]),
        }

    def fake_validate(**kwargs):
        source_line = kwargs["sources"][0]
        return {"lines": {source_line: {"semantic_sha256": "a" * 64}}}

    monkeypatch.setattr(preflight.ppo, "run_ppo_line", fake_run)
    monkeypatch.setattr(preflight, "validate_control_preflight", fake_validate)
    run_names = {
        "ppo-1": "neural-ppo-1-preflight-attempt-0002",
        "ppo-2": "neural-ppo-2-preflight-attempt-0002",
    }
    control_dirs = {"ppo-1": tmp_path / "c1", "ppo-2": tmp_path / "c2"}
    preflight.run_control_preflight(
        bc_run_dir=tmp_path / "bc",
        control_run_dirs=control_dirs,
        run_root=tmp_path / "runs",
        ledger_root=tmp_path / "ledger",
        planned_seconds_per_line=1.0,
        cap_seconds_per_line=2.0,
        run_names=run_names,
    )
    assert [call["run_name"] for call in calls] == [
        run_names["ppo-1"],
        run_names["ppo-2"],
    ]

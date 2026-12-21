"""ai-neural-pilot 票 04：PPO 轨迹、对手混合、短测调度与块边界（纯 Python）。

门禁测试不 import numpy/torch，不读 ``.scratch`` 产物；特征数值由训练 venv 的受控脚本另行
验证。这里用真实白板引擎 + 纯 Python 假模型跑对局，验证“只采学习座位 PLAY_PHASE”“冻结
座位不进轨迹”“终局才给奖励”等公开边界，以及对手混合 / 辅助模仿的冻结调度。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
import sys

for entry in (ROOT / "tools", ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from ai_eval.versions import load_version  # noqa: E402
from sgs_neural import bc, eval as neural_eval, ppo, stats  # noqa: E402
from sgs_neural.collect import whiteboard_facts as _whiteboard_facts  # noqa: E402
from sgs_neural.seeds import (  # noqa: E402
    short_early_cohort,
    short_remaining_seeds,
)

try:  # 只让真实对局测试跑在有引擎实现的解释器里
    _TEACHER = load_version("ai-v16", repo_root=ROOT)
except Exception:  # pragma: no cover - 导入期环境异常
    _TEACHER = None

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


class _ZeroModel:
    """纯 Python 假模型：所有合法候选 0 logit，价值 0.5（只测路径，不测数值）。"""

    def score(self, state, actions, mask):
        return [0.0 for _ in actions], 0.5


class _BoomModel:
    def score(self, state, actions, mask):
        raise RuntimeError("model boom")


def _teacher():
    if _TEACHER is None:  # pragma: no cover
        pytest.skip("ai-v16 教师版本不可加载")
    return _TEACHER


# ---------------------------------------------------------------------------
# 调度 / 训练目标
# ---------------------------------------------------------------------------


def test_training_targets_map_win_loss_draw_and_reject_error() -> None:
    assert ppo.training_targets("win") == (1.0, 1.0)
    assert ppo.training_targets("loss") == (-1.0, 0.0)
    assert ppo.training_targets("draw") == (0.0, 0.5)
    for bad in ("error", "timeout", "unfinished", "", None):
        with pytest.raises(ppo.PPOError, match="终局标签非法"):
            ppo.training_targets(bad)  # type: ignore[arg-type]


def test_advantage_uses_old_value_without_gae_or_normalization() -> None:
    assert ppo.advantages([1.0, -1.0, 0.0], [0.5, 0.0, 0.5]) == (1.0, 0.0, 0.0)
    assert ppo.advantages([1.0], [1.0]) == (0.0,)
    with pytest.raises(ppo.PPOError):
        ppo.advantages([1.0], [0.5, 0.5])
    with pytest.raises(ppo.PPOError):
        ppo.advantages([1.0], [1.5])


def test_short_remaining_group_plan_is_448_a_b_c_with_no_early_overlap() -> None:
    plan = ppo.short_test_group_plan()
    assert len(plan) == 448
    counts = {group: sum(1 for item in plan if item["group"] == group) for group in "ABC"}
    assert counts == {"A": 168, "B": 168, "C": 112}
    seeds = [item["seed"] for item in plan]
    assert tuple(seeds) == short_remaining_seeds()
    early = {seed for group in short_early_cohort().values() for seed in group}
    assert not (set(seeds) & early)
    assert [item["game_index"] for item in plan] == list(range(448))
    assert all(item["learning_seat"] == item["game_index"] % 3 for item in plan)


def test_ppo_epoch_order_is_deterministic_and_block_scoped() -> None:
    first = ppo.ppo_epoch_order(100, line="ppo-1", block_index=0, epoch=0)
    assert first == ppo.ppo_epoch_order(100, line="ppo-1", block_index=0, epoch=0)
    assert first != ppo.ppo_epoch_order(100, line="ppo-1", block_index=0, epoch=1)
    assert first != ppo.ppo_epoch_order(100, line="ppo-1", block_index=1, epoch=0)
    assert sorted(first) == list(range(100))


def test_update_count_and_aux_schedule_is_split_over_four_blocks() -> None:
    assert ppo.ppo_update_count(1_000) == 4 * 4
    assert ppo.ppo_update_count(1_025) == 4 * 5
    schedule = bc.build_aux_schedule(326_446)
    assert schedule["batch_count"] == 1_276
    assert ppo.aux_block_range(schedule["batch_count"], 0) == (0, 319)
    assert ppo.aux_block_range(schedule["batch_count"], 1) == (319, 638)
    assert ppo.aux_block_range(schedule["batch_count"], 2) == (638, 957)
    assert ppo.aux_block_range(schedule["batch_count"], 3) == (957, 1_276)
    assert ppo.aux_block_range(schedule["batch_count"], 4) == (0, 0)
    pairs = ppo.aux_pairs_for_block(schedule, block_index=0, total_steps=512)
    assert len(pairs) == 319
    assert all(0 <= step < 512 for step in pairs)
    ordered = [pairs[step] for step in sorted(pairs)]
    assert [index for index, _weight in ordered] == list(range(319))
    assert [weight for _index, weight in ordered] == schedule["weights"][:319]
    assert ppo.aux_pairs_for_block(schedule, block_index=4, total_steps=512) == {}
    with pytest.raises(ppo.PPOError, match="超过本块 PPO 步数"):
        ppo.aux_pairs_for_block(schedule, block_index=0, total_steps=100)
    assert ppo.aux_probe_batches(schedule, 3) == (
        (0, schedule["weights"][0]),
        (1, schedule["weights"][1]),
        (2, schedule["weights"][2]),
    )


# ---------------------------------------------------------------------------
# 对手混合 / 随机流
# ---------------------------------------------------------------------------


def test_opponent_mix_schedule_boundaries_follow_frozen_table() -> None:
    expected = {
        0: (0, 8, 0),
        3_999: (0, 8, 0),
        4_000: (2, 8, 1),
        7_999: (2, 8, 1),
        8_000: (3, 8, 2),
        11_999: (3, 8, 2),
        12_000: (4, 8, 3),
        15_999: (4, 8, 3),
        16_000: (4, 8, 4),
        19_999: (4, 8, 4),
        20_000: (4, 8, 5),
        23_999: (4, 8, 5),
    }
    for game_index, (numerator, denominator, pool_size) in expected.items():
        schedule = ppo.opponent_mix_schedule(game_index)
        assert schedule["p_numerator"] == numerator
        assert schedule["p_denominator"] == denominator
        assert schedule["pool_size"] == pool_size
    for bad in (-1, 24_000, 1_000_000):
        with pytest.raises(ppo.PPOError):
            ppo.opponent_mix_schedule(bad)


def test_opponent_selection_is_reproducible_and_keeps_one_v16() -> None:
    first = ppo.select_opponent(
        12345,
        learning_seat=0,
        p_numerator=8,
        p_denominator=8,
        available_snapshots=("S1", "S2", "S3"),
    )
    second = ppo.select_opponent(
        12345,
        learning_seat=0,
        p_numerator=8,
        p_denominator=8,
        available_snapshots=("S1", "S2", "S3"),
    )
    assert first == second
    assert first["replace"] is True
    assert first["seat"] in {1, 2}
    assert first["snapshot"] in {"S1", "S2", "S3"}
    seats = set()
    snapshots = set()
    for seed in range(64):
        result = ppo.select_opponent(
            seed,
            learning_seat=2,
            p_numerator=8,
            p_denominator=8,
            available_snapshots=("S1", "S2", "S3"),
        )
        assert result["replace"] is True
        assert result["seat"] in {0, 1}
        seats.add(result["seat"])
        snapshots.add(result["snapshot"])
    assert seats == {0, 1}
    assert len(snapshots) > 1


def test_opponent_mix_never_replaces_when_p_is_zero_and_requires_pool() -> None:
    zero = ppo.opponent_assignment(
        7, 3_999, learning_seat=1, available_snapshots=("S1", "S2")
    )
    assert zero["replace"] is False
    assert zero["seat"] is None
    with pytest.raises(ppo.PPOError, match="需要 1 个快照"):
        ppo.opponent_assignment(7, 4_000, learning_seat=1, available_snapshots=())
    with pytest.raises(ppo.PPOError, match="快照池为空"):
        ppo.select_opponent(
            7,
            learning_seat=1,
            p_numerator=1,
            p_denominator=1,
            available_snapshots=(),
        )


def test_policy_stream_is_reproducible_and_isolated_from_opponent_stream() -> None:
    first = [ppo.policy_sample_rng(999).random() for _ in range(5)]
    assert first == [ppo.policy_sample_rng(999).random() for _ in range(5)]
    assert first != [ppo.policy_sample_rng(1000).random() for _ in range(5)]

    before = ppo.opponent_assignment(
        999, 4_000, learning_seat=0, available_snapshots=("S1",)
    )
    rng = ppo.policy_sample_rng(999)
    for _ in range(17):
        rng.random()
    after = ppo.opponent_assignment(
        999, 4_000, learning_seat=0, available_snapshots=("S1",)
    )
    assert before == after


# ---------------------------------------------------------------------------
# 分片写出 / 丢弃
# ---------------------------------------------------------------------------


def test_snapshot_shard_writer_writes_canonical_lines_atomically(tmp_path: Path) -> None:
    writer = ppo.SnapshotShardWriter(tmp_path / "snapshots" / "task-0.jsonl")
    one = writer.write_text('{"a":1}')
    two = writer.write_text('{"a":2}')
    assert one["index"] == 0 and two["index"] == 1
    result = writer.finalize()
    assert result["count"] == 2
    lines = (tmp_path / "snapshots" / "task-0.jsonl").read_text(encoding="utf-8").splitlines()
    assert lines == ['{"a":1}', '{"a":2}']
    assert len(result["sha256"]) == 64
    assert result["bytes"] == sum(len(line.encode("utf-8")) + 1 for line in lines)
    with pytest.raises(ppo.PPOError):
        writer.write_text("x")


def test_abort_removes_temp_snapshot_file(tmp_path: Path) -> None:
    writer = ppo.SnapshotShardWriter(tmp_path / "task.jsonl")
    writer.write_text("x")
    writer.abort()
    assert not (tmp_path / "task.jsonl").exists()
    assert not list(tmp_path.glob("*.tmp*"))


# ---------------------------------------------------------------------------
# 真实引擎对局：轨迹只采学习座位 PLAY_PHASE
# ---------------------------------------------------------------------------


def test_ppo_game_records_only_learning_seat_play_phase_and_final_reward() -> None:
    result = ppo.run_ppo_game(
        seed=0,
        game_index=0,
        learning_seat=1,
        model=_ZeroModel(),
        teacher_version=_teacher(),
        code_commit="test",
        environment={"mode": "test"},
    )
    assert result["status"] == "complete"
    assert result["outcome"] in {"win", "loss", "draw"}
    decisions = result["decisions"]
    assert decisions
    assert all(item["actor"] == 1 for item in decisions)
    assert all(item["query_kind"] == "PLAY_PHASE" for item in decisions)
    assert all(item["game_seed"] == 0 for item in decisions)
    reward, value_label = ppo.training_targets(result["outcome"])
    assert all(item["reward"] == reward for item in decisions)
    assert all(item["value_label"] == value_label for item in decisions)
    assert all(0.0 <= item["old_value"] <= 1.0 for item in decisions)
    assert all(item["policy_sample_stream"] == ppo.POLICY_SAMPLE_STREAM_TEXT for item in decisions)
    assert result["metrics"]["learning_decisions"] == len(decisions)
    assert result["metrics"]["delegated_queries"] > 0
    assert result["metrics"]["teacher_learning_decisions"] == 0
    assert result["metrics"]["frozen_decisions"] == 0


def test_teacher_only_measures_snapshots_but_records_no_ppo_decisions(tmp_path: Path) -> None:
    writer = ppo.SnapshotShardWriter(tmp_path / "teacher.jsonl")
    result = ppo.run_ppo_game(
        seed=0,
        game_index=0,
        learning_seat=1,
        teacher_only=True,
        teacher_version=_teacher(),
        snapshot_sink=writer,
        code_commit="test",
        environment={"mode": "short-test"},
    )
    info = writer.finalize()
    assert result["decisions"] == []
    assert result["metrics"]["teacher_learning_decisions"] > 0
    assert result["metrics"]["learning_decisions"] == 0
    assert info["count"] == result["metrics"]["teacher_learning_decisions"]
    assert result["metrics"]["teacher_learning_snapshot_bytes_sum"] > 0
    assert result["metrics"]["teacher_learning_encode_seconds"] >= 0.0


def test_frozen_snapshot_seat_acts_but_never_enters_learning_trajectory() -> None:
    result = ppo.run_ppo_game(
        seed=0,
        game_index=0,
        learning_seat=1,
        model=_ZeroModel(),
        frozen_model=_ZeroModel(),
        frozen_seat=0,
        frozen_policy_version="snapshot-S1",
        frozen_weights_sha256="a" * 64,
        teacher_version=_teacher(),
        code_commit="test",
        environment={"mode": "test"},
    )
    assert result["frozen_seat"] == 0
    assert all(item["actor"] == 1 for item in result["decisions"])
    assert result["metrics"]["frozen_decisions"] > 0
    assert result["metrics"]["learning_decisions"] == len(result["decisions"])


def test_model_error_propagates_and_is_not_turned_into_draw() -> None:
    with pytest.raises(RuntimeError, match="model boom"):
        ppo.run_ppo_game(
            seed=0,
            game_index=0,
            learning_seat=1,
            model=_BoomModel(),
            teacher_version=_teacher(),
            code_commit="test",
            environment={"mode": "test"},
        )


def test_ppo_game_guard_rejects_bad_seat_or_missing_model() -> None:
    with pytest.raises(ppo.PPOError):
        ppo.run_ppo_game(
            seed=0,
            game_index=0,
            learning_seat=1,
            model=None,
            teacher_version=_teacher(),
        )
    with pytest.raises(ppo.PPOError):
        ppo.run_ppo_game(
            seed=0,
            game_index=0,
            learning_seat=1,
            model=_ZeroModel(),
            frozen_model=_ZeroModel(),
            frozen_seat=1,
            teacher_version=_teacher(),
        )
    with pytest.raises(ppo.PPOError):
        ppo.run_ppo_game(
            seed=0,
            game_index=0,
            learning_seat=1,
            teacher_only=True,
            model=_ZeroModel(),
            teacher_version=_teacher(),
        )


# ---------------------------------------------------------------------------
# 块边界：完整快照丢掉，压缩账本保留（由后续块级函数实现；这里锁公开行为）
# ---------------------------------------------------------------------------


def test_discard_block_artifacts_removes_full_trajectory_but_keeps_ledger(tmp_path: Path) -> None:
    block = tmp_path / "block-0000"
    (block / "snapshots").mkdir(parents=True)
    (block / "cache").mkdir()
    (block / "snapshots" / "task-0.jsonl").write_text("x\n", encoding="utf-8")
    (block / "cache" / "states.f32").write_bytes(b"cache")
    (block / "compact-ledger.jsonl.gz").write_bytes(b"ledger")
    result = ppo.discard_block_artifacts(block)
    assert result["removed"] == ["snapshots", "cache"]
    assert not (block / "snapshots").exists()
    assert not (block / "cache").exists()
    assert (block / "compact-ledger.jsonl.gz").read_bytes() == b"ledger"
    assert result["kept"] == ["compact-ledger.jsonl.gz"]


def test_compact_ledger_is_gzip_jsonl_and_binds_count_and_sha(tmp_path: Path) -> None:
    import gzip

    path = tmp_path / "ledger.jsonl.gz"
    decisions = [
        {"game_seed": 1, "candidate_keys": ["a", "b"], "chosen_key": "b"},
        {"game_seed": 2, "candidate_keys": ["c"], "chosen_key": "c"},
    ]
    info = ppo.write_compact_ledger(path, decisions, binding={"line": "ppo-1"})
    assert info["count"] == 2
    assert info["binding"] == {"line": "ppo-1"}
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        lines = [json.loads(line) for line in handle]
    assert lines == decisions


def test_early_stop_threshold_is_positive_and_tracker_accepts_it() -> None:
    threshold = ppo.early_stop_threshold_pp()
    assert threshold == 5.0
    assert threshold > 0.0
    tracker = stats.CheckpointTracker(threshold)
    decision = tracker.record(4, -1.0)
    assert decision["stop"] is False


def test_line_snapshot_prefix_follows_4000_block_boundaries() -> None:
    expected = {
        0: (),
        3: (),
        4: ("S1",),
        7: ("S1",),
        8: ("S1", "S2"),
        11: ("S1", "S2"),
        12: ("S1", "S2", "S3"),
        16: ("S1", "S2", "S3", "S4"),
        20: ("S1", "S2", "S3", "S4", "S5"),
        23: ("S1", "S2", "S3", "S4", "S5"),
    }
    for block_index, snapshot_ids in expected.items():
        assert ppo.line_available_snapshot_ids(block_index) == snapshot_ids
    with pytest.raises(ppo.PPOError):
        ppo.line_available_snapshot_ids(24)


def test_line_block_specs_have_1000_games_seat_rotation_and_own_snapshots() -> None:
    batch = ppo.line_seed_batch("ppo-1")
    assert len(batch.seeds) == 24_000
    first = ppo.line_block_game_specs("ppo-1", 0, batch=batch)
    assert len(first) == 1_000
    assert [game["learning_seat"] for game in first[:6]] == [0, 1, 2, 0, 1, 2]
    assert all("frozen_snapshot" not in game for game in first)
    fifth = ppo.line_block_game_specs("ppo-1", 4, batch=batch)
    assert len(fifth) == 1_000
    assert all(
        game.get("frozen_snapshot") in (None, "S1") for game in fifth
    )
    assert any(game.get("frozen_snapshot") == "S1" for game in fifth)
    eighth = ppo.line_block_game_specs("ppo-1", 8, batch=batch)
    assert {game.get("frozen_snapshot") for game in eighth if game.get("frozen_snapshot")} <= {
        "S1",
        "S2",
    }


def test_line_block_tasks_use_only_the_line_snapshots(tmp_path: Path) -> None:
    tasks = ppo.build_ppo_line_block_tasks(
        line="ppo-2",
        block_index=4,
        model_spec={"dir": "/tmp/model", "sha256": "b" * 64},
        policy_version="ppo-2-b0004",
        snapshot_specs={
            "S1": {
                "dir": "/tmp/s1/model",
                "sha256": "1" * 64,
                "policy_version": "snapshot-S1",
            }
        },
        block_dir=tmp_path / "block",
        stop_file=tmp_path / "stop",
        environment={"mode": "test"},
        code_commit="abc",
        shard_games=100,
    )
    assert len(tasks) == 10
    assert all(task["group"] == "train" for task in tasks)
    assert all(task["frozen_models"].keys() == {"S1"} for task in tasks)
    assert sum(len(task["games"]) for task in tasks) == 1_000
    with pytest.raises(ppo.PPOError, match="缺少本线快照"):
        ppo.build_ppo_line_block_tasks(
            line="ppo-2",
            block_index=4,
            model_spec={"dir": "/tmp/model", "sha256": "b" * 64},
            policy_version="ppo-2-b0004",
            snapshot_specs={},
            block_dir=tmp_path / "bad-block",
            stop_file=tmp_path / "stop",
            environment={"mode": "test"},
            code_commit="abc",
            shard_games=100,
        )


def test_ticket03_precondition_rejects_triggered_guardrail_or_failed_quality(tmp_path: Path) -> None:
    run = tmp_path / "bc-run"
    (run / "reference").mkdir(parents=True)
    (run / "quality").mkdir()
    model = tmp_path / "model"
    model.mkdir()
    (model / "manifest.json").write_text(
        json.dumps({"weights_sha256": "b" * 64}), encoding="utf-8"
    )
    base_reference = {
        "kind": "bc_reference",
        "status": "complete",
        "guardrail": {"triggered": False, "status": "not_triggered"},
        "models": {
            "bc": {"dir": str(model), "sha256": "b" * 64},
            "bc_plus": {"dir": str(model), "sha256": "b" * 64},
        },
    }
    (run / "reference" / "results.json").write_text(
        json.dumps(base_reference), encoding="utf-8"
    )
    (run / "quality" / "metrics.json").write_text(
        json.dumps({"quality_passed": True}), encoding="utf-8"
    )
    loaded = ppo.load_ticket03_models(run)
    assert loaded["quality_passed"] is True

    triggered = json.loads(json.dumps(base_reference))
    triggered["guardrail"] = {"triggered": True, "status": "guardrail_triggered"}
    (run / "reference" / "results.json").write_text(
        json.dumps(triggered), encoding="utf-8"
    )
    with pytest.raises(ppo.PPOError, match="guardrail"):
        ppo.load_ticket03_models(run)

    weak = json.loads(json.dumps(base_reference))
    weak["guardrail"] = {"triggered": False, "status": "control_weak"}
    (run / "reference" / "results.json").write_text(
        json.dumps(weak), encoding="utf-8"
    )
    with pytest.raises(ppo.PPOError, match="控制偏弱"):
        ppo.load_ticket03_models(run)


def test_short_test_tasks_follow_groups_and_force_c_snapshot_seat(tmp_path: Path) -> None:
    plan = ppo.short_test_group_plan()
    tasks = ppo.build_short_test_tasks(
        plan=plan,
        bc_model={"dir": "/tmp/bc", "sha256": "b" * 64},
        bc_plus_model={"dir": "/tmp/bc-plus", "sha256": "c" * 64},
        snapshot_dir=tmp_path / "snapshots",
        stop_file=tmp_path / "stop",
        environment={"mode": "short-test"},
        code_commit="abc",
        shard_games=100,
    )
    assert sorted({task["group"] for task in tasks}) == ["A", "B", "C"]
    counts = {
        group: sum(len(task["games"]) for task in tasks if task["group"] == group)
        for group in "ABC"
    }
    assert counts == {"A": 168, "B": 168, "C": 112}
    for task in tasks:
        if task["group"] == "A":
            assert task["model"] is None
            assert task["frozen_models"] == {}
            assert all("frozen_seat" not in game for game in task["games"])
        elif task["group"] == "B":
            assert task["model"]["sha256"] == "b" * 64
            assert task["frozen_models"] == {}
        else:
            assert task["model"]["sha256"] == "b" * 64
            assert task["frozen_models"]["frozen-bc-plus"]["sha256"] == "c" * 64
            for game in task["games"]:
                assert game["frozen_snapshot"] == "frozen-bc-plus"
                assert game["frozen_seat"] != game["learning_seat"]


def _eval_row(
    seed: int,
    arm: str,
    outcome: str,
    *,
    role: str = "landlord",
    position: str = "landlord",
    focus_seat: int = 0,
    non_focus_policy: str = "ai-v16",
) -> dict:
    return {
        "seed": seed,
        "arm": arm,
        "focus_seat": focus_seat,
        "role": role,
        "position": position,
        "outcome": outcome,
        "non_focus_seats": [1, 2],
        "non_focus_policy": non_focus_policy,
        "policy_version": arm,
        "weights_sha256": "b" * 64,
    }


def test_eval_plan_only_replaces_focus_seat_zero() -> None:
    plan = neural_eval.development_game_plan([7, 8], ["bc", "ppo-1"])
    assert [(item["seed"], item["arm"], item["focus_seat"]) for item in plan] == [
        (7, "bc", 0),
        (7, "ppo-1", 0),
        (8, "bc", 0),
        (8, "ppo-1", 0),
    ]
    with pytest.raises(neural_eval.EvaluationError):
        neural_eval.development_game_plan([7], ["bc"], focus_seat=1)
    with pytest.raises(neural_eval.EvaluationError):
        neural_eval.final_game_plan([7], ["ppo-1", "bc"])
    assert len(neural_eval.final_game_plan([1, 2], neural_eval.FINAL_ARMS)) == 8


def test_eval_game_keeps_other_seats_v16_and_is_deterministic() -> None:
    row = neural_eval.run_eval_game(
        seed=0,
        arm="bc",
        model=_ZeroModel(),
        policy_version="bc",
        weights_sha256="b" * 64,
        teacher_version=_teacher(),
        code_commit="test",
        environment={"mode": "eval-test"},
    )
    assert row["focus_seat"] == 0
    assert row["non_focus_seats"] == [1, 2]
    assert row["non_focus_policy"] == "ai-v16"
    assert row["outcome"] in {"win", "loss", "draw"}
    assert row["metrics"]["learning_decisions"] > 0


def test_direct_deal_seats_swap_models_and_balance_both_farmer_seats() -> None:
    for deal_index in range(8):
        seats = neural_eval.direct_deal_seats(1234, deal_index)
        landlord = seats["landlord_seat"]
        assert seats["game1"]["ppo_seat"] == landlord
        assert seats["game1"]["bc_seat"] != landlord
        assert seats["game2"]["ppo_seat"] == seats["game1"]["bc_seat"]
        assert seats["game2"]["bc_seat"] == landlord
        assert seats["game1"]["v16_seat"] == seats["game2"]["v16_seat"]
        assert seats["v16_seat"] != landlord
        facts = _whiteboard_facts(1234)
        assert facts["seat_roles"][seats["v16_seat"]] == "farmer"
    v16_seats = [
        neural_eval.direct_deal_seats(1234, deal_index)["v16_seat"]
        for deal_index in range(4)
    ]
    assert v16_seats[0] == v16_seats[2]
    assert v16_seats[1] == v16_seats[3]
    assert v16_seats[0] != v16_seats[1]


def test_final_summary_uses_four_arms_shared_bootstrap_and_two_common_criteria() -> None:
    rows = []
    for seed in range(12):
        role = "landlord" if seed % 3 == 0 else "farmer"
        position = ("landlord" if seed % 3 == 0 else "first_farmer")
        for arm, outcome in (
            ("ppo-1", "win"),
            ("ppo-2", "win"),
            ("bc", "loss"),
            ("bc_plus", "draw"),
        ):
            rows.append(
                _eval_row(
                    seed,
                    arm,
                    outcome,
                    role=role,
                    position=position,
                )
            )
    summary = neural_eval.summarize_final(
        rows,
        guardrail_status="not_triggered",
        resamples=200,
        seed=123,
    )
    assert summary["n_deals"] == 12
    assert summary["bootstrap"]["arms_share_resamples"] is True
    assert "ppo_minus_bc" in summary["comparisons"]
    assert "ppo_minus_bc_plus" in summary["comparisons"]
    assert summary["comparisons"]["ppo_minus_bc"]["mean_pp"] == 100.0
    assert summary["comparisons"]["ppo_minus_bc_plus"]["mean_pp"] == 100.0
    assert summary["main_decision"]["passed"] is True
    assert summary["main_decision"]["status"] == "technically_feasible"
    assert summary["main_decision"]["multiplicity_correction"] == "none"


def test_final_summary_rejects_non_focus_seat_and_corrupt_outcome() -> None:
    rows = [
        _eval_row(seed, arm, "win")
        for seed in (1, 2)
        for arm in ("ppo-1", "ppo-2", "bc", "bc_plus")
    ]
    bad = [dict(row) for row in rows]
    bad[0]["focus_seat"] = 1
    with pytest.raises(neural_eval.EvaluationError, match="焦点席"):
        neural_eval.summarize_final(
            bad, guardrail_status="not_triggered", resamples=10
        )
    corrupt = [dict(row) for row in rows]
    corrupt[0]["outcome"] = "error"
    with pytest.raises(stats.StatsError):
        neural_eval.summarize_final(
            corrupt, guardrail_status="not_triggered", resamples=10
        )


def test_development_summary_selects_best_checkpoint_and_detects_early_stop() -> None:
    checkpoint_arms = ("line1-4k", "line1-8k", "line1-12k", "line1-16k")
    rows = []
    for seed in range(10):
        win_counts = {
            "line1-4k": 8,
            "line1-8k": 5,
            "line1-12k": 3,
            "line1-16k": 3,
        }
        for arm in ("bc", "bc_plus"):
            rows.append(_eval_row(seed, arm, "loss"))
        for arm in checkpoint_arms:
            rows.append(
                _eval_row(seed, arm, "win" if seed < win_counts[arm] else "loss")
            )
    summary = neural_eval.summarize_development(
        rows,
        checkpoint_arms=checkpoint_arms,
        resamples=200,
        seed=7,
    )
    assert [item["mean_pp"] for item in summary["checkpoints"]] == [
        80.0,
        50.0,
        30.0,
        30.0,
    ]
    assert summary["best_arm"] == "line1-4k"
    assert summary["early_stop_triggered"] is True
    assert summary["bc_plus_control"]["mean_pp"] == 0.0


def test_checkpoint_arm_name_uses_completed_blocks_not_divided_again() -> None:
    assert neural_eval.checkpoint_arm_name("ppo-1", 4) == "ppo-1-4k"
    assert neural_eval.checkpoint_arm_name("ppo-2", 24) == "ppo-2-24k"
    with pytest.raises(neural_eval.EvaluationError):
        neural_eval.checkpoint_arm_name("ppo-1", 0)


def test_dev_checkpoint_evaluator_maps_the_line_checkpoint_to_a_dev_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_run_development_checkpoint(**kwargs):
        captured.update(kwargs)
        return {
            "summary": {
                "checkpoints": [
                    {
                        "arm": "ppo-1-4k",
                        "mean_pp": 3.5,
                        "ci95_pp": [0.5, 6.5],
                    }
                ]
            }
        }

    monkeypatch.setattr(
        neural_eval, "run_development_checkpoint", fake_run_development_checkpoint
    )
    evaluator = neural_eval.DevCheckpointEvaluator(baseline_rows_path="/tmp/dev-base.jsonl")
    result = evaluator(
        line="ppo-1",
        block_index=3,
        completed_blocks=4,
        checkpoint_dir="/tmp/block-0003-inv-01",
        checkpoint_binding={"weights_sha256": "b" * 64},
        policy_version="ppo-1-after-4k",
    )
    assert captured["line"] == "ppo-1"
    assert captured["completed_blocks"] == 4
    assert captured["checkpoint_dir"] == "/tmp/block-0003-inv-01"
    assert captured["weights_sha256"] == "b" * 64
    assert captured["policy_version"] == "ppo-1-after-4k"
    assert captured["run_name"] == "dev-ppo-1-00004"
    assert result["mean_pp"] == 3.5
    assert result["checkpoint_arm"] == "ppo-1-4k"


def test_final_preconditions_reject_triggered_or_weak_guardrail() -> None:
    base = {
        "kind": "bc_reference",
        "status": "complete",
        "guardrail": {"triggered": False, "status": "not_triggered"},
    }
    assert neural_eval.validate_final_preconditions(base)["status"] == "not_triggered"
    triggered = json.loads(json.dumps(base))
    triggered["guardrail"] = {"triggered": True, "status": "guardrail_triggered"}
    with pytest.raises(neural_eval.EvaluationError, match="guardrail"):
        neural_eval.validate_final_preconditions(triggered)
    weak = json.loads(json.dumps(base))
    weak["guardrail"] = {"triggered": False, "status": "control_weak"}
    with pytest.raises(neural_eval.EvaluationError, match="控制偏弱"):
        neural_eval.validate_final_preconditions(weak)
    assert (
        neural_eval.validate_final_preconditions(
            weak, allow_control_weak=True
        )["status"]
        == "control_weak"
    )


def test_memory_metrics_reset_only_for_new_game() -> None:
    """每局返回独立 metrics，不把上一局计数带进下一局。"""
    one = ppo.run_ppo_game(
        seed=0,
        game_index=0,
        learning_seat=1,
        model=_ZeroModel(),
        teacher_version=_teacher(),
        code_commit="test",
        environment={"mode": "test"},
    )
    two = ppo.run_ppo_game(
        seed=0,
        game_index=0,
        learning_seat=1,
        model=_ZeroModel(),
        teacher_version=_teacher(),
        code_commit="test",
        environment={"mode": "test"},
    )
    def stable(metrics):
        return {
            key: value
            for key, value in metrics.items()
            if not key.endswith("_seconds") and key != "wall_seconds"
        }

    assert stable(one["metrics"]) == stable(two["metrics"])
    assert json.loads(json.dumps(one["metrics"])) == one["metrics"]

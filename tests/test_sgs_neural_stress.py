"""票 03 semantic-v2 非登记压力测试脚本的纯函数 / 隔离边界测试。

不运行 2,000 局压力批，不写 D 盘正式批，也不碰正式执行账本。
"""

from __future__ import annotations

import json
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT / "tools", ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from sgs.state import ActivateSkill, CardRef, EndPhase, Reforge, UseCard  # noqa: E402
from sgs_neural import collect, storage, stress  # noqa: E402
from sgs_neural.queries import SameFaceGroup  # noqa: E402
from sgs_neural.seeds import derive_neural_batch  # noqa: E402


def _card(card_id: int, **updates):
    return CardRef(card_id=card_id, type="slash", name="杀", **updates)


def _virtual_action(sources, *, card_id: int = -99):
    return UseCard(
        card=_card(card_id, virtual_sources=tuple(sources)),
        targets=(1,),
        answers_seq=0,
    )


def test_stress_defaults_match_the_signed_budget() -> None:
    assert stress.STRESS_LABEL == "sameface-v2-stress-20261221-v1"
    assert stress.STRESS_GAMES == 2_000
    assert stress.STRESS_WORKERS == 8
    assert stress.STRESS_SHARD_GAMES == 250
    assert stress.STRESS_MAX_MINUTES == 20.0
    assert stress.STRESS_LABEL == "sameface-v2-stress-20261221-v1"
    assert stress.STRESS_ACTION_REPRESENTATION == "public-material-before-2d-v1"
    assert stress.STRESS_OUTPUT_SUFFIX == "public-material-before-2d-v1"


def test_seed_plan_is_deterministic_unique_and_isolated() -> None:
    one = stress.build_seed_plan(games=25, prior_seed_reports=())
    two = stress.build_seed_plan(games=25, prior_seed_reports=())
    assert one["seeds"] == two["seeds"]
    assert len(one["seeds"]) == 25
    assert len(set(one["seeds"])) == 25
    assert all(0 <= seed < 1 << 64 for seed in one["seeds"])
    formal = set(derive_neural_batch("neural-bc-1").seeds)
    assert not (set(one["seeds"]) & formal)
    assert all(count == 0 for count in one["overlap_counts"].values())
    assert one["reserved_band_overlap"] == 0
    assert one["same_face_policy"] == "semantic-v2"
    assert one["schema_version"] == 2
    assert one["action_representation"] == stress.STRESS_ACTION_REPRESENTATION
    assert one["versions"] == stress._representation_versions()
    assert one["versions"]["action_feature_dim"] == 254
    assert one["versions"]["action_schema_version"] == 2
    assert one["overlap_counts"]["neural:neural-bc-1"] == 0
    assert one["overlap_counts"]["diagnostic_formal_seeds"] == 0


def test_seed_plan_excludes_prior_nondeclared_report_seeds(tmp_path: Path) -> None:
    first = stress.build_seed_plan(games=1, prior_seed_reports=())["seeds"][0]
    report = tmp_path / "prior.json"
    report.write_text(json.dumps({"seeds": [first]}), encoding="utf-8")
    plan = stress.build_seed_plan(
        games=1, prior_seed_reports=(report,),
    )
    assert first not in plan["seeds"]
    assert plan["overlap_counts"][str(report)] == 0
    assert plan["prior_seed_reports"] == [{"path": str(report), "seeds": 1}]


def test_action_shape_classifies_current_and_unknown_shapes() -> None:
    physical = UseCard(card=_card(1), targets=(1,), answers_seq=0)
    assert stress.action_shape(physical) == "use_single_physical"
    assert stress.action_shape(_virtual_action((1, 2))) == "use_two_source_virtual"
    assert stress.action_shape(_virtual_action((1,))) == "use_one_source_virtual"
    assert stress.action_shape(_virtual_action((1, 2, 3))) == (
        "use_three_plus_source_virtual"
    )
    assert stress.action_shape(
        UseCard(
            card=_card(-7),
            targets=(1,),
            answers_seq=0,
        )
    ) == "use_pure_virtual"
    assert stress.action_shape(Reforge(card=_card(1), answers_seq=0)) == "reforge"
    assert stress.action_shape(EndPhase(answers_seq=0)) == "end_phase"
    assert stress.action_shape(
        ActivateSkill(skill_id="hero.guanyu.wusheng", answers_seq=0)
    ).startswith("unknown:")


def test_unknown_shape_stops_shape_recording() -> None:
    stats = stress._empty_stats()
    query = SimpleNamespace(
        seq=7,
        legal_actions=(
            ActivateSkill(skill_id="hero.guanyu.wusheng", answers_seq=0),
        ),
        transform_actions=(),
        designation_actions=(),
    )
    with pytest.raises(stress.StressError, match="候选形状"):
        stress._record_shapes(stats, query)


def test_merge_category_separates_strict_v1_and_v2_relaxations() -> None:
    strict_group = SameFaceGroup(
        key="strict",
        actions=(_virtual_action((1, 2)),),
        equivalent=True,
        strict_equivalent=True,
    )
    v1_group = SameFaceGroup(
        key="v1",
        actions=(
            UseCard(card=_card(1), targets=(1,), answers_seq=0),
        ),
        equivalent=True,
        strict_equivalent=False,
    )
    v2_group = SameFaceGroup(
        key="v2",
        actions=(_virtual_action((1, 2)),),
        equivalent=True,
        strict_equivalent=False,
    )
    one_source = SameFaceGroup(
        key="one",
        actions=(_virtual_action((1,)),),
        equivalent=True,
        strict_equivalent=False,
    )
    assert stress.merge_category(strict_group) == "strict_equivalent"
    assert stress.merge_category(v1_group) == "semantic_v1_relaxed"
    assert stress.merge_category(v2_group) == "semantic_v2_relaxed"
    assert stress.merge_category(one_source) == "unclassified"
    assert stress.MERGE_CATEGORIES == (
        "strict_equivalent",
        "semantic_v1_relaxed",
        "semantic_v2_relaxed",
        "unclassified",
    )


def test_stress_refuses_existing_output_without_running_games(tmp_path: Path) -> None:
    target = tmp_path / "sameface-v2-stress"
    target.mkdir()
    with pytest.raises(stress.StressError, match="已存在"):
        stress.run_stress(
            output_root=tmp_path,
            label=stress.STRESS_LABEL,
            output_dir=target,
            prior_seed_reports=(),
        )


def test_record_pool_rejects_unclassified_merged_group() -> None:
    group = SameFaceGroup(
        key="one-source",
        actions=(_virtual_action((1,)),),
        equivalent=True,
        strict_equivalent=False,
    )
    pool = SimpleNamespace(
        same_face_policy="semantic-v2",
        same_face_groups=(group,),
        merged_same_face=0,
    )
    with pytest.raises(stress.StressError, match="无法按"):
        stress._record_pool(stress._empty_stats(), pool)


def test_record_pool_counts_public_split_overhead() -> None:
    candidate_a = SimpleNamespace(normalized={"kind": "EndPhase"})
    candidate_b = SimpleNamespace(normalized={"kind": "EndPhase"})
    pool = SimpleNamespace(
        same_face_policy="semantic-v2",
        candidates=(candidate_a, candidate_b),
        same_face_groups=(),
        merged_same_face=0,
    )
    stats = stress._empty_stats()
    stress._record_pool(stats, pool)
    assert stats["public_candidates"] == 2
    assert stats["base_candidate_groups"] == 1
    assert stats["public_split_extra_candidates"] == 1


def test_stress_worker_environment_switches_to_2d_representation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    def collect_game(spec, **kwargs):
        captured.update(kwargs)
        return [], {
            "outcome": {
                "result": "winner",
                "winners": (0,),
                "side": "enemy",
                "reason": "test",
            }
        }

    monkeypatch.setattr(collect, "_teacher_version_for", lambda ref: object())
    monkeypatch.setattr(collect, "collect_game", collect_game)
    task = {
        "task_id": "stress/test",
        "label": stress.STRESS_LABEL,
        "games": [{"seed": 0, "game_index": 0, "learning_seat": 0}],
        "code_commit": "a" * 40,
        "deadline_monotonic": 10**18,
        "stop_file": str(tmp_path / "stop"),
    }
    result = stress.run_stress_shard(task)
    assert result["status"] == "complete"
    environment = captured["environment"]
    assert environment["mode"] == "sameface-v2-material-before-2d-stress"
    assert environment["action_representation"] == stress.STRESS_ACTION_REPRESENTATION
    assert environment["snapshot_schema_version"] == 2
    assert environment["feature_schema_version"] == 2
    assert environment["action_schema_version"] == 2
    assert environment["feature_schema_sha256"] == stress.FEATURE_SCHEMA_SHA


def _run_fake_controller(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    mutate=None,
    peak: float = 120.0,
    clock: list[float] | None = None,
    advance_clock: bool = False,
) -> dict:
    plan = {
        "kind": "fixture",
        "label": "fixture",
        "games": 2,
        "seeds": [0, 1],
        "seed_sha256": stress._seed_digest([0, 1]),
        "overlap_counts": {},
        "reserved_band_overlap": 0,
        "same_face_policy": "semantic-v2",
        "action_representation": stress.STRESS_ACTION_REPRESENTATION,
        "versions": stress._representation_versions(),
    }
    monkeypatch.setattr(stress, "build_seed_plan", lambda **kwargs: plan)
    monkeypatch.setattr(
        storage,
        "git_state",
        lambda: {"commit": "a" * 40, "dirty": False},
    )
    monkeypatch.setattr(
        stress, "ProcessPoolExecutor", lambda **kwargs: nullcontext(None)
    )
    monkeypatch.setattr(
        stress,
        "run_stress_shard",
        lambda *args, **kwargs: pytest.fail("禁止派发真实压力任务"),
    )
    if clock is not None:
        monkeypatch.setattr(
            stress,
            "time",
            SimpleNamespace(monotonic=lambda: clock[0]),
        )

    def scheduler(tasks, **kwargs):
        entries = [
            dict(
                item,
                status="complete",
                decisions=0,
                merge_stats=stress._empty_stats(),
            )
            for item in tasks[0]["games"]
        ]
        if mutate is not None:
            mutate(entries)
        result = {
            "task_id": tasks[0]["task_id"],
            "status": "complete",
            "games": entries,
            "games_started": 2,
            "games_completed": 2,
            "peak_rss_mib": peak,
            "elapsed_seconds": 1,
            "error": None,
        }
        kwargs["on_result"](result)
        if advance_clock and clock is not None:
            clock[0] = 1_201.0
        return {
            "results": [result],
            "errors": [],
            "tasks_total": 1,
            "tasks_submitted": 1,
            "tasks_not_submitted": 0,
            "tasks_completed": 1,
            "tasks_failed": 0,
            "tasks_stopped": 0,
            "stop_requested": False,
        }

    monkeypatch.setattr(collect, "run_bounded_tasks", scheduler)
    return stress.run_stress(
        output_root=tmp_path,
        label="fixture",
        games=2,
        workers=1,
        prior_seed_reports=(),
    )


@pytest.mark.parametrize(
    "case",
    [
        "duplicate",
        "missing",
        "wrong_seed",
        "wrong_seat",
        "peak",
        "wall",
    ],
)
def test_stress_controller_rejects_invalid_result_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    mutate = None
    peak = 120.0
    clock = None
    advance_clock = False
    expected_error = {
        "duplicate": "重复 game_index",
        "missing": "缺少 game_index",
        "wrong_seed": "seed 错绑",
        "wrong_seat": "learning_seat 错绑",
        "peak": "worker 峰值 RSS",
        "wall": "最终墙钟",
    }[case]
    if case == "duplicate":
        def mutate(entries):
            entries[1] = dict(entries[0])
    elif case == "missing":
        def mutate(entries):
            entries.pop()
    elif case == "wrong_seed":
        def mutate(entries):
            entries[1]["seed"] = 999
    elif case == "wrong_seat":
        def mutate(entries):
            entries[1]["learning_seat"] = 2
    elif case == "peak":
        peak = storage.WORKER_MEMORY_LIMIT_MIB + 1
    elif case == "wall":
        clock = [0.0]
        advance_clock = True
    report = _run_fake_controller(
        tmp_path,
        monkeypatch,
        mutate=mutate,
        peak=peak,
        clock=clock,
        advance_clock=advance_clock,
    )
    assert report["status"] == "failed"
    assert any(expected_error in item.get("error", "") for item in report["errors"])


def test_stress_controller_accepts_only_complete_expected_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = _run_fake_controller(tmp_path, monkeypatch)
    assert report["status"] == "complete"
    assert report["schema_version"] == 2
    assert report["action_representation"] == stress.STRESS_ACTION_REPRESENTATION
    assert report["versions"] == stress._representation_versions()
    assert report["games"]["games_requested"] == 2
    assert report["games"]["games_completed"] == 2
    assert report["output_dir"].endswith("fixture-public-material-before-2d-v1")


def test_stress_rejects_max_minutes_above_twenty(tmp_path: Path) -> None:
    with pytest.raises(stress.StressError, match="max_minutes"):
        stress.run_stress(
            output_root=tmp_path,
            label="fixture",
            max_minutes=stress.STRESS_MAX_MINUTES + 0.1,
        )

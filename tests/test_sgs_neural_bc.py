"""ai-neural-pilot 票 03：存储 / 采集计划 / 记录 / 批表 / 质量门 / guardrail。

纯 Python（训练 venv 的 NumPy 不进门禁）：只 import 纯函数面；FeatureCache 读写测试在
NumPy 可用时运行、否则 skip（训练 venv 另有合成验证）；不做 12k 采集、不做正式 BC/BC+
训练、不跑 2,000 局参照。一个 seed 0 的 v16 白板烟雾局只验证采集循环与老师映射，不属于
任何已登记 ``neural-*`` 批。返工测试加入有界派发 / 账本 / guard / 质量链 / 严格批表与
数据契约，全部使用合成数据、临时目录和 monkeypatch。
"""

from __future__ import annotations

import copy
import hashlib
import inspect
import json
import multiprocessing
import sys
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT / "tools", ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from ai_eval.versions import load_version  # noqa: E402
from sgs.data import load_content_pack  # noqa: E402
from sgs.engine import Engine  # noqa: E402
from sgs_doudizhu import DOUDIZHU_DECK_PROFILE  # noqa: E402
from sgs_neural import bc, collect, participants, storage  # noqa: E402
from sgs_neural.collect import (  # noqa: E402
    CollectionPlan,
    DecisionInfo,
    GameRecordInfo,
    GameSpec,
    RecordError,
    ShardSpec,
    SplitSpec,
    build_collection_plan,
    build_decision_record,
    build_game_record,
    canonical_candidate_key,
    outcome_record,
    validate_decision_record,
    validate_game_record,
    whiteboard_facts,
)
from sgs_neural.features import (  # noqa: E402
    FEATURE_ENCODER_SHA,
    FEATURE_SCHEMA_SHA,
    encode_state_features,
    snapshot_action_features,
)
from sgs_neural.queries import (  # noqa: E402
    CandidateError,
    build_candidate_pool,
    candidate_identity_key,
)
from sgs_neural.seeds import bc_ref_run, bc_split, derive_neural_batch  # noqa: E402
from sgs_neural.snapshot import build_visible_snapshot, load_snapshot  # noqa: E402
from sgs_neural.whiteboard import whiteboard_deal  # noqa: E402
from support import (  # noqa: E402
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    run_queries,
)

PACK = load_content_pack(deck_profile=DOUDIZHU_DECK_PROFILE)
END = json.dumps({"kind": "EndPhase"}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
SLASH_1 = json.dumps(
    {
        "kind": "UseCard",
        "card": {"type": "slash", "suit": "spade", "rank": 7, "virtual_sources": []},
        "targets": [1],
        "designations": [],
    },
    ensure_ascii=False,
    sort_keys=True,
    separators=(",", ":"),
)
SLASH_2 = json.dumps(
    {
        "kind": "UseCard",
        "card": {"type": "slash", "suit": "heart", "rank": 8, "virtual_sources": []},
        "targets": [2],
        "designations": [],
    },
    ensure_ascii=False,
    sort_keys=True,
    separators=(",", ":"),
)


# ---------------------------------------------------------------------------
# 存储根
# ---------------------------------------------------------------------------


def test_default_run_root_is_the_d_drive_bulk_root() -> None:
    assert str(storage.DEFAULT_RUN_ROOT) == "/mnt/d/sgs-neural/ai-neural-pilot/runs"
    assert storage.RUN_ROOT_ENV == "SGS_NEURAL_RUN_ROOT"
    assert storage.COLLECTION_MIN_FREE_BYTES == 25 * 1024**3
    assert storage.CACHE_MIN_FREE_BYTES == 10 * 1024**3
    assert storage.resolve_run_root(env={}) == storage.DEFAULT_RUN_ROOT


def test_cli_overrides_env_and_env_overrides_the_d_default(tmp_path: Path) -> None:
    cli = tmp_path / "cli"
    env = {"SGS_NEURAL_RUN_ROOT": str(tmp_path / "env")}
    assert storage.resolve_run_root(cli, env=env) == cli.resolve()
    assert storage.resolve_run_root(env=env) == (tmp_path / "env").resolve()
    with pytest.raises(storage.StorageError, match="为空"):
        storage.resolve_run_root("", env=env)


def test_missing_root_fails_closed_without_creating_a_c_fallback(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    with pytest.raises(storage.StorageError, match="不存在"):
        storage.require_run_root(missing)
    assert not missing.exists()
    assert storage.require_run_root(tmp_path) == tmp_path.resolve()


def test_run_name_is_one_safe_path_component(tmp_path: Path) -> None:
    assert storage.run_directory(tmp_path, "neural-bc-1") == tmp_path.resolve() / "neural-bc-1"
    for name in ("..", "../escape", "a/b", "", "a b"):
        with pytest.raises(storage.StorageError, match="非法 run 名"):
            storage.run_directory(tmp_path, name)


def test_free_space_guard_and_identity(tmp_path: Path) -> None:
    identity = storage.require_free_space(tmp_path, 0, label="test")
    assert identity["path"] == str(tmp_path.resolve())
    assert identity["available_bytes"] >= 0
    with pytest.raises(storage.StorageError, match="可用空间不足"):
        storage.require_free_space(tmp_path, 10**30, label="test")
    with pytest.raises(storage.StorageError):
        storage.require_free_space(tmp_path, -1)


def test_atomic_json_write_leaves_no_temp_files(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    storage.atomic_write_json(path, {"b": 1, "a": 2})
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 2, "b": 1}
    assert sorted(item.name for item in tmp_path.iterdir()) == ["manifest.json"]
    assert str(storage.filesystem_identity(tmp_path)["path"]).startswith(str(tmp_path))


# ---------------------------------------------------------------------------
# 采集计划与批次
# ---------------------------------------------------------------------------


def test_collection_plan_is_the_registered_12k_with_global_learning_seat() -> None:
    plan = build_collection_plan()
    assert plan.batch_name == "neural-bc-1"
    assert plan.batch_deals == 12_000
    assert plan.batch_sha256 == derive_neural_batch("neural-bc-1").sha256
    assert {name: len(plan.splits[name].games) for name in collect.BC_SPLIT_NAMES} == {
        "train": 10_000,
        "val": 1_000,
        "quality": 1_000,
    }
    assert {name: len(plan.splits[name].shards) for name in collect.BC_SPLIT_NAMES} == {
        "train": 40,
        "val": 4,
        "quality": 4,
    }
    batch = derive_neural_batch("neural-bc-1")
    positions = {seed: index for index, seed in enumerate(batch.seeds)}
    for name in collect.BC_SPLIT_NAMES:
        for game in plan.splits[name].games:
            assert game.learning_seat == positions[game.seed] % 3 == game.game_index % 3
            assert game.split == name
    assert plan.splits["train"].games[0].game_index == 0
    assert plan.splits["quality"].games[0].game_index == 11_000
    assert plan.splits["quality"].games[0].learning_seat == 2
    with pytest.raises(collect.CollectionError, match="neural-bc-1"):
        build_collection_plan(batch_name="neural-ppo-1")


def test_collection_manifest_binds_batch_split_seeds_and_data_sha() -> None:
    batch = derive_neural_batch("neural-bc-1")
    plan = build_collection_plan()
    all_shards: list[dict] = []
    splits: dict[str, dict] = {}
    for name in collect.BC_SPLIT_NAMES:
        shards = []
        for shard in plan.splits[name].shards:
            entry = {
                "split": name,
                "shard_index": shard.shard_index,
                "path": shard.path,
                "sha256": hashlib.sha256(f"{name}:{shard.shard_index}".encode()).hexdigest(),
                "games": len(shard.games),
                "decisions": 0,
                "candidates": 0,
                "first_game_index": shard.games[0].game_index,
                "last_game_index": shard.games[-1].game_index,
            }
            shards.append(entry)
            all_shards.append(entry)
        splits[name] = {
            "name": name,
            "games": len(plan.splits[name].games),
            "decisions": 0,
            "candidates": 0,
            "seeds": list(plan.splits[name].seeds),
            "seed_sha256": collect.seed_digest(plan.splits[name].seeds),
            "shards": shards,
        }
    manifest = {
        "kind": "bc_collection",
        "schema_version": collect.COLLECTION_SCHEMA_VERSION,
        "status": "complete",
        "run_name": "neural-bc-1",
        "batch": batch.to_dict(),
        "shard_games": plan.shard_games,
        "splits": splits,
        "quality_reference": bc_ref_run().to_dict(),
        "total_games": 12_000,
        "total_decisions": 0,
        "total_candidates": 0,
        "data_sha256": collect.data_sha256(all_shards),
        "teacher": {"ref": "ai-v16", "commit": "x"},
        "same_face_policy": "semantic-v1",
        "environment": {"same_face_policy": "semantic-v1"},
        "feature": {
            "encoder_sha256": FEATURE_ENCODER_SHA,
            "schema_sha256": FEATURE_SCHEMA_SHA,
        },
        "failures": [],
        "retries": 0,
    }
    collect.validate_collection_manifest(manifest)
    bad_environment = copy.deepcopy(manifest)
    bad_environment.pop("environment")
    with pytest.raises(collect.CollectionError, match="environment"):
        collect.validate_collection_manifest(bad_environment)
    bad_environment = copy.deepcopy(manifest)
    bad_environment["environment"] = {"same_face_policy": "strict"}
    with pytest.raises(collect.CollectionError, match="不一致"):
        collect.validate_collection_manifest(bad_environment)
    bad = copy.deepcopy(manifest)
    bad["splits"]["quality"]["seeds"][0] += 1
    with pytest.raises(collect.CollectionError, match="种子"):
        collect.validate_collection_manifest(bad)
    bad_ref = copy.deepcopy(manifest)
    bad_ref["quality_reference"]["executions"] = 1_000
    with pytest.raises(collect.CollectionError, match="neural-bc-ref-1"):
        collect.validate_collection_manifest(bad_ref)


def test_quality_split_is_the_registered_neural_bc_ref_subset() -> None:
    splits = bc_split()
    batch = derive_neural_batch("neural-bc-1")
    assert tuple(seed for name in ("train", "val", "quality") for seed in splits[name]) == batch.seeds
    assert len(set(batch.seeds)) == len(batch.seeds) == 12_000
    assert {name: len(splits[name]) for name in splits} == {
        "train": 10_000,
        "val": 1_000,
        "quality": 1_000,
    }
    assert splits["quality"] == bc_ref_run().seeds
    assert bc_ref_run().executions == 2_000
    assert bc_ref_run().sha256 == hashlib.sha256(
        "".join(f"{seed}\n" for seed in sorted(splits["quality"])).encode()
    ).hexdigest()


# ---------------------------------------------------------------------------
# 快照 / 记录 schema（真实引擎询问，不跑整局）
# ---------------------------------------------------------------------------


def _game_state(
    seed: int,
    *,
    hands: tuple[tuple[int, ...], ...] = ((), (), ()),
    equips: tuple[tuple[int, ...], ...] = ((), (), ()),
    deck: tuple[int, ...] | None = None,
):
    deal = whiteboard_deal(seed)
    pve = deal.rule_config.pve
    assert pve is not None
    used: list[int] = []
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
                hand=tuple(hands[seat]),
                equip=tuple(equips[seat]),
            )
        )
        used.extend(hands[seat])
        used.extend(equips[seat])
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, *used) if deck is None else deck,
        turn_seat=0,
        rule_config=deal.rule_config,
    )
    engine = Engine.from_state(state, seed=seed)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: e.pending is not None
        and e.pending.kind == "PLAY_PHASE"
        and e.pending.actor == 0,
    )
    query = engine.pending
    assert query is not None and query.kind == "PLAY_PHASE" and query.actor == 0
    return engine, query


def _snapshot(
    seed: int = 0,
    *,
    hands: tuple[tuple[int, ...], ...] = ((), (), ()),
    equips: tuple[tuple[int, ...], ...] = ((), (), ()),
    deck: tuple[int, ...] | None = None,
):
    engine, query = _game_state(seed, hands=hands, equips=equips, deck=deck)
    pool = build_candidate_pool(query, seed=seed, learning_seat=0, engine=engine)
    snapshot = build_visible_snapshot(
        query,
        seed=seed,
        learning_seat=0,
        candidate_pool=pool,
        teacher_version="ai-v16",
        policy_version="v16-teacher",
        environment={"mode": "test", "same_face_policy": "strict"},
        feature_encoder_sha="x",
        feature_schema_sha="y",
    )
    return snapshot, pool


def _distinct_source_faces(count: int = 6) -> tuple[int, ...]:
    chosen: list[int] = []
    seen: set[tuple[str, str | None, int | None]] = set()
    for type_id in (
        "dodge",
        "peach",
        "nullify",
        "crossbow",
        "eight_diagrams",
        "chitu",
    ):
        for card_id in cards_of_type(PACK, type_id):
            card = PACK.deck.cards[card_id]
            key = (card.type, card.suit, card.rank)
            if key in seen:
                continue
            seen.add(key)
            chosen.append(card_id)
            break
        if len(chosen) == count:
            return tuple(chosen)
    raise AssertionError("不足以凑出六张不同牌面的来源牌")


def _snapshot_candidate_identity(snapshot, index: int) -> str:
    candidate = snapshot["body"]["candidates"][index]
    signature = snapshot["body"]["candidate_material_signatures"][index]
    return candidate_identity_key(
        canonical_candidate_key(candidate), signature
    )


def _decision_record(snapshot, *, teacher_index: int = 0) -> dict:
    spec = GameSpec(seed=0, game_index=0, split="train", split_index=0, learning_seat=0)
    facts = whiteboard_facts(0)
    candidate = snapshot["body"]["candidates"][teacher_index]
    return build_decision_record(
        spec=spec,
        decision_index=0,
        snapshot=snapshot,
        teacher_index=teacher_index,
        teacher_key=_snapshot_candidate_identity(snapshot, teacher_index),
        teacher_action=candidate,
        mapping_via="direct",
        candidate_count=len(snapshot["body"]["candidates"]),
        role=facts["seat_roles"][0],
        position=facts["seat_positions"][0],
    )


def test_snapshot_keeps_transform_and_exclude_fields_and_record_round_trips() -> None:
    sources = _distinct_source_faces()
    spear = cards_of_type(PACK, "serpent_spear")[0]
    snapshot, pool = _snapshot(
        0,
        hands=(sources[:4], (), ()),
        equips=((spear,), (), ()),
        deck=sources[4:],
    )
    assert snapshot["body"]["transform_actions"]
    assert any("transform" in sources for sources in snapshot["body"]["candidate_sources"])
    for key in (
        "legal_actions",
        "transform_actions",
        "designation_actions",
        "preactivations",
        "candidate_sources",
        "candidate_material_signatures",
        "candidate_mask",
    ):
        assert key in snapshot["body"]
    view = snapshot["body"]["view"]
    for key in ("public_history", "public_counts", "self_card_use_counts"):
        assert key in view
    assert "gender" in view["players"][0]
    record = _decision_record(snapshot)
    raw = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    loaded = json.loads(raw)
    info = validate_decision_record(loaded)
    assert info.candidate_count == len(pool)
    assert info.teacher_key == _snapshot_candidate_identity(
        loaded["snapshot"], info.teacher_index
    )
    snapshot_loaded = load_snapshot(loaded["snapshot"])
    assert encode_state_features(snapshot_loaded) == encode_state_features(snapshot)
    assert snapshot_action_features(snapshot_loaded) == snapshot_action_features(snapshot)


def test_record_validation_rejects_bad_teacher_index_key_and_schema() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    snapshot, pool = _snapshot(0, hands=((slash,), (), ()))
    record = _decision_record(snapshot)
    validate_decision_record(record)
    bad_action = copy.deepcopy(record)
    bad_action["teacher"]["action"] = {"kind": "Pass"}
    with pytest.raises(collect.RecordError, match="teacher.action"):
        validate_decision_record(bad_action)
    bad_key = copy.deepcopy(record)
    bad_key["teacher"]["key"] = "not-a-candidate-key"
    with pytest.raises(collect.RecordError, match="teacher.key"):
        validate_decision_record(bad_key)
    bad_index = copy.deepcopy(record)
    bad_index["teacher"]["index"] = len(pool) + 1
    with pytest.raises(collect.RecordError, match="越界"):
        validate_decision_record(bad_index)
    extra = copy.deepcopy(record)
    extra["outcome"] = "win"
    with pytest.raises(collect.RecordError, match="封闭枚举"):
        validate_decision_record(extra)


# ---------------------------------------------------------------------------
# 批次与辅助模仿批表
# ---------------------------------------------------------------------------


def test_aux_schedule_is_data_derived_and_complete() -> None:
    schedule = bc.build_aux_schedule(600)
    assert schedule["decision_count"] == 600
    assert schedule["batch_count"] == 3
    assert schedule["weights"] == pytest.approx([0.1, 0.05, 0.0])
    assert sorted(schedule["order"]) == list(range(600))
    assert schedule["order_sha256"] == hashlib.sha256(
        storage.canonical_json(schedule["order"]).encode()
    ).hexdigest()
    assert list(bc.aux_schedule_batches(schedule)) == [
        (0, 0, 256),
        (1, 256, 512),
        (2, 512, 600),
    ]
    assert bc.build_aux_schedule(600)["order"] == schedule["order"]
    # 不是固定 256 批：批数由数据决定。
    assert bc.build_aux_schedule(257)["batch_count"] == 2
    with pytest.raises(bc.BCError, match="decision_count"):
        bc.build_aux_schedule(0)


def test_epoch_permutation_and_weights_keep_single_candidates_out() -> None:
    first = bc.epoch_permutation(50, 0)
    assert sorted(first) == list(range(50))
    assert first == bc.epoch_permutation(50, 0)
    assert first != bc.epoch_permutation(50, 1)
    weights = bc.bc_row_weights([1, 2, 3])
    assert weights == (0.0, 1.5, 1.5)
    assert sum(weights) == 3.0
    assert bc.bc_row_weights([1, 1], batch_weight=0.1) == (0.0, 0.0)
    assert sum(bc.bc_row_weights([1, 2, 2], batch_weight=0.1)) == pytest.approx(0.3)
    with pytest.raises(bc.BCError):
        bc.bc_row_weights([0, 2])
    with pytest.raises(bc.BCError):
        bc.bc_row_weights([2], batch_weight=-0.1)


# ---------------------------------------------------------------------------
# 多数类 / 基线 / 质量读数 / 质量门
# ---------------------------------------------------------------------------


def _info(
    *,
    seat: int = 0,
    role: str = "landlord",
    position: str = "landlord",
    keys: tuple[str, ...] = (END, SLASH_1),
    kinds: tuple[str, ...] = ("EndPhase", "UseCard"),
    targets: tuple[tuple[int, ...], ...] = ((), (1,)),
    teacher_index: int = 0,
    split: str = "quality",
    index: int = 0,
) -> DecisionInfo:
    return DecisionInfo(
        game_seed=index,
        game_index=index,
        split=split,
        split_index=index,
        learning_seat=seat,
        role=role,
        position=position,
        decision_index=0,
        seq=index,
        teacher_index=teacher_index,
        teacher_key=keys[teacher_index],
        candidate_keys=keys,
        candidate_kinds=kinds,
        candidate_targets=targets,
    )


def test_majority_groups_tie_break_and_illegal_fallback_to_endphase() -> None:
    majority = bc.build_majority(
        [
            _info(
                seat=0,
                role="landlord",
                keys=(END, SLASH_1, SLASH_2),
                kinds=("EndPhase", "UseCard", "UseCard"),
                targets=((), (1,), (2,)),
                teacher_index=1,
                index=0,
            ),
            _info(
                seat=0,
                role="landlord",
                keys=(END, SLASH_1, SLASH_2),
                kinds=("EndPhase", "UseCard", "UseCard"),
                targets=((), (1,), (2,)),
                teacher_index=2,
                index=1,
            ),
            _info(seat=1, role="farmer", keys=(END, SLASH_1), teacher_index=0, index=2),
        ]
    )
    assert majority["groups"]["0:landlord"] == {"key": SLASH_1, "count": 1, "total": 2}
    assert majority["global"]["key"] == SLASH_1
    legal = _info(keys=(END, SLASH_1), teacher_index=1)
    assert bc.majority_prediction(legal, majority, grouped=True) == 1
    illegal = _info(keys=(END, SLASH_2), teacher_index=0)
    assert bc.majority_prediction(illegal, majority, grouped=True) == 0
    unseen = _info(seat=2, role="farmer", keys=(END, SLASH_2), teacher_index=1)
    assert bc.majority_prediction(unseen, majority, grouped=True) == 0


def test_quality_metrics_separate_single_candidates_and_report_groups() -> None:
    majority = bc.build_majority([_info(seat=0, role="landlord", keys=(END,), kinds=("EndPhase",), targets=((),))])
    decisions = [
        _info(keys=(END, SLASH_1), teacher_index=1, index=0),
        _info(keys=(END,), kinds=("EndPhase",), targets=((),), teacher_index=0, index=1),
        _info(keys=(END, SLASH_2), teacher_index=0, index=2, seat=1, role="farmer", position="first_farmer"),
    ]
    metrics = bc.quality_metrics(
        decisions,
        [1, 0, 1],
        majority=majority,
        hard_checks={"illegal_actions": 0, "unmapped_teacher": 0, "leakage": 0},
    )
    assert metrics["decisions_total"] == 3
    assert metrics["single_decisions"] == 1
    assert metrics["multi_decisions"] == 2
    overall = metrics["overall"]
    assert overall["accuracy"] == 0.5
    assert overall["correct"] == 1
    assert overall["endphase"]["teacher_rate"] == 0.5
    assert overall["endphase"]["model_rate"] == 0.0
    assert overall["target_selection"] == {"decisions": 1, "correct": 1, "accuracy": 1.0}
    assert overall["baselines"]["always_end"]["accuracy"] == 0.5
    assert metrics["groups"]["seat"]["0"]["single_decisions"] == 1
    assert metrics["groups"]["role"]["farmer"]["multi_decisions"] == 1
    assert metrics["groups"]["position"]["landlord"]["multi_decisions"] == 1
    with pytest.raises(bc.BCError, match="越界"):
        bc.quality_metrics(decisions, [2, 0, 1], majority=majority)


def _gate_metrics(
    *,
    model_accuracy: float = 0.60,
    baseline_accuracy: float = 0.55,
    endphase_teacher: float = 0.30,
    endphase_model: float = 0.35,
    hard: dict | None = None,
    group_model: float | None = None,
    group_baseline: float | None = None,
) -> dict:
    group_model = model_accuracy if group_model is None else group_model
    group_baseline = baseline_accuracy if group_baseline is None else group_baseline

    def row(accuracy: float, base: float) -> dict:
        return {
            "decisions": 10,
            "single_decisions": 0,
            "multi_decisions": 10,
            "correct": int(accuracy * 10),
            "accuracy": accuracy,
            "baselines": {
                name: {"correct": int(base * 10), "accuracy": base}
                for name in ("random_legal", "always_end", "group_majority", "global_majority")
            },
            "endphase": {
                "teacher_count": int(endphase_teacher * 10),
                "teacher_rate": endphase_teacher,
                "model_count": int(endphase_model * 10),
                "model_rate": endphase_model,
                "population": "multi_candidate",
            },
            "endphase_all": {
                "teacher_count": int(endphase_teacher * 10),
                "teacher_rate": endphase_teacher,
                "model_count": int(endphase_model * 10),
                "model_rate": endphase_model,
                "population": "all_decisions",
            },
            "target_selection": {"decisions": 0, "correct": 0, "accuracy": None},
        }

    return {
        "schema_version": 1,
        "decisions_total": 10,
        "single_decisions": 0,
        "multi_decisions": 10,
        "overall": row(model_accuracy, baseline_accuracy),
        "groups": {
            "seat": {name: row(group_model, group_baseline) for name in ("0", "1", "2")},
            "role": {name: row(group_model, group_baseline) for name in ("landlord", "farmer")},
            "position": {name: row(group_model, group_baseline) for name in ("landlord", "first_farmer", "second_farmer")},
        },
        "hard_checks": hard
        if hard is not None
        else {"illegal_actions": 0, "unmapped_teacher": 0, "leakage": 0},
    }


def test_bc_quality_gate_uses_5pp_overall_and_per_seat_role_baselines() -> None:
    passing = _gate_metrics()
    assert bc.bc_quality_gate(passing)["passed"] is True
    below = _gate_metrics(model_accuracy=0.599)
    assert bc.bc_quality_gate(below)["passed"] is False
    group_below = _gate_metrics(group_model=0.54, group_baseline=0.55)
    assert bc.bc_quality_gate(group_below)["passed"] is False
    endphase_above = _gate_metrics(endphase_model=0.351, endphase_teacher=0.30)
    assert bc.bc_quality_gate(endphase_above)["passed"] is False
    hard = _gate_metrics(hard={"illegal_actions": 1, "unmapped_teacher": 0, "leakage": 0})
    assert bc.bc_quality_gate(hard)["passed"] is False


def test_bc_plus_gate_does_not_require_majority_but_requires_non_degeneration() -> None:
    metrics = _gate_metrics(
        model_accuracy=0.42,
        baseline_accuracy=0.99,
        endphase_teacher=0.30,
        endphase_model=0.35,
    )
    # 随机 / 总是结束的基线都低于模型，多数类 0.99 高但 BC+ 不要求它。
    metrics["overall"]["baselines"]["random_legal"]["accuracy"] = 0.40
    metrics["overall"]["baselines"]["always_end"]["accuracy"] = 0.41
    assert bc.bc_plus_quality_gate(metrics)["passed"] is True
    metrics["overall"]["accuracy"] = 0.41
    assert bc.bc_plus_quality_gate(metrics)["passed"] is False
    metrics = _gate_metrics(endphase_model=0.351, endphase_teacher=0.30)
    metrics["overall"]["baselines"]["random_legal"]["accuracy"] = 0.4
    metrics["overall"]["baselines"]["always_end"]["accuracy"] = 0.4
    assert bc.bc_plus_quality_gate(metrics)["passed"] is False


# ---------------------------------------------------------------------------
# 配对 / guardrail
# ---------------------------------------------------------------------------


def test_guardrail_formula_boundary_weak_and_error_not_draw() -> None:
    triggered = bc.guardrail_decision({"mean_pp": -2.0, "ci95_pp": [-5.0, -0.1]})
    assert triggered["status"] == "guardrail_triggered" and triggered["triggered"] is True
    boundary = bc.guardrail_decision({"mean_pp": -2.0, "ci95_pp": [-5.0, 0.0]})
    assert boundary["status"] == "control_weak" and boundary["triggered"] is False
    weak = bc.guardrail_decision({"mean_pp": -1.0, "ci95_pp": [-3.0, 0.2]})
    assert weak["status"] == "control_weak"
    ok = bc.guardrail_decision({"mean_pp": 0.5, "ci95_pp": [-1.0, 2.0]})
    assert ok["status"] == "not_triggered"
    assert bc.outcome_to_win_indicator("win") == 1
    assert bc.outcome_to_win_indicator("loss") == 0
    assert bc.outcome_to_win_indicator("draw") == 0
    with pytest.raises(bc.BCError, match="不能当平局"):
        bc.outcome_to_win_indicator("error")
    with pytest.raises(bc.BCError):
        bc.outcome_to_win_indicator("unfinished")


def test_reference_summary_is_paired_and_reports_draws_as_zero() -> None:
    rows = [
        {"v16": "loss", "bc": "win", "bc_plus": "win", "role": "landlord", "position": "landlord"},
        {"v16": "loss", "bc": "win", "bc_plus": "loss", "role": "landlord", "position": "landlord"},
        {"v16": "draw", "bc": "loss", "bc_plus": "draw", "role": "farmer", "position": "first_farmer"},
        {"v16": "win", "bc": "win", "bc_plus": "win", "role": "farmer", "position": "second_farmer"},
    ]
    summary = bc.reference_summary(rows, resamples=100, seed=1)
    assert summary["n_deals"] == 4
    assert summary["comparisons"]["bc_minus_v16"]["n"] == 4
    assert summary["outcome_counts"]["v16"] == {"draw": 1, "loss": 2, "win": 1}
    assert summary["groups"]["role"]["landlord"]["n"] == 2
    assert summary["comparisons"]["bc_plus_minus_bc"]["mean_pp"] == -25.0
    with pytest.raises(bc.BCError, match="不能当平局"):
        bc.reference_summary(
            [{"v16": "error", "bc": "win", "bc_plus": "win", "role": "landlord", "position": "landlord"}],
            resamples=10,
        )


# ---------------------------------------------------------------------------
# 采集循环（一个 seed 0 非登记批烟雾局；不读 .scratch）
# ---------------------------------------------------------------------------


def test_collect_game_records_valid_teacher_mappings_on_one_v16_game() -> None:
    version = load_version("ai-v16")
    spec = GameSpec(seed=0, game_index=0, split="train", split_index=0, learning_seat=0)
    decisions, game = collect.collect_game(
        spec,
        teacher_version=version,
        environment={"mode": "test"},
    )
    assert decisions, "学习座位必须有 PLAY_PHASE 决策"
    for record in decisions:
        info = validate_decision_record(record)
        assert info.learning_seat == 0 and info.role in {"landlord", "farmer"}
        assert record["teacher"]["mapping_ok"] is True
    assert game["learning_decisions"] == len(decisions)
    assert game["error"] is None
    assert game["outcome"]["result"] in {"winner", "draw"}
    validate_game_record(game)


def test_decision_record_policy_must_match_collection_policy() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    snapshot, pool = _snapshot(0, hands=((slash,), (), ()))
    spec = GameSpec(seed=0, game_index=0, split="train", split_index=0, learning_seat=0)
    candidate = snapshot["body"]["candidates"][0]
    decision = build_decision_record(
        spec=spec,
        decision_index=0,
        snapshot=snapshot,
        teacher_index=0,
        teacher_key=_snapshot_candidate_identity(snapshot, 0),
        teacher_action=candidate,
        mapping_via="direct",
        candidate_count=len(pool),
        role=whiteboard_facts(0)["seat_roles"][0],
        position=whiteboard_facts(0)["seat_positions"][0],
    )
    validate_decision_record(decision, expected_same_face_policy="strict")
    with pytest.raises(RecordError, match="same_face_policy"):
        validate_decision_record(decision, expected_same_face_policy="semantic-v1")


def test_model_side_stages_reject_strict_collection_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_path = tmp_path / "run"
    collection = run_path / "collection"
    collection.mkdir(parents=True)
    (collection / "manifest.json").write_text("{}", encoding="utf-8")
    manifest = {
        "same_face_policy": "strict",
        "environment": {"same_face_policy": "strict"},
    }
    monkeypatch.setattr(bc, "load_collection_manifest", lambda _collection: manifest)
    monkeypatch.setattr(bc, "validate_collection_manifest", lambda _manifest: None)
    ledger_root = tmp_path / "ledger"
    for call in (
        lambda: bc.build_feature_caches(
            run_path, ledger_root=ledger_root, collection_manifest=manifest
        ),
        lambda: bc.train_bc_and_bc_plus(run_path, ledger_root=ledger_root),
        lambda: bc.evaluate_quality(run_path, ledger_root=ledger_root),
        lambda: bc.evaluate_reference(run_path, ledger_root=ledger_root),
    ):
        with pytest.raises(bc.BCError, match="semantic-v1"):
            call()
    assert not list(tmp_path.glob("**/attempt-*.json")), "策略不匹配必须在开账前拒绝"


def test_collection_and_model_side_accept_semantic_v2_collection_policy() -> None:
    for policy in ("semantic-v1", "semantic-v2"):
        manifest = {
            "same_face_policy": policy,
            "environment": {"same_face_policy": policy},
        }
        assert collect.collection_same_face_policy(manifest) == policy
        assert bc._model_side_same_face_policy(manifest, stage="test") == policy


def test_quality_report_policy_must_match_collection_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = _quality_chain_fixture(tmp_path, monkeypatch)
    bad = copy.deepcopy(fixture["report"])
    bad["same_face_policy"] = "strict"
    _write_quality_report(fixture, bad)
    with pytest.raises(bc.BCError, match="same_face_policy"):
        bc.validate_quality_report(
            fixture["run_path"], ledger_root=fixture["ledger"].root
        )


def test_reference_worker_requires_semantic_policy(tmp_path: Path) -> None:
    task = {
        "task_id": "reference/00000",
        "seeds": [900_001],
        "models": {
            "bc": {"dir": "synthetic", "sha256": "b" * 64},
            "bc_plus": {"dir": "synthetic", "sha256": "p" * 64},
        },
        "code_commit": "synthetic",
        "environment": {},
        "same_face_policy": "strict",
        "stop_file": str(tmp_path / "stop.flag"),
    }
    result = bc.reference_chunk_task(task)
    assert result["status"] == "failed"
    assert "semantic-v1" in str(result["error"])
    missing = copy.deepcopy(task)
    missing.pop("same_face_policy")
    with pytest.raises(CandidateError, match="same_face_policy"):
        bc.reference_chunk_task(missing)


def test_quality_execution_identity_does_not_add_policy_key() -> None:
    identity = bc._quality_execution_identity(
        {
            "collection_sha": "c" * 64,
            "quality_split": {"seed_sha256": "s" * 64},
            "bc_weights_sha256": "b" * 64,
            "bc_plus_weights_sha256": "p" * 64,
            "bc_training_sha256": "x" * 64,
            "bc_plus_training_sha256": "y" * 64,
            "train_cache_sha": "t" * 64,
            "val_cache_sha": "v" * 64,
            "schedule_sha": "q" * 64,
        }
    )
    assert "same_face_policy" not in identity


# ---------------------------------------------------------------------------
# 采集片事件流（用小型假计划验证顺序 / 计数；不读 12k）
# ---------------------------------------------------------------------------


def test_iter_split_events_validates_record_order_and_shard_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    slash = cards_of_type(PACK, "slash")[0]
    snapshot, pool = _snapshot(0, hands=((slash,), (), ()))
    spec = GameSpec(seed=0, game_index=0, split="train", split_index=0, learning_seat=0)
    candidate = snapshot["body"]["candidates"][0]
    decision = build_decision_record(
        spec=spec,
        decision_index=0,
        snapshot=snapshot,
        teacher_index=0,
        teacher_key=_snapshot_candidate_identity(snapshot, 0),
        teacher_action=candidate,
        mapping_via="direct",
        candidate_count=len(pool),
        role=whiteboard_facts(0)["seat_roles"][0],
        position=whiteboard_facts(0)["seat_positions"][0],
    )
    facts = whiteboard_facts(0)
    outcome = outcome_record(
        SimpleNamespace(result="winner", winners=(0,), side="enemy", reason="peasants_dead")
    )
    game = build_game_record(
        spec=spec,
        whiteboard=facts["whiteboard"],
        seat_roles=facts["seat_roles"],
        seat_positions=facts["seat_positions"],
        outcome=outcome,
        learning_decisions=1,
        queries_by_kind={"PLAY_PHASE": 1},
        wall_seconds=0.0,
    )
    validate_game_record(game)
    collection_dir = tmp_path / "collection"
    shard_path = collection_dir / "snapshots" / "train" / "shard-00000.jsonl"
    shard_path.parent.mkdir(parents=True)
    shard_path.write_text(
        "".join(
            storage.canonical_json(record) + "\n"
            for record in (game, decision)
        ),
        encoding="utf-8",
    )
    tiny_game = collect.GameSpec(
        seed=0, game_index=0, split="train", split_index=0, learning_seat=0
    )
    tiny_shard = ShardSpec(
        split="train",
        shard_index=0,
        path="snapshots/train/shard-00000.jsonl",
        games=(tiny_game,),
    )
    tiny_split = SplitSpec(
        name="train", seeds=(0,), games=(tiny_game,), shards=(tiny_shard,)
    )
    tiny_plan = CollectionPlan(
        batch_name="neural-bc-1",
        batch_deals=1,
        batch_sha256="x",
        shard_games=250,
        splits={"train": tiny_split},
    )
    monkeypatch.setattr(bc, "build_collection_plan", lambda **_kwargs: tiny_plan)
    manifest = {
        "shard_games": 250,
        "same_face_policy": "strict",
        "environment": {"same_face_policy": "strict"},
        "splits": {
            "train": {
                "shards": [
                    {
                        "split": "train",
                        "shard_index": 0,
                        "path": "snapshots/train/shard-00000.jsonl",
                        "games": 1,
                        "decisions": 1,
                        "candidates": len(pool),
                        "first_game_index": 0,
                        "last_game_index": 0,
                    }
                ]
            }
        },
    }
    events = list(bc.iter_split_events(collection_dir, manifest, "train"))
    assert [event.kind for event in events] == ["game", "decision"]
    assert events[0].game.learning_decisions == 1
    assert events[1].decision is not None
    assert events[1].record is not None
    bad = copy.deepcopy(manifest)
    bad["splits"]["train"]["shards"][0]["decisions"] = 2
    with pytest.raises(bc.BCError, match="片级计数不符"):
        list(bc.iter_split_events(collection_dir, bad, "train"))


def test_quality_baseline_rows_use_seat_zero_and_reject_errors() -> None:
    info = GameRecordInfo(
        game_seed=11,
        game_index=11_000,
        split="quality",
        split_index=0,
        learning_seat=2,
        role="farmer",
        position="second_farmer",
        landlord_seat=0,
        seat_roles=("landlord", "farmer", "farmer"),
        seat_positions=("landlord", "first_farmer", "second_farmer"),
        seat_outcomes=("win", "loss", "loss"),
        learning_decisions=0,
    )
    rows = bc.quality_baseline_rows([info], [11])
    assert rows == [
        {
            "deal_index": 0,
            "game_seed": 11,
            "game_index": 11_000,
            "split_index": 0,
            "focus_seat": 0,
            "role": "landlord",
            "position": "landlord",
            "seat_outcomes": ["win", "loss", "loss"],
            "v16": "win",
        }
    ]
    with pytest.raises(bc.BCError, match="种子数"):
        bc.quality_baseline_rows([info], [11, 12])


# ---------------------------------------------------------------------------
# 票 03 返工：执行账本 / guard / 有界派发 / 停止边界（合成夹具，不用正式种子）
# ---------------------------------------------------------------------------


class _ThreadProcessExecutor:
    """测试用 ProcessPoolExecutor 替身：线程执行，保留同一份有界派发逻辑。"""

    def __init__(self, *, max_workers: int = 1, mp_context: Any = None, **_kwargs: Any) -> None:
        self._pool = ThreadPoolExecutor(max_workers=max_workers)

    def __enter__(self) -> "_ThreadProcessExecutor":
        return self

    def __exit__(self, *_exc: object) -> None:
        self._pool.shutdown(wait=True)

    def submit(self, fn: Any, /, *args: Any, **kwargs: Any) -> Any:
        return self._pool.submit(fn, *args, **kwargs)


def test_aux_schedule_revalidates_frozen_fields() -> None:
    schedule = bc.build_aux_schedule(600)
    for field, value in (
        ("seed_text", "tampered"),
        ("batch_size", 128),
        ("weights", [0.2] + schedule["weights"][1:]),
        ("order", list(reversed(schedule["order"]))),
    ):
        bad = copy.deepcopy(schedule)
        bad[field] = value
        if field == "order":
            bad["order_sha256"] = hashlib.sha256(
                storage.canonical_json(value).encode()
            ).hexdigest()
        with pytest.raises(bc.BCError, match="冻结参数|字段"):
            bc.validate_aux_schedule(bad)
    extra = copy.deepcopy(schedule)
    extra["unexpected"] = 1
    with pytest.raises(bc.BCError, match="字段"):
        bc.validate_aux_schedule(extra)


def test_candidate_mask_bytes_are_strict_binary() -> None:
    assert bc.validate_candidate_mask_bytes(b"\x01\x01", expected_length=2) == (True, True)
    with pytest.raises(bc.BCError, match="0/1"):
        bc.validate_candidate_mask_bytes(b"\x01\x02", expected_length=2)
    with pytest.raises(bc.BCError, match="合法候选"):
        bc.validate_candidate_mask_bytes(b"\x01\x00", expected_length=2)
    with pytest.raises(bc.BCError, match="长度"):
        bc.validate_candidate_mask_bytes(b"\x01", expected_length=2)


def test_outcome_contract_rejects_bad_seats_and_draw_reason() -> None:
    valid = SimpleNamespace(result="winner", winners=(0,), side="enemy", reason="peasants_dead")
    assert outcome_record(valid)["winners"] == [0]
    with pytest.raises(collect.CollectionError, match="1 个获胜座位"):
        outcome_record(
            SimpleNamespace(
                result="winner", winners=(0, 1, 2), side="enemy", reason="peasants_dead"
            )
        )
    with pytest.raises(collect.CollectionError, match="获胜阵营"):
        outcome_record(
            SimpleNamespace(result="draw", winners=(), side="ally", reason="landlord_dead")
        )
    with pytest.raises(collect.CollectionError, match="reason 不在闭集"):
        outcome_record(
            SimpleNamespace(result="draw", winners=(), side=None, reason="landlord_dead")
        )
    with pytest.raises(collect.CollectionError, match="reason 与 side"):
        outcome_record(
            SimpleNamespace(result="winner", winners=(0,), side="enemy", reason="landlord_dead")
        )


def _valid_seed0_game_record() -> dict[str, Any]:
    facts = whiteboard_facts(0)
    spec = GameSpec(seed=0, game_index=0, split="train", split_index=0, learning_seat=0)
    outcome = outcome_record(
        SimpleNamespace(result="winner", winners=(0,), side="enemy", reason="peasants_dead")
    )
    return build_game_record(
        spec=spec,
        whiteboard=facts["whiteboard"],
        seat_roles=facts["seat_roles"],
        seat_positions=facts["seat_positions"],
        outcome=outcome,
        learning_decisions=1,
        queries_by_kind={"PLAY_PHASE": 1},
        wall_seconds=0.0,
    )


def test_game_record_rejects_three_winners_and_draw_side() -> None:
    valid = _valid_seed0_game_record()
    validate_game_record(valid)
    three = copy.deepcopy(valid)
    three["outcome"]["winners"] = [0, 1, 2]
    three["outcome"]["seat_outcomes"] = ["win", "win", "win"]
    with pytest.raises(collect.RecordError, match="winners / reason"):
        validate_game_record(three)
    draw_side = copy.deepcopy(valid)
    draw_side["outcome"] = {
        "result": "draw",
        "winners": [],
        "side": "ally",
        "reason": "landlord_dead",
        "seat_outcomes": ["draw", "draw", "draw"],
    }
    with pytest.raises(collect.RecordError, match="draw 终局不能带获胜阵营"):
        validate_game_record(draw_side)
    draw_reason = copy.deepcopy(valid)
    draw_reason["outcome"] = {
        "result": "draw",
        "winners": [],
        "side": None,
        "reason": "landlord_dead",
        "seat_outcomes": ["draw", "draw", "draw"],
    }
    with pytest.raises(collect.RecordError, match="reason 不在闭集"):
        validate_game_record(draw_reason)


def test_execution_ledger_blocks_duplicate_and_records_rerun_attempts(tmp_path: Path) -> None:
    ledger = storage.ExecutionLedger(tmp_path / "ledger")
    identity = {"batch": "synthetic-batch", "seed_sha256": "x" * 64}
    handle = ledger.begin(
        identity=identity,
        stage="collect",
        run_name="run-a",
        run_dir=tmp_path / "run-a",
        planned_seconds=10,
        cap_seconds=20,
    )
    with pytest.raises(storage.ExecutionLockError):
        ledger.begin(
            identity=identity,
            stage="collect",
            run_name="run-b",
            run_dir=tmp_path / "run-b",
            planned_seconds=10,
            cap_seconds=20,
        )
    ledger.update(handle, wall_seconds=3.0, games_completed=7)
    ledger.finish(handle, status="failed", wall_seconds=4.0, games_completed=9, error="synthetic")
    with pytest.raises(storage.DuplicateExecutionError, match="更换 run-name"):
        ledger.begin(
            identity=identity,
            stage="collect",
            run_name="run-b",
            run_dir=tmp_path / "run-b",
            planned_seconds=10,
            cap_seconds=20,
        )
    with pytest.raises(storage.ExecutionLedgerError, match="rerun_reason"):
        ledger.begin(
            identity=identity,
            stage="collect",
            run_name="run-b",
            run_dir=tmp_path / "run-b",
            planned_seconds=10,
            cap_seconds=20,
            allow_rerun=True,
        )
    rerun = ledger.begin(
        identity=identity,
        stage="collect",
        run_name="run-b",
        run_dir=tmp_path / "run-b",
        planned_seconds=10,
        cap_seconds=20,
        allow_rerun=True,
        rerun_reason="user authorized retry",
    )
    assert rerun.attempt == 2
    assert rerun.record["authorized_rerun"] is True
    records = ledger.attempt_records()
    assert len(records) == 2
    assert records[0][1]["status"] == "failed"
    assert records[0][1]["games_completed"] == 9
    assert ledger.committed_seconds() == 4.0
    ledger.finish(rerun, status="completed", wall_seconds=2.0, games_completed=10)


def test_runtime_guard_stage_cap_global_budget_and_memory(tmp_path: Path) -> None:
    class FakeClock:
        now = 0.0

        def __call__(self) -> float:
            return self.now

    ledger = storage.ExecutionLedger(tmp_path / "ledger")
    handle = ledger.begin(
        identity={"test": "guard-cap"},
        stage="train",
        run_name="synthetic",
        run_dir=tmp_path,
        planned_seconds=100,
        cap_seconds=150,
    )
    clock = FakeClock()
    guard = storage.RuntimeGuard(
        ledger,
        handle,
        stage="train",
        planned_seconds=100,
        cap_seconds=150,
        planned_remaining_seconds=0,
        clock=clock,
        memory_reader=lambda: 100.0,
    )
    guard.check(completed=0, total=1, label="start")
    guard.begin_work()
    clock.now = 100.0
    with pytest.raises(storage.BudgetError, match="安全上限"):
        guard.check(completed=4, total=10, label="slow")
    ledger.finish(handle, status="failed", wall_seconds=100, error="cap")

    prior = ledger.begin(
        identity={"test": "prior"},
        stage="collect",
        run_name="synthetic",
        run_dir=tmp_path,
        planned_seconds=50,
        cap_seconds=60,
    )
    ledger.finish(prior, status="completed", wall_seconds=90.0)
    clock.now = 0.0
    handle2 = ledger.begin(
        identity={"test": "guard-global"},
        stage="reference",
        run_name="synthetic",
        run_dir=tmp_path,
        planned_seconds=5,
        cap_seconds=50,
    )
    guard2 = storage.RuntimeGuard(
        ledger,
        handle2,
        stage="reference",
        planned_seconds=5,
        cap_seconds=50,
        planned_remaining_seconds=0,
        clock=clock,
        memory_reader=lambda: 100.0,
        total_budget_seconds=100.0,
    )
    guard2.begin_work()
    with pytest.raises(storage.BudgetError, match="24h"):
        guard2.check(completed=0, total=1, label="global")
    ledger.finish(handle2, status="failed", wall_seconds=1.0, error="global")

    handle3 = ledger.begin(
        identity={"test": "guard-memory"},
        stage="quality",
        run_name="synthetic",
        run_dir=tmp_path,
        planned_seconds=5,
        cap_seconds=50,
    )
    guard3 = storage.RuntimeGuard(
        ledger,
        handle3,
        stage="quality",
        planned_seconds=5,
        cap_seconds=50,
        planned_remaining_seconds=0,
        clock=clock,
        memory_reader=lambda: 4096.0,
        parent_memory_limit_mib=1024.0,
    )
    with pytest.raises(storage.MemoryLimitError, match="parent"):
        guard3.check(completed=0, total=1, label="memory")
    ledger.finish(handle3, status="failed", wall_seconds=1.0, error="memory")


def test_runtime_guard_overhead_warmup_inflight_and_true_overlimit(tmp_path: Path) -> None:
    class FakeClock:
        now = 0.0

        def __call__(self) -> float:
            return self.now

    ledger = storage.ExecutionLedger(tmp_path / "ledger")
    clock = FakeClock()

    def make_guard(
        identity: str,
        stage: str,
        planned: float,
        cap: float,
        overhead: float,
        total: float,
    ):
        handle = ledger.begin(
            identity={"test": identity},
            stage=stage,
            run_name="synthetic",
            run_dir=tmp_path,
            planned_seconds=planned,
            cap_seconds=cap,
        )
        guard = storage.RuntimeGuard(
            ledger,
            handle,
            stage=stage,
            planned_seconds=planned,
            cap_seconds=cap,
            planned_overhead_seconds=overhead,
            planned_remaining_seconds=0,
            clock=clock,
            memory_reader=lambda: 100.0,
        )
        guard.check(completed=0, total=total, label="start")
        return handle, guard

    clock.now = 0.0
    handle, guard = make_guard("collect-overhead", "collect", 4202.0, 8404.0, 60.0, 12000)
    clock.now = 60.0
    guard.begin_work()
    clock.now = 240.0
    first = guard.check(
        completed=250,
        total=12000,
        label="first-shard",
        in_flight_units=1750,
        warmup=True,
    )
    assert first["warmup"] is True
    assert first["effective_completed_units"] == 1125.0
    assert first["predicted_stage_seconds"] <= 4202.01 < 8404.0
    clock.now = 250.0
    first_round = guard.check(
        completed=2000,
        total=12000,
        label="first-round",
        warmup=False,
    )
    assert first_round["predicted_stage_seconds"] < 8404.0
    ledger.finish(handle, status="completed", wall_seconds=250.0)

    clock.now = 0.0
    handle, guard = make_guard("reference-overhead", "reference", 941.0, 1882.0, 120.0, 1000)
    clock.now = 58.0
    prework = guard.check(completed=0, total=1000, label="quality-revalidation")
    assert prework["predicted_stage_seconds"] <= 941.01
    guard.begin_work()
    clock.now = 90.0
    first_batch = guard.check(
        completed=25,
        total=1000,
        label="first-batch",
        in_flight_units=175,
        warmup=True,
    )
    assert first_batch["effective_completed_units"] == 112.5
    assert first_batch["predicted_stage_seconds"] < 1882.0
    ledger.finish(handle, status="completed", wall_seconds=90.0)

    clock.now = 0.0
    handle, guard = make_guard("cache-overhead", "build-cache", 548.0, 1371.0, 120.0, 310000)
    clock.now = 15.0
    guard.begin_work()
    clock.now = 24.0
    first_rows = guard.check(
        completed=5000,
        total=310000,
        label="first-5000",
        warmup=False,
    )
    assert first_rows["predicted_stage_seconds"] < 1371.0
    ledger.finish(handle, status="completed", wall_seconds=24.0)

    clock.now = 0.0
    handle, guard = make_guard("collect-slow", "collect", 4202.0, 8404.0, 60.0, 12000)
    clock.now = 60.0
    guard.begin_work()
    clock.now = 1860.0
    with pytest.raises(storage.BudgetError, match="安全上限"):
        guard.check(completed=2000, total=12000, label="slow", warmup=False)
    ledger.finish(handle, status="failed", wall_seconds=1860.0, error="slow")

    clock.now = 0.0
    handle, guard = make_guard("collect-warmup-hard", "collect", 4202.0, 8404.0, 60.0, 12000)
    clock.now = 60.0
    guard.begin_work()
    clock.now = 8405.0
    with pytest.raises(storage.BudgetError, match="实际累计"):
        guard.check(completed=0, total=12000, label="warmup-hard", warmup=True)
    ledger.finish(handle, status="failed", wall_seconds=8405.0, error="warmup-hard")


def test_run_bounded_tasks_stops_dispatch_and_poll_guard(tmp_path: Path) -> None:
    tasks = [{"task_id": str(i)} for i in range(20)]

    def task_fn(task: dict[str, Any]) -> dict[str, Any]:
        if task["task_id"] == "0":
            return {
                "status": "failed",
                "task_id": "0",
                "error": "synthetic",
                "games_started": 2,
                "games_completed": 1,
                "elapsed_seconds": 0.01,
                "peak_rss_mib": 1.0,
            }
        time.sleep(0.05)
        return {
            "status": "complete",
            "task_id": task["task_id"],
            "games_started": 1,
            "games_completed": 1,
            "elapsed_seconds": 0.05,
            "peak_rss_mib": 1.0,
        }

    with ThreadPoolExecutor(max_workers=4) as pool:
        result = collect.run_bounded_tasks(
            tasks,
            executor=pool,
            task_fn=task_fn,
            max_in_flight=4,
            stop_file=tmp_path / "stop.flag",
        )
    assert result["tasks_submitted"] == 4
    assert result["tasks_not_submitted"] == 16
    assert result["tasks_failed"] == 1
    assert result["stop_requested"] is True
    assert result["results"][0]["games_completed"] == 1
    assert not (tmp_path / "stop.flag").exists()

    def slow(task: dict[str, Any]) -> dict[str, Any]:
        time.sleep(0.2)
        return {"status": "complete", "task_id": task["task_id"]}

    def bad_poll() -> None:
        raise storage.BudgetError("synthetic poll")

    with ThreadPoolExecutor(max_workers=2) as pool:
        result2 = collect.run_bounded_tasks(
            tasks,
            executor=pool,
            task_fn=slow,
            max_in_flight=2,
            stop_file=tmp_path / "stop2.flag",
            poll=bad_poll,
            poll_interval=0.01,
        )
    assert result2["stop_requested"] is True
    assert any(item.get("task_id") == "guard" for item in result2["errors"])
    assert result2["tasks_not_submitted"] >= 1


class _RefillFailingExecutor:
    """首项成功、第二项 submit 抛错；用于复现补发失败路径。"""

    def __init__(self) -> None:
        self.calls = 0

    def submit(self, _fn: Any, task: Mapping[str, Any]) -> Any:
        self.calls += 1
        if self.calls == 1:
            future: Future[Any] = Future()
            future.set_result(
                {
                    "status": "complete",
                    "task_id": task["task_id"],
                    "games_completed": 0,
                    "games_started": 0,
                    "elapsed_seconds": 0.0,
                    "peak_rss_mib": 0.0,
                }
            )
            return future
        raise RuntimeError("refill submit failed")


def _refill_failure_child(queue: Any, stop_file: str) -> None:
    def task_fn(task: dict[str, Any]) -> dict[str, Any]:
        return {"status": "complete", "task_id": task["task_id"]}

    tasks = [{"task_id": str(index)} for index in range(3)]
    try:
        result = collect.run_bounded_tasks(
            tasks,
            executor=_RefillFailingExecutor(),
            task_fn=task_fn,
            max_in_flight=1,
            stop_file=stop_file,
        )
        queue.put(
            {
                "ok": True,
                "tasks_total": result["tasks_total"],
                "tasks_submitted": result["tasks_submitted"],
                "tasks_not_submitted": result["tasks_not_submitted"],
                "errors": result["errors"],
            }
        )
    except BaseException as error:  # noqa: BLE001 - 子进程必须回报
        queue.put({"ok": False, "error": f"{type(error).__name__}: {error}"})


def test_run_bounded_tasks_refill_submit_failure_does_not_hang(tmp_path: Path) -> None:
    context = multiprocessing.get_context("fork")
    queue = context.Queue()
    stop_file = tmp_path / "stop.flag"
    process = context.Process(
        target=_refill_failure_child, args=(queue, str(stop_file))
    )
    process.start()
    process.join(5.0)
    if process.is_alive():
        process.terminate()
        process.join()
        pytest.fail("补发任务 submit 失败后调度器未退出（死循环）")
    assert process.exitcode == 0
    result = queue.get(timeout=1.0)
    assert result["ok"] is True
    assert result["tasks_total"] == 3
    assert result["tasks_submitted"] == 1
    assert result["tasks_not_submitted"] == 2
    assert any(
        item.get("task_id") == "1"
        and "派发失败" in str(item.get("error"))
        for item in result["errors"]
    )
    assert not stop_file.exists()


def test_run_bounded_tasks_tracks_inflight_state(tmp_path: Path) -> None:
    tasks = [
        {"task_id": str(index), "work_units": index + 1}
        for index in range(4)
    ]
    state: dict[str, Any] = {}
    observed: list[tuple[int, float, int]] = []

    def task_fn(task: dict[str, Any]) -> dict[str, Any]:
        time.sleep(0.02)
        return {
            "status": "complete",
            "task_id": task["task_id"],
            "games_completed": 0,
        }

    def on_result(_result: Mapping[str, Any]) -> None:
        observed.append(
            (
                int(state["tasks_in_flight"]),
                float(state["units_in_flight"]),
                int(state["tasks_completed"]),
            )
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        result = collect.run_bounded_tasks(
            tasks,
            executor=pool,
            task_fn=task_fn,
            max_in_flight=2,
            stop_file=tmp_path / "stop.flag",
            on_result=on_result,
            in_flight_state=state,
        )
    assert result["tasks_completed"] == 4
    assert result["tasks_submitted"] == 4
    assert state["tasks_completed"] == 4
    assert state["tasks_in_flight"] == 0
    assert state["units_in_flight"] == 0.0
    assert any(inflight == 1 for inflight, _units, _completed in observed)
    assert all(units >= 0.0 for _inflight, units, _completed in observed)


def test_collect_dataset_fault_injection_stops_dispatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    monkeypatch.setattr(collect, "ProcessPoolExecutor", _ThreadProcessExecutor)
    monkeypatch.setattr(
        collect, "_teacher_version_for", lambda _ref: SimpleNamespace(commit="synthetic")
    )
    monkeypatch.setattr(
        collect.storage,
        "require_free_space",
        lambda *_args, **_kwargs: {"path": str(runs), "available_bytes": 10**12},
    )

    def fake_shard(task: dict[str, Any]) -> dict[str, Any]:
        shard = task["shard"]
        if shard.split == "train" and shard.shard_index == 0:
            return {
                "status": "failed",
                "task_id": task["task_id"],
                "split": shard.split,
                "shard_index": shard.shard_index,
                "games_started": 2,
                "games_completed": 1,
                "decisions": 1,
                "candidates": 2,
                "elapsed_seconds": 0.01,
                "peak_rss_mib": 1.0,
                "error": "synthetic shard failure",
            }
        time.sleep(0.05)
        return {
            "status": "complete",
            "task_id": task["task_id"],
            "split": shard.split,
            "shard_index": shard.shard_index,
            "games": len(shard.games),
            "games_started": len(shard.games),
            "games_completed": len(shard.games),
            "decisions": 3,
            "candidates": 4,
            "elapsed_seconds": 0.05,
            "peak_rss_mib": 1.0,
        }

    monkeypatch.setattr(collect, "collect_shard", fake_shard)
    with pytest.raises(collect.CollectionError, match="采集失败"):
        collect.collect_dataset(
            runs,
            "synthetic-fault",
            workers=8,
            shard_games=250,
            ledger_root=tmp_path / "ledger",
        )
    failure = json.loads(
        (runs / "synthetic-fault" / "collection" / "failure.json").read_text()
    )
    assert failure["tasks_submitted"] == 8
    assert failure["tasks_not_submitted"] == 40
    assert failure["tasks_failed"] == 1
    assert failure["executed"]["games_completed"] >= 1
    assert any("synthetic shard failure" in str(item.get("error")) for item in failure["errors"])


def test_reference_fault_injection_stops_dispatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run_path = tmp_path / "run"
    run_path.mkdir()
    seeds = tuple(range(900_000, 900_400))
    manifest = {
        "batch": {"name": "synthetic-ref-fault"},
        "same_face_policy": "semantic-v1",
        "environment": {"same_face_policy": "semantic-v1"},
        "splits": {
            "quality": {
                "seeds": list(seeds),
                "seed_sha256": "q" * 64,
                "decisions": 800,
                "games": len(seeds),
            }
        },
    }
    monkeypatch.setattr(bc, "load_collection_manifest", lambda _collection: manifest)
    monkeypatch.setattr(
        bc, "load_version", lambda *_args, **_kwargs: SimpleNamespace(commit="synthetic")
    )
    monkeypatch.setattr(bc, "ProcessPoolExecutor", _ThreadProcessExecutor)

    def fake_validate(
        _run_path: Path,
        *,
        progress: Any = None,
        ledger_root: Any = None,
        require_quality_ledger: bool = True,
    ) -> dict[str, Any]:
        return {
            "quality_report": {
                "execution": {"key": "synthetic-quality-key", "attempt": 1},
                "quality_passed": True,
            },
            "bindings": {
                "bc_dir": run_path / "bc" / "model",
                "bc_plus_dir": run_path / "bc-plus" / "model",
                "bc_weights_sha256": "b" * 64,
                "bc_plus_weights_sha256": "p" * 64,
            },
            "baseline_rows": [],
            "baseline": {"source": "synthetic"},
            "quality_report_sha256": "q" * 64,
            "baseline_sha256": "z" * 64,
        }

    def fake_reference_task(task: dict[str, Any]) -> dict[str, Any]:
        if task["task_id"] == "reference/00000":
            return {
                "status": "failed",
                "task_id": task["task_id"],
                "seeds": list(task["seeds"]),
                "results": [],
                "partial_results": [],
                "deals_started": 1,
                "deals_completed": 0,
                "games_started": 1,
                "games_completed": 0,
                "elapsed_seconds": 0.01,
                "peak_rss_mib": 1.0,
                "error": "synthetic reference failure",
            }
        time.sleep(0.05)
        return {
            "status": "complete",
            "task_id": task["task_id"],
            "seeds": list(task["seeds"]),
            "results": [],
            "partial_results": [],
            "deals_started": len(task["seeds"]),
            "deals_completed": len(task["seeds"]),
            "games_started": 2 * len(task["seeds"]),
            "games_completed": 2 * len(task["seeds"]),
            "elapsed_seconds": 0.05,
            "peak_rss_mib": 1.0,
            "error": None,
        }

    monkeypatch.setattr(bc, "validate_quality_report", fake_validate)
    monkeypatch.setattr(bc, "reference_chunk_task", fake_reference_task)
    with pytest.raises(bc.BCError, match="配对参照失败"):
        bc.evaluate_reference(run_path, workers=8, ledger_root=tmp_path / "ledger")
    failure = json.loads((run_path / "reference-failure.json").read_text())
    assert failure["tasks_submitted"] == 8
    assert failure["tasks_not_submitted"] == 8
    assert failure["tasks_failed"] == 1
    assert failure["executed"]["games_completed"] >= 1
    assert failure["quality"]["quality_passed"] is True
    assert any("synthetic reference failure" in str(item.get("error")) for item in failure["errors"])


def test_reference_success_report_includes_strict_outcomes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_path = tmp_path / "run"
    run_path.mkdir()
    seeds = tuple(range(900_000, 900_040))
    manifest = {
        "batch": {"name": "synthetic-ref-success"},
        "same_face_policy": "semantic-v1",
        "environment": {"same_face_policy": "semantic-v1"},
        "splits": {
            "quality": {
                "seeds": list(seeds),
                "seed_sha256": "q" * 64,
                "decisions": 80,
                "games": len(seeds),
            }
        },
    }
    baseline_rows = [
        {
            "deal_index": index,
            "game_seed": seed,
            "game_index": index,
            "split_index": index,
            "focus_seat": 0,
            "role": "landlord",
            "position": "landlord",
            "seat_outcomes": ["win", "loss", "loss"],
            "v16": "win",
        }
        for index, seed in enumerate(seeds)
    ]
    monkeypatch.setattr(bc, "load_collection_manifest", lambda _collection: manifest)
    monkeypatch.setattr(
        bc, "load_version", lambda *_args, **_kwargs: SimpleNamespace(commit="synthetic")
    )
    monkeypatch.setattr(bc, "ProcessPoolExecutor", _ThreadProcessExecutor)
    outcome = {
        "result": "winner",
        "winners": [0],
        "side": "enemy",
        "reason": "peasants_dead",
        "seat_outcomes": ["win", "loss", "loss"],
    }
    monkeypatch.setattr(
        bc,
        "reference_summary",
        lambda rows: {
            "schema_version": bc.REFERENCE_SCHEMA_VERSION,
            "n_deals": len(rows),
            "comparisons": {},
            "guardrail": {
                "status": "not_triggered",
                "triggered": False,
                "mean_pp": 0.0,
                "ci95_upper_pp": 0.0,
                "threshold_pp": -2.0,
                "note": "synthetic",
            },
            "groups": {},
            "outcome_counts": {},
        },
    )

    def fake_validate(
        _run_path: Path,
        *,
        progress: Any = None,
        ledger_root: Any = None,
        require_quality_ledger: bool = True,
    ) -> dict[str, Any]:
        return {
            "quality_report": {
                "execution": {"key": "synthetic-quality-key", "attempt": 1},
                "quality_passed": True,
            },
            "bindings": {
                "bc_dir": run_path / "bc" / "model",
                "bc_plus_dir": run_path / "bc-plus" / "model",
                "bc_weights_sha256": "b" * 64,
                "bc_plus_weights_sha256": "p" * 64,
            },
            "baseline_rows": baseline_rows,
            "baseline": {"source": "synthetic"},
            "quality_report_sha256": "q" * 64,
            "baseline_sha256": "z" * 64,
        }

    def fake_reference_task(task: dict[str, Any]) -> dict[str, Any]:
        rows = [
            {
                "seed": seed,
                "bc": "win",
                "bc_plus": "loss",
                "bc_outcome": outcome,
                "bc_plus_outcome": outcome,
            }
            for seed in task["seeds"]
        ]
        return {
            "status": "complete",
            "task_id": task["task_id"],
            "seeds": list(task["seeds"]),
            "results": rows,
            "partial_results": [],
            "deals_started": len(rows),
            "deals_completed": len(rows),
            "games_started": 2 * len(rows),
            "games_completed": 2 * len(rows),
            "elapsed_seconds": 0.01,
            "peak_rss_mib": 1.0,
            "error": None,
        }

    monkeypatch.setattr(bc, "validate_quality_report", fake_validate)
    monkeypatch.setattr(bc, "reference_chunk_task", fake_reference_task)
    report = bc.evaluate_reference(
        run_path,
        workers=2,
        ledger_root=tmp_path / "ledger",
    )
    assert report["deals"] == len(seeds)
    assert len(report["rows"]) == len(seeds)
    assert all("bc_outcome" in row and "bc_plus_outcome" in row for row in report["rows"])
    assert report["rows"][0]["bc_outcome"]["winners"] == [0]
    assert report["quality"]["quality_passed"] is True
    assert (run_path / "reference" / "results.json").is_file()


def test_collect_shard_failure_and_stop_report_actual_games(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        collect, "_teacher_version_for", lambda _ref: SimpleNamespace(commit="synthetic")
    )

    def make_task(collection_dir: Path, stop_file: Path, path: str) -> dict[str, Any]:
        shard = ShardSpec(
            split="train",
            shard_index=0,
            path=path,
            games=(
                GameSpec(seed=0, game_index=0, split="train", split_index=0, learning_seat=0),
                GameSpec(seed=1, game_index=1, split="train", split_index=1, learning_seat=1),
            ),
        )
        return {
            "task_id": "train/00000",
            "shard": shard,
            "collection_dir": str(collection_dir),
            "teacher_ref": "synthetic",
            "code_commit": "synthetic",
            "environment": {},
            "feature_encoder_sha": FEATURE_ENCODER_SHA,
            "feature_schema_sha": FEATURE_SCHEMA_SHA,
            "policy_version": "synthetic",
            "stop_file": str(stop_file),
        }

    failure_dir = tmp_path / "failure"
    failure_dir.mkdir()
    calls = {"n": 0}

    def failing_game(*_args: Any, **_kwargs: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        calls["n"] += 1
        if calls["n"] == 1:
            return ([{"teacher": {"candidate_count": 2}}], {"game": 1})
        raise RuntimeError("synthetic game failure")

    monkeypatch.setattr(collect, "collect_game", failing_game)
    result = collect.collect_shard(
        make_task(failure_dir, tmp_path / "fail.stop", "snapshots/train/shard-00000.jsonl")
    )
    assert result["status"] == "failed"
    assert result["games_started"] == 2
    assert result["games_completed"] == 1
    assert "synthetic game failure" in str(result["error"])
    assert not (failure_dir / "snapshots" / "train" / "shard-00000.jsonl").exists()

    stop_dir = tmp_path / "stop"
    stop_dir.mkdir()
    stop_file = tmp_path / "stop.flag"

    def stopping_game(*_args: Any, **_kwargs: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        stop_file.write_text("stop\n", encoding="utf-8")
        return ([{"teacher": {"candidate_count": 2}}], {"game": 2})

    monkeypatch.setattr(collect, "collect_game", stopping_game)
    result2 = collect.collect_shard(
        make_task(stop_dir, stop_file, "snapshots/train/shard-00001.jsonl")
    )
    assert result2["status"] == "stopped"
    assert result2["games_started"] == 1
    assert result2["games_completed"] == 1
    assert not (stop_dir / "snapshots" / "train" / "shard-00001.jsonl").exists()


@pytest.mark.parametrize("policy", ("semantic-v1", "semantic-v2"))
def test_reference_worker_stops_between_arms_and_reports_partial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, policy: str
) -> None:
    stop_file = tmp_path / "stop.flag"
    facts = collect.whiteboard_facts(900_001)
    outcome = SimpleNamespace(
        result="winner",
        winners=(facts["landlord_seat"],),
        side="enemy",
        reason="peasants_dead",
    )
    monkeypatch.setattr(bc, "_reference_model", lambda *_args, **_kwargs: object())

    class FakeSession:
        def __init__(self, **_kwargs: Any) -> None:
            self.engine = SimpleNamespace(pending_outcome=outcome)

        def run(self) -> SimpleNamespace:
            stop_file.write_text("stop\n")
            return SimpleNamespace(policy_errors=[], fallback_to_v16=False)

    monkeypatch.setattr(bc, "LearningSession", FakeSession)
    task = {
        "task_id": "reference/00000",
        "seeds": [900_001],
        "models": {
            "bc": {"dir": "synthetic", "sha256": "b" * 64},
            "bc_plus": {"dir": "synthetic", "sha256": "p" * 64},
        },
        "code_commit": "synthetic",
        "environment": {},
        "same_face_policy": policy,
        "stop_file": str(stop_file),
    }
    result = bc.reference_chunk_task(task)
    expected_label = "win" if facts["landlord_seat"] == 0 else "loss"
    assert result["status"] == "stopped"
    assert result["games_started"] == 1
    assert result["games_completed"] == 1
    assert result["deals_started"] == 1
    assert result["deals_completed"] == 0
    assert result["results"] == []
    assert len(result["partial_results"]) == 1
    partial = result["partial_results"][0]
    assert partial["bc"] == expected_label
    assert partial["bc_outcome"]["result"] == "winner"
    assert partial["bc_outcome"]["winners"] == [facts["landlord_seat"]]


def test_reference_worker_rejects_malformed_terminal_outcomes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    facts = collect.whiteboard_facts(900_001)
    landlord = facts["landlord_seat"]
    farmers = [
        seat for seat, side in enumerate(facts["whiteboard"]["sides"]) if side == "ally"
    ]
    malformed = [
        (
            SimpleNamespace(result="draw", winners=(), side="ally", reason="error"),
            "draw 终局不能带获胜阵营",
        ),
        (
            SimpleNamespace(
                result="winner",
                winners=(0, 1, 2),
                side="enemy",
                reason="peasants_dead",
            ),
            "1 个获胜座位",
        ),
        (
            SimpleNamespace(
                result="winner",
                winners=tuple(sorted((landlord, farmers[0]))),
                side="ally",
                reason="landlord_dead",
            ),
            "农民胜的 winners / reason",
        ),
    ]
    monkeypatch.setattr(bc, "_reference_model", lambda *_args, **_kwargs: object())
    task = {
        "task_id": "reference/00000",
        "seeds": [900_001],
        "models": {
            "bc": {"dir": "synthetic", "sha256": "b" * 64},
            "bc_plus": {"dir": "synthetic", "sha256": "p" * 64},
        },
        "code_commit": "synthetic",
        "environment": {},
        "same_face_policy": "semantic-v1",
        "stop_file": str(tmp_path / "stop.flag"),
    }
    for outcome, message in malformed:
        class FakeSession:
            def __init__(self, **_kwargs: Any) -> None:
                self.engine = SimpleNamespace(pending_outcome=outcome)

            def run(self) -> SimpleNamespace:
                return SimpleNamespace(policy_errors=[], fallback_to_v16=False)

        monkeypatch.setattr(bc, "LearningSession", FakeSession)
        result = bc.reference_chunk_task(task)
        assert result["status"] == "failed"
        assert result["games_started"] == 1
        assert result["games_completed"] == 0
        assert message in str(result["error"])
        assert result["results"] == []
        assert result["partial_results"] == []


def _quality_chain_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, policy: str = "semantic-v1"
) -> dict[str, Any]:
    run_path = tmp_path / "run"
    quality_dir = run_path / "quality"
    quality_dir.mkdir(parents=True)
    bindings = {
        "collection_sha": "c" * 64,
        "quality_split": {"seed_sha256": "s" * 64, "decisions": 2},
        "bc_dir": run_path / "bc" / "model",
        "bc_plus_dir": run_path / "bc-plus" / "model",
        "bc_weights_sha256": "b" * 64,
        "bc_plus_weights_sha256": "p" * 64,
        "train_cache_sha": "t" * 64,
        "val_cache_sha": "v" * 64,
        "schedule_sha": "q" * 64,
        "bc_training_sha256": "x" * 64,
        "bc_plus_training_sha256": "y" * 64,
        "labels": {"schema_version": 1, "global_label": "SLASH_1"},
        "same_face_policy": policy,
    }
    baseline_rows = [
        {
            "deal_index": 0,
            "game_seed": 900_001,
            "game_index": 2,
            "split_index": 0,
            "focus_seat": 0,
            "role": "landlord",
            "position": "landlord",
            "seat_outcomes": ["win", "loss", "loss"],
            "v16": "win",
        },
        {
            "deal_index": 1,
            "game_seed": 900_002,
            "game_index": 3,
            "split_index": 1,
            "focus_seat": 0,
            "role": "farmer",
            "position": "first_farmer",
            "seat_outcomes": ["loss", "win", "win"],
            "v16": "win",
        },
    ]
    hard_checks = {
        "illegal_actions": 0,
        "unmapped_teacher": 0,
        "leakage": 0,
        "quality_games": 2,
        "quality_decisions": 2,
        "quality_seeds": 2,
    }
    readout = {
        "data": {
            "quality_games": 2,
            "quality_decisions": 2,
            "quality_single_decisions": 0,
            "quality_multi_decisions": 2,
        },
        "hard_checks": hard_checks,
        "baseline_rows": baseline_rows,
        "bc": {"accuracy": 0.75, "hard_checks": hard_checks},
        "bc_plus": {"accuracy": 0.80, "hard_checks": hard_checks},
        "gates": {
            "bc": {"name": "bc_quality_gate", "passed": True},
            "bc_plus": {"name": "bc_plus_quality_gate", "passed": True},
        },
        "quality_passed": True,
    }
    identity = bc._quality_execution_identity(bindings)
    ledger = storage.ExecutionLedger(tmp_path / "ledger")
    handle = ledger.begin(
        identity=identity,
        stage="quality",
        run_name="synthetic",
        run_dir=run_path,
        planned_seconds=1,
        cap_seconds=2,
    )
    baseline = bc._quality_baseline_payload(baseline_rows)
    baseline_path = quality_dir / "baseline.json"
    storage.atomic_write_json(baseline_path, baseline)
    baseline_sha = storage.sha256_file(baseline_path)
    report = {
        "kind": "bc_quality",
        "status": "complete",
        "collection": {
            "manifest_sha256": bindings["collection_sha"],
            "quality_seed_sha256": bindings["quality_split"]["seed_sha256"],
        },
        "models": {
            "bc": {
                "dir": str(bindings["bc_dir"]),
                "weights_sha256": bindings["bc_weights_sha256"],
            },
            "bc_plus": {
                "dir": str(bindings["bc_plus_dir"]),
                "weights_sha256": bindings["bc_plus_weights_sha256"],
            },
        },
        "training": {
            "bc_manifest_sha256": bindings["bc_training_sha256"],
            "bc_plus_manifest_sha256": bindings["bc_plus_training_sha256"],
            "bc_plus_schedule_sha256": bindings["schedule_sha"],
            "train_cache_manifest_sha256": bindings["train_cache_sha"],
            "val_cache_manifest_sha256": bindings["val_cache_sha"],
        },
        "majority_labels": bindings["labels"],
        "labels_source": str(run_path / "cache" / "train" / "labels.json"),
        "data": readout["data"],
        "hard_checks": readout["hard_checks"],
        "bc": readout["bc"],
        "bc_plus": readout["bc_plus"],
        "gates": readout["gates"],
        "quality_passed": readout["quality_passed"],
        "same_face_policy": policy,
        "baseline_file": {"path": "baseline.json", "sha256": baseline_sha},
        "execution": {
            "key": handle.execution_key,
            "attempt": handle.attempt,
            "ledger_root": str(ledger.root),
        },
        "retries": 0,
    }
    report_path = quality_dir / "metrics.json"
    storage.atomic_write_json(report_path, report)
    report_sha = storage.sha256_file(report_path)
    ledger.finish(
        handle,
        status="completed",
        wall_seconds=1.0,
        extra={"quality_report_sha256": report_sha, "quality_passed": True},
    )
    monkeypatch.setattr(bc, "_load_quality_bindings", lambda _run_path: bindings)
    monkeypatch.setattr(
        bc,
        "_quality_readout",
        lambda _run_path, _bindings, *, verify_files=True, progress=None: readout,
    )
    return {
        "run_path": run_path,
        "quality_dir": quality_dir,
        "bindings": bindings,
        "readout": readout,
        "ledger": ledger,
        "report": report,
        "baseline": baseline,
        "baseline_sha": baseline_sha,
        "report_path": report_path,
    }


def _write_quality_report(fixture: dict[str, Any], report: dict[str, Any], baseline: dict[str, Any] | None = None) -> None:
    if baseline is not None:
        baseline_path = fixture["quality_dir"] / "baseline.json"
        storage.atomic_write_json(baseline_path, baseline)
        report["baseline_file"]["sha256"] = storage.sha256_file(baseline_path)
    storage.atomic_write_json(fixture["report_path"], report)


def test_quality_report_chain_accepts_consistent_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fixture = _quality_chain_fixture(tmp_path, monkeypatch)
    result = bc.validate_quality_report(fixture["run_path"], ledger_root=fixture["ledger"].root)
    assert result["quality_report"]["quality_passed"] is True


def test_quality_report_chain_accepts_semantic_v2_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = _quality_chain_fixture(tmp_path, monkeypatch, policy="semantic-v2")
    result = bc.validate_quality_report(
        fixture["run_path"], ledger_root=fixture["ledger"].root
    )
    assert result["quality_report"]["quality_passed"] is True
    assert fixture["report"]["same_face_policy"] == "semantic-v2"


def test_quality_report_chain_rejects_forged_readout_fields(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fixture = _quality_chain_fixture(tmp_path, monkeypatch)
    base = fixture["report"]
    for mutate, match in (
        (lambda r: r["bc"].__setitem__("accuracy", 0.123), "bc 与当前重算"),
        (lambda r: r["gates"]["bc"].__setitem__("passed", False), "gates"),
        (lambda r: r["hard_checks"].__setitem__("leakage", 1), "hard_checks"),
        (lambda r: r.__setitem__("quality_passed", False), "quality_passed"),
    ):
        bad = copy.deepcopy(base)
        mutate(bad)
        _write_quality_report(fixture, bad)
        with pytest.raises(bc.BCError, match=match):
            bc.validate_quality_report(
                fixture["run_path"], ledger_root=fixture["ledger"].root, require_quality_ledger=False
            )


def test_quality_report_chain_rejects_model_training_and_baseline_tamper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fixture = _quality_chain_fixture(tmp_path, monkeypatch)
    base = fixture["report"]
    model_dir_bad = copy.deepcopy(base)
    model_dir_bad["models"]["bc"]["dir"] = str(tmp_path / "elsewhere")
    _write_quality_report(fixture, model_dir_bad)
    with pytest.raises(bc.BCError, match="canonical"):
        bc.validate_quality_report(
            fixture["run_path"], ledger_root=fixture["ledger"].root, require_quality_ledger=False
        )
    model_sha_bad = copy.deepcopy(base)
    model_sha_bad["models"]["bc"]["weights_sha256"] = "0" * 64
    _write_quality_report(fixture, model_sha_bad)
    with pytest.raises(bc.BCError, match="weights_sha256"):
        bc.validate_quality_report(
            fixture["run_path"], ledger_root=fixture["ledger"].root, require_quality_ledger=False
        )
    training_bad = copy.deepcopy(base)
    training_bad["training"]["bc_manifest_sha256"] = "0" * 64
    _write_quality_report(fixture, training_bad)
    with pytest.raises(bc.BCError, match="bc_manifest_sha256"):
        bc.validate_quality_report(
            fixture["run_path"], ledger_root=fixture["ledger"].root, require_quality_ledger=False
        )
    baseline_bad = copy.deepcopy(fixture["baseline"])
    baseline_bad["deals"][0]["seat_outcomes"] = ["loss", "win", "win"]
    baseline_bad["deals"][0]["v16"] = "loss"
    _write_quality_report(fixture, copy.deepcopy(base), baseline=baseline_bad)
    with pytest.raises(bc.BCError, match="baseline.deals"):
        bc.validate_quality_report(
            fixture["run_path"], ledger_root=fixture["ledger"].root, require_quality_ledger=False
        )


def test_quality_report_chain_requires_completed_ledger_attempt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fixture = _quality_chain_fixture(tmp_path, monkeypatch)
    base = fixture["report"]
    empty_ledger = storage.ExecutionLedger(tmp_path / "empty-ledger")
    missing = copy.deepcopy(base)
    missing["execution"]["ledger_root"] = str(empty_ledger.root)
    _write_quality_report(fixture, missing)
    with pytest.raises(bc.BCError, match="没有唯一对应"):
        bc.validate_quality_report(fixture["run_path"], ledger_root=empty_ledger.root)

    failed_ledger = storage.ExecutionLedger(tmp_path / "failed-ledger")
    handle = failed_ledger.begin(
        identity=bc._quality_execution_identity(fixture["bindings"]),
        stage="quality",
        run_name="synthetic",
        run_dir=fixture["run_path"],
        planned_seconds=1,
        cap_seconds=2,
    )
    failed_report = copy.deepcopy(base)
    failed_report["execution"]["ledger_root"] = str(failed_ledger.root)
    failed_report["execution"]["key"] = handle.execution_key
    failed_report["execution"]["attempt"] = handle.attempt
    _write_quality_report(fixture, failed_report)
    report_sha = storage.sha256_file(fixture["report_path"])
    failed_ledger.finish(
        handle,
        status="failed",
        wall_seconds=1.0,
        extra={"quality_report_sha256": report_sha, "quality_passed": True},
    )
    with pytest.raises(bc.BCError, match="未 completed"):
        bc.validate_quality_report(fixture["run_path"], ledger_root=failed_ledger.root)

    stale = copy.deepcopy(base)
    stale["note"] = "rewritten after ledger finish"
    _write_quality_report(fixture, stale)
    with pytest.raises(bc.BCError, match="quality_report_sha256"):
        bc.validate_quality_report(fixture["run_path"], ledger_root=fixture["ledger"].root)


def test_feature_cache_bounded_reader_and_mask_validation(tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    rows = 4
    candidates = 10
    states = np.arange(rows * bc.STATE_FEATURE_DIM, dtype=np.float32).reshape(
        rows, bc.STATE_FEATURE_DIM
    )
    actions = np.arange(
        candidates * bc.ACTION_FEATURE_DIM, dtype=np.float32
    ).reshape(candidates, bc.ACTION_FEATURE_DIM)
    offsets = np.array([0, 2, 4, 7, 10], dtype=np.int64)
    chosen = np.array([0, 1, 2, 3], dtype=np.int64)
    masks = np.ones(candidates, dtype=np.uint8)
    files = {
        "states": ("states.f32", "float32", [rows, bc.STATE_FEATURE_DIM], states),
        "actions": (
            "actions.f32",
            "float32",
            [candidates, bc.ACTION_FEATURE_DIM],
            actions,
        ),
        "offsets": ("offsets.i64", "int64", [rows + 1], offsets),
        "chosen": ("chosen.i64", "int64", [rows], chosen),
        "masks": ("masks.u8", "uint8", [candidates], masks),
    }
    entries: dict[str, Any] = {}
    for name, (filename, dtype, shape, array) in files.items():
        path = cache_dir / filename
        path.write_bytes(array.tobytes())
        entries[name] = {
            "path": filename,
            "dtype": dtype,
            "shape": shape,
            "bytes": path.stat().st_size,
            "sha256": storage.sha256_file(path),
        }
    manifest = {
        "kind": "bc_feature_cache",
        "schema_version": bc.CACHE_SCHEMA_VERSION,
        "status": "complete",
        "split": "val",
        "rows": rows,
        "candidates": candidates,
        "feature": {
            "state_dim": bc.STATE_FEATURE_DIM,
            "action_dim": bc.ACTION_FEATURE_DIM,
            "encoder_sha256": FEATURE_ENCODER_SHA,
            "schema_sha256": FEATURE_SCHEMA_SHA,
        },
        "files": entries,
        "source": {
            "collection_manifest_sha256": "c" * 64,
            "split_seed_sha256": "s" * 64,
        },
    }
    cache = bc.FeatureCache(cache_dir, manifest)
    try:
        batch = cache.batch([0, 2])
        assert batch["states"][0].tolist() == states[0].tolist()
        assert batch["chosen"].tolist() == [0, 2]
        assert batch["mask"].tolist() == [[True, True, False], [True, True, True]]
        assert batch["actions"][1, :3].tolist() == actions[4:7].tolist()
    finally:
        cache.close()
    masks[1] = 2
    (cache_dir / "masks.u8").write_bytes(masks.tobytes())
    with pytest.raises(bc.BCError, match="0/1"):
        bc.FeatureCache(cache_dir, manifest)


@pytest.mark.parametrize(
    "name",
    ("_build_feature_cache", "_quality_readout", "_predict_snapshot"),
)
def test_bc_snapshot_encoder_is_bound_for_all_snapshot_paths(name: str) -> None:
    function = getattr(bc, name)
    assert "snapshot_action_features" not in inspect.getclosurevars(function).unbound


def test_bc_predict_snapshot_uses_current_snapshot_action_features() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    snapshot, _pool = _snapshot(0, hands=((slash,), (), ()))
    expected = list(snapshot_action_features(snapshot))
    assert len(expected) > 1
    assert all(len(row) == bc.ACTION_FEATURE_DIM for row in expected)
    selected = len(expected) - 1

    class CheckModel:
        def score(self, state, actions, mask):
            assert state == encode_state_features(snapshot)
            assert list(actions) == expected
            assert mask == snapshot["body"]["candidate_mask"] and mask[selected]
            logits = [float(index == selected) for index in range(len(actions))]
            return SimpleNamespace(tolist=lambda: logits), 0.0

    assert bc._predict_snapshot(CheckModel(), snapshot) == selected


def test_diagnostic_split_is_rejected_by_default_and_only_explicitly_allowed() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    snapshot, pool = _snapshot(0, hands=((slash,), (), ()))
    spec = GameSpec(
        seed=0,
        game_index=0,
        split=collect.DIAGNOSTIC_SPLIT,
        split_index=0,
        learning_seat=0,
    )
    candidate = snapshot["body"]["candidates"][0]
    decision = build_decision_record(
        spec=spec,
        decision_index=0,
        snapshot=snapshot,
        teacher_index=0,
        teacher_key=_snapshot_candidate_identity(snapshot, 0),
        teacher_action=candidate,
        mapping_via="direct",
        candidate_count=len(pool),
        role=whiteboard_facts(0)["seat_roles"][0],
        position=whiteboard_facts(0)["seat_positions"][0],
    )
    facts = whiteboard_facts(0)
    outcome = outcome_record(
        SimpleNamespace(
            result="winner",
            winners=(0,),
            side="enemy",
            reason="peasants_dead",
        )
    )
    game = build_game_record(
        spec=spec,
        whiteboard=facts["whiteboard"],
        seat_roles=facts["seat_roles"],
        seat_positions=facts["seat_positions"],
        outcome=outcome,
        learning_decisions=1,
        queries_by_kind={"PLAY_PHASE": 1},
        wall_seconds=0.0,
    )
    with pytest.raises(RecordError, match="split"):
        validate_decision_record(decision, check_snapshot=False)
    validate_decision_record(
        decision, check_snapshot=False, allow_diagnostic_split=True
    )
    with pytest.raises(RecordError, match="split"):
        validate_game_record(game)
    validate_game_record(game, allow_diagnostic_split=True)


@pytest.mark.parametrize("version", ("semantic-v1", "semantic-v2"))
def test_real_reference_sessions_receive_same_face_policy_version(
    monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(bc, "_reference_model", lambda *args: object())

    def _end():
        return SimpleNamespace(
            result="winner",
            winners=(whiteboard_facts(0)["landlord_seat"],),
            side="enemy",
            reason="peasants_dead",
        )

    def _teacher():
        def respond(query):
            return next(
                action for action in query.legal_actions if action.kind == "EndPhase"
            )

        return SimpleNamespace(
            commit="a" * 40,
            player_class=lambda stream: SimpleNamespace(respond=respond),
        )

    monkeypatch.setattr(participants, "load_version", lambda *args, **kw: _teacher())
    monkeypatch.setattr(
        participants,
        "whiteboard_engine",
        lambda *args, **kw: SimpleNamespace(
            state=SimpleNamespace(players=[0, 1, 2]),
            pending_outcome=_end(),
        ),
    )

    def finished(session):
        assert session.same_face_policy == version
        assert session.policy.environment["same_face_policy"] == version
        calls.append(session.policy.policy_version)
        return SimpleNamespace(policy_errors=[], fallback_to_v16=False)

    monkeypatch.setattr(participants.LearningSession, "run", finished)
    result = bc.reference_chunk_task(
        {
            "task_id": "fixture",
            "seeds": [0],
            "code_commit": "a" * 40,
            "models": {
                arm: {"dir": "unused", "sha256": "0" * 64}
                for arm in ("bc", "bc_plus")
            },
            "environment": {"same_face_policy": version},
            "same_face_policy": version,
        }
    )
    assert result["status"] == "complete", result["error"]
    assert calls == ["bc", "bc_plus"]

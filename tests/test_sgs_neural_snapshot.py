"""可见查询快照（ai-neural-pilot 票 01 / spec §4.5 数据边界）。

快照是**票 01 的唯一训练数据边界**：显式穷举 ``exclude=True`` 的合法公开面，而不是
拿默认 ``QueryRecord`` / ``model_dump`` 当训练源。测试只覆盖边界与字段保全，不测模型
特征（票 02）：

- 默认序列化确实丢字段，自定义快照确实保全（transform / designation / preactivation /
  gender / self_card_use_counts / public_history / public_counts）；
- 处理区只留可见牌面 + ``processing_hidden_count``，扣置牌 id / 牌面不出现在 body；
- game seed 只在 header；body 里没有 teacher 答案 / 终局；
- 双世界未知牌互换 + 改变随机消耗后，snapshot body 与候选集一致；
- 字段是封闭枚举：未登记字段由 :func:`validate_snapshot` 拒绝。
"""

from __future__ import annotations

import copy
import dataclasses
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT / "tools", ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from sgs.data import load_content_pack  # noqa: E402
from sgs.engine import Engine  # noqa: E402
from sgs.state import Step, StepPool, UseCard  # noqa: E402
from sgs_doudizhu import DOUDIZHU_DECK_PROFILE  # noqa: E402
from sgs_neural.queries import build_candidate_pool, public_candidates  # noqa: E402
from sgs_neural.snapshot import (  # noqa: E402
    SNAPSHOT_SCHEMA_VERSION,
    SnapshotSchemaError,
    build_visible_snapshot,
    load_snapshot,
    snapshot_json,
    validate_snapshot,
)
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


def _state(
    seed: int = 0,
    *,
    hands: tuple[tuple[int, ...], ...] = ((), (), ()),
    equips: tuple[tuple[int, ...], ...] = ((), (), ()),
    deck: tuple[int, ...] | None = None,
    engine_seed: int | None = None,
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
    engine = Engine.from_state(
        state, seed=seed if engine_seed is None else engine_seed
    )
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


def test_default_serialization_drops_the_exclude_fields_that_the_snapshot_keeps() -> None:
    sources = _distinct_source_faces()
    spear = cards_of_type(PACK, "serpent_spear")[0]
    engine, query = _state(
        0,
        hands=(sources[:4], (), ()),
        equips=((spear,), (), ()),
        deck=sources[4:],
    )
    default = query.model_dump(mode="json")
    assert "transform_actions" not in default
    assert "designation_actions" not in default
    assert "preactivations" not in default
    assert "transform_preactivations" not in default
    assert "card_preactivations" not in default
    view_default = default["view"]
    for field in (
        "self_card_use_counts",
        "processing_concealed",
        "public_counts",
        "public_history",
        "hero_zone_cards",
        "deck_top",
        "borrowed_hand",
    ):
        assert field not in view_default, f"默认序列化不应保留 {field}"
    # PlayerPublic.gender / 01a 的两个字段都不在默认视图里。
    assert "gender" not in default["view"]["players"][0]
    assert "self_card_use_counts" not in view_default

    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    snapshot = build_visible_snapshot(
        query, seed=0, learning_seat=0, candidate_pool=pool, teacher_version="ai-v16"
    )
    body = snapshot["body"]
    assert body["transform_actions"], "快照必须显式保存被默认序列化丢掉的转化候选"
    assert body["view"]["players"][0]["gender"] in {"male", "female"}
    assert "self_card_use_counts" in body["view"]
    history = body["view"]["public_history"]
    assert len(history) == len(query.view.public_history) > 0
    assert history[0]["fact_class"] == "move:DRAW"
    assert history[0]["payload"]["hidden_count"] == 2
    assert any(
        count["kind"] == "move:DRAW" for count in body["view"]["public_counts"]
    )


def test_snapshot_preserves_designation_actions_and_visible_fields_without_card_ids() -> None:
    borrowed = cards_of_type(PACK, "borrowed_sword")[0]
    weapon_1 = cards_of_type(PACK, "crossbow")[0]
    weapon_2 = cards_of_type(PACK, "double_sword")[0]
    engine, query = _state(
        0,
        hands=((borrowed,), (), ()),
        equips=((), (weapon_1,), (weapon_2,)),
        deck=_distinct_source_faces()[:2],
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    assert "designation_actions" not in query.model_dump(mode="json")
    snapshot = build_visible_snapshot(
        query, seed=0, learning_seat=0, candidate_pool=pool, teacher_version="ai-v16"
    )
    body = snapshot["body"]
    assert body["designation_actions"], "借刀的附带指定池必须进快照"
    designation = [
        action
        for action in body["designation_actions"]
        if action["kind"] == "UseCard" and action["card"]["type"] == "borrowed_sword"
    ]
    assert designation
    assert all(action["targets"] and action["designations"] for action in designation)
    assert any(sources == ["designation"] for sources in body["candidate_sources"])
    # 01a / 公开可见面在 view.body 里显式保全，且不含任何物理 card_id。
    assert body["view"]["players"][0]["gender"] in {"male", "female"}
    assert "self_card_use_counts" in body["view"]
    assert "public_counts" in body["view"]
    assert "public_history" in body["view"]
    assert "card_id" not in snapshot_json(snapshot)


def test_snapshot_preserves_a_preactivation_manifest_without_using_default_dump() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    engine, query = _state(
        0,
        hands=((slash,), (), ()),
        equips=((), (), ()),
        deck=_distinct_source_faces()[:2],
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    assert "preactivations" not in query.model_dump(mode="json")
    step = Step(
        name="card",
        zones=(),
        min=1,
        max=1,
        pool=(StepPool(when=(), options=("option-a",)),),
        order=0,
        wording="测试步骤",
        kind="card",
        groups=(("g1",),),
    )
    with_manifest = query.model_copy(
        update={"preactivations": {"hero.test.active": (step,)}}
    )
    snapshot = build_visible_snapshot(
        with_manifest,
        seed=0,
        learning_seat=0,
        candidate_pool=pool,
        teacher_version="ai-v16",
    )
    manifest = snapshot["body"]["preactivations"]
    assert set(manifest) == {"hero.test.active"}
    row = manifest["hero.test.active"][0]
    assert row["name"] == "card"
    assert row["kind"] == "card"
    assert row["pool"] == [
        {"when": [], "options": ["option-a"], "max": None, "disabled": []}
    ]
    assert row["groups"] == [["g1"]]
    assert row["wording"] == "测试步骤"


def _query_with_processing(
    query, engine, processing: tuple[int, ...], concealed: tuple[int, ...]
):
    view = query.view.model_copy(
        update={
            "processing": engine.state.refs(processing),
            "processing_concealed": concealed,
        }
    )
    return query.model_copy(update={"view": view})


def test_hidden_processing_cards_are_masked_to_a_count_and_never_leak() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    hidden_a = cards_of_type(PACK, "peach")[0]
    hidden_b = cards_of_type(PACK, "peach")[1]
    visible = cards_of_type(PACK, "dodge")[0]
    engine, query = _state(
        0,
        hands=((slash,), (), ()),
        equips=((), (), ()),
        deck=_distinct_source_faces()[:2],
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    view_a = _query_with_processing(query, engine, (visible, hidden_a), (hidden_a,))
    view_b = _query_with_processing(query, engine, (visible, hidden_b), (hidden_b,))
    snap_a = build_visible_snapshot(
        view_a, seed=0, learning_seat=0, candidate_pool=pool, teacher_version="ai-v16"
    )
    snap_b = build_visible_snapshot(
        view_b, seed=0, learning_seat=0, candidate_pool=pool, teacher_version="ai-v16"
    )
    assert snap_a["body"] == snap_b["body"], "换一张扣置牌不得改变快照"
    view = snap_a["body"]["view"]
    assert view["processing_hidden_count"] == 1
    assert len(view["processing"]) == 1
    assert view["processing"][0]["type"] == "dodge"
    assert "processing_concealed" not in view
    serialized = snapshot_json(snap_a)
    assert "card_id" not in serialized

    two_hidden = _query_with_processing(
        query, engine, (visible, hidden_a, hidden_b), (hidden_a, hidden_b)
    )
    snap_two = build_visible_snapshot(
        two_hidden,
        seed=0,
        learning_seat=0,
        candidate_pool=pool,
        teacher_version="ai-v16",
    )
    assert snap_two["body"]["view"]["processing_hidden_count"] == 2
    assert snap_two["body"]["view"]["processing"] == view["processing"]


def test_the_game_seed_lives_only_in_the_header_not_in_the_body() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    engine, query = _state(
        0,
        hands=((slash,), (), ()),
        equips=((), (), ()),
        deck=_distinct_source_faces()[:2],
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    first = build_visible_snapshot(
        query, seed=0, learning_seat=0, candidate_pool=pool
    )
    second = build_visible_snapshot(
        query, seed=0xDEADBEEF, learning_seat=0, candidate_pool=pool
    )
    assert first["header"]["game_seed"] == 0
    assert second["header"]["game_seed"] == 0xDEADBEEF
    assert first["body"] == second["body"]

    def keys(value):
        if isinstance(value, dict):
            for key, child in value.items():
                yield key
                yield from keys(child)
        elif isinstance(value, list):
            for child in value:
                yield from keys(child)

    body_keys = set(keys(first["body"]))
    assert "seed" not in body_keys and "game_seed" not in body_keys
    assert "teacher_action" not in body_keys
    assert "outcome" not in body_keys and "winners" not in body_keys


def test_snapshot_fields_are_a_closed_enum() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    engine, query = _state(
        0,
        hands=((slash,), (), ()),
        equips=((), (), ()),
        deck=_distinct_source_faces()[:2],
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    snapshot = build_visible_snapshot(
        query, seed=0, learning_seat=0, candidate_pool=pool, teacher_version="ai-v16"
    )
    assert snapshot["header"]["schema_version"] == SNAPSHOT_SCHEMA_VERSION
    validate_snapshot(snapshot)

    for path, extra in (
        (("header",), ("new_field",)),
        (("body",), ("new_field",)),
        (("body", "view"), ("new_field",)),
        (("body", "view", "players", 0), ("new_field",)),
        (("body", "candidates", 0), ("new_field",)),
    ):
        broken = copy.deepcopy(snapshot)
        target = broken
        for part in path:
            target = target[part]
        target[extra[0]] = 1
        with pytest.raises(SnapshotSchemaError):
            validate_snapshot(broken)

    broken_payload = copy.deepcopy(snapshot)
    broken_payload["body"]["view"]["public_history"][0]["payload"]["new_field"] = 1
    with pytest.raises(SnapshotSchemaError):
        validate_snapshot(broken_payload)


def _double_world_states():
    sources = _distinct_source_faces()
    visible_hand = sources[:4]
    top_two = sources[4:]
    hidden_1 = cards_of_type(PACK, "dodge")[-1]
    hidden_2 = cards_of_type(PACK, "peach")[-1]
    if hidden_1 in sources or hidden_2 in sources:
        hidden_1 = cards_of_type(PACK, "dodge")[-2]
        hidden_2 = cards_of_type(PACK, "peach")[-2]
    used = set(visible_hand) | set(top_two) | {hidden_1, hidden_2}
    rest = tuple(card_id for card_id in range(len(PACK.deck.cards)) if card_id not in used)
    deal = whiteboard_deal(0)
    pve = deal.rule_config.pve
    assert pve is not None

    def state(seat1_hand, seat2_hand, tail, engine_seed):
        seats = []
        for seat, spec in enumerate(pve.seats):
            hand = ()
            if seat == 0:
                hand = visible_hand
            elif seat == 1:
                hand = seat1_hand
            elif seat == 2:
                hand = seat2_hand
            seats.append(
                SeatSpec(
                    hp=spec.hp,
                    hp_max=spec.hp_max + spec.hp_max_bonus,
                    identity=pve.identities[seat],
                    identity_visible=True,
                    gender=spec.gender,
                    kingdom=spec.kingdom,
                    hand=tuple(hand),
                )
            )
        game_state = build_state(
            pack=PACK,
            seats=seats,
            deck=tuple(top_two) + tail,
            turn_seat=0,
            rule_config=deal.rule_config,
        )
        engine = Engine.from_state(game_state, seed=engine_seed)
        run_queries(
            engine,
            [PassPlayer(), PassPlayer(), PassPlayer()],
            lambda e: e.pending is not None
            and e.pending.kind == "PLAY_PHASE"
            and e.pending.actor == 0,
        )
        return engine, engine.pending

    return (
        state((hidden_1,), (hidden_2,), rest, 0),
        state((hidden_2,), (hidden_1,), tuple(reversed(rest)), 987654321),
    )


def test_double_world_unknown_swap_keeps_snapshot_body_and_candidates_identical() -> None:
    (engine_a, query_a), (engine_b, query_b) = _double_world_states()
    pool_a = build_candidate_pool(query_a, seed=0, learning_seat=0, engine=engine_a)
    pool_b = build_candidate_pool(query_b, seed=1, learning_seat=0, engine=engine_b)
    assert pool_a.keys == pool_b.keys
    assert [candidate.sources for candidate in pool_a.candidates] == [
        candidate.sources for candidate in pool_b.candidates
    ]
    snap_a = build_visible_snapshot(
        query_a, seed=0, learning_seat=0, candidate_pool=pool_a, teacher_version="ai-v16"
    )
    snap_b = build_visible_snapshot(
        query_b,
        seed=1,
        learning_seat=0,
        candidate_pool=pool_b,
        teacher_version="ai-v16",
    )
    assert snap_a["body"] == snap_b["body"], "未知牌互换 / 换随机消耗后 body 必须一致"
    assert snap_a["header"]["game_seed"] != snap_b["header"]["game_seed"]

def test_double_world_public_groups_and_material_signatures_are_identical() -> None:
    (engine_a, query_a), (engine_b, query_b) = _double_world_states()
    groups_a = public_candidates(query_a)
    groups_b = public_candidates(query_b)
    assert [group.identity for group in groups_a] == [
        group.identity for group in groups_b
    ]
    assert [group.base_key for group in groups_a] == [
        group.base_key for group in groups_b
    ]
    assert [group.material_signature for group in groups_a] == [
        group.material_signature for group in groups_b
    ]
    assert [group.sources for group in groups_a] == [
        group.sources for group in groups_b
    ]
    pool_a = build_candidate_pool(query_a, seed=0, learning_seat=0, engine=engine_a)
    pool_b = build_candidate_pool(query_b, seed=1, learning_seat=0, engine=engine_b)
    assert [candidate.material_signature for candidate in pool_a.candidates] == [
        candidate.material_signature for candidate in pool_b.candidates
    ]
    snap_a = build_visible_snapshot(
        query_a, seed=0, learning_seat=0, candidate_pool=pool_a, teacher_version="ai-v16"
    )
    snap_b = build_visible_snapshot(
        query_b, seed=1, learning_seat=0, candidate_pool=pool_b, teacher_version="ai-v16"
    )
    assert snap_a["body"]["candidate_material_signatures"] == (
        snap_b["body"]["candidate_material_signatures"]
    )
    assert snap_a["body"]["candidates"] == snap_b["body"]["candidates"]


def _zhangba_snapshot():
    sources = _distinct_source_faces()
    spear = cards_of_type(PACK, "serpent_spear")[0]
    engine, query = _state(
        0,
        hands=(sources[:4], (), ()),
        equips=((spear,), (), ()),
        deck=sources[4:],
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    snapshot = build_visible_snapshot(
        query, seed=0, learning_seat=0, candidate_pool=pool, teacher_version="ai-v16"
    )
    return engine, query, pool, snapshot


def _assert_snapshot_is_invalid(snapshot) -> None:
    with pytest.raises(SnapshotSchemaError):
        validate_snapshot(snapshot)
    with pytest.raises(SnapshotSchemaError):
        load_snapshot(json.dumps(snapshot, ensure_ascii=False))


def test_snapshot_reload_validates_the_same_closed_schema() -> None:
    _engine, _query, _pool, snapshot = _zhangba_snapshot()
    loaded = load_snapshot(snapshot_json(snapshot))
    assert loaded == snapshot
    assert load_snapshot(json.dumps(snapshot, ensure_ascii=False)) == snapshot


def test_snapshot_validation_rejects_missing_branch_empty_pool_mask_and_counts() -> None:
    _engine, _query, _pool, snapshot = _zhangba_snapshot()
    body = snapshot["body"]
    assert any("transform" in sources for sources in body["candidate_sources"])

    # 缺支：删掉一条 transform 候选，但保留 transform_actions（并同步计数）。
    missing_branch = copy.deepcopy(snapshot)
    index = next(
        index
        for index, sources in enumerate(missing_branch["body"]["candidate_sources"])
        if "transform" in sources
    )
    missing_branch["body"]["candidates"].pop(index)
    missing_branch["body"]["candidate_sources"].pop(index)
    missing_branch["body"]["candidate_mask"].pop(index)
    missing_branch["body"]["candidate_counts"]["candidates"] -= 1
    _assert_snapshot_is_invalid(missing_branch)

    # 空池：所有候选面一起空掉。
    empty = copy.deepcopy(snapshot)
    for field in (
        "legal_actions",
        "transform_actions",
        "designation_actions",
        "candidates",
        "candidate_sources",
        "candidate_mask",
    ):
        empty["body"][field] = []
    empty["body"]["candidate_counts"] = {
        key: 0 for key in empty["body"]["candidate_counts"]
    }
    empty["body"]["activate_skill_candidates"] = 0
    _assert_snapshot_is_invalid(empty)

    # 全部遮罩：候选非空但 mask 全 false。
    masked = copy.deepcopy(snapshot)
    masked["body"]["candidate_mask"] = [False] * len(masked["body"]["candidate_mask"])
    _assert_snapshot_is_invalid(masked)

    # 错误计数：只改一个计数字段。
    wrong_count = copy.deepcopy(snapshot)
    wrong_count["body"]["candidate_counts"]["legal"] += 1
    _assert_snapshot_is_invalid(wrong_count)

    # 预发动清单与候选池里的技能清单不一致。
    wrong_preactivation = copy.deepcopy(snapshot)
    wrong_preactivation["body"]["preactivation_skills"] = ["hero.bogus"]
    _assert_snapshot_is_invalid(wrong_preactivation)


def test_snapshot_validation_rejects_illegal_nested_fields_and_header_mismatch() -> None:
    _engine, _query, _pool, snapshot = _zhangba_snapshot()
    nested = copy.deepcopy(snapshot)
    candidate = next(
        action for action in nested["body"]["candidates"] if "card" in action
    )
    candidate["card"]["new_nested_field"] = 1
    _assert_snapshot_is_invalid(nested)

    header_mismatch = copy.deepcopy(snapshot)
    header_mismatch["header"]["actor"] += 1
    _assert_snapshot_is_invalid(header_mismatch)


def test_snapshot_build_rejects_a_candidate_pool_from_another_query() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    engine, query = _state(
        0,
        hands=((slash,), (), ()),
        equips=((), (), ()),
        deck=_distinct_source_faces()[:2],
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    removed = query.legal_actions[0]
    altered = query.model_copy(
        update={
            "legal_actions": tuple(
                action for action in query.legal_actions if action != removed
            )
        }
    )
    with pytest.raises(SnapshotSchemaError):
        build_visible_snapshot(
            altered,
            seed=0,
            learning_seat=0,
            candidate_pool=pool,
            teacher_version="ai-v16",
        )

    # 构建期也拒绝伪造的候选池（缺候选 / 全遮罩 / 错计数）。
    for broken_pool in (
        dataclasses.replace(pool, candidates=pool.candidates[:-1]),
        dataclasses.replace(
            pool,
            candidate_mask=tuple(False for _ in pool.candidate_mask),
        ),
        dataclasses.replace(pool, legal_count=pool.legal_count + 1),
    ):
        with pytest.raises(SnapshotSchemaError):
            build_visible_snapshot(
                query,
                seed=0,
                learning_seat=0,
                candidate_pool=broken_pool,
                teacher_version="ai-v16",
            )


def _same_face_slashes() -> tuple[int, int]:
    groups: dict[tuple[str, str | None, int | None], list[int]] = {}
    for card_id, card in enumerate(PACK.deck.cards):
        if card.type == "slash":
            groups.setdefault((card.suit, card.rank), []).append(card_id)
    for ids in groups.values():
        if len(ids) >= 2:
            return ids[0], ids[1]
    raise AssertionError("standard_ex_160 里应有一对同面【杀】")


def _double_world_with_same_face_merge():
    dup1, dup2 = _same_face_slashes()
    visible_hand = (dup1, dup2)
    top_two = _distinct_source_faces()[:2]
    hidden_1 = cards_of_type(PACK, "dodge")[-1]
    hidden_2 = cards_of_type(PACK, "peach")[-1]
    used = set(visible_hand) | set(top_two) | {hidden_1, hidden_2}
    rest = tuple(
        card_id for card_id in range(len(PACK.deck.cards)) if card_id not in used
    )
    deal = whiteboard_deal(0)
    pve = deal.rule_config.pve
    assert pve is not None

    def build(seat1_hand, seat2_hand, tail, engine_seed):
        seats = []
        for seat, spec in enumerate(pve.seats):
            hand = ()
            if seat == 0:
                hand = visible_hand
            elif seat == 1:
                hand = seat1_hand
            elif seat == 2:
                hand = seat2_hand
            seats.append(
                SeatSpec(
                    hp=spec.hp,
                    hp_max=spec.hp_max + spec.hp_max_bonus,
                    identity=pve.identities[seat],
                    identity_visible=True,
                    gender=spec.gender,
                    kingdom=spec.kingdom,
                    hand=tuple(hand),
                )
            )
        state = build_state(
            pack=PACK,
            seats=seats,
            deck=tuple(top_two) + tail,
            turn_seat=0,
            rule_config=deal.rule_config,
        )
        engine = Engine.from_state(state, seed=engine_seed)
        run_queries(
            engine,
            [PassPlayer(), PassPlayer(), PassPlayer()],
            lambda e: e.pending is not None
            and e.pending.kind == "PLAY_PHASE"
            and e.pending.actor == 0,
        )
        return engine, engine.pending

    return (
        build((hidden_1,), (hidden_2,), rest, 0),
        build((hidden_2,), (hidden_1,), tuple(reversed(rest)), 123456789),
    )


def test_double_world_same_face_merge_keeps_hidden_information_isolated() -> None:
    (engine_a, query_a), (engine_b, query_b) = _double_world_with_same_face_merge()
    pool_a = build_candidate_pool(query_a, seed=0, learning_seat=0, engine=engine_a)
    pool_b = build_candidate_pool(query_b, seed=1, learning_seat=0, engine=engine_b)
    assert pool_a.merged_same_face > 0, "同面复制牌必须实际触发合并"
    assert pool_b.merged_same_face == pool_a.merged_same_face
    assert pool_a.keys == pool_b.keys
    assert [candidate.sources for candidate in pool_a.candidates] == [
        candidate.sources for candidate in pool_b.candidates
    ]
    snap_a = build_visible_snapshot(
        query_a, seed=0, learning_seat=0, candidate_pool=pool_a, teacher_version="ai-v16"
    )
    snap_b = build_visible_snapshot(
        query_b,
        seed=1,
        learning_seat=0,
        candidate_pool=pool_b,
        teacher_version="ai-v16",
    )
    assert snap_a["body"] == snap_b["body"]


def test_snapshot_validation_rejects_bad_nested_types_as_schema_errors() -> None:
    _engine, _query, _pool, snapshot = _zhangba_snapshot()

    # self_card_use_counts：必须是 (key: str, count: int) 二元组数组。
    bad_use_counts = copy.deepcopy(snapshot)
    bad_use_counts["body"]["view"]["self_card_use_counts"] = [["slash", "not-an-int"]]
    _assert_snapshot_is_invalid(bad_use_counts)

    # 玩家座位：类型错误 / 与下标不符。
    bad_seat_type = copy.deepcopy(snapshot)
    bad_seat_type["body"]["view"]["players"][0]["seat"] = "0"
    _assert_snapshot_is_invalid(bad_seat_type)
    bad_seat_index = copy.deepcopy(snapshot)
    bad_seat_index["body"]["view"]["players"][0]["seat"] = 1
    _assert_snapshot_is_invalid(bad_seat_index)

    # 基础数值：类型错误 / 负值。
    bad_hp = copy.deepcopy(snapshot)
    bad_hp["body"]["view"]["players"][0]["hp"] = "4"
    _assert_snapshot_is_invalid(bad_hp)
    bad_deck = copy.deepcopy(snapshot)
    bad_deck["body"]["view"]["deck_count"] = -1
    _assert_snapshot_is_invalid(bad_deck)

    # 牌面必填字段：删掉 rank 不是合法牌面。
    missing_card_field = copy.deepcopy(snapshot)
    candidate = next(
        action for action in missing_card_field["body"]["candidates"] if "card" in action
    )
    del candidate["card"]["rank"]
    _assert_snapshot_is_invalid(missing_card_field)

    # 预发动列表类型：步骤不是数组 / 步骤字段类型错误。
    slash = cards_of_type(PACK, "slash")[0]
    engine, query = _state(
        0,
        hands=((slash,), (), ()),
        equips=((), (), ()),
        deck=_distinct_source_faces()[:2],
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    step = Step(
        name="card",
        zones=(),
        min=1,
        max=1,
        pool=(StepPool(when=(), options=("option-a",)),),
        order=0,
        wording="测试步骤",
        kind="card",
        groups=(("g1",),),
    )
    with_manifest = query.model_copy(
        update={"preactivations": {"hero.test.active": (step,)}}
    )
    manifest_snapshot = build_visible_snapshot(
        with_manifest,
        seed=0,
        learning_seat=0,
        candidate_pool=pool,
        teacher_version="ai-v16",
    )
    bad_preactivation_list = copy.deepcopy(manifest_snapshot)
    bad_preactivation_list["body"]["preactivations"]["hero.test.active"] = "not-a-list"
    _assert_snapshot_is_invalid(bad_preactivation_list)
    bad_step_type = copy.deepcopy(manifest_snapshot)
    bad_step_type["body"]["preactivations"]["hero.test.active"][0]["min"] = "1"
    _assert_snapshot_is_invalid(bad_step_type)
    for bad_kind in ([], {}):
        bad_step_kind = copy.deepcopy(manifest_snapshot)
        bad_step_kind["body"]["preactivations"]["hero.test.active"][0]["kind"] = bad_kind
        _assert_snapshot_is_invalid(bad_step_kind)
    bad_preactivation_skills = copy.deepcopy(snapshot)
    bad_preactivation_skills["body"]["preactivation_skills"] = 1
    _assert_snapshot_is_invalid(bad_preactivation_skills)

    with pytest.raises(SnapshotSchemaError):
        load_snapshot("{not-json")


def test_snapshot_keeps_engine_source_order_without_physical_ids() -> None:
    """10/113 都是红桃6桃、69 是方块8闪：来源面序不同，两条候选都留且无 card_id。"""
    spear = cards_of_type(PACK, "serpent_spear")[0]
    engine, query = _state(
        0,
        hands=((10, 113, 69), (), ()),
        equips=((spear,), (), ()),
        deck=(0, 1),
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    snapshot = build_visible_snapshot(
        query, seed=0, learning_seat=0, candidate_pool=pool, teacher_version="ai-v16"
    )
    source_orders = {
        tuple(card["type"] for card in action["card"]["virtual_sources"])
        for action in snapshot["body"]["candidates"]
        if action["kind"] == "UseCard"
        and action["card"]["type"] == "slash"
        and action["targets"] == [1]
        and action["card"]["virtual_sources"]
    }
    assert ("dodge", "peach") in source_orders
    assert ("peach", "dodge") in source_orders
    assert "card_id" not in snapshot_json(snapshot)


def _death_state_for(use_wine: bool):
    """地主 0 号位对 1 号位 1 血农民出杀（酒杀 / 普通杀）；2 号位农民存活。"""
    deal = whiteboard_deal(0)
    pve = deal.rule_config.pve
    assert pve is not None
    wine = cards_of_type(PACK, "wine")[0]
    slash = cards_of_type(PACK, "slash")[0]
    hands = ((wine, slash), (), ()) if use_wine else ((slash,), (), ())
    used = list(hands[0])
    seats = []
    for seat, spec in enumerate(pve.seats):
        seats.append(
            SeatSpec(
                hp=1 if seat == 1 else spec.hp,
                hp_max=spec.hp_max + spec.hp_max_bonus,
                identity=pve.identities[seat],
                identity_visible=True,
                gender=spec.gender,
                kingdom=spec.kingdom,
                hand=tuple(hands[seat]),
            )
        )
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, *used),
        turn_seat=0,
        rule_config=deal.rule_config,
    )
    engine = Engine.from_state(state, seed=0)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: e.pending is not None
        and e.pending.kind == "PLAY_PHASE"
        and e.pending.actor == 0,
    )
    query = engine.pending
    assert query is not None
    if use_wine:
        wine_action = next(
            action
            for action in query.legal_actions
            if isinstance(action, UseCard) and action.card.type == "wine"
        )
        engine.submit(wine_action)
        run_queries(
            engine,
            [PassPlayer(), PassPlayer(), PassPlayer()],
            lambda e: e.pending is not None and e.pending.kind == "PLAY_PHASE",
        )
        query = engine.pending
        assert query is not None
    slash_action = next(
        action
        for action in query.legal_actions
        if isinstance(action, UseCard)
        and action.card.type == "slash"
        and action.targets == (1,)
    )
    engine.submit(slash_action)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: e.finished
        or (
            e.pending is not None
            and e.pending.kind == "PLAY_PHASE"
            and not e.state.player(1).alive
        ),
    )
    return engine


@pytest.mark.parametrize(("use_wine", "expected_hp"), [(False, 0), (True, -1)])
def test_dead_peasant_negative_or_zero_hp_snapshot_round_trips(
    use_wine: bool, expected_hp: int
) -> None:
    engine = _death_state_for(use_wine)
    assert not engine.state.player(1).alive
    assert engine.state.player(1).hp == expected_hp
    assert engine.pending is not None and engine.pending.kind == "PLAY_PHASE"
    pool = build_candidate_pool(
        engine.pending,
        seed=0,
        learning_seat=engine.pending.actor,
        engine=engine,
    )
    snapshot = build_visible_snapshot(
        engine.pending,
        seed=0,
        learning_seat=engine.pending.actor,
        candidate_pool=pool,
        teacher_version="ai-v16",
    )
    dead = snapshot["body"]["view"]["players"][1]
    assert dead["alive"] is False
    assert dead["hp"] == expected_hp
    loaded = load_snapshot(snapshot_json(snapshot))
    assert loaded["body"]["view"]["players"][1]["hp"] == expected_hp
    assert loaded == snapshot

"""可见快照 → 状态 / 动作特征（ai-neural-pilot 票 02 / spec §4.2）。

纯 Python（不 import NumPy）。测试钉住：冻结维数 / schema、快照边界（隐藏处理牌、手牌顺序、
候选顺序、种子 / 老师版本不进特征）、真实引擎快照的 transform / designation / 性别 / 自用牌
计数、已保存快照与实时编码逐项一致、跨进程 / 不同 ``PYTHONHASHSEED`` 一致、距离推导与
value / 动作推理边界。
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT / "tools", ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from sgs.data import load_content_pack  # noqa: E402
from sgs.effects import check_count  # noqa: E402
from sgs.engine import Engine  # noqa: E402
from sgs.state import ENGINE_LEVEL_FACT_CLASSES, UseCard  # noqa: E402
from sgs_doudizhu import DOUDIZHU_DECK_PROFILE  # noqa: E402
from sgs_neural.features import (  # noqa: E402
    ACTION_FEATURE_DIM,
    ACTION_FEATURE_LAYOUT,
    ACTION_KINDS,
    CARD_TYPE_IDS,
    FACT_CLASSES,
    FEATURE_SCHEMA_SHA,
    FeatureError,
    STATE_FEATURE_DIM,
    STATE_FEATURE_LAYOUT,
    derived_distance,
    encode_action_features,
    encode_state_features,
    snapshot_action_features,
)
from sgs_neural.model import ModelError, ReferenceModel, deterministic_choice  # noqa: E402
from sgs_neural.queries import (  # noqa: E402
    build_candidate_pool,
    candidate_identity_key,
)
from sgs_neural.snapshot import (  # noqa: E402
    build_visible_snapshot,
    load_snapshot,
    snapshot_json,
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


def _snapshot(
    seed: int = 0,
    *,
    hands: tuple[tuple[int, ...], ...] = ((), (), ()),
    equips: tuple[tuple[int, ...], ...] = ((), (), ()),
    deck: tuple[int, ...] | None = None,
    learning_seat: int = 0,
):
    engine, query = _state(
        seed, hands=hands, equips=equips, deck=deck
    )
    pool = build_candidate_pool(
        query, seed=seed, learning_seat=learning_seat, engine=engine
    )
    snapshot = build_visible_snapshot(
        query,
        seed=seed,
        learning_seat=learning_seat,
        candidate_pool=pool,
        teacher_version="ai-v16",
        policy_version="feature-test",
        code_commit="test",
        environment={"test": True},
        feature_encoder_sha="test-encoder-sha",
        feature_schema_sha=FEATURE_SCHEMA_SHA,
    )
    return engine, query, pool, snapshot


def _distinct_source_faces(count: int = 3) -> tuple[int, ...]:
    chosen: list[int] = []
    seen: set[tuple[str, str | None, int | None]] = set()
    for type_id in ("dodge", "peach", "nullify", "crossbow", "chitu", "axe"):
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
    raise AssertionError("来源牌不足")


def _probe_model(actions: list[tuple[float, ...]]):
    """把变化最大的动作特征维接成 logit 的稀疏参照模型。

    新公开材料特征可能让多个候选在该维同分；优先取“变化最大且唯一最大”的维，
    避免稀疏参照模型在反序输入时按顺序打破并列、把测试变成顺序依赖。
    """
    probe = ReferenceModel()
    spans = {
        index: max(action[index] for action in actions)
        - min(action[index] for action in actions)
        for index in range(ACTION_FEATURE_DIM)
    }
    unique_max = [
        index
        for index, span in spans.items()
        if span > 0
        and sum(
            action[index] == max(item[index] for item in actions)
            for action in actions
        )
        == 1
    ]
    candidates = unique_max or list(spans)
    varying = max(candidates, key=lambda index: spans[index])
    probe.parameters["action_w1"][0][varying] = 1.0
    probe.parameters["action_w2"][0][0] = 1.0
    probe.parameters["policy_w1"][0][128] = 1.0
    probe.parameters["policy_w2"][0][0] = 1.0
    return probe, varying


@pytest.fixture(scope="module")
def basic_snapshot() -> dict:
    slash = cards_of_type(PACK, "slash")[0]
    dodge = cards_of_type(PACK, "dodge")[0]
    _, _, _, snapshot = _snapshot(
        5,
        hands=((slash, dodge), (), ()),
        deck=None,
    )
    return snapshot


@pytest.fixture(scope="module")
def special_snapshot() -> dict:
    spear = cards_of_type(PACK, "serpent_spear")[0]
    borrowed = cards_of_type(PACK, "borrowed_sword")[0]
    weapon_1 = cards_of_type(PACK, "crossbow")[0]
    weapon_2 = cards_of_type(PACK, "double_sword")[0]
    sources = _distinct_source_faces(3)
    _, _, pool, snapshot = _snapshot(
        7,
        hands=((borrowed, sources[0], sources[1], sources[2]), (), ()),
        equips=((spear,), (weapon_1,), (weapon_2,)),
    )
    assert any("transform" in item.sources for item in pool.candidates)
    assert any("designation" in item.sources for item in pool.candidates)
    return snapshot


def _feature_digest(snapshot: dict) -> str:
    state = encode_state_features(snapshot)
    actions = list(snapshot_action_features(snapshot))
    text = json.dumps(
        {"state": list(state), "actions": [list(item) for item in actions]},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_feature_dimensions_layouts_and_vocabularies_are_frozen() -> None:
    assert STATE_FEATURE_DIM == 1847
    assert ACTION_FEATURE_DIM == 254
    assert sum(dim for _, dim in STATE_FEATURE_LAYOUT) == STATE_FEATURE_DIM
    assert sum(dim for _, dim in ACTION_FEATURE_LAYOUT) == ACTION_FEATURE_DIM
    assert FEATURE_SCHEMA_SHA == (
        "c1e1260f832db621e6900da014bcf6eb495fe6cf154a5ba170a3a57fee5cffb2"
    )
    assert CARD_TYPE_IDS == tuple(sorted(set(card.type for card in PACK.deck.cards)))
    assert FACT_CLASSES == tuple(sorted(ENGINE_LEVEL_FACT_CLASSES))
    assert "UseCard" in ACTION_KINDS and "EndPhase" in ACTION_KINDS


def test_state_and_action_vectors_have_exact_frozen_lengths_and_are_finite(
    basic_snapshot: dict,
) -> None:
    state = encode_state_features(basic_snapshot)
    assert len(state) == STATE_FEATURE_DIM
    assert all(isinstance(value, float) for value in state)
    assert all(math.isfinite(value) for value in state)
    actions = list(snapshot_action_features(basic_snapshot))
    assert actions
    assert all(len(action) == ACTION_FEATURE_DIM for action in actions)
    assert all(all(math.isfinite(value) for value in action) for action in actions)
    mask = basic_snapshot["body"]["candidate_mask"]
    assert list(mask) == [True] * len(actions)


def test_header_seed_teacher_and_code_never_change_features(
    basic_snapshot: dict,
) -> None:
    baseline = _feature_digest(basic_snapshot)
    changed = copy.deepcopy(basic_snapshot)
    changed["header"]["game_seed"] = 123456789
    changed["header"]["teacher_version"] = "ai-v999"
    changed["header"]["policy_version"] = "other-policy"
    changed["header"]["code_commit"] = "deadbeef"
    changed["header"]["environment"] = {"different": True}
    changed["header"]["feature_encoder_sha"] = "other-encoder"
    assert _feature_digest(changed) == baseline
    # body 里改候选标签（来源池）也不改动作特征 / 状态特征。
    labels = copy.deepcopy(basic_snapshot)
    labels["body"]["candidate_sources"] = [
        ["designation", "transform"] for _ in labels["body"]["candidate_sources"]
    ]
    labels["body"]["activate_skill_candidates"] = 7
    assert _feature_digest(labels) == baseline


def test_hand_equipment_and_zone_order_is_a_multiset(basic_snapshot: dict) -> None:
    state = encode_state_features(basic_snapshot)
    reordered = copy.deepcopy(basic_snapshot)
    view = reordered["body"]["view"]
    for key in (
        "self_hand",
        "discard",
        "processing",
        "revealed",
        "deck_top",
        "borrowed_hand",
        "hero_zone_cards",
    ):
        view[key] = list(reversed(view[key]))
    for player in view["players"]:
        player["equip"] = list(reversed(player["equip"]))
        player["judge"] = list(reversed(player["judge"]))
    view["self_card_use_counts"] = list(reversed(view["self_card_use_counts"]))
    view["public_counts"] = list(reversed(view["public_counts"]))
    assert encode_state_features(reordered) == state


def test_real_hand_ranks_1_1_2_6_reverse_is_bitwise_feature_equal() -> None:
    """真实牌面手牌（点数 1,1,2,6）：手牌反序后每个状态特征逐项相等。"""
    chosen: list[int] = []
    for wanted_rank in (1, 1, 2, 6):
        for card_id, card in enumerate(PACK.deck.cards):
            if card.rank == wanted_rank and card_id not in chosen:
                chosen.append(card_id)
                break
    assert len(chosen) == 4
    assert [PACK.deck.cards[card_id].rank for card_id in chosen] == [1, 1, 2, 6]
    _, _, _, snapshot = _snapshot(
        0, hands=(tuple(chosen), (), ())
    )
    view = snapshot["body"]["view"]
    faces = {
        (face["type"], face["suit"], face["rank"]): face
        for face in view["self_hand"]
    }
    wanted_faces = [
        faces[
            (
                PACK.deck.cards[card_id].type,
                PACK.deck.cards[card_id].suit.value,
                PACK.deck.cards[card_id].rank,
            )
        ]
        for card_id in chosen
    ]
    view["self_hand"] = wanted_faces
    view["players"][0]["hand_count"] = 4
    forward = encode_state_features(snapshot)
    reordered = copy.deepcopy(snapshot)
    reordered["body"]["view"]["self_hand"] = list(
        reversed(reordered["body"]["view"]["self_hand"])
    )
    backward = encode_state_features(reordered)
    assert backward == forward
    assert all(left == right for left, right in zip(forward, backward, strict=True))


def test_double_world_encoding_and_deterministic_selection_match() -> None:
    """同一可见面、交换全部未知牌 + 改变随机消耗：编码与确定性选择逐项一致。"""
    sources = _distinct_source_faces(6)
    visible_hand = sources[:4]
    top_two = sources[4:]
    hidden_1 = cards_of_type(PACK, "dodge")[-1]
    hidden_2 = cards_of_type(PACK, "peach")[-1]
    if hidden_1 in sources or hidden_2 in sources:
        hidden_1 = cards_of_type(PACK, "dodge")[-2]
        hidden_2 = cards_of_type(PACK, "peach")[-2]
    used = set(visible_hand) | set(top_two) | {hidden_1, hidden_2}
    rest = tuple(
        card_id for card_id in range(len(PACK.deck.cards)) if card_id not in used
    )
    deal = whiteboard_deal(0)
    pve = deal.rule_config.pve
    assert pve is not None

    def world(seat1_hand, seat2_hand, tail, engine_seed, snapshot_seed):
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
        query = engine.pending
        assert query is not None and query.kind == "PLAY_PHASE"
        pool = build_candidate_pool(
            query, seed=snapshot_seed, learning_seat=0, engine=engine
        )
        snapshot = build_visible_snapshot(
            query,
            seed=snapshot_seed,
            learning_seat=0,
            candidate_pool=pool,
            teacher_version="ai-v16",
        )
        return engine, query, pool, snapshot

    first = world((hidden_1,), (hidden_2,), rest, 0, 0)
    second = world(
        (hidden_2,), (hidden_1,), tuple(reversed(rest)), 987654321, 1
    )
    _, _, pool_a, snap_a = first
    _, _, pool_b, snap_b = second
    assert snap_a["header"]["game_seed"] != snap_b["header"]["game_seed"]
    assert snap_a["body"] == snap_b["body"]
    assert pool_a.keys == pool_b.keys

    state_a = encode_state_features(snap_a)
    state_b = encode_state_features(snap_b)
    assert state_a == state_b
    actions_a = list(snapshot_action_features(snap_a))
    actions_b = list(snapshot_action_features(snap_b))
    assert actions_a == actions_b
    probe, varying = _probe_model(actions_a)
    mask_a = snap_a["body"]["candidate_mask"]
    mask_b = snap_b["body"]["candidate_mask"]
    chosen_a = probe.choose(state_a, actions_a, mask_a)
    chosen_b = probe.choose(state_b, actions_b, mask_b)
    assert chosen_a == chosen_b
    assert pool_a.keys[chosen_a] == pool_b.keys[chosen_b]
    assert actions_a[chosen_a][varying] == max(
        action[varying] for action in actions_a
    )


def test_state_features_change_when_public_facts_change(basic_snapshot: dict) -> None:
    baseline = encode_state_features(basic_snapshot)

    changed_gender = copy.deepcopy(basic_snapshot)
    player = changed_gender["body"]["view"]["players"][0]
    player["gender"] = "female" if player["gender"] != "female" else "male"
    assert encode_state_features(changed_gender) != baseline

    changed_counts = copy.deepcopy(basic_snapshot)
    changed_counts["body"]["view"]["self_card_use_counts"] = [["slash", 2]]
    assert encode_state_features(changed_counts) != baseline

    changed_public = copy.deepcopy(basic_snapshot)
    changed_public["body"]["view"]["public_counts"].append(
        {"owner": 0, "seat": 1, "kind": "move:DRAW", "count": 9}
    )
    assert encode_state_features(changed_public) != baseline


def test_recent_public_history_keeps_time_order_and_the_last_sixteen(
    basic_snapshot: dict,
) -> None:
    template = copy.deepcopy(basic_snapshot)
    history = []
    for index in range(20):
        history.append(
            {
                "seq": index,
                "kind": "delta",
                "fact_class": "move:DRAW",
                "actor": index % 3,
                "targets": [index % 3] if index % 2 else [],
                "window": None,
                "cause": None,
                "payload": {"hidden_count": index % 4, "count": index},
            }
        )
    template["body"]["view"]["public_history"] = history
    long_features = encode_state_features(template)
    trimmed = copy.deepcopy(template)
    trimmed["body"]["view"]["public_history"] = history[-16:]
    assert encode_state_features(trimmed) == long_features

    reordered = copy.deepcopy(trimmed)
    reordered["body"]["view"]["public_history"] = list(
        reversed(trimmed["body"]["view"]["public_history"])
    )
    assert encode_state_features(reordered) != long_features


def test_processing_hidden_count_is_a_count_and_hidden_faces_are_irrelevant(
    basic_snapshot: dict,
) -> None:
    hidden_query = basic_snapshot["body"]["view"]
    visible = cards_of_type(PACK, "dodge")[0]
    hidden_a = cards_of_type(PACK, "peach")[0]
    hidden_b = cards_of_type(PACK, "peach")[1]
    engine, query = _state(
        0,
        hands=((visible,), (), ()),
        deck=None,
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)

    def snap(processing, concealed):
        view = query.view.model_copy(
            update={
                "processing": engine.state.refs(processing),
                "processing_concealed": concealed,
            }
        )
        changed = query.model_copy(update={"view": view})
        return build_visible_snapshot(
            changed,
            seed=0,
            learning_seat=0,
            candidate_pool=pool,
            teacher_version="ai-v16",
        )

    first = snap((visible, hidden_a), (hidden_a,))
    second = snap((visible, hidden_b), (hidden_b,))
    assert first["body"] == second["body"]
    assert encode_state_features(first) == encode_state_features(second)
    assert first["body"]["view"]["processing_hidden_count"] == 1
    one_hidden = encode_state_features(first)
    two_hidden = snap((visible, hidden_a, hidden_b), (hidden_a, hidden_b))
    assert two_hidden["body"]["view"]["processing_hidden_count"] == 2
    assert encode_state_features(two_hidden) != one_hidden


def test_saved_snapshot_reencodes_exactly_and_selection_is_identical(
    special_snapshot: dict,
) -> None:
    live_state = encode_state_features(special_snapshot)
    live_actions = list(snapshot_action_features(special_snapshot))
    reloaded = load_snapshot(snapshot_json(special_snapshot))
    assert encode_state_features(reloaded) == live_state
    assert list(snapshot_action_features(reloaded)) == live_actions

    reloaded_actions = list(snapshot_action_features(reloaded))
    probe, varying = _probe_model(live_actions)
    mask = reloaded["body"]["candidate_mask"]
    live_choice = probe.choose(live_state, live_actions, mask)
    assert live_choice == probe.choose(
        encode_state_features(reloaded), reloaded_actions, reloaded["body"]["candidate_mask"]
    )
    assert live_actions[live_choice][varying] == max(
        action[varying] for action in live_actions
    )


def test_candidate_order_is_semantic_and_masked_logits_are_equivariant(
    special_snapshot: dict,
) -> None:
    state = encode_state_features(special_snapshot)
    candidates = special_snapshot["body"]["candidates"]
    actions = list(snapshot_action_features(special_snapshot))
    signatures = special_snapshot["body"]["candidate_material_signatures"]
    keys = [
        candidate_identity_key(
            json.dumps(candidate, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            signature,
        )
        for candidate, signature in zip(candidates, signatures, strict=True)
    ]

    # 用稀疏权重把“动作特征第 j 维”接成 logit；检验选中的语义候选不随排列变化。
    probe, varying = _probe_model(actions)
    mask = [True] * len(actions)
    chosen = probe.choose(state, actions, mask)
    reversed_actions = list(reversed(actions))
    reversed_keys = list(reversed(keys))
    chosen_reversed = probe.choose(state, reversed_actions, list(reversed(mask)))
    assert reversed_keys[chosen_reversed] == keys[chosen]

    # 遮罩给第一条候选打上 -inf（模型内部把无效位置遮住）时不会被选。
    masked = [False] + [True] * (len(actions) - 1)
    chosen_masked = probe.choose(state, actions, masked)
    assert masked[chosen_masked]
    with pytest.raises(ModelError):
        probe.choose(state, actions, [False] * len(actions))


def test_single_candidate_variable_k_and_empty_candidate_fail_closed(
    basic_snapshot: dict,
) -> None:
    state = encode_state_features(basic_snapshot)
    actions = list(snapshot_action_features(basic_snapshot))
    model = ReferenceModel()
    assert deterministic_choice([0.25], [True]) == 0
    for count in (1, 2, min(3, len(actions))):
        if count <= len(actions):
            selected_logits, value = model.score(state, actions[:count], [True] * count)
            assert len(selected_logits) == count
            assert isinstance(value, float)
    with pytest.raises(ModelError):
        model.score(state, [], [])
    with pytest.raises(ModelError):
        model.choose(state, actions, [False] * len(actions))


def test_missing_or_illegal_candidates_and_non_play_snapshot_fail_closed(
    basic_snapshot: dict,
) -> None:
    good = basic_snapshot["body"]["candidates"][0]
    with pytest.raises(FeatureError):
        encode_action_features({"kind": "UseCard"})
    with pytest.raises(FeatureError):
        encode_action_features({"kind": "NotAnAction"})
    broken = copy.deepcopy(good)
    broken["card"]["type"] = "not_a_real_card"
    with pytest.raises(FeatureError):
        encode_action_features(broken)
    too_many_sources = copy.deepcopy(good)
    if "card" in too_many_sources:
        too_many_sources["card"]["virtual_sources"] = [
            good["card"],
            good["card"],
            good["card"],
        ]
        with pytest.raises(FeatureError):
            encode_action_features(too_many_sources)
    not_play = copy.deepcopy(basic_snapshot)
    not_play["body"]["query_kind"] = "DODGE"
    with pytest.raises(FeatureError):
        encode_state_features(not_play)


def test_target_and_designation_order_are_semantic() -> None:
    base = {
        "kind": "UseCard",
        "card": {
            "type": "slash",
            "name": "杀",
            "suit": "spade",
            "rank": 7,
            "slot": None,
            "attack_range": None,
            "color": "black",
            "virtual": False,
            "virtual_sources": [],
        },
        "targets": [0, 1],
        "designations": [2, 1],
    }
    swapped_targets = copy.deepcopy(base)
    swapped_targets["targets"] = [1, 0]
    assert encode_action_features(base) != encode_action_features(swapped_targets)
    swapped_designations = copy.deepcopy(base)
    swapped_designations["designations"] = [1, 2]
    assert encode_action_features(base) != encode_action_features(
        swapped_designations
    )
    missing_targets = copy.deepcopy(base)
    del missing_targets["targets"]
    with pytest.raises(FeatureError):
        encode_action_features(missing_targets)


def test_action_features_keep_ordered_virtual_sources(
    special_snapshot: dict,
) -> None:
    source_candidates = [
        candidate
        for candidate in special_snapshot["body"]["candidates"]
        if candidate.get("card", {}).get("virtual_sources")
    ]
    assert source_candidates
    candidate = copy.deepcopy(source_candidates[0])
    first = encode_action_features(candidate)
    sources = candidate["card"]["virtual_sources"]
    if len(sources) >= 2:
        reversed_candidate = copy.deepcopy(candidate)
        reversed_candidate["card"]["virtual_sources"] = list(reversed(sources))
        assert encode_action_features(reversed_candidate) != first


def test_candidate_slash_legality_matches_engine_check_count() -> None:
    """本编码器不生成“杀余量”数值；当前合法性只看引擎候选遮罩。

    用真实引擎跨一次【杀】使用，比较 ``check_count`` 与完整候选池里的【杀】是否存在。
    """
    slashes = tuple(cards_of_type(PACK, "slash")[:2])
    used = set(slashes)
    deck = tuple(
        card_id
        for card_id, card in enumerate(PACK.deck.cards)
        if card_id not in used and card.type != "crossbow"
    )
    engine, query = _state(0, hands=(slashes, (), ()), deck=deck)
    first_slashes = [
        action
        for action in query.legal_actions
        if isinstance(action, UseCard) and action.card.type == "slash"
    ]
    assert first_slashes
    remaining = [card for card in query.view.self_hand if card.type == "slash"]
    assert remaining
    assert check_count(engine.state, 0, remaining[0]) is False
    engine.submit(first_slashes[0])
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: e.pending is not None
        and e.pending.kind == "PLAY_PHASE"
        and e.pending.actor == 0,
    )
    second = engine.pending
    assert second is not None and second.kind == "PLAY_PHASE"
    still_in_hand = [card for card in second.view.self_hand if card.type == "slash"]
    assert still_in_hand
    assert check_count(engine.state, 0, still_in_hand[0]) is True
    pool = build_candidate_pool(second, seed=0, learning_seat=0, engine=engine)
    assert not any(
        isinstance(candidate.action, UseCard)
        and candidate.action.card.type == "slash"
        for candidate in pool.candidates
    )
    snapshot = build_visible_snapshot(
        second,
        seed=0,
        learning_seat=0,
        candidate_pool=pool,
        teacher_version="ai-v16",
    )
    counts = dict(snapshot["body"]["view"]["self_card_use_counts"])
    assert counts.get("slash", 0) == 1
    # 编码器没有把 raw 计数换算成“余量”并自行加/删候选；候选遮罩与引擎一致全为真。
    assert all(snapshot["body"]["candidate_mask"])
    assert not any(
        isinstance(candidate["card"] if "card" in candidate else None, dict)
        and candidate.get("kind") == "UseCard"
        and candidate["card"].get("type") == "slash"
        for candidate in snapshot["body"]["candidates"]
    )


def test_derived_distance_uses_alive_ring_and_attack_defense_horses() -> None:
    horse_offense = cards_of_type(PACK, "chitu")[0]
    horse_defense = cards_of_type(PACK, "dilu")[0]
    _, _, _, plain = _snapshot(11, hands=((cards_of_type(PACK, "slash")[0],), (), ()))
    _, _, _, armed = _snapshot(
        11,
        hands=((cards_of_type(PACK, "slash")[0],), (), ()),
        equips=((horse_offense,), (horse_defense,), ()),
    )
    plain_view = plain["body"]["view"]
    armed_view = armed["body"]["view"]
    assert derived_distance(plain_view, 0, 0) == 0
    assert derived_distance(plain_view, 0, 1) == 1
    assert derived_distance(armed_view, 0, 1) == 1  # 1 - 1 + 1，下限 1
    armed_without_offense = copy.deepcopy(armed_view)
    armed_without_offense["players"][0]["equip"] = []
    assert derived_distance(armed_without_offense, 0, 1) == 2
    defense_only = copy.deepcopy(plain_view)
    defense_only["players"][1]["equip"] = copy.deepcopy(
        armed_view["players"][1]["equip"]
    )
    assert derived_distance(defense_only, 0, 1) == 2
    dead_target = copy.deepcopy(plain_view)
    dead_target["players"][1]["alive"] = False
    assert derived_distance(dead_target, 0, 1) == 0
    # 3 人存活环：跳过阵亡座位后剩下两名存活者的距离仍为 1。
    dead_middle = copy.deepcopy(plain_view)
    dead_middle["players"][1]["alive"] = False
    assert derived_distance(dead_middle, 0, 2) == 1


def test_cross_process_with_different_pythonhashseed_is_identical(
    basic_snapshot: dict, tmp_path: Path
) -> None:
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(basic_snapshot, ensure_ascii=False), encoding="utf-8")
    expected = _feature_digest(basic_snapshot)
    code = (
        "import json,hashlib,sys;"
        "sys.path[:0]=[r'%s',r'%s'];"
        "from sgs_neural.features import encode_state_features,snapshot_action_features;"
        "s=json.load(open(sys.argv[1],encoding='utf-8'));"
        "st=encode_state_features(s);"
        "acts=list(snapshot_action_features(s));"
        "t=json.dumps({'state':list(st),'actions':[list(a) for a in acts]},"
        "ensure_ascii=False,separators=(',',':'),sort_keys=True);"
        "print(hashlib.sha256(t.encode('utf-8')).hexdigest())"
    ) % (str(ROOT / "tools"), str(ROOT / "src"))
    for hash_seed in ("1", "777"):
        env = dict(os.environ)
        env["PYTHONHASHSEED"] = hash_seed
        result = subprocess.run(
            [sys.executable, "-c", code, str(path)],
            cwd=ROOT,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        assert result.stdout.strip() == expected


def test_material_before_features_are_the_last_two_log1p_counts(
    basic_snapshot: dict,
) -> None:
    candidate = basic_snapshot["body"]["candidates"][0]
    one = encode_action_features(candidate, material_signature=(0, 1))
    two = encode_action_features(candidate, material_signature=(0, 2))
    assert len(one) == len(two) == ACTION_FEATURE_DIM
    assert one[:-2] == two[:-2]
    assert one[-2:] == (math.log1p(0), math.log1p(1))
    assert two[-2:] == (math.log1p(0), math.log1p(2))
    with pytest.raises(FeatureError):
        encode_action_features(candidate, material_signature=(0, -1))
    with pytest.raises(FeatureError):
        encode_action_features(candidate, material_signature=(0,))

"""完整候选与老师映射（ai-neural-pilot 票 01 / spec §4.3）。

落点 = ``tools/sgs_neural/queries.py`` 的公开面：

- ``PLAY_PHASE`` 的完整候选 = ``legal_actions ∪ transform_actions ∪ designation_actions``；
- 规范化键忽略 ``answers_seq`` / 物理 ``card_id``，按固定语义键排序、去重；
- 同面复制牌**先经真实引擎验证等价**才合并，有差异保留在报告里并停机；
- 老师 ``ActivateSkill`` 转化用引擎同源解析映射回唯一候选；
- 缺候选 / 非 ``PLAY_PHASE`` / 预发动非空 / 映射不唯一 / 非法老师动作全部 fail-closed。
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import inspect
import json
import sys
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT / "tools", ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from sgs.data import CardTagType, Identity, RuleConfig, load_content_pack  # noqa: E402
from ai_eval.versions import load_version  # noqa: E402
from sgs.engine import Engine, Outcome, ai_stream, dump_journal  # noqa: E402
from sgs.state import (  # noqa: E402
    ActivateSkill,
    CardRef,
    CardTag,
    EndPhase,
    FactKind,
    PublicEvent,
    Query,
    Reforge,
    UseCard,
)
from sgs_doudizhu import DOUDIZHU_DECK_PROFILE  # noqa: E402
import sgs_neural.queries as queries_module  # noqa: E402
from sgs_neural.queries import (  # noqa: E402
    SAME_FACE_POLICY_SEMANTIC_V1,
    SAME_FACE_POLICY_SEMANTIC_V2,
    SAME_FACE_POLICY_STRICT,
    CandidateError,
    SameFaceConflictError,
    SameFaceGroup,
    SameFaceReport,
    TeacherMappingError,
    build_candidate_pool,
    canonical_action_key,
    candidate_identity_key,
    material_before_counts,
    material_signature_for_action,
    normalize_action,
    public_candidate_groups,
    public_candidates,
    resolve_teacher_action,
    same_face_equivalence_report,
    validate_same_face_policy,
    _drive_one_action,
    _semantic_scope_action,
    _query_semantic_signature,
    _semantic_candidate_keys,
)
from sgs_neural.participants import (  # noqa: E402
    LearningSession,
    PlaceholderPolicy,
    PolicyActionError,
    outcome_label,
    run_v16_whiteboard_game,
)
from sgs_neural.whiteboard import whiteboard_deal, whiteboard_engine  # noqa: E402
import sgs_neural.collect as collect_module  # noqa: E402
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
    card_overrides: dict[int, dict[str, object]] | None = None,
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
    if card_overrides:
        cards = list(state.cards)
        for card_id, updates in card_overrides.items():
            cards[card_id] = cards[card_id].model_copy(update=updates)
        state = state.model_copy(update={"cards": tuple(cards)})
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


def _same_face_slashes() -> tuple[int, int]:
    groups: dict[tuple[str, str | None, int | None], list[int]] = defaultdict(list)
    for card_id, card in enumerate(PACK.deck.cards):
        if card.type == "slash":
            groups[(card.type, card.suit, card.rank)].append(card_id)
    for ids in groups.values():
        if len(ids) >= 2:
            return ids[0], ids[1]
    raise AssertionError("standard_ex_160 里应有一对同面【杀】")


def _distinct_source_faces(count: int = 6) -> tuple[int, ...]:
    """六张不同牌面的非【杀】手牌（丈八蛇矛的来源）。"""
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


def _play_phase_query_for(
    seed: int, *, hands, equips, deck=None, card_overrides=None
):
    return _state(
        seed,
        hands=hands,
        equips=equips,
        deck=deck,
        card_overrides=card_overrides,
    )


def _order_1962_fixture():
    """Codex 1962 诊断的 seed 0 合成夹具（不是压力局）。"""
    deal = whiteboard_deal(0)
    pve = deal.rule_config.pve
    assert pve is not None
    spear = cards_of_type(PACK, "serpent_spear")[0]
    armor = cards_of_type(PACK, "vine_armor")[0]
    seats = [
        SeatSpec(
            alive=seat != 2,
            hp=0 if seat == 2 else spec.hp,
            hp_max=spec.hp_max + spec.hp_max_bonus,
            identity=pve.identities[seat],
            identity_visible=True,
            gender=spec.gender,
            kingdom=spec.kingdom,
            hand=((69,), (), ())[seat],
            equip=((spear,), (armor,), ())[seat],
        )
        for seat, spec in enumerate(pve.seats)
    ]
    used = (69, 75, 82, 157, spear, armor)
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=(75, 82, 157, *deck_excluding(PACK, *used)),
        turn_seat=0,
        rule_config=deal.rule_config,
    )
    state.player(0).global_skills = ["mode.doudizhu.feiyang", "mode.doudizhu.bahu"]
    engine = Engine.from_state(state, seed=0)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: e.pending is not None
        and e.pending.kind == "PLAY_PHASE"
        and e.pending.actor == 0,
    )
    query = engine.pending
    assert query is not None and query.kind == "PLAY_PHASE"
    actions = [
        action
        for action in query.transform_actions
        if action.targets == (1,)
        and action.card.virtual_sources in ((69, 75), (69, 157))
    ]
    assert len(actions) == 2
    return engine, query, actions


def _incomplete_public_graph_query():
    """CABA 不完整公开图：只有 (C,A) 与 (C,A) 两条有序组合的合成询问。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    peach = cards_of_type(PACK, "peach")[0]
    slash_a, slash_b = _same_face_slashes()
    _, query = _play_phase_query_for(
        0,
        hands=((dodge, slash_a, peach, slash_b), (), ()),
        equips=((), (), ()),
    )
    refs = {card.card_id: card for card in query.view.self_hand}
    single_a = UseCard(answers_seq=query.seq, card=refs[slash_a], targets=(1,))
    single_b = UseCard(answers_seq=query.seq, card=refs[slash_b], targets=(1,))
    pair_a = UseCard(
        answers_seq=query.seq,
        card=CardRef(
            card_id=-10001,
            type="slash",
            name="杀",
            virtual_sources=(dodge, slash_a),
        ),
        targets=(1,),
    )
    pair_b = UseCard(
        answers_seq=query.seq,
        card=CardRef(
            card_id=-10002,
            type="slash",
            name="杀",
            virtual_sources=(dodge, slash_b),
        ),
        targets=(1,),
    )
    query = query.model_copy(
        update={
            "legal_actions": (single_a, single_b),
            "transform_actions": (pair_a, pair_b),
            "designation_actions": (),
        }
    )
    return query


def _submit_from_pool(engine, query, predicate):
    """从完整候选里取一条 action 提交，推进到下一次询问前停下并核对只提交一次。"""
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    candidate = next(candidate for candidate in pool.candidates if predicate(candidate.action))
    engine.submit(candidate.action)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: e.finished
        or (e.pending is not None and e.pending.seq > query.seq),
    )
    accepted = [
        record
        for record in engine.records
        if record.kind == "action"
        and record.seq > query.seq
        and record.accepted is True
    ]
    assert len(accepted) == 1, "一次完整候选只应产生一条已接受动作"
    return candidate, engine.pending, accepted[0]


# ---------------------------------------------------------------------------
# 1) 基本：完整并集、语义键、固定顺序、老师直接映射
# ---------------------------------------------------------------------------


def test_the_candidate_pool_is_the_union_of_the_three_engine_pools() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    engine, query = _play_phase_query_for(
        0, hands=((slash,), (), ()), equips=((), (), ())
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)

    raw = (
        tuple(query.legal_actions)
        + tuple(query.transform_actions)
        + tuple(query.designation_actions)
    )
    assert raw, "白板出牌阶段至少要能结束出牌"
    # 每个实际池成员都在公开候选里（同基础动作 + 同公开材料签名），且没有按老师短名单删候选。
    raw_keys = {_identity(action, query) for action in raw}
    assert raw_keys == set(pool.keys)
    assert any(isinstance(action, EndPhase) for action in query.legal_actions)
    assert any(isinstance(action, EndPhase) for action in pool.actions)
    assert pool.keys == tuple(sorted(pool.keys, key=pool.sort_key))
    assert len(set(pool.keys)) == len(pool.keys), "重复候选必须去重"
    assert all(pool.candidate_mask)


def _key(action, query) -> str:
    return canonical_action_key(action, view=query.view)


def _identity(action, query) -> str:
    return candidate_identity_key(
        _key(action, query),
        material_signature_for_action(action, material_before_counts(query)),
    )


def _group_identity(group) -> str:
    return candidate_identity_key(group.key, group.material_signature)


def test_answers_seq_is_ignored_in_the_candidate_key_but_kept_for_submission() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    engine, query = _play_phase_query_for(
        0, hands=((slash,), (), ()), equips=((), (), ())
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    action = next(action for action in query.legal_actions if isinstance(action, UseCard))
    assert action.answers_seq == query.seq
    assert all(candidate.action.answers_seq == query.seq for candidate in pool.candidates)
    assert _key(action, query) == _key(action.model_copy(update={"answers_seq": query.seq + 99}), query)


def test_the_teacher_mapping_accepts_a_direct_candidate_and_rejects_off_pool_actions() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    engine, query = _play_phase_query_for(
        0, hands=((slash,), (), ()), equips=((), (), ())
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    action = next(action for action in pool.actions if isinstance(action, UseCard))
    mapping = resolve_teacher_action(pool, query, action, engine=engine)
    assert mapping.via == "direct"
    assert pool.keys[mapping.index] == mapping.key
    assert pool.actions[mapping.index] == action

    with pytest.raises(TeacherMappingError):
        resolve_teacher_action(
            pool,
            query,
            ActivateSkill(skill_id="not.a.skill", answers_seq=query.seq),
            engine=engine,
        )


def test_missing_candidates_and_non_play_phase_fail_closed_with_seed_seq_seat() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    engine, query = _play_phase_query_for(
        0, hands=((slash,), (), ()), equips=((), (), ())
    )
    empty = query.model_copy(
        update={"legal_actions": (), "transform_actions": (), "designation_actions": ()}
    )
    with pytest.raises(CandidateError) as empty_error:
        build_candidate_pool(empty, seed=0, learning_seat=0, engine=engine)
    message = str(empty_error.value)
    assert "seed=0" in message and f"seq={query.seq}" in message and "seat=0" in message

    not_play = query.model_copy(update={"kind": "DODGE"})
    with pytest.raises(CandidateError, match="PLAY_PHASE"):
        build_candidate_pool(not_play, seed=0, learning_seat=0, engine=engine)


def test_a_non_empty_preactivation_manifest_stops_the_whiteboard_candidate_build() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    engine, query = _play_phase_query_for(
        0, hands=((slash,), (), ()), equips=((), (), ())
    )
    with_preactivation = query.model_copy(
        update={"preactivations": {"hero.test.active": ()}}
    )
    with pytest.raises(CandidateError) as error:
        build_candidate_pool(
            with_preactivation, seed=0, learning_seat=0, engine=engine
        )
    message = str(error.value)
    assert "hero.test.active" in message
    assert "seed=0" in message and f"seq={query.seq}" in message
    assert "seat=0" in message


def test_a_normal_use_card_can_be_submitted_once_from_the_full_pool() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    engine, query = _play_phase_query_for(
        0,
        hands=((slash,), (), ()),
        equips=((), (), ()),
        deck=_distinct_source_faces()[:2],
    )
    candidate, next_query, accepted = _submit_from_pool(
        engine,
        query,
        lambda action: isinstance(action, UseCard)
        and action.card.type == "slash"
        and action.targets == (1,),
    )
    assert accepted.action == candidate.action
    assert next_query is not None and next_query.kind == "DODGE"


def test_end_phase_can_be_submitted_once_from_the_full_pool() -> None:
    engine, query = _play_phase_query_for(
        0, hands=((), (), ()), equips=((), (), ())
    )
    candidate, next_query, accepted = _submit_from_pool(
        engine, query, lambda action: isinstance(action, EndPhase)
    )
    assert accepted.action == candidate.action
    assert next_query is not None and next_query.kind == "PLAY_PHASE"
    assert next_query.actor != 0, "结束出牌阶段后进入下一个座位的询问"


def test_reforge_can_be_submitted_once_from_the_full_pool() -> None:
    iron_chain = cards_of_type(PACK, "iron_chain")[0]
    engine, query = _play_phase_query_for(
        0,
        hands=((iron_chain,), (), ()),
        equips=((), (), ()),
    )
    candidate, next_query, accepted = _submit_from_pool(
        engine,
        query,
        lambda action: action.kind == "Reforge" and action.card.card_id == iron_chain,
    )
    assert accepted.action == candidate.action
    assert next_query is not None and next_query.kind == "PLAY_PHASE"
    assert not any(
        record.kind == "query"
        and record.seq > query.seq
        and record.query.kind == "SELECT_CARDS"
        for record in engine.records
    ), "重铸是一次提交，不产生漏掉的后续选牌"


def test_a_zhangba_transform_can_be_submitted_once_from_the_full_pool() -> None:
    sources = _distinct_source_faces()
    spear = cards_of_type(PACK, "serpent_spear")[0]
    engine, query = _play_phase_query_for(
        0,
        hands=(sources[:4], (), ()),
        equips=((spear,), (), ()),
        deck=sources[4:],
    )
    candidate, next_query, accepted = _submit_from_pool(
        engine,
        query,
        lambda action: action.kind == "UseCard"
        and action.card.type == "slash"
        and bool(action.card.virtual_sources),
    )
    assert accepted.action == candidate.action
    assert next_query is not None and next_query.kind == "DODGE"
    assert not any(
        record.kind == "query"
        and record.seq > query.seq
        and record.query.kind == "SELECT_CARDS"
        for record in engine.records
    ), "转化按候选一次提交，不再问来源 / 目标"


def test_a_borrowed_sword_designation_can_be_submitted_once_from_the_full_pool() -> None:
    borrowed = cards_of_type(PACK, "borrowed_sword")[0]
    weapon_1 = cards_of_type(PACK, "crossbow")[0]
    weapon_2 = cards_of_type(PACK, "double_sword")[0]
    engine, query = _play_phase_query_for(
        0,
        hands=((borrowed,), (), ()),
        equips=((), (weapon_1,), (weapon_2,)),
        deck=_distinct_source_faces()[:2],
    )
    candidate, next_query, accepted = _submit_from_pool(
        engine,
        query,
        lambda action: action.kind == "UseCard"
        and action.card.type == "borrowed_sword"
        and bool(action.designations),
    )
    assert accepted.action == candidate.action
    assert next_query is not None and next_query.kind == "RESPOND"
    assert not any(
        record.kind == "query"
        and record.seq > query.seq
        and record.query.kind == "SELECT_CARDS"
        for record in engine.records
    ), "借刀按 (A, Bn) 一次提交，不再补问指定"


# ---------------------------------------------------------------------------
# 2) 丈八蛇矛：6 张可用手牌 × 2 个合法目标 = 30 种来源对×目标组合
# ---------------------------------------------------------------------------


def test_zhangba_has_all_thirty_source_pair_target_combinations() -> None:
    sources = _distinct_source_faces()
    spear = cards_of_type(PACK, "serpent_spear")[0]
    engine, query = _play_phase_query_for(
        0,
        hands=(sources[:4], (), ()),
        equips=((spear,), (), ()),
        deck=sources[4:],
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)

    transform = [
        candidate
        for candidate in pool.candidates
        if "transform" in candidate.sources
        and candidate.action.card.type == "slash"
    ]
    assert len(transform) == 30, "6 张来源两两组合 15 × 2 个目标 = 30 条"
    combos = {
        (candidate.action.card.virtual_sources, candidate.action.targets)
        for candidate in transform
    }
    assert len(combos) == 30
    assert all(len(sources_pair) == 2 for sources_pair, _targets in combos)
    assert {targets for _pair, targets in combos} == {(1,), (2,)}

    # 来源牌面顺序按引擎保留（spec §4.3 来源顺序裁定）：逆序是不同候选，不再是同键。
    chosen = transform[0].action
    reversed_sources = tuple(reversed(chosen.card.virtual_sources))
    reversed_action = chosen.model_copy(
        update={
            "card": chosen.card.model_copy(
                update={"virtual_sources": reversed_sources}
            )
        }
    )
    assert _key(chosen, query) != _key(reversed_action, query)
    other_target = next(
        candidate.action
        for candidate in transform
        if candidate.action.card.virtual_sources == chosen.card.virtual_sources
        and candidate.action.targets != chosen.targets
    )
    assert _key(chosen, query) != _key(other_target, query)


def test_zhangba_teacher_activate_skill_conversion_maps_to_the_unique_candidate() -> None:
    sources = _distinct_source_faces()
    spear = cards_of_type(PACK, "serpent_spear")[0]
    engine, query = _play_phase_query_for(
        0,
        hands=(sources[:4], (), ()),
        equips=((spear,), (), ()),
        deck=sources[4:],
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    transform = next(
        candidate
        for candidate in pool.candidates
        if "transform" in candidate.sources
        and candidate.action.card.type == "slash"
    )
    resolved = transform.action
    skill_id = next(iter(query.transform_preactivations))
    steps = query.transform_preactivations[skill_id]
    choices = tuple(f"seat:{target}" for target in resolved.targets)
    if not any(step.name == "seat" and step.min > 0 for step in steps):
        choices = ()
    teacher = ActivateSkill(
        skill_id=skill_id,
        picks=resolved.card.virtual_sources,
        choices=choices,
        answers_seq=query.seq,
    )
    mapping = resolve_teacher_action(pool, query, teacher, engine=engine)
    assert mapping.via == "conversion"
    assert mapping.key == transform.key
    assert pool.actions[mapping.index] == resolved

    # ActivateSkill 的 picks 是来源集合，引擎 resolve_conversion_confirmation 按集合比较；
    # 这与 UseCard.virtual_sources 的“来源面序是语义”不同，逆序 picks 仍映射同一条。
    reversed_picks = tuple(reversed(resolved.card.virtual_sources))
    mapping_reversed = resolve_teacher_action(
        pool,
        query,
        teacher.model_copy(update={"picks": reversed_picks}),
        engine=engine,
    )
    assert mapping_reversed.index == mapping.index

    with pytest.raises(TeacherMappingError):
        resolve_teacher_action(
            pool,
            query,
            teacher.model_copy(update={"answers_seq": query.seq - 1}),
            engine=engine,
        )


# ---------------------------------------------------------------------------
# 3) 借刀杀人：多组 (A, Bn) 完整出现，targets / designations 同时表达
# ---------------------------------------------------------------------------


def test_borrowed_sword_keeps_all_holder_target_pairs_and_never_swaps_a_b() -> None:
    borrowed = cards_of_type(PACK, "borrowed_sword")[0]
    weapon_1 = cards_of_type(PACK, "crossbow")[0]
    weapon_2 = cards_of_type(PACK, "double_sword")[0]
    engine, query = _play_phase_query_for(
        0,
        hands=((borrowed,), (), ()),
        equips=((), (weapon_1,), (weapon_2,)),
        deck=_distinct_source_faces()[:2],
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    designation = [
        candidate
        for candidate in pool.candidates
        if "designation" in candidate.sources
    ]
    assert designation, "借刀的附带指定池必须进入完整候选"
    assert all(
        candidate.action.card.type == "borrowed_sword"
        and candidate.action.targets
        and candidate.action.designations
        for candidate in designation
    )
    pairs = {
        (candidate.action.targets, candidate.action.designations)
        for candidate in designation
    }
    # 3 人环上 A=1 与 A=2 都合法，Bn 各自覆盖其余两座。
    assert {targets[0] for targets, _ in pairs} == {1, 2}
    assert {bn[0] for _, bn in pairs} == {0, 1, 2}
    assert ((1,), (2,)) in pairs and ((2,), (1,)) in pairs
    # A/B 互换不是同一条；每个组合都有自己的键。
    keys = {_key(candidate.action, query) for candidate in designation}
    assert len(keys) == len(designation) == len(pairs)
    # targets 与 designations 缺一不可：只带 targets 的形式不在完整候选里。
    bare = designation[0].action.model_copy(update={"designations": ()})
    assert _key(bare, query) not in set(pool.keys)

    for candidate in designation[:2]:
        mapping = resolve_teacher_action(
            pool, query, candidate.action, engine=engine
        )
        assert mapping.via == "direct"
        assert pool.keys[mapping.index] == candidate.key


# ---------------------------------------------------------------------------
# 4) 同面复制牌：先引擎验证等价再合并；有差异则保留并停报
# ---------------------------------------------------------------------------


def test_same_face_duplicate_cards_are_merged_only_after_engine_verification() -> None:
    first, second = _same_face_slashes()
    engine, query = _play_phase_query_for(
        0,
        hands=((first, second), (), ()),
        equips=((), (), ()),
        deck=_distinct_source_faces()[:2],
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    matching = [
        candidate
        for candidate in pool.candidates
        if isinstance(candidate.action, UseCard)
        and candidate.action.card.type == "slash"
        and candidate.action.targets == (1,)
    ]
    assert len(matching) == 1, "同面同目标的两条物理候选按语义合并成一条"
    assert pool.merged_same_face >= 1
    assert any(group.equivalent for group in pool.same_face_groups)
    merged_action = matching[0].action
    assert merged_action.card.card_id in (first, second)
    # 老师拿到任意一条物理动作，都映射到同一个合并候选。
    mapping_a = resolve_teacher_action(
        pool,
        query,
        next(
            action
            for action in query.legal_actions
            if isinstance(action, UseCard)
            and action.card.type == "slash"
            and action.card.card_id == first
            and action.targets == (1,)
        ),
        engine=engine,
    )
    mapping_b = resolve_teacher_action(
        pool,
        query,
        next(
            action
            for action in query.legal_actions
            if isinstance(action, UseCard)
            and action.card.type == "slash"
            and action.card.card_id == second
            and action.targets == (1,)
        ),
        engine=engine,
    )
    assert mapping_a.index == mapping_b.index == pool.keys.index(matching[0].key)


def test_same_face_cards_with_different_engine_state_are_kept_and_stop_the_pool() -> None:
    first, second = _same_face_slashes()
    engine, query = _play_phase_query_for(
        0,
        hands=((first, second), (), ()),
        equips=((), (), ()),
        deck=_distinct_source_faces()[:2],
    )
    engine.add_card_tag(
        second,
        CardTag(tag_type=CardTagType.PUBLIC_FACE, owner=0, skill_id="engine.public_face"),
    )
    # 标签是在走到 PLAY_PHASE 之后挂的：重新取一问，保证候选池看到新状态。
    query = engine.pending
    with pytest.raises(SameFaceConflictError) as error:
        build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    report = error.value.report
    assert report.groups
    group = next(group for group in report.groups if not group.equivalent)
    assert {action.card.card_id for action in group.actions} == {first, second}
    assert "seed=0" in str(error.value) and f"seq={query.seq}" in str(error.value)
    assert group.card_signatures
    assert any("tags" in str(item.get("path", "")) for item in group.differences)


def test_a_duplicate_key_in_the_pool_makes_the_teacher_mapping_fail_closed() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    engine, query = _play_phase_query_for(
        0, hands=((slash,), (), ()), equips=((), (), ())
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    duplicate = dataclasses.replace(
        pool,
        candidates=(pool.candidates[0], pool.candidates[0]),
        candidate_mask=(True, True),
    )
    mapping_action = duplicate.actions[0]
    with pytest.raises(TeacherMappingError, match="唯一|映射"):
        resolve_teacher_action(duplicate, query, mapping_action, engine=engine)


def _candidate_pool_binding_fault_fixture():
    engine, query, first, second = _formal_semantic_fixture()
    pool = build_candidate_pool(
        query,
        seed=0,
        learning_seat=0,
        engine=engine,
        same_face_policy=SAME_FACE_POLICY_SEMANTIC_V1,
    )
    raw_teacher = next(
        action
        for action in query.legal_actions
        if isinstance(action, UseCard)
        and action.card.type == "slash"
        and action.card.card_id == second
        and tuple(action.targets) == (2,)
    )
    group = next(
        group
        for group in pool.same_face_groups
        if group.policy == SAME_FACE_POLICY_SEMANTIC_V1
    )
    key = _identity(raw_teacher, query)
    return engine, query, pool, raw_teacher, key, group


def test_candidate_pool_binding_rejects_wrong_duplicate_merge_count() -> None:
    engine, query, pool, raw_teacher, _key, _group = _candidate_pool_binding_fault_fixture()
    corrupted = dataclasses.replace(pool, merged_same_face=pool.merged_same_face + 1)
    with pytest.raises(TeacherMappingError, match="候选重复次数"):
        resolve_teacher_action(corrupted, query, raw_teacher, engine=engine)


def test_candidate_pool_binding_rejects_tampered_same_face_group_actions() -> None:
    engine, query, pool, raw_teacher, _key, group = _candidate_pool_binding_fault_fixture()
    bad_group = dataclasses.replace(group, actions=group.actions[:1])
    corrupted = dataclasses.replace(pool, same_face_groups=(bad_group, *pool.same_face_groups[1:]))
    with pytest.raises(TeacherMappingError, match="同面组动作"):
        resolve_teacher_action(corrupted, query, raw_teacher, engine=engine)


def test_candidate_pool_binding_rejects_non_min_representative_under_semantic_policy() -> None:
    engine, query, pool, raw_teacher, key, _group = _candidate_pool_binding_fault_fixture()
    index = pool.keys.index(key)
    candidate = pool.candidates[index]
    corrupted_candidate = dataclasses.replace(candidate, action=raw_teacher)
    candidates = list(pool.candidates)
    candidates[index] = corrupted_candidate
    corrupted = dataclasses.replace(pool, candidates=tuple(candidates))
    with pytest.raises(TeacherMappingError, match="固定代表牌"):
        resolve_teacher_action(corrupted, query, raw_teacher, engine=engine)


# ---------------------------------------------------------------------------
# 5) 参与者与代答（票 01 的 participants 面；与老师映射同文件以便同源核对）
# ---------------------------------------------------------------------------

TEACHER_REF = "ai-v16"


def test_the_teacher_is_the_frozen_ai_v16_not_the_main_tree() -> None:
    session = LearningSession(
        seed=0,
        learning_seat=0,
        policy=PlaceholderPolicy(),
        teacher_ref=TEACHER_REF,
    )
    loaded = load_version(TEACHER_REF)
    assert session.report.teacher_ref == TEACHER_REF
    assert session.report.teacher_commit == loaded.commit
    assert session.teacher_version.commit == loaded.commit
    assert loaded.player_class.__module__ != "sgs.agents.heuristic"


def test_the_learning_seat_takes_only_its_own_play_phase_and_v16_answers_the_rest() -> None:
    calls: list[tuple[str, int]] = []

    class _CountingPolicy:
        def choose(self, query, candidates):
            calls.append((str(query.kind), query.actor))
            assert candidates.query_kind == "PLAY_PHASE"
            return PlaceholderPolicy().choose(query, candidates)

    session = LearningSession(
        seed=0,
        learning_seat=0,
        policy=_CountingPolicy(),
        teacher_ref=TEACHER_REF,
    )
    report = session.run()
    assert calls, "学习座位至少有一次出牌阶段决策"
    assert all(kind == "PLAY_PHASE" for kind, _actor in calls)
    assert all(actor == 0 for _kind, actor in calls), "策略只能被学习座位调用"
    assert report.learning_actions == len(calls) == report.learning_queries
    assert report.queries_by_kind["PLAY_PHASE"] > report.learning_queries
    assert report.delegated_by_kind["PLAY_PHASE"] > 0, "非学习座位的出牌阶段由 v16 代答"
    assert sum(report.delegated_by_kind.values()) == (
        sum(report.queries_by_kind.values()) - report.learning_actions
    ), "每个非学习动作恰好记一次代答，学习动作不重复计入代答"
    assert report.fallback_to_v16 == 0
    outcome = session.engine.pending_outcome
    assert outcome is not None
    assert outcome.result in {"winner", "draw"}
    assert outcome_label(outcome, 0) in {"win", "loss", "draw"}


def test_a_failing_policy_action_raises_and_never_silently_falls_back_to_v16() -> None:
    class _InvalidPolicy:
        def choose(self, query, candidates):
            return None

    session = LearningSession(
        seed=0,
        learning_seat=0,
        policy=_InvalidPolicy(),
        teacher_ref=TEACHER_REF,
    )
    with pytest.raises(PolicyActionError) as error:
        session.run()
    message = str(error.value)
    assert "seed=0" in message and "seat=0" in message
    assert session.report.policy_errors == 1
    assert session.report.fallback_to_v16 == 0
    assert session.report.learning_actions == 0


def test_the_placeholder_policy_is_deterministic_and_not_the_teacher() -> None:
    class _OneDecisionPolicy:
        def __init__(self) -> None:
            self.seen = []

        def choose(self, query, candidates):
            self.seen.append((query.seq, candidates))
            return PlaceholderPolicy().choose(query, candidates)

    policy = _OneDecisionPolicy()
    session = LearningSession(
        seed=0,
        learning_seat=0,
        policy=policy,
        teacher_ref=TEACHER_REF,
    )
    report = session.run()
    assert report.fallback_to_v16 == 0
    # 占位策略每次都在完整候选里选：EndPhase 在候选里时选它，否则取第一条。
    for _seq, candidates in policy.seen:
        action = PlaceholderPolicy().choose(None, candidates)
        assert action in candidates.actions


def test_two_v16_whiteboard_games_are_reproducible() -> None:
    for seed in (0, 7):
        first = run_v16_whiteboard_game(seed, teacher_ref=TEACHER_REF)
        second = run_v16_whiteboard_game(seed, teacher_ref=TEACHER_REF)
        assert first.finished and second.finished
        assert dump_journal(first.records) == dump_journal(second.records)
        outcome = first.pending_outcome
        assert outcome is not None
        assert outcome.result in {"winner", "draw"}
        assert hashlib.sha256(dump_journal(first.records).encode()).hexdigest() == (
            hashlib.sha256(dump_journal(second.records).encode()).hexdigest()
        )


class _ObservedV16:
    """包一层 v16，问前调用观察者（观察者看得到 engine.pending 与完整候选）。"""

    def __init__(self, inner, engine, observe) -> None:
        self._inner = inner
        self._engine = engine
        self._observe = observe

    def respond(self, query):
        self._observe(self._engine, query)
        return self._inner.respond(query)


def test_the_two_game_survey_reports_union_k_separately_from_legal_actions() -> None:
    stats = {
        "queries_by_kind": {},
        "max_legal_actions": 0,
        "max_union_candidates": 0,
        "single_candidate_queries": 0,
        "preactivation_queries": 0,
        "activate_skill_candidates": 0,
    }
    loaded = load_version(TEACHER_REF)

    current_seed = [0]

    def observe(engine, query: Query) -> None:
        kind = str(query.kind)
        stats["queries_by_kind"][kind] = stats["queries_by_kind"].get(kind, 0) + 1
        if kind != "PLAY_PHASE":
            return
        if query.preactivations:
            stats["preactivation_queries"] += 1
        stats["activate_skill_candidates"] += sum(
            1
            for action in (
                tuple(query.legal_actions)
                + tuple(query.transform_actions)
                + tuple(query.designation_actions)
            )
            if isinstance(action, ActivateSkill)
        )
        pool = build_candidate_pool(
            query,
            seed=current_seed[0],
            learning_seat=query.actor,
            engine=engine,
        )
        stats["max_legal_actions"] = max(
            stats["max_legal_actions"], len(query.legal_actions)
        )
        stats["max_union_candidates"] = max(
            stats["max_union_candidates"], len(pool)
        )
        if len(pool) == 1:
            stats["single_candidate_queries"] += 1

    for seed in (5, 19):
        current_seed[0] = seed
        engine = _whiteboard_engine(seed)
        players = [
            _ObservedV16(
                loaded.player_class(ai_stream(seed, seat)), engine, observe
            )
            for seat in range(3)
        ]
        engine.run(players)

    # 2 局烟雾（种子 5 / 19，冻结 v16）的普查读数：这是回归锚，不是正式样本。
    # A（动作特征维）由票 02 定义并冻结；本票只报告完整并集候选数 K 与询问面。
    assert stats["queries_by_kind"] == {
        "PLAY_PHASE": 315,
        "DODGE": 74,
        "RESPOND": 210,
        "SELECT_CARDS": 26,
        "SKILL_ACTIVATION": 26,
        "DISCARD": 8,
        "PEACH": 11,
        "SELECT_OPTION": 1,
    }
    assert stats["max_legal_actions"] == 17
    assert stats["max_union_candidates"] == 27
    assert stats["single_candidate_queries"] == 68
    assert stats["max_union_candidates"] > stats["max_legal_actions"] > 0, (
        "2 局烟雾里完整并集 K 必须大于只数 legal_actions 的数"
    )
    assert stats["preactivation_queries"] == 0, "白板 PLAY_PHASE 的预发动清单为空"
    assert stats["activate_skill_candidates"] == 0, "白板 PLAY_PHASE 不应出现技能骨架"


def _whiteboard_engine(seed: int):
    from sgs_neural.whiteboard import whiteboard_engine

    return whiteboard_engine(seed)


def test_outcome_label_reads_result_before_won_flags() -> None:
    draw = Outcome(result="draw", reason="both_decks_empty")
    assert outcome_label(draw, 0) == "draw"
    win = Outcome(result="winner", winners=(0, 2), reason="landlord_dead")
    assert outcome_label(win, 0) == "win"
    assert outcome_label(win, 1) == "loss"
    assert outcome_label(None, 0) == "unfinished"


def test_every_real_v16_teacher_action_maps_to_the_full_candidate_set() -> None:
    """真老师（冻结 ai-v16）在 2 局白板里的每一手都能唯一映射，含 composite。"""
    loaded = load_version("ai-v16")
    via = {"direct": 0, "conversion": 0}
    sources: dict[str, int] = {}
    seen = 0

    for seed in (5, 19):
        engine = whiteboard_engine(seed)

        class _ObservedTeacher:
            def __init__(self, inner) -> None:
                self._inner = inner

            def respond(self, query):
                action = self._inner.respond(query)
                if query.kind == "PLAY_PHASE":
                    nonlocal seen
                    pool = build_candidate_pool(
                        query, seed=seed, learning_seat=query.actor, engine=engine
                    )
                    mapping = resolve_teacher_action(
                        pool, query, action, engine=engine
                    )
                    seen += 1
                    via[mapping.via] += 1
                    for source in pool.candidates[mapping.index].sources:
                        sources[source] = sources.get(source, 0) + 1
                return action

        engine.run(
            [
                _ObservedTeacher(loaded.player_class(ai_stream(seed, seat)))
                for seat in range(3)
            ]
        )

    assert seen == 315
    assert via["direct"] + via["conversion"] == seen
    assert via["conversion"] >= 1, "真老师确实使用过转化确认 ActivateSkill"
    assert sources.get("designation", 0) >= 1, "真老师确实使用过借刀附带指定"
    assert sources.get("transform", 0) >= 1, "真老师确实使用过转化候选"


def test_candidates_do_not_read_the_teacher_and_snapshots_do_not_read_the_engine() -> None:
    queries_source = (ROOT / "tools/sgs_neural/queries.py").read_text(encoding="utf-8")
    for forbidden in ("sgs.agents.heuristic", "ai_eval", "vteacher", "sgs_train"):
        assert forbidden not in queries_source, (
            "完整候选不得依赖老师 / 短名单模块：" + forbidden
        )
    snapshot_source = (ROOT / "tools/sgs_neural/snapshot.py").read_text(encoding="utf-8")
    for forbidden in ("from sgs.engine", "import sgs.agents", "GameState."):
        assert forbidden not in snapshot_source, (
            "快照只能读 query / 候选池，不得回读引擎状态：" + forbidden
        )

# ---------------------------------------------------------------------------
# 同面手牌顺序回归（真实引擎；非登记合成局面）
# ---------------------------------------------------------------------------


def _spade_eight_slashes() -> tuple[int, int]:
    ids = [
        card_id
        for card_id, card in enumerate(PACK.deck.cards)
        if card.type == "slash"
        and card.rank == 8
        and getattr(card.suit, "value", card.suit) == "spade"
    ]
    assert len(ids) >= 2
    return ids[0], ids[1]


def _slash_pair_targeting(query, first: int, second: int, target: int):
    return [
        action
        for action in query.legal_actions
        if isinstance(action, UseCard)
        and action.card.card_id in {first, second}
        and tuple(action.targets) == (target,)
    ]


def test_same_face_nonadjacent_slashes_with_armor_report_self_hand_order_conflict() -> None:
    first, second = _spade_eight_slashes()
    assert (first, second) == (42, 43)
    middle = cards_of_type(PACK, "dodge")[0]
    for armor_type in ("renwang_shield", "vine_armor"):
        armor = cards_of_type(PACK, armor_type)[0]
        engine, query = _play_phase_query_for(
            0,
            hands=((first, middle, second), (), ()),
            equips=((), (armor,), ()),
        )
        pair = _slash_pair_targeting(query, first, second, 1)
        assert len(pair) == 2
        report = same_face_equivalence_report(engine, query, pair)
        assert not report.equivalent
        group = next(group for group in report.groups if not group.equivalent)
        assert group.card_ids == (first, second)
        assert group.card_signatures[str(first)] == group.card_signatures[str(second)]
        assert group.role_signatures[0] == group.role_signatures[1]
        assert any("self_hand" in str(item.get("path", "")) for item in group.differences)
        assert all(
            str(item.get("path", "")).startswith("query.view.self_hand")
            for item in group.differences
        )
        with pytest.raises(SameFaceConflictError) as error:
            build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
        text = str(error.value)
        assert f"牌id={first},{second}" in text
        assert "self_hand" in text
        assert "已保留全部物理候选并停止" in text


def test_same_face_adjacent_slashes_with_armor_stay_equivalent() -> None:
    first, second = _spade_eight_slashes()
    middle = cards_of_type(PACK, "dodge")[0]
    armor = cards_of_type(PACK, "renwang_shield")[0]
    engine, query = _play_phase_query_for(
        0,
        hands=((first, second, middle), (), ()),
        equips=((), (armor,), ()),
    )
    pair = _slash_pair_targeting(query, first, second, 1)
    report = same_face_equivalence_report(engine, query, pair)
    assert report.equivalent
    assert all(group.equivalent for group in report.groups)


def test_same_face_nonadjacent_slashes_enter_normal_dodge_query_and_stay_equivalent() -> None:
    first, second = _spade_eight_slashes()
    middle = cards_of_type(PACK, "dodge")[0]
    target_dodge = cards_of_type(PACK, "dodge")[1]
    engine, query = _play_phase_query_for(
        0,
        hands=((first, middle, second), (target_dodge,), ()),
        equips=((), (), ()),
    )
    pair = _slash_pair_targeting(query, first, second, 1)
    report = same_face_equivalence_report(engine, query, pair)
    assert report.equivalent
    next_engine = _drive_one_action(engine, pair[0])
    assert next_engine.pending is not None
    assert next_engine.pending.kind == "DODGE"
    assert next_engine.pending.actor == 1


def test_formal_same_face_fixture_records_hand_order_conflict_and_fields() -> None:
    # 与第一次正式执行失败同一组实体牌 / 手牌次序 / 目标藤甲；使用非登记合成局面。
    engine, query = _play_phase_query_for(
        0,
        hands=((42, 23, 43), (), ()),
        equips=((), (), (135,)),
    )
    pair = _slash_pair_targeting(query, 42, 43, 2)
    assert len(pair) == 2
    report = same_face_equivalence_report(engine, query, pair)
    assert not report.equivalent
    group = next(group for group in report.groups if not group.equivalent)
    assert group.card_ids == (42, 43)
    assert group.card_signatures["42"] == group.card_signatures["43"]
    assert group.role_signatures[0] == group.role_signatures[1]
    assert group.transition_signatures[0] != group.transition_signatures[1]
    assert group.transition_details
    assert any("self_hand" in str(item.get("path", "")) for item in group.differences)
    with pytest.raises(SameFaceConflictError) as error:
        build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    text = str(error.value)
    assert "牌id=42,43" in text
    assert "self_hand" in text


def test_semantic_v1_merges_only_hand_order_and_uses_min_card_representative() -> None:
    first, second = _spade_eight_slashes()
    middle = cards_of_type(PACK, "dodge")[0]
    for armor_type in ("renwang_shield", "vine_armor"):
        armor = cards_of_type(PACK, armor_type)[0]
        engine, query = _play_phase_query_for(
            0,
            hands=((first, middle, second), (), ()),
            equips=((), (armor,), ()),
        )
        pair = _slash_pair_targeting(query, first, second, 1)
        report = same_face_equivalence_report(
            engine, query, pair, policy=SAME_FACE_POLICY_SEMANTIC_V1
        )
        assert report.equivalent and report.policy == SAME_FACE_POLICY_SEMANTIC_V1
        group = report.groups[0]
        assert group.policy == SAME_FACE_POLICY_SEMANTIC_V1
        assert group.semantic_only and group.representative_card_id == first
        assert "仅自身手牌排列不同" in (group.reason or "")
        assert not group.differences

        pool = build_candidate_pool(
            query,
            seed=0,
            learning_seat=0,
            engine=engine,
            same_face_policy=SAME_FACE_POLICY_SEMANTIC_V1,
        )
        assert pool.same_face_policy == SAME_FACE_POLICY_SEMANTIC_V1
        candidate = next(
            candidate
            for candidate in pool.candidates
            if candidate.key == _identity(pair[0], query)
        )
        assert candidate.action.card.card_id == first
        mapping_first = resolve_teacher_action(
            pool,
            query,
            next(
                action
                for action in query.legal_actions
                if isinstance(action, UseCard)
                and action.card.card_id == first
                and action.card.type == "slash"
                and action.targets == (1,)
            ),
            engine=engine,
        )
        mapping_second = resolve_teacher_action(
            pool,
            query,
            next(
                action
                for action in query.legal_actions
                if isinstance(action, UseCard)
                and action.card.card_id == second
                and action.card.type == "slash"
                and action.targets == (1,)
            ),
            engine=engine,
        )
        assert mapping_first.index == mapping_second.index
        assert mapping_first.key == mapping_second.key == _identity(pair[0], query)
        # 同一局面默认（strict）仍必须拒绝手牌顺序差异。
        with pytest.raises(SameFaceConflictError):
            build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)


def test_semantic_v1_keeps_tag_and_zhangba_source_strict_checks() -> None:
    first, second = _same_face_slashes()
    engine, query = _play_phase_query_for(
        0,
        hands=((first, second), (), ()),
        equips=((), (), ()),
        deck=_distinct_source_faces()[:2],
    )
    engine.add_card_tag(
        second,
        CardTag(tag_type=CardTagType.PUBLIC_FACE, owner=0, skill_id="engine.public_face"),
    )
    query = engine.pending
    pair = _slash_pair_targeting(query, first, second, 1)
    report = same_face_equivalence_report(
        engine, query, pair, policy=SAME_FACE_POLICY_SEMANTIC_V1
    )
    assert not report.equivalent
    assert any(
        "tags" in str(item.get("path", ""))
        for group in report.groups
        for item in group.differences
    )

    engine, query, dup1, dup2, other = _zhangba_mixed_same_face_state()
    engine.mark_card_face_public(dup2, owner=0)
    pair = _zhangba_mixed_actions(query, dup1, dup2, other, target=1)
    report = same_face_equivalence_report(
        engine, query, pair, policy=SAME_FACE_POLICY_SEMANTIC_V1
    )
    assert not report.equivalent
    group = next(group for group in report.groups if not group.equivalent)
    assert group.semantic_only is False


def test_semantic_candidate_keys_preserve_source_multiplicity_and_union_dedup() -> None:
    engine, query, first, second = _formal_semantic_fixture()
    union, per_source = _semantic_candidate_keys(query)
    legal = per_source["legal"]
    assert len(legal) > len(set(legal)), "同面物理动作在各来源内必须保留重复次数"
    assert len(union) == len(set(union))
    assert set(union) == set(legal) | set(per_source["transform"]) | set(per_source["designation"])


def test_public_history_comparison_uses_normalized_content_not_just_length() -> None:
    engine, query = _play_phase_query_for(
        0,
        hands=((cards_of_type(PACK, "slash")[0],), (), ()),
        equips=((), (), ()),
    )
    base = PublicEvent(
        seq=1,
        kind=FactKind.ANSWER,
        fact_class="answer:UseCard",
        actor=0,
        targets=(),
        window=None,
        payload={"n": 1},
    )
    changed = dataclasses.replace(base, payload={"n": 2})
    view_a = query.view.model_copy(update={"public_history": (base,)})
    view_b = query.view.model_copy(update={"public_history": (changed,)})
    query_a = query.model_copy(update={"view": view_a})
    query_b = query.model_copy(update={"view": view_b})
    assert len(query_a.view.public_history) == len(query_b.view.public_history) == 1
    assert _query_semantic_signature(query_a) != _query_semantic_signature(query_b)


def test_same_face_policy_versions_are_explicit_and_strict_is_default() -> None:
    assert SAME_FACE_POLICY_STRICT == "strict"
    assert SAME_FACE_POLICY_SEMANTIC_V1 == "semantic-v1"
    assert SAME_FACE_POLICY_SEMANTIC_V2 == "semantic-v2"
    for policy in (
        SAME_FACE_POLICY_STRICT,
        SAME_FACE_POLICY_SEMANTIC_V1,
        SAME_FACE_POLICY_SEMANTIC_V2,
    ):
        assert validate_same_face_policy(policy) == policy
    with pytest.raises(CandidateError, match="same_face_policy"):
        validate_same_face_policy("semantic-v3")
    first, second = _spade_eight_slashes()
    middle = cards_of_type(PACK, "dodge")[0]
    armor = cards_of_type(PACK, "renwang_shield")[0]
    engine, query = _play_phase_query_for(
        0,
        hands=((first, middle, second), (), ()),
        equips=((), (armor,), ()),
    )
    pair = _slash_pair_targeting(query, first, second, 1)
    v2_report = same_face_equivalence_report(
        engine, query, pair, policy=SAME_FACE_POLICY_SEMANTIC_V2
    )
    assert v2_report.equivalent
    assert v2_report.policy == SAME_FACE_POLICY_SEMANTIC_V2


def test_formal_same_face_fixture_semantic_v1_merges_exact_failure_group() -> None:
    engine, query = _play_phase_query_for(
        0,
        hands=((42, 23, 43), (), ()),
        equips=((), (), (135,)),
    )
    pair = _slash_pair_targeting(query, 42, 43, 2)
    report = same_face_equivalence_report(
        engine, query, pair, policy=SAME_FACE_POLICY_SEMANTIC_V1
    )
    assert report.equivalent
    group = report.groups[0]
    assert group.semantic_only and group.strict_equivalent is False
    assert group.representative_card_id == 42
    assert report.policy == SAME_FACE_POLICY_SEMANTIC_V1
    # 原严格默认模式仍拒绝这个正式失败的同牌面组。
    with pytest.raises(SameFaceConflictError):
        build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    pool = build_candidate_pool(
        query,
        seed=0,
        learning_seat=0,
        engine=engine,
        same_face_policy=SAME_FACE_POLICY_SEMANTIC_V1,
    )
    candidate = next(
        candidate
        for candidate in pool.candidates
        if candidate.key == _identity(pair[0], query)
    )
    assert candidate.action.card.card_id == 42


def test_collection_batch_defaults_semantic_v2_while_lower_levels_default_strict() -> None:
    assert inspect.signature(build_candidate_pool).parameters["same_face_policy"].default == "strict"
    assert inspect.signature(collect_module.collect_game).parameters["same_face_policy"].default == "strict"
    assert inspect.signature(collect_module.collect_dataset).parameters["same_face_policy"].default == "semantic-v2"
    assert inspect.signature(LearningSession.__init__).parameters["same_face_policy"].default == "strict"


class _ForcedTeacherVersion:
    """测试老师：首问选择指定的非代表牌，其余沿用真实 v16。"""

    def __init__(self, real, *, card_id: int, target: int) -> None:
        self.real = real
        self.commit = real.commit
        self.card_id = int(card_id)
        self.target = int(target)
        self.forced = False
        self.forced_seq: int | None = None

    def player_class(self, stream):
        real_player = self.real.player_class(stream)
        version = self

        class _Player:
            def respond(self, query):
                if (
                    not version.forced
                    and query.kind == "PLAY_PHASE"
                    and query.actor == 0
                ):
                    for action in query.legal_actions:
                        if (
                            isinstance(action, UseCard)
                            and action.card.type == "slash"
                            and action.card.card_id == version.card_id
                            and tuple(action.targets) == (version.target,)
                        ):
                            version.forced = True
                            version.forced_seq = int(query.seq)
                            return action
                return real_player.respond(query)

        return _Player()


def _semantic_collection_fixture(*, armor: int | None = None):
    first, second = _spade_eight_slashes()
    middle = cards_of_type(PACK, "dodge")[0]
    target_dodge = cards_of_type(PACK, "dodge")[1]
    hands = ((first, middle, second), (target_dodge,), ())
    equips = ((), (), ())
    if armor is not None:
        hands = ((first, middle, second), (), ())
        equips = ((), (armor,), ())
    engine, query = _play_phase_query_for(0, hands=hands, equips=equips)
    return engine, query, first, second


def _formal_semantic_fixture():
    # 与正式失败相同的牌号 / 手牌顺序 / 目标藤甲，但为非登记合成局面。
    engine, query = _play_phase_query_for(
        0,
        hands=((42, 23, 43), (), ()),
        equips=((), (), (135,)),
    )
    return engine, query, 42, 43


def test_collection_submits_teacher_raw_card_and_maps_label_to_semantic_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, query, first, second = _formal_semantic_fixture()
    semantic_pool = build_candidate_pool(
        query,
        seed=0,
        learning_seat=0,
        engine=engine,
        same_face_policy=SAME_FACE_POLICY_SEMANTIC_V1,
    )
    raw_teacher = next(
        action
        for action in query.legal_actions
        if isinstance(action, UseCard)
        and action.card.type == "slash"
        and action.card.card_id == second
        and tuple(action.targets) == (2,)
    )
    raw_key = canonical_action_key(raw_teacher, view=query.view)
    group = next(group for group in semantic_pool.same_face_groups if group.key == raw_key)
    group_identity = _group_identity(group)
    candidate = next(
        candidate for candidate in semantic_pool.candidates if candidate.key == group_identity
    )
    assert candidate.action.card.card_id == first, "模型动作面代表牌是最小 card_id"
    mapping = resolve_teacher_action(semantic_pool, query, raw_teacher, engine=engine)
    assert mapping.index == semantic_pool.keys.index(group_identity)

    version = _ForcedTeacherVersion(load_version(TEACHER_REF), card_id=second, target=2)
    monkeypatch.setattr(collect_module, "whiteboard_engine", lambda seed: engine)
    spec = collect_module.GameSpec(
        seed=0, game_index=0, split="train", split_index=0, learning_seat=0
    )
    decisions, game = collect_module.collect_game(
        spec,
        teacher_version=version,
        environment={"mode": "test"},
        same_face_policy=SAME_FACE_POLICY_SEMANTIC_V1,
    )
    assert version.forced and version.forced_seq is not None
    assert game["error"] is None
    decision = next(
        record for record in decisions if record["seq"] == version.forced_seq
    )
    assert decision["teacher"]["index"] == mapping.index
    assert decision["teacher"]["key"] == group_identity
    assert decision["snapshot"]["body"]["candidates"][mapping.index] == decision["teacher"]["action"]
    assert decision["snapshot"]["header"]["environment"]["same_face_policy"] == SAME_FACE_POLICY_SEMANTIC_V1

    accepted = [
        record
        for record in engine.records
        if record.kind == "action"
        and record.accepted
        and getattr(getattr(record, "action", None), "answers_seq", None)
        == version.forced_seq
    ]
    assert len(accepted) == 1
    assert isinstance(accepted[0].action, UseCard)
    assert accepted[0].action.card.card_id == second, "采集必须实际提交老师原始动作"
    assert accepted[0].action.card.card_id != candidate.action.card.card_id


def test_learning_session_model_side_submits_min_representative_card() -> None:
    engine, query, first, second = _formal_semantic_fixture()
    semantic_pool = build_candidate_pool(
        query,
        seed=0,
        learning_seat=0,
        engine=engine,
        same_face_policy=SAME_FACE_POLICY_SEMANTIC_V1,
    )
    target_action = next(
        action
        for action in query.legal_actions
        if isinstance(action, UseCard)
        and action.card.type == "slash"
        and action.card.card_id == first
        and tuple(action.targets) == (2,)
    )
    target_key = canonical_action_key(target_action, view=query.view)
    group = next(group for group in semantic_pool.same_face_groups if group.key == target_key)
    group_identity = _group_identity(group)
    candidate = next(
        candidate for candidate in semantic_pool.candidates if candidate.key == group_identity
    )
    assert candidate.action.card.card_id == first

    class _PickSemanticCandidate:
        def __init__(self, key: str) -> None:
            self.key = key

        def choose(self, query, candidates):
            for key, action in zip(candidates.keys, candidates.actions, strict=True):
                if key == self.key:
                    return action
            return PlaceholderPolicy().choose(query, candidates)

    session = LearningSession(
        seed=0,
        learning_seat=0,
        policy=_PickSemanticCandidate(group_identity),
        engine=engine,
        teacher_ref=TEACHER_REF,
        same_face_policy=SAME_FACE_POLICY_SEMANTIC_V1,
    )
    report = session.run()
    assert report.same_face_policy == SAME_FACE_POLICY_SEMANTIC_V1
    candidate_seen = next(
        record
        for record in engine.records
        if record.kind == "action"
        and record.accepted
        and getattr(getattr(record, "action", None), "answers_seq", None) == int(query.seq)
    )
    assert isinstance(candidate_seen.action, UseCard)
    assert candidate_seen.action.card.card_id == first, "模型 / 参照用固定代表牌"
    assert report.fallback_to_v16 == 0


def test_learning_session_default_strict_still_rejects_hand_order_conflict() -> None:
    engine, query, first, second = _formal_semantic_fixture()
    session = LearningSession(
        seed=0,
        learning_seat=0,
        policy=PlaceholderPolicy(),
        engine=engine,
        teacher_ref=TEACHER_REF,
    )
    with pytest.raises(SameFaceConflictError) as error:
        session.run()
    assert session.report.same_face_policy == SAME_FACE_POLICY_STRICT
    assert "policy=strict" in str(error.value)
    assert f"牌id={first},{second}" in str(error.value)


# ---------------------------------------------------------------------------
# 6) 复审修复：混合同面来源 / 老师原始动作合法性 / 非学习席预发动
# ---------------------------------------------------------------------------


def _zhangba_mixed_same_face_state():
    dup1, dup2 = _same_face_slashes()
    other = cards_of_type(PACK, "peach")[0]
    spear = cards_of_type(PACK, "serpent_spear")[0]
    drawn = (
        cards_of_type(PACK, "nullify")[0],
        cards_of_type(PACK, "crossbow")[0],
    )
    engine, query = _play_phase_query_for(
        0,
        hands=((dup1, dup2, other), (), ()),
        equips=((spear,), (), ()),
        deck=drawn,
    )
    return engine, query, dup1, dup2, other


def _zhangba_mixed_actions(query, dup1, dup2, other, target=1):
    return [
        action
        for action in query.transform_actions
        if action.card.type == "slash"
        and action.targets == (target,)
        and other in set(action.card.virtual_sources)
        and set(action.card.virtual_sources) & {dup1, dup2}
    ]


def test_zhangba_mixed_same_face_and_different_face_sources_merge_per_target() -> None:
    engine, query, dup1, dup2, other = _zhangba_mixed_same_face_state()
    pair_target_1 = _zhangba_mixed_actions(query, dup1, dup2, other, target=1)
    pair_target_2 = _zhangba_mixed_actions(query, dup1, dup2, other, target=2)
    assert len(pair_target_1) == 2 and len(pair_target_2) == 2
    assert (dup1, dup2) != tuple(reversed((dup1, dup2)))
    assert all(set(action.card.virtual_sources) >= {other} for action in pair_target_1)

    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    mixed = [
        candidate
        for candidate in pool.candidates
        if "transform" in candidate.sources
        and candidate.action.card.type == "slash"
        and other in set(candidate.action.card.virtual_sources)
        and set(candidate.action.card.virtual_sources) & {dup1, dup2}
    ]
    assert {(candidate.action.targets) for candidate in mixed} == {(1,), (2,)}
    assert len(mixed) == 2, "混合同面来源对每个目标合并成一条候选"
    assert len({candidate.key for candidate in mixed}) == 2, "不同目标不能合成一条"
    assert any(
        group.equivalent
        and any(other in set(action.card.virtual_sources) for action in group.actions)
        for group in pool.same_face_groups
    )

    report = same_face_equivalence_report(engine, query, pair_target_1)
    assert report.equivalent, "同面 A1/A2 + 异面 B 在真实引擎转移下等价"
    assert all(group.equivalent for group in report.groups)


def test_zhangba_mixed_same_face_sources_with_real_tag_difference_stop_merging() -> None:
    engine, query, dup1, dup2, other = _zhangba_mixed_same_face_state()
    engine.mark_card_face_public(dup2, owner=0)
    pair = _zhangba_mixed_actions(query, dup1, dup2, other, target=1)
    report = same_face_equivalence_report(engine, query, pair)
    assert not report.equivalent
    group = next(group for group in report.groups if not group.equivalent)
    assert group.reason and "引擎状态" in group.reason
    assert any("tags" in str(item.get("path", "")) or "zone" in str(item.get("path", "")) for item in group.differences)
    assert {dup1, dup2} <= {
        card_id
        for action in group.actions
        for card_id in action.card.virtual_sources
    }

    with pytest.raises(SameFaceConflictError) as error:
        build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    assert error.value.report.groups


def test_teacher_mapping_rejects_stale_answers_seq_and_reversed_virtual_sources() -> None:
    sources = _distinct_source_faces()
    spear = cards_of_type(PACK, "serpent_spear")[0]
    engine, query = _play_phase_query_for(
        0,
        hands=(sources[:4], (), ()),
        equips=((spear,), (), ()),
        deck=sources[4:],
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    candidate = next(
        candidate
        for candidate in pool.candidates
        if "transform" in candidate.sources
        and candidate.action.card.type == "slash"
        and len(candidate.action.card.virtual_sources) == 2
    )
    mapping = resolve_teacher_action(pool, query, candidate.action, engine=engine)
    assert mapping.via == "direct"
    assert mapping.index == pool.keys.index(candidate.key)

    stale = candidate.action.model_copy(update={"answers_seq": query.seq - 1})
    with pytest.raises(TeacherMappingError, match="answers_seq"):
        resolve_teacher_action(pool, query, stale, engine=engine)

    reversed_sources = tuple(reversed(candidate.action.card.virtual_sources))
    assert reversed_sources != candidate.action.card.virtual_sources
    reversed_action = candidate.action.model_copy(
        update={
            "card": candidate.action.card.model_copy(
                update={"virtual_sources": reversed_sources}
            )
        }
    )
    with pytest.raises(TeacherMappingError, match="原始动作"):
        resolve_teacher_action(pool, query, reversed_action, engine=engine)


def test_teacher_mapping_rejects_a_query_that_is_no_longer_current() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    engine, query = _play_phase_query_for(
        0,
        hands=((slash,), (), ()),
        equips=((), (), ()),
        deck=_distinct_source_faces()[:2],
    )
    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    action = next(
        candidate.action
        for candidate in pool.candidates
        if isinstance(candidate.action, UseCard)
        and candidate.action.card.type == "slash"
        and candidate.action.targets == (1,)
    )
    engine.submit(action)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: e.pending is not None and e.pending.seq > query.seq,
    )
    with pytest.raises(TeacherMappingError, match="当前"):
        resolve_teacher_action(pool, query, action, engine=engine)


def test_a_non_learning_play_phase_preactivation_stops_before_delegation() -> None:
    from sgs_neural.whiteboard import whiteboard_engine

    engine = whiteboard_engine(0)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: e.pending is not None
        and e.pending.kind == "PLAY_PHASE"
        and e.pending.actor != 0,
    )
    query = engine.pending
    assert query is not None
    mutated = query.model_copy(
        update={"preactivations": {"hero.test.active": ()}}
    )
    engine.pending = mutated

    class _PolicyMustNotRun:
        def choose(self, query, candidates):
            raise AssertionError("非学习席预发动不得进入策略")

    session = LearningSession(
        seed=0,
        learning_seat=0,
        policy=_PolicyMustNotRun(),
        engine=engine,
        teacher_ref=TEACHER_REF,
    )
    with pytest.raises(CandidateError) as error:
        session.run()
    assert "hero.test.active" in str(error.value)
    assert "seed=0" in str(error.value) and "seat=" in str(error.value)
    assert session.report.preactivation_queries == 1
    assert session.report.fallback_to_v16 == 0
    assert session.report.delegated_by_kind.get("PLAY_PHASE", 0) == 0
    assert engine.pending is mutated, "预发动检查必须发生在提交 / 代答之前"

def test_zhangba_preserves_engine_source_face_order_on_real_cards() -> None:
    """真实引擎裁定：10/113 都是红桃6桃、69 是方块8闪；(69,113) 与 (10,69) 顺序不同。"""
    peach_10, peach_113, dodge_69 = 10, 113, 69
    assert PACK.deck.cards[peach_10].type == "peach"
    assert PACK.deck.cards[peach_113].type == "peach"
    assert (PACK.deck.cards[peach_10].suit, PACK.deck.cards[peach_10].rank) == (
        PACK.deck.cards[peach_113].suit,
        PACK.deck.cards[peach_113].rank,
    )
    assert PACK.deck.cards[dodge_69].type == "dodge"
    spear = cards_of_type(PACK, "serpent_spear")[0]
    engine, query = _play_phase_query_for(
        0,
        hands=((peach_10, peach_113, dodge_69), (), ()),
        equips=((spear,), (), ()),
        deck=(0, 1),
    )
    forward = next(
        action
        for action in query.transform_actions
        if action.card.type == "slash"
        and action.targets == (1,)
        and action.card.virtual_sources == (dodge_69, peach_113)
    )
    backward = next(
        action
        for action in query.transform_actions
        if action.card.type == "slash"
        and action.targets == (1,)
        and action.card.virtual_sources == (peach_10, dodge_69)
    )
    forward_face = normalize_action(forward, view=query.view)
    backward_face = normalize_action(backward, view=query.view)
    assert "card_id" not in json.dumps(forward_face, ensure_ascii=False)
    assert [card["type"] for card in forward_face["card"]["virtual_sources"]] == [
        "dodge",
        "peach",
    ]
    assert [card["type"] for card in backward_face["card"]["virtual_sources"]] == [
        "peach",
        "dodge",
    ]
    assert _key(forward, query) != _key(backward, query)

    pool = build_candidate_pool(query, seed=0, learning_seat=0, engine=engine)
    keys = {candidate.key for candidate in pool.candidates}
    assert _identity(forward, query) in keys
    assert _identity(backward, query) in keys, "不同来源面序必须各自保留，不得按多重集合并"

    def after_use(action):
        clone = copy.deepcopy(engine)
        clone.submit(action)
        run_queries(
            clone,
            [PassPlayer(), PassPlayer(), PassPlayer()],
            lambda e: e.pending is not None and e.pending.seq > query.seq,
        )
        processing = list(clone.state.processing)
        run_queries(
            clone,
            [PassPlayer(), PassPlayer(), PassPlayer()],
            lambda e: e.finished
            or (e.pending is not None and e.pending.kind == "PLAY_PHASE"),
        )
        return processing, list(clone.state.discard)

    forward_processing, forward_discard = after_use(forward)
    backward_processing, backward_discard = after_use(backward)
    assert forward_processing == [dodge_69, peach_113]
    assert backward_processing == [peach_10, dodge_69]
    assert forward_discard == [dodge_69, peach_113]
    assert backward_discard == [peach_10, dodge_69]
    assert forward_processing != backward_processing
    assert forward_discard != backward_discard

def test_teacher_mapping_rejects_a_misbound_candidate_pool() -> None:
    slash = cards_of_type(PACK, "slash")[0]
    other_card = cards_of_type(PACK, "crossbow")[0]
    engine_a, query_a = _play_phase_query_for(
        0,
        hands=((slash,), (), ()),
        equips=((), (), ()),
        deck=_distinct_source_faces()[:2],
    )
    engine_b, query_b = _play_phase_query_for(
        0,
        hands=((slash, other_card), (), ()),
        equips=((), (), ()),
        deck=_distinct_source_faces()[:2],
    )
    assert (query_a.seq, query_a.actor, query_a.kind) == (
        query_b.seq,
        query_b.actor,
        query_b.kind,
    ), "构造错绑夹具要求同 seq / actor / kind"
    pool_a = build_candidate_pool(query_a, seed=0, learning_seat=0, engine=engine_a)
    pool_b = build_candidate_pool(query_b, seed=0, learning_seat=0, engine=engine_b)
    assert pool_a.keys != pool_b.keys
    action = next(
        candidate.action
        for candidate in pool_a.candidates
        if isinstance(candidate.action, UseCard)
        and candidate.action.card.type == "slash"
        and candidate.action.targets == (1,)
    )
    with pytest.raises(TeacherMappingError, match="候选池|绑定"):
        resolve_teacher_action(pool_b, query_a, action, engine=engine_a)

    # 同集合但排序错。
    forged_order = dataclasses.replace(
        pool_a,
        candidates=tuple(reversed(pool_a.candidates)),
        candidate_mask=tuple(reversed(pool_a.candidate_mask)),
    )
    with pytest.raises(TeacherMappingError, match="候选池|绑定"):
        resolve_teacher_action(forged_order, query_a, action, engine=engine_a)

    # 来源标签错。
    candidates = list(pool_a.candidates)
    first = candidates[0]
    wrong_label = next(
        label for label in ("legal", "transform", "designation") if label not in first.sources
    )
    candidates[0] = dataclasses.replace(first, sources=(wrong_label,))
    forged_sources = dataclasses.replace(pool_a, candidates=tuple(candidates))
    with pytest.raises(TeacherMappingError, match="候选池|来源|绑定"):
        resolve_teacher_action(forged_sources, query_a, action, engine=engine_a)


# ---------------------------------------------------------------------------
# 7) semantic-v2：恰好两张有序实体来源的虚拟牌；其它形状 strict
# ---------------------------------------------------------------------------


def _v2_zhangba_fixture():
    engine, query = _play_phase_query_for(
        0,
        hands=((45, 0, 153, 38, 44), (), ()),
        equips=((51,), (85,), ()),
    )
    actions = [
        action
        for action in query.transform_actions
        if isinstance(action, UseCard)
        and action.card.type == "slash"
        and action.targets == (1,)
        and tuple(action.card.virtual_sources) in {(38, 44), (38, 45)}
    ]
    assert len(actions) == 2
    return engine, query, actions


def _three_same_face_diamond_jack_dodges() -> tuple[int, int, int]:
    ids = [
        card_id
        for card_id, card in enumerate(PACK.deck.cards)
        if card.type == "dodge"
        and getattr(card.suit, "value", card.suit) == "diamond"
        and card.rank == 11
    ]
    assert len(ids) == 3
    return ids[0], ids[1], ids[2]


def _v2_three_dodge_fixture():
    first, second, third = _three_same_face_diamond_jack_dodges()
    engine, query = _play_phase_query_for(
        0,
        hands=((first, 38, 0, third, second), (), ()),
        equips=((51,), (135,), ()),
    )
    actions = [
        action
        for action in query.transform_actions
        if isinstance(action, UseCard)
        and action.card.type == "slash"
        and action.targets == (1,)
        and 38 in action.card.virtual_sources
        and set(action.card.virtual_sources) & {first, second, third}
    ]
    assert len(actions) == 3
    return engine, query, actions, (first, second, third)


def _reforge_same_face_fixture():
    # 两张原本同面的方块 J【闪】在本地状态里改成同面【铁索连环】；不改内容包。
    engine, query = _play_phase_query_for(
        0,
        hands=((74, 0, 75), (), ()),
        equips=((), (), ()),
        card_overrides={
            74: {"type": "iron_chain", "name": "铁索连环"},
            75: {"type": "iron_chain", "name": "铁索连环"},
        },
    )
    actions = [
        action
        for action in query.legal_actions
        if isinstance(action, Reforge) and action.card.card_id in {74, 75}
    ]
    assert len(actions) == 2
    return engine, query, actions


def _single_source_virtual_fixture():
    # 关羽【武圣】：同面红桃 6【桃】10 / 113 各作单来源虚拟【杀】；非白板将池夹具，
    # 只用来钉 semantic-v2 不接纳单来源虚拟牌的边界。
    armor = 135
    hand = (10, 0, 113)
    seats = [
        SeatSpec(
            hp=4,
            hp_max=4,
            identity=Identity.LORD,
            identity_visible=True,
            hero="guanyu",
            hand=hand,
            equip=(),
        ),
        SeatSpec(
            hp=4,
            hp_max=4,
            identity=Identity.REBEL,
            identity_visible=True,
            hand=(),
            equip=(armor,),
        ),
        SeatSpec(
            hp=4,
            hp_max=4,
            identity=Identity.REBEL,
            identity_visible=True,
            hand=(),
            equip=(),
        ),
        SeatSpec(
            hp=4,
            hp_max=4,
            identity=Identity.REBEL,
            identity_visible=True,
            hand=(),
            equip=(),
        ),
    ]
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, *hand, armor),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=0)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: e.pending is not None
        and e.pending.kind == "PLAY_PHASE"
        and e.pending.actor == 0,
    )
    query = engine.pending
    assert query is not None
    actions = [
        action
        for action in query.transform_actions
        if isinstance(action, UseCard)
        and action.card.type == "slash"
        and tuple(action.card.virtual_sources) in {(10,), (113,)}
        and action.targets == (1,)
    ]
    assert len(actions) == 2
    return engine, query, actions


def _seven_action_branch_query():
    engine, query = _play_phase_query_for(
        0,
        hands=((18, 19, 2, 3, 4, 6, 23, 32), (), ()),
        equips=((), (), ()),
    )
    assert len(query.legal_actions) == 7
    return engine, query


def test_semantic_v2_merges_two_source_virtual_group_and_records_role_vector() -> None:
    engine, query, actions = _v2_zhangba_fixture()
    assert all(len(action.card.virtual_sources) == 2 for action in actions)
    assert len({canonical_action_key(action, view=query.view) for action in actions}) == 1

    group_key = canonical_action_key(actions[0], view=query.view)
    v1 = same_face_equivalence_report(
        engine, query, actions, policy=SAME_FACE_POLICY_SEMANTIC_V1
    )
    assert not v1.equivalent
    v2 = same_face_equivalence_report(
        engine, query, actions, policy=SAME_FACE_POLICY_SEMANTIC_V2
    )
    assert v2.equivalent and v2.policy == SAME_FACE_POLICY_SEMANTIC_V2
    group = v2.groups[0]
    assert group.policy == SAME_FACE_POLICY_SEMANTIC_V2
    assert group.semantic_only and group.strict_equivalent is False
    assert group.representative_role_ids == (38, 44)

    pool = build_candidate_pool(
        query,
        seed=0,
        learning_seat=0,
        engine=engine,
        same_face_policy=SAME_FACE_POLICY_SEMANTIC_V2,
    )
    pool_group = next(
        group for group in pool.same_face_groups if group.key == group_key
    )
    assert pool_group.equivalent
    assert pool_group.representative_role_ids == (38, 44)
    pool_group_identity = _group_identity(pool_group)
    candidate = next(
        candidate for candidate in pool.candidates
        if candidate.key == pool_group_identity
    )
    assert tuple(candidate.action.card.virtual_sources) == (38, 44)
    raw = next(
        action for action in actions
        if tuple(action.card.virtual_sources) == (38, 45)
    )
    mapping = resolve_teacher_action(pool, query, raw, engine=engine)
    assert mapping.index == pool.keys.index(pool_group_identity)


def test_semantic_v2_merges_three_same_face_diamond_jack_dodge_sources() -> None:
    engine, query, actions, dodge_ids = _v2_three_dodge_fixture()
    assert len(actions) == 3
    assert {action.card.virtual_sources[1] for action in actions} == set(dodge_ids)
    assert len({canonical_action_key(action, view=query.view) for action in actions}) == 1

    for policy in (SAME_FACE_POLICY_STRICT, SAME_FACE_POLICY_SEMANTIC_V1):
        report = same_face_equivalence_report(engine, query, actions, policy=policy)
        assert not report.equivalent

    report = same_face_equivalence_report(
        engine, query, actions, policy=SAME_FACE_POLICY_SEMANTIC_V2
    )
    assert report.equivalent
    group = report.groups[0]
    assert group.policy == SAME_FACE_POLICY_SEMANTIC_V2
    assert group.representative_role_ids == (38, min(dodge_ids))
    assert len(group.actions) == 3

    pool = build_candidate_pool(
        query,
        seed=0,
        learning_seat=0,
        engine=engine,
        same_face_policy=SAME_FACE_POLICY_SEMANTIC_V2,
    )
    pooled = next(
        pooled_group for pooled_group in pool.same_face_groups
        if pooled_group.key == group.key
    )
    assert pooled.representative_role_ids == (38, min(dodge_ids))
    assert len(pooled.actions) == 3
    pooled_identity = _group_identity(pooled)
    for raw in actions:
        mapping = resolve_teacher_action(pool, query, raw, engine=engine)
        assert mapping.index == pool.keys.index(pooled_identity)


def test_semantic_v2_rejects_8_vs_7_next_candidate_multiplicity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, query, actions = _v2_zhangba_fixture()
    _branch_engine, branch7 = _seven_action_branch_query()
    # 8 条物理动作 / 7 条物理动作，规范化并集相同；只改变候选重复次数。
    branch8 = branch7.model_copy(
        update={
            "legal_actions": (*branch7.legal_actions, branch7.legal_actions[0]),
        }
    )
    assert len(branch7.legal_actions) == 7
    assert len(branch8.legal_actions) == 8
    union7, per7 = _semantic_candidate_keys(branch7)
    union8, per8 = _semantic_candidate_keys(branch8)
    assert union7 == union8
    assert len(per7["legal"]) == 7
    assert len(per8["legal"]) == 8

    fakes = iter(
        (
            SimpleNamespace(pending=branch7),
            SimpleNamespace(pending=branch8),
        )
    )
    monkeypatch.setattr(
        "sgs_neural.queries._drive_one_action",
        lambda _engine, _action: next(fakes),
    )
    report = same_face_equivalence_report(
        engine, query, actions, policy=SAME_FACE_POLICY_SEMANTIC_V2
    )
    assert not report.equivalent


def test_semantic_v2_keeps_reforge_strict() -> None:
    engine, query, actions = _reforge_same_face_fixture()
    assert len(actions) == 2
    assert len({canonical_action_key(action, view=query.view) for action in actions}) == 1
    report = same_face_equivalence_report(
        engine, query, actions, policy=SAME_FACE_POLICY_SEMANTIC_V2
    )
    assert not report.equivalent
    group = report.groups[0]
    assert group.policy == SAME_FACE_POLICY_SEMANTIC_V2
    assert group.semantic_only is False
    assert group.strict_equivalent is False
    with pytest.raises(SameFaceConflictError):
        build_candidate_pool(
            query,
            seed=0,
            learning_seat=0,
            engine=engine,
            same_face_policy=SAME_FACE_POLICY_SEMANTIC_V2,
        )


def test_semantic_v2_keeps_single_source_virtual_strict() -> None:
    engine, query, actions = _single_source_virtual_fixture()
    assert all(len(action.card.virtual_sources) == 1 for action in actions)
    assert len({canonical_action_key(action, view=query.view) for action in actions}) == 1
    report = same_face_equivalence_report(
        engine, query, actions, policy=SAME_FACE_POLICY_SEMANTIC_V2
    )
    assert not report.equivalent
    group = report.groups[0]
    assert group.policy == SAME_FACE_POLICY_SEMANTIC_V2
    assert group.semantic_only is False
    assert group.strict_equivalent is False


def test_candidate_pool_binding_rejects_tampered_v2_representative_role_vector() -> None:
    engine, query, actions = _v2_zhangba_fixture()
    pool = build_candidate_pool(
        query,
        seed=0,
        learning_seat=0,
        engine=engine,
        same_face_policy=SAME_FACE_POLICY_SEMANTIC_V2,
    )
    index = next(
        index
        for index, group in enumerate(pool.same_face_groups)
        if any(len(action.card.virtual_sources) == 2 for action in group.actions)
    )
    group = pool.same_face_groups[index]
    bad_group = dataclasses.replace(group, representative_role_ids=(38, 45))
    groups = list(pool.same_face_groups)
    groups[index] = bad_group
    corrupted = dataclasses.replace(pool, same_face_groups=tuple(groups))
    raw = next(
        action for action in actions
        if tuple(action.card.virtual_sources) == (38, 45)
    )
    with pytest.raises(TeacherMappingError, match="代表角色向量"):
        resolve_teacher_action(corrupted, query, raw, engine=engine)


def test_semantic_v2_scope_accepts_exactly_two_distinct_virtual_sources() -> None:
    def virtual_action(sources):
        card = CardRef(
            card_id=-999,
            type="slash",
            name="杀",
            virtual_sources=tuple(sources),
        )
        return UseCard(card=card, targets=(1,), answers_seq=0)

    for sources, expected in (
        ((1,), False),
        ((1, 2), True),
        ((1, 1), False),
        ((1, 2, 3), False),
    ):
        assert _semantic_scope_action(
            virtual_action(sources), policy=SAME_FACE_POLICY_SEMANTIC_V2
        ) is expected, sources

    physical = CardRef(card_id=1, type="slash", name="杀")
    assert _semantic_scope_action(
        UseCard(card=physical, targets=(1,), answers_seq=0),
        policy=SAME_FACE_POLICY_SEMANTIC_V2,
    )
    assert not _semantic_scope_action(
        Reforge(card=physical, answers_seq=0),
        policy=SAME_FACE_POLICY_SEMANTIC_V2,
    )


class _ForcedVirtualTeacherVersion:
    """测试老师：在第一次学习座位出牌时强制选一条指定的两来源虚拟动作。"""

    def __init__(self, real, *, sources: tuple[int, int], target: int = 1) -> None:
        self.real = real
        self.commit = real.commit
        self.sources = tuple(sources)
        self.target = int(target)
        self.forced = False
        self.forced_seq: int | None = None

    def player_class(self, stream):
        real_player = self.real.player_class(stream)
        version = self

        class _Player:
            def respond(self, query):
                if (
                    not version.forced
                    and query.kind == "PLAY_PHASE"
                    and query.actor == 0
                ):
                    for action in query.transform_actions:
                        if (
                            isinstance(action, UseCard)
                            and action.card.type == "slash"
                            and tuple(action.card.virtual_sources) == version.sources
                            and action.targets == (version.target,)
                        ):
                            version.forced = True
                            version.forced_seq = int(query.seq)
                            return action
                return real_player.respond(query)

        return _Player()


def test_semantic_v2_collection_keeps_teacher_action_and_model_representative(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, query, actions = _v2_zhangba_fixture()
    group_key = canonical_action_key(actions[0], view=query.view)
    pool = build_candidate_pool(
        query,
        seed=0,
        learning_seat=0,
        engine=engine,
        same_face_policy=SAME_FACE_POLICY_SEMANTIC_V2,
    )
    group = next(
        group for group in pool.same_face_groups if group.key == group_key
    )
    assert group.representative_role_ids == (38, 44)

    version = _ForcedVirtualTeacherVersion(
        load_version(TEACHER_REF), sources=(38, 45), target=1
    )
    monkeypatch.setattr(collect_module, "whiteboard_engine", lambda seed: engine)
    spec = collect_module.GameSpec(
        seed=0, game_index=0, split="train", split_index=0, learning_seat=0
    )
    decisions, game = collect_module.collect_game(
        spec,
        teacher_version=version,
        environment={"mode": "test-v2"},
        same_face_policy=SAME_FACE_POLICY_SEMANTIC_V2,
    )
    assert version.forced and version.forced_seq is not None
    assert game["error"] is None
    decision = next(
        record for record in decisions if record["seq"] == version.forced_seq
    )
    assert decision["snapshot"]["header"]["environment"]["same_face_policy"] == (
        SAME_FACE_POLICY_SEMANTIC_V2
    )
    accepted = [
        record
        for record in engine.records
        if record.kind == "action"
        and record.accepted
        and getattr(getattr(record, "action", None), "answers_seq", None)
        == version.forced_seq
    ]
    assert len(accepted) == 1
    assert isinstance(accepted[0].action, UseCard)
    assert tuple(accepted[0].action.card.virtual_sources) == (38, 45)


def test_semantic_v2_learning_session_uses_representative_virtual_action() -> None:
    engine, query, actions = _v2_zhangba_fixture()
    group_key = canonical_action_key(actions[0], view=query.view)
    pool = build_candidate_pool(
        query,
        seed=0,
        learning_seat=0,
        engine=engine,
        same_face_policy=SAME_FACE_POLICY_SEMANTIC_V2,
    )
    group = next(
        group for group in pool.same_face_groups if group.key == group_key
    )
    assert group.representative_role_ids == (38, 44)
    group_identity = _group_identity(group)

    class _PickVirtualGroup:
        def choose(self, query, candidates):
            for key, action in zip(candidates.keys, candidates.actions, strict=True):
                if key == group_identity:
                    return action
            for action in candidates.actions:
                if isinstance(action, EndPhase):
                    return action
            return PlaceholderPolicy().choose(query, candidates)

    session = LearningSession(
        seed=0,
        learning_seat=0,
        policy=_PickVirtualGroup(),
        engine=engine,
        teacher_ref=TEACHER_REF,
        same_face_policy=SAME_FACE_POLICY_SEMANTIC_V2,
    )
    report = session.run()
    assert report.same_face_policy == SAME_FACE_POLICY_SEMANTIC_V2
    accepted = [
        record
        for record in engine.records
        if record.kind == "action"
        and record.accepted
        and getattr(getattr(record, "action", None), "answers_seq", None)
        == int(query.seq)
    ]
    assert len(accepted) == 1
    assert isinstance(accepted[0].action, UseCard)
    assert tuple(accepted[0].action.card.virtual_sources) == (38, 44)
    assert report.fallback_to_v16 == 0


def test_public_candidates_interface_takes_only_the_visible_query() -> None:
    assert list(inspect.signature(public_candidates).parameters) == ["query"]
    engine, query, actions = _order_1962_fixture()
    groups = public_candidates(query)
    assert len(groups) == 8
    assert engine.pending is query


def test_engine_veto_stops_a_same_signature_1962_group_without_splitting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, query, actions = _order_1962_fixture()
    original = queries_module.material_signature_for_action

    def forced(action, counts):
        if action in actions:
            return (0, 1)
        return original(action, counts)

    monkeypatch.setattr(
        queries_module, "material_signature_for_action", forced
    )
    groups = public_candidates(query)
    merged = next(
        group
        for group in groups
        if any(action in actions for action in group.actions)
    )
    assert len(merged.actions) == 2
    assert merged.material_signature == (0, 1)
    with pytest.raises(SameFaceConflictError) as error:
        build_candidate_pool(
            query,
            seed=0,
            learning_seat=0,
            engine=engine,
            same_face_policy=SAME_FACE_POLICY_SEMANTIC_V2,
        )
    assert set(error.value.report.groups[0].actions) == set(actions)


def test_engine_veto_never_changes_the_public_candidate_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    query = _incomplete_public_graph_query()
    groups = public_candidates(query)
    assert len(groups) == 2
    single_group = next(
        group
        for group in groups
        if any(
            isinstance(action, UseCard)
            and not action.card.is_virtual
            for action in group.actions
        )
    )
    assert len(single_group.actions) == 2
    assert single_group.material_signature == (1, 0)

    def equivalent_verifier(engine, query, actions, *, policy):
        return SameFaceReport(
            groups=(
                SameFaceGroup(
                    key=canonical_action_key(actions[0], view=query.view),
                    actions=tuple(actions),
                    equivalent=True,
                    policy=policy,
                ),
            ),
            policy=policy,
        )

    monkeypatch.setattr(
        queries_module, "_verify_same_face_against_engine", equivalent_verifier
    )
    equivalent_pool = build_candidate_pool(
        query,
        seed=0,
        learning_seat=0,
        engine=SimpleNamespace(),
        same_face_policy=SAME_FACE_POLICY_SEMANTIC_V2,
    )
    assert len(equivalent_pool.candidates) == len(groups) == 2

    def veto_verifier(engine, query, actions, *, policy):
        if tuple(actions) == single_group.actions:
            return SameFaceReport(
                groups=(
                    SameFaceGroup(
                        key=single_group.base_key,
                        actions=tuple(actions),
                        equivalent=False,
                        reason="controlled unsafe future",
                        policy=policy,
                    ),
                ),
                policy=policy,
            )
        return equivalent_verifier(engine, query, actions, policy=policy)

    monkeypatch.setattr(
        queries_module, "_verify_same_face_against_engine", veto_verifier
    )
    with pytest.raises(SameFaceConflictError) as error:
        build_candidate_pool(
            query,
            seed=0,
            learning_seat=0,
            engine=SimpleNamespace(),
            same_face_policy=SAME_FACE_POLICY_SEMANTIC_V2,
        )
    assert len(error.value.report.groups[0].actions) == 2
    assert public_candidates(query) == groups


def test_1962_engine_verifier_model_uses_public_candidate_count() -> None:
    _, query, _ = _order_1962_fixture()
    base_union, _ = _semantic_candidate_keys(query)
    public = public_candidates(query)
    model = queries_module._semantic_model_detail(query)
    assert len(public) == 8
    assert len(base_union) < len(public)
    assert model is not None
    assert model["candidate_count"] == len(public)


def test_1962_engine_verifier_keeps_base_paths_and_2d_model_features() -> None:
    engine, query, actions = _order_1962_fixture()
    report = same_face_equivalence_report(
        engine, query, actions, policy=SAME_FACE_POLICY_SEMANTIC_V2
    )
    group = report.groups[0]
    assert not group.equivalent
    assert {item["path"] for item in group.differences} == {
        "query.candidate_keys[1]",
        "query.model.action_features_sha256",
        "query.source_candidate_keys.transform[0]",
    }
    left, right = [item["query"]["model"] for item in group.transition_details]
    assert left["candidate_count"] == right["candidate_count"] == 3
    assert left["state_features_sha256"] == right["state_features_sha256"]
    assert left["action_features_sha256"] != right["action_features_sha256"]


def test_2d_material_signatures_split_the_1962_virtual_slashes_publicly() -> None:
    engine, query, actions = _order_1962_fixture()
    assert material_before_counts(query) == {69: 0, 75: 1, 82: 2, 157: 2}
    groups_by_identity = {
        group.identity: group for group in public_candidate_groups(query, seed=0)
    }
    assert len(groups_by_identity) == 8
    pair_groups = {}
    for group in groups_by_identity.values():
        for action in group.actions:
            if action in actions:
                pair_groups[tuple(action.card.virtual_sources)] = group
    assert pair_groups[(69, 75)].material_signature == (0, 1)
    assert pair_groups[(69, 157)].material_signature == (0, 2)
    assert pair_groups[(69, 75)].base_key == pair_groups[(69, 157)].base_key
    assert pair_groups[(69, 75)].identity != pair_groups[(69, 157)].identity
    candidates = {
        tuple(candidate.action.card.virtual_sources): candidate
        for candidate in build_candidate_pool(
            query,
            seed=0,
            learning_seat=0,
            engine=engine,
            same_face_policy=SAME_FACE_POLICY_SEMANTIC_V2,
        ).candidates
        if candidate.action in actions
    }
    assert set(candidates) == {(69, 75), (69, 157)}
    assert candidates[(69, 75)].material_signature == (0, 1)
    assert candidates[(69, 157)].material_signature == (0, 2)


def test_single_primary_action_reuses_the_2d_material_signature() -> None:
    _, query, _ = _order_1962_fixture()
    groups = public_candidate_groups(query, seed=0)
    crossbow = next(
        group
        for group in groups
        if any(
            isinstance(action, UseCard)
            and not action.card.is_virtual
            and action.card.card_id == 82
            for action in group.actions
        )
    )
    assert crossbow.material_signature == (2, 0)
    end_group = next(
        group
        for group in groups
        if any(isinstance(action, EndPhase) for action in group.actions)
    )
    assert end_group.material_signature == (0, 0)


def test_public_candidate_identity_is_a_base_action_plus_material_signature() -> None:
    _, query, _ = _order_1962_fixture()
    base = next(
        group.base_key
        for group in public_candidate_groups(query, seed=0)
        if group.material_signature == (0, 1)
    )
    first = candidate_identity_key(base, (0, 1))
    second = candidate_identity_key(base, (0, 2))
    assert first != second
    assert json.loads(first)["material_before"] == [0, 1]
    assert json.loads(second)["material_before"] == [0, 2]

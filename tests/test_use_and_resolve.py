"""【杀】的完整使用链与【闪】抵消（票 19）。

落点 = 库门面（主缝）：``Engine.from_state`` 的人为局面 + 记录流；
纯规则（距离 / 攻击范围 / 候选）从 ``sgs.effects`` 的公开面直接断言。
"""

from __future__ import annotations

import pytest

from sgs.data import load_content_pack
from sgs.effects import (
    CARD_BEHAVIORS,
    CallOp,
    DamageNature,
    EffectContext,
    FinalZone,
    PushFrame,
    TargetCount,
    UseContext,
    apply_hp,
    attack_range,
    behavior_for,
    check_count,
    check_forbidden,
    check_targets,
    discard_count,
    distance,
    hand_limit,
    legal_actions_for,
)
from sgs.engine import Engine
from sgs.resolution import Step
from sgs.state import EndPhase, FrameKind, Pass, Phase, QueryKind, UseCard, alive_seats
from sgs.timing import FORBIDDEN_TIMING_NAMES, Timing

from support import SeatSpec, build_state, cards_of_type, run_until

PACK = load_content_pack(deck_profile="basic_53")
"""M1 回归网显式选中 53 张档（票 16 §9）；需要 108 的用例在用例内自行显式选档。"""
SLASH = cards_of_type(PACK, "slash")
DODGE = cards_of_type(PACK, "dodge")
PEACH = cards_of_type(PACK, "peach")


def _state(*, hand_a=(), hand_b=(), hp_a=4, hp_b=4, deck=(), seats=2, phase=None):
    specs = [SeatSpec(hp=hp_a, hand=tuple(hand_a))]
    if seats > 1:
        specs.append(SeatSpec(hp=hp_b, hand=tuple(hand_b)))
    for _ in range(seats - len(specs)):
        specs.append(SeatSpec())
    return build_state(
        pack=PACK, seats=specs, deck=tuple(deck), turn_seat=0, phase=phase
    )


# ---------------------------------------------------------------------------
# 规则函数：距离与攻击范围（票 07 §4）
# ---------------------------------------------------------------------------


def test_distance_counts_living_seats_between_on_the_ring():
    state = _state(seats=4)

    assert distance(state, 0, 1) == 1
    assert distance(state, 0, 2) == 2, "4 人环上隔着 1 个活人 ⇒ 距离 2"
    assert distance(state, 0, 3) == 1

    state.player(1).alive = False
    assert distance(state, 0, 2) == 1, "死人之间的距离不计（官方：只数存活角色）"


def test_distance_reads_the_survivor_ring_with_two_dead_seats():
    """票 23：距离改读只读座位环真源；7 人两死者下逐值等于"数中间存活者 +1"。"""
    state = _state(seats=7)
    state.player(1).alive = False
    state.player(4).alive = False

    assert alive_seats(state) == (0, 2, 3, 5, 6)
    assert distance(state, 0, 3) == 2
    assert distance(state, 0, 5) == 2
    assert distance(state, 0, 6) == 1
    assert distance(state, 3, 6) == 2
    assert distance(state, 0, 0) == 0


def test_attack_range_is_the_rated_one_without_weapons():
    state = _state(seats=4)

    assert attack_range(state, 0) == 1


def test_attack_range_bonus_adds_on_top_of_the_weapon():
    """票 03：座位级永久加式是**加式**（规则 §17.3「在最大攻击范围上增加」），不是替换。

    三条读数：缺省 0 与既有公式逐值相同；有武器 = 武器范围 + 加式（不是取大 / 覆盖）；
    无武器 = ``1 + 加式``；唯一的写入者累加、只改本座位。``excluding=`` 排除的是武器牌，
    加成仍然加（【流离】付掉武器之后 = ``1 + 加式``）。
    """
    pack = load_content_pack(deck_profile="standard_108")
    sword = cards_of_type(pack, "qinggang_sword")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(equip=(sword,)), SeatSpec(), SeatSpec(), SeatSpec()],
        deck=(),
    )
    engine = Engine.from_state(state, seed=1)
    live = engine.state
    assert live.card(sword).attack_range == 2
    assert attack_range(live, 0) == 2, "缺省 0 ⇒ 与既有公式逐值相同"

    engine.add_attack_range_bonus(0, 2)
    assert live.player(0).attack_range_bonus == 2, "写入口只累加"
    assert attack_range(live, 0) == 4, "武器范围 2 + 加式 2"
    assert attack_range(live, 0, excluding=(sword,)) == 3, "付掉武器 ⇒ 1 + 加式"
    assert attack_range(live, 1) == 1, "别的座位不受影响"

    engine.add_attack_range_bonus(1, 1)
    assert attack_range(live, 1) == 2, "无武器 = 1 + 加式"
    engine.add_attack_range_bonus(1, 1)
    assert attack_range(live, 1) == 3, "多次写入可叠加"


def test_in_1v1_the_distance_and_range_are_both_one():
    state = _state(hand_a=(SLASH[0],), hand_b=(DODGE[0],))

    assert distance(state, 0, 1) == 1
    assert distance(state, 1, 0) == 1
    assert attack_range(state, 0) == 1


# ---------------------------------------------------------------------------
# 行为表（票 07 §2）
# ---------------------------------------------------------------------------


def test_the_behavior_table_covers_exactly_the_standard_card_names():
    """M2 把行为表扩到标准版全表；加载期的双向覆盖校验以此为唯一真源（票 09 §7 #9）。"""
    pack = load_content_pack(deck_profile="standard_108")

    assert set(CARD_BEHAVIORS) == {card_type.id for card_type in pack.card_types}
    assert {"slash", "dodge", "peach"} <= set(CARD_BEHAVIORS), "M1 三条仍在表内"


def test_slash_declares_a_damage_push_and_a_rated_single_use_per_turn():
    behavior = CARD_BEHAVIORS["slash"]

    assert behavior.use_timings[0].context is UseContext.PLAY_PHASE
    assert behavior.target_rule.rated_targets == 1
    assert behavior.target_rule.includes_self is False
    assert behavior.target_rule.needs_distance is True
    assert behavior.use_limit.rated == 1
    assert behavior.use_limit.extra == 0
    assert behavior.effects == (PushFrame(FrameKind.DAMAGE, (("amount", 1),)),)


def test_dodge_is_declared_as_a_use_in_the_response_window_with_no_effect():
    behavior = CARD_BEHAVIORS["dodge"]

    assert len(behavior.use_timings) == 1
    assert behavior.use_timings[0].context is UseContext.RESPONSE
    assert behavior.use_timings[0].timing is Timing.RESOLVE_BEFORE_EFFECT
    assert behavior.target_rule.rated_targets == 0
    assert behavior.effects == (), "【闪】的效果为空：抵消由被响应帧的标志承载"


def test_behavior_steps_are_only_push_frame_and_call_op():
    for behavior in CARD_BEHAVIORS.values():
        for step in behavior.effects:
            assert isinstance(step, (PushFrame, CallOp))


def test_the_final_zone_is_discard_by_default_equip_for_equipment_and_judge_for_delayed():
    """结算完实体牌停在哪是牌面事实（票 09 §6）：基本牌用默认值，故 M1 行为零改动。"""
    assert CARD_BEHAVIORS["slash"].final_zone is FinalZone.DISCARD
    assert CARD_BEHAVIORS["peach"].final_zone is FinalZone.DISCARD
    assert CARD_BEHAVIORS["crossbow"].final_zone is FinalZone.EQUIP
    assert CARD_BEHAVIORS["eight_diagrams"].final_zone is FinalZone.EQUIP
    assert CARD_BEHAVIORS["indulgence"].final_zone is FinalZone.JUDGE
    assert CARD_BEHAVIORS["lightning"].final_zone is FinalZone.JUDGE


def test_target_count_sources_are_rated_all_alive_and_all_alive_with_self():
    """三种目标数来源（票 09 §5）：额定 / 全体存活不含自己 / 全体存活含自己。"""
    assert CARD_BEHAVIORS["slash"].target_rule.count is TargetCount.RATED

    barbarian = CARD_BEHAVIORS["barbarian_invasion"].target_rule
    assert barbarian.count is TargetCount.ALL_ALIVE
    assert barbarian.includes_self_in_pool() is False, "南蛮入侵不含使用者"
    assert barbarian.target_count(3) == 3, "目标数 = 候选池大小"

    peach_garden = CARD_BEHAVIORS["peach_garden"].target_rule
    assert peach_garden.count is TargetCount.ALL_ALIVE_WITH_SELF
    assert peach_garden.includes_self_in_pool() is True, "桃园结义含使用者"


def test_the_all_alive_pools_include_or_exclude_the_user_in_target_selection():
    pack = load_content_pack(deck_profile="standard_108")
    barbarian = cards_of_type(pack, "barbarian_invasion")[0]
    peach_garden = cards_of_type(pack, "peach_garden")[0]
    seats = [SeatSpec(hand=(barbarian,)), SeatSpec(), SeatSpec()]
    state = build_state(pack=pack, seats=seats, turn_seat=0)

    assert set(check_targets(state, 0, state.card(barbarian))) == {1, 2}

    seats = [SeatSpec(hand=(peach_garden,)), SeatSpec(), SeatSpec()]
    state = build_state(pack=pack, seats=seats, turn_seat=0)

    assert set(check_targets(state, 0, state.card(peach_garden))) == {0, 1, 2}


# ---------------------------------------------------------------------------
# 候选生成：出牌阶段与【闪】响应（票 07 §4）
# ---------------------------------------------------------------------------


def test_slash_is_offered_in_the_play_phase_against_the_other_seat_only():
    state = _state(hand_a=(SLASH[0],), hand_b=(DODGE[0],))

    actions = legal_actions_for(state, 0, QueryKind.PLAY_PHASE, answers_seq=1)

    use_slash = [action for action in actions if isinstance(action, UseCard)]
    assert [action.card.card_id for action in use_slash] == [SLASH[0]]
    assert use_slash[0].targets == (1,), "1v1 额定 1 目标 = 对方"
    assert actions[-1].kind == "EndPhase", "无牌实例的 EndPhase 排最后"


def test_dodge_is_never_a_play_phase_candidate():
    state = _state(hand_a=(DODGE[0],), hand_b=())

    actions = legal_actions_for(state, 0, QueryKind.PLAY_PHASE, answers_seq=1)

    assert [action.kind for action in actions] == ["EndPhase"]


def test_dodge_is_offered_without_targets_in_the_dodge_query_and_pass_is_last():
    state = _state(hand_a=(), hand_b=(DODGE[0], DODGE[1]))

    actions = legal_actions_for(state, 1, QueryKind.DODGE, answers_seq=1)

    assert [action.kind for action in actions] == ["UseCard", "UseCard", "Pass"]
    assert all(action.targets == () for action in actions if isinstance(action, UseCard))
    assert [action.card.card_id for action in actions if isinstance(action, UseCard)] == [
        DODGE[0],
        DODGE[1],
    ]


def test_dodge_query_still_asks_with_only_pass_when_the_hand_has_no_dodge():
    state = _state(hand_a=(), hand_b=(PEACH[0],))

    actions = legal_actions_for(state, 1, QueryKind.DODGE, answers_seq=1)

    assert [action.kind for action in actions] == ["Pass"]


def test_peach_is_offered_in_the_play_phase_only_below_full_hp_and_targets_self():
    healthy = _state(hand_a=(PEACH[0],))
    wounded = _state(hand_a=(PEACH[0],), hp_a=3)

    assert [
        action.kind for action in legal_actions_for(healthy, 0, QueryKind.PLAY_PHASE, answers_seq=1)
    ] == ["EndPhase"]
    actions = legal_actions_for(wounded, 0, QueryKind.PLAY_PHASE, answers_seq=1)
    peach = [action for action in actions if isinstance(action, UseCard)]
    assert [(action.card.card_id, action.targets) for action in peach] == [(PEACH[0], (0,))]


def test_l3_checks_are_named_after_the_official_steps_and_agree_with_the_candidates():
    healthy = _state(hand_a=(SLASH[0],), phase=Phase.PLAY)

    assert check_forbidden(healthy, 0, healthy.card(SLASH[0])) is False
    assert check_count(healthy, 0, healthy.card(SLASH[0])) is False
    assert check_targets(healthy, 0, healthy.card(SLASH[0])) == (1,)

    healthy.player(0).card_use_counts["slash"] = 1
    assert check_count(healthy, 0, healthy.card(SLASH[0])) is True
    exhausted = legal_actions_for(healthy, 0, QueryKind.PLAY_PHASE, answers_seq=1)
    assert [action.kind for action in exhausted] == ["EndPhase"], (
        "本回合已用过额定【杀】后，【杀】不再是候选"
    )


def test_behavior_for_rejects_a_card_type_outside_the_m1_table():
    state = _state(hand_a=(SLASH[0],))
    card = state.card(SLASH[0]).model_copy(update={"type": "unobtainium"})

    try:
        behavior_for(card)
    except KeyError as error:
        assert "unobtainium" in str(error)
    else:  # pragma: no cover - 明确失败比静默返回默认行为更安全
        raise AssertionError("未知牌名必须有行为表条目")


# ---------------------------------------------------------------------------
# 使用链（票 19：L4 六个 + L5 六个）
# ---------------------------------------------------------------------------


class _ScriptedPlayer:
    """确定性脚本玩家：按座位精准命中"用【杀】"或"用【闪】"。"""

    def __init__(self, seat: int, *, slash_target: int | None = None, dodge: bool = False) -> None:
        self.seat = seat
        self.slash_target = slash_target
        self.dodge = dodge

    def respond(self, query):
        if query.kind == "PLAY_PHASE":
            if self.slash_target is not None:
                chosen = _find(query, UseCard, type_id="slash", targets=(self.slash_target,))
                if chosen is not None:
                    return chosen
            return _find(query, EndPhase)
        if query.kind == "DODGE":
            if self.dodge:
                chosen = _find(query, UseCard, type_id="dodge")
                if chosen is not None:
                    return chosen
            return _find(query, Pass)
        return query.legal_actions[0]


def _find(query, action_type, *, type_id=None, targets=None):
    for action in query.legal_actions:
        if not isinstance(action, action_type):
            continue
        if type_id is not None and action.card.type != type_id:
            continue
        if targets is not None and action.targets != targets:
            continue
        return action
    return None


def _use_chain_done(engine) -> bool:
    """这张【杀】的使用链整个跑完（USE 帧已出栈、结算栈空）。

    重洗落地后（票 23）被动局面不再自然收局，故这些用例只跑到被测链结束即停；
    在栈空后的下一个询问处跳出，好让 ``processing → discard`` 也已在记录里。
    """
    popped_use = any(
        record.kind == "frame" and record.op == "pop" and record.frame_kind is FrameKind.USE
        for record in engine.records
    )
    return popped_use and not engine.stack


def _duel(*, hand_a, hand_b, hp_a=4, hp_b=4, deck, dodge_response=False):
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=hp_a, hand=tuple(hand_a)), SeatSpec(hp=hp_b, hand=tuple(hand_b))],
        deck=tuple(deck),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    run_until(
        engine,
        [_ScriptedPlayer(0, slash_target=1), _ScriptedPlayer(1, dodge=dodge_response)],
        _use_chain_done,
    )
    return engine


def _timings_of(records, frame_id):
    return [
        record.timing
        for record in records
        if record.kind == "timing" and record.frame_id == frame_id
    ]


def _frame_ids(records):
    """按压栈顺序返回帧 id（[0] 是用【杀】的 USE、[1] 是它的 RESOLVE……）。"""
    return [
        record.frame_id
        for record in records
        if record.kind == "frame" and record.op == "push"
    ]


def test_a_slash_use_walks_all_six_l4_timings_in_official_order():
    engine = _duel(hand_a=(SLASH[0],), hand_b=(PEACH[0],), deck=(DODGE[0], DODGE[1]))

    timings = [record.timing for record in engine.records if record.kind == "timing"]
    start = timings.index(Timing.USE_CHOOSE_TARGET)

    assert timings[start : start + 6] == [
        Timing.USE_CHOOSE_TARGET,
        Timing.USE_ON_USE,
        Timing.USE_DESIGNATE_TARGET,
        Timing.USE_BECOME_TARGET,
        Timing.USE_AFTER_DESIGNATE_TARGET,
        Timing.USE_AFTER_BECOME_TARGET,
    ]


def test_a_dodge_cancels_the_slash_and_skips_effect_and_after_effect():
    engine = _duel(
        hand_a=(SLASH[0],), hand_b=(DODGE[0],), deck=(PEACH[0], PEACH[1]), dodge_response=True
    )
    slash_use, slash_resolve, dodge_use, dodge_resolve = _frame_ids(engine.records)

    assert _timings_of(engine.records, slash_resolve) == [
        Timing.RESOLVE_START,
        Timing.RESOLVE_BEFORE_EFFECT,
        Timing.RESOLVE_END,
    ], "被抵消 ⇒ 跳过生效时 / 生效后，直接到使用结算结束时"
    assert _timings_of(engine.records, dodge_resolve) == [
        Timing.RESOLVE_START,
        Timing.RESOLVE_BEFORE_EFFECT,
        Timing.RESOLVE_EFFECT,
        Timing.RESOLVE_AFTER_EFFECT,
        Timing.RESOLVE_END,
    ], "【闪】自己的使用链照走（效果列表为空）"
    assert dodge_use > slash_resolve, "【闪】的 USE 帧压在被抵消的那张【杀】的 RESOLVE 之上"


def test_an_uncancelled_slash_walks_effect_and_after_effect_and_pushes_damage():
    engine = _duel(hand_a=(SLASH[0],), hand_b=(PEACH[0],), deck=(DODGE[0], DODGE[1]))
    slash_resolve = _frame_ids(engine.records)[1]

    assert _timings_of(engine.records, slash_resolve) == [
        Timing.RESOLVE_START,
        Timing.RESOLVE_BEFORE_EFFECT,
        Timing.RESOLVE_EFFECT,
        Timing.RESOLVE_AFTER_EFFECT,
        Timing.RESOLVE_END,
    ]
    pushed = [
        record.frame_kind
        for record in engine.records
        if record.kind == "frame" and record.op == "push"
    ]
    assert pushed[:2] == [FrameKind.USE, FrameKind.RESOLVE]
    assert FrameKind.DAMAGE in pushed, "行为表：杀 → 压入伤害帧"


def test_the_dodge_window_is_a_use_query_at_resolve_before_effect():
    engine = _duel(
        hand_a=(SLASH[0],), hand_b=(DODGE[0],), deck=(PEACH[0], PEACH[1]), dodge_response=True
    )
    query = next(
        record.query
        for record in engine.records
        if record.kind == "query" and record.query.kind == "DODGE"
    )

    assert query.timing is Timing.RESOLVE_BEFORE_EFFECT
    assert query.actor == 1, "问的是这张【杀】的目标"
    assert any(isinstance(action, UseCard) for action in query.legal_actions)
    assert query.legal_actions[-1].kind == "Pass"


def test_a_used_card_moves_hand_to_processing_to_discard_both_as_use():
    engine = _duel(hand_a=(SLASH[0],), hand_b=(PEACH[0],), deck=(DODGE[0], DODGE[1]))

    moves = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and [card.card_id for card in record.cards] == [SLASH[0]]
    ]

    assert [(move.from_zone.zone.value, move.to_zone.zone.value, move.reason.value) for move in moves] == [
        ("hand", "processing", "USE"),
        ("processing", "discard", "USE"),
    ]


def test_the_used_card_sits_in_processing_while_the_response_window_is_open():
    engine = _duel(
        hand_a=(SLASH[0],), hand_b=(DODGE[0],), deck=(PEACH[0], PEACH[1]), dodge_response=True
    )
    records = engine.records
    to_processing = next(
        record.seq
        for record in records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.to_zone.zone.value == "processing"
        and [card.card_id for card in record.cards] == [SLASH[0]]
    )
    query = next(
        record.seq for record in records if record.kind == "query" and record.query.kind == "DODGE"
    )
    to_discard = next(
        record.seq
        for record in records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.from_zone.zone.value == "processing"
        and [card.card_id for card in record.cards] == [SLASH[0]]
    )

    assert to_processing < query < to_discard


def test_a_dodge_use_moves_its_own_card_through_the_processing_area():
    engine = _duel(
        hand_a=(SLASH[0],), hand_b=(DODGE[0],), deck=(PEACH[0], PEACH[1]), dodge_response=True
    )
    moves = [
        (record.from_zone.zone.value, record.to_zone.zone.value, record.reason.value)
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and [card.card_id for card in record.cards] == [DODGE[0]]
    ]

    assert moves == [("hand", "processing", "USE"), ("processing", "discard", "USE")]


def test_the_processing_area_is_public_and_holds_the_used_card_during_the_window():
    engine = _duel(
        hand_a=(SLASH[0],), hand_b=(DODGE[0],), deck=(PEACH[0], PEACH[1]), dodge_response=True
    )
    query = next(
        record.query
        for record in engine.records
        if record.kind == "query" and record.query.kind == "DODGE"
    )

    assert [card.card_id for card in query.view.processing] == [SLASH[0]], (
        "响应窗口开着时，被响应的实体牌已在处理区——公开区，参与者看得见"
    )


# ---------------------------------------------------------------------------
# 伤害与扣减体力（票 20：L7 五个 + L8 三个）
# ---------------------------------------------------------------------------


def _damage_engine(*, hp_a=4, hp_b=4):
    """一条【杀】必然命中的局面：座位 1 手里没有【闪】，只能放弃。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=hp_a, hand=(SLASH[0],)), SeatSpec(hp=hp_b, hand=(PEACH[0],))],
        deck=(DODGE[0], DODGE[1]),
        turn_seat=0,
    )
    return Engine.from_state(state, seed=1)


def _damage_duel(*, hp_a=4, hp_b=4):
    engine = _damage_engine(hp_a=hp_a, hp_b=hp_b)
    run_until(engine, [_ScriptedPlayer(0, slash_target=1), _ScriptedPlayer(1)], _use_chain_done)
    return engine


def _hp_changes(engine):
    return [
        record
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "hp_change"
    ]


def test_apply_hp_writes_the_value_and_reports_the_signed_change():
    state = _state(hp_a=4)

    delta = apply_hp(state, EffectContext(actor=0), 0, 3)

    assert state.player(0).hp == 3
    assert (delta.seat, delta.before, delta.after, delta.amount) == (0, 4, 3, -1)


def test_apply_hp_may_take_hp_below_zero_because_a_dying_character_is_an_intermediate_state():
    state = _state(hp_a=0)

    delta = apply_hp(state, EffectContext(actor=0), 0, -1)

    assert (delta.before, delta.after, delta.amount) == (0, -1, -1), (
        "官方：角色的体力有可能小于 0；上限才是硬边界"
    )


def test_apply_hp_refuses_a_value_above_the_hp_max():
    state = _state(hp_a=3)

    with pytest.raises(ValueError):
        apply_hp(state, EffectContext(actor=0), 0, 5)

    assert state.player(0).hp == 3, "越界写入必须零状态改动"


def test_hand_limit_is_zero_when_hp_is_at_or_below_zero():
    state = _state(hp_a=-1, hand_a=(SLASH[0], PEACH[0]))

    assert hand_limit(state, state.player(0)) == 0, "官方：体力值 ≤ 0 时读作 0，手牌上限最小 0"
    assert discard_count(state, state.player(0)) == len(state.player(0).hand), (
        "体力为负时也必须给得出弃牌候选（不能要求弃超过手里的张数）"
    )


def test_an_uncancelled_slash_takes_one_hp_from_the_target():
    engine = _damage_duel()
    changes = _hp_changes(engine)

    assert [(change.seat, change.before, change.after, change.amount) for change in changes] == [
        (1, 4, 3, -1)
    ], "未被抵消的【杀】造成 1 点伤害，恰好一条体力变化记录"
    assert engine.state.player(1).hp == 3


def test_the_damage_frame_nests_the_life_decrease_frame_inside_the_use_chain():
    engine = _damage_duel()
    pushes = [
        record for record in engine.records if record.kind == "frame" and record.op == "push"
    ]

    assert [record.frame_kind for record in pushes[:4]] == [
        FrameKind.USE,
        FrameKind.RESOLVE,
        FrameKind.DAMAGE,
        FrameKind.LIFE_DECREASE,
    ], "事件链：使用（USE + RESOLVE）→ 伤害 → 扣减体力"
    assert [record.depth for record in pushes[:4]] == [1, 2, 3, 4], (
        "记录流的 depth = 压栈后的栈深；RESOLVE 是使用结算中的帧，故伤害从 3 起"
    )
    assert pushes[2].return_to == ("RESOLVE", Timing.RESOLVE_AFTER_EFFECT.value)
    assert pushes[3].return_to == ("DAMAGE", Timing.LIFE_DECREASE_BEFORE.value)


def test_the_damage_frame_dispatches_the_official_five_timings_in_order():
    engine = _damage_duel()
    damage = _frame_ids(engine.records)[2]

    assert _timings_of(engine.records, damage) == [
        Timing.DAMAGE_DEAL,
        Timing.DAMAGE_TAKE,
        Timing.DAMAGE_AFTER_DEAL,
        Timing.DAMAGE_AFTER_TAKE,
        Timing.DAMAGE_END,
    ]


def test_the_life_decrease_frame_dispatches_its_three_timings_in_order():
    engine = _damage_duel()
    life_decrease = _frame_ids(engine.records)[3]

    assert _timings_of(engine.records, life_decrease) == [
        Timing.LIFE_DECREASE_BEFORE,
        Timing.LIFE_DECREASE_ON,
        Timing.LIFE_DECREASE_AFTER,
    ]


def test_life_decrease_sits_between_taking_and_after_dealing_damage():
    engine = _damage_duel()
    relevant = [
        record.timing
        for record in engine.records
        if record.kind == "timing"
        and record.timing
        in (
            Timing.DAMAGE_DEAL,
            Timing.DAMAGE_TAKE,
            Timing.LIFE_DECREASE_BEFORE,
            Timing.LIFE_DECREASE_ON,
            Timing.LIFE_DECREASE_AFTER,
            Timing.DAMAGE_AFTER_DEAL,
            Timing.DAMAGE_AFTER_TAKE,
            Timing.DAMAGE_END,
        )
    ]

    assert relevant == [
        Timing.DAMAGE_DEAL,
        Timing.DAMAGE_TAKE,
        Timing.LIFE_DECREASE_BEFORE,
        Timing.LIFE_DECREASE_ON,
        Timing.LIFE_DECREASE_AFTER,
        Timing.DAMAGE_AFTER_DEAL,
        Timing.DAMAGE_AFTER_TAKE,
        Timing.DAMAGE_END,
    ], "官方流程：伤害结算中插入一次完整的扣减体力结算"


def test_the_hp_change_is_attributed_to_the_life_decrease_frame():
    engine = _damage_duel()
    life_decrease = _frame_ids(engine.records)[3]
    change = _hp_changes(engine)[0]

    assert change.frame_id == life_decrease, "变化事件的归属由帧关联推出（票 06 §3）"
    assert change.depth == 4
    assert change.amount == change.after - change.before


def test_the_damage_frame_saves_the_official_six_elements():
    engine = _damage_engine()
    captured: list[dict] = []

    def probe(host, frame):
        """只取伤害帧的载荷，不改状态：这条用例断言的是帧的契约数据。"""
        captured.append(dict(frame.data))

    engine.steps = {**engine.steps, FrameKind.DAMAGE: (Step(probe, Timing.DAMAGE_DEAL),)}
    engine.run([_ScriptedPlayer(0, slash_target=1), _ScriptedPlayer(1)])

    assert captured, "这局里【杀】必须造成伤害"
    payload = captured[0]
    assert payload["source"] == 0, "来源"
    assert payload["target"] == 1, "受到伤害的角色"
    assert payload["amount"] == 1, "伤害值"
    assert payload["nature"] is DamageNature.NORMAL, "属性：M1 恒普通"
    assert payload["chain"] is False, "是否连环：M1 恒否"
    assert payload["channel"].card_id == SLASH[0], "渠道 = 使用的实体牌"


def test_the_damage_layer_only_dispatches_the_official_timings():
    engine = _damage_duel()
    emitted = {record.timing.value for record in engine.records if record.kind == "timing"}

    for forbidden in FORBIDDEN_TIMING_NAMES:
        assert forbidden not in emitted, f"伪时机 {forbidden!r} 不得出现在记录流里"
    assert {
        Timing.DAMAGE_DEAL.value,
        Timing.DAMAGE_TAKE.value,
        Timing.DAMAGE_AFTER_DEAL.value,
        Timing.DAMAGE_AFTER_TAKE.value,
        Timing.DAMAGE_END.value,
        Timing.LIFE_DECREASE_BEFORE.value,
        Timing.LIFE_DECREASE_ON.value,
        Timing.LIFE_DECREASE_AFTER.value,
    } <= emitted


def test_every_hp_change_stays_within_the_hp_range_and_records_its_amount():
    engine = _damage_duel()

    changes = _hp_changes(engine)
    assert changes, "这局必须真的扣过体力"
    for change in changes:
        limit = engine.state.player(change.seat).hp_max
        assert 0 <= change.after <= limit, (
            "这一构造局面没有濒死帧，故体力应落在 [0, 上限] 内；上限越界无论如何都不允许"
        )
        assert change.amount == change.after - change.before


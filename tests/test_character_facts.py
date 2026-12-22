"""票 06：移动操作的**事件事实**（按角色 uid、按区）＋ 触发主体。

判据面 = ``Engine._operation_event`` 装出来的 ``MoveEvent.operation``：

- ``facts``：每个角色（**uid**）分区的 lost / gained；判定区 / 武将牌上的区照记（事实），
  "失去"的规则判据另算（``judged_lost``）；
- ``hand_after``：派发**之前**的手牌定格（窗口 #3 的"事件时点"判据，按 uid 归位）；
- ``Hook.subjects``：同一事件里**多个角色**各触发一次（谋诸葛瑾【弘援】②）。

本文件只做**事实层**的机械判据；行为侧（弘援② 在交换两座位序下都触发、摸给失去者）见
``tests/test_hero_lin.py``。
"""

from __future__ import annotations

from types import MappingProxyType

from sgs.data import load_content_pack
from sgs.effects import CarrierKind
from sgs.engine import Engine
from sgs.skills import Hook, MoveStep, SkillDef, move_event
from sgs.skills import catalog as catalog_module
from sgs.skills.move_after import (
    character_deltas,
    hand_loss,
    hand_loss_cards,
    loses_card,
    lost_cards,
)
from sgs.skills.virtual import transformed_card
from sgs.state import MoveReason, Phase, Zone, ZoneRef
from sgs.timing import Timing

from support import (
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    run_queries,
)

PACK = load_content_pack(deck_profile="standard_108")

CAPTURE = "hero.fake.facts_capture"
"""**test-only** 的锁定 ``MOVE_AFTER`` 钩子：把这一次派发的整条操作记下来。"""


def _cards(type_id: str) -> list[int]:
    return cards_of_type(PACK, type_id)


def _inject_capture(captured: list) -> object:
    def handler(host, frame):  # noqa: ANN001 - 钩子协议
        event = move_event(frame)
        if event is not None and event.operation is not None:
            captured.append(event)
        return None

    definition = SkillDef(
        skill_id=CAPTURE,
        locked=True,
        carrier=CarrierKind.HERO,
        hooks=(Hook(Timing.MOVE_AFTER, handler=handler, forced=True),),
    )
    saved = catalog_module.CATALOG
    catalog_module.CATALOG = MappingProxyType({**saved, CAPTURE: definition})

    def restore() -> None:
        catalog_module.CATALOG = saved

    return restore


def _three_zone_state() -> tuple[Engine, tuple[int, int, int]]:
    hand = _cards("slash")[0]
    equip = _cards("slash")[1]
    judge = _cards("indulgence")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(hand,), equip=(equip,), judge=(judge,)),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=deck_excluding(PACK, hand, equip, judge),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    return Engine.from_state(state, seed=1), (hand, equip, judge)


def test_facts_group_each_character_by_zone_and_keep_judge_zone_as_a_fact():
    """一次操作里丢手牌 + 装备 + 判定 ⇒ facts 三组都在；"失去"判据只算手牌 + 装备。"""
    engine, (hand, equip, judge) = _three_zone_state()
    state = engine.state
    captured: list = []
    restore = _inject_capture(captured)
    try:
        engine.grant_skill(0, CAPTURE)
        engine.grant_skill(1, CAPTURE)
        engine.begin_operation(actor=0)
        for card_id in (hand, equip, judge):
            engine.move_in_frame(
                None,
                state.refs((card_id,)),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=0,
                actor=0,
            )
        engine.end_operation()
    finally:
        restore()

    assert captured, "钩子跑过（对照）"
    operation = captured[0].operation
    delta = operation.by_uid(0)
    assert delta is not None
    zones = {group.zone for group in delta.lost}
    assert zones == {Zone.HAND, Zone.EQUIP, Zone.JUDGE}, (
        f"事实层要记全部来源区（含判定区）：{zones}"
    )
    assert {card.card_id for group in delta.lost for card in group.cards} == {
        hand,
        equip,
        judge,
    }
    # 「失去」的规则判据：手牌 + 装备（判定区离开不算）。
    assert {card.card_id for card in delta.judged_lost} == {hand, equip}


def test_facts_include_what_each_character_gained():
    """获得同理：交给 / 摸牌都按**目标区**归到收牌人，共享区不进任何角色。"""
    peach = _cards("peach")[0]
    dodge = _cards("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(peach, dodge)), SeatSpec(), SeatSpec()],
        deck=deck_excluding(PACK, peach, dodge),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=1)
    captured: list = []
    restore = _inject_capture(captured)
    try:
        engine.grant_skill(0, CAPTURE)
        engine.begin_operation(actor=0)
        engine.move_in_frame(
            None,
            state.refs((peach, dodge)),
            to_zone=ZoneRef(Zone.HAND, 1),
            reason=MoveReason.PUT,
            owner=1,
            actor=0,
        )
        engine.end_operation()
    finally:
        restore()

    operation = captured[0].operation
    giver = operation.by_uid(0)
    taker = operation.by_uid(1)
    assert giver is not None and taker is not None
    assert {group.zone for group in giver.lost} == {Zone.HAND}
    assert {group.zone for group in taker.gained} == {Zone.HAND}
    assert len(taker.gained_cards(Zone.HAND)) == 2
    assert giver.gained == (), "共享区（牌堆 / 弃牌堆）不归到任何人"


def test_facts_follow_uid_not_seat():
    """uid 是"人"、seat 是"位置"：两人**换上对方的座位身份**之后，事实仍按 uid 归位。"""
    engine, (hand, _equip, _judge) = _three_zone_state()
    state = engine.state
    # 模拟"两名角色交换座位"：位置不动，身份（uid）互换。
    first_uid, second_uid = state.players[0].uid, state.players[1].uid
    state.players[0].uid = second_uid
    state.players[1].uid = first_uid
    captured: list = []
    restore = _inject_capture(captured)
    try:
        engine.grant_skill(0, CAPTURE)
        engine.begin_operation(actor=0)
        engine.move_in_frame(
            None,
            state.refs((hand,)),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=0,
            actor=0,
        )
        engine.end_operation()
    finally:
        restore()
        state.players[0].uid = first_uid
        state.players[1].uid = second_uid

    operation = captured[0].operation
    # 座位 0 现在住着 uid = second_uid 的那个人。
    assert operation.by_uid(second_uid) is not None, "事实按 uid 归位，不按座位"
    assert operation.by_uid(first_uid) is None, "座位 0 的旧身份不该拿到这条事实"
    assert operation.by_uid(second_uid).hand_after is not None


def test_character_deltas_is_the_same_layer_the_engine_fills():
    """``character_deltas`` 与引擎装出来的事实同形（唯一真源，不在测试里另造一份）。"""
    engine, (hand, equip, judge) = _three_zone_state()
    state = engine.state
    steps = (
        # 直接用引擎的步骤形状：一条操作三步。
        MoveStep(
            cards=(state.card(hand),),
            from_zone=ZoneRef(Zone.HAND, 0),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=0,
            actor=0,
        ),
    )
    facts = character_deltas(state, steps)
    assert len(facts) == 1 and facts[0].uid == 0
    assert facts[0].judged_lost and facts[0].judged_lost[0].card_id == hand


# ---------------------------------------------------------------------------
# 票 11：事实层的 judged_lost 与 loses_card 同源（used_card_id 传进 character_deltas）
# ---------------------------------------------------------------------------


def _hand_engine(
    *, hand: tuple[int, ...], equip: tuple[int, ...] = ()
) -> Engine:
    """两座位局：座位 0 手牌 / 装备按参数摆好，出牌阶段。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=hand, equip=equip), SeatSpec(), SeatSpec()],
        deck=deck_excluding(PACK, *hand, *equip),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    return Engine.from_state(state, seed=1)


def _capture_use(engine: Engine, card, *, targets: tuple[int, ...] = ()) -> list:
    """真走一次 ``Engine.start_use``，返回这次使用派发捕获的 ``MOVE_AFTER`` 事件。"""
    captured: list = []
    restore = _inject_capture(captured)
    try:
        engine.grant_skill(0, CAPTURE)
        engine.start_use(card, source=0, targets=targets)
        run_queries(
            engine,
            [PassPlayer() for _ in range(len(engine.state.players))],
            lambda candidate: bool(captured),
        )
    finally:
        restore()
    assert captured, "使用链派发过 MOVE_AFTER"
    return captured


def test_judged_lost_and_loses_card_agree_when_a_hand_equipment_card_is_used():
    """使用装备牌：``judged_lost`` 与 ``loses_card`` 同源（票 11 修 used_card_id 传递）。

    此前事实层没拿到 ``used_card_id``，把「手牌 → 处理区 → 自己装备区」这张装备牌算进
    ``judged_lost``，而 ``loses_card`` 按 2026-12-08 的既有专有规则答"不算失去" ⇒ 弘援②
    （读 ``judged_lost``）与 ``loses_card`` 对同一次使用给出相反答案。``hand_loss`` 是
    「失去最后一张手牌」的另一读法：牌确实离开手牌区 ⇒ 为真。
    """
    armor = _cards("eight_diagrams")[0]
    engine = _hand_engine(hand=(armor,))
    event = _capture_use(engine, engine.state.card(armor))[0]
    delta = event.operation.by_uid(0)
    assert delta is not None
    assert not loses_card(event, 0), "既有裁定：使用装备牌不算失去"
    assert lost_cards(event, 0) == ()
    assert delta.judged_lost == (), "事实层与 loses_card 同源（used_card_id 传进去了）"
    assert hand_loss(event, 0), "hand-loss 另一读法：牌离开了手牌区"
    assert [card.card_id for card in hand_loss_cards(event, 0)] == [armor]


def test_judged_lost_keeps_only_the_replaced_equipment_when_the_new_one_is_used():
    """顶替：``lost_cards`` 数旧装备，``judged_lost`` 必须给出同一批（新装备不算失去）。"""
    old, new = _cards("eight_diagrams")[0], _cards("renwang_shield")[0]
    engine = _hand_engine(hand=(new,), equip=(old,))
    event = _capture_use(engine, engine.state.card(new))[0]
    delta = event.operation.by_uid(0)
    assert delta is not None
    assert loses_card(event, 0), "顶替：被顶掉的旧装备算失去"
    assert [card.card_id for card in lost_cards(event, 0)] == [old]
    assert [card.card_id for card in delta.judged_lost] == [old], (
        "judged_lost 只数旧装备；新装备是「使用装备牌」，与 loses_card 同源不算"
    )
    assert [card.card_id for card in hand_loss_cards(event, 0)] == [new], (
        "hand-loss 数的是离手的新装备"
    )


def test_judged_lost_counts_an_equipment_card_used_as_a_slash():
    """装备牌被当【杀】用出去照算失去：``used_card_id`` 是虚拟牌，不吞实体来源牌。"""
    armor = _cards("eight_diagrams")[0]
    engine = _hand_engine(hand=(armor,))
    card = transformed_card(engine.state, (armor,), "slash")
    event = _capture_use(engine, card, targets=(1,))[0]
    delta = event.operation.by_uid(0)
    assert delta is not None
    assert loses_card(event, 0), "转出的【杀】落点在弃牌堆"
    assert [item.card_id for item in lost_cards(event, 0)] == [armor]
    assert [item.card_id for item in delta.judged_lost] == [armor]

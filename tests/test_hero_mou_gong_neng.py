"""谋攻篇-能包·谋诸葛瑾：三条技能的语义与边界（zhugejin-sp-mou 票 02）。

牌面（用户素材逐字，票 00 §0.1）：

    缓释  当一名角色的判定牌生效前，你观看牌堆顶的一张牌，然后你可以用此牌/手牌中的其中一张牌替换之。
    弘援  蓄力技，（1/3）①一次性获得至少两张牌时，可消耗1点“蓄力”令至多两名角色各摸一张牌；
          ②一名其他角色一次性失去至少两张牌时，可消耗1点“蓄力”令其摸两张牌。
    明哲  锁定技，每轮限两次。当你于回合外失去牌时，你选择一名角色：①若其有“蓄力”技，令其
          获得1点“蓄力”点；②若你失去的牌中有非基本牌，则其摸一张牌。

本文件钉的是**用户已签**的口径（票 02 §3 + 2026-12-06 的先后顺序裁定）：

- 缓释：改判窗口一问（``SELECT_CARDS`` + ``DECK_TOP``），可放弃；替换 ⇒ 原判定牌进持有者手牌；
  候选只有手牌 + 牌堆顶那张；没手牌时只剩牌堆顶。
- 弘援：两条子句**各有自己的确认步**；同一次移动先②后①（牌从别人手里进诸葛瑾手里时）；
  付费 = 1 点蓄力，付不起连确认步都不发；②固定摸 2 张。
- 明哲：锁定技不问"是否发动"；必选一名角色（含自己）；①② 并列各自判；每轮两次。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Color, Identity, RuleConfig, Suit, color_of_suit, load_content_pack
from sgs.engine import Engine
from sgs.skills import hero_card_zone_key
from sgs.skills.zhengsu import (
    ZHENGJUN,
    ZhengsuKind,
    impossible,
    new_marker,
    succeeded,
    zhengsu_markers,
)
from sgs.state import (
    ActivateSkill,
    DiscardCards,
    Phase,
    QueryKind,
    WindowCause,
    EndPhase,
    HeroCardZone,
    MoveReason,
    ZoneRef,
    Pass,
    SelectCards,
    SelectOption,
    SelectOptions,
    UseCard,
    Zone,
)
from sgs.timing import Timing

from support import (
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    declare_death,
    deck_excluding,
    run_turns,
    run_until,
)

PACK = load_content_pack(deck_profile="standard_108")
HERO = "mou_zhugejin"
HUANSHI = "hero.mou_zhugejin.huanshi"
HONGYUAN = "hero.mou_zhugejin.hongyuan"
MINGZHE = "hero.mou_zhugejin.mingzhe"
JIE_FANJIAN = "hero.jie_zhouyu.fanjian"
ZHIHENG = "hero.sunquan.zhiheng"

INDULGENCE = cards_of_type(PACK, "indulgence")[0]
BARBARIAN = cards_of_type(PACK, "barbarian_invasion")[0]


def _color_of(card: object) -> Color:
    return color_of_suit(card.suit)


def _black_slash() -> int:
    return next(
        card_id
        for card_id in cards_of_type(PACK, "slash")
        if _color_of(PACK.deck.cards[card_id]) is Color.BLACK
    )


def _red_slash() -> int:
    return next(
        card_id
        for card_id in cards_of_type(PACK, "slash")
        if _color_of(PACK.deck.cards[card_id]) is Color.RED
    )


def _reds(count: int, *, exclude: tuple[int, ...] = ()) -> list[int]:
    out: list[int] = []
    for card_id in range(len(PACK.deck.cards)):
        card = PACK.deck.cards[card_id]
        if card_id in exclude or card_id == INDULGENCE or card_id == BARBARIAN:
            continue
        if _color_of(card) is Color.RED:
            out.append(card_id)
        if len(out) >= count:
            break
    return out


def _deck(*head: int, exclude: tuple[int, ...] = ()) -> tuple[int, ...]:
    """牌堆：``head`` 在前（判定牌 / 牌堆顶），其余按 id 序；``exclude`` 是已发到手上的牌。"""
    used = {*head, *exclude}
    return (*head, *(card_id for card_id in range(len(PACK.deck.cards)) if card_id not in used))


def _find(query, predicate):
    for action in query.legal_actions:
        if predicate(action):
            return action
    return None


class Scripted:
    """座位脚本：先跑 handler；其余询问走最小合法应答（能结束阶段就结束、能放弃就放弃）。"""

    def __init__(self, handler=None) -> None:
        self._handler = handler
        self.seen: list = []

    def respond(self, query):
        self.seen.append(query)
        if self._handler is not None:
            action = self._handler(query)
            if action is not None:
                return action
        if query.kind == "PLAY_PHASE":
            return _find(query, lambda a: isinstance(a, EndPhase)) or query.legal_actions[0]
        if query.kind == "RESPOND":
            return _find(query, lambda a: isinstance(a, Pass)) or query.legal_actions[0]
        return query.legal_actions[0]


def _confirm(query, *, skill: str):
    """确认步（单选项 + 放弃）：``skill`` = ``hongyuan:activate_loss`` 一类。

    票 06 起按**主体**展开的步骤会在末尾多一段 ``:<uid>``（两次同事件触发各自缓存答案）；
    匹配按前缀，故两种形状都认。
    """
    if query.kind != "SELECT_OPTION":
        return None
    actual = str(getattr(query, "skill_id", ""))
    if actual != skill and not actual.startswith(f"{skill}:"):
        return None
    return _find(query, lambda a: isinstance(a, SelectOption))


def _pick_deck(query):
    if query.kind != "SELECT_CARDS" or str(getattr(query, "skill_id", "")) != HUANSHI:
        return None
    index = next(
        index for index, slot in enumerate(query.slots) if slot.ref.zone is Zone.DECK
    )
    return _find(
        query, lambda a: isinstance(a, SelectCards) and a.picks == (index,)
    )


# ------------------------------------------------------------------ 注册 -----


def test_the_hero_and_its_three_skills_are_registered() -> None:
    from sgs.skills import CATALOG

    for skill_id in (HUANSHI, HONGYUAN, MINGZHE):
        assert skill_id in CATALOG
    assert CATALOG[HONGYUAN].charge is not None
    assert (CATALOG[HONGYUAN].charge.x, CATALOG[HONGYUAN].charge.y) == (1, 3)
    assert CATALOG[HUANSHI].rejudge_capable is True
    assert CATALOG[MINGZHE].locked is True


# ------------------------------------------------------------------ 缓释 -----


def test_huanshi_offers_the_peeked_top_card_plus_the_hand_and_moves_the_old_judge_card_to_hand():
    """一次判定一问：候选 = 手牌 + 观看的牌堆顶；选牌堆顶 ⇒ 原判定牌进**弃牌堆**。"""
    original = _black_slash()
    top, *hand = _reds(3, exclude=(original,))
    hand = tuple(hand)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=4, judge=(INDULGENCE,)),
            SeatSpec(hp=4, hero=HERO, hand=hand),
        ],
        deck=_deck(original, top, exclude=hand),
        turn_seat=0,
    )
    holder = Scripted(_pick_deck)
    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [Scripted(), holder], turns=1)

    query = next(q for q in holder.seen if str(getattr(q, "skill_id", "")) == HUANSHI)
    assert query.kind == "SELECT_CARDS" and query.actor == 1
    assert query.spec.optional is True
    assert {(slot.ref.zone, slot.card.card_id) for slot in query.slots} == {
        (Zone.HAND, card) for card in hand
    } | {(Zone.DECK, top)}
    assert {card.card_id for card in query.revealed} == {*hand, top}
    assert original in engine.state.discard, "原判定牌进弃牌堆（用户 2026-12-06 裁定）"
    assert original not in engine.state.player(1).hand
    assert top not in engine.state.deck and top in engine.state.discard
    assert Timing.PHASE_PLAY_START in [
        record.timing for record in engine.records if record.kind == "timing"
    ], "判定牌被换成红桃 ⇒ 乐不思蜀不跳过出牌阶段"


def test_huanshi_with_a_hand_card_puts_the_old_judge_card_in_hand() -> None:
    """用手牌替换 ⇒ 原判定牌进**自己手牌**（与【鬼道】的「替换」同档，用户 2026-12-06）。"""
    original = _black_slash()
    top, *hand = _reds(3, exclude=(original,))
    hand = tuple(hand)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=4, judge=(INDULGENCE,)),
            SeatSpec(hp=4, hero=HERO, hand=hand),
        ],
        deck=_deck(original, top, exclude=hand),
        turn_seat=0,
    )

    def pick_hand(query):
        if str(getattr(query, "skill_id", "")) != HUANSHI:
            return None
        index = next(
            index for index, slot in enumerate(query.slots) if slot.ref.zone is Zone.HAND
        )
        return _find(
            query, lambda action: isinstance(action, SelectCards) and action.picks == (index,)
        )

    holder = Scripted(pick_hand)
    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [Scripted(), holder], turns=1)
    assert any(
        getattr(record, "delta_type", None) == "card_move"
        and record.to_zone.zone is Zone.HAND
        and record.to_zone.seat == 1
        and original in [card.card_id for card in record.cards]
        for record in engine.records
    ), "手牌替换 ⇒ 原判定牌进自己手牌（看记录流）"


def test_huanshi_can_be_declined_and_the_judgment_is_unchanged() -> None:
    original = _black_slash()
    top, *hand = _reds(3, exclude=(original,))
    hand = tuple(hand)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=4, judge=(INDULGENCE,)),
            SeatSpec(hp=4, hero=HERO, hand=hand),
        ],
        deck=_deck(original, top, exclude=hand),
        turn_seat=0,
    )

    def decline(query):
        if str(getattr(query, "skill_id", "")) != HUANSHI:
            return None
        return _find(query, lambda a: isinstance(a, Pass))

    holder = Scripted(decline)
    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [Scripted(), holder], turns=1)
    assert original in engine.state.discard
    assert Timing.PHASE_PLAY_START not in [
        record.timing for record in engine.records if record.kind == "timing"
    ], "放弃 ⇒ 黑判定照常跳过出牌阶段"


def test_huanshi_without_hand_cards_still_offers_the_peeked_card() -> None:
    original = _black_slash()
    top = _reds(1, exclude=(original,))[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=4, judge=(INDULGENCE,)),
            SeatSpec(hp=4, hero=HERO),
        ],
        deck=_deck(original, top),
        turn_seat=0,
    )
    holder = Scripted(_pick_deck)
    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [Scripted(), holder], turns=1)
    query = next(q for q in holder.seen if str(getattr(q, "skill_id", "")) == HUANSHI)
    assert [slot.ref.zone for slot in query.slots] == [Zone.DECK]
    assert original in engine.state.discard


# ------------------------------------------------------------------ 弘援 -----


def test_hongyuan_second_clause_costs_a_charge_point_and_draws_two_for_the_loser() -> None:
    """别人一次性失去 ≥2 张 ⇒ ② 确认 ⇒ 花 1 点、失去者摸两张。"""
    hand = tuple(_reds(3))
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=1, hp_max=1, hand=hand),  # 弃牌阶段一次弃掉 ≥2 张
            SeatSpec(hp=4, hero=HERO),
        ],
        deck=_deck(exclude=hand),
        turn_seat=0,
    )
    holder = Scripted(lambda query: _confirm(query, skill="hongyuan:activate_loss"))
    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [Scripted(), holder], turns=1)

    query = next(
        q
        for q in holder.seen
        if str(getattr(q, "skill_id", "")).startswith("hongyuan:activate_loss")
    )
    assert query.kind == "SELECT_OPTION" and query.actor == 1
    assert engine.state.player(1).charge_points == 0
    deltas = [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "charge_point"
    ]
    assert deltas and deltas[-1].before == 1 and deltas[-1].after == 0, (
        "开局播种了 1 点（无 delta），② 花掉它"
    )


def test_hongyuan_first_clause_asks_for_one_or_two_seats_and_draws_one_each() -> None:
    """自己一次性获得 ≥2 张（摸牌阶段）⇒ ① 确认 ⇒ 选 1–2 名角色、各摸一张。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4), SeatSpec(hp=4, hero=HERO)],
        deck=_deck(),
        turn_seat=0,
    )

    def handle(query):
        if _confirm(query, skill="hongyuan:activate_gain") is not None:
            return _confirm(query, skill="hongyuan:activate_gain")
        if query.kind == "SELECT_OPTIONS" and str(getattr(query, "skill_id", "")).startswith(
            "hongyuan:seat"
        ):
            choices = tuple(
                text for text in query.options if text == "seat:1"
            )
            return SelectOptions(choices=choices, answers_seq=query.seq)
        return None

    holder = Scripted(handle)
    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [Scripted(), holder], turns=2)
    assert engine.state.player(1).charge_points == 0, "① 花了 1 点"
    assert any(
        getattr(record, "delta_type", None) == "charge_point"
        for record in engine.records
    )


def _transfer_two_cards(engine):
    """把座位 0 的两张手牌交给座位 1（PUT）：一个移动事件同时满足弘援 ①②。"""
    first, second = engine.state.player(0).hand[:2]
    control = engine.move_in_frame(
        None,
        engine.state.refs((first, second)),
        to_zone=ZoneRef(Zone.HAND, 1),
        reason=MoveReason.PUT,
        owner=1,
        actor=0,
    )
    assert control == "stay"
    return first, second


def _drive_pending(engine, answer):
    """把挂起的移动跑到收口（询问逐条交 ``answer``）。"""
    for _ in range(40):
        pending = engine.pending
        if pending is not None:
            engine.submit(answer(pending))
            continue
        if not engine._move_pending:
            return
        engine._step()
    raise AssertionError("挂起的移动没有跑完")  # pragma: no cover


def test_hongyuan_goes_gain_first_and_skips_the_loss_clause_when_the_last_point_is_spent() -> None:
    """① 花掉最后 1 点后，② 轮到时付不起 ⇒ **直接跳过、不发询问**（用户 2026-12-06 最终裁定）。"""
    first, second = _reds(2)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4, hand=(first, second)), SeatSpec(hp=4, hero=HERO)],
        deck=_deck(exclude=(first, second)),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    engine._step()  # L0（播种 1 点）
    asked: list[str] = []

    def answer(query):
        skill_id = str(getattr(query, "skill_id", ""))
        asked.append(skill_id)
        if query.kind == "SELECT_OPTION" and skill_id.startswith(
            "hongyuan:activate_gain"
        ):
            return _find(
                query,
                lambda action: isinstance(action, SelectOption)
                and action.choice == "activate",
            )
        if query.kind == "SELECT_OPTIONS" and skill_id.startswith("hongyuan:seat"):
            return SelectOptions(choices=("seat:1",), answers_seq=query.seq)
        raise AssertionError(f"意外的询问：{query.kind} {skill_id}")

    _transfer_two_cards(engine)
    _drive_pending(engine, answer)
    assert asked == ["hongyuan:activate_gain", "hongyuan:seat"], "② 付不起 ⇒ 整步不出现"
    assert engine.state.player(1).charge_points == 0
    assert first in engine.state.player(1).hand and second in engine.state.player(1).hand


def test_hongyuan_asks_both_clauses_when_the_pool_can_pay_twice() -> None:
    """池有 2 点：按技能文本顺序先①（获得）再②（失去），各问一次、各花 1 点（= 两次发动）。"""
    first, second = _reds(2)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4, hand=(first, second)), SeatSpec(hp=4, hero=HERO)],
        deck=_deck(exclude=(first, second)),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    engine._step()  # L0（播种 1 点）
    assert engine.gain_charge(None, 1, 1) is True  # 补到 2 点
    asked: list[str] = []

    def answer(query):
        skill_id = str(getattr(query, "skill_id", ""))
        asked.append(skill_id)
        if query.kind == "SELECT_OPTION" and skill_id.startswith(
            "hongyuan:activate_gain"
        ):
            return _find(
                query,
                lambda action: isinstance(action, SelectOption)
                and action.choice == "activate",
            )
        if query.kind == "SELECT_OPTIONS" and skill_id.startswith("hongyuan:seat"):
            return SelectOptions(choices=("seat:1",), answers_seq=query.seq)
        if query.kind == "SELECT_OPTION" and skill_id.startswith(
            "hongyuan:activate_loss"
        ):
            return _find(
                query,
                lambda action: isinstance(action, SelectOption)
                and action.choice == "activate",
            )
        raise AssertionError(f"意外的询问：{query.kind} {skill_id}")

    _transfer_two_cards(engine)
    _drive_pending(engine, answer)
    assert [item for item in asked if item.startswith("hongyuan:activate")] == [
        "hongyuan:activate_gain",
        "hongyuan:activate_loss:0",
    ], "一个事件、不分先后 ⇒ 按技能文本顺序先①再②（② 按主体展开、末尾带 uid）"
    assert engine.state.player(1).charge_points == 0, "两条各花 1 点"


def test_hongyuan_second_clause_counts_a_cross_zone_operation_as_one_two_card_loss():
    """② 「一次性失去至少两张牌」按**整条操作**算：一条操作里弃"一手牌 + 一件装备"。

    票 04（spec §4 验收 5）：跨区来源登记进**同一条操作**（``_move_by_source`` 的分组 /
    引擎的 ``begin_operation``），一次派发 ⇒ 2 张失去 ⇒ "一次性失去 2 张"成立。票 03 的
    过渡态只看**首条移动**的 ``len(cards)``（首条 = 手牌组 = 1 张），② 不触发。

    票面原写"一手牌 + 一装备的**转化**"：现行牌册的多源转化（丈八 / 乱击）只收手牌，
    跨区来源的真实站点是 ``_move_by_source``（制衡 / 贯石斧 / 节钺），故这里按同一条操作
    形状（引擎的 begin/end 入口，与 ``_transfer_two_cards`` 同姿态）直接构造。
    """
    equip_card = cards_of_type(PACK, "chitu")[0]
    hand_card = _reds(1, exclude=(equip_card,))[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(hand_card,), equip=(equip_card,)),
            SeatSpec(hp=4, hero=HERO),
        ],
        deck=_deck(exclude=(hand_card, equip_card)),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)
    engine._step()  # L0（播种 1 点蓄力）
    # 一条操作、两条移动（手牌区 + 装备区）：派发推迟到 end_operation 之后一次。
    engine.begin_operation(None, 0)
    engine.move_in_frame(
        None,
        engine.state.refs((hand_card,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=0,
    )
    engine.move_in_frame(
        None,
        engine.state.refs((equip_card,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=0,
    )
    control = engine.end_operation()
    assert control == "stay", "② 的确认询问把这条操作的派发挂起"
    assert hand_card in engine.state.discard and equip_card in engine.state.discard, (
        "手牌与装备都离开了原区（操作末态在弃牌堆）"
    )

    asked: list[str] = []

    def answer(query):
        skill_id = str(getattr(query, "skill_id", ""))
        asked.append(skill_id)
        if query.kind == "SELECT_OPTION" and skill_id.startswith(
            "hongyuan:activate_loss"
        ):
            return _find(
                query,
                lambda action: isinstance(action, SelectOption)
                and action.choice == "activate",
            )
        raise AssertionError(f"意外的询问：{query.kind} {skill_id}")

    _drive_pending(engine, answer)
    assert any(item.startswith("hongyuan:activate_loss") for item in asked), (
        "跨区一次性失去 2 张 ⇒ ② 被问一次"
    )
    assert engine.state.player(1).charge_points == 0, "② 花了 1 点"
    assert len(engine.state.player(0).hand) == 2, "② 令失去牌的角色摸两张"


def _jie_fanjian_seat_zero_answered(engine) -> bool:
    """界【反间】结算完、座位 0 回到第二次出牌阶段询问（复用票 07 的停止条件）。"""
    return (
        engine.pending is not None
        and engine.pending.kind == QueryKind.PLAY_PHASE
        and engine.pending.actor == 0
        and sum(
            1
            for record in engine.records
            if record.kind == "query"
            and record.query.kind == QueryKind.PLAY_PHASE
            and record.query.actor == 0
        )
        >= 2
    )


def _jie_fanjian_with_hongyuan_holder(
    *, target_equip: tuple[int, ...] = (), target_judge: tuple[int, ...] = ()
) -> tuple[Engine, Scripted]:
    """3 人局：座位 0 界周瑜（反间）、座位 1 目标、座位 2 谋诸葛瑾（弘援）。

    座位 0 手里只有一张红桃（交出的牌）；目标手里起初只有一张异花色，所以选项①里
    **手牌**的同花色牌恰有 1 张（刚收到的那张）。装备区 / 判定区由调用方摆。
    """
    given = cards_of_type(PACK, "peach_garden")[0]
    different = _black_slash()
    used = {given, different, *target_equip, *target_judge}
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(given,)),
            SeatSpec(hand=(different,), equip=target_equip, judge=target_judge),
            SeatSpec(hp=4, hero=HERO),
        ],
        deck=_deck(exclude=tuple(used)),
        turn_seat=0,
    )
    state.player(0).granted_skills.append(JIE_FANJIAN)
    engine = Engine.from_state(state, seed=1)
    holder = Scripted(lambda query: _confirm(query, skill="hongyuan:activate_loss"))

    def answer_source(query):
        skill_id = str(getattr(query, "skill_id", ""))
        if query.kind == QueryKind.PLAY_PHASE and query.actor == 0:
            return _find(
                query,
                lambda action: isinstance(action, ActivateSkill)
                and action.skill_id == JIE_FANJIAN,
            )
        if query.kind == QueryKind.SELECT_CARDS:
            return query.legal_actions[0]
        if skill_id == "fanjian:seat":
            return _find(
                query,
                lambda action: isinstance(action, SelectOption)
                and action.choice == "seat:1",
            )
        return None

    def answer_target(query):
        if str(getattr(query, "skill_id", "")) == "fanjian:choice":
            return _find(
                query,
                lambda action: isinstance(action, SelectOption)
                and action.choice == "discard_suit",
            )
        return None

    players = [Scripted(answer_source), Scripted(answer_target), holder]
    _drive(engine, players, _jie_fanjian_seat_zero_answered)
    return engine, holder


def test_jie_fanjian_cross_zone_discard_triggers_hongyuan_loss_clause_once() -> None:
    """票 07：目标手牌 + 装备区的同花色牌**一次**失去 ⇒ 弘援② 只问一次。

    手牌的同花色只有刚收到的那 1 张，装备区再弃 1 张同花色装备：两区同属一条操作
    才够"一次性失去至少两张"。若只弃手牌（旧实现），弘援② 不会触发；若跨区分成两条
    操作，则每条只有 1 张，也不会触发。判定区的同花色牌不计入失去、也不离开判定区。
    """
    heart_equip = cards_of_type(PACK, "chitu")[0]  # ♥5
    heart_judge = INDULGENCE  # ♥6
    engine, holder = _jie_fanjian_with_hongyuan_holder(
        target_equip=(heart_equip,), target_judge=(heart_judge,)
    )
    given = cards_of_type(PACK, "peach_garden")[0]
    target = engine.state.player(1)

    assert given in engine.state.discard, "交出的那张同花色 ⇒ 随选项①弃置"
    assert heart_equip in engine.state.discard, "装备区同花色装备也弃置"
    assert heart_judge in target.judge, "判定区同花色牌不算"
    assert target.equip == [], "装备区只剩被弃掉的那张"
    assert len(target.hand) == 3, "原来的异花色 + 弘援② 摸的两张"

    loss_asks = [
        query
        for query in holder.seen
        if str(getattr(query, "skill_id", "")).startswith("hongyuan:activate_loss")
    ]
    assert len(loss_asks) == 1, "跨区同花色一次失去 2 张 ⇒ 弘援② 只问一次"
    assert engine.state.player(2).charge_points == 0, "回答发动 ⇒ 花 1 点"
    discard_moves = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is MoveReason.DISCARD
        and record.from_zone.seat == 1
    ]
    assert len(discard_moves) == 2, "按来源区拆成手牌 / 装备两条 card_move"
    dispatches = [
        record
        for record in engine.records
        if record.kind == "timing"
        and record.timing is Timing.MOVE_AFTER
        and record.seq > discard_moves[0].seq
        and any(
            card.card_id in {given, heart_equip} for card in record.cards
        )
    ]
    assert len(dispatches) == 1, "跨区弃置只派发一次 MOVE_AFTER"


def test_jie_fanjian_single_card_discard_does_not_trigger_hongyuan_loss_clause() -> None:
    """票 07 反例：目标一次只失去 1 张（手牌）⇒ 弘援② 不触发。

    判定区摆一张同花色牌，确认它既不动、也不被数成失去。
    """
    engine, holder = _jie_fanjian_with_hongyuan_holder(target_judge=(INDULGENCE,))
    given = cards_of_type(PACK, "peach_garden")[0]
    target = engine.state.player(1)

    assert given in engine.state.discard, "选项①仍弃掉这唯一一张同花色手牌"
    assert INDULGENCE in target.judge, "判定区同花色牌不算"
    assert target.equip == []
    assert not [
        query
        for query in holder.seen
        if str(getattr(query, "skill_id", "")).startswith("hongyuan:activate_loss")
    ], "只失去 1 张 ⇒ 弘援② 不发确认询问"
    assert engine.state.player(2).charge_points == 1, "没有发动 ⇒ 蓄力点不花"


# ------------------------------------------------------------------ 明哲 -----


def _mingzhe_state(*, hand: tuple[int, ...]):
    excluded = {BARBARIAN, *hand}
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=4, hand=(BARBARIAN,)),
            SeatSpec(hp=4, hero=HERO, hand=hand),
        ],
        deck=tuple(
            card_id
            for card_id in range(len(PACK.deck.cards))
            if card_id not in excluded
        ),
        turn_seat=0,
    )


def test_mingzhe_is_locked_and_grants_a_charge_point_to_a_charge_skill_holder() -> None:
    """锁定技：南蛮窗口里诸葛瑾打出一张【杀】失去牌 ⇒ 必选一名角色 ⇒ 自己有蓄力技 +1 点。"""
    slash = _red_slash()
    state = _mingzhe_state(hand=(slash,))

    def handle(query):
        if query.kind == "PLAY_PHASE" and query.actor == 0:
            return _find(
                query,
                lambda action: isinstance(action, UseCard)
                and action.targets == (1,)
                and action.card.card_id == BARBARIAN,
            )
        if query.kind == "RESPOND":
            # 南蛮窗口：打出那张【杀】（失去一张手牌，触发明哲）。
            return _find(query, lambda action: action.kind == "PlayCard")
        if query.kind == "SELECT_OPTION" and str(getattr(query, "skill_id", "")).startswith(
            "mingzhe:seat"
        ):
            # 单选一名角色 = 「seat:N」选项（界面在牌桌上点武将）。
            return _find(query, lambda action: isinstance(action, SelectOption)
                         and action.choice == "seat:1")
        return None

    first = Scripted(handle)
    second = Scripted(handle)
    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [first, second], turns=1)

    chose = [
        q
        for q in second.seen
        if str(getattr(q, "skill_id", "")).startswith("mingzhe:seat")
    ]
    assert chose, "锁定技不问「是否发动」，但要问「选择一名角色」"
    assert chose[0].kind == "SELECT_OPTION"
    assert chose[0].options == ("seat:0", "seat:1"), "池含自己（Q8）"
    assert engine.state.player(1).charge_points == 2, "① 给有蓄力技的自己 +1 点"


# ---------------------------------------------------------------------------
# 谋攻篇-能包·谋公孙瓒（mou-gongsunzan 票 01）：【义从】①②③ 与【趫猛】
#
# 用户 2026-12-07 签的口径（票面 §0）：P1 = 距离恒 **-1**（牌面那句 `（X为你消耗的…）`
# 是测试版 `-X` 的残句，删掉不看）；P2 = X ∈ [1, 蓄力点] + 置牌时按 4 张封顶；P3 = 趫猛
# 不含自己；P4 = 其区域无牌时选项 1 不进候选；P5 = 牌堆里没有该牌名 ⇒ 该张不发生；
# P6 =「直至本轮结束」= 记 `round + 1` 的位段（轮次推进后自然失效，不需要清位）。
# ---------------------------------------------------------------------------

GSZ = "mou_gongsunzan"
YICONG = "hero.mou_gongsunzan.yicong"
QIAOMENG = "hero.mou_gongsunzan.qiaomeng"


def _gongsunzan_state(*, seats: int = 4, zone: tuple[int, ...] = ()):
    """4 人环（座位距离 2 = 对角）：便于看出 ∓1 的效果；其余座位是白板。"""
    specs = [SeatSpec(hero=GSZ)] + [SeatSpec() for _ in range(seats - 1)]
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=tuple(
            card_id
            for card_id in range(len(PACK.deck.cards))
            if card_id not in zone
        ),
        turn_seat=0,
    )
    if zone:
        key = hero_card_zone_key(0, YICONG)
        state.player(0).hero_cards[key] = HeroCardZone(
            skill_id=YICONG, owner=0, cards=list(zone)
        )
    return state


def _zone_cards(state, seat: int = 0) -> tuple[int, ...]:
    return tuple(state.hero_zone(seat, hero_card_zone_key(seat, YICONG)))


def _option(query, *, skill: str, choice: str):
    if query.kind != "SELECT_OPTION":
        return None
    if str(getattr(query, "skill_id", "")) != skill:
        return None
    return _find(
        query, lambda action: isinstance(action, SelectOption) and action.choice == choice
    )


def _yicong_handler(*, points: str | None = "2 点", option: str | None = "yicong:attack"):
    """义从的三问：发动 → 几点 → 哪一项（``None`` = 该问交回缺省应答）。"""

    def handle(query):
        if query.kind == "SKILL_ACTIVATION":
            return _find(
                query,
                lambda action: isinstance(action, ActivateSkill)
                and action.skill_id == YICONG,
            )
        if points is not None:
            action = _option(query, skill=f"{YICONG}:amount", choice=points)
            if action is not None:
                return action
        if option is not None:
            action = _option(query, skill=f"{YICONG}:choice", choice=option)
            if action is not None:
                return action
        return None

    return handle


def test_mou_gongsunzan_is_registered_as_a_charge_placement_hero() -> None:
    """注册面：义从 = 蓄力技 2/4 + 放置类 + 手牌等价；趫猛不是蓄力技。"""
    from sgs.data import PlacementReturn, PlacementVisibility, hero_placement_decl
    from sgs.skills import CATALOG

    yicong = CATALOG[YICONG]
    assert yicong.charge is not None
    assert (yicong.charge.x, yicong.charge.y, yicong.charge.cost) == (2, 4, 1)
    assert yicong.places_on_hero_card is True
    assert yicong.hand_equivalent_zone is True, "③ 的全部实现 = 这一个声明"
    assert yicong.locked is False, "蓄力技写「可以」⇒ 不是锁定技"
    assert CATALOG[QIAOMENG].charge is None
    decl = hero_placement_decl(YICONG, pack_id="mou_gong_neng")
    assert decl is not None
    assert decl.visibility is PlacementVisibility.PUBLIC, "「扈」公开"
    assert decl.return_timing is PlacementReturn.NEVER, "永不自动归还"
    assert decl.extra_effect is True, "放置之外还有距离那半"


def test_yicong_asks_points_then_the_option_and_places_slash_hu() -> None:
    """正例：轮首 → 是否发动 → 「2 点」→ 选项 1 ⇒ 花 2 点、两张【杀】成为「扈」。"""
    state = _gongsunzan_state()
    holder = Scripted(_yicong_handler())
    engine = Engine.from_state(state, seed=7)
    run_turns(engine, [holder, Scripted(), Scripted(), Scripted()], turns=1)

    amounts = [
        q for q in holder.seen if str(getattr(q, "skill_id", "")) == f"{YICONG}:amount"
    ]
    assert amounts, "轮首先问「消耗几点」"
    assert amounts[0].options == ("1 点", "2 点"), "蓄力技（2/4）⇒ 开局 2 点"
    choices = [
        q for q in holder.seen if str(getattr(q, "skill_id", "")) == f"{YICONG}:choice"
    ]
    assert choices and choices[0].options == ("yicong:attack", "yicong:defense")
    assert engine.state.player(0).charge_points == 0, "花掉 2 点"
    zone = _zone_cards(engine.state)
    assert len(zone) == 2, "X = 2 ⇒ 两张「扈」"
    assert all(str(engine.state.card(card_id).type) == "slash" for card_id in zone)
    assert engine.state.round == 1


def test_yicong_option_two_lengthens_others_distance_to_you_this_round() -> None:
    """选项 2：别人算你 +1、你算别人不变；置的是【闪】。"""
    from sgs.effects import distance

    state = _gongsunzan_state()
    holder = Scripted(
        _yicong_handler(points="1 点", option="yicong:defense")
    )
    engine = Engine.from_state(state, seed=7)
    run_turns(engine, [holder, Scripted(), Scripted(), Scripted()], turns=1)

    assert distance(engine.state, 2, 0) == 3, "对角 2 + 1"
    assert distance(engine.state, 0, 2) == 2, "选项 2 不改主体侧"
    zone = _zone_cards(engine.state)
    assert len(zone) == 1
    assert all(str(engine.state.card(card_id).type) == "dodge" for card_id in zone)


def test_yicong_option_one_shortens_your_distance_only_this_round() -> None:
    """选项 1：你算别人 -1、别人算你不变；**下一轮**（位段对不上）自动失效。"""
    from sgs.effects import distance

    state = _gongsunzan_state()
    holder = Scripted(_yicong_handler(points="1 点", option="yicong:attack"))
    engine = Engine.from_state(state, seed=7)
    run_turns(engine, [holder, Scripted(), Scripted(), Scripted()], turns=1)
    assert distance(engine.state, 0, 2) == 1, "2 - 1"

    # 轮次推进 ⇒ 同一个技能被**重新问**（第二轮的轮首），旧效果不叠加、也不残留。
    engine.state.round += 1
    assert distance(engine.state, 0, 2) == 2, "本轮没发动 ⇒ 没有修正"


def test_yicong_is_not_offered_without_a_charge_point() -> None:
    """G1：第一轮花光 2 点 ⇒ 第二轮的轮首连「是否发动」都不发。"""
    state = _gongsunzan_state(seats=2)
    holder = Scripted(_yicong_handler(points="2 点", option="yicong:attack"))
    engine = Engine.from_state(state, seed=7)
    run_turns(engine, [holder, Scripted()], turns=3)

    asked = [
        q
        for q in holder.seen
        if q.kind == "SKILL_ACTIVATION" and str(getattr(q, "skill_id", "")) == YICONG
    ]
    assert len(asked) == 1, "只有第一轮付得起"
    assert engine.state.player(0).charge_points == 0


def test_declining_yicong_spends_nothing() -> None:
    """X 那一问点「放弃」⇒ 整条不发动、**代价未付**、一张「扈」都不置。"""
    from sgs.effects import distance

    state = _gongsunzan_state()

    def handler(query):
        if query.kind == "SKILL_ACTIVATION":
            return _find(
                query,
                lambda action: isinstance(action, ActivateSkill)
                and action.skill_id == YICONG,
            )
        if str(getattr(query, "skill_id", "")) == f"{YICONG}:amount":
            return _find(query, lambda action: isinstance(action, Pass))
        return None

    holder = Scripted(handler)
    engine = Engine.from_state(state, seed=7)
    run_turns(engine, [holder, Scripted(), Scripted(), Scripted()], turns=1)

    assert engine.state.player(0).charge_points == 2, "放弃 ≠ 花点"
    assert _zone_cards(engine.state) == ()
    assert distance(engine.state, 0, 2) == 2, "没有距离修正"


def test_yicong_stops_placing_at_four_hu_but_still_sells_the_distance() -> None:
    """P2：已有 4 张「扈」时再发动 ⇒ 不再置牌，但距离那半照常（点数照付）。"""
    from sgs.effects import distance

    slashes = tuple(cards_of_type(PACK, "slash")[:4])
    state = _gongsunzan_state(zone=slashes)
    holder = Scripted(_yicong_handler(points="2 点", option="yicong:attack"))
    engine = Engine.from_state(state, seed=7)
    run_turns(engine, [holder, Scripted(), Scripted(), Scripted()], turns=1)

    assert _zone_cards(engine.state) == slashes, "封顶 4：一张都不再进"
    assert engine.state.player(0).charge_points == 0, "点数照样花"
    assert distance(engine.state, 0, 2) == 1, "距离那半仍然生效"


def test_hu_can_be_used_and_played_as_hand_cards() -> None:
    """③：区里的牌进 `hand_like_cards`、出牌阶段是普通 `UseCard` 候选（不是特判）。"""
    from sgs.effects import hand_like_cards, legal_actions_for
    from sgs.state import QueryKind

    slash = cards_of_type(PACK, "slash")[0]
    dodge = cards_of_type(PACK, "dodge")[0]
    state = _gongsunzan_state(seats=2, zone=(slash, dodge))

    assert hand_like_cards(state, 0) == (slash, dodge), "存活实例 ⇒ 「扈」可当手牌用"

    play = legal_actions_for(state, 0, QueryKind.PLAY_PHASE, answers_seq=1)
    assert [
        action.targets
        for action in play
        if isinstance(action, UseCard) and action.card.card_id == slash
    ] == [(1,)], "「扈」里的【杀】是出牌阶段候选"
    assert not state.player(0).hand, "「扈」不是手牌（手牌区仍是空的）"


def test_losing_yicong_drops_the_distance_and_the_zone() -> None:
    """失去技能（≠ 失效）：距离修正停摆，且它放在自己武将牌上的「扈」进弃牌堆。"""
    from sgs.effects import distance

    slash = cards_of_type(PACK, "slash")[0]
    state = _gongsunzan_state(zone=(slash,))
    holder = Scripted(_yicong_handler(points="1 点", option="yicong:attack"))
    engine = Engine.from_state(state, seed=7)
    run_turns(engine, [holder, Scripted(), Scripted(), Scripted()], turns=1)
    assert distance(engine.state, 0, 2) == 1

    engine.lose_skill(0, YICONG)
    assert distance(engine.state, 0, 2) == 2, "实例不在 ⇒ 修饰器不解析"
    assert _zone_cards(engine.state) == (), "失去技能的清区"
    assert slash in engine.state.discard or slash in _zone_cards(engine.state)


# ------------------------------------------------------------------ 趫猛 -----


def _qiaomeng_engine(*, target: SeatSpec, card_type: str = "slash"):
    """把一条伤害帧压在栈上：来源 = 座位 0（谋公孙瓒）、渠道牌 = ``card_type``。"""
    from sgs.state import FrameKind

    card = cards_of_type(PACK, card_type)[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=GSZ), target],
        deck=_deck(exclude=(card, *target.hand, *target.equip, *target.judge)),
        processing=(card,),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 0,
            "targets": (1,),
            "card": state.card(card),
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 1,
            "channel": state.card(card),
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    return engine, state


def _run_damage_frame(engine, state, players):
    from support import run_queries

    run_queries(
        engine,
        players + [Scripted()] * (len(state.players) - len(players)),
        lambda e: not e.stack,
    )
    return engine


def _qiaomeng_players(*, choice: str, pick=None):
    """公孙瓒（0）：答发动 + 选项 + 选牌；其余放弃。"""
    activations: list = []
    options: list = []
    selections: list = []

    def respond(query):
        if query.actor != 0:
            return None
        if query.kind == "SKILL_ACTIVATION":
            activations.append(query)
            return _find(
                query,
                lambda action: isinstance(action, ActivateSkill)
                and action.skill_id == QIAOMENG,
            )
        if str(getattr(query, "skill_id", "")) == f"{QIAOMENG}:opt":
            options.append(query)
            return _option(query, skill=f"{QIAOMENG}:opt", choice=choice)
        if query.kind == "SELECT_CARDS":
            # 钩子回调里的选牌面没有 SKILL 帧 ⇒ 询问的 `skill_id` 缺省（同【定乱】）。
            selections.append(query)
            return pick(query) if pick is not None else query.legal_actions[0]
        return None

    return Scripted(respond), activations, options, selections


def test_qiaomeng_discards_a_card_from_the_damaged_area_and_draws_one() -> None:
    """选项 1：选其区域里的一张牌 ⇒ 弃置（弃置者 = 公孙瓒）⇒ 自己摸一张。"""
    peach = cards_of_type(PACK, "peach")[0]
    engine, state = _qiaomeng_engine(target=SeatSpec(hand=(peach,)))
    before_hand = len(state.player(0).hand)

    player, _activations, options, selections = _qiaomeng_players(
        choice="qiaomeng:discard"
    )
    _run_damage_frame(engine, state, [player])

    assert options and options[0].options == ("qiaomeng:discard", "qiaomeng:charge")
    assert selections, "选项 1 才有选牌步"
    assert peach in engine.state.discard, "选了其手牌（看不到牌面 ⇒ 按位置盲选）"
    assert len(engine.state.player(0).hand) == before_hand + 1, "弃其一张 + 自己摸一张"


def test_qiaomeng_gains_three_charge_points() -> None:
    """选项 2：获得 3 点「蓄力」点（上限 4 处截断）。"""
    engine, state = _qiaomeng_engine(target=SeatSpec(hand=()))
    player, _activations, _options, selections = _qiaomeng_players(
        choice="qiaomeng:charge"
    )
    _run_damage_frame(engine, state, [player])

    assert selections == [], "选项 2 没有选牌步"
    # 开局播种 2 点（x=2）+ 3 点 ⇒ 在**上限 4** 处截断（gain_charge 的既有夹取）。
    assert engine.state.player(0).charge_points == 4


def test_qiaomeng_hides_the_discard_option_when_the_area_is_empty() -> None:
    """P4：受伤者区域没有牌 ⇒ 只剩选项 2（不铺一个点了必被拒的按钮）。"""
    engine, state = _qiaomeng_engine(target=SeatSpec())
    player, _activations, options, _selections = _qiaomeng_players(
        choice="qiaomeng:charge"
    )
    _run_damage_frame(engine, state, [player])

    assert options and options[0].options == ("qiaomeng:charge",)


def test_qiaomeng_needs_yicong() -> None:
    """「若你拥有技能“义从”」：义从不在了 ⇒ 连「是否发动」都不问。"""
    engine, state = _qiaomeng_engine(target=SeatSpec(hand=(cards_of_type(PACK, "peach")[0],)))
    engine.lose_skill(0, YICONG)

    player, activations, _options, _selections = _qiaomeng_players(
        choice="qiaomeng:charge"
    )
    _run_damage_frame(engine, state, [player])

    assert activations == []


def test_qiaomeng_does_not_trigger_off_a_non_slash_damage() -> None:
    """反例（前半句）：渠道牌不是【杀】族 ⇒ 不触发。"""
    engine, state = _qiaomeng_engine(
        target=SeatSpec(hand=(cards_of_type(PACK, "peach")[0],)), card_type="duel"
    )
    player, activations, _options, _selections = _qiaomeng_players(
        choice="qiaomeng:charge"
    )
    _run_damage_frame(engine, state, [player])

    assert activations == []


def test_qiaomeng_selection_declares_the_target_seat_so_the_table_is_clickable() -> None:
    """`skill-authoring.md` §3.2①：公开区选牌面必须声明 `SelectionSpec.seats`。"""
    peach = cards_of_type(PACK, "peach")[0]
    engine, state = _qiaomeng_engine(target=SeatSpec(hand=(peach,)))
    player, _activations, _options, selections = _qiaomeng_players(
        choice="qiaomeng:discard"
    )
    _run_damage_frame(engine, state, [player])

    assert selections, "选项 1 才有选牌步"
    spec = selections[0].spec
    assert spec.seats == (1,), "声明了受伤者那一座 ⇒ 前端走 isPublicZonePick"
    assert spec.zones == (Zone.HAND, Zone.EQUIP, Zone.JUDGE), "区域 = 手牌 + 装备 + 判定"
    assert spec.total == (1, 1) and spec.optional is False
    assert {slot.ref.zone for slot in selections[0].slots} >= {Zone.HAND}
    assert all(slot.card is None for slot in selections[0].slots if slot.ref.zone is Zone.HAND), (
        "其手牌是隐藏槽（只有位置）"
    )


# ---------------------------------------------------------------------------
# 谋攻篇-能包·谋姜维（mou-jiangwei 票 01）：【挑衅】（蓄力技 4/4）/【志继】/「北伐」
#
# 牌面（用户资产 `/mnt/d/SGS_HEROS/谋攻篇-能包/谋姜维/技能.txt` 逐字）：
#
#     挑衅　蓄力技，（4/4）
#     　①出牌阶段限一次，你可以选择任意名其他角色并消耗等量的“蓄力”点，令这些角色依次
#       选择一项：1.对你使用一张无距离限制的【杀】；2.交给你一张牌。
#     　②当你于弃牌阶段弃置牌后，你获得X点“蓄力”点（X为你此次弃置的牌数）。
#     志继　觉醒技，准备阶段，若你发动“挑衅”选择过至少四名角色，你减1点体力上限，令任意名
#           角色获得“北伐”标记直到你的下回合开始（拥有“北伐”标记的角色只能对你或自己使用牌）。
#
# 用户 2026-12-08 的 D1 口径见 `.scratch/mou-jiangwei/issues/01-mou-jiangwei.md`。
# ---------------------------------------------------------------------------

MOU_JIANGWEI = "mou_jiangwei"
MOU_TAOXIN = "hero.mou_jiangwei.taoxin"
MOU_ZHIJI = "hero.mou_jiangwei.zhiji"


class _MouPlayer:
    """谋姜维方：确认【挑衅】（选指定座位）、答【志继】的座位多选；对面按 ``use_slash`` 应答。"""

    def __init__(self, *, seats=(1,), use_slash: bool = False, give: bool = True) -> None:
        self.seats = tuple(seats)
        self.use_slash = use_slash
        self.give = give
        self.queries: list = []
        self._fallback = PassPlayer()

    def respond(self, query):
        self.queries.append(query)
        kind = query.kind
        if kind == QueryKind.PLAY_PHASE and query.actor == 0:
            if MOU_TAOXIN in (getattr(query, "preactivations", None) or {}):
                return ActivateSkill(
                    skill_id=MOU_TAOXIN,
                    answers_seq=query.seq,
                    choices=tuple(f"seat:{seat}" for seat in self.seats),
                )
        if kind == QueryKind.RESPOND and query.cause is WindowCause.MOU_TAOXIN:
            if self.use_slash:
                for action in query.legal_actions:
                    if isinstance(action, UseCard):
                        return action
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
        return self._fallback.respond(query)


def _mou_state(*, hand=(), foe_hand=(), seats=2, charge=4, phase=Phase.PLAY):
    """座位 0 = 谋姜维（蓄力 ``charge`` 点），其余是敌人；自己在出牌阶段。"""
    specs = [SeatSpec(hero=MOU_JIANGWEI, hand=hand, identity=Identity.LORD)]
    for index in range(seats - 1):
        specs.append(SeatSpec(hand=foe_hand if index == 0 else ()))
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=deck_excluding(PACK, *hand, *foe_hand),
        turn_seat=0,
        phase=phase,
        rule_config=RuleConfig(player_count=seats),
    )
    engine = Engine.from_state(state, seed=7)
    # 开局播种（`_start` 的 `_seed_charge_pools`）会把点数写成 Σx（= 4）⇒ 先让它跑完
    # （把引擎推到第一问），再把蓄力点调成这一条要测的档位。
    _prime(engine)
    engine.state.player(0).charge_points = charge
    return engine


def test_mou_taoxin_is_not_offered_without_charge_points():
    """蓄力 0 点 ⇒ 候选阶段就不产出入口（不是"点了必被拒"）。"""
    engine = _mou_state(charge=0)
    player = _MouPlayer()
    _drive_to_play_phase(engine, player)

    assert MOU_TAOXIN not in {
        skill_id
        for query in player.queries
        if query.kind == QueryKind.PLAY_PHASE
        for skill_id in (getattr(query, "preactivations", None) or {})
    }


def test_mou_taoxin_spends_one_charge_point_per_selected_seat():
    """选 1 名 ⇒ 消耗 1 点蓄力；目标选「交给你一张牌」那张牌进姜维手牌。"""
    gift = cards_of_type(PACK, "dodge")[0]
    engine = _mou_state(foe_hand=(gift,), charge=3)
    player = _MouPlayer(seats=(1,), use_slash=False)
    _drive(
        engine,
        [_MouScripted(player.respond), _MouScripted(player.respond)],
        lambda e: gift in e.state.player(0).hand,
    )

    assert engine.state.player(0).charge_points == 2, "选 1 名 ⇒ 消耗 1 点"
    assert gift in engine.state.player(0).hand, "「交给你一张牌」进姜维手牌"
    assert engine.state.player(0).taoxin_selected_ever == 1, "人次计数 +1（D1-1）"

    asks = [
        query
        for query in player.queries
        if query.kind == QueryKind.SELECT_CARDS and query.actor == 1
    ]
    assert asks, "目标被问『交哪一张牌』"
    assert all(slot.card is not None for slot in asks[0].slots), (
        "目标挑的是自己的手牌 / 装备区 ⇒ 槽位对本人可见（牌桌直选，不在提示区铺选项）"
    )
    assert all(slot.ref.seat == 1 for slot in asks[0].slots), "面里全是目标自己的区"


def test_mou_taoxin_slash_ignores_distance():
    """4 人局：座位 2 到姜维的距离是 2（> 攻击范围 1），照样能对姜维出【杀】（F1）。"""
    slash = cards_of_type(PACK, "slash")[0]
    dodge = cards_of_type(PACK, "dodge")[0]
    engine = _mou_state_seats(foe_hand=(slash, dodge), target_seat=2)
    player = _MouPlayer(seats=(2,), use_slash=True)
    _drive(
        engine,
        [_MouScripted(player.respond) for _ in range(4)],
        lambda e: e.state.player(0).hp < 4,
    )

    assert engine.state.player(0).hp == 3, "那张【杀】真的打到了姜维（无视距离）"


def test_mou_taoxin_gains_charge_after_the_discard_phase():
    """② 弃牌阶段弃置牌后，获得 X 点蓄力（X = 本次弃置的张数）。"""
    hand = tuple(cards_of_type(PACK, "dodge")[:2])
    engine = _mou_state(hand=hand, charge=0, phase=Phase.DISCARD)
    player = _MouPlayer()
    players = [_MouScripted(player.respond), _MouScripted()]
    players[0].respond = _discard_all(player.respond)

    _drive(engine, players, lambda e: e.state.player(0).charge_points >= 2)

    assert engine.state.player(0).charge_points >= 2, "弃两张 ⇒ 至少 2 点蓄力"


def test_zhiji_grants_beifa_markers_that_restrict_targets():
    """觉醒（累计 ≥ 4 人次）：减上限 + 授「北伐」；持标者只能对来源或自己用牌。"""
    engine = _mou_state(charge=4, phase=Phase.PREPARE)
    engine.state.player(0).taoxin_selected_ever = 4
    engine.state.player(0).hp_max = 4
    player = _MouPlayer()
    players = [_MouScripted(_answer_beifa(player.respond))] + [_MouScripted() for _ in range(3)]
    engine.run(
        players,
        stop_when=lambda: bool(engine.state.player(0).markers)
        or not engine.state.player(0).alive,
    )

    assert engine.state.player(0).hp_max == 3, "觉醒减 1 点体力上限"
    markers = [m for m in engine.state.player(0).markers if m.name == "北伐"]
    assert markers and markers[0].source_seat == 0, "标记记来源（D1-8 的口径）"


# --- 上面几条用的公共垫片（与 test_hero_shan.py 同一形状）-------------------------


class _MouScripted:
    """先跑 ``handler``，返回 ``None`` 时退到最小应答；记下每一次询问。"""

    def __init__(self, handler=None) -> None:
        self._handler = handler
        self._fallback = PassPlayer()
        self.queries: list = []

    def respond(self, query):
        self.queries.append(query)
        if self._handler is not None:
            action = self._handler(query)
            if action is not None:
                return action
        return self._fallback.respond(query)


def _prime(engine) -> Engine:
    """把引擎推到第一问（开局播种 / 游戏开始时的派发都跑完，此后点数不再被覆盖）。"""
    for _ in range(1_000):
        if engine.pending is not None or engine.finished:
            return engine
        engine._step()
    raise AssertionError("步数上限内没有到达第一问")


def _drive(engine, players, stop) -> Engine:
    for _ in range(5_000):
        if stop(engine):
            return engine
        if engine.pending is None:
            engine._step()
            if engine.finished:
                return engine
            continue
        query = engine.pending
        engine.submit(players[query.actor].respond(query))
    raise AssertionError("步数上限内没有到达停止条件")


def _drive_to_play_phase(engine, player) -> None:
    """推进到第一个出牌阶段询问（不关心结局）。"""
    _drive(
        engine,
        [_MouScripted(player.respond), _MouScripted(player.respond)],
        lambda e: e.pending is not None and e.pending.kind == QueryKind.PLAY_PHASE,
    )


def _mou_state_seats(*, foe_hand=(), target_seat: int = 2):
    """4 人局：座位 ``target_seat`` 手里有 ``foe_hand``（它与座位 0 的距离 = 2）。"""
    specs = [SeatSpec(hero=MOU_JIANGWEI, identity=Identity.LORD)] + [
        SeatSpec(hand=foe_hand if index + 1 == target_seat else ()) for index in range(3)
    ]
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=deck_excluding(PACK, *foe_hand),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=7)
    _prime(engine)
    engine.state.player(0).charge_points = 4
    return engine


def _discard_all(inner):
    """弃牌阶段：把自己该弃的牌全弃掉（取数量最大的那条候选）。"""

    def handler(query):
        if query.kind == QueryKind.DISCARD:
            picks = [
                action for action in query.legal_actions if isinstance(action, SelectCards)
            ]
            if picks:
                return max(picks, key=lambda action: len(action.cards))
            return query.legal_actions[0]
        return inner(query)

    return handler


def _answer_beifa(inner):
    """答【志继】的座位多选：选自己（至少 1 名）。"""

    def handler(query):
        if query.kind == QueryKind.SELECT_OPTIONS and "zhiji" in str(
            getattr(query, "skill_id", "")
        ):
            for action in query.legal_actions:
                if isinstance(action, SelectOptions) and tuple(action.choices) == ("seat:0",):
                    return action
        return inner(query)

    return handler


def test_mou_taoxin_asks_each_seat_only_once_and_settles_a_single_branch():
    """**回归（用户 2026-12-08 实机报障）**：一个座位只结算一次、只走一个出口。

    旧实现把"逐座位游标"写在动作**之后** ⇒ `start_use` 压的子帧出栈重入时，同一座位被再问
    一遍（缓存答案原样返回），于是【杀】能一直打、打完还能再交牌。判据：目标手里两张【杀】
    只少一张、姜维只挨 1 点、也没收到"交给你一张牌"。
    """
    first, second = cards_of_type(PACK, "slash")[:2]
    engine = _mou_state(foe_hand=(first, second), charge=4)
    player = _MouPlayer(seats=(1,), use_slash=True)
    _drive(
        engine,
        [_MouScripted(player.respond), _MouScripted(player.respond)],
        lambda e: e.state.player(0).hp < 4,
    )
    # 再推进几步，确认没有第二次结算。
    for _ in range(40):
        if engine.pending is None:
            engine._step()
        else:
            engine.submit(_MouScripted(player.respond).respond(engine.pending))

    hand = engine.state.player(1).hand
    assert first not in hand and second in hand, "只交出一张【杀】（另一张还在手里）"
    assert engine.state.player(0).hp == 3, "只挨 1 点（没有第二张【杀】）"


# ---------------------------------------------------------------------------
# 谋攻篇-能包·谋张辽（mou-gong-neng-zhangliao-guanyu 票 01）：【突袭】【登锋】
#
# 用户 2026-12-08 签字口径（票 01 §0）：全模式两次 / 「其」= 该其他角色 / 牌堆无【杀】算
# 可执行 / 无装备删项且背水一并消失 / 阵亡语音接真名回退。
# ---------------------------------------------------------------------------

ZHANGLIAO = "mou_zhangliao"
MOU_TUXI = "hero.mou_zhangliao.tuxi"
MOU_DENGFENG = "hero.mou_zhangliao.dengfeng"

_ZL_USED: set[int] = set()


def _zl_card(type_id: str) -> int:
    """本文件里**每次调用都不同**的一张牌（避免同一张牌被两个座位各拿一份）。"""
    for card_id in cards_of_type(PACK, type_id):
        if card_id not in _ZL_USED:
            _ZL_USED.add(card_id)
            return card_id
    raise AssertionError(f"牌堆里没有多余的 {type_id}")


def _zl_spare(*used: int) -> int:
    """一张不出现在任何断言里的填充牌（保证"旧手牌"与"本次获得的牌"可区分）。"""
    for card_id in range(len(PACK.deck.cards)):
        if card_id not in _ZL_USED and card_id not in used:
            _ZL_USED.add(card_id)
            return card_id
    raise AssertionError("没有可用的填充牌")


def _zl_state(
    *,
    hand: tuple[int, ...],
    foes: tuple[tuple[int, ...], ...],
    deck: tuple[int, ...] = (),
    turn_seat: int = 0,
):
    """座位 0 = 谋张辽，其余座位按 ``foes`` 的手牌排序（默认无身份局）。"""
    excluded = {*hand, *(card for foe in foes for card in foe), *deck}
    seats = [SeatSpec(hero=ZHANGLIAO, hp=4, hp_max=4, hand=hand)]
    seats += [SeatSpec(hp=4, hp_max=4, hand=foe) for foe in foes]
    return build_state(
        pack=PACK,
        seats=seats,
        deck=tuple(
            card_id
            for card_id in range(len(PACK.deck.cards))
            if card_id not in excluded
        ),
        turn_seat=turn_seat,
        rule_config=RuleConfig(player_count=len(seats)),
    )


def _zl_seat_set(query, seats: tuple[int, ...]):
    choices = tuple(f"seat:{seat}" for seat in seats)
    assert set(choices) <= set(query.options), "服务端没下发这些座位"
    return SelectOptions(choices=choices, answers_seq=query.seq)


def test_mou_tuxi_discards_only_the_cards_gained_this_time_and_takes_a_hidden_hand_card() -> None:
    """【突袭】主链：摸牌阶段获得两张 → 只铺本次获得的牌 → 弃 1 张 → 取对手一张**暗**手牌。

    钉三件事：① 选牌面**不含旧手牌**（C2 / C4 的补集收窄）；② 弃的那张进弃牌堆；
    ③ 对手**少一张**、我**多一张**（暗牌，玩家不挑具体那张）。
    """
    old = _zl_spare()
    foe_hand = (_zl_card("slash"), _zl_card("dodge"))
    state = _zl_state(hand=(old,), foes=(foe_hand,))
    drawn = tuple(state.deck[:2])  # 摸牌阶段摸牌堆顶两张
    engine = Engine.from_state(state, seed=5)

    card_faces: list[tuple[int, ...]] = []
    activations: list = []
    seat_asks: list = []

    def user(query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == MOU_DENGFENG:
            return _find(query, lambda a: isinstance(a, Pass))
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == MOU_TUXI:
            activations.append(query)
            return _find(
                query, lambda a: isinstance(a, ActivateSkill) and a.skill_id == MOU_TUXI
            )
        if query.kind == QueryKind.SELECT_CARDS:
            card_faces.append(
                tuple(slot.card.card_id for slot in query.slots if slot.card is not None)
            )
            index = next(
                i
                for i, slot in enumerate(query.slots)
                if slot.card is not None and slot.card.card_id == drawn[0]
            )
            return _find(
                query,
                lambda a: isinstance(a, SelectCards) and a.picks == (index,),
            )
        if query.kind == QueryKind.SELECT_OPTIONS and str(
            getattr(query, "skill_id", "")
        ).startswith("mou_tuxi:seat"):
            seat_asks.append(query)
            return _zl_seat_set(query, (1,))
        return None

    run_turns(engine, [Scripted(user), Scripted()], turns=1)

    assert activations, "自己回合里获得牌 ⇒ 问一次是否发动"
    assert card_faces == [drawn], "选牌面只铺本次获得的那两张（旧手牌一张都不在）"
    assert seat_asks and seat_asks[0].min_selected == 1 and seat_asks[0].max_selected == 1, (
        "弃 1 张 ⇒ X = 1（至多 1 名）"
    )
    assert drawn[0] in engine.state.discard, "被选中的那张进了弃牌堆"
    assert drawn[1] in engine.state.player(0).hand, "没选中的那张还在手里"
    stolen = [c for c in engine.state.player(0).hand if c not in (old, *drawn)]
    assert len(stolen) == 1, "我从对手手里拿到一张（暗牌）"
    assert stolen[0] in foe_hand, "拿到的必须是对方手里的牌"
    assert [c for c in foe_hand if c in engine.state.player(0).hand] == stolen


def test_mou_tuxi_never_offers_the_whole_hand() -> None:
    """「其中」= 本批：摸两张时选牌面的槽位**恰好**是这两张（不是全手牌）。"""
    old = (_zl_spare(), _zl_spare())
    state = _zl_state(hand=old, foes=((_zl_card("slash"),),))
    drawn = tuple(state.deck[:2])
    engine = Engine.from_state(state, seed=6)
    faces: list[tuple[int, ...]] = []

    def user(query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == MOU_DENGFENG:
            return _find(query, lambda a: isinstance(a, Pass))
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == MOU_TUXI:
            return _find(query, lambda a: isinstance(a, ActivateSkill))
        if query.kind == QueryKind.SELECT_CARDS:
            faces.append(
                tuple(slot.card.card_id for slot in query.slots if slot.card is not None)
            )
            return _find(
                query, lambda a: isinstance(a, SelectCards) and len(a.picks) == 2
            )
        if query.kind == QueryKind.SELECT_OPTIONS and str(
            getattr(query, "skill_id", "")
        ).startswith("mou_tuxi:seat"):
            return _zl_seat_set(query, (1,))
        return None

    run_turns(engine, [Scripted(user), Scripted()], turns=1)
    assert faces == [drawn], "面 = 两张摸到的牌，旧手牌不在面里"
    assert faces and set(faces[0]) != set(engine.state.player(0).hand), "面不是全手牌"


def test_mou_tuxi_reads_the_cards_gained_anywhere_in_the_operation() -> None:
    """票 04b：「其中」= **这条操作里真正进我手牌的那批**，不是首条移动的 ``cards``。

    构造（引擎的 ``begin_operation`` / ``end_operation``）：一条操作两条移动——先把旧手牌
    置入自己的装备区（不是获得），再从对手手里获得一张。旧读法把首条那批当"本次获得"，
    补集收窄因此排除错牌 ⇒ 选牌面一张都给不出来。
    """
    old = cards_of_type(PACK, "chitu")[0]
    gained = cards_of_type(PACK, "dodge")[0]
    foe_spare = cards_of_type(PACK, "slash")[0]
    state = _zl_state(hand=(old,), foes=((gained, foe_spare),))
    engine = Engine.from_state(state, seed=8)
    faces: list[tuple[int, ...]] = []

    def answer(query):
        kind = query.kind
        if kind == QueryKind.SKILL_ACTIVATION and query.skill_id == MOU_TUXI:
            return _find(
                query,
                lambda action: isinstance(action, ActivateSkill)
                and action.skill_id == MOU_TUXI,
            )
        if kind == QueryKind.SELECT_CARDS:
            faces.append(
                tuple(slot.card.card_id for slot in query.slots if slot.card is not None)
            )
            return _find(
                query,
                lambda action: isinstance(action, SelectCards) and len(action.picks) == 1,
            )
        if kind == QueryKind.SELECT_OPTIONS and str(
            getattr(query, "skill_id", "")
        ).startswith("mou_tuxi:seat"):
            return _zl_seat_set(query, (1,))
        raise AssertionError(
            f"意外的询问：{kind} {getattr(query, 'skill_id', '')}"
        )

    engine.begin_operation(None, 0)
    engine.move_in_frame(
        None,
        state.refs((old,)),
        to_zone=ZoneRef(Zone.EQUIP, 0),
        reason=MoveReason.PUT,
        owner=0,
        actor=0,
    )
    engine.move_in_frame(
        None,
        state.refs((gained,)),
        to_zone=ZoneRef(Zone.HAND, 0),
        reason=MoveReason.PUT,
        owner=0,
        actor=0,
    )
    assert engine.end_operation() == "stay", "「是否发动」把这条操作的派发挂起"
    _drive_pending(engine, answer)

    assert faces == [(gained,)], "选牌面只铺**真正获得的那张**（首条那批不是获得）"
    assert gained in engine.state.discard, "选中那张进了弃牌堆"
    assert old in engine.state.player(0).equip, "旧手牌进了装备区（不是获得）"
    assert foe_spare in engine.state.player(0).hand, "从对手手里拿到一张（暗牌）"
    assert not engine.state.player(1).hand


def test_mou_tuxi_stops_after_two_activations_in_my_turn() -> None:
    """「你的回合内限两次」：前两次发动之后再有获得牌，连"是否发动"都不问。

    两次分别来自【登锋】选项 2（牌堆取【杀】）与摸牌阶段（摸两张）；随后的两张
    【无中生有】再获得两次牌也不问。
    """
    ex1 = _zl_card("ex_nihilo")
    ex2 = _zl_card("ex_nihilo")
    state = _zl_state(
        hand=(ex1, ex2),
        foes=((_zl_card("dodge"), _zl_card("peach"), _zl_card("nullify")),),
    )
    engine = Engine.from_state(state, seed=7)

    accepted = {"n": 0}
    asks = {"n": 0}

    def user(query):
        if str(getattr(query, "skill_id", "")) == MOU_TUXI:
            asks["n"] += 1
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == MOU_DENGFENG:
            return _find(query, lambda a: isinstance(a, ActivateSkill))
        if query.kind == QueryKind.SELECT_OPTION and str(
            getattr(query, "skill_id", "")
        ) == "dengfeng:seat":
            return _find(
                query, lambda a: isinstance(a, SelectOption) and a.choice == "seat:1"
            )
        if query.kind == QueryKind.SELECT_OPTION and str(
            getattr(query, "skill_id", "")
        ) == "dengfeng:option":
            return _find(
                query,
                lambda a: isinstance(a, SelectOption) and a.choice == "dengfeng:2",
            )
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == MOU_TUXI:
            if accepted["n"] >= 2:
                return _find(query, lambda a: isinstance(a, Pass))
            return _find(query, lambda a: isinstance(a, ActivateSkill))
        if query.kind == QueryKind.SELECT_CARDS:
            return _find(query, lambda a: isinstance(a, SelectCards) and len(a.picks) == 1)
        if query.kind == QueryKind.SELECT_OPTIONS and str(
            getattr(query, "skill_id", "")
        ).startswith("mou_tuxi:seat"):
            accepted["n"] += 1
            return _zl_seat_set(query, (1,))
        if query.kind == QueryKind.PLAY_PHASE:
            return _find(
                query,
                lambda a: isinstance(a, UseCard) and a.card.card_id in (ex1, ex2),
            ) or _find(query, lambda a: isinstance(a, EndPhase))
        return None

    run_turns(engine, [Scripted(user), Scripted()], turns=1)
    assert accepted["n"] == 2, "本回合只发动了两次"
    assert asks["n"] == 2, f"两次之后连问都不问（实得 {asks['n']} 次询问）"


def test_zhengsu_reward_draw_does_not_rewrite_mingzhi_or_replay_the_tuxi_discard() -> None:
    """整肃【鸣止】的结算期边界（bug-batch-2026q6 票 08，复现 = 奖励摸牌触发【突袭】）。

    正常弃 2 张异花色（成功）→ 弃牌阶段结束发奖励、摸 2 张 → 【突袭】把刚摸到的 2 张
    置入弃牌堆。这 2 张**发生在弃牌阶段结束之后**，不得改写已判定的鸣止任务；同时
    奖励摸牌的重入不能让同一次摸牌 / 同一批 held 牌再跑一遍（旧实现会出现第二次摸牌、
    ``discard→discard`` 搬牌、重复的座位询问，并把 payload 变成 4/3、6/3）。
    """
    spade = next(
        card_id
        for card_id, card in enumerate(PACK.deck.cards)
        if card.suit is Suit.SPADE
    )
    heart = next(
        card_id
        for card_id, card in enumerate(PACK.deck.cards)
        if card.suit is Suit.HEART and card_id != spade
    )
    club = next(
        card_id
        for card_id, card in enumerate(PACK.deck.cards)
        if card.suit is Suit.CLUB and card_id not in (spade, heart)
    )
    extra_spade = next(
        card_id
        for card_id, card in enumerate(PACK.deck.cards)
        if card.suit is Suit.SPADE and card_id not in (spade, heart, club)
    )
    used = {spade, heart, club, extra_spade}
    spares = tuple(
        card_id
        for card_id in range(len(PACK.deck.cards))
        if card_id not in used
    )[:6]
    draw1, draw2, filler0, filler1, foe0, foe1 = spares
    hand = (spade, heart, filler0, filler1)
    foe_hand = (foe0, foe1)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=ZHANGLIAO, hp=4, hp_max=4, hand=hand),
            SeatSpec(hp=4, hp_max=4, hand=foe_hand),
        ],
        # 摸牌阶段摸 draw1 / draw2；整肃奖励摸 club / extra_spade（4 张时共 3 种花色）。
        deck=_deck(draw1, draw2, club, extra_spade, exclude=(*hand, *foe_hand)),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    state.player(0).markers = (
        new_marker(
            ZhengsuKind.MINGZHI.value,
            source_seat=0,
            source_skill_id=ZHENGJUN,
        ),
    )
    engine = Engine.from_state(state, seed=5)

    reward_asks: list[Any] = []
    tuxi_seat_asks: list[Any] = []
    tuxi_card_asks: list[Any] = []
    snapshots: list[tuple[int | None, bool | None, bool | None]] = []
    discard_answered = False

    def _marker_snapshot() -> tuple[int | None, bool | None, bool | None]:
        markers = zhengsu_markers(engine.state.player(0))
        marker = markers[0] if markers else None
        return (
            marker.payload if marker else None,
            succeeded(marker) if marker else None,
            impossible(marker) if marker else None,
        )

    def user(query):
        nonlocal discard_answered
        if query.kind == QueryKind.DISCARD:
            discard_answered = True
            return _find(
                query,
                lambda a: isinstance(a, DiscardCards)
                and {card.card_id for card in a.cards} == {spade, heart},
            )
        if query.kind == QueryKind.PLAY_PHASE:
            return _find(query, lambda a: isinstance(a, EndPhase))
        if query.kind == QueryKind.SKILL_ACTIVATION:
            if query.skill_id == MOU_TUXI and discard_answered:
                return _find(
                    query,
                    lambda a: isinstance(a, ActivateSkill) and a.skill_id == MOU_TUXI,
                )
            return _find(query, lambda a: isinstance(a, Pass))
        if query.kind == QueryKind.SELECT_CARDS:
            tuxi_card_asks.append(query)
            picks = tuple(
                index for index, slot in enumerate(query.slots) if slot.card is not None
            )
            return _find(
                query,
                lambda a: isinstance(a, SelectCards) and tuple(a.picks) == picks,
            )
        if query.kind == QueryKind.SELECT_OPTIONS:
            if str(getattr(query, "skill_id", "")).startswith("mou_tuxi:seat"):
                tuxi_seat_asks.append(query)
                snapshots.append(_marker_snapshot())
                return _zl_seat_set(query, (1,))
        if query.kind == QueryKind.SELECT_OPTION:
            label = str(getattr(query, "skill_id", ""))
            if label == "zhengjun:reward":
                reward_asks.append(query)
                snapshots.append(_marker_snapshot())
                return _find(
                    query,
                    lambda a: isinstance(a, SelectOption)
                    and a.choice == "zhengjun:draw_two",
                )
            if label == "zhengjun:give":
                return _find(query, lambda a: isinstance(a, Pass))
        return None

    run_turns(engine, [Scripted(user), Scripted()], turns=1)

    assert discard_answered, "普通弃牌阶段真的发生了"
    assert len(reward_asks) == 1, f"整肃奖励只问一次：{len(reward_asks)}"
    assert len(tuxi_card_asks) == 1, "奖励摸牌触发的【突袭】只铺一次选牌面"
    assert len(tuxi_seat_asks) == 1, f"【突袭】的座位询问不能被重入重问：{len(tuxi_seat_asks)}"
    assert snapshots[0][1] is True and snapshots[0][2] is False, (
        "判定时鸣止是成功且仍可能"
    )
    assert snapshots == [snapshots[0], snapshots[0]], (
        f"结算期的额外弃置不得改写已判定的任务 / payload：{snapshots}"
    )

    moves = [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "card_move"
    ]
    reward_cards = {club, extra_spade}
    reward_moves = [
        record
        for record in moves
        if {card.card_id for card in record.cards} & reward_cards
    ]
    assert [
        (record.from_zone.zone, record.to_zone.zone, record.reason)
        for record in reward_moves
    ] == [
        (Zone.DECK, Zone.HAND, MoveReason.DRAW),
        (Zone.HAND, Zone.DISCARD, MoveReason.DISCARD),
    ], "奖励牌只搬一次（牌堆→手→弃牌堆）；不得出现 discard→discard 的重复搬牌"
    draws = [
        record
        for record in moves
        if record.reason is MoveReason.DRAW and record.to_zone.seat == 0
    ]
    assert len(draws) == 2, (
        "摸牌阶段 1 次 + 整肃奖励 1 次；奖励摸牌不得被承载帧重入再摸一遍："
        f"{[[card.card_id for card in record.cards] for record in draws]}"
    )


def _zl_deng_answers(*, option: str, seat: int = 1):
    """【登锋】三个逐步询问的应答：选人 → 选一项 →（选项 1 才有的）选牌。"""

    def handler(query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == MOU_DENGFENG:
            return _find(query, lambda a: isinstance(a, ActivateSkill))
        if query.kind == QueryKind.SELECT_OPTION and str(
            getattr(query, "skill_id", "")
        ) == "dengfeng:seat":
            return _find(
                query,
                lambda a: isinstance(a, SelectOption) and a.choice == f"seat:{seat}",
            )
        if query.kind == QueryKind.SELECT_OPTION and str(
            getattr(query, "skill_id", "")
        ) == "dengfeng:option":
            return _find(
                query, lambda a: isinstance(a, SelectOption) and a.choice == option
            )
        if query.kind == QueryKind.SELECT_CARDS:
            return _find(
                query, lambda a: isinstance(a, SelectCards) and len(a.picks) == 2
            )
        return None

    return handler


def test_mou_dengfeng_option_two_takes_a_slash_from_the_deck() -> None:
    """选项 2「你从牌堆中获得一张【杀】」：牌堆里真有【杀】⇒ 手牌里多一张【杀】族。"""
    spare = _zl_spare()
    state = _zl_state(hand=(spare,), foes=((_zl_card("dodge"),),))
    engine = Engine.from_state(state, seed=11)

    def user(query):
        action = _zl_deng_answers(option="dengfeng:2")(query)
        if action is not None:
            return action
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == MOU_TUXI:
            return _find(query, lambda a: isinstance(a, Pass))
        return None

    run_turns(engine, [Scripted(user), Scripted()], turns=1)
    hand = engine.state.player(0).hand
    slashes = {card_id for card_id in cards_of_type(PACK, "slash")}
    assert spare in hand
    assert any(card_id in slashes for card_id in hand), "选项 2 从牌堆里拿了一张【杀】"


def test_mou_dengfeng_option_one_lets_the_target_gain_its_own_equipment() -> None:
    """选项 1「令**其**获得之」= 卸装：装备牌进**目标自己的**手牌（用户 2026-12-08 裁）。"""
    armor = _zl_card("eight_diagrams")
    state = _zl_state(hand=(_zl_spare(),), foes=((_zl_card("dodge"),),))
    # 把那张装备塞进座 1 的装备区。
    state.player(1).equip.append(armor)
    state.deck.remove(armor)
    state.player(1).hand = [c for c in state.player(1).hand if c != armor]
    engine = Engine.from_state(state, seed=12)
    before = tuple(state.player(1).hand)

    def user(query):
        action = _zl_deng_answers(option="dengfeng:1")(query)
        if action is not None:
            return action
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == MOU_TUXI:
            return _find(query, lambda a: isinstance(a, Pass))
        return None

    run_turns(engine, [Scripted(user), Scripted()], turns=1)
    # 座 1 之后的回合会摸牌，故只断言"那张装备在它手里、且不在装备区"。
    assert armor not in engine.state.player(1).equip, "装备被卸下"
    assert armor in engine.state.player(1).hand, "那张牌进了**其**手牌（不是我的）"
    assert armor not in engine.state.player(0).hand, "不是我获得"
    assert before and before[0] in engine.state.player(1).hand


def test_mou_dengfeng_option_one_may_take_both_equipment_cards() -> None:
    """「至多**两**张」：目标装备区有两张时，一步里可以选两张（2026-12-08 窗口报障的引擎侧）。"""
    first = _zl_card("axe")
    second = _zl_card("crossbow")
    state = _zl_state(hand=(_zl_spare(),), foes=((_zl_card("dodge"),),))
    state.player(1).equip.extend((first, second))
    for card_id in (first, second):
        if card_id in state.deck:
            state.deck.remove(card_id)
    engine = Engine.from_state(state, seed=17)
    faces: list[tuple[int, ...]] = []

    def user(query):
        if query.kind == QueryKind.SELECT_CARDS:
            faces.append(
                tuple(slot.card.card_id for slot in query.slots if slot.card is not None)
            )
            return _find(
                query, lambda a: isinstance(a, SelectCards) and len(a.picks) == 2
            )
        return _zl_deng_answers(option="dengfeng:1")(query)

    run_turns(engine, [Scripted(user), Scripted()], turns=1)
    assert faces and set(faces[0]) == {first, second}, "面里两张装备都在"
    hand = engine.state.player(1).hand
    assert first in hand and second in hand, "两张都进其手牌"
    assert not engine.state.player(1).equip, "装备区被清空"


def test_mou_dengfeng_hides_option_one_and_beishui_without_equipment() -> None:
    """目标装备区为空 ⇒ **删掉**选项 1，且「背水」一并消失（用户 2026-12-08 裁）。"""
    state = _zl_state(hand=(_zl_spare(),), foes=((_zl_card("dodge"),),))
    engine = Engine.from_state(state, seed=13)
    options: list[tuple[str, ...]] = []

    def user(query):
        if query.kind == QueryKind.SELECT_OPTION and str(
            getattr(query, "skill_id", "")
        ) == "dengfeng:option":
            options.append(tuple(query.options))
            return _find(
                query,
                lambda a: isinstance(a, SelectOption) and a.choice == "dengfeng:2",
            )
        return _zl_deng_answers(option="dengfeng:2")(query)

    run_turns(engine, [Scripted(user), Scripted()], turns=1)
    assert options == [("dengfeng:2",)], f"只剩选项 2、没有背水（实得 {options}）"


def test_mou_dengfeng_beishui_pays_one_hp_and_runs_both_options() -> None:
    """「背水」= 先失去 1 点体力，再执行选项 1 与选项 2（两项都落地）。"""
    armor = _zl_card("eight_diagrams")
    state = _zl_state(hand=(_zl_spare(),), foes=((_zl_card("dodge"),),))
    state.player(1).equip.append(armor)
    state.deck.remove(armor)
    engine = Engine.from_state(state, seed=14)

    def user(query):
        action = _zl_deng_answers(option="dengfeng:beishui")(query)
        if action is not None:
            return action
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == MOU_TUXI:
            return _find(query, lambda a: isinstance(a, Pass))
        return None

    run_turns(engine, [Scripted(user), Scripted()], turns=1)
    assert engine.state.player(0).hp == 3, "背水的代价：失去 1 点体力"
    assert armor not in engine.state.player(1).equip and armor in engine.state.player(1).hand, (
        "选项 1 照常结算"
    )
    slashes = {card_id for card_id in cards_of_type(PACK, "slash")}
    assert any(card_id in slashes for card_id in engine.state.player(0).hand), (
        "选项 2 照常结算"
    )

    # **结算序**（用户 2026-12-08 窗口口径）：背水的体力先落地，两项可见效果后落地。
    # 判据读记录流：`hp_change`（我失去 1 点）必须排在"装备 → 其手牌"那条 `card_move` 之前。
    hp_seqs = [
        record.seq
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "hp_change"
        and record.seat == 0
    ]
    strip_seqs = [
        record.seq
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.to_zone == ZoneRef(Zone.HAND, 1)
        and any(card.card_id == armor for card in record.cards)
    ]
    assert hp_seqs, "背水必须真的扣体力"
    assert strip_seqs, "选项 1 的搬牌要有记录"
    assert hp_seqs[0] < strip_seqs[0], (
        f"背水的体力必须先于选项效果落地（hp={hp_seqs} strip={strip_seqs}）"
    )


def test_mou_dengfeng_option_two_does_nothing_when_the_deck_has_no_slash() -> None:
    """牌堆里没有【杀】⇒ 选项 2 仍可执行（算"可执行"），该次不发生：不洗牌、不判平局。"""
    spare = _zl_spare()
    no_slash = tuple(cards_of_type(PACK, "slash"))
    state = _zl_state(hand=(spare,), foes=((_zl_card("dodge"),),), deck=no_slash)
    engine = Engine.from_state(state, seed=15)
    hand_size = len(state.player(0).hand)

    def user(query):
        action = _zl_deng_answers(option="dengfeng:2")(query)
        if action is not None:
            return action
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == MOU_TUXI:
            return _find(query, lambda a: isinstance(a, Pass))
        return None

    run_turns(engine, [Scripted(user), Scripted()], turns=1)
    assert not engine.finished, "取不到【杀】不判平局"
    assert engine.state.player(0).hand.count(spare) == 1
    slashes = {card_id for card_id in cards_of_type(PACK, "slash")}
    assert not [c for c in engine.state.player(0).hand if c in slashes], "一张【杀】都没拿到"


def test_mou_dengfeng_is_not_asked_outside_my_prepare_phase() -> None:
    """准备阶段是**每个座位**都派发的时机：别人当回合角色时，张辽不问【登锋】。"""
    state = _zl_state(hand=(_zl_spare(),), foes=((_zl_card("dodge"),),), turn_seat=1)
    state.rule_config = RuleConfig(player_count=2, first_seat=1)
    engine = Engine.from_state(state, seed=16)
    asked: list = []

    def user(query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == MOU_DENGFENG:
            asked.append(query)
        return None

    run_turns(engine, [Scripted(user), Scripted()], turns=1)
    assert not asked, "别人的准备阶段不问我的【登锋】"


# ---------------------------------------------------------------------------
# 谋攻篇-能包·谋关羽（mou-gong-neng-zhangliao-guanyu 票 04）：【武圣】【义绝】
#
# 用户 2026-12-08 签的口径：① 素材文本、不做模式分支（武圣① 三种产物 / 武圣② 任何模式
# 摸两张 / 义绝整局每名角色一次）；② 武圣② 的选定角色与用杀数住 `Player` 字段；③「取消之」
# = 目标级无效（A 层、其它目标不受影响）；④「会令其进濒死」按最终伤害值；⑤无主公不排除。
# ---------------------------------------------------------------------------

GUANYU = "mou_guanyu"
MOU_WUSHENG = "hero.mou_guanyu.wusheng"
MOU_YIJUE = "hero.mou_guanyu.yijue"

_WUSHENG_PRODUCTS = {"slash", "fire_slash", "thunder_slash"}


def _gy_state(
    *,
    hand: tuple[int, ...],
    foes: tuple[tuple[int, ...], ...],
    deck: tuple[int, ...] = (),
    turn_seat: int = 0,
    foe_hp: int = 4,
):
    """座位 0 = 谋关羽（其余座位按 ``foes`` 的手牌排序；默认无身份局）。"""
    excluded = {*hand, *(card for foe in foes for card in foe), *deck}
    seats = [SeatSpec(hero=GUANYU, hp=4, hp_max=4, hand=hand)]
    seats += [
        SeatSpec(hp=foe_hp, hp_max=4, hand=foe) for foe in foes
    ]
    return build_state(
        pack=PACK,
        seats=seats,
        deck=tuple(
            card_id
            for card_id in range(len(PACK.deck.cards))
            if card_id not in excluded
        ),
        turn_seat=turn_seat,
        rule_config=RuleConfig(player_count=len(seats)),
    )


def test_mou_wusheng_offers_three_products_and_uses_the_chosen_one() -> None:
    """【武圣】①：任意手牌 → 普通 / 火 / 雷三选一（产物步），按选的产物结算。"""
    peach = _zl_card("peach")
    state = _gy_state(hand=(peach,), foes=((_zl_card("dodge"),),))
    engine = Engine.from_state(state, seed=31)
    steps_seen: list[list[str]] = []
    products_seen: list[tuple[str, ...]] = []
    submitted: list = []

    def user(query):
        if query.kind != QueryKind.PLAY_PHASE:
            return None
        if submitted:
            return _find(query, lambda a: isinstance(a, EndPhase))
        steps = (query.transform_preactivations or {}).get(MOU_WUSHENG)
        if not steps:
            return None
        steps_seen.append([str(step.name) for step in steps])
        product_step = next((step for step in steps if step.name == "product"), None)
        assert product_step is not None, "多产物转化必须下发产物步"
        products_seen.append(tuple(product_step.pool[0].options))
        action = ActivateSkill(
            skill_id=MOU_WUSHENG,
            picks=(peach,),
            choices=("fire_slash", "seat:1"),
            answers_seq=query.seq,
        )
        submitted.append(action)
        return action

    run_turns(engine, [Scripted(user), Scripted()], turns=1)
    assert steps_seen == [["card", "product", "seat"]]
    assert set(products_seen[0]) == _WUSHENG_PRODUCTS, f"三种产物（实得 {products_seen}）"
    used = [
        record.action
        for record in engine.records
        if record.kind == "action"
        and isinstance(record.action, UseCard)
        and record.action.card.is_virtual
        and record.action.card.virtual_sources
    ]
    assert used, "至少有一次转化使用"
    assert used[0].card.type == "fire_slash", f"选火【杀】就按火【杀】结算（实得 {used[0].card.type}）"
    assert used[0].targets == (1,)


def test_mou_wusheng_second_part_draws_two_and_locks_after_three_slashes() -> None:
    """【武圣】②：指定选定角色为【杀】目标后摸两张；三张之后它不再是【杀】的合法目标。"""
    first, second, third = (_zl_card("slash") for _ in range(3))
    state = _gy_state(hand=(first, second, third), foes=((_zl_card("dodge"),),))
    engine = Engine.from_state(state, seed=32)

    def user(query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == MOU_WUSHENG:
            return _find(query, lambda a: isinstance(a, ActivateSkill))
        if query.kind == QueryKind.SELECT_OPTION and str(
            getattr(query, "skill_id", "")
        ) == "wusheng:seat":
            return _find(
                query, lambda a: isinstance(a, SelectOption) and a.choice == "seat:1"
            )
        if query.kind == QueryKind.PLAY_PHASE:
            slash = _find(
                query,
                lambda a: isinstance(a, UseCard)
                and a.card.type == "slash"
                and a.targets == (1,),
            )
            return slash or _find(query, lambda a: isinstance(a, EndPhase))
        return None

    # 跑到"第三张【杀】结算完"就停（出牌阶段一结束字段就会被清，那是设计）。
    run_until(
        engine,
        [Scripted(user), Scripted()],
        lambda e: e.state.player(0).mou_wusheng_slash_count >= 3,
    )
    player = engine.state.player(0)
    assert player.mou_wusheng_target == 1, "② 的选定角色落在座位字段里"
    assert player.mou_wusheng_slash_count == 3, "三张【杀】都记到"
    # 三张之后：赛场上唯一对手不再是【杀】的合法目标（第三张之前每张都还要能点）。
    slash_card = next(
        card for card in engine.state.cards if card.type == "slash"
    )
    from sgs.effects.actions import check_targets

    assert check_targets(engine.state, 0, slash_card) == (), (
        "三张之后【杀】的合法目标集合为空（只收窄、不加回）"
    )
    # 摸两张：三次指定、每次摸两张 ⇒ 手牌里除了三张【杀】还多出六张。
    assert len(player.hand) >= 6


def test_mou_yijue_prevents_the_lethal_damage_once_per_character() -> None:
    """【义绝】：把目标打进濒死的伤害被防止（目标不掉血），且同一角色整局只一次。"""
    slash = _zl_card("slash")
    # 目标手里放【桃】（不能当【闪】响应）⇒ 这一刀真的会命中。
    state = _gy_state(hand=(slash,), foes=((_zl_card("peach"),),), foe_hp=1)
    engine = Engine.from_state(state, seed=33)

    def user(query):
        if query.kind == QueryKind.PLAY_PHASE:
            return _find(
                query,
                lambda a: isinstance(a, UseCard)
                and a.card.type == "slash"
                and a.targets == (1,),
            ) or _find(query, lambda a: isinstance(a, EndPhase))
        return None

    run_turns(engine, [Scripted(user), Scripted()], turns=1)
    # 座 1 之后会摸牌 / 自己的回合，故只钉"没被打死、义绝已记过"。
    assert engine.state.player(1).alive, "致命伤害被防止（目标没进濒死 / 没死）"
    from sgs.skills.hero_mou_gong_neng import _yijue_used

    assert _yijue_used(engine.state, 0, 1), "该角色整局已触发过义绝"


def test_mou_yijue_cancels_this_turns_later_cards_against_that_seat() -> None:
    """【义绝】②：本回合之内的牌指定被取消的座位 ⇒ **对该目标**无效（整段结算跳过）。

    用户 2026-12-08 签的 Q6-A：「取消指定其为目标。其它目标不影响」⇒ 牌照常使用、
    目标照常被指定，只是轮到它结算时终止——所以那张【决斗】既不问【杀】也不掉体力。
    """
    slash = _zl_card("slash")
    duel = _zl_card("duel")
    peach = _zl_card("peach")
    state = _gy_state(hand=(slash, duel), foes=((peach,),), foe_hp=1)
    engine = Engine.from_state(state, seed=34)
    played: list[int] = []

    def user(query):
        if query.kind == QueryKind.PLAY_PHASE:
            for card_id, card_type in ((slash, "slash"), (duel, "duel")):
                if card_id in played:
                    continue
                action = _find(
                    query,
                    lambda a: isinstance(a, UseCard)
                    and a.card.card_id == card_id
                    and a.card.type == card_type
                    and a.targets == (1,),
                )
                if action is not None:
                    played.append(card_id)
                    return action
            return _find(query, lambda a: isinstance(a, EndPhase))
        return None

    run_turns(engine, [Scripted(user), Scripted()], turns=1)

    assert played == [slash, duel], f"两张都打出去了（实得 {played}）——取消不挡出牌"
    assert engine.state.player(1).hp == 1, "被取消的目标一点体力都没掉"
    # 两个座位掩码的寿命不同（跑满一轮后正好各露一次）：整局"已触发"位**不清**，
    # 本回合"取消"位在 `TURN_END` 簿记段清掉。
    from sgs.skills.hero_mou_gong_neng import (
        _yijue_cancel_active,
        _yijue_used,
    )

    assert _yijue_used(engine.state, 0, 1), "整局限一次位留到局末"
    assert not _yijue_cancel_active(engine.state, 0, 1), "本回合的取消位在回合末清掉"


def test_mou_yijue_cancel_writes_only_the_cancelled_seats_into_the_frame() -> None:
    """「取消之」是**逐目标**的（Q6-A）：同一次使用的其它目标不跟着无效。

    引擎级行为上面那条钉"被取消的整段跳过"；这条钉写入面——``_yijue_cancel`` 只把
    本回合取消位上的那些座位交给 ``mark_targets_ineffective``（读回面是同一份判据）。
    """
    from types import SimpleNamespace

    from sgs.skills.hero_mou_gong_neng import (
        _yijue_cancel,
        _yijue_mark_cancel,
    )
    from sgs.skills.negation import target_is_ineffective

    peach = _zl_card("peach")
    state = _gy_state(hand=(peach,), foes=((),))
    _yijue_mark_cancel(state, 0, 1)
    frame = SimpleNamespace(
        data={
            "skill_owner": 0,
            "card": state.card(peach),
            "targets": (0, 1),
        }
    )
    _yijue_cancel(SimpleNamespace(state=state), frame)

    assert target_is_ineffective(frame, 1) is True, "取消位上的座位被写入无效目标"
    assert target_is_ineffective(frame, 0) is False, "同一次使用里的其它目标不跟着无效"



def test_mou_wusheng_does_not_draw_when_yijue_cancelled_the_target() -> None:
    """窗口 1 报障的口径（用户 2026-12-08，script-batch-2 票 04 C 复核）：被义绝取消的座位
    **没有**"指定为目标后"这个时点 ⇒ 武圣② 的摸两张不触发（"现在是能摸牌（bug），预期为
    不能摸牌"）。

    2026-12-09 的修订只动**计数**：③ 的"用了几张"挪到 B2「使用时」，被取消的那一刀**照记**
    （见下一条用例）；"摸两张"仍留 B5 并按义绝排除。
    """
    from sgs.skills.hero_mou_gong_neng import _yijue_mark_cancel

    slash = cards_of_type(PACK, "slash")[0]
    spare = cards_of_type(PACK, "dodge")[0]
    peach = cards_of_type(PACK, "peach")[0]

    def run_once(*, cancelled: bool) -> tuple[bool, int, int]:
        state = _gy_state(hand=(slash, spare), foes=((peach,),))
        if cancelled:
            _yijue_mark_cancel(state, 0, 1)
        state.player(0).mou_wusheng_target = 1
        engine = Engine.from_state(state, seed=35)

        def user(query):
            if query.kind == QueryKind.PLAY_PHASE:
                return _find(
                    query,
                    lambda a: isinstance(a, UseCard)
                    and a.card.card_id == slash
                    and a.card.type == "slash"
                    and a.targets == (1,),
                ) or _find(query, lambda a: isinstance(a, EndPhase))
            return None

        # 停在"那张【杀】已经打完"这一刻：出牌阶段一结束字段 / 手牌上限都会介入，
        # 读到的就不是"摸没摸两张"了。
        run_until(
            engine,
            [Scripted(user), Scripted()],
            lambda e: any(
                isinstance(getattr(record, "action", None), UseCard)
                and int(getattr(record.action.card, "card_id", -1)) == slash
                for record in e.records
            ),
        )
        announced = {
            (event.seat, event.skill_id) for event in engine.skill_activations
        }
        return (
            (0, MOU_WUSHENG) in announced,
            len(engine.state.player(0).hand),
            engine.state.player(0).mou_wusheng_slash_count,
        )

    cancelled_announced, cancelled_hand, cancelled_count = run_once(cancelled=True)
    live_announced, live_hand, live_count = run_once(cancelled=False)
    assert cancelled_announced is False, "取消的指定不触发武圣②（连演出都不该有）"
    assert live_announced is True, "没被取消的同一张【杀】照常触发（对照组）"
    # 两次只差"那一次指定触不触发武圣②"：摸两张 ⇒ 手牌数差 2。
    assert live_hand - cancelled_hand == 2, "武圣② 的摸两张不触发（对照组差两张）"
    assert cancelled_count == 1 and live_count == 1, (
        "③ 的计数不受义绝影响：两种情形都记 1 张（用户 2026-12-09）"
    )


def test_mou_wusheng_counts_cancelled_slashes_and_still_locks_after_three() -> None:
    """义绝取消过的三刀照样计入③ ⇒ 第 4 刀点不到该座位（用户 2026-12-09 的计数口径）。

    旧口径把计数留在 B5 并显式排除被取消的座位：义绝之后永远满不了三张 ⇒ 目标一直留在
    ``TARGET_POOL`` 里，可以无限杀。计数挪到 B2「使用时」后这条才成立。
    """
    from sgs.effects.actions import check_targets
    from sgs.skills.hero_mou_gong_neng import _yijue_mark_cancel

    first, second, third = (_zl_card("slash") for _ in range(3))
    state = _gy_state(hand=(first, second, third), foes=((_zl_card("peach"),),))
    _yijue_mark_cancel(state, 0, 1)
    state.player(0).mou_wusheng_target = 1
    engine = Engine.from_state(state, seed=41)

    def user(query):
        if query.kind == QueryKind.PLAY_PHASE:
            return _find(
                query,
                lambda a: isinstance(a, UseCard)
                and a.card.type == "slash"
                and a.targets == (1,),
            ) or _find(query, lambda a: isinstance(a, EndPhase))
        return None

    run_until(
        engine,
        [Scripted(user), Scripted()],
        lambda e: e.state.player(0).mou_wusheng_slash_count >= 3,
    )
    player = engine.state.player(0)
    assert player.mou_wusheng_slash_count == 3, "义绝取消不掉「用了几张」"
    slash_card = next(card for card in engine.state.cards if card.type == "slash")
    assert check_targets(engine.state, 0, slash_card) == (), (
        "三刀之后第 4 刀点不到它（目标被移出我使用【杀】的目标池）"
    )


def test_the_two_timings_of_the_2026_12_09_revision() -> None:
    """声明面：武圣③ 的计数在 B2「使用时」，义绝的「取消之」在 B3「指定目标时」。"""
    from sgs.skills import CATALOG

    wusheng = [hook.timing for hook in CATALOG[MOU_WUSHENG].hooks]
    assert Timing.USE_ON_USE in wusheng, "③ 的计数挂「使用时」"
    assert Timing.USE_AFTER_DESIGNATE_TARGET in wusheng, "② 的摸两张仍在「指定目标后」"
    yijue = [hook.timing for hook in CATALOG[MOU_YIJUE].hooks]
    assert Timing.USE_DESIGNATE_TARGET in yijue, "「取消之」挂「指定目标时」"
    assert Timing.USE_AFTER_DESIGNATE_TARGET not in yijue, "不再挂「指定目标后」"


def test_mou_yijue_badge_counts_recorded_seats_and_lists_their_names() -> None:
    """座位标签「义绝：N」（窗口 1 点名要组件）：N = 整局已记录人数，悬浮列出名字。"""
    # 投影（`sgs_web`）只在 ``tools/`` 下：与 ``tests/test_web.py`` 同一手法先插路径。
    import sys
    from pathlib import Path

    for _entry in (
        Path(__file__).resolve().parent.parent / "tools",
        Path(__file__).resolve().parent.parent / "src",
    ):
        if str(_entry) not in sys.path:
            sys.path.insert(0, str(_entry))

    from sgs.skills.hero_mou_gong_neng import _yijue_mark_used
    from sgs_web.projection import seat_hero_tags

    state = build_state(
        pack=load_content_pack(deck_profile="standard_108"),
        seats=[
            SeatSpec(hero="mou_guanyu", hp=4, hp_max=4),
            SeatSpec(hero="caocao", hp=4, hp_max=4),
            SeatSpec(hero="liubei", hp=4, hp_max=4),
        ],
        rule_config=RuleConfig(player_count=4),
    )

    def tag() -> dict:
        return next(
            (entry for entry in seat_hero_tags(state, 0) if entry.get("tag") == "义绝"),
            None,
        )

    assert tag() is None, "一次都没记录过 ⇒ 不画"
    _yijue_mark_used(state, 0, 1)
    first = tag()
    assert first["label"] == "义绝：1"
    assert "曹操" in first["description"], "悬浮说明带上被记录的角色名"
    _yijue_mark_used(state, 0, 0)  # 座位 0 = 谋关羽自己（记录面按座位，不按敌我）
    second = tag()
    assert second["label"] == "义绝：2"
    assert "谋关羽" in second["description"] and "曹操" in second["description"]


def test_mou_yijue_prevent_and_wusheng_draw_announce_the_skill() -> None:
    """窗口 1 的演出口径：义绝防止伤害时、武圣② 摸两张时，都要进 ``skill_activations``
    （接入层据此亮墨字 + 播语音）。"""
    slash = cards_of_type(PACK, "slash")[0]
    state = _gy_state(
        hand=(slash,), foes=((cards_of_type(PACK, "peach")[0],),), foe_hp=1
    )
    engine = Engine.from_state(state, seed=36)

    def user(query):
        if query.kind == QueryKind.PLAY_PHASE:
            return _find(
                query,
                lambda a: isinstance(a, UseCard)
                and a.card.type == "slash"
                and a.targets == (1,),
            ) or _find(query, lambda a: isinstance(a, EndPhase))
        return None

    run_turns(engine, [Scripted(user), Scripted()], turns=1)
    announced = {(event.seat, event.skill_id) for event in engine.skill_activations}
    assert (0, MOU_YIJUE) in announced, "义绝防止伤害时要公告（墨字 + 语音）"
    assert (0, MOU_WUSHENG) in announced, "武圣② 摸两张时要公告（墨字 + 语音）"


def test_mou_wusheng_draw_announce_is_not_duplicated_for_a_converted_slash() -> None:
    """转化出来的那张【杀】只公告**一次**（用户 2026-12-08 的"演出两遍"纪律）。

    转化候选被接受时引擎已经记过一次发动；②的摸牌若再公告就是同一个技能在同一瞬间
    连播两遍。普通【杀】则只由②公告一次。
    """
    peach = cards_of_type(PACK, "peach")[0]
    state = _gy_state(hand=(peach,), foes=((_zl_card("dodge"),),))
    engine = Engine.from_state(state, seed=37)
    submitted: list = []

    def user(query):
        # 第一步：出牌阶段开始时选定座 1（②的三项效果都收窄到它）。
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == MOU_WUSHENG:
            return _find(query, lambda a: isinstance(a, ActivateSkill))
        if query.kind == QueryKind.SELECT_OPTION and str(
            getattr(query, "skill_id", "")
        ) == "wusheng:seat":
            return _find(
                query, lambda a: isinstance(a, SelectOption) and a.choice == "seat:1"
            )
        if query.kind != QueryKind.PLAY_PHASE:
            return None
        steps = (query.transform_preactivations or {}).get(MOU_WUSHENG)
        if not steps:
            return _find(query, lambda a: isinstance(a, EndPhase)) if submitted else None
        if submitted:
            return _find(query, lambda a: isinstance(a, EndPhase))
        # 第二步：把【桃】转成普通【杀】打向已选定的座 1（②的摸两张会触发）。
        action = ActivateSkill(
            skill_id=MOU_WUSHENG,
            picks=(peach,),
            choices=("slash", "seat:1"),
            answers_seq=query.seq,
        )
        submitted.append(action)
        return action

    # 停在"②的摸两张真的跑了"这一刻（出牌阶段一结束计数就清），再数公告条数。
    run_until(
        engine,
        [Scripted(user), Scripted()],
        lambda e: e.state.player(0).mou_wusheng_slash_count >= 1,
    )
    assert engine.state.player(0).mou_wusheng_slash_count == 1, "②的摸两张确实触发了"
    events = [
        event for event in engine.skill_activations if event.skill_id == MOU_WUSHENG
    ]
    assert len(events) == 1, f"同一次转化使用只公告一次（实得 {len(events)} 次）"


def test_zhiheng_cross_zone_discard_is_one_operation() -> None:
    """票 09：制衡弃"手牌一张 + 装备一张"仍是**一条操作、一次 ``MOVE_AFTER`` 派发**。

    本票只把清俭 / 英魂 / 界放逐② / 威临四处手写按区循环迁到 ``_move_by_source``；
    制衡早已走该实现，这里补一条跨区回归，确认不是本轮引入的单操作行为。
    """
    hand = cards_of_type(PACK, "peach")[0]
    equip = cards_of_type(PACK, "chitu")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="sunquan", hand=(hand,), equip=(equip,)),
            SeatSpec(hero=HERO),
        ],
        deck=_deck(exclude=(hand, equip)),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    activated = False

    def play(query):
        nonlocal activated
        if (
            query.kind == QueryKind.PLAY_PHASE
            and query.actor == 0
            and not activated
        ):
            activated = True
            return ActivateSkill(
                skill_id=ZHIHENG,
                picks=(hand, equip),
                choices=(),
                answers_seq=query.seq,
            )
        return None

    players = [
        Scripted(play),
        Scripted(lambda query: _confirm(query, skill="hongyuan:activate_loss")),
    ]
    run_until(
        engine,
        players,
        lambda e: hand in e.state.discard
        and equip in e.state.discard
        and not e.stack,
    )

    moves = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is MoveReason.DISCARD
        and record.from_zone.seat == 0
    ]
    assert len(moves) == 2, "按来源区两条 card_move（手牌一条 / 装备一条）"
    assert {record.from_zone.zone for record in moves} == {Zone.HAND, Zone.EQUIP}
    assert all(record.owner == 0 for record in moves)

    asks = [
        record
        for record in engine.records
        if record.kind == "query"
        and str(getattr(record.query, "skill_id", "")).startswith(
            "hongyuan:activate_loss"
        )
    ]
    assert len(asks) == 1, "跨区一次失去 2 张 ⇒ 弘援② 只被问一次"

    dispatches = [
        record
        for record in engine.records
        if record.kind == "timing"
        and record.timing is Timing.MOVE_AFTER
        and any(card.card_id in {hand, equip} for card in record.cards)
    ]
    assert len(dispatches) == 1, "整批一次 MOVE_AFTER 派发"


def test_lord_kills_loyalist_cross_zone_penalty_is_one_operation_and_one_loss_event() -> None:
    """票 10：主公杀忠臣弃置手牌 / 装备区 / 判定区 = **一条操作、一次 MOVE_AFTER**。

    第三座位（谋诸葛瑾）的【弘援】② 是"一次性失去至少两张牌"的真实载体：三区各 1 张，
    旧实现逐区各开一条操作 ⇒ 每条都只有 1 张失去（判定区那张不算"失去"），② 一次都不问；
    合并成一条操作后，手牌 + 装备 = 一次失去 2 张 ⇒ ② 只问一次。逐区 ``card_move`` 及
    其坐标 / 顺序、整批只派发一条 ``MOVE_AFTER``、挂起续跑不重搬三张牌，一并钉住。
    """
    hand = cards_of_type(PACK, "peach")[0]
    equip = cards_of_type(PACK, "chitu")[0]
    judge = INDULGENCE
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hp=3,
                hand=(hand,),
                equip=(equip,),
                judge=(judge,),
                identity=Identity.LORD,
            ),
            SeatSpec(identity=Identity.LOYALIST),
            SeatSpec(hero=HERO, identity=Identity.REBEL),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.RENEGADE),
        ],
        deck=_deck(exclude=(hand, equip, judge)),
        rule_config=RuleConfig(player_count=5),
    )
    engine = Engine.from_state(state, seed=7)
    players = [
        Scripted(),
        Scripted(),
        Scripted(lambda query: _confirm(query, skill="hongyuan:activate_loss")),
        Scripted(),
        Scripted(),
    ]
    declare_death(engine, 1, killer=0)
    _drive(engine, players, lambda e: not e.stack and e.pending is None)

    moves = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.owner == 0
        and record.reason is MoveReason.DISCARD
        and record.to_zone.zone is Zone.DISCARD
        and record.from_zone.seat == 0
    ]
    assert [
        (record.from_zone.zone, tuple(card.card_id for card in record.cards))
        for record in moves
    ] == [
        (Zone.HAND, (hand,)),
        (Zone.EQUIP, (equip,)),
        (Zone.JUDGE, (judge,)),
    ], "逐区 delta / 坐标不变（手牌 → 装备区 → 判定区）"
    dispatches = [
        record
        for record in engine.records
        if record.kind == "timing"
        and record.timing is Timing.MOVE_AFTER
        and any(card.card_id in {hand, equip, judge} for card in record.cards)
    ]
    assert len(dispatches) == 1, "整批三区一次 MOVE_AFTER 派发（旧实现逐区派发三次）"
    asks = [
        record
        for record in engine.records
        if record.kind == "query"
        and str(getattr(record.query, "skill_id", "")).startswith(
            "hongyuan:activate_loss"
        )
    ]
    assert len(asks) == 1, "手牌 + 装备一次失去 2 张 ⇒ 弘援② 只问一次"
    assert engine.state.player(2).charge_points == 0, "回答发动 ⇒ 花 1 点"
    assert {hand, equip, judge} <= set(engine.state.discard), "三张牌都进弃牌堆"

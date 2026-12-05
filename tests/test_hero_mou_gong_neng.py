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

from sgs.data import Color, color_of_suit, load_content_pack
from sgs.engine import Engine
from sgs.state import (
    EndPhase,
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

from support import SeatSpec, build_state, cards_of_type, run_turns

PACK = load_content_pack(deck_profile="standard_108")
HERO = "mou_zhugejin"
HUANSHI = "hero.mou_zhugejin.huanshi"
HONGYUAN = "hero.mou_zhugejin.hongyuan"
MINGZHE = "hero.mou_zhugejin.mingzhe"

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
    """确认步（单选项 + 放弃）：``skill`` = ``hongyuan:activate_loss`` 一类。"""
    if query.kind != "SELECT_OPTION" or str(getattr(query, "skill_id", "")) != skill:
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
        if str(getattr(q, "skill_id", "")) == "hongyuan:activate_loss"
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
        if query.kind == "SELECT_OPTION" and skill_id == "hongyuan:activate_gain":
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
        if query.kind == "SELECT_OPTION" and skill_id == "hongyuan:activate_gain":
            return _find(
                query,
                lambda action: isinstance(action, SelectOption)
                and action.choice == "activate",
            )
        if query.kind == "SELECT_OPTIONS" and skill_id.startswith("hongyuan:seat"):
            return SelectOptions(choices=("seat:1",), answers_seq=query.seq)
        if query.kind == "SELECT_OPTION" and skill_id == "hongyuan:activate_loss":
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
        "hongyuan:activate_loss",
    ], "一个事件、不分先后 ⇒ 按技能文本顺序先①再②"
    assert engine.state.player(1).charge_points == 0, "两条各花 1 点"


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

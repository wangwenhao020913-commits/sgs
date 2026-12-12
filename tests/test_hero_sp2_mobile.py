"""诸葛恪**移动版**（sp2-zhugeke 票 01）：【傲才】提供者面 /【黩武】A 族 + 濒死分支。

牌面（移动版；账本 §5.66）：

    傲才：你的回合外，当你需要使用或打出基本牌时，你可以观看牌堆顶的两张牌，
          并可以使用或打出其中的基本牌。
    黩武：出牌阶段，你可以选择你攻击范围内的一名其他角色并弃置X张牌（X为该角色的体力值），
          对其造成1点伤害。若其因此进入濒死状态，此次濒死结算结束后，你失去1点体力
          且你本回合不能再发动此技能。

分组：① 傲才的窗口覆盖与"用了不亏"；② 傲才的观看面；③ 傲才的复位（无双）；
④ 黩武的候选（X 是代价）；⑤ 黩武的结算与失效；⑥ 「因此」的归因（义云式 / 绝情式）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import load_content_pack
from sgs.effects import legal_actions_for
from sgs.engine import Engine
from sgs.resolution import Frame
from sgs.skills import resolve_instances
from sgs.skills.hero_sp2_mobile import (
    AOCAI,
    DUWU,
    _DUWU_MARK,
    _duwu_caused_the_dying,
)
from sgs.state import (
    LIFE_DECREASE_DAMAGE_KEY,
    ActivateSkill,
    EndPhase,
    FrameKind,
    Pass,
    Phase,
    QueryKind,
    RespondContext,
    SkillSuppressionPredicate,
    RespondMode,
    SelectCards,
    SelectOption,
    UseCard,
    WindowCause,
)
from sgs.timing import Timing
from support import (
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    run_until,
)

PACK = load_content_pack(deck_profile="standard_ex_160")
"""军争档：只有它同时有【酒】（求桃窗口的自我救援用例）。"""
SLASH = cards_of_type(PACK, "slash")
DODGE = cards_of_type(PACK, "dodge")
PEACH = cards_of_type(PACK, "peach")
WINE = cards_of_type(PACK, "wine")
HERO = "zhugeke_mobile"


# ---------------------------------------------------------------------------
# 应答器
# ---------------------------------------------------------------------------


class Driver:
    """最小应答器：可指定"出牌阶段发动哪条技能 / 打谁 / 弃哪几张 / 【闪】窗口怎么答"。"""

    def __init__(
        self,
        *,
        activate: str | None = None,
        seat: int | None = None,
        cards: tuple[int, ...] = (),
        dodge_skill: str | None = None,
        real_dodge: bool = True,
        prefer_real: bool = False,
        slash: int | None = None,
        peach: bool = False,
    ) -> None:
        self.activate = activate
        self.seat = seat
        self.cards = cards
        self.dodge_skill = dodge_skill
        self.real_dodge = real_dodge
        self.prefer_real = prefer_real
        self.slash = slash
        self.peach = peach
        self.used = False
        self.saw_dodge = False
        self.queries: list[Any] = []

    def respond(self, query: Any) -> Any:
        self.queries.append(query)
        kind = query.kind
        if kind == QueryKind.PLAY_PHASE:
            if self.slash is not None:
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.card_id == self.slash:
                        return action
            if self.activate is not None and not self.used:
                for action in query.legal_actions:
                    if (
                        isinstance(action, ActivateSkill)
                        and action.skill_id == self.activate
                    ):
                        self.used = True
                        return action
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        if kind == QueryKind.SELECT_OPTION:
            for action in query.legal_actions:
                if (
                    isinstance(action, SelectOption)
                    and self.seat is not None
                    and action.choice == f"seat:{self.seat}"
                ):
                    return action
            return query.legal_actions[0]
        if kind == QueryKind.SELECT_CARDS:
            if self.cards:
                for action in query.legal_actions:
                    if isinstance(action, SelectCards) and set(self.cards) <= set(
                        action.picks
                    ):
                        return action
            for action in query.legal_actions:
                if isinstance(action, SelectCards):
                    return action
            return query.legal_actions[0]
        if kind == QueryKind.DODGE:
            self.saw_dodge = True
            if self.prefer_real and self.real_dodge:
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.type == "dodge":
                        return action
            if self.dodge_skill is not None:
                for action in query.legal_actions:
                    if (
                        isinstance(action, ActivateSkill)
                        and action.skill_id == self.dodge_skill
                    ):
                        return action
            if self.real_dodge:
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.type == "dodge":
                        return action
            return next(a for a in query.legal_actions if isinstance(a, Pass))
        if kind == QueryKind.PEACH:
            if self.peach:
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.type == "peach":
                        return action
            return next(a for a in query.legal_actions if isinstance(a, Pass))
        return query.legal_actions[0]


def _offered(state: Any, seat: int, *, cause, required, mode, use_targets=()):
    return legal_actions_for(
        state,
        seat,
        QueryKind.RESPOND,
        answers_seq=1,
        payload=RespondContext(
            cause=cause,
            required=required,
            mode=mode,
            use_targets=tuple(use_targets),
        ),
    )


def _has(actions, skill_id: str) -> bool:
    return any(
        isinstance(action, ActivateSkill) and action.skill_id == skill_id
        for action in actions
    )


# ---------------------------------------------------------------------------
# 1. 傲才的窗口覆盖（候选面）
# ---------------------------------------------------------------------------


def _provider_board(*, hand: tuple[int, ...] = ()) -> Any:
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=4, hand=(SLASH[0],)),
            SeatSpec(hp=3, hp_max=3, hero=HERO, hand=hand),
            SeatSpec(hp=4),
            SeatSpec(hp=4),
        ],
        deck=deck_excluding(PACK, SLASH[0], *hand),
        turn_seat=0,
    )


def test_aocai_is_offered_in_every_basic_card_window() -> None:
    """九扇：闪 / 万箭的闪 / 求桃 / 南蛮 / 决斗 / 借刀 / 乱武 / 挑衅 / 谋挑衅。"""
    state = _provider_board(hand=(DODGE[0],))
    assert _has(legal_actions_for(state, 1, QueryKind.DODGE, answers_seq=1), AOCAI)
    for cause, required, mode in (
        (WindowCause.ARROW_BARRAGE, "dodge", RespondMode.PLAY),
        (WindowCause.BARBARIAN_INVASION, "slash", RespondMode.PLAY),
        (WindowCause.DUEL, "slash", RespondMode.PLAY),
        (WindowCause.BORROWED_SWORD, "slash", RespondMode.USE),
        (WindowCause.LUANWU, "slash", RespondMode.USE),
        (WindowCause.TAOXIN, "slash", RespondMode.USE),
        (WindowCause.MOU_TAOXIN, "slash", RespondMode.USE),
    ):
        assert _has(
            _offered(
                state, 1, cause=cause, required=required, mode=mode, use_targets=(0,)
            ),
            AOCAI,
        ), f"{cause.value}：傲才应进候选"
    assert _has(
        legal_actions_for(state, 1, QueryKind.PEACH, answers_seq=1, dying=0), AOCAI
    ), "求桃窗口也要覆盖（酒/桃都属于「需要使用或打出的牌」）"


def test_aocai_is_not_offered_inside_its_own_turn() -> None:
    state = _provider_board(hand=(DODGE[0],))
    state.turn_seat = 1
    assert not _has(legal_actions_for(state, 1, QueryKind.DODGE, answers_seq=1), AOCAI)


def test_aocai_is_not_offered_in_the_nullify_window() -> None:
    """无懈可击不是基本牌 ⇒ 声明面里没有这一扇。"""
    state = _provider_board(hand=(DODGE[0],))
    assert not _has(
        _offered(
            state, 1, cause=WindowCause.NULLIFY, required="nullify", mode=RespondMode.USE
        ),
        AOCAI,
    )


def test_aocai_is_offered_even_when_the_top_cards_are_useless() -> None:
    """候选**不按牌堆顶内容收窄**（Q6）：否则按钮的出现 / 消失就是一条隐藏信息通道。"""
    deck = (SLASH[1], SLASH[2]) + tuple(
        card for card in deck_excluding(PACK, SLASH[0], SLASH[1], SLASH[2])
    )
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=4, hand=(SLASH[0],)),
            SeatSpec(hp=3, hp_max=3, hero=HERO, hand=(DODGE[0],)),
        ],
        deck=deck,
        turn_seat=0,
    )
    assert _has(legal_actions_for(state, 1, QueryKind.DODGE, answers_seq=1), AOCAI)


# ---------------------------------------------------------------------------
# 2. 傲才的观看面（真实管线）
# ---------------------------------------------------------------------------
#
# 攻击用 ``engine.start_use`` 手工开（不走回合环）：回合环会在出牌阶段前**摸两张**，
# 把摆好的牌堆顶吃掉；这里要的恰恰是"牌堆顶是什么"。


def _slash_board(
    *, top: tuple[int, ...], hand: tuple[int, ...] = (), source_hero: str | None = None
) -> Any:
    """座位 0 手里一张【杀】、牌堆顶按 ``top`` 给定；座位 1 = 诸葛恪移动版。"""
    my_hand = (WINE[0], PEACH[0]) + tuple(hand)
    rest = tuple(
        card
        for card in deck_excluding(PACK, SLASH[0], *top, *my_hand)
    )
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=4, hand=(SLASH[0],), hero=source_hero),
            SeatSpec(hp=3, hp_max=3, hero=HERO, hand=my_hand),
            SeatSpec(hp=4),
            SeatSpec(hp=4),
        ],
        # 回合环的摸牌阶段会吃掉牌堆顶两张 ⇒ 把两张陪跑牌垫在上面，``top`` 才留得到
        # 出牌阶段（`_attack` 在那之后再把它们摆回顶上）。
        deck=tuple(rest[-2:]) + tuple(top) + tuple(rest[:-2]),
        turn_seat=0,
    )


class _Idle:
    """L0 让出用的空参与者（只跑到游戏开始，一次都不应答）。"""

    def respond(self, query: Any) -> Any:  # pragma: no cover - 走不到
        raise AssertionError("stop_after_game_start 之后不该再发问")


def _attack(state: Any, top: tuple[int, ...]) -> Engine:
    """建引擎 → 推到座位 0 的**出牌阶段**（摸牌阶段已过）→ 把 ``top`` 摆上牌堆顶。

    不能在建局后立刻摆顶牌：回合环会在出牌阶段前摸两张，正好吃掉牌堆顶。故先让回合环
    把摸牌阶段跑完，再摆；此后由调用方的应答器照常在出牌阶段打出【杀】（座位 0 有【杀】）。
    """
    engine = Engine.from_state(state, seed=1)
    engine.run([_Idle() for _ in range(4)], stop_after_game_start=True)
    while not (
        engine.pending is not None
        and engine.pending.kind == QueryKind.PLAY_PHASE
        and engine.pending.actor == 0
    ):
        if engine.pending is None:
            engine._step()
            continue
        engine.submit(_minimal(engine.pending))
    deck = list(engine.state.deck)
    rest = [card for card in deck if card not in top]
    engine.state.deck = list(top) + rest
    return engine


def _minimal(query: Any) -> Any:
    """最小合法应答（推到出牌阶段之前的询问：判定 / 摸牌阶段都走它）。"""
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    return query.legal_actions[0]


def _attack_done(engine: Engine, driver: Driver) -> bool:
    """这一刀结算完（使用链出栈）——停在回合环继续之前。"""
    if engine.finished:
        return True
    if not driver.saw_dodge:
        return False
    return not any(
        frame.kind in (FrameKind.USE, FrameKind.RESOLVE) for frame in engine.stack.frames
    )


def test_aocai_watches_the_two_top_cards_and_uses_one_as_the_dodge() -> None:
    """观看两张 → 选那张【闪】→ 交出窗口 ⇒ 这张【杀】被抵消，且那张牌离开牌堆顶。"""
    top = (DODGE[1], DODGE[2])
    engine = _attack(_slash_board(top=top), top)
    drivers = [Driver(slash=SLASH[0]), Driver(dodge_skill=AOCAI), Driver(), Driver()]
    run_until(engine, drivers, lambda engine: _attack_done(engine, drivers[1]))

    assert engine.state.player(1).hp == 3, "傲才出的【闪】抵消了这张【杀】"
    assert DODGE[1] in engine.state.discard, "用掉的那张从牌堆顶离场（处理区 → 弃牌堆）"
    faces = [
        {card for action in q.legal_actions if isinstance(action, SelectCards) for card in action.picks}
        for q in drivers[1].queries
        if q.kind == QueryKind.SELECT_CARDS
    ]
    assert faces and len(faces[0]) == 2, "两张【闪】都能选（面里两个槽）"


def test_aocai_offers_only_the_usable_basic_cards() -> None:
    """观看的面只列**能充当本窗口所需牌名**的那几张（另一张列不出来 ⇒ 只剩 1 个槽）。"""
    top = (PEACH[1], DODGE[1])
    engine = _attack(_slash_board(top=top), top)
    drivers = [Driver(slash=SLASH[0]), Driver(dodge_skill=AOCAI), Driver(), Driver()]
    run_until(engine, drivers, lambda engine: _attack_done(engine, drivers[1]))

    picks = [q for q in drivers[1].queries if q.kind == QueryKind.SELECT_CARDS]
    assert picks, "应当问到「观看的牌用哪一张」"
    slots = {
        card for action in picks[0].legal_actions if isinstance(action, SelectCards) for card in action.picks
    }
    assert slots == {0}, "面里只该出现那一个槽（两张里只有【闪】能用）"
    assert engine.state.player(1).hp == 3


def test_aocai_declining_falls_back_to_the_real_card_window() -> None:
    """两张里没有合用的基本牌 ⇒ 整条作废、牌一张不动，窗口继续问真牌（"用了不亏"）。"""
    top = (PEACH[1], WINE[1])
    state = _slash_board(top=top, hand=(DODGE[3],))
    engine = _attack(state, top)
    drivers = [Driver(slash=SLASH[0]), Driver(dodge_skill=AOCAI, real_dodge=True), Driver(), Driver()]
    run_until(engine, drivers, lambda engine: _attack_done(engine, drivers[1]))

    assert engine.state.player(1).hp == 3, "回落真牌档后照样能出【闪】抵消"

    # 用户 2026-12-17 窗口 ①：两张里没有合用的基本牌时**照样弹观看面**——两张牌面照旧
    # 下发（`revealed`），但**选择面为空**（`slots=()`）⇒ 两张都点不动，候选里只有 `Pass`
    # （右端「放弃」）。不是"干脆不发询问"。
    picks = [q for q in drivers[1].queries if q.kind == QueryKind.SELECT_CARDS]
    assert picks, "没有合用的基本牌时也要发观看询问（弹窗照出）"
    watch = picks[0]
    assert tuple(card.card_id for card in watch.revealed) == (PEACH[1], WINE[1]), (
        "两张观看的牌都要下发（看得见自己看了什么）"
    )
    assert not watch.slots, "选择面为空 ⇒ 两张都点不动"
    assert [a for a in watch.legal_actions if isinstance(a, SelectCards)] == [], (
        "没有可选的牌：候选里不该有 SelectCards"
    )
    assert any(isinstance(a, Pass) for a in watch.legal_actions), "唯一出口是「放弃」"
    moved = {
        card.card_id
        for record in engine.records
        if getattr(record, "kind", None) == "delta"
        and getattr(record, "delta_type", None) == "card_move"
        for card in record.cards
    }
    assert PEACH[1] not in moved and WINE[1] not in moved, "观看不搬牌：这两张一条移动都没有"


# ---------------------------------------------------------------------------
# 3. 傲才的复位：无双的第二张【闪】
# ---------------------------------------------------------------------------


def test_aocai_can_be_used_again_for_the_second_card_of_wushuang() -> None:
    """【无双】要两张【闪】：第一张用真牌、第二张**回落到**傲才（`reset_need_card_event`）。"""
    top = (DODGE[1], DODGE[2])
    state = _slash_board(top=top, hand=(DODGE[3],), source_hero="lvbu")
    engine = _attack(state, top)
    drivers = [
        Driver(slash=SLASH[0]),
        Driver(dodge_skill=AOCAI, real_dodge=True, prefer_real=True),
        Driver(),
        Driver(),
    ]
    run_until(engine, drivers, lambda engine: _attack_done(engine, drivers[1]))

    dodge_queries = [q for q in drivers[1].queries if q.kind == QueryKind.DODGE]
    assert len(dodge_queries) >= 2, "【无双】要两次【闪】响应"
    assert _has(dodge_queries[-1].legal_actions, AOCAI), (
        "第一张付过之后，第二张的候选里傲才必须还在（档位不升死）"
    )
    assert engine.state.player(1).hp == 3, "两张都付得起 ⇒ 这一刀被抵消"


# 4. 黩武的候选：X 是代价
# ---------------------------------------------------------------------------


def _duwu_board(*, my_cards: int, target_hp: int, my_hp: int = 3) -> Any:
    hand = tuple(SLASH[index] for index in range(1, 1 + my_cards))
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=my_hp, hp_max=3, hero=HERO, hand=hand),
            SeatSpec(hp=target_hp, hp_max=4),
            SeatSpec(hp=4),
            SeatSpec(hp=4),
        ],
        deck=deck_excluding(PACK, SLASH[0], *hand),
        turn_seat=0,
        # 从出牌阶段起，但**摸牌阶段照跑**（+2 张）：用例里的 ``my_cards`` 是摸牌前的数，
        # 断言一律以"此刻的牌数"为准，不写死那个 +2。
        phase=Phase.PLAY,
    )


def _play_phase_actions(engine: Engine) -> list[Any]:
    query = engine.pending
    assert query is not None and query.kind == QueryKind.PLAY_PHASE
    return list(query.legal_actions)


def test_duwu_offers_nothing_when_cards_are_short() -> None:
    """X = 目标体力值 = 代价：我的牌数 < X ⇒ 该目标不进池；全都不够 ⇒ 连候选都没有。"""
    engine = Engine.from_state(_duwu_board(my_cards=0, target_hp=3), seed=1)
    drivers = [Driver(), Driver(), Driver(), Driver()]
    run_until(engine, drivers, lambda engine: engine.pending is not None)
    assert not _has(_play_phase_actions(engine), DUWU)

    engine = Engine.from_state(_duwu_board(my_cards=2, target_hp=3), seed=1)
    drivers = [Driver(), Driver(), Driver(), Driver()]
    run_until(engine, drivers, lambda engine: engine.pending is not None)
    assert _has(_play_phase_actions(engine), DUWU)


def test_duwu_discards_exactly_the_targets_hp() -> None:
    """恰好 X 张（不是"至多"）：选牌面的候选张数恒 = 目标体力值。"""
    engine = Engine.from_state(_duwu_board(my_cards=3, target_hp=2), seed=1)
    drivers = [Driver(activate=DUWU, seat=1), Driver(), Driver(), Driver()]

    def _stop() -> bool:
        return any(q.kind == QueryKind.SELECT_CARDS for q in drivers[0].queries)

    run_until(engine, drivers, lambda engine: _stop())
    picks = [q for q in drivers[0].queries if q.kind == QueryKind.SELECT_CARDS]
    assert picks, "应当问到「弃置X张牌」"
    cards = [a for a in picks[0].legal_actions if isinstance(a, SelectCards)]
    assert cards and all(len(a.picks) == 2 for a in cards), (
        f"目标 2 体力 ⇒ 只能弃 2 张：{[a.picks for a in cards]}"
    )


# ---------------------------------------------------------------------------
# 5. 黩武的结算与失效
# ---------------------------------------------------------------------------


def _duwu_run(*, target_hp: int, rescue: bool, my_hp: int = 3) -> Engine:
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=my_hp, hp_max=3, hero=HERO, hand=(SLASH[0], PEACH[0], DODGE[0])),
            SeatSpec(hp=target_hp, hp_max=4, hand=(PEACH[1], PEACH[2]) if rescue else ()),
            SeatSpec(hp=4),
            SeatSpec(hp=4),
        ],
        deck=deck_excluding(PACK, SLASH[0], PEACH[0], DODGE[0], PEACH[1], PEACH[2]),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    drivers = [
        Driver(activate=DUWU, seat=1, cards=(PEACH[0],)),
        Driver(peach=rescue),
        Driver(),
        Driver(),
    ]

    def _stop() -> bool:
        if engine.finished:
            return True
        # 这一整条链（伤害 + 濒死 + 死亡）都出栈、且失效记录已落 ⇒ 停在**回合还没结束**的时刻。
        chained = any(
            frame.kind
            in (
                FrameKind.USE,
                FrameKind.RESOLVE,
                FrameKind.DAMAGE,
                FrameKind.LIFE_DECREASE,
                FrameKind.NEAR_DEATH,
                FrameKind.DEATH,
            )
            for frame in engine.stack.frames
        )
        return (not chained) and any(
            record.predicate is SkillSuppressionPredicate.SELF
            for record in engine.state.player(0).suppressed_skills
        )

    run_until(engine, drivers, lambda engine: _stop())
    return engine


def test_duwu_deals_one_damage_and_invalidates_itself() -> None:
    """目标 1 体力：挨 1 点进濒死、没人救 ⇒ 阵亡；黩武照样"失去 1 点体力 + 本回合失效"。"""
    engine = _duwu_run(target_hp=1, rescue=False)
    state = engine.state

    assert state.player(1).alive is False, "1 体力挨 1 点且无人救 ⇒ 阵亡"
    assert state.player(0).hp == 2, "失去 1 点体力（目标死了也照落：移动版没有「被救回」）"
    active = {
        instance.skill_id
        for instance in resolve_instances(state)
        if instance.owner == 0
    }
    assert DUWU not in active, "本回合此技能失效（单技能失效，不是已用位）"
    assert AOCAI in active, "失效只挡黩武自己：傲才照常可用"


def test_duwu_triggers_when_the_target_is_saved() -> None:
    """目标被救回同样触发：失去 1 点体力 + 本回合失效。"""
    engine = _duwu_run(target_hp=1, rescue=True)
    state = engine.state

    assert state.player(1).alive is True and state.player(1).hp == 1, "救回后 1 体力"
    assert state.player(0).hp == 2, "照样失去 1 点体力"


def test_duwu_can_be_used_again_next_turn() -> None:
    """作用域 = 本回合：回合末 `_clear_turn_effects` 恢复（下一回合又能发动）。"""
    engine = _duwu_run(target_hp=1, rescue=False)
    engine._clear_turn_effects()
    active = {
        instance.skill_id
        for instance in resolve_instances(engine.state)
        if instance.owner == 0
    }
    assert DUWU in active


# ---------------------------------------------------------------------------
# 6. 「因此」的归因（用户注 2）
# ---------------------------------------------------------------------------


def _chain(engine: Engine, *, nested_extra_damage: bool, rewritten: bool) -> Frame:
    """人工搭一段"伤害 → 扣减 → 濒死"的帧链，返回濒死帧（模拟引擎的嵌套形状）。"""
    mine = engine.push_frame(
        FrameKind.DAMAGE,
        {"source": 0, "targets": (1,), "target": 1, "amount": 1, "chain": False},
        timing=Timing.DAMAGE_DEAL,
    )
    mine.data[_DUWU_MARK] = 0
    if nested_extra_damage:
        engine.push_frame(
            FrameKind.DAMAGE,
            {"source": 0, "targets": (1,), "target": 1, "amount": 1, "chain": False},
            timing=Timing.DAMAGE_DEAL,
        )
    payload: dict[str, Any] = {"target": 1, "source": 0, "amount": 1}
    if not rewritten:
        payload[LIFE_DECREASE_DAMAGE_KEY] = True
    engine.push_frame(
        FrameKind.LIFE_DECREASE, payload, timing=Timing.LIFE_DECREASE_BEFORE
    )
    return engine.push_frame(
        FrameKind.NEAR_DEATH,
        {"target": 1, "dying": True},
        timing=Timing.NEAR_DEATH_ENTER,
    )


def test_duwu_ignores_a_dying_caused_by_another_damage_in_the_same_window() -> None:
    """义云式：本帧 `DAMAGE_DEAL` 里插入的另一次伤害致其濒死 ⇒ **不算**。"""
    engine = Engine.from_state(_duwu_board(my_cards=2, target_hp=1), seed=1)
    near = _chain(engine, nested_extra_damage=True, rewritten=False)
    assert _duwu_caused_the_dying(engine, near, 0) is False


def test_duwu_ignores_a_dying_caused_by_a_rewritten_damage() -> None:
    """绝情式：这一次伤害被改写成失去体力 ⇒ 中间那帧不带 damage 键 ⇒ **不算**。"""
    engine = Engine.from_state(_duwu_board(my_cards=2, target_hp=1), seed=1)
    near = _chain(engine, nested_extra_damage=False, rewritten=True)
    assert _duwu_caused_the_dying(engine, near, 0) is False


def test_duwu_accepts_a_dying_caused_by_its_own_damage() -> None:
    """正向：最近伤害就是我压的那一帧、中间是 damage 造成的扣减 ⇒ **算**。"""
    engine = Engine.from_state(_duwu_board(my_cards=2, target_hp=1), seed=1)
    near = _chain(engine, nested_extra_damage=False, rewritten=False)
    assert _duwu_caused_the_dying(engine, near, 0) is True


# ---------------------------------------------------------------------------
# 7. AI 面：傲才"用了不亏"（真牌在手也先开）
# ---------------------------------------------------------------------------


def test_the_ai_uses_aocai_even_with_a_real_dodge_in_hand() -> None:
    """AI 判据（注 3）：手上**有**真【闪】也先发动傲才——放弃 / 没合用的就回落真牌档。

    这里直接对**真实的** ``DODGE`` 询问调 :meth:`HeuristicPlayer.respond`（与
    `tests/test_ai_cases.py` 同一条缝：不 mock、候选取自这次询问）。
    """
    from sgs.agents import HeuristicPlayer
    from sgs.engine.rng import ai_stream

    top = (DODGE[1], DODGE[2])
    state = _slash_board(top=top, hand=(DODGE[3],))
    engine = _attack(state, top)
    run_until(
        engine,
        [Driver(slash=SLASH[0]), Driver(), Driver(), Driver()],
        lambda engine: engine.pending is not None
        and engine.pending.kind == QueryKind.DODGE,
    )
    query = engine.pending
    assert query is not None and query.kind == QueryKind.DODGE
    answer = HeuristicPlayer(ai_stream(5, 1)).respond(query)

    assert isinstance(answer, ActivateSkill) and answer.skill_id == AOCAI, (
        f"手里有真【闪】时 AI 仍应先开傲才（用了不亏），实得 {answer!r}"
    )

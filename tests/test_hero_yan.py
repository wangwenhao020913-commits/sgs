"""始计篇-严包·皇甫嵩（讨乱 / 势击 / 整军）+ 朱儁（佯解 / 拒降 / 厚俸）的机械面。

皇甫嵩（huangfusong 票 01–03）：

- 【讨乱】= ``JUDGE_CARD_EFFECT`` 上的触发技：♠ ⇒ 问"是否发动" → 二选一（被判定者是本人时
  **只留一项**）→ **终止此次判定** + 获得判定牌 / 视为使用火【杀】；
- 【势击】= 造成属性伤害时：观看窗（``SELECT_CARDS``，唯一候选 = 空提交）→ 弃置目标手里
  **全部**红牌 → 摸等量；
- 【整军】+ 整肃 = 座位上的**标记**（zhujun 票 02 起）：三项任务判据、给别人的可选段、
  两条标记自身效果的顺序面都在本文件。

朱儁（zhujun 票 01–04）：佯解（拼点 + 没赢才给的火【杀】）、拒降（濒死结算结束后 + 存活）、
厚俸（每轮限一次、应答者是朱儁、受赠者必须在攻击范围内）；濒死嵌套的两道护栏也钉在这里。
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any

import pytest

from sgs.data import (
    Color,
    Identity,
    Mode,
    RuleConfig,
    Suit,
    color_of_suit,
    load_content_pack,
)
from sgs.effects import CarrierKind, DamageNature, legal_actions_for, locate
from sgs.engine import Engine
from sgs.skills import CATALOG, Hook, SkillDef, dispatch_timing, limited_skill_used
from sgs.skills import catalog as catalog_module
from sgs.skills.active import SHANGYI, YANJIE, YANJIE_SLASH
from sgs.skills.move_after import JIE_QINGJIAN, move_event, operation_steps
from sgs.skills.preactivation import preactivations_for
from sgs.skills.hero_yan import (
    HOUFENG,
    JIANYI,
    HUITIAN,
    JUJIANG,
    SHENPEI,
    SHIJI,
    TAOLUAN,
    TAOLUAN_GAIN,
    TAOLUAN_SLASH,
    TIANTAO,
    TIANTAO_EQUIP,
    TIANTAO_HAND,
    TIANTAO_JUDGE,
    ZHENGJUN,
    _huitian_fired,
)
from sgs.skills.virtual import pure_virtual_card
from sgs.skills.zhengsu import (
    HOUFENG_MARK,
    ZHENGJUN_MARK,
    ZHENGSU_DESCRIPTIONS,
    ZHENGSU_LABELS,
    ZhengsuKind,
    available_kinds,
    new_marker,
    note_discard,
    note_use,
    succeeded,
    zhengsu_markers,
)
from sgs.state import (
    ActivateSkill,
    ArrangeCards,
    DiscardCards,
    Player,
    EndPhase,
    FrameKind,
    Marker,
    MoveReason,
    Pass,
    Phase,
    Query,
    QueryKind,
    SelectCards,
    SelectOption,
    SelectOptions,
    UseCard,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from support import (
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    run_queries,
    run_turns,
)

PACK = load_content_pack(deck_profile="standard_108")
INDULGENCE = cards_of_type(PACK, "indulgence")


def _card_index(
    *,
    suit: str | None = None,
    color: Color | None = None,
    exclude: tuple[int, ...] = (),
) -> int:
    for index, card in enumerate(PACK.deck.cards):
        if index in exclude:
            continue
        if suit is not None and card.suit.value != suit:
            continue
        if color is not None and color_of_suit(card.suit) is not color:
            continue
        return index
    raise AssertionError("标准 108 张里找不到满足条件的牌")


SPADE = _card_index(suit="spade", exclude=tuple(INDULGENCE))
CLUB = _card_index(suit="club", exclude=tuple(INDULGENCE))
HEART = _card_index(suit="heart", exclude=tuple(INDULGENCE))
RED_A = _card_index(color=Color.RED, exclude=(SPADE, HEART, *INDULGENCE))
BLACK_A = _card_index(color=Color.BLACK, exclude=(SPADE, HEART, *INDULGENCE))
BLACK_B = _card_index(color=Color.BLACK, exclude=(SPADE, HEART, RED_A, BLACK_A, *INDULGENCE))


class _Driver:
    """座位 0 的脚本：答【讨乱】/【势击】的询问，其余一路 ``Pass``。

    ``activate`` 决定"是否发动"问答不答发动；``choice`` 是二选一里要点的那个 id。
    """

    def __init__(self, *, activate: bool = True, choice: str | None = None) -> None:
        self.activate = activate
        self.choice = choice
        self.activation_queries: list[Any] = []
        self.option_queries: list[Any] = []
        self.views: list[Any] = []

    def respond(self, query: Query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id in (
            TAOLUAN, SHIJI, ZHENGJUN
        ):
            self.activation_queries.append(query)
            if self.activate:
                for action in query.legal_actions:
                    if isinstance(action, ActivateSkill):
                        return action
            return next(a for a in query.legal_actions if isinstance(a, Pass))
        if query.kind == QueryKind.SELECT_OPTION and any(
            isinstance(action, SelectOption)
            and action.choice in (TAOLUAN_GAIN, TAOLUAN_SLASH)
            for action in query.legal_actions
        ):
            self.option_queries.append(query)
            target = self.choice or TAOLUAN_GAIN
            for action in query.legal_actions:
                if isinstance(action, SelectOption) and action.choice == target:
                    return action
            raise AssertionError(f"选项里没有 {target}：{query.legal_actions}")
        if query.kind == QueryKind.SELECT_OPTION and str(query.skill_id).endswith(".view"):
            self.views.append(query)
            return query.legal_actions[0]
        if query.kind == QueryKind.PLAY_PHASE:
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def _run_turn(engine: Engine, driver: _Driver, seats: int = 2) -> Engine:
    """只跑**座位 0 的第一个回合**（后面的回合同样会判定，会把断言淹掉）。"""
    players = [driver, *(PassPlayer() for _ in range(seats - 1))]
    run_turns(engine, players, turns=1)
    return engine


def _run_first_turn(engine: Engine, players: list[Any]) -> Engine:
    """跑到第一个 ``TURN_AFTER_END``（``run_turns(turns=1)`` 跑的是**一轮**，会把下一个座位
    的出牌阶段也算进来）。"""

    def done() -> bool:
        return any(
            record.kind == "timing" and record.timing is Timing.TURN_AFTER_END
            for record in engine.records
        )

    for _ in range(6_000):
        if done() or engine.finished:
            break
        if engine.pending is None:
            engine._step()
            continue
        query = engine.pending
        engine.submit(players[query.actor].respond(query))
    return engine


def _first_turn(engine: Engine) -> list[Any]:
    out: list[Any] = []
    for record in engine.records:
        out.append(record)
        if record.kind == "timing" and record.timing is Timing.TURN_AFTER_END:
            break
    return out


def _run_frame(engine: Engine, driver: _Driver, seats: int = 2) -> Engine:
    """跑到栈空（用于直接压帧的【势击】场景）。"""
    players = [driver, *(PassPlayer() for _ in range(seats - 1))]
    for _ in range(4_000):
        if engine.finished or not engine.stack:
            break
        if engine.pending is None:
            engine._step()
            continue
        query = engine.pending
        engine.submit(players[query.actor].respond(query))
    return engine


def _judge_engine(*, judge_card: int, seat0_judge: tuple[int, ...]) -> Engine:
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4, judge=seat0_judge), SeatSpec(hp=4)],
        deck=(judge_card, 20, 21, 22, 23, 24),
        turn_seat=0,
        phase=Phase.PREPARE,
    )
    engine = Engine.from_state(state, seed=1)
    engine.grant_skill(0, TAOLUAN)
    return engine


# ---------------------------------------------------------------------------
# 讨乱：终止判定 + 二选一
# ---------------------------------------------------------------------------


def test_taoluan_terminates_the_judgment_so_the_indulgence_never_takes_effect() -> None:
    """♠ 判定 ⇒ 终止之后乐不思蜀**不生效、牌仍挂在判定区**；判定牌被讨乱拿走。"""
    engine = _judge_engine(judge_card=SPADE, seat0_judge=(INDULGENCE[0],))
    driver = _Driver(choice=TAOLUAN_GAIN)
    _run_turn(engine, driver)

    timings = [r.timing for r in engine.records if r.kind == "timing"]
    assert Timing.JUDGE_CARD_EFFECT in timings, "判定牌生效时的时点真的派发了"
    assert Timing.JUDGE_CARD_AFTER_EFFECT not in timings, "终止 ⇒ 生效后整段不执行"
    assert Timing.PHASE_PLAY_START in timings, "判定不生效 ⇒ 不跳过出牌阶段"
    assert locate(engine.state, INDULGENCE[0]) == ZoneRef(Zone.JUDGE, 0), "牌仍挂在判定区"
    assert locate(engine.state, SPADE) == ZoneRef(Zone.HAND, 0), "选项 1 把判定牌拿走"


def test_taoluan_on_another_seats_judgment_offers_the_fire_slash() -> None:
    """被判定者不是你 ⇒ 两项；选火【杀】⇒ 目标吃 1 点**火**伤害（无距离限制）。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4), SeatSpec(hp=4, judge=(INDULGENCE[0],))],
        deck=(SPADE, 20, 21, 22, 23, 24),
        turn_seat=1,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=2, first_seat=1),
    )
    engine = Engine.from_state(state, seed=1)
    engine.grant_skill(0, TAOLUAN)
    driver = _Driver(choice=TAOLUAN_SLASH)
    players = [driver, PassPlayer()]
    _run_first_turn(engine, players)

    turn = _first_turn(engine)
    assert len(driver.option_queries) == 1, "只问一次二选一"
    assert {action.choice for action in driver.option_queries[0].legal_actions
            if isinstance(action, SelectOption)} == {TAOLUAN_GAIN, TAOLUAN_SLASH}
    assert engine.state.player(1).hp == 3, "被视为使用的火【杀】命中扣 1 点"


def test_taoluan_only_offers_the_gain_option_when_you_are_the_judged_seat() -> None:
    """被判定者是你 ⇒ 只留一项（用户 2026-12-02 Q2）。"""
    engine = _judge_engine(judge_card=SPADE, seat0_judge=(INDULGENCE[0],))
    driver = _Driver(choice=TAOLUAN_GAIN)
    _run_turn(engine, driver)

    assert len(driver.option_queries) == 1
    legal = [a for a in driver.option_queries[0].legal_actions if isinstance(a, SelectOption)]
    assert [a.choice for a in legal] == [TAOLUAN_GAIN], "自己身上只剩「获得此牌」"


def test_taoluan_does_not_trigger_on_a_non_spade_judgment() -> None:
    """♣ 既不是 ♠（讨乱不触发）也不是 ♥（乐不思蜀真的生效）——两个判据各占一边。"""
    engine = _judge_engine(judge_card=CLUB, seat0_judge=(INDULGENCE[0],))
    driver = _Driver()
    _run_turn(engine, driver)

    turn = _first_turn(engine)
    assert driver.activation_queries == [], "♣ 不触发【讨乱】"
    assert Timing.PHASE_PLAY_START not in [
        record.timing for record in turn if record.kind == "timing"
    ], "没被终止 ⇒ 乐不思蜀照常生效（跳过出牌阶段）"


# ---------------------------------------------------------------------------
# 势击：观看窗 → 弃红牌 → 摸等量
# ---------------------------------------------------------------------------


def test_shiji_opens_a_view_window_then_discards_every_red_card_and_draws_that_many() -> None:
    target_hand = (RED_A, BLACK_A, HEART)
    used = {*target_hand, INDULGENCE[0]}
    deck = tuple(index for index in range(len(PACK.deck.cards)) if index not in used)[:6]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4, hand=()), SeatSpec(hp=4, hand=target_hand)],
        deck=deck,
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=1)
    engine.grant_skill(0, SHIJI)
    driver = _Driver()
    players = [driver, PassPlayer()]
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 0,
            "targets": (1,),
            "card": None,
            "channel": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 1,
            "nature": DamageNature.FIRE,
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    for _ in range(4_000):
        if engine.finished or not engine.stack:
            break
        if engine.pending is None:
            engine._step()
            continue
        query = engine.pending
        engine.submit(players[query.actor].respond(query))

    assert len(driver.views) == 1, "开一次观看窗"
    view = driver.views[0]
    assert view.revealed, "观看窗把目标整副手牌授予应答者"
    assert len(view.legal_actions) == 1, "观看窗只有一个「观看完毕」按钮"
    assert view.legal_actions[0].choice == "shiji:ok"
    reds = {cid for cid in target_hand if color_of_suit(PACK.deck.cards[cid].suit) is Color.RED}
    for card_id in reds:
        assert locate(engine.state, card_id) == ZoneRef(Zone.DISCARD), "红牌全部被弃置"
    assert len(engine.state.player(0).hand) == len(reds), "摸等量张"


def test_shiji_is_not_offered_for_normal_damage() -> None:
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4), SeatSpec(hp=4, hand=(BLACK_A,))],
        deck=tuple(i for i in range(len(PACK.deck.cards)) if i not in {BLACK_A})[:6],
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=1)
    engine.grant_skill(0, SHIJI)
    driver = _Driver()
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 0,
            "targets": (1,),
            "card": None,
            "channel": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 1,
            "nature": DamageNature.NORMAL,
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    _run_frame(engine, driver)
    assert driver.activation_queries == [], "非属性伤害 ⇒ 不触发"


def test_shiji_is_not_offered_when_the_target_has_no_hand_cards() -> None:
    """观看的前置条件：目标有手牌（用户 2026-12-02 Q3 的确认）。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4), SeatSpec(hp=4, hand=())],
        deck=tuple(range(6)),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=1)
    engine.grant_skill(0, SHIJI)
    driver = _Driver()
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 0,
            "targets": (1,),
            "card": None,
            "channel": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 1,
            "nature": DamageNature.THUNDER,
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    _run_frame(engine, driver)
    assert driver.activation_queries == []
    assert driver.views == []


# ---------------------------------------------------------------------------
# 整肃（huangfusong 票 03；zhujun 票 02 起任务 = 座位上的标记）
# ---------------------------------------------------------------------------


def _task(kind: str, *, source_seat: int = 0, source: str = ZHENGJUN) -> Marker:
    """造一枚整肃标记（授予者的技能 id 决定 effect 定义）。"""
    return new_marker(kind, source_seat=source_seat, source_skill_id=source)


def _one(player: Player, kind: str, **kwargs: Any) -> Marker:
    marker = _task(kind, **kwargs)
    player.markers = (marker,)
    return marker


def _suit_card(suit: Suit) -> int:
    return next(index for index, card in enumerate(PACK.deck.cards) if card.suit is suit)


def _ranks() -> list[int]:
    """牌堆里点数**互不相同**的最初三张（同点数的牌有很多张，按 rank 去重）。"""
    first_of_rank: dict[int, int] = {}
    for index, card in enumerate(PACK.deck.cards):
        if card.rank is not None:
            first_of_rank.setdefault(card.rank, index)
    return [first_of_rank[rank] for rank in sorted(first_of_rank)[:3]]


def test_zhengsu_jinjin_needs_three_strictly_increasing_ranks() -> None:
    """擂进：≥3 张且点数**严格递增**；同点 / 回退都失败。"""
    low, mid, high = _ranks()

    player = Player(seat=0, hp=4, hp_max=4)
    _one(player, ZhengsuKind.JINJIN.value)
    for card_id in (low, mid, high):
        note_use(player, PACK.deck.cards[card_id])
    assert succeeded(_one_marker(player)), "三张严格递增 ⇒ 成功"

    player = Player(seat=0, hp=4, hp_max=4)
    _one(player, ZhengsuKind.JINJIN.value)
    for card_id in (mid, low, high):
        note_use(player, PACK.deck.cards[card_id])
    assert not succeeded(_one_marker(player)), "先大后小 ⇒ 失败"

    player = Player(seat=0, hp=4, hp_max=4)
    _one(player, ZhengsuKind.JINJIN.value)
    for card_id in (low, low, mid):
        note_use(player, PACK.deck.cards[card_id])
    assert not succeeded(_one_marker(player)), "同点数不严格递增 ⇒ 失败"


def test_zhengsu_bianzhen_needs_two_cards_of_one_suit() -> None:
    spades = [i for i, c in enumerate(PACK.deck.cards) if c.suit is Suit.SPADE][:2]
    heart = _suit_card(Suit.HEART)
    player = Player(seat=0, hp=4, hp_max=4)
    _one(player, ZhengsuKind.BIANZHEN.value)
    note_use(player, PACK.deck.cards[spades[0]])
    note_use(player, PACK.deck.cards[spades[1]])
    assert succeeded(_one_marker(player)), "两张同花色 ⇒ 成功"

    player = Player(seat=0, hp=4, hp_max=4)
    _one(player, ZhengsuKind.BIANZHEN.value)
    note_use(player, PACK.deck.cards[spades[0]])
    note_use(player, PACK.deck.cards[heart])
    assert not succeeded(_one_marker(player)), "花色不同 ⇒ 失败"

    player = Player(seat=0, hp=4, hp_max=4)
    _one(player, ZhengsuKind.BIANZHEN.value)
    note_use(player, PACK.deck.cards[spades[0]])
    assert not succeeded(_one_marker(player)), "只有一张 ⇒ 失败"


def test_zhengsu_mingzhi_needs_two_discarded_cards_of_different_suits() -> None:
    spade = _suit_card(Suit.SPADE)
    heart = _suit_card(Suit.HEART)
    player = Player(seat=0, hp=4, hp_max=4)
    _one(player, ZhengsuKind.MINGZHI.value)
    note_discard(player, [PACK.deck.cards[spade], PACK.deck.cards[heart]])
    assert succeeded(_one_marker(player)), "两张不同花色 ⇒ 成功"

    player = Player(seat=0, hp=4, hp_max=4)
    _one(player, ZhengsuKind.MINGZHI.value)
    note_discard(player, [PACK.deck.cards[spade], PACK.deck.cards[spade]])
    assert not succeeded(_one_marker(player)), "两张同花色 ⇒ 失败"


def _distinct_suit_cards(suits: tuple[Suit, ...]) -> tuple[int, ...]:
    """按花色序取**互不相同**的牌 id（同一花色出现两次时取两张不同的牌）。"""
    used: set[int] = set()
    picked: list[int] = []
    for suit in suits:
        card_id = next(
            index
            for index, card in enumerate(PACK.deck.cards)
            if card.suit is suit and index not in used
        )
        used.add(card_id)
        picked.append(card_id)
    return tuple(picked)


def test_the_ordinary_discard_phase_keeps_the_mingzhi_card_count_criterion() -> None:
    """**普通弃牌阶段**的鸣止判据钉死（bug-batch-2026q6 票 08）：花色互不相同 = 张数等于花色数。

    一次弃 4 张、其中 3 种花色（两张同花色）必须失败；4 张 4 花色成功；3 张 2 花色失败。
    成功才发整肃奖励询问，失败那一支连询问都不产生。判据本身一字不改——本测试只钉住
    既有 ``succeeded`` 的 ``discarded == popcount(mask)``，防止被误改成"至少两张不同花色"。
    """
    cases: tuple[tuple[str, tuple[Suit, ...], bool], ...] = (
        ("4 张 3 花色", (Suit.SPADE, Suit.HEART, Suit.CLUB, Suit.SPADE), False),
        ("4 张 4 花色", (Suit.SPADE, Suit.HEART, Suit.CLUB, Suit.DIAMOND), True),
        ("3 张 2 花色", (Suit.SPADE, Suit.HEART, Suit.SPADE), False),
    )
    for label, suits, expected_success in cases:
        targets = _distinct_suit_cards(suits)
        # 弃牌阶段先摸 2 张、上限 4：起始手牌 = 要弃的张数 + 2 ⇒ 弃牌询问恰好要 targets 这几张。
        fillers = tuple(
            index for index in range(len(PACK.deck.cards)) if index not in targets
        )[:2]
        hand = (*targets, *fillers)
        state = build_state(
            pack=PACK,
            seats=[SeatSpec(hp=4, hand=hand), SeatSpec(hp=4)],
            deck=tuple(
                index
                for index in range(len(PACK.deck.cards))
                if index not in set(hand)
            ),
            turn_seat=0,
        )
        state.player(0).markers = (
            new_marker(
                ZhengsuKind.MINGZHI.value,
                source_seat=0,
                source_skill_id=ZHENGJUN,
            ),
        )
        engine = Engine.from_state(state, seed=1)
        discard_counts: list[int] = []
        reward_asks: list[str] = []

        class _Driver:
            def respond(self, query: Any) -> Any:
                if query.kind == QueryKind.DISCARD:
                    discard_counts.append(int(query.count))
                    return next(
                        action
                        for action in query.legal_actions
                        if isinstance(action, DiscardCards)
                        and {card.card_id for card in action.cards} == set(targets)
                    )
                if query.kind == QueryKind.PLAY_PHASE:
                    return next(
                        action
                        for action in query.legal_actions
                        if isinstance(action, EndPhase)
                    )
                if query.kind == QueryKind.SELECT_OPTION:
                    label = str(getattr(query, "skill_id", ""))
                    if label == "zhengjun:reward":
                        reward_asks.append(label)
                        return next(
                            action
                            for action in query.legal_actions
                            if isinstance(action, SelectOption)
                            and action.choice == "zhengjun:draw_two"
                        )
                    if label == "zhengjun:give":
                        return next(
                            action
                            for action in query.legal_actions
                            if isinstance(action, Pass)
                        )
                for action in query.legal_actions:
                    if isinstance(action, Pass):
                        return action
                return query.legal_actions[0]

        run_turns(engine, [_Driver(), PassPlayer()], turns=1)

        assert discard_counts == [len(targets)], (
            f"{label}：弃牌阶段只发一次、要弃 {len(targets)} 张：{discard_counts}"
        )
        assert reward_asks == (["zhengjun:reward"] if expected_success else []), (
            f"{label}：成功才发奖励询问；实得 {reward_asks}"
        )


def test_a_virtual_card_counts_but_does_not_break_the_rank_chain() -> None:
    """用户 2026-12-02：「虚拟牌不会破坏整肃的变阵 / 擂进」。

    4 → 纯虚拟（无点数无花色）→ 6：虚拟牌**计入张数**，但不参与点数比较（旧写法
    `card.rank or 0` 会把它当 0 点，于是「4 → 虚拟 → 6」被判成打断）。
    """
    low, mid, high = _ranks()
    state = build_state(pack=PACK, seats=[SeatSpec(hp=4), SeatSpec(hp=4)])
    virtual = pure_virtual_card(state, "fire_slash")
    assert virtual.rank is None and virtual.suit is None

    player = Player(seat=0, hp=4, hp_max=4)
    _one(player, ZhengsuKind.JINJIN.value)
    note_use(player, PACK.deck.cards[low])
    note_use(player, virtual)
    note_use(player, PACK.deck.cards[high])
    marker = _one_marker(player)
    assert succeeded(marker), "虚拟牌不打断严格递增"
    assert marker.payload & 0xFF == 3, "虚拟牌照常计入「使用过 N 张」"


def test_markers_from_two_granters_allow_different_kinds_only() -> None:
    """同一种整肃不能重复挂（用户：「不能选择同一个整肃选项」）。"""
    player = Player(seat=0, hp=4, hp_max=4)
    player.markers = (
        _task(ZhengsuKind.JINJIN.value),
        _task(ZhengsuKind.JINJIN.value, source_seat=1, source=HOUFENG),
    )
    assert available_kinds(player) == (
        ZhengsuKind.BIANZHEN.value,
        ZhengsuKind.MINGZHI.value,
    ), "已挂的那一项从选项池里剔除（两个授予者都一样）"

    player = Player(seat=0, hp=4, hp_max=4)
    _one(player, ZhengsuKind.JINJIN.value)
    assert available_kinds(player) == (
        ZhengsuKind.BIANZHEN.value,
        ZhengsuKind.MINGZHI.value,
    )
    player.markers = (
        _task(ZhengsuKind.JINJIN.value),
        _task(ZhengsuKind.BIANZHEN.value, source_seat=1, source=HOUFENG),
    )
    assert available_kinds(player) == (ZhengsuKind.MINGZHI.value,)
    player.markers = (
        _task(ZhengsuKind.JINJIN.value),
        _task(ZhengsuKind.BIANZHEN.value, source_seat=1, source=HOUFENG),
        _task(ZhengsuKind.MINGZHI.value, source_seat=1, source=HOUFENG),
    )
    assert available_kinds(player) == (), "三项都挂上了 ⇒ 第四项不存在"


def _one_marker(player: Player) -> Marker:
    markers = zhengsu_markers(player)
    assert len(markers) == 1, f"应当恰好一枚整肃标记：{markers}"
    return markers[0]


# ---------------------------------------------------------------------------
# 整军（授予）/ 厚俸（授予 + 结算）：标记 + 两条标记自身效果
# ---------------------------------------------------------------------------


def test_zhengjun_offers_the_three_tasks_at_the_play_phase_start() -> None:
    """【整军】：出牌阶段开始时问一次，选项闭集 = 三项整肃；选中即挂一枚标记。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4, hero="huangfusong"), SeatSpec(hp=4)],
        deck=tuple(range(6, 20)),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    driver = _ZhengsuDriver(pick=(ZhengsuKind.JINJIN.value,))
    run_queries(
        engine,
        [driver, PassPlayer()],
        lambda e: bool(zhengsu_markers(e.state.player(0))),
    )

    marker = _one_marker(engine.state.player(0))
    assert marker.name == ZHENGSU_LABELS[ZhengsuKind.JINJIN.value]
    assert marker.source_seat == 0 and marker.source_skill_id == ZHENGJUN
    assert marker.effect == ZHENGJUN_MARK, "任务 = 整军的标记自身效果"
    assert marker.description == ZHENGSU_DESCRIPTIONS[ZhengsuKind.JINJIN.value]


def test_houfeng_lets_zhujun_choose_the_kind_and_excludes_the_taken_one() -> None:
    """【厚俸】：出牌阶段开始时问一次，**应答者是朱儁**；选项池剔除受赠者已有的那一项。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4), SeatSpec(hp=4, hero="zhujun")],
        deck=tuple(range(6, 20)),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    # 座位 0 已经有「整肃-擂进」（另一个授予者给的）——厚俸不能选同一项。
    state.player(0).markers = (_task(ZhengsuKind.JINJIN.value),)
    engine = Engine.from_state(state, seed=1)
    driver = _ZhengsuDriver(pick=(ZhengsuKind.BIANZHEN.value,))
    # 厚俸的**应答者是朱儁**（座位 1）⇒ 脚本必须给在座位 1 上。
    run_queries(
        engine,
        [PassPlayer(), driver],
        lambda e: bool(
            [m for m in e.state.player(0).markers if m.effect == HOUFENG_MARK]
        ),
    )

    assert driver.option_queries, "厚俸的选项步真的问了"
    asked = driver.option_queries[-1]
    assert str(asked.skill_id).endswith("houfeng:choice"), asked.skill_id
    assert asked.actor == 1, "选整肃的人是朱儁（不是受赠者皇甫嵩）"
    assert asked.options == (
        ZhengsuKind.BIANZHEN.value,
        ZhengsuKind.MINGZHI.value,
    ), "皇甫嵩已有擂进 ⇒ 只剩两项"
    houfeng = [m for m in engine.state.player(0).markers if m.effect == HOUFENG_MARK]
    assert len(houfeng) == 1, "厚俸给**受赠者**挂一枚标记"
    assert houfeng[0].source_seat == 1 and houfeng[0].source_skill_id == HOUFENG
    assert zhengsu_markers(engine.state.player(1)) == (), "授予者朱儁身上没有"


def test_two_markers_on_one_seat_can_be_ordered_and_both_settle() -> None:
    """两枚标记都成功 ⇒ 同一时机出一张「先结哪一条」的面（无 Pass），选完另一条自动跑。

    次序按用户给的算例：先整军 ⇒ ① 自领二选一 → ② 可以给别人一次 → 然后厚俸自动：
    ③ 持有者二选一 → ④ 朱儁二选一。四条询问的**座位序**因此是 [0, 0, 0, 1, 0, 1]。
    """
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4), SeatSpec(hp=4)],
        deck=tuple(range(6, 30)),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    state.player(0).markers = (
        _succeeded_task(ZhengsuKind.BIANZHEN.value),
        _succeeded_task(ZhengsuKind.MINGZHI.value, source_seat=1, source=HOUFENG),
    )
    engine = Engine.from_state(state, seed=1)
    driver = _ZhengsuDriver(order_face=True)

    run_queries(engine, [driver, driver], lambda e: not zhengsu_markers(e.state.player(0)))

    assert len(driver.order_faces) == 1, "两条强制段在同一时机 ⇒ 出一张顺序面"
    face = driver.order_faces[0]
    assert {str(action.skill_id) for action in face.legal_actions} == {
        ZHENGJUN_MARK,
        HOUFENG_MARK,
    }, "面里的两条 = 两条标记自身效果"
    assert not any(isinstance(action, Pass) for action in face.legal_actions), (
        "两条都不可放弃 ⇒ 面里没有 Pass（必须选一条）"
    )
    assert driver.reward_order == [
        "zhengjun:reward",
        "zhengjun:give",
        "zhengjun:others",
        "zhengjun:other_reward",
        "houfeng:reward",
        "houfeng:granter_reward",
    ], f"自领 → 给别人 → 厚俸（持有者先、朱儁后）：{driver.reward_order}"
    assert zhengsu_markers(engine.state.player(0)) == (), "两条标记都结算掉了"


def test_only_the_succeeded_marker_pays_out() -> None:
    """一条失败 ⇒ **不出面**、不派发失败的那条；只有成功的那条发奖。

    用户 2026-12-02 第 6 条 + 第 1 窗的口径：每一项各自判成败，成功的那一项发它授予者的
    奖励（失败那一条只是标记，不派发）。
    """
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4), SeatSpec(hp=4)],
        deck=tuple(range(6, 30)),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    state.player(0).markers = (
        _task(ZhengsuKind.BIANZHEN.value),  # 一张牌都没用 ⇒ 注定失败
        _succeeded_task(ZhengsuKind.MINGZHI.value, source_seat=1, source=HOUFENG),
    )
    engine = Engine.from_state(state, seed=1)
    driver = _ZhengsuDriver()

    run_queries(engine, [driver, driver], lambda e: not zhengsu_markers(e.state.player(0)))

    assert driver.order_faces == [], "只有一条强制段 ⇒ 不问、直接跑"
    assert driver.reward_order == ["houfeng:reward", "houfeng:granter_reward"]
    assert zhengsu_markers(engine.state.player(0)) == (), "回合末 / 结算后两条都清"


def test_a_failed_task_clears_its_badge_before_any_reward_is_paid() -> None:
    """**失败即清**（用户 2026-12-02 第 1 窗）：「不满足条件」的那一枚当场清掉，不等回合末。

    构造 = 一条失败（整军：一张牌都没用）+ 一条成功（厚俸）；断言取**第一笔奖励询问挂起
    的那一刻**：失败的「整肃-变阵」已经不在了、成功的「整肃-鸣止」还在（它就是这一步的
    来由）。同时钉住"清扫段是簿记段"：成功那条仍然是**唯一强制段**，所以**不出面**。
    """
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4), SeatSpec(hp=4)],
        deck=tuple(range(6, 30)),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    state.player(0).markers = (
        _task(ZhengsuKind.BIANZHEN.value),
        _succeeded_task(ZhengsuKind.MINGZHI.value, source_seat=1, source=HOUFENG),
    )
    engine = Engine.from_state(state, seed=1)
    seen: list[tuple[str, ...]] = []

    class _Recorder(_ZhengsuDriver):
        def respond(self, query: Any):
            if str(getattr(query, "kind", "")) == "SELECT_OPTION":
                seen.append(
                    tuple(marker.name for marker in zhengsu_markers(engine.state.player(0)))
                )
            return super().respond(query)

    recorder = _Recorder()
    run_queries(
        engine,
        [recorder, recorder],
        lambda e: not zhengsu_markers(e.state.player(0)),
    )

    assert seen, "厚俸的奖励询问真的发生了"
    assert seen[0] == (ZHENGSU_LABELS[ZhengsuKind.MINGZHI.value],), (
        f"失败的那一枚在**第一笔奖励之前**就清掉了；第一笔奖励挂起时还在的只有成功的"
        f"那一条，实得 {seen[0]}"
    )
    assert recorder.order_faces == [], "失败的一条没有候选 ⇒ 只剩唯一强制段 ⇒ 不出顺序面"
    assert recorder.reward_order == ["houfeng:reward", "houfeng:granter_reward"]


def test_a_task_with_no_future_loses_its_badge_immediately() -> None:
    """「使用牌后判定消失」（用户 2026-12-02 第 2 窗）：不可能成功 ⇒ 当场判定、当场不显示。

    用户的例子：选变阵 → 用 1 张 ♥（还在）→ 用一张虚拟牌（还在）→ 用一张 ♠（立刻消失）。
    判据是 :func:`impossible`（只读标记 payload），故它随每次使用 / 弃置后的投影现算——
    引擎不需要新的写点，**标记本身不清**（它仍是授予者那条效果的载体）。
    """
    from sgs.skills.zhengsu import impossible

    hearts = [i for i, c in enumerate(PACK.deck.cards) if c.suit is Suit.HEART]
    spade = _suit_card(Suit.SPADE)
    player = Player(seat=0, hp=4, hp_max=4)
    _one(player, ZhengsuKind.BIANZHEN.value)
    note_use(player, PACK.deck.cards[hearts[0]])
    assert not impossible(_one_marker(player)), "一张 ♥ 还成立"
    note_use(player, pure_virtual_card(build_state(pack=PACK, seats=[SeatSpec(hp=4)]), "fire_slash"))
    assert not impossible(_one_marker(player)), "虚拟牌不参与花色比较 ⇒ 仍成立"
    note_use(player, PACK.deck.cards[spade])
    assert impossible(_one_marker(player)), "第二张不同花色 ⇒ 当场不可能"

    # 擂进：点数链一断就不可能（4 → 虚拟 → 6 仍成立；再来一个更小的点数即断）。
    low, mid, high = _ranks()
    player = Player(seat=0, hp=4, hp_max=4)
    _one(player, ZhengsuKind.JINJIN.value)
    note_use(player, PACK.deck.cards[low])
    assert not impossible(_one_marker(player))
    note_use(player, PACK.deck.cards[high])
    assert not impossible(_one_marker(player))
    note_use(player, PACK.deck.cards[mid])
    assert impossible(_one_marker(player)), "先大后小 ⇒ 当场不可能"

    # 鸣止：弃置出现重复花色即不可能。
    player = Player(seat=0, hp=4, hp_max=4)
    _one(player, ZhengsuKind.MINGZHI.value)
    note_discard(player, [PACK.deck.cards[spade]])
    assert not impossible(_one_marker(player))
    note_discard(player, [PACK.deck.cards[spade]])
    assert impossible(_one_marker(player)), "两张同花色 ⇒ 当场不可能"


def test_the_turn_end_clears_every_zhengsu_marker() -> None:
    """回合末一律清掉剩余的整肃标记（失败的 / 没结算到的）。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4), SeatSpec(hp=4)],
        deck=tuple(range(6, 30)),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    state.player(0).markers = (_task(ZhengsuKind.JINJIN.value),)
    engine = Engine.from_state(state, seed=1)
    _run_turn(engine, _ZhengsuDriver())

    assert zhengsu_markers(engine.state.player(0)) == (), "回合末清空"


def _succeeded_task(
    kind: str, *, source_seat: int = 0, source: str = ZHENGJUN
) -> Marker:
    """一枚**已经成功**的整肃标记（变阵 = 两张同花色；鸣止 = 两张异花色弃置）。"""
    player = Player(seat=0, hp=4, hp_max=4)
    player.markers = (_task(kind, source_seat=source_seat, source=source),)
    if kind == ZhengsuKind.BIANZHEN.value:
        spades = [i for i, c in enumerate(PACK.deck.cards) if c.suit is Suit.SPADE][:2]
        for card_id in spades:
            note_use(player, PACK.deck.cards[card_id])
    elif kind == ZhengsuKind.MINGZHI.value:
        note_discard(
            player,
            [
                PACK.deck.cards[_suit_card(Suit.SPADE)],
                PACK.deck.cards[_suit_card(Suit.HEART)],
            ],
        )
    else:  # pragma: no cover - 本文件只用变阵 / 鸣止
        raise AssertionError(kind)
    marker = _one_marker(player)
    assert succeeded(marker), "构造出来的任务必须真的成功"
    return marker


class _ZhengsuDriver:
    """答整肃的询问：顺序面选整军 / 奖励一律「摸两张牌」/ 给别人选座位 1。"""

    def __init__(
        self, *, pick: tuple[str, ...] = (), order_face: bool = False
    ) -> None:
        self.pick = pick
        self.order_face = order_face
        self.option_queries: list[Any] = []
        self.order_faces: list[Any] = []
        self.reward_order: list[str] = []

    def respond(self, query: Any):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "PLAY_PHASE":
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        if kind == "SKILL_ACTIVATION":
            picks = [
                action
                for action in query.legal_actions
                if isinstance(action, ActivateSkill)
            ]
            if len(picks) >= 2:
                self.order_faces.append(query)
                return next(
                    action
                    for action in picks
                    if action.skill_id in (ZHENGJUN_MARK, ZHENGJUN)
                )
            if picks:
                return picks[0]
            return next(a for a in query.legal_actions if isinstance(a, Pass))
        if kind == "SELECT_OPTION":
            self.option_queries.append(query)
            label = str(query.skill_id or "")
            self.reward_order.append(label)
            choice = self._choice_for(label, query)
            if choice is not None:
                return next(
                    action
                    for action in query.legal_actions
                    if isinstance(action, SelectOption) and action.choice == choice
                )
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
            return query.legal_actions[0]
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]

    def _choice_for(self, label: str, query: Any) -> str | None:
        offered = {
            action.choice
            for action in query.legal_actions
            if isinstance(action, SelectOption)
        }
        if label.endswith(":give"):
            return "zhengjun:give" if "zhengjun:give" in offered else None
        if label.endswith(":others"):
            return "seat:1" if "seat:1" in offered else None
        if label.endswith(":reward") or label.endswith(":other_reward") or label.endswith(
            ":granter_reward"
        ):
            return "zhengjun:draw_two" if "zhengjun:draw_two" in offered else None
        for choice in self.pick:
            if choice in offered:
                return choice
        return None


# ---------------------------------------------------------------------------
# 佯解（zhujun 票 01）：拼点 → **没赢**才可以令另一名其他角色使用火【杀】
# ---------------------------------------------------------------------------


def _high_low_cards() -> tuple[int, int]:
    """牌堆里点数最高 / 最低的两张（拼点必分胜负，且不依赖随机）。"""
    order = sorted(range(len(PACK.deck.cards)), key=lambda cid: PACK.deck.cards[cid].rank)
    return order[-1], order[0]


def _same_rank_cards() -> tuple[int, int]:
    """两张**同点数**的牌（平点：双方都没赢）。"""
    seen: dict[int, int] = {}
    for index, card in enumerate(PACK.deck.cards):
        if card.rank is None:
            continue
        if card.rank in seen:
            return seen[card.rank], index
        seen[card.rank] = index
    raise AssertionError("标准 108 张里找不到同点数的两张")


def _yanjie_state(
    hand0: tuple[int, ...], hand1: tuple[int, ...], hand2: tuple[int, ...] = ()
):
    """四座（身份局没有 3 人档）：0 = 朱儁、1 = 拼点对象 A、2 = B、3 = 够不着 A 的第四人。"""
    used = (*hand0, *hand1, *hand2)
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=4, hand=hand0, hero="zhujun", identity=Identity.LORD),
            SeatSpec(hp=4, hand=hand1, identity=Identity.REBEL),
            SeatSpec(hp=4, hand=hand2, identity=Identity.REBEL),
            SeatSpec(hp=4, identity=Identity.REBEL),
        ],
        deck=tuple(cid for cid in range(len(PACK.deck.cards)) if cid not in used),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4, first_seat=0),
    )


class _YanjieDriver:
    """发动一次【佯解】：选拼点对象 → 拼点选牌（``want``）→ 确认 / 选 B。"""

    def __init__(
        self,
        *,
        target: int = 1,
        want: int | None = None,
        take_slash: bool = True,
        user: int = 2,
    ) -> None:
        self.target = target
        self.want = want
        self.take_slash = take_slash
        self.user = user
        self.activations = 0
        self.slash_queries: list[Any] = []
        self.user_queries: list[Any] = []

    def respond(self, query: Any):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "PLAY_PHASE":
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == YANJIE:
                    self.activations += 1
                    return action
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        if kind == "SELECT_OPTION":
            label = str(query.skill_id or "")
            if label.endswith("yanjie:seat"):
                wanted = f"seat:{self.target}"
            elif label.endswith("yanjie:user"):
                self.user_queries.append(query)
                wanted = f"seat:{self.user}"
            elif label.endswith("yanjie:slash"):
                self.slash_queries.append(query)
                wanted = YANJIE_SLASH
            else:
                wanted = None
            if wanted is not None:
                for action in query.legal_actions:
                    if isinstance(action, SelectOption) and action.choice == wanted:
                        return action
            if label.endswith("yanjie:slash") and not self.take_slash:
                return next(a for a in query.legal_actions if isinstance(a, Pass))
            return _decline(query)
        if kind == "SELECT_CARDS":
            for action in query.legal_actions:
                if not isinstance(action, SelectCards):
                    continue
                slot = query.slots[action.picks[0]]
                card_id = None if slot.card is None else slot.card.card_id
                if self.want is None or card_id == self.want:
                    return action
            return _decline(query)
        return _decline(query)


def _decline(query: Any):
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    return query.legal_actions[0]


def test_yanjie_pindian_loses_then_another_character_uses_a_fire_slash() -> None:
    """没赢（输）⇒ 确认后选 B：B 视为对 A 使用一张火【杀】，伤害来源 = B。"""
    high, low = _high_low_cards()
    state = _yanjie_state((low,), (high,), (high,))
    engine = Engine.from_state(state, seed=1)
    driver = _YanjieDriver(want=low)

    run_queries(
        engine,
        [driver, PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: e.state.player(1).hp < 4,
    )

    assert driver.activations == 1, "【佯解】从出牌阶段真的发动了"
    assert len(driver.slash_queries) == 1, "没赢 ⇒ 问一次「可以」"
    assert tuple(driver.slash_queries[0].options) == (YANJIE_SLASH,)
    assert len(driver.user_queries) == 1, "选令谁使用火【杀】"
    assert tuple(driver.user_queries[0].options) == ("seat:2",), "B 池排除朱儁与拼点对象"
    assert engine.state.player(1).hp == 3, "A 吃 1 点伤害"
    assert engine.state.player(0).hp == 4, "朱儁没有受伤"


def test_yanjie_needs_a_hand_card_target() -> None:
    """没有「其他 + 存活 + 有手牌」的角色 ⇒ 候选不出现（零动作）。

    朱儁自己会在摸牌阶段摸两张（够拼点），但**别人手里都是空的** ⇒ 没有合法拼点对象。
    """
    state = _yanjie_state((), (), ())
    engine = Engine.from_state(state, seed=1)
    driver = _YanjieDriver()

    run_queries(
        engine,
        [driver, PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: e.state.turn_seat != 0,
    )

    assert driver.activations == 0


def test_yanjie_tie_counts_as_not_winning() -> None:
    """平点 = 双方都没赢 ⇒ 照样进「可以令其使用火【杀】」那一段（账本 L1343）。"""
    same_a, same_b = _same_rank_cards()
    state = _yanjie_state((same_a,), (same_b,), (same_a,))
    engine = Engine.from_state(state, seed=1)
    driver = _YanjieDriver(want=same_a)

    run_queries(
        engine,
        [driver, PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: e.state.player(1).hp < 4,
    )

    assert driver.activations == 1
    assert len(driver.slash_queries) == 1, "平点也问「可以」"
    assert engine.state.player(1).hp == 3


def test_yanjie_does_not_start_a_second_pindian_on_resume() -> None:
    """拼点帧会挂起（双方各选一张）⇒ 续跑读结果、**不重发**拼点（G7）。"""
    high, low = _high_low_cards()
    state = _yanjie_state((low,), (high,), (high,))
    engine = Engine.from_state(state, seed=1)
    driver = _YanjieDriver(want=low)

    run_queries(
        engine,
        [driver, PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: e.state.player(1).hp < 4,
    )

    pindians = [
        record
        for record in engine.records
        if record.kind == "timing"
        and record.timing is Timing.RANK_COMPARE_ON
    ]
    assert len(pindians) == 1, f"整条技能只发起一次拼点；实得 {len(pindians)} 次"


def test_yanjie_skips_the_slash_without_a_legal_user() -> None:
    """没赢但**没有任何角色**能合法对 A 使用火【杀】⇒ 那一步不问，技能到此结束（G2）。"""
    high, low = _high_low_cards()
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=4, hand=(low,), hero="zhujun"),
            SeatSpec(hp=4, hand=(high,)),
        ],
        deck=tuple(
            cid
            for cid in range(len(PACK.deck.cards))
            if cid not in (low, high)
        ),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=1)
    driver = _YanjieDriver(want=low)

    run_queries(engine, [driver, PassPlayer()], lambda e: e.state.turn_seat != 0)

    assert driver.activations == 1
    assert driver.slash_queries == [], "没有合法的 B ⇒ 连「可以」都不问"
    assert engine.state.player(1).hp == 4


# ---------------------------------------------------------------------------
# 拒降（zhujun 票 01 §2 / 04）：脱离濒死状态时 = NEAR_DEATH_AFTER + 存活
# ---------------------------------------------------------------------------


def _near_death_state(*, hp_b: int = 1, peaches: int = 2):
    slash = cards_of_type(PACK, "slash")[0]
    peach = cards_of_type(PACK, "peach")
    hand_b = tuple(peach[:peaches])
    used = {slash, *hand_b}
    return (
        build_state(
            pack=PACK,
            seats=[
                SeatSpec(hp=4, hand=(slash,), hero="zhujun"),
                SeatSpec(hp=hp_b, hand=hand_b),
            ],
            deck=tuple(cid for cid in range(len(PACK.deck.cards)) if cid not in used),
            turn_seat=0,
            rule_config=RuleConfig(player_count=2, first_seat=0),
        ),
        slash,
    )


class _JujiangDriver:
    """座位 0（朱儁）的脚本：出一次【杀】→ 被问【拒降】时按 ``take`` 应答。"""

    def __init__(self, *, take: bool = True) -> None:
        self.take = take
        self.offers: list[Any] = []
        self.slashed = False

    def respond(self, query: Any):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "PLAY_PHASE":
            if not self.slashed:
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.type == "slash":
                        self.slashed = True
                        return action
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        if kind == "SKILL_ACTIVATION":
            offers = [
                action
                for action in query.legal_actions
                if isinstance(action, ActivateSkill) and action.skill_id == JUJIANG
            ]
            if offers:
                self.offers.append(query)
                if self.take:
                    return offers[0]
            return _decline(query)
        return _decline(query)


class _RescueDriver:
    """座位 1 的脚本：前 ``rescue`` 次被问【桃】时用一张，之后一律放弃。"""

    def __init__(self, *, rescue: int = 1) -> None:
        self.rescue = rescue

    def respond(self, query: Any):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "PEACH" and self.rescue > 0:
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.type == "peach":
                    self.rescue -= 1
                    return action
            self.rescue = 0
        return _decline(query)


def test_jujiang_damages_the_rescued_character_once_per_game() -> None:
    """其他角色被救回（hp > 0）⇒ 问一次【拒降】，答发动 ⇒ 对其造成 1 点伤害。

    补刀把它再打回 0 是**新的一幕**濒死（护栏 1 的前提：外层那一幕已经 `settled`）；
    同一名死者因此只进一次 DEATH 帧（护栏 2），限定技的整局位也落了。
    """
    state, _slash = _near_death_state(hp_b=1, peaches=2)
    engine = Engine.from_state(state, seed=1)
    zhu = _JujiangDriver(take=True)
    victim = _RescueDriver(rescue=1)

    run_queries(engine, [zhu, victim], lambda e: e.finished)

    assert len(zhu.offers) == 1, "脱离濒死 ⇒ 恰好问一次【拒降】"
    assert zhu.offers[0].actor == 0, "问的是朱儁本人"
    assert not engine.state.player(1).alive, "补刀之后再被打回 0 ⇒ 无人救 ⇒ 阵亡"
    deaths = [
        record
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.DEATH_ON
    ]
    assert len(deaths) == 1, f"同一个死者只进一次 DEATH 帧；实得 {len(deaths)} 次"
    assert limited_skill_used(engine.state, 0, JUJIANG), "限定技的整局位落下了"


def test_jujiang_ignores_a_dead_dying_character() -> None:
    """没救回（hp ≤ 0）**不是**脱离濒死 ⇒ 条件不成立、连「是否发动」都不问。

    只看 `alive` 是错的：没救回的角色在这一步仍算存活（`enter_death` 在派发之后才落位）。
    """
    state, _slash = _near_death_state(hp_b=1, peaches=0)
    engine = Engine.from_state(state, seed=1)
    zhu = _JujiangDriver(take=True)

    run_queries(engine, [zhu, _RescueDriver(rescue=0)], lambda e: e.finished)

    assert zhu.offers == [], "没有「脱离」就没有【拒降】"
    assert not engine.state.player(1).alive
    assert not limited_skill_used(engine.state, 0, JUJIANG), "没发动过 ⇒ 整局位仍是假"


def test_damage_inside_a_dying_window_does_not_restart_it() -> None:
    """护栏 1（用户 2026-12-02 签；**明确偏离官方移动版**）：进行中的濒死结算不再重开。

    同一名角色已经在一幕还没收口的濒死结算里，此时再受伤 ⇒ **不压**新的 `NEAR_DEATH`
    帧、不派发「进入濒死状态」的任何时点；体力继续扣减，由同一幕收口。这一幕进了
    `near_death_after`（`settled`）之后，再受伤照常开新的濒死。
    """
    from sgs.engine.steps import life_decrease_trigger_near_death

    state, _slash = _near_death_state(hp_b=1, peaches=0)
    state.player(1).hp = 0  # 已经是"体力 ≤ 0"的那一幕
    engine = Engine.from_state(state, seed=1)
    outer = engine.push_frame(
        FrameKind.NEAR_DEATH,
        {"target": 1, "dying": True, "damage_source": 0},
        timing=Timing.NEAR_DEATH_ENTER,
    )
    depth = len(engine.stack.frames)
    frame = engine.push_frame(
        FrameKind.LIFE_DECREASE,
        {"target": 1, "dying": True, "amount": 1, "source": 0},
        timing=Timing.LIFE_DECREASE_ON,
    )
    life_decrease_trigger_near_death(engine, frame)
    assert len(engine.stack.frames) == depth + 1, "同一幕还没收口 ⇒ 不再压新的濒死帧"

    outer.data["settled"] = True
    life_decrease_trigger_near_death(engine, frame)
    assert len(engine.stack.frames) == depth + 2, "收口之后照常开新的濒死结算"


def test_a_death_inside_the_near_death_after_hook_happens_once() -> None:
    """护栏 2：濒死结算结束后的钩子（拒降）把人打死时，外层**不得**再进一次 DEATH。

    断言 = `DEATH_ON` 只派发一次、死亡计数（`_deaths_pending`）由那一次 DEATH 帧自己收口；
    没有「目标仍活着」的闸，外层会在 `alive=False` 时再压一帧 DEATH，死亡奖惩 / 胜负判定
    会跑两遍。
    """
    state, _slash = _near_death_state(hp_b=1, peaches=2)
    engine = Engine.from_state(state, seed=1)
    zhu = _JujiangDriver(take=True)
    victim = _RescueDriver(rescue=1)

    run_queries(engine, [zhu, victim], lambda e: e.finished)

    deaths = [
        record
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.DEATH_ON
    ]
    assert len(deaths) == 1, f"同一死者只进一次 DEATH 帧；实得 {len(deaths)} 次"
    # 两幕濒死都被真的派发过（新的一幕不是被护栏 1 吞掉的那一幕）。
    enters = [
        record
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.NEAR_DEATH_ENTER
    ]
    assert len(enters) == 2, f"拒降的补刀开的是**新的一幕**濒死；实得 {len(enters)} 次"

# ---------------------------------------------------------------------------
# 始计篇-严包·神姜维（shiji-yan-shenjiangwei 票 01；用户 2026-12-04 签 Q1–Q13）
#
# 星魂（A 族，声明住 `active.py`）/ 天涛（锁定阶段体）/ 神霈（濒死限定技）/ ☆回天（两条
# 帧外钩子）。用户裁定逐条落在断言里：
#
# - **Q1B**：展示的五张由**目标**从「手牌 ∪ 牌堆顶」里逐张选；**次序 = 手牌从左到右 →
#   牌堆顶从上到下**（用户 2026-12-04 修订，原 Q2"按选择顺序"作废）；
# - **Q3 / Q12=A**：用【杀】不判距离 / 攻击范围，其余目标合法性照判（不在池里那张跳过）；
# - **Q4 / Q5 / Q10**：不计次数、按 id 定位（不建标签）、展示的记录主体 = 技能持有者；
# - **Q6**：神霈不能电自己；**Q7 / L2**：天涛的失体力 = 弃了牌且没有【杀】（弃 0 张不失）；
# - **Q8 / 用户注意 ③**：回天的死亡由回天自己派发（失效 / 失去 ⇒ 不死）。
# ---------------------------------------------------------------------------

XINGHUN = "hero.shen_jiangwei.xinghun"

SLASH_1, SLASH_2 = cards_of_type(PACK, "slash")[:2]
DODGE_1, DODGE_2, DODGE_3 = cards_of_type(PACK, "dodge")[:3]
PEACH_1, PEACH_2 = cards_of_type(PACK, "peach")[:2]

_FIXED_CARDS = {
    SLASH_1,
    SLASH_2,
    DODGE_1,
    DODGE_2,
    DODGE_3,
    PEACH_1,
    PEACH_2,
    INDULGENCE[0],  # 天涛用例把它放进判定区：不能再出现在牌堆里（同 id 两处 = 牌守恒破了）
}
DRAW_FILLERS = tuple(
    cid for cid in range(len(PACK.deck.cards)) if cid not in _FIXED_CARDS
)[:2]
"""摸牌阶段会摸走的两张（人为局面从回合开始跑）：只要不是上面固定的那几张。"""

_DECK_REST = tuple(
    cid
    for cid in range(len(PACK.deck.cards))
    if cid not in _FIXED_CARDS and cid not in DRAW_FILLERS
)


def _deck(*top: int) -> tuple[int, ...]:
    """牌堆：摸牌用的两张在最上，其后是 ``top``（星魂要看的五张），再其余按数据表序。"""
    fixed = {*DRAW_FILLERS, *top}
    return (*DRAW_FILLERS, *top, *(cid for cid in _DECK_REST if cid not in fixed))


class _Minimal:
    """最小合法应答：结束阶段 / 放弃 / 候选第一条。"""

    def respond(self, query: Any):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "PLAY_PHASE":
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


class _XinghunOwner(_Minimal):
    """座位 0（神姜维）：发动【星魂】、答两行排列、点目标；其余最小应答。"""

    def __init__(self, *, order=None, seat_index: int = 0) -> None:
        self.order = order
        self.seat_index = seat_index
        self.activated = False
        self.arranges = 0
        self.seat_options: list[tuple[str, ...]] = []

    def respond(self, query: Any):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "PLAY_PHASE":
            if not self.activated:
                for action in query.legal_actions:
                    if isinstance(action, ActivateSkill) and action.skill_id == XINGHUN:
                        self.activated = True
                        return action
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        if kind == "ARRANGE":
            self.arranges += 1
            count = len(query.revealed)
            order = tuple(range(count)) if self.order is None else tuple(self.order)
            return ArrangeCards(order=order, split=5, answers_seq=query.seq)
        if kind == "SELECT_OPTION":
            choices = tuple(
                str(a.choice) for a in query.legal_actions if isinstance(a, SelectOption)
            )
            seats = tuple(choice for choice in choices if choice.startswith("seat:"))
            if seats:
                self.seat_options.append(seats)
                pick = seats[min(self.seat_index, len(seats) - 1)]
                for action in query.legal_actions:
                    if isinstance(action, SelectOption) and action.choice == pick:
                        return action
        return super().respond(query)


class _XinghunTarget(_Minimal):
    """座位 1（被令展示的目标）：逐张选 5 张（按 ``picks`` 的位置序）。"""

    def __init__(self, picks: tuple[int, ...] = (0, 0, 0, 0, 0)) -> None:
        self.picks = picks
        self.card_queries: list[Any] = []

    def respond(self, query: Any):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "SELECT_CARDS":
            self.card_queries.append(query)
            index = self.picks[min(len(self.card_queries) - 1, len(self.picks) - 1)]
            for action in query.legal_actions:
                if isinstance(action, SelectCards) and action.picks == (index,):
                    return action
            raise AssertionError(
                f"面里没有位置 {index}：{[a.picks for a in query.legal_actions]}"
            )
        return super().respond(query)


def _xinghun_state(
    *,
    hand: tuple[int, ...] = (),
    top: tuple[int, ...] = (),
    others: int = 1,
    other_heroes: tuple[str | None, ...] | None = None,
    other_hands: tuple[tuple[int, ...], ...] | None = None,
    hp_seats: tuple[int, ...] | None = None,
):
    """神姜维（座位 0）的出牌阶段局面：牌堆顶 ``top`` 五张、手牌 ``hand``。

    人为局面从**回合开始**跑 ⇒ 摸牌阶段先摸走 :data:`DRAW_FILLERS` 两张，
    故实际手牌 = ``hand`` + 那两张、实际牌堆顶 = ``top``。
    """
    heroes = other_heroes or (None,) * others
    hands = other_hands or ((),) * others
    hps = hp_seats or (4,) * others
    seats = [SeatSpec(hand=hand, hero="shen_jiangwei")]
    seats += [
        SeatSpec(hand=hands[index], hero=heroes[index], hp=hps[index])
        for index in range(others)
    ]
    return build_state(pack=PACK, seats=seats, deck=_deck(*top), turn_seat=0)


def _skill_popped(engine: Engine) -> bool:
    """一次 ``SKILL`` 帧已经出栈（星魂这一次发动全部结算完）。"""
    return any(
        record.kind == "frame"
        and record.op == "pop"
        and record.frame_kind is FrameKind.SKILL
        for record in engine.records
    )


def _reveals(engine: Engine) -> list[int]:
    """展示的牌 id（按 ``show`` 的先后摊平：每条 show 带它那一区的**全部**牌）。

    shan-shenzhaoyun bug2 起同一批展示不是一张一条——读法必须摊平 ``record.cards``，
    不能只看 ``cards[0]``（那会在"一次全展示"之后漏掉同一条里的其余牌）。
    """
    return [
        card.card_id
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "show"
        for card in record.cards
    ]


def _use_moves(engine: Engine) -> list[int]:
    """``USE`` 原因、从**任意区域**出发的搬牌 = 这一次实际用出的实体牌（星魂的【杀】）。

    bug-batch-2026q5 票 01 把统计面从 ``HAND/DECK`` 扩到**七区**：展示之后牌可能被搬到
    别处（八卦阵判定牌进弃牌堆 / 别人获得 / 置于武将牌上），星魂按 id 现查、从**当时所在
    区域**用出去——只统计 HAND/DECK 会把这类成功使用看成"没用"。来源区是 ``PROCESSING``
    的 ``USE`` 移动是**这一张的收尾**（处理区 → 弃牌堆），不算一次新的使用，故排除。
    """
    return [card_id for card_id, _ in _use_sources(engine)]


def _use_sources(engine: Engine) -> list[tuple[int, ZoneRef]]:
    """每次使用的``(牌 id, 来源区)``：来源区在七区之内、且不是处理区（那是收尾那一条）。"""
    return [
        (record.cards[0].card_id, record.from_zone)
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is MoveReason.USE
        and record.from_zone.zone is not Zone.PROCESSING
    ]


def test_xinghun_is_not_offered_without_another_living_character() -> None:
    """没有其它存活角色 ⇒ `offers` 不产出候选（技能按钮不可点；S4 的双保险）。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="shen_jiangwei"), SeatSpec(alive=False)],
        deck=tuple(range(len(PACK.deck.cards))),
        turn_seat=0,
    )
    actions = legal_actions_for(state, 0, QueryKind.PLAY_PHASE, answers_seq=1)
    assert not [
        action
        for action in actions
        if isinstance(action, ActivateSkill) and action.skill_id == XINGHUN
    ], "唯一的其它角色已阵亡 ⇒ 【星魂】不进候选"


def test_xinghun_ends_in_a_draw_when_both_decks_are_short() -> None:
    """牌堆 + 弃牌堆合计不足 5 ⇒ `need_deck_cards` 判平局：不发排列、不提问（R9）。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="shen_jiangwei"), SeatSpec()],
        deck=(PEACH_1, PEACH_2, DODGE_1, DODGE_2),  # 摸 2 后只剩 2，弃牌堆为空
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    owner = _XinghunOwner()
    target = _XinghunTarget()

    run_queries(engine, [owner, target], lambda e: e.finished)

    assert engine.finished, "两堆合计不足 5 ⇒ 平局收局"
    assert owner.arranges == 0, "平局不发排列询问"
    assert not target.card_queries, "平局也不发目标五问"
    ends = [record for record in engine.records if record.kind == "game_end"]
    assert ends and ends[-1].result == "draw" and ends[-1].reason == "both_decks_empty"


def test_xinghun_swaps_hand_and_deck_top_in_the_arranged_order() -> None:
    """两行交换：上排 5 张回牌堆顶（**顺序 = 答案里的顺序**）、下排里的牌堆牌进手牌。"""
    top = (SLASH_1, SLASH_2, DODGE_2, DODGE_3, PEACH_1)
    state = _xinghun_state(hand=(DODGE_1,), top=top)
    engine = Engine.from_state(state, seed=1)
    owner = _XinghunOwner()
    owner.order = (4, 1, 2, 3, 5, 0, 6, 7)  # 面 = top(5) + 手牌(DODGE_1, filler, filler)
    target = _XinghunTarget()

    run_queries(
        engine,
        [owner, target],
        lambda e: e.pending is not None and e.pending.kind == QueryKind.SELECT_OPTION.value,
    )

    assert owner.arranges == 1, "先答一次两行排列"
    top_after = tuple(engine.state.deck[:5])
    assert top_after == (PEACH_1, SLASH_2, DODGE_2, DODGE_3, DODGE_1), (
        f"上排顺序 = 答案顺序；实得 {top_after}"
    )
    assert SLASH_1 in engine.state.player(0).hand, "下排里的那张牌堆牌进了手牌"


def test_xinghun_can_arrange_without_swapping() -> None:
    """恒等答案合法（「任意张」含 0 张）：牌堆顶与手牌原样不动。"""
    top = (SLASH_1, SLASH_2, DODGE_2, DODGE_3, PEACH_1)
    state = _xinghun_state(hand=(DODGE_1,), top=top)
    engine = Engine.from_state(state, seed=1)
    owner = _XinghunOwner()
    target = _XinghunTarget()

    run_queries(
        engine,
        [owner, target],
        lambda e: e.pending is not None and e.pending.kind == QueryKind.SELECT_OPTION.value,
    )
    assert tuple(engine.state.deck[:5]) == top
    assert sorted(engine.state.player(0).hand) == sorted((DODGE_1, *DRAW_FILLERS))


def test_xinghun_target_pool_excludes_the_owner() -> None:
    """选目标那一步的候选只有**其它**存活座位（Q1B：选牌的是目标，不是神姜维）。"""
    state = _xinghun_state(top=(SLASH_1, SLASH_2, DODGE_2, DODGE_3, PEACH_1), others=3)
    engine = Engine.from_state(state, seed=1)
    owner = _XinghunOwner()
    players = [owner, _XinghunTarget(), _Minimal(), _Minimal()]

    run_queries(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.SELECT_OPTION.value,
    )
    query = engine.pending
    assert query.actor == 0, "这一问问的是技能持有者"
    options = tuple(
        str(action.choice)
        for action in query.legal_actions
        if isinstance(action, SelectOption)
    )
    assert options == ("seat:1", "seat:2", "seat:3"), (
        f"目标池 = 其它三名存活角色（不含自己）；实得 {options}"
    )


def test_xinghun_reveals_in_position_order_then_uses_its_slashes() -> None:
    """核心语义（用户 2026-12-04 修订）：展示 / 使用的次序 = **手牌从左到右 → 牌堆顶从上到下**。

    目标那五次点选**只决定选哪五张**，不决定次序（原 Q2"按目标的选牌顺序"作废）。
    本条刻意让「点选先后」与「位置序」不同：第一问先点**牌堆**槽、之后四问取手牌
    ⇒ 点选序是"牌堆牌在最前"，而展示序必须把**全部手牌排在前**、牌堆牌排在后。

    Q10：展示的**记录主体 = 技能持有者**；Q4：这次使用**不计次数**；Q5：同一张【杀】只用一次。
    """
    top = (DODGE_2, DODGE_3, PEACH_1, PEACH_2, _DECK_REST[0])
    state = _xinghun_state(hand=(SLASH_1, SLASH_2), top=top)
    engine = Engine.from_state(state, seed=1)
    owner = _XinghunOwner()
    # 面 = 手牌槽（在前）+ 牌堆槽（在后）：第 1 问点位置 4 = **牌堆第一张**，
    # 后四问把 4 张手牌全取走（含两张【杀】）⇒ 两组来源都覆盖到。
    target = _XinghunTarget(picks=(4, 0, 0, 0, 0))
    players = [owner, target]

    run_queries(engine, players, lambda e: e.finished or _skill_popped(e))

    reveals = _reveals(engine)
    assert len(reveals) == 5, f"展示恰好 5 张；实得 {reveals}"
    shows = [
        record
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "show"
    ]
    assert len(shows) == 2, (
        "「展示你的手牌与牌堆顶共计五张牌」没写依次 ⇒ 每区一条 show（手牌 + 牌堆顶），"
        f"不是五条；实得 {[(s.from_zone, len(s.cards)) for s in shows]}"
    )
    assert [record.from_zone for record in shows] == [
        ZoneRef(Zone.HAND, 0),
        ZoneRef(Zone.DECK),
    ], "按来源区分组：手牌那条在前（首次出现序）"
    assert [len(record.cards) for record in shows] == [4, 1], "每条带齐该区的全部牌"
    assert len(target.card_queries) == 5, "目标被问了 5 次（每次一张）"
    assert all(
        record.seat == 0
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "show"
    ), "Q10：展示的记录主体 = 技能持有者（座位 0）"

    # 摸牌后手牌 = [SLASH_1, SLASH_2, *DRAW_FILLERS]（摸到的两张按序追加在手牌尾）——
    # 这就是「从左到右」的手牌序；牌堆顶 = `top`（从上到下）。
    assert reveals[:4] == [SLASH_1, SLASH_2, *DRAW_FILLERS], (
        f"手牌那四张按**手牌序**排在前面：实得 {reveals}"
    )
    assert reveals[4] in top, f"牌堆牌排在最后：实得 {reveals}"
    assert target.card_queries[0].slots[4].ref.zone is Zone.DECK, (
        "构造前提：第 1 个被点选的是**牌堆**槽（所以上面的次序证明是真重排，不是巧合）"
    )

    used = _use_moves(engine)
    expected = [card_id for card_id in reveals if card_id in (SLASH_1, SLASH_2)]
    assert len(expected) == 2, f"构造局面里应当选中两张【杀】；实得展示序 = {reveals}"
    assert used == expected, (
        f"【杀】按**展示序（位置序）**逐张使用：展示序 = {reveals}、实得使用序 = {used}"
    )
    assert engine.state.player(0).card_use_counts.get("slash", 0) == 0, (
        "Q4：星魂用【杀】**不计次数**（本回合已用【杀】仍为 0）"
    )


def test_xinghun_reveals_but_uses_nothing_without_slashes() -> None:
    """五张里一张【杀】都没有 ⇒ 只展示、不用（G2）。"""
    state = _xinghun_state(
        hand=(DODGE_1, DODGE_2),
        top=(DODGE_3, PEACH_1, PEACH_2, *_DECK_REST[:2]),
    )
    engine = Engine.from_state(state, seed=1)
    owner = _XinghunOwner()
    target = _XinghunTarget()
    players = [owner, target]

    run_queries(engine, players, lambda e: e.finished or _skill_popped(e))

    assert len(_reveals(engine)) == 5
    assert not _use_moves(engine), "没有【杀】⇒ 一次使用都没有"


def test_xinghun_skips_a_slash_the_target_is_not_legal_for() -> None:
    """Q12=A：不判距离 / 攻击范围，但**其余目标合法性照判** ⇒ 空城的目标打不出去、该张跳过。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH_1, SLASH_2), hero="shen_jiangwei"),
            # 诸葛亮、无手牌 ⇒ 空城：不能成为【杀】的目标（Q12=A 的那一档）。
            SeatSpec(hand=(), hero="zhugeliang"),
        ],
        deck=_deck(DODGE_1, DODGE_2, DODGE_3, PEACH_1, PEACH_2),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    owner = _XinghunOwner()
    target = _XinghunTarget(picks=(0, 0, 0, 0, 0))
    players = [owner, target]

    run_queries(engine, players, lambda e: e.finished or _skill_popped(e))

    assert len(_reveals(engine)) == 5, "展示照常（五张都亮）"
    assert not _use_moves(engine), "空城的目标不在【杀】的合法池里 ⇒ 每一张都跳过"
    assert engine.state.player(1).hp == 4, "一笔伤害都没有"


def test_xinghun_stops_using_slashes_when_the_target_dies() -> None:
    """目标在**使用途中**阵亡 ⇒ 余下的【杀】不再使用（R7）。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH_1, SLASH_2), hero="shen_jiangwei"),
            SeatSpec(hand=(), hp=1),  # 一张【杀】就死
        ],
        deck=_deck(DODGE_1, DODGE_2, DODGE_3, PEACH_1, PEACH_2),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    owner = _XinghunOwner()
    target = _XinghunTarget(picks=(0, 0, 0, 0, 0))
    players = [owner, target]

    run_queries(engine, players, lambda e: e.finished or _skill_popped(e))

    used = _use_moves(engine)
    assert len(used) == 1, f"第一张【杀】致死后余下的不再使用；实得 {used}"
    assert not engine.state.player(1).alive, "目标确实阵亡（构造局面没有【桃】）"


# ---- 票 01 区域回归：展示之后牌被搬走，仍从**当时所在区域**用出去 -----------------


EIGHT_DIAGRAMS = cards_of_type(PACK, "eight_diagrams")[0]
JIE_QIANXUN = "hero.jie_luxun.qianxun"
"""【谦逊】：已登记的放置类技能，用它把牌放上武将牌（`test_hero_card_zone` 的同款构造）。"""


def _region_state(*, hand: tuple[int, ...], top: tuple[int, ...], equip: tuple[int, ...] = ()):
    """同 :func:`_xinghun_state`，但把装备区 / 八卦阵从牌堆里摘掉（它装在别人身上）。"""
    fixed = {*DRAW_FILLERS, *top, *equip}
    deck = (*DRAW_FILLERS, *top, *(cid for cid in _DECK_REST if cid not in fixed))
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=hand, hero="shen_jiangwei"),
            SeatSpec(hand=(), equip=equip),
        ],
        deck=deck,
        turn_seat=0,
    )


class _BaguaTarget(_Minimal):
    """座位 1：在【闪】窗口发动【八卦阵】``uses`` 次，其余最小应答。"""

    def __init__(self, *, uses: int = 1) -> None:
        self.uses = uses
        self.activations = 0

    def respond(self, query: Any):
        for action in query.legal_actions:
            if isinstance(action, ActivateSkill) and action.skill_id == "equip.eight_diagrams":
                if self.activations < self.uses:
                    self.activations += 1
                    return action
        return super().respond(query)


def _first_slash_in_flight(engine: Engine) -> bool:
    """停在第一条【杀】的【闪】询问上：恰好一条使用已发出，且正等人应答。"""
    return len(_use_moves(engine)) == 1 and engine.pending is not None


def test_xinghun_still_uses_a_slash_a_judgment_sent_to_the_discard_pile() -> None:
    """票 01 回归（用户条目 11a）：第二张【杀】被【八卦阵】判定进弃牌堆后仍**从 discard 使用**。

    展示的五张里，牌堆顶第一张就是第二张【杀】。第一张【杀】结算时目标发动【八卦阵】，
    判定牌正是那张【杀】——判定牌生效后进弃牌堆 ⇒ 轮到它时它已不在牌堆顶。星魂按 **id**
    现查七区（`locate`），于是从弃牌堆把它用出去（第二次不再发动八卦阵 ⇒ 这一发命中）。
    """
    top = (SLASH_2, DODGE_1, DODGE_2, DODGE_3, PEACH_1)
    state = _region_state(hand=(SLASH_1,), top=top, equip=(EIGHT_DIAGRAMS,))
    engine = Engine.from_state(state, seed=1)
    owner = _XinghunOwner()
    target = _BaguaTarget(uses=1)

    run_queries(engine, [owner, target], lambda e: e.finished or _skill_popped(e))

    assert target.activations == 1, "构造前提：目标只发动一次【八卦阵】"
    judges = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is MoveReason.JUDGE
        and record.cards[0].card_id == SLASH_2
        and record.to_zone.zone is Zone.DISCARD
    ]
    assert judges, f"构造前提：第二张【杀】先被当判定牌进了弃牌堆；实得 {_use_moves(engine)}"
    assert len(_reveals(engine)) == 5
    assert _use_sources(engine) == [
        (SLASH_1, ZoneRef(Zone.HAND, 0)),
        (SLASH_2, ZoneRef(Zone.DISCARD)),
    ], "第二张【杀】从**弃牌堆**用出去（不是从牌堆顶）"
    assert engine.state.player(1).hp == 3, "第二发没有再被八卦阵挡下 ⇒ 真打出并命中"


def test_xinghun_still_uses_a_slash_another_seat_holds() -> None:
    """票 01 区域回归 ②：展示之后那张【杀】**被别人获得**（现在在座位 1 的手牌里）。

    挂起在第一条【杀】的【闪】询问上时手动把第二张【杀】送给座位 1（模拟"被获得"）：
    七区之外的移动本来就是自由的，星魂按 id 现查 ⇒ 从**座位 1 的手牌**用出去。
    """
    top = (SLASH_2, DODGE_1, DODGE_2, DODGE_3, PEACH_1)
    state = _region_state(hand=(SLASH_1,), top=top)
    engine = Engine.from_state(state, seed=1)
    owner = _XinghunOwner()
    target = _Minimal()

    run_queries(engine, [owner, target], _first_slash_in_flight)
    engine.move_in_frame(
        None,
        state.refs((SLASH_2,)),
        to_zone=ZoneRef(Zone.HAND, 1),
        reason=MoveReason.PUT,
        owner=1,
        actor=1,
    )
    assert locate(state, SLASH_2) == ZoneRef(Zone.HAND, 1), "构造：牌已经在别人手里"

    run_queries(engine, [owner, target], lambda e: e.finished or _skill_popped(e))

    assert (SLASH_2, ZoneRef(Zone.HAND, 1)) in _use_sources(engine), (
        f"从座位 1 的手牌用出去；实得 {_use_sources(engine)}"
    )
    assert engine.state.player(1).hp < 4, "这一发真的结算了"


def test_xinghun_still_uses_a_slash_that_moved_onto_a_hero_card() -> None:
    """票 01 区域回归 ③：展示之后那张【杀】被**置于武将牌上** ⇒ 从 ``Zone.HERO`` 用出去。

    武将牌上的牌是真区域（``ZoneRef(Zone.HERO, 座位, 技能实例)``）；用**已登记**的放置
    类技能（【谦逊】）经唯一写入口 ``Engine.place_on_hero_card`` 放上去，故这条回归走的是
    真实原语，不是裸改 state。
    """
    top = (SLASH_2, DODGE_1, DODGE_2, DODGE_3, PEACH_1)
    state = _region_state(hand=(SLASH_1,), top=top)
    engine = Engine.from_state(state, seed=1)
    owner = _XinghunOwner()
    target = _Minimal()

    run_queries(engine, [owner, target], _first_slash_in_flight)
    engine.place_on_hero_card(
        None, owner=1, skill_id=JIE_QIANXUN, holder=1, cards=state.refs((SLASH_2,))
    )
    hero_ref = locate(state, SLASH_2)
    assert hero_ref.zone is Zone.HERO and hero_ref.seat == 1, "构造：牌已经在座位 1 的武将牌上"

    run_queries(engine, [owner, target], lambda e: e.finished or _skill_popped(e))

    assert (SLASH_2, hero_ref) in _use_sources(engine), (
        f"从武将牌上用出去；实得 {_use_sources(engine)}"
    )
    assert engine.state.player(1).hp < 4, "这一发真的结算了"


def test_xinghun_skips_a_slash_that_is_no_longer_in_any_zone() -> None:
    """票 01 兜底：牌从**七区都查不到**时跳过这一张、继续下一张，不整段抛错。

    构造：挂起在第一条【杀】的【闪】询问上时把第二张【杀】从牌堆里抹掉（人为破坏牌守恒
    ——七区都查不到只可能来自这种构造）。旧代码的裸 ``locate`` 会在这里抛 ``ValueError``，
    整段星魂炸掉；新代码与"目标不在池里"同一个跳过出口。
    """
    top = (SLASH_2, DODGE_1, DODGE_2, DODGE_3, PEACH_1)
    state = _region_state(hand=(SLASH_1,), top=top)
    engine = Engine.from_state(state, seed=1)
    owner = _XinghunOwner()
    target = _Minimal()

    run_queries(engine, [owner, target], _first_slash_in_flight)
    state.deck.remove(SLASH_2)
    with pytest.raises(ValueError):
        locate(state, SLASH_2)

    run_queries(engine, [owner, target], lambda e: e.finished or _skill_popped(e))

    assert _use_moves(engine) == [SLASH_1], "查不到的那一张被跳过，技能正常收尾"
    assert _skill_popped(engine)
    assert engine.state.player(1).hp == 3, "没有任何一张牌凭空被使用"


# ---- 天涛（锁定阶段体：三区恒可选 → 弃自己整区 → 逐座弃一张 → 逐人失体力）-----------


class _TiantaoDriver(_Minimal):
    """座位 0（神姜维）：选区域、**一次点齐**座位（按 ``seats`` 的次序）、逐座选一张。

    票 13 起座位段是**一次** ``SELECT_OPTIONS``（``ordered=True``）：答案的次序就是
    ``seats`` 的次序（= 玩家点击序），效果按它逐座弃牌 / 失体力。
    """

    def __init__(self, *, zone: str, seats: tuple[int, ...] = (1,), picks=(0,)) -> None:
        self.zone = zone
        self.seats = seats
        self.picks = picks
        self.zone_queries: list[Any] = []
        self.seat_queries: list[Any] = []
        self.card_queries: list[Any] = []

    def respond(self, query: Any):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "SELECT_OPTION":
            choices = tuple(
                str(action.choice)
                for action in query.legal_actions
                if isinstance(action, SelectOption)
            )
            if self.zone in choices:
                self.zone_queries.append(query)
                for action in query.legal_actions:
                    if isinstance(action, SelectOption) and action.choice == self.zone:
                        return action
        if kind == "SELECT_OPTIONS":
            # 座位多选面（一次选齐）：按剧本的次序拼 ``seat:N``——这正是**点击序**，
            # 引擎原样收下（形状谓词只查集合），效果按它结算。
            self.seat_queries.append(query)
            if self.seats:
                return SelectOptions(
                    choices=tuple(f"seat:{seat}" for seat in self.seats),
                    answers_seq=query.seq,
                )
            return query.legal_actions[0]
        if kind == "SELECT_CARDS":
            self.card_queries.append(query)
            index = self.picks[min(len(self.card_queries) - 1, len(self.picks) - 1)]
            for action in query.legal_actions:
                if isinstance(action, SelectCards) and action.picks == (index,):
                    return action
            raise AssertionError(f"面里没有位置 {index}")
        return super().respond(query)


def _tiantao_engine(seats: list[SeatSpec], *, turn_seat: int = 0) -> Engine:
    return Engine.from_state(
        build_state(
            pack=PACK,
            seats=seats,
            # 牌堆顶给**没被任何手牌占用**的几张（`_deck` 的固定牌一张都不能重复出现）。
            deck=_deck(*_DECK_REST[:5]),
            turn_seat=turn_seat,
        ),
        seed=1,
    )


def _run_to_turn_end(engine: Engine, players: list[Any]) -> Engine:
    """跑到座位 0 这一回合的 ``TURN_END``（天涛在它之前、结束阶段结算完）。"""
    return run_queries(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.TURN_END
            for record in e.records
        ),
    )


def test_tiantao_offers_the_three_regions_even_when_they_are_empty() -> None:
    """三区**恒可选**（用户注意 ②）：自己的该区空着也照样能选；O1 的"不置灰"。"""
    engine = _tiantao_engine(
        [SeatSpec(hero="shen_jiangwei"), SeatSpec(), SeatSpec()]
    )
    owner = _TiantaoDriver(zone=TIANTAO_EQUIP)
    _run_to_turn_end(engine, [owner, _Minimal(), _Minimal()])

    assert len(owner.zone_queries) == 1, "结束阶段恰好问一次区域"
    options = tuple(
        str(action.choice)
        for action in owner.zone_queries[0].legal_actions
        if isinstance(action, SelectOption)
    )
    assert options == (TIANTAO_HAND, TIANTAO_EQUIP, TIANTAO_JUDGE), (
        f"三项恒可选、顺序固定；实得 {options}"
    )


def test_tiantao_skips_when_no_one_else_has_cards() -> None:
    """目标池空 ⇒ 整段"然后"跳过（不询问）；谁的区都空 ⇒ 弃 0 张、无人失体力。"""
    engine = _tiantao_engine(
        [SeatSpec(hero="shen_jiangwei"), SeatSpec(), SeatSpec()]
    )
    owner = _TiantaoDriver(zone=TIANTAO_EQUIP)
    _run_to_turn_end(engine, [owner, _Minimal(), _Minimal()])

    assert not owner.seat_queries, "池空 ⇒ 连座位询问都不发"
    assert [player.hp for player in engine.state.players] == [4, 4, 4], (
        "弃 0 张不失体力（L2：弃了牌且没有【杀】才失）"
    )


def test_tiantao_discards_both_sides_and_only_the_non_slash_losers() -> None:
    """自己弃整区（含【杀】⇒ 不失）→ 逐座弃一张 → 只让"弃了非【杀】牌"的人失 1 点。"""
    engine = _tiantao_engine(
        [
            SeatSpec(hand=(SLASH_1, DODGE_1), hero="shen_jiangwei"),
            SeatSpec(hand=(DODGE_2,)),
            SeatSpec(hand=(SLASH_2,)),
        ]
    )
    owner = _TiantaoDriver(zone=TIANTAO_HAND, seats=(1, 2))
    _run_to_turn_end(engine, [owner, _Minimal(), _Minimal()])

    assert len(owner.zone_queries) == 1 and len(owner.seat_queries) == 1, (
        "票 13：座位一次选齐（一问），不再是逐座发问"
    )
    assert len(owner.card_queries) == 2, "每名被选中的角色各问一次"
    assert engine.state.player(0).hand == [], "自己的整个手牌区被弃光"
    assert engine.state.player(1).hand == [] and engine.state.player(2).hand == []
    # 自己弃的牌里有【杀】⇒ 不失；座位 1 弃的是【闪】⇒ 失 1；座位 2 弃的是【杀】⇒ 不失。
    assert [player.hp for player in engine.state.players] == [4, 3, 4]


def test_tiantao_does_not_cost_health_when_own_region_is_empty() -> None:
    """自己的该区为空（弃 0 张）⇒ **不失体力**（L2 / 偏离 OL 文本的那一处）。"""
    engine = _tiantao_engine(
        [
            SeatSpec(hero="shen_jiangwei"),
            SeatSpec(judge=(INDULGENCE[0],)),
            SeatSpec(),
        ]
    )
    owner = _TiantaoDriver(zone=TIANTAO_JUDGE, seats=(1,))
    _run_to_turn_end(engine, [owner, _Minimal(), _Minimal()])

    assert engine.state.player(1).judge == [], "判定区那张【乐不思蜀】被弃置"
    assert engine.state.player(0).hp == 4, "自己弃 0 张 ⇒ 不失体力"
    assert engine.state.player(1).hp == 3, "目标弃的是非【杀】牌 ⇒ 失 1 点"


def test_tiantao_loses_no_health_when_a_slash_was_discarded() -> None:
    """失体力判据 = "弃了牌且没有【杀】"：弃到的正好是【杀】⇒ 不失。"""
    engine = _tiantao_engine(
        [
            SeatSpec(hand=(SLASH_2,), hero="shen_jiangwei"),  # 自己的整区里有【杀】⇒ 不失
            SeatSpec(hand=(SLASH_1, DODGE_1)),
        ]
    )
    owner = _TiantaoDriver(zone=TIANTAO_HAND, seats=(1,))
    _run_to_turn_end(engine, [owner, _Minimal()])

    # 座位 1 的手牌是隐藏面（盲挑）：位置 0 的两张里挑到的那张决定了结果——
    # 把两次都钉住：一张【杀】/ 一张【闪】⇒ 两种结果必须与"弃到的那张"一致。
    discarded = [
        record.cards[0].card_id
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is MoveReason.DISCARD
        and record.from_zone.seat == 1
    ]
    assert len(discarded) == 1, "座位 1 恰好被弃一张"
    expected = 4 if discarded[0] == SLASH_1 else 3
    assert engine.state.player(1).hp == expected, (
        f"弃到【杀】不失、弃到非【杀】失 1（弃的是 {discarded[0]}）"
    )
    assert engine.state.player(0).hp == 4, "自己弃的牌里有【杀】⇒ 不失"


def test_tiantao_asks_the_whole_pool_once_and_keeps_the_click_order() -> None:
    """票 13：座位段只发**一条** ``SELECT_OPTIONS``，下限 1、上限 = 池大小、不给「放弃」。

    答案按**点击序**（``ordered=True``）：``(2, 1)`` ⇒ 弃牌与失体力都按 2 → 1 结算。
    用户 R14 推翻 2026-11-09「不保留点击序」的旧裁定（见 ``decisions.md``）。
    """
    engine = _tiantao_engine(
        [
            SeatSpec(hero="shen_jiangwei"),
            SeatSpec(hand=(DODGE_1,)),
            SeatSpec(hand=(DODGE_2,)),
        ]
    )
    owner = _TiantaoDriver(zone=TIANTAO_HAND, seats=(2, 1))
    _run_to_turn_end(engine, [owner, _Minimal(), _Minimal()])

    assert len(owner.seat_queries) == 1, "一问选齐（不再是逐座发问）"
    query = owner.seat_queries[0]
    assert query.kind == QueryKind.SELECT_OPTIONS
    assert query.ordered is True, "次序即语义：界面按点击序提交"
    assert not [action for action in query.legal_actions if isinstance(action, Pass)], (
        "至少 1 名 ⇒ 不给「放弃」"
    )
    assert (query.min_selected, query.max_selected) == (1, 2), "下限 1、上限 = 池大小（可全选）"

    discarded = [
        record.from_zone.seat
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is MoveReason.DISCARD
        and record.from_zone.seat not in (None, 0)
    ]
    assert discarded == [2, 1], f"弃牌按点击序 2 → 1；实得 {discarded}"
    hp_order = [
        record.seat
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "hp_change"
    ]
    assert [seat for seat in hp_order if seat != 0] == [2, 1], (
        f"失体力也按点击序 2 → 1；实得 {hp_order}"
    )


# ---- 神霈（进入濒死时：回复 X → 雷电 X → 获得回天）-------------------------------


class _ShenpeiDriver(_Minimal):
    """座位 1（神姜维）：答【神霈】的发动与目标步。"""

    def __init__(self, *, take: bool = True) -> None:
        self.take = take
        self.offers: list[Any] = []
        self.seat_options: list[tuple[str, ...]] = []

    def respond(self, query: Any):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "SKILL_ACTIVATION":
            offers = [
                action
                for action in query.legal_actions
                if isinstance(action, ActivateSkill) and action.skill_id == SHENPEI
            ]
            if offers:
                self.offers.append(query)
                if self.take:
                    return offers[0]
        if kind == "SELECT_OPTION":
            seats = tuple(
                str(action.choice)
                for action in query.legal_actions
                if isinstance(action, SelectOption)
                and str(action.choice).startswith("seat:")
            )
            if seats:
                self.seat_options.append(seats)
                for action in query.legal_actions:
                    if isinstance(action, SelectOption) and str(action.choice) == seats[0]:
                        return action
        return super().respond(query)


class _SlashAt(_Minimal):
    """座位 0（攻击者）：出一次【杀】打**指定座位**，其余最小应答。"""

    def __init__(self, target: int) -> None:
        self.target = target
        self.hit = False

    def respond(self, query: Any):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "PLAY_PHASE" and not self.hit:
            for action in query.legal_actions:
                if (
                    isinstance(action, UseCard)
                    and action.card.type == "slash"
                    and self.target in action.targets
                ):
                    self.hit = True
                    return action
        return super().respond(query)


class _AttackOnce(_Minimal):
    """座位 0（攻击者）：出一次【杀】打座位 1，其余最小应答。"""

    def __init__(self) -> None:
        self.hit = False

    def respond(self, query: Any):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "PLAY_PHASE" and not self.hit:
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.type == "slash":
                    self.hit = True
                    return action
        return super().respond(query)


def _shenpei_engine(*, hp: int = 1, others_alive: bool = True) -> Engine:
    """座位 0 持【杀】、座位 1 = 神姜维（hp = ``hp``）：一次【杀】把神姜维打进濒死。"""
    seats = [
        SeatSpec(hand=(SLASH_1,)),
        SeatSpec(hp=hp, hp_max=4, hero="shen_jiangwei"),
    ]
    if not others_alive:
        seats.append(SeatSpec(alive=False))
    return Engine.from_state(
        build_state(
            pack=PACK,
            seats=seats,
            deck=_deck(*_DECK_REST[:5]),
            turn_seat=0,
            rule_config=RuleConfig(player_count=2, first_seat=0),
        ),
        seed=1,
    )


def _run_until_shenpei_done(engine: Engine, players: list[Any]) -> Engine:
    """跑到【神霈】整段走完（授予【回天】= 最后一步）或终局。"""

    def done(e: Engine) -> bool:
        return e.finished or HUITIAN in e.state.player(1).granted_skills

    for _ in range(6_000):
        if done(engine):
            return engine
        if engine.pending is None:
            engine._step()
            if engine.finished:
                return engine
            continue
        query = engine.pending
        engine.submit(players[query.actor].respond(query))
    raise AssertionError("步数上限内没有走完濒死")


def test_shenpei_counts_the_entry_recovers_and_grants_huitian() -> None:
    """X = 本局进入濒死的次数（含这次）：第一次濒死 X = 1 ⇒ 回复 1、雷电 1、获得回天。"""
    engine = _shenpei_engine(hp=1)
    shenpei = _ShenpeiDriver()
    _run_until_shenpei_done(engine, [_AttackOnce(), shenpei])

    assert len(shenpei.offers) == 1, "进入濒死时问一次「是否发动」"
    assert engine.state.player(1).near_death_entries == 1, "簿记段先跑（X 已含这一次）"
    assert engine.state.player(1).hp == 1, "回复 X = 1 点（从 0 回到 1）"
    assert engine.state.player(0).hp == 3, "对一名其它角色造成 1 点雷电伤害"
    assert HUITIAN in engine.state.player(1).granted_skills, "并获得技能「回天」"
    assert limited_skill_used(engine.state, 1, SHENPEI), "限定技的整局位落下"


def test_shenpei_thunder_damage_has_no_channel_card() -> None:
    """神霈的伤害是**技能直接造成**的：来源 = 持有者、无渠道牌、雷电属性。"""
    engine = _shenpei_engine(hp=1)
    shenpei = _ShenpeiDriver()
    _run_until_shenpei_done(engine, [_AttackOnce(), shenpei])

    damage_frames = [
        record
        for record in engine.records
        if record.kind == "frame"
        and record.op == "push"
        and record.frame_kind is FrameKind.DAMAGE
    ]
    assert damage_frames, "压过 DAMAGE 帧"
    # 记录流不带帧私有字段，故用"谁的体力被改了"读结算结果：座位 0 掉 1 点（无额外来源）。
    assert engine.state.player(0).hp == 3


def test_shenpei_cannot_pick_itself() -> None:
    """Q6=A：伤害目标是**一名其它角色** ⇒ 候选里没有自己。"""
    engine = _shenpei_engine(hp=1)
    shenpei = _ShenpeiDriver()
    _run_until_shenpei_done(engine, [_AttackOnce(), shenpei])

    assert shenpei.seat_options == [("seat:0",)], (
        f"只有座位 0 是「其它」角色；实得 {shenpei.seat_options}"
    )


def test_shenpei_does_not_fire_when_the_owner_is_not_the_dying_character() -> None:
    """濒死的不是持有者 ⇒ 两条钩子的条件都不成立（连「是否发动」都不问）。"""
    engine = Engine.from_state(
        build_state(
            pack=PACK,
            seats=[
                # 身份局 4 人档 = 主公 / 忠臣 / 反贼 / 反贼（构成表里允许的布局）。
                SeatSpec(hand=(SLASH_1,), hp=4, identity=Identity.LORD),
                SeatSpec(hp=1, identity=Identity.LOYALIST),  # 濒死的是它，不是神姜维
                SeatSpec(hp=4, hero="shen_jiangwei", identity=Identity.REBEL),
                SeatSpec(hp=4, identity=Identity.REBEL),
            ],
            deck=_deck(*_DECK_REST[:5]),
            turn_seat=0,
            rule_config=RuleConfig(player_count=4, first_seat=0),
        ),
        seed=1,
    )
    shenpei = _ShenpeiDriver()
    players = [_SlashAt(1), _Minimal(), shenpei, _Minimal()]
    run_queries(engine, players, lambda e: e.finished or not e.state.player(1).alive)
    assert not shenpei.offers, "濒死的不是神姜维 ⇒ 神霈不发问"
    assert all(player.near_death_entries == 0 for player in engine.state.players)


# ---- ☆回天（别人回合结束时的额外回合 + 每轮开始时的技能直接致死）------------------


class _HuitianDriver(_Minimal):
    """座位 0（神姜维）：答【回天】① 的发动；其余最小应答。"""

    def __init__(self, *, take: bool = True) -> None:
        self.take = take
        self.offers: list[Any] = []
        self.took = False

    def respond(self, query: Any):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "SKILL_ACTIVATION":
            offers = [
                action
                for action in query.legal_actions
                if isinstance(action, ActivateSkill) and action.skill_id == HUITIAN
            ]
            if offers:
                self.offers.append(query)
                if self.take:
                    self.took = True
                    return offers[0]
        if kind == "SELECT_OPTION":
            # 额外的回合里【天涛】照常发动：区域一律选**空的装备区**（弃 0 张 ⇒ 不失体力），
            # 免得它把本用例要读的体力值改掉。
            for action in query.legal_actions:
                if isinstance(action, SelectOption) and action.choice == TIANTAO_EQUIP:
                    return action
        return super().respond(query)


def _huitian_engine(*, holder_hp: int = 3, turn_hp: int = 4, turn_seat: int = 1) -> Engine:
    engine = Engine.from_state(
        build_state(
            pack=PACK,
            seats=[
                SeatSpec(hero="shen_jiangwei", hp=holder_hp),
                SeatSpec(hp=turn_hp),
            ],
            deck=_deck(*_DECK_REST[:5]),
            turn_seat=turn_seat,
            rule_config=RuleConfig(player_count=2, first_seat=turn_seat),
        ),
        seed=1,
    )
    assert engine.grant_skill(0, HUITIAN), "☆ 回天由【神霈】授予：测试里直接给"
    return engine


def test_huitian_is_not_offered_on_its_own_turn_end() -> None:
    """别人的回合结束才问：自己的回合结束不提供发动（R22 的条件）。"""
    engine = _huitian_engine(turn_seat=0)
    owner = _HuitianDriver()
    _run_to_turn_end(engine, [owner, _Minimal()])
    assert not owner.offers, "自己的回合结束 ⇒ 不问"


def test_huitian_is_not_offered_when_the_turn_character_has_no_more_hp() -> None:
    """回合结束者的体力必须**大于**你：不大于 ⇒ 不问。"""
    engine = _huitian_engine(holder_hp=4, turn_hp=2)
    owner = _HuitianDriver()
    _run_to_turn_end(engine, [owner, _Minimal()])
    assert not owner.offers, "其体力不大于你 ⇒ 不问"


def test_huitian_gives_an_extra_turn_then_kills_at_the_next_round_start() -> None:
    """① 摸 1 + 额外的回合；② 下一轮开始时**发动过** ⇒ 回天自己派发死亡（无伤害、不进濒死）。"""
    engine = _huitian_engine(holder_hp=3, turn_hp=4)
    owner = _HuitianDriver()
    players = [owner, _Minimal()]

    run_queries(engine, players, lambda e: not e.state.player(0).alive or e.finished)

    assert owner.offers, "别人的回合结束、其体力大于你 ⇒ 问一次"
    assert owner.took, "AI / 脚本答了发动"
    starts = [
        record
        for record in engine.records
        if record.kind == "timing"
        and record.timing is Timing.TURN_START
        and record.actor == 0
    ]
    assert len(starts) == 2, "回天排入的**额外回合** + 座位 0 的自然回合（各落一条 TURN_START）"
    assert not engine.state.player(0).alive, "下一轮开始时死亡（技能直接致死，⇒ ② 读到了「发动过」）"
    assert engine.state.player(0).hp == 3, "不是伤害：体力值原样（pass_away 只改 alive）"
    assert not any(
        record.kind == "timing" and record.timing is Timing.NEAR_DEATH_ENTER
        for record in engine.records
    ), "技能直接致死不进濒死"


def _huitian_eight_seat_engine() -> Engine:
    """8 人身份局：座位 0 = 主公**神姜维**（测试里直接授予【回天】）。

    先手 = 主公座位 = 0，故**座位 7 是最后一个自然座位**：它一结束，自然指针就绕回本轮
    起点（座位 0）——按环位置判据正是"走满一圈、轮次 +1"的那一刻。
    """
    engine = Engine.from_state(
        build_state(
            pack=PACK,
            seats=[
                SeatSpec(hero="shen_jiangwei", hp=3, identity=Identity.LORD),
                *[SeatSpec() for _ in range(7)],
            ],
            deck=_deck(),
            turn_seat=0,
            rule_config=RuleConfig(player_count=8),
        ),
        seed=1,
    )
    return engine


def test_huitian_extra_turn_at_the_eighth_seat_stays_in_the_current_round() -> None:
    """**用户 2026-12-04 第 1 条**：八号位回合结束发动的额外回合仍属**当前轮**。

    8 人局、神姜维坐 0 号位，座位 7 是最后一个自然座位 ⇒ 它的回合结束"走满一圈"。旧口径
    当场把轮次 +1，紧接着的 ``_step_turn`` 就在**额外回合的回合开始前**派发 ``ROUND_START``
    ⇒ 回天② 在自己的额外回合里直接判死（用户实测："发动回天进入新回合，一进去就死了"）。

    新口径把轮次推进押到额外回合走完之后（``_round_advance_owed``）⇒ 额外回合正常打完，
    真正的下一轮开始、自然回合起跑之前才判死。
    """
    engine = _huitian_eight_seat_engine()
    owner = _HuitianDriver(take=False)
    players = [owner, *(_Minimal() for _ in range(7))]

    # 先走到座位 7 的回合（前面几个座位的回合结束也会问回天，这里一律放弃）。
    run_queries(engine, players, lambda e: e.state.turn_seat == 7 and not e.state.turn_extra)
    # ☆ 回天由【神霈】授予：测试里直接补上，只让座位 7 的回合结束那一次真的发动。
    assert engine.grant_skill(0, HUITIAN)
    owner.take = True

    # 座位 7 的回合结束 ⇒ 回天① 排入的额外回合接管。
    run_queries(engine, players, lambda e: e.state.turn_extra)
    assert owner.took, "座位 7 的回合结束 ⇒ 回天① 发动"
    assert engine.state.player(0).alive, "额外回合里不得死亡（ROUND_START 还没派发）"
    assert engine.state.round == 1, "额外回合仍属当前轮"
    changes = [
        (record.round, record.extra, record.seat)
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "turn_change"
    ]
    assert changes == [(1, True, 0)], f"额外回合必须带**当前**轮次：{changes}"

    # 额外回合打完 ⇒ 真正的下一轮开始 ⇒ 回天② 在自然回合的回合开始前判死。
    run_queries(engine, players, lambda e: not e.state.player(0).alive or e.finished)
    assert not engine.state.player(0).alive, "下一轮开始时死亡"
    assert engine.state.round == 2, "死亡发生在轮次 +1 之后（额外回合之后才 +1）"


def _round_start_frame() -> Any:
    from sgs.resolution import Frame

    return Frame(
        kind=FrameKind.RESOLVE,
        data={"source": None, "targets": (), "card": None},
        frame_id=0,
    )


def test_huitian_does_not_kill_when_the_skill_is_suppressed() -> None:
    """用户注意 ③：回天**失效** ⇒ 它的钩子不派发 ⇒ 不死（forced 不进 locked 的那条语义）。"""
    from sgs.skills import dispatch_timing

    engine = _huitian_engine(holder_hp=3, turn_hp=4)
    from sgs.skills.hero_yan import _mark_huitian_fired

    _mark_huitian_fired(engine.state, 0)
    assert engine.suppress_skills(0, XINGHUN), "施加一条非锁定技失效（覆盖全部非锁定武将技）"

    dispatch_timing(engine, _round_start_frame(), Timing.ROUND_START, ring=(0, 1))

    assert engine.state.player(0).alive, "回天失效 ⇒ 钩子不派发 ⇒ 不会死"


def test_huitian_does_not_kill_after_the_skill_is_lost() -> None:
    """用户注意 ③：回天**被失去**（不在身上）⇒ 钩子不派发 ⇒ 不死。"""
    from sgs.skills import dispatch_timing
    from sgs.skills.hero_yan import _mark_huitian_fired

    engine = _huitian_engine(holder_hp=3, turn_hp=4)
    _mark_huitian_fired(engine.state, 0)
    engine.state.player(0).granted_skills.remove(HUITIAN)

    dispatch_timing(engine, _round_start_frame(), Timing.ROUND_START, ring=(0, 1))

    assert engine.state.player(0).alive, "失去回天 ⇒ 没有实例 ⇒ 钩子不派发"


def test_xinghun_pick_face_pairs_the_hand_group_with_a_seatless_deck_group() -> None:
    """Q13=A 的**载荷形状**：五问的面 = 「手牌组（有座位）」+「牌堆组（无座位）」，牌面全隐藏。

    前端 `modal.js:isUnknownZoneStep` 与 `options.js:unknownSlotGroups` 只读这份载荷
    （按 `(座位, 区域)` 分组 ⇒ 画成「神姜维 手牌（牌面未知，共 h 张）」+「牌堆（…共 5 张）」），
    故这里钉住：手牌槽带座位 0、牌堆槽 `seat is None`、**两组都是隐藏槽**（`card is None`），
    且手牌组在牌堆组之前。
    """
    state = _xinghun_state(hand=(SLASH_1, SLASH_2), top=(DODGE_1, DODGE_2, DODGE_3, PEACH_1, PEACH_2))
    engine = Engine.from_state(state, seed=1)
    owner = _XinghunOwner()
    target = _XinghunTarget()
    players = [owner, target]

    run_queries(engine, players, lambda e: e.finished or _skill_popped(e))

    query = target.card_queries[0]
    refs = [(slot.ref.zone, slot.ref.seat, slot.card) for slot in query.slots]
    assert all(card is None for _zone, _seat, card in refs), "五问都是**隐藏面**（牌面对目标未知）"
    hand_refs = [item for item in refs if item[0] is Zone.HAND]
    deck_refs = [item for item in refs if item[0] is Zone.DECK]
    assert len(hand_refs) == 4, f"摸牌后手牌 4 张 ⇒ 手牌组 4 槽；实得 {refs}"
    assert len(deck_refs) == 5, f"牌堆组 5 槽；实得 {refs}"
    assert all(seat == 0 for _zone, seat, _card in hand_refs), "手牌槽带**持有者**的座位"
    assert all(seat is None for _zone, seat, _card in deck_refs), (
        "牌堆槽**没有座位**（Q13 原型：`ref = {zone:'deck', seat:null}`）"
    )
    assert refs.index(hand_refs[0]) < refs.index(deck_refs[0]), "手牌组在前、牌堆组在后"


def test_tiantao_public_zones_are_picked_on_the_table_not_in_the_hint_area() -> None:
    """装备 / 判定区 = **公开区** ⇒ `spec.seats` 非空，前端走牌桌直选（用户 2026-12-04）。

    用户实机口径：「天涛弃置判定区、装备区的牌时，不要在提示区绘制选项，要在场上直选或开一个
    弹窗」。判据住前端、只读载荷形状：`candidates.js:isPublicZonePick` 要求
    `SELECT_CARDS` ∧ `spec.seats` 非空 ∧ 槽位全是装备 / 判定区的**可见**牌 ⇒ 点目标座位上的
    那张牌即提交。手牌是隐藏面 ⇒ `seats` 留空，照旧走未知区域弹窗（`isUnknownZoneStep`）。
    """
    # ① 判定区（公开区，可见槽）⇒ 声明座位维。
    judge_engine = _tiantao_engine(
        [
            SeatSpec(hero="shen_jiangwei"),
            SeatSpec(judge=(INDULGENCE[0],)),
            SeatSpec(),
        ]
    )
    judge_driver = _TiantaoDriver(zone=TIANTAO_JUDGE, seats=(1,))
    _run_to_turn_end(judge_engine, [judge_driver, _Minimal(), _Minimal()])

    judge_query = judge_driver.card_queries[0]
    assert judge_query.spec.seats == (1,), (
        f"公开区必须声明座位维（否则前端在提示区铺选项）：{judge_query.spec.seats}"
    )
    assert {slot.ref.zone for slot in judge_query.slots} == {Zone.JUDGE}
    assert all(slot.card is not None for slot in judge_query.slots), "公开区没有隐藏槽"

    # ② 手牌（隐藏面）⇒ 不声明座位维，走未知区域弹窗。
    hand_engine = _tiantao_engine(
        [
            SeatSpec(hero="shen_jiangwei"),
            SeatSpec(hand=(DODGE_1,)),
        ]
    )
    hand_driver = _TiantaoDriver(zone=TIANTAO_HAND, seats=(1,))
    _run_to_turn_end(hand_engine, [hand_driver, _Minimal()])

    hand_query = hand_driver.card_queries[0]
    assert hand_query.spec.seats is None, (
        f"隐藏面不声明座位维（否则被当成公开区直选）：{hand_query.spec.seats}"
    )
    assert all(slot.card is None for slot in hand_query.slots), "他人手牌是隐藏槽"


def test_zhengsu_reward_asks_treat_the_cancelled_sentinel_as_a_stop() -> None:
    """窗口外阵亡的应答者 ⇒ 领奖询问返回 ``Cancelled``，整段收口（不按 Pass / 空选读）。

    `tests/test_cancelled_reads.py` 冻结的是"读完返回值之后**读没读**哨兵"；这里钉"读到之后
    怎么走"：【整军】/【厚俸】的领奖询问读到取消 ⇒ 返回 ``None``，调用方就此停当前效果段，
    不领奖、也不派生后续（dead-actor-in-flight 票 06 的口径）。
    """
    from types import SimpleNamespace

    from sgs.engine import Cancelled
    from sgs.skills.zhengsu import _ask_reward

    class Host:
        """最小替身：只实现 `_ask_reward` 用到的两个口。"""

        def ask_option(self, *args: Any, **kwargs: Any) -> object:
            return Cancelled

        def cancelled(self, value: object) -> bool:
            return value is Cancelled

    assert _ask_reward(Host(), SimpleNamespace(data={}), 0, "zhengjun:reward") is None, (
        "读到 Cancelled 必须整段收口（返回 None），不许把它当一次已接受的领奖"
    )


# ---------------------------------------------------------------------------
# 蒋钦（shiji-yan-jiangqin 票 01；用户 2026-12-23 签 Q1–Q3）
# ---------------------------------------------------------------------------

ARMOR = cards_of_type(PACK, "eight_diagrams")[0]


class _JiangqinDriver:
    """座位 0 / 1 的脚本：预发动尚义（卡 + 目标一次提交）、目标观看、拿牌。

    ``activate=False`` 的那一个（目标座位）只答「观看完毕」；其余选牌一律放弃
    （让座位 1 的【落英】/ 别的可选选牌停在「放弃」，用来测真挂起）。
    """

    def __init__(
        self,
        *,
        activate: bool = True,
        cost: int | None = None,
        target: int = 1,
        gain: int | None = None,
        use_play_cards: bool = False,
    ) -> None:
        self.activate = activate
        self.cost = cost
        self.target = target
        self.gain = gain
        self.use_play_cards = use_play_cards
        self.activations = 0
        self.views: list[Any] = []
        self.gain_queries: list[Any] = []
        self.other_selects: list[Any] = []
        self.play_queries: list[Any] = []
        self.skill_activations: list[Any] = []

    def respond(self, query: Query) -> Any:
        if query.kind == QueryKind.PLAY_PHASE:
            self.play_queries.append(query)
            if self.use_play_cards:
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.type == "crossbow":
                        return action
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.type == "slash":
                        return action
            if (
                self.activate
                and self.activations == 0
                and SHANGYI in query.preactivations
            ):
                self.activations += 1
                self.use_play_cards = False
                return ActivateSkill(
                    skill_id=SHANGYI,
                    picks=(self.cost,),
                    choices=(f"seat:{self.target}",),
                    answers_seq=query.seq,
                )
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        if query.kind == QueryKind.SELECT_OPTION and str(query.skill_id).endswith(
            ":view"
        ):
            self.views.append(query)
            return query.legal_actions[0]
        if query.kind == QueryKind.SKILL_ACTIVATION:
            self.skill_activations.append(query)
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
            return query.legal_actions[0]
        if query.kind == QueryKind.SELECT_CARDS:
            if str(query.skill_id).endswith(":gain"):
                self.gain_queries.append(query)
                for action in query.legal_actions:
                    if not isinstance(action, SelectCards):
                        continue
                    for index in action.picks:
                        slot = query.slots[index]
                        if (
                            slot.card is not None
                            and slot.card.card_id == self.gain
                        ):
                            return action
                return query.legal_actions[0]
            self.other_selects.append(query)
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def test_shangyi_views_both_hands_and_gains_one_through_a_real_query_chain_with_a_suspension() -> None:
    """尚义主链：弃牌 → 目标观看你的手牌（私有）→ 你看其手牌并拿一张。

    两处真挂起：目标座位 1 = 曹植移动版【落英】，弃掉一张♣ 时问「是否拿这张♣」；
    发动者另授界夏侯惇【清俭】，拿牌那一步再问「是否发动」——两问都选放弃，链续跑不重做。
    """
    owner_hand = (CLUB, HEART)
    target_hand = (BLACK_A, BLACK_B)
    used = {*owner_hand, *target_hand}
    deck = tuple(index for index in range(len(PACK.deck.cards)) if index not in used)[:16]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jiangqin", hand=owner_hand),
            SeatSpec(hero="caozhi_mobile", hand=target_hand),
        ],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    assert engine.grant_skill(0, JIE_QINGJIAN), "把界夏侯惇【清俭】授给发动者（拿牌挂起源）"
    owner = _JiangqinDriver(cost=CLUB, target=1, gain=BLACK_A)
    target = _JiangqinDriver(activate=False)

    _run_first_turn(engine, [owner, target])

    assert owner.activations == 1, "尚义在出牌阶段被选中一次"
    assert CLUB in engine.state.discard, "弃掉的♣ 进弃牌堆（落英放弃后仍在那里）"
    assert len(target.views) == 1, "目标座位收到一次观看窗"
    view = target.views[0]
    assert view.revealed, "观看窗把发动者的整副手牌授予目标"
    assert CLUB not in {card.card_id for card in view.revealed}, "弃掉的牌不再在手里"
    assert HEART in {card.card_id for card in view.revealed}, "发动者剩下的手牌可见"
    assert view.actor == 1, "观看窗只发给目标座位"
    assert not any(isinstance(action, Pass) for action in view.legal_actions), (
        "目标观看单选项、无 Pass（Q3）"
    )
    assert view.skill_id == f"{SHANGYI}:view"
    assert owner.views == [], "观看窗是私有的：只发给目标，不发回发动者"
    assert len(owner.gain_queries) == 1, "发动者收到一次拿牌询问"
    gain = owner.gain_queries[0]
    assert {card.card_id for card in gain.revealed} == set(target_hand), (
        "拿牌询问授予目标整副手牌"
    )
    assert len(gain.legal_actions) == len(target_hand), "目标的每一张手牌都是候选"
    assert not any(isinstance(action, Pass) for action in gain.legal_actions), (
        "拿牌必答、无 Pass（Q3）"
    )
    assert gain.spec.total == (1, 1), "恰拿一张"
    assert gain.actor == 0, "拿牌由发动者自己选"
    assert gain.skill_id == f"{SHANGYI}:gain"
    assert view.skill_id != gain.skill_id, "观看 / 拿牌两问的 skill_id 不串"
    assert BLACK_A in engine.state.player(0).hand, "拿到的牌在发动者手里"
    assert list(engine.state.player(1).hand) == [BLACK_B], "目标的牌恰恰少一张"
    assert target.other_selects, "目标座位的落英确实问过（弃牌挂起发生）"
    assert owner.skill_activations, "发动者的清俭确实问过（拿牌挂起发生）"
    assert owner.skill_activations[0].skill_id == JIE_QINGJIAN


def test_shangyi_does_not_take_the_targets_equipment() -> None:
    """拿牌只取「其手牌」：目标装备区里的牌不进候选。"""
    owner_hand = (HEART,)
    target_hand = (BLACK_A,)
    armor = ARMOR
    used = {*owner_hand, *target_hand, armor}
    deck = tuple(index for index in range(len(PACK.deck.cards)) if index not in used)[:16]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jiangqin", hand=owner_hand),
            SeatSpec(hand=target_hand, equip=(armor,)),
        ],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    owner = _JiangqinDriver(cost=HEART, target=1, gain=BLACK_A)
    target = _JiangqinDriver(activate=False)
    _run_first_turn(engine, [owner, target])

    assert armor not in engine.state.player(0).hand, "装备区的防具不被「其中一张」带走"
    assert BLACK_A in engine.state.player(0).hand, "拿的是手牌"


def _shangyi_manifest(state: Any, seat: int = 0) -> tuple[Any, ...]:
    """这个座位能翻出的尚义清单（与引擎同一对 API：候选 → 预发动清单）。"""
    actions = legal_actions_for(state, seat, QueryKind.PLAY_PHASE, answers_seq=1)
    offered = tuple(
        action.skill_id for action in actions if isinstance(action, ActivateSkill)
    )
    return tuple(preactivations_for(state, seat, offered).get(SHANGYI, ()))


def test_shangyi_is_not_offered_without_a_card_to_discard() -> None:
    """G1：没有可弃的牌（手牌 / 装备都为空的）⇒ 不翻预发动清单。"""
    no_card = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jiangqin"), SeatSpec(hand=(BLACK_A,))],
        turn_seat=0,
    )
    assert _shangyi_manifest(no_card) == (), "没有可弃的牌 ⇒ 不翻预发动清单"


def test_shangyi_is_not_offered_when_no_other_character_has_hand_cards() -> None:
    """G1：没有有手牌的其他角色 ⇒ 目标池空，offer 不产出。"""
    no_target = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jiangqin", hand=(HEART,)), SeatSpec(hand=())],
        turn_seat=0,
    )
    assert _shangyi_manifest(no_target) == (), "没有有手牌的其他角色 ⇒ 不翻"


def test_shangyi_is_offered_with_only_equipment_when_the_owner_has_no_hand_cards() -> None:
    """Q1：自己不要求有手牌——有装备可弃就能翻出两步清单。"""
    equip_only = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jiangqin", equip=(ARMOR,)),
            SeatSpec(hand=(BLACK_A,)),
        ],
        turn_seat=0,
    )
    steps = _shangyi_manifest(equip_only)
    assert [step.name for step in steps] == ["card", "seat"], "只有装备也能翻出两步清单"
    assert any(
        str(ARMOR) in option for row in steps[0].pool for option in row.options
    ), "装备作为可弃牌进入清单的卡步"


def test_shangyi_is_only_offered_in_own_play_phase() -> None:
    """A 族主动技：只在拥有者的出牌阶段候选里；别人座位不出现。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jiangqin", hand=(HEART,)),
            SeatSpec(hand=(BLACK_A,)),
        ],
        turn_seat=0,
    )
    assert _shangyi_manifest(state, seat=0), "拥有者自己的出牌阶段能翻出清单"
    assert _shangyi_manifest(state, seat=1) == (), "别的座位不出现尚义"


def test_shangyi_can_discard_an_equipment_card_and_still_shows_only_the_hand() -> None:
    """G6：代价可弃装备牌；目标观看的仍只是你的手牌（装备不露）。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jiangqin", hand=(HEART,), equip=(ARMOR,)),
            SeatSpec(hand=(BLACK_A,)),
        ],
        deck=tuple(index for index in range(len(PACK.deck.cards)) if index not in {ARMOR, HEART, BLACK_A})[:20],
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    owner = _JiangqinDriver(cost=ARMOR, target=1, gain=BLACK_A)
    target = _JiangqinDriver(activate=False)

    _run_first_turn(engine, [owner, target])

    assert ARMOR in engine.state.discard, "装备作为代价弃置"
    assert target.views, "目标收到观看窗"
    revealed = {card.card_id for card in target.views[0].revealed}
    assert HEART in revealed, "剩下的手牌可见"
    assert ARMOR not in revealed, "弃掉的装备不会出现在手牌观看面里"
    assert BLACK_A in engine.state.player(0).hand


def test_shangyi_skips_the_watch_window_when_the_owner_has_no_hand_cards() -> None:
    """Q1 的另一半：装备作代价、弃完手里没有牌 ⇒ 目标观看窗跳过，但自己仍拿一张。

    先装【诸葛连弩】、把开局摸的两张【杀】打掉（目标座位不闪），再用装备发动尚义：发动者手牌为空、
    装备区的防具进弃牌堆；目标收不到 `SELECT_OPTION` 观看窗，拿牌照常。
    """
    slashes = tuple(cards_of_type(PACK, "slash")[:2])
    crossbow = cards_of_type(PACK, "crossbow")[0]
    target_hand = (BLACK_A, BLACK_B)
    used = {ARMOR, crossbow, *target_hand, *slashes}
    rest = tuple(index for index in range(len(PACK.deck.cards)) if index not in used)[:20]
    deck = (*slashes, *rest)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jiangqin", hand=(crossbow,), equip=(ARMOR,)),
            SeatSpec(hp=4, hp_max=4, hand=target_hand),
        ],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    owner = _JiangqinDriver(cost=ARMOR, target=1, gain=BLACK_A, use_play_cards=True)
    target = _JiangqinDriver(activate=False)

    _run_first_turn(engine, [owner, target])

    assert ARMOR in engine.state.discard, "装备作为代价弃置"
    assert target.views == [], "发动者手里没有牌 ⇒ 目标观看窗跳过"
    assert len(owner.gain_queries) == 1, "拿牌询问仍在"
    assert BLACK_A in engine.state.player(0).hand
    assert BLACK_A not in engine.state.player(1).hand


def test_shangyi_is_once_per_play_phase() -> None:
    """A 族主动技每阶段一次：发动后同阶段再翻清单，尚义不再出现。"""
    owner_hand = (CLUB, HEART)
    target_hand = (BLACK_A, BLACK_B)
    used = {*owner_hand, *target_hand}
    deck = tuple(index for index in range(len(PACK.deck.cards)) if index not in used)[:16]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jiangqin", hand=owner_hand), SeatSpec(hand=target_hand)],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    owner = _JiangqinDriver(cost=CLUB, target=1, gain=BLACK_A)
    target = _JiangqinDriver(activate=False)

    _run_first_turn(engine, [owner, target])

    assert owner.play_queries, "发动者的出牌阶段询问在记录里"
    assert SHANGYI in owner.play_queries[0].preactivations
    assert all(
        SHANGYI not in query.preactivations for query in owner.play_queries[1:]
    ), "同阶段之后再翻清单，尚义不再出现"
    assert target.views and owner.gain_queries


def _cost_discard_condition(card_id: int):
    """探针只在「那张代价牌落进弃牌堆」这一步触发，不抢开局摸牌 / 别的搬牌。"""

    def condition(host: Any, frame: Any) -> bool:
        del host
        move = move_event(frame)
        if move is None:
            return False
        return any(
            step.to_zone.zone is Zone.DISCARD
            and any(card.card_id == card_id for card in step.cards)
            for step in operation_steps(move)
        )

    return condition


def _grant_move_after_probe(
    monkeypatch, probe_id: str, handler: Any, condition: Any = None
) -> str:
    """合成一个 ``MOVE_AFTER`` 探针（与 test_hero_bingshi_lusu 同法）。

    只用于模拟「弃牌挂起期间目标被清空 / 被打死」的边界面；不动被测算子。
    """
    probe = SkillDef(
        skill_id=probe_id,
        locked=False,
        carrier=CarrierKind.HERO,
        hooks=(Hook(Timing.MOVE_AFTER, handler=handler, condition=condition, forced=True),),
    )
    monkeypatch.setattr(
        catalog_module,
        "CATALOG",
        MappingProxyType({**CATALOG, probe_id: probe}),
    )
    return probe_id


def test_shangyi_skips_a_target_that_dies_during_the_cost_discard(monkeypatch) -> None:
    """G11：弃牌那一步的挂起期间目标被打死 ⇒ 目标观看与拿牌都不再发生。"""

    def kill(host, frame):
        host.state.player(1).alive = False
        return None

    probe_id = _grant_move_after_probe(
        monkeypatch,
        "test.shangyi.death_probe",
        kill,
        _cost_discard_condition(HEART),
    )
    used = {HEART, BLACK_A}
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jiangqin", hand=(HEART,)), SeatSpec(hand=(BLACK_A,))],
        deck=tuple(index for index in range(len(PACK.deck.cards)) if index not in used)[:20],
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    engine.state.player(1).granted_skills.append(probe_id)
    owner = _JiangqinDriver(cost=HEART, target=1, gain=None)
    target = _JiangqinDriver(activate=False)

    _run_first_turn(engine, [owner, target])

    assert engine.state.player(1).alive is False, "探针在弃牌那一步打死了目标"
    assert target.views == [], "死掉的目标不再收到观看窗"
    assert owner.gain_queries == [], "死掉的目标不再被拿走手牌"


def test_shangyi_rechecks_the_targets_hand_after_the_cost_discard_suspends(
    monkeypatch,
) -> None:
    """G9：弃牌挂起期间目标手牌被清空 ⇒ 拿牌段重查为空，不拿。"""
    moved: list[int] = []

    def empty_hand(host, frame):
        if moved:
            return None
        moved.append(1)
        cards = tuple(host.state.player(1).hand)
        if cards:
            host.move_in_frame(
                frame,
                host.state.refs(cards),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=1,
                actor=0,
            )
        return None

    probe_id = _grant_move_after_probe(
        monkeypatch,
        "test.shangyi.empty_hand_probe",
        empty_hand,
        _cost_discard_condition(HEART),
    )
    used = {HEART, BLACK_A}
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jiangqin", hand=(HEART,)), SeatSpec(hand=(BLACK_A,))],
        deck=tuple(index for index in range(len(PACK.deck.cards)) if index not in used)[:20],
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    engine.state.player(1).granted_skills.append(probe_id)
    owner = _JiangqinDriver(cost=HEART, target=1, gain=None)
    target = _JiangqinDriver(activate=False)

    _run_first_turn(engine, [owner, target])

    assert list(engine.state.player(1).hand) == [], "探针把目标手牌清空"
    assert BLACK_A in engine.state.discard
    assert target.views, "目标仍先观看发动者的手牌"
    assert owner.gain_queries == [], "目标手牌为空 ⇒ 拿牌段不询问、不拿"


# ---------------------------------------------------------------------------
# 俭衣：锁定技，其他角色的回合结束时取一张本回合因弃置入弃的防具牌
# ---------------------------------------------------------------------------

JIANYI_ARMOR = ARMOR
JIANYI_OTHER = cards_of_type(PACK, "slash")[0]


def _jianyi_engine(
    *,
    record: bool = True,
    turn_seat: int = 1,
    armor: int = JIANYI_ARMOR,
    in_discard: bool = True,
    record_turn: int | None = None,
):
    """座位 0 = 蒋钦；甲板上的防具牌默认在本回合因弃置入弃（记录按票面 J3 = A 直接摆）。"""
    used = {armor}
    deck = tuple(index for index in range(len(PACK.deck.cards)) if index not in used)[:16]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jiangqin"),
            SeatSpec(hand=() if in_discard else (armor,)),
        ],
        deck=deck,
        discard=(armor,) if in_discard else (),
        turn_seat=turn_seat,
    )
    engine = Engine.from_state(state, seed=1)
    if record:
        turn = int(engine.state.turn_seq) if record_turn is None else record_turn
        engine.state.player(0).jianyi_armor_entries = ((armor, True, turn),)
    return engine


def _fire(engine: Engine, timing: Timing, **data: Any) -> Any:
    from sgs.resolution import Frame

    frame = Frame(kind=None, data=dict(data))
    dispatch_timing(engine, frame, timing)
    return frame


class _JianyiDriver:
    """座位 0 的脚本：结束自己的出牌阶段；只答俭衣的选牌，其余放弃。"""

    def __init__(self, pick: int = JIANYI_ARMOR) -> None:
        self.pick = pick
        self.queries: list[Any] = []

    def respond(self, query: Query) -> Any:
        if query.kind == QueryKind.PLAY_PHASE:
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        if query.kind == QueryKind.SELECT_CARDS and query.skill_id == JIANYI:
            self.queries.append(query)
            for action in query.legal_actions:
                if not isinstance(action, SelectCards):
                    continue
                for index in action.picks:
                    slot = query.slots[index]
                    if slot.card is not None and slot.card.card_id == self.pick:
                        return action
            return query.legal_actions[0]
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


class _JianyiRival:
    """座位 1：结束出牌阶段，弃牌阶段弃掉指定的防具牌（其余最小应答）。"""

    def __init__(self, armor: int = JIANYI_ARMOR) -> None:
        self.armor = armor

    def respond(self, query: Query) -> Any:
        if query.kind == QueryKind.PLAY_PHASE:
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        if query.kind == QueryKind.DISCARD:
            for action in query.legal_actions:
                if isinstance(action, DiscardCards) and self.armor in {
                    card.card_id for card in action.cards
                }:
                    return action
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def _run_jianyi_round(
    engine: Engine, driver: _JianyiDriver, rival: Any = None
) -> None:
    """两个完整回合：座位 0（自己的回合，不触发）→ 座位 1（其他角色，回合末触发）。"""
    run_turns(engine, [driver, rival or PassPlayer()], turns=2)


def test_jianyi_takes_an_armor_card_discarded_this_turn_at_another_turns_end() -> None:
    used = {JIANYI_ARMOR, JIANYI_OTHER}
    deck = tuple(index for index in range(len(PACK.deck.cards)) if index not in used)[:20]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jiangqin"),
            SeatSpec(hp=1, hp_max=4, hand=(JIANYI_ARMOR, JIANYI_OTHER)),
        ],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    driver = _JianyiDriver()
    _run_jianyi_round(engine, driver, _JianyiRival())

    assert len(driver.queries) == 1, "每个其他角色的回合末恰问一次"
    assert driver.queries[0].timing is Timing.TURN_END, "按 OL 文本在回合结束时结算"
    assert JIANYI_ARMOR in engine.state.player(0).hand, "防具牌进了蒋钦的手牌"
    assert JIANYI_ARMOR not in engine.state.discard, "从弃牌堆里移走"
    activations = [event for event in engine.skill_activations if event.skill_id == JIANYI]
    assert activations and all(event.ink for event in activations), (
        "俭衣的锁定触发要公告墨字 + 语音（用户 2026-12-23 实机报障）"
    )


def test_jianyi_does_not_trigger_on_its_own_turn_end() -> None:
    engine = _jianyi_engine(turn_seat=0)
    _fire(engine, Timing.TURN_END, source=0)
    assert engine.pending is None, "自己的回合末不问"
    assert JIANYI_ARMOR in engine.state.discard


def test_jianyi_ignores_an_armor_card_whose_last_entry_was_a_judgment() -> None:
    engine = _jianyi_engine(record=False, in_discard=False)
    engine.move_in_frame(
        None,
        engine.state.refs((JIANYI_ARMOR,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.JUDGE,
        owner=1,
        actor=1,
    )
    assert engine.state.player(0).jianyi_armor_entries == (
        (JIANYI_ARMOR, False, int(engine.state.turn_seq)),
    ), "判定入弃的防具牌不记成弃置"


def test_jianyi_counts_a_card_discarded_by_another_actor() -> None:
    engine = _jianyi_engine(record=False, in_discard=False)
    # 与过河拆桥的搬牌形状相同：LOSE + 落点弃牌堆 + 有操使者。
    engine.move_in_frame(
        None,
        engine.state.refs((JIANYI_ARMOR,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.LOSE,
        owner=1,
        actor=1,
    )
    assert engine.state.player(0).jianyi_armor_entries == (
        (JIANYI_ARMOR, True, int(engine.state.turn_seq)),
    ), "别人动手的弃置算因弃置"


def test_jianyi_does_not_count_an_armor_replaced_by_equipping_another() -> None:
    engine = _jianyi_engine(record=False, in_discard=False)
    # 顶替：LOSE + 落点弃牌堆 + 无操使者（不是弃置）。
    engine.move_in_frame(
        None,
        engine.state.refs((JIANYI_ARMOR,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.LOSE,
        owner=1,
    )
    assert engine.state.player(0).jianyi_armor_entries == (
        (JIANYI_ARMOR, False, int(engine.state.turn_seq)),
    ), "顶替不算因弃置"


def test_jianyi_uses_the_last_entry_cause_for_the_turn() -> None:
    engine = _jianyi_engine(record=False, in_discard=False)
    engine.move_in_frame(
        None,
        engine.state.refs((JIANYI_ARMOR,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=1,
        actor=1,
    )
    # 先弃置、离开、再因判定回来 ⇒ 当前这次入弃不是弃置。
    engine.move_in_frame(
        None,
        engine.state.refs((JIANYI_ARMOR,)),
        to_zone=ZoneRef(Zone.HAND, 1),
        reason=MoveReason.PUT,
        owner=1,
        actor=1,
    )
    engine.move_in_frame(
        None,
        engine.state.refs((JIANYI_ARMOR,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.JUDGE,
        owner=1,
        actor=1,
    )
    assert engine.state.player(0).jianyi_armor_entries == (
        (JIANYI_ARMOR, False, int(engine.state.turn_seq)),
    )


def test_jianyi_ignores_a_qualifying_armor_card_no_longer_in_the_discard_pile() -> None:
    engine = _jianyi_engine()
    # 记录里是「本回合因弃置」，但牌已经离开弃牌堆。
    engine.state.discard.remove(JIANYI_ARMOR)
    engine.state.player(1).hand.append(JIANYI_ARMOR)
    _fire(engine, Timing.TURN_END, source=1)
    assert engine.pending is None, "候选必须此刻仍在弃牌堆"


def test_jianyi_selection_is_mandatory_and_has_no_pass() -> None:
    engine = _jianyi_engine(turn_seat=0, record_turn=2)
    driver = _JianyiDriver()
    _run_jianyi_round(engine, driver)
    assert driver.queries, "有一张候选就问一次"
    assert all(
        not isinstance(action, Pass)
        for action in driver.queries[0].legal_actions
    ), "锁定技的「选择一张」是必答，没有放弃出口"
    assert driver.queries[0].spec.total == (1, 1), "允许多张候选时也只选一张"


def test_jianyi_uses_turn_end_not_turn_after_end() -> None:
    engine = _jianyi_engine(turn_seat=0, record_turn=2)
    driver = _JianyiDriver()
    _run_jianyi_round(engine, driver)
    assert driver.queries, "TURN_END 才触发"
    assert driver.queries[0].timing is Timing.TURN_END, "不是 TURN_AFTER_END"



def test_jianyi_does_not_repeat_the_gain_when_the_move_suspends() -> None:
    """G7：拿牌那一步授界夏侯惇【清俭】——它问「是否发动」时选择放弃，牌只搬一次。"""
    engine = _jianyi_engine(turn_seat=0, record_turn=2)
    assert engine.grant_skill(0, JIE_QINGJIAN), "把界夏侯惇【清俭】授给蒋钦（拿牌挂起源）"
    driver = _JianyiDriver()

    _run_jianyi_round(engine, driver)

    assert JIANYI_ARMOR in engine.state.player(0).hand, "只搬进手牌一次"
    assert JIANYI_ARMOR not in engine.state.discard
    assert len(driver.queries) == 1, "选牌询问只问一次"
    assert any(
        record.kind == "query"
        and record.query.kind == QueryKind.SKILL_ACTIVATION
        and record.query.skill_id == JIE_QINGJIAN
        for record in engine.records
    ), "清俭的「是否发动」确实把拿牌挂起过"


def test_jianyi_does_nothing_when_the_owner_dies_before_its_turn_end() -> None:
    """G11：蒋钦在结算前已死 ⇒ 回合末不触发。"""
    engine = _jianyi_engine(turn_seat=1)
    engine.state.player(0).alive = False

    _fire(engine, Timing.TURN_END, source=1)

    assert engine.pending is None, "死者不再获得牌"
    assert JIANYI_ARMOR in engine.state.discard


def test_jianyi_ignores_armor_from_previous_turns() -> None:
    """G9 的上一回合面：记录在上一回合（turn_seq 不匹配）⇒ 不计本回合。"""
    engine = _jianyi_engine(turn_seat=1, record_turn=-1)

    _fire(engine, Timing.TURN_END, source=1)

    assert engine.pending is None
    assert JIANYI_ARMOR in engine.state.discard


def test_jianyi_ignores_a_pindian_entry() -> None:
    """G6：因拼点入弃的防具牌不是「因弃置」。"""
    engine = _jianyi_engine(record=False, in_discard=False)
    engine.move_in_frame(
        None,
        engine.state.refs((JIANYI_ARMOR,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.PINDIAN,
        owner=1,
        actor=1,
    )
    assert engine.state.player(0).jianyi_armor_entries == (
        (JIANYI_ARMOR, False, int(engine.state.turn_seq)),
    ), "拼点入弃不记成弃置"


def test_jianyi_only_takes_real_armor_cards() -> None:
    """G6：就算记录里有一张本回合因弃置入弃的牌，它不是实体防具牌也不进候选。"""
    engine = _jianyi_engine(armor=JIANYI_OTHER, turn_seat=1)

    _fire(engine, Timing.TURN_END, source=1)

    assert engine.pending is None
    assert JIANYI_OTHER in engine.state.discard


def test_jianyi_turn_end_hook_announces_ink_and_voice() -> None:
    """用户 2026-12-23 实机报障「俭衣的语音 + 墨字」缺失：TURN_END 强制段显式公告。

    `announce=True` 是墨字 + 语音的播报锚（skills-voice 的既有口径）；`MOVE_AFTER` 簿记段
    仍静默，否则每次弃防具都会飘字。
    """
    hooks = CATALOG[JIANYI].hooks
    turn_end = [hook for hook in hooks if hook.timing is Timing.TURN_END]
    assert len(turn_end) == 1 and turn_end[0].announce is True, (
        "俭衣的 TURN_END 强制段要显式 announce（墨字 + 语音）"
    )
    assert all(
        hook.announce is False for hook in hooks if hook.timing is Timing.MOVE_AFTER
    ), "MOVE_AFTER 簿记段不公告"

"""皇甫嵩（huangfusong 票 01）：【讨乱】与【势击】的机械面。

【整军】不在本切片（整肃机制 + 组件住票 03），故本文件只钉这两条。

- 【讨乱】= ``JUDGE_CARD_EFFECT`` 上的触发技：♠ ⇒ 问"是否发动" → 二选一（被判定者是本人时
  **只留一项**）→ **终止此次判定** + 获得判定牌 / 视为使用火【杀】；
- 【势击】= 造成属性伤害时：观看窗（``SELECT_CARDS``，唯一候选 = 空提交）→ 弃置目标手里
  **全部**红牌 → 摸等量。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Color, RuleConfig, Suit, color_of_suit, load_content_pack
from sgs.effects import CarrierKind, DamageNature, locate
from sgs.engine import Engine
from sgs.skills import Hook, SkillDef
from sgs.skills import catalog as catalog_module
from sgs.skills.hero_yan import (
    SHIJI,
    TAOLUAN,
    TAOLUAN_GAIN,
    TAOLUAN_SLASH,
    ZHENGJUN,
)
from sgs.skills.zhengsu import ZhengsuKind, note_discard, note_use, set_zhengsu, succeeded
from sgs.state import (
    ActivateSkill,
    Player,
    EndPhase,
    FrameKind,
    Pass,
    Phase,
    Query,
    QueryKind,
    SelectCards,
    SelectOption,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from support import PassPlayer, SeatSpec, build_state, cards_of_type, run_turns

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
# 整肃 / 整军（票 03）
# ---------------------------------------------------------------------------


def _suit_card(suit: Suit) -> int:
    return next(
        index for index, card in enumerate(PACK.deck.cards) if card.suit is suit
    )


def test_zhengsu_jinjin_needs_three_strictly_increasing_ranks() -> None:
    """擂进：≥3 张且点数**严格递增**；同点 / 回退都失败。"""
    # 点数**互不相同**的三张（牌堆里同点数的有很多张，按 rank 排序会挑出并列的）。
    by_rank: dict[int, int] = {}
    for index, card in enumerate(PACK.deck.cards):
        if card.rank is not None:
            by_rank.setdefault(card.rank, index)
    low, mid, high = (by_rank[rank] for rank in sorted(by_rank)[:3])
    player = Player(seat=0, hp=4, hp_max=4)
    set_zhengsu(player, ZhengsuKind.JINJIN.value)
    for card_id in (low, mid, high):
        note_use(player, PACK.deck.cards[card_id])
    assert succeeded(player), "三张严格递增 ⇒ 成功"

    player = Player(seat=0, hp=4, hp_max=4)
    set_zhengsu(player, ZhengsuKind.JINJIN.value)
    for card_id in (mid, low, high):
        note_use(player, PACK.deck.cards[card_id])
    assert not succeeded(player), "先大后小 ⇒ 失败"

    player = Player(seat=0, hp=4, hp_max=4)
    set_zhengsu(player, ZhengsuKind.JINJIN.value)
    for card_id in (low, low, mid):
        note_use(player, PACK.deck.cards[card_id])
    assert not succeeded(player), "同点数不严格递增 ⇒ 失败"


def test_zhengsu_bianzhen_needs_two_cards_of_one_suit() -> None:
    spades = [i for i, c in enumerate(PACK.deck.cards) if c.suit is Suit.SPADE][:2]
    heart = _suit_card(Suit.HEART)
    player = Player(seat=0, hp=4, hp_max=4)
    set_zhengsu(player, ZhengsuKind.BIANZHEN.value)
    note_use(player, PACK.deck.cards[spades[0]])
    note_use(player, PACK.deck.cards[spades[1]])
    assert succeeded(player), "两张同花色 ⇒ 成功"

    player = Player(seat=0, hp=4, hp_max=4)
    set_zhengsu(player, ZhengsuKind.BIANZHEN.value)
    note_use(player, PACK.deck.cards[spades[0]])
    note_use(player, PACK.deck.cards[heart])
    assert not succeeded(player), "花色不同 ⇒ 失败"

    player = Player(seat=0, hp=4, hp_max=4)
    set_zhengsu(player, ZhengsuKind.BIANZHEN.value)
    note_use(player, PACK.deck.cards[spades[0]])
    assert not succeeded(player), "只有一张 ⇒ 失败"


def test_zhengsu_mingzhi_needs_two_discarded_cards_of_different_suits() -> None:
    spade = _suit_card(Suit.SPADE)
    heart = _suit_card(Suit.HEART)
    player = Player(seat=0, hp=4, hp_max=4)
    set_zhengsu(player, ZhengsuKind.MINGZHI.value)
    note_discard(player, [PACK.deck.cards[spade], PACK.deck.cards[heart]])
    assert succeeded(player), "两张不同花色 ⇒ 成功"

    player = Player(seat=0, hp=4, hp_max=4)
    set_zhengsu(player, ZhengsuKind.MINGZHI.value)
    note_discard(player, [PACK.deck.cards[spade], PACK.deck.cards[spade]])
    assert not succeeded(player), "两张同花色 ⇒ 失败"


def test_zhengjun_offers_the_three_tasks_at_the_play_phase_start() -> None:
    """【整军】：出牌阶段开始时问一次，选项闭集 = 三项整肃；选中即挂任务。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4, hero="huangfusong"), SeatSpec(hp=4)],
        deck=tuple(range(6, 20)),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)

    class _Chooser(_Driver):
        def respond(self, query):
            if query.kind == QueryKind.SELECT_OPTION and "zhengjun:jinjin" in {
                action.choice
                for action in query.legal_actions
                if isinstance(action, SelectOption)
            }:
                self.option_queries.append(query)
                for action in query.legal_actions:
                    if isinstance(action, SelectOption) and action.choice == "zhengjun:jinjin":
                        return action
            return super().respond(query)

    driver = _Chooser()
    players = [driver, PassPlayer()]
    for _ in range(2_000):
        if engine.state.player(0).zhengsu_kind is not None:
            break
        if engine.pending is None:
            engine._step()
            continue
        query = engine.pending
        engine.submit(players[query.actor].respond(query))

    assert len(driver.option_queries) == 1, "整军只问一次三选一"
    assert engine.state.player(0).zhengsu_kind == "zhengjun:jinjin"

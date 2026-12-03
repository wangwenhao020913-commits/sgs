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

from typing import Any

from sgs.data import (
    Color,
    Identity,
    RuleConfig,
    Suit,
    color_of_suit,
    load_content_pack,
)
from sgs.effects import CarrierKind, DamageNature, locate
from sgs.engine import Engine
from sgs.skills import Hook, SkillDef, limited_skill_used
from sgs.skills import catalog as catalog_module
from sgs.skills.active import YANJIE, YANJIE_SLASH
from sgs.skills.hero_yan import (
    HOUFENG,
    JUJIANG,
    SHIJI,
    TAOLUAN,
    TAOLUAN_GAIN,
    TAOLUAN_SLASH,
    ZHENGJUN,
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
    Player,
    EndPhase,
    FrameKind,
    Marker,
    Pass,
    Phase,
    Query,
    QueryKind,
    SelectCards,
    SelectOption,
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

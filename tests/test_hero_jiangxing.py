"""星甘宁【锦帆】①②③ 与【射却】（xing-ganning 票 03）。

牌面（`/mnt/d/SGS_HEROS/将星独具武将组2/星甘宁/技能.txt` 逐字；OL 现行）：

    锦帆
      ①弃牌阶段开始时，你可以将任意张手牌置于你的武将牌上，称为“铃”
        （每种花色的“铃”至多各一张）。
      ②你可以将“铃”当做你的手牌使用或打出。
      ③当你的“铃”离开武将牌上时，你从牌堆中获得一张同花色的牌。

    射却
      其他角色的准备阶段，若其装备区里有牌，你可以对其使用一张【杀】（此【杀】无视防具）。

票面 = `.scratch/xing-ganning/issues/03-xing-ganning.md`（六行询问剧本已由用户 2026-12-07
签）；裁定 = `.scratch/xing-ganning/spec.md` §2 Q1A–Q7B。断言清单见票面 `## 断言`：

① 放置（每种花色各一张 / 付不起不问 / C5 不可选 / 取消零副作用 / 不算手牌）；
② 铃当手牌使用与打出（含丈八蛇矛两张铃的联调）；
③ 逐张检索 / 无该花色不发生 / 挂起不重取 / 失去技能不触发；
射却 付不起不问 / 无视防具 / 面空取消。

用户 2026-12-07 窗口①「不便验收」的两条自查（票 05）也钉在本文件：
射却的「无视防具」对卧龙【八阵】同样生效（`test_sheque_ignores_the_bazhen_virtual_armor`）；
剧本模式里**别的座位**获得【锦帆】后照常放铃 / 用铃 / 铃公开
（`test_a_granted_jinfan_works_for_another_seat_in_script_mode`）。

外部缝：候选（``legal_actions_for``）、询问序列、记录流（``card_move`` / ``deck_shuffle``）、
终局状态（手牌 / 武将牌上的牌 / 牌堆）。不测私有函数。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from sgs.data import (
    Identity,
    Mode,
    PveConfig,
    PveVictory,
    PveVictoryKind,
    RuleConfig,
    load_content_pack,
)
from sgs.effects import (
    check_targets,
    discard_count,
    hand_count,
    hand_like_cards,
    legal_actions_for,
)
from sgs.engine import Engine, IllegalActionError
from sgs.resolution import Frame
from sgs.skills import (
    SkillSourceKind,
    conversion_preactivations,
    hero_card_zone_key,
    preview_activation,
    resolve_instances,
    transform_candidates,
)
from sgs.skills.flow import run_flow
from sgs.skills.hero_jiangxing import SHECUE_FLOW
from sgs.state import (
    ActivateSkill,
    DodgeContext,
    FrameKind,
    HeroCardZone,
    MoveReason,
    Pass,
    Phase,
    PlayCard,
    QueryKind,
    RespondContext,
    RespondMode,
    SelectCards,
    UseCard,
    WindowCause,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from support import (
    PassPlayer,
    RecordingPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    run_turns,
    run_until,
)

PACK = load_content_pack(deck_profile="standard_108")

JINFAN = "hero.xing_ganning.jinfan"
SHECUE = "hero.xing_ganning.sheque"
XING_GANNING = "xing_ganning"
WOLONG = "wolong_zhugeliang"
BAZHEN = "hero.wolong_zhugeliang.bazhen"


# ---------------------------------------------------------------------------
# 夹具与脚本参与者
# ---------------------------------------------------------------------------


class Scripted:
    """先跑 ``handler``，返回 ``None`` 时退到最小应答（结束阶段 / 放弃）。"""

    def __init__(self, handler=None) -> None:
        self._handler = handler
        self._fallback = RecordingPlayer()
        self.queries: list[Any] = []

    def respond(self, query):
        self.queries.append(query)
        if self._handler is not None:
            action = self._handler(query)
            if action is not None:
                return action
        return self._fallback.respond(query)


def _find(query, predicate):
    for action in query.legal_actions:
        if predicate(action):
            return action
    return None


def _activate(query, skill_id: str):
    return _find(
        query,
        lambda action: isinstance(action, ActivateSkill) and action.skill_id == skill_id,
    )


def _decline(query):
    if query.kind in (QueryKind.RESPOND, QueryKind.DODGE, QueryKind.PEACH):
        return _find(query, lambda action: isinstance(action, Pass))
    return None


def _slot_of(query, card_id: int) -> int:
    for index, slot in enumerate(query.slots):
        if slot.card is not None and slot.card.card_id == card_id:
            return index
    raise AssertionError(f"选择面里没有牌 {card_id}：{query.slots}")


def _pick(query, card_ids: tuple[int, ...]) -> SelectCards:
    return SelectCards(
        picks=tuple(_slot_of(query, card_id) for card_id in card_ids),
        answers_seq=query.seq,
    )


def _cards(type_id: str) -> list[int]:
    return cards_of_type(PACK, type_id)


def _suit_hand(*, suits: tuple[str, ...]) -> tuple[int, ...]:
    """按花色挑牌（每种花色一张；牌堆序，确定性）。"""
    picked: list[int] = []
    for suit in suits:
        for card_id, card in enumerate(PACK.deck.cards):
            if card.suit == suit and card_id not in picked:
                picked.append(card_id)
                break
        else:  # pragma: no cover - 108 张牌四色俱全
            raise AssertionError(f"标准 108 里没有花色 {suit}")
    return tuple(picked)


def _zone(state, seat: int, cards: tuple[int, ...]) -> str:
    """直接在构造局面里写一个【锦帆】放置区（区是**状态**：与 ``state.skill_state`` 同姿态）。"""
    key = hero_card_zone_key(seat, JINFAN)
    state.player(seat).hero_cards[key] = HeroCardZone(
        skill_id=JINFAN, owner=seat, cards=list(cards)
    )
    return key


def _state(
    *,
    hand: tuple[int, ...] = (),
    zone: tuple[int, ...] = (),
    equip: tuple[int, ...] = (),
    other_hand: tuple[int, ...] = (),
    other_equip: tuple[int, ...] = (),
    other_hero: str | None = None,
    turn_seat: int = 0,
    phase: Phase | None = None,
    hp: int = 4,
    seats: int = 2,
):
    """座位 0 = 星甘宁；``zone`` 预置在它的武将牌上。牌堆 = 108 张去掉已发出的牌。

    ``other_hero`` 只给座位 1 一个武将（射却 / 八阵的用例要目标**有武将技能**）；
    缺省 ``None`` = 无武将，与既有用例逐字节相同。

    3 人以上是**身份局**（``RuleConfig`` 按座位数派生），故把主公放在 ``turn_seat``
    （= 当前回合角色；"先手 = 主公"由 :meth:`Engine._first_seat` 读状态事实，不读配置）。
    ``phase`` 缺省 ``None`` = 从准备阶段起跑；传 ``Phase.PLAY`` 让 ``turn_seat`` 直接
    停在出牌阶段（借刀窗口的用例：座位 1 要出牌，不必先把座位 0 的回合跑完）。
    """
    used = (*hand, *zone, *equip, *other_hand, *other_equip)
    specs = [
        SeatSpec(hero=XING_GANNING, hp=hp, hand=hand, equip=equip),
        SeatSpec(hand=other_hand, equip=other_equip, hero=other_hero),
    ]
    specs.extend(SeatSpec() for _ in range(seats - 2))
    if seats > 2:
        specs = [
            SeatSpec(
                hp=spec.hp,
                hp_max=spec.hp_max,
                hand=spec.hand,
                equip=spec.equip,
                hero=spec.hero,
                identity=Identity.LORD if index == turn_seat else Identity.REBEL,
            )
            for index, spec in enumerate(specs)
        ]
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=deck_excluding(PACK, *used),
        turn_seat=turn_seat,
        phase=phase,
        rule_config=RuleConfig(player_count=seats),
    )
    if zone:
        _zone(state, 0, zone)
    return state


def _jinfan_queries(player: Scripted) -> list[Any]:
    return [
        query
        for query in player.queries
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == JINFAN
    ]


def _sheque_queries(player: Scripted) -> list[Any]:
    return [
        query
        for query in player.queries
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == SHECUE
    ]


def _hand_moves(engine: Engine) -> list[Any]:
    """记录流里"进入座位 0 手牌"的移动（牌堆检索 / 摸牌都算）。"""
    return [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "card_move"
        and record.to_zone.zone is Zone.HAND
        and record.to_zone.seat == 0
    ]


def _deck_to_hand_moves(engine: Engine) -> list[Any]:
    return [
        record
        for record in _hand_moves(engine)
        if record.from_zone.zone is Zone.DECK
    ]


# ---------------------------------------------------------------------------
# ① 锦帆：弃牌阶段开始时，将任意张手牌置于武将牌上
# ---------------------------------------------------------------------------


def test_jinfan_places_up_to_one_card_per_suit() -> None:
    """正例：选 1 张红桃 + 1 张黑桃 ⇒ 两张进【锦帆】区；同花色两张**凑不成一批**。"""
    heart, other_heart, spade = _suit_hand(suits=("heart", "heart", "spade"))
    state = _state(hand=(heart, other_heart, spade))
    engine = Engine.from_state(state, seed=7)
    seen: dict[str, Any] = {}

    def driver(query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == JINFAN:
            seen["hand"] = tuple(engine.state.player(0).hand)
            return _activate(query, JINFAN)
        if query.kind == QueryKind.SELECT_CARDS:
            seen["spec"] = query.spec
            seen["combos"] = [
                tuple(slot.card.card_id for slot in query.slots)
                for action in query.legal_actions
                if isinstance(action, SelectCards)
                for slot in (query.slots[index] for index in action.picks)
            ]
            return _pick(query, (heart, spade))
        return None

    seat0 = Scripted(driver)
    run_turns(engine, [seat0, PassPlayer()], turns=1)

    assert _jinfan_queries(seat0), "弃牌阶段开始时必须问一次【锦帆】①"
    assert seen["spec"].max_per_suit == 1, "每种花色在这一批里至多一张"
    assert (heart, other_heart) not in seen["combos"], (
        "两张同花色不能在同一批里出现（max_per_suit=1 的候选生成期收窄）"
    )
    zone = engine.state.hero_zone(0, hero_card_zone_key(0, JINFAN))
    assert set(zone) == {heart, spade}, "选中的两张置于武将牌上"
    assert set(engine.state.player(0).hand) == set(seen["hand"]) - {heart, spade}, (
        "只有选中的两张离手（摸牌阶段摸到的牌照常留在手里）"
    )
    assert other_heart in engine.state.player(0).hand, "同花色没选的那张留在手里"


def test_two_cards_of_the_same_suit_cannot_be_submitted_in_one_batch() -> None:
    """窗口① bug：**预发动复合答案**里也不许同一花色两张。

    界面真正走的第二条提交路径 = 点技能 → 摊开预发动清单 → 选牌 → 一次提交
    ``ActivateSkill(picks=…)``。它不在 ``legal_actions`` 里，故不经 ``SelectCards`` 的
    成员判定；引擎改由 ``validate_flow_activation`` 的逐牌校验裁决。``max_per_suit`` 是从
    ``PickCards`` 进 ``SelectionSpec`` 的逐牌收窄 —— 校验器必须读**同一份**，否则
    "枚举里凑不出"的两张红桃会从这里混进去（用户 2026-12-07 窗口① 的报障）。
    """
    heart, other_heart, spade = _suit_hand(suits=("heart", "heart", "spade"))
    state = _state(hand=(heart, other_heart, spade))
    engine = Engine.from_state(state, seed=7)
    seen: dict[str, Any] = {}

    def driver(query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == JINFAN:
            seen["manifest"] = tuple(query.activation_preactivations.get(JINFAN, ()))
            seen["hand"] = tuple(engine.state.player(0).hand)
            # 前端 `preactivation.js:buildPreativationAction` 拼出的那一条：一次提交。
            return ActivateSkill(
                skill_id=JINFAN,
                picks=(heart, other_heart),
                answers_seq=query.seq,
            )
        return None

    seat0 = Scripted(driver)
    with pytest.raises(IllegalActionError, match="同一花色"):
        run_turns(engine, [seat0, PassPlayer()], turns=1)

    assert seen["manifest"], "先确认这一问真的下发了预发动清单（复合动作的前提）"
    assert engine.state.hero_zone(0, hero_card_zone_key(0, JINFAN)) == (), (
        "被拒的复合动作一张都不许进【锦帆】区"
    )
    assert set(seen["hand"]) <= set(engine.state.player(0).hand), "手牌一张没离手"
    rejected = engine.records[-1]
    assert rejected.kind == "action" and rejected.accepted is False, (
        "拒绝本身也要可观测（accepted = false 的记录）"
    )
    assert engine.pending is not None, "被拒之后这一问仍挂着"


def test_jinfan_preview_grays_the_second_card_of_a_taken_suit() -> None:
    """预览同源：清单里选了红桃 A ⇒ 红桃 B 在**服务端**置灰；两张红桃的组不可提交。

    预发动清单的预览（``POST …/preview`` 的清单那一档 → :func:`preview_activation` →
    :func:`~sgs.skills.flow.preview_step`）与复合动作的提交校验读**同一份**
    ``SelectionSpec`` 收窄（星甘宁票 04）：界面只画 ``disabled``，前端一处都不数花色
    （`candidates.js` 的既有口径）。
    """
    heart, other_heart, spade = _suit_hand(suits=("heart", "heart", "spade"))
    state = _state(hand=(heart, other_heart, spade))
    engine = Engine.from_state(state, seed=7)
    seen: dict[str, Any] = {}

    def driver(query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == JINFAN:
            steps = query.activation_preactivations[JINFAN]
            seen["one"] = preview_activation(
                engine.state,
                0,
                JINFAN,
                [("card", (heart,))],
                steps,
                timing=query.timing,
            )
            seen["two"] = preview_activation(
                engine.state,
                0,
                JINFAN,
                [("card", (heart, other_heart))],
                steps,
                timing=query.timing,
            )
            seen["steps"] = steps
            return _find(query, lambda action: isinstance(action, Pass))
        return None

    seat0 = Scripted(driver)
    run_turns(engine, [seat0, PassPlayer()], turns=1)

    assert seen["steps"], "先确认清单真的下发了"
    one = seen["one"]
    assert one.cursor == 0 and one.kind == "card"
    assert str(other_heart) in one.disabled, (
        f"已选一张红桃 ⇒ 第二张红桃画灰（disabled = {one.disabled}）"
    )
    assert str(heart) not in one.disabled, "已选中的那张不置灰（再点 = 取消）"
    assert one.can_submit is True, "一张红桃本身就是合法的一批"
    two = seen["two"]
    assert two.can_advance is False and two.can_submit is False, (
        f"两张同花色 = 死路：既不能推进也不能提交（disabled = {two.disabled}）"
    )


def test_jinfan_is_not_offered_without_a_legal_hand_card() -> None:
    """反例：没有合法手牌 / 四花色已占满 ⇒ 连"是否发动"都不问（G1）。"""
    # ① 开局空手，且**摸到的牌也全是**已被铃占住的花色（红桃）⇒ 一张可放的都没有。
    heart_card = _suit_hand(suits=("heart",))[0]
    empty = _state(zone=(heart_card,))
    empty.deck = [
        card_id
        for card_id in empty.deck
        if PACK.deck.cards[card_id].suit == "heart"
    ]
    engine = Engine.from_state(empty, seed=7)
    seat0 = Scripted(lambda query: None)
    run_turns(engine, [seat0, PassPlayer()], turns=1)
    assert _jinfan_queries(seat0) == [], "手里（含摸到的）全是已占花色 ⇒ 不问"
    assert engine.state.hero_zone(0, hero_card_zone_key(0, JINFAN)) == (heart_card,)

    # ② 四花色已经各有一张铃、手里的牌全是这些花色
    four = _suit_hand(suits=("heart", "spade", "club", "diamond"))
    hand = _suit_hand(suits=("heart", "spade"))
    state = _state(hand=hand, zone=four)
    engine = Engine.from_state(state, seed=7)
    seat0 = Scripted(lambda query: None)
    run_turns(engine, [seat0, PassPlayer()], turns=1)
    assert _jinfan_queries(seat0) == [], (
        "手牌花色全被铃占住（C5 = 不可选）⇒ 一张能放的都没有 ⇒ 不问"
    )
    assert set(engine.state.hero_zone(0, hero_card_zone_key(0, JINFAN))) == set(four)


def test_a_suit_already_in_the_zone_cannot_be_chosen_again() -> None:
    """C5：已有同花色的铃 ⇒ 那张手牌**不可选**（不是"可选但无事发生"）。"""
    zoned_heart, spare_heart, spade = _suit_hand(suits=("heart", "heart", "spade"))
    state = _state(hand=(spare_heart, spade), zone=(zoned_heart,))
    engine = Engine.from_state(state, seed=7)
    seen: dict[str, Any] = {}

    def driver(query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == JINFAN:
            seen["hand"] = tuple(engine.state.player(0).hand)
            return _activate(query, JINFAN)
        if query.kind == QueryKind.SELECT_CARDS:
            seen["offered"] = {
                query.slots[index].card.card_id
                for action in query.legal_actions
                if isinstance(action, SelectCards)
                for index in action.picks
            }
            return _pick(query, (spade,))
        return None

    seat0 = Scripted(driver)
    run_turns(engine, [seat0, PassPlayer()], turns=1)

    assert seen["offered"] == {spade}, (
        f"红桃已被铃占住 ⇒ 那张红桃不可选；实际可点集合 = {seen['offered']}"
    )
    assert set(engine.state.hero_zone(0, hero_card_zone_key(0, JINFAN))) == {
        zoned_heart,
        spade,
    }
    assert set(engine.state.player(0).hand) == set(seen["hand"]) - {spade}, (
        "被排除的那张留在手里"
    )
    assert spare_heart in engine.state.player(0).hand


def test_declining_jinfan_places_nothing() -> None:
    """取消（Pass）：一张都不置、手牌原样（零副作用）。"""
    hand = _suit_hand(suits=("heart", "spade"))
    state = _state(hand=hand)
    engine = Engine.from_state(state, seed=7)
    before: dict[str, Any] = {}

    def driver(query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == JINFAN:
            before["hand"] = tuple(engine.state.player(0).hand)
            return _find(query, lambda action: isinstance(action, Pass))
        return None

    seat0 = Scripted(driver)
    run_turns(engine, [seat0, PassPlayer()], turns=1)

    assert _jinfan_queries(seat0), "先确认这一问真的发生了"
    assert engine.state.hero_zone(0, hero_card_zone_key(0, JINFAN)) == ()
    assert tuple(engine.state.player(0).hand) == before["hand"], "手牌一张没动"


def test_jinfan_keeps_the_cards_off_the_hand_count_and_out_of_the_discard_step() -> None:
    """Q1A / P3：铃**不是手牌**——不计手牌数 / 上限，也不进弃牌阶段的弃置池。

    座位 0 体力 2（手牌上限 2）：四张**互不相同花色**的手牌全放上去之后，手里只剩摸牌
    阶段摸到的两张（= 上限），弃牌阶段因此无事可做（连 DISCARD 询问都不发）——若铃被算
    进手牌数，这里会多出四张要弃。
    """
    hand = _suit_hand(suits=("heart", "spade", "club", "diamond"))
    state = _state(hand=hand, hp=2)
    engine = Engine.from_state(state, seed=7)
    before: dict[str, Any] = {}

    def driver(query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == JINFAN:
            before["hand"] = tuple(engine.state.player(0).hand)
            return _activate(query, JINFAN)
        if query.kind == QueryKind.SELECT_CARDS:
            return _pick(query, hand)
        return None

    seat0 = Scripted(driver)
    run_turns(engine, [seat0, PassPlayer()], turns=1)

    player = engine.state.player(0)
    assert set(engine.state.hero_zone(0, hero_card_zone_key(0, JINFAN))) == set(hand)
    assert set(player.hand) == set(before["hand"]) - set(hand), "只有那四张离手"
    assert hand_count(engine.state, player) == len(player.hand), "手牌数不含铃"
    assert discard_count(engine.state, player) == 0, "铃不参与上限计算 ⇒ 弃牌数为 0"
    assert not [
        query for query in seat0.queries if query.kind == QueryKind.DISCARD
    ], "铃不在弃置池里 ⇒ 弃牌阶段不发询问"


# ---------------------------------------------------------------------------
# ② 锦帆：铃当手牌使用 / 打出（端到端 + 与丈八蛇矛的联调）
# ---------------------------------------------------------------------------


def test_a_ling_card_can_be_used_and_played() -> None:
    """②的端到端：铃里的【杀】进使用候选（并真的打出去）、【闪】进【闪】窗口。"""
    slash, dodge = _cards("slash")[0], _cards("dodge")[0]
    state = _state(zone=(slash, dodge))
    assert hand_like_cards(state, 0) == (slash, dodge), "存活实例 ⇒ 铃可当手牌用"

    play = legal_actions_for(state, 0, QueryKind.PLAY_PHASE, answers_seq=1)
    assert [
        action.targets
        for action in play
        if isinstance(action, UseCard) and action.card.card_id == slash
    ] == [(1,)], "铃里的【杀】是出牌阶段候选（两人局唯一合法目标 = 座位 1）"

    respond = legal_actions_for(
        state,
        0,
        QueryKind.RESPOND,
        answers_seq=1,
        payload=RespondContext(
            cause=WindowCause.BARBARIAN_INVASION,
            required="slash",
            mode=RespondMode.PLAY,
        ),
    )
    assert [action.card.card_id for action in respond if isinstance(action, PlayCard)] == [
        slash
    ], "需要打出【杀】时，铃里的【杀】进候选"

    dodge_actions = legal_actions_for(state, 0, QueryKind.DODGE, answers_seq=1)
    assert [action.card.card_id for action in dodge_actions if isinstance(action, UseCard)] == [
        dodge
    ], "【闪】窗口里，铃里的【闪】进候选"

    # 端到端：真的把铃里的【杀】用出去（牌离开 HERO 区 ⇒ ③ 检索同花色一张）。
    engine = Engine.from_state(state, seed=7)

    def driver(query):
        if query.kind == QueryKind.PLAY_PHASE:
            action = _find(
                query,
                lambda action: isinstance(action, UseCard)
                and action.card.card_id == slash
                and action.targets == (1,),
            )
            if action is not None:
                return action
            return _find(query, lambda action: action.kind == "EndPhase")
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == JINFAN:
            return _find(query, lambda action: isinstance(action, Pass))
        return None

    run_until(
        engine,
        [Scripted(driver), PassPlayer()],
        lambda e: e.state.player(1).hp == 3,
    )
    assert engine.state.player(1).hp == 3, "铃里的【杀】造成了 1 点伤害"
    assert slash in engine.state.discard, "打出后进弃牌堆"
    assert engine.state.hero_zone(0, hero_card_zone_key(0, JINFAN)) == (dodge,), (
        "用掉的那张离区，另一张【闪】还在"
    )


def test_a_ling_card_is_a_borrowed_sword_candidate() -> None:
    """② 消费点 2 的第五扇窗口：**借刀**（``RespondMode.USE``）里铃也能提供那张【杀】。

    走**真引擎**（不是手搓 action 列表）：座位 1 在出牌阶段对座位 0（持刀者，装备区有武器）
    使用【借刀杀人】，并把 Bn = 座位 2 烘进附带指定；``resolve_borrowed_sword`` 据此开一扇
    ``cause=BORROWED_SWORD`` / ``RespondMode.USE`` 的响应窗口。持刀者的候选由窗口给定的
    Bn 现算，铃（座位 0 的【锦帆】区）必须与手牌同一条判据进候选；选中它 ⇒ 这张【杀】
    打向 Bn、铃离区。座位 0 手里没有牌，故候选里那张只可能是铃里的。
    """
    weapon = _cards("qinggang_sword")[0]  # 射程 2 ⇒ 四人局里座位 0 够得着座位 2
    borrowed = _cards("borrowed_sword")[0]
    slash = _cards("slash")[0]
    state = _state(
        zone=(slash,),
        equip=(weapon,),
        other_hand=(borrowed,),
        turn_seat=1,
        phase=Phase.PLAY,
        seats=4,
    )
    engine = Engine.from_state(state, seed=7)
    windows: list[Any] = []

    def hold_the_sword(query):
        """座位 0（持刀者）：借刀窗口里用铃里的【杀】打 Bn；别的询问不接。"""
        if (
            query.kind != QueryKind.RESPOND
            or getattr(query, "cause", None) is not WindowCause.BORROWED_SWORD
        ):
            return None
        windows.append(query)
        return _find(
            query,
            lambda action: isinstance(action, UseCard)
            and action.card.card_id == slash
            and action.targets == (2,),
        )

    def play_borrowed_sword(query):
        """座位 1（使用者）：出牌阶段把【借刀杀人】打向座位 0，附带指定 Bn = 座位 2。"""
        if query.kind != QueryKind.PLAY_PHASE:
            return None
        for action in getattr(query, "designation_actions", ()):
            if (
                isinstance(action, UseCard)
                and action.card.card_id == borrowed
                and action.targets == (0,)
                and action.designations == (2,)
            ):
                return action
        return _find(query, lambda action: action.kind == "EndPhase")

    run_until(
        engine,
        [
            Scripted(hold_the_sword),
            Scripted(play_borrowed_sword),
            PassPlayer(),
            PassPlayer(),
        ],
        lambda e: e.state.player(2).hp == 3,
    )

    assert len(windows) == 1, "借刀窗口只问持刀者一次"
    candidate = next(
        action
        for action in windows[0].legal_actions
        if isinstance(action, UseCard) and action.card.card_id == slash
    )
    assert candidate.targets == (2,), "窗口固定了 Bn ⇒ 候选的目标就是那一个座位"
    assert not [
        action
        for action in windows[0].legal_actions
        if isinstance(action, PlayCard) and action.card.card_id == slash
    ], "借刀窗口要的是**使用**（RespondMode.USE），不是打出"
    assert engine.state.player(2).hp == 3, "铃里的【杀】按窗口给定的目标真的落地"
    assert slash in engine.state.discard, "这张铃用完照常进弃牌堆"
    assert engine.state.hero_zone(0, hero_card_zone_key(0, JINFAN)) == (), "那张铃离区"


def test_two_ling_make_a_serpent_spear_slash() -> None:
    """与 01 票的联调：丈八蛇矛的源池 = 手牌 ∪ 铃（两张铃也能凑一张【杀】）。"""
    spear = _cards("serpent_spear")[0]
    zone_a, zone_b = _cards("slash")[:2]
    state = _state(zone=(zone_a, zone_b), equip=(spear,))

    actions = legal_actions_for(state, 0, QueryKind.PLAY_PHASE, answers_seq=1)
    transformed = transform_candidates(QueryKind.PLAY_PHASE, actions)
    assert [
        set(action.card.virtual_sources)
        for action in transformed
        if isinstance(action, UseCard) and action.card.type == "slash"
    ] == [{zone_a, zone_b}], "两张铃当【杀】：虚拟【杀】的来源 = 那两张铃"

    manifest = conversion_preactivations(state, 0, transformed)
    step = manifest["equip.serpent_spear"][0]
    assert (step.min, step.max) == (2, 2), "来源步恒要两张"
    assert tuple(step.zones) == (Zone.HERO,), (
        "Step.zones 必须含 hero：漏了就是死路（options 里有铃、zones 里没有 ⇒ 前端拒绝点击）"
    )
    assert set(map(int, step.pool[0].options)) == {zone_a, zone_b}


# ---------------------------------------------------------------------------
# ③ 锦帆：铃离开武将牌上时，从牌堆中获得一张同花色的牌
# ---------------------------------------------------------------------------


def test_jinfan_gains_one_card_per_leaving_ling() -> None:
    """Q3A：一次搬两张不同花色 ⇒ **两张**检索、各按自己那张的花色。"""
    heart, spade = _suit_hand(suits=("heart", "spade"))
    state = _state(zone=(heart, spade))
    engine = Engine.from_state(state, seed=7)
    hand_before = tuple(engine.state.player(0).hand)

    engine.move_in_frame(
        None,
        state.refs((heart, spade)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=0,
    )
    while engine._move_pending:
        engine._flush_pending_move()

    gained = [
        card_id for card_id in engine.state.player(0).hand if card_id not in hand_before
    ]
    assert len(gained) == 2, "逐张触发：两张离开 ⇒ 两次检索"
    # 按**牌 id 配对自己的花色**（Q3A）：只断"两个花色各出现一次"会让"红桃那张取回黑桃、
    # 黑桃那张取回红桃"的换位实现照样绿。``gained`` 是手牌追加序 = 事件内逐张的取回序，
    # 与 ``(heart, spade)`` 的离开序一一对应。
    assert [
        (PACK.deck.cards[leaving].suit, PACK.deck.cards[gain].suit)
        for leaving, gain in zip((heart, spade), gained)
    ] == [("heart", "heart"), ("spade", "spade")], "每张各按它自己的花色检索"
    assert len(_deck_to_hand_moves(engine)) == 2
    assert engine.state.hero_zone(0, hero_card_zone_key(0, JINFAN)) == ()


def test_jinfan_gain_does_nothing_without_that_suit() -> None:
    """Q4A / G10：牌堆里没有该花色 ⇒ 该次不发生（不洗牌、不取弃牌堆、不耗随机位）。"""
    heart = _suit_hand(suits=("heart",))[0]
    state = _state(zone=(heart,))
    # 牌堆只留**没有红桃**的牌。
    state.deck = [
        card_id
        for card_id in state.deck
        if PACK.deck.cards[card_id].suit != "heart"
    ]
    engine = Engine.from_state(state, seed=7)
    deck_before = tuple(engine.state.deck)
    hand_before = tuple(engine.state.player(0).hand)

    engine.move_in_frame(
        None,
        state.refs((heart,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=0,
    )
    while engine._move_pending:
        engine._flush_pending_move()

    assert tuple(engine.state.player(0).hand) == hand_before, "一张都没获得"
    assert tuple(engine.state.deck) == deck_before, "牌堆原样（不洗牌、不重排）"
    assert _deck_to_hand_moves(engine) == []
    assert engine._deck_search is None, "无候选连子流都不派生（不消耗随机位）"
    assert not [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "deck_shuffle"
    ], "不洗牌堆"


def test_jinfan_gain_announces_the_draw_for_the_ink_and_the_voice() -> None:
    """③ 的**演出**（用户 2026-12-07 窗口① 第 3 条）：每真取到一张就公告一条。

    走**既有的**强制段公告通道（``Engine.announce_skill`` ⇒ ``skill_activations``；接入层
    `projection.py:skill_events_after` 再把它派生成 `skill_events`，前端照旧画墨字「锦帆」+
    播锦帆语音）。三条判据：

    - 两张铃离开 ⇒ **两条**公告（"摸一张演一次"，不是"一次派发一条"）；
    - 每条公告都落在**它那张「获得」的同一步**里（seq 在那条 `card_move` 之后、下一张之前；
      前端的回放游标按记录 seq 释放演出，锚错就早演 / 漏演）；
    - 牌堆没有该花色（Q4A 的"该次不发生"）⇒ **零**公告：公告的判据是可见效果真的发生了，
      与 `Hook.announce` 同一口径，不是"钩子跑过了"。
    """
    heart, spade = _suit_hand(suits=("heart", "spade"))
    state = _state(zone=(heart, spade))
    engine = Engine.from_state(state, seed=7)

    engine.move_in_frame(
        None,
        state.refs((heart, spade)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=0,
    )
    while engine._move_pending:
        engine._flush_pending_move()

    moves = _deck_to_hand_moves(engine)
    assert len(moves) == 2, "逐张：两张铃离开 ⇒ 两次检索"
    activations = [
        activation
        for activation in engine.skill_activations
        if activation.skill_id == JINFAN
    ]
    assert [(item.seat, item.ink) for item in activations] == [(0, True), (0, True)], (
        "每真取到一张公告一次（墨字 + 语音的 ink 轴恒亮）："
        f"实得 {[(item.seat, item.skill_id, item.ink) for item in activations]}"
    )
    assert [item.seq for item in activations] == sorted(
        item.seq for item in activations
    ), "公告按发放顺序排列（前端按同一游标逐条释放）"
    # 用户 2026-12-13：公告的 `seq` = **写这条账那一刻**的最后一条记录（票 08 的"触发点
    # 定格"已废）：接入层按 `seq > after` 取增量，定格在触发点会让"中间夹了询问"的公告
    # 被客户端游标吞掉（弘援②/① 的"发动【弘援】"时有时无）。代价是公告排在它自己的效果
    # 记录之后。故判据：公告不早于产生它的「获得」记录。
    assert all(
        activation.seq >= gain.seq for activation, gain in zip(activations, moves)
    ), "公告的 seq 是写账那一刻（不早于它自己的效果记录）"
    assert all(
        activation.seq < later.seq
        for activation, later in zip(activations, moves[1:])
    ), "每张的公告落在下一张「获得」之前 ⇒ 同一次移动步内释放，不会串到下一张"

    # 反向：牌堆里没有该花色 ⇒ 该次不发生 ⇒ 一声不响（不能"钩子跑了就亮字"）。
    bare = _state(zone=(heart,))
    bare.deck = [
        card_id
        for card_id in bare.deck
        if PACK.deck.cards[card_id].suit != "heart"
    ]
    silent = Engine.from_state(bare, seed=7)
    silent.move_in_frame(
        None,
        bare.refs((heart,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=0,
    )
    while silent._move_pending:
        silent._flush_pending_move()
    assert silent.skill_activations == (), (
        "无该花色 = 什么都没发生 ⇒ 不亮字、不出声："
        f"实得 {[(item.skill_id, item.ink) for item in silent.skill_activations]}"
    )


def test_jinfan_gain_is_not_repeated_when_the_move_suspends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """G7：检索不幂等 ⇒ 挂起续跑既不重取也不漏取。

    ``_jinfan_gain`` 在"还有下一张"时返回 ``"stay"`` ⇒ 引擎把这次派发压进
    ``_move_pending``，续跑时**重入同一个处理器**。帧私有 ``jinfan_gained`` 必须让第一张
    不再调一次牌堆检索（否则一次离开会白拿两张）。
    """
    heart, spade = _suit_hand(suits=("heart", "spade"))
    state = _state(zone=(heart, spade))
    engine = Engine.from_state(state, seed=7)

    calls: list[Any] = []
    original = Engine.take_named_card_from_deck

    def counting(self, *args, **kwargs):
        calls.append(kwargs)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Engine, "take_named_card_from_deck", counting)

    engine.move_in_frame(
        None,
        state.refs((heart, spade)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=0,
    )
    assert engine._move_pending, "两张一批 ⇒ 第一张之后让出（挂起），由续跑接着做"
    while engine._move_pending:
        engine._flush_pending_move()

    assert len(calls) == 2, f"每张各检索一次；续跑重取的话会是 4 次，实得 {len(calls)}"
    assert len(engine.state.player(0).hand) == 2, "恰好两张进手牌"


def test_a_lost_skill_does_not_trigger_the_gain() -> None:
    """G11：失去技能时实例已不在 ⇒ 清区不触发「从牌堆获得一张」。

    清区走 :meth:`Engine.lose_skill`（规则 §十五 L1535：失去技能时置入弃牌堆）；本技能
    的实例先被摘掉，``MOVE_AFTER`` 派发因此看不到它——模块里不写"失去技能时别触发"的
    第二份判据。
    """
    heart = _suit_hand(suits=("heart",))[0]
    state = _state(zone=(heart,))
    engine = Engine.from_state(state, seed=7)
    hand_before = tuple(engine.state.player(0).hand)

    assert engine.lose_skill(0, JINFAN) is True

    assert engine.state.hero_zone(0, hero_card_zone_key(0, JINFAN)) == (), "区被清"
    assert heart in engine.state.discard, "铃进弃牌堆"
    assert tuple(engine.state.player(0).hand) == hand_before, "没有检索、没有获得"
    assert _deck_to_hand_moves(engine) == []


# ---------------------------------------------------------------------------
# 射却：其他角色的准备阶段，若其装备区里有牌 ⇒ 对其使用一张【杀】（无视防具）
# ---------------------------------------------------------------------------


def test_sheque_is_not_offered_without_a_legal_slash() -> None:
    """G1：手里与铃里都没有合法【杀】/ 其装备区为空 / 距离不够 ⇒ 都不发问。"""
    slash = _cards("slash")[0]
    armor = _cards("eight_diagrams")[0]

    # ① 有装备、但星甘宁手里没有【杀】，铃里也没有。
    state = _state(other_equip=(armor,), turn_seat=1)
    engine = Engine.from_state(state, seed=7)
    seat0 = Scripted(lambda query: None)
    run_turns(engine, [seat0, PassPlayer()], turns=1)
    assert _sheque_queries(seat0) == [], "付不起（一张【杀】都没有）⇒ 不问"

    # ② 手里有【杀】、但对方的装备区是空的。
    state = _state(hand=(slash,), turn_seat=1)
    engine = Engine.from_state(state, seed=7)
    seat0 = Scripted(lambda query: None)
    run_turns(engine, [seat0, PassPlayer()], turns=1)
    assert _sheque_queries(seat0) == [], "「若其装备区里有牌」不成立 ⇒ 不问"

    # ③ 距离照常：4 人环里座位 2 距座位 0 为 2，没有武器 ⇒ 够不着 ⇒ 不问。
    state = _state(hand=(slash,), seats=4, turn_seat=2)
    state.player(2).equip.append(armor)
    state.deck.remove(armor)
    engine = Engine.from_state(state, seed=7)
    seat0 = Scripted(lambda query: None)
    run_turns(
        engine,
        [seat0, PassPlayer(), PassPlayer(), PassPlayer()],
        turns=1,
    )
    assert _sheque_queries(seat0) == [], "距离限制照常：够不着 ⇒ 连问都不问"


def test_sheque_uses_a_slash_without_armor_effects() -> None:
    """正例：对其使用一张【杀】，且这一张**无视防具**（目标的【八卦阵】闭嘴）。"""
    slash = _cards("slash")[0]
    armor = _cards("eight_diagrams")[0]
    state = _state(hand=(slash,), other_equip=(armor,), turn_seat=1)
    engine = Engine.from_state(state, seed=7)
    seen: dict[str, Any] = {}

    def driver(query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == SHECUE:
            seen["activation"] = query
            return _activate(query, SHECUE)
        if query.kind == QueryKind.SELECT_CARDS:
            return _pick(query, (slash,))
        return _decline(query)

    seat0 = Scripted(driver)
    seat1 = Scripted(lambda query: None)
    run_until(
        engine,
        [seat0, seat1],
        lambda e: e.state.player(1).hp == 3,
    )

    assert seen["activation"].actor == 0
    assert engine.state.player(1).hp == 3, "【杀】命中（目标没有手牌可闪）"
    assert slash in engine.state.discard
    dodge = [
        query for query in seat1.queries if query.kind == QueryKind.DODGE
    ]
    assert len(dodge) == 1, "【闪】窗口照常开一次（空池也发一条询问，同既有口径）"
    assert [action.kind for action in dodge[0].legal_actions] == ["Pass"], (
        "无视防具 ⇒ 目标既没有【闪】可打、【八卦阵】的「视为使用【闪】」也不在候选里"
        "（只有放弃）——不挂 Tag.ARMOR_IGNORED 时这里会多出一条虚拟【闪】"
    )
    assert not [
        query
        for query in seat1.queries
        if query.kind == QueryKind.SKILL_ACTIVATION
    ], "防具的提供者面连同它的发动询问一起收掉"


def test_sheque_ignores_the_bazhen_virtual_armor() -> None:
    """射却的「无视防具」对卧龙诸葛【八阵】同样生效（用户 2026-12-07 窗口① 点名自查）。

    目标没有任何**实体**防具（只有一张武器，满足「其装备区里有牌」）、手里也没有【闪】：
    不挂 ``Tag.ARMOR_IGNORED`` 时，卧龙【八阵】（"视为装备着【八卦阵】"的候选模型）会把
    ``ActivateSkill`` 追加进【闪】窗口；贴着这个标签时它必须闭嘴——判据与真【八卦阵】
    **同一条**（``ctx.flags["ignore_armor"]``，由 ``steps._dodge_window`` 从帧标签抄写），
    故断言是"这一面只剩放弃"。

    末段是对照（防空绿）：同一个 ``state`` 上不带标签地重算一次【闪】候选，【八阵】必须
    在面里——两半合起来才证明"收掉它的是那个标签"，而不是"这个座位根本拿不到八阵"。
    """
    slash = _cards("slash")[0]
    weapon = _cards("green_dragon_blade")[0]
    state = _state(
        hand=(slash,),
        other_equip=(weapon,),
        other_hero=WOLONG,
        turn_seat=1,
    )
    engine = Engine.from_state(state, seed=7)
    seen: dict[str, Any] = {}

    def driver(query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == SHECUE:
            seen["activation"] = query
            return _activate(query, SHECUE)
        if query.kind == QueryKind.SELECT_CARDS:
            return _pick(query, (slash,))
        return _decline(query)

    seat0 = Scripted(driver)
    # 目标对【闪】窗口只答放弃：红测时若八阵真的进了面，也要走到最后一条断言才红
    # （否则 RecordingPlayer 会去点第一个候选，把失败推到别处）。
    seat1 = Scripted(_decline)
    run_until(
        engine,
        [seat0, seat1],
        lambda e: e.state.player(1).hp == 3,
    )

    assert seen["activation"].actor == 0
    assert engine.state.player(1).hp == 3, "【杀】命中（目标没有手牌可闪）"
    dodge = [query for query in seat1.queries if query.kind == QueryKind.DODGE]
    assert len(dodge) == 1, "【闪】窗口照常开一次"
    assert [action.kind for action in dodge[0].legal_actions] == ["Pass"], (
        "无视防具 ⇒ 【八阵】的「视为使用【闪】」也不在候选里（与真【八卦阵】同一条判据）"
    )
    assert not [
        query
        for query in seat1.queries
        if query.kind == QueryKind.SKILL_ACTIVATION
    ], "八阵是锁定技（不问「是否发动」）——这一整段连一条技能询问都不该有"

    # 对照：同一个局面上不带 ignore_armor 重算【闪】面 ⇒ 【八阵】在面里。
    with_bazhen = legal_actions_for(
        engine.state, 1, QueryKind.DODGE, answers_seq=1, payload=DodgeContext()
    )
    assert any(
        isinstance(action, ActivateSkill) and action.skill_id == BAZHEN
        for action in with_bazhen
    ), "没有标签时八阵确实会进【闪】候选（否则上一条断言是空绿）"


def test_sheque_composite_activation_uses_a_ling_only_slash() -> None:
    """射却的**预发动复合提交**：只有铃里有【杀】时，清单候选与提交都照常落到那张铃。

    用户 2026-12-22 报障（票 05）的前端症状是铃牌灰着点不动；服务端候选侧必须先把
    “铃-only 也进清单”钉死，否则前端修好了也只是点亮一个列不进的选项：
    ``PickProvide`` 的候选面走 :func:`provide_face`（手牌 + 铃 + 牌堆顶等价牌），
    这里在**手牌为空、仅铃有一张【杀】**的形状上，提交前端拼出的
    ``ActivateSkill(picks=(铃的【杀】,))``，断言它真的发起使用（目标掉血、牌进弃牌堆、
    铃离区）。
    """
    slash = _cards("slash")[0]
    armor = _cards("eight_diagrams")[0]
    state = _state(zone=(slash,), other_equip=(armor,), turn_seat=1)
    engine = Engine.from_state(state, seed=7)
    seen: dict[str, Any] = {}

    def driver(query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == SHECUE:
            seen["activation"] = query
            seen["manifest"] = tuple(
                query.activation_preactivations.get(SHECUE, ())
            )
            # 前端 `preactivation.js:buildPreativationAction` 拼出的复合动作。
            return ActivateSkill(
                skill_id=SHECUE,
                picks=(slash,),
                answers_seq=query.seq,
            )
        return _decline(query)

    seat0 = Scripted(driver)
    seat1 = Scripted(_decline)
    run_until(
        engine,
        [seat0, seat1],
        lambda e: e.state.player(1).hp == 3,
    )

    assert seen.get("activation") is not None, "只有铃里有【杀】也必须发【射却】的发动询问"
    manifest = seen["manifest"]
    assert manifest, "这一问要带预发动清单（前端一次提交 ActivateSkill 的前提）"
    assert manifest[0].kind == "card", manifest[0]
    assert str(slash) in manifest[0].pool[0].options, (
        "清单候选必须含铃里的那张【杀】（`provide_face` 的手牌等价区追加）"
    )
    assert engine.state.player(1).hp == 3, "预发动提交后真的发起使用并命中"
    assert slash in engine.state.discard, "这张铃【杀】用完照常进弃牌堆"
    assert engine.state.hero_zone(0, hero_card_zone_key(0, JINFAN)) == (), "那张铃离区"


def test_sheque_cancels_when_the_provide_face_is_empty() -> None:
    """兜底：走到「提供一张【杀】」那一步时面是空的 ⇒ 整条取消、零副作用。

    "付不起就不发问"由 ``ACTIVATION_PLANS`` 的 ``available`` 挡在候选期；这里单独钉住
    步骤层那一道（面空 ⇒ ``PickProvide.lo=1`` 不满足 ⇒ ``"cancel"``），两条闸门各一条断言。
    """
    armor = _cards("eight_diagrams")[0]
    state = _state(other_equip=(armor,), turn_seat=1)
    engine = Engine.from_state(state, seed=7)
    frame = Frame(
        kind=FrameKind.RESOLVE,
        data={"source": 1, "targets": (), "card": None, "skill_owner": 0},
        frame_id=0,
    )

    control = run_flow(engine, frame, SHECUE_FLOW, owner=0, timing=Timing.PHASE_PREPARE)

    assert control is None, "取消不是挂起（没有 effect 被跑）"
    assert engine.pending is None, "面空 ⇒ 连询问都不发"
    assert engine.state.player(0).card_use_counts.get("slash", 0) == 0, "没有发起使用"
    assert not [
        record for record in engine.records if record.kind == "timing"
    ], "零副作用：一条结算记录都不落"


# ---------------------------------------------------------------------------
# 剧本模式：**别的座位获得**【锦帆】后，放铃 / 用铃 / 亮铃要照常
# ---------------------------------------------------------------------------


def _pve_rule(seats: int = 2) -> RuleConfig:
    """剧本战斗的规则面（座位 0 = 友方主角，其余 = 敌方）：只给"获得技能"一个剧本 header。

    这不是在测胜负：本段的断言全部落在"某个座位获得技能之后"的候选 / 状态面上。
    """
    identities = tuple(
        Identity.ALLY if index == 0 else Identity.ENEMY for index in range(seats)
    )
    return RuleConfig(
        player_count=seats,
        mode=Mode.PVE,
        pve=PveConfig(
            identities=identities,
            principal=0,
            victory=PveVictory(kind=PveVictoryKind.ROUT),
        ),
    )


def _web_projection():
    """延迟导入接入层 ``sgs_web``（它不在 ``src`` 的安装面里，单跑本文件时要补 ``tools/``）。"""
    import sys
    from pathlib import Path

    tools = Path(__file__).resolve().parent.parent / "tools"
    if str(tools) not in sys.path:
        sys.path.insert(0, str(tools))
    from sgs_web import projection

    return projection


def test_a_granted_jinfan_works_for_another_seat_in_script_mode() -> None:
    """剧本模式里**别的座位获得**【锦帆】后，四条链路都照常（用户 2026-12-07 窗口①）。

    用户原话：「剧本模式中其他角色获得锦帆也要能正常使用」。按票面走**剧本模式的技能获得**
    那条路：:meth:`Engine.gain_skill` 写 ``Player.granted_skills``，载体解析产出
    ``GRANTED`` 实例（``_apply_opening_grants`` 对开局授予写的是同一格）。座位 1 = 不是座位 0、
    也不是星甘宁、甚至没有武将牌（剧本模式 AI 座位的合成武将形态）。

    四条链路分别断言：

    1. ① 的**放置**：它自己的弃牌阶段开始时发问、铃进**它自己**的武将牌；
    2. ② 的读口：``hand_like_cards`` 按区键序返回那几张铃；
    3. ② 的候选：出牌阶段是普通 ``UseCard``、【闪】窗口是普通响应候选（同一条来源，
       都不是特判）；
    4. 公开面：``seat_hero_zones`` 对全知 / 别的座位都下发 ``hand_equivalent`` 与牌面。
    """
    heart = _suit_hand(suits=("heart",))[0]
    slash = _cards("slash")[0]
    dodge = _cards("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=XING_GANNING),
            SeatSpec(hand=(heart, slash, dodge)),
        ],
        deck=deck_excluding(PACK, heart, slash, dodge),
        turn_seat=1,
        phase=Phase.DISCARD,
        rule_config=_pve_rule(),
    )
    engine = Engine.from_state(state, seed=7)

    assert engine.grant_skill(1, JINFAN) is True
    granted = [
        instance
        for instance in resolve_instances(engine.state)
        if instance.owner == 1 and instance.skill_id == JINFAN
    ]
    assert granted and granted[0].source.kind is SkillSourceKind.GRANTED, (
        "获得来的实例来源 = GRANTED（剧本模式的技能获得与觉醒 ☆ 技同一条载体链）"
    )

    # ①：走**真的**弃牌阶段开始流程（不是只往状态里写一个区）。
    seen: dict[str, Any] = {}

    def driver(query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == JINFAN:
            seen["activation"] = query
            return _activate(query, JINFAN)
        if query.kind == QueryKind.SELECT_CARDS and any(
            slot.card is not None and slot.card.card_id == heart for slot in query.slots
        ):
            return _pick(query, (heart,))
        return None

    seat1 = Scripted(driver)
    run_until(
        engine,
        [PassPlayer(), seat1],
        lambda e: bool(e.state.hero_zone(1, hero_card_zone_key(1, JINFAN))),
    )
    assert seen["activation"].actor == 1, "【锦帆】①问的是**获得技能的那个座位**"
    assert engine.state.hero_zone(1, hero_card_zone_key(1, JINFAN)) == (heart,), (
        "铃置于它自己的武将牌上（区的 owner = 技能持有者）"
    )

    # 再放两张原手牌（同一个唯一写入口）：【杀】钉出牌阶段候选、【闪】钉响应候选。
    assert (
        engine.place_on_hero_card(
            None,
            owner=1,
            skill_id=JINFAN,
            holder=1,
            cards=engine.state.refs((slash, dodge)),
        )
        is None
    )

    assert hand_like_cards(engine.state, 1) == (heart, slash, dodge), (
        "② 的唯一读口按区键序返回放置区里的全部牌"
    )
    play = legal_actions_for(engine.state, 1, QueryKind.PLAY_PHASE, answers_seq=1)
    assert any(
        isinstance(action, UseCard) and action.card.card_id == slash for action in play
    ), "出牌阶段：铃作为普通的 UseCard 进候选"
    dodge_face = legal_actions_for(
        engine.state, 1, QueryKind.DODGE, answers_seq=1, payload=DodgeContext()
    )
    assert any(
        isinstance(action, UseCard) and action.card.card_id == dodge
        for action in dodge_face
    ), "响应窗口：铃作为普通的【闪】候选进面（不需要技能特判）"

    projection = _web_projection()
    session = SimpleNamespace(engine=engine, human_seat=0, pack=PACK)
    for viewer in (None, 0, 1):
        zones = projection.seat_hero_zones(session, 1, viewer=viewer)
        assert zones and zones[0]["hand_equivalent"] is True, (
            f"viewer={viewer}：手牌等价区标志必须下发"
        )
        assert [card["card_id"] for card in zones[0]["cards"]] == [
            heart,
            slash,
            dodge,
        ], f"viewer={viewer}：铃是公开的，牌面给所有人"

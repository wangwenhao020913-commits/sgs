"""SP武将组1·马良：【自书】/【应援】（sp1-sunshangxiang-maliang 票 01；用户 2026-11-18 签）。

**【自书】一组**（锁定技：三条钩子，零询问）：

- ① 回合外（其他角色的回合）**获得牌**（`gains_card` 判据：落点是自己手牌、来源不限）
  ⇒ 给这次获得的**每一张**牌打「自书」标记（`CardTagType.ZISHU` 牌面标签）；
- ① 结算点 = **`PHASE_FINISH_END`**（**其他角色的结束阶段结束时**；bug-batch-2026q6 票 02
  按用户 2026-12-22 的要求从 `TURN_END` 移来，与「回合结束时」分开）+「回合角色存活 ∧
  ≠ 我」守卫：把**我手里带标记的牌**全部置入弃牌堆；回合角色阵亡 ⇒ **不弃置**
  （阵亡会跳过整个结束阶段 ⇒ `PHASE_FINISH_END` 根本不派发）；
- 标记寿命两条：**离开手牌即清**（`LEAVE_ZONE`，载体自己在 `MOVE_AFTER` 里调
  `clear_card_tags`）+ **当前回合结束后清除**（`TURN_AFTER_END` 簿记钩子；bug-batch-2026q6
  票 13 从下一回合的 `TURN_START` 移来，阵亡 / 翻面跳过也不残留）；
- ② 自己的回合内**获得牌**（来源不限）⇒ 摸一张（单独一次摸牌；一次获得 N 张仍只摸 1 张）；
  自书自己摸的那一张不再触发自己。

**【应援】一组**（触发技，钩子 + 一步选座位）：

- 触发点 = `MOVE_AFTER`（`reason=USE` ∧ 落点弃牌堆 ∧ 就是本次使用的那张）——移动版
  「置入弃牌堆**后**」的落点；装备牌（留装备区）/ 延时锦囊（进判定区）天然不触发；
- 效果 = 把**那张牌**从弃牌堆交给一名其他角色；**每种牌名每回合限一次**（`yingyuan_names`），
  **发动（提交）即占位、放弃不占位**；
- 牌名取**产物牌名**；转化牌交出的是它进弃牌堆的那批**来源实体牌**。

判据一律走外部缝：牌标签状态、`tag_add` / `card_move` 记录、询问载荷、`legal_actions`。
"""

from __future__ import annotations

from sgs.data import CardTagType, RuleConfig, Suit, load_content_pack, hero_skill_id
from sgs.engine import Engine
from sgs.skills import (
    CATALOG,
    RejudgeChooser,
    SeamKind,
    SkillSourceKind,
    resolve_instances,
)
from sgs.skills.hero_sp1 import (
    BAOBIAN,
    FANXIANG,
    HUANSHI,
    LIANGZHU,
    XIAHOUBA_PAOXIAO,
    XIAHOUBA_SHENSU,
    XIAHOUBA_TAOXIN,
    XIAOJI_SP,
    ZISHU,
    YINGYUAN,
)
from sgs.skills.hero_yijiang_2011 import POJUN_MARK, XUSHENG_POJUN
from sgs.state import (
    ActivateSkill,
    CardTag,
    EndPhase,
    FrameKind,
    MoveReason,
    Pass,
    Phase,
    SelectCards,
    SelectOption,
    SelectOptions,
    QueryKind,
    SubstituteJudgeCard,
    UseCard,
    WindowCause,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from support import (
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    ran_timing,
    run_queries,
    run_turns,
    run_until,
)

PACK = load_content_pack(deck_profile="standard_108")

MALIANG = "maliang"
ZISHU_TAG = CardTagType.ZISHU

# 座位约定：0 = 另一个角色（回合角色），1 = 马良，2 = 第三个角色。
ME = 1
OTHER = 2


def _cards(type_id: str) -> list[int]:
    return cards_of_type(PACK, type_id)


def _deck_excluding(*used: int) -> tuple[int, ...]:
    excluded = set(used)
    return tuple(card_id for card_id in range(len(PACK.deck.cards)) if card_id not in excluded)


def _state(
    *,
    hand: tuple[int, ...] = (),
    turn_seat: int | None = 0,
    phase: Phase = Phase.PLAY,
    seats: int = 3,
) -> tuple[Engine, list[int]]:
    """马良在座位 1、另一个角色在座位 0 的构造局面（返回引擎与"我"的手牌）。"""
    specs: list[SeatSpec] = [SeatSpec() for _ in range(seats)]
    specs[0] = SeatSpec()
    specs[ME] = SeatSpec(hero=MALIANG, hand=hand)
    if seats > 2:
        specs[OTHER] = SeatSpec()
    used = tuple(hand)
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=_deck_excluding(*used),
        turn_seat=turn_seat,
        phase=phase,
    )
    engine = Engine.from_state(state, seed=7)
    return engine, list(hand)


def _tag(engine: Engine, card_id: int, *, owner: int = ME) -> None:
    """给一张牌挂「自书」标签（走引擎唯一写入口，与技能同一条路）。"""
    engine.add_card_tag(
        card_id,
        CardTag(tag_type=ZISHU_TAG, owner=owner, skill_id=ZISHU),
    )


def _has_tag(state, card_id: int) -> bool:
    return any(tag.tag_type is ZISHU_TAG for tag in state.tags_of(card_id))


def _gain(engine: Engine, card_id: int, *, reason: MoveReason = MoveReason.DRAW) -> None:
    """把一张牌从牌堆送给座位 1（马良）——"获得牌"，走移动入口（会派发 MOVE_AFTER）。"""
    engine.move_in_frame(
        None,
        engine.state.refs((card_id,)),
        to_zone=ZoneRef(Zone.HAND, ME),
        reason=reason,
        owner=ME,
        actor=ME,
    )


# ---------------------------------------------------------------------------
# 数据面 / 声明
# ---------------------------------------------------------------------------


def test_maliang_lands_in_the_sp1_table_with_two_skills():
    """数据面：``sp1`` 表里一条马良（蜀 / 男 / 3 体力 / 真名马良），两条技能都在 CATALOG 里。"""
    from sgs.data import load_heroes

    table = load_heroes("sp1")
    heroes = [hero for hero in table.heroes if hero.id == MALIANG]
    assert len(heroes) == 1
    hero = heroes[0]
    assert (hero.kingdom.value, hero.gender.value, hero.hp_max) == ("shu", "male", 3)
    assert hero.true_name == "马良"
    assert hero.version == "sp1"
    assert hero.enabled is True
    assert [skill.id for skill in hero.skills] == ["zishu", "yingyuan"]
    assert all(hero_skill_id(MALIANG, skill.id) in CATALOG for skill in hero.skills)


def test_zishu_declares_the_card_text_verbatim_and_never_asks():
    """`requirement` 逐字（用户资产）+ 锁定技 + 三条钩子 + 没有流水线。"""
    definition = CATALOG[ZISHU]
    assert definition.requirement == (
        "锁定技，①其他角色的结束阶段结束时，你将本回合获得的牌置入弃牌堆；"
        "②你的回合内，当你不因此技能获得牌时，你摸一张牌。"
    )
    assert definition.locked is True
    assert definition.preactivated is False
    assert [hook.timing for hook in definition.hooks] == [
        Timing.MOVE_AFTER,
        Timing.PHASE_FINISH_END,
        Timing.TURN_AFTER_END,
    ]
    assert all(hook.flow is None for hook in definition.hooks), "锁定技：不造 SkillFlow"


def test_yingyuan_declares_the_card_text_verbatim_with_one_seat_step():
    """`requirement` 逐字 + 一步选座位流水线 + `step_requirements["seat"]`。"""
    definition = CATALOG[YINGYUAN]
    assert definition.requirement == (
        "当你于回合内使用牌结算结束置入弃牌堆时，你可以将之交给一名其他角色"
        "（每种牌名的牌每回合限一次）。"
    )
    assert definition.locked is False
    assert definition.preactivated is False, "首步是座位步：按【突袭】那一档不翻"
    assert definition.step_requirements == {"seat": "将之交给一名其他角色"}
    (hook,) = definition.hooks
    assert hook.timing is Timing.MOVE_AFTER
    assert hook.flow is not None
    assert [type(step).__name__ for step in hook.flow.steps] == ["PickSeats"]


# ---------------------------------------------------------------------------
# 【自书】① 打标记
# ---------------------------------------------------------------------------


def test_zishu_tags_every_gained_entity_card_outside_its_owners_turn():
    """回合外获得牌 ⇒ 这次获得的每一张都带「自书」标签。"""
    first, second = _cards("peach")[0], _cards("dodge")[0]
    engine, _ = _state(hand=())
    engine.move_in_frame(
        None,
        engine.state.refs((first, second)),
        to_zone=ZoneRef(Zone.HAND, ME),
        reason=MoveReason.LOSE,
        owner=ME,
        actor=0,
    )
    assert _has_tag(engine.state, first) and _has_tag(engine.state, second)


def test_zishu_does_not_tag_cards_gained_in_its_own_turn():
    """「其他角色的…」⇒ 自己的回合里获得的牌**不打标记**（改走 ② 的摸一张）。"""
    card = _cards("peach")[0]
    engine, _ = _state(hand=(), turn_seat=ME)
    _gain(engine, card)
    assert not _has_tag(engine.state, card)


def test_zishu_tags_and_discards_cards_gained_before_the_finish_phase_end_window():
    """bug-batch-2026q6 票 12：窗口**之前**的回合外获得照常打标，并在该时点弃置。"""
    card = _cards("peach")[0]
    engine, _ = _state(hand=(), turn_seat=0)
    _gain(engine, card)
    assert _has_tag(engine.state, card), "窗口尚未来到 ⇒ 打「自书」标记"
    engine._phase_finish_end()
    assert card in engine.state.discard, "结束阶段结束时把窗口内的获得弃置"
    assert not _has_tag(engine.state, card), "弃置离开手牌 ⇒ 寿命②顺手清标记"


def test_zishu_does_not_tag_cards_gained_after_the_finish_phase_end_window():
    """bug-batch-2026q6 票 12：结束阶段结束时的弃置窗口过去后，回合外获得的牌不再打标。

    典型 = 破军在 ``TURN_END`` 归还给马良的牌（发生在窗口之后）：旧实现只看"回合外获得"
    ⇒ 打上标记却再也不会被自书①弃置。
    """
    card = _cards("peach")[0]
    engine, _ = _state(hand=(), turn_seat=0)
    engine._phase_finish_end()
    _gain(engine, card)
    assert card in engine.state.player(ME).hand
    assert not _has_tag(engine.state, card), "窗口已过 ⇒ 不再打「自书」标记"


def test_zishu_window_resets_at_the_next_turn():
    """bug-batch-2026q6 票 12：窗口位作用域 = **一个回合**，下一回合重新打开。"""
    first, second = _cards("peach")[0], _cards("dodge")[0]
    engine, _ = _state(hand=(), turn_seat=0)
    engine._phase_finish_end()
    _gain(engine, first)
    assert not _has_tag(engine.state, first), "前置：第一回合的窗口已经过去"
    engine.state.turn_seat = OTHER
    engine._turn_start()
    _gain(engine, second)
    assert _has_tag(engine.state, second), "新回合的窗口尚未来到 ⇒ 照常打标"


def test_zishu_does_not_tag_cards_gained_after_the_turn_player_died():
    """bug-batch-2026q6 票 12：回合角色阵亡（跳过结束阶段）⇒ 本回合不会再有弃置窗口。"""
    card = _cards("peach")[0]
    engine, _ = _state(hand=(), turn_seat=0)
    engine.state.player(0).alive = False
    _gain(engine, card)
    assert not _has_tag(engine.state, card), "窗口不会再来 ⇒ 不给回合外获得的牌打标"


def test_zishu_marks_are_cleared_when_the_card_leaves_the_hand():
    """寿命②：离开手牌即清（弃置 / 交给别人 / 使用都算）。"""
    card = _cards("peach")[0]
    engine, _ = _state(hand=(card,))
    _tag(engine, card)
    assert _has_tag(engine.state, card), "前置：标签已挂上"
    engine.move_in_frame(
        None,
        engine.state.refs((card,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=ME,
        actor=ME,
    )
    assert not _has_tag(engine.state, card)


def test_zishu_tags_the_cards_gained_anywhere_in_the_operation():
    """票 04b：跨区分组的操作里"获得"不是首条移动 ⇒ 标记落在**真正获得的那张**上。

    构造：一条操作两条移动——先把我的一张手牌弃进弃牌堆，再从牌堆获得一张（回合外）。
    旧读法按首条移动的 ``event.card_ids`` 打标记 ⇒ 标记落在那张**刚弃掉**的牌上，真正获得
    的那张反而没有标记。
    """
    leaving = _cards("peach")[0]
    gained = _cards("dodge")[0]
    engine, _ = _state(hand=(leaving,), turn_seat=0)
    engine.begin_operation(None, ME)
    engine.move_in_frame(
        None,
        engine.state.refs((leaving,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=ME,
        actor=ME,
    )
    engine.move_in_frame(
        None,
        engine.state.refs((gained,)),
        to_zone=ZoneRef(Zone.HAND, ME),
        reason=MoveReason.DRAW,
        owner=ME,
        actor=ME,
    )
    engine.end_operation()
    assert _has_tag(engine.state, gained), "真正获得的那张带「自书」标记"
    assert leaving not in engine.state.player(ME).hand
    assert not _has_tag(engine.state, leaving), "没获得的那张不该被打标"


def test_zishu_clears_the_mark_when_the_hand_group_is_not_the_first_step():
    """票 04b：寿命②读整条操作——"离开手牌"不是首条移动时，带标记的那张照样清标记。

    构造：一条操作两条移动——先从牌堆获得一张（回合外），再把带标记的那张手牌弃掉。
    旧读法只看首条移动（来源 = 牌堆）⇒ ``_leaves_my_hand`` 为假，弃掉的那张留着过期标记。
    """
    tagged = _cards("peach")[0]
    gained = _cards("dodge")[0]
    engine, _ = _state(hand=(tagged,), turn_seat=0)
    _tag(engine, tagged)
    engine.begin_operation(None, ME)
    engine.move_in_frame(
        None,
        engine.state.refs((gained,)),
        to_zone=ZoneRef(Zone.HAND, ME),
        reason=MoveReason.DRAW,
        owner=ME,
        actor=ME,
    )
    engine.move_in_frame(
        None,
        engine.state.refs((tagged,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=ME,
        actor=ME,
    )
    engine.end_operation()
    assert tagged in engine.state.discard
    assert not _has_tag(engine.state, tagged), "离开手牌即清标记（首条不是手牌那组）"
    assert _has_tag(engine.state, gained), "同一条操作里获得的牌照常打标"


def test_zishu_marks_are_swept_at_the_end_of_the_current_turn():
    """寿命①：**当前回合结束后清除**（`TURN_AFTER_END` 簿记钩子）——牌留在手里、标记消失。

    bug-batch-2026q6 票 13：清扫点从"下一回合 `TURN_START`"改到当前回合末；这一条盖的是
    "当前角色阵亡 ⇒ 未被弃置"那一支留下的残标记：它不能活到下一个回合。
    """
    card = _cards("peach")[0]
    engine, _ = _state(hand=(card,), turn_seat=0)
    _tag(engine, card)
    engine._turn_after_end()
    assert card in engine.state.player(ME).hand, "清扫只去标记，不动牌"
    assert not _has_tag(engine.state, card)


# ---------------------------------------------------------------------------
# 【自书】① 结束阶段结束时弃置
# ---------------------------------------------------------------------------


def test_zishu_discards_every_tagged_card_at_the_other_finish_phase_end():
    """其他角色的结束阶段结束时 ⇒ 带标记的牌**全部**置入弃牌堆（不带标记的不动）。"""
    marked, clean = _cards("peach")[0], _cards("dodge")[0]
    engine, _ = _state(hand=(marked, clean), turn_seat=0)
    _tag(engine, marked)
    engine._phase_finish_end()
    assert marked in engine.state.discard
    assert clean in engine.state.player(ME).hand, "没带标记的牌不受影响"
    assert not _has_tag(engine.state, marked), "弃置离开手牌 ⇒ 寿命② 顺手清标记"


def test_zishu_discard_moved_off_turn_end_and_onto_finish_phase_end():
    """bug-batch-2026q6 票 02：弃置点从 `TURN_END` 移到 `PHASE_FINISH_END`。"""
    marked = _cards("peach")[0]
    engine, _ = _state(hand=(marked,), turn_seat=0)
    _tag(engine, marked)
    engine._turn_end()
    assert marked in engine.state.player(ME).hand, "回合结束时（TURN_END）不再弃置"
    engine._phase_finish_end()
    assert marked in engine.state.discard, "结束阶段结束时才弃置"


def test_zishu_does_not_discard_when_nothing_is_tagged():
    """没有带标记的牌 ⇒ 条件为假、连回调都不跑（零副作用）。"""
    clean = _cards("peach")[0]
    engine, _ = _state(hand=(clean,), turn_seat=0)
    engine._phase_finish_end()
    assert clean in engine.state.player(ME).hand


def test_zishu_does_not_discard_when_the_turn_player_died():
    """「如果当前角色阵亡，则不会弃置这些牌」——`PHASE_FINISH_END` 的存活守卫。"""
    marked = _cards("peach")[0]
    engine, _ = _state(hand=(marked,), turn_seat=0)
    _tag(engine, marked)
    engine.state.player(0).alive = False  # 回合角色已阵亡
    engine._phase_finish_end()
    assert marked in engine.state.player(ME).hand, "死者的结束阶段结束不弃置我的自书牌"


def test_zishu_does_not_fire_when_death_skips_the_finish_phase():
    """回合角色阵亡 ⇒ 剩余阶段整段跳过：`PHASE_FINISH_END` 不派发、自书①不触发、
    但**本回合结束后的清扫照样清掉标记**（bug-batch-2026q6 票 13）。"""
    marked = _cards("peach")[0]
    engine, _ = _state(hand=(marked,), turn_seat=0)
    _tag(engine, marked)
    engine.state.player(0).alive = False
    engine._round_start_pending = False  # 直接进入回合环的阵亡跳过分支
    engine._step_turn()
    assert not ran_timing(engine, Timing.PHASE_FINISH_END), "跳过结束阶段 ⇒ 时点不派发"
    assert marked in engine.state.player(ME).hand, "不满足弃置条件 ⇒ 自书牌保留"
    assert not _has_tag(engine.state, marked), "本回合结束后的清扫仍清掉标记（不跨回合）"


def test_zishu_discard_precedes_pojun_return_in_a_real_turn():
    """真实一回合：结束阶段结束时自书①弃置，`TURN_END` 的【破军】归还排在它之后。"""
    marked, returned = _cards("peach")[0], _cards("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="xusheng_mobile"),
            SeatSpec(hero=MALIANG, hand=(returned,)),
        ],
        deck=_deck_excluding(marked, returned) + (marked,),
        turn_seat=0,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=7)
    assert (
        engine.place_on_hero_card(
            None,
            owner=ME,
            skill_id=XUSHENG_POJUN,
            holder=ME,
            cards=state.refs((returned,)),
        )
        is None
    )
    assert engine.add_marker(
        None,
        ME,
        name=POJUN_MARK,
        source_seat=0,
        source_skill_id=XUSHENG_POJUN,
        effect=f"{XUSHENG_POJUN}_return",
    )
    players = [PassPlayer(), PassPlayer()]
    run_queries(
        engine,
        players,
        lambda e: ran_timing(e, Timing.PHASE_PLAY_START),
        limit=800,
    )
    # 座位 0 的回合里（回合开始清扫已过）马良获得一张牌 ⇒ 自书①给它打标记。
    engine.move_in_frame(
        None,
        engine.state.refs((marked,)),
        to_zone=ZoneRef(Zone.HAND, ME),
        reason=MoveReason.DRAW,
        owner=ME,
        actor=0,
    )
    assert _has_tag(engine.state, marked), "回合外获得 ⇒ 打「自书」标记"
    run_queries(
        engine,
        players,
        lambda e: ran_timing(e, Timing.TURN_AFTER_END),
        limit=800,
    )
    finish_end = next(
        record
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.PHASE_FINISH_END
    )
    turn_end = next(
        record
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.TURN_END
    )
    discards = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.to_zone.zone is Zone.DISCARD
        and any(card.card_id == marked for card in record.cards)
    ]
    returns = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.from_zone.zone is Zone.HERO
        and record.to_zone == ZoneRef(Zone.HAND, ME)
        and any(card.card_id == returned for card in record.cards)
    ]
    assert len(discards) == 1, "结束阶段结束时自书①把带标记的牌弃掉"
    assert len(returns) == 1, "TURN_END 的破军归还段把武将牌上的牌还给马良"
    assert finish_end.seq < discards[0].seq < turn_end.seq < returns[0].seq, (
        "顺序：结束阶段结束时（自书弃置）→ 回合结束时记录 → 破军归还"
    )
    assert marked in engine.state.discard
    assert returned in engine.state.player(ME).hand
    assert not _has_tag(engine.state, returned), (
        "票 12：破军归还在弃置窗口之后 ⇒ 不打「自书」标记，也不在本回合末被弃置"
    )


# ---------------------------------------------------------------------------
# 【自书】② 摸一张
# ---------------------------------------------------------------------------


def test_zishu_draws_one_card_per_gain_event_in_its_owner_turn():
    """自己回合内获得牌 ⇒ 摸一张（一次获得 2 张仍是**一次事件** ⇒ 只多摸 1 张）。"""
    first, second = _cards("peach")[0], _cards("dodge")[0]
    engine, _ = _state(hand=(), turn_seat=ME)
    hand_before = len(engine.state.player(ME).hand)
    engine.move_in_frame(
        None,
        engine.state.refs((first, second)),
        to_zone=ZoneRef(Zone.HAND, ME),
        reason=MoveReason.DRAW,
        owner=ME,
        actor=ME,
    )
    # 获得 2 张 + 摸 1 张 = 3 张（不是 4 张）。
    assert len(engine.state.player(ME).hand) == hand_before + 3


def test_zishu_does_not_recurse_on_its_own_draw():
    """自书自己摸的那一张不再触发自己（帧私有 guard）。"""
    card = _cards("peach")[0]
    engine, _ = _state(hand=(), turn_seat=ME)
    engine.move_in_frame(
        None,
        engine.state.refs((card,)),
        to_zone=ZoneRef(Zone.HAND, ME),
        reason=MoveReason.DRAW,
        owner=ME,
        actor=ME,
    )
    assert len(engine.state.player(ME).hand) == 2, "获得 1 + 摸 1，且摸的那张不再触发"


def test_zishu_tagged_cards_still_count_toward_the_hand_limit():
    """「自书」牌**仍是普通手牌**：reader 不是 HAND_COUNT（否则弃牌阶段会少弃）。"""
    from sgs.data import CARD_TAG_TYPES, CardTagReader
    from sgs.effects import hand_count

    spec = CARD_TAG_TYPES[ZISHU_TAG]
    assert spec.reader is CardTagReader.SKILL_LOCAL
    card = _cards("peach")[0]
    engine, _ = _state(hand=(card,))
    _tag(engine, card)
    assert hand_count(engine.state, engine.state.player(ME)) == 1


# ---------------------------------------------------------------------------
# 【应援】
# ---------------------------------------------------------------------------


class _Yingyuan:
    """座位 1 的脚本：出牌阶段打出一张【杀】指定座位 0，应援询问答"发动"、座位选 0。"""

    def __init__(self, state, *, use_card: int, activate: bool = True, seat: int = 0):
        self._state = state
        self.use_card = use_card
        self.activate = activate
        self.seat = seat
        self.used = False
        self.asked = 0
        self.seat_options: list[tuple[str, ...]] = []

    def respond(self, query):
        if query.kind == "PLAY_PHASE":
            if not self.used:
                self.used = True
                return UseCard(
                    card=self._state.card(self.use_card),
                    targets=(0,),
                    answers_seq=query.seq,
                )
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        if query.kind == "SKILL_ACTIVATION":
            self.asked += 1
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == YINGYUAN:
                    if self.activate:
                        return action
                    break
            return _pass(query)
        if query.kind == "SELECT_OPTION":
            values = tuple(getattr(query, "options", ()) or ())
            self.seat_options.append(values)
            wanted = f"seat:{self.seat}"
            for action in query.legal_actions:
                if isinstance(action, SelectOption) and action.choice == wanted:
                    return action
            return _pass(query)
        return _pass(query)


def _pass(query):
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    return query.legal_actions[0]


def test_yingyuan_hands_the_used_card_to_another_character():
    """使用【杀】结算结束进弃牌堆 ⇒ 交给座位 0 的手牌（并记该牌名已用过）。"""
    slash = _cards("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hero=MALIANG, hand=(slash,)), SeatSpec()],
        deck=_deck_excluding(slash),
        turn_seat=ME,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=11)
    script = _Yingyuan(state, use_card=slash, seat=0)
    players = [PassPlayer(), script, PassPlayer()]
    run_queries(engine, players, lambda e: slash in e.state.player(0).hand)
    assert script.asked >= 1, "应援必须被问一次"
    assert slash in engine.state.player(0).hand, "那张用过的【杀】被交给了座位 0"
    assert engine.state.player(ME).yingyuan_names == ("slash",)


def _yingyuan_condition_frame(engine: Engine, card_id: int):
    """构造一份"这张牌刚进弃牌堆"的 MOVE_AFTER 帧（只喂条件，不驱动整局）。"""
    from types import SimpleNamespace

    from sgs.skills.catalog import MATCH_OWNER_KEY
    from sgs.skills.move_after import MOVE_EVENT_KEY, MoveEvent

    event = MoveEvent(
        cards=(engine.state.card(card_id),),
        from_zone=ZoneRef(Zone.PROCESSING),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.USE,
        owner=ME,
        after_holder=None,
        actor=ME,
    )
    return SimpleNamespace(
        # 承载帧必须是 **USE 帧**（打出走 PLAY 帧 ⇒ 别人的响应不算）。
        kind=FrameKind.USE,
        data={
            MATCH_OWNER_KEY: ME,
            "skill_owner": ME,
            "card": engine.state.card(card_id),
            "source": ME,
            "targets": (),
            MOVE_EVENT_KEY: event,
        },
    )


def test_yingyuan_condition_refuses_a_name_that_was_already_used_this_turn():
    """每种牌名每回合一次：本回合已发动过的牌名 ⇒ 条件为假（连问都不问）。"""
    from sgs.skills.hero_sp1 import _yingyuan_condition

    card = _cards("ex_nihilo")[0]
    engine, _ = _state(hand=(card,), turn_seat=ME)
    assert _yingyuan_condition(engine, _yingyuan_condition_frame(engine, card)) is True
    engine.state.player(ME).yingyuan_names = ("ex_nihilo",)
    assert _yingyuan_condition(engine, _yingyuan_condition_frame(engine, card)) is False


def test_yingyuan_declining_does_not_spend_the_name():
    """放弃不占位：`yingyuan_names` 只在**提交点**写 ⇒ 没发动过就仍可发动。"""
    card = _cards("ex_nihilo")[0]
    engine, _ = _state(hand=(card,), turn_seat=ME)
    frame = _yingyuan_condition_frame(engine, card)
    from sgs.skills.hero_sp1 import _yingyuan_condition

    assert _yingyuan_condition(engine, frame) is True
    assert engine.state.player(ME).yingyuan_names == (), "只是问了一句，不占位"
    assert frame.data.get("yingyuan_done") is None


def test_yingyuan_records_a_fire_slash_under_the_slash_family_key():
    """【杀】族共用一个牌名计数键：火【杀】记成 ``slash``，不是 ``fire_slash``。"""
    pack = load_content_pack(deck_profile="standard_ex_160")
    fire_slash = cards_of_type(pack, "fire_slash")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(),
            SeatSpec(hero=MALIANG, hand=(fire_slash,)),
            SeatSpec(),
        ],
        deck=deck_excluding(pack, fire_slash),
        turn_seat=ME,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=19)
    script = _Yingyuan(state, use_card=fire_slash, seat=0)
    run_queries(
        engine,
        [PassPlayer(), script, PassPlayer()],
        lambda e: fire_slash in e.state.player(0).hand,
    )
    assert script.asked >= 1, "应援必须被问一次"
    assert engine.state.player(ME).yingyuan_names == ("slash",), (
        "火【杀】与普通【杀】在牌名计数上同属【杀】族"
    )


def test_yingyuan_condition_treats_fire_and_thunder_slashes_as_the_slash_name():
    """条件读点：本回合已发动过【杀】族 ⇒ 火 / 雷【杀】都不再触发。"""
    from sgs.skills.hero_sp1 import _yingyuan_condition

    pack = load_content_pack(deck_profile="standard_ex_160")
    fire_slash = cards_of_type(pack, "fire_slash")[0]
    thunder_slash = cards_of_type(pack, "thunder_slash")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(),
            SeatSpec(hero=MALIANG, hand=(fire_slash, thunder_slash)),
            SeatSpec(),
        ],
        deck=deck_excluding(pack, fire_slash, thunder_slash),
        turn_seat=ME,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=20)
    engine.state.player(ME).yingyuan_names = ("slash",)
    for card in (fire_slash, thunder_slash):
        assert _yingyuan_condition(engine, _yingyuan_condition_frame(engine, card)) is False


def test_yingyuan_does_not_ask_again_after_the_slash_family_was_used_this_turn():
    """本回合先普通【杀】再火【杀】（连弩解限）：【杀】族合计只授予一次。"""
    pack = load_content_pack(deck_profile="standard_ex_160")
    slash = cards_of_type(pack, "slash")[0]
    fire_slash = cards_of_type(pack, "fire_slash")[0]
    crossbow = cards_of_type(pack, "crossbow")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(),
            SeatSpec(
                hero=MALIANG,
                hand=(slash, fire_slash),
                equip=(crossbow,),
            ),
            SeatSpec(),
        ],
        deck=deck_excluding(pack, slash, fire_slash, crossbow),
        turn_seat=ME,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=21)

    class _TwoSlashes:
        """座位 1（马良）：依次用普通【杀】、火【杀】指定座位 0，应援问就发动。"""

        def __init__(self):
            self.uses = 0
            self.asked = 0

        def respond(self, query):
            if query.kind == "PLAY_PHASE":
                if self.uses < 2:
                    card_id = (slash, fire_slash)[self.uses]
                    self.uses += 1
                    return UseCard(
                        card=state.card(card_id),
                        targets=(0,),
                        answers_seq=query.seq,
                    )
                return next(a for a in query.legal_actions if isinstance(a, EndPhase))
            if query.kind == "SKILL_ACTIVATION":
                self.asked += 1
                for action in query.legal_actions:
                    if isinstance(action, ActivateSkill) and action.skill_id == YINGYUAN:
                        return action
            if query.kind == "SELECT_OPTION":
                for action in query.legal_actions:
                    if isinstance(action, SelectOption) and action.choice == "seat:0":
                        return action
            return _pass(query)

    script = _TwoSlashes()
    run_queries(
        engine,
        [PassPlayer(), script, PassPlayer()],
        lambda e: script.uses == 2
        and e.pending is not None
        and e.pending.kind == "PLAY_PHASE",
    )
    assert script.asked == 1, "【杀】族已经占位，第二张【杀】不再问"
    assert engine.state.player(ME).yingyuan_names == ("slash",)
    assert slash in engine.state.player(0).hand, "第一次的【杀】被交出去"
    assert fire_slash not in engine.state.player(0).hand, "第二次的【杀】没有被交出去"


# ---------------------------------------------------------------------------
# SP孙尚香【良助】（sp1-sunshangxiang-maliang 票 02；用户 2026-11-18 签 Q1–Q5 / Q7）
# ---------------------------------------------------------------------------

SUNSHANGXIANG = "sunshangxiang_sp"


def _liangzhu_frame(*, recoverer: int, amount: int, owner: int = ME):
    """构造一份"回复者刚回复了 ``amount`` 点"的 RECOVER_AFTER 帧（只喂条件）。"""
    from types import SimpleNamespace

    from sgs.skills.catalog import MATCH_OWNER_KEY, RECOVERED_AMOUNT_KEY

    return SimpleNamespace(
        data={
            MATCH_OWNER_KEY: owner,
            "skill_owner": owner,
            "source": recoverer,
            "targets": (recoverer,),
            "card": None,
            RECOVERED_AMOUNT_KEY: amount,
        }
    )


def _sp_state(*, turn_seat: int | None = 0, phase: Phase = Phase.PLAY, seats: int = 3):
    """座位 1 = SP孙尚香、座位 0 = 回复者（体力 2/3）的构造局面。"""
    specs = [SeatSpec(hp=2) for _ in range(seats)]
    specs[ME] = SeatSpec(hero=SUNSHANGXIANG)
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=_deck_excluding(),
        turn_seat=turn_seat,
        phase=phase,
    )
    return Engine.from_state(state, seed=5)


def test_sunshangxiang_sp_lands_in_the_sp1_table_with_three_skills():
    """数据面：``sp1`` 表里的 SP孙尚香（蜀 / 女 / 3 体力 / 真名孙尚香 / 三条技能，枭姬是 ☆）。"""
    from sgs.data import load_heroes

    table = load_heroes("sp1")
    hero = next(h for h in table.heroes if h.id == SUNSHANGXIANG)
    assert (hero.kingdom.value, hero.gender.value, hero.hp_max) == ("shu", "female", 3)
    assert (hero.name, hero.true_name, hero.version) == ("SP孙尚香", "孙尚香", "sp1")
    assert [skill.id for skill in hero.skills] == ["liangzhu", "fanxiang", "xiaoji"]
    granted = {skill.id: skill.granted_by for skill in hero.skills}
    assert granted["xiaoji"] == "fanxiang", "☆枭姬只由【返乡】授予"


def test_liangzhu_declares_the_card_text_verbatim_with_one_option_step():
    definition = CATALOG[LIANGZHU]
    assert definition.requirement == (
        "当一名角色于其出牌阶段内回复体力后，你可以选择一项：1.摸一张牌；2.令其摸两张牌。"
    )
    assert definition.locked is False
    assert definition.preactivated is False
    (hook,) = definition.hooks
    assert hook.timing is Timing.RECOVER_AFTER
    assert [type(step).__name__ for step in hook.flow.steps] == ["PickOption"]
    assert definition.step_requirements == {"option": "选择一项：1.摸一张牌；2.令其摸两张牌"}


def test_liangzhu_needs_the_recoverers_own_play_phase():
    """「于**其**出牌阶段内」= 回复者自己的出牌阶段（一手：华佗【青囊】不能触发）。"""
    from sgs.skills.hero_sp1 import _liangzhu_condition

    engine = _sp_state(turn_seat=0, phase=Phase.PLAY)
    assert _liangzhu_condition(engine, _liangzhu_frame(recoverer=0, amount=1)) is True
    # 回复者不是回合角色（青囊那一手）⇒ 不触发
    assert _liangzhu_condition(engine, _liangzhu_frame(recoverer=ME, amount=1)) is False
    # 回合角色在自己的出牌阶段以外回复 ⇒ 不触发
    engine.state.phase = Phase.DRAW
    assert _liangzhu_condition(engine, _liangzhu_frame(recoverer=0, amount=1)) is False


def test_liangzhu_ignores_a_zero_point_recovery():
    """用户 2026-11-18 签 Q7：满体力时压出的"回复 0 点"不算回复事件。"""
    from sgs.skills.hero_sp1 import _liangzhu_condition

    engine = _sp_state(turn_seat=0, phase=Phase.PLAY)
    assert _liangzhu_condition(engine, _liangzhu_frame(recoverer=0, amount=0)) is False


class _DrawHost:
    """只记录"谁摸了几张"的最小宿主（效果面单测；引擎整局由其他用例覆盖）。"""

    def __init__(self, state):
        self.state = state
        self.drawn: list[tuple[int, int]] = []

    def draw_for_hand(self, frame, seat, n):  # noqa: ANN001, D401
        self.drawn.append((int(seat), int(n)))
        return True


def _recover_state():
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=2),
            SeatSpec(hero=SUNSHANGXIANG),
            SeatSpec(),
        ],
        deck=_deck_excluding(),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    return state


def test_liangzhu_option_two_draws_two_for_the_recoverer_and_records_the_fact():
    """选项 2：**回复者**摸两张 + 记"我对这个座位用过良助②"（整局按座位）。"""
    from sgs.skills.hero_sp1 import _liangzhu_effect, liangzhu_used_on

    state = _recover_state()
    engine = Engine.from_state(state, seed=3)
    host = _DrawHost(engine.state)
    frame = _liangzhu_frame(recoverer=0, amount=1)
    assert _liangzhu_effect(host, frame, {"option": "liangzhu:draw_two"}) is True
    assert host.drawn == [(0, 2)], "摸两张的是**回复者**（座位 0），不是孙尚香"
    assert liangzhu_used_on(engine.state, ME, 0) is True
    assert liangzhu_used_on(engine.state, ME, OTHER) is False, "只记被选中的那个座位"
    # 重入（挂起续跑）不重摸：游标在摸牌之前就写了
    assert _liangzhu_effect(host, frame, {"option": "liangzhu:draw_two"}) is None
    assert host.drawn == [(0, 2)]


def test_liangzhu_option_one_draws_one_for_the_owner_and_records_nothing():
    """选项 1：**我**摸一张，且**不**记事实（用户 2026-11-18 签 Q1）。"""
    from sgs.skills.hero_sp1 import _liangzhu_effect, liangzhu_used_on

    state = _recover_state()
    engine = Engine.from_state(state, seed=3)
    host = _DrawHost(engine.state)
    frame = _liangzhu_frame(recoverer=0, amount=1)
    assert _liangzhu_effect(host, frame, {"option": "liangzhu:draw_one"}) is True
    assert host.drawn == [(ME, 1)]
    assert liangzhu_used_on(engine.state, ME, 0) is False


def test_fanxiang_awakens_raises_the_max_then_heals_then_swaps_the_skill():
    """【返乡】觉醒：先 +1 上限、再回复 1 点，然后失去【良助】、获得 ☆【枭姬】。"""
    from sgs.skills.hero_sp1 import LIANGZHU, XIAOJI_SP, liangzhu_used_on

    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=2),
            SeatSpec(hero=SUNSHANGXIANG, hp=1, hp_max=3),
            SeatSpec(),
        ],
        deck=_deck_excluding(),
        turn_seat=ME,
        phase=Phase.PREPARE,
    )
    engine = Engine.from_state(state, seed=9)
    # 前置：座位 0 已受伤 ∧ 我对他用过良助②（整局位段）
    from sgs.skills.catalog import instance_key, resolve_instances

    for instance in resolve_instances(state):
        if instance.owner == ME and instance.skill_id == LIANGZHU:
            state.skill_state[instance_key(instance)] = 1 << (36 + 0)
    assert liangzhu_used_on(state, ME, 0) is True

    players = [PassPlayer() for _ in range(3)]
    run_queries(
        engine,
        players,
        lambda e: XIAOJI_SP in e.state.player(ME).granted_skills,
    )
    player = engine.state.player(ME)
    assert player.hp_max == 4 and player.hp == 2, "先 +1 上限、再回复 1 点（1/3 → 2/4）"
    assert LIANGZHU in player.lost_skills
    assert XIAOJI_SP in player.granted_skills


def test_sp_xiaoji_reuses_the_standard_declaration_and_removes_equipment():
    """☆【枭姬】：与标准 / 界**同一条回调**；失去自己的装备即问、答发动摸两张。"""
    from sgs.skills.move_after import XIAOJI_FLOW
    from sgs.skills.hero_sp1 import XIAOJI_SP as SP_XIAOJI

    definition = CATALOG[SP_XIAOJI]
    (hook,) = definition.hooks
    assert hook.flow is XIAOJI_FLOW, "同一条零步流水线"
    assert definition.requirement == CATALOG["hero.sunshangxiang.xiaoji"].requirement


def test_yingyuan_never_hands_over_a_card_another_seat_played_in_response():
    """用户实机报障（2026-11-18）：**别人响应打出的牌**不算「你使用的牌」。

    场景：马良对座位 0 使用【杀】→ 座位 0 **打出**【闪】→ 那张【闪】进弃牌堆。
    打出与使用共用 `MoveReason.USE`（`Engine.move_played_card_to_discard` 与
    `move_processing_card_to_discard` 都写 `USE`）⇒ 只判"进弃牌堆的原因"会把这次响应误判成
    "我使用的牌"。【杀】自己被弃置时可以触发【应援】（发动的玩家可以选它），但**【闪】不行**。
    """
    slash, dodge = _cards("slash")[0], _cards("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(dodge,)),
            SeatSpec(hero=MALIANG, hand=(slash,)),
            SeatSpec(),
        ],
        deck=_deck_excluding(slash, dodge),
        turn_seat=ME,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=21)

    class _SlashAndActivate:
        """座位 1（马良）：用一张【杀】指定座位 0；【应援】每次问都发动、目标选座位 0。"""

        def __init__(self):
            self.used = False
            self.asked = 0

        def respond(self, query):
            if query.kind == "PLAY_PHASE":
                if not self.used:
                    self.used = True
                    return UseCard(
                        card=state.card(slash),
                        targets=(0,),
                        answers_seq=query.seq,
                    )
                return next(a for a in query.legal_actions if isinstance(a, EndPhase))
            if query.kind == "SKILL_ACTIVATION":
                self.asked += 1
                for action in query.legal_actions:
                    if isinstance(action, ActivateSkill) and action.skill_id == YINGYUAN:
                        return action
            if query.kind == "SELECT_OPTION":
                for action in query.legal_actions:
                    if isinstance(action, SelectOption) and str(action.choice) == "seat:0":
                        return action
            return _pass(query)

    class _DodgeResponder:
        """座位 0：被【杀】指定时用【闪】响应（`_dodge` 窗口的候选是 `UseCard`）。"""

        def respond(self, query):
            if query.kind == "DODGE":
                for action in query.legal_actions:
                    card = getattr(action, "card", None)
                    if isinstance(action, UseCard) and getattr(card, "card_id", None) == dodge:
                        return action
            return _pass(query)

    script = _SlashAndActivate()
    players = [_DodgeResponder(), script, PassPlayer()]
    run_queries(engine, players, lambda e: dodge in e.state.discard)
    # 让【杀】自己那次应援把牌交出去（再走几步），再看谁拿到了什么。
    run_queries(engine, players, lambda e: bool(e.state.player(0).hand) or e.finished)
    for player in engine.state.players:
        assert dodge not in player.hand, "别人打出的【闪】绝不能被【应援】交出去"
    assert dodge in engine.state.discard or dodge in engine.state.processing, (
        "那张【闪】留在弃牌堆（或结算收尾的中间态）"
    )


# ---------------------------------------------------------------------------
# SP武将组1·诸葛瑾：【弘援】/【明哲】（zhugejin-sp-mou 票 01；用户 2026-12-05 签 Q1–Q6）
#
# 【弘援】= 摸牌阶段的阶段体入口 + 一步选座流水线（1–2 名**其他**角色）；「少摸一张」是代价，
# 本阶段摸牌数 < 1 时连"是否发动"都不问（Q2）。【明哲】= D 族零步流水线（逐张触发）：只在
# **回合外**、原因只认使用 / 打出（同 `USE`）与弃置、且失去的是**红色**牌。
# ---------------------------------------------------------------------------

ZHUGEXIN = "zhugejin"
HONGYUAN = hero_skill_id(ZHUGEXIN, "hongyuan")
MINGZHE = hero_skill_id(ZHUGEXIN, "mingzhe")


def _red_card() -> int:
    """牌堆里第一张红色牌的 ``card_id``（按花色派生颜色，不手抄牌名）。"""
    from sgs.data import color_of_suit

    return next(
        index
        for index, card in enumerate(PACK.deck.cards)
        if color_of_suit(card.suit).value == "red"
    )


def _black_card() -> int:
    from sgs.data import color_of_suit

    return next(
        index
        for index, card in enumerate(PACK.deck.cards)
        if color_of_suit(card.suit).value == "black"
    )


def test_zhugejin_lands_in_the_sp1_table_with_three_skills():
    """数据面：``sp1`` 表里一条诸葛瑾（吴 / 男 / 3 体力 / 真名诸葛瑾），三条已实现技能。

    【缓释】按用户 2026-12-05 D1① 先**摘出**、等框架票 `03-huanshi-rejudge-window.md`；
    框架落地后由票 05 接回（`Status: resolved` / 提交 `2841262`），故现在是三条。
    """
    from sgs.data import load_heroes

    table = load_heroes("sp1")
    heroes = [hero for hero in table.heroes if hero.id == ZHUGEXIN]
    assert len(heroes) == 1
    hero = heroes[0]
    assert (hero.kingdom.value, hero.gender.value, hero.hp_max) == ("wu", "male", 3)
    assert hero.name == "诸葛瑾" and hero.true_name == "诸葛瑾"
    assert hero.version == "sp1"
    assert hero.enabled is True
    assert [skill.id for skill in hero.skills] == ["huanshi", "hongyuan", "mingzhe"]
    assert all(hero_skill_id(ZHUGEXIN, skill.id) in CATALOG for skill in hero.skills)


def test_hongyuan_declares_the_card_text_verbatim_with_one_seat_step():
    """`requirement` 逐字 + 一步选座流水线 + `step_requirements["seat"]`。"""
    definition = CATALOG[HONGYUAN]
    assert definition.requirement == (
        "摸牌阶段，你可以少摸一张牌，令至多两名其他角色各摸一张牌"
    )
    assert definition.locked is False
    assert definition.preactivated is False, "首步是座位步：按【突袭】那一档不翻"
    assert definition.step_requirements == {"seat": "选择至多两名其他角色，各摸一张牌"}
    (hook,) = definition.hooks
    assert hook.timing is Timing.PHASE_DRAW
    assert hook.flow is not None and hook.condition is not None, "代价闸住在 condition 里"
    assert [type(step).__name__ for step in hook.flow.steps] == ["PickSeats"]


def test_mingzhe_declares_three_legs_on_one_zero_step_flow():
    """【明哲】= 三条腿共用同一条零步流水线（2026-12-16 收口：使用 / 打出 / 弃置）。

    旧形状只有一条 ``MOVE_AFTER`` 钩子 ⇒ 「因使用而失去」要等**整次结算跑完**才问（用户
    实机报障），且「回合外」那道闸挂在 ``trigger`` 上、被逐张计数绕过（回合内也触发）。
    现在：使用挂 ``USE_ON_USE``、打出挂 ``PLAY_ON_PLAY``、弃置挂 ``MOVE_AFTER``，三条腿都读
    同一句「回合外」判据。
    """
    definition = CATALOG[MINGZHE]
    assert definition.locked is False
    assert definition.requirement == "摸一张牌"
    assert [hook.timing for hook in definition.hooks] == [
        Timing.USE_ON_USE,
        Timing.PLAY_ON_PLAY,
        Timing.MOVE_AFTER,
    ]
    for hook in definition.hooks:
        assert hook.flow is not None and hook.flow.steps == (), "零步流水线（逐张住 effect）"
        assert hook.condition is not None, "三条腿都自带闸门（回合外 + 红色 + 原因）"


class _HongyuanPlayer:
    """【弘援】脚本玩家：发动 + 一次座位多选（``seats`` 里的座位）。"""

    def __init__(self, *, seats: tuple[int, ...] = (1, 2), activate: bool = True) -> None:
        self.seats = seats
        self.activate = activate
        self.queries: list = []

    def respond(self, query):
        if query.kind == "SKILL_ACTIVATION" and query.skill_id == HONGYUAN:
            self.queries.append(query)
            if self.activate:
                for action in query.legal_actions:
                    if getattr(action, "kind", None) == "ActivateSkill":
                        return action
            return next(a for a in query.legal_actions if isinstance(a, Pass))
        if query.kind == "SELECT_OPTIONS" and str(query.skill_id).startswith("hongyuan:"):
            choices = tuple(f"seat:{seat}" for seat in self.seats if f"seat:{seat}" in query.options)
            if choices:
                return SelectOptions(choices=choices, answers_seq=query.seq)
            return next(a for a in query.legal_actions if isinstance(a, Pass))
        if query.kind == "PLAY_PHASE":
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        return _pass(query)


def _hongyuan_state(*, deck: tuple[int, ...]) -> object:
    return build_state(
        pack=PACK,
        seats=[SeatSpec(hero=ZHUGEXIN), SeatSpec(), SeatSpec()],
        deck=deck,
        turn_seat=0,
    )


def test_hongyuan_shaves_one_draw_and_gives_two_others_one_card_each():
    """正例：自己少摸一张（2 → 1）、两名其他角色各摸一张。"""
    from support import ran_timing

    deck = tuple(range(20, 40))
    engine = Engine.from_state(_hongyuan_state(deck=deck), seed=7)
    player = _HongyuanPlayer(seats=(1, 2))
    run_queries(
        engine,
        [player, PassPlayer(), PassPlayer()],
        lambda e: ran_timing(e, Timing.PHASE_DRAW_END),
    )

    assert len(player.queries) == 1, "问一次「是否发动」"
    assert len(engine.state.player(0).hand) == 1, "少摸一张 ⇒ 本阶段只摸到 1 张"
    assert len(engine.state.player(1).hand) == 1
    assert len(engine.state.player(2).hand) == 1


def test_hongyuan_can_pick_a_single_other_character():
    """「至多两名」⇒ 只选 1 名也合法（照常少摸一张）。"""
    from support import ran_timing

    deck = tuple(range(20, 40))
    engine = Engine.from_state(_hongyuan_state(deck=deck), seed=7)
    player = _HongyuanPlayer(seats=(1,))
    run_queries(
        engine,
        [player, PassPlayer(), PassPlayer()],
        lambda e: ran_timing(e, Timing.PHASE_DRAW_END),
    )
    assert len(engine.state.player(0).hand) == 1
    assert len(engine.state.player(1).hand) == 1
    assert engine.state.player(2).hand == []


def test_declining_hongyuan_draws_two_cards():
    """反例：答"不发动"⇒ 正常摸两张、别人手牌不动。"""
    from support import ran_timing

    deck = tuple(range(20, 40))
    engine = Engine.from_state(_hongyuan_state(deck=deck), seed=7)
    player = _HongyuanPlayer(activate=False)
    run_queries(
        engine,
        [player, PassPlayer(), PassPlayer()],
        lambda e: ran_timing(e, Timing.PHASE_DRAW_END),
    )
    assert player.queries, "先问过、被拒绝"
    assert list(engine.state.player(0).hand) == list(deck[:2])
    assert engine.state.player(1).hand == [] and engine.state.player(2).hand == []


def test_hongyuan_is_not_offered_when_the_draw_count_is_zero():
    """代价闸（用户 Q2）：「少摸」付不起（本阶段摸牌数 0）⇒ 连"是否发动"都不问。

    这条是**界突袭（少摸任意张）之后**的局面——`set_draw_phase_count(0)` 把本阶段摸牌数
    扣到 0，弘援的 cost 因此付不出。
    """
    from support import ran_timing

    deck = tuple(range(20, 40))
    engine = Engine.from_state(_hongyuan_state(deck=deck), seed=7)
    engine.set_draw_phase_count(0, 0)
    player = _HongyuanPlayer(seats=(1, 2))
    run_queries(
        engine,
        [player, PassPlayer(), PassPlayer()],
        lambda e: ran_timing(e, Timing.PHASE_DRAW_END),
    )
    assert player.queries == [], "付不起 cost ⇒ 不问"
    assert engine.state.player(0).hand == [], "摸牌数 0 ⇒ 本阶段一张都不摸"
    assert engine.state.player(1).hand == [] and engine.state.player(2).hand == []


class _MingzhePlayer:
    """【明哲】脚本玩家：每次触发都发动（第 2 张起走「再发动一次」）。"""

    def __init__(self) -> None:
        self.queries: list = []

    def respond(self, query):
        if query.kind == "SKILL_ACTIVATION" and query.skill_id == MINGZHE:
            self.queries.append(query)
            for action in query.legal_actions:
                if getattr(action, "kind", None) == "ActivateSkill":
                    return action
        if query.kind == "SELECT_OPTION" and str(query.skill_id).startswith(MINGZHE):
            self.queries.append(query)
            for action in query.legal_actions:
                if not isinstance(action, Pass):
                    return action
        if query.kind == "PLAY_PHASE":
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        return _pass(query)


def _lose_from_hand(engine, cards: tuple[int, ...], *, reason: MoveReason) -> None:
    """把座位 0 的这几张手牌移进牌堆（走移动入口 ⇒ 会派发「失去牌后」）。"""
    engine.move_in_frame(
        None,
        engine.state.refs(cards),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=reason,
        owner=0,
        actor=0,
    )


def _mingzhe_state(*, hand: tuple[int, ...], turn_seat: int) -> object:
    return build_state(
        pack=PACK,
        seats=[SeatSpec(hero=ZHUGEXIN, hand=hand), SeatSpec()],
        deck=_deck_excluding(*hand),
        turn_seat=turn_seat,
    )


def test_mingzhe_draws_when_a_red_card_leaves_outside_my_turn():
    """正例：回合外（当前回合角色是座位 1）弃置一张红牌 ⇒ 问一次、摸一张。"""
    red = _red_card()
    engine = Engine.from_state(_mingzhe_state(hand=(red,), turn_seat=1), seed=7)
    player = _MingzhePlayer()
    _lose_from_hand(engine, (red,), reason=MoveReason.DISCARD)
    run_queries(
        engine,
        [player, PassPlayer()],
        lambda e: len(e.state.player(0).hand) == 1,
    )
    assert len(player.queries) == 1
    assert len(engine.state.player(0).hand) == 1


def test_mingzhe_is_silent_inside_its_own_turn():
    """反例：「于回合外」——自己的回合里失去红牌**不触发**。"""
    red = _red_card()
    engine = Engine.from_state(_mingzhe_state(hand=(red,), turn_seat=0), seed=7)
    player = _MingzhePlayer()
    _lose_from_hand(engine, (red,), reason=MoveReason.DISCARD)
    run_queries(engine, [player, PassPlayer()], lambda e: red in e.state.discard)
    assert player.queries == []
    assert engine.state.player(0).hand == []


def test_mingzhe_ignores_black_cards_and_reforge():
    """反例：黑色牌 / 重铸（`REFORGE` 不是使用 / 打出 / 弃置）都不触发。"""
    black = _black_card()
    engine = Engine.from_state(_mingzhe_state(hand=(black,), turn_seat=1), seed=7)
    player = _MingzhePlayer()
    _lose_from_hand(engine, (black,), reason=MoveReason.DISCARD)
    run_queries(engine, [player, PassPlayer()], lambda e: black in e.state.discard)
    assert player.queries == [], "黑色牌不触发"

    red = _red_card()
    engine = Engine.from_state(_mingzhe_state(hand=(red,), turn_seat=1), seed=7)
    player = _MingzhePlayer()
    _lose_from_hand(engine, (red,), reason=MoveReason.REFORGE)
    run_queries(engine, [player, PassPlayer()], lambda e: red in e.state.discard)
    assert player.queries == [], "重铸不是弃置"


def test_mingzhe_triggers_once_per_red_card():
    """「失去**一张**红色牌」⇒ 一次失去两张红牌可发动两次，各摸一张。"""
    first, second = _red_card(), None
    for index in range(first + 1, len(PACK.deck.cards)):
        from sgs.data import color_of_suit

        if color_of_suit(PACK.deck.cards[index].suit).value == "red":
            second = index
            break
    assert second is not None
    engine = Engine.from_state(_mingzhe_state(hand=(first, second), turn_seat=1), seed=7)
    player = _MingzhePlayer()
    _lose_from_hand(engine, (first, second), reason=MoveReason.DISCARD)
    run_queries(engine, [player, PassPlayer()], lambda e: len(e.state.player(0).hand) == 2)
    assert len(engine.state.player(0).hand) == 2


def test_discard_loss_covers_direct_discards_and_dismantlement_but_not_replacement():
    """``discard_loss`` 的三档判据（用户 2026-12-05 实机报障：「被弃置也是弃置」）。

    - 直接弃置（``DISCARD``）⇒ 算；
    - 【过河拆桥】一类（``LOSE`` + 落点弃牌堆 + 有操使者）⇒ 算；
    - 【顺手牵羊】/ 借刀交武器（``LOSE`` + 落点别人的手牌）⇒ 不算；
    - 顶替（``LOSE`` + 落点弃牌堆 + **没有**操使者）⇒ 不算；
    - 重铸 / 拼点各有独立原因 ⇒ 不算。
    """
    from sgs.skills.move_after import MoveEvent, discard_loss

    def event(*, reason, to_zone, actor):
        return MoveEvent(
            cards=(),
            from_zone=ZoneRef(Zone.HAND, 0),
            to_zone=to_zone,
            reason=reason,
            owner=1,
            after_holder=None,
            actor=actor,
        )

    assert discard_loss(event(reason=MoveReason.DISCARD, to_zone=ZoneRef(Zone.DISCARD), actor=1))
    assert discard_loss(event(reason=MoveReason.LOSE, to_zone=ZoneRef(Zone.DISCARD), actor=1))
    assert not discard_loss(
        event(reason=MoveReason.LOSE, to_zone=ZoneRef(Zone.HAND, 1), actor=1)
    ), "顺手牵羊（获得）不是弃置"
    assert not discard_loss(event(reason=MoveReason.LOSE, to_zone=ZoneRef(Zone.DISCARD), actor=None)), (
        "顶替没有操使者（旧装备进弃牌堆）⇒ 不算弃置"
    )
    assert not discard_loss(event(reason=MoveReason.REFORGE, to_zone=ZoneRef(Zone.DISCARD), actor=0))
    assert not discard_loss(event(reason=MoveReason.PINDIAN, to_zone=ZoneRef(Zone.DISCARD), actor=0))
    assert not discard_loss(None)


class _DismantleScript:
    """座位 1 的脚本：出牌阶段用【过河拆桥】指定座位 0，选牌面第一项（对手只剩一张手牌）。"""

    def __init__(self, *, dismantle: int, target: int = 0) -> None:
        self.dismantle = dismantle
        self.target = target
        self.used = False

    def respond(self, query):
        if query.kind == "PLAY_PHASE":
            for action in query.legal_actions:
                card = getattr(action, "card", None)
                if (
                    isinstance(action, UseCard)
                    and getattr(card, "card_id", None) == self.dismantle
                ):
                    self.used = True
                    return action
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        if query.kind == "SELECT_CARDS":
            # 【过河拆桥】的选牌面 = 目标的那一张手牌（隐藏槽只有一张 ⇒ 位置唯一）。
            return query.legal_actions[0]
        return _pass(query)


def test_mingzhe_triggers_when_a_dismantlement_discards_a_red_card():
    """实机报障复现：别人的【过河拆桥】拆掉诸葛瑾的红色【闪】⇒【明哲】必须问、并摸一张。

    这条走**真实使用链**（不是直接搬牌）：拆的弃置是 ``LOSE`` + 操使者，旧判据只认
    ``DISCARD`` 会漏掉它（用户 2026-12-05 的截图就是这个局面）。
    """
    from sgs.data import color_of_suit

    red = next(
        index
        for index, card in enumerate(PACK.deck.cards)
        if card.type == "dodge" and color_of_suit(card.suit).value == "red"
    )
    dismantle = _cards("dismantlement")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=ZHUGEXIN, hand=(red,)), SeatSpec(hand=(dismantle,)), SeatSpec()],
        deck=_deck_excluding(red, dismantle),
        turn_seat=1,
        rule_config=RuleConfig(first_seat=1),
    )
    engine = Engine.from_state(state, seed=11)
    script = _DismantleScript(dismantle=dismantle)
    zhu = _MingzhePlayer()
    run_queries(
        engine,
        [zhu, script, PassPlayer()],
        lambda e: red in e.state.discard and len(e.state.player(0).hand) == 1,
    )
    assert script.used, "座位 1 真的用出了【过河拆桥】"
    assert red in engine.state.discard, "那张红【闪】已经进弃牌堆"
    assert zhu.queries, "【明哲】被问过（不能静默漏掉）"
    assert len(engine.state.player(0).hand) == 1, "【明哲】摸了一张"


# ---------------------------------------------------------------------------
# SP武将组1·诸葛瑾【缓释】（zhugejin-sp-mou 票 05；框架票 03 的落点）
#
# 形状 = 改判窗口的「能力位」+ 选牌者 = 被判定者（`rejudge_chooser=SUBJECT`）
# ⇒ 三步流：问持有者「是否发动」→ **被判定者**从持有者的**手牌**里挑一张（不可放弃）→
# 再问持有者「是否用这张选择的牌改判」。本段只走**真实**引擎 + 记录流（不 mock 窗口）。
# ---------------------------------------------------------------------------

HUANSHI = hero_skill_id(ZHUGEXIN, "huanshi")
LIANYING = hero_skill_id("luxun", "lianying")
INDULGENCE_CARD = cards_of_type(PACK, "indulgence")[0]


def _suited(suit: Suit, *, exclude: tuple[int, ...] = ()) -> int:
    """牌堆里第一张指定花色的牌（避开 ``exclude`` 与【乐不思蜀】本身）。"""
    return next(
        index
        for index, card in enumerate(PACK.deck.cards)
        if card.suit == suit and index not in exclude and index != INDULGENCE_CARD
    )


def _judgment_deck(judge_card: int, *used: int) -> tuple[int, ...]:
    """``judge_card`` 放第 1 张（判定阶段翻出的判定牌），其余接在后面。"""
    return (judge_card, *_deck_excluding(judge_card, *used))


def _huanshi_queries(engine) -> list:
    """记录流里属于【缓释】的询问（三步流的 ``SELECT_OPTION`` 带 ``:activate`` / ``:confirm``）。"""
    out = []
    for record in engine.records:
        if record.kind != "query":
            continue
        query = record.query
        skill_id = getattr(query, "skill_id", None)
        if isinstance(skill_id, str) and skill_id.split(":", 1)[0] == HUANSHI:
            out.append(query)
    return out


def _timings(engine) -> set:
    return {record.timing for record in engine.records if record.kind == "timing"}


class _HuanshiPlayer:
    """【缓释】的脚本玩家：持有者答两问、被判定者挑一张；其余询问走最小合法应答。

    ``pick`` = 被判定者要挑的 ``card_id``（``None`` ⇒ 面内第一张）。
    """

    def __init__(
        self, *, pick: int | None = None, activate: bool = True, confirm: bool = True
    ) -> None:
        self.pick = pick
        self.activate = activate
        self.confirm = confirm
        self.queries: list = []

    def respond(self, query):
        if query.kind == "SELECT_OPTION" and str(query.skill_id).startswith(f"{HUANSHI}:"):
            self.queries.append(query)
            step = str(query.skill_id).rsplit(":", 1)[-1]
            take = self.confirm if step == "confirm" else self.activate
            option = next(
                (action for action in query.legal_actions if isinstance(action, SelectOption)),
                None,
            )
            if take and option is not None:
                return option
            return next(action for action in query.legal_actions if isinstance(action, Pass))
        if query.kind == "SELECT_CARDS" and query.skill_id == HUANSHI:
            self.queries.append(query)
            index = 0
            if self.pick is not None:
                index = next(
                    position
                    for position, slot in enumerate(query.slots)
                    if slot.card is not None and slot.card.card_id == self.pick
                )
            return next(
                action
                for action in query.legal_actions
                if isinstance(action, SelectCards) and action.picks == (index,)
            )
        if query.kind == "PLAY_PHASE":
            return next(action for action in query.legal_actions if isinstance(action, EndPhase))
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


class _SubstitutePlayer:
    """普通档改判能力者（司马懿【鬼才】）：对改判窗口那一问用指定手牌代替，其余最小应答。"""

    def __init__(self, card: int) -> None:
        self.card = card
        self.queries: list = []

    def respond(self, query):
        if query.kind == "RESPOND" and getattr(query, "cause", None) is WindowCause.REJUDGE:
            self.queries.append(query)
            return next(
                action
                for action in query.legal_actions
                if isinstance(action, SubstituteJudgeCard)
                and action.card.card_id == self.card
            )
        if query.kind == "PLAY_PHASE":
            return next(action for action in query.legal_actions if isinstance(action, EndPhase))
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def test_huanshi_declares_the_subject_chooser_and_hand_zone():
    """声明面：能力位 + 选牌者 = 被判定者 + 只手牌 + 代替档 + 三处文案逐字。"""
    definition = CATALOG[HUANSHI]
    assert definition.locked is False, "牌面写「你可以」⇒ 非锁定"
    assert definition.carrier.value == "HERO"
    assert definition.skill_type.value == "NORMAL"
    assert definition.rejudge_capable is True
    assert definition.rejudge_zones == (Zone.HAND,), "牌面明写「观看你的手牌」⇒ 不含装备区"
    assert definition.rejudge_card_color is None, "不限颜色"
    assert definition.rejudge_chooser is RejudgeChooser.SUBJECT, "选牌者 = 被判定者"
    assert definition.rejudge_sources == (), "本票不声明扩展来源（那是谋版的事）"
    assert definition.rejudge_original_to.value == "DISCARD", "「代替」档：原判定牌进弃牌堆"
    assert definition.hooks == () and definition.modifiers == () and definition.seams == ()
    assert definition.preactivated is False, "改判窗口不是预发动面"
    assert definition.requirement == (
        "令其观看你的手牌并选择你的一张牌，然后你用此牌代替判定牌"
    )
    assert definition.step_requirements == {
        "activate": "令被判定者观看你的手牌并选择你的一张牌，代替此判定牌。",
        "card": "观看其手牌，选择其中一张作为新的判定牌。",
        "confirm": "是否用这张选择的牌代替此判定牌？",
    }


def test_huanshi_asks_holder_then_subject_then_holder_and_substitutes():
    """正例（三步流）：问持有者 → 被判定者挑 → 再问持有者；选中的牌成为判定牌。"""
    judge_card = _suited(Suit.SPADE)  # 黑 ⇒ 乐不思蜀会跳过出牌阶段
    heart = _suited(Suit.HEART)
    club = _suited(Suit.CLUB)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=ZHUGEXIN, hand=(heart, club)),
            SeatSpec(judge=(INDULGENCE_CARD,)),
        ],
        deck=_judgment_deck(judge_card, heart, club, INDULGENCE_CARD),
        turn_seat=1,
        rule_config=RuleConfig(first_seat=1),
    )
    engine = Engine.from_state(state, seed=1)
    holder = _HuanshiPlayer()
    subject = _HuanshiPlayer(pick=heart)
    run_turns(engine, [holder, subject], turns=1)

    window = _huanshi_queries(engine)
    assert [query.kind for query in window] == [
        "SELECT_OPTION",
        "SELECT_CARDS",
        "SELECT_OPTION",
    ], "三步流：问持有者「是否发动」→ 被判定者挑牌 → 再问持有者「是否改判」"
    assert [query.actor for query in window] == [0, 1, 0], (
        "挑牌的是被判定者；问发动 / 确认的是能力持有者"
    )
    assert str(window[0].skill_id) == f"{HUANSHI}:activate"
    assert str(window[2].skill_id) == f"{HUANSHI}:confirm"
    assert window[0].revealed == (), "第 ① 问不带牌面"
    assert [card.card_id for card in window[2].revealed] == [heart], (
        "第 ③ 问把**被挑中的那张**一并下发：持有者据此在牌桌上高亮它（验收窗口③ 报障）"
    )
    pick = window[1]
    assert pick.skill_id == HUANSHI, "挑牌面归属那条改判技能"
    assert pick.actor == 1, "面发给被判定者（不是持有者）"
    assert {slot.card.card_id for slot in pick.slots} == {heart, club}, (
        "面铺的是**持有者**的手牌（不是被判定者自己的）"
    )
    assert {card.card_id for card in pick.revealed} == {heart, club}, (
        "观看授予随这一问走：牌面只发给挑牌者"
    )
    assert tuple(pick.spec.total) == (1, 1) and pick.spec.optional is False
    assert not any(isinstance(action, Pass) for action in pick.legal_actions), (
        "「选择」不可放弃（用户 2026-12-05 Q5）"
    )
    assert heart not in engine.state.player(0).hand, "选中的牌离开持有者的手牌"
    assert judge_card in engine.state.discard, "被代替的原判定牌进弃牌堆（代替档）"
    assert heart in engine.state.discard, "结算结束后新判定牌进弃牌堆"
    assert Timing.PHASE_PLAY_START in _timings(engine), (
        "新判定牌是红桃 ⇒ 乐不思蜀不跳过出牌阶段（改判真的生效）"
    )


def test_huanshi_offers_only_the_owners_hand_not_the_equipment_zone():
    """[C2] 牌面写「手牌」⇒ 装备区不进候选面。"""
    judge_card = _suited(Suit.SPADE)
    heart = _suited(Suit.HEART)
    weapon = cards_of_type(PACK, "serpent_spear")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=ZHUGEXIN, hand=(heart,), equip=(weapon,)),
            SeatSpec(judge=(INDULGENCE_CARD,)),
        ],
        deck=_judgment_deck(judge_card, heart, weapon, INDULGENCE_CARD),
        turn_seat=1,
        rule_config=RuleConfig(first_seat=1),
    )
    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [_HuanshiPlayer(), _HuanshiPlayer(pick=heart)], turns=1)

    pick = next(query for query in _huanshi_queries(engine) if query.kind == "SELECT_CARDS")
    assert [slot.ref.zone for slot in pick.slots] == [Zone.HAND]
    assert {slot.card.card_id for slot in pick.slots} == {heart}
    assert weapon not in {slot.card.card_id for slot in pick.slots}, "装备区的牌不上这一面"


def test_huanshi_is_not_offered_without_a_hand_card():
    """[G1] 手里没有手牌 ⇒ 候选为空 ⇒ 连第 ① 问都不发。"""
    judge_card = _suited(Suit.SPADE)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=ZHUGEXIN, hand=()),
            SeatSpec(judge=(INDULGENCE_CARD,)),
        ],
        deck=_judgment_deck(judge_card, INDULGENCE_CARD),
        turn_seat=1,
        rule_config=RuleConfig(first_seat=1),
    )
    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [_HuanshiPlayer(), _HuanshiPlayer()], turns=1)

    assert _huanshi_queries(engine) == [], "没有候选就没有询问（总纪律 1）"
    assert judge_card in engine.state.discard, "判定照常按原判定牌结算"


def test_huanshi_a_single_hand_card_is_offered_as_the_only_slot():
    """只剩 1 张手牌 ⇒ 单候选面（前端落直提态；引擎侧只钉形状）。"""
    judge_card = _suited(Suit.SPADE)
    heart = _suited(Suit.HEART)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=ZHUGEXIN, hand=(heart,)), SeatSpec(judge=(INDULGENCE_CARD,))],
        deck=_judgment_deck(judge_card, heart, INDULGENCE_CARD),
        turn_seat=1,
        rule_config=RuleConfig(first_seat=1),
    )
    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [_HuanshiPlayer(), _HuanshiPlayer(pick=heart)], turns=1)

    pick = next(query for query in _huanshi_queries(engine) if query.kind == "SELECT_CARDS")
    assert len(pick.slots) == 1 and pick.slots[0].card.card_id == heart
    assert len([a for a in pick.legal_actions if isinstance(a, SelectCards)]) == 1


def test_huanshi_can_decline_at_the_activation_step():
    """第 ① 问放弃 ⇒ 被判定者不被问、手牌不动、判定按原牌结算。"""
    judge_card = _suited(Suit.SPADE)
    heart = _suited(Suit.HEART)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=ZHUGEXIN, hand=(heart,)), SeatSpec(judge=(INDULGENCE_CARD,))],
        deck=_judgment_deck(judge_card, heart, INDULGENCE_CARD),
        turn_seat=1,
        rule_config=RuleConfig(first_seat=1),
    )
    engine = Engine.from_state(state, seed=1)
    holder = _HuanshiPlayer(activate=False)
    subject = _HuanshiPlayer(pick=heart)
    run_turns(engine, [holder, subject], turns=1)

    assert [query.kind for query in _huanshi_queries(engine)] == ["SELECT_OPTION"]
    assert subject.queries == [], "持有者放弃 ⇒ 被判定者不被问"
    assert heart in engine.state.player(0).hand, "零副作用：手牌不动"
    assert Timing.PHASE_PLAY_START not in _timings(engine), "判定仍是黑牌 ⇒ 乐不思蜀照常跳过"


def test_huanshi_can_decline_after_the_subject_picked_the_card():
    """第 ③ 问放弃 ⇒ 判定不变、选中的牌留在持有者手里（用户 Q5 的新增问）。"""
    judge_card = _suited(Suit.SPADE)
    heart = _suited(Suit.HEART)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=ZHUGEXIN, hand=(heart,)), SeatSpec(judge=(INDULGENCE_CARD,))],
        deck=_judgment_deck(judge_card, heart, INDULGENCE_CARD),
        turn_seat=1,
        rule_config=RuleConfig(first_seat=1),
    )
    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [_HuanshiPlayer(confirm=False), _HuanshiPlayer(pick=heart)], turns=1)

    assert [query.kind for query in _huanshi_queries(engine)] == [
        "SELECT_OPTION",
        "SELECT_CARDS",
        "SELECT_OPTION",
    ], "三步都走到，第 ③ 问被放弃"
    assert heart in engine.state.player(0).hand, "放弃 ⇒ 选中的牌留在持有者手里"
    assert judge_card in engine.state.discard, "判定牌仍是原来那张"
    assert Timing.PHASE_PLAY_START not in _timings(engine), "乐不思蜀照常跳过出牌阶段"


def test_huanshi_keeps_one_chance_per_holder_in_one_judgment():
    """规则 §11.3 L1262：放弃后不能再响应——司马懿改判后不再问诸葛瑾。"""
    judge_card = _suited(Suit.SPADE)
    heart = _suited(Suit.HEART)
    replacement = _suited(Suit.CLUB, exclude=(heart,))
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="simayi", hand=(replacement,)),
            SeatSpec(judge=(INDULGENCE_CARD,)),
            SeatSpec(hero=ZHUGEXIN, hand=(heart,)),
        ],
        deck=_judgment_deck(judge_card, heart, replacement, INDULGENCE_CARD),
        turn_seat=1,
        rule_config=RuleConfig(first_seat=1),
    )
    engine = Engine.from_state(state, seed=1)
    holder = _HuanshiPlayer(activate=False)
    simayi = _SubstitutePlayer(replacement)
    run_turns(engine, [simayi, _HuanshiPlayer(), holder], turns=1)

    assert len(holder.queries) == 1, "同一判定里诸葛瑾只有一次机会"
    assert simayi.queries, "司马懿用【鬼才】改了判（窗口确实重开过）"
    assert replacement not in engine.state.player(0).hand, "改判用的那张离开司马懿手牌"
    assert heart in engine.state.player(2).hand, "诸葛瑾的手牌没被动过"


def test_huanshi_orders_the_window_from_the_current_turn_seat():
    """规则 §11.3 L1264：从当前回合角色起逆时针——座位 2 的司马懿先于座位 0 的诸葛瑾。"""
    judge_card = _suited(Suit.SPADE)
    heart = _suited(Suit.HEART)
    replacement = _suited(Suit.CLUB, exclude=(heart,))
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=ZHUGEXIN, hand=(heart,)),
            SeatSpec(judge=(INDULGENCE_CARD,)),
            SeatSpec(hero="simayi", hand=(replacement,)),
        ],
        deck=_judgment_deck(judge_card, heart, replacement, INDULGENCE_CARD),
        turn_seat=1,
        rule_config=RuleConfig(first_seat=1),
    )
    engine = Engine.from_state(state, seed=1)
    simayi = _SubstitutePlayer(replacement)
    holder = _HuanshiPlayer(activate=False)
    run_turns(engine, [holder, _HuanshiPlayer(), simayi], turns=1)

    seen = [
        (record.query.kind, record.query.actor)
        for record in engine.records
        if record.kind == "query"
        and record.query.timing is Timing.JUDGE_CARD_BEFORE_EFFECT
    ]
    assert seen[:2] == [("RESPOND", 2), ("SELECT_OPTION", 0)], (
        "从回合角色（座位 1）起逆时针：先座位 2（司马懿），再座位 0（诸葛瑾）"
    )


def test_huanshi_self_judgment_picks_from_own_hand():
    """被判定者就是诸葛瑾：三步流的三问都问同一个人，面是自己的手牌。"""
    judge_card = _suited(Suit.SPADE)
    heart = _suited(Suit.HEART)
    club = _suited(Suit.CLUB)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=ZHUGEXIN, hand=(heart, club), judge=(INDULGENCE_CARD,)),
            SeatSpec(),
        ],
        deck=_judgment_deck(judge_card, heart, club, INDULGENCE_CARD),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    zhu = _HuanshiPlayer(pick=heart)
    run_turns(engine, [zhu, _HuanshiPlayer()], turns=1)

    window = _huanshi_queries(engine)
    assert [query.actor for query in window] == [0, 0, 0]
    pick = window[1]
    assert [slot.ref.seat for slot in pick.slots] == [0, 0], "面是持有者自己的手牌"
    assert pick.spec.zones == (Zone.HAND,)
    assert heart not in engine.state.player(0).hand
    assert Timing.PHASE_PLAY_START in _timings(engine), "红桃 ⇒ 乐不思蜀不跳过出牌阶段"


def test_huanshi_resumes_the_rejudge_without_moving_twice():
    """[G7] 代替的搬牌内联触发【连营】并挂起 ⇒ 续跑不重搬、原判定牌照旧进弃牌堆。"""
    judge_card = _suited(Suit.SPADE)
    heart = _suited(Suit.HEART)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=ZHUGEXIN, hand=(heart,)), SeatSpec(judge=(INDULGENCE_CARD,))],
        deck=_judgment_deck(judge_card, heart, INDULGENCE_CARD),
        turn_seat=1,
        rule_config=RuleConfig(first_seat=1),
    )
    engine = Engine.from_state(state, seed=1)
    engine.grant_skill(0, LIANYING)
    run_turns(engine, [_HuanshiPlayer(), _HuanshiPlayer(pick=heart)], turns=1)

    assert any(
        query.kind == "SKILL_ACTIVATION" and query.skill_id == LIANYING
        for query in (
            record.query for record in engine.records if record.kind == "query"
        )
    ), "替代的手牌离手 ⇒ 【连营】真的提了问（挂起路径被走到）"
    assert judge_card in engine.state.discard, "原判定牌必须进弃牌堆"
    assert judge_card not in engine.state.processing, "原判定牌不得滞留处理区"
    assert heart in engine.state.discard, "新判定牌结算后进弃牌堆"
    assert Timing.PHASE_PLAY_START in _timings(engine), "红桃 ⇒ 不跳过出牌阶段"


# ---------------------------------------------------------------------------
# 夏侯霸（sp1-xiahouba 票 01/02）：【豹变】的派生 + 三条 ☆ 技能
#
# 牌面（用户素材 `/mnt/d/SGS_HEROS/SP武将组1/夏侯霸/技能.txt` L11–L24）：
#
#     豹变　锁定技，若你的体力值：不大于3，你视为拥有技能“挑衅”；不大于2，你视为拥有
#           技能“咆哮”；为1，你视为拥有技能“神速”。
#
# 用户 2026-12-11 口径（bingshi-shi-lusu 票 01 统一）：B 是普通实例（可单独失效 / 失去）；
# A 被**失效** ⇒ B **同步无效**（实例仍在、状态保留），A **失去** ⇒ B 失去（不是失效）；
# 派生层的引擎级合成反例住 `tests/test_engine_derived.py`，跨座位的附随形态住
# `tests/test_engine_attached.py`。
# ---------------------------------------------------------------------------

XIAHOUBA = "xiahouba"


def _xiahouba_state(
    *,
    hp: int = 4,
    own_hand: tuple[int, ...] = (),
    foe_hand: tuple[int, ...] = (),
    seats: int = 2,
    turn_seat: int = 0,
):
    specs = [SeatSpec(hero=XIAHOUBA, hp=hp, hp_max=4, hand=own_hand), SeatSpec(hand=foe_hand)]
    specs.extend(SeatSpec() for _ in range(seats - 2))
    used = (*own_hand, *foe_hand)
    return build_state(
        pack=PACK,
        seats=specs,
        deck=_deck_excluding(*used),
        turn_seat=turn_seat,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=seats),
    )


def _owned(state, seat: int = 0) -> set[str]:
    return {
        instance.skill_id
        for instance in resolve_instances(state)
        if instance.owner == seat
    }


def _drive_engine(engine: Engine, driver, stop, *, limit: int = 4000) -> Engine:
    """逐步推进：没有挂起询问就 `_step`，有就交给脚本应答；到 ``stop`` 停。"""
    for _ in range(limit):
        if stop(engine):
            return engine
        if engine.pending is None:
            engine._step()
            if engine.finished:
                return engine
            continue
        engine.submit(driver.respond(engine.pending))
    raise AssertionError("步数上限内没有到达停止条件")


def test_xiahouba_lands_in_sp1_with_four_skills():
    """数据面：sp1 表里一条夏侯霸（蜀 / 男 / 4 体力），三条 ☆ 都由【豹变】派生。"""
    from sgs.data import load_heroes

    table = load_heroes("sp1")
    hero = next(item for item in table.heroes if item.id == XIAHOUBA)
    assert (hero.kingdom.value, hero.gender.value, hero.hp_max) == ("shu", "male", 4)
    assert hero.true_name == "夏侯霸"
    assert hero.version == "sp1"
    assert hero.enabled is True
    assert [(skill.id, skill.granted_by) for skill in hero.skills] == [
        ("baobian", None),
        ("taoxin", "baobian"),
        ("paoxiao", "baobian"),
        ("shensu", "baobian"),
    ]
    assert all(
        hero_skill_id(XIAHOUBA, skill.id) in CATALOG for skill in hero.skills
    )


def test_baobian_derives_the_star_skills_by_hp():
    """阈值逐值：4 ⇒ 无；3 ⇒ 挑衅；2 ⇒ +咆哮；1 ⇒ +神速（来源 = 派生实例）。"""
    state = _xiahouba_state(hp=4)
    assert _owned(state) == {BAOBIAN}

    state.player(0).hp = 3
    assert _owned(state) == {BAOBIAN, XIAHOUBA_TAOXIN}

    state.player(0).hp = 2
    assert _owned(state) == {BAOBIAN, XIAHOUBA_TAOXIN, XIAHOUBA_PAOXIAO}

    state.player(0).hp = 1
    assert _owned(state) == {
        BAOBIAN,
        XIAHOUBA_TAOXIN,
        XIAHOUBA_PAOXIAO,
        XIAHOUBA_SHENSU,
    }

    instance = next(
        item for item in resolve_instances(state) if item.skill_id == XIAHOUBA_SHENSU
    )
    assert instance.source.kind is SkillSourceKind.DERIVED, "视为拥有 = 真实例（派生来源）"


def test_baobian_star_skills_are_not_on_the_hero_card():
    """数据侧的 `granted_by` 让三条 ☆ 不进武将牌载体；它们只由派生层产出。"""
    from sgs.data import hero_card_skill_ids

    assert set(hero_card_skill_ids(XIAHOUBA, pack_id="sp1")) == {BAOBIAN}


def test_baobian_source_loss_takes_the_star_skills_with_it():
    """【豹变】失去 ⇒ 三条 ☆ 一并失去（不是失效；`include_suppressed` 里也不在）。"""
    state = _xiahouba_state(hp=1)
    engine = Engine.from_state(state, seed=7)
    assert XIAHOUBA_SHENSU in _owned(state)

    assert engine.lose_skill(0, BAOBIAN) is True

    assert _owned(state) == set()
    assert not any(
        instance.skill_id
        in (XIAHOUBA_TAOXIN, XIAHOUBA_PAOXIAO, XIAHOUBA_SHENSU)
        for instance in resolve_instances(state, include_suppressed=True)
    )


def test_baobian_star_skill_can_be_suppressed_and_lost_on_its_own():
    """B 是普通实例：座位级失效只挡 B（A 是锁定技）；`lose_skill(B)` 永久删除它。"""
    state = _xiahouba_state(hp=3)
    engine = Engine.from_state(state, seed=7)
    assert XIAHOUBA_TAOXIN in _owned(state)

    assert engine.suppress_skills(0, "test.suppressor") is True
    assert XIAHOUBA_TAOXIN not in _owned(state), "B 被无效"
    assert XIAHOUBA_TAOXIN in {
        instance.skill_id
        for instance in resolve_instances(state, include_suppressed=True)
        if instance.owner == 0
    }, "无效 ≠ 失去：实例还在"

    assert engine.clear_suppression(0, "test.suppressor") is True
    assert XIAHOUBA_TAOXIN in _owned(state)

    assert engine.lose_skill(0, XIAHOUBA_TAOXIN) is True
    assert XIAHOUBA_TAOXIN not in _owned(state)
    assert not any(
        instance.skill_id == XIAHOUBA_TAOXIN
        for instance in resolve_instances(state, include_suppressed=True)
    ), "被单独删除 ⇒ 即使【豹变】仍在、体力仍 ≤3，也不再产出"


class _XiahoubaDriver:
    """夏侯霸方脚本：确认【挑衅】的预发动、答【神速】的各问；对面按 ``use_slash`` 应答。"""

    def __init__(self, *, use_slash: bool = True, shensu_items: str | None = None):
        self.use_slash = use_slash
        self.shensu_items = shensu_items

    def respond(self, query):
        kind = query.kind
        if kind == QueryKind.PLAY_PHASE and query.actor == 0:
            if XIAHOUBA_TAOXIN in (getattr(query, "preactivations", None) or {}):
                return ActivateSkill(
                    skill_id=XIAHOUBA_TAOXIN,
                    answers_seq=query.seq,
                    choices=("seat:1",),
                )
            for action in query.legal_actions:
                if isinstance(action, EndPhase):
                    return action
        if kind == QueryKind.SKILL_ACTIVATION and getattr(query, "skill_id", None) == XIAHOUBA_SHENSU:
            return query.legal_actions[0]
        if kind == QueryKind.SELECT_OPTION:
            skill_id = str(getattr(query, "skill_id", ""))
            if skill_id.endswith(":items") and self.shensu_items is not None:
                for action in query.legal_actions:
                    if isinstance(action, SelectOption) and action.choice == self.shensu_items:
                        return action
            if ":target:" in skill_id:
                for action in query.legal_actions:
                    if isinstance(action, SelectOption) and str(action.choice).startswith("seat:"):
                        return action
        if (
            kind == QueryKind.RESPOND
            and query.actor == 1
            and query.cause is WindowCause.TAOXIN
        ):
            if self.use_slash:
                for action in query.legal_actions:
                    if isinstance(action, UseCard):
                        return action
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
        if kind == QueryKind.SELECT_CARDS:
            return query.legal_actions[0]
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        for action in query.legal_actions:
            if isinstance(action, EndPhase):
                return action
        return query.legal_actions[0]


def test_taoxin_target_uses_a_slash_on_xiahouba():
    """目标选选项 1：对夏侯霸使用一张【杀】（伤害照常结算）。"""
    slash = _cards("slash")[0]
    dodge = _cards("dodge")[0]
    state = _xiahouba_state(hp=3, foe_hand=(slash, dodge))
    engine = Engine.from_state(state, seed=7)
    driver = _XiahoubaDriver(use_slash=True)

    _drive_engine(engine, driver, lambda running: running.state.player(0).hp == 2)

    assert slash not in engine.state.player(1).hand, "对面交出了那张【杀】"
    assert engine.state.player(0).hp == 2, "夏侯霸没有【闪】⇒ 受到 1 点伤害"


def test_taoxin_without_slash_falls_back_to_the_discard_branch():
    """目标没有可用【杀】⇒ 窗口里只剩 Pass（选项 2）：夏侯霸弃其一张牌。"""
    dodge = _cards("dodge")[0]
    state = _xiahouba_state(hp=3, foe_hand=(dodge,))
    engine = Engine.from_state(state, seed=7)
    driver = _XiahoubaDriver(use_slash=False)

    _drive_engine(engine, driver, lambda running: dodge in running.state.discard)

    assert dodge not in engine.state.player(1).hand
    assert dodge in engine.state.discard
    assert engine.state.player(0).hp == 3, "没有【杀】被打出"


def test_taoxin_has_no_offer_without_a_legal_target():
    """目标池空（没有座位能把夏侯霸当作【杀】目标）⇒ 不产出候选（S4）。"""
    from sgs.effects import legal_actions_for
    from sgs.state import QueryKind as _QK

    # 只有夏侯霸一人存活 ⇒ 没有"其他角色"，池必空。
    state = _xiahouba_state(hp=3)
    state.player(1).alive = False
    actions = legal_actions_for(state, 0, _QK.PLAY_PHASE, answers_seq=1)
    assert not any(
        isinstance(action, ActivateSkill) and action.skill_id == XIAHOUBA_TAOXIN
        for action in actions
    )


def test_xiahouba_star_shensu_at_hp_one_skips_judge_and_draw_and_uses_a_slash():
    """体力 1 ⇒ 派生 ☆【神速】；回合开始选【1】⇒ 跳判定 / 摸牌 + 一张虚拟【杀】。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=XIAHOUBA, hp=1, hp_max=4), SeatSpec()],
        deck=_deck_excluding(),
        turn_seat=0,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    driver = _XiahoubaDriver(shensu_items="shensu_skip_judge_draw")

    _drive_engine(engine, driver, lambda running: running.state.player(1).hp == 3)

    assert not ran_timing(engine, Timing.PHASE_JUDGE), "判定阶段被跳过"
    assert not ran_timing(engine, Timing.PHASE_DRAW), "摸牌阶段被跳过"
    assert engine.state.player(1).hp == 3, "虚拟【杀】造成 1 点伤害"
    assert any(
        getattr(query, "skill_id", None) == XIAHOUBA_SHENSU
        for record in engine.records
        if record.kind == "query"
        for query in (record.query,)
    ), "这一问来自夏侯霸的 ☆【神速】（询问身份跟着实例走）"


def test_granted_by_only_accepts_a_declared_derived_source(monkeypatch):
    """数据面：☆ 的 `granted_by` 指向一条 NORMAL 技能时，只有**显式派生**才被接受。

    正例 = 真实数据（【豹变】的 `derived_skills` 包含三条 ☆）；反例 = 把那条声明摘掉 ⇒
    加载期 fail-closed（`heroes.granted_by_not_awakening`），不是静默放行。
    """
    from dataclasses import replace
    from types import MappingProxyType

    import pytest

    from sgs.data import DataLoadError, load_heroes, validate_heroes
    from sgs.skills import CATALOG as SKILL_CATALOG
    from sgs.skills import catalog as catalog_module

    raw = load_heroes("sp1").model_dump(mode="json")
    validate_heroes(raw, file="heroes.sp1.json")  # 正例：不抛

    stripped = replace(SKILL_CATALOG[BAOBIAN], derived_skills=())
    patched = MappingProxyType({**SKILL_CATALOG, BAOBIAN: stripped})
    monkeypatch.setattr(catalog_module, "CATALOG", patched)
    monkeypatch.setattr("sgs.skills.CATALOG", patched)

    with pytest.raises(DataLoadError) as excinfo:
        validate_heroes(raw, file="heroes.sp1.json")

    rules = [error.rule_id for error in excinfo.value.errors]
    assert rules == ["heroes.granted_by_not_awakening"] * 3, (
        f"摘掉派生声明后三条 ☆ 都要 fail-closed，实得 {rules}"
    )


def test_taoxin_pool_is_attack_range_only_not_target_legality():
    """【空城】只让选项 1 没有合法牌，**不**把目标移出【挑衅】的目标池。

    用户 2026-12-08 口径：「挑衅可选攻击范围内有你的任意目标，不管他能不能对你出杀」。
    目标池 = 攻击范围（距离）一条；「不能成为【杀】目标」只收窄**选项 1 的候选**，
    没有合法【杀】时响应窗口只剩 `Pass`（选项 2，已由无【杀】用例覆盖）。
    """
    from sgs.effects import check_targets
    from sgs.skills.active import _taoxin_pool

    slash = _cards("slash")[0]
    state = _xiahouba_state(hp=3, foe_hand=(slash,))
    engine = Engine.from_state(state, seed=7)
    assert engine.grant_skill(0, "hero.zhugeliang.kongcheng") is True, (
        "前提：夏侯霸空手 + 空城（被授予的锁定技）"
    )
    assert check_targets(state, 1, state.card(slash)) == (), (
        "空城让选项 1 没有合法【杀】（候选面的前提成立）"
    )
    assert _taoxin_pool(state, 0) == (1,), (
        "目标池 = 攻击范围内含你：不因空城 / 谦逊一类「不能成为目标」而排除目标"
    )


# ---------------------------------------------------------------------------
# SP武将组1·伏完【谋溃】（sp1-fuwan-dingfeng 票 01；用户 2026-12-08 签）
#
# 座位约定：0 = 伏完（持有者 / 使用者），1 = 这张【杀】的目标，2 = 第三个角色。
# 局面统一"开到出牌阶段开始、再摆手牌"（与界【铁骑】的 `_park_and_seed` 同一姿态），
# 于是摸牌阶段的随机性不参与断言。
# ---------------------------------------------------------------------------

FUWAN = "fuwan"
MOUKUI = "hero.fuwan.moukui"


def _advance(engine, players, stop):
    """逐步推进到 ``stop(engine)`` 成立；可在**两次步骤之间**停（此时 ``pending is None``）。

    与 ``tests/test_hero_jie.py`` 的同名小工具一致：出牌阶段的询问必须在**摆手牌之后**才
    构造，否则拿到的是旧手牌算出来的候选面。
    """
    for _ in range(20_000):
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


def _park(
    *,
    owner_hand: tuple[int, ...],
    target_hand: tuple[int, ...] = (),
    target_equip: tuple[int, ...] = (),
    owner_equip: tuple[int, ...] = (),
    third_hand: tuple[int, ...] = (),
    seats: int = 3,
):
    """开到座位 0 的**出牌阶段开始**，再摆各座位的牌；返回 ``(engine, 那张【杀】的 id)``。"""
    slash = _cards("slash")[0]
    specs = [SeatSpec() for _ in range(seats)]
    specs[0] = SeatSpec(hero=FUWAN)
    used = (slash, *owner_hand, *target_hand, *target_equip, *owner_equip, *third_hand)
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=_deck_excluding(*used),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=11)
    _advance(
        engine,
        [PassPlayer() for _ in range(seats)],
        lambda e: ran_timing(e, Timing.PHASE_PLAY_START),
    )
    engine.state.player(0).hand[:] = [slash, *owner_hand]
    engine.state.player(0).equip[:] = list(owner_equip)
    engine.state.player(1).hand[:] = list(target_hand)
    engine.state.player(1).equip[:] = list(target_equip)
    if seats > 2:
        engine.state.player(2).hand[:] = list(third_hand)
    return engine, slash


class _Script:
    """脚本：出【杀】→（可选）打【闪】→ 逐目标的「是否发动」/「二选一」/ 选牌。"""

    def __init__(self, *, use=None, dodge=None, choices=(), pick=0) -> None:
        self._use = use
        self._dodge = dodge
        self._choices = list(choices)
        self._pick = pick
        self.used = False
        self.asked: list[str] = []
        self.options_seen: list[tuple[str, ...]] = []
        self.picks_asked = 0

    def respond(self, query):
        from sgs.state import EndPhase, SelectOption, UseCard

        if query.kind == "PLAY_PHASE" and self._use is not None:
            if not self.used:
                self.used = True
                return self._use(query)
            for action in query.legal_actions:
                if isinstance(action, EndPhase):
                    return action
            return _pass(query)
        if query.kind == "DODGE" and self._dodge is not None:
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.card_id == self._dodge:
                    return action
            return _pass(query)
        if query.kind == "SELECT_OPTION":
            skill = str(query.skill_id or "")
            self.asked.append(skill)
            self.options_seen.append(tuple(query.options or ()))
            if ":option" in skill:
                choice = self._choices.pop(0) if self._choices else None
            else:
                choice = "moukui:yes" if (self._choices and self._choices[0] is not None) else None
                if choice is None and self._choices:
                    self._choices.pop(0)
            for action in query.legal_actions:
                if isinstance(action, SelectOption) and action.choice == choice:
                    return action
            return _pass(query)
        if query.kind == "SELECT_CARDS":
            self.picks_asked += 1
            return SelectCards(picks=(self._pick,), answers_seq=query.seq)
        return _pass(query)


def _use_slash(slash: int, targets: tuple[int, ...]):
    """出牌阶段的应答：把那张【杀】按**指定目标**打出去。"""

    def handler(query):
        from sgs.state import UseCard

        for action in query.legal_actions:
            if (
                isinstance(action, UseCard)
                and action.card.card_id == slash
                and action.targets == targets
            ):
                return action
        raise AssertionError(f"没有 targets={targets} 的【杀】候选：{query.legal_actions}")

    return handler


def test_fuwan_lands_in_the_sp1_table_with_one_skill():
    """数据面：``sp1`` 表里一条伏完（群 / 男 / 4 体力），【谋溃】在 CATALOG 里。"""
    from sgs.data import load_heroes

    table = load_heroes("sp1")
    heroes = [hero for hero in table.heroes if hero.id == FUWAN]
    assert len(heroes) == 1
    hero = heroes[0]
    assert (hero.kingdom.value, hero.gender.value, hero.hp_max) == ("qun", "male", 4)
    assert hero.true_name == "伏完"
    assert hero.version == "sp1"
    assert hero.enabled is True
    assert [skill.id for skill in hero.skills] == ["moukui"]
    assert hero_skill_id(FUWAN, "moukui") in CATALOG


def test_moukui_declares_the_card_text_verbatim_and_two_timing_entries():
    """`requirement` 逐字 + 指定目标后的强制钩子 + 被【闪】抵消的强制接缝。"""
    definition = CATALOG[MOUKUI]
    assert definition.requirement == (
        "当你使用【杀】指定一名角色为目标后，你可以选择一项：1.摸一张牌；"
        "2.弃置该角色的一张牌。若如此做，当此【杀】被该角色的【闪】抵消时，其弃置你的一张牌。"
    )
    assert definition.locked is False
    assert definition.preactivated is False
    (hook,) = definition.hooks
    assert hook.timing is Timing.USE_AFTER_DESIGNATE_TARGET
    assert hook.forced is True, "逐目标的『是否发动』住 handler 里，派发环那一道不问"
    assert hook.flow is None
    (seam,) = definition.seams
    assert seam.kind is SeamKind.SLASH_CANCELED
    assert seam.forced is True, "触发句没有『可以』：不问是否发动"


def test_moukui_draws_one_when_option_one_is_chosen():
    """选项 1 = 伏完摸一张牌；【杀】照常结算。"""
    engine, slash = _park(owner_hand=())
    owner = _Script(use=_use_slash(slash, (1,)), choices=("moukui:draw",))
    _advance(engine, [owner, PassPlayer(), PassPlayer()], lambda e: slash in e.state.discard or e.finished)

    assert len(engine.state.player(0).hand) == 1, "只摸一张"
    assert not engine.state.player(1).hand, "选项 1 不碰目标的牌"
    assert engine.state.player(1).hp == 3, "目标没出【闪】⇒ 照常掉 1 点"


def test_moukui_discards_one_card_of_the_target_for_option_two():
    """选项 2 = 伏完在目标的区里挑一张弃置（手牌 ∪ 装备区）。"""
    victim = _cards("peach")[0]
    engine, slash = _park(owner_hand=(), target_hand=(victim,))
    owner = _Script(use=_use_slash(slash, (1,)), choices=("moukui:discard",), pick=0)
    _advance(engine, [owner, PassPlayer(), PassPlayer()], lambda e: slash in e.state.discard or e.finished)

    assert not engine.state.player(1).hand, "目标的那张被弃掉了"
    assert victim in engine.state.discard, "落点在弃牌堆"
    assert not engine.state.player(0).hand, "选项 2 不摸牌"
    assert engine.state.player(1).hp == 3, "杀照常结算"


def test_moukui_drops_the_discard_option_when_the_target_has_no_cards():
    """目标没有牌 ⇒ 闭集只剩「摸一张牌」（选项 2 **删掉**，不是置灰）。"""
    engine, slash = _park(owner_hand=())
    owner = _Script(use=_use_slash(slash, (1,)), choices=("moukui:draw",))
    _advance(engine, [owner, PassPlayer(), PassPlayer()], lambda e: slash in e.state.discard or e.finished)

    option_rows = [
        options
        for skill, options in zip(owner.asked, owner.options_seen)
        if ":option" in skill
    ]
    assert option_rows == [("moukui:draw",)], option_rows


def test_moukui_backlash_makes_the_target_discard_one_of_the_owners_cards():
    """「若如此做」+ 目标出【闪】⇒ **该目标**从伏完的手牌 / 装备区挑一张弃置。"""
    dodge = _cards("dodge")[0]
    spare = _cards("peach")[0]
    engine, slash = _park(owner_hand=(spare,), target_hand=(dodge,))
    # 选项 1（摸一张）：伏完在回打那一刻手里 = 备用那张 + 刚摸的那张。
    owner = _Script(use=_use_slash(slash, (1,)), choices=("moukui:draw",))
    target = _Script(dodge=dodge, pick=0)
    _advance(engine, [owner, target, PassPlayer()], lambda e: slash in e.state.discard or e.finished)

    assert target.picks_asked == 1, "回打那一问问的是**目标**，不是伏完"
    assert len(engine.state.player(0).hand) == 1, "两张里被其弃掉一张"
    discarded = [card for card in (spare,) if card in engine.state.discard]
    assert discarded == [spare]
    assert engine.state.player(1).hp == 4, "出【闪】⇒ 没有伤害"


def test_moukui_backlash_never_asks_when_the_owner_has_no_cards():
    """伏完没牌 ⇒ 回打整段不发生（**不发**一条只有 Pass 的询问）。"""
    dodge = _cards("dodge")[0]
    spare = _cards("peach")[0]
    # 选项 2（弃置其一张牌）不给自己补牌 ⇒ 伏完在这一刀之后仍是**空手**；
    # 槽位 0 = 手牌（打乱隐藏）、槽位 1 = 装备区那张 ⇒ 弃掉装备、目标手里仍留着【闪】。
    engine, slash = _park(owner_hand=(), target_hand=(dodge,), target_equip=(spare,))
    owner = _Script(use=_use_slash(slash, (1,)), choices=("moukui:discard",), pick=1)
    target = _Script(dodge=dodge, pick=0)
    _advance(engine, [owner, target, PassPlayer()], lambda e: slash in e.state.discard or e.finished)

    assert spare in engine.state.discard, "构造：目标装备区那张确实被弃了"
    assert not engine.state.player(0).hand
    assert target.picks_asked == 0, "没有牌可弃 ⇒ 连问都不问"
    assert engine.state.player(1).hp == 4, "【闪】照常生效"


def test_moukui_backlash_does_not_fire_after_declining():
    """放弃发动 ⇒ 出【闪】之后也没有回打。"""
    dodge = _cards("dodge")[0]
    spare = _cards("peach")[0]
    engine, slash = _park(owner_hand=(spare,), target_hand=(dodge,))
    owner = _Script(use=_use_slash(slash, (1,)), choices=(None,))
    target = _Script(dodge=dodge, pick=0)
    _advance(engine, [owner, target, PassPlayer()], lambda e: slash in e.state.discard or e.finished)

    assert target.picks_asked == 0
    assert engine.state.player(0).hand == [spare], "放弃 ⇒ 那张牌还在手里"
    assert engine.state.player(1).hp == 4


def test_moukui_asks_once_per_target_of_a_multi_target_slash():
    """多目标【杀】（方天画戟：最后的手牌）⇒ **每名目标各问一次**，各自独立决定。"""
    halberd = next(
        card_id
        for card_id, card in enumerate(PACK.deck.cards)
        if card.type == "halberd"
    )
    engine, slash = _park(owner_hand=(), owner_equip=(halberd,))
    owner = _Script(
        use=_use_slash(slash, (1, 2)), choices=("moukui:draw", None)
    )
    _advance(engine, [owner, PassPlayer(), PassPlayer()], lambda e: slash in e.state.discard or e.finished)

    activation = [skill for skill in owner.asked if ":option" not in skill]
    assert activation == ["hero.fuwan.moukui:1", "hero.fuwan.moukui:2"], activation
    assert engine.state.player(1).hp == 3 and engine.state.player(2).hp == 3, (
        "两人都吃这一刀的伤害；第二名只是**放弃**了谋溃（不是没被指定）"
    )
    assert engine.state.player(0).hand, "第一名目标选了摸牌 ⇒ 伏完手里多一张"


def test_moukui_condition_only_fires_for_the_owner_and_a_slash():
    """条件自校：别人的【杀】/ 不是【杀】的牌 ⇒ 条件为假（`test_hero_catalog` 的机械检查同源）。"""
    from types import SimpleNamespace

    from sgs.skills.catalog import MATCH_OWNER_KEY
    from sgs.skills.hero_sp1 import _moukui_condition

    engine, slash = _park(owner_hand=())
    trick = _cards("dismantlement")[0]
    host = SimpleNamespace(state=engine.state)
    good = SimpleNamespace(
        kind=FrameKind.USE,
        data={
            MATCH_OWNER_KEY: 0,
            "source": 0,
            "card": engine.state.card(slash),
            "targets": (1,),
        },
    )
    assert _moukui_condition(host, good) is True

    other = SimpleNamespace(kind=FrameKind.USE, data=dict(good.data, **{"source": 1}))
    assert _moukui_condition(host, other) is False, "别人的【杀】不触发"
    wrong_card = SimpleNamespace(
        kind=FrameKind.USE,
        data={
            MATCH_OWNER_KEY: 0,
            "source": 0,
            "card": engine.state.card(trick),
            "targets": (1,),
        },
    )
    assert _moukui_condition(host, wrong_card) is False, "不是【杀】族"


# ---------------------------------------------------------------------------
# SP武将组1·丁奉【短兵】【奋迅】（sp1-fuwan-dingfeng 票 02 / 04；用户 2026-12-08 签）
# ---------------------------------------------------------------------------

DINGFENG = "dingfeng"
DUANBING = "hero.dingfeng.duanbing"
FENXUN = "hero.dingfeng.fenxun"


def _dingfeng_state(
    *,
    owner_hand: tuple[int, ...] = (),
    owner_equip: tuple[int, ...] = (),
    target_hand: tuple[int, ...] = (),
    target_equip: tuple[int, ...] = (),
    third_hand: tuple[int, ...] = (),
    third_equip: tuple[int, ...] = (),
    fourth_hand: tuple[int, ...] = (),
    seats: int = 3,
):
    """丁奉在座位 0、出牌阶段；返回 ``(state, 那张【杀】的 id)``。"""
    slash = _cards("slash")[0]
    specs = [SeatSpec() for _ in range(seats)]
    specs[0] = SeatSpec(hero=DINGFENG, hand=(slash, *owner_hand), equip=owner_equip)
    specs[1] = SeatSpec(hand=target_hand, equip=target_equip)
    if seats > 2:
        specs[2] = SeatSpec(hand=third_hand, equip=third_equip)
    if seats > 3:
        specs[3] = SeatSpec(hand=fourth_hand)
    used = (
        slash,
        *owner_hand,
        *owner_equip,
        *target_hand,
        *target_equip,
        *third_hand,
        *third_equip,
        *fourth_hand,
    )
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=_deck_excluding(*used),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    return state, slash


class _DuanbingScript:
    """丁奉一侧：出【杀】→ 是否发动短兵 → 点场上那一名角色。"""

    def __init__(self, state, slash, *, targets=(1,), seat=None, activate=True) -> None:
        self._state = state
        self._slash = slash
        self._targets = targets
        self._seat = seat
        self._activate = activate
        self.used = False
        self.asked: list[str] = []
        self.seats_seen: list[tuple[str, ...]] = []

    def respond(self, query):
        from sgs.state import EndPhase, SelectOption, UseCard

        if query.kind == "PLAY_PHASE":
            if not self.used:
                for action in query.legal_actions:
                    if (
                        isinstance(action, UseCard)
                        and action.card.card_id == self._slash
                        and action.targets == self._targets
                    ):
                        self.used = True
                        return action
            for action in query.legal_actions:
                if isinstance(action, EndPhase):
                    return action
            return _pass(query)
        if query.kind == "SKILL_ACTIVATION":
            self.asked.append(str(query.skill_id or ""))
            if self._activate:
                for action in query.legal_actions:
                    if isinstance(action, ActivateSkill) and action.skill_id == DUANBING:
                        return action
            return _pass(query)
        if query.kind == "SELECT_OPTION":
            self.asked.append(str(query.skill_id or ""))
            self.seats_seen.append(tuple(query.options or ()))
            for action in query.legal_actions:
                if isinstance(action, SelectOption) and action.choice == f"seat:{self._seat}":
                    return action
            return _pass(query)
        return _pass(query)


def test_dingfeng_lands_in_the_sp1_table_with_two_skills():
    """数据面：``sp1`` 表里一条丁奉（吴 / 男 / 4 体力），两条技能都在 CATALOG 里。"""
    from sgs.data import load_heroes

    table = load_heroes("sp1")
    heroes = [hero for hero in table.heroes if hero.id == DINGFENG]
    assert len(heroes) == 1
    hero = heroes[0]
    assert (hero.kingdom.value, hero.gender.value, hero.hp_max) == ("wu", "male", 4)
    assert hero.true_name == "丁奉"
    assert hero.version == "sp1"
    assert hero.enabled is True
    assert [skill.id for skill in hero.skills] == ["duanbing", "fenxun"]
    assert all(hero_skill_id(DINGFENG, skill.id) in CATALOG for skill in hero.skills)


def test_duanbing_declares_the_card_text_and_one_seat_step():
    """`requirement` 逐字 + `USE_DESIGNATE_TARGET` 钩子 + 单步座位流水线 + 预发动。"""
    definition = CATALOG[DUANBING]
    assert definition.requirement == "你使用【杀】时可以多选择一名距离为1的角色为目标。"
    assert definition.locked is False
    assert definition.preactivated is True, "首步是座位步、池由条件保证非空 ⇒ 可以翻"
    (hook,) = definition.hooks
    assert hook.timing is Timing.USE_DESIGNATE_TARGET
    assert hook.forced is False, "牌面有「可以」⇒ 问"
    assert [type(step).__name__ for step in hook.flow.steps] == ["PickSeats"]
    assert "额外目标" in definition.step_requirements["seat"]


def test_duanbing_adds_a_distance_one_seat_as_an_extra_target():
    """点一名"距离 1、尚不是目标"的角色 ⇒ 它成为**完整的**目标（有自己的结算）。"""
    state, slash = _dingfeng_state()
    engine = Engine.from_state(state, seed=7)
    owner = _DuanbingScript(state, slash, targets=(1,), seat=2)
    run_queries(
        engine,
        [owner, PassPlayer(), PassPlayer()],
        lambda e: e.state.player(1).hp < 4 and e.state.player(2).hp < 4,
    )

    assert engine.state.player(1).hp == 3 and engine.state.player(2).hp == 3, (
        "追加的那一名也照常结算（不是只挂个名字）"
    )
    assert "hero.dingfeng.duanbing" in owner.asked


def test_duanbing_never_offers_a_seat_that_is_already_a_target():
    """两名角色 ⇒ 没有"尚不是目标"的座位 ⇒ 连"是否发动"都不问。"""
    state, slash = _dingfeng_state(seats=2)
    engine = Engine.from_state(state, seed=7)
    owner = _DuanbingScript(state, slash, targets=(1,), seat=None)
    run_queries(engine, [owner, PassPlayer()], lambda e: e.state.player(1).hp < 4)

    assert DUANBING not in owner.asked, "没有候选 ⇒ 不提供入口"


def test_duanbing_never_offers_a_seat_at_distance_two():
    """4 人局：座位 2 距离 2（隔一人）⇒ 只给座位 3。"""
    state, slash = _dingfeng_state(seats=4)
    engine = Engine.from_state(state, seed=7)
    owner = _DuanbingScript(state, slash, targets=(1,), seat=3)
    run_queries(
        engine,
        [owner, PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: e.state.player(1).hp < 4 and e.state.player(3).hp < 4,
    )

    assert ("seat:3",) == owner.seats_seen[0], "池里只有距离 1 的那一名"
    assert engine.state.player(2).hp == 4, "距离 2 的座位没被波及"


def test_duanbing_extra_target_still_passes_the_cards_own_legality():
    """【空城】：手牌为空的角色不能被指定为【杀】的目标 ⇒ 池里没有它、连问都不问。"""
    state, slash = _dingfeng_state(seats=3)
    engine = Engine.from_state(state, seed=7)
    assert engine.grant_skill(2, "hero.zhugeliang.kongcheng") is True
    from sgs.effects import check_targets

    assert check_targets(engine.state, 0, engine.state.card(slash)) == (1,), (
        "构造：空城把座位 2 从这张【杀】的合法目标里剔除"
    )
    owner = _DuanbingScript(state, slash, targets=(1,), seat=None)
    run_queries(engine, [owner, PassPlayer(), PassPlayer()], lambda e: e.state.player(1).hp < 4)

    assert DUANBING not in owner.asked, "唯一的候选被空城挡掉 ⇒ 不提供入口"


def test_duanbing_adds_nothing_when_declined():
    """放弃 ⇒ 只打原来的目标。"""
    state, slash = _dingfeng_state()
    engine = Engine.from_state(state, seed=7)
    owner = _DuanbingScript(state, slash, targets=(1,), seat=2, activate=False)
    run_queries(engine, [owner, PassPlayer(), PassPlayer()], lambda e: e.state.player(1).hp < 4)

    assert engine.state.player(2).hp == 4, "放弃 ⇒ 没有额外目标"
    assert DUANBING in owner.asked, "问过（只是拒了）"


def test_duanbing_extra_target_gets_its_own_dodge_window():
    """追加的目标照常进「成为目标时 → 结算」：它能用自己的【闪】响应这一刀。"""
    dodge = _cards("dodge")[0]
    state, slash = _dingfeng_state(third_hand=(dodge,))
    engine = Engine.from_state(state, seed=7)
    owner = _DuanbingScript(state, slash, targets=(1,), seat=2)

    class _Dodger:
        def __init__(self) -> None:
            self.asked = 0

        def respond(self, query):
            from sgs.state import UseCard

            if query.kind == "DODGE":
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.card_id == dodge:
                        self.asked += 1
                        return action
            return _pass(query)

    dodger = _Dodger()
    run_queries(
        engine,
        [owner, PassPlayer(), dodger],
        lambda e: e.state.player(1).hp < 4 and e.state.player(2).hp == 4 and dodger.asked,
    )

    assert dodger.asked == 1, "追加的目标有自己的【闪】窗口"
    assert engine.state.player(2).hp == 4, "【闪】抵消 ⇒ 它没有受伤"


def _fenxun_state(
    *, owner_hand: tuple[int, ...], target_equip: tuple[int, ...] = (), seats: int = 3
):
    """丁奉（座位 0）在出牌阶段、手里只有给定的牌；返回 ``(state, engine)``。"""
    specs = [SeatSpec(hero=DINGFENG, hand=tuple(owner_hand)), SeatSpec(equip=target_equip)]
    specs.extend(SeatSpec() for _ in range(seats - len(specs)))
    used = (*owner_hand, *target_equip)
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=_deck_excluding(*used),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    return state, Engine.from_state(state, seed=7)


def test_fenxun_declares_two_steps_and_the_distance_override():
    """`requirement` 逐字 + 两步流水线 + `DISTANCE_OVERRIDE` 修饰器 + 回合末簿记段。"""
    from sgs.effects import ModifierPoint

    definition = CATALOG[FENXUN]
    assert definition.requirement == (
        "出牌阶段限一次，你可以弃置一张牌，令你本回合计算与一名其他角色的距离视为1"
    )
    assert definition.locked is False
    assert definition.preactivated is True
    from sgs.skills import flow_for

    flow = flow_for(FENXUN, Timing.PHASE_PLAY_IDLE)
    assert flow is not None
    assert [type(step).__name__ for step in flow.steps] == ["PickCards", "PickSeats"]
    assert ModifierPoint.DISTANCE_OVERRIDE in {
        modifier.point for modifier in definition.modifiers
    }
    (hook,) = definition.hooks
    assert hook.timing is Timing.TURN_END
    assert hook.forced is True and hook.bookkeeping is True


def test_fenxun_makes_the_distance_one_even_past_a_defensive_horse():
    """「视为1」覆盖最终值：对方有 +1 马（距离 2）⇒ 发动后仍是 1。"""
    from sgs.effects import distance
    from sgs.skills.hero_sp1 import fenxun_target

    horse = next(
        card_id for card_id, card in enumerate(PACK.deck.cards) if card.type == "jueying"
    )
    state, engine = _fenxun_state(
        owner_hand=(_cards("peach")[0],), target_equip=(horse,), seats=5
    )
    assert distance(engine.state, 0, 1) == 2, "构造：+1 马把距离抬到 2"
    run_queries(
        engine,
        [_FenxunScript(seat=1), PassPlayer(), PassPlayer()],
        lambda e: fenxun_target(e.state, 0) == 1,
    )

    assert distance(engine.state, 0, 1) == 1, "「视为1」覆盖了坐骑"
    assert distance(engine.state, 0, 2) == 2, "只改那一名：座位 2 的距离原样"
    assert distance(engine.state, 1, 0) == 1, "反向（别人算到我）不受影响"


def test_fenxun_expires_when_the_owners_turn_ends():
    """「本回合」⇒ 回合末清位（簿记段），下一圈从没落位开始。"""
    from sgs.skills.hero_sp1 import fenxun_target

    state, engine = _fenxun_state(owner_hand=(_cards("peach")[0],))
    run_queries(
        engine,
        [_FenxunScript(seat=1), PassPlayer(), PassPlayer()],
        lambda e: fenxun_target(e.state, 0) == 1,
    )
    assert fenxun_target(engine.state, 0) == 1
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: ran_timing(e, Timing.TURN_END) and fenxun_target(e.state, 0) is None,
    )
    assert fenxun_target(engine.state, 0) is None, "回合末簿记段清位"


class _FenxunScript:
    """丁奉一侧：从**预发动清单**一次提交复合动作（弃哪张 + 选谁）。"""

    def __init__(self, *, seat: int, pick: int | None = None) -> None:
        self._seat = seat
        self._pick = pick
        self.used = False

    def respond(self, query):
        from sgs.state import ActivateSkill, EndPhase, SelectOption

        if query.kind == "PLAY_PHASE":
            manifest = (query.preactivations or {}).get(FENXUN)
            if manifest and not self.used:
                self.used = True
                card = self._pick
                if card is None:
                    for row in manifest[0].pool:
                        if row.options:
                            card = int(row.options[0])
                            break
                return ActivateSkill(
                    skill_id=FENXUN,
                    picks=(card,),
                    choices=(f"seat:{self._seat}",),
                    answers_seq=query.seq,
                )
            for action in query.legal_actions:
                if isinstance(action, EndPhase):
                    return action
        if query.kind == "SELECT_OPTION":
            for action in query.legal_actions:
                if isinstance(action, SelectOption) and action.choice == f"seat:{self._seat}":
                    return action
        return _pass(query)

"""魔曹植：引擎侧事实的回归（mo-caozhi 票 01 的 FW03 / FW05 两段）。

只钉**引擎事实**（注入与退境），不钉观感：技能询问面与版式归窗口验收。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
# 展示面那三条用例要读 `sgs_web.projection`（与 `test_m5_no_leak.py` / `test_web.py` 同一布局）。
if str(REPO_ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "tools"))

from sgs.data import RuleConfig, load_content_pack  # noqa: E402
from sgs.engine import Engine, instantiate_cards  # noqa: E402

PACK = load_content_pack(deck_profile="standard_108")
HEROES_WITH = ("mo_caozhi", "caocao", "guanyu", "liubei")
HEROES_WITHOUT = ("caocao", "guanyu", "liubei", "sunquan")


def _engine(heroes: tuple[str, ...], seed: int = 7) -> Engine:
    return Engine.new_game(
        seed=seed,
        rule_config=RuleConfig(player_count=4),
        pack=PACK,
        heroes=heroes,
    )


def test_chouli_is_injected_only_for_the_actual_hero_and_only_once() -> None:
    """四张【愁醴】按 D1 / D6 落地：只在魔曹植**实际上阵**时注入，整局只加一组。"""
    engine = _engine(HEROES_WITH)
    state = engine.state
    assert len(state.cards) == 108, "开局牌堆模板仍是 108 张（注入发生在 GAME_START）"

    engine.inject_chouli()
    created = tuple(card for card in state.cards if card.type == "chouli")
    assert len(created) == 4
    assert [card.suit for card in created] == ["spade", "heart", "club", "diamond"]
    assert {card.rank for card in created} == {7}
    assert {card.name for card in created} == {"愁醴"}
    assert state.chouli_injected is True

    engine.inject_chouli()
    assert len(state.cards) == 112, "第二次调用是零动作（整局只加一组）"


def test_chouli_is_not_injected_without_the_hero() -> None:
    """只入池 / 复制技能都不注入：判据是"谁真的在座"（D6），不是技能或名字。"""
    engine = _engine(HEROES_WITHOUT)
    engine.inject_chouli()
    assert engine.state.chouli_injected is False
    assert len(engine.state.cards) == 108


def test_the_realm_ends_on_the_owners_next_real_flip() -> None:
    """「幽思境」的退出口径（用户裁定的「退出规则」）：只在拥有者**真的**翻面时退。

    幂等写（同一朝向）不是事件、也不退境；翻面一次即清。
    """
    engine = _engine(HEROES_WITH)
    engine.inject_chouli()
    state = engine.state
    player = state.player(0)
    _enter_yousijing(engine, 0)

    assert engine.set_flipped(None, 0, player.flipped) is False, "同一朝向的写不是事件"
    assert _in_yousijing(engine, 0), "没翻成面就不退境"

    changed = engine.set_flipped(None, 0, not player.flipped)
    assert changed is True
    assert not _in_yousijing(engine, 0), "拥有者下一次实际翻面即退境"
    assert player.realm_order == 0, "入境序随退境归零"


def test_the_club_exemption_reaches_both_distance_and_count_checks() -> None:
    """A5：♣豁免是**座位**上的回合事实，两个判定点都读它（不是技能实例上的修饰器）。

    距离面：4 人局里【杀】正常只够到相邻两座；带豁免时全场都进目标池。
    故意**不**挂任何技能实例——判据若退回修饰器链，这条立刻红。
    """
    from sgs.effects import check_targets

    engine = _engine(HEROES_WITH)
    state = engine.state
    slash = next(card for card in state.cards if card.type == "slash" and card.suit == "club")
    player = state.player(0)
    player.hand.append(slash.card_id)
    state.cards = state.cards  # 牌面表只读；这张牌本来就在牌堆里，这里只借用它的牌面

    plain = check_targets(state, 0, slash)
    player.club_use_exempt = True
    exempt = check_targets(state, 0, slash)

    assert set(plain) < set(exempt), "♣豁免后目标池必须变大（距离限制被豁免）"
    assert set(exempt) == {1, 2, 3}, "4 人局里♣【杀】豁免距离后全场都是合法目标"


def test_the_three_skills_are_declared_with_their_short_ids() -> None:
    """三条技能的全限定 id（``SKILL_FILES`` 按**短 id** 反查族级单测，故这里逐字点名）。"""
    from sgs.skills import CATALOG

    for skill_id in ("hero.mo_caozhi.weiqing", "hero.mo_caozhi.shiwei", "hero.mo_caozhi.shuli"):
        assert skill_id in CATALOG


# ---------------------------------------------------------------------------
# FW04 / FW05 的**展示面**：四种座位标签（mo-caozhi 票 01 / §2.4；用户 T23）
# ---------------------------------------------------------------------------


def _seat_tags(engine: Engine, seat: int = 0) -> dict[str, dict]:
    """按**真实产出路径**取一个座位的 ``hero_tags``（`visible_snapshot` 用的同一函数）。

    判据只读服务端下发的载荷（不是直接调构造器）：标签漏登 / 画错座位都会在这里红。
    """
    from sgs_web.projection import seat_hero_tags

    return {tag["tag"]: tag for tag in seat_hero_tags(engine.state, seat)}


def test_the_four_seat_badges_come_from_engine_facts() -> None:
    """四种标签一次画齐：维清：N / 式微：X/7 / 幽思境 / 维清：♣无限。

    读口全部是**引擎事实**（记录表 / 三段进度位 / 角色独立状态 / 回合标签），投影不复制
    任何一条规则判据；`seat_hero_tags` 是 `visible_snapshot` 的同一条产出路径。
    """
    from sgs.skills.hero_mo_caozhi import _shiwei_set_progress

    engine = _engine(HEROES_WITH)
    state = engine.state
    # ① 维清：两条记录（第二条挂在别人名下——记录是全场事实，不按拥有者过滤）。
    tricks = [card for card in state.cards if card.name == "无中生有"][:2]
    state.note_weiqing_record(state.player(0).uid, tricks[0].card_id)
    state.note_weiqing_record(state.player(1).uid, tricks[1].card_id)
    # ② 式微：进度 3/7（位段写入口就是技能自己用的那一个）。
    _shiwei_set_progress(state, 0, 3)
    # ③ 幽思境 + ④ ♣豁免：两个座位级事实（幽思境走引擎魔境槽）。
    _enter_yousijing(engine, 0)
    state.player(0).club_use_exempt = True

    tags = _seat_tags(engine, 0)
    assert tags["weiqing"]["label"] == "维清：2"
    assert tags["shiwei"]["label"] == "式微：3/7"
    assert tags["realm"]["label"] == "幽思境", "魔境统一标签（mo-realm 票 02）"
    assert tags["realm"]["realm_id"] == MO_YOUSIJING
    assert tags["realm"]["realm_order"] == 1, "入境序 = 引擎全局序的第一个"
    assert tags["weiqing_club"]["label"] == "维清：♣无限"


def test_the_weiqing_badge_previews_every_recorded_card() -> None:
    """T23：多牌预览 `cards`，只有一条时**同时**带旧的单牌字段 `card`（兼容旧读取方）。"""
    engine = _engine(HEROES_WITH)
    state = engine.state
    tricks = [card for card in state.cards if card.name == "无中生有"][:2]

    state.note_weiqing_record(state.player(0).uid, tricks[0].card_id)
    single = _seat_tags(engine, 0)["weiqing"]
    assert single["label"] == "维清：1"
    assert [card["card_id"] for card in single["cards"]] == [tricks[0].card_id]
    assert single["card"]["card_id"] == tricks[0].card_id, "单条记录兼容旧单牌字段"

    state.note_weiqing_record(state.player(1).uid, tricks[1].card_id)
    many = _seat_tags(engine, 0)["weiqing"]
    assert many["label"] == "维清：2"
    assert [card["card_id"] for card in many["cards"]] == [
        tricks[0].card_id,
        tricks[1].card_id,
    ], "按登记序给全部记录牌面（悬浮一次看到 N 张）"
    assert "card" not in many, "多牌档不再写单牌字段（读取方以 `cards` 为准）"


def test_the_shiwei_progress_is_kept_while_in_the_realm() -> None:
    """B2 / §2.5：境内**暂停累计但保留进度** ⇒ 标签照显（不是清零）。"""
    from sgs.skills.hero_mo_caozhi import _shiwei_set_progress

    engine = _engine(HEROES_WITH)
    _shiwei_set_progress(engine.state, 0, 5)
    _enter_yousijing(engine, 0)
    tags = _seat_tags(engine, 0)
    assert tags["shiwei"]["label"] == "式微：5/7"
    assert tags["realm"]["label"] == "幽思境"


# ---------------------------------------------------------------------------
# 定向回归 T01–T21（mo-caozhi 票 01 §6：先做 T01 / T08 / T10 / T15 / T17 / T20 / T22）
#
# 全部落在**引擎语义**上（AGENTS.md 流程 5：规则结算必须写测试）；询问面 / 版式 /
# 动效归窗口验收，不在这里写观感断言。
# ---------------------------------------------------------------------------

from sgs.effects import behavior_for  # noqa: E402
from sgs.skills import MO_YOUSIJING, RealmExitReason, dispatch_timing  # noqa: E402
from sgs.skills.active import _phase_flags  # noqa: E402
from sgs.skills.hero_mo_caozhi import _shiwei_progress  # noqa: E402

_CARDS = instantiate_cards(PACK)
"""108 张牌实例（``card_id`` = 数据表下标；``DeckCard`` 本身不带 id 与行为字段）。"""


def _id_of_suit(suit: str, count: int) -> list[int]:
    return [
        index
        for index, card in enumerate(_CARDS)
        if str(getattr(card.suit, "value", card.suit)) == suit
    ][:count]


def _clubs(count: int) -> list[int]:
    return _id_of_suit("club", count)


def _plain_tricks() -> list[int]:
    """非延时普通锦囊的实体牌 id（按数据表序）。"""
    from sgs.data import Category, card_category

    out: list[int] = []
    for card in _CARDS:
        if card_category(PACK.pack_id, card.type) is not Category.TRICK:
            continue
        if behavior_for(card).is_delayed:
            continue
        out.append(card.card_id)
    return out


def _delayed_trick() -> int:
    from sgs.data import Category, card_category

    for card in _CARDS:
        if card_category(PACK.pack_id, card.type) is not Category.TRICK:
            continue
        if behavior_for(card).is_delayed:
            return card.card_id
    raise AssertionError("内容包里没有延时锦囊")


def _table(*, hand=(), deck=(), discard=(), others: int = 2, hero: str = "mo_caozhi"):
    """座位 0 = 魔曹植、其余空白的最小局面（合成帧派发 / 真搬牌都走它）。"""
    from support import SeatSpec, build_state

    seats = [SeatSpec(hero=hero, hand=tuple(hand))]
    seats += [SeatSpec() for _ in range(others)]
    state = build_state(
        pack=PACK, seats=seats, deck=tuple(deck), discard=tuple(discard), turn_seat=0
    )
    return Engine.from_state(state, seed=7)


def _fire(engine: Engine, timing, frame=None, *, kind=None, **data):
    """在合成帧上派发一个时机（真派发环 + 真引擎缓冲）。"""
    from sgs.resolution import Frame

    if frame is None:
        frame = Frame(kind=kind, data=dict(data))
    dispatch_timing(engine, frame, timing)
    return frame


def _enter_yousijing(engine: Engine, *seats: int) -> None:
    """让这些座位进「幽思境」（**引擎唯一入境口** `Engine.enter_realm`；mo-realm 票 02）。

    旧的 ``Player.in_realm = True`` 直写已删：魔境是引擎级状态（`Player.realm_id` +
    入境序号），测试摆局面也走同一个写入口。
    """
    for seat in seats:
        engine.enter_realm(None, int(seat), MO_YOUSIJING)


def _in_yousijing(engine: Engine, seat: int = 0) -> bool:
    """这个座位此刻在不在「幽思境」里（读**引擎魔境槽**，不是 `in_realm` 布尔）。"""
    return engine.state.player(int(seat)).realm_id == MO_YOUSIJING


def _fire_realm_turn_end(engine: Engine, *, turn_seat: int = 0) -> None:
    """派发一次 ``TURN_END``（「幽思境」的回合末收益是这条时机上的一个强制候选，Q4）。"""
    from sgs.timing import Timing

    _fire(engine, Timing.TURN_END, source=int(turn_seat))


# --- 维清 T01–T03 ----------------------------------------------------------


def test_t01_weiqing_draws_one_after_any_real_flip() -> None:
    """T01（A1 前半）：**任一角色**翻面后，拥有者摸一张（强制、不询问）。"""
    from sgs.state import FlippedChangeDelta
    from sgs.timing import Timing

    club = _clubs(1)[0]
    engine = _table(deck=(club,))
    _fire(
        engine,
        Timing.STATE_FLIPPED,
        change=FlippedChangeDelta(seat=2, flipped=True),
    )
    assert engine.state.player(0).hand == [club], "翻的是别人，摸牌的是魔曹植"


def test_t02_weiqing_records_only_the_first_plain_trick_per_character() -> None:
    """T02（A1 / A2）：每名角色**整局一条**记录，且只有第一条触发摸牌。"""
    from sgs.resolution import Frame
    from sgs.state import FIRST_TRICK_RECORD_KEY, FrameKind
    from sgs.timing import Timing

    first, second = _plain_tricks()[:2]
    deck = _clubs(2)
    engine = _table(deck=tuple(deck))
    owner_uid = engine.state.player(0).uid

    frame = Frame(kind=FrameKind.USE, data={"source": 0, "card": _CARDS[first]})
    engine.note_use_completed(frame)
    assert engine.state.weiqing_records == [(owner_uid, first)]
    assert frame.data[FIRST_TRICK_RECORD_KEY] == (owner_uid, first)
    _fire(engine, Timing.RESOLVE_AFTER_END, frame)
    assert engine.state.player(0).hand == [deck[0]], "第一条记录结算完成 ⇒ 摸一张"

    again = Frame(kind=FrameKind.USE, data={"source": 0, "card": _CARDS[second]})
    engine.note_use_completed(again)
    assert engine.state.weiqing_records == [(owner_uid, first)], "每名角色整局至多一条"
    assert FIRST_TRICK_RECORD_KEY not in again.data, "第二个普通锦囊不再登记"
    _fire(engine, Timing.RESOLVE_AFTER_END, again)
    assert engine.state.player(0).hand == [deck[0]], "第二条不摸牌"


def test_t02b_virtual_transformed_and_delayed_tricks_do_not_occupy_a_record() -> None:
    """T02 的另一半（A1 的判定单位）：转化 / 纯虚拟 / 延时锦囊都不登记。"""
    from sgs.resolution import Frame
    from sgs.state import CardRef, FrameKind

    engine = _table(deck=tuple(_clubs(3)))
    plain = _CARDS[_plain_tricks()[0]]
    virtual = CardRef(card_id=-1, type=plain.type, name=plain.name, suit="club", rank=7)
    transformed = CardRef(
        card_id=-2,
        type=plain.type,
        name=plain.name,
        suit="club",
        rank=7,
        virtual_sources=(5,),
    )
    delayed = _CARDS[_delayed_trick()]

    for label, card in (("纯虚拟", virtual), ("转化", transformed), ("延时", delayed)):
        frame = Frame(kind=FrameKind.USE, data={"source": 0, "card": card})
        engine.note_use_completed(frame)
        assert engine.state.weiqing_records == [], f"{label}锦囊不该登记"
        assert frame.data.get("weiqing_recorded") is None


def test_t03_a_suppressed_weiqing_still_records_but_does_not_draw() -> None:
    """T03（A2）：技能**失效期**照常登记历史、但不摸牌；恢复后可查旧记录、无追补。"""
    from sgs.resolution import Frame
    from sgs.state import FrameKind, SkillSuppressionPredicate
    from sgs.skills import MO_WEIQING
    from sgs.timing import Timing

    trick = _plain_tricks()[0]
    engine = _table(deck=tuple(_clubs(2)))
    engine.suppress_skills(0, MO_WEIQING, predicate=SkillSuppressionPredicate.SELF)

    frame = Frame(kind=FrameKind.USE, data={"source": 0, "card": _CARDS[trick]})
    engine.note_use_completed(frame)
    assert engine.state.weiqing_records == [(engine.state.player(0).uid, trick)], (
        "失效不挡登记（与技能是否有效无关）"
    )
    _fire(engine, Timing.RESOLVE_AFTER_END, frame)
    assert engine.state.player(0).hand == [], "失效期不摸牌"


# --- 式微 / 幽思境入口 T06–T07 ---------------------------------------------


def test_t06_shiwei_counts_gained_clubs_by_card_and_enters_the_realm_at_seven() -> None:
    """T06（B1 / B3）：实际获得入手♣逐张累计，满七**清零并入境**（一批跨过只进一次）。"""
    from sgs.state import MoveReason, Zone, ZoneRef

    engine = _table(deck=tuple(_clubs(8)))
    state = engine.state
    for index in range(6):
        engine.move_in_frame(
            None,
            (state.card(_clubs(8)[index]),),
            to_zone=ZoneRef(Zone.HAND, 0),
            reason=MoveReason.DRAW,
            owner=0,
            actor=0,
        )
    progress = _shiwei_progress(state, 0)
    assert progress == 6 and not _in_yousijing(engine, 0), f"六张：{progress}"

    engine.move_in_frame(
        None,
        (state.card(_clubs(8)[6]),),
        to_zone=ZoneRef(Zone.HAND, 0),
        reason=MoveReason.DRAW,
        owner=0,
        actor=0,
    )
    assert _in_yousijing(engine, 0), "第七张♣ ⇒ 入境（引擎魔境槽）"
    assert _shiwei_progress(state, 0) == 0, "入境时清零"


def test_t07_shiwei_does_not_count_while_in_the_realm_and_is_not_diluted_by_other_cards() -> None:
    """T07（B2 / B6）：境内不累计；只有♣且**真进手牌**的牌才计数（一张普通牌不加）。"""
    from sgs.state import MoveReason, Zone, ZoneRef

    heart = _id_of_suit("heart", 1)[0]
    engine = _table(deck=tuple(_clubs(9)) + (heart,))
    state = engine.state
    _enter_yousijing(engine, 0)
    engine.move_in_frame(
        None,
        (state.card(_clubs(9)[0]),),
        to_zone=ZoneRef(Zone.HAND, 0),
        reason=MoveReason.DRAW,
        owner=0,
        actor=0,
    )
    assert _shiwei_progress(state, 0) == 0, "境内一律不累计"

    engine.leave_realm(None, 0, reason=RealmExitReason.FLIPPED)
    engine.move_in_frame(
        None,
        (state.card(heart),),
        to_zone=ZoneRef(Zone.HAND, 0),
        reason=MoveReason.DRAW,
        owner=0,
        actor=0,
    )
    assert _shiwei_progress(state, 0) == 0, "红桃不计数"


# --- 幽思境回合末 E1–E8（T17–T21）-------------------------------------------


def _realm_engine(*, discard, causes: dict[int, str], deck=(), realm_seats=(0,), clubs=()):
    """摆好一个「回合末」局面：弃牌堆 + 逐牌入弃原因 + 入境座位。"""
    engine = _table(deck=tuple(deck), discard=tuple(discard), others=2)
    state = engine.state
    for card_id, cause in causes.items():
        state.note_discard_cause((card_id,), cause)
    for seat in realm_seats:
        engine.enter_realm(None, int(seat), MO_YOUSIJING)
    return engine


def test_t17_the_realm_takes_normal_tricks_that_entered_the_discard_not_by_a_use() -> None:
    """T17（E1 / E3 / E4）：首段 = 本回合**非因使用**入弃的**普通**锦囊，逐张进手牌。"""
    plain = _plain_tricks()[0]
    delayed = _delayed_trick()
    used = _plain_tricks()[1]
    basic = _first_of_category("basic")
    discard = (plain, delayed, used, basic)
    engine = _realm_engine(
        discard=discard,
        causes={plain: "other", delayed: "other", used: "use", basic: "other"},
    )
    _fire_realm_turn_end(engine)
    hand = engine.state.player(0).hand
    assert hand == [plain], f"只有那张普通锦囊进手牌：{hand}"


def test_t18_the_bonus_card_comes_only_when_the_first_batch_contains_a_club() -> None:
    """T18（E5 / E6）：首段实得里有♣ ⇒ 额外一张任意锦囊（先牌堆、没有才弃牌堆）。"""
    from sgs.data import Category, card_category

    club_trick = next(
        card_id
        for card_id in _plain_tricks()
        if str(getattr(_CARDS[card_id].suit, "value", _CARDS[card_id].suit)) == "club"
    )
    bonus_source = [
        card.card_id
        for card in engine_cards()
        if card_category(PACK.pack_id, card.type) is Category.TRICK
    ]
    engine = _realm_engine(
        discard=(club_trick,),
        causes={club_trick: "other"},
        deck=tuple(bonus_source[:3]),
    )
    _fire_realm_turn_end(engine)
    hand = engine.state.player(0).hand
    assert hand[0] == club_trick, "首段那张先到手"
    assert len(hand) == 2, f"♣首段 ⇒ 额外一张锦囊：{hand}"
    assert hand[1] in bonus_source, "奖励那张也是锦囊"


def test_t18b_no_bonus_card_without_a_club_in_the_first_batch() -> None:
    """T18 的反面（E5 的条件）：首段没有♣ ⇒ **不**发奖励。"""
    plain = next(
        card_id
        for card_id in _plain_tricks()
        if str(getattr(_CARDS[card_id].suit, "value", _CARDS[card_id].suit)) != "club"
    )
    engine = _realm_engine(
        discard=(plain,), causes={plain: "other"}, deck=tuple(_plain_tricks()[:3])
    )
    _fire_realm_turn_end(engine)
    assert engine.state.player(0).hand == [plain], "没有♣ ⇒ 只有首段那一张"


def test_t19_an_empty_batch_is_silent() -> None:
    """T19（F4 的前半）：弃牌堆里没有符合条件的牌 ⇒ 什么都不取、也不发提示。"""
    engine = _realm_engine(discard=(), causes={}, deck=tuple(_clubs(2)))
    _fire_realm_turn_end(engine)
    assert engine.state.player(0).hand == []
    assert engine.card_notices == (), "空批静默（不打扰玩家）"


def test_t20_the_bonus_falls_back_to_the_discard_pile_and_reports_when_both_are_empty() -> None:
    """T20（E6 / F4）：奖励先牌堆、缺额弃牌堆；两堆都没有 ⇒ 一条**私有**不足提示。"""
    from sgs.data import Category, card_category

    club_trick = next(
        card_id
        for card_id in _plain_tricks()
        if str(getattr(_CARDS[card_id].suit, "value", _CARDS[card_id].suit)) == "club"
    )
    # 首段排除延时锦囊 ⇒ 它留在弃牌堆里，正是奖励那一张的**弃牌堆兜底**。
    spare = _delayed_trick()
    engine = _realm_engine(
        discard=(club_trick, spare), causes={club_trick: "other", spare: "other"}
    )
    _fire_realm_turn_end(engine)
    assert engine.state.player(0).hand == [club_trick, spare], (
        "牌堆空 ⇒ 奖励从弃牌堆补（任意锦囊，含延时）"
    )
    assert engine.card_notices == (), "弃牌堆补到了 ⇒ 不算不足"

    # 两堆都没有别的锦囊 ⇒ 首段那张拿走之后请求失败，恰好一条提示。
    engine = _realm_engine(discard=(club_trick,), causes={club_trick: "other"})
    _fire_realm_turn_end(engine)
    assert len(engine.card_notices) == 1, "两堆都没有 ⇒ 一条私有提示"
    assert engine.card_notices[0].seat == 0
    assert (engine.card_notices[0].wanted, engine.card_notices[0].taken) == (1, 0)


def test_t21_every_realm_owner_is_processed_in_seat_order() -> None:
    """T21（E8）：多人同时境内 ⇒ 按座位序逐个处理，前人取走的不给后人。"""
    plain = _plain_tricks()[:2]
    engine = _realm_engine(
        discard=tuple(plain),
        causes={plain[0]: "other", plain[1]: "other"},
        realm_seats=(0, 1),
    )
    _fire_realm_turn_end(engine)
    assert engine.state.player(0).hand, "座位 0 先取"
    assert engine.state.player(0).hand[0] in plain


def test_t21b_every_realm_owner_takes_its_own_share_in_seat_order() -> None:
    """T21（E8 / mo-realm 票 02）：多人各持一种魔境 ⇒ 按座位环逐个成候选、各自重新算。"""
    plain = _plain_tricks()[:2]
    engine = _realm_engine(
        discard=tuple(plain),
        causes={plain[0]: "other", plain[1]: "other"},
        realm_seats=(0, 1),
    )
    _fire_realm_turn_end(engine)
    assert engine.state.player(0).hand == list(plain), "座位 0 先取（首段 = 全部符合的牌）"
    assert engine.state.player(1).hand == [], "座位 1 重查局面：前人取走的不给后人"
    assert engine.state.discard == [], "收益真的把牌搬走了"

    # 只有座位 1 在境内 ⇒ 按座位环轮到它时照样成候选、取到同一批牌。
    lonely = _realm_engine(
        discard=tuple(plain),
        causes={plain[0]: "other", plain[1]: "other"},
        realm_seats=(1,),
    )
    _fire_realm_turn_end(lonely)
    assert lonely.state.player(1).hand == list(plain)
    assert lonely.state.player(0).hand == [], "不在境内的人没有候选"


def test_t22_a_real_death_cleanup_leaves_a_retrievable_plain_trick_but_not_used_or_delayed_ones() -> None:
    """真实引擎：别人阵亡清出的普通锦囊被幽思境取回；因使用入弃与延时锦囊仍排除。

    阵亡清区是直调 ``move_card`` 的路径（不走 ``_apply_move_step``）；原因必须由搬牌原语
    自己留下，否则 ``turn_discard_log`` 里没有条目、幽思境首段把它当成不可取。
    """
    from sgs.data import Identity
    from sgs.resolution import Frame
    from sgs.state import FrameKind, MoveReason, Zone, ZoneRef
    from support import PassPlayer, SeatSpec, build_state, declare_death, run_queries

    plain, used = _plain_tricks()[:2]
    delayed = _delayed_trick()
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="mo_caozhi", identity=Identity.LORD),
            SeatSpec(hand=(plain, delayed), identity=Identity.REBEL),
            SeatSpec(hand=(used,), identity=Identity.REBEL),
            SeatSpec(identity=Identity.RENEGADE),
        ],
        deck=(),
        rule_config=RuleConfig(player_count=4),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    _enter_yousijing(engine, 0)

    # 对照：本回合因使用入弃的普通锦囊（真实引擎的 USE 帧搬牌）。
    used_frame = Frame(kind=FrameKind.USE, data={"source": 2, "card": state.card(used)})
    engine.move_in_frame(
        used_frame,
        (state.card(used),),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.USE,
        owner=2,
        actor=2,
    )
    assert state.last_discard_cause(used) == "use"

    declare_death(engine, 1)
    run_queries(
        engine,
        [PassPlayer() for _ in state.players],
        lambda current: plain in current.state.discard
        and not any(frame.kind is FrameKind.DEATH for frame in current.stack.frames),
    )

    assert state.last_discard_cause(plain) not in (None, "use")
    assert state.last_discard_cause(delayed) not in (None, "use")

    _fire_realm_turn_end(engine)
    assert state.player(0).hand == [plain], "阵亡清区的普通锦囊被取回"
    assert used in state.discard, "因使用入弃的普通锦囊仍被排除"
    assert delayed in state.discard, "延时锦囊仍被排除"


def test_the_realm_reward_is_a_forced_turn_end_candidate_after_the_migration() -> None:
    """mo-realm 票 02 / Q4：回合末收益从 `_turn_end` 的**直接调用**搬进同时机队列。

    旧形状是引擎在派发 ``TURN_END`` 之前先跑一遍 `_realm_turn_end`（必先跑）；新形状是一条
    ``REALM`` 效果的**强制** ``TURN_END`` 钩子 —— 与同座位的武将技能的候选同面（Q12：
    一个候选里跑完 E1–E8）。
    """
    from sgs.skills import CATALOG
    from sgs.timing import Timing

    definition = CATALOG[MO_YOUSIJING]
    assert definition.carrier.value == "REALM", "魔境效果是 REALM 载体"
    hooks = [hook for hook in definition.hooks if hook.timing is Timing.TURN_END]
    assert len(hooks) == 1 and hooks[0].forced is True, "TURN_END 上恰一个强制候选"

    plain = _plain_tricks()[0]
    engine = _realm_engine(discard=(plain,), causes={plain: "other"})
    assert not hasattr(engine, "_realm_turn_end"), "引擎里的直接调用已删（不再「必先跑」）"
    assert engine.state.player(0).hand == [], "没派发 TURN_END 之前一个牌都不取"
    _fire_realm_turn_end(engine)
    assert engine.state.player(0).hand == [plain], "派发 TURN_END ⇒ 候选跑、收益到手"


def test_the_realm_reward_is_paid_once_per_owner_on_reentry() -> None:
    """幂等位按 owner / 候选记在**帧私有**：同帧重入（挂起续跑）不重搬、不重播。"""
    from sgs.resolution import Frame
    from sgs.skills import CATALOG
    from sgs.skills.catalog import MATCH_OWNER_KEY
    from sgs.state import FrameKind
    from sgs.timing import Timing

    hook = next(
        hook
        for hook in CATALOG[MO_YOUSIJING].hooks
        if hook.timing is Timing.TURN_END
    )
    plain = _plain_tricks()[0]
    engine = _realm_engine(discard=(plain,), causes={plain: "other"})
    frame = Frame(kind=FrameKind.USE, data={"source": 0, MATCH_OWNER_KEY: 0})

    hook.handler(engine, frame)
    hook.handler(engine, frame)  # 挂起续跑：同一个动作帧从头重入

    assert engine.state.player(0).hand == [plain], "同帧重入不重付"
    tail = [(item.skill_id, item.ink) for item in engine.skill_activations]
    assert tail == [("hero.mo_caozhi.yousijing", False)], f"台词也只响一次：{tail}"


def _first_of_category(category: str) -> int:
    """某一大类里第一张实体牌（T17 的"基本牌"必须真的是基本牌）。"""
    from sgs.data import Category, card_category

    for card in _CARDS:
        if card_category(PACK.pack_id, card.type) is Category(category):
            return card.card_id
    raise AssertionError(f"内容包里没有 {category} 类别的牌")


def engine_cards():
    """内容包里的全部牌实例（测试读数用；与 ``state.cards`` 同源）。"""
    return _CARDS


# --- 黍离 T09–T11 ----------------------------------------------------------


def test_t09_shuli_is_not_offered_without_a_payable_card() -> None:
    """T09（C1 的前置）：手牌 / 装备区都没有牌 ⇒ 不进候选池（不弹一个付不起的窗）。"""
    from sgs.effects import CandidateScope, ModifierContext
    from sgs.skills import MO_SHULI
    from sgs.skills.hero_mo_caozhi import _shuli_offers

    empty = _table(hand=())
    ctx = ModifierContext(
        subject=0, owner=0, skill_id=MO_SHULI, scope=CandidateScope.PLAY
    )
    assert _shuli_offers(empty.state, ctx, ()) == (), "无牌可弃 ⇒ 不开放"

    payable = _table(hand=(_clubs(1)[0],))
    offered = _shuli_offers(payable.state, ctx, ())
    assert len(offered) == 1 and offered[0].skill_id == MO_SHULI, "有牌可弃 ⇒ 开放"


def test_t10_shuli_takes_two_same_suit_cards_deck_first_and_discard_top_up() -> None:
    """T10（C1）：①同花色至多两张——牌堆优先、缺额弃牌堆补；只有一张也照拿。"""
    from sgs.skills.hero_mo_caozhi import _shuli_take_two

    clubs = _clubs(3)
    two = _table(deck=(clubs[0], clubs[1]))
    _shuli_take_two(two, None, 0, "club")
    assert sorted(two.state.player(0).hand) == sorted(clubs[:2]), (
        "牌堆里够两张就直接取两张（取哪张是均匀随机，不按牌堆序）"
    )
    assert two.card_notices == ()

    one_plus_one = _table(deck=(clubs[0],), discard=(clubs[1],))
    _shuli_take_two(one_plus_one, None, 0, "club")
    assert sorted(one_plus_one.state.player(0).hand) == sorted(clubs[:2]), (
        "牌堆一张 + 弃牌堆补一张（两区各随机，不看牌堆序）"
    )

    only_one = _table(deck=(clubs[0],))
    _shuli_take_two(only_one, None, 0, "club")
    assert only_one.state.player(0).hand == [clubs[0]], "只有一张也照拿"
    assert len(only_one.card_notices) == 1, "没拿满 ⇒ 一条私有提示"


def test_t10b_shuli_takes_nothing_and_reports_once_when_no_same_suit_card_exists() -> None:
    """T10 的零张档：两堆都没有同花色 ⇒ 一张不拿、只发**一条**请求级提示。"""
    from sgs.skills.hero_mo_caozhi import _shuli_take_two

    hearts = _id_of_suit("heart", 2)
    engine = _table(deck=tuple(hearts))
    _shuli_take_two(engine, None, 0, "club")
    assert engine.state.player(0).hand == []
    assert len(engine.card_notices) == 1
    notice = engine.card_notices[0]
    assert (notice.wanted, notice.taken, notice.zones) == (
        2,
        0,
        ("deck", "discard"),
    )


def test_t11_shuli_chouli_is_scoped_to_the_paid_suit_in_both_zones() -> None:
    """T11（C3 / C4 + FW02）：②只取**与弃置牌同花色**的【愁醴】——弃牌堆侧也收窄。

    旧实现的弃牌堆那一路没有花色判据（原语没有这个形参），取到异花色的【愁醴】是确定的
    实现错误；FW02 的请求对象把花色补成两个区**同一条**闸门。
    """
    from sgs.skills.hero_mo_caozhi import _shuli_take_chouli

    engine = _table(deck=())
    engine.inject_chouli()
    state = engine.state
    by_suit = {str(state.card(cid).suit): cid for cid in _chouli_ids(engine)}
    for card_id in by_suit.values():
        state.deck.remove(card_id)
    state.discard.extend([by_suit["spade"], by_suit["heart"]])

    _shuli_take_chouli(engine, None, 0, "heart")
    assert state.player(0).hand == [by_suit["heart"]], "只拿♡那张，不拿♤那张"
    assert state.discard == [by_suit["spade"]]
    assert engine.card_notices == ()


def _chouli_ids(engine: Engine) -> list[int]:
    return [card.card_id for card in engine.state.cards if card.type == "chouli"]


# --- 愁醴 T12–T16 ----------------------------------------------------------


def test_t12_chouli_is_one_shared_group_and_the_deck_template_stays_put() -> None:
    """T12（D1 / D6）：四张一次性注入、牌堆模板不动、无该将零动作（引擎侧再钉一遍）。"""
    with_hero = _engine(HEROES_WITH)
    with_hero.inject_chouli()
    assert len(with_hero.state.cards) == 112
    assert len(_chouli_ids(with_hero)) == 4
    assert with_hero.state.player(0).hero == "mo_caozhi"

    without = _engine(HEROES_WITHOUT)
    without.inject_chouli()
    assert len(without.state.cards) == 108 and without.state.chouli_injected is False


def test_t13_chouli_reuses_the_wine_effect_and_the_shared_use_limit() -> None:
    """T13（D2）：酒效果走同一个 op、共用同一个计数键（主动与濒死自救同一份次数）。"""
    from sgs.effects import OPS, WINE_COUNT_KEY, behavior_for

    engine = _table(deck=())
    engine.inject_chouli()
    ref = engine.state.card(_chouli_ids(engine)[0])
    behavior = behavior_for(ref)
    assert behavior.use_limit.count_key == WINE_COUNT_KEY, "与【酒】共用回合次数"
    assert tuple(op.op for op in behavior.effects) == ("resolve_wine",), (
        "复用【酒】的结算 op（不另写一份加伤逻辑）"
    )
    assert "resolve_wine" in OPS


def test_t14_chouli_is_locked_per_user_and_survives_a_change_of_hands() -> None:
    """T14（D5）：锁按「实体牌 × 使用者」记 —— 转手后原主仍禁用、新主人不受影响。"""
    from sgs.effects import check_forbidden
    from sgs.state import MoveReason, Zone, ZoneRef

    engine = _table(hand=())
    engine.inject_chouli()
    state = engine.state
    card_id = _chouli_ids(engine)[0]
    card = state.card(card_id)
    state.player(0).hand.append(card_id)
    engine.lock_chouli(0, card_id)

    assert check_forbidden(state, 0, card) is True, "用过的使用者在锁里"
    assert check_forbidden(state, 1, card) is False, "别人还没锁过这张"

    engine.move_in_frame(
        None,
        (card,),
        to_zone=ZoneRef(Zone.HAND, 1),
        reason=MoveReason.PUT,
        owner=1,
        actor=0,
    )
    assert check_forbidden(state, 0, card) is True, "牌到了别人手里，原主的锁不随牌走"
    assert check_forbidden(state, 1, card) is False, "新主人能正常使用"


def test_t15_a_chouli_leaving_every_hand_zone_clears_its_lock() -> None:
    """T15（D4 / D6）：牌在**任意手牌区与处理区**间移动保留锁，进入其它区立即清空。"""
    from sgs.state import MoveReason, Zone, ZoneRef

    engine = _table(hand=())
    engine.inject_chouli()
    state = engine.state
    card_id = _chouli_ids(engine)[0]
    card = state.card(card_id)
    state.player(0).hand.append(card_id)
    engine.lock_chouli(0, card_id)

    engine.move_in_frame(
        None,
        (card,),
        to_zone=ZoneRef(Zone.PROCESSING),
        reason=MoveReason.USE,
        owner=0,
        actor=0,
    )
    assert state.player(0).chouli_locks == (card_id,), "手牌 ↔ 处理区之间保留锁"

    engine.move_in_frame(
        None,
        (card,),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=0,
    )
    assert state.player(0).chouli_locks == (), "进入其它任一区域 ⇒ 立即清空"

    # 同链马上拿回也不复活：锁已经没了。
    engine.move_in_frame(
        None,
        (card,),
        to_zone=ZoneRef(Zone.HAND, 0),
        reason=MoveReason.PUT,
        owner=0,
        actor=0,
    )
    assert state.player(0).chouli_locks == (), "拿回来不会带回旧锁"


def test_t15b_using_a_same_suit_trick_unlocks_that_suit_only() -> None:
    """T15 的另一半（D5）：**实际使用**同花色锦囊 ⇒ 解除该使用者名下该花色的锁。"""
    engine = _table(hand=())
    engine.inject_chouli()
    state = engine.state
    ids = _chouli_ids(engine)
    for card_id in ids:
        engine.lock_chouli(0, card_id)
    club_locked = [cid for cid in ids if str(state.card(cid).suit) == "club"]
    assert len(club_locked) == 1

    engine.unlock_chouli_suit(0, "club")
    assert state.player(0).chouli_locks == tuple(
        cid for cid in ids if cid != club_locked[0]
    ), "只解♣那一把，其余花色照旧"


def test_t16_chouli_does_not_count_toward_the_hand_limit() -> None:
    """T16（D3 的牌面豁免）：仍属手牌（可弃 / 可被取走），但不计入**手牌上限**。"""
    from sgs.effects import counts_toward_hand

    engine = _table(hand=())
    engine.inject_chouli()
    state = engine.state
    chouli = _chouli_ids(engine)[0]
    other = next(card for card in _CARDS if card.type == "slash")

    assert counts_toward_hand(state, chouli) is False, "【愁醴】不计入手牌数"
    assert counts_toward_hand(state, other.card_id) is True, "别的牌照计"
    state.player(0).hand.append(chouli)
    assert chouli in state.player(0).hand, "仍在手牌区（不是'不在手牌'）"


# --- 每出牌阶段限一次（用户 2026-12-13 窗口报障：原先无次数上限）--------------


def test_t04_shuli_consumes_its_once_per_phase_slot_after_paying_the_cost() -> None:
    """【黍离】"出牌阶段限一次"：付出成本 ⇒ 本阶段不再进候选池。

    手写发动回调不经过 `_activation_handler`，`_USED` 位得由技能自己在**提交点**落——
    漏了就是"没有次数限制"（用户实机报障）。
    """
    from sgs.effects import CandidateScope, ModifierContext
    from sgs.resolution import Frame
    from sgs.state import FrameKind
    from sgs.skills import MO_SHULI
    from sgs.skills.active import _phase_flags
    from sgs.skills.hero_mo_caozhi import _shuli_effect, _shuli_offers

    card = _clubs(1)[0]
    engine = _table(hand=(card,))
    ctx = ModifierContext(
        subject=0, owner=0, skill_id=MO_SHULI, scope=CandidateScope.PLAY
    )
    assert _shuli_offers(engine.state, ctx, ()), "前提：本阶段还没用过 ⇒ 进池"

    frame = Frame(kind=FrameKind.SKILL, data={"source": 0, "skill_id": MO_SHULI})
    _shuli_effect(engine, frame, {"cost": (card,)})

    assert _phase_flags(engine.state, 0, MO_SHULI) & 1, "成本付掉了 ⇒ `_USED` 位已落"
    assert _shuli_offers(engine.state, ctx, ()) == (), "本阶段不再进候选池"


def test_t04b_declining_at_the_cost_step_keeps_the_shuli_slot() -> None:
    """在"选成本牌"那一步取消 ⇒ **不**扣次数（`_USED` 位不落）。"""
    from sgs.effects import CandidateScope, ModifierContext
    from sgs.resolution import Frame
    from sgs.state import FrameKind
    from sgs.skills import MO_SHULI
    from sgs.skills.active import _phase_flags
    from sgs.skills.hero_mo_caozhi import _shuli_effect, _shuli_offers

    card = _clubs(1)[0]
    engine = _table(hand=(card,))
    frame = Frame(kind=FrameKind.SKILL, data={"source": 0, "skill_id": MO_SHULI})
    assert _shuli_effect(engine, frame, {"cost": ()}) is None, "没选成本牌 ⇒ 零动作"

    ctx = ModifierContext(
        subject=0, owner=0, skill_id=MO_SHULI, scope=CandidateScope.PLAY
    )
    assert _phase_flags(engine.state, 0, MO_SHULI) & 1 == 0, "取消不扣次数"
    assert _shuli_offers(engine.state, ctx, ()), "本阶段仍可发动"


def test_t05_weiqing_consumes_its_once_per_phase_slot_after_the_record_is_chosen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """【维清】②"出牌阶段限一次"：选定记录 ⇒ 扣次数；翻面那一问选「否」只结束后段。

    T05 的反面（在**选记录**那一步按放弃）由下一条钉住。
    """
    from sgs.effects import CandidateScope, ModifierContext
    from sgs.resolution import Frame
    from sgs.state import FrameKind, SelectOption
    from sgs.skills import MO_WEIQING
    from sgs.skills.active import _phase_flags
    from sgs.skills.hero_mo_caozhi import _weiqing_effect, _weiqing_offers

    trick = _plain_tricks()[0]
    # 记录指向的**实体牌**必须在某个区域里（这里放弃牌堆）：`_weiqing_entries` 读
    # `locate` 判"该牌此刻在哪个区"，不在任何区域是构造错误。
    engine = _table(deck=tuple(_clubs(2)), discard=(trick,))
    state = engine.state
    state.note_weiqing_record(state.player(1).uid, trick)

    def _ask(frame, actor, timing, *, skill_id, options, **kwargs):
        del frame, actor, timing
        if skill_id == "weiqing:record":
            assert len(options) == 1, "只有一条记录可选"
            return SelectOption(choice=options[0], answers_seq=0)
        # 翻面那一问：选「否」（只结束后段，牌与次数已落）。
        return SelectOption(choice="weiqing:skip", answers_seq=0)

    monkeypatch.setattr(engine, "ask_option", _ask)
    frame = Frame(kind=FrameKind.SKILL, data={"source": 0, "skill_id": MO_WEIQING})
    _weiqing_effect(engine, frame, None)

    assert state.player(0).hand == [trick], "记录指向的原牌被拿到自己手里"
    assert _phase_flags(state, 0, MO_WEIQING) & 1, "选定记录 ⇒ `_USED` 位已落"
    ctx = ModifierContext(
        subject=0, owner=0, skill_id=MO_WEIQING, scope=CandidateScope.PLAY
    )
    assert _weiqing_offers(state, ctx, ()) == (), "本阶段不再进候选池"
    assert state.player(0).club_use_exempt is False, "选了「否」⇒ 不翻面、没有♣豁免"


def test_t05b_declining_at_the_record_step_keeps_the_weiqing_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """在"选记录"那一步按放弃 ⇒ 零动作、**不**扣次数（下一次仍能发动）。"""
    from sgs.effects import CandidateScope, ModifierContext
    from sgs.resolution import Frame
    from sgs.state import FrameKind, Pass
    from sgs.skills import MO_WEIQING
    from sgs.skills.active import _phase_flags
    from sgs.skills.hero_mo_caozhi import _weiqing_effect, _weiqing_offers

    trick = _plain_tricks()[0]
    # 记录指向的**实体牌**必须在某个区域里（这里放弃牌堆）：`_weiqing_entries` 读
    # `locate` 判"该牌此刻在哪个区"，不在任何区域是构造错误。
    engine = _table(deck=tuple(_clubs(2)), discard=(trick,))
    state = engine.state
    state.note_weiqing_record(state.player(1).uid, trick)

    monkeypatch.setattr(engine, "ask_option", lambda *a, **k: Pass(answers_seq=0))
    frame = Frame(
        kind=FrameKind.SKILL, data={"source": 0, "skill_id": MO_WEIQING}
    )
    assert _weiqing_effect(engine, frame, None) is None
    assert state.player(0).hand == [], "放弃 ⇒ 一张都不拿"
    assert _phase_flags(state, 0, MO_WEIQING) & 1 == 0, "放弃不扣次数"
    ctx = ModifierContext(
        subject=0, owner=0, skill_id=MO_WEIQING, scope=CandidateScope.PLAY
    )
    assert _weiqing_offers(state, ctx, ()) != (), "本阶段仍可发动"


# --- 2026-12-13 窗口报障：翻面 / 演出 / 入境语音 ------------------------------


def test_t05c_the_flip_answer_survives_the_suspension_and_grants_the_exemption() -> None:
    """窗口报障②：【维清】② 选「是」翻面后，♣ 豁免与「维清：♣无限」徽标必须真的出现。

    根因是**帧私有游标落早了**：旧写法在 `ask_option` 之前就写 `weiqing_flip_asked = True`，
    而挂起续跑会把效果体**原地重入** ⇒ 重入时看到"问过了"直接跳过整段，答案被吞掉
    （翻面、豁免、公告一样都没发生）。这条用例走**真询问链**（含一次真挂起），
    所以早落位的写法会红。
    """
    from sgs.state import EndPhase, Pass, SelectOption
    from support import PassPlayer, run_until

    engine = _engine(HEROES_WITH)
    state = engine.state
    trick = next(
        card.card_id
        for card in state.cards
        if card.name == "无中生有"
    )
    state.discard.append(trick)
    state.note_weiqing_record(state.player(1).uid, trick)

    class _Driver:
        def respond(self, query):
            if query.kind == "PLAY_PHASE":
                for action in query.legal_actions:
                    if getattr(action, "skill_id", "") == "hero.mo_caozhi.weiqing":
                        return action
                for action in query.legal_actions:
                    if isinstance(action, EndPhase):
                        return action
            if query.kind == "SELECT_OPTION":
                sid = getattr(query, "skill_id", "")
                if sid == "weiqing:record":
                    return SelectOption(choice=query.options[0], answers_seq=query.seq)
                if sid == "weiqing:flip":
                    return SelectOption(choice="weiqing:flip", answers_seq=query.seq)
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
            return query.legal_actions[0]

    run_until(
        engine,
        [_Driver(), PassPlayer()],
        lambda eng: bool(eng.state.player(0).club_use_exempt),
    )

    player = state.player(0)
    assert player.flipped is True, "选「是」要真的翻面"
    assert player.club_use_exempt is True, "翻面后获得本回合♣豁免"
    tags = _seat_tags(engine, 0)
    assert tags.get("weiqing_club", {}).get("label") == "维清：♣无限", (
        f"武将块上要有那个组件：{sorted(tags)}"
    )


def test_t02c_weiqing_does_not_announce_on_every_resolution() -> None:
    """窗口报障③：【维清】① 只在**真的摸到牌**时演出，不是每张牌结算都演一次。

    旧写法把 `announce=True` 挂在钩子声明上 ⇒ 派发环每派发一次就公告一次（"某张牌结算完成"
    几乎每一步都会发生）。现在公告由 handler 在摸到牌那一刻自己发。
    """
    from sgs.resolution import Frame
    from sgs.state import FrameKind
    from sgs.timing import Timing

    first, second = _plain_tricks()[:2]
    engine = _table(deck=tuple(_clubs(3)))

    # 第一个普通锦囊：登记 + 摸一张 ⇒ 恰好一条维清公告（摸到♣另记一条式微，不混算）
    frame = Frame(kind=FrameKind.USE, data={"source": 0, "card": _CARDS[first]})
    engine.note_use_completed(frame)
    _fire(engine, Timing.RESOLVE_AFTER_END, frame)
    weiqing = [i for i in engine.skill_activations if i.skill_id == "hero.mo_caozhi.weiqing"]
    assert len(weiqing) == 1, f"第一个普通锦囊结算完成 ⇒ 恰好一条维清演出：{weiqing}"

    # 第二个普通锦囊（同一个人，不登记）：结算完成也**不**公告、不摸牌
    engine.skill_activations  # noqa: B018  （读一下不影响）
    before = len(engine.skill_activations)
    again = Frame(kind=FrameKind.USE, data={"source": 0, "card": _CARDS[second]})
    engine.note_use_completed(again)
    _fire(engine, Timing.RESOLVE_AFTER_END, again)
    assert len(engine.skill_activations) == before, "第二次结算不许再演一次维清"


def test_t07b_shiwei_announces_every_real_increase_and_the_entry_line_is_realm_flavoured() -> None:
    """窗口报障④⑤⑥：式微**真涨**就演；涨到 7 用**境内**分组，并另播一句「幽思境」（不出墨字）。"""
    from sgs.state import MoveReason, Zone, ZoneRef

    engine = _table(deck=tuple(_clubs(8)))
    state = engine.state

    def _gain(index: int) -> None:
        engine.move_in_frame(
            None,
            (state.card(_clubs(8)[index]),),
            to_zone=ZoneRef(Zone.HAND, 0),
            reason=MoveReason.DRAW,
            owner=0,
            actor=0,
        )

    _gain(0)
    events = [(item.skill_id, item.ink, item.variant) for item in engine.skill_activations]
    assert events == [("hero.mo_caozhi.shiwei", True, None)], (
        f"第一次真涨要有一次式微演出（入境前分组）：{events}"
    )

    for index in range(1, 6):
        _gain(index)
    assert _shiwei_progress(state, 0) == 6
    assert not _in_yousijing(engine, 0)
    count_before = len(engine.skill_activations)
    assert [item.skill_id for item in engine.skill_activations[1:count_before]] == [
        "hero.mo_caozhi.shiwei"
    ] * 5, "每次真涨各一条演出"

    # 第七张：入境 ⇒ 式微（境内分组）+ 幽思境（只出声，不出墨字）
    _gain(6)
    assert _in_yousijing(engine, 0), "第七张♣ ⇒ 进引擎魔境槽"
    tail = [
        (item.skill_id, item.ink, item.variant)
        for item in engine.skill_activations[count_before:]
    ]
    assert tail == [
        ("hero.mo_caozhi.shiwei", True, "境内"),
        ("hero.mo_caozhi.yousijing", False, None),
    ], f"入境那一刻的两条演出：{tail}"


def test_t06b_the_realm_voice_id_maps_to_the_chinese_category() -> None:
    """窗口报障⑥：那句「幽思境」的语音类别由接入层解析成中文名，前端才查得到 `voice/幽思境/`。"""
    from sgs_web.projection import (
        _skill_display_name,
        _skill_hero_name,
        skill_events_after,
    )

    engine = _table(deck=tuple(_clubs(1)))
    state = engine.state
    assert _skill_display_name(state, "hero.mo_caozhi.yousijing") == "幽思境"
    assert _skill_hero_name(state, "hero.mo_caozhi.yousijing") == "魔曹植"

    engine.note_skill_activation(
        seat=0, skill_id="hero.mo_caozhi.yousijing", ink=False
    )
    events = skill_events_after(
        engine.records,
        after=-1,
        state=state,
        activations=engine.skill_activations,
    )
    assert events and events[-1]["name"] == "幽思境"
    assert events[-1]["hero"] == "魔曹植"
    assert events[-1]["ink"] is False, "只出声、不出墨字（`ink: false` 是唯一开关）"


# --- 2026-12-13 第三批：愁醴专属语音 / 酒的声音 / 幽思境回合末语音 ------------------


def test_chouli_used_by_mo_caozhi_takes_the_exclusive_voice_and_mutes_the_card_voice() -> None:
    """用户口径：魔曹植用【愁醴】播他的专属台词（纯语音），**不播**通用卡牌语音。"""
    from sgs_web.projection import card_events_after

    engine = _table(hand=())
    engine.inject_chouli()
    state = engine.state
    card_id = _chouli_ids(engine)[0]
    state.player(0).hand.append(card_id)

    engine.start_use(state.card(card_id), source=0, targets=(0,))

    tail = [(item.skill_id, item.ink) for item in engine.skill_activations]
    assert ("hero.mo_caozhi.chouli", False) in tail, f"要播专属台词且不出墨字：{tail}"
    assert engine.card_events and engine.card_events[-1].voice is False, (
        "这一条卡牌事件必须被标成『不播通用语音』（否则会叠一层酒的声音）"
    )
    served = card_events_after(
        engine.records, after=-1, state=state, events=engine.card_events
    )
    assert all(event["card_type"] != "chouli" for event in served), (
        f"专属台词接管的那一条不许再下发通用卡牌语音：{served}"
    )
    from sgs_web.projection import _skill_display_name, _skill_hero_name

    assert _skill_display_name(state, "hero.mo_caozhi.chouli") == "愁醴", (
        "纯语音通道 id 要映射成中文名，前端才查得到 voice/愁醴/"
    )
    assert _skill_hero_name(state, "hero.mo_caozhi.chouli") == "魔曹植"


def test_chouli_used_by_someone_else_keeps_the_card_voice() -> None:
    """别的角色用【愁醴】⇒ 照常播通用卡牌语音（前端把它映射成【酒】的声音）。"""
    from sgs_web.projection import card_events_after

    engine = _table(hand=())
    engine.inject_chouli()
    state = engine.state
    card_id = _chouli_ids(engine)[0]
    state.player(1).hand.append(card_id)

    engine.start_use(state.card(card_id), source=1, targets=(1,))

    assert [item.skill_id for item in engine.skill_activations] == [], (
        "不是魔曹植 ⇒ 不播他的专属台词"
    )
    assert engine.card_events[-1].voice is True
    served = card_events_after(
        engine.records, after=-1, state=state, events=engine.card_events
    )
    assert served and served[-1]["card_type"] == "chouli", (
        f"通用卡牌语音那一档要照发（前端查表 → 酒的声音）：{served}"
    )


def test_the_realm_turn_end_plays_a_realm_line_when_it_really_takes_cards() -> None:
    """用户口径：幽思境回合末**真的捞回牌**时播一句随机台词（纯语音）；空批不响。"""
    plain = _plain_tricks()[0]

    engine = _realm_engine(discard=(plain,), causes={plain: "other"})
    _fire_realm_turn_end(engine)
    assert engine.state.player(0).hand == [plain]
    tail = [(item.skill_id, item.ink) for item in engine.skill_activations]
    assert tail == [("hero.mo_caozhi.yousijing", False)], (
        f"回合末收益真要播一句幽思境（不出墨字）：{tail}"
    )

    empty = _realm_engine(discard=(), causes={})
    _fire_realm_turn_end(empty)
    assert empty.skill_activations == (), "空批静默（没有可捞的牌就不出声）"

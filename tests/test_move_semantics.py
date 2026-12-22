"""「获得牌」/「失去牌」的唯一定义（M6 票 24；用户裁定 Q1–Q5）。

两个词以前各住在一位技能的条件里（清俭一处、连营 / 枭姬 / 白银狮子三处），判据各写各的。
本文件把它们收成 :func:`~sgs.skills.move_after.gains_card` /
:func:`~sgs.skills.move_after.loses_card` 两个函数，并用**一张效果登记表**钉住分类：

=========================  ========  ========  ======================================
效果                        获得?     失去?     依据
=========================  ========  ========  ======================================
摸牌（牌堆 → 手牌）           ✓         —       用户裁定 Q1：摸牌**算**获得
重铸的摸一张                  ✓         ✓        Q1（摸）+ 重铸本身是失去
五谷丰登（处理区 → 手牌）      ✓         —        处理区 → 手牌是获得
顺手牵羊 / 反馈               ✓         ✓        获得方进手牌；失去方离开手牌 / 装备区
交给别人（我手牌 → 他手牌）    —         ✓        **Q2：交给别人算失去手牌**
置入装备区（手牌 → 装备区）   —         —        2026-12-08 专有规则：仍在本人的装备区里
使用装备牌（手牌 → 处理区）    —         —        操作末态在自己的装备区（票 04：删 use_card 特判）
使用 / 打出非装备牌（→ 弃牌堆） —         ✓        真正的落点在弃牌堆 / 判定区（【明哲】的**弃置**支读这一档）
使用红色装备牌（→ 自己装备区）  —         —        末态在自己区里；【明哲】的**使用**支按"离开手牌"另判（2026-12-16）
谦逊扣牌（手牌 → 武将牌上）    —         ✓        离开手牌区
武将牌上 → 手牌              ✓         —        进手牌区
武将牌上 → 弃牌堆             —         —        Q5：不算失去
判定牌（处理区 → 弃牌堆）     —         —        Q4：不算失去
判定区（我判定区 → 弃牌堆）   —         —        Q4：不算失去
=========================  ========  ========  ======================================

判据只有两句：**获得 = 进我的手牌区**（来源不限，牌堆也算 —— Q1）；
**失去 = 这条操作结束后，牌不在我的手牌区或装备区**（2026-12-08 专有规则 + 票 04 的
**操作末态**：上装备 / 装备回手 / 区内重排都不算；使用装备牌的处理区只是途经点，操作末态
仍在自己装备区；交给别人、弃置、重铸照算 —— Q2；判定区 / 武将牌上的牌不算 —— Q4 / Q5）。
登记表是这两句的**逐效果样本**，不是第三份实现。
"""

from __future__ import annotations

import pytest

from sgs.data import Category, Identity, RuleConfig, card_category, load_content_pack
from sgs.effects import EffectContext, behavior_for, move_card
from sgs.engine import Engine, instantiate_cards
from sgs.resolution import Frame
from sgs.skills import hero_card_zone_key
from sgs.skills.move_after import (
    MoveEvent,
    MoveOperation,
    MoveStep,
    gains_card,
    hand_loss,
    hand_loss_cards,
    loses_card,
    lost_cards,
)
from sgs.state import CardRef, FrameKind, HeroCardZone, MoveReason, SlotKind, Zone, ZoneRef
from support import PassPlayer, SeatSpec, build_state, declare_death, deck_excluding, run_queries

ME = 0
OTHER = 1

PACK = load_content_pack(deck_profile="standard_108")
_CARDS = instantiate_cards(PACK)


def _plain_tricks(count: int = 1) -> list[int]:
    """standard_108 数据表里前 ``count`` 张**普通**锦囊的 ``card_id``。"""
    found: list[int] = []
    for card in _CARDS:
        if card_category(PACK.pack_id, card.type) is not Category.TRICK:
            continue
        if behavior_for(card).is_delayed:
            continue
        found.append(card.card_id)
        if len(found) == count:
            return found
    raise AssertionError(f"standard_108 里不足 {count} 张普通锦囊")

Move = tuple[tuple[Zone, int | None], tuple[Zone, int | None]]


def _move(from_zone: tuple[Zone, int | None], to_zone: tuple[Zone, int | None]) -> MoveEvent:
    """造一次（单步操作的）移动载荷；两个判据只读区域与座位，不读牌面。

    票 04 起判据读**每张牌**的操作末态，故这里仍带一张占位实体牌（``cards`` 不能为空）：
    区域与座位仍然是唯一的输入。
    """
    return MoveEvent(
        cards=(CardRef(card_id=999, type="slash", name="占位"),),
        from_zone=ZoneRef(from_zone[0], from_zone[1]),
        to_zone=ZoneRef(to_zone[0], to_zone[1]),
        reason=MoveReason.LOSE,
        owner=ME,
        after_holder=to_zone[1],
        actor=ME,
    )


#: 说明 → (来源区, 去向区, 对 ME 算获得?, 对 ME 算失去?)
CASES: dict[str, tuple[Move, bool, bool]] = {
    # Q1（票 25 落地）：摸牌 / 无中生有 / 重铸的摸一张都算**获得**（来源不限）。
    "摸牌阶段摸牌": ((Zone.DECK, None), (Zone.HAND, ME), True, False),
    "无中生有 / 重铸的摸一张": ((Zone.DECK, None), (Zone.HAND, ME), True, False),
    "五谷丰登（处理区拿牌）": ((Zone.PROCESSING, None), (Zone.HAND, ME), True, False),
    "顺手牵羊（拿走别人的手牌）": ((Zone.HAND, OTHER), (Zone.HAND, ME), True, False),
    "别人顺手牵羊拿走我的牌": ((Zone.HAND, ME), (Zone.HAND, OTHER), False, True),
    "交给别人（仁德 / 清俭给牌）": ((Zone.HAND, ME), (Zone.HAND, OTHER), False, True),
    "手牌 → 处理区（拼点扣置一类，不是使用）": (
        (Zone.HAND, ME), (Zone.PROCESSING, None), False, True,
    ),
    "弃牌阶段弃牌": ((Zone.HAND, ME), (Zone.DISCARD, None), False, True),
    "过河拆桥（弃置我的手牌）": ((Zone.HAND, ME), (Zone.DISCARD, None), False, True),
    "重铸（铁索连环）": ((Zone.HAND, ME), (Zone.DISCARD, None), False, True),
    # 2026-12-08 专有规则：上装备**不算**失去（去向仍在本人的手牌 / 装备区里）。
    "装备一张手牌（手牌 → 装备区）": ((Zone.HAND, ME), (Zone.EQUIP, ME), False, False),
    "从装备区收回手牌（装备区 → 手牌）": ((Zone.EQUIP, ME), (Zone.HAND, ME), True, False),
    "顶替装备（旧装备进弃牌堆）": ((Zone.EQUIP, ME), (Zone.DISCARD, None), False, True),
    "装备被顺手牵羊拿走": ((Zone.EQUIP, ME), (Zone.HAND, OTHER), False, True),
    "谦逊扣牌（手牌 → 武将牌上）": ((Zone.HAND, ME), (Zone.HERO, ME), False, True),
    "从武将牌上取回手牌": ((Zone.HERO, ME), (Zone.HAND, ME), True, False),
    "武将牌上的牌进弃牌堆": ((Zone.HERO, ME), (Zone.DISCARD, None), False, False),
    "判定牌进弃牌堆": ((Zone.PROCESSING, None), (Zone.DISCARD, None), False, False),
    "判定区（乐）结算后进弃牌堆": ((Zone.JUDGE, ME), (Zone.DISCARD, None), False, False),
    "判定区被顺手牵羊拿走": ((Zone.JUDGE, ME), (Zone.HAND, OTHER), False, False),
    "天妒获得判定牌": ((Zone.PROCESSING, None), (Zone.HAND, ME), True, False),
    "结姻置入装备（我的手牌 → 他装备区，对给出方）": (
        (Zone.HAND, ME), (Zone.EQUIP, OTHER), False, True,
    ),
}


@pytest.mark.parametrize("name", list(CASES))
def test_the_effect_registry_classifies_gain_and_loss_as_ruled(name: str) -> None:
    """登记表逐行核：每个效果对 ME 的 (获得, 失去) 与两个判据一致。"""
    from_zone, to_zone, expected_gain, expected_loss = CASES[name]
    event = _move(from_zone, to_zone)
    assert gains_card(event, ME) is expected_gain, f"{name}：获得 判错了"
    assert loses_card(event, ME) is expected_loss, f"{name}：失去 判错了"


def test_gain_is_any_move_into_my_hand_regardless_of_the_source() -> None:
    """Q1 + Q3 的边界：进我手牌就算获得（**来源不限，牌堆也是**）；进装备区不算。"""
    sources: tuple[tuple[Zone, int | None], ...] = (
        (Zone.DECK, None),
        (Zone.DISCARD, None),
        (Zone.PROCESSING, None),
        (Zone.HAND, OTHER),
        (Zone.EQUIP, OTHER),
        (Zone.JUDGE, OTHER),
        (Zone.HERO, OTHER),
    )
    for source in sources:
        assert gains_card(_move(source, (Zone.HAND, ME)), ME), source
        assert not gains_card(_move(source, (Zone.HAND, OTHER)), ME), source
        assert not gains_card(_move(source, (Zone.EQUIP, ME)), ME), (
            f"{source} → 我的装备区：Q3 明确「获得」只指进手牌"
        )
    assert gains_card(_move((Zone.DECK, None), (Zone.HAND, ME)), ME), (
        "牌堆 → 手牌也是获得：用户裁定 Q1（票 25 打开）"
    )


def test_loss_is_a_move_out_of_my_hand_and_equipment_together() -> None:
    """2026-12-08 专有规则：去向在**别人 / 公共区**才叫失去（上装备 / 装备回手不算）。

    去向集合里**没有**「自己的手牌 / 自己的装备区」——那两格是**不算失去**的一侧，见
    :func:`test_staying_inside_my_own_hand_and_equipment_is_not_a_loss`。
    """
    targets: tuple[tuple[Zone, int | None], ...] = (
        (Zone.DISCARD, None),
        (Zone.PROCESSING, None),
        (Zone.HAND, OTHER),
        (Zone.EQUIP, OTHER),
        (Zone.HERO, ME),
        (Zone.JUDGE, OTHER),
        (Zone.DECK, None),
    )
    for target in targets:
        assert loses_card(_move((Zone.HAND, ME), target), ME), target
        assert loses_card(_move((Zone.EQUIP, ME), target), ME), target
        assert not loses_card(_move((Zone.HAND, OTHER), target), ME), (
            f"别人的手牌 → {target} 是我以外的人失去，不算我的"
        )


def test_staying_inside_my_own_hand_and_equipment_is_not_a_loss() -> None:
    """2026-12-08 用户裁定（专有规则，账本 = `开发文档/06` §5.53）：

    **失去牌 ≠ 离开手牌 ∪ 离开装备区**，而是牌移动到「其手牌区和装备区」**以外**的区域。
    故「手牌 → 自己的装备区（上装备）」「装备区 → 自己的手牌」「区内重排」都不算失去。
    """
    for source in ((Zone.HAND, ME), (Zone.EQUIP, ME)):
        for target in ((Zone.HAND, ME), (Zone.EQUIP, ME)):
            assert not loses_card(_move(source, target), ME), (
                f"{source} → {target} 仍在本人的手牌 / 装备区里 ⇒ 不算失去"
            )
    # 界【连营】/ 【伤逝】/ 【润微】的旧口径「上装备算失去」由此被取代。
    assert not loses_card(_move((Zone.HAND, ME), (Zone.EQUIP, ME)), ME)


def _operation(
    *moves: tuple[CardRef, tuple[Zone, int | None], tuple[Zone, int | None], MoveReason],
    used: CardRef | None = None,
) -> MoveEvent:
    """造一次带**操作载荷**的 ``MOVE_AFTER`` 派发（2026-12-19 起判据读**路径**）。

    每条 ``(牌, 来源区, 去向区, 原因)`` 是操作里的一条 :class:`MoveStep`；``MoveEvent`` 的
    七个兼容字段只是**首条**移动（引擎恒这样填）。``used`` = 这次操作**用出去的那张牌**
    （只有使用链带；「使用装备牌不算失去」要认"就是它被当装备用出去"，不是"它本身是装备牌"）。
    """
    steps = tuple(
        MoveStep(
            cards=(card,),
            from_zone=ZoneRef(*from_zone),
            to_zone=ZoneRef(*to_zone),
            reason=reason,
            owner=ME,
            actor=ME,
        )
        for card, from_zone, to_zone, reason in moves
    )
    first = steps[0]
    return MoveEvent(
        cards=first.cards,
        from_zone=first.from_zone,
        to_zone=first.to_zone,
        reason=first.reason,
        owner=first.owner,
        after_holder=first.to_zone.seat,
        actor=ME,
        operation=MoveOperation(
            cause=None,
            actor=ME,
            moves=steps,
            used_card_id=None if used is None else used.card_id,
        ),
    )


def test_using_an_equipment_card_is_not_a_loss() -> None:
    """**使用装备牌不算失去**（2026-12-19 起判据 = **路径 + 落点声明**）。

    使用装备牌的真实链是「手牌 → 处理区 → 使用者的装备区」：牌**离手那一刻**就该判"算不算
    失去"（失去牌后的派发也在那一刻，见 `use_choose_target`），故判据读
    ``MoveOperation.used_card_id`` + ``CardBehavior.final_zone``：**就是这张牌被当装备用
    出去** ⇒ 不算失去。只按第一跳的去向判、又不认"被使用的那张牌"，每一次上装备都会被算成
    失去——润微的 X 因此被提前凑满（实机报障：3 件装备 + 1 次顶替 + 1 次重铸 = 5 ≥ X = 4）。
    """
    armor = CardRef(card_id=201, type="eight_diagrams", name="八卦阵", slot=SlotKind.ARMOR)
    used = _operation(
        (armor, (Zone.HAND, ME), (Zone.PROCESSING, None), MoveReason.USE),
        (armor, (Zone.PROCESSING, None), (Zone.EQUIP, ME), MoveReason.PUT),
        used=armor,
    )
    assert not loses_card(used, ME), "使用装备牌：操作末态在自己的装备区 ⇒ 不算失去"
    assert lost_cards(used, ME) == ()
    # 单看"处理区 → 装备区"那一步同样不算：来源不是手牌 / 装备区。
    put = _move((Zone.PROCESSING, None), (Zone.EQUIP, ME))
    assert not loses_card(put, ME)


def test_using_a_non_equipment_card_is_still_a_loss() -> None:
    """使用 / 打出**非装备牌**照算失去（【明哲】牌面「因使用、打出或弃置而失去」）。

    杀 / 闪 / 锦囊真正的落点是弃牌堆（延时锦囊是判定区），都在本人的手牌 / 装备区之外。
    """
    slash = CardRef(card_id=202, type="slash", name="杀")
    used = _operation(
        (slash, (Zone.HAND, ME), (Zone.PROCESSING, None), MoveReason.USE),
        (slash, (Zone.PROCESSING, None), (Zone.DISCARD, None), MoveReason.USE),
    )
    assert loses_card(used, ME), "使用【杀】的操作末态在弃牌堆"
    assert lost_cards(used, ME) == (slash,)
    # 转化使用：来源实体牌（红装备）才是搬动的牌，操作末态同样在弃牌堆 ⇒ 照算。
    red_armor = CardRef(card_id=203, type="eight_diagrams", name="八卦阵", slot=SlotKind.ARMOR)
    virtual_use = _operation(
        (red_armor, (Zone.HAND, ME), (Zone.PROCESSING, None), MoveReason.USE),
        (red_armor, (Zone.PROCESSING, None), (Zone.DISCARD, None), MoveReason.USE),
    )
    assert loses_card(virtual_use, ME), (
        "【武圣】把红装备当【杀】：操作末态在弃牌堆，照算失去"
    )


def test_replacing_an_equipment_loses_the_old_card_in_the_same_operation() -> None:
    """**顶替** = 一个操作里的三条移动：末态判据下，旧装备**算失去**、新装备不算。

    操作构成（票 04 的 (c)）：手牌 → 处理区（新装备）、旧装备 → 弃牌堆（``LOSE``）、
    处理区 → 装备区（新装备）。同一张新装备出现在两条移动里，末态取**含它的最后一步**：
    装备区 ⇒ 不算；旧装备只出现一次、末态弃牌堆 ⇒ 算。
    """
    old, new = (
        CardRef(card_id=301, type="chitu", name="赤兔", slot=SlotKind.HORSE_OFFENSE),
        CardRef(card_id=302, type="dawan", name="大宛", slot=SlotKind.HORSE_OFFENSE),
    )
    event = _operation(
        (new, (Zone.HAND, ME), (Zone.PROCESSING, None), MoveReason.USE),
        (old, (Zone.EQUIP, ME), (Zone.DISCARD, None), MoveReason.LOSE),
        (new, (Zone.PROCESSING, None), (Zone.EQUIP, ME), MoveReason.PUT),
        used=new,
    )
    assert lost_cards(event, ME) == (old,), "顶替的旧装备算失去；新装备的末态在装备区"
    assert loses_card(event, ME)


def test_a_cross_zone_operation_loses_two_cards_in_one_operation() -> None:
    """跨区（手牌 + 装备区）一次弃置 ⇒ **一条操作里的 2 张失去**（spec §4 验收 5）。

    这不是"两次各失去 1 张"：一条操作 = 一次派发 ⇒ 【弘援】② 的"一次性失去 ≥2 张"成立。
    """
    hand_card, equip_card = (
        CardRef(card_id=401, type="peach", name="桃"),
        CardRef(card_id=402, type="eight_diagrams", name="八卦阵", slot=SlotKind.ARMOR),
    )
    event = _operation(
        (hand_card, (Zone.HAND, ME), (Zone.DISCARD, None), MoveReason.DISCARD),
        (equip_card, (Zone.EQUIP, ME), (Zone.DISCARD, None), MoveReason.DISCARD),
    )
    assert lost_cards(event, ME) == (hand_card, equip_card)
    assert len(lost_cards(event, ME)) == 2, "一条操作里的 2 张失去"


def test_only_hand_and_equipment_lose_cards() -> None:
    """Q4 / Q5：**判定区、武将牌上、处理区的牌离开不算失去**（判定牌进弃牌堆也不算）。"""
    sources: tuple[tuple[Zone, int | None], ...] = (
        (Zone.JUDGE, ME),
        (Zone.HERO, ME),
        (Zone.PROCESSING, None),
        (Zone.DECK, None),
        (Zone.DISCARD, None),
    )
    for source in sources:
        for target in ((Zone.DISCARD, None), (Zone.HAND, OTHER), (Zone.HAND, ME)):
            assert not loses_card(_move(source, target), ME), (source, target)


# ---------------------------------------------------------------------------
# 「失去最后一张手牌」另一个读法：hand-loss（票 11）
# ---------------------------------------------------------------------------


def test_hand_loss_is_a_card_leaving_the_hand_zone_even_when_it_lands_in_my_equipment() -> None:
    """**hand-loss = 牌离开手牌区**；它比 `loses_card` 宽，二者不能互相顶替（票 11）。

    使用装备牌的真实链「手牌 → 处理区 → 自己的装备区」：`loses_card` 按 2026-12-08 的
    既有专有规则答"不算失去"（润微 / 明哲 / 屯田 / 弘援 的裁定保持），但牌**确实离开了
    手牌区** ⇒ `hand_loss` 答"算"（凶变② / 连营 / 空城公告一类读这一格）。
    """
    armor = CardRef(card_id=211, type="eight_diagrams", name="八卦阵", slot=SlotKind.ARMOR)
    used = _operation(
        (armor, (Zone.HAND, ME), (Zone.PROCESSING, None), MoveReason.USE),
        (armor, (Zone.PROCESSING, None), (Zone.EQUIP, ME), MoveReason.PUT),
        used=armor,
    )
    assert not loses_card(used, ME), "既有裁定：使用装备牌不算失去牌"
    assert loses_card(used, ME) is False
    assert hand_loss(used, ME), "牌离开过手牌区 ⇒ hand-loss"
    assert hand_loss_cards(used, ME) == (armor,)


def test_hand_loss_of_a_replacement_is_the_new_card_not_the_old_equipment() -> None:
    """顶替：`loses_card` 数**旧装备**、`hand_loss` 数**新装备**（从手牌离开的那张）。

    两条读法按**来源区**分工：新装备的来源是手牌 ⇒ hand-loss；旧装备的来源是装备区 ⇒
    只进 `loses_card`。一次操作里两张牌不会互相吞掉（票 11 的「使用最后一张装备牌含顶替」）。
    """
    old, new = (
        CardRef(card_id=311, type="chitu", name="赤兔", slot=SlotKind.HORSE_OFFENSE),
        CardRef(card_id=312, type="dawan", name="大宛", slot=SlotKind.HORSE_OFFENSE),
    )
    event = _operation(
        (new, (Zone.HAND, ME), (Zone.PROCESSING, None), MoveReason.USE),
        (old, (Zone.EQUIP, ME), (Zone.DISCARD, None), MoveReason.LOSE),
        (new, (Zone.PROCESSING, None), (Zone.EQUIP, ME), MoveReason.PUT),
        used=new,
    )
    assert lost_cards(event, ME) == (old,), "既有裁定：只有被顶掉的旧装备算失去"
    assert hand_loss_cards(event, ME) == (new,), "从手牌离开的是新装备"
    assert hand_loss(event, ME)


def test_hand_loss_reads_every_reason_a_card_leaves_the_hand() -> None:
    """hand-loss **不按移动原因过滤**：用 / 弃 / 给 / 被拿走 / 重铸 / 上装备都算。"""
    card = CardRef(card_id=411, type="slash", name="杀")
    events: dict[str, MoveEvent] = {
        "使用非装备牌": _operation(
            (card, (Zone.HAND, ME), (Zone.PROCESSING, None), MoveReason.USE),
            (card, (Zone.PROCESSING, None), (Zone.DISCARD, None), MoveReason.USE),
        ),
        "重铸": _operation((card, (Zone.HAND, ME), (Zone.DISCARD, None), MoveReason.REFORGE)),
        "弃置": _operation((card, (Zone.HAND, ME), (Zone.DISCARD, None), MoveReason.DISCARD)),
        "交给别人": _operation((card, (Zone.HAND, ME), (Zone.HAND, OTHER), MoveReason.PUT)),
        "被顺手牵羊拿走": _operation((card, (Zone.HAND, ME), (Zone.HAND, OTHER), MoveReason.LOSE)),
        "直接置入自己的装备区": _operation(
            (card, (Zone.HAND, ME), (Zone.EQUIP, ME), MoveReason.PUT)
        ),
        "谦逊扣牌": _operation((card, (Zone.HAND, ME), (Zone.HERO, ME), MoveReason.LOSE)),
    }
    for name, event in events.items():
        assert hand_loss(event, ME), f"{name}：牌离开了手牌区 ⇒ hand-loss"
        assert hand_loss_cards(event, ME) == (card,), name


def test_hand_loss_ignores_reordering_a_card_inside_the_hand_and_foreign_cards() -> None:
    """手牌区内重排不算 hand-loss；不是从**我的手牌区**离开的也不算。"""
    card = CardRef(card_id=412, type="peach", name="桃")
    assert not hand_loss(_move((Zone.HAND, ME), (Zone.HAND, ME)), ME), "手牌区内重排不算"
    assert hand_loss(_move((Zone.HAND, ME), (Zone.DISCARD, None)), ME), (
        "直接构造的单步载荷（无 operation）也读同一判据"
    )
    for source in (
        (Zone.EQUIP, ME),
        (Zone.JUDGE, ME),
        (Zone.HERO, ME),
        (Zone.PROCESSING, None),
        (Zone.HAND, OTHER),
    ):
        for target in ((Zone.DISCARD, None), (Zone.HAND, OTHER), (Zone.EQUIP, OTHER)):
            assert not hand_loss(_move(source, target), ME), (source, target)
    # 一张手牌**同一次操作里又回到自己手牌**：它离开过手牌区，hand-loss 仍成立；是否
    # "最后一张手牌"由调用方叠 `hand_count_after` 判，两个判据不混。
    back = _operation(
        (card, (Zone.HAND, ME), (Zone.PROCESSING, None), MoveReason.USE),
        (card, (Zone.PROCESSING, None), (Zone.HAND, ME), MoveReason.PUT),
    )
    assert hand_loss_cards(back, ME) == (card,)


def test_a_counting_skill_still_passes_the_trigger_gate() -> None:
    """``MoveAfterSkill`` 的**闸门只许有一道**（2026-12-16 收口；SP诸葛瑾【明哲】的报障）。

    旧实现：声明了 ``trigger_count`` 就**不读** ``trigger`` —— 逐张计数里漏复述一条条件
    （这里是「回合外」）就会静默放行。现在 ``trigger`` 是唯一闸门，``trigger_count`` 只定
    次数；本用例用一条合成声明把两种情形都钉住（``trigger`` 假 ⇒ 次数再多也是 0）。
    """
    from sgs.skills.move_after import MoveAfterSkill

    def _skill(trigger: bool, count: int | None) -> MoveAfterSkill:
        return MoveAfterSkill(
            hero_id="probe",
            short_id="gate",
            draws=1,
            trigger=lambda state, move, owner: trigger,
            trigger_count=(
                None if count is None else (lambda state, move, owner: count)
            ),
        )

    closed = _skill(trigger=False, count=3)
    assert closed.activation_count(object(), object(), 0) == 0, "闸门关着 ⇒ 计数再多也不发动"
    assert closed.fires(object(), object(), 0) is False

    opened = _skill(trigger=True, count=3)
    assert opened.activation_count(object(), object(), 0) == 3, "闸门开着 ⇒ 计数就是次数"
    assert _skill(trigger=True, count=None).activation_count(object(), object(), 0) == 1
    assert _skill(trigger=False, count=None).activation_count(object(), object(), 0) == 0
    assert closed.activation_count(object(), object(), None) == 0, "没有持有者 ⇒ 0"


# ---------------------------------------------------------------------------
# 「进入弃牌堆的原因」：搬牌原语的逐牌事实（mo-caozhi 票 01 / FW05）
# ---------------------------------------------------------------------------


def test_move_card_to_discard_records_a_cause_and_direct_calls_default_to_other() -> None:
    """直接调 ``move_card`` 进弃牌堆也要写原因；没有调用上下文时默认 ``other``。"""
    trick = _plain_tricks(1)[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(trick,)), SeatSpec()],
        deck=deck_excluding(PACK, trick),
        rule_config=RuleConfig(player_count=2),
    )

    move_card(
        state,
        EffectContext(actor=0),
        (state.card(trick),),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
    )

    assert state.turn_discard_log[-1] == (trick, "other")
    assert state.last_discard_cause(trick) == "other"


def test_only_a_use_frame_makes_the_used_cards_discard_count_as_use() -> None:
    """对照：``USE`` 帧里本次的牌才算 ``use``；``PLAY`` 帧不算（既有裁定）。"""
    used, played = _plain_tricks(2)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(used, played)), SeatSpec()],
        deck=deck_excluding(PACK, used, played),
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)

    for frame_kind, card_id in ((FrameKind.USE, used), (FrameKind.PLAY, played)):
        frame = Frame(kind=frame_kind, data={"source": 0, "card": state.card(card_id)})
        engine.move_in_frame(
            frame,
            (state.card(card_id),),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.USE,
            owner=0,
            actor=0,
        )

    assert state.last_discard_cause(used) == "use"
    assert state.last_discard_cause(played) == "other", "打出（PLAY 帧）不是使用"


def test_death_cleanup_records_a_non_use_discard_cause() -> None:
    """阵亡清区（直接调 ``move_card``）的牌也要留下原因。"""
    trick = _plain_tricks(1)[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(identity=Identity.LORD),
            SeatSpec(hand=(trick,), identity=Identity.REBEL),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.RENEGADE),
        ],
        deck=deck_excluding(PACK, trick),
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=7)

    declare_death(engine, 1)
    run_queries(
        engine,
        [PassPlayer() for _ in state.players],
        lambda current: trick in current.state.discard
        and not any(frame.kind is FrameKind.DEATH for frame in current.stack.frames),
    )

    assert trick in state.discard
    assert state.last_discard_cause(trick) == "other"


def test_lost_skill_hero_zone_clear_records_a_non_use_discard_cause() -> None:
    """失去技能清武将牌上的牌（直接调 ``move_card``）也要留下原因。"""
    trick = _plain_tricks(1)[0]
    hero, skill = "jie_luxun", "hero.jie_luxun.qianxun"
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=hero), SeatSpec()],
        deck=deck_excluding(PACK, trick),
        rule_config=RuleConfig(player_count=2),
    )
    state.player(0).hero_cards[hero_card_zone_key(0, skill)] = HeroCardZone(
        skill_id=skill, owner=0, cards=[trick]
    )
    engine = Engine.from_state(state, seed=7)

    assert engine.lose_skill(0, skill) is True
    assert trick in state.discard
    assert state.last_discard_cause(trick) == "other"


def test_endgame_teardown_records_a_non_use_discard_cause() -> None:
    """终局收尾清处理区（直接调 ``move_card``）也要留下原因。"""
    from sgs.engine.game import Outcome

    trick = _plain_tricks(1)[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec()],
        deck=deck_excluding(PACK, trick),
        processing=(trick,),
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    engine.pending_outcome = Outcome(result="draw", winner=None, reason="both_decks_empty")
    engine._check_seq = engine._last_seq

    engine.finish()

    assert trick in state.discard
    assert state.last_discard_cause(trick) == "other"

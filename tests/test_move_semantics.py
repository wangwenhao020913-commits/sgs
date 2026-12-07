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
使用装备牌（手牌 → 处理区）    —         —        处理区只是途经点，真正的落点是自己的装备区
使用 / 打出非装备牌（→ 弃牌堆） —         ✓        真正的落点在弃牌堆 / 判定区（【明哲】读这一档）
谦逊扣牌（手牌 → 武将牌上）    —         ✓        离开手牌区
武将牌上 → 手牌              ✓         —        进手牌区
武将牌上 → 弃牌堆             —         —        Q5：不算失去
判定牌（处理区 → 弃牌堆）     —         —        Q4：不算失去
判定区（我判定区 → 弃牌堆）   —         —        Q4：不算失去
=========================  ========  ========  ======================================

判据只有两句：**获得 = 进我的手牌区**（来源不限，牌堆也算 —— Q1）；
**失去 = 牌离开我的手牌区或装备区、且没有再回到这两区**（2026-12-08 专有规则：上装备 /
装备回手 / 区内重排都不算；**使用装备牌**的处理区只是途经点，真正的落点仍在自己装备区；
交给别人、弃置、重铸照算 —— Q2；判定区 / 武将牌上的牌不算 —— Q4 / Q5）。登记表是这两句的
**逐效果样本**，不是第三份实现。
"""

from __future__ import annotations

import pytest

from sgs.skills.move_after import MoveEvent, gains_card, loses_card
from sgs.state import CardRef, MoveReason, SlotKind, Zone, ZoneRef

ME = 0
OTHER = 1

Move = tuple[tuple[Zone, int | None], tuple[Zone, int | None]]


def _move(from_zone: tuple[Zone, int | None], to_zone: tuple[Zone, int | None]) -> MoveEvent:
    """造一次移动的载荷（两个判据只读区域与座位，不读牌面）。"""
    return MoveEvent(
        cards=(),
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


def _use(
    *,
    use_card: CardRef | None,
    cards: tuple[CardRef, ...],
    to_zone: tuple[Zone, int | None] = (Zone.PROCESSING, None),
) -> MoveEvent:
    """造一次「使用」的移动载荷（带 :attr:`MoveEvent.use_card`，其余字段无关紧要）。"""
    return MoveEvent(
        cards=cards,
        from_zone=ZoneRef(Zone.HAND, ME),
        to_zone=ZoneRef(*to_zone),
        reason=MoveReason.USE,
        owner=ME,
        after_holder=to_zone[1],
        actor=ME,
        use_card=use_card,
    )


def test_using_an_equipment_card_is_not_a_loss() -> None:
    """2026-12-08 专有规则（第二窗报障）：**使用装备牌**不算失去。

    使用装备牌的真实链是「手牌 → 处理区 → 使用者的装备区」：处理区只是途经点，牌真正的
    落点仍在其装备区。只按第一跳的去向判，每一次上装备都会被算成失去——润微的 X 因此被
    提前凑满（实机报障：3 件装备 + 1 次顶替 + 1 次重铸 = 5 ≥ X = 4）。

    判据读 ``use_card``（引擎从承载帧的 ``card`` 填），**不按卡牌类型猜**：转化使用
    （【武圣】把红色装备当【杀】）的 ``use_card`` 是虚拟牌、与来源实体牌不同 id ⇒ 照算。
    """
    armor = CardRef(card_id=201, type="eight_diagrams", name="八卦阵", slot=SlotKind.ARMOR)
    assert not loses_card(_use(use_card=armor, cards=(armor,)), ME), (
        "使用装备牌：真正的落点是自己的装备区 ⇒ 不算失去"
    )
    # 处理区 → 装备区那一步（reason = PUT）同样不算：来源不是手牌 / 装备区。
    put = MoveEvent(
        cards=(armor,),
        from_zone=ZoneRef(Zone.PROCESSING, None),
        to_zone=ZoneRef(Zone.EQUIP, ME),
        reason=MoveReason.PUT,
        owner=ME,
        after_holder=ME,
        actor=ME,
        use_card=armor,
    )
    assert not loses_card(put, ME)


def test_using_a_non_equipment_card_is_still_a_loss() -> None:
    """使用 / 打出**非装备牌**照算失去（【明哲】牌面「因使用、打出或弃置而失去」）。

    杀 / 闪 / 锦囊真正的落点是弃牌堆（延时锦囊是判定区），都在本人的手牌 / 装备区之外。
    """
    slash = CardRef(card_id=202, type="slash", name="杀")
    assert loses_card(_use(use_card=slash, cards=(slash,)), ME), "使用【杀】的落脚点是弃牌堆"
    # 转化使用：使用的那张是虚拟牌，来源实体牌才是移动的牌 ⇒ 照算（不能按实体牌的槽位吞掉）。
    red_armor = CardRef(card_id=203, type="eight_diagrams", name="八卦阵", slot=SlotKind.ARMOR)
    virtual = CardRef(card_id=-1, type="slash", name="杀", virtual_sources=(203,))
    assert loses_card(_use(use_card=virtual, cards=(red_armor,)), ME), (
        "【武圣】把红装备当【杀】：真正的落点是弃牌堆，照算失去"
    )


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


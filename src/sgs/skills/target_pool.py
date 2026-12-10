r"""目标池真过滤（C 族）的武将技能定义（票 06）。

本模块与 :mod:`sgs.skills.heroes` / :mod:`sgs.skills.active` 同构：一条
:class:`~sgs.skills.catalog.SkillDef` = 一个 ``hero.<武将 id>.<短 id>`` 技能，定义与回调
住本模块，:data:`sgs.skills.CATALOG` 仍是**唯一入口**（票 12 §要做什么 1）。

C 族的形态差别只有一处：它**不产候选**，而是给 :data:`~sgs.effects.ModifierPoint.TARGET_POOL`
挂一条**删目标**的修饰器——锁定技，无条件生效、不询问。两条技能的逐字语义（票 06 §表）：

===========  ======  ==========================================
技能         锁定    出池条件
===========  ======  ==========================================
诸葛亮【空城】 锁定    自己**没有手牌** 且 牌名 ∈ {【杀】,【决斗】}
陆逊【谦逊】   锁定    牌名 ∈ {【顺手牵羊】,【乐不思蜀】}（与手牌无关）
===========  ======  ==========================================

**谓词内联在回调里**（与 H 族同一姿态）：牌名闭集按
:func:`~sgs.effects.satisfies_required` 逐项匹配（【杀】族按共享计数键，M5-05b-fix），
手牌读 ``state.player(ctx.owner).hand``。回调只在"自己确实在池里"时才动手，故它对别人的
目标池天然是惰性的。

skills-voice 票 02 起【空城】另有**一条只公告钩子**（``MOVE_AFTER`` + 空 handler +
``announce_only``）：它不改池、不产候选，只在"手牌从非空变空"那一次写一条帧外公告
（用户裁定：锚点**不是**"被挡"）。故本族的规则面仍只有那一条修饰器。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sgs.data import SkillType
from sgs.effects import (
    CarrierKind,
    Modifier,
    ModifierContext,
    ModifierPoint,
    satisfies_required,
)
from sgs.resolution import Frame
from sgs.state import GameState, Zone
from sgs.timing import Timing

from .catalog import MATCH_OWNER_KEY, HeroSkillDecl, Hook, SkillDef

__all__ = ["TARGET_POOL_SKILLS", "target_pool_skill_definitions"]


@dataclass(frozen=True, slots=True)
class TargetPoolSkill(HeroSkillDecl):
    """C 族一条技能的**声明**：出池的牌名闭集 + 是否要求自己无手牌。"""

    card_types: tuple[str, ...]
    requires_empty_hand: bool = False

    def remove_self(self, state: GameState, ctx: ModifierContext, current: Any) -> Any:
        """``TARGET_POOL`` 回调：条件满足时把**自己**从池里去掉，否则原样返回。

        ``card_types`` 是**声明的牌名闭集**，按 :func:`~sgs.effects.satisfies_required`
        逐项匹配（【杀】族按共享计数键；【决斗】等其它牌名仍逐字相等）。
        """
        if ctx.card is None:
            return current
        if not any(
            satisfies_required(ctx.card, type_id) for type_id in self.card_types
        ):
            return current
        if ctx.owner not in current:
            return current
        if self.requires_empty_hand and state.player(ctx.owner).hand:
            return current
        return tuple(target for target in current if target != ctx.owner)


TARGET_POOL_SKILLS: tuple[TargetPoolSkill, ...] = (
    # 诸葛亮【空城】：锁定技，当你没有手牌时，你不能成为【杀】或【决斗】的目标（规则 995）。
    TargetPoolSkill(
        hero_id="zhugeliang",
        short_id="kongcheng",
        card_types=("slash", "duel"),
        requires_empty_hand=True,
    ),
    # 陆逊【谦逊】：锁定技，你不能成为【顺手牵羊】或【乐不思蜀】的目标（规则 1028）。
    TargetPoolSkill(
        hero_id="luxun",
        short_id="qianxun",
        card_types=("snatch", "indulgence"),
    ),
    # 界诸葛亮【空城】（M6 票 16）：与标准版**逐字相同**（§十九 L2117–L2118）⇒ 同一个
    # 谓词、同一条 ``remove_self``，故这里只是另起一条声明（另一个武将 id）。
    TargetPoolSkill(
        hero_id="jie_zhugeliang",
        short_id="kongcheng",
        card_types=("slash", "duel"),
        requires_empty_hand=True,
    ),
)
"""C 族两条技能的逐字声明（票 06 §要做什么 3 的表）。"""


def _modifier(skill: TargetPoolSkill) -> Modifier:
    """一条 C 族技能的 ``TARGET_POOL`` 修饰器（回调 = 该声明的 :meth:`remove_self`）。"""
    return Modifier(ModifierPoint.TARGET_POOL, skill.remove_self)


def _hand_became_empty(host: Any, frame: Frame) -> bool:
    """``MOVE_AFTER`` 的公告谓词（skills-voice 票 02）：**手牌从非空变空**的那一次。

    【空城】是纯 ``TARGET_POOL`` 修饰器：从不进派发环 ⇒ 没有这一条就一次事件都不产。
    用户给的口径（票面 §要做什么 2）**不是**"被挡了才响"，而是"手牌数从非空变空时响"：
    空城的效果在那一刻才**可能**开始起作用，而"这张【杀】真的被空城挡掉"要到候选生成时
    才看得见、且同一张【杀】会逐目标重复。故锚点取**变动后的边沿**：这一次移动有牌离开
    **自己的手牌区**、且移动后手牌为空。

    这就是"非空 → 空"的边沿，不是"当前为空"：离开手牌的牌数 ≥ 1 且现在为空 ⇒ 移动前
    手牌必然非空；手牌本来就是 0 时没有任何牌可离开（``move.cards`` 为空 / 来源区不是手牌）
    ⇒ 条件恒假，不会每张牌都响一次。

    判据复用 :func:`~sgs.skills.move_after.loses_card`（"失去牌"的唯一判据）⇒ 交给别人 /
    弃置 / 使用非装备牌 / 被拿走都算；手牌 → **自己的**手牌（重排一类）、**使用装备牌**
    （真正的落点是自己的装备区）不算（2026-12-08 专有规则）。**只读**：只读
    移动载荷与**派发前定格**的手牌数（:func:`~sgs.skills.move_after.hand_count_after`），
    不写状态、不落记录——定格读法让"变空"这个边沿在前一个座位的插入结算（【弘援】/
    【明哲】一类）之后依然成立（用户 2026-12-12 的【缔盟】报障）。
    """
    from .move_after import hand_count_after, loses_card, move_event

    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    move = move_event(frame)
    if move is None or not move.cards:
        return False
    if not loses_card(move, owner):
        return False
    if move.from_zone.zone is not Zone.HAND:
        return False
    frozen = hand_count_after(move, host.state.uid_of(owner))
    if frozen is not None:
        return frozen == 0
    return not host.state.player(owner).hand


def target_pool_skill_definitions() -> tuple[SkillDef, ...]:
    """C 族两条技能的 :class:`~sgs.skills.catalog.SkillDef`（每条技能一个）。

    两条都是**锁定技**（技能面没有"可以"，是"不能成为目标"的持续性禁令），故
    ``locked=True``；``carrier = HERO`` ⇒ 优先级档由载体派生；``skill_type = NORMAL``。
    """
    return tuple(
        SkillDef(
            skill_id=skill.skill_id,
            locked=True,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            # skills-voice 票 02：**空城**挂一条"只公告"钩子（谦逊不挂：它没有这句口径）。
            # 锚点 = 手牌变动后的边沿（`_hand_became_empty`），不是"被挡"。
            # `announce_only=True`（这一条尤其要紧）：`MOVE_AFTER` 是**惰性时机**，纯表现段
            # 不许点亮它的时机记录（47 条金录像逐字节不变）——故"派发但不落记录"。
            hooks=(
                (
                    Hook(
                        Timing.MOVE_AFTER,
                        handler=lambda host, frame: None,
                        condition=_hand_became_empty,
                        forced=True,
                        announce=True,
                        announce_only=True,
                    ),
                )
                if skill.requires_empty_hand
                else ()
            ),
            modifiers=(_modifier(skill),),
            requirement={
                "kongcheng": "没有手牌时，不能成为【杀】或【决斗】的目标",
                "qianxun": "不能成为【顺手牵羊】或【乐不思蜀】的目标",
            }[skill.short_id],
        )
        for skill in TARGET_POOL_SKILLS
    )

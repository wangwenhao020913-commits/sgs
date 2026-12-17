"""斗地主模式的两条地主专属技能（doudizhu 票 07 / spec §1.3 / §2.5；Q6 / Q7）。

牌面（用户原文，spec §1.3）：

- **飞扬**：每回合限 1 次，判定阶段开始时，若你的判定区有牌，你可以弃 2 张手牌，
  并弃置判定区的一张牌。
- **跋扈**：锁定技，①**你的**准备阶段开始时，你立即摸 1 张牌；②出牌阶段你出杀次数上限 +1
  （评定口径：「准备阶段」默认指技能拥有者自己的准备阶段）。

口径（Q6 / Q7）：

- **飞扬** = 非锁定触发技（``PHASE_JUDGE`` 上的一条带流水线的钩子）。判定阶段入口
  :meth:`~sgs.engine.game.Engine._phase_judge` 改走 ``_dispatch_phase_body``（惰性：
  没有注册在该时机上的实例时只落一条时机记录，既有记录流逐字节不变），故在**任何判定
  结算之前**给地主一次机会。「弃 2 张手牌」是**发动代价**（``MoveReason.DISCARD``、进
  弃牌堆、照常触发弃置类效果）；判定区的牌由发动者选（两张判定区牌时选哪张由他定）。
  每回合限 1 次 = ``_TURN_USED`` 位（``skill_used_this_turn`` /
  ``mark_skill_used_this_turn``）。
- **跋扈** = 锁定技：**你的**准备阶段的强制钩子走 ``draw_for_hand(自己, 1)``（正常摸牌，
  可被「获得牌后」一类相关技能影响）；条件自校 ``source == 持有者``（``PHASE_PREPARE`` 是
  每个座位都派发的帧外时机，缺这一条会在每个座位的准备阶段各摸 1 张）；【杀】额定次数
  上限 +1 是静态 ``COUNT_LIMIT`` 修饰器（只改持有者本人的【杀】族、保留 ``None`` 无限；
  样板 = 雷包神甘宁「营」的 :func:`~sgs.skills.hero_lei._ying_slash_limit`）。
- 两条都**不是**武将牌上的技能：``carrier = CarrierKind.MODE``，由 GLOBAL 授予
  （``Player.global_skills``，来源 ``SkillSourceKind.GLOBAL`` 永不受非锁定技能失效影响）。
  ``skill_id`` 的 ``mode.`` 前缀与载体一一对应。
"""

from __future__ import annotations

from typing import Any

from sgs.data import SkillType
from sgs.effects import CarrierKind, Modifier, ModifierPoint, behavior_for, is_slash, locate
from sgs.resolution import Frame
from sgs.state import GameState, MoveReason, Zone, ZoneRef
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
    RUNNING_SKILL_KEY,
    Hook,
    SkillDef,
    mark_skill_used_this_turn,
    skill_used_this_turn,
)
from .flow import FlowAnswers, PickCards, SkillFlow

__all__ = [
    "BAHU",
    "FEIYANG",
    "FEIYANG_COST_CARDS",
    "FEIYANG_FLOW",
    "doudizhu_skill_definitions",
]

FEIYANG = "mode.doudizhu.feiyang"
"""地主【飞扬】的稳定技能 id（``mode.`` 前缀 = 模式规则技能，不落任何武将牌）。"""

BAHU = "mode.doudizhu.bahu"
"""地主【跋扈】的稳定技能 id。"""

FEIYANG_COST_CARDS = 2
"""【飞扬】的发动代价：弃 2 张手牌（牌面事实，不是可调参数）。"""

_FEIYANG_COST_DONE = "feiyang_cost_done"
"""帧私有：代价那 2 张手牌**已经搬过**（重入不重搬；游标先落再搬牌）。"""

_FEIYANG_JUDGE_DONE = "feiyang_judge_done"
"""帧私有：判定区那张**已经搬过**（重入不重搬）。"""

_FEIYANG_DONE = "feiyang_done"
"""帧私有：这次飞扬已经收尾（重入直接返回 ``None``）。"""

_BAHU_DREW = "bahu_drew"
"""帧私有：准备阶段那 1 张**已经摸过**（``draw_for_hand`` 内联派发「获得牌后」会挂起，
故游标先落再摸牌——与【天成】的摸牌段同一条重入纪律）。"""


# ---------------------------------------------------------------------------
# 飞扬
# ---------------------------------------------------------------------------


def _feiyang_condition(host: Any, frame: Any) -> bool:
    """触发条件：判定阶段开始时 ∧ 判定区有牌 ∧ 手牌 ≥ 2 ∧ 本回合未用。

    持有者读 :data:`~sgs.skills.catalog.MATCH_OWNER_KEY`（条件求值期由派发环写），
    阶段体帧的 ``source`` = 当前回合角色，故同时表达"这是**我的**判定阶段开始"。
    条件不成立就连"是否发动"都不问（`edge-cases.md` 总纪律 1）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    state = host.state
    player = state.player(int(owner))
    return (
        bool(player.judge)
        and len(player.hand) >= FEIYANG_COST_CARDS
        and not skill_used_this_turn(state, int(owner), FEIYANG)
    )


def _self_seat(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[int, ...]:
    """判定区选牌步的座位面：只铺**发动者自己**的判定区（``PickCards.seats``）。"""
    del state, frame, answers
    return (int(owner),)


def _discard_zone_cards(
    host: Any, frame: Frame, owner: int, card_ids: Any, zone: Zone
) -> Any:
    """把 ``card_ids`` 里仍在 ``owner`` 的 ``zone`` 的牌弃置（``MoveReason.DISCARD``）。

    **按活状态复核**（样板 = 郝昭【镇骨】：选牌询问会挂起，挂起期间被选中的牌可能已经
    离开那个区）；只搬仍在区里的那些 ⇒ 同时保证 ``move_in_frame`` 的"单一来源区"前提。
    回传 ``move_in_frame`` 的 ``Control``（``"stay"`` 原样上抛，调用方已先落游标）。
    """
    state = host.state
    cards = tuple(
        int(card_id)
        for card_id in (int(value) for value in card_ids)
        if locate(state, int(card_id)) == ZoneRef(zone, owner)
    )
    if not cards:
        return None
    return host.move_in_frame(
        frame,
        state.refs(cards),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=owner,
        actor=owner,
    )


def _feiyang_effect(host: Any, frame: Frame, answers: FlowAnswers) -> Any:
    """提交点：代价弃 2 张手牌 → 效果弃判定区 1 张 → 收尾（落 ``_TURN_USED`` 位）。

    重入纪律（与界【遗计】/【镇骨】同一条）：每个已付事实都有一个**搬牌之前**落下的
    游标——``move_in_frame`` 返回 ``"stay"`` 时牌已经搬完、只是"失去牌后"的钩子挂起了，
    游标若写在搬牌之后，续跑就会再搬一遍。
    """
    if frame.data.get(_FEIYANG_DONE):
        return None
    owner = int(frame.data["skill_owner"])
    state = host.state
    # 「每回合限 1 次」位：两步答案都已被接受（代价已定）才到 effect ⇒ 此刻就算"用过了"；
    # 重入也幂等（OR 位）。读点是 :func:`_feiyang_condition`。
    mark_skill_used_this_turn(
        state, owner, str(frame.data.get(RUNNING_SKILL_KEY) or FEIYANG)
    )
    if not frame.data.get(_FEIYANG_COST_DONE):
        frame.data[_FEIYANG_COST_DONE] = True
        control = _discard_zone_cards(host, frame, owner, answers.get("cost", ()), Zone.HAND)
        if control == "stay":
            return "stay"
    if not frame.data.get(_FEIYANG_JUDGE_DONE):
        frame.data[_FEIYANG_JUDGE_DONE] = True
        control = _discard_zone_cards(host, frame, owner, answers.get("judge", ()), Zone.JUDGE)
        if control == "stay":
            return "stay"
    frame.data[_FEIYANG_DONE] = True
    return None


FEIYANG_FLOW = SkillFlow(
    name="feiyang",
    steps=(
        # 代价：弃 2 张手牌（张数固定 2；选牌步答 Pass ⇒ 整条取消、零副作用）
        PickCards(zones=(Zone.HAND,), lo=FEIYANG_COST_CARDS, hi=FEIYANG_COST_CARDS, key="cost"),
        # 效果：弃置**自己**判定区里的 1 张（多张由发动者选）
        PickCards(zones=(Zone.JUDGE,), lo=1, hi=1, key="judge", seats=_self_seat),
    ),
    effect=_feiyang_effect,
)
"""【飞扬】的两步流水线：弃 2 张手牌（代价）→ 弃判定区 1 张（效果）→ 弃置。"""


_FEIYANG = SkillDef(
    skill_id=FEIYANG,
    locked=False,
    carrier=CarrierKind.MODE,
    skill_type=SkillType.NORMAL,
    # 已翻预发动（shapes.md §4 准入表：首步选**自己的**手牌 ⇒ 清单渲得出，且第二步铺的是
    # 自己公开的判定区）⇒ 触发技的浮动入口画得出来（不翻就是死路：被动按钮不接 click）。
    preactivated=True,
    hooks=(
        Hook(Timing.PHASE_JUDGE, flow=FEIYANG_FLOW, condition=_feiyang_condition),
    ),
    requirement="每回合限一次，判定阶段开始时，若你的判定区有牌，你可以弃 2 张手牌，并弃置判定区的一张牌",
    step_requirements={
        "card": "弃置 2 张手牌作为代价，然后选择判定区的一张牌弃置",
    },
)
"""【飞扬】：非锁定；判定阶段开始时问一次（``Pass`` 可放弃）。"""


# ---------------------------------------------------------------------------
# 跋扈
# ---------------------------------------------------------------------------


def _bahu_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**自己的**准备阶段开始（``source`` = 当前回合角色 = 持有者）。

    ``PHASE_PREPARE`` 是**每个座位**的准备阶段都派发的帧外时机（洛神 / 观星同一形态），
    故必须自校「这一步的回合角色是不是我」——缺这一条，地主的【跋扈】会在**每个座位**的
    准备阶段各摸 1 张（评审报障：牌面写的是「**你的**准备阶段」）。锁定技是「不问是否
    发动」，但仍同样要过这一道条件门（与 :func:`_feiyang_condition` 同一条自校）。
    """
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    return owner is not None and frame.data.get("source") == owner


def _bahu_prepare(host: Any, frame: Frame) -> Any:
    """① **你的**准备阶段开始时立即摸 1 张（``draw_for_hand``：正常摸牌，可被相关技能影响）。

    锁定的强制钩子（派发环不问"是否发动"；条件门见 :func:`_bahu_condition`）。游标先落
    再摸牌：摸牌算「获得牌」，``move_in_frame`` 会内联派发 ``MOVE_AFTER``（【清俭】一类
    会提问并挂起），续跑重入同一个 handler 时不能重复摸。
    """
    seat = frame.data.get("skill_owner")
    if seat is None or frame.data.get(_BAHU_DREW):
        return None
    frame.data[_BAHU_DREW] = True
    control = host.draw_for_hand(frame, int(seat), 1)
    if control == "stay":
        return "stay"
    return None


def _bahu_slash_limit(state: GameState, ctx: Any, current: Any) -> Any:
    """② 【杀】额定使用次数上限 +1（只改【杀】族、只改持有者本人的次数）。

    照【咆哮】/「营」的 :func:`~sgs.skills.hero_lei._ying_slash_limit`：牌面判据走
    :func:`~sgs.effects.is_slash`（火 / 雷 / 转化 / 虚拟【杀】同族），``None``（无次数
    限制）原样保留。回合外 ``check_count`` 本就不把【杀】当限制读，故这里不再判阶段。
    """
    del state
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    if not is_slash(behavior_for(ctx.card)):
        return current
    if current is None:
        # 无次数限制（【诸葛连弩】/【咆哮】）保持无限——**不加**在 None 上。
        return None
    return int(current) + 1


_BAHU = SkillDef(
    skill_id=BAHU,
    locked=True,
    carrier=CarrierKind.MODE,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(Timing.PHASE_PREPARE, handler=_bahu_prepare, condition=_bahu_condition),
    ),
    modifiers=(Modifier(ModifierPoint.COUNT_LIMIT, _bahu_slash_limit),),
    requirement="锁定技，①你的准备阶段开始时，你立即摸 1 张牌；②出牌阶段你出杀次数上限 +1",
)
"""【跋扈】：锁定；**你的**准备阶段摸 1 张 + 【杀】次数上限 +1（静态 ``COUNT_LIMIT``）。"""


def doudizhu_skill_definitions() -> tuple[SkillDef, ...]:
    """斗地主模式的两条地主专属技能（``carrier = CarrierKind.MODE``）。

    它们**不挂到任何武将牌上**：实例由 ``Player.global_skills``（来源 ``GLOBAL``，
    由 ``PveConfig.grants`` 的 ``kind="global"`` 写入）产出。
    """
    return (_FEIYANG, _BAHU)

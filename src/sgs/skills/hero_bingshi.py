r"""兵势篇-节包武将技能（``bingshi_jie`` 包；01 票起 = 势赵云【摧锋】）。

本模块只装**兵势篇-节包**的武将技能声明；族级原语（钩子 / 步骤流水线 / 修饰器 / 纯虚拟牌）
一律复用既有实现，不新增机制。

**模块内的技能归属**（一条技能住哪一族，就住那个模块）：

- 势赵云【武翊】= A 族，住 :mod:`sgs.skills.active`（出牌阶段主动技的候选 / 发动主体 /
  提供者都归那一族；它的 ④ 也是同一条声明上的钩子）；
- 势赵云【摧锋】= 本模块（``TURN_END`` 钩子 + 零步流水线 + 卡牌级加伤 + 本回合计数）。

【摧锋】（牌面权威 = 移动版官网 ``hero-detail-672``，逐字）：

    每轮限两次，每回合结束时，你可视为对当前回合角色使用一张伤害值+X的【决斗】
    （X为本回合所有人打出【杀】的次数）。

用户 2026-11-18 签的口径（票面「用户裁定」表）：

- **Q6 = B**（逐字「但看每回合（可以），但是决斗不能指定自己为目标，所以门槛在这里，
  不能发动」）：触发面仍是**每一个**回合末，但当前回合角色是赵云自己时**不提供候选、
  不扣次数**——门槛是【决斗】的目标规则（规则 §6.4：对一名**其他**角色使用）；
- **Q7 / Q8 = 对**：X **动态**（每次伤害现算，含决斗拼杀过程中打出的【杀】）、+X 是
  **卡牌级**（这张【决斗】两个方向的伤害都吃；赵云输掉时对方造成的那点同样加）。

三段各只有一处真源：

- **X** = ``Player.cui_feng_plays``（本回合全场打出【杀】的次数）：``PLAY_ON_PLAY`` 的簿记
  钩子累加（**不**自校持有者——派发环逐座位各问一次，故这一条看得见全场），
  ``TURN_START`` 的簿记钩子清 0；
- **渠道牌** = ``Player.cui_feng_duel``（那张纯虚拟【决斗】的 card_id）：提交点写、
  ``RESOLVE_AFTER_END`` 清扫钩子清；
- **+X** = 同一条声明上的 ``DAMAGE_DEAL_AMOUNT`` 修饰器——卡牌级：只认 ``ctx.card.card_id``
  与记录一致，**不**要求 ``ctx.owner == ctx.subject``（样板 = 马云騄【凤魄】②）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import SkillType, hero_skill_id
from sgs.effects import (
    CarrierKind,
    Modifier,
    ModifierPoint,
    behavior_for,
    distance,
    is_slash,
)
from sgs.resolution import Control, Frame, Tag, add_tag
from sgs.state import (
    ActivateSkill,
    FrameKind,
    GameState,
    MoveReason,
    NamedCardRequest,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from .active import (
    ActiveSkill,
    _activation_handler,
    _can_offer,
    _limited_offers,
    _other_alive_seats,
)
from .catalog import (
    MATCH_OWNER_KEY,
    Hook,
    SkillDef,
    instance_key,
    mark_round_skill_used,
    mark_skill_used_this_turn,
    resolve_instances,
    round_skill_uses,
    skill_used_this_turn,
)
from .flow import PickOption, PickSeats, SkillFlow
from .virtual import pure_virtual_card

__all__ = [
    "CUIFENG",
    "CUIFENG_FLOW",
    "CUIFENG_ROUND_LIMIT",
    "GONGMO",
    "GONGMO_FLOW",
    "SHI_HUANJIE",
    "ZHENGSHUO",
    "ZHENGSHUO_ACTIVATION",
    "ZHENGSHUO_FLOW",
    "bingshi_jie_skill_definitions",
]

CUIFENG = hero_skill_id("shi_zhaoyun", "cuifeng")
"""势赵云【摧锋】的全限定技能 id。"""

CUIFENG_ROUND_LIMIT = 2
"""「每轮限两次」的那个 2。"""

CUIFENG_DUEL = "duel"
"""产物牌名：【决斗】（纯虚拟牌，无来源实体牌）。"""

_CUIFENG_STARTED = "cuifeng_started"
"""帧私有：这次发动已经开出虚拟【决斗】（重入不重复 ``start_use``）。"""


def _cuifeng_condition(host: Any, frame: Any) -> bool:
    """触发条件：**别人的**回合末 ∧ 本轮额度未满 ∧ 那名角色还活着。

    ``TURN_END`` 是**每个座位**的回合末都派发的帧外时机（界吕蒙【博图】是阶段体、有
    own-turn 闸；郝昭【镇骨】用普通钩子 + 自校）。这里读帧上的 ``source``（= 当前回合
    座位），**自己**那一份直接判假：用户 Q6 = B 的门槛（【决斗】不能指定自己为目标），
    它挡在**候选**这一侧，故连"是否发动"都不问、也不扣次数。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    turn = frame.data.get("source")
    if owner is None or turn is None:
        return False
    if int(turn) == int(owner):
        return False
    if not host.state.player(int(turn)).alive:
        return False
    return round_skill_uses(host.state, int(owner), CUIFENG) < CUIFENG_ROUND_LIMIT


def _cuifeng_effect(host: Any, frame: Frame, answers: Any) -> Any:
    """提交点：扣一次本轮额度 → 对当前回合角色视为使用一张伤害值 +X 的【决斗】。

    产物是**纯虚拟牌**（``pure_virtual_card``：花色 / 点数 / 颜色皆无，规则 §16.1），与
    【离间】/【势斩】共用同一条构造与同一条真使用链。目标由 ``state.turn_seat`` **定死**
    （没有选择面），故 ``start_use`` 直接给目标、不经 ``check_targets``——这是 Q6 = B 之后
    唯一走得到的那一支（目标恒为别人）。

    记账顺序：额度 → 渠道牌 id → ``start_use``。若 ``start_use`` 期间挂起续跑，帧私有
    ``_CUIFENG_STARTED`` 保证只开一次决斗。
    """
    del answers
    owner = int(frame.data["skill_owner"])
    if frame.data.get(_CUIFENG_STARTED):
        return None
    turn = host.state.turn_seat
    if turn is None or int(turn) == owner:
        return None
    frame.data[_CUIFENG_STARTED] = True
    mark_round_skill_used(host.state, owner, CUIFENG)
    card = pure_virtual_card(host.state, CUIFENG_DUEL)
    host.state.player(owner).cui_feng_duel = int(card.card_id)
    host.start_use(
        card,
        source=owner,
        targets=(int(turn),),
        use_timing=Timing.TURN_END,
    )
    # **让出控制权**（用户 2026-12-15 报障：势赵云【摧锋】的【决斗】还在结算，魔·关羽
    # 鸷烈境的强制用杀窗口就插进来）：本条是 `TURN_END` 钩子派发环里的一条候选——返回
    # ``None`` 会让派发环以为"这条已经跑完"、在同一次派发里接着跑下一个候选（鸷烈境），
    # 把它的 USE 帧压到【决斗】之上 ⇒ 场面上成了"先问鸷烈境、再回【决斗】"。返回 ``"stay"``
    # 让引擎把这次派发挂起，等【决斗】整次使用结算完（USE / RESOLVE 帧出栈）后重入本效果
    # （重入时 `_CUIFENG_STARTED` 直接收尾），下一个候选才轮得到。
    return "stay"


CUIFENG_FLOW = SkillFlow(name="cuifeng", steps=(), effect=_cuifeng_effect)
"""【摧锋】的零步流水线：[是否发动] → 视为使用【决斗】（目标由回合角色定死，无步骤）。"""


def _cuifeng_play_condition(host: Any, frame: Any) -> bool:
    """计数条件：**任何人**打出的牌是【杀】**族**（属性 / 转化 / 虚拟产物同族）。

    **刻意不**自校 ``source == owner``：X 的定义是「本回合**所有人**打出【杀】的次数」，
    而 ``PLAY_ON_PLAY`` 的派发环是逐座位的（`catalog.py:_dispatch` 对每个座位各问一次，
    ``MATCH_OWNER_KEY`` = 该座位）——故持有者自己的这条钩子因此看得见全场每一张打出的
    【杀】。这正是它不必动 :meth:`Engine.play_card`（全牌共享入口，E2）的原因。
    """
    del host
    card = frame.data.get("card")
    return card is not None and is_slash(behavior_for(card))


def _cuifeng_note_play(host: Any, frame: Any) -> None:
    """簿记：全场每打出一张【杀】，持有者的本回合计数 +1。"""
    owner = int(frame.data["skill_owner"])
    host.state.player(owner).cui_feng_plays += 1
    return None


def _cuifeng_reset_turn(host: Any, frame: Any) -> None:
    """簿记：新回合开始 ⇒ 本回合计数清零（作用域 = 一个回合，额外回合各有一份）。

    复位点必须落在 ``TURN_START`` 而不是 ``_clear_turn_effects``：后者在回合末跑，会把
    **本回合末**那次【摧锋】要读的 X 提前抹掉。
    """
    owner = int(frame.data["skill_owner"])
    host.state.player(owner).cui_feng_plays = 0
    return None


def _cuifeng_clear_condition(host: Any, frame: Any) -> bool:
    """清扫钩子的条件：这次使用就是我记过账的那张【决斗】。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    record = host.state.player(int(owner)).cui_feng_duel
    if record is None:
        return False
    card = frame.data.get("card")
    return card is not None and int(card.card_id) == int(record)


def _cuifeng_clear(host: Any, frame: Any) -> None:
    """一次使用结算完（被【无懈可击】抵消 / 伤害被防止也要清）：清掉渠道牌记账。"""
    owner = frame.data.get("skill_owner")
    if owner is not None:
        host.state.player(int(owner)).cui_feng_duel = None
    return None


def _cuifeng_damage_bonus(
    state: GameState, ctx: Any, current: Any
) -> Any:
    """``DAMAGE_DEAL_AMOUNT``：这张【决斗】的伤害值 +X（**卡牌级**、X **动态**）。

    只认 ``(持有者的记账, ctx.card.card_id)`` 这一对：**不要求** ``ctx.owner == ctx.subject``
    ——赵云输掉这场决斗时，那一点伤害是对方造成的，牌面写的却是「这张【决斗】的伤害值
    +X」（用户 Q8 = 对；对照【裸衣】写的是「你为伤害来源」，故它有 ``ctx.owner == ctx.subject``
    这一条）。X 每次伤害**现读** ``Player.cui_feng_plays``（用户 Q7），故决斗拼杀过程中
    刚打出的【杀】也算进来（票面注意 2 的 ``1+2+1+1=5``）。传导帧不派发本挂点
    （``damage_amount`` 的既有口径），不会重复加。
    """
    if ctx.card is None:
        return current
    record = state.player(ctx.owner).cui_feng_duel
    if record is None or int(ctx.card.card_id) != int(record):
        return current
    return current + state.player(ctx.owner).cui_feng_plays


# ---------------------------------------------------------------------------
# 兵势篇-节包·势陆郁生【霜怀】（bingshi-jie-lu-yusheng 票 01；用户 2026-12-08 签 Q9–Q15 / D1–D11）
#
# 牌面（移动版官网 hero-detail-619 逐字，= 用户 `技能.txt`）：
#
#     每回合限一次，当与你距离1以内的其他角色受到伤害时，你可以选择一项：1.防止此伤害；
#     2.令其从弃牌堆中获得一张【桃】。
#     若该角色与你上一次发动时：相同，你与其各摸一张牌；不同，你失去1点体力。
#
# 用户签的口径：
# - **其他角色**（Q12 = A，移动版；台服"角色"差异只记账）；
# - **受到伤害时** = `DAMAGE_TAKE`（扣减体力前最后一个派发点）；**整次伤害一起防止**（多点也整次）；
# - **无【桃】**时第 2 项**列出但置灰**（Q10 = A）；
# - **首次发动无"上一次"** ⇒ 不比较、无额外效果（Q9 = A）；
# - 选项效果**先结算**，再判"相同 / 不同"（Q11；相同 ⇒ 你与其各摸一张、不同 ⇒ 你失去 1 点体力）；
# - 「上一次发动时的角色」记在**技能侧**：`skill_state` 的 4 位段（0 = 无；座位 + 1）。
# ---------------------------------------------------------------------------

SHUANGHUAI = hero_skill_id("shi_lu_yusheng", "shuanghuai")
"""势陆郁生【霜怀】的全限定技能 id。"""

_OPT_PREVENT = "shuanghuai:prevent"
_OPT_PEACH = "shuanghuai:peach"

_SH_LAST_SHIFT = 144
"""【霜怀】"上一次发动时的角色"的位段起始位（4 位 = 座位 + 1；0 = 还没有上一次）。

作用域 = **整局**（随实例；失去技能时 `prune_skill_state` 清掉）。**不**进
`catalog._PHASE_STATE_MASK`；也不进 `reset_turn_skill_state`（跨回合保留）。
"""

_SH_LAST_MASK = 0xF << _SH_LAST_SHIFT
"""【霜怀】上一次目标的位段。"""

_SH_MARKED = "shuanghuai_marked"
"""帧私有：本回合的"已发动"位已落（重入不重复）。"""

_SH_PREVENTED = "shuanghuai_prevented"
"""帧私有：`Tag.PREVENTED` 已经写过（幂等）。"""

_SH_TAKEN = "shuanghuai_taken"
"""帧私有：那张【桃】已经取过（重入不重复取）。"""

_SH_COMPARED = "shuanghuai_compared"
"""帧私有：相同 / 不同的判定已经做过。"""

_SH_SAME = "shuanghuai_same"
"""帧私有：这一次是"相同"（只有 `_SH_COMPARED` 之后才读）。"""

_SH_HAS_LAST = "shuanghuai_has_last"
"""帧私有：这一次有"上一次"（首次发动 ⇒ 无额外效果）。"""

_SH_DRAW_OWNER = "shuanghuai_draw_owner"
"""帧私有：相同分支里"你摸一张"已经做过。"""

_SH_DRAW_TARGET = "shuanghuai_draw_target"
"""帧私有：相同分支里"其摸一张"已经做过。"""

_SH_LIFE = "shuanghuai_life"
"""帧私有：不同分支的失体力子帧已经压过。"""


def _shuanghuai_state_key(state: GameState, seat: int) -> str | None:
    """``seat`` 的【霜怀】实例键（没有实例 ⇒ ``None``）。"""
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == SHUANGHUAI:
            return instance_key(instance)
    return None


def _shuanghuai_flags(state: GameState, seat: int) -> int:
    """``seat`` 的【霜怀】实例位（实例不在 ⇒ ``0``）。"""
    key = _shuanghuai_state_key(state, seat)
    return 0 if key is None else int(state.skill_state.get(key, 0))


def _shuanghuai_last(state: GameState, seat: int) -> int | None:
    """上一次发动时的受伤角色（``None`` = 还没有上一次）。"""
    value = (_shuanghuai_flags(state, seat) & _SH_LAST_MASK) >> _SH_LAST_SHIFT
    return None if value == 0 else value - 1


def _shuanghuai_set_last(state: GameState, seat: int, target: int) -> None:
    """把"上一次发动时的角色"写成 ``target``（覆盖式）。"""
    key = _shuanghuai_state_key(state, seat)
    if key is None:
        return
    flags = int(state.skill_state.get(key, 0)) & ~_SH_LAST_MASK
    state.skill_state[key] = flags | (((int(target) + 1) & 0xF) << _SH_LAST_SHIFT)


def _shuanghuai_condition(host: Any, frame: Any) -> bool:
    """触发条件：**其他**存活角色受到伤害 ∧ 与你距离 ≤ 1 ∧ 本回合还没发动过。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    target = frame.data.get("target")
    if owner is None or target is None:
        return False
    owner = int(owner)
    target = int(target)
    if target == owner:
        return False
    state = host.state
    if not state.player(target).alive:
        return False
    if distance(state, owner, target) > 1:
        return False
    return not skill_used_this_turn(state, owner, SHUANGHUAI)


def _shuanghuai_options(
    state: GameState, frame: Any, owner: int, answers: Any
) -> tuple[str, ...]:
    """两项恒列出（无【桃】时第 2 项由 ``disabled`` 置灰，Q10 = A）。"""
    del state, frame, owner, answers
    return (_OPT_PREVENT, _OPT_PEACH)


def _shuanghuai_disabled(
    state: GameState, frame: Any, owner: int, answers: Any
) -> tuple[str, ...]:
    """此刻**没有【桃】可给** ⇒ 第 2 项列出但置灰（`PickOption.disabled`）。"""
    del frame, owner, answers
    if any(state.card(card_id).name == "桃" for card_id in state.discard):
        return ()
    return (_OPT_PEACH,)


def _shuanghuai_effect(host: Any, frame: Any, answers: Any) -> Control:
    """提交点：选项效果 → 相同 / 不同（先结算选项，再判；Q11）。

    重入：每个子段一个帧私有游标（标记 / 防止 / 取桃 / 判定 / 两次摸牌 / 失体力）。
    """
    state = host.state
    owner = int(frame.data["skill_owner"])
    target = int(frame.data["target"])
    if not frame.data.get(_SH_MARKED):
        frame.data[_SH_MARKED] = True
        mark_skill_used_this_turn(state, owner, SHUANGHUAI)

    choice = str(answers.get("choice") or "")
    if choice == _OPT_PREVENT:
        if not frame.data.get(_SH_PREVENTED):
            frame.data[_SH_PREVENTED] = True
            add_tag(frame, Tag.PREVENTED)
    elif choice == _OPT_PEACH:
        if not frame.data.get(_SH_TAKEN):
            frame.data[_SH_TAKEN] = True
            # FW02：取牌走统一请求（这里**按目标接收**——桃给的是目标，不是技能持有者），
            # 故"不足"的私有反馈（F1）也只发给目标。搜索面仍是弃牌堆（不加牌堆兜底）。
            host.request_named_cards(
                frame,
                NamedCardRequest(
                    names=("桃",),
                    zones=(Zone.DISCARD,),
                    to_seat=target,
                ),
            )

    if not frame.data.get(_SH_COMPARED):
        frame.data[_SH_COMPARED] = True
        last = _shuanghuai_last(state, owner)
        frame.data[_SH_HAS_LAST] = last is not None
        frame.data[_SH_SAME] = last is not None and last == target
        _shuanghuai_set_last(state, owner, target)

    if not frame.data.get(_SH_HAS_LAST):
        return None
    if frame.data.get(_SH_SAME):
        if not frame.data.get(_SH_DRAW_OWNER):
            frame.data[_SH_DRAW_OWNER] = True
            control = host.draw_for_hand(frame, owner, 1)
            if control == "stay":
                return "stay"
        if not frame.data.get(_SH_DRAW_TARGET):
            frame.data[_SH_DRAW_TARGET] = True
            control = host.draw_for_hand(frame, target, 1)
            if control == "stay":
                return "stay"
        return None
    if not frame.data.get(_SH_LIFE):
        frame.data[_SH_LIFE] = True
        host.push_frame(
            FrameKind.LIFE_DECREASE,
            {"target": owner, "source": None, "amount": 1},
            timing=Timing.LIFE_DECREASE_BEFORE,
        )
        return "stay"
    return None


SHUANGHUAI_FLOW = SkillFlow(
    name="shuanghuai",
    steps=(
        PickOption(
            options=_shuanghuai_options,
            disabled=_shuanghuai_disabled,
            show_disabled=True,
            key="choice",
        ),
    ),
    effect=_shuanghuai_effect,
)
"""【霜怀】的一步流水线：两项（无【桃】时第 2 项置灰）→ 效果 + 相同 / 不同。"""


_CUIFENG = SkillDef(
    skill_id=CUIFENG,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # 发动：每个（别人的）回合末问一次（「你可以」⇒ 非锁定）。
        Hook(Timing.TURN_END, flow=CUIFENG_FLOW, condition=_cuifeng_condition),
        # 计数：全场打出的【杀】（簿记段，静默跑、不进任何面）。
        Hook(
            Timing.PLAY_ON_PLAY,
            handler=_cuifeng_note_play,
            condition=_cuifeng_play_condition,
            forced=True,
            bookkeeping=True,
        ),
        # 复位：新回合开始清 0。
        Hook(
            Timing.TURN_START,
            handler=_cuifeng_reset_turn,
            forced=True,
            bookkeeping=True,
        ),
        # 清账：那张【决斗】结算完就清掉渠道牌 id。
        Hook(
            Timing.RESOLVE_AFTER_END,
            handler=_cuifeng_clear,
            condition=_cuifeng_clear_condition,
            forced=True,
            bookkeeping=True,
        ),
    ),
    modifiers=(Modifier(ModifierPoint.DAMAGE_DEAL_AMOUNT, _cuifeng_damage_bonus),),
    # 每轮限两次：`round_limit_present()` 读这一位才会把 `turn_change` 落进记录流。
    per_round_limit=True,
    requirement=(
        "每轮限两次，每回合结束时，你可视为对当前回合角色使用一张伤害值+X的【决斗】"
        "（X为本回合所有人打出【杀】的次数）"
    ),
)
"""势赵云【摧锋】的完整声明（一条技能、四条钩子、一个卡牌级加伤修饰器）。"""


_SHUANGHUAI_DEF = SkillDef(
    skill_id=SHUANGHUAI,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # 「受到伤害时」= `DAMAGE_TAKE`（扣减体力前最后一个派发点）：整次伤害一起防止。
        Hook(
            Timing.DAMAGE_TAKE,
            condition=_shuanghuai_condition,
            flow=SHUANGHUAI_FLOW,
        ),
    ),
    requirement=(
        "每回合限一次，当与你距离1以内的其他角色受到伤害时，你可以选择一项："
        "1.防止此伤害；2.令其从弃牌堆中获得一张【桃】。"
        "若该角色与你上一次发动时：相同，你与其各摸一张牌；不同，你失去1点体力"
    ),
    step_requirements={
        "choice": "选择一项：防止此伤害 / 令其从弃牌堆中获得一张【桃】",
    },
    # 首步是选项步（闭集恒非空）⇒ 清单渲得出（`shapes.md` §4 的准入表"选项步"）。
    preactivated=True,
)
"""【霜怀】：`DAMAGE_TAKE` 钩子 + 一步选项 + 手写收尾（各摸一张 / 失 1 点体力）。"""


SHI_HUANJIE = "shi_huanjie"
"""势桓阶（兵势篇-节包）的武将 id。"""

GONGMO = hero_skill_id(SHI_HUANJIE, "gongmou")
"""势桓阶【共谋】的全限定技能 id。"""

ZHENGSHUO = hero_skill_id(SHI_HUANJIE, "zhengshuo")
"""势桓阶【正朔】的全限定技能 id。"""

_WOLONG_KANPO = hero_skill_id("wolong_zhugeliang", "kanpo")
"""【共谋】授予目标的【看破】：复用标·卧龙诸葛的现成「使用」版（用户 2026-12-23 裁定）。"""

_GONGMO_REQUIREMENT = (
    "准备阶段，你可以与一名其他角色交换手牌，然后你获得技能“奇策”且其获得技能“看破”"
    "直至本回合结束"
)
"""【共谋】的牌面（逐字；行末句号不进 requirement）。"""

_GONGMO_SWAPPED_KEY = "gongmo_swapped"
"""帧私有：交换已经走完（交换的扣置 / 获得段可能挂起，重入不重复交换）。"""


def _gongmo_condition(host: Any, frame: Any) -> bool:
    """只有自己的准备阶段、且场上有其他存活角色时才问「是否发动」。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    return bool(_other_alive_seats(host.state, int(owner)))


def _gongmo_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """目标池 = 任意其他存活角色（含空手牌；用户 2026-12-23 裁定）。"""
    del frame, chosen
    return _other_alive_seats(state, owner)


def _gongmo_effect(host: Any, frame: Any, answers: Any) -> Any:
    """提交点：交换整副手牌 → 自己获得☆奇策、目标获得【看破】直至本回合结束。"""
    owner = int(frame.data.get("skill_owner", frame.data["source"]))
    seats = answers.get("seat") or ()
    if not seats:
        return None
    target = int(tuple(seats)[0])
    if not frame.data.get(_GONGMO_SWAPPED_KEY):
        control = host.exchange_hands(frame, owner, target, actor=owner)
        if control == "stay":
            return "stay"
        frame.data[_GONGMO_SWAPPED_KEY] = True
    # 局部 import：本模块先于 qice 被 catalog 的末尾 import 拉起，模块级导入 qice 会绕回
    # 半初始化的导入链（与 `xunyou_skill_definitions` 同一条止损）。
    from .qice import SHI_HUANJIE_QICE

    # 两条都走「获得」来源并登记本回合末到期；双死 / 已死由 grant_skill 自己挡下。
    host.grant_skill(owner, SHI_HUANJIE_QICE, frame=frame, until_turn_end=True)
    host.grant_skill(target, _WOLONG_KANPO, frame=frame, until_turn_end=True)
    return None


GONGMO_FLOW = SkillFlow(
    name="gongmou",
    steps=(
        PickSeats(
            lo=1,
            hi=1,
            pool=_gongmo_targets,
            optional=False,
            key="seat",
        ),
    ),
    effect=_gongmo_effect,
)
"""【共谋】的一步流水线：从准备阶段的「是否发动」进入 → 选一名其他存活角色。"""

_GONGMO_DEF = SkillDef(
    skill_id=GONGMO,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.PHASE_PREPARE,
            flow=GONGMO_FLOW,
            condition=_gongmo_condition,
        ),
    ),
    requirement=_GONGMO_REQUIREMENT,
    step_requirements={"seat": "选择一名其他角色交换手牌"},
)
"""【共谋】：准备阶段钩子 + 一步座位 + 手写交换与回合末到期授予。"""


_ZHENGSHUO_REQUIREMENT = (
    "限定技，出牌阶段，你可以令所有角色弃置所有手牌并洗牌，然后所有角色各摸四张牌"
)
"""【正朔】的牌面（逐字；行末句号不进 requirement）。"""

_ZHENGSHUO_ORDER_KEY = "zhengshuo_order"
"""帧私有：从当前回合角色起的座位序（结算内定格，重入不重排）。"""

_ZHENGSHUO_DISCARDED_KEY = "zhengshuo_discarded"
"""帧私有：已经处理过「弃置所有手牌」的座位（搬牌挂起后按这个集合续跑）。"""

_ZHENGSHUO_SHUFFLED_KEY = "zhengshuo_shuffled"
"""帧私有：系统洗牌已经落过（只洗一次）。"""

_ZHENGSHUO_DRAWN_KEY = "zhengshuo_drawn"
"""帧私有：已经摸过四张的座位（`draw_for_hand` 挂起后不重摸）。"""


def _zhengshuo_offers(state: GameState, ctx: Any, current: Any) -> Any:
    """出牌阶段候选：一条骨架（整局已用由 A 族的 `_limited_offers` 在外面挡）。"""
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _zhengshuo_order(state: GameState, owner: int) -> tuple[int, ...]:
    """从当前回合角色起的座位序（座位环；没有当前回合时退回技能持有者）。"""
    seats = [player.seat for player in state.players]
    if not seats:
        return ()
    start = state.turn_seat if state.turn_seat is not None else owner
    if start not in seats:
        start = owner
    if start not in seats:
        return tuple(seats)
    index = seats.index(start)
    return tuple(seats[index:] + seats[:index])


def _zhengshuo_effect(host: Any, frame: Any, answers: Any) -> Any:
    """提交点：逐座弃光手牌 → 系统洗牌（弃牌堆并入 + 整副洗混）→ 逐座摸四张。"""
    del answers
    state = host.state
    owner = int(frame.data["source"])
    order = frame.data.get(_ZHENGSHUO_ORDER_KEY)
    if order is None:
        order = _zhengshuo_order(state, owner)
        frame.data[_ZHENGSHUO_ORDER_KEY] = order

    # ---- 段 1：所有角色弃置所有手牌（装备区 / 判定区不动） -----------------------
    discarded = tuple(frame.data.get(_ZHENGSHUO_DISCARDED_KEY, ()))
    for seat in order:
        if seat in discarded:
            continue
        if not state.player(seat).alive:
            discarded = (*discarded, seat)
            frame.data[_ZHENGSHUO_DISCARDED_KEY] = discarded
            continue
        cards = tuple(state.player(seat).hand)
        if not cards:
            discarded = (*discarded, seat)
            frame.data[_ZHENGSHUO_DISCARDED_KEY] = discarded
            continue
        # 游标先落：搬牌已搬完、只是 MOVE_AFTER 钩子挂起时，重入不重复弃。
        discarded = (*discarded, seat)
        frame.data[_ZHENGSHUO_DISCARDED_KEY] = discarded
        control = host.move_in_frame(
            frame,
            state.refs(cards),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=seat,
            actor=owner,
        )
        if control == "stay":
            return "stay"
        if host.finished:
            return None

    # ---- 段 2：系统洗牌（一次整副牌堆置换；弃牌堆全部并入） ---------------------
    if not frame.data.get(_ZHENGSHUO_SHUFFLED_KEY):
        host.system_shuffle(frame)
        frame.data[_ZHENGSHUO_SHUFFLED_KEY] = True

    # ---- 段 3：所有存活角色各摸四张 ---------------------------------------------
    drawn = tuple(frame.data.get(_ZHENGSHUO_DRAWN_KEY, ()))
    for seat in order:
        if seat in drawn:
            continue
        drawn = (*drawn, seat)
        frame.data[_ZHENGSHUO_DRAWN_KEY] = drawn
        if not state.player(seat).alive:
            continue
        control = host.draw_for_hand(frame, seat, 4)
        if control == "stay":
            return "stay"
        if control is False:
            return None  # 两堆皆空：既有「短摸即平局」口径
        if host.finished:
            return None
    return None


ZHENGSHUO_FLOW = SkillFlow(
    name="zhengshuo",
    steps=(),
    effect=_zhengshuo_effect,
)
"""【正朔】的零步流水线：点技能按钮即提交，逐座弃牌 / 系统洗牌 / 逐座摸牌全住 effect。"""

_ZHENGSHUO_DECL = ActiveSkill(
    SHI_HUANJIE,
    "zhengshuo",
    _zhengshuo_offers,
    flow=ZHENGSHUO_FLOW,
    skill_type=SkillType.LIMITED,
    requirement=_ZHENGSHUO_REQUIREMENT,
)
"""【正朔】的 A 族声明（限定技；零步流水线 + 手写段机）。"""

_ZHENGSHUO_DEF = SkillDef(
    skill_id=ZHENGSHUO,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.LIMITED,
    modifiers=(
        Modifier(
            ModifierPoint.CANDIDATES,
            _limited_offers(_ZHENGSHUO_DECL, _zhengshuo_offers),
        ),
    ),
    requirement=_ZHENGSHUO_REQUIREMENT,
    flow=ZHENGSHUO_FLOW,
)
"""【正朔】的 ``SkillDef``（A 族声明住本模块；整局已用门由 `_limited_offers` 包在外面）。"""

ZHENGSHUO_ACTIVATION = _activation_handler(_ZHENGSHUO_DECL)
"""【正朔】的发动回调（由 ``catalog.py`` 末尾登记进 ``ACTIVATIONS``）。"""


def bingshi_jie_skill_definitions() -> tuple[SkillDef, ...]:
    """兵势篇-节包的技能定义（摧锋 / 霜怀 / 共谋 / 正朔 / ☆奇策）。

    ☆【奇策】的声明与流水线住 :mod:`sgs.skills.qice`（与荀攸同文对）；这里只并同一条
    定义。**局部 import**：`catalog` 末尾先导入本模块、再导入 `qice`，模块级导入 `qice`
    会绕回半初始化的声明链。势桓阶的【共谋】只按全限定 id 授予它，故 qice 需在 CATALOG
    里有一条定义。
    """
    from .qice import SHI_HUANJIE_QICE_DEF

    return (
        _CUIFENG,
        _SHUANGHUAI_DEF,
        _GONGMO_DEF,
        _ZHENGSHUO_DEF,
        SHI_HUANJIE_QICE_DEF,
    )

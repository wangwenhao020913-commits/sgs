r"""出牌阶段**主动技**（A 族）的候选与发动（票 04；W6 收口）。

A 族与其他族的形态差别只有一处：它的候选**不是某张牌的**使用 / 打出，而是**技能本身**
作为出牌阶段空闲时间点的一个行动（票 04 §要做什么 1）。W4-1 起主动技都已是
**骨架候选 + 步骤流水线**，候选与载荷只有一份声明：

- **候选**：每条技能一个 ``Modifier(ModifierPoint.CANDIDATES, …)``，只在
  ``CandidateScope.PLAY`` 的**整段追加**里生效（与 H 族的虚拟牌同一姿态）。候选恒为
  一条 ``ActivateSkill(skill_id=…)`` **骨架**（``picks == ()``、``choices == ()``）：
  给哪些牌 / 选哪名角色由该技能的 :class:`SkillFlow` 在**发动之后**逐步询问
  （``PickCards`` / ``PickSeats`` / ``PickOption`` …），候选数因此与手牌数 / 目标数无关。
  **付不起 / 没有合法目标 ⇒ 一个候选都不造**（`available` 判据在派发前挡掉）。
- **清单 / 预发动**：六条都 ``preactivated=True``（W4-2）——出牌阶段可用性只由
  ``PlayPhaseQuery.preactivations`` 的清单表达，骨架不再进 ``legal_actions``；
  确认 = 一个**复合动作**（W4-1），校验器与步骤声明同源。
- **发动**：引擎收到 ``ActivateSkill`` 后压一个 ``FrameKind.SKILL`` 帧，步骤表按
  ``skill_id`` 查 :data:`ACTIVATIONS` 通用派发（:func:`activate_skill`）。回调签名与
  ``OPS`` 相同（``(host, frame) -> Control``），故提问让出控制权、压子帧都能自然沿用
  既有的帧内游标范式（票 19 §8）。
- **每阶段限一次**：per-instance ``state.skill_state`` 的**位标记**（:data:`_USED`），
  由 :func:`_activation_handler` 在**流水线提交点**现算并落位（不在装配处烘死）；
  复位走 :func:`sgs.skills.reset_phase_skill_state`（引擎在 ``PHASE_PLAY_START`` 调用）。
  【仁德】是例外：规则 976 没有"出牌阶段限一次"，
  ``RENDE_FLOW.once_per_phase=False`` ⇒ 一个 `_USED` 位都不落。

**候选上界**：``CANDIDATE_CAP`` 仍是 fuzz 的候选数上界（``tests/test_fuzz.py``）；
旧的两维枚举 / 顺序多轮付成本路径（按 design.md §7 Q4 曾"先留、之后再清"）已在
W6-06a 删除，本族不再有降级分支。

**苦肉**（M6 票 03 起真登记）：§九 L1031 的标准版没有"出牌阶段限一次"、也不弃牌，
故它是**裸发动**（``ActivateSkill`` 载荷可全空：``picks == ()``、``choices == ()``）
+ ``once_per_phase=False``（同一阶段可反复发动）。"失去体力"压 ``LIFE_DECREASE`` 帧走
唯一的体力写入点（**不**压 DAMAGE 帧——失去体力不是受到伤害），该帧自带濒死插入；
摸两张在子帧出栈后执行，故濒死救回之后才摸（"然后"）。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from sgs.data import (
    CardTagClear,
    CardTagType,
    Category,
    ChargeDecl,
    Color,
    Gender,
    Kingdom,
    SkillType,
    Suit,
    card_category,
    color_of_suit,
    hero_by_id,
    hero_card_skill_ids,
    hero_skill_id,
    hero_skill_names,
)
from sgs.effects import (
    CARD_BEHAVIORS,
    CandidateScope,
    CarrierKind,
    DamageNature,
    Modifier,
    ModifierContext,
    ModifierPoint,
    DODGE_RESPONSE_CARD,
    PEACH_RESPONSE_CARD,
    SLASH_FAMILY_KEY,
    behavior_for,
    check_count,
    check_targets,
    check_usable,
    distance,
    forced_use_targets,
    is_own_play_phase,
    is_slash,
    locate,
    needs_designation,
    place_on_deck,
    satisfies_required,
    Supply,
    targets_within_attack_range,
    TargetCount,
    UseContext,
)
from sgs.resolution import Control, Tag, add_tag
from sgs.state import (
    ActivateSkill,
    CardRef,
    CardTag,
    FrameKind,
    GameState,
    MoveReason,
    NamedCardRequest,
    PINDIAN_CARDS_KEY,
    PINDIAN_RESULTS_KEY,
    Pass,
    Reforge,
    RespondMode,
    SEALED_SLOT_IDS,
    SEALED_ZONE_JUDGE,
    SelectionSpec,
    Slot,
    SlotKind,
    UseCard,
    WindowCause,
    Zone,
    ZoneRef,
    alive_seats,
    order_targets,
    seats_from,
    zone_sealed,
)
from sgs.timing import Timing

from .catalog import (
    MATCH_ACTOR_KEY,
    MATCH_OWNER_KEY,
    SKILL_JUDGMENT_CARD_KEY,
    judgment_terminated,
    awakening_skill_awakened,
    BadgeKind,
    HeroSkillDecl,
    Hook,
    ProviderWindows,
    SkillDef,
    _GIVEN_TO_SHIFT,
    RUNNING_SKILL_KEY,
    _HUANGTIAN_SHIFT,
    _ZHIBA_SHIFT,
    _PHASE_USE_MASK,
    _PHASE_USE_SHIFT,
    _QIANXUN_COST_MASK,
    _QIANXUN_COST_SHIFT,
    _QIANXUN_EFFECT_MASK,
    _QIANXUN_EFFECT_SHIFT,
    _QIANXUN_WINDOW,
    _RUNWEI_EXTRA,
    _RUNWEI_LAST_GAIN_MASK,
    _RUNWEI_LAST_GAIN_SHIFT,
    _RUNWEI_LOST_MASK,
    _RUNWEI_LOST_SHIFT,
    _USED_SECOND,
    _move_by_source,
    charge_capability,
    instance_key,
    limited_skill_used,
    mark_limited_skill_used,
    mark_round_skill_used,
    mark_skill_used_this_turn,
    resolve_instances,
    round_skill_uses,
    same_kingdom,
    skill_used_this_turn,
)
from .virtual import pure_virtual_card, transformed_card, virtual_dodge

# 界沮授移动版【渐营】①（yijiang-2014-round2 票 01 / W3）：牌面与 `hero.jushou.jianying`
# **逐字同句** ⇒ 直接复用那一份条件与零步流水线（**同一对象**，裁定票 06 的 §W3 API）。
# 这个跨族 import 的顺序是安全的：`catalog.py` 末尾先导入本模块、由本模块拉起
# `use_after`，而 `use_after` 只反向依赖 `catalog` **末尾 import 之前**就已定义的声明面
# （`SkillDef` / `Hook` / `MATCH_OWNER_KEY`…），**不**依赖本模块 ⇒ 不会绕回半初始化的
# `active`。唯一的代价是 `use_after` 的模块体比 `catalog` 的末尾 import 早一步跑完。
from .use_after import JIANYING_FLOW, _jianying_condition

# 兵势篇-节包·势赵云【武翊】④（bingshi-jie 票 01）：手牌数回填的触发判据读"这次移动对我
# 算不算获得 / 失去手牌"——那是 :mod:`sgs.skills.move_after` 的**唯一**判据（票 24 的口径），
# 不在技能里抄第二份。import 方向与上面 `use_after` 那一行同姿态：`move_after` 只反向依赖
# `catalog` 末尾 import 之前就已定义的声明面，不依赖本模块 ⇒ 不回环。
from .move_after import gains_card, hand_loss, loses_card, lost_cards, move_event
# 【琴音】的帧私有键（本局弃牌步实际弃置的张数）：谋姜维【挑衅】② 读同一份计数
# （`PHASE_DISCARD_END` 的阶段体帧上由 `_phase_discard_end` 并进）。
from .phase_body import QINYIN_HAND_DISCARDS_KEY

# 兵势篇-势包·势钟会（bingshi-shi-zhonghui 票 09）：势钟会的武将 id 与三票共用的位段表住
# `hero_bingshi_shi`（10 / 11 也在那里加技能），本模块只取那一个常量。单向依赖：
# `hero_bingshi_shi` 只 import `catalog` 的声明面，不 import 本模块。
from .hero_bingshi_shi import SHI_ZHONGHUI
# 兵势篇-奇包·势邓艾（bingshi-qi-dengai 票 01）：【屯田】的 A 族声明住本模块；武将 id /
# 「伤害类卡牌」判据住 `hero_bingshi_qi`（单向依赖：那边只 import `catalog` 的声明面）。
from .hero_bingshi_qi import SHI_DENGAI, is_non_damage_card

# 一将成名-2012·钟会 / 界钟会（yijiang-2012-zhonghui 票 01 / 02）：☆【排异】是 A 族声明，
# 只能住本模块；「权」的 id 与区键由 `hero_yijiang_2012` 一处定义（**单向**依赖：那边不 import
# 本模块，故不绕回半初始化的 `active`——与上面 `use_after` / `move_after` 两行同姿态）。
#
# 神话再临-山包·邓艾 ☆【急袭】（shan-dengai 票 01）：同一条纪律——A 族声明住本模块，
# 「田」的 id / 区键 / 读取口由 `hero_shan` 一处定义（那边不 import 本模块）。
from .hero_shan import (
    DENGAI,
    DENGAI_JIXI,
    DENGAI_TUNTIAN,
    JIE_DENGAI,
    JIE_DENGAI_JIXI,
    JIE_DENGAI_TUNTIAN,
    JIE_SUNCE_HUNZI,
    SUNCE_HUNZI,
    dengai_tian_ids,
    dengai_tian_zone_key,
)
from .hero_yijiang_2012 import (
    JIE_ZHONGHUI_PAIYI,
    JIE_ZHONGHUI_QUANJI,
    ZHONGHUI_PAIYI,
    ZHONGHUI_QUANJI,
    quanji_zone_key,
)

__all__ = [
    "ACTIVATIONS",
    "ACTIVE_SKILLS",
    "CANDIDATE_CAP",
    "SHEJIAN",
    "SHI_ZHONGHUI",
    "SHI_DENGAI",
    "SIZI",
    "TUNTIAN",
    "sizi_window",
    "shejian_provider",
    "DIMENG",
    "DIMENG_FLOW",
    "DINGPIN",
    "DINGPIN_FLOW",
    "SHENXING",
    "SHENXING_FLOW",
    "JIE_LIJIAN",
    "JIE_LIJIAN_FLOW",
    "JIE_JIANYING",
    "JIE_JIANYING_FLOW",
    "LIMU",
    "LIMU_FLOW",
    # sp8-luzhi 票 01：鲁芝【卫境】（主动档 A 族流水线 + 五扇窗口的提供者）。
    "WEIJING",
    "WEIJING_FLOW",
    "WEIJING_PROVIDER_WINDOWS",
    "weijing_provider",
    "POXI_CARDS",
    "POXI_FLOW",
    # 孙策【制霸】（shanbao-sunce 票 01）：声明 / 流水线 / 两问的选项 id。
    "JIE_SUNCE_ZHIBA",
    "SUNCE_ZHIBA",
    "ZHIBA_FLOW",
    "ZHIBA_GAIN_OPTION",
    "ZHIBA_REFUSE_OPTION",
    "ZHIBA_REQUIREMENT",
    # 始计篇-严包·神姜维【星魂】（shiji-yan-shenjiangwei 票 01）：声明 / 两行规格 / 流水线。
    "XINGHUN",
    "XINGHUN_FLOW",
    "XINGHUN_SWAP",
    "ActiveSkill",
    "Arrange",
    "PickCards",
    "PickOption",
    "PickProvide",
    "PickSeats",
    "SkillFlow",
    "activate_skill",
    "active_skill_definitions",
    "register_activation",
    "run_flow",
]

CANDIDATE_CAP = 128
"""单次询问候选数的组合上界（票 04 §要做什么 3 / `spec.md` §机制面的统一约定）。

A 族迁到骨架候选后没有降级路径，故这个常量只剩**候选数审计**这一个读取方：
``tests/test_fuzz.py`` 断言任一技能 / 非技能候选组 ≤ 128。W6-06a 删除两维降级原语时
**保留**它（fuzz 上界，不是旧路径的残留）。
"""

_USED = 1
"""per-instance 阶段位：本出牌阶段已经发动过（候选生成期据此挡掉）。"""
_RECOVERED = 2
"""per-instance 阶段位：【仁德】本阶段那次"累计达到第 2 张"的回复**已经发生过**（每阶段至多一次）。"""
_GAVE_ANY = 4
"""per-instance 阶段位：【仁德】本阶段**已经给过 ≥1 张**。

规则 976 判的是**本阶段累计**给出的张数是否首次达到 2，不是单次发动的张数（见
:func:`_rende_recover`）。每次发动至少给 1 张（`lo=1`），所以"本阶段是否已给过 ≥1 张"
这一位就够推出"这次会把累计推过 2"。
"""

_SUIT_OPTIONS: tuple[str, ...] = tuple(suit.value for suit in Suit)
"""【反间】让目标选的四种花色；取值序 = :class:`~sgs.data.Suit` 的枚举序（确定性）。"""


# ---------------------------------------------------------------------------
# per-instance 阶段状态：位标记（候选生成期与发动回调共用）
# ---------------------------------------------------------------------------


def _skill_key(state: GameState, owner: int, skill_id: str) -> str | None:
    """``(owner, skill_id)`` 那条**存活实例**的 ``skill_state`` 键；没有则不落状态。"""
    for instance in resolve_instances(state):
        if instance.owner == owner and instance.skill_id == skill_id:
            return instance_key(instance)
    return None


def _phase_flags(state: GameState, owner: int, skill_id: str) -> int:
    """本实例当前的阶段位集合（实例不在 ⇒ ``0``，即"没用过"）。"""
    key = _skill_key(state, owner, skill_id)
    return 0 if key is None else state.skill_state.get(key, 0)


def _mark_phase(state: GameState, owner: int, skill_id: str, bit: int) -> None:
    """置一个阶段位（幂等；状态键与 ``prune_skill_state`` 的"存活实例键"同形）。"""
    key = _skill_key(state, owner, skill_id)
    if key is not None:
        state.skill_state[key] = state.skill_state.get(key, 0) | bit


# ---------------------------------------------------------------------------
# 载荷编解码与公共原语
# ---------------------------------------------------------------------------


def _other_alive_seats(state: GameState, owner: int) -> tuple[int, ...]:
    """**除发动者本人外**的存活座位（座位序）。【仁德】/【反间】的目标池同一形状。"""
    return tuple(p.seat for p in state.players if p.alive and p.seat != owner)


def _can_offer(state: GameState, ctx: ModifierContext, *, once_per_phase: bool = True) -> bool:
    """本技能此刻能不能进 PLAY 池：整段追加 + 本人 + （可选）本阶段没用过。

    ``once_per_phase=False`` 用于**没有"出牌阶段限一次"**的主动技（【仁德】：
    规则 976 只给"任意数量"、没有次数上限），它每轮出牌阶段询问都该重新进池。
    """
    if ctx.card is not None or ctx.owner != ctx.subject:
        return False
    if ctx.scope is not CandidateScope.PLAY:
        return False
    if not once_per_phase:
        return True
    return not (_phase_flags(state, ctx.owner, ctx.skill_id) & _USED)


def _move_to_discard(
    host: Any, frame: Any, card_ids: tuple[int, ...], *, owner: int, key: str
) -> Any:
    """把选中的牌按**来源区**分组弃置（一次 ``move_card`` 只能有一个来源区）。

    与【贯石斧】的成本移动是**同一个形状**，故直接复用
    :func:`~sgs.skills.catalog._move_by_source`（code-review C10 去重）：plan / done 游标、
    "内联 ``MOVE_AFTER`` 挂起时透传 ``"stay"``"的重入纪律都只有一份实现。
    这里的 ``to_zone`` 恒为弃牌堆、``reason`` 由 helper 恒取 ``DISCARD``。
    """
    return _move_by_source(
        host,
        frame,
        card_ids,
        to_zone=ZoneRef(Zone.DISCARD),
        owner=owner,
        key=key,
    )


def _push_recover(host: Any, frame: Any, *, source: int, target: int, amount: int = 1) -> None:
    """压一个 ``RECOVER`` 子帧（回复量由帧算、写体力走唯一原语；超过上限由帧夹住）。"""
    host.push_frame(
        FrameKind.RECOVER,
        {
            "source": source,
            "targets": (target,),
            "card": None,
            "use_timing": frame.data.get("use_timing"),
            "amount": amount,
        },
        timing=Timing.RECOVER_VALUE,
    )


def _push_damage(
    host: Any,
    frame: Any,
    *,
    source: int | None,
    target: int,
    amount: int = 1,
    nature: DamageNature = DamageNature.NORMAL,
) -> None:
    """压一个 ``DAMAGE`` 子帧（主动技的伤害无渠道牌，故 ``card`` / ``channel = None``）。

    ``nature``（神周瑜移动版【业炎】的加法）：火焰 / 雷电等属性伤害走行为表的同一处声明；
    缺省 ``NORMAL`` ⇒ 既有主动技的伤害帧逐字不变。``source`` 可以是 ``None``——效果结算中
    来源已阵亡时按"无伤害来源"压帧（【业炎】的用户裁定）。

    bug-batch-2026q5 票 03（用户 R3）：旧实现把渠道字段抄成外层帧上的牌（docstring 早就
    写着 ``channel = None``），于是技能伤害被下游读成"那张牌造成的"——同形的
    :func:`sgs.skills.hero_guanyu._push_damage` 已在同票改掉；两者必须逐字一致。
    """
    host.push_frame(
        FrameKind.DAMAGE,
        {
            "source": source,
            "targets": (target,),
            "card": None,
            "use_timing": frame.data.get("use_timing"),
            "target": target,
            "channel": None,
            "nature": nature,
            "chain": False,
            "amount": amount,
        },
        timing=Timing.DAMAGE_DEAL,
    )


# ---------------------------------------------------------------------------
# 通用步骤流水线：**抽到 `sgs.skills.flow`**（票 07 §1）
#
# 主动技（本模块）与被动技（`catalog` 的钩子 / 接缝）都要用这套步骤执行器，而本模块已经
# ``from .catalog import …``；流水线若留在本模块，``catalog`` 再 import 本模块就是循环。
# 故原语整体搬去 :mod:`sgs.skills.flow`（反向只依赖 ``sgs.state`` / ``sgs.timing``），
# 本模块**重导出**同一批名字：既有 import 点（``sgs.skills`` 包入口、
# ``tests/test_hero_active.py`` 的 ``active_module.PickCards`` 等）与 :data:`__all__`
# 一字不变，消费者无需改 import；私有名的包装见下方 :func:`_seat_choice` / :func:`_option_seat`。
# ---------------------------------------------------------------------------

from .flow import (  # noqa: F401  （重导出：既有 import 点与 __all__ 不变）
    ActorRef,
    Arrange,
    FlowAnswers,
    FlowBranch,
    FlowEffect,
    FlowStep,
    PickCards,
    PickOption,
    PickProvide,
    PickSeats,
    SeatPool,
    SkillFlow,
    TwoRowArrange,
    option_seat as _option_seat,
    run_flow,
    seat_choice as _seat_choice,
)

def _limited_offers(
    skill: "ActiveSkill", offers: Callable[[GameState, ModifierContext, Any], Any]
) -> Callable[[GameState, ModifierContext, Any], Any]:
    """限定技的**候选闸**（韬·刘备【义起】）：整局已用之后不再产出候选。

    被动侧的同一条门在 :func:`~sgs.skills.catalog._dispatch`（"限定技整局一次 ⇒ 不再产出
    候选、不再发是否发动询问"）；主动侧没有派发环，故在声明装配处包一层。
    **按类型判断，不按技能名**：非限定技原样返回同一个回调（零额外开销、零行为变化）。
    """
    if skill.skill_type is not SkillType.LIMITED:
        return offers

    def guarded(state: GameState, ctx: ModifierContext, current: Any) -> Any:
        if limited_skill_used(state, ctx.owner, skill.skill_id):
            return current
        return offers(state, ctx, current)

    return guarded


def _activation_handler(skill: ActiveSkill) -> ActivationHandler:
    """一条声明的发动回调：手写回调原样取用，声明式流水线在这里**现建闭包**。

    ``on_commit``（票 07）**在每次调用时现算**：主动技的"出牌阶段限一次"落在
    ``(skill_owner, skill_id)`` 那条实例的 ``_USED`` 位，``owner`` 读的是**本次 SKILL 帧**
    的 ``source`` —— 在装配 :class:`ActiveSkill` 那一处就把 owner / skill_id 烘死是错的。
    （票 12 §4：旧实现由 ``flow.flow_handler`` 这个通用工厂派生，但它拿不到帧、做不了这件事，
    已删；本函数是**唯一**落点。）
    ``once_per_phase=False`` 的技能（【仁德】）照样不落位。
    """
    if skill.flow is not None:
        fallback = skill.flow
        resolver = skill.flow_resolver
        limited = skill.skill_type is SkillType.LIMITED

        def handler(host: Any, frame: Any) -> Any:
            # 按**持有者状态**现算（qunying 票 10）：代价与效果是两个事件，同一条技能的两套
            # 清单由声明自己的解析器回答此刻是哪一份。没有解析器的技能一字不改地跑静态那份。
            if resolver is not None:
                flow = resolver(host.state, int(frame.data["source"]))
                if flow is None:
                    raise RuntimeError(
                        f"技能 {skill.skill_id!r} 的 flow_resolver 在可发动的帧上返回了 None"
                        "（候选闸与解析器必须对「此刻有没有流水线」给出同一答案）"
                    )
            else:
                flow = fallback

            def commit() -> None:
                if flow.once_per_phase:
                    _mark_phase(
                        host.state, frame.data["source"], frame.data["skill_id"], _USED
                    )
                if limited:
                    # 限定技的"整局已用"位（与被动侧执行完落位同一时机）。它**不随**
                    # ``once_per_phase`` 开关：一次性与一次性是两条轴（【义起】只整局一次，
                    # 不需要阶段位）。
                    mark_limited_skill_used(
                        host.state, frame.data["source"], frame.data["skill_id"]
                    )

            return run_flow(
                host,
                frame,
                flow,
                on_commit=commit if (flow.once_per_phase or limited) else None,
            )

        return handler
    assert skill.activate is not None  # __post_init__ 已保证恰有其一
    return skill.activate


# ---------------------------------------------------------------------------
# 孙权【制衡】：弃任意张（手牌 + 装备区）→ 摸等量
#
# 票 04：本技能是 :class:`SkillFlow` **只有一步**的第一个实例（票 01/02/03 都是两步）：
# ``PickCards(HAND ∪ EQUIP, 1, None)`` → 弃置那几张、摸等量。旧的 2ⁿ 全枚举
# （手牌 8 张约 255 条候选）随之删除；"任意张"的上下限由步骤声明表达：
# 下限 ``lo=1``（0 张不是合法提交）、上限 ``hi=None``（= 全部可选牌，执行器解析）。
# ---------------------------------------------------------------------------


def _zhiheng_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    if not _can_offer(state, ctx):
        return current
    player = state.player(ctx.subject)
    if not player.hand and not player.equip:
        return current
    # 票 04：候选**恒为一条骨架**（与【离间】/【青囊】/【结姻】同姿态），不再烘 2ⁿ 个子集。
    # 弃哪几张改由发动后的步骤流水线问 ⇒ 候选数与手牌数、装备数无关。
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _zhiheng_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：按来源区弃置选中的牌，再摸**等量**的牌（``_USED`` 已由执行器落位）。"""
    owner = frame.data["source"]
    cards = answers["card"]
    assert isinstance(cards, tuple)
    if _move_to_discard(host, frame, cards, owner=owner, key="zhiheng:cost") == "stay":
        return "stay"
    host.draw_for_hand(frame, owner, len(cards))
    return None


ZHIHENG_FLOW = SkillFlow(
    name="zhiheng",
    steps=(PickCards(zones=(Zone.HAND, Zone.EQUIP), lo=1, hi=None, key="card"),),
    effect=_zhiheng_effect,
)
"""【制衡】的单步流水线：弃任意张（手牌 ∪ 装备区、非空）→ 摸等量（票 04）。"""


# ---------------------------------------------------------------------------
# 界孙权【制衡】（M6 票 17）：与标准版同一条单步流水线，另加"弃光所有手牌多摸一张"
#
# §十九 L2137–L2139：
#
#     制衡：出牌阶段限一次，你可以弃置任意张牌，然后摸等量的牌（若你以此法弃置了所有
#           的手牌，则多摸一张牌）。
#
# 差异只有"多摸一张"这一句，故**复用** :data:`ZHIHENG_FLOW` 的步骤声明，只在提交点里
# 换一个效果体（弃牌三态与重入纪律仍是 :func:`_move_to_discard` 那一份）。
#
# "弃置了所有的手牌"的判据（本票裁定，`## Answer` 记录）：选中的牌**包含了发动时的全部
# 手牌**（因此弃完之后手牌为空）。发动时本来就没有手牌（只弃装备区）不额外摸——牌面写的是
# "弃置了所有的手牌"，没有手牌时不存在"以此法弃置"这件事。
# ---------------------------------------------------------------------------

JIE_ZHIHENG = hero_skill_id("jie_sunquan", "zhiheng")
"""界孙权【制衡】的全限定技能 id（§十九 L2137–L2139）。"""

_JIE_ZHIHENG_HAND_KEY = "jie_zhiheng_hand"
"""帧私有：发动时的手牌快照（重入时据此判"是否弃光了所有手牌"，不重算）。"""

_JIE_ZHIHENG_DRAW_KEY = "jie_zhiheng_draw"
"""帧私有：本次摸牌数（重入时不再重算，也保证只摸一次）。"""


def _jie_zhiheng_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：先记"是否弃光所有手牌"→ 按来源区弃置 → 摸等量（+1）。"""
    owner = frame.data["source"]
    cards = answers["card"]
    assert isinstance(cards, tuple)
    if _JIE_ZHIHENG_DRAW_KEY not in frame.data:
        hand = tuple(host.state.player(owner).hand)
        frame.data[_JIE_ZHIHENG_HAND_KEY] = hand
        extra = 1 if hand and set(hand) <= set(cards) else 0
        frame.data[_JIE_ZHIHENG_DRAW_KEY] = len(cards) + extra
    if _move_to_discard(host, frame, cards, owner=owner, key="jie_zhiheng:cost") == "stay":
        return "stay"
    host.draw_for_hand(frame, owner, int(frame.data[_JIE_ZHIHENG_DRAW_KEY]))
    return None


JIE_ZHIHENG_FLOW = SkillFlow(
    name="jie_zhiheng",
    steps=(PickCards(zones=(Zone.HAND, Zone.EQUIP), lo=1, hi=None, key="card"),),
    effect=_jie_zhiheng_effect,
)
"""界【制衡】的单步流水线：弃任意张（手牌 ∪ 装备区）→ 摸等量、弃光手牌则多摸一张。"""


# ---------------------------------------------------------------------------
# 刘备【仁德】：给任意张手牌 → 一名其他角色；本阶段首次给到第 2 张回复 1 点
#
# 票 05：本技能是 :class:`SkillFlow` 的第四个消费者，也是**唯一一条没有"出牌阶段限一次"**
# 的（规则 976）⇒ 流水线传 ``once_per_phase=False``，`_USED` 一个位都不落，取消后同一
# 阶段立刻可再发动。旧形状按用户裁定不设组合闸（非空手牌子集 × 目标全枚举，手牌 8 张
# 约 1800 条候选），换来的是"点座位即提交、没有确认步"的交互；票 05 换成骨架候选 +
# 两步询问，交互随之变成**选任意张手牌 → 点一名其他角色 → 确认**（用户已知情并接受）。
# ---------------------------------------------------------------------------


def _rende_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """【仁德】的可选目标：其他存活角色（座位序；``chosen`` 对单选无意义）。

    池为空 ⇒ 候选根本不产出（:func:`_rende_offers`），不会发出没有候选的询问。
    """
    del frame, chosen
    return _other_alive_seats(state, owner)


def _rende_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    hand = tuple(state.player(ctx.subject).hand)
    if not hand or not _rende_targets(state, None, ctx.subject, ()):
        return current
    # 票 05：候选**恒为一条骨架**（与【离间】/【青囊】/【结姻】/【制衡】同姿态），
    # 给哪几张、给谁改由发动后的步骤流水线问 ⇒ 候选数与手牌数、目标数无关。
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _give(
    host: Any, frame: Any, owner: int, target: int, card_ids: tuple[int, ...], *, key: str
) -> Any:
    """把 ``card_ids`` 从发动者手牌交给目标（``PUT`` 进目标手牌、归属 = 目标）。

    与 :func:`_move_to_discard` 同姿态：内联 ``MOVE_AFTER`` 挂起时透传 ``"stay"``；
    帧私有游标 ``key`` 让重入不把同一次交给做第二遍。
    """
    if not card_ids:
        return None
    done_key = f"{key}:done"
    if frame.data.get(done_key):
        return None
    frame.data[done_key] = True
    return host.move_in_frame(
        frame,
        host.state.refs(card_ids),
        to_zone=ZoneRef(Zone.HAND, target),
        reason=MoveReason.PUT,
        owner=target,
        actor=owner,
    )


def _rende_recover(
    host: Any, frame: Any, owner: int, skill_id: str, given: int
) -> bool:
    """本次交出 ``given`` 张后，**本阶段累计**是否**首次**达到 2 张；返回是否压了回复帧。

    规则 976 的口径是**累计**（"若你于此阶段内给出的牌首次达到两张"），不是单次发动的张数：

    - 给 1 张、再给 1 张 ⇒ **第二次**发动时累计到 2 ⇒ 回血；
    - 给 1 张、再给 3 张 ⇒ 同样是**第二次**发动时累计跨过 2 ⇒ 回血；
    - 一次给 2 张 ⇒ 当次回血；
    - 累计达到 2 之后，本阶段再给多少都不算"首次" ⇒ 每阶段**至多回一次**。

    判据只用两个阶段位：``_RECOVERED``（回过没有）与 ``_GAVE_ANY``（本阶段是否已给过 ≥1 张）。
    每次发动至少给 1 张（`lo=1`），故读这两个位就够，不必把累计张数存进状态。
    """
    state = host.state
    flags = _phase_flags(state, owner, skill_id)
    healed = bool(flags & _RECOVERED)
    # 这次确实交出去了（无论回不回血）：先落位，供**下一次**发动判断累计。
    _mark_phase(state, owner, skill_id, _GAVE_ANY)
    if healed or given < 1:
        return False
    if given < 2 and not (flags & _GAVE_ANY):
        return False
    _mark_phase(state, owner, skill_id, _RECOVERED)
    _push_recover(host, frame, source=owner, target=owner)
    return True


def _rende_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：把选中的手牌一次性交给目标；**本阶段累计**首次达到 2 张时回复 1 点。

    **不置 ``_USED``**：执行器按 ``once_per_phase=False`` 跳过它（规则 976 没有
    "出牌阶段限一次"）；本阶段只按 :func:`_rende_recover` 落 ``_GAVE_ANY`` / ``_RECOVERED``。
    """
    owner = frame.data["source"]
    skill_id = frame.data["skill_id"]
    seats = answers["seat"]
    cards = answers["card"]
    assert isinstance(seats, tuple) and isinstance(cards, tuple)
    target = int(seats[0])
    if _give(host, frame, owner, target, cards, key="rende:cost") == "stay":
        return "stay"
    _rende_recover(host, frame, owner, skill_id, len(cards))
    return None


RENDE_FLOW = SkillFlow(
    name="rende",
    steps=(
        PickCards(zones=(Zone.HAND,), lo=1, hi=None, key="card"),
        PickSeats(lo=1, hi=1, pool=_rende_targets, key="seat"),
    ),
    effect=_rende_effect,
    once_per_phase=False,
)
"""【仁德】的两步流水线：给任意张手牌 → 一名其他角色（**无出牌阶段限一次**，票 05）。"""


# ---------------------------------------------------------------------------
# 界刘备【仁德】（M6 票 16）：出牌阶段**每名角色限一次**；本阶段第二张换一次"视为使用
# 一张基本牌"
#
# §十九 L2075–L2077：
#
#     仁德：出牌阶段每名角色限一次，你可以交给一名其他角色任意张手牌，若你此次给出了
#           本阶段的第二张"仁德"牌，你可以视为使用一张基本牌。
#
# 与标准【仁德】（票 05）是**两处**差异，故不复用标准版的流水线（收益不同、目标限次
# 也不同）；共用的是给牌原语 :func:`_give` 与"本阶段累计给到 2"的判据形状：
#
# - **每名角色限一次**：每位其他角色本阶段只能被你仁德一次。座位位段住 ``skill_state``
#   的 :data:`~sgs.skills.catalog._GIVEN_TO_MASK`（作用域 = 本出牌阶段，与 A 族阶段位
#   同一个复位点），故不需要新的状态字段；
# - **本阶段第二张 ⇒ 视为使用一张基本牌**：不再回复体力（标准版才是回复）。累计口径与
#   标准版一致（"首次达到 2"：给 1 张再给 1 张、或一次给 ≥2 张），每阶段至多一次；
# - **"一张基本牌"的牌型 / 目标限制**（本票裁定，`06`（§5「程序化约定与偏离一手」））：只有**此刻走得通完整使用
#   规则**的基本牌才进候选——【杀】（次数未满且有合法目标）、【桃】（仅自己且已受伤）、
#   【酒】（仅自己且本回合未用过）；【闪】不是可在出牌阶段"使用"的牌，故不在列。牌型
#   清单用既有的 :func:`~sgs.effects.check_count` / :func:`~sgs.effects.check_targets`
#   现算，与真牌候选同一条判据，不在技能里另抄一份规则。
# - **候选从牌堆现算**（bug-batch-2026q5 票 05 / 用户 R5）：上面那几张不再是手写闭集——
#   枚举本档牌堆里出现过的**全部基本牌牌名**（`card_category(...) is Category.BASIC`），
#   再过同一对现成收窄。于是军争档的火【杀】/ 雷【杀】也进候选（160 档 = 3 杀 + 桃 + 酒），
#   而牌堆里没有实体牌的牌名（108 档没有【酒】）自然不出现。目标侧按**杀族**判据分叉：
#   写死普通杀牌名会让火 / 雷杀落到"对自己"那一支（打自己）。
# ---------------------------------------------------------------------------

JIE_RENDE = hero_skill_id("jie_liubei", "rende")
"""界刘备【仁德】的全限定技能 id（§十九 L2075–L2077）。"""

_JIE_RENDE_BASIC_RANK: dict[str, int] = {"peach": 1, "wine": 2}
"""选项的**展示序**里"杀族之外"的两档（其余基本牌按牌名序排在最后）。

杀族（含火 / 雷 / 转化产品）排在最前：牌面写「一张基本牌」，而最常用的是【杀】；
【桃】/【酒】是有条件的自用牌，排后面。这里只排**显示顺序**，不筛候选。
"""

_JIE_RENDE_ASK_BASIC = "hero.jie_liubei.rende.basic"
"""手写询问位置：界【仁德】"视为使用哪一张基本牌"的 ``ask_option`` 标识。"""

_JIE_RENDE_ASK_TARGET = "hero.jie_liubei.rende.target"
"""手写询问位置：视为使用【杀】时的目标座位（``seat:N`` 选项）。"""

_JIE_RENDE_GIVEN_KEY = "jie_rende_given"
"""帧私有：这一次发动的手牌已经交给目标（续跑不重交）。"""

_JIE_RENDE_BONUS_KEY = "jie_rende_bonus"
"""帧私有：这次发动是否触发了"本阶段第二张"（续跑不重算）。"""

_JIE_RENDE_OPTION_KEY = "jie_rende_option"
"""帧私有：选中的基本牌选项（空串 = 放弃；续跑不重问）。"""

_JIE_RENDE_TARGET_KEY = "jie_rende_target"
"""帧私有：视为使用【杀】时选中的目标座位。"""

_JIE_RENDE_USED_KEY = "jie_rende_used"
"""帧私有：视为使用已经发起（续跑不重复 ``start_use``）。"""


def _gave_to(state: GameState, owner: int, skill_id: str, seat: int) -> bool:
    """``seat`` 本出牌阶段是否已经收过这条【仁德】的牌（座位位段，见
    :data:`~sgs.skills.catalog._GIVEN_TO_MASK`）。"""
    key = _skill_key(state, owner, skill_id)
    if key is None:
        return True  # 实例不在 ⇒ 记不了"已给过" ⇒ fail-closed，不产出这个目标
    return bool(state.skill_state.get(key, 0) & (1 << (_GIVEN_TO_SHIFT + seat)))


def _mark_gave_to(state: GameState, owner: int, skill_id: str, seat: int) -> None:
    """记下"本阶段已经给过 ``seat``"（位段随出牌阶段复位，见
    :data:`~sgs.skills.catalog._GIVEN_TO_MASK`）。"""
    key = _skill_key(state, owner, skill_id)
    if key is not None and 0 <= seat < 8:
        state.skill_state[key] = state.skill_state.get(key, 0) | (
            1 << (_GIVEN_TO_SHIFT + seat)
        )


def _jie_rende_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """界【仁德】的可选目标：**本阶段还没收过**的其他存活角色（座位序）。"""
    del frame, chosen
    return tuple(
        seat
        for seat in _other_alive_seats(state, owner)
        if not _gave_to(state, owner, JIE_RENDE, seat)
    )


def _jie_rende_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if not state.player(ctx.subject).hand:
        return current
    if not _jie_rende_targets(state, None, ctx.subject, ()):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _jie_rende_basic_options(state: GameState, owner: int) -> tuple[str, ...]:
    """此刻"视为使用"能用的基本牌**牌名**（bug-batch-2026q5 票 05 / 用户 R5）。

    候选**从牌堆现算**：本档牌堆里出现过的每一种**基本牌**（
    :func:`~sgs.data.card_category` ``is Category.BASIC``）各是一张选项——不再是手写的
    「杀 / 桃 / 酒」闭集（那套闭集让军争档的火【杀】/ 雷【杀】连入口都没有）。

    逐项用 :func:`~sgs.effects.check_count`（使用次数：【杀】本回合额度、【酒】每回合一次）
    与 :func:`~sgs.effects.check_targets`（目标池与目标规则：【桃】满体力 / 【杀】没有可达
    目标 / 【闪】这类 0 目标牌在出牌阶段没有目标）现算，与真牌候选同一条判据；牌堆里没有
    实体牌的牌名根本不会出现在枚举里（不凭空造一张牌堆外的牌）。

    顺序 = 杀族（含火 / 雷，按牌名序）→ 桃 → 酒 → 其余（按牌名序）：牌面写「一张基本牌」，
    最常用的是【杀】；【桃】/【酒】是有条件的自用牌，排后面。
    """

    def rank(type_id: str) -> tuple[int, str]:
        if is_slash(behavior_for(pure_virtual_card(state, type_id))):
            # 普通【杀】排在同族最前，火 / 雷按牌名序跟在后面。
            return (0, "" if type_id == "slash" else type_id)
        return (_JIE_RENDE_BASIC_RANK.get(type_id, 3), type_id)

    type_ids = {
        card.type
        for card in state.cards
        if card_category(state.pack_id, card.type) is Category.BASIC
    }
    options: list[str] = []
    for type_id in sorted(type_ids, key=rank):
        card = pure_virtual_card(state, type_id)
        if check_count(state, owner, card):
            continue
        if not check_targets(state, owner, card):
            continue
        options.append(type_id)
    return tuple(options)


def _jie_rende_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：交牌 + 记目标 +（本阶段第二张时）可视为使用一张基本牌。

    "然后"的严格次序：先给牌（可能内联派发"失去牌后"而挂起），再按累计张数决定是否
    触发基本牌，最后才问牌型 / 目标并 ``start_use``。每段一个帧私有游标：重入既不重交、
    也不重问、更不重复使用。
    """
    owner = frame.data["source"]
    skill_id = frame.data["skill_id"]
    if not frame.data.get(_JIE_RENDE_GIVEN_KEY):
        cards = answers["card"]
        seats = answers["seat"]
        assert isinstance(cards, tuple) and isinstance(seats, tuple)
        target = int(seats[0])
        if _give(host, frame, owner, target, cards, key="jie_rende:cost") == "stay":
            return "stay"
        frame.data[_JIE_RENDE_GIVEN_KEY] = True
        _mark_gave_to(host.state, owner, skill_id, target)
        flags = _phase_flags(host.state, owner, skill_id)
        _mark_phase(host.state, owner, skill_id, _GAVE_ANY)
        bonus = not (flags & _RECOVERED) and (
            len(cards) >= 2 or bool(flags & _GAVE_ANY)
        )
        if bonus:
            _mark_phase(host.state, owner, skill_id, _RECOVERED)
        frame.data[_JIE_RENDE_BONUS_KEY] = bonus
    if not frame.data.get(_JIE_RENDE_BONUS_KEY) or frame.data.get(_JIE_RENDE_USED_KEY):
        return None
    option = frame.data.get(_JIE_RENDE_OPTION_KEY)
    if option is None:
        options = _jie_rende_basic_options(host.state, owner)
        if not options:
            frame.data[_JIE_RENDE_USED_KEY] = True
            return None
        # 按钮上的**中文文案**（bug-batch-2026q5 票 05）：候选 id 现在是牌名 id（``slash`` /
        # ``fire_slash`` / …），不传 `option_texts` 前端就印 raw id。名称取虚拟牌自己的
        # ``CardRef.name``（数据表的唯一真源），不在技能里另抄一张牌名表。
        option_texts = {
            type_id: pure_virtual_card(host.state, type_id).name for type_id in options
        }
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            skill_id=_JIE_RENDE_ASK_BASIC,
            options=options,
            optional=True,
            option_texts=option_texts,
        )
        if host.suspended(answer):
            return "stay"
        option = "" if isinstance(answer, Pass) else str(answer.choice)
        frame.data[_JIE_RENDE_OPTION_KEY] = option
    if not option:
        frame.data[_JIE_RENDE_USED_KEY] = True
        return None
    type_id = str(option)
    card = pure_virtual_card(host.state, type_id)
    targets: tuple[int, ...]
    # **杀族**判据（票 05 / 用户 R5）：候选从牌堆现算之后，火【杀】/ 雷【杀】也进这一问
    # ——写死 ``type_id == "slash"`` 会让它们落到下面的"对自己"分支，**打自己**。
    if is_slash(behavior_for(card)):
        target_seat = frame.data.get(_JIE_RENDE_TARGET_KEY)
        if target_seat is None:
            pool = check_targets(host.state, owner, card)
            if not pool:
                frame.data[_JIE_RENDE_USED_KEY] = True
                return None
            answer = host.ask_option(
                frame,
                owner,
                Timing.PHASE_PLAY_IDLE,
                skill_id=_JIE_RENDE_ASK_TARGET,
                options=tuple(f"seat:{seat}" for seat in pool),
                optional=False,
            )
            if host.suspended(answer):
                return "stay"
            target_seat = int(str(answer.choice).split(":", 1)[1])
            frame.data[_JIE_RENDE_TARGET_KEY] = target_seat
        targets = (int(target_seat),)
    else:
        targets = (owner,)
    frame.data[_JIE_RENDE_USED_KEY] = True
    host.start_use(
        card,
        source=owner,
        targets=targets,
        use_timing=Timing.PHASE_PLAY_IDLE,
    )
    return None


JIE_RENDE_FLOW = SkillFlow(
    name="jie_rende",
    steps=(
        PickCards(zones=(Zone.HAND,), lo=1, hi=None, key="card"),
        PickSeats(lo=1, hi=1, pool=_jie_rende_targets, key="seat"),
    ),
    effect=_jie_rende_effect,
    once_per_phase=False,
)
"""界【仁德】的两步流水线：给任意张手牌 → **本阶段还没收过**的一名其他角色（可再发动）。"""


# ---------------------------------------------------------------------------
# 谋攻篇-知包·谋刘备【仁德】（mou-gong-zhi-mouliubei 票 01）：蓄力技（0/8）
#
# 牌面（用户 `技能.txt` 逐字；OL 现行文本）：
#
#   仁德
#     蓄力技，（0/8）①出牌阶段开始时，你获得2点“蓄力”点。
#     ②出牌阶段，你可以将任意张牌交给一名此阶段未以此法获得过牌的其他角色，然后你获得
#       等量的“蓄力”点。
#     ③每回合限一次，当你需要使用或打出基本牌时，你可以消耗2点“蓄力”点，视为使用或
#       打出之。
#
# 三条落地口径（用户 2026-12-06 签；`01-mou-liubei.md` §10 / §11）：
#
# - ②「任意张牌」= **手牌 ∪ 装备区**；「此阶段未以此法获得过牌」= 本出牌阶段
#   （出牌阶段起点复位；座位位段 = `~sgs.skills.catalog._GIVEN_TO_MASK`，与界【仁德】
#   同一份布局，不同 `skill_id` ⇒ 不同 `skill_state` 键，不撞）；
# - ③ 是**两个入口**：「需要使用 / 打出」这句措辞一定同时含**出牌阶段主动**（本族流水线
#   的第 2 档）与**被询问时的被动**（七扇"要基本牌"窗口的提供者）。两者共用同一个
#   "每回合限一次"位（`_TURN_USED`）与同一次 2 点消耗；
# - ③ 主动档的名字清单 = 6 个基本牌名按"此刻走得通完整使用规则"收窄（复用界【仁德】的
#   :func:`_jie_rende_basic_options`）：杀族 3 档 / 桃 / 酒；【闪】在出牌阶段主动使用
#   走不通 ⇒ 自然收窄掉。
# ---------------------------------------------------------------------------

RENDE_MOU = hero_skill_id("mou_liubei", "rende")
"""谋刘备【仁德】的全限定技能 id（数据面 = `heroes.mou_gong_zhi.json`）。"""

_RENDE_MOU_CHARGE = ChargeDecl(x=0, y=8, cost=2)
"""蓄力技（0/8）：初值 0 点、为座位上限贡献 8 点、③ 一次消耗 2 点（数据侧逐值对账）。"""

RENDE_MOU_MODE_GIVE = "mou_rende:give"
RENDE_MOU_MODE_BASIC = "mou_rende:basic"
"""预发动第一步的两个选项 id（文案住 `options.js:OPTION_LABELS`，逐字取牌面）。"""

_RENDE_MOU_START_KEY = "mou_rende:start"
"""帧私有：本次出牌阶段开始的那 2 点已经发过（阶段体帧跨重入复用，`_turn_data` 里的同一个帧）。"""

_RENDE_MOU_GIVEN_KEY = "mou_rende:given"
"""帧私有：这一次发动的牌已经交出（续跑不重交、不重复加点）。"""

_RENDE_MOU_TARGET_KEY = "mou_rende:target"
"""帧私有：③ 主动档里选定的【杀】目标（续跑不重问）。"""

_RENDE_MOU_NAME_KEY = "mou_rende:name"
"""帧私有：③ 主动档里选定的牌名。"""

_RENDE_MOU_USED_KEY = "mou_rende:used"
"""帧私有：这一次的"视为使用"已经发起（续跑不重复 `start_use`）。"""

_RENDE_MOU_ASK_NAME = f"{RENDE_MOU}.name"
"""手写询问位置：③ 主动档的牌名弹窗（选择型弹窗；照界【仁德】的同名一问）。"""

_RENDE_MOU_ASK_TARGET = f"{RENDE_MOU}.target"
"""手写询问位置：③ 主动档里【杀】的目标（`seat:N` 选项，照界【仁德】）。"""

_RENDE_MOU_PROVIDER_KEY = "mou_rende:provider_name"
_RENDE_MOU_PROVIDER_PAID = "mou_rende:provider_paid"
"""帧私有：提供者那一侧的 2 点已经付过（spend_charge 可能压 CHARGE_SPENT 子帧挂起）。"""
"""帧私有：③ 提供者那一次选定的牌名（挂起续跑不重问）。"""


def _rende_mou_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """② 的可选目标：**本阶段还没收过**的其他存活角色（座位序）。"""
    del frame, chosen
    return tuple(
        seat
        for seat in _other_alive_seats(state, owner)
        if not _gave_to(state, owner, RENDE_MOU, seat)
    )


def _rende_mou_has_cards(state: GameState, owner: int) -> bool:
    """② 付得起吗：手牌或装备区至少有一张牌（「任意张牌」= 两区）。"""
    player = state.player(owner)
    return bool(player.hand) or bool(player.equip)


def _rende_mou_basic_ready(state: GameState, owner: int) -> bool:
    """③ 的主动档此刻可不可用：本回合没用过 ∧ 付得起 2 点 ∧ 至少有一个能用的基本牌名。"""
    if skill_used_this_turn(state, owner, RENDE_MOU):
        return False
    pool = charge_capability(state, owner)
    if pool is None or not pool.can_pay(_RENDE_MOU_CHARGE.cost):
        return False
    return bool(_jie_rende_basic_options(state, owner))


def _rende_mou_modes(
    state: GameState, owner: int
) -> tuple[str, ...]:
    """预发动第一步的闭集：此刻真能执行的那几档（付不起 / 用过的档**不出现**）。"""
    modes: list[str] = []
    if _rende_mou_has_cards(state, owner) and _rende_mou_targets(state, None, owner, ()):
        modes.append(RENDE_MOU_MODE_GIVE)
    if _rende_mou_basic_ready(state, owner):
        modes.append(RENDE_MOU_MODE_BASIC)
    return tuple(modes)


def _rende_mou_modes_step(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """`PickOption.options` 的可调用档（渲染清单 / 校验 / 执行三处读同一份）。"""
    del frame, answers
    return _rende_mou_modes(state, owner)


def _rende_mou_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """A 族候选：两档里至少一档可执行才产出骨架（否则连技能按钮都不亮）。"""
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if not _rende_mou_modes(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _rende_mou_start_condition(host: Any, frame: Frame) -> bool:
    """①：**持有者自己的**出牌阶段开始（阶段体帧的 ``source`` = 当前回合角色）。"""
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    source = frame.data.get("source")
    return owner is not None and source is not None and int(source) == int(owner)


def _rende_mou_gain_two(host: Any, frame: Frame) -> Any:
    """①：获得 2 点蓄力点（强制；帧私有位挡住"重入再发一次"）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get(_RENDE_MOU_START_KEY):
        return None
    frame.data[_RENDE_MOU_START_KEY] = True
    host.gain_charge(frame, int(owner), 2)
    return None


def _rende_mou_use_basic(host: Any, frame: Frame, owner: int) -> Any:
    """③ 主动档：选牌名 →（杀族）选目标 → 付 2 点 → 视为使用。

    段序照界【仁德】的同一份实现（`:func:`_jie_rende_effect` 的后半段），差别只有两处：
    代价是 2 点蓄力（不是"本阶段第二张"）、且**每回合限一次**（`_TURN_USED` 位）。
    """
    if frame.data.get(_RENDE_MOU_USED_KEY):
        return None
    state = host.state
    type_id = frame.data.get(_RENDE_MOU_NAME_KEY)
    if type_id is None:
        options = _jie_rende_basic_options(state, owner)
        if not options:
            frame.data[_RENDE_MOU_USED_KEY] = True
            return None
        option_texts = {
            candidate: pure_virtual_card(state, candidate).name for candidate in options
        }
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            skill_id=_RENDE_MOU_ASK_NAME,
            options=options,
            optional=False,
            option_texts=option_texts,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 发起者已阵亡、窗口外：这一问没有发生 ⇒ 停在本段，不记牌名。
            return None
        type_id = str(answer.choice)
        frame.data[_RENDE_MOU_NAME_KEY] = type_id
    card = pure_virtual_card(state, str(type_id))
    targets: tuple[int, ...]
    if is_slash(behavior_for(card)):
        target = frame.data.get(_RENDE_MOU_TARGET_KEY)
        if target is None:
            pool = check_targets(state, owner, card)
            if not pool:
                frame.data[_RENDE_MOU_USED_KEY] = True
                return None
            answer = host.ask_option(
                frame,
                owner,
                Timing.PHASE_PLAY_IDLE,
                skill_id=_RENDE_MOU_ASK_TARGET,
                options=tuple(f"seat:{seat}" for seat in pool),
                optional=False,
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                # 同上：目标这一问没有发生 ⇒ 不进入付代价 / 使用。
                return None
            target = int(str(answer.choice).split(":", 1)[1])
            frame.data[_RENDE_MOU_TARGET_KEY] = target
        targets = (int(target),)
    else:
        targets = (owner,)
    if not frame.data.get("mou_rende:paid"):
        frame.data["mou_rende:paid"] = True
        paid = host.spend_charge(frame, owner, _RENDE_MOU_CHARGE.cost)
        if paid == "stay":
            return "stay"
        if not paid:
            frame.data[_RENDE_MOU_USED_KEY] = True
            return None
    mark_skill_used_this_turn(state, owner, RENDE_MOU)
    frame.data[_RENDE_MOU_USED_KEY] = True
    host.start_use(
        card,
        source=owner,
        targets=targets,
        use_timing=Timing.PHASE_PLAY_IDLE,
    )
    return None


def _rende_mou_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：按第一步选的那一档跑（给牌 / 视为使用基本牌）。"""
    owner = frame.data["source"]
    skill_id = frame.data["skill_id"]
    mode = str(answers.get("mode", ""))
    if mode == RENDE_MOU_MODE_BASIC:
        return _rende_mou_use_basic(host, frame, owner)
    if not frame.data.get(_RENDE_MOU_GIVEN_KEY):
        cards = answers["card"]
        seats = answers["seat"]
        assert isinstance(cards, tuple) and isinstance(seats, tuple)
        target = int(seats[0])
        if _rende_mou_give(host, frame, owner, target, cards) == "stay":
            return "stay"
        frame.data[_RENDE_MOU_GIVEN_KEY] = True
        _mark_gave_to(host.state, owner, skill_id, target)
        # 谋刘备【章武】①② 的"仁德受益者"记录（票 03 / 用户裁 D3：记录住技能侧）：
        # 位在**章武实例**的 skill_state 上、本局不清；章武真的失去时函数静默不记。
        from .hero_mou_gong_zhi import zhangwu_record_recipient

        zhangwu_record_recipient(host.state, owner, target)
        # 用户 Q6：牌给出去了就加等量蓄力点（之后才发生的插入结算不回退这一笔）。
        host.gain_charge(frame, owner, len(cards))
    return None


RENDE_MOU_FLOW = SkillFlow(
    name="mou_rende",
    steps=(
        # 用户 2026-12-06 的交互裁定：点技能 → 先在两档里选一个提交。
        PickOption(options=_rende_mou_modes_step, key="mode", optional=False),
        FlowBranch(
            key="mode",
            branches={
                RENDE_MOU_MODE_GIVE: (
                    PickCards(zones=(Zone.HAND, Zone.EQUIP), lo=1, hi=None, key="card"),
                    PickSeats(lo=1, hi=1, pool=_rende_mou_targets, key="seat"),
                ),
                # 「视为使用基本牌」这一档的牌名 / 目标弹窗住 `effect`（照界【仁德】的
                # `_JIE_RENDE_ASK_BASIC` / `_JIE_RENDE_ASK_TARGET`），故这里没有子步。
                RENDE_MOU_MODE_BASIC: (),
            },
        ),
    ),
    effect=_rende_mou_effect,
    once_per_phase=False,
)
"""谋【仁德】的流水线：两档（给牌 / 视为使用基本牌）→ 给牌档再问牌 → 目标。"""

# ---------------------------------------------------------------------------
# 【仁德】③ 的被动入口：七扇"要基本牌"窗口里的提供者
#
# 用户 2026-12-06 的裁定把「需要使用 / 打出」拆成两个入口；这一半是**被动**那一半
# （`01-mou-liubei.md` §11）。产物 = 纯虚拟基本牌（`pure_virtual_card`），交给窗口消费
# ——与【蛊惑】同一条契约（`provider_deliver` / `provider_give_up`）。
#
# 不参与【无懈可击】：它不是基本牌（用户 Q4 逐字「不含无懈」）。
# ---------------------------------------------------------------------------

RENDE_MOU_PROVIDER_WINDOWS = ProviderWindows(
    keys=(
        "dodge",
        "arrow_barrage",
        "peach",
        "barbarian_invasion",
        "duel",
        "borrowed_sword",
        "luanwu",
        # sp2-zhugeke 票 04：`taoxin` / `mou_taoxin` 是后来两张武将票新加的窗口（夏侯霸 ☆【挑衅】
        # / 谋姜维【挑衅】），牌面同样是"**需要使用一张【杀】**或…"的二选一 ⇒ ③ 该参与。
        "taoxin",
        "mou_taoxin",
    ),
    can_pay=lambda state, ctx, required: _rende_mou_can_pay(state, ctx, required),
)
"""③ 的九扇窗口（全部 `providers=True` 且只要基本牌；`nullify` 不是基本牌，正确地不含）。"""

_RENDE_MOU_SLASH_NAMES: tuple[str, ...] = ("slash", "thunder_slash", "fire_slash")
"""杀族三档：**要【杀】**的窗口里让玩家自己挑牌名（用户 2026-12-06 Q4 的原话
「给杀族 3 个牌名供挑选（杀、雷杀、火杀）」）。三个名字的目标规则相同。"""


def _rende_mou_can_pay(state: GameState, ctx: ModifierContext, required: str) -> bool:
    """付得起吗：本回合没用过 ∧ 池 ≥ 2 ∧ 窗口要的是**基本牌** ∧（被迫使用）够得着 Bn。"""
    if ctx.owner != ctx.subject:
        return False
    if skill_used_this_turn(state, ctx.subject, RENDE_MOU):
        return False
    if card_category(state.pack_id, required) is not Category.BASIC:
        return False
    pool = charge_capability(state, ctx.subject)
    if pool is None or not pool.can_pay(_RENDE_MOU_CHARGE.cost):
        return False
    if ctx.respond_mode is RespondMode.USE and ctx.respond_targets:
        return any(
            forced_use_targets(
                state,
                ctx.subject,
                pure_virtual_card(state, name),
                ctx.respond_targets,
            )
            for name in _RENDE_MOU_SLASH_NAMES
        )
    return True


def _rende_mou_response_names(
    state: GameState, required: str, actor: int, targets: tuple[int, ...]
) -> tuple[str, ...]:
    """这一扇窗口可选的基本牌名（用户 Q4 的三条口径）。

    - 要【杀】的窗口 ⇒ **杀族 3 个名字**任选；
    - 求【桃】⇒ 【桃】恒有；【酒】只在**应答者就是濒死者**时出现（酒救不了别人）；
    - 要【闪】⇒ 只有【闪】（单一名字 ⇒ 不问）。
    """
    if required == "slash" or required in _RENDE_MOU_SLASH_NAMES:
        return _RENDE_MOU_SLASH_NAMES
    if required == "peach":
        return ("peach", "wine") if actor in targets else ("peach",)
    return (required,)


def _rende_mou_give(
    host: Any, frame: Any, owner: int, target: int, card_ids: tuple[int, ...]
) -> Any:
    """把 ``card_ids`` 交给 ``target``：**按来源区分组**逐组 ``move_in_frame``。

    谋【仁德】② 的「任意张牌」= 手牌 ∪ 装备区（用户 2026-12-06 签 Q1），而
    ``move_card`` 一次只能有一个来源区。这一层直接复用 **锋·于禁【节钺】选项 1** 的
    "把跨来源区的若干张自己的牌交给目标"（`:func:`~sgs.skills.catalog._move_by_source`
    的 ``reason=PUT`` / ``owner=目标`` / ``actor=发动者`` 档），不另写一份分组：
    它自带 plan / done 游标，重入只搬还没搬的组，`MOVE_AFTER` 挂起时 ``"stay"`` 原样透传。
    """
    return _move_by_source(
        host,
        frame,
        card_ids,
        to_zone=ZoneRef(Zone.HAND, target),
        owner=target,
        actor=owner,
        reason=MoveReason.PUT,
        key="mou_rende:cost",
    )


def rende_mou_provider(host: Any, frame: Any, actor: int, timing: Timing) -> Control:
    """③ 的被动入口：选牌名（多于一个才问）→ 付 2 点 → 交付一张纯虚拟基本牌。

    重入纪律（`CODING_STANDARDS.md` §3）：牌名住帧私有键，挂起续跑不重问；付代价写在
    交付**之前**，交付后立刻落"每回合限一次"位。
    """
    from .lord_request import provider_deliver, provider_give_up, provider_required

    state = host.state
    required = str(provider_required(frame))
    if skill_used_this_turn(state, actor, RENDE_MOU):
        provider_give_up(frame)
        return None
    targets = tuple(frame.data.get("targets") or ())
    dying = frame.data.get("target")
    if dying is not None:
        targets = (*targets, int(dying))
    names = _rende_mou_response_names(state, required, actor, targets)
    if not names:
        provider_give_up(frame)
        return None
    name = frame.data.get(_RENDE_MOU_PROVIDER_KEY)
    if name is None:
        if len(names) == 1:
            name = names[0]
        else:
            option_texts = {
                candidate: pure_virtual_card(state, candidate).name
                for candidate in names
            }
            answer = host.ask_option(
                frame,
                actor,
                timing,
                skill_id=RENDE_MOU,
                options=names,
                optional=False,
                option_texts=option_texts,
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                # 应答者已阵亡、窗口外：这一问没有发生 ⇒ 按"不提供"收口，不付蓄力点。
                provider_give_up(frame)
                return None
            name = str(answer.choice)
        frame.data[_RENDE_MOU_PROVIDER_KEY] = name
    if not frame.data.get(_RENDE_MOU_PROVIDER_PAID):
        frame.data[_RENDE_MOU_PROVIDER_PAID] = True
        paid = host.spend_charge(frame, actor, _RENDE_MOU_CHARGE.cost)
        if paid == "stay":
            return "stay"
        if not paid:
            provider_give_up(frame)
            return None
    mark_skill_used_this_turn(state, actor, RENDE_MOU)
    provider_deliver(frame, pure_virtual_card(state, str(name)))
    return None



# ---------------------------------------------------------------------------
# 周瑜【反间】：目标选花色 → 其获得并展示你的一张手牌 → 花色不同则受伤
#
# 票 06：本票是这批唯一需要**新执行语义**的一条 —— 三步里有两步的**应答者是目标**
# （不是发动者），而第三步的**选择面铺的又是发动者的手牌**。"谁应答"与"铺谁的区"在
# 这里第一次分开，正是 :class:`PickCards` 的 ``actor`` / ``face`` 两个字段要承载的语义。
# ---------------------------------------------------------------------------


def _fanjian_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """【反间】的可选目标：其他存活角色（座位序；``chosen`` 对单选无意义）。"""
    del frame, chosen
    return _other_alive_seats(state, owner)


def _fanjian_target(state: GameState, frame: Any, owner: int, answers: FlowAnswers) -> int:
    """步 2 / 步 3 的**应答者**：步 1 选中的那名目标。"""
    return int(answers["seat"][0])


def _fanjian_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    if not _can_offer(state, ctx):
        return current
    # **没有手牌不能发动**（用户验收）：反间的代价是"交出一张手牌"，手牌为空时
    # 候选 / 预发动清单都不产出，技能按钮不可点（不是进游戏后才失败）。
    if not state.player(ctx.subject).hand:
        return current
    if not _fanjian_targets(state, None, ctx.subject, ()):
        return current
    # 票 06：候选恒**一条骨架**（旧形状是"每个目标一条"），目标改由发动后的步 1 问。
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _fanjian_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：目标挑中的那张牌先亮进处理区、再交给目标；花色不同则目标受伤。

    三步的选择只收集，在这里一次性生效。搬牌可能内联派发"失去牌后"并**挂起**（票 07），
    故三个帧内游标（``revealed`` / ``delivered`` / ``damage_done``）与票 04 的手写版
    一字同形：重入既不重做移动、也不漏掉伤害。
    """
    state = host.state
    owner = frame.data["source"]
    target = int(answers["seat"][0])
    suit = str(answers["suit"])
    card = state.card(answers["card"][0])
    if "revealed" not in frame.data:
        # 载荷先落帧、再搬牌：搬牌挂起时据此跳过本段、直接续跑交付段。
        frame.data["revealed"] = card.card_id
        if (
            host.move_in_frame(
                frame,
                (card,),
                to_zone=ZoneRef(Zone.PROCESSING),
                reason=MoveReason.PUT,
                owner=target,
                actor=owner,
            )
            == "stay"
        ):
            return "stay"
    if "delivered" not in frame.data:
        frame.data["delivered"] = True
        if (
            host.move_in_frame(
                frame,
                (state.card(frame.data["revealed"]),),
                to_zone=ZoneRef(Zone.HAND, target),
                reason=MoveReason.PUT,
                owner=target,
                actor=owner,
            )
            == "stay"
        ):
            return "stay"
    if "damage_done" not in frame.data:
        # 伤害**单列一个帧内游标**：交付那一步若挂起，重入必须只跑伤害。
        frame.data["damage_done"] = True
        if state.card(frame.data["revealed"]).suit != suit:
            _push_damage(host, frame, source=owner, target=target)
    return None


FANJIAN_FLOW = SkillFlow(
    name="fanjian",
    steps=(
        PickSeats(lo=1, hi=1, pool=_fanjian_targets, key="seat"),
        # 票 08 复盘 / 用户验收：**目标确认之后不可退回**。花色与盲挑都 `optional=False`
        # ——候选里没有 `Pass`，超时兜底自然落到第一个合法项（花色按 `Suit` 枚举序，
        # 盲挑按面内槽位序）。"你可以"只到第一段（预发动选目标）为止；选的这一刻起
        # 必定交出一张手牌，故"放弃"只留在第 1 步。
        PickOption(options=_SUIT_OPTIONS, actor=_fanjian_target, key="suit", optional=False),
        PickCards(
            zones=(Zone.HAND,),
            lo=1,
            hi=1,
            key="card",
            actor=_fanjian_target,
            optional=False,
            face=lambda state, frame, owner, answers: owner,
            # **盲挑**：目标只看得到槽位、看不到牌面（`reveal_hand=False`，与迁移前
            # `selection_face(owner, (HAND,))` 的缺省一字同形）。官方口径是"获得你的一张
            # 手牌并展示之"——**获得之后**才展示，故挑的时候不亮牌；`reveal_hand=True` 是
            # "挑牌者就是手牌持有者本人"（贯石斧 / 雌雄 / 青龙），用在这里会泄露手牌。
            reveal_hand=False,
        ),
    ),
    effect=_fanjian_effect,
)
"""【反间】的三步流水线：选谁 →（目标）猜花色 →（目标）从**发动者手牌**挑一张（票 06）。

U2 验收修正（用户裁定）：第一段（预发动选目标）仍可本地取消；**确认之后花色 / 盲挑两步
不可放弃**——`optional=False` 去掉了 `Pass`，超时兜底因此取第一个合法项（第一个花色 /
面内第一张手牌）。周瑜没有手牌时 `_fanjian_offers` 不产出候选 / 清单，技能不发动。
"""


# ---------------------------------------------------------------------------
# 界周瑜【反间】（M6 票 08）：展示一张手牌交给一名其他角色，然后令其二选一
#
# §十九 L2171–L2174：
#
#     反间：出牌阶段限一次，你可以展示一张手牌并交给一名其他角色，然后令其选择一项：
#           1. 展示所有手牌，弃置与此牌花色相同的所有牌；2. 失去 1 点体力。
#
# 与标准【反间】**整句重写**（标准版是"目标选花色 → 获得你一张手牌 → 花色不同则受伤"），
# 故不复用 :data:`FANJIAN_FLOW`。次序是牌面写死的"先交给、后二选一"：交出之后那张牌已经
# 在目标手里，**它也属于"与此牌花色相同的所有牌"**（选①时一并弃置）——这是"展示所有手牌"
# 的字面读法，也是"先给后选"这个次序的事实后果。
#
# 二选一的应答者是**目标**（不是发动者），且不可放弃（``optional=False``）：发动者已经
# 交出了牌，这一幕必须落地。失去体力走 ``LIFE_DECREASE`` 帧（**不是**伤害：没有来源、
# 不经过伤害修正链，与【苦肉】同口径）。
# ---------------------------------------------------------------------------

JIE_FANJIAN = hero_skill_id("jie_zhouyu", "fanjian")
"""界周瑜【反间】的全限定技能 id（§十九 L2171–L2174）。"""

JIE_FANJIAN_DISCARD_SUIT = "discard_suit"
"""界【反间】选项①：展示所有手牌，弃置与此牌花色相同的所有牌。"""

JIE_FANJIAN_LOSE_HP = "lose_hp"
"""界【反间】选项②：失去 1 点体力。"""

JIE_FANJIAN_OPTIONS: tuple[str, ...] = (JIE_FANJIAN_DISCARD_SUIT, JIE_FANJIAN_LOSE_HP)
"""界【反间】的选项闭集（顺序即询问里的顺序）。"""

_JIE_FANJIAN_ASK = "fanjian:choice"
"""界【反间】"二选一"的询问标识（``ask_option`` 的 ``skill_id``）。

与流水线步骤的 ``<短 id>:<步骤名>`` 同一拼法（短 id = ``fanjian``），故投影的
``step_requirements`` 查表与界面提示走同一条键；也是 ``ask_answers`` 缓存键的一半。
"""

_JIE_FANJIAN_GIVEN = "jie_fanjian_given"
"""帧私有：那张手牌已经交出（搬牌挂起后的续跑不重搬）。

只存 ``True``，判据只认"键在不在"：**游标不许按真值判**。这里曾存 ``card_id``，而 ``0``
是合法牌号（标准 108 的第一张），一次已完成的交出因此被读成"还没交"——目标阵亡后续跑，
同一张牌被第二次 PUT 进**死者手牌**（`fuzz-dead-player-cards` 票 01）。
"""

_JIE_FANJIAN_CHOICE = "jie_fanjian_choice"
"""帧私有：目标选的那一项（重入不重问）。"""

_JIE_FANJIAN_HP_LOST = "jie_fanjian_hp_lost"
"""帧私有：失去体力的子帧已经压过（出栈后的续跑只收尾）。"""

_JIE_FANJIAN_DISCARD_PLAN = "jie_fanjian_discard_plan"
"""帧私有：选项①要弃置的牌（目标手牌 ∪ 装备区的同花色牌，**不含判定区**）。

选项①的弃置候选在**展示那一刻**定格：跨区弃置挂起后续跑时牌已经离开原区，按活状态
重算会把候选算成空（或只剩一半），``_move_by_source`` 的 plan / done 游标就再也接不上。
"""

_JIE_FANJIAN_DISCARDED = "jie_fanjian_discarded"
"""帧私有：展示并弃置那一段**全部落地**（跨区移动与既有的 ``MOVE_AFTER`` 派发都跑完）。"""


def _jie_fanjian_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """界【反间】"一名其他角色"：除发动者外的存活座位（座位序）。"""
    del frame, chosen
    return _other_alive_seats(state, owner)


def _jie_fanjian_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选恒一条骨架：**没有手牌不能发动**（没有可展示 / 交出的牌）。"""
    if not _can_offer(state, ctx):
        return current
    if not state.player(ctx.subject).hand:
        return current
    if not _jie_fanjian_targets(state, None, ctx.subject, ()):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _jie_fanjian_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：展示并交出那张牌 → 目标二选一 → 执行。

    交出那一步可能内联派发"失去牌后"（接收者的【清俭】等）并挂起，故"已交出 / 已选定 /
    已失去 / 已弃置"各一个帧私有游标；续跑既不重搬也不重问。
    """
    state = host.state
    owner = frame.data["source"]
    target = int(answers["seat"][0])
    card = state.card(int(answers["card"][0]))
    if _JIE_FANJIAN_GIVEN not in frame.data:
        frame.data[_JIE_FANJIAN_GIVEN] = True
        host.reveal_card(frame, owner, card)
        control = host.move_in_frame(
            frame,
            (card,),
            to_zone=ZoneRef(Zone.HAND, target),
            reason=MoveReason.PUT,
            owner=target,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    if _JIE_FANJIAN_CHOICE not in frame.data:
        answer = host.ask_option(
            frame,
            target,
            Timing.PHASE_PLAY_IDLE,
            skill_id=_JIE_FANJIAN_ASK,
            options=JIE_FANJIAN_OPTIONS,
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        frame.data[_JIE_FANJIAN_CHOICE] = str(answer.choice)
    if frame.data[_JIE_FANJIAN_CHOICE] == JIE_FANJIAN_LOSE_HP:
        if not frame.data.get(_JIE_FANJIAN_HP_LOST):
            frame.data[_JIE_FANJIAN_HP_LOST] = True
            host.push_frame(
                FrameKind.LIFE_DECREASE,
                {"target": target, "source": None, "amount": 1},
                timing=Timing.LIFE_DECREASE_BEFORE,
            )
            return "stay"
        return None
    if _JIE_FANJIAN_DISCARDED not in frame.data:
        if _JIE_FANJIAN_DISCARD_PLAN not in frame.data:
            hand = tuple(state.player(target).hand)
            # 选项①的牌面是「展示所有手牌」、没写"依次展示" ⇒ 一次全展示（一批一条 `show`）。
            # **展示只展示手牌**；装备区 / 判定区的同花色牌不并进 `show`。
            host.reveal_cards(frame, target, state.refs(hand))
            # 弃置候选 = 目标手牌 ∪ 装备区里同花色的牌；**判定区不算**（用户 2026-12-22 口径）。
            # 候选先定格再搬：跨区移动可能内联 `MOVE_AFTER` 挂起，续跑时这些牌已经在弃牌堆。
            frame.data[_JIE_FANJIAN_DISCARD_PLAN] = tuple(
                card_id
                for card_id in (*hand, *state.player(target).equip)
                if state.card(card_id).suit == card.suit
            )
        same_suit = tuple(frame.data[_JIE_FANJIAN_DISCARD_PLAN])
        if same_suit:
            # 手牌 + 装备是**一条操作**：按来源区落两条 `card_move`，`MOVE_AFTER` 只派发一次
            # （【弘援】②一类"一次性失去 ≥2 张"的钩子因此不会看成两次失去）。
            control = _move_by_source(
                host,
                frame,
                same_suit,
                to_zone=ZoneRef(Zone.DISCARD),
                owner=target,
                key="jie_fanjian:discard",
            )
            if control == "stay":
                return "stay"
        frame.data[_JIE_FANJIAN_DISCARDED] = True
    return None


JIE_FANJIAN_FLOW = SkillFlow(
    name="jie_fanjian",
    steps=(
        PickCards(zones=(Zone.HAND,), lo=1, hi=1, key="card"),
        PickSeats(lo=1, hi=1, pool=_jie_fanjian_targets, key="seat"),
    ),
    effect=_jie_fanjian_effect,
)
"""界【反间】的两步流水线：选一张手牌 → 选一名其他角色 →（提交点）交出 + 目标二选一。"""


# ---------------------------------------------------------------------------
# 华佗【青囊】：弃 1 张手牌 → 一名已受伤角色回复 1 点（目标池含自己）
#
# 票 02：本技能是 :class:`SkillFlow` 的**第二个实例**（第一个是票 01 手写的【离间】），
# 声明式形状在这里被确认：骨架候选 + ``PickCards → PickSeats`` 两步，旧的"过闸降级"
# 分支删除（同一个技能不再有两种交互形状）。
# ---------------------------------------------------------------------------


def _qingnang_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """【青囊】的可选目标：所有**已受伤**的存活角色（含发动者自己），座位序。

    签名与 :data:`SeatPool` 对齐（``owner`` / ``chosen`` 对静态池无意义）。
    """
    del frame, owner, chosen
    return tuple(p.seat for p in state.players if p.alive and p.hp < p.hp_max)


def _qingnang_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    if not _can_offer(state, ctx):
        return current
    if not state.player(ctx.subject).hand:
        return current
    if not _qingnang_targets(state, None, ctx.subject, ()):
        return current
    # 票 02：候选**恒为一条骨架**（与【离间】同姿态），不再烘"牌 × 目标"。弃哪张、
    # 治谁改由发动后的步骤流水线问 ⇒ 候选数与手牌数、受伤人数无关。
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _qingnang_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：搬成本进弃牌堆，再压回复帧（``_USED`` 已由执行器在调用前落位）。"""
    owner = frame.data["source"]
    seats = answers["seat"]
    cards = answers["card"]
    assert isinstance(seats, tuple) and isinstance(cards, tuple)
    if _move_to_discard(host, frame, cards, owner=owner, key="qingnang:cost") == "stay":
        return "stay"
    _push_recover(host, frame, source=owner, target=int(seats[0]))
    return None


QINGNANG_FLOW = SkillFlow(
    name="qingnang",
    steps=(
        PickCards(zones=(Zone.HAND,), lo=1, hi=1, key="card"),
        PickSeats(lo=1, hi=1, pool=_qingnang_targets, key="seat"),
    ),
    effect=_qingnang_effect,
)
"""【青囊】的两步流水线：弃 1 张手牌 → 一名已受伤角色回复 1 点（票 02）。"""


# ---------------------------------------------------------------------------
# 始计篇-严包·蒋钦【尚义】（shiji-yan-jiangqin 票 01；用户 2026-12-23 签 Q1–Q3）
#
#     尚义：出牌阶段限一次，你可以弃置一张牌，令一名有手牌的其他角色观看你的手牌，
#           然后你观看其手牌，并获得其中的一张牌。
#
# 读法（票面 §0.2）：
# - 代价「一张牌」= 手牌 + 装备区（默认读法（一）②⑤）；不设「自己手牌非空」闸（Q1 =
#   对）；弃牌后自己手牌为空时，目标观看段跳过（无牌面可看）。
# - 「令其观看你的手牌」是**私有**授予（Q2 = 是，私有）：`revealed` 只发给目标，不落
#   `card_reveal`。
# - 「可以」只覆盖整条发动（Q3 = 对）；目标观看（单选项、无 Pass）与获得（必答一张、
#   无 Pass）都不可放弃。
# - 目标「有手牌」是发动前提（牌面 + 观看手牌的前置条件账本行）；目标池只看这个。
# ---------------------------------------------------------------------------

SHANGYI = hero_skill_id("jiangqin", "shangyi")
"""【尚义】的全限定技能 id。"""

_SHANGYI_REQUIREMENT = (
    "出牌阶段限一次，你可以弃置一张牌，令一名有手牌的其他角色观看你的手牌，"
    "然后你观看其手牌，并获得其中的一张牌。"
)

_SHANGYI_VIEW_OK = "shangyi:ok"
"""目标观看窗的唯一选项（中文标签在 ``tools/sgs_web/static/options.js:OPTION_LABELS``）。"""

_ASK_SHANGYI_GAIN = "shangyi:gain"
"""【尚义】拿牌选牌的询问位置（``ask_selection`` 的 ``owner``；不是技能 id）。"""


def _shangyi_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """可选目标：其他存活且**有手牌**的角色（座位序；不含自己）。"""
    del frame, chosen
    return tuple(
        player.seat
        for player in state.players
        if player.alive and player.seat != owner and player.hand
    )


def _shangyi_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：本阶段没用过 ∧ 自己有可弃的牌（手牌 / 装备）∧ 有有手牌的其他角色。"""
    if not _can_offer(state, ctx):
        return current
    player = state.player(ctx.subject)
    if not (player.hand or player.equip):
        return current
    if not _shangyi_targets(state, None, ctx.subject, ()):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _shangyi_gain_face(
    host: Any, target: int, hand: tuple[int, ...]
) -> tuple[tuple[Slot, ...], tuple[int, ...]]:
    """拿牌面：目标整副手牌，全部可见（你刚观看过）；槽位按目标手牌坐标。"""
    slots = tuple(
        Slot(ref=ZoneRef(Zone.HAND, target), card=host.state.card(card_id))
        for card_id in hand
    )
    return slots, hand


def _shangyi_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：弃牌 →（目标）观看你的手牌 → 你观看其手牌并拿一张。

    三段的帧内纪律：弃牌走 ``_move_to_discard`` 的 plan / done 游标；目标观看与拿牌
    两问的答案按 ``(skill_id, actor)`` / ``(owner, key)`` 缓存；拿牌移动前先落
    ``shangyi:gained``，续跑不重搬。
    """
    owner = int(frame.data["source"])
    target = int(answers["seat"][0])
    cost = tuple(int(card_id) for card_id in answers["card"])
    state = host.state

    if _move_to_discard(host, frame, cost, owner=owner, key="shangyi:cost") == "stay":
        return "stay"

    if not state.player(target).alive:
        return None
    view_hand = tuple(state.player(owner).hand)
    if view_hand:
        answer = host.ask_option(
            frame,
            target,
            Timing.PHASE_PLAY_IDLE,
            skill_id=f"{SHANGYI}:view",
            options=(_SHANGYI_VIEW_OK,),
            optional=False,
            revealed=tuple(state.refs(view_hand)),
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            return None

    if not state.player(target).alive:
        return None
    target_hand = tuple(state.player(target).hand)
    if not target_hand:
        return None
    picked = host.ask_selection(
        frame,
        owner=_ASK_SHANGYI_GAIN,
        key=f"shangyi:{target}",
        actor=owner,
        timing=Timing.PHASE_PLAY_IDLE,
        spec=SelectionSpec(zones=(Zone.HAND,), total=(1, 1), optional=False),
        build_face=lambda: _shangyi_gain_face(host, target, target_hand),
        revealed=tuple(state.refs(target_hand)),
        skill_id=f"{SHANGYI}:gain",
    )
    if host.suspended(picked):
        return "stay"
    if host.cancelled(picked) or not picked:
        return None
    chosen = int(picked[0])
    if not frame.data.get("shangyi:gained"):
        frame.data["shangyi:gained"] = True
        if chosen not in state.player(target).hand:
            return None
        if (
            host.move_in_frame(
                frame,
                state.refs((chosen,)),
                to_zone=ZoneRef(Zone.HAND, owner),
                reason=MoveReason.PUT,
                owner=owner,
                actor=owner,
            )
            == "stay"
        ):
            return "stay"
    return None


SHANGYI_FLOW = SkillFlow(
    name="shangyi",
    steps=(
        PickCards(
            zones=(Zone.HAND, Zone.EQUIP),
            lo=1,
            hi=1,
            optional=False,
            key="card",
        ),
        PickSeats(lo=1, hi=1, pool=_shangyi_targets, optional=False, key="seat"),
    ),
    effect=_shangyi_effect,
)
"""【尚义】的两步流水线：弃 1 张牌（手牌 / 装备）→ 选择一名有手牌的其他角色。"""


# ---------------------------------------------------------------------------
# 界陈群【定品】（界一将成名-2014·移动版；jie-yijiang-2014-mobile 票 01）
#
# 牌面（用户 `技能.txt` 逐字；移动版 WIKI 同值，见票面 §0.1）：
#
#     出牌阶段，你可以弃置一张牌（不能是本回合使用或弃置过的类型），令一名角色进行一次判定，
#     若结果为：黑色，其摸X张牌（X为其体力值且至多为3），然后你本回合不能再对其发动此技能；
#     ♥️，你本次以此法弃置的牌不计入弃置过的限制；♦️，你翻面。
#
# 用户 2026-11-09 签的四处（票面 Q2–Q5）：
# - 「类型」= **大类**（基本 / 锦囊 / 装备；与账本 L758 的「类别」同一措辞面）；
# - 「本回合使用或弃置过的类型」= 座位级事实 ``Player.turn_card_entries``（引擎两处写、
#   回合末复位；主体是**动作主体**，不是牌主人）；
# - 「本回合不能再对其发动此技能」= ``Player.dingpin_barred_targets``（per-target、回合末清）；
# - ♥ 分支按**张**撤回（``Engine.exempt_turn_card``）——只存大类会把本回合先前的同类记录
#   一起撤掉 ⇒ 过度放行。
#
# 三段判据（黑 / ♥ / ♦）互斥且穷尽四花色，故「并列全判」与「互斥分区」结算同值；判定取
# **改判后**那张的花色（``SKILL_JUDGMENT_CARD_KEY``）。花色为空 ⇒ 三段均不成立（fail-closed，
# 账本 L896）。次数上限来自"大类用掉一种就少一种"，不是每阶段一次 ⇒ ``once_per_phase=False``。
# ---------------------------------------------------------------------------

DINGPIN = hero_skill_id("jie_chenqun_mobile", "dingpin")
"""界陈群【定品】的全限定技能 id（界一将成名-2014·移动版）。"""

_DINGPIN_COST_KEY = "dingpin_cost"
"""帧私有：成本已经搬进弃牌堆（搬牌挂起后的续跑不重搬）。"""

_DINGPIN_JUDGED_KEY = "dingpin_judged"
"""帧私有：判定帧已经压出（重入不再压第二张）。"""

_DINGPIN_SUIT_KEY = "dingpin_suit"
"""帧私有：本次判定的**花色**（判定牌读出来后即定格；重入不再读已被弹掉的键）。"""

_DINGPIN_DRAWN_KEY = "dingpin_drawn"
"""帧私有：黑判定那一段的摸牌已经发出（摸牌内联钩子挂起后不重摸）。"""

_DINGPIN_DONE_KEY = "dingpin_done"
"""帧私有：整段效果已收尾（♥ 撤回 / ♦ 翻面各只做一遍）。"""


def _dingpin_forbidden(state: GameState, owner: int) -> frozenset[str]:
    """本回合**已经用过 / 弃过**的牌的大类（读取面只做投影，见 ``Player.turn_card_entries``）。"""
    return frozenset(category for _, category in state.player(owner).turn_card_entries)


def _dingpin_cost_face(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[int, ...]:
    """代价的**黑名单**：大类已被本回合用过 / 弃过、或证不出大类的牌都不能当成本。

    与 ``PickCards.exclude_cards`` 的可调用档同签名；它同步作用在清单候选 / 铺面 /
    ``hi`` 上限 / 校验器四处（``flow._exclude_ids`` 的唯一解析点）。
    """
    del frame, answers
    forbidden = _dingpin_forbidden(state, owner)
    player = state.player(owner)
    excluded: list[int] = []
    for cards in (player.hand, player.equip):
        for card_id in cards:
            category = card_category(state.pack_id, state.card(card_id).type)
            if category is None or category.value in forbidden:
                excluded.append(card_id)
    return tuple(excluded)


def _dingpin_has_cost(state: GameState, owner: int) -> bool:
    """付得起吗：手牌 ∪ 装备区里至少有一张**不在黑名单**里的牌。"""
    player = state.player(owner)
    payable = len(player.hand) + len(player.equip)
    return payable > len(_dingpin_cost_face(state, None, owner, ()))


def _dingpin_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """「一名角色」= 全部存活角色（**含自己**），再剔除本回合已被黑判定禁掉的座位。"""
    del frame, chosen
    barred = set(state.player(owner).dingpin_barred_targets)
    return tuple(p.seat for p in state.players if p.alive and p.seat not in barred)


def _dingpin_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：付得起（还有一类没用过）∧ 还有一名没被禁的目标。

    ``once_per_phase=False``：本技能没有"每阶段一次"的上限，次数由"大类用掉一种就少一种"
    自己限定 ⇒ 不读也不落 ``_USED`` 位（与界【势斩】"限两次"同一姿态）。
    """
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if not _dingpin_has_cost(state, ctx.subject):
        return current
    if not _dingpin_targets(state, None, ctx.subject, ()):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _dingpin_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：弃成本 → 判定 → 按花色三分支（黑：摸 X + 禁令 / ♥：撤回成本 / ♦：翻面）。

    每个可挂起点各一个帧私有游标：成本搬牌（内联 ``MOVE_AFTER``）、判定帧、摸牌
    （内联"获得牌后"钩子）、♥ / ♦ 两段收尾 ⇒ 重入既不重做也不漏做。
    """
    state = host.state
    owner = frame.data["source"]
    cards = answers["card"]
    seats = answers["seat"]
    assert isinstance(cards, tuple) and isinstance(seats, tuple)
    target = int(seats[0])
    if not frame.data.get(_DINGPIN_COST_KEY):
        if _move_to_discard(host, frame, cards, owner=owner, key="dingpin:cost") == "stay":
            return "stay"
        frame.data[_DINGPIN_COST_KEY] = True
    if not frame.data.get(_DINGPIN_JUDGED_KEY):
        frame.data[_DINGPIN_JUDGED_KEY] = True
        host.open_skill_judgment(frame, target, DINGPIN)
        return "stay"
    if _DINGPIN_SUIT_KEY not in frame.data:
        if judgment_terminated(frame):
            # 判定被【讨乱】终止（皇甫嵩票 02）：结果不生效 ⇒ 三段效果全不派发。
            frame.data[_DINGPIN_DONE_KEY] = True
            return None
        judge_card = frame.data.pop(SKILL_JUDGMENT_CARD_KEY, None)
        # 同帧的布尔结果只有本技能读（判定刚开、没有别人写），取完即弹。
        frame.data.pop("skill_result", None)
        frame.data[_DINGPIN_SUIT_KEY] = None if judge_card is None else judge_card.suit
    if frame.data.get(_DINGPIN_DONE_KEY):
        return None
    suit = frame.data[_DINGPIN_SUIT_KEY]
    if suit == Suit.HEART.value:
        frame.data[_DINGPIN_DONE_KEY] = True
        # ``answers["card"]`` 是**实体牌 id**（``_move_to_discard`` 的入参口径）。
        for card_id in cards:
            host.exempt_turn_card(owner, int(card_id))
        return None
    if suit == Suit.DIAMOND.value:
        frame.data[_DINGPIN_DONE_KEY] = True
        host.set_flipped(frame, owner, not state.player(owner).flipped)
        return None
    if suit is not None and color_of_suit(suit) is Color.BLACK:
        if not frame.data.get(_DINGPIN_DRAWN_KEY):
            frame.data[_DINGPIN_DRAWN_KEY] = True
            if state.player(target).alive:
                # X = min(体力值, 3)：**判定后现算**（动态量，账本 L776⑤）。
                control = host.draw_for_hand(
                    frame, target, min(state.player(target).hp, 3)
                )
                if control == "stay":
                    return "stay"
        # 禁令照写（目标已阵亡时对死者无意义但无害；不额外判活，见票面 G9）。
        host.bar_dingpin_target(owner, target)
    frame.data[_DINGPIN_DONE_KEY] = True
    return None


DINGPIN_FLOW = SkillFlow(
    name="dingpin",
    steps=(
        PickCards(
            zones=(Zone.HAND, Zone.EQUIP),
            lo=1,
            hi=1,
            key="card",
            exclude_cards=_dingpin_cost_face,
        ),
        PickSeats(lo=1, hi=1, pool=_dingpin_targets, key="seat"),
    ),
    effect=_dingpin_effect,
    # 次数由"用过的大类"自己限定（见 :func:`_dingpin_offers`），执行器不自动落 `_USED`。
    once_per_phase=False,
)
"""【定品】的两步流水线：弃一张（大类没用过）→ 一名角色判定 → 黑 / ♥ / ♦ 三分支。"""


# ---------------------------------------------------------------------------
# 陈群（一将成名-2014 / OL）【定品】（yijiang-2014 票 02）
#
# 牌面（用户 `技能.txt` 逐字）：
#
#     出牌阶段，你可以弃置一张手牌（不能是本回合使用或弃置过的类型），令一名已受伤的角色
#     进行一次判定，若结果为：黑色，该角色摸X张牌（X为其已损失的体力值），且本回合不能
#     再对其发动此技能；红色，你翻面。
#
# **与界版同短 id、四处实质不同**（用户 2026-11-09 签 Q-C1…Q-C4；票面 §0.3 A）：
#
# 1. 代价的区域 = 「一张**手牌**」⇒ 只手牌区（牌面明写"手牌"⇒ 不套"手牌 + 装备区"的
#    区域默认，与【火计】同一措辞面的既有裁定；账本 L943 / L775③）；
# 2. 目标池 = 「一名**已受伤**的角色」⇒ ``hp < hp_max``（账本 L741），含自己（L776①）；
# 3. X = 「其**已损失**的体力值」= ``hp_max - hp``（**判定后现算**，L776⑤），**不是**
#    界版的 ``min(体力值, 3)``；
# 4. 分支**两段**：黑（♠♣）⇒ 摸 X + per-target 禁令；红（**♥ ∪ ♦，不分花色**）⇒ **你翻面**。
#    本版**没有** ♥ 撤回 ⇒ 一回合至多 3 次、且不可超（无 `exempt_turn_card`）。
#
# 复用的座位事实与界版**同一份**（``Player.turn_card_entries`` /
# ``Player.dingpin_barred_targets`` + ``Engine.bar_dingpin_target`` / 回合末复位）——
# ``state/models.py`` 与 ``engine/game.py`` 一个字节不动。两条 ``SkillDef`` 的文案各写各的
# （A4：声明级覆盖，短 id 表 ``_REQUIREMENTS["dingpin"]`` / ``_STEP_REQUIREMENTS["dingpin"]``
# 一字不改）；流水线另起 ``name``（``tests/test_ask_points.py`` 要求全模块唯一）；
# 判定传**自己的** id。
# ---------------------------------------------------------------------------

CHENQUN_DINGPIN = hero_skill_id("chenqun", "dingpin")
"""陈群（一将成名-2014 / OL）【定品】的全限定技能 id。"""

_CHENQUN_DINGPIN_COST_KEY = "chenqun_dingpin_cost"
"""帧私有：成本已经搬进弃牌堆（搬牌挂起后的续跑不重搬）。"""

_CHENQUN_DINGPIN_JUDGED_KEY = "chenqun_dingpin_judged"
"""帧私有：判定帧已经压出（重入不再压第二张）。"""

_CHENQUN_DINGPIN_SUIT_KEY = "chenqun_dingpin_suit"
"""帧私有：本次判定的**花色**（判定牌读出来后即定格；重入不再读已被弹掉的键）。"""

_CHENQUN_DINGPIN_DRAWN_KEY = "chenqun_dingpin_drawn"
"""帧私有：黑判定那一段的摸牌已经发出（摸牌内联钩子挂起后不重摸）。"""

_CHENQUN_DINGPIN_DONE_KEY = "chenqun_dingpin_done"
"""帧私有：整段效果已收尾（红分支的翻面只做一遍）。"""


def _chenqun_dingpin_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """「一名**已受伤**的角色」= 存活 ∧ ``hp < hp_max``（**含自己**），再剔除本回合禁令。

    「已受伤」只看 ``hp < hp_max``，不看"上限有没有被减过"（账本 L741）。签名与
    :data:`SeatPool` 对齐（``frame`` / ``chosen`` 对静态池无意义）。
    """
    del frame, chosen
    barred = set(state.player(owner).dingpin_barred_targets)
    return tuple(
        player.seat
        for player in state.players
        if player.alive and player.hp < player.hp_max and player.seat not in barred
    )


def _chenqun_dingpin_has_cost(state: GameState, owner: int) -> bool:
    """付得起吗：**手牌里**至少有一张不在黑名单里的牌（装备区的牌**不算**代价）。"""
    excluded = set(_dingpin_cost_face(state, None, owner, ()))
    return any(card_id not in excluded for card_id in state.player(owner).hand)


def _chenqun_dingpin_x(state: GameState, seat: int) -> int:
    """X = 该角色**已损失**的体力值 = ``hp_max - hp``（判定后现算；防御式夹到 ≥ 0）。

    已受伤是**发动前提** ⇒ 正常路径恒 ≥ 1；唯一能变成 0 的路径是"判定窗口内目标被治满"
    （Q-C2 = 判定后现算的后果），那时不摸、禁令照写。
    """
    player = state.player(seat)
    return max(player.hp_max - player.hp, 0)


def _chenqun_dingpin_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：付得起（还有一类没用过）∧ 还有一名没被禁的**已受伤**角色。

    ``once_per_phase=False``：牌面没有"每阶段一次"的上限，次数由"大类用掉一种就少一种"
    自己限定 ⇒ 不读也不落 ``_USED`` 位（与界版同一姿态）。
    """
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if not _chenqun_dingpin_has_cost(state, ctx.subject):
        return current
    if not _chenqun_dingpin_targets(state, None, ctx.subject, ()):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _chenqun_dingpin_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：弃成本 → 判定 → 按**颜色**两分支（黑：摸 X + 禁令 / 红：你翻面）。

    每个可挂起点各一个帧私有游标：成本搬牌（内联 ``MOVE_AFTER``）、判定帧、摸牌
    （内联"获得牌后"钩子）、红分支的翻面 ⇒ 重入既不重做也不漏做。判据取判定牌的
    **最终花色**（改判后那张）：黑色（♠ / ♣）与红色（♥ / ♦）互斥且穷尽；
    花色为空 ⇒ 两段都不成立（fail-closed，账本 L896）。
    """
    state = host.state
    owner = frame.data["source"]
    cards = answers["card"]
    seats = answers["seat"]
    assert isinstance(cards, tuple) and isinstance(seats, tuple)
    target = int(seats[0])
    if not frame.data.get(_CHENQUN_DINGPIN_COST_KEY):
        if (
            _move_to_discard(host, frame, cards, owner=owner, key="chenqun_dingpin:cost")
            == "stay"
        ):
            return "stay"
        frame.data[_CHENQUN_DINGPIN_COST_KEY] = True
    if not frame.data.get(_CHENQUN_DINGPIN_JUDGED_KEY):
        frame.data[_CHENQUN_DINGPIN_JUDGED_KEY] = True
        host.open_skill_judgment(frame, target, CHENQUN_DINGPIN)
        return "stay"
    if _CHENQUN_DINGPIN_SUIT_KEY not in frame.data:
        judge_card = frame.data.pop(SKILL_JUDGMENT_CARD_KEY, None)
        # 同帧的布尔结果只有本技能读（判定刚开、没有别人写），取完即弹。
        frame.data.pop("skill_result", None)
        frame.data[_CHENQUN_DINGPIN_SUIT_KEY] = (
            None if judge_card is None else judge_card.suit
        )
    if frame.data.get(_CHENQUN_DINGPIN_DONE_KEY):
        return None
    suit = frame.data[_CHENQUN_DINGPIN_SUIT_KEY]
    color = color_of_suit(suit) if suit is not None else None
    if color is Color.RED:
        frame.data[_CHENQUN_DINGPIN_DONE_KEY] = True
        # 「红色，你翻面」：♥ 与 ♦ 同路；翻面是 toggle（账本 L783，唯一写入口）。
        host.set_flipped(frame, owner, not state.player(owner).flipped)
        return None
    if color is Color.BLACK:
        if not frame.data.get(_CHENQUN_DINGPIN_DRAWN_KEY):
            frame.data[_CHENQUN_DINGPIN_DRAWN_KEY] = True
            # 目标在判定结算中阵亡 ⇒ 不摸（禁令照写，牌面无条件）。
            if state.player(target).alive:
                amount = _chenqun_dingpin_x(state, target)
                if amount > 0:
                    control = host.draw_for_hand(frame, target, amount)
                    if control == "stay":
                        return "stay"
        # 禁令照写：目标已阵亡时对死者无意义但无害；不额外判活以免"死后复活"类将来机制漏判。
        host.bar_dingpin_target(owner, target)
    frame.data[_CHENQUN_DINGPIN_DONE_KEY] = True
    return None


CHENQUN_DINGPIN_FLOW = SkillFlow(
    name="chenqun_dingpin",
    steps=(
        PickCards(
            # 「一张**手牌**」⇒ 只有手牌区（与【青囊】同值；**不**照界版扩成 HAND ∪ EQUIP）。
            zones=(Zone.HAND,),
            lo=1,
            hi=1,
            key="card",
            # 黑名单与区域正交：复用界版的同一条读取面（不新造筛子）。
            exclude_cards=_dingpin_cost_face,
        ),
        PickSeats(lo=1, hi=1, pool=_chenqun_dingpin_targets, key="seat"),
    ),
    effect=_chenqun_dingpin_effect,
    once_per_phase=False,
)
"""【定品】（陈群 / OL）两步流水线：弃一张手牌（大类没用过）→ 一名已受伤角色判定 → 黑 / 红两分支。"""


# ---------------------------------------------------------------------------
# 界顾雍移动版【慎行】（界一将成名-2014·移动版；jie-yijiang-2014-mobile 票 02）
#
# 牌面（用户 `技能.txt` 逐字；移动版官网同义，见票面 §0.1）：
#
#     出牌阶段限X次（X为你的体力值），你可以弃置两张牌，然后若这两张牌的颜色相同，
#     则你摸一张牌，否则你摸两张牌。
#
# 用户 2026-11-09 签的落点（票面 Q1）：「限X次」的计数落 ``skill_state`` 的 4 位计数位段
# （``catalog._PHASE_USE_SHIFT`` = 32），不在 ``Player`` 上另开座位字段。三条判据：
# - **X 是动态量**（账本 L776⑤）：每次判可用时按**当下体力值**现算（掉血后上限跟着缩）；
# - **次数上限不是"每阶段一次"**：``COUNT_LIMIT`` 是"这张牌还能用几次"、``_USED`` 位是
#   "用过没有"，两者都表达不了 X > 2 ⇒ 本技能走 ``once_per_phase=False`` + 自己的计数位段；
# - 「颜色相同」= 两张的**大色**（红 / 黑）相同；任一张没有颜色 ⇒ 比较不成立（fail-closed，
#   账本 L896）⇒ 走"否则"那一支（摸两张）。
# ---------------------------------------------------------------------------

SHENXING = hero_skill_id("jie_guyong_mobile", "shenxing")
"""界顾雍移动版【慎行】的全限定技能 id（界一将成名-2014·移动版）。"""

_SHENXING_STARTED_KEY = "shenxing_started"
"""帧私有：本阶段次数已经 +1（搬牌挂起后的续跑不重复计数）。"""

_SHENXING_DRAWN_KEY = "shenxing_drawn"
"""帧私有：摸牌那一段已经发出（摸牌内联钩子挂起后不重摸）。"""


def _phase_use_total(state: GameState, owner: int, skill_id: str) -> int:
    """本出牌阶段该实例已经发动几次（4 位计数位段，见 ``catalog._PHASE_USE_SHIFT``）。"""
    return (_phase_flags(state, owner, skill_id) & _PHASE_USE_MASK) >> _PHASE_USE_SHIFT


def _bump_phase_use(state: GameState, owner: int, skill_id: str) -> int:
    """把"本阶段发动次数"+1（幂等位移；饱和在 15 —— X 是体力值，正常到不了上限）。

    复位点是既有的 :func:`~sgs.skills.catalog.reset_phase_skill_state`（出牌阶段起点清
    ``_PHASE_STATE_MASK`` 里的位段），故不需要新的复位时机。
    """
    key = _skill_key(state, owner, skill_id)
    if key is None:
        return 0
    flags = state.skill_state.get(key, 0)
    used = (flags & _PHASE_USE_MASK) >> _PHASE_USE_SHIFT
    if used >= 0b1111:
        return used
    state.skill_state[key] = (flags & ~_PHASE_USE_MASK) | ((used + 1) << _PHASE_USE_SHIFT)
    return used + 1


def _shenxing_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：付得起（手牌 ∪ 装备区 ≥ 2 张）∧ 本阶段次数未满 X（X = 当下体力值）。"""
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    player = state.player(ctx.subject)
    if len(player.hand) + len(player.equip) < 2:
        return current
    if _phase_use_total(state, ctx.subject, ctx.skill_id) >= player.hp:
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _shenxing_same_color(state: GameState, cards: tuple[int, ...]) -> bool:
    """这两张牌的颜色是否相同（任一张无颜色 ⇒ **不成立**，走"否则"那一支）。"""
    colors = {color_of_suit(state.card(int(card_id)).suit) for card_id in cards}
    return len(colors) == 1 and None not in colors


def _shenxing_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：记一次本阶段已用 → 弃两张 → 同色摸 1 / 否则摸 2。"""
    state = host.state
    owner = frame.data["source"]
    cards = answers["card"]
    assert isinstance(cards, tuple) and len(cards) == 2, "代价恰好两张"
    if not frame.data.get(_SHENXING_STARTED_KEY):
        # 次数在**提交点**落（与界【势斩】同一姿态）：步骤阶段取消不消耗次数。
        frame.data[_SHENXING_STARTED_KEY] = True
        _bump_phase_use(state, owner, SHENXING)
    if _move_to_discard(host, frame, cards, owner=owner, key="shenxing:cost") == "stay":
        return "stay"
    if not frame.data.get(_SHENXING_DRAWN_KEY):
        frame.data[_SHENXING_DRAWN_KEY] = True
        count = 1 if _shenxing_same_color(state, cards) else 2
        control = host.draw_for_hand(frame, owner, count)
        if control == "stay":
            return "stay"
    return None


SHENXING_FLOW = SkillFlow(
    name="shenxing",
    steps=(
        PickCards(zones=(Zone.HAND, Zone.EQUIP), lo=2, hi=2, key="card"),
    ),
    effect=_shenxing_effect,
    # 次数由 `_phase_use_count` 自己数（见上），执行器不自动落 `_USED`。
    once_per_phase=False,
)
"""【慎行】的单步流水线：弃两张（手牌 ∪ 装备区）→ 同色摸 1 / 否则摸 2。"""


# ---------------------------------------------------------------------------
# 顾雍（一将成名-2014 / OL）【慎行】（yijiang-2014 票 03）
#
# 牌面（用户 `技能.txt` 逐字；OL 官网同值，票面 §0.1）：
#
#     出牌阶段，你可以弃置两张牌，然后摸一张牌。
#
# 与界顾雍移动版【慎行】**同短 id、牌面不同**（A4），用户 2026-11-09 签 Q-G1 = A：
#
# - **无次数上限**：牌面没有「出牌阶段限一次」⇒ 同一出牌阶段只要付得起就能再发动
#   （规则 §3.5 L185「限制来自标注」+ 账本 L652 的【仁德】同句裁定）⇒
#   ``_can_offer(..., once_per_phase=False)`` + ``SkillFlow(once_per_phase=False)``；
#   本版**没有**界版那套「本阶段发动次数」计数位段（``_phase_use_total`` 与本技能无关）；
# - **恒摸一张**：牌面没有颜色那一句 ⇒ 不读 ``color_of_suit``、没有同色 / 异色的分支
#   （界版的 L974 不适用于本版）；
# - 「两张牌」的区域默认 = 手牌 + 装备区（账本 L775② + L674），两张可跨区各取一张。
#
# 文案**各自逐字声明**在 ``ActiveSkill(...)`` 上（声明级覆盖优先于 ``_REQUIREMENTS`` /
# ``_STEP_REQUIREMENTS`` 的短 id 行，那两行是界版那一份、一字不改）；``SkillFlow.name``
# 也另起（``guyong_shenxing``），因为 ``tests/test_ask_points.py`` 机械核"全部模块级 flow 的
# name 两两不同"，而界版已占 ``"shenxing"``。
# ---------------------------------------------------------------------------

_GUYONG_SHENXING_DRAWN_KEY = "guyong_shenxing_drawn"
"""帧私有：摸牌那一段已经发出（摸牌内联「获得牌后」钩子挂起后不重摸）。"""


def _guyong_shenxing_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：付得起（手牌 ∪ 装备区 ≥ 2 张）。**没有次数上限**，故每次询问都重新进池。"""
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    player = state.player(ctx.subject)
    if len(player.hand) + len(player.equip) < 2:
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _guyong_shenxing_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：弃两张（按来源区分组）→ 恒摸一张（无判据、无分支）。"""
    owner = frame.data["source"]
    cards = answers["card"]
    assert isinstance(cards, tuple) and len(cards) == 2, "代价恰好两张"
    if (
        _move_to_discard(host, frame, cards, owner=owner, key="guyong_shenxing:cost")
        == "stay"
    ):
        return "stay"
    if not frame.data.get(_GUYONG_SHENXING_DRAWN_KEY):
        # 游标在搬牌**之后**、摸牌**之前**落位：弃置内联的「失去牌后」钩子挂起时，
        # 续跑既不会重弃、也不会漏摸；摸牌自己内联挂起时则由本标记挡住第二次。
        frame.data[_GUYONG_SHENXING_DRAWN_KEY] = True
        control = host.draw_for_hand(frame, owner, 1)
        if control == "stay":
            return "stay"
    return None


GUYONG_SHENXING_FLOW = SkillFlow(
    name="guyong_shenxing",
    steps=(
        PickCards(zones=(Zone.HAND, Zone.EQUIP), lo=2, hi=2, key="card"),
    ),
    effect=_guyong_shenxing_effect,
    # 牌面没有「出牌阶段限一次」⇒ 执行器不落 `_USED` 位（本版也**没有**别的计数位段）。
    once_per_phase=False,
)
"""顾雍【慎行】的单步流水线：弃两张（手牌 ∪ 装备区）→ 恒摸一张。"""


# ---------------------------------------------------------------------------
# 界华佗【除疠】（M6 票 18）：任意名势力互异的其他角色 → 各弃一张；黑桃者各摸一张
#
# §十九 L2200–L2201：
#
#     除疠：出牌阶段限一次，你可以选择任意名势力各不相同的其他角色，然后弃置你和这些
#           角色的各一张牌。因此被弃置黑桃牌的角色各摸一张牌。
#
# 三条裁定（票面 `## 已知歧义`，写进 `06`（§5「程序化约定与偏离一手」））：
#
# - **目标组合** = 任意名、**势力互异**、**不含自己**、**至少 1 名**（0 目标非法）；
#   势力重复 / 不含自己 / 0 目标各有正反例（``tests/test_hero_jie_qun.py``）；
# - 牌面**没写**"区域内"（写的是"各一张牌"）⇒ 按 `GLOSSARY.md`「区域默认」= 手牌 + 装备，
#   不含判定区（与【利驭】/【趫猛】这两条明写"区域内 / 区域里"的技能分列）；
# - 弃哪一张由**发动者**（华佗）选：手牌是给发动者看的隐藏槽（与拆 / 顺同姿态）。
#
# **为什么不是一条纯声明式流水线**：目标是"任意名"（``PickSeats`` 可以），但每种目标
# 各问一次"弃哪张"的循环不是步骤语言里的一步（步骤只表达一次选择），故选牌循环住在
# 提交点里（与【苦肉】/【国色】的"零步提交 + 手写询问"同姿态）。
# ---------------------------------------------------------------------------

CHULI = hero_skill_id("jie_huatuo", "chuli")
"""界华佗【除疠】的全限定技能 id（§十九 L2200–L2201）。"""

_ASK_CHULI_CARD = "hero.jie_huatuo.chuli.card"
"""手写询问位置：第 ``i`` 名角色（0 = 自己）的那张成本牌。"""

_CHULI_PICKS = "chuli_picks"
"""帧私有：座位 → 已经选定的那张成本牌（逐座选牌 / 弃置交错推进的进度）。"""

_CHULI_DISCARDED = "chuli_discarded"
"""帧私有：已经弃置的座位（元组）。重入时从还没弃的那一座接着搬。"""

_CHULI_DRAWN = "chuli_drawn"
"""帧私有：黑桃摸牌已经处理过的座位（含"不是黑桃 / 已阵亡跳过"，重入不重复摸）。"""

_CHULI_MAX_TARGETS = len(Kingdom)
"""**任意名**的上界 = 势力闭集的成员数（自己之外的每个势力至多一名）。"""


def _chuli_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """可选目标：存活、不含自己、**势力与已选目标互异**、且**有牌可弃**（手牌 ∪ 装备）。

    ``chosen`` 由步骤执行器逐次传入 ⇒ "势力互异"不需要在提交点再判一次。
    """
    del frame
    used = {state.player(seat).kingdom for seat in chosen}
    return tuple(
        player.seat
        for player in state.players
        if player.alive
        and player.seat != owner
        and player.kingdom not in used
        and (player.hand or player.equip)
    )


def _chuli_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：本阶段没用过 ∧ 自己付得起一张 ∧ 至少有一名可选目标。"""
    if not _can_offer(state, ctx):
        return current
    me = state.player(ctx.subject)
    if not (me.hand or me.equip):
        return current
    if not _chuli_targets(state, None, ctx.subject, ()):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _chuli_face(host: Any, seat: int, owner: int):
    """第 ``seat`` 名角色的选牌面：自己的手牌可见、别人的手牌是隐藏槽。"""
    return host.selection_face(
        seat, (Zone.HAND, Zone.EQUIP), reveal_hand=(seat == owner)
    )


def _chuli_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：目标一次选齐之后，**逐目标**「问一张 → 立刻弃置 → 黑桃者摸一张」。

    目标顺序 = ``(owner, *answers["seat"])``（自己先、其余按座位答案序）。这一步是
    **行为改动**（dead-actor-in-flight 票 03 / spec §1.4 末尾的"除疠实现偏差"）：旧实现
    先把所有座位的牌问完、再统一搬，于是第 k 个座位弃置时触发的"失去牌后"钩子把使用者
    打死之后，第 k+1 个座位的牌**仍然会被弃置**——与用户 2026-11-25 的更正不符。

    逐座进度落在帧私有里（:data:`_CHULI_PICKS` / :data:`_CHULI_DISCARDED` /
    :data:`_CHULI_DRAWN`）：选牌询问 / 搬牌（内联 ``MOVE_AFTER``）/ 摸牌（"获得牌后"
    钩子）都可能在中间挂起，重入时既不重问、不重搬、不重摸，也不跳过下一座。

    中途阵亡的三条读法（spec §1.4 第 15 行）：

    - 使用者（询问者）阵亡 ⇒ 下一次 ``ask_selection`` 返回 ``Cancelled``（01 的引擎闸，
      不是空选、不是 ``Pass``）⇒ 本效果就此收口，第 k+1 个座位起不能再选牌弃置；
    - **已弃置的牌留下**（不回滚）；已弃置牌的黑桃摸牌照常，**死者自己那张跳过**（死者
      不再摸）；
    - 已死目标**跳过**（不选、不弃、不摸），但不中止整条效果——后面的座位照常。
    """
    owner = frame.data["source"]
    seats = (owner, *answers["seat"])
    picked: dict[int, int] = frame.data.setdefault(_CHULI_PICKS, {})
    discarded = tuple(frame.data.get(_CHULI_DISCARDED, ()))
    drawn = tuple(frame.data.get(_CHULI_DRAWN, ()))
    for index, seat in enumerate(seats):
        if seat in drawn:
            continue
        if not host.state.player(seat).alive:
            # 已阵亡的目标：不选、不弃、不摸；也不中止整条效果（Q5 / Q1）。
            continue
        card_id = picked.get(seat)
        if card_id is None:
            cards = host.ask_selection(
                frame,
                owner=_ASK_CHULI_CARD,
                key=f"chuli:card:{index}",
                actor=owner,
                timing=Timing.PHASE_PLAY_IDLE,
                spec=SelectionSpec(
                    zones=(Zone.HAND, Zone.EQUIP), total=(1, 1), optional=False
                ),
                build_face=lambda seat=seat: _chuli_face(host, seat, owner),
            )
            if host.suspended(cards):
                return "stay"
            if host.cancelled(cards):
                # 询问者（使用者）已在前面某一座弃置后阵亡：取消 ≠ 空选 ⇒ 收口。
                return None
            if not cards:
                # 面上没有牌（重入时区域可能已变）：这一座不搬、也不中止后面的座位。
                drawn = (*drawn, seat)
                frame.data[_CHULI_DRAWN] = drawn
                continue
            card_id = int(cards[0])
            picked[seat] = card_id
        if seat not in discarded:
            control = host.move_in_frame(
                frame,
                host.state.refs((card_id,)),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=seat,
                actor=owner,
            )
            if control == "stay":
                return "stay"
            discarded = (*discarded, seat)
            frame.data[_CHULI_DISCARDED] = discarded
        # 黑桃摸牌。"已摸"位记在**摸牌之前**：``draw_for_hand`` 先搬牌再内联派发
        # "获得牌后"钩子，挂起续跑时不能再从牌堆摸第二张。
        drawn = (*drawn, seat)
        frame.data[_CHULI_DRAWN] = drawn
        if (
            host.state.player(seat).alive
            and host.state.card(card_id).suit == Suit.SPADE.value
        ):
            if host.draw_for_hand(frame, seat, 1) == "stay":
                return "stay"
    return None


CHULI_FLOW = SkillFlow(
    name="chuli",
    steps=(
        PickSeats(
            lo=1,
            hi=_CHULI_MAX_TARGETS,
            pool=_chuli_targets,
            # **一次选齐**（table-ux-overhaul 票 13）：``hi > 1 ∧ not ordered`` ⇒ 执行器走
            # ``Engine.ask_seats``（``SELECT_OPTIONS`` + 不枚举档），答案是一个座位集合。
            # "势力互异"由票 11 的**预览**按同一份 ``_chuli_targets(state, frame, owner,
            # chosen)`` 现算置灰（每变一次选择问一次后端），不在前端另推规则。
            # 这一步不放宽任何规则：执行器仍按前缀池复核答案、校验器与副动入口读同一个
            # ``pool(chosen)`` —— 越池的集合两边都拒。
            ordered=False,
            # bug-batch 票 13：**保留点击序**（答案的次序 = 弃牌 / 摸牌的结算序）。它与
            # 上面那条 ``ordered`` 是两条轴（``ordered`` 管"逐座问 / 一次问齐"的形状），
            # 这里只把 ``Engine.ask_seats`` 的 ``ordered`` 打开，不动形状判据。
            preserve_order=True,
            optional=True,
            key="seat",
        ),
    ),
    effect=_chuli_effect,
)
"""【除疠】的流水线：选任意名势力互异的其他角色（≥1）→ 提交点里逐名问成本牌并立刻弃置。

``hi`` = 势力闭集的大小：目标数受"势力互异"收住，故这是结构上界而不是拍脑袋的数。
逐目标的顺序 / 中途阵亡读法见 :func:`_chuli_effect`（dead-actor-in-flight 票 03）。
"""


# ---------------------------------------------------------------------------
# 界华雄【势斩】（M6 票 18）：出牌阶段限两次，令一名其他角色视为对你使用一张【决斗】
#
# §十九 L2220–L2221：
#
#     势斩：出牌阶段限两次，你可以令一名其他角色视为对你使用一张【决斗】。
#
# **"限两次"不是 `_USED` 一位能表达的**：`_USED` 是"限一次"的位（A 族七条），限两次
# 需要第二档。位 14 由 catalog 的 :data:`~sgs.skills.catalog._USED_SECOND` 持有，
# 与 `_USED` 成对读出"本阶段用了几次"；两者都在阶段掩码里，出牌阶段开始统一复位。
# 本技能因此走 ``once_per_phase=False``（执行器不自动落位），由提交点自己数。
#
# "视为对你使用【决斗】"：使用者 = 被指定的其他角色、目标 = 华雄（决斗由**目标**先响应）。
# 虚拟【决斗】与【离间】共用 :func:`~sgs.skills.virtual.pure_virtual_card` 的构造，
# 走同一条真使用 / 真响应窗口，不另造"决斗"分支。
# ---------------------------------------------------------------------------

SHIZHAN = hero_skill_id("jie_huaxiong", "shizhan")
"""界华雄【势斩】的全限定技能 id（§十九 L2220–L2221）。"""

_SHIZHAN_STARTED = "shizhan_started"
"""帧私有：虚拟【决斗】已经开出（重入不重复开）。"""


def _phase_use_count(state: GameState, owner: int, skill_id: str) -> int:
    """本阶段该实例已经发动几次（``_USED`` 与 :data:`_USED_SECOND` 两位之和）。"""
    flags = _phase_flags(state, owner, skill_id)
    return (1 if flags & _USED else 0) + (1 if flags & _USED_SECOND else 0)


def _shizhan_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """可选目标：任意**其他**存活角色（单选；座位序 = 玩家序）。"""
    del frame, chosen
    return _other_alive_seats(state, owner)


def _shizhan_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：本阶段不足两次 ∧ 场上还有别的存活角色。"""
    if ctx.card is not None or ctx.owner != ctx.subject:
        return current
    if ctx.scope is not CandidateScope.PLAY:
        return current
    if _phase_use_count(state, ctx.owner, ctx.skill_id) >= 2:
        return current
    if not _other_alive_seats(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _shizhan_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：记一次本阶段已用，再让被指定者视为对华雄使用【决斗】。"""
    owner = frame.data["source"]
    target = int(answers["seat"][0])
    if not frame.data.get(_SHIZHAN_STARTED):
        if _phase_flags(host.state, owner, SHIZHAN) & _USED:
            _mark_phase(host.state, owner, SHIZHAN, _USED_SECOND)
        else:
            _mark_phase(host.state, owner, SHIZHAN, _USED)
        frame.data[_SHIZHAN_STARTED] = True
        host.start_use(
            pure_virtual_card(host.state, "duel"),
            source=target,
            targets=(owner,),
            use_timing=Timing.PHASE_PLAY_IDLE,
        )
    return None


SHIZHAN_FLOW = SkillFlow(
    name="shizhan",
    steps=(PickSeats(lo=1, hi=1, pool=_shizhan_targets, key="seat"),),
    effect=_shizhan_effect,
    # 次数由提交点自己数（见上）：执行器的 `_USED` 只表达"限一次"。
    once_per_phase=False,
)
"""【势斩】的流水线：选一名其他角色 → 其视为对华雄使用【决斗】（每阶段至多两次）。"""


# ---------------------------------------------------------------------------
# 貂蝉【离间】：弃 1 张牌 + 两名男性角色 → 视为其中一名对另一名使用【决斗】
# ---------------------------------------------------------------------------


def _lijian_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    if not _can_offer(state, ctx):
        return current
    player = state.player(ctx.subject)
    cards = (*player.hand, *player.equip)
    if not cards or not _lijian_partners(state, ctx.subject):
        return current
    # 票 01 / W4-2：候选**恒为一条骨架**（不再烘"牌 × 有序男性对"），且它立刻被引擎从
    # 已翻预发动的技能里删掉——弃哪张、谁是使用者、谁是目标由该版的 ``*LIJIAN_FLOW``
    # 三步清单表达（标准版先使用者、界版先目标，M6 评审）；故候选数与手牌数、场上男性数
    # 无关，``CANDIDATE_CAP`` 的降级路径对【离间】不再触发。
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _lijian_males(state: GameState, owner: int) -> tuple[int, ...]:
    """【离间】的可选男性角色（不含发动者自己；座位序 = 玩家序，确定性）。"""
    return tuple(
        p.seat
        for p in state.players
        if p.alive and p.gender is Gender.MALE and p.seat != owner
    )


def _lijian_partners(state: GameState, owner: int) -> dict[int, tuple[int, ...]]:
    """**合法的有序对**：使用者 → 可作为其【决斗】目标的男性（受害者一侧走真牌同一条链）。

    这张表是两步座位询问的**共同真源**，也承担"付不起就不进池"的旧语义：

    - 只为**至少有一个合法受害者**的男性开"使用者"这一问（否则第二步的池为空，
      参与者会收到一个没有候选的询问——AI 直接抛错）；
    - 受害者池直接取表里的那一项，故【空城】这类"不能成为目标"的锁定技照常出池。
    """
    duel = pure_virtual_card(state, "duel")
    males = _lijian_males(state, owner)
    return {
        user: victims
        for user in males
        if (
            victims := tuple(
                victim
                for victim in males
                if victim != user and victim in check_targets(state, user, duel)
            )
        )
    }


def _lijian_users(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """步 2 的池：**至少有一个合法受害者**的男性（座位序）。"""
    del frame, chosen
    return tuple(_lijian_partners(state, owner))


def _lijian_victims(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """步 3 的池：步 2 选中那名**使用者**的合法受害者（真牌 ``check_targets`` 链）。

    池依赖前序答案 ⇒ 从 :func:`~sgs.skills.flow._with_answers` 挂上的
    ``frame.data["preactivation_answers"]`` 读（清单渲染与校验器共用的唯一通道，W4-1）。
    没有前序答案（清单退化 / 尚未选使用者）⇒ 空池，宁可少给候选也不瞎猜。
    """
    del chosen
    answers = (getattr(frame, "data", {}) or {}).get("preactivation_answers") or {}
    users = answers.get("user") or ()
    if not users:
        return ()
    return _lijian_partners(state, owner).get(int(users[0]), ())


def _lijian_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """**界版**步 2 的池：**至少有一名合法使用者**的男性（能当【决斗】目标的人，座位序）。

    与标准版步 2（使用者池）是同一张 :func:`_lijian_partners` 表的两侧：标准版取**键**
    （使用者）、界版取**值的并集**（目标）。顺序 = 玩家序（表本身的键序也是玩家序）。
    """
    del frame, chosen
    targetable = {
        victim for victims in _lijian_partners(state, owner).values() for victim in victims
    }
    return tuple(seat for seat in _lijian_males(state, owner) if seat in targetable)


def _jie_lijian_users(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """**界版**步 3 的池：**已选中那名目标**的合法使用者（座位序）。

    池依赖前序答案 ⇒ 读 ``preactivation_answers`` 的 **``victim``** 那一栏（标准版读的是
    ``user`` 栏，两版的两次座位询问正好反过来）：§十九 L2212–L2214「依次选择两名男性其他
    角色，令**后者**视为对**前者**使用一张不能被响应的【决斗】」——第一次点的是"前者"
    （【决斗】的目标），第二次点的才是"后者"（使用者）。没有前序答案 ⇒ 空池。
    """
    del chosen
    answers = (getattr(frame, "data", {}) or {}).get("preactivation_answers") or {}
    targets = answers.get("victim") or ()
    if not targets:
        return ()
    target = int(targets[0])
    return tuple(
        user for user, victims in _lijian_partners(state, owner).items() if target in victims
    )


def _lijian_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：弃成本 → 使用者对其受害者发起【决斗】。

    三步都只收集：牌直到这里才搬进弃牌堆（取消 / 校验失败 ⇒ 手牌原样）。``_USED`` 由
    执行器的 ``on_commit`` 在 ``effect`` 之前落位（``once_per_phase=True``），故本函数
    不重复记账。

    **标准 / 界两版共用本函数**：界貂蝉（``frame.data["skill_id"] == JIE_LIJIAN``）把这条
    虚拟【决斗】标成**不可响应**（全场档 ``Tag.UNRESPONSIVE``）；标准版一字不改。两版的
    **选择序不同**（标准版先使用者、界版先目标），但答案键相同 ⇒ 这里读
    ``answers["user"]`` / ``answers["victim"]`` 不必分叉。
    """
    owner = frame.data["source"]
    user_seat = int(answers["user"][0])
    victim_seat = int(answers["victim"][0])
    if _move_to_discard(host, frame, answers["card"], owner=owner, key="lijian:cost") == "stay":
        return "stay"
    if frame.data.get(_LIJIAN_STARTED):
        return None
    frame.data[_LIJIAN_STARTED] = True
    # 使用者与目标已按同一条 ``check_targets`` 链定下，故这里不再重查"能否使用"的常规
    # 合法性，只走【决斗】自己的结算链——伤害来源随使用者（不是貂蝉）。
    duel = host.start_use(
        pure_virtual_card(host.state, "duel"),
        source=user_seat,
        targets=(victim_seat,),
        use_timing=Timing.PHASE_PLAY_IDLE,
    )
    if frame.data.get("skill_id") == JIE_LIJIAN:
        add_tag(duel, Tag.UNRESPONSIVE)
    return None


LIJIAN_FLOW = SkillFlow(
    name="lijian",
    steps=(
        PickCards(zones=(Zone.HAND, Zone.EQUIP), lo=1, hi=1, key="card"),
        PickSeats(lo=1, hi=1, pool=_lijian_users, key="user"),
        PickSeats(lo=1, hi=1, pool=_lijian_victims, key="victim"),
    ),
    effect=_lijian_effect,
)
"""【离间】的三步流水线（票 01 手写 → W4-2 声明式）：弃 1 张牌 → 使用者 → 目标。

顺序即语义：第一次点的是【决斗】**使用者**、第二次点的才是**目标**（有序性由步骤次序
承担，不靠按钮文案）。受害者池读前序答案（使用者），故清单按前序选项逐行下发
（:func:`~sgs.skills.flow.manifest` 的逐选项子池）。
"""


# ---------------------------------------------------------------------------
# 界貂蝉【离间】（M6 票 07）：**不能被响应**的虚拟【决斗】
#
# §十九 L2212–L2214：离间：出牌阶段限一次，你可以弃置一张牌，依次选择两名男性其他
# 角色，令后者视为对前者使用一张**不能被响应**的【决斗】。
#
# "不能被响应" = **响应窗口不产生**（否定分类第 4 层）：无懈询问不出现，决斗双方也都
# 不能打出【杀】。落点 = 帧标签袋的 ``Tag.UNRESPONSIVE``（全场档，与【铁骑】逐目标档
# 同一个标签、同一条读取面）：引擎的"生效前"窗口见到它就不再发无懈询问，决斗效果
# 见到它就不再发【杀】响应询问——两处都是**既有消费者**按标签跳过窗口，不是本技能
# 自己把结算短路。故【决斗】照常结算（受害者直接判负、受到 1 点伤害），"不可响应"
# 不是"抵消"。`06`（§5「程序化约定与偏离一手」）另记一条裁定：它**不**挡"生效时"类技能
# （如【谦逊】）的介入。
#
# 界版与标准版的**选择序相反**（M6 评审订正）：§十九 L2212–L2214「依次选择两名男性其他
# 角色，令**后者**视为对**前者**使用一张不能被响应的【决斗】」——第一次点的是【决斗】
# **目标**（前者）、第二次点的才是**使用者**（后者）；标准版 §九 的牌面不指定次序
# （本仓既有口径 = 先使用者、后目标）。故两版各一条 ``SkillFlow``：步骤键不变
# （``user`` / ``victim``），差别只在两次座位询问的次序与池的方向；**提交点仍是同一个**
# （``_lijian_effect`` 读同一套答案键，且界版多挂 ``Tag.UNRESPONSIVE``）。分步文案随
# 各自的 ``SkillDef.step_requirements`` 下发，界面因此画得出"先点目标、后点使用者"。
# ---------------------------------------------------------------------------

JIE_LIJIAN = hero_skill_id("jie_diaochan", "lijian")
"""界貂蝉【离间】的全限定技能 id（§十九 L2212–L2214）。"""

_LIJIAN_STARTED = "lijian_started"
"""帧私有：这次发动已经开出虚拟【决斗】（重入不重复开第二次）。"""

JIE_LIJIAN_FLOW = SkillFlow(
    name="jie_lijian",
    steps=(
        PickCards(zones=(Zone.HAND, Zone.EQUIP), lo=1, hi=1, key="card"),
        PickSeats(lo=1, hi=1, pool=_lijian_targets, key="victim"),
        PickSeats(lo=1, hi=1, pool=_jie_lijian_users, key="user"),
    ),
    effect=_lijian_effect,
)
"""界【离间】的三步流水线：弃 1 张牌 → **目标** → **使用者**（§十九 L2212–L2214 的次序）。

与 :data:`LIJIAN_FLOW` 只差两次座位询问的次序 / 池：第一次点的是【决斗】**目标**（令后者
对"前者"使用），第二次点的是**使用者**。受害者池（界版的步 2）取 ``_lijian_partners``
的值的并集，使用者池（界版步 3）读前序答案 ``victim``——清单的逐选项子池因此逐目标
下发。流水线名带 ``jie_`` 前缀，与界【仁德】/【突袭】同一口径（``_activation_belongs``
按流水线名判归属）。
"""


# ---------------------------------------------------------------------------
# 孙尚香【结姻】：弃 2 张手牌 + 一名已受伤男性 → 你与其各回复 1 点
#
# 票 03：本技能是 :class:`SkillFlow` 的**第三个实例**（【离间】手写、【青囊】声明式），
# 也是确认"``PickCards(lo, hi)`` 能表达恰好 2 张"的那一个：``lo=hi=2`` ⇒
# ``SelectionSpec(total=(2, 2))`` 只枚举恰好两张的组合。旧的"两维过闸降级为顺序多轮"
# 分支已删除（同一个技能不再有两种交互形状）；那批零调用原语也在 W6-06a 一并清掉。
# ---------------------------------------------------------------------------


def _jieyin_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """【结姻】的可选目标：**已受伤的男性**、存活、不含发动者自己，座位序。

    签名与 :data:`SeatPool` 对齐（``chosen`` 对单选无意义）。付不起就不进池：池为空时
    候选根本不产出（:func:`_jieyin_offers`），不会发出没有候选的询问。
    """
    del frame, chosen
    return tuple(
        p.seat
        for p in state.players
        if p.alive
        and p.seat != owner
        and p.gender is Gender.MALE
        and p.hp < p.hp_max
    )


def _jieyin_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    if not _can_offer(state, ctx):
        return current
    if len(state.player(ctx.subject).hand) < 2:
        return current
    if not _jieyin_targets(state, None, ctx.subject, ()):
        return current
    # 票 03：候选**恒为一条骨架**（与【离间】/【青囊】同姿态），不再烘"手牌对 × 目标"。
    # 弃哪两张、救谁改由发动后的步骤流水线问 ⇒ 候选数与手牌数、受伤男性数无关。
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


_JIEYIN_RECOVERED_KEY = "jieyin_recovered"
"""帧私有：本效果体**已经压过几张** ``RECOVER`` 帧（票 08）。

§3.1 的帧私有游标纪律：``_push_recover`` **立即**压帧、帧栈后进先出，故一个效果体里连压
两张会让**后压的**那张先结算；游标记「这次发动已经压到第几张」，续跑据此接着压下一张，
且守卫在压帧**之前**落位（续跑不会把同一张重压一遍）。它同时是
:func:`_jieyin_effect` 里 ``targets`` 元组的下标——"压到第几张"与"压给谁"读同一份声明。
"""


def _jieyin_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：搬两张成本进弃牌堆，再**逐张**压两个回复帧（``_USED`` 已由执行器在调用前落位）。

    票 08（``CODING_STANDARDS.md`` §3.1）：牌面写的是"令一名已受伤的男性角色回复 1 点体力，
    **你**回复 1 点体力"，故目标先结算。旧实现一个效果体里连压两张帧再 ``return None``：
    帧栈后进先出 ⇒ 自己先回复，且"压完第一张帧之后又压第二张"正是 §3.1 禁止的形状。
    修法同白银狮子：压一张 → ``return "stay"`` → 续跑按 :data:`_JIEYIN_RECOVERED_KEY`
    接着压第二张 → ``return "stay"``。

    两张回复的**目标按次序声明在 ``targets`` 里**（第一张给选中的男性角色，第二张给自己）：
    游标是这条声明上的下标，故"压到第几张"与"压给谁"读同一份数据，不是一个计数器加一条
    三元表达式。
    """
    owner = frame.data["source"]
    seats = answers["seat"]
    cards = answers["card"]
    assert isinstance(seats, tuple) and isinstance(cards, tuple)
    if _move_to_discard(host, frame, cards, owner=owner, key="jieyin:cost") == "stay":
        return "stay"
    targets = (int(seats[0]), owner)
    pushed = int(frame.data.get(_JIEYIN_RECOVERED_KEY, 0))
    if pushed >= len(targets):
        return None
    frame.data[_JIEYIN_RECOVERED_KEY] = pushed + 1
    _push_recover(host, frame, source=owner, target=targets[pushed])
    return "stay"


JIEYIN_FLOW = SkillFlow(
    name="jieyin",
    steps=(
        PickCards(zones=(Zone.HAND,), lo=2, hi=2, key="card"),
        PickSeats(lo=1, hi=1, pool=_jieyin_targets, key="seat"),
    ),
    effect=_jieyin_effect,
)
"""【结姻】的两步流水线：一并弃恰好 2 张手牌 → 一名已受伤男性 → 双方各回复 1 点（票 03）。"""


# ---------------------------------------------------------------------------
# 界孙尚香【结姻】（M6 票 17）：一条手牌 或 一张装备牌置入其装备区；较高的摸一张、
# 较低的回复 1 点
#
# §十九 L2189–L2192：
#
#     结姻：出牌阶段限一次，你可以选择一名男性角色，然后你弃置一张手牌或将一张装备牌
#           置入其装备区。若如此做，你与其之中体力值较高的角色摸一张牌，体力值较低的
#           角色回复 1 点体力。
#
# 与标准版是**两条完全不同的收益**（标准 = 弃两张手牌、双方各回复 1 点），故不复用标准
# 流水线：三步为 ``PickSeats``（任意男性角色，**不要求已受伤**）→ ``PickOption``
# （弃一张手牌 / 置一张装备牌，闭集随目标现算）→ ``PickCards``（按选项收窄成本面）。
# 两处裁定写进 `06`（§5「程序化约定与偏离一手」）/ `## Answer`：
#
# - **"一张装备牌" = 手牌 + 装备区里的装备牌**（票 23 用户裁定，推翻票 17 的"只从手牌
#   取"）：牌面没写区域限定，按默认读法（一）③，已经装备着的牌也算一张装备牌。
# - **体力值相同 ⇒ 两种效果都不执行**：牌面写的是"较高的"与"较低的"，相等时两个角色
#   都不满足。发动因此纯亏成本——玩家可以不作这次发动。
# ---------------------------------------------------------------------------

JIE_JIEYIN = hero_skill_id("jie_sunshangxiang", "jieyin")
"""界孙尚香【结姻】的全限定技能 id（§十九 L2189–L2192）。"""

JIE_JIEYIN_DISCARD = "jieyin_discard_hand"
JIE_JIEYIN_EQUIP = "jieyin_place_equipment"
"""界【结姻】的二选一选项：弃一张手牌 / 将一张装备牌置入其装备区。"""

JIE_JIEYIN_OPTIONS: tuple[str, str] = (JIE_JIEYIN_DISCARD, JIE_JIEYIN_EQUIP)
"""选项闭集（顺序 = 牌面两条分支的顺序；**此刻可选哪几项**由 :func:`_jie_jieyin_options`
按目标现算——装备区空槽决定第 2 项存不存在）。"""

_JIE_JIEYIN_PAID_KEY = "jie_jieyin_paid"
_JIE_JIEYIN_DONE_KEY = "jie_jieyin_done"


def _jie_jieyin_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """可选目标：存活的**男性**其他角色，且**下一步至少有一个选项**。

    不要求已受伤；但第 2 步的闭集（:func:`_jie_jieyin_options`：弃一张手牌 / 往目标的
    空槽置一张装备牌）谁也走不通的座位**不进池**。票 01：只按"存活男性"发座位会把
    "第 2 步走不通"的人发给参与者——AI 按关系选中他，``_flow_step_option`` 见空闭集
    取消整条流水线，而取消零副作用、不落 ``_USED``，同一出牌阶段就会无限重来。
    """
    del frame, chosen
    return tuple(
        p.seat
        for p in state.players
        if p.alive
        and p.seat != owner
        and p.gender is Gender.MALE
        and _jie_jieyin_options(state, owner, p.seat)
    )


def _jie_jieyin_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    if not _can_offer(state, ctx):
        return current
    # 目标池已按"第 2 步走得通"收口（:func:`_jie_jieyin_targets`）⇒ 池空即无候选。
    if not _jie_jieyin_targets(state, None, ctx.subject, ()):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _filter_face(
    state: GameState, face: tuple[tuple[Slot, ...], tuple[int, ...]], keep: Any
) -> tuple[tuple[Slot, ...], tuple[int, ...]]:
    """按实体牌谓词收窄一份选择面（槽位与 id 同步过滤，二者保持同序）。"""
    slots, card_ids = face
    kept = [
        (slot, card_id)
        for slot, card_id in zip(slots, card_ids, strict=True)
        if keep(state.card(card_id))
    ]
    return tuple(slot for slot, _ in kept), tuple(card_id for _, card_id in kept)


def _jie_jieyin_slot_free(state: GameState, target: int, card: Any) -> bool:
    """``target`` 的装备区里，``card`` 这个槽位**空着**吗（"置入"不能替换已有装备）。

    牌面写的是"**置入**其装备区"：与"使用装备牌"一样落在空槽上，没有"顶替"这一说。
    目标同槽已有牌 ⇒ 这张牌不是合法成本（用户裁定，票 23）。
    """
    return all(
        state.card(card_id).slot is not card.slot
        for card_id in state.player(target).equip
    )


def _jie_jieyin_equipment_cards(state: GameState, owner: int, target: int) -> tuple[int, ...]:
    """可"置入"目标的装备牌：**手牌 + 装备区**里的装备牌，且目标的同槽**空着**。

    "一张**装备牌**"按默认读法（一）③ = 手牌 + 装备区里的装备牌（用户裁定，票 23）：
    已经装备着的牌也算一张装备牌；但"置入"只能进空槽（:func:`_jie_jieyin_slot_free`），
    故目标同槽已有牌的那几张**不进候选**（非法选项，而不是"替换"）。
    """
    player = state.player(owner)
    return tuple(
        card_id
        for card_id in (*player.hand, *player.equip)
        if (card := state.card(card_id)).slot is not None
        and _jie_jieyin_slot_free(state, target, card)
    )


def _jie_jieyin_options(state: GameState, owner: int, target: int) -> tuple[str, ...]:
    """对**这名目标**此刻走得通的选项：弃手牌（有手牌）/ 置装备（有空槽可放）。

    选项集依赖目标（装备区空槽）⇒ 清单与询问都按前序答案现算
    （:class:`~sgs.skills.flow.PickOption` 的可调用档）。
    """
    options: list[str] = []
    if state.player(owner).hand:
        options.append(JIE_JIEYIN_DISCARD)
    if _jie_jieyin_equipment_cards(state, owner, target):
        options.append(JIE_JIEYIN_EQUIP)
    return tuple(options)


def _jie_jieyin_option_choices(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """第 2 步的闭集：按**第 1 步选中的目标**现算（:func:`_jie_jieyin_options`）。"""
    del frame
    return _jie_jieyin_options(state, owner, int(answers["seat"][0]))


def _jie_jieyin_excluded(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[int, ...]:
    """第 3 步的黑名单：**按第 2 步的选项**收窄成本面（"唯一判据"仍然只有这一份）。

    - 弃手牌 ⇒ 装备区的牌一律不可选（牌面写的是"弃置一张**手牌**"）；
    - 置装备 ⇒ 非装备牌不可选，且目标同槽已有牌的那几张装备牌也不可选（不能替换）。
    """
    del frame
    target = int(answers["seat"][0])
    player = state.player(owner)
    if str(answers["option"]) == JIE_JIEYIN_DISCARD:
        return tuple(player.equip)
    legal = set(_jie_jieyin_equipment_cards(state, owner, target))
    return tuple(
        card_id
        for card_id in (*player.hand, *player.equip)
        if card_id not in legal
    )


def _jie_jieyin_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：按第 2 步的选项付那张牌 → 较高的摸一张、较低的回复 1 点。

    三步的选择都由流水线的**步骤**问过（预发动清单因此画得出完整的三步），这里只结算：
    付成本 → 体力比较 → 两个效果之一。搬牌可能内联派发"失去牌后"（她自己的【枭姬】/
    【连营】）并挂起，故"已付 / 已收尾"各一个帧私有游标。
    """
    state = host.state
    owner = frame.data["source"]
    target = int(answers["seat"][0])
    if not frame.data.get(_JIE_JIEYIN_PAID_KEY):
        card_id = int(answers["card"][0])
        if str(answers["option"]) == JIE_JIEYIN_DISCARD:
            control = host.move_in_frame(
                frame,
                state.refs((card_id,)),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=owner,
                actor=owner,
            )
        else:
            control = host.put_equipment_card(
                frame, holder=target, card=state.card(card_id), actor=owner
            )
        if control == "stay":
            return "stay"
        frame.data[_JIE_JIEYIN_PAID_KEY] = True
    if frame.data.get(_JIE_JIEYIN_DONE_KEY):
        return None
    frame.data[_JIE_JIEYIN_DONE_KEY] = True
    mine = state.player(owner)
    theirs = state.player(target)
    if mine.hp > theirs.hp:
        host.draw_for_hand(frame, owner, 1)
        if host.finished:
            return None
        _push_recover(host, frame, source=owner, target=target)
        return "stay"
    if mine.hp < theirs.hp:
        if not host.draw_for_hand(frame, target, 1):
            return None
        _push_recover(host, frame, source=owner, target=owner)
        return "stay"
    return None


JIE_JIEYIN_FLOW = SkillFlow(
    name="jie_jieyin",
    steps=(
        PickSeats(lo=1, hi=1, pool=_jie_jieyin_targets, key="seat"),
        # 「然后你弃置一张手牌**或**将一张装备牌置入其装备区」：选项集随目标变（空槽）。
        PickOption(
            options=_jie_jieyin_option_choices, optional=False, key="option"
        ),
        # 成本面按选项收窄（弃手牌 / 置装备），黑名单是**唯一**的过滤判据。
        PickCards(
            zones=(Zone.HAND, Zone.EQUIP),
            lo=1,
            hi=1,
            key="card",
            exclude_cards=_jie_jieyin_excluded,
        ),
    ),
    effect=_jie_jieyin_effect,
)
"""界【结姻】的三步流水线：选一名男性角色 → 二选一 → 按选项付一张牌 → 比较体力后结算。"""
# ---------------------------------------------------------------------------
# 界大乔【国色】（M6 票 17）：二选一（方块牌当【乐不思蜀】/ 弃方块并弃场上一张
# 【乐不思蜀】），选择结束后摸一张
#
# §十九 L2175–L2178：
#
#     国色：出牌阶段限一次，你可以选择一项：1. 将一张方块牌当【乐不思蜀】使用；
#           2. 弃置一张方块牌，并弃置场上的一张【乐不思蜀】。选择结束后，你摸一张牌。
#
# 与标准版（纯转化）不再是同一条技能：选项 2 是"弃两张牌"，选项 1 还要多摸一张，故本技能
# 是一个**主动技**（不是转化技）：方块牌的选择、产物牌的使用、场上【乐不思蜀】的选择都由
# 提交点手写（选项闭集随局面变化：选项 2 只在场上真有【乐不思蜀】时出现）。
#
# **"选择结束后"的先后**（票面 `## 已知歧义` 的第一条，`06`（§5「程序化约定与偏离一手」）登记）：所选那一项**完全
# 执行完之后**才摸——选项 1 是【乐不思蜀】的使用**结算完**（含无懈窗口），选项 2 是两张牌
# 都弃完之后。不是"点完二选一就摸"：那会让摸到的【无懈可击】立刻能响应自己的【乐不思蜀】。
#
# 选项 1 的产物牌走既有的**转化延时锦囊**路径（:func:`~sgs.skills.virtual.transformed_card`
# ＋ ``start_use``）：来源方块牌因此照常进判定区、在 :attr:`GameState.virtual_judge` 里留下
# "它代表哪张虚拟牌"的映射，判定阶段按虚拟牌结算。
# ---------------------------------------------------------------------------

JIE_GUOSE = hero_skill_id("jie_daqiao", "guose")
"""界大乔【国色】的全限定技能 id（§十九 L2175–L2178）。"""

JIE_GUOSE_USE = "guose_use_indulgence"
JIE_GUOSE_DISCARD_FIELD = "guose_discard_indulgence"
"""界【国色】的二选一选项：方块牌当【乐不思蜀】使用 / 弃方块牌并弃场上一张。"""

JIE_GUOSE_OPTIONS: tuple[str, str] = (JIE_GUOSE_USE, JIE_GUOSE_DISCARD_FIELD)
"""选项闭集（顺序 = 牌面两条分支的顺序）。"""

_JIE_GUOSE_CARD_KEY = "jie_guose_card"
"""帧私有：选项 2 的第 1 张（方块牌）已经弃置（重入不重弃）。"""

_JIE_GUOSE_FIELD_KEY = "jie_guose_field"
"""帧私有：选项 2 的第 2 张（场上那张【乐不思蜀】）已经弃置。"""

_JIE_GUOSE_STARTED_KEY = "jie_guose_started"
"""帧私有：所选那一支已经开跑（选项 1 = 使用链已开；选项 2 = 第一张已落）。"""

_JIE_GUOSE_DONE_KEY = "jie_guose_done"
"""帧私有：'选择结束后'那一段（摸一张）已经做过。"""


def _diamond_ids(state: GameState, owner: int) -> tuple[int, ...]:
    """手牌 ∪ 装备区里的**方块牌**（区域默认：牌面只写"一张方块牌"）。"""
    player = state.player(owner)
    return tuple(
        card_id
        for card_id in (*player.hand, *player.equip)
        if state.card(card_id).suit == Suit.DIAMOND.value
    )


def _field_indulgence_ids(state: GameState) -> tuple[int, ...]:
    """**场上**（全场判定区）的【乐不思蜀】实体牌 id。

    判定区只装实体牌，【国色】转化出来的那张按 :attr:`GameState.virtual_judge` 的映射读
    牌名——与"判定区同名"检查同一条判据。
    """
    cards: list[int] = []
    for player in state.players:
        cards.extend(_seat_indulgence_ids(state, player.seat))
    return tuple(cards)


def _seat_indulgence_ids(state: GameState, seat: int) -> tuple[int, ...]:
    """某个座位判定区里的【乐不思蜀】实体牌 id（虚拟映射感知）。"""
    return tuple(
        card_id
        for card_id in state.player(seat).judge
        if (state.virtual_judge.get(card_id) or state.card(card_id)).type == "indulgence"
    )


def _jie_guose_options(state: GameState, owner: int) -> tuple[str, ...]:
    """此刻走得通的选项：选项 1 要有方块牌且**有合法目标**；选项 2 还要场上有【乐不思蜀】。"""
    diamonds = _diamond_ids(state, owner)
    if not diamonds:
        return ()
    options: list[str] = []
    if check_targets(state, owner, transformed_card(state, (diamonds[0],), "indulgence")):
        options.append(JIE_GUOSE_USE)
    if _field_indulgence_ids(state):
        options.append(JIE_GUOSE_DISCARD_FIELD)
    return tuple(options)


def _jie_guose_option_choices(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """选项步的可调用闭集（与 :func:`_jie_guose_options` 同一条判据）。"""
    del frame, answers
    return _jie_guose_options(state, owner)


def _jie_guose_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    if not _can_offer(state, ctx):
        return current
    if not _jie_guose_options(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _jie_guose_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """第 3 步的座位池（按**已选的选项**分叉）。

    - 选项 1：`transformed_card(方块牌 → 乐不思蜀)` 的合法目标（与候选生成同一条
      `check_targets`：距离 / 目标池 / 判定区同名 / 封印都在里面）；
    - 选项 2：**场上**有【乐不思蜀】的座位（判定区同名规则保证每座至多一张，故"选座位"
      就等于"选那张牌"）。
    """
    # 第 4 位是**本步已选的座位**（有序多选才用）；前序答案走帧上的
    # ``preactivation_answers`` 通道（清单渲染器与执行器共用的唯一通道）。
    del chosen
    answers = (getattr(frame, "data", {}) or {}).get("preactivation_answers") or {}
    option = answers.get("option")
    if option == JIE_GUOSE_USE:
        picks = answers.get("card") or ()
        if not picks:
            return ()
        return check_targets(
            state,
            owner,
            transformed_card(state, (int(picks[0]),), "indulgence"),
        )
    if option == JIE_GUOSE_DISCARD_FIELD:
        return tuple(
            player.seat
            for player in state.players
            if _seat_indulgence_ids(state, player.seat)
        )
    return ()


def _jie_guose_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：按所选选项执行分支，**选择结束后**摸一张牌。

    选项 1 的"选择结束后"= 【乐不思蜀】的使用**结算完**（含无懈窗口、判定区落位）之后
    —— 与账本 L928 同一口径，故先 ``start_use`` 再 ``return "stay"``，等 ``USE`` 子帧
    出栈才摸。选项 2 是两张牌都弃完之后才摸（两张各一个帧内游标：搬牌会内联派发
    "失去牌后"并可能挂起）。
    """
    state = host.state
    owner = int(frame.data["source"])
    option = str(answers.get("option") or "")
    picks = tuple(int(card_id) for card_id in (answers.get("card") or ()))
    seats = tuple(int(seat) for seat in (answers.get("seat") or ()))
    if not picks or not seats:
        return None
    target = seats[0]
    if not frame.data.get(_JIE_GUOSE_STARTED_KEY):
        frame.data[_JIE_GUOSE_STARTED_KEY] = True
        if option == JIE_GUOSE_USE:
            host.start_use(
                transformed_card(state, (picks[0],), "indulgence"),
                source=owner,
                targets=(target,),
                use_timing=Timing.PHASE_PLAY_IDLE,
            )
            return "stay"  # USE 子帧出栈后再摸那一张（"选择结束后"）
        control = _jie_guose_discard_branch(host, frame, owner, target, picks[0])
        if control == "stay":
            return "stay"
    if not frame.data.get(_JIE_GUOSE_DONE_KEY):
        frame.data[_JIE_GUOSE_DONE_KEY] = True
        if host.draw_for_hand(frame, owner, 1) == "stay":
            return "stay"
    return None


def _jie_guose_discard_branch(
    host: Any, frame: Any, owner: int, target: int, diamond: int
) -> Any:
    """选项 2：弃那张方块牌 + 弃目标判定区里的【乐不思蜀】（两张各一个游标）。"""
    state = host.state
    if not frame.data.get(_JIE_GUOSE_CARD_KEY):
        control = host.move_in_frame(
            frame,
            state.refs((int(diamond),)),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
        frame.data[_JIE_GUOSE_CARD_KEY] = True
    if not frame.data.get(_JIE_GUOSE_FIELD_KEY):
        field_cards = _seat_indulgence_ids(state, int(target))
        if not field_cards:
            return None
        control = host.move_in_frame(
            frame,
            state.refs((field_cards[0],)),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
        frame.data[_JIE_GUOSE_FIELD_KEY] = True
    return None


JIE_GUOSE_FLOW = SkillFlow(
    name="jie_guose",
    steps=(
        # 「选择一项」：闭集随局面变化（选项 2 只在场上真有【乐不思蜀】时出现）。
        PickOption(options=_jie_guose_option_choices, optional=False, key="option"),
        # 「一张方块牌」= 手牌 ∪ 装备区、只铺方块（花色白名单，sp8-liuyan 票 04）。
        PickCards(
            zones=(Zone.HAND, Zone.EQUIP),
            lo=1,
            hi=1,
            key="card",
            suits=(Suit.DIAMOND.value,),
        ),
        # 第 3 步按选项分叉：选项 1 = 转化【乐不思蜀】的目标；选项 2 = 持仓上那张的座位。
        PickSeats(lo=1, hi=1, pool=_jie_guose_targets, key="seat"),
    ),
    effect=_jie_guose_effect,
)
"""界【国色】的三步流水线：选择一项 → 一张方块牌 → 目标（选项 1）/ 持仓上的座位（选项 2）。

每一步都进预发动清单：玩家点技能按钮**一次填完**再确认（与【奇袭】同一个入口），不再
"先提交发动、再逐步答询问"。
"""


# 黄盖【苦肉】（M6 票 03）：出牌阶段，你可以失去 1 点体力，然后摸两张牌
#
# §九 L1031 的**标准版**原文没有"限一次"、也不弃置牌：``once_per_phase=False`` ⇒
# 同一出牌阶段可反复发动（界黄盖的"限一次 + 弃一张"随票 17，不在这里）。
# 形态 = **裸发动**（``picks == ()`` / ``choices == ()``，候选直接进 ``legal_actions``，
# 不走预发动清单）+ 失去体力 + 摸两张。
#
# **失去体力 ≠ 受到伤害**：苦肉不压 DAMAGE 帧、不过 DAMAGE_* 与伤害修正链，只压
# ``LIFE_DECREASE`` 帧走唯一的体力写入点（该帧自带濒死插入——1 点体力发动时真的进
# 求桃，而不是静默停在 0 血）。体力扣完后才摸两张，故被救回之后才摸（"然后"）。
# ---------------------------------------------------------------------------

KUROU_DRAW = 2
"""【苦肉】摸牌数（§九 L1031：摸两张牌）。"""

_KUROU_LOST = "kurou_lost"
"""帧私有游标：本次发动的那次"失去体力"已经压过帧（重入时只补摸牌）。"""


def _kurou_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选**恒为一条骨架**、载荷全空；没有"出牌阶段限一次"（``once_per_phase=False``）。"""
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _kurou_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：先压 LIFE_DECREASE 帧失去 1 点体力，出栈后再摸两张。

    压帧后返回 ``"stay"``，重入（子帧已出栈）走到摸牌段——濒死 / 求桃 / 死亡都在子帧里
    结算完，摸牌因此严格排在"然后"之后。帧私有 ``_KUROU_LOST`` 是重入守卫。
    """
    del answers
    owner = frame.data["source"]
    if not frame.data.get(_KUROU_LOST):
        frame.data[_KUROU_LOST] = True
        host.push_frame(
            FrameKind.LIFE_DECREASE,
            {
                "target": owner,
                "source": None,  # 失去体力：没有伤害来源
                "amount": 1,
            },
            timing=Timing.LIFE_DECREASE_BEFORE,
        )
        return "stay"
    if not host.state.player(owner).alive:
        # 失去体力把自己送进濒死且没救回：角色已阵亡，技能就此结束——**不能**再给
        # 阵亡者摸牌（fuzz 的"已阵亡仍有手牌"不变量先抓到过这一条）。
        return None
    host.draw_for_hand(frame, owner, KUROU_DRAW)
    return None


KUROU_FLOW = SkillFlow(
    name="kurou",
    steps=(),
    effect=_kurou_effect,
    once_per_phase=False,
)
"""【苦肉】的零步流水线：裸发动 → 失去 1 点体力 → 摸两张（**无**出牌阶段限一次）。"""


# ---------------------------------------------------------------------------
# 界黄盖【苦肉】（M6 票 17）：出牌阶段限一次，弃置一张牌，失去 1 点体力（**不摸牌**）
#
# §十九 L2162–L2163：
#
#     苦肉：出牌阶段限一次，你可以弃置一张牌，失去 1 点体力。
#
# 与标准版（票 03）三处不同：限一次（``_USED`` 位）、多一个"弃置一张牌"的成本、**没有**
# 摸两张——摸牌整段搬去同名的【诈降】（锁定技，失去 1 点体力后摸三张），故本技能的提交点
# 只做"弃牌 → 压 LIFE_DECREASE 帧"两件事。"失去体力 ≠ 受到伤害"仍与标准版同一条落点。
# ---------------------------------------------------------------------------

JIE_KUROU = hero_skill_id("jie_huanggai", "kurou")
"""界黄盖【苦肉】的全限定技能 id（§十九 L2162–L2163）。"""

_JIE_KUROU_LOST = "jie_kurou_lost"
"""帧私有游标：本次发动的"失去体力"子帧已经压过（重入只收尾，不重复压帧）。"""

_JIE_KUROU_MOVED = "jie_kurou_moved"
"""帧私有游标：成本已经搬完（子帧出栈后重入时不得再搬一次）。"""


def _jie_kurou_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：出牌阶段限一次 ∧ 手里 / 装备区至少有一张可弃的牌。"""
    if not _can_offer(state, ctx):
        return current
    player = state.player(ctx.subject)
    if not player.hand and not player.equip:
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _jie_kurou_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：弃一张牌（按来源区），再压 LIFE_DECREASE 帧失去 1 点体力。"""
    owner = frame.data["source"]
    cards = answers["card"]
    assert isinstance(cards, tuple)
    if not frame.data.get(_JIE_KUROU_MOVED):
        if _move_to_discard(host, frame, cards, owner=owner, key="jie_kurou:cost") == "stay":
            return "stay"
        frame.data[_JIE_KUROU_MOVED] = True
    if frame.data.get(_JIE_KUROU_LOST):
        return None
    frame.data[_JIE_KUROU_LOST] = True
    host.push_frame(
        FrameKind.LIFE_DECREASE,
        {
            "target": owner,
            "source": None,  # 失去体力：没有伤害来源
            "amount": 1,
        },
        timing=Timing.LIFE_DECREASE_BEFORE,
    )
    return "stay"


JIE_KUROU_FLOW = SkillFlow(
    name="jie_kurou",
    steps=(
        PickCards(zones=(Zone.HAND, Zone.EQUIP), lo=1, hi=1, key="card"),
    ),
    effect=_jie_kurou_effect,
)
"""界【苦肉】的单步流水线：弃一张牌 → 失去 1 点体力（出牌阶段限一次，**不摸牌**）。"""


# ---------------------------------------------------------------------------
# 典韦移动版【强袭】（huo-dianwei-mobile 票 01）：失去 1 点体力或弃置一张武器牌，
# 然后对你攻击范围内的一名其他角色造成 1 点伤害
#
# 牌面（用户 `D:\SGS_HEROS\神话再临-火包\典韦\技能.txt`，逐字）：
#
#     出牌阶段限一次，你可以失去1点体力或者弃置一张武器牌，然后对你攻击范围内的一名
#     其他角色造成1点伤害。
#
# OL 版是**另一条技能**（限两次 / 没有攻击范围 / 每名目标每回合一次），本仓按移动版
# 实现（huo-dianwei-mobile 票 01 §5 R1：账本「典韦移动版的平台差异（A1）」行）。
#
# 四条落地判据（票面 §5 R2–R7）：
# - **代价与目标的先后**：「然后」⇒ 先付代价、再定目标；目标池按**代价付掉之后**的
#   攻击范围算（`targets_within_attack_range(..., excluding=cost)`，与【流离】W4-2
#   同一条判据）——弃掉自己唯一的武器后范围回落，够不到的目标不可选。
# - **条件步住在 effect 里**：两条代价分支的后续步骤不同（弃武器要选牌、失去体力不要），
#   而 `SkillFlow.steps` 是定长元组、任一步"没有候选"的语义是**取消整条流水线**
#   ⇒ 选项步留在流水线、选武器牌 / 选目标 / 付代价住在 `effect`（界【国色】的同一姿态）。
# - **次数在真提交点落**：`once_per_phase=False` + 手写 `_mark_phase`（【势斩】的姿态）——
#   执行器的 `on_commit` 跑在 `effect` **之前**，而本技能的 effect 里还有可取消的手写步骤，
#   那样"选了代价却中途取消"也会吃掉阶段位（违反"取消零副作用"）。
# - **取消零副作用**：选武器牌 / 选目标任一步没有候选 ⇒ 整条取消，代价一张都不付
#   （阶段位不落、牌不搬、体力不失）。
# ---------------------------------------------------------------------------

QIANGXI = hero_skill_id("dianwei_mobile", "qiangxi")
"""典韦移动版【强袭】的全限定技能 id。"""

QIANGXI_LOSE_HP = "qiangxi_lose_hp"
"""【强袭】代价选项 1：失去 1 点体力。"""

QIANGXI_DISCARD_WEAPON = "qiangxi_discard_weapon"
"""【强袭】代价选项 2：弃置一张武器牌（没有武器牌时这一项不出现）。"""

_ASK_QIANGXI_WEAPON = "hero.dianwei_mobile.qiangxi.weapon"
"""手写询问位置：弃置一张武器牌（**逐处唯一** = 这一个代码站点）。

两个版本共用同一个 :func:`_qiangxi_effect` 段机 ⇒ 也共用这一处询问位置：``ask_selection``
的 ``owner`` 只作**帧内缓存键**（`tests/test_ask_points.py` 钉的是"每个调用点一个常量"），
这一问**归属的技能**由 ``skill_id`` 缺省值（= 承载帧的技能）决定，故界版问出来时仍挂在
``hero.jie_dianwei_mobile.qiangxi`` 上、逐步文案读界版自己的 ``step_requirements``。
"""

_QIANGXI_ASK_TARGET = "hero.dianwei_mobile.qiangxi:target"
"""手写询问位置：选目标（投影读冒号后的 `target` 取逐步文案）。"""

_QIANGXI_CARD = "qiangxi_card"
"""帧私有：弃武器分支选中的那张武器牌（续跑不重问）。"""

_QIANGXI_TARGET = "qiangxi_target"
"""帧私有：已选定的目标座位（续跑不重问）。"""

_QIANGXI_PAID = "qiangxi_paid"
"""帧私有：代价已经付出去（搬牌 / 失血帧都可能挂起，重入不得再付一次）。"""

_QIANGXI_DONE = "qiangxi_done"
"""帧私有：伤害子帧已经压过（重入只收尾）。"""


# ---------------------------------------------------------------------------
# 界典韦移动版【强袭】（jie-huo-dianwei 票 01 / 02）：**与上面那一份同一个段机**
#
# 牌面（用户 `D:\SGS_HEROS\界限突破-火包\界典韦\技能.txt`，逐字；= 移动版官网
# `/pc/hero-detail-263.html`，A1 裁定 Q1=A）：
#
#     出牌阶段对每名角色限一次，你可以失去1点体力或弃置一张武器牌，然后对攻击范围内的一名
#     其他角色造成1点伤害。
#
# **组合复用（多源 B 档，`docs/agents/skill-authoring.md` §3.4）**：
# 主体段 = 典韦移动版【强袭】（代价二选一 → 选目标 → 付代价 → 1 点伤害的提交点次序；
# 攻击范围按**代价付掉之后**算）；机制段 = 界刘备【仁德】的逐目标记账
# （:func:`_gave_to` / :func:`_mark_gave_to` + :data:`~sgs.skills.catalog._GIVEN_TO_MASK`）。
# 差异只有四处：
#
# - **次数**：「出牌阶段限一次」→「出牌阶段对每名角色限一次」⇒ **不落** A 族的 ``_USED``，
#   改记"本出牌阶段这名角色已经被指定过"（位段随出牌阶段起点复位；键是**实例键**，故与界仁德 /
#   谋刘备仁德的同形位段各写各的，不撞号）；
# - **目标池**：攻击范围内（代价付掉之后算）再收窄掉已指定过的座位；
# - **弃武器的死路判据**同步收窄（"弃了之后仍有人可打" → "弃了之后还有**没打过**的人可打"）；
# - **文案**：``requirement`` 按素材逐字。
#
# 代价 / 伤害 / 攻击范围口径与标版**一字不差**。OL 的 2 条版（强袭 限两次 / 受到 1 点伤害 /
# 无攻击范围 / 本回合未指定过 +【狞恶】）是**另一条武将**，本仓不实现——见账本
# 「界典韦的平台差异（A1）」行与 `.scratch/jie-huo-dianwei/issues/01-a1-version.md`。
# ---------------------------------------------------------------------------

JIE_QIANGXI = hero_skill_id("jie_dianwei_mobile", "qiangxi")
"""界典韦移动版【强袭】的全限定技能 id。"""

_JIE_QIANGXI_ASK_TARGET = "hero.jie_dianwei_mobile.qiangxi:target"
"""手写询问位置：界【强袭】选目标（投影读冒号后的 `target` 取逐步文案；`ask_option` 的
``skill_id``）。弃武器那一问与标版**共用同一个代码站点**，见 :data:`_ASK_QIANGXI_WEAPON`。"""


def _qiangxi_is_weapon(state: GameState, card: Any) -> bool:
    """这张牌是不是**武器牌**：按槽位种类判（不按牌名 id 白名单）。"""
    return card.slot is SlotKind.WEAPON


def _qiangxi_weapon_cards(state: GameState, owner: int) -> tuple[int, ...]:
    """可弃的武器牌：**手牌 + 装备区**里的武器牌（默认读法（一）②③）。"""
    player = state.player(owner)
    return tuple(
        card_id
        for card_id in (*player.hand, *player.equip)
        if _qiangxi_is_weapon(state, state.card(card_id))
    )


def _qiangxi_discardable_weapons(state: GameState, owner: int) -> tuple[int, ...]:
    """可弃、且**弃掉之后仍够得着人**的武器牌（"付不起就不进候选"）。

    弃武器是**代价**：范围按付完之后重算（:func:`_qiangxi_target_pool` 的 ``excluding``）。
    若某张武器正是唯一撑起范围的那张，而剩下的距离又超过无武器范围 **1**，弃掉它就没有
    目标可选——那一档是**死路**：结算整条取消、阶段位不落，而候选还在 ⇒ 人工/AI 会反复
    发动同一条。【强袭】在 2026-11-05 的 128 局胜率批（seed 5003）上真撞到这条死循环：
    典韦装备【丈八蛇矛】（范围 3）、唯一对手距 2（挂了 +1 坐骑），弃矛后范围回落 1 ⇒ 反复
    取消。收窄成"弃后仍有人可打"既保住 O1 的收窄姿态，也把死路从**候选**这一层拿掉。

    判定与目标池同源：两处都读 :func:`_qiangxi_target_pool`，技能层不另抄距离公式。
    """
    return tuple(
        card_id
        for card_id in _qiangxi_weapon_cards(state, owner)
        if _qiangxi_target_pool(state, owner, (card_id,))
    )


def _qiangxi_weapon_face(
    host: Any,
    owner: int,
    weapons: Callable[[GameState, int], tuple[int, ...]] = _qiangxi_discardable_weapons,
) -> Any:
    """弃武器面的**收窄**：自己的手牌 + 装备区，再按"是不是武器牌"过滤（槽位与 id 同序）。

    过滤集与选项步**同一份**（``weapons``：标版 :func:`_qiangxi_discardable_weapons`、
    界版 :func:`_jie_qiangxi_discardable_weapons`）：选项承诺"弃了还能打"，选面就不该给出一张
    弃了没目标的武器——两边各写一份判据就会让选项与选面漂移。
    """
    slots, card_ids = host.selection_face(
        owner, (Zone.HAND, Zone.EQUIP), reveal_hand=True
    )
    discardable = set(weapons(host.state, owner))
    kept = [
        (slot, card_id)
        for slot, card_id in zip(slots, card_ids, strict=True)
        if card_id in discardable
    ]
    return tuple(slot for slot, _ in kept), tuple(card_id for _, card_id in kept)


def _qiangxi_target_pool(
    state: GameState, owner: int, cost: tuple[int, ...]
) -> tuple[int, ...]:
    """目标池：**代价付掉之后**仍在你攻击范围内的一名其他存活角色。

    ``cost`` = 这次要弃掉的武器牌（失去体力那一档传空元组）：范围由
    :func:`~sgs.effects.targets_within_attack_range` 的 ``excluding`` 用同一个公式重算，
    不在技能层抄一份"没有武器 = 1"。【流离】（W4-2）是同一个判据的先例。
    """
    return targets_within_attack_range(state, owner, excluding=cost)


def _qiangxi_cost_options(
    state: GameState,
    owner: int,
    weapons: Callable[[GameState, int], tuple[int, ...]],
) -> tuple[str, ...]:
    """代价选项的闭集（**两个版本共用**）：``weapons`` = 这一版"可弃的武器牌"判据。

    「没有武器牌」是第一层 O1 收窄；第二层是"弃了也没得打"——死路不进候选
    （:func:`_qiangxi_discardable_weapons` / :func:`_jie_qiangxi_discardable_weapons`）。
    失去体力恒可付（1 体力也能失去、进濒死），故本步恒有候选。
    """
    if not weapons(state, owner):
        return (QIANGXI_LOSE_HP,)
    return (QIANGXI_LOSE_HP, QIANGXI_DISCARD_WEAPON)


def _qiangxi_options(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """标版代价选项（可调用档）：见 :func:`_qiangxi_cost_options`。

    【神速】的 ``_shensu_options`` 是同一个收窄姿态。
    """
    del frame, answers
    return _qiangxi_cost_options(state, owner, _qiangxi_discardable_weapons)


def _jie_qiangxi_target_pool(
    state: GameState, owner: int, cost: tuple[int, ...]
) -> tuple[int, ...]:
    """界【强袭】的目标池：攻击范围内（代价付掉之后算）里**本阶段还没被指定过**的座位。

    机制段 = 界刘备【仁德】的逐目标记账：判据与 :func:`_qiangxi_target_pool` 同源，
    只多一道 :func:`_gave_to` 过滤（位段 ``_GIVEN_TO_MASK``，随出牌阶段起点复位）。
    """
    return tuple(
        seat
        for seat in _qiangxi_target_pool(state, owner, cost)
        if not _gave_to(state, owner, JIE_QIANGXI, seat)
    )


def _jie_qiangxi_discardable_weapons(state: GameState, owner: int) -> tuple[int, ...]:
    """界【强袭】可弃的武器牌：弃掉之后**还有**没被指定过的目标可打。

    与 :func:`_qiangxi_discardable_weapons` 同一条死路判据，只是目标池换成界版
    （"打过了"的座位不算"还能打"）：否则选项会承诺一次打不成任何人的发动。
    """
    return tuple(
        card_id
        for card_id in _qiangxi_weapon_cards(state, owner)
        if _jie_qiangxi_target_pool(state, owner, (card_id,))
    )


def _jie_qiangxi_options(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """界版代价选项（可调用档）：见 :func:`_qiangxi_cost_options`。"""
    del frame, answers
    return _qiangxi_cost_options(state, owner, _jie_qiangxi_discardable_weapons)


@dataclass(frozen=True, slots=True)
class _QiangxiVariant:
    """【强袭】两个版本之间**唯一**的差异（段机共用，差异只住这张表）。

    段机 = :func:`_qiangxi_effect`（代价二选一 →（弃武器才选牌）→ 选目标 → 付代价 →
    1 点伤害）。这张表只回答"哪一版"：目标池、可弃武器判据、选目标的询问名，以及
    **提交点落哪个位**（标版 = ``_USED``；界版 = 逐目标位段 ``_GIVEN_TO_MASK``）。
    弃武器那一问**两版共用同一个代码站点**（:data:`_ASK_QIANGXI_WEAPON`），不在表里。
    """

    skill_id: str
    ask_target: str
    pool: Callable[[GameState, int, tuple[int, ...]], tuple[int, ...]]
    weapons: Callable[[GameState, int], tuple[int, ...]]
    commit: Callable[[GameState, int, int], None]


def _qiangxi_commit_used(state: GameState, owner: int, target: int) -> None:
    """标版提交点：落「本出牌阶段已用」位（``target`` 不参与）。"""
    del target
    _mark_phase(state, owner, QIANGXI, _USED)


def _jie_qiangxi_commit_given(state: GameState, owner: int, target: int) -> None:
    """界版提交点：记下"本出牌阶段已经指定过 ``target``"（逐目标位段，随阶段起点复位）。"""
    _mark_gave_to(state, owner, JIE_QIANGXI, target)


_QIANGXI_VARIANTS: Mapping[str, _QiangxiVariant] = MappingProxyType(
    {
        QIANGXI: _QiangxiVariant(
            skill_id=QIANGXI,
            ask_target=_QIANGXI_ASK_TARGET,
            pool=_qiangxi_target_pool,
            weapons=_qiangxi_discardable_weapons,
            commit=_qiangxi_commit_used,
        ),
        JIE_QIANGXI: _QiangxiVariant(
            skill_id=JIE_QIANGXI,
            ask_target=_JIE_QIANGXI_ASK_TARGET,
            pool=_jie_qiangxi_target_pool,
            weapons=_jie_qiangxi_discardable_weapons,
            commit=_jie_qiangxi_commit_given,
        ),
    }
)
"""两版【强袭】的差异表（段机 :func:`_qiangxi_effect` 只读它）。"""


def _qiangxi_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：自己的出牌阶段 ∧ 本阶段没用过 ∧ 攻击范围内至少一名其他存活角色。

    次数位不走 ``_can_offer`` 的 ``once_per_phase``：本技能在**提交点**才落位
    （``once_per_phase=False``），故"本阶段是否已用过"在这里显式读一次。
    """
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if _phase_flags(state, ctx.owner, ctx.skill_id) & _USED:
        return current
    if not _qiangxi_target_pool(state, ctx.owner, ()):
        # 攻击范围内一个其他存活角色都没有：1 点伤害无处可去 ⇒ 不产出候选
        # （总纪律 1：不发没有候选的询问）。
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _jie_qiangxi_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """界【强袭】的候选：自己的出牌阶段 ∧ **还有没被指定过的**可及目标。

    与标版同形，差异只有一处：闸不是"本阶段用过没有"（界版可以反复发动），而是
    "本阶段还有没有可及、且**没被指定过**的目标"（机制段 :func:`_jie_qiangxi_target_pool`）。
    全部打光 ⇒ 不产出候选（总纪律 1：不发没有候选的询问）。
    """
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if not _jie_qiangxi_target_pool(state, ctx.owner, ()):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))



def _qiangxi_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：选武器牌（仅那一档）→ 选目标 → 付代价 → 造成 1 点伤害。

    **两版【强袭】共用这一份段机**（组合复用的主体段）：版本差异只住
    :data:`_QIANGXI_VARIANTS`（两条询问的名字 / 目标池 / 可弃武器 / 提交点落哪个位）。

    段游标：``_QIANGXI_CARD`` / ``_QIANGXI_TARGET``（选择只问一次）、``_QIANGXI_PAID``
    （代价只付一次）、``_QIANGXI_DONE``（伤害只压一次）。**次数落位与第一笔代价同一个
    提交点**：走到这里之前的任何取消（没有武器牌可挑 / 弃掉武器后没有目标）都不落位、
    不搬牌、不失血。
    """
    state = host.state
    owner = frame.data["source"]
    variant = _QIANGXI_VARIANTS[str(frame.data["skill_id"])]
    discard_weapon = str(answers["option"]) == QIANGXI_DISCARD_WEAPON
    card: int | None = frame.data.get(_QIANGXI_CARD)
    if discard_weapon and card is None:
        picked = host.ask_selection(
            frame,
            owner=_ASK_QIANGXI_WEAPON,
            key="qiangxi:weapon",
            actor=owner,
            timing=Timing.PHASE_PLAY_IDLE,
            spec=SelectionSpec(zones=(Zone.HAND, Zone.EQUIP), total=(1, 1)),
            build_face=lambda: _qiangxi_weapon_face(host, owner, variant.weapons),
        )
        if host.suspended(picked):
            return "stay"
        if not picked:
            # 面为空（防御分支：入口已保证有武器牌）⇒ 整条取消、零副作用。
            return None
        card = int(picked[0])
        frame.data[_QIANGXI_CARD] = card
    cost: tuple[int, ...] = (card,) if discard_weapon and card is not None else ()
    target = frame.data.get(_QIANGXI_TARGET)
    if target is None:
        pool = variant.pool(state, owner, cost)
        if not pool:
            # 弃掉的正是那把撑起范围的武器、且剩下的距离超过无武器范围 1（对手挂 +1 坐骑
            # 即可）⇒ 整条取消、零副作用。**候选面已把这条死路挡掉**
            # （:func:`_qiangxi_discardable_weapons`；界版另加"打过了的人不算还能打"），故这里
            # 只兜"构造局面直接调 effect"与将来出现减范围共享原语的情形——不把"池永远非空"
            # 当成隐式前提。
            return None
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            skill_id=variant.ask_target,
            options=tuple(_seat_choice(seat) for seat in pool),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        target = _option_seat(answer)
        frame.data[_QIANGXI_TARGET] = target
    if not frame.data.get(_QIANGXI_PAID):
        # 真提交点：先落次数位（之前的任何取消都走不到这里），再付代价。
        # 标版 = `_USED`；界版 = 逐目标位段（"本出牌阶段已指定过 target"）。
        variant.commit(state, owner, int(target))
        if discard_weapon:
            assert card is not None
            if (
                _move_to_discard(host, frame, (card,), owner=owner, key="qiangxi:cost")
                == "stay"
            ):
                return "stay"
        else:
            frame.data[_QIANGXI_PAID] = True
            # 失去体力 ≠ 受到伤害：只压 LIFE_DECREASE 帧（无来源、无属性），该帧自带濒死插入。
            host.push_frame(
                FrameKind.LIFE_DECREASE,
                {"target": owner, "source": None, "amount": 1},
                timing=Timing.LIFE_DECREASE_BEFORE,
            )
            return "stay"
        frame.data[_QIANGXI_PAID] = True
    if frame.data.get(_QIANGXI_DONE):
        return None
    if not state.player(owner).alive:
        # 失去体力把自己送进濒死且没救回：角色已阵亡，伤害整段不发生。
        return None
    if not state.player(int(target)).alive:
        # 目标在代价的结算里离场（内联钩子造成）：不压伤害帧。
        return None
    frame.data[_QIANGXI_DONE] = True
    _push_damage(host, frame, source=owner, target=int(target), amount=1)
    return "stay"


QIANGXI_FLOW = SkillFlow(
    name="qiangxi",
    steps=(PickOption(options=_qiangxi_options, optional=True, key="option"),),
    effect=_qiangxi_effect,
    # 次数由提交点自己数（见上）：执行器的 `_USED` 落在 effect 之前，而本技能的 effect
    # 里还有可取消的手写步骤 —— 那样"选了代价却中途取消"也会吃掉阶段位。
    once_per_phase=False,
)
"""【强袭】的一步流水线：选代价 → （弃武器：选牌）→ 选目标 → 付代价 → 1 点伤害。"""


JIE_QIANGXI_FLOW = SkillFlow(
    name="jie_qiangxi",
    steps=(PickOption(options=_jie_qiangxi_options, optional=True, key="option"),),
    # **同一个 effect**（主体段共用）：版本差异由 `_QIANGXI_VARIANTS` 按 frame 的 skill_id 取。
    effect=_qiangxi_effect,
    # 与标版同一条理由：次数由提交点自己落（这里是逐目标位段，不是 `_USED`）。
    once_per_phase=False,
)
"""界【强袭】的一步流水线：与标版同形，代价选项按"还有没打过的人可打"收窄。"""


# ---------------------------------------------------------------------------
# 界关羽【义绝】（M6 票 04）：弃一张牌 → 一名其他角色展示一张手牌 → 红 / 黑分叉
#
# 规则原文（§十九 L2087–L2090）：
#
#     出牌阶段限一次，你可以弃置一张牌，令一名其他角色展示一张手牌。若此牌为红色，
#     你获得此牌且你可以令其回复 1 点体力；若此牌为黑色，本回合：其所有非锁定技
#     失效且不能使用或打出手牌、你使用红桃【杀】对其造成的伤害 +1。
#
# 三段共用一个 ``SkillFlow``（弃牌 → 选人 → 由目标展示），红 / 黑分叉与"可以回复"的
# 二次决定在 ``effect`` 里（帧内游标续跑）。黑色分支的三条效果各有落点：
#
# - "所有非锁定技失效" ⇒ :meth:`Engine.suppress_skills`（票 04 的座位级失效记录）；
# - "不能使用或打出手牌" ⇒ :meth:`Engine.add_hand_card_prohibition`（来源 = 义绝；skill-display
#   票 00 起禁令记施加者），唯一读取方是
#   :func:`sgs.effects.legal_actions_for`（被禁者**所有**使用 / 打出手牌的候选消失）；
# - "红桃【杀】伤害 +1" ⇒ ``DAMAGE_BASE_AMOUNT`` 修饰器 + 座位级目标记录。
# ---------------------------------------------------------------------------

YIJUE = hero_skill_id("jie_guanyu", "yijue")
"""界关羽【义绝】的全限定技能 id。"""

YIJUE_HEAL = "heal"
"""【义绝】红色分支的二次决定：令其回复 1 点体力。"""

YIJUE_SKIP_HEAL = "skip"
"""【义绝】红色分支的二次决定：放弃回复。"""

YIJUE_HEAL_OPTIONS: tuple[str, str] = (YIJUE_HEAL, YIJUE_SKIP_HEAL)
"""【义绝】"你可以令其回复 1 点体力"的选项闭集（顺序即询问里的顺序）。"""


def _yijue_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """座位步的**候选池**：其他存活角色（"有手牌"那一层由**展示步**自己兜住）。

    池子故意**不随目标手牌数收缩**（M6 票 04 的评审发现）：``effect`` 里的"获得展示的牌"
    会把目标的手牌搬走，而效果挂起后续跑会**从头重跑步骤**——池若还在按"有手牌"过滤，
    重入时它已为空 ⇒ ``PickSeats`` 判取消、``effect`` 不再执行（``_push_recover`` 之后
    的收尾整段丢掉）。故这里的池只按"存活 / 不是自己"定，选到没有手牌的角色时由展示步
    （空面 ⇒ 取消）兜住，而**取消发生在提交点之前**，代价一张都不付。

    "候选里有没有这条技能"另由 :func:`_yijue_offers` 判（至少一名其他角色有手牌）。
    """
    del frame, chosen
    return tuple(
        player.seat
        for player in state.players
        if player.alive and player.seat != owner
    )


def _yijue_target(state: GameState, frame: Any, owner: int, answers: FlowAnswers) -> int:
    """步 2 / 步 3 的**应答者**：步 2 选中的那名角色（展示手牌的是被指定者，不是发动者）。"""
    del state, frame, owner
    return int(answers["seat"][0])


def _yijue_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选**恒为一条骨架**：付不起（自己无牌）或没有可指定的目标 ⇒ 一个候选都不造。"""
    if not _can_offer(state, ctx):
        return current
    player = state.player(ctx.subject)
    if not player.hand and not player.equip:
        return current
    if not any(
        other.hand
        for other in state.players
        if other.alive and other.seat != ctx.subject
    ):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _yijue_heart_slash_bonus(
    state: GameState, ctx: ModifierContext, current: Any
) -> Any:
    """【义绝】黑色分支的"你使用**红桃**【杀】对其造成的伤害 +1"（``DAMAGE_BASE_AMOUNT``）。

    连续型效果从**活着的实例**算（D9）：本回调挂在【义绝】的 ``SkillDef`` 上，失去 / 失效
    【义绝】后它自然不再被派发。作用域目标记在 ``Player.heart_slash_bonus_against``（回合末
    清空），故"本回合"只由那一条座位记录表达，而不是给每张【杀】写标签。
    """
    if ctx.owner != ctx.subject or ctx.card is None or ctx.target is None:
        return current
    if ctx.target not in state.player(ctx.owner).heart_slash_bonus_against:
        return current
    if ctx.card.suit != Suit.HEART.value:
        return current
    if not is_slash(behavior_for(ctx.card)):
        return current
    return current + 1


def _yijue_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：展示（公开事实）→ 红：获得 + 可令其回复 1 点 / 黑：三条失效类效果。

    每一步的完成事实都记在帧私有键里，故重入既不复述也不重问；搬牌 / 回复各自可能挂起
    （"失去牌后"钩子、濒死插入），续跑只补没做的那一段。

    **在飞语义**（票面验收 3）：本效果**不撤回**任何已开始的结算——它只写座位级记录，
    真帧标签 / 修饰器在**此后新产生**的解析里才读这些记录。
    """
    state = host.state
    owner = frame.data["source"]
    target = int(answers["seat"][0])
    card = state.card(int(answers["card"][0]))
    if "yijue_cost_paid" not in frame.data:
        # 成本（弃置一张牌）在**提交点**才搬：步骤只收集（与【反间】/【离间】同一条 N6）。
        # 搬牌可能内联派发"失去牌后"并挂起，故游标在搬完之后才落。
        control = host.move_in_frame(
            frame,
            state.refs(tuple(answers["cost"])),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
        frame.data["yijue_cost_paid"] = True
    if "yijue_revealed" not in frame.data:
        # 展示是**公开事实**：落一条 card_reveal（牌仍留在目标手里，除非随后被获得）。
        frame.data["yijue_revealed"] = True
        host.reveal_card(frame, target, card)
    if color_of_suit(card.suit) is Color.RED:
        if "yijue_gained" not in frame.data:
            frame.data["yijue_gained"] = True
            control = host.move_in_frame(
                frame,
                (card,),
                to_zone=ZoneRef(Zone.HAND, owner),
                reason=MoveReason.PUT,
                owner=owner,
                actor=owner,
            )
            if control == "stay":
                return "stay"
        if "yijue_heal" not in frame.data:
            answer = host.ask_option(
                frame,
                owner,
                Timing.PHASE_PLAY_IDLE,
                skill_id="yijue:heal",
                options=YIJUE_HEAL_OPTIONS,
                optional=False,
            )
            if host.suspended(answer):
                return "stay"
            frame.data["yijue_heal"] = answer.choice
        if frame.data["yijue_heal"] == YIJUE_HEAL and "yijue_recovered" not in frame.data:
            frame.data["yijue_recovered"] = True
            _push_recover(host, frame, source=owner, target=target, amount=1)
            return "stay"
        return None
    if "yijue_black" not in frame.data:
        frame.data["yijue_black"] = True
        host.suppress_skills(target, YIJUE, frame=frame)
        host.add_hand_card_prohibition(target, YIJUE)
        host.add_heart_slash_bonus(owner, target)
    return None


YIJUE_FLOW = SkillFlow(
    name="yijue",
    steps=(
        # 成本：一张牌（手牌 / 装备区）。第一步可取消 = 牌面"**可以**弃置一张牌"的放弃出口；
        # 弃出之后（后续步骤）不可再退——与【反间】的"确认之后不可退回"同一口径。
        PickCards(zones=(Zone.HAND, Zone.EQUIP), lo=1, hi=1, key="cost"),
        PickSeats(lo=1, hi=1, pool=_yijue_targets, key="seat", optional=False),
        PickCards(
            zones=(Zone.HAND,),
            lo=1,
            hi=1,
            key="card",
            actor=_yijue_target,
            face=_yijue_target,
            optional=False,
        ),
    ),
    effect=_yijue_effect,
)
"""【义绝】的三步流水线：弃一张牌 → 选一名有手牌的其他角色 →（由其）展示一张手牌。"""



# ---------------------------------------------------------------------------
# 界徐庶 ☆【荐言】（M6 票 06）：选择类别 / 颜色 → 亮出牌堆直到符合 → 一名男性角色获得
#
# 规则原文（§十九 L2132–L2133）：
#
#     ☆荐言：出牌阶段限一次，你可以选择一种牌的类别或颜色，然后亮出牌堆中一张符合
#            要求的牌并令一名男性角色获得此牌。
#
# "亮出牌堆中一张符合要求的牌"的结算口径（OL 牌面与通行实现）：**逐张亮出牌堆顶的牌，
# 直到出现一张符合所选类别 / 颜色的牌**；最后那张交给选定的男性角色，**其余亮出的牌
# 置入弃牌堆**。亮出的牌进**处理区**（公开区域）：牌面因此对所有参与者可见，且"其余
# 置入弃牌堆"在同一次结算内完成（与【五谷丰登】的亮牌 / 收尾同一形状）。
# ---------------------------------------------------------------------------

JIANYAN = hero_skill_id("jie_xushu", "jianyan")
"""界徐庶 ☆【荐言】的全限定技能 id（觉醒后由【潜心】授予）。"""

JIANYAN_OPTIONS: tuple[str, ...] = (
    Category.BASIC.value,
    Category.TRICK.value,
    Category.EQUIPMENT.value,
    Color.RED.value,
    Color.BLACK.value,
)
"""【荐言】的五个选项：三种**类别** + 两种**颜色**（`06` §5「程序化约定与偏离一手」裁定：类别与颜色同属一份
闭集，不是两条技能；两条判据各自读数据层的唯一真源）。"""

_JIANYAN_REVEALED = "jianyan_revealed"
"""帧私有：本次发动已经亮出的牌 id（自顶向下；重入不重新亮牌、不重复消耗随机数）。"""

_JIANYAN_MATCH = "jianyan_match"
"""帧私有：最后那张符合要求的牌 id；``None`` = 牌堆 + 弃牌堆亮完也没有符合的。"""


def _male_seats(state: GameState) -> tuple[int, ...]:
    """**存活男性**座位（座位序）。【荐言】的受赠者池 = 全部男性角色（含发动者本人）。"""
    return tuple(
        player.seat
        for player in state.players
        if player.alive and player.gender is Gender.MALE
    )


def _jianyan_matches(state: GameState, card: Any, choice: str) -> bool:
    """这张牌符不符合所选的**类别 / 颜色**（判据与选项同一闭集）。"""
    if choice in {category.value for category in Category}:
        return card_category(state.pack_id, card.type) is Category(choice)
    return color_of_suit(card.suit) is Color(choice)


def _jianyan_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：本阶段没用过 ∧ 至少有一名存活男性（没有合法受赠者 ⇒ 一个候选都不造）。"""
    if not _can_offer(state, ctx):
        return current
    if not _male_seats(state):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _jianyan_reveal(
    host: Any, frame: Any, choice: str, owner: int
) -> tuple[tuple[int, ...], int | None]:
    """逐张亮出牌堆顶的牌（进处理区）直到符合 ``choice``；返回（亮出的 id, 命中的 id）。

    牌堆与弃牌堆都亮完仍没有符合的牌 ⇒ 返回 ``None``（其余照常置入弃牌堆）。
    最后一张之后两堆皆空时 :meth:`~sgs.engine.Engine.need_open_cards` 会判
    ``both_decks_empty`` 平局并终止（R3 / 用户 2026-11-29 裁定「所有情况下的短牌必须判
    平局」）；调用方据 ``host.finished`` 收口，平局后不再搬牌、不再发询问。
    """
    revealed: list[int] = []
    while True:
        drawn = host.need_open_cards(frame, 1, owner=owner)
        if drawn is None:
            return tuple(revealed), None
        card = drawn[0]
        revealed.append(card.card_id)
        if _jianyan_matches(host.state, card, choice):
            return tuple(revealed), card.card_id


def _jianyan_discard(host: Any, frame: Any, card_ids: tuple[int, ...], *, owner: int) -> Any:
    """把亮出的其余牌置入弃牌堆（无归属主体，与【五谷丰登】的收尾同口径）。"""
    if not card_ids:
        return None
    return host.move_in_frame(
        frame,
        host.state.refs(card_ids),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=None,
        actor=owner,
    )


def _jianyan_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：亮牌 → 选一名男性角色 → 把命中的牌交给其，其余置入弃牌堆。

    重入：亮牌结果缓存在帧私有（``_JIANYAN_REVEALED`` / ``_JIANYAN_MATCH``），故选人
    询问挂起后续跑不会重新亮牌；两次搬牌各自有 ``move_in_frame`` 的"同一次移动"守卫。
    """
    owner = frame.data["source"]
    if _JIANYAN_REVEALED not in frame.data:
        revealed, matched = _jianyan_reveal(host, frame, str(answers["type"]), owner)
        frame.data[_JIANYAN_REVEALED] = revealed
        frame.data[_JIANYAN_MATCH] = matched
        if host.finished:
            # 两堆亮完仍无匹配 ⇒ ``need_open_cards`` 已判 both_decks_empty 平局并清栈；
            # 平局后不再把那批亮牌置入弃牌堆、不再发选人询问（R3）。
            return None
    revealed = tuple(frame.data[_JIANYAN_REVEALED])
    matched = frame.data[_JIANYAN_MATCH]
    if matched is None:
        return _jianyan_discard(host, frame, revealed, owner=owner)

    pool = _male_seats(host.state)
    answer = host.ask_option(
        frame,
        owner,
        Timing.PHASE_PLAY_IDLE,
        skill_id="jianyan:seat",
        options=tuple(_seat_choice(seat) for seat in pool),
    )
    if host.suspended(answer):
        return "stay"
    recipient = _option_seat(answer)
    leftovers = tuple(card_id for card_id in revealed if card_id != matched)
    control = _jianyan_discard(host, frame, leftovers, owner=owner)
    if control == "stay":
        return "stay"
    return host.move_in_frame(
        frame,
        host.state.refs((matched,)),
        to_zone=ZoneRef(Zone.HAND, recipient),
        reason=MoveReason.PUT,
        owner=recipient,
        actor=owner,
    )


JIANYAN_FLOW = SkillFlow(
    name="jianyan",
    steps=(
        # 「选择一种牌的类别或颜色」：一次闭集选项（类别三项 + 颜色两项）。
        PickOption(options=JIANYAN_OPTIONS, optional=False, key="type"),
    ),
    effect=_jianyan_effect,
)
"""【荐言】的一步流水线：选类别 / 颜色 → 亮牌直到符合 → 选一名男性角色获得。"""


# ---------------------------------------------------------------------------
# 界吕蒙 ☆【攻心】（M6 票 06）：观看一名其他角色的手牌 → 可展示一张红桃牌 →
#                           弃置此牌 / 置于牌堆顶
#
# 规则原文（§十九 L2158–L2160）：
#
#     ☆攻心：出牌阶段限一次，你可以观看一名其他角色的手牌，然后你可以展示其中一张
#            红桃牌并选择一项：1. 弃置此牌；2. 将此牌置于牌堆顶。
#
# "观看"是**这一次询问**的牌面授予（不写持久知识）：选牌询问把目标的**整副手牌**放进
# ``revealed``，而可选槽**只**铺红桃（"你可以展示其中一张红桃牌"）——两者同一份询问，
# 故观看与"能不能展示"不会各读一份状态。展示本身落 ``card_reveal``（公开事实）。
# ---------------------------------------------------------------------------

GONGXIN = hero_skill_id("jie_lvmeng", "gongxin")
"""界吕蒙 ☆【攻心】的全限定技能 id（觉醒后由【勤学】授予）。"""

GONGXIN_DISCARD = "discard"
GONGXIN_DECK_TOP = "deck_top"
"""【攻心】的两项：1. 弃置此牌；2. 将此牌置于牌堆顶。"""

GONGXIN_OPTIONS: tuple[str, ...] = (GONGXIN_DISCARD, GONGXIN_DECK_TOP)

_ASK_GONGXIN_HEART = "hero.jie_lvmeng.gongxin.heart"
"""手写询问位置：【攻心】"展示其中一张红桃牌"的那次 ``ask_selection``。"""

_GONGXIN_REVEALED = "gongxin_revealed"
"""帧私有：这张红桃牌已经落过 ``card_reveal``（重入不重复展示）。"""


def _gongxin_targets(state: GameState, owner: int) -> tuple[int, ...]:
    """可以观看的对象：**其他存活且手牌非空**的角色（座位序）。"""
    return tuple(
        player.seat
        for player in state.players
        if player.alive and player.seat != owner and player.hand
    )


def _gongxin_pool(state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]) -> tuple[int, ...]:
    del frame, chosen
    return _gongxin_targets(state, owner)


def _gongxin_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：本阶段没用过 ∧ 有可观看的其他角色。"""
    if not _can_offer(state, ctx):
        return current
    if not _gongxin_targets(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _gongxin_heart_face(host: Any, target: int) -> tuple[tuple[Slot, ...], tuple[int, ...]]:
    """可选槽 = 目标手牌里的**红桃**（可见槽：观看者已经看到了整副手牌）。"""
    hearts = tuple(
        card_id
        for card_id in host.state.player(target).hand
        if host.state.card(card_id).suit == Suit.HEART.value
    )
    slots = tuple(
        Slot(ref=ZoneRef(Zone.HAND, target), card=host.state.card(card_id))
        for card_id in hearts
    )
    return slots, hearts


def _gongxin_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：观看（整副手牌授予）→（可选）展示一张红桃 → 弃置 / 置于牌堆顶。

    ``ask_when_empty=True``（用户裁定 2026-10-31）：目标**有手牌**就必须能观看——没有红桃
    时照发一条"空选择面"的询问（只有 ``Pass``），弹窗展示整副手牌、出口是「放弃」。
    目标有没有手牌是**发动前提**（``_gongxin_targets`` 只收手牌非空的其他角色）；
    观看本身不再受"有没有红桃"影响。

    "置于牌堆顶"是**一次**跨区移动（``move_in_frame(..., to_top=True)``，票 02）：落点随
    delta 落记录，故 hand→DECK 的移动若被 MOVE_AFTER 钩子（【连营】一类）挂起，"置顶"
    也不会被劈成第二步——旧实现是"先追加到牌堆尾、续跑后再 ``place_on_deck``"，挂起时
    牌停在牌堆底（票 01 的实机缺陷）。
    """
    owner = frame.data["source"]
    target = int(answers["seat"][0])
    hand = tuple(host.state.player(target).hand)
    picked = host.ask_selection(
        frame,
        owner=_ASK_GONGXIN_HEART,
        key=f"gongxin:{target}",
        actor=owner,
        timing=Timing.PHASE_PLAY_IDLE,
        spec=SelectionSpec(zones=(Zone.HAND,), total=(1, 1), optional=True),
        build_face=lambda: _gongxin_heart_face(host, target),
        # "观看"：目标的**整副手牌**只授予这一次询问的应答者（不进投影、不落 delta）。
        revealed=tuple(host.state.refs(hand)),
        ask_when_empty=True,
    )
    if host.suspended(picked):
        return "stay"
    if not picked:
        return None
    card_id = int(picked[0])
    if not frame.data.get(_GONGXIN_REVEALED):
        frame.data[_GONGXIN_REVEALED] = True
        # 展示是**公开事实**：落一条 card_reveal（牌随后才离开目标手牌）。
        host.reveal_card(frame, target, host.state.card(card_id))
    answer = host.ask_option(
        frame,
        owner,
        Timing.PHASE_PLAY_IDLE,
        skill_id="gongxin:option",
        options=GONGXIN_OPTIONS,
    )
    if host.suspended(answer):
        return "stay"
    if answer.choice == GONGXIN_DISCARD:
        return host.move_in_frame(
            frame,
            host.state.refs((card_id,)),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=owner,
            actor=owner,
        )
    return host.move_in_frame(
        frame,
        host.state.refs((card_id,)),
        to_zone=ZoneRef(Zone.DECK),
        reason=MoveReason.PUT,
        owner=target,
        actor=owner,
        to_top=True,
    )


GONGXIN_FLOW = SkillFlow(
    name="gongxin",
    steps=(
        PickSeats(lo=1, hi=1, pool=_gongxin_pool, optional=False, key="seat"),
    ),
    effect=_gongxin_effect,
)
"""【攻心】的流水线：选一名其他角色 → 观看其手牌 →（可）展示红桃 → 弃置 / 置顶。"""


# ---------------------------------------------------------------------------
# 登记：一条声明 = 候选回调 + 发动回调（两者共用同一个 skill_id）
# ---------------------------------------------------------------------------


ActivationHandler = Callable[[Any, Any], Any]
"""发动回调：``(host, frame) -> Control``，与 ``OPS`` / 钩子同形。"""


@dataclass(frozen=True, slots=True)
class ActiveSkill(HeroSkillDecl):
    """A 族一条技能的**声明**：候选构造 + 发动主体（票 04 §表一行）。

    ``activate`` 与 ``flow`` **恰有一个**：未迁的主动技（票 01 的【离间】）给手写回调；
    迁到步骤流水线的技能（票 02 起用 :class:`SkillFlow` 声明）给 ``flow``，回调由
    :func:`_activation_handler` 现建（票 12 §4：旧落点写作 ``flow.flow_handler``，那个通用
    工厂拿不到帧、已删）。这样声明面只有一份真源（谁发动、问什么、怎么结算），不会出现
    "回调与声明各写一套"的漂移。
    """

    offers: Callable[[GameState, ModifierContext, Any], Any]
    activate: ActivationHandler | None = None
    flow: SkillFlow | None = None
    event_flows: tuple[SkillFlow, ...] = ()
    """**其余**可按状态切换的流水线（qunying 票 10；``flow`` 是静态回退那一份）。

    登记用：:func:`~sgs.skills.preactivation._build_flows` 把 ``flow`` 与这里的每一份都
    写进 ``FLOWS``（静态读者只取第一份 = ``flow``；按状态现算的读者走 ``flow_resolver``）。
    没有解析器的技能留空 = 既有声明一字不改。
    """
    flow_resolver: "Callable[[GameState, int], SkillFlow | None] | None" = None
    """按**持有者状态**现算流水线（qunying 票 10 的加法；缺省 ``None`` = 静态 ``flow``）。

    同一条技能在同一时刻要给出两套发动面时用它（首个消费者 =【谦逊】：代价事件先结算，
    之后技能再可发动、进入效果事件）。``flow`` 仍是**静态登记**那一份（``FLOWS`` 的派生
    与"这条技能有流水线"的判据读它），本字段只覆盖"这一次发动按哪一份跑"：启动回调、
    ``preactivation_for`` / ``validate_activation`` / ``preview_activation`` 读同一份解析
    （:func:`~sgs.skills.preactivation.flow_for`）。返回 ``None`` = 此刻没有可发动的流水线。
    """
    deck_arrange: Any = None
    """本条技能的**牌堆顶 / 两行排列规格**（shiji-yan-shenjiangwei 票 02 的加法）。

    与 B 族（阶段体 / 钩子）的 :attr:`~sgs.skills.catalog.SkillDef.deck_arrange` **同一份
    对象**，由 :func:`active_skill_definitions` 原样透传：它是接入层投影回答"这一次
    ``ARRANGE`` 询问摆几行、切分点在哪、能不能调序"的唯一真源
    （``tools/sgs_web/projection._arrange_spec``）。A 族此前没有这个口子 —— 主动技里手写
    ``ask_arrange`` 的询问因此在网页上恒 ``arrange: null``（界面 fail-closed「排列不可用」）。

    缺省 ``None`` ⇒ 既有 A 族声明的定义逐字段不变（它们本来就不发 ``ARRANGE``）。
    首个消费者 = 神姜维【星魂】（两行交换：上排「牌堆顶」5 张、下排「手牌」）。
    """
    auto_start: "Callable[[GameState, int], bool] | None" = None
    """此刻这条技能的清单要不要**自动展开**（qunying 票 11 的加法；缺省 ``None``）。

    ``(state, owner) -> bool``，由 :func:`~sgs.skills.preactivation.auto_start_for` 从声明
    派生（不手抄 id 名单）。首个消费者 =【谦逊】：代价事件结算完、效果事件待选时返回真，
    出牌阶段询问因此点名这条技能（``PlayPhaseQuery.auto_start``），界面直接摊开它的清单，
    玩家不必再点一次技能按钮。返回假 = 走既有「点技能按钮进入」入口，其余技能一字不改。
    """
    extra_modifiers: tuple[Modifier, ...] = ()
    """候选之外**额外**的修饰器（M6 票 04 的加法；缺省空 = 既有七条一字不改）。

    【义绝】的"你使用红桃【杀】对其造成的伤害 +1"是同一张武将牌上的一条**连续型**效果：
    它必须与候选入口共用同一个 ``SkillDef``（一个技能一条定义），故在声明面留一个修饰器
    口子，由 :func:`active_skill_definitions` 合并进定义。
    """
    requirement: str | None = None
    """这条技能"需要玩家做什么"的**覆盖文案**（M6 票 07；缺省 ``None`` = 读
    :data:`_REQUIREMENTS` 的短 id 那一行）。标准 / 界两版同短 id 但牌面不同时用它。"""
    step_requirements: Mapping[str, str] | None = None
    """**分步文案的覆盖**（M6 票 14；缺省 ``None`` = 读 :data:`_STEP_REQUIREMENTS` 的短 id
    那一行）。标准 / 界两版同短 id 但**步骤次序 / 角色不同**时用它（界【离间】先选目标、
    再选使用者，两次询问的文案因此与标准版相反）。键 = 步骤名，须覆盖该 flow 的每个步骤
    （缺键的步骤 `Step.wording` 为空串）。"""
    preactivated: bool = False
    """本技能是否已迁到**预发动**（W4-1 的迁移开关，缺省 ``False``）。

    ``True`` 时引擎在出牌阶段把它的 ``ActivateSkill`` 骨架从 ``legal_actions`` 里删掉、
    只由 ``PlayPhaseQuery.preactivations`` 表达可用性（清单由 ``flow`` 渲染）。本票只落
    机制，逐条技能由 W4-2 翻这个位——翻之前既有候选 / 测试 / 录像一字不改。
    """
    skill_type: SkillType = SkillType.NORMAL
    """技能类型（韬·刘备【义起】的加法，缺省 ``NORMAL`` ⇒ 既有 A 族声明一字不改）。

    与 :class:`~sgs.skills.phase_body.PhaseBodySkill.skill_type` **同一形状**：限定技在
    被动侧由派发环按 ``SkillDef.skill_type`` 挡（"整局已用"位），主动侧没有派发环，故
    这里把它透进 ``SkillDef``，并由 A 族自己的两处通用闸兑现：

    - **候选**：:func:`_limited_offers` 在"整局已用"之后不再产出候选；
    - **落位**：:func:`_activation_handler` 的提交点调
      :func:`~sgs.skills.catalog.mark_limited_skill_used`（与被动侧的执行完落位同姿态）。
    """
    hooks: tuple[Hook, ...] = ()
    """这条主动技**同时带**的时机钩子（W6 票 06 的加法，缺省空 ⇒ A 族既有声明零改动）。

    一条牌面可以"既有触发段、又有可主动发动的段"（界【渐营】① 钩子 + ② 主动技）：两半必须
    住进**同一条** ``SkillDef``——``CATALOG`` 是 ``{skill_id: definition}`` 的字典推导，
    同 id 的两条声明**后者静默覆盖前者**（于是 A 族入口或钩子整条消失，且现有断言全绿）。
    这里留一个声明口，由 :func:`active_skill_definitions` 原样透传；钩子自己若带 ``flow``，
    由 :data:`~sgs.skills.preactivation.FLOWS` 的派生照常登记（与被动技同一条派生）。
    """

    charge: ChargeDecl | None = None
    """本条技能是不是**蓄力技（X/Y）**（mou-gong-zhi-mouliubei 票 01 的加法；缺省 ``None``）。

    A 族此前没有蓄力技载体（第一条 = 谋刘备【仁德】，既是"点击即发动"的主动技、又带
    ``（0/8）``），而 :class:`~sgs.skills.catalog.SkillDef.charge` 只服务直接写 ``SkillDef``
    的 B / C 族声明。这里补一个**可选**透传位：缺省 ``None`` ⇒ 既有 A 族声明逐字段不变。

    数据侧另一半住在 ``HeroSkill.charge``（`heroes.mou_gong_zhi.json` 的
    ``"charge": {"x": 0, "y": 8, "cost": 2}``），加载期逐值对账（``heroes.charge_missing`` /
    ``charge_not_registered`` / ``charge_mismatch``，`src/sgs/data/loader.py`）。
    池与上限都是**座位级派生量**（`sgs.skills.charge_capability`），与锁定 / 限定正交。
    """

    supply: Supply | None = None
    """作为**"需要牌"窗口的提供者**时，候选期能提供什么（need-card-supply 票 01）。

    与 ``need_card_tier`` 同一姿态的**声明**字段：原样透传给 ``SkillDef.supply``，
    判据只在供需闸门读它（``effects/actions.py::_supply_gate``）。票 04 起唯一的真实载体是
    【蛊惑】的 ``kind="preconversion"``——逐张手牌按来源牌的花色 / 点数报供给（展开点 =
    ``effects/supply.py::supplies_of_action``，本声明只说"我是预转化"）；票 01 立在这里的
    ``unknown`` 已按票 07 删除（票 03 / 04 之后没有生产者）。
    """

    need_card_tier: int | None = None
    """作为**"需要牌"窗口的提供者**时的优先级档覆盖位（票 04 §3；缺省 ``None`` = 按载体派生）。

    只服务"载体与产物不同档"的转化类提供者：载体是武将牌（= 武将档 0）、产物却是转化牌，
    而 Q16 / Q17 裁定"转化牌与真牌同为第 2 档" ⇒ 今天的两个消费者（【蛊惑】与界【渐营】②）
    在各自声明上写 ``2``。原样透传给 ``SkillDef.need_card_tier``，判据只在
    :func:`~sgs.effects.need_card_tier` 读它——派发逻辑里没有技能 id 名单。
    """

    badge: BadgeKind | None = None
    """这条主动技有没有**座位常驻状态标签**（skill-display 票 04 的加法；缺省 ``None``）。

    与 :attr:`~sgs.skills.phase_body.PhaseBodySkill.badge` **同形状**：A 族今天唯一的消费者
    是界【渐营】——它的 ① 钩子与 ② 提供者住在**同一条**声明里，故标签位只能挂在这里。
    原样透传给 ``SkillDef.badge``（声明面只有这一条真源），数据由投影侧登记表
    :data:`sgs_web.projection.BADGE_PROVIDERS` 按 skill id 取——本字段不带数据、只带档位。

    同一条声明同时是钩子的载体时，这个位也必须写在**这一条**上：同 id 的两条 ``SkillDef``
    在 ``CATALOG`` 里后者静默覆盖前者，分家写等于丢一半。
    """

    fixed_hand_count: Any = None
    """这条主动技有没有**把手牌数固定为 N** 的持续效果（bingshi-jie 票 01 的加法；缺省 ``None``）。

    与 :attr:`~sgs.skills.catalog.SkillDef.fixed_hand_count` 同一个位（回调
    ``(state, seat) -> int | None``，查询期现算），这里只是给 A 族声明留一个口子
    （首个载体 = 势赵云【武翊】④）。读口 = :func:`~sgs.effects.fixed_hand_count`。
    """

    per_round_limit: bool = False
    """这条主动技有没有**每轮限 X 次**（bingshi-jie 票 01 的加法；缺省 ``False``）。

    与 :attr:`~sgs.skills.catalog.SkillDef.per_round_limit` **同一个位**，这里只是给它
    留一个声明口：A 族技能的 ``SkillDef`` 由 :func:`active_skill_definitions` 统一装配，
    没有这个字段就没法把"每轮限次"透传过去，而 ``round_limit_present()`` 正是靠那一位
    决定记录流要不要落 ``turn_change``（不给 ⇒ 轮次不落记录、回放重建不出
    ``round_use_counts``，每轮限次的技能会静默漂）。首个载体 = 势赵云【武翊】。
    """

    def __post_init__(self) -> None:
        if (self.activate is None) == (self.flow is None):
            raise ValueError(f"{self.skill_id} 必须恰有 activate / flow 之一")


# ---------------------------------------------------------------------------
# 韬·刘备【义起】（自制包；「限」）：观看弃牌堆顶 x 张 → 获得一种类型的所有牌 →
# 失去武将牌上除此技能外的所有技能 → 获得【武圣】【咆哮】
# ---------------------------------------------------------------------------

YIQI = hero_skill_id("tao_liubei", "yiqi")
"""韬·刘备【义起】的全限定技能 id（A 族第一条**限定技**）。

牌面（用户 `技能.txt`）：(限) 出牌阶段内，你可以观看弃牌堆顶 x 张牌，选择并获得其中一种
类型的所有牌，然后你失去武将牌上除此技能外的所有技能并获得【武圣】、【咆哮】
（x 为弃牌堆牌数整除 10）。

用户 2026-10-31 逐条裁定的三处（`06`（§5「程序化约定与偏离一手」）韬·刘备行）：

- **x = 0 不能发动**（弃牌堆不足 10 张 ⇒ 候选不出现，与"付不起"同档）；
- **观看 = 自启亮牌弹窗**，随后**提示区恒 3 个选项**（基本 / 锦囊 / 装备），
  **必须选 1 个、不可放弃**（选中顶 x 张里没有的类型 ⇒ 本次不得牌，仍继续后面的失去 / 获得）；
- **"失去"严格按牌面派生**：武将牌技能清单减【义起】，代码里不出现具体技能 id。
"""

YIQI_DECK_PER_CARD = 10
"""x 的分母：**弃牌堆张数整除 10**（向下取整；牌面"x为弃牌堆牌数整除10"）。"""

WUSHENG_STANDARD = hero_skill_id("guanyu", "wusheng")
"""【义起】授予的☆【武圣】= **标准版**（用户裁定"就是标武圣，照搬即可"）。"""

PAOXIAO_STANDARD = hero_skill_id("zhangfei", "paoxiao")
"""【义起】授予的☆【咆哮】= **标准版**（用户裁定"就是标咆哮，照搬即可"）。"""

_YIQI_GAINED_KEY = "yiqi_gained"
"""帧私有：这一步的获得已经搬完（搬牌挂起后的续跑不重搬）。"""

_YIQI_LOST_KEY = "yiqi_lost"
"""帧私有：武将牌上的技能已经失去（`lose_skill` 幂等，但重复遍历没有必要）。"""

_YIQI_GRANTED_KEY = "yiqi_granted"
"""帧私有：☆ 武圣 / 咆哮已经授予（`grant_skill` 幂等，同上）。"""

_YIQI_TYPES: tuple[str, ...] = ("basic", "trick", "equipment")
"""类型步的**恒 3 项**闭集（用户裁定：给 3 个选项，不收窄成"实际出现的类型"）。"""

_YIQI_CATEGORY: dict[str, Category] = {
    "basic": Category.BASIC,
    "trick": Category.TRICK,
    "equipment": Category.EQUIPMENT,
}
"""选项文本 → 牌类（数据的 :class:`~sgs.data.Category` 三档；标签由前端
``options.js:OPTION_LABELS`` 给中文）。"""


def _yiqi_view_count(state: GameState) -> int:
    """x = 弃牌堆张数 **整除 10**（动态量：每次取用时按当下张数现算，账本 L775⑤）。"""
    return len(state.discard) // YIQI_DECK_PER_CARD


def _yiqi_top_cards(state: GameState) -> tuple[CardRef, ...]:
    """弃牌堆**顶** x 张 = ``state.discard`` 的**尾部**（列表按置入序，最后置入的在堆顶）。

    纯状态读：不抽随机数、不落 delta、不搬牌 —— 观看只是看。两个步骤与 effect 各自现算
    同一批牌（步骤之间没有能改动弃牌堆的操作），故不必帧内缓存。
    """
    count = _yiqi_view_count(state)
    if count <= 0:
        return ()
    return tuple(state.card(card_id) for card_id in state.discard[-count:])


def _yiqi_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：出牌阶段 + 本人 + x ≥ 1（限定技的"整局已用"闸由 :func:`_limited_offers` 包在外层）。"""
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if not _yiqi_top_cards(state):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _yiqi_revealed(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[CardRef, ...]:
    """选项步授予的牌面 = 弃牌堆顶 x 张（投影按"``SELECT_OPTION`` ∧ ``revealed`` 非空"开选择型弹窗）。"""
    del frame, owner, answers
    return _yiqi_top_cards(state)


def _yiqi_lost_skill_ids(state: GameState, owner: int) -> tuple[str, ...]:
    """「武将牌上除此技能外的所有技能」= 武将牌技能清单 **减【义起】**（用户 Q7）。

    清单来自数据表（:func:`~sgs.data.hero_card_skill_ids`，它已排除 ☆ 条目）⇒ 本将今天的
    结果是【从讨】一条，但**代码里不出现"从讨"这个 id**：武将牌上多一条技能时它也会被
    失去，断言的构造性用例钉这一点。
    """
    hero_id = state.player(owner).hero
    if hero_id is None:
        return ()
    return tuple(
        skill_id for skill_id in hero_card_skill_ids(hero_id) if skill_id != YIQI
    )


def _yiqi_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：获得该类型的所有牌 → 失去武将牌上除【义起】外的技能 → 授予☆武圣 ★咆哮。

    三段各带帧内游标：搬牌会内联派发"获得牌后"一类钩子，挂起后的续跑既不重做也不漏做。
    选中一个**顶 x 张里没有的**类型时第一段零搬牌——用户裁定 3 项恒在，故这是合法的
    （不取消，照样完成后面的失去 / 获得）。
    """
    state = host.state
    owner = int(frame.data["source"])
    wanted = _YIQI_CATEGORY[str(answers["type"])]
    if not frame.data.get(_YIQI_GAINED_KEY):
        in_pile = set(state.discard)
        cards = tuple(
            card
            for card in _yiqi_top_cards(state)
            if card.card_id in in_pile
            and card_category(state.pack_id, card.type) is wanted
        )
        if cards:
            control = host.move_in_frame(
                frame,
                cards,
                to_zone=ZoneRef(Zone.HAND, owner),
                reason=MoveReason.PUT,
                owner=owner,
                actor=owner,
            )
            if control == "stay":
                return "stay"
        frame.data[_YIQI_GAINED_KEY] = True
    if not frame.data.get(_YIQI_LOST_KEY):
        frame.data[_YIQI_LOST_KEY] = True
        for skill_id in _yiqi_lost_skill_ids(state, owner):
            host.lose_skill(owner, skill_id, frame=frame)
    if not frame.data.get(_YIQI_GRANTED_KEY):
        frame.data[_YIQI_GRANTED_KEY] = True
        host.grant_skill(owner, WUSHENG_STANDARD, frame=frame)
        host.grant_skill(owner, PAOXIAO_STANDARD, frame=frame)
    return None


YIQI_FLOW = SkillFlow(
    name="yiqi",
    steps=(
        # **一问**：选项步带上观看授予（`revealed` = 弃牌堆顶 x 张）。投影按形状把这个
        # 选项步开成选择型弹窗——牌面画在弹窗里（只读、仅自己可见），3 个类型按钮也在同一
        # 个弹窗里；点一个即提交（`optional=False`：必须选 1 个、不可放弃）。
        # 不分两步的理由（2026-10-31 实机验收）：第一步"只看不选"在预发动清单里是个空步骤，
        # 而清单是"发动前一次填完"的形态，没有"先看到牌"这一环 ⇒ 带观看授予的流水线整条
        # 不下发清单（`flow.manifest`），走"点技能按钮 → 逐步问"。
        PickOption(
            options=_YIQI_TYPES,
            optional=False,
            key="type",
            revealed=_yiqi_revealed,
        ),
    ),
    effect=_yiqi_effect,
    # 限定技的"一次"是**整局**，不是本阶段 ⇒ 不落 `_USED` 阶段位（整局位由提交点落）。
    once_per_phase=False,
)
"""【义起】的一步流水线：观看弃牌堆顶 x 张 + 三选一（同一问）→ 获得 / 失去 / 授予。"""


# ---------------------------------------------------------------------------
# 移动版于吉【蛊惑】（神话再临·风包·移动版；用户 2026-11-01 读法裁定）
#
# 牌面（`D:\\SGS_HEROS\\神话再临-风包\\于吉\\技能.txt`，逐字）：
#   你可以扣置一张手牌，将此牌当任意一张基本牌或普通锦囊牌使用或打出。若有其他角色质疑
#   则翻开此牌且此牌作废，若为：假，质疑者各摸一张牌；真，质疑者各失去1点体力，然后若
#   被质疑的牌的花色为♥️，此牌依旧进行结算。
#
# 用户裁定（2026-11-01）：
#   · **两个入口**：① 出牌阶段主动使用；② 任何时候"需要使用 / 打出一张基本牌或普通锦囊牌"
#     时进入询问（同【武圣】【龙胆】，区别只是产物牌名覆盖全部基本牌 + 普通锦囊牌）；
#   · **扣置算失去牌**；质疑者 = **其他所有存活角色**；
#   · 质疑顺序 = **从下家起逆时针**，**收齐全部答复后**再按同一顺序依次执行结果；
#   · 触发次数**无限制**；作废 = 牌从**效果区**进弃牌堆（扣置时已离开手牌）。
#
# 本节的落点：**出牌阶段入口走两步流水线**（选牌 → 声明；用户 2026-11-02 的 Q3A 裁定 =
# "点蛊惑 → 选 1 张手牌 → 牌名弹窗 → 一次提交"，故它翻成 `preactivated`），段 3–8 仍是
# 手写段机；质疑的**逐座位循环**留在段机里（流水线语言没有循环步骤，见 `flow.py:SkillFlow`
# 的边界）。`扣置` = 手牌 → 处理区（`MoveReason.LOSE`，`MOVE_AFTER` 因此照常触发"失去牌后"），
# `验明` = `Engine.reveal_card`（M5-06 的公开揭示），`作废` = 处理区 → 弃牌堆。
# ---------------------------------------------------------------------------

GUOHUO = hero_skill_id("yuji_mobile", "guohuo")
"""移动版于吉【蛊惑】的全限定技能 id。"""

GUOHUO_DOUBT = "guohuo_doubt"
GUOHUO_TRUST = "guohuo_trust"
"""质疑 / 相信两个选项（`options.js:OPTION_LABELS` 各一条；闭集两选项 ⇒ 牌桌按钮组）。"""

_ASK_GUOHUO_CARD = "hero.yuji_mobile.guohuo.card"
"""手写询问位置（票 22）：扣置选牌。目标 / 质疑那两问的 `owner` 由技能 id 派生。"""

_GUOHUO_STAGE = "guohuo_stage"
_GUOHUO_SOURCE = "guohuo_source"
_GUOHUO_NAME = "guohuo_name"
_GUOHUO_TARGETS = "guohuo_targets"
_GUOHUO_DESIGNATIONS = "guohuo_designations"
_GUOHUO_KOUCHU = "guohuo_kouchu"
_GUOHUO_ASKED = "guohuo_asked"
_GUOHUO_YES = "guohuo_doubted"
_GUOHUO_REVEALED = "guohuo_revealed"
_GUOHUO_RESULT = "guohuo_result_next"
_GUOHUO_RESULT_SEAT = "guohuo_result"
_GUOHUO_SETTLED = "guohuo_settled"
"""帧私有游标：扣置已完成 / 已问过谁 / 谁质疑了 / 验明过了 / 结果执行到第几个 / 收尾已完成。

每条都是"重入既不重做也不漏做"的落点（`CODING_STANDARDS.md` §3：会挂起的操作必须幂等）。
``_GUOHUO_RESULT_SEAT`` 是逐座位的结果位前缀（``guohuo_result:<seat>``）。
"""

_GUOHUO_PROVIDER_STAGE = "guohuo_provider_stage"
""""需要牌时"入口（提供者）的段游标：扣置 / 声明 / 扣置进处理区 / 质疑。

**与出牌阶段入口分开住**：提供者在**外层窗口的帧**上跑（【杀】的结算帧 / 锦囊的结算帧 /
濒死帧），出牌阶段入口在 SKILL 帧上跑——两套段机各自推进，共用的只有质疑 / 验明 / 结果
那一段。收尾**不压任何帧**：产物写进 ``PROVIDER_CARD_KEY``、"需要是否被满足"写进
``PROVIDER_SATISFIED_KEY``，由外层窗口按自己那一份规则消费（票 03）。"""

_GUOHUO_SELF_RESCUE_NAMES: frozenset[str] = frozenset(
    type_id
    for type_id, behavior in CARD_BEHAVIORS.items()
    if behavior.target_rule.near_death_self_only
)
"""**濒死自救**能当【桃】用的牌型：行为表声明 ``near_death_self_only`` 的那几张（当前只有
【酒】）。

与真牌路径（`effects/actions.py:_peach` 的候选过滤）读**同一份**声明，故"濒死者自己手牌里
能给什么"与"蛊惑能声明什么"不会各说各话；用户 2026-11-02 裁定：濒死自救【酒】与【桃】同档，
**不受**出牌阶段那次酒的限制。
"""


def _guohuo_declaration_table(state: GameState) -> dict[str, str]:
    """此刻可声明的牌名：``显示名 → 牌型 id``。

    范围 = **基本牌 + 普通锦囊**（排除延时锦囊），且**本牌堆里真有这种牌**——与界【龙胆】
    的 ``_product_in_pack`` 同一判据（108 档没有【酒】，把它列进选项会产出一张牌堆里不存在
    的虚拟牌）。

    **本表不筛"需要附带指定"的牌**（【借刀杀人】的 Bn）：有 designation 段的入口据此照用
    （【蛊惑】的段 4b、【佐幸】的 designation 段），没有那一问的入口必须再筛一道
    （:func:`needs_designation`，见 `_qianxun_declaration_table` 与 `ai-view` 票 10 的
    实机崩溃）——否则"选项 ⇒ 使用"这条链会在 `resolve_borrowed_sword` 处 fail-closed。
    """
    table: dict[str, str] = {}
    known: set[str] = set()
    for card in state.cards:
        if card.type in known:
            continue
        category = card_category(state.pack_id, card.type)
        if category is Category.BASIC or (
            category is Category.TRICK and not behavior_for(card).is_delayed
        ):
            known.add(card.type)
            table.setdefault(card.name, card.type)
    return table


def _guohuo_unusable_names(
    state: GameState, seat: int, source_card: int, table: Mapping[str, str]
) -> frozenset[str]:
    """此刻**用不了**的牌名（`check_targets` 现算）：界面置灰、校验器照同一份裁决。

    出牌阶段的【闪】/【无懈可击】没有目标池、【桃】在满体力时不可用、【杀】在攻击范围外
    没有目标 ⇒ 这些名字**列出来但点不动**（用户 Q1A：牌名弹窗列全牌堆名，把"此刻没有合法
    目标"的名字置灰；`edge-cases.md` 的 O1 已同步成「删掉 **或** 置灰」两种处置）。

    产物继承来源牌的花色 / 点数，故这一步必须按**刚选的那张牌**现算——同一张牌名闭集在
    不同来源牌下"能不能用"可以不同（黑【杀】撞【仁王盾】一类）。
    """
    return frozenset(
        name
        for name, type_id in table.items()
        if not check_targets(
            state, seat, transformed_card(state, (source_card,), type_id)
        )
    )


def _guohuo_selected_card(answers: FlowAnswers) -> int | None:
    """流水线第一步的答案（扣置哪张牌）→ 实体牌 id；还没有 ⇒ ``None``。

    清单渲染与校验两条路都用它：前者给的是**代表值**（``_answer_shape`` 的元组），故这里
    对形状不做假设，只取第一个元素。
    """
    picked = answers.get("card")
    if not picked:
        return None
    return int(tuple(picked)[0])


def _guohuo_name_options(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """牌名弹窗的**全量**闭集：本牌堆真有的全部基本牌 + 普通锦囊（用户 Q1A）。

    这一段与"此刻能用"**分开**：`_guohuo_declaration_table` 回答"牌堆里有没有这种牌"，
    `_guohuo_name_disabled` 回答"这张来源牌此刻能不能用它"。旧实现把两道闸并成一道
    （票 04 §3 之前的 `_guohuo_legal_names` 只留下能用的名字，已删），于是没用的名字连
    提示都看不到。
    """
    del frame, owner, answers
    return tuple(_guohuo_declaration_table(state))


def _guohuo_name_disabled(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """全量闭集里**此刻用不了**的那些（界面置灰；校验器独立拒收，不靠界面挡）。"""
    del frame
    source = _guohuo_selected_card(answers)
    if source is None:  # 前序还没选牌（清单的退化路径）⇒ 没有可置灰的依据
        return ()
    table = _guohuo_declaration_table(state)
    return tuple(
        name for name in table if name in _guohuo_unusable_names(state, owner, source, table)
    )


def _guohuo_virtual(state: GameState, frame: Any) -> CardRef:
    """本次扣置牌按**声明的牌名**转化出来的那张虚拟牌（单源 ⇒ 继承花色 / 点数）。"""
    return transformed_card(
        state, (int(frame.data[_GUOHUO_SOURCE]),), str(frame.data[_GUOHUO_NAME])
    )


def _guohuo_doubters(state: GameState, owner: int) -> tuple[int, ...]:
    """要表态的座位：**其他所有存活角色**，**从下家起逆时针**（用户裁定）。"""
    count = len(state.players)
    order = seats_from(state, (owner + 1) % count, count)
    return tuple(seat for seat in order if seat != owner and state.player(seat).alive)


def _guohuo_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """出牌阶段入口：手里有牌就给一条 ``ActivateSkill``（无次数限制 ⇒ 不落阶段位）。"""
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if not state.player(ctx.subject).hand:
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


# ---------------------------------------------------------------------------
# 蛊惑的第二个入口："需要使用 / 打出一张基本牌或普通锦囊牌"时的**提供者**
#
# 用户裁定（2026-11-01）的②：同【武圣】【龙胆】，区别只是产物牌名覆盖全部基本牌 + 普通锦囊。
# 落点 = 提供者（不是转化候选）：扣置 / 逐座位质疑都发生在**受理这次响应之前**，故"作废"
# 不需要在受理后回滚（``UseCard`` 转化候选在受理那一刻就把 ``canceled`` 写死，见
# ``steps.py`` 的【闪】步）。
#
# 六扇窗口都有 provider 分支（票 03 补齐了后三扇）：`steps.py` 的【闪】步与无懈的收集式
# 窗口、`ops.py` 的南蛮 / 万箭 / 决斗 / 借刀、以及濒死求【桃】。**产物交给窗口**：技能只
# 扣置 → 声明 → 质疑 → 验明，然后把这件产物（虚拟牌）写进 ``PROVIDER_CARD_KEY``；"怎么
# 消费它"（使用 / 打出 / 求桃的回复结算 / 借刀打向 Bn / 无懈的"先声明、赢家才使用"）由
# 窗口按自己那一份规则决定。故本模块不认窗口形状，"这扇窗口要什么牌"由引擎写进
# ``PROVIDER_REQUIRED_KEY``（候选期读同一份事实的 ``ctx.respond_required``）。
#
# **票 16 起不再手抄**：窗口集合 / 要哪张牌 / 候选追加都走框架：
# - 登记表 = `skills/catalog.py` 的 ``CARD_REQUEST_WINDOWS``（每扇窗口的 scope / cause /
#   mode / 要的牌 / 需要还是可以 / 谁参与，代码侧唯一真源）；
# - 共享判据 = `required_card(ctx)`（票面 §2.1：蛊惑与之后的转化技都调它）；
# - 候选追加 = `ProviderWindows.offers`（本技能的声明见 ``GUOHUO_PROVIDER_WINDOWS``），
#   受理 / 产物交接的公共件在 `skills/lord_request.py`（``provider_required`` /
#   ``provider_deliver`` / ``provider_give_up``）。
# ---------------------------------------------------------------------------


def _guohuo_provider_payable(
    state: GameState, ctx: ModifierContext, required: str
) -> bool:
    """【蛊惑】**自己**的"付得起"谓词（提供者公共件调它；其余三条共有谓词在框架里）。

    三条都是牌面事实、不是窗口形状：

    1. 手牌非空（产物是**扣置一张手牌**换来的）；
    2. 本牌堆真有一种牌名能当 ``required``（``_guohuo_response_names``：牌名闸门
       ``satisfies_required`` + 求桃窗口对濒死者的【酒】放宽）；
    3. **借刀窗口够得着 Bn**：产物是一张【杀】，与真牌候选同一道判据
       （``forced_use_targets``，Bn 由 ``ctx.respond_targets`` 给出）。三个杀族牌名共用
       同一套目标规则，逐个判而非只判一个，免得多写一份"哪个牌名算数"。
    """
    if not state.player(ctx.subject).hand:
        return False
    table = _guohuo_response_names(state, required)
    if not table:
        return False
    if ctx.respond_mode is RespondMode.USE and ctx.respond_targets:
        # 产物是【杀】⇒ "它够不够得着 Bn"是**产物牌**的事实（与真牌候选同一道判据
        # ``forced_use_targets``），不是窗口形状：两个入参（``respond_mode`` /
        # ``respond_targets``）本来就随候选派发下传，这里只读它们、不另推窗口。
        if not any(
            forced_use_targets(
                state,
                ctx.subject,
                pure_virtual_card(state, type_id),
                ctx.respond_targets,
            )
            for type_id in table.values()
        ):
            return False
    return True


GUOHUO_PROVIDER_WINDOWS = ProviderWindows(
    # 声明"我在哪些窗口参与"：逐一对应 `CARD_REQUEST_WINDOWS` 里 providers=True 的行
    # （四档语境 DODGE / RESPOND / PEACH / NULLIFY 的全部**十**扇窗口；框架按语境集合派发）。
    keys=(
        "dodge",
        "arrow_barrage",
        "peach",
        "barbarian_invasion",
        "duel",
        "borrowed_sword",
        "luanwu",
        "nullify",
        # sp2-zhugeke 票 04：`taoxin` / `mou_taoxin`（夏侯霸 ☆【挑衅】/ 谋姜维【挑衅】）同样是
        # "需要使用一张【杀】"的窗口 ⇒ 蛊惑该参与（先漏登记，本票补齐）。
        "taoxin",
        "mou_taoxin",
    ),
    can_pay=_guohuo_provider_payable,
)
"""【蛊惑】的**提供者窗口声明**（票 16 §2.4）：候选追加因此只有一处实现。

十扇：四档语境 DODGE / RESPOND / PEACH / NULLIFY 里 `providers=True` 的全部窗口。
改判（``REJUDGE``）不在里面——那是登记表里"登记但排除"的一行（既不是使用也不是打出）。
"""


def _guohuo_provider_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """提供者入口的候选：需要牌时本技能付得起 ⇒ 追加 ``ActivateSkill``（共用实现）。

    "每提供者只问一次"（``ctx.providers_used``）、"收集式窗口的赢家已定就闭嘴"
    （``ctx.respond_declared``）、"只要需要者自己的实例"（``ctx.owner == ctx.subject``）
    三条都是**提供者的共有纪律**，住 :meth:`ProviderWindows.offers`；本技能的谓词只有
    :func:`_guohuo_provider_payable` 那三条。
    """
    return GUOHUO_PROVIDER_WINDOWS.offers(state, ctx, current)


def _guohuo_response_names(
    state: GameState, required: str, *, asker: int | None = None, dying: int | None = None
) -> dict[str, str]:
    """**"需要牌"窗口**里可声明的牌名：``显示名 → 牌型 id``（只留能当 ``required`` 的）。

    与出牌阶段同一个底表（:func:`_guohuo_declaration_table`：基本牌 + 普通锦囊、且本牌堆
    真有），最后那道闸不同——这里判"它能不能充当这次响应"（牌名闸门 ``satisfies_required``，
    杀族请求因此含火 / 雷【杀】）；出牌阶段则**列全**，把"此刻没有目标池"的名字交给
    :func:`_guohuo_name_disabled` 置灰（票 04 §3）。两道闸都只有一份实现，不给技能再写一份
    "什么牌能当什么牌"。产物按**纯虚拟牌**试闸：它要的是牌名，与来源牌的牌面（花色 / 点数）
    无关。

    **求桃窗口的语境放宽**（用户 2026-11-02 裁定）：牌名闸门是逐字比对的，【酒】永远不
    满足 ``peach``；但**濒死者自己**被问时，【酒】与【桃】是同一档自救牌（真牌路径由
    ``TargetRule.near_death_self_only`` 表达同一件事，见 `effects/actions.py:_peach`）。
    故这里按同一份语境补一条：``asker == dying`` ⇒ 允许声明【酒】。别人濒死时**不**放宽
    （酒只能自救）；濒死自救的酒**不受**出牌阶段那次酒的限制（不查计数、也不记账）。
    """
    extra: frozenset[str] = frozenset()
    if PEACH_RESPONSE_CARD == required and dying is not None and asker == dying:
        extra = _GUOHUO_SELF_RESCUE_NAMES
    return {
        name: type_id
        for name, type_id in _guohuo_declaration_table(state).items()
        if type_id in extra or satisfies_required(pure_virtual_card(state, type_id), required)
    }


def guohuo_preconversion_products(
    state: GameState,
    required: str,
    *,
    asker: int | None = None,
    dying: int | None = None,
) -> tuple[str, ...]:
    """【蛊惑】这一问**能声明的产物牌名**（去重、保持牌堆序；票 04 的逐张供给读它）。

    包装 :func:`_guohuo_response_names` 的**同一份表**——票面 §1 要求"能预转化成的牌名"读
    同一个判据，故这里只做去重与顺序，不新增任何筛选。它是**跨子包的读取口**
    （``effects/supply.py`` 的逐张展开）：``tests/test_scaffold.py`` 不许 ``sgs.effects``
    深层导入 ``sgs.skills.active``，故经 ``sgs.skills`` 的公开面走（票 04 的门禁真撞过）。

    ``asker`` / ``dying`` 与 :func:`_guohuo_response_names` 同义（求桃窗口对濒死者放宽【酒】）。
    """
    table = _guohuo_response_names(state, required, asker=asker, dying=dying)
    return tuple(dict.fromkeys(table.values()))


def _guohuo_truth(state: GameState, frame: Any) -> bool:
    """验明结论：实体牌的**牌型** == 声明的牌名（逐字相等，火【杀】≠【杀】）。

    不走 ``is_slash`` 一类的族判据：验明看的是"是不是就是你说的那张牌"，与"能不能当【杀】
    用"是两件事（后者才是族判据，见 `docs/agents/skill-authoring/shapes.md` 的封闭集登记表）。
    """
    return state.card(int(frame.data[_GUOHUO_SOURCE])).type == str(frame.data[_GUOHUO_NAME])


def _guohuo_live(state: GameState, frame: Any) -> bool:
    """这张被质疑的牌**还要不要结算**：**无人质疑 或（真 且 ♥️）** ⇒ 结算；否则作废。

    牌面原文："若有其他角色质疑则翻开此牌且**此牌作废**，若为：假，质疑者各摸一张牌；真，
    质疑者各失去 1 点体力，然后若被质疑的牌的花色为♥️，此牌依旧进行结算。"

    用户 2026-11-02 的读法（`04` 票 §1 的五行真值表；第四行 = 假 + ♥ + 有人质疑 ⇒ **作废**，
    2026-11-02 实机复验时纠正）：**有人质疑 ⇒ 作废**；真 / 假只决定**质疑者的惩罚**（真 ⇒
    各失 1 点、假 ⇒ 各摸 1 张）；"依旧进行结算"是**真**这张牌在♥️ 时的**追加**豁免 ⇒
    **假牌即便♥️ 也作废**。没人质疑时没有"翻开且作废"那一步，照常结算（与花色、真假无关）。

    ♥ 判据读**来源实体牌**的花色（G6）：声明成【火攻】的红桃牌，看的是那张红桃实体牌，
    不是产物的花色。
    """
    if not frame.data.get(_GUOHUO_YES):
        return True
    source = state.card(int(frame.data[_GUOHUO_SOURCE]))
    return _guohuo_truth(state, frame) and source.suit == Suit.HEART.value


def _guohuo_doubt_round(host: Any, frame: Any, owner: int) -> tuple[Control, bool]:
    """段 5–7：**逐座位质疑 → 翻开验明 → 按收集顺序执行结果**（两个入口共用）。

    牌面的结算与入口无关（出牌阶段主动 / 需要牌时的提供者都走这一段），复制一份就会让
    "真 / 假 / ♥️"在两处各判一次。三段各有自己的帧内游标（``guohuo_asked`` /
    ``guohuo_doubted`` / ``guohuo_revealed`` / ``guohuo_result_next``），每段都可能挂起：
    逐座位询问、扣 1 点体力压出濒死子帧、摸牌内联"获得牌后"。

    返回 ``(control, halted)``：``control`` 非 ``None`` ⇒ 已让出控制权，调用方原样透传；
    ``halted`` ⇒ 摸牌掏空牌堆、本局已判平局（既有 G10），调用方不必再往下结算。
    """
    state = host.state
    asked: list[int] = frame.data.setdefault(_GUOHUO_ASKED, [])
    yes: list[int] = frame.data.setdefault(_GUOHUO_YES, [])

    # ---- 段 5：逐座位质疑（从下家起逆时针；**收齐**答复后再执行结果）----------
    order = _guohuo_doubters(state, owner)
    while len(asked) < len(order):
        seat = order[len(asked)]
        answer = host.ask_option(
            frame,
            seat,
            Timing.USE_ON_USE,
            skill_id=f"{GUOHUO}:doubt",
            options=(GUOHUO_TRUST, GUOHUO_DOUBT),
        )
        if host.suspended(answer):
            return "stay", False
        asked.append(seat)
        if str(answer.choice) == GUOHUO_DOUBT:
            yes.append(seat)

    # ---- 段 6：翻开验明（公开亮出；只揭示、不移动 —— M5-06 的唯一写入口）-----
    if not frame.data.get(_GUOHUO_REVEALED):
        host.reveal_card(frame, owner, state.card(int(frame.data[_GUOHUO_SOURCE])))
        frame.data[_GUOHUO_REVEALED] = True

    # ---- 段 7：按收集顺序依次执行结果（真 ⇒ 各失去 1 点；假 ⇒ 各摸 1 张）------
    truth = _guohuo_truth(state, frame)
    index = int(frame.data.get(_GUOHUO_RESULT, 0))
    while index < len(yes):
        seat = int(yes[index])
        flag = f"{_GUOHUO_RESULT_SEAT}:{seat}"
        if not frame.data.get(flag):
            frame.data[flag] = True
            if truth:
                host.push_frame(
                    FrameKind.LIFE_DECREASE,
                    {"target": seat, "source": None, "amount": 1},
                    timing=Timing.LIFE_DECREASE_BEFORE,
                )
                return "stay", False
            drawn = host.draw_for_hand(frame, seat, 1)
            if drawn == "stay":
                return "stay", False
            if drawn is False:
                return None, True
        index += 1
        frame.data[_GUOHUO_RESULT] = index
    return None, False


def _pick_window_source_card(
    host: Any,
    frame: Any,
    owner: int,
    timing: Timing,
    *,
    ask_owner: str,
    key: str,
    zones: tuple[Zone, ...],
) -> Any:
    """窗口提供者共用的「从自己的某几个区里**牌面直选一张**源牌」那一问。

    两个用户同一形状、只差参数：蛊惑段 1（:func:`_guohuo_pick_card`，只收手牌）与
    界【渐营】② 的窗口受理（:func:`jie_jianying_provider`，手牌 ∪ 装备区）。出牌阶段那
    一问两条技能都由各自的 `PickCards` 步承担（预发动清单画得出），故这里是**窗口那一侧
    唯一**的选源牌实现：`ask_selection` 的帧内答案缓存、只读牌面（`reveal_hand`）与
    "一张"的语义都只写一遍。

    返回 ``card_id`` / ``None``（池为空，零张）/ ``SUSPEND``（挂起）；``ask_owner`` 是
    手写询问位置（票 22 的登记），``key`` 是帧内答案缓存键，两者都**不是** ``skill_id``。
    """
    picked = host.ask_selection(
        frame,
        owner=ask_owner,
        key=key,
        actor=owner,
        timing=timing,
        spec=SelectionSpec(zones=zones, total=(1, 1)),
        build_face=lambda: host.selection_face(owner, zones, reveal_hand=True),
    )
    if host.suspended(picked):
        return picked
    return None if not picked else int(picked[0])


def _guohuo_pick_card(host: Any, frame: Any, owner: int, timing: Timing) -> Any:
    """提供者入口的段 1：扣置哪一张手牌 —— 自己的手牌，**牌面直选**。

    出牌阶段的同一问由 :data:`GUOHUO_FLOW` 的 `PickCards` 承担（预发动把这一问画进清单），
    故这里是**手写段机**那一侧的实现，两个入口各问各的、产物形状一致（实体牌 id）。

    返回 ``card_id`` / ``None``（池为空，零张）/ ``SUSPEND``（挂起）。池为空只有一种成因：
    手里没牌时提供者不产候选，故这里按"整条取消"处理。
    """
    return _pick_window_source_card(
        host,
        frame,
        owner,
        timing,
        ask_owner=_ASK_GUOHUO_CARD,
        key="guohuo:card",
        zones=(Zone.HAND,),
    )


def _guohuo_kouchu(host: Any, frame: Any, owner: int) -> Control:
    """段 3（两个入口共用）：扣置 = 手牌 → 处理区，``reason = LOSE``（**算失去牌**）。

    走 ``move_in_frame`` 而不是 ``move_card``：这次搬牌要内联派发「失去牌后」（连营 / 枭姬
    一类），钩子可能提问 ⇒ 可能挂起，故用帧内幂等标记 ``guohuo_kouchu`` 兜重入。

    ``actor`` 必须**显式给**：承载帧是外层窗口的帧（濒死帧没有 ``source`` 键，会被
    ``move_in_frame`` 的缺省读法撞成 ``KeyError``），而这次移动的操作者本来就是于吉自己。
    """
    if frame.data.get(_GUOHUO_KOUCHU):
        return None
    control = host.move_in_frame(
        frame,
        host.state.refs((int(frame.data[_GUOHUO_SOURCE]),)),
        to_zone=ZoneRef(Zone.PROCESSING),
        reason=MoveReason.LOSE,
        owner=owner,
        actor=owner,
    )
    if control == "stay":
        return "stay"
    frame.data[_GUOHUO_KOUCHU] = True
    return None


def _guohuo_targets_for(
    state: GameState, seat: int, card: CardRef
) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """``(候选池, 必须指定的目标数)``：目标数与池都读与真牌同一条规则。"""
    pool = check_targets(state, seat, card)
    rule = behavior_for(card).target_rule
    count = rule.target_count(len(pool))
    if count <= 0:
        return pool, 0
    return pool, count


def _guohuo_ask_seat(
    host: Any, frame: Any, owner: int, step: str, pool: tuple[int, ...]
) -> int | None:
    """问一次**座位**（目标步 / 附带指定步共用）：返回座位号，挂起 ⇒ ``None``。

    ``step`` 决定 ``skill_id`` 的后缀（``target`` / ``designation``）：``ask_option`` 的帧内
    答案缓存键是 ``(skill_id, actor)``，同一次发动里的两问**必须**用不同的后缀，否则前一个
    答案会被当这一问的答案（见票面的"新踩的坑"）。
    """
    picked = host.ask_option(
        frame,
        owner,
        Timing.PHASE_PLAY_IDLE,
        skill_id=f"{GUOHUO}:{step}",
        options=tuple(_seat_choice(seat) for seat in pool),
    )
    if host.suspended(picked):
        return None
    return _option_seat(picked)


def _guohuo_flow_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """预发动提交点：把流水线的两组答案烘进帧私有键，再从**段 3（扣置）**继续跑段机。

    用户 2026-11-02 的 Q3 裁定 = A：出牌阶段入口是"点蛊惑 → 选 1 张手牌 → 牌名弹窗 →
    **一次提交**"，故段 1–2 变成 :data:`GUOHUO_FLOW` 的两步（清单与校验器都从它渲染），
    提交点只做一件翻译：``answers["card"] / answers["name"]`` → 段机认的那两个键
    （``guohuo_source`` 实体牌 id / ``guohuo_name`` 牌型 id）。段 3–8 一字不动。

    重入：``effect`` 会在挂起后的续跑里**再进来一次**（`flow.run_flow` 的既有语义），故
    "写翻译"这一步按段游标守卫——第二次进来时 ``guohuo_stage`` 已经在（段机自己推进它），
    不再从答案重写，也不会把已经推进的阶段打回 ``kouchu``。
    """
    owner = int(frame.data["source"])  # SKILL 帧的载荷没有 skill_owner（A 族=发动者）
    if _GUOHUO_STAGE not in frame.data:
        table = _guohuo_declaration_table(host.state)
        declared = str(answers["name"])
        type_id = table.get(declared)
        if type_id is None:  # 校验器已拦过同一份闭集；走到这里就是声明写错了
            raise ValueError(f"【蛊惑】声明的牌名 {declared!r} 不在本牌堆的可声明表里")
        source = _guohuo_selected_card(answers)
        if source is None:  # 第一步是必答（lo=1），走到这里同样是声明写错了
            raise ValueError("【蛊惑】的预发动没有带出扣置的那张牌")
        frame.data[_GUOHUO_SOURCE] = source
        frame.data[_GUOHUO_NAME] = type_id
        frame.data[_GUOHUO_STAGE] = "kouchu"
    return _guohuo_settle(host, frame, owner)


GUOHUO_FLOW = SkillFlow(
    name="guohuo",
    steps=(
        # 步 1：扣置哪张手牌（**牌面直选**：自己的手牌，票 22 的 own-zone 形态）。
        PickCards(zones=(Zone.HAND,), lo=1, hi=1, key="card"),
        # 步 2：声明牌名。闭集 = 本牌堆真有的全部基本牌 + 普通锦囊（用户 Q1A：列全）；
        # "此刻用不了"的名字**不删**，进 ``disabled`` 置灰（校验器同样拒收）。
        PickOption(
            options=_guohuo_name_options,
            disabled=_guohuo_name_disabled,
            optional=False,
            key="name",
        ),
    ),
    effect=_guohuo_flow_effect,
    # **无次数限制**（用户 2026-11-01 裁定）⇒ 不落 ``_USED`` 阶段位（同【仁德】）。
    once_per_phase=False,
)
"""【蛊惑】出牌阶段入口的两步流水线：扣置哪张手牌 → 声明成什么牌 → 段机接管。

**只表达前两步**：后面的目标 / 附带指定 / 逐座位质疑 / 验明 / 结果都不是"发动前一次填完"
的答案（质疑是**逐座位循环**，`flow.py:SkillFlow` 明说本语言没有循环步骤），故由
:func:`_guohuo_settle` 的手写段机承担。"需要牌时"的提供者入口另有段机
（:func:`guohuo_provider`）：两者的**选牌问法各一套**（这里走流水线的 `PickCards`、提供者
走手写的 :func:`_guohuo_pick_card`），段 3 / 5–7（扣置 / 质疑 / 验明 / 结果）共用一份实现。
"""


def _guohuo_settle(host: Any, frame: Any, owner: int) -> Control:
    """段 3–8：扣置 → 目标 →（附带指定）→ 质疑 → 验明 → 结果 → 结算 / 作废。

    由 :func:`_guohuo_flow_effect` 在段 2 之后调用；剩余六段由帧私有 ``guohuo_stage``
    串起来（每一段都可能挂起：扣置搬牌会内联派发"失去牌后"，质疑是逐座位的询问，结果里
    扣体力会压子帧、摸牌会内联"获得牌后"，收尾的 `start_use` 会压整条使用链）。重入时按
    阶段键续跑，已完成的段不重做。

    段 3 与段 5–7 与**提供者入口**（:func:`guohuo_provider`）共用同一份实现；本入口多出来
    的只有"选目标 / 附带指定 / 出牌阶段的使用时机"。
    """
    state = host.state
    stage = frame.data.get(_GUOHUO_STAGE, "kouchu")

    # ---- 段 3：扣置进处理区（算失去牌；牌面仍随处理区的公开投影）----
    if stage == "kouchu":
        control = _guohuo_kouchu(host, frame, owner)
        if control is not None:
            return control
        frame.data[_GUOHUO_STAGE] = "targets"

    # ---- 段 4：选择目标（按声明的牌名现算；无目标 / 全体目标不询问）----------
    if stage in ("kouchu", "targets"):
        if _GUOHUO_TARGETS not in frame.data:
            card = _guohuo_virtual(state, frame)
            pool, count = _guohuo_targets_for(state, owner, card)
            if count <= 0:
                frame.data[_GUOHUO_TARGETS] = ()
            elif count >= len(pool):
                frame.data[_GUOHUO_TARGETS] = tuple(pool)
            elif count == 1:
                picked = _guohuo_ask_seat(host, frame, owner, "target", pool)
                if picked is None:
                    return "stay"
                frame.data[_GUOHUO_TARGETS] = (picked,)
            else:
                # 区间规则（如【铁索连环】1–2 个）：取**下界**张，顺序由座位序定格。
                frame.data[_GUOHUO_TARGETS] = tuple(pool[:count])
        frame.data[_GUOHUO_STAGE] = "designation"

    # ---- 段 4b：附带指定（【借刀杀人】的 Bn：谁挨持刀者那一刀）-------------------
    # 目标步（持刀者 A）之后再问一次：Bn 由**使用者**一并指定（W5-02a / W5-02b），随
    # ``start_use(..., designations=(Bn,))`` 烘进 USE 帧 —— 借刀的结算只认那一份，缺了
    # 就 fail-closed。要不要这一步、Bn 能是谁，两句都与出牌阶段清单
    # （`designation_actions_for`）同源：``needs_designation``（行为表上的
    # ``borrowed_sword_target``）+ ``targets_within_attack_range``（持刀者的攻击范围）。
    # 不需要附带指定的牌名记一份空元组就过（段游标要能分辨"这一步做完了"）。
    if stage in ("kouchu", "targets", "designation"):
        if _GUOHUO_DESIGNATIONS not in frame.data:
            card = _guohuo_virtual(state, frame)
            targets = tuple(frame.data[_GUOHUO_TARGETS])
            if not needs_designation(card):
                frame.data[_GUOHUO_DESIGNATIONS] = ()
            else:
                # 借刀的额定目标恰好一名持刀者（W5-02b 的 A）。
                pool = (
                    targets_within_attack_range(state, targets[0])
                    if len(targets) == 1
                    else ()
                )
                if not pool:
                    # 声明时"持刀者够得着谁"已由借刀的第 0 层滤子（``borrowed_sword_target``，
                    # 内含"攻击范围内至少有一个合法【杀】目标"）验过非空，故这里撞上空池只
                    # 可能是扣置之后状态翻转发出了缝 ⇒ fail-closed（同 ``ops.py`` 借刀缺附带
                    # 指定那条），不产出一条必崩的使用。
                    raise ValueError(
                        "【蛊惑】声明的【借刀杀人】没有可指定的 Bn（扣置后持刀者够不着任何人）"
                    )
                if len(pool) == 1:
                    # 只有一个候选 ⇒ **不问**（同"只剩一种可声明的牌名时不问"的口径）。
                    frame.data[_GUOHUO_DESIGNATIONS] = tuple(pool)
                else:
                    picked = _guohuo_ask_seat(host, frame, owner, "designation", pool)
                    if picked is None:
                        return "stay"
                    frame.data[_GUOHUO_DESIGNATIONS] = (picked,)
        frame.data[_GUOHUO_STAGE] = "doubt"

    # ---- 段 5–7：质疑轮询 → 翻开验明 → 按收集顺序执行结果（与提供者入口共用）----
    control, halted = _guohuo_doubt_round(host, frame, owner)
    if control is not None:
        return control
    if halted:  # 摸牌掏空牌堆 ⇒ 平局已定（既有 G10），不再往下结算
        return None
    frame.data[_GUOHUO_STAGE] = "settle"

    # ---- 段 8：无人质疑 /（真 且 ♥️）⇒ 依旧结算；否则从效果区作废进弃牌堆 ---------
    if frame.data.get(_GUOHUO_SETTLED):
        return None
    frame.data[_GUOHUO_SETTLED] = True
    if _guohuo_live(state, frame):
        host.start_use(
            _guohuo_virtual(state, frame),
            source=owner,
            targets=tuple(frame.data[_GUOHUO_TARGETS]),
            use_timing=Timing.PHASE_PLAY_IDLE,
            designations=tuple(frame.data[_GUOHUO_DESIGNATIONS]),
        )
        return "stay"
    host.move_in_frame(
        frame,
        state.refs((int(frame.data[_GUOHUO_SOURCE]),)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=owner,
    )
    return "stay"


def guohuo_provider(host: Any, frame: Any, actor: int, timing: Timing) -> Control:
    """提供者回调：需要一张牌时**扣置一张手牌当它**（蛊惑的第二个入口）。

    与出牌阶段入口是**同一套结算**（扣置 → 声明 → 质疑 → 验明 → 结果），段 1 / 3 与
    段 4–6 直接复用同一份实现；差别只有三处：

    1. **声明范围由窗口收窄**：只列能当窗口要的那张牌的牌名（牌名闸门现算），只有一种时
       不问（108 档的【闪】/ 普通【杀】/【桃】/【无懈可击】都恰好一种，故这一步通常不出现）；
    2. **没有目标步**：产物是响应牌（【闪】/【杀】/【桃】/【无懈可击】），目标要么为空、
       要么由外层窗口承载（求桃的濒死者、借刀的 Bn、无懈的那一层）；
    3. **产物交给窗口**：有效 ⇒ 把虚拟牌写进 ``PROVIDER_CARD_KEY`` 并写
       ``satisfied=True``，**不自己压使用 / 打出帧**——六扇窗口对它的消费各不相同（使用 /
       打出 / 求桃的回复结算 / 对 Bn 使用 / 无懈的"先声明、赢家才使用"）。作废 ⇒ 牌从
       处理区进弃牌堆、**从未使用 / 打出**，``satisfied=False`` ⇒ 外层窗口照常继续问真牌
       （这就是作废不需要"受理后回滚"的原因：轮询在受理之前）。

    重入纪律（``CODING_STANDARDS.md`` §3 的幂等）：每段一个帧内游标；收尾前先写
    ``satisfied``（本函数**不**压帧，故没有"子帧出栈后重入"的那一次，只有内联钩子挂起
    引发的重入——作废那条的弃置因此靠 ``move_in_frame`` 自己的重入守卫兜住）。

    受理 / 产物交接的两件公共件（票 16 §2.4）：``required`` 读
    :func:`~sgs.skills.lord_request.provider_required`，两个结果分支写
    ``provider_deliver`` / ``provider_give_up``——不再在这里手抄结果键。
    """
    # 惰性 import：`lord_request` 反向依赖 `catalog`（本模块由 catalog 末尾导入），
    # 模块级 import 会成环（见 `catalog.py` 末尾的 import 注释）。
    from .lord_request import provider_deliver, provider_give_up, provider_required

    required = provider_required(frame)
    state = host.state
    stage = frame.data.get(_GUOHUO_PROVIDER_STAGE, "card")

    def _give_up() -> None:
        """这次响应**没发生**：牌一张不动、不压任何帧（作废那条走段 7 的弃置）。

        直接写回引擎的结果键就够了——这条路上什么都没挂起，外层窗口马上拿到
        ``satisfied=False`` 并继续问真牌。
        """
        provider_give_up(frame)

    # ---- 段 1：扣置一张手牌（手牌 → 处理区；算失去牌）------------------------
    if stage == "card":
        picked = _guohuo_pick_card(host, frame, actor, timing)
        if host.suspended(picked):
            return "stay"
        if picked is None:
            _give_up()
            return None
        frame.data[_GUOHUO_SOURCE] = picked
        frame.data[_GUOHUO_PROVIDER_STAGE] = "name"

    # ---- 段 2：声明牌名（**只列能当窗口要的那张牌的牌名**）-------------------
    if stage in ("card", "name"):
        # 求桃窗口：濒死者**本人**被问时【酒】与【桃】同档（用户 2026-11-02 裁定）。
        # "濒死者是谁"由窗口帧给出（`near_death_ask` 的 `target`），不另推窗口形状。
        table = _guohuo_response_names(
            state,
            str(required),
            asker=actor,
            dying=(
                int(frame.data["target"])
                if frame.kind is FrameKind.NEAR_DEATH and "target" in frame.data
                else None
            ),
        )
        if not table:  # 本牌堆没有能当它的牌名 ⇒ 这次响应没发生（零副作用）
            _give_up()
            return None
        if len(table) == 1:
            # 只有一种可声明的牌名 ⇒ **不问**（同"该牌名无目标 ⇒ 目标步不出现"的口径）：
            # 108 档里【闪】/ 普通【杀】/【桃】/【无懈可击】各只有一种，故这一步通常不出现。
            type_id = next(iter(table.values()))
        else:
            choice = host.ask_option(
                frame,
                actor,
                timing,
                skill_id=f"{GUOHUO}:name",
                options=tuple(table),
            )
            if host.suspended(choice):
                return "stay"
            type_id = table[str(choice.choice)]
        frame.data[_GUOHUO_NAME] = type_id
        frame.data[_GUOHUO_PROVIDER_STAGE] = "kouchu"

    # ---- 段 3：扣置进处理区（算失去牌）--------------------------------------
    if stage in ("card", "name", "kouchu"):
        control = _guohuo_kouchu(host, frame, actor)
        if control is not None:
            return control
        frame.data[_GUOHUO_PROVIDER_STAGE] = "doubt"

    # ---- 段 4–6：质疑 / 验明 / 结果（与出牌阶段入口共用）----------------------
    control, halted = _guohuo_doubt_round(host, frame, actor)
    if control is not None:
        return control
    if halted:  # 摸牌掏空牌堆 ⇒ 平局已定（既有 G10）
        _give_up()
        return None

    # ---- 段 7：无人质疑 /（真 且 ♥️）⇒ 把产物交给窗口；否则作废（未使用 / 打出）--
    live = _guohuo_live(state, frame)
    if not live:
        # 作废：牌从处理区进弃牌堆、**从未使用 / 打出**，``satisfied=False`` ⇒ 外层窗口照常
        # 继续问真牌。搬牌可能内联派发「失去牌后」而挂起，重入时 ``move_in_frame`` 按
        # "这次移动已经搬完"认出同一次移动（不再搬第二遍）。
        provider_give_up(frame)
        control = host.move_in_frame(
            frame,
            state.refs((int(frame.data[_GUOHUO_SOURCE]),)),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=actor,
            actor=actor,
        )
        return control if control == "stay" else None
    provider_deliver(frame, _guohuo_virtual(state, frame))
    return None


# ---------------------------------------------------------------------------
# 张角移动版【黄天】（feng-zhangjiao 票 01 / 02）——**主公技 · 跨座位注入**
#
# 牌面（官方移动版张角页）："主公技，其他群势力角色的出牌阶段限一次，该角色可以交给你
# 一张【闪】或【闪电】。"
#
# 与 A 族其余九条的差别只有一处，且是**声明面的**：候选由 `CANDIDATES` 注入**别人的**
# 出牌阶段（`ctx.owner` = 张角、`ctx.subject` = 发动者），而不是持有者自己的。执行面沿用
# A 族的同一条路：`Engine.start_skill(source=发动者)` 压 SKILL 帧，`run_flow` 的 owner
# 缺省读 `frame.data["source"]` —— 于是"选自己的手牌"自然是发动者自己的手牌。
#
# **次数**按发动者计（每名群势力角色每出牌阶段一次），落成**张角实例键上的座位位段**
# （`_HUANGTIAN_MASK`）：见 `catalog._HUANGTIAN_SHIFT` 的说明——落在发动者名下会被
# `prune_skill_state` 在每次搬牌后抹掉。
# ---------------------------------------------------------------------------

HUANGTIAN = hero_skill_id("zhangjiao_mobile", "huangtian")
"""张角移动版【黄天】的全限定技能 id。"""

JIE_HUANGTIAN = hero_skill_id("jie_zhangjiao_mobile", "huangtian")
"""界张角移动版【黄天】的全限定技能 id（jie-feng-batch2 票 02）。

牌面与移动版**逐字相同**（「主公技，其他群势力角色的出牌阶段限一次，该角色可以交给你
一张【闪】或【闪电】。」）⇒ 共用同一个 :data:`HUANGTIAN_FLOW` 对象与 `_huangtian_offers`
（先例 = 界【天妒】共 `TIANDU_FLOW`），只有技能 id / 声明各一份。三个私有 helper 因此
多了带缺省值的 ``skill_id`` 参数——不参数化时 ``_huangtian_lord`` 会把牌交给**移动版那个
张角**（探针 `.scratch/jie-feng-batch2/probes/probe_huangtian_keys.py` 的 P5 实测）。
"""

_HUANGTIAN_CARD_TYPES: tuple[str, ...] = ("dodge", "lightning")
"""可以交出的牌名：「一张【闪】或【闪电】」（牌名 id 白名单）。"""

_HUANGTIAN_MOVED_KEY = "huangtian_moved"
"""帧私有：这次发动的手牌已经交给张角（续跑不重搬）。"""


def _huangtian_lord(state: GameState, skill_id: str = HUANGTIAN) -> int | None:
    """持有【黄天】的座位（武将牌上是张角；也可能是**获得**了这条主公技的非主公）。

    身份门控只作用于**武将牌载体**（wuming 票 06），故持有者不保证是主公；效果侧只认
    实例、不认身份（交出的牌进持有者手牌）。读**存活实例**而不是"名字叫张角的座位"：
    同一真名可以有两个版本、但武将牌上的主公技只有一个主公 ⇒ 至多一个武将牌实例；
    找不到（已阵亡 / 构造局面）时返回 ``None``，效果侧整条取消；多实例时取解析序第一条。
    """
    for instance in resolve_instances(state):
        if instance.skill_id == skill_id:
            return instance.owner
    return None


def _huangtian_given(
    state: GameState, lord: int, seat: int, skill_id: str = HUANGTIAN
) -> bool:
    """``seat`` 本出牌阶段是否已经把牌交给张角（座位位段，键在**张角**的实例上）。"""
    key = _skill_key(state, lord, skill_id)
    if key is None:
        return True  # 实例不在 ⇒ 记不了"已交过" ⇒ fail-closed，不产出候选
    return bool(state.skill_state.get(key, 0) & (1 << (_HUANGTIAN_SHIFT + seat)))


def _mark_huangtian_given(
    state: GameState, lord: int, seat: int, skill_id: str = HUANGTIAN
) -> None:
    """记下"本阶段 ``seat`` 已经交过牌"（位段随出牌阶段复位）。"""
    key = _skill_key(state, lord, skill_id)
    if key is not None and 0 <= seat < 8:
        state.skill_state[key] = state.skill_state.get(key, 0) | (
            1 << (_HUANGTIAN_SHIFT + seat)
        )


def _huangtian_hand_cards(state: GameState, seat: int) -> tuple[int, ...]:
    """``seat`` 手牌里能交出的那张（【闪】/【闪电】），按手牌序。"""
    return tuple(
        card_id
        for card_id in state.player(seat).hand
        if state.card(card_id).type in _HUANGTIAN_CARD_TYPES
    )


def _huangtian_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：**别座位的出牌阶段**里，让群势力角色交一张【闪】/【闪电】给张角。

    ``ctx.owner`` = 张角（实例持有者）、``ctx.subject`` = 正在出牌的那个座位。四个门：
    作用域必须是出牌阶段、发动者**不是**张角本人（"其他"）、势力为**群**（与张角同势力）、
    本阶段还没交过、手里真有一张可交的牌（没有候选就不产出——`edge-cases.md` 总纪律 1）。
    """
    lord = ctx.owner
    seat = ctx.subject
    if ctx.scope is not CandidateScope.PLAY:
        return current
    if seat == lord or not state.player(seat).alive:
        return current
    if not same_kingdom(state, lord, seat):
        return current
    if _huangtian_given(state, lord, seat, ctx.skill_id):
        return current
    if not _huangtian_hand_cards(state, seat):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _huangtian_effect(host: Any, frame: Frame, answers: FlowAnswers) -> Any:
    """提交点：把选中的那张牌交给张角（``PUT``、归属 = 张角），并记"本阶段交过"。

    张角在选牌之后阵亡（或实例消失）⇒ 整条取消、**零副作用**：牌留在发动者手里。
    搬牌可能内联派发"失去牌后"而挂起，故先落帧私有 ``huangtian_moved`` 再搬。
    """
    seat = frame.data["source"]
    skill_id = str(frame.data.get("skill_id") or HUANGTIAN)
    lord = _huangtian_lord(host.state, skill_id)
    if lord is None:
        return None
    if frame.data.get(_HUANGTIAN_MOVED_KEY):
        return None
    cards = tuple(int(card_id) for card_id in answers.get("card", ()))
    if not cards:
        return None
    frame.data[_HUANGTIAN_MOVED_KEY] = True
    _mark_huangtian_given(host.state, lord, seat, skill_id)
    control = host.move_in_frame(
        frame,
        host.state.refs(cards),
        to_zone=ZoneRef(Zone.HAND, lord),
        reason=MoveReason.PUT,
        owner=lord,
        actor=lord,
    )
    return control if control == "stay" else None


HUANGTIAN_FLOW = SkillFlow(
    name="huangtian",
    steps=(
        PickCards(
            zones=(Zone.HAND,),
            lo=1,
            hi=1,
            optional=False,
            key="card",
            card_types=_HUANGTIAN_CARD_TYPES,
        ),
    ),
    effect=_huangtian_effect,
)
"""【黄天】的一步流水线：选一张【闪】/【闪电】（自己的手牌）→ 交给张角。"""


# ---------------------------------------------------------------------------
# 孙策【制霸】（shanbao-sunce 票 01）——**主公技 · 跨座位注入 + 拼点**
#
# 牌面（用户素材 ``/mnt/d/SGS_HEROS/神话再临-山包/孙策/技能.txt`` 逐字）：
#
#     制霸
#     　主公技，其他吴势力角色的出牌阶段限一次，该角色可以与你拼点（若你已觉醒，你可以拒绝
#     　此拼点），若其没赢，你可以获得拼点的两张牌。
#
# 形状 = `shapes.md` §2 第 93 行「主公技·跨座位注入」（与张角移动版【黄天】同一条路：
# `CANDIDATES` 把候选注入**别座位**的出牌阶段，`ctx.owner` = 持有者、`ctx.subject` = 发动者）
# + 拼点（`Engine.rank_compare`）+ `RANK_COMPARE_RESULT_AFTER` 上的获牌钩子。
#
# 三条签过的口径（用户 2026-12-10）：
#
# 1. **次数按发动者记**（每名吴势力角色每个出牌阶段一次，不是孙策每阶段一次）⇒ 座位位段
#    落在**孙策的实例键**上（同【黄天】，理由 = `catalog._HUANGTIAN_SHIFT` 的说明）。
# 2. **拒拼一问在拼点之前**：只有孙策**已觉醒**才问（`awakening_skill_awakened` 读觉醒位）；
#    答「拒绝」⇒ 这次拼点不发生、效果结束——**次数已消耗**（技能发动过；账本 L1253
#    「消耗次数、什么都不发生是合法结局」）。
# 3. **获牌在弃牌之前**：钩子挂 `RANK_COMPARE_RESULT_AFTER`（`RANK_COMPARE_STEPS` 的
#    result 步在 discard 步**之前**），两张牌此刻还在**处理区**；钩子问孙策"是否获得"，
#    获得则从处理区直接搬进手牌，弃牌步逐张判"还在不在处理区"、被搬走的**自动跳过**
#    ⇒ 那两张**不进弃牌堆**（规则 12.2 L1328「拼点结束后…置入弃牌堆（技能另有约定的除外）」）。
#
# 「若其没赢」的「其」= **发起拼点的那名吴势力角色**：`rank_compare_results` 的 `won` 是
# "发起者赢了目标"，制霸只有一个目标（孙策）⇒ 「其没赢」= `not won`，**平点也算没赢**
# （账本 L1367 ⑤ / L1353：平点双方都没赢）。
# ---------------------------------------------------------------------------

SUNCE_ZHIBA = hero_skill_id("sunce", "zhiba")
"""孙策【制霸】的全限定技能 id。"""

ZHIBA_REQUIREMENT = (
    "主公技，其他吴势力角色的出牌阶段限一次，该角色可以与你拼点"
    "（若你已觉醒，你可以拒绝此拼点），若其没赢，你可以获得拼点的两张牌"
)
"""【制霸】的牌面逐字。"""

ZHIBA_REFUSE_OPTION = "zhiba:refuse"
ZHIBA_GAIN_OPTION = "zhiba:gain"
"""两问的选项 id（单选项 + ``Pass``：「提交」= 拒绝 / 获得，「放弃」= 不拒绝 / 不获得）。

ASCII id 而不是中文：单选项确认形态**读不到** `OPTION_LABELS`（`edge-cases.md` O4），
中文标题由 ``step_requirements`` 的 ``refuse`` / ``gain`` 两格给。
"""

JIE_SUNCE_ZHIBA = hero_skill_id("jie_sunce", "zhiba")
"""界孙策【制霸】的全限定技能 id（牌面与标版逐字相同）。"""

_ZHIBA_HUNZI: dict[str, str] = {
    # 制霸 → 同武将的【魂姿】id（「若你已觉醒」读的就是它的觉醒位）。
    SUNCE_ZHIBA: SUNCE_HUNZI,
    JIE_SUNCE_ZHIBA: JIE_SUNCE_HUNZI,
}
"""「若你已觉醒」读哪个觉醒位：按**制霸**的技能 id 查表（两版孙策各一条）。"""

_ZHIBA_SETTLED = "zhiba_settled"
"""帧私有：拒拼那一问已经有答案（重入不重问）。"""

_ZHIBA_GAIN_ASKED = "zhiba_gain_asked"
"""帧私有：获牌那一问已经有答案。"""

_ZHIBA_GAIN_TAKEN = "zhiba_gain_taken"
"""帧私有：孙策答了"要"（这一问的结论；重入据此决定搬不搬）。"""

_ZHIBA_GAIN_CARDS = "zhiba_gain_cards"
"""帧私有：本次要搬的两张牌（首跑定格——续跑时不能再从处理区重算）。"""

_ZHIBA_GAIN_MOVED = "zhiba_gain_moved"
"""帧私有：已经搬走的张数（逐张游标：搬牌可能因「失去牌后」钩子挂起）。"""


def _zhiba_lord(state: GameState, skill_id: str = SUNCE_ZHIBA) -> int | None:
    """持有【制霸】的座位（武将牌上是孙策；也可能是**获得**了这条主公技的非主公）。

    读**存活实例**而不是"名字叫孙策的座位"（同 ``_huangtian_lord``）：同一真名可以有两个
    版本，但武将牌上的主公技只有一个主公 ⇒ 至多一个武将牌实例；找不到（已阵亡 / 构造局面）
    时返回 ``None``，效果侧整条取消。
    """
    for instance in resolve_instances(state):
        if instance.skill_id == skill_id:
            return instance.owner
    return None


def _zhiba_given(state: GameState, lord: int, seat: int, skill_id: str) -> bool:
    """``seat`` 本出牌阶段是否已经对孙策用过制霸（座位位段，键在**孙策**的实例上）。"""
    key = _skill_key(state, lord, skill_id)
    if key is None:
        return True  # 实例不在 ⇒ 记不了"已用过" ⇒ fail-closed，不产出候选
    return bool(state.skill_state.get(key, 0) & (1 << (_ZHIBA_SHIFT + seat)))


def _mark_zhiba_given(state: GameState, lord: int, seat: int, skill_id: str) -> None:
    """记下"本阶段 ``seat`` 已经用过制霸"（位段随出牌阶段复位）。"""
    key = _skill_key(state, lord, skill_id)
    if key is not None and 0 <= seat < 8:
        state.skill_state[key] = state.skill_state.get(key, 0) | (
            1 << (_ZHIBA_SHIFT + seat)
        )


def _zhiba_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：**别座位的出牌阶段**里，让吴势力角色与孙策拼点。

    ``ctx.owner`` = 孙策（实例持有者）、``ctx.subject`` = 正在出牌的那个座位。五道门：
    作用域必须是出牌阶段、发动者**不是**孙策本人（"其他"）、势力为**吴**（与孙策同势力）、
    本阶段还没用过、**双方都有手牌**（拼点双方各出一张手牌，规则 12.1 / 12.7）——
    没有候选就不产出（`edge-cases.md` 总纪律 1）。
    """
    lord = ctx.owner
    seat = ctx.subject
    if ctx.scope is not CandidateScope.PLAY:
        return current
    if seat == lord or not state.player(seat).alive:
        return current
    if not same_kingdom(state, lord, seat):
        return current
    if _zhiba_given(state, lord, seat, ctx.skill_id):
        return current
    if not state.player(lord).hand or not state.player(seat).hand:
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _zhiba_refusal(host: Any, frame: Any, lord: int, skill_id: str) -> Any:
    """第 1 段：**孙策已觉醒**时问「是否拒绝此拼点」；返回 ``(control, refused)``。

    答「放弃」（= 不拒绝）与未觉醒都继续拼点；答「提交」（= 拒绝）⇒ 调用方整条收尾。
    这一问是**单选项 + Pass**（`optional=True`）：拒绝是"可以"，不拒绝是默认。
    """
    hunzi = _ZHIBA_HUNZI.get(skill_id)
    if hunzi is None or not awakening_skill_awakened(host.state, lord, hunzi):
        return None, False
    answer = host.ask_option(
        frame,
        lord,
        Timing.PHASE_PLAY_IDLE,
        skill_id=f"{skill_id}:refuse",
        options=(ZHIBA_REFUSE_OPTION,),
        optional=True,
    )
    if host.suspended(answer):
        return "stay", False
    if host.cancelled(answer):
        # 持有者窗口外已阵亡（dead-actor-in-flight 票 01）：整条取消、零副作用。
        return None, False
    return None, not isinstance(answer, Pass)


def _zhiba_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：拒拼（仅已觉醒）→ 拼点。获牌不在这里——它在 ``RANK_COMPARE_RESULT_AFTER``
    的钩子上（见 :func:`_zhiba_gain`：那一步在弃牌**之前**，牌还在处理区）。

    **重入纪律**：拒拼答案是帧内缓存（`ask_option` 按 ``(skill_id, actor)`` 缓存），
    "已问过"的位在答案回来之后才落；拼点由 ``pindian_result`` 是否已回写判"发起过"。
    """
    del answers
    seat = int(frame.data["source"])
    skill_id = str(
        frame.data.get("skill_id") or frame.data.get(RUNNING_SKILL_KEY) or SUNCE_ZHIBA
    )
    lord = _zhiba_lord(host.state, skill_id)
    if lord is None:
        return None
    if not frame.data.get(_ZHIBA_SETTLED):
        control, refused = _zhiba_refusal(host, frame, lord, skill_id)
        if control == "stay":
            return "stay"
        frame.data[_ZHIBA_SETTLED] = True
        _mark_zhiba_given(host.state, lord, seat, skill_id)
        if refused:
            return None  # 拒绝 ⇒ 这次拼点不发生（次数已消耗）
    if "pindian_result" not in frame.data:
        host.rank_compare(
            frame,
            initiator=seat,
            targets=(lord,),
            skill_id=skill_id,
            title="制霸",
        )
        return "stay"
    return None


ZHIBA_FLOW = SkillFlow(name="zhiba", steps=(), effect=_zhiba_effect)
"""【制霸】的零步流水线：拒拼一问 → 拼点（无步骤：拼点的选牌住在 `RANK_COMPARE` 帧里）。

零步是有意的（与【黄天】同档）：发动入口是"点技能按钮 + 直提态"，之后的两问都是手写询问。
"""


def _zhiba_gain_condition(host: Any, frame: Any) -> bool:
    """「若其没赢，你可以获得拼点的两张牌」的触发条件（``RANK_COMPARE_RESULT_AFTER``）。

    四条：这一次拼点是【制霸】发起的（``frame.data["skill_id"]``）∧ 被拼点者是持有者
    （``targets`` 含它）∧ 有结果（中止时为假）∧ **发起者没赢**（平点也算没赢）。
    """
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    if frame.data.get("skill_id") not in _ZHIBA_HUNZI:
        return False
    if int(owner) not in tuple(int(seat) for seat in frame.data.get("targets", ())):
        return False
    results = tuple(frame.data.get(PINDIAN_RESULTS_KEY) or ())
    return bool(results) and not any(bool(won) for _seat, won in results)


def _zhiba_gain(host: Any, frame: Any) -> Any:
    """钩子主体：问孙策「是否获得拼点的两张牌」；获得则从**处理区**逐张搬进手牌。

    牌面在钩子触发时仍在处理区（``RANK_COMPARE_RESULT_AFTER`` 在弃牌步之前），故这里
    **不改引擎的弃牌步**：弃牌步逐张判 ``card_id not in state.processing`` ⇒ 已搬走的跳过。

    重入：问题答案由 ``ask_option`` 的帧内缓存给出；"要 / 不要"的结论与待搬的两张牌都在
    **首跑定格**进帧私有（续跑时处理区可能已经少了一张，不能再重算）；搬牌逐张推进游标。
    """
    owner = int(frame.data[MATCH_OWNER_KEY])
    if not frame.data.get(_ZHIBA_GAIN_ASKED):
        skill_id = str(
            frame.data.get("skill_id") or frame.data.get(RUNNING_SKILL_KEY) or SUNCE_ZHIBA
        )
        answer = host.ask_option(
            frame,
            owner,
            Timing.RANK_COMPARE_RESULT_AFTER,
            skill_id=f"{skill_id}:gain",
            options=(ZHIBA_GAIN_OPTION,),
            optional=True,
        )
        if host.suspended(answer):
            return "stay"
        taken = not host.cancelled(answer) and not isinstance(answer, Pass)
        frame.data[_ZHIBA_GAIN_ASKED] = True
        frame.data[_ZHIBA_GAIN_TAKEN] = taken
        picked = frame.data.get(PINDIAN_CARDS_KEY) or {}
        frame.data[_ZHIBA_GAIN_CARDS] = tuple(
            int(card_id)
            for card_id in picked.values()
            if int(card_id) in host.state.processing
        )
    if not frame.data.get(_ZHIBA_GAIN_TAKEN):
        return None
    cards = tuple(int(card_id) for card_id in frame.data.get(_ZHIBA_GAIN_CARDS, ()))
    moved = int(frame.data.get(_ZHIBA_GAIN_MOVED, 0))
    while moved < len(cards):
        control = host.move_in_frame(
            frame,
            host.state.refs((cards[moved],)),
            to_zone=ZoneRef(Zone.HAND, owner),
            reason=MoveReason.PUT,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
        moved += 1
        frame.data[_ZHIBA_GAIN_MOVED] = moved
    return None


# ---------------------------------------------------------------------------
# 神周瑜移动版【业炎】（huo-shenzhouyu-mobile 票 01 / 框架票 05；用户 2026-11-02 逐字指定交互）
#
# 牌面（用户改判后的文本，与 OL 现行一致）：
#
#     业炎
#     　限定技，出牌阶段，你可以选择至多三名角色，对这些角色造成共计至多3点火焰伤害
#     　（若你将对一名角色分配大于等于2点火焰伤害，你须先弃置四张花色各不相同的手牌并失去3点体力）。
#
# 交互（**用户 2026-11-02 指定的两步**，票 05 的计数式分配询问是它的载体）：
# 1. 分配弹窗：列出全部存活座位，每座一个 0–3 计数、合计 ≤ 3、可重置、随时提交、超时自动提交；
# 2. 任一计数 ≥ 2 ⇒ 必须选四花色手牌各一张（涉猎形态）⇒ **分支 1**；全部 ≤ 1 ⇒ **分支 2**。
#    分支 1 = 弃四张 → 失去 3 点体力 → 按**从你开始的行动顺序**造成伤害（三段按序入事件列表，
#    你因此阵亡也照常结算，伤害来源改为无来源）；分支 2 = 直接按同一顺序造成伤害。
#
# 计数全 0 也是一次发动（限定技照常消耗）：用户在票面里明确"最少可以为0，随时可以提交"。
# 代价付不起（手牌凑不出四花色）时**单座计数上限压到 1**（01 票 R4）：界面上"要付却付不起"
# 的死路从候选生成期就不存在。
# ---------------------------------------------------------------------------

YEYAN = hero_skill_id("shen_zhouyu_mobile", "yeyan")
"""神周瑜移动版【业炎】的全限定技能 id。"""

YEYAN_TOTAL = 3
"""「共计至多3点」：分配合计上限。"""

YEYAN_COST_HP = 3
"""代价里的「失去3点体力」。"""

YEYAN_COST_CARDS = 4
"""代价里的「四张花色各不相同的手牌」。"""

_YEYAN_ALLOCATION = "yeyan_allocation"
"""帧私有：分配结果（``((座位, 点数), ...)``，省略 0；提问一次、重入复用）。"""

_YEYAN_PAID = "yeyan_paid"
"""帧私有：代价已付（弃四张 + 压过失去体力帧；重入不重复付）。"""

_YEYAN_DONE = "yeyan_done"
"""帧私有：伤害已经结算过的座位（逐座压帧，重入既不重做也不漏做）。"""

_YEYAN_ORDER = "yeyan_order"
"""帧私有：伤害结算名单（首次进入时按"从你开始的行动顺序"定格）。"""

_ASK_YEYAN_COST = "hero.shen_zhouyu_mobile.yeyan.cost"


def _yeyan_cost_payable(state: GameState, owner: int) -> bool:
    """代价付得起吗：手牌里凑得出**四种花色各一张**。"""
    suits = {
        card.suit
        for card in (state.card(card_id) for card_id in state.player(owner).hand)
        if card.suit is not None
    }
    return len(suits) >= YEYAN_COST_CARDS


def _yeyan_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：自己的出牌阶段（限定技的"整局已用"门由 ``_limited_offers`` 包在外面）。

    "至多3点"允许全 0 提交 ⇒ 只要在出牌阶段就有合法分配，不另设"有没有收益"的收窄。
    """
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _yeyan_cost_face(host: Any, owner: int) -> Any:
    """代价选牌面：**自己的手牌**（四花色各一张；同花色置灰由 ``max_per_suit`` 收窄）。"""
    slots, card_ids = host.selection_face(owner, (Zone.HAND,), reveal_hand=True)
    return slots, card_ids


def _yeyan_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：分配弹窗 → （代价）→ 按行动顺序逐座压火焰伤害帧。"""
    del answers
    state = host.state
    owner = int(frame.data["source"])
    timing = Timing.PHASE_PLAY_IDLE
    allocation = frame.data.get(_YEYAN_ALLOCATION)
    if allocation is None:
        answer = host.ask_distribution(
            frame,
            owner,
            timing,
            skill_id=f"{YEYAN}:distribute",
            seats=alive_seats(state),
            max_total=YEYAN_TOTAL,
            # 付不起代价 ⇒ 单座上限压到 1（01 票 R4）：任何计数 ≥2 都要付代价，界面不该给出
            # 一条点了必然付不起的路。
            per_seat_max=YEYAN_TOTAL if _yeyan_cost_payable(state, owner) else 1,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 使用者已阵亡（窗口外）⇒ 取消不是"全 0 分配"：不派生代价 / 伤害（01 的哨兵）。
            return None
        allocation = tuple((int(seat), int(count)) for seat, count in answer.counts)
        frame.data[_YEYAN_ALLOCATION] = allocation
    heavy = any(count >= 2 for _, count in allocation)
    if heavy and not frame.data.get(_YEYAN_PAID):
        picked = host.ask_selection(
            frame,
            owner=_ASK_YEYAN_COST,
            key="yeyan:cost",
            actor=owner,
            timing=timing,
            spec=SelectionSpec(
                zones=(Zone.HAND,), total=(YEYAN_COST_CARDS, YEYAN_COST_CARDS), max_per_suit=1
            ),
            build_face=lambda: _yeyan_cost_face(host, owner),
        )
        if host.suspended(picked):
            return "stay"
        if host.cancelled(picked):
            # 询问在代价阶段被取消（使用者已阵亡）⇒ 收口，不搬牌、不失去体力。
            return None
        if len(picked) != YEYAN_COST_CARDS:
            # 防御分支：入口已按"四花色齐"收窄（单座上限 2/3 只在付得起时出现）⇒ 走不到。
            return None
        if (
            _move_to_discard(
                host, frame, tuple(int(card) for card in picked), owner=owner, key="yeyan:cost"
            )
            == "stay"
        ):
            return "stay"
        frame.data[_YEYAN_PAID] = True
        # 失去体力 ≠ 受到伤害：一条 LIFE_DECREASE(3) 帧（濒死按一次结算；逐点派发住引擎）。
        host.push_frame(
            FrameKind.LIFE_DECREASE,
            {"target": owner, "source": None, "amount": YEYAN_COST_HP},
            timing=Timing.LIFE_DECREASE_BEFORE,
        )
        return "stay"
    order = frame.data.get(_YEYAN_ORDER)
    amounts = dict(allocation)
    if order is None:
        order = tuple(
            seat
            for seat in seats_from(state, owner, len(state.players))
            if amounts.get(seat, 0) > 0
        )
        frame.data[_YEYAN_ORDER] = order
    done = tuple(frame.data.get(_YEYAN_DONE, ()))
    for seat in order:
        if seat in done:
            continue
        frame.data[_YEYAN_DONE] = (*done, seat)
        if not state.player(seat).alive:
            continue
        # 分支 1 的三段按顺序入事件列表：你已经阵亡时伤害照常结算，只是没有伤害来源。
        _push_damage(
            host,
            frame,
            source=owner if state.player(owner).alive else None,
            target=seat,
            amount=int(amounts[seat]),
            nature=DamageNature.FIRE,
        )
        return "stay"
    return None


YEYAN_FLOW = SkillFlow(name="yeyan", steps=(), effect=_yeyan_effect)
"""【业炎】的零步流水线：发动即进提交点（分配弹窗 + 代价判定的两分支）。"""

_YEYAN = ActiveSkill(
    "shen_zhouyu_mobile",
    "yeyan",
    _yeyan_offers,
    flow=YEYAN_FLOW,
    skill_type=SkillType.LIMITED,
    requirement=(
        "限定技，出牌阶段，你可以选择至多三名角色，对这些角色造成共计至多3点火焰伤害"
        "（若你将对一名角色分配大于等于2点火焰伤害，你须先弃置四张花色各不相同的手牌并失去3点体力）"
    ),
    step_requirements={
        "distribute": "为角色分配火焰伤害（合计至多3点；点一次计数 +1，可重置，随时提交）",
        "card": "弃置四张花色各不相同的手牌（四种花色各一张）",
    },
)

# ---------------------------------------------------------------------------
# 火包·移动版·太史慈【天义】（huo-taishici-xunyu 票 01）
#
#     出牌阶段限一次，你可以与一名角色拼点，然后你本阶段根据拼点结果获得对应效果：
#     若你赢，则你使用【杀】的次数上限+1、使用【杀】无距离限制、使用【杀】的目标数上限+1，
#     否则你不能使用【杀】。
#
# 形状 = A 族主动技 + ``PickSeats`` 单步 + ``effect`` 里发起拼点（``Engine.rank_compare``）、
# 拿到结果后写**座位三态**（``tianyi_won`` / ``tianyi_lost``，见 ``Player`` 的两个字段）。
# 三条效果都是**连续型修饰器**（读座位状态，不落牌 / 不落标记）：
#
# - ``COUNT_LIMIT``：赢 ⇒ ``current + 1``；没赢 ⇒ **0**（只挡**使用**，不挡**打出**——
#   牌面写的是"不能使用【杀】"，账本 774④ 把使用与打出分列）；
# - ``TARGET_RANGE_EXEMPT``：赢 ⇒ 本阶段使用【杀】**无距离限制** = ② 的豁免座位集
#   （**不是**把 ``DISTANCE`` 改 0，账本 827 行；也不是 ``TARGET_POOL`` 并集——那会在
#   ④⑤ 之后加成员，票 03 的缺陷类）；
# - ``TARGET_COUNT``：赢 ⇒ ``current + 1``（与方天画戟 +2 同一条加式链）。
#
# 作用域 = **本阶段**（移动版牌面）；清理点与界【诈降】同一处（``_phase_play_end``）。
# ---------------------------------------------------------------------------

TIANYI = hero_skill_id("taishici", "tianyi")
"""太史慈【天义】的全限定技能 id。"""

TIANYI_TITLE = "天义"
"""拼点弹窗的标题（发动拼点的技能名）。"""

_TIANYI_DONE_KEY = "tianyi_done"
"""帧私有：这一次发动已经按拼点结果落位（续跑不重复置位）。"""


def _tianyi_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """拼点目标池：**其他 + 存活 + 有手牌**（规则第十二章 12.1 L1315 / 12.2 L1322 / 12.7 L1370）。

    发起者自己没手牌时整条不可发动（12.1 L1317 的前置条件），由 :func:`_tianyi_offers`
    与这里各挡一次。
    """
    del frame, chosen
    if not state.player(owner).hand:
        return ()
    return tuple(
        player.seat
        for player in state.players
        if player.alive and player.seat != owner and player.hand
    )


def _tianyi_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：出牌阶段限一次 + 自己与至少一名其他角色都有手牌。"""
    if not _can_offer(state, ctx):
        return current
    if not _tianyi_targets(state, None, ctx.subject, ()):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _tianyi_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：发起拼点 → 按结果写座位三态（"本阶段"效果由修饰器读）。"""
    owner = int(frame.data["source"])
    if frame.data.get(_TIANYI_DONE_KEY):
        return None
    if "pindian_result" not in frame.data:
        targets = tuple(int(seat) for seat in answers.get("seat", ()))
        if not targets:
            return None
        host.rank_compare(
            frame,
            initiator=owner,
            targets=targets,
            skill_id=TIANYI,
            title=TIANYI_TITLE,
        )
        return "stay"
    won = bool((frame.data.get("pindian_won") or (False,))[0])
    host.set_tianyi_state(owner, won)
    frame.data[_TIANYI_DONE_KEY] = True
    return None


TIANYI_FLOW = SkillFlow(
    name="tianyi",
    steps=(PickSeats(lo=1, hi=1, pool=_tianyi_targets, key="seat"),),
    effect=_tianyi_effect,
)
"""【天义】的一步流水线：选一名有手牌的其他角色 → 拼点 → 按结果落位。"""


def _tianyi_won(state: GameState, owner: int) -> bool:
    return bool(state.player(owner).tianyi_won)


def _tianyi_lost(state: GameState, owner: int) -> bool:
    return bool(state.player(owner).tianyi_lost)


def _tianyi_count_limit(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """``COUNT_LIMIT``：赢 ⇒ +1；没赢 ⇒ 0（只挡使用，见模块头）。"""
    if ctx.owner != ctx.subject or ctx.card is None or not is_slash(behavior_for(ctx.card)):
        return current
    if _tianyi_lost(state, ctx.owner):
        return 0
    if not _tianyi_won(state, ctx.owner):
        return current
    if current is None:
        return None
    return int(current) + 1


def _tianyi_no_distance(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """``TARGET_RANGE_EXEMPT``：赢 ⇒ 本阶段使用【杀】**无距离限制**（② 的豁免座位集）。

    逐座位豁免而不是改 ``DISTANCE``（账本 827 行），也不是在 ``TARGET_POOL`` 里并集：
    本挂点在 ③④⑤ **之前**求值，被它放行的座位马上还要过延时封印 / 附加谓词 /
    ``TARGET_POOL`` 链，故"放宽距离"不会连带放宽目标合法性（票 03）。
    """
    if ctx.owner != ctx.subject or ctx.card is None or not is_slash(behavior_for(ctx.card)):
        return current
    if not _tianyi_won(state, ctx.owner):
        return current
    others = tuple(
        player.seat for player in state.players if player.alive and player.seat != ctx.subject
    )
    return tuple(dict.fromkeys((*current, *others)))


def _tianyi_target_count(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """``TARGET_COUNT``：赢 ⇒ 使用【杀】的目标数上限 +1（加式，与方天 +2 同链）。"""
    if ctx.owner != ctx.subject or ctx.card is None or not is_slash(behavior_for(ctx.card)):
        return current
    if not _tianyi_won(state, ctx.owner):
        return current
    return int(current) + 1


TIANYI_MODIFIERS: tuple[Modifier, ...] = (
    Modifier(ModifierPoint.COUNT_LIMIT, _tianyi_count_limit),
    Modifier(ModifierPoint.TARGET_RANGE_EXEMPT, _tianyi_no_distance),
    Modifier(ModifierPoint.TARGET_COUNT, _tianyi_target_count),
)
"""【天义】的三条连续型修饰器（读座位三态，不落标记）。"""


# ---------------------------------------------------------------------------
# 火包·移动版·荀彧【驱虎】（huo-taishici-xunyu 票 02）
#
#     出牌阶段限一次，你可以与一名体力值大于你的角色拼点，若你赢，则该角色对其攻击范围内
#     你选择的一名角色造成1点伤害，否则其对你造成1点伤害。
#
# 用户 2026-11-04 裁定：赢段的承受者是**另一名角色**（相对拼点目标"其"）——**不能是 A
# 本身**、**可以是荀彧**；按移动版措辞实现（OL 页写"你选择的一名角色"，差异登记在账本）。
#
# 形状 = A 族主动技 + ``PickSeats`` 单步 + ``effect`` 里的拼点与**条件分支**（赢 → 手写
# 座位询问选承受者；没赢 → 直接对荀彧造成伤害）。伤害来源 = 拼点目标 A、无渠道牌、无属性。
# ---------------------------------------------------------------------------

QUHU = hero_skill_id("xunyu", "quhu")
"""荀彧【驱虎】的全限定技能 id。"""

QUHU_TITLE = "驱虎"
"""拼点弹窗的标题（发动拼点的技能名）。"""

_QUHU_DONE_KEY = "quhu_done"
_QUHU_STAGE_KEY = "quhu_stage"
_QUHU_TARGET_KEY = "quhu_target"
_QUHU_RECEIVER_KEY = "quhu_receiver"
_QUHU_RECEIVER_ASK = "hero.xunyu.quhu:receiver"


def _quhu_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """拼点目标：**体力值大于你**的其他存活、有手牌的角色（「一名角色」含自己，但
    "体力值大于你"自体不成立，故实际不含自己）。"""
    del frame, chosen
    owner_player = state.player(owner)
    if not owner_player.hand:
        # 拼点必须各出一张**手牌**（规则 12.1 L1317）：自己没牌 ⇒ 整条不可发动。
        return ()
    hp = owner_player.hp
    return tuple(
        player.seat
        for player in state.players
        if player.alive and player.seat != owner and player.hand and player.hp > hp
    )


def _quhu_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    if not _can_offer(state, ctx):
        return current
    if not _quhu_targets(state, None, ctx.subject, ()):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _quhu_burn(
    host: Any, frame: Any, *, source: int, target: int
) -> None:
    """拼点目标 A 对 ``target`` 造成 1 点伤害（无渠道牌、无属性；来源 = A）。"""
    host.push_frame(
        FrameKind.DAMAGE,
        {
            "source": source,
            "targets": (target,),
            "card": None,
            "channel": None,
            "use_timing": frame.data.get("use_timing"),
            "target": target,
            "nature": None,
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )


def _quhu_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：拼点 → 赢则选承受者造成伤害；没赢则 A 对荀彧造成 1 点伤害。"""
    owner = int(frame.data["source"])
    if frame.data.get(_QUHU_DONE_KEY):
        return None
    targets = tuple(int(seat) for seat in answers.get("seat", ()))
    if not targets:
        return None
    stage = frame.data.get(_QUHU_STAGE_KEY, "pindian")
    if stage == "pindian":
        if "pindian_result" not in frame.data:
            host.rank_compare(
                frame,
                initiator=owner,
                targets=targets,
                skill_id=QUHU,
                title=QUHU_TITLE,
            )
            return "stay"
        frame.data[_QUHU_TARGET_KEY] = targets[0]
        won = bool((frame.data.get("pindian_won") or (False,))[0])
        frame.data[_QUHU_STAGE_KEY] = "win" if won else "lose"
        stage = frame.data[_QUHU_STAGE_KEY]
    target = int(frame.data[_QUHU_TARGET_KEY])
    if stage == "lose":
        frame.data[_QUHU_DONE_KEY] = True
        _quhu_burn(host, frame, source=target, target=owner)
        return "stay"
    receiver = frame.data.get(_QUHU_RECEIVER_KEY)
    if receiver is None:
        pool = targets_within_attack_range(host.state, target)
        if not pool:
            # 赢但攻击范围内没有任何其他角色 ⇒ 效果落空（拼点牌照样失去）。
            frame.data[_QUHU_DONE_KEY] = True
            return None
        choice = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            skill_id=_QUHU_RECEIVER_ASK,
            options=tuple(f"seat:{seat}" for seat in pool),
        )
        if host.suspended(choice):
            return "stay"
        receiver = int(str(choice.choice).split(":", 1)[1])
        frame.data[_QUHU_RECEIVER_KEY] = receiver
    frame.data[_QUHU_DONE_KEY] = True
    _quhu_burn(host, frame, source=target, target=int(receiver))
    return "stay"


QUHU_FLOW = SkillFlow(
    name="quhu",
    steps=(PickSeats(lo=1, hi=1, pool=_quhu_targets, key="seat"),),
    effect=_quhu_effect,
)
"""【驱虎】的一步流水线：选拼点目标 → 拼点 → 按结果分支（赢选承受者 / 没赢挨打）。"""


# ---------------------------------------------------------------------------
# 始计篇-严包·朱儁【佯解】（zhujun 票 01）
#
#     佯解　出牌阶段限一次，你可以与一名其它角色拼点，若你没赢，你可以令另一名其他角色
#           视为对与你拼点的角色使用一张火【杀】。
#
# 读法（票 01 §1）：拼点牌 = 双方各一张**手牌**（规则 §十二 12.1，失去而非弃置）；「没赢」
# = 输**或平点**（`pindian_won` 只有两态，平点双方都没赢）；「另一名其他角色」排除**你与
# 拼点对象**两个人。形状与【驱虎】**一字同形**（A 族主动技 + 单步座位 + effect 里的拼点与
# 条件面），差别只在"没赢"那一段的产物：
#
# - 没赢 ⇒ 先问一句「可以」（`optional=True` + `Pass` = 不给了），**B 池空时连这一步都不问**
#   （账本【诛害】「够不着 ⇒ 连是否发动都不问」）；
# - B 池的判据 = `A in check_targets(state, B, 火【杀】虚拟牌)`：距离 / 攻击范围 / 空城一类
#   「不能成为目标」全部照真牌链走（账本【诛害】/【驱虎】口径）；
# - 产物是**纯虚拟**火【杀】，**使用者是 B**（不是朱儁）、目标 A，按"被迫使用"口径
#   `counts=True`（不查次数上限、照常记账——账本 L1344 / 乱武 / 借刀）。
# ---------------------------------------------------------------------------

YANJIE = hero_skill_id("zhujun", "yanjie")
"""朱儁【佯解】的全限定技能 id。"""

YANJIE_TITLE = "佯解"
"""拼点弹窗的标题（发动拼点的技能名）。"""

YANJIE_SLASH = "yanjie:slash"
"""「可以令另一名其他角色视为使用火【杀】」那一步的选项 id（中文在 ``options.js``）。"""

_YANJIE_DONE_KEY = "yanjie_done"
_YANJIE_STAGE_KEY = "yanjie_stage"
_YANJIE_TARGET_KEY = "yanjie_target"
_YANJIE_USER_KEY = "yanjie_user"
_YANJIE_SLASH_KEY = "yanjie_slash"
_YANJIE_SLASH_ASK = f"{YANJIE}:slash"
_YANJIE_USER_ASK = f"{YANJIE}:user"


def _yanjie_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """拼点目标：**其他 + 存活 + 有手牌**（发起者自己也得有手牌，否则整条不可发动）。"""
    del frame, chosen
    owner_player = state.player(owner)
    if not owner_player.hand:
        # 拼点必须各出一张**手牌**（规则 12.1 L1317）：自己没牌 ⇒ 整条不可发动。
        return ()
    return tuple(
        player.seat
        for player in state.players
        if player.alive and player.seat != owner and player.hand
    )


def _yanjie_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    if not _can_offer(state, ctx):
        return current
    if not _yanjie_targets(state, None, ctx.subject, ()):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _yanjie_slash_users(state: GameState, owner: int, target: int) -> tuple[int, ...]:
    """能"视为对 ``target`` 使用一张火【杀】"的座位：存活、**不等于朱儁**、**不等于 A**、
    且这张（纯虚拟）火【杀】从它出发**合法指定 A**。

    纯虚拟牌是纯函数（同牌名同 id），故可以在池回调里反复调；距离 / 攻击范围 / 【空城】
    一类"不能成为目标"全部照 ``check_targets`` 的真牌链走。
    """
    card = pure_virtual_card(state, "fire_slash")
    return tuple(
        player.seat
        for player in state.players
        if player.alive
        and int(player.seat) != int(owner)
        and int(player.seat) != int(target)
        and int(target) in check_targets(state, int(player.seat), card)
    )


def _yanjie_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：拼点 → **没赢**才问「可以」→ 选 B → B 视为对 A 使用火【杀】。

    帧私有游标三段（``pindian`` → ``slash`` → ``user``）：拼点帧会挂起（双方各选一张），
    ``pindian_result`` 未回写时只发起一次拼点、续跑读结果、不重发（G7）。
    """
    owner = int(frame.data["source"])
    if frame.data.get(_YANJIE_DONE_KEY):
        return None
    targets = tuple(int(seat) for seat in answers.get("seat", ()))
    if not targets:
        return None
    target = targets[0]
    frame.data[_YANJIE_TARGET_KEY] = target
    if _YANJIE_STAGE_KEY not in frame.data:
        if "pindian_result" not in frame.data:
            host.rank_compare(
                frame,
                initiator=owner,
                targets=(target,),
                skill_id=YANJIE,
                title=YANJIE_TITLE,
            )
            return "stay"
        won = bool((frame.data.get("pindian_won") or (False,))[0])
        frame.data[_YANJIE_STAGE_KEY] = "won" if won else "slash"
    stage = frame.data[_YANJIE_STAGE_KEY]
    if stage == "won":
        # 你赢了 ⇒ 整条到此结束（拼点牌照样失去，没有别的效果）。
        frame.data[_YANJIE_DONE_KEY] = True
        return None
    pool = _yanjie_slash_users(host.state, owner, target)
    if not pool:
        # 没赢、但没有任何角色能合法对 A 使用火【杀】 ⇒ **这一步不问**（账本【诛害】口径）。
        frame.data[_YANJIE_DONE_KEY] = True
        return None
    if stage == "slash":
        take = frame.data.get(_YANJIE_SLASH_KEY)
        if take is None:
            answer = host.ask_option(
                frame,
                owner,
                Timing.PHASE_PLAY_IDLE,
                skill_id=_YANJIE_SLASH_ASK,
                options=(YANJIE_SLASH,),
                optional=True,
            )
            if host.suspended(answer):
                return "stay"
            take = not isinstance(answer, Pass)
            frame.data[_YANJIE_SLASH_KEY] = take
        if not take:
            frame.data[_YANJIE_DONE_KEY] = True
            return None
        frame.data[_YANJIE_STAGE_KEY] = "user"
        stage = "user"
    user = frame.data.get(_YANJIE_USER_KEY)
    if user is None:
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            skill_id=_YANJIE_USER_ASK,
            options=tuple(f"seat:{seat}" for seat in pool),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        user = int(str(answer.choice).split(":", 1)[1])
        frame.data[_YANJIE_USER_KEY] = user
    frame.data[_YANJIE_DONE_KEY] = True
    if not host.state.player(int(user)).alive or not host.state.player(target).alive:
        # 在飞期间死了任何一个（G9/G11）：不再压使用帧，技能到此结束。
        return None
    # 「视为对与你拼点的角色使用一张火【杀】」：**被迫使用**口径（不查次数上限、照常记账），
    # 使用者是 B，无渠道实体牌（纯虚拟产物）。
    host.start_use(
        pure_virtual_card(host.state, "fire_slash"),
        source=int(user),
        targets=(target,),
        use_timing=Timing.PHASE_PLAY_IDLE,
        counts=True,
    )
    return None


YANJIE_FLOW = SkillFlow(
    name="yanjie",
    steps=(PickSeats(lo=1, hi=1, pool=_yanjie_targets, key="seat"),),
    effect=_yanjie_effect,
)
"""【佯解】的一步流水线：选拼点对象 → 拼点 → 没赢时的两问（可放弃 + 选 B）。"""


# ---------------------------------------------------------------------------
# 陈宫【明策】（yijiang-2011-chengong-masu 票 01；用户 2026-12-04 一次签 Q1–Q10）
#
#     明策　出牌阶段限一次，你可以交给一名其他角色一张装备牌或【杀】，并选择其攻击范围内的
#           另一名角色（若无则不选择），令其选择一项：1.视为对你选择的角色使用一张普通【杀】；
#           2.摸一张牌。
#
# 三处读法（票面 §0）：
#
# - **交给的牌** = 自己的手牌区 ∪ 装备区里的「装备牌或【杀】」（默认读法（一）②③）；
#   「装备牌 **或** 【杀】」是**析取**，而 ``PickCards.card_types`` 只能表达 AND ⇒ 用
#   ``exclude_cards`` 的可调用黑名单表达（"既不是装备、也不是【杀】"的全补集），四个读取方
#   （清单 / 校验 / 预览 / 执行）读同一份——先例 = 界【结姻】的 ``_jie_jieyin_excluded``。
# - **第二目标** = 接收者的**合法【杀】目标**（``check_targets``：攻击范围 + 空城类 + 封印），
#   排除接收者本人、**可含陈宫**（账本 L1349 驱虎 / L1380 锋·关羽的同一读法）；池空 ⇒
#   这一段不问（「若无则不选择」）。它**不进预发动清单**：``PickSeats.pool`` 的签名不带前序
#   答案（``SeatPool(state, frame, owner, chosen)``），所以这一步住 ``effect``、确认后逐步问
#   （与 W4-1「换应答者的第二段（反间、借刀）不进预发动」同一条纪律；改 `SeatPool` = E2）。
# - **接收者二选一** = ``ask_option(optional=False)``（必答）；没有第二目标时选项 1 进不了
#   闭集 ⇒ 这一问**不问**、直接摸一张（界【裸衣】"没有可选项就不发第二次询问"先例）。
#   选项 1 的【杀】是**纯虚拟牌**（无花色 / 点数 / 属性 ⇒ 普通【杀】），**使用者 = 接收者**，
#   ``counts=True``（视为使用计入次数；目标已定，不再过 ``check_targets``）。
# ---------------------------------------------------------------------------

CHENGONG = "chengong"
"""陈宫的武将 id（一将成名-2011·OL 表）。"""

MINGCE = hero_skill_id(CHENGONG, "mingce")
"""陈宫【明策】的全限定技能 id。"""

MINGCE_SLASH = "mingce:slash"
"""【明策】接收者二选一的选项①（视为使用一张普通【杀】）。"""

MINGCE_DRAW = "mingce:draw"
"""【明策】接收者二选一的选项②（摸一张牌）。"""

_MINGCE_TARGET_ASK = "mingce:target"
"""手写询问位置：选第二目标的那次 ``ask_option``（``seat:N`` 选项）。"""

_MINGCE_CHOICE_ASK = "mingce:choice"
"""手写询问位置：接收者二选一的那次 ``ask_option``。"""

_MINGCE_REQUIREMENT = (
    "出牌阶段限一次，你可以交给一名其他角色一张装备牌或【杀】，并选择其攻击范围内的"
    "另一名角色（若无则不选择），令其选择一项：1.视为对你选择的角色使用一张普通【杀】；"
    "2.摸一张牌。"
)
"""【明策】的牌面逐字（``requirement`` 槽位）。"""

_MINGCE_STEP_REQUIREMENTS: Mapping[str, str] = MappingProxyType(
    {
        "card": "交给一名其他角色一张装备牌或【杀】",
        "receiver": "选择接收你交给的牌的一名其他角色",
        "target": "选择其攻击范围内的另一名角色（可含你自己；若无则不选择）",
        "choice": "选择一项：1.视为对其使用一张普通【杀】；2.摸一张牌",
    }
)
"""【明策】逐步文案（``step_requirements``；键 = 步骤名 / 手写询问 ``skill_id`` 冒号后那段）。"""

_MINGCE_GIVEN = "mingce_given"
"""帧私有：这张牌已经交出去了（续跑不重搬）。"""

_MINGCE_TARGET_ASKED = "mingce_target_asked"
"""帧私有：第二目标那一步已经问过（池空也是"问过"——答案就是没有）。"""

_MINGCE_TARGET = "mingce_target"
"""帧私有：选出的第二目标座位（``None`` = 这一步不存在）。"""

_MINGCE_CHOICE = "mingce_choice"
"""帧私有：接收者选的那一项（``MINGCE_SLASH`` / ``MINGCE_DRAW``）。"""

_MINGCE_DRAW_DONE = "mingce_draw_done"
"""帧私有：摸一张已经发起（短摸挂起时重入不重摸）。"""

_MINGCE_USE_DONE = "mingce_use_done"
"""帧私有：虚拟【杀】已经发起（重入不重复压使用帧）。"""


def _mingce_is_equipment_or_slash(state: GameState, card: Any) -> bool:
    """这张牌是不是「装备牌或【杀】」（析取；【杀】按**家族**判，含火 / 雷 / 转化产物）。"""
    if is_slash(behavior_for(card)):
        return True
    return card_category(state.pack_id, card.type) is Category.EQUIPMENT


def _mingce_playable(state: GameState, owner: int) -> tuple[int, ...]:
    """付得起闸门：手牌 ∪ 装备区里那些「装备牌或【杀】」的实体牌 id（座位序）。"""
    player = state.player(owner)
    return tuple(
        card_id
        for card_id in (*player.hand, *player.equip)
        if _mingce_is_equipment_or_slash(state, state.card(card_id))
    )


def _mingce_excluded(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[int, ...]:
    """第 1 步的黑名单 = 「既不是装备牌、也不是【杀】」的全部实体牌（析取的唯一判据）。"""
    del frame, answers
    player = state.player(owner)
    return tuple(
        card_id
        for card_id in (*player.hand, *player.equip)
        if not _mingce_is_equipment_or_slash(state, state.card(card_id))
    )


def _mingce_receivers(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """接收者 = 除发动者外的存活角色（「一名其他角色」）。"""
    del frame, chosen
    return _other_alive_seats(state, owner)


def _mingce_targets(state: GameState, receiver: int) -> tuple[int, ...]:
    """第二目标 = 接收者的**合法【杀】目标**里、除接收者本人以外的座位（可含陈宫）。

    判据与真牌同一条 ``check_targets`` 链（攻击范围 + 延时 / 封印 + 【空城】一类
    「不能成为目标」）——只按攻击范围铺面会让【明策】成为绕过【空城】的缺口。
    """
    card = pure_virtual_card(state, "slash")
    return tuple(
        int(seat)
        for seat in check_targets(state, int(receiver), card)
        if int(seat) != int(receiver)
    )


def _mingce_offers(
    state: GameState, ctx: ModifierContext, current: Any
) -> Any:
    """候选恒一条骨架：付得起一张「装备牌或【杀】」且场上还有别的存活角色才产出。"""
    if not _can_offer(state, ctx):
        return current
    if not _mingce_playable(state, ctx.subject):
        return current
    if not _other_alive_seats(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _mingce_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：交牌 → 选第二目标 → 接收者二选一 → 视为使用【杀】 / 摸一张。

    四段各自一个帧私有游标：交牌会内联派发「失去牌后」、接收者的二选一会挂起、摸一张会
    短摸挂起——重入既不重搬也不重问（G7）。
    """
    state = host.state
    owner = int(frame.data["source"])
    cards = tuple(int(card_id) for card_id in answers.get("card", ()))
    receivers = tuple(int(seat) for seat in answers.get("receiver", ()))
    if not cards or not receivers:
        return None
    receiver = receivers[0]
    if _MINGCE_GIVEN not in frame.data:
        frame.data[_MINGCE_GIVEN] = True
        control = host.move_in_frame(
            frame,
            (state.card(cards[0]),),
            to_zone=ZoneRef(Zone.HAND, receiver),
            reason=MoveReason.PUT,
            owner=receiver,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    if not frame.data.get(_MINGCE_TARGET_ASKED):
        pool = _mingce_targets(state, receiver)
        if pool:
            answer = host.ask_option(
                frame,
                owner,
                Timing.PHASE_PLAY_IDLE,
                skill_id=_MINGCE_TARGET_ASK,
                options=tuple(_seat_choice(seat) for seat in pool),
                optional=False,
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                return None
            frame.data[_MINGCE_TARGET] = _option_seat(answer)
        else:
            frame.data[_MINGCE_TARGET] = None
        frame.data[_MINGCE_TARGET_ASKED] = True
    target = frame.data.get(_MINGCE_TARGET)
    if _MINGCE_CHOICE not in frame.data:
        if target is None:
            # 没有第二目标 ⇒ 选项 1 进不了闭集，只剩「摸一张牌」：**不问**，直接摸。
            frame.data[_MINGCE_CHOICE] = MINGCE_DRAW
        else:
            answer = host.ask_option(
                frame,
                receiver,
                Timing.PHASE_PLAY_IDLE,
                skill_id=_MINGCE_CHOICE_ASK,
                options=(MINGCE_SLASH, MINGCE_DRAW),
                optional=False,
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                return None
            frame.data[_MINGCE_CHOICE] = str(answer.choice)
    if frame.data[_MINGCE_CHOICE] == MINGCE_DRAW:
        if not frame.data.get(_MINGCE_DRAW_DONE) and state.player(receiver).alive:
            frame.data[_MINGCE_DRAW_DONE] = True
            if host.draw_for_hand(frame, receiver, 1) == "stay":
                return "stay"
        return None
    if not frame.data.get(_MINGCE_USE_DONE):
        frame.data[_MINGCE_USE_DONE] = True
        target_seat = int(target)
        if not state.player(receiver).alive or not state.player(target_seat).alive:
            # 在飞期间死了任何一边（G9 / G11）：不再压使用帧。
            return None
        host.start_use(
            pure_virtual_card(state, "slash"),
            source=receiver,
            targets=(target_seat,),
            use_timing=Timing.PHASE_PLAY_IDLE,
            counts=True,
        )
    return None


MINGCE_FLOW = SkillFlow(
    name="mingce",
    steps=(
        PickCards(
            zones=(Zone.HAND, Zone.EQUIP),
            lo=1,
            hi=1,
            exclude_cards=_mingce_excluded,
            key="card",
        ),
        PickSeats(lo=1, hi=1, pool=_mingce_receivers, key="receiver"),
    ),
    effect=_mingce_effect,
)
"""【明策】的两步预发动清单（选牌 → 选接收者）；第二目标与二选一住在 ``effect`` 里。"""

_MINGCE = ActiveSkill(
    CHENGONG,
    "mingce",
    _mingce_offers,
    flow=MINGCE_FLOW,
    preactivated=True,
    requirement=_MINGCE_REQUIREMENT,
    step_requirements=_MINGCE_STEP_REQUIREMENTS,
)
"""【明策】的声明（A 族；两步都问自己的牌 / 场上的座位 ⇒ 清单渲得出，翻预发动）。"""


# ---------------------------------------------------------------------------
# 马谡【散谣】（yijiang-2011-chengong-masu 票 02；用户 2026-12-04 一次签 Q1–Q4）
#
#     散谣　出牌阶段限一次，你可以弃置一张牌，对全场体力值最大的一名角色造成1点伤害。
#
# 三处读法（票面 §0 / `01-masu-version.md` 的 Q1 = a 经典 2014 版）：
#
# - **弃置的牌** = 自己的手牌区 ∪ 装备区（默认读法（一）② / ⑤；不看判定区）。
# - **目标池** = 所有存活角色里体力值等于**当下最大值**的那些（含马谡自己；并列全进池、
#   由马谡选一名）——「全场」= 只看存活（账本 L1361 的同一落法），「一名角色」含自己
#   （默认读法（二）①）。池恒非空（至少马谡自己活着）。
# - **伤害** = 来源马谡、无渠道牌、1 点普通伤害（`_push_damage`；先弃牌、后压帧）。
# ---------------------------------------------------------------------------

MASU = "masu"
"""马谡的武将 id（一将成名-2011·OL 表）。"""

SANYAO = hero_skill_id(MASU, "sanyao")
"""马谡【散谣】的全限定技能 id。"""

_SANYAO_REQUIREMENT = (
    "出牌阶段限一次，你可以弃置一张牌，对全场体力值最大的一名角色造成1点伤害。"
)
"""【散谣】的牌面逐字（``requirement`` 槽位）。"""

_SANYAO_STEP_REQUIREMENTS: Mapping[str, str] = MappingProxyType(
    {
        "card": "弃置一张牌",
        "seat": "选择一名体力值最大的角色（含你自己；并列者都在候选里）",
    }
)
"""【散谣】逐步文案（``step_requirements``）。"""

_SANYAO_DAMAGED = "sanyao:damaged"
"""帧私有：伤害帧已经压出（弃牌内联挂起后的续跑不重复造成伤害）。"""


def _sanyao_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """目标池 = 存活角色里体力值等于**当下最大值**的那些（含自己，并列全进池）。"""
    del frame, chosen
    alive = [player for player in state.players if player.alive]
    if not alive:
        return ()
    top = max(int(player.hp) for player in alive)
    return tuple(int(player.seat) for player in alive if int(player.hp) == top)


def _sanyao_offers(
    state: GameState, ctx: ModifierContext, current: Any
) -> Any:
    """候选恒一条骨架：手牌 ∪ 装备区至少有一张牌（付得起）才产出。"""
    if not _can_offer(state, ctx):
        return current
    player = state.player(ctx.subject)
    if not player.hand and not player.equip:
        return current
    if not _sanyao_targets(state, None, ctx.subject, ()):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _sanyao_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：弃成本 → 对选中的那名角色压一个 1 点伤害帧（来源 = 马谡、无渠道牌）。"""
    owner = int(frame.data["source"])
    cards = tuple(int(card_id) for card_id in answers.get("card", ()))
    seats = tuple(int(seat) for seat in answers.get("seat", ()))
    if not cards or not seats:
        return None
    if _move_to_discard(host, frame, cards, owner=owner, key="sanyao:cost") == "stay":
        return "stay"
    if frame.data.get(_SANYAO_DAMAGED):
        return None
    frame.data[_SANYAO_DAMAGED] = True
    target = seats[0]
    if not host.state.player(target).alive:
        # 代价结算里被内联钩子带走了（G9 / G11）：不再压伤害帧。
        return None
    _push_damage(host, frame, source=owner, target=target, amount=1)
    return None


SANYAO_FLOW = SkillFlow(
    name="sanyao",
    steps=(
        PickCards(zones=(Zone.HAND, Zone.EQUIP), lo=1, hi=1, key="card"),
        PickSeats(lo=1, hi=1, pool=_sanyao_targets, key="seat"),
    ),
    effect=_sanyao_effect,
)
"""【散谣】的两步预发动清单（弃一张牌 → 选体力值最大的一名角色）。"""

_SANYAO = ActiveSkill(
    MASU,
    "sanyao",
    _sanyao_offers,
    flow=SANYAO_FLOW,
    preactivated=True,
    requirement=_SANYAO_REQUIREMENT,
    step_requirements=_SANYAO_STEP_REQUIREMENTS,
)
"""【散谣】的声明（A 族；首步自己的手牌 / 装备、次步座位池恒非空 ⇒ 清单渲得出）。"""


# ---------------------------------------------------------------------------
# 张绣【雄乱】（lei-batch 票 02；用户 2026-11-05 签）
#
# 牌面（逐字）：
#
#     雄乱
#     　限定技，出牌阶段，你可以废除你的判定区和装备区并选择一名其他角色，
#       然后本回合：你对其使用牌无距离与次数限制、其不能使用或打出手牌。
#
# 用户 2026-11-05 的裁定（票 03 起补上 2026-11-07 的逐槽粒度）：
#
# - 发动步骤 = 点技能进入**预发动** → 第一步选 1 名其他角色 → 确认才发动；
# - **隐藏发动 cost**：自身至少有一个还能被废除的**槽**（判定 3 + 装备 4 = 7）。7 槽全封 ⇒
#   即使有人恢复限定技的"整局已用"位，也**再不能发动**——故可用性读的是"槽是否已封印"，
#   不是限定位；实现落在座位池上（池空 ⇒ 清单渲不出 ⇒ 没有入口）；
# - 「废除」是**一个事件**（lukang-mobile 票 03 的框架面 `Engine.abolish_slots` /
#   `restore_slots`，状态粒度 = 槽）：槽里牌先强制弃置（按来源区分组搬牌）、再落封印；
# - 「你对其使用牌无距离与次数限制」= **按目标收窄**（只对那名角色）：
#   * 距离侧 = `TARGET_RANGE_EXEMPT` 修饰器把他加进 ② 的**豁免座位集**（票 03：豁免在
#     ③④⑤ **之前**求值，故它只让他跳过距离判据，不会让他成为被判定非法的目标）；
#   * 次数侧 = `COUNT_EXEMPT` 修饰器按 `ModifierContext.use_targets` 判（目标集合 ⊆ {他}
#     才豁免；候选生成期由 `check_count` 的目标维度收窄，不是整张牌放行）；
# - 「其不能使用或打出手牌」复用【义绝】的座位级禁令（本回合，回合末清）。
# ---------------------------------------------------------------------------

XIONGLUAN = hero_skill_id("zhangxiu", "xiongluan")
"""张绣【雄乱】的全限定技能 id。"""

_XIONGLUAN_SLOTS = SEALED_SLOT_IDS
"""雄乱废除的**七个槽**（lukang-mobile 票 03 的逐槽口径）：判定区 3 槽 + 装备区 4 槽。

牌面「废除你的判定区和装备区」仍是"两个区域"，但**一个废除事件**落的是这 7 个槽
（用户 2026-11-07）；`Engine.abolish_slots` 一次调用 = 一个事件、按来源区分组搬牌。
"""


def _xiongluan_available(state: GameState, owner: int) -> bool:
    """隐藏发动 cost：至少一个槽还能被废除（7 槽全封 ⇒ 这张牌再也发不动）。"""
    player = state.player(owner)
    return any(slot not in player.sealed_zones for slot in _XIONGLUAN_SLOTS)


def _xiongluan_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：出牌阶段 + 本人 + 还有可废除的槽 + 有合法目标（限定位由外层闸管）。"""
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if not _xiongluan_available(state, ctx.subject):
        return current
    if not _other_alive_seats(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _xiongluan_pool(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[int, ...]:
    """目标池：其他存活角色；**区域已全封印 ⇒ 空池**（清单渲不出 ⇒ 没有入口）。"""
    del frame, answers
    if not _xiongluan_available(state, owner):
        return ()
    return _other_alive_seats(state, owner)


def _xiongluan_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：**一个事件**废除 7 个槽（3 判定 + 4 装备；槽里的牌先弃置）→ 两条本回合效果。

    用户 2026-11-07 的逐槽口径：一次调用 = 一个废除事件（`Engine.abolish_slots`），不再
    分两次按"整区"废。幂等：已封印的槽不重落、已空的槽不重搬；弃牌挂起时原样透传。
    """
    state = host.state
    owner = int(frame.data["source"])
    seat = next(iter(int(value) for value in answers.get("seat", ())), None)
    if seat is None:
        return None
    control = host.abolish_slots(frame, owner, _XIONGLUAN_SLOTS)
    if control == "stay":
        return "stay"
    host.add_hand_card_prohibition(seat, XIONGLUAN)
    state.player(owner).xiongluan_target = seat
    return None


XIONGLUAN_FLOW = SkillFlow(
    name="xiongluan",
    steps=(PickSeats(lo=1, hi=1, pool=_xiongluan_pool, optional=False, key="seat"),),
    effect=_xiongluan_effect,
)
"""【雄乱】的一步流水线：选一名其他角色（确认即发动）。"""


def _xiongluan_range_exempt(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """``TARGET_RANGE_EXEMPT`` 回调：我对其使用牌**无距离限制** ⇒ 把雄乱目标加进豁免集。

    牌面的豁免只有"距离与次数"两条：

    - **距离 / 攻击范围** = 本挂点（② 求值、在 ③④⑤ **之前**）⇒ 被豁免的座位只是**跳过**
      距离那两条判据，随后照常过延时封印、附加谓词与 ``TARGET_POOL`` 链。旧写法把它落在
      ``TARGET_POOL`` 的并集里 = **在 ④⑤ 之后**无条件加成员 ⇒ 复活被判定非法的座位
      （票 03 的整类缺陷：【借刀杀人】可指定无武器角色、拆 / 顺可指定无牌角色、
      【乐不思蜀】可落判定区已封印者、【空城】的座位被加回）；
    - **次数** = ``COUNT_EXEMPT``（``_xiongluan_count_exempt``，按目标集合判）。

    自用牌（【无中生有】/【桃】/【酒】/装备牌，"只能对自己"）的 ``TargetRule.self_only``
    是**目标规则**、不在这两条豁免里；① 在 ② 之前就返回，故这里**不再需要** lei-batch
    票 04 的那道 ``self_only`` 守卫——结构上走不到距离判据。
    """
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    target = state.player(ctx.subject).xiongluan_target
    if target is None or not state.player(target).alive:
        return current
    return (*current, target)


def _xiongluan_count_exempt(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """``COUNT_EXEMPT`` 回调：**这一次使用**的目标集合 ⊆ {雄乱目标} ⇒ 不受次数上限。

    ``ctx.use_targets`` 是候选生成期**已经定下的目标集合**（``check_count`` 的目标维度，
    lei-batch 票 04）：牌面的"你对其使用牌无次数限制"指到的是那名角色，故

    - ``()`` = **有目标维度但这一次使用没有目标** ⇒ 与"其"无关 ⇒ 照常计次
      （``None`` = 没有目标维度，``check_count`` 根本不派发本挂点）；
    - 集合里出现任何一个别人 ⇒ 照常计次（多目标牌只在"目标集合 ⊆ {其}"时豁免——
      02b §4 读法 A：一次使用同时打别人时那句豁免覆盖不到别人）；
    - ``ctx.owner == ctx.subject`` 是"这条技能属于使用者本人"的自校，与【咆哮】同姿态
      （链遍历全体存活实例，缺这一条会替别人豁免）。

    只在 ``check_count(..., targets=...)`` 时派发，故"整张牌还准不准用"那个问题（候选
    生成的第一次询问）仍读到超额——``_play_phase`` 据此把目标池收窄到被豁免的角色，
    而不是把整张牌放行。
    """
    if ctx.owner != ctx.subject or not ctx.use_targets:
        return current
    target = state.player(ctx.subject).xiongluan_target
    if target is None or not state.player(target).alive:
        return current
    if any(seat != target for seat in ctx.use_targets):
        return current
    return True


_XIONGLUAN = ActiveSkill(
    "zhangxiu",
    "xiongluan",
    _xiongluan_offers,
    flow=XIONGLUAN_FLOW,
    skill_type=SkillType.LIMITED,
    preactivated=True,
    extra_modifiers=(
        Modifier(ModifierPoint.TARGET_RANGE_EXEMPT, _xiongluan_range_exempt),
        Modifier(ModifierPoint.COUNT_EXEMPT, _xiongluan_count_exempt),
    ),
    requirement=(
        "限定技，出牌阶段，你可以废除你的判定区和装备区并选择一名其他角色，"
        "然后本回合：你对其使用牌无距离与次数限制、其不能使用或打出手牌"
    ),
    step_requirements={"seat": "选择一名其他角色"},
    # skill-display 票 07：座位常驻标签「雄乱」——**生效期间画在目标身上**
    # （`BadgeScope.ANY_SEAT`；构造器是 `sgs_web.projection._xiongluan_badge`）。判据 = 票 00
    # 的禁令来源里有这条 id（Q8/Q12a：与【义绝】同姿态绑**禁令**，不绑 `xiongluan_target`）；
    # 结算三样（封印区域 / 目标 / 禁令）与两个修饰器一字不动。
    badge=BadgeKind.WINDOW,
)


# ---------------------------------------------------------------------------
# 界魏延移动版【奇谋】（jie-feng-batch 票 02；口径 = 移动版，**不摸牌**）
#
#     限定技，出牌阶段，你可以失去任意点体力，然后你：本回合计算与其他角色的距离-X，
#     本阶段使用【杀】的次数上限+X（X为你以此法失去的体力值）。
#
# 用户 2026-11-06 签字：X 的选项集 = **1..当前体力**（0 不出现；**当前体力为 0 时不能
# 发动**——「不屈」类技能可能让角色 0 体力存活）；上限 = 当前体力（`X = 当前体力` 允许，
# 真的进濒死，与【苦肉】同口径）；失去体力 ≠ 受到伤害（不触发【狂骨】）。
#
# 选项值直接用中文（X 是动态量，**读不到** `OPTION_LABELS`；选项按钮的 `optionText`
# 回退到选项值本身，零前端改动——与【蛊惑】的「显示名 → 牌型 id」同姿态）。
# ---------------------------------------------------------------------------

QIMOU = hero_skill_id("jie_weiyan_mobile", "qimou")
"""界魏延移动版【奇谋】的全限定技能 id。"""

_QIMOU_LOST = "qimou_lost"
"""帧私有：本次发动的「失去 X 点体力」子帧已经压过（重入只收尾）。"""

_QIMOU_DONE = "qimou_done"
"""帧私有：两段修饰已经落位（重入不重复写座位字段）。"""


def _qimou_choices(hp: int) -> tuple[str, ...]:
    """X 的选项闭集（1..当前体力，中文文本即选项值）。"""
    return tuple(f"失去{amount}点体力" for amount in range(1, int(hp) + 1))


def _qimou_amount(choice: str) -> int:
    """从选项文本读回 X（「失去2点体力」→ 2）。"""
    return int(str(choice).removeprefix("失去").removesuffix("点体力"))


def _qimou_options(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """``PickOption`` 的可调用档：按**当前体力**现算 X 的选项集。"""
    del frame, answers
    return _qimou_choices(state.player(owner).hp)


def _qimou_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：出牌阶段（限定技的整局位由通用闸管）+ **当前体力 ≥ 1**。"""
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if state.player(ctx.subject).hp <= 0:
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _qimou_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：先失去 X 点体力（压 ``LIFE_DECREASE`` 子帧），出栈后落两段座位修饰。

    行序 = 牌面「失去…，然后你：…」（代价在前）。被自己的代价打死 ⇒ 技能就此结束
    （两段修饰都不落，照抄界【苦肉】的 ``if not alive: return None``）。
    """
    state = host.state
    owner = int(frame.data["source"])
    choice = answers.get("option")
    if not choice:
        return None
    amount = _qimou_amount(str(choice))
    if amount <= 0:
        return None
    if not frame.data.get(_QIMOU_LOST):
        frame.data[_QIMOU_LOST] = True
        host.push_frame(
            FrameKind.LIFE_DECREASE,
            {
                "target": owner,
                "source": None,  # 失去体力：没有伤害来源
                "amount": amount,
            },
            timing=Timing.LIFE_DECREASE_BEFORE,
        )
        return "stay"
    if frame.data.get(_QIMOU_DONE) or not state.player(owner).alive:
        return None
    frame.data[_QIMOU_DONE] = True
    host.set_qimou(owner, amount)
    return None


def _qimou_distance(
    state: GameState, ctx: ModifierContext, current: Any
) -> Any:
    """``DISTANCE``：本回合**你计算与其他角色的距离 -X**（主体侧，与【马术】同侧）。"""
    if ctx.owner != ctx.subject:
        return current
    amount = state.player(ctx.owner).qimou_distance_x
    if not amount:
        return current
    return current - amount


def _qimou_extra_slash(
    state: GameState, ctx: ModifierContext, current: Any
) -> Any:
    """``COUNT_LIMIT``：本阶段使用【杀】的次数上限 +X（无次数限制者保持无限）。"""
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    if not is_slash(behavior_for(ctx.card)):
        return current
    amount = state.player(ctx.owner).qimou_count_x
    if not amount:
        return current
    if current is None:
        return None
    return int(current) + amount


QIMOU_FLOW = SkillFlow(
    name="qimou",
    steps=(PickOption(options=_qimou_options, optional=False, key="option"),),
    effect=_qimou_effect,
    # 限定技的"一次"是**整局**，不落 `_USED` 阶段位（整局位由提交点落）。
    once_per_phase=False,
)
"""【奇谋】单步流水线：选 X（中文选项）→ 失去体力 → 落两段修饰。"""

_QIMOU = ActiveSkill(
    "jie_weiyan_mobile",
    "qimou",
    _qimou_offers,
    flow=QIMOU_FLOW,
    skill_type=SkillType.LIMITED,
    requirement=(
        "限定技，出牌阶段，你可以失去任意点体力，然后你：本回合计算与其他角色的距离-X，"
        "本阶段使用【杀】的次数上限+X（X为你以此法失去的体力值）。"
    ),
    step_requirements={"option": "选择失去的体力值 X（1..当前体力）"},
    extra_modifiers=(
        Modifier(ModifierPoint.DISTANCE, _qimou_distance),
        Modifier(ModifierPoint.COUNT_LIMIT, _qimou_extra_slash),
    ),
)


# ---------------------------------------------------------------------------
# 神甘宁【魄袭】（lei-shenganning 票 01；用户 2026-11-07 逐条签）
#
# 牌面（逐字；OL 现行文本 = 用户 `技能.txt`）：
#
#     魄袭
#     　出牌阶段限一次，你可以观看一名其他角色的手牌，且你可以弃置你与其手牌中共计四张
#     不同花色的牌，然后若你以此法被弃置的牌数为：
#     　【0】你减少1点体力上限；
#     　【1】你结束出牌阶段且你本回合的手牌上限-1；
#     　【3】你回复1点体力；
#     　【4】你摸四张牌。
#
# 用户 2026-11-07 的两条裁定（`.scratch/lei-shenganning/issues/90-poxi-gaps.md`）：
#
# - **1 档的「你结束出牌阶段」= 玩家点「结束出牌阶段」的同一效果**（框架票 92 的受管写入口
#   `Engine.end_play_phase`，**不是** `skip_play_phase`）。
# - **选牌面 = 两行观看面**（框架票 93）：上行 = 目标手牌、下行 = 自己的手牌，四色各一张才
#   可提交；**超时 = 放弃**（`tools/sgs_web/timeout.py` 的 `Pass` 优先天然给出）⇒ 不弃置、
#   **不结算任何分档**。
#
# 形状 = **手写主体**（`shapes.md` §2）：`PickSeats` 装前一步、段机住在 `effect` 里
# （观看 + 四色选牌 → 两次搬牌 → 按「你的张数」分档）。样板 = `hero.shen_lvmeng_mobile.gongxin`
# （观看 / `revealed` / `ask_when_empty`）+ `hero.haozhao.zhengku`（提交点分支 + 帧内游标）。
#
# 与【攻心】的**两处刻意差别**（票面 §1 的询问剧本）：
#
# 1. 候选面是**两人手牌的并集**（`Slot` 的 `ref.seat` 分两个座位），不是目标一人的红桃；
# 2. 凑不出四色时仍发一条**空选择面**（`ask_when_empty=True`）：弹窗里看得见目标的整副手牌，
#    出口只有「放弃」——四色的判定在**候选生成期**（`SelectionSpec.max_per_suit`），故这里
#    自己判一次"拿不拿得出四色"，拿不出就铺空面（否则面里全是选不齐的牌，玩家会一直点到超时）。
#
# 弃置张数由「**你的**张数」定（0 / 1 / 2 / 3 / 4，其中 **2 无效果**——三平台牌面都没有【2】）：
# 牌面**没有**"一张 / 1 点"这类限定词 ⇒ 一次发动按**事件**结算一次（默认读法（三）），
# 不是逐张触发四次。
# ---------------------------------------------------------------------------

POXI_CARDS = 4
"""「共计四张不同花色的牌」= **恰好 4 张、四色各一**（票面 §1 的读法表）。"""

_ASK_POXI = "hero.shen_ganning.poxi.cards"
"""手写询问位置：【魄袭】四色选牌那一问（``owner`` 必填，见 ``Engine.ask_selection``）。"""

_POXI_PLAN = "poxi_plan"
"""帧私有：发牌前的两份手牌快照 + "四色凑得出吗"（重入不重算，也不重新判空面）。"""

_POXI_MINE_MOVED = "poxi_mine_moved"
"""帧私有：我自己那几张已经进弃牌堆（重入不重搬）。"""

_POXI_THEIR_MOVED = "poxi_theirs_moved"
"""帧私有：目标那几张已经进弃牌堆（重搬会触发两次"失去牌后"）。"""

_POXI_SETTLED = "poxi_settled"
"""帧私有：分档效果已经落了（重入不重结算）。"""


def _poxi_targets(state: GameState, owner: int) -> tuple[int, ...]:
    """可以观看的对象：**其他存活且手牌非空**的角色（观看的前置条件，与【攻心】同形）。"""
    return tuple(
        player.seat
        for player in state.players
        if player.alive and player.seat != owner and player.hand
    )


def _poxi_pool(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    del frame, chosen
    return _poxi_targets(state, owner)


def _poxi_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：本阶段没用过 ∧ 有可观看的其他角色（池空 ⇒ 连"发动"都不出现）。"""
    if not _can_offer(state, ctx):
        return current
    if not _poxi_targets(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _poxi_plan(
    state: GameState, owner: int, target: int
) -> tuple[tuple[int, ...], tuple[int, ...], bool]:
    """发牌前的快照：``(我的手牌, 目标手牌, 四色凑得出吗)``。

    "凑得出四色"= 两副手牌里**四种花色都有**且合计至少 4 张——满足它时，候选枚举
    （`total=(4,4)` + `max_per_suit=1`）必然产得出至少一种四色各一的组合；不满足时整面
    只会有 `Pass`，故按空面铺（见 :func:`_poxi_effect`）。
    """
    mine = tuple(state.player(owner).hand)
    theirs = tuple(state.player(target).hand)
    suits = {state.card(card_id).suit for card_id in (*theirs, *mine)}
    return mine, theirs, len(suits) == len(Suit) and len(mine) + len(theirs) >= POXI_CARDS


def _poxi_face(
    state: GameState, owner: int, target: int, mine: tuple[int, ...], theirs: tuple[int, ...]
) -> tuple[tuple[Slot, ...], tuple[int, ...]]:
    """选择面 = **两副手牌的并集**：上行目标（在前）、下行自己（在后），行序由 `ref.seat` 分。"""
    slots = tuple(
        Slot(ref=ZoneRef(Zone.HAND, seat), card=state.card(card_id))
        for seat, card_id in (
            *((target, card_id) for card_id in theirs),
            *((owner, card_id) for card_id in mine),
        )
    )
    return slots, tuple(slot.card.card_id for slot in slots)


def _poxi_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：观看 + 四色选牌 → 两次搬牌（我方 / 对方各一次）→ 按"你的张数"分档。

    四张来自两副手牌，而一次 ``move_card`` 只认**一个来源区**（`effects/primitives.py` 的
    "一次搬牌只能有一个来源区域"）⇒ 必须拆成两次搬牌。每次搬牌都会内联派发"失去牌后"
    （【连营】/【枭姬】）而挂起，故重入纪律按 **G7（挂起续跑）** 落：两个段落各一个帧私有
    游标（在搬牌**之前**落），分档效果另有一个收尾游标。

    「可以」的出口 = 候选里的 `Pass`（超时兜底同义）：**不弃置、不结算任何分档**。
    """
    state = host.state
    owner = int(frame.data["source"])
    target = int(answers["seat"][0])
    plan = frame.data.get(_POXI_PLAN)
    if plan is None:
        plan = _poxi_plan(state, owner, target)
        frame.data[_POXI_PLAN] = plan
    mine, theirs, four_suits = plan
    if four_suits:
        slots, card_ids = _poxi_face(state, owner, target, mine, theirs)
        revealed = state.refs((*theirs, *mine))
    else:
        # 凑不出四色：**空选择面**（只有「放弃」），但整副被观看的手牌仍授予观看者
        # （票 93 的空面约定：`revealed` 只含**上行**那一手）。
        slots, card_ids = (), ()
        revealed = state.refs(theirs)
    picked = host.ask_selection(
        frame,
        owner=_ASK_POXI,
        key=f"poxi:{target}",
        actor=owner,
        timing=Timing.PHASE_PLAY_IDLE,
        spec=SelectionSpec(
            zones=(Zone.HAND,),
            total=(POXI_CARDS, POXI_CARDS),
            optional=True,
            max_per_suit=1,
        ),
        face=(slots, card_ids),
        revealed=revealed,
        ask_when_empty=True,
    )
    if host.suspended(picked):
        return "stay"
    chosen = tuple(int(card_id) for card_id in picked)
    if not chosen:
        # 「可以」⇒ 放弃（含空面 / 超时）：一次弃置都不发生，**分档效果一个都不结算**。
        return None
    own = set(mine)
    my_picks = tuple(card_id for card_id in chosen if card_id in own)
    their_picks = tuple(card_id for card_id in chosen if card_id not in own)
    # 游标在搬牌**之前**落：`move_in_frame` 是"先搬完、再内联派发失去牌后"，钩子挂起时
    # 这一次搬牌已经发生，续跑不得再来一遍。
    if my_picks and not frame.data.get(_POXI_MINE_MOVED):
        frame.data[_POXI_MINE_MOVED] = True
        control = host.move_in_frame(
            frame,
            state.refs(my_picks),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    if their_picks and not frame.data.get(_POXI_THEIR_MOVED):
        frame.data[_POXI_THEIR_MOVED] = True
        control = host.move_in_frame(
            frame,
            state.refs(their_picks),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=target,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    if frame.data.get(_POXI_SETTLED):
        return None
    frame.data[_POXI_SETTLED] = True
    return _poxi_tier(host, frame, owner, len(my_picks))


def _poxi_tier(host: Any, frame: Any, owner: int, count: int) -> Any:
    """「你以此法被弃置的牌数」→ 分档效果（**2 档无效果**：牌面没有【2】，什么都不做）。

    游标在**效果之前**落（`_POXI_SETTLED`）：3 档压子帧、4 档摸牌都可能挂起，重入时不得
    再结算一次。0 档的减上限走 ``MAXLIFE`` 帧（bingshi-shi-zhonghui 票 06）：``reduce_hp_max``
    返回 ``"stay"`` ⇒ 本段让出，重入由 ``_POXI_SETTLED`` 直接收尾（0 档减死时 ``DEATH``
    帧已在帧里跑完，不再另作收尾）。
    """
    if count == 0:
        # 上限**照减**（用户 2026-11-07：不兜底）；上限已经是 1 时减到 0 ⇒ 直接死亡
        # （票 04 的 0 档：体力置 0、不进濒死；票 06 起在 MAXLIFE 帧内收口）。
        if host.reduce_hp_max(frame, owner, 1) == "stay":
            return "stay"
        return None
    if count == 1:
        host.add_hand_limit_bonus(owner, -1)
        host.end_play_phase(owner)
        return None
    if count == 3:
        _push_recover(host, frame, source=owner, target=owner)
        return None
    if count == POXI_CARDS:
        if host.draw_for_hand(frame, owner, POXI_CARDS) == "stay":
            return "stay"
    # 2 档：只有弃置发生、没有后续（牌面三平台都没有【2】）。
    return None


POXI_FLOW = SkillFlow(
    name="poxi",
    steps=(PickSeats(lo=1, hi=1, pool=_poxi_pool, optional=False, key="seat"),),
    effect=_poxi_effect,
)
"""【魄袭】的一步流水线 + 手写主体：选一名其他角色 → 观看 + 四色选牌 → 分档结算。

**不翻预发动**（`shapes.md` §4 的准入表）：首步读的是**别人的手牌**（隐藏面），清单渲不出。
"""

_POXI = ActiveSkill(
    "shen_ganning",
    "poxi",
    _poxi_offers,
    flow=POXI_FLOW,
    requirement=(
        "出牌阶段限一次，你可以观看一名其他角色的手牌，且你可以弃置你与其手牌中共计四张"
        "不同花色的牌，然后若你以此法被弃置的牌数为：0，你减少1点体力上限；1，你结束"
        "出牌阶段且你本回合的手牌上限-1；3，你回复1点体力；4，你摸四张牌。"
    ),
    step_requirements={"seat": "观看一名其他角色的手牌"},
)


# ---------------------------------------------------------------------------
# 自制包·锋·于禁【节钺】（feng-yujin 票 01）：出牌阶段内限一次，令一名攻击范围内的其它角色
# 交给你一张牌 → 二选一：
#   1. 选择至多 2 张牌标记为【定乱】牌后展示之，然后将这些牌交给该角色
#   2. 弃置至多 2 张牌，对其造成 1 点伤害
#
# 读法（用户 2026-11-07 签「全部按建议」，逐条见 `.scratch/feng-yujin/issues/05-...`）：
# - **R8=A**：「交给你一张牌」由**交出者**挑 ⇒ `PickCards(actor=目标, face=目标)`；
# - **R9**：两支都 **1..2**（"至多"的下限从 1 起，`06`（§5「程序化约定与偏离一手」）的「『任意数量』在候选里不包含 0」行）；
# - **R10**：正常两项必选、**无 `Pass`**；两项都不可执行（自身没有手牌也没有装备——
#   极小概率，如刚收到的牌被立刻拿走）时给一条**兜底 `Pass`**，避免卡死。故选项是**手写**
#   的（`PickOption.optional` 是静态 bool，表达不了"只有这一档才给 Pass"）。
# - 选项 1 的「标记为【定乱】牌」与【定乱】共用同一个标签写入点
#   （`hero_yujin.mark_dingluan_cards`）；标签的禁令 / 寿命 / 自身效果见
#   `hero.feng_yujin.dingluan_mark`（`CarrierKind.CARD_TAG`）。
# ---------------------------------------------------------------------------

JIEYUE = hero_skill_id("feng_yujin", "jieyue")
"""锋·于禁【节钺】的全限定技能 id（牌面见本段注释）。"""

_JIEYUE_MARK = "jieyue_mark"
"""选项 1 的 id（`options.js:OPTION_LABELS` 有同名中文键）。"""

_JIEYUE_DAMAGE = "jieyue_damage"
"""选项 2 的 id（同上）。"""

_JIEYUE_OPTIONS: tuple[str, ...] = (_JIEYUE_MARK, _JIEYUE_DAMAGE)
"""选项闭集（顺序即询问里的顺序：1 → 2）。"""

_JIEYUE_CHOICE_STEP = "jieyue:choice"
_ASK_JIEYUE_MARK = "jieyue:mark"
_ASK_JIEYUE_DISCARD = "jieyue:discard"
"""三处手写询问的标识：选项步（`choice`）/ 选项 1 选牌 / 选项 2 选牌。

选项步的标识决定 `step_requirements` 的键（冒号后那段 = ``choice``）；两个选牌步的键恒读
``card``（投影对 ``SELECT_CARDS`` 的既有约定）。"""

_JIEYUE_GIVEN = "jieyue_given"
"""帧私有：目标交出的那张牌已搬到发动者手里（续跑不重搬）。"""

_JIEYUE_CHOICE = "jieyue_choice"
"""帧私有：二选一选中的那一项（空串 = 兜底 `Pass` 收尾；重入不重问）。"""

_JIEYUE_MARKED = "jieyue_marked"
"""帧私有：选项 1 选中的牌（实体 id 元组）。"""

_JIEYUE_TAGGED = "jieyue_tagged"
"""帧私有：这批牌已经标记 + 展示过。"""

_JIEYUE_GIFTED = "jieyue_gifted"
"""帧私有：这批牌已经交给目标。"""

_JIEYUE_DISCARD_PICKED = "jieyue_discard_picked"
"""帧私有：选项 2 选中的牌（实体 id 元组）。"""

_JIEYUE_DISCARDED = "jieyue_discarded"
"""帧私有：这批牌已经弃置。"""

_JIEYUE_DAMAGED = "jieyue_damaged"
"""帧私有：1 点伤害的 DAMAGE 子帧已经压过。"""


def _jieyue_own_cards(state: GameState, seat: int) -> int:
    """``seat`` 的**手牌 + 装备区**张数（两支的代价池；R9 的 1..2 都从这里取上限）。"""
    player = state.player(seat)
    return len(player.hand) + len(player.equip)


def _jieyue_targets(
    state: GameState, frame: Any, owner: int, answers: Any
) -> tuple[int, ...]:
    """「攻击范围内的其它角色」且**至少有 1 张牌**（交不出来的不算目标）。"""
    del frame, answers
    return tuple(
        seat
        for seat in targets_within_attack_range(state, owner)
        if _jieyue_own_cards(state, seat) > 0
    )


def _jieyue_giver(state: GameState, frame: Any, owner: int, answers: Any) -> int:
    """第 2 步的应答者 / 选择面 = 第 1 步选中的那名角色（R8=A：由他挑一张交出）。"""
    del state, frame, owner
    return int(answers["seat"][0])


def _jieyue_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选恒一条骨架（出牌阶段限一次；攻击范围内没有"有牌的其他角色"⇒ 不产出）。"""
    if not _can_offer(state, ctx):
        return current
    if not _jieyue_targets(state, None, ctx.subject, ()):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _jieyue_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：目标交出一张 → 手写二选一 → 分支主体。

    两段（交牌 / 选项）各有帧私有游标：搬牌可能内联派发「失去牌后」而挂起，重入时既不
    重搬、也不重问；选项的答案同样先落游标再执行分支。
    """
    state = host.state
    owner = int(frame.data["source"])
    target = _jieyue_giver(state, frame, owner, answers)
    timing = Timing.PHASE_PLAY_IDLE

    # ---- 段 1：目标把那张牌交给你（PUT 进你的手牌、归属 = 你）-------------
    if not frame.data.get(_JIEYUE_GIVEN):
        given = tuple(int(card) for card in answers.get("give", ()))
        if not given:
            return None
        frame.data[_JIEYUE_GIVEN] = True
        control = host.move_in_frame(
            frame,
            state.refs(given),
            to_zone=ZoneRef(Zone.HAND, owner),
            reason=MoveReason.PUT,
            owner=owner,
            actor=target,
        )
        if control == "stay":
            return "stay"

    # ---- 段 2：二选一（R10：正常无 Pass；两项都不可执行才给兜底 Pass）-----
    if _JIEYUE_CHOICE not in frame.data:
        options = _JIEYUE_OPTIONS if _jieyue_own_cards(state, owner) > 0 else ()
        choice = host.ask_option(
            frame,
            owner,
            timing,
            skill_id=_JIEYUE_CHOICE_STEP,
            options=options,
            optional=not options,
        )
        if host.suspended(choice):
            return "stay"
        frame.data[_JIEYUE_CHOICE] = "" if isinstance(choice, Pass) else str(choice.choice)
    chosen = str(frame.data[_JIEYUE_CHOICE])
    if not chosen:
        # 兜底 ``Pass``：自身没有牌 ⇒ 两支都不可执行，零副作用收尾（不卡死）。
        return None
    if chosen == _JIEYUE_MARK:
        return _jieyue_mark_branch(host, frame, owner, target)
    return _jieyue_damage_branch(host, frame, owner, target)


def _announce_jieyue(host: Any, owner: int, target: int) -> None:
    """一支**选项效果落地**时给一条「节钺」公告（skill-fx-anchors 票 03；用户 2026-12-07）。

    走 :meth:`~sgs.engine.Engine.announce_skill`（帧外只增缓冲 ⇒ 不进记录流、不耗随机数，
    金录像逐字节不变）：前端据此画墨字 + 白光 + 目标线并念一句台词。``target`` = 被
    「令其交牌」的那名角色（选项 1 收牌、选项 2 挨伤害）。

    与"是否发动那一刻"那一问自带的公告（记录流的 ``ActivateSkill``）**并存**（签的口径）：
    那条是"发动了"，这条是"对目标的那一支效果真的发生了"。兜底 ``Pass`` 收尾不公告。
    """
    announcer = getattr(host, "announce_skill", None)
    if announcer is not None:
        announcer(owner, JIEYUE, (int(target),))


def _jieyue_mark_branch(host: Any, frame: Any, owner: int, target: int) -> Any:
    """选项 1：选至多 2 张**自己的**牌（1..2）→ 标记【定乱】→ 展示 → 交给目标（R9 / R8）。"""
    state = host.state
    timing = Timing.PHASE_PLAY_IDLE
    if _JIEYUE_MARKED not in frame.data:
        pool = _jieyue_own_cards(state, owner)
        if pool <= 0:
            return None
        picked = host.ask_selection(
            frame,
            owner=_ASK_JIEYUE_MARK,
            key="card",
            actor=owner,
            timing=timing,
            spec=SelectionSpec(
                zones=(Zone.HAND, Zone.EQUIP),
                total=(1, min(2, pool)),
                optional=False,
            ),
            build_face=lambda: host.selection_face(
                owner, (Zone.HAND, Zone.EQUIP), reveal_hand=True
            ),
        )
        if host.suspended(picked):
            return "stay"
        frame.data[_JIEYUE_MARKED] = tuple(int(card) for card in picked)
    marked = tuple(int(card) for card in frame.data[_JIEYUE_MARKED])
    if not marked:
        return None
    if not frame.data.get(_JIEYUE_TAGGED):
        # 牌面次序：先标记、再展示（展示 = `card_reveal`，不移动牌；手牌与装备牌都展示）。
        from .hero_yujin import mark_dingluan_cards

        mark_dingluan_cards(host, owner, marked)
        # 「选择至多2张牌标记为【定乱】牌后展示之」——没有"依次" ⇒ 这批**一次全展示**
        # （手牌 + 装备混选时按区分组，各一条 `show`）。
        host.reveal_cards(frame, owner, state.refs(marked))
        frame.data[_JIEYUE_TAGGED] = True
    if not frame.data.get(_JIEYUE_GIFTED):
        frame.data[_JIEYUE_GIFTED] = True
        # 演出（skill-fx-anchors 票 03）：标记 + 展示已落地、牌正要交给该角色 ⇒ 一条公告
        # （目标线指到他身上）。游标先落：搬牌挂起后重入不会再公告一次。
        _announce_jieyue(host, owner, target)
        control = _move_by_source(
            host,
            frame,
            marked,
            to_zone=ZoneRef(Zone.HAND, target),
            owner=target,
            key="jieyue:gift",
            reason=MoveReason.PUT,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    return None


def _jieyue_damage_branch(host: Any, frame: Any, owner: int, target: int) -> Any:
    """选项 2：弃置至多 2 张**自己的**牌（1..2）→ 对该角色造成 1 点伤害（R9）。"""
    state = host.state
    timing = Timing.PHASE_PLAY_IDLE
    if _JIEYUE_DISCARD_PICKED not in frame.data:
        pool = _jieyue_own_cards(state, owner)
        if pool <= 0:
            return None
        picked = host.ask_selection(
            frame,
            owner=_ASK_JIEYUE_DISCARD,
            key="card",
            actor=owner,
            timing=timing,
            spec=SelectionSpec(
                zones=(Zone.HAND, Zone.EQUIP),
                total=(1, min(2, pool)),
                optional=False,
            ),
            build_face=lambda: host.selection_face(
                owner, (Zone.HAND, Zone.EQUIP), reveal_hand=True
            ),
        )
        if host.suspended(picked):
            return "stay"
        frame.data[_JIEYUE_DISCARD_PICKED] = tuple(int(card) for card in picked)
    picked = tuple(int(card) for card in frame.data[_JIEYUE_DISCARD_PICKED])
    if not picked:
        return None
    if not frame.data.get(_JIEYUE_DISCARDED):
        frame.data[_JIEYUE_DISCARDED] = True
        control = _move_to_discard(
            host, frame, picked, owner=owner, key="jieyue:discard"
        )
        if control == "stay":
            return "stay"
    if not frame.data.get(_JIEYUE_DAMAGED):
        frame.data[_JIEYUE_DAMAGED] = True
        # 演出（skill-fx-anchors 票 03）：弃置已付、伤害正要落到该角色 ⇒ 一条公告。
        _announce_jieyue(host, owner, target)
        _push_damage(host, frame, source=owner, target=target, amount=1)
        return "stay"
    return None


JIEYUE_FLOW = SkillFlow(
    name="jieyue",
    steps=(
        PickSeats(lo=1, hi=1, pool=_jieyue_targets, key="seat"),
        # R8=A：应答者 / 选择面 = 目标本人（自己的手牌 + 装备区，可见可选）。
        PickCards(
            zones=(Zone.HAND, Zone.EQUIP),
            lo=1,
            hi=1,
            key="give",
            actor=_jieyue_giver,
            face=_jieyue_giver,
            reveal_hand=True,
        ),
    ),
    effect=_jieyue_effect,
)
"""【节钺】的两步流水线 + 手写主体：选角色 → 目标交出一张 → 手写二选一（分支住 effect）。"""

_JIEYUE = ActiveSkill(
    "feng_yujin",
    "jieyue",
    _jieyue_offers,
    flow=JIEYUE_FLOW,
    requirement=(
        "出牌阶段内限一次，你可以令一名攻击范围内的其它角色交给你一张牌，然后你选择："
        "1.选择至多2张牌标记为【定乱】牌后展示之，然后将这些牌交给该角色 "
        "2.弃置至多2张牌，对其造成1点伤害"
    ),
    step_requirements={
        "seat": "选择你攻击范围内的一名其他角色",
        # SELECT_CARDS 的逐步文案键恒读 "card"：三个选牌步共用这一句（投影的既有约定）。
        "card": "选择你自己的至多两张牌（手牌 / 装备区）",
        "choice": "选择一项：标记并交给该角色 / 弃置并造成伤害",
    },
)
"""锋·于禁【节钺】的声明（A 族；不翻预发动——首步是选座位，直提态 + 逐步问就够）。"""


# ---------------------------------------------------------------------------
# 陆抗移动版【决堰】/ ☆【怀柔】（lukang-mobile 票 01；用户 2026-11-07 逐条签）
#
# 牌面（逐字；`D:\SGS_HEROS\神话再临-雷包\陆抗\技能.txt`，移动版）：
#
#     决堰
#     　出牌阶段限一次，你可以废除你装备区里的一种装备栏，然后执行对应的选项：
#       【武器栏】，此阶段内你使用【杀】的次数上限+3；
#       【防具栏】，摸三张牌且本回合的手牌上限+3；
#       【两个坐骑栏】，本回合你使用牌无距离限制。
#
#     ☆ 怀柔
#     　出牌阶段，你可以重铸装备牌。
#
# 用户 2026-11-07 签字的四条口径：
#
# - 【决堰】的「使用牌无距离限制」= **含【杀】**（攻击范围照免）+ **含【锦囊】**（【顺手
#   牵羊】/【兵粮寸断】的额定距离）——实现 = 一条 `TARGET_RANGE_EXEMPT`（逐座位跳过 ② 的
#   两条距离判据，与【诈降】/【天义】同一个挂点，票 03）；
# - 废除 = **一个事件**废除该栏的槽（武器 1 / 防具 1 / 两个坐骑 2），走票 03 的
#   `Engine.abolish_slots`；
# - 「可以」= 整条发动可选；发动之后**必须**选一项（选项步无 `Pass`）；四个槽全封 ⇒ 连入口
#   都不出现（补充一手 Q5：所有装备栏都被废除后不能发动【决堰】）；
# - 【怀柔】= **点技能进预发动 → 点自己的手牌 / 装备区 1 张装备牌 → 提交即重铸**（用户原话），
#   重铸语义复用引擎的 `Reforge` / `MOVE` 帧，不另写"弃置 + 摸一张"。
# ---------------------------------------------------------------------------

DUANYAN = hero_skill_id("lukang_mobile", "duanyan")
"""陆抗移动版【决堰】的全限定技能 id。"""

DUANYAN_WEAPON = "duanyan_weapon"
DUANYAN_ARMOR = "duanyan_armor"
DUANYAN_HORSES = "duanyan_horses"
"""【决堰】三种装备栏的**选项 id**（中文标签在 `options.js:OPTION_LABELS`）。"""

_DUANYAN_COLUMNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (DUANYAN_WEAPON, (SlotKind.WEAPON.value,)),
    (DUANYAN_ARMOR, (SlotKind.ARMOR.value,)),
    (DUANYAN_HORSES, (SlotKind.HORSE_OFFENSE.value, SlotKind.HORSE_DEFENSE.value)),
)
"""选项 → 该栏的槽位（【两个坐骑栏】= 两个槽；用户 2026-11-07「1 个或 2 个装备槽」）。"""

DUANYAN_SLASH_BONUS = 3
"""【武器栏】的次数上限增量（「+3」）。"""

DUANYAN_DRAW = 3
"""【防具栏】的摸牌数（「摸三张牌」）。"""

DUANYAN_HAND_LIMIT = 3
"""【防具栏】的本回合手牌上限加式（「本回合的手牌上限+3」）。"""

_DUANYAN_DRAWN = "duanyan_drawn"
"""帧私有：摸三张已经做过（重入不重摸）。"""

_DUANYAN_DONE = "duanyan_done"
"""帧私有：效果段已经落位（重入不重复写座位字段）。"""


def _duanyan_columns(state: GameState, owner: int) -> tuple[str, ...]:
    """此刻还能废除的装备栏（每个栏至少有一个槽**没被封印**）。

    已经封满的栏不再出现在选项里（"这个名字此刻不存在"用 `options` 的可调用档收窄，
    不是置灰）；四个槽全封 ⇒ 空元组 ⇒ 技能按钮不出现（补充一手 Q5）。
    """
    sealed = set(state.player(owner).sealed_zones)
    return tuple(
        column
        for column, slots in _DUANYAN_COLUMNS
        if any(slot not in sealed for slot in slots)
    )


def _duanyan_options(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """``PickOption`` 的可调用档：按此刻的封印状态现算三个候选栏。"""
    del frame, answers
    return _duanyan_columns(state, owner)


def _duanyan_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：出牌阶段限一次 + 至少一个装备栏还能废除。"""
    if not _can_offer(state, ctx):
        return current
    if not _duanyan_columns(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _duanyan_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：**先废除该栏**（一个事件；槽里牌先弃置）→ 再执行对应效果。

    行序 = 牌面「废除…，然后执行对应的选项」（代价在前）。废除走
    :meth:`~sgs.engine.Engine.abolish_slots`（票 03 的逐槽写入口）：已封印的槽是幂等的，
    故重入时再调一次是零动作。挂起游标：摸三张一次（``_DUANYAN_DRAWN``）、效果段一次
    （``_DUANYAN_DONE``）。
    """
    state = host.state
    owner = int(frame.data["source"])
    column = str(answers.get("column") or "")
    slots = dict(_DUANYAN_COLUMNS).get(column)
    if not slots:
        return None
    control = host.abolish_slots(frame, owner, slots)
    if control == "stay":
        return "stay"
    if frame.data.get(_DUANYAN_DONE):
        return None
    if column == DUANYAN_WEAPON:
        host.set_duanyan_slash_bonus(owner, DUANYAN_SLASH_BONUS)
    elif column == DUANYAN_ARMOR:
        if not frame.data.get(_DUANYAN_DRAWN):
            frame.data[_DUANYAN_DRAWN] = True
            control = host.draw_for_hand(frame, owner, DUANYAN_DRAW)
            if not control:
                return None  # 短摸即平局（G10）
            if control == "stay":
                return "stay"
        host.add_hand_limit_bonus(owner, DUANYAN_HAND_LIMIT)
    else:  # 两个坐骑栏
        host.set_duanyan_no_distance(owner, True)
    frame.data[_DUANYAN_DONE] = True
    return None


DUANYAN_FLOW = SkillFlow(
    name="duanyan",
    steps=(PickOption(options=_duanyan_options, optional=False, key="column"),),
    effect=_duanyan_effect,
)
"""【决堰】的单步流水线：选一个装备栏（1～3 项、恒非空、无 `Pass`）→ 废除 + 对应效果。"""


def _duanyan_slash_limit(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """``COUNT_LIMIT``：【武器栏】「此阶段内你使用【杀】的次数上限+3」。"""
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    if not is_slash(behavior_for(ctx.card)):
        return current
    amount = state.player(ctx.owner).duanyan_slash_bonus
    if not amount:
        return current
    if current is None:
        return None
    return int(current) + amount


def _duanyan_range_exempt(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """``TARGET_RANGE_EXEMPT``：【两个坐骑栏】「本回合你使用牌无距离限制」。

    一条回调覆盖**两条距离轴**（票 03 的挂点语义 = 逐座位跳过 ② 的距离 / 攻击范围两条
    判据）：【杀】的攻击范围，与【顺手牵羊】/【兵粮寸断】一类牌的**额定距离**
    （``TargetRule.max_distance``）。牌面写的是"使用**牌**"，故不按牌名收窄。

    旧写法是两条修饰器（``TARGET_POOL`` 只对【杀】并入全体 + ``DISTANCE_LIMIT`` 返回
    ``None``），合并后行为等价、且不再在 ④⑤ 之后加成员：被放行的座位照样过附加谓词
    （例：【顺手牵羊】的"区域里有牌"）与 ``TARGET_POOL`` 链。
    """
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    if not state.player(ctx.owner).duanyan_no_distance:
        return current
    others = tuple(
        player.seat for player in state.players if player.alive and player.seat != ctx.subject
    )
    return tuple(dict.fromkeys((*current, *others)))


_DUANYAN = ActiveSkill(
    "lukang_mobile",
    "duanyan",
    _duanyan_offers,
    flow=DUANYAN_FLOW,
    requirement=(
        "出牌阶段限一次，你可以废除你装备区里的一种装备栏，然后执行对应的选项："
        "【武器栏】，此阶段内你使用【杀】的次数上限+3；【防具栏】，摸三张牌且本回合的"
        "手牌上限+3；【两个坐骑栏】，本回合你使用牌无距离限制"
    ),
    step_requirements={"column": "废除你装备区里的一种装备栏（然后执行对应的选项）"},
    extra_modifiers=(
        Modifier(ModifierPoint.COUNT_LIMIT, _duanyan_slash_limit),
        Modifier(ModifierPoint.TARGET_RANGE_EXEMPT, _duanyan_range_exempt),
    ),
)


HUAJROU = hero_skill_id("lukang_mobile", "huairou")
"""陆抗移动版 ☆【怀柔】的全限定技能 id（由【破势】觉醒后获得）。"""

_HUAJROU_PUSHED = "huairou_pushed"
"""帧私有：重铸的 ``MOVE`` 子帧已经压过（重入不再压第二次）。"""

_EQUIP_SLOT_KINDS: tuple[SlotKind, ...] = (
    SlotKind.WEAPON,
    SlotKind.ARMOR,
    SlotKind.HORSE_OFFENSE,
    SlotKind.HORSE_DEFENSE,
)
"""「装备牌」的判据 = 牌面带装备槽位（宝物槽不启用，ADR-006）。"""


def _huairou_equipment_cards(state: GameState, owner: int) -> tuple[int, ...]:
    """自己**手牌 + 装备区**里能重铸的装备牌。

    账本 L775 的「装备牌」读法（手牌 + 装备区里的装备牌）；补充一手 Q7 明说**已装备的**
    也能重铸，故装备区那一路是本技能的必需面。
    """
    player = state.player(owner)
    return tuple(
        card_id
        for card_id in (*player.hand, *player.equip)
        if state.card(card_id).slot is not None
    )


def _huairou_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：出牌阶段（**不限次**）+ 至少有一张装备牌可重铸。"""
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if not _huairou_equipment_cards(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _huairou_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：把选中的那张装备牌**重铸**（压 ``Reforge`` 的 ``MOVE`` 帧：弃置 + 摸一张）。

    重铸不是使用 ⇒ 复用引擎的 :meth:`~sgs.engine.Engine.start_reforge`（同一个 ``MOVE``
    帧两步：``reforge_lose_card`` → ``reforge_draw``），不另写"弃置 + 摸一张"。
    """
    if frame.data.get(_HUAJROU_PUSHED):
        return None
    picks = tuple(answers.get("card") or ())
    if not picks:
        return None
    card = host.state.card(int(picks[0]))
    if card.slot is None:
        return None
    frame.data[_HUAJROU_PUSHED] = True
    # ``Reforge`` 的 ``answers_seq`` 只进候选的稳定键（这里压的是 MOVE 帧、不吃候选键），
    # 故取 0：重铸不是"使用"，也没有第二个应答面。
    host.start_reforge(Reforge(card=card, answers_seq=0), source=int(frame.data["source"]))
    return "stay"


HUAJROU_FLOW = SkillFlow(
    name="huairou",
    steps=(
        PickCards(
            zones=(Zone.HAND, Zone.EQUIP),
            lo=1,
            hi=1,
            optional=False,
            key="card",
            slot_kinds=_EQUIP_SLOT_KINDS,
        ),
    ),
    effect=_huairou_effect,
    once_per_phase=False,
)
"""【怀柔】的单步流水线：选 1 张自己的装备牌（手牌 / 装备区）→ 重铸。"""

_HUAJROU = ActiveSkill(
    "lukang_mobile",
    "huairou",
    _huairou_offers,
    flow=HUAJROU_FLOW,
    preactivated=True,
    requirement="出牌阶段，你可以重铸装备牌",
    step_requirements={"card": "重铸一张装备牌（手牌 / 装备区）"},
)


# ---------------------------------------------------------------------------
# 林包·移动版·贾诩【乱武】（lin-batch2 票 03；用户 2026-11-08 签 Q2 = A / Q3 = A / Q4 = A）
#
#     限定技，出牌阶段，你可以令所有其他角色依次选择一项：
#     1.对距离最近的另一名角色使用一张【杀】；2.失去1点体力。
#
# 形状（`shapes.md` §2 第 52 行「手写主体」+ 第 62 行「A 族的限定技」）=
# ``ActiveSkill(skill_type=LIMITED, flow=SkillFlow(name="luanwu", steps=(), effect=…))``，
# 样板 = 神周瑜移动版【业炎】（同为"零步流水线 + 全部主体住 effect"）。手写主体的三条
# 理由与【蛊惑】的质疑循环同源：`steps` 是**定长元组**，而"所有其他角色依次"是变长循环；
# 每个座位的询问形态不同（并列最近时先选目标，再开"使用【杀】"的窗）；每步都可能挂起。
#
# **选项 1 用哪扇窗**（Q2 = A）：复用既有的 ``RESPOND`` + ``RespondMode.USE`` 面（借刀
# 那扇窗，`effects/ops.py:resolve_borrowed_sword`），只多一个窗口成因
# ``WindowCause.LUANWU``。理由：① 一手把这一问写成「除非对…使用【杀】，**否则**失去1点
# 体力」（移动版官网，票面 §0.1）⇒ "不使用就失体力"正是 ``Pass`` 的语义；② 引擎的"让
# 别的座位使用一张牌"只有这一扇窗，它同时带**转化技清单**与**提供者候选**（武圣 / 蛊惑
# 在乱武里都能用：`A/flow_use.txt:25`）；③ 若自造 ``SELECT_OPTION`` 的"用牌选项"就丢掉
# 这两条路径（Q2 读法 C，命中 C1/C3）。
#
# **并列最近**（Q3 = A，`A/rule_element.txt:73`：由**被点名的角色自选**）：先问一次
# 「选择距离最近的一名角色」（``SELECT_OPTION`` + ``seat:N``），再开那扇窗
# （``use_targets=(选定者,)``）。候选池 = 最近者 ∩ "对至少一张可用【杀】合法"（现算）；
# 池空 ⇒ 那一问**不出现**，直接开窗（窗口里只剩 ``Pass`` = 失体力，一手明文
# `A/flow_condition.txt:76`：「必须执行失去1点体力」）。
#
# **结算口径**（票面 Q10 ②）：起点 = 贾诩的下家、逆时针（`seats_from`，去掉自己与阵亡者）、
# 每人一次；轮到该座位时**现算**距离与合法性（不是发动时定格）；用的那张【杀】不查次数
# 上限（不在其自己的出牌阶段空闲时间点）但照常记账（``start_use`` 缺省 ``counts=True``，
# 与借刀同口径）；选项 2 = ``LIFE_DECREASE(1)``（无来源，不是伤害）；贾诩在结算中死亡 ⇒
# 结算继续（一手 §2.1 ⑤）。
# ---------------------------------------------------------------------------

LUANWU = hero_skill_id("jiaxu_mobile", "luanwu")
"""贾诩移动版【乱武】的全限定技能 id（A 族限定技）。"""

LUANWU_RESPONSE_CARD = "slash"
"""乱武窗口请求的牌名 = **【杀】族**（``sgs.effects.behaviors.SLASH_FAMILY_KEY`` 的同一取值）。

本模块不许跨子包深层导入 ``sgs.effects.behaviors``，而 ``sgs.effects`` 的公开面没有导出
这个键，故在此登记一份字面量（**判族**站点：它只是"要一张什么牌"的族请求，成员判定
仍在下游 ``satisfies_required``）。`tests/test_card_family_sites.py` 的 allowlist 已登记。
"""

_LUANWU_ORDER_KEY = "luanwu_order"
"""帧私有：本次发动定格的座位序（从贾诩的下家起逆时针、去掉贾诩）。"""

_LUANWU_DONE_KEY = "luanwu_done"
"""帧私有前缀：`luanwu_done:<seat>` = 该座位的**动作**已经落位（在动作**之前**写）。

与【蛊惑】的 ``guohuo_result:<seat>`` 同一姿态：押过子帧（使用【杀】的 USE 帧 / 失体力
的 LIFE_DECREASE 帧）之后重入不重押。**不**在发问之前写——发问挂起时还没有副作用，
重入必须能回到同一个窗口（应答按询问身份由引擎归还，不重问）。
"""

_LUANWU_TARGET_KEY = "luanwu_target"
"""帧私有前缀：`luanwu_target:<seat>` = 该座位选定的额定目标（并列时选完就定格）。"""

_LUANWU_PROVIDERS_KEY = "luanwu_providers"
"""帧私有前缀：`luanwu_providers:<seat>` = 该座位已经用过的提供者 id（**逐座位**分开）。

不能与借刀共用 ``"providers_used"`` 一个键：那一扇窗只有一次询问，而乱武是逐座位各一扇——
共用会让座位 A 用过的【蛊惑】把座位 B 的同一条提供者也过滤掉。
"""

_LUANWU_ASK_TARGET = f"{LUANWU}:target"
"""并列最近时那一问的询问位置（``SELECT_OPTION``；步骤文案键 = ``target``）。"""

_LUANWU_CURRENT_KEY = "luanwu_current"
"""帧私有：当前正在结算的座位（提供者展开续跑时据此取回该座位的目标）。"""


def _luanwu_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：自己的出牌阶段 ∧ 场上有**其他存活角色**（整局已用由 ``_limited_offers`` 挡）。

    "所有其他角色"为空 ⇒ 这条技能没有任何作用对象 ⇒ 不产出候选（`edge-cases.md` 总纪律 1：
    不发没有候选的询问）。没有"出牌阶段限一次"——它是限定技（整局一次），由外层闸负责，
    故这里 ``once_per_phase=False``。
    """
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if not _other_alive_seats(state, ctx.owner):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _luanwu_nearest(state: GameState, seat: int) -> tuple[int, ...]:
    """``seat`` 的「距离最近的**另一名**角色」集合（含并列；只算存活的其他座位）。

    距离读引擎的唯一真源 :func:`sgs.effects.distance`（座位环 + 修正 + 下限 1，规则 §4.1
    L264–L272）；并列 = 同一最小值的全部座位（`A/rule_element.txt:73`：由该角色自选）。
    **现算**：轮到该座位时才求值（结算中有人阵亡 / 距离修正变了都跟着变）。
    """
    others = [player.seat for player in state.players if player.alive and player.seat != seat]
    if not others:
        return ()
    best = min(distance(state, seat, other) for other in others)
    return tuple(other for other in others if distance(state, seat, other) == best)


def _luanwu_legal_targets(
    host: Any, frame: Frame, seat: int, nearest: tuple[int, ...]
) -> tuple[int, ...]:
    """最近者里**对至少一张可用【杀】合法**的那些（Q3 = A 的候选池）。

    只读状态：``respond_candidates`` 是窗口候选的**同一个**生成器（借刀的 auto-b 同一条
    理由）——不记询问、不耗序号、不搬牌。真牌 / 转化【杀】/ 蛊惑产物三种候选都算"可用"；
    载荷由 :meth:`~sgs.engine.Engine.respond_context` 建，与随后那次真询问**同一份**
    （``floor`` / ``providers_used`` 同源，票 03 §4-2）。
    """
    providers_used = tuple(frame.data.get(f"{_LUANWU_PROVIDERS_KEY}:{seat}", ()))
    return tuple(
        candidate
        for candidate in nearest
        if any(
            not isinstance(action, Pass)
            for action in host.respond_candidates(
                seat,
                host.respond_context(
                    frame,
                    seat,
                    cause=WindowCause.LUANWU,
                    required=LUANWU_RESPONSE_CARD,
                    target=seat,
                    mode=RespondMode.USE,
                    use_targets=(candidate,),
                    providers_used=providers_used,
                ),
            )
        )
    )


def _luanwu_effect(host: Any, frame: Frame, answers: FlowAnswers) -> Any:
    """提交点：逐座位二选一（使用一张【杀】 / 失去 1 点体力）。

    帧私有游标（G7）：座位序 ``luanwu_order`` 在**第一次**入场时定格（从贾诩的下家起
    逆时针、去掉贾诩；死者在此后阵亡 ⇒ 轮到时跳过，一手 `A/flow_death.txt:35-39` 的"继续
    结算"）；``luanwu_done:<seat>`` 在**动作之前**落位 ⇒ 子帧（USE / LIFE_DECREASE，都可能
    内联出濒死 / 死亡）出栈后重入不重押。**贾诩死亡不中断**：``source`` 只用来算座位序。

    三处出口（票面 §2 死路检查）：使用【杀】（``UseCard``）、失体力（``Pass``）、以及
    提供者（【蛊惑】的 ``ActivateSkill``，与借刀同一段展开）。选项 1 不可执行时窗口里
    没有牌候选 ⇒ 只剩 ``Pass`` ⇒ 点一下就失体力（一手明文，Q4 = A）。
    """
    del answers
    state = host.state
    owner = int(frame.data["source"])
    timing = Timing.PHASE_PLAY_IDLE
    order = frame.data.get(_LUANWU_ORDER_KEY)
    if order is None:
        order = tuple(
            seat
            for seat in seats_from(state, owner, len(state.players))
            if seat != owner
        )
        frame.data[_LUANWU_ORDER_KEY] = order

    # 提供者（【蛊惑】扣置一张手牌当【杀】）展开中 ⇒ 先续跑它（借刀同一姿态，票 03）。
    control, satisfied, produced = host.advance_provider(frame, timing)
    if control is not None:
        return control
    if satisfied is not None:
        seat = int(frame.data[_LUANWU_CURRENT_KEY])
        if satisfied and produced is not None:
            target = int(frame.data[f"{_LUANWU_TARGET_KEY}:{seat}"])
            frame.data[f"{_LUANWU_DONE_KEY}:{seat}"] = True
            # 票 23：产物由盟友代付时（主公发动【激将】），把**代付者**搬到这次使用帧上
            # ——② 在 USE_ON_USE 里拿到的是使用帧。惰性 import 理由同下面那一处。
            from .lord_request import carry_payer

            use = host.start_use(produced, source=seat, targets=(target,))
            carry_payer(frame, use)
            return "stay"
        # 作废（质疑 / 假牌）⇒ 回到该座位的窗口；该提供者已进 providers_used、不会再出现。

    for seat in order:
        flag = f"{_LUANWU_DONE_KEY}:{seat}"
        if frame.data.get(flag):
            continue
        if not state.player(seat).alive:
            # 轮到它时已阵亡（结算中死亡）⇒ 跳过，规则 L326 / `A/flow_death.txt:35-39`。
            continue
        frame.data[_LUANWU_CURRENT_KEY] = seat
        nearest = _luanwu_nearest(state, seat)
        if not nearest:
            # 全场只剩它一个存活角色：选项 1 连"另一名角色"都没有 ⇒ 直接失体力（不发空窗）。
            frame.data[flag] = True
            host.push_frame(
                FrameKind.LIFE_DECREASE,
                {"target": seat, "source": None, "amount": 1},
                timing=Timing.LIFE_DECREASE_BEFORE,
            )
            return "stay"
        target_key = f"{_LUANWU_TARGET_KEY}:{seat}"
        target = frame.data.get(target_key)
        if target is None:
            legal = _luanwu_legal_targets(host, frame, seat, nearest)
            if len(legal) > 1:
                # 并列最近（且不止一个可执行）⇒ 由**该角色自己**选一名（`A/rule_element.txt:73`）。
                # 并列但只有一名可执行时不再问：单选一问只是多点一次，后果与"唯一最近"同值。
                answer = host.ask_option(
                    frame,
                    seat,
                    timing,
                    skill_id=_LUANWU_ASK_TARGET,
                    options=tuple(_seat_choice(candidate) for candidate in legal),
                    optional=False,
                )
                if host.suspended(answer):
                    return "stay"
                if host.cancelled(answer):
                    # 该座位已阵亡、窗口外 ⇒ 取消不是"最近者选择"：跳过该座位，不派生失体力。
                    frame.data[flag] = True
                    continue
                target = _option_seat(answer)
            elif legal:
                target = legal[0]
            else:
                # 选项 1 不可执行（没有可用【杀】/ 最近者都不合法）：仍要开那扇窗——窗口里
                # 只剩 ``Pass``（= 失体力）。给一个"最近者"只为让候选生成器有目标维度：
                # 全部牌候选都会被 ``check_targets`` 挡掉（`A/flow_condition.txt:76`）。
                target = nearest[0]
            frame.data[target_key] = target
        action = host.ask_respond(
            frame,
            seat,
            timing,
            host.respond_context(
                frame,
                seat,
                cause=WindowCause.LUANWU,
                required=LUANWU_RESPONSE_CARD,
                target=seat,
                mode=RespondMode.USE,
                use_targets=(int(target),),
                providers_used=tuple(
                    frame.data.get(f"{_LUANWU_PROVIDERS_KEY}:{seat}", ())
                ),
            ),
        )
        if host.suspended(action):
            return "stay"
        if host.cancelled(action):
            # 该座位已阵亡、窗口外 ⇒ 取消不是 ``Pass``：跳过它，**不**压失体力帧。
            frame.data[flag] = True
            continue
        if isinstance(action, ActivateSkill):
            # 提供者产物同窗（【蛊惑】扣置一张手牌当【杀】）：与借刀同一段展开，产物由
            # **本窗口**交付（目标 = 这次选定的最近者）。
            frame.data.setdefault(f"{_LUANWU_PROVIDERS_KEY}:{seat}", []).append(
                action.skill_id
            )
            if not host.provider_registered(action.skill_id):
                raise NotImplementedError(
                    f"乱武窗口没有判定式提供者：{action.skill_id!r}（lin-batch2 票 03）"
                )
            # 本窗口**消费**产物（下面自己 `start_use`）⇒ 求助型提供者（票 22 的【激将】）
            # 走交付模式：把盟友选出的那张【杀】交回来，由本窗口按"对最近的座位使用"结算
            # （`provider_deliver`，不是求助窗口里的"代打是真打出"）。键与借刀同一只。
            # 惰性 import：`lord_request` 反向依赖 `catalog`（本模块由 catalog 末尾导入），
            # 模块级 import 会成环（与 `jie_jianying_provider` 同一理由）。
            from .lord_request import LORD_REQUEST_DELIVER_KEY, carry_payer

            frame.data[LORD_REQUEST_DELIVER_KEY] = True
            control, satisfied, produced = host.start_provider(
                frame, action.skill_id, seat, timing, required=LUANWU_RESPONSE_CARD
            )
            if control is not None:
                return control
            if satisfied and produced is not None:
                frame.data[flag] = True
                use = host.start_use(produced, source=seat, targets=(int(target),))
                # 票 23：产物由盟友代付时（主公发动【激将】），把**代付者**搬到这次使用帧上
                # ——② 在 USE_ON_USE 里拿到的是使用帧。没有代付者（真牌 / 转化）⇒ 零动作。
                carry_payer(frame, use)
            return "stay"
        frame.data[flag] = True
        if isinstance(action, UseCard):
            # 使用【杀】：真牌与转化牌同一条交付（`counts=True` 照常记账，Q6 口径）。
            host.start_use(action.card, source=seat, targets=action.targets)
            return "stay"
        # 其余（``Pass``）= 选项 2：**失去 1 点体力**（不是伤害 ⇒ 无来源的 LIFE_DECREASE 帧，
        # 与【蛊惑】的真牌惩罚 / 【强袭】同形）。
        host.push_frame(
            FrameKind.LIFE_DECREASE,
            {"target": seat, "source": None, "amount": 1},
            timing=Timing.LIFE_DECREASE_BEFORE,
        )
        return "stay"
    return None


LUANWU_FLOW = SkillFlow(name="luanwu", steps=(), effect=_luanwu_effect)
"""【乱武】的零步流水线：发动即进提交点（逐座位循环全部住在 ``effect`` 里）。"""

_LUANWU = ActiveSkill(
    "jiaxu_mobile",
    "luanwu",
    _luanwu_offers,
    flow=LUANWU_FLOW,
    skill_type=SkillType.LIMITED,
    requirement=(
        "限定技，出牌阶段，你可以令所有其他角色依次选择一项："
        "1.对距离最近的另一名角色使用一张【杀】；2.失去1点体力"
    ),
    step_requirements={"target": "选择距离最近的一名角色作为【杀】的目标"},
)
"""贾诩移动版【乱武】的完整声明（A 族限定技 + 零步流水线 + 手写逐座位循环）。"""


# ---------------------------------------------------------------------------
# 夏侯霸 ☆【挑衅】（SP武将组1；sp1-xiahouba 票 01/02）
#
#     挑衅　出牌阶段限一次，你可以令一名攻击范围内含你的其他角色选择一项：
#           1.对你使用一张【杀】；2.令你弃置其一张牌。
#
# 用户 2026-12-08 签的四处口径（票 01 §0）：
# - **目标池只看距离 / 规则类**（"其能指定夏侯霸为【杀】的目标"），**不看目标有没有【杀】**
#   ——与【乱武】同一姿态，固定目标从"距离最近"换成"你"（P3）；
# - **目标二选一走响应窗口**：牌候选 = 对夏侯霸使用的【杀】；`Pass` = 选项 2，前端按新成因
#   `TAOXIN` 把按钮写成「令其弃置你的一张牌」（P2）；
# - **弃置面 = 其手牌 + 装备区**，走未知区域弹窗（P4）；没有牌 ⇒ 选项 2 弃 0 张、无事发生；
# - 座位池要求非空才产出候选（`S4`）。
# ---------------------------------------------------------------------------

TAOXIN = hero_skill_id("xiahouba", "taoxin")
"""夏侯霸 ☆【挑衅】的全限定技能 id。"""

JIANGWEI_TAOXIN = hero_skill_id("jiangwei", "taoxin")
"""神话再临-山包·姜维【挑衅】的全限定技能 id（shanbao-jiangwei 票 01）。

牌面与夏侯霸 ☆【挑衅】**逐字相同**（用户 2026-12-08 签"现成的技能：挑衅…直接复用"）⇒
整段段机 / 目标池 / 响应窗口 / `Pass` 语义全部复用，本处只多一条声明、多一个询问位置常量。
两条技能短 id 相同 ⇒ 逐步文案 `_REQUIREMENTS` / `_STEP_REQUIREMENTS` 的 `taoxin` 那一格
两版共用（文案恰好同文）；实现上仍在各自 `ActiveSkill` 上显式写 `requirement=`，避免
"改了一条、另一条跟着变"的隐性耦合。
"""

_ASK_TAOXIN_DISCARD = "hero.xiahouba.taoxin.card"
"""手写询问位置：弃置目标一张牌（`ask_selection` 的询问位置，逐处唯一）。"""

_ASK_JIANGWEI_TAOXIN_DISCARD = "hero.jiangwei.taoxin.card"
"""手写询问位置：姜维【挑衅】选项 2「令你弃置其一张牌」（与夏侯霸那条**逐处唯一**）。

`tests/test_ask_points.py` 的机械闸要求每个 `ask_selection` 的 `owner=` 静态解析到模块级
`_ASK_*` 常量、且常量集合与调用点集合逐项相等 ⇒ 共用段机时必须把位置当**转发形参**
（`ask_owner=`）下传，不能两条技能共用同一个常量。"""

JIE_JIANGWEI_TAOXIN = hero_skill_id("jie_jiangwei", "taoxin")
"""界限突破-山包·界姜维【挑衅】的全限定技能 id（jie-shan-batch 票 03；B 档小改）。

与标版【挑衅】的差异只有两处（用户 2026-12-15 签「同意」）：目标池 = **任意其他角色**；
选项 1 的「若你在其攻击范围内」= **显式攻击范围门**（`targets_within_attack_range`，
不能只靠响应窗口的距离层——`TARGET_RANGE_EXEMPT` 会绕过去）；门假 ⇒ 不开窗、直接走选项 2。
"""

_ASK_JIE_JIANGWEI_TAOXIN_DISCARD = "hero.jie_jiangwei.taoxin.card"
"""手写询问位置：界姜维【挑衅】选项 2「令你弃置其一张牌」（逐处唯一）。"""

_TAOXIN_PROVIDERS = "taoxin_providers"
"""帧私有前缀：这一扇窗口已经用过的提供者 id（与乱武同一套"每提供者只问一次"）。"""

_TAOXIN_PICKED = "taoxin_picked"
"""帧私有：选项 2 已经选定的那张牌（挂起续跑不重问）。"""

_TAOXIN_DONE = "taoxin_done"
"""帧私有：这一次发动的动作已经落位（在动作**之前**写；子帧出栈后重入不重做）。"""


def _taoxin_pool(state: GameState, owner: int) -> tuple[int, ...]:
    """目标池：其他存活角色里，**攻击范围内含夏侯霸**的那些（P3）。

    判据只有"距离 / 攻击范围"这一条（:func:`~sgs.effects.targets_within_attack_range`）：
    **不查目标有没有【杀】**，也**不查夏侯霸自己能不能被【杀】指定**——【空城】/【谦逊】
    这类「不能成为目标」只作用在**选项 1** 的候选上（目标没有合法【杀】可出 ⇒ 响应窗口
    只剩 `Pass` = 选项 2），不把目标移出【挑衅】的目标池（用户 2026-12-08 实机口径：
    "挑衅可选攻击范围内有你的任意目标，不管他能不能对你出杀"）。
    """
    return tuple(
        player.seat
        for player in state.players
        if player.alive
        and player.seat != int(owner)
        and int(owner) in targets_within_attack_range(state, player.seat)
    )


def _taoxin_targets(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[int, ...]:
    """流水线座位步的池（`PickSeats` 的可调用档）。"""
    del frame, answers
    return _taoxin_pool(state, int(owner))


def _jie_taoxin_pool(state: GameState, owner: int) -> tuple[int, ...]:
    """界【挑衅】的目标池：**任意其他角色**（不再按「攻击范围内含你」筛）。

    「若你在其攻击范围内」是**选项 1 的合法性条件**（在 `_jie_jiangwei_taoxin_effect`
    里用 `targets_within_attack_range` 显式判；门假 ⇒ 不开窗、直接走选项 2），不是目标池
    条件 —— 池里不剔「两个选项都无事发生」的座位（G2 玩家可浪费），也不因 空城 / 谦逊 /
    次数已满 排除目标（与标版 P3 同一姿态）。
    """
    return _other_alive_seats(state, int(owner))


def _jie_taoxin_targets(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[int, ...]:
    """界【挑衅】流水线座位步的池（`PickSeats` 的可调用档）。"""
    del frame, answers
    return _jie_taoxin_pool(state, int(owner))


def _taoxin_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选恒一条骨架（出牌阶段限一次）；目标池空 ⇒ 不产出入口。"""
    if not _can_offer(state, ctx):
        return current
    pool = (
        _jie_taoxin_pool
        if ctx.skill_id == JIE_JIANGWEI_TAOXIN
        else _taoxin_pool
    )
    if not pool(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _taoxin_discard(
    host: Any, frame: Any, *, owner: int, target: int, ask_owner: str
) -> Any:
    """选项 2：持有者弃置目标一张牌（手牌 + 装备区；没有牌 ⇒ 无事发生，不发空询问）。

    ``ask_owner`` 是**询问位置常量**的转发形参（`tests/test_ask_points.py` 的唯一约定）：
    夏侯霸 / 姜维两条【挑衅】共用本段机，但各自的询问位置必须逐处唯一。
    """
    state = host.state
    zones = (Zone.HAND, Zone.EQUIP)
    picked = frame.data.get(_TAOXIN_PICKED)
    if picked is None:
        face = host.selection_face(target, zones)
        if not face[1]:
            frame.data[_TAOXIN_DONE] = True
            return None
        answer = host.ask_selection(
            frame,
            owner=ask_owner,
            key=f"taoxin:card:{target}",
            actor=owner,
            timing=Timing.PHASE_PLAY_IDLE,
            spec=SelectionSpec(zones=zones, total=(1, 1), optional=False),
            face=face,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            return None
        picked = tuple(int(card_id) for card_id in answer)
        frame.data[_TAOXIN_PICKED] = picked
    frame.data[_TAOXIN_DONE] = True
    if not picked:
        return None
    control = host.move_in_frame(
        frame,
        state.refs(picked),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=target,
        actor=owner,
    )
    if control == "stay":
        return "stay"
    return None


def _taoxin_effect(
    host: Any, frame: Any, answers: FlowAnswers, *, discard: Any
) -> Any:
    """提交点：目标二选一（使用【杀】 / 让持有者弃其一张牌）。

    与【乱武】同一段窗口展开（真牌 / 转化 / 提供者三种候选；提供者的产物由**本窗口**交付），
    只是固定目标 = 技能持有者、`Pass` = 选项 2（弃一张牌）。帧私有游标 ``_TAOXIN_DONE`` 在动作
    **之前**落位：子帧（USE / MOVE / 提供者窗口）出栈后重入既不重做、也不重复 `start_use`。

    ``discard`` = 选项 2 的落地函数（夏侯霸 / 姜维各一个薄包装）：唯一的差别是**询问位置**
    常量（`tests/test_ask_points.py` 要求逐处唯一），段机本身共用。
    """
    state = host.state
    owner = int(frame.data["source"])
    seats = tuple(int(seat) for seat in (answers.get("seat") or ()))
    if not seats:
        return None
    target = seats[0]
    if frame.data.get(_TAOXIN_DONE):
        return None
    timing = Timing.PHASE_PLAY_IDLE

    # 提供者（【蛊惑】扣置一张手牌当【杀】）展开中 ⇒ 先续跑它（乱武 / 借刀同一姿态）。
    control, satisfied, produced = host.advance_provider(frame, timing)
    if control is not None:
        return control
    if satisfied is not None:
        if satisfied and produced is not None:
            frame.data[_TAOXIN_DONE] = True
            from .lord_request import carry_payer

            use = host.start_use(produced, source=target, targets=(owner,))
            carry_payer(frame, use)
            return "stay"
        # 作废（质疑 / 假牌）⇒ 回到真牌窗口；该提供者已进 providers_used、不会再出现。

    action = host.ask_respond(
        frame,
        target,
        timing,
        host.respond_context(
            frame,
            target,
            cause=WindowCause.TAOXIN,
            required=SLASH_FAMILY_KEY,
            target=target,
            mode=RespondMode.USE,
            use_targets=(owner,),
            providers_used=tuple(frame.data.get(_TAOXIN_PROVIDERS, ())),
        ),
    )
    if host.suspended(action):
        return "stay"
    if host.cancelled(action):
        # 目标已阵亡 / 窗口外 ⇒ 取消不是 Pass：不派生弃牌。
        return None
    if isinstance(action, ActivateSkill):
        frame.data.setdefault(_TAOXIN_PROVIDERS, []).append(action.skill_id)
        if not host.provider_registered(action.skill_id):
            raise NotImplementedError(
                f"挑衅窗口没有判定式提供者：{action.skill_id!r}（与乱武同一段展开）"
            )
        from .lord_request import LORD_REQUEST_DELIVER_KEY, carry_payer

        frame.data[LORD_REQUEST_DELIVER_KEY] = True
        control, satisfied, produced = host.start_provider(
            frame, action.skill_id, target, timing, required=SLASH_FAMILY_KEY
        )
        if control is not None:
            return control
        if satisfied and produced is not None:
            frame.data[_TAOXIN_DONE] = True
            use = host.start_use(produced, source=target, targets=(owner,))
            carry_payer(frame, use)
        return "stay"
    if isinstance(action, UseCard):
        # 使用【杀】：真牌与转化牌同一条交付（`counts=True` 照常记账，与乱武 / 借刀同口径）。
        frame.data[_TAOXIN_DONE] = True
        host.start_use(action.card, source=target, targets=action.targets)
        return "stay"
    # Pass = 选项 2：持有者弃置其一张牌（询问位置按武将分：见两个薄包装）。
    return discard(host, frame, owner=owner, target=target)


def _taoxin_discard_xiahouba(host: Any, frame: Any, *, owner: int, target: int) -> Any:
    """夏侯霸那一份「弃置其一张牌」（询问位置 = ``_ASK_TAOXIN_DISCARD``）。"""
    return _taoxin_discard(
        host, frame, owner=owner, target=target, ask_owner=_ASK_TAOXIN_DISCARD
    )


def _taoxin_discard_jiangwei(host: Any, frame: Any, *, owner: int, target: int) -> Any:
    """姜维那一份「弃置其一张牌」（询问位置 = ``_ASK_JIANGWEI_TAOXIN_DISCARD``）。"""
    return _taoxin_discard(
        host, frame, owner=owner, target=target, ask_owner=_ASK_JIANGWEI_TAOXIN_DISCARD
    )


def _xiahouba_taoxin_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """夏侯霸 ☆【挑衅】的提交点（选项 2 = 弃置其一张牌）。"""
    return _taoxin_effect(host, frame, answers, discard=_taoxin_discard_xiahouba)


def _jiangwei_taoxin_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """姜维【挑衅】的提交点（牌面与夏侯霸逐字相同；选项 2 = 弃置其一张牌）。"""
    return _taoxin_effect(host, frame, answers, discard=_taoxin_discard_jiangwei)


TAOXIN_FLOW = SkillFlow(
    name="taoxin",
    steps=(PickSeats(lo=1, hi=1, pool=_taoxin_targets, key="seat", optional=False),),
    effect=_xiahouba_taoxin_effect,
    once_per_phase=True,
)
"""【挑衅】的一步流水线：选目标 → 目标二选一（段机住 ``effect``）。"""

JIANGWEI_TAOXIN_FLOW = SkillFlow(
    name="jiangwei_taoxin",
    steps=(PickSeats(lo=1, hi=1, pool=_taoxin_targets, key="seat", optional=False),),
    effect=_jiangwei_taoxin_effect,
    once_per_phase=True,
)
"""姜维【挑衅】的一步流水线（与夏侯霸同一步骤 / 同一段机；流程名必须**逐流程唯一**）。"""

_XIAHOUBA_TAOXIN = ActiveSkill(
    "xiahouba",
    "taoxin",
    _taoxin_offers,
    flow=TAOXIN_FLOW,
    requirement="令一名攻击范围内含你的其他角色选择一项",
    step_requirements={
        "seat": "选择一名攻击范围内含你的其他角色",
        "card": "弃置其一张牌",
    },
    # 座位池 = 距离 / 规则类（P3：**不读**目标有没有【杀】）⇒ 清单渲得出，翻预发动。
    preactivated=True,
)
"""夏侯霸 ☆【挑衅】的完整声明（A 族；不翻预发动——座位池读目标的隐藏手牌？不读，
但"有没有可用【杀】"只在窗口里回答，清单渲不出，故按直提态 + 逐步问）。"""

_JIANGWEI_TAOXIN = ActiveSkill(
    "jiangwei",
    "taoxin",
    _taoxin_offers,
    flow=JIANGWEI_TAOXIN_FLOW,
    # 文案与夏侯霸**逐字相同**（牌面同文），但仍显式写一遍：短 id 表按 `taoxin` 索引，
    # 两条技能共用同一格，显式声明免得"改了一条、另一条跟着变"的隐性耦合。
    requirement="令一名攻击范围内含你的其他角色选择一项",
    step_requirements={
        "seat": "选择一名攻击范围内含你的其他角色",
        "card": "弃置其一张牌",
    },
    preactivated=True,
)
"""神话再临-山包·姜维【挑衅】的完整声明（A 族；与夏侯霸 ☆【挑衅】同一份实现）。"""


def _taoxin_discard_jie_jiangwei(host: Any, frame: Any, *, owner: int, target: int) -> Any:
    """界姜维那一份「弃置其一张牌」（询问位置 = ``_ASK_JIE_JIANGWEI_TAOXIN_DISCARD``）。"""
    return _taoxin_discard(
        host,
        frame,
        owner=owner,
        target=target,
        ask_owner=_ASK_JIE_JIANGWEI_TAOXIN_DISCARD,
    )


def _jie_jiangwei_taoxin_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """界【挑衅】的提交点：先过「若你在其攻击范围内」的**显式门**，再过共用段机。

    门 = `int(owner) in targets_within_attack_range(state, target)`（与标版 `_taoxin_pool`
    同一个 helper）：**不能只靠**响应窗口 `check_targets` 的距离层——那一层读
    `ModifierPoint.TARGET_RANGE_EXEMPT`（【天义】/【雄乱】/【立牧】/【武圣】/【谦冲】等），
    带「使用牌无距离限制」的目标在范围外仍会得到【杀】候选，与牌面「若你在其攻击范围内」
    相反。门假 ⇒ **不开窗**、直接走选项 2（唯一合法项 = 直提态，`edge-cases.md` §3.1）；
    门真 ⇒ 交给共用段机照旧开窗（目标没有合法【杀】时只剩 `Pass` = 选项 2，标版先例）。
    """
    state = host.state
    owner = int(frame.data["source"])
    seats = tuple(int(seat) for seat in (answers.get("seat") or ()))
    if seats and not frame.data.get(_TAOXIN_DONE):
        target = seats[0]
        if int(owner) not in targets_within_attack_range(state, target):
            return _taoxin_discard_jie_jiangwei(
                host, frame, owner=owner, target=target
            )
    return _taoxin_effect(
        host, frame, answers, discard=_taoxin_discard_jie_jiangwei
    )


JIE_JIANGWEI_TAOXIN_FLOW = SkillFlow(
    name="jie_jiangwei_taoxin",
    steps=(PickSeats(lo=1, hi=1, pool=_jie_taoxin_targets, key="seat", optional=False),),
    effect=_jie_jiangwei_taoxin_effect,
    once_per_phase=True,
)
"""界【挑衅】的一步流水线：座位池 = 任意其他角色；流程名**逐流程唯一**（`tests/test_ask_points.py`）。"""

_JIE_JIANGWEI_TAOXIN = ActiveSkill(
    "jie_jiangwei",
    "taoxin",
    _taoxin_offers,
    flow=JIE_JIANGWEI_TAOXIN_FLOW,
    requirement="令一名其他角色选择一项",
    step_requirements={
        "seat": "选择一名其他角色",
        "card": "弃置其一张牌",
    },
    preactivated=True,
)
"""界限突破-山包·界姜维【挑衅】的完整声明（A 族；B 档小改：目标池 + 攻击范围门 + 文案）。"""


# ---------------------------------------------------------------------------
# 谋攻篇-能包·谋姜维【挑衅】（蓄力技 4/4；mou-jiangwei 票 01）
#
#     挑衅　蓄力技，（4/4）
#     　①出牌阶段限一次，你可以选择任意名其他角色并消耗等量的“蓄力”点，令这些角色依次
#       选择一项：1.对你使用一张无距离限制的【杀】；2.交给你一张牌。
#     　②当你于弃牌阶段弃置牌后，你获得X点“蓄力”点（X为你此次弃置的牌数）。
#
# 用户 2026-12-08 的 D1 口径（票 01 §硬停）：计数 = 整局累计·人次（D1-1）；「任意名」下限 1
# （D1-2）；目标无杀无牌 ⇒ 跳过该座位（D1-4）；「依次」= 行动顺序（D1-5）；② 只认弃牌步
# （D1-6）。距离豁免走 F1（票 02）的 `RespondContext.distance_exempt` —— 窗口级声明，
# 真牌与转化牌同一条判据。
# ---------------------------------------------------------------------------

MOU_TAOXIN = hero_skill_id("mou_jiangwei", "taoxin")
"""谋姜维【挑衅】的全限定技能 id。"""

MOU_TAOXIN_CHARGE = ChargeDecl(x=4, y=4, cost=1)
"""蓄力技（4/4）：``cost`` 只作"付得起"的最小消耗（账本 L2062 / L2174）。"""

MOU_ZHIZHI = hero_skill_id("mou_jiangwei", "zhiji")
"""谋姜维【志继】的全限定技能 id（觉醒技；声明住 :mod:`sgs.skills.hero_mou_gong_neng`）。"""

_ASK_MOU_TAOXIN_GIVE = "hero.mou_jiangwei.taoxin.give"
"""手写询问位置：被挑衅者「交给你一张牌」（`ask_selection` 的询问位置，逐处唯一）。"""

_MOU_TAOXIN_SEATS = "mou_taoxin_seats"
_MOU_TAOXIN_PAID = "mou_taoxin_paid"
"""帧私有：挑衅的蓄力点已经付过（spend_charge 可能压 CHARGE_SPENT 子帧挂起）。"""
"""帧私有：本次选定的座位（首次进入时定格）。"""

_MOU_TAOXIN_INDEX = "mou_taoxin_index"
"""帧私有：逐座位循环处理到第几个。"""

_MOU_TAOXIN_DONE = "mou_taoxin_done"
"""帧私有：已经结算过的座位（元组）。"""

_MOU_TAOXIN_PICKED = "mou_taoxin_picked"
"""帧私有：选项 2 已经选定要交出的那张牌（挂起续跑不重问）。"""

_MOU_TAOXIN_STAGE = "mou_taoxin_stage"
"""帧私有：逐座位的动作阶段（``{座位: "use" | "given"}``）。

**先落位、再动手**（夏侯霸 ☆【挑衅】的 `_TAOXIN_DONE` 同一条纪律）：`start_use` / 搬牌都会压
子帧，出栈后本段会被**重入**；不认这个阶段位就会把同一张【杀】再打一遍（用户 2026-12-08 实机
报障：挑衅目标能一直出【杀】，出完还能再交牌）。
"""

_MOU_TAOXIN_PROVIDERS = "mou_taoxin_providers"
"""帧私有前缀：这一扇窗口已经用过的提供者 id（与乱武 / 挑衅同一套）。"""


def _mou_taoxin_pool(
    state: GameState, frame: Any = None, owner: int = 0, answers: Any = None
) -> tuple[int, ...]:
    """「其他角色」= 存活且不是持有者（座位序）。

    可调用档的两处消费面签名不同：`PickSeats.pool` 给 ``(state, frame, owner, answers)``，
    候选期 `_mou_taoxin_offers` 只给 ``(state, owner)`` ⇒ 后两个参数留缺省。
    """
    del frame, answers
    return tuple(
        player.seat for player in state.players if player.alive and player.seat != int(owner)
    )


def _mou_taoxin_hi(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> int:
    """座位步的上限：``min(当前蓄力点, 其他存活角色数)``（点数 0 时不会走到这里——候选期已挡）。"""
    del frame, answers
    others = len(_mou_taoxin_pool(state, owner))
    points = int(state.player(int(owner)).charge_points)
    return max(1, min(points, others))


def _mou_taoxin_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选恒一条骨架（出牌阶段限一次）；点数 < 1 / 池空 ⇒ 不产出入口。"""
    if not _can_offer(state, ctx):
        return current
    if int(state.player(ctx.subject).charge_points) < 1:
        return current
    if not _mou_taoxin_pool(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _mou_taoxin_has_cards(state: GameState, seat: int) -> bool:
    """这个座位手里 / 装备区里有没有牌（选项 2「交给你一张牌」付得起吗）。"""
    player = state.player(int(seat))
    return bool(player.hand) or bool(player.equip)


def _mou_taoxin_give(host: Any, frame: Any, *, owner: int, target: int) -> Any:
    """选项 2：目标**交给你**一张牌（其手牌 + 装备区，由目标自己挑）。"""
    state = host.state
    zones = (Zone.HAND, Zone.EQUIP)
    stages = frame.data.setdefault(_MOU_TAOXIN_STAGE, {})
    if stages.get(int(target)) == "given":
        return None
    picked = frame.data.get(_MOU_TAOXIN_PICKED)
    if picked is None:
        # 应答者就是牌的持有者本人（目标自己挑一张交出去）⇒ 牌面对本人可见
        # （`reveal_hand=True`）：前端据此走 own-zone-pick 牌桌直选，不落到提示区的
        # 卡牌选项（用户 2026-12-19 报障：其他武将也在选项区域里给卡牌选项）。
        face = host.selection_face(int(target), zones, reveal_hand=True)
        if not face[1]:
            stages[int(target)] = "given"
            return None
        answer = host.ask_selection(
            frame,
            owner=_ASK_MOU_TAOXIN_GIVE,
            key=f"mou_taoxin:give:{int(target)}",
            actor=int(target),
            timing=Timing.PHASE_PLAY_IDLE,
            spec=SelectionSpec(zones=zones, total=(1, 1), optional=False),
            face=face,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            return None
        picked = tuple(int(card_id) for card_id in answer)
        frame.data[_MOU_TAOXIN_PICKED] = picked
    if not picked:
        stages[int(target)] = "given"
        return None
    stages[int(target)] = "given"
    control = host.move_in_frame(
        frame,
        state.refs(picked),
        to_zone=ZoneRef(Zone.HAND, int(owner)),
        reason=MoveReason.PUT,
        owner=int(target),
        actor=int(target),
    )
    if control == "stay":
        return "stay"
    return None


def _mou_taoxin_seat(
    host: Any, frame: Any, *, owner: int, target: int, timing: Timing
) -> Any:
    """一个座位的二选一：使用一张无距离限制的【杀】（真牌 / 转化 / 提供者）或交出一张牌。

    返回 ``"stay"``（挂起）/ ``None``（这一座位收尾或跳过）。
    """
    state = host.state
    target = int(target)
    stages = frame.data.setdefault(_MOU_TAOXIN_STAGE, {})
    if stages.get(target) in ("use", "given"):
        # 这个座位的动作已经发起过（子帧出栈后的重入）⇒ 不再问、不再动。
        return None
    if not state.player(target).alive:
        return None
    # 提供者（【蛊惑】一类）展开中 ⇒ 先续跑它（乱武 / 挑衅同一姿态）。
    control, satisfied, produced = host.advance_provider(frame, timing)
    if control is not None:
        return control
    if satisfied is not None:
        if satisfied and produced is not None:
            host.start_use(produced, source=target, targets=(owner,))
            return "stay"
    ctx = host.respond_context(
        frame,
        target,
        cause=WindowCause.MOU_TAOXIN,
        required=SLASH_FAMILY_KEY,
        target=owner,
        mode=RespondMode.USE,
        use_targets=(owner,),
        providers_used=tuple(frame.data.get(_MOU_TAOXIN_PROVIDERS, ())),
        # F1（票 02）：这一次被迫的使用**无视距离**——真牌与转化牌同一条判据。
        distance_exempt=True,
    )
    # D1-4：既没有合法【杀】**又**没有牌可交 ⇒ 跳过这个座位（不发没有出路的询问）。
    if not _mou_taoxin_has_cards(state, target):
        if not any(
            isinstance(action, UseCard) for action in host.respond_candidates(target, ctx)
        ):
            return None
    action = host.ask_respond(frame, target, timing, ctx)
    if host.suspended(action):
        return "stay"
    if host.cancelled(action):
        return None
    if isinstance(action, ActivateSkill):
        frame.data.setdefault(_MOU_TAOXIN_PROVIDERS, []).append(action.skill_id)
        if not host.provider_registered(action.skill_id):
            raise NotImplementedError(
                f"谋姜维【挑衅】窗口没有判定式提供者：{action.skill_id!r}"
            )
        from .lord_request import LORD_REQUEST_DELIVER_KEY, carry_payer

        frame.data[LORD_REQUEST_DELIVER_KEY] = True
        control, satisfied, produced = host.start_provider(
            frame, action.skill_id, target, timing, required=SLASH_FAMILY_KEY
        )
        if control is not None:
            return control
        if satisfied and produced is not None:
            stages = frame.data.setdefault(_MOU_TAOXIN_STAGE, {})
            stages[target] = "use"
            use = host.start_use(produced, source=target, targets=(owner,))
            carry_payer(frame, use)
        return "stay"
    if isinstance(action, UseCard):
        stages[target] = "use"
        host.start_use(action.card, source=target, targets=action.targets)
        return "stay"
    # Pass = 选项 2：交给你一张牌。
    return _mou_taoxin_give(host, frame, owner=owner, target=target)


def _mou_taoxin_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：付 N 点蓄力 → 按**行动顺序**逐座位二选一（D1-5）。

    重入纪律：名单 / 已付点数 / 已结算座位都住帧私有；每个座位的子帧出栈后从下一个座位继续。
    """
    state = host.state
    owner = int(frame.data["source"])
    timing = Timing.PHASE_PLAY_IDLE
    seats = frame.data.get(_MOU_TAOXIN_SEATS)
    if seats is None:
        seats = tuple(int(seat) for seat in (answers.get("seat") or ()))
        if not seats:
            return None
        frame.data[_MOU_TAOXIN_SEATS] = seats
    if not frame.data.get(_MOU_TAOXIN_PAID):
        frame.data[_MOU_TAOXIN_PAID] = True
        paid = host.spend_charge(frame, owner, len(seats))
        if paid == "stay":
            return "stay"
        if not paid:
            return None
        # D1-1：整局累计·人次（同一角色被选两次算两次）。
        state.player(owner).taoxin_selected_ever += len(seats)
    seats = tuple(int(seat) for seat in seats)
    index = int(frame.data.get(_MOU_TAOXIN_INDEX, 0))
    while index < len(seats):
        target = seats[index]
        if target in tuple(frame.data.get(_MOU_TAOXIN_DONE, ())):
            index += 1
            continue
        control = _mou_taoxin_seat(host, frame, owner=owner, target=target, timing=timing)
        if control == "stay":
            return "stay"
        frame.data[_MOU_TAOXIN_DONE] = (*frame.data.get(_MOU_TAOXIN_DONE, ()), target)
        frame.data.pop(_MOU_TAOXIN_PICKED, None)
        index += 1
        frame.data[_MOU_TAOXIN_INDEX] = index
    return None


MOU_TAOXIN_FLOW = SkillFlow(
    name="mou_taoxin",
    steps=(
        PickSeats(lo=1, hi=_mou_taoxin_hi, pool=_mou_taoxin_pool, key="seat", optional=False),
    ),
    effect=_mou_taoxin_effect,
    once_per_phase=True,
)
"""【挑衅】① 的一步流水线：选任意名其他角色（上限 = 蓄力点）→ 逐座位二选一。"""


def _mou_taoxin_gain_charge(host: Any, frame: Any) -> Any:
    """② 弃牌阶段弃置牌后：获得 X 点蓄力（X = 本阶段弃置步实际弃置的牌数）。"""
    owner = int(frame.data["skill_owner"])
    amount = int(frame.data.get(QINYIN_HAND_DISCARDS_KEY, 0))
    if amount <= 0:
        return None
    host.gain_charge(frame, owner, amount)
    return None


def _mou_taoxin_discard_phase_condition(host: Any, frame: Any) -> bool:
    """② 的条件：**我的**弃牌阶段 ∧ 本阶段真的弃置过牌（= 帧私有大列表 > 0）。"""
    del host
    owner = frame.data.get("source")
    matched = frame.data.get(MATCH_OWNER_KEY)
    if matched is not None and owner != matched:
        return False
    return int(frame.data.get(QINYIN_HAND_DISCARDS_KEY, 0)) > 0


_MOU_JIANGWEI_TAOXIN = ActiveSkill(
    "mou_jiangwei",
    "taoxin",
    _mou_taoxin_offers,
    flow=MOU_TAOXIN_FLOW,
    charge=MOU_TAOXIN_CHARGE,
    hooks=(
        # ② 是**强制段**（牌面没有「可以」）：弃牌阶段弃置牌后自动获得蓄力点。
        Hook(
            Timing.PHASE_DISCARD_END,
            handler=_mou_taoxin_gain_charge,
            condition=_mou_taoxin_discard_phase_condition,
            forced=True,
            bookkeeping=False,
        ),
    ),
    requirement="选择任意名其他角色并消耗等量的“蓄力”点",
    step_requirements={
        "seat": "选择任意名其他角色（每选一名消耗 1 点“蓄力”点）",
        "give": "交给你一张牌",
    },
    preactivated=True,
)
"""谋姜维【挑衅】：蓄力技（4/4）① 主动 + ② 弃牌阶段回蓄力（强制段）。"""



# ---------------------------------------------------------------------------
# 鲁肃【缔盟】（神话再临·林包·移动版；jushou-lusu 票 02，用户 2026-11-08 签 Q3 / Q5）
#
# 规则原文（用户 `技能.txt` 逐字，口径 = **移动版**）：
#
#     缔盟：出牌阶段限一次，你可以选择两名其他角色并弃置X张牌
#           （X为这两名角色的手牌数之差），令他们交换手牌。
#
# **一手口径**（用户 2026-11-08 给的《规则集》3.8.19「交换」；镜像
# `.scratch/m1-engine-skeleton/research/raw/flow_move.txt:71-72`）：
#
#   「交换双方手牌区里的所有牌的过程为：若双方的手牌区里均有牌，交换的双方**先同时**将
#    自己手牌区里的所有牌**扣置**入处理区，然后**同时**将处理区里原本为对方所拥有的牌
#    扣置入自己的手牌区；若仅有其中一方的手牌区里有牌，则其将自己手牌区里的所有牌扣置入
#    处理区，然后将这些牌扣置入另一方的手牌区。」
#
# **落地口径**（票面 Q3 = A + 父代理按 3.8.19 收窄的那一条；bingshi-shi-lusu 票 04 起
# 「一次交换事件」）：
#
# - 交换**整段交给** :meth:`~sgs.engine.Engine.exchange_hands`（票 04 的通用原语）：双方
#   手牌**同时离开、同时到达**。规则面是**两段**：双方同时扣置入处理区（此刻双方手牌都空，
#   「失去牌后」的钩子在这个局面结算——【连营】因此能发动，用户 2026-12-12 窗口报障）⇒
#   双方同时获得对方的牌（「获得牌后」的钩子在这之后）。旧口径「引擎的 ``MOVE_AFTER`` 是
#   逐次内联派发，故只剩『非同时』这一处近似」**作废**（用户 2026-12-11 Q3；票 04 supersede）。
# - 四步都走 ``move_in_frame(..., silent=True)``：**不落 ``card_move``**，故交换不再有
#   「亮出」事件；记录流里只留一条 ``hand_swap``（谁和谁换了、各几张，没有牌 id / 牌面）。
#   也因此旧的那条理由（「两次失去走 LOSE 是为了命中投影的隐藏掩码」）不再是本技能关心的
#   事——原语的缺省 ``reason`` 仍是 ``LOSE``（扣置），将来别的交换技能也可沿用。
# - 内部四步仍是 ``LOSE`` ×2（进处理区）+ ``PUT`` ×2（进对方手牌）；**不新增**
#   ``MoveReason.SWAP``：那会命中 E2（共享枚举 + 动画分类表 + 不泄露登记表）。
# - **顺序** = :func:`~sgs.state.order_targets`（= 当前回合角色起逆时针 = **鲁肃起逆时针**，
#   正是一手算例「从鲁肃开始按逆时针方向……依次决定是否发动」的次序）——它现在只决定
#   摘要里 ``a`` / ``b`` 的先后与钩子派发的同档次序，不再产生"先失去后失去"的近似。
# - **X = |两名角色的手牌数之差|**，两次选人之后**立刻定格**；一手逐字「X可以为0」⇒
#   X = 0 时弃置段整段不出现、交换照常（`glossary_value.txt:78-85`）。
# - **可用牌数 m < X ⇒ 全部弃置**（`glossary_gamecard.txt:67-69` 逐字）。
#
# **形状** = `shapes.md` §2 第 52 行「手写主体」：两次 ``PickSeats`` 留在流水线，弃置与
# 交换住在 ``effect`` 里（张数是算出来的、X = 0 时那一整段要"消失"，而 ``steps`` 是定长
# 元组、没有"跳过这一步"）。
# ---------------------------------------------------------------------------

DIMENG = hero_skill_id("lu_su_mobile", "dimeng")

_DIMENG_PAIR_KEY = "dimeng_pair"
"""帧私有：``(a, b)`` —— 两名被选中的座位，已按**鲁肃起逆时针**排好。"""

_DIMENG_HANDS_KEY = "dimeng_hands"
"""帧私有：两名角色**交换前**的手牌快照 ``{seat: (card_id, ...)}``（重入不重拍）。"""

_DIMENG_X_KEY = "dimeng_x"
"""帧私有：定格的 X = 两人手牌数之差（本次结算内是常数）。"""

_DIMENG_PICKED_KEY = "dimeng_picked"
"""帧私有：选出的弃置牌（搬牌挂起后重入不重选）。"""

_DIMENG_COST_KEY = "dimeng_cost_done"
"""帧私有：弃置段收尾（X = 0 时代价整段不出现；X > 0 必付）。"""

_DIMENG_DONE_KEY = "dimeng_done"
"""帧私有：整条结算收尾（重入不再做第二遍）。"""

_ASK_DIMENG_DISCARD = "hero.lu_su_mobile.dimeng.cost"
"""手写询问位置：弃置 X 张（鲁肃自己的手牌 + 装备区，由鲁肃自选）。"""


def _dimeng_others(state: GameState, owner: int) -> tuple[int, ...]:
    """「两名**其他**角色」的池：存活且不是鲁肃本人（座位序）。"""
    return tuple(
        player.seat for player in state.players if player.alive and player.seat != owner
    )


def _dimeng_card_count(state: GameState, owner: int) -> int:
    """鲁肃的**牌数** = 手牌 + 装备区（用户 2026-11-29 的裁定口径）。"""
    player = state.player(owner)
    return len(player.hand) + len(player.equip)


def _dimeng_pair_affordable(
    state: GameState, owner: int, first: int, second: int
) -> bool:
    """这一对角色**付得起**吗：``|两人手牌数之差| ≤ 鲁肃的牌数``。

    R1（用户 2026-11-29 裁定）：牌面的「弃置 X 张」是**代价**、不是效果，故付不起的这一对
    **不可选**——三条候选回调共用这一条判据（候选 / 第一名池 / 第二名池，三处都必须收口）。
    """
    gap = abs(len(state.player(first).hand) - len(state.player(second).hand))
    return gap <= _dimeng_card_count(state, owner)


def _dimeng_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：一条骨架（与【离间】/【制衡】同姿态）；门 = 本人 / 出牌阶段 / 本阶段未用 +
    场上**至少两名**其他存活角色 + **至少存在一对付得起**（R1：不存在这样一对 ⇒ 候选阶段
    就不产出，零副作用）。"""
    if not _can_offer(state, ctx):
        return current
    others = _dimeng_others(state, ctx.subject)
    if not any(
        _dimeng_pair_affordable(state, ctx.subject, first, second)
        for index, first in enumerate(others)
        for second in others[index + 1 :]
    ):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _dimeng_first_pool(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """第 1 步的池：两名其他角色里的第一名（存活、不含自己、**存在付得起的第二人**）。"""
    del frame, chosen
    others = _dimeng_others(state, owner)
    return tuple(
        seat
        for seat in others
        if any(
            other != seat and _dimeng_pair_affordable(state, owner, seat, other)
            for other in others
        )
    )


def _dimeng_second_pool(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """第 2 步的池：排掉第 1 步选中的那位（两名必须不同），且**这一对付得起**。

    池依赖前序答案 ⇒ 从 :func:`~sgs.skills.flow._with_answers` 挂上的
    ``frame.data["preactivation_answers"]`` 读（清单渲染与校验器共用的唯一通道）。
    没有前序答案（清单退化 / 尚未选第一名）⇒ **空池**：宁可少给候选也不瞎猜
    （照抄 ``_lijian_victims`` 的姿态）。
    """
    del chosen
    answers = (getattr(frame, "data", {}) or {}).get("preactivation_answers") or {}
    first = answers.get("first") or ()
    if not first:
        return ()
    taken = int(first[0])
    return tuple(
        seat
        for seat in _dimeng_others(state, owner)
        if seat != taken and _dimeng_pair_affordable(state, owner, taken, seat)
    )


def _dimeng_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：定格 X 与手牌快照 → 弃置 X 张（**代价**，必付）→ **一次**交换手牌。

    交换整段交给 :meth:`~sgs.engine.Engine.exchange_hands`（bingshi-shi-lusu 票 04）：
    双方手牌同时离开、同时到达；扣置段与获得段**各派发一次** ``MOVE_AFTER``，记录流只留
    一条 ``hand_swap``（没有牌 id / 牌面）。旧实现自己逐次搬四步、逐次内联派发，已按
    票面 §3.4 整段替换。

    付不起不可发动（R1）：候选三条回调已经挡住 ``|手牌差| > 鲁肃牌数`` 的对；真走到这里
    还付不起，只能说明候选池与效果的口径被改岔了 ⇒ **抛错**（R2：禁止静默退化成"弃光"或
    "一张不弃也交换"）。
    """
    state = host.state
    owner = int(frame.data["source"])

    pair = frame.data.get(_DIMENG_PAIR_KEY)
    if pair is None:
        first = tuple(answers["first"])[0]
        second = tuple(answers["second"])[0]
        # 顺序 = 鲁肃起逆时针（一手算例的次序；`turn_seat` 此刻就是鲁肃）。
        pair = tuple(order_targets(state, (int(first), int(second))))
        frame.data[_DIMENG_PAIR_KEY] = pair
    a, b = int(pair[0]), int(pair[1])

    hands = frame.data.get(_DIMENG_HANDS_KEY)
    if hands is None:
        hands = {a: tuple(state.player(a).hand), b: tuple(state.player(b).hand)}
        frame.data[_DIMENG_HANDS_KEY] = hands
    if _DIMENG_X_KEY not in frame.data:
        frame.data[_DIMENG_X_KEY] = abs(len(hands[a]) - len(hands[b]))
    x = int(frame.data[_DIMENG_X_KEY])

    # ---- 段 1：弃置 X 张（代价；X = 0 ⇒ 整段不出现）-----------------------------------
    if not frame.data.get(_DIMENG_COST_KEY):
        picked = frame.data.get(_DIMENG_PICKED_KEY)
        if picked is None and x > 0:
            # **可付性只在"还没付"的第一次核**：代价已经选定 / 已经搬走之后，重入时
            # ``available`` 必然变小（付出去的那几张不在了）——那不是"付不起"，是"付过了"。
            # 真实形态：只有装备区一枚【白银狮子】、X = 1 时弃掉它，「失去装备后」的回复
            # 体力钩子会让本段挂起，续跑重入到这里（全量门禁 seed=141 撞到）。
            available = _dimeng_card_count(state, owner)
            if available < x:
                raise ValueError(
                    "【缔盟】的代价付不起："
                    f"X = {x} > 鲁肃的牌数 {available}"
                    "（候选期（_dimeng_offers / _dimeng_first_pool / _dimeng_second_pool）"
                    "本应已经挡住这一对）"
                )
            chosen = host.ask_selection(
                frame,
                owner=_ASK_DIMENG_DISCARD,
                key="dimeng:cost",
                actor=owner,
                timing=Timing.PHASE_PLAY_IDLE,
                spec=SelectionSpec(
                    zones=(Zone.HAND, Zone.EQUIP),
                    total=(x, x),
                    optional=False,
                ),
                # 应答的是**自己** ⇒ 牌面直选（不铺左下角面板）。
                build_face=lambda: host.selection_face(
                    owner, (Zone.HAND, Zone.EQUIP), reveal_hand=True
                ),
            )
            if host.suspended(chosen):
                return "stay"
            picked = tuple(chosen or ())
            frame.data[_DIMENG_PICKED_KEY] = picked
        if picked:
            control = _move_by_source(
                host,
                frame,
                tuple(picked),
                to_zone=ZoneRef(Zone.DISCARD),
                owner=owner,
                key="dimeng:cost",
            )
            if control == "stay":
                return "stay"
        frame.data[_DIMENG_COST_KEY] = True

    if frame.data.get(_DIMENG_DONE_KEY):
        return None

    # ---- 段 2：交换 = **一次原子交换**（票 04 的通用原语）---------------------------
    # 扣置段（双方同时进处理区）与获得段（双方同时获得对方的牌）**各派发一次**
    # ``MOVE_AFTER``，记录流只留一条 ``hand_swap``。挂起续跑由 `exchange_hands` 自己的
    # 帧私有进度抵挡，本段不再自己数步数。
    control = host.exchange_hands(frame, a, b, actor=owner)
    if control == "stay":
        return "stay"
    frame.data[_DIMENG_DONE_KEY] = True
    return None


DIMENG_FLOW = SkillFlow(
    name="dimeng",
    steps=(
        PickSeats(lo=1, hi=1, pool=_dimeng_first_pool, optional=False, key="first"),
        PickSeats(lo=1, hi=1, pool=_dimeng_second_pool, optional=False, key="second"),
    ),
    effect=_dimeng_effect,
)
"""【缔盟】的两步流水线：选第一名 → 选第二名（不同）→ 弃置 / 交换住 effect。"""

_DIMENG = ActiveSkill(
    "lu_su_mobile",
    "dimeng",
    _dimeng_offers,
    flow=DIMENG_FLOW,
    preactivated=True,
    requirement=(
        "出牌阶段限一次，你可以选择两名其他角色并弃置X张牌"
        "（X为这两名角色的手牌数之差），令他们交换手牌"
    ),
    step_requirements={
        "first": "选择两名其他角色（第一名）",
        "second": "选择两名其他角色（第二名，不能与第一名相同）",
        # 手写 SELECT_CARDS 的逐步文案：投影先试 ``skill_id`` 冒号后那段（``cost``），
        # 取不到再回落到 ``"card"`` ⇒ 两键都给、同文案（与【刚烈】/【英魂】同一姿态）。
        "cost": "弃置 X 张牌（X 为两名角色的手牌数之差）",
        "card": "弃置 X 张牌（X 为两名角色的手牌数之差）",
    },
)
"""鲁肃移动版【缔盟】的完整声明（A 族 + 两步座位 + 手写主体）。"""


# ---------------------------------------------------------------------------
# 界沮授移动版【渐营】②（yijiang-2014-round2 票 01 / W3；① 见 :mod:`sgs.skills.use_after`）
#
# 牌面（用户 `技能.txt` 逐字；移动版 / OL 官网同值，票面 §0.1）：
#
#     渐营
#       ①当你于你的出牌阶段内使用牌时，若此牌与你本阶段使用的上一张牌点数或花色相同，
#         你可以摸一张牌；
#       ②出牌阶段限一次，你可以将一张牌当任意一张基本牌使用
#         （若你本阶段使用的上一张牌有花色，此牌花色视为与上一张牌花色相同）。
#
# 本段只落 ②（A 族：预发动清单 = 选牌 → 牌名 → 提交点后手写主体）。① 是**同一个技能 id**
# 的钩子，由 :data:`ACTIVE_SKILLS` 里那条声明的 ``hooks=`` 同时带（W6 的
# :attr:`ActiveSkill.hooks`）——**不许**另写第二条同 id 的声明：``CATALOG`` 是字典推导，
# 后者会静默覆盖前者（裁定票 06 的 F2）。
#
# 用户 2026-11-09 签的四条：
#
# - **Q-J4 = A**：花色**改写产物牌面**（``transformed_card(..., suit=上一张的花色)``，颜色
#   由该花色派生、**点数仍继承来源牌** ⇒ 红桃 2 当【杀】是梅花 2，不是梅花 A）；上一张
#   **无花色** ⇒ 传 ``suit=None`` ⇒ 按规则 §16.3 继承来源牌（三小问随 A）；
# - **Q-J5 = A**：牌名闭集 = **本牌堆真有的**基本牌名（108 档 3 种 / 160 档 6 种），
#   **列全 + 此刻用不了的置灰**（先例 = 蛊惑的 ``_guohuo_declaration_table``）；
# - **Q-J6 = A**：产物**被使用**照常触发 ①（``start_use`` 先旋转"上一张牌"再派发
#   ``USE_ON_USE``；产物花色已被视为与上一张相同 ⇒ ① 的条件恒成立）；
# - **Q-J3 = A**：① 与 ② 住进同一条 ``SkillDef``（结构面 = ``hooks`` + ``CANDIDATES``）。
# ---------------------------------------------------------------------------

JIE_JIANYING = hero_skill_id("jie_jushou_mobile", "jianying")
"""界沮授移动版【渐营】的全限定技能 id（① 与 ② 共用这一个 id）。"""

_JIE_JIANYING_PRODUCT_KEY = "jie_jianying_product"
"""帧私有：② 的产物（构造那一刻定格，续跑不重造）。"""

_JIE_JIANYING_USED_KEY = "jie_jianying_used"
"""帧私有：这次发动已经 ``start_use``（USE 帧出栈后派发环重入 SKILL 帧，不重发）。"""


def _jie_jianying_name_table(state: GameState) -> dict[str, str]:
    """② 可声明的牌名：``显示名 → 牌型 id``，**只收本牌堆真有的基本牌**（Q-J5 = A）。

    与【蛊惑】共用"本牌堆真有这种牌"的判据（:func:`_guohuo_declaration_table`），再按
    ``card_category`` 收窄到 ``BASIC``：108 档 = 杀 / 闪 / 桃，160 档 = 再加火杀 / 雷杀 / 酒。
    **不**列牌堆里没有的名字（108 档列【酒】会产出一张牌堆里不存在的虚拟牌）。
    """
    return {
        name: type_id
        for name, type_id in _guohuo_declaration_table(state).items()
        if card_category(state.pack_id, type_id) is Category.BASIC
    }


def _jie_jianying_product(
    state: GameState, source: int, type_id: str, previous: CardRef | None
) -> CardRef:
    """② 的产物：把 ``source`` 这张实体牌转化成 ``type_id``，花色**视为**上一张的花色。

    ``previous`` 是本阶段**已使用**的最后一张牌（② 本身不是一次使用，故读
    ``play_phase_last_card``；见 :func:`_jie_jianying_effect`）。它没有花色 ⇒ 传 ``None``
    ⇒ ``transformed_card`` 走规则 §16.3 的默认（继承来源牌）。只给 ``suit`` ⇒ 颜色由
    :func:`~sgs.data.color_of_suit` 派生，点数仍继承来源牌（用户 Q-J4 的逐字实例）。
    """
    return transformed_card(
        state, (source,), type_id, suit=None if previous is None else previous.suit
    )


def _jie_jianying_previous_card(state: GameState, owner: int) -> CardRef | None:
    """「**本阶段**使用的上一张牌」——只在自己的出牌阶段里可读（与引擎的写点同一判据）。

    "本阶段"要读成**当前这个出牌阶段**，不是座位事实的陈旧值。判据与引擎写
    ``play_phase_last_card`` 的判据**同一个**（:func:`~sgs.effects.is_own_play_phase`：
    ``turn_seat == owner`` ∧ 阶段 = 出牌阶段），故"什么时候写的"与"什么时候读"结构上
    不可能漂移：

    - 是 ⇒ 读 ``play_phase_last_card``（Q-J4 的口径：产物花色视为与上一张牌相同）；
    - 否 ⇒ 本阶段没有"上一张使用牌" ⇒ 返回 ``None``（= 与"上一张无花色"同一支，产物按
      规则 §16.3 继承来源牌）。**不读**上一次自己的出牌阶段留下的陈旧值。

    票 24 之后"否"那一支在生产路径上已经**走不到**（提供者在候选 / 受理两侧都收窄成
    自己的出牌阶段，出牌阶段流水线本来就只在自己的出牌阶段里跑），保留它是因为这条读取
    必须与引擎的写点同判据——它的职责是让**任何**调用点都读不到陈旧值，而不是只服务今天
    的这几个调用点。（票 17 的 Q17-c 即"回合外继承来源牌"那一条已因票 24 作废。）
    """
    if not is_own_play_phase(state, owner):
        return None
    return state.player(owner).play_phase_last_card


def _jie_jianying_name_options(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """牌名弹窗的**全量**闭集（列全；此刻用不了的进 :func:`_jie_jianying_name_disabled`）。"""
    del frame, owner, answers
    return tuple(_jie_jianying_name_table(state))


def _jie_jianying_name_disabled(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """全量闭集里**此刻用不了**的那些（界面置灰；校验器独立拒收，不靠界面挡）。

    按**刚选中的那张源牌** + **当下记着的上一张牌**现算（与 :func:`_jie_jianying_product`
    同一份牌面）：同一份牌名闭集在不同来源牌 / 上一张牌下"能不能用"可以不同（花色被
    视为之后撞【仁王盾】一类颜色读者）。

    "能不能用"读 :func:`~sgs.effects.check_usable` 的**整条**使用前校验（票 18）：时机 /
    次数 / 目标池一起判。旧实现只查目标池，于是本回合【杀】的次数用尽、【酒】已经喝过
    这两类"目标池非空但牌不能再用"的牌名仍显示可用，提交后才失败。
    """
    del frame
    source = _guohuo_selected_card(answers)
    if source is None:  # 前序还没选牌（清单的退化路径）⇒ 没有可置灰的依据
        return ()
    previous = _jie_jianying_previous_card(state, owner)
    return tuple(
        name
        for name, type_id in _jie_jianying_name_table(state).items()
        if not check_usable(
            state, owner, _jie_jianying_product(state, source, type_id, previous)
        )
    )


def _jie_jianying_entry(state: GameState, seat: int) -> bool:
    """清单渲不渲得出：至少有一条"源牌 × 牌名"此刻合法（候选闸与清单同一份判据）。"""
    player = state.player(seat)
    sources = (*player.hand, *player.equip)
    if not sources:
        return False
    table = _jie_jianying_name_table(state)
    previous = _jie_jianying_previous_card(state, seat)
    return any(
        check_usable(
            state, seat, _jie_jianying_product(state, source, type_id, previous)
        )
        for source in sources
        for type_id in table.values()
    )


def _jie_jianying_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """出牌阶段入口：本阶段没用过 ∧ 有源牌 ∧ 至少有一个牌名此刻可用（否则不产候选）。

    已翻预发动 ⇒ 骨架候选不进 ``legal_actions``，可用性只剩预发动清单；但**清单只随候选
    渲染**（`_build_query` 的 ``offered``），故"付得起且至少有一条合法组合"这道闸必须
    落在这里，否则会出现一张点不开的空清单。
    """
    if not _can_offer(state, ctx):
        return current
    if not _jie_jianying_entry(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


@dataclass(frozen=True, slots=True)
class _JieJianyingTargets:
    """② 的产物目标**规则**的一次求值结果（票 18：清单第 3 步与提交后的效果共用）。

    - ``legal``：``check_targets`` 现算的完整合法池（座位序）；
    - ``lo`` / ``hi``：**玩家**要选几个；``0`` = 目标由牌名决定、直接取 ``legal``。

    两者不可折叠：``legal`` 回答"哪些座位合法"，``lo`` 回答"要不要问"。桃 / 酒的目标恒为
    自己（池恰好装得下额定数）⇒ ``lo = 0``，界面不出现第 3 步、执行器直取；【杀】在
    多目标局面里 ``lo = 1``，界面必须选一名、校验器也要求一名。
    """

    legal: tuple[int, ...]
    lo: int
    hi: int


def _jie_jianying_targets(
    state: GameState, owner: int, product: CardRef
) -> _JieJianyingTargets:
    """产物的目标：按**产物牌名**的目标规则定（票面 §1.2 的签字口径）。

    与【蛊惑】段 4 同一套分档（规则一条都不新造，池与目标数都读 ``check_targets`` /
    ``TargetRule.target_count``）：

    - 额定 0 个 / 空池 ⇒ 没有目标（``legal = ()``，``lo = 0``）；
    - 池恰好装得下额定数 ⇒ **全取**（【桃】/【酒】落回自己，2 人局的【杀】直接指向对手）
      ⇒ ``lo = 0``，第 3 步不存在；
    - 池比额定数大 ⇒ 玩家在池里选 ``count`` 个（【杀】家族 = 1）⇒ ``lo = hi = count``，
      第 3 步存在。

    **一处求值**：清单第 3 步的 ``pool`` / ``lo`` / ``hi`` 三个可调用档与提交后的效果都调
    本函数，故"界面要求选几个"与"效果读几个"不可能各说一套。
    """
    pool = check_targets(state, owner, product)
    count = behavior_for(product).target_rule.target_count(len(pool))
    if count <= 0:  # 额定 0 个目标（【闪】一类）
        return _JieJianyingTargets(legal=(), lo=0, hi=0)
    if count >= len(pool):  # 池恰好装得下额定数 ⇒ 全取，不问
        return _JieJianyingTargets(legal=tuple(pool), lo=0, hi=0)
    return _JieJianyingTargets(legal=tuple(pool), lo=count, hi=count)


def _jie_jianying_target_product(
    state: GameState, owner: int, answers: FlowAnswers
) -> CardRef | None:
    """清单第 3 步的前序答案（源牌 ＋ 牌名）→ 产物；还没有／写错 ⇒ ``None``。

    清单渲染、校验器与效果都从**前序答案**重造产物（与 :func:`_jie_jianying_name_disabled`
    同一份构造），故第 3 步的池永远按"玩家刚选的那两张"算，不读第二份状态。
    """
    source = _guohuo_selected_card(answers)
    declared = answers.get("name")
    if source is None or not declared:
        return None
    type_id = _jie_jianying_name_table(state).get(str(declared))
    if type_id is None:
        return None
    return _jie_jianying_product(
        state, source, type_id, _jie_jianying_previous_card(state, owner)
    )


_JIE_JIANYING_PLAN_KEY = "jie_jianying_target_plan"
"""帧私有缓存键：**这一次渲染 / 这一次执行**的 :class:`_JieJianyingTargets`。

三个读取方（``lo`` / ``hi`` / ``pool``）在一次清单渲染里各自被喂同一个帧替身
（``_with_answers`` 的产物），故缓存落在帧私有 ``data`` 上就自然"一次求值、三处共用"。
不新增协议字段、不进记录流（帧载荷不进帧记录）。
"""


def _jie_jianying_plan_from_frame(
    state: GameState, frame: Any, owner: int
) -> _JieJianyingTargets | None:
    """帧上前序答案（``preactivation_answers`` 通道）→ 目标计划；答案还不全 ⇒ ``None``。

    **一次求值三处共用**（评审 Fix 5）：计划由"重造产物 + ``check_targets``"得到，不便宜；
    而清单渲染同一个前序组合要问三次（``pool`` / ``lo`` / ``hi``）。故按帧私有键缓存，
    命中条件是**同一份答案对象**（``is``，不是相等）——``run_flow`` 每次重入都新写一份
    ``preactivation_answers``，执行器那条因此每次重入仍按活状态重算，与缓存前逐字节一致；
    同一次渲染里的三次读取共用同一份答案，只算一次。
    """
    data = getattr(frame, "data", None)
    if not isinstance(data, dict):  # 防线：没有可写帧载荷的替身 ⇒ 不缓存，照旧现算
        data = None
    answers = (data or {}).get("preactivation_answers") or {}
    cached = (data or {}).get(_JIE_JIANYING_PLAN_KEY)
    if cached is not None and cached[0] is answers:
        return cached[1]
    product = _jie_jianying_target_product(state, owner, answers)
    plan = None if product is None else _jie_jianying_targets(state, owner, product)
    if data is not None:
        data[_JIE_JIANYING_PLAN_KEY] = (answers, plan)
    return plan


def _jie_jianying_target_pool(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """第 3 步的候选：产物**有得选**时给完整合法池；目标由牌名决定 ⇒ 空池（自动跳过）。"""
    del chosen
    plan = _jie_jianying_plan_from_frame(state, frame, owner)
    return () if plan is None or plan.lo == 0 else plan.legal


def _jie_jianying_target_lo(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> int:
    """第 3 步至少要选几个（0 = 由牌名决定，不出现这一步；见 :class:`_JieJianyingTargets`）。"""
    del answers
    plan = _jie_jianying_plan_from_frame(state, frame, owner)
    return 0 if plan is None else plan.lo


def _jie_jianying_target_hi(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> int:
    """第 3 步最多选几个（与 :func:`_jie_jianying_target_lo` 同一份计划）。"""
    del answers
    plan = _jie_jianying_plan_from_frame(state, frame, owner)
    return 0 if plan is None else plan.hi


def _jie_jianying_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：按来源牌 + 上一张牌的花色造产物，然后 ``start_use`` 它（段 8 的样板）。

    目标读**第 3 步的答案**（票 18）：``lo > 0`` ⇒ 玩家选的那几个座位；``lo == 0`` ⇒ 目标
    由牌名决定，直取 :func:`_jie_jianying_targets` 的 ``legal``（【桃】/【酒】自己）。

    重入纪律：产物与"已使用"各有一个帧私有游标——``start_use`` 压整条使用链（目标响应
    还会再挂起），USE 帧出栈后派发环从头重入本函数；没有 ``_JIE_JIANYING_USED_KEY`` 就会把
    同一张产物使用两遍。第 3 步的答案从复合动作（预填缓存）里重建，故重入不重问。
    """
    state = host.state
    owner = int(frame.data["source"])
    if _JIE_JIANYING_PRODUCT_KEY not in frame.data:
        table = _jie_jianying_name_table(state)
        declared = str(answers["name"])
        type_id = table.get(declared)
        if type_id is None:  # 校验器已按同一份闭集拦过；走到这里就是声明写错了
            raise ValueError(f"【渐营】声明的牌名 {declared!r} 不在本牌堆的基本牌里")
        source = _guohuo_selected_card(answers)
        if source is None:  # 第一步是必答（lo = 1），缺它就是声明写错了
            raise ValueError("【渐营】的预发动没有带出那张源牌")
        frame.data[_JIE_JIANYING_PRODUCT_KEY] = _jie_jianying_product(
            state, source, type_id, _jie_jianying_previous_card(state, owner)
        )
    if frame.data.get(_JIE_JIANYING_USED_KEY):
        return None
    product = frame.data[_JIE_JIANYING_PRODUCT_KEY]
    plan = _jie_jianying_targets(state, owner, product)
    if plan.lo:
        targets = tuple(int(seat) for seat in answers.get("seat") or ())
        if len(targets) != plan.lo:  # 校验器已拦过；缺它就是声明写错了
            raise ValueError(
                f"【渐营】第 3 步要选 {plan.lo} 个目标，复合动作给了 {list(targets)}"
            )
    else:
        targets = plan.legal
    frame.data[_JIE_JIANYING_USED_KEY] = True
    host.start_use(
        product,
        source=owner,
        targets=targets,
        use_timing=Timing.PHASE_PLAY_IDLE,
    )
    return "stay"


# ---------------------------------------------------------------------------
# ② 的**提供者分支**（yijiang-2014-round2 票 17 / P8；票 24 把范围收回牌面口径）
#
# 牌面 ② 逐字（`tools/sgs_web/descriptions.json` → `hero.jie_jushou_mobile.jianying`）：
#
#     ②**出牌阶段限一次**，你可以将一张牌当任意一张基本牌**使用**
#
# 票 17 把它接成"任何要牌窗口都能参与的提供者"，于是**回合外也能转化**——范围放大了。
# 票 24 / Q1（票 24 §4，用户逐字「Q1没有问题，就按照使用来」）把准入条件收成两条，
# 两条都只是把实现放回牌面，**不新增读法**：
#
# 1. **只有持有者自己的出牌阶段**（``turn_seat == owner`` ∧ 阶段 = 出牌阶段，判据 =
#    :func:`~sgs.effects.is_own_play_phase`）才提供、才受理。同一个谓词读**三处**：候选
#    （:func:`_jie_jianying_provider_payable`）、受理（:func:`jie_jianying_provider`）、
#    额度位（``_USED``）——不写第二份条件。
# 2. **只参加「使用」窗口**：牌面的动词是「使用」，故声明只留 ``peach``（濒死求桃 = 使用
#    【桃】）。打出侧的窗口（【闪】步 / 南蛮 / 万箭 / 决斗 / 护驾·激将）与"别人的回合里的
#    使用"（借刀 / 乱武）都不在其中。见 :data:`JIE_JIANYING_PROVIDER_WINDOWS` 的注释。
#
# **票 17 的 Q17-b / Q17-c 因票 24 作废**（它们讨论"回合外怎么发动"，而票 24 的结论是
# "回合外根本不能发动"）：额度位现在只在自己的出牌阶段里读写，产物花色也只在同一个阶段里
# 现算。两条的载体断言已随条文删除（见票 17 `## Answer` 末尾的指针）。
#
# **不手抄**（票 16 的纪律）：候选追加 = :meth:`ProviderWindows.offers`（本段只给"付得起"
# 谓词），受理 / 产物交接 = `lord_request` 的 ``provider_required`` / ``provider_deliver`` /
# ``provider_give_up``；**不**自己 ``start_use``——使用 / 打出 / 回复 / 打向 Bn 由窗口决定。
# ---------------------------------------------------------------------------

_ASK_JIE_JIANYING_CARD = "hero.jie_jushou_mobile.jianying.card"
"""手写询问位置（票 22）：窗口里的"选哪张源牌"。

出牌阶段那一问由 :data:`JIE_JIANYING_FLOW` 的 `PickCards` 承担（预发动把这一步画进清单）；
窗口没有清单，故这一侧手写——实现与【蛊惑】段 1 共用 :func:`_pick_window_source_card`
（只差区域：这里手牌 ∪ 装备区）。
"""


def _jie_jianying_window_name(state: GameState, required: str) -> str | None:
    """窗口**定死**的牌名：``required`` 必须真是本牌堆有的**基本牌**（Q-J5 的闭集）。

    窗口里牌名由窗口给（候选期 ``ctx.respond_required``、受理期 ``PROVIDER_REQUIRED_KEY``），
    ② 不再问牌名——但产物仍必须落在"本牌堆真有的基本牌"这道闭集里：不在（【无懈可击】
    一类非基本牌、或 108 档的【酒】）⇒ 这次不参与，候选期就不该出现。

    **判据是牌名闸门** :func:`~sgs.effects.satisfies_required`（产物按**纯虚拟牌**试闸，
    与【蛊惑】的窗口牌名表 :func:`_guohuo_response_names` 同一份实现）：它回答"这张牌能
    不能充当这次响应"，是"什么牌能当什么牌"的**唯一**判据——旧实现在这里另写一份
    ``type_id == required``，等于把闸门抄了第二遍，`catalog.py` 登记表里【杀】族的放宽
    （火 / 雷【杀】同族）也因此在这条路上永远不生效。

    产物牌名仍**取窗口点名的那一张**（票 17 §2：「窗口里牌名已被窗口定死」）：同族里恰好
    有它就优先，没有才退到同族的第一张（今日牌堆不会出现"有火杀没有杀"，这一档只是让
    族放宽真的可达）。⇒ 160 档的【杀】窗口产出的仍是【杀】，不是火 / 雷【杀】；族放宽
    决定的是**这道闸放不放行**，不是产物牌名。
    """
    matches = [
        type_id
        for type_id in _jie_jianying_name_table(state).values()
        if satisfies_required(pure_virtual_card(state, type_id), required)
    ]
    if not matches:
        return None
    return required if required in matches else matches[0]


def _jie_jianying_provider_payable(
    state: GameState, ctx: ModifierContext, required: str
) -> bool:
    """② 在窗口里"付得起"：两条牌面事实 + 一条额度事实（票 24 起**回合外一律不付**）。

    1. **票 24（票面「出牌阶段限一次」）**：只有持有者**自己的出牌阶段**才付得起
       （:func:`~sgs.effects.is_own_play_phase`）——别人的回合、别人造成的濒死、自己的
       判定 / 摸牌 / 弃牌 / 结束阶段都不提供候选；
    2. **额度**：自己的出牌阶段里本阶段发动过 ⇒ 不付得起（``_USED`` 阶段位；票 17 的
       Q17-b 在"只数自己出牌阶段内的发动"这一点上仍然成立）；
    3. 窗口要的牌名能由 ② 产出（:func:`_jie_jianying_window_name`；闭集见 Q-J5）；
    4. 有源牌（手牌 ∪ 装备区——牌面写"一张牌"，无区域限定）。

    **不再有**"USE 类窗口的目标可达性"那一条（票 17 写的 ``forced_use_targets``）：
    它只服务借刀 / 乱武两扇 ``RespondMode.USE`` 的窗口，而 Q1 把声明收窄成 ``peach`` 之后
    那两扇窗口本来就不再参与（它们只在**别人的回合**里出现，第 1 条也挡）。删掉它而不是
    留着，免得"走不到的读法"继续冒充承重断言（真要重新接回借刀 / 乱武时必须补回来）。
    """
    owner = ctx.subject
    if not is_own_play_phase(state, owner):
        return False
    if _phase_flags(state, owner, ctx.skill_id) & _USED:
        return False
    if _jie_jianying_window_name(state, required) is None:
        return False
    player = state.player(owner)
    return bool(player.hand or player.equip)


JIE_JIANYING_PROVIDER_WINDOWS = ProviderWindows(
    # 语境键——`ProviderWindows` **只按语境收窄**（`ModifierContext` 不带窗口成因），
    # 故"只参加使用窗口"这一条**只能**用声明的 key 表达（票 24 / Q1 = 使用）。
    #
    # 只留 ``peach``：濒死求桃就是**使用**一张【桃】（票面的动词）。
    # 「出牌阶段限一次」那一半不在这里，而在 ``can_pay`` 的 ``is_own_play_phase``。
    #
    # **刻意不声明**（不是漏写；改之前先读这段）：
    # - ``dodge``（真【杀】的【闪】步 / 万箭齐发 / 护驾）：**打出**侧的响应；
    # - ``arrow_barrage`` / ``barbarian_invasion`` / ``duel``：``RespondMode.PLAY`` 的打出窗口；
    # - ``borrowed_sword`` / ``luanwu``：``RespondMode.USE``，确实是「使用」，但它们**只**
    #   发生在**别人的回合**里（借刀由别人使用、乱武是贾诩的出牌阶段）⇒ 已经由
    #   ``is_own_play_phase`` 全挡 ⇒ 声明它们只会多一条走不到的读法。将来若有规则让这两扇
    #   窗口能长在持有者自己的出牌阶段里，**加回 key 的同时**要把"产物够不够得着 Bn"的判据
    #   （``forced_use_targets``）一并写回 ``can_pay``。
    #
    # 未声明：``nullify``（② 的产物是基本牌，``can_pay`` 恒假）、``rejudge``（登记表"登记但
    # 排除"）；``lord_request.*`` 两个键**构造期就会被拒**（求助子窗口只收 ``PlayCard``，没有
    # 受理面）——且求助窗口只长在求助者的回合里（回合外），``can_pay`` 第 1 条也挡。
    keys=("peach",),
    can_pay=_jie_jianying_provider_payable,
)
"""② 的**提供者窗口声明**（票 16 的登记表）：候选追加因此只有一处实现。

票 24 / Q1（票 24 §4，用户逐字「Q1没有问题，就按照使用来」）把声明收窄成**使用**一档：
``peach``（濒死求桃）。"自己的出牌阶段"那一条是候选与受理**两侧**共读的
:func:`~sgs.effects.is_own_play_phase`，不是第二个条件。
"""


def jie_jianying_provider(host: Any, frame: Any, actor: int, timing: Timing) -> Control:
    """提供者受理：窗口点【渐营】⇒ **选一张源牌** ⇒ 造产物交给窗口。

    与出牌阶段入口是**同一条声明**的两条路（与【蛊惑】同姿态）：

    0. **票 24 的受理侧闸**：不在**自己的出牌阶段**内 ⇒ ``provider_give_up``（这次响应没
       发生：零副作用、**不问源牌**）。候选侧（:func:`_jie_jianying_provider_payable`）
       挡的是"看得见的候选"；受理侧挡的是"被派发到"——``Engine.start_provider`` 不看候选，
       它是"不在候选里也能提交"的那道缝。两侧读**同一个**
       :func:`~sgs.effects.is_own_play_phase`，不是第二份条件；
    1. **牌名由窗口定死**（:func:`~sgs.skills.lord_request.provider_required`）⇒ 不再问
       牌名，故只剩"选哪张源牌"一步（出牌阶段那份清单是两步）；
    2. **产物交给窗口**：写 ``provider_deliver``（``satisfied=True`` + 产物牌），**不**自己
       ``start_use``——使用 / 打出 / 求桃的回复结算 / 打向 Bn 由窗口按自己那一份规则决定
       （票 16 的"产物交给窗口"契约）；
    3. **额度**：产物交付后落 ``_USED`` 阶段位（与出牌阶段入口同一个位）。票 24 之后这条
       路径只可能发生在自己的出牌阶段里，故不再有"回合外不落"那一支（Q17-b 已作废）；
    4. **产物牌面**走 :func:`_jie_jianying_previous_card`——同一个自己的出牌阶段里读
       "本阶段上一张牌"的花色（Q17-c 的"回合外继承来源牌"那一支已随票 24 作废）。

    重入纪律（`CODING_STANDARDS.md` §3）：这一步只有一次询问（``ask_selection`` 帧内缓存
    答案），重入时按同一份答案重造产物——``transformed_card`` 是纯函数、``_mark_phase``
    是幂等 OR 位，故重复走一遍不产生第二个副作用。
    """
    # 惰性 import：`lord_request` 反向依赖 `catalog`（本模块由 catalog 末尾导入），
    # 模块级 import 会成环（与 `guohuo_provider` 同一理由）。
    from .lord_request import provider_deliver, provider_give_up, provider_required

    required = provider_required(frame)
    state = host.state
    if not is_own_play_phase(state, actor):  # 票 24：受理侧与候选侧同一个判据
        provider_give_up(frame)
        return None
    type_id = _jie_jianying_window_name(state, required)
    if type_id is None:  # 候选期已按同一份闭集挡过；走到这里就是窗口写错了
        provider_give_up(frame)
        return None
    picked = _pick_window_source_card(
        host,
        frame,
        actor,
        timing,
        ask_owner=_ASK_JIE_JIANYING_CARD,
        key="jie_jianying:card",
        zones=(Zone.HAND, Zone.EQUIP),
    )
    if host.suspended(picked):
        return "stay"
    if picked is None:  # 一张源牌都没有：这次响应没发生（零副作用，窗口照常继续问真牌）
        provider_give_up(frame)
        return None
    product = _jie_jianying_product(
        state, picked, type_id, _jie_jianying_previous_card(state, actor)
    )
    provider_deliver(frame, product)
    _mark_phase(state, actor, JIE_JIANYING, _USED)
    return None


JIE_JIANYING_FLOW = SkillFlow(
    name="jie_jianying",
    steps=(
        # 步 1：把哪张牌当（手牌 ∪ 装备区，**恰好一张**：牌面写「一张牌」、无区域限定）。
        PickCards(zones=(Zone.HAND, Zone.EQUIP), lo=1, hi=1, key="card"),
        # 步 2：当哪一张基本牌。闭集 = 本牌堆真有的基本牌名（列全）；此刻**用不了**的置灰
        # （次数 / 时机 / 目标池一起判，票 18）。
        PickOption(
            options=_jie_jianying_name_options,
            disabled=_jie_jianying_name_disabled,
            optional=False,
            key="name",
        ),
        # 步 3（票 18）：目标。个数与池都由产物的目标规则给定 ⇒ lo / hi 是可调用档：
        # 目标由牌名决定（0 个 / 池恰好装得下）时 lo = hi = 0，这一步**不进清单**
        # （`manifest` 按"所有行都没有可选目标"整条省掉；行内 `max = 0` 由界面自动跳过）。
        PickSeats(
            lo=_jie_jianying_target_lo,
            hi=_jie_jianying_target_hi,
            pool=_jie_jianying_target_pool,
            optional=False,
            key="seat",
        ),
    ),
    effect=_jie_jianying_effect,
    # 「出牌阶段限一次」⇒ 落 ``_USED`` 阶段位（与界【慎行】同一条机制）。
    once_per_phase=True,
)
"""【渐营】② 的**三步**流水线：选一张自己的牌 → 选当作哪一张基本牌 → 选目标 → 提交主体。

流水线名带武将前缀（``jie_jianying``）：``SkillFlow.name`` 必须两两唯一（`test_ask_points`），
而 ① 复用的是 OL 沮授那一份 ``JIANYING_FLOW``（``name = "jianying"``，同一对象、不新增名字）。

第 3 步在**目标由牌名决定**时整条消失（【桃】/【酒】；2 人局的【杀】也是），故"三步"是按
牌名可变的清单——票 17 的窗口分支**只有一步**（牌名由窗口定死、目标在窗口上），两条路各
自的清单形状由语境决定，规则求值仍是这一处（:func:`_jie_jianying_targets`）。
"""

_JIE_JIANYING = ActiveSkill(
    "jie_jushou_mobile",
    "jianying",
    _jie_jianying_offers,
    flow=JIE_JIANYING_FLOW,
    preactivated=True,
    # ①（钩子）与 ②（A 族流水线）住在**同一条**声明里（W6 的 F2）：两族各产一条同 id 的
    # ``SkillDef`` 会在 ``CATALOG`` 的字典推导里被后者静默覆盖。
    hooks=(
        Hook(Timing.USE_ON_USE, condition=_jianying_condition, flow=JIANYING_FLOW),
    ),
    # ② 的**提供者分支**（票 17）：窗口里"需要一张基本牌"时追加一条裸 `ActivateSkill`
    # ——候选追加只有 `ProviderWindows.offers` 这一份实现；受理见 `jie_jianying_provider`。
    extra_modifiers=(
        Modifier(
            ModifierPoint.CANDIDATES, JIE_JIANYING_PROVIDER_WINDOWS.offers
        ),
    ),
    # A4：与 OL 沮授【渐营】同短 id 但牌面不同（界版多 ②、且 ① 多「你的」）⇒ 界版全文写在
    # **声明级覆盖**上，不动 ``_REQUIREMENTS["jianying"]`` 那一行。
    requirement=(
        "当你于你的出牌阶段内使用牌时，若此牌与你本阶段使用的上一张牌点数或花色相同，"
        "你可以摸一张牌；出牌阶段限一次，你可以将一张牌当任意一张基本牌使用"
        "（若你本阶段使用的上一张牌有花色，此牌花色视为与上一张牌花色相同）"
    ),
    step_requirements={
        "card": "选择一张牌（手牌 / 装备区）",
        "name": "选择当作哪一张基本牌使用（此刻用不了的名字置灰、不可选）",
        "seat": "选择这张牌的目标（目标由牌名决定时不出现这一步）",
    },
    # ② 的**提供者档** = 第 2 档（票 04 §3 / Q16 / Q17）：它是转化类提供者（载体 = 武将牌，
    # 产物 = 转化牌）⇒ 与真牌同档。不写覆盖位时它按载体算成武将档 0，会在需要牌窗口里
    # 抢在装备档 / 真牌之前单独上脸。
    need_card_tier=2,
    # skill-display 票 04：座位常驻标签「渐营 + 本阶段上一张使用牌的点数 / 花色」。与 OL
    # 沮授那一条**同一个登记构造器**（读法逐字相同），声明面各自挂一次。
    badge=BadgeKind.WINDOW,
)
"""界沮授移动版【渐营】的完整声明（① 的钩子 + ② 的预发动清单，同一个技能 id）。"""


# ---------------------------------------------------------------------------
# SP庞统【过论】（sp5-pangtong-liuqi 票 01；用户 2026-11-12 一次签）
#
#     过论
#       出牌阶段限一次，你可以展示一名其他角色的一张手牌，然后你可以用你的一张牌交换
#       此牌。若如此做，交换前点数小的一方摸一张牌。
#
# 三段的落点（票 01 §1.5 的询问剧本）：
#
# - **挑哪张手牌** = 庞统**盲挑**（Q3 = 对）：牌面主语是「你」，本仓对"选他人手牌里的一张"
#   的既有读法就是**隐藏槽**（账本 L951：拆 / 顺 / 反馈同一选取面）⇒ ``PickCards`` 的
#   ``face`` 指向目标、``reveal_hand=False``；
# - **展示** = 挑中后一条 ``card_reveal``（公开事实、牌不动；样板 = 【火攻】，账本 L908）；
# - **换不换** = 展示**之后**的一问（"你可以" ⇒ 必含放弃出口，账本 L1006）；住 ``effect``
#   里手写（放 flow 第 3 步会让 ``Pass`` **取消整条流水线**，连展示一起没了——票 01 Q6）；
# - **交换** = 经处理区的两次 ``LOSE`` + 两次 ``PUT``，两张都进**手牌**、不新增
#   ``MoveReason.SWAP``（账本 L1096 缔盟的逐字口径；Q4 = 对）；
# - **比点** = 交换**前**把两张牌的点数定格进帧私有（牌面写「交换前」）；点数相同 / 任一张
#   无点数 ⇒ **无人摸**（"小的"要求严格小于；无点数按账本 L1086 fail-closed；Q5 = 对）。
# ---------------------------------------------------------------------------

GUOLUN = hero_skill_id("pangtong_sp", "guolun")
"""SP庞统【过论】的全限定技能 id。"""

_GUOLUN_REVEALED = "guolun_revealed"
"""帧私有：展示过的那张（目标的手牌）——重入不重复展示。"""

_GUOLUN_ASKED = "guolun_asked"
"""帧私有：交换那一问已经问过（含"没有可换的牌 ⇒ 不问"这一档）。"""

_GUOLUN_PICKED = "guolun_picked"
"""帧私有：自己选中用来交换的那张（空元组 = 放弃）。"""

_GUOLUN_RANKS = "guolun_ranks"
"""帧私有：**交换前**定格的两张点数 ``(我的, 对方的)``。"""

_GUOLUN_MOVED = "guolun_moved"
"""帧私有：交换的四步里已经搬完几步（每一步都可能内联挂起）。"""

_GUOLUN_DRAWN = "guolun_drawn"
"""帧私有：比点摸牌已经做过（重入不重摸）。"""

_ASK_GUOLUN_EXCHANGE = "guolun:exchange"


def _guolun_targets(
    state: GameState, frame: Any, owner: int, answers: Any
) -> tuple[int, ...]:
    """「一名其他角色」且**有手牌**（展示的前提；没手牌的不进池，G1）。"""
    del frame, answers
    return tuple(
        player.seat
        for player in state.players
        if player.alive and player.seat != owner and player.hand
    )


def _guolun_face(state: GameState, frame: Any, owner: int, answers: Any) -> int:
    """第 2 步的选择面 = 第 1 步选中的那名角色（盲挑他的**手牌**）。"""
    del state, frame, owner
    return int(answers["seat"][0])


def _guolun_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选恒一条骨架（出牌阶段限一次）；没有"其他 + 有手牌"的座位 ⇒ 不产出。"""
    if not _can_offer(state, ctx):
        return current
    if not _guolun_targets(state, None, ctx.subject, ()):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _guolun_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：展示 → 可选交换 → 过处理区交换 → 交换前的点数小的那一方摸一张。"""
    state = host.state
    owner = int(frame.data["source"])
    target = _guolun_face(state, frame, owner, answers)

    # ---- 段 1：展示（一次）---------------------------------------------------------
    if _GUOLUN_REVEALED not in frame.data:
        picked = tuple(int(card) for card in answers["card"])
        if not picked:
            return None
        frame.data[_GUOLUN_REVEALED] = picked[0]
        host.reveal_card(frame, target, state.card(picked[0]))
    their_card = int(frame.data[_GUOLUN_REVEALED])

    # ---- 段 2：可选交换（没有可换的牌 ⇒ 不发这一问，按"不换"结算）--------------------
    if not frame.data.get(_GUOLUN_ASKED):
        player = state.player(owner)
        if not (player.hand or player.equip):
            frame.data[_GUOLUN_ASKED] = True
            frame.data[_GUOLUN_PICKED] = ()
        else:
            chosen = host.ask_selection(
                frame,
                owner=_ASK_GUOLUN_EXCHANGE,
                key="exchange",
                actor=owner,
                timing=Timing.PHASE_PLAY_IDLE,
                spec=SelectionSpec(
                    zones=(Zone.HAND, Zone.EQUIP),
                    total=(1, 1),
                    optional=True,
                ),
                build_face=lambda: host.selection_face(
                    owner, (Zone.HAND, Zone.EQUIP), reveal_hand=True
                ),
            )
            if host.suspended(chosen):
                return "stay"
            frame.data[_GUOLUN_ASKED] = True
            frame.data[_GUOLUN_PICKED] = tuple(int(card) for card in (chosen or ()))
    mine = tuple(frame.data.get(_GUOLUN_PICKED, ()))
    if not mine:
        return None
    my_card = int(mine[0])

    # ---- 段 3：交换前定格点数（牌面写「交换前」）--------------------------------------
    if _GUOLUN_RANKS not in frame.data:
        frame.data[_GUOLUN_RANKS] = (
            state.card(my_card).rank,
            state.card(their_card).rank,
        )
    mine_rank, their_rank = frame.data[_GUOLUN_RANKS]

    # ---- 段 4：交换（两次 LOSE 扣置进处理区 + 两次 PUT 进对方手牌；账本 L1096）---------
    steps: tuple[tuple[int, int, int, bool], ...] = (
        (my_card, owner, owner, False),
        (their_card, target, target, False),
        (my_card, owner, target, True),
        (their_card, target, owner, True),
    )
    moved = int(frame.data.get(_GUOLUN_MOVED, 0))
    while moved < len(steps):
        card_id, from_seat, to_seat, put = steps[moved]
        control = host.move_in_frame(
            frame,
            state.refs((card_id,)),
            to_zone=(
                ZoneRef(Zone.HAND, to_seat) if put else ZoneRef(Zone.PROCESSING)
            ),
            reason=MoveReason.PUT if put else MoveReason.LOSE,
            owner=to_seat if put else from_seat,
            actor=owner,
        )
        if control == "stay":
            return "stay"
        moved += 1
        frame.data[_GUOLUN_MOVED] = moved

    # ---- 段 5：交换**前**点数小的一方摸一张（相等 / 无点数 ⇒ 无人摸）------------------
    if not frame.data.get(_GUOLUN_DRAWN):
        frame.data[_GUOLUN_DRAWN] = True
        if mine_rank is None or their_rank is None:
            return None
        if mine_rank < their_rank:
            drawer = owner
        elif their_rank < mine_rank:
            drawer = target
        else:
            return None
        control = host.draw_for_hand(frame, drawer, 1)
        if control == "stay":
            return "stay"
    return None


GUOLUN_FLOW = SkillFlow(
    name="guolun",
    steps=(
        # 发动之后「展示一名其他角色的一张手牌」是**强制**的（「可以」只修饰发动与
        # 交换那两句）⇒ 两个步骤都不许放弃（用户 2026-11-13 报障的同一类）。
        PickSeats(lo=1, hi=1, pool=_guolun_targets, key="seat", optional=False),
        # 盲挑目标的一张**手牌**：应答者是庞统（``actor`` 缺省），选择面铺目标的隐藏槽。
        PickCards(
            zones=(Zone.HAND,),
            lo=1,
            hi=1,
            key="card",
            face=_guolun_face,
            reveal_hand=False,
            optional=False,
        ),
    ),
    effect=_guolun_effect,
)
"""【过论】的两步流水线 + 手写主体：选座 → 盲挑其一张手牌 →（提交点）展示 / 交换 / 比点。"""

_GUOLUN = ActiveSkill(
    "pangtong_sp",
    "guolun",
    _guolun_offers,
    flow=GUOLUN_FLOW,
    requirement=(
        "出牌阶段限一次，你可以展示一名其他角色的一张手牌，然后你可以用你的一张牌"
        "交换此牌。若如此做，交换前点数小的一方摸一张牌。"
    ),
    step_requirements={
        "seat": "选择一名其他角色",
        # 逐步文案的键只读得到 ``"card"``（投影的既有约定）；这一句要同时覆盖"挑对方的手牌"
        # 与"挑自己用来交换的牌"两步——前者是隐藏槽、后者是牌面直选，牌面已由展示公开。
        "card": "展示其一张手牌（然后可选择用你的一张牌交换此牌）",
        "exchange": "展示其一张手牌（然后可选择用你的一张牌交换此牌）",
    },
)
"""SP庞统【过论】的声明（A 族；不翻预发动——次步读**别人手牌**的隐藏面，清单渲不出）。"""


# ---------------------------------------------------------------------------
# 始计篇-智包：神郭嘉（shiji-zhi 票 01；用户 2026-11-14 逐条签 Q1–Q13）
#
#     慧识
#       出牌阶段限一次，若你的体力上限小于10，你可以进行一次判定：若判定结果与本阶段以此法
#       进行判定的结果的花色均不同，且此时你的体力上限小于10，你可以加1点体力上限并重复
#       此流程。然后你可以将所有生效的判定牌交给一名角色，若其手牌数为全场最多，你减1点
#       体力上限。
#     辉逝
#       限定技，出牌阶段，你可以选择一名角色，若其有未触发的觉醒技且你的体力上限不小于
#       存活角色数，则你令其视为满足其一个觉醒技的觉醒条件；否则其摸四张牌。若如此做，
#       你减2点体力上限。
#     ☆ 佐幸
#       出牌阶段限一次，若神郭嘉存活且体力上限大于1，你可以令神郭嘉减1点体力上限，然后
#       你视为使用一张普通锦囊牌。
#
# 口径（票 01 §0.2 的签字表）：
#
# - **慧识的判定过程是连续的**：判定牌**留在处理区（= 效果区）**直到流程终止
#   （`open_skill_judgment(..., keep_card=True)`，框架票 02），然后神郭嘉**一次性获得全部**
#   判定牌（**含最后那张相同花色的**）。**第一张判定牌不增加体力上限**：+1 只随"重复"发生；
#   花色重复 / 上限到 10 ⇒ 流程终止。
# - 「手牌数为全场最多」= 交给之后现算、只看存活、**并列算最多**（镜像 `06` L1080③）；
#   交给自己的也判（`06` L982「交给一名角色」含自己）。
# - 辉逝的「视为满足觉醒条件」= **只满足条件、不立即结算**（用户 2026-11-14 的裁定：
#   觉醒技分成"觉醒条件"与"判断是否觉醒的时机"两半——例如【天翊】的条件 = 所有存活角色
#   都受过伤、时机 = 准备阶段；辉逝只让条件成立，觉醒仍要等**它自己的时机**到来才触发）。
#   落点 = `Engine.satisfy_awakening_condition`（per-instance 条件位 + 派发时视为成立；
#   框架票 05）。多个未触发觉醒技时由**发动者**选一个。
# - 佐幸的「视为使用」= **无源纯虚拟牌**（用户口径："视为"是虚拟牌、"当作"才是转化）；
#   代价**只认「神郭嘉」这个角色**——谁持有佐幸都一样（Q11）。
# - 三条技能都**不翻预发动**：慧识 / 佐幸是零步流水线（清单渲不出），辉逝的首步是座位步且
#   分支依赖目标（`shapes.md` §4 的准入表）。

SHEN_GUOJIA = "shen_guojia"
"""神郭嘉的武将 id（数据面 = `heroes.shiji_zhi.json`）。"""

HUISHI = hero_skill_id(SHEN_GUOJIA, "huishi")
"""【慧识】的全限定技能 id。"""

HUI_SHI = hero_skill_id(SHEN_GUOJIA, "hui_shi")
"""【辉逝】的全限定技能 id（与【慧识】同音不同调，短 id 用下划线区分；Q12 签）。"""

ZUOXING = hero_skill_id(SHEN_GUOJIA, "zuoxing")
"""☆【佐幸】的全限定技能 id（只经 `grant_skill` 获得；`granted_by = tianyi`）。"""

HUISHI_MAX_HP = 10
"""【慧识】的体力上限闸（「体力上限小于10」：发动前置 + 每轮 "+1" 的前置）。"""

_HUISHI_CONTINUE = "huishi_continue"
"""【慧识】"是否继续判定？"问的唯一选项（单选项 + `Pass`；标签读不到，文案在
``step_requirements`` 里，见 `edge-cases.md` O4）。"""

_HUISHI_OPTIONS: tuple[str, ...] = (_HUISHI_CONTINUE,)

_HUISHI_GIVE = "huishi_give"
"""【慧识】"是否把判定牌交给一名角色"问的唯一选项（同上）。"""

_HUISHI_GIVE_OPTIONS: tuple[str, ...] = (_HUISHI_GIVE,)

_HUISHI_STAGE = "huishi:stage"
"""帧私有：段机游标——``judgment``（该压下一轮判定）/ ``resolve``（读结果）/
``maxlife``（直接 +1 上限）/ ``ask-more``（是否继续判定）/ ``ask-give`` / ``give-seat`` /
``gain`` / ``reduce`` / ``done``。"""

_HUISHI_ROUND = "huishi:round"
"""帧私有：当前是第几张判定（0 起；只用于询问标识与"第一张"判据）。"""

_HUISHI_SUITS = "huishi:suits"
"""帧私有：**本次发动内**已经判出的花色序列（第一张是序列首项，不参与"均不同"比较）。"""

_HUISHI_CARDS = "huishi:cards"
"""帧私有：本次发动内判出的全部判定牌（`CardRef` 元组；含最后那张相同花色的）。"""

_HUISHI_RECEIVER = "huishi:receiver"
"""帧私有：选中的收牌角色（交给之后才写）。"""

_HUI_SHI_STAGE = "hui_shi:stage"
"""【辉逝】帧私有段机游标：``branch`` / ``ask-skill`` / ``satisfy`` / ``draw`` / ``reduce`` /
``done``（首次进入直接问座位，不单列一个段）。"""

_HUI_SHI_TARGET = "hui_shi:target"
"""【辉逝】帧私有：选中的角色。"""

_HUI_SHI_AWAKENING = "hui_shi:awakening"
"""【辉逝】帧私有：选中的觉醒技 id（多个未触发时由发动者选一个）。"""

_ZUOXING_STAGE = "zuoxing:stage"
"""【佐幸】帧私有段机游标：``name`` / ``target`` / ``designation`` / ``use`` / ``done``。"""

_ZUOXING_TYPE = "zuoxing:type"
"""【佐幸】帧私有：选中的普通锦囊牌名 id。"""

_ZUOXING_TARGETS = "zuoxing:targets"
"""【佐幸】帧私有：选中的目标座位元组。"""

_ZUOXING_DESIGNATION = "zuoxing:designation"
"""【佐幸】帧私有：【借刀杀人】的附带指定座位。"""

_HUISHI_REQUIREMENT = (
    "出牌阶段限一次，若你的体力上限小于10，你可以进行一次判定：若判定结果与之前以此法"
    "判定过的结果的花色均不同，你加1点体力上限，然后你可以重复此流程（体力上限加到10即"
    "止）。然后你可以将所有生效的判定牌交给一名角色，若其手牌数为全场最多，你减1点体力上限。"
)

_HUI_SHI_REQUIREMENT = (
    "限定技，出牌阶段，你可以选择一名角色，若其有未触发的觉醒技且你的体力上限不小于存活"
    "角色数，则你令其视为满足其一个觉醒技的觉醒条件；否则其摸四张牌。若如此做，你减2点"
    "体力上限。"
)

_ZUOXING_REQUIREMENT = (
    "出牌阶段限一次，若神郭嘉存活且体力上限大于1，你可以令神郭嘉减1点体力上限，然后你视为"
    "使用一张普通锦囊牌。"
)


def _guojia_seat(state: GameState) -> int | None:
    """场上武将 id 为 `shen_guojia` 的座位（【佐幸】的"只认「神郭嘉」这个角色"，Q11）。"""
    for player in state.players:
        if player.hero == SHEN_GUOJIA:
            return player.seat
    return None


def _seat_options(state: GameState, *, alive_only: bool = True) -> tuple[str, ...]:
    """「一名角色」的候选文本（座位序；存活过滤按调用方）。"""
    return tuple(
        _seat_choice(player.seat)
        for player in state.players
        if player.alive or not alive_only
    )


# ---- 慧识 ----------------------------------------------------------------


def _huishi_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """【慧识】的候选闸：本人的出牌阶段、本阶段没用过、体力上限 < 10。"""
    if not _can_offer(state, ctx):
        return current
    if state.player(ctx.subject).hp_max >= HUISHI_MAX_HP:
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _huishi_push_judgment(host: Any, frame: Any, owner: int) -> None:
    """压下一轮判定（判定牌**留在处理区**；框架票 02）。"""
    frame.data[_HUISHI_STAGE] = "resolve"
    host.open_skill_judgment(
        frame, owner, str(frame.data["skill_id"]), keep_card=True
    )


def _huishi_kept_cards(host: Any, frame: Any) -> tuple[Any, ...]:
    """本次发动判出的、**仍留在处理区**的判定牌（被【天妒】一类先拿走的自然不在内）。"""
    return tuple(
        card
        for card in frame.data.get(_HUISHI_CARDS, ())
        if locate(host.state, card.card_id) == ZoneRef(Zone.PROCESSING)
    )


def _huishi_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """【慧识】的**连续判定**段机（帧内游标；重入既不重做也不漏做）。

    段序（全部住帧私有的 :data:`_HUISHI_STAGE`）：

    1. ``judgment`` ⇒ 压一轮判定（``keep_card=True``，判定牌留在处理区），转 ``resolve``；
    2. ``resolve`` ⇒ 读 `SKILL_JUDGMENT_CARD_KEY`：记花色 / 记牌；花色与本阶段已判过的
       都不同（**第一张恒算"不同"**）且体力上限 < 10 ⇒ 转 ``maxlife``；花色重复 / 上限 = 10
       ⇒ 收尾；
    3. ``maxlife`` ⇒ **直接** +1 上限（``MAXLIFE`` 帧，不问）：加的上限与"是否继续判定"**无关**
       （用户 2026-11-14 订正：加是判定结果带来的，继续才是可选的）；
    4. ``ask-more`` ⇒ 上限已到 10 ⇒ 收尾；否则问「是否继续判定？」——答否即收尾；
    5. ``ask-give`` ⇒ 判定牌**仍留在效果区**，问「是否将所有生效的判定牌交给一名角色？」；
    6. ``give-seat`` ⇒ 点场上武将：从**处理区**直接交给该角色；转 ``reduce``；
    7. ``gain`` ⇒ 不交（答「放弃」）时，这些牌由**神郭嘉获得**（处理区 → 手牌）；
    8. ``reduce`` ⇒ **交给之后**现算收牌人手牌数：全场最多（含并列）⇒ 神郭嘉 -1 上限
       （0 档直接死亡，`06` L1149，不兜底）。
    """
    del answers
    owner = int(frame.data["source"])
    if frame.data.get(_HUISHI_STAGE) is None:
        frame.data[_HUISHI_ROUND] = 0
        frame.data[_HUISHI_SUITS] = ()
        frame.data[_HUISHI_CARDS] = ()
        frame.data[_HUISHI_STAGE] = "judgment"
    while True:
        stage = str(frame.data[_HUISHI_STAGE])
        if stage == "judgment":
            _huishi_push_judgment(host, frame, owner)
            return "stay"
        if stage == "resolve":
            if judgment_terminated(frame):
                # 判定被【讨乱】终止（皇甫嵩票 02）：本次判定的结果不生效——不加体力上限、
                # 也不能拿这张牌，更不该接着问「是否把所有生效的判定牌交给一名角色」（那时
                # 手里一张"生效的判定牌"都没有）。终止判定牌的收尾由引擎 ``force=True`` 兜住。
                return None
            card = frame.data.pop(SKILL_JUDGMENT_CARD_KEY, None)
            frame.data.pop("skill_result", None)  # 同帧的布尔结果只有本技能读，取完即弹
            if card is None:
                # 判定没产出（短摸平局已经收局）：没有可获得的牌，直接收尾。
                frame.data[_HUISHI_STAGE] = "ask-give"
                continue
            suits = (*tuple(frame.data.get(_HUISHI_SUITS, ())), card.suit)
            frame.data[_HUISHI_SUITS] = suits
            frame.data[_HUISHI_CARDS] = (
                *tuple(frame.data.get(_HUISHI_CARDS, ())),
                card,
            )
            round_no = int(frame.data[_HUISHI_ROUND])
            # **第一张恒算"与已判过的都不同"**（此前没有结果可比）⇒ 第一张也加体力上限。
            repeated = round_no >= 1 and card.suit in suits[:-1]
            if repeated or host.state.player(owner).hp_max >= HUISHI_MAX_HP:
                frame.data[_HUISHI_STAGE] = "ask-give"
            else:
                frame.data[_HUISHI_STAGE] = "maxlife"
            continue
        if stage == "maxlife":
            # 花色不重复 ⇒ **直接** +1 上限（``MAXLIFE`` 帧，不同步体力）。这一步与"要不要
            # 继续判定"无关：加是这次判定结果带来的，继续才是可选的（用户 2026-11-14 订正）。
            host.raise_hp_max(owner, 1)
            frame.data[_HUISHI_STAGE] = "ask-more"
            return "stay"
        if stage == "ask-more":
            if host.state.player(owner).hp_max >= HUISHI_MAX_HP:
                frame.data[_HUISHI_STAGE] = "ask-give"  # 加到 10 即止
                continue
            round_no = int(frame.data[_HUISHI_ROUND])
            answer = host.ask_option(
                frame,
                owner,
                Timing.PHASE_PLAY_IDLE,
                skill_id=f"{HUISHI}:more:{round_no}",
                options=_HUISHI_OPTIONS,
                optional=True,
            )
            if host.suspended(answer):
                return "stay"
            if isinstance(answer, Pass):
                frame.data[_HUISHI_STAGE] = "ask-give"
            else:
                frame.data[_HUISHI_ROUND] = round_no + 1
                frame.data[_HUISHI_STAGE] = "judgment"
            continue
        if stage == "ask-give":
            if not _huishi_kept_cards(host, frame):
                frame.data[_HUISHI_STAGE] = "done"
                return None
            answer = host.ask_option(
                frame,
                owner,
                Timing.PHASE_PLAY_IDLE,
                skill_id=f"{HUISHI}:give",
                options=_HUISHI_GIVE_OPTIONS,
                optional=True,
            )
            if host.suspended(answer):
                return "stay"
            frame.data[_HUISHI_STAGE] = (
                "gain" if isinstance(answer, Pass) else "give-seat"
            )
            continue
        if stage == "give-seat":
            kept = _huishi_kept_cards(host, frame)
            answer = host.ask_option(
                frame,
                owner,
                Timing.PHASE_PLAY_IDLE,
                skill_id=f"{HUISHI}:give-seat",
                options=_seat_options(host.state),
                optional=False,
            )
            if host.suspended(answer):
                return "stay"
            receiver = _option_seat(answer)
            frame.data[_HUISHI_RECEIVER] = receiver
            frame.data[_HUISHI_STAGE] = "reduce"
            # **从处理区直接交给收牌人**（不是"先进神郭嘉手牌再转交"）：卡面是"将判定牌
            # 交给一名角色"，效果区里那几张就是被交出的那几张（用户 2026-11-14 报障）。
            control = host.move_in_frame(
                frame,
                kept,
                to_zone=ZoneRef(Zone.HAND, receiver),
                reason=MoveReason.PUT,
                owner=receiver,
                actor=owner,
            )
            if control == "stay":
                return "stay"
            continue
        if stage == "gain":
            frame.data[_HUISHI_STAGE] = "done"
            kept = _huishi_kept_cards(host, frame)
            if kept:
                control = host.move_in_frame(
                    frame,
                    kept,
                    to_zone=ZoneRef(Zone.HAND, owner),
                    reason=MoveReason.PUT,
                    owner=owner,
                    actor=owner,
                )
                if control == "stay":
                    return "stay"
            continue
        if stage == "reduce":
            receiver = int(frame.data.get(_HUISHI_RECEIVER, owner))
            counts = [
                len(player.hand) for player in host.state.players if player.alive
            ]
            frame.data[_HUISHI_STAGE] = "done"
            if counts and len(host.state.player(receiver).hand) >= max(counts):
                # 减上限走 MAXLIFE 帧（bingshi-shi-zhonghui 票 06）：段游标已置 done ⇒
                # 续跑不再重入本段（0 档减死也由死帧收尾）。
                if host.reduce_hp_max(frame, owner, 1) == "stay":
                    return "stay"
            continue
        return None


HUISHI_FLOW = SkillFlow(name="huishi", steps=(), effect=_huishi_effect)
"""【慧识】的零步流水线：判定循环 / 获得 / 给牌 / 减上限全部住 ``effect`` 的段机。"""


# ---- 辉逝 ----------------------------------------------------------------


def _untriggered_awakenings(state: GameState, seat: int) -> tuple[str, ...]:
    """``seat`` 身上**未触发**的觉醒技 id（未失效的存活实例；按实例解析序去重）。"""
    found: list[str] = []
    for instance in resolve_instances(state):
        if instance.owner != seat:
            continue
        if instance.definition.skill_type is not SkillType.AWAKENING:
            continue
        if awakening_skill_awakened(state, seat, instance.skill_id):
            continue
        if instance.skill_id not in found:
            found.append(instance.skill_id)
    return tuple(found)


def _awakening_option_texts(state: GameState, seat: int, skill_ids: tuple[str, ...]) -> dict[str, str]:
    """觉醒技 id → 条目中文名（数据面 `HeroSkill.name` 的唯一读取面）。"""
    hero = hero_by_id(state.player(seat).hero or "", pack_id=state.pack_id)
    names = hero_skill_names(hero) if hero is not None else {}
    return {
        skill_id: names.get(skill_id, skill_id.rsplit(".", 1)[-1])
        for skill_id in skill_ids
    }


def _hui_shi_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """【辉逝】的候选闸：本人的出牌阶段（限定技的"整局已用"闸由 `_limited_offers` 另加）。"""
    if not _can_offer(state, ctx):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _hui_shi_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """【辉逝】的段机：选人 → 分支（满足觉醒条件 / 摸四张）→ **两支都** -2 体力上限。

    分支判据 = 「其有未触发的觉醒技」**且**「神郭嘉的体力上限 ≥ 存活角色数」（结算时现算）；
    真支 = `Engine.satisfy_awakening_condition`（框架票 05：**只把觉醒条件视为满足**，
    觉醒仍等它自己的时机；多个未触发时发动者选一个）；假支 = 其摸四张牌。
    「若如此做」⇒ 两支都**立即** -2 上限（`06` L1146④ 的先例；0 档直接死亡）。
    """
    del answers
    owner = int(frame.data["source"])
    stage = frame.data.get(_HUI_SHI_STAGE)
    if stage is None:
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            skill_id=f"{HUI_SHI}:seat",
            options=_seat_options(host.state),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        frame.data[_HUI_SHI_TARGET] = _option_seat(answer)
        frame.data[_HUI_SHI_STAGE] = "branch"
        stage = "branch"
    if stage == "branch":
        target = int(frame.data[_HUI_SHI_TARGET])
        awakenings = _untriggered_awakenings(host.state, target)
        eligible = bool(awakenings) and host.state.player(owner).hp_max >= len(
            alive_seats(host.state)
        )
        if not eligible:
            frame.data[_HUI_SHI_STAGE] = "draw"
        elif len(awakenings) == 1:
            frame.data[_HUI_SHI_AWAKENING] = awakenings[0]
            frame.data[_HUI_SHI_STAGE] = "satisfy"
        else:
            frame.data[_HUI_SHI_STAGE] = "ask-skill"
        stage = str(frame.data[_HUI_SHI_STAGE])
    if stage == "ask-skill":
        target = int(frame.data[_HUI_SHI_TARGET])
        awakenings = _untriggered_awakenings(host.state, target)
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            skill_id=f"{HUI_SHI}:awakening",
            options=awakenings,
            optional=False,
            option_texts=_awakening_option_texts(host.state, target, awakenings),
        )
        if host.suspended(answer):
            return "stay"
        frame.data[_HUI_SHI_AWAKENING] = str(answer.choice)
        frame.data[_HUI_SHI_STAGE] = "satisfy"
        stage = "satisfy"
    if stage == "satisfy":
        target = int(frame.data[_HUI_SHI_TARGET])
        skill_id = str(frame.data[_HUI_SHI_AWAKENING])
        frame.data[_HUI_SHI_STAGE] = "reduce"
        # **只满足条件、不结算**（用户 2026-11-14 裁定：觉醒技分成"觉醒条件"与"判断是否
        # 觉醒的时机"两半）——觉醒仍要等**它自己的时机**到来才触发。
        host.satisfy_awakening_condition(target, skill_id)
        stage = "reduce"
    if stage == "draw":
        target = int(frame.data[_HUI_SHI_TARGET])
        frame.data[_HUI_SHI_STAGE] = "reduce"
        control = host.draw_for_hand(frame, target, 4)
        if control == "stay":
            return "stay"
        if control is False:
            return None  # 短摸 = 平局（既有 G10 口径）
        stage = "reduce"
    if stage == "reduce":
        frame.data[_HUI_SHI_STAGE] = "done"
        # 减上限走 MAXLIFE 帧（bingshi-shi-zhonghui 票 06）：段游标已置 done ⇒ 续跑不再
        # 重入本段；0 档减死时 DEATH 帧已在帧里跑完，本段随后收尾。
        if host.reduce_hp_max(frame, owner, 2) == "stay":
            return "stay"
    return None


HUI_SHI_FLOW = SkillFlow(name="hui_shi", steps=(), effect=_hui_shi_effect)
"""【辉逝】的零步流水线（限定技；座位 / 分支 / 强制觉醒 / 摸牌 / 减上限全在 effect）。"""


# ---- ☆佐幸 --------------------------------------------------------------


def _zuoxing_trick_names(state: GameState) -> dict[str, str]:
    """此刻可声明的**普通锦囊**牌名（``显示名 → 牌型 id``）。

    范围 = 本牌堆真有的普通锦囊（**排除延时锦囊**），判据与【蛊惑】的牌名表**同一份**
    （`_guohuo_declaration_table` 只多筛掉了基本牌）：牌堆里没有的牌名不列，否则会产出一张
    牌堆里不存在的虚拟牌（`06` L946 的"不凭空造牌堆外的牌"）。
    """
    return {
        name: type_id
        for name, type_id in _guohuo_declaration_table(state).items()
        if card_category(state.pack_id, type_id) is Category.TRICK
    }


def _zuoxing_usable_names(state: GameState, holder: int) -> dict[str, str]:
    """此刻**真的能用**的普通锦囊：逐个走真牌同一条 ``check_usable``（时机 / 禁用 / 次数 / 目标池）。

    【无懈可击】是普通锦囊但**出牌阶段没有使用的时机** ⇒ ``check_usable`` 判否 ⇒ 置灰；
    【过河拆桥】一类"全场没牌"时目标池为空 ⇒ 同样置灰（`edge-cases.md` O1 的"列出来但点不动"）。
    """
    usable: dict[str, str] = {}
    for name, type_id in _zuoxing_trick_names(state).items():
        card = pure_virtual_card(state, type_id)
        if check_usable(state, holder, card, context=UseContext.PLAY_PHASE):
            usable[name] = type_id
    return usable


def _zuoxing_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """【佐幸】的候选闸：本人出牌阶段 + 神郭嘉存活且上限 > 1 + 至少一张普通锦囊此刻能用。"""
    if not _can_offer(state, ctx):
        return current
    guojia = _guojia_seat(state)
    if guojia is None or not state.player(guojia).alive:
        return current
    if state.player(guojia).hp_max <= 1:
        return current
    if not _zuoxing_usable_names(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _zuoxing_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """【佐幸】的段机：付代价（神郭嘉 -1 上限）→ 选普通锦囊 → 目标 / 附带指定 → 视为使用。

    代价**只认「神郭嘉」这个角色**（Q11）：无论谁持有佐幸，减的都是神郭嘉的体力上限；
    「体力上限大于1」是发动前置（`06` L1149 的"兜底只来自牌面明写的前置条件"），故减后
    恒 ≥ 1、不会减死。产物是**无源纯虚拟牌**（用户口径："视为"= 虚拟牌），花色 / 点数 /
    颜色三者皆无（规则 §16.1）；「视为使用」仍是使用 ⇒ 计入次数、开无懈窗口（§16.4）。
    """
    del answers
    holder = int(frame.data["source"])
    guojia = _guojia_seat(host.state)
    stage = frame.data.get(_ZUOXING_STAGE)
    if stage is None:
        if guojia is None:
            return None
        frame.data[_ZUOXING_STAGE] = "name"
        # 代价（「你可以令神郭嘉减1点体力上限」= 发动即付；阶段指针先写再付 ⇒ 重入不重付）。
        # 减上限走 MAXLIFE 帧（bingshi-shi-zhonghui 票 06）：返回 stay ⇒ 让出，续跑按
        # 已在 frame.data 里的 "name" 段继续选牌名。
        if host.reduce_hp_max(frame, guojia, 1) == "stay":
            return "stay"
        stage = "name"
    if stage == "name":
        names = _zuoxing_trick_names(host.state)
        usable = _zuoxing_usable_names(host.state, holder)
        answer = host.ask_option(
            frame,
            holder,
            Timing.PHASE_PLAY_IDLE,
            skill_id=f"{ZUOXING}:name",
            options=tuple(names),
            disabled=tuple(name for name in names if name not in usable),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        frame.data[_ZUOXING_TYPE] = names[str(answer.choice)]
        frame.data[_ZUOXING_STAGE] = "target"
        stage = "target"
    if stage == "target":
        type_id = str(frame.data[_ZUOXING_TYPE])
        card = pure_virtual_card(host.state, type_id)
        pool = tuple(check_targets(host.state, holder, card))
        low, high = behavior_for(card).target_rule.target_range(len(pool))
        chosen = frame.data.get(_ZUOXING_TARGETS)
        if chosen is None:
            if low <= 0 or high < low or not pool:
                frame.data[_ZUOXING_STAGE] = "done"
                return None
            if low == high == len(pool):
                targets: tuple[int, ...] = tuple(pool)
            elif high == 1:
                answer = host.ask_option(
                    frame,
                    holder,
                    Timing.PHASE_PLAY_IDLE,
                    skill_id=f"{ZUOXING}:target",
                    options=tuple(_seat_choice(seat) for seat in pool),
                    optional=False,
                )
                if host.suspended(answer):
                    return "stay"
                targets = (_option_seat(answer),)
            else:
                chosen_seats = _ask_multi_target_seats(
                    host, frame, holder, skill_id=f"{ZUOXING}:target", pool=pool, lo=low, hi=high
                )
                if chosen_seats is _ASKING:
                    return "stay"
                if not chosen_seats:
                    frame.data[_ZUOXING_STAGE] = "done"
                    return None
                targets = tuple(chosen_seats)
            frame.data[_ZUOXING_TARGETS] = tuple(targets)
        frame.data[_ZUOXING_STAGE] = (
            "designation" if needs_designation(card) else "use"
        )
        stage = str(frame.data[_ZUOXING_STAGE])
    if stage == "designation":
        card = pure_virtual_card(host.state, str(frame.data[_ZUOXING_TYPE]))
        holder_seat = int(tuple(frame.data[_ZUOXING_TARGETS])[0])
        pool = tuple(targets_within_attack_range(host.state, holder_seat))
        designation = frame.data.get(_ZUOXING_DESIGNATION)
        if designation is None:
            if not pool:
                frame.data[_ZUOXING_STAGE] = "done"
                return None
            answer = host.ask_option(
                frame,
                holder,
                Timing.PHASE_PLAY_IDLE,
                skill_id=f"{ZUOXING}:designation",
                options=tuple(_seat_choice(seat) for seat in pool),
                optional=False,
            )
            if host.suspended(answer):
                return "stay"
            designation = _option_seat(answer)
            frame.data[_ZUOXING_DESIGNATION] = designation
        frame.data[_ZUOXING_STAGE] = "use"
        stage = "use"
    if stage == "use":
        card = pure_virtual_card(host.state, str(frame.data[_ZUOXING_TYPE]))
        targets = tuple(frame.data[_ZUOXING_TARGETS])
        designation = frame.data.get(_ZUOXING_DESIGNATION)
        frame.data[_ZUOXING_STAGE] = "done"
        host.start_use(
            card,
            source=holder,
            targets=targets,
            designations=(int(designation),) if designation is not None else (),
            use_timing=Timing.PHASE_PLAY_IDLE,
        )
        return "stay"
    return None


ZUOXING_FLOW = SkillFlow(name="zuoxing", steps=(), effect=_zuoxing_effect)
"""☆【佐幸】的零步流水线（牌名闭集 / 目标 / 附带指定 / 视为使用全在 effect）。"""


_HUISHI = ActiveSkill(
    SHEN_GUOJIA,
    "huishi",
    _huishi_offers,
    flow=HUISHI_FLOW,
    requirement=_HUISHI_REQUIREMENT,
    step_requirements={
        "more": "是否继续判定？",
        "give": "是否将所有生效的判定牌交给一名角色？",
        "give-seat": "交给哪名角色？（可以是自己）",
    },
)

_HUI_SHI = ActiveSkill(
    SHEN_GUOJIA,
    "hui_shi",
    _hui_shi_offers,
    flow=HUI_SHI_FLOW,
    skill_type=SkillType.LIMITED,
    requirement=_HUI_SHI_REQUIREMENT,
    step_requirements={
        "seat": "选择一名角色",
        "awakening": "选择其一个觉醒技",
    },
)

_ZUOXING = ActiveSkill(
    SHEN_GUOJIA,
    "zuoxing",
    _zuoxing_offers,
    flow=ZUOXING_FLOW,
    requirement=_ZUOXING_REQUIREMENT,
    step_requirements={
        "name": "选择一张普通锦囊牌（此刻用不了的置灰）",
        "target": "选择目标",
        "designation": "其使用【杀】的目标",
    },
)
"""神郭嘉的三条 A 族技能（【慧识】/【辉逝】/☆【佐幸】）。

声明面与既有 A 族逐字同形：候选 = 一条 `ActivateSkill` 骨架（`CANDIDATES`），
执行 = `run_flow`（零步 ⇒ 直接进 effect 的段机），"出牌阶段限一次"由 `_USED` 位落位、
限定技由 `_limited_offers` + `mark_limited_skill_used` 落位。**不翻预发动**（票 01 §1 §2 §4）。
"""


# ---------------------------------------------------------------------------
# 陈震【歃盟】（始计篇-智包；shiji-zhi-luotong-chenzhen 票 02；用户 2026-11-14 一次签 Q1–Q7）
#
# 牌面（用户 `技能.txt` 逐字；移动版 WIKI 同句 ⇒ 无平台差异）：
#
#     出牌阶段限一次，你可以弃置两张颜色相同的手牌，令一名其他角色摸两张牌，
#     然后你摸三张牌。
#
# 签字的落点（票面 §0）：
#
# - **「两张颜色相同」是成本的前置约束，不是"提交后再判"**（Q1=A）：集级约束靠
#   **两步选牌**落在候选面上（`PickCards.exclude_cards` 可调用档 = `edge-cases.md`
#   §2.1 C4 的唯一判据）——第 1 步只留"手里还有同色伙伴"的牌，第 2 步只留与第 1 张
#   同色的牌。异色因此**不是合法动作**，而不是"能点、点了白取消"。
#   仓内先例：界关羽【义绝】一条流水线里有两个 `PickCards`（`YIJUE_FLOW`）。
# - **只手牌**（Q4=A）：牌面明写「手牌」⇒ `zones=(Zone.HAND,)`，不套"手牌 + 装备区"。
# - **「颜色相同」= 大色不同 ⇒ 非法**；任一张无颜色 ⇒ 不成立 ⇒ 同样非法（Q6=A；
#   账本 L1169 与 `_shenxing_same_color` 的 fail-closed 同口径）。
# - **取消不消耗阶段位**（Q3=A）：任一步 `Pass` ⇒ 执行器让帧出栈、`_USED` 不落 ⇒
#   同一出牌阶段可再发动（`flow.py` 的中心契约「取消零副作用」）。
# - **目标 = 其他存活角色**（Q5=A）：无手牌 / 距离 / 势力要求。
# - 结算途中目标死亡（Q7=A）按"已定座位照常执行"——**今天不可达**（挂起点只有"失去牌后"
#   钩子，它们不造成死亡），故不加分支、只留这句口径。
#
# 文案：`SELECT_CARDS` 的逐步文案**恒读 `"card"`**（`projection._step_requirement`），
# 而本技能两次选牌 ⇒ 这一句要同时说清两件事（先例 = 界关羽【义绝】的同一格注释）；
# 预发动清单的两行另按**步骤 key** 取（`flow.manifest` 的 `requirements.get(step.key)`），
# 故声明面给四个键：`card`（两次实时选牌共用）+ `card1` / `card2` / `seat`（清单三行）。
# ---------------------------------------------------------------------------

CHENZHEN = "chenzhen"
"""陈震的武将 id（数据面 = `heroes.shiji_zhi.json`）。"""

SHAMENG = hero_skill_id(CHENZHEN, "shameng")
"""【歃盟】的全限定技能 id。"""

SHAMENG_TARGET_DRAW = 2
"""令目标摸的张数（牌面「摸两张牌」）。"""

SHAMENG_SELF_DRAW = 3
"""然后自己摸的张数（牌面「你摸三张牌」）。"""

_SHAMENG_PAID = "shameng:paid"
"""帧私有：两张成本已经搬进弃牌堆（搬牌内联钩子挂起后的续跑不重搬）。"""

_SHAMENG_TARGET_DRAWN = "shameng:target_drawn"
"""帧私有：目标那两张已经发出（"获得牌后"钩子挂起后的续跑不重摸）。"""

_SHAMENG_SELF_DRAWN = "shameng:self_drawn"
"""帧私有：自己那三张已经发出（同上）。"""

_SHAMENG_REQUIREMENT = (
    "出牌阶段限一次，你可以弃置两张颜色相同的手牌，"
    "令一名其他角色摸两张牌，然后你摸三张牌"
)

_SHAMENG_CARD_REQUIREMENT = "弃置两张颜色相同的手牌（先点第 1 张，再点与它同色的第 2 张）"


def _shameng_hand_colors(state: GameState, owner: int) -> dict[int, Color | None]:
    """手牌 → 大色（`None` = 无颜色，永不与任何牌"同色"）。"""
    return {
        int(card_id): color_of_suit(state.card(int(card_id)).suit)
        for card_id in state.player(owner).hand
    }


def _shameng_pairs(colors: dict[int, Color | None]) -> dict[Color, tuple[int, ...]]:
    """按大色分组（无颜色的牌不进任何组）。"""
    groups: dict[Color, list[int]] = {}
    for card_id, color in colors.items():
        if color is None:
            continue
        groups.setdefault(color, []).append(card_id)
    return {color: tuple(ids) for color, ids in groups.items()}


def _shameng_has_pair(state: GameState, owner: int) -> bool:
    """手里是否真有"两张同色"（付得起成本的唯一判据）。"""
    return any(
        len(ids) >= 2
        for ids in _shameng_pairs(_shameng_hand_colors(state, owner)).values()
    )


def _shameng_first_excluded(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[int, ...]:
    """第 1 步的黑名单：**没有同色伙伴**的牌（含无颜色的牌）一律排除。

    那些牌永远凑不出"两张同色"，留在面上只会让玩家点进死路（`edge-cases.md` 的
    「死路不算兜底」）⇒ 直接在候选面收窄。留下的是**能配成对**的牌，故第 2 步恒非空。
    """
    del frame, answers
    colors = _shameng_hand_colors(state, owner)
    paired = {
        card_id
        for ids in _shameng_pairs(colors).values()
        if len(ids) >= 2
        for card_id in ids
    }
    return tuple(card_id for card_id in colors if card_id not in paired)


def _shameng_second_excluded(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[int, ...]:
    """第 2 步的黑名单：第 1 张自己 + 与它**异色**的牌（含无颜色的牌）。"""
    del frame
    colors = _shameng_hand_colors(state, owner)
    first = answers.get("card1") or ()
    if len(first) != 1:
        return tuple(colors)
    first_id = int(first[0])
    first_color = colors.get(first_id)
    if first_color is None:
        return tuple(colors)
    return tuple(
        card_id
        for card_id, color in colors.items()
        if card_id == first_id or color is not first_color
    )


def _shameng_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """【歃盟】的可选目标：**其他存活角色**（座位序；不含自己、不含死者）。"""
    del frame, chosen
    return tuple(p.seat for p in state.players if p.alive and p.seat != owner)


def _shameng_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：本阶段没用过 ∧ 手里有两张同色 ∧ 场上有别的存活角色。"""
    if not _can_offer(state, ctx):
        return current
    if not _shameng_has_pair(state, ctx.subject):
        return current
    if not _shameng_targets(state, None, ctx.subject, ()):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _shameng_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：弃两张（同色）→ 目标摸 2 → 自己摸 3；三段各一个帧内游标。

    顺序由牌面「然后」定：**目标先摸、自己后摸**。搬牌 / 摸牌都会内联派发钩子
    （"失去牌后" / "获得牌后"）并可能挂起 ⇒ 每段跑前先查游标、跑前置游标
    （`Engine.draw_for_hand` 的 docstring 逐字要求的姿势）。
    """
    owner = int(frame.data["source"])
    target = int(answers["seat"][0])
    cards = tuple(int(card_id) for card_id in answers["card1"]) + tuple(
        int(card_id) for card_id in answers["card2"]
    )
    if not frame.data.get(_SHAMENG_PAID):
        frame.data[_SHAMENG_PAID] = True
        if _move_to_discard(host, frame, cards, owner=owner, key="shameng:cost") == "stay":
            return "stay"
    if not frame.data.get(_SHAMENG_TARGET_DRAWN):
        frame.data[_SHAMENG_TARGET_DRAWN] = True
        if host.draw_for_hand(frame, target, SHAMENG_TARGET_DRAW) == "stay":
            return "stay"
    if not frame.data.get(_SHAMENG_SELF_DRAWN):
        frame.data[_SHAMENG_SELF_DRAWN] = True
        if host.draw_for_hand(frame, owner, SHAMENG_SELF_DRAW) == "stay":
            return "stay"
    return None


SHAMENG_FLOW = SkillFlow(
    name="shameng",
    steps=(
        # 成本第 1 张：只铺"有同色伙伴"的手牌（`_shameng_first_excluded` 的黑名单）。
        PickCards(
            zones=(Zone.HAND,),
            lo=1,
            hi=1,
            key="card1",
            exclude_cards=_shameng_first_excluded,
        ),
        # 成本第 2 张：只铺与第 1 张**同色**的手牌（异色 + 第 1 张自己都排除）。
        PickCards(
            zones=(Zone.HAND,),
            lo=1,
            hi=1,
            key="card2",
            exclude_cards=_shameng_second_excluded,
        ),
        PickSeats(lo=1, hi=1, pool=_shameng_targets, key="seat"),
    ),
    effect=_shameng_effect,
)
"""【歃盟】的三步流水线：选第 1 张 → 选同色第 2 张 → 选一名其他角色。

`once_per_phase` 取缺省 `True`（执行器在 `effect` 前落 `_USED`）；任一步 `Pass` ⇒
整条取消、零副作用、阶段位不落 ⇒ 同一阶段可再发动（Q3=A）。
"""

_SHAMENG = ActiveSkill(
    CHENZHEN,
    "shameng",
    _shameng_offers,
    flow=SHAMENG_FLOW,
    # 首步选**自己的手牌** ⇒ 清单渲得出，翻预发动（`shapes.md` §4 准入表第 1 行）。
    preactivated=True,
    requirement=_SHAMENG_REQUIREMENT,
    step_requirements={
        # 实时询问的选牌步恒读 `"card"`（两次共用这一句，见本段注释）；
        # 清单三行按步骤 key 取。
        "card": _SHAMENG_CARD_REQUIREMENT,
        "card1": "选择第 1 张手牌（要与另一张手牌颜色相同）",
        "card2": "选择与第 1 张颜色相同的第 2 张手牌",
        "seat": "选择一名其他角色：其摸两张牌，然后你摸三张牌",
    },
)
"""陈震【歃盟】：A 族主动技 + 三步流水线（首步选自己的手牌 ⇒ 翻预发动）。"""


# ---------------------------------------------------------------------------
# 刘焉【立牧】（SP武将组8；sp8-liuyan 票 01；用户 2026-11-17 签 Q1 = R1）
#
# 牌面（OL 现行，逐字；账本 L963「技能文本以 OL 现行为准」）：
#
#     出牌阶段，你可以将一张方片牌当【乐不思蜀】对自己使用，然后回复1点体力；
#     你的判定区有牌时，你对攻击范围内的其他角色使用牌没有距离和次数限制。
#
# 用户 2026-11-17 签的三条：
#
# - ①「一张方片牌」= **手牌 + 装备区**（区域默认读法；移动版官方攻略：「立牧这个技能方块
#   花色的手牌或者装备都能对自己使用」）；
# - ①「对自己使用」是牌面明文**覆盖**【乐不思蜀】自身的目标规则（规则 §6.11「对一名其他
#   角色使用」）⇒ 不走 ``check_targets``（它按 ``_one_other`` 把自己排除），合法性由技能自己
#   算：**自身判定区已有【乐不思蜀】时 / 判定区被废除时不能发动**（用户逐字口径）。落位仍走
#   既有的转化延时锦囊路径（``transformed_card`` + ``start_use``）——实体来源牌进判定区、
#   ``virtual_judge`` 记映射，判定阶段按虚拟牌结算（与界【国色】同一条路）；
# - ② 读法 **R1**：目标须在攻击范围内（「你对你攻击范围内的其他角色使用牌」= 目标侧闸门），
#   「没有距离限制」只豁免**牌自身的额定距离**（顺 / 兵的距离 1）与次数上限。用户对票面
#   Q2 的裁定：「这个问题本身不成立，因为指定多目标的牌（如非无距离限制）本身就不能指定
#   范围外的角色」——故次数豁免按"目标集合都落在攻击范围内"判，与那条规则自洽。
# ---------------------------------------------------------------------------

LIMU = hero_skill_id("liuyan", "limu")
"""刘焉【立牧】的全限定技能 id。"""

_LIMU_USED = "limu_used"
"""帧私有：这次发动的转化【乐不思蜀】已经开过 ``USE`` 子帧（重入不再开第二次）。"""

_LIMU_RECOVERED = "limu_recovered"
"""帧私有：回复段已经压过 ``RECOVER`` 子帧（"然后"那一段只做一次）。"""

_REQUIREMENT_LIMU = (
    "出牌阶段，你可以将一张方片牌当【乐不思蜀】对自己使用，然后回复1点体力；"
    "你的判定区有牌时，你对攻击范围内的其他角色使用牌没有距离和次数限制"
)
"""【立牧】的牌面逐字（OL 现行；``requirement`` 槽位）。"""


def _limu_diamond_ids(state: GameState, owner: int) -> tuple[int, ...]:
    """手牌 ∪ 装备区里的**方片牌**（区域默认：牌面只写"一张方片牌"）。"""
    player = state.player(owner)
    return tuple(
        card_id
        for card_id in (*player.hand, *player.equip)
        if state.card(card_id).suit == Suit.DIAMOND.value
    )


def _limu_judge_ready(state: GameState, owner: int) -> bool:
    """① 现在能不能把那张转化【乐不思蜀】落到**自己的判定区**。

    两条判据都是**规则层**的，``start_use`` 不校验目标（技能自己算）：

    - 判定区被废除（``zone_sealed``，与 ``check_targets`` ③ 同一条读法：整区全封才算）；
    - 判定区里已有【乐不思蜀】（规则 §11.4 L1272 / §17.10 L1852：判定区不能放两张同名延时
      锦囊）。判定区只装实体牌，转化出来的那张按 ``state.virtual_judge`` 的映射读牌名
      （与界【国色】的"判定区同名"检查同一条判据）。
    """
    player = state.player(owner)
    if zone_sealed(player, SEALED_ZONE_JUDGE):
        return False
    for card_id in player.judge:
        effective = state.virtual_judge.get(card_id) or state.card(card_id)
        if effective.type == "indulgence":
            return False
    return True


def _limu_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：出牌阶段 + 本人 + 有方片牌 + 判定区能落（无同名 / 未废除）。

    牌面**没有**「出牌阶段限一次」（官方攻略：「出牌阶段方块牌当乐不思蜀也不是只能发动
    一次」）⇒ ``once_per_phase=False``；真正的闸是"判定区不能有两张同名"（见
    :func:`_limu_judge_ready`），故它落在**候选阶段**而不是发动后取消。
    """
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if not _limu_diamond_ids(state, ctx.subject):
        return current
    if not _limu_judge_ready(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _limu_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：方片牌 → 当【乐不思蜀】对自己使用 → **然后**回复 1 点体力。

    两段各一个帧内游标（"然后"的落点）：``start_use`` 压着 ``USE`` 子帧 ⇒ 先 ``return
    "stay"``，等这次使用结算完（判定区已落位）才在重入里压 ``RECOVER``。故回复那一刻
    立牧② **已经生效**（判定区非空），这是可观测次序。
    """
    state = host.state
    owner = int(frame.data["source"])
    if not frame.data.get(_LIMU_USED):
        if not _limu_judge_ready(state, owner):
            return None
        picks = tuple(int(card_id) for card_id in (answers.get("card") or ()))
        if not picks:
            return None
        frame.data[_LIMU_USED] = True
        host.start_use(
            transformed_card(state, (picks[0],), "indulgence"),
            source=owner,
            targets=(owner,),
            use_timing=Timing.PHASE_PLAY_IDLE,
        )
        return "stay"
    if not frame.data.get(_LIMU_RECOVERED):
        frame.data[_LIMU_RECOVERED] = True
        _push_recover(host, frame, source=owner, target=owner)
    return None


LIMU_FLOW = SkillFlow(
    name="limu",
    steps=(
        # 「一张方片牌」= 手牌 ∪ 装备区、只铺方片：花色白名单由步骤语言回答（`suits`），
        # 故清单 / 校验器 / 执行器看到的是**同一份**候选，玩家可以"点技能 → 选源牌 → 确认"
        # 一次提交（与【奇袭】同一个预发动入口），不必先提交发动再答一步询问。
        PickCards(
            zones=(Zone.HAND, Zone.EQUIP),
            lo=1,
            hi=1,
            key="card",
            suits=(Suit.DIAMOND.value,),
        ),
    ),
    effect=_limu_effect,
    once_per_phase=False,
)
"""【立牧】的单步流水线：选方片牌 → 使用 + 回复（"没有出牌阶段限一次"）。"""


def _limu_range_exempt(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """``TARGET_RANGE_EXEMPT``：判定区有牌时，②「没有距离限制」只豁免**牌自身的额定距离**。

    读法 R1（用户 2026-11-17 签）：豁免集 = **攻击范围内的其他存活座位**（
    :func:`~sgs.effects.targets_within_attack_range`）。求值点在 ``check_targets`` 的 ②、
    在 ③④⑤ **之前**：对【杀】它只是 no-op（攻击范围判据本来就这么判），对【顺手牵羊】/
    【兵粮寸断】它跳过"距离 ≤ 1"那条额定距离 —— 故"攻击范围内但距离 > 1"的目标变得可用，
    "攻击范围外"的目标仍不可用（闸门先筛人）。
    """
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    if not state.player(ctx.owner).judge:
        return current
    seats = targets_within_attack_range(state, ctx.subject)
    return tuple(dict.fromkeys((*current, *seats)))


def _limu_count_exempt(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """``COUNT_EXEMPT``：判定区有牌时，②「没有次数限制」按**这次使用的目标集合**豁免。

    用户对票面 Q2 的裁定：多目标牌本来就只能在攻击范围内选目标（方天画戟的 3 个目标仍在
    攻击范围内）⇒ 条件 = **全部目标都是攻击范围内的其他角色**；目标集合里出现任何一个
    范围外的座位就照常计次（与【雄乱】的目标集合判据同形）。只对自己使用的牌（【酒】）
    不在"其他角色"里 ⇒ 不豁免。
    """
    if ctx.owner != ctx.subject or not ctx.use_targets:
        return current
    if not state.player(ctx.owner).judge:
        return current
    others = tuple(seat for seat in ctx.use_targets if seat != ctx.subject)
    if not others:
        return current
    reachable = set(targets_within_attack_range(state, ctx.subject))
    if any(seat not in reachable for seat in others):
        return current
    return True


_LIMU = ActiveSkill(
    "liuyan",
    "limu",
    _limu_offers,
    flow=LIMU_FLOW,
    # 首步是"选自己的方片牌" ⇒ 清单渲得出，翻预发动（`shapes.md` §4 准入表第 1 行）：
    # 玩家点技能按钮直接进预发动、选源牌后确认，与【奇袭】同一个入口。
    preactivated=True,
    extra_modifiers=(
        Modifier(ModifierPoint.TARGET_RANGE_EXEMPT, _limu_range_exempt),
        Modifier(ModifierPoint.COUNT_EXEMPT, _limu_count_exempt),
    ),
    requirement=_REQUIREMENT_LIMU,
    step_requirements={"card": "选择一张方片牌（手牌 / 装备区）当【乐不思蜀】对自己使用"},
)
"""刘焉【立牧】：A 族主动技（查看 / 选牌都由提交点手写）+ 两个常驻修饰器。"""


# ---------------------------------------------------------------------------
# 兵势篇-节包·势赵云【武翊】（bingshi-jie 票 01；用户 2026-11-18 签 Q1–Q13）
#
# 牌面（移动版官网逐字）：
#
#     若你从手牌使用或打出过的基本牌牌名数大于等于：1.每轮限一次，你可视为使用一张
#     【杀】或【闪】。2.你使用基本牌无次数限制。3.你使用基本牌无距离限制。4.将你的
#     手牌数固定为4。
#
# **四档各一张脸，必须住同一条声明**（同 id 的两条 ``SkillDef`` 会被 ``CATALOG`` 的字典
# 推导静默覆盖 ⇒ 掉一半，`shapes.md` §3.9）：
#
# - ① A 族流水线（选目标 → 视为使用【杀】）+ **提供者**（【闪】窗口，``ProviderWindows``）；
# - ② ``COUNT_LIMIT`` 返回 ``None``（使用基本牌无次数限制）；
# - ③ ``TARGET_RANGE_EXEMPT`` 追加全部存活座位（使用基本牌无距离限制）；
# - ④ ``MOVE_AFTER`` 强制钩子：手牌数偏离 4 ⇒ 回填（多于 4 **由自己选弃**、少于 4 摸到 4）。
#
# X（去重牌名数）走 ``USE_ON_USE`` / ``PLAY_ON_PLAY`` 两条强制钩子，读帧上的 ``from_hand``
# ——「从手牌」这一条判据引擎已经给出（``_card_from_hand``，转化牌按"有一张来源在手牌"、
# 纯虚拟牌恒 False），技能侧不再自己数来源牌。
#
# 用户裁定的四处（票面「用户裁定」表）：
#
# - **Q1 = A**：牌名只数【杀】【闪】【桃】【酒】四种；属性【杀】（火 / 雷 / 转化产物）并入
#   【杀】——判据走 :func:`~sgs.effects.is_slash` 的**族**口径（M5-05b），四个牌名因此与
#   牌面的四级梯一一对应；
# - **Q2 = A**：① 的两个窗口**共用**「每轮限一次」（同一个 ``round_use_counts`` 键）；
# - **Q3 = 直接不给出闪选项**：出牌阶段只有【杀】一项 —— 【闪】此刻走不通使用规则
#   （规则 §17.11：只有被【杀】要求响应时才"使用"【闪】），列出来就是一条死路；
# - **Q9 = 不清零**：X 住 ``Player.wuyi_names``（座位事实，失去 / 重新获得技能不清）。
# ---------------------------------------------------------------------------

SHI_ZHAOYUN = "shi_zhaoyun"
"""势赵云（兵势篇-节包；真名赵云，与标准 / 界赵云版本并存）的武将 id。"""

WUYI = hero_skill_id(SHI_ZHAOYUN, "wuyi")
"""【武翊】的全限定技能 id。"""

WUYI_FIXED_HAND = 4
"""④「将你的手牌数固定为4」的那个 4（终值，不是"至多"）。"""

WUYI_ROUND_LIMIT = 1
"""①「每轮限一次」：两个窗口（出牌阶段 / 【闪】窗口）**共用**这一个额度。"""

WUYI_TIERS: tuple[int, ...] = (1, 2, 3, 4)
"""四档的解锁门槛（去重牌名数 ≥ N 即解锁第 N 档）。"""

_WUYI_STARTED = "wuyi_started"
"""帧私有：这一次发动已经开出虚拟【杀】（重入不重复 ``start_use``）。"""

_WUYI_PICKED = "wuyi_picked"
"""帧私有：④ 回填时选中的要弃的那批牌（搬牌挂起后续跑不重问）。"""

_WUYI_ASK_KEY = "wuyi_ask_key"
"""帧私有：④ 这一轮"弃置至 4"用的询问名。

**必须逐轮不同**：`ask_selection` 的答案按 `(owner, key)` 在**帧内**缓存，而重铸这类
"同一条帧里先失去一张、再摸一张"的动作会让 ④ 连跑两次（第一次补齐到 4、第二次手牌 5
要弃 1）。共用同一个 key ⇒ 第二次直接命中第一次的答案（那几张牌已经不在手里），表现为
"手牌 5 了却没有弃牌询问"（用户 2026-11-18 实机报障的根因）。故每次回填取一个新序号，重入
（挂起续跑）时沿用 :data:`_WUYI_ASK_SEQ` 记下的那一份。"""

_WUYI_ASK_SEQ = "wuyi_ask_seq"
"""帧私有：本帧已经用过几个询问名（单调 +1；挂在帧上，不跨帧）。"""

_ASK_WUYI_DISCARD = "hero.shi_zhaoyun.wuyi.discard"
"""询问位置（手写回调的 ``AskIdentity``）：④ 的"弃置至 4 张"。"""


def _wuyi_name_of(state: GameState, card: CardRef) -> str | None:
    """这张牌算哪一个**基本牌牌名**；不是基本牌 ⇒ ``None``。

    **属性【杀】并入【杀】**（用户 2026-11-18 签 Q1 = A）：族判据读
    :func:`~sgs.effects.is_slash`（与【勤政】的 3 的倍数档、`test_card_family_sites.py`
    同源），故普通 / 火 / 雷 / 转化的【杀】只占一个牌名；其余基本牌按 ``CardRef.type``
    取（``dodge`` / ``peach`` / ``wine``）。大类由内容包回答，与"这张牌是不是基本牌"的
    其余判据同一处真源（``card_category``）。
    """
    if card_category(state.pack_id, card.type) is not Category.BASIC:
        return None
    if is_slash(behavior_for(card)):
        return "slash"
    return card.type


def _wuyi_names(state: GameState, seat: int) -> tuple[str, ...]:
    """``seat`` 的 X 的底账（去重牌名，首次出现序）。"""
    return state.player(seat).wuyi_names


def _wuyi_unlocked(state: GameState, seat: int, tier: int) -> bool:
    """X ≥ ``tier``（第 ``tier`` 档已解锁）。"""
    return len(_wuyi_names(state, seat)) >= tier


def _wuyi_fix_hand(host: Any, frame: Any, owner: int) -> Any:
    """④ 的回填：把手牌数拉回 4（多于 4 由自己选弃、少于 4 摸到 4）。

    两条支路的**差值都在调用那一刻现算**（动态量，不在解锁时快照）：

    - **少于 4**：``draw_for_hand`` 一次摸够（短摸 ⇒ 既有"重洗弃牌堆 / 两堆皆空即平局"
      口径，用户 Q4 = A）；它可能内联挂起（"获得牌后"的钩子），返回 ``"stay"`` 时原样上抛；
    - **多于 4**：``ask_selection``（自己的手牌是**可见槽**，与【镇骨】的弃置支路同一形态）
      让本人点出要弃的牌，再经 ``move_in_frame`` 进弃牌堆（``MoveReason.DISCARD``，故
      【连营】一类"失去牌后"钩子照常触发）。

    **收敛性**：两条支路都一步到位（一次摸够 / 一次弃够），所以这一次移动的
    ``MOVE_AFTER`` 再派发到本函数时手牌已经是 4 ⇒ 条件不成立、不会递归；重入（挂起续跑）
    由 ``frame.data[_WUYI_PICKED]`` 与 ``move_in_frame`` 自己的 ``_OPERATION_CURSOR`` 兜住。
    """
    state = host.state
    if not _wuyi_unlocked(state, owner, WUYI_FIXED_HAND):
        return None
    hand = len(state.player(owner).hand)
    if hand == WUYI_FIXED_HAND:
        return None
    if hand < WUYI_FIXED_HAND:
        if host.draw_for_hand(frame, owner, WUYI_FIXED_HAND - hand) == "stay":
            return "stay"
        return None
    excess = hand - WUYI_FIXED_HAND
    picked = frame.data.get(_WUYI_PICKED)
    if picked is None:
        ask_key = frame.data.get(_WUYI_ASK_KEY)
        if ask_key is None:
            seq = int(frame.data.get(_WUYI_ASK_SEQ, 0))
            ask_key = f"wuyi:discard:{seq}"
            frame.data[_WUYI_ASK_SEQ] = seq + 1
            frame.data[_WUYI_ASK_KEY] = ask_key
        answer = host.ask_selection(
            frame,
            owner=_ASK_WUYI_DISCARD,
            key=ask_key,
            actor=owner,
            timing=Timing.MOVE_AFTER,
            spec=SelectionSpec(
                zones=(Zone.HAND,), total=(excess, excess), optional=False
            ),
            # 应答的是**手牌持有者本人** ⇒ 可见槽（与【镇骨】的弃置支路同一口径）。
            build_face=lambda: host.selection_face(
                owner, (Zone.HAND,), reveal_hand=True
            ),
        )
        if host.suspended(answer):
            return "stay"
        picked = tuple(int(card_id) for card_id in answer)
        frame.data[_WUYI_PICKED] = picked
    if picked:
        if (
            host.move_in_frame(
                frame,
                state.refs(picked),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=owner,
                actor=owner,
            )
            == "stay"
        ):
            return "stay"
    frame.data.pop(_WUYI_PICKED, None)
    frame.data.pop(_WUYI_ASK_KEY, None)
    return None


def _wuyi_condition(host: Any, frame: Any) -> bool:
    """X 的计数条件：**持有者本人** ∧ 从手牌 ∧ 是基本牌（使用 / 打出共用）。

    「打出」也数（牌面写「使用或打出」）：同一张牌只会走 ``start_use`` 与 ``play_card``
    其中一条（两入口互斥），故两条钩子各接一半不会重复计数。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    if not frame.data.get("from_hand"):
        return False
    card = frame.data.get("card")
    return card is not None and _wuyi_name_of(host.state, card) is not None


def _wuyi_note_used(host: Any, frame: Any) -> Any:
    """计数钩子：把新牌名记进 ``Player.wuyi_names``，然后**顺手回填一次手牌**。

    「首次达到武翊4时也要调整为4」（用户注意 1）落在后半句：**使用**一张牌时，实体牌在
    ``use_choose_target`` 里就已经离开手牌（``steps.py`` 的 ``move_used_card_to_processing``
    在 ``use_on_use`` **之前**），故那一次 ``MOVE_AFTER`` 上的 X 还是旧值、回填不会发生；
    等本钩子把 X 抬到 4，手牌已经是 3 ⇒ 必须在这里补一次回填。**打出**相反：``PLAY_ON_PLAY``
    先派发、之后才搬牌（``play_on_play``），那时手牌还含这张牌，回填是 no-op，随后的
    ``MOVE_AFTER`` 会接过它。两处共用同一个幂等的 :func:`_wuyi_fix_hand`。
    """
    state = host.state
    owner = int(frame.data["skill_owner"])
    card = frame.data["card"]
    name = _wuyi_name_of(state, card)
    if name is not None and name not in state.player(owner).wuyi_names:
        state.player(owner).wuyi_names = (*state.player(owner).wuyi_names, name)
    return _wuyi_fix_hand(host, frame, owner)


def _wuyi_hand_moved_condition(host: Any, frame: Any) -> bool:
    """④ 的触发条件：这次移动**动过我的手牌** ∧ X ≥ 4 ∧ 手牌数此刻不是 4。

    两个判据：``gains_card``（进手牌区）与 :func:`~sgs.skills.move_after.hand_loss`（牌离开
    手牌区；票 11 起含使用装备牌——「动过手牌」的另一半，不读只认「失去牌」的 ``loses_card``）。
    回填自己那一次移动（摸到 4 / 弃到 4）因此条件不成立 —— 收敛。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    event = move_event(frame)
    if event is None:
        return False
    if not (gains_card(event, owner) or hand_loss(event, owner)):
        return False
    if not _wuyi_unlocked(host.state, owner, WUYI_FIXED_HAND):
        return False
    return len(host.state.player(owner).hand) != WUYI_FIXED_HAND


def _wuyi_hand_moved(host: Any, frame: Any) -> Any:
    """④ 的强制钩子：手牌数一偏离 4 就回填（不问"是否发动"——牌面没有「可以」）。"""
    return _wuyi_fix_hand(host, frame, int(frame.data["skill_owner"]))


def _wuyi_slash_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """①「视为使用一张【杀】」的目标池 = 与真牌**同一条** ``check_targets`` 链。

    ③（无距离限制）在这里自动生效：它是 ``TARGET_RANGE_EXEMPT`` 修饰器，求值点就在
    ``check_targets`` 的 ②。故 X = 1 / 2 时虚拟【杀】照常受距离约束，X ≥ 3 时不再查。
    """
    del frame, chosen
    return check_targets(state, owner, pure_virtual_card(state, "slash"))


def _wuyi_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """① 的出牌阶段候选：X ≥ 1 ∧ 本轮没用过 ∧ 有合法目标 ∧ 虚拟【杀】未超次数。

    四个闸门都在**候选阶段**判（付不起 / 用不了就不产出），故玩家看不到一条点了会取消的
    入口。次数闸门读 :func:`~sgs.effects.check_count`：X = 1 时它照常受本回合【杀】次数
    限制（②只在 X ≥ 2 才放开），X ≥ 2 时该闸恒假。
    """
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if not _wuyi_unlocked(state, ctx.subject, WUYI_TIERS[0]):
        return current
    if round_skill_uses(state, ctx.subject, ctx.skill_id) >= WUYI_ROUND_LIMIT:
        return current
    card = pure_virtual_card(state, "slash")
    if check_count(state, ctx.subject, card):
        return current
    if not check_targets(state, ctx.subject, card):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _wuyi_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """① 的提交点：扣掉本轮额度 → 视为使用一张【杀】（纯虚拟牌，无来源）。

    额度在 ``start_use`` **之前**落（``mark_round_skill_used``）：这一次使用即使被【闪】
    抵消也已经用掉——与「每轮限一次」的既有读法同形（只数成功发动）。
    """
    owner = int(frame.data["source"])
    if frame.data.get(_WUYI_STARTED):
        return None
    target = int(answers["seat"][0])
    frame.data[_WUYI_STARTED] = True
    mark_round_skill_used(host.state, owner, WUYI)
    host.start_use(
        pure_virtual_card(host.state, "slash"),
        source=owner,
        targets=(target,),
        use_timing=Timing.PHASE_PLAY_IDLE,
    )
    return None


WUYI_FLOW = SkillFlow(
    name="wuyi",
    steps=(PickSeats(lo=1, hi=1, pool=_wuyi_slash_targets, key="seat"),),
    effect=_wuyi_effect,
    # 「每轮限一次」由 `round_use_counts` 自己数，不走阶段位（`_USED` 是"出牌阶段限一次"）。
    once_per_phase=False,
)
"""① 的单步流水线：选目标 → 视为使用一张【杀】（目标池 = 真牌同一条判据链）。"""


def _wuyi_unlimited_basics(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """②「你使用基本牌无次数限制」（``COUNT_LIMIT``；``None`` = 无限制）。

    只作用于**持有者自己使用的基本牌**（``ctx.owner == ctx.subject`` ∧ 大类是基本牌）：
    对【杀】放开 1 张的额度、【酒】放开 1 张的额度；锦囊 / 装备一字不动。
    """
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    if not _wuyi_unlocked(state, ctx.owner, WUYI_TIERS[1]):
        return current
    if card_category(state.pack_id, ctx.card.type) is not Category.BASIC:
        return current
    return None


def _wuyi_range_exempt(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """③「你使用基本牌无距离限制」（``TARGET_RANGE_EXEMPT``：追加全部存活座位）。

    求值点在 ``check_targets`` 的 ②，**在 ③④⑤ 之前**（`shapes.md` §3.3）：被豁免的座位
    只是跳过距离 / 攻击范围两条判据，延时锦囊封印、附加谓词、``TARGET_POOL`` 链照常跑
    ——故"无距离"不会让任何本来非法的座位复活（例如判定区已落同名延时锦囊的角色）。
    """
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    if not _wuyi_unlocked(state, ctx.owner, WUYI_TIERS[2]):
        return current
    if card_category(state.pack_id, ctx.card.type) is not Category.BASIC:
        return current
    return tuple(dict.fromkeys((*current, *alive_seats(state))))


def _wuyi_dodge_payable(
    state: GameState, ctx: ModifierContext, required: str
) -> bool:
    """①（【闪】窗口）付得起：X ≥ 1 ∧ 本轮额度未用完 ∧ 这一问是"**使用**"而非"打出"。

    牌面写「视为**使用**一张【闪】」（用户 2026-11-18 复核：只能使用、不能打出），故
    【万箭齐发】的"打出【闪】"必须挡掉——它与【闪】窗口共用 `CandidateScope.DODGE`
    （`CARD_REQUEST_WINDOWS` 的 `arrow_barrage` 行：同一 scope、不同 `modes`），而
    `_dodge` 的候选载荷**不带** mode 事实、`_respond` 那条会填 ``respond_mode``。
    故"填了 mode = 打出窗口"⇒ 这里闭嘴。【八卦阵】/【八阵】不受影响：它们的牌面写
    「使用**或打出**」。
    """
    if not _wuyi_unlocked(state, ctx.subject, WUYI_TIERS[0]):
        return False
    if round_skill_uses(state, ctx.subject, ctx.skill_id) >= WUYI_ROUND_LIMIT:
        return False
    if ctx.respond_mode is not None:
        return False
    return satisfies_required(virtual_dodge(state), required)


WUYI_PROVIDER_WINDOWS = ProviderWindows(
    # ① 的**响应面只有一扇**：被【杀】要求"**使用**一张【闪】"的那个窗口（`dodge`）。
    #
    # 牌面写的是「视为**使用**」——用户 2026-11-18 复核后明确「武翊确实只能使用而非打出」
    # （先按"南蛮 / 万箭 / 决斗里也该能点出来"放开过四扇，同日回退）。故【万箭齐发】的
    # "**打出**【闪】"（`arrow_barrage`）与【南蛮】/【决斗】的"打出【杀】"都不参与：
    # 它们与【闪】窗口共用 `CandidateScope.DODGE` / `RESPOND`，靠 `respond_mode` 分辨
    # （`_dodge` 那扇**不带** mode 事实，`_respond` 那几扇带 ``PLAY``）。
    #
    # `borrowed_sword` / `luanwu` 也不参与：那两扇要的是"**使用**一张【杀】打向窗外定死的
    # 座位"，而提供者的产物由窗口直接 `start_use`（`ops.resolve_borrowed_sword` 的
    # `_use_at_bn`）——那里**不重查**距离，接进去会凭空多出一条"够不着也能打"的路。
    # 要接它们，先给那扇窗口补"产物是否够得着 Bn"的判据（与界【渐营】② 当年删掉的
    # `forced_use_targets` 同一条）。
    keys=("dodge",),
    can_pay=_wuyi_dodge_payable,
)
"""①（【闪】窗口）的提供者窗口声明：候选追加只有 `ProviderWindows.offers` 这一份实现。"""


def wuyi_provider(host: Any, frame: Any, actor: int, timing: Timing) -> Control:
    """提供者受理：【闪】窗口点【武翊】⇒ 交出一张**纯虚拟【闪】**，扣掉本轮额度。

    与出牌阶段入口（A 族流水线）是**同一条声明**的两条路，共用
    ``round_use_counts`` 的那一个额度（用户 W1 Q2 = A）。产物交给窗口
    （``provider_deliver``）：由窗口自己 ``start_use``，"视为使用【闪】仍是**一次**使用"
    的既有读法因此与【八卦阵】/【八阵】逐字相同。
    """
    # 惰性 import：`lord_request` 反向依赖 `catalog`（本模块由 catalog 末尾导入），
    # 模块级 import 会成环（与 `guohuo_provider` / `jie_jianying_provider` 同一理由）。
    from .lord_request import provider_deliver, provider_give_up

    state = host.state
    if not _wuyi_unlocked(state, actor, WUYI_TIERS[0]) or (
        round_skill_uses(state, actor, WUYI) >= WUYI_ROUND_LIMIT
    ):
        # 候选侧已经按同一条判据挡过；走到这里说明窗口硬派发了一次 ⇒ 零副作用地放弃。
        provider_give_up(frame)
        return None
    mark_round_skill_used(state, actor, WUYI)
    provider_deliver(frame, virtual_dodge(state))
    return None


_WUYI = ActiveSkill(
    SHI_ZHAOYUN,
    "wuyi",
    _wuyi_offers,
    flow=WUYI_FLOW,
    # 首步是座位步、池由 `check_targets` 保证非空（`offers` 已经判过一遍）⇒ 清单渲得出，
    # 翻预发动（`shapes.md` §4 的准入表第 3 行）。
    preactivated=True,
    hooks=(
        # ① 的计数（使用 / 打出各一半）+ ④ 的"首次到 4 也回填"。
        Hook(Timing.USE_ON_USE, handler=_wuyi_note_used, condition=_wuyi_condition, forced=True),
        Hook(Timing.PLAY_ON_PLAY, handler=_wuyi_note_used, condition=_wuyi_condition, forced=True),
        # ④ 的日常回填（获得 / 失去手牌时）。
        Hook(
            Timing.MOVE_AFTER,
            handler=_wuyi_hand_moved,
            condition=_wuyi_hand_moved_condition,
            forced=True,
        ),
    ),
    extra_modifiers=(
        Modifier(ModifierPoint.COUNT_LIMIT, _wuyi_unlimited_basics),
        Modifier(ModifierPoint.TARGET_RANGE_EXEMPT, _wuyi_range_exempt),
        Modifier(ModifierPoint.CANDIDATES, WUYI_PROVIDER_WINDOWS.offers),
    ),
    requirement=(
        "若你从手牌使用或打出过的基本牌牌名数大于等于：1.每轮限一次，你可视为使用一张"
        "【杀】或【闪】；2.你使用基本牌无次数限制；3.你使用基本牌无距离限制；"
        "4.将你的手牌数固定为4"
    ),
    step_requirements={
        "seat": "选择视为使用【杀】的目标",
        # 用户 2026-11-18 逐字：④ 的回填选牌提示写成"将手牌数调整为4张"（不是通用的
        # "从选择面里选择要交出的牌"）——它就是牌面的第 4 条原文。
        "card": "将手牌数调整为4张",
    },
    # 每轮限一次：`round_limit_present()` 读这一位才会把 `turn_change` 落进记录流。
    per_round_limit=True,
    # ④「将你的手牌数固定为4」的声明面：弃牌阶段据此"只做一次弃置"（否则回填会死循环）。
    # 查询期现算（X ≥ 4 才算固定住），故给的是回调而不是常量。
    fixed_hand_count=lambda state, seat: (
        WUYI_FIXED_HAND if _wuyi_unlocked(state, seat, WUYI_TIERS[3]) else None
    ),
    # skill-display 的既有登记面：座位常驻标签「武翊 X」（数据在 `BADGE_PROVIDERS`）。
    badge=BadgeKind.WINDOW,
)
"""势赵云【武翊】的完整声明（四档 + 两个窗口 + 计数与回填钩子，同一个技能 id）。"""


# ---------------------------------------------------------------------------
# SP武将组8·鲁芝【卫境】（sp8-luzhi 票 01；用户 2026-12-13 一次签 Q2 / Q5–Q7）
#
# 牌面（本地素材逐字 = OL 现行）：
#
#     卫境：每轮限一次，当你需要使用【杀】或【闪】时，你可以视为使用一张普通【杀】或【闪】。
#
# 读法（票面 §2；逐条都有用户裁定或账本行）：
#
# - **Q2 = 「当你需要使用」两个入口都算**：「需要使用 / 打出」这类措辞**一定同时含出牌阶段
#   主动**（本族流水线）**与被询问时的被动**（提供者面）——一手先例 = 谋刘备【仁德】③
#   （``active.py`` 那段注释逐字：「② 是**两个入口**…」）。反例 = 祢衡【狂才】（牌面无此措辞
#   ⇒ 只有主动入口）。两个入口共用**同一个** ``round_use_counts`` 额度。
# - **Q5 = 主动档只给【杀】**：【闪】在出牌阶段走不通完整使用规则（规则 §17.11：只有被【杀】
#   要求响应时才"使用"【闪】）⇒ 主动档列出它就是一条死路（与【武翊】Q3 同一条裁定）。
# - **Q6 = 三扇「打出」窗口一律不接**：【万箭齐发】的「打出【闪】」、【南蛮入侵】/【决斗】的
#   「打出【杀】」都是 ``RespondMode.PLAY``；牌面写的是「**使用**」⇒ 判据与【武翊】同一句
#   （``ctx.respond_mode is not None`` ⇒ 闭嘴）。故窗口只声明五扇 ``USE`` 档：
#   ``dodge`` + 四扇"使用【杀】"（借刀 / 乱武 / 两个挑衅）。
# - **Q7 = 主动档那张虚拟【杀】吃出牌阶段次数**（``check_count`` 进候选闸门、``start_use``
#   用缺省 ``counts=True``）：它发生在出牌阶段的空闲时点，故照规则 §16.4 计入次数；被动窗口里
#   的响应本来就不读出牌阶段次数（W5-04）。
#
# 产物（Q6 的账本行同源）：一律**纯虚拟牌**——【闪】或**普通**【杀】（无属性、无花色 / 点数，
# 不进弃牌堆、【奸雄】拿不到）。借刀类窗口要的是一张**够得着 Bn** 的【杀】，故 ``can_pay``
# 复用真牌同一条判据 ``forced_use_targets``（与【蛊惑】同一姿态），不凭空造"够不着也能打"。
# ---------------------------------------------------------------------------

LUZHI = "lu_zhi"
"""鲁芝的武将 id（数据表 ``heroes.sp8.json`` 的 ``id``）。"""

WEIJING = hero_skill_id(LUZHI, "weijing")
"""鲁芝【卫境】的全限定技能 id。"""

WEIJING_ROUND_LIMIT = 1
"""「每轮限一次」：主动档与五扇窗口的被动档**共用**这一个额度。"""

_REQUIREMENT_WEIJING = (
    "每轮限一次，当你需要使用【杀】或【闪】时，你可以视为使用一张普通【杀】或【闪】。"
)
"""【卫境】的牌面逐字（本地素材；``requirement`` 槽位）。"""

_WEIJING_STARTED = "weijing_started"
"""帧私有：这一次发动已经开出虚拟【杀】（重入不重复 ``start_use``）。"""


def _weijing_product(
    state: GameState, required: str
) -> CardRef | None:
    """这一扇窗口要的牌 → 本技能的产物（**纯虚拟牌**）；给不出 ⇒ ``None``。

    - ``required == "dodge"`` ⇒ 纯虚拟【闪】；
    - ``required`` 是【杀】族（``satisfies_required`` 的族口径）⇒ 纯虚拟**普通**【杀】。
      属性【杀】（火 / 雷）不在本技能的牌面里：「普通【杀】」是有属性【杀】之外的。

    判据全程走共享闸门 :func:`~sgs.effects.satisfies_required`，不另写"什么牌能当什么牌"。
    """
    dodge = virtual_dodge(state)
    if satisfies_required(dodge, required):
        return dodge
    slash = pure_virtual_card(state, "slash")
    if satisfies_required(slash, required):
        return slash
    return None


def _weijing_payable(state: GameState, ctx: ModifierContext, required: str) -> bool:
    """提供者的"付得起"谓词：本轮额度未用 ∧ 产物能当这一问的牌 ∧（借刀类）够得着 Bn。"""
    if round_skill_uses(state, ctx.subject, ctx.skill_id) >= WEIJING_ROUND_LIMIT:
        return False
    if ctx.respond_mode is RespondMode.PLAY:
        # 「**打出**」窗口不接（Q6）：【万箭齐发】的【闪】与【南蛮】/【决斗】的【杀】与
        # 【闪】窗口共用 ``CandidateScope.DODGE`` / ``RESPOND``，只能靠 mode 分辨
        # （与【武翊】`_wuyi_dodge_payable` 同一句判据）。
        return False
    product = _weijing_product(state, required)
    if product is None:
        return False
    if ctx.respond_mode is RespondMode.USE and ctx.respond_targets:
        # 产物是【杀】⇒ "它够不够得着 Bn"是**产物牌**的事实（与真牌候选同一道判据），
        # 不是窗口形状（与【蛊惑】的 `_guohuo_provider_payable` 逐字同一条）。
        if not forced_use_targets(
            state, ctx.subject, product, ctx.respond_targets
        ):
            return False
    return True


WEIJING_PROVIDER_WINDOWS = ProviderWindows(
    # 五扇 `modes=(RespondMode.USE,)` 且要【杀】/【闪】的窗口。三扇「打出」窗口**不接**：
    # `arrow_barrage`（万箭打出【闪】）/ `barbarian_invasion` / `duel`（打出【杀】）——
    # 牌面写「使用」，与【武翊】Q3 同一条裁定。
    # `nullify` / `peach` 要的不是这两张牌，牌名闸门天然排除，故不声明。
    keys=("dodge", "borrowed_sword", "luanwu", "taoxin", "mou_taoxin"),
    can_pay=_weijing_payable,
)
"""【卫境】的提供者窗口声明（被动入口）。"""


def weijing_provider(host: Any, frame: Any, actor: int, timing: Timing) -> Control:
    """提供者受理：点【卫境】⇒ 交出一张纯虚拟【闪】/ 普通【杀】，扣掉本轮额度。

    与主动档是**同一条声明**的两条路，共用 ``round_use_counts`` 的那一个额度。额度在
    ``provider_deliver`` **之前**落（只数成功发动）。产物交给窗口自己消费（借刀类由窗口
    ``start_use`` 打向 Bn），故这里不压帧、不搬牌。
    """
    # 惰性 import：`lord_request` 反向依赖 `catalog`（本模块由 catalog 末尾导入），
    # 模块级 import 会成环（与 `guohuo_provider` / `wuyi_provider` 同一理由）。
    from .lord_request import provider_deliver, provider_give_up, provider_required

    state = host.state
    if round_skill_uses(state, actor, WEIJING) >= WEIJING_ROUND_LIMIT:
        # 候选侧已经按同一条判据挡过；走到这里说明窗口硬派发了一次 ⇒ 零副作用地放弃。
        provider_give_up(frame)
        return None
    product = _weijing_product(state, provider_required(frame))
    if product is None:
        provider_give_up(frame)
        return None
    mark_round_skill_used(state, actor, WEIJING)
    provider_deliver(frame, product)
    return None


def _weijing_slash_targets(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """主动档「视为使用一张普通【杀】」的目标池：与真牌**同一条** ``check_targets`` 链。"""
    del frame, chosen
    return check_targets(state, owner, pure_virtual_card(state, "slash"))


def _weijing_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """主动档的出牌阶段候选：本轮额度未用 ∧ 还出得了【杀】∧ 有合法目标。

    三个闸门都在**候选阶段**判（付不起 / 用不了就不产出），故玩家看不到一条点了会取消的入口。
    次数闸门读 :func:`~sgs.effects.check_count`（Q7 = 吃出牌阶段次数）。
    """
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if round_skill_uses(state, ctx.subject, ctx.skill_id) >= WEIJING_ROUND_LIMIT:
        return current
    card = pure_virtual_card(state, "slash")
    if check_count(state, ctx.subject, card):
        return current
    if not check_targets(state, ctx.subject, card):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _weijing_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """主动档的提交点：扣掉本轮额度 → 视为使用一张普通【杀】（纯虚拟牌、无来源）。

    额度在 ``start_use`` **之前**落：这一次使用即使被【闪】抵消也已经用掉（与【武翊】
    同一读法：只数成功发动）。``counts`` 用缺省 ``True`` ⇒ 照常计入出牌阶段次数（Q7）。
    """
    owner = int(frame.data["source"])
    if frame.data.get(_WEIJING_STARTED):
        return None
    target = int(answers["seat"][0])
    frame.data[_WEIJING_STARTED] = True
    mark_round_skill_used(host.state, owner, WEIJING)
    host.start_use(
        pure_virtual_card(host.state, "slash"),
        source=owner,
        targets=(target,),
        use_timing=Timing.PHASE_PLAY_IDLE,
    )
    return None


WEIJING_FLOW = SkillFlow(
    name="weijing",
    steps=(PickSeats(lo=1, hi=1, pool=_weijing_slash_targets, key="seat"),),
    effect=_weijing_effect,
    # 「每轮限一次」由 `round_use_counts` 自己数，不走阶段位（`_USED` 是"出牌阶段限一次"）。
    once_per_phase=False,
)
"""【卫境】主动档的单步流水线：选目标 → 视为使用一张普通【杀】。"""

_WEIJING = ActiveSkill(
    LUZHI,
    "weijing",
    _weijing_offers,
    flow=WEIJING_FLOW,
    # 首步是座位步、池由 `check_targets` 保证非空（offers 已判过一遍）⇒ 清单渲得出，翻预发动。
    preactivated=True,
    extra_modifiers=(
        Modifier(ModifierPoint.CANDIDATES, WEIJING_PROVIDER_WINDOWS.offers),
    ),
    requirement=_REQUIREMENT_WEIJING,
    step_requirements={"seat": "选择视为使用【杀】的目标"},
    # 每轮限一次：`round_limit_present()` 读这一位才会把 `turn_change` 落进记录流。
    per_round_limit=True,
)
"""鲁芝【卫境】的完整声明（主动档 A 族流水线 + 五扇窗口的提供者，同一个技能 id）。"""


# ---------------------------------------------------------------------------
# 群英包·「锋势」陆逊【谦逊】（qunying 票 01；用户 2026-11-21 一次签 Q1–Q16）
#
# 牌面（用户 `技能.txt`，逐字）：
#   【谦逊】：出牌阶段各限一次，你可【①弃置所有手牌；②受到一点无来源的火焰伤害；③将一张
#   装备牌当作一张延时类锦囊牌对自己使用】，并执行本回合未被选择过的一项：【①视为使用
#   一张非装备牌；②移动场上一张牌；③从牌堆或弃牌堆中获得一张你指定类型的牌】
#
# 读法（票 01 §3.1 / §4；逐条都有用户裁定或账本行）：
#
# - 三个**代价**各"出牌阶段限一次"（Q10 = A）⇒ 每个出牌阶段至多 3 次发动；三个**效果**
#   "本回合未被选择过"（用户签票时逐字补：**额外出牌阶段刷新代价、但不刷新效果**）⇒ 效果
#   每游戏回合各一次。落点 = `catalog._QIANXUN_COST_MASK`（并入 `_PHASE_STATE_MASK`，
#   出牌阶段起点复位）+ `catalog._QIANXUN_EFFECT_MASK`（`reset_turn_skill_state` 清）。
# - **先付代价、再选效果**（Q11 = A；票 10 按用户第三轮裁定收紧为**两个事件**）：一个预发动
#   只含一个事件 —— 代价事件（选代价 → 结算）先把代价真正付掉，之后技能**再次可发动**、
#   进入效果事件（选效果 → 该效果自己的步骤 → 执行）。效果凑不出候选只作废这个效果，
#   不回退已付的代价（`catalog._QIANXUN_WINDOW` 记"代价已付、效果待选"）。
# - 代价 / 效果是两个事件 ⇒ 它们是**两次发动**、两份清单（`QIANXUN_COST_FLOW` /
#   `QIANXUN_EFFECT_FLOW`），由声明上的 `flow_resolver` 按窗口位选；不是一条清单藏行。
# - 代价③ 的产物由**玩家在【乐不思蜀】/【兵粮寸断】/【闪电】里选**（Q13 = A：用户裁定
#   "此处武将规则大于游戏规则"——本仓按规则 §6.11 L672 / §6.13 L689 把乐 / 兵粮的目标读成
#   "一名**其他**角色"，本技能按牌面放行"对自己"），合法产物集只由**判定区的系统规则**收窄
#   （判定区被废除 / 已有同名牌 ⇒ 那一样不可选）。产物是**转化牌**（继承那张装备牌的花色 /
#   点数，规则 §16.3），用完后随使用链进判定区。
# - 效果① 的产物是**纯虚拟牌**（无来源实体牌 ⇒ 花色 / 点数 / 颜色皆无），牌名池 = 本牌堆
#   真有的**基本牌 + 锦囊牌（含延时类；Q12 = A）**；此刻没有合法目标的名字**列出来但置灰**
#   （同【蛊惑】Q1A 的牌名弹窗）。**花色点数不影响判定**：延时锦囊的判定看的是判定阶段
#   亮出的那张牌，不是这张牌自己（用户纠错）。
# - 效果② = 移动场上一张牌（Q14 = A）：一名角色**装备区 / 判定区**的一张牌 → **另一名**
#   角色的**对应区域**；装备牌 ⇒ 目标同槽必须为空（且该槽未废除）；判定牌 ⇒ 目标判定区
#   不得已有同名牌；源与目的地**不能是同一名角色**；不能进手牌 / 弃牌堆（`MoveReason.LOSE`）。
# - 效果③ = 问「类型」（基本 / 锦囊 / 装备 三大类）→ **牌堆优先随机、没有才从弃牌堆随机**
#   （Q15 = B）：两个入口都按**牌名集合**候选取均匀随机（`Engine.take_named_card_from_deck` /
#   `take_named_card_from_discard`，同一条 `deck_search` 子流）。
# ---------------------------------------------------------------------------

QIANXUN = hero_skill_id("qunying_luxun", "qianxun")
"""群英包·「锋势」陆逊【谦逊】的全限定技能 id（【连营】住 `sgs.skills.hero_qunying`）。"""

QIANXUN_COST_DISCARD = "qianxun_cost_discard"
QIANXUN_COST_DAMAGE = "qianxun_cost_damage"
QIANXUN_COST_EQUIP = "qianxun_cost_equip"
QIANXUN_COSTS: tuple[str, ...] = (
    QIANXUN_COST_DISCARD,
    QIANXUN_COST_DAMAGE,
    QIANXUN_COST_EQUIP,
)
"""三个代价的选项 id（`options.js:OPTION_LABELS` 各一条；顺序 = 牌面 ①②③）。"""

QIANXUN_EFFECT_CARD = "qianxun_effect_card"
QIANXUN_EFFECT_MOVE = "qianxun_effect_move"
QIANXUN_EFFECT_GAIN = "qianxun_effect_gain"
QIANXUN_EFFECTS: tuple[str, ...] = (
    QIANXUN_EFFECT_CARD,
    QIANXUN_EFFECT_MOVE,
    QIANXUN_EFFECT_GAIN,
)
"""三个效果的选项 id（手写 `ask_option` 的 `option_texts` 给中文，见下）。"""

_QIANXUN_COST_INDEX: dict[str, int] = dict(
    {name: index for index, name in enumerate(QIANXUN_COSTS)}
)
_QIANXUN_EFFECT_INDEX: dict[str, int] = dict(
    {name: index for index, name in enumerate(QIANXUN_EFFECTS)}
)

# 选项的中文标签**只有一份**：`tools/sgs_web/static/options.js:OPTION_LABELS`（六个选项
# id 全登记在那里）。票 03b 之前引擎侧另有一份 `QIANXUN_*_TEXTS` 供手写 `ask_option` 用；
# 效果 / 代价都变成流水线的 `PickOption` 之后那份没有读取方了，已删——同时它自己的
# docstring 说"不给 OPTION_LABELS 加名字"，而实测那张表里这六条本来就在（票 01 加过），
# 两份真源留一份。

_QIANXUN_GAIN_TYPES: tuple[tuple[str, str], ...] = (
    ("basic", "基本牌"),
    ("trick", "锦囊牌"),
    ("equipment", "装备牌"),
)
"""效果③ 的「类型」三档（`sgs.data.Category` 的三大类；牌面写"你指定类型"）。"""

_QIANXUN_DELAYED: tuple[str, ...] = ("indulgence", "supply_shortage", "lightning")
"""代价③ 可选的三个延时锦囊牌型 id（Q13 = A：乐不思蜀 / 兵粮寸断 / 闪电）。"""

# 帧私有游标（每个"已付 / 已问 / 已发起"一个）：挂起续跑时不重做、也不漏做。
_QIANXUN_MARKED = "qianxun_cost_marked"
"""这次发动已经落过"本出牌阶段付过这个代价"的位。"""

_QIANXUN_PAID = "qianxun_cost_paid"
"""代价的**搬牌 / 伤害段**已经付清。"""

_ASKING = object()
"""手写段机的第三个返回值：**这一次询问挂起了**（与引擎的 `SUSPEND` 同义）。

不 import 引擎的 `SUSPEND`（技能层不深导 `sgs.engine`），本模块只用它做"取回的是不是
答案"的判别，语义与 `Engine.suspended(...)` 完全一致。
"""

_QIANXUN_NAME_ASK = "qianxun.name"
_QIANXUN_TYPE_ASK = "qianxun.type"
_QIANXUN_TARGET_ASK = "qianxun.target"
_QIANXUN_MOVE_FROM_ASK = "qianxun.move_from"
_QIANXUN_MOVE_CARD_ASK = "qianxun.move_card"
_QIANXUN_MOVE_TO_ASK = "qianxun.move_to"
_QIANXUN_NAME = "qianxun_effect_name"
"""效果① 选中的牌名（显示名；重入不重问）。"""

_QIANXUN_GAINED = "qianxun_gained"
"""效果③ 已经取到的那张牌（``-2`` = 两堆都没有 ⇒ 该段不发生；**不幂等**的入口靠它兜住）。"""


def _qianxun_flags(state: GameState, seat: int) -> int:
    """``seat`` 的【谦逊】实例位（位段见 `catalog._QIANXUN_COST_MASK` / `_QIANXUN_EFFECT_MASK`）。

    实例不在 ⇒ ``0``（没有这条技能 ⇒ 一个位都没有；调用方据此自然"什么都不做"）。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == QIANXUN:
            return int(state.skill_state.get(instance_key(instance), 0))
    return 0


def _qianxun_write(state: GameState, seat: int, mask: int) -> None:
    """按位或写 ``mask``（实例不在 ⇒ 零动作）。"""
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == QIANXUN:
            key = instance_key(instance)
            state.skill_state[key] = int(state.skill_state.get(key, 0)) | mask
            return


def _qianxun_clear(state: GameState, seat: int, mask: int) -> None:
    """按位清零 ``mask``（实例不在 ⇒ 零动作）。"""
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == QIANXUN:
            key = instance_key(instance)
            state.skill_state[key] = int(state.skill_state.get(key, 0)) & ~mask
            return


def _qianxun_window_open(state: GameState, seat: int) -> bool:
    """代价已结算、效果事件待选（`catalog._QIANXUN_WINDOW`）。"""
    return bool(_qianxun_flags(state, seat) & _QIANXUN_WINDOW)


def _qianxun_open_window(state: GameState, seat: int) -> None:
    _qianxun_write(state, seat, _QIANXUN_WINDOW)


def _qianxun_close_window(state: GameState, seat: int) -> None:
    _qianxun_clear(state, seat, _QIANXUN_WINDOW)


def _qianxun_cost_bits(state: GameState, seat: int) -> int:
    return _qianxun_flags(state, seat) & _QIANXUN_COST_MASK


def _qianxun_effect_bits(state: GameState, seat: int) -> int:
    return _qianxun_flags(state, seat) & _QIANXUN_EFFECT_MASK


def _qianxun_used_costs(state: GameState, seat: int) -> frozenset[str]:
    """本出牌阶段**已经付过**的代价（选项 id 集合）。"""
    bits = _qianxun_cost_bits(state, seat)
    return frozenset(
        name
        for name, index in _QIANXUN_COST_INDEX.items()
        if bits & (1 << (_QIANXUN_COST_SHIFT + index))
    )


def _qianxun_used_effects(state: GameState, seat: int) -> frozenset[str]:
    """**本回合**已经选过的效果（选项 id 集合）。"""
    bits = _qianxun_effect_bits(state, seat)
    return frozenset(
        name
        for name, index in _QIANXUN_EFFECT_INDEX.items()
        if bits & (1 << (_QIANXUN_EFFECT_SHIFT + index))
    )


def _qianxun_equipment_cards(state: GameState, seat: int) -> tuple[int, ...]:
    """「一张装备牌」= **手牌 + 装备区**里的装备牌（默认读法（一）③ 的"特殊，含手牌"）。"""
    player = state.player(seat)
    return tuple(
        card_id
        for card_id in (*player.hand, *player.equip)
        if state.card(card_id).slot is not None
    )


def _qianxun_judge_free(state: GameState, seat: int, type_id: str) -> bool:
    """这张延时锦囊此刻能不能进 ``seat`` 的判定区（系统规则两查：封印 + 同名牌已有）。"""
    player = state.player(seat)
    if zone_sealed(player, SEALED_ZONE_JUDGE):
        return False
    return not any(state.card(card_id).type == type_id for card_id in player.judge)


def _qianxun_products(state: GameState, seat: int) -> tuple[str, ...]:
    """代价③ 此刻合法的产物牌名（判定区系统规则收窄后的那几项）。"""
    return tuple(
        type_id for type_id in _QIANXUN_DELAYED if _qianxun_judge_free(state, seat, type_id)
    )


def _qianxun_available_costs(state: GameState, seat: int) -> frozenset[str]:
    """此刻付得起的代价：①恒可（0 张也付得清，Q8 = A）；②恒可；③有装备牌 ∧ 有合法产物。"""
    can_pay: set[str] = {QIANXUN_COST_DISCARD, QIANXUN_COST_DAMAGE}
    if _qianxun_equipment_cards(state, seat) and _qianxun_products(state, seat):
        can_pay.add(QIANXUN_COST_EQUIP)
    return frozenset(can_pay)


def _qianxun_cost_options(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """代价步的全量闭集：此刻付得起、且本出牌阶段还没付过的那几项。"""
    del frame, answers
    available = _qianxun_available_costs(state, owner)
    used = _qianxun_used_costs(state, owner)
    return tuple(item for item in QIANXUN_COSTS if item in available and item not in used)


def _qianxun_declaration_table(state: GameState) -> dict[str, str]:
    """效果① 的牌名闭集：``显示名 → 牌型 id``，范围 = 本牌堆真有的**基本牌 + 普通锦囊**，
    且**不需要附带指定**（票 10）。

    **用户 2026-11-21 实机报障后改口（Q12′）**：牌面从"视为使用一张非装备牌"改成"视为使用
    一张**基本牌或普通锦囊牌**"——**不产生虚拟的延时类锦囊**（虚拟延时锦囊在判定 / 移动 /
    展示三处都会出 bug；代价③ 那条路是**转化牌**、有来源实体牌，不受这条限制）。

    与【蛊惑】的 `_guohuo_declaration_table` 因此**共用**"基本牌 + 非延时锦囊、且本牌堆
    真有"那一段（同一条"牌堆里没有【酒】就不列出"的判据），但**多一道筛**：本技能的效果①
    没有附带指定步（:func:`_qianxun_use_virtual` 只交 targets），故【借刀杀人】这类
    ``needs_designation`` 为真的牌名**不能进表**——进了表就必然在
    ``resolve_borrowed_sword`` 处 fail-closed（`ai-view` 票 10 的实机崩溃，seed
    5509461767695346078）。判据与出牌阶段的裸候选同一条（:func:`needs_designation`），
    不按牌名白名单；将来再有"必须一并指定"的牌自动被挡。**【蛊惑】/【佐幸】有
    designation 段，它们的表照旧含它**——筛的是"本技能有没有那一问"，不是那张牌本身。
    """
    return {
        name: type_id
        for name, type_id in _guohuo_declaration_table(state).items()
        if not needs_designation(pure_virtual_card(state, type_id))
    }


def _qianxun_unusable_names(state: GameState, seat: int) -> frozenset[str]:
    """此刻**没有合法目标**的牌名（界面置灰；校验器读同一份裁决）。

    产物是**纯虚拟牌**（没有来源实体牌），故"能不能用"完全由 ``check_targets`` 现算：
    【闪】/【无懈可击】在出牌阶段没有目标池、满体力的【桃】、攻击范围外的【杀】…
    """
    return frozenset(
        name
        for name, type_id in _qianxun_declaration_table(state).items()
        if not check_targets(state, seat, pure_virtual_card(state, type_id))
    )


def _qianxun_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """出牌阶段入口：**代价事件**（付得起的代价 ∧ 还有没用过的效果）或**效果事件**。

    用户 2026-11-22 裁定第 4 条：效果事件的窗口（`_QIANXUN_WINDOW`）开着 ⇒ 技能**再次
    可发动**，清单换成"选效果 + 该效果自己的步骤"；此时不再要求还有可付的代价。
    没有窗口 ⇒ 代价事件：付得起的代价（本阶段未付过）∧ 至少一项效果本回合没用过。
    ``once_per_phase=False``（次数由三个代价位自己数，见 `QIANXUN_COSTS` 的说明）。
    """
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    seat = ctx.subject
    if len(_qianxun_used_effects(state, seat)) >= len(QIANXUN_EFFECTS):
        return current
    if not _qianxun_window_open(state, seat):
        if not set(_qianxun_available_costs(state, seat)) - _qianxun_used_costs(state, seat):
            return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _qianxun_pay(
    host: Any, frame: Any, owner: int, cost: str, answers: FlowAnswers
) -> Any:
    """付代价（返回 ``"stay"`` = 等子帧 / 挂起；``None`` = 已付清）。

    qunying 票 10 起这是**代价事件自己的**提交点：代价③ 的两小步（装备牌 / 产物）由
    ``QIANXUN_COST_FLOW`` 的 ``FlowBranch`` 收集，这里只复核 + 结算，不再发询问。
    复核是 fail-closed 的：答案里的那张牌 / 那个产物此刻不再合法 ⇒ 代价付不出（零副作用，
    由 :func:`_qianxun_pay_cost` 在写位之前挡住），不拿过期答案改状态。
    """
    state = host.state
    if frame.data.get(_QIANXUN_PAID):
        return None
    if cost == QIANXUN_COST_DISCARD:
        cards = tuple(state.refs(tuple(state.player(owner).hand)))
        if cards:
            control = host.move_in_frame(
                frame,
                cards,
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=owner,
                actor=owner,
            )
            if control == "stay":
                return "stay"
        frame.data[_QIANXUN_PAID] = True
        return None
    if cost == QIANXUN_COST_DAMAGE:
        frame.data[_QIANXUN_PAID] = True
        _push_damage(host, frame, source=None, target=owner, amount=1, nature=DamageNature.FIRE)
        return "stay"
    source = answers.get("equip")
    product = answers.get("product")
    if not isinstance(source, tuple) or not source or not isinstance(product, str):
        return None
    frame.data[_QIANXUN_PAID] = True
    card = transformed_card(state, (int(source[0]),), str(product))
    # 目标恒为**自己**：Q13 = A（武将规则大于游戏规则）⇒ 不经 ``check_targets`` 的
    # "一名其他角色"那道闸，合法性由 `_qianxun_judge_free` 在候选期先判过。
    host.start_use(
        card,
        source=owner,
        targets=(owner,),
        use_timing=Timing.PHASE_PLAY_IDLE,
    )
    return "stay"


def _qianxun_pick_name(host: Any, frame: Any, owner: int) -> Any:
    """效果① 的牌名步：列全 + 置灰（与【蛊惑】同一张弹窗形状）。"""
    chosen = frame.data.get(_QIANXUN_NAME)
    if chosen is not None:
        return str(chosen)
    state = host.state
    table = _qianxun_declaration_table(state)
    options = tuple(table)
    if not options:
        return None
    disabled = tuple(name for name in options if name in _qianxun_unusable_names(state, owner))
    usable = tuple(name for name in options if name not in disabled)
    if not usable:
        return None
    answer = host.ask_option(
        frame,
        owner,
        Timing.PHASE_PLAY_IDLE,
        skill_id=f"{QIANXUN}:name",
        options=options,
        optional=False,
        disabled=disabled,
        option_texts={name: name for name in options},
    )
    if host.suspended(answer):
        return _ASKING
    chosen = str(answer.choice)
    frame.data[_QIANXUN_NAME] = chosen
    return chosen


def _qianxun_use_virtual(host: Any, frame: Any, owner: int) -> Any:
    """效果① 的提交点：选目标 → ``start_use`` 一张**纯虚拟**的该牌名。"""
    state = host.state
    name = frame.data.get(_QIANXUN_NAME)
    if not name:
        return None
    type_id = _qianxun_declaration_table(state)[str(name)]
    card = pure_virtual_card(state, type_id)
    rule = behavior_for(card).target_rule
    pool = check_targets(state, owner, card)
    if not pool:
        return None
    targets: tuple[int, ...]
    if rule.count is not TargetCount.RATED:
        targets = pool
    elif rule.is_range:
        targets = _qianxun_multi_seats(
            host,
            frame,
            owner,
            f"{QIANXUN}:targets",
            pool,
            lo=int(rule.min_targets or 1),
            hi=int(rule.max_targets or len(pool)),
        )
        if targets is _ASKING:
            return "stay"
    elif len(pool) == 1:
        targets = pool
    else:
        seat = _qianxun_ask_seat(host, frame, owner, f"{QIANXUN}:target", pool)
        if seat is _ASKING:
            return "stay"
        if seat is None:
            return None
        targets = (int(seat),)
    host.start_use(card, source=owner, targets=targets, use_timing=Timing.PHASE_PLAY_IDLE)
    return None


def _qianxun_ask_seat(
    host: Any, frame: Any, owner: int, skill_id: str, pool: tuple[int, ...]
) -> Any:
    """问一个座位（``seat:N`` 的选项面；空池 ⇒ ``None``）。"""
    if not pool:
        return None
    answer = host.ask_option(
        frame,
        owner,
        Timing.PHASE_PLAY_IDLE,
        skill_id=skill_id,
        options=tuple(_seat_choice(seat) for seat in pool),
        optional=False,
    )
    if host.suspended(answer):
        return _ASKING
    return int(str(answer.choice).split(":", 1)[1])


def _ask_multi_target_seats(
    host: Any,
    frame: Any,
    actor: int,
    *,
    skill_id: str,
    pool: tuple[int, ...],
    lo: int,
    hi: int,
    timing: Timing = Timing.PHASE_PLAY_IDLE,
    ordered: bool = False,
) -> Any:
    """「一次选多名角色」在 skills 侧的**唯一调用点**（`Engine.ask_seats` 只在这里被调）。

    区间由调用方按行为表（`TargetRule.target_range`）给；返回 ``_ASKING`` = 挂起、
    ``()`` = 一个都没选中（调用方按自己的"这一步不存在"处理）。
    `tests/test_seat_multi_select.py` 钉住"全仓只有这一处调用"。

    ``timing``（sp3-caiwenji 票 01 的加法）：缺省仍是出牌阶段；**结束阶段**的技能
    （【默识】的【铁索连环】1–2 目标）把这一问标成 `PHASE_FINISH`。只影响询问的时机标签，
    既有调用点的行为逐字节不变。
    """
    answer = host.ask_seats(
        frame,
        actor,
        timing,
        skill_id=skill_id,
        pool=pool,
        lo=lo,
        hi=hi,
        ordered=ordered,
    )
    if host.suspended(answer):
        return _ASKING
    if isinstance(answer, Pass) or not answer:
        return ()
    return tuple(int(seat) for seat in answer)


def _qianxun_multi_seats(
    host: Any, frame: Any, owner: int, skill_id: str, pool: tuple[int, ...], *, lo: int, hi: int
) -> Any:
    """【谦逊】效果① 的多目标步（复用全仓唯一的座位多选入口）。"""
    return _ask_multi_target_seats(
        host, frame, owner, skill_id=skill_id, pool=pool, lo=lo, hi=hi
    )


def _qianxun_field_seats(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[int, ...]:
    """效果② 的选牌面座位池（``PickCards.seats`` 的可调用档）：有牌的存活角色（含自己）。"""
    del frame, owner, answers
    return tuple(
        int(player.seat)
        for player in state.players
        if player.alive and (player.equip or player.judge)
    )


def _qianxun_product_options(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """代价③ 的产物步（``PickOption``）：此刻合法的延时锦囊牌型（判定区系统规则收窄后）。"""
    del frame, answers
    return _qianxun_products(state, owner)


def _qianxun_gain_type_options(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """效果③ 的类型步（``PickOption``）：基本牌 / 锦囊牌 / 装备牌。"""
    del state, frame, owner, answers
    return tuple(key for key, _ in _QIANXUN_GAIN_TYPES)


def _qianxun_flow(state: GameState, seat: int) -> SkillFlow:
    """【谦逊】此刻的**事件**（qunying 票 10）：代价窗口 / 效果窗口各一条流水线。

    声明上的 ``flow_resolver``：``preactivation_for`` / ``validate_activation`` /
    ``preview_activation`` 与主动技的启动回调读**同一份**解析，故清单、校验、预览、执行
    四处不可能各说一套。见 :func:`sgs.skills.preactivation.flow_for`。
    """
    if _qianxun_window_open(state, int(seat)):
        return QIANXUN_EFFECT_FLOW
    return QIANXUN_COST_FLOW


def _qianxun_auto_start(state: GameState, seat: int) -> bool:
    """【谦逊】的效果事件该不该**自动弹出**（qunying 票 11）。

    判据只有一个：效果窗口开着 = 代价事件已结算、效果事件待选。用户 2026-11-22 第四轮：
    「执行完 cost 后紧接着就要执行效果，而不是我手动点击发动」⇒ 出牌阶段询问点名这条技能，
    界面在渲染时直接摊开效果清单。窗口关掉（效果结算完 / `on_cancel`）⇒ 返回假，下一问
    回到"点技能按钮进入"的既有入口。
    """
    return _qianxun_window_open(state, int(seat))


def _qianxun_effect_options(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """效果步的闭集（票 03b 起是流水线的第 2 步）：本回合还没选过的那几项。

    删掉了旧的手写 ``_qianxun_effect_choice``（答案来自流水线）：旧实现"只剩一项 ⇒ 不问、
    直接提交"，现在这一步恒发一条 ``SELECT_OPTION`` —— 单选项面的提交 / 放弃形状由界面
    统一处理，效果体不再各写一套直提逻辑。
    """
    del frame, answers
    return tuple(
        item for item in QIANXUN_EFFECTS if item not in _qianxun_used_effects(state, owner)
    )


def _qianxun_move_card_id(answers: FlowAnswers) -> int | None:
    """效果② 分支里"选中的那张牌"（``PickCards`` 的答案是元组；缺 / 空 ⇒ ``None``）。"""
    value = answers.get("card")
    if isinstance(value, tuple) and value:
        return int(value[0])
    return None


def _qianxun_move_destination_pool(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """效果② 目的地步（``PickSeats``）的池：**合法目的地**，源座位与非法座位都不出现。

    用户 2026-11-22（第三轮）：目的地在牌桌上点将，**不合法的目的地不画高亮、点了不动**
    ——它们干脆不进池（旧口径「列出来置灰」退场，见 qunying 票 09）。合法性只有一份判据
    :func:`_qianxun_move_destinations`；这里只负责把"选中的那张牌"喂给它。

    池依赖前序答案 ⇒ 从 :func:`~sgs.skills.flow._with_answers` 挂上的
    ``frame.data["preactivation_answers"]`` 读（清单渲染 / 预览 / 校验器 / 执行器共用的唯一
    通道）。没有前序答案（尚未选牌 / 清单退化）⇒ 空池：宁可少给候选，也不把"所有座位"
    兜底成可点（spec §6 #5）。
    """
    del owner, chosen
    answers = (getattr(frame, "data", {}) or {}).get("preactivation_answers") or {}
    cards = answers.get("card") or ()
    if not cards:
        return ()
    card_id = int(cards[0])
    source_seat = _qianxun_card_seat(state, card_id)
    if source_seat is None:
        return ()
    return _qianxun_move_destinations(state, source_seat, card_id)


def _qianxun_card_seat(state: GameState, card_id: int) -> int | None:
    """反查**这张场上的牌**现在归哪个存活座位（装备区 / 判定区都算）；找不到 ⇒ ``None``。

    效果② 的跨座位面把"选谁的牌"和"选哪张牌"合并成一次询问，故源座位只能从**选中的
    那张牌**反查：``ZoneRef.seat`` 是面里的公开槽位坐标，答案回来的是实体牌 id（面内位置
    已由引擎解析），扫一遍存活座位的 ``equip + judge`` 即得。同一张牌只会在一个座位的一个
    区里（搬牌原语维持的不变量）；构造局面里若人为把它同时塞进两个区，取**座位序在前**的
    那个——确定性优先于猜。
    """
    for player in state.players:
        if not player.alive:
            continue
        if card_id in player.equip or card_id in player.judge:
            return int(player.seat)
    return None


def _qianxun_effective_card(state: GameState, card_id: int) -> CardRef:
    """这张牌**在判定区里代表的那张牌**：转化过的延时锦囊读 ``state.virtual_judge`` 的映射。

    用户 2026-11-21 报障（第 5 条）：场上被转化的延时类锦囊被**移动**时，要保持其**产物**
    （例：一张装备牌当【乐不思蜀】放进判定区，再被移动时它仍然"是"【乐不思蜀】）。
    故"同名牌"这条合法性与牌名展示都读这个函数，而不是读实体牌的牌面。
    """
    return state.virtual_judge.get(card_id) or state.card(card_id)


def _qianxun_move_destinations(state: GameState, source_seat: int, card_id: int) -> tuple[int, ...]:
    """效果② 的"目的地座位"池（Q14 = A 的三条合法性）。

    **区由"牌此刻在哪儿"判**，不由牌面槽位判：被转化过的延时锦囊，其实体牌可能是**装备牌**
    （代价③ 那条路），却正躺在判定区里。判定区的"同名"也按**产物**判（`_qianxun_effective_card`）。
    """
    card = state.card(card_id)
    player = state.player(source_seat)
    in_judge = card_id in player.judge
    effective = _qianxun_effective_card(state, card_id)
    destinations: list[int] = []
    for other in state.players:
        if not other.alive or int(other.seat) == source_seat:
            continue
        if not in_judge:
            if card.slot is None:
                continue
            if zone_sealed(other, card.slot.value):
                continue
            if any(state.card(item).slot is card.slot for item in other.equip):
                continue
        else:
            if zone_sealed(other, SEALED_ZONE_JUDGE):
                continue
            if any(
                _qianxun_effective_card(state, item).type == effective.type
                for item in other.judge
            ):
                continue
        destinations.append(int(other.seat))
    return tuple(destinations)


def _qianxun_move_effect(
    host: Any, frame: Any, owner: int, answers: FlowAnswers
) -> Any:
    """效果② 的**执行段**：读流水线里"选中的那张牌 + 目的地"，搬牌（``MoveReason.LOSE``）。

    票 03b 把**两问**搬进了流水线（``FlowBranch`` 的 ``card`` / ``to`` 子步），故这里不再
    发询问：效果体只剩"复核 + 搬牌"。两处复核都是 fail-closed（不拿过期答案改状态）：

    - 牌已经不在场上（合成载荷 / 并发）⇒ 不搬；
    - 目的地在**代价付款之后**失去合法性（例：代价③ 把一张同名牌放进目标判定区）⇒ 不搬。
    """
    state = host.state
    card_id = _qianxun_move_card_id(answers)
    if card_id is None:
        return None
    source_seat = _qianxun_card_seat(state, card_id)
    if source_seat is None:
        return None
    destination = answers.get("to")
    # 座位步的答案是 ``tuple[int, ...]``（票 09：目的地 = 牌桌点将；旧选项步的 ``seat:N``
    # 文本已退场）。效果体仍只读这一份答案，复核口径不变。
    if not isinstance(destination, tuple) or not destination:
        return None
    dest = int(destination[0])
    if dest not in _qianxun_move_destinations(state, int(source_seat), card_id):
        return None
    card = state.card(card_id)
    in_judge = card_id in state.player(int(source_seat)).judge
    product = state.virtual_judge.get(card_id)
    control = host.move_in_frame(
        frame,
        (card,),
        to_zone=ZoneRef(Zone.JUDGE if in_judge else Zone.EQUIP, int(dest)),
        reason=MoveReason.LOSE,
        owner=int(source_seat),
        actor=owner,
    )
    if control == "stay":
        return "stay"
    if in_judge and product is not None:
        # 搬牌原语"离开判定区即清映射"（那是给"判定牌进弃牌堆"用的）。判定区 → 判定区的
        # **移动**要保持产物（用户 2026-11-21 报障第 5 条）⇒ 搬完把它按同一张实体牌记回去。
        state.virtual_judge[int(card_id)] = product
    return None


def _qianxun_gain_names(state: GameState, category: str) -> tuple[str, ...]:
    """效果③ 的**牌名集合**：本牌堆里属于该**大类**的所有牌面的 ``CardRef.name``（按牌序去重）。

    ⚠️ 这里要的是**显示名**（"杀" / "闪" / "乐不思蜀"），不是牌型 id：两个取牌入口
    （`Engine.take_named_card_from_deck` / `take_named_card_from_discard`）的 `names` 判据
    是 ``CardRef.name in names``（同【勤政】的 `("桃", "酒")`）。实机报障"获得不了牌"就是
    这里传了 type id（`"slash"`）——一张都匹配不上。
    """
    names: list[str] = []
    for card in state.cards:
        if card_category(state.pack_id, card.type) is Category(category):
            if card.name not in names:
                names.append(card.name)
    return tuple(names)


def _qianxun_gain_effect(
    host: Any, frame: Any, owner: int, answers: FlowAnswers
) -> Any:
    """效果③：按流水线的"类型"步骤答案 → **牌堆优先随机、没有才从弃牌堆随机**（Q15 = B）。

    FW02 起这两级取牌合成**一次请求**（``zones=(DECK, DISCARD)``），于是"两堆都没有"只发
    **一条**私有反馈（F1，只给本人看、不进记录流），不是两次调用各一条。取牌次序 / 随机序
    与两次调用逐字相同：先牌堆一枚签、没有才弃牌堆一枚签。
    """
    state = host.state
    if _QIANXUN_GAINED in frame.data:
        return None
    category = str(answers["type"])
    names = _qianxun_gain_names(state, category)
    taken = host.request_named_cards(
        frame,
        NamedCardRequest(names=names, to_seat=owner),
    )
    frame.data[_QIANXUN_GAINED] = -2 if not taken else int(taken[0].card_id)
    return None


def _qianxun_cost_payable(
    state: GameState, owner: int, cost: str, answers: FlowAnswers
) -> bool:
    """这份代价答案此刻还付得起吗（代价事件提交点的 fail-closed 复核）。"""
    if cost != QIANXUN_COST_EQUIP:
        return True
    source = answers.get("equip")
    product = answers.get("product")
    if not isinstance(source, tuple) or not source or not isinstance(product, str):
        return False
    return (
        int(source[0]) in _qianxun_equipment_cards(state, owner)
        and str(product) in _qianxun_products(state, owner)
    )


def _qianxun_pay_cost(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """**代价事件**的提交点：付代价（伤害 / 弃牌 / 转化并对自己使用）→ 打开效果窗口。

    用户 2026-11-22 裁定第 4 条：代价先结算；结算完之后技能**再次可发动**、进入效果事件。
    代价事件的步骤集合若取消（原料 / 产物在提交前被拿走）走流水线既有的"取消 = 零副作用"
    ——代价位不写、窗口不开，与"代价凑不出 ⇒ 技能/这个选项不可发动"同一口径。
    """
    state = host.state
    # A 族的 SKILL 帧上"发动者"是 ``source``（``skill_owner`` 是**钩子**帧的键）。
    owner = int(frame.data["source"])
    cost = str(answers["cost"])
    if frame.data.get(_QIANXUN_MARKED) is None:
        if not _qianxun_cost_payable(state, owner, cost, answers):
            return None
        frame.data[_QIANXUN_MARKED] = cost
        _qianxun_write(
            state,
            owner,
            1 << (_QIANXUN_COST_SHIFT + _QIANXUN_COST_INDEX[cost]),
        )
    control = _qianxun_pay(host, frame, owner, cost, answers)
    if control == "stay":
        return "stay"
    if not state.player(owner).alive:
        return None
    # 代价已结算 ⇒ 打开**效果事件**的窗口：技能下一次出现在出牌阶段时，清单换成效果那一套。
    _qianxun_open_window(state, owner)
    return None


def _qianxun_apply_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """**效果事件**的提交点：关闭窗口、记效果位、执行选中的效果。

    效果事件是**第二次发动**（代价已由上一个事件付清）：步骤集合在提交前就已全部合法
    （清单 / 校验器与执行器同一份池），故这里没有"代价白付"的分支。挂起续跑（搬牌触发
    会提问的钩子 / 取牌）重入本函数：关窗口与记效果位都是幂等的，效果体各自带帧私有守卫。
    """
    state = host.state
    owner = int(frame.data["source"])
    effect = str(answers["effect"])
    _qianxun_write(
        state, owner, 1 << (_QIANXUN_EFFECT_SHIFT + _QIANXUN_EFFECT_INDEX[effect])
    )
    if effect == QIANXUN_EFFECT_CARD:
        name = _qianxun_pick_name(host, frame, owner)
        if name == _ASKING:
            return "stay"
        control = None if not name else _qianxun_use_virtual(host, frame, owner)
    elif effect == QIANXUN_EFFECT_MOVE:
        control = _qianxun_move_effect(host, frame, owner, answers)
    else:
        control = _qianxun_gain_effect(host, frame, owner, answers)
    if control == "stay":
        # 效果体挂起（选牌名 / 搬牌 / 取牌的子帧）：窗口留到续跑跑完再关 —— 它是
        # `_qianxun_flow` 选"效果事件"那一份的唯一判据，提前关会让续跑按代价事件重跑。
        return "stay"
    _qianxun_close_window(state, owner)
    return None


def _qianxun_effect_cancelled(host: Any, frame: Any) -> None:
    """效果事件的步骤集合**取消**（例：场上无牌可移 ⇒ 选牌步空池）。

    用户 2026-11-22 裁定第 5 条：代价已付之后，效果无论可不可发动都不导致技能本身无法
    发动；这个效果不成立 ⇒ 无事发生（**效果位不记**、无任何效果副作用）。收尾只做一件事
    ——把效果事件的窗口关掉，于是同一个效果事件不会再次提供（技能仍可付**另一个**代价，
    若还有可付的）。这是 :attr:`SkillFlow.on_cancel` 的唯一消费者。
    """
    _qianxun_close_window(host.state, int(frame.data["source"]))


QIANXUN_COST_FLOW = SkillFlow(
    name="qunying_qianxun_cost",
    steps=(
        # 步 1：选代价（三项闭集，付不起 / 本阶段已付过的不列出）。
        PickOption(options=_qianxun_cost_options, optional=False, key="cost"),
        # 步 2：**代价③ 自己的两小步**（用户裁定第 4 条：多步预发动只是这个事件要多次选择）。
        # 只有代价③ 有子步骤：选哪张装备牌当原料 → 选当作哪一种延时锦囊。
        FlowBranch(
            key="cost",
            branches={
                QIANXUN_COST_EQUIP: (
                    PickCards(
                        zones=(Zone.HAND, Zone.EQUIP),
                        lo=1,
                        hi=1,
                        optional=False,
                        key="equip",
                        # 「一张**装备牌**」= 六个装备槽里的任意一张（牌名/花色都不限）。
                        slot_kinds=tuple(SlotKind),
                    ),
                    PickOption(
                        options=_qianxun_product_options,
                        optional=False,
                        key="product",
                    ),
                ),
            },
        ),
    ),
    effect=_qianxun_pay_cost,
    # 次数由三个代价位自己数（每阶段各一项）⇒ 执行器**不**落 A 族的"本阶段已用"位。
    once_per_phase=False,
)
"""【谦逊】的**代价事件**：选代价（+ 代价③ 的选装备牌 / 选延时锦囊）→ 结算代价。

名字不能叫 "qianxun"：界陆逊【谦逊】（`hero_zone.QIANXUN_FLOW`）已经占了这个流水线名
（`tests/test_ask_points.py` 要求两条流水线的 name 两两不同）。
"""

QIANXUN_EFFECT_FLOW = SkillFlow(
    name="qunying_qianxun_effect",
    steps=(
        # 步 1：选效果（本回合还没选过的那几项）。
        PickOption(options=_qianxun_effect_options, optional=False, key="effect"),
        # 步 2：**该效果自己的步骤**（用户裁定第 4 条）：
        #   ② 在场上（任何座位的装备 / 判定区）直选一张牌 → 目的地座位；
        #   ③ 选要获得的牌的类别。
        #   ① 的牌名 / 目标仍是手写询问（牌名要置灰、目标是条件式多目标 ⇒ 清单表达不了）。
        FlowBranch(
            key="effect",
            branches={
                QIANXUN_EFFECT_MOVE: (
                    PickCards(
                        zones=(Zone.EQUIP, Zone.JUDGE),
                        lo=1,
                        hi=1,
                        optional=False,
                        key="card",
                        seats=_qianxun_field_seats,
                    ),
                    # 用户 2026-11-22 **第三轮**裁定（qunying 票 09）：目的地 = **牌桌点将**，
                    # 不是左下角选项列表；不合法的目的地（槽位已有牌 / 区域被废除）**不进池**
                    # ⇒ 前端只给池内座位画高亮、池外座位点不动（01 票的"列出来置灰"退场）。
                    # 池 = `_qianxun_move_destinations` 的唯一一份合法性判据。
                    PickSeats(
                        lo=1,
                        hi=1,
                        pool=_qianxun_move_destination_pool,
                        optional=False,
                        key="to",
                    ),
                ),
                QIANXUN_EFFECT_GAIN: (
                    PickOption(
                        options=_qianxun_gain_type_options,
                        optional=False,
                        key="type",
                    ),
                ),
            },
        ),
    ),
    effect=_qianxun_apply_effect,
    # 效果事件的步骤集合取消（例：场上无牌可移）⇒ 只作废**这个效果**：关闭窗口，代价不
    # 回退、效果位不记（用户裁定第 5 条）。见 `SkillFlow.on_cancel`。
    on_cancel=_qianxun_effect_cancelled,
    once_per_phase=False,
)
"""【谦逊】的**效果事件**：选效果（+ 该效果自己的步骤）→ 执行效果。

它在代价事件结算完之后才出现（`_qianxun_flow` 按 `catalog._QIANXUN_WINDOW` 选这一份）。
"""


# ---------------------------------------------------------------------------
# 群英包·「锋势」祢衡【舌剑】（qunying 票 05；用户 2026-11-22 签 Q1–Q5 + 流离口径）
#
# 牌面（用户 `技能.txt` 逐字）：
#
#     舌剑：你的出牌阶段内，牌堆顶的牌对所有角色可见，且你可以将一张点数大于牌堆顶的手牌
#           置于牌堆顶，视为使用不计次数、无视防具的雷【杀】。此牌目标也可以使用此法视为
#           使用【闪】
#
# **三个入口共用一份代价**（选一张点数大于牌堆顶的手牌 → 置于牌堆顶）：
#
#   ① 出牌阶段主动（A 族：技能按钮 → 一步流水线选代价牌 → 手写段机：置顶 → 选目标 → 使用）
#      ——**唯一**的"视为使用雷【杀】"入口。牌面没有「当你需要使用【杀】时」这类措辞，而
#      产物是**虚拟牌** ⇒ 不能被动响应（用户 2026-11-22 第二轮裁定："这是虚拟牌，而且描述
#      没有『当你需要使用"杀"时』，所以只能主动使用"；账本「视为使用」三行）。
#   ② 【闪】窗口里由**这张【杀】的目标**付同样的代价（跨座位提供者，档 = 武将 0 = ①档）：
#      依据是牌面那句「**此牌目标也可以使用此法视为使用【闪】**」——它明确写了"响应这一次
#      使用时的替代方式"（用户 2026-11-22 追加裁定："在真正询问出闪的窗口给予目标 supply
#      选择"）；
#   ③ 牌堆顶可见的**显示组件**（`sgs_web.projection` 的座位标签）——**只在祢衡自己的出牌
#      阶段里画**（用户 2026-11-22 第二轮裁定："牌堆顶的牌只是在祢衡的出牌阶段公开"）。
#
# 判据的唯一落点（不另抄第二份）：
#
#   - 「点数大于牌堆顶」= :func:`_shejian_qualifying_hand`（每次现算 `state.deck[0]`；置顶之后
#     牌堆顶变成刚置顶的那张 ⇒ **下一次**用法的比较对象跟着变）；
#   - 「这一张是舌剑之【杀】」= 座位标记 :attr:`~sgs.state.Player.shejian_slash_card` /
#     ``shejian_slash_targets``：建卡时写、``RESOLVE_AFTER_END`` 清；目标集合在
#     ``USE_AFTER_BECOME_TARGET`` 逐个补齐（它在【流离】之后 ⇒ 集合是最终目标）；
#   - 「无视防具」= 逐目标 ``Tag.ARMOR_IGNORED``（【闪】窗口的【八卦阵】/【八阵】闭嘴）+
#     ``EFFECTIVENESS`` / ``DAMAGE_TAKE_AMOUNT`` / ``DAMAGE_CAP`` 三条修饰器置
#     ``ctx.flags["ignore_armor"]``——与【青釭剑】同一套口径，只是判据从"这把武器"换成
#     "这一张牌"（用户 Q5："只是无次数限制、无视防具"）；
#   - 「不计次数」= ``start_use(counts=False)``（本技能唯一的"视为使用"入口就是主动那一处）；
#   - 「**不**豁免距离」= 目标池走普通 :func:`~sgs.effects.check_targets`（用户 Q5："仍然受
#     距离限制"）。
# ---------------------------------------------------------------------------

SHEJIAN = hero_skill_id("qunying_niheng", "shejian")
"""群英包·「锋势」祢衡【舌剑】的全限定技能 id。"""

SHEJIAN_THUNDER_SLASH = "thunder_slash"
"""「视为使用…雷【杀】」的牌型 id（内容包既有牌名；属【杀】家族，族判据不写它的字面量）。"""

_SHEJIAN_COST_MOVED = "shejian_cost_moved"
"""帧私有：主动入口的代价已经置顶（搬牌挂起后的续跑不重搬）。"""

_SHEJIAN_TARGET_KEY = "shejian_target"
"""帧私有：主动入口选定的目标座位。"""

_SHEJIAN_STARTED = "shejian_started"
"""帧私有：使用链已经开过（重入不重复 ``start_use``）。"""

_SHEJIAN_PROVIDER_STAGE = "shejian_provider_stage"
"""帧私有：提供者入口的段游标（``card`` → ``place`` → ``deliver``）。"""

_SHEJIAN_PROVIDER_CARD = "shejian_provider_card"
"""帧私有：提供者入口选中的那张代价牌（挂起续跑沿用它，不重问）。"""

_ASK_SHEJIAN_CARD = "hero.qunying_niheng.shejian.card"
"""询问位置：提供者入口的"选一张合格手牌"（`SELECT_CARDS` 读 ``step_requirements["card"]``）。"""

_SHEJIAN_ASK_TARGET = "hero.qunying_niheng.shejian:target"
"""询问位置：主动入口的"选雷【杀】目标"（`SELECT_OPTION` 读 ``step_requirements["target"]``）。"""


def _shejian_top_rank(state: GameState) -> int | None:
    """牌堆顶那张牌的点数；牌堆空 ⇒ ``None``（没有「牌堆顶」可比较）。"""
    if not state.deck:
        return None
    rank = state.card(state.deck[0]).rank
    return None if rank is None else int(rank)


def _shejian_slash(state: GameState) -> CardRef:
    """「视为使用…雷【杀】」的**纯虚拟**产物（无色 / 无点数 / 无属性，规则 §16.3）。"""
    return pure_virtual_card(state, SHEJIAN_THUNDER_SLASH)


def _shejian_qualifying_hand(state: GameState, seat: int) -> tuple[int, ...]:
    """``seat`` 手里**点数严格大于牌堆顶**的那些手牌（代价的合法源牌，按手牌序）。"""
    top = _shejian_top_rank(state)
    if top is None:
        return ()
    return tuple(
        int(card_id)
        for card_id in state.player(int(seat)).hand
        if int(state.card(int(card_id)).rank or 0) > top
    )


def _shejian_can_pay(state: GameState, seat: int) -> bool:
    """付得起 = 牌堆非空 ∧ 手里有一张点数更大的手牌（"没有牌堆顶"= 付不起）。"""
    return bool(_shejian_qualifying_hand(state, seat))


def _shejian_mark(state: GameState, owner: int, card_id: int) -> None:
    """写「正在结算的舌剑之【杀】」标记（建卡时写，目标集合由钩子逐个补齐）。"""
    player = state.player(int(owner))
    player.shejian_slash_card = int(card_id)
    player.shejian_slash_targets = ()


def _shejian_clear(state: GameState, owner: int) -> None:
    """清标记（``RESOLVE_AFTER_END``：这一次使用结束）。"""
    player = state.player(int(owner))
    player.shejian_slash_card = None
    player.shejian_slash_targets = ()


def _shejian_is_ours(host: Any, frame: Any) -> bool:
    """这一次使用是不是**持有者刚造出来的那张舌剑之【杀】**（钩子的共同条件）。

    两条正交事实一起判：``MATCH_OWNER_KEY`` 的持有者就是本次使用的来源，且本次的牌 id
    命中座位标记。纯虚拟牌 id 由牌堆张数派生（两次使用可能重号），故"用完即清"是必要条件。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or int(frame.data.get("source", -1)) != int(owner):
        return False
    card = frame.data.get("card")
    card_id = getattr(card, "card_id", None)
    if card_id is None:
        return False
    marked = host.state.player(int(owner)).shejian_slash_card
    return marked is not None and int(marked) == int(card_id)


def _shejian_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """主动入口的候选：出牌阶段 ∧ 本人 ∧ 付得起 ∧ **有合法目标**。

    "没有合法目标"不是"没收益"，是**不合法**的使用（`edge-cases.md` G1）⇒ 入口不出现。
    目标池与段机读同一个 :func:`~sgs.effects.check_targets`（距离照常，Q5）。
    """
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if not is_own_play_phase(state, int(ctx.owner)):
        return current
    if not _shejian_can_pay(state, int(ctx.owner)):
        return current
    if not check_targets(state, int(ctx.owner), _shejian_slash(state)):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _shejian_cost_excluded(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[int, ...]:
    """代价步的黑名单：**不**合格的手牌（点数不大于牌堆顶）从选择面里删掉。

    删而不是置灰：那一张此刻根本不是合法代价（`edge-cases.md` 2.1 C4 的唯一判据）。
    """
    del frame, answers
    keep = _shejian_qualifying_hand(state, int(owner))
    return tuple(card_id for card_id in state.player(int(owner)).hand if card_id not in keep)


def _shejian_ask_seat(host: Any, frame: Any, owner: int, pool: tuple[int, ...]) -> Any:
    """问一个座位（``seat:N``）；挂起 ⇒ :data:`_ASKING`。与【谦逊】的座位问法同形。"""
    answer = host.ask_option(
        frame,
        owner,
        Timing.PHASE_PLAY_IDLE,
        skill_id=_SHEJIAN_ASK_TARGET,
        options=tuple(_seat_choice(seat) for seat in pool),
        optional=False,
    )
    if host.suspended(answer):
        return _ASKING
    return int(str(answer.choice).split(":", 1)[1])


def _shejian_active_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """主动入口的提交点：**置顶（付代价）→ 选目标 → 视为使用雷【杀】**。

    次序按牌面"将一张…置于牌堆顶，视为使用…"（用户 Q6 = 建议）：先付代价再选目标，
    故目标的【闪】代价比较的是"祢衡刚置顶的那一张"。

    三段各一个帧私有游标（G7）：置顶搬牌会内联派发「失去牌后」（【连营】/【枭姬】一类）而
    可能挂起；目标问是手写询问；``start_use`` 会压整条使用链。重入既不重做也不漏做。
    """
    state = host.state
    owner = int(frame.data["source"])
    if not frame.data.get(_SHEJIAN_COST_MOVED):
        picked = tuple(int(card_id) for card_id in answers["cost"])
        if not picked:
            return None
        control = host.move_in_frame(
            frame,
            state.refs((picked[0],)),
            to_zone=ZoneRef(Zone.DECK),
            reason=MoveReason.PUT,
            owner=owner,
            actor=owner,
            to_top=True,
        )
        if control == "stay":
            return "stay"
        frame.data[_SHEJIAN_COST_MOVED] = True

    if _SHEJIAN_TARGET_KEY not in frame.data:
        card = _shejian_slash(state)
        pool = check_targets(state, owner, card)
        if not pool:
            # 候选闸已经挡过"没有合法目标"，撞到这里只可能是局面在两步之间变了 ⇒
            # 整段不发生（代价已付，浪费一次；不造一条打向空气的使用）。
            return None
        if len(pool) == 1:
            frame.data[_SHEJIAN_TARGET_KEY] = int(pool[0])
        else:
            picked_seat = _shejian_ask_seat(host, frame, owner, pool)
            if picked_seat is _ASKING:
                return "stay"
            if picked_seat is None:
                return None
            frame.data[_SHEJIAN_TARGET_KEY] = int(picked_seat)

    if not frame.data.get(_SHEJIAN_STARTED):
        frame.data[_SHEJIAN_STARTED] = True
        card = _shejian_slash(state)
        _shejian_mark(state, owner, int(card.card_id))
        host.start_use(
            card,
            source=owner,
            targets=(int(frame.data[_SHEJIAN_TARGET_KEY]),),
            use_timing=Timing.PHASE_PLAY_IDLE,
            counts=False,
        )
    return None


SHEJIAN_FLOW = SkillFlow(
    name="shejian",
    steps=(
        # 步 1：付代价——**一张**点数大于牌堆顶的手牌（不合格的从面里删掉）。
        PickCards(
            zones=(Zone.HAND,),
            lo=1,
            hi=1,
            optional=False,
            key="cost",
            exclude_cards=_shejian_cost_excluded,
        ),
    ),
    effect=_shejian_active_effect,
    # 牌面没有"出牌阶段限一次"⇒ 不落 A 族的"本阶段已用"位（同【仁德】）。
    once_per_phase=False,
)
"""【舌剑】主动入口的一步流水线：选代价牌 → 段机（置顶 → 选目标 → 视为使用雷【杀】）。"""


def _shejian_ignores_armor(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """「无视防具」的**伤害链**那一半（三个挂点共用一份判据，同【青釭剑】）。

    只认**来源侧**（``ctx.owner == ctx.subject``：祢衡是造成伤害的人）且渠道牌就是那张
    舌剑之【杀】；置的是链内旁路标志（``EFFECTIVENESS`` / ``DAMAGE_TAKE_AMOUNT`` /
    ``DAMAGE_CAP`` 三条链共用同一个可变 ``flags``，只写一次就够）。
    修饰器管道序 = 解析序 ``(priority_class, skill_id)``：武将档（0）先于装备档（1）⇒ 本回调
    一定排在【仁王盾】/【藤甲】/【白银狮子】之前，后者读到标志即整条让开。
    """
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    marked = state.player(int(ctx.owner)).shejian_slash_card
    if marked is None or int(marked) != int(ctx.card.card_id):
        return current
    ctx.flags["ignore_armor"] = True
    return current


def _shejian_tag_target(host: Any, frame: Any) -> None:
    """「成为目标后」（逐目标）：打 ``Tag.ARMOR_IGNORED`` + 把本目标记进集合。

    这个时点在【流离】之后 ⇒ 记下的就是**最终**目标集合（被转来的新目标也在这里补上，
    被转走的那个不会被派发）。标签随本次使用（帧出栈）结构性消失 ⇒【闪】窗口读它。
    """
    owner = int(frame.data[MATCH_OWNER_KEY])
    actor = frame.data.get(MATCH_ACTOR_KEY)
    if actor is None:
        return
    add_tag(frame, Tag.ARMOR_IGNORED, target=int(actor))
    player = host.state.player(owner)
    player.shejian_slash_targets = tuple(
        dict.fromkeys((*player.shejian_slash_targets, int(actor)))
    )


def _shejian_settle_end(host: Any, frame: Any) -> None:
    """「使用结算结束后」：清掉「正在结算的舌剑之【杀】」标记（下一次使用重新写）。"""
    _shejian_clear(host.state, int(frame.data[MATCH_OWNER_KEY]))


def _shejian_dodge_offer(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """【闪】窗口的**跨座位**候选：由"这张舌剑之【杀】的目标"自己付一张手牌当【闪】。

    这是本票唯一的新组合（登记见 `06`（§5「程序化约定与偏离一手」））：`ProviderWindows.offers`
    的 ``owner == subject`` 判据只服务"自己付牌"，而这里的付牌人是**目标**、技能持有人是祢衡
    ⇒ 候选追加自己写。
    判据三条：这一张【杀】仍在结算（座位标记）∧ 被问的座位是它的目标 ∧ 该座位手里有
    "点数大于牌堆顶"的牌。档位由载体派生（武将 = 0 = **①档**，用户要求的"①档时机"）。
    """
    if ctx.scope is not CandidateScope.DODGE:
        return current
    if ctx.respond_required != DODGE_RESPONSE_CARD:
        return current
    owner = int(ctx.owner)
    target = int(ctx.subject)
    if owner == target:
        return current
    if ctx.skill_id in ctx.providers_used:
        return current
    player = state.player(owner)
    if player.shejian_slash_card is None:
        return current
    if target not in player.shejian_slash_targets:
        return current
    if not _shejian_can_pay(state, target):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _shejian_hand_face(host: Any, seat: int) -> Any:
    """提供者入口的选择面：**只铺合格的手牌**（点数大于牌堆顶）。

    面 = 自己的手牌（``reveal_hand=True``，与【蛊惑】/【贯石斧】同一姿态）；过滤发生在
    铺面之前，故"选了也过不了校验"的牌不会出现在面上。
    """
    slots, card_ids = host.selection_face(seat, (Zone.HAND,), reveal_hand=True)
    keep = _shejian_qualifying_hand(host.state, int(seat))
    return (
        tuple(slot for slot, card_id in zip(slots, card_ids) if card_id in keep),
        tuple(card_id for card_id in card_ids if card_id in keep),
    )


def _shejian_pick_card(host: Any, frame: Any, payer: int, timing: Timing) -> Any:
    """提供者入口段 1：选那张代价牌（牌面直选一张）。

    返回 ``card_id`` / ``None``（放弃 ⇒ 这次响应不发生）/ ``SUSPEND``（挂起）。
    """
    picked = host.ask_selection(
        frame,
        owner=_ASK_SHEJIAN_CARD,
        key="shejian:card",
        actor=payer,
        timing=timing,
        spec=SelectionSpec(zones=(Zone.HAND,), total=(1, 1)),
        build_face=lambda: _shejian_hand_face(host, payer),
    )
    if host.suspended(picked):
        return picked
    return None if not picked else int(picked[0])


def shejian_provider(host: Any, frame: Any, actor: int, timing: Timing) -> Control:
    """提供者受理：**选牌 → 置顶 → 交付一张纯虚拟【闪】**（【闪】窗口；付牌者是**目标**）。

    只有一扇窗口，判据来自牌面那句「**此牌目标也可以使用此法视为使用【闪】**」：它明确
    写了"响应这一次使用时的替代方式"，故目标侧可以"视为使用"。**自己付牌的那一路（借刀 /
    乱武）不做**——牌面没有「当你需要使用【杀】时」，而"视为使用"的**虚拟牌**要被动响应
    必须由牌面这样声明（用户 2026-11-22 的第二轮裁定；账本「视为使用」三行）⇒ 本技能只能
    **主动使用**那张雷【杀】。

    ``required`` 由窗口给（与【蛊惑】/【武翊】同一条契约）：不是 ``dodge`` ⇒ 零副作用放弃
    （fail-closed，本技能不该出现在别的窗口里）。放弃 / 付不起 ⇒ ``provider_give_up``
    （**零副作用**：牌一张不动），窗口照常继续问真牌。
    重入纪律（``CODING_STANDARDS.md`` §3）：段游标 + 搬牌幂等（``move_in_frame`` 自己兜）。
    """
    # 惰性 import：`lord_request` 反向依赖 `catalog`（本模块由 catalog 末尾导入），
    # 模块级 import 会成环（与 `guohuo_provider` / `wuyi_provider` 同一理由）。
    from .lord_request import provider_deliver, provider_give_up, provider_required

    required = str(provider_required(frame))
    state = host.state
    payer = int(actor)
    if required != DODGE_RESPONSE_CARD:
        provider_give_up(frame)
        return None
    stage = str(frame.data.get(_SHEJIAN_PROVIDER_STAGE, "card"))

    if stage == "card":
        if not _shejian_can_pay(state, payer):
            # 候选侧已经按同一条判据挡过；走到这里说明窗口硬派发了一次 ⇒ 零副作用放弃。
            provider_give_up(frame)
            return None
        picked = _shejian_pick_card(host, frame, payer, timing)
        if host.suspended(picked):
            return "stay"
        if picked is None:
            provider_give_up(frame)
            return None
        frame.data[_SHEJIAN_PROVIDER_CARD] = int(picked)
        frame.data[_SHEJIAN_PROVIDER_STAGE] = "place"

    if stage in ("card", "place"):
        control = host.move_in_frame(
            frame,
            state.refs((int(frame.data[_SHEJIAN_PROVIDER_CARD]),)),
            to_zone=ZoneRef(Zone.DECK),
            reason=MoveReason.PUT,
            owner=payer,
            actor=payer,
            to_top=True,
        )
        if control == "stay":
            return "stay"
        frame.data[_SHEJIAN_PROVIDER_STAGE] = "deliver"

    provider_deliver(frame, virtual_dodge(state))
    return None


_SHEJIAN = ActiveSkill(
    "qunying_niheng",
    "shejian",
    _shejian_offers,
    flow=SHEJIAN_FLOW,
    # 首步是手牌直选（`exclude_cards` 已把不合格的删掉）⇒ 清单渲得出；本票取**不翻**
    # （逐步问），代价是多一次"点技能按钮"的入口（Q16 的建议档）。
    hooks=(
        # 「成为目标后」逐目标：打「无视防具」标签 + 记最终目标集合。
        Hook(
            Timing.USE_AFTER_BECOME_TARGET,
            handler=_shejian_tag_target,
            condition=_shejian_is_ours,
            forced=True,
        ),
        # 「使用结算结束后」：清掉"正在结算的舌剑之杀"标记。
        Hook(
            Timing.RESOLVE_AFTER_END,
            handler=_shejian_settle_end,
            condition=_shejian_is_ours,
            forced=True,
        ),
    ),
    extra_modifiers=(
        # 三条伤害链：无视防具（与【青釭剑】同一套旁路标志）。
        Modifier(ModifierPoint.EFFECTIVENESS, _shejian_ignores_armor),
        Modifier(ModifierPoint.DAMAGE_TAKE_AMOUNT, _shejian_ignores_armor),
        Modifier(ModifierPoint.DAMAGE_CAP, _shejian_ignores_armor),
        # 唯一的提供者候选：**目标付牌**（【闪】窗口，跨座位）。牌子写「此牌目标也可以使用
        # 此法视为使用【闪】」⇒ 有"响应时"的文字依据；"自己付牌"那一路（借刀 / 乱武）**没有
        # 依据**——虚拟牌 + 牌面没有「当你需要使用【杀】时」⇒ 只能主动使用（用户 2026-11-22
        # 的第二轮裁定 + 账本「视为使用」三行）。
        Modifier(ModifierPoint.CANDIDATES, _shejian_dodge_offer),
    ),
    requirement=(
        "你的出牌阶段内，牌堆顶的牌对所有角色可见，且你可以将一张点数大于牌堆顶的手牌"
        "置于牌堆顶，视为使用不计次数、无视防具的雷【杀】。此牌目标也可以使用此法视为"
        "使用【闪】"
    ),
    step_requirements={
        "cost": "将一张点数大于牌堆顶的手牌置于牌堆顶",
        # 提供者入口的选牌步（`SELECT_CARDS` 恒读 `card` 键）。
        "card": "将一张点数大于牌堆顶的手牌置于牌堆顶",
        "target": "选择雷【杀】的目标（距离照常、无视防具、不计次数）",
    },
    # 座位常驻标签（用户 Q2 = 常驻、Q3 = 带点数、Q4 = 带悬浮卡面预览）：
    # 数据在 `sgs_web.projection.BADGE_PROVIDERS`，本字段只带档位。
    badge=BadgeKind.WINDOW,
)


# ---------------------------------------------------------------------------
# 始计篇-勇包·陈武董袭【奋命】（背水批·票 01）
#
# 牌面（用户录入 `D:\SGS_HEROS\始计篇-勇包\陈武董袭\技能.txt`，逐字；OL 现行文本）：
#
#     奋命
#     　出牌阶段限一次，你可以选择一名体力值不大于你的角色，若其未横置，则你令其横置，
#       否则你获得其一张牌。
#
# 用户 2026-12-04 签的 Q7（**覆盖**原稿的"面 = 自己的手牌 + 装备"）：
# 「含自己，如果是获得自己的牌，那么**不能获得自己的手牌**，但是**可以获得装备区里的一张牌**」
# ⇒ 目标是**别人**时面 = 手牌（隐藏槽）+ 装备区（默认读法（一）②）；目标是**自己**时
# 面 = **只有装备区**（自己手里的牌本来就在手里，"获得自己的手牌"是空操作）。
#
# 其它口径：
# - 「一名角色」含自己（默认读法（二）①）；池 = 存活 ∧ `hp <= 我的 hp`。
# - 分支在**第一次进入 effect 时定格**（帧私有 `fenming_branch`）：目标在飞期间被横置 /
#   重置都不改这一次走哪一支（G9）。
# - 「未横置 ⇒ 令其横置」牌面无「可以」⇒ 强制；已横置 ⇒ 必答一张（放弃出口在"不点技能"）。
# - 目标没有牌 ⇒ 这一段什么都不做、不发空询问（技能照常算用掉，G2 允许浪费）。
# - **不翻 `preactivated`**：选牌面读别人手牌是隐藏面，清单渲不出（`shapes.md` §4 准入表）。
# ---------------------------------------------------------------------------

FENMING = hero_skill_id("chenwu_dongxi", "fenming")
"""陈武董袭【奋命】的全限定技能 id。"""

_FENMING_BRANCH = "fenming_branch"
"""帧私有：这一次走哪一支（``chain`` / ``gain``；第一次进入 effect 时定格）。"""

_FENMING_CHAINED = "fenming_chained"
"""帧私有：横置那一段已经落过（幂等，重入不重复落 ``chained_change``）。"""

_FENMING_PICK = "fenming_pick"
"""帧私有：已经选中的那张牌（搬牌可能挂起，重入不重问）。"""

_FENMING_MOVED = "fenming_moved"
"""帧私有：获得那一段已经处理过（没牌 / 已搬过）。"""

_ASK_FENMING_GAIN = "hero.chenwu_dongxi.fenming.gain"
"""手写询问位置：获得其一张牌（``ask_selection`` 的询问位置，逐处唯一）。"""

_FENMING_REQUIREMENT = (
    "出牌阶段限一次，你可以选择一名体力值不大于你的角色，若其未横置，则你令其横置，"
    "否则你获得其一张牌。"
)

_FENMING_STEP_REQUIREMENTS = {
    "seat": "选择一名体力值不大于你的角色",
    "card": "获得其一张牌（目标是你自己时只能选装备区里的一张）",
}


def _fenming_targets(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[int, ...]:
    """座位池：**存活** ∧ 体力值不大于我（含自己；默认读法（二）①）。"""
    del frame, answers
    me = state.player(int(owner))
    return tuple(
        player.seat
        for player in state.players
        if player.alive and int(player.hp) <= int(me.hp)
    )


def _fenming_offers(
    state: GameState, ctx: ModifierContext, current: Any
) -> Any:
    """候选恒一条骨架（出牌阶段限一次）；池恒非空（自己永远满足 `hp <= 自己`）。"""
    if not _can_offer(state, ctx):
        return current
    if not _fenming_targets(state, None, ctx.subject, ()):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _fenming_gain_zones(target: int, owner: int) -> tuple[Zone, ...]:
    """获得那一段的选择面：**目标是自己 ⇒ 只有装备区**（用户 Q7）；否则手牌 + 装备区。"""
    if int(target) == int(owner):
        return (Zone.EQUIP,)
    return (Zone.HAND, Zone.EQUIP)


def _fenming_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：按"是否已横置"分叉——横置（不问）或 选一张牌 → 获得。"""
    state = host.state
    owner = int(frame.data["source"])
    seats = tuple(int(seat) for seat in (answers.get("seat") or ()))
    if not seats:
        return None
    target = seats[0]
    branch = frame.data.get(_FENMING_BRANCH)
    if branch is None:
        branch = "chain" if not state.player(target).chained else "gain"
        frame.data[_FENMING_BRANCH] = branch
    if branch == "chain":
        if frame.data.get(_FENMING_CHAINED):
            return None
        frame.data[_FENMING_CHAINED] = True
        host.set_chained(frame, target, True)
        return None
    if frame.data.get(_FENMING_MOVED):
        return None
    picked = frame.data.get(_FENMING_PICK)
    if picked is None:
        zones = _fenming_gain_zones(target, owner)
        face = host.selection_face(target, zones, reveal_hand=False)
        if not face[1]:
            # 目标没有牌（或只有自己时没有装备牌）：不发空询问，这一段无事发生。
            frame.data[_FENMING_MOVED] = True
            return None
        answer = host.ask_selection(
            frame,
            owner=_ASK_FENMING_GAIN,
            key="fenming:card",
            actor=owner,
            timing=Timing.PHASE_PLAY_IDLE,
            spec=SelectionSpec(zones=zones, total=(1, 1), optional=False),
            face=face,
        )
        if host.suspended(answer):
            return "stay"
        picked = tuple(int(card) for card in answer)
        if not picked:
            frame.data[_FENMING_MOVED] = True
            return None
        frame.data[_FENMING_PICK] = picked
    # 游标先落、再搬牌：搬牌会内联派发"失去牌后"钩子，可能挂起 ⇒ 重入不再搬一次。
    frame.data[_FENMING_MOVED] = True
    return host.move_in_frame(
        frame,
        state.refs(picked),
        to_zone=ZoneRef(Zone.HAND, owner),
        reason=MoveReason.PUT,
        owner=owner,
        actor=owner,
    )


FENMING_FLOW = SkillFlow(
    name="fenming",
    steps=(PickSeats(lo=1, hi=1, pool=_fenming_targets, key="seat", optional=False),),
    effect=_fenming_effect,
    once_per_phase=True,
)
"""【奋命】的一步流水线：选角色 → 按是否已横置分叉（段机住 ``effect``）。"""

_FENMING = ActiveSkill(
    "chenwu_dongxi",
    "fenming",
    _fenming_offers,
    flow=FENMING_FLOW,
    requirement=_FENMING_REQUIREMENT,
    step_requirements=_FENMING_STEP_REQUIREMENTS,
)
"""【奋命】的声明（A 族；不翻预发动——选牌面可能是别人的隐藏手牌）。"""


# ---------------------------------------------------------------------------
# 神姜维【星魂】（shiji-yan-shenjiangwei 票 01；用户 2026-12-04 签 Q1–Q13）
#
#     星魂　出牌阶段限一次，你可以观看牌堆顶的五张牌，然后你用任意张手牌交换其中等量张牌
#           且你可以将这些牌以任意顺序置于牌堆顶。若如此做，你令一名其他角色展示你的手牌
#           与牌堆顶共计五张牌，然后你对其依次使用其中的【杀】。
#
# 用户裁定的四处（逐字见 `.scratch/shiji-yan-shenjiangwei/spec.md` §0.1）：
#
# - **Q1B**：展示的 5 张由**目标**从「你的手牌 ∪ 牌堆顶 5 张」里**逐张选** 5 张（不是神姜维
#   选）；**展示 / 使用的顺序 = 手牌从左到右 → 牌堆顶从上到下**（用户 2026-12-04 的修订：
#   "不是目标选择的顺序，这一点我搞错了"——原 Q2 作废，见 `_xinghun_display_order`）；
# - **Q3**：用【杀】**不判距离 / 攻击范围**（`check_targets(..., distance_exempt=True)`）；
#   **Q12=A**：其余目标合法性照判（空城 / 谦逊 / 藤甲一类），目标不在池里 ⇒ 该张**跳过**；
# - **Q4**：`start_use(counts=False)`（不计「本回合已用【杀】」）；
# - **Q5 / Q10**：**不建卡牌标签**——被选的 5 张与其中的【杀】**按 id 记在技能侧**（帧私有），
#   要用时按 id `locate`（任何区域）找出来再用。
#
# 最后一张【杀】与下一张之间必须**让出控制权**（`return "stay"`）：每张【杀】都是一条完整的
# 使用链（目标可以出【闪】，还可能阵亡 / 终局），下一张必须等它结算完——与【青龙偃月刀】
# 续杀同一姿态（`catalog._green_dragon_effect` 的 `start_use` + `"stay"`）。
# ---------------------------------------------------------------------------

XINGHUN = hero_skill_id("shen_jiangwei", "xinghun")
"""神姜维【星魂】的全限定技能 id。"""

XINGHUN_COUNT = 5
"""「观看牌堆顶的五张牌」与「共计五张牌」的那个 5（常量，牌面写死）。"""

_XINGHUN_SEAT_ASK = f"{XINGHUN}:seat"
"""选目标那一步的询问 ``skill_id``（逐步文案键 = 冒号后那段的 ``seat``）。"""

_XINGHUN_CARDS_KEY = "xinghun_cards"
"""帧私有：首跑定格的那 5 张牌堆顶 id（重入不再 `need_deck_cards` ⇒ 不重洗）。"""

_XINGHUN_FACE_KEY = "xinghun_face"
"""帧私有：两行面的 id 序列（**先上排 5 张、后手牌**）——排列答案按它映射回实体牌。"""

_XINGHUN_TOP_KEY = "xinghun_top"
"""帧私有：排列之后上排（= 牌堆顶）那 5 张的 id，**顺序即自顶向下**。"""

_XINGHUN_TARGET_KEY = "xinghun_target"
"""帧私有：目标座位（选目标那一问的答案，重入不重发）。"""

_XINGHUN_PICKED_KEY = "xinghun_picked"
"""帧私有：目标逐张选出的 5 张 id，**按点选的先后**（只用于构造下一问的剩余池）。"""

_XINGHUN_ORDER_KEY = "xinghun_order"
"""帧私有：展示 / 使用的 5 张顺序 = **手牌从左到右、然后牌堆顶从上到下**（Q2 修订）。"""

_XINGHUN_FACES_KEY = "xinghun_faces"
"""帧私有：逐问的选择面缓存（键 = 第几问）——重入不重铺面、不重复消耗 `select` 随机流。"""

_XINGHUN_SLASHES_KEY = "xinghun_slashes"
"""帧私有：被选 5 张里【杀】的 id（按**展示序** = 位置序）——Q5 / Q10：**不建标签**。"""

_XINGHUN_INDEX_KEY = "xinghun_index"
"""帧私有：【杀】的使用游标（**先落再压帧**；同一张【杀】不会用第二次）。"""

_XINGHUN_STAGE_KEY = "xinghun_stage"
"""帧私有：段机游标 `arrange` → `place` → `seat` → `pick` → `reveal` → `use`。"""

_XINGHUN_REVEALED_KEY = "xinghun_revealed"
"""帧私有：5 张展示已经落过（`card_reveal` 只发生一次）。"""

_ASK_XINGHUN_PICK = "xinghun:pick"
"""目标逐张选牌那五问的**询问位置**（帧内缓存按 `(owner, key)` 分桶）。

`owner` 是这一处常量（不随第几问 / 哪个座位变），第几问带在 `key` 上
（``pick:<i>``）——五问因此各有各的答案缓存，不会互相命中。名字带 `_ASK_` 前缀是
`tests/test_ask_points.py` 的机械闸要求（手写 `ask_selection` 的位置只能是模块级常量）。
"""


def _xinghun_count(state: GameState, frame: Any) -> int:
    """两行面的总张数 = 5 + 手牌数（**纯函数**：投影也会调它算 ``count``）。

    持有者从帧里取（SKILL 帧的 ``source``），不读可变状态——投影与执行器因此对"这一次
    排几张"给出同一个答案。
    """
    owner = int(frame.data["source"])
    return XINGHUN_COUNT + len(state.player(owner).hand)


def _xinghun_face(state: GameState, frame: Any) -> tuple[CardRef, ...]:
    """两行面的牌：**上排 = 牌堆顶 5 张（在前，帧私有 peek 缓存）、下排 = 手牌（在后）**。

    只有 ``TwoRowArrange.cards`` 那个声明口用它（投影要的 `count` 由上面的纯函数算）；
    排序 / 交换仍由 `ask_arrange` 的答案（面内位置）表达。
    """
    owner = int(frame.data["source"])
    top = tuple(state.card(int(card_id)) for card_id in frame.data.get(_XINGHUN_CARDS_KEY, ()))
    return (*top, *state.refs(tuple(state.player(owner).hand)))


XINGHUN_SWAP = TwoRowArrange(
    # `count` 是纯函数、投影也会调 ⇒ 持有者从帧里取（SKILL 帧的 source），不读可变状态。
    count=_xinghun_count,
    # 上排恒 5 张 ⇒ 上下交换必然**等量**（"用任意张手牌交换其中等量张牌"由规格保证）。
    top=XINGHUN_COUNT,
    cards=_xinghun_face,
    top_label="牌堆顶",
    bottom_label="手牌",
    # 「以任意顺序置于牌堆顶」：行内可调序（票 02 的 `deck_arrange` 透传把这份规格送上界面）。
    reorder=True,
)
"""【星魂】① 的两行交换规格（牌堆顶 5 / 手牌；`02` 的 `ActiveSkill.deck_arrange` 从此有了首
个消费者）。`enumerate_candidates=False`（缺省）= 界面自己构造答案、服务端只校验形状。"""


def _xinghun_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：出牌阶段 + 本人 + **有其它存活角色**（没有可展示的人 ⇒ 技能按钮不可点）。

    短牌由 :meth:`Engine.need_deck_cards` 判（R9：两堆合计不足 5 ⇒ 平局），不在这里挡。
    """
    if not _can_offer(state, ctx):
        return current
    if not _other_alive_seats(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _xinghun_pick_pool(
    state: GameState, owner: int, top: tuple[int, ...], picked: tuple[int, ...]
) -> tuple[int, ...]:
    """目标这一问还能选哪些牌：**持有者手牌 ∪ 牌堆顶 5 张**，减去已经选走的。

    牌堆顶那 5 张用**排列后定序的那一份**（``_XINGHUN_TOP_KEY``，由 `place_on_deck` 定死）：
    排列之后手牌 / 牌堆顶已经换过，首跑的 peek 缓存不再是「现在的牌堆顶」；而直接在技能层
    切 ``state.deck[:5]`` 会踩 ``test_hero_lei`` 的观星站点审计（技能层不许裸切牌堆前缀）。
    """
    remain = tuple(card_id for card_id in state.player(owner).hand if card_id not in picked)
    deck_top = tuple(card_id for card_id in top if card_id not in picked)
    return (*remain, *deck_top)


def _xinghun_display_order(
    state: GameState, owner: int, top: tuple[int, ...], picked: tuple[int, ...]
) -> tuple[int, ...]:
    """这 5 张的**展示 / 使用顺序** = 「手牌从左到右」→「牌堆顶从上到下」。

    用户 2026-12-04 的修订（原 Q2"按目标的选择顺序"作废）：目标那五次点选只决定**选哪五张**，
    不决定次序；次序由这些牌此刻的**位置**定——手牌按手牌列表序（= 界面上从左到右），
    牌堆顶按 `_XINGHUN_TOP_KEY` 的序（= 界面上从上到下）。两组都只保留被选中的那些。

    例（用户原话）：手牌 1杀 / 2闪 / 3五中、牌堆顶 1火杀 / 2雷杀 / 3闪 / 4闪 / 5闪；目标选了
    牌堆顶 2、1 与手牌 2、1、3 ⇒ 展示序 = 手牌 1、2、3 → 牌堆顶 1、2；其中【杀】的使用序 =
    手牌 1 → 牌堆顶 1 → 牌堆顶 2。
    """
    chosen = frozenset(picked)
    hand = tuple(card_id for card_id in state.player(owner).hand if card_id in chosen)
    deck = tuple(card_id for card_id in top if card_id in chosen)
    return (*hand, *deck)


def _xinghun_pick_face(
    host: Any, owner: int, card_ids: tuple[int, ...]
) -> tuple[tuple[Slot, ...], tuple[int, ...]]:
    """铺这一问的**隐藏面**：手牌一组（`(手牌, 座位)`）+ 牌堆顶一组（`(牌堆, 无座位)`）。

    两组都是**隐藏槽**（`Slot.card is None`）：牌面对目标未知，他只能按"第几个位置"选。
    位置序用 :meth:`Engine.shuffle_positions` 打乱（票 19 §8 / §12 的既有口径：自铺隐藏面
    的随机来源只能有一个），故"选了第几个"不携带手牌顺序 / 牌堆顶顺序的信息。

    组的**先后** = 手牌组在前、牌堆组在后 ⇒ 未知区域弹窗按 `(座位, 区域)` 分组时画成
    「神姜维 手牌（牌面未知，共 h 张）」+「牌堆（牌面未知，共 5 张）」两组（Q13=A）。
    """
    state = host.state
    hand_ids = tuple(card_id for card_id in card_ids if card_id in state.player(owner).hand)
    deck_ids = tuple(card_id for card_id in card_ids if card_id not in hand_ids)
    slots: list[Slot] = []
    ordered: list[int] = []
    hand_order = list(range(len(hand_ids)))
    host.shuffle_positions(hand_order)
    for index in hand_order:
        slots.append(Slot(ref=ZoneRef(Zone.HAND, owner), card=None))
        ordered.append(hand_ids[index])
    deck_order = list(range(len(deck_ids)))
    host.shuffle_positions(deck_order)
    for index in deck_order:
        slots.append(Slot(ref=ZoneRef(Zone.DECK), card=None))
        ordered.append(deck_ids[index])
    return tuple(slots), tuple(ordered)


def _xinghun_use_slashes(host: Any, frame: Any) -> Any:
    """按**展示序**（位置序，与那 5 条展示同源）逐张使用其中的【杀】（Q5：按 id 定位）。

    每张都：`locate`（七区都查不到 ⇒ 与"不在池里"同一出口：**跳过这一张**，bug-batch-2026q5
    票 01）→ `check_targets(..., distance_exempt=True)`
    （Q3 + Q12=A：不判距离 / 攻击范围，其余照判；不在池里 ⇒ **跳过这一张**）→
    `start_use(counts=False)`（Q4）→ 让出控制权等这条使用链结算完，再轮下一张。
    目标阵亡 / 游戏终局 ⇒ 余下的**不再使用**（R7）。
    """
    state = host.state
    owner = int(frame.data["source"])
    target = int(frame.data[_XINGHUN_TARGET_KEY])
    slashes = frame.data.get(_XINGHUN_SLASHES_KEY)
    if slashes is None:
        # 次序读 `_XINGHUN_ORDER_KEY`（位置序）——与展示那 5 条同源。
        picked = tuple(int(card_id) for card_id in frame.data.get(_XINGHUN_ORDER_KEY, ()))
        slashes = tuple(
            card_id
            for card_id in picked
            if is_slash(behavior_for(state.card(card_id)))
        )
        frame.data[_XINGHUN_SLASHES_KEY] = slashes
    index = int(frame.data.get(_XINGHUN_INDEX_KEY, 0))
    while index < len(slashes):
        if not state.player(target).alive or host.outcome_decided():
            frame.data[_XINGHUN_INDEX_KEY] = len(slashes)
            return None
        card_id = int(slashes[index])
        try:
            locate(state, card_id)
        except ValueError:
            # 展示之后这张牌可能被搬去了**七区以外**的地方（获得的牌先离场、被移到临时
            # 区域……）：查不到就跳过这一张、继续下一张（bug-batch-2026q5 票 01；与
            # "目标不在池里"同一个跳过出口，不因一张牌废掉整段技能）。
            index += 1
            frame.data[_XINGHUN_INDEX_KEY] = index
            continue
        card = state.card(card_id)
        if target not in check_targets(state, owner, card, distance_exempt=True):
            # Q12=A：其余目标合法性照判 —— 这张打不出去，**跳过**、继续下一张。
            index += 1
            frame.data[_XINGHUN_INDEX_KEY] = index
            continue
        frame.data[_XINGHUN_INDEX_KEY] = index + 1  # 先落再压帧（挂起后不重放）
        host.start_use(
            card,
            source=owner,
            targets=(target,),
            use_timing=Timing.PHASE_PLAY_IDLE,
            counts=False,
        )
        return "stay"
    return None


def _xinghun_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """`steps=()`：观看 + 两行交换 → 选目标 → 目标逐张选 5 张 → 展示 → 逐张用【杀】。

    每一段一个帧私有游标（先落再搬 / 再问 / 再压帧，G7）：`arrange` → `place` → `seat`
    → `pick` → `reveal` → `use`。段内挂起时原样返回 ``"stay"``，重入既不重看牌堆、也不
    重问同一个问题（`ask_*` 的帧内缓存按 `(owner, key)` 命中）。
    """
    state = host.state
    owner = int(frame.data["source"])
    stage = frame.data.get(_XINGHUN_STAGE_KEY)
    if stage is None:
        # ① 观看牌堆顶五张：**唯一**的短牌出口（R9：洗弃牌堆补足；仍不足 ⇒ 平局）。
        watched = host.need_deck_cards(frame, XINGHUN_COUNT)
        if watched is None:
            return None
        frame.data[_XINGHUN_CARDS_KEY] = tuple(int(card.card_id) for card in watched)
        frame.data[_XINGHUN_STAGE_KEY] = "arrange"
        stage = "arrange"
    if stage == "arrange":
        # ② 两行交换：面 = 牌堆顶 5 张 + 手牌（首跑定格；答案缓存在 `ask_arrange` 里）。
        if _XINGHUN_FACE_KEY not in frame.data:
            face = (
                *(state.card(card_id) for card_id in frame.data[_XINGHUN_CARDS_KEY]),
                *state.refs(tuple(state.player(owner).hand)),
            )
            frame.data[_XINGHUN_FACE_KEY] = tuple(int(card.card_id) for card in face)
        face_ids = frame.data[_XINGHUN_FACE_KEY]
        action = host.ask_arrange(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            cards=state.refs(face_ids),
            split=XINGHUN_COUNT,
            enumerate_candidates=False,
        )
        if host.suspended(action):
            return "stay"
        if host.cancelled(action):
            return None
        order = tuple(int(index) for index in action.order)
        split = int(action.split)
        top_ids = tuple(face_ids[index] for index in order[:split])
        bottom_ids = tuple(face_ids[index] for index in order[split:])
        frame.data[_XINGHUN_TOP_KEY] = top_ids
        # 下排里**还在牌堆**的牌 → 手牌（上排里原来在手牌的下一条搬去牌堆顶）。
        to_hand = tuple(
            card_id for card_id in bottom_ids if locate(state, card_id) != ZoneRef(Zone.HAND, owner)
        )
        if to_hand:
            control = host.move_in_frame(
                frame,
                state.refs(to_hand),
                to_zone=ZoneRef(Zone.HAND, owner),
                reason=MoveReason.PUT,
                owner=owner,
                actor=owner,
            )
            if control == "stay":
                return "stay"
        frame.data[_XINGHUN_STAGE_KEY] = "place"
        stage = "place"
    if stage == "place":
        top_ids = tuple(frame.data[_XINGHUN_TOP_KEY])
        to_deck = tuple(
            card_id for card_id in top_ids if locate(state, card_id) != ZoneRef(Zone.DECK)
        )
        if to_deck:
            control = host.move_in_frame(
                frame,
                state.refs(to_deck),
                to_zone=ZoneRef(Zone.DECK),
                reason=MoveReason.PUT,
                owner=owner,
                actor=owner,
                to_top=True,
            )
            if control == "stay":
                return "stay"
        # 上排 5 张的**顺序**由这里定死（它们此刻都已在牌堆里）：
        # 「你可以将这些牌以任意顺序置于牌堆顶」。
        place_on_deck(state, state.refs(top_ids), to_top=True)
        frame.data[_XINGHUN_STAGE_KEY] = "seat"
        stage = "seat"
    if stage == "seat":
        # ③ 令一名其他角色（展示者 / 唯一目标）。
        target = frame.data.get(_XINGHUN_TARGET_KEY)
        if target is None:
            pool = _other_alive_seats(state, owner)
            if not pool:
                return None
            answer = host.ask_option(
                frame,
                owner,
                Timing.PHASE_PLAY_IDLE,
                skill_id=_XINGHUN_SEAT_ASK,
                options=tuple(_seat_choice(seat) for seat in pool),
                optional=False,
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                return None
            target = _option_seat(answer)
            frame.data[_XINGHUN_TARGET_KEY] = target
        frame.data[_XINGHUN_STAGE_KEY] = "pick"
        stage = "pick"
    if stage == "pick":
        # ④ 目标逐张选 5 次（**应答者是目标**；每问 `total=(1,1)` ⇒ 点击顺序天然保住）。
        target = int(frame.data[_XINGHUN_TARGET_KEY])
        picked = tuple(int(card_id) for card_id in frame.data.get(_XINGHUN_PICKED_KEY, ()))
        while len(picked) < XINGHUN_COUNT:
            index = len(picked)
            pool = _xinghun_pick_pool(
                state, owner, tuple(frame.data[_XINGHUN_TOP_KEY]), picked
            )
            if not pool:
                break
            faces = frame.data.setdefault(_XINGHUN_FACES_KEY, {})
            if index not in faces:
                faces[index] = _xinghun_pick_face(host, owner, pool)
            slots, card_ids = faces[index]
            answer = host.ask_selection(
                frame,
                owner=_ASK_XINGHUN_PICK,
                key=f"pick:{index}",
                actor=target,
                timing=Timing.PHASE_PLAY_IDLE,
                spec=SelectionSpec(zones=(Zone.HAND,), total=(1, 1), optional=False),
                face=(slots, card_ids),
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                # 目标在选牌途中阵亡 ⇒ 整段收口；已经选走的照常展示（G9）。
                break
            chosen = tuple(int(card_id) for card_id in answer)
            if not chosen:
                break
            picked = (*picked, chosen[0])
            frame.data[_XINGHUN_PICKED_KEY] = picked
        # 五问只决定**选哪五张**；展示 / 使用的顺序由**位置**定（手牌从左到右 → 牌堆顶
        # 从上到下）——用户 2026-12-04 的修订："**不是**按目标选择的顺序"。
        frame.data[_XINGHUN_ORDER_KEY] = _xinghun_display_order(
            state, owner, tuple(frame.data[_XINGHUN_TOP_KEY]), picked
        )
        frame.data[_XINGHUN_STAGE_KEY] = "reveal"
        stage = "reveal"
    if stage == "reveal":
        # ⑤ 展示五张：牌面是「展示你的手牌与牌堆顶共计五张牌」、没写"依次展示" ⇒ **一次
        # 全展示**：按区各一条 `show`（手牌一条、牌堆顶一条，各带该区全部牌；票 07 的
        # hold / 舞台按 `show.cards` 一次画完）。记录主体 = 技能持有者（Q10）。
        # 次序 = `_XINGHUN_ORDER_KEY`（位置序），与下面的用杀次序**同一份**。
        if not frame.data.get(_XINGHUN_REVEALED_KEY):
            order = tuple(frame.data.get(_XINGHUN_ORDER_KEY, ()))
            host.reveal_cards(frame, owner, state.refs(order))
            frame.data[_XINGHUN_REVEALED_KEY] = True
        frame.data[_XINGHUN_STAGE_KEY] = "use"
        stage = "use"
    if stage == "use":
        return _xinghun_use_slashes(host, frame)
    return None


XINGHUN_FLOW = SkillFlow(name="xinghun", steps=(), effect=_xinghun_effect)
"""【星魂】的零步流水线：观看 / 排列 / 选人 / 五问 / 展示 / 逐张用【杀】全在 `effect` 里。

`steps=()` 因此**不能翻 `preactivated`**：清单为空时翻了等于把技能按钮关掉（票面 §1.4）。
五问逐张问（不是为了保序——展示 / 使用次序由**位置**定，见 `_xinghun_display_order`）：
`answer.js` 的 `withPicks` 会把 `SelectCards.picks` 排序后才提交，一次问 5 张在引擎侧
拿到的顺序是**位置序**而不是玩家点选的先后；逐张问还能让"? 还剩几张"逐问收窄。
"""


_XINGHUN = ActiveSkill(
    "shen_jiangwei",
    "xinghun",
    _xinghun_offers,
    flow=XINGHUN_FLOW,
    # 票 02 的字段：A 族的排列规格透传（`_arrange_spec` 从它算两行规格，缺了界面 fail-closed）。
    deck_arrange=XINGHUN_SWAP,
    requirement=(
        "出牌阶段限一次，你可以观看牌堆顶的五张牌，然后你用任意张手牌交换其中等量张牌且"
        "你可以将这些牌以任意顺序置于牌堆顶。若如此做，你令一名其他角色展示你的手牌与"
        "牌堆顶共计五张牌，然后你对其依次使用其中的【杀】"
    ),
    step_requirements={
        # 排列询问读不到逐步文案（`ARRANGE` 不带 skill_id）；这两行是**其余**两问的。
        "seat": "令一名其他角色展示你的手牌与牌堆顶共计五张牌（随后你对其依次使用其中的【杀】）",
        "card": (
            "从神姜维的手牌与牌堆顶里逐张选择（共五张；展示与使用按"
            "「手牌从左到右、牌堆顶从上到下」的顺序）"
        ),
    },
)
"""【星魂】的声明（A 族主动技 + 两行交换规格；不翻预发动——`steps=()` 清单为空）。"""


# ---------------------------------------------------------------------------
# 袖里乾坤-武将组2·曹纯【缮甲】（caochun-jie-wolong 票 01；用户 2026-12-05 签）
#
# 牌面（用户素材 `袖里乾坤-武将组2/曹纯/技能.txt` L11–L14，逐字）：
#
#     出牌阶段限一次，你可以摸三张牌并弃置X张牌（X为3-本局游戏你装备区里失去过的牌数
#     且X至少为0）；然后若你未以此法失去过：【基本牌】，你可以视为使用一张不计入使用次数
#     且无次数限制的普通【杀】；【锦囊牌】，你此阶段使用牌无距离限制。
#
# 形状 = **A 族零步流水线 + 手写效果**（`PickCards.lo/hi` 是构造期定值，而 X 是每局动态量、
# 「可弃牌数」还要等摸完三张才知道 ⇒ 步骤语言表达不了；样板 = 【乱武】/【涅槃】）。
#
# 用户签的四条口径（票 01 §0，全按建议）：
# - **C1**：X 在**摸三张结算完之后**现算并定格（摸牌期间的钩子可能搬走装备区的牌）；
# - **C2**：两个条件同时成立时，「本阶段无距离」**先置位**，本次那张虚拟【杀】也享受；
# - **C3**：座位标签在 X=0 时照画（恒显）；
# - **C4**：「不足则全弃」= 选牌张数取 `min(X, 可弃牌数)`。
# ---------------------------------------------------------------------------

SHANJIA = hero_skill_id("caochun", "shanjia")
"""曹纯【缮甲】的全限定技能 id。"""

SHANJIA_DISCARD_BASE = 3
"""牌面的基数 3（X = 3 − 本局装备区失去过的牌数，且 X 至少为 0）。"""

SHANJIA_DRAW = 3
"""摸三张。"""

_SHANJIA_DRAWN = "shanjia_drawn"
"""帧私有：三张已经摸过（重入不重摸；摸牌内联的钩子挂起后从下一段续跑）。"""

_SHANJIA_X = "shanjia_x"
"""帧私有：**定格**的弃牌张数（= min(X, 可弃牌数)）；C1 取数点 + 重入不重算。"""

_SHANJIA_CARDS = "shanjia_cards"
"""帧私有：选中的那批牌（重入不重问）。"""

_SHANJIA_DISCARDED = "shanjia_discarded"
"""帧私有：那批牌已经弃置（重入不重搬）。"""

_SHANJIA_RIDERS = "shanjia_riders"
"""帧私有：两个条件是否成立 `(lost_basic, lost_trick)`（重入不重算）。"""

_SHANJIA_NO_DISTANCE_SET = "shanjia_no_distance_set"
"""帧私有：本阶段无距离已经置位（重入不重复写）。"""

_SHANJIA_TARGETS = "shanjia_targets"
"""帧私有：虚拟【杀】的目标 `(seat,)`；`()` = 玩家放弃（重入不重问）。"""

_SHANJIA_USED = "shanjia_used"
"""帧私有：虚拟【杀】已经发起（重入不重复使用）。"""

_ASK_SHANJIA_CARDS = "hero.caochun.shanjia:card"
"""手写询问位置（票 22 的 ``AskIdentity``）：弃置 X 张的选牌面（`ask_selection` 的应答归属）。

值写成**字符串字面量**、名字以 `_ASK_` 开头：机械闸 `tests/test_ask_points.py` 的声明扫描
只认这一档（`_declared_ask_owners` 要求 `_ASK_* = "<非空字符串>"`）。故不从 `SHANJIA`
现拼——旧名 `_SHANJIA_ASK_CARDS` 把 `_ASK_` 放在中间，`_ASK_` 前缀不在开头，声明里收不到，
只剩调用点、对不上声明。
"""

_SHANJIA_ASK_TARGET = f"{SHANJIA}:seat"
"""手写询问位置：虚拟【杀】的目标座位（`ask_option` 的 `seat:N`；放弃 = 不使用）。"""


def shanjia_discard_count(state: GameState, seat: int) -> int:
    """曹纯【缮甲】的 **X = max(0, 3 − 本局游戏该座位装备区里失去过的牌数)**。

    唯一读口 = :attr:`~sgs.state.Player.lost_equipment_ever`（框架票 00；写点 = 搬牌原语
    ``move_card``）。座位标签（`sgs_web.projection`）与技能自己都读这里，**不另算一份**。
    """
    return max(0, SHANJIA_DISCARD_BASE - int(state.player(seat).lost_equipment_ever))


def shanjia_pick_count(state: GameState, seat: int) -> int:
    """这一次发动实际要弃几张 = ``min(X, 可弃牌数)``（C4「不足则全弃」）。

    **唯一的兜底点**：正常摸完三张之后可弃牌数 ≥ 3 ≥ X，故它只在"摸牌期间有钩子把牌搬走"
    时小于 X（见票 01 §0 C1/C4）。抽出成函数是为了能直接对着人为局面钉"不足则全弃"。
    """
    player = state.player(seat)
    payable = len(player.hand) + len(player.equip)
    return min(shanjia_discard_count(state, seat), payable)


def _shanjia_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：出牌阶段限一次（本阶段没用过就恒给一条骨架——摸三张总有收益，不设门槛）。"""
    if not _can_offer(state, ctx):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _shanjia_no_distance(
    state: GameState, ctx: ModifierContext, current: Any
) -> Any:
    """``TARGET_RANGE_EXEMPT``：本阶段你使用牌**无距离限制**（与界【诈降】同姿态）。

    豁免落在 ②（**在 ③④⑤ 之前**）：被放行的座位只跳过距离 / 攻击范围两条判据，随后照常
    过延时封印、附加谓词与 ``TARGET_POOL`` 链（【空城】一类剔除仍能删目标）。
    """
    if ctx.owner is None or ctx.owner != ctx.subject:
        return current
    if not state.player(ctx.owner).shanjia_no_distance:
        return current
    everyone = tuple(
        player.seat for player in state.players if player.alive and player.seat != ctx.subject
    )
    return tuple(dict.fromkeys((*current, *everyone)))


def _shanjia_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：摸三张 → 弃 X 张 → 两个条件效果（四段各一个帧私有游标）。

    次序与取数点按用户签的口径：
    - X 在**摸牌结算完**之后现算并定格（C1）——摸牌期间被钩子搬走的装备也算进
      ``lost_equipment_ever``；
    - 「不足则全弃」= ``min(X, 可弃牌数)``（C4；正常摸完三张后不可达，除非钩子搬走了牌）；
    - 条件成立时**先**置「本阶段无距离」，**再**问 / 用那张虚拟【杀】（C2）；
    - 虚拟【杀】的目标问法：选目标 = 使用，放弃 = 不使用（一个问题，不留死路）。
    """
    owner = int(frame.data["source"])
    state = host.state
    if not frame.data.get(_SHANJIA_DRAWN):
        frame.data[_SHANJIA_DRAWN] = True
        control = host.draw_for_hand(frame, owner, SHANJIA_DRAW)
        if control == "stay":
            return "stay"
        if control is False:  # 两堆皆空 ⇒ 已判平局，效果不再继续
            return None
    if _SHANJIA_X not in frame.data:
        frame.data[_SHANJIA_X] = shanjia_pick_count(state, owner)
    count = int(frame.data[_SHANJIA_X])
    if _SHANJIA_CARDS not in frame.data:
        if count <= 0:
            frame.data[_SHANJIA_CARDS] = ()
        else:
            picked = host.ask_selection(
                frame,
                owner=_ASK_SHANJIA_CARDS,
                key="card",
                actor=owner,
                timing=Timing.PHASE_PLAY_IDLE,
                spec=SelectionSpec(
                    zones=(Zone.HAND, Zone.EQUIP),
                    total=(count, count),
                    optional=False,
                ),
                build_face=lambda: host.selection_face(
                    owner, (Zone.HAND, Zone.EQUIP), reveal_hand=True
                ),
            )
            if host.suspended(picked):
                return "stay"
            if host.cancelled(picked):
                return None
            if len(picked) != count:
                # 防御分支：面在发问前缩水（构造上走不到）⇒ 这一步不成立，别弃错张数。
                return None
            frame.data[_SHANJIA_CARDS] = tuple(int(card_id) for card_id in picked)
    discarded = tuple(int(card_id) for card_id in frame.data[_SHANJIA_CARDS])
    if not frame.data.get(_SHANJIA_DISCARDED):
        if discarded and _move_to_discard(
            host, frame, discarded, owner=owner, key="shanjia:discard"
        ) == "stay":
            return "stay"
        frame.data[_SHANJIA_DISCARDED] = True
    if _SHANJIA_RIDERS not in frame.data:
        lost_basic = any(
            card_category(state.pack_id, state.card(card_id).type) is Category.BASIC
            for card_id in discarded
        )
        lost_trick = any(
            card_category(state.pack_id, state.card(card_id).type) is Category.TRICK
            for card_id in discarded
        )
        frame.data[_SHANJIA_RIDERS] = (lost_basic, lost_trick)
    lost_basic, lost_trick = frame.data[_SHANJIA_RIDERS]
    if not lost_trick and not frame.data.get(_SHANJIA_NO_DISTANCE_SET):
        # C2：先置位，本次那张虚拟【杀】也享受"本阶段无距离"。
        frame.data[_SHANJIA_NO_DISTANCE_SET] = True
        host.set_shanjia_no_distance(owner, True)
    if lost_basic or frame.data.get(_SHANJIA_USED):
        return None
    if _SHANJIA_TARGETS not in frame.data:
        slash = pure_virtual_card(state, "slash")
        pool = check_targets(state, owner, slash)
        if not pool:
            # 没有合法目标 ⇒ 整段不出现（不发空询问），也不影响已置位的无距离。
            frame.data[_SHANJIA_TARGETS] = ()
            frame.data[_SHANJIA_USED] = True
            return None
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            skill_id=_SHANJIA_ASK_TARGET,
            options=tuple(f"seat:{seat}" for seat in pool),
            optional=True,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            return None
        if isinstance(answer, Pass):
            frame.data[_SHANJIA_TARGETS] = ()
            frame.data[_SHANJIA_USED] = True
            return None
        frame.data[_SHANJIA_TARGETS] = (int(str(answer.choice).split(":", 1)[1]),)
    targets = tuple(int(seat) for seat in frame.data[_SHANJIA_TARGETS])
    frame.data[_SHANJIA_USED] = True
    if not targets or not state.player(targets[0]).alive:
        return None
    host.start_use(
        pure_virtual_card(state, "slash"),
        source=owner,
        targets=targets,
        use_timing=Timing.PHASE_PLAY_IDLE,
        counts=False,
    )
    return None


SHANJIA_FLOW = SkillFlow(name="shanjia", steps=(), effect=_shanjia_effect)
"""【缮甲】的零步流水线：四段效果全住 `effect`（`steps=()` ⇒ **不能翻** `preactivated`）。"""


_SHANJIA = ActiveSkill(
    "caochun",
    "shanjia",
    _shanjia_offers,
    flow=SHANJIA_FLOW,
    badge=BadgeKind.WINDOW,
    extra_modifiers=(Modifier(ModifierPoint.TARGET_RANGE_EXEMPT, _shanjia_no_distance),),
    requirement=(
        "摸三张牌并弃置X张牌（X为3-本局游戏你装备区里失去过的牌数且X至少为0）；"
        "然后若你未以此法失去过基本牌，你可以视为使用一张不计入使用次数且无次数限制的"
        "普通【杀】；若你未以此法失去过锦囊牌，你此阶段使用牌无距离限制"
    ),
)
"""【缮甲】的声明（A 族主动技 + 座位标签 WINDOW + 本阶段无距离的修饰器；不翻预发动）。"""


# ---------------------------------------------------------------------------
# 一将成名-2013·满宠【峻刑】（yijiang-2013-manchong-caochong 票 01；用户 2026-12-05 签 Q1–Q7）
#
#     峻刑　出牌阶段限一次，你可以弃置任意张手牌，令一名其他角色选择一项：
#           1.弃置一张与你弃置的牌类别均不同的手牌；2.翻面，摸等量的牌。
#
# 用户签的四条口径（票面 §0.2）：
# - Q1「与你弃置的牌类别均不同」= 与**每一张**都比（弃了基本 + 锦囊 ⇒ 目标只能弃装备；
#   弃齐三类 ⇒ 选项 1 不存在）。
# - Q2 闭集收窄到只剩可执行项时**仍然问**（【刚烈】``_ganglie_options`` 先例）。
# - Q3「等量」= 实际弃置的张数，发动时定格（后续搬牌挂起不改它）；翻面是 toggle。
# - Q7 满体力等"无收益"档不特判——峻刑没有这一档，只复用翻面的 toggle 口径。
#
# 段机三段，每段一个帧私有游标（重入既不重做也不漏做）：
#   弃置你的牌（可能内联挂起）→ 问目标二选一 → 弃置目标一张 / 翻面 + 摸 X。
# 目标手牌的合法牌过滤落在**面**上（只铺大类不在 D 里的牌），候选生成读同一份面。
# ---------------------------------------------------------------------------

MANCHONG = "manchong"
"""满宠的武将 id（``heroes.yijiang_2013.json`` 的 ``id``）。"""

JUNXING = hero_skill_id(MANCHONG, "junxing")
"""满宠【峻刑】的全限定技能 id。"""

JUNXING_DISCARD = "junxing:discard"
"""【峻刑】选项①（弃置一张类别均不同的手牌）的 id。"""

JUNXING_FLIP = "junxing:flip"
"""【峻刑】选项②（翻面并摸等量）的 id。"""

_JUNXING_REQUIREMENT = (
    "出牌阶段限一次，你可以弃置任意张手牌，令一名其他角色选择一项："
    "1.弃置一张与你弃置的牌类别均不同的手牌；2.翻面，摸等量的牌。"
)
"""【峻刑】的牌面逐字（``requirement`` 槽位）。"""

_JUNXING_STEP_REQUIREMENTS: Mapping[str, str] = MappingProxyType(
    {
        # 两个选牌步共用这一句：投影对 SELECT_CARDS 恒读 "card"（先例【节钺】）。
        "card": "弃置手牌（你：任意张；目标：一张且与你弃置的牌类别均不同）",
        "seat": "令一名其他角色选择一项",
        "choice": "选择一项：1.弃置一张与你弃置的牌类别均不同的手牌；2.翻面，摸等量的牌",
    }
)

_JUNXING_DISCARDED_KEY = "junxing_discarded"
"""帧私有：你弃置的那批牌已经搬进弃牌堆。"""

_JUNXING_COUNT_KEY = "junxing_count"
"""帧私有：等量 X（发动时定格）。"""

_JUNXING_CATEGORIES_KEY = "junxing_categories"
"""帧私有：那批牌的**大类**集合（Q1 的判据输入，定格）。"""

_JUNXING_CHOICE_KEY = "junxing_choice"
"""帧私有：目标选的那一项。"""

_JUNXING_TARGET_PAID_KEY = "junxing_target_paid"
"""帧私有：目标那一张手牌已经弃置。"""

_JUNXING_FLIPPED_KEY = "junxing_flipped"
"""帧私有：目标已经翻面（重入不重复 toggle）。"""

_JUNXING_DRAWN_KEY = "junxing_drawn"
"""帧私有：等量摸牌已经发起（短摸挂起时重入不重摸）。"""

_ASK_JUNXING_DISCARD = "hero.manchong.junxing.discard"
"""手写询问位置：目标弃置一张合法手牌的那次 ``ask_selection``。"""


def _junxing_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：本阶段没用过 ∧ 自己手里有牌 ∧ 场上还有别的存活角色。"""
    if not _can_offer(state, ctx):
        return current
    if not state.player(ctx.subject).hand:
        return current
    if not _other_alive_seats(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _junxing_seats(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """座位步的池：除发动者外的存活角色（「一名其他角色」不按距离 / 手牌收窄）。"""
    del frame, chosen
    return _other_alive_seats(state, owner)


def _junxing_categories(state: GameState, card_ids: tuple[int, ...]) -> frozenset[str]:
    """你弃置的那批牌的**大类**集合（``Category`` 的 value 字符串）。"""
    return frozenset(
        card_category(state.pack_id, state.card(card_id).type).value
        for card_id in card_ids
    )


def _junxing_legal_cards(
    state: GameState, seat: int, categories: frozenset[str]
) -> tuple[int, ...]:
    """目标能弃的手牌：大类**不在**你弃置的那批类别里（Q1 = 逐张比较）。"""
    return tuple(
        card_id
        for card_id in state.player(seat).hand
        if card_category(state.pack_id, state.card(card_id).type).value
        not in categories
    )


def _junxing_effect(host: Any, frame: Any, answers: FlowAnswers) -> Control:
    """提交点：弃你的牌 → 问目标 → 弃置目标一张 / 翻面 + 摸 X。

    三段各一个帧私有游标：弃牌会内联派发「失去牌后」、目标的二选一会挂起、摸牌会短摸，
    重入既不重搬也不重问（G7）。
    """
    state = host.state
    owner = int(frame.data["source"])
    cards = tuple(int(card_id) for card_id in answers.get("card", ()))
    seats = tuple(int(seat) for seat in answers.get("seat", ()))
    if not cards or not seats:
        return None
    target = seats[0]
    if _JUNXING_COUNT_KEY not in frame.data:
        frame.data[_JUNXING_COUNT_KEY] = len(cards)
        frame.data[_JUNXING_CATEGORIES_KEY] = _junxing_categories(state, cards)
    count = int(frame.data[_JUNXING_COUNT_KEY])
    categories = frame.data[_JUNXING_CATEGORIES_KEY]
    if not frame.data.get(_JUNXING_DISCARDED_KEY):
        control = _move_to_discard(host, frame, cards, owner=owner, key="junxing:cost")
        if control == "stay":
            return "stay"
        frame.data[_JUNXING_DISCARDED_KEY] = True
    choice = frame.data.get(_JUNXING_CHOICE_KEY)
    if choice is None:
        legal = _junxing_legal_cards(state, target, categories)
        options = (JUNXING_DISCARD, JUNXING_FLIP) if legal else (JUNXING_FLIP,)
        answer = host.ask_option(
            frame,
            target,
            Timing.PHASE_PLAY_IDLE,
            skill_id="junxing:choice",
            options=options,
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            return None
        choice = answer.choice
        frame.data[_JUNXING_CHOICE_KEY] = choice
    if choice == JUNXING_DISCARD:
        if not frame.data.get(_JUNXING_TARGET_PAID_KEY):
            legal = _junxing_legal_cards(state, target, categories)
            slots = tuple(
                Slot(ref=ZoneRef(Zone.HAND, target), card=state.card(card_id))
                for card_id in legal
            )
            picked = host.ask_selection(
                frame,
                owner=_ASK_JUNXING_DISCARD,
                key="junxing:target_discard",
                actor=target,
                timing=Timing.PHASE_PLAY_IDLE,
                spec=SelectionSpec(zones=(Zone.HAND,), total=(1, 1)),
                face=(slots, legal),
            )
            if host.suspended(picked):
                return "stay"
            if host.cancelled(picked):
                # 目标已阵亡、窗口外：这一问没有发生 ⇒ 停在这一段（已付的代价不追回）。
                return None
            if not picked:
                return None
            control = _move_to_discard(
                host, frame, tuple(picked), owner=target, key="junxing:target"
            )
            if control == "stay":
                return "stay"
            frame.data[_JUNXING_TARGET_PAID_KEY] = True
    else:
        if not frame.data.get(_JUNXING_FLIPPED_KEY):
            frame.data[_JUNXING_FLIPPED_KEY] = True
            host.set_flipped(frame, target, not state.player(target).flipped)
        if not frame.data.get(_JUNXING_DRAWN_KEY):
            frame.data[_JUNXING_DRAWN_KEY] = True
            control = host.draw_for_hand(frame, target, count)
            if control == "stay":
                return "stay"
            if control is False:
                return None
    return None


JUNXING_FLOW = SkillFlow(
    name="junxing",
    steps=(
        PickCards(zones=(Zone.HAND,), lo=1, hi=None, key="card", optional=False),
        PickSeats(lo=1, hi=1, pool=_junxing_seats, key="seat"),
    ),
    effect=_junxing_effect,
)
"""【峻刑】的两步清单（弃任意张手牌 → 选目标）；目标的二选一住在 ``effect`` 里。"""

_JUNXING = ActiveSkill(
    MANCHONG,
    "junxing",
    _junxing_offers,
    flow=JUNXING_FLOW,
    preactivated=True,
    requirement=_JUNXING_REQUIREMENT,
    step_requirements=_JUNXING_STEP_REQUIREMENTS,
)
"""【峻刑】的声明（A 族；两步都问自己的牌 / 场上的座位 ⇒ 清单渲得出，翻预发动）。"""


# ---------------------------------------------------------------------------
# 一将成名-2012·钟会 ☆【排异】（yijiang-2012-zhonghui 票 01；用户 2026-12-06 一次签）
#
#     排异　出牌阶段限一次，你可以移去一张“权”，令一名角色摸两张牌，然后若该角色的手牌数
#           大于你，你对其造成1点伤害。
#
# 五处读法（票面 §3）：
#
# - **代价** = 移去一张「权」⇒ 武将牌上的牌**置入弃牌堆**（`三国杀详细规则.txt` §15.2 L1522–L1538；
#   `MoveReason.PUT`，样板 = 曹真【司敌】②）。**由玩家自选哪一张**（牌面没写"第一张"；
#   先例 = `.scratch/yijiang-2014-round3/issues/03-caozhen.md` §0.2 Q2 的用户裁定）⇒ 它是
#   流水线的第 1 步（`PickCards(zones=(Zone.HERO,), hero_zone=…)`；前端落既有 `heroPick` 弹窗）。
# - **目标** = 一名角色（**含自己**；默认读法（二）① / 账本 L1259）⇒ 池 = 全部存活座位，恒非空。
# - **「然后若」的比较时点** = 目标摸完两张之后**现算**（"然后"把比较放在摸牌之后）。
# - **伤害** = 来源钟会、无渠道牌、1 点普通伤害（`_push_damage`；不继承任何外层帧的渠道牌）。
# - **目标是自己** ⇒ 两边手牌数就是同一个数，恒不满足「大于」⇒ 只摸两张、不造成伤害。
# ---------------------------------------------------------------------------

_PAIYI_QUANJI: Mapping[str, str] = MappingProxyType(
    {
        ZHONGHUI_PAIYI: ZHONGHUI_QUANJI,
        JIE_ZHONGHUI_PAIYI: JIE_ZHONGHUI_QUANJI,
    }
)
"""☆【排异】→ 它读的那条【权计】id（标 / 界各一条，区的实例键不同）。"""

_PAIYI_PICKED = "paiyi_picked"
"""帧私有：付代价时选中的那张「权」（第二次进 effect 不重问）。"""

_ASK_PAIYI_CARD = "paiyi:card"
"""手写询问位置（选「权」）：`tests/test_ask_points.py` ② 要求 ``owner=`` 用模块级
``_ASK_*`` 常量（closeout 轮把原来的字符串字面量登记成常量；值逐字不变）。"""

_PAIYI_TARGET = "paiyi_target"
"""帧私有：选中的目标座位（第二次进 effect 不重问）。"""

_PAIYI_MOVED = "paiyi_moved"
"""帧私有：那张「权」已经移去（搬牌挂起后续跑不重移）。"""

_PAIYI_DRAWN = "paiyi_drawn"
"""帧私有：摸两张已经发起（摸牌内联钩子挂起后不重摸）。"""

_PAIYI_DAMAGED = "paiyi_damaged"
"""帧私有：条件伤害已经压帧（重入不压第二个 DAMAGE 帧）。"""

_PAIYI_REQUIREMENT = (
    "出牌阶段限一次，你可以移去一张“权”，令一名角色摸两张牌，然后若该角色的手牌数大于你，"
    "你对其造成1点伤害。"
)
"""【排异】的牌面逐字（``requirement`` 槽位）。"""

_PAIYI_STEP_REQUIREMENTS: Mapping[str, str] = MappingProxyType(
    {
        "card": "移去一张“权”（武将牌上的牌）",
        "seat": "选择一名角色（可以是自己），令其摸两张牌",
    }
)
"""【排异】逐步文案（键 = 手写询问 ``skill_id`` 冒号后那段；``SELECT_CARDS`` 恒读 ``card``）。"""


def _paiyi_seats(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """目标池 = **全部存活角色**（「一名角色」含自己 ⇒ 不排除持有者；池恒 ≥ 1）。"""
    del frame, owner, chosen
    return tuple(player.seat for player in state.players if player.alive)


def _paiyi_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选恒一条骨架：出牌阶段限一次 ∧ **自己武将牌上有「权」** 才产出。"""
    if not _can_offer(state, ctx):
        return current
    quanji_id = _PAIYI_QUANJI[str(ctx.skill_id)]
    if not state.hero_zone(ctx.subject, quanji_zone_key(ctx.subject, quanji_id)):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _paiyi_hero_face(host: Any, owner: int, quanji_id: str) -> Any:
    """「权」区的选牌面：**只有弹窗渲得出来**（`heroPick`）。

    区键要带实例维度（`ZoneRef(HERO, seat, owner:权计 id)`），`selection_face` 收
    ``ZoneRef`` 才认得出这是哪一个放置区；只传 ``Zone.HERO`` 会落到"缺实例键直接
    fail-closed"那条路上。
    """
    return host.selection_face(
        owner,
        (ZoneRef(Zone.HERO, owner, quanji_zone_key(owner, quanji_id)),),
    )


def _paiyi_effect(host: Any, frame: Any, answers: Any) -> Any:
    """提交点：**问**一张「权」→ **问**一名角色 → 移去 / 摸两张 / 条件伤害。

    两问都住这里（``steps=()`）：第一步"移去哪一张「权」"是**武将牌上的牌**，那张面只有
    `heroPick` 弹窗渲得出来；而清单模式把选牌步一律当**牌桌表面**（`preactivation.js`：
    "座位步 / 选牌步到此为止"），武将牌上的牌在牌桌上点不动 ⇒ 当步骤写就是死路
    （2026-12-06 窗口报障）。**次序仍按牌面**：先付代价、再选人。

    三段各自一个帧私有游标：搬牌会内联派发"失去牌后"、摸牌会内联派发"获得牌后"（【清俭】）
    ——重入既不重问、不重移也不重摸；伤害只在三段都成立之后压一次帧。
    """
    del answers  # 零步流水线：两问都由这里手写
    state = host.state
    owner = int(frame.data["source"])
    quanji_id = _PAIYI_QUANJI[str(frame.data["skill_id"])]
    if _PAIYI_PICKED not in frame.data:
        picked = host.ask_selection(
            frame,
            owner=_ASK_PAIYI_CARD,
            key=_ASK_PAIYI_CARD,
            actor=owner,
            timing=Timing.PHASE_PLAY_IDLE,
            spec=SelectionSpec(zones=(Zone.HERO,), total=(1, 1), optional=False),
            build_face=lambda: _paiyi_hero_face(host, owner, quanji_id),
        )
        if host.suspended(picked):
            return "stay"
        if not picked:
            return None
        frame.data[_PAIYI_PICKED] = int(tuple(picked)[0])
    if _PAIYI_TARGET not in frame.data:
        pool = _paiyi_seats(state, frame, owner, ())
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            skill_id="paiyi:seat",
            options=tuple(_seat_choice(seat) for seat in pool),
        )
        if host.suspended(answer):
            return "stay"
        frame.data[_PAIYI_TARGET] = int(_option_seat(answer))
    target = int(frame.data[_PAIYI_TARGET])
    card = int(frame.data[_PAIYI_PICKED])
    if not frame.data.get(_PAIYI_MOVED):
        frame.data[_PAIYI_MOVED] = True
        control = host.move_in_frame(
            frame,
            state.refs((card,)),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.PUT,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    if not frame.data.get(_PAIYI_DRAWN):
        frame.data[_PAIYI_DRAWN] = True
        control = host.draw_for_hand(frame, target, 2)
        if control == "stay":
            return "stay"
        if control is False:
            return None  # 短摸即平局
    if frame.data.get(_PAIYI_DAMAGED):
        return None
    if not state.player(owner).alive or not state.player(target).alive:
        return None
    if len(state.player(target).hand) <= len(state.player(owner).hand):
        return None
    frame.data[_PAIYI_DAMAGED] = True
    _push_damage(host, frame, source=owner, target=target)
    return "stay"


PAIYI_FLOW = SkillFlow(name="paiyi", steps=(), effect=_paiyi_effect)
"""【排异】的零步流水线：两问都住 effect（移去一张「权」→ 选一名角色 → 摸两张 → 条件伤害）。

``steps=()` 是**必需的**：见 :func:`_paiyi_effect` 的 docstring。零步 + 手写询问的 A 族
先例 = 【苦肉】【业炎】【乱武】【慧识】【左幸】【星魂】（`active.py` 各段；`steps=()` 的
技能**不能**翻 ``preactivated``：清单为空时翻了等于把技能按钮关掉）。
"""


_ZHONGHUI_PAIYI = ActiveSkill(
    "zhong_hui",
    "paiyi",
    _paiyi_offers,
    flow=PAIYI_FLOW,
    preactivated=False,
    requirement=_PAIYI_REQUIREMENT,
    step_requirements=_PAIYI_STEP_REQUIREMENTS,
)
"""钟会 ☆【排异】的声明（A 族；零步流水线：选「权」与选人都住 effect）。"""

_JIE_ZHONGHUI_PAIYI = ActiveSkill(
    "jie_zhong_hui",
    "paiyi",
    _paiyi_offers,
    # 与钟会**同一份流水线 / 回调**：两版【排异】逐字相同，差别只在它读哪一条【权计】的区
    # （`_PAIYI_QUANJI` 按 skill id 查）。
    flow=PAIYI_FLOW,
    preactivated=False,
    requirement=_PAIYI_REQUIREMENT,
    step_requirements=_PAIYI_STEP_REQUIREMENTS,
)
"""界钟会 ☆【排异】的声明（与标版共用实现；A4 的文案各自一份）。"""


# ---------------------------------------------------------------------------
# 神话再临-山包·邓艾 ☆【急袭】（shan-dengai 票 01；用户 2026-12-19 签 §0-Q1）
#
# 牌面（用户素材 `技能.txt` 逐字）：
#
#     急袭　出牌阶段，你可以将一张“田”当【顺手牵羊】使用。
#
# 六条落地口径（票面 §3；用户 §0-Q1 / Q4）：
#
# - **入口 = A 族 + 零步流水线 + 手写三问**，**不是**转化清单：牌面的「田」是
#   **武将牌上的牌**，而清单模式把选牌步一律当牌桌表面 —— 武将牌上的牌在牌桌上点不动
#   ⇒ 当步骤写就是死路（☆【排异】的 docstring 记着这条 2026-12-06 的窗口结论，
#   `preactivation.js` 亦无 hero 分支）。故选田走 `ask_selection` ⇒ 前端落既有的
#   `heroPick` 弹窗（与【排异】选「权」同一条面）。
# - **产物是转化牌**（`transformed_card(state, (田,), "snatch")`）：单源 ⇒ 继承那张田的
#   花色 / 点数 / 颜色。账本【帷幕】行点名过这条后果（"黑色「田」的【顺手牵羊】照样拦"）。
# - **目标池按"选中的那张田"现算**（`check_targets`）：合法目标依赖产物颜色与距离 1
#   （屯田的距离减免在内），不同田的池可能不同 ⇒ 选牌面把"选了也够不着"的田置灰
#   （`SelectionSpec.exclude_cards`：列出来但点不动，不是删掉）。
# - **用掉即进弃牌堆**：来源由 `_move_virtual_sources` 按当前所在区分组搬（处理区 → 弃牌堆），
#   `Zone.HERO` 与手牌同一套 `locate` 判据；田离场 ⇒ 屯田的距离减免同步回弹（读活状态）。
# - **没有次数上限**（牌面只写「出牌阶段」）：`_can_offer(..., once_per_phase=False)`。
# - 「田离开不算失去牌」（L2210）⇒ 不会回环触发【屯田】。
# ---------------------------------------------------------------------------

_JIXI_PICKED = "jixi_picked"
"""帧私有：选中的那张「田」的 card_id。"""

_JIXI_TARGET = "jixi_target"
"""帧私有：选中的目标座位。"""

_JIXI_USED = "jixi_used"
"""帧私有：这次使用已经发起（续跑不重复 `start_use`）。"""

_ASK_JIXI_CARD = "jixi:card"
"""选田那一问的询问位置 / 询问名（手写询问各用一个模块级常量）。"""

_JIXI_PRODUCT = "snatch"
"""【急袭】的产物牌名 id（【顺手牵羊】）。"""

_JIXI_REQUIREMENT = "出牌阶段，你可以将一张“田”当【顺手牵羊】使用"

_JIXI_STEP_REQUIREMENTS: Mapping[str, str] = MappingProxyType(
    {
        "card": "选择一张“田”（当作【顺手牵羊】使用）",
        "seat": "选择一名角色（其区域里要有牌，且你与其距离为 1）",
    }
)
"""【急袭】逐步文案（键 = 手写询问 ``skill_id`` 冒号后那段；``SELECT_CARDS`` 恒读 ``card``）。"""


def _jixi_card_for(state: GameState, seat: int, field: int) -> Any:
    """一张「田」此刻的产物（转化牌：单源 ⇒ 继承花色 / 点数 / 颜色）。"""
    del seat
    return transformed_card(state, (int(field),), _JIXI_PRODUCT)


_JIXI_TUNTIAN: dict[str, str] = {
    DENGAI_JIXI: DENGAI_TUNTIAN,
    JIE_DENGAI_JIXI: JIE_DENGAI_TUNTIAN,
}
"""☆【急袭】→ 它读的那张「田」的技能 id（jie-shan-batch 票 02：标 / 界各读自己的田区）。"""


def _jixi_pool(
    state: GameState, seat: int, tuntian_id: str = DENGAI_TUNTIAN
) -> tuple[int, ...]:
    """此刻**真的能用**的田（能变成【顺手牵羊】且至少有一名合法目标）。

    判据与 `check_targets` 同一条（距离 / 目标池 / "区域里有牌"全在里面）；颜色相关的闸门
    （【帷幕】一类）也在这里生效——每张田各算一次，故黑田与红田的结论可以不同。
    候选闸 / 选牌面置灰 / 选目标三处**只调这一个函数**（漂移 = 候选有、面里没有）。

    ``tuntian_id`` = 读哪个版本的「田」区（标 / 界两版各自独立；缺省 = 标版）。
    """
    usable: list[int] = []
    for field in dengai_tian_ids(state, seat, tuntian_id):
        if check_targets(state, seat, _jixi_card_for(state, seat, field)):
            usable.append(int(field))
    return tuple(usable)


def _jixi_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选闸：本人出牌阶段 ∧ 至少一张田凑得出合法目标 ∧ 无次数上限。"""
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    if not _jixi_pool(state, ctx.subject, _JIXI_TUNTIAN[str(ctx.skill_id)]):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _jixi_hero_face(host: Any, owner: int, tuntian_id: str = DENGAI_TUNTIAN) -> Any:
    """「田」区的选牌面：**只有弹窗渲得出来**（`heroPick`）。

    区键要带实例维度（`ZoneRef(HERO, seat, owner:屯田 id)`），`selection_face` 收 ``ZoneRef``
    才认得出这是哪一个放置区；只传 ``Zone.HERO`` 会落到"缺实例键直接 fail-closed"那条路上
    （与【排异】的「权」同一条理由）。
    """
    return host.selection_face(
        owner,
        (ZoneRef(Zone.HERO, owner, dengai_tian_zone_key(owner, tuntian_id)),),
    )


def _jixi_effect(host: Any, frame: Any, answers: Any) -> Any:
    """提交点：选田（`heroPick`）→ 选目标（点场上武将）→ 以它为来源使用【顺手牵羊】。

    三段各一个帧私有游标：搬牌会内联派发「失去牌后」、目标步可能挂起、`start_use` 压整条
    使用链 —— 重入既不重问、也不重复使用（G7）。

    「选了也够不着任何人」的田在选牌面里**置灰**（`exclude_cards`，O1 的置灰档）；万一选到
    一张没有合法目标的田（候选期已挡，防御分支）⇒ 整条取消、田不消耗。

    标 / 界共用（jie-shan-batch 票 02）：按 `frame.data["skill_id"]` 映射读各自的「田」区。
    """
    del answers
    state = host.state
    owner = int(frame.data["source"])
    tuntian_id = _JIXI_TUNTIAN[str(frame.data["skill_id"])]
    usable = _jixi_pool(state, owner, tuntian_id)
    fields = dengai_tian_ids(state, owner, tuntian_id)
    if not fields:
        return None  # 区已空（防御分支）：不发空询问
    if _JIXI_PICKED not in frame.data:
        picked = host.ask_selection(
            frame,
            owner=_ASK_JIXI_CARD,
            key=_ASK_JIXI_CARD,
            actor=owner,
            timing=Timing.PHASE_PLAY_IDLE,
            spec=SelectionSpec(
                zones=(Zone.HERO,),
                total=(1, 1),
                optional=False,
                # 置灰 = 留在面里、不进合法枚举（界面画 `.dis`、不接 click）。
                exclude_cards=tuple(field for field in fields if field not in usable),
            ),
            build_face=lambda: _jixi_hero_face(host, owner, tuntian_id),
        )
        if host.suspended(picked):
            return "stay"
        if host.cancelled(picked):
            # 取消 ≠ 空选（dead-actor-in-flight 票 06）：这一问"根本没有发生" ⇒ 停本段、
            # 不落帧私有游标（田不消耗）。
            return None
        if not picked:
            return None
        frame.data[_JIXI_PICKED] = int(tuple(picked)[0])
    field = int(frame.data[_JIXI_PICKED])
    if _JIXI_TARGET not in frame.data:
        card = _jixi_card_for(state, owner, field)
        pool = check_targets(state, owner, card)
        if not pool:
            return None  # 选中的田此刻没有合法目标：整条取消（零副作用，田不消耗）
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            # 询问名写**字面量**（同 ☆【排异】的 ``paiyi:seat``）：它是手写询问的步骤名，
            # `step_requirements` 按冒号后那段（"seat"）取逐步文案；不是 `ask_selection`
            # 的询问位置常量（那类常量必须由 `tests/test_ask_points.py` 的 AST 发现对上）。
            skill_id="jixi:seat",
            options=tuple(_seat_choice(seat) for seat in pool),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 取消 ⇒ 停本段：不落目标、不开使用（田不消耗）。
            return None
        frame.data[_JIXI_TARGET] = _option_seat(answer)
    if not frame.data.get(_JIXI_USED):
        frame.data[_JIXI_USED] = True
        host.start_use(
            _jixi_card_for(state, owner, field),
            source=owner,
            targets=(int(frame.data[_JIXI_TARGET]),),
            use_timing=Timing.PHASE_PLAY_IDLE,
        )
        return "stay"  # USE 子帧出栈后重入 ⇒ 三段都已完成，正常收尾
    return None


JIXI_FLOW = SkillFlow(name="jixi", steps=(), effect=_jixi_effect)
"""☆【急袭】的零步流水线：选田 / 选目标 / 使用全在 effect。

``steps=()` 是**必需的**（同【排异】）：武将牌上的牌只有 `heroPick` 弹窗渲得出，而清单模式
把选牌步当牌桌表面 ⇒ 当步骤写就是死路。
"""


_DENGAI_JIXI = ActiveSkill(
    DENGAI,
    "jixi",
    _jixi_offers,
    flow=JIXI_FLOW,
    preactivated=False,
    requirement=_JIXI_REQUIREMENT,
    step_requirements=_JIXI_STEP_REQUIREMENTS,
)
"""邓艾 ☆【急袭】的声明（A 族；零步流水线：选田与选人都住 effect）。"""

_JIE_DENGAI_JIXI = ActiveSkill(
    JIE_DENGAI,
    "jixi",
    _jixi_offers,
    flow=JIXI_FLOW,
    preactivated=False,
    requirement=_JIXI_REQUIREMENT,
    step_requirements=_JIXI_STEP_REQUIREMENTS,
)
"""界邓艾 ☆【急袭】（jie-shan-batch 票 02）：C 档同文对——同一个 `JIXI_FLOW` / 同一份回调，
只换归属武将；它读 `hero.jie_dengai.tuntian` 那个「田」区（`_JIXI_TUNTIAN` 映射）。"""


# ---------------------------------------------------------------------------
# 兵势篇-势包·势钟会【肆恣】（bingshi-shi-zhonghui 票 09；用户 2026-12-06 签 Q1–Q6）
#
# 牌面（用户 `技能.txt` 逐字；BWiki 一致）：
#
#   肆恣
#     蓄力技，（4/4）。出牌阶段限一次，你可消耗至多X个蓄力点，然后执行以下效果直至X个回合
#     结束后或者你的回合开始时（X为你消耗的蓄力点数）：
#     1.所有角色使用【杀】造成的伤害+1；
#     2.一名角色的回合结束时，你摸两张牌且于本回合内使用过【杀】的角色各失去1点体力。
#     若X大于你的体力值，执行一个额外效果：
#     3.一名角色的回合结束时，若没有角色于本回合内使用过【杀】，当前回合角色失去1点体力。
#
# 用户改写的一处文本（Q3）：「你可消耗**任意点**蓄力点，X ∈ [1, 当前点数]」——
# `ChargeDecl(4,4,1)` 的 `cost=1` 只是"付得起"的最小消耗，不是固定消耗。
#
# 六条落地口径（`issues/01-shi-zhonghui.md` §8；读法见 `issues/02-sizi.md` 的 Answer）：
#
# - **Q1 = A**：X 个回合**含发动的那一个回合的回合末**（X=1 ⇒ 本回合末触发一次后结束）；
# - **Q2 = A**：效果 3 的「X 大于你的体力值」在**发动时定格**（之后掉血不解锁、回血不取消）；
# - **Q3 = A**：X ∈ [1, 当前点数]；0 点不给入口（候选不产出），取消 = 整条不发动；
# - **Q4 = A**：效果 2/3 的「使用过【杀】」只算**使用**（``USE_ON_USE``），不算打出
#   （``PLAY_ON_PLAY``）——本条声明上刻意**没有**打出侧的钩子；
# - **Q5 = A**：先摸 2 张，再从**当前回合角色**起按逆时针逐个失 1 点（座位环读法 = 既有的
#   ``seats_from``：当前回合角色起、座位号 +1、绕环）；
# - **Q6 = A**：失效期间暂停（钩子 / 修饰器随实例失效）；你死亡 ⇒ 结束；额外回合的
#   「你的回合开始」照样结束。
#
# 形状 = `shapes.md` §2「选项步（闭集，可动态）」+「帧外时机钩子（``TURN_END`` /
# ``TURN_START`` / ``DAMAGE_AFTER_TAKE``）」+「纯修饰器（``DAMAGE_BASE_AMOUNT``）」+
# 「状态位」。**不是 C1**。
#
# 三条纪律（票面 §3）：
#
# - **一条声明装齐** A 族流水线 / 三条钩子 / 一个修饰器 / 座位标签（同 id 的两条 ``SkillDef``
#   会被 ``CATALOG`` 的字典推导静默覆盖，`shapes.md` §3.9）；
# - **状态住 `skill_state`**（per-instance 位段，布局见下），**不建标记**（Q6 A：失效暂停、
#   死亡结束——标记的寿命是另一套语义）；
# - **帧内游标**（``sizi_drawn`` / ``sizi_hit`` / ``sizi_extra_hit`` / ``sizi_announced``）
#   保证 ``TURN_END`` 的重入不重摸、不重扣、不重公告（失体力会压 ``LIFE_DECREASE`` → 濒死
#   → 死亡，处理器会被重入）。
#
# 演出（用户验收第一窗的报障）：三类效果各要墨字 + 语音，全部走
# :meth:`~sgs.engine.Engine.announce_skill`（帧外只增缓冲：不进记录流、不消耗随机数 ⇒
# 金录像逐字节不变）。① 挂在 ``DAMAGE_AFTER_TAKE`` 的**纯表现段**（``announce_only``，
# 数值定稿之后 ⇒ 判据是"这次【杀】伤害里 +1 真的加上了"）；② / ③ 住 :func:`_sizi_turn_end`
# 里按效果现落（② 每次结算一条、③ 触发时一条）。
# ---------------------------------------------------------------------------

SIZI = hero_skill_id(SHI_ZHONGHUI, "sizi")
"""【肆恣】的全限定技能 id。"""

_SIZI_CHARGE = ChargeDecl(x=4, y=4, cost=1)
"""蓄力技（4/4）：初值 4 / 上限 4；``cost=1`` 只作最小消耗（Q3 的「任意点」不由框架表达）。"""

_SIZI_REMAINING_SHIFT = 86
"""`skill_state` 里**剩余回合数**的起始位（位 86..88 = 0..7；0 = 未激活）。

为什么从 86 起：既有位段到 85 为止（``hero_mou_gong_zhi._ZHANGWU_COUNT_SHIFT`` = 82..85），
位分配总表见 :mod:`sgs.skills.hero_bingshi_shi` 的模块 docstring（10 / 11 从 101 起）。
四段（剩余回合 / X / 额外 / 本回合用杀集）**不进** ``_PHASE_STATE_MASK`` / ``_TURN_USED``：
它们的复位点是 ``TURN_START``（用杀集）与「结束」本身（其余三段），不是出牌阶段 / 回合末。
"""

_SIZI_X_SHIFT = 89
"""`skill_state` 里**发动时选定的 X**（位 89..91 = 1..4）：效果 1/2/3 都不断言它，
保留它是为了"额外分支定格于哪一次 X"能在同一条记法里读出来（排障 / 回放用）。"""

_SIZI_EXTRA_BIT = 1 << 92
"""效果 3 的**额外分支开关**（1 位）：发动时 ``X > 体力`` 定格（Q2 A），整个持续期不变。"""

_SIZI_USED_SLASH_SHIFT = 93
"""「**本回合**使用过【杀】的座位」位段起始位（位 93..100 = 座位 0..7）。

作用域 = 一个回合（每个 ``TURN_START`` 清，**不是**只清自己的）；内建上限 8 座
（``RuleConfig.player_count`` 的闭集 2/4/5/6/7/8），与既有座位位段一致。
"""

_SIZI_REMAINING_MASK = 0b111 << _SIZI_REMAINING_SHIFT
_SIZI_X_MASK = 0b111 << _SIZI_X_SHIFT
_SIZI_USED_SLASH_MASK = 0xFF << _SIZI_USED_SLASH_SHIFT
"""三段位掩码（读 / 写都只碰自己那几位，不整段重写 ``skill_state``）。"""

_SIZI_ASK_AMOUNT = f"{SIZI}:amount"
"""手写询问位置（``ask_option`` 的 ``skill_id``）：X 那一问「选择消耗的蓄力点数（1~N）」。

投影按 `SELECT_OPTION` 的 ``skill_id`` 冒号后那段取逐步文案 ⇒ 键 = ``amount``
（``SkillDef.step_requirements`` 的同一行）。
"""

_SIZI_AMOUNT_SUFFIX = " 点"
_SIZI_AMOUNT_TEXT = "{}" + _SIZI_AMOUNT_SUFFIX
"""选项文本模板（Q3 的「N 点」）。

**选项 id 与显示文本是同一句**：本仓前端的选择型按钮读 ``options.js:OPTION_LABELS[option] ||
option``（引擎的 ``option_texts`` 只进弹窗的 ``option_details`` 行），像【奇谋】那样把中文
直接当选项 id，界面就**零改动**读到「N 点」；``option_texts`` 仍逐项下发同一句（弹窗路径读它）。
"""

_SIZI_DONE = "sizi_done"
_SIZI_PAID = "sizi_paid"
"""帧私有：X 点已经付过（spend_charge 可能压 CHARGE_SPENT 子帧挂起）。"""
"""帧私有：这一次发动的点数已经付掉、激活状态已经落下（重入不重复付 / 不重复落）。"""

_SIZI_DRAWN = "sizi_drawn"
"""帧私有：本回合末的两张已经摸过（``draw_for_hand`` 会内联派发「获得牌后」而挂起）。"""

_SIZI_HIT = "sizi_hit"
"""帧私有：**已经失过 1 点**的座位位集（位 = 座位号）。

**必须在压帧之前落位**：``LIFE_DECREASE`` 子帧会跑濒死 / 死亡，重入后重新收集候选时
"用杀集"是同一份（位段只在 ``TURN_START`` 清），没有这个游标就会重复扣同一个座位。
"""

_SIZI_EXTRA_HIT = "sizi_extra_hit"
"""帧私有：效果 3 的那 1 点已经结算过（同一次回合末只结算一次）。"""

_SIZI_ANNOUNCED = "sizi_announced"
"""帧私有：效果 2 的那条公告已经落过（``draw_for_hand`` 会内联派发「获得牌后」而挂起，
处理器重入时不许再公告一次——与 ``_SIZI_DRAWN`` 的寿命同源，但要分开记：摸牌段可能
因短摸**不**公告，公告的位置又在摸牌完成之后）。"""


def _sizi_state_key(state: GameState, seat: int) -> str | None:
    """``seat`` 的【肆恣】实例键；没有这条技能 ⇒ ``None``。

    用 ``include_suppressed=True`` 找键：**失效 ≠ 失去**——暂停期结束要接着读同一份窗口
    （与 ``skill_used_this_turn`` / ``limited_skill_used`` 同一条解析口径）。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == SIZI:
            return instance_key(instance)
    return None


def _sizi_flags(state: GameState, seat: int) -> int:
    """``seat`` 的【肆恣】实例位（没有实例 / 没有状态 ⇒ ``0``）。"""
    key = _sizi_state_key(state, seat)
    return 0 if key is None else int(state.skill_state.get(key, 0))


def _sizi_write(
    state: GameState, seat: int, *, set_mask: int = 0, clear_mask: int = 0
) -> None:
    """按位写一次（先清 ``clear_mask``、再或上 ``set_mask``；实例不在 ⇒ 零动作）。"""
    key = _sizi_state_key(state, seat)
    if key is None:
        return
    value = int(state.skill_state.get(key, 0))
    state.skill_state[key] = (value & ~int(clear_mask)) | int(set_mask)


def sizi_window(state: GameState, seat: int) -> tuple[int, bool]:
    """【肆恣】的持续窗口 ``(剩余回合数, 额外分支是否生效)``；未激活 ⇒ ``(0, False)``。

    **座位标签的唯一读口**（``tools/sgs_web/projection.py`` 的 ``_sizi_badge`` 直接调它，
    投影不重算位段）；也是本模块内部的"生效了吗"判据（修饰器 / 回合末都用它）。
    """
    flags = _sizi_flags(state, seat)
    remaining = (flags & _SIZI_REMAINING_MASK) >> _SIZI_REMAINING_SHIFT
    return remaining, bool(flags & _SIZI_EXTRA_BIT)


def _sizi_active(state: GameState, seat: int) -> bool:
    """窗口是否生效（``remaining > 0``）。"""
    return sizi_window(state, seat)[0] > 0


def _sizi_begin(state: GameState, seat: int, x: int) -> None:
    """落激活状态（**代价已由调用方付掉**）：剩余 = X、X = X、额外 = ``X > 体力``。

    ``extra`` 在这里**定格**（Q2 A）：之后体力怎么变都不再重算——效果 3 的开关是一次判定，
    不是每回合末的条件。

    **不碰**「本回合使用过【杀】」位集（窗口 1 的报障）：那是**回合级**事实，发动前本回合
    用过的也算（票面的「刻意的读数 7」），唯一复位点是每个 ``TURN_START``。旧实现在这里
    顺手清它 ⇒ 用户复现次序（先用【杀】→ 再发动 → 本回合不再出杀）回合末读成"无人用杀"，
    用杀者不掉血、额外分支反而误触发。
    """
    extra = int(x) > int(state.player(seat).hp)
    _sizi_write(
        state,
        seat,
        clear_mask=(_SIZI_REMAINING_MASK | _SIZI_X_MASK | _SIZI_EXTRA_BIT),
        set_mask=(
            ((int(x) & 0b111) << _SIZI_REMAINING_SHIFT)
            | ((int(x) & 0b111) << _SIZI_X_SHIFT)
            | (_SIZI_EXTRA_BIT if extra else 0)
        ),
    )


def _sizi_end(state: GameState, seat: int) -> None:
    """清窗口（"结束"的唯一写口：X 用完 / 你的回合开始 / 你死亡）。

    同样**不碰**用杀集：窗口结束不是回合结束，位集留到下一个 ``TURN_START`` 自然清掉
    （多留几个位没有读者——效果 2/3 只在窗口生效时才读它）。
    """
    _sizi_write(
        state,
        seat,
        clear_mask=(_SIZI_REMAINING_MASK | _SIZI_X_MASK | _SIZI_EXTRA_BIT),
    )


def _sizi_used_slash(state: GameState, seat: int) -> frozenset[int]:
    """本回合**使用过【杀】**的座位集合（效果 2/3 的集合面）。"""
    bits = (_sizi_flags(state, seat) & _SIZI_USED_SLASH_MASK) >> _SIZI_USED_SLASH_SHIFT
    return frozenset(index for index in range(8) if bits >> index & 1)


def _sizi_announce(host: Any, seat: int, targets: tuple[int, ...] = ()) -> None:
    """公告一次**可见效果**（墨字 + 语音）：帧外只增缓冲，不写状态、不落记录、不取随机数。

    窗口 1 的报障（用户：「恣肆的效果发生时（①增伤、②失去体力、③失去体力）都要有演出」）：
    三个效果各按"这一次效果**真的发生了**"现落一条，不走 ``Hook.announce``（那是"这条强制
    段被派发过"的声明面，判据不同）。

    ``targets`` = 这次效果作用到的座位：① 挨打的人 / ② 本回合用过【杀】的人 / ③ 当前回合
    角色；② 的摸牌段没人用杀时是空目标（前端只飘字 + 白光，不画线）。

    引擎之外的测试替身没有这条入口时静默跳过（与 ``catalog._note_activation`` / 【整军】
    的 ``getattr`` 兜底同一姿态）。
    """
    announce = getattr(host, "announce_skill", None)
    if announce is None:
        return None
    announce(int(seat), SIZI, targets=tuple(int(target) for target in targets))
    return None


def _sizi_amount_choices(points: int) -> tuple[str, ...]:
    """X 的选项闭集：``1..points`` 逐档，每档的 id / 文本都是「N 点」（Q3）。"""
    return tuple(_SIZI_AMOUNT_TEXT.format(n) for n in range(1, int(points) + 1))


def _sizi_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """A 族候选：出牌阶段限一次 ∧ **付得起 1 点**（Q3：0 点不给入口）。"""
    if not _can_offer(state, ctx):
        return current
    pool = charge_capability(state, ctx.owner)
    if pool is None or not pool.can_pay(1):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _sizi_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：问 X（手写 ``ask_option``、可取消）→ 付点数 → 落窗口。

    ``steps=()`` 是**必需的**（票面 §3）：出牌阶段那一问已经由 A 族按钮回答，X 这一问是
    "发动之后的第一步"，住 ``effect``。取消 = 整条不发动、**代价还没付**（Q3 的兜底）。

    重入：``ask_option`` 的答案按 ``(skill_id, actor)`` 帧内缓存 ⇒ 不会重问；付点数与落窗口
    之间没有挂起点，故只需 ``_sizi_done`` 挡住"整段重跑时再付一次"。
    """
    del answers
    owner = int(frame.data["source"])
    state = host.state
    if frame.data.get(_SIZI_DONE):
        return None
    pool = host.charge_pool(owner)
    if pool is None:
        return None
    # 上限夹一道：种子 / 失去技能后的余额可能大于当前上限（gain / spend 各自夹过，
    # 这里只是让选项面与"付得起"的判断同源）。
    points = min(int(pool.points), int(pool.cap))
    if points <= 0:
        return None
    choices = _sizi_amount_choices(points)
    answer = host.ask_option(
        frame,
        owner,
        Timing.PHASE_PLAY_IDLE,
        skill_id=_SIZI_ASK_AMOUNT,
        options=choices,
        optional=True,
        option_texts={choice: choice for choice in choices},
    )
    if host.suspended(answer):
        return "stay"
    if host.cancelled(answer):
        # 发起者在窗口外已阵亡 / 已失效（dead-actor-in-flight 票 01）：这一问没有发生。
        return None
    if isinstance(answer, Pass):
        return None
    choice = str(answer.choice)
    if choice not in choices:
        return None
    x = int(choice.removesuffix(_SIZI_AMOUNT_SUFFIX))
    if not frame.data.get(_SIZI_PAID):
        frame.data[_SIZI_PAID] = True
        paid = host.spend_charge(frame, owner, x)
        if paid == "stay":
            return "stay"
        if not paid:
            return None
    frame.data[_SIZI_DONE] = True
    _sizi_begin(state, owner, x)
    return None


SIZI_FLOW = SkillFlow(name="sizi", steps=(), effect=_sizi_effect)
"""【肆恣】的零步流水线：[是否发动] → 问 X → 付点数 → 落窗口（Q3）。"""


def _sizi_use_condition(host: Any, frame: Any) -> bool:
    """计数条件：**任何人**使用中的牌是【杀】**族**（属性 / 转化 / 虚拟产物同族）。

    **刻意不**自校 ``MATCH_OWNER_KEY``：效果 2/3 要的是全场的【杀】。也不自校"窗口已开"——
    记录的是"**本回合**使用过【杀】"这个回合级事实（与牌面同口径：发动前本回合用过的也算），
    用杀集在每个 ``TURN_START`` 清一次。
    """
    del host
    card = frame.data.get("card")
    return card is not None and is_slash(behavior_for(card))


def _sizi_note_use(host: Any, frame: Any) -> None:
    """簿记：把这次使用的**座位**记进"本回合使用过【杀】"位集。"""
    owner = int(frame.data["skill_owner"])
    source = frame.data.get("source")
    if source is None:
        return None
    _sizi_write(host.state, owner, set_mask=1 << (_SIZI_USED_SLASH_SHIFT + int(source)))
    return None


def _sizi_turn_start(host: Any, frame: Any) -> None:
    """``TURN_START`` 强制簿记：每回合清"使用过【杀】"位集；**你的**回合开始 ⇒ 先到者结束。

    两段的作用域不同（Q6 A）：用杀集是"一个回合"，每个座位的回合开始都清；窗口是"你的回合
    开始"，只认 ``source == 持有者``。额外回合不豁免——它同样走 ``TURN_START``（票面 Q6）。
    """
    owner = int(frame.data["skill_owner"])
    state = host.state
    _sizi_write(state, owner, clear_mask=_SIZI_USED_SLASH_MASK)
    if frame.data.get("source") == owner:
        _sizi_end(state, owner)
    return None


def _sizi_turn_end_condition(host: Any, frame: Any) -> bool:
    """触发条件：窗口生效中 ∧ 持有者还活着（你死亡 ⇒ 结束，Q6 A）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    state = host.state
    return _sizi_active(state, int(owner)) and state.player(int(owner)).alive


def _push_sizi_life_loss(host: Any, frame: Any, seat: int) -> None:
    """压一条**失去体力**子帧（``source=None``：不是伤害、没有来源；规则 §4.15）。"""
    del frame
    host.push_frame(
        FrameKind.LIFE_DECREASE,
        {"target": int(seat), "source": None, "amount": 1},
        timing=Timing.LIFE_DECREASE_BEFORE,
    )


def _sizi_turn_end(host: Any, frame: Any) -> Any:
    """``TURN_END`` 强制结算（Q5 A 的次序）：先摸 2 张 → 从当前回合角色起逆时针逐个失 1 点
    → （额外分支）无人用杀则当前回合角色失 1 点 → 剩余回合数 -1，到 0 结束。

    重入纪律：``LIFE_DECREASE`` 子帧会跑濒死 / 死亡，处理器会被重入，故三个帧私有游标
    （:data:`_SIZI_DRAWN` / :data:`_SIZI_HIT` / :data:`_SIZI_EXTRA_HIT`）**先落位再压帧**。
    失体力走无来源的 ``LIFE_DECREASE``（`06` 的既有口径；不是伤害 ⇒ 不触发伤害类技能）。

    **演出**（窗口 1）：② 每次结算一条（目标 = 用杀集），③ 触发时再来一条（目标 = 当前
    回合角色）。两条都走 :func:`_sizi_announce`（帧外只增缓冲），游标各自先落位 ⇒ 重入
    不重复公告。
    """
    owner = int(frame.data["skill_owner"])
    state = host.state
    turn = frame.data.get("source")
    if not _sizi_active(state, owner):
        return None
    if not state.player(owner).alive:
        # 你死亡 ⇒ 结束（Q6 A）。死者的实例已不解析（钩子不会派发到这里），这一行是兜底。
        _sizi_end(state, owner)
        return None
    # ① 先摸两张（短摸 ⇒ 平局并终止，G10）。
    if not frame.data.get(_SIZI_DRAWN):
        frame.data[_SIZI_DRAWN] = True
        control = host.draw_for_hand(frame, owner, 2)
        if control == "stay":
            return "stay"
        if control is False:
            return None
    # ② 从**当前回合角色**起逆时针逐个失 1 点（Q5 A；每个角色一回合至多 1 点）。
    used = _sizi_used_slash(state, owner)
    # ② 的演出：摸两张这一步真的发生了（短摸 / 平局在上一段就返回，走不到这里）⇒ 公告一次。
    # 目标 = 本回合用过【杀】的座位；没人用杀时是空目标（摸牌本身仍是可见效果）。
    if not frame.data.get(_SIZI_ANNOUNCED):
        frame.data[_SIZI_ANNOUNCED] = True
        _sizi_announce(host, owner, tuple(sorted(used)))
    origin = owner if turn is None else int(turn)
    processed = int(frame.data.get(_SIZI_HIT, 0))
    for seat in seats_from(state, origin, len(state.players)):
        if seat not in used or processed >> seat & 1:
            continue
        frame.data[_SIZI_HIT] = processed | (1 << seat)
        _push_sizi_life_loss(host, frame, seat)
        return "stay"
    # ③ 额外分支：整个本回合**无人**使用过【杀】⇒ 当前回合角色失 1 点（Q2 的定格开关）。
    extra = sizi_window(state, owner)[1]
    if extra and turn is not None and not used and not frame.data.get(_SIZI_EXTRA_HIT):
        frame.data[_SIZI_EXTRA_HIT] = True
        # ③ 的演出：目标 = **当前回合角色**（游标先落位 ⇒ 重入不会再公告一次）。
        _sizi_announce(host, owner, (int(turn),))
        _push_sizi_life_loss(host, frame, int(turn))
        return "stay"
    # ④ 剩余回合数 -1；到 0 结束。
    remaining = sizi_window(state, owner)[0]
    if remaining <= 1:
        _sizi_end(state, owner)
    else:
        _sizi_write(
            state,
            owner,
            set_mask=(remaining - 1) << _SIZI_REMAINING_SHIFT,
            clear_mask=_SIZI_REMAINING_MASK,
        )
    return None


def _sizi_damage_bonus(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """``DAMAGE_BASE_AMOUNT``：效果 1「**所有角色**使用【杀】造成的伤害+1」（卡牌级）。

    ``ctx.owner`` = 这条修饰器属于谁（= 肆恣的持有者），``ctx.subject`` = 伤害来源——**刻意
    不比较二者**：牌面写"所有角色"，别人的【杀】同样 +1（对照【裸衣】写"你为伤害来源"，
    故它有 ``ctx.owner == ctx.subject`` 那一条）。传导帧不派发本挂点（``damage_amount`` 的
    既有口径），因此连环传导不会重复加。
    """
    if ctx.card is None:
        return current
    if not _sizi_active(state, ctx.owner):
        return current
    if not is_slash(behavior_for(ctx.card)):
        return current
    return current + 1


def _sizi_bonus_applies(frame: Any) -> bool:
    """这次伤害是不是**源头**的【杀】族伤害（效果 1 的适用面，与修饰器同一条判据）。

    与 :func:`_sizi_damage_bonus` 逐条对齐：有渠道牌 ∧ 牌族是【杀】∧ 不是传导帧
    （传导帧的 ``chain`` 为真，``damage_amount`` **不**派发 ``DAMAGE_BASE_AMOUNT``）。
    """
    channel = frame.data.get("channel")
    if channel is None or bool(frame.data.get("chain")):
        return False
    return is_slash(behavior_for(channel))


def _sizi_bonus_announce_condition(host: Any, frame: Any) -> bool:
    """效果 1 的公告条件：窗口生效中 ∧ 这一次伤害真的来自一张【杀】。

    挂点选 ``DAMAGE_AFTER_TAKE``（**数值定稿之后**、逐点派发的第 1 轮）：这正是
    ``DAMAGE_BASE_AMOUNT`` 的 +1 已经烘进 ``frame.data["amount"]`` 的位置，故公告的是
    "这一次【杀】伤害里 +1 真的加上去了"，不是"这张牌是【杀】"。两条兜底：被防止的伤害
    引擎根本不派发本时机（``emit_frame_timing`` 的 ``Tag.PREVENTED`` 早退），数值 ≤ 0 的
    那一次只落记录、条件再挡一道。

    ``per_point=False``（缺省）：一次伤害事件只公告**一次**——【杀】+1 后是 2 点伤害，
    逐点派发会跑两轮，第 2 轮起这条钩子没有机会。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or not _sizi_active(host.state, int(owner)):
        return False
    if int(frame.data.get("amount", 0)) <= 0:
        return False
    return _sizi_bonus_applies(frame)


def _sizi_bonus_announce(host: Any, frame: Any) -> None:
    """效果 1 的演出：每挨一次**加成之后**的【杀】伤害公告一次（座位 = 持有者，目标 = 承受者）。

    纯表现段（``announce_only=True``）：只写帧外缓冲（``Engine.skill_activations``），
    不写状态、不落记录、不取随机数 ⇒ 47 条金录像逐字节不变。
    """
    _sizi_announce(host, int(frame.data["skill_owner"]), (int(frame.data["target"]),))
    return None


_SIZI = ActiveSkill(
    SHI_ZHONGHUI,
    "sizi",
    _sizi_offers,
    flow=SIZI_FLOW,
    charge=_SIZI_CHARGE,
    hooks=(
        # 效果 2/3 的集合面：全场每一张**使用**的【杀】（簿记段，静默跑、不进任何面）。
        Hook(
            Timing.USE_ON_USE,
            handler=_sizi_note_use,
            condition=_sizi_use_condition,
            forced=True,
            bookkeeping=True,
        ),
        # 效果 2/3 的结算：每个座位的回合末（强制段——牌面没有「可以」）。
        Hook(
            Timing.TURN_END,
            handler=_sizi_turn_end,
            condition=_sizi_turn_end_condition,
            forced=True,
        ),
        # 两个复位：每回合清"使用过【杀】"位集；你的回合开始结束窗口（Q6 A）。
        Hook(Timing.TURN_START, handler=_sizi_turn_start, forced=True, bookkeeping=True),
        # 效果 1 的演出（窗口 1）：+1 已经烘进这次【杀】伤害的数值里时公告一次。
        # 纯表现段（`announce_only`）——只写帧外缓冲，不改任何结算，也不让这条时机多落记录。
        Hook(
            Timing.DAMAGE_AFTER_TAKE,
            handler=_sizi_bonus_announce,
            condition=_sizi_bonus_announce_condition,
            forced=True,
            announce_only=True,
        ),
    ),
    extra_modifiers=(Modifier(ModifierPoint.DAMAGE_BASE_AMOUNT, _sizi_damage_bonus),),
    requirement=(
        "出牌阶段限一次，你可消耗任意点蓄力点，然后执行以下效果直至X个回合结束后或者"
        "你的回合开始时（X为你消耗的蓄力点数）：1.所有角色使用【杀】造成的伤害+1；"
        "2.一名角色的回合结束时，你摸两张牌且于本回合内使用过【杀】的角色各失去1点体力。"
        "若X大于你的体力值，执行一个额外效果：3.一名角色的回合结束时，若没有角色于本回合内"
        "使用过【杀】，当前回合角色失去1点体力。"
    ),
    step_requirements={"amount": "选择消耗的蓄力点数（1~N）"},
    # skill-display 的既有登记面：座位常驻标签「肆恣 X」（数据在 `BADGE_PROVIDERS`）。
    badge=BadgeKind.WINDOW,
)
"""势钟会【肆恣】的完整声明（A 族流水线 + 三条钩子 + 一个卡牌级加伤 + 座位标签）。

``preactivated`` 保持缺省 ``False``：``steps=()`` 时清单恒空，翻了等于把技能按钮关掉
（`shapes.md` §4 的准入表；先例 = 【苦肉】【业炎】【乱武】【星魂】）。
"""



# ---------------------------------------------------------------------------
# 兵势篇-奇包·势邓艾【屯田】（bingshi-qi-dengai 票 01；用户 2026-12-23 签 Q3–Q7 / Q16）
#
#   屯田
#     蓄力技，（0/0）①当你失去一张非伤害类卡牌后，你获得1点蓄力点。
#     ②出牌阶段限一次，你可以消耗任意点“蓄力”点，令至多等量名角色从牌堆或弃牌堆中各获得
#     一张红桃牌。
#     ③一名角色的回合开始时，若你的蓄力点已满，你摸一张牌且你的蓄力点上限+1。
#
# - ① = ``MOVE_AFTER`` 强制钩子：按 ``lost_cards`` 逐张判「非伤害类」；伤害类 = 杀族 +
#   伤害类普通锦囊 + 闪电（``hero_bingshi_qi.is_damage_card``，用户 Q3 签）。每张 +1 点，
#   受 `gain_charge` 的 `min(points, cap)` 夹取。
# - ② = A 族主动：零步流水线 + 手写 X（``ask_option``，「1 点」…「当前点数」；X 可超过存活
#   角色数）→ 立刻 ``spend_charge``（框架票 02：可能压 CHARGE_SPENT 子帧 → 凿险先拿牌）→
#   选 1..min(X, 存活数) 名角色 → 每名用 ``request_named_cards`` 从牌堆优先、弃牌堆补缺取一张
#   红桃（不够只发私有提示、不退点）。X 那一问 Pass = 不扣点；A 族发起位在点技能按钮时已落。
# - ③ = ``TURN_START`` 强制钩子：``pool.points >= pool.cap``（0/0 也算满，用户 Q4 签）→
#   摸 1 张（先）→ `increase_charge_cap` +1（后，框架票 03）。
# ---------------------------------------------------------------------------

TUNTIAN = hero_skill_id(SHI_DENGAI, "tuntian")
"""【屯田】的全限定技能 id。"""

_TUNTIAN_CHARGE = ChargeDecl(x=0, y=0, cost=1)
"""蓄力技（0/0）：初值 0 / 上限贡献 0；``cost=1`` 只作最小消耗（X 由 ② 手写）。"""

_TUNTIAN_ASK_AMOUNT = f"{TUNTIAN}:amount"
_TUNTIAN_ASK_SEAT = f"{TUNTIAN}:seat"
_TUNTIAN_AMOUNT_SUFFIX = " 点"
_TUNTIAN_AMOUNT_TEXT = "{}" + _TUNTIAN_AMOUNT_SUFFIX

_TUNTIAN_SPENT = "tuntian_spent"
"""帧私有：X 点已经付过（spend_charge 可能压 CHARGE_SPENT 子帧挂起）。"""
_TUNTIAN_SEATS = "tuntian_seats"
"""帧私有：已选角色（重入不重问）。"""
_TUNTIAN_GIVEN = "tuntian_given"
"""帧私有：已经发过牌的座位（``request_named_cards`` 不幂等，重入不重取）。"""
_TUNTIAN_GOT_ANY = "tuntian_got_any"
"""帧私有：本有一次发牌真的取到了牌（语音只在该发生时念）。"""
_TUNTIAN_ANNOUNCED = "tuntian_announced"
"""帧私有：本次效果已经公告过（发言 / 出声一次）。"""
_TUNTIAN_DRAWN = "tuntian_drawn"
"""帧私有：③ 的那一张已经摸过（摸牌可能内联挂起）。"""


def _tuntian_announce(host: Any, seat: int) -> None:
    """公告一次**可见效果**（墨字 + 语音）：帧外只增缓冲，不动记录 / 随机数。"""
    announce = getattr(host, "announce_skill", None)
    if announce is not None:
        announce(int(seat), TUNTIAN)
    return None


def _all_card_names(state: GameState) -> tuple[str, ...]:
    """牌堆检索用的**全部牌名**（「只按花色收窄」的既有写法，同【锦帆】/【黍离】）。"""
    return tuple(dict.fromkeys(card.name for card in state.cards))


def _tuntian_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """A 族候选：出牌阶段限一次 ∧ 付得起 1 点（0 点 / 本阶段已用不给入口）。"""
    if not _can_offer(state, ctx):
        return current
    pool = charge_capability(state, ctx.owner)
    if pool is None or not pool.can_pay(1):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _tuntian_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """② 的提交点：问 X → 付点（触发凿险子帧）→ 选角色 → 逐名取一张红桃。"""
    del answers
    owner = int(frame.data["source"])
    state = host.state

    choice = frame.data.get("tuntian:choice")
    if choice is None:
        pool = host.charge_pool(owner)
        if pool is None:
            return None
        points = min(int(pool.points), int(pool.cap))
        if points <= 0:
            return None
        choices = tuple(_TUNTIAN_AMOUNT_TEXT.format(n) for n in range(1, points + 1))
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            skill_id=_TUNTIAN_ASK_AMOUNT,
            options=choices,
            optional=True,
            option_texts={candidate: candidate for candidate in choices},
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            return None
        if isinstance(answer, Pass):
            return None
        choice = str(answer.choice)
        if choice not in choices:
            return None
        frame.data["tuntian:choice"] = choice
    choice = str(choice)
    x = int(choice.removesuffix(_TUNTIAN_AMOUNT_SUFFIX))

    if not frame.data.get(_TUNTIAN_SPENT):
        frame.data[_TUNTIAN_SPENT] = True
        paid = host.spend_charge(frame, owner, x)
        if paid == "stay":
            return "stay"
        if not paid:
            return None

    seats = frame.data.get(_TUNTIAN_SEATS)
    if seats is None:
        candidates = tuple(player.seat for player in state.players if player.alive)
        if not candidates:
            return None
        hi = min(int(x), len(candidates))
        if hi < 1:
            return None
        answer = host.ask_seats(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            skill_id=_TUNTIAN_ASK_SEAT,
            pool=candidates,
            lo=1,
            hi=hi,
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            return None
        seats = tuple(int(seat) for seat in answer)
        if not seats:
            return None
        frame.data[_TUNTIAN_SEATS] = seats
    seats = tuple(sorted(int(seat) for seat in seats))
    given: list[int] = frame.data.setdefault(_TUNTIAN_GIVEN, [])
    for seat in seats:
        if seat in given:
            continue
        given.append(seat)
        if not state.player(seat).alive:
            continue
        taken = host.request_named_cards(
            frame,
            NamedCardRequest(
                names=_all_card_names(state),
                suits=("heart",),
                zones=(Zone.DECK, Zone.DISCARD),
                count=1,
                to_seat=seat,
            ),
        )
        if taken:
            frame.data[_TUNTIAN_GOT_ANY] = True
    if frame.data.get(_TUNTIAN_GOT_ANY) and not frame.data.get(_TUNTIAN_ANNOUNCED):
        frame.data[_TUNTIAN_ANNOUNCED] = True
        _tuntian_announce(host, owner)
    return None


def _tuntian_lost_condition(host: Any, frame: Any) -> bool:
    """① 的出现条件：持有者这一条操作里失去了至少一张**非伤害类**实体牌。"""
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    return any(
        is_non_damage_card(card)
        for card in lost_cards(move_event(frame), int(owner))
    )


def _tuntian_lost(host: Any, frame: Any) -> None:
    """①：失去的非伤害类牌逐张 +1 点（受上限夹取）；真的加到才公告。"""
    owner = int(frame.data["skill_owner"])
    gained = False
    for card in lost_cards(move_event(frame), owner):
        if is_non_damage_card(card) and host.gain_charge(frame, owner, 1):
            gained = True
    if gained:
        _tuntian_announce(host, owner)
    return None


def _tuntian_turn_start_condition(host: Any, frame: Any) -> bool:
    """③ 的出现条件：每个角色的回合开始 ∧ 持有者存活 ∧ 蓄力点已满（0/0 也算满）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    state = host.state
    if not state.player(owner).alive:
        return False
    pool = charge_capability(state, owner)
    return pool is not None and int(pool.points) >= int(pool.cap)


def _tuntian_turn_start(host: Any, frame: Any) -> Any:
    """③：满 ⇒ 摸 1 张（先）→ 上限 +1（后）。二者都不问。"""
    owner = int(frame.data["skill_owner"])
    state = host.state
    if not state.player(owner).alive:
        return None
    pool = charge_capability(state, owner)
    if pool is None or int(pool.points) < int(pool.cap):
        return None
    if not frame.data.get(_TUNTIAN_DRAWN):
        frame.data[_TUNTIAN_DRAWN] = True
        control = host.draw_for_hand(frame, owner, 1)
        if control == "stay":
            return "stay"
        if control is False:
            return None
    host.increase_charge_cap(frame, owner, 1)
    if not frame.data.get(_TUNTIAN_ANNOUNCED):
        frame.data[_TUNTIAN_ANNOUNCED] = True
        _tuntian_announce(host, owner)
    return None


TUNTIAN_FLOW = SkillFlow(name="shi_dengai_tuntian", steps=(), effect=_tuntian_effect)
"""【屯田】② 的零步流水线：[是否发动] → 手写 X / 选座 / 取红桃。"""

_TUNTIAN = ActiveSkill(
    SHI_DENGAI,
    "tuntian",
    _tuntian_offers,
    flow=TUNTIAN_FLOW,
    charge=_TUNTIAN_CHARGE,
    hooks=(
        # ①：失去非伤害类牌后 → +1（强制；逐张由 handler 循环）。
        Hook(
            Timing.MOVE_AFTER,
            handler=_tuntian_lost,
            condition=_tuntian_lost_condition,
            forced=True,
        ),
        # ③：每个角色的回合开始，满则摸 1 + 上限 +1（强制）。
        Hook(
            Timing.TURN_START,
            handler=_tuntian_turn_start,
            condition=_tuntian_turn_start_condition,
            forced=True,
        ),
    ),
    requirement=(
        "蓄力技，（0/0）①当你失去一张非伤害类卡牌后，你获得1点蓄力点；"
        "②出牌阶段限一次，你可以消耗任意点蓄力点，令至多等量名角色从牌堆或弃牌堆中各"
        "获得一张红桃牌；"
        "③一名角色的回合开始时，若你的蓄力点已满，你摸一张牌且你的蓄力点上限+1。"
    ),
    step_requirements={
        "amount": "选择消耗的蓄力点数（1~N）",
        "seat": "选择至多等量名角色（令其各获得一张红桃牌）",
    },
)
"""势邓艾【屯田】：A 族蓄力技（零步流水线 + 两条帧外强制钩子 + 手写 X / 座位）。"""


def _weilin_offers(state: Any, ctx: Any, current: Any) -> Any:
    """☆【威临】的候选（feng-simayi 票 01）：主体住 ``hero_feng_simayi``，此处只做惰性转发。

    惰性 import 是刻意的：``catalog`` 在末尾 import 本模块的 ``ACTIVE_SKILLS``，而武将模块
    又 import ``catalog`` —— 模块级 import 会成环。
    """
    from sgs.skills.hero_feng_simayi import weilin_offers

    return weilin_offers(state, ctx, current)


def _weilin_pool(state: Any, frame: Any, owner: int, answers: Any) -> tuple[int, ...]:
    """☆【威临】座位步的池（惰性转发到武将模块）。"""
    from sgs.skills.hero_feng_simayi import weilin_seat_pool

    return weilin_seat_pool(state, owner)


def _weilin_effect(host: Any, frame: Any, answers: Any) -> Any:
    """☆【威临】的提交点（用户 Q11 的六步；惰性转发）。"""
    from sgs.skills.hero_feng_simayi import weilin_effect

    return weilin_effect(host, frame, answers)


# ---------------------------------------------------------------------------
# SP武将组1·丁奉【奋迅】（sp1-fuwan-dingfeng 票 02；用户 2026-12-08 签 Q1/Q6）
#
#     出牌阶段限一次，你可以弃置一张牌，令你本回合计算与一名其他角色的距离视为1。
#
# A 族两步流水线（弃一张牌 → 一名其他角色）+ 一条 `DISTANCE_OVERRIDE`（本仓第一条"覆盖最终
# 值"的距离修饰器，框架 = sp1-fuwan-dingfeng 票 04）+ 一条 `TURN_END` 簿记段清位。
# 回调住 `hero_sp1.py`，这里只做惰性转发（与 ☆【威临】同一姿态：模块级 import 会成环）。
# ---------------------------------------------------------------------------


def _fenxun_offers(state: Any, ctx: Any, current: Any) -> Any:
    """【奋迅】的候选（惰性转发到武将模块）。"""
    from sgs.skills.hero_sp1 import fenxun_offers

    return fenxun_offers(state, ctx, current)


def _fenxun_pool(state: Any, frame: Any, owner: int, chosen: Any) -> tuple[int, ...]:
    """【奋迅】座位步的池（惰性转发）。"""
    from sgs.skills.hero_sp1 import fenxun_target_seats

    return fenxun_target_seats(state, frame, owner, chosen)


def _fenxun_effect(host: Any, frame: Any, answers: Any) -> Any:
    """【奋迅】的提交点：弃成本 → 落位本回合的座位（惰性转发）。"""
    from sgs.skills.hero_sp1 import fenxun_effect

    return fenxun_effect(host, frame, answers)


def _fenxun_distance(state: Any, ctx: Any, current: Any) -> Any:
    """`DISTANCE_OVERRIDE`：本回合"我计算与其距离"= 1（惰性转发）。"""
    from sgs.skills.hero_sp1 import fenxun_distance

    return fenxun_distance(state, ctx, current)


def _fenxun_turn_end(host: Any, frame: Any) -> Any:
    """`TURN_END` 簿记段：本回合到期清位（惰性转发）。"""
    from sgs.skills.hero_sp1 import fenxun_turn_end

    return fenxun_turn_end(host, frame)


def _fenxun_turn_end_condition(host: Any, frame: Any) -> bool:
    """`TURN_END` 簿记段的条件：**我的**回合结束（惰性转发）。"""
    from sgs.skills.hero_sp1 import fenxun_turn_end_condition

    return fenxun_turn_end_condition(host, frame)


FENXUN_FLOW = SkillFlow(
    name="fenxun",
    steps=(
        PickCards(zones=(Zone.HAND, Zone.EQUIP), lo=1, hi=1, key="card"),
        PickSeats(lo=1, hi=1, pool=_fenxun_pool, key="seat"),
    ),
    effect=_fenxun_effect,
)
"""【奋迅】的两步流水线：弃一张牌（手牌 ∪ 装备区）→ 一名其他角色。"""


WEILIN_FLOW = SkillFlow(
    name="weilin",
    steps=(PickSeats(lo=1, hi=3, pool=_weilin_pool, key="seat"),),
    effect=_weilin_effect,
)


# ---------------------------------------------------------------------------
# 兵势篇-节包·势陆郁生【润微】（bingshi-jie-lu-yusheng 票 01；用户 2026-12-08 签 Q1–Q15 / D1–D11）
#
# 牌面（移动版官网 hero-detail-619 逐字，= 用户 `技能.txt`）：
#
#     出牌阶段限一次，你可以展示牌堆顶至多五张牌，令一名角色获得其中一种颜色的所有牌。
#     若如此做：
#     【1】每阶段限一次，你失去X张牌后（X为其因此获得的牌数），该技能可以再次发动且
#          不能指定本回合获得过牌的角色为目标；
#     【2】本阶段结束时，你弃置以此法获得的手牌。
#
# 用户签的口径：
# - **展示 = 不移动**（Q2 = B）：牌留在牌堆顶、牌序不变（`deck_reveal` 公开事实，框架票 02）；
#   亮出才进处理区。故本技能**不**走 `need_open_cards` / `draw_open`。
# - **张数**由玩家在 1..min(5, 牌堆 + 弃牌堆) 里选（Q1 = A）；张数步进流水线（Q6 = A，
#   取消不耗本阶段一次）。
# - **颜色**只列展示牌里出现过的（Q8 = A；只有一种时直接选、不问），**先目标后颜色**（Q7 = A）。
# - **再次发动**：每阶段至多一次；`MOVE_AFTER` 累计"你失去的牌"达到 X（Q3 = A）；
#   第二次的目标池 = 存活角色 − **本回合任何获得过牌**的角色（Q4 = 严格，含摸牌；
#   账本「获得牌」= 进入自己的手牌区）。故一般情况第二次不能给自己（自己摸过牌）；
#   只有摸牌阶段被跳过（如【兵粮寸断】）时自己不在掩码里。
# - **标记**（Q5）：以此法获得的牌挂「润微」牌标签（`CardTagType.RUNWEI`，自书同形）；
#   离手即失、本阶段结束即清；阶段末弃置**此刻在我手里**的润微牌。
# - 发动的次数用 `_PHASE_USE_MASK`（0/1/2）自管（与【谦逊】同姿态：`once_per_phase=False`）。
# ---------------------------------------------------------------------------

SHI_LU_YUSHENG = "shi_lu_yusheng"
"""势陆郁生的武将 id（`heroes.bingshi_jie.json`）。"""

RUNWEI = hero_skill_id(SHI_LU_YUSHENG, "runwei")
"""势陆郁生【润微】的全限定技能 id。"""

RUNWEI_REVEAL_LIMIT = 5
"""「至多五张」的那个 5。"""

_RUNWEI_ASK_COUNT = f"{RUNWEI}:count"
_RUNWEI_ASK_COLOR = f"{RUNWEI}:color"
_RUNWEI_ASK_SEAT = f"{RUNWEI}:seat"

_RUNWEI_COUNTED = "runwei_counted"
"""帧私有：本次发动次数的 +1 已落（重入不重复）。"""

_RUNWEI_SHOWN = "runwei_shown"
"""帧私有：本次展示的牌 id（自顶向下；重入不重复展示）。"""

_RUNWEI_COLOR = "runwei_color"
"""帧私有：本次选定的颜色（重入不重问）。"""

_RUNWEI_TARGET = "runwei_target"
"""帧私有：本次的目标座位（重入不重问）。"""

_RUNWEI_MOVED = "runwei_moved"
"""帧私有：这批牌已经搬给目标（重入不重搬）。"""

_RUNWEI_END_BATCH = "runwei_end_batch"
"""帧私有：本阶段末要弃置的那批牌（定格，挂起续跑不重算）。"""

_RUNWEI_END_DONE = "runwei_end_done"
"""帧私有：本阶段末的"清掉全场剩余标记"已经做过。"""

_RUNWEI_GAINED_SHIFT = 136
"""【润微】"本回合获得过牌的角色"座位掩码的起始位（8 位，136..143）。

作用域 = **一个游戏回合**（不是出牌阶段）⇒ **不**进 `catalog._PHASE_STATE_MASK`；由本模块的
`TURN_START` 簿记钩子清。Q4 的严格读法：**任何**进入手牌的移动（含摸牌）都置位。
"""

_RUNWEI_GAINED_MASK = 0xFF << _RUNWEI_GAINED_SHIFT
"""【润微】"本回合获得过牌的角色"位段（座位号 = 位序号 - ``_RUNWEI_GAINED_SHIFT``）。"""

_RUNWEI_COLOR_IDS = {Color.RED: "runwei:red", Color.BLACK: "runwei:black"}
_RUNWEI_COLOR_BY_ID = {option: color for color, option in _RUNWEI_COLOR_IDS.items()}


def _runwei_state_key(state: GameState, seat: int) -> str | None:
    """``seat`` 的【润微】实例键（没有实例 ⇒ ``None``）。"""
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == RUNWEI:
            return instance_key(instance)
    return None


def _runwei_flags(state: GameState, seat: int) -> int:
    """``seat`` 的【润微】实例位（实例不在 ⇒ ``0``）。"""
    key = _runwei_state_key(state, seat)
    return 0 if key is None else int(state.skill_state.get(key, 0))


def _runwei_write(state: GameState, seat: int, value: int) -> None:
    """覆盖写【润微】实例位（实例不在 ⇒ 零动作）。"""
    key = _runwei_state_key(state, seat)
    if key is not None:
        state.skill_state[key] = int(value)


def _runwei_activation_count(state: GameState, seat: int) -> int:
    """本出牌阶段【润微】已经发动几次（`_PHASE_USE_MASK`，0/1/2）。"""
    return (_runwei_flags(state, seat) & _PHASE_USE_MASK) >> _PHASE_USE_SHIFT


def _runwei_bump_activation(state: GameState, seat: int) -> None:
    """本次发动 +1（封顶 15；候选闸只放 0/1 进来）。"""
    flags = _runwei_flags(state, seat)
    count = ((flags & _PHASE_USE_MASK) >> _PHASE_USE_SHIFT) + 1
    _runwei_write(state, seat, (flags & ~_PHASE_USE_MASK) | (count << _PHASE_USE_SHIFT))


def _runwei_gained_seats(state: GameState, seat: int) -> frozenset[int]:
    """本回合已经获得过牌的座位（Q4 严格；含摸牌）。"""
    bits = (_runwei_flags(state, seat) & _RUNWEI_GAINED_MASK) >> _RUNWEI_GAINED_SHIFT
    return frozenset(index for index in range(8) if bits & (1 << index))


def _runwei_mark_gained(state: GameState, seat: int, gained: int) -> None:
    """把 ``gained`` 记进本回合"获得过牌"的掩码（幂等）。"""
    flags = _runwei_flags(state, seat)
    bits = (flags & _RUNWEI_GAINED_MASK) >> _RUNWEI_GAINED_SHIFT
    bits |= 1 << int(gained)
    _runwei_write(
        state,
        seat,
        (flags & ~_RUNWEI_GAINED_MASK) | ((bits & 0xFF) << _RUNWEI_GAINED_SHIFT),
    )


def _runwei_tag_owner(state: GameState, card_id: int) -> int | None:
    """这张牌上的「润微」标记属于哪个座位（没有 ⇒ ``None``）。"""
    for tag in state.tags_of(int(card_id)):
        if tag.tag_type is CardTagType.RUNWEI and tag.skill_id == RUNWEI:
            return int(tag.owner)
    return None


def _runwei_tagged_hand(state: GameState, seat: int) -> tuple[int, ...]:
    """``seat`` **手牌里**带他自己的「润微」标记的牌（按手牌序）。"""
    return tuple(
        card_id
        for card_id in state.player(seat).hand
        if _runwei_tag_owner(state, card_id) == seat
    )


def _runwei_all_tagged(state: GameState, seat: int) -> tuple[int, ...]:
    """全场带 ``seat`` 的「润微」标记的牌 id（含别人手里的）。"""
    return tuple(
        card_id
        for card_id in state.card_tags
        if _runwei_tag_owner(state, card_id) == seat
    )


def _runwei_available_card_count(state: GameState) -> int:
    """牌堆顶此刻"可展示"的张数上限（= 牌堆 + 弃牌堆；短牌走既有 Z1 补足）。"""
    return len(state.deck) + len(state.discard)


def _runwei_count_options(
    state: GameState, frame: Any, owner: int, answers: Any
) -> tuple[str, ...]:
    """张数步的闭集：``1..min(5, 牌堆 + 弃牌堆)``（至少 1；0 张时候选闸已不出）。"""
    del frame, owner, answers
    limit = min(RUNWEI_REVEAL_LIMIT, _runwei_available_card_count(state))
    # 选项 id 用**短前缀**（`runwei:N`）：`options.js:OPTION_LABELS` 的键与 AI 的
    # `_OPTION_VALUES` 都是短 id；长 id（全限定技能名）在清单里会显示成一长串英文
    # （用户 2026-12-08 实机报障）。
    return tuple(f"runwei:{count}" for count in range(1, max(1, limit) + 1))


def _runwei_target_pool(
    state: GameState, owner: int, *, second: bool
) -> tuple[int, ...]:
    """目标池：第一次 = 任一存活角色（含自己）；第二次 = 排除本回合获得过牌的座位。"""
    gained = _runwei_gained_seats(state, owner) if second else frozenset()
    return tuple(
        player.seat
        for player in state.players
        if player.alive and player.seat not in gained
    )


def _runwei_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """A 族候选：首次（`count == 0`）或【1】已解锁的再次发动（`count == 1 ∧ EXTRA`）。

    `once_per_phase=False`：次数由 `_PHASE_USE_MASK` 自己数（与【谦逊】同姿态）。
    """
    if not _can_offer(state, ctx, once_per_phase=False):
        return current
    flags = _runwei_flags(state, ctx.owner)
    count = (flags & _PHASE_USE_MASK) >> _PHASE_USE_SHIFT
    if count >= 2:
        return current
    if _runwei_available_card_count(state) <= 0:
        return current
    if count == 1:
        if not (flags & _RUNWEI_EXTRA):
            return current
        if not _runwei_target_pool(state, ctx.owner, second=True):
            return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _runwei_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：展示（不移动）→ 颜色 → 目标 → 搬牌 + 挂标 → 记账。

    重入：每段都有自己的帧私有游标（展示 / 颜色 / 目标 / 搬牌 / 次数 +1）。
    """
    state = host.state
    owner = int(frame.data["source"])
    if not frame.data.get(_RUNWEI_COUNTED):
        frame.data[_RUNWEI_COUNTED] = True
        _runwei_bump_activation(state, owner)
    count_before = max(0, _runwei_activation_count(state, owner) - 1)
    second = count_before >= 1

    raw_count = answers.get("count")
    shown_count = 1
    if isinstance(raw_count, str) and raw_count.startswith("runwei:"):
        try:
            shown_count = int(raw_count.rsplit(":", 1)[1])
        except ValueError:
            shown_count = 1
    limit = min(RUNWEI_REVEAL_LIMIT, _runwei_available_card_count(state))
    shown_count = max(1, min(shown_count, max(1, limit)))

    shown = frame.data.get(_RUNWEI_SHOWN)
    if shown is None:
        cards = host.reveal_deck_cards(frame, seat=owner, count=shown_count)
        if cards is None:
            return None
        shown = tuple(card.card_id for card in cards)
        frame.data[_RUNWEI_SHOWN] = shown
    shown = tuple(int(card_id) for card_id in shown)

    present: list[Color] = []
    for card_id in shown:
        color = color_of_suit(state.card(card_id).suit)
        if color not in present:
            present.append(color)
    chosen = frame.data.get(_RUNWEI_COLOR)
    if chosen is None:
        chosen = _RUNWEI_COLOR_IDS[present[0]] if len(present) == 1 else None
        if chosen is None:
            options = tuple(_RUNWEI_COLOR_IDS[color] for color in present)
            answer = host.ask_option(
                frame,
                owner,
                Timing.PHASE_PLAY_IDLE,
                skill_id=_RUNWEI_ASK_COLOR,
                options=options,
                revealed=state.refs(shown),
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                return None
            chosen = str(answer.choice) if hasattr(answer, "choice") else str(answer)
            if chosen not in _RUNWEI_COLOR_BY_ID:
                return None
        frame.data[_RUNWEI_COLOR] = chosen
    color = _RUNWEI_COLOR_BY_ID[str(chosen)]

    target = frame.data.get(_RUNWEI_TARGET)
    if target is None:
        pool = _runwei_target_pool(state, owner, second=second)
        if not pool:
            return None
        if len(pool) == 1:
            target = pool[0]
        else:
            options = tuple(_seat_choice(seat) for seat in pool)
            answer = host.ask_option(
                frame,
                owner,
                Timing.PHASE_PLAY_IDLE,
                skill_id=_RUNWEI_ASK_SEAT,
                options=options,
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                return None
            target = _option_seat(answer)
            if target not in pool:
                return None
        frame.data[_RUNWEI_TARGET] = int(target)
    target = int(target)

    gained = tuple(
        card_id for card_id in shown if color_of_suit(state.card(card_id).suit) is color
    )
    if not gained:
        return None
    if not frame.data.get(_RUNWEI_MOVED):
        control = host.move_in_frame(
            frame,
            state.refs(gained),
            to_zone=ZoneRef(Zone.HAND, target),
            reason=MoveReason.PUT,
            owner=target,
            actor=owner,
        )
        if control == "stay":
            return "stay"
        frame.data[_RUNWEI_MOVED] = True
    for card_id in gained:
        host.add_card_tag(
            int(card_id),
            CardTag(tag_type=CardTagType.RUNWEI, owner=owner, skill_id=RUNWEI),
        )
    if not frame.data.get(_RUNWEI_RECORDED):
        frame.data[_RUNWEI_RECORDED] = True
        flags = _runwei_flags(state, owner)
        flags = (flags & ~_RUNWEI_LAST_GAIN_MASK) | (
            (len(gained) & 0b111) << _RUNWEI_LAST_GAIN_SHIFT
        )
        flags = flags & ~_RUNWEI_LOST_MASK
        _runwei_write(state, owner, flags)
        _runwei_mark_gained(state, owner, target)
    return None


_RUNWEI_RECORDED = "runwei_recorded"
"""帧私有：本次的 X / 目标已记账（重入不重复）。"""


RUNWEI_FLOW = SkillFlow(
    name="runwei",
    steps=(
        PickOption(
            options=_runwei_count_options,
            key="count",
            optional=True,
        ),
    ),
    effect=_runwei_effect,
    once_per_phase=False,
)
"""【润微】的一步流水线：张数（1..min(5, 可用)，`Pass` = 整条取消、不耗本阶段一次）。

颜色 / 目标 / 搬牌住在 ``effect`` 里（颜色依赖"亮出来的牌"，静态步骤表达不了）。
"""


def _runwei_move_condition(host: Any, frame: Any) -> bool:
    """`MOVE_AFTER`：三种用例共用一问——有牌进手牌（记"本回合获得过牌"）、
    带我的「润微」标记的牌离开手牌（寿命①）、或我失去牌（累计 X 解锁再次发动）。

    **刻意不自校 `MATCH_OWNER_KEY` 的"关于我"**：前两条是关于**任何座位**的获得 / 离手，
    自校持有者就看不见别人的获得（Q4 严格），与【摧锋】的 `PLAY_ON_PLAY` 计数同一类
    "不关于我"——审计豁免见 `tests/test_hero_catalog.py:EXEMPT_OWNER_SELF_CHECK`。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    event = move_event(frame)
    if owner is None or event is None:
        return False
    owner = int(owner)
    state = host.state
    if event.to_zone.zone is Zone.HAND and event.to_zone.seat is not None:
        return True
    if event.from_zone.zone is Zone.HAND:
        if any(_runwei_tag_owner(state, card_id) == owner for card_id in event.card_ids):
            return True
    return loses_card(event, owner)


def _runwei_move(host: Any, frame: Any) -> Any:
    """`MOVE_AFTER` 的三段（互斥 / 并存都按事件判）。

    **票 04b**：累计段读**整条操作里失去的牌数**（``lost_cards``，操作末态），不再取首条
    移动的 ``len(event.cards)`` —— 跨区分组的一条操作（手牌 + 装备区）里首条只是其中一组。
    """
    owner = int(frame.data["skill_owner"])
    state = host.state
    event = move_event(frame)
    if event is None:
        return None
    if event.from_zone.zone is Zone.HAND:
        mine = tuple(
            card_id
            for card_id in event.card_ids
            if _runwei_tag_owner(state, card_id) == owner
        )
        if mine:
            host.clear_card_tags(
                CardTagClear.LEAVE_ZONE,
                cards=mine,
                tag_types=(CardTagType.RUNWEI,),
            )
    if event.to_zone.zone is Zone.HAND and event.to_zone.seat is not None:
        _runwei_mark_gained(state, owner, int(event.to_zone.seat))
    flags = _runwei_flags(state, owner)
    if flags & _RUNWEI_EXTRA:
        return None
    last_gain = (flags & _RUNWEI_LAST_GAIN_MASK) >> _RUNWEI_LAST_GAIN_SHIFT
    if last_gain <= 0:
        return None
    if (_runwei_flags(state, owner) & _PHASE_USE_MASK) >> _PHASE_USE_SHIFT != 1:
        return None
    lost_cards_here = lost_cards(event, owner)
    if not lost_cards_here:
        return None
    lost = (flags & _RUNWEI_LOST_MASK) >> _RUNWEI_LOST_SHIFT
    lost = min(7, lost + len(lost_cards_here))
    flags = (flags & ~_RUNWEI_LOST_MASK) | (lost << _RUNWEI_LOST_SHIFT)
    if lost >= last_gain:
        flags |= _RUNWEI_EXTRA
    _runwei_write(state, owner, flags)
    return None


def _runwei_phase_end_condition(host: Any, frame: Any) -> bool:
    """【2】的条件：**我的**出牌阶段结束时（有没有标记由处理段自己判，零动作很便宜）。

    条件只写"这一问是不是我的阶段末"（`source == MATCH_OWNER_KEY`）：这样机械探针
    （把持有者换成别人 ⇒ 条件假）成立；"手里 / 全场还有没有「润微」标记"是处理段的
    fail-closed，不放进条件（否则合成探针需要先造一个带标签的局面）。
    """
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    turn = frame.data.get("source")
    return owner is not None and turn is not None and int(turn) == int(owner)


def _runwei_phase_end(host: Any, frame: Any) -> Any:
    """【2】：弃置**我手里**的润微牌 → 清掉全场剩余的润微标记（"本阶段结束后消失"）。

    弃置走 `DISCARD`；那批牌离手时，`MOVE_AFTER` 的寿命①会先清掉它们的标记。清扫只清
    `CardTagType.RUNWEI`（`tag_types` 过滤），不动同一张牌上的「自书」标记（D2 = A）。
    """
    owner = int(frame.data["skill_owner"])
    state = host.state
    batch = frame.data.get(_RUNWEI_END_BATCH)
    if batch is None:
        batch = _runwei_tagged_hand(state, owner)
        frame.data[_RUNWEI_END_BATCH] = batch
    if batch:
        control = host.move_in_frame(
            frame,
            state.refs(batch),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    if not frame.data.get(_RUNWEI_END_DONE):
        frame.data[_RUNWEI_END_DONE] = True
        rest = _runwei_all_tagged(state, owner)
        if rest:
            host.clear_card_tags(
                CardTagClear.LEAVE_ZONE,
                cards=rest,
                tag_types=(CardTagType.RUNWEI,),
            )
    return None


def _runwei_turn_start(host: Any, frame: Any) -> None:
    """`TURN_START` 簿记段：清「本回合获得过牌」的座位掩码（一个游戏回合的作用域）。"""
    owner = int(frame.data["skill_owner"])
    flags = _runwei_flags(host.state, owner)
    if flags & _RUNWEI_GAINED_MASK:
        _runwei_write(host.state, owner, flags & ~_RUNWEI_GAINED_MASK)
    return None


_RUNWEI = ActiveSkill(
    SHI_LU_YUSHENG,
    "runwei",
    _runwei_offers,
    flow=RUNWEI_FLOW,
    preactivated=True,
    hooks=(
        # 记"本回合获得过牌"（Q4 严格；含摸牌）+ 「润微」标记的离手寿命 + 失去 X 张解锁。
        Hook(
            Timing.MOVE_AFTER,
            handler=_runwei_move,
            condition=_runwei_move_condition,
            forced=True,
            bookkeeping=True,
        ),
        # 【2】本阶段结束：弃置我手里的润微牌 + 清掉全场剩余的润微标记。
        Hook(
            Timing.PHASE_PLAY_END,
            handler=_runwei_phase_end,
            condition=_runwei_phase_end_condition,
            forced=True,
        ),
        # 「本回合获得过牌」掩码的复位（一个游戏回合）。
        Hook(
            Timing.TURN_START,
            handler=_runwei_turn_start,
            forced=True,
            bookkeeping=True,
        ),
    ),
    requirement=(
        "出牌阶段限一次，你可以展示牌堆顶至多五张牌，令一名角色获得其中一种颜色的所有牌。"
        "若如此做：1.每阶段限一次，你失去X张牌后（X为其因此获得的牌数），该技能可以再次"
        "发动且不能指定本回合获得过牌的角色为目标；2.本阶段结束时，你弃置以此法获得的手牌"
    ),
    step_requirements={
        "count": "展示牌堆顶至多五张牌",
    },
)
"""【润微】：A 族 + 一步张数清单 + 三条钩子（获得掩码 / 阶段末 / 回合初），次数自管。"""


ACTIVE_SKILLS: tuple[ActiveSkill, ...] = (
    # 兵势篇-节包·势陆郁生【润微】（bingshi-jie-lu-yusheng 票 01）：A 族 + 一步张数 +
    # 「展示不移动」原语 + 牌标签 + 全场获得掩码。
    _RUNWEI,
    # 兵势篇-势包·势钟会【肆恣】（bingshi-shi-zhonghui 票 09）：A 族第一条
    # 「帧外钩子 + 卡牌级加伤 + 座位标签」全装在同一条声明上的蓄力技。
    _SIZI,
    # 袖里乾坤-武将组2·曹纯【缮甲】（caochun-jie-wolong 票 01）。
    _SHANJIA,
    # 一将成名-2013·满宠【峻刑】（yijiang-2013-manchong-caochong 票 01）。
    _JUNXING,
    # 一将成名-2012·钟会 ☆【排异】（yijiang-2012-zhonghui 票 01；觉醒后被授予的 A 族技）。
    _ZHONGHUI_PAIYI,
    # 界一将成名-2012·界钟会 ☆【排异】（同票 02；与标版同一份实现、区键不同）。
    _JIE_ZHONGHUI_PAIYI,
    # 神话再临-山包·邓艾 ☆【急袭】（shan-dengai 票 01；觉醒后被授予的 A 族技）：
    # 选「田」（武将牌上的牌 ⇒ `heroPick` 弹窗）+ 选目标 + `start_use(转化牌)`。
    _DENGAI_JIXI,
    # jie-shan-batch 票 02：界邓艾 ☆【急袭】（C 档同文对，读界屯田的「田」区）。
    _JIE_DENGAI_JIXI,
    # 一将成名-2011·OL 表：陈宫【明策】（yijiang-2011-chengong-masu 票 01）/ 马谡【散谣】（票 02）。
    _MINGCE,
    _SANYAO,
    # 背水批·票 01：陈武董袭【奋命】（出牌阶段限一次，选一名体力值不大于你的角色）。
    _FENMING,
    # 夏侯霸 ☆【挑衅】（sp1-xiahouba 票 01/02）。
    _XIAHOUBA_TAOXIN,
    # 神话再临-山包·姜维【挑衅】（shanbao-jiangwei 票 01）：与夏侯霸逐字同文、同一份段机。
    _JIANGWEI_TAOXIN,
    # jie-shan-batch 票 03：界姜维【挑衅】（B 档小改：目标池 + 显式攻击范围门）。
    _JIE_JIANGWEI_TAOXIN,
    # 谋攻篇-能包·谋姜维【挑衅】（mou-jiangwei 票 01）：蓄力技 4/4，① 主动 + ② 弃牌阶段。
    _MOU_JIANGWEI_TAOXIN,
    # 群英包·「锋势」陆逊【谦逊】（qunying 票 01；用户 2026-11-21 一次签 Q1–Q16；
    # 票 10 起按用户 2026-11-22 的第三轮裁定拆成**代价 / 效果两个事件**）。
    ActiveSkill(
        "qunying_luxun",
        "qianxun",
        _qianxun_offers,
        flow=QIANXUN_COST_FLOW,
        # 票 10 的加法：同一条技能的两份事件流水线都登记（`FLOWS` 静态读第一份 = 代价），
        # 代价事件结算完 ⇒ 再可发动、由解析器换成效果事件那一份。
        event_flows=(QIANXUN_EFFECT_FLOW,),
        flow_resolver=_qianxun_flow,
        # 票 11 的加法：效果窗口开着 ⇒ 下一次出牌阶段询问**点名自动展开**效果事件清单
        # （用户第四轮：代价结算完紧接着执行效果，不手动点第二次发动）。
        auto_start=_qianxun_auto_start,
        requirement=(
            "出牌阶段各限一次，你可【①弃置所有手牌；②受到一点无来源的火焰伤害；③将一张"
            "装备牌当作一张延时类锦囊牌对自己使用】，并执行本回合未被选择过的一项："
            "【①视为使用一张基本牌或普通锦囊牌；②移动场上一张牌；③从牌堆或弃牌堆中获得"
            "一张你指定类型的牌】"
        ),
        step_requirements={
            "cost": "选择一项代价（每项每个出牌阶段限一次；三个效果每回合各一次）",
            "equip": "代价③：选择一张装备牌（手牌 / 装备区）当作延时类锦囊的原料",
            "product": "代价③：选择当作哪一种延时类锦囊（乐不思蜀 / 兵粮寸断 / 闪电）",
            "effect": "选择一项效果（每回合各限一次）",
            "card": "在场上（任何角色的装备区 / 判定区）点选要移动的那张牌",
            "to": "选择目的地角色（该区域已被废除或已有牌的，不能指定）",
            "type": "选择要获得的牌的类别（基本牌 / 锦囊牌 / 装备牌）",
        },
    ),
    # 群英包·「锋势」祢衡【舌剑】（qunying 票 05；用户 2026-11-22 签 Q1–Q5 + 流离口径）：
    # A 族主动入口 + 提供者（借刀 / 乱武，只在自己出牌阶段内）+ 【闪】窗口的跨座位候选
    # + 三条防具旁路修饰器 + 两条强制钩子 + 牌堆顶可见标签，见上面那一段注释。
    _SHEJIAN,
    # 兵势篇-节包·势赵云【武翊】（bingshi-jie 票 01）：四档一张脸（A 族 + 提供者 +
    # 两个修饰器 + 三条钩子 + 座位标签），见 `_WUYI` 的注释。
    _WUYI,
    # SP武将组8·鲁芝【卫境】（sp8-luzhi 票 01）：A 族主动 + 提供者（五扇 USE 窗口），
    # 两个入口共用「每轮限一次」，见 `_WEIJING` 的注释。
    _WEIJING,
    # 始计篇-智包·神郭嘉（shiji-zhi 票 01）：慧识 / 辉逝 / ☆佐幸。
    _HUISHI,
    _HUI_SHI,
    _ZUOXING,
    # 始计篇-智包·陈震（shiji-zhi-luotong-chenzhen 票 02）：歃盟（A 族 + 三步流水线）。
    _SHAMENG,
    # SP武将组8·刘焉【立牧】（sp8-liuyan 票 01）：A 族 + 零步流水线（选牌 / 使用 / 回复
    # 手写在提交点）+ 两个常驻修饰器（② 的距离 / 次数豁免）。
    _LIMU,
    # SP庞统【过论】（sp5-pangtong-liuqi 票 01）：两步（选座 → 盲挑手牌）+ 手写主体。
    _GUOLUN,
    _DIMENG,
    # 界沮授移动版【渐营】（yijiang-2014-round2 票 01 / W3）：① 钩子 + ② 转化共用**一个**
    # 技能 id（`hooks` + A 族流水线同一条声明，见 `_JIE_JIANYING` 的注释）。
    _JIE_JIANYING,
    # 荀彧【驱虎】（火包·移动版）：与体力值大于你的角色拼点 → 赢选承受者 / 没赢挨 1 点。
    ActiveSkill(
        "xunyu",
        "quhu",
        _quhu_offers,
        flow=QUHU_FLOW,
        requirement=(
            "与一名体力值大于你的角色拼点：若你赢，该角色对其攻击范围内你选择的一名角色"
            "（不能是该角色本身，可以是你）造成 1 点伤害；否则其对你造成 1 点伤害"
        ),
        step_requirements={
            "seat": "选择一名体力值大于你、且有手牌的角色拼点",
            "receiver": "选择该角色攻击范围内的一名角色承受 1 点伤害（不能是该角色本身）",
        },
    ),
    # 始计篇-严包·朱儁【佯解】（zhujun 票 01）：与一名有手牌的其他角色拼点 → **没赢**
    # 才可以令另一名其他角色视为对 A 使用一张火【杀】。与【驱虎】一字同形（条件面住
    # effect）；不翻预发动：首步是座位、其后是只在没赢时出现的条件面。
    ActiveSkill(
        "zhujun",
        "yanjie",
        _yanjie_offers,
        flow=YANJIE_FLOW,
        requirement=(
            "出牌阶段限一次，你可以与一名有手牌的其他角色拼点，若你没赢，你可以令另一名"
            "其他角色视为对与你拼点的角色使用一张火【杀】"
        ),
        step_requirements={
            "seat": "选择一名有手牌的其他角色拼点",
            "slash": "令另一名其他角色视为对与你拼点的角色使用一张火【杀】",
            "user": "选择令谁视为对与你拼点的角色使用一张火【杀】",
        },
    ),
    # 太史慈【天义】（火包·移动版）：与一名有手牌的其他角色拼点 → 本阶段三条修饰器（赢）
    # 或不能使用【杀】（没赢）。拼点帧由 03 票解封（`Engine.rank_compare`）。
    ActiveSkill(
        "taishici",
        "tianyi",
        _tianyi_offers,
        flow=TIANYI_FLOW,
        extra_modifiers=TIANYI_MODIFIERS,
        requirement=(
            "与一名有手牌的其他角色拼点：若你赢，你本阶段使用【杀】的次数上限+1、"
            "无距离限制、目标数上限+1；否则你本阶段不能使用【杀】"
        ),
        step_requirements={"seat": "选择一名有手牌的其他角色拼点"},
    ),
    # 韬·刘备【义起】（自制包）：**A 族第一条限定技**。观看弃牌堆顶 x 张（x = 张数整除 10）→
    # 恒 3 项类型选 1（不可放弃）→ 获得该类所有牌 → 失去武将牌上除【义起】外的技能 →
    # 获得标准版【武圣】【咆哮】（用户 2026-10-31 逐条裁定）。不翻预发动：首步是"看弃牌堆"
    # 的亮牌步，清单渲不出牌面。
    ActiveSkill(
        "tao_liubei",
        "yiqi",
        _yiqi_offers,
        flow=YIQI_FLOW,
        skill_type=SkillType.LIMITED,
        requirement=(
            "限定技：观看弃牌堆顶 x 张牌（x = 弃牌堆张数整除 10），选择并获得其中一种类型的"
            "所有牌；然后你失去武将牌上除此技能外的所有技能，并获得【武圣】【咆哮】"
        ),
        step_requirements={
            "type": (
                "观看弃牌堆顶的 x 张牌（只有你能看），选择一种类型：获得其中该类型的"
                "所有牌（必须选一项）"
            ),
        },
    ),
    # SP武将组1·丁奉【奋迅】（sp1-fuwan-dingfeng 票 02）：两步流水线 + 距离最终值覆盖 +
    # 一条回合末簿记段（"本回合"到期）。
    ActiveSkill(
        "dingfeng",
        "fenxun",
        _fenxun_offers,
        flow=FENXUN_FLOW,
        preactivated=True,
        extra_modifiers=(
            Modifier(ModifierPoint.DISTANCE_OVERRIDE, _fenxun_distance),
        ),
        hooks=(
            Hook(
                Timing.TURN_END,
                handler=_fenxun_turn_end,
                condition=_fenxun_turn_end_condition,
                forced=True,
                bookkeeping=True,
            ),
        ),
        requirement=(
            "出牌阶段限一次，你可以弃置一张牌，"
            "令你本回合计算与一名其他角色的距离视为1"
        ),
        step_requirements={
            "card": "弃置一张牌（手牌 / 装备区）",
            "seat": "选择一名其他角色（本回合你计算与其的距离视为 1）",
        },
    ),
    # 自制包·锋·司马懿 ☆【威临】（feng-simayi 票 01）：**手写主体**的限定主动技。
    # 用户 Q11 的六步交互（复选座位 → 逐张选牌 → 选人 → 已分配置灰 → 自动提交 → 逐张交出并
    # 立刻插入二选一）塞不进流水线（本语言没有"逐轮提交 + 弹窗↔牌桌往返"），故走 `activate=`。
    ActiveSkill(
        "feng_simayi",
        "weilin",
        _weilin_offers,
        flow=WEILIN_FLOW,
        skill_type=SkillType.LIMITED,
        requirement=(
            "限定技：选择至多3名其他角色，将牌堆顶等量张牌依次分配给他们；他们以此法获得牌时"
            "须选择：1.展示自己所有牌，然后将相同颜色的所有牌交给你；2.翻面并失去一点体力"
        ),
        # 逐段文案（用户 Q11 的六步）：``seat`` = 第 1 步复选座位；``card`` = 逐张选牌；
        # ``assign`` = 每张牌各问一次"交给谁"（缓存键带序号 ``:<n>``，投影会剥掉它）。
        step_requirements={
            "seat": "选择至多3名其他角色（牌堆顶等量张牌逐张分配给他们）",
            "card": "选择要分配的一张牌（已分配过的牌置灰）",
            "assign": "分配给谁（一人一张：已经拿到牌的角色不再可选）",
        },
    ),
    # 孙权【制衡】：弃任意张（手牌 + 装备区）→ 摸等量（规则 1009）；票 04 的单步流水线。
    ActiveSkill("sunquan", "zhiheng", _zhiheng_offers, flow=ZHIHENG_FLOW, preactivated=True),
    # 界孙权【制衡】（M6 票 17）：同一条单步清单，另加"弃光所有手牌多摸一张"（§十九 L2137–L2139）。
    ActiveSkill(
        "jie_sunquan",
        "zhiheng",
        _zhiheng_offers,
        flow=JIE_ZHIHENG_FLOW,
        preactivated=True,
        requirement="弃置任意张牌（手牌 / 装备区），然后摸等量的牌；若弃置了所有手牌则多摸一张",
    ),
    # 刘备【仁德】：给一名其他角色任意张手牌；本阶段首次给到第 2 张回复 1 点（规则 976）。
    ActiveSkill("liubei", "rende", _rende_offers, flow=RENDE_FLOW, preactivated=True),
    # 界刘备【仁德】（M6 票 16）：每名角色限一次；本阶段第二张换一次"视为使用一张基本牌"
    # （§十九 L2075–L2077）。骨架候选恒一条，给哪几张 / 给谁由下面两步清单问。
    ActiveSkill(
        "jie_liubei",
        "rende",
        _jie_rende_offers,
        flow=JIE_RENDE_FLOW,
        preactivated=True,
        requirement=(
            "出牌阶段每名角色限一次：交给一名其他角色任意张手牌；若你此次给出了本阶段的"
            "第二张「仁德」牌，可以视为使用一张基本牌"
        ),
    ),
    # 周瑜【反间】：令一名其他角色选花色 → 获得并展示你的一张手牌 → 花色不同则受伤（规则 1017）。
    # W4-2：只把**第一段**（选谁）放进预发动；猜花色 / 挑牌仍由目标逐步应答。
    ActiveSkill("zhouyu", "fanjian", _fanjian_offers, flow=FANJIAN_FLOW, preactivated=True),
    # 华佗【青囊】：弃一张手牌 → 一名已受伤角色回复 1 点（规则 1040）；票 02 的流水线消费者。
    ActiveSkill("huatuo", "qingnang", _qingnang_offers, flow=QINGNANG_FLOW, preactivated=True),
    # 始计篇-严包·蒋钦【尚义】（shiji-yan-jiangqin 票 01）：弃 1 张（手牌 / 装备）→ 有手牌的
    # 其他角色 → 目标观看你的手牌（私有）→ 你观看其手牌并拿 1 张。首步选自己的牌 ⇒ 清单
    # 渲得出，翻 preactivated；两段观看在 effect 里手写，不是流水线步骤。
    ActiveSkill(
        "jiangqin",
        "shangyi",
        _shangyi_offers,
        flow=SHANGYI_FLOW,
        preactivated=True,
        requirement=_SHANGYI_REQUIREMENT,
        step_requirements={
            "card": "弃置一张牌",
            "seat": "选择一名有手牌的其他角色",
        },
    ),
    # 界陈群【定品】（界一将成名-2014·移动版；jie-yijiang-2014-mobile 票 01）：弃一张
    # （大类没用过）→ 一名角色判定 → 黑：摸 min(体力值,3) + 禁该目标 / ♥：撤回本次的牌 /
    # ♦：你翻面。首步选**自己**的牌 ⇒ 清单渲得出，翻 `preactivated=True`（shapes.md §4 准入表）。
    ActiveSkill(
        "jie_chenqun_mobile",
        "dingpin",
        _dingpin_offers,
        flow=DINGPIN_FLOW,
        preactivated=True,
    ),
    # 陈群（一将成名-2014 / OL）【定品】（yijiang-2014 票 02）：弃一张**手牌**（大类没用过）→
    # 一名**已受伤**角色判定 → 黑（♠♣）：摸 X（X = 已损失体力值）+ 禁该目标 / 红（♥♦）：你翻面。
    # 与界版**同短 id、牌面四处实质不同** ⇒ 两条文案都写在声明上（A4：声明级覆盖优先，
    # 短 id 表一字不改）。首步选**自己**的手牌 ⇒ 清单渲得出，翻 `preactivated=True`。
    ActiveSkill(
        "chenqun",
        "dingpin",
        _chenqun_dingpin_offers,
        flow=CHENQUN_DINGPIN_FLOW,
        preactivated=True,
        requirement=(
            "出牌阶段，你可以弃置一张手牌，令一名已受伤的角色进行一次判定："
            "黑色，该角色摸X张牌（X为其已损失的体力值），且本回合不能再对其发动此技能；"
            "红色，你翻面"
        ),
        step_requirements={
            "card": "弃置一张手牌（不能是本回合使用或弃置过的类型：基本 / 锦囊 / 装备）",
            "seat": "令一名已受伤的角色进行一次判定",
        },
    ),
    # 界顾雍移动版【慎行】（界一将成名-2014·移动版；jie-yijiang-2014-mobile 票 02）：
    # 出牌阶段限 X 次（X = 你的体力值）——弃两张牌，颜色相同摸 1、否则摸 2。首步选**自己**
    # 的牌 ⇒ 清单渲得出，翻 `preactivated=True`（shapes.md §4 准入表）。
    ActiveSkill(
        "jie_guyong_mobile",
        "shenxing",
        _shenxing_offers,
        flow=SHENXING_FLOW,
        preactivated=True,
    ),
    # 顾雍（一将成名-2014 / OL）【慎行】（yijiang-2014 票 03）：出牌阶段，你可以弃置两张牌，
    # 然后摸一张牌——**没有**次数上限、**恒**摸一张。与界版**同短 id、牌面不同**（A4）⇒
    # 文案与流水线名都各写各的（声明级覆盖优先，短 id 两张表一字不改）。首步选**自己**的牌
    # ⇒ 清单渲得出，翻 `preactivated=True`（shapes.md §4 准入表）。
    ActiveSkill(
        "guyong",
        "shenxing",
        _guyong_shenxing_offers,
        flow=GUYONG_SHENXING_FLOW,
        preactivated=True,
        requirement="出牌阶段，你可以弃置两张牌，然后摸一张牌",
        step_requirements={"card": "弃置两张牌（手牌 / 装备区）"},
    ),
    # 貂蝉【离间】：弃一张牌 + 两名男性角色 → 视为其中一名对另一名使用【决斗】（规则 1049）。
    # W4-2：手写步骤流水线改成声明式（三步各有自己的池：受害者池按使用者）。
    ActiveSkill("diaochan", "lijian", _lijian_offers, flow=LIJIAN_FLOW, preactivated=True),
    # 界貂蝉【离间】（M6 票 07）：**先选目标、再选使用者**（§十九 L2212–L2214；标准版的
    # 牌面不指定次序，故两版各一条流水线），且这条虚拟【决斗】不可响应。
    ActiveSkill(
        "jie_diaochan",
        "lijian",
        _lijian_offers,
        flow=JIE_LIJIAN_FLOW,
        preactivated=True,
        requirement="弃一张牌，依次选择两名男性角色：后者视为对前者使用一张不能被响应的【决斗】",
        step_requirements={
            "card": "弃置1张牌（手牌 / 装备区）",
            # 两次座位询问与标准版**次序相反**：第一次点的目标才是【决斗】打向的人。
            "victim": "选择决斗目标（场上的一名男性角色；先点他，【决斗】打向他）",
            "user": "选择决斗使用者（另一名男性角色；由他对目标使用【决斗】）",
        },
    ),
    # 孙尚香【结姻】：弃两张手牌 + 一名已受伤男性 → 你与其各回复 1 点（规则 1033）。
    ActiveSkill("sunshangxiang", "jieyin", _jieyin_offers, flow=JIEYIN_FLOW, preactivated=True),
    # 界孙尚香【结姻】（M6 票 17）：一名男性；弃一张手牌 或 把一张装备牌置入其装备区；
    # 较高的摸一张、较低的回复 1 点（§十九 L2189–L2192）。二选一随局面变化 ⇒ 不翻预发动。
    ActiveSkill(
        "jie_sunshangxiang",
        "jieyin",
        _jie_jieyin_offers,
        flow=JIE_JIEYIN_FLOW,
        requirement=(
            "选择一名男性角色：弃置一张手牌或将一张装备牌置入其装备区；"
            "然后体力值较高的角色摸一张牌，体力值较低的角色回复 1 点体力"
        ),
        # 三步各有各的问法（票 23）：与标准【结姻】（弃 2 张手牌 + 已受伤男性）同短 id，
        # 读短 id 表会拿到标准版那一行（"已受伤"），故必须在这里显式给。
        step_requirements={
            "seat": "选择一名男性角色",
            "option": "选择弃置一张手牌，或将一张装备牌置入其装备区",
            "card": "弃置一张手牌 / 置入一张装备牌（目标同槽必须有空位）",
        },
    ),
    # 黄盖【苦肉】：失去 1 点体力，然后摸两张牌（§九 L1031；无"出牌阶段限一次"）。
    # 裸发动（零步流水线）⇒ **不翻预发动**：没有步骤可渲染，候选直接进 ``legal_actions``。
    ActiveSkill("huanggai", "kurou", _kurou_offers, flow=KUROU_FLOW),
    # 界黄盖【苦肉】（M6 票 17）：出牌阶段限一次，弃一张牌、失去 1 点体力（不摸牌）——
    # 摸牌整段搬去【诈降】（§十九 L2162–L2163）。一步成本 ⇒ 不翻预发动。
    ActiveSkill(
        "jie_huanggai",
        "kurou",
        _jie_kurou_offers,
        flow=JIE_KUROU_FLOW,
        requirement="出牌阶段限一次：弃置一张牌，失去 1 点体力",
    ),
    # 界大乔【国色】（M6 票 17）：二选一 + 选择结束后摸一张（§十九 L2175–L2178）。
    ActiveSkill(
        "jie_daqiao",
        "guose",
        _jie_guose_offers,
        flow=JIE_GUOSE_FLOW,
        # 三步都在清单里（选择一项 / 一张方块牌 / 目标）：翻预发动，与【奇袭】同一个入口
        # ——点技能按钮进预发动、一次填完再确认（sp8-liuyan 票 04 的统一）。
        preactivated=True,
        requirement=(
            "出牌阶段限一次，选择一项：1. 将一张方块牌当【乐不思蜀】使用；"
            "2. 弃置一张方块牌并弃置场上的一张【乐不思蜀】。选择结束后你摸一张牌"
        ),
        # 三步各有各的问法（清单的 ``Step.wording`` ⇒ 提示行那一句）：第 3 步的座位池按
        # **前面选的选项**分叉，问法因此写两支的并集（选项 1 = 转化【乐不思蜀】的合法
        # 目标；选项 2 = 判定区有【乐不思蜀】的角色），不按选项改写——``Step.wording``
        # 是静态文案位，动态项由牌桌上的绿色方框本身表达。
        step_requirements={
            "option": "选择一项：将一张方块牌当【乐不思蜀】使用 / 弃置一张方块牌并弃置场上一张【乐不思蜀】",
            "card": "选择一张方块牌（手牌 / 装备区）",
            "seat": "选择角色：贴【乐不思蜀】的目标，或判定区有【乐不思蜀】的角色",
        },
    ),
    # 界关羽【义绝】（M6 票 04）：弃一张牌 → 一名其他角色展示一张手牌 → 红 / 黑分叉。
    # 与【苦肉】同姿态不翻预发动：三步由发动后的询问逐步收集，骨架候选直接进 ``legal_actions``。
    ActiveSkill(
        "jie_guanyu",
        "yijue",
        _yijue_offers,
        flow=YIJUE_FLOW,
        extra_modifiers=(
            Modifier(ModifierPoint.DAMAGE_BASE_AMOUNT, _yijue_heart_slash_bonus),
        ),
        # skill-display 票 08：座位常驻标签「义绝」——**黑色分支生效期间画在目标身上**
        # （`BadgeScope.ANY_SEAT`；构造器是 `sgs_web.projection._yijue_badge`）。判据 = 票 00
        # 的禁令来源里有这条 id（Q8/Q12a：与【雄乱】同姿态只绑**禁令**，不绑失效 / 加伤两条
        # 记录；红色分支没有本回合持续状态 ⇒ 不画）。结算三样与修饰器一字不动。
        badge=BadgeKind.WINDOW,
    ),
    # 界徐庶 ☆【荐言】（M6 票 06）：觉醒后才有实例，故候选只在觉醒后的出牌阶段出现。
    ActiveSkill("jie_xushu", "jianyan", _jianyan_offers, flow=JIANYAN_FLOW),
    # 界吕蒙 ☆【攻心】（M6 票 06）：同上。
    ActiveSkill("jie_lvmeng", "gongxin", _gongxin_offers, flow=GONGXIN_FLOW),
    # 神吕蒙移动版【攻心】（用户裁定 2026-10-31）：牌面与界吕蒙 ☆【攻心】**逐字相同**
    # ⇒ 同一条声明 / 同一条流水线（不复制回调）。两版共用"无红桃也观看"的修正。
    ActiveSkill("shen_lvmeng_mobile", "gongxin", _gongxin_offers, flow=GONGXIN_FLOW),
    # 界周瑜【反间】（M6 票 08）：两步由发动者选（手牌 → 目标），二选一由**目标**应答。
    # 与【义绝】同姿态不翻预发动（多步由发动后的询问逐步收集；第二段换应答者）。
    ActiveSkill(
        "jie_zhouyu",
        "fanjian",
        _jie_fanjian_offers,
        flow=JIE_FANJIAN_FLOW,
        requirement="展示一张手牌交给一名其他角色，然后令其选择：展示所有手牌弃置同花色牌 / 失去 1 点体力",
    ),
    # 界华佗【除疠】（M6 票 18）：任意名势力互异的其他角色 → 各弃一张；黑桃者各摸一张
    # （§十九 L2200–L2201）。座位步是"任意名"（势力互异收住上界），逐名选牌住在提交点。
    ActiveSkill(
        "jie_huatuo",
        "chuli",
        _chuli_offers,
        flow=CHULI_FLOW,
        requirement=(
            "出牌阶段限一次：选择任意名势力各不相同的其他角色，"
            "弃置你和这些角色的各一张牌；因此被弃置黑桃牌的角色各摸一张牌"
        ),
    ),
    # 界华雄【势斩】（M6 票 18）：出牌阶段**限两次**，令一名其他角色视为对你使用
    # 一张【决斗】（§十九 L2220–L2221）。次数由提交点自己数（``_USED_SECOND``）。
    ActiveSkill(
        "jie_huaxiong",
        "shizhan",
        _shizhan_offers,
        flow=SHIZHAN_FLOW,
        requirement="出牌阶段限两次：令一名其他角色视为对你使用一张【决斗】",
    ),
    # 移动版于吉【蛊惑】（用户 2026-11-01 裁定）：**两个入口**——出牌阶段主动使用（A 族）
    # **与**"需要牌时"的提供者（六扇窗口，见 `GUOHUO_PROVIDER_WINDOWS` 与登记表
    # `catalog.CARD_REQUEST_WINDOWS`）。**无次数限制** ⇒
    # `once_per_phase=False`（不落阶段位）。**翻预发动**（用户 2026-11-02 的 Q3A 裁定）：
    # 出牌阶段是"点蛊惑 → 选 1 张手牌 → 牌名弹窗 → 一次提交"两步（`GUOHUO_FLOW`）；
    # 逐座位质疑仍是段机里的手写循环（清单表达不了循环）。
    ActiveSkill(
        "yuji_mobile",
        "guohuo",
        _guohuo_offers,
        flow=GUOHUO_FLOW,
        preactivated=True,
        requirement=(
            "扣置一张手牌，将此牌当任意一张基本牌或普通锦囊牌使用；"
            "其他角色可依次质疑：真则质疑者各失去 1 点体力，假则各摸一张牌，"
            "然后若此牌为真且为♥️则照常结算，否则此牌作废"
        ),
        # 提供者入口的候选（第二条 `CANDIDATES` 回调，与出牌阶段那条并存：两条读不同
        # 的 `ctx.scope`，互不打扰）。provider 回调由 `catalog.py` 末尾登记进 `PROVIDERS`。
        # 作为提供者的档 = **第 2 档**（票 04 §3 / Q16 / Q17）：载体是武将牌、产物却是
        # 转化牌（"扣置一张手牌当它"）⇒ 与真牌同档。写覆盖位，不在派发里认技能名。
        need_card_tier=2,
        # need-card-supply 票 04（用户 Q1：蛊惑 = **特殊的转化牌** / "预转化"）：供给**可判**——
        # 产物是"扣置的那张手牌转化出来的牌"，牌面继承来源牌（§16.3），故逐张手牌报一条
        # `Supply`（`effects/supply.py::_preconversion_supplies` 展开，本声明只说"我是预转化"）。
        # 声明里**不写产物牌名**：能声明什么由牌堆 + 窗口要的牌名现算
        # （`_guohuo_response_names` 是唯一判据），写死一个牌名就是第二份判据。
        supply=Supply(kind="preconversion"),
        extra_modifiers=(
            Modifier(ModifierPoint.CANDIDATES, _guohuo_provider_offers),
        ),
        step_requirements={
            # 键的取法同【离间】/【青囊】：``SELECT_CARDS`` 恒读 ``"card"``，
            # ``SELECT_OPTION`` 读询问 ``skill_id`` 冒号后那段（本技能自造
            # ``…:name`` / ``…:target`` / ``…:designation`` 三个后缀，见 `_guohuo_ask_seat`）。
            # 文案逐字取票面 §1.5 的询问剧本；`card` 那一问两个入口共用，故写共通的说法。
            # 牌名这一格 2026-11-02 起是"**列全**、用不了的置灰"（用户 Q1A）：旧文案
            # "（此刻可使用的才列出来）"描述的是那次改动的**反**面。
            "card": "扣置一张手牌",
            "name": "声明一种牌名：基本牌或普通锦囊牌（此刻没有合法目标的名字置灰、不可选）",
            "target": "（按声明的牌名）选择目标",
            "designation": "选择持刀者的【杀】打向谁（【借刀杀人】的附带指定）",
        },
    ),
    # 张角移动版【黄天】（feng-zhangjiao 票 01）：**主公技 · 跨座位注入**——候选进
    # **别座位**的出牌阶段（只有群势力、只有本阶段还没交过、手里真有【闪】/【闪电】），
    # 发动者是那个座位，交给张角。不翻预发动（一步选牌，直提态 + 逐步问就够）。
    ActiveSkill(
        "zhangjiao_mobile",
        "huangtian",
        _huangtian_offers,
        flow=HUANGTIAN_FLOW,
        skill_type=SkillType.LORD,
        requirement="主公技，其他群势力角色的出牌阶段限一次，该角色可以交给你一张【闪】或【闪电】",
        step_requirements={"card": "选择一张【闪】或【闪电】交给张角"},
    ),
    # 界张角移动版【黄天】（jie-feng-batch2 票 02）：牌面与移动版逐字相同 ⇒ 共用 flow /
    # 候选回调（先例界【天妒】），只有声明与技能 id 各一份。
    ActiveSkill(
        "jie_zhangjiao_mobile",
        "huangtian",
        _huangtian_offers,
        flow=HUANGTIAN_FLOW,
        skill_type=SkillType.LORD,
        requirement="主公技，其他群势力角色的出牌阶段限一次，该角色可以交给你一张【闪】或【闪电】",
        step_requirements={"card": "选择一张【闪】或【闪电】交给张角"},
    ),
    # 孙策【制霸】（shanbao-sunce 票 01）：主公技 · 跨座位注入 + 拼点 + 弃牌前获牌。
    # 不翻预发动（`steps=()`：发动 = 点技能按钮 + 直提态，之后两问都是手写询问）。
    # 一条声明同时带 A 族流水线与一条钩子（`ActiveSkill.hooks` 的既有形态；先例界【渐营】）。
    ActiveSkill(
        "sunce",
        "zhiba",
        _zhiba_offers,
        flow=ZHIBA_FLOW,
        skill_type=SkillType.LORD,
        hooks=(
            Hook(
                Timing.RANK_COMPARE_RESULT_AFTER,
                handler=_zhiba_gain,
                condition=_zhiba_gain_condition,
                # **不问"是否发动"**：条件成立 = 该问的就是「是否获得那两张牌」（"可以"住在
                # handler 里那一问上）。少了这一位，派发环会先问一遍"是否发动【制霸】"，
                # 答「放弃」时那两张牌就白留在弃牌堆了（`shapes.md` §2 的"逐条钩子的不问"）。
                forced=True,
            ),
        ),
        requirement=ZHIBA_REQUIREMENT,
        step_requirements={
            "refuse": "若你已觉醒，你可以拒绝此拼点",
            "gain": "若其没赢，你可以获得拼点的两张牌",
        },
    ),
    # 界孙策【制霸】（shanbao-sunce 票 02）：牌面与标版逐字相同 ⇒ 共用 flow / 候选回调 /
    # 获牌钩子（先例 = 界【黄天】），只有声明与技能 id 各一份。
    ActiveSkill(
        "jie_sunce",
        "zhiba",
        _zhiba_offers,
        flow=ZHIBA_FLOW,
        skill_type=SkillType.LORD,
        hooks=(
            Hook(
                Timing.RANK_COMPARE_RESULT_AFTER,
                handler=_zhiba_gain,
                condition=_zhiba_gain_condition,
                forced=True,
            ),
        ),
        requirement=ZHIBA_REQUIREMENT,
        step_requirements={
            "refuse": "若你已觉醒，你可以拒绝此拼点",
            "gain": "若其没赢，你可以获得拼点的两张牌",
        },
    ),
    # 典韦移动版【强袭】（huo-dianwei-mobile 票 01）：出牌阶段限一次，失去 1 点体力或
    # 弃置一张武器牌（二选一）→ 对**代价付掉之后**仍在攻击范围内的一名其他角色造成
    # 1 点伤害。不翻预发动（首步是选项步 ⇒ 直提态 + 逐步问，与【神速】同一档）。
    ActiveSkill(
        "dianwei_mobile",
        "qiangxi",
        _qiangxi_offers,
        flow=QIANGXI_FLOW,
        requirement=(
            "出牌阶段限一次，你可以失去1点体力或者弃置一张武器牌，"
            "然后对你攻击范围内的一名其他角色造成1点伤害"
        ),
        step_requirements={
            # SELECT_OPTION 读询问 skill_id 冒号后那段（``qiangxi:option`` ⇒ ``option``）、
            # SELECT_CARDS 恒读 ``card``、手写选目标读 ``…:target`` 的 ``target``。
            "option": "选择一项：失去1点体力 / 弃置一张武器牌",
            "card": "弃置一张武器牌（手牌或装备区）",
            "target": "选择你攻击范围内的一名其他角色",
        },
    ),
    # 界典韦移动版【强袭】（jie-huo-dianwei 票 01 / 02）：与上一份**同一个段机**（组合复用），
    # 唯一结算差异 = 次数「出牌阶段限一次」→「出牌阶段对每名角色限一次」（逐目标位段
    # `_GIVEN_TO_MASK`）。不翻预发动（首步是选项步 ⇒ 直提态 + 逐步问，与【神速】同一档）。
    ActiveSkill(
        "jie_dianwei_mobile",
        "qiangxi",
        _jie_qiangxi_offers,
        flow=JIE_QIANGXI_FLOW,
        requirement=(
            "出牌阶段对每名角色限一次，你可以失去1点体力或弃置一张武器牌，"
            "然后对攻击范围内的一名其他角色造成1点伤害"
        ),
        step_requirements={
            # 三行照抄标版（`02` 票 §2 第 5 条）：逐步文案不随版本改，牌面差异在 requirement 行。
            "option": "选择一项：失去1点体力 / 弃置一张武器牌",
            "card": "弃置一张武器牌（手牌或装备区）",
            "target": "选择你攻击范围内的一名其他角色",
        },
    ),
    # 神周瑜移动版【业炎】（huo-shenzhouyu-mobile 票 01）：A 族限定技 + 计数式分配弹窗。
    _YEYAN,
    # 林包·移动版·贾诩【乱武】（lin-batch2 票 03）：A 族限定技 + 手写逐座位二选一循环
    # （选项 1 = 既有 RESPOND/USE 窗口，选项 2 = 无来源的 LIFE_DECREASE）。不翻预发动
    # （首步是"逐座位问别人"，清单渲不出，与【业炎】同档）。
    _LUANWU,
    # 张绣【雄乱】（lei-batch 票 02）：A 族限定技 + 预发动（选人后确认才发动）；
    # 代价 = 废除自己的判定区与装备区（隐藏发动 cost：至少 1 个区域还能被废除）。
    _XIONGLUAN,
    # 界魏延移动版【奇谋】（jie-feng-batch 票 02）：A 族限定技 + 单步选 X（中文选项）；
    # 失去 X 点体力 → 本回合距离 -X / 本阶段【杀】上限 +X。不翻预发动。
    _QIMOU,
    # 神甘宁【魄袭】（lei-shenganning 票 01）：A 族主动技 + 手写主体（观看 + 四色选牌 →
    # 两次搬牌 → 按"你的张数"分档）。不翻预发动（首步读别人的手牌，清单渲不出）。
    _POXI,
    # 锋·于禁【节钺】（feng-yujin 票 01）：两步流水线（选角色 → 目标交出）+
    # 手写二选一（标记并交给 / 弃置并伤害）。
    _JIEYUE,
    # 陆抗移动版【决堰】（lukang-mobile 票 01）：单步选装备栏（1～3 项、可动态）→
    # 一个事件废除该栏的槽 + 三条"本阶段 / 本回合"效果。不翻预发动（与【奇谋】同档）。
    _DUANYAN,
    # 陆抗移动版 ☆【怀柔】（lukang-mobile 票 01）：单步选自己的 1 张装备牌（手牌 / 装备区）
    # → 重铸。翻预发动（首步选自己的牌 ⇒ 清单渲得出，装备槽天然可点）。
    _HUAJROU,
    # 始计篇-严包·神姜维【星魂】（shiji-yan-shenjiangwei 票 01）：观看 + 两行交换 → 选目标 →
    # **目标**逐张选 5 张 → 展示 → 按位置序逐张用其中的【杀】（按 id 定位、不判距离、
    # 不计次数）。不翻预发动（`steps=()` 清单为空 ⇒ 翻了等于把技能按钮关掉）。
    _XINGHUN,
    # 谋攻篇-知包·谋刘备【仁德】（mou-gong-zhi-mouliubei 票 01）：**A 族第一条蓄力技**
    # （0/8）。两档预发动（给牌 / 视为使用基本牌）+ ①阶段起点强制钩子 + ③七扇窗口的提供者。
    ActiveSkill(
        "mou_liubei",
        "rende",
        _rende_mou_offers,
        flow=RENDE_MOU_FLOW,
        charge=_RENDE_MOU_CHARGE,
        hooks=(
            Hook(
                Timing.PHASE_PLAY_START,
                condition=_rende_mou_start_condition,
                handler=_rende_mou_gain_two,
                forced=True,
            ),
        ),
        extra_modifiers=(
            Modifier(ModifierPoint.CANDIDATES, RENDE_MOU_PROVIDER_WINDOWS.offers),
        ),
        requirement=(
            "出牌阶段开始时，你获得2点“蓄力”点；出牌阶段，你可以将任意张牌交给一名此阶段"
            "未以此法获得过牌的其他角色，然后你获得等量的“蓄力”点；每回合限一次，你可以"
            "消耗2点“蓄力”点，视为使用或打出一张基本牌。"
        ),
        step_requirements={
            "mode": "选择一项：交出牌并获得蓄力点 / 视为使用一张基本牌",
            "card": "选择要交出的牌（手牌或装备区的牌）",
            "seat": "选择一名此阶段未以此法获得过牌的其他角色",
        },
        preactivated=True,
    ),
    # 兵势篇-奇包·势邓艾【屯田】（bingshi-qi-dengai 票 01）：蓄力技（0/0），零步流水线 +
    # 两条帧外强制钩子 + 手写 X / 座位 / 红桃牌；② 的消耗可能压 CHARGE_SPENT 子帧触发【凿险】。
    _TUNTIAN,
)
"""A 族技能（票 04 §逐技能落位表 + M6 票 03 的【苦肉】+ M6 票 04 的【义绝】+
票 06 的两条 ☆ 技能【荐言】/【攻心】+ M6 票 17 的界·吴四条 + M6 票 18 的界华佗【除疠】/
界华雄【势斩】）。

【苦肉】是唯一一条**零步**的 A 族技能：没有步骤可渲染 ⇒ 不翻预发动，骨架候选直接进
``legal_actions``；【义绝】【除疠】的多步由发动后的询问逐步收集（【除疠】的逐名选牌
更是在提交点里），同样不翻预发动；其余七条都走预发动清单。
"""


_ACTIVATIONS: dict[str, ActivationHandler] = {
    skill.skill_id: _activation_handler(skill) for skill in ACTIVE_SKILLS
}
"""``skill_id`` → 发动回调的**唯一可变层**：初始只有 A 族，加载期再由
:func:`register_activation` 并入技能层别的发动入口（对外只读视图见 :data:`ACTIVATIONS`）。"""


def register_activation(skill_id: str, handler: ActivationHandler) -> None:
    """把一条**非 A 族**的发动回调登记进 :data:`ACTIVATIONS`（加载期一次，调用点 = `catalog.py`）。

    发动回调不是 A 族的专利：出牌阶段的 ``ActivateSkill`` 帧由
    :func:`activate_skill` 按 ``skill_id`` 通用派发，而【激将】的「出牌阶段主动**使用**
    【杀】」侧（yijiang-2014-round2 票 20）是一条**求助型主公技**——它的声明由
    ``lord_request._lord_request_definition`` 造，不在 :data:`ACTIVE_SKILLS` 里，故没有
    别的入口能把那条 ``PickSeats → 求助窗口 → 使用链`` 的流水线挂上去。

    与 :func:`sgs.skills.lord_request.register_provider` 同一条纪律：**只许在加载期登记**
    （`catalog.py` 末尾，两个模块都已 import 时调一次）；运行期登记会让"这一问能派发哪些
    发动回调"取决于时序。重复登记是编程错误——同一 id 有两个回调时没有"后者胜"的语义。
    """
    if skill_id in _ACTIVATIONS:
        raise ValueError(f"发动回调 {skill_id!r} 已登记：同一技能不能有两个发动回调")
    _ACTIVATIONS[skill_id] = handler


ACTIVATIONS: Mapping[str, ActivationHandler] = MappingProxyType(_ACTIVATIONS)
"""``skill_id`` → 发动回调。引擎只按 :func:`activate_skill` 通用派发，不认识任何具体 id。"""

_REQUIREMENTS: dict[str, str] = {
    "zhiheng": "弃置任意张牌（手牌 / 装备区），然后摸等量的牌",
    "rende": "交给一名其他角色任意张手牌",
    "fanjian": "选择一种花色",
    "qingnang": "弃一张手牌，令一名已受伤角色回复 1 点体力",
    "lijian": "弃一张牌，选择两名男性角色",
    "jieyin": "弃两张手牌，选择一名已受伤男性角色",
    "kurou": "失去1点体力，然后摸两张牌",
    "yijue": "弃置一张牌：令一名其他角色展示一张手牌（红则获得并可令其回复；黑则本回合其非锁定技失效、不能使用或打出手牌）",
    "jianyan": "选择一种牌的类别或颜色，亮出牌堆中一张符合要求的牌并令一名男性角色获得",
    "gongxin": "观看一名其他角色的手牌，然后可以展示其中一张红桃牌并选择：弃置此牌 / 将此牌置于牌堆顶",
    "dingpin": (
        "弃置一张牌（不能是本回合使用或弃置过的类型），令一名角色进行一次判定："
        "黑色其摸X张牌（X为其体力值且至多为3）且本回合不能再对其发动；"
        "♥ 你本次以此法弃置的牌不计入弃置过的限制；♦ 你翻面"
    ),
    "shenxing": "弃置两张牌：颜色相同摸一张，否则摸两张",
}
"""A 族八条技能的"需要做什么"文案（item 4）；键 = 短 id，与声明同处。"""

_STEP_REQUIREMENTS: dict[str, dict[str, str]] = {
    "lijian": {
        "card": "弃置1张牌（手牌 / 装备区）",
        # W4-fix-3：两问**逐字不同**，且各自写明角色（旧文案两键逐字相同，界面分不出
        # "谁是决斗使用者、谁是目标"）。这份文案随清单的 ``Step.wording`` 下发。
        "user": "选择决斗使用者（场上的一名男性角色）",
        "victim": "选择决斗目标（另一名男性角色，不能是使用者）",
    },
    "zhiheng": {
        # 单步技能（票 04）：唯一的 ``SELECT_CARDS`` 恒读 ``"card"``（与【青囊】同一套键）。
        "card": "弃置任意张牌（手牌 / 装备区）",
    },
    "qingnang": {
        # 键的取法同【离间】：``SELECT_CARDS`` 恒读 ``"card"``（技能帧的那一步选牌），
        # ``SELECT_OPTION`` 读询问 ``skill_id`` 冒号后那段 —— 执行器发的是
        # ``qingnang:seat``（见 :func:`_flow_option_id`），故这里写 ``seat``。
        "card": "弃置1张手牌",
        "seat": "选择一名已受伤角色回复1点体力",
    },
    "jieyin": {
        # 与【青囊】同一套键；差别只在成本是**恰好 2 张**、目标池是"已受伤男性（不含自己）"。
        "card": "弃置2张手牌",
        "seat": "选择一名已受伤男性角色回复1点体力",
    },
    "rende": {
        # 票 05：给牌是成本（不是弃置）——文案要读得出"交给别人"这层意思。
        "card": "选择任意张要交给其他角色的手牌",
        "seat": "选择交给哪名其他角色",
    },
    "yijue": {
        # SELECT_CARDS 的逐步文案键恒读 ``"card"``（见 ``SkillDef.step_requirements``），
        # 而本技能有**两次**选牌（代价 + 目标的展示），故这一句要同时说清两件事。
        "card": "弃置一张牌；随后由被指定者展示一张手牌",
        "seat": "选择一名有手牌的其他角色",
    },
    "fanjian": {
        # 票 06：步 2/3 的**应答者是目标**（不是发动者）——文案必须写出归属，
        # 否则发动者看不懂"为什么屏幕跑到别人那儿去了"（票面明写的要求）。
        "seat": "选择一名其他角色",
        "suit": "由目标选择一种花色",
        "card": "由目标从你的手牌中选择一张",
    },
    "jianyan": {
        "type": "选择一种牌的类别或颜色（基本牌 / 锦囊牌 / 装备牌 / 红色 / 黑色）",
        "seat": "选择一名男性角色获得这张牌",
    },
    "gongxin": {
        "seat": "选择一名手牌非空的其他角色",
        # SELECT_CARDS 的逐步文案键恒读 "card"（与【青囊】同一套键）。
        "card": "观看其手牌：选择一张红桃牌展示（可放弃）",
        "option": "选择：弃置此牌 / 将此牌置于牌堆顶",
    },
    "dingpin": {
        # SELECT_CARDS 恒读 "card"；SELECT_OPTION 读询问 ``dingpin:seat`` 冒号后那段。
        "card": "弃置一张牌（不能是本回合使用或弃置过的类型：基本 / 锦囊 / 装备）",
        "seat": "选择一名角色进行一次判定",
    },
    "shenxing": {
        "card": "弃置两张牌（手牌 / 装备区）",
    },
    # M6 票 17：界·吴四条。键的取法与上同（SELECT_OPTION 读询问 id 冒号后那段；
    # SELECT_CARDS 恒读 "card"）。
    "jie_zhiheng": {
        "card": "弃置任意张牌（手牌 / 装备区）；弃光所有手牌则多摸一张",
    },
    "jie_kurou": {
        "card": "弃置一张牌（手牌 / 装备区）",
    },
    "jie_guose": {
        "option": "选择一项：方块牌当【乐不思蜀】使用 / 弃方块牌并弃场上一张【乐不思蜀】",
        "card": "选择一张方块牌（手牌 / 装备区）",
        "seat": "选择【乐不思蜀】的目标",
    },
}
"""**多步技能**逐步的问法（票 01 起）；键 = 步骤名（判据见 :attr:`SkillDef.step_requirements`）。

【离间】三步各有各的问法；【青囊】（票 02）、【结姻】（票 03）、【制衡】（票 04）、
【仁德】（票 05）各一至两步。不在此表的技能 ⇒
仍读一句话的 :data:`_REQUIREMENTS`。"""


def active_skill_definitions() -> tuple[SkillDef, ...]:
    """A 族八条技能的 :class:`~sgs.skills.catalog.SkillDef`（每条技能一个）。

    非锁定（技能面都写了"你可以"）：候选由 ``CANDIDATES`` 挂点产出；``carrier = HERO``
    ⇒ 优先级档由载体派生；``skill_type`` 取声明上的同名字段（缺省 ``NORMAL``；【义起】是
    A 族第一条 ``LIMITED``）——候选一律经 :func:`_limited_offers` 过一道"整局已用"闸。
    """
    return tuple(
        SkillDef(
            skill_id=skill.skill_id,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=skill.skill_type,
            modifiers=(
                Modifier(ModifierPoint.CANDIDATES, _limited_offers(skill, skill.offers)),
                *skill.extra_modifiers,
            ),
            # W6 票 06 的加法：主动技同时带的钩子原样透传（缺省空 ⇒ 既有声明零改动）。
            hooks=skill.hooks,
            # 票 04 的加法：作为"需要牌"提供者时的档覆盖位（缺省 None ⇒ 按载体派生）。
            need_card_tier=skill.need_card_tier,
            # need-card-supply 票 01 的加法：作为"需要牌"提供者时能提供什么（缺省 None）。
            supply=skill.supply,
            requirement=skill.requirement or _REQUIREMENTS[skill.short_id],
            # 声明级覆盖优先（标准 / 界同短 id 但步骤次序 / 角色不同，M6 票 14）。
            step_requirements=(
                skill.step_requirements or _STEP_REQUIREMENTS.get(skill.short_id)
            ),
            preactivated=skill.preactivated,
            # skill-display 票 04 的加法：座位常驻状态标签（缺省 None ⇒ 既有声明零改动）。
            badge=skill.badge,
            # bingshi-jie 票 01 的加法：每轮限次（缺省 False ⇒ 既有 8 条 A 族声明零改动）。
            # `round_limit_present()` 读这一位决定记录流要不要落 `turn_change`。
            per_round_limit=skill.per_round_limit,
            # 同票：手牌数固定为 N（缺省 None ⇒ 既有声明零改动）。
            fixed_hand_count=skill.fixed_hand_count,
            # mou-gong-zhi-mouliubei 票 01：蓄力技（X/Y）原样透传（缺省 None ⇒ 既有 A 族零改动）。
            charge=skill.charge,
            # shiji-yan-shenjiangwei 票 02 的加法：A 族的排列规格原样透传（缺省 None ⇒
            # 既有 A 族声明那一格恒 None，`_arrange_spec` 对它们的行为逐字节不变）。
            deck_arrange=skill.deck_arrange,
        )
        for skill in ACTIVE_SKILLS
    )


def activate_skill(host: Any, frame: Any) -> Any:
    """SKILL 帧的唯一步骤：按 ``frame.data["skill_id"]`` 查表派发发动主体。

    未登记 ⇒ fail-closed（加载期"启用武将的技能引用必须闭合"已在票 01 挡住漏配；
    运行期再撞到即编程错误，不静默跳过）。
    """
    handler = ACTIVATIONS.get(frame.data["skill_id"])
    if handler is None:
        raise NotImplementedError(f"技能 {frame.data['skill_id']!r} 没有登记发动回调")
    return handler(host, frame)

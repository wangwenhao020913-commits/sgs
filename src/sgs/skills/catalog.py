"""技能**定义目录**、载体解析与派发（票 07 §1–§3；施工票 29 落静态面、票 30 落触发面）。

一张装备 = 一个 :class:`SkillDef`（稳定 id = ``equip.<牌名 id>``），内部可带多条
:class:`Hook`（键 = 时机枚举本身）、多条 :class:`Seam`（帧内接缝）与多条
:class:`Modifier`（六个挂点）。M3 票 01 起，**武将牌**成为与装备区并列的载体
（``CarrierKind.HERO``、``SkillSourceKind.HERO_CARD``、``SkillDef.skill_type`` 的身份门控；
M3 起该门控**只作用于此来源**——wuming 票 06 收窄到"武将牌载体"，获得的主公技不受身份限制），
故同一套定义 / 派发路径服务两类载体。定义目录 :data:`CATALOG` 是**模块级不可变**的；
"谁持有哪一份"由 :func:`resolve_instances` 在派发时按**载体**
（装备区 ∪ 虚拟授予 ∪ 武将牌）解析，不做 per-player 实例注册。

**四层落位**（票 12 §4 / 票 30）：

- **钩子**（键 = ``Timing``）：【雌雄双股剑】（``USE_AFTER_DESIGNATE_TARGET``）、
  【麒麟弓】/【寒冰剑】（``DAMAGE_DEAL``）；
- **帧内接缝**（``Timing`` 里没有"需要【闪】""杀被抵消时"两节点，而派发键就是 ``Timing``）：
  【八卦阵】（``CANDIDATES`` 进"需要【闪】"窗口 + 选中才惰性压判定帧）、
  【青龙偃月刀】/【贯石斧】（``SeamKind.SLASH_CANCELED``）；
- **修饰器**（六个挂点）：诸葛连弩 / 仁王盾 / 青釭剑 / 坐骑 / 方天画戟 / 丈八蛇矛 / 八卦阵；
- **``OPS``**（多步主体）：判定后果等。

**静态 vs 触发 = 修饰器 vs 钩子**（票 07 §3，官方 `A/rule_forced.txt:5`：锁定技只是
强制性标签，不是时机 / 优先级）。``locked`` 进 :class:`SkillDef`，判据逐字取官方
"牌面有没有『可以』"；锁定 ⇒ 派发时**不问**、直接跑；非锁定 ⇒ 先发"是否发动"询问，
**锁定与"同时机优先级"无关**（不进链序）。"可以 / 必须"是**效果属性**，与 ``locked``
正交，落点是候选里有没有 ``Pass``。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from types import MappingProxyType
from typing import Any, Final, TypeAlias

from sgs.data import (
    ChargeDecl,
    Color,
    Identity,
    PveSeat,
    SkillType,
    card_tag_spec,
    color_of_suit,
    hero_card_skill_ids,
    hero_skill_id,
)
from sgs.effects import (
    CandidateScope,
    CarrierKind,
    DamageNature,
    Modifier,
    ModifierContext,
    ModifierPoint,
    PriorityClass,
    Supply,
    activation_allowed,
    activation_tier_of,
    behavior_for,
    check_targets,
    hand_like_sources,
    is_slash,
    locate,
    priority_class_of,
)
from sgs.resolution import Control, Frame, Tag, add_tag
from sgs.state import (
    ActivateSkill,
    CardRef,
    CardTag,
    Cause,
    ChainedChangeDelta,
    FlippedChangeDelta,
    FrameKind,
    GameState,
    MoveReason,
    Player,
    RespondMode,
    RejudgeChooser,
    RejudgeSource,
    SelectionSpec,
    SkillSuppressionPredicate,
    SlotKind,
    WindowCause,
    Zone,
    ZoneRef,
    seats_from,
)
from sgs.timing import Timing

from .flow import (
    MATCH_SUBJECT_KEY,
    DeckTopArrange,
    FlowAnswers,
    PickCards,
    PickProvide,
    SkillFlow,
    card_pool_size,
    provide_face,
    run_flow,
    zero_step_effect,
)
from .visibility import (
    CARD_RESOLUTION_VISIBILITY,
    STEP_VISIBILITY,
    StepVisibility,
)
from .ink_announce import forced_ink
from .virtual import (
    card_ids,
    grouped_candidates,
    pure_virtual_card,
    single_conversion,
    source_available,
    transformed_card,
)

__all__ = [
    "ACTIVATION_PLANS",
    "CARD_REQUEST_SCOPES",
    "CARD_REQUEST_WINDOWS",
    "CARD_RESOLUTION_VISIBILITY",
    "CATALOG",
    "CHARGE_SPENT_KEY",
    "ChargeSpent",
    "DAMAGE_POINT_KEY",
    "DAMAGE_RECORDED_KEY",
    "DAMAGE_DEAL_POINT_KEY",
    "DAMAGE_DEAL_RECORDED_KEY",
    "PASS_STATE_KEY",
    "REQUEST_PLUMBING",
    "REQUEST_WINDOW",
    "STATE_CHANGE_KEY",
    "ActivationCandidate",
    "ActivationPlan",
    "CardRequestSite",
    "CardRequestWindow",
    "DerivedSkill",
    "Hook",
    "HookCondition",
    "HeroSkillDecl",
    "MATCH_ACTOR_KEY",
    "ASK_SEAT_KEY",
    "MATCH_OWNER_KEY",
    "RECOVERED_AMOUNT_KEY",
    "ProviderWindows",
    "RUNNING_SKILL_KEY",
    "SUSPENDED_SKILL_KEY",
    "RequestAxis",
    "SKILL_JUDGMENT_CARD_KEY",
    "STEP_VISIBILITY",
    "RejudgeChooser",
    "RejudgeOriginal",
    "RejudgeSource",
    "Seam",
    "SeamKind",
    "SkillDef",
    "SkillInstance",
    "SkillSource",
    "SkillSourceKind",
    "StateChange",
    "StepVisibility",
    "activation_plan",
    "awakening_skill_awakened",
    "damage_point_index",
    "dispatch_seam",
    "dispatch_timing",
    "hero_card_zone_key",
    "instance_key",
    "is_card_request",
    "is_equipped",
    "limited_skill_used",
    "lord_skill_allowed",
    "lord_skill_ids",
    "mark_limited_skill_used",
    "mark_skill_used_this_turn",
    "placement_skill_ids",
    "prune_card_tags",
    "prune_skill_state",
    "rejudge_skill_ids",
    "required_card",
    "reset_turn_skill_state",
    "reset_phase_skill_state",
    "resolve_instances",
    "same_kingdom",
    "seat_awakened",
    "skill_level",
    "skill_used_this_turn",
    "state_change",
    "step_visibility_of",
    "terminate_activation_pass",
    "timing_hooks_present",
]


HookHandler: TypeAlias = Callable[[Any, Frame], Control]
"""钩子回调：``(host, frame) -> Control``，与步骤函数同形（票 07 §1）。

钩子属于哪个实例由派发器临时写进 ``frame.data["skill_owner"]``；这是为了让 M3 兼容面
里冻结的 ``(host, frame)`` 签名保持不变（票 07 §6）。
"""

SeamHandler: TypeAlias = Callable[[Any, Frame], Control]
"""帧内接缝回调：与钩子同形，但键是 :class:`SeamKind` 而不是 ``Timing``。"""

FixedHandCount: TypeAlias = Callable[[Any, int], "int | None"]
"""``SkillDef.fixed_hand_count`` 的回调：``(state, seat) -> 固定到几 / None``（查询期现算）。"""

class SeamKind(str, Enum):
    """**帧内接缝**的键（票 12 §Q12 / 票 30）。

    ``Timing`` 里没有"需要【闪】""杀被抵消时"两个节点（83 节点表已冻结、一个不增），
    而派发键就是 ``Timing``，故这两类效果改由**非时机的帧内接缝**承载。
    """

    SLASH_CANCELED = "SLASH_CANCELED"
    DAMAGE_PREVENTED = "DAMAGE_PREVENTED"
    """**这一次伤害被免疫**（immune-fx 票 01）：派发点 = ``steps.damage_prevented_seam``，
    即 ``DAMAGE`` 帧的**数值定稿之后、扣减体力之前**。

    判据与事实同一份（``steps.damage_is_prevented``：``Tag.PREVENTED`` 或定稿后
    ``amount <= 0``），故「造成伤害时」与「受到伤害时」两档载体（寒冰剑 / 制蛮 vs 驭雳 /
    释衅 / 仁心 / 霜怀 / 大雾 / 义绝）共用一个落点。**今天没有载体**：没有任何 ``Seam``
    挂它，故接缝不产生任何记录、既有基准逐字节不变。接缝**不发记录**（与另两条一致），
    想观测它的是 :attr:`~sgs.engine.game.Engine.damage_prevented_events` 那条并列缓冲。
    """

    EQUIPMENT_DISCARD = "EQUIPMENT_DISCARD"
    """**装备区 → 弃牌堆**的移动事件（M6 票 08）：界的【奇才】②在它自己的帧里取消它。

    接缝只为**会进入弃牌堆的装备区移动**派发（结构过滤，见 ``Engine.move_in_frame``）；
    "谁在弃置"由载荷 :attr:`~sgs.skills.move_after.MoveEvent.causer` 给出，技能回调据此
    判"其他角色"。事件帧无效的机制符号住 :mod:`sgs.resolution.events`。"""

    CHARGE_SPENT = "CHARGE_SPENT"
    """**消耗蓄力点**（bingshi-qi-dengai 票 02；首个载体 = 势邓艾【凿险】）。

    派发点 = :meth:`~sgs.engine.game.Engine.spend_charge` 扣点 + 发 delta 之后：先压一个
    :class:`~sgs.state.FrameKind.CHARGE_SPENT` 子帧，由它的单步步骤表在这里派发；载荷是帧私有的
    :class:`ChargeSpent`（``seat`` / ``amount`` / ``before`` / ``after``），不进记录流。

    ````Seam.condition```` 负责「消耗者 = 技能持有者」这类过滤（例如【凿险】只在自己消耗时
    触发）；无监听者时 ``spend_charge`` 不压帧（既有录像逐字节不变）。接缝本身不发时机记录。
    """


class SkillSourceKind(str, Enum):
    """技能实例的**来源**种类（票 07 §6 的带标签联合；M6 票 04 补第四种，M7 票 09 补六七）。

    ``HERO_CARD``（票 01）是**武将牌**：它不是实体牌，故只为它记 ``skill_id``，
    **绝不为它造 ``CardRef``**（与虚拟装备同一姿态）。它是**唯一**受身份门控的来源
    （wuming 票 06：只有武将牌上的主公技会被"非主公"挡掉）。``GRANTED``（M6 票 04）是
    运行时**获得**的技能（`GLOSSARY.md`「技能来源」的第四种）：同样不是牌，
    只记 ``skill_id``，实例由 :func:`resolve_instances` 读 ``Player.granted_skills`` 产出；
    获得来的主公技**不受身份限制**。

    ``MARKER``（lei-shenganning 票 94）是**标记自身效果**：实例由 ``Player.markers`` 里
    ``effect`` 非空的那条标记产出，``skill_id`` 记**放置该标记的那条技能**（= 标记的
    ``source_skill_id``，便于在 ``instance_key`` 里分清"哪条技能放的这枚标记"）。

    ``CARD_TAG``（feng-yujin 票 03）是**牌标签自身效果**：实例由 ``GameState.card_tags`` 里
    ``CardTagSpec.effect`` 非空的那条标签产出，``owner`` = 标签的来源实例持有者、
    ``card_id`` = 挂着这枚标签的实体牌（``instance_key`` 因此逐牌可分）。与 ``MARKER``
    同一姿态**不受技能失效 / 失去影响**——牌面写"直到进入弃牌堆"，效果只随标签消失而消失。

    ``RELIC``（M7 票 09）是**遗物**：实例由 :func:`resolve_instances` 读 ``Player.relics``
    产出（带 ``skill_id``、不造 ``card_id``：遗物不是牌）。遗物住**独立遗物栏**，
    **不算武将牌上的技能** ⇒ 不受技能失效影响（用户裁定；票 02 §6）。

    ``GLOBAL``（M7 票 09）是**副本全局技能**：实例由 ``Player.global_skills`` 产出，
    同样不是牌、同样**不受技能失效影响**。v1 只做属性缩放（缩放数值由剧本层物化进
    ``PveConfig.seats``，票 10 / 票 17），本来源先落"能解析、能登记"。

    ``DERIVED``（sp1-xiahouba 票 02）是**视为拥有 / 附随**的技能：实例由
    ``SkillDef.derived_skills`` 在解析期从"来源技能的存活实例 + 纯谓词"产出，
    ``skill_id`` 记被派生的那条技能（B）。它**不在** ``Player.granted_skills`` 里——"A 在
    不在 / 有没有被失效"由派生层每次现算，故没有生命周期回调。

    bingshi-shi-lusu 票 01 起这一档分**两个形态**（机制同一份，见 :class:`DerivedSkill`）：

    - **同座位**（``targets is None``）：B 产在来源持有者自己身上（夏侯霸 ☆技能）——
      「你**视为拥有**」⇒ 它是**你的**技能，按武将技能处理（非锁定技可被座位级失效单独
      挡住）；
    - **附随技能**（``targets`` 非空）：B 产在**其他角色**身上（好施 / 诫节那一档）——
      它是来源技能 A 的**效果**、不是持有者拥有的技能 ⇒ 持有者自己的座位级「非锁定技
      失效」**够不着**它（用户 2026-12-19 裁定，shan-caiwenji 票 02 §0）。来源侧另带
      ``source_owner`` / ``source_skill_id`` / ``source_suppressed``，且可以有**期限**
      （引擎侧 :attr:`~sgs.state.GameState.attached_skills` 记录，到期点 = 目标座位的
      ``TURN_START``）。

    **不受技能失效影响的来源逐条登记在** :data:`_NEVER_SUPPRESSED_SOURCES`（``MARKER`` /
    ``CARD_TAG`` / ``EQUIPMENT_CARD`` / ``RELIC`` / ``GLOBAL``）——那是这条规则的代码侧
    真源，不是"唯一一种"的例外句。

    ``REALM``（mo-realm 票 02）是**魔境效果**：实例由 :func:`resolve_instances` 读**引擎
    魔境状态**（:attr:`~sgs.state.Player.realm_id`）产出，``skill_id`` 记魔境的效果定义 id
    （魔境 id 与效果 id 是同一条：``hero.mo_guanyu.zhelie`` / ``hero.mo_caozhi.yousijing``）。
    魔境不是武将牌上的技能 ⇒ 与 ``MARKER`` 同一姿态**不受技能失效影响**（Q16 确认：否则
    鸷烈境①的 ``ALL_LOCKED`` 会把鸷烈境自己的②③封掉）。
    """

    EQUIPMENT_CARD = "EQUIPMENT_CARD"
    VIRTUAL_GRANT = "VIRTUAL_GRANT"
    HERO_CARD = "HERO_CARD"
    GRANTED = "GRANTED"
    MARKER = "MARKER"
    CARD_TAG = "CARD_TAG"
    RELIC = "RELIC"
    GLOBAL = "GLOBAL"
    DERIVED = "DERIVED"
    REALM = "REALM"


_NEVER_SUPPRESSED_SOURCES: frozenset[SkillSourceKind] = frozenset(
    {
        SkillSourceKind.EQUIPMENT_CARD,
        SkillSourceKind.MARKER,
        SkillSourceKind.CARD_TAG,
        SkillSourceKind.RELIC,
        SkillSourceKind.GLOBAL,
        SkillSourceKind.REALM,
    }
)
"""**显式登记**「永不受技能失效影响」的来源（M7 票 09；`GLOSSARY.md`「技能失效」）。

一条一行的登记表，而不是散在 :func:`_skill_is_suppressed` 里的 if 分支：新增一种来源时
要么进这张表（并写清理由），要么落到"按武将技能处理 / 未知来源 fail-closed"那两档。

- ``EQUIPMENT_CARD``：装备牌带来的技能不是"武将技能"（用户裁定，M6 票 09）；
- ``MARKER``：标记自身有效果（用户 2026-11-07 裁定）；
- ``CARD_TAG``：牌面写"直到进入弃牌堆"，效果只随标签消失（feng-yujin 票 03）；
- ``RELIC``：遗物住独立遗物栏、不算武将牌上的技能（票 02 §6）；
- ``GLOBAL``：副本全局技能是副本规则，不随角色技能被锁（票 03 §10.3）；
- ``REALM``：魔境是引擎级状态、不是武将牌上的技能（mo-realm 票 02 / Q16：鸷烈境①的
  ``ALL_LOCKED`` 不得封掉鸷烈境自己的②③）。

``VIRTUAL_GRANT`` **不在这里**：它可能授予虚拟装备（免疫）、也可能授予武将技能
（照常失效），判据是**定义**而不是来源，故它留在 :func:`_skill_is_suppressed` 里单独成支。
``DERIVED`` 整档也**不在这里**：它按形态分两档——同座位派生（视为拥有）照常失效；附随
技能（``source_owner`` 非空）只随源头存亡，在 :func:`_skill_is_suppressed` 里单独早退
（用户 2026-12-19 裁定，shan-caiwenji 票 02 §0）。
"""


class SeatModifierKind(str, Enum):
    """座位**常驻**修饰的三档（M7 票 10；票 03 §10.2 的"三个座位常驻修饰钩子"）。

    常驻项与技能 / 遗物的**修正链**是同一条：前两档是链上的项
    （:data:`_SEAT_PERSISTENT_MODIFIERS`），体力上限是**开局写定**的座位事实（不进链，
    也没有 delta）。三档的值都从 :class:`~sgs.data.PveSeat` 的座位字段现算。
    """

    DRAW_COUNT = "draw_count"
    """摸牌阶段的额定张数加成（``ModifierPoint.DRAW_COUNT``）。"""

    DAMAGE_DEAL = "damage_deal"
    """造成伤害的来源侧加成（``ModifierPoint.DAMAGE_DEAL_AMOUNT``；【杀】等牌的伤害同样吃）。"""

    HP_MAX = "hp_max"
    """体力上限加成（开局写定、局内不变；**不**走修正链）。"""


def seat_persistent_bonus(spec: PveSeat | None, kind: SeatModifierKind) -> int:
    """``spec`` 的三档常驻加成之一——**唯一**读 ``PveSeat`` 三档字段的函数（M7 票 10）。

    - **查询期现算**、常驻项**不落 delta**（同 M6 的连续型效果纪律：座位字段是不变事实，
      没有"写入时刻"可言）；
    - ``spec is None``（非 PvE 局 / 没带座位表 / 座位越界）⇒ ``0``：标准局与不带座位表的
      老 PvE 局一分钱不付；
    - 三个消费者 = 摸牌阶段（经链）、伤害数值（经链）、开局体力上限（直接取）。**不许**
      在别处再读这三个字段——``tests/test_pve_seats.py`` 里那条 AST 扫描会红。
    """
    if spec is None:
        return 0
    if kind is SeatModifierKind.DRAW_COUNT:
        return spec.draw_bonus
    if kind is SeatModifierKind.DAMAGE_DEAL:
        return spec.slash_damage_bonus
    if kind is SeatModifierKind.HP_MAX:
        return spec.hp_max_bonus
    raise ValueError(f"未知的座位常驻修饰档：{kind!r}")


def _seat_draw_count_bonus(state: GameState, ctx: ModifierContext, current: int) -> int:
    """``DRAW_COUNT`` 链上的座位常驻项：``ctx.subject`` = 摸牌的那个人。"""
    return current + seat_persistent_bonus(
        _pve_seat(state, ctx.subject), SeatModifierKind.DRAW_COUNT
    )


def _seat_damage_deal_bonus(state: GameState, ctx: ModifierContext, current: int) -> int:
    """``DAMAGE_DEAL_AMOUNT`` 链上的座位常驻项：``ctx.subject`` = 伤害的来源。"""
    return current + seat_persistent_bonus(
        _pve_seat(state, ctx.subject), SeatModifierKind.DAMAGE_DEAL
    )


_SEAT_PERSISTENT_MODIFIERS: Mapping[ModifierPoint, Modifier] = MappingProxyType(
    {
        ModifierPoint.DRAW_COUNT: Modifier(
            ModifierPoint.DRAW_COUNT, _seat_draw_count_bonus
        ),
        ModifierPoint.DAMAGE_DEAL_AMOUNT: Modifier(
            ModifierPoint.DAMAGE_DEAL_AMOUNT, _seat_damage_deal_bonus
        ),
    }
)
"""座位常驻项挂在哪两个挂点上（票 10）：`{挂点: 链上的一项}`。

它与技能 / 遗物实例的修饰器由**同一个** :func:`~sgs.effects.apply_modifiers` 派发
（见 ``effects/modifiers.py`` 的链尾），故"加成本身"只有一套读取：**常驻项是链上的一项**，
不是并行的第二个读者。`ctx.subject` = 当前动作的主体（摸牌的人 / 伤害的来源），
故同一份数据在不同主体的回合里自然取到不同座位的加成。

它**不是技能实例**（没有 ``SkillInstance`` / ``resolve_instances`` 载体），故「失效 /
失去」两条谓词打不到它——它是 header 数据（``PveConfig.seats``），与"这个角色此刻有
哪些技能"无关。这也正是票 03 §10.2 要的：常驻项不随技能存亡漂移。
"""


def seat_persistent_modifiers(point: ModifierPoint) -> tuple[Modifier, ...]:
    """``point`` 上的**座位常驻项**（0 或 1 条；票 10 的"与遗物共用同一个入口"）。

    调用方是 :func:`~sgs.effects.apply_modifiers`——它先跑技能 / 遗物实例的修饰器，再跑
    这一项。没有 SeatSpec 或挂点不在表里时返回空元组，链的输入原样返回。
    """
    modifier = _SEAT_PERSISTENT_MODIFIERS.get(point)
    return () if modifier is None else (modifier,)


def _pve_seat(state: GameState, seat: int) -> PveSeat | None:
    """``state`` 里 ``seat`` 的座位规格（非 PvE / 没带座位表 / 越界 ⇒ ``None``）。

    座位表住在 ``RuleConfig.pve`` 里（**header 数据**），故它是整局的常量事实：这里不读
    时间、不读可变座位状态，缓存键也因此不用登记它。
    """
    pve = state.rule_config.pve
    if pve is None or not 0 <= seat < len(pve.seats):
        return None
    return pve.seats[seat]


HookCondition: TypeAlias = Callable[[Any, Frame], bool]
"""钩子的**触发条件**：``(host, frame) -> bool``（票 07 的加法）。

``False`` ⇒ 这次时机里该钩子不成立（**不发"是否发动"询问**、不执行回调），理由与
:func:`~sgs.skills.catalog.activation_plan` 的 ``available=False`` 同姿态：
"付不起 / 不满足前提"的技能连问都不该问。``None``（缺省）= 无条件。
"""


VirtualSourceFilter: TypeAlias = Callable[[GameState, int, str, tuple[int, ...]], bool]
"""虚拟牌（转化产物）的**来源谓词**：``(state, seat, product, sources) -> bool``。

E2 裁定票 `.scratch/sp12-zhaotong-zhaoguang/issues/02-e2-conversion-attribution.md` 的落地：
"这几张来源牌的这条产物，是不是**我这条技能**转出来的"。`seat` 用来判"来源牌在不在
手牌 / 装备区 / 手牌等价区"（区域是座位事实），`product` 用来判"这个产物是不是对应那一档"
（【章武】红 → 火【杀】、黑 → 雷【杀】）。

**只给 bespoke 转化**（散装 `CANDIDATES` 回调）用；H 族单源转化走
:data:`~sgs.skills.heroes.CONVERSION_SKILLS` 的 ``predicate``，本来就是精确的。
读点唯一 = :func:`~sgs.skills.heroes._candidate_skill_ids`；缺省 ``None`` = 不读（既有全部
定义逐字节不变）。

**谓词必须结算稳定**：它不只在候选期被读——使用开始（来源搬进处理区）之后、甚至结算完
（来源已进弃牌堆）仍会被读（【龙魂】的回复 +1、【谋关羽·武圣】② 的公告去重）。故"来源在
不在我的区里"一律走 :func:`~sgs.skills.virtual.source_available`（source 池 ∪ 处理区 ∪
弃牌堆），**不要**裸判 `card_id in state.player(seat).hand`。
"""


@dataclass(frozen=True, slots=True)
class TriggerItem:
    """**一条触发项** = 钩子 / 接缝 + 它的主体（角色 ``uid``；``None`` = 单数形态）。

    ``Hook.subjects`` 声明了主体时，同一条钩子会按**每个主体**各产出**一份**触发项；
    候选的 ``items`` 因此可能同时含"无主体的子句"与"按主体展开的子句"（弘援 ① 与 ②）。

    ``__getattr__`` 把声明面的读取（``forced`` / ``flow`` / ``announce`` / ``bookkeeping`` /
    ``handler`` …）原样转给内层——既有读取方零改动；判据里需要身份的地方用 :attr:`item`。
    """

    item: Any
    subject: int | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.item, name)


@dataclass(frozen=True, slots=True)
class Hook:
    """一条时机钩子：键 = :class:`~sgs.timing.Timing` 枚举本身 + 可选触发条件 + 回调。

    ``condition`` 是票 07 的加法（默认 ``None``，既有的 4 条装备钩子一字不改）：【连营】/
    【枭姬】这类**条件触发**的技能若在条件不成立时仍发询问，就会在每一次牌移动上打扰玩家。

    ``per_point`` 是票 05 的加法（默认 ``False``，M3 只许增）：**触发次数是技能定义的一部分**
    （``03`` §4）。``False`` = "每次伤害事件一次"——只在伤害帧的**第一轮**有机会；
    ``True`` = "每受到 1 点伤害一次"——引擎按伤害值逐轮派发，每一轮都有机会（【遗计】）。

    ``handler`` 与 ``flow`` **恰有其一**（票 07 §4，与 ``ActiveSkill`` 同一条纪律）：
    手写回调给 ``handler``；走步骤流水线的技能（【反馈】是第一个消费者）给 ``flow``，
    由 :func:`~sgs.skills.flow.run_flow` 驱动。派发环据此二选一，声明面因此只有一份真源。
    """

    timing: Timing
    handler: HookHandler | None = None
    condition: HookCondition | None = None
    per_point: bool = False
    flow: SkillFlow | None = None
    forced: bool = False
    """这一条钩子**不问**"是否发动"、满足条件即执行（huo-shenzhugeliang 票 04）。

    它服务的是「一条非锁定技里既有可选段、又有强制段」：牌面写「结束阶段，你可以…」的那一段
    要问，而同一句话里的「当该角色受到火焰伤害时，此伤害 +1」「…防止之」（监听）与
    「标记来源的下个回合开始时消失」（清扫）是**强制**的（牌面没有「可以」）。今天"问不问"
    只有整条技能的 :attr:`SkillDef.locked` 一个来源，而 `locked` 同时被"所有非锁定技失效"
    的谓词读取（:func:`_skill_is_suppressed`）——拿它当"不问"会让这条非锁定技免疫失效。

    所以这一位只回答"这一条钩子要不要先问"，**不影响** :func:`_skill_is_suppressed`：
    非锁定技的强制段照样会随实例失效而停摆（神诸葛亮的【狂风】【大雾】正是要这个语义）。
    缺省 ``False`` ⇒ 既有 145 条技能逐字节不变。
    """

    bookkeeping: bool = False
    """这一条强制钩子是**簿记段**（table-ux-overhaul 票 17，缺省 ``False``）：
    按链序**静默**跑，**绝不进玩家可见的面**（既不撑起"先结哪一条"，也不跟可选项拼面）。

    判据为什么不能只看形状：票 17 的根因是「全是 ``forced`` 纯 handler（``flow is None``）」
    这条**形状**判据把**簿记段**与**真效果**混成了一类。后者确实存在——【劫营】③ 与【镇骨】
    在 ``TURN_END`` 上都是 ``forced=True`` 的纯回调，而它们**必须**合成"两条都得跑、先跑哪个
    由你定"的面（用户 2026-11-07 口径，`tests/test_hero_lei.py` 钉住）。纯被动钩子的
    "顺序面"是**真效果**的排序，不是簿记冲突；故"是不是簿记"只能是**声明**（这一位），
    不能由形状推。

    ``True`` 的语义 = "这条钩子只是技能自己的**记账**（标记到期清扫一类），规则上没有可选的
    发动形态，先后也无意义"：候选的**全部**匹配项都是簿记段时，派发环（:func:`_dispatch`）
    把它们按链序静默跑完（不问、**不公告**），再摆可选面。
    :attr:`ActivationCandidate.bookkeeping` 是这条判据的**唯一读取方**。

    形状由本类自己把关：簿记段必须是 ``forced`` 的 **handler**（``flow is None``）——
    有流水线的段有"发动形态"，不该被声明成簿记；非强制的段本来就会被问。
    """

    announce: bool | Callable[[GameState, Frame], bool] = False
    """这一条钩子跑完要不要记一条**技能公告**（bug-batch-2026q4 票 06 / spec §1 R5-③）。

    ``False``（缺省）= 静默。强制段（``locked`` / 觉醒 / :attr:`forced`）**默认不公告**：
    公告的判据是"可见效果真的发生了"，不是"候选跑过了"——handler 早退、簿记段、以及
    "这一条只是修饰器"都不该飘字。要公告必须**显式声明**：

    - ``True``：这条钩子每跑完一次公告一次；
    - 谓词 ``(state, frame) -> bool``：按这一帧的公共事实现算（例如【义从】的"体力跨过 2"，
      07 的载体）。求值点在候选生成时（:func:`_candidate_announces`），此时 ``frame`` 就是
      派发这一条钩子的帧；谓词只许**只读**，不写状态、不落记录。

    :attr:`ActivationCandidate.announce` = 匹配项里**任一条**这一位求值为真；派发环的强制段
    据此决定要不要 :func:`_note_activation`。**簿记段恒静默**（:attr:`bookkeeping` 优先）。
    经过"是否发动"询问的那一支**不读**这一位：它的公告由记录流里已接受的 ``ActivateSkill``
    派生（既有通道，一次）。

    handler 自己产生的**可见效果**（一次取牌 / 一段结算）不走这里，走
    :meth:`~sgs.engine.Engine.announce_skill`（调几次公告几次，Q10 = 飘多次）。
    """

    subjects: Callable[[Any, Frame], tuple[int, ...]] | None = None
    """这条钩子**这一次事件里有哪几个主体**（角色 ``uid``；bingshi-shi-lusu 票 06）。

    缺省 ``None`` = 单数形态（既有技能零变化）。声明后：派发环为**每个主体**各产出一份
    触发项（:class:`TriggerItem`），效果读 ``frame.data[MATCH_SUBJECT_KEY]``。

    首个载体 = 谋诸葛瑾【弘援】②（"一名**其他**角色一次性失去至少两张牌"）：交换的扣置段
    是**一条操作、两个失去者**，故主体 = 这条操作里判据失去 ≥2 张、且不是持有者的角色。
    位置与 ``condition`` 同一档：都只读帧 / 状态；``subjects`` 返回空 ⇒ 这条钩子这次没有
    触发实例。
    """

    announce_only: bool = False
    """这条钩子**不产生任何规则效果**（纯表现段；skills-voice 票 02，缺省 ``False``）。

    为什么需要显式这一位：**惰性时机**（今天只有 ``MOVE_AFTER``）的派发环有一个门槛——
    "当前局面有没有注册在该时机上的提供者"，没有就**连时机记录都不落**
    （:func:`~sgs.skills.move_after.move_after_providers`；47 条金录像靠它逐字节不变）。
    纯表现段（空 handler 的只公告钩子 / handler 只调 ``announce_skill`` 的那一类）**不改变
    任何结算**，因此也不该让那条记录凭空出现：它们要"**派发但不落记录**"。

    "handler 是不是空的"**判不出来**（Python 里没有可靠的形状判据），故只能声明：这一位
    就是"这条钩子只是表现"的唯一真源，**不许**按 `announce` / `forced` 反推。
    ``True`` 的形状约束：必须有 **handler**（无流水线——流水线有发动形态，不是纯表现段）
    且 ``forced``（不问"是否发动"）。
    """

    def __post_init__(self) -> None:
        if (self.handler is None) == (self.flow is None):
            raise ValueError(f"{self.timing.value} 上的钩子必须恰有 handler / flow 之一")
        if self.bookkeeping and not (self.forced and self.flow is None):
            raise ValueError(
                f"{self.timing.value} 上的簿记段必须是 forced 的 handler"
                "（有流水线 / 会被问的段不是簿记）"
            )
        if self.announce_only and not (self.forced and self.flow is None):
            raise ValueError(
                f"{self.timing.value} 上的纯表现段必须是 forced 的 handler"
                "（有流水线 / 会被问的段不是纯表现）"
            )


@dataclass(frozen=True, slots=True)
class Seam:
    """一条帧内接缝：键 = :class:`SeamKind` + 回调（``handler`` 与 ``flow`` 恰有其一）。

    ``forced``（背水批·票 00 的加法；缺省 ``False``）与 :attr:`Hook.forced` **逐字同一条
    语义**：这一条接缝是**强制段**——不问"是否发动"、满足出现条件即跑。它**不**改
    ``locked``，故仍随实例失效而停摆。

    为什么需要它：接缝默认是可选段（【贯石斧】/【青龙偃月刀】/【咆哮】/【猛进】都该问一声），
    但牌面可能把"选择"放在**别处**、触发时没有任何放弃出口——首个载体 = 陈武董袭【毅烈】②
    「当你本阶段使用【杀】被其他角色的【闪】抵消时，你摸一张牌」（"选择"发生在出牌阶段
    开始时的选项步，触发时不该再问）。派发环本来就按
    ``getattr(item, "forced", False)`` 求这条判据 ⇒ 加这一位不需要改派发逻辑。
    """

    kind: SeamKind
    handler: SeamHandler | None = None
    flow: SkillFlow | None = None
    forced: bool = False
    condition: HookCondition | None = None
    """**出现条件**（bingshi-qi-dengai 票 02 的加法；缺省 ``None`` = 恒成立）。

    与 :attr:`Hook.condition` 逐字同形：``(host, frame) -> bool``；``_matching_seams`` 求值前
    把 ``instance.owner`` 写进 :data:`MATCH_OWNER_KEY`。首个消费者 = 势邓艾【凿险】（只在自己
    消耗且一次性 ≥3 点时出现）。它**不**改 ``forced`` / ``locked`` 的语义——条件假 ⇒ 连候选都
    不产出、不落公告。
    """

    def __post_init__(self) -> None:
        if (self.handler is None) == (self.flow is None):
            raise ValueError(f"{self.kind.value} 上的接缝必须恰有 handler / flow 之一")


@dataclass(frozen=True, slots=True)
class ChargeSpent:
    """一次**消耗蓄力点**的事件载荷（bingshi-qi-dengai 票 02；帧私有，不进记录流）。

    ``before`` / ``after`` 是扣点前后的 ``Player.charge_points``；``amount`` 是这一次
    ``spend_charge`` 的实付点数（即「一次性消耗」的量）。数值与公开的 `charge_point` delta
    同源，但载荷本身只挂在 :attr:`CHARGE_SPENT_KEY` 的帧私有槽里。
    """

    seat: int
    amount: int
    before: int
    after: int


CHARGE_SPENT_KEY = "charge_spent"
"""帧私有槽名：本次 :class:`~sgs.state.FrameKind.CHARGE_SPENT` 的子帧载荷 :class:`ChargeSpent`。"""


class RejudgeOriginal(str, Enum):
    """被换下的**原判定牌**去哪（feng-zhangjiao 票 02；规则 §11.3 L1259–L1261 的两分）。

    - ``DISCARD``（**代替**，缺省）：原判定牌置入弃牌堆，改判者不获得——【鬼才】标 / 界；
    - ``HAND``（**替换**）：**改判者获得**原判定牌——张角【鬼道】。
    """

    DISCARD = "DISCARD"
    HAND = "HAND"


class AppearanceKind(str, Enum):
    """技能的**外观组件**种类（shan-baozuoci 票 05；闭集）。

    「技能外观组件」的定义是用户 2026-11-13 逐字给的：「有些技能会记录 / 缓存一些数据，
    为了直观体现这些数据，有些技能会有独特的用于显示这些数据的外观组件」。它是**技能级
    声明**（:attr:`SkillDef.appearance`），不是新原语：数据由技能自己写、组件只负责显示。

    ``AVATAR``（化身）是本轮唯一的成员——博图 / 渐营的「花色小窗」按用户同日的话**本轮
    不做、以后再说**，故闭集先留位、不铺第二档。加成员必须**同票**交齐三件事：

    1. `sgs_web.projection.APPEARANCE_BUILDERS` 里一个数据构造器（键集与本节**强制相等**，
       `tests/test_web.py` 的闭集审计用例漏登即红）；
    2. 前端的两个读点各加一条分支——选面 `modal.js:isAvatarAppearanceStep` /
       `stepDialogKind`（今天只认 `avatar`），渲染 `avatar-appearance.js` 的 kind 分派；
       **只有新 kind 的渲染分支到位，按钮区的「只查看」才会为它亮起**（`table.js:renderSkills`
       按 `skill.appearance` 是否存在挂入口，不认具体 kind）；
    3. 票面 / `06`（§5「程序化约定与偏离一手」）的登记（含这条声明与数据面在哪儿）。
    """

    AVATAR = "avatar"


class BadgeKind(str, Enum):
    """技能的**座位常驻状态标签**种类（skill-display 票 01；闭集）。

    「小窗口类显示组件」的代码侧声明：一条技能在座位卡上**常驻画一句话 / 一个小值**
    （`players[].hero_tags` → `.hero-tag` chip）。它与 :class:`AppearanceKind`（弹窗类）
    **互不替代**：弹窗类要富数据与交互、且可以是自见信息；小窗口类只画一个字面量、公开、
    无交互，且可以画在**别人的座位**上（【雄乱】/【义绝】/【铁骑】画在目标身上）。

    ``WINDOW`` 与 ``ZHENGSU``（整肃的「整肃-擂进」标签）是本轮的两个成员。``ZHENGSU``
    的声明者从 huangfusong 票 03 的**两条武将技能**挪到了 zhujun 票 02 的**两条标记自身
    效果定义**（``hero.huangfusong.zhengjun_mark`` / ``hero.zhujun.houfeng_mark``）：标签
    画在**标记持有者**的座位上，实例闸读的 ``skill_id`` 就是那条效果定义的 id，故"这枚
    标记在不在"直接决定画不画（授予者身上没有）。加成员必须**同票**交齐三件事（与
    ``AppearanceKind`` 同一姿态）：

    1. `sgs_web.projection.BADGE_PROVIDERS` 里为**每条声明了该 kind 的技能**登记一个数据
       构造器（键 = **skill id**，与 ``catalog.ACTIVATION_PLANS`` 同姿态：注册表按 skill id
       索引允许，派发逻辑里不许出现技能 id 名单）。键集与"``SkillDef.badge is not None``
       的 skill id 集合"**强制相等**——`tests/test_web.py` 的闭集审计用例对漏登与幽灵登记
       都判红；
    2. 该 kind 需要逐段上色时，前端要消费 ``parts``（本票只落声明面与数据面，``parts``
       的渲染在 02 票）；
    3. 票面 / `06`（§5「程序化约定与偏离一手」）的登记，以及 `shapes.md §3.11` 的分类表。

    ``SkillDef`` 不被序列化 ⇒ 本字段不进记录流，47 条金录像逐字节不变。
    """

    WINDOW = "window"
    ZHENGSU = "zhengsu"


class BadgeScope(str, Enum):
    """一条座位标签**画在谁的座位上**（skill-display 票 01；闭集）。

    - ``SELF``：只画在**持有者自己的座位**。投影侧另有一道**实例闸**：``(seat, skill_id)``
      必须真在 :func:`resolve_instances` 里（缺省 ``include_suppressed=False``），故技能
      **失去 / 失效**时标签自动不画。这正是 06 票【父荫】要的"有效"判据，且不依赖
      "锁定技今天不会被失效"这种巧合。
    - ``ANY_SEAT``：对**每个座位**都问一次构造器（【雄乱】/【义绝】/【铁骑】画在目标身上）。
      画不画由构造器自己按引擎既有读口判，投影侧不做座位判断（"投影只取不判"）。这一档的
      构造器**自己**去找"谁有资格画"，故不能在派发层按"有没有持有者"整档跳过：标签可以落在
      持有者阵亡 / 失去技能之后（【断肠】就是这样：蔡文姬已经死了，标签还在击杀者身上）。
    - ``TABLE``：**整桌问一次**。构造器签名 ``(state, instances) -> {seat: payload}``：
      ``instances`` = 派发层**已经解析好**的本技能存活实例（只含该 skill id，与 ``SELF`` 档
      的实例闸同一份 ``resolve_instances`` 结果，故同样不含失效 / 失去的实例）。一次查询就能
      算出**全部**目标座位时用它——【激将】的"欠一次跳过"位段一读就是整桌的目标集合；写成
      ``ANY_SEAT`` 则是"每座位问一遍、每遍再遍历一遍候选持有者"，8 人局每次采样 8 × 8 = 64
      次全桌实例解析（实测 66 次/采样：那 64 次之外是 ``_badge_tags`` 自己的一次与另一条
      构造器的一次）。**画不画仍由构造器判**，派发层不筛座位；空表 = 一条不画。
    """

    SELF = "self"
    ANY_SEAT = "any_seat"
    TABLE = "table"


DeckTopShape: TypeAlias = tuple[int, int]
"""牌堆顶的 ``(可见张数, 可用张数)``（feng-simayi 票 02 的声明面）。

**可见** = 「牌堆顶的牌对你始终可见」的张数；**可用** = 其中能"如手牌般使用 / 打出"的
张数（由框架夹到可见张数以内，越界的声明不会让玩家用到他看不见的牌）。两个数都是**动态**
（可升级技能的等级会变），故由技能侧的函数现算，不落静态常量。
"""

DeckTopResolver: TypeAlias = Callable[[GameState, int], DeckTopShape]
"""``(state, seat) -> (可见, 可用)``；技能按**自己的等级**现算，框架只取**最大值**。

与 :attr:`SkillDef.flow_resolver` 同一姿态：声明面上挂一个纯函数（可重入、无副作用——
它会被候选生成 / 投影 / AI 视图**反复调用**）。返回 ``(0, 0)`` 与"没声明"等价。
"""


@dataclass(frozen=True, slots=True)
class DerivedSkill:
    """一条**派生技能**声明（「视为拥有技能」，sp1-xiahouba 票 02；bingshi-shi-lusu 票 01 扩）。

    判据 = 牌面写「若…你**视为拥有**技能 B」。``skill_id`` = B 的全限定 id；
    ``condition`` = ``(state, seat) -> bool`` 的**纯谓词**（可重入、无副作用——派生层
    每次解析都会调用它，故它读的局面位**不进**解析缓存键，见 :func:`resolve_instances`）。
    缺省 ``None`` = A 的实例在、且未被失效时恒派生。

    ``targets``（bingshi-shi-lusu 票 01 的加法；缺省 ``None``）决定 **B 产在谁身上**：

    - ``None`` = **同座位**（旧档）：B 产在来源持有者自己身上，夏侯霸三条 ☆ 技能逐字节不变；
    - 非空 = **附随技能**：``(state, source_owner) -> tuple[int, ...]``，返回 B 的持有者座位
      （框架再去重、只留存活；是否允许来源自己由声明方决定——好施的牌面是「其他角色」）。
      静态目标按局面直接算（诫节「其他角色全员」），运行期目标读
      :attr:`~sgs.state.GameState.attached_skills`（库函数 :func:`attached_holders` 是
      规范的读口——好施的「目标角色」与「到期」都住那条记录里）。

    语义（用户 2026-12-11 口径，票面 §1；**两档通用**）：

    - B 是**普通实例**——可被座位级失效单独挡住、可被 ``lose_skill`` 单独删除、可被
      ``resolve_instances`` 的读者枚举 / 复制；
    - A 被**失效** ⇒ B 同步**失效**（实例仍在、状态保留；A 恢复 ⇒ B 恢复）；
    - A **失去** ⇒ B **失去**（不产出，per-instance 状态随 ``prune_skill_state`` 清掉）；
    - 带期限的附随技能由引擎在该座位的 ``TURN_START`` 清记录 ⇒ B 失去（不靠主技能钩子）。

    约束：派生目标**不许**再声明 ``derived_skills``（一层即止；构造期
    :func:`_validate_derived_targets` fail-closed，避免链式与环）。``SkillDef`` 不被
    序列化 ⇒ 本字段不进记录流。
    """

    skill_id: str
    condition: Callable[[GameState, int], bool] | None = None
    targets: Callable[[GameState, int], tuple[int, ...]] | None = None


class RealmExitReason(str, Enum):
    """魔境的**退境原因**（mo-realm 票 02；退境回调据此分档，比如要不要播报退境语音）。

    五条退境点（都用同一个出口 :meth:`~sgs.engine.Engine.leave_realm`，各自只跑一次）：

    - ``REPLACED``：同一座位后进入的另一魔境**替换**了它（Q1 A / Q17：旧境按正常退境流程
      结束，退境效果照跑）；
    - ``FLIPPED``：魔境的拥有者**实际翻面**（今天只有幽思境：``set_flipped`` 只在当前魔境
      声明了 ``exits_on_owner_flip`` 时退出；翻回正面 / 跳过回合的自动翻回同样算）；
    - ``OTHER_DEATH``：**其他角色**确认死亡（今天只有鸷烈境：声明了
      ``exits_on_other_death``）；
    - ``OWNER_DEATH``：拥有者本人确认死亡（死亡清理，对所有魔境成立）。
    """

    REPLACED = "replaced"
    FLIPPED = "flipped"
    OTHER_DEATH = "other_death"
    OWNER_DEATH = "owner_death"


RealmSideEffect: TypeAlias = Callable[[Any, "Frame | None", int, RealmExitReason], None]
"""魔境**退境副作用**回调：``(host, frame, owner, reason) -> None``（进境同上但不带 reason）。"""

RealmEnterEffect: TypeAlias = Callable[[Any, "Frame | None", int], None]
"""魔境**进境副作用**回调：``(host, frame, owner) -> None``（鸷烈境的 ``suppress_skills``）。"""


@dataclass(frozen=True, slots=True)
class RealmDecl:
    """一条魔境效果的**引擎生命周期**声明（mo-realm 票 02；挂在 :attr:`SkillDef.realm`）。

    魔境的**状态与生命周期**全在引擎（:attr:`~sgs.state.Player.realm_id` + 入境序号，
    ``Engine.enter_realm`` / ``leave_realm``）；本条声明只回答两个问题：

    1. **进 / 退境有什么副作用**（``enter`` / ``exit``）——用户 2026-12-15 裁定 Q16：鸷烈境
       ①的 ``ALL_LOCKED`` 失效与④的退境清其他座位同源"凶"是**进 / 退境副作用**，不进同时机
       队列；幽思境没有副作用（进境只落槽）。
    2. **哪些退境点是它的**（``exits_on_owner_flip`` / ``exits_on_other_death``）——引擎据此
       在 :meth:`~sgs.engine.Engine.set_flipped` 与死亡确认点调同一个出口；引擎**不认识**
       具体魔境 id（`tests/test_source_discipline.py` §5：engine 不许出现 ``hero.`` 字面量）。

    魔境效果的**临时段**（幽思境的回合末收益、鸷烈境②③）不在这里，照常声明成
    :class:`Hook` 并进同时机队列（Q4）。``SkillDef`` 不被序列化 ⇒ 本声明不进记录流。
    """

    enter: RealmEnterEffect | None = None
    exit: RealmSideEffect | None = None
    exits_on_owner_flip: bool = False
    exits_on_other_death: bool = False


def attached_holders(
    state: GameState,
    source_owner: int,
    source_skill_id: str,
    skill_id: str | None = None,
) -> tuple[int, ...]:
    """``(source_owner, source_skill_id)`` 挂出的**附随技能**此刻的目标座位（bingshi-shi-lusu 票 01）。

    ``DerivedSkill.targets`` 的**规范读口**：声明方要写"运行期目标"时传一个 lambda 调它，
    不自己遍历 :attr:`~sgs.state.GameState.attached_skills`（记录形状只在这里解释一次）。
    ``skill_id`` 给定时只取那一条 B（同一来源声明多条附随技能时用来分拣；缺省 = 全部）。

    返回**按记录插入序、去重**的座位元组；**不**过滤存活——派生层
    （:func:`_with_derived_instances`）统一做那一道，故静态目标 / 运行期目标两档共用同一个
    存活判据。它是**纯读**：不写状态、不发 delta、不动 ``payload``。
    """
    holders: list[int] = []
    for grant in state.attached_skills:
        if grant.source_owner != int(source_owner):
            continue
        if grant.source_skill_id != source_skill_id:
            continue
        if skill_id is not None and grant.skill_id != skill_id:
            continue
        if grant.holder in holders:
            continue
        holders.append(int(grant.holder))
    return tuple(holders)


@dataclass(frozen=True, slots=True)
class SkillDef:
    """一张技能定义（票 07 §6 的冻结形状，票 30 / 票 01 只加可选字段）。

    ``carrier`` 决定优先级档（武将档 / 装备档）；``locked`` 判据逐字取官方"牌面有没有
    『可以』"；``skill_type``（票 01 的加法，默认 ``NORMAL``，既有 17 条装备定义一字不改）
    是 `03` §4「技能描述模型」的闭集 ``NORMAL`` / ``LORD``——身份门控的规范落点读它。
    ``seams`` / ``virtual_slot`` 是票 30 的加法（默认空 / ``None``，M3 只许增）。
    """

    skill_id: str
    locked: bool
    carrier: CarrierKind
    skill_type: SkillType = SkillType.NORMAL
    lord_skill: bool = False
    """这条技能**是不是主公技**——与 :attr:`skill_type` **正交**的一格（yijiang-2015 曹叡票
    Q1 的加法；缺省 ``False`` ⇒ 既有定义一字不改）。

    ``skill_type`` 是**单值**闭集（``NORMAL`` / ``LORD`` / ``LIMITED`` / ``AWAKENING``），
    装不下「主公技 + 限定技」这种一条技能两个身份（首个载体 = 曹叡【兴衰】：
    ``skill_type = LIMITED`` ∧ ``lord_skill = True``）。故把"是不是主公技"提成正交的一位：

    - **身份门控**的判据唯一 = :func:`_is_lord_skill` = ``skill_type is LORD or lord_skill``
      —— ``lord_skill_ids()`` / ``_identity_gates_out`` / ``lord_skill_allowed`` 全走它；
      同理 ``tools/sgs_web/projection.py`` 的"主公技授予同势力座位"那一支读 ``lord_skill_ids()``；
    - **数据侧**同名字段 = ``HeroSkill.lord_skill``（加载期逐值对账，见 ``sgs.data.loader``）；
    - **显示面不变**：按钮 / 详情窗的类别徽标仍读 ``skill_type``（限定 / 觉醒优先），
      「主公技」三个字写在 ``requirement`` 文本里。
    """

    hooks: tuple[Hook, ...] = ()
    modifiers: tuple[Modifier, ...] = ()
    seams: tuple[Seam, ...] = ()
    virtual_slot: SlotKind | None = None
    """虚拟装备的"视为槽位"；实体装备恒 ``None``（票 07 §6 / 票 30）。"""

    charge: ChargeDecl | None = None
    """这条技能是不是**蓄力技**、它的 X/Y 是多少（zhugejin-sp-mou 票 00；缺省 ``None``）。

    蓄力技与锁定 / 限定 / 觉醒**正交**（同一张牌面可以既是锁定技又是蓄力技），故它不进
    :class:`~sgs.data.SkillType` 闭集，而是 :class:`~sgs.data.ChargeDecl` 这一个可选声明。
    池（点数）与上限都是**座位级派生量**：``sum(x)`` 播种、``sum(y)`` 封顶，由
    :func:`charge_capability` 现算；同 ``(owner, skill_id)`` 的多条实例只算一条。数据侧
    另一半住在 ``HeroSkill.charge``（加载期逐值对账）。
    """

    rejudge_capable: bool = False
    """本技能有没有**改判能力**（票 11 §① 的加法，默认 ``False``，既有 17 条装备定义一字不改）。

    能力是**定义上的显式标记**（不是 ``skill_type`` 的取值，也不是一张会漂移的 id 名单）：
    :func:`rejudge_skill_ids` 由它派生 ``sgs.skills.REJUDGE_SKILL_IDS``，判定帧的改判
    应答者队列由 :func:`~sgs.skills.rejudge_capable_seats` 读**存活实例**的定义字段得座位集合。
    """

    rejudge_zones: tuple[Zone, ...] = (Zone.HAND,)
    """改判窗口的候选牌取自哪几个区（M6 票 14 的加法；缺省 = 一张**手牌**）。

    牌面差别：标准【鬼才】（§九 L958）「用一张**手牌**代替之」；界【鬼才】（§十九
    L2021）「用**一张牌**代替之」——`参考资料/界限突破-界标准包武将资料.md` 记作
    "鬼才由'一张手牌'放宽为'一张牌'"，故界版带装备区。判定帧的 ``RESPOND`` 窗口按
    :func:`~sgs.skills.rejudge_offers` 现算，引擎不认识任何具体技能 id。
    """

    rejudge_card_color: Color | None = None
    """改判候选的**颜色筛选**（feng-zhangjiao 票 02 的加法；缺省 ``None`` = 不限）。

    张角【鬼道】「用一张**黑色**牌替换之」⇒ ``Color.BLACK``（黑桃 / 梅花）。筛选在
    :func:`~sgs.skills.rejudge_offers` 派生进窗口载荷，候选生成器按它逐张判色；
    筛选后**没有候选就不发这一问**（`edge-cases.md` 总纪律 1）。
    """

    rejudge_original_to: RejudgeOriginal = RejudgeOriginal.DISCARD
    """被换下的**原判定牌**去哪（feng-zhangjiao 票 02 的加法；缺省 = 进弃牌堆）。

    规则 §11.3 L1259–L1261 的两分：**代替**（【鬼才】）⇒ 原判定牌置入弃牌堆、改判者不获得；
    **替换**（【鬼道】）⇒ 改判者获得原判定牌。引擎在改判事件帧里按本字段搬原牌，
    不认识技能 id。它管的是**从区里取牌**的那一路（手牌 / 装备）；**观看的牌堆顶**那一路
    另有 :attr:`rejudge_original_to_deck_top`。
    """

    rejudge_original_to_deck_top: RejudgeOriginal = RejudgeOriginal.DISCARD
    """用**观看的牌堆顶**那张替换时，原判定牌去哪（zhugejin-sp-mou 票 02；缺省 = 弃牌堆）。

    用户 2026-12-06 的裁定（谋诸葛瑾【缓释】）：两种来源的去向**不同**——用手牌替换时原判定
    牌进**自己手牌**（与【鬼道】的「替换」相同），用观看的牌堆顶那张替换时原判定牌进
    **弃牌堆**。没有 ``DECK_TOP`` 来源的技能读不到本字段，既有四条改判技行为逐字节不变。
    """

    rejudge_chooser: RejudgeChooser = RejudgeChooser.SELF
    """改判窗口里**这一张牌由谁挑**（zhugejin-sp-mou 票 03 的加法；缺省 = 能力持有者）。

    ``SUBJECT`` = **被判定者**挑（SP 诸葛瑾【缓释】「令其观看你的手牌并选择你的一张牌」）：
    窗口走三步——问**持有者**"是否发动"→ 让**被判定者**在持有者的区里挑一张（不可放弃）→
    再问**持有者**"是否用这张牌改判"（可放弃）。"每名可改判的角色只有一次响应机会"
    （规则 §11.3 L1262）仍按**持有者**记账，选牌者不是新的机会来源。
    """

    rejudge_sources: tuple[RejudgeSource, ...] = ()
    """改判候选的**扩展来源**（zhugejin-sp-mou 票 03 的加法；缺省空 = 只从 ``rejudge_zones`` 挑）。

    声明 ``RejudgeSource.DECK_TOP`` ⇒ 这一次改判**先观看牌堆顶一张，再选择**（谋诸葛瑾
    【缓释】「你观看牌堆顶的一张牌，然后你可以用此牌/手牌中的其中一张牌替换之」）：候选
    面 = 声明里的区 + 观看的那一张。观看走 ``Engine.need_deck_cards``（两堆合计不足 ⇒ 平局），
    牌面放在该询问的 ``revealed`` 里**只发给挑选者**；重入不重看（帧私有定格）。
    """

    preactivated: bool = False
    """本技能是否已迁到**预发动**（W4-1 的迁移开关，缺省 ``False``）。

    ``True`` 时引擎把该技能在出牌阶段的 ``ActivateSkill`` 骨架从 ``legal_actions`` 里删掉，
    可用性只由 ``PlayPhaseQuery.preactivations`` 表达；被动入口的清单随
    ``SkillActivationContext.preactivation`` 下发。清单一律由该技能的 ``SkillFlow.steps``
    渲染，本字段只是"哪条技能已经翻过去"的开关。本票只落机制，逐条技能由 W4-2 / W4-3 翻。
    """

    deck_arrange: DeckTopArrange | None = None
    """这条技能的**牌堆顶排列规格**（W6-02；观星是第一个消费者），没有排列时为 ``None``。

    与 ``SkillFlow`` 里那个 ``Arrange`` 步引用**同一个规格对象**（一份声明，不是两份拷贝）：
    执行器读它求张数 / 切分，接入层读本字段做投影（``ARRANGE`` 询问只带牌面与张数，
    ``_build_query`` 会丢掉载荷 —— spec S2）。``SkillDef`` 不被序列化 ⇒ 不进记录流。
    """

    requirement: str | None = None
    """这条技能**需要玩家做什么**的人话（item 4：询问文本提示）。

    与技能定义同处声明（各族 ``*_skill_definitions()`` 里紧跟该技能），由接入层
    :func:`sgs_web.projection.query_context` 在询问里原样展示。**不进记录流**（``SkillDef``
    不被序列化）⇒ 既有 Golden Replay 一行不改。缺省 ``None`` = 没有可展示的文案。
    """

    step_requirements: Mapping[str, str] | None = None
    """**多步技能**逐步的"需要做什么"（票 01）；键 = 步骤名，缺省 ``None`` = 不分步。

    分步技能的每一步各有各的问法（【离间】先"弃置1张牌"、再"选择两名男性角色…"），
    一句话的 :attr:`requirement` 盖不住。键的取法**不动询问协议**，只用询问里已有的标识：

    - ``SELECT_OPTION``：键 = 询问自带 ``skill_id`` 冒号后的那一段（``lijian:user`` → ``user``）；
    - ``SELECT_CARDS``：键 = ``"card"``（技能帧的那一步选牌）。

    与 :attr:`requirement` 同处声明、同样**不进记录流**⇒ 既有 Golden Replay 一行不改；
     查不到对应键就退回 :attr:`requirement`（旧技能一字不改）。
     """

    timed_requirements: Mapping[Timing, str] | None = None
    """**同一技能在不同时机**各有一段效果时，每段各自的"需要做什么"（jie-huo-yanliang 票 01）。

    牌面是**一句话里两段效果**的技能（界颜良文丑【双雄】：摸牌阶段改为展示取牌；受到此【决斗】
    造成的伤害后获得对方的【杀】）无法用一条 :attr:`requirement` 覆盖两问——玩家在伤害后
    读到的是摸牌阶段那半句，看不出这一步在问什么。

    键 = **时机枚举本身**，取值是 :class:`~sgs.state.protocol._QueryBase` 已经带着的
    ``timing``（不新增任何询问协议字段、不进记录流）；查不到对应键 ⇒ 退回
    :attr:`requirement`（旧技能一字不改）。读取方 =
    :func:`sgs_web.projection.query_context` 的 :func:`~sgs_web.projection._timed_requirement`
    档；**分步文案仍优先**（``step_requirements`` 命中的那一步盖过本表）。
    """

    option_descriptions: Mapping[str, str] | None = None
    """**选项步每一行的规则解释**（zhujun 票 03；缺省 ``None`` = 没有解释，载荷一字不改）。

    键 = 这一问的**选项 id**（与 ``PickOption.options`` 的成员同一份），值 = 该选项的规则
    解释（纯文本、不含用户括号说明）。整肃的两条技能都写
    :data:`sgs.skills.zhengsu.ZHENGSU_DESCRIPTIONS`——与座位标签的悬浮说明是**同一份数据**，
    **不抄第二份**。

    读取面只有一处：``sgs_web.projection.pending_payload`` 在 ``SELECT_OPTION`` 时按
    ``query.skill_id`` → 定义取它，**当且仅当本次 ``query.options`` 里至少一项在这张表里**
    才加发 ``option_details``（每行的 ``description`` = 这里那一条、``text`` 留空由前端回落到
    ``options.js:OPTION_LABELS``）。它只影响**显示载荷**：不进记录流、不参与合法性
    （``SkillDef`` 不被序列化）⇒ 既有金录像逐字节不变。

    与 :attr:`appearance` / :attr:`badge` 同一姿态：技能级声明，不是新原语；判据只认载荷
    形状（前端不认技能 id）。
    """

    virtual_type_ids: tuple[str, ...] = ()
    """本技能的候选是"当某某牌"的**虚拟牌**时，那些目标牌名（转化技 / 丈八蛇矛）。

    转化候选本身不带技能归属（``UseCard`` / ``CardRef`` 是冻结报文），接入层据这个
    声明把"窗口里的虚拟牌候选"对回技能，从而展示它的 ``requirement``。取自已有的
    ``ConversionSkill.target_type_id`` / 蛇矛的目标牌名，不是第二份真源。
    """

    places_on_hero_card: bool = False
    """这条技能是否**把牌置于武将牌上**（M6 票 10；spec D14 的代码侧声明）。

    数据侧的 ``HeroSkill.placement``（可见性 / 归还时机 / 有无附加效果）与它是**同一条
    事实的两半**，加载期双向核对：代码标了而数据没写 ⇒ ``heroes.placement_missing``；
    数据写了而代码没标 ⇒ ``heroes.placement_not_registered``。由它派生的
    :data:`~sgs.skills.PLACEMENT_SKILL_IDS` 是"哪些技能会开区"的唯一名单。

    缺省 ``False``：既有 88 条定义一字不改；M6 唯一载体是界陆逊【谦逊】。
    """

    hand_equivalent_zone: bool = False
    """这条技能的放置区里的牌可以**当手牌使用 / 打出**（星甘宁票 01；Q1A / Q2A）。

    只扩大**使用 / 打出**的候选来源（出牌阶段 / 四扇需要牌窗口 / 「提供一张 B」/ 丈八蛇矛
    源池 / 转化清单的区序）：铃里的牌**不是手牌**——手牌数 / 上限 / 弃牌阶段 / 拆顺 /
    ``from_hand`` 帧戳全都不变，【义绝】/【雄乱】也挡不住它（读法见
    ``.scratch/xing-ganning/spec.md`` §2 Q1A / Q2A）。

    三处读取方，判据只有一处（本字段）：

    - :func:`~sgs.effects.hand_like_cards`：按**存活实例**取该座位的等价区（失效 / 失去
      即不可用）；
    - :func:`is_public_hero_zone`：**静态声明事实**（不看实例存活）——区里的牌面对所有人
      公开（Q5A / Q7=B）。``PlacementDecl.visibility`` **不参与**这条判据；
    - 构造期 fail-closed：声明它必须同时 ``places_on_hero_card=True``（没有区就无从
      "如手牌般使用"）。

    缺省 ``False`` ⇒ 既有全部定义一字不改，:func:`~sgs.effects.hand_like_cards` 恒空
    ⇒ 五个消费点各追加 0 条 ⇒ 47 条金录像逐字节不变。
    """

    deck_top: DeckTopResolver | None = None
    """这条技能让**牌堆顶的牌**对持有者可见 / 可当手牌使用（feng-simayi 票 02）。

    用户 2026-12-07 签字的口径（Q1 = A / Q2 = A / Q3 = A）：

    - **可见 ≠ 观看**：``GLOSSARY.md`` 的「观看牌堆顶」是**逐次授予**（询问结束即失效），
      本字段是**常驻**派生面（每帧现算，牌堆顶一换就跟着换）；两者并存、各自登记；
    - **可用 ≠ 手牌**：用掉的那张从**牌堆顶离场**（``move_card`` 的 ``DECK → PROCESSING``），
      **不入手牌**——手牌数 / 上限 / 弃牌阶段 / 拆顺 / ``from_hand`` 帧戳全都不变，也**不算**
      "使用 / 打出手牌"（锋藏② 的判据因此不受它影响）；
    - **只扩使用 / 打出**：候选来源走 :func:`~sgs.effects.deck_top_playable_cards`（与
      :func:`~sgs.effects.hand_like_cards` 同姿态），不碰"将手牌置于武将牌上"那类动作。

    读取方三处、判据只有一处（本字段）：

    - :func:`~sgs.effects.deck_top_cards` / :func:`~sgs.effects.deck_top_playable_cards`：
      按**存活实例**算（失效 / 失去 ⇒ 不可见也不用），张数由本函数现算；
    - ``PlayerView.deck_top``（自见面；AI 读点登记在 ``_AI_READ_POINTS``）；
    - ``tools/sgs_web/projection`` 的 ``players[].deck_top``（**只给持有者**下发牌面）。

    缺省 ``None`` ⇒ 既有全部定义一字不改，两个读口恒空 ⇒ 候选 / 视图 / 载荷逐字节不变。
    构造期 fail-closed：``playable`` 超过 ``visible`` 的部分由读口夹掉（不让玩家用到看不见的牌）。
    """

    borrowed_hand: bool = False
    """这条技能让持有者**如手牌般使用 / 打出**来源座位的手牌（bingshi-shi-lusu 票 02）。

    用户 2026-12-11 签字的口径（``.scratch/bingshi-shi-lusu/issues/02-framework-borrowed-hand.md``
    §1 / §3）：

    - 声明的**来源** = 01 的 ``SkillInstance.source.source_owner``（附随技能的来源座位）；
      只对**附随技能**有意义——同座位派生 / 武将牌 / 装备牌都没有来源座位，恒不开口；
    - **只扩使用 / 打出**：候选来源走 :func:`~sgs.effects.borrowed_hand_cards`（一个读口，
      ``_usable_hand`` 与 ``_hand_like_sources`` 两处消费），不扩"弃置 / 交给 / 置于武将牌上"
      这类费用 / 放置动作（票面 §0 的边界）；
    - **不是手牌**：这些牌仍在**来源座位**的 ``Player.hand`` 里——手牌数 / 手牌上限 /
      弃牌阶段 / 拆顺 / ``from_hand`` 帧戳全都不变；用掉时从来源手牌离场，搬牌的
      ``owner`` = 来源座位、``actor`` = 持有者（票面 §3.3）。

    三处读取方，判据只有一处（本字段）：

    - :func:`~sgs.effects.borrowed_hand_cards`：按**存活实例**取（**源头**失效 / 失去 ⇒
      池空；持有者自己的座位级失效不命中附随技能，shan-caiwenji 票 02），
      来源座位阵亡 / 没有来源座位 ⇒ 池空；
    - ``PlayerView.borrowed_hand``（自见面；AI 读点登记在 ``_AI_READ_POINTS``）；
    - ``tools/sgs_web/projection`` 的 ``players[].borrowed_hand``（**只给持有者**下发牌面，
      逐来源一条）。

    缺省 ``False`` ⇒ 既有全部定义一字不改，读口恒空 ⇒ 候选 / 视图 / 载荷逐字节不变
    （生产 ``CATALOG`` 在本票里没有载体，首个载体 = 03 的势鲁肃【好施】附随技）。
    """

    virtual_source_counts: tuple[int, ...] = (1,)
    """这条技能的虚拟牌候选**每次消耗几张来源牌**（W4-3 的清单归属判据）。

    H 族单源转化恒 ``(1,)``；【丈八蛇矛】/【乱击】是 ``(2,)``。**可变张数**（shan-shenzhaoyun
    票 05）用集合声明："这条技能能产出 1 张与 2 张两种来源的候选"= ``(1, 2)``（首个载体 =
    票 08【龙魂】）。候选本身不带技能归属，故"这几张来源的虚拟牌是谁转出来的"只能由声明
    回答——张数本来就是候选构造的参数（``grouped_candidates`` 的 ``group_size``），这里只是
    把它暴露出来，不是第二份判据。

    读点唯一 = :func:`~sgs.skills.heroes._candidate_skill_ids` 的 ``len(sources) in counts``；
    清单的来源步取候选里**实际出现**的张数区间（``min..max``），不必按集合重算。
    **不留** ``virtual_source_count`` 同义别名：两处真源迟早漂移（票面原文）。
    """

    virtual_source_filter: VirtualSourceFilter | None = None
    """这条技能的虚拟牌**来源谓词**（E2 裁定 = 加来源谓词；首个载体 = 【翊赞】）。

    回答"这几张来源、这条产物，是不是**我这条技能**转的"。**只有 bespoke 转化**需要它：
    声明面原先只有 :attr:`virtual_type_ids` + :attr:`virtual_source_counts` 两维，两条
    "同产物 + 同张数"的转化（【翊赞】×【丈八蛇矛】）会互相认领对方的来源组——见
    `.scratch/sp12-zhaotong-zhaoguang/issues/02-e2-conversion-attribution.md`。

    读点唯一 = :func:`~sgs.skills.heroes._candidate_skill_ids`（单源与多源两条 bespoke 分支）。
    **H 族单源转化不读它**（那份声明自带 ``predicate``，本来就是精确的）。缺省 ``None`` =
    不读谓词 ⇒ 既有全部定义、清单、确认、记录流逐字节不变。
    """

    forced_conversion: bool = False
    """这条技能的转化产物是不是**"只能"型**——手牌区把源牌**画成产物**（mou-gong-zhi-mouliubei 票 03）。

    这是 H 族 :attr:`~sgs.skills.heroes.ConversionSkill.forced` 的**散装版**：有些技能的转化
    产物按局面现算（谋刘备【章武】②：黑 → 雷【杀】、红 → 火【杀】），塞不进
    ``ConversionSkill.target_type_id`` 那个静态字符串，只能走声明上的 ``CANDIDATES`` 回调；
    但"手牌照产物画"这条展示语义与 H 族完全一样，故把它提成 ``SkillDef`` 上的一格。

    读口唯一 = :func:`~sgs.skills.heroes.is_forced_conversion`（与 ``ConversionSkill.forced``
    取**并集**再交给 ``transform_products[*].forced``）；它只影响**展示**（源牌画成产物、
    点它直接进转化清单），不影响合法性——原用途的封禁仍由该技能自己的 ``FORBIDDEN`` 承担，
    与 :attr:`locked` **正交**（锁定技是另一条规则类型，别用 ``locked`` 推它）。
    缺省 ``False`` ⇒ 既有定义一字不改。
    """

    shared: bool = False
    """这条技能是不是**共享技**（feng-yujin 票 02；【定乱】是首个载体，默认 ``False``）。

    ``True`` = "这张武将牌上的技能**每个存活角色都能发动**"（牌面写「每名角色限1次」）：
    派发环的座位环走到**每个座位**时都为它产出一条候选（不限于持有者），应答者 = 该座位
    （``plan.actor`` 由派发环按座位覆写），效果里的"你" = 该座位。条件 / 回调从帧私有
    :data:`ASK_SEAT_KEY` 读"这一问是问谁的"（与 :data:`MATCH_OWNER_KEY` 正交：后者仍是
    持有者）。非共享技 ⇒ 一切不变（既有 171 条定义一字不改）。
    """

    fixed_hand_count: FixedHandCount | None = None
    """这条技能有没有**把手牌数固定为 N** 的持续效果（bingshi-jie 票 01 的加法；缺省 ``None``）。

    回调签名 ``(state, seat) -> int | None``（与 :func:`~sgs.effects.hand_limit` 的修饰器
    回调同一姿态：**查询期现算**，条件成立才返回值）。读口是
    :func:`~sgs.effects.fixed_hand_count`（按存活实例解析，失去 / 失效即消失）。今天的两个
    消费者：弃牌阶段（被固定住的座位**只做一次**弃置——否则"弃一张 → 效果回填 → 再问一次"
    死循环，用户 2026-11-18 口径）与 fuzz 的手牌上限不变量（这种座位在弃牌阶段末**允许**
    手牌数大于上限——那正是它的效果）。首个（也是唯一）载体 = 势赵云【武翊】④
    「将你的手牌数固定为4」（X ≥ 4 才返回 4）。
    """

    per_round_limit: bool = False
    """这条技能有没有**每轮限 X 次**（M6 票 11 的加法，默认 ``False`` ⇒ 既有 88 条一字不改）。

    "轮次"是引擎状态（``GameState.round``），但**只有带每轮限次的技能会读它**：本字段是
    :func:`round_limit_present` 的唯一判据——记录流只在这种对局里落 ``turn_change``
    （没有读者时轮次不改变任何规则结果，标准 47 条金录像因此逐字节不变）。
    M6 的唯一载体是界吕蒙【博图】（X = 存活角色数且至多 3，**每次发动时重算**，见
    `06`（§5「程序化约定与偏离一手」））；每轮已用次数住
    :attr:`~sgs.state.GameState.round_use_counts`，轮次 +1 时清空。
    """

    flow: SkillFlow | None = None
    """这条技能的**发动流水线**（yijiang-2014-round2 票 20 的加法；缺省 ``None``）。

    服务"**不是 A 族、却要在出牌阶段作为一条主动入口**"的技能：装载点 = 出牌阶段的
    ``ActivateSkill`` 候选，执行 = :func:`~sgs.skills.flow.run_flow`（登记在
    :data:`~sgs.skills.active.ACTIVATIONS` 的发动回调里调它），清单 / 校验 =
    :func:`~sgs.skills.preactivation.preactivation_for` 读 :func:`~sgs.skills.flow.flow_for`
    的同一份声明。

    首个（也是今天唯一）消费者是【激将】的「出牌阶段主动**使用**【杀】」侧
    （``sgs.skills.lord_request.JIJIANG_USE_FLOW``）：求助型主公技的声明由
    :func:`~sgs.skills.lord_request._lord_request_definition` 造，不在
    ``ACTIVE_SKILLS`` 里，故它没有别的字段能挂那条"选目标"的流水线。``hooks`` 侧的
    流水线仍走 :class:`Hook.flow`（两条登记互不覆盖）。
    """

    @property
    def priority_class(self) -> PriorityClass:
        """本技能在修饰器链里的优先级档（由载体派生，不另存字段以防漂移）。"""
        return priority_class_of(self.carrier)

    dispatch_tier: PriorityClass | None = None
    """这条技能**同一时机激活结算**的档（缺省 ``None`` = 由载体派生，见 :attr:`activation_tier`）。

    只在"这条技能的载体与它该排的那一档**不是**一回事"时写。mo-realm 票 01（用户
    2026-12-15 裁定 Q6）之后，:attr:`activation_tier` 的载体派生已经让**标记 / 牌标签 /
    遗物 / 引擎效果与武将技能持平**（:func:`~sgs.effects.activation_tier_of`）⇒ 原先"标记
    自成一张面"必须显式覆盖的那几处（整军 / 厚俸 / 破军归还 ×2 / 鸷烈境）已按同日的清理裁定
    清掉（`.scratch/mo-realm` 票 06），**今天全仓零声明者**。字段本身留着：将来某条定义的
    载体与它该排的档不是一回事时，这里是唯一出口（新声明不必照抄旧那几处）。

    它**不**改修饰器链序（那条读 :attr:`priority_class`，仍由载体派生）也不改解析序：
    本字段只服务 :func:`_activation_candidates` 的闸门与 :attr:`ActivationCandidate.tier`。
    """

    @property
    def activation_tier(self) -> PriorityClass:
        """**同一时机激活结算**读的那一档：``dispatch_tier`` 覆盖，否则 = 载体激活档。

        mo-realm 票 01 起，载体派生走的是 :func:`~sgs.effects.activation_tier_of`
        （**不是** :attr:`priority_class`）——两条档同形但不同源：修饰器链 / 解析序仍按
        载体档"最后叠加"（Q7 / Q19 不变），同时机排队让标记 / 牌标签 / 遗物 / 引擎效果与
        武将技能持平（Q6）。
        """
        if self.dispatch_tier is not None:
            return self.dispatch_tier
        return activation_tier_of(self.carrier)

    supply: Supply | None = None
    """这条技能作为**"需要（使用 / 打出）牌"窗口的提供者**时，候选期能提供什么
    （need-card-supply 票 01；:class:`~sgs.effects.Supply`，缺省 ``None`` = 不报供给）。

    它是**定义**的属性、不是局面属性（与 :attr:`need_card_tier` 同一姿态）：档与供给都写在
    技能声明上，候选期不重新枚举"哪些牌能用"。今天落四条：

    - 【八卦阵】/【八阵】⇒ ``Supply(product="dodge", kind="virtual")``（无色无点数的
      虚拟【闪】——花色 / 点数恒无，故**确定地**不满足任何花色 / 点数需求，spec §3-3）；
    - 【蛊惑】⇒ ``Supply(kind="preconversion")``（**预转化**，票 04：用户 Q1
      "蛊惑 = 特殊的转化牌"）。声明里**不写产物牌名**：一个 ``ActivateSkill`` 对应"每一张
      手牌一条供给"，逐张展开住 :func:`~sgs.effects.supply.supplies_of_action`（能声明什么由
      牌堆 + 窗口要的牌名现算，``_guohuo_response_names`` 是唯一判据）；
    - 【护驾】/【激将】⇒ ``Supply(product="dodge" | "slash", kind="relay")``
      （**需求传递**，票 03：牌名是声明事实，匹配规则由 ``kind="relay"`` 一族给定，见
      :func:`~sgs.effects.supply._mismatch`；持有者自己被挡住时**连候选都不产出**，见
      ``LordSkill.offer``）。

    没有声明的提供者（【武翊】/ 界【渐营】②）因此不报供给：闸门把它读成"没声明"
    （:func:`~sgs.effects.supply.supply_is_legal` 的 ``supply is None`` 分支——需求带收窄
    维度时**失败关闭**，票 07），接入新提供者时补声明，与档位同一条纪律。票 07 还删掉了
    票 01 立在这里的 ``unknown`` 字段：票 03 / 04 之后没有生产者。**不进记录流**
    （``SkillDef`` 不被序列化）。
    """

    need_card_tier: int | None = None
    """这条技能作为**"需要（使用 / 打出）牌"窗口的提供者**时的优先级档覆盖位（票 04 §3）。

    缺省 ``None`` = 由载体派生（:attr:`priority_class`：武将档 0 / 装备档 1）。只有在
    "载体与产物不同档"时才写它：**转化类提供者**的载体是武将牌、产物却是转化牌，而 Q16 /
    Q17 裁定"转化牌与真牌同为第 2 档" ⇒ 【蛊惑】（移动版于吉）与界【渐营】② 在这里写
    ``2``。判据只有这一处声明（:func:`~sgs.effects.need_card_tier` 读它），派发逻辑里
    **没有技能 id 名单**。

    它**只**作用于四扇需要牌窗口的候选面；同一时机的激活结算（SKILL_ACTIVATION 的
    ``ActivationCandidate.tier``）读 :attr:`activation_tier`——那里问的是"谁先发动"
    （武将技 > 装备技），与"这一步要的是哪一档的牌"是两个问题。
    """

    appearance: AppearanceKind | None = None
    """这条技能有没有**自己的显示组件**（shan-baozuoci 票 05；缺省 ``None`` = 没有）。

    「有些技能会记录 / 缓存一些数据，为了直观体现这些数据，有些技能会有独特的用于显示
    这些数据的外观组件」（用户 2026-11-13 逐字）。它是**技能级声明**，不是一个新原语：

    - **数据由技能自己写**（化身库住 `Player.avatar_cards`，见 :mod:`sgs.skills.zuoci`），
      组件只负责显示——本字段不带数据，只带"哪个组件"；
    - **接入层**（`sgs_web.projection`）按它派生两份自见载荷：技能按钮上的 ``appearance``
      （只读面）与选择询问带的 ``appearance``（发动面）；两份都由
      :data:`~sgs_web.projection.APPEARANCE_BUILDERS` 里**同 kind** 的那个构造器产出；
    - **AI 不消费**（纯显示）：询问侧的候选仍只有 ``legal_actions``，故这条声明不进
      ``_AI_READ_POINTS``（`docs/agents/ai-adaptation.md` §5）。

    ``SkillDef`` 不被序列化 ⇒ 本字段不进记录流，金录像逐字节不变。
    """

    badge: BadgeKind | None = None
    """这条技能有没有**座位常驻状态标签**（skill-display 票 01；缺省 ``None`` = 没有）。

    「小窗口类显示组件」的声明（用户 2026-11-17 的口径，Q3B：技能级声明，不是新原语）：
    技能记了什么就在座位卡上画什么，值由引擎**既有读口**给出、投影只取不判。与
    :attr:`appearance`（弹窗类、自见）**互不替代**：

    - **数据由投影侧的构造器取**（:data:`~sgs_web.projection.BADGE_PROVIDERS`，键 = 本技能的
      ``skill_id``）：本字段不带数据，只带"哪一档组件"；
    - **落座位**由登记表旁的 :class:`BadgeScope` 决定（自己的座位 / 任意座位）；
    - **公开**：走 ``players[].hero_tags``，**不进** ``PlayerView`` / ``PlayerPublic`` /
      记录流 ⇒ 47 条金录像逐字节不变；
    - **AI 不消费**（纯显示）⇒ 不进 ``_AI_READ_POINTS``（`docs/agents/ai-adaptation.md` §5）。
    """

    level_min: int = 1
    """这条技能的**最低等级**（bingshi-shi-zhonghui 票 05；用户 2026-12-06 Q15 = B）。

    技能等级是**技能的状态**、不是新的技能类型：`0 <= level_min <= level_max` 是结构判据，
    ``level_max > level_min`` ⇒ 这条技能**可升级 / 降级**，否则 :meth:`~sgs.engine.Engine.
    upgrade_skill` / ``downgrade_skill`` 恒返回 ``False``（零变化，不是抛错）。

    缺省 1/1 ⇒ **既有技能零变化**（没有新的读取方被触发）。不同等级的效果**没有通用
    模板**：本字段只声明"这条技能有几档"，效果由每条技能自己读
    :func:`skill_level` 后按等级分叉。数据侧的另一半住 ``HeroSkill.level_min`` /
    ``level_max``（加载期逐值对账，只对启用的武将强制）。
    """

    level_max: int = 1
    """这条技能的**最高等级**（缺省 1 = 不可升级）。语义见 :attr:`level_min`。

    当前等级住 :attr:`~sgs.state.Player.skill_levels`（按座位 + 全限定技能 id，
    **缺键 = 1**），写入口唯一 = :meth:`~sgs.engine.Engine.upgrade_skill` /
    ``downgrade_skill``，读口唯一 = :func:`skill_level`。``SkillDef`` 不被序列化 ⇒
    本字段不进记录流，47 条标准金录像逐字节不变。
    """

    step_visibility: Mapping[str, StepVisibility] | None = None
    """**每一步答案**进不进公开面（ai-view 票 05；缺省 ``None`` = 没有流式步骤）。

    键 = 步骤名（``FlowStep.key``，也即 :attr:`step_requirements` 的**清单键**）；值 = 闭集
    :class:`StepVisibility`（``PUBLIC`` / ``HIDDEN`` / ``CLAIM``）。两者**不是逐条一一
    对应**：投影的逐步文案对 ``SELECT_CARDS`` 恒读 ``card``、并会合并 / 补手写键（例：
    锋·于禁【节钺】的可见性键是 ``seat`` / ``give``，文案表另有 ``card`` / ``choice``）
    ——不要按文案键反查可见性。**键不是步序**：界【离间】与标准【离间】的点选次序相反、
    三个键一字不改。

    唯一真源是模块级 :data:`STEP_VISIBILITY`（按 ``skill_id`` 索引）：表的行由
    ``tools/dump_public_surface.py`` 从各 ``SkillFlow`` / ``Hook`` 派生后人工确认，
    **合并点只有一处**（``CATALOG`` 的字典推导，见 :func:`_with_step_visibility`）——
    不在三十个族构造器里各抄一遍，也不写进 :class:`SkillFlow`（执行结构与事实面结构
    随不同原因变化，绑死会让每次改动互相牵扯）。**只收 ``SkillFlow`` 叶子步骤**：手写
    段机的答案（【蛊惑】的 ``target`` / ``designation``、【佐幸】的 ``name`` 一类）不是
    ``FlowStep``，不在本表。

    本字段**还没有读取方**：票 05 只登记边界，裁剪公开面是票 06 的事。``SkillDef`` 不被
    序列化 ⇒ 不进记录流，47 条金录像逐字节不变。
    """

    derived_skills: tuple[DerivedSkill, ...] = ()
    """这条技能**视为拥有**哪些技能（夏侯霸票 02；缺省空 = 不派生）。

    判据 = 牌面写「若…你视为拥有技能 B」。派生实例由 :func:`resolve_instances` 的
    **派生层**产出（``SkillSourceKind.DERIVED``）：A 的实例存在、未被失效、且该项的
    ``condition`` 成立时，B 按普通实例出现。语义与约束见 :class:`DerivedSkill` /
    `GLOSSARY.md`「技能来源」；派生目标不许再派生（一层即止，构造期 fail-closed）。

    缺省空元组 ⇒ 既有全部定义一字不改，解析结果逐字节不变（47 条金录像不受影响）。
    """

    realm: RealmDecl | None = None
    """这条效果是不是一条**魔境**、以及它的进 / 退境副作用（mo-realm 票 02；缺省 ``None``）。

    非空 ⇒ 该定义是 ``CarrierKind.REALM`` 的魔境效果：实例由
    :func:`resolve_instances` 读 :attr:`~sgs.state.Player.realm_id` 产出，进 / 退境副作用
    由引擎的 :meth:`~sgs.engine.Engine.enter_realm` / ``leave_realm`` 调本声明。临时段
    （回合末收益一类）仍是普通的 :class:`Hook`、进同时机队列。语义见 :class:`RealmDecl`。
    """

    def __post_init__(self) -> None:
        """等级区间的结构判据（bingshi-shi-zhonghui 票 05 §2）：``0 <= level_min <= level_max``。

        另加星甘宁票 01 的一条：``hand_equivalent_zone=True`` 必须 ``places_on_hero_card=True``
        ——"如手牌般使用 / 打出"是**那个放置区**的性质，没有区就无从谈起（fail-closed，
        不静默按"没有区"处理成恒空读口）。
        """
        if self.level_min < 0:
            raise ValueError(
                f"{self.skill_id} 的 level_min 必须 >= 0（实得 {self.level_min}）"
            )
        if self.level_max < self.level_min:
            raise ValueError(
                f"{self.skill_id} 的等级区间非法：level_max={self.level_max} < "
                f"level_min={self.level_min}"
            )
        if self.hand_equivalent_zone and not self.places_on_hero_card:
            raise ValueError(
                f"{self.skill_id} 声明了 hand_equivalent_zone=True，但没有 "
                "places_on_hero_card=True（手牌等价区必须是该技能开的放置区）"
            )
        # mo-realm 票 02：**魔境声明与载体互为充要**。载体是 REALM 而没有 `realm` 声明 ⇒
        # 进了魔境也没有任何进 / 退境副作用声明（fail-closed，不静默当成"没有副作用"）；
        # 反过来，非 REALM 载体带 `realm` 声明 ⇒ 那条定义永远不会被引擎当魔境调。
        if (self.carrier is CarrierKind.REALM) != (self.realm is not None):
            raise ValueError(
                f"{self.skill_id}：carrier=REALM 必须同时声明 realm=RealmDecl(...)"
                "（且只有 REALM 载体才声明它）"
            )


@dataclass(frozen=True, slots=True)
class HeroSkillDecl:
    """**武将技能声明**的公共字段：``hero_id`` + ``short_id`` ⇒ 全限定 ``skill_id``（C9）。

    十张族级声明（转化 / 目标池 / 伤害后 / 阶段体 / 主动 / 主公求助 / 救援 / 失去牌后 /
    响应张数 / 帧标签）逐字共用这一对字段与同一个派生属性：``hero_id`` 与 ``short_id``
    **总是成对出现**（Data Clump），故收成一个基类，而不是在各处复制十份 ``skill_id``。

    基类字段排在前面，故子类（同为 frozen dataclass）的构造签名里 ``hero_id`` /
    ``short_id`` 仍是前两个位置参数；属性名与调用点一字不改。
    """

    hero_id: str
    short_id: str

    @property
    def skill_id(self) -> str:
        """全限定技能 id（与数据侧共用 :func:`sgs.data.hero_skill_id` 这一处派生）。"""
        return hero_skill_id(self.hero_id, self.short_id)


@dataclass(frozen=True, slots=True)
class SkillSource:
    """技能实例的**来源**：实体装备牌 / 虚拟授予 / 武将牌（票 01 加 ``HERO_CARD``）。

    武将牌不是实体牌，故 ``HERO_CARD`` 只带 ``skill_id``（不带 ``card_id``）。
    ``RELIC`` / ``GLOBAL``（M7 票 09）同一姿态：遗物与副本全局技能都不是牌，
    只带 ``skill_id``、**绝不**造 ``card_id``。

    **派生来源的三个附随字段**（bingshi-shi-lusu 票 01；只对 ``DERIVED`` 有值）：

    - ``source_owner``：来源技能 A 的**持有者座位**（B 的 ``owner`` 是**接收者**，两者
      可以不同——这正是附随技能与同座位派生的唯一结构差别）；
    - ``source_skill_id``：来源技能 A 的 id（``skill_id`` 仍是 B 自己的 id，Q4 = 独立 id）；
    - ``source_suppressed``：产出这一份实例时 A 是否**被无效**。它让"源无效 ⇒ 附随无效"
      在解析结果上可读（:func:`_skill_is_suppressed` 直接认它），而**不进**
      :func:`source_key` / :func:`instance_key`——到期 / 失效状态一变就把 B 的
      per-instance 状态误 prune，是票面 §3.3 #6 明令禁止的。

    同座位派生（``DerivedSkill.targets is None``）不写 ``source_owner`` / ``source_skill_id``
    （保持 ``None``）⇒ 夏侯霸三条 ☆ 技能的实例键与既有基准逐字节相同。
    """

    kind: SkillSourceKind
    card_id: int | None = None
    skill_id: str | None = None
    source_owner: int | None = None
    source_skill_id: str | None = None
    source_suppressed: bool = False


@dataclass(frozen=True, slots=True)
class SkillInstance:
    """**技能实例**：``(owner, skill_id, source)`` 三元组（票 07 §6）。

    状态按实例键存（``GameState.skill_state``）、随来源清理、按 ``skill_id`` 去重
    （同 owner 同技能只留**最早存活来源**）——"两张同名装备 / 多人同技能 / 复制技能"
    因此互不串状态。
    """

    owner: int
    skill_id: str
    source: SkillSource
    definition: SkillDef


@dataclass(frozen=True, slots=True)
class ActivationPlan:
    """一次"是否发动"询问的声明式形态（票 19 §5 / §6；W6-06a 收窄）。

    ``available=False`` 表示**当前付不起** ⇒ 该技能不进候选、连询问都不构造；
    ``optional`` 决定候选里有没有 ``Pass``。成本 / 载荷**不在计划里**：它们由发动后的
    ``SkillFlow`` 步骤询问，故原先的 ``zones`` / ``card_types`` / ``min_picks`` /
    ``max_picks`` 四个无生产者字段已在 W6-06a 删除。`SkillActivationQuery` 的
    ``min_picks`` / ``max_picks`` / ``slots`` 仍是冻结报文（A-4 另立票；当前生产者恒传
    ``0 / 0 / ()``，15 份录像逐字节）。

    ``actor``（M6 票 14 的加法，缺省 ``None`` = 技能持有者）：这一问**由谁应答**。
    【护驾】②的牌面是"当**其他**魏势力角色于其回合外使用或打出【闪】时，**其**可以令你
    摸一张牌"——决定者是事件的当事角色，受益者（``skill_owner``）仍是技能持有者。它是
    座位号而不是布尔：同一个技能在不同帧上可以由不同的人决定，故取值由计划的构造方
    按帧算（:func:`~sgs.skills.lord_request.jie_hujia_activation_plan`）。

    ``mandatory_targets``（table-ux-overhaul 票 02 的加法，缺省 ``None`` = 无目标维度）：
    **B 类**（强制生效非牌类）技能的"必选目标"档——声明这条技能此刻**必须**指定的目标
    候选。``None`` = 这条技能没有目标维度（既有技能全部走这一档，行为一字不变）；
    **空元组** = 必选而**没有合法目标** ⇒ :func:`activation_plan` 把 ``available`` 压成
    ``False``，候选收集口因此一个候选都不造（不问、不跑、不记）。
    这与今天"flow 的必选目标步返回 ``"cancel"`` 静默跳过"**行为等价**：记录流逐字节不变，
    差别只在不再产出一条"I 跑过了"的发动事实（``Engine.skill_activations`` 是表现层缓冲，
    不进记录流）。非空元组 = 有目标可指，``available`` 仍由既有判据决定。
    """

    optional: bool = True
    available: bool = True
    actor: int | None = None
    mandatory_targets: tuple[int, ...] | None = None


@dataclass(frozen=True, slots=True)
class ActivationCandidate:
    """同一张面上的一个**可发动项**（票 01 §4 的结算单位）。

    派发环每轮把本座位"有东西可派发"的实例收成这批候选：实例、这一轮算出的计划、条件成立
    的那几条项、以及"要不要问"。档**由实例定义派生**（``activation_tier``：载体激活档，
    mo-realm 票 01 起标记 / 牌标签 / 遗物与武将技能同档），不另存字段——
    闸门（:func:`~sgs.effects.activation_allowed`）读的是同一份声明。

    ``forced=True`` = **强制段**（锁定技 / 觉醒技 / 逐条 ``Hook.forced``）：不问、不上脸，
    本档轮到它时直接跑；``False`` = 进"是否发动"的面。``False`` 但含 ``Hook.forced`` 项的
    **混合实例**仍上一次脸；那些强制项在 ``Pass`` 之后照跑（见 :func:`_mandatory_entries`）。
    ``bookkeeping=True``（票 17）= 全部匹配项都是**簿记段**：这类候选只按链序静默跑，
    **绝不拼进任何面**（见 :attr:`bookkeeping` / :attr:`Hook.bookkeeping`）。

    ``announce``（票 06 / R5-③）= 这一批匹配项里**任一条**钩子声明了"要公告"
    （:attr:`Hook.announce` 求值为真）。强制段**默认静默**：派发环把这一位原样交给
    :func:`_run_candidate`，它只决定要不要写一条发动事实（:func:`_note_activation`）。
    """

    instance: SkillInstance
    plan: ActivationPlan
    items: tuple[Any, ...]
    forced: bool
    announce: bool = False

    @property
    def skill_id(self) -> str:
        return self.instance.skill_id

    @property
    def tier(self) -> int:
        """优先级档（``HERO=0`` / ``EQUIPMENT=1`` / ``CARD_USE=2``，**越小越先**）。

        读 :attr:`SkillDef.activation_tier`（= **载体激活档**，除非该技能显式声明了
        ``dispatch_tier``）。
        """
        return int(self.instance.definition.activation_tier)

    @property
    def actor(self) -> int:
        """这一项**由谁应答**：计划指定者优先，否则是技能持有者（缺省口径）。"""
        return self.instance.owner if self.plan.actor is None else int(self.plan.actor)

    @property
    def bookkeeping(self) -> bool:
        """这一批匹配项是否**全是簿记段**（table-ux-overhaul 票 17）——是则只静默跑。

        判据只有一条：**全部**匹配项都在声明上写了 :attr:`Hook.bookkeeping`。形状（``forced``
        的纯 handler）由 :class:`Hook` 自己把关，故这里不重复看 ``flow`` / ``forced``——一份
        判据一处维护。

        它**不是**"强制段"的同义词：``forced`` 的**真效果**（【劫营】③ /【镇骨】在
        ``TURN_END`` 上的结算）仍然可以进"先结哪一条"的顺序面；只有声明为簿记的段
        （标记到期清扫一类）永不上脸（见 :attr:`Hook.bookkeeping`）。
        帧内接缝（:class:`Seam`）没有这一位 ⇒ ``getattr`` 缺省 ``False``。
        """
        return bool(self.items) and all(
            bool(getattr(item, "bookkeeping", False)) for item in self.items
        )


# ---------------------------------------------------------------------------
# 载体解析：谁持有哪一份技能（票 07 §1 / §6）
# ---------------------------------------------------------------------------


def _is_lord_skill(definition: SkillDef) -> bool:
    """这条定义是不是**主公技**（`03` §6「技能分类与过滤」的类型判据，唯一一处）。

    判据 = ``skill_type is LORD`` **或**正交位 :attr:`SkillDef.lord_skill`（首个载体 =
    曹叡【兴衰】：``skill_type = LIMITED`` ∧ ``lord_skill = True``；yijiang-2015 票 Q1）。
    """
    return definition.skill_type is SkillType.LORD or definition.lord_skill


def lord_skill_ids(catalog: Mapping[str, SkillDef] | None = None) -> frozenset[str]:
    """``catalog`` 里全部主公技的 id；缺省读**当前**的 :data:`CATALOG`。

    这是票 01 §载体接入 #8"``LORD_SKILL_IDS`` 从手抄空集改为由 ``CATALOG`` 派生"的可测
    落点：``sgs.skills.LORD_SKILL_IDS`` 只是它的 import 期快照。传 ``catalog`` 参数让
    "派生"这条判据能对一份注入的表单独验证。
    """
    source = CATALOG if catalog is None else catalog
    return frozenset(
        definition.skill_id for definition in source.values() if _is_lord_skill(definition)
    )


def rejudge_skill_ids(catalog: Mapping[str, SkillDef] | None = None) -> frozenset[str]:
    """``catalog`` 里全部**带改判能力**的技能 id；缺省读**当前**的 :data:`CATALOG`。

    与 :func:`lord_skill_ids` 同构：``sgs.skills.REJUDGE_SKILL_IDS`` 只是本函数的
    import 期快照，"谁有改判能力"的唯一真源是 :attr:`SkillDef.rejudge_capable`；
    判定帧的座位集合由 :func:`~sgs.skills.rejudge_capable_seats` 读**存活实例**的定义
    字段得出——两者读同一字段，不各抄一份名单。传 ``catalog`` 让"派生"这条判据能对
    一份注入的表单独验证。
    """
    source = CATALOG if catalog is None else catalog
    return frozenset(
        definition.skill_id for definition in source.values() if definition.rejudge_capable
    )


def placement_skill_ids(catalog: Mapping[str, SkillDef] | None = None) -> frozenset[str]:
    """``catalog`` 里全部**放置类技能**的 id（M6 票 10；D14 的代码侧登记）。

    与 :func:`rejudge_skill_ids` 同构：``sgs.skills.PLACEMENT_SKILL_IDS`` 只是 import 期
    快照，"会不会往武将牌上放牌"的唯一真源是 :attr:`SkillDef.places_on_hero_card`；
    加载期按它核"每条放置类技能都有一份数据声明"，引擎在
    :meth:`Engine.place_on_hero_card` 入口按它 fail-closed。传 ``catalog`` 让派生可对
    一份注入的表单独验证。
    """
    source = CATALOG if catalog is None else catalog
    return frozenset(
        definition.skill_id
        for definition in source.values()
        if definition.places_on_hero_card
    )


def is_public_hero_zone(skill_id: str) -> bool:
    """这条技能开的武将牌上牌区是不是**公开**的（Q5A / Q7 = B；星甘宁票 01）。

    判据**只有一个**：:attr:`SkillDef.hand_equivalent_zone`（"可以当手牌使用 / 打出"的
    那些区对所有人公开）。与 :func:`placement_skill_ids` 同构，只是问题不同——"放不放牌"
    与"牌面对不对别人公开"是两件事。

    **静态声明事实，不看实例存活**：失效 / 失去技能时铃还在牌上、还是明置的，失效只是
    "不能用"（可用性走 :func:`~sgs.effects.hand_like_cards` 的存活实例判据）。两条判据
    因此必须分开，不能合并成"能不能用"。

    ``PlacementDecl.visibility`` **不是**本谓词的来源：2026-10 的"只认宿主"对别人仍然
    成立——界陆逊【谦逊】的区在数据里写着 ``public``，显示口径一字不改（`06`
    §5「程序化约定与偏离一手」的「手牌等价区」行写明了这条既成事实）。未知 ``skill_id``
    （未登记 / 合成）恒 ``False``。
    """
    definition = CATALOG.get(skill_id)
    return bool(definition is not None and definition.hand_equivalent_zone)


def npc_skill_ids(catalog: Mapping[str, SkillDef] | None = None) -> frozenset[str]:
    """``catalog`` 里全部**NPC 技能**的 id（载体 ``CarrierKind.NPC``，M7 票 27）。

    与 :func:`rejudge_skill_ids` / :func:`placement_skill_ids` 同构：唯一真源是
    :attr:`SkillDef.carrier`，两处机械判据都读本函数、不各抄一份名单——

    - 学习池的**入口排除**（``sgs.data.values.learning_pool``：NPC 技能永不进池）；
    - ``PveConfig.grants`` 的**座位角色门**（``sgs.data.rule_config``：只授 ``ENEMY`` 座位）。

    两处都延迟 import 本函数（``data ↔ skills`` 不能有模块级环）。判据是**载体**，不是 id
    前缀：前缀可以被任何表抄错。传 ``catalog`` 让"派生"这条判据能对一份注入的表单独验证。
    """
    source = CATALOG if catalog is None else catalog
    return frozenset(
        definition.skill_id
        for definition in source.values()
        if definition.carrier is CarrierKind.NPC
    )


def _identity_gates_out(
    definition: SkillDef, identity: Identity | None, source: SkillSource
) -> bool:
    """身份门控：**武将牌载体**上的主公技而持有者不是主公 ⇒ 该实例**不产出**（票 01）。

    门控的**作用范围只有武将牌**（``source.kind is SkillSourceKind.HERO_CARD``，wuming 票 06 /
    票 02 §4.4 D1，用户 2026-11-03 第三轮 Q15）：系统只按身份决定"**从不从武将牌上派发**"。
    其余三种来源——``GRANTED``（运行时获得）、``EQUIPMENT_CARD``、``VIRTUAL_GRANT``——**不拦**：
    获得的主公技任何身份都能发动（存在"能获得别人主公技"的武将，故必须是通用规则，不按技能
    特判）。身份缺失（``None``，无身份局）对武将牌载体按"不是主公"处理，与既有语义一致。
    """
    if source.kind is not SkillSourceKind.HERO_CARD:
        return False
    return _is_lord_skill(definition) and identity is not Identity.LORD


def lord_skill_allowed(identity: Identity | None, skill_id: str) -> bool:
    """主公技门控的**武将牌侧**只读谓词：`(身份 == 主公) ∧ (类型 == 主公技)`（票 01）。

    它只回答"**这张武将牌上**能不能有这个技能"——身份门控的作用范围就是武将牌载体
    （wuming 票 06：`GRANTED` / `EQUIPMENT_CARD` / `VIRTUAL_GRANT` 不被拦，获得的主公技
    任何身份都能发动），故本函数**不是**"这条技能此刻能不能用"的谓词。与
    :func:`_identity_gates_out` 共用 :func:`_is_lord_skill` 这一个判据，故谓词与派发不会
    各写一份而漂移；规范落点仍是 :func:`resolve_instances`（非主公的**武将牌**上 ⇒ 实例不
    产出，语义 = 武将牌上根本没有）。本函数不产出、不驱动派发，给 `03` §6「技能分类与过滤」
    的**过滤链首项**、投影的武将牌循环与测试提供可读谓词。未知 ``skill_id``（如 M2 的装备
    技能）恒 ``False``。
    """
    definition = CATALOG.get(skill_id)
    return definition is not None and _is_lord_skill(definition) and identity is Identity.LORD


def _add_instance(
    found: list[SkillInstance], owner: int, definition: SkillDef, source: SkillSource
) -> None:
    """记一条载体命中（四种载体公用；``skill_id`` 一律取定义上的那份，不另传）。"""
    found.append(
        SkillInstance(
            owner=owner,
            skill_id=definition.skill_id,
            source=source,
            definition=definition,
        )
    )


def _skill_is_suppressed(player: Player, instance: SkillInstance) -> bool:
    """``player`` 的座位级失效记录挡不挡 ``instance``（唯一读取方）。

    **来源先手**（bingshi-shi-lusu 票 01）：``instance.source.source_suppressed`` 为真
    （= 附随技能 B 的来源技能 A 被无效）⇒ B **同步无效**。这一位由派生层在产出 B 时写下，
    与座位级记录无关：A 失效时 B 的实例仍在（``include_suppressed=True`` 能枚举到、
    per-instance 状态保留），只是不产出候选 / 不进修饰器链 / 不触发钩子；A 恢复 ⇒ B 恢复。
    它**对所有来源种类**生效（``DERIVED`` 之外的实例没有生产者会写它），故放在所有登记
    之前——"附随"这一档的失效不是座位级谓词，不能被下面那几张表短路。

    ``ALL_NON_LOCKED`` 只覆盖**非锁定技**：锁定技是"满足条件即强制发动"的一类效果标记
    （官方 `A/rule_forced.txt:5`，见 :class:`SkillDef.locked` 的注释），与"能不能被失效"
    是两件事——牌面写"其所有**非锁定**技失效"，故锁定技照常产出。
    ``ALL_LOCKED``（mo-guanyu 票 03，鸷烈境①）是**相反**的一档：只挡**锁定**的武将技能
    （含境内后获的），非锁定技照常；两者共用下面的来源过滤，故"只封武将技能"只有一份。

    **来源过滤**（用户裁定，票 09）：失效不作用于**装备牌带来的技能**——实体装备
    （``EQUIPMENT_CARD``）与虚拟装备（``VIRTUAL_GRANT`` 且定义是装备技能）都免疫；
    武将牌（``HERO_CARD``）与运行时获得（``GRANTED``，含觉醒 ☆ 技）照常失效。

    ``DERIVED`` 分两档（shan-caiwenji 票 02 §0；用户 2026-12-19 裁定）：

    - **同座位派生**（``source_owner is None``，夏侯霸 ☆技能）= 「你**视为拥有**」⇒ 那
      **是**你的技能，A 仍在时 B 可被座位级失效单独挡住；A 被失效 ⇒ B 由上面的来源先手
      挡下（**不是**失去，见 :func:`_with_derived_instances`）；A 被失去 ⇒ B 不产出。
    - **附随技能**（``source_owner`` 非空，好施 / 诫节那一档）= 来源技能 A 的**效果**，不是
      持有者拥有的技能 ⇒ 座位级「非锁定技失效」**不命中**它（下面的早退支）；它的失效只有
      "源头 A 被失效"一条（``source_suppressed``），消失只有"源头 A 失去 / 到期 / 源头阵亡"
      一条（记录 sweep）。官方【断肠】tip 把"因其他角色技能赋予的**衍生附随技能**"排除在
      "其武将技能"之外，判据同一条——失去时不算他的技能，失效时更不算。

    **逐条登记**：``EQUIPMENT_CARD`` / ``MARKER`` / ``CARD_TAG`` / ``RELIC`` / ``GLOBAL``
    在 :data:`_NEVER_SUPPRESSED_SOURCES` 里各占一行，本函数只做一次集合查询——新增来源
    要么登记进那张表，要么落到后面的"按武将技能处理 / 未知来源 fail-closed"两档。
    ``RELIC`` / ``GLOBAL``（M7 票 09）：遗物住独立遗物栏、副本全局技能是副本规则，
    两者都**不算武将牌上的技能** ⇒ 不失效（票 02 §6 / 票 03 §10.3）。``DERIVED`` 整档
    **不在**那张表里：它按来源的形态分两档，附随那一档在本函数里单独早退。

    ``VIRTUAL_GRANT`` **不是**只用于虚拟装备：既有测试构造也会用它授予武将技能，故这里
    按**定义**是否为装备技能区分，不能把整个来源一刀切。``MARKER``（票 94）的理由是
    用户 2026-11-07 裁定"这个标记本身具有效果，所以就算劫营这个技能失效了，依然享受
    以上所说的3种加成"；``CARD_TAG``（feng-yujin 票 03）是牌面写"直到进入弃牌堆"，效果
    只随标签消失（用户 2026-11-07 签的 E2 口径）。两者都写成**显式登记**，不靠"未知
    来源 fail-closed"的副作用。
    来源种类无法判断时 **fail-closed = 不失效**（不让未知实例被误锁）。
    """
    if instance.source.source_suppressed:
        return True
    # ``SELF``（sp2-zhugeke 票 03；牌面「此技能失效 / 你本回合不能再发动此技能」）：逐技能档，
    # **不按锁定与否**过滤，也**不**受下面那张"来源免疫"表的限制——"这张技能不成立"与"它是
    # 装备 / 标记 / 遗物带来的"无关。记录上的 ``skill_id`` 此刻既是被失效的那一条。
    if any(
        record.predicate is SkillSuppressionPredicate.SELF
        and record.skill_id == instance.skill_id
        for record in player.suppressed_skills
    ):
        return True
    # 附随技能（bingshi-shi-lusu 票 01 的 ``targets`` 档）不是持有者**拥有**的技能：它是
    # 来源技能 A 的效果，只随**源头**存亡——持有者自己的座位级「非锁定技失效」够不着它
    # （用户 2026-12-19 裁定，shan-caiwenji 票 02 §0）。同座位派生（``source_owner is None``，
    # 夏侯霸 ☆技能）是"你**视为拥有**" ⇒ 仍是你的技能，落不到这一支。
    if (
        instance.source.kind is SkillSourceKind.DERIVED
        and instance.source.source_owner is not None
    ):
        return False
    source = instance.source.kind
    if source in _NEVER_SUPPRESSED_SOURCES:
        return False
    if source is SkillSourceKind.VIRTUAL_GRANT:
        if (
            instance.definition.carrier is CarrierKind.EQUIPMENT
            or instance.definition.virtual_slot is not None
        ):
            return False
        # 非装备的虚拟授予：不是"装备牌带来的技能"，继续按武将技能处理。
    elif source not in (
        SkillSourceKind.HERO_CARD,
        SkillSourceKind.GRANTED,
        SkillSourceKind.DERIVED,
    ):
        return False
    return any(
        (
            record.predicate is SkillSuppressionPredicate.ALL_NON_LOCKED
            and not instance.definition.locked
        )
        or (
            record.predicate is SkillSuppressionPredicate.ALL_LOCKED
            and instance.definition.locked
        )
        for record in player.suppressed_skills
    )


_PLAYER_KEY_FIELDS = (
    "seat",
    "identity",
    "alive",
    "death_time_skills_active",
    "equip",
    "virtual_equipment",
    "hero",
    "granted_skills",
    "lost_skills",
    "relics",
    "global_skills",
    "realm_id",
    "suppressed_skills",
    "markers",
)
"""内容键里**座位级**字段的顺序，与 :func:`_player_key_values` 的元组一一对应（票 16）。

``seat`` 也在表里：解析用它写实例的 ``owner``。``Player.seat`` 按模型定义等于它在
``GameState.players`` 里的下标，但键按**读点**覆盖，不为"这条不变量应该成立"开例外。

**新增读点必须同步加入键**：:func:`_resolve_instances_uncached` 每多读一个 ``GameState`` /
``Player`` 字段，就要把它加进 :func:`_player_key_values`（座位级）或 :func:`_resolve_key`
（局面级），否则内容键会漏掉这一位、把两个不同局面当成同一个缓存项。这份字段表同时是
键覆盖单测的输入（按它逐项"只改这一位 ⇒ 键必变"，并从副本里删一项验证检查会变红）。
"""

_RESOLVE_CACHE_LIMIT = 512
"""缓存条数上限（spec §3.3）：进程级、按插入序淘汰，不跨局无限增长。"""

_RESOLVE_CACHE: dict[tuple, tuple[SkillInstance, ...]] = {}
"""内容键 → 解析结果（冻结 tuple，可安全共享；票 16）。"""

_RESOLVE_CACHE_TABLE: object = None
"""缓存所属的技能表对象（与 :data:`CATALOG` 做 ``is`` 比对）。

:data:`CATALOG` 是模块级不可变表，但测试 / 工具会整体替换它（合成定义，见
``test_hero_catalog.py``）：表一换，缓存里 ``SkillInstance.definition`` 指向的就是另一张表
⇒ 必须整批作废。用 ``is`` 而不是 ``id()``——源码纪律禁止把对象地址当键
（``tests/test_source_discipline.py``）。
"""

_RESOLVE_CACHE_HITS = 0
_RESOLVE_CACHE_MISSES = 0


def _resolve_cache_counters() -> tuple[int, int]:
    """``(hits, misses)`` 的进程累计值（只读；票 16 的命中率下限从这里读）。

    命中率 = ``Δhits / (Δhits + Δmisses)``，测试取两次读数的差来算。它**不是引擎开关**：
    未命中一律走 :func:`_resolve_instances_uncached`，缓存只省重算。
    """
    return _RESOLVE_CACHE_HITS, _RESOLVE_CACHE_MISSES


def _player_key_values(state: GameState, player: Player) -> tuple:
    """``resolve_instances`` 读到的**座位级**状态位，顺序 = :data:`_PLAYER_KEY_FIELDS`。

    装备区记 ``(card_id, 牌 type)`` 两份：实例来源带 ``card_id``，而定义按 ``card.type``
    查（spec §3.3），少一份就会把"换了牌面的同一张装备"当成同一个键。
    ``markers``（票 94）按**身份元组**进键（zhujun 票 02）：标记带 ``effect`` ⇒ 解析产出
    标记载体实例，故"这一枚标记在不在"这些位必须进键；而 ``payload``（整肃的进度位段）
    解析一个字节都不读 ⇒ 不进键（否则每使用一张牌就失缓存）。
    ``relics`` / ``global_skills``（M7 票 09）是 ``RELIC`` / ``GLOBAL`` 实例的**唯一**
    载体：解析按这两个清单产出实例，故它们进键。
    ``realm_id``（mo-realm 票 02）是 ``REALM`` 实例的**唯一**载体：解析读这一格产出魔境
    效果实例，故它进键（入境序号 ``realm_order`` 解析一个字节都不读，不进键——它只服务
    常驻层挑"最近仍在生效"的那一份）。
    """
    return (
        player.seat,
        player.identity,
        player.alive,
        player.death_time_skills_active,
        tuple((card_id, state.card(card_id).type) for card_id in player.equip),
        tuple(player.virtual_equipment),
        player.hero,
        tuple(player.granted_skills),
        tuple(player.lost_skills),
        tuple(player.relics),
        tuple(player.global_skills),
        player.realm_id,
        tuple(
            (record.skill_id, record.scope, record.predicate)
            for record in player.suppressed_skills
        ),
        # 标记只按**身份**进键（zhujun 票 02）：``Marker.payload`` 是整肃的进度位段，解析
        # 一个字节都不读它（实例只看 ``effect`` 在不在），把它算进内容键会让"每使用一张牌"
        # 都打穿缓存。这与"新增读点才进键"是同一条判据的反面，不是绕过。
        tuple(
            (
                marker.name,
                marker.source_seat,
                marker.source_skill_id,
                marker.count,
                marker.max_count,
                marker.effect,
            )
            for marker in player.markers
        ),
    )


def _resolve_key(state: GameState, include_suppressed: bool) -> tuple:
    """内容键：``resolve_instances`` **实际读到的全部状态位**（spec §3.3）。

    形状 = ``(pack_id, include_suppressed, 每座位一个元组)``；座位级字段见
    :data:`_PLAYER_KEY_FIELDS`（含 ``seat``——解析用它写实例的 ``owner``）。键是纯值元组：
    不用裸 ``hash()`` / ``id()``、不迭代 ``set``（源码纪律）。
    """
    return (
        state.pack_id,
        include_suppressed,
        tuple(_player_key_values(state, player) for player in state.players),
        # **牌标签**（feng-yujin 票 03）：``CardTagSpec.effect`` 让解析按标签产出效果实例，
        # 故标签集合是解析读到的状态位；不进键会让"刚挂上 / 刚清掉标签"的两个局面共用缓存。
        tuple(
            (card_id, tuple(tags))
            for card_id, tags in sorted(state.card_tags.items())
        ),
    )


def _cache_resolved(key: tuple, resolved: tuple[SkillInstance, ...]) -> None:
    """记一条解析结果；满 :data:`_RESOLVE_CACHE_LIMIT` 时按**插入序**淘汰最旧的一条。

    淘汰用 ``pop(..., None)`` 而不是 ``del``：接入层（``tools/sgs_web``）是多线程 HTTP
    服务，两条线程同时未命中时可能挑中同一条淘汰——``pop`` 带默认值不会因此抛
    ``KeyError``。引擎本身仍是单线程语义（ADR-011 / 源码纪律），这里只是不让缓存的
    边界条件在接入层变成异常。
    """
    if len(_RESOLVE_CACHE) >= _RESOLVE_CACHE_LIMIT:
        oldest = next(iter(_RESOLVE_CACHE), None)
        if oldest is not None:
            _RESOLVE_CACHE.pop(oldest, None)
    _RESOLVE_CACHE[key] = resolved


def resolve_instances(
    state: GameState, *, include_suppressed: bool = False
) -> tuple[SkillInstance, ...]:
    """全部**存活实例**（**解析序** ``(priority_class, skill_id, owner)``）——带内容键缓存的入口。

    解析序是**集合的确定性次序**，不是派发链序：派发按 §4.16 的"先逐角色"另排一次
    （:func:`_chain_order`，唯一实现）。解析结果的消费者按集合 / 按座位内部次序读，故
    两者不冲突；**不要**把回合座位读进这里（那会把 ``turn_seat`` 拉进内容键）。

    解析口径逐字见 :func:`_resolve_base_instances`（载体并集 → 去重 → 减失去 → 过失效谓词 →
    排序，身份门控同处兑现）；本函数在它之上**先过缓存、再套派生层**（夏侯霸票 02）：

    - **基础层**（:func:`_resolve_base_instances`）走内容键缓存（票 16）：键 =
      :func:`_resolve_key`，覆盖基础层读到的**全部状态位**；命中返回同一个冻结 tuple
      （``SkillInstance`` 是 frozen + slots），未命中走原实现。
    - **派生层**（:func:`_with_derived_instances`）**不进缓存**：``derived_skills`` 的谓词
      是技能侧纯函数，它可以读任何局面位（今天的载体读体力值，而体力值**不进**内容键——
      进键会让每次掉血都打穿缓存）。故派生层每次现算，读到的局面位不要求进键。
    - 缓存进程级、固定 :data:`_RESOLVE_CACHE_LIMIT` 条、按插入序淘汰；不新增
      ``GameState`` 字段、不在写入口 bump——正确性靠"键覆盖读点"的构造。
    - :data:`CATALOG` 被整体替换（测试注入合成定义）时整批作废。

    **新增读点必须同步加入键**——只对**基础层**成立：基础层多读一个状态位，就把它加进
    :func:`_player_key_values` / :func:`_resolve_key`，否则两个不同局面会共用一条缓存；
    派生层的读点是技能自己的谓词，**不进键**（它本来就不走缓存）。
    """
    global _RESOLVE_CACHE_TABLE, _RESOLVE_CACHE_HITS, _RESOLVE_CACHE_MISSES
    if _RESOLVE_CACHE_TABLE is not CATALOG:
        _RESOLVE_CACHE.clear()
        _RESOLVE_CACHE_TABLE = CATALOG
    key = _resolve_key(state, include_suppressed)
    cached = _RESOLVE_CACHE.get(key)
    if cached is None:
        _RESOLVE_CACHE_MISSES += 1
        cached = _resolve_base_instances(state, include_suppressed=include_suppressed)
        _cache_resolved(key, cached)
    else:
        _RESOLVE_CACHE_HITS += 1
    return _with_derived_instances(
        state, cached, include_suppressed=include_suppressed
    )


@dataclass(frozen=True, slots=True)
class ChargePool:
    """一个座位的**蓄力点池**（zhugejin-sp-mou 票 00）：点数 / 上限 / 最便宜的消耗。

    ``cap == 0`` ⇒ 这个座位没有蓄力技（``charge_capability`` 那一路返回 ``None``，不会给出
    本对象）；``cost`` = 该座位存活蓄力技里**最小的**声明消耗（"付得起"判据的共用口径），
    一条技能自己的消耗仍读它的 :attr:`SkillDef.charge`。
    """

    points: int
    cap: int
    cost: int

    def can_pay(self, cost: int | None = None) -> bool:
        """付得起吗（缺省按池里最便宜的消耗；技能侧可传自己的 ``charge.cost``）。"""
        return self.points >= (self.cost if cost is None else int(cost))


def charge_capability(state: GameState, seat: int) -> ChargePool | None:
    """``seat`` 的蓄力点池；**没有蓄力技 ⇒ ``None``**（明哲 ① 的目录查询共用这一份）。

    上限与初值都是**派生量**（用户 2026-12-05 的三条定义）：

    - 池 = ``Player.charge_points``（座位级、不分来源、不分技能）；
    - 上限 = 该座位**存活实例**里全部 ``SkillDef.charge.y`` 之和，再按
      :func:`charge_cap` 施加"减半次数"修正（``ceil(Σy / 2**k)``，票 03 / 用户 Q1）；
    - 初值 = 同上的 ``x`` 之和（只在 ``Engine._start`` 播种一次；运行期获得 / 失去技能由
      ``grant_skill`` / ``_skill_gone`` 调）。

    **失效（``suppress_skills``）不减上限**：``include_suppressed=True`` 与"失去技能"的既有
    纪律一致（失效 ≠ 失去；营标记还在）。同一技能的多条实例按 ``(owner, skill_id)`` 去重
    （``resolve_instances`` 已去重，这里不再另算一遍）。
    """
    decls = tuple(
        instance.definition.charge
        for instance in resolve_instances(state, include_suppressed=True)
        if instance.owner == seat and instance.definition.charge is not None
    )
    if not decls:
        return None
    return ChargePool(
        points=int(state.player(seat).charge_points),
        cap=charge_cap(state, seat, sum(int(decl.y) for decl in decls)),
        cost=min(int(decl.cost) for decl in decls),
    )


def charge_cap(state: GameState, seat: int, total: int | None = None) -> int:
    """``seat`` 的蓄力点上限 = ``ceil(Σy / 2**k) + bonus``。

    ``k`` = :attr:`Player.charge_cap_halvings`，``bonus`` = :attr:`Player.charge_cap_bonus`。
    ``total`` 缺省现算（与 :func:`charge_capability` 同一份实例集合）；给定时只做修正，
    供测试直接对账。**纯函数**：不写状态、不看点数。向上取整用整数运算
    （``-(-a // b)``），``Σy = 0`` / 已经减到 0 ⇒ 0；bonus **加在最终值上**（不参与减半，
    用户 2026-12-23 签 Q2 / Q5）。

    用户 2026-12-06 的 Q1 裁定：**上限算到 0 时池照常返回**（``ChargePool(cap=0)``）——
    ``None`` 的语义仍然只是"没有蓄力技"；组件由前端既有的"上限 0 不画"隐藏，
    【明哲】① 的「其有蓄力技」判据因此不变。
    """
    if total is None:
        total = sum(
            int(instance.definition.charge.y)
            for instance in resolve_instances(state, include_suppressed=True)
            if instance.owner == seat and instance.definition.charge is not None
        )
    halvings = max(0, int(getattr(state.player(seat), "charge_cap_halvings", 0) or 0))
    total = max(0, int(total))
    if halvings == 0:
        base = total
    else:
        divisor = 1 << halvings
        base = -(-total // divisor)
    bonus = max(0, int(getattr(state.player(seat), "charge_cap_bonus", 0) or 0))
    return base + bonus


def charge_initial(state: GameState, seat: int) -> int:
    """``seat`` 开局应得的蓄力点 = 它全部存活蓄力技的 ``sum(x)``（zhugejin-sp-mou 票 00）。

    只给 ``Engine._start`` 的播种用（一次）；运行期"获得一条蓄力技"由 ``grant_skill`` 按
    该条声明的 ``x`` 加点。与 :func:`charge_capability` 同一份实例集合与同一道
    ``include_suppressed`` 口径。
    """
    return sum(
        int(instance.definition.charge.x)
        for instance in resolve_instances(state, include_suppressed=True)
        if instance.owner == seat and instance.definition.charge is not None
    )


def _resolve_base_instances(
    state: GameState, *, include_suppressed: bool = False
) -> tuple[SkillInstance, ...]:
    """解析全部**存活实例**，按**解析序** ``(priority_class, skill_id, owner)`` 全序。

    **解析序 ≠ 派发链序**：后者按 §4.16「先逐角色（当前回合角色起逆时针），角色内部再按
    优先级」排（:func:`_chain_order`）。这里排序只为让集合输出确定、可逐条对照缓存差分，
    且**不读** ``state.turn_seat``（内容键因此不含它）。

    载体 = 装备区里的实体牌（``source = EQUIPMENT_CARD``）∪ 座位的虚拟授予
    （``source = VIRTUAL_GRANT``，不占牌守恒）∪ **武将牌**（``source = HERO_CARD``，
    票 01：读 ``player.hero`` 经 ``sgs.data.hero_skill_ids`` 取该武将的技能清单）∪
    **获得**（``source = GRANTED``，M6 票 04：读 ``player.granted_skills``）∪
    **遗物栏**（``source = RELIC``，M7 票 09：读 ``player.relics``）∪
    **副本全局技能**（``source = GLOBAL``，M7 票 09：读 ``player.global_skills``）。
    同一 ``(owner, skill_id)`` 只留**最早出现的来源**（票 07 §6 的去重口径）；
    两名角色各有同一技能时是**两个实例**。座位级载体按上面这个顺序并集，故"武将牌上本来
    就有"的那一份优先于后来获得的同名技能，两者又都优先于遗物 / 全局技能带来的同名实例。

    **解析顺序钉死**（M6 票 04 / spec §Implementation Decisions「技能运行时」）：
    载体并集 → 去重 → **减失去** → **过失效谓词**。后两步是座位级的（`Player.lost_skills`
    / `Player.suppressed_skills`）：失去是"改不掉的载体当前不成立"的一枚**记号**，不是
    封禁——``Engine.grant_skill`` 获得时擦掉它，同一 id 可以再次获得（用户 2026-12-19
    裁定）；失效的实例仍在，但被谓词挡在解析之外（不产出候选、不进修饰器链、不触发钩子），
    作用域到期即恢复。

    ``include_suppressed`` 只服务 :func:`prune_skill_state`：清 per-instance 状态时
    "暂时失效"不等于"来源消失"，把失效实例算成死实例会顺手抹掉它的"已用"计数——
    失效恢复后那条限定技就能再发动一次。默认 ``False`` = 只回答"此刻真正**在解析中**的
    实例"。

    **身份门控在派发侧的唯一兑现处**是这里（票 01 §身份门控 / `03` §6「技能分类与过滤」；
    wuming 票 06 收窄到武将牌载体）：**武将牌上**的主公技而持有者不是主公 ⇒ **该实例不产出**
    ——不进实例集合、不进候选、不进修饰器链、不落 ``skill_state``、不进记录流。语义是
    "武将牌上根本没有这个技能"，不是"有但不生效"。``GRANTED`` / ``EQUIPMENT_CARD`` /
    ``VIRTUAL_GRANT`` 三种来源**不受身份限制**（获得的主公技任何身份都能发动，见
    :func:`_identity_gates_out`）。``player.hero is None``（无武将模式）时**根本不查武将
    数据**，故 M2 的输出逐字节不变。

    本函数是**基础层**（缓存未命中的唯一落点）；派生层（``DERIVED``）由
    :func:`_with_derived_instances` 在其上再套一层。对外入口是 :func:`resolve_instances`
    （基础层缓存 + 派生层）；键覆盖单测拿 :func:`_resolve_instances_uncached`（基础 + 派生）
    当对照臂，故两者结果必须逐条相同，这正是票 16 的差分判据。
    """
    found: list[SkillInstance] = []
    for player in state.players:
        if not player.alive and not player.death_time_skills_active:
            continue
        for card_id in player.equip:
            card = state.card(card_id)
            definition = CATALOG.get(f"equip.{card.type}")
            if definition is not None:
                _add_instance(
                    found,
                    player.seat,
                    definition,
                    SkillSource(SkillSourceKind.EQUIPMENT_CARD, card_id=card_id),
                )
        for grant in player.virtual_equipment:
            definition = CATALOG.get(grant)
            if definition is not None:
                _add_instance(
                    found,
                    player.seat,
                    definition,
                    SkillSource(SkillSourceKind.VIRTUAL_GRANT, skill_id=grant),
                )
        if player.hero is not None:
            # M6 票 06：☆ 技能**不**是武将牌载体 —— 它们只来自"获得"来源
            # （``hero_card_skill_ids`` 已排除 ``granted_by`` 非空的条目），故未觉醒时
            # "没有这个技能"是结构事实，不靠条件在派发期挡。
            for skill_id in hero_card_skill_ids(player.hero, pack_id=state.pack_id):
                definition = CATALOG.get(skill_id)
                if definition is not None:
                    _add_instance(
                        found,
                        player.seat,
                        definition,
                        SkillSource(SkillSourceKind.HERO_CARD, skill_id=skill_id),
                    )
        # 获得排在最后：同 `(owner, skill_id)` 的去重留**最早**来源，故"武将牌上本来就有"
        # 的那一份优先于后来又授予的同名技能（获得一份已有的技能不改变实例身份）。
        for skill_id in player.granted_skills:
            definition = CATALOG.get(skill_id)
            if definition is not None:
                _add_instance(
                    found,
                    player.seat,
                    definition,
                    SkillSource(SkillSourceKind.GRANTED, skill_id=skill_id),
                )
        # **遗物栏**（M7 票 09）：遗物就是技能，但住独立遗物栏、不算武将牌上的技能。
        # 排在"获得"之后：同 `(owner, skill_id)` 去重留最早来源，故武将牌 / 获得来的同名
        # 技能优先于遗物带来的那一份（遗物 id 通常是独立的 `relic.*`，不会撞）。
        for skill_id in player.relics:
            definition = CATALOG.get(skill_id)
            if definition is not None:
                _add_instance(
                    found,
                    player.seat,
                    definition,
                    SkillSource(SkillSourceKind.RELIC, skill_id=skill_id),
                )
        # **副本全局技能**（M7 票 09）：同样是"不是牌的技能"，住座位级清单（v1 只做属性
        # 缩放，缩放数值在 ``PveConfig.seats``，票 10 / 17）。
        for skill_id in player.global_skills:
            definition = CATALOG.get(skill_id)
            if definition is not None:
                _add_instance(
                    found,
                    player.seat,
                    definition,
                    SkillSource(SkillSourceKind.GLOBAL, skill_id=skill_id),
                )
        # **魔境效果**（mo-realm 票 02）：引擎魔境槽上挂着的那**一种**魔境就是一条效果实例
        # （``owner`` = 魔境拥有者）。判据只读引擎状态（`Player.realm_id`）——魔境不再是标记、
        # 也不是 `in_realm` 布尔；一个座位同时只有一种魔境（后进替换先进，见
        # `Engine.enter_realm`），故这里恒产 ≤ 1 条。排在标记之前是刻意的：同
        # `(owner, skill_id)` 去重留最早来源，魔境效果 id 与武将技能 / 标记都不同，不会撞。
        if player.realm_id is not None:
            definition = CATALOG.get(player.realm_id)
            if definition is not None:
                _add_instance(
                    found,
                    player.seat,
                    definition,
                    SkillSource(SkillSourceKind.REALM, skill_id=player.realm_id),
                )
        # **标记自身效果**（lei-shenganning 票 94）：标记带 ``effect`` ⇒ 它就是一条效果实例。
        # 排在最后是刻意的：同 `(owner, skill_id)` 去重留**最早**来源，故"武将牌上 / 获得来的"
        # 同名技能优先于标记带来的那一份；标记效果定义通常是独立 id，不会撞。
        for marker in player.markers:
            if not marker.effect:
                continue
            definition = CATALOG.get(marker.effect)
            if definition is not None:
                _add_instance(
                    found,
                    player.seat,
                    definition,
                    SkillSource(
                        SkillSourceKind.MARKER, skill_id=marker.source_skill_id
                    ),
                )
    # **牌标签自身效果**（feng-yujin 票 03）：标签登记表声明了 ``effect`` ⇒ 它就是一条效果
    # 实例。**不在座位环里**：标签挂在牌上、牌可能在任何区（含共享区），且牌面写"直到进入
    # 弃牌堆" ⇒ 不随来源技能存亡 / 失效消失（"牌还在、标签就还在"）。``owner`` 取标签的
    # 来源实例持有者（``instance_key`` 里用 ``card_id`` 再分牌）。
    for card_id, tags in state.card_tags.items():
        for tag in tags:
            effect = card_tag_spec(tag.tag_type).effect
            if not effect:
                continue
            definition = CATALOG.get(effect)
            if definition is not None:
                _add_instance(
                    found,
                    tag.owner,
                    definition,
                    SkillSource(SkillSourceKind.CARD_TAG, card_id=card_id),
                )
    deduped: list[SkillInstance] = []
    seen: list[tuple[int, str]] = []
    for instance in found:
        if _identity_gates_out(
            instance.definition, state.player(instance.owner).identity, instance.source
        ):
            continue
        key = (instance.owner, instance.skill_id)
        if key in seen:
            continue
        seen.append(key)
        deduped.append(instance)
    alive: list[SkillInstance] = []
    for instance in deduped:
        player = state.player(instance.owner)
        if instance.skill_id in player.lost_skills:
            continue
        if not include_suppressed and _skill_is_suppressed(player, instance):
            continue
        alive.append(instance)
    # **解析序**（集合的确定性次序），不是派发链序：链序按 §4.16「先逐角色」由
    # :func:`_chain_order` 在派发环里排。这里不读 ``state.turn_seat``，内容键因此不含它。
    alive.sort(key=lambda item: (int(item.definition.priority_class), item.skill_id, item.owner))
    return tuple(alive)


def _with_derived_instances(
    state: GameState,
    base: tuple[SkillInstance, ...],
    *,
    include_suppressed: bool = False,
) -> tuple[SkillInstance, ...]:
    """在基础层之上套**派生技能**层（夏侯霸票 02；bingshi-shi-lusu 票 01 扩成两档）。

    四条判据（用户 2026-12-11 口径，票面 §1 / §3.3）：

    1. **A 在**：``include_suppressed=True``（``prune_skill_state`` / 详情页用）时基础层会
       放进被失效的 A，故这里**不再** ``continue``——A 被失效 ⇒ B **照常产出**，但带着
       ``source_suppressed=True``。于是：
       - ``include_suppressed=False``（正常解析）：A 本来就不在 base ⇒ B 不产出（= 无效，
         看不见、不触发钩子）；
       - ``include_suppressed=True``：B 产出、``_skill_is_suppressed`` 认这一位 ⇒ 状态保留、
         界面画「无效」；A 恢复 ⇒ 这一位翻假、B 恢复。
    2. **逐技能谓词**：``DerivedSkill.condition(state, owner)`` 为假 ⇒ 这一项不产出。
    3. **目标座位**：``DerivedSkill.targets is None`` ⇒ 只有来源持有者自己（旧档，夏侯霸
       三条逐字节不变）；非空 ⇒ 调它算（附随技能），框架**再去重、只留存活**；来源座位
       阵亡 ⇒ 附随技能一并失去（死亡窗口里的 A 不产出 B）。
    4. **B 自己仍是普通实例**：过了上面的来源判据后，B 照常减 ``lost_skills``、过座位级
       失效谓词——**同座位派生**（视为拥有）算"你的技能"，可被单独失效；**附随技能**不算，
       座位级失效不命中它（:func:`_skill_is_suppressed` 的早退支，2026-12-19 裁定）。``base``
       里已有同 ``(owner, skill_id)`` 时**基础层优先**（"武将牌上 / 获得来的"那一份更早，
       与既有去重口径一致）。

    派生层**不进缓存**（谓词可以读任何局面位，如体力值；附随目标读
    ``GameState.attached_skills``）；``base`` 是缓存里的冻结 tuple，本函数只返回新的冻结
    tuple，不改它。``SkillSource.source_owner`` / ``source_skill_id`` **只对附随那一档**写
    （目标不是来源自己时才有额外信息）——同座位旧档的实例键因此与既有基准逐字节相同。
    """
    derived: list[SkillInstance] = []
    for instance in base:
        declarations = instance.definition.derived_skills
        if not declarations:
            continue
        player = state.player(instance.owner)
        source_suppressed = _skill_is_suppressed(player, instance)
        if source_suppressed and not include_suppressed:
            # 防御：base 在 include_suppressed=False 时已不含被失效的实例；这一句让两条
            # 入口（带 / 不带缓存）在极端构造下也一致。
            continue
        for declaration in declarations:
            definition = CATALOG.get(declaration.skill_id)
            if definition is None:
                continue
            if declaration.condition is not None and not declaration.condition(
                state, instance.owner
            ):
                continue
            if declaration.targets is None:
                holders: tuple[int, ...] = (instance.owner,)
                attached = False
            else:
                holders = tuple(declaration.targets(state, instance.owner))
                attached = True
                # 来源座位阵亡 ⇒ 附随技能失去（票面 §1.1）。A 在死亡窗口里仍能解析
                # （``death_time_skills_active``），但那不是"A 还在"；同座位旧档**不看**
                # 这一位——它保持夏侯霸三条的既有行为（死亡窗口里的 ☆技能照旧可解析）。
                if not player.alive:
                    continue
            seen_holders: list[int] = []
            for holder in holders:
                holder = int(holder)
                if holder in seen_holders:
                    continue
                seen_holders.append(holder)
                if attached and not state.player(holder).alive:
                    continue
                _add_instance(
                    derived,
                    holder,
                    definition,
                    SkillSource(
                        SkillSourceKind.DERIVED,
                        skill_id=declaration.skill_id,
                        source_owner=instance.owner if attached else None,
                        source_skill_id=instance.skill_id if attached else None,
                        source_suppressed=source_suppressed,
                    ),
                )
    if not derived:
        return base
    seen = {(instance.owner, instance.skill_id) for instance in base}
    kept: list[SkillInstance] = []
    for instance in derived:
        key = (instance.owner, instance.skill_id)
        if key in seen:
            continue
        seen.add(key)
        player = state.player(instance.owner)
        if instance.skill_id in player.lost_skills:
            continue
        if not include_suppressed and _skill_is_suppressed(player, instance):
            continue
        kept.append(instance)
    if not kept:
        return base
    return tuple(
        sorted(
            (*base, *kept),
            key=lambda item: (
                int(item.definition.priority_class),
                item.skill_id,
                item.owner,
            ),
        )
    )


def _resolve_instances_uncached(
    state: GameState, *, include_suppressed: bool = False
) -> tuple[SkillInstance, ...]:
    """**无缓存**的完整解析：基础层 + 派生层（键覆盖单测的对照臂）。

    与 :func:`resolve_instances` 的**唯一**差别是不读 / 不写解析缓存；两者结果必须逐条
    相同（票 16 的差分判据）。派生层本来就不进缓存，故本函数与缓存入口的差别只在基础层。
    """
    return _with_derived_instances(
        state,
        _resolve_base_instances(state, include_suppressed=include_suppressed),
        include_suppressed=include_suppressed,
    )


def timing_hooks_present(state: GameState, timing: Timing) -> bool:
    """当前局面有没有注册在 ``timing`` 上的技能钩子（票 10 的**帧外阶段体懒守卫**）。

    阶段体（``PHASE_PREPARE`` / ``PHASE_DRAW`` / ``PHASE_FINISH``）没有结算帧；引擎据本
    谓词决定"要不要为它建一个钩子帧"。无武将模式与"这套技能还没实现"两种情形都返回
    ``False``，故 M2 的记录流与 34 条基准逐字节不变——代价为零（与 ``move_after_providers``
    对"失去牌后"的惰性守卫同一姿态）。
    """
    return any(
        hook.timing is timing
        for instance in resolve_instances(state)
        for hook in instance.definition.hooks
    )


def seam_present(state: GameState, kind: SeamKind, *, seat: int | None = None) -> bool:
    """当前局面有没有注册在 ``kind`` 上的接缝实例（bingshi-qi-dengai 票 02 的惰性守卫）。

    ``seat`` 给定时只看该座位的实例（"你消耗蓄力点"的调用点用这个）；缺省看全部。
    与 :func:`timing_hooks_present` 同姿态：走 :func:`resolve_instances`（载体并集 ∪ 身份门控
    的唯一真源），失效 / 失去的实例不算。
    """
    return any(
        seam.kind is kind
        for instance in resolve_instances(state)
        if seat is None or instance.owner == seat
        for seam in instance.definition.seams
    )


ACTIVATE_TRIGGER = "activate"
"""**无流水线主动技**的触发点名（ai-view 票 04 / spec §2.5）。

效果编号的触发点对主动技 = 它的 ``SkillFlow.name``；但 A 族里仍有一批技能只有手写
发动回调（:data:`~sgs.skills.ACTIVATIONS`）、没有流水线。它们的"效果"就是 SKILL 帧的
唯一步骤（:func:`sgs.engine.steps.skill_activate`），故触发点取这个**机械常量**——
不是一张手写效果名表：名字只区分"有流水线 / 没有流水线"两种形状。
"""


def source_key(source: SkillSource) -> str:
    """技能来源的规范文本 ``<来源种类>:<牌 id / 技能 id>``（ai-view 票 04）。

    它是 :func:`instance_key` 的**第三四段**：两张同名装备挂在同一座位上是两个实例，
    只按 ``skill_id`` 折叠会把它们的公开事实归成一条。武将牌 / 获得 / 遗物一类不是牌的
    来源只带 ``skill_id``，**绝不**造 ``card_id``（同 :class:`SkillSource` 的纪律）。

    **附随字段不进键**（bingshi-shi-lusu 票 01）：``source_owner`` / ``source_skill_id`` /
    ``source_suppressed`` 是**来源的事实**，不是实例身份；把"A 有没有被失效 / 到期没有"
    编进键，会让 B 的 per-instance 状态在每次失效 / 恢复时被当成新实例清掉（票面 §3.3 #6）。
    附随技能的实例键因此仍是 ``<B 的持有者>:<B>:DERIVED:<B>``。
    """
    ref = source.card_id if source.card_id is not None else source.skill_id
    return f"{source.kind.value}:{ref}"


def cause_for_hook(instance: SkillInstance, item: Hook | Seam) -> Cause:
    """一条钩子 / 接缝的**起因**（ai-view 票 04）：效果编号由声明机械派生。

    触发点：钩子 = ``Hook.timing``；接缝 = ``seam:<kind>``。序 = **同一触发点**里的第几条
    （按声明顺序、对象身份）。不手写效果名表：语义住在声明里，不住在位置里。

    回调只能来自本实例的声明（:func:`_matching_hooks` / :func:`_matching_seams` 的唯一
    产出）；传错对象时**直接炸**，不静默按"第 0 条"记账（那会把两条效果并成一条）。
    """
    definition = instance.definition
    if isinstance(item, Hook):
        trigger = item.timing.value
        peers: tuple[Hook | Seam, ...] = tuple(
            hook for hook in definition.hooks if hook.timing is item.timing
        )
    else:
        trigger = f"seam:{item.kind.value}"
        peers = tuple(seam for seam in definition.seams if seam.kind is item.kind)
    order = next((index for index, peer in enumerate(peers) if peer is item), None)
    if order is None:
        raise RuntimeError(
            f"钩子 {item!r} 不在技能 {instance.skill_id!r} 的声明里"
            "（触发点是从声明派生的，传错对象会让效果编号失真）"
        )
    return Cause(
        owner=instance.owner,
        skill_id=instance.skill_id,
        source=source_key(instance.source),
        trigger=trigger,
        order=order,
    )


def instance_key(instance: SkillInstance) -> str:
    """实例键的规范文本（``GameState.skill_state`` 的键）。"""
    return f"{instance.owner}:{instance.skill_id}:{source_key(instance.source)}"


def round_limit_present(state: GameState, catalog: Mapping[str, SkillDef] | None = None) -> bool:
    """本局此刻有没有「每轮限 X 次」的**载体**（M6 票 11）。

    轮次变化只在有读者时进记录流（见 :class:`~sgs.state.TurnChangeDelta`）：没有载体的对局
    里轮次不改变任何规则结果，记录流保持与 M5 逐字相同 ⇒ 标准 47 条金录像逐字节不变。
    判据读**存活实例**的定义字段（:attr:`SkillDef.per_round_limit`），不读一张会漂移的
    名单；**暂时失效也算**（``include_suppressed=True``）——失效恢复后它照样要读轮次。
    ``catalog`` 入参只为让机械检查注入合成定义；缺省读**当前**的 :data:`CATALOG`。
    """
    source = CATALOG if catalog is None else catalog
    return any(
        source[instance.skill_id].per_round_limit
        for instance in resolve_instances(state, include_suppressed=True)
        if instance.skill_id in source
    )


def hero_card_zone_key(owner: int, skill_id: str) -> str:
    """**武将牌上的牌区的键**（M6 票 10）：（座位, 技能实例）的规范文本。

    ``owner`` = **放置技能实例的持有者**（不是扣牌的宿主座位——宿主由 ``Player`` 回答）。
    实例身份取 ``(owner, skill_id)``：载体解析对同一 owner 同一技能只留**一个**实例
    （``resolve_instances`` 的去重口径），故这就是"技能实例"的规范身份；**不含来源**
    （``instance_key`` 的第三段）——规则 15.2 明说失去技能不影响武将牌上的牌，区不随
    来源种类 / 存亡改键。
    """
    return f"{owner}:{skill_id}"


# ---------------------------------------------------------------------------
# per-instance 状态的**位布局**（票 07 §6 的键 + M6 票 05 的"整局已用"位）
# ---------------------------------------------------------------------------

_GIVEN_TO_SHIFT = 6
"""「本阶段已给过的目标座位」位的起始位（M6 票 16；位 6..13 = 座位 0..7）。

低 6 位已被 A 族三个阶段位 + 限定技整局位 + 觉醒位 + 每回合已用位占满，故从第 6 位起。
内建上限 8 座（``RuleConfig.player_count`` 的闭集为 2/4/5/6/7/8），与这里一致。
"""

_GIVEN_TO_MASK = 0xFF << _GIVEN_TO_SHIFT
"""界刘备【仁德】的"本阶段已给过这些座位"位段（座位号 = 位序号 - ``_GIVEN_TO_SHIFT``）。"""

_USED_SECOND = 1 << 14
"""**本出牌阶段"第二次"已用**位（M6 票 18；界华雄【势斩】"出牌阶段限两次"）。

位 14 是 :data:`_GIVEN_TO_MASK`（6..13）之后的下一个空闲位。它与 A 族的 ``_USED``
**成对**读出"本阶段用了几次"：两者都落 = 2 次，只落 ``_USED`` = 1 次。作用域仍是
**本出牌阶段**，故并入 :data:`_PHASE_STATE_MASK`；没有"限两次"的技能从不写这一位。
"""

_HUANGTIAN_SHIFT = 15
"""张角【黄天】的"本阶段这名群势力角色已经交过牌"位段的起始位（feng-zhangjiao 票 02）。

位 15..22 = 发动座位 0..7。**为什么键在张角身上、位在发动者身上**：黄天的次数是"每名
群势力角色每出牌阶段一次"，不是"张角每阶段一次"；而 ``prune_skill_state`` 会在**每次
搬牌**后删掉"没有存活实例的键"（发动者名下没有黄天实例），故计数必须落在**张角**的
实例键上、用座位位段区分发动者——与【仁德】的 :data:`_GIVEN_TO_MASK` 同一姿态。
"""

_HUANGTIAN_MASK = 0xFF << _HUANGTIAN_SHIFT
"""张角【黄天】的"本阶段已交过牌的座位"位段（座位号 = 位序号 - ``_HUANGTIAN_SHIFT``）。"""

_PHASE_USE_SHIFT = 32
"""**本出牌阶段发动次数**计数位段的起始位（jie-yijiang-2014-mobile 票 02；界顾雍移动版【慎行】）。

位 32..35 = 0..15 次（4 位）。**为什么必须到 32**：位 0..5 是 A 族三位 + 限定技 + 觉醒 +
每回合已用，6..13 是界刘备【仁德】的目标位段，14 是界华雄【势斩】的"第二次已用"，15..22 是
张角【黄天】的座位位段，**24..31 是自制包·锋·于禁【定乱】的座位位段**
（``src/sgs/skills/hero_yujin.py``：「``_DINGLUAN_SHIFT = 24`` … 故取 24..31」）——23 只是夹在
两个位段之间的孤位，放不下 4 位计数。``int`` 无位宽上限，故取 32 起（与【定乱】同一条理由）。

它与"限一次 / 限两次"的**位**（``_USED`` / ``_USED_SECOND``）分列：那两位表达"有没有用过"，
本段表达"用了几次"（X 是动态量，界【势斩】的两位法表达不了 3 次以上）。
"""

_PHASE_USE_MASK = 0b1111 << _PHASE_USE_SHIFT
"""「本阶段发动次数」的计数位段（值 = ``(flags & mask) >> _PHASE_USE_SHIFT``）。"""

_QIANXUN_COST_SHIFT = 48
"""群英包·「锋势」陆逊【谦逊】的"本出牌阶段已付过的代价"位段起始位（qunying 票 01）。

位 36..38 = 代价 ①②③ 各一位（**本出牌阶段**付过就置位，出牌阶段起点复位）。为什么是
48：0..5 是 A 族阶段位 + 整局位，6..13 仁德、14 势斩、15..22 黄天、23 觉醒条件、
24..31 定乱、32..35 慎行的每阶段次数、**36..43 良助（`hero_sp1._LIANGZHU_SHIFT`）**、
**44..47 义云（`hero_guanyu._YIYUN_SHIFT`）**——48 起的三位才是空段（早先误取 36，撞了良助）。

用户在签票时逐字补了一条：**额外出牌阶段刷新代价、但不刷新效果**（代价的作用域是
"出牌阶段"，效果的作用域是"本回合"）⇒ 代价位必须并进 :data:`_PHASE_STATE_MASK`，
而效果位走 :data:`_QIANXUN_EFFECT_MASK` 的另一条复位路（回合末）。
"""

_QIANXUN_COST_MASK = 0b111 << _QIANXUN_COST_SHIFT
"""【谦逊】三个代价的"本出牌阶段已付"位（见上）。"""

_QIANXUN_EFFECT_SHIFT = 52
"""群英包·「锋势」陆逊【谦逊】的"本回合已选过的效果"位段起始位（qunying 票 01）。

位 52..54 = 效果 ①②③ 各一位，作用域 = **一个游戏回合**（牌面写"本回合未被选择过的一项"）
⇒ 不进 `_PHASE_STATE_MASK`，由 :func:`reset_turn_skill_state` 清（与 `_TURN_USED` 同一
复位点）。52 起：48..50 是代价位，51 = 效果事件窗口（见下），**55..57 奋音
（`hero_xiuli._FENYIN_COLOR_SHIFT = 56`）、58..63 空闲（放不下一个座位位段）、64..71 激将
（`hero_mou_gong_zhi._JIJIANG_MOU_SKIP_SHIFT`）、72..85 章武
（`hero_mou_gong_zhi._ZHANGWU_RECORD_SHIFT` = 72..79 受益者 / 80..81 颜色 / 82..85 出杀次数）**。
"""

_QIANXUN_EFFECT_MASK = 0b111 << _QIANXUN_EFFECT_SHIFT
"""【谦逊】三个效果的"本回合已选过"位（见上）。"""

_QIANXUN_WINDOW = 1 << 51
"""【谦逊】**效果事件窗口**位（qunying 票 10）：代价已结算完、效果事件待选。

用户 2026-11-22 裁定"代价与效果是两个事件"：代价事件先结算，之后技能**再次可发动**、
进入效果事件；两套清单由 `active._qianxun_flow` 按这一位选。作用域 = **本回合**（与效果位
同一复位点）：效果"每回合各一次" ⇒ 窗口不跨回合；**跨出牌阶段保留**（额外出牌阶段刷新代价、
但不刷新"代价已付"这一事实）⇒ **不**进 :data:`_PHASE_STATE_MASK`。

效果事件**失败**（候选池空 ⇒ 步骤集合取消）时仍清这一位：用户裁定第 5 条——代价已付之后
效果不成立只是"无事发生"，不回退技能；这个效果事件已经用掉，不再重复提供。
"""

_RUNWEI_EXTRA = 1 << 129
"""**本出牌阶段【润微】的再次发动已解锁**位（bingshi-jie-lu-yusheng 票 01；用户 2026-12-08
签 Q3 = A / Q6 = A）。

作用域 = 本出牌阶段（:func:`reset_phase_skill_state` 清）。写入 = 【1】的 `MOVE_AFTER`
簿记段（持有者失去牌、累计达到 X 时置位）；读取 = 润微的候选闸（`count == 1 ∧ 这一位`
⇒ 再次可发动）。**位 129 起**：102..117 已用、118..128 = 谋公孙瓒【义从】、129 是下一段。
"""

_RUNWEI_LAST_GAIN_SHIFT = 130
"""【润微】"上次目标因此获得几张"（X）的位段起始位（3 位，0..5 够用）。"""

_RUNWEI_LAST_GAIN_MASK = 0b111 << _RUNWEI_LAST_GAIN_SHIFT
"""【润微】X 的位段（值 = 上次发动目标获得的张数；0 = 本阶段还没发动过）。"""

_RUNWEI_LOST_SHIFT = 133
"""【润微】"自上次发动以来持有者已失去几张"的位段起始位（3 位，0..7）。"""

_RUNWEI_LOST_MASK = 0b111 << _RUNWEI_LOST_SHIFT
"""【润微】已失去张数的位段（达到 :data:`_RUNWEI_LAST_GAIN_MASK` 的 X ⇒ 置
:data:`_RUNWEI_EXTRA`）。"""

_ZHIBA_SHIFT = 174
"""孙策【制霸】的"本阶段这名**吴势力角色**已经用过制霸"位段的起始位（shanbao-sunce 票 01）。

位 174..181 = 发动座位 0..7。与【黄天】（:data:`_HUANGTIAN_SHIFT` = 15..22）**同形同理由**：
制霸的次数是"每名吴势力角色每出牌阶段一次"，而键必须落在**孙策的实例**上（发动者名下
没有制霸实例 ⇒ ``prune_skill_state`` 每次搬牌都会把发动者键上的计数删掉）。
174 起：136..143 = 势陆郁生【润微】的座位段（``active._RUNWEI_GAINED_MASK``）、144..147 =
兵势【霜怀】、148..165 = 谋刘赪 / 谋姜维的【义绝】两段、166..173 = SP孙尚香【奋迅】的座位段
⇒ 174 是下一段空位（以 ``tests/test_hero_skill_state_bits.py`` 的 ``_BITS`` 为准）。
"""

_ZHIBA_MASK = 0xFF << _ZHIBA_SHIFT
"""孙策【制霸】的"本阶段已用过制霸的座位"位段（座位号 = 位序号 - ``_ZHIBA_SHIFT``）。"""

_QINGZHONG_SHIFT = 202
"""SP武将组8·鲁芝【清忠】的"本出牌阶段已发动、待交换"位（sp8-luzhi 票 01）。

一位即可：牌面是「出牌阶段开始时，你可以摸两张牌，然后**本阶段结束时**…交换手牌」——
第二段只在**本次发动过**的这个阶段末才发生，故只需记"这个阶段发动过"这一件事。

作用域 = **本出牌阶段**（阶段末用完就清，下个出牌阶段由复位段兜底）⇒ 并入
:data:`_PHASE_STATE_MASK`。202 起：194..201 是张翼【执义】的"本回合使用 / 打出过的
基本牌名"位段（``hero_sp10._ZHIYI_BASIC_MASK``），故 202 是下一段空位。
"""

_QINGZHONG_PENDING = 1 << _QINGZHONG_SHIFT
"""【清忠】的"本阶段已发动、阶段末要交换"位。"""

_PHASE_STATE_MASK = (
    0b111
    | _GIVEN_TO_MASK
    | _USED_SECOND
    | _HUANGTIAN_MASK
    | _PHASE_USE_MASK
    | _QIANXUN_COST_MASK
    | _RUNWEI_EXTRA
    | _RUNWEI_LAST_GAIN_MASK
    | _RUNWEI_LOST_MASK
    | _ZHIBA_MASK
    | _QINGZHONG_PENDING
)
"""``skill_state`` 里属于**本出牌阶段**的位（A 族的 ``_USED`` / ``_RECOVERED`` /
``_GAVE_ANY`` + 界刘备【仁德】的目标座位位段 + 界华雄【势斩】的"第二次已用"位 +
界顾雍移动版【慎行】的"本阶段发动次数"位段，见 :mod:`sgs.skills.active`）。

:func:`reset_phase_skill_state` 只清这一掩码里的位：M6 票 05 起 ``skill_state`` 还有
**跨阶段**的位（限定技的"整局已用"），整段 ``clear()`` 会让限定技复活。
``tests/test_hero_active.py` 有一条机械检查钉住"掩码 == 上述几段位的并集"。

M6 票 16 起同一个掩码还含**界刘备【仁德】的"本阶段已给过的目标座位"**位
（:data:`_GIVEN_TO_MASK`）：它同样是"本出牌阶段"的作用域——每位角色在本阶段只能被
仁德指定一次，下个出牌阶段重新可给。M6 票 18 起还含**界华雄【势斩】的第二次已用位**
（:data:`_USED_SECOND`）。sp8-luzhi 票 01 起还含**鲁芝【清忠】的"本阶段已发动、
阶段末要交换"**位（:data:`_QINGZHONG_PENDING`）——牌面第二段挂在同一个出牌阶段的阶段末。
"""

_LIMITED_USED = 0b1000
"""**限定技整局已用**位（M6 票 05；§四 L350–L355「限定技：整局游戏中只能发动一次」）。

与 A 族的阶段位同处一个整数字段（票 04 预留的"已用"键位），但**永不**被出牌阶段复位；
随实例键一起：来源消失（``prune_skill_state``）才清，暂时失效不清（``include_suppressed``）。
"""


_AWAKENED = 0b1_0000
"""**觉醒技已觉醒**位（M6 票 06；§四 4.12「觉醒技：满足条件时强制发动，通常为一次性转变」）。

与 A 族的阶段位（``_PHASE_STATE_MASK``）和限定技的"已用"位（``_LIMITED_USED``）同处
一个整数字段、**互不重叠**：出牌阶段复位只清阶段位，觉醒位跨整局保留，只有实例真的
消失（``prune_skill_state``）才随键清掉。
"""


_TURN_USED = 0b10_0000
"""**每回合限一次**的"本回合已用"位（M6 票 08；界夏侯惇【清俭】的第一个消费者）。

作用域 = **一个游戏回合**（不是"自己的出牌阶段"）：清俭可以在**别人的回合**里由"获得牌"
触发，故它不能复用 A 族的阶段位（``_PHASE_STATE_MASK``）——那些位在 ``PHASE_PLAY_START``
就清了。位与其它三段互不重叠；复位走 :func:`reset_turn_skill_state`（引擎的
``_clear_turn_effects`` 统一调用），整局位 / 觉醒位不受影响。
"""


_CONDITION_SATISFIED = 1 << 23
"""**觉醒条件视为已满足**位（shiji-zhi 票 01；神郭嘉【辉逝】的唯一写入者）。

使用者：辉逝的「令其视为满足其一个觉醒技的觉醒条件」——它只**满足条件**，不立即结算：
觉醒技仍要等**自己的时机**（【天翊】= 准备阶段、【勤学】= 准备 / 结束阶段、【潜心】=
造成伤害后……）到来才触发。判据落在 per-instance 的 ``skill_state`` 上（跨回合保留、
出牌阶段复位不清）。位 23 是位段（6..13 仁德 / 15..22 黄天 / 24..31 定乱）之间的孤位。

**读点只在条件函数自己那一半里**（shiji-zhi 票 05 修订）：觉醒技的触发判定拆成「时机」
与「觉醒条件」两段（:func:`~sgs.skills.awakening._awakening_verdict`），只有**条件**那一半
被本位置旁路，「时机」（帧事件的来源是不是持有者本人）恒判。**不能**在
:func:`_matching_hooks` 里整条旁路：那样置位后【天翊】会在**别人**的准备阶段触发、
【潜心】会在**受伤**时触发（用户 2026-11-14 报障）。
"""


def _instance_used_this_turn(state: GameState, instance: SkillInstance) -> bool:
    """``instance`` 的**本回合已用**位（只看位，不解析实例）。"""
    return bool(state.skill_state.get(instance_key(instance), 0) & _TURN_USED)


def _mark_used_this_turn(state: GameState, instance: SkillInstance) -> None:
    """给实例落"本回合已用"位（非"每回合限一次"的技能由调用方自己保证不落）。"""
    key = instance_key(instance)
    state.skill_state[key] = state.skill_state.get(key, 0) | _TURN_USED


def skill_used_this_turn(state: GameState, seat: int, skill_id: str) -> bool:
    """``seat`` 的 ``skill_id`` 本回合是否已经发动过（M6 票 08 的只读面）。

    与 :func:`limited_skill_used` / :func:`awakening_skill_awakened` 同姿态：按存活实例
    （``include_suppressed=True``——失效 ≠ 没用过）读 :data:`_TURN_USED` 位。没有这条
    实例时恒 ``False``。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == skill_id:
            return _instance_used_this_turn(state, instance)
    return False


def mark_skill_used_this_turn(state: GameState, seat: int, skill_id: str) -> None:
    """给 ``seat`` 的 ``skill_id`` 落"本回合已用"位（技能层调用；实例不在则零动作）。"""
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == skill_id:
            _mark_used_this_turn(state, instance)
            return


def reset_turn_skill_state(state: GameState) -> None:
    """清理**本回合**的 per-instance 技能状态（M6 票 08；引擎回合末统一调用）。

    只清 :data:`_TURN_USED` 位（以及同作用域的 :data:`_QIANXUN_EFFECT_MASK` /
    :data:`_QIANXUN_WINDOW`）：整局位（限定技"已用"）与觉醒位保留，"每回合限一次"的技能
    因此每个游戏回合都能重新发动一次。与 :func:`reset_phase_skill_state` 同形（按掩码清、
    键清空即删）。

    **"每回合限一次"的计数主体 = 实例**（用户 2026-11-10 逐字：「激将②和护驾②一样的，每个
    回合，只能触发一次，而非每个盟友每回合各一次」）：两个不同的同势力角色同一回合各触发一次
    同一牌名时，位图只认**第一次**——见 :func:`skill_used_this_turn`。
    """
    for key in list(state.skill_state):
        remaining = state.skill_state[key] & ~(
            _TURN_USED | _QIANXUN_EFFECT_MASK | _QIANXUN_WINDOW
        )
        if remaining:
            state.skill_state[key] = remaining
        else:
            del state.skill_state[key]


# ---------------------------------------------------------------------------
# 「每轮限 X 次」的计数（M6 票 11 的界吕蒙【博图】）
# ---------------------------------------------------------------------------


def round_skill_uses(state: GameState, seat: int, skill_id: str) -> int:
    """``seat`` 的 ``skill_id`` **本轮**已发动几次（M6 票 11 的只读面）。

    与 :func:`skill_used_this_turn` 同姿态：按存活实例（``include_suppressed=True``
    ——失效 ≠ 没用过）取实例键、读 :attr:`~sgs.state.GameState.round_use_counts`。
    没有这条实例时恒 ``0``。**上限 X 不在本函数里**——"每轮限几次"是牌面事实
    （【博图】是"存活角色数且至多 3"，每次发动时重算），由技能自己的 ``available`` 判。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == skill_id:
            return state.round_use_counts.get(instance_key(instance), 0)
    return 0


def mark_round_skill_used(state: GameState, seat: int, skill_id: str) -> None:
    """给 ``seat`` 的 ``skill_id`` 记一次**本轮已发动**（技能层调用；实例不在则零动作）。"""
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == skill_id:
            key = instance_key(instance)
            state.round_use_counts[key] = state.round_use_counts.get(key, 0) + 1
            return


def reset_round_skill_state(state: GameState) -> None:
    """清空**本轮**的每轮次数（M6 票 11；引擎在轮次 +1 时调用，唯一复位点）。

    计数本身就是"本轮"的，故整段清空；**额外回合不经过这里**——这正是"额外回合不会
    刷新每轮限 X 次"的机械保证（见 :meth:`~sgs.engine.Engine._advance_turn`）。
    """
    state.round_use_counts.clear()


def _instance_awakened(state: GameState, instance: SkillInstance) -> bool:
    """``instance`` 的**已觉醒**位是否已落（只看位，不解析实例）。"""
    return bool(state.skill_state.get(instance_key(instance), 0) & _AWAKENED)


def _mark_awakened(state: GameState, instance: SkillInstance) -> None:
    """给**觉醒技**实例落"已觉醒"位（非觉醒技零动作 ⇒ 既有技能不写 ``skill_state``）。"""
    if instance.definition.skill_type is not SkillType.AWAKENING:
        return
    key = instance_key(instance)
    flags = state.skill_state.get(key, 0)
    state.skill_state[key] = (flags | _AWAKENED) & ~_CONDITION_SATISFIED


def _instance_used_once(state: GameState, instance: SkillInstance) -> bool:
    """``instance`` 的**已用**位是否已落（只看位，不解析实例；限定技的读取方专用）。"""
    return bool(state.skill_state.get(instance_key(instance), 0) & _LIMITED_USED)


def _mark_used_once(state: GameState, instance: SkillInstance) -> None:
    """给**限定技**实例落"整局已用"位（非限定技**零动作** ⇒ 既有技能不写 ``skill_state``）。"""
    if instance.definition.skill_type is not SkillType.LIMITED:
        return
    key = instance_key(instance)
    state.skill_state[key] = state.skill_state.get(key, 0) | _LIMITED_USED


def limited_skill_used(state: GameState, seat: int, skill_id: str) -> bool:
    """``seat`` 的 ``skill_id`` 这条**限定技**整局是否已经发动过（M6 票 05 的只读面）。

    判据 = 该 ``(owner, skill_id)`` 的存活实例在 ``skill_state`` 里的 :data:`_LIMITED_USED`
    位。用 ``include_suppressed=True`` 解析：**失效 ≠ 来源消失**，暂时被挡住的限定技照样
    "已经用过"（否则失效恢复后能再发动一次）。没有这条实例 / 不是限定技时恒 ``False``。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == skill_id:
            return _instance_used_once(state, instance)
    return False


def mark_limited_skill_used(state: GameState, seat: int, skill_id: str) -> bool:
    """给 ``seat`` 的 ``skill_id`` 落"整局已用"位（M6 票 05 的**写入面**；M6 票 11 的读面对称）。

    与只读的 :func:`limited_skill_used` 同姿态（``include_suppressed=True`` 解析）：被动侧的
    写入口是 :func:`_dispatch` 里的 :func:`_mark_used_once`（它手上有实例）；**主动侧**没有
    派发环，故由 A 族的提交点经本函数落位（韬·刘备【义起】是第一个限定主动技）。
    没有该实例 / 不是限定技时**零动作**并返回 ``False``（与 :func:`_mark_used_once` 的
    "非限定技零动作"同一条纪律）。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == skill_id:
            if instance.definition.skill_type is not SkillType.LIMITED:
                return False
            _mark_used_once(state, instance)
            return True
    return False


def refresh_limited_skill(state: GameState, seat: int, skill_id: str) -> bool:
    """清掉 ``seat`` 的 ``skill_id`` 这条限定技的"整局已用"位（**昂扬技**的唯一刷新入口）。

    与 :func:`mark_limited_skill_used` 完全对称（shiji-yong-shenmachao 票 03）：

    - 只清 :data:`_LIMITED_USED` 这一位——``_AWAKENED`` / ``_PHASE_STATE_MASK`` /
      ``_TURN_USED`` / 各技能自己的位段**一个都不碰**；剩余位为 0 时删键（与
      :func:`reset_turn_skill_state` 的"键清空即删"同形）；
    - 按存活实例解析（``include_suppressed=True``：**失效 ≠ 没用过**，被挡住的限定技
      照样能被刷新，恢复后从"未用"起算）；
    - 没有该实例 / 不是限定技 / 本来就未用 ⇒ **零动作**并返回 ``False``（与
      :func:`_mark_used_once` 的"非限定技零动作"同一条纪律）；
    - **不发 delta、不进记录流**（``skill_state`` 与 :func:`mark_limited_skill_used`
      同姿态：没有 JSON 读者，回放按同一条技能动作重跑即可重建）；
    - 登记纪律：只在**技能回调**里调用（加载期不调用、不注册任何东西）。

    首个消费者 = 始计篇-勇包·神马超【寂灭】（限定技 + 昂扬：驭雳 ①② 两项都执行过 ⇒
    立刻刷新），见 `src/sgs/skills/hero_shiji_yong.py`。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == skill_id:
            if instance.definition.skill_type is not SkillType.LIMITED:
                return False
            key = instance_key(instance)
            flags = state.skill_state.get(key, 0)
            if not flags & _LIMITED_USED:
                return False
            remaining = flags & ~_LIMITED_USED
            if remaining:
                state.skill_state[key] = remaining
            else:
                del state.skill_state[key]
            return True
    return False


def awakening_skill_awakened(state: GameState, seat: int, skill_id: str) -> bool:
    """``seat`` 的 ``skill_id`` 这条**觉醒技**是否已经觉醒过（M6 票 06 的只读面）。

    判据 = 该 ``(owner, skill_id)`` 的存活实例在 ``skill_state`` 里的
    :data:`_AWAKENED` 位。与 :func:`limited_skill_used` 同姿态：用
    ``include_suppressed=True`` 解析（**失效 ≠ 未觉醒**——暂时被挡住不复活觉醒）；
    没有这条实例 / 不是觉醒技时恒 ``False``。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == skill_id:
            if instance.definition.skill_type is not SkillType.AWAKENING:
                return False
            return _instance_awakened(state, instance)
    return False


def seat_awakened(state: GameState, seat: int) -> bool:
    """``seat`` 是否有**任一觉醒技**已经觉醒过（座位级只读面；homebrew-voice-awakened 票 03）。

    与 :func:`awakening_skill_awakened` 同一份判据（同样的 ``include_suppressed=True`` 解析、
    同样的 :data:`_AWAKENED` 位），只是把"哪条技能"抹掉——表现层问的是"这张武将牌**变过身**
    没有"（阵亡台词按觉醒前 / 觉醒后分声，用户 2026-12-07 签）。**没有觉醒技的武将恒
    ``False``**，故它天然不会把"势力改蜀"之类的效果误当成觉醒。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner != seat:
            continue
        if instance.definition.skill_type is not SkillType.AWAKENING:
            continue
        if _instance_awakened(state, instance):
            return True
    return False


def awakening_condition_satisfied(state: GameState, seat: int, skill_id: str) -> bool:
    """``seat`` 的 ``skill_id`` 这条觉醒技的**条件是否被"视为满足"**（只读面）。

    与 :func:`awakening_skill_awakened` 同姿态（``include_suppressed=True`` 解析）；
    没有这条实例 / 不是觉醒技时恒 ``False``。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == skill_id:
            if instance.definition.skill_type is not SkillType.AWAKENING:
                return False
            return bool(
                state.skill_state.get(instance_key(instance), 0) & _CONDITION_SATISFIED
            )
    return False


def satisfy_awakening_condition(state: GameState, seat: int, skill_id: str) -> bool:
    """把 ``seat`` 的 ``skill_id`` 这条觉醒技的**觉醒条件视为满足**（shiji-zhi 票 01 的写入面）。

    只置位、**不结算**：觉醒技仍要等它自己的时机（用户 2026-11-14 裁定）。已觉醒 / 不是
    觉醒技 / 没有实例时 **零动作**并返回 ``False``。位随实例键存活，:func:`_mark_awakened`
    在真正觉醒时把它清掉；来源消失时 ``prune_skill_state`` 随键清。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == skill_id:
            if instance.definition.skill_type is not SkillType.AWAKENING:
                return False
            key = instance_key(instance)
            flags = state.skill_state.get(key, 0)
            if flags & _AWAKENED:
                return False
            state.skill_state[key] = flags | _CONDITION_SATISFIED
            return True
    return False


def skill_level(state: GameState, seat: int, skill_id: str) -> int:
    """``seat`` 的 ``skill_id`` 这条技能**当前是几级**（bingshi-shi-zhonghui 票 05 的唯一读口）。

    用户 2026-12-06 裁 Q15 = B：「可升级技能有个通用属性“等级”」——等级是**技能**的状态，
    不是技能类型、不是失效、也不是获得；它按**座位 + 全限定技能 id** 存一份
    （:attr:`~sgs.state.Player.skill_levels`），武将牌实例与获得（GRANTED）实例共用同一个键
    （克昌在主公身上是武将牌实例、在非主公身上是获得实例，问的都是"这条技能几级"）。

    **缺键 = 1**：开局不预写等级（``Engine.grant_skill`` 也不写），只有真的升 / 降过才落键；
    非可升级技能因此恒读 1。失效**不**清零（失效 ≠ 失去），失去技能时由
    :meth:`~sgs.engine.Engine._skill_gone` 把键弹掉。

    读口**只此一处**：技能回调写 ``host.skill_level(seat, skill_id)``（引擎侧转发）、投影与
    测试直接调本函数。写口另一处（``Engine.upgrade_skill`` / ``downgrade_skill``）是唯一
    写入面；技能回调**不得**直接改 ``Player.skill_levels``。
    """
    return int(state.player(seat).skill_levels.get(skill_id, 1))


def same_kingdom(state: GameState, a: int, b: int) -> bool:
    """``a`` 与 ``b`` 是不是**同一势力**（票 09 §要做什么 1 的只读小工具）。

    势力作用域**不建字段**：一切"其他同势力角色"都落成"回调自己比座位"——回调拿
    ``ctx.owner``（技能持有者）/ ``ctx.subject``（本次决策者）或 ``frame.data["source"]``
    （事件来源）来调本函数。判据 = 两侧的 ``Player.kingdom`` 都已发牌（非 ``None``）**且相等**；
    无武将模式（势力未知）恒 ``False``，故 M2 的记录流一条不变。

    "其他"由调用方写 ``a != b``：本函数只回答"势力相同"，不替调用方决定作用域
    （【黄天】式注入里持有者可能自己也在候选面上）。``same_kingdom(state, s, s)``
    对**有势力**的座位是 ``True``。
    """
    left = state.player(a).kingdom
    right = state.player(b).kingdom
    return left is not None and left is right


def prune_card_tags(state: GameState) -> list[tuple[int, object]]:
    """清理**来源实例已消失**的牌标签（M6 票 09；D12 的第四项声明）。

    判据 = 标签类型声明 ``disappears_with_source`` ∧ 它的来源实例
    ``(owner, skill_id)`` 不在 :func:`resolve_instances` 的结果里。

    **"失效"也算来源消失**：:func:`resolve_instances` 默认扣掉被失效谓词挡住的实例，
    故失效【洛神】时标签一并清除、计数立刻恢复（票 09 的验收）。这与
    :func:`prune_skill_state` 的"暂时失效不算来源消失"**方向相反**，因为两者问的不是
    同一件事：per-instance 状态（"限定技已用"）在失效恢复后必须还在；而标签是连续型
    效果的产物，来源查不到就不再成立。

    没有声明 ``disappears_with_source`` 的类型（遗珠式"到被使用 / 打出为止"）不在这里被
    清：它的到期由自己的清除触发（:meth:`~sgs.engine.Engine.clear_card_tags`）回答。

    没有标签时**零动作**（先短路再看实例）：这个方法随每次牌移动都会跑，常规局里
    ``card_tags`` 恒空，前缀守卫让"没标签"的路径不付第二次 ``resolve_instances``。

    返回值 = 被清掉的 ``(card_id, CardTag)`` 列表（按清除顺序）：调用方（引擎）据此在
    记录流里落 ``tag_remove``（M6 票 20）。纯状态函数仍不碰记录流。
    """
    if not state.card_tags:
        return []
    live = {
        (instance.owner, instance.skill_id)
        for instance in resolve_instances(state)
    }
    removed: list[tuple[int, object]] = []
    for card_id in list(state.card_tags):
        tags = state.card_tags[card_id]
        gone = tuple(
            tag
            for tag in tags
            if card_tag_spec(tag.tag_type).disappears_with_source
            and (tag.owner, tag.skill_id) not in live
        )
        if not gone:
            continue
        kept = tuple(tag for tag in tags if tag not in gone)
        if kept:
            state.card_tags[card_id] = kept
        else:
            del state.card_tags[card_id]
        removed.extend((card_id, tag) for tag in gone)
    return removed


def prune_skill_state(state: GameState) -> None:
    """清理**来源已消失**的 per-instance 状态（票 07 §6 的"随 source 清理"）。

    ``include_suppressed=True``：暂时失效的实例**仍算活着**（M6 票 04）——把它的
    ``skill_state`` 一起清掉，会让"失效恢复后限定技又能再发动一次"。这里只清
    "实例真的没了"（载体消失 / 已失去）的那些键。

    **附随技能两档的分野**（bingshi-shi-lusu 票 01）正是靠这一条兑现：A 被**无效**时 B 在
    ``include_suppressed=True`` 里仍产出（带 ``source_suppressed``）⇒ B 的状态保留；A 被
    **失去** / 记录到期后 B 连 ``include_suppressed=True`` 都不产出 ⇒ B 的状态在这里清掉。
    故"失效保留、失去清掉"是同一个谓词的两种结果，不需要第二条判据。
    """
    live = {
        instance_key(instance)
        for instance in resolve_instances(state, include_suppressed=True)
    }
    for key in list(state.skill_state):
        if key not in live:
            del state.skill_state[key]


def reset_phase_skill_state(state: GameState) -> None:
    """清理**本出牌阶段**的 per-instance 技能状态（票 04 §要做什么 2；M6 票 05 收窄）。

    与"座位自己的 ``TURN_START`` 清空 ``card_use_counts``"同一重置口径（票 07 §6），
    只是节拍落在 ``PHASE_PLAY_START``。票 04 时 ``skill_state`` 的**唯一写入者**是 A 族
    "出牌阶段限一次"（含【仁德】"首次达两张"）的计数，故整段 ``clear()`` 就是复位；
    M6 票 05 起同一个字段里还有**跨阶段**的位（限定技的"整局已用"，:data:`_LIMITED_USED`），
    整段清空会让【替身】下一回合又能发动一次。故这里改成**按作用域掩码**清：
    只清 :data:`_PHASE_STATE_MASK` 里的阶段位，其余位（以及只剩这些位的键）保留。
    """
    for key in list(state.skill_state):
        remaining = state.skill_state[key] & ~_PHASE_STATE_MASK
        if remaining:
            state.skill_state[key] = remaining
        else:
            del state.skill_state[key]


def is_equipped(state: GameState, seat: int, slot: SlotKind) -> bool:
    """``seat`` **已装备** ``slot`` 吗：实体装备 ∪ 虚拟授予（票 07 §6 / 票 30）。

    实体侧读装备区里的牌面槽位；虚拟侧读授予技能的 ``virtual_slot``。两者并集，
    故 M3 的【八阵】类"视为装备"能与实体装备共存判定，而虚拟装备不占牌守恒。
    """
    for card_id in state.player(seat).equip:
        if state.card(card_id).slot is slot:
            return True
    for grant in state.player(seat).virtual_equipment:
        definition = CATALOG.get(grant)
        if definition is not None and definition.virtual_slot is slot:
            return True
    return False


# ---------------------------------------------------------------------------
# 派发：钩子 / 接缝 / 发动询问（票 07 §1 / 票 19 §5·§8）
# ---------------------------------------------------------------------------


MATCH_OWNER_KEY = "hook_owner"
"""帧私有槽名：**条件求值期**当前实例的持有者（票 14 §2）。

``Hook.condition(host, frame)`` 拿不到实例，而条件又必须能按"谁的牌动了"过滤
（【连营】/【枭姬】的"**你**失去…"）——故 :func:`_matching_hooks` 在求值前把持有者写进
这个槽。它与 :data:`skill_owner`（**回调执行期**才写）分开，是为了不改变既有条件的
求值时机；票 13 起所有"关于我"的条件（【反馈】【流离】【连营】【枭姬】…）都读这个槽
自校持有者，表驱动机械检查见 ``tests/test_hero_catalog.py`` §⑤。
"""


SKILL_SOURCE_OWNER_KEY = "skill_source_owner"
"""帧私有槽名：**附随技能的来源持有者**（bingshi-shi-lusu 票 01）。

回调执行期由 :func:`_enter_skill_keys` 与 ``skill_owner`` 同时写、同时还原：

- 普通实例（含同座位派生）⇒ 与 ``skill_owner`` **相同**（缺省口径，既有技能零变化）；
- 附随技能（``SkillSource.source_owner`` 非空）⇒ **来源技能 A 的持有者**，而
  ``skill_owner`` 仍是 B 的接收者。

效果文本里的"你"永远指 A 的持有者（票面 §0），故附随技能的 handler 若需要"效果归谁"，
读本槽而不是 ``skill_owner``。它是帧私有数据：不进记录流、不影响 47 条金录像。
"""


RECOVERED_AMOUNT_KEY = "recovered_amount"
"""帧私有槽名：**这次回复实际回复了多少点**（sp1-sunshangxiang-maliang 票 02；【良助】）。

`RECOVER` 帧的 ``amount`` 是**请求量**（`recover_amount` 链算出的值），写进体力时被体力上限
夹住 ⇒ 满体力时"回复事件"实际回复 **0 点**（§4.15 L426 逐字"满体力时不回复"；既有先例 =
【狂骨】的"满体力时不压帧"）。「回复体力后」类技能（【良助】）要判"真的回复过"就必须知道
**实际量**，而写入点（:func:`sgs.engine.steps.recover_value`）是唯一能算出它的一处 ⇒ 在那里
记进帧私有。帧私有数据**不进记录流**、也不改任何既有读者 ⇒ 47 条金录像逐字节不变。
"""


ASK_SEAT_KEY = "asking_seat"
"""帧私有槽名：**这一问是问谁的**（feng-yujin 票 02；共享技的"每名角色"）。

与 :data:`MATCH_OWNER_KEY` 正交：后者是"这条技能实例归谁"（共享技恒是持有者，如于禁），
本键是"这一轮派发正在问哪个座位"（共享技 = 每个存活座位各问一次）。派发环在求值条件前
按座位环写它，共享技的条件 / 回调据此判"这个座位还能不能发动"（是否已用过、X 够不够）。
非共享技不读它 ⇒ 既有技能零变化；帧私有数据不进记录流。
"""

MATCH_ACTOR_KEY = "hook_actor"
"""帧私有槽名：**条件求值期这一次派发的对象**（`06`（§5「程序化约定与偏离一手」）韬·刘备行）。

逐目标的时机（``USE_BECOME_TARGET`` 这类"时机外层、目标内层"的派发）每次只服务**一个**
目标，而 ``Hook.condition(host, frame)`` 拿不到派发参数 —— 帧上只有**整份** ``targets``，
读不出"这一次是谁"。故 :meth:`~sgs.engine.Engine.emit_frame_timing` 在派发前把本次
``actor`` 写进这个槽、派发后还原（与 ``_DISPATCH_SCOPE`` 同姿态）。

它与 :data:`MATCH_OWNER_KEY` 是两条正交的事实（"我是谁" vs "这一次落在谁身上"），
与 :data:`skill_owner`（回调执行期才写）同理分开。不读它的技能因此零行为变化；帧私有
数据不进记录流，既有基准逐字节不受影响。
"""


SUSPENDED_SKILL_KEY = "suspended_skill"
"""帧私有槽名：**挂起中**的「失去牌后」派发属于哪条技能（bingshi-jie 票 01 的加法）。

`RUNNING_SKILL_KEY` 在派发**返回**时会被 `move_in_frame` 还原成"进入前的事实"（那是移动
重入判据的一部分，不能留），于是钩子在挂起期间发出的手写询问**读不到**"这是哪条技能在
问"——投影只能退到通用文案（【武翊】④ 的「将手牌数调整为4张」退成「从选择面里选择要交出
的牌」，用户 2026-11-18 实机报障）。故挂起时另存一份到这个键上：它只服务"这一问归谁"的
读取方（`sgs_web.projection._skill_of_query`），派发完成时清掉。
"""

RUNNING_SKILL_KEY = "running_skill"
"""帧私有槽名：**正在执行**的钩子 / 接缝所属技能 id（code-review 复核）。

帧私有数据不进记录流，故对既有基准逐字节无影响。它服务的是"移动的重入判据"：
同一帧里两个不同提供者可以发出**参数逐字段相同**的移动（多点伤害里【遗计】把一张牌
交给郭嘉、【反馈】又拿郭嘉那张——同一张牌、同一个目标区、同一帧内序号），此时唯一能
区分"同一次移动的重入"与"另一次移动"的就是**是哪个技能在跑**。派发环在调每个 handler
前写它，重入时同一个 handler 会写回同一个值，故它是稳定的重入坐标。
"""


SKILL_JUDGMENT_CARD_KEY = "skill_judgment_card"
"""帧私有槽名：技能触发的一次判定**结算后**，那张判定牌本身回写进发起帧（M6 票 01）。

引擎一直把判定结果回写成 ``skill_result``（红 = 成功，供【八卦阵】/【铁骑】读）；
【刚烈】的"不为红桃"需要**花色**（方块是红色但不终止），布尔读不出来，故同一次回写
再带上判定牌。帧私有数据不进记录流，既有基准逐字节不受影响；读它的技能用后即弹掉，
避免随 ``dict(frame.data)`` 流进子帧被别的窗口误读。
"""


JUDGE_TERMINATED_KEY = "judge_terminated"
"""帧私有槽名：**这次判定已被终止**（皇甫嵩票 02；写入口 = ``Engine.terminate_judgment``）。

它落在**判定帧**（``judge_after_effect`` / 后果 op 的守门）与**发起帧**（技能侧的收尾分支）
两处。技能读 :func:`judgment_terminated` 而不是直接读键：终止后「判定牌回写」
（:data:`SKILL_JUDGMENT_CARD_KEY` / ``skill_result``）**根本不发生**，只看"有没有判定牌"
会把终止读成"没判出东西"（【慧识】会接着问一条零张牌的"是否把所有生效的判定牌交给一名
角色"）。
"""


JUDGE_INITIATOR_KEY = "_judge_initiator_frame"
"""帧私有槽名：判定帧里**发起这次判定的那条帧本身**（shan-dengai 票 01 的框架票）。

为什么要有它：判定的后果（``skill_result`` / :data:`SKILL_JUDGMENT_CARD_KEY` /
``judge_terminated``）要写回**发起帧的帧私有数据**，而
:meth:`~sgs.engine.Engine._judgment_initiator` 原来只有两条找法——栈上按 ``frame_id``、
``_turn_data`` 里按 ``frame_id + RUNNING_SKILL_KEY``。**第三类发起帧两条都覆盖不到**：
``MOVE_AFTER`` 钩子先问「是否发动」而挂起后，续跑用的是一条 ``frame_id = 0``、
既不压栈也不进 ``_turn_data`` 的临时帧（``Engine._resume_frame``，坐标是冻结基准，
不能给它真 id）。故 `open_skill_judgment` 在这里留一份**直引**，收尾时前两条都找不到才用它。

纪律：**帧私有**（不进记录流 / 不进快照 / 不进解析缓存键）；只在 JUDGE 帧上出现，
键名以 ``_`` 开头（与 ``_pending_move_timing`` 一类"引擎内部槽"同档）。
"""


def judgment_terminated(frame: Any) -> bool:
    """本帧发起的判定是否被终止（终止 ⇒ 不读结果、直接收尾）。

    读点只有"发起帧"一侧：判定帧自己的终止位由引擎的判定步骤消费，技能拿不到判定帧。
    """
    return bool(frame.data.get(JUDGE_TERMINATED_KEY))


STATE_CHANGE_KEY = "state_change"
"""帧私有槽名：本次 ``STATE_FLIPPED`` / ``STATE_CHAINED`` 事件的**载荷**（chenqun-guyong 票 03）。

载荷 = **写入口发的那条 delta 本身**（:class:`~sgs.state.FlippedChangeDelta` /
:class:`~sgs.state.ChainedChangeDelta`：``seat`` + 写进去的**新值**）。与
``MOVE_EVENT_KEY``（"失去牌后"的载荷）同姿态：帧私有数据不进记录流，钩子只读它、不读
"派发那一刻的当前状态"——派发是**惰性且延后**的（写入口排队、下一条 ``_step`` 的开头
才用一条不压栈的临时帧派发），同一 ``_step`` 里可以连着发生两次变化，读当前状态会读到
后一次的值。
"""

StateChange: TypeAlias = ChainedChangeDelta | FlippedChangeDelta
"""一次状态位变化事件的载荷：两个写入口各自的那条 delta（**恰有**这两个成员）。"""


def state_change(frame: Any) -> StateChange | None:
    """当前帧上的状态位事件载荷；不在 ``STATE_FLIPPED`` / ``STATE_CHAINED`` 派发中时是 ``None``。

    钩子用 ``isinstance`` 分出是哪一边（``FlippedChangeDelta`` / ``ChainedChangeDelta``），
    座位与**新值**都从载荷读，不从 ``state`` 现算（见 :data:`STATE_CHANGE_KEY`）。
    """
    return frame.data.get(STATE_CHANGE_KEY)


def _matching_hooks(instance: SkillInstance, timing: Timing, host: Any, frame: Frame) -> tuple[Hook, ...]:
    """本实例在 ``timing`` 上**条件成立**的钩子（条件缺省 = 恒成立；票 07 的 ``condition``）。

    ``per_point``（票 05）在这里过滤"逐点"触发次数：``False`` 的钩子只在伤害帧的**第一轮**
    有机会（:func:`damage_point_index` 为 0），``True`` 的每一轮都有机会。

    求值前把 ``instance.owner`` 写进 :data:`MATCH_OWNER_KEY`（票 14 §2）：条件据此判
    "失去牌的是不是持有者本人"，而 ``skill_owner`` 的写入时机（回调前）保持不变。

    **觉醒技的「视为满足条件」不在这一层做**（shiji-zhi 票 05 修订）：条件函数自己拆成
    「时机」（恒判，见 :func:`~sgs.skills.awakening._awakening_verdict`）与「觉醒条件」
    （可被 :data:`_CONDITION_SATISFIED` 旁路）两段。整条旁路的代价是时机一起被跳过——
    辉逝置位后【天翊】会在别人准备阶段触发、【潜心】会在受伤时触发。
    """
    frame.data[MATCH_OWNER_KEY] = instance.owner
    return tuple(
        hook
        for hook in instance.definition.hooks
        if hook.timing is timing
        and (hook.per_point or damage_point_index(frame) == 0)
        and (hook.condition is None or hook.condition(host, frame))
    )


def _matching_seams(
    instance: SkillInstance, kind: SeamKind, host: Any, frame: Frame
) -> tuple[Seam, ...]:
    """本实例在 ``kind`` 上**条件成立**的接缝（与 :func:`_matching_hooks` 同姿态）。

    求值前写 :data:`MATCH_OWNER_KEY`（bingshi-qi-dengai 票 02 的 ``Seam.condition``）；
    既有接缝无 condition ⇒ 行为逐字不变。
    """
    frame.data[MATCH_OWNER_KEY] = instance.owner
    return tuple(
        seam
        for seam in instance.definition.seams
        if seam.kind is kind
        and (seam.condition is None or seam.condition(host, frame))
    )


def _instances_for(
    state: GameState, extra_instances: tuple[SkillInstance, ...]
) -> tuple[SkillInstance, ...]:
    """本次派发的实例集合 = 存活实例 ∪ **这一次的临时实例**（M5-05a）。

    临时实例是"刚刚失去的装备"（:func:`~sgs.skills.move_after.lost_equipment_instances`）：
    它们已经不在装备区、故不在 :func:`resolve_instances` 的集合里，但这一次 ``MOVE_AFTER``
    仍要替它们派发。同一 ``(owner, skill_id)`` 以存活实例为准（临时实例不重复派发）。身份
    门控对临时实例同样生效（与 :func:`resolve_instances` 同一条判据；判据只认**武将牌载体**，
    而临时实例都是失去的装备 ⇒ 不拦）。

    **本函数只做并集**：链序（先逐角色、角色内部再按优先级）由 :func:`_chain_order` 在
    派发环里落**唯一一次**——这里再排一遍就成了第二份判据。
    """
    instances = list(resolve_instances(state))
    if not extra_instances:
        return tuple(instances)
    seen = {(instance.owner, instance.skill_id) for instance in instances}
    for instance in extra_instances:
        if _identity_gates_out(
            instance.definition, state.player(instance.owner).identity, instance.source
        ):
            continue
        key = (instance.owner, instance.skill_id)
        if key in seen:
            continue
        seen.add(key)
        instances.append(instance)
    return tuple(instances)


def _chain_order(
    state: GameState, instances: tuple[SkillInstance, ...]
) -> tuple[SkillInstance, ...]:
    """本次派发的**链序**——全项目唯一一处实现（§4.16 两级顺序；票 05）。

    规则原文（`三国杀详细规则.txt` §4.16「同一时机涉及多个角色时的两级顺序」）：**先逐
    角色**——从当前回合角色开始、按逆时针方向，对每一名角色处理完这个时机，再轮到下一名
    角色；**同一角色内部**若有多个技能 / 效果，再按「武将技能 > 装备技能 > 使用牌」选一条
    结算（mo-realm 票 01 起这一档把标记 / 牌标签 / 遗物 / 引擎效果并进武将档，
    见 :func:`~sgs.effects.activation_tier_of`）。两级**不可互换**：不是"先按优先级把不同
    角色的技能排成一队"。

    故键 = ``(座位环名次, activation_tier, skill_id, owner)``（档读 :attr:`SkillDef.activation_tier`
    ——**载体激活档** :func:`~sgs.effects.activation_tier_of`，或被 ``dispatch_tier`` 显式覆盖；
    mo-realm 票 01 起标记 / 牌标签 / 遗物 / 引擎效果与武将技能同档）：座位环名次读
    :func:`~sgs.state.seats_from`（座位环的唯一真源，与 :func:`~sgs.state.order_targets`
    同一读法），后三段是**同一角色内部**的原全序——第一段只在跨角色时起作用，后三段只在
    角色内部起作用，互不越权。不在存活环上的座位（死亡时技能窗口里的死者）排在环上座位
    之后、段内仍按角色内部全序，故对任何输入都是确定的全序。

    **为什么链序落在这里、而不是 :func:`resolve_instances` 的排序键上**：解析入口带内容键
    缓存，把 ``state.turn_seat`` 拉进解析就得同步加一位键（否则两个只差回合座位的局面会
    共用一条缓存）；而解析结果的消费者里只有**派发**要这条判据（``timing_hooks_present``、
    失效 / 状态清理、修饰器链都按集合或座位内部次序读）。链序在真正消费它的地方
    （:func:`_dispatch`）落一次，判据仍只有**一处实现**。
    """
    ring = seats_from(state, state.turn_seat, len(state.players))
    rank = {seat: index for index, seat in enumerate(ring)}
    return tuple(
        sorted(
            instances,
            key=lambda item: (
                rank.get(item.owner, len(rank)),
                int(item.definition.activation_tier),
                item.skill_id,
                item.owner,
            ),
        )
    )


PASS_STATE_KEY = "skill_pass"
"""帧私有：同一时机激活结算的**轮次游标**（票 01 §6），键 = ``(timing.value, key, 层号)``。

每一项是本座位这一趟的进度：``pass_seat``（座位环下标）、``pass_ring``（**开环那一刻定格的
座位环**——``pass_seat`` 是它的下标；续跑不重算，否则中途死人会让下标漂移 / 越界，见
:func:`_dispatch`）、``pass_round``（本座位已结算的
轮数，答案缓存键的一段）、``pass_used``（本座位已跑过的技能 id）、``pass_phase``
（``start`` / ``forced`` / ``ask`` / ``run`` / ``mandatory``）、``pass_forced``
（本轮静默跑的段：簿记 / 纯表现 / 单条强制）、``pass_forced_at``（跑到第几条）、
``pass_optional``（本轮的**一张面**：同一时点的全部候选，票 07；``None`` = 问之前要按活
状态重估）、``pass_chosen``（本轮选中的那一条）、``pass_terminated``（R5 收口）
与 ``pass_mandatory``（``Pass`` 之后还要跑的**混合实例强制项**，每项 = ``(候选, 只跑强制项)``）/
``pass_mandatory_at``（跑到第几条）/ ``pass_mandatory_next``（跑完之后回 ``"start"``）。

**为什么必须住帧私有**：挂起重入时派发环从头再跑，进度只能由帧里的**显式**游标表达；
靠"重新算候选集合"隐式表达会在效果结算后答错轮（票 01 §6）。帧私有 ⇒ 不进记录流，
既有基准的字节不受影响；`dict(frame.data)` 的续跑副本共享同一个 dict 对象，故游标跟着
续跑帧一起走。

**为什么键里有"层号"**：同键派发可以**嵌套**——`MOVE_AFTER` 的键对整帧恒为
``"MOVE_AFTER"``，而钩子的效果（摸牌 / 搬牌）会就地再压一次同键派发。嵌套的那一趟是
**新的一次时机实例**（新的事件载荷），不能续跑外层游标（否则外层的 ``pass_chosen``
会被再跑一遍 → 无限递归）。层号 = 进入时栈上同键派发的个数，见 :data:`PASS_ACTIVE_KEY`。
"""

PASS_ACTIVE_KEY = "_skill_pass_active"
"""帧私有：**当前同步调用栈上**的 pass 身份（元组，最内层在末尾）。

``"stay"`` 会展开 Python 调用栈，故这个标记必须随 ``finally`` 一起弹出 / 下次重入再压：
它表达的是"此刻**正在跑**哪几趟 pass"，不是"这个帧上有过哪些 pass"。续跑帧
（`dict(frame.data)` 的副本）在建立那一刻继承这份栈，于是嵌套挂起的那一趟仍能按同一个
层号续跑（见 :func:`_pass_scope` / :func:`_current_pass_scope`）。
"""


def _pass_id(timing: Timing, key: str) -> tuple[str, str]:
    """一次派发的 pass 身份：``(时机, 派发键)``（层号在 :func:`_pass_scope` 里加）。"""
    return (timing.value, key)


def _pass_scope(frame: Frame, timing: Timing, key: str) -> tuple[str, str, int]:
    """**进入**一趟 pass 的作用域：同键嵌套按"栈上已有几层"编号。

    调用方必须在退出（含 ``"stay"``）时把 :data:`PASS_ACTIVE_KEY` 弹回去——见
    :func:`_dispatch` 的 ``finally``。
    """
    pass_id = _pass_id(timing, key)
    active = frame.data.get(PASS_ACTIVE_KEY) or ()
    scope = (*pass_id, active.count(pass_id))
    frame.data[PASS_ACTIVE_KEY] = (*active, pass_id)
    return scope


def _leave_pass_scope(frame: Frame) -> None:
    """退出当前 pass（``finally`` 里调）：只弹自己那一层。"""
    active = frame.data.get(PASS_ACTIVE_KEY) or ()
    if not active:
        return
    remaining = active[:-1]
    if remaining:
        frame.data[PASS_ACTIVE_KEY] = remaining
    else:
        frame.data.pop(PASS_ACTIVE_KEY, None)


def _current_pass_scope(
    frame: Frame, timing: Timing, key: str
) -> tuple[str, str, int]:
    """**正在跑**的那一趟 pass 的作用域（效果体调 :func:`terminate_activation_pass` 用）。

    效果体在派发环里跑，故栈上最内层的同键身份就是它自己那一趟；没在 pass 里调
    （栈上没有同键身份）时退回第 0 层——那是"这一帧上还没有 pass"的默认槽。
    """
    pass_id = _pass_id(timing, key)
    active = frame.data.get(PASS_ACTIVE_KEY) or ()
    return (*pass_id, max(active.count(pass_id) - 1, 0))


def _new_pass_state() -> dict[str, Any]:
    """一趟 pass 的初始游标：从座位环第 0 席、第 0 轮、最小档（``HERO`` = 0）起算。

    ``pass_floor`` = **已处理完的档**：本轮的面只铺"最小档 ≥ floor"里最小的那一档（用户
    2026-12-12 的"按档切面"）；一档处理完 / 全部放弃后抬到下一档：**只增不减**（档序只往前走，优先级只降不升）。
    """
    return {
        "pass_seat": 0,
        "pass_ring": None,
        "pass_round": 0,
        "pass_used": (),
        "pass_floor": 0,
        "pass_phase": "start",
        "pass_forced": (),
        "pass_forced_at": 0,
        "pass_optional": None,
        "pass_allow_pass": None,
        "pass_queue_face": False,
        "pass_chosen": None,
        "pass_terminated": False,
        "pass_mandatory": (),
        "pass_mandatory_at": 0,
        "pass_mandatory_next": "seat",
        # 本趟已经**在事件时点公告过**的纯表现段 ``(owner, skill_id)``（``MOVE_AFTER``
        # 的 `_announce_display_only`）：挂起续跑会重入同一趟 pass，靠它不公告第二遍。
        "pass_display_only": [],
    }


def _pass_state(frame: Frame, scope: tuple[str, str, int]) -> dict[str, Any]:
    """取（必要时建）本趟 pass 的游标。"""
    states = frame.data.setdefault(PASS_STATE_KEY, {})
    state = states.get(scope)
    if state is None:
        state = _new_pass_state()
        states[scope] = state
    return state


def _close_pass(frame: Frame, scope: tuple[str, str, int]) -> None:
    """本趟 pass 结束：清掉游标（`floor` 的"本 pass 结束即清"就落在这里）。"""
    states = frame.data.get(PASS_STATE_KEY)
    if states is None:
        return
    states.pop(scope, None)
    if not states:
        frame.data.pop(PASS_STATE_KEY, None)


def _pass_next_seat(state: dict[str, Any]) -> None:
    """本座位这个时机处理完：座位游标 +1，轮次 / 档 / 已用**对下一座位**重新起算。"""
    state["pass_seat"] += 1
    state["pass_round"] = 0
    state["pass_used"] = ()
    state["pass_floor"] = 0
    state["pass_phase"] = "start"
    state["pass_forced"] = ()
    state["pass_forced_at"] = 0
    state["pass_optional"] = None
    state["pass_allow_pass"] = None
    state["pass_chosen"] = None
    state["pass_mandatory"] = ()
    state["pass_mandatory_at"] = 0
    state["pass_mandatory_next"] = "seat"


def terminate_activation_pass(frame: Frame, *, timing: Timing, key: str) -> None:
    """R5 **终止即收口**的显式出口（票 01 §4-7）：先发动者的效果终止此时机 ⇒ 其余作废。

    效果体（钩子回调 / 流水线 effect）在**自己的**时机实例里调用它：本座位 / 本时机剩下的
    候选（含还没轮到的强制段）一概不再发动，派发环在下一个边界直接收口。规则出处 =
    补充一手 §2.1.2.2(2) 的注意条（"先发动者的效果若终止此时机，其余候选作废"）。

    本票只给判据位（暂不接任何技能）：调用方把**派发键**原样给出——``dispatch_timing``
    的键是 ``timing.value``（逐点时机带 ``":<点>"`` 后缀）、``dispatch_seam`` 的键是
    ``"seam:<kind>"``。效果体知道自己在哪个时机实例里，故不在这里猜；同键嵌套时按
    "正在跑的那一层"记账（:func:`_current_pass_scope`）。
    """
    _pass_state(frame, _current_pass_scope(frame, timing, key))[
        "pass_terminated"
    ] = True


def _candidate_announces(
    items: tuple[Any, ...], state: GameState, frame: Frame
) -> bool:
    """这批匹配项里**任一条**钩子声明了"这次要公告"（票 06 / R5-③）。

    取值 = :attr:`Hook.announce`：``True`` / ``False``，或 ``(state, frame) -> bool`` 谓词。
    谓词在这一刻（候选生成、条件刚判过）求值一次，读的正是派发这一条钩子的帧；它只许
    **只读**——不写状态、不落记录（公告本身由引擎的发动缓冲承担，不进记录流）。

    帧内接缝（:class:`Seam`）没有这一位 ⇒ ``getattr`` 缺省 ``False``（接缝没有"候选级"公告）。
    """
    for item in items:
        declared = getattr(item, "announce", False)
        if callable(declared):
            if declared(state, frame):
                return True
        elif declared:
            return True
    return False


def _activation_candidates(
    host: Any,
    frame: Frame,
    match: Any,
    *,
    seat: int,
    extra_instances: tuple[SkillInstance, ...],
    floor: int,
    used: tuple[str, ...],
) -> tuple[ActivationCandidate, ...]:
    """本座位这一刻的全部候选（票 01 §4-2）：条件成立、付得起、且过闸门的那些。

    **每轮重解析**（Q5=A）：调用方每轮都重新调 :func:`_instances_for`，故时机中途
    ``grant_skill`` 得到的新实例本轮即可发动。闸门（:func:`~sgs.effects.activation_allowed`）
    与候选生成口共用同一份判据——不升档（档 < ``floor`` 的不进面）+ 每技能一次（``used``
    记过的不进面）。

    座位环与角色内部的档 / 次序复用 :func:`_chain_order` 的同一份判据：这里只按座位过滤，
    不另排一遍。
    """
    found: list[ActivationCandidate] = []
    for instance in _chain_order(host.state, _instances_for(host.state, extra_instances)):
        shared = instance.definition.shared
        if instance.owner != seat and not shared:
            continue
        if shared:
            # 共享技（feng-yujin 票 02）：每个座位都可能被问一次 ⇒ 把"这一问是问谁的"写进
            # 帧私有槽，条件 / 回调据此按座位判；非共享技不写（既有技能零变化）。
            frame.data[ASK_SEAT_KEY] = seat
        items = match(instance)
        if not items:
            continue
        # **按主体展开**（票 06）：声明了 :attr:`Hook.subjects` 的钩子按每个角色各产出
        # 一份触发项（弘援②）；其余钩子产出一份无主体的触发项。展开后的数量决定
        # "这一次事件里有几个触发实例"——同一技能的多条子句仍住在**同一条候选**里，
        # 按声明序依次跑（用户 2026-12-13 的范例）。
        expanded: list[TriggerItem] = []
        for item in items:
            subjects_fn = getattr(item, "subjects", None)
            if subjects_fn is None:
                expanded.append(TriggerItem(item=item))
                continue
            for uid in subjects_fn(host, frame):
                expanded.append(TriggerItem(item=item, subject=int(uid)))
        if not expanded:
            continue
        items = tuple(expanded)
        limited = instance.definition.skill_type is SkillType.LIMITED
        awakening = instance.definition.skill_type is SkillType.AWAKENING
        if limited and _instance_used_once(host.state, instance):
            # 限定技**整局一次**（§四 L350–L355）：已用 ⇒ 不再产出候选、不再发"是否发动"
            # 询问、不进记录流的询问视角。判定放在"有东西可派发"之后，故普通技能的
            # 每一条派发路径一字不改；"整局已用"与 locked / 非锁定正交（这条门在提问之前）。
            continue
        if awakening and _instance_awakened(host.state, instance):
            # 觉醒技是**一次性转变**：已觉醒 ⇒ 不再派发（与限定技的"已用"同一位置）。
            continue
        if not activation_allowed(
            instance.skill_id,
            int(instance.definition.activation_tier),
            floor=floor,
            used=used,
        ):
            continue
        # ``available`` 是"这一刻这条技能成不成立"（阶段 / 回合归属、代价够不够），
        # 与"要不要问"是两条正交的轴：锁定技 / 觉醒技不问，但**同样要过这一道门**。
        # 缺了它，界【英姿】这类锁定阶段技会在别人的摸牌阶段替自己摸牌。
        plan = activation_plan(host.state, frame, instance)
        if not plan.available:
            continue
        if shared and plan.actor is None:
            # 共享技的应答者 = 座位环上的这个座位（不是实例持有者）。
            plan = replace(plan, actor=seat)
        # 「要不要问」有两层（票 04）：整条技能的 `locked` / 觉醒技，与**逐条钩子**的
        # `Hook.forced`。后者服务"一条非锁定技里既有可选段、又有强制段"——强制段不问，
        # 但它仍然随实例失效而停摆（`forced` 不进 :func:`_skill_is_suppressed`）。
        forced = all(
            instance.definition.locked
            or awakening
            or bool(getattr(item, "forced", False))
            for item in items
        )
        found.append(
            ActivationCandidate(
                instance=instance,
                plan=plan,
                items=tuple(items),
                forced=forced,
                announce=_candidate_announces(tuple(items), host.state, frame),
            )
        )
    return tuple(found)


def _run_items(
    host: Any,
    frame: Frame,
    candidate: ActivationCandidate,
    items: tuple[Any, ...],
    timing: Timing,
    key: str,
) -> Control:
    """跑一个候选里的**这些项**：``"stay"`` = 还在跑，``None`` = 全跑完。

    :func:`_run_candidate`（整条候选）与 ``Pass`` 之后的混合实例（只跑强制项）共用这一份
    重入口径：挂起重入时从头重跑同一批项，各 item 的 runner 自己按帧私有游标续跑。
    """
    for item in items:
        # ``MATCH_OWNER_KEY`` 是"这次派发落在谁身上"：候选是**批量**求值条件的，游标最后
        # 停在别的实例上，故跑之前必须按本候选重写一次（条件 / 回调都读它自校持有者）。
        frame.data[MATCH_OWNER_KEY] = candidate.instance.owner
        # **主体**（票 06）：按主体展开的钩子跑之前写下"这一次是谁"，跑完还原——
        # 同一条链里 ① 无主体、② 按主体各跑一遍，效果只读这一格。
        # 每一项都**显式**写：挂起续跑会从头重跑整批项，若只在"有主体"时写，续跑里
        # 无主体的子句会读到上一项残留的主体（询问 id 跟着变、缓存全落空）。
        subject = getattr(item, "subject", None)
        had_subject = MATCH_SUBJECT_KEY in frame.data
        prior_subject = frame.data.get(MATCH_SUBJECT_KEY)
        if subject is None:
            frame.data.pop(MATCH_SUBJECT_KEY, None)
        else:
            frame.data[MATCH_SUBJECT_KEY] = int(subject)
        _enter_skill_keys(frame, candidate.instance, key)
        control = _run_item(host, frame, item, candidate.instance, timing)
        if control == "stay":
            # 挂起时也还原主体：承载帧会先重入**外层流水线**（例如黩武的 effect 搬牌
            # 触发弘援②、弘援②挂起后 duwu 重新进 run_flow），若主体残留在承载帧上，
            # `_flow_option_id` 会给已答过的步骤拼出 `:主体` 后缀 ⇒ 缓存全落空、按活状态
            # 重算池可能变成 cancel。钩子自己的续跑帧会在重入 `_run_items` 时按 item 重写。
            if had_subject:
                frame.data[MATCH_SUBJECT_KEY] = prior_subject
            else:
                frame.data.pop(MATCH_SUBJECT_KEY, None)
            return control
        _leave_skill_keys(frame, key)
        if had_subject:
            frame.data[MATCH_SUBJECT_KEY] = prior_subject
        else:
            frame.data.pop(MATCH_SUBJECT_KEY, None)
        if control is not None:
            return control
    return None


def _activation_ran(host: Any) -> bool:
    """这次发动**效果真的开跑**了吗（用户 2026-12-13）。

    宿主没有这个能力（测试替身 / 老垫片）⇒ 按"跑了"算，与 :func:`_note_activation` 的
    能力探测同一姿态；流程里答 ``Pass`` 取消的那一次在引擎里没有开跑记录。
    """
    ran = getattr(host, "activation_ran", None)
    return True if ran is None else bool(ran())


def _note_activation(
    host: Any, candidate: ActivationCandidate, *, ink: bool | None = None
) -> None:
    """把"这条技能**真的跑了**"记进引擎的发动缓冲（lei 票 06）。

    判据只有"它跑了、而且这一轮**没有**经 ``SKILL_ACTIVATION`` 应答"这两条公共事实：
    锁定技 / 觉醒技 / ``Hook.forced`` 强制段都是这样跑的（派发环直接调 ``handler``），
    记录流里因此既没有应答也没有技能归属。单候选面上点中的技能照旧由接入层从已接受的
    ``ActivateSkill`` 派生（既有表现逐字不变）；**多候选面**上点中的那一支不在这里记——
    它还能取消，由 :func:`_run_candidate` 登记、效果真开跑时补记（用户 2026-12-13）。

    ``ink``（skills-voice 票 01）= 要不要亮墨字：``None`` 时按两条声明算——
    :attr:`Hook.announce`（显式"这次要公告"）或 :mod:`sgs.skills.ink_announce` 的强制段名单。
    **出声不受它影响**：每一条真发动都进缓冲（用户 2026-12-04：28 条强制段全亮字，
    以后想关某一条就从名单里删一行）。

    引擎侧只服务表现层：不进记录流、不进帧私有数据、不消耗随机数（见
    :class:`~sgs.engine.SkillActivation`）。缓冲缺失时（非引擎的测试替身）静默跳过。
    """
    note = getattr(host, "note_skill_activation", None)
    if note is None:
        return
    if ink is None:
        ink = bool(candidate.announce) or forced_ink(candidate.skill_id)
    note(seat=candidate.instance.owner, skill_id=candidate.skill_id, ink=bool(ink))


def _enter_activation(
    host: Any,
    frame: Frame,
    candidate: ActivationCandidate,
    timing: Timing,
    key: str,
    *,
    seat: int,
    round: int,
    depth: int,
) -> bool:
    """进"这一次发动"的作用域（skills-voice 票 01）：返回是否真的进了。

    键由引擎给（``host.activation_key``，唯一构造口）；``"stay"`` 重入带着同一个键再进一次
    ⇒ 取回**同一个号**，于是勤政的三条公告同号、界遗计的两问同号。宿主没有这套能力
    （测试替身 / 老垫片）⇒ 返回 ``False``，行为与改造前一字不差。
    """
    enter = getattr(host, "enter_activation", None)
    make_key = getattr(host, "activation_key", None)
    if enter is None or make_key is None:
        return False
    enter(
        make_key(
            frame,
            timing,
            key,
            depth=depth,
            seat=seat,
            round=round,
            skill_id=candidate.skill_id,
        )
    )
    return True


def _leave_activation(host: Any) -> None:
    """退出当前发动作用域（恢复外层；与 :func:`_enter_activation` 成对）。"""
    leave = getattr(host, "leave_activation", None)
    if leave is not None:
        leave()


def _run_candidate(
    host: Any,
    frame: Frame,
    candidate: ActivationCandidate,
    timing: Timing,
    key: str,
    *,
    forced: bool = False,
    chosen_on_face: bool = False,
    seat: int = 0,
    round: int = 0,
    depth: int = 0,
) -> Control:
    """跑一个候选的**全部项**（"派发选中的一条"）：与改造前的逐项循环同形。

    ``"stay"`` = 这条技能还在跑：键与还原点都留着，重入时按游标续跑同一个候选。
    限定技的"整局已用"位在**提交时**落（bug-batch-2026q5 票 02 / 用户 R2）：提交 = 玩家
    在激活面上选中它那一刻（:func:`_dispatch` 的 ``ask`` 相把 ``pass_chosen`` 落位时），
    不再等 effect 跑完。理由是限定技的效果**自己**可能刷新这一位（寂灭的昂扬：效果内的
    伤害记满驭雳 ①② ⇒ ``refresh_limited_skill`` 当场清位），把"落位"排在 ``"stay"`` 之后
    会把它**盖回去**，刷新永远留不住。挂起重入不会因此把实例自己挡掉：续跑走的是
    ``run`` 相（直接重跑选中的候选，不重新收集候选集合），"已用 ⇒ 不进面"的门只在收集时
    生效。**强制段**（未经激活应答的候选）仍按旧姿态在跑完时落位——今天没有非簿记的强制
    限定技，这一支只为"位与效果同生共死"的旧语义留口。觉醒位仍在跑完后落（不在本票范围）。

    ``announce``（lei 票 06）= 这条候选**不是**由激活应答选中的（派发环的强制段 /
    ``Pass`` 之后补跑的强制段）：跑完记一条发动事实，供接入层的技能特效通道读。
    挂起重入时只在**跑完的那一次**记一条（``"stay"`` 直接返回，不记）。

    票 06 / R5 收口后 ``announce`` 由调用方传 :attr:`ActivationCandidate.announce`
    （强制段**默认静默**，要公告由 :attr:`Hook.announce` 显式声明）；**簿记段**在这里再兜
    一道：`Hook.bookkeeping` 的段跑完**永不**公告（``bookkeeping`` 的"静默"对演出同样生效）。

    ``seat`` / ``round`` / ``depth``（skills-voice 票 01）只服务"这次是**哪一次发动**"的
    发号键——handler 在效果里调 ``announce_skill`` 时继承同一个号，所以勤政一次发动里
    三条公告不会各自变成一次发动。

    ``chosen_on_face``（用户 2026-12-13）= 这条候选是从**多候选的排队面**上点中的。那种面
    点中的技能还能在自己的流程里问"是否发动"并取消 ⇒ **不许**在点选时公告；这里只登记
    "效果真开跑时补记一条"（:meth:`~sgs.engine.Engine.set_activation_note`），由
    ``run_flow`` / ``_run_item`` 在 ``effect`` / ``handler`` 之前落账。

    **强制段**的公告另加一道"效果真的开跑"闸门（:meth:`~sgs.engine.Engine.activation_ran`）：
    流程里答 ``Pass`` 取消了就**不算**发动（用户 2026-12-13："确认发动、真的成交了才出行"）。
    """
    scoped = _enter_activation(
        host, frame, candidate, timing, key, seat=seat, round=round, depth=depth
    )
    try:
        if chosen_on_face and not candidate.bookkeeping:
            register = getattr(host, "set_activation_note", None)
            if register is not None:
                register(seat=candidate.instance.owner, skill_id=candidate.skill_id)
        control = _run_items(host, frame, candidate, candidate.items, timing, key)
        if control == "stay":
            return control
        if (
            forced
            and not candidate.bookkeeping
            and (candidate.announce or forced_ink(candidate.skill_id))
            and _activation_ran(host)
        ):
            _note_activation(host, candidate)
        if control is not None:
            return control
        definition = candidate.instance.definition
        # **簿记段不是一次发动**（feng-guanyu 票 08）：限定 / 觉醒的"已用 / 已觉醒"位服务的是
        # **那条技能的效果本身**跑过一次；`Hook.bookkeeping` 段是纯计数的内部段（进伤害 / 回复
        # / 标记到期一类的账），它跟着觉醒技挂着，却**不是**觉醒 —— 少了这个排除，觉醒技上挂
        # 的第一条簿记钩子一跑就把"已觉醒"落下，同一条觉醒技其余的钩子（含真正的觉醒流程）
        # 全部被 :func:`_activation_candidates` 的"已觉醒 ⇒ 不再派发"挡掉。既有技能里没有
        # "限定 / 觉醒 + 簿记段"的组合，故这条排除对它们是空操作。
        bookkeeping = candidate.bookkeeping
        if (
            definition.skill_type is SkillType.LIMITED
            and not bookkeeping
            and forced
        ):
            # 只有**强制段**在这里落位：经过激活应答的那一支已在提交时落过（票 02），
            # 在这里再落一次会把效果里的 ``refresh_limited_skill`` 盖回去。
            _mark_used_once(host.state, candidate.instance)
        if definition.skill_type is SkillType.AWAKENING and not bookkeeping:
            _mark_awakened(host.state, candidate.instance)
        return None
    finally:
        if scoped:
            _leave_activation(host)


def _mark_limited_used_on_commit(host: Any, candidate: ActivationCandidate) -> None:
    """限定技的「整局已用」位在**提交时**落（bug-batch-2026q5 票 02 / 用户 R2）。

    调用点只有 :func:`_dispatch` 的 ``ask`` 相：``ActivateSkill`` 已被接受、``pass_chosen``
    刚写下的那一行。放在这里（而不是 :func:`_run_candidate` 入口）是因为 effect 挂起
    （``"stay"``）后重入 ``run`` 相会**再调一次** ``_run_candidate``——入口落位会在重入时把
    效果期间的 ``refresh_limited_skill`` 盖回去，正是本票要修的病。簿记段不算发动。
    """
    definition = candidate.instance.definition
    if definition.skill_type is SkillType.LIMITED and not candidate.bookkeeping:
        _mark_used_once(host.state, candidate.instance)


def _mandatory_entries(
    host: Any,
    frame: Frame,
    match: Any,
    *,
    seat: int,
    extra_instances: tuple[SkillInstance, ...],
    used: tuple[str, ...],
) -> tuple[tuple[ActivationCandidate, bool], ...]:
    """``Pass`` 之后**仍然必须跑**的强制段（复核修复 F1；票 01 §4-5 / §4-6）。

    ``Pass`` 结束的是这名角色的**选择**，不是它的强制效果。条目按链序（=
    :func:`_activation_candidates` 的顺序）排列，每项是 ``(候选, 只跑强制项)``：

    - ``forced=True`` 的候选（锁定技 / 觉醒技 / 整条技能全是强制段）⇒ ``(候选, False)``：
      整条照跑——``locked`` / 觉醒这个开关已经把它自己的每一项都变成强制；
    - **混合实例**（有 ``Hook.forced``、也有可选段）⇒ ``(只含强制项的候选, True)``：可选段
      跳过、强制项照跑，且**不算一次发动**（限定 / 觉醒的"已用 / 已觉醒"位不落）——与改造前
      ``if not (forced or accepted): continue`` 同口径。

    "不升档"闸门按 ``floor=0`` 传：它约束的是**玩家能选什么**，不是强制效果该不该跑。
    "每技能一次"（``used``）仍然生效，故同一个强制段不会跑第二遍。
    """
    candidates = _activation_candidates(
        host,
        frame,
        match,
        seat=seat,
        extra_instances=extra_instances,
        floor=0,
        used=used,
    )
    entries: list[tuple[ActivationCandidate, bool]] = []
    for candidate in candidates:
        if candidate.forced:
            entries.append((candidate, False))
            continue
        forced_items = tuple(
            item for item in candidate.items if bool(getattr(item, "forced", False))
        )
        if forced_items:
            # 只跑强制项的那一支：公告面按**这一批**重算（可选项的 `announce` 不该带进来）。
            entries.append(
                (
                    replace(
                        candidate,
                        items=forced_items,
                        announce=_candidate_announces(
                            forced_items, host.state, frame
                        ),
                    ),
                    True,
                )
            )
    return tuple(entries)


def _face_allows_pass(face: tuple[ActivationCandidate, ...]) -> bool:
    """这张面要不要给「放弃所有可以放弃的发动」（bingshi-shi-lusu 票 07；用户 2026-12-13）。

    - 面里有**可以放弃的**技能 ⇒ 给：选它 = 只放弃这些，强制项继续（随后以"无放弃项的
      面"让玩家选顺序）；
    - 全是强制 ⇒ **不给**：必须选一条（"全锁定面给 Pass = 剩下按默认次序跑完"的旧口径
      被本条取代——lei-shenganning 票 95 的那半废弃）。

    "可以放弃"= 不是强制段 ∧ 计划里 `optional`；**强制段的 `plan.optional` 是缺省 True**，
    故不能只看计划（否则全强制的面会被误判成"有可放弃的段"）。
    """
    return any((not candidate.forced) and candidate.plan.optional for candidate in face)


def _candidate_has_prelude(candidate: ActivationCandidate) -> bool:
    """这一候选里有流程声明 :attr:`~sgs.skills.flow.SkillFlow.prelude` 吗（票 12）。

    判据只认"这条候选的某项带一条有 ``prelude`` 的 flow"——今天唯一的消费者是界郭嘉
    【遗计】的摸两张。派发环据此把这一面拆成**两问**：第一问只问"是否发动"（清单不下发），
    接受之后才跑 ``prelude``、再用带清单的第二问收复合动作。没有 ``prelude`` 的候选
    （既有 145 条技能）在这个判据下恒为假 ⇒ 它们仍然只有一问、载荷逐字节不变。
    """
    return any(
        getattr(getattr(item, "flow", None), "prelude", None) is not None
        for item in candidate.items
    )


def _run_preludes(host: Any, frame: Frame, candidate: ActivationCandidate, key: str) -> Control:
    """跑这个候选里各条流程的**发动时回调**（:attr:`~sgs.skills.flow.SkillFlow.prelude`）。

    bug-batch 2026q4 票 10：界郭嘉【遗计】的「你可以摸两张牌，然后你可以交给…」要求摸牌
    发生在**清单的牌池之前** —— 清单随「是否发动」询问一起下发，故摸牌必须先发生。
    **票 12 起调用点后移**：它只在"这一候选**被接受**之后"跑（不在询问前），因为拒绝发动
    必须零摸牌；带摸牌后清单的**第二问**随后由派发环发出。没有 ``prelude`` 的流程
    （既有 145 条技能）在这里一个字节都不经过。

    ``candidate.items`` 里的每一条钩子 / 接缝各自带 flow，故逐条问一次；回到手写
    回调（``flow is None``）时不经过本函数。执行侧（强制段 / 复合动作）在
    :func:`_run_item` 里再调一次，由回执自己的帧私有守卫保证**只发生一次**。

    ``"stay"`` = 这一段里挂起了（摸牌会内联派发"获得牌后"的钩子）：原样上抛，调用方
    不得继续问第二问。技能归属的书写 / 还原与 :func:`_run_items` 同一条口径
    （挂起时留着，续跑时按同一把 ``key`` 重新进入）。
    """
    for item in candidate.items:
        flow = getattr(item, "flow", None)
        prelude = getattr(flow, "prelude", None) if flow is not None else None
        if prelude is None:
            continue
        frame.data[MATCH_OWNER_KEY] = candidate.instance.owner
        _enter_skill_keys(frame, candidate.instance, key)
        control = prelude(host, frame)
        if control == "stay":
            return "stay"
        _leave_skill_keys(frame, key)
    return None


def _seat_ring(host: Any, extra_instances: tuple[SkillInstance, ...]) -> tuple[int, ...]:
    """本趟 pass 的**座位环**：存活环 + 死亡结算窗口里的死者（票 01 §4-1）。

    规则 §4.16 的逐角色顺序只对**存活环**有定义，读法唯一（:func:`~sgs.state.seats_from`，
    与 :func:`_chain_order` 的第一段同源）。``DEATH_ON`` / 死亡窗口里的 ``MOVE_AFTER`` /
    ``DEATH_AFTER`` 还要派发**刚死的那名角色本人**的实例（``death_time_skills_active``，
    票 10）：它们不在存活环上，故把"能解析出实例、却不在环上"的座位按座位号升序接在环尾
    ——改造前由 :func:`_chain_order` 把这类座位排在环上座位之后，这里保留同一条口径。
    """
    ring = seats_from(host.state, host.state.turn_seat, len(host.state.players))
    in_ring = set(ring)
    present = {
        instance.owner for instance in _instances_for(host.state, extra_instances)
    }
    return (*ring, *sorted(present - in_ring))


def _announce_display_only(
    host: Any,
    frame: Frame,
    match: Any,
    timing: Timing,
    key: str,
    seat_ring: tuple[int, ...],
    state: dict[str, Any],
    extra_instances: tuple[SkillInstance, ...],
    *,
    depth: int,
) -> Control:
    """``MOVE_AFTER`` 的**纯表现**钩子（``Hook.announce_only``）在**事件时点**公告。

    规则（bingshi-shi-lusu 票 04 的补正；用户 2026-12-12 的口径）：纯表现段不改变任何结算，
    它的公告语义是"**这个时机事件真的发生了**"，故不排在**别的座位**的插入结算之后。派发环
    逐座位推进，座位靠后的纯表现钩子（今天唯一的产者是【空城】的"手牌变空"）若等自己那一
    轮，公告既会晚于前面那段摸牌 / 获得的演出，也可能因为条件被改掉而**整条消失**
    （前一个座位的钩子把刚失去的手牌补了回来）。

    做法：开环之前按座位环扫一遍，把"全部项都是 ``announce_only``"的候选就地跑掉——与环里
    的强制段同一条路径（:func:`_run_candidate`，只写帧外公告缓冲），并把
    ``(owner, skill_id)`` 记进本趟 pass 状态（``state["pass_display_only"]``，挂起续跑重入
    不重播）：调用方据此把它们从本趟的匹配里摘掉，环里不会重复公告（``pass_used`` 每换一个
    座位就复位，挡不住跨座位重复）。

    其余时机的纯表现钩子**不动**：它们的 handler 可能读别的钩子写下的帧内状态，未逐条核过，
    搬动不在本票范围内。没有任何纯表现提供者时**零成本退出**（只扫实例，不求值条件）。
    """
    instances = _instances_for(host.state, extra_instances)
    ring = set(seat_ring)
    if not any(
        hook.timing is timing and hook.announce_only
        for instance in instances
        if instance.definition.shared or instance.owner in ring
        for hook in instance.definition.hooks
    ):
        return None
    done = state["pass_display_only"]
    for seat in seat_ring:
        candidates = _activation_candidates(
            host,
            frame,
            match,
            seat=seat,
            extra_instances=extra_instances,
            floor=0,
            used=(),
        )
        for candidate in candidates:
            if not candidate.announce:
                continue
            if not all(getattr(item, "announce_only", False) for item in candidate.items):
                continue
            key_done = (candidate.instance.owner, candidate.skill_id)
            if key_done in done:
                # 挂起续跑重入同一趟 pass：这一条已经在**事件时点**公告过。
                continue
            done.append(key_done)
            control = _run_candidate(
                host,
                frame,
                candidate,
                timing,
                key,
                forced=True,
                seat=seat,
                round=state["pass_round"],
                depth=depth,
            )
            if control is not None:
                return control
    return None


def _dispatch(
    host: Any,
    frame: Frame,
    *,
    match: Any,
    timing: Timing,
    key: str,
    extra_instances: tuple[SkillInstance, ...] = (),
    ring: tuple[int, ...] | None = None,
) -> Control:
    """钩子与接缝共用的派发环（唯一一份）：**逐角色、一次选一条、选完重估**。

    规则出处：仓内 §4.16 L443–L466（逐角色 / 同档内次序归玩家）+ 补充一手 §2.1.2.2(2) /
    §2.1.2.3（一次一个 / 不升档 / 每技能一次 / 终止即收口）。改造前是"按 ``skill_id`` 定序
    逐个实例问"，每实例一条裸 ``ActivateSkill``；票 01 起**每个座位一轮一次询问**，票 04 起
    那张面**只有当前这一档**（Q1 / Q13 的"按档逐档问"）。

    每轮（= 一次"选一条"）的顺序（**按档切面**：用户 2026-12-12 复核 + 2026-12-13 的档内口径）：

    1. **重解析**（:func:`_activation_candidates`）：本座位条件成立、付得起、过闸门
       （``pass_floor`` 只增不减）的候选；
    2. **不进面的段先静默跑**：簿记段（``bookkeeping``，纯记账）与纯表现段
       （``announce_only``，只公告）按链序跑完——它们是**记录 / 公告**，不随档走；跑完回
       ``start`` 重估；
    3. **只铺当前最小档的一张面**（武将 = 标记 = 引擎 = 牌标签 = 遗物 → 装备 → 使用牌；
       档读 ``dispatch_tier`` 覆盖后的 ``activation_tier``）：**档内**不再区分锁定、强制、可放弃；
       面里有可放弃的 ⇒ 给「放弃所有可以放弃的发动」（选它 = 放弃**本档**可放弃项，强制项
       继续）；全是强制 ⇒ 不给放弃项、必须选一条。单条强制候选不问、直接跑；本档处理完 /
       全部放弃后 ``pass_floor`` 抬到下一档；
    4. 派发选中的那一条 → 记 ``pass_used`` → 下一轮（``pass_round`` +1，答案缓存不撞）。

    **重入**（§6）：进度只由 :data:`PASS_STATE_KEY` 的显式游标表达——``"stay"`` 回来时
    既不重发询问、也不重跑已完成的项；**不靠"重算候选集合"外推进度**（候选集合在效果
    结算后可能变，隐式进度会答错轮）。

    ``extra_instances``（M5-05a）只由"失去牌后"的派发传入：刚离开装备区的装备技能仍是
    这一次移动的提供者（见 :func:`_instances_for`）。

    **嵌套**：同键派发可以嵌套（``MOVE_AFTER`` 的钩子摸牌会就地再压一次同键派发）。嵌套的
    那一趟用**新的一层**作用域（:func:`_pass_scope`），故不会续跑外层游标；``finally``
    退出时把自己那一层弹出——``"stay"`` 也走 ``finally``，续跑时重新压同一层号。
    """
    scope = _pass_scope(frame, timing, key)
    try:
        state = _pass_state(frame, scope)
        if state["pass_ring"] is None:
            # 本趟 pass 的**座位环在开环那一刻定格**：``pass_seat`` 是环上的下标
            # （:data:`PASS_STATE_KEY`），挂起续跑若在现场重算一遍，中途有人阵亡会把环缩短
            # （:func:`~sgs.state.seats_from` 只留存活者）——同一个下标因此可能**跳到别人
            # 身上**、或 ``pass_seat >= len(ring)`` 直接收口，把还没轮到的座位整段丢掉
            # （mo-realm 票 03 实测：鸷烈境②杀第三人退境后，G 的陷围候选被吞）。定格后
            # 死座位轮到它时照常被访问，``_activation_candidates`` 自己收空
            # （``resolve_instances`` 不产出死者的实例），环不缩、下标不漂。
            state["pass_ring"] = (
                ring if ring is not None else _seat_ring(host, extra_instances)
            )
        seat_ring = state["pass_ring"]
        if timing is Timing.MOVE_AFTER:
            # 纯表现钩子先在**事件时点**公告（见 `_announce_display_only`）：它们不进面、
            # 不改结算，只是不该排在别人的插入结算之后。公告过的候选从本趟的匹配里摘掉，
            # 环里不会再公告第二遍（`pass_used` 每换一个座位就复位，挡不住跨座位重复）。
            control = _announce_display_only(
                host,
                frame,
                match,
                timing,
                key,
                seat_ring,
                state,
                extra_instances,
                depth=scope[2],
            )
            if control == "stay":
                return control
            if control is not None:
                _close_pass(frame, scope)
                return control
            if state["pass_display_only"]:
                inner_match = match
                done = frozenset(state["pass_display_only"])

                def without_display_only(instance: SkillInstance) -> tuple[Hook, ...]:
                    """公告过的纯表现段从本趟匹配里摘掉（其余项原样）。"""
                    items = inner_match(instance)
                    if (instance.owner, instance.definition.skill_id) in done:
                        items = tuple(
                            item
                            for item in items
                            if not getattr(item, "announce_only", False)
                        )
                    return items

                match = without_display_only

        while True:
            if state["pass_terminated"] or state["pass_seat"] >= len(seat_ring):
                # R5 收口 / 全座位处理完：本趟 pass 结束，游标清掉。
                _close_pass(frame, scope)
                return None
            seat = seat_ring[state["pass_seat"]]
            if state["pass_phase"] == "start":
                candidates = _activation_candidates(
                    host,
                    frame,
                    match,
                    seat=seat,
                    extra_instances=extra_instances,
                    floor=state["pass_floor"],
                    used=state["pass_used"],
                )
                if not candidates:
                    # 本座位这个时机没有可发动的了 ⇒ 轮到下一个座位（§4.16 逐角色）。
                    _pass_next_seat(state)
                    continue
                # **同时机排队 + 按档切面**（档内口径 = 用户 2026-12-13；档间顺序 = 用户
                # 2026-12-12 的复核；档合并 = mo-realm 票 01 的用户 2026-12-15 裁定 Q6）：
                # 本座位先只铺**当前最小档**的那一张面（武将 = 标记 = 引擎 = 牌标签 = 遗物 →
                # 装备 → 使用牌）；**档内**不再区分锁定技 / 强制段 / 可选段，
                # 全部候选同面。两类段不进面、按链序静默跑：
                #   · 簿记段（`bookkeeping`）：纯记账，**事件时点**跑完（不是发动，不随档走）；
                #   · 纯表现段（`announce_only`）：只公告，`MOVE_AFTER` 的那批已在事件时点处理。
                # 面里**有可放弃的** ⇒ 给「放弃所有可以放弃的发动」（只放弃**本档**）；全是
                # 强制 ⇒ 不给放弃项、必须选一条。只有一个候选时行为与改造前一致
                # （单强制 ⇒ 静默跑；单可放弃 ⇒ 既有"是否发动"面）。
                bookkeeping = tuple(c for c in candidates if c.bookkeeping)
                display_only = tuple(
                    c
                    for c in candidates
                    if not c.bookkeeping
                    and all(getattr(item, "announce_only", False) for item in c.items)
                )
                face = tuple(
                    c
                    for c in candidates
                    if c not in bookkeeping and c not in display_only
                )
                if bookkeeping or display_only:
                    state["pass_forced"] = (*bookkeeping, *display_only)
                    state["pass_forced_at"] = 0
                    state["pass_optional"] = None
                    state["pass_phase"] = "forced"
                    continue
                if not face:
                    _pass_next_seat(state)
                    continue
                # **按档切面**：只留当前最小档；`pass_floor` 抬到它（档序只往前走——已过去的档
                # 里后来新出现的技能不再回头，同档内新获得的技能下一轮照常进面）。
                tier = min(candidate.tier for candidate in face)
                face = tuple(candidate for candidate in face if candidate.tier == tier)
                state["pass_floor"] = max(state["pass_floor"], tier)
                # 同一张面只能有一个应答者（共享技可以让"被问的座位"≠持有者）：多应答者时
                # 先问链序最前的那一位，其余留到下一轮（各自成面）。
                face_actor = face[0].actor
                face = tuple(c for c in face if c.actor == face_actor)
                if len(face) == 1 and face[0].forced:
                    # 单条强制候选：不问、直接跑（与票 01 的既有形状逐字节相同）。
                    state["pass_forced"] = face
                    state["pass_forced_at"] = 0
                    state["pass_optional"] = None
                    state["pass_phase"] = "forced"
                    continue
                state["pass_optional"] = face
                state["pass_allow_pass"] = _face_allows_pass(face)
                state["pass_phase"] = "ask"
                continue
            if state["pass_phase"] == "forced":
                forced = state["pass_forced"]
                while state["pass_forced_at"] < len(forced):
                    candidate = forced[state["pass_forced_at"]]
                    # 强制段（锁定技 / 觉醒技 / Hook.forced）不问发动 ⇒ 跑完**按声明**记一条
                    # 发动事实（票 06 / R5-③：默认静默，`Hook.announce` 显式声明才公告；
                    # 簿记段在 `_run_candidate` 里再兜一道永不公告）。
                    control = _run_candidate(
                        host,
                        frame,
                        candidate,
                        timing,
                        key,
                        forced=True,
                        seat=seat,
                        round=state["pass_round"],
                        depth=scope[2],
                    )
                    if control == "stay":
                        return control
                    if control is not None:
                        _close_pass(frame, scope)
                        return control
                    state["pass_used"] = (*state["pass_used"], candidate.skill_id)
                    state["pass_forced_at"] += 1
                # 静默段跑完 ⇒ 回 ``start`` **重新收集**（票 07 的排队：同一时点的其余候选
                # 在这一刻重估，条件可能已经变了）。
                state["pass_optional"] = None
                state["pass_phase"] = "start"
                continue
            if state["pass_phase"] == "ask":
                optional = state["pass_optional"]
                allow_pass = state["pass_allow_pass"]
                if optional is None:
                    # 面上没有缓存 ⇒ 重新收集候选（按档切面：只收"最小档 ≥ floor"里的最小
                    # 一档），簿记段 / 纯表现段不进面。
                    rest = _activation_candidates(
                        host,
                        frame,
                        match,
                        seat=seat,
                        extra_instances=extra_instances,
                        floor=state["pass_floor"],
                        used=state["pass_used"],
                    )
                    optional = tuple(
                        candidate
                        for candidate in rest
                        if not candidate.bookkeeping
                        and not all(
                            getattr(item, "announce_only", False)
                            for item in candidate.items
                        )
                    )
                    if optional:
                        tier = min(candidate.tier for candidate in optional)
                        optional = tuple(
                            candidate
                            for candidate in optional
                            if candidate.tier == tier
                        )
                        state["pass_floor"] = max(state["pass_floor"], tier)
                    if optional:
                        actor = optional[0].actor
                        optional = tuple(c for c in optional if c.actor == actor)
                    state["pass_optional"] = optional
                    allow_pass = _face_allows_pass(optional)
                if not optional:
                    # 面上没东西了 ⇒ 回 ``start``（幂等：那里没有候选就轮到下一个座位）。
                    state["pass_phase"] = "start"
                    continue
                # 发动时回调（bug-batch 2026q4 票 10 / 票 12）：**不在询问之前**跑。
                # 带 ``prelude`` 的候选（界【遗计】的摸两张）拆成**两问**：第一问只问
                # 「是否发动」（清单不下发）；接受之后才跑 prelude 摸两张，再用带清单的
                # 第二问收复合动作 —— 拒绝发动因此是**零摸牌**，而清单的牌池仍是摸牌后的
                # 那一份。没有 ``prelude`` 的候选（既有 145 条技能）照旧一问 ⇒ 载荷逐字节
                # 不变（``skip_preactivation`` 只在有两段式候选时才给，其余调用形状同前）。
                two_stage = tuple(
                    candidate for candidate in optional if _candidate_has_prelude(candidate)
                )
                staged_kwargs: dict[str, Any] = {}
                if two_stage:
                    staged_kwargs["skip_preactivation"] = tuple(
                        candidate.skill_id for candidate in two_stage
                    )
                # 多候选面 = "排队面"（用户 2026-12-13）：面上点中的技能还能在自己的流程
                # 里取消 ⇒ 记录流那条 `ActivateSkill` 不算发动，接入层改读效果开跑时的那条。
                queue_face = len(optional) >= 2
                state["pass_queue_face"] = queue_face
                active = host.ask_skill_activation(
                    frame,
                    optional,
                    timing,
                    key=key,
                    depth=scope[2],
                    seat=seat,
                    round=state["pass_round"],
                    floor=state["pass_floor"],
                    used=state["pass_used"],
                    allow_pass=allow_pass,
                    queue_face=queue_face,
                    **staged_kwargs,
                )
                if host.suspended(active):
                    return "stay"
                if two_stage and isinstance(active, ActivateSkill):
                    staged = next(
                        (
                            candidate
                            for candidate in optional
                            if candidate.skill_id == active.skill_id
                        ),
                        None,
                    )
                    if staged is not None and _candidate_has_prelude(staged):
                        # **接受之后**才摸两张：prelude 可能挂起（摸牌内联派发"获得牌后"
                        # 的钩子），故先让出控制权、续跑时凭帧私有守卫不重摸。
                        control = _run_preludes(host, frame, staged, key)
                        if control == "stay":
                            return control
                        # 第二问：面收窄成**这一条**候选、清单此刻才下发（牌池 = 摸牌后的
                        # 手牌）。答案缓存键必须与第一问不同 —— 第一问的应答已经按
                        # ``("activate", timing, key, depth, seat, round)`` 存下，同键会把
                        # 第二问短路成那条裸 ``ActivateSkill``（清单永远收不到答案）。
                        # 稳定后缀只换"派发键"这一段，帧私有、不进记录流。
                        active = host.ask_skill_activation(
                            frame,
                            (staged,),
                            timing,
                            key=f"{key}:manifest",
                            depth=scope[2],
                            seat=seat,
                            round=state["pass_round"],
                            floor=state["pass_floor"],
                            used=state["pass_used"],
                            allow_pass=allow_pass,
                            queue_face=queue_face,
                        )
                        if host.suspended(active):
                            return "stay"
                if not isinstance(active, ActivateSkill):
                    # ``Pass``（票 07 的新语义）= **放弃这张面里全部可放弃的发动**：
                    # 面里的强制项照跑（不是整条技能放弃），可放弃项记进 ``pass_used``。
                    #   1. 混合实例的 ``Hook.forced`` 项立刻按链序跑（那半不可放弃）；
                    #   2. 剩下的纯强制候选回 ``start`` 重新收集 —— 它们在下一张面里
                    #      **没有放弃项**（全部强制 ⇒ 必须选一条），与用户 2026-12-13 的
                    #      口径一致；只剩一条时按"单强制 ⇒ 静默跑"处理。
                    face = state["pass_optional"] or ()
                    declined = tuple(c for c in face if not c.forced)
                    # **Pass 只放弃本档**：本档之外（更低优先的档）的强制段等轮到那一档再跑。
                    tier = face[0].tier if face else state["pass_floor"]
                    # **先算混合实例的强制项，再记"已放弃"**：``_mandatory_entries`` 走
                    # "每技能一次"的闸门，先记 used 会把刚放弃的那条一起挡掉——那正是
                    # "Pass 只跳过可选段、强制项照跑" 要保住的东西。
                    mixed = tuple(
                        entry
                        for entry in _mandatory_entries(
                            host,
                            frame,
                            match,
                            seat=seat,
                            extra_instances=extra_instances,
                            used=state["pass_used"],
                        )
                        if entry[1] and entry[0].tier <= tier
                    )
                    state["pass_used"] = (
                        *state["pass_used"],
                        *(candidate.skill_id for candidate in declined),
                    )
                    state["pass_optional"] = None
                    if mixed:
                        state["pass_mandatory"] = mixed
                        state["pass_mandatory_at"] = 0
                        state["pass_mandatory_next"] = "start"
                        # 新的一问：轮次 +1 ⇒ 答案缓存键（含轮次）不会把上一条 Pass 还回来。
                        state["pass_round"] += 1
                        state["pass_phase"] = "mandatory"
                        continue
                    # 本档放弃后是**新的一问**（下一档的面，或本档剩下的强制项）：轮次 +1
                    # ⇒ 答案缓存键（含轮次）不会把这一条 Pass 直接还回来。
                    state["pass_round"] += 1
                    state["pass_phase"] = "start"
                    continue
                chosen = next(
                    (
                        candidate
                        for candidate in optional
                        if candidate.skill_id == active.skill_id
                    ),
                    None,
                )
                if chosen is None:
                    # 候选集合是**唯一的合法面**（:func:`legal_actions_for`）：走到这里说明
                    # 应答绕过了成员判定，fail-closed 比默默换一条更接近"不可观测的错"。
                    raise RuntimeError(f"应答的技能不在本轮候选里：{active.skill_id!r}")
                state["pass_chosen"] = chosen
                # 限定技的「整局已用」位在**提交时**落（bug-batch-2026q5 票 02 / R2）：
                # 玩家在面上选中它的这一刻就是提交点，此后 effect 里的昂扬（``refresh_limited_skill``）
                # 才留得住。放在 ``run`` 相入口不行：effect 挂起后重入会再落一次、把刷新盖回去。
                _mark_limited_used_on_commit(host, chosen)
                state["pass_phase"] = "run"
                continue
            if state["pass_phase"] == "mandatory":
                # ``Pass`` 之后：把还没跑的强制段按链序跑完（票 01 §4-5 的复核读法）。
                # 这一相里跑的全部是**没有经过激活应答**的强制段；公告按声明
                # （票 06 / R5-③；混合实例的强制项走 ``_run_items``，故在这里补记）。
                mandatory = state["pass_mandatory"]
                while state["pass_mandatory_at"] < len(mandatory):
                    candidate, forced_only = mandatory[state["pass_mandatory_at"]]
                    if forced_only:
                        # 混合实例的强制项**不算一次发动**（限定 / 觉醒位不落）⇒ 不走
                        # ``_run_candidate``；但"这一次是哪个发动"的作用域照开，handler 的
                        # ``announce_skill`` 才继承得到同一个号（skills-voice 票 01）。
                        scoped = _enter_activation(
                            host,
                            frame,
                            candidate,
                            timing,
                            key,
                            seat=seat,
                            round=state["pass_round"],
                            depth=scope[2],
                        )
                        try:
                            control = _run_items(
                                host, frame, candidate, candidate.items, timing, key
                            )
                            if control == "stay":
                                return control
                            if not candidate.bookkeeping and (
                                candidate.announce or forced_ink(candidate.skill_id)
                            ) and _activation_ran(host):
                                _note_activation(host, candidate)
                        finally:
                            if scoped:
                                _leave_activation(host)
                    else:
                        control = _run_candidate(
                            host,
                            frame,
                            candidate,
                            timing,
                            key,
                            forced=True,
                            seat=seat,
                            round=state["pass_round"],
                            depth=scope[2],
                        )
                        if control == "stay":
                            return control
                    if control is not None:
                        _close_pass(frame, scope)
                        return control
                    state["pass_used"] = (*state["pass_used"], candidate.skill_id)
                    state["pass_mandatory_at"] += 1
                # 混合实例的强制项跑完 ⇒ 回 ``start`` 重新收集：剩下的纯强制候选在那里
                # 组成"无放弃项的面"（票 07）。
                state["pass_mandatory_next"] = "seat"
                state["pass_phase"] = "start"
                continue
            # 阶段机的最后一相：跑本轮选中的那一条（挂起重入时从这里续跑）。
            # **不记**发动事实：单候选面上的点选已由记录流那条 ``ActivateSkill`` 承载
            # （既有通道）；多候选面点中的那一支交给 ``chosen_on_face``（还能取消，效果真
            # 开跑时才补记，用户 2026-12-13）。只有没经过应答的静默段（单强制 / 簿记 /
            # 纯表现）才在 ``forced`` 相里补记。
            chosen = state["pass_chosen"]
            assert chosen is not None, "run 阶段必有选中项（阶段机不变量）"
            control = _run_candidate(
                host,
                frame,
                chosen,
                timing,
                key,
                chosen_on_face=bool(state.get("pass_queue_face", False)),
                seat=seat,
                round=state["pass_round"],
                depth=scope[2],
            )
            if control == "stay":
                return control
            if control is not None:
                _close_pass(frame, scope)
                return control
            state["pass_used"] = (*state["pass_used"], chosen.skill_id)
            state["pass_round"] += 1
            state["pass_chosen"] = None
            state["pass_phase"] = "start"
    finally:
        _leave_pass_scope(frame)


def _run_item(host: Any, frame: Frame, item: Any, instance: SkillInstance, timing: Timing) -> Control:
    """跑一条钩子 / 接缝：``flow`` 非空走流水线，否则调手写回调（票 07 §4）。

    **被动侧的两处显式传参**（票 07 §2）：``owner`` 取 ``instance.owner``——被动技的帧里
    ``data["source"]`` 是**伤害来源**（【反馈】）/ 牌的使用者（【流离】），不是技能持有者；
    ``timing`` 取派发环当前持有的那个（``dispatch_seam`` 传的是**接缝语境**的时机）。
    二者都不是执行器里的特判，而是"谁在跑、在哪个时机跑"这两条事实的显式传递。

    **起因作用域**（ai-view 票 04）：整条回调套在 ``host.enter_hook_cause`` /
    ``leave_hook_cause`` 之间——被动技跑在别人的帧里，帧不换、起因换。``"stay"`` 也走
    ``finally``：挂起后重入会按同一份声明重新压同一层，效果编号因此稳定。宿主不支持这个
    能力时（测试替身）静默跳过，与 ``_note_activation`` 同一姿态。
    """
    # 两个入口**同开同关**：只有 enter 没有 leave 的宿主会漏掉一层作用域（来源与守卫都会
    # 指向它），故缺一个就当这个能力不存在，与 `_note_activation` 的"能力探测"同一姿态。
    # **触发项 → 声明项**（票 06）：主体住在 `TriggerItem` 上，声明面（flow / handler /
    # 时机 / 回复点）都在内层。起因编号按声明项算，故这里先拆一层。
    declared = item.item if isinstance(item, TriggerItem) else item
    enter = getattr(host, "enter_hook_cause", None)
    leave = getattr(host, "leave_hook_cause", None)
    scoped = enter is not None and leave is not None
    if scoped:
        enter(cause_for_hook(instance, declared))
    try:
        if declared.flow is not None:
            # 发动时回调（bug-batch 2026q4 票 10）：派发环在询问**之前**已经调过一次
            # （清单的牌池要看到它），这里是执行侧的同一次调用 —— 强制段 / 复合动作路径
            # 不经过那一次，且续跑会重新走到这里。回调自己的帧私有守卫保证只发生一次。
            if declared.flow.prelude is not None:
                control = declared.flow.prelude(host, frame)
                if control == "stay":
                    return control
            # 被动侧的持有者**显式**传：帧里的 ``source`` 是伤害来源（【反馈】）/ 使用者
            # （【流离】），不是技能持有者。``owner=None``（未指定）时执行器才读 ``source``。
            # 共享技（feng-yujin 票 02）：效果里的"你" = **被问的那个座位**（``ASK_SEAT_KEY``），
            # 不是实例持有者——否则"每名角色各发动一次"会全算到持有者头上。
            owner = instance.owner
            if instance.definition.shared:
                asker = frame.data.get(ASK_SEAT_KEY)
                if asker is not None:
                    owner = int(asker)
            return run_flow(host, frame, declared.flow, owner=owner, timing=timing)
        assert declared.handler is not None  # __post_init__ 已保证恰有其一
        # 手写回调同样算"效果真的开跑"（用户 2026-12-13）：多候选面点中的技能在这里才落
        # 公告；取消的流水线在上面就返回了，走不到这里。
        note_effect = getattr(host, "note_activation_effect", None)
        if note_effect is not None:
            note_effect()
        return declared.handler(host, frame)
    finally:
        if scoped:
            leave()


_SKILL_KEYS_PRIOR = "_skill_keys_prior"
"""帧私有：:data:`RUNNING_SKILL_KEY` / ``skill_owner`` / ``skill_source_owner`` 的**还原点**，
按派发键记账。

帧私有 ⇒ 不进记录流、不参与任何规则判据，只服务"回调跑完就还原"这条纪律。**按派发键
（``timing.value`` / ``seam:<kind>``）记账**而不是"进一次记一次"：同一条技能挂起后
（``"stay"``）派发环会从头重入，若重入时把**上一次的残留**当成还原点，还原就成了空操作
——那正是 M6 实机报障的根因（界【集智】的无懈窗口仍显示集智文案）。

``skill_source_owner``（bingshi-shi-lusu 票 01）与 ``skill_owner`` 同生同灭同一份还原点：
附随技能回调跑完后必须还原成外层的事实，否则外层的钩子会读到别人的来源。
"""


def _enter_skill_keys(frame: Frame, instance: SkillInstance, key: str) -> None:
    """回调前：写下"此刻在跑哪条技能 / 它的持有者 / 它的来源持有者"，并记下**第一次进入前**的事实。"""
    priors = frame.data.get(_SKILL_KEYS_PRIOR)
    if priors is None:
        priors = {}
        frame.data[_SKILL_KEYS_PRIOR] = priors
    priors.setdefault(
        key,
        (
            RUNNING_SKILL_KEY in frame.data,
            frame.data.get(RUNNING_SKILL_KEY),
            "skill_owner" in frame.data,
            frame.data.get("skill_owner"),
            SKILL_SOURCE_OWNER_KEY in frame.data,
            frame.data.get(SKILL_SOURCE_OWNER_KEY),
        ),
    )
    frame.data["skill_owner"] = instance.owner
    source_owner = instance.source.source_owner
    # 缺省 = skill_owner（同座位 / 非派生实例）：既有技能不读这一位 ⇒ 零行为变化。
    frame.data[SKILL_SOURCE_OWNER_KEY] = (
        instance.owner if source_owner is None else int(source_owner)
    )
    # 移动的重入判据要认"哪个技能在跑"（两个提供者可以发出参数相同的移动）；
    # 重入时同一个 handler 写回同一个值，故它稳定。
    frame.data[RUNNING_SKILL_KEY] = instance.skill_id


def _leave_skill_keys(frame: Frame, key: str) -> None:
    """回调**跑完**（不是悬起）：把三个键还原成进入前的事实，并销掉这一份还原点。"""
    priors = frame.data.get(_SKILL_KEYS_PRIOR)
    prior = priors.pop(key, None) if priors is not None else None
    if priors is not None and not priors:
        frame.data.pop(_SKILL_KEYS_PRIOR, None)
    if prior is None:
        return
    had_skill, skill_id, had_owner, owner, had_source, source_owner = prior
    if had_skill:
        frame.data[RUNNING_SKILL_KEY] = skill_id
    else:
        frame.data.pop(RUNNING_SKILL_KEY, None)
    if had_owner:
        frame.data["skill_owner"] = owner
    else:
        frame.data.pop("skill_owner", None)
    if had_source:
        frame.data[SKILL_SOURCE_OWNER_KEY] = source_owner
    else:
        frame.data.pop(SKILL_SOURCE_OWNER_KEY, None)


def dispatch_timing(
    host: Any,
    frame: Frame,
    timing: Timing,
    *,
    extra_instances: tuple[SkillInstance, ...] = (),
    ring: tuple[int, ...] | None = None,
) -> Control:
    """在 ``timing`` 上派发钩子：逐角色、一次选一条、选完重估；**第一个返回非 ``None``
    的钩子即短路**（与改造前同）。

    答案缓存键带上 :func:`~sgs.skills.damage_after.damage_point_index`（票 05）：逐点触发的
    时机里"第 1 点"与"第 2 点"是**两个**时机实例，非锁定技在每一轮各自问一次"是否发动"；
    其余时机里该序号恒为 0，键与既有形态逐字相同（M2 基准不受影响）。pass 游标
    （:data:`PASS_STATE_KEY`）用同一个键，故两个时机实例的轮次互不串味。

    ``extra_instances``（M5-05a）：本次派发额外参与的**临时实例**（失去装备派发用）；
    缺省为空 ⇒ 既有调用点的行为与集合逐字不变。
    """
    point = damage_point_index(frame)
    return _dispatch(
        host,
        frame,
        match=lambda instance: _matching_hooks(instance, timing, host, frame),
        timing=timing,
        key=timing.value if point == 0 else f"{timing.value}:{point}",
        extra_instances=extra_instances,
        ring=ring,
    )


def dispatch_seam(host: Any, frame: Frame, kind: SeamKind) -> Control:
    """在帧内接缝 ``kind`` 上派发；键是接缝名而**不是时机**（票 30）。

    发动询问仍发生在当前帧所处的时机里（接缝都嵌在 C2），故 ``timing`` 只作询问记录的
    语境；**答案缓存键与 pass 游标用接缝名**，与同时机上的真钩子互不串味。

    与 :func:`dispatch_timing` **共用** :func:`_dispatch`，故接缝候选同样带档、同样过
    "不升档 / 每技能一次"的闸门、同样逐角色（票 01 §6 的硬要求）。
    """
    return _dispatch(
        host,
        frame,
        match=lambda instance: _matching_seams(instance, kind, host, frame),
        timing=Timing.RESOLVE_BEFORE_EFFECT,
        key=f"seam:{kind.value}",
    )


# ---------------------------------------------------------------------------
# 发动形态（票 19 §5 / §6）：付不起的不进候选
# ---------------------------------------------------------------------------


def _default_plan(state: GameState, frame: Frame, instance: SkillInstance) -> ActivationPlan:
    del state, frame, instance
    return ActivationPlan()


AXE_SKILL_ID = "equip.axe"
"""【贯石斧】的技能 id（``equip.`` + 牌名 id）。

只在 :func:`_axe_own_card` 里用来把"这条装备技的实例"从 ``resolve_instances`` 里认出来，
**不是**牌名白名单——排除的是那张**装备牌的 id**（``SkillInstance.source.card_id``）。
"""


def _axe_own_card(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[int, ...]:
    """【贯石斧】成本步的**实体牌黑名单** = 这张技能对应的装备牌自己（W4-fix-3）。

    用户裁定（**偏离官方 FAQ**，见 `开发文档/06` §5「程序化约定与偏离一手」）：贯石斧**不能弃置自身**。身份取
    ``SkillInstance.source.card_id`` —— 即"这条装备技挂在哪张装备牌上"，**不写死牌名**：
    实例解析与技能生效读的是同一份真源，牌名 / 花色 / 牌 id 都不参与判据。
    """
    del frame, answers
    return tuple(
        int(instance.source.card_id)
        for instance in resolve_instances(state)
        if instance.owner == owner
        and instance.skill_id == AXE_SKILL_ID
        and instance.source.card_id is not None
    )


def _axe_plan(state: GameState, frame: Frame, instance: SkillInstance) -> ActivationPlan:
    """【贯石斧】：只有**自己的**【杀】被抵消、且**付得起两张牌**时才发动。

    票 09 起发动询问是**裸"是否发动"**（``available`` 保留）：成本（弃两张）由发动后的
    一步 ``PickCards`` 问，候选因此不再枚举 C(手牌 + 装备, 2) 张两张组合。判据 =
    :func:`~sgs.skills.flow.card_pool_size` 对 :data:`AXE_FLOW` 那一步此刻铺出的
    **过滤后**牌数 ≥ 2（与成本步**同源**，不写死）。

    W4-fix-3：那一步的池**排除武器自己**（:func:`_axe_own_card`，用户裁定、偏离官方
    FAQ）——所以"手里 1 张 + 武器自己"现在是**付不起**，连询问都不发。
    """
    step = AXE_FLOW.steps[0]
    assert isinstance(step, PickCards)  # 声明形状是编译期事实，写错要立刻炸
    available = (
        frame.data.get("source") == instance.owner
        and card_pool_size(state, instance.owner, step, frame=frame, owner=instance.owner) >= 2
    )
    return ActivationPlan(optional=True, available=available)


def _green_dragon_plan(state: GameState, frame: Frame, instance: SkillInstance) -> ActivationPlan:
    """【青龙偃月刀】：只有**自己的**【杀】被抵消、且**提供得起**一张【杀】时才发动。

    票 09 起发动询问是**裸"是否发动"**；票 14 起这一步问的是"**提供一张【杀】**"
    （``PickProvide``），故"付得起"的判据与那一步的候选面**同源**
    （:func:`provide_face`）：手里的实体【杀】（M5-05b-fix 起含火【杀】/ 雷【杀】——按
    【杀】族判据，见 :func:`~sgs.effects.satisfies_required`）∨ **任一转化技能此刻能转出的
    虚拟【杀】**（赵云的【闪】、【武圣】的红牌）。少了虚拟那一半，只有【闪】的赵云就
    **连询问都不发**——正是用户实机"青龙追问时想点龙胆却没有入口"的那一幕。
    """
    available = frame.data.get("source") == instance.owner and bool(
        provide_face(state, instance.owner, "slash", (Zone.HAND,))[0]
    )
    return ActivationPlan(optional=True, available=available)


def _double_sword_triggered(state: GameState, frame: Frame) -> bool:
    """【雌雄双股剑】该不该管**这次使用**：来源用一张【杀】指定了异性目标（M5-bugfix）。

    判据只看**使用**（``frame.data["card"]``）的牌型是不是【杀】族——含普通 / 火 / 雷与
    转化、虚拟产物（:func:`~sgs.effects.is_slash`）；**不是**牌名白名单。火攻等普通锦囊
    因此不得进那条选择（实机缺陷：双股剑对火攻也开出了"弃一张 / 令使用者摸一张"）。

    发动形态（``_double_sword_plan``）与钩子体（``_double_sword``）共用本函数：前者决定
    "要不要问是否发动"，后者在真正执行时再核一次同一条前提（锁定 / 直调路径也不漏）。
    """
    card = frame.data.get("card")
    source = frame.data.get("source")
    if source is None or card is None or not is_slash(behavior_for(card)):
        return False
    targets = tuple(frame.data.get("targets", ()))
    return any(_opposite_genders(state, source, target) for target in targets)


def _double_sword_plan(state: GameState, frame: Frame, instance: SkillInstance) -> ActivationPlan:
    available = frame.data.get("source") == instance.owner and _double_sword_triggered(
        state, frame
    )
    return ActivationPlan(optional=True, available=available)


def _ice_sword_plan(state: GameState, frame: Frame, instance: SkillInstance) -> ActivationPlan:
    del state
    available = frame.data.get("source") == instance.owner and _is_owner_slash_damage(
        frame, instance
    )
    return ActivationPlan(optional=True, available=available)


def _tieji_plan(state: GameState, frame: Frame, instance: SkillInstance) -> ActivationPlan:
    """马超【铁骑】（票 08）：只在**自己使用【杀】**的那次使用上问"是否发动"。

    与 :func:`_double_sword_plan` / :func:`_ice_sword_plan` 同姿态：非锁定技"付不起 / 不满足
    前提"时该技能连问都不该问。判据 = 本次使用的来源是该实例持有者、牌名是【杀】、且**确实
    指定了目标**——铁骑的判定只给"此【杀】指定的目标"打标签，别的使用与它无关。
    """
    del state
    card = frame.data.get("card")
    available = (
        frame.data.get("source") == instance.owner
        and card is not None
        and is_slash(behavior_for(card))
        and bool(frame.data.get("targets"))
    )
    return ActivationPlan(optional=True, available=available)


def _qilin_bow_plan(state: GameState, frame: Frame, instance: SkillInstance) -> ActivationPlan:
    target = frame.data.get("target")
    available = (
        frame.data.get("source") == instance.owner
        and _is_owner_slash_damage(frame, instance)
        and target is not None
        and bool(_mount_ids(state, target))
    )
    return ActivationPlan(optional=True, available=available)


ACTIVATION_PLANS: Mapping[str, Callable[[GameState, Frame, SkillInstance], ActivationPlan]] = (
    MappingProxyType(
        {
            "equip.axe": _axe_plan,
            "equip.green_dragon_blade": _green_dragon_plan,
            "equip.double_sword": _double_sword_plan,
            "equip.ice_sword": _ice_sword_plan,
            "equip.qilin_bow": _qilin_bow_plan,
            hero_skill_id("machao", "tieqi"): _tieji_plan,
            # 界马超【铁骑】（M6 票 04）：发动前提与标准版逐字相同（自己的【杀】指定了目标）。
            hero_skill_id("jie_machao", "tieqi"): _tieji_plan,
        }
    )
)
"""发动形态注册表：``skill_id`` → 形态构造函数；**模块级不可变**，缺省 = 裸"是否发动"。"""


def activation_plan(state: GameState, frame: Frame, instance: SkillInstance) -> ActivationPlan:
    """本实例在当前帧上的发动形态（缺省 = 裸询问、可选、无成本面）。

    **必选目标维度**（table-ux-overhaul 票 02 / :attr:`ActivationPlan.mandatory_targets`）：
    计划声明了目标候选而**一个都没有**时，这里把 ``available`` 压成 ``False`` —— B 类
    （强制生效非牌类）技能因此"没有合法目标就不进候选"。它与今天 flow 的必选目标步
    ``"cancel"`` 静默跳过**行为等价**：候选收集口不跑它、不写任何记录，只是不再往表现层
    的发动缓冲里记一条空转。没有声明该字段的技能（目前的全部技能）走同一条返回路径，
    行为一字不变。
    """
    builder = ACTIVATION_PLANS.get(instance.skill_id)
    if builder is None:
        plan = _default_plan(state, frame, instance)
    else:
        plan = builder(state, frame, instance)
    if plan.mandatory_targets is not None and not plan.mandatory_targets:
        plan = replace(plan, available=False)
    return plan


# ---------------------------------------------------------------------------
# 静态装备效果的回调（票 12 §4 的落位表）
# ---------------------------------------------------------------------------


def _own_slash(ctx: ModifierContext, *, holder: int | None) -> bool:
    """``holder`` 是否**持有一张【杀】**且它就是本次查询的牌。

    M5-05b 起按【杀】**家族**判据（:func:`~sgs.effects.is_slash` = 共享 ``count_key``）
    而不是产物牌型相等：火【杀】/ 雷【杀】与转化、虚拟【杀】因此也命中依赖本判据的四条
    装备效果——诸葛连弩的无次数限制、青釭剑的无视防具、方天画戟的最后一张手牌 +2、
    仁王盾的黑色【杀】无效。

    藤甲的"普通【杀】对你无效"**不**读本判据（`_VINE_ARMOR_IMMUNE_CARD_TYPES` 是
    **normal-only** 的牌型闭集，D9 / M5-05a）：家族判据与"是不是属性【杀】"方向相反，
    不能互换。
    """
    return (
        ctx.owner == holder
        and ctx.card is not None
        and is_slash(behavior_for(ctx.card))
    )


def _unlimited_slash(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """诸葛连弩：锁定技，你使用【杀】无次数限制（`A/flow_condition.txt:21`）。"""
    del state
    if not _own_slash(ctx, holder=ctx.subject):
        return current
    return None


def _mount_distance(step: int) -> Callable[[GameState, ModifierContext, Any], Any]:
    """坐骑改**座位距离**：客体系数 +1（防御马）/ 主体系数 −1（进攻马）（票 12 §Q22）。"""

    def handler(state: GameState, ctx: ModifierContext, current: Any) -> Any:
        del state
        affected = ctx.target if step > 0 else ctx.subject
        if affected is None or ctx.owner != affected:
            return current
        return current + step

    return handler


def _renwang_effectiveness(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """仁王盾：锁定技，**黑色的【杀】对你无效**（`A/flow_use.txt:79`）。

    【青釭剑】的"无视防具"通过在 ``EFFECTIVENESS`` 链上先置 ``ignore_armor`` 标志实现
    （票 07 §3 的窄结论：不建通用抑制机制）；**修饰器管道序**保证青釭剑（``equip.qinggang_sword``）
    先于仁王盾（``equip.renwang_shield``）执行。
    """
    del state
    if not current:
        return current
    if not _own_slash(ctx, holder=ctx.target):
        return current
    if ctx.flags.get("ignore_armor"):
        return current
    assert ctx.card is not None  # _own_slash 已保证
    color = ctx.card.color if ctx.card.color is not None else color_of_suit(ctx.card.suit)
    if color is Color.BLACK:
        return False
    return current


def _qinggang_ignore_armor(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """青釭剑：锁定技，你使用【杀】时**无视目标的防具**（`A/flow_use.txt:41`）。

    只压制"目标身上的防具"（``ctx.owner == ctx.subject``，即使用者自己的青釭剑），
    且只对【杀】生效；置的是链内旁路标志，不落任何状态（票 07 §3）。

    M5-05a 起同一条回调挂**三个挂点**：``EFFECTIVENESS``（仁王盾式"无效"）、
    ``DAMAGE_TAKE_AMOUNT`` 与 ``DAMAGE_CAP``（藤甲的火焰 +1、白银狮子的封顶）。
    "无视防具"是**防具的整体效果**，不只第一条链：:func:`~sgs.effects.damage_amount`
    只建**一个** ``ModifierContext``，三条链经 ``replace(ctx, role=...)`` 共用同一个
    可变 ``flags`` 字典——这里置一次就够，后两条链的防具回调读到的是同一份标志。
    **修饰器管道序**仍保证青釭剑在前（``equip.qinggang_sword`` 按 skill_id 排在防具之前），
    故第一次（``EFFECTIVENESS``）派发就把标志写进了共享字典。
    """
    del state
    if not _own_slash(ctx, holder=ctx.subject):
        return current
    ctx.flags["ignore_armor"] = True
    return current


def _qinggang_ignore_armor_condition(host: Any, frame: Frame) -> bool:
    """青釭剑的 ``USE_AFTER_DESIGNATE_TARGET`` 钩子条件：**这张【杀】是持有者用的**。

    修饰器版本用 ``ctx.owner`` 自校（``_own_slash``），钩子的条件拿不到实例，故读派发环在
    求值前写进 :data:`MATCH_OWNER_KEY` 的持有者，再与 ``frame.data["source"]`` 比对——
    与【铁骑】/【雌雄双股剑】的「关于我」判据同一条。牌名走【杀】**家族**判据（火 / 雷 /
    转化 / 虚拟【杀】同判，M5-05b），与三条伤害链上的修饰器版本**同源**。
    """
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    card = frame.data.get("card")
    return card is not None and is_slash(behavior_for(card))


def _qinggang_ignore_armor_tag(host: Any, frame: Frame) -> None:
    """青釭剑：给本次【杀】的**每个目标**打 ``Tag.ARMOR_IGNORED``（逐目标档，票 25）。

    这是"无视防具"在**候选面**上的那一半：伤害链的三条 ``Modifier`` 只能压防具的
    ``EFFECTIVENESS`` / ``DAMAGE_TAKE_AMOUNT`` / ``DAMAGE_CAP``，而【八卦阵】/ 卧龙【八阵】
    是 ``CANDIDATES`` **提供者**（"视为使用【闪】"发生在【闪】窗口、早于任何伤害链）。
    标签随本次使用（帧出栈）结构性消失，故「直到此【杀】结算结束」与【无双】的两张【闪】
    两处都成立；它不进记录流，47 条金录像逐字节不变。
    """
    del host
    for target in tuple(frame.data.get("targets", ())):
        add_tag(frame, Tag.ARMOR_IGNORED, target=target)


_VINE_ARMOR_IMMUNE_CARD_TYPES = frozenset({"slash", "barbarian_invasion", "arrow_barrage"})
"""藤甲"对你无效"的牌名闭集（D9：普通【杀】**按产物牌型** ``slash`` 判）。

火杀 / 雷杀是独立牌型，因此不在此列——不读伤害帧、不读 ``CardRef`` 属性，也不复用
:func:`~sgs.effects.is_slash`（那是【杀】**家族**判据，会把属性【杀】一起挡掉）。
"""


def _vine_armor_effectiveness(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """藤甲（一）：普通【杀】/【南蛮入侵】/【万箭齐发】对你**无效**（``EFFECTIVENESS``）。

    与【仁王盾】同款读法：``ctx.owner == ctx.target`` 只压自己身上的防具；链上先跑的
    【青釭剑】置了 ``ignore_armor`` 就整条让开（"无视防具"越过藤甲）。
    """
    del state
    if not current:
        return current
    if ctx.owner != ctx.target or ctx.card is None:
        return current
    if ctx.flags.get("ignore_armor"):
        return current
    if ctx.card.type in _VINE_ARMOR_IMMUNE_CARD_TYPES:
        return False
    return current


def _vine_armor_fire_bonus(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """藤甲（二）：你受到的**火焰**伤害 +1（``DAMAGE_TAKE_AMOUNT``，目标侧）。

    与（一）同一次查询里的旁路标志：``ignore_armor`` 为真时（青釭剑）这条 +1 也不生效。
    属性读 ``ctx.nature``（DAMAGE 帧的属性透传），不读牌面 / ``CardRef``。
    """
    del state
    if ctx.owner != ctx.target:
        return current
    if ctx.nature is not DamageNature.FIRE:
        return current
    if ctx.flags.get("ignore_armor"):
        return current
    return current + 1


def _silver_lion_damage_cap(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """白银狮子：你受到的伤害**最多 1 点**（``DAMAGE_CAP``，在加伤之后封顶）。

    ``DAMAGE_CAP`` 是 M5-05a 新加的第三个伤害数值挂点，:func:`~sgs.effects.damage_amount`
    在 ``DAMAGE_TAKE_AMOUNT`` 之后派发它，故古锭刀 / 酒 / 藤甲的加法都先落地。
    青釭剑的 ``ignore_armor`` 同样越过这条（防具的整体效果，M5-05a 的读法）。
    """
    del state
    if ctx.owner != ctx.target:
        return current
    if ctx.flags.get("ignore_armor"):
        return current
    return min(current, 1)


def _lost_this_equipment(card_type_id: str) -> HookCondition:
    """装备技能「失去**这张**装备」的触发条件（M5-05a 的装备技能用）。

    读本次 ``MOVE_AFTER`` 的载荷（:func:`~sgs.skills.move_after.move_event`）：
    ``from_zone == EQUIP`` ∧ 失去者 = 技能持有者（:data:`MATCH_OWNER_KEY`）∧
    **这批被移动的牌里就有这张牌**（按牌名 id 判——它决定了"失去的是不是它自己"）。

    **票 04 起读整条操作**：一次操作可以有多条移动（顶替 = 使用链的「手牌 → 处理区」+
    「旧装备 → 弃牌堆」+「新装备 → 装备区」），只读首条兼容字段会让"失去的是不是它自己"
    在顶替上永远为假（首条是新手牌那条）。故逐条 :func:`~sgs.skills.move_after.
    operation_steps` 找**从装备区离开、且含这张牌名**的那一步。

    这是装备技能与【枭姬】的关键差别：枭姬是"失去**任意**装备"，白银狮子只认**它自己**
    这一张。牌名 id 是装备技能 id 的派生源（``equip.<牌名 id>``），故这里与载体解析同键。
    """

    def condition(host: Any, frame: Frame) -> bool:
        del host
        # 延迟导入：``move_after`` 在 catalog **文件末尾**才并入技能表（模块级循环）。
        from .move_after import move_event, operation_steps

        move = move_event(frame)
        if move is None:
            return False
        owner = frame.data.get(MATCH_OWNER_KEY)
        if owner is None:
            return False
        return any(
            step.from_zone.zone is Zone.EQUIP
            and step.from_zone.seat == owner
            and any(card.type == card_type_id for card in step.cards)
            for step in operation_steps(move)
        )

    return condition


def _silver_lion_lost(host: Any, frame: Frame) -> Control:
    """失去白银狮子：**走正常 RECOVER 帧**回复 1 点（不直接改 HP），压完**让出**给子帧。

    压帧而不是原地写 ``hp``：回复量的修正（``RECOVER_AMOUNT``）、体力上限夹取与
    ``RECOVER_VALUE`` / ``RECOVER_AFTER`` 两个时机都仍由 :mod:`sgs.engine.steps` 的
    ``RECOVER`` 步骤表统一处理——与【桃】/【桃园结义】/主动技的回复是同一条流程。
    持有者 = :data:`skill_owner`（``_dispatch`` 在回调前写入）。

    **压帧 = 让出**（票 03）：本钩子是在**别人的效果体里**由移动内联派发的（界【苦肉】：
    弃一张牌 → 失去 1 点体力）。压完子帧若 ``return None``，那个效果体会以为"这次移动
    没事了"，接着把自己的帧压在 ``RECOVER`` **上面**——帧栈后进先出，回复因此被顶到后面
    （1 体力界黄盖先进濒死、求桃）。``"stay"`` 把控制权交回驱动循环：``_step`` 先
    ``_flush_pending_move``（续跑 = 重新派发本钩子，下面那条游标命中、零动作），再
    ``stack.step()`` 处理**栈顶**的 ``RECOVER`` ⇒ 回复先于效果体后续的动作。

    帧私有游标（``silver_lion:recovered:<这批牌>``）**在压帧之前**写：续跑会重入**同一次**
    移动的派发，没有游标就会压第二张 ``RECOVER``（回复两次）。键按**这批牌**分桶，与
    【枭姬】的 ``<skill>:act:<cards>`` 同款：同一帧里两次独立失去装备是两个时机实例，
    只按技能 id 分桶会让第二次读到第一次的游标而静默不回复。
    """
    owner = frame.data["skill_owner"]
    # 延迟导入：``move_after`` 在 catalog **文件末尾**才并入技能表（模块级循环）。
    from .move_after import move_event

    event = move_event(frame)
    key = "silver_lion:recovered:" + ",".join(
        str(card_id) for card_id in (event.card_ids if event is not None else ())
    )
    if frame.data.get(key):
        # 这次"失去装备"的时机已经做过（``_flush_pending_move`` 的续跑重入）。
        return None
    frame.data[key] = True
    host.push_frame(
        FrameKind.RECOVER,
        {"source": owner, "targets": (owner,), "card": None, "amount": 1},
        timing=Timing.RECOVER_VALUE,
    )
    return "stay"


def _scimitar_no_hand_bonus(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """古锭刀：你使用【杀】对**没有手牌**的目标造成伤害时，伤害 +1（M5-05a，来源侧）。

    挂点是 ``DAMAGE_DEAL_AMOUNT``，:func:`~sgs.effects.damage_amount` **只在
    ``chain=False`` 的源头帧**派发它，故传导帧不会把这一刀重算一遍（结构事实，回调里
    没有"这是不是传导"的分支）。"是不是【杀】"按 M5-04 的共享计数键判
    （:func:`~sgs.effects.is_slash`：普通 / 火 / 雷与转化、虚拟产物同族），不读具体牌名。
    """
    if ctx.owner != ctx.subject or ctx.target is None or ctx.card is None:
        return current
    if not is_slash(behavior_for(ctx.card)):
        return current
    if state.player(ctx.target).hand:
        return current
    return current + 1


def _halberd_same_target_pool(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """方天画戟的 ``TARGET_POOL`` 挂点：**池不改**（票 12 §4 的"合法性同标准"）。

    这是**有意的空操作**，不是漏删的死代码（W7 spec §3.2 明写"空操作保留"作
    "额外目标合法性同标准"的声明落点；W7-03 / D6 的复核保留它）。行为面由
    :func:`test_halberd_target_pool_is_unchanged_by_the_modifier`（池与是否装备方天无关）
    与 :func:`test_halberd_extra_targets_also_read_the_filtered_pool`（额外目标取自过滤后
    的池）两条**真实行为**断言钉住；声明形状另由 `test_hero_catalog` 的谓词复核。
    """
    del state, ctx
    return current


def _halberd_last_hand_card(state: GameState, player: int, card: CardRef) -> bool:
    """此牌是不是 ``player`` 的**最后一张手牌**（方天的触发条件，真 / 转化共用一份）。

    `A/glossary_gamecard.txt:103-105`："当你使用的【杀】是你最后的手牌时……"（使用前口径；
    2023 线下 / 界方天的"使用后无手牌"版本**不采用**，W7 spec §1.4）。两个分支同住这里，
    免得真牌与转化牌各写一份谓词：

    - **真牌**：手牌恰是这一张（``hand == (card_id,)``）；
    - **转化牌**：来源**恰好一张**、该来源是**实体牌**、且手牌恰是这一张来源
      （``hand == (source,)``，来源在手牌区因此是蕴含的）。多来源（【丈八蛇矛】）、
      装备区 / 判定区来源（【武圣】红牌、【龙胆】装备区【闪】）都返回 ``False``。

    三条 false 分支的**可达性不同**（W7-03 / H2 的订正）：【武圣】的装备区红牌是
    **自然局面**（如已装备的【赤兔】），谓词 false 分支在自然局可达，W7-02 的端到端测试
    就建在这个局面上；只有**龙胆的装备区【闪】**（【闪】不可能合法进入装备区）与
    **丈八两来源 + 方天**（同抢武器槽）不可达自然局，谓词分支保留、只在谓词级合成局面里
    测（W7 spec §0 第 9 条 / §3.7）。
    """
    hand = tuple(state.player(player).hand)
    if card.is_virtual:
        sources = card.virtual_sources
        if len(sources) != 1:
            return False
        source = sources[0]
        if source < 0:  # 来源必须是**实体牌**（虚拟牌再转化不构成"最后一张手牌"）
            return False
        return hand == (source,)
    return hand == (card.card_id,)


def _halberd_target_count(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """方天画戟：此【杀】是你**最后的手牌**时，最大目标数 +2（W7-01 的 ``TARGET_COUNT``）。

    `A/glossary_gamecard.txt:103-105`："可额外指定至多两个目标" ⇒ 额定 1 变成 1..3。
    这是**不询问的自动修正**（用户 Q8(b)），不是"额外目标步"；候选由
    :func:`sgs.effects.target_combos` 按 ``rated..max`` 一次枚举。
    """
    if not _own_slash(ctx, holder=ctx.subject):
        return current
    assert ctx.card is not None  # _own_slash 已保证
    if not _halberd_last_hand_card(state, ctx.subject, ctx.card):
        return current
    return current + 2


def _eight_diagrams_candidate(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """八卦阵：把你自己的 ``ActivateSkill`` 追加进"需要【闪】"的候选（票 10 §5.2 / 票 30）。

    ``ctx.owner == ctx.subject``（只在**需要者自己**的实例上追加）是**本技能自己的谓词**，
    不是平台约束：跨座位注入是合法用法（`03` §4「技能描述模型」的「技能定义 / 实例 / 派发的冻结面」小节，
    票 09 的【黄天】式形态会在这里写 ``ctx.owner != ctx.subject`` 的分支）。
    "每提供者只问一次"由**候选生成器**统一过滤 ``ctx.providers_used``（一处实现，不在这里重复）。
    选中才惰性判定（判定帧由响应窗口步骤压出，不在候选生成期）。

    **无视防具**（票 25）：``ctx.flags["ignore_armor"]`` 为真 ⇒ 本件防具的**效果**无效
    （OL 现行《青釭剑》「令其防具的效果无效直到此【杀】结算结束」）⇒ 连候选都不追加。
    flag 由 :func:`sgs.engine.steps._dodge_window` 从帧标签 ``Tag.ARMOR_IGNORED`` 抄进
    候选生成载荷，故判据只有一处，卧龙【八阵】读同一个键（:func:`sgs.skills.heroes._bazhen_candidate`）。
    """
    del state
    if ctx.scope is not CandidateScope.DODGE:
        return current
    if ctx.owner != ctx.subject:
        return current
    if ctx.flags.get("ignore_armor"):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _serpent_spear_sources(state: GameState, seat: int) -> tuple[int, ...]:
    """丈八蛇矛的**源池** = 手牌 ∪ 手牌等价区 ∪ 借来的手牌 ∪ 可用的牌堆顶。

    后三段由 :func:`~sgs.effects.hand_like_sources` 拼一次（与出牌阶段 / 响应窗口 / 求桃
    同一份判据），顺序与 ``_usable_hand`` 的四段一致（票 03 §要做什么 4 同一份来源池）；
    候选回调与 E2 的来源谓词（:func:`_serpent_spear_source_filter`）**只读这一处**，故
    "哪些牌能被丈八拿来配成一对"不可能有两份答案。**装备区不在池里**：丈八要的是两张
    手牌，蛇矛自己那张装备牌不能当材料。
    """
    return (
        *card_ids(state, seat, Zone.HAND),
        *hand_like_sources(state, seat),
    )


def _serpent_spear_source_filter(
    state: GameState, seat: int, product: str, sources: tuple[int, ...]
) -> bool:
    """丈八的 E2 来源谓词：**两张、都在它的源池里**（产物恒为【杀】）。

    没有这一条时，一套"两张牌当任意基本牌"的转化（首个载体 = 【翊赞】）会把丈八的
    "两张任意手牌"认成自己的、丈八也会把【翊赞】的"基本牌 + 装备牌"认成自己的
    （E2 裁定票 `.scratch/sp12-zhaotong-zhaoguang/issues/02-e2-conversion-attribution.md`）。
    """
    del product
    if len(sources) != 2:
        return False
    return source_available(
        state, tuple(sources), _serpent_spear_sources(state, int(seat))
    )


def _serpent_spear_candidate(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """丈八蛇矛：两张手牌当【杀】**使用或打出**（`A/flow_use.txt:19`，票 12 §Q21）。

    票 03 起本回调只是**共享候选构造器**的一组参数（两张手牌、目标牌名【杀】、
    ``PLAY`` + ``RESPOND``）——组合、目标池、次数链都在 ``skills/virtual.py`` 里，
    与 H 族四技能共用同一份，故"转化牌算不算有距离限制"这类判据不可能两处各写一份。

    源池住 :func:`_serpent_spear_sources`（与 E2 的来源谓词同一份）。
    """
    return (
        *current,
        *grouped_candidates(
            state,
            ctx,
            target_type_id="slash",
            cards=_serpent_spear_sources(state, ctx.subject),
            group_size=2,
            scopes=(CandidateScope.PLAY, CandidateScope.RESPOND),
        ),
    )


def _normal_slash(state: GameState, card_id: int) -> bool:
    """朱雀羽扇的**源筛选**：产物之外的牌型一律不收，只收 ``slash``（普通【杀】）。

    火【杀】/ 雷【杀】是**独立牌型**（D2 / D9），不能再被羽扇转化——否则产物属性会
    按来源递归漂移。"普通【杀】"因此是牌型相等，不是 :func:`~sgs.effects.is_slash`
    的家族判据：家族判据用于**产物能不能当【杀】**（接缝 / 响应 / 装备门控），
    两者方向相反，不能混用。
    """
    return state.card(card_id).type == "slash"


def _fan_is_normal_slash(state: GameState, card: Any) -> bool:
    """朱雀羽扇的触发条件：**普通【杀】**（牌型相等，不是杀族判据）。

    真实牌走 :func:`_normal_slash`（已登记的 normal-only 站点）；虚拟 / 转化牌按产物
    ``card.type == "slash"`` 判——武圣 / 龙胆 / 丈八蛇矛 / 武神的普通【杀】产物都能被
    再转成火【杀】（用户口径："无论是否转化、转化过几次、是否虚拟"）。
    """
    if card.is_virtual:
        return card.type == "slash"
    return _normal_slash(state, card.card_id)


def _fan_condition(host: Any, frame: Any) -> bool:
    """朱雀羽扇：**持有者自己使用**普通【杀】时问一次（不认"打出"，用户本轮裁定）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    card = frame.data.get("card")
    if card is None:
        return False
    return _fan_is_normal_slash(host.state, card)


def _fan_effect(host: Any, frame: Any) -> None:
    """把**这次使用的**普通【杀】换成虚拟火【杀】（来源 = 原牌的实体来源）。

    真实牌：来源 = 它自己；虚拟 / 转化牌：来源 = 它的 ``virtual_sources``（武神的红桃
    手牌、丈八的两张手牌……）；纯虚拟无来源：用 ``pure_virtual_card``。原牌仍按使用 / 打出
    收尾进弃牌堆（虚拟牌由 ``_move_virtual_sources`` 搬来源）。

    **替换后翻牌面**（bug-batch 2026q5 票 09）：卡牌事实在 ``start_use`` 压帧时就记下了
    （锚 = 那条帧记录），替换发生在它**之后**。纯虚拟【杀】的那条事实带着牌面（舞台 / 飞行
    用它画）⇒ 这里把最终产物翻进去，否则台上画替换前的牌型、语音也按旧牌型选。真实 /
    转化牌那条事实没有牌面（``card=None``），这个调用对它是零动作。
    """
    card = frame.data.get("card")
    if card is None:
        return None
    sources = tuple(card.virtual_sources) if card.is_virtual else (card.card_id,)
    if sources:
        frame.data["card"] = transformed_card(host.state, sources, "fire_slash")
    else:
        frame.data["card"] = pure_virtual_card(host.state, "fire_slash")
    refresh = getattr(host, "refresh_card_use_card", None)
    if refresh is not None:
        refresh(frame, frame.data["card"])
    return None


VERMILION_FAN_FLOW = SkillFlow(
    name="vermilion_feather_fan",
    steps=(),
    effect=zero_step_effect(_fan_effect),
)
"""朱雀羽扇的零步流水线：只问"是否发动"，确认后把帧里的牌换成火【杀】。"""


# ---------------------------------------------------------------------------
# 触发类装备效果（票 30）
# ---------------------------------------------------------------------------


def _opposite_genders(state: GameState, source: int, target: int) -> bool:
    """异性判据：两侧性别都已知且不同（M2 无武将 ⇒ 性别恒未知 ⇒ 恒假）。"""
    if source == target:
        return False
    left = state.player(source).gender
    right = state.player(target).gender
    return left is not None and right is not None and left is not right


def _is_owner_slash_damage(frame: Frame, instance: SkillInstance) -> bool:
    """这次伤害是**该实例持有者**用【杀】造成的吗（票 12 §Q12 的触发前提）。

    M5-05b-fix：按【杀】**家族**判据（:func:`~sgs.effects.is_slash`）——寒冰剑 / 麒麟弓
    对火【杀】/ 雷【杀】的伤害同样触发；非【杀】的渠道牌（锦囊 / 传导帧的渠道）仍不触发。
    """
    if frame.data.get("source") != instance.owner:
        return False
    card = frame.data.get("card")
    return card is not None and is_slash(behavior_for(card))


_ASK_DOUBLE_SWORD_DISCARD = "equip.double_sword.discard"
"""手写询问位置（票 22）：【雌雄双股剑】目标弃一张手牌的那次 ``ask_selection``。"""


def _double_sword(host: Any, frame: Frame) -> Control:
    """雌雄双股剑：你使用【杀】指定**异性**目标后，令其选择"弃一张手牌"或"你摸一张"。

    选择权在**目标**（票 12 §Q17）：选项 = 弃一张手牌 / 令你摸一张；目标无手牌时
    "弃一张手牌"**不进候选**（付不起的组合不进候选，票 19 §6）。多目标时逐个目标处理，
    游标存帧内 ``double_sword_cursor``。

    前提与 :func:`_double_sword_plan` **同源**（M5-bugfix）：必须是来源用【杀】指定了
    异性目标的那次使用——火攻等非【杀】的使用不进本循环。
    """
    source = frame.data.get("source")
    targets = tuple(frame.data.get("targets", ()))
    state = host.state
    if not _double_sword_triggered(state, frame):
        return None
    cursor = frame.data.get("double_sword_cursor", 0)
    while cursor < len(targets):
        target = targets[cursor]
        frame.data["double_sword_cursor"] = cursor
        if not _opposite_genders(state, source, target):
            cursor += 1
            continue
        moved_key = f"double_sword_moved:{target}"
        if frame.data.get(moved_key):
            # 票 11：这个目标的弃牌已经在挂起前搬走（``move_in_frame`` 派发失去牌后钩子时
            # 挂起）。续跑重新进入本函数时不能再用同一个 ``skill_id`` 问一次——目标的手牌
            # 可能已经空了，选项从 (discard_one, draw_one) 变成 (draw_one,) 会撞上帧内
            # 答案缓存护栏；这里直接推进游标（重入不重问）。
            cursor += 1
            frame.data["double_sword_cursor"] = cursor
            continue
        options = ("discard_one", "draw_one") if state.player(target).hand else ("draw_one",)
        answer = host.ask_option(
            frame,
            target,
            Timing.USE_AFTER_DESIGNATE_TARGET,
            skill_id="equip.double_sword",
            options=options,
        )
        if host.suspended(answer):
            return "stay"
        if answer.choice == "discard_one":
            picked = host.ask_selection(
                frame,
                owner=_ASK_DOUBLE_SWORD_DISCARD,
                key=f"double_sword:{target}",
                actor=target,
                timing=Timing.USE_AFTER_DESIGNATE_TARGET,
                spec=SelectionSpec(zones=(Zone.HAND,), total=(1, 1)),
                # 挑牌的人**就是**手牌持有者本人（票 09 / spec §1 #7）：``reveal_hand=True``
                # 让目标自己的手牌铺成**可见槽**——「挑牌者就是手牌持有者本人」正是
                # `engine/game.py:selection_face` 文档串里点名本技能的用法。漏传时槽位
                # `card=None` + 位置打乱，界面因此落进"未知区域只有位置"那张面。
                build_face=lambda: host.selection_face(target, (Zone.HAND,), reveal_hand=True),
            )
            if host.suspended(picked):
                return "stay"
            if picked:
                frame.data[moved_key] = True
                if (
                    host.move_in_frame(
                        frame,
                        state.refs(picked),
                        to_zone=ZoneRef(Zone.DISCARD),
                        reason=MoveReason.DISCARD,
                        owner=target,
                        actor=target,
                    )
                    == "stay"
                ):
                    # 成本移动内联挂起（【连营】一类的"失去牌后"会提问）：让出控制权，
                    # 由挂起的派发先消费那条应答（票 14 §1）。``moved_key`` 已落 ⇒ 续跑
                    # 在循环顶部跳过该目标（票 11）。
                    return "stay"
        else:
            # 这一摸可能触发【清俭】并挂起（票 24：摸牌算获得）：游标先落，挂起原样上抛。
            cursor += 1
            frame.data["double_sword_cursor"] = cursor
            if host.draw_for_hand(frame, source, 1) == "stay":
                return "stay"
            continue
        cursor += 1
        frame.data["double_sword_cursor"] = cursor
    return None


_ASK_ICE_SWORD_DISCARD = "equip.ice_sword.discard"
"""手写询问位置（票 22）：【寒冰剑】逐轮弃牌的那次 ``ask_selection``。"""


def _ice_sword(host: Any, frame: Frame) -> Control:
    """寒冰剑：你使用【杀】造成伤害时，**防止此伤害**并依次弃置目标的两张牌。

    "防止伤害"由**帧标签 ``PREVENTED``**（票 12 §Q15；票 08 起住帧标签袋）承担：
    跳体力扣减、不新增 delta / 时机；"依次"⇒ 逐张单询问（票 19 §7），池空则跳过剩余次数。

    **票 16 裁定：保持手写（选项 b）**，多轮原语经第三个消费者评估后仍**不落**
    （前两次见票 10 的 ``## Answer`` 与 ``design.md`` §10）。举证标准与票 10 同级，逐条：

    1. **契约冲突**：``SkillFlow`` 的中心契约是"步骤只收集、提交点才生效 + 取消零副作用"，
       而"两轮不能选同一张牌"**只能**由"第 1 轮立即搬走"实现 —— 落一个循环步骤等于给
       流水线加**第二套提交语义**（已提交轮不回滚），并触碰 A 族 / 【反馈】/【流离】/
       装备各条共享的那条契约；
    2. **重入游标**：进度无论如何要留在技能里（挂起续跑要靠帧私有 ``ice_sword_done``
       认出"这张已经搬过"），即便有循环步骤也删不掉；
    3. **候选收益为零**：发动形态本来就是裸"是否发动"（没有成本 / 载荷烘进候选），
       迁移不减少任何候选；
    4. **第三个消费者仍不同源**：【遗计】轮内是"选剩余亮牌（可选 ``Pass`` 收尾）→ 选收牌
       角色 → 立即搬"、缓存键按**点号 + 轮号**；【雌雄】按**目标**推进、应答者是每个目标、
       轮内是"选项 → 条件选牌 → 立即搬 / 摸"。给两者落一个原语要同时加四轴，而轮内键形状
       必须各自保留 ⇒ 记成**后置重构候选**（等轮次形状真正同源的消费者出现再抽）。

    **"每轮提交"语义**（票 16 定形；下面这个帧内游标循环是它的实现与唯一真源）：

    - 帧内游标 ``ice_sword_done`` = **已提交**的轮数；**每轮立即搬牌**（提交点 = 这一次
      ``move_in_frame``），故第 1 轮搬走的那张不出现在第 2 轮的面里；
    - 游标在**搬牌之前**前进：这次搬牌可能内联派发"失去牌后"（目标若是孙尚香，掉装备就是
      【枭姬】）并挂起，重入时据此跳过已搬的这张（票 14 §1）；
    - 每轮一个**独立缓存键** ``ice_sword:<轮>``：选择面只构造一次、重入复用，重入既不重发
      上一轮的询问、也不重放已提交的轮（``"stay"`` 照透传）；
    - 任何出口（``has_zone_cards`` 判空 / 这一轮没有答案 / 挂起后续跑）都**只停循环**、
      **不回滚已提交的轮次**。寒冰剑的轮内**没有 ``Pass`` 候选**（``optional=False``：
      弃置两张是强制的），"可选 ``Pass`` 收尾"这一档属【遗计】那条手写循环；
    - 入口的 ``add_tag(frame, Tag.PREVENTED)`` **只置一次**（重复置入幂等），重入**不因它
      短路** —— 否则本次选择询问的应答会没人消费而串到下一个询问。

    钉住各条款的用例：``tests/test_skills.py`` 的
    ``test_ice_sword_two_rounds_cannot_pick_the_same_card``（立即搬 / 第二轮面里没有它）、
    ``test_ice_sword_round_two_asks_again_after_an_inline_suspension``（重入不短路 + 每轮
    独立键 + 轮内无 ``Pass``）、
    ``test_ice_sword_a_round_without_an_answer_stops_the_loop_and_keeps_the_committed_round``、
    ``test_ice_sword_a_suspended_move_resumes_at_the_next_round_without_replaying_it``、
    ``test_ice_sword_asks_nothing_when_the_target_has_no_cards``。
    """
    if frame.data.get("ice_sword_finished"):
        return None
    target = frame.data.get("target")
    if target is None:
        return None
    # 帧标签袋里的"已防止"标志（票 12 §Q15；票 08 起住帧标签袋）：只置一次；重入时
    # **不因它短路**，否则本次选择询问的应答会没人消费而串到下一个询问
    # （"每提供者只问一次"的代价）。
    add_tag(frame, Tag.PREVENTED)
    done = frame.data.get("ice_sword_done", 0)
    while done < 2:
        if not host.has_zone_cards(target):
            break
        picked = host.ask_selection(
            frame,
            owner=_ASK_ICE_SWORD_DISCARD,
            key=f"ice_sword:{done}",
            actor=frame.data.get("skill_owner"),
            timing=Timing.DAMAGE_DEAL,
            spec=SelectionSpec(zones=(Zone.HAND, Zone.EQUIP), total=(1, 1)),
            build_face=lambda: host.selection_face(target, (Zone.HAND, Zone.EQUIP)),
        )
        if host.suspended(picked):
            return "stay"
        if not picked:
            break
        # 游标在**搬牌之前**前进：这次弃置可能内联派发"失去牌后"并挂起（目标若是孙尚香
        # 掉装备就是【枭姬】），重入时据此跳过已搬的这一张（票 14 §1）。
        frame.data["ice_sword_done"] = done + 1
        if (
            host.move_in_frame(
                frame,
                host.state.refs(picked),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=target,
                actor=target,
            )
            == "stay"
        ):
            return "stay"
        done += 1
    frame.data["ice_sword_finished"] = True
    return None


def _mount_ids(state: GameState, seat: int) -> tuple[int, ...]:
    return tuple(
        card_id
        for card_id in state.player(seat).equip
        if state.card(card_id).slot in (SlotKind.HORSE_DEFENSE, SlotKind.HORSE_OFFENSE)
    )


def _qilin_bow_target_face(
    state: GameState, frame: Frame, owner: int, answers: FlowAnswers
) -> int | tuple[()]:
    """【麒麟弓】的选取面铺谁的区 = 这次伤害的目标（票 10）。

    沿用票 07 给 ``face`` 的**空元组**档（"这一步此刻不存在"）：帧上没有目标时一个询问
    都不发（与 :func:`_liuli_cost_face` 同形），而不是把座位 ``0`` 当成目标。
    """
    del state, owner, answers
    target = frame.data.get("target")
    return () if target is None else int(target)


def _qilin_bow_target_seats(
    state: GameState, frame: Frame, owner: int, answers: FlowAnswers
) -> tuple[()] | tuple[int]:
    """公开区选牌面的**座位维**（R16 ①）：槽位全在目标的装备区 ⇒ 声明它，前端才走
    ``public-zone-pick``（牌桌直选），不会落回提示区的卡牌选项。

    与 :func:`_qilin_bow_target_face` 同一份空元组档：帧上没有目标 ⇒ 这一步不存在。
    """
    del state, owner, answers
    target = frame.data.get("target")
    return () if target is None else (int(target),)


def _qilin_bow_effect(host: Any, frame: Frame, answers: FlowAnswers) -> Control:
    """提交点：弃掉步 1 选中的那张**坐骑**。

    ``qilin_bow_done`` 在**搬牌之前**落（与迁移前逐字同形），故重入时上面的短路接手、
    同一张坐骑只弃一次。"内联挂起就让出控制权"（票 14 §1）：目标若是孙尚香，掉坐骑触发
    【枭姬】会提问，``"stay"`` 必须透传。
    """
    target = frame.data.get("target")
    if target is None or frame.data.get("qilin_bow_done"):
        return None
    frame.data["qilin_bow_done"] = True
    picks = tuple(answers["card"])
    if not picks:
        return None
    return host.move_in_frame(
        frame,
        host.state.refs(picks),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=target,
        actor=frame.data.get("skill_owner"),
    )


QILIN_BOW_FLOW = SkillFlow(
    name="qilin_bow",
    steps=(
        PickCards(
            zones=(Zone.EQUIP,),
            lo=1,
            hi=1,
            # **有意保留现状**（票 10 §要做什么）：迁移前的选牌没有 ``Pass``，"取消"的
            # 唯一出口是发动询问那一道（答 ``Pass`` ⇒ 一个询问都不发）。
            optional=False,
            key="card",
            # 帧内询问缓存键沿用迁移前的 ``"qilin_bow"``（``ask_selection`` 的既有键），
            # 故重入不重发、记录流除步骤归属外一行不变。
            cache_key="qilin_bow",
            face=_qilin_bow_target_face,
            # 公开区（目标的装备区）⇒ 声明座位维 `seats`：前端 `isPublicZonePick` 在牌桌上
            # 直选（R16 ①），不在提示区铺一排卡牌选项。
            seats=_qilin_bow_target_seats,
            # 选取面只铺目标的**坐骑槽**（票 10 的原语加法）：坐骑是六个不同牌名共用的
            # 槽位种类，牌名白名单表达不了，故给 ``PickCards`` 加 ``slot_kinds``。
            slot_kinds=(SlotKind.HORSE_DEFENSE, SlotKind.HORSE_OFFENSE),
        ),
    ),
    effect=_qilin_bow_effect,
)
"""【麒麟弓】的一步流水线（票 10）：[发动询问] → 弃目标装备区的一张坐骑。

迁移前这条技能的选取面由 ``_mount_face`` **自铺**（技能层自己拼槽位）；迁移后由
``PickCards`` 的 ``slot_kinds`` 过滤表达
（与票 09 的 ``card_types`` 同一条链路：同步过滤 ``slots`` / ``card_ids``、``hi=None``
的上限按过滤后的池重算、铺面仍惰性）。``available`` 判据（目标有坐骑）留在
:func:`_qilin_bow_plan`，不在步骤里再判一遍。
"""


def _green_dragon_effect(host: Any, frame: Frame, answers: FlowAnswers) -> Control:
    """提交点：把步 1 选中的那张【杀】（实体或**转化出来的**）**继续使用**。

    续杀"目标不变、不计次数、不限距离"（`A/flow_condition.txt:66-67`）由三步事实表达：
    目标**直接沿用原【杀】的目标**（不再走 ``check_targets`` ⇒ 距离/目标池一概不重算）、
    ``counts=False``（票 12）、``gdb_used`` 只落一次（每张【杀】只给一次机会，重入由上面
    的短路接手）。

    步 1 的答案是 **``CardRef``**（票 14）：【龙胆】的【闪】当【杀】、【武圣】的红牌当【杀】
    与手牌里的实体【杀】在这里**没有分岔**——都是"一张要用的【杀】"，来源实体牌的移动由
    使用链的 ``_move_virtual_sources`` 负责。
    """
    owner = frame.data.get("skill_owner")
    if frame.data.get("gdb_used") or frame.data.get("source") != owner:
        return None
    picks = tuple(answers["card"])
    if not picks:
        return None
    frame.data["gdb_used"] = True
    host.start_use(
        picks[0],
        source=owner,
        targets=tuple(frame.data.get("targets", ())),
        use_timing=Timing.RESOLVE_BEFORE_EFFECT,
        counts=False,
    )
    return "stay"


GREEN_DRAGON_FLOW = SkillFlow(
    name="green_dragon_blade",
    steps=(
        PickProvide(
            type_id="slash",
            # 与池**同源**（W4-3 的区域默认）：面里的来源除了手牌实体【杀】，还有
            # 【龙胆】/【武圣】从**装备区**转出来的【杀】（红牌 / 【闪】），故这里必须是
            # 手牌 ∪ 装备。判定区不在默认档里，池里也不会出现它（W4 评审处置 C.6 前的
            # `(HAND,)` 与池不符：`Step.zones` 会少报装备区来源）。
            zones=(Zone.HAND, Zone.EQUIP),
            lo=1,
            hi=1,
            # **有意保留现状**（票 09 §要做什么）：这一步没有 ``Pass``，"取消"的唯一出口是
            # 发动询问那一道（答 ``Pass`` ⇒ 一个询问都不发）。
            optional=False,
            key="card",
            # **历史**（票 21）：同一个【杀】帧里【流离】的成本步也是 ``key="card"`` 的
            # ``PickCards``，两者共用缓存键时本步会命中前者的答案——那份答案来自**另一份
            # 面**，``refs`` 里没有 ⇒ ``KeyError``。票 21 用一个本步独有的 ``cache_key``
            # 躲开它；票 22 起跨步骤隔离由**询问位置** ``(flow.name, index)`` 承担，这个
            # ``cache_key`` 因此只剩"本步的询问名"这一层含义，保留它是为了不动既有的
            # 询问记录与前端文案（``key`` 仍是 ``"card"``，效果读 ``answers["card"]``）。
            cache_key="green_dragon_blade",
        ),
    ),
    effect=_green_dragon_effect,
)
"""【青龙偃月刀】的一步流水线（票 09；票 14 换成"提供一张【杀】"）：[发动询问] → 提供一张【杀】 → 继续使用。

票 09 前，这张【杀】是**烘进发动询问候选**的载荷（每张手牌【杀】一条候选）；
票 09 把成本下沉成 ``SELECT_CARDS`` 步；票 14 把这一步换成 :class:`PickProvide`——
候选面 = 手牌里的实体【杀】**＋各转化技此刻能转出的虚拟【杀】**（赵云的【闪】、
【武圣】的红牌，区域默认 = 手牌 ∪ 装备，**不含**判定区），故"青龙追问时再点龙胆/武圣"
这条用户口径有了落点。
"""


def _axe_effect(host: Any, frame: Frame, answers: FlowAnswers) -> Control:
    """提交点：弃掉步 1 选中的两张牌，再打帧标签 ``SAVED``（"此【杀】依然造成伤害"）。

    ``resolve_before_effect`` 据此**跳过"生效前 / 生效时"、直进"生效后"**（票 12 Q16；
    标志自票 08 起住帧标签袋）。两张牌可跨手牌 / 装备区，故按来源区分别移动
    （:func:`_move_by_source`）。

    成本的搬牌可能内联挂起（失去牌触发【连营】/【枭姬】一类）；``axe_used`` 只在**成本
    搬完之后**落（与迁移前逐字同形），重入时据此短路。
    """
    owner = frame.data.get("skill_owner")
    if owner is None or frame.data.get("source") != owner or frame.data.get("axe_used"):
        return None
    cards = tuple(answers["card"])
    if not cards:
        return None
    if _move_by_source(
        host,
        frame,
        cards,
        to_zone=ZoneRef(Zone.DISCARD),
        owner=owner,
        key="axe:cost",
    ) == "stay":
        return "stay"
    frame.data["axe_used"] = True
    add_tag(frame, Tag.SAVED)
    return None


AXE_FLOW = SkillFlow(
    name="axe",
    steps=(
        PickCards(
            zones=(Zone.HAND, Zone.EQUIP),
            lo=2,
            hi=2,
            # **有意保留现状**（票 09 §要做什么）：迁移前的两张组合没有 ``Pass``，
            # "取消"的唯一出口是发动询问那一道。
            optional=False,
            key="card",
            # W4-fix-3（用户裁定，偏离官方 FAQ）：成本池排除**这张技能对应的装备牌自己**。
            exclude_cards=_axe_own_card,
        ),
    ),
    effect=_axe_effect,
)
"""【贯石斧】的一步流水线（票 09）：[发动询问] → 弃两张牌（手牌 / 装备区） → 打 ``SAVED``。

票 09 前，两张牌是**烘进发动询问候选**的全部 C(n,2) 组合（手牌 + 装备一多就是成百条
按钮）；迁移后发动询问回到裸"是否发动"（``available`` = 自己的【杀】被抵消 + 弃得起
两张），成本改由 ``PickCards`` 问。成本搬牌与帧标签仍只在提交点发生（N6）。

W4-fix-3：那一步的池**排除武器自己**（:func:`_axe_own_card`）——用户裁定，**偏离官方
FAQ**（见 `开发文档/06` §5「程序化约定与偏离一手」的账本行）；清单候选、铺面、
``hi=None`` 上限、校验器四处
读同一份黑名单。
"""


def _move_by_source(
    host: Any,
    frame: Frame,
    card_ids: tuple[int, ...],
    *,
    to_zone: ZoneRef,
    owner: int,
    key: str,
    reason: MoveReason = MoveReason.DISCARD,
    actor: int | None = None,
) -> Control:
    """把一批选中的牌按**来源区**分组移动：一次 ``move_card`` 只能有一个来源区。

    【贯石斧】的成本可以跨手牌与装备区（`A/flow_move.txt:33-39`），故逐来源区各发一条
    ``card_move``；分组用 ``dict``（插入序确定），顺序逐种子可复现。

    **让出控制权（票 14 §1）**：成本移动可能内联派发 `MOVE_AFTER` 并挂起（例如
    【枭姬】的持有者弃掉自己的装备），`"stay"` 必须透传；帧私有游标 ``key`` 让重入
    只搬还没搬的组。

    ``reason`` / ``actor``（feng-yujin 票 01 的加法，缺省 = 既有的"弃置 / 操使者 = 归属者"
    一字不改）：【节钺】选项 1 把跨来源区的**若干张自己的牌交给目标**（``PUT``、
    ``owner`` = 目标、``actor`` = 发动者）——同一个"按来源区分组"的实现，不必抄第二份。

    **整批 = 一个操作、一次派发**（shan-shenzhaoyun 票 03 / spec D3）：手牌 + 装备区一次
    弃置（【制衡】/【贯石斧】）/ 一次交（【节钺】）是**一次因果操作里的两条移动**，
    ``MOVE_AFTER`` 在两条都落地之后只派发一次——票 03 之前是每组各派发一次，钩子会把
    "弃一张手牌"与"弃一张装备"读成两次失去。故这里用 ``begin_operation`` /
    ``end_operation`` 把循环里的每次 ``move_in_frame`` 登记进同一条操作（见
    ``Engine.begin_operation``）。

    **游标要活到 ``end_operation`` 之后**：``plan`` / ``done`` 两个帧私有键在**派发成功之前
    都留着**——派发挂起时本函数返回 ``"stay"``，承载帧会原地重入，那一次若看不到游标就会
    从头再搬一遍（``move_in_frame`` 的操作身份只兜得住"这次操作里的步骤"，兜不住"键没了
    就重算计划"）。
    """
    if not card_ids:
        return None
    plan_key = f"{key}:plan"
    done_key = f"{key}:done"
    plan = frame.data.get(plan_key)
    if plan is None:
        groups: dict[ZoneRef, list[int]] = {}
        for card_id in card_ids:
            groups.setdefault(locate(host.state, card_id), []).append(card_id)
        plan = tuple(tuple(ids) for ids in groups.values())
        frame.data[plan_key] = plan
    index = frame.data.get(done_key, 0)
    host.begin_operation(None, owner if actor is None else actor, frame=frame)
    while index < len(plan):
        frame.data[done_key] = index + 1
        control = host.move_in_frame(
            frame,
            host.state.refs(plan[index]),
            to_zone=to_zone,
            reason=reason,
            owner=owner,
            actor=owner if actor is None else actor,
        )
        if control == "stay":
            return "stay"
        index += 1
    if host.end_operation(frame=frame) == "stay":
        return "stay"
    frame.data.pop(plan_key, None)
    frame.data.pop(done_key, None)
    return None


def _equip(
    card_type_id: str,
    *,
    locked: bool,
    requirement: str = "",
    modifiers: tuple[Modifier, ...] = (),
    hooks: tuple[Hook, ...] = (),
    seams: tuple[Seam, ...] = (),
    virtual_type_ids: tuple[str, ...] = (),
    virtual_source_counts: tuple[int, ...] = (1,),
    virtual_source_filter: VirtualSourceFilter | None = None,
    step_requirements: Mapping[str, str] | None = None,
    preactivated: bool = False,
    virtual_slot: SlotKind | None = None,
    supply: Supply | None = None,
) -> SkillDef:
    """按牌名 id 造一条装备技能定义（``skill_id = "equip." + 牌名 id``，票 09 §1）。

    ``step_requirements``（票 09）：走步骤流水线的装备技逐步的"需要做什么"，与其余各族的
    :attr:`SkillDef.step_requirements` 同一形态（缺省 ``None`` = 不分步，既有 15 条定义
    一字不改）。``preactivated``（W4-2）：已迁到预发动的接缝技（【青龙偃月刀】/【贯石斧】）
    翻这个位——被动入口的清单随 ``SkillActivationQuery.preactivation`` 下发，成本由
    复合动作一次提交（骨架候选是"是否发动"那一问，保留）。
    ``virtual_source_counts``（W4-3 / shan-shenzhaoyun 票 05）：虚拟牌候选每次消耗几张来源
    牌——【丈八蛇矛】是 ``(2,)``，其余（含一切非转化技）恒 ``(1,)``；可变张数用多元素元组
    （票 08【龙魂】的 ``(1, 2)``）。清单归属据此区分"两张来源的【杀】是谁转出来的"。
    ``supply``（need-card-supply 票 01）：这张装备作为"需要牌"提供者时能提供什么
    （【八卦阵】= 无色无点数的虚拟【闪】；其余装备没有这一面 ⇒ 缺省 ``None``）。
    ``virtual_slot``（huo-wolong-yanliang 票 01）：这张装备**被"视为装备"时占哪个槽位**
    （"视为装备着【八卦阵】"类技能的读侧）。缺省 ``None`` = 既有 22 条定义一字不改；今天
    唯一声明者是【八卦阵】（防具）。它只被 :func:`is_equipped` 的虚拟授予那一半读到。
    """
    return SkillDef(
        skill_id=f"equip.{card_type_id}",
        locked=locked,
        carrier=CarrierKind.EQUIPMENT,
        hooks=hooks,
        modifiers=modifiers,
        seams=seams,
        requirement=requirement or None,
        step_requirements=step_requirements,
        virtual_type_ids=virtual_type_ids,
        virtual_source_counts=virtual_source_counts,
        virtual_source_filter=virtual_source_filter,
        preactivated=preactivated,
        virtual_slot=virtual_slot,
        supply=supply,
    )


_DISTANCE_PLUS_ONE = (Modifier(ModifierPoint.DISTANCE, _mount_distance(1)),)
_DISTANCE_MINUS_ONE = (Modifier(ModifierPoint.DISTANCE, _mount_distance(-1)),)

_SKILL_DEFS: tuple[SkillDef, ...] = (
    # 9 名武器 / 10 实体张（诸葛连弩 ×2）
    _equip(
        "crossbow",
        locked=True,
        requirement="出牌阶段使用【杀】无次数限制",
        modifiers=(Modifier(ModifierPoint.COUNT_LIMIT, _unlimited_slash),),
    ),
    _equip(
        "qinggang_sword",
        locked=True,
        requirement="使用【杀】时无视目标的防具",
        # 票 25：三条伤害链之外再挂一个**时机钩子**——「无视防具」的候选面那一半
        # （【八卦阵】/【八阵】的"视为使用【闪】"）要在【闪】窗口之前就写进帧标签。
        hooks=(
            Hook(
                Timing.USE_AFTER_DESIGNATE_TARGET,
                handler=_qinggang_ignore_armor_tag,
                condition=_qinggang_ignore_armor_condition,
            ),
        ),
        modifiers=(
            Modifier(ModifierPoint.EFFECTIVENESS, _qinggang_ignore_armor),
            Modifier(ModifierPoint.DAMAGE_TAKE_AMOUNT, _qinggang_ignore_armor),
            Modifier(ModifierPoint.DAMAGE_CAP, _qinggang_ignore_armor),
        ),
    ),
    _equip(
        "double_sword",
        locked=False,
        requirement="选择：弃一张手牌 / 令使用者摸一张",
        hooks=(Hook(Timing.USE_AFTER_DESIGNATE_TARGET, _double_sword),),
        step_requirements={"card": "由目标选择弃置一张手牌"},
    ),
    _equip(
        "green_dragon_blade",
        locked=False,
        requirement="选择一张【杀】继续使用",
        seams=(Seam(SeamKind.SLASH_CANCELED, flow=GREEN_DRAGON_FLOW),),
        step_requirements={"card": "提供一张【杀】继续使用（目标不变；可发动转化技）"},
        preactivated=True,
    ),
    _equip(
        "serpent_spear",
        locked=False,
        requirement="选择两张手牌当【杀】使用或打出",
        modifiers=(Modifier(ModifierPoint.CANDIDATES, _serpent_spear_candidate),),
        virtual_type_ids=("slash",),
        virtual_source_counts=(2,),
        virtual_source_filter=_serpent_spear_source_filter,
    ),
    _equip(
        "axe",
        locked=False,
        requirement="弃两张牌，令被抵消的【杀】依然造成伤害",
        seams=(Seam(SeamKind.SLASH_CANCELED, flow=AXE_FLOW),),
        step_requirements={"card": "弃置两张牌（手牌 / 装备区）令此【杀】依然造成伤害"},
        preactivated=True,
    ),
    _equip(
        "halberd",
        locked=False,
        requirement="最后一张手牌【杀】可指定至多 3 个目标",
        modifiers=(
            Modifier(ModifierPoint.TARGET_POOL, _halberd_same_target_pool),
            Modifier(ModifierPoint.TARGET_COUNT, _halberd_target_count),
        ),
    ),
    _equip(
        "qilin_bow",
        locked=False,
        requirement="弃置目标装备区里的一匹坐骑",
        hooks=(Hook(Timing.DAMAGE_DEAL, flow=QILIN_BOW_FLOW),),
        step_requirements={"card": "弃置目标装备区里的一匹坐骑（只能选坐骑）"},
        # M6 票 23 报障：与【青龙偃月刀】/【贯石斧】同档——首步铺目标的**装备区**（公开区域，
        # 坐骑是可见的），`_qilin_bow_plan` 的 `available` 又保证目标确有坐骑 ⇒ 清单恒渲得出。
        # 不翻的后果是界面死路：清单在、开关没开 ⇒ 画不出「进入预发动」。
        preactivated=True,
    ),
    _equip(
        "ice_sword",
        locked=False,
        requirement="防止此伤害，并依次弃置目标的两张牌",
        hooks=(Hook(Timing.DAMAGE_DEAL, _ice_sword),),
        step_requirements={"card": "依次弃置目标的两张牌（手牌 / 装备区）"},
    ),
    # 3 防具
    _equip(
        "eight_diagrams",
        locked=False,
        requirement="判定为红则视为使用【闪】",
        modifiers=(Modifier(ModifierPoint.CANDIDATES, _eight_diagrams_candidate),),
        # need-card-supply 票 01：候选期能提供什么 = **无色无点数**的虚拟【闪】。花色 / 点数
        # 恒无 ⇒ 确定地不满足任何花色 / 点数需求（spec §3-3）；它不因"候选期看不到"而置灰。
        supply=Supply(product="dodge", kind="virtual"),
        # 被"视为装备"时占**防具**槽（huo-wolong-yanliang 票 01；读侧 = is_equipped）：
        # 卧龙诸葛【八阵】的牌面就是"视为装备着【八卦阵】"，故这条装备技能必须回答
        # "它算哪个槽位的防具"。本批**不**产出虚拟授予（八阵走候选模型），这一位只让
        # `is_equipped` 在将来真出现虚拟授予时答得对。
        virtual_slot=SlotKind.ARMOR,
    ),
    _equip(
        "renwang_shield",
        locked=True,
        requirement="黑色【杀】对你无效",
        modifiers=(Modifier(ModifierPoint.EFFECTIVENESS, _renwang_effectiveness),),
    ),
    # 6 坐骑：−1 进攻马（赤兔 ♥5）/ +1 防御马（绝影 ♠5）/ +1 防御马（的卢 ♣5）/
    # +1 防御马（爪黄飞电 ♥K）/ −1 进攻马（大宛 ♠K）/ −1 进攻马（紫骍 ♦K）
    _equip(
        "chitu",
        locked=True,
        requirement="计算与其他角色的距离时 -1",
        modifiers=_DISTANCE_MINUS_ONE,
    ),
    _equip(
        "jueying",
        locked=True,
        requirement="其他角色计算与你的距离时 +1",
        modifiers=_DISTANCE_PLUS_ONE,
    ),
    _equip(
        "dilu",
        locked=True,
        requirement="其他角色计算与你的距离时 +1",
        modifiers=_DISTANCE_PLUS_ONE,
    ),
    _equip(
        "zhuahuang_feidian",
        locked=True,
        requirement="其他角色计算与你的距离时 +1",
        modifiers=_DISTANCE_PLUS_ONE,
    ),
    _equip(
        "dawan",
        locked=True,
        requirement="计算与其他角色的距离时 -1",
        modifiers=_DISTANCE_MINUS_ONE,
    ),
    _equip(
        "zixing",
        locked=True,
        requirement="计算与其他角色的距离时 -1",
        modifiers=_DISTANCE_MINUS_ONE,
    ),
    # ---- M5-01a 的五件军争装备（M5-05a 落四件数值效果；M5-05b 落朱雀羽扇转化）----
    # 4 条锁定技按牌面锁定标记；朱雀羽扇的 CANDIDATES 走单源转化（产物 ``fire_slash``），
    # ``virtual_type_ids`` 供接入层把候选对回技能（形态表也据此读成「转化技」）。
    _equip(
        "silver_lion",
        locked=True,
        requirement="受到的伤害最多为 1 点；失去装备时回复 1 点体力",
        modifiers=(Modifier(ModifierPoint.DAMAGE_CAP, _silver_lion_damage_cap),),
        hooks=(
            Hook(
                Timing.MOVE_AFTER,
                condition=_lost_this_equipment("silver_lion"),
                handler=_silver_lion_lost,
            ),
        ),
    ),
    _equip(
        "vine_armor",
        locked=True,
        requirement="普通【杀】/【南蛮入侵】/【万箭齐发】对你无效；火焰伤害 +1",
        modifiers=(
            Modifier(ModifierPoint.EFFECTIVENESS, _vine_armor_effectiveness),
            Modifier(ModifierPoint.DAMAGE_TAKE_AMOUNT, _vine_armor_fire_bonus),
        ),
    ),
    _equip(
        "ancient_scimitar",
        locked=True,
        requirement="目标没有手牌时，你使用【杀】造成的伤害 +1",
        modifiers=(Modifier(ModifierPoint.DAMAGE_DEAL_AMOUNT, _scimitar_no_hand_bonus),),
    ),
    _equip(
        "vermilion_feather_fan",
        locked=False,
        requirement="当你使用普通【杀】时，你可以将其转化为火【杀】",
        hooks=(
            Hook(
                Timing.USE_ON_USE,
                condition=_fan_condition,
                flow=VERMILION_FAN_FLOW,
            ),
        ),
    ),
    _equip(
        "hualiu",
        locked=True,
        requirement="其他角色计算与你的距离时 +1",
        modifiers=_DISTANCE_PLUS_ONE,
    ),
)

# ---------------------------------------------------------------------------
# 「需要 / 可以使用或打出一张牌」的窗口：闭集 + 登记表 + 共享判据
# （yijiang-2014-round2 票 16 / E2）
#
# 用户 2026-11-09 的裁定（逐字）：「任何"需要"、"可以"使用或打出的场合，例如贾诩乱武也算
# （把这个"需要"、"可以"使用或打出给规范下来，转化计才能真正排除bug，不然每新加一个技能
# 都可能产生bug）」。
#
# 零件早就齐了（``CandidateScope`` / ``WindowCause`` / ``RespondMode`` /
# ``ModifierContext.respond_required``），缺的是**登记**：此前只有【蛊惑】一家把"某扇窗口
# 要不要牌"串起来，而且串法（``_PROVIDER_SCOPES``）住在技能自己的模块里。本段落三件东西：
#
# 1. :data:`CARD_REQUEST_WINDOWS` = **代码侧唯一真源**：每一扇"要牌"窗口一行，写清
#    ``scope``（候选派发落在哪个语境）、``causes``（窗口成因）、``modes``（这一次响应算
#    使用还是打出）、``required``（要哪张牌）、``axis``（"需要"还是"可以"），以及**谁可以
#    参与**（``providers``；转化技由窗口自己的候选派生决定，不设列）+ 一行理由；
# 2. :func:`is_card_request` / :func:`required_card` = **一处判据**（【蛊惑】的提供者分支与
#    之后的转化技共用，不再各自手抄一份）；
# 3. :class:`ProviderWindows` = 提供者只声明"我在哪些窗口参与"，候选追加共用一份实现
#    （受理 / 产物交接在 :mod:`sgs.skills.lord_request` 的 ``PROVIDER_*`` 键那一层）。
#
# **这不是第六种原语**：五种原语一条没动，本表只把既有零件登记成闭集。新加一扇要牌窗口
# ⇒ 在 :data:`CARD_REQUEST_WINDOWS` 里加一行；漏登记 = ``tests/test_card_request_windows.py``
# 红（照 `tests/test_card_family_sites.py` 的"未登记的新站点直接判红"）。登记步骤见
# ``docs/agents/skill-authoring/shapes.md`` §3.8。
# ---------------------------------------------------------------------------

REQUEST_WINDOW = "window"
"""登记行的种类：**真的是一扇窗口**（引擎/技能向某座位要一张牌）。"""

REQUEST_PLUMBING = "plumbing"
"""登记行的种类：**不是窗口**的"要牌"站点（面构造 / 窗口事实透传 / 引擎转发入口）。

它们与窗口共用同一条候选/受理通道（``respond_required=`` / ``start_provider(required=)``），
故同样要登记——不登记就没人回答"新加一处时要不要让转化 / 提供者参与"，但它们的
``axis`` / ``causes`` / ``modes`` 都是空的（不是窗口，没有那几格事实）。
"""


class RequestAxis(str, Enum):
    """一扇窗口是**需要**还是**可以**（票 16 §2.2；用户 2026-11-09 的措辞）。

    ``REQUIRED`` = 不响应就按规则结算（南蛮 / 万箭 / 决斗 / 【闪】步）：窗口要的就是这条
    响应本身，没响应 ⇒ 伤害 / 效果照落。``OPTIONAL`` = 可以放弃（求桃 / 借刀 / 乱武的
    二选一 / 无懈）：响应是玩家的一次选择。

    这一轴决定**接入方**怎么产候选：``OPTIONAL`` 的窗口不能做成"必须"（放弃那条路要在），
    ``REQUIRED`` 的窗口的产物就是那条响应。改判窗口没有这一轴（见 ``rejudge`` 行）。
    """

    REQUIRED = "required"
    OPTIONAL = "optional"


@dataclass(frozen=True, slots=True)
class CardRequestSite:
    """一扇窗口在源码里的**站点**（由 ``tests/test_card_request_windows.py`` 的 AST 扫描核对）。

    ``kind`` = 扫描器认识的标记类别（``dispatch`` / ``declaration`` / ``ask`` / ``preview`` /
    ``askkind`` / ``accept``）；``fingerprint`` = 这一处的关键字实参（``scope`` /
    ``required`` / ``cause`` / ``mode`` 之一）。把 ``scope=`` 换一档、把 ``required=`` 换成
    另一个常量、函数改名——都会让登记行对不上，逼实现者同时改这一行（"函数名还在就算登记过"
    不算数）。``count`` = 同一所属里的同形出现次数（``_peach`` 的收集式窗口有两趟派发）。
    """

    kind: str
    path: str
    owner: str
    fingerprint: str
    count: int = 1


@dataclass(frozen=True, slots=True)
class CardRequestWindow:
    """一扇"要一张牌"的窗口（或它的非窗口站点）：

    - ``scope``：候选派发落在哪个 :class:`~sgs.effects.CandidateScope`（``None`` = 这扇窗口
      不走 ``CANDIDATES`` 派发，例如改判）；
    - ``causes``：覆盖的 :class:`~sgs.state.WindowCause`（空 = 不是"效果内窗口"的成因：
      【闪】步 / 求桃是独立询问种类）；
    - ``modes``：这一次响应算**使用**还是**打出**（空 = 不是使用 / 打出，例如改判 / 非窗口）；
    - ``required``：要哪张牌（带上代码侧真源的名字，便于对着源码核）；
    - ``axis``：需要 / 可以（见 :class:`RequestAxis`；``None`` = 不是使用 / 打出窗口）；
    - ``providers``：**谁可以参与**——提供者（产物由技能自己付清，窗口只负责消费）；
      ``False`` 的行必须写理由，说明"为什么不让它参与"或"候选会被生成但没人消费"。
      转化技**不另设一列**（2026-11 的 Standards 轴评审）：转化参与由窗口自己的候选派生
      决定（``transform_preactivations`` / ``conversion_offers`` 读技能声明），这一列没有
      任何生产读取方——留着就是"没有读取方的一般性"；
    - ``sites``：这扇窗口在源码里的落点；``reason``：一句话理由（``False`` 的行这一句是
      必须的裁定，不是装饰）。
    """

    key: str
    kind: str
    label: str
    scope: CandidateScope | None
    causes: tuple[WindowCause, ...]
    modes: tuple[RespondMode, ...]
    required: str
    axis: RequestAxis | None
    providers: bool
    sites: tuple[CardRequestSite, ...]
    reason: str


_RESPOND_DISPATCH = CardRequestSite(
    kind="dispatch",
    path="src/sgs/effects/actions.py",
    owner="_respond",
    fingerprint="scope=scope required=ctx.required",
)
"""``actions._respond`` 的候选派发（南蛮 / 万箭 / 决斗 / 借刀 / 乱武 / 无懈共用这一趟）。

``scope`` 是**变量**：同一函数按窗口要的牌名分派（``_respond_scope``：dodge ⇒ ``DODGE``、
nullify ⇒ ``NULLIFY``、其余 ⇒ ``RESPOND``），故指纹是 ``scope=scope`` 而不是某个成员。
"""

_RESPOND_TARGET_COUNT = CardRequestSite(
    kind="dispatch",
    path="src/sgs/effects/actions.py",
    owner="_respond",
    fingerprint="scope=<default> required=ctx.required",
)
"""``actions._respond`` 的**内层** ``TARGET_COUNT`` 链（借刀 / 乱武的额定目标数）。

它不是候选派发：把窗口的"要哪张牌"透传进修饰器管道，``scope`` 保持默认 ``CARD``。
"""

_RESIST_ASK = CardRequestSite(
    kind="ask",
    path="src/sgs/effects/ops.py",
    owner="_resist_or_damage",
    fingerprint="cause=cause required=required mode=<default>",
)
"""南蛮 / 万箭共用的响应询问（``cause`` 与 ``required`` 都是入参）。"""

_RESIST_ACCEPT = CardRequestSite(
    kind="accept",
    path="src/sgs/effects/ops.py",
    owner="_resist_or_damage",
    fingerprint="required=required",
)
"""南蛮 / 万箭共用受理面：把窗口的 ``required`` 交给提供者。"""

_LORD_REQUEST_ASK = CardRequestSite(
    kind="ask",
    path="src/sgs/skills/lord_request.py",
    owner="_run_lord_request",
    fingerprint="cause=WindowCause.LORD_REQUEST required=skill.required mode=RespondMode.PLAY",
)
"""势力求助窗口的逐座位询问（护驾 / 激将共用；``required`` 取各自声明的牌名）。"""

CARD_REQUEST_WINDOWS: tuple[CardRequestWindow, ...] = (
    CardRequestWindow(
        key="dodge",
        kind=REQUEST_WINDOW,
        label="【杀】的【闪】步（真【闪】/ 转化【闪】/ 提供者同槽）",
        scope=CandidateScope.DODGE,
        causes=(),
        modes=(RespondMode.USE,),
        required="【闪】 / DODGE_RESPONSE_CARD",
        axis=RequestAxis.REQUIRED,
        providers=True,
        sites=(
            CardRequestSite(
                kind="dispatch",
                path="src/sgs/effects/actions.py",
                owner="_dodge",
                fingerprint="scope=CandidateScope.DODGE required=DODGE_RESPONSE_CARD",
            ),
            CardRequestSite(
                kind="askkind",
                path="src/sgs/engine/steps.py",
                owner="_dodge_window",
                fingerprint="kind=QueryKind.DODGE payload=payload",
            ),
            CardRequestSite(
                kind="accept",
                path="src/sgs/engine/steps.py",
                owner="_dodge_window",
                fingerprint="required=DODGE_RESPONSE_CARD",
            ),
        ),
        reason=(
            "需要【闪】不是「可以」：放弃就按【杀】结算（挨这一刀）。"
            "提供者（八卦阵 / 护驾 / 蛊惑）与转化（龙胆）都在这一档；【闪】自己作为一次"
            "使用照走 L4 / L5，故 modes = USE。"
        ),
    ),
    CardRequestWindow(
        key="arrow_barrage",
        kind=REQUEST_WINDOW,
        label="【万箭齐发】的【闪】请求（打出【闪】否则受 1 点伤害）",
        scope=CandidateScope.DODGE,
        causes=(WindowCause.ARROW_BARRAGE,),
        modes=(RespondMode.PLAY,),
        required="【闪】（万箭）/ required='dodge'",
        axis=RequestAxis.REQUIRED,
        providers=True,
        sites=(
            _RESPOND_DISPATCH,
            _RESIST_ASK,
            _RESIST_ACCEPT,
        ),
        reason=(
            "这一扇的候选派发**落在 `DODGE` 语境**（`actions._respond_scope` 按请求牌名分派："
            "dodge ⇒ DODGE），故八卦阵 / 蛊惑与龙胆的虚拟【闪】照样进来；但询问是**打出**"
            "（`mode=PLAY`，真牌候选是 PlayCard）——票 16 §1 的表把它记成 `RESPOND`，"
            "写码时逐处核行号后按代码事实改记到本行。转化产物走 UseCard（W4-fix-6），"
            "窗口两种都收。"
        ),
    ),
    CardRequestWindow(
        key="peach",
        kind=REQUEST_WINDOW,
        label="濒死求【桃】（濒死者本人时【酒】同档）",
        scope=CandidateScope.PEACH,
        causes=(),
        modes=(RespondMode.USE,),
        required="【桃】（濒死自救时含【酒】）/ PEACH_RESPONSE_CARD",
        axis=RequestAxis.OPTIONAL,
        providers=True,
        sites=(
            CardRequestSite(
                kind="dispatch",
                path="src/sgs/effects/actions.py",
                owner="_peach",
                fingerprint="scope=CandidateScope.PEACH required=PEACH_RESPONSE_CARD",
                count=2,
            ),
            CardRequestSite(
                kind="askkind",
                path="src/sgs/engine/steps.py",
                owner="near_death_ask",
                fingerprint="kind=QueryKind.PEACH payload=payload",
            ),
            CardRequestSite(
                kind="accept",
                path="src/sgs/engine/steps.py",
                owner="near_death_ask",
                fingerprint="required=PEACH_RESPONSE_CARD",
            ),
        ),
        reason=(
            "可以放弃：放弃只是「这一轮不出桃」，窗口照规则问下一个座位。两趟派发 = 真牌 + "
            "纯删型回调的第二趟收口（见 `_peach` 的注释），故 count=2。"
        ),
    ),
    CardRequestWindow(
        key="barbarian_invasion",
        kind=REQUEST_WINDOW,
        label="【南蛮入侵】的【杀】请求（打出【杀】否则受 1 点伤害）",
        scope=CandidateScope.RESPOND,
        causes=(WindowCause.BARBARIAN_INVASION,),
        modes=(RespondMode.PLAY,),
        required="【杀】族 / required='slash'",
        axis=RequestAxis.REQUIRED,
        providers=True,
        sites=(_RESPOND_DISPATCH, _RESIST_ASK, _RESIST_ACCEPT),
        reason=(
            "需要：不响应就受 1 点伤害。提供者（激将 / 蛊惑）与转化（武圣 / 龙胆类）都在"
            "这一档；【杀】族按 `satisfies_required` 的共享计数键放宽（火 / 雷【杀】同族）。"
        ),
    ),
    CardRequestWindow(
        key="mou_taoxin",
        kind=REQUEST_WINDOW,
        label="谋姜维【挑衅】①的「对你使用一张无距离限制的【杀】或交给其一张牌」",
        scope=CandidateScope.RESPOND,
        causes=(WindowCause.MOU_TAOXIN,),
        modes=(RespondMode.USE,),
        required="【杀】族 / SLASH_FAMILY_KEY",
        axis=RequestAxis.OPTIONAL,
        providers=True,
        sites=(
            _RESPOND_DISPATCH,
            CardRequestSite(
                kind="ask",
                path="src/sgs/skills/active.py",
                owner="_mou_taoxin_seat",
                fingerprint=(
                    "cause=WindowCause.MOU_TAOXIN required=SLASH_FAMILY_KEY "
                    "mode=RespondMode.USE"
                ),
            ),
            CardRequestSite(
                kind="accept",
                path="src/sgs/skills/active.py",
                owner="_mou_taoxin_seat",
                fingerprint="required=SLASH_FAMILY_KEY",
            ),
            CardRequestSite(
                kind="preview",
                path="src/sgs/skills/active.py",
                owner="_mou_taoxin_seat",
                fingerprint="cause=<default> required=<default> mode=<default>",
            ),
        ),
        reason=(
            "可以：这是「使用一张无距离限制的【杀】或交给其一张牌」的二选一，放弃 = 选项 2；"
            "与夏侯霸 ☆【挑衅】同一扇 `RESPOND` + `USE` 面，差别两处：① `Pass` 的后果是"
            "**被挑衅者交出**一张牌（不是持有者去弃置）；② 窗口声明 `distance_exempt`（F1），"
            "故候选生成会跳过距离两条判据。转化【杀】与提供者同窗参与，产物由本窗口 "
            "`start_use` 到姜维。"
        ),
    ),
    CardRequestWindow(
        key="duel",
        kind=REQUEST_WINDOW,
        label="【决斗】轮流打出【杀】（未打出者受 1 点伤害）",
        scope=CandidateScope.RESPOND,
        causes=(WindowCause.DUEL,),
        modes=(RespondMode.PLAY,),
        required="【杀】族 / required='slash'",
        axis=RequestAxis.REQUIRED,
        providers=True,
        sites=(
            _RESPOND_DISPATCH,
            CardRequestSite(
                kind="ask",
                path="src/sgs/effects/ops.py",
                owner="resolve_duel",
                fingerprint="cause=WindowCause.DUEL required='slash' mode=<default>",
            ),
            CardRequestSite(
                kind="accept",
                path="src/sgs/effects/ops.py",
                owner="resolve_duel",
                fingerprint="required=SLASH_FAMILY_KEY",
            ),
        ),
        reason=(
            "需要：这一问就是「你打不打」；【无双】把额定张数改成 2，仍是同一扇窗口。"
        ),
    ),
    CardRequestWindow(
        key="borrowed_sword",
        kind=REQUEST_WINDOW,
        label="【借刀杀人】迫使「对 Bn 使用一张【杀】」",
        scope=CandidateScope.RESPOND,
        causes=(WindowCause.BORROWED_SWORD,),
        modes=(RespondMode.USE,),
        required="【杀】族 / SLASH_FAMILY_KEY",
        axis=RequestAxis.OPTIONAL,
        providers=True,
        sites=(
            _RESPOND_DISPATCH,
            CardRequestSite(
                kind="preview",
                path="src/sgs/effects/ops.py",
                owner="resolve_borrowed_sword",
                fingerprint="cause=<default> required=<default> mode=<default>",
            ),
            CardRequestSite(
                kind="ask",
                path="src/sgs/effects/ops.py",
                owner="resolve_borrowed_sword",
                fingerprint=(
                    "cause=WindowCause.BORROWED_SWORD required=SLASH_FAMILY_KEY "
                    "mode=RespondMode.USE"
                ),
            ),
            CardRequestSite(
                kind="accept",
                path="src/sgs/effects/ops.py",
                owner="resolve_borrowed_sword",
                fingerprint="required=SLASH_FAMILY_KEY",
            ),
            CardRequestSite(
                kind="dispatch",
                path="src/sgs/skills/virtual.py",
                owner="virtual_card_use",
                fingerprint="scope=<default> required=ctx.respond_required",
            ),
        ),
        reason=(
            "可以：不接这一刀就交武器（放弃不是「没响应」，而是转向另一种规则结果）。"
            "`respond_targets` 非空 ⇒ 产物必须够得着 Bn（与真牌候选同一道判据 "
            "`forced_use_targets`）；`modes = USE` 故还要过使用次数（【杀】族只在**自己的**"
            "出牌阶段读它，故借刀窗口实际不受次数限制）。`virtual_card_use` 那一条是**内层** "
            "`TARGET_COUNT` 链的事实透传（不是第二扇窗口）。**求助型提供者**（票 22 的"
            "【激将】）也在这扇窗口里：本窗口置 `LORD_REQUEST_DELIVER_KEY`，把盟友选出的那张"
            "【杀】交回来自己 `start_use`（目标 = Bn），不走「代打是真打出」。"
        ),
    ),
    CardRequestWindow(
        key="luanwu",
        kind=REQUEST_WINDOW,
        label="贾诩移动版【乱武】的「对最近的角色使用【杀】或失去 1 点体力」",
        scope=CandidateScope.RESPOND,
        causes=(WindowCause.LUANWU,),
        modes=(RespondMode.USE,),
        required="【杀】族 / LUANWU_RESPONSE_CARD",
        axis=RequestAxis.OPTIONAL,
        providers=True,
        sites=(
            _RESPOND_DISPATCH,
            CardRequestSite(
                kind="preview",
                path="src/sgs/skills/active.py",
                owner="_luanwu_legal_targets",
                fingerprint=(
                    "cause=WindowCause.LUANWU required=LUANWU_RESPONSE_CARD "
                    "mode=RespondMode.USE"
                ),
            ),
            CardRequestSite(
                kind="preview",
                path="src/sgs/skills/active.py",
                owner="_luanwu_legal_targets",
                fingerprint="cause=<default> required=<default> mode=<default>",
            ),
            CardRequestSite(
                kind="ask",
                path="src/sgs/skills/active.py",
                owner="_luanwu_effect",
                fingerprint=(
                    "cause=WindowCause.LUANWU required=LUANWU_RESPONSE_CARD "
                    "mode=RespondMode.USE"
                ),
            ),
            CardRequestSite(
                kind="accept",
                path="src/sgs/skills/active.py",
                owner="_luanwu_effect",
                fingerprint="required=LUANWU_RESPONSE_CARD",
            ),
        ),
        reason=(
            "可以：这是「使用【杀】或失去 1 点体力」的二选一，放弃 = 走失去体力那条。"
            "用户点名「贾诩乱武也算」——它复用 `RESPOND` + `USE` 面，只有成因单独一档。"
            "**求助型提供者**（票 22 的【激将】）与借刀同一姿态：本窗口置 "
            "`LORD_REQUEST_DELIVER_KEY`，把盟友选出的那张【杀】交回来 `start_use` 到"
            "「最近的那一名」——漏掉交付会让那个座位白失 1 点体力（先被「真打出」、再被问一次）。"
        ),
    ),
    CardRequestWindow(
        key="taoxin",
        kind=REQUEST_WINDOW,
        label="夏侯霸 ☆【挑衅】的「对夏侯霸使用【杀】或让其弃置你一张牌」",
        scope=CandidateScope.RESPOND,
        causes=(WindowCause.TAOXIN,),
        modes=(RespondMode.USE,),
        required="【杀】族 / SLASH_FAMILY_KEY",
        axis=RequestAxis.OPTIONAL,
        providers=True,
        sites=(
            _RESPOND_DISPATCH,
            CardRequestSite(
                kind="ask",
                path="src/sgs/skills/active.py",
                owner="_taoxin_effect",
                fingerprint=(
                    "cause=WindowCause.TAOXIN required=SLASH_FAMILY_KEY "
                    "mode=RespondMode.USE"
                ),
            ),
            CardRequestSite(
                kind="accept",
                path="src/sgs/skills/active.py",
                owner="_taoxin_effect",
                fingerprint="required=SLASH_FAMILY_KEY",
            ),
        ),
        reason=(
            "可以：这是「使用【杀】或让其弃置你一张牌」的二选一，放弃 = 走选项 2"
            "（夏侯霸弃置目标一张牌）。与【乱武】同一扇 `RESPOND` + `USE` 面，只换固定"
            "目标（夏侯霸）与 `Pass` 的后果；提供者（【蛊惑】等）与转化【杀】同窗参与，"
            "产物由本窗口 `start_use` 到夏侯霸。"
        ),
    ),
    CardRequestWindow(
        key="nullify",
        kind=REQUEST_WINDOW,
        label="【无懈可击】的收集式窗口（先声明、赢家才使用）",
        scope=CandidateScope.NULLIFY,
        causes=(WindowCause.NULLIFY,),
        modes=(RespondMode.USE,),
        required="【无懈可击】 / NULLIFY_RESPONSE_CARD",
        axis=RequestAxis.OPTIONAL,
        providers=True,
        sites=(
            _RESPOND_DISPATCH,
            CardRequestSite(
                kind="ask",
                path="src/sgs/engine/steps.py",
                owner="_collected_response_window",
                fingerprint=(
                    "cause=WindowCause.NULLIFY required=NULLIFY_RESPONSE_CARD "
                    "mode=RespondMode.USE"
                ),
            ),
            CardRequestSite(
                kind="accept",
                path="src/sgs/engine/steps.py",
                owner="_collected_response_window",
                fingerprint="required=NULLIFY_RESPONSE_CARD",
            ),
        ),
        reason=(
            "可以：不声明就由上一个声明者结算（放弃 = 不抵消）。收集式的规矩：赢家已定时"
            "提供者闭嘴（`respond_declared`），产物只算一条**声明**、由赢家统一使用——"
            "六扇窗口里唯一「先记账、后交付」的一扇。"
        ),
    ),
    CardRequestWindow(
        key="lord_request.dodge",
        kind=REQUEST_WINDOW,
        label="曹操 / 界曹操【护驾】的求助子窗口（同势力角色打出【闪】）",
        scope=CandidateScope.DODGE,
        causes=(WindowCause.LORD_REQUEST,),
        modes=(RespondMode.PLAY,),
        required="【闪】 / skill.required（声明 = 'dodge'）",
        axis=RequestAxis.OPTIONAL,
        providers=False,
        sites=(
            CardRequestSite(
                kind="declaration",
                path="src/sgs/skills/lord_request.py",
                owner="HUJIA",
                fingerprint=(
                    "required='dodge' scope=CandidateScope.DODGE mode=USE_OR_PLAY_MODES"
                ),
            ),
            CardRequestSite(
                kind="declaration",
                path="src/sgs/skills/lord_request.py",
                owner="JIE_HUJIA_LORD",
                fingerprint=(
                    "required='dodge' scope=CandidateScope.DODGE mode=USE_OR_PLAY_MODES"
                ),
            ),
            _LORD_REQUEST_ASK,
        ),
        reason=(
            "可以：每个同势力角色「选择是否打出」（放弃 = 问下一个）。"
            "**不参与**：求助子窗口只收 `PlayCard`（`_run_lord_request` 没有 `UseCard` / "
            "`ActivateSkill` 分支）⇒ 转化与提供者的候选即便由底层 `DODGE` 派发顺带出现，"
            "也没有人消费（于吉是群势力，今天到不了魏 / 蜀的求助窗口）。要把它们接进来，"
            "先给 `_run_lord_request` 补受理面——那是另一张票。"
            "**声明的两档 mode**（票 22）：两条【护驾】写 `USE_OR_PLAY_MODES`，覆盖本行"
            "（求助子窗口的 `PLAY`）与 `dodge` / `arrow_barrage` 两行的 `USE` / `PLAY`；"
            "`DODGE` 语境的派发**不带 mode 事实**（`actions._dodge` 只给 `respond_required`），"
            "故那两档是**声明性**的，行为与票 09 逐字相同。"
            "**需求传递**（need-card-supply 票 03）：这一问带的是**同一份**需求——"
            "`respond_context` 从承载帧继承 `RESPONSE_SUITS_KEY`（花色白名单），候选收窄"
            "因此在这一问里照样生效。**受理面一字未变**（仍只收 `PlayCard`），故上面"
            "「不参与」的结论不变。"
        ),
    ),
    CardRequestWindow(
        key="lord_request.slash",
        kind=REQUEST_WINDOW,
        label="刘备 / 界刘备【激将】的求助子窗口（同势力角色打出【杀】）",
        scope=CandidateScope.RESPOND,
        causes=(WindowCause.LORD_REQUEST,),
        modes=(RespondMode.PLAY,),
        required="【杀】族 / skill.required（声明 = 'slash'）",
        axis=RequestAxis.OPTIONAL,
        providers=False,
        sites=(
            CardRequestSite(
                kind="declaration",
                path="src/sgs/skills/lord_request.py",
                owner="JIJIANG",
                fingerprint=(
                    "required='slash' scope=CandidateScope.RESPOND mode=USE_OR_PLAY_MODES"
                ),
            ),
            CardRequestSite(
                kind="declaration",
                path="src/sgs/skills/lord_request.py",
                owner="JIE_JIJIANG_LORD",
                fingerprint=(
                    "required='slash' scope=CandidateScope.RESPOND mode=USE_OR_PLAY_MODES"
                ),
            ),
            _LORD_REQUEST_ASK,
            CardRequestSite(
                # yijiang-2014-round2 票 20：**出牌阶段主动使用【杀】**这一侧的受理面
                # （「使用」链由调用方开，求助窗口只把牌交回去）。与上面的 `ask` 同一个
                # 窗口、同一个 `required`，只是交付模式不同。
                kind="accept",
                path="src/sgs/skills/lord_request.py",
                owner="_jijiang_use_effect",
                fingerprint="required='slash'",
            ),
        ),
        reason=(
            "可以：同【护驾】。**不参与**的理由也同：`_run_lord_request` 只认 `PlayCard`。"
            "【激将】声明的 `respond_modes` 是 `USE_OR_PLAY_MODES`（票 22）：打出侧 = 本子"
            "窗口与南蛮 / 决斗，使用侧 = `borrowed_sword` / `luanwu` 两扇**外层**窗口（它们"
            "`providers=True`，产物由它们自己 `start_use`）。「使用」侧走同一扇求助窗口的"
            "**交付模式**（`LORD_REQUEST_DELIVER_KEY`：响应者仍答 `PlayCard`，窗口把那张牌交回"
            "调用方的 `start_use`）——所以这里多一处 `accept` 站点（票 20 的出牌阶段那条；"
            "票 22 的两扇效果窗口住在 `effects/ops.py` / `skills/active.py` 的受理面），而 "
            "asking 面一字未变。"
            "**需求传递**（need-card-supply 票 03）：同【护驾】那一行——这一问带的是**同一份**"
            "需求（`respond_context` 从承载帧继承 `RESPONSE_SUITS_KEY`），受理面未变。"
        ),
    ),
    CardRequestWindow(
        key="rejudge",
        kind=REQUEST_WINDOW,
        label="改判窗口（用一张牌代替 / 替换判定牌）",
        scope=None,
        causes=(WindowCause.REJUDGE,),
        modes=(RespondMode.REJUDGE,),
        required="任意可改判的牌 / required=None（判据是颜色 / 牌名）",
        axis=None,
        providers=False,
        sites=(
            # 站点 owner 随 cancelled-reads-red 票 01（2026-12-06）的搬迁：改判窗口的
            # `ask_respond` 从 `_rejudge_window`（现在只是窗口调度）挪进了
            # `_rejudge_plain_offers`（普通档：问应答者"要不要改判"），指纹未变。
            CardRequestSite(
                kind="preview",
                path="src/sgs/engine/steps.py",
                owner="_rejudge_plain_offers",
                fingerprint="cause=<default> required=<default> mode=<default>",
            ),
            CardRequestSite(
                kind="ask",
                path="src/sgs/engine/steps.py",
                owner="_rejudge_plain_offers",
                fingerprint=(
                    "cause=WindowCause.REJUDGE required=<default> mode=RespondMode.REJUDGE"
                ),
            ),
        ),
        reason=(
            "**登记但排除**（票 16 §1 的裁定）：改判是「用一张牌**代替**判定牌」，既不是使用"
            "也不是打出，判据是颜色 / 牌名而不是「某种基本牌」⇒ 提供者与转化都不参与。"
            "登记（而不是删掉这一行）是为了让「新加一个改判类窗口」仍然走过登记表："
            "`WindowCause` 的闭集断言会逼它在这里加一行、当场裁定参与面。"
        ),
    ),
    CardRequestWindow(
        key="face.respond",
        kind=REQUEST_PLUMBING,
        label="「提供一张 B」的选择面（青龙 / `PickProvide` 步骤）",
        scope=CandidateScope.RESPOND,
        causes=(),
        modes=(),
        required="调用方给的 type_id",
        axis=None,
        providers=False,
        sites=(
            CardRequestSite(
                kind="dispatch",
                path="src/sgs/skills/flow.py",
                owner="provide_face",
                fingerprint="scope=CandidateScope.RESPOND required=type_id",
            ),
        ),
        reason=(
            "**不是窗口**：它是选择面的构造（「哪些牌能当 B」），跑一趟 `CANDIDATES` 只为收"
            "**单源转化**的虚拟牌。提供者候选（`ActivateSkill`）不带 `card`，调用方按形状"
            "丢弃，故 providers=no。"
        ),
    ),
    CardRequestWindow(
        key="pass_through.respond_required",
        kind=REQUEST_PLUMBING,
        label="转化候选的内层 `TARGET_COUNT` 链（借刀 / 乱武）",
        scope=None,
        causes=(),
        modes=(),
        required="ctx.respond_required（窗口事实透传）",
        axis=None,
        providers=False,
        sites=(
            CardRequestSite(
                kind="dispatch",
                path="src/sgs/skills/virtual.py",
                owner="virtual_card_use",
                fingerprint="scope=<default> required=ctx.respond_required",
            ),
        ),
        reason=(
            "**不是窗口**：转化候选在被迫使用窗口（借刀 / 乱武）里要问`TARGET_COUNT`"
            "（方天一类的额定目标数），把窗口的 `required` 原样透传进修饰器管道。"
        ),
    ),
    CardRequestWindow(
        key="pass_through.required",
        kind=REQUEST_PLUMBING,
        label="`_respond` 的内层 `TARGET_COUNT` 链（借刀 / 乱武）",
        scope=None,
        causes=(),
        modes=(),
        required="ctx.required（窗口事实透传）",
        axis=None,
        providers=False,
        sites=(_RESPOND_TARGET_COUNT,),
        reason=(
            "**不是窗口**：与上一行同形——真牌候选的额定目标数链读窗口事实，不产生候选。"
        ),
    ),
    CardRequestWindow(
        key="engine.provider_entry",
        kind=REQUEST_PLUMBING,
        label="`Engine.start_provider` 的引擎侧转发",
        scope=None,
        causes=(),
        modes=(),
        required="required（窗口事实透传）",
        axis=None,
        providers=False,
        sites=(
            CardRequestSite(
                kind="accept",
                path="src/sgs/engine/game.py",
                owner="Engine.start_provider",
                fingerprint="required=required",
            ),
        ),
        reason=(
            "**不是窗口**：引擎把「这扇窗口要哪张牌」交给技能层的转发点（窗口的受理面由"
            "`sgs.skills.lord_request.start_provider` 收口）。"
        ),
    ),
    CardRequestWindow(
        key="mo_guanyu_mandatory_slash",
        kind=REQUEST_WINDOW,
        label="魔·关羽【陷围】/ 鸷烈境② / 【武魔】三级的**必须使用【杀】**窗口",
        scope=CandidateScope.RESPOND,
        causes=(WindowCause.XIANWEI, WindowCause.ZHELIE, WindowCause.WUMO_CHASE),
        modes=(RespondMode.USE,),
        required="【杀】族 / SLASH_FAMILY_KEY",
        axis=RequestAxis.REQUIRED,
        providers=True,
        sites=(
            _RESPOND_DISPATCH,
            CardRequestSite(
                kind="ask",
                path="src/sgs/skills/hero_mo_guanyu.py",
                owner="_mandatory_slash",
                fingerprint=(
                    "cause=cause required=SLASH_FAMILY_KEY "
                    "mode=RespondMode.USE"
                ),
            ),
            CardRequestSite(
                kind="preview",
                path="src/sgs/skills/hero_mo_guanyu.py",
                owner="_mandatory_slash",
                fingerprint="cause=<default> required=<default> mode=<default>",
            ),
            CardRequestSite(
                kind="accept",
                path="src/sgs/skills/hero_mo_guanyu.py",
                owner="_mandatory_slash",
                fingerprint="required=SLASH_FAMILY_KEY",
            ),
        ),
        reason=(
            "**需要**（mo-guanyu 票 03 用户 2026-12-15 签 A）：陷围（固定目标 + 豁免距离）与"
            "鸷烈境②（自由目标 + 实际距离）都写「须使用一张【杀】」⇒ 候选里没有 `Pass`"
            "（`RespondContext.mandatory=True`），空候选由调用方在发问前跳过。实体牌、转化"
            "【杀】与提供者同窗参与；提供者产物固定目标直接 `start_use`，自由目标再选一次"
            "合法座位。**武魔三级追杀**（`WUMO_CHASE`，用户 2026-12-15 报障「追杀的杀没法用"
            "武魔自选属性」）也走这扇窗：固定目标 + 实际距离、确认追杀之后没有 `Pass`，"
            "转化清单因此铺出普通 / 火 / 雷三种产物（旧实现走 `ask_selection` 的“提供一张 B”"
            "面，一张来源牌只映射到第一个产物）。"
        ),
    ),
    CardRequestWindow(
        key="prefilter.respond",
        kind=REQUEST_PLUMBING,
        label="响应窗口的**统一预筛口**（`Engine.should_ask_respond` 的内部预览）",
        scope=None,
        causes=(),
        modes=(),
        required="窗口自己建的那一份 `RespondContext`（预筛口不再收窗口参数）",
        axis=None,
        providers=False,
        sites=(
            CardRequestSite(
                kind="preview",
                path="src/sgs/engine/game.py",
                owner="Engine.should_ask_respond",
                fingerprint="cause=<default> required=<default> mode=<default>",
            ),
        ),
        reason=(
            "**不是窗口**：它是「这扇窗口该不该问这个座位」的统一预筛口（table-ux-overhaul "
            "票 02），消费**窗口自己建的**那一份 `RespondContext`（`Engine.respond_context`，"
            "与随后那次 `ask_respond` 同一个对象）并把它转交给 `respond_candidates` 预览一次。"
            "票 05 的五处 A 类窗口（无懈 / 闪 / 求桃 / 护驾 / 决斗·南蛮·万箭）都从这里汇合，"
            "故登记的是**这一个转发入口**，不是每扇窗口各加一条 preview；指纹三格全 `<default>`"
            "正是「它不重复声明窗口事实」的机械证据。"
        ),
    ),
)
"""**要牌窗口的登记表**（票 16 §2.2）：代码侧唯一真源。

``tests/test_card_request_windows.py`` 扫全树，**未登记的新站点直接判红**，登记表里的
站点消失同样判红；新加 ``WindowCause`` 成员而没有窗口认领它也红。改这里的任何一行之前，
先读 ``docs/agents/skill-authoring/shapes.md`` §3.8 的登记步骤。
"""

CARD_REQUEST_SCOPES: frozenset[CandidateScope] = frozenset(
    row.scope
    for row in CARD_REQUEST_WINDOWS
    if row.kind == REQUEST_WINDOW and row.scope is not None
)
"""**要牌语境**的闭集（从登记表推导，不另抄一份）。

今天恰是 ``DODGE`` / ``RESPOND`` / ``PEACH`` / ``NULLIFY`` 四档；``PLAY``（出牌阶段）与
``CARD``（逐张牌的常规候选）**不是**要牌窗口，故不在里面。
"""


def is_card_request(ctx: ModifierContext) -> bool:
    """这次 ``CANDIDATES`` 派发是不是在**要一张牌**（窗口给了牌名）。

    判据只要两样：语境落在 :data:`CARD_REQUEST_SCOPES` 里，且窗口把"要哪张牌"写进了
    :attr:`ModifierContext.respond_required`。四扇窗口的派发都填它（``DODGE`` 恒为
    ``dodge``），故这里不需要猜窗口形状。
    """
    return ctx.scope in CARD_REQUEST_SCOPES and ctx.respond_required is not None


def required_card(ctx: ModifierContext) -> str | None:
    """这次派发"要的是哪张牌"（牌名 id）；不是要牌派发 ⇒ ``None``。

    牌名一律读 ``ctx.respond_required``：窗口"要一张什么牌"只有一处真源，技能不按外层帧
    的牌反推（濒死帧上没有牌、无懈窗口的帧上是被无懈的锦囊、借刀的帧上是【借刀杀人】本身
    ——三处反推得到的都不是要的那张）。

    这是**【蛊惑】与之后的转化技共用的那一处判据**（票 16 §2.1）：技能的 ``CANDIDATES``
    回调不再各写一份"哪些 scope 算要牌"。
    """
    return ctx.respond_required if is_card_request(ctx) else None


ProviderPayable: TypeAlias = Callable[[GameState, ModifierContext, str], bool]
"""提供者的**付得起**谓词：``(state, ctx, required) -> 这次付不付得起``。"""


@dataclass(frozen=True, slots=True)
class ProviderWindows:
    """提供者（产物由技能自己付清的转化类技能）的**窗口声明**：我在哪些窗口参与 + 我怎么付得起。

    :attr:`keys` 是 :data:`CARD_REQUEST_WINDOWS` 的 ``key``；构造期就核（未知 key / 登记为
    "不让提供者参与"的窗口 ⇒ ``ValueError``：运行期撞到即编程错误，不静默跳过）。
    :attr:`can_pay` 是**技能自己的**谓词（手里有没有牌、本牌堆有没有能当它的牌名、借刀窗口
    够不够得着 Bn……）；本类只做各提供者共有的四件事：

    1. 只在**需要者自己**的实例上追加（``ctx.owner == ctx.subject``）——产物是持有者自己
       付的牌（跨座位注入是主公技的 ``LordSkill`` 面，不是 provider）；
    2. 收集式窗口的赢家已定 ⇒ 闭嘴（``ctx.respond_declared``）：产物要扣置一张牌，赢家
       已定时它不会进结算；
    3. 每提供者只问一次（``ctx.providers_used``；求桃窗口的第二趟收口靠它）；
    4. 读 :func:`required_card` 并只在本声明覆盖的语境里发言。

    满足之后追加一条裸 ``ActivateSkill``——受理（``start_provider`` / ``advance_provider``）
    与产物交接（``provider_required`` / ``provider_deliver`` / ``provider_give_up``，住
    :mod:`sgs.skills.lord_request`）由通用面负责；**怎么消费产物**是窗口自己的事实
    （见 :class:`CardRequestWindow`）。

    **接入一扇新窗口只需要声明它**：``ProviderWindows(keys=(...), can_pay=...)`` +
    ``Modifier(ModifierPoint.CANDIDATES, <实例>.offers)``——不必再抄一遍候选追加。
    """

    keys: tuple[str, ...]
    can_pay: ProviderPayable
    scopes: frozenset[CandidateScope] = field(init=False, repr=False)
    """声明的窗口折成的语境集合（由 :attr:`keys` 推导；构造期算一次）。"""

    def __post_init__(self) -> None:
        rows = {row.key: row for row in CARD_REQUEST_WINDOWS}
        unknown = [key for key in self.keys if key not in rows]
        if unknown:
            raise ValueError(f"未知的要牌窗口 key：{unknown}（见 CARD_REQUEST_WINDOWS）")
        refused = [key for key in self.keys if not rows[key].providers]
        if refused:
            raise ValueError(f"登记表说这些窗口不让提供者参与：{refused}")
        object.__setattr__(
            self,
            "scopes",
            frozenset(
                row.scope
                for row in (rows[key] for key in self.keys)
                if row.scope is not None
            ),
        )

    def offers(
        self, state: GameState, ctx: ModifierContext, current: Any
    ) -> Any:
        """``CANDIDATES`` 回调：需要牌时本技能付得起 ⇒ 追加一条裸 ``ActivateSkill``。"""
        if ctx.owner != ctx.subject or ctx.respond_declared:
            return current
        if ctx.skill_id in ctx.providers_used:
            return current
        required = required_card(ctx)
        if required is None or ctx.scope not in self.scopes:
            return current
        if not self.can_pay(state, ctx, required):
            return current
        return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


# 武将技能定义（票 03 的 H 族、票 04 的 A 族；票 12 起全表）在**文件末尾**并入：
# `heroes` / `active` 反向 import 本模块的 SkillDef / ModifierContext，故这一行必须晚于
# 那两者的定义（见 CATALOG 的 docstring）。
from .heroes import (  # noqa: E402  （末尾 import 是刻意的）
    conversion_skill_definitions,
    wolong_zhugeliang_skill_definitions,
)
from .active import (  # noqa: E402  （末尾 import 是刻意的）
    GUOHUO,
    JIE_JIANYING,
    RENDE_MOU,
    SHEJIAN,
    active_skill_definitions,
    WUYI,
    WEIJING,
    guohuo_provider,
    jie_jianying_provider,
    register_activation,
    rende_mou_provider,
    shejian_provider,
    weijing_provider,
    wuyi_provider,
)
from .target_pool import target_pool_skill_definitions  # noqa: E402  （末尾 import 是刻意的）
from .move_after import move_after_skill_definitions  # noqa: E402  （末尾 import 是刻意的）
from .response_window import (  # noqa: E402  （末尾 import 是刻意的）
    response_window_skill_definitions,
)
from .lord_request import (  # noqa: E402  （末尾 import 是刻意的）
    JIE_JIJIANG,
    JIJIANG,
    jijiang_use_activate,
    lord_request_activation_plans,
    lord_skill_definitions,
    register_provider,
)
from .arrange import (  # noqa: E402  （末尾 import 是刻意的）
    arrange_activation_plans,
    arrange_skill_definitions,
)
from .damage_after import (  # noqa: E402  （末尾 import 是刻意的）
    DAMAGE_DEAL_POINT_KEY,
    DAMAGE_DEAL_RECORDED_KEY,
    DAMAGE_POINT_KEY,
    DAMAGE_RECORDED_KEY,
    damage_after_skill_definitions,
    damage_point_index,
)
from .rejudge import (  # noqa: E402  （末尾 import 是刻意的）
    rejudge_activation_plans,
    rejudge_skill_definitions,
)
from .phase_body import (  # noqa: E402  （末尾 import 是刻意的）
    phase_body_activation_plans,
    phase_body_skill_definitions,
)
from .target_change import (  # noqa: E402  （末尾 import 是刻意的）
    target_change_skill_definitions,
)
from .limits import (  # noqa: E402  （末尾 import 是刻意的）
    limits_activation_plans,
    limits_skill_definitions,
)
from .use_after import (  # noqa: E402  （末尾 import 是刻意的）
    use_after_skill_definitions,
)
from .judgment_loop import (  # noqa: E402  （末尾 import 是刻意的）
    judgment_loop_activation_plans,
    judgment_loop_skill_definitions,
)
from .awakening import (  # noqa: E402  （末尾 import 是刻意的）
    awakening_activation_plans,
    awakening_skill_definitions,
)
from .negation import negation_skill_definitions  # noqa: E402  （末尾 import 是刻意的）
from .hero_zone import (  # noqa: E402  （末尾 import 是刻意的）
    hero_zone_skill_definitions,
)
from .hero_yijiang_2012 import (  # noqa: E402  （末尾 import 是刻意的）
    jie_zhonghui_skill_definitions,
    xunyou_skill_definitions,
    zhonghui_skill_definitions,
)
from .qice import (  # noqa: E402  （末尾 import 是刻意的）
    SHI_HUANJIE_QICE,
    SHI_HUANJIE_QICE_ACTIVATION,
    XUNYOU_QICE,
    XUNYOU_QICE_ACTIVATION,
)
from .hero_shan import (  # noqa: E402  （末尾 import 是刻意的）
    shan_skill_definitions,
)
from .hero_mou_gong_neng import (  # noqa: E402  （末尾 import 是刻意的）
    mou_jiangwei_skill_definitions,
)
from .life_after import (  # noqa: E402  （末尾 import 是刻意的）
    life_after_skill_definitions,
)
from .death_after import (  # noqa: E402  （末尾 import 是刻意的）
    death_after_skill_definitions,
)
from .near_death import (  # noqa: E402  （末尾 import 是刻意的）
    near_death_skill_definitions,
)
from .start import (  # noqa: E402  （末尾 import 是刻意的）
    start_skill_definitions,
)
from .shen_zhugeliang import (  # noqa: E402  （末尾 import 是刻意的）
    shen_zhugeliang_skill_definitions,
)
from .hero_lei import (  # noqa: E402  （末尾 import 是刻意的）
    lei_skill_definitions,
)
from .hero_caocao import (  # noqa: E402  （末尾 import 是刻意的）
    caocao_skill_definitions,
)
from .hero_yujin import (  # noqa: E402  （末尾 import 是刻意的）
    yujin_skill_definitions,
)
from .hero_guanyu import (  # noqa: E402  （末尾 import 是刻意的）
    guanyu_skill_definitions,
)
from .hero_lin import (  # noqa: E402  （末尾 import 是刻意的）
    lin_skill_definitions,
)
from .state_after import (  # noqa: E402  （末尾 import 是刻意的）
    state_after_skill_definitions,
)
from .hero_sp5 import (  # noqa: E402  （末尾 import 是刻意的）
    sp5_skill_definitions,
)
from .hero_sp8 import (  # noqa: E402  （末尾 import 是刻意的）
    liuyan_skill_definitions,
    luzhi_skill_definitions,
)
from .hero_sp12 import (  # noqa: E402  （末尾 import 是刻意的）
    wangyuanji_skill_definitions,
    zhaotong_zhaoguang_skill_definitions,
)
from .hero_sp10 import (  # noqa: E402  （末尾 import 是刻意的）
    zhangyi_skill_definitions,
)
from .hero_sp3 import (  # noqa: E402  （末尾 import 是刻意的）
    caiwenji_sp_skill_definitions,
)
from .hero_sp1 import (  # noqa: E402  （末尾 import 是刻意的）
    sp1_skill_definitions,
)
from .zuoci import (  # noqa: E402  （末尾 import 是刻意的）
    jie_zuoci_skill_definitions,
    zuoci_skill_definitions,
)
from .hero_mo_caozhi import (  # noqa: E402  （末尾 import 是刻意的）
    mo_caozhi_skill_definitions,
)
from .hero_mo_guanyu import (  # noqa: E402  （末尾 import 是刻意的）
    mo_guanyu_activation_plans,
    mo_guanyu_skill_definitions,
)
from .hero_yijiang_2011 import (  # noqa: E402  （末尾 import 是刻意的）
    CAOZHI_JIUSHI,
    JIE_CAOZHI_JIUSHI,
    jiushi_activate,
    jiushi_provider,
    yijiang_2011_skill_definitions,
)
from .hero_bingshi import (  # noqa: E402  （末尾 import 是刻意的）
    ZHENGSHUO,
    ZHENGSHUO_ACTIVATION,
    bingshi_jie_skill_definitions,
)
from .sidi import (  # noqa: E402  （末尾 import 是刻意的）
    sidi_skill_definitions,
)
from .relics import relic_skill_definitions  # noqa: E402  （末尾 import 是刻意的）
from .npcs import npc_skill_definitions  # noqa: E402  （末尾 import 是刻意的）
from .hero_mou_gong import (  # noqa: E402  （末尾 import 是刻意的）
    mou_gong_tong_skill_definitions,
)
from .hero_qunying import (  # noqa: E402  （末尾 import 是刻意的）
    qunying_activation_plans,
    qunying_skill_definitions,
)
from .hero_yan import (  # noqa: E402  （末尾 import 是刻意的）
    huangfusong_activation_plans,
    huangfusong_skill_definitions,
    shen_jiangwei_activation_plans,
    shen_jiangwei_skill_definitions,
    zhujun_activation_plans,
    zhujun_skill_definitions,
    jiangqin_skill_definitions,
)
from .zhengsu import zhengsu_skill_definitions  # noqa: E402  （末尾 import 是刻意的）
from .mode_doudizhu import (  # noqa: E402  （末尾 import 是刻意的）
    doudizhu_skill_definitions,
)
from .hero_shiji_yong import (  # noqa: E402  （末尾 import 是刻意的）
    chenwu_dongxi_skill_definitions,
    shen_machao_activation_plans,
    shen_machao_skill_definitions,
)
from .hero_mou_gong_zhi import (  # noqa: E402  （末尾 import 是刻意的）
    mou_gong_zhi_skill_definitions,
)
from .hero_mou_gong_neng import (  # noqa: E402  （末尾 import 是刻意的）
    mou_gong_neng_skill_definitions,
)
from .hero_mou_gong_neng import (  # noqa: E402  （末尾 import 是刻意的）
    mou_guanyu_skill_definitions,
    mou_zhangliao_skill_definitions,
)
from .hero_xiuli import (  # noqa: E402  （末尾 import 是刻意的）
    xiuli_skill_definitions,
)
from .hero_yijiang_2013 import (  # noqa: E402  （末尾 import 是刻意的）
    yijiang_2013_skill_definitions,
)
# 兵势篇-势包·势钟会（bingshi-shi-zhonghui 票 09）：【肆恣】是 A 族、定义在
# `active_skill_definitions()` 里；本模块只并这一张（当前空）表——票 10 的【挟志】与
# 票 11 的【迂难】/【克昌】落进 `hero_bingshi_shi_skill_definitions()`。
# 位段分配（三票共用）见该模块的 docstring。
from .hero_bingshi_shi import bingshi_shi_skill_definitions  # noqa: E402
# 兵势篇-奇包·势邓艾（bingshi-qi-dengai 票 01）：【屯田】是 A 族、定义在
# `active_skill_definitions()` 里；本模块并【凿险】【急袭】那一张表。
from .hero_bingshi_qi import bingshi_qi_skill_definitions  # noqa: E402
# 兵势篇-节包·势鲁肃（bingshi-shi-lusu 票 03）：【好施】（阶段体 + 附随技能 + 强制钩子）/
# 【缔盟】（A 族两步座位 + 手写主体）。附随技能 definition 也在这张表里——`attach_skill`
# 按 CATALOG 校验 B 的定义。
from .hero_bingshi_lusu import (  # noqa: E402
    DIMENG,
    DIMENG_ACTIVATION,
    bingshi_lusu_activation_plans,
    bingshi_lusu_skill_definitions,
)
# 将星独具武将组2·星甘宁（xing-ganning 票 03）：【锦帆】①②③ 与【射却】。
# ② 的框架（`hand_equivalent_zone`）在票 01，③ 的 `suits=` 在票 01b，本行只并武将层。
from .hero_jiangxing import (  # noqa: E402  （末尾 import 是刻意的）
    jiangxing_activation_plans,
    jiangxing_skill_definitions,
)
# 自制包·锋·司马懿（feng-simayi 票 01）：【鹰视】/【锋藏】/【覆朝】三条钩子族定义
# （☆【威临】是 A 族，声明住 `active.py` 的 `ACTIVE_SKILLS`）。
from .hero_feng_simayi import (  # noqa: E402  （末尾 import 是刻意的）
    feng_simayi_skill_definitions,
)
# SP武将组6·麹义（sp6-quyi 票 01）：【伏骑】（帧标签，逐座位档）/【骄恣】（两条强制加伤钩子）。
from .hero_sp6 import (  # noqa: E402  （末尾 import 是刻意的）
    quyi_skill_definitions,
)
# SP武将组2·移动版·诸葛恪移动版（sp2-zhugeke 票 01）：【傲才】（需要牌窗口的提供者）/
# 【黩武】（A 族 + `NEAR_DEATH_AFTER` 强制段）。
from .hero_sp2_mobile import (  # noqa: E402  （末尾 import 是刻意的）
    AOCAI,
    DUWU,
    DUWU_ACTIVATION,
    aocai_provider,
    zhugeke_skill_definitions,
)
# yijiang-2015-caorui 票 01：一将成名-2015·曹叡（【恢拓】/【明鉴】/【兴衰】 + 两条标记自身
# 效果）。【明鉴】是 A 族、声明住 `hero_yijiang_2015`（与【缔盟】/【黩武】同一姿态），
# 发动回调只能在**这里**登记。
from .hero_yijiang_2015 import (  # noqa: E402  （末尾 import 是刻意的）
    MINGJIAN,
    MINGJIAN_ACTIVATION,
    yijiang_2015_skill_definitions,
)

# **提供者登记**（M6 票 01 的移动版于吉【蛊惑】）：`PROVIDERS` 原先只由四条主公技构造，
# 而"需要牌时"的提供者不只主公技——蛊惑要在【闪】/ 南蛮 / 万箭 / 决斗里先扣置、再逐座位
# 质疑，最后才决定这张牌算不算数。登记点必须是**这里**：`active.py` 与 `lord_request.py`
# 互相不认识（都反向 import 本模块），只有本文件末尾两个模块都已 import 完。
register_provider(GUOHUO, guohuo_provider)
# 界沮授移动版【渐营】②（yijiang-2014-round2 票 17）：与【蛊惑】同形的一次登记——技能层
# 只声明"我在哪些窗口参与"（`active.JIE_JIANYING_PROVIDER_WINDOWS`），"要的是哪张牌"
# 由窗口经 `PROVIDER_REQUIRED_KEY` 给出，故这里不需要窗口名单。
register_provider(JIE_JIANYING, jie_jianying_provider)
# 兵势篇-节包·势赵云【武翊】①（bingshi-jie 票 01）："视为使用一张【闪】"走提供者面——
# 与【八卦阵】/【八阵】同一条 `dodge` 窗口，产物是纯虚拟【闪】。候选侧由声明上的
# `ProviderWindows.offers` 追加，这里只登记受理（与【蛊惑】/界【渐营】同一姿态）。
register_provider(WUYI, wuyi_provider)
# SP武将组8·鲁芝【卫境】（sp8-luzhi 票 01）："当你需要使用【杀】或【闪】时…视为使用"——
# 被动入口走提供者面（`dodge` + 四扇"使用【杀】"窗口），主动入口是 A 族流水线（同一条
# 声明，两入口共用 `round_use_counts` 的同一份额度）。产物 = 纯虚拟【闪】/ 普通【杀】。
register_provider(WEIJING, weijing_provider)
# 群英包·「锋势」祢衡【舌剑】（qunying 票 05）：两条路的提供者共用一份回调——
# ① 借刀 / 乱武的"被迫**使用**【杀】"（自己付牌，档 = 武将 0）；
# ② 【闪】窗口里由**这张【杀】的目标**付牌（跨座位，候选追加在 `active._shejian_dodge_offer`，
#    不经过 `ProviderWindows` 的 `owner == subject` 判据）。`required` 由窗口给出，回调据此
#    决定产物是纯虚拟雷【杀】还是纯虚拟【闪】。
register_provider(SHEJIAN, shejian_provider)
# 谋攻篇-知包·谋刘备【仁德】③ 的被动入口（mou-gong-zhi-mouliubei 票 01）：七扇"要基本牌"
# 的窗口，产物 = 纯虚拟基本牌。候选侧由声明上的 `ProviderWindows.offers` 追加。
register_provider(RENDE_MOU, rende_mou_provider)
# 【激将】的「出牌阶段主动**使用**【杀】」侧（yijiang-2014-round2 票 20）：它不是 A 族
# （声明由 `lord_request._lord_request_definition` 造），故发动回调同样只能在**这里**
# 登记——两个模块都已 import 完之后。标准 / 界两条声明共用同一条流水线。
register_activation(JIJIANG.skill_id, jijiang_use_activate)
register_activation(JIE_JIJIANG, jijiang_use_activate)
# 兵势篇-节包·势鲁肃【缔盟】（bingshi-shi-lusu 票 03）：A 族两步座位的声明住
# `hero_bingshi_lusu`，发动回调在**这里**登记（与【激将】同一条加载期纪律）。
register_activation(DIMENG, DIMENG_ACTIVATION)
# 一将成名-2012·荀攸【奇策】/ 兵势篇-节包·势桓阶 ☆【奇策】（同文对，共用 QICE_FLOW 与
# 回调）：A 族声明住 `qice.py`，发动回调在这里登记。
register_activation(XUNYOU_QICE, XUNYOU_QICE_ACTIVATION)
register_activation(SHI_HUANJIE_QICE, SHI_HUANJIE_QICE_ACTIVATION)
# 兵势篇-节包·势桓阶【正朔】（A 族限定技，声明住 `hero_bingshi`）：同样在末尾登记。
register_activation(ZHENGSHUO, ZHENGSHUO_ACTIVATION)
# SP武将组2·移动版·诸葛恪移动版【傲才】（sp2-zhugeke 票 01）：九扇"要基本牌"窗口的
# 提供者（产物 = **牌堆顶那张实体牌**，不是虚拟牌）；候选侧由声明上的
# `ProviderWindows.offers` 追加，这里只登记受理（与【蛊惑】同一姿态）。
register_provider(AOCAI, aocai_provider)
# 【黩武】同为 A 族、但声明住 `hero_sp2_mobile`，故发动回调也只能在**这里**登记。
register_activation(DUWU, DUWU_ACTIVATION)
# 一将成名-2011·移动版 / 界一将成名-2011·移动版·曹植 / 界曹植【酒诗】①（yijiang-2011-caozhi
# 票 01 / 02）：A 族主动入口的声明住 `hero_yijiang_2011`（与【黩武】同一姿态），失败回调
# 只能在这里登记；同一条技能同时是濒死求桃窗口的**提供者**（G6 的"主动 + 被动"两半）。
register_activation(CAOZHI_JIUSHI, jiushi_activate)
register_activation(JIE_CAOZHI_JIUSHI, jiushi_activate)
register_provider(CAOZHI_JIUSHI, jiushi_provider)
register_provider(JIE_CAOZHI_JIUSHI, jiushi_provider)
# yijiang-2015-caorui 票 01：一将成名-2015·曹叡【明鉴】（A 族声明住 `hero_yijiang_2015`，
# 与【缔盟】/【黩武】同一姿态）⇒ 发动回调只能在**这里**登记。
register_activation(MINGJIAN, MINGJIAN_ACTIVATION)

ACTIVATION_PLANS: Mapping[str, Callable[[GameState, Frame, SkillInstance], ActivationPlan]] = (
    MappingProxyType(
        {
            **ACTIVATION_PLANS,
            **arrange_activation_plans(),
            **rejudge_activation_plans(),
            **phase_body_activation_plans(),
            **judgment_loop_activation_plans(),
            **awakening_activation_plans(),
            **lord_request_activation_plans(),
            **limits_activation_plans(),
            **qunying_activation_plans(),
            **huangfusong_activation_plans(),
            **shen_machao_activation_plans(),
            # shiji-yan-shenjiangwei 票 01：神姜维【天涛】——锁定阶段体的"自己的结束阶段"闸
            # （与 `phase_body_activation_plans` 同一条判据，声明住 `hero_yan`）。
            **shen_jiangwei_activation_plans(),
            # 将星独具武将组2·星甘宁（xing-ganning 票 03）：两条都是"付不起就不问"。
            **jiangxing_activation_plans(),
            # 兵势篇-节包·势鲁肃（bingshi-shi-lusu 票 03）：【好施】= 自己的结束阶段 +
            # 有别的活人；与 `phase_body_activation_plans` 同一条判据、住声明模块。
            **bingshi_lusu_activation_plans(),
            # mo-guanyu 票 01 / 03：魔·关羽【武魔】的三级追杀死【闪】接缝闸门。
            **mo_guanyu_activation_plans(),
        }
    )
)
"""G 族（票 10）、I 族（票 11）、L 族（票 12）、J 族（M6 票 02）、F 族（M6 票 14 的
界【护驾】②：应答者 = 使用 / 打出【闪】的那个角色）与 P 族（huo-mobile-batch 票 01 的
【猛进】）的发动形态并入后的**完整**注册表：与 :data:`CATALOG` 同一合并姿态。"""


def _with_step_visibility(definition: SkillDef) -> SkillDef:
    """把 :data:`STEP_VISIBILITY` 的那一行挂到定义上（**合并点只有这一处**）。

    三十个族构造器不写 ``step_visibility``：边界表按 ``skill_id`` 索引、一处登记，
    定义只读这一份。没有分步（没有流水线 / 流水线零步）的技能不出现，字段保持 ``None``。
    """
    row = STEP_VISIBILITY.get(definition.skill_id)
    return definition if row is None else replace(definition, step_visibility=row)


def _validate_derived_targets(
    definitions: tuple[SkillDef, ...],
) -> tuple[SkillDef, ...]:
    """派生技能的目标必须存在、且自己不再派生（夏侯霸票 02；构造期 fail-closed）。

    一层即止：A 视为拥有 B 可以，B 再视为拥有 C 会引入链式 / 环，而派生层只扫**基础层**
    实例、不会迭代派生实例——静默忽略 B 的声明比报错更糟。目标不在表里同样是编程错误
    （构造器自己写错了 id），一起在这里炸。
    """
    table = {definition.skill_id: definition for definition in definitions}
    for definition in definitions:
        for derived in definition.derived_skills:
            target = table.get(derived.skill_id)
            if target is None:
                raise ValueError(
                    f"{definition.skill_id} 派生的技能 {derived.skill_id!r} 不在 CATALOG 里"
                )
            if target.derived_skills:
                raise ValueError(
                    f"{definition.skill_id} 派生的 {derived.skill_id} 自己也声明了 "
                    "derived_skills：派生只支持一层（避免链式 / 环）"
                )
    return definitions


_ALL_SKILL_DEFINITIONS: tuple[SkillDef, ...] = _validate_derived_targets(
    (
            *_SKILL_DEFS,
            *conversion_skill_definitions(),
            *wolong_zhugeliang_skill_definitions(),
            *active_skill_definitions(),
            *target_pool_skill_definitions(),
            *move_after_skill_definitions(),
            *response_window_skill_definitions(),
            *lord_skill_definitions(),
            *arrange_skill_definitions(),
            *damage_after_skill_definitions(),
            *rejudge_skill_definitions(),
            *phase_body_skill_definitions(),
            *target_change_skill_definitions(),
            *limits_skill_definitions(),
            *use_after_skill_definitions(),
            *judgment_loop_skill_definitions(),
            *awakening_skill_definitions(),
            *negation_skill_definitions(),
            *hero_zone_skill_definitions(),
            *zhonghui_skill_definitions(),
            *jie_zhonghui_skill_definitions(),
            # 一将成名-2012·荀攸（QICE 与势桓阶共用一份流水线 / 回调）。
            *xunyou_skill_definitions(),
            # 神话再临-山包·姜维（shanbao-jiangwei 票 01）：【志继】住本族模块；
            # 【挑衅】在 A 族（`ACTIVE_SKILLS`）、☆【观星】在 G 族（`arrange.py`）。
            *shan_skill_definitions(),
            *life_after_skill_definitions(),
            *death_after_skill_definitions(),
            *near_death_skill_definitions(),
            *start_skill_definitions(),
            *shen_zhugeliang_skill_definitions(),
            *lei_skill_definitions(),
            *caocao_skill_definitions(),
            *yujin_skill_definitions(),
            *guanyu_skill_definitions(),
            *lin_skill_definitions(),
            *state_after_skill_definitions(),
            *sp5_skill_definitions(),
            *sp1_skill_definitions(),
            *liuyan_skill_definitions(),
            # sp8-luzhi 票 01：SP武将组8·鲁芝【清忠】（两个帧外时机钩子 + 手写段机）。
            # 【卫境】是 A 族（声明住 `active.py` 的 `ACTIVE_SKILLS`），不在这份里。
            *luzhi_skill_definitions(),
            # sp12-wangyuanji 票 01：SP武将组12·王元姬【谦冲】【尚俭】+ ☆【帷幕】
            # （☆【明哲】在 D 族那一份里）。
            *wangyuanji_skill_definitions(),
            # sp12-zhaotong-zhaoguang 票 01：SP武将组12·赵统赵广【翊赞】【龙渊】。
            *zhaotong_zhaoguang_skill_definitions(),
            # sp10-zhangyi 票 01：SP武将组10·张翼【执义】（锁定技 + 三条簿记钩子 +
            # 一条结束阶段钩子）。
            *zhangyi_skill_definitions(),
            # sp3-caiwenji 票 01：SP武将组3·SP蔡文姬【陈情】（进入濒死时的零步 + 手写段机）
            # /【默识】（结束阶段 + 两条簿记钩子 + 一条手写段机）。
            *caiwenji_sp_skill_definitions(),
            *zuoci_skill_definitions(),
            # jie-shan-batch 票 04：界限突破-山包·界左慈【化身】【新生】（化身 B 档小改 /
            # 新生 C 档同文对；两条都住 `zuoci.py`，与标版共用同一批段机与读口）。
            *jie_zuoci_skill_definitions(),
            *bingshi_jie_skill_definitions(),
            *sidi_skill_definitions(),
            *relic_skill_definitions(),
            *npc_skill_definitions(),
            *yijiang_2011_skill_definitions(),
            *mou_gong_tong_skill_definitions(),
            *qunying_skill_definitions(),
            *huangfusong_skill_definitions(),
            *zhujun_skill_definitions(),
            # shiji-yan-jiangqin 票 01：蒋钦【俭衣】（尚义是 A 族主动技，住 active.py）。
            *jiangqin_skill_definitions(),
            *shen_machao_skill_definitions(),
            # shiji-yan-shenjiangwei 票 01：神姜维的天涛 / 神霈 / ☆回天（星魂在 A 族那边）。
            *shen_jiangwei_skill_definitions(),
            # 背水批·票 01：陈武董袭【毅烈】（关键词「背水」的首个载体）。
            *chenwu_dongxi_skill_definitions(),
            # 背水批·票 02：谋田豫【震袭】（【扬师】随票 03 追加）。
            *mou_gong_zhi_skill_definitions(),
            # zhugejin-sp-mou 票 02：谋诸葛瑾【缓释】【弘援】【明哲】。
            *mou_gong_neng_skill_definitions(),
            # 谋攻篇-能包·谋姜维（mou-jiangwei 票 01）：【志继】+「北伐」标记自身效果；
            # 【挑衅】在 A 族（`ACTIVE_SKILLS`）。
            *mou_jiangwei_skill_definitions(),
            # 谋攻篇-能包·谋张辽（mou-gong-neng-zhangliao-guanyu 票 01）：【突袭】【登锋】。
            *mou_zhangliao_skill_definitions(),
            # 谋攻篇-能包·谋关羽（mou-gong-neng-zhangliao-guanyu 票 04）：【武圣】【义绝】。
            *mou_guanyu_skill_definitions(),
            # 整肃的两条**标记自身效果**（zhujun 票 02）：不是任何武将的技能，载体是
            # `MARKER`；从 `Marker.effect` 产出实例 ⇒ 定义必须在 CATALOG 里。
            *zhengsu_skill_definitions(),
            # xiuli-qiankun-1 票 01：袖里乾坤-武将组1（凌操【独进】；孙茹 / 留赞按票追加）。
            *xiuli_skill_definitions(),
            # yijiang-2013-manchong-caochong 票 01：一将成名-2013（满宠【御策】；【峻刑】在 A 族）。
            *yijiang_2013_skill_definitions(),
            # bingshi-shi-zhonghui 票 09：兵势篇-势包（势钟会的非 A 族技能；当前为空，
            # 10 落【挟志】、11 落【迂难】/【克昌】；【肆恣】在 A 族那一份里）。
            *bingshi_shi_skill_definitions(),
            # 兵势篇-奇包·势邓艾（bingshi-qi-dengai 票 01）：凿险 / 急袭（屯田在 A 族那一份）。
            *bingshi_qi_skill_definitions(),
            # 兵势篇-节包·势鲁肃（bingshi-shi-lusu 票 03）：好施 / 附随好施 / 缔盟。
            *bingshi_lusu_skill_definitions(),
            # xing-ganning 票 03：将星独具武将组2·星甘宁（【锦帆】/【射却】）。
            *jiangxing_skill_definitions(),
            # 自制包·锋·司马懿（feng-simayi 票 01）：【鹰视】/【锋藏】/【覆朝】。
            *feng_simayi_skill_definitions(),
            # SP武将组6·麹义（sp6-quyi 票 01）：【伏骑】/【骄恣】。
            *quyi_skill_definitions(),
            # SP武将组2·移动版·诸葛恪移动版（sp2-zhugeke 票 01）：【傲才】/【黩武】。
            *zhugeke_skill_definitions(),
            # mo-caozhi 票 01：魔势力·魔曹植（【维清】/【式微】/【黍离】；【愁醴】与
            # 「幽思境」是引擎侧事实，不是武将技能）。
            *mo_caozhi_skill_definitions(),
            # mo-guanyu 票 01 / 03：自制包·魔·关羽（【毒侵】/【陷围】/【武魔】/【凶变】 +
            # 鸷烈境的标记自身效果定义；「凶」是统一来源池的标记，不是可学技能）。
            *mo_guanyu_skill_definitions(),
            # yijiang-2015-caorui 票 01：一将成名-2015·曹叡（【恢拓】/【明鉴】/【兴衰】 + 两条
            # **标记自身效果**定义：明鉴的「下个回合」加成 / 兴衰的 `NEAR_DEATH_AFTER` 延时受害）。
            *yijiang_2015_skill_definitions(),
            # doudizhu 票 07：地主专属的模式规则技能（飞扬 / 跋扈；`carrier = MODE`、
            # 来源 GLOBAL ⇒ 实例住 `Player.global_skills`，不挂任何武将牌）。
            *doudizhu_skill_definitions(),
    )
)

CATALOG: Mapping[str, SkillDef] = MappingProxyType(
    {
        definition.skill_id: _with_step_visibility(definition)
        for definition in _ALL_SKILL_DEFINITIONS
    }
)
"""定义目录：``skill_id`` → :class:`SkillDef`，**模块级不可变**（票 07 §1 / §6）。

装备技能（22 条：标准 17 + 军争 5）与武将技能（票 03 起逐族落地，票 12 起 29 条齐、M6 P0 票 01 起 32 条、票 02 起 37 条、票 03 收口 40 条、票 04 起 44 条、票 05 起 46 条、票 06 起 52 条、票 07 起 56 条、票 08 起 62 条、票 09 起 64 条、票 10 起 66 条、票 11 起 67 条、票 14 起 73 条、票 15 起 77 条、票 16 起 83 条、票 17 起 91 条、wuming 票 01 起 **92 条** = 合计 114 条）**共用同一张表**：
载体解析、优先级档、修饰器链、时机派发都只认这张表，不区分两类载体。合并点在**文件末尾**
（而不是模块头部的 import）是为了让 :mod:`sgs.skills.heroes` 能反向 import 本模块的
:class:`SkillDef`——`heroes` 在 import 期读到的 :data:`CATALOG` 是装备那半张，而它的定义由
这里的 :func:`sgs.skills.heroes.conversion_skill_definitions` 现取现并，故两半都不会漏。
"""


def step_visibility_of(cause: Cause | None, step: str | None) -> StepVisibility | None:
    """一条**步骤答案**在可见性表里的值（ai-view 票 06；表的唯一读入口）。

    ``step`` 是询问自己的 ``skill_id``（:attr:`~sgs.state.PublicFact.step`）：流水线步骤给
    ``<短技能 id>:<步骤键>[:序号]``、手写段机给 ``<全限定技能 id>:<步骤键>`` 一类。解析规则
    只用**起因的技能 id** 作前缀：技能 id 对得上才把剩余段当步骤键去查表——
    对不上的（别的窗口 / 非本技能的询问）一律 ``None``，**不猜**。

    ``None`` 有三个含义相同的来源：没有步骤标识、前缀不是这条技能、表里没有这一行
    （手写段机的答案不在表里，票 05 的边界）。三种都**不裁剪**——它们装的不是流水线步骤
    的值（选牌是面内位置、座位 / 选项是公开选择），真正可能装秘密的是表里登记为
    ``HIDDEN`` 的那些行。
    """
    if cause is None or step is None:
        return None
    definition = CATALOG.get(cause.skill_id)
    if definition is None or definition.step_visibility is None:
        return None
    for prefix in (cause.skill_id, cause.skill_id.rsplit(".", 1)[-1]):
        if step.startswith(f"{prefix}:"):
            key = step[len(prefix) + 1 :].split(":", 1)[0]
            return definition.step_visibility.get(key)
    return None

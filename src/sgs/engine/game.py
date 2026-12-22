"""引擎门面：一局的回合环、询问交付与终局。

**低层入口**接受人为指定的局面（:meth:`Engine.from_state`）；:func:`new_game` 是它的
便利包装——实例化牌堆（``card_id = 0..n-1`` 按数据表顺序）→ 洗牌 → 按座序发牌。

引擎只在**询问**处让出控制权（票 04 §3）：``run`` 循环要么推进结算栈 / 回合环一步，
要么把当前询问交给该座位的参与者。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from types import MappingProxyType
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, ValidationError

from sgs.agents import Participant
from sgs.data import (
    CardTagClear,
    CardTagType,
    Category,
    Color,
    ContentPack,
    Gender,
    Hero,
    HeroDealConfig,
    Identity,
    Kingdom,
    Mode,
    PlacementReturn,
    PveConfig,
    PveSeat,
    RuleConfig,
    SkillType,
    card_category,
    card_tag_spec,
    color_of_suit,
    deal_heroes,
    enabled_hero_ids,
    hero_by_id,
    hero_placement_decl,
    roster_for,
)
from sgs.effects import (
    DELAYED_JUDGE_AFTERS,
    OPS,
    CallOp,
    DamageNature,
    EffectContext,
    EffectStep,
    ModifierContext,
    ModifierPoint,
    PushFrame,
    Randomness,
    SLASH_FAMILY_KEY,
    UseContext,
    WINE_COUNT_KEY,
    WINE_DAMAGE_BONUS,
    activation_allowed,
    apply_armor,
    apply_hp,
    apply_modifiers,
    behavior_for,
    cap_of,
    delayed_settle_target,
    designation_actions_for,
    discard_count,
    fixed_hand_count,
    draw_from_deck,
    is_legal_option_set,
    is_own_play_phase,
    is_slash,
    legal_actions_for,
    locate,
    move_card,
    need_card_floor,
    next_need_card_tier,
    record_need_card_choice,
    record_need_card_floor,
    system_shuffle as _system_shuffle_cards,
    targets_within_attack_range,
    usable_options,
)
from sgs.resolution import (
    Control,
    Frame,
    ResolutionStack,
    StepTable,
    Tag,
    has_tag,
    take_event_frame_invalid,
)
from sgs.skills import (
    CATALOG,
    MATCH_ACTOR_KEY,
    conversion_voice_variant,
    MO_CHOULI_VOICE_ID,
    MO_YOUSIJING,
    CHARGE_SPENT_KEY,
    ChargeSpent,
    MOVE_EVENT_KEY,
    RUNNING_SKILL_KEY,
    SUSPENDED_SKILL_KEY,
    SEAT_PREFIX,
    JUDGE_INITIATOR_KEY,
    SKILL_JUDGMENT_CARD_KEY,
    SKILL_SOURCE_OWNER_KEY,
    STATE_CHANGE_KEY,
    ACTIVATE_TRIGGER,
    ActivationCandidate,
    RealmExitReason,
    MoveEvent,
    MoveOperation,
    MoveStep,
    SeamKind,
    SeatModifierKind,
    StateChange,
    StepVisibility,
    advance_provider,
    auto_start_for,
    awakening_skill_awakened,
    blocked_true_names,
    card_preactivations,
    character_deltas,
    dispatch_move_after,
    dispatch_seam,
    seam_present,
    dispatch_timing,
    conversion_preactivations,
    conversion_skill_ids,
    flow_for,
    hero_card_zone_key,
    is_transformed_action,
    move_after_dispatchable,
    move_after_providers,
    operation_steps,
    owned_conversion_skill_ids,
    preactivation_for,
    preactivated_skill_ids,
    preactivations_for,
    provider_registered,
    prune_card_tags,
    prune_skill_state,
    rejudge_original_to,
    reset_phase_skill_state,
    reset_round_skill_state,
    reset_turn_skill_state,
    round_limit_present,
    resolve_conversion_confirmation,
    satisfy_awakening_condition,
    resolve_instances,
    seat_choice,
    seat_persistent_bonus,
    source_key,
    start_provider,
    step_visibility_of,
    timing_hooks_present,
    transform_candidates,
    validate_activation,
)
from sgs.state import (
    Action,
    CardsCreatedDelta,
    ActivateSkill,
    ArrangeCards,
    ArrangeContext,
    ArrangeQuery,
    ArmorChangeDelta,
    AttachedGrant,
    ChargePointDelta,
    AskPolicy,
    CardEventDelta,
    CardRef,
    Cause,
    Distribute,
    DistributeContext,
    DistributeQuery,
    CardTag,
    ChainedChangeDelta,
    ShowEventDelta,
    FactKind,
    FlippedChangeDelta,
    DiscardQuery,
    DodgeContext,
    DodgeQuery,
    FIRST_TRICK_RECORD_KEY,
    FrameKind,
    GameState,
    HandSwapDelta,
    HeroCardRef,
    HeroCardZone,
    HpChangeDelta,
    HpMaxChangeDelta,
    IdentityRevealDelta,
    Marker,
    MarkerChangeDelta,
    MoveReason,
    NamedCardRequest,
    Pass,
    PeachQuery,
    PublicFact,
    PublicSurface,
    Phase,
    PlayPhaseQuery,
    Player,
    Query,
    QueryKind,
    Reforge,
    RejudgeOffer,
    RESPONSE_SUITS_KEY,
    RespondContext,
    RespondMode,
    RespondQuery,
    SelectCards,
    SelectCardsQuery,
    SelectContext,
    SelectionSpec,
    SelectOption,
    SelectOptionContext,
    SelectOptions,
    SelectOptionsContext,
    SelectOptionsQuery,
    SelectOptionQuery,
    SkillActivationContext,
    SkillActivationQuery,
    SkillGainDelta,
    SkillLevelChangeDelta,
    SkillLoseDelta,
    SkillSuppressDelta,
    SkillSuppression,
    SkillSuppressionPredicate,
    SkillSuppressionScope,
    Slot,
    SlotKind,
    SourceRef,
    Step,
    TagAddDelta,
    TagRemoveDelta,
    TurnChangeDelta,
    UseCard,
    WindowCause,
    WineChangeDelta,
    Zone,
    ZoneRef,
    JUDGE_SLOTS,
    SEALED_ZONE_IDS,
    delta_subject_seats,
    next_alive_seat,
    order_targets,
    parse_action,
    project,
    seats_from,
    zone_sealed,
)
from sgs.timing import Timing

from .errors import IllegalActionError
from .journal import (
    ActionRecord,
    DeckShuffleRecord,
    FrameRecord,
    GameEndRecord,
    Header,
    IdentityDealRecord,
    JournalRecord,
    MalformedAction,
    QueryRecord,
    TimingRecord,
    dump_journal,
    wrap_delta,
)
from .rng import (
    RandomSource,
    deck_search_stream,
    hero_cards_stream,
    random_discard_stream,
    random_skill_stream,
)
from .steps import (
    CHAIN_TRIGGER_KEY,
    JUDGE_TERMINATED,
    MAXLIFE_DECREASE,
    MAXLIFE_INCREASE,
    RANK_COMPARE_BOOST,
    build_steps,
    damage_is_prevented,
)
from .victory import DeathFact, Side, Victory, solve_identity_outcome, solve_pve_outcome

__all__ = ["DRAW_COUNT", "INITIAL_HP", "Engine", "Outcome", "instantiate_cards", "new_game"]

INITIAL_HP = 4
"""**无武将模式**的体力上限回落值（M1/M2 口径：无武将、无体力上限变化）。

有武将时体力上限读武将数据（票 02）；本常数只作"没有武将牌可读"时的兜底，
故 M2 的 34 条基准一行不改。"""

DRAW_COUNT = 2
"""摸牌阶段的额定摸牌数；M1 无修正摸牌数的效果。"""

REBEL_REWARD_DRAW = 3
"""杀死反贼的奖惩摸牌数（规则 4.8；票 14 §4.2）。"""

_RESPONSE_CANCELED = "response_canceled"
"""一次响应型使用**自身**是否被抵消的帧私有标记（票 11 §2）。

与逐目标分槽的 ``canceled`` 分列：后者会被游标推进清掉，而传播发生在帧**出栈之后**。
在 :meth:`Engine._propagate_cancel` 标记父帧时一并写入，子帧出栈时据此决定是否传播。"""

_OPERATION_CURSOR = "operation_cursor"
"""帧私有槽名：本帧**当前这次移动操作**的游标（票 03 起）。

这里存 :class:`_OperationCursor`——它的 ``heads`` 是**已登记步骤**的身份列表、
``dispatched`` 是"这条操作已经派发过"。重入判据因此按**操作身份**判：

- ``head in cursor.heads`` ∧ 操作还没派发 ⇒ 这是同一条操作里已经登记过的移动，**不重搬**；
- ``head in cursor.heads`` ∧ 操作已派发（挂起中 / 刚跑完）⇒ 承载帧原地重入那一次：交出
  控制权并**消费**游标（与旧 ``move_done`` 槽的 ``pop`` 逐字同姿态）；
- 别的身份 ⇒ 这是**新的**一次移动：开一条新操作（旧游标作废，故"同参数、不同次"的新移动
  照搬）。

单移动操作的判据与票 07 逐字段相同：``heads`` 恰一条、``dispatched`` 在派发之前落位。
"""


@dataclass(slots=True)
class _OperationCursor:
    """帧私有：**本帧正在组装的移动操作**（票 03；帧私有数据不进记录流）。

    一次 ``move_in_frame`` 调用（含跨区分组）自动构成一个操作；``begin_operation`` /
    ``end_operation`` 把**多次**调用登记进同一个。游标必须跨挂起存活：

    - ``steps`` / ``heads``：按发生序累加的 :class:`~sgs.skills.MoveStep` 与它们的身份
      （身份 = 旧的 ``move_done`` 键的判据）——重入既不重搬、也不重登记；
    - ``dispatched``：派发**之前**置真（同一趟里两个调用点都别想再派一次）；挂起时游标
      留在帧上，续跑完、承载帧重入时被 :meth:`Engine.move_in_frame` /
      :meth:`Engine.end_operation` **消费**；
    - ``first_to_top`` / ``first_actor``：``MoveEvent`` 的首条兼容字段（``to_top`` / ``actor``）
      来自**首条移动**，与票 07 的单移动载荷逐字段相同；
    - ``frame``：**开这条操作的那条帧**（票 04 的加法）。游标住帧私有槽，而子帧的数据是
      ``dict(父帧.data)`` 的**浅拷贝**（``use_push_resolve`` 把 USE 帧整个抄给 RESOLVE 帧），
      所以一条游标可以同时出现在两条帧的 ``data`` 里。据此判"这条游标属不属于我"：不属
      就当作没有（子帧的移动各自开操作，不能登记进外层的使用链操作）。
    """

    cause: Cause | None
    actor: int | None
    steps: list[MoveStep] = field(default_factory=list)
    heads: list[tuple] = field(default_factory=list)
    first_to_top: bool = False
    first_actor: int | None = None
    dispatched: bool = False
    frame: Frame | None = None


_EQUIP_SLOT_SCANNED = "equip_slot_scanned"
"""帧私有槽名：本帧入槽时的**同槽扫描**已经做过（票 06；复审改名，见下）。

「使用装备牌」的顶替路径先搬走同槽旧牌、再 ``PUT`` 新牌。旧牌那次移动会内联派发
``MOVE_AFTER``（白银狮子压 ``RECOVER`` 帧）并让出，续跑时**重入同一个 op**——那时槽位里
可能已经站着新牌（旧牌搬完后若新牌的 ``PUT`` 先跑完），再扫一遍"同槽已有牌"就会把玩家
刚装上的那张当旧装备搬走。故"这次同槽扫描已经做过"必须落**帧私有**（§3 的帧私有键纪律），
且写在搬牌**之前**（§3.1）：值 = 这次要入槽的那张新牌的 ``card_id``，使同一帧里真出现
第二次顶替时仍是新实例。

名字**只说做过的事**：每次使用装备牌都扫这一遍（没有牌被顶替时也扫），故不叫"顶替已决定"。
"""

_MOVE_EVENTS = "move_events"
"""帧私有槽名：本帧已经派发过的 ``MOVE_AFTER`` 次数（票 07 的派发幂等时钟）。

同一帧里可以有**多次移动**（【方天画戟】的额外目标 / 顶替的先旧后新 / 拆顺的两次搬牌），
而带提问的钩子会让 ``move_in_frame`` 从**同一个步骤**重入（帧内游标不前进）。这个计数
让"第 n 次移动"与"第 n 次重入"区分开：这次移动的幂等键带上它的序号
（见 :meth:`Engine._move_key`），故"同一次移动"只落一条记录、只派发一遍。
帧外移动没有帧可挂标记，那份幂等键住 :attr:`Engine._move_recorded`。
"""

SKIPPED_TURN_KEY = "skipped_turn"
"""``_turn_data`` 私有键：这个回合被**翻面跳过**了（规则集 13.2）。

只影响一件事：收尾步不发 ``TURN_AFTER_END``（该角色没有进入过这个回合）。它随
``_turn_data`` 在回合环回卷时清掉。
"""

_PUBLIC_FACE_SOURCE = "engine.public_face"
"""``CardTagType.PUBLIC_FACE`` 的**来源实例 id**（ai-view 票 12）。

明置技能的写入方另票；本票的写入口 :meth:`Engine.mark_card_face_public` 是引擎级接缝，
故 ``skill_id`` 用一个不冒充任何武将技能的规范 id（标签登记表 ``carrier=None``、
``disappears_with_source=False``，来源身份只作审计；显示层 ``HIDDEN``，不会印出来）。
"""

_DISPATCH_SCOPE = "dispatch_scope"
"""帧私有槽名：**当前这一次派发的范围键**（M6 票 20 的询问缓存修正）。

钩子的"是否发动 / 选哪个"询问按帧内缓存（挂起重入时不重发），旧键只有
``(skill, actor)``：同一帧里同一技能的**第二次触发**会复用上一次的答案——人类 / AI
根本没被问过。本槽在 :meth:`Engine._dispatch_move_after` 里写成这次移动的幂等键
（``(时机, 牌, 本帧第几次移动)``），续跑帧从派发帧继承，故"同一次触发"的重入仍命中
同一槽，而"同帧的下一次触发"是另一个槽。
"""


def _selection_answer_key(owner: Any, key: str) -> tuple[Any, ...]:
    """``ask_selection`` 的帧内答案键：``("select", 询问位置, 询问名)``（唯一真源）。

    读（:meth:`Engine.accepted_selection`）与写（:meth:`Engine.ask_selection`）共用，
    故"重入时先认已接受的答案"与"发问时缓存"认的是同一个槽。两处各拼一份键，正是
    "答案与面不同源"那一类 bug 的土壤（票 21 / 票 22 的判决）。
    """
    return ("select", owner, key)


def _option_answer_key(frame: Frame, skill_id: str, actor: int) -> tuple[Any, ...]:
    """``ask_option`` 的帧内答案键（唯一真源；M6 票 20 起带上**这次派发的范围**）。

    同 :func:`_selection_answer_key`：读（:meth:`Engine.accepted_option`）与写
    （:meth:`Engine.ask_option`）共用同一份槽名，不容许第二处拼键。
    """
    return ("option", skill_id, actor, frame.data.get(_DISPATCH_SCOPE))


def _activation_answer_fits_face(action: Any, context: SkillActivationContext) -> bool:
    """帧内缓存的「是否发动」应答在这一张面上**还是合法动作**吗（ai-qeval 票 10）。

    ``ask_skill_activation`` 的帧内答案缓存键不含派发范围（账本「同一帧里的第二次
    『失去牌后』沿用第一次的『是否发动』答案」= 票 23 用户裁定，保持现状）：同一帧里
    下一次派发的面可以换一张（马良【自书】⇒【应援】：第一次选中的技能已不在第二次的
    候选里）。把旧答案原样交回去会让派发环的成员判定 fail-closed（「应答的技能不在
    本轮候选里」）。故这里按**当前这一问的合法动作面**核一次：仍在经闸门的候选里 /
    ``Pass`` 仍被允许才沿用，否则由调用方按缓存未命中重问——面没变时（票 23 的
    【连营】/【烈弓】同面第二次触发）照旧沿用，零行为变化。

    判据与 :func:`~sgs.effects.actions._skill_activation` 的候选生成同源（同一个
    :func:`activation_allowed`），不另写一份"哪些技能能选"。
    """
    if isinstance(action, Pass):
        return bool(context.optional)
    if not isinstance(action, ActivateSkill):
        return False
    if not context.candidates:
        return action.skill_id == context.skill_id
    return any(
        skill_id == action.skill_id
        and activation_allowed(skill_id, tier, floor=context.floor, used=context.used)
        for skill_id, tier in context.candidates
    )


_ANSWER_BACKLOG_LIMIT = 32
"""孤立的**被接受应答**最多留这么多条（票 02 的应答归属）：超过即淘汰最旧的一条。

正常流程里每条应答都由它自己那一问立刻取走（:attr:`Engine._answers` 恒空一瞬）；只有
"问了、答了，但问的那一帧还没重入"才会留一条。32 条同时悬空只可能是病态局面，那时淘汰
最旧的一条：它那一问会重问一遍（规则仍正确），但内存不随对局长度无界增长。

**这是登记过的程序化约定**（本项目的偏离一手账本，`CODING_STANDARDS.md` §1）：官方无
条文，上限与"淘汰即重问"的张力登记在 `开发文档/06-里程碑与风险.md` §5「程序化约定与
偏离一手」的应答归属行；要改这个数或改成"永不淘汰"是一次**重新裁定**，先改那一行。
"""

_ANSWER_ORIGIN_KEY = "answer_origin"
"""帧私有槽名：这一族帧的**发问身份**（票 02 的应答归属键第三位）。

真实帧直接用 :attr:`Frame.frame_id`；只有 ``MOVE_AFTER`` 的**续跑帧**需要它
（``frame_id = 0``、由 :meth:`Engine._resume_frame` 建）：续跑帧从承载帧继承帧私有数据，
故**建帧时**把来源帧的发问身份记进来（见 :func:`_ask_origin`）。不把续跑帧的 ``frame_id``
改成来源帧号——那份坐标是 38 / 39 号冻结基准已经录下的，不能动。
"""


_DEATH_WINDOW_TIMINGS: frozenset[Timing] = frozenset(
    {Timing.DEATH_ON, Timing.DEATH_AFTER, Timing.MOVE_AFTER}
)
"""死亡时技能窗口（``death_time_skills_active``）覆盖的**派发时机**（spec §1.2 的窗口例外）。

``DEATH_ON`` / ``DEATH_AFTER`` 是窗口自己的两个时点，``MOVE_AFTER`` 是窗口内死亡奖惩的那次
弃置派发产生的「失去牌后」。窗口外这三个时机照旧不放行任何向死者的询问——窗口是**状态位**
（只在该死者的死亡段为真），不是"这三个时机一律例外"。
"""


def _ask_origin(frame: Frame) -> int | None:
    """一次询问的**发问帧身份**（票 02 的应答归属键第三位）。

    真实帧 = 帧号；``MOVE_AFTER`` 的续跑帧 = 建帧时记下的来源帧身份。``None`` 只剩两种：
    真的没有承载帧的回合环发问（``PLAY_PHASE`` / ``DISCARD``，栈空时才问），以及手工构造
    的孤立临时帧（没有来源帧可继承）——它们没有可区分的身份：宁可把"同一问"认宽一点，
    也不把真实帧的应答错配掉。
    """
    if frame.frame_id:
        return frame.frame_id
    return frame.data.get(_ANSWER_ORIGIN_KEY)


_DEAD_CARDS_CLEARED = "dead_cards_cleared"
"""死亡帧私有槽名：Ⅰ.a 的"死者区域已清空"位（票 33 的重入幂等）。

清区自身不挂起，但它与"可能挂起"的死亡奖惩同一步（``death_settle_cards``），续跑会再进
一次。位落在帧私有（``CODING_STANDARDS.md`` §3）而不是靠"死者的区恰好是空的"：后者是
**状态巧合**，钩子若在结算中途往死者的区里放了牌，第二次进来会把它当成 Ⅰ.a 的遗漏。
"""

_REWARD_DRAWN = "reward_drawn"
"""帧私有：反贼奖惩**摸到的那批牌**（``draw_from_deck`` 不幂等 ⇒ 首次进入即定格）。"""

_REWARD_SHORT = "reward_short"
_REWARD_MOVED = "reward_moved"
"""帧私有：奖惩摸牌的**这一批牌已经搬过**（fuzz-move-card-source 的修复）。

原因：`_OPERATION_CURSOR` 的重入判据还要求"每张牌都还在目标区"，而 `MOVE_AFTER` 里的
【清俭】一类会把刚摸到的牌再挪走（摸牌阶段外获得牌后置于牌堆顶）。那张牌一离开手牌，
判据就认不出这次重入 ⇒ 第二次 `move_card` 拿到"一个在手牌、一个在牌堆顶"的两张牌，
抛 `一次 move_card 只能有一个来源区域`。奖惩摸牌的 `to_zone` 是手牌、没有搬牌前的
挂起点，故"这一次已经搬过"可以而且只能由本帧自己记：续跑跳过搬牌，只为短摸补一次
平局判定（`MOVE_AFTER` 的续跑由 `_flush_pending_move` 负责，不靠重复搬牌）。
"""
"""帧私有：这批奖惩摸牌**短摸了**（平局判定只做一次，重入不再重判）。"""

_LORD_PENALTY_GROUPS = "lord_penalty_groups"
"""死亡帧私有槽名：主公杀忠臣那一次弃置要搬的**来源区分组**（票 33）。

形如 ``((ZoneRef, (card_id, ...)), ...)``，在**首次进入**时定格。定格的必要性与
``sgs.skills.move_after._QINGJIAN_GROUPS_KEY`` 同源：【连营】一类的"失去牌后"钩子会在
弃置的**结算中途**把牌摸进主公的手牌——而弃置的"所有牌"指的是**触发那一刻**的牌，不是
重入时看到的牌。不定格就会在重入时把刚摸到的牌当成下一次弃置，形成"弃一张、摸一张、
再弃一张"的死循环。
"""

_LORD_PENALTY_MOVED = "lord_penalty_moved"
"""死亡帧私有槽名：上面那组分群里**已经搬完**的组数（票 33 的挂起续跑游标）。

钩子提问时本步返回 ``"stay"``，应答到达后整步重入。两份帧私有各管一件事：

- **游标**管"不要重进**已经搬完**的组"——挂起可能发生在后面的组，重入若从头再来，
  前面的组会再搬一遍（:data:`_OPERATION_CURSOR` 只有一个槽、记的是**最近一次**移动，兜不住
  更早那几组）；
- **分组**管"哪些牌算这一次弃置"——钩子在结算中途摸进来的新牌不在定格名单里。

重入**尚未前进的那一组**时，搬牌由 :data:`_OPERATION_CURSOR` 的"这次移动已经搬完"判据挡掉
（卡组不变、牌已在弃牌堆），故那一组只需把游标推进一格。
"""

_DOUDIZHU_REWARD_DONE = "doudizhu_reward_done"
"""死亡帧私有槽名：斗地主农民阵亡奖励**已经作答并落地**的座位（doudizhu 票 05 的续跑游标）。

奖励与身份奖惩同住 ``apply_death_rewards``（``death_settle_cards`` 的非 dispatch 步），
而这一步**会挂起**：选项询问等应答、``draw_for_hand`` 的「获得牌后」钩子、回复的
``RECOVER`` 子帧都可能让本步返回 ``"stay"`` 后整步重入。游标记"这个座位的奖励已经决定并
兑现过"，故续跑不会**再问一次**（询问本身也由 :meth:`Engine.ask_option` 的帧内缓存兜住）、
也不会**再摸一次牌 / 再压一张 ``RECOVER``**（`CODING_STANDARDS.md` §3 / §3.1 的帧私有键
纪律）。按座位记而不是一个布尔位：3 人下最多 1 名存活农民，但「依次各问一次」的循环形状
要能泛化到更多农民。
"""

_DOUDIZHU_REWARD_SKILL_ID = "doudizhu:reward"
"""农民阵亡奖励的询问名（``SELECT_OPTION`` 的 ``skill_id``；不是技能 id、不进技能目录）。"""

_DOUDIZHU_REWARD_DRAW = "doudizhu:draw"
_DOUDIZHU_REWARD_RECOVER = "doudizhu:recover"
"""两个**稳定选项 id**（doudizhu 票 05 / spec §2.4）：文案随询问负载的 ``option_texts`` 走
（「摸 2 张牌」/「回复 1 点体力」），AI 在 :data:`sgs.agents.heuristic._OPTION_VALUES` 按 id
登记。满体力时不提供 ``recover`` 档。"""

_DOUDIZHU_REWARD_TEXTS: dict[str, str] = {
    _DOUDIZHU_REWARD_DRAW: "摸 2 张牌",
    _DOUDIZHU_REWARD_RECOVER: "回复 1 点体力",
}
"""选项 id 的显示文本（随查询负载下发；界面不查任何数据表）。"""


_MOVE_ZONE_BATCHES = "move_zone_batches"
"""帧私有槽名：**跨来源区**的一批牌按区分的组 + 游标（2026-12-08 retro 票 03）。

形如 ``{(目标区, 原因, 这批牌的 id 元组): [((ZoneRef, (card_id, ...)), ...), 已搬组数]}``。
:meth:`Engine.move_in_frame` 收下一批跨区的牌时（手牌 + 装备区、手牌 + 牌堆顶 / 手牌等价区），
先按**当前所在区**分组、逐组搬——``move_card`` 只认同一个来源区域，不分组就是
``ValueError: 一次 move_card 只能有一个来源区域``（2026-12-07 两次实机报障：蛇矛的
"手牌 + 牌堆顶"、威临①的"手牌 + 装备区"）。

按"目标区 + 原因 + 这批牌"分桶：同一帧里可以有多次跨区移动，各自要一份游标。分组在
**首次进入**时定格（顺序 = 首次出现的先后），挂起续跑时"搬哪些牌、分几组"不变；已经搬完的
组由游标挡住，尚未前进的那一组由 :data:`_OPERATION_CURSOR` 挡住。**同区批量不走这条路径**
（原样一次搬完，记录逐字节不变）。
"""

_HAND_SWAP_STATE = "hand_swap_state"
"""帧私有槽名：**这次手牌交换**的进度（bingshi-shi-lusu 票 04）。

值 = ``{"pair": (a, b), "hands": {a: (牌 id…), b: (牌 id…)}, "phase": 0 | 1 | 2}``：

- ``hands`` = 交换**前**双方手牌的快照（第一段搬完后手牌已空，重入必须读这份定格）；
- ``phase``：``0`` = 还没搬 / ``1`` = 第一段（双方扣置入处理区）已搬、摘要已落等待派发 /
  ``2`` = 第二段（双方获得对方的牌）已搬等待派发。

交换被 ``MOVE_AFTER`` 的钩子挂起时，承载帧会原地重入 :meth:`Engine.exchange_hands`；
那一次按 ``phase`` 接着走：**失去牌后的派发**发生在两段之间（钩子看到的是"双方手牌都已
空"，见用户 2026-12-12 的口径），**获得牌后的派发**在第二段之后。与其它"已经做过"的
游标同姿态（§3 的帧私有键纪律）。

**一次交换一个帧**：同一帧里交换同一对座位两次不在本原语的契约里（要用就打一条子帧）；
不同座位对各有一条槽位。
"""

_VIRTUAL_SOURCE_MOVES = "virtual_source_moves"
"""使用帧私有槽名：转化牌来源实体牌的**分组 + 游标**，按目的地各一份（feng-simayi 票 01）。

形如 ``{(zone 值, 座位): [((ZoneRef, (card_id, ...)), ...), 已搬组数]}``。两件事各有前置：

- **分组**：来源可以**跨区**（一张手牌 + 一张牌堆顶 / 手牌等价区），而 ``move_card`` 只认同
  一个来源区域 ⇒ 必须按**当前所在区**分组逐条搬；分组在**首次进入** :meth:`Engine.
  _move_virtual_sources` 时定格（顺序 = 来源牌序里首次出现的先后），挂起续跑时"搬哪些牌、
  分几组"保持不变；
- **按目的地分开**：一次使用会进本方法两次——来源 → 处理区，处理区 → 弃牌堆（同一条
  ``reason = USE``）——一份游标管不了两次，第二次会被上一轮的"已搬完"挡掉（实测：来源牌
  永远留在处理区）。

与 :data:`_LORD_PENALTY_MOVED` 同一姿态：组移动会内联派发 ``MOVE_AFTER``，钩子提问 ⇒ 本步
返回 ``"stay"``、应答后整步重入；游标挡住"前面的组再搬一遍"，尚未前进的那一组由
:data:`_OPERATION_CURSOR` 挡掉。
"""


class _PendingMove(NamedTuple):
    """挂起栈的一项（票 25）：续跑一次 ``MOVE_AFTER`` 需要的五件事。

    ``event`` = 这次移动的载荷；``key`` = 它的幂等键；``resume_frame`` = 带钩子询问缓存 /
    效果游标的临时帧；``carrying`` = 原始承载帧（只用于"时机记录去重"的旧语义；帧外移动
    为 ``None``）；``awaiting`` = 这次派发**压上去、还要等它出栈**的子帧（见
    :meth:`Engine._flush_pending_move` 的依赖门控）。字段用具名元组而不是位置下标，是因为
    栈里现在可能同时有多层，读错一项就会续跑错层。
    """

    event: MoveEvent
    key: tuple
    resume_frame: Frame
    carrying: Frame | None
    awaiting: tuple[Frame, ...] = ()


def _pushed_frames(frames: list[Frame]) -> tuple[Frame, ...]:
    """这次派发**压上去**的子帧（任何帧类型）：挂起的续跑要等它们全部出栈。

    判定 / 回复 / 死亡走同一条规则（用户 2026-12-12 签）：子帧先结算完（含 ``_after_pop``
    收尾），同一轮派发的兄弟钩子才接着跑（`CODING_STANDARDS.md` §3.1）。只等**这次派发
    自己压出的**帧，不等整个结算栈——承载帧本身也在栈上、也在等这次派发。
    """
    return tuple(frames)


@dataclass(slots=True)
class _PendingStateEvent:
    """排队等派发的一次状态位事件（chenqun-guyong 票 03；见 ``Engine._state_pending``）。

    排队时只有"哪一次变化"（``timing`` + 写入口那条 delta + 承载帧的 ``source``）；**帧与
    时机记录都等到第一次派发时**才建/落（:meth:`Engine._flush_pending_state`）：记录与钩子
    因此在记录流里相邻，也不会出现"记了时机、钩子却因为局终没跑"的半截事实。

    ``frame`` 是不压栈的临时帧（``frame_id = 0``，与 :meth:`Engine._dispatch_phase_body` 造的
    帧同形），帧私有里带着本次事件的载荷（:data:`~sgs.skills.STATE_CHANGE_KEY`）与
    ``targets = (座位,)``。挂起续跑必须复用**这一条**帧——询问缓存（``ask_answers``）与
    派发游标都住在它上面。
    """

    timing: Timing
    change: StateChange
    source: int | None
    frame: Frame | None = None


class _Suspend:
    """``ask`` 的哨兵：询问已发出，等参与者应答。"""

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - 仅调试可读性
        return "SUSPEND"


SUSPEND = _Suspend()


class _Cancelled:
    """``ask`` 的哨兵：这次询问**被引擎取消**（应答者已阵亡、且不在死亡时技能窗口）。

    **不是一次裁决**：与 ``Pass`` / 空选 / ``SUSPEND`` 都不同——``Pass`` / 空选是"答过了、
    不发动"，``SUSPEND`` 是"已发问、等应答"，``Cancelled`` 是"这一问**没有发生**"
    （不落 ``QueryRecord``、不占询问序号）。效果层读到它即**停当前效果段及其后续效果**，
    不得改按 ``Pass`` 读（`spec.md` §1.2 / Q8）。

    它**不进** ``QueryKind`` / ``legal_actions`` / ``PlayerView``：不是询问、不是候选、
    也不是公开事实。唯一的例外是**死亡时技能窗口**（``death_time_skills_active``）：窗口内
    死者本人的询问照常发出（武魂平票），窗口只放开询问、不放开向死者授予。
    """

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - 仅调试可读性
        return "CANCELLED"


Cancelled = _Cancelled()
"""``ask`` 的取消哨兵（见 :class:`_Cancelled`）；名字是单数常量，按身份比较。"""

_NOT_STRUCTURED: object = object()
"""``submit`` 的三态哨兵：这个 ``ActivateSkill`` **不是**结构化入口的候选。

``None`` = 结构化校验通过；字符串 = 首个失败原因；本哨兵 = 走原来的成员判定路径
（也含所有非 ``ActivateSkill`` 的行动）。三态必须分开，否则"不合格但也不是结构化入口"
会被误当成"校验通过"。
"""

_NOT_CONVERSION: object = object()
"""``submit`` 的转化确认哨兵（W4-fix-2）：这次提交**不是**转化技清单确认。

``None`` = 清单解析通过（答案在 :attr:`Engine._conversion_answer`）；字符串 = 首个失败
原因；本哨兵 = 不适用，继续走普通复合动作 / 成员判定。
"""

_NOT_DESIGNATION: object = object()
"""``submit`` 的附带指定哨兵（W5-02a）：这条 ``UseCard`` **不带** ``designations``。

``None`` = 它是本次 ``PlayPhaseQuery.designation_actions`` 的成员；字符串 = 首个失败
原因（要写进拒绝记录）；本哨兵 = 不是附带指定动作，交给既有路径。
"""

class _TurnSeat:
    """``_dispatch_phase_body`` 的 ``actor`` 缺省值：**当前回合角色**（既有帧外口径）。"""

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - 仅调试可读性
        return "TURN_SEAT"


_TURN_SEAT = _TurnSeat()
"""缺省不能用 ``None`` 表达"没给"——``None`` 在这里是**有意义的值**：L0「游戏开始时」的
帧外派发没有当前回合角色，记录 ``actor`` 与帧 ``source`` 都必须是 ``None``（票 03 A2）。
故用三态哨兵（同 ``SUSPEND`` / ``_NOT_STRUCTURED`` 的姿态），既有调用点一字不改。
"""

_BooleanPlayerFlag = Literal[
    "luoyi_active",
    "luoyi_until_next_turn",
    "zhichi_active",
    "paoxiao_bonus",
    "zhaxiang_active",
    "tianyi_won",
    "tianyi_lost",
]
"""座位级布尔技能状态的字段闭集（:meth:`Engine._set_player_flag` 的 ``field``）。"""


ROUND_LIMIT = 300
"""对局**轮次上限**（用户 2026-11-04 裁定：第 300 回合结束即平局，避免膀胱局）。

"大战300回合不分胜负，鸣金收兵"。落在 :meth:`Engine._finish_round_and_advance` 的
**绕圈分支**：自然指针走完第 300 圈（即将把 ``round`` +1）时不再 +1，直接判平局并终止。

**不进 ``RuleConfig``**：``rule_config`` 会进 journal 头部 / 会话载荷的序列化面，加字段会
改 47 条金录像的字节（E1）。它是引擎常量：没有一条标准录像打到 300 轮，故既有录像逐字节
不变；测试用构造局面把 ``round`` 放在边界上。
"""

PUBLIC_SURFACE_SKIPPED_DELTAS: frozenset[str] = frozenset({"card_event"})
"""**纯表现 delta**：照落记录流，但**不**进 AI 的公开面缓冲（shan-shenzhaoyun 票 09）。

公开窗口是**零和**的（``PUBLIC_SURFACE_RECENT_LIMIT`` = 32 条，新事实挤掉最旧的）：一批
8 种子 5 人局的实测里 ``card_event`` 一个人就有 589 条，会把既有行为事实（含
``delta:hp_change``）挤出窗口 ⇒ 身份推断读到的证据面被换掉 ⇒ 决策翻转（seed 7 第 107
决策 ``响应 5.0 → -5.0``）。``card_event`` 的载荷本来就是 ``card_move`` + 产物
（``product`` / ``sources``）的**重复表述**，AI 读 ``card_move`` 已能回答"这次使用搬了
哪张牌、从哪搬到哪"，故这里只对它关掉公开面那一半。

**跳过的是公开面，不是记录流 / 归因**：``card_event`` 记录照发（金录像 / 前端 /
``ENGINE_LEVEL_FACT_CLASSES`` 的 ``delta:card_event`` 登记都照旧——那张表服务"无起因的
引擎级事实"这一封闭集，与公开面缓冲是两个关心点）。``show`` / ``card_reveal`` **不**在
集合里：前者是后者 1:1 的载荷改名，同一批实测对 AI 视图零影响（7 条事实，抑制它不改变
任何一行候选）。
"""


class Outcome(BaseModel):
    """终局判定结果；由唯一的 :meth:`Engine.check_game_end` 产出。

    ``side`` / ``winners`` 形状统一（票 25 / 决策回票 14 §1）：无身份局填
    ``side=None``、胜局 ``winners=(获胜座位,)``、平局 ``()``；身份局 ``winner=None``、
    ``side`` 与 ``winners`` = 获胜一侧的全部座位（**含阵亡者**、按座位升序）。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    result: Literal["winner", "draw"]
    winner: int | None = None
    side: Side | None = None
    winners: tuple[int, ...] = ()
    reason: str


ACTIVATION_QUERY_SEQ_KEY = "_activation_query_seq"
"""帧私有：这一帧最近一次 ``SKILL_ACTIVATION`` 询问的序号（skills-voice 票 01）。

已接受的 ``ActivateSkill`` 记录据此找回它的"发动号"；帧私有 ⇒ 不进记录流，
47 条金录像的字节不变。
"""

CARD_USE_EVENT_KEY = "_card_use_event_index"
"""帧私有：这一帧的卡牌事实在 ``Engine.card_events`` 里的下标（bug-batch 2026q5 票 09）。

给"这次使用的牌在结算里被替换"（【朱雀羽扇】）留一个翻牌面的入口：锚点（``seq``）与
记录流一个字节都不动，只把缓冲里那条 ``CardUseEvent.card`` 换成最终产物。帧私有 ⇒
不进记录流。
"""


@dataclass(frozen=True, slots=True)
class SkillActivation:
    """一次**技能发动**的公共事实（lei 票 06）：谁、哪条技能、打给谁、锚在哪条记录。

    它**不是**记录流的一条记录：47 条金录像的冻结字节不许动（E1），而锁定技（派发环直接
    跑 handler、不发激活询问）与转化技（确认被解析成**普通使用**）在记录面本来就没有技能
    归属。于是引擎把"这一次真的跑了哪条技能"记进一份**帧外**的只增缓冲（
    :attr:`Engine.skill_activations`），接入层
    （``sgs_web.projection.skill_events_after``）把它与记录流里"点名了技能的动作"合成同一条
    ``skill_events`` 通道——前端判据因此一字不改，**未来新技能自动获得特效**。

    它**只服务表现层**：规则层一个读者都没有（不进帧私有数据、不参与任何判据），也不消耗
    随机数 ⇒ 既有金录像逐字节不变。
    """

    seq: int
    """锚点 = 产生这次发动的那条**记录**的 ``seq``（前端回放到它时演出）。

    取"此刻最后一条记录的序号"：锁定技在派发前刚落下 ``timing`` 记录（或它自己的效果体
    已经发了 delta），两种都落在同一个回放步里，前端按 ``seq`` 释放事件的语义不变。
    """

    seat: int
    """发动者座位 = 技能实例的**持有者**（不是帧的 ``source``：伤害来源 / 牌的使用者）。"""

    skill_id: str
    """技能的全限定 id（中文名由接入层展示表回答，引擎不自建映射）。"""

    targets: tuple[int, ...] = ()
    """这次发动指定 / 作用的目标（公开事实）；空元组 = 不画线（只飘名 + 白光）。"""

    activation_id: int = 0
    """**一次发动**的身份（skills-voice 票 01）：同一件事的多条公告共用一个号。

    勤政一次发动产 3 条（三个不同 ``seq``）、界遗计一次发动产 2 条（两个已接受的
    ``ActivateSkill``）——它们必须共享一个号，前端才做得到"一次发动 = 一句台词"。
    号由引擎发（:meth:`Engine.enter_activation`），不靠接入层倒推：记录面没有这个身份
    （``QueryRecord`` 无 key/depth/frame_id，帧外派发 ``frame_id`` 恒 0）。
    """

    ink: bool = True
    """这一条要不要**亮墨字**（``False`` = 只出声）。两轴的来源见
    :mod:`sgs.skills.ink_announce` 与 :attr:`~sgs.skills.catalog.Hook.announce`。"""

    variant: str | None = None
    """台词变体目录（skills-voice 票 02）：``None`` = 这条技能不分变体。

    唯一的写入方 = 自己算得出变体的 handler
    （:meth:`Engine.announce_skill` 的 ``variant`` 参数；今天的唯一载体 = 皇甫嵩【整军】的
    「整肃判定出结果」那一条：``"成功"`` / ``"失败"``，对应素材目录
    ``voice/整军/成功/`` 与 ``voice/整军/失败/``）。**自由串**：引擎不认识它的取值，
    也不按它改任何结算——接入层把它原样透传，前端只在"找哪一层目录"时用它。
    """


@dataclass(frozen=True, slots=True)
class SkillTargetHint:
    """一次技能发动**在流水线里点选的座位**（2026-12-15 手感批；表现层专用）。

    与 :class:`SkillActivation` 同一姿态：不是记录流的一条记录，住在帧外只增缓冲
    :attr:`Engine.skill_target_hints` 里。它补的是「技能目标线」（前端按
    ``skill_events[].targets`` 画）在记录流里拿不到的那一半：

    - 一次交齐的复合提交（预发动清单）⇒ ``ActivateSkill.choices`` 里就有 ``seat:N``，
      接入层从记录流那条自己派生出 ``targets``（既有行为）；
    - **逐步问出来**的座位（`PickSeats` 步骤）⇒ 座位只活在流水线的答案里，记录流里别人的
      ``SelectOption`` 应答连具体选项都被裁掉了（不泄露契约），接入层看不见 ⇒ 线画不出来。

    故这里按 ``(seat, skill_id)`` 由接入层并回那次发动的 ``skill_events`` 事件
    （``sgs_web.projection.skill_events_after``）。不按技能名打表：谁在流水线里点了座位，
    谁就有一条。**只服务表现层**：不进记录流、不改状态、不消耗随机数。
    """

    seq: int
    """锚点 = 取这条事实那一刻**最后一条记录**的 ``seq``（流水线答完、``effect`` 之前）。"""

    seat: int
    """发动者座位（流水线的 ``owner``：技能持有者 / 被问的那一位）。"""

    skill_id: str
    """技能的全限定 id（与 ``ActivateSkill.skill_id`` 同形，接入层据此配对）。"""

    targets: tuple[int, ...] = ()
    """这次发动点选的座位（``PickSeats`` 答案的并集，去重保序）。"""


@dataclass(frozen=True, slots=True)
class DamageEvent:
    """一次**伤害事实**的公共面（damage-fx 票 01）：谁打了谁、多少点、什么属性、锚在哪条记录。

    与 :class:`SkillActivation` 同一姿态：**不是**记录流的一条记录，而是引擎侧的只增缓冲
    （:attr:`Engine.damage_events`）里的一条。理由：
    :class:`~sgs.state.deltas.HpChangeDelta` 只有 ``seat / before / after / amount`` 四个
    字段——金录像逐字节冻结，一格都加不得——而"剑光从来源那张武将牌飞到中剑那张"恰好要
    来源与属性这两样记录面没有的事实。

    它**只服务表现层**：规则层一个读者都没有（不进帧私有数据、不参与任何判据），也不消耗
    随机数 ⇒ 既有金录像逐字节不变。缺省为空元组的读取方（只喂静态 jsonl 录像的回放）
    因此只少这一路表现。
    """

    seq: int
    """锚点 = 伤害数值定稿那一刻**最后一条记录**的 ``seq``（前端回放到它时演出）。

    与 ``note_skill_activation`` 同一口径：定稿落在 ``DAMAGE`` 帧中间，此刻最后一条记录
    恒在本批里（``seq > after`` 因此恒成立），轮询不会重复下发。
    """

    source: int | None
    """造成伤害的座位号；``None`` = 无来源伤害（判定类 / 拼点类），前端**不猜来源**。"""

    target: int
    """受到伤害的座位号。"""

    amount: int
    """这次伤害的**全额**（护甲吸收的部分不减，与 ``frame.data["amount"]`` 同一口径）。"""

    nature: DamageNature | None
    """伤害属性，原样透传帧上的 ``nature``；``None`` = 牌面没声明（等同无属性）。

    记录面**不筛**属性（火 / 雷照样记一条）：筛选是表现层的事（本 effort 只播 ``NORMAL``）。
    """


@dataclass(frozen=True, slots=True)
class DamagePreventedEvent:
    """一次**免疫伤害事实**的公共面（immune-fx 票 01）：谁朝谁砍的那一刀没落地、锚在哪条记录。

    与 :class:`DamageEvent` 同一姿态（**不是**记录流的一条记录，而是引擎侧只增缓冲
    :attr:`Engine.damage_prevented_events` 里的一条）：被防止的伤害在记录流里**什么都不留**
    —— 没有 ``hp_change``、没有 ``damage_events``，只表现为"缺一条记录"。而动画要演"这一下
    挡下来了"，必须有一个正向事实可用。

    字段面**刻意只有三格**（用户裁定 Q4 / Q6 / Q11）：不区分技能、不带伤害值、不带属性——
    所有免疫播**同一个**画面；将来想分化再加，今天先不给死数据。

    它**只服务表现层**：规则层一个读者都没有（不进帧私有数据、不参与任何判据），也不消耗
    随机数 ⇒ 既有金录像逐字节不变。缺省为空元组的读取方（只喂静态 jsonl 录像的回放）因此
    只少这一路表现，不报错。
    """

    seq: int
    """锚点 = 数值定稿那一刻**最后一条记录**的 ``seq``（前端回放到它时演出）。

    与 ``note_damage`` / ``note_skill_activation`` 同一"按记录序号释放"口径：定稿落在
    ``DAMAGE`` 帧中间，此刻最后一条记录恒在本批里（``seq > after`` 因此恒成立），
    轮询不会重复下发。
    """

    source: int | None
    """造成这次伤害的座位号；``None`` = 无来源伤害（判定类 / 拼点类），前端**不猜来源**。"""

    target: int
    """这一次免疫落在了哪个座位上（被防止 / 被磨到 0 的那个目标）。"""


@dataclass(frozen=True, slots=True)
class LifeLossEvent:
    """一次**失去体力事实**的公共面（vital-fx 票 01）：谁失去了多少点、锚在哪条记录。

    与 :class:`DamageEvent` / :class:`SkillActivation` 同一姿态：**不是**记录流的一条记录，
    而是引擎侧的只增缓冲（:attr:`Engine.life_loss_events`）里的一条。理由：记录面分不出
    「失去体力」与「受到伤害」——两者都落 ``FrameKind.LIFE_DECREASE`` / ``hp_change``，
    唯一判据是帧私有的 ``LIFE_DECREASE_DAMAGE_KEY``（**不进记录流**）；而护甲全吸收的伤害
    又连一条 ``hp_change`` 都没有。失去体力因此需要一条自己的事件源。

    失去体力**没有来源、没有属性**（【苦肉】/【反间】/【诈降】的代价：不走伤害修正链、
    也不碰护甲）：故这里只有 ``seq`` / ``seat`` / ``amount`` 三个字段，前端**不猜来源**。

    它**只服务表现层**：规则层一个读者都没有（不进帧私有数据、不参与任何判据），也不消耗
    随机数 ⇒ 既有金录像逐字节不变。缺省为空元组的读取方（只喂静态 jsonl 录像的回放）因此
    只少这一路表现。
    """

    seq: int
    """锚点 = 体力写入那一刻**最后一条记录**的 ``seq``（前端回放到它时演出）。

    即这次失去体力产生的那条 ``hp_change`` 记录：与 ``note_damage`` 同一"按记录序号释放"
    口径，也保证它一定落在本批记录里（``seq > after`` 恒成立），轮询不重复下发。
    """

    seat: int
    """失去体力的座位号（失去体力没有"来源"，它**就是**这个座位自己）。"""

    amount: int
    """这次**真的**掉了多少点体力 = ``before - after``（不是帧上的 ``amount``）。

    失去体力没有伤害修正链，两者今天相等；但取差值才是"真的掉了多少"的定义，将来夹体力
    上限 / 别的子帧也不会漂。
    """


@dataclass(frozen=True, slots=True)
class CardUseEvent:
    """一次**卡牌使用 / 打出**事实的公共面（chain-death-voices 票 03）：谁用了、什么牌、锚在哪。

    与 :class:`DamageEvent` / :class:`SkillActivation` 同一姿态：**不是**记录流的一条记录，
    而是引擎侧的只增缓冲（:attr:`Engine.card_events`）里的一条。理由：记录流里一次使用只有
    ``card_move(reason=USE)``（手牌 → 处理区），而
    :class:`~sgs.state.deltas.CardMoveDelta` 只有 ``cards / from_zone / to_zone / reason``
    ——金录像逐字节冻结，一格都加不得——但"这次**当成什么牌**使用 / 打出"（转化 / 纯虚拟的
    产物牌型）与"使用者是男是女"这两样事实，记录面根本没有；合成 / 猜测都不行。

    它**只服务表现层**（卡牌语音按产物牌型 + 使用者性别选素材）：规则层一个读者都没有，
    也不消耗随机数 ⇒ 既有金录像逐字节不变。缺省为空元组的读取方（只喂静态 jsonl 录像的
    回放）因此只少这一路表现。
    """

    seq: int
    """锚点 = ``push_frame`` 之后**最后一条记录**的 ``seq``（前端回放到它时出声）。

    两个入口都在自己的帧（``USE`` / ``PLAY``）压栈**之后**立刻取它，故锚点恒是那条帧记录；
    与 ``damage_events`` 同一"按记录序号释放"口径——``seq > after`` 才下发，轮询不重复。
    """

    seat: int
    """使用 / 打出的座位号（前端据此找"使用者"的性别——性别是**武将牌**的事实）。"""

    card_type: str
    """**产物**牌型（转化 / 纯虚拟 = "当成什么牌"，不是来源实体牌）。语音按它查表。"""

    card_name: str
    """产物牌名（展示事实，与 ``card_type`` 同源；前端不按它查表）。"""

    gender: Gender | None
    """使用者的武将性别；``None`` = 无武将模式（前端回落 ``male``，引擎不猜）。"""

    virtual: bool
    """``True`` = 转化 / 纯虚拟产物（同一条语音，但事实要分辨得出来）。"""

    voice: bool = True
    """这一条要不要**播通用卡牌语音**（缺省 ``True``；``False`` = 专用台词接管）。

    mo-caozhi 票 01 的唯一用途：【愁醴】由**魔曹植本人**使用时，播的是他的专属台词
    （``voice/愁醴/``，走纯语音的发动通道 ``ink: false``），**不播**卡牌的通用语音
    （别的角色用它时按【酒】的声音，那一档 ``voice`` 仍是 ``True``）。接入层据此把这条
    从 ``card_events`` 里摘掉（该通道只服务语音）——前端因此不必认识武将。
    """

    card: CardRef | None = None
    """**纯虚拟牌**的牌面（bug-batch 2026q5 票 09 / R9）；其余一律 ``None``。

    为什么只有纯虚拟牌带：记录流里**没有任何一格**能携带一张"没有来源实体牌"的牌面——
    ``FrameRecord`` 不记帧私有 ``data``（``journal.py:400``），纯虚拟牌又不落任何区域
    （没有 ``card_move``）。于是舞台只认 ``action.card``、飞行只认 ``card_move``、快照只认
    "此刻还在栈上"，三类在**技能内部** ``start_use`` 出来的纯虚拟牌（【八卦阵】的视为
    【闪】、界【仁德】/【影箭】/【神速】…）上一个都命中不了。这里是那唯一能按 ``seq``
    下发牌面的通道，前端据此合成一条处理中舞台项 + 一次飞行。

    **转化牌不带**（``card.is_virtual and not card.virtual_sources`` 才填）：它们有来源
    实体牌，``card_move`` / 产物映射已经覆盖；而把所有虚拟牌都填上会把【蛊惑】未验明牌的
    来源实体牌带出去（`concealed_guohuo_cards` 的隐私口径）。
    """


@dataclass(frozen=True, slots=True)
class StageCause:
    """一条**牌移动**的起因（stage-caption 票 01）：题名里"谁用什么对谁做了什么"的那几段。

    与 :class:`SkillActivation` / :class:`DamageEvent` / :class:`CardUseEvent` 同一姿态：
    **不是**记录流的一条记录，而是引擎侧只增缓冲（:attr:`Engine.stage_causes`）里的一条。
    理由：记录流里一次搬牌只有 ``card_move``（``cards / from_zone / to_zone / reason``），
    **没有技能身份**——帧记录只带 ``frame_kind``，技能 id 住帧私有 ``data``
    （``journal.py:400`` 明写不记）；判定起因（那张【乐不思蜀】/【洛神】）同样只在帧里。
    三样都无法从记录流 join 出来：``SkillActivation.seq`` 是发布锚点、不是因果边。

    它**只服务表现层**：规则层一个读者都没有，也不消耗随机数 ⇒ 既有金录像逐字节不变。
    """

    seq: int
    """锚点 = 这条 ``card_move`` / ``show``（旧档 ``card_reveal``）记录自己的 ``seq``
    （前端回放到它时出题名）。"""

    skill_id: str | None
    """**技能实例 id**（起因是技能时；``None`` = 起因是牌或引擎级事实）。"""

    card: CardRef | None
    """当前**正在结算的牌**（起因是牌时：五谷丰登亮出 / 乐不思蜀判定 / 火攻展示）。"""

    targets: tuple[int, ...]
    """这次结算声明的目标（题名「使用·单目标」那一档要它；多目标 / 零目标拼成「使用」）。"""

    reason: str | None
    """移动原因（``USE`` / ``DISCARD`` / ``LOSE`` / ``PUT`` / ``JUDGE`` / ``REFORGE`` /
    ``PINDIAN``；展示档（``show`` / 旧 ``card_reveal``）为 ``None``）。快照路径靠它回答
    "这是哪种动作"。"""

    from_zone: str | None
    """来源区名（快照路径要判"拆别人的牌"与"装备顶替"这两档）。"""

    from_seat: int | None
    """来源区的座位（``None`` = 牌堆 / 弃牌堆这类共享区）。"""

    to_zone: str | None
    """去向区名（``processing`` / ``discard`` 才出题名）。"""

    owner: int | None
    """这次移动的**主体座位**（记录里的 ``owner``；展示档取 ``show.seat``）。

    题名的第一段就是它；快照路径（没有那条记录）全靠这份戳回答"这是谁的牌在动"。
    """

    frame_kind: str | None
    """承载这次移动的**结算帧 kind**（``USE`` / ``PLAY`` / ``JUDGE`` / ``REJUDGE`` / ``SKILL`` …）。

    使用与打出在记录面上**同形**（都是 ``reason=USE``，``MoveReason`` 没有 ``PLAY``），
    唯一的分辨判据是这个帧 kind；它只随 ``FrameRecord(push)`` 下发，而那条记录可能早于
    本批游标 ⇒ 把判据在落账时一并戳下来，前端 / 投影就不必回头扫记录流。
    """


@dataclass(frozen=True, slots=True)
class CardShortfallNotice:
    """一次「区域中指定牌不足」的**私有瞬时反馈**（mo-caozhi 票 01 / FW02 / F1）。

    与 :class:`SkillActivation` / :class:`DamageEvent` 同一姿态：**不是**记录流的一条记录，
    而是引擎侧的只增缓冲（:attr:`Engine.card_notices`）里的一条。理由有两条：

    - **私有**：它只该给"应得而没有得到"的那个座位看。记录流是公开事实、会广播给所有
      视角，所以不足反馈不能落记录（否则旁观者也收到一条"某人拿牌失败"）；
    - **瞬时且无规则含义**：不进帧私有数据、不参与任何判据、不消耗随机数 ⇒ 既有金录像
      逐字节不变；回放 / 静态录像没有这条通道时只少这一路表现。

    ``notice_id`` 是**请求级**的唯一号（引擎单调发号）：同一次请求的两区都失败只出一条、
    且客户端按它去重（轮询重复下发同一号不会闪两次）。``seq`` = 发这条时**最后一条记录**
    的序号，接入层与其余派生通道共用同一个 ``after`` 游标。
    """

    seq: int
    notice_id: int
    seat: int
    """接收者（应得牌的那个座位）；也只有他能看到这条提示。"""
    wanted: int
    """这次请求要几张。"""
    taken: int
    """实际拿到几张（``taken < wanted`` 才发这条）。"""
    zones: tuple[str, ...] = ()
    """这次检索的区域名（按 ``zones`` 的顺序；只服务排障与测试读数）。"""


def _zone_name(ref: Any) -> str | None:
    """区域坐标 → 区名（``ZoneRef`` 或已序列化 dict 两种形状都吃）。"""
    if ref is None:
        return None
    zone = getattr(ref, "zone", None)
    if zone is None and isinstance(ref, dict):
        zone = ref.get("zone")
    return None if zone is None else str(getattr(zone, "value", zone))


def _zone_seat(ref: Any) -> int | None:
    """区域坐标 → 座位（共享区为 ``None``）。"""
    if ref is None:
        return None
    seat = getattr(ref, "seat", None)
    if seat is None and isinstance(ref, dict):
        seat = ref.get("seat")
    return None if seat is None else int(seat)


def _card_from_hand(state: GameState, source: int, card: CardRef) -> bool:
    """这张使用 / 打出的牌此刻是不是**手牌**（M6 票 16 的界【涯角】判据）。

    必须在牌离开手牌**之前**调用（``start_use`` / ``play_card`` 建帧时）：
    - 实体牌：它在来源座位的手牌区里；
    - 转化牌：【涯角】牌面写的是"使用或打出**手牌**"，单源 / 多源转化的来源牌只要有一张
      在手牌区就算（【丈八蛇矛】是两张手牌）；
    - 纯虚拟牌：没有来源实体牌（【八卦阵】的视为【闪】）⇒ 不是手牌。

    结果写进 USE / PLAY 帧的 ``from_hand``（帧私有载荷、不进记录流），故钩子仍按统一的
    ``(host, frame)`` 面读它，引擎不把"哪条技能读它"写死在这里。
    """
    if card.is_virtual:
        hand = state.player(source).hand
        return any(card_id in hand for card_id in card.virtual_sources)
    return card.card_id in state.player(source).hand


def _response_suits_of(frame: Frame | None) -> tuple[str, ...] | None:
    """承载帧上的"本次使用响应牌面收窄"（feng-guanyu 票 04；缺键 ⇒ ``None`` = 不限）。

    USE 帧上的 :data:`~sgs.state.RESPONSE_SUITS_KEY` 随 ``steps.use_push_resolve`` 的
    ``dict(frame.data)`` 继承进 RESOLVE 帧，故响应窗口只要读**承载帧**这一个对象，
    不必沿结算栈找 USE 帧；嵌套（无懈回应无懈）各自读自己那一层，互不串味。
    """
    if frame is None:
        return None
    suits = frame.data.get(RESPONSE_SUITS_KEY)
    return None if suits is None else tuple(suits)


def _answer_targets(action: Action) -> tuple[int, ...]:
    """一条**步骤答案**涉及的目标座位（ai-view 票 04 的聚合计数 / 关系面用）。

    只读**真实动作自己**的座位字段：``UseCard.targets`` + 借刀的 ``designations``，按出现
    序去重。不再掺窗口主体（濒死 / 响应的 ``dying`` / ``target``）——那是"这一问在什么
    窗口"（:attr:`~sgs.state.PublicFact.window`），不是**这条动作**对谁做的；两件事分开记，
    事实才与动作逐字对应。
    """
    seats: list[int] = []
    for raw in (*getattr(action, "targets", ()), *getattr(action, "designations", ())):
        seat = int(raw)
        if seat not in seats:
            seats.append(seat)
    return tuple(seats)


def _answer_step(query: Query) -> str | None:
    """这条答案问的是**哪一个步骤**（ai-view 票 06；形状见 ``PublicFact.step``）。

    只有"选项 / 座位"两类询问带步骤标识：它们的 ``skill_id`` 就是 ``step_option_key`` 的
    形状（``<短技能 id>:<步骤键>[:序号]``，手写段机给全限定 id）。其余询问的 ``skill_id``
    要么是**技能**（``SKILL_ACTIVATION`` / ``SELECT_CARDS`` 的发动后步骤），要么根本没有
    ——把技能 id 当步骤键喂给可见性表只会整批判成"未登记"，故这里只取这两类。
    """
    if query.kind not in (QueryKind.SELECT_OPTION, QueryKind.SELECT_OPTIONS):
        return None
    return str(getattr(query, "skill_id", "") or "") or None


def _answer_hidden(cause: Cause | None, step: str | None) -> bool:
    """这条步骤答案的边界值是不是 ``HIDDEN``（ai-view 票 06；票 05 的可见性表）。

    **读表住引擎**：``sgs.state`` 是 ``sgs.skills`` 的下层（子包边界纪律禁止深层跨子包
    import），故写点在这里把"这一步的答案进不进公开面"解析成布尔、随事实落盘；投影只读
    结果。表里没有这一行（手写段机的答案）⇒ ``False``。
    """
    if step is None:
        return False
    return step_visibility_of(cause, step) is StepVisibility.HIDDEN


def _child_payload(
    kind: FrameKind,
    parent_data: dict[str, Any],
    scalars: Sequence[tuple[str, Any]],
    *,
    targets: tuple[int, ...] | None = None,
) -> dict[str, Any]:
    """子帧载荷 = 从使用帧继承 ``source`` / ``targets`` / ``card`` / ``use_timing``
    + 行为表的标量字面量。

    ``use_timing`` 一路带着走，好让"这次使用是从哪个窗口开的"在后面每一层都读得到
    （濒死求桃开的【桃】用它把自己的回复结算与行为表的效果帧区分开，票 21）。
    伤害帧再规范化成官方**六要素**（票 07 §6）：``target`` = 唯一目标、
    ``channel`` = 使用的实体牌、``chain`` 恒 ``False``；``nature`` 读伤害步的声明
    （火杀 FIRE / 雷杀 THUNDER），未声明即 ``NORMAL``——属性住行为表，``CardRef`` 无此字段。

    ``targets`` 由效果执行器显式给**当前目标**（票 27）：多目标结算里每一层效果都只
    作用于 ``targets[cursor]``，子帧因此不会把整张牌的目标列表继承下去。
    """
    data: dict[str, Any] = {
        "source": parent_data.get("source"),
        "targets": tuple(parent_data.get("targets", ())) if targets is None else tuple(targets),
        "card": parent_data.get("card"),
        "use_timing": parent_data.get("use_timing"),
    }
    if "deal_bonus" in parent_data:
        # 使用级的来源侧伤害加伤（M5-04 的【酒】+1）：随使用帧 → RESOLVE → DAMAGE 一路带走。
        # 只在**有**这个键时继承，故其它牌的子帧载荷与旧路径逐键相同（帧私有，不进记录流）。
        data["deal_bonus"] = parent_data["deal_bonus"]
    for key, value in scalars:
        if key in data:
            raise ValueError(f"行为表的标量 {key!r} 会覆盖子帧继承的字段")
        data[key] = value
    if kind is FrameKind.DAMAGE:
        targets_value = data["targets"]
        data["target"] = targets_value[0] if targets_value else None
        data["channel"] = data["card"]
        data.setdefault("nature", DamageNature.NORMAL)
        data["chain"] = False
    return data


def _raw_kind(response: object) -> str:
    """损坏载荷声明的 ``kind``；读不出来就报 Python 类型名（只作诊断）。"""
    if isinstance(response, dict):
        kind = response.get("kind")
        if isinstance(kind, str):
            return kind
    return type(response).__name__


def _raw_answers_seq(response: object) -> int | None:
    """尽量从损坏载荷里取出 ``answers_seq``；只作诊断，不参与任何判定。"""
    if isinstance(response, dict):
        value = response.get("answers_seq")
    else:
        value = getattr(response, "answers_seq", None)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _first_validation_issue(error: ValidationError) -> str:
    """结构错误的首条"路径 + 说明"，好让记录流里的拒绝能直接定位。"""
    first = error.errors(include_url=False)[0]
    where = ".".join(str(part) for part in first["loc"]) or "（根）"
    return f"{where}: {first['msg']}"


def _raw_text(response: object) -> str:
    """损坏载荷的 canonical 文本，供记录流留存；不可 JSON 化时退化为 ``repr``。"""
    payload = response.model_dump(mode="json") if isinstance(response, BaseModel) else response
    try:
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        return repr(response)


def _activation_payload(
    activation: Mapping[str, tuple[Any, ...]],
    skill_id: str,
    timing: Timing | None,
    *,
    state: GameState | None = None,
    owner: int | None = None,
) -> dict[str, Any]:
    """复合动作的帧私有载荷：``(picks, choices)`` + 归属。

    归属同时带 **技能 id**（给记录 / 调试）与**流水线名**（给
    :func:`~sgs.skills.flow._activation_belongs`）。后者是必需的：界版技能的流水线名带
    ``jie_`` 前缀（``jie_rende`` / ``jie_tuxi``），与技能 id 的短名（``rende`` / ``tuxi``）
    不再相等；只按短名判归属会让界版的**复合动作不被摊回**、改去逐步重问（M6 票 16
    的界【仁德】第一次撞到）。流水线名在**提交那一刻**按同一份登记表解析，与执行器随后
    读到的是同一个对象。

    ``state`` / ``owner``（qunying 票 10）：声明了 ``flow_resolver`` 的技能按**持有者状态**
    现算那一份（【谦逊】的代价 / 效果是两个事件）；不传则读静态登记表，与引入本机制之前
    逐字相同。
    """
    payload: dict[str, Any] = {**activation, "skill_id": skill_id}
    flow = flow_for(skill_id, timing, state=state, owner=owner)
    if flow is not None:
        payload["flow"] = flow.name
    return payload


def _conversion_use_context(kind: QueryKind) -> UseContext:
    """询问种类 → 转化清单源牌置灰读的**使用语境**（table-ux-overhaul 票 12）。

    映射只在这里做一次，清单派生（:func:`~sgs.skills.conversion_preactivations`）不按
    询问种类自己猜：``check_usable`` 的第一条就是"这个语境下有没有使用时机"，而三个语境
    恰好是候选生成侧已有的三档（:class:`~sgs.effects.UseContext`）：

    - ``PEACH``（濒死求桃）⇒ ``NEAR_DEATH``；
    - ``DODGE`` / ``RESPOND``（响应窗口）⇒ ``RESPONSE``；
    - 其余（今天只有 ``PLAY_PHASE`` 会带转化候选）⇒ ``PLAY_PHASE``。
    """
    if kind is QueryKind.PEACH:
        return UseContext.NEAR_DEATH
    if kind in (QueryKind.DODGE, QueryKind.RESPOND):
        return UseContext.RESPONSE
    return UseContext.PLAY_PHASE


class Engine:
    """一局的驱动器：显式结算栈 + 回合环 + 记录流。"""

    def __init__(
        self,
        state: GameState,
        *,
        seed: int,
        init_records: Sequence[JournalRecord] = (),
        shuffle_source: Randomness | None = None,
        journal: bool = True,
        ask_policy: AskPolicy = AskPolicy(),
    ) -> None:
        self.state = state
        self.ask_policy = ask_policy
        """本局的**询问策略**（table-ux-overhaul 票 02 / spec §2 Q4）。

        缺省 ``AskPolicy()`` = **OFF**：没有调用方显式打开时行为与旧口径逐字节相同
        （金录像 / ``batch_games`` / ``ai_eval`` / 旧录像回放都走这条缺省）。网页会话由
        :class:`sgs_web.session.Session` 显式传 ON。它是**会话事实**、不进记录流；随侧车
        元数据落盘、由 ``replay_journal`` 还原（:attr:`RespondContext.skip_if_empty` 是
        逐窗口的类别位，读取方是 :meth:`should_ask_respond`）。
        """
        self._journal = journal
        self._pack: ContentPack | None = None
        """本局内容包的惰性缓存（只有【愁醴】的注入读它；``None`` = 还没读过）。"""
        """是否**保留**记录流（票 11 的 opt-in 开关；缺省 ``True`` = 既有行为一字不变）。

        ``False`` 时只关**保留 / 追加**：header 与开局记录**照常构造**（spec §1.1 的
        ``norecords-append``，不是"整条不构造"），只是不装进 :attr:`_records`；局内每次
        ``_emit`` 的记录对象同样照常在调用点构造，这里只跳过 append。``_seq`` /
        ``_last_seq`` 照旧推进，故记录坐标与开记录时是同一套逻辑序号。
        """
        initial: list[JournalRecord] = [
            Header(
                seed=seed,
                pack_id=state.pack_id,
                deck_profile=state.deck_profile,
                rule_config=state.rule_config,
            )
        ]
        initial.extend(init_records)
        self._records: list[JournalRecord] = initial if journal else []
        self._seq = len(init_records)
        self._last_seq = len(init_records)

        self._activation_seq = 0
        """"一次发动"的发号器（skills-voice 票 01）：只增、从 1 起。"""

        self._activation_ids: dict[tuple[object, ...], int] = {}
        """发号键 → 号（同一件事重入时取回同一个号；不进记录流）。"""

        self._activation_of_query: dict[int, int] = {}
        """询问 ``seq`` → 发动号：已接受 ``ActivateSkill`` 那条记录因此能找回它的发动。"""

        self._current_activation_id: int | None = None
        """此刻**正在跑**的那次发动（handler 的 :meth:`announce_skill` 继承它）。"""

        self._activation_scope_stack: list[int | None] = []
        """嵌套发动的作用域栈（内层跑完恢复外层的号）。"""

        self._queue_face_queries: set[int] = set()
        """同一时机的**多候选面**（"排队面"）的询问 ``seq``。

        只服务表现层：这种面上点中的技能**还能在它自己的流程里被取消**（"是否发动"答
        ``Pass``），所以记录流里那条已接受的 ``ActivateSkill`` 不能直接算一次发动。接入层
        据此把记录流那一路从"发动"通道里摘掉，改读引擎在**效果真的开始跑**时写下的那一条
        （:meth:`note_activation_effect`）。不进记录流。
        """

        self._activation_note_info: dict[int, tuple[int, str]] = {}
        """发动号 → "效果真开跑时补记"的 ``(座位, 技能)``（多候选面上点中的候选才登记）。"""

        self._noted_activation_ids: set[int] = set()
        """已经由 :meth:`note_activation_effect` 记过一条的发动号（挂起续跑不重复记）。"""

        self._ran_activation_ids: set[int] = set()
        """**效果真的开跑**过的发动号（``Pass`` 取消的那些不在里面）。"""

        self._synthetic_activations: dict[int, SkillActivation] = {}
        """效果开跑时先落的兜底公告（handler 随后自己公告 ⇒ 撤掉它，免得同一次发动两条）。"""

        self._shuffle: Randomness = (
            shuffle_source
            if shuffle_source is not None
            else RandomSource(seed).substream("shuffle")
        )
        """洗牌子流：初次洗牌与中局重洗共用同一个位置（票 08 §3 / 票 23）。

        ``Engine.new_game`` 把初始化那次洗牌用过的同一个句柄交进来；``from_state`` 起于位置 0。
        与 ``ai`` 子流相互独立，回放不被参与者消耗随机数破坏。
        """

        self._select: Randomness = RandomSource(seed).substream("select")
        """**隐藏槽乱序**子流（票 19 §12 / 票 16 §2）：只给选择面里的他人手牌打乱位置。

        与 ``shuffle`` / ``ai`` / ``identity`` 相互独立；判定仍走 ``shuffle``（票 03 不变），
        故"新增一条子流"不扰动任何既有随机序列。
        """

        self._seed = seed
        self._hero_cards: Randomness | None = None
        """**武将牌堆抽取**子流（票 07；票 02 §4.2 B1）——**懒取**：首次真的抽牌时才派生。

        ``None`` = 本局还没抽过武将牌。派生本身是名字哈希的纯函数、不消耗任何既有子流，
        "懒"是为了让"抽牌这件事发生了没有"在代码里也是显式的一步：不抽武将牌的对局
        一个随机数都不从这里取，既有金录像因此逐字节不变。
        """

        self._deck_search: Randomness | None = None
        """**按牌名从牌堆取一张**的子流（框架票 03）——**懒取**：首次真的取牌时才派生。

        ``None`` = 本局还没调过 :meth:`take_named_card_from_deck`（或每次调用都没有候选、
        一个随机位都没取）。与 ``_hero_cards`` 同一条理由：派生是纯函数，"懒"让"这条子流
        建没建"本身成为可断言的事实——不调该入口的对局一个随机数都不从这里取。
        """

        self._random_discard: Randomness | None = None
        """**随机弃置一张牌**的子流（shiji-yong-shenmachao 票 04；神马超【霆威】④）。

        ``None`` = 本局还没调过 :meth:`random_discard`（或每次调用的目标都没牌、一个随机位
        都没取）。与 ``_deck_search`` 同姿态：派生是名字哈希的纯函数、不消耗任何既有子流，
        故不调该入口的对局一个随机数都不从这里取（47 条金录像逐字节不变）。
        """

        self._random_skill: Randomness | None = None
        """**随机一个技能**的子流（feng-simayi 票 01 / 03；锋·司马懿【锋藏】②）。

        ``None`` = 本局还没调过 :meth:`random_skill`（或池为空、一个随机位都没取）。
        与 ``_random_discard`` 逐字同姿态：懒派生、不消耗任何既有子流。
        """

        self.stack = ResolutionStack()
        self.steps: StepTable = build_steps(state.rule_config.mode)
        """帧类型 → 步骤表：使用 / 结算的步骤在 :mod:`sgs.engine.steps`。

        死亡段的形状按模式分叉（票 25）：身份局多一段"亮出身份牌前"，
        无身份局保持 M1 的四段。
        """

        self.pending: Query | None = None
        self.pending_outcome: Outcome | None = None
        self.finished = False

        self._answers: dict[
            tuple[object, ...], tuple[Action, ActivateSkill | None]
        ] = {}
        """**被接受、但还没被它自己那一问取走**的应答（票 02 的应答归属）。

        键 = :meth:`_ask_identity` 的三元组；值 = ``(应答, 复合动作载荷或 None)``。正常流程
        里提交后立刻被重入的那一问取走（恒空一瞬）；"问了、答了，但问的那一帧还没重入"时
        留在这里等它重入 —— 不重问（``CODING_STANDARDS.md`` §3）。上限见
        :data:`_ANSWER_BACKLOG_LIMIT`。
        """

        self._asked_identity: tuple[object, ...] | None = None
        """当前挂起那一问的身份；:meth:`Engine.submit` 据此把应答记到**它**名下。"""
        self._structured_activation: ActivateSkill | None = None
        """最近一次**经校验器接受**的复合 ``ActivateSkill``（W4-1）。

        ``submit`` 的成员判定之外只有这一条让开的路：复合动作不在 ``legal_actions`` 里，
        但它的 ``picks`` / ``choices`` 是**实体牌 id / 座位**（不是面内位置），后续
        ``start_skill`` / ``ask_skill_activation`` 据这个身份把载荷原样挂进帧，交给
        ``run_flow`` 跳过本人应答的步骤——而不是当成面内位置去索引。
        """

        self._activation_frame: Frame | None = None
        """最近一次 ``SKILL_ACTIVATION`` 询问的**承载帧**（票 20）。

        帧外时机的钩子（阶段体 / 回合末）用**不压栈**的持久帧发问，故应答提交时栈是空的、
        校验器读不到上下文（【诛害】的选牌池按当前回合角色算）。这里留一份引用：栈非空时
        仍以栈顶为准（既有行为逐字不变），栈空时用它——与发问时渲染清单的那份上下文同源。
        """

        self._conversion_answer: Action | None = None
        """最近一次**转化技确认**解析出的普通使用 / 打出动作（W4-fix-2）。"""
        self._skill_activations: list[SkillActivation] = []
        """**技能发动**的只增缓冲（lei 票 06；表现层专用，不进记录流）。

        两个追加点都是"技能真的跑了"这件事本身，不按技能名打表：

        - :meth:`~sgs.skills.catalog.dispatch_timing` 的派发环跑完一条**没经过激活应答**的
          候选（锁定技 / 觉醒技 / ``Hook.forced`` 强制段）⇒
          ``sgs.skills.catalog._run_candidate`` 追加一条；
        - 转化技的候选被接受、进入使用链时（``Engine.submit`` 的两条提交路）追加一条。

        经过 ``SKILL_ACTIVATION`` 应答的主动 / 触发技**不**在这里再记一遍：它们在记录流里
        有已接受的 ``ActivateSkill``，接入层仍从那份公共事实派生（既有行为逐字不变）。
        """
        self._skill_target_hints: list[SkillTargetHint] = []
        """**技能目标线的落点**（2026-12-15 手感批；表现层专用，不进记录流）。

        唯一追加点 = :meth:`note_skill_targets`（由
        :func:`~sgs.skills.flow.run_flow` 在所有步骤答完后调）：一次发动**在流水线里点选的
        座位**（``PickSeats`` 步骤的答案）。它补的是记录流拿不到的那一半——
        ``ActivateSkill.choices`` 只有"一次交齐"（预发动清单）的提交才带座位，逐步问出来的
        座位只在流水线的答案里，记录流里看不到（别人的 ``SelectOption`` 应答还被裁掉了
        具体选项）。接入层按 ``(seat, skill_id, seq)`` 把它并进 ``skill_events[].targets``，
        前端判据一字不改。与 :attr:`_skill_activations` 同一姿态：不耗随机数、不改状态 ⇒
        既有金录像逐字节不变。
        """
        self._damage_events: list[DamageEvent] = []
        """**伤害事实**的只增缓冲（damage-fx 票 01；表现层专用，不进记录流）。

        唯一追加点 = :meth:`note_damage`，只在 ``DAMAGE`` 帧的数值定稿那一步调用一次，
        故"一次伤害事件 ⇒ 恰好一条"（护甲全吸收的也照记，``amount`` 仍是全额）。
        与 :attr:`_skill_activations` 同一姿态：不耗随机数、不改状态、不进记录 ⇒
        47 条金录像逐字节不变。
        """
        self._damage_prevented_events: list[DamagePreventedEvent] = []
        """**免疫伤害事实**的只增缓冲（immune-fx 票 01；表现层专用，不进记录流）。

        唯一追加点 = :meth:`note_damage_prevented`，只在 ``DAMAGE`` 帧的数值定稿那一步
        调用一次，故"一次伤害被免疫 ⇒ 恰好一条"。判据（``Tag.PREVENTED`` 或定稿后
        ``amount <= 0``）由 :func:`~sgs.engine.steps.damage_is_prevented` 单点回答。
        与 :attr:`_damage_events` 同一姿态：不耗随机数、不改状态、不进记录 ⇒
        既有金录像逐字节不变。
        """
        self._stage_causes: list[StageCause] = []
        """**牌移动起因**的只增缓冲（stage-caption 票 01；表现层专用，不进记录流）。

        唯一追加点 = :meth:`emit_delta`（只认 ``card_move`` / ``show``），起因取
        :meth:`_active_cause`、"正在结算的牌"取最内层帧的 ``card``。与 :attr:`_card_events`
        同一姿态：不耗随机数、不改状态、不进记录 ⇒ 47 条金录像逐字节不变。
        """
        self._stage_cause_by_card: dict[int, StageCause] = {}
        """``card_id → 最后一次进处理区的起因``（**快照路径**的读口）。

        增量通道走 :attr:`_stage_causes`；刷新 / 重连后由 ``snapshot.processing`` 补出来的
        牌没有产生它的那条记录，只能按牌号回头问 :meth:`stage_cause_of`。基数 = 实体牌数
        （≤108）⇒ 与局长无关。
        """
        self._card_events: list[CardUseEvent] = []
        """**卡牌使用 / 打出事实**的只增缓冲（chain-death-voices 票 03；表现层专用）。

        唯一追加点 = :meth:`note_card_use`，只由 :meth:`start_use` / :meth:`play_card`
        两个入口在各自的帧压栈之后调一次（两入口互斥：一次动作只走其中一条）⇒
        "一次使用 / 打出 ⇒ 恰好一条"。与 :attr:`_damage_events` 同一姿态：只 ``append``，
        不写状态、不发记录、不取随机数。
        """
        self._life_loss_events: list[LifeLossEvent] = []
        """**失去体力事实**的只增缓冲（vital-fx 票 01；表现层专用，不进记录流）。

        唯一追加点 = :meth:`note_life_loss`，只由 ``steps.life_decrease_on`` 在
        "扣减体力时"那一步的末尾调用一次，且只对**不是伤害**（没有
        ``LIFE_DECREASE_DAMAGE_KEY``）且真的掉了体力的帧——故"一次失去体力 ⇒ 恰好一条"。
        与 :attr:`_damage_events` 同一姿态：只 ``append``，不写状态、不发记录、不取随机数。
        """
        self._card_notices: list[CardShortfallNotice] = []
        """**「区域中指定牌不足」的私有反馈**的只增缓冲（mo-caozhi 票 01 / FW02 / F1）。

        唯一追加点 = :meth:`note_card_shortfall`，只由 :meth:`request_named_cards` 在
        **请求级**（实得 < 要求）调一次 ⇒ 一次请求最多一条。与 :attr:`_damage_events`
        同一姿态：不耗随机数、不改状态、不进记录 ⇒ 既有金录像逐字节不变；且它是**私有**的
        （只给接收者），故接入层按查看者座位过滤后才下发，绝不广播。
        """
        self._notice_seq = 0
        """``notice_id`` 的发号器（请求级唯一；单调、从 1 起）。不进记录流。"""
        self._processing_concealed: set[int] = set()
        """**处理区里牌面不公开**的牌（ai-view 票 12；视图 / 展示面事实，不进记录流）。

        唯一来源是移动形状 + 持久公开事实（不认技能 id）：一张牌进处理区时，
        若来源是**手牌**、原因是 ``LOSE``（扣置 / 交换的第一腿）且它**没有**
        :data:`~sgs.data.CardTagType.PUBLIC_FACE` 事实 ⇒ 记进来；离开处理区（或它在
        处理区期间被公开亮出 / 标成明置）⇒ 移出。

        与 :attr:`_card_events` 同一姿态：只服务视图 / 展示（``PlayerView.processing_concealed``），
        不写 ``GameState``、不发记录、不取随机数 ⇒ 47 条金录像与 60 条基线逐字节不变。
        ``Engine.from_state`` 从空集起：构造局面里**已经在**处理区的牌按既有口径视为公开
        （它们没有经过本引擎的移动入口，进区形状无从得知）。
        """
        self._started = False
        self._charge_pools_seeded = False
        """蓄力点池的**开局播种**是否已经做过（zhugejin-sp-mou 票 00）。

        ``_start`` 会因 L0 钩子提问而重入；播种只做一次，否则"GAME_START 里获得一条蓄力技
        ⇒ 又 +x"会在续跑时被重播种抹掉。播种**不发 delta**（初值与体力上限同姿态）。
        """
        self._l0_in_progress = False
        """L0 派发（:meth:`_start`）**是否已经开始过**。

        与 ``_started`` 的区别只在挂起 / 压过子帧的窗口里可见：L0 钩子提问挂起（或压了子帧
        后返回 ``"stay"``）时 ``_started`` 仍假、本标志已真——:meth:`_step` 据此区分"L0 派发
        进行中，栈要先出空"与"构造局面（``from_state`` + ``push_frame``）里 L0 还没派发过、
        必须先跑 ``_start``"。第一次派发完成后 ``_started`` 是更持久的事实，本标志不必复位。
        """
        self._frame_causes: list[Cause | None] = []
        """**每帧的起因**（ai-view 票 04）：与 ``stack.frames`` **一一对齐**的同长列表。

        压帧时入、出帧时出。非 ``SKILL`` 帧**继承**当前起因：效果压出的子帧（使用 / 结算 /
        伤害…）是那条技能效果的一部分，它的 delta 归同一个起因；栈顶没有起因时继承
        ``None``（引擎级帧 = 引擎级事实）。``SKILL`` 帧自带新起因（见 :meth:`_skill_cause`）。

        用**与帧对齐的平行列表**而不是一个"当前起因"标量：帧可以嵌套、也可以由钩子压出后
        在钩子作用域退出**之后**才真正结算（``_run_item`` 的 ``"stay"``），齐平对齐让
        "帧活多久、它的效果就归谁"成为结构事实，不依赖调用时序。
        """
        self._hook_bodies = 0
        """正在跑的**钩子 / 接缝回调**层数（ai-view 票 04 的 fail-closed 冗余判据）。

        与 :attr:`_hook_causes` 同一个入口增减，但**独立记账**：起因栈一旦漏压，这个计数仍
        回答"此刻在不在钩子体里"，守卫因此不会被"作用域层自己坏了"骗过去。
        """
        self._hook_causes: list[Cause] = []
        """正在跑的**钩子 / 接缝**的起因栈（ai-view 票 04）。

        进入 :func:`sgs.skills.catalog._run_item` 压一层、返回时（含 ``"stay"``）弹一层。
        它就是"被动技跑在别人的帧里"的归因层：帧不换、起因换。挂起重入时按同一份声明
        重新压同一层（效果编号由声明派生，故两次压的是**同一条**）。
        """
        self._cause_mute = 0
        """**起因静音**计数（ai-view 票 04）：正数时 ``_active_cause`` 恒 ``None``。

        唯一消费者是终局收尾（:meth:`_teardown_processing`）：``finish()`` 可能从**钩子体
        内部**被调用（短摸 / 摸判定牌直接判平局），那一刻 ``_hook_causes`` 还有一层；收尾
        的搬牌是**结算结束之后**的引擎动作，不该盖成那条钩子的效果。用计数而不是清空列表：
        钩子的 ``finally`` 之后还要正常弹它自己那一层（清空会让它对不上账）。
        """
        self._pending_answer_cause: Cause | None = None
        """当前挂起那一问**被提问时**的起因（ai-view 票 04 的第二个写入点）。

        提问发生在技能 / 钩子体内部，而**应答**发生在栈空之后：若在 :meth:`submit` 时现读
        作用域，钩子层已经退出、答案会丢掉起因。故在 :meth:`ask` 建询问的那一刻把起因
        定格，答案落账时用它——"步骤答案属于**问出这一步的那条技能**"。
        """

        self._frame_seq = 0
        self._check_seq: int | None = None
        self._deaths_pending = 0
        """同批未关闭的死亡单元计数（票 14 §3）：``enter_death`` +1、DEATH 帧出栈 -1。"""

        self._batch_facts: list[DeathFact] = []
        """本批每次死亡在检测点定格的事实；批次关闭时求解一次，未终局则清空。"""
        self._turn_pc = 0
        self._move_recorded: tuple | None = None
        """最近一次**无承载帧**移动已落过记录的那个幂等键（票 07）。

        帧外移动没有 ``frame.data`` 可挂"记录过了"的标记，故这个判据住引擎上；
        重入同一批牌时不再重复落 ``MOVE_AFTER`` 记录。
        """
        self._move_operation: _OperationCursor | None = None
        """**无承载帧**移动的操作游标（票 03 的帧私有游标在 ``frame is None`` 时的落点）。

        ``move_in_frame(None, ...)``（弃牌阶段的弃置、判定阶段收尾）没有帧可挂
        :data:`_OPERATION_CURSOR`，故那份游标住引擎实例上；有承载帧的移动一律用帧私有槽。
        两者不共存：一次移动只走其中一条。回放重跑引擎时按同一份动作重建，不进记录流。
        """
        self._hand_swap_state: dict[str, Any] | None = None
        """**无承载帧**交换手牌的进度（bingshi-shi-lusu 票 04；帧外版见
        :data:`_HAND_SWAP_STATE`）。

        帧外交换没有帧可挂"搬到哪一段"的进度，故这份状态住引擎上；只有
        ``exchange_hands(None, ...)`` 会写它，两段都派发完才清回 ``None``。
        """
        self._hand_swap_cards: dict[int, tuple[tuple[int, ...], tuple[int, ...]]] = {}
        """交换双方**各自交出的牌 id**：``seq -> (a 的牌, b 的牌)``（只增缓冲）。

        与 :attr:`_stage_causes` / :attr:`_card_events` 同一姿态：**表现层专用**，规则层
        一个读者都没有、不进记录流、不耗随机数 ⇒ 金录像逐字节不变。用于网页给**参与
        交换的座位本人**补一份"换进来 / 换出去的是哪几张"（第三人拿不到，见
        ``tools/sgs_web/projection.decorate_records_swap_faces``）。
        """
        self._move_pending: list[_PendingMove] = []
        """被钩子挂起的 ``MOVE_AFTER`` **栈**（票 07 的单槽 → M6 票 25 的栈）。

        每项是 :class:`_PendingMove`：**续跑帧**（帧私有里带着钩子的询问缓存与效果游标，
        M6 票 08）与**原始承载帧**（只用于"时机记录去重"的旧语义，见
        :meth:`_flush_pending_move`）分列。字段名见该类型；读栈的代码只用属性，不按下标。

        "失去牌后"是**内联时机**，它的钩子可以提问。提问把控制权交回驱动循环之后，
        重入**不一定落在同一个步骤上**（拆顺会继续跑效果帧的后续步骤、使用链会继续跑
        L4/L5），故挂起状态存在引擎上，由 :meth:`_flush_pending_move` 在"引擎空闲"处
        接着派发完——这是"移动入口不建帧"（R1-Q2）的代价，也是它的唯一落点。

        **必须是栈**（票 25）：钩子里的摸牌 / 弃牌本身就是另一次 ``MOVE_AFTER``，它的
        钩子也可以提问（【连营】逐座摸牌里触发【清俭】）。内层先挂起、外层在展开返回时
        才知道自己也要挂起——若只有一个槽，后写的一层会覆盖另一层，被覆盖那层的续跑
        游标永久丢失、待答询问随后被下一个询问错配。内层先挂起、却在外层之后入栈，故
        入栈下标取**派发开始前**的栈深（见 :meth:`_dispatch_move_after`），而不是简单
        append：这样"最深一层永远在栈顶"（后进先出），:meth:`_flush_pending_move` 才能
        先续内层、再续外层。
        """
        self._conduction: dict[str, Any] | None = None
        """进行中的**连环传导**（M5-03 / spec §5.1.1）：名单 + 游标 + 源伤害事实。

        名单在传导开始时**一次锁定**（``seats`` 元组），此后中途新横置的角色不会进来；
        轮到时已重置 / 已阵亡的座位在派发前跳过。它是引擎规则处理，不是 ``Timing`` /
        技能钩子，故不进记录流：回放重跑引擎时会按同一份状态重建。
        """
        self._state_pending: list[_PendingStateEvent] = []
        """**排队等派发**的状态位事件（chenqun-guyong 票 03：``STATE_FLIPPED`` / ``STATE_CHAINED``）。

        :meth:`set_flipped` / :meth:`set_chained` 是**别人也在用**的共享写入口（9 个调用点：
        据守、定品、涅槃、铁索、属性伤害的重置、回合环的"回合开始前翻回"……），事件因此
        **不在写入口的调用栈里派发**：写入口只排队（惰性守卫在本容器的追加处），由
        :meth:`_flush_pending_state` 在**下一条** :meth:`_step` 的开头用一条**不压栈**的临时帧
        派发（与 :meth:`_dispatch_phase_body` 同形）。于是钩子提问 / 续跑**不需要任何调用点**
        透传 ``"stay"``——那正是 ``MOVE_AFTER`` 那种内联时机做不到的（它要专门的续跑栈）。
        队列是 **FIFO**：同一步里的两次变化按发生的先后各派发一次（读法一：值变了 = 一次事件）。
        """
        self._turn_data: dict[str, Any] = {}
        self._round_advance_owed: tuple[int, int] | None = None
        """欠下的**轮次推进**：``(刚结束的自然回合座位, 自然下家)``（用户 2026-12-04）。

        自然回合结束时只把这一对记下来，真正的 ``round + 1`` / ``ROUND_START`` 欠账 /
        每轮次数清空 / ``turn_change`` 押到**额外回合栈空、下一个自然回合起跑之前**才兑现
        （见 :meth:`_advance_turn` 第 3 条）：额外回合属于当前轮，轮次不得先走。``None`` =
        没有欠账（正常态）。与 :attr:`_round_start_pending` 同姿态地只住引擎实例——回放
        重跑引擎时按同一份状态重建，不进记录流。
        """
        self._round_start_pending: bool = True
        """「每轮开始时」还欠一次派发（feng-yujin 票 02；首个载体 = 锋·于禁【定乱】）。

        第 1 轮由 :meth:`_start` 之后的第一次 :meth:`_step_turn` 兑现；此后每轮在
        :meth:`_finish_round_and_advance` 的"轮次 +1"处重新置真。**没有载体时不落任何
        记录**（:meth:`_dispatch_round_start` 先探 ``timing_hooks_present``），标准对局的
        记录流因此逐字节不变。
        """
        self._round_end_pending: tuple[int, int] | None = None
        """「每轮结束时」押下的一次轮次推进（feng-simayi 票 03；首个载体 = 锋·司马懿【锋藏】②）。

        :meth:`_advance_turn` 想兑现 `_round_advance_owed` 时，若有 ``ROUND_END`` 载体 ⇒
        先把欠账搬到这里、原样返回；下一次 :meth:`_step_turn` 的顶部派发该时机（它能提问 /
        挂起），派发完才真正 ``_finish_round_and_advance`` —— 于是"轮次 +1 之前"这条次序
        与"钩子可以暂停"同时成立。**没有载体时这个字段恒 ``None``**、轮次推进逐字节不变。
        """
        self._phase_entry_steps: frozenset[Callable[[], Any]] = frozenset(
            (
                self._phase_prepare,
                self._phase_judge,
                self._phase_draw_start,
                self._phase_play_start,
                self._phase_discard_start,
                self._phase_finish,
            )
        )
        """六个**阶段起点**步骤（【凤魄】的「每阶段每项限一次」读 ``GameState.phase_seq``）。

        :meth:`_step_turn` 在"**新步进入**"（``_turn_pc`` 变了）且这一步在集合里时给
        ``phase_seq`` +1；同一步因挂起续跑 / 判定阶段自循环而重入时游标未变 ⇒ 不 +1。
        额外回合与额外的出牌阶段同样经过这些起点（用户 2026-11 裁定：每一个角色的每一个
        阶段都重置）。
        """
        self._turn_steps: tuple[Callable[[], Any], ...] = (
            self._turn_before_start,
            self._turn_start,
            self._phase_prepare,
            self._phase_judge,
            self._phase_draw_start,
            self._phase_draw,
            self._phase_draw_end,
            self._phase_play_start,
            self._phase_play_idle,
            self._phase_play_end,
            self._phase_discard_start,
            self._phase_discard,
            self._phase_discard_end,
            self._phase_finish,
            self._phase_finish_end,
            self._turn_end,
            self._turn_after_end,
        )

    # -- 便利包装 -----------------------------------------------------------

    @classmethod
    def new_game(
        cls,
        *,
        seed: int,
        rule_config: RuleConfig,
        pack: ContentPack,
        heroes: Sequence[str] = (),
        hero_pool: Sequence[str] | None = None,
        pinned_hero: str | None = None,
        pinned_seat: int = 0,
        hero_config: HeroDealConfig | None = None,
        journal: bool = True,
        ask_policy: AskPolicy = AskPolicy(),
    ) -> "Engine":
        """造初始状态（实例化 → 洗牌 → 发身份 → 发武将 → 发牌）并带上开局那几条记录。

        初次洗牌与后续重洗共用同一个 ``shuffle`` 子流句柄：重洗从初次洗牌之后的位置继续取数
        （票 08 §3），因此同一 seed 的整局（含每一次重洗）逐字节可复现。
        ``heroes`` / ``hero_pool`` 与 :func:`build_initial` 同义（票 02）：缺省 = 无武将模式。
        ``pinned_hero`` / ``pinned_seat`` 同义（票 19 的点将：钉住一个座位、其余随机）；
        ``hero_config`` 是票 12 的**会话配置**（禁将 + 手选），与种子一起冻结、不进记录流。
        ``journal`` 见 :meth:`__init__`：开局那几条记录**照常构造**，``False`` 时只是不保留。
        ``ask_policy`` 见 :attr:`ask_policy`：缺省 OFF（旧口径）。
        """
        shuffle_source = RandomSource(seed).substream("shuffle")
        state, init_records = build_initial(
            seed=seed,
            rule_config=rule_config,
            pack=pack,
            shuffle_source=shuffle_source,
            heroes=heroes,
            hero_pool=hero_pool,
            pinned_hero=pinned_hero,
            pinned_seat=pinned_seat,
            hero_config=hero_config,
        )
        return cls(
            state,
            seed=seed,
            init_records=init_records,
            shuffle_source=shuffle_source,
            journal=journal,
            ask_policy=ask_policy,
        )

    @classmethod
    def from_state(
        cls,
        state: GameState,
        *,
        seed: int,
        journal: bool = True,
        ask_policy: AskPolicy = AskPolicy(),
    ) -> "Engine":
        """低层入口：从**人为指定的局面**起跑（只写 header，不虚构开局记录）。"""
        return cls(state, seed=seed, journal=journal, ask_policy=ask_policy)

    # -- 记录流 -------------------------------------------------------------

    @property
    def records(self) -> tuple[JournalRecord, ...]:
        return tuple(self._records)

    @property
    def activation_frame(self) -> Frame | None:
        """**只读**：最近一次 ``SKILL_ACTIVATION`` 询问的承载帧（票 11 的步骤预览读它）。

        预览要调与校验器**同一个**池回调，而被动技的池常读帧（【流离】的使用者 /
        【麒麟弓】的目标）。校验器的取法是"栈顶优先、栈空退回这份承载帧"
        （:meth:`_validate_structured`），预览照抄同一条：调用方自己判栈。
        """
        return self._activation_frame

    @property
    def skill_activations(self) -> tuple[SkillActivation, ...]:
        """**技能发动**的派生面（lei 票 06）：只增缓冲的只读视图。

        纯内存派生态：不进 ``records``、不进会话载荷、不消耗随机数 ⇒ 47 条金录像逐字节
        不变。缺省为空元组的读取方（例如只喂静态 jsonl 录像的回放）因此只少这一路表现，
        规则与记录面一概不受影响。
        """
        return tuple(self._skill_activations)

    @property
    def queue_face_queries(self) -> frozenset[int]:
        """同一时机**多候选面**（"排队面"）的询问 ``seq``（只服务表现层的派生面）。

        这种面上点中的技能还会在自己的流程里问"是否发动"，答 ``Pass`` 就取消 ⇒ 记录流里
        那条已接受的 ``ActivateSkill`` 不能算"发动了"。接入层据这一份把记录流那一路摘掉，
        改读 :meth:`note_activation_effect` 落的那一条（效果真的开跑才算）。不进记录流。
        """
        return frozenset(self._queue_face_queries)

    def activation_id_for(self, key: tuple[object, ...]) -> int:
        """取/发一次发动的号：同一个 ``key`` 重入时取回**同一个号**（只增，从 1 起）。"""
        existing = self._activation_ids.get(key)
        if existing is not None:
            return existing
        self._activation_seq += 1
        self._activation_ids[key] = self._activation_seq
        return self._activation_seq

    def enter_activation(self, key: tuple[object, ...]) -> int:
        """进入一次发动的作用域（派发环在跑候选前调）。

        ``"stay"`` 挂起重入会带着同一个 ``key`` 再进一次，于是取回同一个号；嵌套发动把外层
        的号压栈，:meth:`leave_activation` 在 ``finally`` 里恢复。
        """
        activation_id = self.activation_id_for(key)
        self._activation_scope_stack.append(self._current_activation_id)
        self._current_activation_id = activation_id
        return activation_id

    def leave_activation(self) -> None:
        """退出当前发动的作用域（恢复外层；栈空则回到"不在任何发动里"）。"""
        self._current_activation_id = (
            self._activation_scope_stack.pop() if self._activation_scope_stack else None
        )

    @staticmethod
    def activation_key(
        frame: Any,
        timing: Any,
        key: str | None,
        *,
        depth: int,
        seat: int,
        round: int,
        skill_id: str,
    ) -> tuple[object, ...]:
        """发号键的唯一构造口（引擎与派发环共用，别处不要自己拼）。

        两个细节：① 两段式询问的第二问把派发键写成 ``"<key>:manifest"``
        （``catalog.py`` 的界【遗计】），这里**去掉后缀**，两问因此同号——它们是同一次发动；
        ② ``depth`` 在同一帧的同键嵌套里区分外层与内层（嵌套是新的一次时机实例）。
        """
        base = str(key or getattr(timing, "value", timing))
        if base.endswith(":manifest"):
            base = base[: -len(":manifest")]
        return (
            int(getattr(frame, "frame_id", 0) or 0),
            str(getattr(timing, "value", timing)),
            base,
            int(depth),
            int(seat),
            int(round),
            str(skill_id),
        )

    def note_activation_query(self, query_seq: int | None, key: tuple[object, ...]) -> int:
        """把一条询问绑到一次发动上（已接受的 ``ActivateSkill`` 记录据此找回号）。"""
        activation_id = self.activation_id_for(key)
        if query_seq is not None:
            self._activation_of_query[int(query_seq)] = activation_id
        return activation_id

    @property
    def activation_of_query(self) -> dict[int, int]:
        """询问 ``seq`` → 发动号（接入层派生 ``skill_events`` 时读；不进记录流）。"""
        return dict(self._activation_of_query)

    @property
    def current_activation_id(self) -> int | None:
        """此刻正在跑的那次发动（没有在跑 ⇒ ``None``）。"""
        return self._current_activation_id

    def note_skill_activation(
        self,
        *,
        seat: int,
        skill_id: str,
        targets: Sequence[int] = (),
        ink: bool = True,
        variant: str | None = None,
    ) -> None:
        """记一次**真正跑过**的非修饰类技能发动（lei 票 06；表现层专用）。

        只由三处调用，都是"技能真的跑了 / 转化真的成立了"这个事实本身，**不按技能名打表**：

        - 派发环跑完一条**没经过激活应答**的候选（锁定技 / 觉醒技 / 强制段）；
        - 多候选面（"排队面"）上点中的候选，**效果真的开始跑**的那一刻
          （:meth:`note_activation_effect`）——面选中途还能在"是否发动"里取消，故不能按
          点选时刻记；
        - 转化技的候选被接受、进入使用链时（记录面只有普通使用，没有技能归属）。

        ``seq`` 取**此刻最后一条记录**的序号：回放走到它时演出，与 ``skill_events`` 既有的
        "按记录序号释放"语义一致。**它必须取"此刻"**：接入层按 ``seq > after`` 取增量，
        而公告发生在若干次询问之后（"是否发动"、选目标），若沿用"进入这次发动时的记录
        序号"，客户端游标早越过它了——演出与事件流行会一起被吞掉（用户 2026-12-13 报障：
        弘援② / ① 的"发动【弘援】"行时有时无）。

        ``activation_id``（skills-voice 票 01）：在派发环的作用域里 ⇒ 继承那一次发动的号
        （勤政 3 条同号）；不在任何作用域里（转化技那一路）⇒ 按 ``(seq, 技能)`` 现发一个新号，
        同一次使用只发一次。``ink`` = 要不要亮墨字（见 :mod:`sgs.skills.ink_announce`）。

        ``variant``（skills-voice 票 02）= 台词变体目录，``None`` = 不分变体；总由
        "自己算得出变体"的调用方显式给（见 :attr:`SkillActivation.variant`）。
        """
        activation_id = self._current_activation_id
        if activation_id is None:
            activation_id = self.activation_id_for(
                ("direct", self._last_seq, str(skill_id))
            )
        # handler 自己公告了 ⇒ 撤掉"效果开跑时"那条兜底（同一次发动只留一条；handler 的
        # 可能带变体目录 / 目标，信息更全）。一次发动里 handler 公告多次时只撤兜底那一条，
        # 其余照旧（Q10 = 飘多次）。
        synthetic = self._synthetic_activations.pop(int(activation_id), None)
        if synthetic is not None:
            self._skill_activations = [
                item for item in self._skill_activations if item is not synthetic
            ]
        self._skill_activations.append(
            SkillActivation(
                seq=self._last_seq,
                seat=int(seat),
                skill_id=str(skill_id),
                targets=tuple(int(target) for target in targets),
                activation_id=int(activation_id),
                ink=bool(ink),
                variant=None if variant is None else str(variant),
            )
        )

    def set_activation_note(self, *, seat: int, skill_id: str) -> None:
        """登记"这次发动**真开跑时**补记一条"（多候选面上点中的候选）。

        面选中途还能取消（"是否发动"答 ``Pass`` ⇒ 流水线 ``"cancel"``、零副作用），故点选
        那一刻**不能**写公告（用户 2026-12-13 裁定："确认发动、真的成交了才出行"）。派发环
        在跑这条候选前登记；效果真的开始跑时由 ``run_flow`` / ``_run_item`` 调
        :meth:`note_activation_effect` 落账。
        """
        activation_id = self._current_activation_id
        if activation_id is None:
            return
        self._activation_note_info[int(activation_id)] = (int(seat), str(skill_id))

    def note_activation_effect(self, targets: Sequence[int] = ()) -> None:
        """效果**真的开始跑**了：记"这次发动真跑过"，多候选面点中的那条顺带落一条公告。

        由 :func:`~sgs.skills.flow.run_flow`（``effect`` 之前）与
        :func:`~sgs.skills.catalog._run_item`（手写 ``handler`` 之前）调用；不在任何发动
        作用域里（主动技的 SKILL 帧 / 测试替身）⇒ 无事可做。

        ``"cancel"``（"是否发动"答 ``Pass``）在流水的步骤处就返回了，**到不了**这里 ——
        所以"点选即发动"的假信息在这里被挡住（用户 2026-12-13）。

        ``targets``（2026-12-15 手感批）：这次发动**在流水线里点选的座位**（`PickSeats`
        步骤的答案）。多候选面（排队面）上点中的技能，接入层不再从记录流那条
        `ActivateSkill` 派生目标（点选还能取消，见 :attr:`queue_face_queries`）——
        于是它在「技能目标线」上就没有目标可画（用户报障「技能指向目标的引导线没有了」）。
        这里把流水线自己的答案交上去，与记录流那条路**同源同形**（都是
        `SkillActivation.targets`）；纯表现层，不进记录流 / 不消耗随机数（金录像零变化）。
        """
        activation_id = self._current_activation_id
        if activation_id is None:
            return
        activation_id = int(activation_id)
        self._ran_activation_ids.add(activation_id)
        info = self._activation_note_info.get(activation_id)
        if info is None or activation_id in self._noted_activation_ids:
            return
        self._noted_activation_ids.add(activation_id)
        seat, skill_id = info
        entry = SkillActivation(
            seq=self._last_seq,
            seat=int(seat),
            skill_id=str(skill_id),
            targets=tuple(int(target) for target in targets),
            activation_id=activation_id,
        )
        self._skill_activations.append(entry)
        # handler 若在效果里自己公告，就撤掉这条兜底（见 note_skill_activation）。
        self._synthetic_activations[activation_id] = entry

    def note_skill_targets(
        self, *, seat: int, skill_id: str, targets: Sequence[int]
    ) -> None:
        """记下这次技能发动**在流水线里点选的座位**（表现层：技能目标线的落点）。

        由 :func:`~sgs.skills.flow.run_flow` 在所有步骤答完、``effect`` 之前调一次；座位为空
        不落（没有可选线的目标）。``seq`` 取**此刻**最后一条记录的序号：接入层按
        ``(seat, skill_id)`` 把它并回那次发动的 ``skill_events``，与既有的"按记录序号释放"
        语义一致。

        它**不是**一次发动公告（那是 :meth:`note_skill_activation` 的活）：只服务
        ``skill_events[].targets`` 这一格，不进 :attr:`skill_activations`（免得一次发动的
        墨字 / 语音多出一条）。不进记录流、不消耗随机数 ⇒ 既有金录像逐字节不变。
        """
        seats = tuple(int(target) for target in targets)
        if not seats:
            return
        self._skill_target_hints.append(
            SkillTargetHint(
                seq=self._last_seq,
                seat=int(seat),
                skill_id=str(skill_id),
                targets=seats,
            )
        )

    @property
    def skill_target_hints(self) -> tuple[SkillTargetHint, ...]:
        """技能目标线的落点缓冲（只增、只读；表现层专用，见 :class:`SkillTargetHint`）。"""
        return tuple(self._skill_target_hints)

    def activation_ran(self) -> bool:
        """这次发动**效果真的开跑**了吗（没跑过 / 已取消 ⇒ ``False``）。

        只在派发环的作用域里有意义；不在作用域里（测试替身 / 直接调用）按"跑了"算 ——
        与 ``_note_activation`` 的"能力探测"同姿态，不给老垫片添新条件。
        """
        activation_id = self._current_activation_id
        if activation_id is None:
            return True
        return int(activation_id) in self._ran_activation_ids

    def announce_skill(
        self,
        seat: int,
        skill_id: str,
        targets: Sequence[int] = (),
        *,
        variant: str | None = None,
    ) -> None:
        """handler 自己公告一次**可见效果**（bug-batch-2026q4 票 06 / spec §1 R5-③）。

        语义 = "这一次效果真的发生了"，不是"候选被选中了"：由 handler 在**每个可见效果**
        发生的时刻调用，**调几次就公告几次**（Q10 = 飘多次；例：【勤政】X 命中 3 / 5 / 8
        三档 ⇒ 每取到一档牌公告一次）。与 :meth:`note_skill_activation` 同一条缓冲
        （:attr:`skill_activations`）：不进记录流、不进帧私有数据、不消耗随机数 ⇒ 47 条
        金录像逐字节不变。

        强制段**默认静默**（:attr:`~sgs.skills.catalog.Hook.announce` 缺省 ``False``）；
        这条入口是"声明面写不出来、只能由 handler 按效果现数"的那一类公告口——与"声明
        这一次要不要公告"的 ``Hook.announce`` 是两条互补的路，不是替代关系。

        参数按位置给（与牌面 / 帧无关的三元组），方便 handler 直接写成
        ``host.announce_skill(owner, QINZHENG)``。引擎之外的测试替身没有这条入口时，
        调用方用 ``getattr`` 兜底（与 :func:`~sgs.skills.catalog._note_activation` 同姿态）。

        ``variant``（skills-voice 票 02，仅关键字）：台词变体目录（``"成功"`` / ``"失败"``）。
        它的取值由 handler 从**规则事实**算出（唯一载体 = 【整军】的整肃判定结果），引擎只
        透传、不解释——故这条入口仍然是"只写帧外缓冲"的表现层动作。
        """
        self.note_skill_activation(
            seat=seat, skill_id=skill_id, targets=targets, ink=True, variant=variant
        )

    @property
    def card_notices(self) -> tuple[CardShortfallNotice, ...]:
        """**「指定牌不足」私有反馈**的派生面（mo-caozhi 票 01 / FW02）：只增缓冲的只读视图。

        与 :attr:`skill_activations` 同一姿态：不进 ``records``、不消耗随机数 ⇒ 47 条金录像
        逐字节不变。它是**私有**事实，接入层必须按查看者座位过滤（``projection.notices_after``
        的 ``viewer``），不允许原样广播。缺省为空元组的读取方（只喂静态 jsonl 录像的回放）
        因此只少这一路提示。
        """
        return tuple(self._card_notices)

    def note_card_shortfall(
        self,
        *,
        seat: int,
        wanted: int,
        taken: int,
        zones: Sequence[str] = (),
    ) -> None:
        """记一条「区域中指定牌不足，获取失败」（F1；表现层专用、**私有**）。

        唯一调用点 = :meth:`request_named_cards` 的**请求级**收口：``taken < wanted`` 才记，
        故"一次请求最多一条"（两区都空也只一条，不是每区一条——§2.2.1 步骤 2 的判据）。
        ``notice_id`` 单调发号，客户端按它去重（轮询重复下发同一号不会闪两次）。
        """
        self._notice_seq += 1
        self._card_notices.append(
            CardShortfallNotice(
                seq=self._last_seq,
                notice_id=self._notice_seq,
                seat=int(seat),
                wanted=int(wanted),
                taken=int(taken),
                zones=tuple(str(zone) for zone in zones),
            )
        )

    @property
    def damage_events(self) -> tuple[DamageEvent, ...]:
        """**伤害事实**的派生面（damage-fx 票 01）：只增缓冲的只读视图。

        与 :attr:`skill_activations` 同一姿态：不进 ``records``、不消耗随机数 ⇒ 47 条金录像
        逐字节不变。缺省为空元组的读取方（只喂静态 jsonl 录像的回放）因此不抛错、只少这一路。
        """
        return tuple(self._damage_events)

    def note_damage(
        self,
        *,
        source: int | None,
        target: int,
        amount: int,
        nature: DamageNature | None,
    ) -> None:
        """记一次**伤害事件**（damage-fx 票 01；表现层专用）。

        唯一调用点 = ``steps.damage_finalize_amount``（伤害数值定稿那一步），故：

        - 数值是**定稿后**的全额（护甲吸收的部分不减，与 ``frame.data["amount"]`` 同源）；
        - 一次伤害事件只记一条（``damage_finalize_amount`` 每帧只跑一次；被防止 / 数值 ≤ 0
          的伤害不是伤害事件，压根不进缓冲）；
        - ``seq`` 取**此刻最后一条记录**的序号，与 ``skill_events`` 同一"按记录序号释放"
          口径，也保证它一定落在本批记录里（``seq > after`` 恒成立），轮询不重复下发。

        只 ``append``：不写状态、不发记录、不取随机数。``nature`` 原样透传帧上的属性
        （``None`` = 牌面没声明，等同无属性），记录面**不筛**属性。
        """
        self._damage_events.append(
            DamageEvent(
                seq=self._last_seq,
                source=None if source is None else int(source),
                target=int(target),
                amount=int(amount),
                nature=None if nature is None else DamageNature(nature),
            )
        )

    @property
    def damage_prevented_events(self) -> tuple[DamagePreventedEvent, ...]:
        """**免疫伤害事实**的派生面（immune-fx 票 01）：只增缓冲的只读视图。

        与 :attr:`damage_events` 同一姿态：不进 ``records``、不消耗随机数 ⇒ 既有金录像逐字节
        不变。缺省为空元组的读取方（只喂静态 jsonl 录像的回放）因此不抛错、只少这一路。
        """
        return tuple(self._damage_prevented_events)

    def note_damage_prevented(self, *, source: int | None, target: int) -> None:
        """记一次**免疫伤害事件**（immune-fx 票 01；表现层专用）。

        唯一调用点 = ``steps.damage_finalize_amount``（数值定稿那一步）末尾，判据为
        :func:`~sgs.engine.steps.damage_is_prevented`，故：

        - 一次伤害事件只记一条（那一步每帧只跑一次，且不会挂起 ⇒ 不会重入双记）；
        - **不区分成因**：帧标签 ``Tag.PREVENTED`` 与"数值被磨到 0"都是它（用户裁定 Q2）；
        - ``seq`` 取**此刻最后一条记录**的序号，与 ``note_damage`` 同一"按记录序号释放"口径，
          也保证它一定落在本批记录里（``seq > after`` 恒成立），轮询不重复下发。

        只 ``append``：不写状态、不发记录、不取随机数。
        """
        self._damage_prevented_events.append(
            DamagePreventedEvent(
                seq=self._last_seq,
                source=None if source is None else int(source),
                target=int(target),
            )
        )

    @property
    def life_loss_events(self) -> tuple[LifeLossEvent, ...]:
        """**失去体力事实**的派生面（vital-fx 票 01）：只增缓冲的只读视图。

        与 :attr:`damage_events` 同一姿态：不进 ``records``、不消耗随机数 ⇒ 47 条金录像
        逐字节不变。缺省为空元组的读取方（只喂静态 jsonl 录像的回放）因此不抛错、只少这一路。
        """
        return tuple(self._life_loss_events)

    def note_life_loss(self, seat: int, amount: int) -> None:
        """记一次**失去体力事件**（vital-fx 票 01；表现层专用）。

        唯一调用点 = ``steps.life_decrease_on`` 里"扣减体力时"那一步的**末尾**，且只在
        "这一帧不是伤害"（帧私有 ``LIFE_DECREASE_DAMAGE_KEY`` 缺省）且真的掉了体力
        （``hp_loss > 0``）时调用，故：

        - 一次失去体力事件只记一条（那一步每帧只跑一次）；
        - ``amount`` 是这次**真的**掉了多少体力——调用点算 ``before - after``，**不是**帧上的
          ``amount``（护甲分账 / 将来夹体力上限都不会让它漂）；
        - ``seq`` 取**此刻最后一条记录**的序号，与 ``damage_events`` 同一"按记录序号释放"
          口径，也保证它一定落在本批记录里（``seq > after`` 恒成立），轮询不重复下发。

        只 ``append``：不写状态、不发记录、不取随机数。
        """
        self._life_loss_events.append(
            LifeLossEvent(seq=self._last_seq, seat=int(seat), amount=int(amount))
        )

    @property
    def stage_causes(self) -> tuple[StageCause, ...]:
        """**牌移动起因**的派生面（stage-caption 票 01）：只增缓冲的只读视图。

        与 :attr:`card_events` 同一姿态：不进 ``records``、不消耗随机数 ⇒ 47 条金录像逐字节
        不变；只喂静态 jsonl 录像的读取方拿不到它 ⇒ 题名降级成"主体 + 动作"。
        """
        return tuple(self._stage_causes)

    def stage_cause_of(self, card_id: int) -> StageCause | None:
        """这张牌**最后一次进处理区**时的起因（stage-caption 票 01 的快照读口）。

        :attr:`stage_causes` 是增量通道（前端按 ``seq`` 释放）；刷新 / 断线重连后由
        ``snapshot.processing`` 补出来的牌**没有产生它的那条记录**，只能按牌号回头问一次。
        键 = 实体牌 id；转化牌来源牌与被搬的牌 id 都登记，故快照里画产物也查得到。
        """
        return self._stage_cause_by_card.get(int(card_id))

    def note_stage_cause(self, record: Any, cause: Cause | None) -> None:
        """给一条 ``card_move`` / ``show`` 盖上**起因戳**（stage-caption 票 01）。

        形状 = 谁（``cause.owner`` 由投影从记录读）、哪条技能（``cause.skill_id``）、
        哪张牌正在结算（:meth:`_resolving_card`）、打给谁（最内层帧的 ``targets``）。
        三者一起才够拼出「曹操乐不思蜀判定」「祢衡狂才亮出」这类题名——**记录流里都没有**。

        ``skill_id`` 为空 = 起因是**牌**（五谷丰登亮出 / 乐不思蜀判定）或引擎级事实
        （玩家自己的使用 / 打出），由投影按"当前结算的牌"补齐。

        只 ``append``：不写状态、不发记录、不取随机数。
        """
        reason = getattr(record, "reason", None)
        # 判定牌那一档的"起因牌"只认**延时锦囊**：``stage_cause_card`` 由判定阶段的
        # RESOLVE 帧自己声明（【乐不思蜀】/【兵粮寸断】/【闪电】）。不这么做的话，
        # 【八卦阵】那种"被一张【杀】触发的判定"会把【杀】误当成起因（「曹操杀判定」）。
        card = self._stage_cause_card(record, reason)
        entry = StageCause(
            seq=int(getattr(record, "seq", 0) or 0),
            skill_id=self._judge_frame_skill(record, cause),
            card=card,
            targets=self._resolving_targets(),
            reason=None if reason is None else str(getattr(reason, "value", reason)),
            from_zone=_zone_name(getattr(record, "from_zone", None)),
            from_seat=_zone_seat(getattr(record, "from_zone", None)),
            to_zone=_zone_name(getattr(record, "to_zone", None)),
            owner=self._stage_cause_owner(record),
            frame_kind=self._carrying_frame_kind(getattr(record, "frame_id", 0)),
        )
        self._stage_causes.append(entry)
        to_zone = getattr(record, "to_zone", None)
        if getattr(to_zone, "zone", None) is not Zone.PROCESSING:
            return
        for moved in getattr(record, "cards", ()):  # card_move：一批牌共用一个起因
            self._stage_cause_by_card[int(getattr(moved, "card_id", 0))] = entry

    def _resolving_card(self, *, kind: str = "any") -> CardRef | None:
        """当前**正在结算的那张牌**（"起因是牌而不是技能"那一档的答案）。

        ``kind="any"``：最内层带 ``card`` 的帧——USE / RESOLVE / PLAY 的私有载荷里都有
        一份，覆盖【五谷丰登】亮出 / 【火攻】展示 / 【蛊惑】扣置这些"一张牌在结算"的场景。

        ``kind="judge"``：**只认** ``stage_cause_card``（判定阶段的 RESOLVE 帧在压栈时
        自己声明的那张延时锦囊）。判定帧的 ``card`` 是**从父帧继承**的（:meth:`open_skill_judgment`
        照抄父帧的 ``card``），父帧可能是触发这次判定的那张【杀】（【八卦阵】/【铁骑】）
        ——照抄口径会写出「曹操杀判定」这种错报。
        """
        for frame in reversed(self.stack.frames):
            if kind == "judge":
                marker = frame.data.get("stage_cause_card")
                if isinstance(marker, CardRef):
                    return marker
                continue
            card = frame.data.get("card")
            if isinstance(card, CardRef):
                return card
        return None

    def _stage_cause_owner(self, record: Any) -> int | None:
        """这次移动的**主体**：``card_move.owner``（使用 / 判定 / 弃置的归属）；
        ``show``（旧 ``card_reveal``）没有 ``owner``，主体 = 展示的那名角色（``seat``）。"""
        owner = getattr(record, "owner", None)
        if owner is None:
            owner = getattr(record, "seat", None)
        return None if owner is None else int(owner)

    def _stage_cause_card(self, record: Any, reason: Any) -> CardRef | None:
        """这次移动的**起因牌**（题名里"用什么"那一段）。

        三种形态，按判据的可靠性排序：

        - **延时锦囊进处理区**（``LOSE`` 从判定区到处理区，:meth:`_phase_judge` 那条腿）：牌
          **自己**就是起因——它是来判定自己的。转化延时锦囊（【谦逊】把一张手牌当【乐不思蜀】）
          要用 ``state.virtual_judge`` 的产物，否则题名会写成源实体牌的牌名；
        - **判定牌**（``reason=JUDGE``）：只认 ``stage_cause_card``——判定帧的 ``card`` 是从父帧
          继承的，父帧可能是触发这次判定的那张牌（【八卦阵】/【铁骑】）；
        - 其余（亮出 / 展示 / 扣置）：最内层带 ``card`` 的帧（【五谷丰登】/【火攻】/【蛊惑】）。
        """
        if (
            reason is MoveReason.LOSE
            and _zone_name(getattr(record, "from_zone", None)) == "judge"
            and _zone_name(getattr(record, "to_zone", None)) == "processing"
        ):
            cards = getattr(record, "cards", ())
            if cards:
                return self.state.virtual_judge.get(
                    int(cards[0].card_id), cards[0]
                )
            return None
        if reason is MoveReason.JUDGE:
            return self._resolving_card(kind="judge")
        return self._resolving_card()

    def _judge_frame_skill(self, record: Any, cause: Cause | None) -> str | None:
        """判定「是谁开的」：判定帧自己声明的 ``skill_id`` 优先，其次才归因作用域。

        判定帧带 ``skill_id`` = :meth:`open_skill_judgment` 的入参，也就是"这条判定是谁
        开的"（【八卦阵】/【八阵】/【刚烈】/【雷击】…）。归因作用域在**被别的技能驱动**时
        会指到外层那条技能上（用户 2026-11-26 实机：八卦阵的判定写成「曹操莺舞判定」——
        莺舞只是那张【杀】的来处）。故判定这一档必须先读帧。
        """
        if getattr(record, "reason", None) is not MoveReason.JUDGE:
            return None if cause is None else cause.skill_id
        for frame in reversed(self.stack.frames):
            skill_id = frame.data.get("skill_id")
            if isinstance(skill_id, str) and skill_id:
                return skill_id
        return None if cause is None else cause.skill_id

    def _carrying_frame_kind(self, frame_id: Any) -> str | None:
        """��条移动**记在哪个帧上**（``frame_id`` 命中栈上那一帧的 kind；找不到取栈顶）。

        ``emit_frame_delta`` 允许把 delta 挂到指定的帧（``frame_id=frame.frame_id``），故先
        按 id 找；找不到（帧已出栈 / 引擎级事件）退栈顶——使用 / 打出两条链都在自己的帧里搬牌。
        """
        frames = self.stack.frames
        if not frames:
            return None
        for frame in reversed(frames):
            if int(getattr(frame, "frame_id", -1)) == int(frame_id or 0):
                return frame.kind.value
        return frames[-1].kind.value

    def _resolving_targets(self) -> tuple[int, ...]:
        """最内层帧声明的目标（题名「使用·单目标」那一档要它；没有就是空元组）。"""
        for frame in reversed(self.stack.frames):
            targets = frame.data.get("targets")
            if targets is not None:
                return tuple(int(one) for one in targets)
        return ()

    @property
    def card_events(self) -> tuple[CardUseEvent, ...]:
        """**卡牌使用 / 打出事实**的派生面（chain-death-voices 票 03）：只增缓冲的只读视图。

        与 :attr:`damage_events` 同一姿态：不进 ``records``、不消耗随机数 ⇒ 47 条金录像
        逐字节不变。缺省为空元组的读取方（只喂静态 jsonl 录像的回放）因此不抛错、只少这一路。
        """
        return tuple(self._card_events)

    def _card_event_delta(
        self, card: CardRef, *, seat: int, mode: Literal["USE", "PLAY"]
    ) -> CardEventDelta:
        """把"这次使用 / 打出是什么"定格成一条 ``card_event``（shan-shenzhaoyun 票 01）。

        三个判据都只住这里：

        - ``mode`` 由**入口**给（``start_use`` = ``USE`` / ``play_card`` = ``PLAY``），
          **不**从 ``CardRef`` 或候选构造子推：同一张产物在【万箭齐发】的转化闪里是打出、
          在杀 / 借刀 / 无懈里是使用（spec D10），按牌面推会推错；
        - ``sources`` 在**搬牌之前**逐张 ``locate()`` 定格：来源牌随后由使用结算搬进处理区、
          再进弃牌堆，晚一步读到的只是"已经搬走了"（甚至"不在任何区域"）。纯虚拟牌没有
          来源 ⇒ ``()``；真牌 ⇒ 自身一张、``from_zone`` = 出手前所在区。
        - ``skill_id`` = :func:`~sgs.skills.conversion_skill_ids` 的**单元素**结果（真牌 /
          纯虚拟 = ``None``）。多来源（2 张）的逐张归属依赖 shan-shenzhaoyun 票 05，本票
          沿用同一条规则、不另立分支。

        只构造、不落盘：两个调用点都在 ``note_card_use`` **之后** ``emit_delta``，于是这条
        记录与本次 ``USE`` / ``PLAY`` 的帧 push 记录**相邻**（``seq = push.seq + 1``）——
        锚点若被 ``note_card_use`` 之前发出去，帧那一格就不再是它的紧邻居。
        """
        source_ids = tuple(int(source) for source in card.virtual_sources)
        skill_id: str | None = None
        sources: tuple[SourceRef, ...]
        if source_ids:
            skill_ids = conversion_skill_ids(self.state, seat, card)
            skill_id = skill_ids[0] if len(skill_ids) == 1 else None
            sources = tuple(
                SourceRef(
                    card=self.state.card(source_id),
                    from_zone=locate(self.state, source_id),
                    skill_id=skill_id,
                )
                for source_id in source_ids
            )
        elif card.is_virtual:
            sources = ()
        else:
            sources = (
                SourceRef(
                    card=card,
                    from_zone=locate(self.state, card.card_id),
                    skill_id=None,
                ),
            )
        return CardEventDelta(
            seat=int(seat),
            mode=mode,
            product=card,
            sources=sources,
            skill_id=skill_id,
        )

    def note_card_use(
        self,
        *,
        seat: int,
        card: CardRef,
        frame: Frame | None = None,
        voice: bool = True,
    ) -> None:
        """记一次**卡牌使用 / 打出**（chain-death-voices 票 03；表现层专用）。

        只由两处调用，都在**牌真正被用掉、且自己的帧已经压栈之后**：

        - :meth:`start_use`（使用链：真牌、转化产物、纯虚拟产物；``steps.py`` 的【闪】
          响应也走它）；
        - :meth:`play_card`（``PLAY`` 帧：响应 / 打出窗口）。

        两个入口互斥（一次动作只走其中一条），故一次使用 / 打出恰好记一条。

        ``seq`` 取 ``push_frame`` 之后**最后一条记录**的序号（锚在 ``USE`` / ``PLAY`` 的
        push 记录上），与 ``damage_events`` 同一"按记录序号释放"口径。

        ``card_type`` / ``card_name`` 取**产物** ``CardRef``（转化 / 纯虚拟都是"当成什么牌"），
        ``gender`` 取使用者自己的武将性别（``None`` = 无武将模式，前端回落 ``male``）。

        ``card``（票 09 / R9）**只对纯虚拟牌**填牌面：转化牌有来源实体牌，``card_move`` /
        产物映射已经覆盖；纯虚拟牌在记录流里一格都没有（见 :class:`CardUseEvent` 的字段
        说明）。判据 = ``card.is_virtual and not card.virtual_sources``——**不是**"凡虚拟牌
        都填"：【蛊惑】未验明牌的来源实体牌会顺着牌面带出去。

        ``frame``（票 09 的朱雀羽扇一格）：把这条事件在缓冲里的下标记进**帧私有**数据
        （不进记录流），供 :meth:`refresh_card_use_card` 在"这次使用的牌被替换"之后改牌面。
        帧可以不传（非引擎调用方的测试替身 / 旧调用点）——那只是放弃了后续替换的翻转。

        只 ``append``：不写状态、不发记录、不取随机数。
        """
        gender = self.state.player(seat).gender
        pure_virtual = card.is_virtual and not card.virtual_sources
        self._card_events.append(
            CardUseEvent(
                seq=self._last_seq,
                seat=int(seat),
                card_type=str(card.type),
                card_name=str(card.name),
                gender=None if gender is None else Gender(gender),
                virtual=bool(card.is_virtual),
                card=card if pure_virtual else None,
                voice=bool(voice),
            )
        )
        if frame is not None:
            # 帧私有（不进记录流）：这次使用的牌若在结算里被替换（【朱雀羽扇】），
            # `refresh_card_use_card` 按这个下标把牌面翻成最终产物。
            frame.data[CARD_USE_EVENT_KEY] = len(self._card_events) - 1

    def refresh_card_use_card(self, frame: Frame, card: CardRef) -> None:
        """这次使用的牌被**替换**之后，把那条卡牌事实的牌面翻成最终产物（票 09）。

        首个（也是今天唯一）调用点 = 【朱雀羽扇】的 ``_fan_effect``：它把帧里的普通【杀】
        换成火【杀】。替换发生在 ``note_card_use`` **之后**——不翻的话，纯虚拟的【杀】在
        舞台 / 飞行上画的是替换前的牌型、卡牌语音也按旧牌型选（用户口径：票 09 取**最终**
        牌型）。

        只改**已经带牌面**的那条（纯虚拟牌）。实体牌 / 转化牌那条本来就是 ``card=None``
        （它们有自己的 ``card_move`` / 产物映射），改它是第二套画法。

        只改缓冲里的一个字段：不写状态、不发记录、不取随机数。
        """
        index = frame.data.get(CARD_USE_EVENT_KEY)
        if not isinstance(index, int) or not 0 <= index < len(self._card_events):
            return
        event = self._card_events[index]
        if event.card is None:
            return
        if not (card.is_virtual and not card.virtual_sources):
            return
        self._card_events[index] = replace(
            event,
            card_type=str(card.type),
            card_name=str(card.name),
            card=card,
        )

    # -- 公开面（ai-view 票 04）---------------------------------------------

    @property
    def public_surface(self) -> PublicSurface:
        """本局**有界公开面缓冲**的只读入口（ai-view 票 04；数据住 ``GameState``）。

        它不是记录流：只 append、不进记录、不消耗随机数，故 47 条冻结金录像逐字节不变；
        回放重跑引擎时按同一串动作重建（"解释可从引擎重放重建"因此是结构事实）。
        票 04 只做缓冲——把它交给 ``PlayerView`` 是票 06。
        """
        return self.state.public_surface

    @property
    def processing_concealed(self) -> frozenset[int]:
        """处理区里**牌面不公开**的牌 id（ai-view 票 12；只读视图口）。

        数据住 :attr:`_processing_concealed`，由移动入口按形状 + 持久公开事实维护。
        ``project(state, seat, concealed_processing=engine.processing_concealed)`` 把它
        变成 ``PlayerView.processing_concealed``；网页展示据此不在效果区画牌面。
        只读、不写状态、不进记录流。
        """
        return frozenset(self._processing_concealed)

    def _active_cause(self) -> Cause | None:
        """当前生效的**起因**：最内层钩子 / 接缝 > 最内层帧 > ``None``（引擎级）。

        :attr:`_cause_mute` 为正时恒 ``None``——收尾段明确不属于任何技能。
        """
        if self._cause_mute > 0:
            return None
        if self._hook_causes:
            return self._hook_causes[-1]
        if self._frame_causes:
            return self._frame_causes[-1]
        return None

    def _skill_in_flight(self) -> bool:
        """此刻是否在**技能结算内**——按结算栈 / 钩子体计数判，**不**读起因栈（ai-view 票 04）。

        两条判据：栈上有**经 :meth:`start_skill` 压出的** ``SKILL`` 帧（载荷带 ``skill_id``；
        裸 ``SKILL`` 帧只是钩子派发用的**承载帧**，不算技能结算），或 :attr:`_hook_bodies`
        为正（钩子 / 接缝回调正在跑）。它只服务 fail-closed 守卫：用与起因栈**独立**的真源
        判"该有起因"，才抓得到"作用域没压上"这一类 bug（拿起因栈自己判自己，永远绿）。

        **不**读 ``RUNNING_SKILL_KEY``：那个键在钩子 ``"stay"`` 挂起后仍留在承载帧上
        （效果还没跑完），而挂起期间引擎会继续走**同一帧**的引擎级步骤（死亡结算 / 奖惩
        摸牌）——那些事实不是那条技能的效果，不能因此判红。
        """
        if self._hook_bodies > 0:
            return True
        for frame in self.stack.frames:
            if frame.kind is FrameKind.SKILL and "skill_id" in frame.data:
                return True
        return False

    def _require_cause(self, what: str) -> None:
        """技能结算内的公开事实**不许**缺起因（ai-view 票 04 的 fail-closed）。

        ``cause is None`` 只允许出现在引擎级事件上（摸牌 / 回合切换 / 玩家自己发起的使用与
        应答一类，封闭清单见 :data:`~sgs.state.ENGINE_LEVEL_FACT_CLASSES`）。技能结算内
        走到这里 ⇒ 归因层自己坏了，直接 raise 而不是静默记一条无主事实。
        """
        if self._cause_mute > 0:
            return
        if self._skill_in_flight():
            raise RuntimeError(
                f"技能结算内的公开事实缺起因（{what}）：结算栈上有 SKILL 帧 / 正在跑的钩子，"
                "但起因作用域是空的——这是归因层的 bug（ai-view 票 04 的 fail-closed）"
            )

    def _skill_cause(self, *, owner: int, skill_id: str) -> Cause:
        """一条主动技的起因：所有人取 SKILL 帧的 ``source``，效果编号 = 流水线名 + 0。

        触发点对**有流水线**的技能取 ``SkillFlow.name``；只有手写发动回调的技能取
        :data:`~sgs.skills.ACTIVATE_TRIGGER`（SKILL 帧的唯一步骤）。两档都由声明派生，
        不手写效果名表。

        实例来源查不到（只可能是测试注入的合成定义）时回落 ``declared:<技能>``：不伪造
        某个 ``SkillSourceKind``，也不静默丢掉“来源”这一格。
        """
        flow = flow_for(skill_id, state=self.state, owner=owner)
        source = f"declared:{skill_id}"
        for instance in resolve_instances(self.state, include_suppressed=True):
            if instance.owner == owner and instance.skill_id == skill_id:
                source = source_key(instance.source)
                break
        return Cause(
            owner=owner,
            skill_id=skill_id,
            source=source,
            trigger=ACTIVATE_TRIGGER if flow is None else flow.name,
            order=0,
        )

    def _frame_cause(self, frame: Frame) -> Cause | None:
        """新压的帧归谁：**经 ``start_skill`` 压出的** ``SKILL`` 帧自带起因，其余帧继承当前起因。

        ``SKILL`` 帧并不都来自 :meth:`start_skill`：测试 / 钩子派发会压"承载帧"（载荷只有
        ``skill_owner``）。那种帧没有技能结算可言，按普通帧处理——继承，而不是拿缺失的
        ``skill_id`` 去造一个假起因（``KeyError`` 会让合法对局炸掉）。
        """
        if frame.kind is FrameKind.SKILL and "skill_id" in frame.data:
            return self._skill_cause(
                owner=int(frame.data["source"]), skill_id=str(frame.data["skill_id"])
            )
        return self._active_cause()

    def leave_frame_cause(self) -> None:
        """出帧收尾：弹出与它对齐的起因层（唯一调用点是 :meth:`_after_pop` / :meth:`finish`）。"""
        if not self._frame_causes:
            raise RuntimeError("起因作用域不配对：没有可弹出的帧层")
        self._frame_causes.pop()

    def enter_hook_cause(self, cause: Cause) -> None:
        """钩子 / 接缝执行前压一层起因（唯一调用点 = ``sgs.skills.catalog._run_item``）。

        被动技跑在**别人的帧**里：帧不换、起因换。效果编号由声明侧派生
        （:func:`sgs.skills.cause_for_hook`），引擎只负责"记下这一层、并在**独立的**
        钩子体计数上加一"——后者是 fail-closed 守卫的第二份真源，起因栈坏了它也照样回答
        "此刻在不在钩子体里"。
        """
        self._hook_causes.append(cause)
        self._hook_bodies += 1

    def leave_hook_cause(self) -> None:
        """钩子 / 接缝返回时弹一层（含 ``"stay"``：挂起后重入会按同一份声明重新压同一层）。"""
        if not self._hook_causes:
            raise RuntimeError("起因作用域不配对：没有可弹出的钩子层")
        self._hook_causes.pop()
        self._hook_bodies -= 1

    def _frame_actor(self) -> int | None:
        """所在帧的 ``source``（座位号）——引擎级事实的**发起座位**（没有帧 ⇒ ``None``）。

        只读帧私有载荷里本来就有的座位事实（使用者 / 伤害来源 / 被判定者…）：一条来自
        使用链的 ``hp_change`` 因此记得"谁打的"，AoE 的每个目标各自可归因到这一发。
        """
        if not self.stack:
            return None
        source = self.stack.top.data.get("source")
        return source if isinstance(source, int) else None

    def _note_public_delta(self, record: Any, cause: Cause | None) -> None:
        """给一条**变化事实**盖戳并落进公开面缓冲（ai-view 票 04 的第一个写入点）。"""
        self.public_surface.record(
            PublicFact(
                seq=record.seq,
                kind=FactKind.DELTA,
                actor=cause.owner if cause is not None else self._frame_actor(),
                targets=delta_subject_seats(record),
                payload=record,
                cause=cause,
            )
        )

    def _note_public_answer(self, action: Action) -> None:
        """给一条**步骤答案**盖戳并落进公开面缓冲（ai-view 票 04 的第二个写入点）。

        记录的是**接受的那条真实动作**，不是 ``legal_actions`` 里的候选：转化 / 预发动 /
        借刀附带指定这些复合动作由参与者自建，按候选统计会整类漏掉。多目标动作的
        ``targets`` 一并带着 ⇒ "这一发打到了谁"是事实（票 04 追加要求 2）。

        起因在**提问那一刻**定格（:attr:`_pending_answer_cause`）：钩子体在挂起时已经退出
        作用域，若在这里现读栈，被动技的步骤答案会丢掉起因。

        ``step``（ai-view 票 06）= 这一问自己的 ``skill_id``（步骤步 / 手写问的
        ``<技能 id>:<步骤键>`` 形状）：票 05 的可见性表按它裁视图，故必须与**询问**同源
        记下来——投影期没有第二个地方能回答"这条答案是哪一步的"。解析结果
        （``answer_hidden``）一并落盘：表住技能侧，投影（``sgs.state``）不许反向下探。
        """
        query = self.pending
        assert query is not None  # 调用点 = `_answer_to`，此刻询问还在
        cause = self._pending_answer_cause
        if cause is None:
            self._require_cause("步骤答案")
        step = _answer_step(query)
        self.public_surface.record(
            PublicFact(
                seq=self._last_seq,
                kind=FactKind.ANSWER,
                actor=int(query.actor),
                targets=_answer_targets(action),
                window=str(query.kind),
                payload=action,
                cause=cause,
                step=step,
                answer_hidden=_answer_hidden(cause, step),
            )
        )
        self._pending_answer_cause = None

    def journal(self) -> str:
        """canonical JSONL（唯一序列化器的入口）；关记录时是空串。"""
        return dump_journal(self._records)

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _emit(self, record: JournalRecord) -> None:
        """**局内**记录追加的唯一入口：先推进序号，再按开关决定是否保留（票 11 §1.1）。

        header 与开局记录在 :meth:`__init__` 里一次性装入，不走这里。顺序很要紧：
        ``_last_seq`` 是引擎唯一会回读的记录派生量（``check_game_end`` 的序号对账），
        关记录时也必须与开记录时一致；而 :attr:`_records` 只是保留面。
        """
        seq = getattr(record, "seq", None)
        if seq is not None:
            self._last_seq = seq
        if self._journal:
            self._records.append(record)

    def emit_timing(
        self,
        timing: Timing,
        *,
        actor: int | None = None,
        source: int | None = None,
        targets: tuple[int, ...] = (),
        cards: tuple[CardRef, ...] = (),
        frame_id: int = 0,
        depth: int = 0,
        event: Any = None,
    ) -> Control:
        """dispatch 一个时机；空实现也照记。

        **帧外 ≠ 不派发**（票 03 订正）：帧外时机（``TURN_START`` / ``PHASE_*`` /
        ``TURN_END`` / ``GAME_START`` …）由 :meth:`_dispatch_phase_body` 在**记录之后**
        自建一条不压栈的钩子帧去派发；本方法自己的派发分支只服务 ``MOVE_AFTER``
        （``frame_id == 0 and event is not None``，即**无承载帧的移动**，如弃牌阶段）。
        故"这里有没有派发分支"不等于"这个时机会不会问技能"：记录由本方法负责，派发由
        调用方决定。本方法返回 ``None`` 让"返回控制值"的接缝在形状上统一
        （票 19 §8 / 票 30）；``"stay"`` 由帧外派发的调用方（``_dispatch_phase_body``）
        从钩子那里收。

        ``event`` 是**帧外时机**的私有载荷（票 07 的 ``MOVE_AFTER`` 用在无承载帧的移动上，
        如弃牌阶段）：写进一个**不压栈的临时帧**，使钩子回调拿到与帧内派发同形的上下文；
        ``frame_id`` / ``depth`` 仍由调用方给定，故记录流里的坐标与同一次移动的
        ``card_move`` 一致（临时帧不进记录流，不会被看见）。
        """
        dispatch_frame = frame_id == 0 and event is not None
        self._emit(
            TimingRecord(
                seq=self._next_seq(),
                timing=timing,
                frame_id=frame_id,
                depth=depth,
                actor=actor,
                source=source,
                targets=targets,
                cards=cards,
            )
        )
        if not dispatch_frame:
            return None
        # 本方法的记录在上面**无条件**落过了（``dispatch_frame`` 只服务"帧外移动"），故这里
        # 只判"要不要派发"；纯表现提供者（``Hook.announce_only``）同样要跑。
        if not move_after_dispatchable(self.state, event=event):
            return None
        frame = Frame(
            kind=FrameKind.RESOLVE,
            data={"source": actor, "targets": targets, "card": None},
            frame_id=frame_id,
        )
        frame.data[MOVE_EVENT_KEY] = event
        dispatch_move_after(self, frame)
        return None

    def emit_delta(self, delta: Any, *, frame_id: int = 0, depth: int = 0) -> None:
        """落一条变化事实，并给**公开面缓冲**盖一条同源事实（ai-view 票 04）。

        盖戳用当前的**起因作用域**；技能结算内拿不到起因 = 归因层 bug，直接 raise
        （fail-closed，见 :meth:`_require_cause`）——不是"记一条无主事实"。

        **纯表现 delta 不盖公开面那条**（:data:`PUBLIC_SURFACE_SKIPPED_DELTAS`，票 09）：
        记录照发，只是不占 AI 看得见的那个 32 条窗口——它是零和的，``card_event`` 这类
        "搬牌 + 产物"的重复表述挤掉的正是行为事实。
        """
        cause = self._active_cause()
        if cause is None:
            self._require_cause("变化事实")
        record = wrap_delta(delta, seq=self._next_seq(), frame_id=frame_id, depth=depth)
        self._emit(record)
        if getattr(delta, "delta_type", None) not in PUBLIC_SURFACE_SKIPPED_DELTAS:
            self._note_public_delta(record, cause)
        # stage-caption 票 01：牌移动 / 展示另外盖一条**题名起因**戳——记录流里没有技能身份，
        # 也没有"正在结算的那张牌"（帧私有）。只进引擎侧缓冲，不进记录。票 02 起展示的
        # delta 是 ``show``（旧 ``card_reveal`` 仍认，旧录像的读取路径不因此丢题名）。
        if getattr(delta, "delta_type", None) in ("card_move", "card_reveal", "show"):
            self.note_stage_cause(record, cause)

    def _emit_frame(self, op: str, frame: Frame) -> None:
        self._emit(
            FrameRecord(
                seq=self._next_seq(),
                op=op,
                frame_id=frame.frame_id,
                frame_kind=frame.kind,
                depth=self.stack.depth,
                return_to=frame.return_to,
            )
        )

    # -- 结算栈 -------------------------------------------------------------

    def push_frame(
        self,
        kind: FrameKind,
        data: dict[str, Any],
        *,
        timing: Timing,
        allow_after_outcome: bool = False,
    ) -> Frame:
        """压入一个子帧；``return_to`` 命名式记录"从哪回来"（父帧 kind + 时机 id）。

        胜负检测点之后**拒绝插入任何新结算**（票 13 §3 / 票 04 §5 的压栈守卫），
        **只放行 DEATH 帧**（票 14 §3）：同批的第二次死亡必须能进入，才谈得上"批次末宣布"。
        M1 无技能，实战天然不发生，守卫仍在，使"检测点之后不再开新结算"是结构事实。

        ``allow_after_outcome``（doudizhu 票 05 / spec §1.4 / Q8）是**唯一一条窄例外**：
        同批里地主也阵亡时检测点已置终局，但农民阵亡奖励仍要**兑现完**——「回复 1 点体力」
        压的 ``RECOVER`` 子帧是死亡结算内的规则动作，不是"新开一场结算"。故它只放行
        **RECOVER 帧**，且必须由调用方显式声明；其余帧、其余调用方照旧被拒（既有负例
        ``tests/test_death.py::test_push_frame_is_refused_once_the_verdict_is_decided``
        仍成立）。终局宣布仍在批次收口（:meth:`_close_death_batch`），记录流里这条
        ``RECOVER`` 因此排在 ``DEATH_AFTER`` 之前、``game_end`` 之前。

        压栈同时压一层**起因**（ai-view 票 04）：``SKILL`` 帧自带新起因，其余帧继承当前
        起因。子帧因此与"压它的那条技能效果"同归一人——包括钩子压出、钩子作用域退出之后
        才真正结算的那一类。

        **伤害来源已阵亡 ⇒ ``source=None``**（dead-actor-in-flight 票 01；业炎的既有口径
        推广）：只在**压帧这一刻**改写载荷，已压出的帧不追溯（Q4）。判据是"来源座位此刻
        ``alive=False``"——死者用死亡前压出的技能帧继续造成伤害时，这笔伤害从此无来源
        （无死亡奖惩、无归因）；`DAMAGE` 帧的其余字段（渠道 / 属性 / 数值）一字不动。
        """
        if self.pending_outcome is not None and kind is not FrameKind.DEATH:
            if not (allow_after_outcome and kind is FrameKind.RECOVER):
                raise RuntimeError("胜负已判定：拒绝插入新结算（票 13 §3 / 票 04 §5）")
        if kind is FrameKind.DAMAGE:
            source = data.get("source")
            if source is not None and not self.state.player(int(source)).alive:
                data = {**data, "source": None}
        parent = self.stack.top if self.stack else None
        return_to = (parent.kind.value, timing.value) if parent is not None else None
        self._frame_seq += 1
        frame = Frame(
            kind=kind,
            data=data,
            return_to=return_to,
            frame_id=self._frame_seq,
            # **事件来历**（sp2-zhugeke 票 02）：压出本帧的那一帧。「因此 X」类效果的唯一
            # 结构事实，读口 = :meth:`proximate_cause` / :meth:`caused_by`。帧私有不进记录流。
            origin=parent,
        )
        self.stack.push(frame)
        self._frame_causes.append(self._frame_cause(frame))
        self._emit_frame("push", frame)
        return frame

    # -- 事件来历（sp2-zhugeke 票 02）----------------------------------------

    def frame_lineage(self, frame: Frame) -> tuple[Frame, ...]:
        """``frame`` 的**来历链**，由近及远（不含自己）。

        唯一真源 = :attr:`~sgs.resolution.stack.Frame.origin`；另两个读口
        （:meth:`caused_by` / :meth:`proximate_cause`）都是它的投影。祖先帧在子帧活着时
        一定还在栈上（帧是嵌套结算），故这条链解析得到的是**活着的**帧对象。
        """
        chain: list[Frame] = []
        current = frame.origin
        while current is not None:
            chain.append(current)
            current = current.origin
        return tuple(chain)

    def caused_by(self, frame: Frame, event: Frame | None) -> bool:
        """`event` 是不是 `frame` 的祖先事件（= 这件事发生在**那次事件的子树**里）。

        「因此**失去牌** / **摸牌**」读这一档：搬牌 / 摸牌不压帧，它们的承载帧就是判据；
        `event is None` ⇒ 恒 ``False``（不猜）。
        """
        if event is None:
            return False
        return any(ancestor is event for ancestor in self.frame_lineage(frame))

    def proximate_cause(self, frame: Frame, kind: FrameKind) -> Frame | None:
        """``frame`` 的**最近的同类祖先事件**（"这件事的最近一次 <kind> 事件是哪个"）。

        「因此**进入濒死状态**」读这一档：一次濒死的最近一次伤害必须是**我这一帧**
        —— 这样"在本帧 `DAMAGE_DEAL` 里被别的技能插入的另一次伤害致其濒死"自然不算
        （那一幕濒死的最近伤害是插入的那一帧）。帧外派发的承载帧返回 ``None``。
        """
        for ancestor in self.frame_lineage(frame):
            if ancestor.kind is kind:
                return ancestor
        return None

    def open_phase_body_frame(self, frame: Frame) -> Frame:
        """给**不压栈**的阶段体帧一个记录流身份（只在需要展示承载时用）。

        阶段体（准备 / 摸牌 / 结束）的帧住 ``_turn_data``、不进结算栈，缺省
        ``frame_id = 0``（见 :meth:`_dispatch_phase_body`）。展示项的寿命挂
        ``frame_id``：正数 = 等该帧 ``pop`` 后才淡出，0 = 固定 1s 停留。故像【裸衣】
        这样"亮牌后还要问一次"的阶段体技能，必须让亮牌有一个真实帧号；否则牌会在
        询问被回答之前淡出。

        这不是把帧压栈：只分配单调帧号并落一条 ``push``，生命周期由
        :meth:`close_phase_body_frame` 在同一阶段体收尾时闭合。没有展示承载需求的
        阶段体不调用它，记录流因此与旧行为逐字节相同。
        """
        if frame.frame_id > 0:
            return frame
        self._frame_seq += 1
        frame.frame_id = self._frame_seq
        self._emit_frame("push", frame)
        return frame

    def close_phase_body_frame(self, frame: Frame) -> None:
        """关闭 :meth:`open_phase_body_frame` 打开的帧；没打开过则零动作。"""
        if frame.frame_id <= 0:
            return
        self._emit_frame("pop", frame)
        frame.frame_id = 0

    def enter_death(self, frame: Frame, seat: int) -> Frame:
        """死亡入口：标记阵亡并压入 **DEATH** 子帧（票 22）。

        死亡结算挂在濒死帧之上（官方 `flow/neardeath`：A 死亡后**插入**死亡结算），
        故濒死帧及其下整条伤害链留在栈上，留给终局清栈逐帧记 ``discard``。
        ``alive`` 在检测点之前置假，唯一终局入口据此判"存活角色数 ≤ 1"。
        进入死亡单元时把同批计数 +1（票 14 §3）：DEATH 帧出栈时 -1，归零即批次关闭。

        ``damage_source`` 是**未经资格检查**的致死来源座位（濒死帧从扣减体力帧带下来）；
        ``death_before_start`` 再把它定格成 ``killer``（票 14 §4.1）。它放在帧私有载荷里、
        不进任何 ``timing`` 记录的 ``source``，故记录面一个字节都不动。
        """
        self.state.player(seat).alive = False
        self._deaths_pending += 1
        return self.push_frame(
            FrameKind.DEATH,
            {
                "target": seat,
                "targets": (seat,),
                "source": frame.data.get("source"),
                "damage_source": frame.data.get("damage_source"),
            },
            timing=Timing.DEATH_BEFORE_START,
        )

    def pass_away(self, frame: Frame, seat: int) -> Frame:
        """**技能直接致死**（票 07 V1 / 神关羽【武魂】②）：无伤害来源、无 killer、不进濒死。

        与 :meth:`enter_death` 的唯一差别是来源：``source`` / ``damage_source`` 恒 ``None``
        ⇒ ``death_before_start`` 不定格 killer ⇒ **无死亡奖惩**（反贼不摸 3、主公不弃牌）。
        ``alive=False`` / 同批计数 / DEATH 帧与既有死亡完全同形；濒死 / 求桃不经过（牌面写
        的是"该角色死亡"，不是"受到伤害"）。
        """
        self.state.player(seat).alive = False
        self._deaths_pending += 1
        return self.push_frame(
            FrameKind.DEATH,
            {
                "target": seat,
                "targets": (seat,),
                "source": None,
                "damage_source": None,
            },
            timing=Timing.DEATH_BEFORE_START,
        )

    def outcome_decided(self) -> bool:
        """终局是否已判定（只读；死亡时技能据此跳过，票 07 V3）。"""
        return self.pending_outcome is not None

    def turn_end_emitted(self) -> bool:
        """本回合的 ``TURN_END`` 是否已经发出（只读；死亡入口据此不重发，票 05）。"""
        return bool(self._turn_data.get("turn_end_emitted"))

    def discard_dead_cards(self, frame: Frame) -> None:
        """``DEATH_ON`` Ⅰ.a：把死亡角色区域里所有的牌置入弃牌堆（规则 4.8 第 2 步）。

        逐来源区各发一条 delta（票 08 §7）：手牌 / 装备区 / 判定区各一条，**不**新增复合
        delta。归属 = 阵亡者本人（弃置者）；判定区的实体牌**直接**进弃牌堆（不经过处理区）。
        M1 的 ``basic_53`` 没有装备与延时锦囊，故实测仍只有手牌那一条。

        **不派发"失去牌后"**（票 33 的裁定）：死者自己的区域清空**仍直接调**
        :func:`~sgs.effects.move_card`——"死亡结算中死者的技能还能不能发动"官方手册没有
        明文（社区通说是不发动），本票只钉**存活者**一侧（主公杀忠臣的弃置），死者一侧维持
        现状。理由与扩展路径登记在 `开发文档/06` §5「程序化约定与偏离一手」。注意这条与
        :meth:`_lord_discards_everything` 的不对称是**有意的**：后者弃的是存活主公的牌。

        **重入是零动作**（票 33 的 §3 纪律）：本方法自身不会挂起，但它在
        :func:`~sgs.engine.steps.death_settle_cards` 里与"可能挂起"的奖惩同一步，故续跑会
        再进一次。帧私有 :data:`_DEAD_CARDS_CLEARED` 让第二次直接返回——不靠"死者的区恰好
        是空的"这种**状态巧合**当守卫（死者的区里若被钩子放过牌，那也不属于这一次 Ⅰ.a）。

        **整段 Ⅰ.a = 一个操作里的 N 条移动**（票 03 的四处多段站点之一）：逐区清点的每一条
        ``card_move`` 都登记进**同一条** :class:`~sgs.skills.MoveOperation`（手牌 / 装备区 /
        判定区 / 武将牌上的牌区各一条）。但这条操作**不关、也不派发**——"死者自己的区域
        清空不派发失去牌后"是票 33 的登记缺口（见上），故组装完就摘掉游标；将来那扇门开
        的时候，这里改成 ``self._close_operation(frame, operation)`` 就是"一次操作一次派发"，
        逐区的 delta 与坐标一个字节都不用动。
        """
        if frame.data.get(_DEAD_CARDS_CLEARED):
            return
        seat = frame.data["target"]
        ctx = EffectContext(
            actor=seat,
            source=frame.data.get("source"),
            targets=tuple(frame.data.get("targets", ())),
            frame_id=frame.frame_id,
            depth=self.stack.depth,
        )
        operation = self._open_operation(frame, cause=None, actor=seat)
        for source_ref in (
            ZoneRef(Zone.HAND, seat),
            ZoneRef(Zone.EQUIP, seat),
            ZoneRef(Zone.JUDGE, seat),
            *(
                ZoneRef(Zone.HERO, seat, key)
                for key in tuple(self.state.player(seat).hero_cards)
            ),
        ):
            card_ids = tuple(self.state.zone(source_ref))
            if not card_ids:
                continue
            delta = move_card(
                self.state,
                ctx,
                self.state.refs(card_ids),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=seat,
            )
            self.emit_delta(delta, frame_id=frame.frame_id, depth=self.stack.depth)
            self._register_step(operation, delta, actor=seat)
            # 阵亡清区**不派发** MOVE_AFTER（票 33 的有意缺口）⇒ 标签自身效果不触发；
            # 但"进入弃牌堆即止"的寿命仍要兑现（否则牌重洗后还带着【定乱】）。
            self._clear_enter_discard_tags(delta.cards)
        # 组装完就摘掉游标：**不派发**（票 33 的裁定，见上）。摘掉而不是留在帧上，
        # 是因为后面的死亡奖惩（主公杀忠臣的弃置）走的是**另一次**因果操作。
        self._set_operation_cursor(frame, None)
        # 死者手里的**武将牌**（左慈的化身牌）回堆 + 解除禁用（官方规则集 2018.3-16 死亡流程
        # Ⅰ.d"將其所有武將牌置入武將牌堆"；shan-baozuoci 票 04）。没有化身牌的座位是零动作。
        self.clear_avatar_cards(seat)
        self._clear_dead_markers(frame, seat)
        # mo-guanyu 票 03：一名角色**确认死亡** ⇒ 全部 ``UNTIL_OTHER_DEATH`` 失效记录到期
        # （对在场者是"其他角色死亡"，对死者本人是"持有者死亡"的通用清理，结果相同）。
        # 放在死亡清区同一钩子：濒死后获救根本不进死亡帧，故不会误撤鸷烈境。
        self._expire_other_death_suppressions(frame)
        frame.data[_DEAD_CARDS_CLEARED] = True

    def reveal_dead_identity(self, frame: Frame) -> None:
        """``DEATH_REVEAL_IDENTITY_BEFORE``：亮出阵亡者的身份，发一条 ``identity_reveal``。

        只进身份局的死亡段（票 25）；1v1 的步骤表里没有这一步。主公也照发——
        它开局已亮明，再发一次只是**形状统一**（票 14 §5）。
        """
        seat = frame.data["target"]
        self.emit_delta(
            IdentityRevealDelta(seat=seat, identity=self.state.player(seat).identity),
            frame_id=frame.frame_id,
            depth=self.stack.depth,
        )

    def apply_death_rewards(self, frame: Frame) -> Control:
        """``DEATH_ON`` 的 Ⅱ：执行死亡奖惩（票 25 / 决策回票 14 §4.2）。

        奖惩顺序在 Ⅰ（系统处理牌）之后；只进身份局。无来源伤害（闪电）、自杀、
        失去体力 ⇒ ``killer`` 未定格 ⇒ 无奖惩；killer 已阵亡 ⇒ 跳过（保"阵亡者区域为空"）。
        杀反贼 ⇒ killer 摸 3 张；主公杀忠臣 ⇒ **主公**弃置自己的手牌 / 装备区 / 判定区
        （一手 `flow_death.txt`「所有牌」，登记 `R:323` 偏差）。

        **斗地主变体分叉**（doudizhu 票 05 / spec §1.4 / §2.4 / Q8 / Q14）：``variant ==
        "doudizhu"`` 时换一条规则——死者是农民（``ALLY``）⇒ 存活的农民各问一次「摸 2 张牌 /
        回复 1 点体力 / 放弃」。它**同住这一段**（死亡结算内、``DEATH_ON`` 之后、
        ``DEATH_AFTER`` 之前）、**是引擎派发的模式规则而不是技能**（不进技能清单、
        ``DEATH_STEPS`` 不动）。无来源伤害 / 无 killer 照发（触发条件只看"农民阵亡"）；
        地主（``ENEMY``）阵亡不问；无存活农民不问；**同批里地主也阵亡、终局已定**时仍问
        （终局宣布在批次收口，见 :meth:`_close_death_batch`）。

        **返回值透传"失去牌后"的挂起**（票 33）：主公的弃置是**存活角色**的规则动作，
        走移动入口派发 ``MOVE_AFTER``，钩子提问时本方法返回 ``"stay"``，由调用方
        （``steps.death_settle_cards``）原样透传——吞掉它会让引擎带着待答询问继续搬牌。
        斗地主农民奖励的询问 / 摸牌 / 回复子帧同样可能挂起，返回值照同一口径透传。
        """
        config = self.state.rule_config
        if (
            config.mode is Mode.PVE
            and config.pve is not None
            and config.pve.variant == "doudizhu"
        ):
            return self._doudizhu_peasant_reward(frame)
        if config.mode is not Mode.IDENTITY:
            return None
        killer = frame.data.get("killer")
        if killer is None or not self.state.player(killer).alive:
            return None
        dead = frame.data["target"]
        dead_identity = self.state.player(dead).identity
        if dead_identity is Identity.REBEL:
            return self._reward_killer_draws(frame, killer)
        if dead_identity is Identity.LOYALIST and self.state.player(killer).identity is Identity.LORD:
            return self._lord_discards_everything(frame, killer)
        return None

    def _doudizhu_peasant_reward(self, frame: Frame) -> Control:
        """斗地主变体的农民阵亡奖励（doudizhu 票 05 / spec §1.4 / §2.4 / Q8）。

        - **触发**：死者身份是 ``ALLY``（农民）且配置 ``variant == "doudizhu"``；地主
          （``ENEMY``）阵亡 ⇒ 零动作。**不读 ``killer``**（无来源伤害 / 自杀也照发）。
        - **对象 / 顺序**：当前存活的 ``ALLY`` 座位，按**应答者区间**顺序（从当前回合角色起
          逆时针，:func:`~sgs.state.seating.seats_from`）；3 人斗地主下最多 1 名。
        - **询问**：每人一次 :meth:`Engine.ask_option`（``optional=True`` ⇒ 候选里多一条
          ``Pass`` = 「放弃」）。选项 id 用稳定键（:data:`_DOUDIZHU_REWARD_DRAW` /
          :data:`_DOUDIZHU_REWARD_RECOVER`），文案随查询负载（``option_texts``）；**满体力时
          不提供「回复 1 点体力」**。
        - **效果**：摸 2 张走 :meth:`Engine.draw_for_hand`（正常摸牌）；回复压 ``RECOVER``
          帧（``amount=1``）；放弃 ⇒ 零动作。
        - **挂起续跑**：本方法与 :func:`~sgs.engine.steps.death_settle_cards` 是同一个可重入的
          非 dispatch 步，故"已处理过的座位"落在帧私有 :data:`_DOUDIZHU_REWARD_DONE`（写在
          询问之后、**落地之前**），重入不再摸牌 / 不再压帧；询问本身由
          :meth:`Engine.ask_option` 的帧内缓存保证只问一次。压帧之后立刻 ``"stay"`` 让出
          （`CODING_STANDARDS.md` §3.1）。

        返回值三态与 :meth:`_reward_killer_draws` 同形：``"stay"`` = 挂起 / 子帧已排队；
        ``None`` = 这段跑完。
        """
        dead = frame.data["target"]
        if self.state.player(dead).identity is not Identity.ALLY:
            return None
        done = frame.data.setdefault(_DOUDIZHU_REWARD_DONE, [])
        ring = seats_from(self.state, self.state.turn_seat, len(self.state.players))
        for seat in ring:
            if seat in done:
                continue
            player = self.state.player(seat)
            if player.identity is not Identity.ALLY or not player.alive:
                continue
            options = [_DOUDIZHU_REWARD_DRAW]
            if player.hp < player.hp_max:
                options.append(_DOUDIZHU_REWARD_RECOVER)
            answer = self.ask_option(
                frame,
                seat,
                Timing.DEATH_ON,
                skill_id=_DOUDIZHU_REWARD_SKILL_ID,
                options=tuple(options),
                optional=True,
                option_texts={
                    option: _DOUDIZHU_REWARD_TEXTS[option] for option in options
                },
            )
            if self.suspended(answer):
                return "stay"
            done.append(seat)
            if self.cancelled(answer) or isinstance(answer, Pass):
                continue
            if answer.choice == _DOUDIZHU_REWARD_RECOVER:
                self.push_frame(
                    FrameKind.RECOVER,
                    {
                        "source": None,
                        "targets": (seat,),
                        "card": None,
                        "use_timing": frame.data.get("use_timing"),
                        "amount": 1,
                    },
                    timing=Timing.RECOVER_VALUE,
                    # 同批地主也阵亡 ⇒ 检测点已置终局；奖励仍要兑现完（spec §1.4 / Q8）。
                    allow_after_outcome=True,
                )
                return "stay"
            control = self.draw_for_hand(frame, seat, 2)
            if control == "stay":
                return "stay"
            if control is False:
                return None
        return None

    def _lord_discards_everything(self, frame: Frame, lord: int) -> Control:
        """主公杀死忠臣：逐来源区（手牌 / 装备区 / 判定区）各一条 ``card_move`` 入弃牌堆。

        **经移动入口搬牌**（票 33）：承载帧 = 死亡帧，故 delta 的坐标与旧实现逐字相同
        （帧外临时帧会把 ``frame_id`` 记成 0，打翻既有基准）。三区仍各记一条
        ``card_move``，但**整批登记进同一条操作**（bug-batch-2026q6 票 10）：全部落地之后
        只派发一次 ``MOVE_AFTER``——主公是**存活角色**，"失去最后的手牌 / 装备区里的一张牌"
        这类钩子按规则必须被问，但"一次性失去多张"的钩子（【弘援】② 一类）只该看一次事件。

        **重入按"定格的分组 + 游标"续搬**（:data:`_LORD_PENALTY_GROUPS` /
        :data:`_LORD_PENALTY_MOVED`）：钩子提问会让本步挂起、应答后整步重入；而钩子
        可能已经在结算中途把牌摸回主公手里（【连营】就是），所以"要弃哪些牌"必须定格在
        首次进入的那一刻，搬的进度也必须记在帧私有里。续跑把同一组再交进来时，搬牌本身
        由 :data:`_OPERATION_CURSOR` 的重入判据挡掉（"这次移动已经搬完"）；整批的派发
        挂起时，游标由 :meth:`end_operation` 消费，不重派发。
        """
        groups = frame.data.get(_LORD_PENALTY_GROUPS)
        if groups is None:
            found: list[tuple[ZoneRef, tuple[int, ...]]] = []
            for source_ref in (
                ZoneRef(Zone.HAND, lord),
                ZoneRef(Zone.EQUIP, lord),
                ZoneRef(Zone.JUDGE, lord),
            ):
                card_ids = tuple(self.state.zone(source_ref))
                if card_ids:
                    found.append((source_ref, card_ids))
            groups = tuple(found)
            frame.data[_LORD_PENALTY_GROUPS] = groups
        moved = int(frame.data.get(_LORD_PENALTY_MOVED, 0))
        # 整批 = 一条操作、一次派发（票 10）：逐区的 delta / 坐标不变。
        self.begin_operation(None, lord, frame=frame)
        while moved < len(groups):
            _source_ref, card_ids = groups[moved]
            control = self.move_in_frame(
                frame,
                self.state.refs(card_ids),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=lord,
                actor=lord,
            )
            if control == "stay":
                return "stay"
            moved += 1
            frame.data[_LORD_PENALTY_MOVED] = moved
        return self.end_operation(frame=frame)

    def _reward_killer_draws(self, frame: Frame, killer: int) -> Control:
        """杀死反贼的奖惩摸牌：与摸牌阶段**同一原语、同一洗牌子流**（票 14 §5）。

        短摸（两堆皆空）⇒ 置 ``both_decks_empty`` 平局并**覆盖**已定胜负；
        摸到几张进几张（可能 0 张、不发 ``card_move``）。

        **经移动入口搬牌**（sp5-pangtong-liuqi 报障修复）：这是一次**存活角色**的"摸牌"，
        与主公弃牌（票 33）同一条道理——``MOVE_AFTER`` 必须派发，否则"获得牌 / 摸牌后"类
        技能（【清俭】【展骥】…）在这条路径上静默不触发。钩子提问时本方法返回 ``"stay"``，
        由 ``apply_death_rewards`` → ``death_settle_cards`` 原样透传。

        **重入按"定格的这批牌"续**（:data:`_REWARD_DRAWN`）：``draw_from_deck`` 不幂等，
        故摸到哪几张在首次进入时就写进帧私有；搬牌只做一次（:data:`_REWARD_MOVED`），
        续跑跳过搬牌、只为短摸补一次平局判定。洗牌 delta 与平局判定各只做一次。
        """
        refs = frame.data.get(_REWARD_DRAWN)
        short = bool(frame.data.get(_REWARD_SHORT))
        if refs is None:
            drawn = draw_from_deck(self.state, REBEL_REWARD_DRAW, self._shuffle)
            if drawn.shuffle is not None:
                self.emit_delta(
                    drawn.shuffle, frame_id=frame.frame_id, depth=self.stack.depth
                )
            refs = tuple(drawn.cards)
            short = len(drawn.cards) < REBEL_REWARD_DRAW
            frame.data[_REWARD_DRAWN] = refs
            frame.data[_REWARD_SHORT] = short
        if refs and not frame.data.get(_REWARD_MOVED):
            control = self.move_in_frame(
                frame,
                refs,
                to_zone=ZoneRef(Zone.HAND, killer),
                reason=MoveReason.DRAW,
                owner=killer,
                actor=killer,
            )
            # 搬到手牌没有"搬牌前"的挂起点（挂起只可能来自搬完之后的 MOVE_AFTER），
            # 故此刻无论 stay 与否，这批牌都已经搬过一次。
            frame.data[_REWARD_MOVED] = True
            if control == "stay":
                return "stay"
        if short:
            self.check_game_end(draw_reason="both_decks_empty")
        return None

    def pop_frame(self) -> Frame:
        frame = self.stack.pop()
        self._after_pop(frame)
        return frame

    def _after_pop(self, popped: Frame) -> None:
        """唯一的出栈收尾：弹起因层、记一条 ``pop``，再跑响应型使用的**成败传播**（票 11 §2）。

        ``pop_frame`` 与 :meth:`_step` 都经这里，故"帧的生命周期"在记录流里没有缺口、
        传播也只可能跑一次。DAMAGE 帧出栈后另跑**连环传导**的引擎规则（M5-03）：它是
        "初始目标的伤害事件处理完之后"由系统决定派发的属性伤害，不是新时机。

        起因层**与帧对齐出栈**（ai-view 票 04）：帧活多久、它的效果就归谁；出栈后的记录
        （``pop`` 本身不是公开事实）不再读它。
        """
        self.leave_frame_cause()
        self._emit_frame("pop", popped)
        self._propagate_cancel(popped)
        if popped.kind is FrameKind.DAMAGE:
            self._settle_chain_conduction(popped)

    def _conduction_order(self) -> tuple[int, ...]:
        """**锁定名单**：从当前回合角色起、座位号递增（逆时针、绕环）扫描仍横置的座位。

        扫描**只看横置**（存活与否留给轮到时跳过）：这样"名单里的角色在轮到他之前死亡"
        与"一开始就阵亡"走同一条跳过路径。当前回合角色若仍横置则排第一，否则第一个
        横置角色自然成为起点。初始目标此刻已重置，故不会出现在名单里。
        """
        total = len(self.state.players)
        if total <= 0:
            return ()
        start = self.state.turn_seat if self.state.turn_seat is not None else 0
        return tuple(
            (start + offset) % total
            for offset in range(total)
            if self.state.player((start + offset) % total).chained
        )

    def _settle_chain_conduction(self, popped: Frame) -> None:
        """DAMAGE 帧出栈后的连环传导（M5-03 / spec §5.1.1 的逐条裁定）。

        - **触发**：只有源头属性伤害（``chain=False``、火 / 雷）命中横置角色——判据由
          :func:`~sgs.engine.steps.damage_finalize_amount` 写进帧私有 ``chain_trigger``；
        - **锁定**：初始目标的伤害事件处理完之后才建名单（``_conduction_order``），此后
          中途新横置的不进名单；轮到时已重置 / 已阵亡的跳过；
        - **派发**：名单逐个压 **DAMAGE 帧**（``chain=True``）：来源 / 属性 / 渠道沿用源伤害，
          数量 = 初始目标**实际受到**的伤害值（帧私有 ``amount`` 已过修饰器链）；
        - **不再传导**：传导帧的 ``chain_trigger`` 恒假（``chain=True``），故本方法只会在
          下一帧出栈时推进游标，不会开第二轮。
        """
        conduction = self._conduction
        if conduction is not None and conduction["frame_id"] == popped.frame_id:
            conduction["cursor"] += 1
            self._push_next_conduction()
            return
        if self.finished or self.pending_outcome is not None:
            return
        if not popped.data.get(CHAIN_TRIGGER_KEY):
            return
        seats = self._conduction_order()
        if not seats:
            return
        self._conduction = {
            "seats": seats,
            "cursor": 0,
            "frame_id": 0,
            "source": popped.data.get("source"),
            "nature": popped.data.get("nature"),
            "amount": popped.data["amount"],
            "channel": popped.data.get("channel"),
            "card": popped.data.get("card"),
            "use_timing": popped.data.get("use_timing"),
        }
        self._push_next_conduction()

    def _push_next_conduction(self) -> None:
        """按锁定名单派发下一个传导伤害；名单走完即清空传导状态。"""
        conduction = self._conduction
        assert conduction is not None
        if self.finished or self.pending_outcome is not None:
            self._conduction = None
            return
        while conduction["cursor"] < len(conduction["seats"]):
            seat = conduction["seats"][conduction["cursor"]]
            player = self.state.player(seat)
            if not player.alive or not player.chained:
                # 轮到时已阵亡 / 已解除横置 ⇒ 跳过（名单本身不重算）。
                conduction["cursor"] += 1
                continue
            frame = self.push_frame(
                FrameKind.DAMAGE,
                {
                    "source": conduction["source"],
                    "targets": (seat,),
                    "card": conduction["card"],
                    "channel": conduction["channel"],
                    "use_timing": conduction["use_timing"],
                    "target": seat,
                    "nature": conduction["nature"],
                    "chain": True,
                    "amount": conduction["amount"],
                },
                timing=Timing.DAMAGE_DEAL,
            )
            conduction["frame_id"] = frame.frame_id
            return
        self._conduction = None

    def _propagate_cancel(self, popped: Frame) -> None:
        """出栈钩子：响应型使用的 RESOLVE 帧出栈即向**它指向的那一层**传播成败（票 11 §2）。

        深层总在浅层之前出栈，故出栈序**就是**自底向上序——"等链全部结算完再自底向上
        做一次"因此只落在这一个钩子上，不必另建裁决阶段。成功的响应把它指向的那一层标成
        被抵消；**自身被抵消的那层什么都不抵消**（子帧已先把父帧标掉，传播自然停在它）。

        成败读 :data:`_RESPONSE_CANCELED` 而不是 ``canceled``：后者是**逐目标分槽**的窗口
        状态，游标推进时会被清掉（见 ``steps._PER_TARGET_FRAME_KEYS``），而本钩子在帧
        **出栈之后**才读它。被抵消时两个键一起写，故出栈时结果仍在。

        ``cancel_target`` 里的座位会被**核对**：传播只许落在"该目标仍在窗口里"的那一层，
        否则宁可 fail-closed——静默标错目标会在多目标结算里抵消掉别的目标。
        """
        if popped.kind is not FrameKind.RESOLVE:
            return
        target = popped.data.get("cancel_target")
        if target is None or popped.data.get(_RESPONSE_CANCELED):
            return
        parent_id, seat = target
        for frame in reversed(self.stack.frames):
            if frame.frame_id != parent_id:
                continue
            if self.current_target(frame) != seat:
                raise RuntimeError(f"响应指向座位 {seat}，但结算帧停在 {self.current_target(frame)}")
            frame.data["canceled"] = True
            frame.data[_RESPONSE_CANCELED] = True
            return
        raise RuntimeError(f"响应指向的结算帧 {parent_id} 不在栈上；结算栈被破坏")

    # -- 结算帧步骤可用的操作面（步骤表在 steps.py，只经这些方法改状态）---------

    def emit_frame_timing(
        self,
        frame: Frame,
        timing: Timing,
        *,
        actor: int | None = None,
        cards=(),
        targets: tuple[int, ...] | None = None,
        event: Any = None,
        emit_record: bool = True,
        dispatch: bool = True,
    ) -> Control:
        """以 ``frame`` 为主体 dispatch 一个时机；``source`` 随帧继承，并派发技能钩子。

        ``targets`` 缺省取帧的目标列表；C 段的时机记录由步骤表显式给**当前目标**
        （票 11 §3.3），使逐目标结算在记录流里可定位。

        ``event`` 是这一次时机的**私有载荷**（票 07 的 ``MOVE_AFTER`` 用它带 :class:`MoveEvent`），
        写进本帧的私有槽后原样透传给 :func:`~sgs.skills.dispatch_timing` 的钩子。

        **记录幂等**（票 30）：钩子可以因询问而暂停，重入时步骤会再调本方法一次。
        同一个"时机实例"只在**第一次**落一条 ``timing`` 记录；``_pending_timing`` 记住
        "上一次派发是否停在这里"，重入同键即跳过记录、继续派发。真正重复出现的时机
        （逐目标的 C2–C5、逐窗口的 ``NEAR_DEATH_AT``、**同帧的多次移动**）键不同或中间隔了
        一次完成的派发，故不会被误吞——同帧的多次移动靠 ``_MOVE_EVENTS`` 计数把"第 n 次
        移动"与"第 n 次重入"分开（票 07）。

        ``emit_record=False`` 表示**这一轮只派发、不再落记录**（票 05 的逐点触发：一次伤害
        事件只有一条 ``DAMAGE_AFTER_TAKE`` 记录，第 2 轮起由派发侧显式关掉记录）。

        ``dispatch=False`` 与它正交（票 04）：只落记录、**一个钩子都不派发**——濒死窗口的
        开窗记录用它（``near_death_at``），逐应答者的技能派发走 ``emit_record=False``，
        两者各占一半 ⇒ 记录条数不变、派发时机落到应答者身上。
        """
        if isinstance(event, MoveEvent):
            # 只有"失去牌后"的载荷需要落进帧私有槽（钩子经 ``move_event`` 读它）。
            frame.data[MOVE_EVENT_KEY] = event
        key = (
            timing,
            actor,
            tuple(targets) if targets is not None else None,
            tuple(card.card_id for card in cards),
            frame.data.get(_MOVE_EVENTS, 0) if event is not None else None,
        )
        if emit_record and frame.data.get("_pending_timing") != key:
            self.emit_timing(
                timing,
                frame_id=frame.frame_id,
                depth=self.stack.depth,
                actor=actor,
                source=frame.data.get("source"),
                targets=(
                    tuple(frame.data.get("targets", ())) if targets is None else tuple(targets)
                ),
                cards=tuple(cards),
            )
        if not dispatch:
            # 只落记录、不派发（票 04）：没有"这一个时机实例"要续跑，故不碰
            # ``_pending_timing``——它属于真正派发的那一趟。
            return None
        if timing in (Timing.DAMAGE_AFTER_DEAL, Timing.DAMAGE_AFTER_TAKE) and damage_is_prevented(
            frame
        ):
            # **伤害没有落地 ⇒ 造伤后 / 受到伤害后一次都不触发**（票 05 §验收 2；票 14
            # 统一到 :func:`damage_is_prevented`）：标签 ``PREVENTED`` 与"定稿数值 ≤ 0"
            # 两条路同一判据。时机记录照落一条（M2 的【寒冰剑】路径就是这样，改它会动
            # 既有基准），但一个钩子都不派发——"防止伤害"的既有语义不被这两个时点绕开。
            frame.data.pop("_pending_timing", None)
            return None
        # 这一次派发的对象（韬·刘备【从讨】）：逐目标的时机每次只服务一个目标，而
        # ``Hook.condition`` 拿不到派发参数 —— 帧上只有整份 ``targets``。写进帧私有槽、
        # 派发后还原（与 ``_DISPATCH_SCOPE`` 同姿态）；帧私有数据不进记录流，不读它的
        # 技能因此零行为变化。
        prior_actor = frame.data.get(MATCH_ACTOR_KEY)
        had_actor = MATCH_ACTOR_KEY in frame.data
        frame.data[MATCH_ACTOR_KEY] = actor
        # **外层的操作游标要在派发期间摘掉**（票 04）：整条使用链开成一条操作之后，USE 帧上
        # 会一直挂着它的游标；本时机里的钩子搬牌（【勤政】的取牌一类）是**另一次**因果操作，
        # 不能登记进外层操作——否则它们落地时不派发、还要等使用结算结束才一起派发
        # （`_dispatch_move_after` 对 `MOVE_AFTER` 的钩子已经是这个姿态，这里补上其它时机）。
        # 还原会把外层游标放回去；钩子自己开的操作在它的调用里收口。
        try:
            with self._without_operation_cursor(frame):
                control = dispatch_timing(self, frame, timing)
        finally:
            if had_actor:
                frame.data[MATCH_ACTOR_KEY] = prior_actor
            else:
                frame.data.pop(MATCH_ACTOR_KEY, None)
        if control == "stay":
            frame.data["_pending_timing"] = key
        else:
            frame.data.pop("_pending_timing", None)
        return control

    @contextmanager
    def _without_operation_cursor(self, frame: Frame) -> Iterator[None]:
        """``with`` 期间摘掉外层的**操作游标**，退出时原样放回（票 04 的派发边界）。

        :meth:`emit_frame_timing` / :meth:`dispatch_seam` 共用这一份：时机 / 接缝里钩子的
        搬牌是**另一次**因果操作，不能并入外层那条操作（否则它们落地时不派发、要等外层
        结算结束才一起派发）。派发完把外层游标放回去——"这次移动已经发生"的身份仍要跨
        挂起存活。``frame`` 上没有游标时是零动作。
        """
        prior = frame.data.get(_OPERATION_CURSOR)
        had = _OPERATION_CURSOR in frame.data
        frame.data.pop(_OPERATION_CURSOR, None)
        try:
            yield
        finally:
            if had:
                frame.data[_OPERATION_CURSOR] = prior
            else:
                frame.data.pop(_OPERATION_CURSOR, None)

    def dispatch_seam(self, frame: Frame, kind: SeamKind) -> Control:
        """派发一个**帧内接缝**（票 12 §Q12 / 票 30）：键不是 ``Timing``。

        与外层**操作游标**的关系同 :meth:`emit_frame_timing`（票 04）：接缝里的钩子搬牌是
        另一次因果操作，派发期间把外层游标摘掉、派发后还原。
        """
        with self._without_operation_cursor(frame):
            return dispatch_seam(self, frame, kind)

    def provider_registered(self, skill_id: str) -> bool:
        """技能层有没有登记这条 ``skill_id`` 的**提供者回调**（票 09）。

        引擎据此把响应窗口里的 ``ActivateSkill`` 分到两条路：登记了 ⇒ 求助窗口（技能层通用
        派发）；没登记 ⇒ 引擎既有的【八卦阵】判定路径。引擎两处都不出现具体技能 id。
        """
        return provider_registered(skill_id)

    def advance_provider(self, frame: Frame, timing: Timing) -> Any:
        """重入当前正在展开的提供者（票 09）：``(control, satisfied, card)``，见 ``sgs.skills``。"""
        return advance_provider(self, frame, timing)

    def start_provider(
        self, frame: Frame, skill_id: str, actor: int, timing: Timing, *, required: str
    ) -> Any:
        """开始一次提供者展开（票 09）：``(control, satisfied, card)``，见 ``sgs.skills``。

        ``required`` = 这扇窗口**要一张什么牌**（牌名或杀族请求）：提供者据此收窄声明范围，
        引擎与技能都不必从外层帧的牌反推（濒死 / 无懈 / 借刀三扇窗口反推都会得到别的牌）。
        """
        return start_provider(self, frame, skill_id, actor, timing, required=required)

    def suspended(self, value: Any) -> bool:
        """``ask`` 的返回值是否为"已暂停等应答"哨兵。"""
        return value is SUSPEND

    def cancelled(self, value: Any) -> bool:
        """``ask`` 的返回值是否为"询问被取消"哨兵（应答者已阵亡、窗口外）。

        效果层（``sgs.effects.ops``）用它把取消与 ``Pass`` / 空选区分开：取消**不派生**
        后续（借刀的"否则交武器"、顺手牵羊的"获得"…），空选 / ``Pass`` 则是已接受的一次
        裁决。技能层同样按这一条读，不 import 引擎的 ``Cancelled``（子包边界）。
        """
        return value is Cancelled

    def _refuse_ask(
        self,
        actor: int,
        *,
        timing: Timing | None = None,
        frame: Frame | None = None,
        own_seat: int | None = None,
    ) -> bool:
        """这次询问要不要**取消**：应答者已阵亡、且不是**死者本人的死亡时技能派发**。

        死亡时技能窗口（``death_time_skills_active``）**只放开死者本人的死亡时技能**：窗口里
        武魂平票仍问已阵亡的神关羽（`tests/test_hero_feng.py`）。放行判据三条同时成立
        （dead-actor-in-flight 票 07）：

        1. **承载帧** = 该死者的 ``DEATH`` 帧（``frame.data["target"] == actor``，不是别的
           在飞效果 / 别的座位）；
        2. **时机**在窗口内（:data:`_DEATH_WINDOW_TIMINGS`）；
        3. 帧上正在跑的是**死者本人**的技能：``running_skill`` / ``skill_owner`` 由派发环在
           回调前写入（``sgs.skills.catalog._enter_skill_keys``），两条缺一不可。

        ``own_seat`` 是给**发动询问**用的显式归属证明（它装的是**座位**，不是技能 id）：
        ``ask_skill_activation`` 发问时派发环还没跑回调、两个键尚未写（它们写在回调前），
        此刻的归属事实是"这张面整张都是死者的技能"（``own_seat = 候选的持有者座位``）。
        其余询问一律走帧上的两个键，不传它——多一条放行口就是多一处"窗口内谁都能问死者"
        的旁路。

        窗口外（包括别的在飞效果）一律不向死者发问；授予口不读这个例外（见各写入口的
        ``alive`` 判据）。
        """
        player = self.state.player(actor)
        if player.alive:
            return False
        if not player.death_time_skills_active:
            return True
        if not self._in_death_time_window(actor, timing, frame):
            return True
        # 归属闸的**拒绝方向**在今天将池里没有产品载体：死者只能"在自己的技能跑到一半"时
        # 阵亡，而唯一死亡时技能是【武魂】，它问的就是自己的持有者 ⇒ 窗口内"问死者、却不是
        # 死者本人的死亡时技能"只能由合成用例造。这一支是**纵深防御**，
        # `tests/test_death.py::test_the_death_time_window_only_opens_the_dying_actors_own_skill_dispatch`
        # 是它唯一的覆盖面。
        if own_seat is not None:
            return int(own_seat) != actor
        owner = frame.data.get("skill_owner")
        return (
            frame.data.get(RUNNING_SKILL_KEY) is None
            or owner is None
            or int(owner) != actor
        )

    @staticmethod
    def _in_death_time_window(
        actor: int, timing: Timing | None, frame: Frame | None
    ) -> bool:
        """承载帧 / 时机两条是否指向"该死者的死亡时技能窗口"（不含技能归属，见上）。"""
        if frame is None or frame.kind is not FrameKind.DEATH:
            return False
        if frame.data.get("target") != actor:
            return False
        return timing is not None and timing in _DEATH_WINDOW_TIMINGS

    def _refuse_grant_zone(self, to_zone: ZoneRef) -> bool:
        """这次搬牌的目的地是不是"向已阵亡者授予牌"（牌进其座位级区域）。

        只看**目的地**，故从死者区域取走 / 清区不受影响。死亡时技能窗口不放开这一条
        （Q6：窗口只放开"询问死者本人"，不放开"向死者授予"）。
        """
        if to_zone.zone not in (Zone.HAND, Zone.EQUIP, Zone.JUDGE, Zone.HERO):
            return False
        if to_zone.seat is None:
            return False
        return not self.state.player(to_zone.seat).alive

    def ask_query(
        self,
        kind: QueryKind,
        actor: int,
        timing: Timing,
        *,
        frame: Frame | None = None,
        dying: int | None = None,
        payload: RespondContext
        | SelectContext
        | DodgeContext
        | SkillActivationContext
        | SelectOptionContext
        | SelectOptionsContext
        | ArrangeContext
        | DistributeContext
        | None = None,
        revealed: tuple[CardRef, ...] = (),
    ) -> Any:
        """构造并交付一次询问；**重入时只返回这一问自己被接受的应答**（票 02 的应答归属）。

        ``frame`` 是这次询问的**承载帧**（发起它、重入时也由它恢复的那一帧）：应答按
        ``(kind, actor, 发问帧身份)`` 归属，故带帧的窗口（`steps._dodge_window` 的【闪】
        与求桃）必须传它；缺省 ``None`` 只留给真的没有承载帧的发问。

        ``revealed`` 是**本次询问授予该参与者的牌面**（票 10 §①，缺省空 = 不授予）：
        它是通用通道，任何询问都能带（【观星】的排列与将来【遗计】的"只看不排"共用），
        随询问结束即失效、不写状态、不进 ``PlayerView``。

        拿到应答之后顺手记下这次选中的**优先级档**（票 03 §4-2）：【闪】与求桃是四扇
        需要牌窗口里的两扇，闸门的输入由 :meth:`_note_need_card_choice` 一处写。

        **按档逐档问**（table-ux-overhaul 票 04 / Q13 / Q17）：【闪】与求桃的候选面
        （``legal_actions_for``）只铺**当前这一档**；玩家答 ``Pass`` = **本档不发动**，
        引擎用 :func:`~sgs.effects.next_need_card_tier` 现算下一档、把档写进承载帧、
        **再问一次**（同一张面重入时按新档重铺）。最后一档的 ``Pass`` 才是"这次需要牌
        不满足"，窗口照旧收尾（它收到的那一条 ``Pass`` 没变）。故窗口不需要知道"哪一档"，
        分层完全落在"问一次 / 答一次"这两条既有接缝之间。
        """
        need_card = kind in (QueryKind.DODGE, QueryKind.PEACH)
        if self._refuse_ask(actor, timing=timing, frame=frame):
            return Cancelled
        identity = self._ask_identity(kind, actor, frame)
        while True:
            action = self.ask(
                lambda seq: self._build_query(
                    kind, actor, timing, seq, dying=dying, payload=payload, revealed=revealed
                ),
                identity=identity,
                actor=actor,
                timing=timing,
                frame=frame,
            )
            if self.cancelled(action):
                return action
            if self.suspended(action) or not need_card:
                return action
            if isinstance(action, Pass) and self._advance_need_card_tier(
                frame, actor, kind, payload, dying=dying
            ):
                # 进下一档：承载帧里的 floor 已经写成下一档，本次询问按它重新铺面。
                if payload is not None:
                    payload = replace(payload, floor=need_card_floor(frame, actor))
                continue
            self._note_need_card_choice(frame, actor, action)
            return action

    def _advance_need_card_tier(
        self,
        frame: Frame | None,
        actor: int,
        kind: QueryKind,
        payload: Any,
        *,
        dying: int | None = None,
    ) -> bool:
        """``Pass`` 之后进**下一档**：写进承载帧并返回 ``True``；最后一档 ⇒ ``False``。

        判据与候选生成**同源**（:func:`~sgs.effects.next_need_card_tier` 读同一个
        ``_actions_for``），故"还有没有下一档"与"下一问会铺哪一档"不可能漂移。
        没有承载帧（理论上的裸询问）⇒ 不进档：``Pass`` 就是放弃这次需要牌。
        """
        if frame is None:
            return False
        next_tier = next_need_card_tier(
            self.state,
            actor,
            kind,
            answers_seq=self._seq + 1,
            dying=dying,
            payload=payload,
        )
        if next_tier is None:
            return False
        record_need_card_floor(frame, actor, next_tier)
        return True

    def ask_arrange(
        self,
        frame: Frame,
        actor: int,
        timing: Timing,
        *,
        cards: tuple[CardRef, ...],
        split: int | None = None,
        enumerate_candidates: bool = True,
    ) -> Any:
        """发一次 ``ARRANGE`` 询问（票 10 §②）：把 ``cards`` 授予 ``actor`` 并请其排列。

        ``cards`` 是**自顶向下**的被授予牌面（就是这次询问的 ``revealed``）；候选 =
        全部排列 × 全部切分点（:class:`~sgs.state.ArrangeContext`）。答案按
        ``(actor, timing, 牌 id 元组)`` 帧内缓存，钩子重入时不重发（票 07 的帧内记忆姿态）。
        返回 ``ArrangeCards`` / ``SUSPEND``。

        ``split``（W6-02）：``None`` = 自由切分（全部切分点，观星与既有行为逐字相同）；
        整数 = 固定切分（只铺这一个置顶张数，来自 ``DeckTopArrange.split`` 的 ``fixed``
        档）。它**不进**答案缓存键：一帧一次排列，键的口径保持票 10 的
        ``("arrange", actor, timing, cards)``（spec S1）。
        """
        if self._refuse_ask(actor, timing=timing, frame=frame):
            return Cancelled
        answers = frame.data.setdefault("ask_answers", {})
        answer_key = ("arrange", actor, timing.value, tuple(card.card_id for card in cards))
        if answer_key in answers:
            return answers[answer_key]
        action = self.ask(
            lambda seq: self._build_query(
                QueryKind.ARRANGE,
                actor,
                timing,
                seq,
                payload=ArrangeContext(
                    count=len(cards), split=split, enumerate_candidates=enumerate_candidates
                ),
                revealed=cards,
            ),
            identity=self._ask_identity(QueryKind.ARRANGE, actor, frame),
            actor=actor,
            timing=timing,
            frame=frame,
        )
        if action is SUSPEND:
            return SUSPEND
        if isinstance(action, ArrangeCards):
            # **结构校验**（huo-shenzhugeliang 票 02）：不枚举档的答案由界面构造，故这里
            # 只回答"形状对不对"——``order`` 必须是 ``0..count-1`` 的一个排列，``split``
            # 必须落在区间内、固定切分时还必须等于声明值。位置 → 实体牌的映射仍留在引擎。
            order = tuple(int(index) for index in action.order)
            if sorted(order) != list(range(len(cards))):
                raise ValueError(
                    f"ArrangeCards.order 必须是 0..{len(cards) - 1} 的排列，收到 {order!r}"
                )
            if not 0 <= int(action.split) <= len(cards):
                raise ValueError(f"ArrangeCards.split={action.split} 越界（0..{len(cards)}）")
            if split is not None and int(action.split) != int(split):
                raise ValueError(
                    f"ArrangeCards.split={action.split} 与声明切分 {split} 不一致"
                )
        answers[answer_key] = action
        return action

    def ask_distribution(
        self,
        frame: Frame,
        actor: int,
        timing: Timing,
        *,
        skill_id: str,
        seats: tuple[int, ...],
        max_total: int = 3,
        per_seat_max: int = 3,
    ) -> Any:
        """发一次 ``DISTRIBUTE`` 询问（huo-shenzhouyu-mobile 票 05）：计数式分配。

        ``seats`` 是可分配的座位（调用方给、座位升序）；候选 = 「每座 0..``per_seat_max``、
        合计 ≤ ``max_total``」的全量枚举。答案按 ``(skill_id, actor)`` 帧内缓存——同一帧
        重入不重发（与 :meth:`ask_option` 同一口径）。返回 ``Distribute`` / ``SUSPEND``。
        """
        if self._refuse_ask(actor, timing=timing, frame=frame):
            return Cancelled
        answers = frame.data.setdefault("ask_answers", {})
        answer_key = ("distribute", skill_id, actor)
        if answer_key in answers:
            return answers[answer_key]
        action = self.ask(
            lambda seq: self._build_query(
                QueryKind.DISTRIBUTE,
                actor,
                timing,
                seq,
                payload=DistributeContext(
                    skill_id=skill_id,
                    seats=tuple(seats),
                    max_total=max_total,
                    per_seat_max=per_seat_max,
                ),
            ),
            identity=self._ask_identity(QueryKind.DISTRIBUTE, actor, frame),
            actor=actor,
            timing=timing,
            frame=frame,
        )
        if action is SUSPEND:
            return SUSPEND
        answers[answer_key] = action
        return action

    def _end_in_a_draw_when_the_deck_runs_short(self) -> None:
        """R3 的唯一平局出口：牌堆 + 弃牌堆合计仍不够「操作 N 张」⇒ ``both_decks_empty``。

        一手 `A/glossary_zone.txt:15`（合计 < X ⇒ 平局）＋用户 2026-11-29 收口裁定
        「所有情况下的短牌必须判平局」（`.scratch/bug-batch-2026q4/spec.md` §1 R3）。
        观看 / 亮牌两族共用这一条：先 :meth:`check_game_end` 置平局，再 :meth:`finish`
        清栈收尾；调用方拿到 ``None`` 后必须**立刻返回**（不搬牌、不再发询问）。
        """
        self.check_game_end(draw_reason="both_decks_empty")
        self.finish()

    def peek_deck(self, frame: Frame, n: int) -> tuple[CardRef, ...]:
        """**观看牌堆顶** ``n`` 张：返回牌面、**不移动**它们（票 10 §①）。

        与摸牌同一套规则（沿用 ``shuffle`` 子流、牌堆不够时把弃牌堆重洗补足、只记一条
        既有的 ``deck_shuffle``），但不落 ``card_move``——被观看的牌仍在牌堆顶，
        授予只发生在**这一次询问**的 ``revealed`` 里（"逐次授予"）。

        **不判平局**：短牌由调用方经 :meth:`need_deck_cards` 收口（R3 / 票 11）；
        狂才的「牌堆顶第 N 张」直接调本方法（它的例外见
        ``hero_qunying._kuangcai_effect``）。
        """
        drawn = draw_from_deck(self.state, n, self._shuffle)
        if drawn.shuffle is not None:
            self.emit_frame_delta(frame, drawn.shuffle)
        return drawn.cards

    def need_deck_cards(self, frame: Frame, n: int) -> tuple[CardRef, ...] | None:
        """**观看**牌堆顶 ``n`` 张；两堆合计不足 ⇒ 平局并终止，返回 ``None``（R3）。

        这是「观看牌堆顶」站点的**唯一**判定入口（票 11）：七星 / 标准遗计 / 从讨 /
        涯角 / 司敌 / 界裸衣 / 罪论 / 观星 / 界观星 / 恂恂都经它——先走 :meth:`peek_deck`
        的洗牌补足，补完张数仍 ``< n`` 就是两堆都空了，由
        :meth:`_end_in_a_draw_when_the_deck_runs_short` 判 ``both_decks_empty``。
        技能层因此不再各写一遍 ``check_game_end``，也不会在平局后继续搬牌 / 发询问。

        **狂才是显式例外**：它要的是「牌堆顶第 N 张」的**真实深度**，不是"操作 N 张牌"，
        故不走本入口（见 ``hero_qunying._kuangcai_effect`` 的 fail-closed 与注释）。
        """
        cards = self.peek_deck(frame, n)
        if len(cards) < n:
            self._end_in_a_draw_when_the_deck_runs_short()
            return None
        return cards

    def start_use(
        self,
        card: CardRef,
        *,
        source: int,
        targets: tuple[int, ...],
        use_timing: Timing | None = None,
        cancel_target: tuple[int, int] | None = None,
        counts: bool = True,
        designations: tuple[int, ...] = (),
        response_suits: tuple[str, ...] | None = None,
    ) -> Frame:
        """开始一次使用：记一次本回合已用、压入 USE 帧（票 07 §6）。

        ``use_timing`` 覆盖压栈步骤的 ``return_to`` 标签：默认是出牌阶段的
        ``USE_CHOOSE_TARGET``，濒死求桃里出【桃】时是 ``NEAR_DEATH_AT``
        （票 04 §4 的"从哪回来"要读得出是哪个窗口开的使用）。

        **目标顺序在这里定格**（票 15 §4）：B / C 两段都读同一个列表；缺省是“从当前回合
        角色起、逆时针”（使用者与当前回合角色不同（【借刀杀人】迫使的【杀】）时仍按当前
        回合角色起算，U-15-1）。行为表声明了 ``preserve_target_order`` 的牌（【铁索连环】）
        例外——它的特殊规则是“按使用者选择的顺序结算”（spec §5.1.2），故原样使用
        ``targets``；多目标【杀】没有这条声明，仍走通用排法。

        ``cancel_target`` 只给**响应型使用**（无懈一类的牌）用（票 11 §2）：记下这次使用指向
        "哪一层的哪个目标"（``(被挂起帧 id, 目标座位)``），由子帧随 ``use_push_resolve``
        继承进它的 RESOLVE 帧，出栈时 :meth:`_propagate_cancel` 据此把那一层标成被抵消。

        ``counts=False`` 用于**不计次数**的使用（【青龙偃月刀】的续杀，票 12）。

        计数写在**行为表声明的计数键**上（``CardBehavior.count_key``），而不是写死牌型：
        普通【杀】/ 火【杀】/ 雷【杀】因此共用一个「本回合已用【杀】」计数（M5-02）。

        ``designations``（W5-02a）是**附带指定**（借刀的 Bn）：原样带进 USE 帧，再随
        :func:`~sgs.engine.steps.use_push_resolve` 的 ``dict(frame.data)`` 继承进 RESOLVE
        帧，由 :func:`~sgs.effects.resolve_borrowed_sword` 读出。空元组不落帧键——没有
        附带指定的每一条使用与旧路径的帧载荷逐键相同。

        **【酒】的加伤在"使用"时兑现**（M5-04，spec §5.1 酒）：若来源座位正处于
        ``wine_active`` 且这次使用属于【杀】家族（:func:`~sgs.effects.is_slash`，含转化 /
        虚拟产物），就把 +1 作为本次使用的**来源侧**加伤写进帧（``deal_bonus``，随子帧
        一路传到伤害帧的 :func:`~sgs.effects.damage_amount`），并**立刻消费**状态
        （落一条 ``wine_change``）。兑现点必须是使用而不是造成伤害：被【闪】抵消 / 未造成
        伤害的那张【杀】同样消耗掉加伤，不能留给下一张。其它牌（锦囊 / 其它基本牌）与
        打出都不消费、也不加伤。引擎只问"是不是【杀】家族"，不认识"酒"这个牌名。
        """
        behavior = behavior_for(card)
        if counts:
            counts_by_type = self.state.player(source).card_use_counts
            key = behavior.count_key
            counts_by_type[key] = counts_by_type.get(key, 0) + 1
        self._note_play_phase_slash(card, source)
        # jushou-lusu 票 01【渐营】：本阶段"上一张使用牌"的旋转。必须在 **push_frame 之前**
        # （即本函数内），否则 ``USE_ON_USE`` 派发时读到的是这张牌自己。
        self._note_play_phase_card(card, source)
        # jie-yijiang-2014-mobile 票 01【定品】：本回合"使用过的牌"的座位事实（用户 Q2 签）。
        # 与上一条同一个入口、同一时机；它**不看**本阶段，作用域由回合末复位给出。
        self._note_turn_card(card, source)
        # SP武将组5 潘濬【观微】：本回合"使用过的牌"的**花色**（逐次记，含无花色档；
        # 用户 2026-11 签 Q10 = 引擎侧记录）。打出不算（走 play_card，不经过本入口）。
        self._note_turn_card_suit(card, source)
        # SP武将组5 刘琦【屯江】（sp5-pangtong-liuqi 票 05；用户 2026-11-12 签 Q6 = 引擎侧）：
        # 「你于本回合的出牌阶段内使用牌指定过其他角色为目标」= 一条**回合作用域**的座位
        # 事实。三个限定缺一不可：使用者是当前回合角色（别人的回合里被借刀一类不算
        # "本回合的出牌阶段"）、阶段是出牌阶段（判定 / 摸牌阶段的技能使用不算）、目标里
        # 有**别的**座位（只指定自己 / 无目标不算）。打出走 ``play_card``、不经过本入口。
        if (
            self.state.turn_seat == source
            and self.state.phase is Phase.PLAY
            and any(seat != source for seat in targets)
        ):
            self.state.player(source).designated_other_this_turn = True
        deal_bonus = 0
        wine_stacks = self.state.player(source).wine_stacks
        if is_slash(behavior) and (wine_stacks or self.state.player(source).wine_active):
            # 兼容：旧构造 / 旧入口直接写 ``wine_active=True`` 而没写口数 ⇒ 按一口读。
            deal_bonus = WINE_DAMAGE_BONUS * max(1, wine_stacks)
        data: dict[str, Any] = {
            "card": card,
            "source": source,
            "targets": (
                tuple(targets)
                if behavior.preserve_target_order
                else order_targets(self.state, tuple(targets))
            ),
            "use_timing": use_timing,
            "from_hand": _card_from_hand(self.state, source, card),
        }
        if deal_bonus:
            data["deal_bonus"] = deal_bonus
        # 【愁醴】的解锁（mo-caozhi 票 01 / FW03；用户裁定 D5）：使用者**实际使用**了一张
        # 同花色的**锦囊**（含延时 / 花色匹配的转化产物，花色以**产物**为准）⇒ 解除他名下
        # 该花色的全部锁。使用与打出的分界由入口决定：本方法只服务"使用"（打出走
        # ``play_card``），故纯打出、他人使用、无花色的产物都不解锁。**不重置次数**。
        if (
            card_category(self.state.pack_id, card.type) is Category.TRICK
            and card.suit is not None
            and self.state.player(source).chouli_locks
        ):
            self.unlock_chouli_suit(source, card.suit)
        if designations:
            data["designations"] = tuple(designations)
        if cancel_target is not None:
            data["cancel_target"] = cancel_target
        if response_suits is not None:
            # feng-guanyu 票 04：这一次使用的响应牌面收窄（缺省不落键 ⇒ 既有帧载荷逐键不变）。
            # 随 ``steps.use_push_resolve`` 的 ``dict(frame.data)`` 继承进 RESOLVE 帧，
            # 响应窗口因此只读承载帧、不必沿栈找 USE 帧。
            data[RESPONSE_SUITS_KEY] = tuple(response_suits)
        frame = self.push_frame(
            FrameKind.USE,
            data,
            timing=use_timing if use_timing is not None else Timing.USE_CHOOSE_TARGET,
        )
        # chain-death-voices 票 03：卡牌事实锚在**刚压上的 USE 帧记录**上（必须在
        # `set_wine_active` 之前——那条会再发一条记录、锚点就漂到它上面去了）。
        # mo-caozhi 票 01 / §3.4：魔曹植本人用【愁醴】⇒ 播专属台词、**不播**通用卡牌语音
        # （别的角色用它时照旧按【酒】的声音，故 `voice` 只在本人这一档置假）。
        chouli_owner = card.type == _CHOULI_TYPE and self._is_mo_caozhi(source)
        if chouli_owner:
            self._note_chouli_voice(source)
        self.note_card_use(seat=source, card=card, frame=frame, voice=not chouli_owner)
        # shan-shenzhaoyun 票 01（spec D1 / §2.1）：这次使用的完整事实进记录流。位置与
        # `note_card_use` 同一处、且在它**之后**：来源牌此刻还没被搬走（`from_zone` 才是
        # 出手前的区），本条记录也正好紧邻 USE 帧的 push 记录（`seq = push.seq + 1`）。
        self.emit_delta(
            self._card_event_delta(card, seat=source, mode="USE"),
            frame_id=frame.frame_id,
            depth=self.stack.depth,
        )
        # 框架票 03：整局「使用 / 打出牌张数」的座位事实（骆统【勤政】的 X）。
        # 与 `play_card` 是**互斥的两入口**，故一次动作恰好 +1；多源转化 / 纯虚拟都是
        # 一次 `start_use` ⇒ 也只 +1（用户 2026-11-14 签 Q5）。不发 delta、不进投影。
        self.state.player(source).used_or_played_ever += 1
        # huangfusong 票 03：整肃（擂进 / 变阵）记一次**出牌阶段的使用**。只在有任务时动作
        # （没有皇甫嵩的对局 direct-return ⇒ 零开销、零记录）。
        self._note_zhengsu_use(source, card)
        if deal_bonus:
            self.set_wine_active(frame, source, False)
        return frame

    def current_target(self, frame: Frame) -> int:
        """C 段的**当前目标**：``targets[cursor]``；空目标（响应牌）退回使用者。"""
        targets = tuple(frame.data.get("targets", ()))
        if not targets:
            return frame.data["source"]
        return targets[frame.data.get("cursor", 0)]

    def play_card(self, card: CardRef, *, source: int, timing: Timing) -> Frame:
        """开始一次**打出**：压入 PLAY 帧（L6 两个时机），**不占使用次数**（票 19 §2）。

        M6 票 03：打出也是【克己】的判据之一（"使用**或打出**过【杀】"），故这里同样记
        座位级事实；判据与 ``start_use`` 共用 :meth:`_note_play_phase_slash`。
        """
        self._note_play_phase_slash(card, source)
        frame = self.push_frame(
            FrameKind.PLAY,
            {
                "card": card,
                "source": source,
                "targets": (),
                "from_hand": _card_from_hand(self.state, source, card),
            },
            timing=timing,
        )
        # chain-death-voices 票 03：打出与使用是**互斥的两个入口**，各记一条（锚在 PLAY 帧上）。
        self.note_card_use(seat=source, card=card, frame=frame)
        # shan-shenzhaoyun 票 01：打出同样是"一次牌事件"，`mode` 取入口名（不复用 USE）。
        self.emit_delta(
            self._card_event_delta(card, seat=source, mode="PLAY"),
            frame_id=frame.frame_id,
            depth=self.stack.depth,
        )
        # 框架票 03：打出算 1 张（与 `start_use` 同一格计数、同一姿态）。
        self.state.player(source).used_or_played_ever += 1
        return frame

    def start_skill(self, action: ActivateSkill, *, source: int) -> Frame:
        """发动一个**主动技**：压入 SKILL 帧（票 04）。

        载荷（``picks`` / ``choices``）由候选构造时付清、原样带进帧；效果主体住技能层，
        由 SKILL 帧的唯一步骤按 ``skill_id`` 查表通用派发（``sgs.skills.activate_skill``）
        ——引擎不认识任何具体技能 id。``use_timing`` 取 ``PHASE_PLAY_IDLE``，使技能开的
        使用 / 伤害 / 回复子帧在记录流里读得出"从出牌阶段空闲时间点来"。
        """
        return self.push_frame(
            FrameKind.SKILL,
            self._skill_payload(action, source),
            timing=Timing.PHASE_PLAY_IDLE,
        )

    def start_reforge(self, action: Reforge, *, source: int) -> Frame:
        """发动重铸：压一个 **MOVE 帧**跑"弃置 → 摸一张"（M5-03 / 决策 D6）。

        重铸不是使用，故不建 USE / RESOLVE 帧（不算使用锦囊、不进 use count、不开无懈窗口）。
        MOVE 帧只做两件帧内的事：``reason = REFORGE`` 的移动（会派发「失去牌后」，钩子可
        提问并暂停）与随后的摸一张——两步走保证重铸自己的摸牌排在「失去牌后」之后。
        """
        return self.push_frame(
            FrameKind.MOVE,
            {
                "source": source,
                "targets": (),
                "card": action.card,
                "use_timing": Timing.PHASE_PLAY_IDLE,
            },
            timing=Timing.PHASE_PLAY_IDLE,
        )

    def _skill_payload(self, action: ActivateSkill, source: int) -> dict[str, Any]:
        """SKILL 帧的载荷；结构化复合动作额外带 ``activation``（W4-1）。

        ``picks`` / ``choices`` 在结构化入口里是**实体牌 id / 座位文本**（不是面内位置），
        故不能沿用"载荷原样进帧"的旧读法：这里把它们放进 ``activation``，由
        :func:`sgs.skills.flow.run_flow` 摊回逐步答案；普通骨架候选的载荷形状一字不改。
        """
        data: dict[str, Any] = {
            "source": source,
            "targets": (),
            "skill_id": action.skill_id,
            "picks": tuple(action.picks),
            "choices": tuple(action.choices),
            "use_timing": Timing.PHASE_PLAY_IDLE,
        }
        activation = self._take_structured_activation(action)
        if activation is not None:
            # 归属随载荷一起走（W4-fix-2 的跨技能泄漏修复：见 `flow._activation_belongs`）。
            data["activation"] = _activation_payload(
                activation, action.skill_id, None, state=self.state, owner=source
            )
        return data

    def _take_structured_activation(
        self, action: ActivateSkill
    ) -> dict[str, tuple[Any, ...]] | None:
        """若 ``action`` 是**经校验器接受**的复合动作，取走它的载荷（并清掉引擎标记）。

        两个消费点（主动技的 ``_skill_payload`` 与被动技的 ``ask_skill_activation``）共用
        这一处，免得"实体牌 id / 座位"的读法各写一遍。标记按**对象身份**认领：骨架候选
        永远不是同一个对象，故不会误把普通候选当成复合动作。
        """
        if self._structured_activation is not action:
            return None
        self._structured_activation = None
        return {"picks": tuple(action.picks), "choices": tuple(action.choices)}

    def recover_from_peach(
        self, frame: Frame, card: CardRef, *, asker: int, dying: int
    ) -> None:
        """有人在濒死窗口出【桃】：把**回复结算插在濒死之下**，再走【桃】自己的使用链。

        官方 4.17："每回复 1 点体力即检查"。所以回复（内含体力写入）必须先于
        "【桃】的使用结算结束"发生——于是先压 ``RECOVER`` 帧、再把这次使用挂在它上面
        （票 21 第 3 条"回复结算插入在濒死之下，完成后回到被中断的原结算继续"）；
        反之若先走使用链、出栈后再写体力，濒死判定就会读到过期的体力。

        使用帧里的【桃】**不再**走"生效后"的效果列表：这次回复由本方法显式建立
        （否则行为表会再压一个回复帧，同一次回复被写两遍）。压栈那一步的
        ``return_to`` 标签是 ``NEAR_DEATH_AT``，记录流里因此读得出"这次使用是求桃窗口开的"，
        效果层也据此辨认出"这张牌的效果已在此落地"。
        """
        self.push_frame(
            FrameKind.RECOVER,
            {
                "source": asker,
                "targets": (dying,),
                "card": card,
                "amount": 1,
            },
            timing=Timing.RECOVER_VALUE,
        )
        self.start_use(
            card,
            source=asker,
            targets=(dying,),
            use_timing=Timing.NEAR_DEATH_AT,
            # 濒死自救的【酒】**不记账**（无次数限制、也不占用出牌阶段那一次）：用户
            # 2026-11-02 裁定。求桃窗口里唯一声明 ``near_death_self_only`` 的牌就是【酒】，
            # 故这里读行为表而不是写死牌名；【桃】本来无次数上限，记账与否等价。
            counts=not behavior_for(card).target_rule.near_death_self_only,
        )

    def move_used_card_to_processing(self, frame: Frame) -> Control:
        """手牌 → 处理区（``reason = USE``）：在 L4.1 / L4.2 之间（票 07 §3）。

        虚拟牌不落区域（票 12 §Q21）：纯虚拟牌（八阵的【闪】）无事发生；**转化牌**
        （丈八蛇矛的【杀】）把它的**来源实体牌**走同一条路径（手牌 → 处理区），
        故牌守恒对转化路径仍然成立。

        **借来的手牌**（bingshi-shi-lusu 票 02）：这张牌此刻在**别的座位**的手牌区里
        （附随技能开口，:func:`~sgs.effects.borrowed_hand_cards`）⇒ 搬牌的 ``owner`` =
        **来源座位**、``actor`` = 使用者（票面 §3.3）。来源座位因此照常收到"失去牌后"
        （``_loss_sources`` 本来就按 ``from_zone.seat`` 判，不读 ``owner``），使用者的
        "使用 / 打出牌后"也照常触发（USE / PLAY 帧的 ``source`` 是他）。
        ``from_zone`` / ``from_hand`` 不加特判：前者由 ``locate`` 定格（来源的手牌区）、
        后者读 ``state.player(使用者).hand``（借来的牌不在里面 ⇒ ``False``）。
        """
        card = frame.data["card"]
        if card.is_virtual:
            return self._move_virtual_sources(frame, to_zone=ZoneRef(Zone.PROCESSING))
        source = int(frame.data["source"])
        owner = self._used_card_owner(frame, card)
        return self.move_in_frame(
            frame,
            (card,),
            to_zone=ZoneRef(Zone.PROCESSING),
            reason=MoveReason.USE,
            owner=owner,
            # 只有借来的牌（owner ≠ 使用者）才显式写操使者：其余牌沿用"没有 actor"的既有
            # 帧载荷（不借来的对局逐字节不变——timing 记录的 `actor` 那一格不会凭空长出来）。
            actor=source if owner != source else None,
        )

    def _used_card_owner(self, frame: Frame, card: CardRef) -> int:
        """这次使用 / 打出搬牌时这张牌的**归属座位**（bingshi-shi-lusu 票 02）。

        判据只有一条：牌此刻在**别的座位的手牌区**里 ⇒ 归属 = 那个座位（借来的手牌）。
        其余来源（自己的手牌 / 手牌等价区 / 牌堆顶 / 装备区 / 判定区）一律归**使用者**，
        与加本票之前逐字节相同——"手牌等价区的主技能持有者可能不是宿主座位"那一档
        因此不受影响（它今天的 ``owner`` 也写在 ``from_zone`` 里）。

        **快速路** ``state.attached_skills`` 空 ⇒ 直接答使用者、不做 ``locate``：借来的手牌
        只可能由附随技能开口（01 的记录），而 :meth:`move_used_card_to_processing` 挂在
        **每一次**使用 / 打出的搬牌上——全量档 fuzz 里给每张牌多一次 ``locate`` 扫描不值当。
        """
        source = int(frame.data["source"])
        if card.is_virtual or not self.state.attached_skills:
            return source
        from_zone = locate(self.state, card.card_id)
        if from_zone.zone is Zone.HAND and from_zone.seat is not None:
            if int(from_zone.seat) != source:
                return int(from_zone.seat)
        return source

    def move_processing_card_to_discard(self, frame: Frame) -> Control:
        """处理区 → 弃牌堆（``reason = USE``）：L5.6"使用结算结束后"（票 07 §3）。

        **只在牌仍留在处理区时才搬**：结算期间它可以被别人的技能拿去（【奸雄】把造成伤害的
        那张【杀】搬进曹操手里），那时它已经不在处理区，本次收尾就无事可做。少了这条守卫，
        ``move_card`` 会照着"牌现在在哪"把它从**曹操手里**再搬进弃牌堆——技能发动了、牌却没了
        （本轮报障）。判定路径的同名守卫见 :meth:`_finish_judge_round` 与 :meth:`discard_judge_card`。

        **返回值必须透传**（``CODING_STANDARDS.md`` §3.1）：最终落点的搬牌会内联派发
        ``MOVE_AFTER``，钩子提问就挂起；调用方（``steps.use_after_end``）拿到 ``"stay"`` 后
        必须先让出、不能在子帧排队时接着关操作。``_move_virtual_sources`` 自己也是
        "让出 = 返回 ``'stay'``"（它的分组搬牌与操作派发都可能挂起）。
        """
        card = frame.data["card"]
        if card.is_virtual:
            return self._move_virtual_sources(frame, to_zone=ZoneRef(Zone.DISCARD))
        if card.card_id not in self.state.processing:
            return None
        if self._chouli_returns_to_hand(frame, card):
            # 【愁醴】的回手（mo-caozhi 票 01 / FW03；用户裁定 D4）：从**真实手牌**使用、
            # 结算后实体仍在处理区 ⇒ 直接回使用者手牌并加锁，**不经过弃牌堆**（故不触发
            # "进入弃牌堆"的任何判据，舞台也不该演成先弃再拿）。
            #
            # 锁**先落再搬**：回手会派发 `MOVE_AFTER`（获得牌后）一类钩子，那时锁必须已经
            # 生效（T16）。而"搬不动"的那一档（座位已阵亡 / 目的地拒收）必须先判掉，
            # 否则会留一把幽灵锁——`_refuse_grant_zone` 与 `move_in_frame` 的第一句同源。
            hand_zone = ZoneRef(Zone.HAND, int(frame.data["source"]))
            if not self._refuse_grant_zone(hand_zone):
                self.lock_chouli(int(frame.data["source"]), int(card.card_id))
                return self.move_in_frame(
                    frame,
                    (card,),
                    to_zone=hand_zone,
                    reason=MoveReason.PUT,
                    owner=frame.data["source"],
                )
        return self.move_in_frame(
            frame,
            (card,),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.USE,
            owner=frame.data["source"],
        )

    def _move_virtual_sources(self, frame: Frame, *, to_zone: ZoneRef) -> Control:
        """把转化牌的来源实体牌从当前位置搬到 ``to_zone``（虚拟牌自己不动）。

        **逐来源区各一条 ``card_move``**（feng-simayi 票 01 报障修复）：来源实体牌可以**跨区**
        ——丈八蛇矛的两张来源可以是"一张手牌 + 一张牌堆顶（【鹰视】如手牌般使用）"、星甘宁的
        手牌等价区同理。:func:`~sgs.effects.move_card` 只认**同一个**来源区域（
        ``一次 move_card 只能有一个来源区域``），故这里先把来源按**当前所在区**分组
        （顺序 = 来源牌序里首次出现的先后，确定性），再逐组搬。

        重入按"定格的分组 + 游标"续搬（:data:`_VIRTUAL_SOURCE_MOVES`，**按目的地**各记一份），
        与主公弃牌（:data:`_LORD_PENALTY_GROUPS`）同一姿态：搬牌接缝与本步的派发都可能让出
        （钩子提问 ⇒ 本步返回 ``"stay"``、应答后整步重入），已经搬完的组不能再来一遍；
        **尚未前进的那一组**由 :data:`_OPERATION_CURSOR` 的操作游标挡掉。同区来源（绝大多数技能）
        仍然只有**一组** ⇒ 记录流逐字节不变。

        **跨区的来源 = 一个操作**（票 03）：这些分组移动全部登记进同一条操作，
        ``MOVE_AFTER`` 在**全部来源落地之后只派发一次**（载荷的 ``operation.moves`` 带全部
        分组；票 03 之前是每组各派发一次）。
        """
        sources = tuple(getattr(frame.data["card"], "virtual_sources", ()))
        if not sources:
            return None
        # 一次使用会按**目的地**进本方法不止一次（来源 → 处理区，之后处理区 → 弃牌堆），
        # 故冻结的分组与游标按目的地分开记，否则第二次进来会被上一轮的游标挡掉。
        moves = frame.data.get(_VIRTUAL_SOURCE_MOVES)
        if moves is None:
            moves = {}
            frame.data[_VIRTUAL_SOURCE_MOVES] = moves
        entry = moves.get((to_zone.zone.value, to_zone.seat))
        if entry is None:
            found: list[tuple[ZoneRef, list[int]]] = []
            for card_id in sources:
                source_ref = locate(self.state, int(card_id))
                for known_ref, ids in found:
                    if known_ref == source_ref:
                        ids.append(int(card_id))
                        break
                else:
                    found.append((source_ref, [int(card_id)]))
            entry = [[(source_ref, tuple(ids)) for source_ref, ids in found], 0]
            moves[(to_zone.zone.value, to_zone.seat)] = entry
        groups, moved = entry[0], int(entry[1])
        # 跨区的来源全部登记进**同一条操作**（票 03）：判据 / 载荷读整条操作，派发一次。
        self.begin_operation(None, None, frame=frame)
        while moved < len(groups):
            _source_ref, card_ids = groups[moved]
            control = self.move_in_frame(
                frame,
                self.state.refs(card_ids),
                to_zone=to_zone,
                reason=MoveReason.USE,
                owner=frame.data["source"],
            )
            if control == "stay":
                return "stay"
            moved += 1
            entry[1] = moved
        return self.end_operation(frame=frame)

    def move_used_card_to_judge_zone(self, frame: Frame) -> Control:
        """处理区 → 目标座位的判定区（``reason = PUT``、归属 = 使用者）。

        延时锦囊"使用当时"的落点（票 10 §7）：L4 走完就把实体牌置入目标判定区，
        L5 推迟到目标自己的判定阶段。

        **转化延时锦囊**（【国色】的方块牌当【乐不思蜀】）：判定区只装实体牌，故置入的是
        **来源实体牌**，并在 :attr:`~sgs.state.GameState.virtual_judge` 记下"它其实代表哪张
        虚拟牌"；判定阶段据此按虚拟牌结算。纯虚拟牌（无来源）置入判定区没有实体可放，跳过。

        返回值必须透传（``CODING_STANDARDS.md`` §3.1）：这一步之后 ``use_after_end`` 还要
        ``end_operation``，落点搬牌的挂起（钩子提问 / 操作派发）必须先让出。
        """
        card = frame.data["card"]
        target = frame.data["targets"][0]
        if card.is_virtual:
            sources = tuple(getattr(card, "virtual_sources", ()))
            if len(sources) != 1:
                return None  # 纯虚拟牌 / 多源转化：标准版没有这样的延时锦囊生产者
            control = self.move_in_frame(
                frame,
                self.state.refs(sources),
                to_zone=ZoneRef(Zone.JUDGE, target),
                reason=MoveReason.PUT,
                owner=frame.data["source"],
            )
            if control == "stay":
                return "stay"
            self.state.virtual_judge[sources[0]] = card
            return None
        return self.move_in_frame(
            frame,
            (card,),
            to_zone=ZoneRef(Zone.JUDGE, target),
            reason=MoveReason.PUT,
            owner=frame.data["source"],
        )

    def move_used_card_to_equip_zone(self, frame: Frame) -> Control:
        """处理区 → 装备区（``reason = PUT``）；同槽已有牌则先被"顶替"出去。

        替换 = **顶替**（票 12 §Q3）：新牌 ``PUT`` 入槽、旧牌 ``LOSE`` 入弃牌堆
        （**不算弃置**，故 M3 的【枭姬】/【旋风】类"失去装备"仍能被触发）。一般"置入"
        撞已占槽位由 :func:`~sgs.effects.move_card` 的编程错误兜底直接抛，只有"使用装备牌"
        这条路径能替换，故两条移动的次序必须是**先旧后新**——先 ``PUT`` 新牌会立刻撞上
        那条兜底（"先新后旧"是票 12 §Q3 自己撤销掉的提案）。

        **返回 ``"stay"`` = 这次调用让出了**：来源是这条操作的 ``MOVE_AFTER`` 派发（钩子
        提问 / 压子帧，例如顶替白银狮子 ⇒ 失去装备后的 ``RECOVER``），或搬牌前的事件帧
        接缝。调用方必须原样透传，子帧才会先于后续步骤结算。票 03 之后两条移动已经**同时
        落地**、派发在它们之后：不再存在"旧装备的失去后夹在新装备入槽之前"这一幕（那正是
        spec §5 登记要改掉的旧行为）。

        **同槽扫描落帧私有游标，且写在搬牌之前**（``CODING_STANDARDS.md`` §3.1）：续跑会
        重入本方法，没有游标就会重扫一遍"同槽已有牌"——若那时新牌已经入了槽，扫到的就是
        **玩家刚装上的那张**，于是把这次顶替又做一遍（旧牌进弃牌堆两次、新牌跟着离场）。

        **顶替 = 一个操作里的两条移动**（票 03 / spec D5）：旧牌 ``LOSE`` → 弃牌堆 + 新牌
        ``PUT`` → 装备区登记进**同一条**操作，``MOVE_AFTER`` **只派发一次**（票 03 之前是
        每条移动各派发一次）。物理次序仍是**先旧后新**（先 ``PUT`` 新牌会立刻撞上"同槽
        已占"的编程错误兜底），故记录流里两条 ``card_move`` 的先后一字不改；变的只是
        "旧装备的失去后"与"新装备的置入"现在**同一次派发**（同一张选先面，见票 04 的
        "一次失去 2 张"与【枭姬】的逐张触发）。
        """
        card = frame.data["card"]
        seat = frame.data["source"]
        if card.is_virtual:  # 虚拟装备不是牌（票 07 §6）：装备区只放实体牌
            return None
        player = self.state.player(seat)
        if not player.alive:
            # **使用者在这次使用里阵亡**（jie-yijiang-2014-wuyi-caozhen 票 03 的 fuzz 撞到：
            # 界曹真【司敌】② 在 B5「取消之 + 对其造成 1 点伤害」可以当场打死**使用装备牌的
            # 那个角色**）⇒ 死人没有装备区可入，这张牌按"最终去向 = 弃牌堆"处理。
            # 阵亡清点是**死亡那一刻**做的，那时这张牌还在处理区，不在任何区里，
            # 故不补这一刀它会一直留在死者的装备区（fuzz 的活状态不变量当场判红）。
            return self.move_in_frame(
                frame,
                (card,),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.PUT,
                owner=seat,
            )
        # 一个操作两条移动（票 03）：旧装备的 LOSE 与新装备的 PUT 同属这次"置入装备区"。
        self.begin_operation(None, None, frame=frame)
        if frame.data.get(_EQUIP_SLOT_SCANNED) != card.card_id:
            # 同槽扫描的游标在**压帧之前**落位（§3.1）：这次扫描只做一次，续跑只补搬还没搬完的步。
            frame.data[_EQUIP_SLOT_SCANNED] = card.card_id
            for card_id in list(self.state.player(seat).equip):
                if self.state.card(card_id).slot is card.slot:
                    if (
                        self.move_in_frame(
                            frame,
                            (self.state.card(card_id),),
                            to_zone=ZoneRef(Zone.DISCARD),
                            reason=MoveReason.LOSE,
                            owner=seat,
                        )
                        == "stay"
                    ):
                        return "stay"
        control = self.move_in_frame(
            frame,
            (card,),
            to_zone=ZoneRef(Zone.EQUIP, seat),
            reason=MoveReason.PUT,
            owner=seat,
        )
        if control == "stay":
            return "stay"
        return self.end_operation(frame=frame)

    def put_equipment_card(
        self, frame: Frame, *, holder: int, card: CardRef, actor: int
    ) -> Control:
        """把一张**装备牌**置入 ``holder`` 的装备区（M6 票 17 的界【结姻】）。

        **不替换**：目标同槽已有牌 ⇒ 这是非法调用（牌面写的是"**置入**"，与"使用装备牌"
        同一条口径，空槽才放得下）。合法候选由技能侧的选择面保证
        （`_jie_jieyin_equipment_cards` 只留空槽那张），故这里用断言守住不变量，而不是
        静默顶替——用户裁定：不能替换已有装备，同槽已有牌就是"非法选项"（票 23）。

        来源可以是**手牌，也可以是发动者自己的装备区**（"一张装备牌"含装备区，票 23）；
        归属 / 接收者是 ``holder``——牌面写的是"置入**其**装备区"，跨座位的置入因此走既有的
        移动原因。

        返回 ``"stay"`` = 这次移动内联派发了"失去牌后"并挂起（发动者自己的【枭姬】），
        调用方原样透传；重入时 :meth:`move_in_frame` 的帧内幂等守卫认得出这次移动已经搬完。
        """
        if card.card_id in self.state.player(holder).equip:
            # **幂等**：这次置入已经搬完，只因内联派发（发动者自己的【枭姬】）挂起而重入 —
            # 目标槽位现在当然"已被占"，那是本函数刚刚放进去的那张牌。
            return None
        if card.slot is not None and zone_sealed(
            self.state.player(holder), card.slot.value
        ):
            # 废除区域（lei-batch 票 02）：目标槽位 / 整个装备区被封印 ⇒ 置入不发动。
            return None
        occupied = [
            card_id
            for card_id in self.state.player(holder).equip
            if self.state.card(card_id).slot is card.slot
        ]
        assert not occupied, (
            f"置入装备区不能替换已有装备：座位 {holder} 的 {card.slot} 槽已有 {occupied}"
        )
        return self.move_in_frame(
            frame,
            (card,),
            to_zone=ZoneRef(Zone.EQUIP, holder),
            reason=MoveReason.PUT,
            owner=holder,
            actor=actor,
        )

    # -- 打出帧（票 27）：手牌 → 处理区 → 弃牌堆 --------------------------------

    def move_played_card_to_processing(self, frame: Frame) -> None:
        """打出：手牌 → 处理区（``reason = USE``）——L6 的第一段移动（转化牌同姿态）。"""
        card = frame.data["card"]
        if card.is_virtual:
            return self._move_virtual_sources(frame, to_zone=ZoneRef(Zone.PROCESSING))
        return self.move_in_frame(
            frame,
            (card,),
            to_zone=ZoneRef(Zone.PROCESSING),
            reason=MoveReason.USE,
            owner=frame.data["source"],
        )

    def move_played_card_to_discard(self, frame: Frame) -> None:
        """打出：处理区 → 弃牌堆（``reason = USE``）——打出没有使用结算。"""
        card = frame.data["card"]
        if card.is_virtual:
            self._move_virtual_sources(frame, to_zone=ZoneRef(Zone.DISCARD))
            return
        if card.card_id not in self.state.processing:
            return
        self.move_in_frame(
            frame,
            (card,),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.USE,
            owner=frame.data["source"],
        )

    # -- 票 27 的效果面：移动 / 摸牌 / 选择面 / 响应窗口 -------------------------

    def emit_frame_delta(self, frame: Frame, delta: Any) -> None:
        """效果回调的公共记录口：把一条纯 delta 挂到当前帧上。"""
        self.emit_delta(delta, frame_id=frame.frame_id, depth=self.stack.depth)

    def draw_for_hand(self, frame: Frame, seat: int, n: int) -> bool | str:
        """给 ``seat`` 摸 ``n`` 张（沿用 ``shuffle`` 子流）；短摸 ⇒ 平局并终止。

        与摸牌阶段 / 奖惩摸牌同口径（票 14）：重洗只发一条 ``deck_shuffle``；
        返回 ``False`` 表示两堆皆空、已判平局。

        **摸牌也算「获得牌」（票 24 的 Q1）之后，摸牌会内联派发"获得牌后"的钩子并可能挂起**
        （【清俭】在别人的回合里摸牌、或自己在出牌阶段摸牌）。挂起时本方法返回 ``"stay"``
        —— 调用方**必须**把它原样返回（像 :func:`_lianying` 那样带游标续跑），否则引擎会
        在带待答询问的状态下继续搬牌，那条应答随后被下一个询问错配（随机局 seed=663 复现：
        连营逐座摸牌里触发清俭，答复被出牌阶段的询问吃掉，最终按主动技发动报错）。
        """
        drawn = draw_from_deck(self.state, n, self._shuffle)
        if drawn.shuffle is not None:
            self.emit_frame_delta(frame, drawn.shuffle)
        if drawn.cards:
            control = self.move_in_frame(
                frame,
                drawn.cards,
                to_zone=ZoneRef(Zone.HAND, seat),
                reason=MoveReason.DRAW,
                owner=seat,
                actor=seat,
            )
            if control == "stay":
                return "stay"
        if len(drawn.cards) < n:
            self.check_game_end(draw_reason="both_decks_empty")
            self.finish()
            return False
        return True

    def system_shuffle(self, frame: Frame | None = None) -> None:
        """规则书意义的「洗牌」：弃牌堆并入牌堆，再把整副牌堆洗混。

        正朔的「洗牌」走这里。与 :meth:`draw_for_hand` 的自动重洗不同：那是"摸牌途中牌堆
        不够"的补足，只把弃牌堆洗后接到牌堆尾；这里是**整副牌堆**的一次置换。

        - 弃牌堆全部并入牌堆（装备区 / 判定区 / 手牌 / 处理区不碰），弃牌堆清空；
        - 只消耗一次 ``shuffle`` 子流，落**一条** ``deck_shuffle``（``cards`` = 洗后自顶向下
          的整副牌堆，``from_zone = None``，``to_zone = deck``）；不落 ``card_move``，也不派发
          ``MOVE_AFTER``；
        - 牌堆与弃牌堆都空 ⇒ 零变化、零记录、不消耗随机位（:func:`sgs.effects.system_shuffle`
          返回 ``None``）。

        ``frame`` 给定时记录挂在它上面；缺省 = 帧外（无帧哨兵 ``frame_id = 0``）。
        """
        delta = _system_shuffle_cards(self.state, self._shuffle)
        if delta is None:
            return
        if frame is not None:
            self.emit_frame_delta(frame, delta)
        else:
            self.emit_delta(delta, depth=self.stack.depth)

    def draw_open(self, frame: Frame, n: int, *, owner: int | None) -> tuple[CardRef, ...]:
        """亮出牌堆顶 ``n`` 张到处理区（【五谷丰登】/【荐言】的执行动作）。

        与摸牌同一套洗牌口径（沿用 ``shuffle`` 子流、两堆不足时 :func:`draw_from_deck`
        会把弃牌堆洗混补足、只记一条既有的 ``deck_shuffle``）。**本方法不判平局**：
        短牌由调用方经 :meth:`need_open_cards` 收口（R3 / 用户 2026-11-29 裁定）。
        """
        drawn = draw_from_deck(self.state, n, self._shuffle)
        if drawn.shuffle is not None:
            self.emit_frame_delta(frame, drawn.shuffle)
        if drawn.cards:
            self.move_in_frame(
                frame,
                drawn.cards,
                to_zone=ZoneRef(Zone.PROCESSING),
                reason=MoveReason.PUT,
                owner=owner,
                actor=owner,
            )
        return drawn.cards

    def need_open_cards(
        self, frame: Frame, n: int, *, owner: int | None
    ) -> tuple[CardRef, ...] | None:
        """**亮出**牌堆顶 ``n`` 张到处理区；两堆合计不足 ⇒ 平局并终止，返回 ``None``（R3）。

        与 :meth:`need_deck_cards` 同一条判定（共用
        :meth:`_end_in_a_draw_when_the_deck_runs_short`），差别只在"观"与"亮"：本入口
        把牌搬进处理区（公开事实），平局后 ``finish`` 的收尾会把它们一并置入弃牌堆。
        【五谷丰登】/【荐言】的短牌由此判 ``both_decks_empty``，调用方拿到 ``None`` 后
        不再取牌 / 不再发询问。
        """
        cards = self.draw_open(frame, n, owner=owner)
        if len(cards) < n:
            self._end_in_a_draw_when_the_deck_runs_short()
            return None
        return cards

    def take_named_card_from_deck(
        self,
        frame: Frame | None,
        *,
        names: Collection[str],
        suits: Collection[str] = (),
        to_seat: int,
    ) -> CardRef | None:
        """按**牌名集合**（可再按**花色**收窄）从牌堆取一张到 ``to_seat`` 的手牌（框架票 03；
        骆统【勤政】/ 谋田豫【扬师】；花色维度 = 星甘宁票 01b）。

        候选 = ``state.deck`` 里**牌面名**（``CardRef.name``）落在 ``names`` 里的那些牌，
        按**牌堆顺序**排定；抽哪一张由专用子流
        :data:`~sgs.engine.rng.DECK_SEARCH_SUBSTREAM` 的 ``randbelow(len(候选))`` 决定
        （用户 2026-11-14 签 Q4 = **均匀随机**：观星 / 五谷之后玩家**不能**靠已知牌堆顶
        把想要的牌钉给自己）。候选按牌堆序排是确定性要求——牌名集合的迭代序不能进随机序列。

        ``suits`` = **花色白名单**（星甘宁票 01b；用户 2026-12-07 签 spec.md §2 Q4A）：
        候选 = 牌名命中 **且**（``suits`` 为空 或 ``card.suit in suits``）。取值是 ``Suit``
        的**值**（``diamond`` / ``heart`` / ``spade`` / ``club``）——与 ``PickCards.suits`` /
        ``Engine.start_use(response_suits=…)`` 同一条口径。空集合 = 不收窄，**逐字节等于**
        加这个形参之前：同一份候选列表、同一牌堆序、同一子流、同一次 ``randbelow``。
        非空 ⇒ 候选集合变小、抽签结果随之改变，这是**规则上的正确**（不是漂移）：不排序、
        不另开子流、不为"保持既有录像"特判（既有两个消费者都不传 ``suits``）。

        **为什么花色筛选落在这一个入口、不让技能层自己写牌堆检索循环**：牌堆的读法只有一处
        ——同一条纪律的既有断言 = ``tests/test_hero_lei.py::
        test_every_watch_the_top_site_refills_or_declares_a_draw``（每个"观看 / 亮出牌堆顶"
        的站点都走引擎入口 ``need_deck_cards`` / ``need_open_cards``，补牌与平局在那一个
        入口里收口，站点不许自己切 ``state.deck``）：候选集合、牌堆序、均匀随机、无候选不耗
        随机位这四条判据都只在这里判一次。技能层多写一份自己的循环，就多一份"要不要洗牌 /
        要不要耗随机位 / 无牌时算不算发生"的漂移面；花色只是候选集合的又一条闸门。

        搬牌**只经** :meth:`move_in_frame`（``reason = PUT``）：
        ``src/sgs/skills/virtual.py`` 记着实测事故——就地 ``move_card`` 不落记录，会让记录流
        重建的牌堆与活状态分叉。``PUT`` 是本仓「获得」的既有口径（``MoveReason.DRAW`` 专给
        **摸牌**，用它会让【展骥】/【清俭】一类"摸牌"判据误触）。

        **无候选 ⇒ 返回 ``None``、不落记录、不消耗随机位**（用户 2026-11-14 签 Q3 =
        「该次不发生」：不洗牌堆、不取弃牌堆、不判平局）。"不消耗随机位"是硬保证：候选为
        空时连子流都不派生，故一条空调用不会平移任何后续取牌——花色收窄到空集时同一条保证
        照旧（有同名、没有该花色 ⇒ 一个字都不动）。

        子流**懒取**（:attr:`_deck_search`）：本局第一次真的取牌时才派生，派生是名字哈希的
        纯函数、不消耗任何既有子流 ⇒ 不调本入口的对局一个随机数都不从这里取（47 条金录像
        逐字节不变）。引擎**不认识**任何具体牌名：``names`` 由调用方（技能）给
        （主干里禁具体技能 id / 装备名，见 ``tests/test_source_discipline.py`` §5）。

        **不幂等**：每调一次就抽一次签、搬一张牌。若这次搬牌内联派发的「获得牌后」钩子
        （【清俭】一类）向玩家提问，挂起与续跑由 :meth:`_flush_pending_move` 接管（返回值
        因此只给牌面事实，与 :meth:`draw_open` 同姿态）；调用方必须把"这次取到了哪张"存进
        帧私有数据、重入时读它而不是再调一次（`CODING_STANDARDS.md` §3；先例 =
        :meth:`draw_hero_cards` 的同一句）。
        """
        pick = self._pick_named_card(self.state.deck, names=names, suits=suits)
        if pick is None:
            return None
        card = self.state.card(pick)
        self.move_in_frame(
            frame,
            (card,),
            to_zone=ZoneRef(Zone.HAND, to_seat),
            reason=MoveReason.PUT,
            owner=to_seat,
            actor=to_seat,
        )
        return card

    def _pick_named_card(
        self,
        pile: Sequence[int],
        *,
        names: Collection[str],
        suits: Collection[str],
    ) -> int | None:
        """在 ``pile``（牌堆 / 弃牌堆，**按本区序**）里均匀随机挑一张牌名命中的牌 id。

        三个公开原语（:meth:`take_named_card_from_deck` /
        :meth:`place_named_card_from_deck` / :meth:`take_named_card_from_discard`）与
        :meth:`request_named_cards` 共用这一步，保证「候选集合 / 牌堆序 / 同一条
        ``deck_search`` 子流 / 无候选不耗随机位」四条判据只有**一处**实现（mo-caozhi 票 01 /
        FW02 的收口；此前三份拷贝各自 5 行，花色形参只在牌堆侧有）。行为逐字节不变：
        候选列表的构造顺序、子流的派生时机、``randbelow`` 的取值都没动。
        """
        candidates = [
            card_id
            for card_id in pile
            if self.state.card(card_id).name in names
            and (not suits or self.state.card(card_id).suit in suits)
        ]
        if not candidates:
            return None
        if self._deck_search is None:
            self._deck_search = deck_search_stream(self._seed)
        return candidates[self._deck_search.randbelow(len(candidates))]

    def place_named_card_from_deck(
        self,
        frame: Frame | None,
        *,
        names: Collection[str],
        suits: Collection[str] = (),
        owner: int,
        skill_id: str,
    ) -> CardRef | None:
        """按**牌名集合**（可再按**花色**收窄）从牌堆取一张，**直接置于武将牌上**
        （mou-gongsunzan 票 01 / 框架票 F1；首个载体 = 谋公孙瓒【义从】①）。

        牌面：「然后你将牌堆中的X张【杀】置于武将牌上」「…X张【闪】…」。它要求的两件事
        分别已经有主，缺的只是**合起来的那一步**：

        - **按牌名从牌堆检索一张** = :meth:`take_named_card_from_deck` 的判据（候选集合 /
          牌堆序 / ``DECK_SEARCH_SUBSTREAM`` 均匀随机 / 无候选不耗随机位）——这里逐条照抄，
          连**同一条** ``_deck_search`` 子流都不另立：两个入口服务的是同一个概念
          （"按牌名检索一个牌堆"），多一条子流只会让同一局的两处检索各自漂移；
        - **落到武将牌上** = :meth:`place_on_hero_card`（区键 / ``places_on_hero_card`` 的
          fail-closed / 失去技能时的清区都归它）。

        **为什么不走"先获得进手牌、再放在武将牌上"两步**：那会把这张牌**短暂变成手牌**——
        `gains_card` 判据（进自己的手牌区）会点亮【清俭】一类"获得牌后"钩子、手牌数 / 手牌
        上限 / 拆顺都会在中间那一刻看见它。牌面写的是"**置于**武将牌上"，从来没有"获得"
        这一步，故两步走是另一条结算链，不是同一个效果的两种写法。

        **为什么不让技能层自己写检索循环**：与 :meth:`take_named_card_from_deck` 同一条
        纪律（候选 / 牌堆序 / 均匀随机 / 无候选不耗随机位四条判据只许有一处）。技能层照抄
        一份 = 多一份"要不要洗牌 / 判不判平局 / 耗不耗随机位"的漂移面。

        **不幂等**：每调一次就抽一次签、搬一张牌（同 :meth:`take_named_card_from_deck`）；
        调用方必须把"这次取到了哪张"写进帧私有数据，重入时读它而不是再调一次。

        搬牌走 :meth:`place_on_hero_card` ⇒ 只记 ``card_move``（``reason = PUT``），
        ``from_zone`` = ``DECK``、``to_zone`` = 武将牌上：``gains_card`` / ``loses_card``
        两条判据对它**都不成立**（既不进手牌、也不从谁的区离开），故不点亮任何"获得 / 失去
        牌后"钩子——与牌面一致。挂起（``place_on_hero_card`` 内联派发的钩子提问）由
        :meth:`_flush_pending_move` 接管，本入口只回牌面事实。
        """
        pick = self._pick_named_card(self.state.deck, names=names, suits=suits)
        if pick is None:
            return None
        card = self.state.card(pick)
        self.place_on_hero_card(
            frame,
            owner=owner,
            skill_id=skill_id,
            holder=owner,
            cards=(card,),
        )
        return card

    def take_named_card_from_discard(
        self,
        frame: Frame | None,
        *,
        names: Collection[str],
        to_seat: int,
    ) -> CardRef | None:
        """按**牌名集合**从**弃牌堆**取一张到 ``to_seat`` 的手牌（群英包【谦逊】③）。

        与 :meth:`take_named_card_from_deck` **同形同纪律**（qunying 票 01；用户 Q15 = B
        「牌堆优先随机、没有才从弃牌堆随机」）：

        - 候选 = 弃牌堆里牌面名落在 ``names`` 里的那些牌，按**弃牌堆序**排定（先弃的在前）；
        - 抽哪一张由**同一条** ``deck_search`` 子流决定（均匀随机）——「按牌名检索一个牌堆」
          是同一个概念，不另立第二条随机子流；该子流懒取，不调这两个入口的对局一个随机数
          都不从这里取（47 条金录像逐字节不变）；
        - 搬牌只经 :meth:`move_in_frame`（``reason = PUT``，与牌堆侧一致："获得"的既有口径）；
        - 无候选 ⇒ ``None``、不落记录、不消耗随机位；**不幂等**（每次调用抽一次签、搬一张牌），
          调用方必须把"取到了哪张"存进帧私有数据。

        **花色维度只由** :meth:`request_named_cards` **用**（本入口的签名一个字不改）：
        弃牌堆侧的花色收窄住在私有 :meth:`_take_named_card_from_discard`，因为那是"请求对象"
        的一条编排判据，不是"按牌名取一张"这个原语的新档位。
        """
        return self._take_named_card_from_discard(
            frame, names=names, suits=(), to_seat=to_seat
        )

    def _take_named_card_from_discard(
        self,
        frame: Frame | None,
        *,
        names: Collection[str],
        suits: Collection[str],
        to_seat: int,
    ) -> CardRef | None:
        """:meth:`take_named_card_from_discard` 的**带花色**变体（私有；FW02 的唯一消费者）。

        公开入口保持旧签名（七个既有调用点与测试替身都不传花色），花色收窄只服务
        :class:`NamedCardRequest`。抽签仍走同一个 :meth:`_pick_named_card`。
        """
        pick = self._pick_named_card(self.state.discard, names=names, suits=suits)
        if pick is None:
            return None
        card = self.state.card(pick)
        self.move_in_frame(
            frame,
            (card,),
            to_zone=ZoneRef(Zone.HAND, to_seat),
            reason=MoveReason.PUT,
            owner=to_seat,
            actor=to_seat,
        )
        return card

    def request_named_cards(
        self, frame: Frame | None, request: NamedCardRequest
    ) -> tuple[CardRef, ...]:
        """按 :class:`NamedCardRequest` 的**区域优先序 / 张数 / 花色 / 接收者**取牌（FW02）。

        一次调用 = **一次请求**：按 ``request.zones`` 的顺序逐区、逐张调既有的两个原语
        （牌堆侧 :meth:`take_named_card_from_deck`，弃牌堆侧
        :meth:`_take_named_card_from_discard`），拿到 ``request.count`` 张就停；先牌堆后
        弃牌堆即"牌堆优先、缺额由弃牌堆补"（用户 Q15 = B 的既有口径，逐字保留）。

        返回**实际成功**的那几张（可能为空元组、**不抛错**：牌不够是合法局面，不是编程错误）。
        实得 < 要求 ⇒ 结束时调一次 :meth:`note_card_shortfall`，即 F1「区域中指定牌不足，
        获取失败」的**唯一**发源地——判据是请求级，不是每区级（两区都空也只一条）。

        两个原语的签名、候选集合、牌堆序、``deck_search`` 子流的抽取次数都**没有变**：
        本方法只是把它们按顺序串起来（改它们为"多张"会动 47 条金录像的随机序）。

        **不幂等**：同一次请求重入会再取一遍。调用方照旧用帧私有游标把"这次取到了哪几张"
        定格（`CODING_STANDARDS.md` §3）；逐张搬牌的「获得牌后」钩子提问由
        :meth:`_flush_pending_move` 接管，与单张原语同一条路径。
        """
        if request.count <= 0 or not request.names:
            return ()
        zones = tuple(request.zones)
        if not zones:
            return ()
        taken: list[CardRef] = []
        for zone in zones:
            while len(taken) < request.count:
                if zone is Zone.DECK:
                    card = self.take_named_card_from_deck(
                        frame,
                        names=request.names,
                        suits=request.suits,
                        to_seat=request.to_seat,
                    )
                elif zone is Zone.DISCARD:
                    card = self._take_named_card_from_discard(
                        frame,
                        names=request.names,
                        suits=request.suits,
                        to_seat=request.to_seat,
                    )
                else:
                    # 只有两个共享区可检索（手牌 / 装备 / 判定区属于座位，"获得"走 move_in_frame）。
                    raise ValueError(f"request_named_cards 不支持从 {zone!r} 检索指定牌")
                if card is None:
                    break
                taken.append(card)
            if len(taken) >= request.count:
                break
        if len(taken) < request.count:
            self.note_card_shortfall(
                seat=request.to_seat,
                wanted=request.count,
                taken=len(taken),
                zones=[str(zone.value) for zone in zones],
            )
        return tuple(taken)

    def random_card_of(
        self,
        seat: int,
        *,
        zones: tuple[Zone, ...] = (Zone.HAND, Zone.EQUIP),
    ) -> int | None:
        """**均匀随机**返回 ``seat`` 在 ``zones`` 里的一张牌 id（shiji-yong-shenmachao 票 04）。

        引擎里"随机挑一张座位上的牌"的唯一入口（首个消费者 = 神马超【霆威】④「随机弃置
        一张牌」）。它**只选不搬**：不提问、不发 delta、不落记录——搬牌由技能侧经
        :meth:`move_in_frame` 完成，故「抽到了哪张」必须由调用方先存进帧私有数据再搬
        （重入不重抽，`CODING_STANDARDS.md` §3 的游标纪律；先例 =
        :meth:`draw_hero_cards`）。

        候选按 **``zones`` 的声明序 + 区内的牌序**排定（确定性要求：选池的构造顺序不能进
        随机序列）。随机源 = 专用子流 :data:`~sgs.engine.rng.RANDOM_DISCARD_SUBSTREAM`，
        **懒取**（:attr:`_random_discard`）：本局第一次真的抽签时才派生 ⇒ 不调本入口的
        对局一个随机数都不从这里取，既有金录像逐字节不变。

        池为空 ⇒ ``None``、**不派生、不消耗随机位**（与
        :meth:`take_named_card_from_deck` 的"无候选零随机位"同一条保证）。
        """
        player = self.state.player(seat)
        candidates: list[int] = []
        for zone in zones:
            if zone is Zone.HAND:
                candidates.extend(player.hand)
            elif zone is Zone.EQUIP:
                candidates.extend(player.equip)
            elif zone is Zone.JUDGE:
                candidates.extend(player.judge)
        if not candidates:
            return None
        if self._random_discard is None:
            self._random_discard = random_discard_stream(self._seed)
        return candidates[self._random_discard.randbelow(len(candidates))]

    def random_skill(self, skill_ids: Sequence[str]) -> str | None:
        """**均匀随机**返回 ``skill_ids`` 里的一个技能 id（feng-simayi 票 01 / 03）。

        引擎里"随机挑一个技能"的唯一入口（首个消费者 = 锋·司马懿【锋藏】②「降级你的一个
        随机技能」）。它**只选不做**：降级由技能侧调 :meth:`downgrade_skill` 完成，故
        「抽到了哪个」必须由调用方先存进帧私有数据再降（重入不重抽，与 :meth:`random_card_of`
        同一条游标纪律）。

        候选序 = 调用方给的顺序（确定性要求：池的构造顺序不能进随机序列）。随机源 =
        专用子流 :data:`~sgs.engine.rng.RANDOM_SKILL_SUBSTREAM`，**懒取**；池空 ⇒ ``None``、
        **不派生、不消耗随机位**。
        """
        items = tuple(str(item) for item in skill_ids)
        if not items:
            return None
        if self._random_skill is None:
            self._random_skill = random_skill_stream(self._seed)
        return items[self._random_skill.randbelow(len(items))]

    def has_zone_cards(self, seat: int) -> bool:
        """``seat`` 的三区里是否至少有一张牌（拆 / 顺的第 0 层前提）。

        **不含**武将牌上的牌（M6 票 10）：那些是"移出游戏的牌"，不是拆 / 顺的处理对象
        （`三国杀详细规则.txt` §十五 15.2 明文）。
        """
        player = self.state.player(seat)
        return bool(player.hand or player.equip or player.judge)

    # -- 武将牌上的牌（M6 票 10；spec D14）----------------------------------

    def place_on_hero_card(
        self,
        frame: Frame | None,
        *,
        owner: int,
        skill_id: str,
        holder: int,
        cards: Sequence[CardRef],
    ) -> Control:
        """把一批牌置于**武将牌上**（唯一写入口；M6 票 10 / spec D14）。

        ``owner`` = 放置技能实例的持有者（这批牌的归属、也是回合末归还的收件人）；
        ``skill_id`` = 放置技能的 id（区键的第二维）；``holder`` = **武将牌的主人**
        （扣在谁身上，可跨座位）。区 = （holder 座位, ``owner:skill_id``），第一次放置时
        建区（同键复用；空区保留——区键是技能身份，牌被清掉后区键不删）。**失去技能**时
        由 :meth:`_drop_hero_zones_of_lost_skill` 清"上"不清"旁"（shan-baozuoci 票 01）。

        **放置类技能必须在代码里登记**（``SkillDef.places_on_hero_card``）：未登记的技能
        走到这里即编程错误（不是静默造区）。搬牌走 :meth:`move_in_frame`，故照常记
        ``card_move``、派发"失去牌后"（【谦逊】把牌放上武将牌**就是**失去手牌，会点亮
        【连营】）。

        空的一批牌 = 无动作、**不建区**（没有牌就没有可归还的东西，也不该留下一个空区
        让"这条技能发动过"被误读）。返回 ``"stay"`` 表示这次移动内联的钩子提问挂起了。
        """
        definition = CATALOG.get(skill_id)
        if definition is None or not definition.places_on_hero_card:
            raise ValueError(
                f"{skill_id!r} 不是登记在案的放置类技能：往武将牌上放牌必须先声明 "
                "SkillDef.places_on_hero_card 并在数据里写三项声明"
            )
        if any(card.is_virtual for card in cards):
            raise ValueError("虚拟牌不落任何区域，不能置于武将牌上")
        if not cards:
            return None
        key = hero_card_zone_key(owner, skill_id)
        player = self.state.player(holder)
        if key not in player.hero_cards:
            player.hero_cards[key] = HeroCardZone(skill_id=skill_id, owner=owner)
        return self.move_in_frame(
            frame,
            tuple(cards),
            to_zone=ZoneRef(Zone.HERO, holder, key),
            reason=MoveReason.PUT,
            owner=owner,
            actor=owner,
        )

    def return_hero_card_zones(
        self,
        *,
        holder: int | None = None,
        skill_id: str | None = None,
    ) -> Control:
        """把**归还时机 = 当前回合结束时**的放置区整批还给放置技能的持有者（M6 票 10）。

        逐区一条 ``card_move``（一次移动只能有一个来源区），与死亡清区 / 弃牌阶段同姿态：
        帧外移动走 :meth:`move_in_frame`，故照常派发"失去牌后"（归还是**获得**牌，可能
        点亮【清俭】一类"获得牌后"的钩子）；钩子提问挂起时返回 ``"stay"``，由回合步
        重新进入本方法——已经还完的区是空区，天然跳过，故不会重搬。

        判据读**数据声明**（:func:`~sgs.data.hero_placement_decl`），不读技能定义：
        ``return_timing = TURN_END`` 且 ``extra_effect = False`` 才由引擎代还；声明为
        ``NEVER`` / 有附加效果的区留给技能自己（M6 无此类载体）。数据里没有声明的区
        （只可能来自测试构造）**跳过、不动**——加载期保证真实放置类技能都有声明。

        持有者已阵亡（跨座位区、宿主还活着）时改为置入弃牌堆：不给死者手里塞牌，也不
        破坏"阵亡者区域为空"的不变量。

        **两个可选过滤器**（yijiang-2011-xusheng-chunhua 票 91）服务"这一趟只还**我的**
        那一个区"：放置区可能挂在**别人**的武将牌上（例：界徐盛【破军】把目标的牌放在
        目标身上，归还段由**目标**座位上的标记效果触发），故一次同时机的段不能顺手把
        别人的区也还了——那会让"先结哪一条"的顺序面失去意义。缺省两者皆 ``None`` ⇒
        行为与既有 `_turn_after_end` 的整批归还逐字相同（唯一调用点仍是它）。
        """
        for player in self.state.players:
            for key in tuple(player.hero_cards):
                zone = player.hero_cards[key]
                if not zone.cards:
                    continue
                if holder is not None and player.seat != int(holder):
                    continue
                if skill_id is not None and zone.skill_id != skill_id:
                    continue
                decl = hero_placement_decl(zone.skill_id, pack_id=self.state.pack_id)
                if (
                    decl is None
                    or decl.return_timing is not PlacementReturn.TURN_END
                    or decl.extra_effect
                ):
                    continue
                alive = self.state.player(zone.owner).alive
                control = self.move_in_frame(
                    None,
                    self.state.refs(tuple(zone.cards)),
                    to_zone=(
                        ZoneRef(Zone.HAND, zone.owner)
                        if alive
                        else ZoneRef(Zone.DISCARD)
                    ),
                    reason=MoveReason.PUT if alive else MoveReason.LOSE,
                    owner=zone.owner,
                    actor=zone.owner,
                )
                if control == "stay":
                    return "stay"
        return None

    def selection_face(
        self,
        seat: int,
        zones: tuple[Zone | ZoneRef, ...],
        *,
        reveal_hand: bool = False,
        seats: tuple[int, ...] | None = None,
    ) -> tuple[tuple[Slot, ...], tuple[int, ...]]:
        """按 ``zones`` 给出的区（固定顺序）铺开 ``seat`` 的选择面。

        他人手牌是**隐藏槽**（只有位置）、装备 / 判定区是同座位三个区的可见槽；``reveal_hand=True``
        用于"挑牌者就是手牌持有者本人"（【贯石斧】成本、【雌雄双股剑】弃牌、
        【青龙偃月刀】挑【杀】），此时自己的手牌是**可见槽**（票 19 §3）。
        隐藏槽的位置用新增的 ``select`` 子流打乱（票 19 §8 / §12），使"选了第几个"
        不携带手牌顺序信息；返回的 ``card_ids`` 是**引擎私有**的位置 → 实体牌映射，
        不进询问记录，故不泄露牌面身份。

        **区域坐标**（huo-shenzhugeliang 票 02）：``zones`` 的元素可以是 ``Zone`` 枚举
        （坐标 = ``(zone, seat)``），也可以是 ``ZoneRef`` —— 后者服务两类区：**武将牌上的
        牌**（多一维技能实例键，缺它 `GameState.zone` 直接 fail-closed）与**另一个座位**的区
        （【反间】把面指向发动者）。武将牌上的牌一律铺**可见槽**：它的牌面对宿主本来就是
        可见的（`PlayerView.hero_zone_cards` 的同一口径），且「星」与【谦逊】是两个互不相干
        的区，由坐标里的实例键区分，不靠调用方自觉。

        ``seats``（qunying 票 03a）：**多座位 × ``zones`` 的乘积**。外层座位、内层 ``zones``
        依 ``seats`` 的次序铺开，每个槽的 ``ref.seat`` 是自己那一座的真实座位（"从场上任何
        人的装备区 / 判定区选一张牌"）。缺省 ``None`` = 老口径（只铺 ``seat`` 自己，输出顺序
        与字节逐字不变）；同一个调用点既有单座位调用者的行为因此不为多座位扩宽。显式带座位
        的 ``ZoneRef``（【反间】那种坐标）不随 ``seats`` 复制，仍只铺自己那一次——否则同一个
        坐标会在面里重复出现。
        """
        slots: list[Slot] = []
        card_ids: list[int] = []
        face_seats = (seat,) if seats is None else tuple(int(item) for item in seats)
        for index, face_seat in enumerate(face_seats):
            for item in zones:
                if isinstance(item, ZoneRef) and item.seat is not None:
                    if index:
                        continue
                    ref = item
                elif isinstance(item, ZoneRef):
                    ref = ZoneRef(item.zone, face_seat, item.skill_instance)
                else:
                    ref = ZoneRef(item, face_seat)
                zone = ref.zone
                holder = ref.seat if ref.seat is not None else face_seat
                player = self.state.player(holder)
                if zone is Zone.HAND:
                    if reveal_hand:
                        for card_id in player.hand:
                            slots.append(
                                Slot(ref=ZoneRef(Zone.HAND, holder), card=self.state.card(card_id))
                            )
                            card_ids.append(card_id)
                        continue
                    order = list(range(len(player.hand)))
                    self._select.shuffle(order)
                    for hand_index in order:
                        slots.append(Slot(ref=ZoneRef(Zone.HAND, holder), card=None))
                        card_ids.append(player.hand[hand_index])
                elif zone is Zone.EQUIP:
                    for card_id in player.equip:
                        slots.append(
                            Slot(ref=ZoneRef(Zone.EQUIP, holder), card=self.state.card(card_id))
                        )
                        card_ids.append(card_id)
                elif zone is Zone.JUDGE:
                    for card_id in player.judge:
                        slots.append(
                            Slot(ref=ZoneRef(Zone.JUDGE, holder), card=self.state.card(card_id))
                        )
                        card_ids.append(card_id)
                elif zone is Zone.HERO:
                    if ref.skill_instance is None:
                        raise ValueError("武将牌上的牌区必须给 skill_instance（星 ≠ 谦逊）")
                    # 「区还没建」读成空面（构造局面直接给武将时 `GAME_START` 的扣置没跑过；
                    # 失去技能不影响已有的区，但区本身可以不存在）——空面走既有的取消路径。
                    for card_id in self.state.hero_zone(holder, ref.skill_instance):
                        slots.append(Slot(ref=ref, card=self.state.card(card_id)))
                        card_ids.append(card_id)
                else:  # pragma: no cover - 选择面只对逐座位的四个区有意义
                    raise ValueError(f"{zone.value} 不是可选择的逐座位区域")
        return tuple(slots), tuple(card_ids)

    def shuffle_positions(self, order: list[int]) -> None:
        """把"隐藏槽的位置序"就地打乱（票 19 §8 / §12 的 ``select`` 子流）。

        :meth:`selection_face` 铺他人手牌时用它，使"选了第几个"不携带手牌顺序信息。
        技能层自铺选择面（【反馈】的手牌隐藏槽 + 装备可见槽）时也必须走这里——随机来源
        只能有一个（``tests/test_source_discipline.py`` §1），技能层不得自己抽随机数。
        """
        self._select.shuffle(order)

    def attack_range_targets(self, seat: int) -> tuple[int, ...]:
        """``seat`` 攻击范围内的其他存活座位（【借刀杀人】迫使的用牌目标候选）。"""
        return targets_within_attack_range(self.state, seat)

    def weapon_of(self, seat: int) -> CardRef | None:
        """``seat`` 装备区里的武器牌；没有则 ``None``（【借刀杀人】的"交出武器"）。"""
        for card_id in self.state.player(seat).equip:
            card = self.state.card(card_id)
            if card.slot is SlotKind.WEAPON:
                return card
        return None

    def respond_context(
        self,
        frame: Frame | None,
        actor: int,
        *,
        cause: WindowCause,
        required: str | None = None,
        target: int | None = None,
        mode: RespondMode = RespondMode.PLAY,
        use_targets: tuple[int, ...] = (),
        providers_used: tuple[str, ...] = (),
        zones: tuple[Zone, ...] = (Zone.HAND,),
        declared: bool = False,
        rejudge_offers: tuple[RejudgeOffer, ...] = (),
        skip_if_empty: bool = False,
        distance_exempt: bool = False,
        mandatory: bool = False,
        count_exempt: bool = False,
    ) -> RespondContext:
        """**一扇响应窗口的同一份载荷**：预筛口、预览与真询问共用这一个对象。

        窗口在发问**之前**建**一次**（:meth:`ask_respond` / :meth:`should_ask_respond` /
        :meth:`respond_candidates` 三个入口都只收它，不再各收一份窗口参数）⇒ 预筛看到的面
        与真发出去的面**结构上是同一份**，`skip_if_empty`（A 类窗口的类别位）也因此只有
        一处：字段写在载荷里，读取方是 :meth:`should_ask_respond`。

        参数语义与 :meth:`ask_respond` 逐条相同（``mode`` / ``providers_used`` / ``zones`` /
        ``declared`` / ``rejudge_offers`` 都只影响候选生成，不进记录流）：

        - ``window_frame`` = **承载帧**的 id（嵌套无懈的层靠它区分，票 19 §9）；无承载帧
          （单测 / 无帧预览）⇒ 0；
        - ``floor``（票 03 §4-2）**不由调用方给**：它当场读承载帧里这一座位已过完的档
          （:func:`~sgs.effects.need_card_floor`），四扇需要牌窗口因此共用同一份状态；
          改判（``REJUDGE``）不是使用 / 打出 ⇒ 恒 0，既不读也不记。

        缺省 ``skip_if_empty = False`` = 照问；三扇 ``ask_respond`` 驱动的 A 类窗口（无懈 /
        护驾求助 / 决斗·南蛮·万箭，票 05）显式置 ``True``。
        """
        need_card = mode is not RespondMode.REJUDGE
        return RespondContext(
            cause=cause,
            required=required,
            target=target,
            window_frame=0 if frame is None else frame.frame_id,
            mode=mode,
            use_targets=tuple(use_targets),
            providers_used=tuple(providers_used),
            zones=tuple(zones),
            declared=declared,
            rejudge_offers=tuple(rejudge_offers),
            floor=(
                0
                if frame is None or not need_card
                else need_card_floor(frame, actor)
            ),
            skip_if_empty=skip_if_empty,
            # mou-jiangwei 票 02（F1）：这一次被迫使用**无视距离**（缺省 False ⇒ 既有窗口
            # 逐字节不变）。读者 = `_respond` 的候选生成与转化候选（同一条判据）。
            distance_exempt=distance_exempt,
            # mo-guanyu 票 03：这一问**必须走成**（候选里没有 Pass；缺省 False ⇒ 既有窗口
            # 逐字节不变）。只由陷围 / 鸷烈境②的强制用杀窗口置真。
            mandatory=mandatory,
            # mo-guanyu 票 01 追补：这一次被迫使用**不计次数上限**（武魔三级追杀；缺省
            # False ⇒ 既有窗口逐字节不变）。与 distance_exempt 同姿态的候选生成载荷。
            count_exempt=count_exempt,
            # feng-guanyu 票 04：承载帧上的"本次使用响应牌面收窄"（USE → RESOLVE 继承；
            # 缺键 ⇒ None = 不限）。改判窗口不读它（不是使用 / 打出）。
            response_suits=_response_suits_of(frame),
        )

    def ask_respond(
        self,
        frame: Frame,
        actor: int,
        timing: Timing,
        ctx: RespondContext,
    ) -> Any:
        """向 ``actor`` 发一次 ``RESPOND`` 询问；重入直接返回已存应答（票 19 §8）。

        ``ctx`` = :meth:`respond_context` 建的那**一份**窗口载荷：``mode = USE`` 时候选是
        "使用某张牌"（``use_targets`` 非空时每个目标一个候选 = 借刀杀人迫使的【杀】；
        为空 = 无目标的响应使用，目标由 ``window_frame`` + ``target`` 承载）；``mode =
        PLAY`` 是打出。``providers_used`` / ``zones`` / ``declared`` / ``rejudge_offers``
        都是候选生成输入，不进记录流。

        拿到应答之后再记回这一档（:meth:`_note_need_card_choice`）；改判窗口（``REJUDGE``）
        不是使用 / 打出 ⇒ 既不读也不记。

        **按档逐档问**（票 04 / Q13 / Q17）：候选面只铺当前这一档；``Pass`` = 本档不发动
        ⇒ 写下一档、**再问一次**（见 :meth:`ask_query` 的同一段说明）。下一张面只换
        ``ctx.floor``（档位的唯一写入点是承载帧），其余字段仍是调用方那一份。
        """
        need_card = ctx.mode is not RespondMode.REJUDGE
        if self._refuse_ask(actor, timing=timing, frame=frame):
            return Cancelled
        identity = self._ask_identity(QueryKind.RESPOND, actor, frame)
        payload = ctx
        while True:
            action = self.ask(
                lambda seq: self._build_query(
                    QueryKind.RESPOND, actor, timing, seq, payload=payload
                ),
                identity=identity,
                actor=actor,
                timing=timing,
                frame=frame,
            )
            if self.cancelled(action):
                return action
            if self.suspended(action) or not need_card:
                return action
            if isinstance(action, Pass) and self._advance_need_card_tier(
                frame, actor, QueryKind.RESPOND, payload
            ):
                payload = replace(ctx, floor=need_card_floor(frame, actor))
                continue
            self._note_need_card_choice(frame, actor, action)
            return action

    def _note_need_card_choice(
        self, frame: Frame | None, actor: int, action: Any
    ) -> None:
        """把这一次应答选中的**优先级档**记进承载帧（票 03 §4-2 的唯一写入点）。

        四扇需要牌窗口的收口在这里汇合：【闪】/ 求桃走 :meth:`ask_query`，打出 / 使用响应
        （含无懈）走 :meth:`ask_respond`。判据本身只有一份（:func:`~sgs.effects.need_card_tier`
        —— 真牌 = ``CARD_USE``、提供者 = 定义声明的档），这里只负责"写不写"：

        - 挂起（``SUSPEND``）与 ``Pass`` 不写（没有"上一档"）；
        - 写完**不**在这里清：窗口随后按"这一次响应成不成立"决定（``reset_need_card_floor``）。
        """
        if frame is None or self.suspended(action):
            return
        record_need_card_choice(frame, actor, action)

    def respond_candidates(
        self, actor: int, ctx: RespondContext
    ) -> tuple[Action, ...]:
        """**预览**一次响应窗口的候选（W5-02b 的 auto-b）：不问、不记、不耗序号。

        读的是与 :meth:`ask_respond` **同一个**候选生成器（``legal_actions_for``）与**同一份**
        窗口载荷 ``ctx``（:meth:`respond_context` 建的）——"此刻有没有 a"因此不会与"窗口真
        发出来时给什么"漂移。补充说明两点：

        - **只读状态**：不压帧、不搬牌、不抽随机数（转化候选的生成也全是纯谓词）；
        - ``answers_seq`` 取 ``self._seq + 1``——这正是随后那次 ``ask`` 会拿到的序号；
          预览的产物只是被丢弃的候选，序号在这里不承载语义，但也不造出一个"未来值"。

        调用方传**与随后那次发问同一个对象**时，``floor`` / ``declared`` / ``providers_used``
        这些会改变候选面的输入天然对齐（借刀杀人的 auto-b 判据就建在这份预览上）。
        """
        return legal_actions_for(
            self.state,
            actor,
            QueryKind.RESPOND,
            answers_seq=self._seq + 1,
            payload=ctx,
        )

    def should_ask_respond(self, actor: int, ctx: RespondContext) -> bool:
        """**统一预筛口**：这扇窗口该不该问这个座位（table-ux-overhaul 票 02 §3）。

        判据 = **会话策略** × **窗口类别位** × **候选预览**，三者合成一句回答：

        - 策略 OFF（引擎缺省）⇒ 恒 ``True``（照问）。旧录像 / AI 对战 / 金录像因此与旧口径
          逐字节相同——这是票 05 接窗口时"引擎侧零变化"的唯一保证；
        - 窗口没声明可跳过（``ctx.skip_if_empty`` 缺省 ``False``）⇒ 恒 ``True``（照问）：本
          函数不按候选内容替调用方猜"这扇窗可不可跳过"，类别位必须由窗口建载荷时显式给；
        - 两条都成立 ⇒ 真去预览一次候选，回答"除 ``Pass`` 外还有没有别的候选"。

        ``ctx`` 就是 :meth:`ask_respond` 随后收到的那**同一个对象**（:meth:`respond_context`
        建一次）——类别位因此只有一个落点：字段写在载荷里、读取方是这里（调用方不再把
        ``skip_if_empty`` 传两份）。

        预览走 :meth:`respond_candidates`（**同一个** ``legal_actions_for`` 生成器）：
        不问、不记、不耗序号，也不另写"这个座位有没有真牌 / 真转化能力"的判据——票 05 的
        无懈合格者（真【无懈可击】∪ 【看破】一类转化能力）因此与窗口真发问时同源。

        **调用点 = 三扇 ``ask_respond`` 驱动的 A 类窗口**（票 05：无懈 / 护驾求助 / 决斗·
        南蛮·万箭）；另两扇（【闪】/ 求桃）走 :meth:`ask_query`，预筛口是它的姊妹
        :meth:`should_ask_query`——同一句判据、只是候选载荷不同（那两扇不是
        :class:`RespondContext`，类别位仍作参数给）。
        """
        if not (self.ask_policy.auto_skip and ctx.skip_if_empty):
            return True
        candidates = self.respond_candidates(actor, ctx)
        return any(not isinstance(action, Pass) for action in candidates)

    def should_ask_query(
        self,
        kind: QueryKind,
        actor: int,
        *,
        dying: int | None = None,
        payload: Any = None,
        skip_if_empty: bool = False,
    ) -> bool:
        """**统一预筛口**的另一半：``ask_query`` 驱动的两扇需要牌窗口（【闪】/ 求桃）。

        与 :meth:`should_ask_respond` 是**同一句判据**（会话策略 × 窗口类别位 × 候选
        预览），只在候选载荷上分家：这两扇窗口的候选由
        :func:`~sgs.effects.legal_actions_for` 按 :class:`~sgs.state.DodgeContext` /
        :class:`~sgs.state.PeachContext` 现算，**不经过** :class:`RespondContext`——硬塞进
        同一个入口就得在一处伪造另一种载荷，预览与真询问也就不同源了。

        ``payload`` 必须是窗口**这一次发问会带的那一份**（【闪】的 ``providers_used`` +
        ``floor``、求桃的 ``floor``）：预览因此与真询问铺同一张面。

        ``skip_if_empty``（A 类窗口的类别位，票 02）由窗口显式给：本函数不按候选内容替
        调用方猜"这扇窗可不可跳过"；策略 OFF（引擎缺省）⇒ 恒 ``True``（照问）。
        """
        if not (self.ask_policy.auto_skip and skip_if_empty):
            return True
        candidates = legal_actions_for(
            self.state,
            actor,
            kind,
            answers_seq=self._seq + 1,
            dying=dying,
            payload=payload,
        )
        return any(not isinstance(action, Pass) for action in candidates)

    def accepted_selection(
        self, frame: Frame, *, owner: Any, key: str
    ) -> tuple[int, ...] | None:
        """**本帧已接受**的这一问的答案；还没问过 ⇒ ``None``（重入的"先认答案"入口）。

        与 :meth:`ask_selection` 的帧内缓存**同键同源**（:func:`_selection_answer_key`），
        故调用方可以在"按活状态算池 / 铺面"**之前**先问一句"这一步是不是已经答过了"。
        步骤流水线（:func:`sgs.skills.flow.run_flow` 的各步执行器）正是靠它把"重入时
        现算池"从续跑路径上摘掉的：``effect`` 已经改过的状态不再参与这一步的裁决
        —— 本 effort 票 01 的类 bug 是【攻心】把目标最后一张手牌搬进牌堆后，按活状态
        重算的座位池已经空了，整条流被误判成 ``"cancel"``（"零副作用"）。

        返回空元组 ``()`` 与返回 ``None`` 是**两件事**：前者是"问过，答案是'一张没选'"
        （可选 ``Pass`` / 刚好被缓存的空池），后者是"这一问还没发生"。
        """
        answers = frame.data.get("ask_answers")
        if not answers:
            return None
        return answers.get(_selection_answer_key(owner, key))

    def ask_selection(
        self,
        frame: Frame,
        *,
        owner: Any,
        key: str,
        actor: int,
        timing: Timing,
        spec: SelectionSpec,
        build_face: Any = None,
        revealed: tuple[CardRef, ...] = (),
        provide_type: str | None = None,
        skill_id: str | None = None,
        face: tuple[tuple[Slot, ...], tuple[int, ...]] | None = None,
        ask_when_empty: bool = False,
    ) -> Any:
        """发一次 ``SELECT_CARDS`` 询问；**选择面只构造一次**（帧内记忆，重入复用）。

        ``build_face() -> (slots, card_ids)`` 会消耗一次 ``select`` 子流的随机数，
        故绝不能因重入而重跑；答案回来后把该位置解析成实体 ``card_id`` 元组返回。
        池为空时缺省**不构造询问**、直接返回空元组（票 19 §6）；``ask_when_empty=True``
        则照发一条**空选择面**的询问——调用方要的是"没有合法牌也要让对手看见我做了
        选择"的信息面（【铁骑】的"没有同花色牌"），故这条询问只有 ``Pass``。

        **``owner`` 是这次询问的**询问位置**（票 22，**必填**；不给在发问前就
        ``TypeError``）**：帧内缓存（答案与自建的面）按 ``(owner, key)`` 分桶，于是"这一步
        问的答案"与"哪一步问的"**绑在一起**。``owner`` 与 ``key`` 是两件事 —— ``key`` 是
        这一步的**询问名**（也是面 / 记录流里的键），``owner`` 是**询问位置**（逐处唯一）：

        - 步骤流水线（:func:`~sgs.skills.flow.run_flow`）给 ``(flow.name, index)`` ——
          重入时"从头重跑一遍步骤"，位置索引天然稳定；
        - 手写回调各用一个模块级常量（:data:`~sgs.skills.flow.AskIdentity` 的两个形状）。

        术语见 ``GLOSSARY.md`` 的**询问标识**；这里两个名字都与**归属**（移动报文里那个
        冻结的 ``owner`` 字段）无关，也与座位意义上的持有者无关。

        本仓不配 typechecker，故用运行期必填参数而不是类型系统来挡"漏给位置"。票 21 的
        ``KeyError`` 就是两个步骤共用 ``key`` 导致的：后者的询问命中前者留下的答案，
        取回的 id 与**自己那份面**不同源。

        面的真源**只有一处**（评审 Standards finding 2）：**恰好**给一个 ——

        - ``build_face``：调用方给惰性构造器，面缓存在这里的
          ``frame.data["asks"][(owner, key)]``；
        - ``face``：调用方**自己**已经缓存了面（如 :func:`~sgs.skills.flow._flow_step_provide`
          的 ``provide_faces[(owner, key)]``），这里直接用它、**不再另存一份**。两份缓存曾让
          "面"与"答案"可能分母不同（票 21 的 ``KeyError`` 就是它），现在结构上不可能：
          同一帧里这个询问只认一个面。

        答案也按 ``(owner, key)`` 帧内缓存（票 30）：钩子可以跨多次重入，重入时既不重发
        询问、也不重算选择面。``spec.optional = True`` 时可选 ``Pass`` 表示"不再选"
        （票 04 的顺序多轮用它收尾），返回空元组。

        ``revealed`` 是本次询问**授予 ``actor`` 的牌面**（票 05 的【遗计】：选牌面位置上
        铺的是"牌堆顶 2 张"这样的实体牌，但牌面本身本不该进任何视角）。通道与
        :meth:`ask_query` 完全同一条（票 10 §①）。

        ``skill_id``（zhugejin-sp-mou 票 03）：这一问**归属的技能**；缺省 ``None`` = 沿用
        承载帧的 ``skill_id``（SKILL 帧的老口径）。窗口类回调（改判窗口的三步流）没有
        SKILL 帧，但这一问仍然属于某条改判技能——投影按它取逐步文案、AI 按它取成本语义，
        故由调用方显式给。它只落在询问的 ``exclude`` 字段上，**不进记录流**。
        """
        if self._refuse_ask(actor, timing=timing, frame=frame):
            return Cancelled
        if (build_face is None) == (face is None):
            raise TypeError(
                "ask_selection 必须**恰好**给一个面来源：build_face（这里缓存）或 face（调用方缓存）"
            )
        identity = (owner, key)
        answer_key = _selection_answer_key(owner, key)
        accepted = self.accepted_selection(frame, owner=owner, key=key)
        if accepted is not None:
            return accepted
        answers = frame.data.setdefault("ask_answers", {})
        owned_store: dict[Any, Any] | None = None
        if face is None:
            owned_store = frame.data.setdefault("asks", {})
            if identity not in owned_store:
                owned_store[identity] = build_face()
            slots, card_ids = owned_store[identity]
        else:
            slots, card_ids = face
        if not slots and not ask_when_empty:
            answers[answer_key] = ()
            return ()
        action = self.ask(
            lambda seq: self._build_query(
                QueryKind.SELECT_CARDS,
                actor,
                timing,
                seq,
                payload=SelectContext(
                    spec=spec,
                    slots=slots,
                    skill_id=skill_id if skill_id is not None else frame.data.get("skill_id"),
                    provide_type=provide_type,
                ),
                revealed=revealed,
            ),
            identity=self._ask_identity(QueryKind.SELECT_CARDS, actor, frame),
            actor=actor,
            timing=timing,
            frame=frame,
        )
        if action is SUSPEND:
            return SUSPEND
        if isinstance(action, Pass):
            # ``SelectionSpec(optional=True)`` 的"够了 / 不选了"出口（票 04 的顺序多轮）：
            # 空元组与"池为空"同形，调用方据此收尾。
            if owned_store is not None:
                owned_store.pop(identity, None)
            answers[answer_key] = ()
            return ()
        assert isinstance(action, SelectCards)
        if owned_store is not None:
            owned_store.pop(identity, None)
        result = tuple(card_ids[index] for index in action.picks)
        answers[answer_key] = result
        return result

    def ask_skill_activation(
        self,
        frame: Frame,
        candidates: Sequence[ActivationCandidate],
        timing: Timing,
        *,
        key: str | None = None,
        depth: int = 0,
        seat: int = 0,
        round: int = 0,
        floor: int = 0,
        used: tuple[str, ...] = (),
        allow_pass: bool | None = None,
        skip_preactivation: tuple[str, ...] = (),
        queue_face: bool | None = None,
    ) -> Any:
        """发一次 ``SKILL_ACTIVATION`` 询问：**本轮的全部候选**各一条裸 ``ActivateSkill``。

        票 01 的"一张面、一次选一条"（Q3=B / Q6=B）：``candidates`` 是派发环本轮收下的
        可选项（:class:`~sgs.skills.ActivationCandidate`），候选集合与档 / 闸门参数原样进
        类型化载荷，候选仍由 :func:`~sgs.effects.legal_actions_for` 这个唯一生成口产出。
        成本 / 载荷仍由发动后的 ``SkillFlow`` 步骤问，故候选不烘焙 ``picks`` / ``choices``。
        询问模型仍带 ``min_picks=0 / max_picks=0 / slots=()`` 的冻结报文（A-4 另立票；
        15 份录像逐字节）。

        **单候选必须逐字节不变**（Q6=B）：只有一个候选时 ``skill_id`` / ``optional`` /
        冻结报文与候选（一条 ``ActivateSkill`` + 可放弃的 ``Pass``）都与改造前相同；
        ``skill_ids`` / ``activation_preactivations`` 两个新面是 ``exclude=True``，不进记录流。

        答案按 ``(timing, 派发键, 嵌套层号, 座位, 轮次)`` 帧内缓存：同一轮重入不重发，
        **不同座位 / 不同轮 / 同键嵌套的那一趟**都不共用缓存槽（改造前的键是
        ``(skill_id, key)``：同一个 id 授给两个座位时第二问会被第一问的答案短路，同键嵌套
        时内层的询问会读到外层那张面的应答——那两件事都由 pass 游标 / 层号接手）。
        缓存命中还要求旧应答仍是**当前这张面**的合法动作（:func:`_activation_answer_fits_face`）：
        同一帧的下一次派发可以换一张面（马良【自书】/【应援】），旧技能不在候选里就按
        缓存未命中重问，不把旧答案交回派发环。

        **应答者默认是技能持有者，但可以由计划指定**（M6 票 14 的 ``plan.actor``）：
        【护驾】②的"其可以令你摸一张牌"里决定者是**使用 / 打出【闪】的那个角色**，收益者
        是技能持有者（主公）。同一派发里全部候选的应答者相同——``plan.actor`` 只读帧 /
        声明，不读实例，故取第一条即可。``preactivation`` 清单按应答者取（清单是"这一问
        交给谁"的一部分，不是持有者的属性）。

        ``skip_preactivation``（bug-batch 2026q4 票 12）的 ``skill_id`` **这一次不发清单**：
        两段式询问的**第一问**只问"是否发动"，清单要等接受之后（``SkillFlow.prelude``
        的副作用已发生，牌池才含新摸的牌）才随第二问下发。缺省空元组 ⇒ 既有询问一字不变
        （清单照旧随这一问下发）；只有派发环认出的"带 ``prelude`` 的候选"才会被跳过。

        ``queue_face``（用户 2026-12-13）：这一面是不是**多候选的排队面**。``None`` = 按
        ``len(candidates) >= 2`` 推断；两段式询问的第二问收窄成单候选，派发环显式传第一问
        的口径。命中的询问序号进 :attr:`queue_face_queries` —— 那种面上点中的技能还能在
        自己的流程里取消，接入层因此不拿记录流那条 ``ActivateSkill`` 当"发动"。
        """
        first = candidates[0]
        actor = first.actor
        # 死亡时技能窗口的**发动询问**：派发环此刻还没跑回调，``running_skill`` /
        # ``skill_owner`` 尚未写（它们写在回调前）⇒ 归属证明 = 整张面都是死者本人的技能。
        # 共享技可以让"被问的座位"≠持有者，故混合面不构成证明（传 None ⇒ 按帧上的键判）。
        # ``face_seat`` 装的是**座位**（候选实例的持有者），不是技能 id。
        face_seat = first.instance.owner
        if any(candidate.instance.owner != face_seat for candidate in candidates):
            face_seat = None
        if self._refuse_ask(actor, timing=timing, frame=frame, own_seat=face_seat):
            return Cancelled
        skill_ids = tuple(candidate.skill_id for candidate in candidates)
        # 「可以 / 必须」是效果属性（与 ``locked`` 正交）：缺省口径 = 面里只要有一条"必须发动"，
        # 整张面就没有 ``Pass``（少给一条会让它退化成"可以放弃"）。
        # ``allow_pass``（lei-shenganning 票 95）由派发环**显式**给：同座位同档的多段强制效果
        # 合成"顺序面"时，全锁定侧给 ``Pass``（= 剩下按默认次序跑完）、全非锁定且都不可放弃
        # **不给**（必须选一条）、面里有可放弃的段则给（`Pass` 只放弃那些，强制段随后照跑）。
        optional = (
            all(candidate.plan.optional for candidate in candidates)
            if allow_pass is None
            else bool(allow_pass)
        )
        # 清单只随**已翻预发动**的技能下发（与 PLAY_PHASE 删骨架同一个开关）。界面按这同一个
        # 开关找入口（`preactivation.js:preactivatedSkill`）：清单在、开关没开 ⇒ 浮动按钮画
        # 不出、被动技按钮又不接 click ⇒ 这一问没有任何入口（票 23 报障）。没翻的技能改走
        # 直提态，步骤照旧逐步问。**按候选逐条**渲染（票 01；票 02 按选中的 id 取那一份）。
        preactivated = preactivated_skill_ids()
        manifests = {
            skill_id: steps
            for skill_id in skill_ids
            if skill_id in preactivated
            if skill_id not in skip_preactivation
            if (
                steps := preactivation_for(
                    self.state, actor, skill_id, timing=timing, frame=frame
                )
            )
        }
        representative = skill_ids[0]
        context = SkillActivationContext(
            skill_id=representative,
            optional=optional,
            min_picks=0,
            max_picks=0,
            slots=(),
            preactivation=manifests.get(representative, ()),
            candidates=tuple(
                (candidate.skill_id, candidate.tier) for candidate in candidates
            ),
            floor=floor,
            used=used,
            preactivations=tuple(manifests.items()),
        )
        # 帧外时机的询问：记下承载帧，供 ``submit`` 的复合动作校验器读同一份上下文（票 20）。
        self._activation_frame = frame
        answers = frame.data.setdefault("ask_answers", {})
        answer_key = ("activate", timing.value, key or str(timing), depth, seat, round)
        if answer_key in answers:
            cached = answers[answer_key]
            if _activation_answer_fits_face(cached, context):
                return cached
            # 同一帧上一次派发留下的旧答案（面已变、旧技能不再是本面合法动作）：作废重问。
            answers.pop(answer_key, None)
        def build(seq: int) -> Any:
            # 帧私有：这一问的序号 —— 已接受的 ``ActivateSkill`` 记录据此找回发动号
            # （skills-voice 票 01）。帧私有 ⇒ 不进记录流，既有录像字节不变。
            frame.data[ACTIVATION_QUERY_SEQ_KEY] = int(seq)
            # 多候选面 = "排队面"：面上点中的技能还能在自己的流程里取消，接入层不许把
            # 记录流那条 `ActivateSkill` 当"发动"（用户 2026-12-13）。
            if bool(len(candidates) >= 2 if queue_face is None else queue_face):
                self._queue_face_queries.add(int(seq))
            return self._build_query(
                QueryKind.SKILL_ACTIVATION,
                actor,
                timing,
                seq,
                payload=context,
            )

        action = self.ask(
            build,
            identity=self._ask_identity(QueryKind.SKILL_ACTIVATION, actor, frame),
            actor=actor,
            timing=timing,
            frame=frame,
        )
        if action is SUSPEND:
            return SUSPEND
        if isinstance(action, ActivateSkill):
            self.note_activation_query(
                frame.data.get(ACTIVATION_QUERY_SEQ_KEY),
                self.activation_key(
                    frame,
                    timing,
                    key,
                    depth=depth,
                    seat=seat,
                    round=round,
                    skill_id=action.skill_id,
                ),
            )
            activation = self._take_structured_activation(action)
            if activation is not None:
                # W4-1：复合动作的 picks 是**实体牌 id**，不是面内位置；原样交给
                # ``run_flow`` 摊回逐步答案。W4-fix-2：归属随载荷一起走——同一帧上后续
                # 别的技能的流水线不得读它（`flow._activation_belongs`）。
                frame.data["activation"] = _activation_payload(
                    activation, action.skill_id, timing, state=self.state, owner=seat
                )
        answers[answer_key] = action
        return action

    def accepted_option(
        self, frame: Frame, *, skill_id: str, actor: int
    ) -> Any | None:
        """**本帧已接受**的这一问的答案；还没问过 ⇒ ``None``（与 :meth:`accepted_selection` 同姿态）。

        返回值是 :class:`~sgs.state.SelectOption` **或** :class:`~sgs.state.Pass` —— 后者
        也是"答过了"（"这一步被取消"是**已接受**的裁决），故调用方必须按"是不是 ``Pass``"
        分流，不能按真假值判，也不能把它当成"没问过"再问一遍。

        与 :meth:`ask_option` 的帧内缓存同键同源（:func:`_option_answer_key`，含
        ``_DISPATCH_SCOPE``）：续跑的"先认答案"与发问的"存答案"认的永远是同一个槽。
        """
        answers = frame.data.get("ask_answers")
        if not answers:
            return None
        return answers.get(_option_answer_key(frame, skill_id, actor))

    def _require_legal_option(
        self,
        cached: Any,
        *,
        skill_id: str,
        actor: int,
        where: str,
        options: tuple[str, ...],
        disabled: tuple[str, ...],
    ) -> None:
        """帧内答案**缓存命中**的单选复核（2026-12-08 retro 票 02）。

        缓存键 = ``(skill_id, actor, 派发范围)``。同一条技能在**同一个流程里问多遍**（"逐张
        分配"一类）时，第 2 问会与第 1 问撞键 ⇒ 直接读回旧答案，**连问都不问**，而且绕过本次
        选项面的成员校验。实机代价（用户 2026-12-07 报障）：【威临】"一人一张"变成了"同一名角色
        拿多张"，且那个旧答案不合法也不报错。

        这里把"命中即返回"升级为"命中先按**当前**面复核"：不合法 ⇒ 抛编程错误（静默的规则 bug
        变成响亮的失败）。合法但选项集不同照旧放行——重入同一个 op 时选项面本来就会重算。
        """
        if isinstance(cached, Pass):
            return  # "取消 / 不发动"是合法答案，与选项面无关
        choice = getattr(cached, "choice", None)
        if choice is None:  # pragma: no cover - 防御：缓存里只可能是 SelectOption / Pass
            raise RuntimeError(f"{where}：缓存里的答案没有 choice 字段（{skill_id!r}）")
        if str(choice) not in options:
            raise RuntimeError(
                f"{where}：答案缓存命中，但缓存的选项 {choice!r} 不在本次选项里"
                f"（skill_id={skill_id!r} actor={actor}；本次选项 = {list(options)!r}）。"
                "同一个流程里问多遍时，每一问的 skill_id 要高一个序号（例："
                "`f\"{WEILIN}:assign:{n}\"`），否则第 2 问会读回第 1 问的答案。"
            )
        if str(choice) in disabled:
            raise RuntimeError(
                f"{where}：答案缓存命中，但缓存的选项 {choice!r} 本次是置灰项"
                f"（skill_id={skill_id!r}）；复核 skill_id 是否该带序号"
            )

    def _require_legal_option_set(
        self,
        cached: Any,
        *,
        skill_id: str,
        actor: int,
        where: str,
        options: tuple[str, ...],
        disabled: tuple[str, ...],
        min_selected: int,
        max_selected: int | None,
    ) -> None:
        """帧内答案**缓存命中**的多选复核（多选版的 :meth:`_check_cached_option`）。

        判据复用**唯一那份**合法性谓词 :func:`~sgs.effects.is_legal_option_set`（池内 / 无重复 /
        无置灰 / 长度在区间内），不另写第二份。
        """
        if isinstance(cached, Pass):
            return
        choices = tuple(getattr(cached, "choices", ()) or ())
        face = SelectOptionsContext(
            skill_id=skill_id,
            options=options,
            disabled=disabled,
            min_selected=min_selected,
            max_selected=max_selected,
        )
        if is_legal_option_set(face, choices):
            return
        raise RuntimeError(
            f"{where}：答案缓存命中，但缓存的组合 {list(choices)!r} 对本次的面不合法"
            f"（skill_id={skill_id!r} actor={actor}；本次可选项 = {list(usable_options(face))!r}，"
            f"区间 = [{min_selected}, {max_selected}]）。同一个流程里问多遍时，每一问的 skill_id "
            "要高一个序号（例：`f\"{WEILIN}:assign:{n}\"`），否则第 2 问会读回第 1 问的答案，"
            "那条答案还会绕过本问的池。"
        )

    def ask_option(
        self,
        frame: Frame,
        actor: int,
        timing: Timing,
        *,
        skill_id: str,
        options: tuple[str, ...],
        optional: bool = False,
        revealed: tuple[CardRef, ...] = (),
        disabled: tuple[str, ...] = (),
        option_texts: Mapping[str, str] | None = None,
        option_cards: Mapping[str, int] | None = None,
        hero_card: HeroCardRef | None = None,
        prior: Mapping[str, Any] | None = None,
    ) -> Any:
        """发一次 ``SELECT_OPTION`` 询问（票 12 §Q6 / 票 30）：选项闭集。

        ``prior``（shanbao-sunce 票 01）：**本流程里已经答过的步骤**的快照（键 = ``FlowStep.key``），
        只为"选项估值取决于上一问答案"的技能而设（首个消费者 = 孙策【英魂】：按选中的目标
        是友是敌挑「摸 X 弃 1 / 摸 1 弃 X」）。缺省 ``None`` = 不传，既有询问逐字节不变；
        它落在询问的 ``exclude`` 字段上，**不进记录流**。

        缺省**强制选择**（既有消费者的口径）；``optional=True`` 时候选里多一条 ``Pass``，
        并把它**原样返回**给调用方——"这一步可以取消"的判据由调用方自己定（票 00 / N4）。

        ``revealed``（韬·刘备【义起】的加法）：本次询问**授予 ``actor`` 的牌面**，与
        :meth:`ask_selection` 的同名参数共用同一条授予通道（票 10 §①）。投影按"选项询问
        带授予牌面"这个**形状**开选择型弹窗：牌面画在弹窗里（只读、仅本人可见）、选项按钮
        也在同一弹窗 —— "先看到这几张牌，再选一项"因此是**一问**，不会被拆成两步。

        **展示载荷**（票 07；票 02 §4.2 B2）三个可选参数，缺省 = 既有行为（候选与载荷都不
        多一个字节）：

        - ``disabled``：**显示但不可选**的选项 id（已拥有的技能等）。它们必须来自
          ``options``；候选（``legal_actions``）里**只有可选项**，置灰项只留在载荷里；
        - ``option_texts``：引擎给的**选项显示文本**（键 = 选项 id，必须来自 ``options``）；
          技能行不给，名字 / 描述由投影从数据表派生（见
          :attr:`~sgs.state.SelectOptionContext.option_texts`）；
        - ``hero_card``：本次展示的**武将牌**（:class:`~sgs.state.HeroCardRef`；``hero_id=None``
          = 这一次没有武将牌，仍给 n-of-m）。

        越界的置灰 / 文本是编程错误 ⇒ ``ValueError``（fail-closed，不静默忽略）。

        答案按 ``(skill_id, actor)`` 帧内缓存，重入不重发。
        """
        if self._refuse_ask(actor, timing=timing, frame=frame):
            return Cancelled
        answers = frame.data.setdefault("ask_answers", {})
        # M6 票 20：键带上**这次派发的范围**（``_DISPATCH_SCOPE``）。同一帧里同一技能的第二次
        # 触发是另一次派发、另一个范围键，故不会复用上一次的选择；同一次触发的挂起重入
        # 范围键不变，仍然命中缓存（重入不重发）。键只此一处拼（:func:`_option_answer_key`），
        # ``accepted_option`` 读的是同一个槽。
        answer_key = _option_answer_key(frame, skill_id, actor)
        cached = answers.get(answer_key)
        if cached is not None:
            self._require_legal_option(
                cached,
                skill_id=skill_id,
                actor=actor,
                where="ask_option",
                options=tuple(options),
                disabled=tuple(disabled),
            )
            return cached
        texts = dict(option_texts or {})
        unknown = [option for option in disabled if option not in options]
        if unknown:
            raise ValueError(f"置灰项不在本次询问的选项里：{unknown!r}（选项 = {options!r}）")
        unknown = [option for option in texts if option not in options]
        if unknown:
            raise ValueError(
                f"选项文本指向了不在本次询问选项里的 id：{unknown!r}（选项 = {options!r}）"
            )
        # ``option_cards``（mo-caozhi 票 01 / FW04）：选项 id → 实体牌 id，界面据此把牌面
        # 画成**可点的按钮**（【维清】②"取哪一条记录"）。键必须来自选项，值必须是整数 id。
        cards = {str(option): int(card_id) for option, card_id in (option_cards or {}).items()}
        unknown = [option for option in cards if option not in options]
        if unknown:
            raise ValueError(
                f"选项牌面指向了不在本次询问选项里的 id：{unknown!r}（选项 = {options!r}）"
            )
        action = self.ask(
            lambda seq: self._build_query(
                QueryKind.SELECT_OPTION,
                actor,
                timing,
                seq,
                payload=SelectOptionContext(
                    skill_id=skill_id,
                    options=options,
                    optional=optional,
                    disabled=tuple(disabled),
                    option_texts=texts,
                    option_cards=cards,
                    hero_card=hero_card,
                    prior=dict(prior or {}),
                ),
                revealed=revealed,
            ),
            identity=self._ask_identity(QueryKind.SELECT_OPTION, actor, frame),
            actor=actor,
            timing=timing,
            frame=frame,
        )
        if action is SUSPEND:
            return SUSPEND
        assert isinstance(action, (SelectOption, Pass))
        # **拿到的答案必须对本问的面合法**（2026-12-08 retro 票 02）：``ask`` 可能从引擎的
        # 应答积压里取回**另一问**的答案（积压键 = `(kind, actor, 发问帧身份)`，同一帧里
        # 同 kind + 同 actor 的两问共用一个身份），那条答案不会经过本问的候选校验。
        self._require_legal_option(
            action,
            skill_id=skill_id,
            actor=actor,
            where="ask_option",
            options=tuple(options),
            disabled=tuple(disabled),
        )
        answers[answer_key] = action
        return action

    def ask_options(
        self,
        frame: Frame,
        actor: int,
        timing: Timing,
        *,
        skill_id: str,
        options: tuple[str, ...],
        disabled: tuple[str, ...] = (),
        min_selected: int = 0,
        max_selected: int | None = None,
        option_texts: Mapping[str, str] | None = None,
        optional: bool = False,
        enumerate_candidates: bool = True,
        ordered: bool = False,
    ) -> Any:
        """发一次 ``SELECT_OPTIONS`` 询问（jie-feng-batch2 票 01a）：**多选**选项闭集。

        与 :meth:`ask_option` 只差"答案是一组值"：候选由
        :func:`~sgs.effects.actions._select_options` 全量枚举 ``[min_selected,
        max_selected]`` 内、不含 ``disabled`` 的**每个子集**（空集排第一 ⇒ 超时兜底 =
        "一项都不做"）。``optional=True`` 时候选另加一条 ``Pass`` 并原样返回。

        ``disabled`` 的语义与单选面一致：留在 ``options`` 里（界面画置灰行），**不进候选**
        —— 引擎侧因此不可能收到含置灰项的组合（fail-closed 在候选枚举那一处收口）。

        ``enumerate_candidates=False``（**不枚举档**，yijiang-2014-round2 票 21；先例 =
        :meth:`ask_arrange` 的同名档）：子集数随选项数组合爆炸时（8 人局、上限 4 的座位多选
        = 162 条），候选只留一条**骨架兜底**，答案由界面 / 参与者组装、引擎在
        :meth:`submit` 收答案时按 :func:`~sgs.effects.is_legal_option_set` 校验形状。
        与 ``split`` / ``count`` 同一姿态：**不进询问 / 记录流**（询问上只落一个
        ``exclude=True`` 的 ``structural`` 标志）。

        ``ordered=True``（票 13）只声明"**次序即语义**"：界面据此按点击序交 ``choices``，
        引擎本来就把答案原样收下、效果按那个次序结算；``exclude=True`` ⇒ 不进记录流。

        答案按 ``(skill_id, actor, 派发范围)`` 帧内缓存（同 :meth:`ask_option`），重入不重发。
        """
        if self._refuse_ask(actor, timing=timing, frame=frame):
            return Cancelled
        answers = frame.data.setdefault("ask_answers", {})
        answer_key = _option_answer_key(frame, skill_id, actor)
        cached = answers.get(answer_key)
        if cached is not None:
            self._require_legal_option_set(
                cached,
                skill_id=skill_id,
                actor=actor,
                where="ask_options",
                options=tuple(options),
                disabled=tuple(disabled),
                min_selected=int(min_selected),
                max_selected=max_selected,
            )
            return cached
        texts = dict(option_texts or {})
        unknown = [option for option in disabled if option not in options]
        if unknown:
            raise ValueError(f"置灰项不在本次询问的选项里：{unknown!r}（选项 = {options!r}）")
        unknown = [option for option in texts if option not in options]
        if unknown:
            raise ValueError(
                f"选项文本指向了不在本次询问选项里的 id：{unknown!r}（选项 = {options!r}）"
            )
        action = self.ask(
            lambda seq: self._build_query(
                QueryKind.SELECT_OPTIONS,
                actor,
                timing,
                seq,
                payload=SelectOptionsContext(
                    skill_id=skill_id,
                    options=options,
                    optional=optional,
                    disabled=tuple(disabled),
                    min_selected=min_selected,
                    max_selected=max_selected,
                    option_texts=texts,
                    enumerate_candidates=enumerate_candidates,
                    ordered=ordered,
                ),
            ),
            identity=self._ask_identity(QueryKind.SELECT_OPTIONS, actor, frame),
            actor=actor,
            timing=timing,
            frame=frame,
        )
        if action is SUSPEND:
            return SUSPEND
        assert isinstance(action, (SelectOptions, Pass))
        # 同上：积压里取回的旧组合也必须对本问的面合法（【威临】"一人一张"的实机 bug
        # 就是这条缺口的产物——座位 1 已拿过牌，第 2 问池里只剩座位 2，旧答案照样落地）。
        self._require_legal_option_set(
            action,
            skill_id=skill_id,
            actor=actor,
            where="ask_options",
            options=tuple(options),
            disabled=tuple(disabled),
            min_selected=int(min_selected),
            max_selected=max_selected,
        )
        answers[answer_key] = action
        return action

    def ask_seats(
        self,
        frame: Frame,
        actor: int,
        timing: Timing,
        *,
        skill_id: str,
        pool: Sequence[int],
        lo: int,
        hi: int,
        optional: bool = False,
        ordered: bool = False,
    ) -> Any:
        """发一次**座位多选**询问（table-ux-overhaul 票 13）：「一次选多名角色」的**唯一**入口。

        与 :meth:`ask_option` 的"一次一个座位"是两种形状：这里把**整池**座位一次发给应答者，
        答案是一个座位**集合**（界面 = 牌桌上多点、一次提交；先例 = 界顾雍【秉壹】）。
        三条载荷口径固定在这一处，调用方只给「池 + 区间」：

        - ``options`` = 池里每个座位的 :func:`~sgs.skills.seat_choice` 文本（座位序 = 池序）；
        - ``min_selected = lo`` / ``max_selected = hi`` —— "至多 N 名"这句话因此**只写一次**
          （计划里要选几个就填几个，不在每个技能里再写一遍边界）；
        - ``enumerate_candidates=False``（**不枚举档**，先例
          :meth:`ask_options` 的同名档）：子集数随座位数组合爆炸（8 人局、上限 4 ⇒ 162 条），
          故候选只留一条骨架，答案由界面 / 参与者组装、引擎按
          :func:`~sgs.effects.is_legal_option_set` 校验形状。

        ``ordered=True``（票 13）：**点击序即结算序**（【天涛】/【除疠】）。它只透传给
        :meth:`ask_options` 的 ``ordered``（同上：不进记录流），不改变候选 / 校验形状。

        返回**座位元组**：``Pass``（``optional=True`` 才有）⇒ 空元组——"这一步取消"由调用方
        按 ``lo`` 判（与 :meth:`ask_option` 把 ``Pass`` 原样交还同一姿态）；挂起照旧返回
        :data:`SUSPEND`。答案按 ``(skill_id, actor, 派发范围)`` 帧内缓存（与
        :meth:`ask_options` 同键同源），钩子重入不重发。
        """
        if self._refuse_ask(actor, timing=timing, frame=frame):
            return Cancelled
        seats = tuple(int(seat) for seat in pool)
        answer = self.ask_options(
            frame,
            actor,
            timing,
            skill_id=skill_id,
            options=tuple(seat_choice(seat) for seat in seats),
            min_selected=lo,
            max_selected=hi,
            optional=optional,
            enumerate_candidates=False,
            ordered=ordered,
        )
        if answer is SUSPEND:
            return SUSPEND
        if isinstance(answer, Pass):
            return ()
        return tuple(int(choice.removeprefix(SEAT_PREFIX)) for choice in answer.choices)

    def open_skill_judgment(
        self,
        frame: Frame,
        subject: int,
        skill_id: str,
        *,
        keep_card: bool = False,
    ) -> None:
        """技能触发的一次**惰性判定**：压 JUDGE 帧（票 10 §1 / §5.3）。

        ``after`` 指向通用的判定后果 op；``skill_id`` + ``activation_parent`` 让后果
        把"红 / 黑"写回发起判定的那个帧（八阵出闪的成败）。

        ``keep_card``（shiji-zhi 票 02；神郭嘉【慧识】= 首个消费者）：判定结算结束时
        **不**把判定牌置入弃牌堆，让它**留在处理区（= 效果区）**，由发起技能在流程末尾
        自己搬走。缺省 ``False`` ⇒ 既有判定（天妒除外）逐字节不变。纪律：声明了
        ``keep_card=True`` 的技能**必须**在本次发动收尾前把这张牌搬出处理区——判定帧
        不替它兜底（见 :meth:`discard_judge_card`）。
        """
        data: dict[str, Any] = {
            "subject": subject,
            "targets": (subject,),
            "source": frame.data.get("source"),
            "card": frame.data.get("card"),
            "judge_card": None,
            "use_timing": frame.data.get("use_timing"),
            "after": "after_skill_judgment",
            "skill_id": skill_id,
            "activation_parent": frame.frame_id,
            # shan-dengai 票 01 的框架票：**发起帧的直引**。`activation_parent` 只够栈上的帧与
            # `_turn_data` 里的阶段体帧；钩子的续跑临时帧（`frame_id = 0`、不压栈、不进
            # `_turn_data`）两条都找不到（首个载体 = 邓艾【屯田】，MOVE_AFTER 钩子里开判定）。
            # 帧私有：不进记录流、不进快照、不进解析缓存键。
            JUDGE_INITIATOR_KEY: frame,
        }
        if keep_card:
            # 帧私有键：不进记录流（回放按同一条技能动作重跑即可重建）。
            data["keep_judge_card"] = True
        self.push_frame(FrameKind.JUDGE, data, timing=Timing.JUDGE_ON)

    def _judgment_initiator(self, frame: Frame) -> Frame | None:
        """判定帧的**发起帧**：栈上的结算 / 钩子帧、``_turn_data`` 里的阶段体帧、或直引。

        三种身份来源见 :meth:`note_skill_judgment`：``activation_parent`` 命中栈上的帧；
        否则用 ``skill_id`` 与 ``RUNNING_SKILL_KEY`` 对上不压栈的阶段体帧
        （【洛神】/【双雄】那种"阶段体里发判定"的形状）；都不中才用
        :data:`~sgs.skills.JUDGE_INITIATOR_KEY` 那份直引（钩子续跑帧那种"两条都够不着"
        的发起帧，首个载体 = 邓艾【屯田】，shan-dengai 票 01）。
        """
        parent_id = frame.data.get("activation_parent")
        for candidate in reversed(self.stack.frames):
            if candidate.frame_id == parent_id:
                return candidate
        skill_id = frame.data.get("skill_id")
        for value in self._turn_data.values():
            if (
                isinstance(value, Frame)
                and value.frame_id == parent_id
                and value.data.get(RUNNING_SKILL_KEY) == skill_id
            ):
                return value
        initiator = frame.data.get(JUDGE_INITIATOR_KEY)
        if isinstance(initiator, Frame):
            return initiator
        return None

    def note_skill_judgment(self, frame: Frame) -> None:
        """判定后果：把"红 = 成功"写回发起判定的帧（票 10 §5.3）。

        M6 票 01 起同时回写**判定牌本身**（:data:`~sgs.skills.SKILL_JUDGMENT_CARD_KEY`）：
        【刚烈】要读"不为红桃"——方块是红色但不终止，布尔读不出来。既有读
        ``skill_result`` 的两条（【八卦阵】/【铁骑】）不受影响；判定牌在写入前已进弃牌堆，
        回写的是不可变的 ``CardRef`` 事实，不是位置。

        M6 票 02 起**发起帧不一定是栈上的结算帧**：【洛神】是**阶段体**（准备阶段）里的
        多轮判定，而阶段体的那个帧住 ``Engine._turn_data``、从不压栈（票 10 的"帧外阶段体"）。
        ``frame_id`` 因此对阶段体帧恒为 0，唯一可用的身份是"它正在跑哪个技能"
        （:data:`~sgs.skills.RUNNING_SKILL_KEY`，派发环在调回调前写入），与判定帧自己带的
        ``skill_id`` 对照。找不到任何发起帧才抛错——那是结算栈真被破坏了。
        """
        parent = self._judgment_initiator(frame)
        if parent is None:
            raise RuntimeError(
                f"判定发起帧 {frame.data.get('activation_parent')} 不在栈上；结算栈被破坏"
            )
        judge_card = frame.data.get("judge_card")
        parent.data["skill_result"] = (
            judge_card is not None and color_of_suit(judge_card.suit) is Color.RED
        )
        parent.data[SKILL_JUDGMENT_CARD_KEY] = judge_card

    def terminate_judgment(self, frame: Frame) -> bool:
        """**终止当前这次判定**（皇甫嵩【讨乱】，用户 2026-12-02 裁定）。

        语义（规则 §3.3 L169–L174 的第三步被整段跳过）：

        1. 判定帧置私有位 ``judge_terminated`` ⇒ ``judge_after_effect`` 整步不执行
           （「判定牌生效后」这个时点不存在：天妒 / 颂威 / 洛神的续判 / 慧识 / 雷击 /
           铁骑 全部收不到结果）；
        2. ``judge_finish`` 跳过后果 op ⇒ **判定结果不生效**（乐不思蜀不跳阶段、闪电不
           掉血）；判定牌照常收尾（``force=True`` 压过【慧识】的 ``keep_card``）；
        3. **发起帧**收到 ``judge_terminated``：靠"判定牌回写"推进的技能据此干净收尾，
           而不是把"没有判定牌"读成"没判出东西"（慧识今天会接着问一条零张牌的
           "是否把所有生效的判定牌交给一名角色"）；
        4. **延时锦囊**：结果不生效 + 牌**回判定区**（闪电不移动到下一个人）——
           这一层没有帧可写，记进 ``_turn_data["judge_terminated"]``，由
           :meth:`_finish_judge_round` 收尾。

        返回 = 是否真的终止了一次在飞判定（没有在飞的判定 ⇒ ``False``，零动作）。
        """
        judge = next(
            (
                candidate
                for candidate in reversed(self.stack.frames)
                if candidate.kind is FrameKind.JUDGE
            ),
            None,
        )
        if judge is None or judge.data.get(JUDGE_TERMINATED):
            return False
        judge.data[JUDGE_TERMINATED] = True
        if judge.data.get("after") in DELAYED_JUDGE_AFTERS:
            self._turn_data["judge_terminated"] = True
            return True
        parent = self._judgment_initiator(judge)
        if parent is not None:
            parent.data[JUDGE_TERMINATED] = True
        return True

    def rank_compare(
        self,
        frame: Frame,
        *,
        initiator: int,
        targets: tuple[int, ...],
        skill_id: str,
        title: str,
    ) -> None:
        """发起一次**拼点**（huo-taishici-xunyu 票 03）：压 ``RANK_COMPARE`` 子帧。

        调用方（技能）在拿到结果前 ``return "stay"``；结果由 :meth:`note_pindian_result`
        回写到**发起帧**的 ``pindian_result`` / ``pindian_won``（与 ``skill_result`` 同姿态）。

        规则第十二章 L1309–L1380：双方各一张**手牌**、平点双方都没赢、不是使用 / 打出、
        属于失去牌、不吃【无懈】、不是判定。``title`` = 弹窗标题（发动拼点的技能名）。

        目标在压帧前过一遍 ``PINDIAN_TARGET`` 链（bug-batch-2026q5 票 00 / 陆抗【谦节】
        「你不能成为其他角色拼点的目标」）：``current`` 从 ``True`` 起、回调返回假 ⇒
        该座位被剔出本次拼点。空链恒真，故既有四个拼点调用点的行为与录像逐字节不变。
        """
        targets = tuple(
            int(seat)
            for seat in targets
            if apply_modifiers(
                ModifierPoint.PINDIAN_TARGET,
                self.state,
                ModifierContext(subject=int(initiator), target=int(seat)),
                True,
            )
        )
        self.push_frame(
            FrameKind.RANK_COMPARE,
            {
                "initiator": int(initiator),
                "targets": targets,
                "skill_id": skill_id,
                "title": title,
                "activation_parent": frame.frame_id,
            },
            timing=Timing.RANK_COMPARE_ON,
        )

    def note_pindian_result(self, frame: Frame) -> None:
        """把拼点结果回写到**发起帧**（``pindian_result`` / ``pindian_won`` / ``pindian_tied``）。

        发起帧与判定同形态：可能是栈上的 SKILL / 钩子帧，也可能是**不压栈**的阶段体帧
        （住 ``_turn_data``，``frame_id`` 恒 0）——后者按"正在跑哪条技能"对上号。

        ``pindian_tied``（tao-caocao 票 03）：与 ``targets`` 对齐的**平点**位。``won`` 只有
        两态（平点与"输"都是假），而牌面写「若其没赢」的读法**必须**区分"平点"与"对方赢"
        （规则 12.1 L1318–L1319 平点双方都没赢）——技能侧因此要读这一位。三个键同一条写入
        路径、同一个帧；不读它的技能**零行为变化**（帧私有，不进记录流）。
        """
        results = tuple(frame.data.get("rank_compare_results", ()))
        tied = tuple(frame.data.get("rank_compare_ties", ()))
        parent_id = frame.data.get("activation_parent")
        for candidate in reversed(self.stack.frames):
            if candidate.frame_id == parent_id:
                candidate.data["pindian_result"] = results
                candidate.data["pindian_won"] = tuple(won for _seat, won in results)
                candidate.data["pindian_tied"] = tied
                return
        skill_id = frame.data.get("skill_id")
        for value in self._turn_data.values():
            if (
                isinstance(value, Frame)
                and value.frame_id == parent_id
                and value.data.get(RUNNING_SKILL_KEY) == skill_id
            ):
                value.data["pindian_result"] = results
                value.data["pindian_won"] = tuple(won for _seat, won in results)
                value.data["pindian_tied"] = tied
                return
        raise RuntimeError(f"拼点发起帧 {parent_id} 不在栈上；结算栈被破坏")

    def boost_pindian(self, frame: Frame, seat: int, amount: int = 1) -> None:
        """把 ``seat`` 的**本次拼点点数**加 ``amount``（tao-caocao 票 03 的唯一写入口）。

        调用者 = 挂在 ``RANK_COMPARE_PLACED``（牌扣置入处理区后、亮出前）上的技能；规则
        12.3 L1337–L1340 把这一段列为"拼点期间可以发动技能"的窗口。点数比较读**生效点数**
        （规则 12.2 L1326–L1327，含 1..13 的上下限钳制），故调整落在帧私有
        :data:`~sgs.engine.steps.RANK_COMPARE_BOOST`（``{座位: 增量}``）上——**不改牌面**、
        不进记录流；``pindian`` delta 的 ``ranks`` 是该事实的公开面。

        重复调用可叠加（同一次拼点里多个技能各加各的）；``amount <= 0`` 是空动作。
        """
        if amount <= 0:
            return
        boosts: dict[int, int] = frame.data.setdefault(RANK_COMPARE_BOOST, {})
        seat = int(seat)
        boosts[seat] = boosts.get(seat, 0) + int(amount)


    def apply_timing_ops(self, frame: Frame, timing: Timing) -> Any:
        """跑绑定在这个时机上的调用型步骤（票 27 的 ``CardBehavior.timing_ops``）。

        与 :meth:`apply_effects` 同一派发姿态：只按名查 :data:`OPS`，引擎不出现效果名。
        返回值透传 ``Control``（供未来会提问的时机 op 让出控制权）。

        时机 op 若**取消**（返回 :data:`Cancelled`）：本时机上剩余 op 一并停止，但"这个
        时机本身"照常收尾——时机 op 是并列段（"使用结算结束时"的收尾类），一段不可实现
        不取消另一段的结构（与 :meth:`apply_effects` 的逐段判同一姿态）。
        """
        for op_timing, step in behavior_for(frame.data["card"]).timing_ops:
            if op_timing is not timing:
                continue
            op = OPS.get(step.op)
            if op is None:
                raise NotImplementedError(f"未登记的效果原语 {step.op!r}（票 09 §4 的 OPS 表）")
            control = op(self, frame)
            if control is Cancelled:
                return None
            if control is not None:
                return control
        return None

    # -- 判定帧（票 26）：取判定牌 / 入处理区 / 入弃牌堆 / 后果 op -----------------

    def draw_judge_card(self, frame: Frame) -> bool:
        """判定取牌：复用摸牌原语、沿用 ``shuffle`` 子流、**不算摸牌**（票 10 §2）。

        重洗时就地先发**一条** ``deck_shuffle``、不另发 ``card_move``（与摸牌阶段同姿态）；
        短摸（两堆皆空）⇒ 按"任何短摸即平局"判 ``both_decks_empty`` 并终止，返回 ``False``。
        """
        drawn = draw_from_deck(self.state, 1, self._shuffle)
        if drawn.shuffle is not None:
            self.emit_delta(drawn.shuffle, frame_id=frame.frame_id, depth=self.stack.depth)
        if not drawn.cards:
            self.check_game_end(draw_reason="both_decks_empty")
            self.finish()
            return False
        frame.data["judge_card"] = drawn.cards[0]
        return True

    def move_judge_card_to_processing(self, frame: Frame) -> None:
        """判定牌 牌堆 → 处理区（``reason = JUDGE``、归属 = 被判定者）。"""
        subject = frame.data["subject"]
        self.move_in_frame(
            frame,
            (frame.data["judge_card"],),
            to_zone=ZoneRef(Zone.PROCESSING),
            reason=MoveReason.JUDGE,
            owner=subject,
            actor=subject,
        )

    def substitute_judge_card(
        self, frame: Frame, *, seat: int, new_card: CardRef, skill_id: str
    ) -> Control:
        """改判（feng-zhangjiao 票 02）：压一个 **REJUDGE 事件帧**，把新牌变成判定牌。

        与旧实现的裁决**逐字段相同**（新牌 → 处理区 ``reason = JUDGE``、归属 = 被判定者、
        原牌去向由 :attr:`~sgs.skills.catalog.SkillDef.rejudge_original_to` 回答），差别只在
        **形状**：两段移动住在一个独立的 ``FrameKind.REJUDGE`` 子帧里，故记录流读得出
        "这一次改判"是一次独立事件，而不是 JUDGE 帧里的两条散装移动；动作构造子也不再是
        ``PlayCard``（用户裁定：改判不是打出）。

        帧私有 ``judge_card`` 在这里**先换成新牌**：窗口要等这个子帧出栈后才重开
        （``judge_before_effect`` 重入），期间没有别的读者，故"先写后搬"与旧实现等价。

        原判定牌的身份在**压帧时定格**（帧私有 ``old``）：挂起重入由帧自己的步骤续跑
        （``steps.rejudge_substitute``），不会把已经换成新牌的 ``judge_card`` 误当原牌
        ——code-review C2 的那条缺陷在帧边界上不再可能发生。
        """
        old = frame.data["judge_card"]
        # 这一张是不是**观看的牌堆顶**（DECK_TOP 来源）：用户在 2026-12-06 裁定两种来源的
        # 原牌去向不同（谋诸葛瑾【缓释】：手牌 ⇒ 进手牌，牌堆顶 ⇒ 进弃牌堆）。判据只读
        # "这张牌此刻在不在牌堆里"，不认技能 id / 座位。
        from_deck = int(new_card.card_id) in self.state.deck
        original_to = rejudge_original_to(
            self.state, seat, skill_id, from_deck=from_deck
        )
        frame.data["judge_card"] = new_card
        self.push_frame(
            FrameKind.REJUDGE,
            {
                "subject": frame.data["subject"],
                "targets": (frame.data["subject"],),
                "source": seat,
                "card": frame.data.get("card"),
                "use_timing": frame.data.get("use_timing"),
                "seat": seat,
                "skill_id": skill_id,
                "old": old,
                "new": new_card,
                "original_to": original_to.value,
            },
            timing=Timing.JUDGE_CARD_BEFORE_EFFECT,
        )
        return "stay"

    def discard_judge_card(self, frame: Frame, *, force: bool = False) -> None:
        """判定牌 处理区 → 弃牌堆（``reason = JUDGE``、归属 = 被判定者）：判定结算结束。

        判定牌**已被"生效后"的效果获得**（【天妒】等）时不再入弃牌堆（规则 11.2
        "若未被【天妒】等获得"）：判据是"牌还在不在处理区"，与具体技能 id 无关。

        **声明了"留在处理区"的判定**（``open_skill_judgment(..., keep_card=True)``）同样
        跳过本步：牌留在处理区（= 效果区），由发起技能在流程末尾自己搬走（shiji-zhi 票 02）。

        ``force=True``（皇甫嵩票 02）：判定被**终止**时压过 ``keep_judge_card``——【慧识】
        的"留在效果区"在终止后不该兑现（用户 2026-12-02：终止后慧识不加体力上限、也不能
        拿这张牌）。
        """
        if frame.data.get("keep_judge_card") and not force:
            return
        subject = frame.data["subject"]
        judge_card = frame.data["judge_card"]
        if judge_card.card_id not in self.state.processing:
            return
        self.move_in_frame(
            frame,
            (judge_card,),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.JUDGE,
            owner=subject,
            actor=subject,
        )

    def apply_judge_after(self, frame: Frame) -> None:
        """调判定后果 op（帧私有 ``after`` = :data:`OPS` 注册名）；缺省即无后果。"""
        after = frame.data.get("after")
        if after is None:
            return
        OPS[after](self, frame)

    def skip_play_phase(self, seat: int) -> None:
        """让 ``seat`` 的**出牌阶段**整体跳过（【乐不思蜀】的判定后果）。

        只对**当前回合角色**生效——判定阶段本来就跑在该角色自己的回合里；跳过由
        :meth:`_phase_play_start` 消费（连阶段体一起不发，直奔弃牌阶段）。

        sp5-pangtong-liuqi 票 05（用户 2026-11-12 签 Q6 = **引擎侧**）：除引擎私有的
        ``_turn_data["skip_play"]``，同一步再落一条**回合作用域**的座位事实
        （:attr:`~sgs.state.Player.play_phase_skipped_this_turn`）——前者在阶段起点被
        ``pop`` 消费，消费之后技能读不到"这一步跑过没有"（刘琦【屯江】的判据）。
        只写不读 ⇒ 没有屯江的对局行为与记录流逐字节不变。
        """
        if self.state.turn_seat == seat:
            self._turn_data["skip_play"] = True
            self.state.player(seat).play_phase_skipped_this_turn = True

    def skip_judge_phase(self, seat: int) -> None:
        """让 ``seat`` 的**判定阶段**整体跳过（风包夏侯渊【神速】①）。

        与 :meth:`skip_play_phase` / :meth:`skip_draw_phase` 同姿态：只对**当前回合角色**
        生效，跳过由 :meth:`_phase_judge` 的顶部消费（连阶段体与边界一并越过，直奔摸牌阶段）。
        **判定区里的牌保留**（`三国杀详细规则.txt` §11.5 L1280 / 账本行「被跳过的判定阶段
        不消费判定区里的牌」）——它只是不结算，不是被弃置。不是技能钩子，故不新增 ``Timing``。
        """
        if self.state.turn_seat == seat:
            self._turn_data["skip_judge"] = True

    def skip_draw_phase(self, seat: int) -> None:
        """让 ``seat`` 的**摸牌阶段**整体跳过（M5-06【兵粮寸断】的判定后果）。

        与 :meth:`skip_play_phase` 同姿态：只对**当前回合角色**生效（判定阶段跑在该角色
        自己的回合里），跳过由 :meth:`_phase_draw_start` 消费——连阶段体（多摸牌类技能）
        与两条边界一并越过，直奔出牌阶段。**不是**技能钩子，故不新增 ``Timing``：
        它是阶段推进的状态（spec §5.1.4 / 票面纪律）。
        """
        if self.state.turn_seat == seat:
            self._turn_data["skip_draw"] = True

    def skip_discard_phase(self, seat: int) -> None:
        """让 ``seat`` 的**弃牌阶段**整体跳过（M6 票 03【克己】）。

        与 :meth:`skip_play_phase` / :meth:`skip_draw_phase` 同姿态：只对**当前回合角色**
        生效，跳过由 :meth:`_phase_discard_start` 消费（连 DISCARD 询问与
        ``PHASE_DISCARD_END`` 一并越过，直奔结束阶段）。技能只在弃牌阶段**开始**时
        决定跳不跳，故 ``PHASE_DISCARD_START`` 本身照发（那是技能窗口）。
        """
        if self.state.turn_seat == seat:
            self._turn_data["skip_discard"] = True

    def end_play_phase(self, seat: int) -> None:
        """让 ``seat`` 的**当前**出牌阶段立刻结束（= 玩家点「结束出牌阶段」的同一效果）。

        与 :meth:`skip_play_phase` 的区别只在**时点**：跳过消费在 :meth:`_phase_play_start`
        （阶段还没开始），本方法消费在 :meth:`_phase_play_idle`（阶段**之内**）——当前这一段
        结算完之后，本步直接收尾，``PHASE_PLAY_END`` → 弃牌阶段 → … 照常（与玩家自己回
        ``EndPhase`` 走同一条收尾路径，不重发询问、不新增记录）。

        只对**当前回合角色**、且**出牌阶段正在进行中**时生效；其余情形静默 no-op（在别人的
        回合 / 别的阶段调用不是编程错误，只是没有效果）。状态住 ``_turn_data``（引擎私有、
        每回合清空），故不新增 ``Timing`` / 帧 / delta。

        **调用位置**：在**结算**里调（技能效果 / 钩子 / 使用的子结算），不要在被问的玩家的
        ``respond`` 里调——``Engine.ask`` 是"先拿应答、再回到步骤里应用"的两段式，中途打的
        标志会让那一条应答失去落点（那一问等于没答）。技能效果都跑在子帧里，天然满足这条。

        载体 = 神甘宁【魄袭】的 1 档「你结束出牌阶段」（lei-shenganning 票 92；用户 2026-11-07
        裁定："就像是玩家点击结束回合按钮那样，直接结束出牌阶段。并非跳过，而是结束"）。
        """
        if self.state.turn_seat != seat or self.state.phase is not Phase.PLAY:
            return
        self._turn_data["play_over"] = True

    def set_draw_phase_count(self, seat: int, count: int) -> None:
        """把 ``seat`` 本回合摸牌阶段的**基础摸牌数**改成 ``count``（M6 票 01 的加法）。

        与 :meth:`skip_draw_phase` 同姿态：只对**当前回合角色**生效（阶段体钩子跑在
        他自己的回合里），由 :meth:`_phase_draw` 消费——**0 = 放弃摸牌**（【突袭】）、
        正整数是从额定张数改写（【裸衣】经 :meth:`reduce_draw_phase_by`）。它是"阶段体
        对基础摸牌的数值改写"，不是跳过阶段（跳过阶段另有 ``skip_draw_phase``：连阶段体
        与边界一起越过）。负数在发问前就 ``ValueError``（比静默夹取更容易发现调用错误）。
        """
        if count < 0:
            raise ValueError(f"摸牌张数不能为负，得到 {count!r}")
        if self.state.turn_seat == seat:
            self._turn_data["draw_count"] = count

    def draw_phase_count(self) -> int:
        """当前回合摸牌阶段**当前**计划摸几张（缺省 :data:`DRAW_COUNT`）。"""
        return int(self._turn_data.get("draw_count", DRAW_COUNT))

    def reduce_draw_phase_by(self, seat: int, count: int) -> None:
        """把 ``seat`` 本回合摸牌阶段的基础摸牌数**减少** ``count`` 张（不低于 0）。"""
        if count < 0:
            raise ValueError(f"少摸的张数不能为负，得到 {count!r}")
        self.set_draw_phase_count(seat, max(0, self.draw_phase_count() - count))

    def schedule_extra_turn(self, seat: int) -> None:
        """把一个**额外回合**压进待执行栈（M6 票 11 的唯一写入口；【博图】的落点）。

        压在这里 = "插在当前回合结算完毕之后"：回合环在下一个回合边界上弹出并接管
        （:meth:`_advance_turn`），**自然指针不前进**，故"回到本轮起始座位"不会发生、
        「每轮限 X 次」不会被额外回合刷新。**不发 delta**：记录流只在额外回合**真的
        开始**的那一刻落 ``turn_change``（记事实，不记打算）。
        """
        self.state.extra_turns.append(seat)

    def schedule_extra_play_phase(self, seat: int) -> None:
        """让 ``seat`` 的**当前出牌阶段结束后**再执行一个额外的出牌阶段（潘濬【观微】）。

        与 :meth:`schedule_extra_turn` 的区别是**层级**：那是回合级（额外回合仍按六个阶段
        整段再跑一遍）；本方法是**阶段级**——只多一个出牌阶段段，之后照常进弃牌阶段。
        用户 2026-11 裁定的落地：阶段级调度是本批新增的框架原语（见
        `.scratch/sp5-mayunlu-panjun/issues/03-guanwei-extra-play-phase.md`）。

        只对**当前回合角色**、且**出牌阶段正在进行中**时生效；其余情形静默 no-op（在别人
        的回合 / 别的阶段调用不是编程错误，只是没有效果）。状态住 ``_turn_data``（引擎
        私有、每回合清空）⇒ 不新增 ``GameState`` 字段、不发 delta：回放按同一条技能动作
        重建。消费点 = :meth:`_phase_play_end`（"本阶段"清理**之后**回拨游标）。
        """
        if self.state.turn_seat != seat or self.state.phase is not Phase.PLAY:
            return
        self._turn_data["extra_play_phases"] = (
            int(self._turn_data.get("extra_play_phases", 0)) + 1
        )

    def consume_delayed_card(self, frame: Frame) -> None:
        """把**延时锦囊本体**标记为"已消耗"：判定阶段循环的收尾据此送它进弃牌堆。

        【闪电】命中（♠2~9）走这条；标记而非就地搬牌，是为了让"伤害后入弃牌堆"在
        记录流里也真的发生在伤害帧结算之后（伤害帧是本 JUDGE 帧的子帧，先出栈）。
        未标记的牌由收尾按 :func:`~sgs.effects.delayed_settle_target` 顺延。
        """
        self._turn_data["judge_consumed"] = frame.data["card"].card_id

    def _effect_context(self, frame: Frame | None, *, actor: int | None) -> EffectContext:
        """叶子原语要的结算主体信息：从当前帧继承 `source` / `targets` / `card` 与层级。

        ``actor`` 是这次原语调用的主体（移动牌的操使者 / 体力被写的座位），由调用点给。
        ``frame=None`` 是**没有承载帧**的移动（弃牌阶段等回合环步骤，票 07）：主体只剩
        ``actor``，帧字段全取缺省。
        """
        if frame is None:
            return EffectContext(actor=actor)
        return EffectContext(
            actor=actor,
            source=frame.data.get("source"),
            targets=tuple(frame.data.get("targets", ())),
            card=frame.data.get("card"),
            frame_id=frame.frame_id,
            depth=self.stack.depth,
        )

    def move_in_frame(
        self,
        frame: Frame | None,
        cards: tuple[CardRef, ...],
        *,
        to_zone: ZoneRef,
        reason: MoveReason,
        owner: int | None,
        actor: int | None = None,
        to_top: bool = False,
        silent: bool = False,
    ) -> Control:
        """移动一批牌、记一条 delta，并在 ``move_card`` 之后内联派发 ``MOVE_AFTER``。

        **一次操作 = 一个事件 = 一次派发**（票 03 / spec D3），本方法有**两种入口形态**：

        - **一次调用 = 一个操作**（默认；含跨区分组——:meth:`_move_in_frame_by_zone` 的每条
          分组移动是操作里的**一条** :class:`~sgs.skills.MoveStep`）：开游标 → 落一步 →
          关游标派发一次。只有一步时与票 07 的单移动**逐字节相同**（载荷、时机记录、坐标）；
        - **多段**：调用点先用 :meth:`begin_operation` 开一条操作，随后**多次**调本方法
          （各自登记成一步、都不派发），最后由 :meth:`end_operation` 关掉并派发**一次**。
          游标是帧私有的（:data:`_OPERATION_CURSOR`），承载帧因挂起原地重入时认得出"还是同一条
          操作"：已搬过的步骤不重搬、已派发的操作不重派。

        判定路径的"无角色主体"移动（判定牌的两次移动、延时锦囊本体）主体是**被判定者**，
        与 ``source``（可能为 ``None``）分列，故调用点可显式给 ``actor``。

        这也是**效果回调的公共移动口**（票 27）：``OPS`` 里的 op 只经它搬牌，
        故"搬牌必记 delta"这条不变量对使用链与效果链是同一个实现。

        ``to_top``（票 02 的落点）：这次移动**在落点就写进牌堆顶**——一次跨区移动，不是
        "先进牌堆尾、再由调用方 ``place_on_deck`` 搬到顶"的两步。落点随 delta 落记录
        （``CardMoveDelta.to_top``）并进钩子载荷（:class:`~sgs.skills.MoveEvent`），故
        挂起劈不开两步、重建器也不必再从行动记录里猜落点；钩子看到的是**已经落在落点**
        的局面（【攻心】的置顶在钩子提问前就完成）。别的目标区没有"顶"，``move_card``
        对它们直接拒绝（编程错误）。

        **失去牌后（票 07）**：有承载帧的移动在本帧内派发 ``MOVE_AFTER``（帧私有载荷
        :class:`~sgs.skills.MoveEvent`，帧私有数据不进记录流）；**没有承载帧**的移动
        （弃牌阶段的弃置、判定阶段循环的两次收尾等回合环步骤）给 ``frame=None``，
        由 :meth:`_dispatch_move_after` 用一个不压栈的临时帧派发。钩子若提问，挂起状态
        记在引擎上（``_move_pending``），由 :meth:`_flush_pending_move` 在下一个询问应答
        之后续跑——故这里的返回值只用于"步骤可以被安全推进"的判断，挂起的续跑不依赖它。

        **重入判据是"这次移动已经搬完"，不是"还挂着"**：续跑清掉 ``_move_pending`` 之后，
        承载帧上的 op 会原地重入本方法一次；那一次必须经帧私有 :data:`_OPERATION_CURSOR` 认出
        "同一次移动"，否则会重放搬牌并留下同区幻影 delta（见该属性的说明）。

        **它不是全项目唯一的搬牌点**：使用链、效果回调、上面两类帧外移动与**主公杀忠臣的
        弃置**（:meth:`_lord_discards_everything`，票 33 起以死亡帧为承载帧）都经本方法，
        但另有一小组**直接调** :func:`~sgs.effects.move_card` 的收尾点——阵亡者的区域清空
        （:meth:`discard_dead_cards`）、奖惩摸牌（:meth:`_reward_killer_draws`）、摸牌阶段
        （:meth:`_phase_draw`）、终局清栈（:meth:`_teardown_processing`）与开局发牌
        （:func:`build_initial`）。它们**不派发**失去牌后：摸牌阶段 / 奖惩摸牌 / 开局发牌是
        "牌堆 → 手牌"（`R5-Q3`：摸牌不算失去），终局清栈发生在胜负已定之后，而阵亡弃牌
        仍登记为**有意**的缺口（票 33 只钉存活者一侧，裁定见 `开发文档/06`
        §5「程序化约定与偏离一手」）。勿据此在本方法里加回唯一性论断。

        **不向已阵亡者授予**（dead-actor-in-flight 票 01）：目的地是死者的座位级区域
        （手牌 / 装备区 / 判定区 / 武将牌上的牌区）⇒ **不搬、不记 delta、不派发**，原样返回
        ``None``。判据只看**目的地**，故"从死者取走 / 清区"照旧（阵亡清区那几条直调
        ``move_card`` 的路径也不受影响）。死亡时技能窗口**不**放开这一条：窗口只放开询问。

        **``silent=True``**（bingshi-shi-lusu 票 04）：搬牌、登记 :class:`~sgs.skills.MoveStep`、
        更新操作游标 / 重入判据全部照旧，只是**不落 ``card_move``**——一次操作的"内部步骤"
        不该出现在记录流里。唯一使用者是 :meth:`exchange_hands`：交换的四步走处理区，但
        记录流只留一条 :class:`~sgs.state.HandSwapDelta`。处理区的"扣置"集合
        （:attr:`processing_concealed`）**照旧维护**：它按移动形状算，与落不落记录无关
        （票 04 补正：交换窗口里这四张牌对**所有**视角都不给牌面）。

        它**只允许在已开操作里用**（调用点先用 :meth:`begin_operation`）：静默搬完又没人
        派发 = 一次没有事实的移动（幽灵），故没有操作时直接 ``ValueError``。操作**已经派发过**
        （挂起续跑那一次）也拒绝：那时新搬一张牌既不会进记录、也不会进任何一次派发。
        ``MOVE_AFTER`` 的载荷 / ``loses_card`` / ``gained_cards`` 仍读这四步（它们登记在
        操作上，与落不落 ``card_move`` 无关）。
        """
        if self._refuse_grant_zone(to_zone):
            return None
        card_ids = tuple(card.card_id for card in cards)
        if len(card_ids) > 1 and len({locate(self.state, card_id) for card_id in card_ids}) > 1:
            # **跨来源区**的一批牌：分组逐条搬（见 :data:`_MOVE_ZONE_BATCHES`）。
            return self._move_in_frame_by_zone(
                frame,
                cards,
                to_zone=to_zone,
                reason=reason,
                owner=owner,
                actor=actor,
                to_top=to_top,
                silent=silent,
            )
        # 这次移动的**身份** = "哪个技能、把哪些牌、搬到哪里、落在哪里"。它是**步骤**的
        # 身份，不是操作的身份：一条操作里可能有多条参数相同的步骤（顶替换同槽的另一张），
        # 也可能有多条参数不同的步骤（手牌 + 装备区各一组）。
        head = (
            frame.data.get(RUNNING_SKILL_KEY) if frame is not None else None,
            card_ids,
            to_zone,
            to_top,
        )
        cursor = self._operation_cursor(frame)
        if cursor is not None and head in cursor.heads:
            # 同一次操作里**已经搬过**的一条移动（票 03：判据 = 操作身份 + 步骤身份）。
            # 牌已搬完、delta 已记，只是这条操作的派发还没续跑（或刚续跑完）：不再搬
            # 第二遍（牌已不在来源区），把控制权交回驱动循环去消费那条应答。
            #
            # 判据挂在"这次移动**已经发生**"这个持久事实上——它写在**承载帧私有**的
            # :data:`_OPERATION_CURSOR` 里，而不是挂在"``_move_pending`` 还在"上：
            # :meth:`_flush_pending_move` 消费完应答就把挂起状态清掉，之后承载帧才原地重入
            # 同一个 op，若把重入与挂起混为一谈，第二遍 ``move_card`` 会照记一条
            # ``processing → processing`` 的幻影 delta。
            #
            # **身份只看 ``head``，不看"牌现在在哪"**（用户 2026-12-09 窗口报障的根因）：
            # ``MOVE_AFTER`` 的钩子**本来就可以把刚搬的牌再挪走**（【清俭】"令其获得之"把手牌
            # 从弃牌堆捡回去、【界清俭】把刚摸到的牌置于牌堆顶、【连营】的摸牌……）。旧判据
            # 额外要求"每张牌都还在目标区"，那是**状态巧合**而不是身份：钩子一挪走，重入就
            # 认不出来 ⇒ 整条 op 重放，牌被第二次搬走（【过河拆桥】拆掉一张【杀】、清俭把它
            # 还给原主，紧接着又被"弃置"一遍）。
            #
            # **单步操作的游标只被消费一次**（``_set_operation_cursor(None)``）：派发已发生
            # （挂起中 / 刚跑完）时把它从帧上摘掉，同参数、不同次的**新**移动因此照搬
            # ——与旧 ``move_done`` 槽的 ``pop`` 逐字同姿态。多步操作**不**在这里消费：
            # 操作里的后续步骤也可能被承载帧重新呈上一次（那正是重入），摘掉游标会让它们
            # 变成"新移动"而重搬；多步操作统一由 :meth:`end_operation` 消费。
            #
            # "这次移动已经发生"这件事由 :meth:`_dispatch_move_after` 在钩子派发前后
            # **保存 / 还原**本槽，故钩子里的嵌套搬牌不会顶掉外层的身份。
            #
            # 返回 ``None`` 而不是 ``"stay"``：重入的调用点看到的是"这次移动已经完成"，
            # 若回 ``"stay"``，把返回值透传出去的 op（``use_choose_target`` 一类）会认为
            # 自己还没跑完、把游标留在原处，驱动循环于是原地空转。
            if cursor.dispatched and len(cursor.steps) == 1:
                self._set_operation_cursor(frame, None)
            return None
        if silent and (cursor is None or cursor.dispatched):
            # ``silent=True`` 的契约（bingshi-shi-lusu 票 04）：**只在已开、还没派发的操作里**。
            # 没有操作 ⇒ 搬完没人派发；已经派发过（挂起续跑那一次）⇒ 新搬的牌既进不了记录、
            # 也进不了任何一次派发。两种都是调用点的编程错误，直接拒绝而不是静默吞掉。
            raise ValueError(
                "silent=True 只允许在已开操作（begin_operation）里、且该操作还没派发时使用："
                f"游标={'缺失' if cursor is None else '已派发'}"
            )
        if cursor is not None and not cursor.dispatched:
            # **票 03 的入口 b**（``begin_operation`` 已经开了操作）：登记成这条操作里的
            # 一条步骤，派发推迟到 ``end_operation`` 之后**一次**。
            return self._apply_move_step(
                frame,
                cards,
                to_zone=to_zone,
                reason=reason,
                owner=owner,
                actor=actor,
                to_top=to_top,
                head=head,
                cursor=cursor,
                emit=not silent,
            )
        # **票 03 的入口 a**：一次调用 = 一个操作（含跨区分组）。开游标 → 落一步 → 关游标 +
        # 派发。没有第二段时它与票 07 的单移动**逐字节相同**：载荷、时机记录、坐标都不变。
        cursor = self._open_operation(frame, cause=None, actor=actor)
        control = self._apply_move_step(
            frame,
            cards,
            to_zone=to_zone,
            reason=reason,
            owner=owner,
            actor=actor,
            to_top=to_top,
            head=head,
            cursor=cursor,
        )
        if control == "stay":
            return "stay"
        return self._close_operation(frame, cursor)

    def _apply_move_step(
        self,
        frame: Frame | None,
        cards: tuple[CardRef, ...],
        *,
        to_zone: ZoneRef,
        reason: MoveReason,
        owner: int | None,
        actor: int | None,
        to_top: bool,
        head: tuple,
        cursor: _OperationCursor,
        emit: bool = True,
    ) -> Control:
        """把一条移动**落进当前操作**：接缝 → ``move_card`` → delta → 登记步骤（票 03）。

        搬牌本体与票 07 的 ``move_in_frame`` 逐字相同（副作用、记录、坐标都不动），差别只有
        两处：① 派发不在这里发生（操作的全部移动落地后由 :meth:`_close_operation` 派一次）；
        ② 牌落地后把这条移动登记成操作里的一条 :class:`~sgs.skills.MoveStep`，并把它的
        身份记进游标的 ``heads``（重入据此不重搬、不重登记）。

        ``emit=False`` = :meth:`move_in_frame` 的 ``silent``：**不落 ``card_move``**（没有可见
        记录），但 ``_processing_concealed`` 照旧维护——牌**真的**进了处理区，舞台的
        "扣置"判据按移动形状（不是按记录）决定看不看得到它。操作里其余记账（整肃 / 弃置
        计数 / 标签清理）同样照旧——它们读的是这次移动本身。
        """
        card_ids = tuple(card.card_id for card in cards)
        # huangfusong 票 03：整肃（鸣止）记**弃牌阶段的弃置**——来源不限（用户 2026-12-02
        # 第 6 条），故挂在唯一的搬牌入口上，不只看"手牌上限弃牌"那一条调用点。
        if reason is MoveReason.DISCARD and to_zone.zone is Zone.DISCARD:
            self._note_zhengsu_discard(owner, cards)
        # **事件帧无效**（M6 票 08 的【奇才】②）：只有"装备区 → 弃牌堆"的移动才开这个
        # 接缝（"其他角色弃置你装备区里的防具牌"的唯一形状），且只在有承载帧时——帧外
        # 移动（弃牌阶段的自弃、阵亡清区）没有"其他角色"可判。票 33 起主公杀忠臣的弃置
        # 也带承载帧（死亡帧），但它同样判不出"其他角色"：死亡帧没有 `source`、也没有
        # 正在跑的技能（`_move_causer` 因此是 `None`）⇒ 接缝的条件自己挡掉。
        # 技能标记后整个事件被取消：不搬牌、不记 delta、不派发 `MOVE_AFTER`，移动入口原样返回。
        if frame is not None and to_zone.zone is Zone.DISCARD:
            from_zone = locate(self.state, card_ids[0])
            if from_zone.zone is Zone.EQUIP:
                frame.data[MOVE_EVENT_KEY] = MoveEvent(
                    cards=tuple(cards),
                    from_zone=from_zone,
                    to_zone=to_zone,
                    reason=reason,
                    owner=owner,
                    after_holder=to_zone.seat,
                    actor=actor,
                    causer=self._move_causer(frame),
                    to_top=to_top,
                )
                control = self.dispatch_seam(frame, SeamKind.EQUIPMENT_DISCARD)
                if control == "stay":
                    return "stay"
                cancelled = take_event_frame_invalid(frame)
                frame.data.pop(MOVE_EVENT_KEY, None)
                if cancelled:
                    return None
        ctx = self._effect_context(
            frame,
            actor=(frame.data["source"] if frame is not None else None) if actor is None else actor,
        )
        if to_zone.zone is Zone.DISCARD:
            # 幽思境首段的判据（mo-caozhi 票 01 / FW05）：这张牌**为什么**进的弃牌堆。
            # 这里只**判定**原因（帧类型 + "是不是本次的牌"，见 :meth:`_discard_cause`），
            # 写入由搬牌原语 ``move_card`` 与 ``note_discard_suits`` 同处完成——故弃置 /
            # 使用后 / 判定 / 阵亡清区 / 重铸都覆盖，直调原语的路径也不会漏记。
            ctx = replace(ctx, discard_cause=self._discard_cause(frame, card_ids))
        delta = move_card(
            self.state,
            ctx,
            tuple(cards),
            to_zone=to_zone,
            reason=reason,
            owner=owner,
            to_top=to_top,
        )
        # 处理区的"扣置"集合按**移动形状**维护（与落不落 ``card_move`` 无关）：静默步骤
        # 同样要把牌记进 / 移出 ``_processing_concealed``——交换的四步不落可见形状，但
        # 牌**真的**在处理区里，舞台必须按"牌面不公开"处理（票 04 补正：用户 2026-12-12
        # 的窗口报障，参与方与其他人在交换窗口里都不该画这四张牌）。
        self._note_processing_faces(delta)
        if emit:
            self.emit_delta(
                delta,
                frame_id=(frame.frame_id if frame is not None else 0),
                depth=self.stack.depth,
            )
        prune_skill_state(self.state)
        # 「本回合弃置过牌」检测器（lei-batch 票 03；诸葛瞻【罪论】选项 2）：
        # 弃置者是 ``actor``（自己被拆 / 被别人弃置不算"你弃置"），回合末复位。
        if reason is MoveReason.DISCARD and actor is not None and delta.cards:
            self.state.player(actor).discarded_this_turn = True
            # jie-yijiang-2014-mobile 票 01【定品】：同一行的第二份记录——这里要的是
            # "哪些大类被弃过"，故逐张记（`card_id` 粒度，♥ 分支按张撤回）。
            self.note_turn_discard(actor, delta.cards)
        # 牌移动后同样核一次来源：装备 / 获得来源离场时，随来源消失的标签立刻清掉
        # （M6 票 09；武将技能失去 / 失效另走各自写入口的同一次清理）。
        self._prune_card_tags()
        # 登记成**这条操作**里的一条移动（票 03）：全部步骤落地之后才派发一次。
        self._register_step(cursor, delta, actor=actor)
        cursor.heads.append(head)
        return None

    @staticmethod
    def _discard_cause(frame: Frame | None, card_ids: tuple[int, ...]) -> str:
        """这张（这批）牌进入弃牌堆的**原因**（幽思境首段；mo-caozhi 票 01 / FW05）。

        两档（用户裁定 E4）：

        - ``"use"`` = 这次移动搬的是**本次使用 / 打出的牌本体**，或它的**转化素材**；
        - ``"other"`` = 其余一切来源。

        **为什么不读 ``MoveReason``**：使用与打出的收尾都用 ``MoveReason.USE``
        （``move_processing_card_to_discard`` / ``move_played_card_to_discard``），
        只看枚举会把"打出"误判成"使用"；反过来，外层在结算【过河拆桥】时被拆掉的锦囊
        也带 ``MoveReason.DISCARD``，绝不能被算成"因使用入弃"。判据因此是**帧类型**
        （``USE`` 帧 vs ``PLAY`` 帧）加"牌是不是本次的那一张 / 那些素材"。

        帧外移动（``frame is None``：弃牌阶段的自弃、阵亡清区）一律 ``"other"``。
        本方法只负责判定；结果经 :class:`~sgs.effects.EffectContext` 传给
        :func:`~sgs.effects.move_card`，由原语写入 ``turn_discard_log``。
        """
        if frame is None or frame.kind is not FrameKind.USE:
            return "other"
        used = frame.data.get("card")
        if used is None:
            return "other"
        if int(used.card_id) in card_ids:
            return "use"
        sources = getattr(used, "virtual_sources", ())
        if sources and any(int(source_id) in card_ids for source_id in sources):
            return "use"
        return "other"

    def _is_mo_caozhi(self, seat: int) -> bool:
        """这个座位上的武将是魔曹植吗（**武将 id** 事实，与技能授予 / 失效无关）。"""
        return self.state.player(int(seat)).hero == _MO_CAOZHI_HERO_ID

    def _note_chouli_voice(self, seat: int) -> None:
        """【愁醴】由魔曹植本人使用 ⇒ 播一句**专属台词**（纯语音、不出墨字；§3.4）。

        与「幽思境」同一姿态：它不是技能，但素材住在 ``voice/愁醴/`` ⇒ 用一条只出声的发动
        事实触发（接入层把它映射成中文名「愁醴」，前端按名字查那一组）。``variant`` 取
        **使用那一刻**的状态（境内 / 入境前），不按客户端当前座位状态重读（§4.4）。
        """
        player = self.state.player(int(seat))
        self.note_skill_activation(
            seat=int(seat),
            skill_id=MO_CHOULI_VOICE_ID,
            ink=False,
            # 「境内」= **当前魔境是幽思境**（mo-realm 票 02：读引擎魔境槽，不再是 `in_realm`
            # 布尔）。魔境 id 从技能侧取（引擎不写 `hero.` 字面量）。
            variant="境内" if player.realm_id == MO_YOUSIJING else None,
        )

    def note_use_completed(self, frame: Frame) -> None:
        """记一条【维清】的**首张记录**（mo-caozhi 票 01 / FW04；用户裁定 A1 / A2）。

        调用点 = ``steps.use_after_end`` 在派发 ``RESOLVE_AFTER_END`` **之前**——故任何一条
        挂在该时机上的钩子都能读到"本次新登记"（帧私有
        :data:`WEIQING_RECORDED_KEY`），且这条事实与技能是否有效无关（A2：无技能 / 失效 /
        已失去时照常记）。

        判据（用户裁定的「首张的判定单位」）：**结算完成的、非转化且非虚拟的普通锦囊**使用
        事件。故：虚拟牌（无实体）与转化产物（有素材）都不占位；延时锦囊在
        ``use_after_end`` 早退（它不进 ``RESOLVE_AFTER_END`` 这条收尾），装备牌走另一支；
        重铸 / 单纯打出 / 宣告都不经过这里。

        **每名角色整局至多一条**：先到先得，同人后续使用不覆盖（:meth:`GameState.
        note_weiqing_record`）。登记成功时把 ``(uid, card_id)`` 写进帧私有，供同一次派发的
        **所有**拥有者共享（不让第一个钩子独占）。
        """
        card = frame.data.get("card")
        if card is None or card.is_virtual:
            return
        if tuple(getattr(card, "virtual_sources", ())):
            return
        if card_category(self.state.pack_id, card.type) is not Category.TRICK:
            return
        if behavior_for(card).is_delayed:
            return
        source = frame.data.get("source")
        if source is None:
            return
        uid = self.state.uid_of(int(source))
        if self.state.note_weiqing_record(uid, int(card.card_id)):
            frame.data[FIRST_TRICK_RECORD_KEY] = (uid, int(card.card_id))

    # -- 【愁醴】：实体牌注入与逐人锁（mo-caozhi 票 01 / FW03） -------------------

    def _content_pack(self) -> ContentPack:
        """本局的内容包（只给"按牌型造一张新牌"这类开局动作读；缓存一次）。"""
        if self._pack is None:
            from sgs.data import load_content_pack

            self._pack = load_content_pack(
                self.state.pack_id, deck_profile=self.state.deck_profile
            )
        return self._pack

    def inject_chouli(self) -> None:
        """把四张【愁醴】加进牌堆并洗入（mo-caozhi 票 01 / FW03；用户裁定 D1 / D6）。

        **时机** = ``GAME_START``（初始手牌发完之后、第一个回合之前，规则 §3.9
        L229–L233）；调用点是 :meth:`_start` 的第一句，故任何 ``GAME_START`` 钩子看到的
        牌堆里都已经有这四张。

        **注入范围**（D6）：只看**魔曹植本人是否实际上阵**（``Player.hero`` 是武将 id，
        副本的敌我双方都算）；仅入池 / 复制技能 / 授予技能都不注入。多名魔曹植仍只加四张
        （:attr:`GameState.chouli_injected` 是一次性事实），阵亡不撤牌、读档不再加。

        **为什么在开局后补牌而不是写进牌堆模板**：牌面写的是"游戏开始时加入牌堆"，而
        ``build_initial`` 的发起始手牌在它之前——写进模板会让这四张可能被当发起手牌发出去。
        模板保持 108 张，故无魔曹植的对局一条记录都不变（金录像的前提）。

        **随机数**：专用子流 ``chouli``（懒取；无魔曹植时不耗一位）。四张各自取一个
        ``[0, len(deck)]`` 的插入位，逐张插入 —— 与"整副重洗"分布等价，但**不动**既有的
        牌序与 ``shuffle`` 子流。回放按同一元数据重开一局即可重建（不发 delta）。
        """
        state = self.state
        if state.chouli_injected:
            return
        if not any(player.hero == _MO_CAOZHI_HERO_ID for player in state.players):
            return
        pack = self._content_pack()
        spec = next((item for item in pack.card_types if item.id == _CHOULI_TYPE), None)
        if spec is None:  # pragma: no cover - 数据面缺牌型是加载期错误
            raise KeyError(f"内容包 {pack.pack_id} 里没有牌型 {_CHOULI_TYPE}")
        slot = _SLOT_BY_SUBCATEGORY.get(spec.subcategory)
        base = len(state.cards)
        created = tuple(
            CardRef(
                card_id=base + offset,
                type=spec.id,
                name=spec.name,
                suit=suit,
                rank=_CHOULI_RANK,
                slot=slot,
                attack_range=spec.attack_range,
                color=color_of_suit(suit),
            )
            for offset, suit in enumerate(_CHOULI_SUITS)
        )
        state.cards = (*state.cards, *created)
        rng = RandomSource(self._seed).substream("chouli")
        for card in created:
            state.deck.insert(rng.randbelow(len(state.deck) + 1), card.card_id)
        state.chouli_injected = True
        # **创建**必须进记录流（mo-caozhi 票 01；fuzz 的 `_Piles` 从 delta 重建区域时，
        # 凭空出现的牌若不落一条 delta，守恒立刻对不上）。牌面公开、位置不公开：
        # 落点区是牌堆，本 delta 不带牌序。
        self.emit_delta(
            CardsCreatedDelta(cards=created, to_zone=ZoneRef(Zone.DECK)),
            frame_id=0,
            depth=self.stack.depth,
        )

    def lock_chouli(self, seat: int, card_id: int) -> None:
        """把 ``card_id`` 记进 ``seat`` 的【愁醴】禁用名单（D4 的回手加锁；幂等）。"""
        player = self.state.player(seat)
        if int(card_id) in player.chouli_locks:
            return
        player.chouli_locks = (*player.chouli_locks, int(card_id))

    def unlock_chouli_suit(self, seat: int, suit: str | None) -> None:
        """``seat`` **实际使用**了一张同花色锦囊 ⇒ 解除他名下该花色的全部【愁醴】锁（D5）。

        判据全在调用点（:meth:`start_use`：产物大类 = 锦囊 ∧ 有花色）；本方法只管
        "按座位、按花色删"。**只解这一个座位**：同一实体牌可能同时记着多个人的锁。
        **不重置次数**：次数键是 ``WINE_COUNT_KEY``，与这里无关。
        """
        if suit is None:
            return
        player = self.state.player(seat)
        kept = tuple(
            card_id
            for card_id in player.chouli_locks
            if self.state.card(card_id).suit != suit
        )
        if kept != player.chouli_locks:
            player.chouli_locks = kept

    def _chouli_returns_to_hand(self, frame: Frame, card: CardRef) -> bool:
        """D4 的回收判据：**从真实手牌**使用的【愁醴】实体（``from_hand`` 帧戳 + 行为声明）。

        帧戳由 ``start_use`` 写（借来的手牌 = 别人手牌里的那张，戳为假 ⇒ 不回收）；
        行为声明 ``returns_to_hand_on_use`` 让引擎不认识牌名。
        """
        return bool(
            behavior_for(card).returns_to_hand_on_use and frame.data.get("from_hand")
        )

    @staticmethod
    def _register_step(
        cursor: _OperationCursor, delta: Any, *, actor: int | None
    ) -> MoveStep:
        """把一条已经落地的 ``card_move`` 登记成操作里的一步（首步顺带定格兼容字段）。"""
        if not cursor.steps:
            cursor.first_to_top = delta.to_top
            cursor.first_actor = actor
        step = MoveStep(
            cards=tuple(delta.cards),
            from_zone=delta.from_zone,
            to_zone=delta.to_zone,
            reason=delta.reason,
            owner=delta.owner,
            actor=actor,
        )
        cursor.steps.append(step)
        return step

    # -- 移动操作（票 03）：一次操作 = 一个事件 = 一次 `MOVE_AFTER` 派发 ----------

    def begin_operation(
        self,
        cause: Cause | None = None,
        actor: int | None = None,
        *,
        frame: Frame | None = None,
    ) -> None:
        """开一次**移动操作**（票 03 的入口 b）：之后几次 ``move_in_frame`` 登记进同一条。

        ``cause`` = 这次操作的起因（``None`` = 取当前生效的起因：帧 / 钩子作用域）；
        ``actor`` = 操使者；``frame`` = 承载帧——**必须与随后的 ``move_in_frame(frame, ...)``
        是同一条帧**（或缺省 = 同一个帧外落点），游标才挂得上；帧外操作住引擎实例槽，
        有承载帧的操作住帧私有槽（见 :data:`_OPERATION_CURSOR`）。

        **重入安全**：帧上还挂着游标就加入它——承载帧因挂起原地重入时，调用点会再调一次
        本方法，那一次必须认得出"还是同一条操作"（``dispatched`` 为假 = 还在组建；
        为真 = 派发挂起 / 刚跑完、正等这一次重入把它消费掉）。**派发成功的操作不留游标**
        （:meth:`_close_operation` 摘掉它），故帧上不会有"上一个操作的陈旧游标"混进来；
        唯一的例外是某个调用点吞掉了 ``"stay"``（契约上不许，见 ``CODING_STANDARDS.md``
        §3）——那时后续操作会加入那条陈旧操作、静默不派发，是可知的失败方向。
        """
        if self._operation_cursor(frame) is not None:
            return
        self._set_operation_cursor(
            frame,
            _OperationCursor(
                cause=self._active_cause() if cause is None else cause,
                actor=actor,
                frame=frame,
            ),
        )

    def end_operation(self, *, frame: Frame | None = None) -> Control:
        """关掉当前**移动操作**并派发**一次** ``MOVE_AFTER``（票 03 的入口 b）。

        - 操作里没有任何移动（全部被拒授 / 全部取消了）⇒ 零派发，摘掉游标；
        - 还没派发过 ⇒ 派发一次；钩子提问就挂起，游标留在帧上等续跑；
        - 已经派发过（挂起后承载帧原地重入）⇒ **不再派发**，只消费游标。

        返回 ``"stay"`` = 这次派发让出了（调用点必须原样透传）；``None`` = 这一趟跑完。
        """
        cursor = self._operation_cursor(frame)
        if cursor is None:
            return None
        if cursor.dispatched:
            # 派发已经发生过（挂起期间 / 刚跑完）：承载帧原地重入那一次只消费游标。
            self._set_operation_cursor(frame, None)
            return None
        return self._close_operation(frame, cursor)

    def exchange_hands(
        self,
        frame: Frame | None,
        a: int,
        b: int,
        *,
        actor: int | None,
        reason: MoveReason = MoveReason.LOSE,
    ) -> Control:
        """交换 ``a``、``b`` 的**整个手牌**：两段**各自同时**的交换（bingshi-shi-lusu 票 04）。

        规则面（《规则集》3.8.19「交换」＋用户 2026-12-12 的口径）：

        1. **扣置段**：双方**同时**把手牌区的所有牌扣置入处理区（``reason``，缺省
           ``LOSE``）。这一段结束时两边的**手牌都是空的** —— 「失去牌后」的钩子
           （【连营】一类）看到的就是这个局面：双方都失去了自己的全部手牌。故本段搬完
           就派发一次 ``MOVE_AFTER``（`operation.moves` 含两条「手牌 → 处理区」步骤）。
        2. **获得段**：双方**同时**把处理区里原本属于对方的牌置入自己的手牌区
           （``PUT``）。本段搬完再派发**一次** ``MOVE_AFTER``（两条「处理区 → 对方手牌」
           步骤），「获得牌后」的钩子（【清俭】一类）读它。

        两段都走 ``move_in_frame(..., silent=True)``：只登记 :class:`~sgs.skills.MoveStep`、
        **不落 ``card_move``** —— 交换不会产生任何「亮出」，记录流里这次交换只留**一条**
        :class:`~sgs.state.HandSwapDelta`（谁和谁换了、各几张，**没有牌 id / 牌面**）。
        摘要落在**扣置段搬完、派发之前**：事件流读起来是"交换了手牌 → 失去牌后的触发"。

        计数按**交换前的手牌快照**：``a_lost`` = a 交出 = b 获得，``a_gained`` = a 获得 =
        b 交出；两侧都空手牌 ⇒ 一条 0/0/0/0 的摘要（「交换了但都没牌」是合法事件），
        两段都是空操作、零派发。

        **重入**（票面 §3.1 第 4 条）：钩子提问 ⇒ 本方法返回 ``"stay"``（调用方原样透传），
        承载帧原地重入时按 :data:`_HAND_SWAP_STATE` 的 ``phase`` 接着走：**不重搬、不重落
        摘要、不重派发**（失去段的派发挂起时，续跑的这一次直接进获得段）。

        ``a == b`` / 越界 / 死者 ⇒ ``ValueError``（编程错误，不静默）：交换是"两名角色之间"
        的动作，同一座位 / 不存在的座位 / 已阵亡的角色都不是它的合法输入。

        帧外调用（``frame=None``）同样支持：进度记在引擎实例槽（帧外没有"原地重入"，
        只有 ``_flush_pending_move`` 的续跑），故重入判据用的是实例级那一份。
        """
        players = self.state.players
        if a == b:
            raise ValueError(f"交换手牌需要两名不同角色，收到 a = b = {a}")
        for seat in (a, b):
            if not 0 <= seat < len(players):
                raise ValueError(f"交换手牌的座位越界：{seat}（本局 {len(players)} 名角色）")
            if not players[seat].alive:
                raise ValueError(f"交换手牌的座位 {seat} 已阵亡")
        progress = (
            frame.data.get(_HAND_SWAP_STATE) if frame is not None else self._hand_swap_state
        )
        if progress is None:
            progress = {
                "pair": (a, b),
                # 交换**前**的手牌快照（第一段搬完手牌就空了，重入必须读这份定格）。
                "hands": {
                    a: tuple(self.state.player(a).hand),
                    b: tuple(self.state.player(b).hand),
                },
                "phase": 0,
            }
            if frame is not None:
                frame.data[_HAND_SWAP_STATE] = progress
            else:
                self._hand_swap_state = progress
        elif tuple(progress["pair"]) != (a, b):
            raise ValueError(
                "同一帧里只能进行一次交换："
                f"帧上挂着 {tuple(progress['pair'])}，又收到 {(a, b)}"
                "（不同座位对的交换请另开子帧）"
            )
        hands = progress["hands"]

        if progress["phase"] == 0:
            # ---- 扣置段：双方同时把手牌 → 处理区 ---------------------------------------
            self.begin_operation(actor=actor, frame=frame)
            for seat in (a, b):
                cards = tuple(
                    card_id
                    for card_id in hands[seat]
                    if locate(self.state, card_id).zone is Zone.HAND
                )
                if not cards:
                    continue
                control = self.move_in_frame(
                    frame,
                    self.state.refs(cards),
                    to_zone=ZoneRef(Zone.PROCESSING),
                    reason=reason,
                    owner=seat,
                    actor=actor,
                    silent=True,
                )
                if control == "stay":
                    return "stay"
            # 摘要：只有座位与张数（票面 §3.3「不泄露」的机械保证）。落在派发**之前**，
            # 故事件流的顺序是"交换了手牌 → 失去牌后的触发"。
            self.emit_delta(
                HandSwapDelta(
                    a=a,
                    b=b,
                    a_lost=len(hands[a]),
                    a_gained=len(hands[b]),
                    b_lost=len(hands[b]),
                    b_gained=len(hands[a]),
                ),
                frame_id=(frame.frame_id if frame is not None else 0),
                depth=self.stack.depth,
            )
            self._remember_hand_swap_cards(self._last_seq, hands, a=a, b=b)
            progress["phase"] = 1
            control = self.end_operation(frame=frame)
            if control == "stay":
                return "stay"

        if progress["phase"] == 1:
            # 扣置段的派发如果挂起过，游标还挂在帧上：先消费掉，再开获得段。
            # （正常续跑时引擎已经先把挂起的派发跑完，这一步只是把游标交回去。）
            self.end_operation(frame=frame)
            # ---- 获得段：双方同时把处理区里对方的牌 → 自己的手牌 ----------------------
            self.begin_operation(actor=actor, frame=frame)
            for seat, other in ((b, a), (a, b)):
                # a 的牌 → b 的手牌在前（票面 §3.1 的步序），然后 b 的牌 → a 的手牌。
                cards = tuple(
                    card_id
                    for card_id in hands[other]
                    if locate(self.state, card_id).zone is Zone.PROCESSING
                )
                if not cards:
                    continue
                control = self.move_in_frame(
                    frame,
                    self.state.refs(cards),
                    to_zone=ZoneRef(Zone.HAND, seat),
                    reason=MoveReason.PUT,
                    owner=seat,
                    actor=actor,
                    silent=True,
                )
                if control == "stay":
                    return "stay"
            progress["phase"] = 2
            control = self.end_operation(frame=frame)
            if control == "stay":
                return "stay"

        # 两段都派发完了（phase == 2）：收尾。挂起续跑的那一次也走这里——消费最后一段的
        # 游标并清进度槽，故同一帧里的下一次交换从头开始。
        self.end_operation(frame=frame)
        if frame is not None:
            frame.data.pop(_HAND_SWAP_STATE, None)
        else:
            self._hand_swap_state = None
        return None

    def _remember_hand_swap_cards(
        self,
        seq: int,
        hands: dict[int, tuple[int, ...]],
        *,
        a: int,
        b: int,
    ) -> None:
        """把这次交换**双方交出的牌 id** 记进表现层缓冲（bingshi-shi-lusu 票 04 的动画用）。

        只给网页层补"换进 / 换出的是哪几张"（`tools/sgs_web/projection.decorate_records_swap_faces`
        按查看者裁：只有参与交换的本人能拿到自己的那两张清单）。规则层没有读者、不进记录流。
        缓冲按 ``seq`` 存，与 :attr:`_stage_causes` 同一姿态；超过 64 条丢最旧的。
        """
        self._hand_swap_cards[int(seq)] = (tuple(hands[a]), tuple(hands[b]))
        while len(self._hand_swap_cards) > 64:
            oldest = next(iter(self._hand_swap_cards))
            self._hand_swap_cards.pop(oldest, None)

    @property
    def hand_swap_faces(self) -> Mapping[int, tuple[tuple[int, ...], tuple[int, ...]]]:
        """**交换双方各自交出的牌 id** 的只读视图：``seq -> (a 的牌, b 的牌)``（表现层专用）。

        与 :attr:`stage_causes` 同一姿态：不进 ``records``、不耗随机数 ⇒ 金录像逐字节不变；
        只喂静态 jsonl 录像的读取方拿不到它（回放页的交换动画降级成牌背）。网页层按
        **查看者**裁：只有交换的本人能拿到自己的「换出 / 换入」清单（见
        ``tools/sgs_web.projection.decorate_records_swap_faces``）。
        """
        return MappingProxyType(self._hand_swap_cards)

    def _open_operation(
        self, frame: Frame | None, *, cause: Cause | None, actor: int | None
    ) -> _OperationCursor:
        """开一条新操作并把游标挂到帧私有槽（旧的、已派发的游标直接作废）。"""
        cursor = _OperationCursor(
            cause=self._active_cause() if cause is None else cause,
            actor=actor,
            frame=frame,
        )
        self._set_operation_cursor(frame, cursor)
        return cursor

    def _close_operation(self, frame: Frame | None, cursor: _OperationCursor) -> Control:
        """关掉操作并**派发一次** ``MOVE_AFTER``（票 03 的唯一派发点）。

        ``dispatched`` 在派发**之前**置真：挂起期间承载帧若被别的原因重入（或同一步里
        有第二个 ``end_operation``），都不会再派一次。派发成功 ⇒ 清掉"进入弃牌堆即止"
        的标签寿命（整条操作的全部进弃牌堆步骤）并消费游标；挂起 ⇒ 游标留着，标签寿命
        由 :meth:`_flush_pending_move` 在续跑跑完时补做。
        """
        if not cursor.steps:
            self._set_operation_cursor(frame, None)
            return None
        cursor.dispatched = True
        # 帧内第几次**派发**（幂等键 / 询问作用域的一部分）。帧外移动没有帧可计数，
        # 与票 07 同姿态记为 0。
        count = (frame.data.get(_MOVE_EVENTS, 0) + 1) if frame is not None else 0
        if frame is not None:
            frame.data[_MOVE_EVENTS] = count
        event = self._operation_event(cursor, frame=frame)
        key = self._move_key(event, count)
        control = self._dispatch_move_after(
            frame,
            event,
            count=count,
            key=key,
            frame_id=frame.frame_id if frame is not None else 0,
        )
        if control == "stay":
            return "stay"
        for step in cursor.steps:
            if step.to_zone.zone is Zone.DISCARD:
                # 标签的"进入弃牌堆即止"（feng-yujin 票 03）：排在本条操作的 MOVE_AFTER
                # **整条派发之后**（标签自身效果要先读到它）。挂起的那一趟由续跑点补做。
                self._clear_enter_discard_tags(step.cards)
        self._set_operation_cursor(frame, None)
        return None

    def _operation_cursor(self, frame: Frame | None) -> _OperationCursor | None:
        """当前操作的游标（帧私有槽；帧外移动回落引擎实例槽）。

        游标挂的帧**就是调用点给的那条**（``None`` = 帧外移动）：这里刻意**不**回落到结算
        栈顶——帧外移动（``move_in_frame(None, ...)``）的判据是"没有承载帧"，若把游标挂到
        栈顶帧上，随后的 ``move_in_frame(None, ...)`` 根本看不见它，开出来的操作永远关不上。
        故"帧外"与"有帧"是两条平行的落点，调用点必须显式给 ``frame``。

        **只认自己那条帧的游标**（票 04）：子帧的数据是父帧 ``data`` 的浅拷贝
        （``steps.use_push_resolve`` 把 USE 帧整个抄给 RESOLVE 帧），一条游标因此可能出现在
        两条帧的 ``data`` 里。若不做身份核对，RESOLVE 子帧里的每一次搬牌都会登记进外层
        "使用牌"那条操作——它们落地时既不派发、又要等使用结算结束才一起派发。游标上记着
        开它的帧（:attr:`_OperationCursor.frame`），身份不符就当没有。
        """
        if frame is not None:
            cursor = frame.data.get(_OPERATION_CURSOR)
            if cursor is None or cursor.frame is not frame:
                return None
            return cursor
        return self._move_operation

    def _set_operation_cursor(
        self, frame: Frame | None, cursor: _OperationCursor | None
    ) -> None:
        """写 / 清当前操作的游标（``None`` = 清）。"""
        if frame is not None:
            if cursor is None:
                frame.data.pop(_OPERATION_CURSOR, None)
            else:
                frame.data[_OPERATION_CURSOR] = cursor
        else:
            self._move_operation = cursor

    def _operation_event(self, cursor: _OperationCursor, *, frame: Frame | None) -> MoveEvent:
        """把一条操作装成 ``MOVE_AFTER`` 的载荷：首条移动的兼容字段 + 整条操作（票 03）。

        兼容字段（``cards`` / ``from_zone`` / ``to_zone`` / ``reason`` / ``owner`` /
        ``after_holder`` / ``actor`` / ``to_top``）取**首条移动**，单移动操作因此与票 07
        逐字段相同；整条操作（全部 ``MoveStep`` + 起因 + 操使者）挂在 ``operation`` 上。

        票 04 删掉了 ``use_card``：失去判据改读**操作末态**，"使用装备牌不算失去"由
        "末态仍在其装备区"自然得出，不再需要从承载帧的 ``card`` 特认那张牌。

        **事件事实在这里定格**（票 06）：``facts`` = 按角色（uid）、按区 的 lost / gained，
        外加操作末态的手牌数（``hand_after``，票 04 补正的那个定格）——全部读的是**派发
        之前**的状态。判据（【连营】/【空城】/【弘援】②）因此读事件而不是活状态：派发环
        逐座位推进，前一个座位的钩子插入结算可以把后一个座位的牌补回来，而"失去最后一张
        手牌"是事件时点的事实（用户 2026-12-12 的【缔盟】报障）。
        """
        first = cursor.steps[0]
        # 使用链的承载帧带 `card`（被使用的那张）；其余操作这里是 None。
        used_card_id = (
            getattr(frame.data.get("card"), "card_id", None)
            if frame is not None
            else None
        )
        return MoveEvent(
            cards=first.cards,
            from_zone=first.from_zone,
            to_zone=first.to_zone,
            reason=first.reason,
            owner=first.owner,
            after_holder=first.to_zone.seat,
            actor=cursor.first_actor,
            to_top=cursor.first_to_top,
            operation=MoveOperation(
                cause=cursor.cause,
                actor=cursor.actor,
                moves=tuple(cursor.steps),
                used_card_id=used_card_id,
                # 事实层与 loses_card 同源（票 11）：used_card_id 也传进 judged_lost。
                facts=character_deltas(
                    self.state, tuple(cursor.steps), used_card_id=used_card_id
                ),
            ),
        )

    def _move_in_frame_by_zone(
        self,
        frame: Frame | None,
        cards: tuple[CardRef, ...],
        *,
        to_zone: ZoneRef,
        reason: MoveReason,
        owner: int | None,
        actor: int | None,
        to_top: bool,
        silent: bool = False,
    ) -> Control:
        """跨来源区的一批牌：按**当前所在区**分组、逐组搬（:data:`_MOVE_ZONE_BATCHES`）。

        分组顺序 = 来源牌序里首次出现的先后（确定性）；每组一条 ``card_move``——但**整批是
        一个操作**（票 03）：这些分组移动全部登记进同一条 :class:`~sgs.skills.MoveOperation`，
        全部落地之后 ``MOVE_AFTER`` **只派发一次**（载荷的 ``operation.moves`` 带全部分组）。
        票 03 之前是"每组各派发一次"。

        挂起（``"stay"``）照原样透传：搬牌接缝与操作派发都可能让出，重入按
        :data:`_MOVE_ZONE_BATCHES` 的游标续搬、不重搬已完成的组。

        ``to_top`` + 跨区 = 拒绝：多组逐次"置于顶"会把组的先后翻过来，顺序语义表达不了；
        这种调用方应自己分组并按顺序各调一次。``silent`` 原样传给逐组调用（票 04：交换
        一次搬一侧手牌，正常情况下只有一组；这条透传是形状上的完备，不是今天的热路径）。
        """
        if to_top:
            raise ValueError(
                "跨来源区的一批牌不能一次置于牌堆顶（分组后顺序会反转）；"
                "请调用方按自己的顺序分组后各调一次 move_in_frame"
            )
        card_ids = tuple(card.card_id for card in cards)
        batches = frame.data.setdefault(_MOVE_ZONE_BATCHES, {}) if frame is not None else {}
        identity = (to_zone, reason, card_ids)
        entry = batches.get(identity)
        if entry is None:
            found: list[tuple[ZoneRef, list[int]]] = []
            for card_id in card_ids:
                source_ref = locate(self.state, int(card_id))
                for known_ref, ids in found:
                    if known_ref == source_ref:
                        ids.append(int(card_id))
                        break
                else:
                    found.append((source_ref, [int(card_id)]))
            entry = [[(source_ref, tuple(ids)) for source_ref, ids in found], 0]
            if frame is not None:
                batches[identity] = entry
        groups, moved = entry[0], int(entry[1])
        by_id = {card.card_id: card for card in cards}
        # 整批 = 一个操作（票 03 的入口 a 的跨区形态）：开游标 → 逐组登记 → 关游标派发一次。
        self.begin_operation(None, actor, frame=frame)
        while moved < len(groups):
            _source_ref, group_ids = groups[moved]
            control = self.move_in_frame(
                frame,
                tuple(by_id[card_id] for card_id in group_ids),
                to_zone=to_zone,
                reason=reason,
                owner=owner,
                actor=actor,
                silent=silent,
            )
            if control == "stay":
                return "stay"
            moved += 1
            entry[1] = moved
        return self.end_operation(frame=frame)

    @staticmethod
    def _move_causer(frame: Frame) -> int | None:
        """**这次移动的发起人**：当时正在跑的技能的持有者；没有技能时退回帧的 ``source``。

        弃置类效果常把 ``actor`` 写成牌的归属者（【寒冰剑】/界【刚烈】都这样），故"是不是
        **其他角色**弃置的"只能由"谁在跑"回答。两个键都由派发环在回调前写；帧外的收尾移动
        没有帧，调用点也不会问它（只在有承载帧的装备区弃置前调用）。
        """
        running = frame.data.get(RUNNING_SKILL_KEY)
        if running and frame.data.get("skill_owner") is not None:
            return int(frame.data["skill_owner"])
        source = frame.data.get("source")
        return None if source is None else int(source)

    @staticmethod
    def _resume_frame(dispatch_frame: Frame, event: MoveEvent) -> Frame:
        """挂起后续跑用的**不压栈临时帧**（M6 票 08）。

        形状与票 07 的临时帧逐字相同（``source = event.actor`` / 无目标 / 无渠道牌、
        ``frame_id = 0``），故续跑里所有 delta 与时机记录的坐标与"帧外移动"一致——这是
        冻结基准（38 / 39 号录像）已经录下的坐标，不能改。

        **但帧私有数据从派发帧继承**：钩子的询问缓存（``ask_answers``）与效果游标都住在
        帧私有里，续跑换一条空帧会把它们丢光——零步钩子只是把同一问再问一遍（旧行为），
        多步钩子（【清俭】是第一条）会整条静默丢失并把下一条应答串给下一个询问。
        继承时只覆盖三个"帧语义"键（``source`` / ``targets`` / ``card``），其余原样共享
        （``ask_answers`` 是同一个 dict，故后续每一步的答案继续累在它上面）。
        """
        data = dict(dispatch_frame.data)
        data["source"] = event.actor
        data["targets"] = ()
        data["card"] = None
        # **发问身份随数据一起继承**（票 02 的应答归属）：续跑帧的 ``frame_id`` 恒为 0，
        # 而钩子在续跑里重问的是**同一问**——应答必须仍认得出它（见 :func:`_ask_origin`）。
        # 来源帧本身若也是续跑帧，就沿用它的那份身份。
        origin = _ask_origin(dispatch_frame)
        if origin is not None:
            data[_ANSWER_ORIGIN_KEY] = origin
        # 本次移动的载荷由**续跑帧自己**带一份（票 23）：``_dispatch_move_after`` 在派发
        # 结束后会把 ``move_event`` 还原成外层帧原来那份（嵌套搬牌不许改写外层载荷），
        # 故不能指望 dispatch_frame 上还留着"这一轮"的那条。
        data[MOVE_EVENT_KEY] = event
        return Frame(kind=FrameKind.RESOLVE, data=data, frame_id=0)

    def _dispatch_move_after(
        self,
        frame: Frame | None,
        event: MoveEvent,
        *,
        count: int,
        key: tuple,
        frame_id: int = 0,
    ) -> Control:
        """把这次移动当"失去牌后"派发 ``MOVE_AFTER``（票 07；M6 票 08 补挂起续跑）。

        ``key`` 是这次时机实例的幂等键（见 :meth:`_move_key`）：重入续跑时沿用它，
        故"同一次移动"只落一条记录、只派发一遍。承载帧可能已经不在栈上（挂起期间
        上层帧出栈），故此时改用一条**不压栈的临时帧**。

        **惰性时机的两个判据**（skills-voice 票 02）——别再合并成一个：

        - 要不要**派发** = :func:`~sgs.skills.move_after.move_after_dispatchable`
          （真效果提供者 ∪ 纯表现提供者）；
        - 要不要**落 ``timing`` 记录** = :func:`~sgs.skills.move_after.move_after_providers`
          （只认**真效果**提供者；``Hook.announce_only`` 的表现段不算）。

        两者分开的原因：纯表现段（空 handler 的只公告钩子）不改变任何结算，但惰性守卫
        若只看"有没有钩子"，多挂一条表现段就会给既有金录像凭空添一条记录。今天只有
        【空城】这一个小产者，规则是通用的（"表现段不点亮时机记录"）。

        钩子提问而挂起时，把**续跑帧**（:meth:`_resume_frame`：临时帧形状 + 派发帧的帧私有
        数据）连同**原始承载帧**一起压进 :meth:`_flush_pending_move` 的挂起栈：前者保住
        询问缓存 / 效果游标，后者保住"时机记录去重"的旧语义（承载帧上
        ``_pending_move_timing`` 若被同帧后续移动覆盖，续跑要补记一条 ``MOVE_AFTER``——
        冻结基准里真有这一条）。

        **入栈下标 = 派发开始前的栈深**（票 25）：内层移动先挂起、外层钩子在展开返回时
        才知道自己也要挂起；若直接 append，外层会压在内层之上，续跑顺序就反了。按下标
        插在"本次派发之前就存在的项"之上、本次派发里新产生的项之下，栈顶始终是最深一层。
        """
        pending_depth = len(self._move_pending)
        if frame is not None:
            if not move_after_dispatchable(self.state, event=event):
                # **惰性守卫**（票 07 §要做什么 2）：一个提供者都没有 ⇒ 一个时机事件都不发、
                # 一个钩子都不跑。无武将模式的记录流因此**逐字节不变**（M2 的 34 条基准
                # 不重录）——这是本票的硬约束，比"每条移动都落一条记录"更重要。
                frame.data.pop("_pending_move_timing", None)
                return None
            # **惰性时机的两个判据**（skills-voice 票 02）：
            #   ① 要不要**派发** ⇒ `move_after_dispatchable`（真效果 ∪ 纯表现）；
            #   ② 要不要**落时机记录** ⇒ `move_after_providers`（只认真效果）。
            # 只有纯表现提供者（`Hook.announce_only`：空 handler 的只公告钩子）时，派发照跑、
            # 时机记录不落——否则"多一条纯表现钩子"就会给金录像凭空添一条记录（票面硬约束：
            # 47 条逐字节不变）。两条判据共用同一次扫描，只差 `announce_only` 这一位。
            timed = move_after_providers(self.state, event=event)
            carried = frame.frame_id == frame_id
            if timed and frame.data.get("_pending_move_timing") != key:
                self.emit_timing(
                    Timing.MOVE_AFTER,
                    frame_id=frame_id,
                    depth=self.stack.depth,
                    actor=event.actor,
                    source=frame.data.get("source"),
                    targets=(),
                    cards=event.cards,
                )
            dispatch_frame = frame
            if not carried:
                # 承载帧已经不在栈上（挂起期间上层帧出栈）：用临时帧续跑，
                # 不往一个已出栈的帧里写载荷。
                dispatch_frame = Frame(
                    kind=FrameKind.RESOLVE,
                    data={"source": event.actor, "targets": (), "card": None},
                    frame_id=frame_id,
                )
            # **本次移动的载荷要在派发前先存起来**（票 23）：钩子里的摸牌 / 弃牌本身就是一次
            # ``move_in_frame``，它的嵌套派发会就地把 ``move_event`` 改写成"牌堆 → 手牌"。
            # 外层钩子若在摸过牌之后才重入（【枭姬】逐张触发要问第二次），条件读到的是那次
            # 摸牌的载荷 ⇒ ``from_zone`` 不再是装备区、判据整体翻假、剩下的触发静默丢失。
            # ``move_event`` 是"这一轮派发"的事实，与外层帧的其它字段一样只属于派发的调用方。
            prior_event = dispatch_frame.data.get(MOVE_EVENT_KEY)
            prior_had_event = MOVE_EVENT_KEY in dispatch_frame.data
            dispatch_frame.data[MOVE_EVENT_KEY] = event
            # **外层的操作游标**（`_OPERATION_CURSOR`）同样要在派发期间保存 / **摘掉** / 还原：
            # ① 钩子里的搬牌（【清俭】的"获得之"、摸牌一类）会写这一槽，不还原就把外层
            # 那条操作的身份顶掉，承载帧重入时认不出来、整条 op 重放（用户 2026-12-09 的
            # 【过河拆桥】报障链）；② 派发期间**不能**让钩子的移动加入外层操作（它们是
            # 另一次因果操作，各自派发），故先摘掉、派发完再放回。
            prior_done = dispatch_frame.data.get(_OPERATION_CURSOR)
            prior_had_done = _OPERATION_CURSOR in dispatch_frame.data
            dispatch_frame.data.pop(_OPERATION_CURSOR, None)
            # 这次派发的范围键（M6 票 20）：本次移动的幂等键。同一帧里的下一次移动是下一个
            # 范围，故同一技能第二次触发会重新发问；挂起续跑用的临时帧从派发帧继承它。
            # **嵌套派发要还原**：效果里的搬牌（内联 MOVE_AFTER）会把范围改掉，而外层钩子
            # 在续跑后还要用**自己**那份范围命中缓存——不还原就会重发一个已答的询问，把
            # 下一条应答（例如【反间】的选项）错配给座位步。
            prior_scope = dispatch_frame.data.get(_DISPATCH_SCOPE)
            prior_had_scope = _DISPATCH_SCOPE in dispatch_frame.data
            dispatch_frame.data[_DISPATCH_SCOPE] = key
            # **把"正在跑的技能"还给承载帧**：``_dispatch`` 在跑每条钩子前把
            # ``RUNNING_SKILL_KEY`` 改成钩子的 id，而 ``move_in_frame`` 的**重入判据**
            # （:data:`_OPERATION_CURSOR`）拿它当"这次移动是谁发起的"的一部分。挂起续跑完成后，
            # 承载帧的 op 会原地重入 ``move_in_frame``；若不还原，身份会变成最后一条钩子的
            # id、认不出"这次移动已经搬完"，于是把整条 ``MOVE_AFTER`` 再派发一遍
            # （【连营】因此多摸一次牌；票 12 的混合局回归）。
            prior_skill = frame.data.get(RUNNING_SKILL_KEY)
            prior_had_skill = RUNNING_SKILL_KEY in frame.data
            # 派发前记栈深：派发里压出来的子帧（【屯田】的 JUDGE、【白银狮子】的 RECOVER…）
            # 就是这条挂起项要等的帧。
            stack_before = len(self.stack)
            result = dispatch_move_after(self, dispatch_frame)
            # 挂起时的"这一问归哪条技能"必须**在还原之前**取：``running_skill`` 紧跟着就
            # 被还原成进入前的事实（见 :data:`~sgs.skills.catalog.SUSPENDED_SKILL_KEY`）。
            suspended_skill = dispatch_frame.data.get(RUNNING_SKILL_KEY)
            if prior_had_event:
                dispatch_frame.data[MOVE_EVENT_KEY] = prior_event
            else:
                dispatch_frame.data.pop(MOVE_EVENT_KEY, None)
            if prior_had_skill:
                frame.data[RUNNING_SKILL_KEY] = prior_skill
            else:
                frame.data.pop(RUNNING_SKILL_KEY, None)
            if prior_had_done:
                dispatch_frame.data[_OPERATION_CURSOR] = prior_done
            else:
                dispatch_frame.data.pop(_OPERATION_CURSOR, None)
            if result == "stay":
                frame.data["_pending_move_timing"] = key
                # 挂起时把"这一问归哪条技能"留给投影（`RUNNING_SKILL_KEY` 马上会被还原，
                # 见 :data:`~sgs.skills.catalog.SUSPENDED_SKILL_KEY`）。
                if suspended_skill:
                    frame.data[SUSPENDED_SKILL_KEY] = suspended_skill
                # 续跑帧在**还原范围之前**建：它要带着这次派发的范围，续跑里的询问才命中
                # 同一份缓存（票 20 的答案缓存策略）。
                self._move_pending.insert(
                    pending_depth,
                    _PendingMove(
                        event,
                        key,
                        self._resume_frame(dispatch_frame, event),
                        frame,
                        _pushed_frames(self.stack.frames[stack_before:]),
                    ),
                )
            else:
                frame.data.pop("_pending_move_timing", None)
                frame.data.pop(SUSPENDED_SKILL_KEY, None)
            if prior_had_scope:
                dispatch_frame.data[_DISPATCH_SCOPE] = prior_scope
            else:
                dispatch_frame.data.pop(_DISPATCH_SCOPE, None)
            return result
        # 无承载帧（弃牌阶段等）：先判惰性守卫（两个判据同"有承载帧"那一支：
        # 有派发 ≠ 落记录——纯表现提供者 `Hook.announce_only` 只派发、不落记录）。
        if not move_after_dispatchable(self.state, event=event):
            return None
        if move_after_providers(self.state, event=event) and self._move_recorded != key:
            self.emit_timing(
                Timing.MOVE_AFTER,
                frame_id=frame_id,
                depth=self.stack.depth,
                actor=event.actor,
                source=event.actor,
                targets=(),
                cards=event.cards,
            )
            self._move_recorded = key
        # **不压栈**的临时帧只服务这一次派发（记录坐标取 ``frame_id=0``/``depth=0``，
        # 与它那条 ``card_move`` 一致）。
        transient = Frame(
            kind=FrameKind.RESOLVE,
            data={"source": event.actor, "targets": (), "card": None},
            frame_id=frame_id,
        )
        transient.data[MOVE_EVENT_KEY] = event
        # 这次派发的范围键（M6 票 20）在**帧外**路径同样要写（票 25 的嵌套挂起）：临时帧
        # 服务整次派发，钩子里的摸牌 / 弃牌会在这同一条帧上再派发 MOVE_AFTER；不写范围键，
        # 同一技能第二次触发会命中上一次的答案缓存 → 第二次连"是否发动"都不问。
        transient.data[_DISPATCH_SCOPE] = key
        stack_before = len(self.stack)
        result = dispatch_move_after(self, transient)
        if result == "stay":
            self._move_pending.insert(
                pending_depth,
                _PendingMove(
                    event,
                    key,
                    transient,
                    None,
                    _pushed_frames(self.stack.frames[stack_before:]),
                ),
            )
        return result

    @staticmethod
    def _move_key(event: MoveEvent, count: int) -> tuple:
        """一次 ``MOVE_AFTER`` 时机实例的幂等键。

        键 = ``(时机, 这批牌, 本帧第几次移动)``——**必须带序号**：同一帧里"同一批牌"
        可能移动到不同区域（顶替的先旧后新、拆顺的两次搬牌），只按键里的牌 id 会把
        后一次移动误当成前一次的记录重入（票 07）。

        **帧外移动没有序号**（``count`` 恒 0）：已知的粗一档——两次**帧外**派发若首步
        是同一批牌，第二次的 ``MOVE_AFTER`` 时机记录会被当成重入吞掉（钩子仍照常各派发
        一次）。交换手牌（bingshi-shi-lusu 票 04）的两段正是这种形状，故 :meth:`exchange_hands`
        的**帧外**调用只留一条时机记录；产品调用点（缔盟）有承载帧，两段各一条。
        """
        return (Timing.MOVE_AFTER, tuple(card.card_id for card in event.cards), count)

    def _move_cards(
        self,
        card_ids: tuple[int, ...],
        *,
        to_zone: ZoneRef,
        reason: MoveReason,
        owner: int | None,
        actor: int,
    ) -> Control:
        """**帧外**移动一批牌（帧已出栈的收尾移动，票 10 §3.6）：转调 :meth:`move_in_frame`。

        判定阶段循环的两次收尾移动（延时锦囊 JUDGE→PROCESSING 与「仍在处理区」的去向）
        没有承载帧，主体是当前回合角色；``frame=None`` 正是 :meth:`move_in_frame` 表达
        "本次移动没有承载帧"的形式，故这里是**纯转调**（票 07 的帧外直调点在 C1 收口）：
        "搬牌必记 delta、必派发失去牌后"这条不变量不再有第二份实现。
        """
        return self.move_in_frame(
            None,
            self.state.refs(card_ids),
            to_zone=to_zone,
            reason=reason,
            owner=owner,
            actor=actor,
        )

    def apply_effects(
        self, frame: Frame, effects: Sequence[EffectStep], *, timing: Timing
    ) -> Any:
        """解释行为表的步骤列表：``PushFrame`` 压子帧、``CallOp`` 查 :data:`OPS` 表调用。

        ``CallOp`` 只按**名**通用派发（回调签名 ``(host, frame)``），引擎里不出现任何
        具体效果名（票 09 §4）；未登记的名字是加载期就该拦下的错误（``card_type.unknown_op``），
        运行期再撞到即 fail-closed。

        **帧内游标**（票 19 §8）：进度记在 ``frame.data["effect_pc"]`` 上，故

        - 压出一个子帧后返回 ``"stay"``——子帧先跑，出栈后回到本步接着跑下一个效果；
        - 回调提问时返回 ``"stay"``——游标**不前进**，重入时重跑同一个回调，
          而 ``ask`` 直接返回已存应答，不会重复发问。

        **目标存活**（dead-actor-in-flight 票 01）：逐目标结算的每个效果段入口都查一次
        ``current_target`` 的 ``alive``；目标已阵亡 ⇒ 该目标那一份**整段不做**（其余目标
        照跑——由 RESOLVE 帧的游标推进）。这是"目标阵亡 = 该目标那一份不做"的唯一落点，
        故效果回调不必在自己的每段里再查一次。

        **取消 ≠ ``Pass``**（同票）：回调把 ``ask`` 的 :data:`Cancelled` **原样返回**时，
        当前效果段与**本帧后续效果**一起停止（游标推到表尾），但 C5"使用结算结束时"照常
        ——即"这段不可实现"不等于"这张牌整次使用作废"。

        M1 的每张牌至多一个效果步，故记录流逐字节不变（多出的一次重入不产生任何记录）。
        """
        index = frame.data.get("effect_pc", 0)
        while index < len(effects):
            targets = frame.data.get("targets")
            if targets and not self.state.player(self.current_target(frame)).alive:
                frame.data["effect_pc"] = len(effects)
                return None
            step = effects[index]
            if isinstance(step, PushFrame):
                data = _child_payload(
                    step.kind,
                    frame.data,
                    step.scalars,
                    targets=(
                        (self.current_target(frame),)
                        if frame.data.get("targets")
                        else ()
                    ),
                )
                self.push_frame(step.kind, data, timing=timing)
                frame.data["effect_pc"] = index + 1
                return "stay"
            assert isinstance(step, CallOp)  # union 只有两类步骤
            op = OPS.get(step.op)
            if op is None:
                raise NotImplementedError(f"未登记的效果原语 {step.op!r}（票 09 §4 的 OPS 表）")
            frame.data["effect_pc"] = index + 1
            control = op(self, frame)
            if control is Cancelled:
                # 这一段没有发生：不按 Pass / 空选读，也不派生后续效果。
                frame.data["effect_pc"] = len(effects)
                return None
            if control == "stay":
                frame.data["effect_pc"] = index
                return "stay"
            index = frame.data["effect_pc"]
        return None

    def _note_play_phase_slash(self, card: CardRef, source: int) -> None:
        """把"出牌阶段内使用 / 打出过【杀】"记进座位级事实（M6 票 03【克己】）。

        判据三条同时成立：这是**当前回合角色自己的出牌阶段**
        （:func:`~sgs.effects.is_own_play_phase`——回合外的响应、别人的出牌阶段都不算）、
        牌面属于【杀】**家族**（:func:`~sgs.effects.is_slash`，火 / 雷 / 转化 / 虚拟同族）。
        写入唯一入口；复位见 :meth:`_phase_play_start`。不发 delta（见 ``Player`` 字段文档）。
        """
        if not is_own_play_phase(self.state, source):
            return
        if not is_slash(behavior_for(card)):
            return
        self.state.player(source).slash_in_play_phase = True

    def _note_play_phase_card(self, card: CardRef, source: int) -> None:
        """把"本出牌阶段自己使用的最后一张牌"记进座位级事实（jushou-lusu 票 01【渐营】）。

        与 :meth:`_note_play_phase_slash` 同一判据（``is_own_play_phase``）、同一条入口
        （``Engine.start_use``；**打出不写**，故 ``play_card`` 不调本函数）。

        **写的是旋转，不是覆盖**：``previous ← last``、``last ← card``。分两格的理由见
        ``Player.play_phase_last_card`` 的注释——写入点在压 USE 帧之前，只留一格的话
        ``USE_ON_USE`` 钩子读到的就是本张牌，比较恒成立。"上一张"因此恒指"本阶段上一次
        使用的那一张"，嵌套使用（出牌阶段里用【无懈可击】、被【借刀杀人】迫使使用【杀】）
        按**使用顺序**而不是按结算完成顺序（改到帧末写会把次序倒过来）。
        复位见 :meth:`_phase_play_start`。
        """
        if not is_own_play_phase(self.state, source):
            return
        player = self.state.player(source)
        player.play_phase_previous_card = player.play_phase_last_card
        player.play_phase_last_card = card

    def _note_turn_card(self, card: CardRef, source: int) -> None:
        """记"这张牌是 ``source`` **本回合使用过**的一张"（jie-yijiang-2014-mobile 票 01【定品】）。

        与 :meth:`_note_play_phase_card` 同一个调用点（``start_use`` 入口，**打出不算**），
        但**不看**是不是自己的出牌阶段：牌面写的是「本回合」而不是「本阶段」，作用域由
        :meth:`_clear_turn_effects` 的回合末复位给出。故别人的回合里响应使用的牌会记在
        **那时候的回合内**、回合末一起清掉，不会漏进下一个回合。

        大类读内容包（``card_category``）；查不到大类的牌（纯虚拟牌 / 漏配牌名）
        **不记**——成本面那边同样按 fail-closed 把它们排除（"证不出它不属于用过的类型"）。
        同一 ``card_id`` 只记一次（首次出现序，与 ``discard_suits_this_turn`` 同一纪律）。
        """
        category = card_category(self.state.pack_id, card.type)
        if category is None:
            return
        entries = self.state.player(source).turn_card_entries
        if any(entry_id == card.card_id for entry_id, _ in entries):
            return
        entries.append((card.card_id, category.value))

    def _note_turn_card_suit(self, card: CardRef, source: int) -> None:
        """记「这张牌是 ``source`` 本回合使用过的一张」的**花色**（【观微】判据）。

        与 :meth:`_note_turn_card` 同一个调用点（``start_use`` 入口，**打出不算**），但
        **不**按牌名大类 fail-closed、**不**去重：牌面要的是"本回合使用过的牌**花色均
        相同**"，缺一条使用就会把条件误判成成立；无花色的牌（多源转化 / 纯虚拟）记
        ``None``，由读方按账本 L896 的 fail-closed 口径判成"不构成均相同"。
        """
        self.state.player(source).turn_card_suits.append(card.suit)

    def apply_hp_change(
        self, frame: Frame, seat: int, value: int
    ) -> HpChangeDelta | None:
        """调 ``apply_hp`` 这个叶子原语并把返回的变化事件写进记录流（票 07 §1）。

        ``frame_id`` 即调用它的扣减 / 回复帧，故"这次体力变化属于谁"可由帧关联推出。

        **已阵亡者不写体力**（dead-actor-in-flight 票 01 的授予口）：返回 ``None``、不发
        delta、状态一个字节都不动。调用方（回复 / 扣减 / 上限夹取）必须按"可能没有写入"
        读返回值（``steps.recover_value`` 已按此收口）。
        """
        if not self.state.player(seat).alive:
            return None
        ctx = self._effect_context(frame, actor=seat)
        delta = apply_hp(self.state, ctx, seat, value)
        self.emit_delta(delta, frame_id=frame.frame_id, depth=self.stack.depth)
        return delta

    def apply_armor_change(
        self, frame: Frame, seat: int, value: int
    ) -> ArmorChangeDelta | None:
        """调 ``apply_armor`` 这个叶子原语并把返回的变化事件写进记录流（W7）。

        与 :meth:`apply_hp_change` 同姿态：``value`` 由调用帧算好（获得护甲 =
        ``min(armor + amount, ARMOR_CAP)``；伤害吸收 = ``armor - min(armor, amount)``），
        本方法只负责写与记录。伤害吸收那一条由 :func:`~sgs.engine.steps.life_decrease_on`
        在**同一条** ``LIFE_DECREASE`` 帧里发出，且排在 ``hp_change`` **之前**。

        ``frame_id`` 即承载它的帧（伤害吸收 = LIFE_DECREASE 帧；技能获得护甲 = 技能自己的
        帧），故"这次护甲变化属于谁"可由帧关联推出——回放逐条重建即可。

        **已阵亡者不写护甲**（授予口，票 01）：返回 ``None``、不发 delta。
        """
        if not self.state.player(seat).alive:
            return None
        ctx = self._effect_context(frame, actor=seat)
        delta = apply_armor(self.state, ctx, seat, value)
        self.emit_delta(delta, frame_id=frame.frame_id, depth=self.stack.depth)
        return delta

    def uid_of(self, seat: int) -> int:
        """座位 → **角色 ID**（bingshi-shi-lusu 票 06；读写口见 ``GameState.uid_of``）。"""
        return self.state.uid_of(seat)

    def seat_of(self, uid: int) -> int | None:
        """**角色 ID** → 当前座位（找不到 ⇒ ``None``；见 ``GameState.seat_of``）。"""
        return self.state.seat_of(uid)

    def charge_pool(self, seat: int):
        """``seat`` 的蓄力点池（``sgs.skills.charge_capability`` 的引擎侧转发）。

        技能回调只认 ``host.charge_pool`` / ``host.gain_charge`` / ``host.spend_charge``
        这三个入口；上限是**派生量**（该座位存活蓄力技的 ``sum(y)``），不存字段。
        """
        from sgs.skills import charge_capability

        return charge_capability(self.state, seat)

    def gain_charge(self, frame: Frame | None, seat: int, amount: int = 1) -> bool:
        """给 ``seat`` 加 ``amount`` 点蓄力点（zhugejin-sp-mou 票 00 的唯一写入口之一）。

        夹取判据（用户 2026-12-05 的硬约束）：**不超过上限**——已到上限 ⇒ 零变化、返回
        ``False``、**不发 delta**（不播动画）；上限为 0（没有蓄力技）同样零变化。加值与
        "失去技能后的削减"共用同一条 ``min(points, cap)`` 口径（另一处是
        :meth:`_trim_charge_pool`），不许各写一份。
        """
        if amount <= 0:
            raise ValueError("gain_charge 的 amount 必须是正整数")
        pool = self.charge_pool(seat)
        if pool is None or pool.cap <= 0:
            return False
        player = self.state.player(seat)
        before = int(player.charge_points)
        after = min(before + int(amount), int(pool.cap))
        if after == before:
            return False
        player.charge_points = after
        frame_id = frame.frame_id if frame is not None else 0
        self.emit_delta(
            ChargePointDelta(seat=seat, before=before, after=after),
            frame_id=frame_id,
            depth=self.stack.depth,
        )
        return True

    def spend_charge(self, frame: Frame | None, seat: int, amount: int = 1) -> bool | Control:
        """花掉 ``seat`` 的 ``amount`` 点蓄力点（唯一写入口之二）。

        付不起 ⇒ **拒绝**：零变化、返回 ``False``（不发 delta、不抛错）——技能侧必须先查
        ``charge_pool(...).can_pay(cost)`` 再进候选（`edge-cases.md` 总纪律 1）；这里再兜
        一道是为了让"候选没铺好"退回取消而不是把点数写成负数。
        """
        if amount <= 0:
            raise ValueError("spend_charge 的 amount 必须是正整数")
        player = self.state.player(seat)
        before = int(player.charge_points)
        if before < int(amount):
            return False
        after = before - int(amount)
        player.charge_points = after
        frame_id = frame.frame_id if frame is not None else 0
        self.emit_delta(
            ChargePointDelta(seat=seat, before=before, after=after),
            frame_id=frame_id,
            depth=self.stack.depth,
        )
        if (
            frame is not None
            and self.pending_outcome is None
            and seam_present(self.state, SeamKind.CHARGE_SPENT, seat=seat)
        ):
            # bingshi-qi-dengai 票 02：把「消耗蓄力点」交给子帧派发。子帧让凿险的获得牌
            # （及其「获得牌后」插入结算）可以挂起；调用方拿到 "stay" 必须原样返回，
            # 并用 _PAID 游标防止重付。无监听者时零转帧、零记录。
            self.push_frame(
                FrameKind.CHARGE_SPENT,
                {
                    "source": seat,
                    "targets": (),
                    CHARGE_SPENT_KEY: ChargeSpent(
                        seat=seat,
                        amount=int(amount),
                        before=before,
                        after=after,
                    ),
                },
                timing=Timing.RESOLVE_BEFORE_EFFECT,
            )
            return "stay"
        return True

    def _trim_charge_pool(self, frame: Frame | None, seat: int) -> bool:
        """失去蓄力技之后把点数**夹到新上限**（用户 2026-12-05：超出上限则调整至上限）。

        上限按**失去之后**的存活实例重算（``lose_skill`` / ``revoke_skill`` 已先清掉获得来的
        那一份、必要时给改不掉的载体写记号，故这里读到的就是新技能集）；失去**最后**
        一条蓄力技 ⇒ 上限 0 ⇒ 点数归 0（组件随之不显示）。没有变化 ⇒ 不发 delta。
        """
        pool = self.charge_pool(seat)
        cap = 0 if pool is None else int(pool.cap)
        player = self.state.player(seat)
        before = int(player.charge_points)
        after = min(before, cap)
        if after == before:
            return False
        player.charge_points = after
        frame_id = frame.frame_id if frame is not None else 0
        self.emit_delta(
            ChargePointDelta(seat=seat, before=before, after=after),
            frame_id=frame_id,
            depth=self.stack.depth,
        )
        return True

    def reduce_charge_cap(self, frame: Frame | None, seat: int) -> bool:
        """**修正蓄力点上限**：``halvings += 1``（可累积）后立刻把点数夹到新上限。

        唯一写入口（mou-gong-zhi-mouliubei 票 03 / 02 票 §6 第 3 条；用户 2026-12-06 裁
        Q1 = A / Q2 = 不公开）。上限本身仍是派生量：``charge_capability`` 每次按
        ``ceil(Σy / 2**k)`` 现算（``k`` = :attr:`Player.charge_cap_halvings`），故"减半"
        只落这一个计数、不重放数值；之后新获得蓄力技也按新的 ``Σy`` 与同一个 ``k`` 再算。

        夹取走 :meth:`_trim_charge_pool`（与 ``gain_charge`` / ``spend_charge`` /
        ``grant_skill`` / ``_skill_gone`` **同一道** ``min(points, cap)`` 判据，不另写一份）。
        返回值 = **点数有没有被夹**（``False`` = 点数本来就在新上限之内，或没有蓄力技 / 上限本
        就是 0）：``k`` 照常 +1，将来获得蓄力技时按新 ``Σy`` 与同一个 ``k`` 重算（02 票 Q1）。
        """
        player = self.state.player(seat)
        player.charge_cap_halvings = int(player.charge_cap_halvings) + 1
        return self._trim_charge_pool(frame, seat)

    def increase_charge_cap(self, frame: Frame | None, seat: int, amount: int = 1) -> bool:
        """**加 / 减蓄力点上限**：``charge_cap_bonus += amount``（可累积、座位级、整局保留）。

        唯一写入口（bingshi-qi-dengai 票 03；势邓艾【屯田】③ 是首个调用者，用户 2026-12-23
        签 Q2 / Q5）。上限 = ``ceil(Σy / 2**k) + bonus``；``bonus`` 加在最终值上（不参与减半），
        与 :attr:`Player.charge_cap_halvings` 同姿态：**不发 delta、不进记录流**，失去 / 失效
        蓄力技不回退；当前没有蓄力技时 `charge_capability` 仍返回 `None`（池的 `None` 语义不变）。

        本入口按**增量**设计：正数只加上限；负数把 bonus 压到 0 并按同一道
        ``min(points, cap)`` 夹点数（走 :meth:`_trim_charge_pool`，与 ``gain_charge`` /
        ``spend_charge`` / ``reduce_charge_cap`` 同一份判据）。返回值 = **bonus 有没有变**
        （``False`` = amount 为 0，或负数把 bonus 夹在 0 没变）；点数若被夹会照常落
        ``charge_point`` delta（由 ``_trim_charge_pool`` 发）。
        """
        if int(amount) == 0:
            return False
        player = self.state.player(seat)
        before = int(player.charge_cap_bonus)
        after = max(0, before + int(amount))
        if after == before:
            return False
        player.charge_cap_bonus = after
        if after < before:
            self._trim_charge_pool(frame, seat)
        return True

    def reduce_hp_max(self, frame: Frame, seat: int, amount: int = 1) -> Control:
        """**减体力上限**（唯一入口；bingshi-shi-zhonghui 票 06 起是**压帧**入口）。

        推一个 ``FrameKind.MAXLIFE`` **事件帧**（帧私有 ``direction = MAXLIFE_DECREASE``、
        ``amount``、``before_hp`` / ``before_max`` 快照、``source`` = 调用帧的来源），
        三步见 :data:`~sgs.engine.steps.MAXLIFE_STEPS`：① 派发
        ``MAXLIFE_DECREASE_BEFORE`` → ② 落上限 + ``hp_max_change`` + 夹体力 / 0 档直接死亡
        → ③ 派发 ``MAXLIFE_DECREASE_AFTER``（**在 DEATH 帧之前**）。

        规则（§四 4.15「体力上限变化」）：
        - 减上限**不会**自动回血（体力值不因上限变小而上升）；
        - 体力**始终不得超过体力上限**：减上限后若体力高于新上限，同步下调到新上限
          （规则 L436–437 只写了"减上限前满体力"那一档；用户 2026-11-14 裁定任何情况都夹）；
        - **上限减为 0**（L431–433）：体力值**调整为 0**（不看减之前是否满），**不进入濒死**、
          不能进行濒死结算，而是**直接死亡**（走 :meth:`pass_away`：无伤害来源、无 killer、
          无死亡奖惩）。**不兜底**（用户 2026-11-07）：兜底只允许来自牌面**明写的前置条件**。

        **返回值 = ``Control``，不再是 delta**：压了帧 ⇒ ``"stay"``（调用方必须让出，
        帧跑完后再重入剩余段）；目标已阵亡 ⇒ ``None``（不压帧、零变化）。delta 由帧的
        ``maxlife_apply`` 发，``hp_max_change`` 的 ``frame_id`` 因此指向 ``MAXLIFE`` 帧
        （既有减上限技能的记录坐标变化 = E1）。

        **调用点的两条纪律**（`CODING_STANDARDS.md` §3 / §3.1）：帧私有游标必须**先落**，
        再调本方法；返回 ``"stay"`` 就 ``return "stay"``——否则续跑会重复减上限。
        ``MAXLIFE_HP_LOSS_KEY``（实际掉了几点）由帧写在**子帧**上，调用方读不到，
        要读它的钩子挂 ``MAXLIFE_DECREASE_AFTER``。
        """
        if amount < 1:
            raise ValueError(f"减体力上限的幅度必须是正整数，收到 {amount!r}")
        player = self.state.player(seat)
        if not player.alive:
            # 已阵亡者不写上限（授予口，dead-actor-in-flight 票 01）：不压帧、零变化。
            return None
        self.push_frame(
            FrameKind.MAXLIFE,
            {
                "target": seat,
                "targets": (seat,),
                "direction": MAXLIFE_DECREASE,
                "amount": int(amount),
                "before_hp": int(player.hp),
                "before_max": int(player.hp_max),
                "source": frame.data.get("source"),
            },
            timing=Timing.MAXLIFE_DECREASE_BEFORE,
        )
        return "stay"

    def apply_hp_max_change(
        self, frame: Frame, seat: int, value: int
    ) -> HpMaxChangeDelta | None:
        """把座位 ``seat`` 的**体力上限**写成 ``value`` 并落一条 ``hp_max_change``（票 04）。

        这是 ``FrameKind.MAXLIFE`` 帧的**唯一写入口**（步骤函数经它写，见
        :func:`~sgs.engine.steps.maxlife_apply` / :func:`~sgs.engine.steps._apply_hp_max_decrease`）。
        与 :meth:`apply_hp_change` 同姿态：目标值由调用帧算好（加 / 减在步骤里按
        ``direction`` 算），本方法只负责写与记录。

        ``amount`` = **幅度**（恒正），方向由 ``before`` / ``after`` 读出。

        **不动体力**：加 / 减上限本身都不回血；减上限后体力若高于新上限，由减侧的内部
        步骤（``steps._apply_hp_max_decrease``）另发一条 ``hp_change`` 夹到新上限
        （用户 2026-11-14 裁定：任何情况都夹，不再限于"减上限前满体力"那一档；
        规则 §4.15 只写了后者）。

        **已阵亡者不写上限**（授予口，dead-actor-in-flight 票 01）：返回 ``None``、
        不发 delta。``steps.maxlife_apply`` 不看返回值（写完即可），故零副作用。
        """
        if not self.state.player(seat).alive:
            return None
        player = self.state.player(seat)
        before = player.hp_max
        player.hp_max = value
        delta = HpMaxChangeDelta(
            seat=seat, before=before, after=value, amount=abs(value - before)
        )
        self.emit_delta(delta, frame_id=frame.frame_id, depth=self.stack.depth)
        return delta

    def raise_hp_max(self, seat: int, amount: int = 1) -> Frame:
        """**加体力上限**（票 04 的通用写入口；杜预【灭吴】一类将来直接用）。

        推一个 ``FrameKind.MAXLIFE`` **事件帧**（帧私有 ``direction`` + ``amount``），
        三步见 :data:`~sgs.engine.steps.MAXLIFE_STEPS`：① 派发
        ``MAXLIFE_INCREASE_BEFORE`` → ② 落上限 + ``hp_max_change`` → ③ 派发
        ``MAXLIFE_INCREASE_AFTER``。方向由**入口**（本方法）决定，幅度只能是正整数——
        别用负值绕进减侧（减侧入口是 :meth:`reduce_hp_max`，它也压同一张帧，但返回
        ``Control`` 而不是帧）。

        **不同步体力**（只有减侧会在体力高于新上限时夹到新上限）："增加上限并回复一点体力"
        的回复是技能的第二段，走既有回复原语（``RECOVER`` 帧），本方法不替调用方回血。

        返回值 = 新压入的帧（调用方通常紧接着 ``return "stay"``，让引擎先把这一帧跑完）。
        帧外事件 ⇒ 无来源；存在承载帧时 ``push_frame`` 会把 ``return_to`` 记成父帧 + 时机。
        """
        if amount < 1:
            raise ValueError(f"加体力上限的幅度必须是正整数，收到 {amount!r}")
        return self.push_frame(
            FrameKind.MAXLIFE,
            {
                "target": seat,
                "targets": (seat,),
                "direction": MAXLIFE_INCREASE,
                "amount": amount,
            },
            timing=Timing.MAXLIFE_INCREASE_BEFORE,
        )

    def note_drawn_true_name(self, name: str) -> bool:
        """把一张**被抽走**的武将牌真名记进状态（票 05；票 02 §4.5 E1 / E3）。

        "抽走"的写入唯一入口（本票没有调用者；票 07 的 ``draw_hero_cards`` 抽到即调它）：
        真名进 :attr:`GameState.drawn_true_names`（**抽走序**、去重），于是同一钩子 ``"stay"``
        后的复跑不会再抽到它。返回值 = 状态真的变了吗（已记过 ⇒ ``False``，幂等）。

        **只落状态**：不发 delta、不进记录流（见该字段的文档）；"在场"那一半不在这里写，
        由 :func:`sgs.skills.blocked_true_names` 从座位派生。没有初始化点（E5）。
        """
        names = self.state.drawn_true_names
        if name in names:
            return False
        self.state.drawn_true_names = (*names, name)
        return True

    def release_drawn_true_name(self, name: str) -> bool:
        """把一个真名**放回**武将牌堆（票 05；票 02 §4.5 E3 的"解除"入口）。

        用途是左慈重置一类"被抽走的武将牌回到堆里"的效果（本票暂无载体，构造测试钉形状）。
        与 :meth:`note_drawn_true_name` 同姿态：**只落状态**，不发任何东西（无 delta / 记录）。

        **幂等**：名字不在 :attr:`GameState.drawn_true_names` 里 ⇒ 返回 ``False`` 且状态一个
        字节都不动。它**不**碰"在场"那一半：座位的真名由
        :func:`sgs.skills.blocked_true_names` 从存活 / 死亡结算窗口派生，释放入口只管抽走的那一半。
        """
        names = self.state.drawn_true_names
        if name not in names:
            return False
        self.state.drawn_true_names = tuple(one for one in names if one != name)
        return True

    def draw_hero_cards(self, count: int) -> tuple[str, ...]:
        """从**未加入游戏的武将牌堆**里抽 ``count`` 张武将牌（票 07；票 02 §4.2 B1）。

        两段随机、一条专用子流（:data:`sgs.engine.rng.HERO_CARDS_SUBSTREAM`，懒取）：

        1. **真名段**：池 = ``enabled_hero_ids()`` 的真名投影 −
           :func:`sgs.skills.blocked_true_names`（已抽走的 ∪ 在场 / 死亡结算窗口内的），
           按**真名字符串升序**排定后洗一次、取前 ``count`` 个——**无放回**，真名两两不同。
           排序是确定性要求：真名集合的迭代序不能进随机序列。
        2. **版本段**：每个抽到的真名，在它的**全部启用版本**里均匀抽一版（版本序 =
           ``enabled_hero_ids()`` 的数据文件序，确定性）。真名只有一版时
           ``randbelow(1)`` 不消耗随机位。

        抽到的真名**当场**逐个写进 :attr:`GameState.drawn_true_names`（立刻进屏蔽集合 ⇒
        同一局里任何一次重入 / 再次抽取都不会重发它），故本方法**不幂等**：再调一次抽的是
        下一批。调用方（技能）要把"这次抽到哪几张"存进帧私有数据，重入时读它而不是再抽
        （`CODING_STANDARDS.md` §3）；本方法保证的是"抽到即入集合"这一半。

        返回 ``(hero_id, ...)``（**抽到的先后序**）；池不足 ⇒ 结果短于 ``count``；池空 ⇒
        ``()``。**不落记录、不发 delta**（武将牌不是牌，见票 05 的字段文档），"展示次数"
        也不由这里决定（票 01 的分母恒为 3）。
        """
        if isinstance(count, bool) or not isinstance(count, int):
            raise ValueError(f"抽取张数必须是整数，得到 {type(count).__name__}")
        if count < 0:
            raise ValueError(f"抽取张数不能为负，得到 {count!r}")
        if count == 0:
            return ()
        if self._hero_cards is None:
            self._hero_cards = hero_cards_stream(self._seed)
        stream = self._hero_cards
        blocked = blocked_true_names(self.state)
        versions_of = _enabled_true_name_versions()
        pool = sorted(name for name in versions_of if name not in blocked)
        if not pool:
            return ()
        stream.shuffle(pool)
        drawn: list[str] = []
        for true_name in pool[:count]:
            versions = versions_of[true_name]
            drawn.append(versions[stream.randbelow(len(versions))])
            self.note_drawn_true_name(true_name)
        return tuple(drawn)

    def gain_avatar_cards(self, seat: int, hero_ids: tuple[str, ...]) -> int:
        """把抽到的武将牌放进 ``seat`` 的**化身库**（shan-baozuoci 票 02 的唯一写入口）。

        ``hero_ids`` 来自 :meth:`draw_hero_cards`（抽到即已写进 ``drawn_true_names``，
        本局不可再抽）；本方法只负责"这些牌在这个座位手里"。已持有同一张 ⇒ 跳过
        （幂等），返回值 = 真的加进去几张。**不发 delta、不进记录流**：武将牌不是游戏牌，
        没有 JSON 读者（与 ``drawn_true_names`` 同姿态）。

        左慈【新生】在受伤后调它一张；【化身】开局调它两张。
        """
        player = self.state.player(seat)
        added = 0
        for hero_id in hero_ids:
            if hero_id in player.avatar_cards:
                continue
            player.avatar_cards.append(hero_id)
            added += 1
        return added

    def remove_avatar_cards(self, seat: int, hero_ids: tuple[str, ...]) -> tuple[str, ...]:
        """把 ``seat`` 化身库里**指定**的武将牌移去并解除禁用（jie-shan-batch 票 04 的写入口）。

        界左慈【化身】② 选项 2（「移去至多两张不为亮出的“化身”牌」）的落点：逐张
        ``release_drawn_true_name``（那几张牌回到**武将牌堆**、真名解除禁用 ⇒ 之后还能再被
        抽到），再从 :attr:`~sgs.state.Player.avatar_cards` 里摘掉；**其余牌的持有与禁用原样
        不动**（这是它与 :meth:`clear_avatar_cards` 的差别）。返回值 = 真的被移去的武将牌 id
        （按 ``hero_ids`` 的顺序；库里没有的 / 重复的 id 跳过）。**不发 delta、不进记录流**
        （与 ``gain_avatar_cards`` / ``clear_avatar_cards`` 同姿态）。

        **失效（无效）不走这里**：被无效不影响化身库（tips 3 的括号）。
        """
        player = self.state.player(seat)
        removed: list[str] = []
        for hero_id in hero_ids:
            if hero_id in removed or hero_id not in player.avatar_cards:
                continue
            hero = hero_by_id(hero_id, pack_id=self.state.pack_id)
            if hero is None:
                raise ValueError(f"化身库里的 {hero_id!r} 不是已知武将：无法解除禁用")
            self.release_drawn_true_name(hero.true_name)
            removed.append(hero_id)
        if removed:
            player.avatar_cards[:] = [
                hero_id for hero_id in player.avatar_cards if hero_id not in removed
            ]
        return tuple(removed)

    def clear_avatar_cards(self, seat: int) -> tuple[str, ...]:
        """清空 ``seat`` 的**化身库**并**解除禁用**（shan-baozuoci 票 02 的唯一写入口）。

        左慈 tips 3："失去这个技能时（不包括无效），清空化身库，把所有的化身牌解除禁用"
        ——本方法逐张 ``release_drawn_true_name``（它们重新回到"未加入游戏的武将牌堆"），
        再清空 :attr:`~sgs.state.Player.avatar_cards`。返回值 = 被清掉的武将牌 id（清空序）；
        库本来就是空 ⇒ ``()`` 且状态一个字节都不动。

        **失效（无效）不走这里**：被无效不影响化身库（tips 3 的括号）。
        """
        player = self.state.player(seat)
        released = tuple(player.avatar_cards)
        for hero_id in released:
            hero = hero_by_id(hero_id, pack_id=self.state.pack_id)
            if hero is None:
                raise ValueError(f"化身库里的 {hero_id!r} 不是已知武将：无法解除禁用")
            self.release_drawn_true_name(hero.true_name)
        player.avatar_cards.clear()
        return released

    def note_damage_dealt(self, seat: int) -> bool:
        """记"``seat`` 本回合**造成过伤害**"的座位级事实（M6 票 06 的【诛害】判据）。

        写入唯一入口：伤害数值定稿且 > 0、未被防止、有来源时由
        :func:`~sgs.engine.steps.damage_finalize_amount` 调一次。作用域 = **本回合**：
        :meth:`_clear_turn_effects` 在回合末把所有座位的这一位清掉（无论伤害是谁造成的），
        故"本回合造成过伤害"只覆盖当前回合。**不发 delta**（与 ``luoyi_active`` 同姿态：
        没有 JSON 读者，回放按同一条伤害结算重建）。返回值 = 状态真的变了吗。
        """
        player = self.state.player(seat)
        if player.damage_dealt_this_turn:
            return False
        player.damage_dealt_this_turn = True
        return True

    def note_turn_discard(self, seat: int, cards: tuple[CardRef, ...]) -> int:
        """记"这一批牌是 ``seat`` **本回合弃置过**的"（【定品】判据；返回值 = 新记下的条数）。

        写入点 = :meth:`move_in_frame` 的 ``reason is DISCARD`` 分支——**与
        ``discarded_this_turn`` 同一行**，故"谁弃置的"口径也同一份：``actor`` 是弃置者，
        自己被【过河拆桥】拆掉 / 被别人弃置**不算**"你弃置"（与【罪论】的用户裁定一致，
        也是非界陈群一手「不能是**你**本回合使用或弃置过的类型」的主语）。

        大类读内容包；查不到大类的牌不记（与 :meth:`_note_turn_card` 同一条 fail-closed）。
        同一 ``card_id`` 只记一次（首次出现序）。**不发 delta**（回放按同一批搬牌重建）。
        """
        entries = self.state.player(seat).turn_card_entries
        added = 0
        for card in cards:
            category = card_category(self.state.pack_id, card.type)
            if category is None:
                continue
            if any(entry_id == card.card_id for entry_id, _ in entries):
                continue
            entries.append((card.card_id, category.value))
            added += 1
        return added

    def exempt_turn_card(self, seat: int, card_id: int) -> bool:
        """把 ``card_id`` 从"本回合使用或弃置过"的记录里**撤回**（【定品】♥ 分支的唯一入口）。

        牌面：「♥️，你本次以此法弃置的牌**不计入**弃置过的限制」。撤回的是**这一张**、
        不是它那个大类——见 ``Player.turn_card_entries`` 的注释（只存大类会过度放行）。
        幂等：条目不存在（构造局面直接调 / 重入）⇒ 返回 ``False``，不抛错。
        """
        entries = self.state.player(seat).turn_card_entries
        for index, (entry_id, _) in enumerate(entries):
            if entry_id == card_id:
                del entries[index]
                return True
        return False

    def arm_jie_benxi(self, seat: int, amount: int) -> None:
        """界吴懿移动版【奔袭】的落位（jie-yijiang-2014-wuyi-caozhen 票 01）。

        ``amount`` = 这一步弃置的牌数（X ≥ 1）。同时记下当下的 :attr:`GameState.phase_seq`
        ——「本阶段」的有效性由它惰性判定（下一个出牌阶段序号一变，减距离与加成一起失效）。
        **不发 delta**：与 ``fengpo_used`` / ``sidi_marks`` 同姿态。
        """
        player = self.state.player(seat)
        player.jie_benxi_x = int(amount)
        player.jie_benxi_seq = int(self.state.phase_seq)
        player.jie_benxi_armed = True
        player.jie_benxi_card = 0
        player.jie_benxi_dealt = False

    def consume_jie_benxi(self, seat: int, card_id: int) -> bool:
        """【奔袭】的加成被**这张牌**消费掉（``USE_ON_USE``；用过即失效，不再等下一张）。

        幂等：已经不是 armed ⇒ 返回 ``False``（同一次使用重入不重记）。
        """
        player = self.state.player(seat)
        if not player.jie_benxi_armed:
            return False
        player.jie_benxi_armed = False
        player.jie_benxi_card = int(card_id)
        player.jie_benxi_dealt = False
        return True

    def clear_jie_benxi(self, seat: int) -> None:
        """清掉【奔袭】的全部落位（**出牌阶段结束时**、与其它"本阶段"字段同一收尾点）。"""
        player = self.state.player(seat)
        player.jie_benxi_x = 0
        player.jie_benxi_seq = -1
        player.jie_benxi_armed = False
        player.jie_benxi_card = 0
        player.jie_benxi_dealt = False

    def note_jie_benxi_dealt(self, seat: int) -> None:
        """记"消费那张牌造成过伤害"（本次使用的一次事实，不逐点）。"""
        self.state.player(seat).jie_benxi_dealt = True

    def set_sidi_mark(self, seat: int, predicted: int, target: int) -> None:
        """写一条【司敌】预测（界曹真移动版；jie-yijiang-2014-wuyi-caozhen 票 03）。

        **写入唯一入口**：``seat`` = 曹真，``predicted`` = 被他预测的角色，``target`` = 他预测
        "那个人下一张牌会指定的唯一目标"。同键覆盖（Q5 已把"重复指定同一人"挡在候选阶段）。
        **不发 delta**：预测目标只在引擎侧（用户 Q6），公开面是那枚「司敌」标记。
        """
        self.state.player(seat).sidi_marks[int(predicted)] = int(target)

    def clear_sidi_mark(self, seat: int, predicted: int) -> bool:
        """清掉 ``seat`` 对 ``predicted`` 的那条预测（② 判定那一刻**中没中**都清）。

        幂等：本来就没有 ⇒ 返回 ``False``。
        """
        return self.state.player(seat).sidi_marks.pop(int(predicted), None) is not None

    def near_death_in_flight(self) -> bool:
        """此刻场上**有没有濒死流程在飞**（栈上有没有 ``NEAR_DEATH`` 帧）。

        只读助手（界曹真【司敌】② 的「若此时场上没有任何角色处于濒死状态」）：
        「处于濒死状态」按规则 4.17（``详细规则`` L478–L498）= **正在走濒死流程**，而
        L496–L497 明写同一时机不可能有两名以上角色同时处于濒死 ⇒ 判据就是"栈上有没有
        那个帧"。纯新增读取口，不改任何既有路径。
        """
        return any(frame.kind is FrameKind.NEAR_DEATH for frame in self.stack.frames)

    def near_death_active_for(self, seat: int) -> bool:
        """``seat`` 此刻是不是**正处在一幕还没收口的濒死结算里**（zhujun 票 04 的护栏）。

        判据 = 栈上有一帧 ``NEAR_DEATH``、它的 ``target`` 是 ``seat``、且**还没进到**
        ``near_death_after``（``settled`` 位）。与 :meth:`near_death_in_flight` 的差别是
        按座位收窄 + 认"这一幕是否已经收口"：后者回答"场上有没有濒死流程"（司敌的判据），
        这里回答"这一位**这一次**濒死结算还能不能重开"。

        用户 2026-12-02 签的改进条例（**明确偏离官方移动版**，见
        `.scratch/shiji-yan-zhujun/issues/04-jujiang-timing.md`）：官方在濒死中再受伤会
        **重复派发**「进入濒死状态」的一系列时点（B 站"濒死嵌套无限绝境再现江湖"），我们
        改成"进行中的那一幕不重开、体力继续扣减、由同一幕收口"；濒死帧一进
        ``near_death_after`` 就置帧私有 ``settled=True``，此后再受伤照常开**新的**濒死
        （拒降把救回的人再打回 0 属于这一档）。

        纯新增读取口：没有整肃 / 拒降的对局里，``settled`` 只在
        :func:`~sgs.engine.steps.near_death_after` 写、本条只在
        :func:`~sgs.engine.steps.life_decrease_trigger_near_death` 读。
        """
        return any(
            frame.kind is FrameKind.NEAR_DEATH
            and int(frame.data.get("target", -1)) == int(seat)
            and not frame.data.get("settled")
            for frame in self.stack.frames
        )

    def bar_dingpin_target(self, seat: int, target: int) -> bool:
        """把 ``target`` 记进"本回合不能再对其发动【定品】"的禁令（【定品】黑色判定分支）。

        幂等：已经禁过 ⇒ 返回 ``False``（不重复追加）；列表保持座位升序，便于断言。
        **不发 delta**（回放按那次发动的判定结果重建）。
        """
        targets = self.state.player(seat).dingpin_barred_targets
        if target in targets:
            return False
        targets.append(target)
        targets.sort()
        return True

    def note_damage_taken(self, seat: int) -> int:
        """记"``seat`` 本回合**受到伤害**"的次数（jushou-lusu 票 01 的【矢北】判据；Q2 签）。

        写入唯一入口：伤害数值定稿且 > 0、未被防止时由
        :func:`~sgs.engine.steps.damage_finalize_amount` 调一次——**每个伤害事件 +1，不是
        逐点**（一次 2 点伤害只算一次）。与 :meth:`note_damage_dealt` 同一位置、同一姿态，
        差别只有两处：记的是**挨打**那一侧，且**不看有没有来源**（【闪电】一类无来源伤害
        照样是"受到伤害"）。作用域 = **本回合**：:meth:`_clear_turn_effects` 在回合末把
        所有座位的这一位清零。**不发 delta**（没有 JSON 读者，回放按同一条伤害结算重建）。
        返回值 = 记完之后的次数。

        M6 之后（shiji-zhi 票 03）：同一写点顺手置**整局**事实
        :attr:`~sgs.state.Player.damage_taken_ever`（永不复位，【天翊】的觉醒条件读它）。
        """
        player = self.state.player(seat)
        player.damage_taken_this_turn += 1
        player.damage_taken_ever = True
        return player.damage_taken_this_turn

    def set_chained(self, frame: Frame | None, seat: int, chained: bool) -> bool:
        """写一个座位的**横置**状态并落一条 ``chained_change``（M5-03 的唯一写入口）。

        返回值 = 状态真的变了吗。铁索连环的 toggle 与属性伤害的"结算后立即重置"都经这里，
        故"重置在伤害事件内、先于 `DAMAGE_AFTER_TAKE`"由**调用点**决定，这里只管写状态 +
        记 delta：``frame`` 是承载帧（重置 = LIFE_DECREASE 帧，记录流里因此与那条
        ``hp_change`` 同帧），帧外写状态时为 ``None``（记录坐标 ``frame_id = 0``）。

        **值真的变了 ⇒ 一次 ``STATE_CHAINED`` 事件**（chenqun-guyong 票 03；用户 2026-11-09
        签 Q-W2 = 读法一）：幂等的同值写入在**上面那行就返回**，不落 delta、也不是事件；
        变化则把事件排进 :attr:`_state_pending`（惰性：没有注册实例时连记录都不落），由
        :meth:`_flush_pending_state` 在下一条 ``_step`` 派发。一趟【铁索连环】横置两个座位
        = **两次** ``set_chained`` = 两个事件（一个座位一次）。
        """
        player = self.state.player(seat)
        if chained and not player.alive:
            # 授予口：已阵亡者不获得新状态（清回 False 是取走，照旧）。
            return False
        if player.chained == chained:
            return False
        if chained:
            # 写前否决（bug-batch-2026q5 票 00 / 陆抗【谦节】「当你横置时，防止之」）：
            # 状态、delta、STATE_CHAINED 事件一律不产生——事后写回 False 会多一条
            # chained_change，铁索演出也会闪一次，故否决必须做在写之前。
            guard = ModifierContext(subject=seat)
            if apply_modifiers(
                ModifierPoint.CHAIN_PREVENT, self.state, guard, False
            ):
                prevented_by = guard.flags.get("chain_prevent")
                if isinstance(prevented_by, str) and prevented_by:
                    self.announce_skill(seat, prevented_by)
                return False
        player.chained = chained
        change = ChainedChangeDelta(seat=seat, chained=chained)
        self.emit_delta(
            change,
            frame_id=(frame.frame_id if frame is not None else 0),
            depth=self.stack.depth,
        )
        self._queue_state_event(frame, Timing.STATE_CHAINED, change)
        return True

    def set_flipped(self, frame: Frame | None, seat: int, flipped: bool) -> bool:
        """写一个座位的**翻面**状态并落一条 ``flipped_change``（翻面机制的唯一写入口）。

        返回值 = 状态真的变了吗。两处调用点：①技能效果把武将牌翻过去（【据守】的
        "然后翻面"是 **toggle**：正 → 背、背 → 正）；②回合环在"回合开始前"把背面朝上的
        角色翻回正面（规则集 13.2 的固定流程，帧外 ⇒ ``frame=None``，记录坐标 0）。

        与 :meth:`set_chained` 同形：状态 + 一条 delta，"回放可重建"不靠调用点自觉。

        **值真的变了 ⇒ 一次 ``STATE_FLIPPED`` 事件**（chenqun-guyong 票 03 / Q-W2 读法一）：
        幂等写不是事件；而 ② 那种**规则固定流程**的翻回正面**算**一次事件（读法二被否掉）。
        事件与 :meth:`set_chained` 走同一条惰性队列。
        """
        player = self.state.player(seat)
        if flipped and not player.alive:
            # 授予口：已阵亡者不获得新状态（翻回正面是取走，照旧）。
            return False
        if player.flipped == flipped:
            return False
        player.flipped = flipped
        if player.realm_id is not None and self._realm_exits_on_flip(player.realm_id):
            # 魔境随**拥有者的下一次实际翻面**退出（mo-realm 票 02：今天只有幽思境声明
            # `exits_on_owner_flip`，Q1 / spec §2.1）：翻回正面、跳过回合前的自动翻回同样算
            # ——判据就是"状态真的变了"（幂等写在前一行已经早退）。必须是**先退出、后派发**：
            # STATE_FLIPPED 的钩子（【维清】①的摸牌）会让人当场入境，那一次入境不能被这一次
            # 翻面清掉。
            self.leave_realm(frame, seat, reason=RealmExitReason.FLIPPED)
        change = FlippedChangeDelta(seat=seat, flipped=flipped)
        self.emit_delta(
            change,
            frame_id=(frame.frame_id if frame is not None else 0),
            depth=self.stack.depth,
        )
        self._queue_state_event(frame, Timing.STATE_FLIPPED, change)
        return True

    # -- 魔境的引擎状态与生命周期（mo-realm 票 02；用户 2026-12-15 裁定 Q1 / Q3 / Q17）----

    def _realm_definition(self, realm_id: str | None) -> Any:
        """魔境 id → 那条 ``carrier=REALM`` 的效果定义（没有这条定义 ⇒ ``None``）。"""
        if realm_id is None:
            return None
        return CATALOG.get(realm_id)

    def _realm_decl(self, realm_id: str | None) -> Any:
        """魔境 id → 它的 :class:`~sgs.skills.catalog.RealmDecl`（没有声明 ⇒ ``None``）。"""
        definition = self._realm_definition(realm_id)
        return getattr(definition, "realm", None) if definition is not None else None

    def _realm_exits_on_flip(self, realm_id: str | None) -> bool:
        """这条魔境是不是**随拥有者实际翻面**退出（今天只有幽思境声明它）。"""
        decl = self._realm_decl(realm_id)
        return bool(decl is not None and decl.exits_on_owner_flip)

    def enter_realm(self, frame: Frame | None, seat: int, realm_id: str) -> bool:
        """让 ``seat`` 进入魔境 ``realm_id``（魔境的**唯一入境口**；mo-realm 票 02）。

        - **同 id 幂等**：已经在同一种魔境里 ⇒ ``False``、零副作用（重复触发不会重播进境）；
        - **后进替换先进**（Q1 A / Q17）：旧境先按**正常退境流程**结束（跑旧境的退境效果），
          再落新 id；一个座位同时只有一种魔境；
        - 新境取一个**全局递增**的入境序号（:attr:`GameState.realm_seq`），写进
          :attr:`Player.realm_order`；
        - 落槽之后立刻跑那条定义的进境副作用（``RealmDecl.enter``：鸷烈境的
          ``suppress_skills``，Q16 = 进 / 退境副作用、不进同时机队列）。

        已阵亡者不能入境（与 :meth:`grant_skill` 同姿态）。返回 ``True`` = 真的进了境。
        """
        player = self.state.player(seat)
        if not player.alive:
            return False
        if player.realm_id == realm_id:
            return False
        if player.realm_id is not None:
            self.leave_realm(frame, seat, reason=RealmExitReason.REPLACED)
        self.state.realm_seq += 1
        player.realm_id = realm_id
        player.realm_order = self.state.realm_seq
        decl = self._realm_decl(realm_id)
        if decl is not None and decl.enter is not None:
            decl.enter(self, frame, int(seat))
        return True

    def leave_realm(
        self, frame: Frame | None, seat: int, *, reason: RealmExitReason
    ) -> bool:
        """``seat`` 退出它当前的魔境（魔境的**唯一退境口**；mo-realm 票 02）。

        替换、拥有者死亡、其他角色确认死亡、拥有者实际翻面**都走这一个出口**，各自只跑
        一次：先清槽（清掉 id、入境序归 0），再跑那条定义的退境副作用（``RealmDecl.exit``
        ——鸷烈境的 ``clear_suppression`` + 清其他座位同源"凶" + 播报退境）。不在任何魔境
        里 ⇒ ``False``、零副作用（同一个点被重入也只会跑一次）。``reason`` 见
        :class:`~sgs.skills.RealmExitReason`（退境副作用据此分档，比如拥有者本人死亡不播报）。
        """
        player = self.state.player(seat)
        realm_id = player.realm_id
        if realm_id is None:
            return False
        player.realm_id = None
        player.realm_order = 0
        decl = self._realm_decl(realm_id)
        if decl is not None and decl.exit is not None:
            decl.exit(self, frame, int(seat), reason)
        return True

    def exit_realms_on_death(self, frame: Frame, target: int) -> None:
        """一名角色**确认死亡** ⇒ 魔境的死亡退境（mo-realm 票 02 / Q16；与 ``DEATH_BEFORE_START`` 同一时点）。

        - 死者**本人**的魔境：死亡清理（``OWNER_DEATH``，对所有魔境成立）；
        - **其他**角色的魔境：只有声明了 ``exits_on_other_death`` 的那一种退出（今天只有
          鸷烈境：任意其他角色确认死亡即退境），按座位序逐个走 :meth:`leave_realm`。

        濒死后被救回不进死亡段 ⇒ 这里不会被调用（"濒死不退境"照旧）。不作裁定、不提问
        （进 / 退境副作用不是同时机候选，Q16）。
        """
        for player in tuple(self.state.players):
            if player.realm_id is None:
                continue
            seat = int(player.seat)
            if seat == int(target):
                self.leave_realm(frame, seat, reason=RealmExitReason.OWNER_DEATH)
                continue
            decl = self._realm_decl(player.realm_id)
            if decl is not None and decl.exits_on_other_death:
                self.leave_realm(frame, seat, reason=RealmExitReason.OTHER_DEATH)

    # -- 状态位写入口的事件派发（chenqun-guyong 票 03：STATE_FLIPPED / STATE_CHAINED）----

    def _queue_state_event(
        self, frame: Frame | None, timing: Timing, change: StateChange
    ) -> None:
        """把一次**真的变了**的状态位写入排进 :attr:`_state_pending`（懒：没有载体就零动作）。

        惰性守卫 = :func:`~sgs.skills.timing_hooks_present`（与 ``ROUND_START`` / 帧外阶段体
        同一条判据）：当前局面没有注册在 ``timing`` 上的钩子 ⇒ **一条记录都不落**，标准
        47 条金录像因此逐字节不变（E1 的判据 = ``tools/check_goldens.sh``）。有载体时才把
        这次事件排进队列，记录与钩子都由 :meth:`_flush_pending_state` 在下一条 :meth:`_step`
        的开头一起落。

        **为什么排队而不内联派发**：写入口是别人也在用的共享原语（据守 / 定品 / 涅槃 /
        铁索 / 属性伤害重置 / 回合环……共 11 个调用点），内联派发会让每个调用点都要透传
        ``"stay"``，且 toggle 类调用点（``not 当前值``）在挂起重入时会**再翻一次**。
        排队把"挂起 / 续跑"整个搬进 :meth:`_step`，调用点一字不改。

        ``source`` 取承载帧的 ``source``（"这次是谁引起的"），``frame=None`` ⇒ ``None``
        （回合环的翻回正面没有操使者）。载荷 = 写入口那条 delta 本身
        （:data:`~sgs.skills.STATE_CHANGE_KEY`），钩子从中读座位与**新值**。时机记录不在这里
        落——它与钩子一起由 :meth:`_flush_pending_state` 补，两者因此在记录流里相邻。
        """
        if not timing_hooks_present(self.state, timing):
            return
        source = frame.data.get("source") if frame is not None else None
        self._state_pending.append(
            _PendingStateEvent(
                timing=timing,
                change=change,
                source=None if source is None else int(source),
            )
        )

    def _flush_pending_state(self) -> None:
        """把排队的状态位事件派发完（:meth:`set_chained` / :meth:`set_flipped` 的派发落点）。

        在 :meth:`_step` 开头、``_flush_pending_move`` 之后调用：上一步已经跑完、下一次询问
        还没发。**第一次**尝试时补一条时机记录 + 建那条不压栈的临时帧；返回 ``"stay"``
        （钩子发问）⇒ 本项留在**队首**、帧上的询问缓存与派发游标都还在，下一条 :meth:`_step`
        从这里接着派发。队列是 FIFO，故同一步里的两次变化各派发一次、按发生先后。

        **钩子压了子帧就停下**：与 ``"stay"`` 同一条契约（"帧真正跑完"才轮到效果的下一段），
        下一条事件排在那条子帧结算完之后，而不是插进它的中途。
        """
        while self._state_pending:
            pending = self._state_pending[0]
            if pending.frame is None:
                seat = pending.change.seat
                self.emit_timing(
                    pending.timing,
                    actor=seat,
                    source=pending.source,
                    targets=(seat,),
                )
                pending.frame = Frame(
                    kind=FrameKind.RESOLVE,
                    data={
                        "source": pending.source,
                        "targets": (seat,),
                        "card": None,
                        STATE_CHANGE_KEY: pending.change,
                        MATCH_ACTOR_KEY: seat,
                    },
                    frame_id=0,
                )
            depth = self.stack.depth
            control = dispatch_timing(self, pending.frame, pending.timing)
            if control == "stay":
                return
            self._state_pending.pop(0)
            if self.pending is not None:
                # 钩子发问了却没回 "stay"（契约上不许，与 _flush_pending_move 同一条兜底）：
                # 停在询问上，绝不在待答状态里继续派发下一条事件。
                return
            if self.stack.depth > depth:
                return

    # -- 废除槽位（lei-batch 票 02 立、lukang-mobile 票 03 改成**逐槽**；用户 2026-11-07）--

    def abolish_slots(
        self, frame: Frame | None, seat: int, slots: tuple[str, ...]
    ) -> Control:
        """**一个废除事件**：这些槽全部进入封印状态；槽里的牌先强制弃置（唯一写入口）。

        用户 2026-11-07 的口径：废除的**状态粒度 = 槽**——雄乱的一次发动 = 一个事件废除
        判定区 3 槽 + 装备区 4 槽（共 7 槽）；决堰的一次发动 = 一个事件废除 1～2 个装备槽。
        ``judge`` / ``equip`` 是**只读的整区兼容名**（= 该区的槽全封），传进来即
        ``ValueError``：它们的并存会让"一次事件"的粒度重新变成区。

        - ``slots`` ⊆ :data:`~sgs.state.SEALED_SLOT_IDS`；重复的槽按一次算；
        - 已经封印的槽是幂等的：新槽为空 ⇒ 零动作；只搬**新槽**里的牌；
        - 搬牌**按来源区归组**（一次 ``move_in_frame`` 只能有一个来源区）：判定区的牌一次、
          装备区的牌一次；判定区只在**三个判定槽全部**进入封印后才整区弃置（今天唯一的
          载体就是 7 槽一次，与既有行为逐字节相同）；
        - 弃置走 ``MoveReason.DISCARD``（**失去牌**派发照常，【连营】/【枭姬】一类钩子会
          被问），因此本方法可能返回 ``"stay"``（挂起）——调用方原样透传；重入时已空的槽
          不再搬、封印位最后一次性落，天然幂等。

        **不发 delta**（lei 票 05 复核）：网页画的是**投影**（``PlayerPublic.sealed_zones``
        → ``sgs_web.projection.visible_snapshot``），每次从状态重算；记录流不含投影，那次
        弃牌移动照常进记录流，故回放按动作重跑即可重建。
        """
        if not slots:
            raise ValueError("废除至少要给一个槽位")
        unknown = [slot for slot in slots if slot not in SEALED_ZONE_IDS]
        if unknown:
            raise ValueError(
                f"不是可废除的槽位：{unknown!r}（闭集 {sorted(SEALED_ZONE_IDS)}；"
                "judge / equip 是整区兼容名，不是状态值）"
            )
        player = self.state.player(seat)
        new_slots = tuple(
            slot for slot in dict.fromkeys(slots) if slot not in player.sealed_zones
        )
        if not new_slots:
            return None
        if frame is None and self.stack.frames:
            # 帧外调用（构造局面 / 引擎自排）：可挂的移动是当前栈顶那一帧。
            frame = self.stack.top
        if frame is None:
            raise ValueError("废除槽位必须先弃置槽里的牌，帧外调用无法搬牌")
        after = (*player.sealed_zones, *new_slots)
        judge_victims: tuple[int, ...] = (
            tuple(player.judge)
            if all(slot in after for slot in JUDGE_SLOTS)
            else ()
        )
        equip_victims: tuple[int, ...] = tuple(
            card_id
            for card_id in player.equip
            if self.state.card(card_id).slot is not None
            and self.state.card(card_id).slot.value in new_slots
        )
        for victims in (judge_victims, equip_victims):
            if not victims:
                continue
            control = self.move_in_frame(
                frame,
                self.state.refs(victims),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=seat,
                actor=seat,
            )
            if control == "stay":
                return "stay"
        player.sealed_zones = tuple(dict.fromkeys((*player.sealed_zones, *new_slots)))
        return None

    def restore_slots(self, frame: Frame | None, seat: int, slots: tuple[str, ...]) -> bool:
        """**恢复**这些槽位（用户 2026-11-05 裁定的「恢复区域」事件的逐槽形态）。

        不搬任何牌（恢复只改状态）；已恢复 / 从未废除 ⇒ 零动作（整体返回 ``False``）。
        """
        del frame
        unknown = [slot for slot in slots if slot not in SEALED_ZONE_IDS]
        if unknown:
            raise ValueError(
                f"不是可恢复的槽位：{unknown!r}（闭集 {sorted(SEALED_ZONE_IDS)}；"
                "judge / equip 是整区兼容名，不是状态值）"
            )
        player = self.state.player(seat)
        kept = tuple(value for value in player.sealed_zones if value not in set(slots))
        if kept == player.sealed_zones:
            return False
        player.sealed_zones = kept
        return True

    def add_marker(
        self,
        frame: Frame | None,
        seat: int,
        *,
        name: str,
        source_seat: int,
        source_skill_id: str,
        count: int = 1,
        max_count: int | None = None,
        effect: str | None = None,
        description: str | None = None,
        payload: int = 0,
    ) -> bool:
        """给 ``seat`` 加一枚/几枚标记（票 06 的唯一写入口）。

        合并键 = ``(name, source_seat, source_skill_id)``：同键相加（有上限则夹住），异键
        追加。每次真实变化发一条 ``marker_change``（绝对值）；没有变化（已达上限等）返回
        ``False`` 且不发 delta。标记是公开事实（投影 ``PlayerPublic.markers``），但投影面
        ``exclude``、不进记录流的询问视角；变化本身经 delta 进记录流。

        ``effect``（lei-shenganning 票 94）：标记**自身的效果**定义 id —— 非空时
        :func:`~sgs.skills.resolve_instances` 会以 ``MARKER`` 载体产出实例（不受技能失效
        影响）。**寿命没有开关**（shan-baozuoci 票 01）：来源失去产生它的技能 / 来源阵亡 /
        目标阵亡三档一律清（2018 官方口径），见 :class:`~sgs.state.Marker`。

        ``payload``（zhujun 票 02）：这枚标记自己的**进度初值**（整肃的位段，布局只在
        :mod:`sgs.skills.zhengsu` 里解释）。只在**新建**那一支写；同键合并那一支不动它
        ——进度是"这一枚标记进行到哪一步"，与"有几枚"是两件事。它不发 delta、不进展示
        载荷（:class:`~sgs.state.Marker.payload` 的说明）。
        """
        if not self.state.player(seat).alive:
            # 授予口：已阵亡者不收标记（dead-actor-in-flight 票 01）；清标记走 remove_marker。
            return False
        player = self.state.player(seat)
        for index, marker in enumerate(player.markers):
            if (
                marker.name == name
                and marker.source_seat == source_seat
                and marker.source_skill_id == source_skill_id
            ):
                limit = marker.max_count
                new_count = marker.count + int(count)
                if limit is not None:
                    new_count = min(new_count, limit)
                if new_count == marker.count:
                    return False
                updated = marker.model_copy(update={"count": new_count})
                player.markers = (
                    player.markers[:index] + (updated,) + player.markers[index + 1 :]
                )
                self._emit_marker_change(frame, seat, updated)
                return True
        if count <= 0:
            return False
        marker = Marker(
            name=name,
            source_seat=source_seat,
            source_skill_id=source_skill_id,
            count=int(count),
            max_count=max_count,
            effect=effect,
            description=description,
            payload=int(payload),
        )
        player.markers = (*player.markers, marker)
        self._emit_marker_change(frame, seat, marker)
        return True

    def remove_marker(
        self,
        frame: Frame | None,
        seat: int,
        *,
        name: str,
        source_seat: int,
        source_skill_id: str,
        count: int | None = None,
    ) -> bool:
        """移去标记（票 06）：``count=None`` 清空该条；否则减 ``count``，减到 0 即清空。"""
        player = self.state.player(seat)
        for index, marker in enumerate(player.markers):
            if (
                marker.name != name
                or marker.source_seat != source_seat
                or marker.source_skill_id != source_skill_id
            ):
                continue
            new_count = 0 if count is None else max(0, marker.count - int(count))
            if new_count == marker.count:
                return False
            if new_count == 0:
                player.markers = player.markers[:index] + player.markers[index + 1 :]
                removed = marker
            else:
                removed = marker.model_copy(update={"count": new_count})
                player.markers = (
                    player.markers[:index] + (removed,) + player.markers[index + 1 :]
                )
            self.emit_delta(
                MarkerChangeDelta(
                    seat=seat,
                    name=name,
                    source_seat=source_seat,
                    source_skill_id=source_skill_id,
                    count=new_count,
                ),
                frame_id=(frame.frame_id if frame is not None else 0),
                depth=self.stack.depth,
            )
            return True
        return False

    def _emit_marker_change(self, frame: Frame | None, seat: int, marker: Marker) -> None:
        self.emit_delta(
            MarkerChangeDelta(
                seat=seat,
                name=marker.name,
                source_seat=marker.source_seat,
                source_skill_id=marker.source_skill_id,
                count=marker.count,
            ),
            frame_id=(frame.frame_id if frame is not None else 0),
            depth=self.stack.depth,
        )

    def _clear_dead_markers(self, frame: Frame, seat: int) -> None:
        """阵亡清标记（票 06；shan-baozuoci 票 01 收成 2018 口径）：死者自己的全清，
        **因死者技能产生的**也全清（不论在谁身上）。

        与死者的弃牌**同一钩子**（:meth:`discard_dead_cards`；用户本轮："梦魇清除时机和
        阵亡后弃置卡牌同一钩子"）。逐条发 ``marker_change(count=0)``；顺序 = 座位序 +
        标记插入序，保同种子逐字节复现。依据 = 官方规则集 2018.3-16 死亡流程 Ⅰ.c
        "棄其所有標記和所有角色因發動其技能獲得的所有標記"（用户 2026-11-13 签"乙"）。
        """
        for player in self.state.players:
            kept: list[Marker] = []
            removed: list[Marker] = []
            for marker in player.markers:
                if player.seat == seat or marker.source_seat == seat:
                    removed.append(marker)
                else:
                    kept.append(marker)
            if not removed:
                continue
            player.markers = tuple(kept)
            for marker in removed:
                self.emit_delta(
                    MarkerChangeDelta(
                        seat=player.seat,
                        name=marker.name,
                        source_seat=marker.source_seat,
                        source_skill_id=marker.source_skill_id,
                        count=0,
                    ),
                    frame_id=frame.frame_id,
                    depth=self.stack.depth,
                )
        self._clear_sidi_marks_of(seat)

    def _clear_sidi_marks_of(self, seat: int) -> None:
        """座位离场 / 失去技能 ⇒ 与它有关的**预测表**条目一并作废（界曹真【司敌】）。

        三档一起清：它自己做的预测（键 = 它）、它被预测（键 = 它）、它是别人预测的目标
        （值 = 它）。**不发 delta**（预测表不进记录流；公开面只有那枚「司敌」标记，而标记
        的清理由 :meth:`_clear_dead_markers` / :meth:`_drop_markers_of_lost_skill` 负责）。
        依据 = `06`（§5「程序化约定与偏离一手」）的"失去技能的清理"纪律（L1265）与 2018
        死亡流程 Ⅰ.c 的同一姿态。
        """
        for player in self.state.players:
            marks = player.sidi_marks
            if not marks:
                continue
            for predicted in tuple(marks):
                if predicted == seat or marks[predicted] == seat or player.seat == seat:
                    marks.pop(predicted, None)

    def set_wine_stacks(self, frame: Frame | None, seat: int, stacks: int) -> bool:
        """写一个座位的【酒】**口数**并落一条 ``wine_change``（唯一写入口；jie-lin-batch 票 02）。

        返回值 = 状态真的变了吗。``active`` 是 ``stacks > 0`` 的投影，两者同一条 delta 原子落盘。
        三处调用点：出牌阶段的【酒】效果置位（RESOLVE 帧，经 :meth:`add_wine_stack` 逐口 +1）、
        下一张【杀】被使用时整笔兑现并清零（USE 帧）、回合末（含回合内阵亡跳段）与下一回合
        开始时的清理（帧外，``frame=None`` → 记录坐标 ``frame_id = 0``）。
        """
        player = self.state.player(seat)
        stacks = max(0, int(stacks))
        active = stacks > 0
        if active and not player.alive:
            # 授予口：已阵亡者不获得【酒】加伤（清回 0 是取走，照旧）。
            return False
        if player.wine_stacks == stacks and player.wine_active == active:
            return False
        player.wine_stacks = stacks
        player.wine_active = active
        self.emit_delta(
            WineChangeDelta(seat=seat, active=active),
            frame_id=(frame.frame_id if frame is not None else 0),
            depth=self.stack.depth,
        )
        return True

    def add_wine_stack(self, frame: Frame | None, seat: int) -> bool:
        """再喝一口【酒】：口数 +1（叠加口径 = 喝几口就加几点；用户 2026-12-13 裁定）。

        与 :meth:`set_wine_active` 同一写入口；返回状态是否真的变了（阵亡者不获得）。
        """
        return self.set_wine_stacks(frame, seat, self.state.player(seat).wine_stacks + 1)

    def set_wine_active(self, frame: Frame | None, seat: int, active: bool) -> bool:
        """兼容入口：``True`` = 至少一口（保留既有口数）、``False`` = 清零（兑现 / 回合末）。

        既有的出牌阶段【酒】效果改走 :meth:`add_wine_stack`；这一条留给"写成某个值"的
        旧调用点与测试构造（``wine_active=True`` 仍按一口读，见 ``start_use`` 的兼容分支）。
        """
        stacks = max(self.state.player(seat).wine_stacks, 1) if active else 0
        return self.set_wine_stacks(frame, seat, stacks)

    def _clear_wine_active(self, seat: int) -> None:
        """把一个座位的【酒】加伤清掉（回合的收尾点与下一回合起点各调一次，幂等）。"""
        player = self.state.player(seat)
        if player.wine_active or player.wine_stacks:
            self.set_wine_stacks(None, seat, 0)

    # 四个座位级布尔技能状态（标准 / 界【裸衣】、【咆哮】②、【诈降】）形状相同：
    # 幂等写入、**不发 delta**、清理点由调用方决定。唯一写入口收在这对 helper 上；
    # 各公开 setter 只保留名字与文档（skills / state.models 的交叉引用仍指向它们）。

    def _set_player_flag(self, seat: int, field: _BooleanPlayerFlag, active: bool) -> bool:
        """写一个座位的布尔技能状态；返回值 = 状态真的变了吗（幂等）。"""
        player = self.state.player(seat)
        if getattr(player, field) == active:
            return False
        setattr(player, field, active)
        return True

    def _clear_player_flag(self, seat: int, field: _BooleanPlayerFlag) -> None:
        """把一个座位的布尔技能状态清掉（清理点由调用方决定，幂等）。"""
        if getattr(self.state.player(seat), field):
            self._set_player_flag(seat, field, False)

    def set_luoyi_active(self, seat: int, active: bool) -> bool:
        """写一个座位的【裸衣】加伤状态（M6 票 01 的唯一写入口；**不发 delta**）。

        与 :meth:`set_wine_active` 同形但少一条 ``wine_change`` 式的事件：本状态没有 JSON
        读者（网页座位卡不读它、记录流不写它），回放按同一条 ``SKILL_ACTIVATION`` 动作
        重跑即可重建。返回值 = 状态真的变了吗；回合末与下一回合起点的清理都走这里，
        因此"置过而没用掉"与"从来没置过"在状态面同形。
        """
        return self._set_player_flag(seat, "luoyi_active", active)

    def _clear_luoyi_active(self, seat: int) -> None:
        """把一个座位的【裸衣】加伤清掉（回合的收尾点与下一回合起点各调一次，幂等）。"""
        self._clear_player_flag(seat, "luoyi_active")

    def set_shuangxiong_judge_color(self, seat: int, color: Color | None) -> bool:
        """写一个座位的【双雄】"本回合判定结果的颜色"（huo-wolong-yanliang 票 02 唯一写入口）。

        写入点 = 双雄自己的判定帧出栈之后（判红 / 判黑都算"若如此做"成立）；回合末由
        :meth:`_clear_turn_effects` 清回 ``None``（作用域 ``TURN``）。**不发 delta**：
        与 ``luoyi_active`` 同姿态——判定牌本身已经进记录流，颜色由它派生，回放按同一条
        ``SKILL_ACTIVATION`` 动作重跑即可重建。返回值 = 状态真的变了吗（幂等）。
        """
        player = self.state.player(seat)
        if player.shuangxiong_judge_color == color:
            return False
        player.shuangxiong_judge_color = color
        return True

    def set_luoyi_until_next_turn(self, seat: int, active: bool) -> bool:
        """写一个座位的**界**【裸衣】"直到你的下个回合开始"加伤状态（M6 票 14 的唯一写入口）。

        与 :meth:`set_luoyi_active` 同形、同样**不发 delta**，但是**另一个字段**：标准版
        裸衣到**本回合结束**（收尾点 :meth:`_turn_after_end`），界版到**你的下个回合开始**
        （§十九 L2051–L2055），清理点因此落在该座位自己的 ``TURN_START``——两者共用一个
        字段会让其中一版的作用域被另一版的收尾点提前抹掉。
        """
        return self._set_player_flag(seat, "luoyi_until_next_turn", active)

    def _clear_luoyi_until_next_turn(self, seat: int) -> None:
        """把界【裸衣】加伤清掉（**只**在该座位自己的 ``TURN_START`` 调，幂等）。"""
        self._clear_player_flag(seat, "luoyi_until_next_turn")

    def set_zhichi_active(self, seat: int, active: bool) -> bool:
        """写一个座位的【智迟】"本回合【杀】/普通锦囊对它无效"状态（票 01 的唯一写入口）。

        与 :meth:`set_luoyi_active` 同形、同样**不发 delta**：状态没有 JSON 读者（网页座位卡
        读的是派生式投影、记录流不写它），回放按同一条 ``SKILL_ACTIVATION`` 动作重跑即可重建。
        返回值 = 状态真的变了吗（幂等）。写入点 = 【智迟】的 ``DAMAGE_AFTER_TAKE`` 强制钩子；
        清理点 = :meth:`_clear_turn_effects`（作用域 = 一个回合，**对所有座位**清）。
        """
        return self._set_player_flag(seat, "zhichi_active", active)

    def _clear_zhichi_active(self, seat: int) -> None:
        """把一个座位的【智迟】状态清掉（回合末 `_clear_turn_effects` 调，幂等）。"""
        self._clear_player_flag(seat, "zhichi_active")

    def set_paoxiao_bonus(self, seat: int, active: bool) -> bool:
        """写一个座位的【咆哮】②"下一次【杀】伤害 +1"待消费标记（M6 票 05 的唯一写入口）。

        与 :meth:`set_luoyi_active` 同形、同样**不发 delta**：状态没有 JSON 读者（网页座位卡
        不读它、记录流不写它），回放按同一条【闪】的应答重跑即可重建。返回值 = 状态真的变了
        吗；回合末与下一回合起点的清理都走这里，故"置过而没用掉"与"从来没置过"在状态面同形。
        "一次性效果不随来源消失撤回"（D9）由**座位级**存储兑现：技能实例失去 / 失效不会
        抹掉这个已经挂上的 +1。
        """
        return self._set_player_flag(seat, "paoxiao_bonus", active)

    def _clear_paoxiao_bonus(self, seat: int) -> None:
        """把一个座位的【咆哮】待消费标记清掉（回合收尾点与下一回合起点各调一次，幂等）。"""
        self._clear_player_flag(seat, "paoxiao_bonus")

    def set_zhaxiang_active(self, seat: int, active: bool) -> bool:
        """写一个座位的界【诈降】"本阶段"效果状态（M6 票 17 的唯一写入口）。

        写入方 = 【诈降】的 ``LIFE_DECREASE_AFTER`` 钩子（"此刻是我的出牌阶段"时置位）；
        清理点 = **该座位的出牌阶段结束**（:meth:`_phase_play_end`，起点再兜一次）——与
        ``slash_in_play_phase`` 的"阶段起点复位"刻意不同：这三条加成必须在阶段结束就消失，
        否则别的回合里被"借刀杀人"被迫使用的【杀】会错误地吃到它们。**不发 delta**：
        与 ``luoyi_active`` 同姿态（没有 JSON 读者，回放按同一次失去体力重建）。
        """
        return self._set_player_flag(seat, "zhaxiang_active", active)

    def _clear_zhaxiang_active(self, seat: int) -> None:
        """把界【诈降】的"本阶段"效果清掉（出牌阶段起止各调一次，幂等）。"""
        self._clear_player_flag(seat, "zhaxiang_active")

    def set_shanjia_no_distance(self, seat: int, active: bool) -> bool:
        """写一个座位的曹纯【缮甲】"本阶段使用牌无距离限制"状态（caochun-jie-wolong 票 01）。

        写入方 = 【缮甲】的 effect（本次弃置的牌里没有锦囊牌时置位）；清理点 = **该座位的
        出牌阶段结束**（:meth:`_phase_play_end`，起点再兜一次）——与
        :meth:`set_zhaxiang_active` **同一作用域、同一套清理点**（"本阶段"的效果必须在阶段
        结束就消失，否则别人的回合里被【借刀杀人】逼出的【杀】会错误地吃到无距离）。
        **不发 delta**：与 ``zhaxiang_active`` 同姿态（没有 JSON 读者，回放按同一次发动重建）。
        """
        return self._set_player_flag(seat, "shanjia_no_distance", active)

    def _clear_shanjia_no_distance(self, seat: int) -> None:
        """把【缮甲】的"本阶段"无距离效果清掉（出牌阶段起止各调一次，幂等）。"""
        self._clear_player_flag(seat, "shanjia_no_distance")

    def set_tianyi_state(self, seat: int, won: bool) -> None:
        """写一个座位的【天义】"本阶段"拼点结果（huo-taishici-xunyu 票 01 的唯一写入口）。

        ``won=True`` ⇒ ``tianyi_won``（三条加成）；``won=False`` ⇒ ``tianyi_lost``
        （本阶段不能**使用**【杀】）。两条互斥，写入时一并落位。

        清理点 = **该座位的出牌阶段结束**（:meth:`_phase_play_end`，``_phase_play_start``
        再兜一次），与 :meth:`set_zhaxiang_active` 同一作用域（牌面写"然后你本阶段…"）。
        **不发 delta**：没有 JSON 读者，回放按同一次拼点重建。
        """
        self._set_player_flag(seat, "tianyi_won", won)
        self._set_player_flag(seat, "tianyi_lost", not won)

    def _clear_tianyi_state(self, seat: int) -> None:
        """把【天义】的"本阶段"拼点结果清掉（出牌阶段起止各调一次，幂等）。"""
        self._clear_player_flag(seat, "tianyi_won")
        self._clear_player_flag(seat, "tianyi_lost")

    def add_yilie_count_bonus(self, seat: int, amount: int) -> None:
        """写陈武董袭【毅烈】① 的"本阶段使用【杀】的次数上限 +N"（背水批·票 01 唯一写入口）。

        读点 = 同一条 ``SkillDef`` 上的 ``Modifier(COUNT_LIMIT)``（与界黄盖【诈降】的同一条
        加式逐字同形）。**清理点只有两处**：该座位的出牌阶段结束（:meth:`_phase_play_end`）
        与 ``_clear_turn_effects`` 兜底——**不**进 ``_phase_play_start`` 的复位段：那个钩子
        一提问就挂起、续跑会重入本步，把刚落下的"本阶段"事实抹掉。**不发 delta**。
        """
        self.state.player(seat).yilie_count_bonus += int(amount)

    def set_yilie_cancel_draw(self, seat: int, active: bool) -> None:
        """写陈武董袭【毅烈】② 的"本阶段【杀】被【闪】抵消时摸一张"待生效位（唯一写入口）。

        读点 = 同一条 ``SkillDef`` 上的 ``Seam(SeamKind.SLASH_CANCELED)``（``forced=True``，
        回调自校"这张【杀】是我用的"）。清理点与 :meth:`add_yilie_count_bonus` 同一处。**不发 delta**。
        """
        self.state.player(seat).yilie_cancel_draw = bool(active)

    def _clear_yilie_state(self, seat: int) -> None:
        """把【毅烈】的两个"本阶段"事实清掉（出牌阶段结束 + 回合末兜底，幂等）。"""
        player = self.state.player(seat)
        player.yilie_count_bonus = 0
        player.yilie_cancel_draw = False

    def set_mou_wusheng_target(self, seat: int, target: int | None) -> None:
        """写谋关羽【武圣】②的**本阶段**选定角色（mou-gong-neng-zhangliao-guanyu 票 04）。

        清理点 = 该座位的出牌阶段结束（:meth:`_phase_play_end`）与
        :meth:`_clear_turn_effects` 兜底——**不**进 ``_phase_play_start`` 的复位段
        （那个钩子一提问就挂起、续跑会重入本步，把刚落下的"本阶段"事实抹掉；
        与【毅烈】/【缮甲】/【天义】同一条纪律）。**不发 delta**。
        """
        self.state.player(seat).mou_wusheng_target = target
        self.state.player(seat).mou_wusheng_slash_count = 0

    def note_mou_wusheng_slash(self, seat: int) -> int:
        """记一张"本阶段对其使用的【杀】"，返回累计张数（【武圣】③ 的第三项读它）。

        调用点 = ``USE_ON_USE``（B2「使用时」；用户 2026-12-09 裁定把它从 B5 挪来）——
        "使用后"在"指定目标时"之前，故被【义绝】取消的那一刀**照样计数**。
        """
        player = self.state.player(seat)
        player.mou_wusheng_slash_count += 1
        return player.mou_wusheng_slash_count

    def _clear_mou_wusheng_state(self, seat: int) -> None:
        """把【武圣】②的两个"本阶段"事实清掉（出牌阶段结束 + 回合末兜底，幂等）。"""
        player = self.state.player(seat)
        player.mou_wusheng_target = None
        player.mou_wusheng_slash_count = 0

    # -- 技能三态（M6 票 04）：获得 / 失去 / 失效 -------------------------------

    def satisfy_awakening_condition(self, seat: int, skill_id: str) -> bool:
        """**视为满足觉醒条件**（shiji-zhi 票 01；首个载体 = 神郭嘉【辉逝】）。

        用户 2026-11-14 的裁定：觉醒技分成**觉醒条件**与**判断是否觉醒的时机**两半——
        辉逝的「令其视为满足其一个觉醒技的觉醒条件」只满足**条件**，觉醒仍要等**自己的
        时机**（【天翊】= 准备阶段、【勤学】= 准备 / 结束阶段、【潜心】= 造成伤害后……）
        到来才触发。故本方法**只置位、不结算、不压帧**：位落在 per-instance 的
        ``skill_state``（:data:`~sgs.skills.catalog._CONDITION_SATISFIED`），跨回合保留；
        该实例的钩子条件在派发时视为成立，真正觉醒后由 ``_mark_awakened`` 清掉。

        前置（任一不成立 ⇒ ``False``、零副作用）：目标存活；``(seat, skill_id)`` 有
        **未失效**的存活实例（失效 ≠ 未触发）；定义是觉醒技；尚未觉醒。
        """
        if not self.state.player(seat).alive:
            return False
        definition = CATALOG.get(skill_id)
        if definition is None or definition.skill_type is not SkillType.AWAKENING:
            return False
        live = tuple(
            instance
            for instance in resolve_instances(self.state)
            if instance.owner == seat and instance.skill_id == skill_id
        )
        if not live or awakening_skill_awakened(self.state, seat, skill_id):
            return False
        return satisfy_awakening_condition(self.state, seat, skill_id)

    # -- 技能等级（bingshi-shi-zhonghui 票 05；用户 2026-12-06 Q15 = B）-------------

    def skill_level(self, seat: int, skill_id: str) -> int:
        """``seat`` 的 ``skill_id`` 这条技能**当前是几级**（FrameHost 转发；缺键 = 1）。

        技能回调只认 ``host.skill_level(seat, skill_id)`` 这个读口（与
        :meth:`gain_charge` / :meth:`grant_skill` 同一条纪律）：实现转给
        :func:`sgs.skills.skill_level`，不在引擎里另算一份。
        """
        from sgs.skills import skill_level as _skill_level

        return _skill_level(self.state, seat, skill_id)

    def upgrade_skill(
        self,
        seat: int | Frame | None,
        skill_id: str | int,
        amount: int | str = 1,
        frame: Frame | int | None = None,
    ) -> bool:
        """把 ``seat`` 的 ``skill_id`` 升 ``amount`` 级（票 05 的唯一升级写入口）。

        **两种调用形态**（票面 §3.2 同时给了两个签名，而技能回调拿到的 ``host`` 就是引擎
        本身，故两种都由本方法收——区分靠第二个位置参数的类型，技能 id 恒为 ``str``）：

        - 外部 / 测试 / 投影：``upgrade_skill(seat, skill_id, amount=1, *, frame=...)``；
        - 技能回调 / FrameHost（票 11 的 ``host.upgrade_skill(frame, owner, KECHANG, 1)``）：
          ``upgrade_skill(frame, seat, skill_id, amount=1)``。

        前提（任一不成立 ⇒ ``False``、零变化、不发 delta）：
        目标座位在 ``resolve_instances(include_suppressed=True)`` 里有这条实例（**失效 ≠
        失去**，失效可升；失去不可）；该定义 ``level_max > level_min``（否则不可升降）。
        夹取 = ``clamp(当前 ± amount, level_min, level_max)``；``新的 == 当前`` ⇒ ``False``。
        成功 ⇒ 写 :attr:`~sgs.state.Player.skill_levels` + 发公开的
        :class:`~sgs.state.SkillLevelChangeDelta`。``amount <= 0`` ⇒ ``ValueError``。
        """
        if not isinstance(amount, (int, str)):
            raise TypeError("upgrade_skill 的 amount 必须是正整数")
        target_seat, target_skill, shift, call_frame = self._level_call_args(
            seat, skill_id, amount, frame, method="upgrade_skill"
        )
        if shift <= 0:
            raise ValueError(f"upgrade_skill 的 amount 必须是正整数（实得 {shift!r}）")
        return self._shift_skill_level(
            target_seat, target_skill, +shift, frame=call_frame
        )

    def downgrade_skill(
        self,
        seat: int | Frame | None,
        skill_id: str | int,
        amount: int | str = 1,
        frame: Frame | int | None = None,
    ) -> bool:
        """把 ``seat`` 的 ``skill_id`` 降 ``amount`` 级（票 05 的唯一降级写入口）。

        与 :meth:`upgrade_skill` 完全对称：同一道 clamp（``level_min`` 那端），同两种调用
        形态，同一返回值语义。``level_min=1`` 的正常技能因此**降不到 0**；
        ``level_min=0`` 的技能可以降到 0（票面 §6 的判据）。
        """
        if not isinstance(amount, (int, str)):
            raise TypeError("downgrade_skill 的 amount 必须是正整数")
        target_seat, target_skill, shift, call_frame = self._level_call_args(
            seat, skill_id, amount, frame, method="downgrade_skill"
        )
        if shift <= 0:
            raise ValueError(f"downgrade_skill 的 amount 必须是正整数（实得 {shift!r}）")
        return self._shift_skill_level(
            target_seat, target_skill, -shift, frame=call_frame
        )

    def _level_call_args(
        self,
        first: int | Frame | None,
        second: str | int,
        third: int | str,
        fourth: Frame | int | None,
        *,
        method: str,
    ) -> tuple[int, str, int, Frame | None]:
        """把 :meth:`upgrade_skill` / :meth:`downgrade_skill` 的**两种调用形态**归一化。

        frame-first 的第二个位置参数是**座位号**（``int``），seat-first 的是**技能 id**
        （``str``）——这就是唯一的判别式，故不存在"哪个参数算 frame"的猜测：
        ``(frame, seat, skill_id[, amount])`` ⇒ ``(seat, skill_id, amount, frame)``；
        ``(seat, skill_id[, amount])`` ⇒ ``frame`` 由第 4 个位置参数 / 关键字给出。
        """
        if isinstance(second, int):
            if not isinstance(third, str):
                raise TypeError(f"{method}: frame-first 形态的第三个参数必须是技能 id")
            call_frame = first if isinstance(first, Frame) else None
            return second, third, fourth if isinstance(fourth, int) else 1, call_frame
        if not isinstance(first, int):
            raise TypeError(f"{method}: 第一个参数必须是有该技能的座位号或承载帧")
        if not isinstance(second, str):
            raise TypeError(f"{method}: 技能 id 必须是全限定字符串")
        if not isinstance(third, int):
            raise TypeError(f"{method}: amount 必须是正整数")
        if fourth is not None and not isinstance(fourth, Frame):
            raise TypeError(f"{method}: frame 必须是 Frame 或 None")
        return first, second, third, fourth

    def _shift_skill_level(
        self, seat: int, skill_id: str, delta: int, *, frame: Frame | None
    ) -> bool:
        """``upgrade_skill`` / ``downgrade_skill`` 共用的**同一道 clamp 与同一个写入面**。

        判据次序（票 05 §3.2）：目标座位有存活实例（含失效）→ 定义可升降（``level_max >
        level_min``）→ ``clamp`` 后在边界上零变化。**只有真的变化**才写状态、发 delta、
        返回 ``True``；其余一律 ``False`` 且状态一个字节都不动。
        """
        for instance in resolve_instances(self.state, include_suppressed=True):
            if instance.owner != seat or instance.skill_id != skill_id:
                continue
            definition = instance.definition
            low, high = int(definition.level_min), int(definition.level_max)
            if high <= low:
                return False
            player = self.state.player(seat)
            before = int(player.skill_levels.get(skill_id, 1))
            after = max(low, min(before + int(delta), high))
            if after == before:
                return False
            player.skill_levels[skill_id] = after
            self.emit_delta(
                SkillLevelChangeDelta(
                    seat=seat, skill_id=skill_id, before=before, after=after
                ),
                frame_id=(frame.frame_id if frame is not None else 0),
                depth=self.stack.depth,
            )
            return True
        return False

    def grant_skill(
        self,
        seat: int,
        skill_id: str,
        *,
        frame: Frame | None = None,
        until_turn_end: bool = False,
    ) -> bool:
        """写一个座位的**获得**技能记录并落一条 ``skill_gain``（M6 票 04 的唯一写入口）。

        返回值 = 状态真的变了吗。获得是**第四种技能来源**（`GLOSSARY.md`「技能来源」）：
        载体解析读 :attr:`~sgs.state.Player.granted_skills` 产出 ``GRANTED`` 实例，与
        装备 / 虚拟授予 / 武将牌同一条链、同一条去重口径。``frame`` 是承载帧（觉醒技在
        技能帧里授予 ☆ 技能），帧外写状态时为 ``None``（记录坐标 ``frame_id = 0``）。
        M6 没有"获得技能"的武将（票 06 的 ☆ 技能是第一个消费者），故本票只以构造测试钉形状。

        **获得即复活**（用户 2026-12-19 裁定：失去技能 ≠ 永久封禁技能名）：
        ``skill_id`` 在 :attr:`~sgs.state.Player.lost_skills` 里只是一枚"武将牌 / 派生这类
        **改不掉的载体**当前不成立"的记号，**不是黑名单**——本方法先把它擦掉再按获得处理。
        于是"失去之后再获得同一个 id"真的产回实例；``skill_id`` 已在这一份授予表里时
        （记号在、那一份还没走）补一条 ``skill_gain`` 并返回 ``True``。

        **本回合结束时收回**（``until_turn_end=True``；势桓阶【共谋】的框架前置，用户
        2026-12-23 签）：临时授予仍在 ``granted_skills`` 里正常生效，同时把 id 记进
        :attr:`~sgs.state.Player.turn_granted_skills`；回合收尾由
        :meth:`_expire_turn_skill_grants` 调 :meth:`revoke_skill` 收回。三条边界：

        - 技能**原本就在** ``granted_skills`` 里（先前的永久授予，或由武将牌 / 装备这类
          其它载体提供）：临时授予不降级它，也不记到期；
        - 临时授予之后再以永久授予（缺省 ``until_turn_end=False``）取得同一技能：擦掉
          到期记录，技能留下；
        - 同一座位同一技能重复临时授予：只保留一条到期记录（都在本回合末收回）。

        **技能得失的唯一入口**（shan-baozuoci 票 02 的用户口径）：技能回调不得直接改
        ``granted_skills`` / ``lost_skills``——获得走本方法，失去走 :meth:`lose_skill`
        （失去**这条技能**：清掉获得来的那一份 + 必要时写记号）或 :meth:`revoke_skill`
        （只失去"以此法获得的那一份"）。这样"得失的后果"（标记 / 武将区 / 标签 /
        per-instance 状态）只有一处，以后某条技能要为自己的得 / 失加特例也只改那一处。
        """
        player = self.state.player(seat)
        if not player.alive:
            # 授予口：已阵亡者不再获得技能（dead-actor-in-flight 票 01）。
            return False
        revived = skill_id in player.lost_skills
        if revived:
            # 记号 = "改不掉的载体当前不成立"，可以擦掉：获得是它的唯一兑现点。
            player.lost_skills.remove(skill_id)
        if skill_id in player.granted_skills:
            changed = revived
            if revived:
                # 武将牌那份"回来了"：记号擦掉已让实例重新解析，补一条公开的获得事实。
                self.emit_delta(
                    SkillGainDelta(seat=seat, skill_id=skill_id),
                    frame_id=(frame.frame_id if frame is not None else 0),
                    depth=self.stack.depth,
                )
            if not until_turn_end and skill_id in player.turn_granted_skills:
                # 永久授予把先前那次临时授予升格：擦掉到期记录，技能不收回。
                player.turn_granted_skills.remove(skill_id)
                changed = True
            # 其它重复授予：状态一个字节都不动（临时授予不降级原有的永久技能）。
            return changed
        player.granted_skills.append(skill_id)
        if until_turn_end:
            if skill_id not in player.turn_granted_skills:
                player.turn_granted_skills.append(skill_id)
        elif skill_id in player.turn_granted_skills:
            # 理论上不会走到（上面已处理）；防御性清掉旧到期记录。
            player.turn_granted_skills.remove(skill_id)
        # zhugejin-sp-mou 票 00（用户定义 3）：获得一条蓄力技 ⇒ 立刻获得它的 x 点。
        # 必须在 append **之后**算：上限要把这条新技能算进去（同样的池派生口）。
        from sgs.skills import CATALOG as _SKILL_CATALOG

        definition = _SKILL_CATALOG.get(skill_id)
        # ``x == 0`` 的蓄力技（首个载体 = 谋刘备【仁德】）授予时**不拿点**：`gain_charge`
        # 只收正整数（它同时是"加蓄力点"的唯一写入口，0 不是一次加）。不写这道 guard 的
        # 症状是左慈【化身】复制到仁德时直接抛 `ValueError`（sp1-fuwan-dingfeng 票 05）。
        if (
            definition is not None
            and definition.charge is not None
            and int(definition.charge.x) > 0
        ):
            self.gain_charge(frame, seat, definition.charge.x)
        self.emit_delta(
            SkillGainDelta(seat=seat, skill_id=skill_id),
            frame_id=(frame.frame_id if frame is not None else 0),
            depth=self.stack.depth,
        )
        return True

    def lose_skill(self, seat: int, skill_id: str, *, frame: Frame | None = None) -> bool:
        """写一个座位的**失去**技能记录并落一条 ``skill_lose``（M6 票 04 的唯一写入口）。

        失去 = **清掉这一份实例**（`GLOSSARY.md`「技能失去」；用户 2026-12-19 裁定：失去
        技能 ≠ 永久封禁技能名）。两步：

        1. 获得来的那一份从 :attr:`~sgs.state.Player.granted_skills` 里**移除**；
        2. 清完之后仍解析得到它（武将牌 / 派生 / 装备这类**改不掉的载体**还提供）⇒ 在
           :attr:`~sgs.state.Player.lost_skills` 里写一枚**记号**。记号只表示"这个载体当前
           不成立"，**不是封禁**：:meth:`grant_skill` 获得时把它擦掉，同一个 id 可以再次获得。

        两件都没有发生（没人拥有这条技能）⇒ ``False``、零副作用（不写记号、不发 delta）。
        "永久 / 可逆"这层含义已删除；与 :meth:`revoke_skill` 的差别只剩**作用范围**
        （整条技能 vs 只失去"以此法获得的那一份"，见《2018 左慈条》）。

        载体解析在去重后减去这枚记号，故武将牌上的技能清单不动、连续型效果（距离 /
        目标池）也随之消失。记号算在 **``include_suppressed=True``** 的解析上：失效 ≠
        失去——被"非锁定技失效"挡住的技能**仍然是**他有的技能，照样能失去。
        失去让 per-instance 状态随来源一起清掉（``prune_skill_state``）。

        **失去的即时清理**（shan-baozuoci 票 01；用户 2026-11-13 签"乙"，官方规则集
        2018.3-16 专题二）：①它产生的**全部标记**移除（``marker_change`` 绝对值 0）；
        ②它放在**自己**武将牌上的牌置入弃牌堆（:meth:`_drop_hero_zones_of_lost_skill`；
        放在别人武将牌上的"旁"牌不动）。**失效（:meth:`suppress_skills`）一个字都不碰**
        这两样——"无效 ≠ 失去"（用户 2026-11-07："被无效不影响，营标记还在"）。

        **唯一写入口**：技能回调不得直接改 ``Player.lost_skills``；该由"失去"造成的一切
        后果都从这里过（左慈只失去"以此法获得的那一份"走 :meth:`revoke_skill`，共用同一条
        后果链）。
        """
        player = self.state.player(seat)
        changed = False
        if skill_id in player.granted_skills:
            player.granted_skills.remove(skill_id)
            changed = True
        if skill_id in player.turn_granted_skills:
            player.turn_granted_skills.remove(skill_id)
            changed = True
        still = any(
            instance.owner == seat and instance.skill_id == skill_id
            for instance in resolve_instances(self.state, include_suppressed=True)
        )
        if still and skill_id not in player.lost_skills:
            player.lost_skills.append(skill_id)
            changed = True
        if not changed:
            return False
        self.emit_delta(
            SkillLoseDelta(seat=seat, skill_id=skill_id),
            frame_id=(frame.frame_id if frame is not None else 0),
            depth=self.stack.depth,
        )
        gone = not any(
            instance.owner == seat and instance.skill_id == skill_id
            for instance in resolve_instances(self.state, include_suppressed=True)
        )
        if gone:
            self._skill_gone(seat, skill_id, frame)
        return True

    def revoke_skill(self, seat: int, skill_id: str, *, frame: Frame | None = None) -> bool:
        """只失去**"以此法获得的那一份"**技能（shan-baozuoci 票 02 的唯一写入口）。

        用于左慈【化身】换技能（官方规则集 2018.3-16 左慈条："進行化身……（1）**失去**你
        上一次以此法獲得的技能……（2）**獲得**你此次以此法選擇的技能"）。与
        :meth:`lose_skill` 的差别只有**作用范围**（用户 2026-12-19 裁定：失去技能 ≠ 永久
        封禁技能名，两档不再按"永久 / 可逆"分）：本方法只把技能从
        :attr:`~sgs.state.Player.granted_skills` 里**移除**、**不写** ``Player.lost_skills``
        ——失去的只是"上一次以此法获得的那一份"，武将牌 / 派生那些载体若仍提供同名技能，
        它照常存在。这与 :meth:`lose_skill`（失去**整条技能**：清掉这一份 + 必要时给改不掉
        的载体写记号）是同一件事的两种范围。其余后果完全相同：落一条 ``skill_lose``，
        再走 :meth:`_skill_gone` 的标准后果链（per-instance 状态 / 标签 / 标记 / 武将区）。

        ``skill_id`` 不在 ``granted_skills`` 里 ⇒ ``False`` 且状态一个字节都不动
        （fail-closed：这一档只对"获得来的"技能有意义）。移除后如果**别的载体**仍提供
        同名技能（武将牌 / 装备 / 虚拟授予），实例没有消失，本方法跳过后果链——清标记 /
        清武将区只属于"技能真的没了"。

        记录形态 = 与 :meth:`lose_skill` 同一个 ``skill_lose`` delta：回放按同一条技能
        动作重跑即可重建，**作用范围**是写入口的语义，不是记录流需要区分的事实。
        """
        player = self.state.player(seat)
        if skill_id not in player.granted_skills:
            return False
        player.granted_skills.remove(skill_id)
        if skill_id in player.turn_granted_skills:
            # 手动收回 / 回合到期都清掉这条到期记录（同一次 revoke 不会留账）。
            player.turn_granted_skills.remove(skill_id)
        self.emit_delta(
            SkillLoseDelta(seat=seat, skill_id=skill_id),
            frame_id=(frame.frame_id if frame is not None else 0),
            depth=self.stack.depth,
        )
        still_alive = any(
            instance.owner == seat and instance.skill_id == skill_id
            for instance in resolve_instances(self.state)
        )
        if not still_alive:
            self._skill_gone(seat, skill_id, frame)
        return True

    def attach_skill(
        self,
        seat: int,
        skill_id: str,
        *,
        source_skill_id: str,
        frame: Frame | None = None,
        expires_on_turn_start_of: int | None = None,
        source_owner: int | None = None,
    ) -> bool:
        """给 ``seat`` 挂一条**附随技能**记录（bingshi-shi-lusu 票 01 的唯一写入口）。

        "主技能把自身效果延伸到**其他角色**"（好施 / 诫节那一档）的落点：记录写进
        :attr:`~sgs.state.GameState.attached_skills`，解析层由来源技能 A 的
        ``DerivedSkill.targets`` 读回它、在目标身上产出 B 的实例。**不写**
        ``Player.granted_skills``——那是"获得"（独立技能，获得后源失效 / 失去都不影响；
        票面 §1.5），写进去会被解析层当成另一档。

        校验三件（票面 §3.2）：

        - **B 在 A 的声明里**：``skill_id`` 必须是 ``source_skill_id`` 那条定义的
          ``derived_skills`` 之一（配错是技能制作错误 ⇒ ``ValueError``，不静默）；
        - **目标存活**：``seat`` 已阵亡 ⇒ ``False``、状态一个字节都不动；
        - **B 不在目标的 ``lost_skills`` 里**：已单独失去 ⇒ ``False``。用户 2026-12-19 裁定
          "没有任何技能会令别人**失去**附随技能，以后也不会有"（票 02 §0）⇒ 这一支今天
          永远走不到，保留为 fail-closed 守卫（不是"失去即封禁"的黑名单语义）。

        ``source_owner`` = 来源技能 A 的持有者（缺省从正在跑的那条技能读
        ``skill_owner``，再不行按存活实例反查；有歧义 / 查不到 ⇒ ``ValueError``）。
        效果里的"你"仍指 A 的持有者，故附随技能的 handler 读
        ``frame.data["skill_source_owner"]``（见 :data:`~sgs.skills.SKILL_SOURCE_OWNER_KEY`）。

        **幂等 / 刷新**：同 ``(source_owner, skill_id, holder)`` 已在 ⇒ 刷新
        ``granted_turn_seq`` / ``expires_on_turn_start_of``、``payload`` **归零**（好施
        "每次发动刷新两次机会"就是它）；不同 holder ⇒ 并存（Q5）。返回值 = 记录真的变了没。

        **不发 delta**（Q2）：它不是一个技能动作，写入 / 到期都走既有的
        ``("view", "skills")`` 显示事实通道——那条事实的脏签名读 ``resolve_instances``，
        附随实例增减时自己会脏。
        """
        state = self.state
        if not 0 <= int(seat) < len(state.players):
            raise ValueError(f"座位 {seat} 不在本局里")
        if expires_on_turn_start_of is not None and not (
            0 <= int(expires_on_turn_start_of) < len(state.players)
        ):
            raise ValueError(f"到期座位 {expires_on_turn_start_of} 不在本局里")
        holder = int(seat)
        # 读 **`sgs.skills.catalog` 模块级**的目录（不读本模块 import 期的那份快照）：
        # 测试 / 工具会整体替换 ``catalog.CATALOG`` 注入合成定义，判据必须跟着换。
        from sgs.skills import catalog as catalog_module

        table = catalog_module.CATALOG
        if table.get(skill_id) is None:
            raise ValueError(f"附随技能 {skill_id!r} 不在 CATALOG 里")
        source_definition = table.get(source_skill_id)
        if source_definition is None:
            raise ValueError(f"来源技能 {source_skill_id!r} 不在 CATALOG 里")
        if not any(
            declaration.skill_id == skill_id
            for declaration in source_definition.derived_skills
        ):
            raise ValueError(
                f"技能 {skill_id!r} 不在 {source_skill_id!r} 的 derived_skills 声明里"
                "（附随技能只能由声明它的来源技能挂出）"
            )
        owners: list[int] = []
        for instance in resolve_instances(state):
            if instance.skill_id != source_skill_id:
                continue
            if not any(
                declaration.skill_id == skill_id
                for declaration in instance.definition.derived_skills
            ):
                continue
            if instance.owner not in owners:
                owners.append(instance.owner)
        if source_owner is None and frame is not None:
            running = frame.data.get(RUNNING_SKILL_KEY)
            frame_owner = frame.data.get("skill_owner")
            if running == source_skill_id and frame_owner is not None:
                candidate = int(frame_owner)
                if candidate in owners:
                    source_owner = candidate
        if source_owner is None and len(owners) == 1:
            source_owner = owners[0]
        if source_owner is None:
            raise ValueError(
                f"来源技能 {source_skill_id!r} 的持有者无法确定"
                "（传 source_owner，或在它的技能帧里调用）"
            )
        source_owner = int(source_owner)
        if source_owner not in owners:
            raise ValueError(
                f"座位 {source_owner} 上没有存活实例 {source_skill_id!r} 声明 {skill_id!r}"
            )
        if not state.player(holder).alive:
            return False
        if not state.player(source_owner).alive:
            return False
        if skill_id in state.player(holder).lost_skills:
            return False
        for grant in state.attached_skills:
            if (
                grant.source_owner == source_owner
                and grant.skill_id == skill_id
                and grant.holder == holder
            ):
                changed = (
                    grant.source_skill_id != source_skill_id
                    or grant.expires_on_turn_start_of != expires_on_turn_start_of
                    or grant.granted_turn_seq != state.turn_seq
                    or grant.payload != 0
                )
                grant.source_skill_id = source_skill_id
                grant.expires_on_turn_start_of = expires_on_turn_start_of
                grant.granted_turn_seq = state.turn_seq
                grant.payload = 0
                return changed
        state.attached_skills.append(
            AttachedGrant(
                holder=holder,
                skill_id=skill_id,
                source_owner=source_owner,
                source_skill_id=source_skill_id,
                expires_on_turn_start_of=expires_on_turn_start_of,
                granted_turn_seq=state.turn_seq,
            )
        )
        return True

    def detach_skill(
        self,
        seat: int,
        skill_id: str,
        *,
        source_skill_id: str | None = None,
        source_owner: int | None = None,
        frame: Frame | None = None,
    ) -> bool:
        """**提前移除**一条附随技能记录（bingshi-shi-lusu 票 01；将来共谋 / 主动结束用）。

        与 :meth:`attach_skill` 对称：去掉匹配的记录 ⇒ 解析层不再产出 B、B 的
        per-instance 状态随 ``prune_skill_state`` 清掉（= 失去，票面 §1.1）。``source_skill_id``
        / ``source_owner`` 给定时只删那条来源的记录；缺省 = ``seat`` 上这一条 B 的全部记录。
        返回值 = 真的删掉了没（没有匹配 ⇒ ``False``、零副作用）。**不发 delta**（同 attach）。
        ``frame`` 只为与另外两个技能写入入口同签名（记录里没有需要帧坐标的 delta）。
        """
        del frame
        state = self.state
        removed = False
        kept: list[AttachedGrant] = []
        for grant in state.attached_skills:
            matches = grant.holder == seat and grant.skill_id == skill_id
            if matches and source_skill_id is not None:
                matches = grant.source_skill_id == source_skill_id
            if matches and source_owner is not None:
                matches = grant.source_owner == source_owner
            if matches:
                removed = True
                continue
            kept.append(grant)
        if not removed:
            return False
        state.attached_skills[:] = kept
        prune_skill_state(state)
        return True

    def _sweep_attached_skills(self) -> None:
        """到期 / 失效来源的**附随技能记录清扫**（bingshi-shi-lusu 票 01；`TURN_START` 专用）。

        四类记录在这里消失，全部等价于"B 失去"（状态随 ``prune_skill_state`` 清掉）：

        - **到期**：``expires_on_turn_start_of`` 正是当前回合角色、且
          ``turn_seq > granted_turn_seq``（"直到你的**下个**回合开始"⇒ 本回合内不提前到）；
        - **目标阵亡** / **来源阵亡**；
        - **来源不再是 A 的持有者**（A 被失去 / 只失去"以此法获得的那一份" / 定义换了）：记录的
          ``(source_owner, source_skill_id)`` 在 ``include_suppressed=True`` 的解析结果里
          找不到——被**无效**的 A 仍算活着，故失效**不**清记录（失效 ⇒ 附随无效、状态保留）。

        调用点 = :meth:`_turn_start` 的每回合清理闸里、``TURN_START`` 钩子派发**之前**
        （Q3：「直到…回合开始」不含该回合的钩子）。记录没变时零开销（空表直接返回）；
        它是**惰性**清理的唯一时机（Q6：不挂跨模块回调）。
        """
        state = self.state
        if not state.attached_skills:
            return
        live = {
            (instance.owner, instance.skill_id)
            for instance in resolve_instances(state, include_suppressed=True)
        }
        current = state.turn_seat
        kept: list[AttachedGrant] = []
        removed = False
        for grant in state.attached_skills:
            expired = (
                grant.expires_on_turn_start_of is not None
                and current is not None
                and grant.expires_on_turn_start_of == int(current)
                and state.turn_seq > grant.granted_turn_seq
            )
            holder_gone = not state.player(grant.holder).alive
            source_gone = (grant.source_owner, grant.source_skill_id) not in live
            if expired or holder_gone or source_gone:
                removed = True
                continue
            kept.append(grant)
        if not removed:
            return
        state.attached_skills[:] = kept
        prune_skill_state(state)

    def set_gender(self, seat: int, gender: Gender | None) -> bool:
        """改一个座位的**性别**（shan-baozuoci 票 02 的唯一写入口）。

        左慈【化身】"你的性别……视为与'化身牌'相同"的落点：换化身时写当前化身牌的性别，
        失去【化身】时写回原值（男）。**不发 delta**：性别是公开的派生事实、投影每次现算，
        回放按同一条技能动作重跑即可重建（与 ``hand_limit_bonus`` 同姿态）。返回值 = 变了没。
        """
        player = self.state.player(seat)
        if player.gender == gender:
            return False
        player.gender = gender
        return True

    def set_kingdom(self, seat: int, kingdom: Kingdom | None) -> bool:
        """改一个座位的**势力**（shan-baozuoci 票 02 的唯一写入口）。

        左慈【化身】"势力视为与'化身牌'相同"的落点；写回 = 群。势力是公开事实
        （``PlayerPublic.kingdom``），改完下一次投影就看得见；**不发 delta**（同
        :meth:`set_gender`）。返回值 = 变了没。
        """
        player = self.state.player(seat)
        if player.kingdom == kingdom:
            return False
        player.kingdom = kingdom
        return True

    def _skill_gone(self, seat: int, skill_id: str, frame: Frame | None) -> None:
        """**"这条技能不再存在"的标准后果链**（票 01 抽出来的共用段）。

        五步固定次序：清 per-instance 状态（``prune_skill_state``）→ 弹掉它的**技能等级**
        （bingshi-shi-zhonghui 票 05：等级是技能的状态，失去即清；失效**不**清，失效 ≠
        失去）→ 清随来源消失的牌标签（``_prune_card_tags``）→ 移除它产生的标记 → 把它放在
        自己武将牌上的牌置入弃牌堆。失去整条技能（:meth:`lose_skill`）走这里；shan-baozuoci
        票 02 只失去"以此法获得的那一份"（左慈换化身，:meth:`revoke_skill`）也走同一条链，
        故以后要给"技能消失"加特例，只改这里一处。
        """
        prune_skill_state(self.state)
        self.state.player(seat).skill_levels.pop(skill_id, None)
        # 牌标签的第四项声明（M6 票 09）：来源实例真的消失 ⇒ 随来源消失的标签一并清掉。
        self._prune_card_tags()
        self._drop_markers_of_lost_skill(frame, seat, skill_id)
        self._drop_hero_zones_of_lost_skill(frame, seat, skill_id)
        # 蓄力技的另一种"失去"（zhugejin-sp-mou 票 00）：上限按失去后的技能集重算，
        # 点数夹到新上限（失去最后一条 ⇒ 归 0）。与标记 / 武将区的清理同一段后果链。
        self._trim_charge_pool(frame, seat)

    def _drop_markers_of_lost_skill(
        self, frame: Frame | None, seat: int, skill_id: str
    ) -> None:
        """来源失去技能 ⇒ 移除它产生的**全部**标记（票 94 起；票 01 收成 2018 口径）。

        只动 ``source_seat == seat`` 且 ``source_skill_id == skill_id`` 的那些（在谁身上都动）；
        每个真实移除各发一条 ``marker_change``（与 :meth:`remove_marker` 同一写入面，故记录
        形态不变）。依据 = 官方规则集 2018.3-16 专题二"棄所有因其發動技能 a 產生的標記"；
        **失效（无效）不走这里**，故"被无效不影响，营标记还在"仍成立（用户 2026-11-07）。
        """
        for holder in self.state.players:
            for marker in tuple(holder.markers):
                if (
                    marker.source_seat == seat
                    and marker.source_skill_id == skill_id
                ):
                    self.remove_marker(
                        frame,
                        holder.seat,
                        name=marker.name,
                        source_seat=marker.source_seat,
                        source_skill_id=marker.source_skill_id,
                    )
        # 与标记同一时机的**座位级技能私有记录**（今天只有界曹真【司敌】的预测表）：
        # 失去任意技能时保守地作废该座位的预测——预测表没有"来源技能"字段，而它只有一条
        # 载体；宁可多清一次，也不让一个已不存在的技能继续留着预测（`06` §5.13 的纪律）。
        self._clear_sidi_marks_of(seat)

    def _drop_hero_zones_of_lost_skill(
        self, frame: Frame | None, seat: int, skill_id: str
    ) -> None:
        """来源失去技能 ⇒ 把它因该技能放在**自己**武将牌上的牌置入弃牌堆（2018 口径）。

        shan-baozuoci 票 01（用户 2026-11-13 签"乙"）。判据 = 区键的两半：``zone.owner ==
        seat``（是 A 的技能放的）、``zone.skill_id == skill_id``（同一条技能）且**宿主座位
        == ``seat``**（在 A **自己的**武将牌上）。放在别人武将牌上的（武将牌"旁"，
        ``owner != 宿主``）**不动**——官方规则集 2018.3-16 用语"武將牌上的牌需置入棄牌堆，
        而武將牌旁的牌不需要"。

        照 :meth:`discard_dead_cards` 的姿态：直接用 :func:`~sgs.effects.move_card` +
        ``emit_delta``，**不派发** ``MOVE_AFTER``（系统清理不是"失去牌"，票 33 的既定缺口；
        因此本方法不会挂起，``lose_skill`` 的签名不用改）。搬牌原因 = ``PUT``（规则性置入
        弃牌堆，同界【裸衣】的裁定），归属 = 失去技能的人。清空的区键保留（区键是技能身份）。
        """
        player = self.state.player(seat)
        for key in tuple(player.hero_cards):
            zone = player.hero_cards[key]
            if not zone.cards or zone.owner != seat or zone.skill_id != skill_id:
                continue
            frame_id = frame.frame_id if frame is not None else 0
            ctx = EffectContext(
                actor=seat,
                source=(frame.data.get("source") if frame is not None else None),
                targets=(),
                frame_id=frame_id,
                depth=self.stack.depth,
            )
            delta = move_card(
                self.state,
                ctx,
                self.state.refs(tuple(zone.cards)),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.PUT,
                owner=seat,
            )
            self.emit_delta(delta, frame_id=frame_id, depth=self.stack.depth)
            # 进入弃牌堆即止的标签寿命照常兑现（与阵亡清区同一姿态）。
            self._clear_enter_discard_tags(delta.cards)

    def suppress_skills(
        self,
        seat: int,
        skill_id: str,
        *,
        frame: Frame | None = None,
        scope: SkillSuppressionScope = SkillSuppressionScope.TURN,
        sticky: bool = False,
        predicate: SkillSuppressionPredicate = SkillSuppressionPredicate.ALL_NON_LOCKED,
    ) -> bool:
        """给一个座位加一条**失效**记录并落一条 ``skill_suppress``（M6 票 04 的唯一写入口）。

        失效 = 实例**还在**、但被谓词挡在解析之外（`GLOSSARY.md`「技能失效」）。
        ``skill_id`` 是**施加者**（【义绝】/【铁骑】/【霆威】/自己）。
        作用域 ``TURN`` = 本回合，回合末由 :meth:`_clear_turn_effects` 清掉并落一条
        ``suppressed=False``；``UNTIL_BLACK_DISCARD``（feng-guanyu 票 05）= 本回合内，
        另有"有黑色牌进入弃牌堆即解除"的**提前**到期（:meth:`_flush_expired_suppressions`）。
        ``UNTIL_OWN_TURN_END``（shiji-yong-shenmachao 票 02）= 撑到**该座位自己的下个回合
        末**；``sticky=True`` 表示施加时它正是当前回合角色 ⇒ **本次**回合末先跳过一次
        （"下个回合"还在后面），由回合末的清理把这一位翻回 ``False``。

        ``predicate``（sp2-zhugeke 票 03）缺省 = ``ALL_NON_LOCKED``（"其所有非锁定技失效"，
        既有四条施加者的行为与记录**逐字节不变**）；``SELF`` = 牌面「此技能失效」：只挡
        ``skill_id`` 这**一条**实例（自己让自己失效），不按锁定与否过滤；``ALL_LOCKED``
        （mo-guanyu 票 03）= 只挡**锁定**的武将技能（鸷烈境①，见
        :class:`~sgs.state.SkillSuppressionPredicate`）。
        ``scope=UNTIL_OTHER_DEATH`` 与 ``predicate=ALL_LOCKED`` 一起用于鸷烈境：跨回合保留，
        任意角色确认死亡时由 :meth:`_expire_other_death_suppressions` 清掉。

        返回值 = 状态真的变了吗（同一 ``(skill_id, scope, predicate)`` 已在 ⇒ 不重复落）。
        """
        player = self.state.player(seat)
        if any(
            record.skill_id == skill_id
            and record.scope is scope
            and record.predicate is predicate
            for record in player.suppressed_skills
        ):
            return False
        player.suppressed_skills.append(
            SkillSuppression(
                skill_id=skill_id,
                scope=scope,
                predicate=predicate,
                sticky=bool(sticky),
            )
        )
        self.emit_delta(
            SkillSuppressDelta(
                seat=seat,
                skill_id=skill_id,
                suppressed=True,
                scope=scope,
                predicate=predicate,
            ),
            frame_id=(frame.frame_id if frame is not None else 0),
            depth=self.stack.depth,
        )
        # 失效也算"来源实例不再解析"：随来源消失的牌标签立刻清掉（票 09 验收）。
        self._prune_card_tags()
        # **派生 / 附随技能**（夏侯霸票 02；bingshi-shi-lusu 票 01）：A 被失效 ⇒ B **同步
        # 无效**（实例仍在、per-instance 状态保留），故这里**不清** B 的状态——B 在
        # ``include_suppressed=True`` 的解析结果里（带 ``source_suppressed``），
        # ``prune_skill_state`` 因此把它的键判成"还活着"。A 恢复 ⇒ B 恢复。
        # 这一句仍保留：失效可能让别的随来源状态（武将区之外的效果）不再解析，清一次是幂等的。
        prune_skill_state(self.state)
        return True

    def clear_suppression(
        self,
        seat: int,
        skill_id: str,
        *,
        frame: Frame | None = None,
    ) -> bool:
        """解除 ``seat`` 上由 ``skill_id`` 施加的失效记录（feng-guanyu 票 05 的唯一解除入口）。

        与 :meth:`suppress_skills` 对称：移除记录、落一条
        ``SkillSuppressDelta(suppressed=False, scope=…, predicate=…)``——记录流里"可恢复"
        照旧看得见（与回合末清理同一形状）；没有这条记录 ⇒ ``False``、零副作用。
        到期口径由调用方决定：回合末 = :meth:`_clear_turn_effects`；
        "直到有黑色牌进入弃牌堆" = :meth:`_flush_expired_suppressions`。
        """
        player = self.state.player(seat)
        for record in tuple(player.suppressed_skills):
            if record.skill_id != skill_id:
                continue
            player.suppressed_skills.remove(record)
            self.emit_delta(
                SkillSuppressDelta(
                    seat=seat,
                    skill_id=record.skill_id,
                    suppressed=False,
                    scope=record.scope,
                    predicate=record.predicate,
                ),
                frame_id=(frame.frame_id if frame is not None else 0),
                depth=self.stack.depth,
            )
            return True
        return False

    def _flush_expired_suppressions(self) -> None:
        """黑牌进入弃牌堆 ⇒ 解除 ``UNTIL_BLACK_DISCARD`` 的记录（feng-guanyu 票 05）。

        到期监听走"搬牌原语置标记、引擎在**下一条** ``_step`` 的开头收口"，与
        :meth:`_flush_pending_state` 的惰性形状同一条纪律：``GameState.note_discard_suits``
        在 ``move_card`` 的 ``Zone.DISCARD`` 分支里被调，那里拿不到引擎；本方法是引擎侧
        唯一的收口点，且不提问、不压帧（纯簿记 + 记录流），故没有 ``"stay"`` 分支。
        """
        if not self.state.black_card_discarded:
            return
        self.state.black_card_discarded = False
        for player in self.state.players:
            for record in tuple(player.suppressed_skills):
                if record.scope is not SkillSuppressionScope.UNTIL_BLACK_DISCARD:
                    continue
                self.clear_suppression(int(player.seat), record.skill_id)

    def _expire_other_death_suppressions(self, frame: Frame) -> None:
        """一名角色确认死亡 ⇒ 清除全部 ``UNTIL_OTHER_DEATH`` 失效记录（mo-guanyu 票 03）。

        这一档（鸷烈境①的"所有锁定技失效"）的到期点就是**任意角色的确认死亡**：对记录
        所在的座位而言，死者要么是"其他角色"（正常到期），要么是它自己（通用清理）——
        两种情形结论一致，故整批清除。濒死后被救回不会进入死亡帧，故不触发。

        与 :meth:`clear_suppression` 同一条 delta 形状（``suppressed=False`` + 原
        scope / predicate），可恢复事实在记录流里照旧看得见。逐记录移除而不是按
        ``skill_id`` 调 ``clear_suppression``：同一技能可能同时挂着别的 scope，按 id
        清会误删第一条。不发问、不压帧，无 ``"stay"`` 分支。
        """
        for player in self.state.players:
            for record in tuple(player.suppressed_skills):
                if record.scope is not SkillSuppressionScope.UNTIL_OTHER_DEATH:
                    continue
                player.suppressed_skills.remove(record)
                self.emit_delta(
                    SkillSuppressDelta(
                        seat=player.seat,
                        skill_id=record.skill_id,
                        suppressed=False,
                        scope=record.scope,
                        predicate=record.predicate,
                    ),
                    frame_id=frame.frame_id,
                    depth=self.stack.depth,
                )

    def add_hand_card_prohibition(self, seat: int, source: str) -> bool:
        """给一个座位加一条"**不能使用或打出手牌**"的禁令，并记下**施加者**
        （M6 票 04 的【义绝】黑色分支；来源由 skill-display 票 00 补）。

        ``source`` = 施加禁令的**技能 id**（【义绝】/【雄乱】），不是被禁的技能。
        座位级、作用域 = 本回合（回合末清掉）；同一座位可同时被多条技能命中：
        ``Player.hand_card_prohibition_sources`` 是**有序去重**（首次出现序）的元组，表现层
        据此说出"是谁给的"。已经含该来源 ⇒ 幂等，返回 ``False``。候选生成侧的唯一读取方是
        :func:`sgs.effects.legal_actions_for`（读派生属性 ``hand_card_prohibited``），故
        "哪些动作算使用 / 打出手牌"只有一处判据。**不发 delta**（与 ``luoyi_active`` 同一
        姿态：回放按同一条技能动作重跑即可重建，目前也没有 JSON 读者）。
        """
        player = self.state.player(seat)
        sources = player.hand_card_prohibition_sources
        if source in sources:
            return False
        player.hand_card_prohibition_sources = (*sources, source)
        return True

    def clear_hand_card_prohibitions(
        self, seat: int, source: str | None = None
    ) -> bool:
        """清掉一个座位的禁令**来源**；``source=None`` = 全清。

        逐来源清（``source`` = 施加者的技能 id）只删那一条、保留其余来源，故两条技能同时
        命中时"其中一条到期"不会顺手解掉另一条；``None`` 是"禁令整体到期"的口子（与
        :meth:`_clear_turn_effects` 的回合末清理同一语义）。返回值 = 状态真的变了吗。
        **不发 delta**（与 :meth:`add_hand_card_prohibition` 同一纪律）。
        """
        player = self.state.player(seat)
        sources = player.hand_card_prohibition_sources
        if not sources:
            return False
        if source is None:
            player.hand_card_prohibition_sources = ()
            return True
        if source not in sources:
            return False
        player.hand_card_prohibition_sources = tuple(
            kept for kept in sources if kept != source
        )
        return True

    def add_heart_slash_bonus(self, seat: int, target: int) -> None:
        """记下"本回合 ``seat`` 使用红桃【杀】对 ``target`` 的伤害 +1"（【义绝】黑色分支）。

        唯一写入方是【义绝】的效果；读取方是同一条技能定义上的 ``DAMAGE_BASE_AMOUNT``
        修饰器（查询期从**活着的实例**算，失去 / 失效即消失）。作用域 = 本回合，回合末
        由 :meth:`_clear_turn_effects` 清空；**不发 delta**（同 ``add_hand_card_prohibition``）。
        """
        bonus = self.state.player(seat).heart_slash_bonus_against
        if target not in bonus:
            bonus.append(target)

    def add_liegong_bonus(self, seat: int, card_id: int, target: int) -> None:
        """记下"**本次使用** ``seat`` 用这张牌对 ``target`` 的伤害 +1"（界黄忠移动版【烈弓】②）。

        唯一写入方是【烈弓】② 的 ``USE_AFTER_DESIGNATE_TARGET`` 钩子（只记满足「你的体力值
        不大于其体力值」的目标）；读取方是同一条技能定义上的 ``DAMAGE_BASE_AMOUNT`` 修饰器，
        按 ``(牌 id, 目标)`` 精确命中。作用域 = **本次使用**（不是本回合）：清理点 = 本次使用
        结束时（``RESOLVE_AFTER_END`` 清扫钩子）与回合末兜底（:meth:`_clear_turn_effects`）。
        同一次使用里反复写入是幂等的。**不发 delta**（同 ``add_heart_slash_bonus``）。
        """
        player = self.state.player(seat)
        record = player.liegong_bonus
        if record is not None and record[0] == int(card_id):
            if int(target) not in record[1]:
                player.liegong_bonus = (record[0], (*record[1], int(target)))
            return
        player.liegong_bonus = (int(card_id), (int(target),))

    def clear_liegong_bonus(self, seat: int) -> None:
        """清掉 ``seat`` 的【烈弓】② 本次使用记账（``RESOLVE_AFTER_END`` 清扫钩子）。"""
        self.state.player(seat).liegong_bonus = None

    def add_tingwei_bonus(self, seat: int, card_id: int, target: int) -> None:
        """记下"**本次使用** ``seat`` 用这张牌对 ``target`` 的伤害 +1"（神马超【霆威】【3】）。

        唯一写入方是【霆威】的 ``USE_AFTER_DESIGNATE_TARGET`` 钩子（玩家在【3】里选中的那
        一名目标）；读取方是同一条技能定义上的 ``DAMAGE_BASE_AMOUNT`` 修饰器，按
        ``(牌 id, 目标)`` 精确命中（牌面写「**此牌对其**造成伤害+1」⇒ 卡牌级 + 目标级，
        与界【烈弓】② 同一姿态、**分字段**）。作用域 = **本次使用**：清理点 = 回合末兜底
        （:meth:`_clear_turn_effects`）；同一次使用里反复写入是幂等的。
        **不发 delta**（同 :meth:`add_liegong_bonus`）。
        """
        player = self.state.player(seat)
        record = player.tingwei_bonus
        if record is not None and record[0] == int(card_id):
            if int(target) not in record[1]:
                player.tingwei_bonus = (record[0], (*record[1], int(target)))
            return
        player.tingwei_bonus = (int(card_id), (int(target),))

    def set_fengpo_bonus(self, seat: int, card_id: int, amount: int) -> None:
        """记下"**本次使用**的这张牌基础伤害 +amount"（马云騄【凤魄】②）。

        唯一写入方是【凤魄】的 ``USE_AFTER_DESIGNATE_TARGET`` 钩子（选到选项 2 时）；读取方
        是同一条技能定义上的 ``DAMAGE_BASE_AMOUNT`` 修饰器。**卡牌级**：按 ``card_id`` 命中，
        不要求来源是持有者（输掉自己使用的【决斗】时对方造成的伤害同样 +X，用户 2026-11 签）。
        作用域 = 本次使用：清理点 = ``RESOLVE_AFTER_END`` 清扫钩子 + 回合末兜底。**不发
        delta**：与 :meth:`add_liegong_bonus` 同姿态。
        """
        self.state.player(seat).fengpo_bonus = (int(card_id), int(amount))

    def clear_fengpo_bonus(self, seat: int) -> None:
        """清掉 ``seat`` 的【凤魄】② 本次使用记账（``RESOLVE_AFTER_END`` / 回合末兜底）。"""
        self.state.player(seat).fengpo_bonus = None

    def set_qimou(self, seat: int, amount: int) -> None:
        """落「界魏延移动版【奇谋】」的两段座位修饰：距离 -X（本回合）/ 次数 +X（本阶段）。

        唯一写入方是【奇谋】的提交点（失去体力子帧出栈后）；读取方是同一条技能定义上的
        ``DISTANCE`` / ``COUNT_LIMIT`` 修饰器。两个字段**分开存**（作用域不同）：次数在
        出牌阶段结束时由 :meth:`_phase_play_end` 清，距离活到回合末
        （:meth:`_clear_turn_effects`）。**不发 delta**：与 ``liegong_bonus`` 同姿态。
        """
        player = self.state.player(seat)
        player.qimou_distance_x = int(amount)
        player.qimou_count_x = int(amount)

    def _clear_qimou_count(self, seat: int) -> None:
        """清掉「本阶段使用【杀】次数上限 +X」那一轴（出牌阶段结束时）。"""
        self.state.player(seat).qimou_count_x = 0

    def set_duanyan_slash_bonus(self, seat: int, amount: int) -> None:
        """**陆抗移动版【决堰】·武器栏**：本阶段使用【杀】的次数上限 +``amount``。

        写入唯一入口（【决堰】的提交点）；作用域 = **本阶段**（出牌阶段结束时
        :meth:`_phase_play_end` 清，回合末再兜一次）。读取方是同一条技能定义上的
        ``COUNT_LIMIT`` 修饰器（只加【杀】族；无次数限制者保持 ``None``）。**不发 delta**：
        与 ``set_qimou`` 同姿态——没有 JSON 读者，回放按同一条技能动作重建。
        """
        self.state.player(seat).duanyan_slash_bonus = int(amount)

    def _clear_duanyan_slash_bonus(self, seat: int) -> None:
        """清掉【决堰】·武器栏那一轴（出牌阶段结束时）。"""
        self.state.player(seat).duanyan_slash_bonus = 0

    def set_duanyan_no_distance(self, seat: int, active: bool) -> None:
        """**陆抗移动版【决堰】·两个坐骑栏**：本回合「使用牌无距离限制」的开关。

        写入唯一入口（【决堰】的提交点）；作用域 = **本回合**（回合末由
        :meth:`_clear_turn_effects` 清）。读取方是同一条技能定义上的
        ``TARGET_RANGE_EXEMPT`` 修饰器（票 03：逐座位豁免距离 / 攻击范围两条判据）。
        **不发 delta**：与 ``set_duanyan_slash_bonus`` 同姿态。
        """
        self.state.player(seat).duanyan_no_distance = bool(active)

    def add_hand_limit_bonus(self, seat: int, amount: int) -> None:
        """给 ``seat`` 记一笔**本回合的手牌上限加式增量**（M6 票 08 的唯一写入口）。

        `三国杀详细规则.txt` §四 L334–L336 的"手牌上限"是派生量，spec D11 把它拆成
        **替换式**（界【英姿】②，查询期从活着的实例算）与**加式**（【清俭】/【集智】，
        落座位状态）。本方法只写加式那一轴：``amount`` 累加到 ``Player.hand_limit_bonus``
        （多笔来源可叠加），过期 = 回合末（:meth:`_clear_turn_effects`）。作用座位由**调用方**
        决定（【清俭】传当时的 ``state.turn_seat``、【集智】传持有者本人），写进来之后
        **不再重定向**——D9 的一次性效果不随来源技能失去 / 失效撤回，死者名下的那笔也
        只是再没人读它（回合末统一清掉）。**不发 delta**：与 ``set_paoxiao_bonus`` 同姿态。
        """
        player = self.state.player(seat)
        player.hand_limit_bonus += int(amount)

    def add_permanent_hand_limit_bonus(self, seat: int, amount: int = 1) -> None:
        """给 ``seat`` 记一笔**永久的手牌上限加式增量**（背水批·票 03 的唯一写入口）。

        与 :meth:`add_hand_limit_bonus` **同形、只差过期**：``amount`` 累加到
        ``Player.permanent_hand_limit_bonus``，**回合末不清**（:meth:`_clear_turn_effects`
        只抹临时那一格）。读取面是同一条 :func:`sgs.effects.hand_limit`（临时 + 永久在
        加式段相加）⇒ 这里是"词条落成字段"的那一半，显示组件由
        ``sgs_web.projection.seat_hero_tags`` 的通用派生量段画（「手牌上限永久+N」）。
        今天**零载体**：本票只落字段 / 写入口 / 组件，等首个武将。**不发 delta / 不进视图**：
        与 ``add_hand_limit_bonus`` 同姿态（回放按同一条技能动作重建）。
        """
        player = self.state.player(seat)
        player.permanent_hand_limit_bonus += int(amount)

    def add_attack_range_bonus(self, seat: int, amount: int = 1) -> None:
        """给 ``seat`` 记一笔**永久的攻击范围加式增量**（背水批·票 03 的唯一写入口）。

        读取方是 :func:`sgs.effects.attack_range` 的加式段：加在武器范围（无武器 = 1）
        **之后**、**不随回合末清**（规则 §17.3 L1696–L1699「增加攻击范围是在『最大攻击
        范围』上增加」⇒ 加式、不是替换）。首个载体 = 谋田豫【扬师】。作用座位由调用方决定，
        写进来之后不再重定向；死者名下的那笔只是再没人读它。**不发 delta / 不进视图**：
        与 :meth:`add_hand_limit_bonus` 同姿态（回放按同一条技能动作重建）；缺省 0 ⇒
        既有对局与 47 条金录像逐字节不变。
        """
        player = self.state.player(seat)
        player.attack_range_bonus += int(amount)

    def _note_processing_faces(self, delta: Any) -> None:
        """按**移动形状**维护"处理区里牌面不公开"的集合（ai-view 票 12）。

        规则不认技能 id，只看 ``(from_zone, to_zone, reason)`` + 牌的持久公开事实：

        - ``to = PROCESSING`` 且 ``from = HAND`` 且 ``reason = LOSE``（扣置 / 交换的第一腿）：
          带 :data:`~sgs.data.CardTagType.PUBLIC_FACE` 事实的牌**公开**，其余记进集合；
        - ``to = PROCESSING`` 的其余入口（装备 / 判定区 / 牌堆亮牌 / 使用）都是公开事实；
        - ``from = PROCESSING``（第二腿 / 结算收尾）：这张牌离开处理区，集合里不再有它。

        只写 :attr:`_processing_concealed`：不写 ``GameState``、不发记录（``delta`` 已落、
        全信息不变），故 47 条金录像逐字节不变。
        """
        to_zone = getattr(delta, "to_zone", None)
        from_zone = getattr(delta, "from_zone", None)
        if to_zone is not None and to_zone.zone is Zone.PROCESSING:
            concealed_entry = (
                from_zone is not None
                and from_zone.zone is Zone.HAND
                and getattr(delta, "reason", None) is MoveReason.LOSE
            )
            for card in getattr(delta, "cards", ()) or ():
                card_id = int(card.card_id)
                if concealed_entry and not self.state.has_card_tag(
                    card_id, CardTagType.PUBLIC_FACE
                ):
                    self._processing_concealed.add(card_id)
                else:
                    self._processing_concealed.discard(card_id)
            return
        if from_zone is not None and from_zone.zone is Zone.PROCESSING:
            for card in getattr(delta, "cards", ()) or ():
                self._processing_concealed.discard(int(card.card_id))

    def mark_card_face_public(self, card_id: int, *, owner: int) -> bool:
        """把一张牌标成**明置**（ai-view 票 12 的持久公开事实写入口）。

        写的是 ``CardTagType.PUBLIC_FACE``：牌面是公开事实，交换经过处理区时效果区按它
        画正面。寿命由登记表回答 = **进入弃牌堆即清**（交换要穿过 hand → processing →
        hand，故不能用"离开手牌即清"）。本票只落接缝——明置技能的写入方 / 界面入口另票，
        测试与将来的写方都走这一个入口（不能直接改 ``state.card_tags``：那样不会落
        ``tag_add``、回放也重建不出来）。

        ``owner`` = 来源实例的持有者座位（规范身份的一半，与 :class:`~sgs.state.CardTag`
        同形）；``skill_id`` 取引擎级接缝的规范 id :data:`_PUBLIC_FACE_SOURCE`。
        """
        return self.add_card_tag(
            card_id,
            CardTag(
                tag_type=CardTagType.PUBLIC_FACE,
                owner=int(owner),
                skill_id=_PUBLIC_FACE_SOURCE,
            ),
        )

    def add_card_tag(self, card_id: int, tag: CardTag) -> bool:
        """给一张**实体牌**挂一个标签（M6 票 09 的唯一写入口；spec D12）。

        标签是**牌上的持久事实、与区域无关**：牌在牌堆 / 手牌 / 弃牌堆 / 处理区都照样带它，
        故这里不做任何区域判断。写入口先读登记表（:func:`~sgs.data.card_tag_spec`）——
        **未登记的类型读不到"清除触发"**，在这里就 fail-closed，不让它落进状态。
        同一标签重复挂是幂等的（返回 ``False``）。返回值 = 状态真的变了吗。

        票 12：挂上 ``PUBLIC_FACE`` 就是"这张牌的牌面从此公开"——若它此刻在处理区，
        同步把它从 :attr:`_processing_concealed` 移出（视图层立刻按正面画）。
        """
        if card_id < 0:
            raise ValueError(
                f"牌 {card_id} 是虚拟牌：虚拟牌不落任何区域、也不持久存在，不能挂标签"
            )
        self.state.card(card_id)  # 未知 card_id ⇒ 越界失败（fail-closed）
        card_tag_spec(tag.tag_type)  # 未登记的类型在写入口拒绝
        tags = self.state.tags_of(card_id)
        if tag in tags:
            return False
        self.state.card_tags[card_id] = (*tags, tag)
        self._emit_tag(TagAddDelta, card_id, tag)
        if tag.tag_type is CardTagType.PUBLIC_FACE:
            self._processing_concealed.discard(int(card_id))
        return True

    def _emit_tag(self, model: type, card_id: int, tag: CardTag) -> None:
        """落一条标签增删 delta（M6 票 20）：牌面 + 标签类型 + 来源实例（帧外坐标 = 0）。"""
        self.emit_delta(
            model(
                card=self.state.card(card_id),
                tag_type=tag.tag_type,
                owner=tag.owner,
                skill_id=tag.skill_id,
            )
        )

    def clear_card_tags(
        self,
        trigger: CardTagClear,
        *,
        cards: tuple[int, ...] | None = None,
        tag_types: tuple[CardTagType, ...] | None = None,
    ) -> int:
        """按**清除触发**清标签（M6 票 09；D12 的"生存期"唯一执行入口）。

        逐张牌留下"触发不等于 ``trigger``"的标签，清空即删掉该牌的表项；返回清掉的条数。
        M6 只把 ``TURN_END`` 接到真实触发点（:meth:`_clear_turn_effects`）；``LEAVE_ZONE`` /
        ``USED_OR_PLAYED`` 这两类形状**无载体**，触发点随后续里程碑的载体一起接
        （形状由 ``tests/test_tags.py`` 的构造测试钉住）。**不发 delta**：与
        ``add_hand_card_prohibition`` 同姿态——没有 JSON 读者，回放按同一条技能决策重建。

        ``cards``（feng-yujin 票 03）：**只清这批牌**。``ENTER_DISCARD`` 走这一档——它逐张
        按"这张牌进入了弃牌堆"判，不能按 trigger 全局清（还有别的牌带着同类标签在手牌 /
        装备区）。缺省 ``None`` = 既有行为（按 trigger 清全部）。

        ``tag_types``（bingshi-jie-lu-yusheng 票 01；用户 2026-12-08 裁 D2 = A）：**只清这几
        种标签**。二轮发现的跨技能风险：`自书` 与 `润微` 都用 `LEAVE_ZONE`，而本入口是按
        触发清、不按类型——润微的阶段末清扫会把同一张牌上的自书标签一起清掉（自书少弃一次
        牌）。缺省 ``None`` = 既有行为（按 trigger 清这类触发下的**全部**标签），故既有两个
        调用点逐字节不变。
        """
        if not self.state.card_tags:
            return 0
        removed = 0
        targets = (
            list(self.state.card_tags)
            if cards is None
            else [card_id for card_id in cards if card_id in self.state.card_tags]
        )
        for card_id in targets:
            tags = self.state.card_tags[card_id]
            gone = tuple(
                tag
                for tag in tags
                if card_tag_spec(tag.tag_type).clear_trigger is trigger
                and (tag_types is None or tag.tag_type in tag_types)
            )
            kept = tuple(tag for tag in tags if tag not in gone)
            removed += len(gone)
            if kept:
                self.state.card_tags[card_id] = kept
            else:
                del self.state.card_tags[card_id]
            for tag in gone:
                self._emit_tag(TagRemoveDelta, card_id, tag)
        return removed

    def _prune_card_tags(self) -> None:
        """清掉来源实例已消失的标签，并逐条落 ``tag_remove``（M6 票 20 / 票 09 的清理入口）。"""
        for card_id, tag in prune_card_tags(self.state):
            self._emit_tag(TagRemoveDelta, card_id, tag)

    def _clear_enter_discard_tags(self, cards: tuple[Any, ...]) -> None:
        """这批牌进入弃牌堆后，清掉 ``CardTagClear.ENTER_DISCARD`` 的标签（feng-yujin 票 03）。

        **调用点必须在 MOVE_AFTER 派发完成之后**：标签自身效果（【定乱】的"非因使用 / 打出
        而进入弃牌堆 ⇒ 拥有者摸 1 张"）要先读到标签，再让它消失。逐张按 ``cards`` 清，不按
        trigger 全局清（别的牌身上的同类标签还在手牌 / 装备区）。无标签时**零动作**。
        """
        if not self.state.card_tags or not cards:
            return
        self.clear_card_tags(
            CardTagClear.ENTER_DISCARD,
            cards=tuple(int(card.card_id) for card in cards),
        )

    def _note_zhengsu_use(self, seat: int, card: Any) -> None:
        """整肃（擂进 / 变阵）记一次使用：**只有自己的出牌阶段**里的使用才算（票 02）。

        判据从"座位上有任务字段"改成"座位上有整肃标记"（zhujun 票 02 起任务住
        :class:`~sgs.state.Marker`）；没有任何整肃标记时零动作。
        """
        from sgs.skills import zhengsu_note_use

        player = self.state.player(seat)
        if not player.markers:
            return
        if self.state.phase is not Phase.PLAY or self.state.turn_seat != seat:
            return
        zhengsu_note_use(player, card)

    def _note_zhengsu_discard(self, owner: int | None, cards: Any) -> None:
        """整肃（鸣止）记一次弃置：只数**当前回合角色自己**在弃牌阶段里的弃置。

        **弃牌阶段结束即关上记账窗口**（bug-batch-2026q6 票 08）：`PHASE_DISCARD_END` 里
        奖励摸牌触发的【突袭】弃置仍是 `MoveReason.DISCARD`，但已不属于「弃牌阶段内」；
        此时任务成败已判定、奖励已发，再记只会把成功改写成"不可能 / 失败"。窗口的右界
        由 :meth:`_phase_discard_end` 在派发前落进 `_turn_data`（阶段体挂起重入也不会丢）。
        """
        from sgs.skills import zhengsu_note_discard

        if owner is None:
            return
        seat = int(owner)
        if self.state.phase is not Phase.DISCARD or self.state.turn_seat != seat:
            return
        if self._turn_data.get("discard_phase_over"):
            return
        player = self.state.player(seat)
        if not player.markers:
            return
        zhengsu_note_discard(player, cards)

    def _expire_turn_skill_grants(self) -> None:
        """回合收尾：收回 ``grant_skill(..., until_turn_end=True)`` 授出的技能。

        ``Player.turn_granted_skills`` 只记录**本次临时授予真正新增的那一份**。到期时先清
        名单、再逐条 :meth:`revoke_skill`：清掉 ``granted_skills`` 里的那一份并落一条
        ``skill_lose``；若目标还由武将牌 / 装备 / 派生等其它载体提供同名技能，
        :meth:`revoke_skill` 不会动它。不依赖授予者技能是否还在、是否失效。
        """
        for player in self.state.players:
            pending = tuple(player.turn_granted_skills)
            if not pending:
                continue
            # 先清名单：revoke 本身也会擦这条记录，且不得在回调里重复回收。
            player.turn_granted_skills.clear()
            for skill_id in pending:
                if skill_id in player.granted_skills:
                    self.revoke_skill(player.seat, skill_id)

    def _clear_turn_effects(self) -> None:
        """回合末清理作用域 = ``TURN`` 的座位级效果（M6 票 04；票 05 补【咆哮】②、
        票 08 补手牌上限加式；势桓阶票补「本回合结束时到期」的技能授予）。

        七样一起清：失效记录（逐条落 ``skill_suppress = false``，使"可恢复"在记录流里
        可被看见）、手牌禁令、红桃【杀】加伤目标、【咆哮】②的"下一次【杀】伤害 +1"
        待消费标记、M6 票 06 的"本回合造成过伤害"（【诛害】的判据）、M6 票 08 的
        手牌上限加式（【清俭】/【集智】的 +X），以及
        :meth:`Engine.grant_skill` 以 ``until_turn_end=True`` 授出的技能（逐条走
        :meth:`revoke_skill` 收回）。与【酒】/【裸衣】同一收尾点
        （:meth:`_turn_after_end`），故"本回合"的作用域不跨回合。

        失效那一档有**四个作用域**，清理口径各不相同（shiji-yong-shenmachao 票 02 +
        mo-guanyu 票 03）：
        ``TURN`` / ``UNTIL_BLACK_DISCARD`` 对所有座位清（"本回合"是上限）；
        ``UNTIL_OWN_TURN_END`` 只对**正在结束回合的那个座位**清，其余座位原样留着；
        ``UNTIL_OTHER_DEATH`` 在这里**不清**（寿命跨回合，到期点 = 任意角色确认死亡，
        见 :meth:`_expire_other_death_suppressions`）。
        """
        ending_seat = self.state.turn_seat
        for player in self.state.players:
            # huangfusong 票 03 / zhujun 票 02：整肃是**回合任务**，回合末一律清掉（不论
            # 结算过没有）。任务本体是一枚标记 ⇒ 逐枚移去（失败的 / 没结算到的那一枚也在
            # 这里清）；本方法没有承载帧，故与其它回合末 delta 一样按 ``frame_id=0`` 落。
            if player.markers:
                from sgs.skills import zhengsu_markers

                for marker in zhengsu_markers(player):
                    self.remove_marker(
                        None,
                        player.seat,
                        name=marker.name,
                        source_seat=marker.source_seat,
                        source_skill_id=marker.source_skill_id,
                    )
            for record in tuple(player.suppressed_skills):
                if record.scope is SkillSuppressionScope.UNTIL_OWN_TURN_END:
                    # shiji-yong-shenmachao 票 02：这一档只在**该座位自己的**回合末到期。
                    # 别的座位的回合末碰都不碰（这是它与 TURN 的唯一差别）；施加时它正
                    # 是当前回合角色 ⇒ `sticky` 让本次先跳过（"其下个回合"还在后面），
                    # 翻回 False 后留到它下一个回合末再清。
                    if ending_seat is None or int(player.seat) != int(ending_seat):
                        continue
                    if record.sticky:
                        index = player.suppressed_skills.index(record)
                        player.suppressed_skills[index] = record.model_copy(
                            update={"sticky": False}
                        )
                        continue
                elif record.scope not in (
                    SkillSuppressionScope.TURN,
                    SkillSuppressionScope.UNTIL_BLACK_DISCARD,
                ):
                    continue
                player.suppressed_skills.remove(record)
                self.emit_delta(
                    SkillSuppressDelta(
                        seat=player.seat,
                        skill_id=record.skill_id,
                        suppressed=False,
                        scope=record.scope,
                        predicate=record.predicate,
                    ),
                    frame_id=0,
                    depth=self.stack.depth,
                )
            self.clear_hand_card_prohibitions(player.seat)
            # 【维清】② 的「本回合使用♣牌无距离和次数限制」（mo-caozhi 票 01；用户裁定 A5）：
            # 作用域 = **本回合**（不是"自己的回合"），故对所有座位逐个清——翻面可能发生在
            # 别人的回合里。失效 / 失去技能不撤销它（所以它不在技能实例上，清理点只有这里）。
            player.club_use_exempt = False
            player.xiongluan_target = None
            player.heart_slash_bonus_against.clear()
            # 界【烈弓】② 的"本次使用"记账：正常由 RESOLVE_AFTER_END 清扫钩子清；这里兜底
            # （使用流程被异常中断 / 构造局面直接写字段时下一回合从干净状态起）。
            player.liegong_bonus = None
            # 神马超【霆威】【3】 的"此牌对其 +1"记账（shiji-yong-shenmachao 票 01）：同一
            # 兜底点——它没有 RESOLVE_AFTER_END 清扫钩子，回合末是唯一定点清理。
            player.tingwei_bonus = None
            # 界魏延移动版【奇谋】的两个作用域：次数那一轴正常在出牌阶段末单独清；这里
            # 把两轴都兜底清掉（回合结束是一切"本回合 / 本阶段"的收尾点）。
            player.qimou_distance_x = 0
            player.qimou_count_x = 0
            # lukang-mobile 票 01 陆抗移动版【决堰】：次数那一轴正常在出牌阶段末清；本回合
            # 无距离限制那一轴活到回合末。两轴都在这里兜底。
            player.duanyan_slash_bonus = 0
            player.duanyan_no_distance = False
            player.damage_dealt_this_turn = False
            # jushou-lusu 票 01 的【矢北】：与上一位同一复位点（作用域 = 一个回合。
            # 不是"自己的 TURN_START"——别人的回合里挨打也算本回合的第 X 次）。
            player.damage_taken_this_turn = 0
            # 「未弃置过牌」检测器的复位点（用户 2026-11-05 裁定：回合结束后置 True）。
            player.discarded_this_turn = False
            # sp5-pangtong-liuqi 票 05 的两条**回合作用域**事实（刘琦【屯江】的判据；
            # 用户 2026-11-12 签 Q6 = 引擎侧）。与上面那一批同一收尾点。
            player.play_phase_skipped_this_turn = False
            player.designated_other_this_turn = False
            # yijiang-2014-round3 票 03 曹真移动版【司敌】② 的兜底（正常收尾在 `_phase_play_end`）。
            player.sidi_slash_penalty = 0
            # SP武将组5【观微】的「本回合使用过的牌花色」记录（Q10 = 引擎侧）与【凤魄】的
            # 记账：作用域 = 本回合 / 本阶段，回合末一并兜底清掉。
            player.turn_card_suits.clear()
            player.fengpo_bonus = None
            player.fengpo_used = None
            # sp5-pangtong-liuqi 票 02 刘琦【问计】：本回合收到的牌名集合（禁令的读面）。
            player.wenji_names = ()
            # sp1-sunshangxiang-maliang 票 01 马良【应援】：本回合已发动过的牌名
            # （"每种牌名每回合限一次"的读面）。同一收尾点、同一姿态。
            player.yingyuan_names = ()
            # jie-yijiang-2014-mobile 票 01【定品】的两条本回合事实：使用 / 弃置过的牌的
            # 大类记录与"不能再对其发动"的禁令，作用域都是**一个回合**（与上一位同一复位点）。
            player.turn_card_entries.clear()
            player.dingpin_barred_targets.clear()
            player.hand_limit_bonus = 0
            # 群英包·「锋势」陆逊【连营】的两条「下一张牌」待生效位（qunying 票 01）：
            # 正常由它自己的 ``USE_DESIGNATE_TARGET`` 强制钩子在兑现时清；这里兜底复位
            # （状态位一直在真没用上 / 使用流程被异常中断时，下一回合从干净状态起）。
            player.lianying_unlimited_after = -1
            player.lianying_chain_after = -1
            # 【双雄】本回合的转化许可（huo-wolong-yanliang 票 02）：作用域 = 一个回合。
            player.shuangxiong_judge_color = None
            self._clear_paoxiao_bonus(player.seat)
            # yijiang-2011-chengong-masu 票 01：陈宫【智迟】的作用域 = 伤害发生所在**那个回合**
            # （它只在别人的回合里挂上）⇒ 回合末**对所有座位**清，不能只清回合角色。
            self._clear_zhichi_active(player.seat)
            # 背水批·票 01 陈武董袭【毅烈】：正常由 `_phase_play_end` 清；这里兜底
            # （出牌阶段被中途打断 / 操作者在本阶段阵亡时，下一回合从干净状态起）。
            self._clear_yilie_state(player.seat)
            # 谋关羽【武圣】②：同一条"本阶段"作用域，同一条兜底。
            self._clear_mou_wusheng_state(player.seat)
        # 牌标签的"本回合不计入"（M6 票 09）：与其它 ``TURN`` 作用域状态同一收尾点，
        # 走声明触发的唯一入口（逐类型读登记表，不在这里特判标签类型）。
        self.clear_card_tags(CardTagClear.TURN_END)
        # 本回合结束时收回的「获得」技能（势桓阶【共谋】的框架前置，用户 2026-12-23 签）：
        # 在 TURN_END 钩子与其它回合清理之后收，故牌面「直至本回合结束」覆盖整个回合。
        self._expire_turn_skill_grants()
        reset_turn_skill_state(self.state)

    def reveal_card(self, frame: Frame | None, seat: int, card: CardRef) -> None:
        """把 ``seat`` 展示的**一张**牌标成公开事实并落一条 ``show``（M5-06 / shan-shenzhaoyun 票 02）。

        单张展示走这里（【火攻】的目标亮 1 张 / 【义绝】/【攻心】/【御策】/【过论】/【蛊惑】
        验明 / 【涯角】…）。**一批**展示（"展示所有手牌"这类牌面没写"依次展示"的）走
        :meth:`reveal_cards`：一批 = 一条 ``show``，不拆成一张一条。

        行为与票 12 起的旧实现逐字节一致——它就是 ``reveal_cards(frame, seat, (card,))``
        的单张特例；``from_zone`` = **调用这一刻** ``locate(state, card_id)`` 的结果
        （``hand`` / ``equip`` / ``judge`` 带座位，``deck`` / ``processing`` 无座位），
        并且若这张牌此刻在处理区，从 :attr:`_processing_concealed` 移出（【蛊惑】验明后的
        舞台 / 视图立即按正面画）。
        """
        self.reveal_cards(frame, seat, (card,))

    def reveal_cards(
        self, frame: Frame | None, seat: int, cards: Sequence[CardRef]
    ) -> None:
        """把 ``seat`` 展示的**同一批**牌标成公开事实，按区各落**一条** ``show``。

        牌面没写"依次展示"的展示**一次全给**（用户 2026-12-10 的规则：「凡是没说依次展示
        的，那就是一下子全展示」）。同一批牌按**调用这一刻**的 ``locate(state, card_id)``
        分组（读在搬牌之前）：每个区一条 :class:`ShowEventDelta`，``cards`` = 该区的**全部**
        牌——手牌 + 装备的"展示自己所有牌"因此最多两条（``hand@seat`` / ``equip@seat``），
        各一次全给；牌堆顶的一批仍只有一条（``deck``，无座位）。

        次序是确定性的：组按**首次出现**顺序，组内按传入顺序（调用方给的展示序）。
        **只揭示、不移动**——牌仍留在原区（所以不是 ``card_move``、不进牌守恒），也**不写
        任何"已知"状态**：展示不是持久知识，记录流里的这一条就是全部公开事实。

        票 12 的处理区规则对**每一张**照旧：亮出即把它从 :attr:`_processing_concealed`
        移出（【蛊惑】验明后的舞台 / 视图立即按正面画）；持久公开性仍**不**写标签。

        单张调用与 :meth:`reveal_card` 的记录逐字节相同（``reveal_card`` 就是它的单张
        特例）。
        """
        frame_id = frame.frame_id if frame is not None else 0
        groups: dict[ZoneRef, list[CardRef]] = {}
        for card in cards:
            self._processing_concealed.discard(int(card.card_id))
            groups.setdefault(locate(self.state, int(card.card_id)), []).append(card)
        for from_zone, group in groups.items():
            self.emit_delta(
                ShowEventDelta(
                    seat=seat,
                    cards=tuple(group),
                    from_zone=from_zone,
                ),
                frame_id=frame_id,
                depth=self.stack.depth,
            )

    def reveal_deck_cards(
        self, frame: Frame | None, *, seat: int, count: int
    ) -> tuple[CardRef, ...] | None:
        """把牌堆顶 ``count`` 张**公开展示**并落一条 ``show``（bingshi-jie-lu-yusheng 票 02）。

        **只揭示、不移动、不动牌序**：展示的牌仍留在牌堆顶；与
        :meth:`need_deck_cards` 的"私下观看"、:meth:`draw_open` 的"亮出进处理区"
        是三个不同的事实。候选 / 验收：短牌走 :meth:`need_deck_cards` 的同一条口径
        （弃牌堆洗混补足；两堆皆空 ⇒ 平局并返回 ``None``，调用方不再发询问）。

        ``seat`` = **展示者**（牌堆没有持有者）；``frame`` 是承载帧，记录坐标与那次结算的
        其它 delta 同帧。**不写任何"已知"状态**：记录流里的这一条就是全部公开事实。

        票 02（spec D2）：与 :meth:`reveal_card` 统一落 :class:`ShowEventDelta`
        （``from_zone = deck``，无座位）；旧 ``deck_reveal`` 只留给旧录像。
        """
        cards = self.need_deck_cards(frame, count)
        if cards is None:
            return None
        self.emit_delta(
            ShowEventDelta(seat=int(seat), cards=cards, from_zone=ZoneRef(Zone.DECK)),
            frame_id=(frame.frame_id if frame is not None else 0),
            depth=self.stack.depth,
        )
        return cards

    # -- 询问 ---------------------------------------------------------------

    @staticmethod
    def _ask_identity(
        kind: QueryKind, actor: int, frame: Frame | None
    ) -> tuple[object, ...]:
        """一次询问的**逻辑身份**（票 02 的应答归属）：同一问重入时不变，不同的问不同。

        = ``(kind, actor, 发问帧身份)``；发问帧身份见 :func:`_ask_origin`。带承载帧的询问
        必须把帧传进来；``None`` 只留给真的没有承载帧的发问（回合环那两问）。身份**不**含
        询问序号：序号每次重入都新取一个，拿它当身份会把"同一问的重入"认成新的一问。
        """
        return (
            kind,
            actor,
            None if frame is None else _ask_origin(frame),
        )

    def ask(
        self,
        build: Callable[[int], Query],
        *,
        identity: tuple[object, ...],
        actor: int,
        timing: Timing | None = None,
        frame: Frame | None = None,
    ) -> Action | _Suspend | _Cancelled:
        """把一次询问交给参与者；**只有这一问自己**被接受过时，才直接返回那条应答。

        **阵亡闸（dead-actor-in-flight 票 01）**：``actor`` 已阵亡、且不是死者本人的死亡时
        技能派发 ⇒ **不开询问、不落 ``QueryRecord``、不占询问序号**，直接返回
        :data:`Cancelled`。判据在 :meth:`_refuse_ask`；``ask_query`` 等各询问助手在**读帧内
        缓存之前**也各查一次同一个判据（并把 ``timing`` / ``frame`` 一并传来），使"重入时
        读到死亡前存下的应答"同样被取消。``ask`` 是最后一道闸：不带上下文的直接调用（回合环
        那两问）按"窗口不适用"处理。

        票 02（界司马懿【反馈】）：派发环在跑完一条 effect（它压出了子帧）之后**继续**问下
        一个实例，于是恢复点落在新子帧上——被挂起的那一问还没重入，应答却先回来了。旧实现
        「``_answer`` 非空就交还」让下一问（无懈收集式窗口）吃掉它；那一问的候选里根本没有
        这条动作，fail-closed 于是抛 ``NotImplementedError``。

        故应答按询问身份记账（:meth:`_ask_identity`）：这里只取走 ``identity`` 名下那条；
        取不到就照常建询问、挂起。**被孤立的应答不丢**（:attr:`_answers`）——它那一问真正重入
        时取走，不重问（``CODING_STANDARDS.md`` §3）。这是对侦察稿选项 (d) 的**落地读法**：
        侦察稿写的是"被孤立的应答随下一次 ``submit`` 覆盖、那一问重问一遍"，本项目按 §3 改成
        "留到它自己那一问重入"；上限与淘汰是登记过的程序化约定，见
        :data:`_ANSWER_BACKLOG_LIMIT`。

        **身份粒度** = ``(kind, actor, 发问帧身份)``：同一帧里同一 kind+actor 的两个不同
        询问仍共用一个身份（要更细得用各帮手的**询问标识**，本票不做）；真的没有承载帧的
        只剩回合环那两问（``PLAY_PHASE`` / ``DISCARD``），它们没有帧号可区分，只按
        ``(kind, actor)`` 认同一问。
        """
        if self._refuse_ask(actor, timing=timing, frame=frame):
            return Cancelled
        accepted = self._answers.pop(identity, None)
        if accepted is not None:
            answer, structured = accepted
            # 复合动作的载荷按**对象身份**认领（:meth:`_take_structured_activation`）：应答
            # 可能在别的询问先回来之后再被取走，标记不能指望一直躺在引擎上。
            self._structured_activation = structured
            return answer
        seq = self._next_seq()
        query = build(seq)
        # 归属定格（bingshi-shi-lusu 票 05）：这一问归**此刻正在跑的那条技能**。询问自带的
        # `skill_id` 是短 id（`<短>:<步骤>`），而钩子可以跑在别人的 SKILL 帧里 —— 到了
        # 接入层再猜就晚了（帧上的钩子键那时已经还原）。`exclude=True` ⇒ 不进记录流。
        ask_skill = self._ask_skill_of(frame)
        if ask_skill is not None:
            query = query.model_copy(update={"ask_skill": ask_skill})
        self._emit(QueryRecord(seq=seq, query=query))
        self.pending = query
        self._asked_identity = identity
        # ai-view 票 04：起因在**提问那一刻**定格。应答发生在挂起之后——钩子作用域早已
        # 退出、甚至帧也换了——故步骤答案的盖戳源必须是这里存下的那一层（见 `_note_public_answer`）。
        self._pending_answer_cause = self._active_cause()
        return SUSPEND

    def _ask_skill_of(self, frame: Frame | None) -> str | None:
        """这一问归**哪条技能**（全限定 id；提问那一刻从承载帧读，bingshi-shi-lusu 票 05）。

        取序与派发层的"谁在跑"同一条：``running_skill``（钩子 / 接缝作用域里恒有）→
        ``skill_id``（主动技的 SKILL 帧）。两档都没有 ⇒ ``None``（纯窗口，接入层走卡牌表）。
        """
        data = None
        if frame is not None:
            data = frame.data
        else:
            frames = getattr(self.stack, "frames", ()) or ()
            if frames:
                data = frames[-1].data
        if not data:
            return None
        skill_id = data.get(RUNNING_SKILL_KEY) or data.get("skill_id")
        return None if not skill_id else str(skill_id)

    def _answer_to(self, action: Action) -> None:
        """把被接受的应答记在**接受它的那一问**名下（票 02 的应答归属），并清掉挂起态。

        键 = ``ask`` 挂起时记下的 :attr:`_asked_identity`：别的询问（哪怕同一 actor、同一帧）
        取不到它，只有把挂起态推进到它自己那一问，才取得走。
        """
        assert self._asked_identity is not None, "被接受的应答必须有它所属的那一问"
        if len(self._answers) >= _ANSWER_BACKLOG_LIMIT:
            # 病态局面的兜底（见 _ANSWER_BACKLOG_LIMIT）：淘汰最旧的一条，它那一问会重问。
            self._answers.pop(next(iter(self._answers)))
        self._answers[self._asked_identity] = (action, self._structured_activation)
        # ai-view 票 04 的第二个写入点：把**真实动作**盖戳进公开面（在清 `pending` 之前，
        # 因为窗口种类 / 应答者 / 窗口主体都要从这一问上读）。
        self._note_public_answer(action)
        self._asked_identity = None
        self.pending = None

    def submit(self, response: object) -> None:
        """接受一个应答；合法性 = **成员判定**（含 W4-1 的复合动作例外）。

        三类非法输入都在这里拒绝（票 24）：**结构损坏**（payload 不在行动 schema 内）/
        **应答序号陈旧**（``answers_seq`` 失配）/ **不在候选集合内**。三者都先写一条
        ``accepted = false`` 的 ``action`` 记录再抛 :class:`IllegalActionError`——
        拒绝本身也必须可观测；被拒前不碰任何游戏状态，也不重试、不超时。

        **W4-1 的例外**：``ActivateSkill`` 还多一条"复合动作"的路——它**不要求**在
        ``legal_actions`` 里，但只对 ``PLAY_PHASE`` / ``SKILL_ACTIVATION`` 开放，且必须
        通过 :func:`sgs.skills.validate_activation`。失败时首因写进拒绝记录的 ``reason``；
        通过时照常落一条 ``accepted = true``，并把动作身份记到
        :attr:`_structured_activation` 供执行侧摊回答案。

        **W4-fix-2 的例外**（用户裁定 A：转化技只经预发动）：转化候选已从
        ``legal_actions`` 收回，故 ``submit`` 的"候选或结构化动作"之外多两条**同源**的路：

        - **转化确认**：``ActivateSkill(sources, targets)``（清单里的来源 / 目标）由
          :func:`sgs.skills.resolve_conversion_confirmation` 对回**内部候选池**里的那条
          普通使用 / 打出动作，通过即以**该动作**落账并执行；失败的首因同样落进拒绝记录；
        - **已解析的转化动作**：回放磁带（``TapePlayer``）与程序化提交直接给那条普通动作，
          成员判定改读内部池 ``transform_actions``——它本来就是本次询问的合法动作池。

        **W5-02a 的第四条路**：``UseCard.designations`` 非空 = 借刀的**附带指定**动作。
        它只对 ``PLAY_PHASE`` 开放，且必须是本次 ``PlayPhaseQuery.designation_actions``
        的成员（同源池，不接受"牌名 + 任意 A/Bn"）；不合格照样写拒绝记录、零状态改动。
        裸借刀的成员判定路径不变（暗发布，收回在 02b）。
        """
        pending = self.pending
        if pending is None:
            raise RuntimeError("当前没有待应答的询问")
        # 上一条经过校验器的复合动作若没被消费就进入了新的询问，标记不能跨询问存活
        # （它只服务"接受 → 建帧 / 派发"这一段）。
        self._structured_activation = None
        self._conversion_answer = None
        try:
            action = parse_action(response)
        except ValidationError as error:
            self._reject(
                MalformedAction(
                    answers_seq=_raw_answers_seq(response),
                    detail=_first_validation_issue(error),
                    raw=_raw_text(response),
                ),
                reason="结构损坏：payload 不在行动 schema 内",
            )
            raise IllegalActionError(
                reason_code="MalformedAction",
                message="应答结构损坏，解析不出任何一种行动构造子",
                expected="UseCard / Pass / EndPhase / DiscardCards / PlayCard / SelectCards 之一",
                got=_raw_kind(response),
                answers_seq=_raw_answers_seq(response),
            ) from error
        if action.answers_seq != pending.seq:
            self._reject(action, reason="answers_seq 陈旧")
            raise IllegalActionError(
                reason_code="StaleAction",
                message="应答的 answers_seq 与当前询问不符",
                expected=str(pending.seq),
                got=str(action.answers_seq),
                answers_seq=action.answers_seq,
            )
        designation_failure = self._designation_failure(action, pending)
        if designation_failure is not _NOT_DESIGNATION:
            if designation_failure is not None:
                # W5-02a：附带指定确实走了池校验，首个失败原因要落进记录（可观测）。
                self._reject(action, reason=f"附带指定校验失败：{designation_failure}")
                raise IllegalActionError(
                    reason_code="IllegalAction",
                    message=designation_failure,
                    expected="按借刀附带指定清单填写的持刀者 / Bn 组合",
                    got=action.kind,
                    answers_seq=action.answers_seq,
                )
            self._emit(ActionRecord(seq=self._next_seq(), accepted=True, action=action))
            self._answer_to(action)
            return
        if (
            action not in pending.legal_actions
            and getattr(pending, "structural", False)
            and isinstance(action, (ArrangeCards, SelectOptions))
        ):
            # **不枚举档**（huo-shenzhugeliang 票 02 的 ARRANGE；yijiang-2014-round2 票 21
            # 把同一档推广到 SELECT_OPTIONS）：候选只有一条兜底（恒等排列 / 最小骨架），
            # 答案由界面 / 参与者自己构造。ARRANGE 的形状校验在 `ask_arrange` 收答案时做；
            # 多选的形状**只有一份判据**（`is_legal_option_set`，与候选生成 / 骨架 / AI 构造
            # / 回放放行同一份），这里拿它拒掉区间外 / 池外 / 置灰 / 重复的集合。
            if isinstance(action, SelectOptions) and not is_legal_option_set(
                pending, action.choices
            ):
                # 上界读 `cap_of`（= 谓词的一半），**不是** `max_selected`：后者之上还有
                # "可选项只有这么几个"这一层，印出来玩家永远选不到（票 21 的受理侧文案）。
                cap = cap_of(pending)
                self._reject(action, reason="不枚举档：答复集合不满足形状谓词")
                raise IllegalActionError(
                    reason_code="IllegalAction",
                    message=(
                        "多选答复的形状不合法：每项须在本次选项池内、不重复、不含置灰项，"
                        f"且选了 {len(action.choices)} 项须落在 "
                        f"[{pending.min_selected}, {cap}] 内"
                    ),
                    expected="形状合法的 SelectOptions（池内 / 无重复 / 无置灰 / 长度在区间内）",
                    got=action.kind,
                    answers_seq=action.answers_seq,
                )
            self._emit(ActionRecord(seq=self._next_seq(), accepted=True, action=action))
            self._answer_to(action)
            return
        if action not in pending.legal_actions:
            confirmation = self._conversion_confirmation(action, pending)
            if confirmation is not _NOT_CONVERSION:
                if confirmation is not None:
                    # W4-fix-2：转化确认确实走了清单解析，首个失败原因要落进记录。
                    self._reject(action, reason=f"转化确认失败：{confirmation}")
                    raise IllegalActionError(
                        reason_code="IllegalAction",
                        message=confirmation,
                        expected="按转化技清单填写的来源 / 目标",
                        got=action.kind,
                        answers_seq=action.answers_seq,
                    )
                resolved = self._conversion_answer
                assert resolved is not None
                self._emit(
                    ActionRecord(seq=self._next_seq(), accepted=True, action=resolved)
                )
                # lei 票 06：转化技的**记录面只有普通使用**（没有技能归属），故在候选被接受、
                # 进入使用链的这一刻把"哪条技能转过这张牌"记进引擎的发动缓冲 —— 目标取解析
                # 后的动作自己的 `targets`（公开事实），不做第二份推导。
                self.note_skill_activation(
                    seat=pending.actor,
                    skill_id=action.skill_id,
                    targets=getattr(resolved, "targets", ()),
                    variant=conversion_voice_variant(
                        self.state, pending.actor, action.skill_id
                    ),
                )
                self._answer_to(resolved)
                return
            if action in pending.transform_actions:
                # 回放磁带 / 程序化提交：转化动作不在**暴露面**里，但仍是本次询问的合法池。
                self._emit(ActionRecord(seq=self._next_seq(), accepted=True, action=action))
                # lei 票 06：这条路没有"哪条技能"的提交意图（提交的就是候选本身），归属按
                # 与清单 / 确认**同一份**判据（`conversion_skill_ids`）从卡面 + 拥有的实例回答。
                for skill_id in conversion_skill_ids(
                    self.state, pending.actor, action.card
                ):
                    self.note_skill_activation(
                        seat=pending.actor,
                        skill_id=skill_id,
                        targets=getattr(action, "targets", ()),
                        variant=conversion_voice_variant(
                            self.state, pending.actor, skill_id
                        ),
                    )
                self._answer_to(action)
                return
            failure = self._structured_activation_failure(action, pending)
            if failure is _NOT_STRUCTURED:
                self._reject(action, reason="不在候选集合内")
                raise IllegalActionError(
                    reason_code="IllegalAction",
                    message="行动不在候选集合内",
                    expected="候选集合的成员之一",
                    got=action.kind,
                    answers_seq=action.answers_seq,
                )
            if failure is not None:
                # W4-1：结构化动作确实走了校验器，但第一个失败原因要落进记录（可观测）。
                self._reject(action, reason=f"预发动校验失败：{failure}")
                raise IllegalActionError(
                    reason_code="IllegalAction",
                    message=failure,
                    expected="按预发动清单填写的复合动作",
                    got=action.kind,
                    answers_seq=action.answers_seq,
                )
            self._emit(ActionRecord(seq=self._next_seq(), accepted=True, action=action))
            self._structured_activation = action
            self._answer_to(action)
            return
        self._emit(ActionRecord(seq=self._next_seq(), accepted=True, action=action))
        self._answer_to(action)

    def _designation_failure(
        self, action: Action, pending: Query
    ) -> str | None | object:
        """附带指定（W5-02a）：``None`` = 池成员，``str`` = 首个失败原因，哨兵 = 不是这条路。

        判据只有"提交带不带 ``designations``"与"它是不是**本次** ``PLAY_PHASE`` 的
        ``designation_actions`` 成员"——池由 :func:`sgs.effects.designation_actions_for`
        用既有目标谓词生成，故这里不写第二份 A / Bn 合法性。``answers_seq`` 已在
        ``submit`` 前段校验；池里每项的序号就是这一问的序号，成员判定因此也覆盖它。
        """
        if not isinstance(action, UseCard) or not action.designations:
            return _NOT_DESIGNATION
        if pending.kind != QueryKind.PLAY_PHASE:
            return "附带指定只在出牌阶段开放"
        if action not in pending.designation_actions:
            return "指定的持刀者 / 目标组合不在候选池内"
        return None

    def _conversion_confirmation(
        self, action: Action, pending: Query
    ) -> str | None | object:
        """转化技确认（W4-fix-2）：``None`` = 通过（答案存 :attr:`_conversion_answer`）。

        ``str`` = 首个失败原因；:data:`_NOT_CONVERSION` = 这不是一次转化技确认（不适用），
        交给既有的两条路。判据只有"这条技能此刻算不算转化技"（声明上的
        ``virtual_type_ids``）与"这一问有没有它的清单"——**合法性本身**由
        :func:`sgs.skills.resolve_conversion_confirmation` 在**内部候选池**里解析，
        与清单同源，不写第二份谓词。
        """
        if not isinstance(action, ActivateSkill):
            return _NOT_CONVERSION
        if pending.kind not in (
            QueryKind.PLAY_PHASE,
            QueryKind.DODGE,
            QueryKind.PEACH,
            QueryKind.RESPOND,
        ):
            return _NOT_CONVERSION
        if action.skill_id not in owned_conversion_skill_ids(self.state, pending.actor):
            return _NOT_CONVERSION
        steps = (pending.transform_preactivations or {}).get(action.skill_id, ())
        if not steps:
            return f"技能 {action.skill_id} 此刻没有可用的转化清单"
        resolution = resolve_conversion_confirmation(
            self.state,
            pending.actor,
            action.skill_id,
            action.picks,
            action.choices,
            pending.transform_actions,
            steps=steps,
        )
        if isinstance(resolution, str):
            return resolution
        self._conversion_answer = resolution
        return None

    def _structured_activation_failure(
        self, action: Action, pending: Query
    ) -> str | None | object:
        """复合动作的校验（W4-1）：``None`` = 通过；``str`` = 首个原因；哨兵 = 不适用。

        只有两类询问有资格让"不在候选里"的 ``ActivateSkill`` 通过：

        - ``PLAY_PHASE``：该技能必须在 :attr:`PlayPhaseQuery.preactivations` 里（可用性
          的第二个真源；未迁移的技能仍走骨架候选的成员判定）；
        - ``SKILL_ACTIVATION``：必须是这一问**面上**的一条候选、且**它**随询问下发了清单
          （票 01 起一条面可以有多条候选：逐候选的清单住
          :attr:`SkillActivationQuery.activation_preactivations`，单候选的旧面仍由
          ``preactivation`` 兜底）。

        其余询问（响应窗口 / 选项 / 选牌…）一律不适用——不然一次响应里的
        ``ActivateSkill`` 就能绕过窗口的候选集合。
        """
        if not isinstance(action, ActivateSkill):
            return _NOT_STRUCTURED
        if pending.kind == QueryKind.PLAY_PHASE:
            if action.skill_id not in pending.preactivations:
                return _NOT_STRUCTURED
            frame = None
        elif pending.kind == QueryKind.SKILL_ACTIVATION:
            face = pending.skill_ids or (pending.skill_id,)
            if action.skill_id not in face:
                return _NOT_STRUCTURED
            steps = pending.activation_preactivations.get(action.skill_id) or (
                pending.preactivation if action.skill_id == pending.skill_id else ()
            )
            if not steps:
                return _NOT_STRUCTURED
            # 被动入口的池常要读**真帧**（【流离】的使用者 / 【麒麟弓】的目标）：
            # 挂起期间栈顶就是发问的那一帧，校验器必须读同一份上下文。阶段体 / 回合末这类
            # **帧外**时机没有栈顶（帧住 ``_turn_data``），退回发问时记下的承载帧（票 20）。
            frame = self.stack.top if self.stack else self._activation_frame
        else:
            return _NOT_STRUCTURED
        return validate_activation(
            self.state,
            pending.actor,
            action.skill_id,
            action.picks,
            action.choices,
            timing=pending.timing,
            frame=frame,
        )

    def _reject(self, action: Action | MalformedAction, *, reason: str) -> None:
        """把一次被拒应答写进记录流（``accepted = false``）；不碰任何游戏状态。"""
        self._emit(
            ActionRecord(seq=self._next_seq(), accepted=False, reason=reason, action=action)
        )

    def _build_query(
        self,
        kind: QueryKind,
        actor: int,
        timing: Timing,
        seq: int,
        *,
        dying: int | None = None,
        payload: RespondContext
        | SelectContext
        | DodgeContext
        | SkillActivationContext
        | SelectOptionContext
        | SelectOptionsContext
        | ArrangeContext
        | DistributeContext
        | None = None,
        revealed: tuple[CardRef, ...] = (),
    ) -> Query:
        actions = legal_actions_for(
            self.state, actor, kind, answers_seq=seq, dying=dying, payload=payload
        )
        preactivations: dict[str, tuple[Step, ...]] = {}
        auto_start: tuple[str, ...] = ()
        designation_actions: tuple[UseCard, ...] = ()
        card_preactivation_manifests: dict[str, tuple[Step, ...]] = {}
        if kind is QueryKind.PLAY_PHASE:
            # W4-1：可用性从**候选回调**来（骨架仍在），清单按同一批技能 id 渲染。
            # 已翻到预发动的技能（``preactivated``）把骨架从候选里删掉——可用性只剩这份
            # 清单；清单渲不出来 ⇒ 该技能此刻不可用（声明错误应当可见，不 fail-open）。
            offered = tuple(
                action.skill_id
                for action in actions
                if isinstance(action, ActivateSkill)
            )
            preactivations = preactivations_for(
                self.state, actor, offered, timing=timing
            )
            # qunying 票 11：前一个事件结算完、下一个事件待选 ⇒ 点名这条技能，界面直接
            # 摊开它的清单（玩家不再点第二次技能按钮）。判据来自技能声明；**只有真有清单**
            # 的技能才点名（标了却没有东西可展开 = 不应发生，客户端也就不会开空面）。
            auto_start = tuple(
                skill_id
                for skill_id in auto_start_for(self.state, actor, offered)
                if skill_id in preactivations
            )
            flagged = preactivated_skill_ids()
            if flagged:
                actions = tuple(
                    action
                    for action in actions
                    if not (
                        isinstance(action, ActivateSkill)
                        and action.skill_id in flagged
                    )
                )
            # W5-02b：借刀的**附带指定池**与从它派生的两步清单。两者都不进记录流
            # （``exclude``）。裸候选已在候选生成处（`_play_phase`）收回 ⇒ 可用性只剩
            # 这份清单；池服务第四条提交路。
            designation_actions = designation_actions_for(self.state, actor, seq)
            card_preactivation_manifests = card_preactivations(designation_actions)
        # W4-fix-2：转化候选从**暴露面**收回（`legal_actions` 里不再有"红牌直接当
        # 【杀】"），但**内部池**照旧保留——清单 / 确认 / 回放成员判定都读这一份，故
        # "清单 = 候选"没有第二份谓词。
        #
        # W4-fix-6（A）：响应窗口按**语境**（`RespondContext`）而不是按询问种类区分；
        # W5-02b 起借刀杀人的"被迫使用"与其余响应窗口同形（目标由窗口承载）。
        #
        # W7-01b：`fixed_target=True` 只声明"本语境的目标由窗口承载"，**不再**无条件省掉
        # 目标步——`_manifest_steps` 按候选回答：目标完全唯一（求桃 / 【万箭】 / 无方天的
        # 借刀）⇒ 仍只有来源步；多目标候选（W7 的方天式额外目标）⇒ 下发 `1..max` 目标步
        # （借刀窗口的首项 = Bn）。因此这里**不**把 RESPOND 一类简单设成 `False`。
        internal_transform_actions = transform_candidates(kind, actions)
        transform_preactivations = conversion_preactivations(
            self.state,
            actor,
            internal_transform_actions,
            fixed_target=kind in (
                QueryKind.PEACH,
                QueryKind.DODGE,
                QueryKind.RESPOND,
            ),
            # 票 12：源牌级置灰要读**语境**（`check_usable` 的第一条是时机）。映射只在这里
            # 做一次，清单派生不自己按询问种类猜。
            context=_conversion_use_context(kind),
        )
        actions = tuple(action for action in actions if not is_transformed_action(action))
        view = project(
            self.state, actor, concealed_processing=self._processing_concealed
        )
        if kind is QueryKind.PLAY_PHASE:
            return PlayPhaseQuery(
                seq=seq,
                actor=actor,
                timing=timing,
                prompt="出牌阶段：使用一张牌，或结束出牌阶段。",
                legal_actions=actions,
                view=view,
                revealed=revealed,
                preactivations=preactivations,
                transform_preactivations=transform_preactivations,
                transform_actions=internal_transform_actions,
                designation_actions=designation_actions,
                card_preactivations=card_preactivation_manifests,
                auto_start=auto_start,
            )
        if kind is QueryKind.DISCARD:
            player = self.state.player(actor)
            count = discard_count(self.state, player)
            return DiscardQuery(
                seq=seq,
                actor=actor,
                timing=timing,
                prompt=f"弃牌阶段：请弃置 {count} 张手牌。",
                legal_actions=actions,
                view=view,
                count=count,
                revealed=revealed,
            )
        if kind is QueryKind.DODGE:
            return DodgeQuery(
                seq=seq,
                actor=actor,
                timing=timing,
                prompt="以你为目标的【杀】生效前：是否使用【闪】？",
                legal_actions=actions,
                view=view,
                revealed=revealed,
                transform_preactivations=transform_preactivations,
                transform_actions=internal_transform_actions,
            )
        if kind is QueryKind.PEACH:
            if dying is None:
                raise ValueError("PEACH 询问必须给出濒死者座位")
            return PeachQuery(
                seq=seq,
                actor=actor,
                timing=timing,
                prompt=f"座位 {dying} 处于濒死状态：是否对其使用【桃】？",
                legal_actions=actions,
                view=view,
                dying=dying,
                revealed=revealed,
                transform_preactivations=transform_preactivations,
                transform_actions=internal_transform_actions,
            )
        if kind is QueryKind.RESPOND:
            if not isinstance(payload, RespondContext):
                raise ValueError("RESPOND 询问必须给出 RespondContext")
            if payload.mode is RespondMode.USE:
                prompt = "响应窗口：请使用一张牌，或放弃。"
            elif payload.mode is RespondMode.REJUDGE:
                # 改判**不是打出**（feng-zhangjiao 票 02）：窗口文案按"用一张牌代替 / 替换"
                prompt = "改判窗口：用一张牌代替此判定牌，或放弃。"
            else:
                prompt = "响应窗口：请打出一张牌，或放弃。"
            return RespondQuery(
                seq=seq,
                actor=actor,
                timing=timing,
                prompt=prompt,
                legal_actions=actions,
                view=view,
                cause=payload.cause,
                required=payload.required,
                target=payload.target,
                window_frame=payload.window_frame,
                revealed=revealed,
                transform_preactivations=transform_preactivations,
                transform_actions=internal_transform_actions,
            )
        if kind is QueryKind.SELECT_CARDS:
            if not isinstance(payload, SelectContext):
                raise ValueError("SELECT_CARDS 询问必须给出 SelectContext")
            return SelectCardsQuery(
                seq=seq,
                actor=actor,
                timing=timing,
                prompt="请从选择面里选择一张牌。",
                legal_actions=actions,
                view=view,
                spec=payload.spec,
                slots=payload.slots,
                skill_id=payload.skill_id,
                provide_type=payload.provide_type,
                revealed=revealed,
            )
        if kind is QueryKind.SKILL_ACTIVATION:
            if not isinstance(payload, SkillActivationContext):
                raise ValueError("SKILL_ACTIVATION 询问必须给出 SkillActivationContext")
            return SkillActivationQuery(
                seq=seq,
                actor=actor,
                timing=timing,
                prompt="是否发动该技能？",
                legal_actions=actions,
                view=view,
                skill_id=payload.skill_id,
                optional=payload.optional,
                min_picks=payload.min_picks,
                max_picks=payload.max_picks,
                slots=payload.slots,
                preactivation=payload.preactivation,
                # 票 01 的两个本地面（``exclude=True``）：候选集合仍由 ``legal_actions``
                # 承载，故不进记录流；接入层 / 本地消费者按它们读"这一轮有哪些候选"与
                # "每条候选各自的预发动清单"。
                skill_ids=tuple(skill_id for skill_id, _tier in payload.candidates),
                activation_preactivations=dict(payload.preactivations),
                revealed=revealed,
            )
        if kind is QueryKind.SELECT_OPTION:
            if not isinstance(payload, SelectOptionContext):
                raise ValueError("SELECT_OPTION 询问必须给出 SelectOptionContext")
            return SelectOptionQuery(
                seq=seq,
                actor=actor,
                timing=timing,
                prompt="请选择一项。",
                legal_actions=actions,
                view=view,
                skill_id=payload.skill_id,
                options=payload.options,
                # 票 07：展示载荷——缺省（空 / None）不落盘，既有询问记录逐字节不变。
                disabled=payload.disabled,
                option_texts=dict(payload.option_texts),
                option_cards=dict(payload.option_cards),
                hero_card=payload.hero_card,
                prior=dict(payload.prior),
                revealed=revealed,
            )
        if kind is QueryKind.SELECT_OPTIONS:
            if not isinstance(payload, SelectOptionsContext):
                raise ValueError("SELECT_OPTIONS 询问必须给出 SelectOptionsContext")
            return SelectOptionsQuery(
                seq=seq,
                actor=actor,
                timing=timing,
                prompt="请选择若干项（可多选）。",
                legal_actions=actions,
                view=view,
                skill_id=payload.skill_id,
                options=payload.options,
                disabled=payload.disabled,
                min_selected=payload.min_selected,
                max_selected=payload.max_selected,
                option_texts=dict(payload.option_texts),
                revealed=revealed,
                # 不枚举档（yijiang-2014-round2 票 21）：与 ARRANGE 同一处映射——
                # `enumerate_candidates=False` ⇒ 询问上落 `structural=True`（`exclude`，
                # 不进记录流），`submit` 据此开"客户端自行组装、引擎校验形状"那道闸。
                structural=not payload.enumerate_candidates,
                # 次序即语义（票 13）：同一档 `exclude`——投影下发、界面按点击序提交。
                ordered=payload.ordered,
            )
        if kind is QueryKind.DISTRIBUTE:
            if not isinstance(payload, DistributeContext):
                raise ValueError("DISTRIBUTE 询问必须给出 DistributeContext")
            return DistributeQuery(
                seq=seq,
                actor=actor,
                timing=timing,
                prompt="请为角色分配点数。",
                legal_actions=actions,
                view=view,
                skill_id=payload.skill_id,
                seats=payload.seats,
                max_total=payload.max_total,
                per_seat_max=payload.per_seat_max,
                revealed=revealed,
            )
        if kind is QueryKind.ARRANGE:
            if not isinstance(payload, ArrangeContext):
                raise ValueError("ARRANGE 询问必须给出 ArrangeContext")
            return ArrangeQuery(
                seq=seq,
                actor=actor,
                timing=timing,
                prompt=(
                    "请排列这些牌：给出顺序与前几张置于牌堆顶。"
                    if payload.enumerate_candidates
                    else "请交换两行之间的牌（行内顺序不变）。"
                ),
                legal_actions=actions,
                view=view,
                revealed=revealed,
                structural=not payload.enumerate_candidates,
            )
        raise ValueError(f"还没有 {kind.value} 询问的构造器")

    # -- 终局 ---------------------------------------------------------------

    def check_game_end(self, *, draw_reason: str | None = None) -> Outcome | None:
        """唯一终局入口：死亡锚点与牌堆耗尽平局共用（票 13 §3 / 票 08 §6）。

        按 :attr:`RuleConfig.mode` 分支（票 25 / 决策回票 14 §1 / M7 票 08）：无身份局保持
        M1 的"存活数 ≤ 1"；身份局按**本批死亡事实**求解（检测点只置**暂定**结果）；PvE 按
        「配置 + 存活集合 + 当前轮次」求逐场胜负（:func:`solve_pve_outcome`，票 01 §4）。
        短摸平局覆盖任何已定胜负（票 14 §3）。

        PvE 的**逐场胜负**有两个调用点（票 01 §4）：**死亡检测点**（与无身份局复用
        ``death_reveal_identity_after``：主角 / 受保护队友 / Boss 阵亡在这里判）与
        **轮次 +1 之后**（:meth:`_finish_round_and_advance`；两类轮次条件在这里判）。
        另外，牌堆耗尽 / 轮次上限这两条**平局**入口对 PvE 同样生效（``draw_reason`` 优先于
        任何模式分支）——PvE 不另造平局，也不改写那两条既有理由。
        """
        if draw_reason is not None:
            outcome = Outcome(result="draw", winner=None, reason=draw_reason)
        elif self.state.rule_config.mode is Mode.IDENTITY:
            outcome = self._solve_identity()
            if outcome is None:
                return None
        elif self.state.rule_config.mode is Mode.PVE:
            outcome = self._solve_pve()
            if outcome is None:
                return None
        else:
            alive = [player.seat for player in self.state.players if player.alive]
            if len(alive) > 1:
                return None
            if len(alive) == 1:
                outcome = Outcome(
                    result="winner",
                    winner=alive[0],
                    winners=(alive[0],),
                    reason="last_surviving",
                )
            else:
                outcome = Outcome(result="draw", winner=None, reason="no_survivor")
        self.pending_outcome = outcome
        # check_seq = **本局第一次成功检测**那条记录的序号（票 08 §6 / 票 14 §3）：
        # 同批的后续死亡检测不再改写它。死亡路径上检测点与终止点之间还会 emit
        # 死亡结算的记录，所以必须在此刻定格，不能在 finish() 时再取。
        if self._check_seq is None:
            self._check_seq = self._last_seq
        return outcome

    def record_death_fact(self, frame: Frame) -> None:
        """检测点：把一个 DEATH 帧的死亡事实追加进本批（票 14 §3）。

        由 `DEATH_REVEAL_IDENTITY_AFTER` 的步骤在 :meth:`check_game_end` **之前**显式调用，
        故"记事实"与"求解"不会被栈顶形状悄悄分开。``snapshot`` = 该死亡瞬间**除死者外**
        的存活座位集合（死者的 ``alive`` 已在 :meth:`enter_death` 置假）。
        """
        if self.state.rule_config.mode is not Mode.IDENTITY:
            return
        seat = frame.data["target"]
        self._batch_facts.append(
            DeathFact(
                identity=self.state.player(seat).identity,
                snapshot=tuple(player.seat for player in self.state.players if player.alive),
            )
        )

    def _outcome_from_victory(self, victory: Victory) -> Outcome:
        """纯求解器的 :class:`Victory` → 终局记录用的 :class:`Outcome`（身份局 / PvE 同形）。

        ``winner=None`` + ``side`` / ``winners`` 是这两个模式共用的形状（票 25 / 票 01 §4）：
        胜负按**阵营**宣布，不指定单个座位。
        """
        return Outcome(
            result="winner",
            winner=None,
            side=victory.side,
            winners=victory.winners,
            reason=victory.reason,
        )

    def _solve_identity(self) -> Outcome | None:
        """按当前批次事实 + 当前存活集合求一次身份局胜负。"""
        victory = solve_identity_outcome(
            identities=[player.identity for player in self.state.players],
            facts=self._batch_facts,
            alive=[player.seat for player in self.state.players if player.alive],
        )
        if victory is None:
            return None
        return self._outcome_from_victory(victory)

    def _solve_pve(self) -> Outcome | None:
        """按当前存活集合 + 当前轮次求一次 PvE 逐场胜负（票 01 §4 / M7 票 08）。

        与 :meth:`_solve_identity` 的差别是**没有批次事实**：PvE 的胜负只读配置、存活集合
        与 ``GameState.round``（唯一计数源），故检测点求出的就是宣布的结果——不需要在批次
        关闭点重解（那一层归身份局，PvE 不进 ``_close_death_batch`` 的重解分支）。
        """
        victory = solve_pve_outcome(
            config=_pve_config(self.state.rule_config),
            alive=frozenset(player.seat for player in self.state.players if player.alive),
            round_no=self.state.round,
        )
        if victory is None:
            return None
        return self._outcome_from_victory(victory)

    def _finish_if_decided(self, *, draw_reason: str | None = None) -> bool:
        """判一次终局，判出结果就立刻收兵；返回是否收兵（轮次推进途中两条收兵路径共用）。

        调用点都是"轮次刚刚推进"的地方：``ROUND_LIMIT`` 的平局与 PvE 的轮次判定
        （票 01 §4 / M7 票 08）。返回值让调用方**停止**这一圈的收尾动作（额外回合、
        ``turn_change``），终局记录因此永远是流里最后一条。
        """
        if self.check_game_end(draw_reason=draw_reason) is None:
            return False
        self.finish()
        return True

    def _close_death_batch(self) -> None:
        """终止点：同批最后一次 ``DEATH_AFTER`` 之后宣布胜负（票 14 §3）。

        身份局在这里用**批次末存活集合**重解一次（检测点那次只是暂定）；已置的
        **平局**不被重解覆盖（短摸平局覆盖已定胜负，票 14 §3）。未达终局则清空本批事实、
        继续对局。
        """
        if self.state.rule_config.mode is Mode.IDENTITY and (
            self.pending_outcome is None or self.pending_outcome.result == "winner"
        ):
            outcome = self._solve_identity()
            if outcome is not None:
                self.pending_outcome = outcome
        if self.pending_outcome is not None:
            self.finish()
        self._batch_facts.clear()

    def finish(self) -> None:
        """终止点：清栈（逐帧记被丢弃的帧）→ 终局收尾 → 终局记录（流里最后一条）。

        清栈顺序 = **内层在前**（票 04 §5 的 `DISCARD_FRAME` 顺序可在记录流里断言）：
        死亡路径实测丢弃 `NEAR_DEATH / LIFE_DECREASE / DAMAGE / RESOLVE / USE` 五帧。
        收尾 = 补做"使用结算结束时"，把处理区遗留的实体牌一次性置入弃牌堆
        （`reason = USE`，票 07 §6 的终局收尾；它是一次原语调用，不受压栈守卫约束），
        使**牌守恒含终局**无条件成立。终局记录携带检测点那条记录的 ``seq``。
        """
        if self.finished:
            return
        while self.stack:
            # 帧与它的**起因层**一起丢弃（ai-view 票 04）：终局清栈不走 `_after_pop`，
            # 故这里补一手——否则 `_frame_causes` 会留下一个与空栈不齐的尾巴，而随后的
            # `_teardown_processing` 会把终局收尾的搬牌错记成最后一个标签技能的效果。
            self.leave_frame_cause()
            self._emit_frame("discard", self.stack.pop())
        outcome = self.pending_outcome
        if outcome is None or self._check_seq is None:
            raise RuntimeError("没有终局判定就清栈")
        # 收尾的搬牌**不属于任何技能**（结算已经结束）：静音可能还开着的那层钩子起因。
        self._cause_mute += 1
        try:
            self._teardown_processing()
        finally:
            self._cause_mute -= 1
        self._emit(
            GameEndRecord(
                seq=self._next_seq(),
                result=outcome.result,
                winner=outcome.winner,
                side=outcome.side,
                winners=outcome.winners,
                reason=outcome.reason,
                check_seq=self._check_seq,
            )
        )
        self.finished = True

    def _teardown_processing(self) -> None:
        """终局收尾：处理区实体牌一次性置入弃牌堆（补做 L5.6，票 07 §6）。

        这是"无角色主体"的收尾移动（处理区是共享区、结算已经结束），故归属为 ``None``。
        """
        if not self.state.processing:
            return
        delta = move_card(
            self.state,
            EffectContext(actor=self.state.rule_config.first_seat),
            self.state.refs(tuple(self.state.processing)),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.USE,
            owner=None,
        )
        self.emit_delta(delta)
        # 票 12：这条收尾**不是** `move_in_frame`（直调 `move_card`，见上一条注释），
        # 处理区已空 ⇒ 扣置集合同步清空（否则会留下"处理区里不存在的牌 id"）。
        self._processing_concealed.clear()

    # -- 驱动 ---------------------------------------------------------------

    def run(
        self,
        participants: Sequence[Participant],
        *,
        stop_after_game_start: bool = False,
        stop_when: Callable[[], bool] | None = None,
    ) -> tuple[JournalRecord, ...]:
        """推进到终局；每次询问交给 ``participants[actor]`` 应答。

        ``stop_after_game_start=True`` = **L0 边界让出**（table-ux-overhaul 票 14）：
        ``GAME_START`` 派发一完成就返回，第一回合环一条都不跑。边界住在循环内部——
        :meth:`_step` 里 :meth:`_start` 跑完就 ``return``（``_started`` 由假翻真），外面
        看不见那一刻 ⇒ 不带这个开关的驱动只能一路跑到下一个询问 / 终局。接入层
        （``sgs_web.session.Session.drive``）用它把**建局响应**截在"游戏开始时"。

        ``stop_when`` = **逐步骤的让出判据**（table-ux-overhaul 票 19）：每个 :meth:`_step`
        之后问一次"要不要让出"，为真就返回（询问 / 终局两种返回不变）。**判据不得改引擎
        状态**（它只该读；自己那边的驱动进度由调用方记）——这个开关只改"这一次驱动停在哪"，
        不改记录流、随机数或询问条数。接入层用它把五谷的逐目标取牌一段一段交给浏览器
        （每一段一份中间视图）。

        两个开关缺省都关 ⇒ 旧行为逐字节不变：金录像 / ``batch_games`` / ``ai_eval`` /
        录像回放都不传它们，``_started`` 的翻转与 ``stop_when`` 的询问对它们没有任何可见效果。
        """
        while not self.finished:
            if self.pending is None:
                started = self._started
                self._step()
                if stop_after_game_start and self._started and not started:
                    break
                if stop_when is not None and stop_when():
                    break
                continue
            query = self.pending
            self.submit(participants[query.actor].respond(query))
        return self.records

    def _flush_pending_move(self) -> None:
        """把被钩子挂起的 ``MOVE_AFTER`` 派发完（票 07；M6 票 08 补"帧私有续跑"）。

        询问刚被应答、下一帧还没跑时调用：此时钩子重入需要的那条应答已经记在**它那一问**
        名下（票 02 的应答归属；续跑帧与承载帧是同一问，见 :func:`_ask_origin`），故续跑会
        把它取走。没有挂起的移动时是**零动作**。

        **续跑帧** = 挂起时记下的那条临时帧（:meth:`_resume_frame`）：询问缓存与效果游标
        都在它上面，多步流水线（【清俭】）因此不会从头重问、也不会把下一条应答错配给
        上一个询问。**时机记录去重**按旧语义复刻：承载帧的 ``_pending_move_timing`` 若在
        挂起期间被同帧后续移动覆盖，这里要补记一条 ``MOVE_AFTER``（38 号冻结基准录了它）；
        帧外移动（无承载帧）走 ``_move_recorded`` 同一条判据。

        **按栈顶逐层续跑**（票 25）：栈里更深的一层先答完，外层才接着跑；续跑期间新产生的
        挂起项落在当前项之上。正常情况下 ``"stay"`` 会一路传上来，**当前项仍在栈顶**，这一轮
        就直接返回；若某个调用方吞掉了 ``"stay"``（契约上不许，但既有代码里真出现过），栈顶
        会变成新挂起的那一项——此时也返回，让更深的一层先跑，当前项留在原位等下一轮。
        两种情形都不会出栈错项。旧实现的单槽会在这一步**丢掉外层**（【连营】的第二座永远
        不摸）。

        **依赖门控**（评审稿 §3；窄版先只认判定，2026-12-12 放开到任何子帧）：续跑帧不在
        结算栈上，"先把这一帧跑完"那条契约对它不成立——``_step`` 里本方法排在 ``stack.step``
        **之前**，子帧还没出栈时续跑，外层就能读到结果并提前动作（【屯田】会把判定牌置成
        「田」；【白银狮子】的回复还没落地，兄弟钩子【清俭】就已经被问，
        `CODING_STANDARDS.md` §3.1）。故这项在派发里压出的子帧（``awaiting``）还在栈上时
        **只做让位**：本方法返回，``_step`` 继续推进栈顶；帧出栈并收尾后下一轮再续跑。
        """
        while self._move_pending:
            entry = self._move_pending[-1]
            if any(
                frame is candidate
                for frame in entry.awaiting
                for candidate in self.stack.frames
            ):
                # 派发压出的子帧还在栈上：让位，等它出栈（见上文「依赖门控」）。
                return
            event = entry.event
            key = entry.key
            resume_frame = entry.resume_frame
            carrying = entry.carrying
            stack_before = len(self.stack)
            if carrying is not None:
                if carrying.data.get("_pending_move_timing") != key:
                    self.emit_timing(
                        Timing.MOVE_AFTER,
                        frame_id=0,
                        depth=self.stack.depth,
                        actor=event.actor,
                        source=carrying.data.get("source"),
                        targets=(),
                        cards=event.cards,
                    )
            elif self._move_recorded != key:
                self.emit_timing(
                    Timing.MOVE_AFTER,
                    frame_id=0,
                    depth=self.stack.depth,
                    actor=event.actor,
                    source=event.actor,
                    targets=(),
                    cards=event.cards,
                )
                self._move_recorded = key
            control = dispatch_move_after(self, resume_frame)
            if control == "stay":
                self._note_awaiting(entry, stack_before=stack_before)
                return
            if self._move_pending[-1] is not entry:
                return
            if carrying is not None:
                carrying.data.pop("_pending_move_timing", None)
            self._move_pending.pop()
            for step in operation_steps(event):
                if step.to_zone.zone is Zone.DISCARD:
                    # 挂起那一趟的"进入弃牌堆即止"（feng-yujin 票 03）：派发跑完才清。
                    # 一条操作的全部步骤都要清（票 03：多步操作挂起时只清首条会漏标签）。
                    self._clear_enter_discard_tags(step.cards)

    def _note_awaiting(self, entry: _PendingMove, *, stack_before: int) -> None:
        """把这次续跑**压出的子帧**记到挂起项上（依赖门控的另一半，见上文）。

        子帧不一定在首次派发里压：【屯田】的「是否发动」在首次派发里问，``JUDGE`` 帧
        却要等应答到达、本方法重入 ``_tuntian_effect`` 时才压——只在建项时记一次会漏掉
        它，门控就永远不触发（实测：漏记时搬田仍发生在 ``JUDGE`` 出栈之前）。

        按**对象身份**找项（``_PendingMove`` 的字段里有 ``Frame``，相等可能撞另一项；
        帧本身也可能共用 ``frame_id = 0``），找到就整项替换成带 ``awaiting`` 的新元组。
        """
        pushed = _pushed_frames(self.stack.frames[stack_before:])
        if not pushed:
            return
        for index, candidate in enumerate(self._move_pending):
            if candidate is entry:
                self._move_pending[index] = entry._replace(awaiting=pushed)
                return

    def _step(self) -> None:
        if self.finished:
            return
        # feng-guanyu 票 05：黑牌进弃牌堆的**提前**到期在这里收口（上一步的搬牌已置标记）。
        # 排在所有派发之前 ⇒ 之后新产生的解析立刻看不到那些失效实例；不提问、不压帧。
        self._flush_expired_suppressions()
        self._flush_pending_move()
        if self.pending is not None:
            # 续跑的 ``MOVE_AFTER`` 派发自己又发问了（M6 票 08【清俭】/ 票 10【连营】
            # 这类会问目标的失去牌后技能）：这一问就是本次 ``_step`` 的产物，必须停在这里。
            # 否则结算栈会继续走、再发一条无关询问把它覆盖，那条应答随后被前一个问句
            # 错配（M6 票 12 的混合局暴露；回归 = test_hero_card_zone 的同名用例）。
            return
        self._flush_pending_state()
        if self.pending is not None:
            # 状态位事件的钩子发问了（chenqun-guyong 票 03）：同上，停在询问上。
            return
        if self.stack and (self._started or self._l0_in_progress):
            # **结算栈优先于 L0 派发的重入**（wuming 票 01）：L0 的钩子（【天成】）也会压子帧
            # （``MAXLIFE`` / ``RECOVER``），而"钩子 ``"stay"`` = 让引擎先把这一帧跑完"
            # 这条契约要求**帧先出栈、派发再重入**。``_start`` 在前会让子帧还挂在栈上时就把
            # L0 派发从头重入一遍：钩子看不到帧已经跑完，要么重做、要么死循环
            # （``"stay"`` 一路传上去，栈永远轮不到）。
            #
            # "``_started`` 假 ∧ 栈非空"有两种来源，次序必须分开：
            #   ① L0 派发**已开始**（``_l0_in_progress``：钩子压了子帧，或挂起在询问上）⇒
            #      就是上面那条契约：先让栈出空，下一次 ``_step`` 才重入 ``_start``；
            #   ② **构造局面**（``Engine.from_state(...)`` 之后、第一次 ``_step`` 之前就
            #      ``push_frame(...)``，见 ``tests/test_hero_damage_after.py`` 这类时点单测）：
            #      L0 一次都没派发过 ⇒ 仍按原次序先 ``_start``（预压帧留到下一次 ``_step``），
            #      否则 ``GAME_START`` 被推迟到预压帧清空之后、甚至永不发出。
            popped = self.stack.step(self.steps, self)
            if popped is not None:
                self._after_pop(popped)
            if popped is not None and popped.kind is FrameKind.DEATH:
                # DEATH 帧出栈：同批计数 -1；归零即**批次关闭**，此刻才宣布胜负
                # （票 14 §3）。检测点只置了暂定结果，死亡单元永远原子跑完。
                self._deaths_pending -= 1
                if self._deaths_pending == 0:
                    self._close_death_batch()
            return
        if not self._started:
            # 开局派发（L0 的 ``GAME_START``）能提问：``"stay"`` ⇒ ``_started`` 仍为假、
            # 帧与应答缓存都留着，下一次 ``_step`` 从 :meth:`_start` 原地续跑（压出的子帧
            # 由上面那一支先跑完，见那里的注释）。
            if self._start() == "stay":
                return
            # 派发完成也收在这里：回合环从下一次 ``_step`` 起跑（与旧实现同一粒度；
            # 钩子也可能已经判定了终局，故不能顺手往下走）。
            return
        self._step_turn()

    def _start(self) -> Control:
        """开局（L0）：先定先手与轮次，再走 **``GAME_START`` 派发点**（票 03）。

        ``GAME_START`` 是**帧外时机**（L0.3 = 起始手牌发完之后、第一个回合之前，规则
        §3.9 L229–L233），与 ``TURN_START`` 同一条模板：无钩子时只落**一条与 M2 逐字节
        相同**的记录（``timing_hooks_present`` 为假 ⇒ 不建帧），有钩子时给它一条不压栈、
        可 ``"stay"`` 的持久帧（派发路径见 :meth:`_dispatch_phase_body`）。

        **``_started`` 派发完才置真**：钩子提问会挂起，此时 ``_started`` 留假，下一次
        :meth:`_step` 从 ``_start`` 原地重入，接上同一帧与同一份应答缓存。置真会让复入
        直接进回合环、把钩子的效果截断。

        钩子也可以**压子帧**（wuming 票 01 的【天成】：``MAXLIFE`` + ``RECOVER``）：
        ``return "stay"`` 的语义与回合环步骤**完全一致**——:meth:`_step` 先让结算栈出空，
        栈空了才重入本方法，故"帧真正跑完"总是早于效果的下一段（否则钩子看到的是"帧还没
        跑"的世界，续跑游标无从判断）。

        L0 没有当前回合角色 ⇒ 记录 ``actor`` 与帧 ``source`` 都是 ``None``（显式传
        ``actor=None``），不把"游戏开始时"伪装成第一个座位的回合事件；钩子的"关于我"
        自校因此读 ``MATCH_OWNER_KEY``（``hook_owner``）而不是帧的 ``source``。

        开头那四项回合状态都**由局面 / 配置派生**（``_first_seat`` 读主公座位或
        ``rule_config.first_seat``），挂起后重入写回的都是同一个值，故续跑不会漂移
        （`CODING_STANDARDS.md` §3 的幂等：重复执行 = 同一个事实）。
        """
        self._seed_charge_pools()
        # 【愁醴】的四张实体牌（mo-caozhi 票 01 / FW03）：L0.3 的前半段——初始手牌已经
        # 发完（``build_initial``），故此刻洗入的牌不可能被当发起手牌发出去。幂等：
        # 整局只加一组，阵亡不撤牌、读档不再加（``GameState.chouli_injected``）。
        self.inject_chouli()
        self._l0_in_progress = True
        self.state.turn_seat = self._first_seat()
        # 轮次从 1 起、本轮起点 = 先手座位（M6 票 11）：自然指针再次轮到它时轮次 +1。
        self.state.round = 1
        self.state.round_start_seat = self.state.turn_seat
        self.state.turn_extra = False
        control = self._dispatch_phase_body(Timing.GAME_START, "game_start", actor=None)
        if control == "stay":
            return "stay"
        self._started = True
        return None

    def _seed_charge_pools(self) -> None:
        """开局按 ``sum(x)`` 给每个座位播种蓄力点（zhugejin-sp-mou 票 00；只做一次）。

        与 ``hp_max`` / ``armor`` 的初始化同姿态：**不压帧、不发 delta** ⇒ 没有蓄力技的
        对局（含 47 条金录像）逐字节不变。播种完成后``_charge_pools_seeded`` 置真：``_start``
        会因 L0 钩子提问而重入，重播种会把 GAME_START 里刚拿到的点数抹掉。
        """
        if self._charge_pools_seeded:
            return
        self._charge_pools_seeded = True
        from sgs.skills import charge_capability, charge_initial

        for player in self.state.players:
            pool = charge_capability(self.state, player.seat)
            if pool is None:
                continue
            # 初值也算"不超过上限"：x 之和理论上 ≤ y 之和，仍按同一口径夹一次。
            player.charge_points = min(
                charge_initial(self.state, player.seat), int(pool.cap)
            )

    def _first_seat(self) -> int:
        """先手座位：身份局扫主公座位（从 state 派生）、无身份局与 PvE 读配置。

        身份局里 ``rule_config.first_seat`` 不被信任（构造期已被钉为默认 0），
        唯一真源是"谁是主公"这一状态事实。PvE 没有主公可扫（票 01 §3）⇒ 与无身份局
        同一个读法：``rule_config.first_seat``（票 13 §4 / M7 票 08）。
        """
        mode = self.state.rule_config.mode
        if mode is Mode.NO_IDENTITY or mode is Mode.PVE:
            return self.state.rule_config.first_seat
        for player in self.state.players:
            if player.identity is Identity.LORD:
                return player.seat
        raise RuntimeError("身份局必须先发出一个主公座位（票 13 §4）")

    def _step_turn(self) -> None:
        if self._round_end_pending is not None:
            # 「每轮结束时」（feng-simayi 票 03）：本轮最后一个自然回合之后、**轮次 +1 之前**。
            # 派发可能提问（"是否回复 / 是否降级"）⇒ 必须能 ``"stay"`` 原地重入：帧与应答
            # 缓存住在 ``_turn_data["round_end"]``（与 ``_dispatch_round_start`` 同一条形状）。
            # 派发完才兑现轮次推进——下一步的 ``_round_start_pending`` 再派发「每轮开始时」。
            if self._dispatch_round_end() == "stay":
                return
            owed = self._round_end_pending
            self._round_end_pending = None
            self._finish_round_and_advance(*owed)
            return
        if self._round_start_pending:
            # 「每轮开始时」（feng-yujin 票 02）：落在**本轮第一个自然回合的回合开始前**
            # 之前。派发完也收在这里（与 ``_start`` 同姿态）：下一次 ``_step`` 才起跑本回合。
            if self._dispatch_round_start() == "stay":
                return
            self._round_start_pending = False
            return
        if self._turn_is_over():
            # 非主公在**自己的回合**内阵亡 ⇒ 剩余阶段整体跳过（票 14 §4 / `flow_death`
            # "死亡结算开始前：若不是主公，则结束其回合"）。死亡段已在 ``DEATH_BEFORE_START``
            # 发过 ``TURN_END``；这里把 pc 直接拨到 ``_turn_after_end``（本步就执行它），
            # 只补 ``TURN_AFTER_END`` 并轮转到下一个存活座位，不再发第二条 ``TURN_END``、
            # 也不让阵亡者摸牌 / 出牌。
            #
            # 跳过阶段 = **放弃正在进行的那一段**，故它的收尾要在这里补做：被跳过的那段可能
            # 正是判定阶段，而延时锦囊的 L5.6 收尾归那一段的循环（见 :meth:`_phase_judge`），
            # 循环再也不会续跑（W4-fix-4）。
            self._settle_abandoned_judgment()
            self._turn_pc = self._turn_steps.index(self._turn_after_end)
        step = self._turn_steps[self._turn_pc]
        # **新步进入**才可能是"阶段开始"：挂起续跑（``step`` 返回 ``"stay"``）与判定阶段
        # 自循环都停在同一游标上，故判据只有"游标变了"这一条。额外的出牌阶段会把游标拨回
        # ``_phase_play_start``（游标从"出牌阶段结束之后"变回它）⇒ 也算一次新阶段。
        if self._turn_data.get("_step_pc") != self._turn_pc:
            self._turn_data["_step_pc"] = self._turn_pc
            if step in self._phase_entry_steps:
                self.state.phase_seq += 1
        if step() == "stay":
            return
        self._turn_pc += 1
        if self._turn_pc >= len(self._turn_steps):
            self._turn_pc = 0
            self._turn_data.clear()
            self._advance_turn()

    def _advance_turn(self) -> None:
        """回合之间：先结算**自然指针**，再让**额外回合栈**插队接管（M6 票 11 / D13）。

        三件事的次序就是 spec 「回合与轮次」的三句话：

        1. **自然指针只在非额外回合结束时前进**：刚结束的是自然回合 ⇒ 指针走到下一个存活
           座位（``next_seat``）；刚结束的是**额外回合** ⇒ 指针一动不动，故额外回合不会触发
           "回到起始座位"，「每轮限 X 次」不会被刷新（票面核心反例）。
        2. **待执行栈非空 ⇒ 弹出并接管**（``turn_extra = True``）：额外回合因此**插在**
           自然下家之前，而不是把它挤掉；栈空时下一个回合就是指针指向的那个自然回合。
        3. **轮次的推进押到额外回合全部走完之后**（用户 2026-12-04）：额外回合仍属**当前
           轮**，故 ``round + 1`` / ``round_start_seat`` / 「每轮开始时」的欠账 / 每轮次数
           清空 / ``turn_change`` **一律不在自然回合结束时兑现**，只把"欠一次推进"记在
           :attr:`_round_advance_owed`，等栈空、真正要起跑那个自然回合时再补
           （:meth:`_finish_round_and_advance`）。否则 8 人局里座位 7 结束、座位 0 拿额外
           回合时，轮次会先 +1 ⇒ 额外回合的回合开始前派发 ``ROUND_START``（回天② 因此
           在自己的额外回合里就把自己判死）。

            **唯一的例外是平局收兵**：``ROUND_LIMIT`` 是终局条件，"终局记录必须是流里最后
           一条"这条不变量比"额外回合先结算"更硬 ⇒ 走完一圈且已到上限时**当场**收兵，
           待执行的额外回合作废（:meth:`_round_limit_reached`）。

        轮次 +1 落一条 ``turn_change``——**只在有「每轮限 X 次」载体的对局里**（见
        :class:`~sgs.state.TurnChangeDelta`；没有读者时不落记录，标准金录像逐字节不变）。
        额外回合开始也落一条（``extra=True``），使"同一个座位连着两个回合"在记录流里
        读得出是额外回合而不是新一轮；它带的是**当前**轮次（第 3 条），所以额外回合在
        记录流里永远读作"本轮还没走完"。
        """
        state = self.state
        finished = state.turn_seat
        if not state.turn_extra and finished is not None and state.players:
            # 回合只在**存活座位**之间轮转（票 15 §6）；座位环是唯一真源。
            # 存活 ≤ 1 时终局已抢先，故正常对局必然读到一个存活下家。
            nxt = next_alive_seat(state, finished)
            if nxt is not None:
                state.next_seat = nxt
                state.turn_seat = nxt
                if self._round_limit_reached(finished, nxt):
                    # 终局记录必须是流里最后一条 ⇒ 不再插额外回合、也不落 ``turn_change``
                    # （待执行的额外回合随终局作废；见 `test_round_limit.py`）。
                    self._finish_if_decided(draw_reason="round_limit")
                    return
                self._round_advance_owed = (finished, nxt)
        extra = self._pop_extra_turn()
        if extra is not None:
            state.turn_seat = extra
            state.turn_extra = True
            self.emit_delta(TurnChangeDelta(seat=extra, round=state.round, extra=True))
            return
        state.turn_extra = False
        if state.next_seat is not None:
            # 额外回合结束后回到"本来该轮到的那个自然回合"；自然回合结束时它刚被算出来，
            # 这一句因此是幂等的（同一个座位）。
            state.turn_seat = state.next_seat
        owed = self._round_advance_owed
        if owed is not None:
            # 额外回合栈已空：现在才真正进入下一个自然回合 —— 兑现欠下的轮次推进。
            self._round_advance_owed = None
            if self._round_end_dispatch_needed(owed):
                # 「每轮结束时」（feng-simayi 票 03）：轮次 +1 **之前**、且钩子可能提问 ——
                # 本方法不是可挂起的步骤，故把欠账押到下一次 ``_step_turn`` 的顶部派发。
                # 没有载体时这条分支不进（``ROUND_END`` 载体探测为假）⇒ 轮次推进逐字节不变。
                self._round_end_pending = owed
                return
            self._finish_round_and_advance(*owed)

    def _round_limit_reached(self, finished: int, nxt: int) -> bool:
        """这一次自然指针的推进会不会**撞上** ``ROUND_LIMIT``（平局收兵）。

        与 :meth:`_finish_round_and_advance` 用**同一条**环位置判据（这里只做"会不会走完
        一圈"的前置判断，真正的收兵仍在那个方法里）。``round_start_seat is None``（人为局面
        从轮中途起跑）不算走完一圈 —— 那一步只把起点补上，由被押后的调用去补。
        """
        state = self.state
        start = state.round_start_seat
        if start is None:
            return False
        size = len(state.players)
        if (nxt - start) % size > (finished - start) % size:
            return False
        return state.round >= ROUND_LIMIT

    def _finish_round_and_advance(self, finished: int, nxt: int) -> None:
        """自然指针从 ``finished`` 走到 ``nxt``：走完一圈 ⇒ 轮次 +1、本轮起点推进到 ``nxt``。

        自然回合只按座位升序环转，故"回到本轮起始座位"在座位环上等价于
        ``pos(nxt) <= pos(finished)``（``pos`` 相对本轮起始座位）。用**环位置**而不是
        "``nxt`` 就是起始座位"，是因为起始座位可能在本轮中途阵亡——那样"回到它"永远不会
        发生、轮次会卡死；越过它同样意味着这一圈走完了。

        ``round_start_seat is None``（人为局面直接从轮中途起跑）⇒ 把**当前回合**
        （``finished``）当作本轮起点，轮次不动；下一次回到它才 +1。
        """
        state = self.state
        start = state.round_start_seat
        if start is None:
            state.round_start_seat = finished
            return
        size = len(state.players)
        if (nxt - start) % size > (finished - start) % size:
            return
        if state.round >= ROUND_LIMIT:
            # 第 ROUND_LIMIT 回合**结束**（自然指针走完这一圈）⇒ 平局收兵（用户 2026-11-04）。
            # 待执行的额外回合随终局一并作废；已定的胜负（死亡路径）不被改写——那个分支
            # 早已 finish，走不到这里。
            self._finish_if_decided(draw_reason="round_limit")
            return
        state.round += 1
        state.round_start_seat = nxt
        if state.rule_config.mode is Mode.PVE:
            # **PvE 的轮次判定点 = 轮次 +1 之后**（票 01 §4）：`SURVIVE_ROUNDS(N)` 在这里
            # 进到 N+1 即胜、`ROUT_WITHIN_ROUNDS(N)` 在这里跨过 N 仍有敌人即败。先判轮次、
            # 后判全歼的那条硬边界在 `solve_pve_outcome` 里（同一票）；本处只负责**时机**：
            # 判出结果就收兵，后续那几步（每轮开始欠账 / 每轮次数清空 / turn_change）不再跑。
            if self._finish_if_decided():
                return
        # 「每轮开始时」欠一次派发（feng-yujin 票 02）：记在**轮次 +1 的那一刻**，由下一次
        # ``_step_turn`` 兑现（本轮第一回合的回合开始前之前）；额外回合不经过这里 ⇒ 不触发。
        self._round_start_pending = True
        # 每轮次数随轮次清空（M6 票 11）：清在**新轮开始之前**，故新一轮的第一次
        # 发动读到的就是 0；额外回合不经过这里，故它不会刷新它们。
        reset_round_skill_state(state)
        if round_limit_present(state):
            self.emit_delta(TurnChangeDelta(seat=nxt, round=state.round))

    def _pop_extra_turn(self) -> int | None:
        """弹出待执行的额外回合（**LIFO**；轮到已阵亡的座位时直接丢弃）。

        栈序 = "最后压入的那个紧接当前回合"（官方"插在当前回合结算完毕之后"的直读）。
        阵亡座位的额外回合不执行（没有它的回合），也不落 ``turn_change``——记录流只记
        **真的开始了**的回合。
        """
        while self.state.extra_turns:
            seat = self.state.extra_turns.pop()
            if self.state.player(seat).alive:
                return seat
        return None

    def _turn_is_over(self) -> bool:
        """当前回合角色已阵亡且终局未判 ⇒ 该回合立即结束（票 14 §4 的回合结束分支）。"""
        if self.finished:
            return False
        seat = self.state.turn_seat
        if seat is None:
            return False
        return not self.state.player(seat).alive

    # -- 回合环的每一步 -----------------------------------------------------

    def _turn_before_start(self) -> None:
        """回合开始前（L2.1）：先记时机，再看是不是**翻面跳过**。

        规则集 13.2 的固定流程：轮到该角色的"回合开始前" → **先翻面**（背面 → 正面）→
        **然后跳过整个回合**（准备 / 判定 / 摸牌 / 出牌 / 弃牌 / 结束六阶段全部不执行），
        直接进入下家的"回合开始前"。

        跳过 = **没有进入回合**，故：

        - ``TURN_START`` 不发 ⇒ 该座位的每回合清理（使用次数、【酒】/【裸衣】等加伤的清理点、
          "本回合置入弃牌堆"的花色）都不发生。这正是【界裸衣】"直到你的下个回合开始"在
          被跳过的回合里**不清理**的原因（`06`（§5「程序化约定与偏离一手」）登记了这条）；
        - 六个阶段的时机一个都不发 ⇒ 该角色的所有阶段体技能（准备 / 摸牌 / 出牌 / 弃牌 /
          结束）都不触发；
        - ``TURN_AFTER_END`` 也不发（`_turn_after_end` 读 :data:`SKIPPED_TURN_KEY` 跳过那条
          记录）；但**收尾清理照样跑**——那些作用域都属于上一个真实回合，跑一次是幂等的。
        """
        seat = self.state.turn_seat
        self.emit_timing(Timing.TURN_BEFORE_START, actor=seat)
        if seat is not None and self.state.player(seat).flipped:
            self.set_flipped(None, seat, False)
            self._turn_data[SKIPPED_TURN_KEY] = True
            # 本步返回后 ``_step_turn`` 会 ``_turn_pc += 1``，故拨到收尾步的前一格。
            self._skip_to(self._turn_after_end)

    def _turn_start(self) -> Control:
        """回合开始时（L1.2）：每回合清理 + **帧外钩子派发**（夏侯渊【神速】的首个载体）。

        「回合开始时」是与准备阶段 / 回合结束时同类的**帧外时机**：没有结算帧，钩子却
        必须能提问、能跨重入续跑。故它走与 :meth:`_dispatch_phase_body` 同一条路径
        （`TURN_END` 的【博图】是同一形态的先例）：无钩子时只照记一条 ``TURN_START``
        （记录流与 M2 逐字节相同），有钩子时给它一条不压栈、可 "stay" 的帧。

        **每回合清理只跑一次**（``turn_start_reset`` 闸）：钩子挂起后整个 ``_turn_start``
        会被重入，若不加闸，钩子效果里刚落下的回合级事实（本回合置入弃牌堆的花色等）
        会被第二次清理抹掉——【神速】恰好在回合开始时就会弃置装备牌。
        """
        seat = self.state.turn_seat
        if not self._turn_data.get("turn_start_reset"):
            # **回合序号**（bingshi-shi-lusu 票 01）：与每回合清理同一个闸 ⇒ 挂起续跑不会
            # 重复 +1；额外回合照常经过这里 ⇒ 也算一个回合；翻面跳过 / 被跳过的回合没有
            # ``TURN_START`` ⇒ 不算（"回合真正开始"）。
            self.state.turn_seq += 1
            # **结束阶段结束时的窗口位**（bug-batch-2026q6 票 12）：作用域 = 一个回合，
            # 每个真实回合（含额外回合）起点复位 ⇒ 新回合的弃置窗口重新在前方；翻面跳过 /
            # 被跳过的回合不经这里，上回合已置真的位保持真（那个回合本来就没有弃置窗口）。
            self.state.turn_finish_phase_end_passed = False
            # **附随技能的到期清扫**（同票）：排在 ``TURN_START`` 钩子派发**之前**（Q3），
            # 故「直到势鲁肃的下个回合开始」在那一刻的钩子里已经读不到 B；清扫不发 delta。
            self._sweep_attached_skills()
            # 该座位自己的 TURN_START 是使用次数计数器的重置点（票 07 §6）。
            # "本回合置入弃牌堆的牌"（M6 票 11 的【博图】判据）作用域 = **一个回合**：
            # 每个回合（含额外回合）起点清空，故额外回合各自重算、不继承上一个回合的花色。
            self.state.discard_suits_this_turn.clear()
            # 「本回合进入弃牌堆的牌各是什么原因」（mo-caozhi 票 01 / FW05）：与上一条同一个
            # 作用域（**一个回合**），故同一个复位点；额外回合也各有一份。
            self.state.turn_discard_log.clear()
            if seat is not None:
                self.state.player(seat).card_use_counts.clear()
                # 【酒】加伤只在本回合有效（M5-04）：回合收尾已清，这里再幂等兜一次——
                # 两处都走唯一写入口，故"清掉"与"从来没置过"的记录形态相同（无 delta）。
                self._clear_wine_active(seat)
                # 【裸衣】同口径（M6 票 01）：作用域 = 本回合结束，回合收尾已清，这里幂等兜底。
                self._clear_luoyi_active(seat)
                # 界【裸衣】的清理点**只在**这里（M6 票 14）：它的作用域是"直到**你的**下个回合
                # 开始"，故别人的回合末不清、只有该座位自己的回合起点清（上一句是标准版）。
                self._clear_luoyi_until_next_turn(seat)
                # 【咆哮】②的"下一次 +1"同口径（M6 票 05）。
                self._clear_paoxiao_bonus(seat)
            self._turn_data["turn_start_reset"] = True
        return self._dispatch_phase_body(Timing.TURN_START, "turn_start")

    def _phase_prepare(self) -> str | None:
        # 准备阶段体照记；有技能钩子（M3 的【观星】式）时惰性建帧派发（票 10 §③）。
        self.state.phase = Phase.PREPARE
        return self._dispatch_phase_body(Timing.PHASE_PREPARE, "phase_prepare")

    def _dispatch_round_start(self) -> Control:
        """「每轮开始时」的帧外派发（feng-yujin 票 02；首个载体 = 锋·于禁【定乱】）。

        与 :meth:`_dispatch_phase_body` 同一姿态（不压栈的持久帧、可提问、可 ``"stay"``
        原地重入），差别只有两处：

        - **惰性更硬**：没有 ``ROUND_START`` 载体时**连时机记录都不落**（阶段体那一套是
          "空实现照记"——但轮边界每局每轮都有，照记会改掉全部标准金录像）；有载体时落
          **一条** ``ROUND_START`` 记录（``actor=None``：轮边界不属于任何座位）；
        - **座位环从本轮起始座位起**（``round_start_seat``），不是当前回合角色——【定乱】
          这类**共享技**按座位序逐个问（``SkillDef.shared``），起点必须是"本轮谁先"。
        """
        from sgs.skills import dispatch_timing, timing_hooks_present

        if not timing_hooks_present(self.state, Timing.ROUND_START):
            self._turn_data.pop("round_start", None)
            return None
        store = self._turn_data
        if "round_start" not in store:
            self.emit_timing(Timing.ROUND_START, actor=None)
            store["round_start"] = Frame(
                kind=FrameKind.RESOLVE,
                data={"source": None, "targets": (), "card": None},
                frame_id=0,
            )
        frame = store["round_start"]
        start = self.state.round_start_seat
        ring = seats_from(self.state, start, len(self.state.players))
        control = dispatch_timing(self, frame, Timing.ROUND_START, ring=ring)
        if control == "stay":
            return "stay"
        return None

    def _round_end_dispatch_needed(self, owed: tuple[int, int]) -> bool:
        """此刻要不要为「每轮结束时」押一次派发（feng-simayi 票 03）。

        判据 = **有 ``ROUND_END`` 载体** ∧ **这一圈真的走完了**。

        第二条判据不能省（实机报障，2026-12-07）：``_round_advance_owed`` 在**每一个**自然
        回合结束时都会被记下（它表示"额外回合栈空后要兑现的轮次推进"，不是"这一圈结束"）——
        只看"有没有载体"会让「每轮结束时」在**每个回合**末尾都派发一次（4 人局一轮一次、
        8 人局一圈 8 次）。圈是否走完的判据与 :meth:`_finish_round_and_advance` **同一份**：
        ``round_start_seat`` 已定 ∧ 环位置越过本轮起点（``pos(nxt) <= pos(finished)``）。
        没有载体的对局**连一条记录都不落**、轮次推进也不改时序（与 ``ROUND_START`` 同一条
        惰性纪律）⇒ 47 条标准金录像逐字节不变。
        """
        from sgs.skills import timing_hooks_present

        if not timing_hooks_present(self.state, Timing.ROUND_END):
            return False
        return self._round_would_advance(owed)

    def _round_would_advance(self, owed: tuple[int, int]) -> bool:
        """``_finish_round_and_advance`` 会不会**真的推进轮次**（判据与它逐字同一份）。

        ``start is None``（人为局面从轮中途起跑）⇒ 那一步只补起点、不推进；环位置没越过
        起点 ⇒ 这一圈还没走完。
        """
        state = self.state
        start = state.round_start_seat
        if start is None:
            return False
        finished, nxt = owed
        size = len(state.players)
        return (nxt - start) % size <= (finished - start) % size

    def _dispatch_round_end(self) -> Control:
        """「每轮结束时」的帧外派发（feng-simayi 票 03；首个载体 = 锋·司马懿【锋藏】②）。

        与 :meth:`_dispatch_round_start` 同一个形状（不压栈的持久帧、可提问、可 ``"stay"``
        原地重入），差别只三处：

        - 派发点 = **本轮最后一个自然回合之后、轮次 +1 之前**（:meth:`_advance_turn` 把欠账
          押进 :attr:`_round_end_pending`，本方法在 :meth:`_step_turn` 顶部兑现）；
        - 座位环从**本轮起始座位**（``round_start_seat``）起，与 ``ROUND_START`` 同一条；
        - 它**先于** ``_finish_round_and_advance``（后者会置 ``_round_start_pending``，
          于是下一步派发「每轮开始时」）——两个轮级时点的先后由 ``_step_turn`` 的次序钉住。
        """
        from sgs.skills import dispatch_timing, timing_hooks_present

        if not timing_hooks_present(self.state, Timing.ROUND_END):
            self._turn_data.pop("round_end", None)
            return None
        store = self._turn_data
        if "round_end" not in store:
            self.emit_timing(Timing.ROUND_END, actor=None)
            store["round_end"] = Frame(
                kind=FrameKind.RESOLVE,
                data={"source": None, "targets": (), "card": None},
                frame_id=0,
            )
        frame = store["round_end"]
        start = self.state.round_start_seat
        ring = seats_from(self.state, start, len(self.state.players))
        control = dispatch_timing(self, frame, Timing.ROUND_END, ring=ring)
        if control == "stay":
            return "stay"
        return None

    def _dispatch_phase_body(
        self,
        timing: Timing,
        key: str,
        *,
        data: Mapping[str, Any] | None = None,
        actor: int | None | _TurnSeat = _TURN_SEAT,
        emit_record: bool = True,
    ) -> Control:
        """**帧外时机**的钩子派发（票 10）：空实现照记，有提供者才惰性建帧。

        ``data``（huo-shenzhouyu-mobile 票 03）：调用点交给钩子的**帧私有事实**
        （本票只有 ``PHASE_DISCARD_END`` 的"本阶段弃置的手牌数"）。它并进阶段体帧
        的 ``data``，从而能被钩子条件读到（``PhaseBodySkill.condition``）；缺省
        ``None`` ⇒ 既有调用点的建帧载荷逐字不变。

        ``actor``（票 03）：这次派发**挂在谁名下**——记录 ``actor`` 与帧 ``source`` 是
        同一个值。缺省 ``_TURN_SEAT`` 读**当前回合角色**（回合开始 / 准备 / 摸牌 / 弃牌 /
        结束 / 回合结束等既有调用点）；``None`` = **没有当前回合角色**的帧外时机，只有
        ``GAME_START`` 用（L0 在 :meth:`_start` 里派发：记录 ``actor`` / 帧 ``source``
        都保持 ``None``，不把"游戏开始时"伪装成第一个座位的回合事件）。这类钩子的
        "关于我"自校因此读 ``MATCH_OWNER_KEY``（``hook_owner``，条件求值期写），
        不读 ``source``。

        ``emit_record=False``（bug-batch-2026q6 票 13）：**只派发钩子、不落时机记录**。
        服务 ``TURN_AFTER_END``：被翻面跳过的回合按既有口径不发那条记录，但收尾清理照样
        跑，挂在这个时机上的簿记段（自书标记清扫）也不该被跳过。没有该时机的载体时仍然
        零动作（不建帧、不改记录流）。

        阶段体（准备 / 摸牌 / 结束）没有结算帧，而钩子必须能提问并跨重入续跑，故这里给
        它一个**不压栈**的持久帧（住 ``_turn_data``）：它不进记录流、不参与步骤表，
        只作钩子的上下文与帧内答案缓存（与 ``emit_timing`` 给 ``MOVE_AFTER`` 造的
        临时帧同形，区别只是要跨暂停存活）。没有注册在该时机上的实例时**一个帧都不建**，
        记录流与 M2 逐字节相同（票 10 的硬纪律：34 条基准一行不改）。

        同一机制也服务**回合结束时**（``TURN_END``，M6 票 11）与**游戏开始时**
        （``GAME_START``，票 03）：它们同样是帧外时机、同样要能提问，故不另造一套——
        区别只在调用点与 ``key``。

        时机记录只发一次（``_turn_data`` 的键作幂等闸）；派发返回 ``"stay"`` 时整个阶段体
        原地重入，重用同一个帧与同一份应答缓存。
        """
        store = self._turn_data
        if key not in store:
            seat = self.state.turn_seat if actor is _TURN_SEAT else actor
            if emit_record:
                self.emit_timing(timing, actor=seat)
            if not timing_hooks_present(self.state, timing):
                store[key] = None
                return None
            payload: dict[str, Any] = {
                "source": seat,
                "targets": (),
                "card": None,
            }
            if data:
                payload.update(data)
            store[key] = Frame(
                kind=FrameKind.RESOLVE,
                data=payload,
                frame_id=0,
            )
        frame = store[key]
        if frame is None:
            return None
        control = dispatch_timing(self, frame, timing)
        if control == "stay":
            return "stay"
        # 阶段体里若有亮牌（【裸衣】）给这条不压栈的帧开了记录身份，收尾时闭合
        # push/pop；没开过则零动作，旧记录流逐字节不变。
        self.close_phase_body_frame(frame)
        store[key] = None
        return None

    def phase_body_frame(self) -> Frame | None:
        """**阶段体 / 帧外时机**里那条不压栈的帧（没有则 ``None``）。

        ``_dispatch_phase_body`` 把帧存在 ``_turn_data`` 里（不进结算栈），故
        :meth:`phase_body_skill` 能回答"是哪条技能"、却没人回答"那条帧在哪"——而
        ``SkillDef.deck_arrange`` / 钩子条件的**声明回调**要读帧私有事实（谁在放牌、本阶段
        弃了哪些牌）。投影算排列规格时必须拿到它：huo-shenzhugeliang 票 02 的【七星】在
        ``GAME_START`` 上问两行交换，此时结算栈是空的 ⇒ 旧写法把 ``frame=None`` 传给
        声明回调、规格算不出来（HTTP 载荷里 ``arrange: null``，界面 fail-closed）。
        只读：不建帧、不改状态。
        """
        for value in self._turn_data.values():
            if isinstance(value, Frame):
                return value
        return None

    def phase_body_skill(self) -> str | None:
        """**阶段体**里正在跑的技能 id（不压栈的那条帧），没有则 ``None``。

        阶段体帧住 ``_turn_data``（见 :meth:`_dispatch_phase_body`），不在结算栈上，故
        接入层的询问上下文（"这是哪条技能在问"）读不到栈顶。这里把那条帧的
        :data:`~sgs.skills.catalog.RUNNING_SKILL_KEY` 读出来——只读、不改行为，服务的是
        【观星】这类阶段体技能的询问提示（item 4）。

        **结算栈非空 ⇒ 返回 ``None``**（bug-batch-2026q5 票 06 / 用户 R6）：阶段体帧只在
        "这一步就是阶段体本身在问"时代表当前询问。它挂起（``"stay"``）之后压出的子帧
        （寂灭压的伤害帧、由此插进来的濒死求桃窗）**不是**阶段体在问——``_turn_data`` 里
        那条帧与它的 ``running_skill`` 都还留着（`"stay"` 不还原），旧判据于是把濒死窗
        认成寂灭，投影给它套上了寂灭的说明文字。栈非空 = 当前询问属于栈上的帧，
        阶段体在等它 ⇒ 这里必须答 ``None``（栈空时才可能是阶段体自己在问）。
        """
        if self.stack.frames:
            return None
        for value in self._turn_data.values():
            if isinstance(value, Frame):
                skill_id = value.data.get(RUNNING_SKILL_KEY)
                if skill_id:
                    return str(skill_id)
        return None

    def pending_dispatch_skill(self) -> str | None:
        """**帧外派发**里正在跑的技能 id（挂起中的 `MOVE_AFTER` 临时帧），没有则 ``None``。

        与 :meth:`phase_body_skill` 同一姿态、服务同一个读口：弃牌阶段的弃置 / 摸牌阶段的
        摸牌这些**帧外移动**的承载帧不在结算栈上（:meth:`move_in_frame` 用一条不压栈的临时帧
        派发），钩子里的手写询问因此拿不到"这是哪条技能在问"——投影只能退到通用文案
        （【武翊】④ 的"将手牌数调整为4张"就退成了「从选择面里选择要交出的牌」，用户
        2026-11-18 实机报障）。挂起的临时帧留在 :attr:`_move_pending` 里，这里把它的
        ``running_skill`` 读出来。只读：不建帧、不改状态、不动游标。
        """
        for entry in reversed(self._move_pending):
            skill_id = entry.resume_frame.data.get(RUNNING_SKILL_KEY)
            if skill_id:
                return str(skill_id)
        return None

    def _phase_judge(self) -> str | None:
        """判定阶段：**自循环回合步骤**，逐张结算当前回合角色判定区里的延时锦囊（票 10 §3）。

        每轮**重新读** ``reversed(判定区)``（"最后置入"者优先、不预先快照），跳过本阶段
        已结算的牌实例（``judged`` 守卫——官方"然后重复此流程"没写刚判完又放回的牌是否
        重判，本实现取**不重判**以终止循环，程序化约定 U-10-1）。

        结算一张的形态：该牌 ``JUDGE→PROCESSING``（``reason=LOSE``、无归属）→ 压 **RESOLVE**
        帧只跑 L5（``source=None``、``use_timing=PHASE_JUDGE``，**不重发** L4 的六个时机）→
        帧出栈后本循环做 L5.6：dispatch ``RESOLVE_AFTER_END``，再把仍在处理区的牌统一收尾
        （【闪电】顺延到下一个合法目标的判定区，其余弃牌堆，票 11 §4）。
        """
        seat = self._turn_seat()
        if self._turn_data.pop("skip_judge", False):
            # 【神速】①（风包夏侯渊）：**跳过判定阶段**——判定区里的牌保留、一张都不判
            # （§11.5 L1280），阶段体与边界一并越过；返回 None 后回合环的 pc 自然落到
            # ``_phase_draw_start``（与跳过摸牌 / 出牌同形）。**被跳过的阶段没有"开始"**，
            # 故 ``PHASE_JUDGE`` 的钩子派发整段不发生（与 ``PHASE_DRAW_END`` 同一条口径）。
            self.state.phase = Phase.JUDGE
            return None
        if not self._turn_data.get("judge_entered"):
            self.state.phase = Phase.JUDGE
            # 判定阶段开始时走**帧外派发**（doudizhu 票 07；首个载体 = 地主【飞扬】）：
            # 惰性帧——没有注册在该时机上的实例时只落原来那条时机记录（记录流逐字节不变），
            # 有钩子时在**任何判定结算之前**给地主一次机会；钩子可提问、可 ``"stay"`` 原地
            # 续跑（``judge_entered`` 在派发完成之后才置真 ⇒ 挂起重入仍走这一支）。
            control = self._dispatch_phase_body(Timing.PHASE_JUDGE, "phase_judge")
            if control == "stay":
                return "stay"
            self._turn_data["judge_entered"] = True
        judged: list[int] = self._turn_data.setdefault("judge_judged", [])
        inflight = self._turn_data.pop("judge_inflight", None)
        if inflight is not None:
            self._finish_judge_round(seat, inflight)
            judged.append(inflight)
            return "stay"
        card_id = self._next_judge_card(seat, judged)
        if card_id is None:
            return None
        # 判定区装实体牌，但转化延时锦囊（【国色】）代表的是一张**虚拟牌**：先把那层
        # 映射读出来，再搬牌（搬出判定区会清掉映射，见 :func:`~sgs.effects.move_card`）。
        virtual_card = self.state.virtual_judge.get(card_id)
        judged_card = (
            virtual_card if virtual_card is not None else self.state.card(card_id)
        )
        # 每轮重取的是"仍在判定区"的牌：结算前离开判定区（被拆 / 顺走）的牌自然不会
        # 被选中，其使用流程随之终止（官方 `flow_use.txt:15`）。
        self._move_judge_card_to_processing(seat, card_id)
        self._turn_data["judge_inflight"] = card_id
        if virtual_card is not None:
            # 转化延时锦囊的产物映射：`move_card` 离开判定区时会 pop 掉它。**终止判定**
            # 会把牌放回判定区（见 `_finish_judge_round` 的 terminated 分支）——那一支
            # 要靠这份快照把映射恢复回来，否则下一次判定把实体牌当延时锦囊结算（【酒】
            # 当【乐不思蜀】时 `resolve_wine(source=None)` 直接崩）。
            self._turn_data["judge_inflight_virtual"] = virtual_card
        resolve = self.push_frame(
            FrameKind.RESOLVE,
            {
                "card": judged_card,
                "source": None,
                "targets": (seat,),
                "use_timing": Timing.PHASE_JUDGE,
                # stage-caption 票 01：这次判定的**起因牌**（帧私有、不进记录流）。
                # 判定牌自己的 `card_move` 靠它写出「曹操乐不思蜀判定」——判定帧的
                # `card` 是**从父帧继承**的，父帧不一定是这张延时锦囊。
                "stage_cause_card": judged_card,
            },
            timing=Timing.PHASE_JUDGE,
        )
        self._turn_data["judge_frame_id"] = resolve.frame_id
        return "stay"

    def _next_judge_card(self, seat: int, judged: list[int]) -> int | None:
        """本轮该结算的牌：判定区里**最后置入**且本阶段还没判过的那张。"""
        for card_id in reversed(self.state.player(seat).judge):
            if card_id not in judged:
                return card_id
        return None

    def _move_judge_card_to_processing(self, seat: int, card_id: int) -> None:
        """延时锦囊 判定区 → 处理区（``reason = LOSE``、无角色主体，票 10 §7）。"""
        self._move_cards(
            (card_id,),
            to_zone=ZoneRef(Zone.PROCESSING),
            reason=MoveReason.LOSE,
            owner=None,
            actor=seat,
        )

    def _finish_judge_round(self, seat: int, card_id: int) -> None:
        """判定阶段循环的收尾（本循环拥有延时锦囊的 L5.6，票 10 §3.6 / 票 11 §4）。

        dispatch ``RESOLVE_AFTER_END``（``actor = 该座位``、``cards = 该牌``，帧 id 沿用
        刚出栈的 RESOLVE 帧）；仍在处理区的牌按后果 op 是否**消耗**它（【闪电】命中）与
        :func:`~sgs.effects.delayed_settle_target`（【闪电】顺延 / 其余弃牌堆）决定去向。

        **判定被终止**（皇甫嵩票 02）时改走去向：延时锦囊**不生效、回判定区**（``PUT``，
        闪电不移动到下一个人），既不进弃牌堆、也不顺延。判据是
        ``_turn_data["judge_terminated"]``——那一层没有帧可写（判定帧已出栈），
        由 :meth:`terminate_judgment` 置位、这里取出即清。

        终止分支放回的若是**转化**延时锦囊（【国色】等），还要把它的产物映射一并恢复：
        牌离开判定区时 `move_card` 已 pop 掉 ``state.virtual_judge`` 那一项，不恢复的话
        下一次判定会按实体牌结算（`_phase_judge` 的回落分支）。
        """
        card = self.state.card(card_id)
        self.emit_timing(
            Timing.RESOLVE_AFTER_END,
            actor=seat,
            cards=(card,),
            frame_id=self._turn_data.pop("judge_frame_id", 0),
        )
        terminated = self._turn_data.pop("judge_terminated", False)
        consumed = self._turn_data.pop("judge_consumed", None)
        virtual_card = self._turn_data.pop("judge_inflight_virtual", None)
        if card_id not in self.state.processing:
            return
        if terminated:
            self._move_cards(
                (card_id,),
                to_zone=ZoneRef(Zone.JUDGE, seat),
                reason=MoveReason.PUT,
                owner=None,
                actor=seat,
            )
            if virtual_card is not None:
                self.state.virtual_judge[card_id] = virtual_card
            return
        target = None if consumed == card_id else delayed_settle_target(self.state, card, seat)
        if target is None:
            to_zone, reason = ZoneRef(Zone.DISCARD), MoveReason.USE
        else:
            to_zone, reason = ZoneRef(Zone.JUDGE, target), MoveReason.PUT
        self._move_cards((card_id,), to_zone=to_zone, reason=reason, owner=None, actor=seat)

    def _settle_abandoned_judgment(self) -> None:
        """回合在判定阶段里被**放弃**时补做那一轮的收尾（W4-fix-4）。

        判定阶段是**自循环阶段步骤**：它压出 RESOLVE 帧后把"这一张判过了、收尾还没做"
        记在 ``_turn_data["judge_inflight"]``，等循环下一轮自己回来收尾（:meth:`_phase_judge`
        的第一支）。若被判定者被这一轮**打死**（【闪电】命中 = 3 点雷电），回合在该帧出栈后
        立即结束（:meth:`_turn_is_over` 的跳过分支）——循环再也不会续跑，收尾就丢了：
        牌留在处理区，直到终局清栈才被顺带搬走（手动验收：闪电生效后效果区一直挂着它）。
        故"放弃一个回合"要把它的收尾一起做掉，而不是把收尾留给一个不会发生的下一轮。

        幂等：``judge_inflight`` 取出即清（回合环走完一圈还会 ``_turn_data.clear()``）；
        牌已不在处理区时 :meth:`_finish_judge_round` 也早退。没有在飞的那张 = 零动作。
        """
        card_id = self._turn_data.pop("judge_inflight", None)
        if card_id is None:
            return
        self._finish_judge_round(self._turn_seat(), card_id)

    def _phase_draw_start(self) -> None:
        self.state.phase = Phase.DRAW
        if self._turn_data.pop("skip_draw", False):
            # 【兵粮寸断】判定非梅花 ⇒ **跳过摸牌阶段**（官方"跳过其摸牌阶段"）：
            # 阶段体与边界一并越过，直奔出牌阶段（M5-06；与【乐不思蜀】跳过出牌阶段同形）。
            self._skip_to(self._phase_play_start)
            return
        self.emit_timing(Timing.PHASE_DRAW_START, actor=self.state.turn_seat)

    def _phase_draw(self) -> str | None:
        seat = self._turn_seat()
        control = self._dispatch_phase_body(Timing.PHASE_DRAW, "phase_draw")
        if control == "stay":
            return "stay"
        if self.finished:
            # 阶段体钩子（界【裸衣】/【恂恂】）在短牌时已判 ``both_decks_empty`` 并清栈：
            # 终局记录必须是流里最后一条 ⇒ 不再跑基础摸牌（票 11 / R3「平局后不搬牌」）。
            return None
        if self._turn_data.get("phase_draw_drawn"):
            # 钩子在同一阶段体里提过问：重入时只补完基础摸牌、不重摸。
            # 短摸的平局判定若因挂起被推迟到这里，补做一次（只做一次）。
            if self._turn_data.pop("phase_draw_short", False):
                self.check_game_end(draw_reason="both_decks_empty")
                self.finish()
            return None
        self._turn_data["phase_draw_drawn"] = True
        # M6 票 01：阶段体钩子可以把**基础摸牌数**改写（【突袭】0 = 放弃摸牌、【裸衣】少一张）。
        # 缺省仍是额定 DRAW_COUNT，故无技能时与旧路径逐字节相同。
        count = int(self._turn_data.pop("draw_count", DRAW_COUNT))
        # **座位常驻摸牌加成**（M7 票 10）：`DRAW_COUNT` 挂点与遗物 / 技能同一条链，链尾那一项
        # 由 `PveConfig.seats[seat].draw_bonus` 现算。没有座位表 / 没有消费者时链原样返回，
        # 故标准局与老 PvE 局的摸牌数与记录流逐字节不变。
        # **读法（刻意选的）**：链加在**消费那一刻**的基础值上，而基础值可能是阶段体刚改写过的
        # （【突袭】`set_draw_phase_count(0)` / 【裸衣】少一张）⇒ 常驻 +N 与"放弃摸牌"叠加时
        # +N 仍然生效。本期没有同时带两者的局面（PvE 座位表 + 这些武将技能），先钉这一条。
        count = apply_modifiers(
            ModifierPoint.DRAW_COUNT,
            self.state,
            ModifierContext(subject=seat, target=seat),
            count,
        )
        drawn = draw_from_deck(self.state, count, self._shuffle)
        if drawn.shuffle is not None:
            # 重洗只发**一条** deck_shuffle（记洗后顺序），不另发牌移动事件（票 08 §5 / 票 23）。
            self.emit_delta(drawn.shuffle)
        short = len(drawn.cards) < count
        if drawn.cards:
            # **经移动入口搬牌**（sp5-pangtong-liuqi 报障修复）：摸牌阶段的摸牌是**存活
            # 角色**的"摸牌"，「获得牌 / 摸牌后」类技能（【清俭】【展骥】…）按规则必须被
            # 派发。无承载帧（回合环步骤）⇒ 走 ``frame=None`` 的帧外分支，记录坐标仍取
            # ``frame_id=0``，与改写前那条 ``card_move`` 逐字相同；没有 MOVE_AFTER 提供者时
            # 惰性守卫一条记录都不落（47 条金录像因此不变）。
            control = self.move_in_frame(
                None,
                drawn.cards,
                to_zone=ZoneRef(Zone.HAND, seat),
                reason=MoveReason.DRAW,
                owner=seat,
                actor=seat,
            )
            if control == "stay":
                # 钩子提问挂起：续跑由 ``_flush_pending_move`` 接管，本步重入时不再重摸；
                # 短摸的平局判定留到重入（否则会被"已摸过"的早退吞掉）。
                self._turn_data["phase_draw_short"] = short
                return "stay"
        if short:
            # 短摸 ⟺ 两堆皆空：弃牌堆非空时 draw_from_deck 已经重洗补足（票 23）。
            self.check_game_end(draw_reason="both_decks_empty")
            self.finish()
        return None

    def _phase_draw_end(self) -> Control:
        """**摸牌阶段结束时**（L7.3）：帧外时机，派发点与其余阶段体同形（huo-shenzhugeliang
        票 03，用户 2026-11-04 签「可以」）。

        与 :meth:`_phase_discard_end` 逐字同一姿态：只落一条时机记录；**没有**注册在该时机上
        的实例时连帧都不建（:meth:`_dispatch_phase_body` 的惰性），故记录流与 M2 逐字节相同
        （`tests/test_m5_supply_shortage.py` 的两条在场断言不变）。被【兵粮寸断】跳过的摸牌
        阶段**不经过本步**（`_skip_to(_phase_play_start)`）⇒「摸牌阶段结束时」这个时点整段
        不存在，挂在上面的技能不触发。
        """
        return self._dispatch_phase_body(Timing.PHASE_DRAW_END, "phase_draw_end")

    def _phase_play_start(self) -> Control:
        """**出牌阶段开始时**：复位 + 帧外时机派发（yijiang-2014-round2 票 20 起可提问）。

        与 :meth:`_phase_play_end` / :meth:`_phase_prepare` 逐字同一姿态：``_dispatch_phase_body``
        惰性建帧（没有注册在该时机上的实例时**一个帧都不建** ⇒ 记录流与既有实现逐字节
        相同：它发的 ``emit_timing`` 与本步改造前那一行逐字段同值）。

        **为什么本票必须接上派发**：用户 2026-11-09 补的解锁语义是「**新的出牌阶段开始**
        也要解锁」（【激将】的机械锁），观测点就是 ``PHASE_PLAY_START``——它此前只记时机、
        从不派发钩子（既没有载体，也没有消费者）。额外回合同样经过本步，故它一并覆盖。

        复位那一段**保持原样**（每次进入本步都跑）：它此前就是无条件的，既有技能把它当
        "复位点"直接调用（`test_jianying_resets_the_last_card_at_the_play_phase_start`）。
        """
        self.state.phase = Phase.PLAY
        # 出牌阶段限一次的技能计数在本步复位：与"座位自己的 TURN_START 清空
        # card_use_counts"同一重置口径（票 04 §要做什么 2 / 票 07 §6）。
        reset_phase_skill_state(self.state)
        # M6 票 03【克己】："本回合**出牌阶段内**是否使用 / 打出过【杀】"。复位点就是
        # 出牌阶段起点（被【乐不思蜀】跳过时也复位——本阶段一张都没用，事实为假）。
        if self.state.turn_seat is not None:
            # 【杀】的「每出牌阶段限一次」按**出牌阶段**复位（用户 2026-11 裁定：不是每回合；
            # 额外的出牌阶段因此能再用一张）。只弹【杀】族的计数键，其余计数键（【酒】一类
            # 每回合限一次）仍由座位自己的 TURN_START 复位。
            self.state.player(self.state.turn_seat).card_use_counts.pop(
                SLASH_FAMILY_KEY, None
            )
            self.state.player(self.state.turn_seat).slash_in_play_phase = False
            # jushou-lusu 票 01【渐营】：「本阶段上一张使用牌」的一对格子同一复位点。
            self.state.player(self.state.turn_seat).play_phase_last_card = None
            self.state.player(self.state.turn_seat).play_phase_previous_card = None
            # M6 票 17【诈降】：正常收尾在 ``_phase_play_end``；这里再兜一次（上一阶段异常
            # 中断时不让"本阶段"跨进新阶段）。
            self._clear_zhaxiang_active(self.state.turn_seat)
            # caochun-jie-wolong 票 01【缮甲】：同一作用域（"本阶段"），同一套兜底。
            self._clear_shanjia_no_distance(self.state.turn_seat)
            # huo-taishici-xunyu 票 01【天义】：同一作用域（"本阶段"），同一套兜底。
            self._clear_tianyi_state(self.state.turn_seat)
        if self._turn_data.pop("skip_play", False):
            # 【乐不思蜀】判定非红桃 ⇒ **跳过出牌阶段**（官方"跳过其出牌阶段"，非跳过回合）：
            # 阶段体与边界一并越过，直奔弃牌阶段（票 26）。
            self._skip_to(self._phase_discard_start)
            return None
        # ``actor=_TURN_SEAT``（缺省）⇒ 帧 ``source`` 与时机记录的 ``actor`` 都是当前回合
        # 角色——解锁钩子的"这是**我的**出牌阶段"因此读同一个值。
        return self._dispatch_phase_body(Timing.PHASE_PLAY_START, "phase_play_start")

    def _skip_to(self, step: Callable[[], Any]) -> None:
        """把回合环的 pc 拨到 ``step``：本步返回后 ``_step_turn`` 的 +1 正好落到它。"""
        self._turn_pc = self._turn_steps.index(step) - 1

    def _phase_play_idle(self) -> str | None:
        seat = self._turn_seat()
        if not self._turn_data.get("play_idle_emitted"):
            self.emit_timing(Timing.PHASE_PLAY_IDLE, actor=seat)
            self._turn_data["play_idle_emitted"] = True
        if self._turn_data.pop("play_over", False):
            # 「结束出牌阶段」的受管写入口（:meth:`end_play_phase`）在上一段结算里被效果调用：
            # 本步与玩家自己回 ``EndPhase`` 走**同一条**收尾（lei-shenganning 票 92）。
            return None
        action = self.ask(
            lambda seq: self._build_query(QueryKind.PLAY_PHASE, seat, Timing.PHASE_PLAY_IDLE, seq),
            identity=self._ask_identity(QueryKind.PLAY_PHASE, seat, None),
            actor=seat,
        )
        if action is SUSPEND:
            return "stay"
        if action.kind == "EndPhase":
            return None
        if isinstance(action, ActivateSkill):
            # 主动技（票 04）：压 SKILL 帧跑发动主体，出栈后回到本步重新询问。
            self.start_skill(action, source=seat)
            return "stay"
        if isinstance(action, Reforge):
            # 重铸（M5-03）：压 MOVE 帧跑"弃置 + 摸一张"，出栈后回到本步重新询问。
            self.start_reforge(action, source=seat)
            return "stay"
        # 使用一张牌：压入 USE 帧；子帧结算完再回到本步重新询问（票 07 §3）。
        # W5-02a：借刀的附带指定（Bn）随动作进帧，其余每一条使用都是空元组。
        self.start_use(
            action.card,
            source=seat,
            targets=action.targets,
            designations=action.designations,
        )
        return "stay"

    def _phase_play_end(self) -> Control:
        """**出牌阶段结束时**（L2）：帧外时机，派发点与其余阶段体同形（tao-caocao 票 02）。

        与 :meth:`_phase_draw_end` / :meth:`_phase_discard_end` 逐字同一姿态：
        ``_dispatch_phase_body`` 惰性建帧（没有注册在该时机上的实例时**一个帧都不建** ⇒
        记录流与既有实现逐字节相同），有钩子时给它一条不压栈、可提问、可跨重入续跑的持久帧。

        被【乐不思蜀】跳过的出牌阶段**不经过本步**（``_phase_play_start`` 的 ``_skip_to``）
        ⇒「出牌阶段结束时」这个时点整段不存在、挂在上面的技能不触发（与【兵粮寸断】跳过
        摸牌阶段时 ``PHASE_DRAW_END`` 的既有口径一致）。

        "本阶段"作用域的清理排在本步**之后**：技能在"出牌阶段结束时"看到的本阶段事实仍是
        完整的那一份（清理不早于这个时点）。
        """
        control = self._dispatch_phase_body(Timing.PHASE_PLAY_END, "phase_play_end")
        if control == "stay":
            return "stay"
        # M6 票 17 界【诈降】：三条加成的"本阶段"作用域在阶段**结束**就清掉（不是等下一个
        # 出牌阶段起点）——否则别人的回合里被"借刀杀人"被迫使用的【杀】会错误地吃到加成。
        if self.state.turn_seat is not None:
            self._clear_zhaxiang_active(self.state.turn_seat)
            # caochun-jie-wolong 票 01【缮甲】：同一清理点（"你此阶段使用牌无距离限制"）。
            self._clear_shanjia_no_distance(self.state.turn_seat)
            # huo-taishici-xunyu 票 01【天义】：同一清理点（"然后你本阶段…"）。
            self._clear_tianyi_state(self.state.turn_seat)
            # 背水批·票 01 陈武董袭【毅烈】：①「本阶段使用【杀】的次数上限+1」与
            # ②「本阶段【杀】被【闪】抵消时摸一张」两位，同一收尾点（`_phase_play_start`
            # **不**兜：那里的复位段会在钩子挂起重入时把刚落下的位抹掉）。
            self._clear_yilie_state(self.state.turn_seat)
            # 谋关羽【武圣】②："直至此阶段结束"的三项效果在这里收口。
            self._clear_mou_wusheng_state(self.state.turn_seat)
            # jie-feng-batch 票 02 界魏延移动版【奇谋】：「本阶段使用【杀】上限 +X」在阶段末
            # 清（距离那一轴活到回合末，见 `_clear_turn_effects`）。
            self._clear_qimou_count(self.state.turn_seat)
            # lukang-mobile 票 01 陆抗移动版【决堰】·武器栏：牌面写「此阶段内」，同一收尾点。
            self._clear_duanyan_slash_bonus(self.state.turn_seat)
            # jie-yijiang-2014-wuyi-caozhen 票 01 界吴懿移动版【奔袭】：同一个"本阶段"收尾点
            # （牌 id 会被复用，留着会让下一阶段误判"这张牌造成过伤害"）。
            self.clear_jie_benxi(self.state.turn_seat)
            # yijiang-2014-round3 票 03 曹真移动版【司敌】②：「令**其**本阶段使用【杀】的次数
            # 上限-1」的作用域 = 被限者的这个出牌阶段 ⇒ 同一收尾点清掉（字段在**被限者**身上，
            # 而"被限者"恒是当前回合角色）。
            self.state.player(self.state.turn_seat).sidi_slash_penalty = 0
        # 潘濬【观微】（用户 2026-11 裁定）：本阶段结束后**再执行一个额外的出牌阶段**。
        # 排在"本阶段"清理**之后**（技能在"出牌阶段结束时"看到的是完整事实），把回合环的
        # 游标拨回 `_phase_play_start`：它重跑阶段起点（复位 + 派发 PHASE_PLAY_START），
        # 再走一遍空闲窗口与本收尾，之后照常进弃牌阶段。`play_idle_emitted` 一并清掉，
        # 新阶段照常落 PHASE_PLAY_IDLE 记录。
        if int(self._turn_data.get("extra_play_phases", 0)) > 0:
            self._turn_data["extra_play_phases"] -= 1
            # 新阶段要重新派发 `PHASE_PLAY_START` / `PHASE_PLAY_END`：`_dispatch_phase_body`
            # 用 `_turn_data` 的键做"本阶段只派发一次"的幂等闸，不清掉它们，额外阶段会
            # 静默跳过两个时点（连时机记录都不落）。
            self._turn_data.pop("play_idle_emitted", None)
            self._turn_data.pop("phase_play_start", None)
            self._turn_data.pop("phase_play_end", None)
            self._skip_to(self._phase_play_start)
        return None

    def _phase_discard_start(self) -> str | None:
        """弃牌阶段开始：发 ``PHASE_DISCARD_START``，有阶段体钩子（【克己】）时惰性建帧。

        跳过 = 阶段体钩子经 :meth:`skip_discard_phase` 置的状态，在这里消费：DISCARD
        询问与 ``PHASE_DISCARD_END`` 一并越过（与【乐不思蜀】/【兵粮寸断】的跳过同形），
        直奔结束阶段。
        """
        self.state.phase = Phase.DISCARD
        control = self._dispatch_phase_body(
            Timing.PHASE_DISCARD_START, "phase_discard_start"
        )
        if control == "stay":
            return "stay"
        if self._turn_data.pop("skip_discard", False):
            self._skip_to(self._phase_finish)
        return None

    def _phase_discard(self) -> str | None:
        seat = self._turn_seat()
        if not self._turn_data.get("discard_emitted"):
            self.emit_timing(Timing.PHASE_DISCARD, actor=seat)
            self._turn_data["discard_emitted"] = True
        player = self.state.player(seat)
        # **弃牌阶段只问一次、且弃完不重检验**（用户 2026-11-20 裁定，yijiang-2011-xusheng-chunhua
        # 票 92 逐字：「弃牌阶段弃牌只弃置1次，并且不检验（例如4手牌3手牌上限时，弃牌阶段只发
        # 一次把手牌弃至3张，无论后续发生什么（例如弃了一张定乱牌导致立刻摸了一张），都不会
        # 再次弃牌）」）。要求 = 阶段开始时的「计数 − 上限」，玩家**一次**交齐；之后无论
        # 触发什么（弃掉"不计数"牌后摸牌、【伤逝】一类摸至 X）都**不**再发第二次询问。
        #
        # 旧口径是"弃到计数回落为止"（M6 票 12 的混合局由 fuzz 抓到"弃掉不计数的那张计数没降"
        # ⇒ 补问），并给"手牌数被固定住"的座位（【武翊】④）单独加了 `pinned` 的出口。新口径把
        # 两件事一起解决：**候选池只给计入上限的牌**（见 :func:`~sgs.effects._discard`，
        # 「不计入手牌上限的牌不能在弃牌阶段被弃置」）⇒ 一次交齐就一定落在计数上，
        # 既不会留下超额边界，也不需要 `pinned` 这个特例。
        if discard_count(self.state, player) > 0:
            action = self.ask(
                lambda seq: self._build_query(QueryKind.DISCARD, seat, Timing.PHASE_DISCARD, seq),
                identity=self._ask_identity(QueryKind.DISCARD, seat, None),
                actor=seat,
            )
            if action is SUSPEND:
                return "stay"

            # 弃牌阶段没有承载帧，但"弃置"也是**失去**（票 07 §要做什么 5）：走同一个移动入口，
            # 由它按惰性守卫派发 `MOVE_AFTER`；记录坐标（frame_id=0 / depth=stack.depth）与
            # 既有那条 `card_move` 一致——无武将时零派发，M2 基准一行不变。
            self.move_in_frame(
                None,
                action.cards,
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=seat,
                actor=seat,
            )
            # **本阶段实际弃置的手牌数**（huo-shenzhouyu-mobile 票 03）：【琴音】的
            # 触发条件读它。累计点在这里而不是搬牌原语：弃牌阶段的唯一弃置来源就是
            # 这一循环，且 ``move_in_frame`` 返回时就已搬完（``"stay"`` 分支也要计，
            # 挂起重入不能漏）。
            self._turn_data["discard_phase_hand_discards"] = (
                int(self._turn_data.get("discard_phase_hand_discards", 0))
                + len(action.cards)
            )
        return None

    def _phase_discard_end(self) -> Control:
        """弃牌阶段结束时（huo-shenzhouyu-mobile 票 03）：**帧外时机 + 钩子派发**。

        与 ``_phase_finish`` 同形：没有注册在该时机上的实例时只落一条时机记录
        （与 ``emit_timing`` 的旧实现逐字节相同），有则惰性建阶段体帧、把"本阶段
        弃置的手牌数"交给钩子条件。【琴音】是第一个消费者。

        **弃牌阶段到此结束**（bug-batch-2026q6 票 08）：先关掉整肃（鸣止）的弃置记账窗口，
        再派发这个时机。本时机里的奖励摸牌可能触发额外弃置（【突袭】等），它们不属于
        「弃牌阶段内」，不得改写已经判定的整肃任务（见 :meth:`_note_zhengsu_discard`）。
        标志住 `_turn_data`：阶段体挂起后承载帧会原地重入，瞬时状态靠不住。
        """
        self._turn_data["discard_phase_over"] = True
        return self._dispatch_phase_body(
            Timing.PHASE_DISCARD_END,
            "phase_discard_end",
            data={
                "discard_phase_hand_discards": int(
                    self._turn_data.get("discard_phase_hand_discards", 0)
                )
            },
        )

    def _phase_finish(self) -> str | None:
        self.state.phase = Phase.FINISH
        return self._dispatch_phase_body(Timing.PHASE_FINISH, "phase_finish")

    def _phase_finish_end(self) -> str | None:
        """结束阶段结束时（L2.23，bug-batch-2026q6 票 02）：【自书】①的结算点。

        与 :meth:`_phase_finish` 的分工 = "结束阶段体"与"结束阶段结束时"；本步排在
        ``_phase_finish`` 之后、``_turn_end`` 之前，故牌面的"其他角色的结束阶段结束时"
        与 ``TURN_END``（【破军】归还段）不再是同一个时机。

        **惰性更硬**（与 :meth:`_dispatch_round_start` 同形）：没有注册在该时机上的实例时
        连时机记录都不落 ⇒ 无载体对局（含 47 条标准金录像）的记录流逐字节不变；有载体时才
        建阶段体帧（可提问、可 ``"stay"``，帧住 ``_turn_data``）。

        回合角色阵亡 / 翻面跳过整个回合时，``_step_turn`` 会把 pc 直接拨到
        :meth:`_turn_after_end`，本步整段不经过 ⇒ 自书①不会在阵亡路径误弃。
        """
        from sgs.skills import timing_hooks_present

        # **窗口到达**（bug-batch-2026q6 票 12）：先于派发置真——`PHASE_FINISH_END` 这一刻
        # 就是【自书】①弃置窗口的右界；窗口内的获得（含自书自己弃置引发的获得）属于
        # "窗口已到"，不再打「自书」标记（否则它们等不到下一次弃置，违背"本回合获得"）。
        # 这一步是确定性回合步骤、不发 delta，回放按同一串动作重建。
        self.state.turn_finish_phase_end_passed = True
        if not timing_hooks_present(self.state, Timing.PHASE_FINISH_END):
            return None
        return self._dispatch_phase_body(Timing.PHASE_FINISH_END, "phase_finish_end")

    def _turn_end(self) -> str | None:
        """回合结束时（L2.24）：**帧外时机**，与阶段体同一套惰性派发（M6 票 11）。

        没有注册在该时机上的实例时一个帧都不建、只落时机记录——记录流与 M5 逐字节相同
        （标准 47 条金录像的前提）。界吕蒙【博图】是第一个消费者：它问"是否发动"、
        答发动就把一个额外回合压进待执行栈，故本步可以返回 ``"stay"``（钩子提过问），
        回合环于是原地重入本步、复用同一个帧与同一份应答缓存。
        """
        # 本回合的 ``TURN_END`` 已发（dead-actor-in-flight 票 05）：位在**发记录之前**置，
        # 因为派发里就可能打死回合角色（【摧锋】把 ``state.turn_seat`` 当定死目标），死亡入口
        # 必须读到"已发"才不在 DEATH 帧上重发一条、也不重跑一遍 TURN_END 钩子。跳过路径
        # （``_turn_is_over`` 直接拨到 ``_turn_after_end``）从没进过本方法，位保持假，死亡入口
        # 照旧补发那唯一一条。
        self._turn_data["turn_end_emitted"] = True
        # 「幽思境」的回合末收益**不再是这里的直接调用**（mo-realm 票 02 / Q4）：它是一条
        # ``REALM`` 效果（``hero.mo_caozhi.yousijing``）的强制 ``TURN_END`` 钩子，与同座位
        # 的武将技能落同一张面、按座位环逐个成候选（E1–E8 的判据住在技能侧）。今天
        # ``_dispatch_phase_body`` 在这里就是唯一入口。
        return self._dispatch_phase_body(Timing.TURN_END, "turn_end_body")

    def _turn_after_end(self) -> str | None:
        # **窗口不会再来**的兜底（bug-batch-2026q6 票 12）：正常回合里本步已在
        # `_phase_finish_end` 之后（位早已置真）；阵亡 / 翻面跳过整段结束阶段时，本回合的
        # 结束阶段结束时点永远不会到 ⇒ 这里置真，使紧接着的归还段（`return_hero_card_zones`）
        # 里获得的牌不再被当成"还在窗口之前"而打上「自书」标记。
        self.state.turn_finish_phase_end_passed = True
        # 回合彻底走完（含"回合内阵亡 ⇒ 跳过整段、直接落到本步"的路径）：
        # M6 票 10 先把"当前回合结束时归还"的武将牌放置区整批还回去。它走帧外移动，
        # 钩子提问会挂起 ⇒ 返回 "stay" 让回合环原地重入本步（已还完的区是空区，天然
        # 跳过）；故这一步必须在清回合状态**之前**做——归还发生在"本回合"里。
        if self.return_hero_card_zones() == "stay":
            return "stay"
        # 才清【酒】加伤：它只在**本回合**有效，不能留到别人的回合里（M5-04）。清理走
        # 唯一写入口，故置过而没用掉的那一份会留下一条 ``wine_change = false``。
        seat = self.state.turn_seat
        if seat is not None:
            self._clear_wine_active(seat)
            # 【裸衣】的作用域是"直到回合结束"（§九 L968–970 / M6 票 01）：同一收尾点清掉。
            self._clear_luoyi_active(seat)
        # 技能失效 / 手牌禁令 / 红桃【杀】加伤的作用域 = 本回合（M6 票 04）：同一收尾点清掉。
        self._clear_turn_effects()
        # 【酒】的"每回合一次"按**游戏回合**记（spec §5.1 酒）：濒死自救可能发生在别人的
        # 回合、记在濒死者身上，故回合末必须清**所有座位**的 wine 计数键，不能只清回合角色。
        # 只动这一个键：其它键（【杀】等）仍按座位自己的 ``TURN_START`` 重置——【杀】的
        # 计数只在**他自己的出牌阶段**被 ``check_count`` 读（W5-04），回合末这里不动它，
        # 借刀窗口那类回合外读点也看不到差异。
        for player in self.state.players:
            player.card_use_counts.pop(WINE_COUNT_KEY, None)
        # ``TURN_AFTER_END`` 也是**帧外时机**（bug-batch-2026q6 票 13）：与
        # `PHASE_FINISH_END` 同一条惰性派发路径——有载体才建帧（可提问、可 "stay"），
        # 无载体时只落原来那条记录，记录流逐字节不变。被翻面跳过的回合**没有进入过**，
        # 故照旧不发那条记录（`emit_record=False`）；但收尾清理照样跑，挂在这个时机上的
        # 簿记段（自书标记清扫）也不该被跳过 ⇒ 仍派发钩子。
        return self._dispatch_phase_body(
            Timing.TURN_AFTER_END,
            "turn_after_end",
            emit_record=not self._turn_data.get(SKIPPED_TURN_KEY),
        )

    def _turn_seat(self) -> int:
        seat = self.state.turn_seat
        if seat is None:
            raise RuntimeError("回合环启动前没有当前回合角色")
        return seat


_MO_CAOZHI_HERO_ID = "mo_caozhi"
"""魔曹植的武将 id（mo-caozhi 票 01 / FW03；数据面 = ``heroes.mo.json`` 的唯一条目）。

引擎在开局只认这一条**事实**（谁在座），不认识他的任何技能——注入判据是"本人实际上阵"，
与技能授予 / 失效 / 复制都无关（用户裁定 D6）。
"""

_CHOULI_TYPE = "chouli"
"""【愁醴】的牌型 id（内容包 `standard.json` 的 `card_types` 一条）。"""

_CHOULI_SUITS: tuple[str, ...] = ("spade", "heart", "club", "diamond")
"""四张【愁醴】的花色（每种一张；用户裁定 D1）。"""

_CHOULI_RANK = 7
"""四张【愁醴】的点数（均为 7；用户裁定 D1）。"""

_SLOT_BY_SUBCATEGORY: dict[str, SlotKind] = {
    "weapon": SlotKind.WEAPON,
    "armor": SlotKind.ARMOR,
    "horse_defense": SlotKind.HORSE_DEFENSE,
    "horse_offense": SlotKind.HORSE_OFFENSE,
}
"""``CardType.subcategory`` → 装备槽位（票 08 §2）。

宝物槽位（``treasure``）属界限突破、M2 不启用，故不进这张表：它的牌面事实会是
``slot = None``，置入装备区即触发编程错误兜底。
"""


def instantiate_cards(pack: ContentPack) -> tuple[CardRef, ...]:
    """按数据表顺序把内容包实例化成牌实例：``card_id`` 即下标（票 08 §4）。

    牌实例的 id 在开局一次分配、随洗牌一起走；行为字段不在其中（归 ``effects``）。
    装备槽位是**牌面事实**：在实例化时由 ``CardType.subcategory`` 一次派生，
    使移动原语不必拿到 ``ContentPack``（票 08 §2）。攻击范围同姿态（票 12 §1）：
    由 ``CardType.attack_range`` 派生，使 ``attack_range()`` 真读武器牌。
    """
    slots = {
        card_type.id: _SLOT_BY_SUBCATEGORY.get(card_type.subcategory)
        for card_type in pack.card_types
    }
    names = {card_type.id: card_type.name for card_type in pack.card_types}
    ranges = {card_type.id: card_type.attack_range for card_type in pack.card_types}
    return tuple(
        CardRef(
            card_id=index,
            type=deck_card.type,
            name=names[deck_card.type],
            suit=deck_card.suit.value,
            rank=deck_card.rank,
            slot=slots[deck_card.type],
            attack_range=ranges[deck_card.type],
            color=color_of_suit(deck_card.suit),
        )
        for index, deck_card in enumerate(pack.deck.cards)
    )


def _enabled_true_name_versions() -> dict[str, tuple[str, ...]]:
    """**真名 → 全部启用版本**的投影（票 07；票 02 §4.2 B1 / E4）。

    唯一读面是数据层的 :func:`sgs.data.enabled_hero_ids` + :func:`sgs.data.hero_by_id`：
    本模块**不建第二份真名表**（也不读 ``enabled`` 之外的将池 / 禁将——武将牌堆 = 全库
    真名，票 01 第二轮 Q8）。版本序 = ``enabled_hero_ids()`` 的声明序（数据文件序），
    确定性由数据层保证。

    未知 id（数据表里查不到）**跳过**，与 ``resolve_instances`` 对未知武将 id 的静默同姿态；
    数据面自己保证启用版本都能查到，故这条只是构造局面时的兜底。
    """
    versions: dict[str, list[str]] = {}
    for hero_id in enabled_hero_ids():
        hero = hero_by_id(hero_id)
        if hero is None:  # pragma: no cover - 数据面契约外（加载期已闭合校验）
            continue
        versions.setdefault(hero.true_name, []).append(hero_id)
    return {name: tuple(ids) for name, ids in versions.items()}


def _pve_config(rule_config: RuleConfig) -> PveConfig:
    """本局的 PvE 配置（``mode is PVE`` ⇒ 非空由构造期校验保证，票 01 §1）。

    读数收在这一个函数里：开局发身份（:func:`_deal_identities`）与终局求解
    （``Engine._solve_pve``）各读一次，两条路径不会各写一份 fail-closed 口径。
    """
    config = rule_config.pve
    if config is None:  # pragma: no cover - 构造期校验已闭合（PVE ⇒ pve 非空）
        raise RuntimeError("PvE 局必须有 PveConfig（票 01 §1）")
    return config


def _deal_identities(*, seed: int, rule_config: RuleConfig) -> tuple[Identity, ...] | None:
    """身份局逐座发身份；PvE 直接给出配置里那一串；无身份局返回 ``None``（票 13 §3）。

    身份局：座位 = 下标固定（只有身份随机）；取配比多重集、用 ``identity`` 子流洗一次，
    **下标 i 的牌发给座位 i**。子流名与创建顺序无关，故回放与"谁先被创建"无关。

    PvE（票 01 §3 / M7 票 08）：阵营是**剧本给出的公开事实**（``PveConfig.identities``），
    不洗、不查 ``IDENTITY_ROSTERS``、一个 ``identity`` 子流的随机数都不消耗。开局那几条
    ``identity_deal`` 记录**照发**（与身份局同一条流），值就是配置里那一串。
    """
    if rule_config.mode is Mode.PVE:
        return _pve_config(rule_config).identities
    if rule_config.mode is not Mode.IDENTITY:
        return None
    roster = list(roster_for(rule_config.player_count))
    RandomSource(seed).substream("identity").shuffle(roster)
    return tuple(roster)


_IDENTITY_IS_PUBLIC_AT_START: frozenset[Identity] = frozenset(
    {Identity.LORD, Identity.ALLY, Identity.ENEMY}
)
"""开局即对全桌亮明的身份：主公（身份局）与 PvE 的两个阵营（友 / 敌，票 01 §3）。

投影层只认 ``Player.identity_visible`` 这一个字段（``_visible_identity``），故 PvE 的
"阵营公开"在这里置真即可——投影层零改动。
"""


def _initial_player(
    seat: int,
    identity: Identity | None,
    hero: Hero | None = None,
    pve_seat: PveSeat | None = None,
) -> Player:
    """开局座位：体力上限 / 势力 / 性别都由**武将数据**派生，主公 +1 的既有初始化段不动。

    无武将（``hero is None``）时三项全部回落到 ``None`` / 引擎常数 ``INITIAL_HP``，故 M2
    行为与 34 条基准不变。初始体力不进记录流（``Player`` 不在 header、也无 delta），
    故这一步不发 delta（票 13 §4）。

    ``pve_seat``（M7 票 10）= **逐座位合成武将**的入口：PvE 的敌人不是武将表记录，故
    体力 / 上限 / 势力 / 性别全部取自座位表（``hero`` 只是"这个座位还带武将牌技能"）。
    体力上限的常驻加成在**开局写定、局内不变**（不落 ``hp_max_change``，见
    :func:`sgs.skills.seat_persistent_bonus`）；座位字段没写势力 / 性别时退回武将数据。
    座位表与 ``heroes=`` 两条入口互斥，故 ``pve_seat`` 非空时 ``hero`` 只可能是座位表
    点名的那个武将；PvE 的座位也绝不会是主公（阵营只有友 / 敌），主公 +1 那一段进不来。

    ``gender`` 由票 12 从武将数据接线（票 02 曾把它钉成独立议题，
    ``test_the_gender_field_is_still_a_separate_concern`` 原先断言它恒空）：【结姻】/【离间】
    因此能在**真实对局**里进候选——那是它们唯一的性别读点，也是票 04 遗留议题的收口；
    该断言同票改判为 ``test_the_gender_field_is_filled_from_the_hero_data``。

    **主公 +1 只在身份局成立**（票 01 §3）：PvE 的友 / 敌不是主公，``Identity.LORD`` 的
    那一路读不到，故 PvE 不加体力；亮明口径见 ``_IDENTITY_IS_PUBLIC_AT_START``。
    """
    if pve_seat is not None:
        hp_max = pve_seat.hp_max + seat_persistent_bonus(
            pve_seat, SeatModifierKind.HP_MAX
        )
        return Player(
            seat=seat,
            hp=min(pve_seat.hp, hp_max),
            hp_max=hp_max,
            identity=identity,
            identity_visible=identity in _IDENTITY_IS_PUBLIC_AT_START,
            gender=(
                pve_seat.gender
                if pve_seat.gender is not None
                else (None if hero is None else hero.gender)
            ),
            hero=pve_seat.hero,
            kingdom=(
                pve_seat.kingdom
                if pve_seat.kingdom is not None
                else (None if hero is None else hero.kingdom)
            ),
        )
    hp_max = INITIAL_HP if hero is None else hero.hp_max
    # 初始体力值（lei-shenganning 票 01）：武将数据可以声明"开局体力低于上限"（神甘宁 3/6）。
    # **没声明 = 满体力**（= 上限，与引入本字段之前逐字节一致）。
    hp = hp_max if hero is None or hero.hp is None else hero.hp
    if identity is Identity.LORD:
        # 主公的 +1 **上限与体力各加一**（用户 2026-11-07 口径）：3/3 → 4/4、3/6 → 4/7。
        # 对满体力武将来说两条轴一起 +1，"体力 = 上限"照旧成立（既有断言不变）。
        hp_max += 1
        hp += 1
    return Player(
        seat=seat,
        hp=min(hp, hp_max),
        hp_max=hp_max,
        identity=identity,
        identity_visible=identity in _IDENTITY_IS_PUBLIC_AT_START,
        gender=None if hero is None else hero.gender,
        hero=None if hero is None else hero.id,
        kingdom=None if hero is None else hero.kingdom,
    )


def _apply_opening_grants(state: GameState, rule_config: RuleConfig) -> None:
    """把 ``PveConfig.grants`` 在**开局**写进座位状态（M7 票 09；票 02 §10.4 / §11）。

    - ``kind="skill"`` ⇒ :attr:`Player.granted_skills`（``GRANTED``：4 条出战技能**不新造
      来源**，M6 票 04 的原语照用）；
    - ``kind="relic"`` ⇒ :attr:`Player.relics`（``RELIC``：独立遗物栏，**不算**武将牌上的
      技能，故不受技能失效影响）；
    - ``kind="global"`` ⇒ :attr:`Player.global_skills`（``GLOBAL``：**模式规则技能**的座位
      清单，doudizhu 票 06 / spec §2.5——地主的两条专属技能走这一档。它同样不算武将牌上
      的技能、同样不受技能失效影响，见 ``catalog._NEVER_SUPPRESSED_SOURCES``）。

    **直接写状态、不落 delta**（同初始体力 / 武将发放）：``seq = 1`` 仍是 ``deck_shuffle``，
    带 grants 的局与"同种子、去掉 grants"的局在 header 之后**逐字节相同**。局内
    :meth:`Engine.grant_skill` 的 ``skill_gain`` 语义不变——那是"运行时获得"，与开局的
    "这一场带哪 4 条 / 哪几件"不是一回事。

    标准局 ``rule_config.pve is None`` ⇒ 这里零动作（记录流因此逐字节不变）。
    座位越界 / 未知 id / 重复 / 遗物授给非主角都在 ``PveConfig`` 构造期已拒（fail-closed），
    故本函数只做写入；三档值由 ``SkillGrant.kind`` 的 ``Literal`` 收口，无其它分支。
    """
    pve = rule_config.pve
    if pve is None:
        return
    for grant in pve.grants:
        player = state.player(grant.seat)
        if grant.kind == "skill":
            player.granted_skills.append(grant.id)
        elif grant.kind == "relic":
            player.relics.append(grant.id)
        else:
            # `global`：模式规则技能（doudizhu 票 06）。`Literal` 只有三值，故 else 即它。
            player.global_skills.append(grant.id)


def _apply_opening_armor(state: GameState, rule_config: RuleConfig) -> None:
    """把 ``PveConfig.seats[i].armor`` 在**开局**写进 ``Player.armor``（M8 票 05 / spec §8）。

    写入口是 :meth:`Engine.apply_armor_change` 背后那个**唯一原语**
    :func:`~sgs.effects.apply_armor`：开局没有承载 delta 的帧（``frame_id = 0`` 是"无帧哨兵"），
    故这里调用原语、直接把返回的 ``ArmorChangeDelta`` **丢掉**——初始护甲是 header 里的事实
    （``spec.pve.seats[i].armor``），不是局内发生的变化，再发一条 delta 等于在记录流里造假账。
    与初始体力（票 13 §4）和开局授予（:func:`_apply_opening_grants`）同一条纪律：带护甲 /
    不带护甲的同一局，header 之后**逐字节相同**。

    标准局 ``rule_config.pve is None`` 或座位表为空 ⇒ 零动作（记录流因此逐字节不变）。
    值域已在 ``PveSeat`` 构造期夹到 ``[0, ARMOR_CAP]``；原语自己也会对越界抛错。
    """
    pve = rule_config.pve
    if pve is None or not pve.seats:
        return
    ctx = EffectContext(actor=rule_config.first_seat)
    for seat, spec in enumerate(pve.seats):
        if spec.armor:
            apply_armor(state, ctx, seat, spec.armor)


def _pve_seat_hero(spec: PveSeat, pack: ContentPack) -> Hero | None:
    """座位表点名的武将（``hero=None`` ⇒ 合成武将，没有武将牌技能）。

    **fail-closed**：点名的 id 不在内容包里时立刻报错——静默当成合成武将会让这一场
    "少了一套武将牌技能"，而 header 看起来一切正常。
    """
    if spec.hero is None:
        return None
    hero = hero_by_id(spec.hero, pack_id=pack.pack_id)
    if hero is None:
        raise ValueError(
            f"座位表点名的武将 {spec.hero!r} 不在内容包 {pack.pack_id!r} 里："
            "座位表的 hero 必须是已登记的武将 id（合成武将请留空并写 name）"
        )
    return hero


def build_initial(
    *,
    seed: int,
    rule_config: RuleConfig,
    pack: ContentPack,
    shuffle_source: Randomness | None = None,
    heroes: Sequence[str] = (),
    hero_pool: Sequence[str] | None = None,
    pinned_hero: str | None = None,
    pinned_seat: int = 0,
    hero_config: HeroDealConfig | None = None,
) -> tuple[GameState, tuple[JournalRecord, ...]]:
    """实例化牌堆 → 洗牌 → 发身份（身份局）→ 发武将 → 发牌；顺带产出开局那几条记录。

    ``seq = 1`` 必是初次 ``deck_shuffle``（``frame_id = 0``：无帧哨兵）；身份局的
    ``identity_deal`` 逐座紧随其后（票 13 §3：先发身份 → 亮主 → 发起始手牌），
    再是发牌时机与按座序每座位一条 ``card_move``（票 08 §5 / 票 06 §7）。
    无身份局完全不产生 ``identity_deal``，故 M1 六条基准的 seq 布局不变。
    ``shuffle_source`` 由 :meth:`Engine.new_game` 交进来，好让中局重洗接着同一子流取数。

    **武将发放**（票 02 / 票 12）走唯一随机源的专用子流 ``hero``：``heroes`` 为空 =
    **无武将模式**（M2 的 34 条基准靠它保持有效）、非空 = 显式指定；``hero_pool`` 非
    ``None`` 时从该池按**真名**两段抽取（先抽不同真名、再抽版本）。``pinned_hero`` /
    ``pinned_seat``（票 19 的点将）与 ``hero_config``（票 12 的会话配置：禁将 + 手选）
    都只走 ``hero`` 子流。发放段本身**不产出记录**（武将不是牌、也没有 delta），故关掉
    武将时记录流逐字节不变。

    ``hero_config`` **不进记录流**（与 ``hero_assignments`` 同一条纪律）：禁将 / 手选是
    开局前做过的选择，不是局面事实；它由接入层冻结在会话配置里（票 13），这里只接受并
    遵守它。

    **开局授予**（M7 票 09）走 :func:`_apply_opening_grants`：``rule_config.pve.grants``
    的出战技能 / 遗物**直接写状态、不落 delta**（票 02 §10.4）。故标准局（``pve is
    None``）与不带 grants 的 PvE 局在 header 之后的记录流逐字节不变。

    **逐座位合成武将**（M7 票 10）= 第二条"谁坐这个座位"的入口：``rule_config.pve.seats``
    非空时每位座位从**座位表**起（``hero=None`` ⇒ 合成武将、没有武将牌技能），此时
    ``heroes`` / ``hero_pool`` / ``pinned_hero`` / ``hero_config`` 全部不许给——两条入口
    同时生效会让"这一场是谁"取决于调用方怎么传，header 自证当场失效。座位表在 header 里
    （``PveConfig.seats``），故重开一局只读 header 就能重建同一场；它**不消耗** ``hero``
    子流（没有武将可抽），新增子流名的既有纪律因此也不受影响。

    **逐座位起手 / 初始护甲**（M8 票 05 / spec §8）：发牌逐座位查
    ``PveConfig.seats[i].starting_hand_size``（``None`` ⇒ 回落
    ``RuleConfig.starting_hand_size``），开局护甲走 :func:`_apply_opening_armor`
    （唯一写入口、**不发 delta**）。两者都只在 PvE 座位表非空时读得到；标准局与不带座位表
    的 PvE 局仍只读全桌一个数，记录流逐字节不变。
    """
    seats = () if rule_config.pve is None else rule_config.pve.seats
    if seats and (
        heroes or hero_pool is not None or pinned_hero is not None or hero_config is not None
    ):
        raise ValueError(
            "PvE 座位表（rule_config.pve.seats）与 heroes= / hero_pool= / pinned_hero= / "
            "hero_config= 互斥：谁坐哪个座位已经由 header 里的座位表定死（录像要能自证同一场）"
        )
    dealt = (
        None
        if seats
        else deal_heroes(
            seat_count=rule_config.player_count,
            stream=RandomSource(seed).substream("hero"),
            heroes=heroes,
            hero_pool=hero_pool,
            pinned_hero=pinned_hero,
            pinned_seat=pinned_seat,
            hero_config=hero_config,
        )
    )
    cards = instantiate_cards(pack)
    identities = _deal_identities(seed=seed, rule_config=rule_config)
    seat_heroes = (
        tuple(_pve_seat_hero(spec, pack) for spec in seats)
        if seats
        else tuple(
            None if dealt is None else hero_by_id(dealt[seat], pack_id=pack.pack_id)
            for seat in range(rule_config.player_count)
        )
    )
    players = tuple(
        _initial_player(
            seat,
            identities[seat] if identities is not None else None,
            seat_heroes[seat],
            None if not seats else seats[seat],
        )
        for seat in range(rule_config.player_count)
    )
    state = GameState(
        rule_config=rule_config,
        pack_id=pack.pack_id,
        deck_profile=pack.deck_profile,
        cards=cards,
        players=players,
        deck=list(range(len(cards))),
    )
    _apply_opening_grants(state, rule_config)
    _apply_opening_armor(state, rule_config)

    rng = shuffle_source if shuffle_source is not None else RandomSource(seed).substream("shuffle")
    rng.shuffle(state.deck)

    records: list[JournalRecord] = [
        DeckShuffleRecord(
            seq=1,
            frame_id=0,
            depth=0,
            cards=state.refs(state.deck),
            from_zone=None,
            to_zone=ZoneRef(Zone.DECK),
        ),
    ]
    seq = 1
    if identities is not None:
        for seat, identity in enumerate(identities):
            seq += 1
            records.append(
                IdentityDealRecord(seq=seq, frame_id=0, depth=0, seat=seat, identity=identity)
            )
    seq += 1
    records.append(
        TimingRecord(seq=seq, frame_id=0, depth=0, timing=Timing.GAME_INITIAL_HAND_DEALING)
    )
    ctx = EffectContext(actor=rule_config.first_seat)
    for player in state.players:
        spec = seats[player.seat] if seats else None
        hand_size = (
            rule_config.starting_hand_size
            if spec is None or spec.starting_hand_size is None
            else spec.starting_hand_size
        )
        drawn = draw_from_deck(state, hand_size, rng)
        taken = drawn.cards
        if not taken:
            continue
        assert drawn.shuffle is None, "发牌阶段牌堆必然够用，不会重洗"
        delta = move_card(
            state,
            ctx,
            taken,
            to_zone=ZoneRef(Zone.HAND, player.seat),
            reason=MoveReason.DRAW,
            owner=player.seat,
        )
        seq += 1
        records.append(wrap_delta(delta, seq=seq, frame_id=0, depth=0))
    return state, tuple(records)


def new_game(
    *,
    seed: int,
    rule_config: RuleConfig,
    pack: ContentPack,
    heroes: Sequence[str] = (),
    hero_pool: Sequence[str] | None = None,
    pinned_hero: str | None = None,
    pinned_seat: int = 0,
    hero_config: HeroDealConfig | None = None,
) -> GameState:
    """便利包装：造初始状态（实例化牌堆 → 洗牌 → 发身份 → 发武将 → 发牌），不返回记录流。

    要"跑一局并拿到记录流"用 :meth:`Engine.new_game`。``heroes`` / ``hero_pool`` /
    ``pinned_hero`` / ``hero_config`` 同义。
    """
    return build_initial(
        seed=seed,
        rule_config=rule_config,
        pack=pack,
        heroes=heroes,
        hero_pool=hero_pool,
        pinned_hero=pinned_hero,
        pinned_seat=pinned_seat,
        hero_config=hero_config,
    )[0]

r"""失去牌后（D 族，票 07）：内联时机 ``MOVE_AFTER`` 的载荷、惰性守卫与两条技能。

本模块与 :mod:`sgs.skills.heroes` / :mod:`sgs.skills.active` / :mod:`sgs.skills.target_pool`
同构：一条 :class:`~sgs.skills.catalog.SkillDef` = 一个 ``hero.<武将 id>.<短 id>`` 技能，
定义与回调住本模块，:data:`sgs.skills.CATALOG` 仍是**唯一入口**。

D 族的形态差别只有一处：它**不建帧、也不产候选**，而是挂在牌移动的**唯一入口**
（``Engine.move_in_frame``）在 ``move_card`` 之后**内联派发**的 ``MOVE_AFTER`` 上
（票 07 §要做什么 1 / R1-Q2 / ADR-010）。故：

- **载荷**：一次移动的七要素（``cards`` / ``from_zone`` / ``to_zone`` / ``reason`` /
  ``owner`` / ``after_holder`` / ``actor``）装进 :class:`MoveEvent`，由引擎写进当前帧的
  ``frame.data`` 私有槽 :data:`MOVE_EVENT_KEY`——帧私有数据**不进记录流**（票 07 的
  两条代码事实之一），故这一步不动任何既有基准；
- **一次操作 = 一个事件 = 一次派发**（shan-shenzhaoyun 票 03 / spec D3）：``MOVE_AFTER``
  按**操作**（:class:`MoveOperation`）派发，一次因果操作里的多条移动（跨区的一条搬运、
  顶替的先旧后新）装成同一条载荷的 ``moves``。``MoveEvent`` 的七要素仍是**首条移动**的
  兼容字段（单移动操作 ⇒ 载荷与票 07 逐字段相同），整条操作另挂在
  :attr:`MoveEvent.operation` 上；``cause`` / ``actor`` 是这次操作的起因与操使者，
  逐条移动的字段在 :class:`MoveStep` 里各记一份；
- **惰性守卫**：只有当前局面**存在注册在 ``MOVE_AFTER`` 上的实例**时才派发
  （:func:`move_after_providers`）。无武将模式 ⇒ 零派发 ⇒ M2 的 34 条基准一行不变
  （与【八卦阵】"选中才惰性压判定帧"同款先例）；
- **"失去"与移动原因无关**（R5-Q3）：判定只看 ``from_zone`` / ``to_zone`` / 移动后的持有，
  不看 :class:`~sgs.state.MoveReason`——使用 / 打出 / 弃置 / 交给 / 被获得 / **重铸** / 顶替
  全算，**摸牌不算失去**（牌堆 → 手牌，票 24 的 Q1 只把摸牌算进"获得"）。
  M5-03 的 ``MoveReason.REFORGE``（铁索重铸）因此
  照常触发【连营】/【枭姬】：本族**不按原因过滤**，也不新增"弃置触发"的第二条通道——
  将来若出现弃置类触发，它必须显式比较 ``MoveEvent.reason``、把 REFORGE 排除在外。
- **失去牌判据 = 路径 + 落点声明**（2026-12-19）：牌从自己的手牌区 / 装备区离开、且那一步
  的去向不是自己的手牌区 / 装备区 ⇒ 算失去；**使用装备牌**由 ``used_card_id`` + 行为表的
  ``final_zone`` 判"不算"（润微 / 明哲 / 屯田 / 弘援 的既有裁定）。顶替的旧装备被顶出去 ⇒
  算；跨区来源按张数算。读法见 :func:`lost_cards` / :func:`loses_card`。
- **失去手牌判据 = hand-loss**（票 11）：牌在这条操作里**离开自己的手牌区**就算（不管原因与
  最终去向，含使用装备牌落进自己的装备区），只排除手牌 → 同一人手牌的区内重排。读法见
  :func:`hand_loss_cards` / :func:`hand_loss`；「失去最后一张手牌」类技能读它。

两条技能的逐字语义（票 07 §要做什么 6 的表 + 票 23 的触发粒度）：

=========================  ======  ==================================================
技能                        锁定    触发条件
=========================  ======  ==================================================
陆逊【连营】                非锁定   ``hand_loss``（离开自己的手牌区）∧ 移动后手牌为空
孙尚香【枭姬】              非锁定   ``from_zone == EQUIP``（含顶替：先旧后新的旧装备那条）
=========================  ======  ==================================================

两条的**触发次数**不同，且差别就在牌面的量词（`06`（§5「程序化约定与偏离一手」）的默认读法
（三））：【枭姬】写"失去装备区里的**一张**牌"⇒ 一次搬 N 张要触发 **N 次**
（:attr:`MoveAfterSkill.trigger_count` / :func:`_lost_equipment_count`）；【连营】写"失去
**最后的手牌**"（无限定词）⇒ 一次失去只触发**一次**（D-9，布尔判据 :func:`_emptied_hand`）。

**「失去最后一张手牌」的判据只有一份**（票 11 的 hand-loss）：标版 :func:`_emptied_hand`
与界版 ``hero_zone._lost_last_hand``、空城公告、武翊④、凶变② 都读 :func:`hand_loss`——牌在
这条操作里**离开自己的手牌区**就算（含使用装备牌：手牌 → 处理区 → 自己的装备区）；去向仍是
自己的手牌区（区内重排）不算。**「失去牌」**（:func:`loses_card`，账本 §5.53 的 2026-12-08
专有规则：使用装备牌不算）是**另一个读法**，润微 / 明哲 / 屯田 / 弘援 读它，票 11 不改。

两条都是**非锁定技**（技能面写了"你可以"）⇒ 发动是询问出来的，故 :func:`_dispatch` 会
先发一次 ``SKILL_ACTIVATION`` 询问。钩子**可以**提问并挂起：``move_in_frame`` 返回
``"stay"`` 时引擎把它压进 ``_move_pending`` **栈**，由 :meth:`Engine._flush_pending_move`
用**续跑帧**接着跑（M6 票 08 起；界【连营】的逐座选人与界【枭姬】的逐张再发动都走这条）。
嵌套挂起（摸牌钩子里再触发"获得牌后"）自票 25 起按**后进先出**续跑。
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from sgs.data import Color, SkillType, card_category, hero_skill_id
from sgs.effects import CarrierKind, FinalZone, behavior_for, locate
from sgs.resolution import Control
from sgs.state import (
    Cause,
    CardRef,
    FrameKind,
    GameState,
    MoveReason,
    Pass,
    Phase,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
    RUNNING_SKILL_KEY,
    HeroSkillDecl,
    Hook,
    SkillDef,
    SkillInstance,
    SkillSource,
    SkillSourceKind,
    dispatch_timing,
    mark_skill_used_this_turn,
    resolve_instances,
    skill_used_this_turn,
)
from .flow import PickCards, PickSeats, SkillFlow, zero_step_effect

__all__ = [
    "JIE_QINGJIAN",
    "LIANYING_FLOW",
    "MOVE_AFTER_SKILLS",
    "MINGZHE",
    "MINGZHE_FLOW",
    "MOVE_EVENT_KEY",
    "MoveAfterSkill",
    "MoveEvent",
    "MoveOperation",
    "MoveStep",
    "QINGJIAN_FLOW",
    "XIAOJI_FLOW",
    "discard_loss",
    "dispatch_move_after",
    "gained_cards",
    "gains_card",
    "hand_loss",
    "hand_loss_cards",
    "lost_equipment_instances",
    "loses_card",
    "lost_cards",
    "move_after_dispatchable",
    "move_after_providers",
    "move_after_skill_definitions",
    "move_event",
    "operation_steps",
]

_AGAIN_OPTION = "skill_again"
"""逐张触发技能（【枭姬】）第 2 张起的"是否再发动一次"里那个唯一选项的取值。

与 ``seat:N`` 一类取值同姿态：只是**这一个询问**内的取值，不是领域概念、不进记录流的
语义层，也不直接显示。界面按**候选形状**渲染——「一个 ``SelectOption`` + 一条 ``Pass``」=
单选项确认（`tools/sgs_web/static/pending.js:isSingleOptionalOption`），画成「提交 / 放弃」
两个出口、标题取技能声明的 `requirement`（【枭姬】=「摸两张牌」），故**不需要**再加中文
标签；「放弃」= 到此为止（牌面写的是"至多 X 次"）。
"""

MOVE_EVENT_KEY = "move_event"
"""帧私有槽名：本次 ``MOVE_AFTER`` 的载荷（:class:`MoveEvent`）。

用**私有别键**而不是去覆盖 ``source`` / ``targets`` 等帧字段：那些键是帧自己的语义
（外层钩子与 ``_pending_timing`` 都读它们），就地覆写会让"一次移动"污染"这次使用"。
"""


@dataclass(frozen=True, slots=True)
class MoveStep:
    """**一次操作里的一条移动**（shan-shenzhaoyun 票 03；帧私有，不进记录流）。

    字段与记录流里那条 ``card_move`` 同形（``cards`` / ``from_zone`` / ``to_zone`` /
    ``reason`` / ``owner``），另加 ``actor`` = 这条移动的操使者（调用点显式给的那一个，
    缺省 ``None`` = 未声明，结算主体由承载帧的 ``source`` 给出——与
    :attr:`MoveEvent.actor` 同一口径）。

    一次操作 = 一个事件 = 一次派发（spec D3）：跨区分组的一条搬运（「手牌 + 装备区」）、
    顶替的「旧装备 ``LOSE`` → 弃牌堆 + 新装备 ``PUT`` → 装备区」都是**多条** ``MoveStep``；
    单移动操作恰好一条，故那边的载荷与票 07 逐字段相同。
    """

    cards: tuple[CardRef, ...]
    from_zone: ZoneRef
    to_zone: ZoneRef
    reason: MoveReason
    owner: int | None
    actor: int | None

    @property
    def card_ids(self) -> tuple[int, ...]:
        """这条移动的实体牌 id。"""
        return tuple(card.card_id for card in self.cards)


@dataclass(frozen=True, slots=True)
class ZoneCards:
    """**一个区里的一批牌**（事件事实的一格；bingshi-shi-lusu 票 06）。

    区 + 牌按发生序；``zone`` 是 :class:`~sgs.state.Zone` 枚举（手牌 / 装备 / 判定 /
    武将牌上的区都能出现——**事实层记全部区**，"失去"的规则判据另算）。
    """

    zone: Zone
    cards: tuple[CardRef, ...]


@dataclass(frozen=True, slots=True)
class CharacterDelta:
    """**一个角色**（按 ``uid``）在这条操作里的得失事实（bingshi-shi-lusu 票 06）。

    用户 2026-12-13 第 2 条：不仅要数"有几个角色"，还要知道**每个角色分别失去了什么**
    （装备区一张 + 判定区一张 + 手牌一张……），获得同理。

    - ``lost``：来源区属于该角色的每一步，按**来源区**分组（含判定区 / 武将牌上的区）；
    - ``gained``：目标区属于该角色的每一步，按**目标区**分组；
    - ``hand_after``：操作末态的手牌数（派发**之前**定格；窗口 #3 的"事件时点"判据）；
    - 共享区（牌堆 / 弃牌堆 / 处理区）不进任何角色——"进出共享区"由另一侧的区表达。

    ``lost`` 是**事实**，不是"失去"：判定区 / 武将牌上的区离开照记，但
    :func:`lost_cards` 的判据（手牌 / 装备 ∧ 末态不在自己的手牌 / 装备区）只挑它认得的那几档。
    """

    uid: int
    lost: tuple[ZoneCards, ...] = ()
    gained: tuple[ZoneCards, ...] = ()
    hand_after: int | None = None
    judged_lost: tuple[CardRef, ...] = ()
    """按**规则判据**（手牌 / 装备 ∧ 末态不在自己的手牌 / 装备区）判定的失去牌。

    与 ``lost``（事实：按来源区记全部区）分开：判定区 / 武将牌上的区离开算 ``lost``、
    不算 ``judged_lost``。弘援② 的"一次性失去 ≥2 张"读这一格。
    """

    def lost_cards(self, zone: Zone | None = None) -> tuple[CardRef, ...]:
        """该角色在 ``zone``（缺省 = 全部来源区）失去的牌（事实层，含判定区）。"""
        return tuple(
            card
            for group in self.lost
            if zone is None or group.zone is zone
            for card in group.cards
        )

    def gained_cards(self, zone: Zone | None = None) -> tuple[CardRef, ...]:
        """该角色在 ``zone``（缺省 = 全部目标区）获得的牌（事实层）。"""
        return tuple(
            card
            for group in self.gained
            if zone is None or group.zone is zone
            for card in group.cards
        )


def character_deltas(
    state: GameState,
    steps: tuple[MoveStep, ...],
    *,
    used_card_id: int | None = None,
) -> tuple[CharacterDelta, ...]:
    """把一条操作的全部步骤折成**按角色（uid）、按区**的事实（bingshi-shi-lusu 票 06）。

    在 ``Engine._operation_event`` 里、派发**之前**算一次：``hand_after`` 因此是"事件时点"
    的定格，后续插入结算改不动它。座位 → uid 的换算走 :meth:`GameState.uid_of`。

    ``used_card_id`` = 这次操作用出的那张牌（只有使用链带；票 11）：转发给
    :func:`_loss_sources_seat`，让 ``judged_lost`` 与 :func:`loses_card` 对「使用装备牌」
    给出同一个答案（弘援② 读 ``judged_lost``，不能与 ``loses_card`` 分叉）。
    """
    lost: dict[int, dict[Zone, list[CardRef]]] = {}
    gained: dict[int, dict[Zone, list[CardRef]]] = {}
    uids: set[int] = set()
    for step in steps:
        from_seat = step.from_zone.seat
        if from_seat is not None:
            uid = state.uid_of(int(from_seat))
            uids.add(uid)
            bucket = lost.setdefault(uid, {})
            bucket.setdefault(step.from_zone.zone, []).extend(step.cards)
        to_seat = step.to_zone.seat
        if to_seat is not None:
            uid = state.uid_of(int(to_seat))
            uids.add(uid)
            bucket = gained.setdefault(uid, {})
            bucket.setdefault(step.to_zone.zone, []).extend(step.cards)
    out: list[CharacterDelta] = []
    for uid in sorted(uids):
        seat = state.seat_of(uid)
        hand_after = None if seat is None else len(state.player(seat).hand)
        judged = (
            ()
            if seat is None
            else tuple(
                card
                for card, _step in _loss_sources_seat(
                    steps, seat, used_card_id=used_card_id
                )
            )
        )
        out.append(
            CharacterDelta(
                uid=uid,
                lost=tuple(
                    ZoneCards(zone=zone, cards=tuple(cards))
                    for zone, cards in lost.get(uid, {}).items()
                ),
                gained=tuple(
                    ZoneCards(zone=zone, cards=tuple(cards))
                    for zone, cards in gained.get(uid, {}).items()
                ),
                hand_after=hand_after,
                judged_lost=judged,
            )
        )
    return tuple(out)


@dataclass(frozen=True, slots=True)
class MoveOperation:
    """**一次移动操作**（shan-shenzhaoyun 票 03 / spec §2.3）：帧私有，不进记录流。

    ``cause`` = 这次操作**发出时**的起因（引擎的 ``_active_cause``；没有起因时为
    ``None``），``actor`` = 这次操作的操使者（``begin_operation`` 收到的那一个），
    ``moves`` = 全部移动（发生序：跨区分组按来源区首次出现的先后、顶替先旧后新），
    ``facts`` = **按角色、按区**的得失事实（票 06；见 :class:`CharacterDelta`）。

    它是"一次失去 N 张"的载体（票 04 的 ``loses_card`` 读**操作末态**）：判据遍历
    :func:`operation_steps`，而不是只看 ``MoveEvent`` 的首条兼容字段。今天读全部步骤的判据：
    :func:`lost_equipment_instances`、:func:`lost_cards` / :func:`gained_cards` 与
    :func:`discard_loss`。
    """

    cause: Cause | None
    actor: int | None
    moves: tuple[MoveStep, ...]
    used_card_id: int | None = None
    """**这次操作用出的那张牌**的 id（2026-12-19 的加法：判「使用装备牌」用）。

    只有使用链的承载帧带 ``card``；其余操作这里是 ``None``。它服务
    :func:`_loss_sources_seat` 的一条例外——「使用**装备牌**不算失去」要认"这张牌就是
    被当装备用出去的那张"，而不是"这张牌本身是装备牌"（把红装备当【杀】用出去的
    【武圣】照算失去）。``loses_card`` 与 :func:`character_deltas` 的 ``judged_lost``
    都经 :func:`_loss_sources_seat` 读它（票 11：同源）。帧私有，不进记录流。
    """

    facts: tuple[CharacterDelta, ...] = ()
    """**按角色（uid）、按区**的得失事实（票 06；缺省 ``()`` = 手工构造的载荷没有定格）。

    引擎在派发**之前**算一次（:func:`character_deltas`）。``hand_after`` 是窗口 #3 的
    "事件时点"手牌定格：派发环逐座位推进，座位 1 的钩子（【弘援】/【明哲】一类）可能把
    座位 2 的手牌**补回来**，"失去最后一张手牌"这个事实不能因此翻假。
    """

    @property
    def card_ids(self) -> tuple[int, ...]:
        """全部步骤涉及的实体牌 id（发生序、去重前——同一张牌在操作里只会出现一次）。"""
        return tuple(card_id for step in self.moves for card_id in step.card_ids)

    def by_uid(self, uid: int) -> CharacterDelta | None:
        """按**角色 ID** 取这一格事实（没有该角色 ⇒ ``None``）。"""
        for delta in self.facts:
            if int(delta.uid) == int(uid):
                return delta
        return None

    def uids(self) -> tuple[int, ...]:
        """本条操作涉及的全部角色（uid，升序）。"""
        return tuple(int(delta.uid) for delta in self.facts)

    @property
    def first(self) -> MoveStep | None:
        """首条移动（空操作 = ``None``；引擎不派发空操作，故实际恒非空）。"""
        return self.moves[0] if self.moves else None


def operation_steps(event: MoveEvent | None) -> tuple[MoveStep, ...]:
    """这次派发对应的**全部移动**（票 03：一次操作的全部步骤）。

    ``operation`` 缺省（直接构造的 ``MoveEvent``、票 03 之前的旧载荷）时退回"一条移动"，
    判据因此不必为"有没有操作载荷"分两支。
    """
    if event is None:
        return ()
    if event.operation is not None and event.operation.moves:
        return event.operation.moves
    return (
        MoveStep(
            cards=event.cards,
            from_zone=event.from_zone,
            to_zone=event.to_zone,
            reason=event.reason,
            owner=event.owner,
            actor=event.actor,
        ),
    )


@dataclass(frozen=True, slots=True)
class MoveEvent:
    """**一次 ``MOVE_AFTER`` 派发**（= 一次操作）的帧私有载荷（票 07 §要做什么 4 + 票 03）。

    下面的七要素是**首条移动**的兼容字段（单移动操作与票 07 逐字段相同），整条操作
    （全部移动 + 起因 + 操使者）在 :attr:`operation` 上。

    ``from_zone`` / ``to_zone`` 是 :class:`~sgs.state.ZoneRef`（区域坐标），
    ``owner`` = 这次移动的**归属角色**（判定牌 = 被判定者、弃置 / 使用 = 弃置者 / 使用者、
    摸牌 = 摸牌者），``actor`` = **操使者**（效果的执行人，可能不是归属者）。
    ``after_holder`` = **移动后的持有者座位**：``to_zone.seat`` 就是它（共享区为 ``None``）。
    ``to_top`` = 落点（票 02）：这次移动**在落点就写进牌堆顶**时为 ``True``（缺省 = 接在
    目标区尾部）。牌在钩子被派发**之前**就已经落在那里，故钩子读 ``state.deck`` 与读这个
    字段看到的是同一件事；其它目标区没有"顶"，恒为 ``False``。
    """

    cards: tuple[CardRef, ...]
    from_zone: ZoneRef
    to_zone: ZoneRef
    reason: MoveReason
    owner: int | None
    after_holder: int | None
    actor: int | None
    causer: int | None = None
    """**这次移动的发起人**（M6 票 08 的加法；缺省 ``None`` = 未声明）。

    与 ``actor`` 不是一回事：弃置类效果常把 ``actor`` 写成**牌的归属者**（【寒冰剑】的
    目标"弃置自己的牌"、界【刚烈】的"你弃置来源的一张牌"都这样），而"是不是**其他角色**
    弃置的"只有发起人说得清。引擎在"装备区 → 弃牌堆"的移动前把**当时正在跑的技能持有者**
    （没有技能时退回帧的 ``source``）填进来，供事件接缝判"其他角色"；移动后的常规
    ``MOVE_AFTER`` 载荷不带它（缺省 ``None``）。
    """
    to_top: bool = False
    """落点（票 02 的加法；缺省 ``False``）：这次移动是否把牌写进了牌堆**顶**。"""

    operation: MoveOperation | None = None
    """**这次派发对应的整个操作**（票 03 的加法；缺省 ``None`` = 直接构造的单条载荷）。

    引擎在 ``MOVE_AFTER`` 的载荷里恒填它：一次操作的全部移动 + 起因 + 操使者。上面的
    ``cards`` / ``from_zone`` / ``to_zone`` / ``reason`` / ``owner`` / ``after_holder``
    是**首条**移动的兼容字段（单移动操作 ⇒ 与票 07 逐字段相同），整条操作读这里。

    票 04 起 ``loses_card`` 按**操作末态**判失去，它读的就是 ``operation.moves``。
    """

    @property
    def card_ids(self) -> tuple[int, ...]:
        """本次移动的实体牌 id（"这批牌"的一切判定都读它）。"""
        return tuple(card.card_id for card in self.cards)


def move_event(frame: Any) -> MoveEvent | None:
    """当前帧上的移动载荷；不在 ``MOVE_AFTER`` 派发中时是 ``None``。"""
    return frame.data.get(MOVE_EVENT_KEY)


def lost_equipment_instances(
    state: GameState, event: MoveEvent | None
) -> tuple[SkillInstance, ...]:
    """**刚离开装备区**的实体装备，把它们自己的技能补成一次性的技能实例（M5-05a）。

    装备技能挂在装备牌上：``move_card`` 之后这张牌已不在装备区，
    :func:`~sgs.skills.resolve_instances` 因此看不见它——而"失去这张装备时回复 1 点"的
    【白银狮子】正需要在自己的**失去**上被派发。本函数按本次移动补出这些实例：

    - 只认 ``from_zone == EQUIP``（牌从装备区离开才算"失去装备"）；
    - 归属 = 失去它的座位（``from_zone.seat``），来源仍是那张**实体牌**
      （``source.card_id``，与载体解析同一份声明）；
    - 定义取 ``CATALOG["equip." + 牌名 id]`` —— 与 ``resolve_instances`` 同一个键规则，
      不写死任何牌名。没有装备技能的牌（或本来就没有钩子）自然不产出。

    这些实例**只在这一次派发里存在**（引擎不写 ``skill_state``，`prune_skill_state` 已经
    在搬牌后跑过），故不会在别处变成"幽灵装备"。
    """
    if event is None:
        return ()
    # 延迟导入 ``CATALOG``：它在 catalog 模块**末尾**才装配（本模块在那一行被 import），
    # 模块级取会在半初始化时撞上"没有 CATALOG"。
    from .catalog import CATALOG

    found: list[SkillInstance] = []
    # **整个操作**的每一步都要看（票 03）：跨区分组 / 顶替这类多步操作里，"失去装备"
    # 可能不是首条移动（顶替恰好是首条，但「手牌 + 装备」一次弃置的顺序不保证）——
    # 只读兼容字段会让装备自己的"失去装备时"钩子静默丢掉。
    for step in operation_steps(event):
        if step.from_zone.zone is not Zone.EQUIP:
            continue
        seat = step.from_zone.seat
        if seat is None:
            continue
        for card in step.cards:
            definition = CATALOG.get(f"equip.{card.type}")
            if definition is None:
                continue
            found.append(
                SkillInstance(
                    owner=seat,
                    skill_id=definition.skill_id,
                    source=SkillSource(SkillSourceKind.EQUIPMENT_CARD, card_id=card.card_id),
                    definition=definition,
                )
            )
    return tuple(found)


def _move_after_hooks(
    state: GameState, *, timing: Timing, event: MoveEvent | None
) -> Iterator[tuple[SkillInstance, Hook]]:
    """当前局面注册在 ``timing`` 上的全部钩子（``(实例, 钩子)`` 流；两条判据共用一份扫描）。"""
    for instance in (*resolve_instances(state), *lost_equipment_instances(state, event)):
        for hook in instance.definition.hooks:
            if hook.timing is timing:
                yield instance, hook


def move_after_providers(
    state: GameState, *, timing: Timing = Timing.MOVE_AFTER, event: MoveEvent | None = None
) -> bool:
    """**要不要落时机记录**：当前局面有没有 ``timing`` 上的**真效果**提供者。

    ``False`` ⇒ 一个时机事件都不发、一条时机记录都不落——无武将模式的记录流因此逐字节
    不变（M2 的 34 条基准不重录）。判据用 ``resolve_instances``（载体并集 ∪ 身份门控的
    唯一真源），故"武将牌上根本没有这个技能"的角色不会把守卫点亮。

    **纯表现段不算提供者**（skills-voice 票 02）：声明了
    :attr:`~sgs.skills.catalog.Hook.announce_only` 的钩子不改变任何结算，让它把这条惰性
    时机记录点亮（从而改掉 47 条金录像）是不可接受的。故惰性时机有**两个判据**：

    - 要不要**派发** ⇒ :func:`move_after_dispatchable`（真效果 ∪ 纯表现）；
    - 要不要**落时机记录** ⇒ 本函数（只认真效果）。

    两者分开时，``MOVE_AFTER`` 的纯表现段得到"有派发、零记录"——记录流一字不动。

    ``event``（M5-05a 的加法，缺省 ``None``）：**刚被失去的装备**也是提供者——它的实例
    已不在 ``resolve_instances`` 里（见 :func:`lost_equipment_instances`），但这一次移动
    仍要替它派发"失去装备时"的钩子（白银狮子）。标准 108 没有任何装备带 ``MOVE_AFTER``
    钩子，故这条加法对既有记录流零影响。
    """
    return any(
        not hook.announce_only
        for _instance, hook in _move_after_hooks(state, timing=timing, event=event)
    )


def move_after_dispatchable(
    state: GameState, *, timing: Timing = Timing.MOVE_AFTER, event: MoveEvent | None = None
) -> bool:
    """**要不要派发**：真效果提供者 ∪ 纯表现提供者（惰性时机的第一个判据）。

    与 :func:`move_after_providers` 同一次扫描、只差一位：``announce_only`` 的钩子也要跑
    （否则空城的"手牌变空"永远观察不到），但它**不点亮记录**。
    """
    return any(
        True for _instance, _hook in _move_after_hooks(state, timing=timing, event=event)
    )


def dispatch_move_after(host: Any, frame: Any) -> Control:
    """在当前帧上派发 ``MOVE_AFTER``（引擎的 ``move_in_frame`` 在 ``move_card`` 之后调它）。

    守卫在 ``Engine.move_in_frame`` 一侧已经判过，这里只做通用派发。返回值原样上抛：
    本族的钩子**可以**提问并挂起，由 :meth:`Engine._flush_pending_move` 的续跑帧接着跑。

    M5-05a 起**刚离开装备区的装备**也参与本次派发（:func:`lost_equipment_instances`）：
    它们是"这一次移动"的提供者，而不是当前状态里的装备。
    """
    return dispatch_timing(
        host,
        frame,
        Timing.MOVE_AFTER,
        extra_instances=lost_equipment_instances(host.state, move_event(frame)),
    )


# ---------------------------------------------------------------------------
# 界夏侯惇【清俭】（M6 票 08）：**别人的回合**获得牌 ⇒ 交给另一名角色 ⇒ 当前回合角色 +X
#
# §十九 L2042–L2045：
#
#     每回合限一次，当你于你的摸牌阶段外获得牌后，你可以展示任意张牌并将这些牌交给
#     一名其他角色，然后当前回合角色本回合的手牌上限 +X（X 为给出的牌包含的类别数）。
#
# 三段判据都不认牌名：
#
# - **获得** = 移到自己的手牌（来源不限：牌堆的摸牌也算，票 24 裁定 Q1 / 票 25 落地）；
# - **"于你的摸牌阶段外"** = 不是"当前回合是你 ∧ 阶段是摸牌"（在别人的回合里摸到牌
#   也算"你的摸牌阶段外"）；
# - **每回合限一次** = ``skill_state`` 的 :data:`~sgs.skills.catalog._TURN_USED` 位
#   （清俭在**任何人的**回合都可能触发，故不能复用"本出牌阶段"的阶段位）。
#
# 加式落在**当前回合角色**身上（不是清俭的持有者）——这是 D11 双轴的"跨座位"那一半；
# 作用对象是提交那一刻的 ``state.turn_seat``，此后不重定向（`06`（§5「程序化约定与偏离一手」） 登记了"中途阵亡"的
# 裁定），增量记在 :attr:`~sgs.state.Player.hand_limit_bonus`、回合末过期。
# ---------------------------------------------------------------------------

JIE_QINGJIAN = "hero.jie_xiahoudun.qingjian"
"""界夏侯惇【清俭】的全限定技能 id（§十九 L2042–L2045）。"""

_QINGJIAN_BONUS_KEY = "qingjian_bonus"
"""帧私有：+X 与"本回合已用"位已经落过（搬牌挂起后的续跑不重复加）。"""

_QINGJIAN_GIVEN_KEY = "qingjian_given"
"""帧私有：那批牌已经交出去（重入不重搬）。"""

_QINGJIAN_REVEALED_KEY = "qingjian_revealed"
"""帧私有：那批牌已经展示过（重入不重复落 ``card_reveal``）。"""

_QINGJIAN_GROUPS_KEY = "qingjian_groups"
"""帧私有：选中的牌按**来源区域**分组后的 ``[(zone, (card_id, ...)), ...]``。

``move_card`` 一次只能有一个来源区（手牌 / 装备区各一批）；分组也在帧内定格，
重入不重算。
"""

_QINGJIAN_MOVED_KEY = "qingjian_moved"
"""帧私有：已搬完的来源组数（搬牌内联挂起后据此续搬，不重搬已完成的组）。"""


def _other_alive_seats(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """【清俭】"交给一名**其他**角色"的目标池：除持有者外的存活座位（座位序）。

    签名与 :data:`~sgs.skills.flow.SeatPool` 对齐（``chosen`` 对单选无意义）。
    """
    del frame, chosen
    return tuple(p.seat for p in state.players if p.alive and p.seat != owner)


def gained_cards(event: MoveEvent | None, seat: int) -> tuple[CardRef, ...]:
    """这条操作里 ``seat`` **获得的牌**（票 24 的唯一判据；票 04 起读整条操作）。

    仅一句：**进入了自己的手牌区**（来源不限）。别人的手牌 / 装备区 / 判定区、处理区、
    弃牌堆、牌堆、武将牌上的牌，进手牌都算；**进装备区不算获得**（Q3：置入装备区是"置入"）。
    多步操作里"后面的步骤获得"也算（票 03 的过渡态：只读首条会漏）。

    **来源不限**：牌堆（摸牌）也算——用户在票 24 裁定 Q1"摸牌也算获得"，票 25 把嵌套
    挂起改成栈之后落地，故【清俭】吃【重铸】/【无中生有】/【连营】的摸牌。
    """
    found: list[CardRef] = []
    seen: set[int] = set()
    for step in operation_steps(event):
        if step.to_zone.zone is not Zone.HAND or step.to_zone.seat != seat:
            continue
        for card in step.cards:
            if card.card_id in seen:
                continue
            seen.add(card.card_id)
            found.append(card)
    return tuple(found)


def gains_card(event: MoveEvent | None, seat: int) -> bool:
    """这条操作对 ``seat`` 算不算**获得牌**（布尔版；判据见 :func:`gained_cards`）。"""
    return bool(gained_cards(event, seat))


def _loss_sources(
    event: MoveEvent | None, seat: int
) -> tuple[tuple[CardRef, MoveStep], ...]:
    """这条操作对 ``seat`` 构成的每一次「失去」（见 :func:`_loss_sources_seat`）。"""
    operation = event.operation if event is not None else None
    used_card_id = operation.used_card_id if operation is not None else None
    return _loss_sources_seat(operation_steps(event), seat, used_card_id=used_card_id)


def _loss_sources_seat(
    steps: tuple[MoveStep, ...], seat: int, *, used_card_id: int | None = None
) -> tuple[tuple[CardRef, MoveStep], ...]:
    """这条操作对 ``seat`` 构成的每一次「失去」：``(牌, 它离开手牌 / 装备区的那一步)``。

    **判据 = 操作末态**（spec D4；shan-shenzhaoyun 票 04）。一张牌算失去，当且仅当：

    ① 它在这条操作里的**来源步骤**是从 ``seat`` 的**手牌区 / 装备区**离开——判定区、
       武将牌上、处理区的判定牌离开不算（Q4 / Q5），别人的牌也不算；
    ② 操作结束时它**不在** ``seat`` 的手牌区 / 装备区。末态 = **含这张牌的最后一步**的
       ``to_zone``：同一张牌在一条操作里可以出现两次（顶替的新装备是「手牌 → 处理区 →
       装备区」），取最后一步才是"操作结束后它在哪"。

    本函数不读 :func:`~sgs.effects.locate`：派发发生在整条操作**全部落地之后**，每一步的
    ``to_zone`` 就是那一刻的落点，故"最后一步的去向"与"此刻 locate"是同一件事；这也是
    ``loses_card`` 能保持 ``(event, seat)`` 签名（不额外要 ``GameState``）的原因。

    返回的步骤用于按来源区分类（【枭姬】数装备张数、界【连营】数手牌张数、【弘援】② 数
    一次失去的总张数）。
    """
    if not steps:
        return ()
    found: list[tuple[CardRef, MoveStep]] = []
    seen: set[int] = set()
    for step in steps:
        if step.from_zone.seat != seat:
            continue
        if step.from_zone.zone is not Zone.HAND and step.from_zone.zone is not Zone.EQUIP:
            continue
        for card in step.cards:
            if card.card_id in seen:
                continue
            # ① 目的地仍是**自己**的手牌区 / 装备区 ⇒ 不算（上装备、装备收回手牌、区内重排）。
            if step.to_zone.seat == seat and step.to_zone.zone in (
                Zone.HAND,
                Zone.EQUIP,
            ):
                continue
            # ② **使用装备牌**：手牌 → 处理区 → 自己的装备区。牌**离手那一刻**就该判"算不算
            # 失去"，而"不算"的判据读**落点声明**（`CardBehavior.final_zone`），不是等操作
            # 末态（2026-12-19 用户裁定：操作末态是当年上装备还借道处理区时打的补丁，
            # 结构补全后废弃）。
            if (
                step.reason is MoveReason.USE
                and used_card_id == card.card_id
                and _lands_in_own_equip(card)
            ):
                seen.add(card.card_id)
                continue
            seen.add(card.card_id)
            found.append((card, step))
    return tuple(found)


def _lands_in_own_equip(card: CardRef) -> bool:
    """这张牌**用完之后**的落点是不是"使用者的装备区"（`final_zone = EQUIP` 的牌）。

    只服务「使用装备牌不算失去」这一条：读的是行为表的**声明**（结构事实），不是牌名 /
    牌类别的特判。
    """
    return behavior_for(card).final_zone is FinalZone.EQUIP


def lost_cards(
    event: MoveEvent | None, seat: int, *, zone: Zone | None = None
) -> tuple[CardRef, ...]:
    """这条操作结束后 ``seat`` **失去的牌**（每张一次；``zone`` 可收窄到某个来源区）。

    判据逐字见 :func:`_loss_sources`。``zone`` 是**来源侧**的过滤：【枭姬】要
    ``Zone.EQUIP``（失去装备区里的一张）、界【连营】要 ``Zone.HAND``。
    """
    return tuple(
        card
        for card, step in _loss_sources(event, seat)
        if zone is None or step.from_zone.zone is zone
    )


def loses_card(event: MoveEvent | None, seat: int) -> bool:
    """这条操作对 ``seat`` 算不算有**失去牌**（票 24 的唯一判据；**2026-12-19 起读路径**）。

    **判据 = 路径**（用户 2026-12-19 裁定：`操作末态` 那版是"上装备还借道处理区"时期打的
    补丁，结构补全后废弃）：牌从 ``seat`` 的手牌区 / 装备区**离开**、且那一步的目的地不是
    ``seat`` 自己的手牌区 / 装备区 ⇒ 算失去。故：

    - 手牌 → **自己的**装备区（上装备）、装备区 → **自己的**手牌、自己区内的重排
      **都不算**（目的地仍在自己这两区）；
    - **使用装备牌**（手牌 → 处理区 → 自己的装备区）**不算**——判据读**落点声明**
      （``CardBehavior.final_zone = EQUIP``，:func:`_lands_in_own_equip`），**不**等操作末态；
      这正是旧版补丁要解决的那一条，现在由结构事实回答；
    - 手牌 / 装备区 → 处理区 / 弃牌堆 / 牌堆 / 判定区 / 武将牌上 / **别人的**手牌或
      装备区，**照算**（「交给别人的手牌也算失去」Q2 的既有裁定；**使用 / 打出非装备牌**
      同样算——牌离手的那一刻就成立，这是【明哲】/【连营】/【屯田】一类的时点）；
    - 判定区、武将牌上、处理区的判定牌离开不算（Q4 / Q5，来源侧不变）。

    **一张牌一次**：:func:`_loss_sources_seat` 按牌去重，故跨区的两张是"一次性失去 2 张"。

    账本：`开发文档/06` §5.53 的**判据版**由本条取代（派发时点 = 牌离手那一刻，
    `use_choose_target` 里 `end_operation`；不再等整条使用链结算完）。
    """
    return bool(lost_cards(event, seat))


def hand_loss_cards(event: MoveEvent | None, seat: int) -> tuple[CardRef, ...]:
    """这条操作里从 ``seat`` 的**手牌区**离开的牌（票 11 的 hand-loss；每张一次）。

    与 :func:`lost_cards` / :func:`loses_card` 是**两个读法**，不能互相顶替：

    - **hand-loss**（本函数）= 牌在这条操作里**离开过** ``seat`` 的手牌区，去向不限
      （弃牌堆 / 别人的区 / 处理区 / 自己的装备区 / 武将牌上 / 牌堆都算），也不看
      :class:`~sgs.state.MoveReason`；只排除**手牌 → 同一人的手牌**（区内重排）。
      使用装备牌（手牌 → 处理区 → 自己的装备区）因此**算**。
    - **失去牌**（``loses_card``）= 2026-12-08 的专有规则「牌真正离开自己的手牌 / 装备区」，
      上装备、使用装备牌都**不算**；润微 / 明哲 / 屯田 / 弘援 读那一格，**不随本函数改**。

    「失去**最后一张**手牌」类技能（标 / 界【连营】、【空城】公告、武翊④、凶变②）读本函数
    ∧ :func:`hand_count_after` 为 0；比 ``loses_card`` 宽出来的那一格正是「使用最后一张装备牌」。
    同一张牌在一条操作里可以出现多次（使用装备牌：手牌 → 处理区 → 装备区），按牌去重。
    """
    found: list[CardRef] = []
    seen: set[int] = set()
    for step in operation_steps(event):
        if step.from_zone.seat != seat or step.from_zone.zone is not Zone.HAND:
            continue
        if step.to_zone.seat == seat and step.to_zone.zone is Zone.HAND:
            continue
        for card in step.cards:
            if card.card_id in seen:
                continue
            seen.add(card.card_id)
            found.append(card)
    return tuple(found)


def hand_loss(event: MoveEvent | None, seat: int) -> bool:
    """这条操作对 ``seat`` 算不算**失去手牌**（布尔版；判据见 :func:`hand_loss_cards`）。"""
    return bool(hand_loss_cards(event, seat))


def hand_count_after(event: MoveEvent | None, uid: int) -> int | None:
    """这条操作**末态**时该角色（**uid**）的手牌数；``None`` = 事件没带定格（手工载荷）。

    "失去最后一张手牌"（【连营】/【空城】一类）是**事件时点**的事实，判据必须读它而不是
    读活状态：派发环逐座位推进，前一个座位的钩子可以插入结算，把后一个座位的手牌补回来
    （【弘援】/【明哲】），活状态那时已经不是"失去瞬间"了。

    定格由 ``Engine._operation_event`` 在派发前一次算好（``MoveOperation.facts`` 的
    ``hand_after``，票 06 起按 **uid** 归位，与事件事实同一份）；缺省载荷返回 ``None``，
    调用方回落到 :attr:`GameState` 的活状态。
    """
    operation = getattr(event, "operation", None)
    if operation is None:
        return None
    delta = operation.by_uid(int(uid))
    if delta is None:
        return None
    return delta.hand_after


def _qingjian_condition(host: Any, frame: Any) -> bool:
    """触发条件：**获得牌后**、不在自己的摸牌阶段、且本回合还没用过。

    持有者读 :data:`~sgs.skills.catalog.MATCH_OWNER_KEY`（条件求值期由派发环写）；
    获得判据读本次移动的载荷（:func:`move_event`）。不成立就连"是否发动"都不问。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    if not gains_card(move_event(frame), owner):
        return False
    state = host.state
    if state.turn_seat == owner and state.phase is Phase.DRAW:
        return False
    return not skill_used_this_turn(state, owner, JIE_QINGJIAN)


def _qingjian_effect(host: Any, frame: Any, answers: Any) -> Any:
    """提交点：展示并交出选中的牌，然后给**当前回合角色** +X（X = 类别数）。

    交出那一步可能内联派发"失去牌后"并挂起（接收者若也有"失去牌后"类技能），故
    "已经给过 / 已经加过"各一个帧私有游标：续跑既不重搬也不重复加。类别数读数据层
    的 :func:`~sgs.data.card_category`（基本 / 锦囊 / 装备三档），不抄牌名清单。
    """
    owner = frame.data["skill_owner"]
    cards = tuple(int(card_id) for card_id in answers["card"])
    target = int(answers["seat"][0])
    state = host.state
    if not frame.data.get(_QINGJIAN_REVEALED_KEY):
        frame.data[_QINGJIAN_REVEALED_KEY] = True
        # 牌面是「展示任意张牌」、没写"依次展示" ⇒ 这批**一次全展示**（一批一条 `show`；
        # 手牌 + 装备混选时按区分组）。
        host.reveal_cards(frame, owner, state.refs(cards))
    if not frame.data.get(_QINGJIAN_GIVEN_KEY):
        groups = frame.data.get(_QINGJIAN_GROUPS_KEY)
        if groups is None:
            buckets: dict[Zone, list[int]] = {}
            for card_id in cards:
                buckets.setdefault(locate(state, card_id).zone, []).append(card_id)
            groups = tuple((zone, tuple(ids)) for zone, ids in buckets.items())
            frame.data[_QINGJIAN_GROUPS_KEY] = groups
        moved = int(frame.data.get(_QINGJIAN_MOVED_KEY, 0))
        while moved < len(groups):
            _zone, card_ids = groups[moved]
            control = host.move_in_frame(
                frame,
                state.refs(card_ids),
                to_zone=ZoneRef(Zone.HAND, target),
                reason=MoveReason.PUT,
                owner=target,
                actor=owner,
            )
            if control == "stay":
                return "stay"
            moved += 1
            frame.data[_QINGJIAN_MOVED_KEY] = moved
        frame.data[_QINGJIAN_GIVEN_KEY] = True
    if not frame.data.get(_QINGJIAN_BONUS_KEY):
        frame.data[_QINGJIAN_BONUS_KEY] = True
        state = host.state
        categories = {
            card_category(state.pack_id, state.card(card_id).type) for card_id in cards
        }
        if state.turn_seat is not None:
            host.add_hand_limit_bonus(state.turn_seat, len(categories))
        mark_skill_used_this_turn(state, owner, JIE_QINGJIAN)
    return None


QINGJIAN_FLOW = SkillFlow(
    name="qingjian",
    steps=(
        # 「展示任意张牌」：牌前没写区域 ⇒ 默认手牌 + 装备区（至少 1 张；"给空"不是成本）。
        PickCards(zones=(Zone.HAND, Zone.EQUIP), lo=1, hi=None, key="card"),
        # 「交给一名其他角色」：不能给自己。
        PickSeats(lo=1, hi=1, pool=_other_alive_seats, key="seat"),
    ),
    effect=_qingjian_effect,
)
"""【清俭】的两步流水线：展示任意手牌 / 装备 → 交给一名其他角色 → 当前回合角色 +X。"""


# ---------------------------------------------------------------------------
# 逐技能落位（票 07 §要做什么 6 的表）
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MoveAfterSkill(HeroSkillDecl):
    """D 族一条技能的**声明**：触发条件 + 摸牌数 + 执行路径（票 07 §要做什么 6 一行）。

    ``flow``（W6-01）：零步技能的 ``SkillFlow``（``steps=()``），与
    :class:`~sgs.skills.damage_after.DamageAfterSkill` 的字段同形；旧回调
    :meth:`handle` 保留并由 flow 的 ``effect`` 原样转调。

    ``trigger_count``（票 23 的加法，缺省 ``None`` = 一次移动至多触发一次）是**逐张触发**的
    判据：牌面写"失去装备区里的**一张**牌"时，一次搬一**批**牌要按张数各触发一次
    （【枭姬】，D-8 官方明确）；写"失去**最后的手牌**"时问的是"这次移动"这一个事实
    （【连营】/界【连营】），故两条技能**不能共用**一个布尔判据。
    """

    draws: int
    trigger: Any
    flow: Any = None
    trigger_count: Any = None

    def activation_count(self, state: GameState, move: MoveEvent, owner: int | None) -> int:
        """这次移动对这条技能成立**几次**：``trigger`` 是**唯一闸门**，``trigger_count`` 只定次数。

        **闸门只许有一道**（2026-12-16 收口）：旧实现写成
        ``trigger_count is None ? trigger(...) : trigger_count(...)`` —— 声明了逐张计数就
        **完全不读** ``trigger``，于是"计数函数里漏复述一条条件"会静默放行（SP诸葛瑾【明哲】
        的「回合外」就是这样丢的：计数复述了红色与原因、漏了自己的回合）。现在先过
        ``trigger``，再取次数；``trigger_count`` 缺省时次数 = 1。
        """
        if owner is None:
            return 0
        if not self.trigger(state, move, owner):
            return 0
        if self.trigger_count is None:
            return 1
        return int(self.trigger_count(state, move, owner))

    def fires(self, state: GameState, move: MoveEvent, owner: int | None) -> bool:
        """本次移动对这条技能（持有者 ``owner``）算不算"失去"（只看区域与**移动后**的持有）。"""
        return self.activation_count(state, move, owner) > 0

    def condition(self, host: Any, frame: Any) -> bool:
        """钩子触发条件（``Hook.condition``）：不成立就连"是否发动"询问都不发。

        条件读写 :func:`move_event` 给出的本次移动载荷——没有载荷（不在``MOVE_AFTER``
        派发中）即不成立；**持有者**读 :data:`~sgs.skills.catalog.MATCH_OWNER_KEY`
        （条件求值期由派发器写，票 14 §2）——``skill_owner`` 要到回调前才写。
        """
        move = move_event(frame)
        if move is None:
            return False
        return self.fires(host.state, move, frame.data.get(MATCH_OWNER_KEY))

    def handle(self, host: Any, frame: Any) -> Any:
        """钩子回调：条件成立则摸 ``draws`` 张（短摸 ⇒ 平局，与摸牌阶段同口径）。

        **逐张触发的技能**（``trigger_count`` 非空，目前只有【枭姬】）在这里补齐"至多 X 次"：
        派发环已经问过第 1 张的"是否发动"，其余每张各再问一次（``optional`` 的
        ``SELECT_OPTION``，答放弃即停 = "至多"）。游标 ``<skill id>:act:<这批牌>`` 记**已经
        摸过几次**，且**在摸牌之前**前进——摸牌可能内联派发别的"失去牌后"并挂起，续跑据此
        既不重问、也不重摸；按"这批牌"分桶则让同一帧的两次独立失去互不干扰。
        """
        owner = frame.data["skill_owner"]
        move = move_event(frame)
        # **正在跑的是哪一条实例**（标 / 界各一份声明、共用同一条流水线）：``self`` 是
        # 流水线绑定的那条声明（界【枭姬】复用的是标版的 flow ⇒ ``self`` 恒为标版），
        # 故询问标识与游标都必须读派发环写下的"这一次是谁在跑"，否则界版的"再来一次"
        # 会记成标版的询问、两个武将还共用一个游标。
        skill_id = str(frame.data.get(RUNNING_SKILL_KEY) or self.skill_id)
        total = (
            1
            if self.trigger_count is None
            else self.activation_count(host.state, move, owner)
        )
        # 游标**按这批牌**分桶，不按帧（票 23 评审）：同一帧里可以有多次移动（【顶替】的
        # 先旧后新、【寒冰剑】逐张弃两张），每次都是一个独立的时机实例。只按技能 id 分桶
        # 会让第二次移动读到第一次的游标（`done >= total`）而**静默不摸**。同一批牌不可能
        # 离开装备区两次，故"这批牌的 id"就是这次时机的唯一键；挂起续跑读的是同一个
        # ``MoveEvent``，键不变、缓存照旧命中。
        key = (
            f"{skill_id}:act:"
            f"{','.join(str(card_id) for card_id in (move.card_ids if move else ()))}"
        )
        done = int(frame.data.get(key, 0))
        while done < total:
            if done:
                # 第 2 张起：每一张都是一次**独立**的"是否发动"（官方：至多发动 X 次）。
                answer = host.ask_option(
                    frame,
                    owner,
                    Timing.MOVE_AFTER,
                    skill_id=f"{skill_id}:again:{done}",
                    options=(_AGAIN_OPTION,),
                    optional=True,
                )
                if host.suspended(answer):
                    return "stay"
                if isinstance(answer, Pass):
                    break
            frame.data[key] = done + 1
            # 摸牌也算「获得牌」（票 24 的 Q1）：摸出来的牌可能触发别人的【清俭】并挂起
            # （票 25 的嵌套挂起）。挂起时**原样上抛**——游标已在摸牌之前前进，续跑从
            # 下一张接着摸；吞掉 ``"stay"`` 会让下一张的摸牌在待答询问之上再发一问。
            if host.draw_for_hand(frame, owner, self.draws) == "stay":
                return "stay"
            done += 1
        return None


def _emptied_hand(state: GameState, move: MoveEvent, owner: int) -> bool:
    """陆逊【连营】的触发条件（票 07 §要做什么 6 的表，第一行；票 04 起读整条操作）。

    这条操作里有**从 ``owner`` 的手牌区失去**的牌（:func:`hand_loss`：牌离开手牌区即算，
    含使用最后一张装备牌；只排除手牌 → 同一人手牌的区内重排）∧ **操作结束后**
    ``hand`` 为空。判定读操作末态：全部移动已经在派发之前跑完，故"手牌为空"就是操作末态。

    "末态"取**派发前定格**的那一份（:func:`hand_count_after`，票 04 的补正）：同一个派发里
    前一个座位的钩子可能插入结算、把这张手牌补回来，而"失去最后一张手牌"是**事件时点**
    的事实，不随之后的结算翻案（用户 2026-12-12 的【缔盟】报障）。缺省载荷（没有定格）
    才回落活状态。

    **只认技能持有者本人**（票 14 §2）：来源座位取 ``step.from_zone.seat``（"归属"
    ``owner`` 在【顺手牵羊】一类里写的是**拿走牌的人**），它必须等于 ``owner``——否则别人
    掉光手牌会把陆逊的【连营】点亮。
    """
    if not hand_loss(move, owner):
        return False
    frozen = hand_count_after(move, state.uid_of(owner))
    if frozen is not None:
        return frozen == 0
    return not state.player(owner).hand


def _lost_equipment(state: GameState, move: MoveEvent, owner: int) -> bool:
    """孙尚香【枭姬】的触发条件（票 07 §要做什么 6 的表，第二行；票 04 起读整条操作）。

    只看**来源区** ``EQUIP``：与去向、与 :class:`~sgs.state.MoveReason` 都无关——弃置 /
    被【顺手牵羊】拿走 / **顶替**（同槽先旧后新的旧装备那条移动）都算失去；而走向仍在自己
    的装备区（操作末态没离开）不算。"装备从牌堆进入装备区"的来源不是装备区，天然不触发。

    **只认技能持有者本人**（票 14 §2）：``step.from_zone.seat == owner``（同【连营】，
    不用"归属" ``step.owner``——拆 / 顺写的是操使者）。

    逐张触发的**次数**见 :func:`_lost_equipment_count`；本函数是它的布尔版，两者共用
    同一份 :func:`lost_cards`。
    """
    del state
    return bool(lost_cards(move, owner, zone=Zone.EQUIP))


def _lost_equipment_count(state: GameState, move: MoveEvent, owner: int) -> int:
    """【枭姬】这次操作触发**几次** = 从**自己的装备区**失去的**张数**（D-8，官方明确）。

    牌面是"当你失去装备区里的**一张**牌后"⇒ 逐张触发；一次弃置 / 一次【寒冰剑】都只搬
    **一批**牌，而票 04 起一批还可能跨区（手牌 + 装备区）——次数 = 这条操作里**从装备区
    失去的牌数**（不是首条移动的 ``len(cards)``）。《官方规则集》「依次」条的原文举例就是
    「装备区里有 X 张牌的主公孙尚香……一次性弃置所有的牌，然后至多可以发动 X 次【枭姬】
    摸 2X 张牌」。

    反面对照：陆逊【连营】问的是"失去**最后的手牌**"这**一个**事实（D-9：一次失去只触发
    一次），故它用布尔判据 :func:`_emptied_hand`，不走本函数——同一批移动对两条技能是
    "N 次"与"1 次"的差别，这正是 :attr:`MoveAfterSkill.trigger_count` 存在的理由。
    """
    return len(lost_cards(move, owner, zone=Zone.EQUIP))


# W6-01 / W6-07：零步流水线的 effect 由 :func:`sgs.skills.flow.zero_step_effect` 生成，
# 只把旧回调 :meth:`MoveAfterSkill.handle` 包一层。**晚绑定**是必须的：``_LIANYING`` /
# ``_XIAOJI`` 又要引用这两条流水线（``flow=…``），故绑定方法只能在它们定义**之后**取。
def _lianying_delegate(host: Any, frame: Any) -> None:
    """【连营】的旧回调（``_LIANYING`` 在下方定义 ⇒ 取绑定方法要晚一步）。"""
    return _LIANYING.handle(host, frame)


def _xiaoji_delegate(host: Any, frame: Any) -> None:
    """【枭姬】的旧回调（同 :func:`_lianying_delegate`）。"""
    return _XIAOJI.handle(host, frame)


LIANYING_FLOW = SkillFlow(name="lianying", steps=(), effect=zero_step_effect(_lianying_delegate))
"""【连营】的零步流水线（W6-01）：[是否发动] → 摸一张牌（无步骤）。

必须是**模块级具名常量**：``tests/test_ask_points.py`` 只发现模块级 ``SkillFlow`` 实例，
并拒绝"注册了但不在模块里"的 flow（先例 :data:`~sgs.skills.damage_after.FANKUI_FLOW`）。
"""

XIAOJI_FLOW = SkillFlow(name="xiaoji", steps=(), effect=zero_step_effect(_xiaoji_delegate))
"""【枭姬】的零步流水线（W6-01）：[是否发动] → 摸两张牌（无步骤）。"""


_LIANYING = MoveAfterSkill(
    # 陆逊【连营】：当你失去最后的手牌时，你可以摸一张牌（规则 1030）。
    hero_id="luxun",
    short_id="lianying",
    draws=1,
    trigger=_emptied_hand,
    flow=LIANYING_FLOW,
)
_XIAOJI = MoveAfterSkill(
    # 孙尚香【枭姬】：当你失去装备区里的一张牌后，你可以摸两张牌（规则 1054）。
    # **逐张触发**：一次失去两张 ⇒ 至多发动两次（票 23 按 D-8 的官方「依次」条落
    # ``trigger_count``；旧实现把"一次移动"当成"一次失去"，只触发一次）。
    hero_id="sunshangxiang",
    short_id="xiaoji",
    draws=2,
    trigger=_lost_equipment,
    flow=XIAOJI_FLOW,
    trigger_count=_lost_equipment_count,
)
_JIE_XIAOJI = MoveAfterSkill(
    # 界孙尚香【枭姬】（M6 票 17）：§十九 L2193 与标准版**逐字相同** ⇒ 同一个触发谓词、
    # 同一条零步流水线（界版只是另一个武将 id；"失去装备区里的一张牌"的判据只有一份）。
    hero_id="jie_sunshangxiang",
    short_id="xiaoji",
    draws=2,
    trigger=_lost_equipment,
    flow=XIAOJI_FLOW,
    trigger_count=_lost_equipment_count,
)

_SUNSHANGXIANG_SP_XIAOJI = MoveAfterSkill(
    # SP孙尚香 ☆【枭姬】（sp1-sunshangxiang-maliang 票 02）：与标准 / 界【枭姬】**同一份牌面、
    # 同一个回调**（第三条同形声明；☆ = 由【返乡】`grant_skill` 获得）。
    hero_id="sunshangxiang_sp",
    short_id="xiaoji",
    draws=2,
    trigger=_lost_equipment,
    flow=XIAOJI_FLOW,
    trigger_count=_lost_equipment_count,
)


# ---------------------------------------------------------------------------
# SP武将组1·诸葛瑾【明哲】（zhugejin-sp-mou 票 01；用户 2026-12-05 签 Q3 / Q4）
#
#     当你于回合外因使用、打出或弃置而失去一张红色牌时，你可以摸一张牌。
#
# 三条判据（每条一个 `文件:行` 依据，账本行由本期提案）：
#
# - **失去** = :func:`loses_card`（2026-12-08 专有规则：牌真正离开自己的手牌 / 装备区才算；
#   **使用装备牌**不算（真正的落点是自己装备区）⇒ 红色装备**当装备上**不再触发【明哲】，
#   而使用 / 打出的红色**非装备牌**照旧触发）；
# - **原因** = 使用 / 打出（本引擎同为 ``USE``）+ **弃置**（判据 = :func:`discard_loss`：
#   直接弃置走 ``DISCARD``、【过河拆桥】一类"别人动手弃置你的牌"走 ``LOSE`` 且带操使者）；
#   重铸 / 拼点 / **顶替** / 置入 / 摸牌 / 判定一律不算（用户 2026-12-05 Q4；同日实机报障
#   「过河拆桥拆掉了闪却不触发」⇒ 弃置判据补上 LOSE 那一档）；
# - **回合外** = 这次失去牌**不发生在自己的回合里**（用户 Q3 的措辞：持有者失去牌时
#   "如果是其回合外"才成立）；
# - **逐张**：「一张红色牌」有限定词 ⇒ 一次失去两张红牌触发两次（默认读法（三））。
# ---------------------------------------------------------------------------

MINGZHE = hero_skill_id("zhugejin", "mingzhe")
"""SP诸葛瑾【明哲】的全限定技能 id。"""


def _discard_step(step: MoveStep) -> bool:
    """这一步移动算不算**弃置**（判据分两档，见 :func:`discard_loss`）。"""
    if step.reason is MoveReason.DISCARD:
        return True
    # ``LOSE`` + 落点弃牌堆 + **有操使者** = 【过河拆桥】这类"别人动手"的弃置。
    return (
        step.reason is MoveReason.LOSE
        and step.to_zone.zone is Zone.DISCARD
        and step.actor is not None
    )


def discard_loss(move: MoveEvent | None) -> bool:
    """这条操作里有没有**弃置**形态的失去步骤（用户 2026-12-05：「被弃置也是弃置」）。

    判据分两档，因为引擎里"弃置"落在**两个** ``MoveReason`` 上：

    - ``DISCARD``——**直接弃置**（弃牌阶段的弃牌、【寒冰剑】弃其两张、【刚烈】自己弃
      两张、【峻刑】弃其手牌……所有效果型弃置都走这一档）；
    - ``LOSE`` + **落点弃牌堆** + **有操使者**——**【过河拆桥】这类"别人动手"的弃置**：
      它在 ``effects/ops._move_lost_cards`` 里搬牌（``owner = actor = 锦囊使用者``）。

    **不算**的 ``LOSE``：① **顶替**（旧装备进弃牌堆，`game.move_used_card_to_equip_zone`
    搬牌时**不给** ``actor``）；② **【顺手牵羊】/ 借刀交武器**（落点是别人的手牌，不是
    弃牌堆）；③ 判定区 → 处理区、改判替换（区域不对，``loses_card`` 已经先挡掉）。
    重铸 / 拼点各有独立 ``MoveReason``，天然不算。

    票 04 起读**整条操作**（票 03 的过渡态：多步操作里弃置组不在首条就会漏）。
    """
    return any(_discard_step(step) for step in operation_steps(move))


def _mingzhe_red(state: GameState, card: CardRef) -> bool:
    """这张牌是不是红色（实体牌的 ``color``；纯虚拟牌没有实体面，调用方拿不到它）。"""
    face = state.card(card.card_id)
    return face.color is Color.RED


def _mingzhe_outside_own_turn(state: GameState, owner: int) -> bool:
    """「于回合外」= 这次失去牌**不发生在自己的回合里**（用户 2026-12-05 Q3）。

    2026-12-16 用户复核：旧实现把这条闸写在 ``trigger`` 上，而「一张 / 1 点」的**逐张**
    计数走的是 ``trigger_count``（:class:`MoveAfterSkill.activation_count` 在有
    ``trigger_count`` 时**不读** ``trigger``）⇒ 回合内也触发。现在三条腿共用这一句判据。
    """
    return state.turn_seat is None or int(state.turn_seat) != int(owner)


def _mingzhe_used_cards(
    state: GameState, frame: Any, owner: int
) -> tuple[CardRef, ...]:
    """**使用 / 打出**那一支：这次动作里"因使用、打出而失去"的红色实体牌。

    「进入处理区」就是失去的时点 —— 用户 2026-12-16 报障：旧实现挂在 ``MOVE_AFTER`` 上，
    要等**整次结算跑完**才问（`use_choose_target` 开操作、`use_after_end` 才关）。现在挂
    ``USE_ON_USE`` / ``PLAY_ON_PLAY``：这两个时机在牌**已经进处理区、还没指定目标**那一刻
    派发（``USE_STEPS`` 的第 2 步 / ``PLAY_STEPS`` 的第 2 步）。

    判据三条：

    1. **来源牌**里有红色实体牌（转化按 ``virtual_sources`` 逐张；纯虚拟牌没有实体面 ⇒
       一张都不算）；
    2. 只认**从手牌出去**的（``from_hand`` 帧戳）：牌堆顶 / 借来的手牌不算"失去"；
    3. **使用装备牌也算**（用户 2026-12-16 口径）：它的末态仍在自己装备区 ⇒ 按"离开手牌"
       （路径）判。这正是【明哲】与【尚俭】的分野——后者数**失去的张数**，走末态判据。
    """
    if not frame.data.get("from_hand"):
        return ()
    card = frame.data.get("card")
    if card is None:
        return ()
    sources = tuple(
        int(card_id) for card_id in (getattr(card, "virtual_sources", ()) or ())
    )
    ids = sources or (() if card.is_virtual else (int(card.card_id),))
    out: list[CardRef] = []
    for card_id in ids:
        face = state.card(card_id)
        if face.color is Color.RED:
            out.append(face)
    return tuple(out)


def _mingzhe_discard_losses(
    state: GameState, move: MoveEvent, owner: int
) -> tuple[CardRef, ...]:
    """**弃置**那一支：这条操作里因**弃置**而失去的红色牌。

    判据 = :func:`_discard_step`（``DISCARD`` 或「``LOSE`` + 落点弃牌堆 + 有操使者」）——
    重铸 / 拼点 / **顶替** / 置入 / 摸牌 / 判定一律不算（用户 2026-12-05 Q4）。顶替掉下来的
    旧装备那条 ``LOSE`` **没有操使者**，故一支都不算（2026-12-16 用户口径：「用古锭刀（黑）
    去顶替」不触发，也不该被旧装备顶出来一次）。
    """
    return tuple(
        card
        for card, step in _loss_sources(move, owner)
        if _discard_step(step) and _mingzhe_red(state, card)
    )


def _mingzhe_use_condition(host: Any, frame: Frame) -> bool:
    """``USE_ON_USE`` 的闸门：**我的**使用 ∧ 回合外 ∧ 这次用掉的来源牌里有红色实体牌。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    seat = int(owner)
    if not _mingzhe_outside_own_turn(host.state, seat):
        return False
    return bool(_mingzhe_used_cards(host.state, frame, seat))


def _mingzhe_play_condition(host: Any, frame: Frame) -> bool:
    """``PLAY_ON_PLAY`` 的闸门：与使用那一支**同一句话**（打出同属「因使用、打出而失去」）。"""
    return _mingzhe_use_condition(host, frame)


def _mingzhe_discard_condition(host: Any, frame: Frame) -> bool:
    """``MOVE_AFTER`` 的闸门：这次操作里有**弃置**形态的红色失去 ∧ 回合外。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    move = move_event(frame)
    if move is None:
        return False
    seat = int(owner)
    if not _mingzhe_outside_own_turn(host.state, seat):
        return False
    return bool(_mingzhe_discard_losses(host.state, move, seat))


_MINGZHE_DRAWN = "mingzhe_drawn"
"""帧私有：这一次动作里已经摸过几张（挂起续跑不重摸；按 ``(技能, 座位)`` 分桶）。"""

_MINGZHE_AGAIN = "再次发动"
"""「再来一张」的单选项文本（与 :class:`MoveAfterSkill.handle` 的 ``_AGAIN_OPTION`` 同形）。"""


def _mingzhe_branch(state: GameState, frame: Any, owner: int) -> tuple[int, Timing]:
    """这次派发走哪条腿：``(红色牌张数, 询问挂的时机)``。

    有 ``MOVE_AFTER`` 载荷 ⇒ 弃置支；否则按帧型分使用 / 打出（两者的"再来一张"询问各挂
    自己的时机，记录流里读得出来）。
    """
    move = move_event(frame)
    if move is not None:
        return len(_mingzhe_discard_losses(state, move, owner)), Timing.MOVE_AFTER
    used = _mingzhe_used_cards(state, frame, owner)
    if frame.kind is FrameKind.PLAY:
        return len(used), Timing.PLAY_ON_PLAY
    return len(used), Timing.USE_ON_USE


def _mingzhe_effect(host: Any, frame: Frame) -> Control:
    """效果：逐张摸一张（「一张红色牌」= 逐张触发）。

    第 1 张由派发环的「是否发动」问出来；第 2 张起在这里逐张问一次「再次发动」（与
    :meth:`MoveAfterSkill.handle` 同一姿态）。游标**先落、再摸**：摸牌会内联派发「获得牌后」
    并可能挂起，续跑据此既不重问也不重摸。
    """
    owner = int(frame.data["skill_owner"])
    skill_id = str(frame.data.get(RUNNING_SKILL_KEY) or MINGZHE)
    total, timing = _mingzhe_branch(host.state, frame, owner)
    if total <= 0:
        return None
    key = f"{_MINGZHE_DRAWN}:{skill_id}:{owner}"
    done = int(frame.data.get(key, 0))
    while done < total:
        if done:
            answer = host.ask_option(
                frame,
                owner,
                timing,
                skill_id=f"{skill_id}:again:{done}",
                options=(_MINGZHE_AGAIN,),
                optional=True,
            )
            if host.cancelled(answer):
                # 持有者窗口外已阵亡（dead-actor-in-flight）：这一问没有发生 ⇒ 停在本段。
                # 已摸到的那些照旧保留（游标先落、再摸），与 Pass 同一出口。
                return None
            if host.suspended(answer):
                return "stay"
            if isinstance(answer, Pass):
                break
        frame.data[key] = done + 1
        if host.draw_for_hand(frame, owner, 1) == "stay":
            return "stay"
        done += 1
    return None


MINGZHE_FLOW = SkillFlow(
    name="mingzhe", steps=(), effect=zero_step_effect(_mingzhe_effect)
)
"""【明哲】的零步流水线：[是否发动] → 摸一张（「再次发动」住 effect，与【枭姬】同形）。

三条腿（使用 / 打出 / 弃置）**共用这一条流水线**：`flow_for` 因此仍是一技能一条流水线，
"零步技能"的机械判据与形态表都不用改。
"""


def _mingzhe_hooks() -> tuple[Hook, ...]:
    """【明哲】的三条钩子（两条载体共用同一组对象——同文对）。"""
    return (
        Hook(Timing.USE_ON_USE, condition=_mingzhe_use_condition, flow=MINGZHE_FLOW),
        Hook(Timing.PLAY_ON_PLAY, condition=_mingzhe_play_condition, flow=MINGZHE_FLOW),
        Hook(Timing.MOVE_AFTER, condition=_mingzhe_discard_condition, flow=MINGZHE_FLOW),
    )


MINGZHE_HEROES: tuple[str, ...] = ("zhugejin", "wangyuanji")
"""【明哲】的两条载体：SP诸葛瑾（本轮修好的「回合外」判据也作用在它身上）与王元姬
☆【明哲】（sp12-wangyuanji 票 01；逐字同文、同一组钩子）。"""


MOVE_AFTER_SKILLS: tuple[MoveAfterSkill, ...] = (
    _LIANYING,
    _XIAOJI,
    _JIE_XIAOJI,
    _SUNSHANGXIANG_SP_XIAOJI,
)
"""D 族四条「失去牌后摸 N 张」的逐字声明（票 07 §要做什么 6 的表 + 界 / SP 两条同形【枭姬】）。

【明哲】**不在**这张表里（sp12-wangyuanji 票 01 收口时改的）：它要三条腿（使用 / 打出 /
弃置）各自挂时机，而 :class:`MoveAfterSkill` 的工厂只产一条 ``MOVE_AFTER`` 钩子；两条载体
的声明因此在 :func:`_mingzhe_definitions` 里手写（共用 :func:`_mingzhe_hooks` 与同一条
零步流水线）。
"""

_REQUIREMENTS: dict[str, str] = {
    "lianying": "摸一张牌",
    "xiaoji": "摸两张牌",
    "mingzhe": "摸一张牌",
}
"""D 族两条技能的"需要做什么"文案（item 4）；键 = 短 id，与声明同处。"""


def _mingzhe_definitions() -> tuple[SkillDef, ...]:
    """【明哲】两条载体的声明（SP诸葛瑾 / 王元姬 ☆；同文对，共用一组钩子）。

    ``locked=False``（牌面「你可以」）+ ``carrier = HERO`` + ``skill_type = NORMAL``；三条钩子
    见 :func:`_mingzhe_hooks`——使用 / 打出两支在牌**进处理区**那一刻问，弃置支在搬牌后问。
    """
    hooks = _mingzhe_hooks()
    return tuple(
        SkillDef(
            skill_id=hero_skill_id(hero, "mingzhe"),
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=hooks,
            requirement=_REQUIREMENTS["mingzhe"],
        )
        for hero in MINGZHE_HEROES
    )


def move_after_skill_definitions() -> tuple[SkillDef, ...]:
    """D 族三条技能的 :class:`~sgs.skills.catalog.SkillDef`（每条技能一个）。

    三条都是**非锁定技**（技能面写了"你可以"，故 ``locked=False``：发动是询问出来的）；
    ``carrier = HERO`` ⇒ 优先级档由载体派生；``skill_type = NORMAL``（都不是主公技）。
    M6 票 08 的【清俭】不走 :class:`MoveAfterSkill` 的"摸 N 张"声明（它的效果是两步
    流水线），故单独构造一条。
    """
    declarations = tuple(
        SkillDef(
            skill_id=skill.skill_id,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=(
                Hook(Timing.MOVE_AFTER, condition=skill.condition, flow=skill.flow),
            ),
            requirement=_REQUIREMENTS[skill.short_id],
        )
        for skill in MOVE_AFTER_SKILLS
    )
    return (
        *declarations,
        *_mingzhe_definitions(),
        SkillDef(
            skill_id=JIE_QINGJIAN,
            locked=False,
            # 已翻预发动（W4-2 的被动侧，与【流离】同规格）：首步选**自己**的手牌 / 装备区，
            # 清单渲得出来 ⇒ 界面走清单入口。不翻的后果不是"退化成分步问"，而是**死路**：
            # 被动技按钮按 U1-06 不接 click，浮动入口又要求条目带这个键（票 23 报障）。
            preactivated=True,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=(
                Hook(
                    Timing.MOVE_AFTER,
                    condition=_qingjian_condition,
                    flow=QINGJIAN_FLOW,
                ),
            ),
            requirement=(
                "当你于你的摸牌阶段外获得牌后，可以展示任意张牌交给一名其他角色，"
                "令当前回合角色本回合的手牌上限 +X（X 为给出的牌包含的类别数）"
            ),
        ),
    )

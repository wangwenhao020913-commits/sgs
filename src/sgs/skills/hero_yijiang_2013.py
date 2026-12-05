r"""一将成名-2013 的武将技能（yijiang-2013-manchong-caochong 票 01 / 02）。

本模块只收**钩子 / 阶段体**类的声明；A 族主动技（满宠【峻刑】）住
``src/sgs/skills/active.py`` 的 ``ACTIVE_SKILLS``（与【明策】/【散谣】同一惯例）。

票 01（用户 2026-12-05 签 Q1–Q7）：

    御策　当你受到伤害后，你可以展示一张手牌，令伤害来源选择一项：
          1.弃置一张与你展示的牌类别不同的手牌；2.令你回复1点体力。

四条落点：

- **触发** = ``DAMAGE_AFTER_TAKE`` 钩子（``per_point=False``：一次伤害事件触发一次）；条件自校
  「打在我身上」+ 手里有牌可展示 + 有可结算的**伤害来源**（无来源 ⇒ 整条不触发，Q4）。
- **展示** = 流水线一步 ``PickCards`` + 提交点 :meth:`~sgs.engine.Engine.reveal_card`
  （``card_reveal`` 公开事实，**牌不离开手牌**；用户 2026-12-05 逐字：「展示不改变牌的位置，
  亮出则是放到处理区中公开」）。
- **来源二选一** = 提交点手写 ``ask_option(actor=来源)``：来源没有合法手牌（无牌 / 全是同一
  大类）时闭集收窄到只剩「回复」，**仍然问**（Q5，【刚烈】``_ganglie_options`` 先例）。
- **回复** = 压 ``RECOVER`` 子帧（回复 1 点；满体力时无事发生但允许发动，Q7）。
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any

from sgs.data import Category, SkillType, card_category, hero_skill_id
from sgs.effects import CarrierKind
from sgs.resolution import Control, Frame, Tag, add_tag
from sgs.state import (
    FrameKind,
    GameState,
    MoveReason,
    SelectionSpec,
    Slot,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from .catalog import MATCH_OWNER_KEY, Hook, SkillDef
from .flow import PickCards, SkillFlow

__all__ = [
    "CAOCHONG",
    "CHENGXIANG",
    "CHENGXIANG_FLOW",
    "MANCHONG",
    "RENXIN",
    "RENXIN_FLOW",
    "YUCE",
    "YUCE_DISCARD",
    "YUCE_FLOW",
    "YUCE_RECOVER",
    "yijiang_2013_skill_definitions",
]

MANCHONG = "manchong"
"""满宠的武将 id（``heroes.yijiang_2013.json`` 的 ``id``；【峻刑】住 ``active.py``）。"""

YUCE = hero_skill_id(MANCHONG, "yuce")
"""满宠【御策】的全限定技能 id。"""

YUCE_DISCARD = "yuce:discard"
"""【御策】选项①（伤害来源弃置一张类别不同的手牌）的 id。"""

YUCE_RECOVER = "yuce:recover"
"""【御策】选项②（令满宠回复 1 点体力）的 id。"""

_YUCE_REQUIREMENT = (
    "当你受到伤害后，你可以展示一张手牌，令伤害来源选择一项："
    "1.弃置一张与你展示的牌类别不同的手牌；2.令你回复1点体力。"
)
"""【御策】的牌面逐字（``requirement`` 槽位）。"""

_YUCE_STEP_REQUIREMENTS: Mapping[str, str] = MappingProxyType(
    {
        # 两个选牌步共用这一句：投影对 SELECT_CARDS 恒读 "card"（先例【节钺】）。
        "card": "展示一张手牌（伤害来源：弃置一张类别与你展示的牌不同的手牌）",
        "choice": "选择一项：1.弃置一张与你展示的牌类别不同的手牌；2.令你回复1点体力",
    }
)

_YUCE_REVEALED_KEY = "yuce_revealed"
"""帧私有：展示已经落过（重入不重复 ``card_reveal``）。"""

_YUCE_CHOICE_KEY = "yuce_choice"
"""帧私有：来源选的那一项。"""

_YUCE_PAID_KEY = "yuce_paid"
"""帧私有：来源那一张手牌已经弃置。"""

_YUCE_RECOVERED_KEY = "yuce_recovered"
"""帧私有：回复子帧已经压出（重入不重复回复）。"""

_ASK_YUCE_DISCARD = "hero.manchong.yuce.discard"
"""手写询问位置：来源弃置一张合法手牌的那次 ``ask_selection``。"""


def _yuce_source(state: GameState, frame: Any, owner: int) -> int | None:
    """这次伤害的**来源**座位；无来源 / 已阵亡 ⇒ ``None``（整条不触发，Q4）。

    自己没有把自己排除：牌面写的是「伤害来源」，来源恰是持有者本人时照样由他选一项
    （本仓不额外加"不是自己"的限定；【刚烈】排除自己是那条技能"对来源造成伤害"退化的
    特例，本票不复用那一条）。
    """
    source = frame.data.get("source")
    if source is None:
        return None
    source = int(source)
    if not state.player(source).alive:
        return None
    return source


def _yuce_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**打在自己身上**的伤害 + 手里有牌可展示 + 有可结算的来源。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("target") != owner:
        return False
    owner = int(owner)
    if not host.state.player(owner).hand:
        return False
    return _yuce_source(host.state, frame, owner) is not None


def _yuce_legal_cards(
    state: GameState, source: int, shown: Any
) -> tuple[int, ...]:
    """来源能弃的手牌：大类**不同于**你展示的那张。"""
    shown_category = card_category(state.pack_id, shown.type).value
    return tuple(
        card_id
        for card_id in state.player(source).hand
        if card_category(state.pack_id, state.card(card_id).type).value != shown_category
    )


def _yuce_recover(host: Any, frame: Any, *, owner: int) -> None:
    """压一个 ``RECOVER`` 子帧（回复 1 点；超过上限由帧夹住；满体力 ⇒ 无事发生）。"""
    host.push_frame(
        FrameKind.RECOVER,
        {
            "source": owner,
            "targets": (owner,),
            "card": None,
            "use_timing": frame.data.get("use_timing"),
            "amount": 1,
        },
        timing=Timing.RECOVER_VALUE,
    )


def _yuce_effect(host: Any, frame: Frame, answers: Any) -> Control:
    """提交点：展示 → 问来源二选一 → 来源弃一张 / 你回复 1 点。

    三段各一个帧私有游标（展示 / 已答 / 已付或已回复）：展示后来源的二选一会挂起，
    弃置搬牌会内联派发「失去牌后」，回复子帧会挂起——重入既不重复展示也不重问（G7）。
    """
    state = host.state
    owner = int(frame.data["skill_owner"])
    shown_id = tuple(int(card_id) for card_id in answers.get("card", ()))
    if not shown_id:
        return None
    shown = state.card(shown_id[0])
    if not frame.data.get(_YUCE_REVEALED_KEY):
        frame.data[_YUCE_REVEALED_KEY] = True
        host.reveal_card(frame, owner, shown)
    source = _yuce_source(state, frame, owner)
    if source is None:
        return None
    choice = frame.data.get(_YUCE_CHOICE_KEY)
    if choice is None:
        legal = _yuce_legal_cards(state, source, shown)
        options = (YUCE_DISCARD, YUCE_RECOVER) if legal else (YUCE_RECOVER,)
        answer = host.ask_option(
            frame,
            source,
            Timing.DAMAGE_AFTER_TAKE,
            skill_id="yuce:choice",
            options=options,
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            return None
        choice = answer.choice
        frame.data[_YUCE_CHOICE_KEY] = choice
    if choice == YUCE_DISCARD:
        if not frame.data.get(_YUCE_PAID_KEY):
            legal = _yuce_legal_cards(state, source, shown)
            slots = tuple(
                Slot(ref=ZoneRef(Zone.HAND, source), card=state.card(card_id))
                for card_id in legal
            )
            picked = host.ask_selection(
                frame,
                owner=_ASK_YUCE_DISCARD,
                key="yuce:source_discard",
                actor=source,
                timing=Timing.DAMAGE_AFTER_TAKE,
                spec=SelectionSpec(zones=(Zone.HAND,), total=(1, 1)),
                face=(slots, legal),
            )
            if host.suspended(picked):
                return "stay"
            if host.cancelled(picked):
                # 来源已阵亡、窗口外：这一问没有发生 ⇒ 不弃牌、不回复。
                return None
            if not picked:
                return None
            control = host.move_in_frame(
                frame,
                state.refs(tuple(picked)),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=source,
                actor=source,
            )
            if control == "stay":
                return "stay"
            frame.data[_YUCE_PAID_KEY] = True
    else:
        if not frame.data.get(_YUCE_RECOVERED_KEY):
            frame.data[_YUCE_RECOVERED_KEY] = True
            _yuce_recover(host, frame, owner=owner)
    return None


YUCE_FLOW = SkillFlow(
    name="yuce",
    steps=(
        PickCards(zones=(Zone.HAND,), lo=1, hi=1, key="card", optional=False),
    ),
    effect=_yuce_effect,
)
"""【御策】的一步清单（展示一张手牌）；来源的二选一住在 ``effect`` 里。"""

_YUCE_DEF = SkillDef(
    skill_id=YUCE,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.DAMAGE_AFTER_TAKE,
            condition=_yuce_condition,
            flow=YUCE_FLOW,
        ),
    ),
    requirement=_YUCE_REQUIREMENT,
    step_requirements=_YUCE_STEP_REQUIREMENTS,
    preactivated=True,
)
"""【御策】的声明（B 族：受伤后钩子 + 一步清单 + 手写二选一；``preactivated`` 让展示那步进清单）。"""

# ---------------------------------------------------------------------------
# 一将成名-2013·曹冲【称象】【仁心】（yijiang-2013-manchong-caochong 票 02；用户 2026-12-05 签）
#
#     称象　当你受到伤害后，你可以亮出牌堆顶的四张牌，获得其中任意张点数之和不大于13的牌。
#     仁心　当其他角色受到伤害时，若其体力值为1，你可以翻面并弃置一张装备牌，防止此伤害。
#
# 用户签的口径（票面 §0.2）：
# - **称象**：「任意张」= **0..4 张**（获得类取 0 的先例 = 【涉猎】）；四张按牌面亮出进处理区，
#   未获得的置入弃牌堆；选牌面 = 一次多选 + `SelectionSpec.max_rank_sum = 13`（框架票 00：
#   候选生成期收窄，服务端权威）+ 前端同一面按"和"置灰。零步流水线、**不**翻预发动。
# - **仁心**：`DAMAGE_TAKE`（扣减体力前最后一个派发点）；「装备牌」= 手牌中的装备牌 +
#   装备区的牌；翻面是 toggle（背面朝上时翻回正面）；防止 = `Tag.PREVENTED`（整次伤害、
#   伤害事件仍在）；「其体力值为 1」按伤害结算**前**；自己造成的伤害同样可发动。
# ---------------------------------------------------------------------------

CAOCHONG = "caochong"
"""曹冲的武将 id（``heroes.yijiang_2013.json`` 的 ``id``）。"""

CHENGXIANG = hero_skill_id(CAOCHONG, "chengxiang")
"""曹冲【称象】的全限定技能 id。"""

RENXIN = hero_skill_id(CAOCHONG, "renxin")
"""曹冲【仁心】的全限定技能 id。"""

_CHENGXIANG_REQUIREMENT = (
    "当你受到伤害后，你可以亮出牌堆顶的四张牌，获得其中任意张点数之和不大于13的牌。"
)
"""【称象】的牌面逐字（``requirement`` 槽位）。"""

_RENXIN_REQUIREMENT = (
    "当其他角色受到伤害时，若其体力值为1，你可以翻面并弃置一张装备牌，防止此伤害。"
)
"""【仁心】的牌面逐字（``requirement`` 槽位）。"""

_CHENGXIANG_STEP_REQUIREMENTS: Mapping[str, str] = MappingProxyType(
    {"card": "获得其中任意张点数之和不大于13的牌"}
)
"""【称象】的逐步文案（手写选牌面；``SELECT_CARDS`` 恒读 ``card``）。"""

_RENXIN_STEP_REQUIREMENTS: Mapping[str, str] = MappingProxyType(
    {"card": "弃置一张装备牌（手牌 / 装备区）"}
)
"""【仁心】的逐步文案（流水线唯一的选牌步）。"""

_CHENGXIANG_REVEAL_COUNT = 4
"""「亮出牌堆顶的四张牌」的张数（亮不满即短牌 = 平局）。"""

_CHENGXIANG_RANK_LIMIT = 13
"""「点数之和不大于13」的上限（A = 1 … K = 13，读 ``card.rank``）。"""

_CHENGXIANG_REVEALED_KEY = "chengxiang_revealed"
"""帧私有：本次亮出的四张（自顶向下；重入不重亮、不重复消耗随机数）。"""

_CHENGXIANG_GAINED_KEY = "chengxiang_gained"
"""帧私有：选中的那批（``None`` 缺失 = 还没问；空元组 = 问过且一张没选）。"""

_CHENGXIANG_REST_KEY = "chengxiang_rest"
"""帧私有：未获得的那些（收尾置入弃牌堆；与 ``_GAINED`` 同一份答案派生）。"""

_ASK_CHENGXIANG = "hero.caochong.chengxiang.pick"
"""手写询问位置：【称象】「获得其中任意张」的那次 ``ask_selection``。"""

_RENXIN_DISCARDED_KEY = "renxin_discarded"
"""帧私有：那张装备牌已经弃置。"""

_RENXIN_FLIPPED_KEY = "renxin_flipped"
"""帧私有：已经翻面（重入不重复 toggle）。"""

_RENXIN_PREVENTED_KEY = "renxin_prevented"
"""帧私有：``Tag.PREVENTED`` 已经写过（幂等）。"""


def _chengxiang_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**打在自己身上**的伤害（与【遗计】/【刚烈】同一判据）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("target") != owner:
        return False
    return True


def _chengxiang_effect(host: Any, frame: Frame, answers: Any) -> Control:
    """提交点：亮四张（短牌即平局）→ 一次多选（和 ≤ 13）→ 获得 / 其余置入弃牌堆。

    重入纪律：亮牌缓存在帧私有（不重亮）；选牌答案由 ``ask_selection`` 的帧内缓存返回；
    搬牌用帧内游标挡住（``move_in_frame`` 可能内联派发钩子并挂起）。
    """
    del answers
    state = host.state
    owner = int(frame.data["skill_owner"])
    if _CHENGXIANG_REVEALED_KEY not in frame.data:
        # 亮出族走 `need_open_cards`（两堆合计不足 ⇒ 平局并终止；技能层不自己写
        # `check_game_end`，见 `edge-cases.md` Z5 的站点审计）。
        revealed = host.need_open_cards(frame, _CHENGXIANG_REVEAL_COUNT, owner=owner)
        if revealed is None:
            return None
        frame.data[_CHENGXIANG_REVEALED_KEY] = tuple(card.card_id for card in revealed)
    card_ids = tuple(frame.data[_CHENGXIANG_REVEALED_KEY])
    if not card_ids:
        return None
    if _CHENGXIANG_GAINED_KEY not in frame.data:
        slots = tuple(
            Slot(ref=ZoneRef(Zone.PROCESSING), card=state.card(card_id))
            for card_id in card_ids
        )
        picked = host.ask_selection(
            frame,
            owner=_ASK_CHENGXIANG,
            key="chengxiang:pick",
            actor=owner,
            timing=Timing.DAMAGE_AFTER_TAKE,
            spec=SelectionSpec(
                zones=(Zone.PROCESSING,),
                total=(0, len(card_ids)),
                max_rank_sum=_CHENGXIANG_RANK_LIMIT,
            ),
            face=(slots, card_ids),
        )
        if host.suspended(picked):
            return "stay"
        if host.cancelled(picked):
            # 取消 ≠ 空选：这一问没有发生 ⇒ **一张都不获得**（不派生获得）；但亮出的四张已是
            # 公开事实，必须走既有的「其余」路径收进弃牌堆——否则它们永远留在处理区
            # （处理区不是归属，中局没有别的收尾口；cancelled-reads-red 票 02）。
            picked = ()
        gained = tuple(int(card_id) for card_id in picked)
        frame.data[_CHENGXIANG_GAINED_KEY] = gained
        frame.data[_CHENGXIANG_REST_KEY] = tuple(
            card_id for card_id in card_ids if card_id not in gained
        )
    gained = tuple(frame.data.get(_CHENGXIANG_GAINED_KEY, ()))
    rest = tuple(frame.data.get(_CHENGXIANG_REST_KEY, ()))
    if gained:
        control = host.move_in_frame(
            frame,
            state.refs(gained),
            to_zone=ZoneRef(Zone.HAND, owner),
            reason=MoveReason.PUT,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
        frame.data[_CHENGXIANG_GAINED_KEY] = ()
    if rest:
        control = host.move_in_frame(
            frame,
            state.refs(rest),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.PUT,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
        frame.data[_CHENGXIANG_REST_KEY] = ()
    return None


CHENGXIANG_FLOW = SkillFlow(name="chengxiang", steps=(), effect=_chengxiang_effect)
"""【称象】的零步流水线：[是否发动] → 亮四张 → 一次多选 → 获得 / 弃置。

选牌面在提交点自铺（处理区），故没有 ``PickCards`` 步骤（与【涉猎】同形）。
"""


def _renxin_is_equipment(state: GameState, card_id: int) -> bool:
    """这张牌的大类是不是**装备**（「装备牌」的判据与【明策】同源）。"""
    return card_category(state.pack_id, state.card(card_id).type) is Category.EQUIPMENT


def _renxin_has_equipment(state: GameState, seat: int) -> bool:
    """手牌里有没有装备牌，或装备区里有没有牌（装备区恒为装备牌）。"""
    player = state.player(seat)
    if player.equip:
        return True
    return any(_renxin_is_equipment(state, card_id) for card_id in player.hand)


def _renxin_excluded(
    state: GameState, frame: Frame, owner: int, answers: Any
) -> tuple[int, ...]:
    """选择面只铺**装备牌**：把「手牌里类别不是装备」的实体牌排除（装备区无需排除）。"""
    del frame, answers
    return tuple(
        card_id
        for card_id in state.player(owner).hand
        if not _renxin_is_equipment(state, card_id)
    )


def _renxin_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**其他角色**（不是持有者）受到伤害时、其体力值为 **1**、且我付得起一张装备牌。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    target = frame.data.get("target")
    if owner is None or target is None:
        return False
    owner = int(owner)
    target = int(target)
    if target == owner:
        return False
    if not host.state.player(target).alive or host.state.player(target).hp != 1:
        return False
    return _renxin_has_equipment(host.state, owner)


def _renxin_effect(host: Any, frame: Frame, answers: Any) -> Control:
    """提交点：弃置一张装备牌 → 翻面（toggle）→ ``Tag.PREVENTED``。

    三段各一个帧私有游标：弃置搬牌会内联派发「失去牌后」（【连营】一类）、翻面会排队
    ``STATE_FLIPPED``——重入既不重付也不多防止。
    """
    state = host.state
    owner = int(frame.data["skill_owner"])
    picked = tuple(int(card_id) for card_id in answers.get("card", ()))
    if not picked:
        return None
    if not frame.data.get(_RENXIN_DISCARDED_KEY):
        control = host.move_in_frame(
            frame,
            state.refs(picked),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
        frame.data[_RENXIN_DISCARDED_KEY] = True
    if not frame.data.get(_RENXIN_FLIPPED_KEY):
        frame.data[_RENXIN_FLIPPED_KEY] = True
        host.set_flipped(frame, owner, not state.player(owner).flipped)
    if not frame.data.get(_RENXIN_PREVENTED_KEY):
        frame.data[_RENXIN_PREVENTED_KEY] = True
        add_tag(frame, Tag.PREVENTED)
    return None


RENXIN_FLOW = SkillFlow(
    name="renxin",
    steps=(
        PickCards(
            zones=(Zone.HAND, Zone.EQUIP),
            lo=1,
            hi=1,
            key="card",
            optional=False,
            exclude_cards=_renxin_excluded,
        ),
    ),
    effect=_renxin_effect,
)
"""【仁心】的一步清单：弃置一张装备牌（面只铺装备牌）；翻面 + 防止住在 ``effect`` 里。"""

_CHENGXIANG_DEF = SkillDef(
    skill_id=CHENGXIANG,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.DAMAGE_AFTER_TAKE,
            condition=_chengxiang_condition,
            flow=CHENGXIANG_FLOW,
        ),
    ),
    requirement=_CHENGXIANG_REQUIREMENT,
    step_requirements=_CHENGXIANG_STEP_REQUIREMENTS,
)
"""【称象】的声明（零步流水线 + 手写多选面；不翻预发动——首步是 effect 里的手写询问）。"""

_RENXIN_DEF = SkillDef(
    skill_id=RENXIN,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.DAMAGE_TAKE,
            condition=_renxin_condition,
            flow=RENXIN_FLOW,
        ),
    ),
    requirement=_RENXIN_REQUIREMENT,
    step_requirements=_RENXIN_STEP_REQUIREMENTS,
    preactivated=True,
)
"""【仁心】的声明（``DAMAGE_TAKE`` 钩子 + 一步装备牌清单 + 手写翻面 / 防止）。"""


YIJIANG_2013_SKILL_DEFS: tuple[SkillDef, ...] = (_YUCE_DEF, _CHENGXIANG_DEF, _RENXIN_DEF)
"""一将成名-2013 的非 A 族声明（满宠【御策】/ 曹冲【称象】【仁心】；【峻刑】在 ``active.py``）。"""


def yijiang_2013_skill_definitions() -> tuple[SkillDef, ...]:
    """一将成名-2013 的技能定义（由 :data:`sgs.skills.CATALOG` 末尾并入）。"""
    return YIJIANG_2013_SKILL_DEFS

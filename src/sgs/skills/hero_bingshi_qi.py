r"""兵势篇-奇包武将技能（``bingshi_qi`` 包；bingshi-qi-dengai 票 01 起 = 势邓艾）。

本模块只装**兵势篇-奇包**的非 A 族武将技能声明 + 势邓艾的技能 id / 公共判据：

- 势邓艾【屯田】= A 族蓄力技，声明与回调住 :mod:`sgs.skills.active`（出牌阶段主动技的
  候选 / 发动主体 / 手写询问都归那一族；本模块导出它的 id 与「伤害类卡牌」判据）；
- 势邓艾【凿险】= 本模块（锁定技 + ``Seam(SeamKind.CHARGE_SPENT)``；bingshi-qi-dengai 票 02
  的框架在 :mod:`sgs.skills.catalog` / :mod:`sgs.engine.steps`）；
- 势邓艾【急袭】= 本模块（``USE_ON_USE`` 簿记 + ``TURN_END`` 触发 + 手写弃牌 / 选座 + 虚拟
  【顺手牵羊】）。

**``skill_state`` 位段**（势邓艾的【急袭】）：下一空位从 **220** 起（见
``tests/test_hero_skill_state_bits.py`` 的登记表），与既有技能不重叠：

| 段 | 位 | 用途 |
|---|---|---|
| 本回合牌目标集 | 220..227 | 座位 0..7 是否在本回合被邓艾使用过的牌指定为目标 |
| 本回合末已发动 | 228 | 【急袭】同一回合末至多发动一次 |
| 回合戳 | 229..244 | ``turn_seq`` 的低 16 位；读时只认当前回合（跨回合失效后的陈记录无效） |

三段**不进** ``_PHASE_STATE_MASK`` / ``_TURN_USED``：作用域 = 一个回合，复位靠戳而不是
引擎的回合末清理（失效期间钩子不跑也不会把陈记录当成当前回合的）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import SkillType, hero_skill_id
from sgs.effects import CarrierKind, behavior_for, check_targets, is_slash
from sgs.state import (
    GameState,
    MoveReason,
    NamedCardRequest,
    Pass,
    SelectionSpec,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from .catalog import (
    CHARGE_SPENT_KEY,
    MATCH_OWNER_KEY,
    ChargeSpent,
    Hook,
    Seam,
    SeamKind,
    SkillDef,
    instance_key,
    resolve_instances,
)
from .flow import SkillFlow
from .virtual import pure_virtual_card

__all__ = [
    "JIXI",
    "SHI_DENGAI",
    "ZAOXIAN",
    "bingshi_qi_skill_definitions",
    "is_damage_card",
    "is_non_damage_card",
]

SHI_DENGAI = "shi_dengai"
"""势邓艾的武将 id（数据面 = ``heroes.bingshi_qi.json``）。"""

ZAOXIAN = hero_skill_id(SHI_DENGAI, "zaoxian")
"""【凿险】的全限定技能 id。"""

JIXI = hero_skill_id(SHI_DENGAI, "jixi")
"""【急袭】的全限定技能 id。"""

# ---------------------------------------------------------------------------
# 「伤害类卡牌」判据（bingshi-qi-dengai 票 01；用户 2026-12-23 签 Q3）
#
# 伤害类 = 【杀】族 + 伤害类普通锦囊牌（名单与 06 L1906 / 2022 规则集第三章 L66 同一份）
# + 闪电。判据读**实体牌牌面**（``CardRef.name`` / ``type``）；转化牌按源牌判（失去的是
# 那张实体牌）。「非伤害类」= 其余一切（闪 / 桃 / 酒 / 无懈 / 非伤害锦囊 / 其他延时锦囊 /
# 装备牌）。
# ---------------------------------------------------------------------------

_DAMAGE_TRICK_TYPES = frozenset(
    {
        "duel",
        "fire_attack",
        "barbarian_invasion",
        "arrow_barrage",
    }
)
"""本仓现有牌面数据里的伤害类普通锦囊 id（其余名单见下，尚无牌堆数据）。"""

_DAMAGE_TRICK_NAMES = frozenset(
    {
        "决斗",
        "火攻",
        "南蛮入侵",
        "万箭齐发",
        "奇正相生",
        "火烧连营",
        "水淹七军",
        "出其不意",
        "趁火打劫",
    }
)
"""2022 规则集第三章 L66 的伤害类普通锦囊**牌名**；按牌名兜住将来加进来的牌。"""

_LIGHTNING_NAMES = frozenset({"闪电"})
"""闪电也是伤害类卡牌（用户 2026-12-23 签 Q3）。"""


def is_damage_card(card: Any) -> bool:
    """这张**实体牌**是不是「伤害类卡牌」：杀族 / 伤害类普通锦囊 / 闪电。"""
    if is_slash(behavior_for(card)):
        return True
    if card.name in _DAMAGE_TRICK_NAMES or card.name in _LIGHTNING_NAMES:
        return True
    return card.type in _DAMAGE_TRICK_TYPES or card.type == "lightning"


def is_non_damage_card(card: Any) -> bool:
    """「非伤害类卡牌」= 不是 :func:`is_damage_card` 的实体牌。"""
    return not is_damage_card(card)


# ---------------------------------------------------------------------------
# 【凿险】（bingshi-qi-dengai 票 01 / 02；用户 2026-12-23 签 Q1 / Q14 / Q15 / Q16）
#
#   锁定技，当你消耗蓄力点时，若你一次性消耗的蓄力点：
#   【不小于3】你从弃牌堆中获得一张【无中生有】；
#   【不小于5】你从弃牌堆中获得一张【无懈可击】；
#   【不小于7】你从弃牌堆中获得一张【五谷丰登】。
#
# 触发面 = 框架票 02 的 ``SeamKind.CHARGE_SPENT``：``Engine.spend_charge`` 扣点后压
# ``FrameKind.CHARGE_SPENT`` 子帧派发；``Seam.condition`` 过滤「消耗者 = 持有者 ∧ amount≥3」；
# 三个门槛**累计**、按 3→5→7 文本序；持牌 / 取牌走 ``request_named_cards`` 的**弃牌堆单区**
# 请求（不足只发私有提示、不判平局）。每次取牌后 ``return "stay"`` 让「获得牌后」插入结算先
# 跑完，再续下一个门槛（子帧负责挂起 / 续跑，调用方用 ``_PAID`` 游标防止重付）。
# ---------------------------------------------------------------------------

_ZAOXIAN_TAKE: tuple[tuple[int, str], ...] = (
    (3, "无中生有"),
    (5, "无懈可击"),
    (7, "五谷丰登"),
)
"""门槛 → 牌名（按技能文本序）。"""


def _zaoxian_condition(host: Any, frame: Any) -> bool:
    """接缝出现条件：消耗者 = 持有者 ∧ 一次性消耗 ≥3。"""
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    event = frame.data.get(CHARGE_SPENT_KEY)
    if owner is None or not isinstance(event, ChargeSpent):
        return False
    return int(event.seat) == int(owner) and int(event.amount) >= 3


def _zaoxian_spend(host: Any, frame: Any) -> Any:
    """一次消耗的结算：按 3→5→7 从弃牌堆各取一张；取到一张就让出，等获得牌钩子跑完。"""
    owner = int(frame.data[MATCH_OWNER_KEY])
    event = frame.data.get(CHARGE_SPENT_KEY)
    if not isinstance(event, ChargeSpent):
        return None
    amount = int(event.amount)
    for threshold, name in _ZAOXIAN_TAKE:
        if amount < threshold:
            continue
        key = f"zaoxian:{threshold}"
        if frame.data.get(key):
            continue
        frame.data[key] = True
        taken = host.request_named_cards(
            frame,
            NamedCardRequest(
                names=(name,),
                zones=(Zone.DISCARD,),
                count=1,
                to_seat=owner,
            ),
        )
        if taken:
            announcer = getattr(host, "announce_skill", None)
            if announcer is not None:
                announcer(owner, ZAOXIAN)
            # 让这次「获得」的「获得牌后」钩子先跑完，再轮到下一个门槛（用户 Q16 的
            # 插入结算；子帧会在这里挂起，调用方的 _PAID 游标保证不重付）。
            return "stay"
    return None


_ZAOXIAN = SkillDef(
    skill_id=ZAOXIAN,
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    seams=(
        Seam(
            SeamKind.CHARGE_SPENT,
            handler=_zaoxian_spend,
            forced=True,
            condition=_zaoxian_condition,
        ),
    ),
    requirement=(
        "锁定技，当你消耗蓄力点时，若你一次性消耗的蓄力点："
        "【不小于3】你从弃牌堆中获得一张【无中生有】；"
        "【不小于5】你从弃牌堆中获得一张【无懈可击】；"
        "【不小于7】你从弃牌堆中获得一张【五谷丰登】。"
    ),
)
"""势邓艾【凿险】：锁定技 + 消耗蓄力点接缝（首个消费者）。"""

# ---------------------------------------------------------------------------
# 【急袭】（bingshi-qi-dengai 票 01；用户 2026-12-23 签 Q8 / Q9 / Q11 / Q13 / Q16）
#
#   一名角色的回合结束时，若场上存在本回合你使用过牌指定为目标的其他角色，你可以弃置
#   当前回合角色的一张牌，然后选择其中任意名本回合成为过你牌目标的角色，你视为使用一张
#   指定这些角色为目标且无距离限制的【顺手牵羊】。
#
# - 「本回合你使用过牌指定为目标」= ``USE_ON_USE`` 的**初始目标**（打出不算；流离转移后的
#   新目标不算）。记录住 220..227 + 回合戳 229..244；每个 ``TURN_END`` 至多发动一次（228）。
# - 弃置 = 当前回合角色的手牌 + 装备（不含判定）；自己 ⇒ 牌面直选，别人 ⇒ 位置窗口。
# - 目标 = 记录 ∩ 存活 ∩ ``check_targets(纯虚拟【顺手牵羊】, distance_exempt=True)``：
#   只豁免距离，保留「区域里有牌」与「不能成为目标」。
# - 一张**多目标**虚拟【顺手牵羊】：``start_use`` 直接给 targets，绕过额定目标数 1 / 距离 1。
# ---------------------------------------------------------------------------

_JIXI_TARGET_SHIFT = 220
_JIXI_TARGET_MASK = 0xFF << _JIXI_TARGET_SHIFT
_JIXI_USED_BIT = 1 << 228
_JIXI_TURN_SHIFT = 229
_JIXI_TURN_MASK = 0xFFFF << _JIXI_TURN_SHIFT
_JIXI_TURN_MOD = 0xFFFF

_ASK_JIXI_DISCARD = f"{JIXI}:discard"
_JIXI_ASK_TARGET = f"{JIXI}:target"

_JIXI_CARD = "jixi_card"
_JIXI_DISCARDED = "jixi_discarded"
_JIXI_SEATS = "jixi_seats"
_JIXI_STARTED = "jixi_started"


def _jixi_state_key(state: GameState, seat: int) -> str | None:
    """``seat`` 的【急袭】实例键（``include_suppressed=True``：失效 ≠ 失去）。"""
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == JIXI:
            return instance_key(instance)
    return None


def _jixi_flags(state: GameState, seat: int) -> int:
    key = _jixi_state_key(state, seat)
    return 0 if key is None else int(state.skill_state.get(key, 0))


def _jixi_write_flags(state: GameState, seat: int, flags: int) -> None:
    key = _jixi_state_key(state, seat)
    if key is None:
        return
    state.skill_state[key] = int(flags)


def _jixi_turn(state: GameState) -> int:
    return int(state.turn_seq) & _JIXI_TURN_MOD


def _jixi_stamp(flags: int) -> int:
    return (flags & _JIXI_TURN_MASK) >> _JIXI_TURN_SHIFT


def _jixi_targets(state: GameState, seat: int) -> frozenset[int]:
    """本回合被邓艾使用过的牌指定为目标的其他角色（只认当前回合戳）。"""
    flags = _jixi_flags(state, seat)
    if _jixi_stamp(flags) != _jixi_turn(state):
        return frozenset()
    bits = (flags & _JIXI_TARGET_MASK) >> _JIXI_TARGET_SHIFT
    return frozenset(index for index in range(8) if bits >> index & 1)


def _jixi_legal_targets(
    state: GameState, owner: int, tracked: frozenset[int]
) -> tuple[int, ...]:
    """记录 ∩ 存活 ∩ 顺手牵羊的合法目标（距离豁免，其他合法性照旧）。"""
    if not tracked:
        return ()
    card = pure_virtual_card(state, "snatch")
    legal = check_targets(state, owner, card, distance_exempt=True)
    return tuple(sorted(int(seat) for seat in legal if int(seat) in tracked))


def _jixi_use_condition(host: Any, frame: Any) -> bool:
    """``USE_ON_USE`` 簿记：是**自己**使用的牌、且初始目标里有别的角色。"""
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    if frame.data.get("source") != owner:
        return False
    return any(int(seat) != int(owner) for seat in frame.data.get("targets", ()))


def _jixi_note_use(host: Any, frame: Any) -> None:
    """把这次使用的**初始目标**（其他角色）记进本回合的座位集；换回合时清旧记录。"""
    owner = int(frame.data["skill_owner"])
    state = host.state
    targets = tuple(
        int(seat) for seat in frame.data.get("targets", ()) if int(seat) != owner
    )
    if not targets:
        return None
    flags = _jixi_flags(state, owner)
    turn = _jixi_turn(state)
    if _jixi_stamp(flags) != turn:
        flags = 0
    flags &= ~_JIXI_TURN_MASK
    flags |= turn << _JIXI_TURN_SHIFT
    for seat in targets:
        flags |= 1 << (_JIXI_TARGET_SHIFT + seat)
    _jixi_write_flags(state, owner, flags)
    return None


def _jixi_set_used(state: GameState, owner: int) -> None:
    """记「本回合末的【急袭】已发动」，挡住同一回合末的重入 / 重问。"""
    flags = _jixi_flags(state, owner)
    turn = _jixi_turn(state)
    if _jixi_stamp(flags) != turn:
        flags = 0
    flags &= ~_JIXI_TURN_MASK
    flags |= turn << _JIXI_TURN_SHIFT
    flags |= _JIXI_USED_BIT
    _jixi_write_flags(state, owner, flags)


def _jixi_condition(host: Any, frame: Any) -> bool:
    """``TURN_END`` 出现条件：有本回合目标、未发动、当前回合角色有牌可弃、有合法目标。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    turn = frame.data.get("source")
    if owner is None or turn is None:
        return False
    owner = int(owner)
    turn = int(turn)
    state = host.state
    if not state.player(owner).alive or not state.player(turn).alive:
        return False
    flags = _jixi_flags(state, owner)
    if _jixi_stamp(flags) != _jixi_turn(state):
        return False
    if flags & _JIXI_USED_BIT:
        return False
    tracked = _jixi_targets(state, owner)
    if not tracked:
        return False
    if not (state.player(turn).hand or state.player(turn).equip):
        return False
    return bool(_jixi_legal_targets(state, owner, tracked))


def _jixi_effect(host: Any, frame: Any, answers: Any) -> Any:
    """提交点：弃当前回合角色一张 → 选 1..N 名合法目标 → 视为使用多目标顺手牵羊。"""
    del answers
    owner = int(frame.data["skill_owner"])
    state = host.state
    turn_raw = frame.data.get("source")
    if turn_raw is None or not state.player(owner).alive:
        return None
    turn = int(turn_raw)
    if not state.player(turn).alive:
        return None
    _jixi_set_used(state, owner)

    # 代价：弃置当前回合角色的一张牌（手牌 + 装备，不含判定）。
    if _JIXI_CARD not in frame.data:
        if not (state.player(turn).hand or state.player(turn).equip):
            return None
        spec = SelectionSpec(
            zones=(Zone.HAND, Zone.EQUIP),
            total=(1, 1),
            optional=False,
            seats=(turn,) if turn != owner else None,
        )
        reveal = turn == owner
        answer = host.ask_selection(
            frame,
            owner=_ASK_JIXI_DISCARD,
            key=f"jixi:discard:{turn}",
            actor=owner,
            timing=Timing.TURN_END,
            spec=spec,
            build_face=lambda: host.selection_face(
                turn, spec.zones, reveal_hand=reveal
            ),
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            return None
        if isinstance(answer, Pass):
            return None
        picked = tuple(int(card) for card in answer)
        if len(picked) != 1:
            return None
        frame.data[_JIXI_CARD] = picked[0]
    if not frame.data.get(_JIXI_DISCARDED):
        frame.data[_JIXI_DISCARDED] = True
        control = host.move_in_frame(
            frame,
            (state.card(int(frame.data[_JIXI_CARD])),),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=turn,
            actor=owner,
        )
        if control == "stay":
            return "stay"
        if control is False:
            return None

    # 效果：选择其中任意名（本回合目标 ∩ 顺手牵羊合法目标）。
    tracked = _jixi_targets(state, owner)
    legal = _jixi_legal_targets(state, owner, tracked)
    if not legal:
        return None
    if _JIXI_SEATS not in frame.data:
        answer = host.ask_seats(
            frame,
            owner,
            Timing.TURN_END,
            skill_id=_JIXI_ASK_TARGET,
            pool=legal,
            lo=1,
            hi=len(legal),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            return None
        picked_seats = tuple(int(seat) for seat in answer)
        if not picked_seats:
            return None
        frame.data[_JIXI_SEATS] = picked_seats
    seats = tuple(
        int(seat) for seat in frame.data[_JIXI_SEATS] if int(seat) in legal
    )
    if not seats:
        return None
    if not frame.data.get(_JIXI_STARTED):
        frame.data[_JIXI_STARTED] = True
        host.start_use(
            pure_virtual_card(state, "snatch"),
            source=owner,
            targets=seats,
            use_timing=Timing.TURN_END,
        )
        return "stay"
    return None


JIXI_FLOW = SkillFlow(name="shi_dengai_jixi", steps=(), effect=_jixi_effect)
"""【急袭】的零步流水线：[是否发动] → 手写弃牌 / 选座 → 虚拟顺手牵羊。"""

_JIXI = SkillDef(
    skill_id=JIXI,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # 本回合「你使用牌指定的其他目标」的簿记（强制、静默、不公告）。
        Hook(
            Timing.USE_ON_USE,
            handler=_jixi_note_use,
            condition=_jixi_use_condition,
            forced=True,
            bookkeeping=True,
        ),
        # 每个角色的回合结束（非锁定、要问「是否发动」）。
        Hook(
            Timing.TURN_END,
            flow=JIXI_FLOW,
            condition=_jixi_condition,
        ),
    ),
    requirement=(
        "一名角色的回合结束时，若场上存在本回合你使用过牌指定为目标的其他角色，"
        "你可以弃置当前回合角色的一张牌，然后选择其中任意名本回合成为过你牌目标的角色，"
        "你视为使用一张指定这些角色为目标且无距离限制的【顺手牵羊】。"
    ),
    step_requirements={
        "discard": "弃置当前回合角色的一张牌",
        "target": "选择其中任意名本回合成为过你牌目标的角色",
    },
)
"""势邓艾【急袭】：TURN_END 触发 + 手写弃牌 / 选座 + 多目标虚拟【顺手牵羊】。"""


def bingshi_qi_skill_definitions() -> tuple[SkillDef, ...]:
    """兵势篇-奇包（势邓艾）的非 A 族技能定义（【凿险】+【急袭】）。

    【屯田】是 A 族，定义由 :func:`sgs.skills.active.active_skill_definitions` 产出，
    不在这张表里；本模块只导出它的 id 与「伤害类卡牌」判据。
    """
    return (_ZAOXIAN, _JIXI)

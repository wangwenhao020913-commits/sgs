"""谋攻篇-知包·谋田豫【震袭】（背水批·票 02；关键词「背水」的第二个载体）。

数据面住 ``heroes.mou_gong_zhi.json``（``pack_id = mou_gong_zhi``，本批新建的包）。

牌面权威 = 用户录入 `D:\\SGS_HEROS\\谋攻篇-知包\\谋田豫\\技能.txt`（逐字）：

    震袭
    　每回合限一次，当你使用【杀】指定目标后，你可选择一项：
    　1. 弃置其至多X张手牌（X为你与其的距离）；
    　2. 移动其场上的一张牌。
    　若其的体力值大于你或者其为全场体力值最高的角色，则你可以背水。

    扬师
    　锁定技，当你受到伤害后，若你的攻击范围内包含所有其他角色，则你从牌堆中获得一张【杀】；
      否则，你的攻击范围+1。

**本模块只落【震袭】**。【扬师】命中 E2（`attack_range()` 没有座位级加式）⇒ 按用户
2026-12-04 的裁定**摘出**到票 03（`03-attack-range-and-permanent-bonus.md`，与「永久手牌
上限」词条 + 两个座位组件一起）；数据表暂只声明震袭一条，票 03 落地时补第二行。

读法（票 02 §1 + 用户 2026-12-04 的四条裁定）：

- 时机 = ``USE_AFTER_DESIGNATE_TARGET``（"指定目标后"；该时机**一次使用只派发一次**，
  ``targets`` 是整表）⇒ 多目标【杀】要问"这张【杀】的哪一个目标"（单目标不问）。
- 「每回合限一次」= ``_TURN_USED`` 位（界夏侯惇【清俭】先例），复位点是回合末。
- 选项闭集**只列此刻能执行的**（用户 Q13）：① 要其有手牌；② 要其场上有牌且**至少有一个
  合法目的地**；**背水**除了前置之外还要求**两项都能执行**（用户：「其中一项不可执行时，
  不能背水」）。两项都不可执行 ⇒ 连"是否发动"都不问。
- 背水：**没有代价**（牌面只写「则你可以背水」，没有「背水：你…」子句）；段序 = ① → ②。
- ①②的"其"= 本次【杀】的目标之一；②的目的地 = **另一名角色**（≠ 其，含谋田豫自己）的
  对应区域，合法性照【谦逊】效果② 的既有裁定（L1745 / qunying 票 01 Q14 = A）：
  装备牌 ⇒ 目的地的同槽必须为空且该槽未废除；判定牌 ⇒ 目的地判定区不得已有同名牌。
- ②的两次点选都是**牌桌直选**（用户 Q10：「先选择要移动的牌（场上牌直接点选），再选择
  符合的目标（场上角色直接点选…）」）。
- **不翻 `preactivated`**：① 读的是别人的手牌（隐藏面），清单渲不出（`shapes.md` §4 准入表）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import SkillType, hero_skill_id
from sgs.effects import (
    CarrierKind,
    behavior_for,
    distance,
    is_slash,
    locate,
)
from sgs.resolution import Frame
from sgs.state import (
    SEALED_ZONE_JUDGE,
    GameState,
    MoveReason,
    SelectionSpec,
    Zone,
    ZoneRef,
    zone_sealed,
)
from sgs.timing import Timing

from .beishui import beishui_id, beishui_options, run_beishui
from .catalog import (
    MATCH_OWNER_KEY,
    Hook,
    SkillDef,
    mark_skill_used_this_turn,
    skill_used_this_turn,
)
from .flow import SkillFlow, zero_step_effect

__all__ = [
    "MOU_TIANYU",
    "ZHENXI",
    "ZHENXI_BEISHUI",
    "ZHENXI_DISCARD",
    "ZHENXI_MOVE",
    "ZHENXI_OPTIONS",
    "mou_gong_zhi_skill_definitions",
]

MOU_TIANYU = "mou_tianyu"
"""武将 id（数据面 = ``heroes.mou_gong_zhi.json`` 的唯一条目）。"""

ZHENXI = hero_skill_id(MOU_TIANYU, "zhenxi")
"""【震袭】的全限定技能 id。"""

ZHENXI_DISCARD = "zhenxi:1"
ZHENXI_MOVE = "zhenxi:2"
ZHENXI_BEISHUI = beishui_id("zhenxi")

ZHENXI_OPTIONS: tuple[str, ...] = (ZHENXI_DISCARD, ZHENXI_MOVE)
"""两项的选项 id（顺序 = 牌面序 = 背水时的结算序）。"""

_TARGET_DONE = "zhenxi_target"
"""帧私有：这一次选中的目标（多目标时才问；重入不重问）。"""

_CHOICE_DONE = "zhenxi_choice"
"""帧私有：选项步的答案（重入不重问）。"""

_MARKED = "zhenxi_marked"
"""帧私有：「本回合已用」位已经落过。"""

_DISCARD_PICK = "zhenxi_discard_pick"
"""帧私有：选项① 选中的那些手牌。"""

_MOVE_CARD = "zhenxi_move_card"
"""帧私有：选项② 选中的那张场上牌。"""

_MOVE_DEST = "zhenxi_move_dest"
"""帧私有：选项② 选中的目的地座位。"""

_DONE = "zhenxi_done"
"""帧私有：各段已完成（键后缀 = 段名）。"""

_ASK_ZHENXI_DISCARD = "hero.mou_tianyu.zhenxi.discard"
"""手写询问位置：选项① 弃置其手牌（``ask_selection`` 的询问位置，逐处唯一）。"""

_ASK_ZHENXI_MOVE = "hero.mou_tianyu.zhenxi.move"
"""手写询问位置：选项② 选它场上的那张牌。"""

_REQUIREMENT = (
    "每回合限一次，当你使用【杀】指定目标后，你可选择一项：1. 弃置其至多X张手牌"
    "（X为你与其的距离）；2. 移动其场上的一张牌。若其的体力值大于你或者其为全场体力值"
    "最高的角色，则你可以背水。"
)


def _field_cards(state: GameState, seat: int) -> tuple[int, ...]:
    """「其场上」的牌 = 装备区 + 判定区（账本 L1141「场上的牌 ⇒ 全场装备 + 判定区」）。"""
    player = state.player(int(seat))
    return (*player.equip, *player.judge)


def _move_destinations(state: GameState, source: int, card_id: int) -> tuple[int, ...]:
    """选项② 的"目的地座位"池：**另一名**角色的对应区域（照【谦逊】效果② 的三条合法性）。

    「另一名」= 与**牌的当前持有者**不同的存活角色（含谋田豫自己）——与 qunying 票 01
    Q14 = A 同一条口径，不另发明。
    """
    card = state.card(card_id)
    holder = state.player(int(source))
    in_judge = card_id in holder.judge
    effective = state.virtual_judge.get(card_id, card)
    destinations: list[int] = []
    for other in state.players:
        if not other.alive or int(other.seat) == int(source):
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
                state.virtual_judge.get(item, state.card(item)).type
                == effective.type
                for item in other.judge
            ):
                continue
        destinations.append(int(other.seat))
    return tuple(destinations)


def _move_executable(state: GameState, seat: int) -> bool:
    """选项② 此刻能不能执行：其场上有牌，且**至少一张**有合法目的地。"""
    return any(
        _move_destinations(state, seat, card_id)
        for card_id in _field_cards(state, seat)
    )


def _beishui_precondition(state: GameState, owner: int, target: int) -> bool:
    """背水的前置：**其的体力值大于你** 或者 **其为全场体力值最高的角色**（含并列）。"""
    mine = int(state.player(int(owner)).hp)
    theirs = int(state.player(int(target)).hp)
    if theirs > mine:
        return True
    top = max(int(player.hp) for player in state.players if player.alive)
    return theirs >= top


def _executable_options(state: GameState, target: int) -> tuple[str, ...]:
    """只列**此刻能执行**的那几项（用户 Q13；顺序 = 牌面序）。"""
    executable: list[str] = []
    if state.player(int(target)).hand:
        executable.append(ZHENXI_DISCARD)
    if _move_executable(state, int(target)):
        executable.append(ZHENXI_MOVE)
    return tuple(executable)


def _zhenxi_options(state: GameState, owner: int, target: int) -> tuple[str, ...]:
    """闭集 = 能执行的项 +（前置成立且**两项都能执行**时）「背水」。"""
    executable = _executable_options(state, target)
    return beishui_options(
        executable,
        beishui=ZHENXI_BEISHUI,
        precondition=_beishui_precondition(state, owner, target),
        all_available=len(executable) == len(ZHENXI_OPTIONS),
    )


def _targets(state: GameState, frame: Frame, owner: int) -> tuple[int, ...]:
    """可选的"其"：本次【杀】的目标里**至少有一项能执行**的那些（座位序）。"""
    return tuple(
        int(seat)
        for seat in frame.data.get("targets", ())
        if state.player(int(seat)).alive and _executable_options(state, int(seat))
    )


def _zhenxi_condition(host: Any, frame: Frame) -> bool:
    """触发条件：本回合还没用过 ∧ 这一刀是**我**用的【杀】∧ 至少一个目标动得了。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    if frame.data.get("source") != owner:
        return False
    card = frame.data.get("card")
    if card is None or not is_slash(behavior_for(card)):
        return False
    if skill_used_this_turn(host.state, owner, ZHENXI):
        return False
    return bool(_targets(host.state, frame, owner))


def _choose_target(host: Any, frame: Frame, owner: int) -> Any:
    """「其」= 这张【杀】的目标之一；只有一个候选时**不问**（直提态）。"""
    cached = frame.data.get(_TARGET_DONE)
    if cached is not None:
        return int(cached)
    candidates = _targets(host.state, frame, owner)
    if not candidates:
        return None
    if len(candidates) == 1:
        frame.data[_TARGET_DONE] = candidates[0]
        return candidates[0]
    answer = host.ask_option(
        frame,
        owner,
        Timing.USE_AFTER_DESIGNATE_TARGET,
        skill_id=f"{ZHENXI}:target",
        options=tuple(f"seat:{seat}" for seat in candidates),
        optional=False,
    )
    if host.suspended(answer):
        return "stay"
    target = int(str(answer.choice).split(":", 1)[1])
    frame.data[_TARGET_DONE] = target
    return target


def _choose_option(host: Any, frame: Frame, owner: int, target: int, options: Any) -> Any:
    """选项步：闭集现算（只列能执行的项，前置成立时多一条「背水」）。"""
    cached = frame.data.get(_CHOICE_DONE)
    if cached is not None:
        return str(cached)
    answer = host.ask_option(
        frame,
        owner,
        Timing.USE_AFTER_DESIGNATE_TARGET,
        skill_id=f"{ZHENXI}:option",
        options=tuple(options),
        optional=False,
    )
    if host.suspended(answer):
        return "stay"
    choice = str(answer.choice)
    frame.data[_CHOICE_DONE] = choice
    return choice


def _segment_discard(host: Any, frame: Frame, target: int) -> Any:
    """选项①：弃置其至多 X 张手牌（X = 你与其的距离；隐藏面；「至多」可放弃 ⇒ 0 张）。"""
    done_key = f"{_DONE}:discard"
    if frame.data.get(done_key):
        return None
    picked = frame.data.get(_DISCARD_PICK)
    if picked is None:
        owner = int(frame.data["skill_owner"])
        limit = max(int(distance(host.state, owner, target)), 1)
        slots, cards = host.selection_face(target, (Zone.HAND,), reveal_hand=False)
        if not cards:
            frame.data[done_key] = True
            return None
        answer = host.ask_selection(
            frame,
            owner=_ASK_ZHENXI_DISCARD,
            key=f"zhenxi:discard:{frame.data.get('cursor', 0)}",
            actor=owner,
            timing=Timing.USE_AFTER_DESIGNATE_TARGET,
            spec=SelectionSpec(
                zones=(Zone.HAND,), total=(1, limit), optional=True
            ),
            face=(slots, cards),
        )
        if host.suspended(answer):
            return "stay"
        picked = tuple(int(card) for card in answer)
        frame.data[_DISCARD_PICK] = picked
    frame.data[done_key] = True
    cards = tuple(
        card_id
        for card_id in picked
        if locate(host.state, card_id) == ZoneRef(Zone.HAND, target)
    )
    if not cards:
        return None
    return host.move_in_frame(
        frame,
        host.state.refs(cards),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=target,
        actor=int(frame.data["skill_owner"]),
    )


def _segment_move(host: Any, frame: Frame, target: int) -> Any:
    """选项②：移动其场上的一张牌 → **另一名**角色的对应区域（两次牌桌直选）。"""
    done_key = f"{_DONE}:move"
    if frame.data.get(done_key):
        return None
    card_id = frame.data.get(_MOVE_CARD)
    if card_id is None:
        slots, cards = host.selection_face(
            target, (Zone.EQUIP, Zone.JUDGE), reveal_hand=True, seats=(int(target),)
        )
        movable = tuple(
            item for item in cards if _move_destinations(host.state, target, item)
        )
        kept = [
            (slot, item) for slot, item in zip(slots, cards, strict=True) if item in movable
        ]
        if not kept:
            frame.data[done_key] = True
            return None
        answer = host.ask_selection(
            frame,
            owner=_ASK_ZHENXI_MOVE,
            key=f"zhenxi:move:{frame.data.get('cursor', 0)}",
            actor=int(frame.data["skill_owner"]),
            timing=Timing.USE_AFTER_DESIGNATE_TARGET,
            spec=SelectionSpec(
                zones=(Zone.EQUIP, Zone.JUDGE),
                total=(1, 1),
                optional=False,
                # 用户 2026-12-04：②的那一步必须是**牌桌直选**（可移动的牌红框高亮），
                # 不在提示区铺选项 —— 判据 = 投影载荷带 `spec.seats` ⇒ 前端
                # `candidates.js:isPublicZonePick` 命中，牌桌槽位本身成为选择面。
                seats=(int(target),),
            ),
            face=(
                tuple(slot for slot, _ in kept),
                tuple(item for _, item in kept),
            ),
        )
        if host.suspended(answer):
            return "stay"
        picked = tuple(int(item) for item in answer)
        if not picked:
            frame.data[done_key] = True
            return None
        card_id = picked[0]
        frame.data[_MOVE_CARD] = card_id
    dest = frame.data.get(_MOVE_DEST)
    if dest is None:
        destinations = _move_destinations(host.state, target, int(card_id))
        if not destinations:
            frame.data[done_key] = True
            return None
        answer = host.ask_option(
            frame,
            int(frame.data["skill_owner"]),
            Timing.USE_AFTER_DESIGNATE_TARGET,
            skill_id=f"{ZHENXI}:to",
            options=tuple(f"seat:{seat}" for seat in destinations),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        dest = int(str(answer.choice).split(":", 1)[1])
        frame.data[_MOVE_DEST] = dest
    if int(dest) not in _move_destinations(host.state, target, int(card_id)):
        frame.data[done_key] = True
        return None
    frame.data[done_key] = True
    in_judge = int(card_id) in host.state.player(target).judge
    product = host.state.virtual_judge.get(int(card_id))
    control = host.move_in_frame(
        frame,
        host.state.refs((int(card_id),)),
        to_zone=ZoneRef(Zone.JUDGE if in_judge else Zone.EQUIP, int(dest)),
        reason=MoveReason.LOSE,
        owner=target,
        actor=int(frame.data["skill_owner"]),
    )
    if control == "stay":
        return "stay"
    if in_judge and product is not None:
        # 判定区 → 判定区的**移动**要保持产物（与【谦逊】效果② 同一条，qunying 报障第 5 条）。
        host.state.virtual_judge[int(card_id)] = product
    return None


def _zhenxi(host: Any, frame: Frame) -> Any:
    """段机：选目标（多目标时）→ 选项步 → 按「背水」约定跑段序。"""
    owner = int(frame.data["skill_owner"])
    target = _choose_target(host, frame, owner)
    if target == "stay":
        return "stay"
    if target is None:
        return None
    options = _zhenxi_options(host.state, owner, int(target))
    if not options:
        return None
    chosen = _choose_option(host, frame, owner, int(target), options)
    if chosen == "stay":
        return "stay"
    if chosen is None:
        return None
    if not frame.data.get(_MARKED):
        frame.data[_MARKED] = True
        mark_skill_used_this_turn(host.state, owner, ZHENXI)
    return run_beishui(
        host,
        frame,
        chosen=str(chosen),
        options=ZHENXI_OPTIONS,
        cost=None,
        effects={
            ZHENXI_DISCARD: lambda h, f: _segment_discard(h, f, int(target)),
            ZHENXI_MOVE: lambda h, f: _segment_move(h, f, int(target)),
        },
    )


ZHENXI_FLOW = SkillFlow(name="zhenxi", steps=(), effect=zero_step_effect(_zhenxi))
"""【震袭】的零步流水线：整条段机住 :func:`_zhenxi`（与【霆威】同一姿态）。"""

_ZHENXI = SkillDef(
    skill_id=ZHENXI,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.USE_AFTER_DESIGNATE_TARGET,
            flow=ZHENXI_FLOW,
            condition=_zhenxi_condition,
        ),
    ),
    requirement=_REQUIREMENT,
)


def mou_gong_zhi_skill_definitions() -> tuple[SkillDef, ...]:
    """谋攻篇-知包在本批的声明（只有【震袭】；【扬师】随票 03 追加）。"""
    return (_ZHENXI,)

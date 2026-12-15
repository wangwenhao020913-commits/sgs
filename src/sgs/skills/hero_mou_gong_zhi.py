"""谋攻篇-知包·谋田豫【震袭】【扬师】（背水批·票 02 / 票 03）。

数据面住 ``heroes.mou_gong_zhi.json``（``pack_id = mou_gong_zhi``，票 02 新建的包）。

牌面权威 = 用户录入 `D:\\SGS_HEROS\\谋攻篇-知包\\谋田豫\\技能.txt`（逐字）：

    震袭
    　每回合限一次，当你使用【杀】指定目标后，你可选择一项：
    　1. 弃置其至多X张手牌（X为你与其的距离）；
    　2. 移动其场上的一张牌。
    　若其的体力值大于你或者其为全场体力值最高的角色，则你可以背水。

    扬师
    　锁定技，当你受到伤害后，若你的攻击范围内包含所有其他角色，则你从牌堆中获得一张【杀】；
      否则，你的攻击范围+1。

【震袭】= 票 02 落地。【扬师】原先命中 E2（``attack_range()`` 没有座位级加式）被摘出，
随票 03（``03-attack-range-and-permanent-bonus.md``）落地；同一张票给框架补了
``Player.attack_range_bonus`` / ``Player.permanent_hand_limit_bonus`` 两格座位加式、
两条唯一写入口与两个座位组件（「攻击距离永久+N」/「手牌上限永久+N」）。

读法（票 02 §1 + 用户 2026-12-04 的四条裁定；【震袭】）：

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

读法（票 03 §4 + 票 02 §2；【扬师】）：

- 时机 = ``DAMAGE_AFTER_TAKE``（「受到伤害后」；界华雄【耀武】是同族锁定技先例），
  ``per_point=False`` ⇒ **每次伤害事件一次**（牌面无「1 点」限定词）。
- 锁定技 ⇒ 不问"是否发动"：``locked=True`` + ``Hook.forced=True``，一个控件都不铺。
- 条件自校持有者（``MATCH_OWNER_KEY == frame.data["target"]``）——派发环遍历每个存活玩家
  的实例，漏掉它 = 任何人挨打、谋田豫涨范围（票 13 的同型缺陷）。
- 两分支**互斥**、按牌面序先判后加：攻击范围**包含所有其他存活角色** ⇒ 从牌堆获得一张
  【杀】（「获得」走 :meth:`Engine.take_named_card_from_deck`，``MoveReason.PUT``、均匀
  随机；牌名按**族**派生，不手抄）；否则 ⇒ 攻击范围 +1
  （:meth:`Engine.add_attack_range_bonus`，**永久累计**，用户 2026-12-04 裁"永久"）。
- 牌堆里一张【杀】都没有 ⇒ 分支①**该次不发生**（不洗牌堆、不取弃牌堆、**不判平局**，
  账本 L1627 的 Q3 = A）。``take_named_card_from_deck`` **不幂等** ⇒ 帧私有完成位先落再取。
- 两分支的可见效果各公告一次（``announce_skill``；分支①只在**真取到**时公告）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Color, Kingdom, SkillType, hero_skill_id
from sgs.effects import (
    CandidateScope,
    CarrierKind,
    Modifier,
    ModifierPoint,
    attack_range,
    behavior_for,
    distance,
    is_slash,
    locate,
    targets_within_attack_range,
)
from sgs.resolution import Frame
from sgs.state import (
    SEALED_ZONE_JUDGE,
    GameState,
    MoveReason,
    NamedCardRequest,
    SelectionSpec,
    Zone,
    ZoneRef,
    zone_sealed,
)
from sgs.timing import Timing

from .beishui import beishui_id, beishui_options, run_beishui
from .catalog import (
    MATCH_OWNER_KEY,
    BadgeKind,
    Hook,
    SkillDef,
    SkillInstance,
    instance_key,
    mark_skill_used_this_turn,
    resolve_instances,
    skill_used_this_turn,
)
from .flow import SkillFlow, zero_step_effect
from .virtual import pure_virtual_card, single_conversion, source_available

__all__ = [
    "MOU_LIUBEI",
    "MOU_TIANYU",
    "YANGSHI",
    "ZHANGWU",
    "ZHENXI",
    "ZHENXI_BEISHUI",
    "ZHENXI_DISCARD",
    "ZHENXI_MOVE",
    "ZHENXI_OPTIONS",
    "jijiang_mou_pending_seats",
    "jijiang_mou_pending_seats_of",
    "mou_gong_zhi_skill_definitions",
    "zhangwu_colours",
    "zhangwu_recipients",
    "zhangwu_record_recipient",
    "zhangwu_slash_count",
]

MOU_TIANYU = "mou_tianyu"
"""武将 id（数据面 = ``heroes.mou_gong_zhi.json`` 的唯一条目）。"""

ZHENXI = hero_skill_id(MOU_TIANYU, "zhenxi")
"""【震袭】的全限定技能 id。"""

YANGSHI = hero_skill_id(MOU_TIANYU, "yangshi")
"""【扬师】的全限定技能 id。"""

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
    if host.cancelled(answer):
        # 应答者已阵亡、窗口外 ⇒ 取消不是 Pass：不选目标，整段收口
        # （dead-actor-in-flight 票 01 的 Cancelled 哨兵）。
        return None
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
    if host.cancelled(answer):
        # 同上：取消不是空选，选项步整段收口。
        return None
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
        if host.cancelled(answer):
            # 取消不是"弃 0 张"：记号落定、不搬牌，整段收口。
            frame.data[done_key] = True
            return None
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
        if host.cancelled(answer):
            # 取消不是空选：记号落定、不搬牌，整段收口。
            frame.data[done_key] = True
            return None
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
        if host.cancelled(answer):
            # 同上：目的地这一步被取消 ⇒ 整段收口，不移动任何牌。
            frame.data[done_key] = True
            return None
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


# ---------------------------------------------------------------------------
# 扬师（背水批·票 03；锁定技 + 强制伤害后钩子，两分支互斥）
#
# 牌面逐字（用户录入，同上）：
#   锁定技，当你受到伤害后，若你的攻击范围内包含所有其他角色，则你从牌堆中获得一张【杀】；
#   否则，你的攻击范围+1。
#
# 形状 = `shapes.md` §2「零步流水线」那一行的**锁定技变体**：牌面写「锁定技」时形状不变、
# 但那一问不发（`locked=True`，派发环的 forced 分支直接跑回调）⇒ 机械形态落「锁定技」格，
# 不必造 `SkillFlow`。样板 = 界华雄【耀武】（`damage_after.py` 的 `DamageAfterSkill(..., locked=True)`）。
# ---------------------------------------------------------------------------

_YANGSHI_DONE = "yangshi_done"
"""帧私有：这一次伤害事件的【扬师】已经结算过（重入不重跑）。

分支判定与"取到没有"都在第一次进入时定格：`take_named_card_from_deck` **不幂等**，
而攻击范围可能在挂起期间被别的效果改掉（G9 的"判据在触发那一刻现算一次"）。
"""

_YANGSHI_REQUIREMENT = (
    "锁定技，当你受到伤害后，若你的攻击范围内包含所有其他角色，则你从牌堆中获得一张"
    "【杀】；否则，你的攻击范围+1。"
)


def _yangshi_slash_names(state: GameState) -> tuple[str, ...]:
    """牌堆检索用的**【杀】族牌名集合**：按行为表派生（普通 / 火 / 雷），不手抄牌名。

    与【勤政】的 ``_qinzheng_tiers`` 同一条纪律（`tests/test_card_family_sites.py`）：
    「是不是【杀】」读 :func:`~sgs.effects.is_slash` 的**族**判据（属性杀 / 转化产物
    一视同仁），牌名取当前内容包的 ``CardRef.name``（取牌入口按显示名匹配）。
    """
    names: list[str] = []
    for card in state.cards:
        if is_slash(behavior_for(card)) and card.name not in names:
            names.append(card.name)
    return tuple(names)


def _yangshi_covers_everyone(state: GameState, owner: int) -> bool:
    """「你的攻击范围内包含**所有其他角色**」：每个其他存活角色的距离 ≤ 攻击范围。

    自己不算（规则 §17.3 L1696–L1699「攻击范围内的目标不含自己」）；死者不算（账本
    「全场」只看存活）。没有其他存活角色 ⇒ 真空成立。判据在**触发那一刻**现算一次，
    重入由 :data:`_YANGSHI_DONE` 冻结分支（挂起期间攻击范围变了也不二次判定）。
    """
    reach = attack_range(state, owner)
    for player in state.players:
        seat = int(player.seat)
        if seat == owner or not player.alive:
            continue
        if distance(state, owner, seat) > reach:
            return False
    return True


def _yangshi_condition(host: Any, frame: Frame) -> bool:
    """「当**你**受到伤害后」：受伤者必须是技能持有者（``MATCH_OWNER_KEY`` 自校）。

    锁定技不问"是否发动"，但派发环仍逐实例求条件——条件恒真就等于"任何人挨打、谋田豫
    涨范围"（票 13 的同型缺陷，机械检查住
    ``tests/test_hero_catalog.py::test_every_conditional_hook_goes_false_when_the_owner_is_someone_else``）。
    """
    del host
    return frame.data.get(MATCH_OWNER_KEY) == frame.data.get("target")


def _announce_yangshi(host: Any, owner: int) -> None:
    """表现层公告一次**可见效果**（不进记录流）；测试替身没有这条入口时静默跳过。"""
    announce = getattr(host, "announce_skill", None)
    if announce is not None:
        announce(owner, YANGSHI)


def _yangshi(host: Any, frame: Frame) -> Any:
    """锁定技：覆盖全场 ⇒ 领一张【杀】；否则攻击范围 **+1**（永久）。两分支互斥。

    帧私有完成位**先落再取**：取牌请求不幂等（每次调用抽一次签、搬一张牌），搬牌还可能
    内联派发「获得牌后」钩子并挂起——重入必须读到"已结算"而不是再抽一次。分支①取不到
    【杀】时该次不发生（不判平局、不洗牌堆），也**不公告**（可见效果没发生）；但会发一条
    私有的「区域中指定牌不足，获取失败」（FW02 / F1：只给本人看，不进记录流）。
    搜索面仍是**纯牌堆**（``zones=(Zone.DECK,)``）——不因为统一反馈而多出弃牌堆兜底。
    """
    if frame.data.get(_YANGSHI_DONE):
        return None
    owner = int(frame.data["skill_owner"])
    covers = _yangshi_covers_everyone(host.state, owner)
    frame.data[_YANGSHI_DONE] = True
    if covers:
        taken = host.request_named_cards(
            frame,
            NamedCardRequest(
                names=_yangshi_slash_names(host.state),
                zones=(Zone.DECK,),
                to_seat=owner,
            ),
        )
        if taken:
            _announce_yangshi(host, owner)
        return None
    host.add_attack_range_bonus(owner, 1)
    _announce_yangshi(host, owner)
    return None


_YANGSHI = SkillDef(
    skill_id=YANGSHI,
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.DAMAGE_AFTER_TAKE,
            handler=_yangshi,
            forced=True,
            condition=_yangshi_condition,
        ),
    ),
    requirement=_YANGSHI_REQUIREMENT,
)


# ---------------------------------------------------------------------------
# 谋攻篇-知包·谋刘备【激将】（mou-gong-zhi-mouliubei 票 01）：主公技
#
# 牌面（用户 `技能.txt` 逐字；OL 现行文本）：
#
#   激将
#     主公技，出牌阶段结束时，你可以选择一名角色，令一名攻击范围内含有其且体力值不小于你的
#     其他蜀势力角色选择一项：1.视为对其使用一张【杀】；2.跳过下一个出牌阶段。
#
# 口径（用户 2026-12-06 签；`01-mou-liubei.md` §4 / §10.4）：
#   - 「一名角色」**含自己**；「攻击范围内含有其」在"其 = 该盟友自己"时**不算**
#     （`targets_within_attack_range` 天然排除自己）；
#   - 选项 1 的【杀】由**被选中的盟友**视为使用（使用次数 / 距离 / 伤害来源都按盟友算）；
#   - 选项 2 = 该座位**下一个回合开始时**置跳过位（`TURN_START` 强制簿记钩子调
#     `Engine.skip_play_phase`；不能在 `PHASE_PLAY_START` 写——那一步在派发钩子**之前**
#     就把跳过位 pop 掉了）；
#   - 「欠一次跳过」画成**被欠座位**上的标签「跳过出牌阶段」（用户 Q9 点名要组件）。
# ---------------------------------------------------------------------------

JIJIANG_MOU = hero_skill_id("mou_liubei", "jijiang")
"""谋刘备【激将】的全限定技能 id（数据面 = `heroes.mou_gong_zhi.json`）。"""

_JIJIANG_MOU_SKIP_SHIFT = 64
"""`skill_state` 里"欠一次跳过出牌阶段"的座位位段起始位（位 64..71 = 座位 0..7）。

既有位段到 57（奋音 56..57，`:data:`~sgs.skills.hero_xiuli._FENYIN_COLOR_SHIFT`）为止；
58..63 是夹在两个座位位段之间的空闲位，放不下 8 位座位位段 ⇒ 本技能从 64 起，**72 起是
【章武】**（`:data:`_ZHANGWU_RECORD_SHIFT` = 72..79 受益者 / 80..81 颜色 / 82..85 出杀次数，
票 03）。作用域 = **整局**（不进 `_PHASE_STATE_MASK` / `_TURN_USED`），与"下一个回合"的语义一致。
"""

_JIJIANG_MOU_SKIP_BITS = 0xFF << _JIJIANG_MOU_SKIP_SHIFT

JIJIANG_MOU_SLASH = "jijiang_mou:slash"
JIJIANG_MOU_SKIP = "jijiang_mou:skip"
"""盟友二选一的选项 id（文案住 `options.js:OPTION_LABELS`，逐字取牌面）。"""

_JIJIANG_MOU_ASK_TARGET = f"{JIJIANG_MOU}.seat"
"""手写询问位置：第一步"选择一名角色"（`seat:N` 选项）。"""

_JIJIANG_MOU_ASK_ALLY = f"{JIJIANG_MOU}.ally"
"""手写询问位置：第二步"选择一名…其他蜀势力角色"。"""

_JIJIANG_MOU_ASK_CHOICE = f"{JIJIANG_MOU}.choice"
"""手写询问位置：第三步**由盟友回答**的二选一。"""

_JIJIANG_MOU_TARGET_KEY = "jijiang_mou:target"
_JIJIANG_MOU_ALLY_KEY = "jijiang_mou:ally"
_JIJIANG_MOU_CHOICE_KEY = "jijiang_mou:choice"
_JIJIANG_MOU_DONE_KEY = "jijiang_mou:done"
"""帧私有游标：三步各一个 + 收尾位（重入既不重问、也不重复使用 / 置位）。"""


def jijiang_mou_pending_seats(state: GameState, owner: int) -> frozenset[int]:
    """``owner`` 的【激将】已经欠下、还没兑现的"跳过出牌阶段"座位集合（投影的标签读它）。"""
    return _jijiang_mou_skip_seats(state, _jijiang_mou_state_key(state, owner))


def jijiang_mou_pending_seats_of(
    state: GameState, instance: SkillInstance
) -> frozenset[int]:
    """同一个位段的读口，**实例由调用方解析好**（整桌一次的那档构造器用）。

    与 :func:`jijiang_mou_pending_seats` 逐位同判据，差别只在"实例从哪儿来"：那条按
    ``owner`` 现解析一遍全桌，这条直接吃调用方已经拿到的 :class:`SkillInstance`
    （``resolve_instances`` 给的存活实例，按内容键缓存但仍要构造键 + 走派生层）。

    为什么需要它：座位标签**每个采样**都要画，一次采样里"每个座位问一遍、每个候选持有者
    再各解析一遍全桌"是 8 × 8 = 64 次解析（8 人局实测 66 次/采样）。整桌一次的那档
    （``BadgeScope.TABLE``）把持有点一次找齐，于是这里每次采样只剩一次 ``instance_key``。
    """
    return _jijiang_mou_skip_seats(state, instance_key(instance))


def _jijiang_mou_skip_seats(state: GameState, key: str | None) -> frozenset[int]:
    """位段读口（唯一实现）：``key is None``（实例不在解析里）⇒ 空集。"""
    if key is None:
        return frozenset()
    flags = int(state.skill_state.get(key, 0)) >> _JIJIANG_MOU_SKIP_SHIFT
    return frozenset(seat for seat in range(8) if flags >> seat & 1)


def _jijiang_mou_state_key(state: GameState, owner: int) -> str | None:
    for instance in resolve_instances(state):
        if instance.owner == owner and instance.skill_id == JIJIANG_MOU:
            return instance_key(instance)
    return None


def jijiang_mou_mark_skip(state: GameState, owner: int, seat: int) -> None:
    key = _jijiang_mou_state_key(state, owner)
    if key is not None and 0 <= seat < 8:
        state.skill_state[key] = int(state.skill_state.get(key, 0)) | (
            1 << (_JIJIANG_MOU_SKIP_SHIFT + seat)
        )


def _jijiang_mou_clear_skip(state: GameState, owner: int, seat: int) -> None:
    key = _jijiang_mou_state_key(state, owner)
    if key is None or key not in state.skill_state:
        return
    remaining = int(state.skill_state[key]) & ~(1 << (_JIJIANG_MOU_SKIP_SHIFT + seat))
    if remaining:
        state.skill_state[key] = remaining
    else:
        del state.skill_state[key]


def _jijiang_mou_qualified_ally(
    state: GameState, owner: int, ally: int, target: int
) -> bool:
    """`ally` 能不能被"令"去打 `target`：其他蜀势力 ∧ 体力 ≥ 你 ∧ 攻击范围含目标。

    「其 = 该盟友自己」**不算**（用户 Q7②）：`targets_within_attack_range` 只列**其他**
    存活角色，故"目标就是盟友自己"天然不成立。
    """
    if ally == owner:
        return False
    player = state.player(ally)
    if not player.alive or player.kingdom is not Kingdom.SHU:
        return False
    if int(player.hp) < int(state.player(owner).hp):
        return False
    return target in targets_within_attack_range(state, ally)


def jijiang_mou_ally_pool(
    state: GameState, owner: int, target: int
) -> tuple[int, ...]:
    """第二步的池：能对 `target` 出手的其他蜀势力角色（座位序）。"""
    return tuple(
        player.seat
        for player in state.players
        if _jijiang_mou_qualified_ally(state, owner, int(player.seat), int(target))
    )


def _jijiang_mou_target_pool(state: GameState, owner: int) -> tuple[int, ...]:
    """第一步的池：**至少有一个合格盟友能打到**的存活角色（含自己）。

    这样"选完目标之后第二步的池为空"永远不会发生（不会出现"选了目标却没人能被令"）。
    """
    return tuple(
        player.seat
        for player in state.players
        if player.alive and jijiang_mou_ally_pool(state, owner, int(player.seat))
    )


def _jijiang_mou_end_condition(host: Any, frame: Frame) -> bool:
    """「出牌阶段结束时」：这是**自己的**出牌阶段结束（阶段体帧的 ``source`` = 当前回合角色），
    且此刻至少有一个"目标 + 盟友"的组合（否则连"是否发动"都不问）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    source = frame.data.get("source")
    if owner is None or source is None or int(source) != int(owner):
        return False
    return bool(_jijiang_mou_target_pool(host.state, int(owner)))


def _jijiang_mou_end(host: Any, frame: Frame) -> Any:
    """主公技的三步：选角色 → 选蜀势力盟友 → **盟友**二选一 → 执行。"""
    owner = int(frame.data[MATCH_OWNER_KEY])
    state = host.state
    if frame.data.get(_JIJIANG_MOU_DONE_KEY):
        return None
    target = frame.data.get(_JIJIANG_MOU_TARGET_KEY)
    if target is None:
        pool = _jijiang_mou_target_pool(state, owner)
        if not pool:
            frame.data[_JIJIANG_MOU_DONE_KEY] = True
            return None
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_END,
            skill_id=_JIJIANG_MOU_ASK_TARGET,
            options=tuple(f"seat:{seat}" for seat in pool),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 持有者已阵亡、窗口外：这一问没有发生 ⇒ 停在本段，不记目标。
            return None
        target = int(str(answer.choice).split(":", 1)[1])
        frame.data[_JIJIANG_MOU_TARGET_KEY] = target
    ally = frame.data.get(_JIJIANG_MOU_ALLY_KEY)
    if ally is None:
        pool = jijiang_mou_ally_pool(state, owner, int(target))
        if not pool:
            frame.data[_JIJIANG_MOU_DONE_KEY] = True
            return None
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_END,
            skill_id=_JIJIANG_MOU_ASK_ALLY,
            options=tuple(f"seat:{seat}" for seat in pool),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 同上：盟友这一问没有发生 ⇒ 停在本段，不记盟友。
            return None
        ally = int(str(answer.choice).split(":", 1)[1])
        frame.data[_JIJIANG_MOU_ALLY_KEY] = ally
    choice = frame.data.get(_JIJIANG_MOU_CHOICE_KEY)
    if choice is None:
        answer = host.ask_option(
            frame,
            int(ally),
            Timing.PHASE_PLAY_END,
            skill_id=_JIJIANG_MOU_ASK_CHOICE,
            options=(JIJIANG_MOU_SLASH, JIJIANG_MOU_SKIP),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 盟友已阵亡、窗口外：这一问没有发生 ⇒ 不记选择、不使用【杀】。
            return None
        choice = str(answer.choice)
        frame.data[_JIJIANG_MOU_CHOICE_KEY] = choice
    frame.data[_JIJIANG_MOU_DONE_KEY] = True
    if choice == JIJIANG_MOU_SKIP:
        jijiang_mou_mark_skip(state, owner, int(ally))
        return None
    host.start_use(
        pure_virtual_card(state, "slash"),
        source=int(ally),
        targets=(int(target),),
        use_timing=Timing.PHASE_PLAY_END,
    )
    # **让出控制权**（与势赵云【摧锋】`hero_bingshi._cuifeng_effect` 同形）：本条是
    # `PHASE_PLAY_END` 派发环里的一条候选——返回 ``None`` 会让派发环以为"这条已经跑完"、
    # 在同一次派发里接着问下一个候选（如韬·曹操【倡义】），把它的 `SKILL_ACTIVATION` 压到
    # 那张【杀】的 USE 帧之上（2026-12-15 魔·关羽窗口扫出的同型缺陷）。返回 ``"stay"`` 让
    # 引擎把这次派发挂起，等【杀】整次使用结算完（USE / RESOLVE 帧出栈）后重入本 handler
    # （重入时 `_JIJIANG_MOU_DONE_KEY` 已为真 ⇒ 直接收尾），下一个候选才轮得到。
    return "stay"


def _jijiang_mou_tick_condition(host: Any, frame: Frame) -> bool:
    """「该座位下一个回合开始时」= 当前回合角色正是欠着一次跳过的那个座位。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    source = frame.data.get("source")
    if owner is None or source is None:
        return False
    return int(source) in jijiang_mou_pending_seats(host.state, int(owner))


def _jijiang_mou_tick(host: Any, frame: Frame) -> Any:
    """兑现"跳过下一个出牌阶段"：在**回合开始时**写跳过位（早于 `_phase_play_start` 的 pop）。"""
    owner = int(frame.data[MATCH_OWNER_KEY])
    seat = int(frame.data["source"])
    _jijiang_mou_clear_skip(host.state, owner, seat)
    host.skip_play_phase(seat)
    return None


_JIJIANG_MOU = SkillDef(
    skill_id=JIJIANG_MOU,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.LORD,
    hooks=(
        Hook(
            Timing.PHASE_PLAY_END,
            condition=_jijiang_mou_end_condition,
            handler=_jijiang_mou_end,
        ),
        Hook(
            Timing.TURN_START,
            condition=_jijiang_mou_tick_condition,
            handler=_jijiang_mou_tick,
            forced=True,
            bookkeeping=True,
        ),
    ),
    badge=BadgeKind.WINDOW,
    requirement=(
        "出牌阶段结束时，你可以选择一名角色，令一名攻击范围内含有其且体力值不小于你的其他"
        "蜀势力角色选择一项：1.视为对其使用一张【杀】；2.跳过下一个出牌阶段。"
    ),
    step_requirements={
        "seat": "选择一名角色（可以选自己）",
        "ally": "选择一名攻击范围内含有该角色、且体力值不小于你的其他蜀势力角色",
        "choice": "选择一项：视为对其使用一张【杀】 / 跳过下一个出牌阶段",
    },
)


# ---------------------------------------------------------------------------
# 谋攻篇-知包·谋刘备【章武】（锁定技，mou-gong-zhi-mouliubei 票 03）
#
# 牌面（用户 `技能.txt` 逐字；OL 现行文本）：
#
#   章武
#     锁定技，①你或一名因“仁德”获得过牌的角色杀死角色后，你摸三张牌。
#     ②一名因“仁德”获得过牌的角色死亡后，你的蓄力点上限减半（向上取整）且你的出【杀】次数
#       和攻击范围+1，然后你选择一种颜色，本局游戏你此颜色的手牌只能当作【杀】（黑色为
#       雷【杀】，红色为火【杀】）使用或打出。
#
# 用户 2026-12-06 的裁定（`03-zhangwu.md` §0 后那张表）：
#   - Q2「杀死」= `killer`（致死伤害的来源 ∧ 来源 ≠ 死者）：失去体力 / 技能直接致死 /
#     自杀 / 无来源伤害都不算（F2 已把 `killer` 抬成全模式）；
#   - Q3 颜色句三条作用面全认：只手牌、连响应窗口的原用途一起封、**手牌里的装备牌**也不能
#     置入装备区（= 只封"原用途"，不挡弃置 / 重铸 / 交给别人）；
#   - Q4 产物**逐张**：每张同色手牌各当一张【杀】（单源转化，继承源牌花色 / 点数）；
#   - Q5 产物牌名**不要求**当前牌堆有实体牌（`standard_108` 没有火 / 雷杀实体牌，照样产出）；
#   - Q6 两色都选过仍照问；**可重复选同一色**（用户逐字：「连续选 3 次红色，选 0 次黑色也是
#     可以的」）；
#   - Q7 两张座位标签都要（「出【杀】次数永久+N」/「章武：红 / 黑手牌只能当作火 / 雷【杀】」）；
#   - Q8 AI 两色同值、按闭集序。
#
# 两条 `DEATH_AFTER` 钩子（同一 `SkillDef`）在派发环里是**同一个候选的两条 item**，按声明序
# 跑（`catalog._run_items`）——同一次死亡里 ①② 都成立时不会出现"先结哪一条"的面。
# ---------------------------------------------------------------------------

MOU_LIUBEI = "mou_liubei"
"""谋刘备的武将 id（数据面 = `heroes.mou_gong_zhi.json`）。"""

ZHANGWU = hero_skill_id(MOU_LIUBEI, "zhangwu")
"""【章武】的全限定技能 id。"""

_ZHANGWU_RECORD_SHIFT = 72
"""`skill_state` 里"仁德受益者"座位位段的起始位（位 72..79 = 座位 0..7，**本局不清**）。

为什么从 72 起：既有位段到 57（奋音 56..57，`hero_xiuli._FENYIN_COLOR_SHIFT`），58..63 是夹在
两个座位位段之间的空闲位（放不下 8 位），64..71 是【激将】的"欠跳过"（`_JIJIANG_MOU_SKIP_SHIFT`）
⇒ 只能往后放；`int` 无位宽上限，先例 = 慎行（位 32 起）/ 良助（36 起）的"段不够就往后挪"。

**作用域 = 整局**：不进 `_PHASE_STATE_MASK`、也不进 `_TURN_USED`（牌面是「获得过牌」不是
「本阶段获得过牌」，用户 2026-12-06 裁 D3）。
"""

_ZHANGWU_COLOUR_SHIFT = 80
"""已选颜色的两位（位 80 = 黑、81 = 红）。**可重复选同一色**（用户 Q6 逐字补充）。"""

_ZHANGWU_BLACK_BIT = 1 << _ZHANGWU_COLOUR_SHIFT
_ZHANGWU_RED_BIT = 1 << (_ZHANGWU_COLOUR_SHIFT + 1)

_ZHANGWU_COUNT_SHIFT = 82
"""「出【杀】次数 +N」的计数位段（位 82..85 = 0..15 次）。本局累计、回合末不清。"""

_ZHANGWU_COUNT_BITS = 0b1111 << _ZHANGWU_COUNT_SHIFT

ZHANGWU_BLACK = "zhangwu:black"
ZHANGWU_RED = "zhangwu:red"
"""选颜色那一步的两个选项 id（文案住 `tools/sgs_web/static/options.js:OPTION_LABELS`）。"""

_ZHANGWU_ASK_COLOUR = f"{ZHANGWU}.color"
"""手写询问位置：② 的「然后你选择一种颜色」（2 项按钮组；`step_requirements["color"]` 取它）。"""

_ZHANGWU_DREW_KEY = "zhangwu:drew"
_ZHANGWU_HALVED_KEY = "zhangwu:halved"
_ZHANGWU_COUNTED_KEY = "zhangwu:counted"
_ZHANGWU_RANGED_KEY = "zhangwu:ranged"
_ZHANGWU_COLOUR_KEY = "zhangwu:colour"
"""帧私有游标：① 的"已摸" + ② 的四步各一个（挂起续跑既不重做、也不漏做）。"""

_ZHANGWU_REQUIREMENT = (
    "锁定技，①你或一名因“仁德”获得过牌的角色杀死角色后，你摸三张牌。"
    "②一名因“仁德”获得过牌的角色死亡后，你的蓄力点上限减半（向上取整）且你的出【杀】次数"
    "和攻击范围+1，然后你选择一种颜色，本局游戏你此颜色的手牌只能当作【杀】（黑色为雷【杀】，"
    "红色为火【杀】）使用或打出。"
)


def _zhangwu_state_key(state: GameState, owner: int) -> str | None:
    """【章武】实例的 `skill_state` 键（**含失效实例**：失效 ≠ 失去，记录不该被清）。"""
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == owner and instance.skill_id == ZHANGWU:
            return instance_key(instance)
    return None


def _zhangwu_flags(state: GameState, owner: int) -> int:
    key = _zhangwu_state_key(state, owner)
    return 0 if key is None else int(state.skill_state.get(key, 0))


def zhangwu_record_recipient(state: GameState, owner: int, seat: int) -> None:
    """记一位"因仁德获得过牌的角色"（**写入者是【仁德】②**，位住章武实例、本局不清）。

    用户 2026-12-06 裁 D3：记录住技能侧。失效的章武也照样记（键在 `include_suppressed`
    口径下仍找得到）；章武**真的失去**时键不存在 ⇒ 静默不记。
    """
    if not 0 <= int(seat) < 8:
        return
    key = _zhangwu_state_key(state, owner)
    if key is None:
        return
    state.skill_state[key] = int(state.skill_state.get(key, 0)) | (
        1 << (_ZHANGWU_RECORD_SHIFT + int(seat))
    )


def zhangwu_recipients(state: GameState, owner: int) -> frozenset[int]:
    """本局从谋【仁德】②收到过牌的座位集合（①② 的条件都读它）。"""
    flags = _zhangwu_flags(state, owner)
    return frozenset(
        seat for seat in range(8) if flags >> (_ZHANGWU_RECORD_SHIFT + seat) & 1
    )


def zhangwu_colours(state: GameState, owner: int) -> frozenset[str]:
    """已选过的颜色（`"black"` / `"red"`；两色都选过 = 都在集合里）。"""
    flags = _zhangwu_flags(state, owner)
    found = set()
    if flags & _ZHANGWU_BLACK_BIT:
        found.add("black")
    if flags & _ZHANGWU_RED_BIT:
        found.add("red")
    return frozenset(found)


def zhangwu_slash_count(state: GameState, owner: int) -> int:
    """② 累计的「出【杀】次数 +N」（本局）。"""
    return (int(_zhangwu_flags(state, owner)) & _ZHANGWU_COUNT_BITS) >> _ZHANGWU_COUNT_SHIFT


def _zhangwu_add_colour(state: GameState, owner: int, choice: str) -> None:
    """置颜色位（**OR**：可重复选同一色；两色都选过 = 全手牌受限）。"""
    key = _zhangwu_state_key(state, owner)
    if key is None:
        return
    bit = _ZHANGWU_BLACK_BIT if choice == ZHANGWU_BLACK else _ZHANGWU_RED_BIT
    state.skill_state[key] = int(state.skill_state.get(key, 0)) | bit


def _zhangwu_bump_slash_count(state: GameState, owner: int) -> None:
    """本局计数 +1（4 位封顶 15；牌面最多触发 8 次，不会溢出）。"""
    key = _zhangwu_state_key(state, owner)
    if key is None:
        return
    flags = int(state.skill_state.get(key, 0))
    count = min(15, (flags & _ZHANGWU_COUNT_BITS) >> _ZHANGWU_COUNT_SHIFT) + 1
    state.skill_state[key] = (flags & ~_ZHANGWU_COUNT_BITS) | (count << _ZHANGWU_COUNT_SHIFT)


def _zhangwu_kill_condition(host: Any, frame: Frame) -> bool:
    """①：杀死者 = 我本人 **或** 一名仁德受益者（无 killer ⇒ 不是"杀死"）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    killer = frame.data.get("killer")
    if owner is None or killer is None:
        return False
    killer_seat = int(killer)
    return killer_seat == int(owner) or killer_seat in zhangwu_recipients(
        host.state, int(owner)
    )


def _zhangwu_death_condition(host: Any, frame: Frame) -> bool:
    """②：死者 ∈ 仁德受益者记录（死者永远不是持有者本人：仁德只给别人）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    dead = frame.data.get("target")
    if owner is None or dead is None or int(dead) == int(owner):
        return False
    return int(dead) in zhangwu_recipients(host.state, int(owner))


def _zhangwu_kill(host: Any, frame: Frame) -> Any:
    """①：摸三张（**游标先落、再摸**：摸牌会内联派发「获得牌后」并可能挂起）。"""
    owner = int(frame.data[MATCH_OWNER_KEY])
    if frame.data.get(_ZHANGWU_DREW_KEY):
        return None
    frame.data[_ZHANGWU_DREW_KEY] = True
    if host.draw_for_hand(frame, owner, 3) == "stay":
        return "stay"
    return None


def _zhangwu_death(host: Any, frame: Frame) -> Any:
    """②：上限减半 → 出【杀】次数 +1 → 攻击范围 +1 → 选一种颜色（牌面序，各带帧私有游标）。"""
    owner = int(frame.data[MATCH_OWNER_KEY])
    state = host.state
    if not frame.data.get(_ZHANGWU_HALVED_KEY):
        host.reduce_charge_cap(frame, owner)
        frame.data[_ZHANGWU_HALVED_KEY] = True
    if not frame.data.get(_ZHANGWU_COUNTED_KEY):
        _zhangwu_bump_slash_count(state, owner)
        frame.data[_ZHANGWU_COUNTED_KEY] = True
    if not frame.data.get(_ZHANGWU_RANGED_KEY):
        host.add_attack_range_bonus(owner, 1)
        frame.data[_ZHANGWU_RANGED_KEY] = True
    if frame.data.get(_ZHANGWU_COLOUR_KEY) is None:
        answer = host.ask_option(
            frame,
            owner,
            Timing.DEATH_AFTER,
            skill_id=_ZHANGWU_ASK_COLOUR,
            options=(ZHANGWU_BLACK, ZHANGWU_RED),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 持有者已阵亡、窗口外：这一问没有发生 ⇒ 不记颜色（前面三步已按牌面序落定）。
            return None
        choice = str(answer.choice)
        frame.data[_ZHANGWU_COLOUR_KEY] = choice
        _zhangwu_add_colour(state, owner, choice)
    return None


def _zhangwu_forbidden(state: GameState, ctx: Any, current: Any) -> Any:
    """颜色句的**禁令**半：已选颜色的**手牌**不能按原用途使用 / 打出（含响应窗口）。

    只管"使用 / 打出"这一路（`check_forbidden` 的读取面）：弃置 / 重铸 / 技能成本 /
    交给别人（仁德）都不经过它——用户 Q3 的三条作用面全按字面。
    """
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    colours = zhangwu_colours(state, ctx.subject)
    if not colours:
        return current
    if int(ctx.card.card_id) not in state.player(ctx.subject).hand:
        return current
    color = ctx.card.color
    if color is None:
        return current
    return True if color.value in colours else current


def _zhangwu_candidates(state: GameState, ctx: Any, current: Any) -> Any:
    """颜色句的**转化**半：已选颜色的手牌**逐张**当【杀】（黑 → 雷【杀】、红 → 火【杀】）。"""
    if ctx.card is not None or ctx.owner != ctx.subject:
        return current
    colours = zhangwu_colours(state, ctx.subject)
    if not colours:
        return current
    hand = tuple(state.player(ctx.subject).hand)
    scopes = (CandidateScope.PLAY, CandidateScope.RESPOND)
    found = list(current)
    by_colour: dict[str, list[int]] = {"black": [], "red": []}
    for card_id in hand:
        color = state.card(card_id).color
        if color is not None and color.value in by_colour:
            by_colour[color.value].append(card_id)
    if "red" in colours:
        found.extend(
            single_conversion(
                state,
                ctx,
                target_type_id="fire_slash",
                cards=tuple(by_colour["red"]),
                scopes=scopes,
            )
        )
    if "black" in colours:
        found.extend(
            single_conversion(
                state,
                ctx,
                target_type_id="thunder_slash",
                cards=tuple(by_colour["black"]),
                scopes=scopes,
            )
        )
    return tuple(found)


def _zhangwu_slash_count_limit(state: GameState, ctx: Any, current: Any) -> Any:
    """② 的「出【杀】次数 +N」：只给【杀】族加、加在链值上（`None` = 无限制 ⇒ 原样放过）。"""
    if current is None or ctx.owner != ctx.subject or ctx.card is None:
        return current
    if not is_slash(behavior_for(ctx.card)):
        return current
    bonus = zhangwu_slash_count(state, ctx.subject)
    if bonus <= 0:
        return current
    return int(current) + bonus


def _zhangwu_source_filter(
    state: GameState, seat: int, product: str, sources: tuple[int, ...]
) -> bool:
    """【章武】的 E2 来源谓词：**一张手牌、颜色与产物对应**（红 → 火【杀】、黑 → 雷【杀】）。

    与 :func:`_zhangwu_candidates` 同一份判据（``zhangwu_colours`` 是本回合已选颜色的唯一
    读口）；``product`` 在这里不是摆设——同一条技能的两种产物各自只认自己那一色的来源。
    """
    if len(sources) != 1:
        return False
    card_id = int(sources[0])
    if not source_available(state, (card_id,), state.player(int(seat)).hand):
        return False
    colours = zhangwu_colours(state, int(seat))
    expected = "red" if str(product) == "fire_slash" else "black"
    if expected not in colours:
        return False
    color = state.card(card_id).color
    return color is not None and color.value == expected


_ZHANGWU = SkillDef(
    skill_id=ZHANGWU,
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.DEATH_AFTER,
            condition=_zhangwu_kill_condition,
            handler=_zhangwu_kill,
            forced=True,
        ),
        Hook(
            Timing.DEATH_AFTER,
            condition=_zhangwu_death_condition,
            handler=_zhangwu_death,
            forced=True,
        ),
    ),
    modifiers=(
        Modifier(ModifierPoint.FORBIDDEN, _zhangwu_forbidden),
        Modifier(ModifierPoint.CANDIDATES, _zhangwu_candidates),
        Modifier(ModifierPoint.COUNT_LIMIT, _zhangwu_slash_count_limit),
    ),
    badge=BadgeKind.WINDOW,
    requirement=_ZHANGWU_REQUIREMENT,
    step_requirements={
        "color": "选择一种颜色（黑色为雷【杀】，红色为火【杀】）",
    },
    virtual_type_ids=("thunder_slash", "fire_slash"),
    virtual_source_filter=_zhangwu_source_filter,
    forced_conversion=True,
)
"""谋刘备【章武】：锁定技 + 两条 `DEATH_AFTER` 强制段 + 三条连续型修饰器（无 `SkillFlow`）。

**声明 `virtual_type_ids`**（2026-12-06 窗口报障后的修复）：引擎的 W4-fix-2 把**所有**转化
候选（`card.virtual_sources` 非空）从 `legal_actions` 里收回，只经"**声明了 `virtual_type_ids`
的技能的转化清单**"露出（`heroes.conversion_preactivations` 按
`_candidate_skill_ids` 分组，而后者对单源 bespoke 转化读的就是这个字段）。漏了它 ⇒ 候选在内部
池里存在、界面上**一条都点不到**，而 `FORBIDDEN` 已经按 Q3 把原用途封了 ⇒ 症状正是"选了颜色
之后这些手牌直接用不了"（实机报障）。

**声明 `forced_conversion=True`**（2026-12-06 用户追加裁定：「能否做成强制转化？像【武神】那样
在手牌显示转化后的样子」）：这条是"只能"型转化 ⇒ 手牌区把源牌**画成产物**（黑牌画成雷【杀】、
红牌画成火【杀】），点它就是走转化清单。它就是 H 族 `ConversionSkill.forced` 的散装版——本技能
的产物按牌色现算、塞不进那个静态的 `target_type_id`，故落 `SkillDef.forced_conversion`。
合法性不受它影响：原用途的封禁仍由上面的 `FORBIDDEN` 承担（用户 Q3 的三条作用面照旧）。
"""


def mou_gong_zhi_skill_definitions() -> tuple[SkillDef, ...]:
    """谋攻篇-知包的声明：【震袭】（票 02）+【扬师】（票 03）+ 谋刘备【激将】/【章武】（票 01 / 03）。"""
    return (_ZHENXI, _YANGSHI, _JIJIANG_MOU, _ZHANGWU)

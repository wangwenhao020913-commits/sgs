r"""一将成名-2015·曹叡：恢拓 / 明鉴 / 兴衰（yijiang-2015-caorui 票 01）。

牌面（OL 现行文本 = 用户素材 ``D:\SGS_HEROS\一将成名-2015\曹叡\技能.txt`` L11–L18 逐字）：

    恢拓　当你受到伤害后，你可以令一名角色进行一次判定，若结果为：红色，其回复1点体力；
         黑色，其摸X张牌（X为此次伤害的伤害值）。

    明鉴　出牌阶段限一次，你可以将所有手牌交给一名其他角色，然后该角色的下个回合：
         手牌上限+1、出牌阶段内使用“杀”的次数上限+1。

    兴衰　主公技，限定技，当你进入濒死状态时，你可以令其他魏势力角色依次选择是否令你
         回复1点体力。选择是的角色在此次濒死结算结束后受到1点伤害。

三条形状（``docs/agents/skill-authoring/shapes.md`` §2）：

- **恢拓** = 钩子 ``DAMAGE_AFTER_TAKE`` + 一步选座位流水线 + 提交点手写段机（判定 → 红 / 黑
  二分）。样板 = ``hero.caiwenji.bange``（同一步流水线只把成本步换成选座位步）；
- **明鉴** = A 族主动入口（声明住本模块、发动回调在 ``CATALOG`` 末尾登记）+ 一步选座位
  + 手写搬牌 + **标记自身效果**（「下个回合」的两条修饰器：``HAND_LIMIT_REPLACE`` /
  ``COUNT_LIMIT``；样板 = ``hero.shen_ganning.jieying_mark``）；
- **兴衰** = **主公技 + 限定技**（``skill_type = LIMITED`` ∧ ``lord_skill = True``；正交位见
  ``SkillDef.lord_skill``）+ ``NEAR_DEATH_ENTER`` 零步流水线（逐座问「是否」）+ 一处
  ``NEAR_DEATH_AFTER`` 的延时伤害。**延时段挂在「标记自身效果」上**：限定技的「整局已用」
  位在提交时就落，同一实例之后会被 ``_instance_used_once`` 跳过 ⇒ 第二段不能挂回 兴衰 自己。

用户 2026-12-16 签的口径（票面 §0.2，逐条写死）：

- Q1 = 甲：``SkillDef.lord_skill`` / ``HeroSkill.lord_skill`` 正交位 + 兴衰的延时段另换载体；
- Q2 = 甲：**全部问完**再回复（一手 FAQ）；Q3 = 甲：**一次** ``RECOVER`` 帧 ``amount = 是的人数``；
- Q4：场上没有其他魏势力角色 ⇒ **不产出候选**；Q5：伤害**无来源**；
- Q6：明鉴**没有手牌就不能发动**（不产出候选）；Q7：目标「下个回合」= 下一个实际进行的回合
  （翻面跳过顺延；增益到那个回合的 ``TURN_END``）；Q8：可叠加（标记 ``count`` 累加）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Color, SkillType, color_of_suit, hero_skill_id
from sgs.effects import (
    CarrierKind,
    Modifier,
    ModifierContext,
    ModifierPoint,
    behavior_for,
    is_slash,
)
from sgs.state import (
    ActivateSkill,
    FrameKind,
    GameState,
    MoveReason,
    Pass,
    Zone,
    ZoneRef,
    seats_from,
)
from sgs.timing import Timing

from .active import ActiveSkill, _activation_handler, _can_offer, _other_alive_seats
from .catalog import (
    MATCH_OWNER_KEY,
    SKILL_JUDGMENT_CARD_KEY,
    Hook,
    SkillDef,
    judgment_terminated,
    same_kingdom,
)
from .flow import FlowAnswers, PickSeats, SkillFlow

__all__ = [
    "CAORUI",
    "HUITUO",
    "HUITUO_FLOW",
    "MINGJIAN",
    "MINGJIAN_ACTIVATION",
    "MINGJIAN_FLOW",
    "MINGJIAN_MARK",
    "MINGJIAN_MARK_EFFECT",
    "XINGSHUAI",
    "XINGSHUAI_FLOW",
    "XINGSHUAI_MARK",
    "XINGSHUAI_MARK_EFFECT",
    "XINGSHUAI_YES",
    "yijiang_2015_skill_definitions",
]

CAORUI = "caorui"
"""曹叡的武将 id（数据面 ``heroes.yijiang_2015.json`` 的条目）。"""

HUITUO = hero_skill_id(CAORUI, "huituo")
MINGJIAN = hero_skill_id(CAORUI, "mingjian")
XINGSHUAI = hero_skill_id(CAORUI, "xingshuai")
MINGJIAN_MARK_EFFECT = hero_skill_id(CAORUI, "mingjian_mark")
XINGSHUAI_MARK_EFFECT = hero_skill_id(CAORUI, "xingshuai_mark")

MINGJIAN_MARK = "明鉴"
"""明鉴标记名（中文，与「营」/「北伐」同一姿态）。"""

XINGSHUAI_MARK = "兴衰"
"""兴衰的**延时段载体**标记名（只在本次濒死结算里存在，结算完即移去）。"""

XINGSHUAI_YES = "xingshuai:yes"
"""兴衰逐座那一问的选项 id（单选项 + Pass：界面走「提交 / 放弃」）。"""


# ---------------------------------------------------------------------------
# 【恢拓】：当你受到伤害后，令一名角色判定：红 ⇒ 其回复 1 点；黑 ⇒ 其摸 X 张
# ---------------------------------------------------------------------------

_HUITUO_REQUIREMENT = (
    "当你受到伤害后，你可以令一名角色进行一次判定，若结果为：红色，其回复1点体力；"
    "黑色，其摸X张牌（X为此次伤害的伤害值）"
)

_HUITUO_JUDGED = "huituo_judged"
"""帧私有：本帧的判定已经开过（重入不再压第二个 JUDGE 帧）。"""

_HUITUO_SUIT = "huituo_suit"
"""帧私有：判定牌的花色（红 / 黑二分，取完即弹）。"""

_HUITUO_DONE = "huituo_done"
"""帧私有：红 / 黑那一段已经压出（重入不重做）。"""


def _huituo_condition(host: Any, frame: Any) -> bool:
    """触发条件：**挨打的是持有者自己**（牌面「当你受到伤害后」）。

    ``DAMAGE_AFTER_TAKE`` 是帧外时机，任何角色挨打都会派发，故必须读
    :data:`~sgs.skills.catalog.MATCH_OWNER_KEY` 再与 ``frame["target"]`` 比
    （【御策】同一自校）。
    """
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    return frame.data.get("target") == owner


def _huituo_seats(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """座位步的池：**全部存活角色**（含自己；默认读法（二）①，账本 L1259）。"""
    del frame, owner, chosen
    return tuple(player.seat for player in state.players if player.alive)


def _huituo_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：选中的那名角色**进行一次判定** → 红 ⇒ 其回复 1 点体力；黑 ⇒ 其摸 X 张牌。

    X = **此次伤害的最终伤害值**（``frame.data["amount"]``，同界【悲歌】♥ 的 X，账本
    L2475）；无「1 点」限定词 ⇒ ``per_point=False``，一次伤害事件只触发一次（默认读法
    （三），账本 L1260）。三段各一个帧私有游标（判定 / 花色 / 收尾）：判定压 ``JUDGE``
    子帧、摸牌会内联挂起，重入既不重判也不重摸（G7）。
    """
    state = host.state
    owner = int(frame.data["skill_owner"])
    seats = tuple(int(seat) for seat in answers.get("seat", ()))
    if not seats:
        return None
    subject = seats[0]
    if not frame.data.get(_HUITUO_JUDGED):
        frame.data[_HUITUO_JUDGED] = True
        host.open_skill_judgment(frame, subject, HUITUO)
        return "stay"
    if judgment_terminated(frame):
        # 判定被【讨乱】一类终止（皇甫嵩票 02）：结果不生效 ⇒ 红 / 黑两段都不结算。
        frame.data[_HUITUO_DONE] = True
        return None
    if _HUITUO_SUIT not in frame.data:
        judge_card = frame.data.pop(SKILL_JUDGMENT_CARD_KEY, None)
        # 同帧的布尔结果只有本技能读（判定是刚开的、没有别人写），取完即弹。
        frame.data.pop("skill_result", None)
        frame.data[_HUITUO_SUIT] = None if judge_card is None else judge_card.suit
    if frame.data.get(_HUITUO_DONE):
        return None
    frame.data[_HUITUO_DONE] = True
    if not state.player(subject).alive:
        return None
    if color_of_suit(frame.data[_HUITUO_SUIT]) is Color.RED:
        host.push_frame(
            FrameKind.RECOVER,
            {
                "source": owner,
                "targets": (subject,),
                "card": None,
                "use_timing": frame.data.get("use_timing"),
                "amount": 1,
            },
            timing=Timing.RECOVER_VALUE,
        )
        return None
    x = max(0, int(frame.data.get("amount", 0)))
    if x:
        host.draw_for_hand(frame, subject, x)
    return None


HUITUO_FLOW = SkillFlow(
    name="huituo",
    steps=(PickSeats(lo=1, hi=1, pool=_huituo_seats, optional=False, key="seat"),),
    effect=_huituo_effect,
)
"""【恢拓】的一步清单（选一名角色）＋ 手写主体（判定与红 / 黑两支住 ``effect``）。"""

_HUITUO_DEF = SkillDef(
    skill_id=HUITUO,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(Timing.DAMAGE_AFTER_TAKE, flow=HUITUO_FLOW, condition=_huituo_condition),
    ),
    requirement=_HUITUO_REQUIREMENT,
    step_requirements={"seat": "令一名角色进行一次判定"},
)
"""【恢拓】= 受伤后钩子 + 一步选座位 + 手写段机（判定 → 红 / 黑）。"""


# ---------------------------------------------------------------------------
# 【明鉴】：出牌阶段限一次，交给一名其他角色所有手牌 → 其下个回合的两条加成
# ---------------------------------------------------------------------------

_MINGJIAN_REQUIREMENT = (
    "出牌阶段限一次，你可以将所有手牌交给一名其他角色，然后该角色的下个回合："
    "手牌上限+1、出牌阶段内使用“杀”的次数上限+1"
)

_MINGJIAN_CARDS = "mingjian_cards"
"""帧私有：发动时的手牌快照（重入不重读手牌）。"""

_MINGJIAN_GAVE = "mingjian_gave"
"""帧私有：整副手牌已经交出去（``move_in_frame`` 内联挂起后重入不重搬）。"""

_MINGJIAN_MARKED = "mingjian_marked"
"""帧私有：标记已经挂上（重入不重挂）。"""


def _mingjian_seats(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """座位步的池：**其他**存活角色（「一名其他角色」不含自己，账本 L1259 ②）。"""
    del frame, chosen
    return _other_alive_seats(state, owner)


def _mingjian_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：本阶段没用过 ∧ 自己有手牌 ∧ 场上还有别的存活角色（Q6）。"""
    if not _can_offer(state, ctx):
        return current
    if not state.player(ctx.subject).hand:
        return current
    if not _other_alive_seats(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _mingjian_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：把**全部手牌**交给目标（``PUT``），然后给目标挂「明鉴」标记。

    卡面两段：① 搬牌（会内联派发「失去牌后」钩子 ⇒ 先落游标再搬，照 ``active._give``）；
    ② 挂标记（标记自身效果带两条修饰器：手牌上限 +1 / 出杀次数上限 +1，只在**目标的下个
    回合**生效，见 :func:`_mingjian_hand_limit` / :func:`_mingjian_slash_limit`）。
    """
    state = host.state
    owner = int(frame.data["source"])
    seats = tuple(int(seat) for seat in answers.get("seat", ()))
    if not seats:
        return None
    target = seats[0]
    if not state.player(target).alive:
        return None
    if _MINGJIAN_CARDS not in frame.data:
        frame.data[_MINGJIAN_CARDS] = tuple(int(card_id) for card_id in state.player(owner).hand)
    cards = tuple(int(card_id) for card_id in frame.data[_MINGJIAN_CARDS])
    if cards and not frame.data.get(_MINGJIAN_GAVE):
        # 进度**先落、再搬牌**（移动挂起后重入不再搬第二遍；样板 = 界【遗计】effect）。
        frame.data[_MINGJIAN_GAVE] = True
        control = host.move_in_frame(
            frame,
            state.refs(cards),
            to_zone=ZoneRef(Zone.HAND, target),
            reason=MoveReason.PUT,
            owner=target,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    if not frame.data.get(_MINGJIAN_MARKED):
        frame.data[_MINGJIAN_MARKED] = True
        host.add_marker(
            frame,
            target,
            name=MINGJIAN_MARK,
            source_seat=owner,
            source_skill_id=MINGJIAN,
            effect=MINGJIAN_MARK_EFFECT,
            description="下个回合：手牌上限+1、出牌阶段内使用【杀】的次数上限+1",
        )
    return None


MINGJIAN_FLOW = SkillFlow(
    name="mingjian",
    steps=(PickSeats(lo=1, hi=1, pool=_mingjian_seats, optional=False, key="seat"),),
    effect=_mingjian_effect,
)
"""【明鉴】的一步清单（选一名其他角色）＋ 手写主体（搬全部手牌、挂标记）。"""

_MINGJIAN_DECL = ActiveSkill(
    CAORUI,
    "mingjian",
    _mingjian_offers,
    flow=MINGJIAN_FLOW,
    preactivated=True,
    requirement=_MINGJIAN_REQUIREMENT,
    step_requirements={"seat": "将所有手牌交给一名其他角色"},
)
"""【明鉴】的 A 族声明（翻预发动：首步座位、池恒非空）。"""

MINGJIAN_ACTIVATION = _activation_handler(_MINGJIAN_DECL)
"""【明鉴】的发动回调（由 ``catalog.py`` 末尾登记进 ``ACTIVATIONS``）。"""

_MINGJIAN_DEF = SkillDef(
    skill_id=MINGJIAN,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    modifiers=(Modifier(ModifierPoint.CANDIDATES, _mingjian_offers),),
    requirement=_MINGJIAN_REQUIREMENT,
    step_requirements=dict(_MINGJIAN_DECL.step_requirements or {}),
    preactivated=True,
    # 声明级**发动**流水线：A 族的 `flow` 由 `ACTIVE_SKILLS` 派生，本声明不在那张表里，
    # 故必须挂在定义上才会进 `preactivation.FLOWS`（清单 / 校验 / 预览三条路共用）。
    flow=MINGJIAN_FLOW,
)
"""【明鉴】的 ``SkillDef``（与 A 族同一份候选挂点；声明主体仍住 ``_MINGJIAN_DECL``）。"""


def _mingjian_buff_count(state: GameState, seat: int) -> int:
    """``seat`` 身上「明鉴」标记的总数（多次明鉴叠加 = count 累加，Q8）。"""
    total = 0
    for marker in state.player(seat).markers:
        if marker.name == MINGJIAN_MARK and marker.effect == MINGJIAN_MARK_EFFECT:
            total += int(marker.count)
    return total


def _mingjian_hand_limit(state: GameState, ctx: Any, current: Any) -> Any:
    """``HAND_LIMIT_REPLACE``：「该角色的下个回合，手牌上限 +1」（按标记数叠加）。

    主体 / 客体都是**该座位**（标记挂在他身上 ⇒ ``ctx.owner == ctx.subject``），且只在
    **当前回合角色就是他**时生效（这就是「下个回合」的口径：标记从曹叡的回合一直挂到
    目标的下个回合末，落点只在那个回合里读）。
    """
    if ctx.owner != ctx.subject:
        return current
    if state.turn_seat != ctx.owner:
        return current
    count = _mingjian_buff_count(state, int(ctx.owner))
    if not count:
        return current
    return current + count


def _mingjian_slash_limit(state: GameState, ctx: Any, current: Any) -> Any:
    """``COUNT_LIMIT``：「出牌阶段内使用【杀】的次数上限 +1」——只加【杀】族、只加该座位。

    无次数限制（【诸葛连弩】/【咆哮】）保持 ``None``——**不加**在 ``None`` 上（照【劫营】②）。
    """
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    if state.turn_seat != ctx.owner:
        return current
    if not is_slash(behavior_for(ctx.card)):
        return current
    count = _mingjian_buff_count(state, int(ctx.owner))
    if not count:
        return current
    if current is None:
        return None
    return int(current) + count


def _mingjian_expire_condition(host: Any, frame: Any) -> bool:
    """到期判据：**当前回合角色就是标记持有者** ∧ 身上还有「明鉴」标记（该回合末清掉）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    turn = frame.data.get("source")
    if owner is None or turn is None:
        return False
    if int(turn) != int(owner):
        return False
    return _mingjian_buff_count(host.state, int(owner)) > 0


def _mingjian_expire(host: Any, frame: Any) -> Any:
    """``TURN_END`` 强制段：移去该座位身上的「明鉴」标记（增益到那个回合结束为止）。"""
    owner = int(frame.data[MATCH_OWNER_KEY])
    for marker in tuple(host.state.player(owner).markers):
        if marker.name != MINGJIAN_MARK or marker.effect != MINGJIAN_MARK_EFFECT:
            continue
        host.remove_marker(
            frame,
            owner,
            name=marker.name,
            source_seat=marker.source_seat,
            source_skill_id=marker.source_skill_id,
        )
    return None


_MINGJIAN_MARK_DEF = SkillDef(
    skill_id=MINGJIAN_MARK_EFFECT,
    locked=False,
    # 载体单列一档：它不是任何角色"拥有"的技能（见 `CarrierKind.MARKER` 的 docstring）。
    carrier=CarrierKind.MARKER,
    skill_type=SkillType.NORMAL,
    modifiers=(
        Modifier(ModifierPoint.COUNT_LIMIT, _mingjian_slash_limit),
        Modifier(ModifierPoint.HAND_LIMIT_REPLACE, _mingjian_hand_limit),
    ),
    hooks=(
        Hook(
            Timing.TURN_END,
            handler=_mingjian_expire,
            condition=_mingjian_expire_condition,
            forced=True,
        ),
    ),
    requirement="下个回合：手牌上限+1、出牌阶段内使用【杀】的次数上限+1",
)
"""「明鉴」标记自身效果：两条修饰器 + 到期清扫（``TURN_END``）。"""


# ---------------------------------------------------------------------------
# 【兴衰】：主公技 + 限定技 —— 进入濒死时逐座问「是否」；濒死结算结束后延时伤害
# ---------------------------------------------------------------------------

_XINGSHUAI_REQUIREMENT = (
    "主公技，限定技，当你进入濒死状态时，你可以令其他魏势力角色依次选择是否令你"
    "回复1点体力。选择是的角色在此次濒死结算结束后受到1点伤害"
)

_XINGSHUAI_ASK = "是否令曹叡回复1点体力？"

_XINGSHUAI_ORDER = "xingshuai_order"
"""帧私有：这一次的受询问座位序（第一次入场定格，重入不重排）。"""

_XINGSHUAI_YES_KEY = "xingshuai_yes"
"""帧私有：答「是」的座位（**延时伤害那一段**读的就是它）。"""

_XINGSHUAI_NEXT = "xingshuai_next"
"""帧私有：逐座询问的游标（挂起续跑不重问）。"""

_XINGSHUAI_MARKED = "xingshuai_marked"
"""帧私有：延时段载体标记已经挂上（重入不重挂）。"""

_XINGSHUAI_RECOVERED = "xingshuai_recovered"
"""帧私有：回复那一帧已经压出（重入不重压）。"""

_XINGSHUAI_AFTER_INDEX = "xingshuai_after_index"
"""帧私有：延时段伤害的游标（逐座位各压一个 DAMAGE 帧）。"""


def _xingshuai_order(state: GameState, owner: int) -> tuple[int, ...]:
    """「其他魏势力角色」的**依次**序：从当前回合角色起逆时针、只留存活 ∧ 同魏 ∧ 不含自己。

    顺序读 ``GLOSSARY.md``「依次行动的起点与方向」的默认口径（= ``seats_from`` 的座位环），
    势力读 :func:`~sgs.skills.catalog.same_kingdom`。
    """
    return tuple(
        seat
        for seat in seats_from(state, state.turn_seat, len(state.players))
        if int(seat) != int(owner) and same_kingdom(state, int(owner), seat)
    )


def _xingshuai_condition(host: Any, frame: Any) -> bool:
    """触发条件：**进入濒死的是持有者自己** ∧ 场上还有别的魏势力角色（Q4：没有就不问）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    if frame.data.get("target") != owner:
        return False
    return bool(_xingshuai_order(host.state, int(owner)))


def _xingshuai_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：逐座问「是否令你回复 1 点体力」→ 全部问完 → 一次回复 N 点（Q2 / Q3 甲）。

    逐座询问的答案按 ``skill_id = hero.caorui.xingshuai:ask:<序号>`` 缓存（序号 = 座位在
    这一次的序里的下标），挂起重入既不重问也不跳过。全员答「否」⇒ 没有标记、没有回复帧。
    """
    del answers
    state = host.state
    owner = int(frame.data["skill_owner"])
    if _XINGSHUAI_ORDER not in frame.data:
        frame.data[_XINGSHUAI_ORDER] = _xingshuai_order(state, owner)
        frame.data[_XINGSHUAI_YES_KEY] = ()
        frame.data[_XINGSHUAI_NEXT] = 0
    order = tuple(int(seat) for seat in frame.data[_XINGSHUAI_ORDER])
    yes = tuple(int(seat) for seat in frame.data.get(_XINGSHUAI_YES_KEY, ()))
    index = int(frame.data.get(_XINGSHUAI_NEXT, 0))
    while index < len(order):
        seat = order[index]
        if not state.player(seat).alive:
            index += 1
            frame.data[_XINGSHUAI_NEXT] = index
            continue
        answer = host.ask_option(
            frame,
            seat,
            Timing.NEAR_DEATH_ENTER,
            skill_id=f"{XINGSHUAI}:ask:{index}",
            options=(XINGSHUAI_YES,),
            optional=True,
        )
        if host.suspended(answer):
            return "stay"
        if not host.cancelled(answer) and not isinstance(answer, Pass):
            yes = (*yes, seat)
            frame.data[_XINGSHUAI_YES_KEY] = yes
        index += 1
        frame.data[_XINGSHUAI_NEXT] = index
    count = len(yes)
    if not count:
        return None
    if not frame.data.get(_XINGSHUAI_MARKED):
        # **延时段载体**：限定技的「整局已用」位在提交时就落，之后 兴衰 自己的实例会被
        # `_instance_used_once` 跳过 ⇒ `NEAR_DEATH_AFTER` 那一段只能由这条标记自身效果
        # 产出（`carrier = MARKER`，不受技能失效 / 已用影响）。
        frame.data[_XINGSHUAI_MARKED] = True
        host.add_marker(
            frame,
            owner,
            name=XINGSHUAI_MARK,
            source_seat=owner,
            source_skill_id=XINGSHUAI,
            effect=XINGSHUAI_MARK_EFFECT,
            description="选择是的角色在此次濒死结算结束后受到1点伤害",
        )
    if not frame.data.get(_XINGSHUAI_RECOVERED):
        frame.data[_XINGSHUAI_RECOVERED] = True
        host.push_frame(
            FrameKind.RECOVER,
            {
                "source": owner,
                "targets": (owner,),
                "card": None,
                "use_timing": frame.data.get("use_timing"),
                "amount": count,
            },
            timing=Timing.RECOVER_VALUE,
        )
        return "stay"
    return None


XINGSHUAI_FLOW = SkillFlow(
    name="xingshuai",
    steps=(),
    effect=_xingshuai_effect,
)
"""【兴衰】的零步流水线：唯一的「是否发动」由钩子问，逐座询问 / 回复都住 ``effect``。"""

_XINGSHUAI_DEF = SkillDef(
    skill_id=XINGSHUAI,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.LIMITED,
    # **主公技**是与 skill_type 正交的一格（`skill_type = LIMITED` 装不下「主公技 + 限定技」）。
    lord_skill=True,
    hooks=(
        Hook(
            Timing.NEAR_DEATH_ENTER,
            flow=XINGSHUAI_FLOW,
            condition=_xingshuai_condition,
        ),
    ),
    requirement=_XINGSHUAI_REQUIREMENT,
    step_requirements={"ask": _XINGSHUAI_ASK},
)
"""【兴衰】= 进入濒死时的限定技（主公技 · 限定技），详见模块 docstring。"""


def _xingshuai_after_condition(host: Any, frame: Any) -> bool:
    """延时段触发条件：**这次濒死的是持有者自己** ∧ 本帧记着「是」的座位（同一 NEAR_DEATH 帧）。"""
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    if frame.data.get("target") != owner:
        return False
    return bool(frame.data.get(_XINGSHUAI_YES_KEY))


def _xingshuai_after_damage(host: Any, frame: Any) -> Any:
    """``NEAR_DEATH_AFTER`` 强制段：按座位序，对答「是」的座位各压一个**无来源** 1 点伤害帧。

    进度**先落、再压帧**（G7：伤害子帧会跑濒死 / 死亡，处理器会被重入）。全部结算完移去
    延时段标记（`_XINGSHUAI_AFTER_INDEX` 走完 ⇒ 那枚标记的使命也完了）。
    """
    owner = int(frame.data[MATCH_OWNER_KEY])
    yes = tuple(int(seat) for seat in frame.data.get(_XINGSHUAI_YES_KEY, ()))
    index = int(frame.data.get(_XINGSHUAI_AFTER_INDEX, 0))
    state = host.state
    while index < len(yes):
        seat = yes[index]
        index += 1
        frame.data[_XINGSHUAI_AFTER_INDEX] = index
        if not state.player(seat).alive:
            continue
        host.push_frame(
            FrameKind.DAMAGE,
            {
                "source": None,
                "targets": (seat,),
                "card": None,
                "use_timing": frame.data.get("use_timing"),
                "target": seat,
                "channel": None,
                "nature": None,
                "chain": False,
                "amount": 1,
            },
            timing=Timing.DAMAGE_DEAL,
        )
        return "stay"
    host.remove_marker(
        frame,
        owner,
        name=XINGSHUAI_MARK,
        source_seat=owner,
        source_skill_id=XINGSHUAI,
    )
    return None


_XINGSHUAI_MARK_DEF = SkillDef(
    skill_id=XINGSHUAI_MARK_EFFECT,
    locked=False,
    # 载体单列一档：它不是任何角色"拥有"的技能（见 `CarrierKind.MARKER` 的 docstring）。
    carrier=CarrierKind.MARKER,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.NEAR_DEATH_AFTER,
            handler=_xingshuai_after_damage,
            condition=_xingshuai_after_condition,
            forced=True,
        ),
    ),
    requirement="选择是的角色在此次濒死结算结束后受到1点伤害",
)
"""「兴衰」的**延时段载体**：`NEAR_DEATH_AFTER` 的强制段（无来源 1 点伤害）。"""


def yijiang_2015_skill_definitions() -> tuple[SkillDef, ...]:
    """一将成名-2015·曹叡的技能定义（由 :data:`sgs.skills.CATALOG` 末尾并入）。

    含两条**标记自身效果**定义（`carrier = MARKER`）：【明鉴】的「下个回合」加成与
    【兴衰】的延时段（它们不是任何角色"拥有"的技能，但必须是 `CATALOG` 的成员）。
    """
    return (_HUITUO_DEF, _MINGJIAN_DEF, _XINGSHUAI_DEF, _MINGJIAN_MARK_DEF, _XINGSHUAI_MARK_DEF)

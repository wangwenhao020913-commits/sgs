r"""SP武将组10 的武将技能：张翼【执义】（sp10-zhangyi 票 01）。

**牌面权威** = 用户素材 ``D:\SGS_HEROS\SP武将组10\张翼\技能.txt`` 逐字（与移动版 WIKI
「执义」页**逐字相同**；官网移动版的措辞是「若你于一个回合内使用或打出过基本牌，则本回合
的结束阶段…」——语义相同，只是把「本回合」写成了明文的"那个回合"）：

    执义　锁定技，一名角色的结束阶段，若你本回合使用或打出过基本牌，你选择一项：
          1.视为使用任意一张你本回合使用或打出过的基本牌；2.摸一张牌。

用户 2026-12-17 签的六条口径（票面 ``.scratch/sp10-zhangyi/issues/01-zhangyi.md`` §0.2）：

- **Q1 = 任一角色的结束阶段**：每个座位的结束阶段都评估（`PHASE_FINISH` 是每个座位都派发
  的帧外时机，阶段体帧的 ``source`` = 当前回合角色；本技能**故意不自校** ``source == owner``，
  与【尚俭】同形）。条件里的「本回合」= 正在结束的那个回合。
- **Q2 = 记录口径**：按**牌名**记（火【杀】≠【杀】）、含**打出**、含「视为使用 / 视为打出」
  的虚拟牌、作用域 = 当前回合（每个回合开始清零）。引擎侧没有现成的"本回合使用或打出过的
  牌名"：``Player.turn_card_entries`` 只记**使用**、且只存大类（不是牌名），
  ``Player.used_or_played_ever`` 只是整局计数 ⇒ 本模块用两条簿记钩子自己记（per-instance
  位段，见下）。
- **Q3 = 牌名池只列"此刻走得通完整使用规则"的**（账本 L1228 界【仁德】口径 + L1888 列全
  置灰）：【杀】族看目标池、【桃】仅自己且已受伤、【酒】仅自己且本回合未用过、【闪】在出牌
  阶段 / 结束阶段都没有"使用"这一档 ⇒ 恒不可用。用不了的牌名**列出来置灰**；只打过【闪】
  时选项 1 置灰、玩家只能摸一张。
- **Q4 = 结束阶段的牌型规则照常**：【桃】/【酒】/【杀】在**任一角色的**结束阶段都按该牌型的
  常规规则判（不额外加"只能自己的回合"）。账本 L1228 的延伸；一手无明文 ⇒ D1 边界，随 Q4 签。
- **Q5 = 不计次数**（``counts=False``，照【影箭】的先例）：非出牌阶段的"视为使用"不占出牌
  阶段的额度；账本 L1272 里【杀】的次数限制本来就只在自己出牌阶段当限制读。
- **Q6 = 素材**：立绘走素材盘 ``形象.jpg``；语音接 ``skill_audio/张翼_执义_1/2.mp3``，**阵亡 /
  胜利语音盘上没有** ⇒ 只发墨字。

形状（`docs/agents/skill-authoring/shapes.md` §2）：「帧外时机钩子 + 单步选项」+「手写主体」
+ 锁定技变体：

- 选项步 / 牌名步 = 流水线（`PickOption`，`show_disabled=True` 走"列出但置灰"通道）；
- 目标步（**仅杀族**）/ 使用 / 摸牌住 ``effect``（目标步的形状由所选牌名决定，排不进
  ``steps`` 的定长元组）；
- 锁定技 ⇒ 「是否发动」那一问不发，派发环的 forced 分支直接跑流水线（先例 = 董卓移动版
  【崩坏】）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import SkillType, basic_card_type_names, hero_skill_id
from sgs.effects import CarrierKind, behavior_for, check_count, check_targets, is_slash
from sgs.state import GameState
from sgs.timing import Timing

from .catalog import MATCH_OWNER_KEY, Hook, SkillDef, instance_key, resolve_instances
from .flow import FlowAnswers, PickOption, SkillFlow
from .virtual import pure_virtual_card

__all__ = [
    "ZHANGYI",
    "ZHIYI",
    "ZHIYI_FLOW",
    "zhangyi_skill_definitions",
    "zhiyi_used_types",
]

ZHANGYI = "zhangyi"
"""张翼的武将 id（数据表 ``heroes.sp10.json``；蜀 / 男 / 4 体力）。"""

ZHIYI = hero_skill_id(ZHANGYI, "zhiyi")
"""张翼【执义】的全限定技能 id（锁定技）。"""

# ===========================================================================
# per-instance 位段（登记在 `tests/test_hero_skill_state_bits.py` 的 `_BITS`）
#
# 作用域 = **一个回合**（不是阶段）：本回合使用 / 打出过的基本牌名各占一位，`TURN_START`
# 复位（与【尚俭】/【霜怀】同一写法；不进 `_PHASE_STATE_MASK`——那个掩码要等下一次出牌
# 阶段开始才清，会把"上一回合用过什么"带进下一回合）。位 194 起是本表的下一个空位
# （192..193 = 赵统赵广【翊赞】的本局发动次数）。
# ===========================================================================

_ZHIYI_BASIC_SHIFT = 194
"""基本牌名的位段起点（8 bit：本仓内容包的基本牌名恒 ≤ 8 个）。"""

_ZHIYI_BASIC_MASK = 0xFF << _ZHIYI_BASIC_SHIFT
"""本回合使用 / 打出过的基本牌名位段（清 / 读都走这一份）。"""

_ZHIYI_NAME_PREFIX = "zhiyi:"
"""牌名步的选项 id 前缀（``zhiyi:slash`` …）。

选项 id 带技能前缀：AI 的 ``_OPTION_VALUES`` 按 id 精确登记（界【仁德】用的是裸牌名 id，
本技能不往那张共享表里塞全局键）。
"""

_ZHIYI_OPTION_USE = "zhiyi:use"
_ZHIYI_OPTION_DRAW = "zhiyi:draw"
"""选项步的两个 id（文案逐字在 ``options.js:OPTION_LABELS``）。"""

_ZHIYI_BASIC_TYPES: tuple[str, ...] = (
    "slash",
    "dodge",
    "peach",
    "fire_slash",
    "thunder_slash",
    "wine",
)
"""牌名步只认这六个基本牌名（内容包缺的牌名由 :func:`zhiyi_used_types` 自然排除）。"""

_ZHIYI_NAME_TYPES: dict[str, str] = {
    _ZHIYI_NAME_PREFIX + type_id: type_id for type_id in _ZHIYI_BASIC_TYPES
}
"""牌名选项 id → 牌型 id。"""

_ZHIYI_REQUIREMENT = (
    "锁定技，一名角色的结束阶段，若你本回合使用或打出过基本牌，你选择一项："
    "1.视为使用任意一张你本回合使用或打出过的基本牌；2.摸一张牌"
)
"""【执义】的牌面逐字（用户素材；行末的「。」是排版标点，不进 ``requirement``）。"""

_ZHIYI_SEAT_ASK = f"{ZHIYI}:seat"
"""手写座位步的询问位置（每问一个身份，G8：不与选项步 / 牌名步共用缓存槽）。

名字刻意**不**以 ``_ASK_`` 开头：`tests/test_ask_points.py` 的那张表只管
``ask_selection(owner=…)`` 的调用点；``ask_option`` 的 ``skill_id`` 不是它的登记面。
"""

_ZHIYI_NAME_ASK = f"{ZHIYI}:name"
"""手写牌名步的询问位置（与选项步的 ``zhiyi:option`` 各问各的身份，G8）。"""

_ZHIYI_DRAWN_KEY = "zhiyi_drawn"
_ZHIYI_NAME_KEY = "zhiyi_name"
_ZHIYI_TARGET_KEY = "zhiyi_target"
_ZHIYI_USED_KEY = "zhiyi_used"
_ZHIYI_ANNOUNCED_KEY = "zhiyi_announced"
"""帧私有游标：已摸 / 已选牌名 / 已选目标 / 已发起这次"视为使用" / 演出已念。"""


# ---------------------------------------------------------------------------
# 状态读写（与 `sgs.skills.hero_sp12:_read` / `_write` 同一形态：按实例键读 / 写位）
# ---------------------------------------------------------------------------


def _state_key(state: GameState, seat: int, skill_id: str) -> str | None:
    """``(seat, skill_id)`` 的实例键；没有这条技能 ⇒ ``None``（失效 ≠ 失去）。"""
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == int(seat) and instance.skill_id == skill_id:
            return instance_key(instance)
    return None


def _read(state: GameState, seat: int, skill_id: str) -> int:
    key = _state_key(state, seat, skill_id)
    return 0 if key is None else int(state.skill_state.get(key, 0))


def _write(
    state: GameState,
    seat: int,
    skill_id: str,
    *,
    set_mask: int = 0,
    clear_mask: int = 0,
) -> None:
    """按位写一次（先清 ``clear_mask``、再或上 ``set_mask``；实例不在 ⇒ 零动作）。"""
    key = _state_key(state, seat, skill_id)
    if key is None:
        return
    value = (int(state.skill_state.get(key, 0)) & ~int(clear_mask)) | int(set_mask)
    if value:
        state.skill_state[key] = value
    else:
        state.skill_state.pop(key, None)


def _basic_index(state: GameState, type_id: str) -> int | None:
    """``type_id`` 在本内容包基本牌名表里的下标（不是基本牌 / 包外牌名 ⇒ ``None``）。

    位段与牌名的对应关系**按包现算**：`basic_card_type_names` 的顺序是数据文件的事实，
    同一局内恒定；查不到的 fail-closed 略过（不写位，也就不出现在牌名池里）。
    """
    names = basic_card_type_names(state.pack_id)
    try:
        return names.index(type_id)
    except ValueError:
        return None


def _zhiyi_mask(state: GameState, seat: int) -> int:
    return _read(state, seat, ZHIYI) & _ZHIYI_BASIC_MASK


def zhiyi_used_types(state: GameState, seat: int) -> tuple[str, ...]:
    """``seat`` **本回合**使用 / 打出过的基本牌**牌型 id**（按内容包数据序）。

    唯一读口：条件、牌名池、置灰判据与测试都读这一份（不在别处各拼一遍位段）。
    """
    mask = _zhiyi_mask(state, int(seat))
    if not mask:
        return ()
    return tuple(
        type_id
        for index, type_id in enumerate(basic_card_type_names(state.pack_id))
        if mask & (1 << (_ZHIYI_BASIC_SHIFT + index))
    )


def _zhiyi_usable(state: GameState, seat: int, type_id: str) -> bool:
    """这张**纯虚拟**的基本牌此刻走得通完整使用规则（账本 L1228 界【仁德】口径）。

    两条判据**委托**既有函数、不在技能里另抄一份：【次数】`check_count`（【酒】每回合一次；
    【杀】族只在自己出牌阶段当限制读 ⇒ 结束阶段恒放行）、【目标池】`check_targets`
    （【桃】满体力 / 【杀】没有可达目标 / 【闪】这类 0 目标牌 ⇒ 空池）。**不看阶段**：
    技能自己就是"此刻可以使用"的那条授权（Q4）。
    """
    card = pure_virtual_card(state, type_id)
    if check_count(state, seat, card):
        return False
    return bool(check_targets(state, seat, card))


# ---------------------------------------------------------------------------
# 三条簿记钩子：记「本回合使用 / 打出过的基本牌名」+ 每回合开始清零
# ---------------------------------------------------------------------------


def _zhiyi_note(host: Any, frame: Any) -> None:
    """``USE_ON_USE`` / ``PLAY_ON_PLAY`` 簿记段：把**本人**这次用的基本牌名写进位段。

    判据与【勤政】同一条：只自校 ``source == owner``，**不看区域 / 回合 / 牌名大类之外
    的任何东西**——装备区的牌当【杀】打出、转化产物、纯虚拟牌（视为使用）全算（账本
    L1670 / L1102）。条件不写在 ``Hook.condition`` 上：这两条钩子不服务"要不要问"，
    写在 handler 里就少两个探针声明。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or int(frame.data.get("source", -1)) != int(owner):
        return
    card = frame.data.get("card")
    type_id = getattr(card, "type", None)
    if not isinstance(type_id, str):
        return
    index = _basic_index(host.state, type_id)
    if index is None:
        return
    _write(
        host.state,
        int(owner),
        ZHIYI,
        set_mask=1 << (_ZHIYI_BASIC_SHIFT + index),
    )


def _zhiyi_reset(host: Any, frame: Any) -> None:
    """``TURN_START`` 簿记段：新回合开始 ⇒ 本回合的记录清零（含额外回合，同【尚俭】）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return
    _write(host.state, int(owner), ZHIYI, clear_mask=_ZHIYI_BASIC_MASK)


# ---------------------------------------------------------------------------
# 阶段体：选项步 / 牌名步 / 效果
# ---------------------------------------------------------------------------


def _zhiyi_condition(host: Any, frame: Any) -> bool:
    """触发条件：持有者存活 ∧ 本回合用 / 打出过基本牌。

    **故意不自校 ``source == owner``**：牌面写的是「一名角色的结束阶段」，每个座位的结束
    阶段都要评估（Q1）。持有者是我们判断"谁在发动"的事实（派发环按实例产出），
    换成别人后读的是别人的位段（0）⇒ 条件为假——探针的负断言因此照旧成立。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    seat = int(owner)
    if not host.state.player(seat).alive:
        return False
    return bool(_zhiyi_mask(host.state, seat))


def _zhiyi_options(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """选项步的两项**恒列出**（选项 1 用不了时由 ``disabled`` 置灰，Q3）。"""
    del state, frame, owner, answers
    return (_ZHIYI_OPTION_USE, _ZHIYI_OPTION_DRAW)


def _zhiyi_disabled(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """**此刻没有一张用得上的基本牌** ⇒ 选项 1 列出但置灰（不是删掉）。"""
    del frame, answers
    seat = int(owner)
    if any(_zhiyi_usable(state, seat, type_id) for type_id in zhiyi_used_types(state, seat)):
        return ()
    return (_ZHIYI_OPTION_USE,)


def _zhiyi_name_options(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """牌名步：本回合用过 / 打出过的**那些**牌名（牌面直选之前的闭集）。"""
    del frame, answers
    return tuple(
        _ZHIYI_NAME_PREFIX + type_id
        for type_id in zhiyi_used_types(state, int(owner))
        if type_id in _ZHIYI_BASIC_TYPES
    )


def _zhiyi_name_disabled(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """此刻**用不了**的牌名（列出来置灰；判据 = :func:`_zhiyi_usable`）。"""
    del frame, answers
    seat = int(owner)
    return tuple(
        _ZHIYI_NAME_PREFIX + type_id
        for type_id in zhiyi_used_types(state, seat)
        if type_id in _ZHIYI_BASIC_TYPES and not _zhiyi_usable(state, seat, type_id)
    )


def _zhiyi_announce(host: Any, frame: Any, owner: int) -> None:
    """演出：**选项被真的执行之后**念一句（墨字 + 语音），一次发动只念一次。

    判定点 = "玩家已经答了选项步"那一刻（`_zhiyi_effect` 在这之后才跑），故：

    - 选项步是 `optional=False`、没有 `Pass` ⇒ **不会**在读秒 / 放弃时念；
    - 流程在答案之前被取消（应答者阵亡一类）⇒ effect 根本进不来，也就不念；
    - 挂起续跑（选牌名 / 摸牌 / 使用）重入 ⇒ 帧私有 `_ZHIYI_ANNOUNCED_KEY` 挡住第二遍。

    这是"声明面写不出来、只能由 handler 按效果现数"的那一类公告（与【志继】/【魂姿】把
    `announce_skill` 写在 effect 首行同一条路）：`Hook.announce` 只回答"这条钩子跑完要不要
    公告"，而本技能要的是**选项执行时**——早于钩子跑完。引擎侧只写帧外缓冲（不进记录流、
    不消耗随机数），前端的技能事件通道照旧按 `seq` 释放。
    """
    if frame.data.get(_ZHIYI_ANNOUNCED_KEY):
        return
    frame.data[_ZHIYI_ANNOUNCED_KEY] = True
    announce = getattr(host, "announce_skill", None)
    if announce is not None:
        announce(owner, ZHIYI)


def _zhiyi_pick_name(host: Any, frame: Any, owner: int) -> Any:
    """牌名步（手写 `ask_option`）：本回合用过的那几张，用不了的**列出来置灰**。

    返回 `_ASKING` = 挂起；`None` = 没有可选项（这一问整体不出现）。返回字符串 = 选项 id。
    """
    picked = frame.data.get(_ZHIYI_NAME_KEY)
    if picked is not None:
        return str(picked)
    state = host.state
    options = _zhiyi_name_options(state, frame, owner, {})
    if not options:
        return None
    answer = host.ask_option(
        frame,
        owner,
        Timing.PHASE_FINISH,
        skill_id=_ZHIYI_NAME_ASK,
        options=options,
        optional=False,
        disabled=_zhiyi_name_disabled(state, frame, owner, {}),
    )
    if host.suspended(answer):
        return _ASKING
    if host.cancelled(answer):
        return None
    picked = str(answer.choice)
    if picked not in options:
        return None
    frame.data[_ZHIYI_NAME_KEY] = picked
    return picked


_ASKING = object()
"""手写段机的"这一次询问挂起了"哨兵（与引擎 `SUSPEND` 同义；技能层不深导引擎）。"""


def _zhiyi_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：**演出** →（选项 1 时）牌名 → 目标（仅杀族）→ 使用 / 摸牌。

    演出在选项被真的执行之后、后续询问之前（用户 2026-12-17 窗口口径：「执行执义选项时
    （非 pass）播放演出」）。重入：每个"已念 / 已摸 / 已选牌名 / 已发起"一个帧私有游标，
    子帧出栈后重入既不重念、也不重摸 / 重使用（G7）。
    """
    state = host.state
    owner = int(frame.data["skill_owner"])
    option = str(answers.get("option") or "")
    if option == _ZHIYI_OPTION_DRAW:
        _zhiyi_announce(host, frame, owner)
        if frame.data.get(_ZHIYI_DRAWN_KEY):
            return None
        frame.data[_ZHIYI_DRAWN_KEY] = True
        if host.draw_for_hand(frame, owner, 1) == "stay":
            return "stay"
        return None
    if option != _ZHIYI_OPTION_USE:
        return None
    # 没有一张用得上的牌名（不可达：选项步的 `disabled` 已经挡住）⇒ 连演出都不放。
    if not _zhiyi_name_options(state, frame, owner, {}):
        return None
    _zhiyi_announce(host, frame, owner)
    picked = _zhiyi_pick_name(host, frame, owner)
    if picked is _ASKING:
        return "stay"
    if picked is None:
        return None
    type_id = _ZHIYI_NAME_TYPES.get(picked)
    if type_id is None or type_id not in zhiyi_used_types(state, owner):
        return None
    card = pure_virtual_card(state, type_id)
    if not _zhiyi_usable(state, owner, type_id):
        return None
    if is_slash(behavior_for(card)):
        target = frame.data.get(_ZHIYI_TARGET_KEY)
        if target is None:
            pool = check_targets(state, owner, card)
            if not pool:
                return None
            answer = host.ask_option(
                frame,
                owner,
                Timing.PHASE_FINISH,
                skill_id=_ZHIYI_SEAT_ASK,
                options=tuple(f"seat:{seat}" for seat in pool),
                optional=False,
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                return None
            target = int(str(answer.choice).split(":", 1)[1])
            if target not in pool:
                return None
            frame.data[_ZHIYI_TARGET_KEY] = target
        targets = (int(target),)
    else:
        targets = (owner,)
    if frame.data.get(_ZHIYI_USED_KEY):
        return None
    frame.data[_ZHIYI_USED_KEY] = True
    host.start_use(
        card,
        source=owner,
        targets=targets,
        use_timing=Timing.PHASE_FINISH,
        counts=False,
    )
    return "stay"


ZHIYI_FLOW = SkillFlow(
    name="zhiyi",
    # 「选择一项」：牌面没有「可以」⇒ 两项必答、没有放弃出口（`optional=False`）。
    # 置灰走 `show_disabled`（列出来、画灰、校验器拒收），与【霜怀】/界【遗计】同一形态。
    # 牌名步**不在流水线里**：它排在"演出之后"（用户 2026-12-17 窗口口径），而 `steps`
    # 的语义是"发动里的定长步骤、全部答完才跑 effect"——演出要在选项一答完就放，故牌名 /
    # 目标 / 使用都住 effect（样板 = 界【仁德】的 `_jie_rende_effect`）。
    steps=(
        PickOption(
            options=_zhiyi_options,
            disabled=_zhiyi_disabled,
            show_disabled=True,
            optional=False,
            key="option",
        ),
    ),
    effect=_zhiyi_effect,
)
"""【执义】的流水线：选项 → 手写的 牌名 / 目标 / 使用 / 摸牌（演出在选项之后、牌名之前）。"""

_ZHIYI_DEF = SkillDef(
    skill_id=ZHIYI,
    # 牌面写「锁定技」⇒ 不问"是否发动"，派发环 forced 分支直接跑流水线（先例【崩坏】）。
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # 记录（簿记：静默、不进玩家可见面）
        Hook(
            Timing.USE_ON_USE,
            handler=_zhiyi_note,
            forced=True,
            bookkeeping=True,
        ),
        Hook(
            Timing.PLAY_ON_PLAY,
            handler=_zhiyi_note,
            forced=True,
            bookkeeping=True,
        ),
        # 每回合清零（簿记）
        Hook(
            Timing.TURN_START,
            handler=_zhiyi_reset,
            forced=True,
            bookkeeping=True,
        ),
        # 真效果（阶段体：任一角色的结束阶段）
        Hook(Timing.PHASE_FINISH, flow=ZHIYI_FLOW, condition=_zhiyi_condition),
    ),
    requirement=_ZHIYI_REQUIREMENT,
    step_requirements={
        "option": "选择一项：1.视为使用任意一张你本回合使用或打出过的基本牌；2.摸一张牌",
        "name": "选择一张你本回合使用或打出过的基本牌",
        "seat": "选择这张牌的目标",
    },
)
"""【执义】的完整声明（锁定技 + 三条簿记钩子 + 一条结束阶段钩子）。"""

ZHANGYI_SKILL_DEFS: tuple[SkillDef, ...] = (_ZHIYI_DEF,)
"""张翼的技能定义（由 :data:`sgs.skills.CATALOG` 末尾并入）。"""


def zhangyi_skill_definitions() -> tuple[SkillDef, ...]:
    """SP武将组10·张翼的技能定义。"""
    return ZHANGYI_SKILL_DEFS

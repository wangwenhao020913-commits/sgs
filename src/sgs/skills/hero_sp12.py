r"""SP武将组12 的武将技能：王元姬【谦冲】【尚俭】+ ☆【帷幕】（sp12-wangyuanji 票 01）。

**模块内的技能归属**（一条技能住哪一族，就住那个模块）：

- 【谦冲】= 本模块（派生两条 ☆ + `PHASE_PLAY_START` 的选项步 + 两条修饰器）；
- 【尚俭】= 本模块（`PHASE_FINISH` 的强制段 + 两条簿记钩子：本回合失去牌计数 / 回合开始清零）；
- ☆【帷幕】= 本模块（`TARGET_POOL` 修饰器；回调与贾诩移动版【帷幕】**同一份**
  ——``hero_lin._weimu_target_pool``，同文对不抄第二份）；
- ☆【明哲】= **D 族**（:mod:`sgs.skills.move_after` 的 `MoveAfterSkill` 工厂——与 SP诸葛瑾
  【明哲】逐字同文 ⇒ 同一条零步流水线与同一份触发判据，本模块只出数据面那一条 ☆ 条目）。

牌面权威 = **用户素材**（``D:\SGS_HEROS\SP武将组12\王元姬\技能.txt`` 逐字），两处一手差异按
用户 2026-12-16 的裁定落地（票 ``.scratch/sp12-wangyuanji/issues/01-wangyuanji.md`` §0.2）：

    谦冲　锁定技，若你的装备区的牌均为黑色，你视为拥有技能“帷幕”；若你的装备区的牌均为
          红色，你视为拥有技能“明哲”。出牌阶段开始时，若你不满足上述条件，你选择一种牌的
          类型，然后你于此阶段内使用此类型的牌无距离与次数限制。
    尚俭　锁定技，任一角色的结束阶段，若你于此回合失去的牌不大于你的体力值，你可以摸等同于
          失去数量的牌。
    ☆帷幕　锁定技，你不能成为黑色锦囊牌的目标。
    ☆明哲　当你于回合外因使用、打出或弃置而失去一张红色牌时，你可以摸一张牌。

用户 2026-12-16 签的五条口径（票面 §0.2）：

- **Q1 = 本阶段**（不是"本回合"）：② 的豁免从出牌阶段开始时起、到本阶段结束为止
  （``PHASE_PLAY_END`` 簿记段清零）。移动版官方攻略把这一句转写成「本回合」，OL 现行取前者。
- **Q2 = 本仓既有「失去牌」判据**（账本 §5.53，用户 2026-12-09 签认）：使用装备牌**不算**失去、
  被顶掉的旧装备算 1 张。移动版攻略的"使用装备牌也算"不作数——改它要动 10 条技能与 47 条金录像。
- **Q3 = 锁定技 + 强制摸牌**：牌面写锁定技（素材），实机是"满足条件直接摸 N 张、不问"。
- **Q4 = 「无次数限制」也解【酒】的每回合一次**：挂 ``COUNT_LIMIT`` 返回 ``None``（该大类的
  全部使用次数上限一起放开；依据 = 账本「『无次数限制』= §17.2 的 ② 档：可越上限、照常计次」）。
- **Q5 = 空装备区**：① 的两个条件**都不成立**（「均为」要求至少一张）、② 照常触发。一手 =
  移动版官方攻略（「如果王元姬装备区没有牌或者同时拥有黑红两种颜色，可以触发这个效果」）。

**三个显示组件**（用户点名，票面 §1.9 / §2.6）：座位标签走既有的 ``players[].hero_tags``
（``BadgeKind.WINDOW`` + ``sgs_web.projection.BADGE_PROVIDERS``），读口都在本模块的公开函数里
（``qianchong_chosen_type`` / ``shangjian_lost_count``）——投影**只取不判**、不重算位段。

**素材**：立绘 = 素材盘 ``形象.jpg``（``tools/build-portraits.py`` 只增不删）；**语音不接**——
``skill_audio`` 里王元姬名下只有「弓骑」（不是本将的技能），``SP武将组12/王元姬/台词/`` 是空目录、
``台词.txt`` 里一句台词都没有 ⇒ 本将只发墨字。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Category, Color, SkillType, card_category, hero_skill_id
from sgs.effects import CarrierKind, Modifier, ModifierContext, ModifierPoint
from sgs.resolution import Control, Frame
from sgs.state import GameState
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
    BadgeKind,
    DerivedSkill,
    Hook,
    SkillDef,
    instance_key,
    resolve_instances,
)
from .flow import FlowAnswers, PickOption, SkillFlow
from .hero_lin import _weimu_target_pool
from .move_after import lost_cards, move_event

__all__ = [
    "QIANCHONG",
    "QIANCHONG_FLOW",
    "QIANCHONG_TYPE_OPTIONS",
    "SHANGJIAN",
    "WANGYUANJI",
    "WANGYUANJI_MINGZHE",
    "WANGYUANJI_WEIMU",
    "qianchong_chosen_type",
    "shangjian_lost_count",
    "wangyuanji_skill_definitions",
]

WANGYUANJI = "wangyuanji"
"""王元姬的武将 id（数据表 ``heroes.sp12.json``；魏 / 女 / 3 体力）。"""

QIANCHONG = hero_skill_id(WANGYUANJI, "qianchong")
"""王元姬【谦冲】的全限定技能 id（锁定技）。"""

SHANGJIAN = hero_skill_id(WANGYUANJI, "shangjian")
"""王元姬【尚俭】的全限定技能 id（锁定技）。"""

WANGYUANJI_WEIMU = hero_skill_id(WANGYUANJI, "weimu")
"""王元姬 ☆【帷幕】的全限定技能 id（由【谦冲】① 视为拥有）。"""

WANGYUANJI_MINGZHE = hero_skill_id(WANGYUANJI, "mingzhe")
"""王元姬 ☆【明哲】的全限定技能 id（由【谦冲】① 视为拥有；定义住 D 族）。"""

# ===========================================================================
# per-instance 位段（登记在 `tests/test_hero_skill_state_bits.py` 的 `_BITS`）
#
# 两段都**不进** `_PHASE_STATE_MASK`：那个掩码要等**下一次**出牌阶段开始才清，而
# ① 谦冲② 的豁免必须在本阶段一结束就失效；② 尚俭的计数作用域是**一个回合**（不是阶段），
# 且一个回合里会派发多个座位相关时机，只能在 `TURN_START` 复位。
# ===========================================================================

_QIANCHONG_TYPE_SHIFT = 182
"""【谦冲】② 所选大类的位段起点（2 bit：0 = 本阶段未选 / 1 = 基本牌 / 2 = 锦囊牌 / 3 = 装备牌）。

位 182..183 是 `_BITS` 登记表的下一个空位（174..181 = 孙策【制霸】的座位位段）。
"""

_QIANCHONG_TYPE_MASK = 0b11 << _QIANCHONG_TYPE_SHIFT
"""所选大类的位段（清 / 读都走这一份）。"""

_QIANCHONG_TYPE_UNSET = 0
"""未选：本阶段没有声明过（= 修饰器不生效的那一档）。"""

QIANCHONG_TYPE_OPTIONS: tuple[str, str, str] = ("基本牌", "锦囊牌", "装备牌")
"""选项闭集（顺序 = 基本 / 锦囊 / 装备）。

选项 id 直接用中文（先例 = 势钟会【肆恣】的「1 点」…）：界面按
``options.js:OPTION_LABELS[option] || option`` 取按钮文字，故这三个词本身就是要显示的字。
"""

QIANCHONG_TYPE_LABELS: tuple[str, str, str] = QIANCHONG_TYPE_OPTIONS
"""座位标签用的三个中文（与选项 id 同源，只读一次）。"""

_QIANCHONG_TYPE_CODES: dict[str, int] = {
    QIANCHONG_TYPE_OPTIONS[0]: 1,
    QIANCHONG_TYPE_OPTIONS[1]: 2,
    QIANCHONG_TYPE_OPTIONS[2]: 3,
}

_QIANCHONG_TYPE_TEXT: dict[int, str] = {
    code: label for label, code in _QIANCHONG_TYPE_CODES.items()
}

_QIANCHONG_TYPE_CATEGORIES: dict[int, Category] = {
    1: Category.BASIC,
    2: Category.TRICK,
    3: Category.EQUIPMENT,
}
"""大类码 → 内容包的牌名大类（判"这张牌是不是所选类型"只读这一份）。"""

_SHANGJIAN_LOST_SHIFT = 184
"""【尚俭】本回合失去牌数的位段起点（8 bit，饱和 255）。"""

_SHANGJIAN_LOST_MASK = 0xFF << _SHANGJIAN_LOST_SHIFT
"""本回合失去牌数的位段。"""

_SHANGJIAN_LOST_CAP = 0xFF
"""计数的饱和值（`skill_state` 只有 8 位；一回合失去 255 张在上界处无差别）。"""

_QIANCHONG_REQUIREMENT = (
    "锁定技，若你的装备区的牌均为黑色，你视为拥有技能“帷幕”；"
    "若你的装备区的牌均为红色，你视为拥有技能“明哲”。"
    "出牌阶段开始时，若你不满足上述条件，你选择一种牌的类型，"
    "然后你于此阶段内使用此类型的牌无距离与次数限制。"
)
"""【谦冲】的牌面逐字（用户素材；① ／ ② 的排版符号换成「；」连接）。"""

_SHANGJIAN_REQUIREMENT = (
    "锁定技，任一角色的结束阶段，若你于此回合失去的牌不大于你的体力值，"
    "你可以摸等同于失去数量的牌。"
)
"""【尚俭】的牌面逐字（用户素材）。"""

_WEIMU_REQUIREMENT = "锁定技，你不能成为黑色锦囊牌的目标"
"""王元姬 ☆【帷幕】的牌面逐字（与贾诩移动版【帷幕】**逐字相同**，含"不带句号"）。

C 档同文对的审计（`tests/test_skill_reuse.py`）逐字比对 `requirement`，故这里与源
一字不差：牌面素材里行末的「。」是排版标点，不进 `requirement`（源技能同样不带）。
"""


# ---------------------------------------------------------------------------
# 状态读写（与 `sgs.skills.active:_sizi_write` 同一形态：按实例键读 / 写位）
# ---------------------------------------------------------------------------

def _state_key(state: GameState, seat: int, skill_id: str) -> str | None:
    """``(seat, skill_id)`` 的实例键；没有这条技能 ⇒ ``None``。

    用 ``include_suppressed=True`` 找键：**失效 ≠ 失去**——暂停期结束后要接着读同一份状态
    （与 ``sizi_window`` / ``skill_used_this_turn`` 同一条解析口径）。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == int(seat) and instance.skill_id == skill_id:
            return instance_key(instance)
    return None


def _read(state: GameState, seat: int, skill_id: str) -> int:
    """``(seat, skill_id)`` 的 per-instance 位（没有实例 / 没有状态 ⇒ ``0``）。"""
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
    """按位写一次（先清 ``clear_mask``、再或上 ``set_mask``；实例不在 ⇒ 零动作）。

    值落成 0 时**删键**（与 `reset_phase_skill_state` / `reset_turn_skill_state` 同一形态：
    "只剩没用的位"不留空条目）。
    """
    key = _state_key(state, seat, skill_id)
    if key is None:
        return
    value = (int(state.skill_state.get(key, 0)) & ~int(clear_mask)) | int(set_mask)
    if value:
        state.skill_state[key] = value
    else:
        state.skill_state.pop(key, None)


# ===========================================================================
# 【谦冲】① 「视为拥有技能」= 派生源（夏侯霸【豹变】同一份框架）
# ===========================================================================

def _equip_cards(state: GameState, seat: int) -> tuple[int, ...]:
    """``seat`` 装备区里的**实体牌**（判定区 / 武将牌上 / 虚拟装备都不算）。"""
    return tuple(int(card_id) for card_id in state.player(int(seat)).equip)


def _equip_are_all(state: GameState, seat: int, colour: Color) -> bool:
    """装备区的牌**非空且**全部是 ``colour``（Q5：空集**不**算"均为黑色"）。"""
    cards = _equip_cards(state, seat)
    if not cards:
        return False
    return all(state.card(card_id).color is colour for card_id in cards)


def _qianchong_all_black(state: GameState, seat: int) -> bool:
    """甲：装备区的牌均为黑色 ⇒ 视为拥有【帷幕】。"""
    return _equip_are_all(state, seat, Color.BLACK)


def _qianchong_all_red(state: GameState, seat: int) -> bool:
    """乙：装备区的牌均为红色 ⇒ 视为拥有【明哲】。"""
    return _equip_are_all(state, seat, Color.RED)


def _qianchong_single_colour(state: GameState, seat: int) -> bool:
    """① 的两个条件任一成立（= ② 不触发的那一档）。"""
    return _qianchong_all_black(state, seat) or _qianchong_all_red(state, seat)


# ===========================================================================
# 【谦冲】② 出牌阶段开始时选一种牌的类型 ⇒ 本阶段该类型无距离 / 无次数限制
# ===========================================================================

def _qianchong_type_code(state: GameState, seat: int) -> int:
    """本阶段所选大类的大类码（``0`` = 本阶段还没选过）。"""
    return (_read(state, seat, QIANCHONG) & _QIANCHONG_TYPE_MASK) >> _QIANCHONG_TYPE_SHIFT


def qianchong_chosen_type(state: GameState, seat: int) -> str | None:
    """【谦冲】② 本阶段所选大类的**中文**（未选 ⇒ ``None``）。

    座位标签「<类型>：无次数距离限制」的**唯一读口**（``tools/sgs_web.projection`` 直接调它，
    投影不重算位段），也是本模块内部"这一条豁免现在生效吗"的判据。
    """
    return _QIANCHONG_TYPE_TEXT.get(_qianchong_type_code(state, seat))


def _qianchong_may_choose(host: Any, frame: Frame) -> bool:
    """② 的触发闸门：**我的**出牌阶段开始 ∧ ① 两个条件都不成立。

    ``PHASE_PLAY_START`` 是帧外时机（``source`` = 当前回合角色），故必须自校"这一步是问我的"
    （`edge-cases.md` H2，与【崩坏】`_bengkuai_condition` 同一句判据）。条件为假 ⇒ 连选项步
    都不产生（锁定技没有"是否发动"那一问）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    if not host.state.player(int(owner)).alive:
        return False
    return not _qianchong_single_colour(host.state, int(owner))


def _qianchong_effect(host: Any, frame: Frame, answers: FlowAnswers) -> Control:
    """提交点：把所选大类写进位段（**答完之后**才落，重入幂等）。

    重入纪律：`PHASE_PLAY_START` 上的提问会挂起，续跑就是**重入本步**（复位段再跑一遍）；
    本函数写的位段**不在**阶段掩码里，故重入既不会被复位段抹掉、也不会写出第二份状态。
    """
    owner = int(frame.data["skill_owner"])
    code = _QIANCHONG_TYPE_CODES.get(str(answers["type"]), _QIANCHONG_TYPE_UNSET)
    if code == _QIANCHONG_TYPE_UNSET:
        return None
    _write(
        host.state,
        owner,
        QIANCHONG,
        set_mask=code << _QIANCHONG_TYPE_SHIFT,
        clear_mask=_QIANCHONG_TYPE_MASK,
    )
    return None


def _qianchong_clear_phase(host: Any, frame: Frame) -> None:
    """``PHASE_PLAY_END`` 簿记段：本阶段结束 ⇒ 所选大类失效（Q1 = 本阶段）。

    每个座位的出牌阶段结束都会派发本时机，故它也会清一次**别人**阶段结束时的位——那时我的
    豁免早已在本阶段结束时失效，清一次是幂等的（不额外抹掉任何还有效的东西）。
    """
    owner = int(frame.data["skill_owner"])
    _write(host.state, owner, QIANCHONG, clear_mask=_QIANCHONG_TYPE_MASK)


def _qianchong_covers(state: GameState, ctx: ModifierContext) -> bool:
    """这次使用是否落在"我本阶段所选大类"上（两条修饰器共用的唯一判据）。

    三道守卫：① **是我自己的使用**（修饰器链遍历全体存活实例，缺这一条会替别人放行——
    与 `limits.py:_paoxiao_count_limit` 同一句 ``ctx.owner == ctx.subject``）；② 这一次真有
    "某张牌"（``ctx.card``）；③ 本阶段选过大类，且这张牌的大类**就是**它。

    判"牌的大类"读产物（转化 / 纯虚拟牌按产物算，见默认读法（一）④），不看来源牌区域。
    """
    if ctx.owner != ctx.subject or ctx.card is None:
        return False
    code = _qianchong_type_code(state, ctx.owner)
    category = _QIANCHONG_TYPE_CATEGORIES.get(code)
    if category is None:
        return False
    return card_category(state.pack_id, ctx.card.type) is category


def _qianchong_count_limit(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """``COUNT_LIMIT``：所选大类的牌**不设使用次数上限**（``None`` = 无限，Q4）。

    账本「『无次数限制』= §17.2 的 ② 档」：可以越过上限使用、但照常计入次数——记账在
    `Engine.start_use` 一侧，本回调只回答"上限是多少"。基本牌 ⇒【杀】与【酒】一起放开。
    """
    if _qianchong_covers(state, ctx):
        return None
    return current


def _qianchong_range_exempt(
    state: GameState, ctx: ModifierContext, current: Any
) -> Any:
    """``TARGET_RANGE_EXEMPT``：所选大类的牌**无距离限制**（跳过距离 + 攻击范围两条）。

    口径 = 账本「『无距离限制』= 跳过距离与攻击范围」（连营 Q5 / 克昌 Q17）：把**全体其他
    存活座位**追加进豁免集（样板 `active.py:_duanyan_range_exempt`——同一个求值点、同一个
    集合语义，只是本技能按"牌的大类"判、不按牌名）。自己不进豁免集（对自己使用不查距离）。
    """
    if not _qianchong_covers(state, ctx):
        return current
    others = tuple(
        player.seat
        for player in state.players
        if player.alive and player.seat != ctx.subject
    )
    return tuple(dict.fromkeys((*current, *others)))


QIANCHONG_FLOW = SkillFlow(
    name="qianchong",
    # 「你选择一种牌的类型」：牌面没有「可以」⇒ 必答、没有放弃出口。
    steps=(PickOption(options=QIANCHONG_TYPE_OPTIONS, optional=False, key="type"),),
    effect=_qianchong_effect,
)
"""【谦冲】② 的流水线（一步：三选一）。**模块级具名常量**（`tests/test_ask_points.py`）。"""


# ===========================================================================
# 【尚俭】锁定强制段：每个回合的结束阶段，失去牌数 ≤ 体力值 ⇒ 摸等量的牌
#
# 三件套（形状 = `shapes.md` 「帧外时机钩子 + 手写主体」+「簿记段」）：
#   ① `MOVE_AFTER` 计数（簿记，静默）——判据与【明哲】/【连营】/【清俭】同一份 `lost_cards`；
#   ② `PHASE_FINISH` 强制段——不提问，满足条件直接摸；
#   ③ `TURN_START` 清零（簿记，静默）——每个回合开始（含额外回合）复位，与【肆恣】同口径。
# ===========================================================================

def shangjian_lost_count(state: GameState, seat: int) -> int:
    """【尚俭】的 N = **本回合**该座位失去的牌数（座位标签「尚俭：N」的唯一读口）。

    判据来自 ① 的计数钩子（`lost_cards` 逐张累加），投影 / 条件 / 效果三处读同一个值。
    """
    return (_read(state, int(seat), SHANGJIAN) & _SHANGJIAN_LOST_MASK) >> (
        _SHANGJIAN_LOST_SHIFT
    )


def _add_lost(state: GameState, seat: int, count: int) -> None:
    """把这次操作失去的张数累加进位段（饱和 `_SHANGJIAN_LOST_CAP`）。"""
    if count <= 0:
        return
    total = min(_SHANGJIAN_LOST_CAP, shangjian_lost_count(state, seat) + int(count))
    _write(
        state,
        seat,
        SHANGJIAN,
        set_mask=total << _SHANGJIAN_LOST_SHIFT,
        clear_mask=_SHANGJIAN_LOST_MASK,
    )


def _shangjian_count(host: Any, frame: Frame) -> None:
    """``MOVE_AFTER`` 簿记段：把这次操作里**本人失去的牌**累加进计数。

    判据 = :func:`sgs.skills.move_after.lost_cards`（账本 §5.53 的**唯一**实现）：
    手牌 / 装备区的牌在操作末态离开那一对区域才算失去；上装备、使用装备牌都不算，
    被顶掉的旧装备算 1 张（Q2）。**跨区操作按张数**（丈八两张牌当【杀】= 失去 2 张）。
    """
    owner = int(frame.data["skill_owner"])
    move = move_event(frame)
    if move is None:
        return
    _add_lost(host.state, owner, len(lost_cards(move, owner)))


def _shangjian_n_key(owner: int) -> str:
    """这次派发的 N 的帧私有键（**按持有者分桶**：两个王元姬同帧时不串号）。"""
    return f"shangjian_n:{int(owner)}"


def _shangjian_drawn_key(owner: int) -> str:
    """这次派发的"已经摸过"帧私有键（同上分桶；挂起续跑不重摸）。"""
    return f"shangjian_drawn:{int(owner)}"


def _shangjian_ready(host: Any, frame: Frame) -> bool:
    """触发条件：``0 < N ≤ 体力值``。**N 在这一刻定格进帧私有**（G9：同面别的强制段

    可能在本题跑之前改体力 / 改计数（【崩坏】失体力一类），判据必须读派发那一刻的值。
    第一次求值写进去、之后只读（`setdefault` 语义），重入与候选重排都不会改写它。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    state = host.state
    seat = int(owner)
    if not state.player(seat).alive:
        return False
    key = _shangjian_n_key(seat)
    if key not in frame.data:
        frame.data[key] = shangjian_lost_count(state, seat)
    lost = int(frame.data[key])
    return 0 < lost <= int(state.player(seat).hp)


def _shangjian_finish(host: Any, frame: Frame) -> Control:
    """强制效果：摸 N 张（`Engine.draw_for_hand`，短摸即平局）。

    **游标先落、再摸**：摸牌会内联派发「获得牌后」并可能挂起（``draw_for_hand`` 的
    docstring 逐字要求"调用方必须把 ``"stay"`` 原样返回"）⇒ 挂起续跑会重跑本函数，
    没有 :func:`_shangjian_drawn_key` 就会多摸一次。
    """
    owner = int(frame.data["skill_owner"])
    drawn = _shangjian_drawn_key(owner)
    if frame.data.get(drawn):
        return None
    lost = int(frame.data.get(_shangjian_n_key(owner), 0))
    if lost <= 0:
        return None
    frame.data[drawn] = True
    if host.draw_for_hand(frame, owner, lost) == "stay":
        return "stay"
    return None


def _shangjian_reset(host: Any, frame: Frame) -> None:
    """``TURN_START`` 簿记段：新回合开始 ⇒ 本回合失去牌数清零（含额外回合，同【肆恣】）。"""
    owner = int(frame.data["skill_owner"])
    _write(host.state, owner, SHANGJIAN, clear_mask=_SHANGJIAN_LOST_MASK)


# ===========================================================================
# 声明
# ===========================================================================

_QIANCHONG_DEF = SkillDef(
    skill_id=QIANCHONG,
    # 牌面写「锁定技」⇒ 不问"是否发动"（② 的选项步仍要问，它由 flow 发）。
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.PHASE_PLAY_START,
            condition=_qianchong_may_choose,
            flow=QIANCHONG_FLOW,
        ),
        Hook(
            Timing.PHASE_PLAY_END,
            handler=_qianchong_clear_phase,
            forced=True,
            bookkeeping=True,
        ),
    ),
    modifiers=(
        Modifier(ModifierPoint.COUNT_LIMIT, _qianchong_count_limit),
        Modifier(ModifierPoint.TARGET_RANGE_EXEMPT, _qianchong_range_exempt),
    ),
    # 「视为拥有」= 派生技能来源（账本 sp1-xiahouba）：B 是普通实例，可被单独失效 / 失去。
    derived_skills=(
        DerivedSkill(WANGYUANJI_WEIMU, _qianchong_all_black),
        DerivedSkill(WANGYUANJI_MINGZHE, _qianchong_all_red),
    ),
    badge=BadgeKind.WINDOW,
    step_requirements={"type": "选择一种牌的类型"},
    requirement=_QIANCHONG_REQUIREMENT,
)
"""【谦冲】的完整声明（锁定技 + 一条派生源 + 一条选项步 + 一条阶段末清理 + 两条修饰器）。"""

_SHANGJIAN_DEF = SkillDef(
    skill_id=SHANGJIAN,
    # Q3 = 按素材声明锁定技；"强制摸牌"由 forced 段兑现（牌面的「你可以」按实机 = 必摸）。
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # ① 计数（簿记：静默、不进玩家可见面）
        Hook(
            Timing.MOVE_AFTER,
            handler=_shangjian_count,
            forced=True,
            bookkeeping=True,
        ),
        # ② 强制摸牌（真效果 ⇒ 不声明 bookkeeping，与同面别的强制段由玩家选先后）
        Hook(
            Timing.PHASE_FINISH,
            handler=_shangjian_finish,
            condition=_shangjian_ready,
            forced=True,
        ),
        # ③ 每回合清零（簿记）
        Hook(
            Timing.TURN_START,
            handler=_shangjian_reset,
            forced=True,
            bookkeeping=True,
        ),
    ),
    badge=BadgeKind.WINDOW,
    requirement=_SHANGJIAN_REQUIREMENT,
)
"""【尚俭】的完整声明（锁定技 + 计数 / 强制摸牌 / 清零三条钩子）。"""

_WEIMU_DEF = SkillDef(
    skill_id=WANGYUANJI_WEIMU,
    # 牌面写「锁定技」⇒ 不问"是否发动"；本技能连流水线都没有（纯修饰器）。
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    # 与贾诩移动版【帷幕】**同一份**回调（同文对不抄第二份；见票面 §0.3 的复用表）。
    modifiers=(Modifier(ModifierPoint.TARGET_POOL, _weimu_target_pool),),
    requirement=_WEIMU_REQUIREMENT,
)
"""王元姬 ☆【帷幕】：与贾诩移动版逐字同文 ⇒ 同一个 `TARGET_POOL` 剔除回调。"""

WANGYUANJI_SKILL_DEFS: tuple[SkillDef, ...] = (
    _QIANCHONG_DEF,
    _SHANGJIAN_DEF,
    _WEIMU_DEF,
)
"""王元姬的技能定义：只装**非 D 族**那三条（☆【明哲】由 `move_after` 的工厂派生）。"""


def wangyuanji_skill_definitions() -> tuple[SkillDef, ...]:
    """SP武将组12 的技能定义（由 :data:`sgs.skills.CATALOG` 末尾并入）。"""
    return WANGYUANJI_SKILL_DEFS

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

from itertools import combinations
from typing import Any

from sgs.data import Category, Color, SkillType, card_category, hero_skill_id
from sgs.effects import (
    CandidateScope,
    CarrierKind,
    Modifier,
    ModifierContext,
    ModifierPoint,
    borrowed_hand_cards,
    hand_like_cards,
)
from sgs.resolution import Control, Frame
from sgs.state import GameState
from sgs.timing import Timing

from .awakening import awakening_skill_verdict
from .catalog import (
    MATCH_OWNER_KEY,
    BadgeKind,
    DerivedSkill,
    Hook,
    SkillDef,
    instance_key,
    resolve_instances,
    skill_level,
)
from .flow import FlowAnswers, PickOption, SkillFlow
from .hero_lin import _weimu_target_pool
from .hero_shan import PEACH_SOURCE_GROUP_RESOLVERS
from .move_after import lost_cards, move_event
from .virtual import source_available, virtual_candidates

__all__ = [
    "LONGYUAN",
    "QIANCHONG",
    "QIANCHONG_FLOW",
    "QIANCHONG_TYPE_OPTIONS",
    "SHANGJIAN",
    "WANGYUANJI",
    "WANGYUANJI_MINGZHE",
    "WANGYUANJI_WEIMU",
    "YIZAN",
    "ZHAOTONG_ZHAOGUANG",
    "qianchong_chosen_type",
    "shangjian_lost_count",
    "wangyuanji_skill_definitions",
    "yizan_activation_count",
    "zhaotong_zhaoguang_skill_definitions",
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


# ===========================================================================
# SP武将组12·赵统赵广（sp12-zhaotong-zhaoguang 票 01）：【翊赞】+【龙渊】
#
# 牌面（用户素材 ``D:\SGS_HEROS\SP武将组12\赵统赵广\技能.txt`` 逐字 = 移动版两技能版）：
#
#     翊赞
#       一级：你可以将两张牌（其中至少一张是基本牌）当任意基本牌使用或打出。
#       二级：你可以将一张基本牌当任意基本牌使用或打出。
#     龙渊
#       觉醒技，准备阶段，若你本局游戏内发动过至少三次“翊赞”，你升级“翊赞”。
#
# 用户 2026-12-12 签的口径（票面 §0.2）：
#   Q1 = 按用户素材（移动版两技能版；十周年/界版的【青刃】与龙渊改版不做）；
#   Q2 = 每次以【翊赞】转化并实际使用 / 打出记 1 次（使用与打出同档、一次转化记 1 次）；
#   Q3 = 产物步只列此刻真有合法动作的名字；
#   Q4 = 座位标签「龙渊：N/3」（升级后「已觉醒」）。
#
# 两个来源谓词（E2 裁定 = 加来源谓词）：``CANDIDATES`` 回调与
# ``SkillDef.virtual_source_filter`` 共用本模块的 ``_yizan_groups`` / ``_yizan_shape`` 一份
# 判据——归属层因此不会把丈八的"两张任意手牌"认成翊赞的（反之亦然）。
#
# **计数的已知边界**（Q2 的实现口径）：引擎在归属层只能回答"这张牌可能是谁转的"，
# 分不出"玩家点的是哪一条"。所以计数读的是**形状**（``YIZAN in conversion_skill_ids``）：
# 与【丈八蛇矛】同座时，玩家若**明确用丈八**把"≥1 张基本牌的两张手牌"转成【杀】，也会
# 记作一次【翊赞】。这条已写进票面 §2.6 / Answer，等验收时用户裁。
# ===========================================================================

ZHAOTONG_ZHAOGUANG = "zhaotong_zhaoguang"
"""赵统赵广的武将 id（数据表 ``heroes.sp12.json``；蜀 / 男 / 4 体力）。"""

YIZAN = hero_skill_id(ZHAOTONG_ZHAOGUANG, "yizan")
"""【翊赞】的全限定技能 id（可升级：1 → 2 级）。"""

LONGYUAN = hero_skill_id(ZHAOTONG_ZHAOGUANG, "longyuan")
"""【龙渊】的全限定技能 id（觉醒技）。"""

_YIZAN_BASIC_TYPES: tuple[str, ...] = (
    "slash",
    "fire_slash",
    "thunder_slash",
    "dodge",
    "peach",
    "wine",
)
"""「任意基本牌」的**牌名闭集候选**（按固定次序）。

实际可选的闭集由 :func:`_yizan_products` 按**本牌堆真有没有实体牌**收窄（账本「本牌堆
真有的基本牌名」：108 档 杀 / 闪 / 桃；160 档再加 火杀 / 雷杀 / 酒）——与界【渐营】② 的
Q-J5 同一口径。
"""

_YIZAN_PRODUCT_SCOPES: dict[str, tuple[CandidateScope, ...]] = {
    "slash": (CandidateScope.PLAY, CandidateScope.RESPOND),
    "fire_slash": (CandidateScope.PLAY, CandidateScope.RESPOND),
    "thunder_slash": (CandidateScope.PLAY, CandidateScope.RESPOND),
    "dodge": (CandidateScope.DODGE, CandidateScope.RESPOND),
    "peach": (CandidateScope.PLAY, CandidateScope.PEACH),
    "wine": (CandidateScope.PLAY, CandidateScope.PEACH),
}
"""产物牌名 → 能产出它的**询问语境**（牌面「使用**或**打出」，四类语境各取所需）。

【闪】只在【闪】窗口与"要【闪】"的响应里；【桃】/【酒】在出牌阶段与濒死求桃（濒死那条
另走 :func:`_yizan_peach_groups` 的求桃来源组登记，不靠候选）。
"""

_YIZAN_COUNT_SHIFT = 192
"""【龙渊】条件里「已发动【翊赞】次数」的位段起点（2 bit，饱和 3）。

位 192..193 是 `_BITS` 登记表的下一个空位（182..191 = 王元姬的两段）；不进
`_PHASE_STATE_MASK` / `_TURN_USED`——作用域是**整局**。
"""

_YIZAN_COUNT_MASK = 0b11 << _YIZAN_COUNT_SHIFT
"""「已发动【翊赞】次数」的位段（2 bit，0..3）。"""

_YIZAN_COUNT_CAP = 3
"""计数的饱和值 = 【龙渊】的门槛（"至少三次"以上不再区分）。"""

_YIZAN_COUNTED_KEY = "yizan_counted"
"""帧私有：这次使用 / 打出已经计过（强制簿记段重入不重记）。"""

_YIZAN_REQUIREMENT = (
    "一级：你可以将两张牌（其中至少一张是基本牌）当任意基本牌使用或打出；"
    "二级：你可以将一张基本牌当任意基本牌使用或打出"
)
"""【翊赞】的牌面逐字（用户素材；两级用「；」连接，与鹰视 / 克昌同姿态）。"""

_LONGYUAN_REQUIREMENT = (
    "觉醒技，准备阶段，若你本局游戏内发动过至少三次“翊赞”，你升级“翊赞”"
)
"""【龙渊】的牌面逐字（用户素材）。"""


def _yizan_level(state: GameState, seat: int) -> int:
    """【翊赞】当前等级（1 = 两张档 / 2+ = 一张档）。"""
    return int(skill_level(state, int(seat), YIZAN))


def _yizan_products(state: GameState) -> tuple[str, ...]:
    """「任意基本牌」的牌名闭集 = 内容包里**全部基本牌类型**（按固定次序）。

    与**牌堆档位无关**：标准 108 档没有【酒】/ 火【杀】/ 雷【杀】的**实体牌**，但
    ``card_types`` 里有它们的牌名（`sgs.data.card_type_name` 给出中文名），而转化产物
    本来就不需要实体牌。用户 2026-12-12 窗口 2 裁定：「满血选不了【酒】」是 bug ⇒ 闭集
    取全部六种（面板名字来自数据表，不再回落到英文 id）。界【渐营】② 的"只列本牌堆真有
    实体牌的名字"是**那条技能**的口径，不搬过来。
    """
    from sgs.data import basic_card_type_names

    present = set(basic_card_type_names(state.pack_id))
    return tuple(name for name in _YIZAN_BASIC_TYPES if name in present)


def _yizan_pool(state: GameState, seat: int) -> tuple[int, ...]:
    """【翊赞】的来源池 = **区域默认**（手牌 ∪ 装备区）＋**一切"如手牌般使用 / 打出"的牌**。

    - 基础两段复用 H 族的 ``_hand_equip``（延迟 import：`heroes` ↔ `catalog` 在 import 期
      互相引用）；
    - **手牌等价区**（星甘宁【锦帆】的「铃」）与**借来的手牌**（势鲁肃【好施】）也并进来：
      牌面写"一张牌 / 两张牌"、没说区域 ⇒ 按区域默认读，而这两类区在本仓的官方口径是
      "如手牌般使用 / 打出"（`GLOSSARY.md`「借用」/「手牌等价区」）；【丈八蛇矛】的源池
      同样包含它们（`catalog.py:_serpent_spear_sources`），转化技的源池因此不该比装备技窄。
      ``_hand_equip`` 已含"可用的牌堆顶端"，故这里不再补一次。
    """
    from .heroes import _hand_equip

    return (
        *_hand_equip(state, int(seat)),
        *hand_like_cards(state, int(seat)),
        *borrowed_hand_cards(state, int(seat)),
    )


def _yizan_shape(
    state: GameState, seat: int, sources: tuple[int, ...]
) -> bool:
    """这组来源牌**满不满足【翊赞】当前的牌面谓词**（张数 + "其中至少一张基本牌"）。

    唯一判据：``CANDIDATES`` 回调（:func:`_yizan_candidates`）与来源谓词
    （:func:`_yizan_source_filter`）都读它，"候选 = 归属"因此不可能两套。
    """
    sources = tuple(int(source) for source in sources)
    level = _yizan_level(state, seat)
    if level >= 2:
        return len(sources) == 1 and state.card(sources[0]).type in _YIZAN_BASIC_TYPES
    if len(sources) != 2:
        return False
    return any(
        state.card(source).type in _YIZAN_BASIC_TYPES for source in sources
    )


def _yizan_groups(state: GameState, seat: int) -> tuple[tuple[int, ...], ...]:
    """【翊赞】在当前等级下的**合法来源组**（一级 = 恰 2 张、二级 = 恰 1 张）。

    一级按声明序枚举：先是一张基本牌 + 任意一张，余下是任意两张里至少一张基本牌
    （``combinations`` 的稳定序）；二级只收基本牌单张。数量级 = C(n,2) + n，与【龙魂】的
    可变张数同一档（n = 手牌 + 装备，通常个位数）。
    """
    pool = _yizan_pool(state, seat)
    if _yizan_level(state, seat) >= 2:
        return tuple(
            (card_id,)
            for card_id in pool
            if state.card(card_id).type in _YIZAN_BASIC_TYPES
        )
    return tuple(
        group
        for group in combinations(pool, 2)
        if any(state.card(card_id).type in _YIZAN_BASIC_TYPES for card_id in group)
    )


def _yizan_candidates(state: GameState, ctx: Any, current: Any) -> Any:
    """【翊赞】的 ``CANDIDATES`` 回调：逐产物把合法来源组摊成虚拟牌候选。

    与【谋关羽·武圣】① 同一个构造器（``virtual_candidates``）：产物一维 × 来源组一维，
    产物步由 ``heroes._product_step`` 从候选现算（≥2 种产物才出现），来源步的
    ``groups`` 由 ``_source_groups`` 按张数分组。**不**在这里碰任何状态。
    """
    if ctx.card is not None or ctx.owner != ctx.subject:
        return current
    groups = _yizan_groups(state, ctx.subject)
    if not groups:
        return current
    found = list(current)
    for product in _yizan_products(state):
        found.extend(
            virtual_candidates(
                state,
                ctx,
                target_type_id=product,
                sources=groups,
                scopes=_YIZAN_PRODUCT_SCOPES[product],
            )
        )
    return tuple(found)


def _yizan_source_filter(
    state: GameState, seat: int, product: str, sources: tuple[int, ...]
) -> bool:
    """【翊赞】的 E2 来源谓词：产物在本牌堆、来源在它的源池里、且满足牌面张数形状。

    少了它，同产物同张数的【丈八蛇矛】会与【翊赞】互认来源组（E2 裁定票的实测）。
    """
    if str(product) not in _yizan_products(state):
        return False
    sources = tuple(int(source) for source in sources)
    if not source_available(state, sources, _yizan_pool(state, int(seat))):
        return False
    return _yizan_shape(state, int(seat), sources)


def _yizan_peach_groups(
    state: GameState,
    seat: int,
    product: str,
    *,
    scope: CandidateScope | None = None,
) -> tuple[tuple[int, ...], ...]:
    """求桃窗口的**来源组**：把【翊赞】的合法来源组登记进 ``PEACH_SOURCE_GROUP_RESOLVERS``。

    与 :func:`_yizan_groups` 同一份判据（一级 2 张 / 二级 1 张）；产物只收濒死语境可用的
    【桃】/【酒】（【酒】的自救限制由 offer 层按 ``near_death_self_only`` 另判）。
    """
    if scope is not None and scope is not CandidateScope.PEACH:
        return ()
    if str(product) not in ("peach", "wine"):
        return ()
    if str(product) not in _yizan_products(state):
        return ()
    return _yizan_groups(state, int(seat))


PEACH_SOURCE_GROUP_RESOLVERS[YIZAN] = _yizan_peach_groups
"""把【翊赞】的求桃来源组登记进 `hero_shan` 的登记表（**加载期**一次；表本身是共享件）。

登记表 docstring 明确邀请"要扩到别的技能，得先在那一处有可复用的来源组判据，再在这里加
一行"——本模块的判据 = :func:`_yizan_groups`，加的这一行就是它。没有它，濒死窗口里
【翊赞】的 1 张 / 2 张【桃】一条候选都出不来（``_multi_source_near_death_offers`` 只认
登记过的技能）。
"""


def yizan_activation_count(state: GameState, seat: int) -> int:
    """本局该座位已发动【翊赞】的次数（饱和 3）。

    座位标签「龙渊：N/3」的**唯一读口**（``tools/sgs_web.projection`` 直接调它），也是
    【龙渊】条件的读口。**公开事实**：发动次数由每次使用 / 打出公开可见。
    """
    return (
        _read(state, int(seat), YIZAN) & _YIZAN_COUNT_MASK
    ) >> _YIZAN_COUNT_SHIFT


def _yizan_count_condition(host: Any, frame: Frame) -> bool:
    """计数钩子的闸门：**自己**使用 / 打出的牌、且归属层认为它可能是【翊赞】的产物。

    使用与打出同档（``USE_ON_USE`` / ``PLAY_ON_PLAY`` 各挂一条）；纯虚拟牌（没有来源）
    不算。归属读 ``conversion_skill_ids``——E2 的来源谓词让丈八的两张非基本牌、装备区的
    牌都不再被认领（剩下的已知边界见模块 docstring）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    card = frame.data.get("card")
    if card is None or not getattr(card, "virtual_sources", ()):
        return False
    from .heroes import conversion_skill_ids

    return YIZAN in conversion_skill_ids(host.state, int(owner), card)


def _yizan_count(host: Any, frame: Frame) -> None:
    """``USE_ON_USE`` / ``PLAY_ON_PLAY`` 簿记段：这次发动 +1（饱和 3，重入不重记）。"""
    if frame.data.get(_YIZAN_COUNTED_KEY):
        return None
    frame.data[_YIZAN_COUNTED_KEY] = True
    owner = int(frame.data["skill_owner"])
    total = min(
        _YIZAN_COUNT_CAP, yizan_activation_count(host.state, owner) + 1
    )
    _write(
        host.state,
        owner,
        YIZAN,
        set_mask=total << _YIZAN_COUNT_SHIFT,
        clear_mask=_YIZAN_COUNT_MASK,
    )
    return None


def _longyuan_condition(host: Any, frame: Frame) -> bool:
    """【龙渊】的觉醒条件：**自己的**准备阶段 ∧ 本局【翊赞】发动次数 ≥ 3。

    时机半由 :func:`~sgs.skills.awakening.awakening_skill_verdict` 恒判（阶段体帧的
    ``source`` = 当前回合角色）；条件半可被【辉逝】一类"视为满足觉醒条件"旁路。
    """
    verdict = awakening_skill_verdict(host, frame, LONGYUAN)
    if verdict is not None:
        return verdict
    owner = int(frame.data[MATCH_OWNER_KEY])
    return yizan_activation_count(host.state, owner) >= _YIZAN_COUNT_CAP


def _longyuan_effect(host: Any, frame: Frame, answers: FlowAnswers) -> Control:
    """提交点：升级【翊赞】（1 → 2 级；已 2 级 ⇒ clamp 零变化，觉醒位照落）。"""
    del answers
    owner = int(frame.data["skill_owner"])
    host.upgrade_skill(frame, owner, YIZAN, 1)
    return None


LONGYUAN_FLOW = SkillFlow(name="longyuan", steps=(), effect=_longyuan_effect)
"""【龙渊】的零步流水线（觉醒技强制发动，不问"是否发动"）。"""


_YIZAN_DEF = SkillDef(
    skill_id=YIZAN,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # 计数（簿记：静默、不进玩家可见面）。使用 / 打出各一条 ⇒ 一次动作恰好 +1。
        Hook(
            Timing.USE_ON_USE,
            handler=_yizan_count,
            condition=_yizan_count_condition,
            forced=True,
            bookkeeping=True,
        ),
        Hook(
            Timing.PLAY_ON_PLAY,
            handler=_yizan_count,
            condition=_yizan_count_condition,
            forced=True,
            bookkeeping=True,
        ),
    ),
    modifiers=(Modifier(ModifierPoint.CANDIDATES, _yizan_candidates),),
    virtual_type_ids=_YIZAN_BASIC_TYPES,
    virtual_source_counts=(1, 2),
    virtual_source_filter=_yizan_source_filter,
    # 两级：一级 2 张、二级 1 张（详情页的「N级」由 level_max > 1 派生，零改动）。
    level_min=1,
    level_max=2,
    requirement=_YIZAN_REQUIREMENT,
)
"""【翊赞】的完整声明（转化声明 + 两条计数钩子 + 两级等级区间）。"""

_LONGYUAN_DEF = SkillDef(
    skill_id=LONGYUAN,
    # 觉醒技：派发环按"强制发动"处理（不问），`locked` 保持 False（仍可被失效覆盖）。
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.AWAKENING,
    hooks=(
        Hook(
            Timing.PHASE_PREPARE,
            flow=LONGYUAN_FLOW,
            condition=_longyuan_condition,
        ),
    ),
    badge=BadgeKind.WINDOW,
    requirement=_LONGYUAN_REQUIREMENT,
)
"""【龙渊】的完整声明（觉醒技 + 准备阶段零步流水线 + 座位标签）。"""

ZHAOTONG_ZHAOGUANG_SKILL_DEFS: tuple[SkillDef, ...] = (_YIZAN_DEF, _LONGYUAN_DEF)
"""赵统赵广的技能定义（由 :data:`sgs.skills.CATALOG` 末尾并入）。"""


def zhaotong_zhaoguang_skill_definitions() -> tuple[SkillDef, ...]:
    """SP武将组12·赵统赵广的技能定义。"""
    return ZHAOTONG_ZHAOGUANG_SKILL_DEFS

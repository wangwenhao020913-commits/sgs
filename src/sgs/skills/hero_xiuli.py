r"""袖里乾坤-武将组1 的武将技能：凌操【独进】（``xiuli`` 包；xiuli-qiankun-1 票 01）。

**本模块 = 「袖里乾坤-武将组1」一张武将票一个声明段**。三张票按批纪律**逐票追加**：

- 票 01（本段）：凌操【独进】= 阶段体（``PHASE_DRAW``）+ 零步流水线 + 动态基础摸牌数；
- 票 02：孙茹【影箭】（``PHASE_PREPARE`` + 一步座位步 + 纯虚拟普通【杀】）/
  【释衅】（锁定技 + ``DAMAGE_TAKE`` 强制钩子 + ``Tag.PREVENTED``）；
- 票 03：留赞【奋音】（``USE_ON_USE`` 零步流水线 + 本回合上一张使用牌的颜色位段 + 座位标签）。

牌面权威 = **OL 现行**（账本「技能文本以 OL 现行为准」；行号取
``tools/ledger_index.py --grep 技能文本以 OL 现行为准`` 的当前值）。用户素材
（``…/袖里乾坤-武将组1/凌操/技能.txt``）与**移动版官网**同文：

    独进：摸牌阶段，你可以多摸X+1张牌（X为你装备区里牌数的一半，向下取整）。

用户 2026-12-04 签的三条（票 01 §0 / §0.1）：

- **取整 = 向下**（A1 裁定）：OL 官网英雄页写作「…的一半**且向上取整**」，与用户素材 /
  移动版官网 / wiki 现行三档（身份 / 国战 / 1V1）**互斥**。账本无行 ⇒ 父代理按 A1 停、
  用户裁定取**向下取整**。n = 装备区实体牌数 ⇒ X = ⌊n/2⌋、多摸 X+1（n = 0/1/2/3/4/5 ⇒
  多摸 1/1/2/2/3/3）。「向上取整」的历史版本**不实现**。
- **发问**：非锁定、「可以」⇒ 必含放弃（先问"是否发动"，答放弃则本阶段按额定 2 张摸）。
- **一次摸完**：「多摸」= **折进基础摸牌数**（不是"摸 2 再摸 N"）——与【英姿】/【好施】
  同一条用户裁定（账本「多摸两张」那一行）。

**为什么 effect 里现算而不是 ``PhaseBodySkill.draw_phase_bonus``**：那个字段是**常量**
（``int``），X 是动态量（读装备区此刻的实体牌数）。写入口仍是同一个
:meth:`~sgs.engine.Engine.set_draw_phase_count`（先例 = 好施的动态加数）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Color, SkillType, hero_skill_id
from sgs.effects import CarrierKind, DamageNature, check_targets
from sgs.resolution import Frame, Tag, add_tag
from sgs.state import GameState
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
    BadgeKind,
    Hook,
    SkillDef,
    instance_key,
    resolve_instances,
)
from .flow import FlowAnswers, PickSeats, SkillFlow, zero_step_effect
from .virtual import pure_virtual_card

__all__ = [
    "DUJIN",
    "DUJIN_FLOW",
    "LINGCAO",
    "FENYIN",
    "FENYIN_FLOW",
    "LIUZAN",
    "SHIXIN",
    "SUNRU",
    "XIULI_SKILL_DEFS",
    "YINGJIAN",
    "YINGJIAN_FLOW",
    "dujin_extra_draws",
    "fenyin_label",
    "fenyin_record",
    "xiuli_skill_definitions",
    "yingjian_targets",
]

LINGCAO = "lingcao"
"""凌操的武将 id（``heroes.xiuli.json`` 的 ``id``）。"""

DUJIN = hero_skill_id(LINGCAO, "dujin")
"""凌操【独进】的全限定技能 id。"""

_DUJIN_DONE_KEY = "dujin_done"
"""帧私有：本阶段的基础摸牌数已经加过（重入不重复加）。"""


def _dujin_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**自己的**摸牌阶段（阶段体帧的 ``source`` = 当前回合角色）。

    ``PHASE_DRAW`` 是每个座位都会经过的帧外时机，故必须自校"这一步的回合角色是不是我"
    （与 :func:`~sgs.skills.hero_lin._haoshi_condition` 同一姿态；不自校 = 别人摸牌也问
    凌操）。兵粮寸断跳过摸牌阶段时 ``_phase_draw`` 整段不执行 ⇒ 本时机不存在、这条
    条件连求值的机会都没有（不是"条件为假"）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    return owner is not None and frame.data.get("source") == owner


def dujin_extra_draws(state: GameState, seat: int) -> int:
    """「多摸 X+1 张」的**张数**（X = 装备区实体牌数的一半，向下取整）。

    **唯一判据**：``X = len(Player.equip) // 2``、多摸 ``X + 1``。装备区数的是**实体牌**
    （武器 / 防具 / +1 坐骑 / -1 坐骑；本仓未启用宝物槽）。虚拟装备（【八阵】那种"视为
    装备"）不是牌、不进 ``Player.equip`` ⇒ 不计数。
    """
    return len(state.player(seat).equip) // 2 + 1


def _dujin_effect(host: Any, frame: Frame) -> Any:
    """效果：本阶段基础摸牌数 ``+= X + 1``（一次摸完，不再追加第二次摸牌）。

    不搬牌、不提问 ⇒ 不会挂起；游标仍然先落位再改数（与既有零步效果同一条纪律：将来若
    加了会挂起的段，重入既不重做也不漏做）。
    """
    if frame.data.get(_DUJIN_DONE_KEY):
        return None
    frame.data[_DUJIN_DONE_KEY] = True
    owner = int(frame.data["skill_owner"])
    host.set_draw_phase_count(owner, host.draw_phase_count() + dujin_extra_draws(host.state, owner))
    return None


DUJIN_FLOW = SkillFlow(name="dujin", steps=(), effect=zero_step_effect(_dujin_effect))
"""【独进】的零步流水线：[是否发动] → 把基础摸牌数加上 X+1（无步骤）。

必须是**模块级具名常量**：``tests/test_ask_points.py`` 只发现模块级 ``SkillFlow`` 实例
并拒绝"注册了但不在模块里"的流水线（与 :data:`~sgs.skills.damage_after.FANKUI_FLOW`
同一条先例）。
"""

_DUJIN = SkillDef(
    skill_id=DUJIN,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(Hook(Timing.PHASE_DRAW, flow=DUJIN_FLOW, condition=_dujin_condition),),
    requirement="多摸X+1张牌（X为你装备区里牌数的一半，向下取整）",
)


# ---------------------------------------------------------------------------
# 票 02：孙茹【影箭】【释衅】（xiuli-qiankun-1 票 02；用户 2026-12-04 签）
# ---------------------------------------------------------------------------
#
# 牌面（OL 现行 = 用户素材；一手同文）：
#
#     影箭　准备阶段，你可以视为使用一张无距离限制的普通【杀】。
#     释衅　锁定技，当你受到火焰伤害时，防止之。
#
# 用户 2026-12-04 的裁定（票 02 §0）：
# - **影箭**：目标面 = 先问「是否发动」、再由座位步选目标；无合法目标 ⇒ 连问都不问。
#   次数 = `counts=False`（准备阶段的【杀】不占出牌阶段额度）。「无距离限制」= 本次使用的
#   距离条件豁免（`check_targets(..., distance_exempt=True)`），**不是** `TARGET_RANGE_EXEMPT`
#   修饰器、**不是** `TARGET_POOL` 并集。产物 = 纯虚拟普通【杀】（无花色 / 点数 / 颜色）。
# - **释衅**：挂点 = `DAMAGE_TAKE` 强制钩子 + `Tag.PREVENTED`（不是 `DAMAGE_TAKE_AMOUNT`
#   归零、不是 `DAMAGE_BEFORE_START` 的 `damage_rewritten`）；锁定技 ⇒ 不问；**防止时播报**
#   （墨字 + 语音：`announce=True`，语音素材住 `pic/portraits/孙茹/孙茹/voice/释衅/`）。
# - 被防止的火焰伤害**之后**：不重置横置、不传导、不记「受到过伤害」（用户裁 **A** =
#   引擎现状；规则「全部防止 ⇒ 视为未造成 / 未受到伤害」）。

SUNRU = "sunru"
"""孙茹的武将 id（``heroes.xiuli.json`` 的 ``id``；3 体力 / 女 / 吴）。"""

YINGJIAN = hero_skill_id(SUNRU, "yingjian")
"""孙茹【影箭】的全限定技能 id。"""

SHIXIN = hero_skill_id(SUNRU, "shixin")
"""孙茹【释衅】的全限定技能 id。"""

_YINGJIAN_USED_KEY = "yingjian_used"
"""帧私有：这一张虚拟【杀】已经发起（重入不重复使用）。"""


def yingjian_targets(state: GameState, owner: int) -> tuple[int, ...]:
    """这张虚拟【杀】此刻的**合法目标池**：距离整条豁免，③④⑤ 照常。

    与【神速】的 ``_shensu_target_pool`` 是**同一条**判据（`check_targets(...,
    distance_exempt=True)`）：只跳过 ② 的距离 / 攻击范围两条判据，延时封印、附加谓词与
    `TARGET_POOL` 的「不能成为目标」照常——故【空城】/【谦逊】删掉的座位不会被复活。
    """
    card = pure_virtual_card(state, "slash")
    return check_targets(state, owner, card, distance_exempt=True)


def _yingjian_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**自己的**准备阶段，且此刻至少有一个合法目标。

    池空 ⇒ 连「是否发动」都不问（`edge-cases.md` 总纪律 1：不发没有候选的询问）。阶段体帧
    的 ``source`` = 当前回合角色，故这里同时表达"这是问我的准备阶段"。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    return bool(yingjian_targets(host.state, int(owner)))


def _yingjian_pool(
    state: GameState, frame: Frame, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """座位步的池（单目标，已选的自然不在池里；本步只问一次）。"""
    del frame
    return tuple(seat for seat in yingjian_targets(state, owner) if seat not in chosen)


def _yingjian_effect(host: Any, frame: Frame, answers: FlowAnswers) -> Any:
    """提交点：选中的那个座位 = 这张虚拟【杀】的目标 → ``start_use``。

    - `counts=False`：准备阶段的【杀】不占出牌阶段的使用次数（W5-04 / 神速先例）；
    - `use_timing=PHASE_PREPARE`：记录流里的时机就是这个阶段体；
    - 游标**先落位再使用**（帧私有）：使用链会一直结算到伤害 / 响应窗口，重入时不再发第二张。
    """
    owner = int(frame.data["skill_owner"])
    seats = tuple(int(seat) for seat in (answers.get("seat") or ()))
    if not seats:
        return None
    if frame.data.get(_YINGJIAN_USED_KEY):
        return None
    frame.data[_YINGJIAN_USED_KEY] = True
    host.start_use(
        pure_virtual_card(host.state, "slash"),
        source=owner,
        targets=(seats[0],),
        use_timing=Timing.PHASE_PREPARE,
        counts=False,
    )
    return "stay"


YINGJIAN_FLOW = SkillFlow(
    name="yingjian",
    steps=(
        # 恰好一名目标、不可放弃（「可以」的那一侧已经在**发动**问过了）。
        PickSeats(lo=1, hi=1, pool=_yingjian_pool, optional=False),
    ),
    effect=_yingjian_effect,
)
"""【影箭】的一步流水线：选目标（无距离限制）→ 视为使用一张普通【杀】。"""


def _shixin_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**打在我身上**的伤害，且属性是**火焰**。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("target") != owner:
        return False
    return frame.data.get("nature") is DamageNature.FIRE


def _shixin(host: Any, frame: Frame) -> Any:
    """效果：写帧标签 ``PREVENTED``（整段伤害不发生，事件仍在）。

    防止发生在"受到伤害时"、**数值定稿之前**：故不扣体力、不压 `LIFE_DECREASE` 帧、不记
    「造成 / 受到过伤害」、不派发「造成伤害后 / 受到伤害后」的钩子，**也不重置横置、不传导**
    （`damage_finalize_amount` 的 `chain_reset` 要求"未防止"）。重入幂等（`add_tag` 只置一次）。
    """
    add_tag(frame, Tag.PREVENTED)
    return None


_YINGJIAN = SkillDef(
    skill_id=YINGJIAN,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(Timing.PHASE_PREPARE, flow=YINGJIAN_FLOW, condition=_yingjian_condition),
    ),
    requirement="准备阶段，你可以视为使用一张无距离限制的普通【杀】",
    step_requirements={"seat": "选择这张【杀】的目标（无距离限制）"},
)

_SHIXIN = SkillDef(
    skill_id=SHIXIN,
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.DAMAGE_TAKE,
            handler=_shixin,
            forced=True,
            announce=True,
            condition=_shixin_condition,
        ),
    ),
    requirement="锁定技，当你受到火焰伤害时，防止之",
)
"""孙茹【释衅】的完整声明（锁定技 ⇒ 不问；`announce=True` = 墨字 + 语音的播报锚）。"""




# ---------------------------------------------------------------------------
# 票 03：留赞【奋音】（xiuli-qiankun-1 票 03；用户 2026-12-04 签 R3 / R4）
# ---------------------------------------------------------------------------
#
# 牌面（OL 现行 = 用户素材）：
#
#     奋音　当你于回合内使用牌时，若此牌与你本回合使用的上一张牌颜色不同，你可以摸一张牌。
#
# 用户 2026-12-04 的裁定：
# - **R3＝B（值语义）**：**无色与红、黑三色互不相同** ⇒ 先无色再红**可以摸**；两张都无色
#   = 相同、不摸。
# - **R3 组件**：座位标签记录"本回合上一张使用的牌"，文案四档：「奋音：红色 / 黑色 / 无色 /
#   无（本回合还没使用过牌）」。
# - **R4＝技能侧记录，不开框架票**：回合内每使用一张牌就记一次颜色；下一次使用先比较，
#   不同则（可）摸一张；**无论是否发动都覆盖记录**。回合切换时清空（自己的回合开始清）。
#
# 记录住 `skill_state` 的实例位段（与【义云】同姿态：技能侧、不新增座位字段、不改
# `Engine.start_use`）：
# - 位 56..57（`_FENYIN_COLOR_SHIFT`，catalog 的位布局注释里 55 起是空闲段）；
# - 0 = 本回合还没使用过牌，1 = 红，2 = 黑，3 = **无色**；
# - 清空点 = **自己的 `TURN_START`**（簿记段，不问）；实例消失时 `prune_skill_state` 删键。
#
# 判定与记录是**两条钩子**（记录是簿记段：静默跑、不进面）：
# - `_fenyin_note` 先把"这一次使用之前"的记录**定格进帧私有**，再覆盖记录；
# - `_fenyin_condition` 读帧私有（首轮读不到时读记录）——派发环"选完一条重估候选"时
#   不会被自己刚写的覆盖值骗到（否则同面有第二条技能选中后【奋音】会凭空消失）。

LIUZAN = "liuzan"
"""留赞的武将 id（``heroes.xiuli.json`` 的 ``id``；4 体力 / 男 / 吴）。"""

FENYIN = hero_skill_id(LIUZAN, "fenyin")
"""留赞【奋音】的全限定技能 id。"""

_FENYIN_COLOR_SHIFT = 56
"""记录位段的起始位（bit 56..57；55 起是 catalog 位布局里的空闲段）。"""

_FENYIN_COLOR_BITS = 0b11 << _FENYIN_COLOR_SHIFT
"""记录位段：0 = 本回合未使用过牌，1 = 红，2 = 黑，3 = **无色**。"""

_FENYIN_UNSET, _FENYIN_RED, _FENYIN_BLACK, _FENYIN_COLORLESS = 0, 1, 2, 3

_FENYIN_PREV_KEY = "fenyin_prev"
"""帧私有：**这一次使用之前**的记录（重估候选时读它，不读已被覆盖的记录）。"""

_FENYIN_NOTE_KEY = "fenyin_noted"
"""帧私有：这一次使用的记录已经落过（重入不重复写）。"""

_FENYIN_DRAWN_KEY = "fenyin_drawn"
"""帧私有：本帧已经因【奋音】摸过牌（重入不再摸）。"""

_FENYIN_WORDS: dict[int, str] = {
    _FENYIN_UNSET: "无",
    _FENYIN_RED: "红色",
    _FENYIN_BLACK: "黑色",
    _FENYIN_COLORLESS: "无色",
}
"""座位标签的四档文案（用户 2026-12-04 逐字：「奋音：无色 / 奋音：红色 / 奋音：无」）。"""


def _fenyin_code(color: Color | None) -> int:
    """牌色 → 记录码（**无色是第三种取值**，不是"没有记录"）。"""
    if color is None:
        return _FENYIN_COLORLESS
    return _FENYIN_RED if color is Color.RED else _FENYIN_BLACK


def _fenyin_instance(state: GameState, seat: int) -> Any:
    """``seat`` 的【奋音】实例（没有 = 技能不在 / 已失去）。"""
    for instance in resolve_instances(state):
        if instance.owner == int(seat) and instance.skill_id == FENYIN:
            return instance
    return None


def fenyin_record(state: GameState, seat: int) -> str:
    """座位标签与判据共用的**读口**：``"none"`` / ``"red"`` / ``"black"`` / ``"colorless"``。"""
    instance = _fenyin_instance(state, seat)
    if instance is None:
        return "none"
    flags = int(state.skill_state.get(instance_key(instance), 0))
    code = (flags & _FENYIN_COLOR_BITS) >> _FENYIN_COLOR_SHIFT
    return {
        _FENYIN_UNSET: "none",
        _FENYIN_RED: "red",
        _FENYIN_BLACK: "black",
        _FENYIN_COLORLESS: "colorless",
    }[code]


def fenyin_label(state: GameState, seat: int) -> str:
    """座位标签的**纯文本**（「奋音：无」/「奋音：红色」/「奋音：黑色」/「奋音：无色」）。"""
    instance = _fenyin_instance(state, seat)
    if instance is None:
        return "奋音：无"
    flags = int(state.skill_state.get(instance_key(instance), 0))
    code = (flags & _FENYIN_COLOR_BITS) >> _FENYIN_COLOR_SHIFT
    return f"奋音：{_FENYIN_WORDS[code]}"


def _write_fenyin_code(state: GameState, seat: int, code: int) -> None:
    instance = _fenyin_instance(state, seat)
    if instance is None:
        return
    key = instance_key(instance)
    flags = int(state.skill_state.get(key, 0))
    state.skill_state[key] = (flags & ~_FENYIN_COLOR_BITS) | (
        (code & 0b11) << _FENYIN_COLOR_SHIFT
    )


def _read_fenyin_code(state: GameState, seat: int) -> int:
    return {
        "none": _FENYIN_UNSET,
        "red": _FENYIN_RED,
        "black": _FENYIN_BLACK,
        "colorless": _FENYIN_COLORLESS,
    }[fenyin_record(state, seat)]


def _fenyin_own_turn_start(host: Any, frame: Frame) -> bool:
    """自己的回合开始（阶段体帧的 ``source`` = 当前回合角色）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    return owner is not None and frame.data.get("source") == owner


def _fenyin_in_scope(host: Any, frame: Frame) -> bool:
    """「回合内」= **自己的**回合（默认读法（二）④）里的**使用**（不是打出、不是别人的回合）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    return host.state.turn_seat == owner


def _fenyin_clear(host: Any, frame: Frame) -> Any:
    """自己的回合开始 ⇒ 清空记录（「本回合」的作用域从这一刻起）。"""
    _write_fenyin_code(host.state, int(frame.data["skill_owner"]), _FENYIN_UNSET)
    return None


def _fenyin_note(host: Any, frame: Frame) -> Any:
    """簿记段：定格"这一次使用之前"的记录，再用这张牌的颜色覆盖它（**无论是否发动**）。"""
    if not _fenyin_in_scope(host, frame):
        return None
    if frame.data.get(_FENYIN_NOTE_KEY):
        return None
    frame.data[_FENYIN_NOTE_KEY] = True
    owner = int(frame.data["skill_owner"])
    frame.data[_FENYIN_PREV_KEY] = _read_fenyin_code(host.state, owner)
    card = frame.data.get("card")
    if card is not None:
        _write_fenyin_code(host.state, owner, _fenyin_code(card.color))
    return None


def _fenyin_previous_code(host: Any, frame: Frame) -> int:
    """判定用的"上一张"：**帧私有的定格局**优先（重估候选时读它）。

    所属座位取 ``skill_owner``、缺省回落到 :data:`MATCH_OWNER_KEY`（后者是条件求值期的
    规范键；条件探针的合成帧只有它）。
    """
    if _FENYIN_PREV_KEY in frame.data:
        return int(frame.data[_FENYIN_PREV_KEY])
    owner = frame.data.get("skill_owner")
    if owner is None:
        owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return _FENYIN_UNSET
    return _read_fenyin_code(host.state, int(owner))


def _fenyin_condition(host: Any, frame: Frame) -> bool:
    """条件：自己的回合内使用牌 ∧ 已有"上一张" ∧ 与它**颜色不同**（无色也算一个颜色）。"""
    if not _fenyin_in_scope(host, frame):
        return False
    card = frame.data.get("card")
    if card is None:
        return False
    previous = _fenyin_previous_code(host, frame)
    return previous != _FENYIN_UNSET and previous != _fenyin_code(card.color)


def _fenyin(host: Any, frame: Frame) -> Any:
    """效果：摸一张（"是否发动"已由派发环问过）。游标先落位再摸。"""
    if frame.data.get(_FENYIN_DRAWN_KEY):
        return None
    frame.data[_FENYIN_DRAWN_KEY] = True
    control = host.draw_for_hand(frame, int(frame.data["skill_owner"]), 1)
    if control == "stay":
        return "stay"
    return None


FENYIN_FLOW = SkillFlow(name="fenyin", steps=(), effect=zero_step_effect(_fenyin))
"""【奋音】的零步流水线：[是否发动] → 摸一张（无步骤）。"""

_FENYIN = SkillDef(
    skill_id=FENYIN,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # 1) 自己的回合开始 ⇒ 清空记录（簿记段：不问、不进面）。
        Hook(
            Timing.TURN_START,
            handler=_fenyin_clear,
            forced=True,
            bookkeeping=True,
            condition=_fenyin_own_turn_start,
        ),
        # 2) 本次使用 ⇒ 记录颜色（簿记段：静默跑在所有可选项之前）。
        Hook(
            Timing.USE_ON_USE,
            handler=_fenyin_note,
            forced=True,
            bookkeeping=True,
            condition=_fenyin_in_scope,
        ),
        # 3) 颜色不同 ⇒ 问一次「是否发动」。
        Hook(Timing.USE_ON_USE, flow=FENYIN_FLOW, condition=_fenyin_condition),
    ),
    requirement=(
        "当你于回合内使用牌时，若此牌与你本回合使用的上一张牌颜色不同，你可以摸一张牌"
    ),
    badge=BadgeKind.WINDOW,
)


XIULI_SKILL_DEFS: tuple[SkillDef, ...] = (_DUJIN, _YINGJIAN, _SHIXIN, _FENYIN)
"""袖里乾坤-武将组1 的全部技能定义（逐票追加）。"""


def xiuli_skill_definitions() -> tuple[SkillDef, ...]:
    """袖里乾坤-武将组1 的技能定义（由 :data:`sgs.skills.CATALOG` 末尾并入）。"""
    return XIULI_SKILL_DEFS

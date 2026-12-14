r"""SP武将组3 的武将技能：SP蔡文姬【陈情】【默识】（sp3-caiwenji 票 01）。

**牌面权威** = 用户素材 ``D:\SGS_HEROS\SP武将组3\SP蔡文姬\技能.txt`` 逐字（与 OL 现行
/ 移动版官方页语义相同；OL 把陈情的「花色均不相同」写作「包含四种花色」、把默识的
「本回合出牌阶段」写作「出牌阶段」——**无结算差异**，见票面 §3）：

    陈情　每轮限一次，当一名角色进入濒死状态时，你可以令另一名其他角色摸四张牌并弃置四张牌。
          若其弃置的牌花色均不相同，其视为对前者使用一张【桃】。

    默识　结束阶段，你可以将一张手牌当你本回合出牌阶段内使用过的第一张基本牌或普通锦囊牌
          使用，然后你可以将一张手牌当你本回合出牌阶段内使用过的第二张基本牌或普通锦囊牌使用。

用户 2026-12-14 签的七条口径（票面 ``.scratch/sp3-caiwenji/issues/01-caiwenji.md`` §0.2）：

- **Q1 = 排除两个**：陈情的「另一名其他角色」= 排除持有者与濒死者（账本 L1253③）。
- **Q2 = 手牌 + 装备**：陈情「弃置四张牌」按默认读法（一）② 取两区，恰好 4 张。
- **Q3 = 记录口径**：默识按**牌名**记（火【杀】≠【杀】）、只记**使用**（不记打出）、
  「视为使用」也算（账本 L1103）、作用域 = **本回合出牌阶段**。
- **Q4 = 第一张不可用 ⇒ 整条不发动**：酒已喝 / 桃满血 / 无懈无目标 / 杀无目标 / 借刀
  无刀 / 顺拆无目标 —— 一条都不发「是否发动」（官方站攻略逐字：喝酒后「本回合是不能
  发动默识的」）。
- **Q5 = 产物牌面**：类型 / 属性随记录牌名（火【杀】仍是火【杀】），花色 / 点数 / 颜色
  随**所用的那张手牌**（单源转化，ADR-004 + 官方站攻略细节 2）。
- **Q6 = 两段都能放弃**：`PickCards(optional=True)` 的 `Pass` = 放弃第一段（取消整条流程，
  第二段不问、不能单独发动）；第二段同样是可放弃的一问。
- **Q7 = 按"新开的一幕濒死"触发**：同一座位在未收口的濒死里被护栏拦住（账本 L1286，明确
  偏离官方）；**另一座位**插入濒死照常开新帧、照常触发陈情。同轮第二次触发受「每轮限一
  次」约束（发动过 ⇒ 不出现；放弃过 ⇒ 仍可出现）。

形状（`docs/agents/skill-authoring/shapes.md` §2）：

- 陈情 = `NEAR_DEATH_ENTER` 的**零步流水线 + 手写主体**（座位 / 摸 / 弃 / 桃全在 effect；
  样板 `hero.shen_jiangwei.shenpei` 的零步 + 座位问、`equip.ice_sword` 的"令别人选牌"）；
- 默识 = `PHASE_FINISH` 的**单步选牌 + 手写主体**（第一张手牌进流水线；记录 / 目标 /
  附带指定 / 使用 / 第二张住 effect；样板 `hero.zhangyi.zhiyi` 的结束阶段手写段机 +
  `hero.shen_guojia.zuoxing` 的任意普通锦囊目标 / designation 段 + `hero.jie_jushou_mobile.
  jianying` 的"转化产物 + 目标计划 + `start_use`"）。

两条**实现纪律**（票面 §7 / §0.2 的落点）：

1. 陈情的【桃】必须走 `host.recover_from_peach`：它把 `use_timing` 标成 `NEAR_DEATH_AT`，
   `resolve_before_effect` 见这个标签就**跳过效果步骤**（防同一张桃回复两次）。**不能**自己
   `start_use(桃)`。
2. 默识的两次使用之间隔着一条完整使用链（响应 / 濒死都可能挂起）：段机用帧私有游标，
   `start_use` 之前把 stage 推到第二段，重入既不重做第一段、也不漏掉第二段。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Category, SkillType, card_category, card_type_name, hero_skill_id
from sgs.effects import (
    CarrierKind,
    behavior_for,
    check_count,
    check_targets,
    is_own_play_phase,
    needs_designation,
    targets_within_attack_range,
)
from sgs.state import GameState, MoveReason, SelectionSpec, Zone, ZoneRef
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
    BadgeKind,
    Hook,
    SkillDef,
    instance_key,
    mark_round_skill_used,
    resolve_instances,
    round_skill_uses,
)
from .flow import FlowAnswers, PickCards, SkillFlow, option_seat, seat_choice
from .virtual import pure_virtual_card, transformed_card

__all__ = [
    "CAIWENJI_SP",
    "CHENQING",
    "CHENQING_FLOW",
    "MOSHI",
    "MOSHI_FLOW",
    "caiwenji_sp_skill_definitions",
    "moshi_recorded_names",
    "moshi_recorded_types",
]

CAIWENJI_SP = "caiwenji_sp"
"""SP蔡文姬的武将 id（数据表 ``heroes.sp3.json``；魏 / 女 / 3 体力）。"""

CHENQING = hero_skill_id(CAIWENJI_SP, "chenqing")
"""【陈情】的全限定技能 id。"""

MOSHI = hero_skill_id(CAIWENJI_SP, "moshi")
"""【默识】的全限定技能 id。"""

_CHENQING_REQUIREMENT = (
    "每轮限一次，当一名角色进入濒死状态时，你可以令另一名其他角色摸四张牌并弃置四张牌。"
    "若其弃置的牌花色均不相同，其视为对前者使用一张【桃】"
)
"""【陈情】的牌面逐字（用户素材；行末的「。」是排版标点，不进 ``requirement``）。"""

_MOSHI_REQUIREMENT = (
    "结束阶段，你可以将一张手牌当你本回合出牌阶段内使用过的第一张基本牌或普通锦囊牌使用，"
    "然后你可以将一张手牌当你本回合出牌阶段内使用过的第二张基本牌或普通锦囊牌使用"
)
"""【默识】的牌面逐字（用户素材）。"""

_ASKING = object()
"""手写段机的"这一次询问挂起了"哨兵（与引擎 `SUSPEND` 同义）。"""


# ===========================================================================
# 默识：per-instance 位段（登记在 `tests/test_hero_skill_state_bits.py` 的 `_BITS`）
#
# 作用域 = **一个回合**：本回合出牌阶段使用过的基本牌 / 普通锦囊牌名，按使用顺序只记
# **前两张**（每槽 6 bit = 牌名序号 + 1，0 = 空）。`TURN_START` 簿记段清零。
# 208 起是本表的下一个空位（205..207 = 魔曹植【式微】、202 = 鲁芝【清忠】、
# 194..201 = 张翼【执义】）。
# ===========================================================================

_MOSHI_RECORD_BASE = 208
"""位段起点（两个 6 bit 槽：第一张 / 第二张）。"""

_MOSHI_RECORD_MASK = 0xFFF << _MOSHI_RECORD_BASE
"""本回合记录的两个槽（清 / 读都走这一份）。"""

_MOSHI_SLOT_SPAN = 6
"""每个槽的位宽（牌名序号 + 1 恒 < 64）。"""

_MOSHI_SLOT_LIMIT = 0b111111
"""单槽的取值掩码。"""

_MOSHI_TYPE_IDS: tuple[str, ...] = (
    # 顺序 = 标准 108 的 `card_types` 数据序（基本牌 + 非延时锦囊；延时 / 装备不在列）。
    # `chouli` 是内容包里已注册的独立基本牌（魔曹植【愁醴】），同样可被默识复制。
    "slash",
    "dodge",
    "peach",
    "dismantlement",
    "snatch",
    "ex_nihilo",
    "nullify",
    "duel",
    "barbarian_invasion",
    "arrow_barrage",
    "peach_garden",
    "borrowed_sword",
    "harvest",
    "fire_slash",
    "thunder_slash",
    "wine",
    "chouli",
    "fire_attack",
    "iron_chain",
)
"""默识可记录的牌名（基本牌 + 普通锦囊）；包外牌名 fail-closed 不记。"""

_MOSHI_TYPE_INDEX: dict[str, int] = {
    type_id: index + 1 for index, type_id in enumerate(_MOSHI_TYPE_IDS)
}
"""牌名 → 槽值（1 起；0 = 空）。"""

_MOSHI_STAGE = "moshi_stage"
_MOSHI_FIRST_CARD = "moshi_first_card"
_MOSHI_FIRST_TARGETS = "moshi_first_targets"
_MOSHI_FIRST_DESIGNATION = "moshi_first_designation"
_MOSHI_SECOND_CARD = "moshi_second_card"
_MOSHI_SECOND_TARGETS = "moshi_second_targets"
_MOSHI_SECOND_DESIGNATION = "moshi_second_designation"
_MOSHI_SECOND_DONE = "moshi_second_done"
_MOSHI_ANNOUNCED = "moshi_announced"
"""帧私有游标：第一张 / 目标 / 附带指定 / 第二张 / 收尾 / 演出。"""

_CHENQING_STAGE = "chenqing_stage"
_CHENQING_SEAT = "chenqing_seat"
_CHENQING_DISCARD = "chenqing_discard"
_CHENQING_DISCARD_DONE = "chenqing_discard_done"
_CHENQING_PEACH_DONE = "chenqing_peach_done"
_CHENQING_MARKED = "chenqing_marked"
_CHENQING_ANNOUNCED = "chenqing_announced"
"""帧私有游标：段 / 被令角色 / 弃置的四张 / 弃置已搬 / 桃已发起 / 已记账 / 已演出。"""

_CHENQING_SEAT_ASK = f"{CHENQING}:seat"
_ASK_CHENQING_DISCARD = "hero.caiwenji_sp.chenqing:discard"
"""手写询问位置（每问一个身份，G8）。"""

_MOSHI_FIRST_TARGET_ASK = f"{MOSHI}:target:1"
_MOSHI_FIRST_DESIGNATION_ASK = f"{MOSHI}:designation:1"
_ASK_MOSHI_SECOND_CARD = "hero.caiwenji_sp.moshi:second-card"
_MOSHI_SECOND_TARGET_ASK = f"{MOSHI}:target:2"
_MOSHI_SECOND_DESIGNATION_ASK = f"{MOSHI}:designation:2"
"""默识的四个手写询问位置（数字后缀只为答案缓存不撞车；文案按剥序号后的键查）。"""


# ---------------------------------------------------------------------------
# skill_state 读 / 写（与 `hero_sp10:_read` / `_write` 同一形态）
# ---------------------------------------------------------------------------


def _state_key(state: GameState, seat: int, skill_id: str) -> str | None:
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
    key = _state_key(state, seat, skill_id)
    if key is None:
        return
    value = (int(state.skill_state.get(key, 0)) & ~int(clear_mask)) | int(set_mask)
    if value:
        state.skill_state[key] = value
    else:
        state.skill_state.pop(key, None)


def _slot_shift(slot: int) -> int:
    return _MOSHI_RECORD_BASE + int(slot) * _MOSHI_SLOT_SPAN


def _slot_value(record: int, slot: int) -> int:
    return (int(record) >> _slot_shift(slot)) & _MOSHI_SLOT_LIMIT


def _slot_mask(slot: int) -> int:
    return _MOSHI_SLOT_LIMIT << _slot_shift(slot)


def _set_slot(record: int, slot: int, value: int) -> int:
    return (int(record) & ~_slot_mask(slot)) | ((int(value) & _MOSHI_SLOT_LIMIT) << _slot_shift(slot))


def _recorded_index(state: GameState, seat: int, slot: int) -> int:
    return _slot_value(_read(state, int(seat), MOSHI), int(slot))


def _recorded_type(state: GameState, seat: int, slot: int) -> str | None:
    index = _recorded_index(state, int(seat), int(slot))
    if index <= 0 or index > len(_MOSHI_TYPE_IDS):
        return None
    type_id = _MOSHI_TYPE_IDS[index - 1]
    if card_category(state.pack_id, type_id) is None:
        return None
    return type_id


def moshi_recorded_types(state: GameState, seat: int) -> tuple[str, ...]:
    """``seat`` 本回合出牌阶段记录到的牌名（按使用顺序；只读口，测试也读这一份）。"""
    return tuple(
        type_id
        for type_id in (
            _recorded_type(state, int(seat), 0),
            _recorded_type(state, int(seat), 1),
        )
        if type_id is not None
    )


def moshi_recorded_names(state: GameState, seat: int) -> tuple[str, ...]:
    """``seat`` 本回合记录到的**牌名中文**（座位标签 / 测试共用的唯一读口）。

    空元组 = 两个槽都还空（标签不画）；只记到一张 ⇒ 一元组。
    """
    names: list[str] = []
    for type_id in moshi_recorded_types(state, seat):
        name = card_type_name(state.pack_id, type_id)
        names.append(name or type_id)
    return tuple(names)


def _usable(state: GameState, seat: int, type_id: str) -> bool:
    """这张**纯虚拟**牌此刻走得通完整使用规则（执义 / 界仁德同款判据）。

    【杀】族只在 own play phase 读次数（账本 L1273 ⇒ 结束阶段恒放行）；【酒】每回合一次
    照常读；【桃】仅自己且已受伤；【闪】/【无懈】目标池恒空 ⇒ 不可用；【借刀】要求目标
    有武器且其【杀】有合法目标（由 `check_targets` 的 target filter 现算）。
    """
    card = pure_virtual_card(state, type_id)
    if check_count(state, seat, card):
        return False
    return bool(check_targets(state, seat, card))


# ---------------------------------------------------------------------------
# 默识：两条簿记钩子（记录 / 清零）
# ---------------------------------------------------------------------------


def _moshi_note(host: Any, frame: Any) -> None:
    """``USE_ON_USE`` 簿记段：把**本人**本回合出牌阶段使用的基本牌 / 普通锦囊牌名记进槽。

    只自校三件事：``source == 持有者``、``is_own_play_phase``、牌名在可记录表里。
    **打出不算**（钩子只在 USE_ON_USE，打出走 PLAY_ON_PLAY）；视为使用 / 转化产物照记
    （`CardRef.type` 就是产物牌名，账本 L1103）。第三张起不再记（槽只留前两张）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return
    seat = int(owner)
    if int(frame.data.get("source", -1)) != seat:
        return
    state = host.state
    if not is_own_play_phase(state, seat):
        return
    card = frame.data.get("card")
    type_id = getattr(card, "type", None)
    if not isinstance(type_id, str):
        return
    index = _MOSHI_TYPE_INDEX.get(type_id)
    if index is None:
        return
    record = _read(state, seat, MOSHI)
    if _slot_value(record, 0) == 0:
        _write(state, seat, MOSHI, set_mask=_set_slot(0, 0, index))
    elif _slot_value(record, 1) == 0:
        _write(state, seat, MOSHI, set_mask=_set_slot(record, 1, index))


def _moshi_reset(host: Any, frame: Any) -> None:
    """``TURN_START`` 簿记段：新回合开始 ⇒ 两个槽清零（含额外回合，同【尚义】/【执义】）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return
    _write(host.state, int(owner), MOSHI, clear_mask=_MOSHI_RECORD_MASK)


# ---------------------------------------------------------------------------
# 通用：公告（与执义同一写法：只写帧外缓冲，不进记录流）
# ---------------------------------------------------------------------------


def _announce(host: Any, skill_id: str, owner: int, frame: Any, key: str) -> None:
    if frame.data.get(key):
        return
    frame.data[key] = True
    announce = getattr(host, "announce_skill", None)
    if announce is not None:
        announce(int(owner), skill_id)


# ---------------------------------------------------------------------------
# 陈情
# ---------------------------------------------------------------------------


def _chenqing_seats(state: GameState, owner: int, dying: int) -> tuple[int, ...]:
    """「另一名其他角色」= 排除持有者与濒死者的存活角色（Q1 / 账本 L1253③）。"""
    return tuple(
        int(player.seat)
        for player in state.players
        if player.alive and int(player.seat) not in (int(owner), int(dying))
    )


def _chenqing_condition(host: Any, frame: Any) -> bool:
    owner = frame.data.get(MATCH_OWNER_KEY)
    target = frame.data.get("target")
    if owner is None or target is None:
        return False
    owner, target = int(owner), int(target)
    state = host.state
    if not state.player(owner).alive:
        return False
    if round_skill_uses(state, owner, CHENQING) >= 1:
        return False
    return bool(_chenqing_seats(state, owner, target))


def _chenqing_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：座位 → 记账 / 演出 → 摸 4 → 弃 4 → 四色判 → 视为使用【桃】。

    段机只按 effect 内的帧私有游标推进；`draw_for_hand` / `ask_selection` / 搬牌 / 桃
    都可能挂起，故每一段都先落进度再动作（G7）。
    """
    del answers
    state = host.state
    owner = int(frame.data["skill_owner"])
    dying = int(frame.data["target"])
    stage = frame.data.get(_CHENQING_STAGE, "seat")

    if stage == "seat":
        seat = frame.data.get(_CHENQING_SEAT)
        if seat is None:
            pool = _chenqing_seats(state, owner, dying)
            if not pool:
                return None
            answer = host.ask_option(
                frame,
                owner,
                Timing.NEAR_DEATH_ENTER,
                skill_id=_CHENQING_SEAT_ASK,
                options=tuple(seat_choice(seat) for seat in pool),
                optional=False,
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                return None
            seat = option_seat(answer)
            if int(seat) not in pool:
                return None
            frame.data[_CHENQING_SEAT] = int(seat)
        if not frame.data.get(_CHENQING_MARKED):
            frame.data[_CHENQING_MARKED] = True
            mark_round_skill_used(state, owner, CHENQING)
        _announce(host, CHENQING, owner, frame, _CHENQING_ANNOUNCED)
        frame.data[_CHENQING_STAGE] = "draw"
        stage = "draw"

    seat = int(frame.data[_CHENQING_SEAT])
    if stage == "draw":
        control = host.draw_for_hand(frame, seat, 4)
        if control == "stay":
            return "stay"
        if control is False:  # 两堆皆空 ⇒ 已判平局
            return None
        frame.data[_CHENQING_STAGE] = "discard"
        stage = "discard"

    if stage == "discard":
        picked = frame.data.get(_CHENQING_DISCARD)
        if picked is None:
            answer = host.ask_selection(
                frame,
                owner=_ASK_CHENQING_DISCARD,
                key=f"chenqing:discard:{seat}",
                actor=seat,
                timing=Timing.NEAR_DEATH_ENTER,
                spec=SelectionSpec(zones=(Zone.HAND, Zone.EQUIP), total=(4, 4)),
                skill_id=_ASK_CHENQING_DISCARD,
                build_face=lambda: host.selection_face(
                    seat, (Zone.HAND, Zone.EQUIP), reveal_hand=True
                ),
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                return None
            picked = tuple(int(card_id) for card_id in answer or ())
            if len(picked) != 4:
                return None
            frame.data[_CHENQING_DISCARD] = picked
        if not frame.data.get(_CHENQING_DISCARD_DONE):
            frame.data[_CHENQING_DISCARD_DONE] = True
            control = host.move_in_frame(
                frame,
                state.refs(tuple(int(card_id) for card_id in picked)),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=seat,
                actor=seat,
            )
            if control == "stay":
                return "stay"
        frame.data[_CHENQING_STAGE] = "peach"
        stage = "peach"

    if stage == "peach":
        if frame.data.get(_CHENQING_PEACH_DONE):
            return None
        frame.data[_CHENQING_PEACH_DONE] = True
        picked = tuple(int(card_id) for card_id in frame.data.get(_CHENQING_DISCARD) or ())
        suits = [state.card(card_id).suit for card_id in picked]
        if any(suit is None for suit in suits) or len(set(suits)) != 4:
            return None
        dying_player = state.player(dying)
        if not dying_player.alive or dying_player.hp >= 1:
            return None
        host.recover_from_peach(
            frame,
            pure_virtual_card(state, "peach"),
            asker=seat,
            dying=dying,
        )
        return "stay"
    return None


CHENQING_FLOW = SkillFlow(name="chenqing", steps=(), effect=_chenqing_effect)
"""【陈情】的零步流水线：只问「是否发动」，其余全在 effect（样板 = 神霈）。"""


# ---------------------------------------------------------------------------
# 默识
# ---------------------------------------------------------------------------


def _moshi_condition(host: Any, frame: Any) -> bool:
    """自己的结束阶段 ∧ 有手牌 ∧ 第一张记录此刻可用（Q4：不可用 ⇒ 连问都不问）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    if int(frame.data.get("source", -1)) != owner:
        return False
    state = host.state
    if not state.player(owner).alive or not state.player(owner).hand:
        return False
    first = _recorded_type(state, owner, 0)
    if first is None:
        return False
    return _usable(state, owner, first)


def _target_plan(state: GameState, owner: int, product: Any) -> tuple[tuple[int, ...], int, int]:
    """产物的合法池 + 玩家要选几个（0 = 由牌名决定，直取整池）。"""
    pool = tuple(int(seat) for seat in check_targets(state, owner, product))
    rule = behavior_for(product).target_rule
    low, high = rule.target_range(len(pool))
    if not pool or low <= 0 or high < low:
        return pool, 0, 0
    if low == high == len(pool):
        return pool, 0, 0
    return pool, low, high


def _ask_targets(
    host: Any,
    frame: Any,
    owner: int,
    product: Any,
    *,
    stage: str,
    targets_key: str,
    designation_key: str,
    target_ask: str,
    designation_ask: str,
) -> Any:
    """目标步 + 借刀附带指定；返回 ``(targets, designations)`` / ``_ASKING`` / ``None``。"""
    state = host.state
    targets = frame.data.get(targets_key)
    if targets is None:
        pool, low, high = _target_plan(state, owner, product)
        if not pool:
            if behavior_for(product).target_rule.target_count(0) > 0:
                return None
            targets = ()
        elif low == 0:
            targets = tuple(pool)
        elif high == 1:
            answer = host.ask_option(
                frame,
                owner,
                Timing.PHASE_FINISH,
                skill_id=target_ask,
                options=tuple(seat_choice(seat) for seat in pool),
                optional=False,
            )
            if host.suspended(answer):
                return _ASKING
            if host.cancelled(answer):
                return None
            picked = option_seat(answer)
            if int(picked) not in pool:
                return None
            targets = (int(picked),)
        else:
            # 全仓唯一的座位多选入口（`tests/test_seat_multi_select.py` 钉住唯一调用点）。
            from .active import _ask_multi_target_seats

            chosen = _ask_multi_target_seats(
                host,
                frame,
                owner,
                skill_id=target_ask,
                pool=tuple(pool),
                lo=low,
                hi=high,
                timing=Timing.PHASE_FINISH,
            )
            if chosen is _ASKING:
                return _ASKING
            if not chosen:
                return None
            targets = tuple(int(seat) for seat in chosen)
        frame.data[targets_key] = tuple(int(seat) for seat in targets)
    targets = tuple(int(seat) for seat in frame.data[targets_key])

    designations: tuple[int, ...] = ()
    if needs_designation(product):
        designation = frame.data.get(designation_key)
        if designation is None:
            if not targets:
                return None
            holder = int(targets[0])
            pool = tuple(int(seat) for seat in targets_within_attack_range(state, holder))
            if not pool:
                return None
            answer = host.ask_option(
                frame,
                owner,
                Timing.PHASE_FINISH,
                skill_id=designation_ask,
                options=tuple(seat_choice(seat) for seat in pool),
                optional=False,
            )
            if host.suspended(answer):
                return _ASKING
            if host.cancelled(answer):
                return None
            designation = option_seat(answer)
            if int(designation) not in pool:
                return None
            frame.data[designation_key] = int(designation)
        designations = (int(designation),)
    return targets, designations


def _use_product(
    host: Any,
    frame: Any,
    owner: int,
    card_id: int,
    type_id: str,
    *,
    stage: str,
) -> Any:
    """一张手牌当记录牌名使用：目标 / 附带指定 / 使用（挂起照透传）。"""
    state = host.state
    product = transformed_card(state, (int(card_id),), type_id)
    targets_key = _MOSHI_FIRST_TARGETS if stage == "first" else _MOSHI_SECOND_TARGETS
    designation_key = (
        _MOSHI_FIRST_DESIGNATION if stage == "first" else _MOSHI_SECOND_DESIGNATION
    )
    target_ask = _MOSHI_FIRST_TARGET_ASK if stage == "first" else _MOSHI_SECOND_TARGET_ASK
    designation_ask = (
        _MOSHI_FIRST_DESIGNATION_ASK if stage == "first" else _MOSHI_SECOND_DESIGNATION_ASK
    )
    result = _ask_targets(
        host,
        frame,
        owner,
        product,
        stage=stage,
        targets_key=targets_key,
        designation_key=designation_key,
        target_ask=target_ask,
        designation_ask=designation_ask,
    )
    if result is _ASKING:
        return _ASKING
    if result is None:
        return None
    targets, designations = result
    return product, targets, designations


def _moshi_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：第一张（流水线给牌）→ 目标 / 使用 → 第二张（可选）→ 目标 / 使用。"""
    state = host.state
    owner = int(frame.data["skill_owner"])
    stage = frame.data.get(_MOSHI_STAGE, "first")

    if stage == "first":
        picked = tuple(answers.get("card") or ())
        if not picked:
            return None
        first = _recorded_type(state, owner, 0)
        if first is None:
            return None
        card_id = int(picked[0])
        result = _use_product(host, frame, owner, card_id, first, stage="first")
        if result is _ASKING:
            return "stay"
        if result is None:
            return None
        product, targets, designations = result
        frame.data[_MOSHI_STAGE] = "second"
        _announce(host, MOSHI, owner, frame, _MOSHI_ANNOUNCED)
        host.start_use(
            product,
            source=owner,
            targets=tuple(targets),
            designations=tuple(designations),
            use_timing=Timing.PHASE_FINISH,
            counts=False,
        )
        return "stay"

    if stage != "second":
        return None
    if frame.data.get(_MOSHI_SECOND_DONE):
        return None

    second = _recorded_type(state, owner, 1)
    if second is None or not state.player(owner).hand or not _usable(state, owner, second):
        frame.data[_MOSHI_SECOND_DONE] = True
        return None

    card_id = frame.data.get(_MOSHI_SECOND_CARD)
    if card_id is None:
        answer = host.ask_selection(
            frame,
            owner=_ASK_MOSHI_SECOND_CARD,
            key="moshi:second-card",
            actor=owner,
            timing=Timing.PHASE_FINISH,
            spec=SelectionSpec(zones=(Zone.HAND,), total=(1, 1), optional=True),
            build_face=lambda: host.selection_face(owner, (Zone.HAND,), reveal_hand=True),
            skill_id=_ASK_MOSHI_SECOND_CARD,
        )
        if host.suspended(answer):
            return "stay"
        picked = tuple(int(value) for value in answer or ())
        if host.cancelled(answer) or not picked:
            frame.data[_MOSHI_SECOND_DONE] = True
            return None
        card_id = picked[0]
        frame.data[_MOSHI_SECOND_CARD] = int(card_id)

    result = _use_product(host, frame, owner, int(card_id), second, stage="second")
    if result is _ASKING:
        return "stay"
    if result is None:
        frame.data[_MOSHI_SECOND_DONE] = True
        return None
    product, targets, designations = result
    frame.data[_MOSHI_SECOND_DONE] = True
    host.start_use(
        product,
        source=owner,
        targets=tuple(targets),
        designations=tuple(designations),
        use_timing=Timing.PHASE_FINISH,
        counts=False,
    )
    return "stay"


MOSHI_FLOW = SkillFlow(
    name="moshi",
    # 第一张手牌是**可放弃**的一问（Q6）：Pass = 取消整条流程 ⇒ 第二段不问、不能单独发动。
    steps=(PickCards(zones=(Zone.HAND,), lo=1, hi=1, optional=True, key="card"),),
    effect=_moshi_effect,
)
"""【默识】的流水线：第一张手牌 → 手写段机（目标 / 使用 / 第二张）。"""


# ---------------------------------------------------------------------------
# 声明
# ---------------------------------------------------------------------------

_CHENQING_DEF = SkillDef(
    skill_id=CHENQING,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # 进入濒死状态时（求桃窗之前）；条件自校"有另一名其他角色 + 本轮未用过"。
        Hook(Timing.NEAR_DEATH_ENTER, flow=CHENQING_FLOW, condition=_chenqing_condition),
    ),
    requirement=_CHENQING_REQUIREMENT,
    step_requirements={
        "seat": "令一名角色摸四张牌并弃置四张牌",
        "discard": "弃置四张牌",
    },
)

_MOSHI_DEF = SkillDef(
    skill_id=MOSHI,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    # 座位常驻标签「默识1：杀；默识2：铁索连环」（数据构造器在 sgs_web.projection）。
    badge=BadgeKind.WINDOW,
    hooks=(
        # 记录（簿记：静默、不进玩家可见面）
        Hook(Timing.USE_ON_USE, handler=_moshi_note, forced=True, bookkeeping=True),
        # 每回合清零
        Hook(Timing.TURN_START, handler=_moshi_reset, forced=True, bookkeeping=True),
        # 真效果（自己的结束阶段）
        Hook(Timing.PHASE_FINISH, flow=MOSHI_FLOW, condition=_moshi_condition),
    ),
    requirement=_MOSHI_REQUIREMENT,
    step_requirements={
        "card": "将一张手牌当作你本回合出牌阶段内使用过的第一张基本牌或普通锦囊牌使用",
        "target": "选择目标",
        "designation": "选择其使用【杀】的目标",
        "second-card": "将一张手牌当作你本回合出牌阶段内使用过的第二张基本牌或普通锦囊牌使用",
    },
)

CAIWENJI_SP_SKILL_DEFS: tuple[SkillDef, ...] = (_CHENQING_DEF, _MOSHI_DEF)
"""SP蔡文姬的技能定义（由 :data:`sgs.skills.CATALOG` 末尾并入）。"""


def caiwenji_sp_skill_definitions() -> tuple[SkillDef, ...]:
    """SP武将组3·SP蔡文姬的技能定义。"""
    return CAIWENJI_SP_SKILL_DEFS

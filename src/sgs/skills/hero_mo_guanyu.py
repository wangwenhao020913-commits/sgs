"""魔·关羽（自制包 `homebrew`；mo-guanyu 票 01 / 03）。

牌面（票面 `01-mo-guanyu.md` §1，作者 2026-12-15 终稿；素材盘上的旧 `技能.txt` 不采用）：

    毒侵　锁定技，当你使用或打出一张牌时，你须选择一项：
          1. 失去1点体力并获得1枚“凶”；2. 弃置1张手牌。
    陷围　锁定技，一名其他角色的回合结束时，若你有“凶”，你须移去1枚“凶”并对其使用一张
          无距离限制的【杀】。此【杀】结算后，若你仍有“凶”，你减1点体力上限，然后对一名
          角色造成1点火焰伤害。
    武魔　一级：你可以将一张牌当任意一种【杀】使用或打出。
          二级：你以此法使用的【杀】无距离限制，当你本回合第二次以此法使用【杀】结算后
                摸1张牌。
          三级：你以此法使用的【杀】被【闪】抵消后，你可以移去目标角色1枚“凶”，再对其
                使用一张【杀】。
          四级：你以此法使用的【杀】对一名目标造成伤害时，你可以移去你1枚“凶”，令此伤害+1。
          升级：当此技能升级时，你摸1张牌（用户 2026-12-15 追补）。
    凶变　锁定技，①你的出牌阶段结束时，攻击范围内包含你的所有角色依次选择一项：
          1. 失去1点体力，令你获得1枚“凶”；2. 弃置1张牌并获得1枚“凶”。
          ②每轮限一次，当你失去所有手牌/进入濒死状态时，摸2张牌/回复1点体力并进入
          【鸷烈境】直到一名其它角色死亡。
    鸷烈境　魔状态①魔境拥有者的所有锁定技失效直到退出此魔境；②一名角色回合结束时，你须
          使用一张【杀】，此【杀】造成伤害后，受伤角色获得等同于伤害值的“凶”；③一名角色
          回合结束时，若其有“凶”，其须选择以下X项不同的选项（X为其“凶”数，至多为4）：
          1. 其移去1枚“凶”，你回复1点体力。若其不为你，你获得1枚“凶”。
          2. 你摸1张牌，然后你令另一名角色获得1枚“凶”（若没有符合的角色，你摸1张牌）。
          3. 你升级【武魔】（若已满级或没有【武魔】，其失去1点体力）。
          4. 其死亡。
          然后其失去所有的“凶”标记。④退境时清除魔境拥有者外所有角色的“凶”。

**三条共享事实**（mo-guanyu 票 03 的落点，而不是技能私有布局）：

- “凶” = 标记 `(name="凶", source_seat=G, source_skill_id=XIONG_SOURCE)`。四个技能 / 鸷烈境
  的转移与扩散**写同一个来源池**（票面 §0 / 03 的“凶的单一来源”）；XIONG_SOURCE 是**稳定的
  归属标识**（不是四技能之一），所以失去任意一条技能都不会把整池“凶”清空。
- “鸷烈境” = **引擎魔境**（mo-realm 票 02：`:attr:`Player.realm_id` <-
  ``hero.mo_guanyu.zhelie``；**不再用标记承载**）。它的**效果定义**
  `hero.mo_guanyu.zhelie` 是 `CarrierKind.REALM` 的独立声明（不是英雄的第五条技能），
  所以境内被 `ALL_LOCKED` 封掉的【毒侵】【陷围】【凶变】不影响它（`REALM` 来源登记在
  `_NEVER_SUPPRESSED_SOURCES`）；进 / 退境的副作用（①的 `ALL_LOCKED` /
  `UNTIL_OTHER_DEATH` 失效记录、④的清其他座位同源“凶”、两句播报）由引擎的
  `enter_realm` / `leave_realm` 调本模块声明的 `RealmDecl`，**不进同时机队列**（Q16）。
- 陷围 / 鸷烈境②的“须使用一张【杀】”用**强制响应窗口**（`WindowCause.XIANWEI / ZHELIE` +
  `RespondContext.mandatory`），实体、转化与合规提供者走同一扇 `RESPOND` + `USE` 面；
  回合一到 TURN_END 只选一套流程（`_turn_end_claimed`，02 Q2 A）。

本模块只做规则与询问；显示（凶 N、鸷烈境、失效态）由 `tools/sgs_web/projection.py` 的
BADGE_PROVIDERS / seat_display 提供。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any

from sgs.data import SkillType, hero_by_id, hero_skill_id
from sgs.effects import (
    SLASH_FAMILY_KEY,
    CandidateScope,
    CarrierKind,
    DamageNature,
    Modifier,
    ModifierContext,
    ModifierPoint,
    behavior_for,
    check_targets,
    is_slash,
    targets_within_attack_range,
)
from sgs.resolution import Control, Frame, Tag, has_tag
from sgs.state import (
    ActivateSkill,
    CardRef,
    FrameKind,
    GameState,
    MoveReason,
    Pass,
    RespondMode,
    SelectionSpec,
    SkillSuppressionPredicate,
    SkillSuppressionScope,
    UseCard,
    WindowCause,
    Zone,
    ZoneRef,
    alive_seats,
    seats_from,
)
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
    ActivationPlan,
    BadgeKind,
    Hook,
    RealmDecl,
    RealmExitReason,
    Seam,
    SeamKind,
    SkillDef,
    mark_round_skill_used,
    round_skill_uses,
    skill_level,
)
from .flow import option_seat, provide_face, seat_choice
from .heroes import conversion_skill_ids
from .virtual import single_conversion, source_available
from .move_after import hand_count_after, lost_cards, move_event

__all__ = [
    "DUQIN",
    "DUQIN_OPTION_TEXTS",
    "MO_GUANYU",
    "MO_ZHELIE",
    "XIANWEI",
    "XIONGBIAN",
    "XIONGBIAN_OPTION_TEMPLATES",
    "XIONG_MARK",
    "XIONG_SOURCE",
    "WUMO",
    "ZHELIE_OPTION_TEMPLATES",
    "conversion_voice_variant",
    "mo_guanyu_activation_plans",
    "mo_guanyu_skill_definitions",
]

MO_GUANYU = "mo_guanyu"
"""武将 id（`heroes.homebrew.json` 的条目）。"""
DUQIN = hero_skill_id(MO_GUANYU, "duqin")
XIANWEI = hero_skill_id(MO_GUANYU, "xianwei")
WUMO = hero_skill_id(MO_GUANYU, "wumo")
XIONGBIAN = hero_skill_id(MO_GUANYU, "xiongbian")
MO_ZHELIE = hero_skill_id(MO_GUANYU, "zhelie")
"""鸷烈境的**魔境效果** id（mo-realm 票 02：`carrier=REALM`；不是英雄卡上的第五条技能）。

它同时是**魔境 id**（`:attr:`Player.realm_id` 那一格的值，沿用票面约定的 id 与名字）。
"""
XIONG_SOURCE = hero_skill_id(MO_GUANYU, "xiong")
"""“凶”标记的稳定归属键（不是 `CATALOG` 里的一条技能）。"""
XIONG_MARK = "凶"
_ZHELIE_ENTER_ID = hero_skill_id(MO_GUANYU, "zhelie_enter")
_ZHELIE_EXIT_ID = hero_skill_id(MO_GUANYU, "zhelie_exit")
"""入 / 退境的**纯公告 id**（`descriptions.json` 的 `skill_names` 给中文名，不是技能）。"""

_WUMO_PRODUCTS: tuple[str, ...] = (SLASH_FAMILY_KEY, "fire_slash", "thunder_slash")
"""「任意一种【杀】」的三种产物（普通 / 火 / 雷；与谋武圣同一份闭集）。"""
_WUMO_SCOPES = (CandidateScope.PLAY, CandidateScope.RESPOND)
_CHASE = "wumo:chase"
_DUQIN_STAGE = "duqin_stage"
_DUQIN_CHOICE = "duqin_choice"
_WUMO_DRAW_KEY = "wumo_draw_pending"
_WUMO_DRAWN_KEY = "wumo_draw_done"
_WUMO_DAMAGE_DONE = "wumo_damage_done"
_ZHELIE_USE_KEY = "zhelie_use"
_TURN_END_SET_PREFIX = "mo_guanyu_turn_end_set"

_ASK_DUQIN_DISCARD = f"{DUQIN}:discard"
"""毒侵②「弃置 1 张手牌」的**询问位置**（`ask_selection` 的帧内缓存桶；票 22 / `test_ask_points`）。"""
_ASK_XIONGBIAN_DISCARD = f"{XIONGBIAN}:discard"
"""凶变① 项②「弃置 1 张牌」的选牌询问位置（逐座位用 `key="card:{seat}"` 分桶）。"""

_XIONG_DESCRIPTION = "由魔·关羽的技能产生的“凶”"

# 选项 id → 按钮文案：**中文的唯一第二份真源**在 `tools/sgs_web/static/options.js:OPTION_LABELS`
# （本仓纪律：前端按钮文案住那里；引擎随询问下发的 `option_texts` 是另一份，两份必须逐字
# 一致，`tests/test_web.py` 逐条对齐）。带 `{name}` 的模板用 `str.format(name=...)` 填
# 公开名称（`_seat_name`：魔·关羽的真名「关羽」）——牌面写的是方括号占位。
DUQIN_OPTION_TEXTS: Mapping[str, str] = MappingProxyType(
    {
        "duqin:lose_hp": "失去1点体力并获得1枚“凶”",
        "duqin:discard": "弃置1张手牌",
    }
)
"""【毒侵】两项（D1）的按钮文案。"""

XIONGBIAN_OPTION_TEMPLATES: Mapping[str, str] = MappingProxyType(
    {
        "xiongbian:lose_hp": "失去1点体力，令{name}获得1枚“凶”",
        "xiongbian:discard": "弃置1张牌并获得1枚“凶”",
    }
)
"""【凶变】① 的两项（F1）按钮文案；`{name}` = 公开名称（魔境拥有者的真名）。"""

ZHELIE_OPTION_TEMPLATES: Mapping[str, str] = MappingProxyType(
    {
        "zhelie:1": (
            "移去你的1枚“凶”，{name}回复1点体力。若你不是{name}，{name}获得1枚“凶”"
        ),
        "zhelie:2": (
            "{name}摸1张牌，然后令另一名角色获得1枚“凶”"
            "（若没有符合的角色，{name}摸1张牌）"
        ),
        "zhelie:3": "{name}升级【武魔】。若已满级或没有【武魔】，你失去1点体力",
        "zhelie:4": "你死亡",
    }
)
"""鸷烈境③ 四项（R4）按钮文案；多选弹窗逐行读 `optionText`（与【霆威】同一条路径）。"""


def _seat_name(state: GameState, seat: int) -> str:
    """座位的中文公开称呼：真名（无法解析则座位号 `N号位`）——选项文本用。"""
    player = state.player(int(seat))
    hero = hero_by_id(player.hero or "", pack_id=state.pack_id) if player.hero else None
    if hero is not None:
        return hero.true_name
    return f"{int(seat) + 1}号位"


def _current_target_of(frame: Frame) -> int | None:
    """C 段当前目标（`targets[cursor]`；无目标时退回使用者）——与 `Engine.current_target` 同读法。"""
    targets = tuple(int(seat) for seat in (frame.data.get("targets") or ()))
    source = frame.data.get("source")
    if not targets:
        return None if source is None else int(source)
    cursor = int(frame.data.get("cursor", 0) or 0)
    if 0 <= cursor < len(targets):
        return targets[cursor]
    return None


# ---------------------------------------------------------------------------
# “凶”与“鸷烈境”的写入面（统一来源池）
# ---------------------------------------------------------------------------


def _xiong_total(state: GameState, holder: int, owner: int) -> int:
    """``owner`` 来源、放在 ``holder`` 身上的“凶”总数（同来源合并为一条，仍按张数求和）。"""
    return sum(
        int(marker.count)
        for marker in state.player(int(holder)).markers
        if marker.name == XIONG_MARK
        and marker.source_seat == int(owner)
        and marker.source_skill_id == XIONG_SOURCE
    )


def _add_xiong(host: Any, frame: Frame, *, owner: int, holder: int, count: int = 1) -> bool:
    """给 ``holder`` 加 ``count`` 枚 ``owner`` 来源的“凶”（毒侵 / 凶变 / 境内 / 转移共用）。"""
    return host.add_marker(
        frame,
        int(holder),
        name=XIONG_MARK,
        source_seat=int(owner),
        source_skill_id=XIONG_SOURCE,
        count=int(count),
        description=_XIONG_DESCRIPTION,
    )


def _remove_xiong(
    host: Any, frame: Frame, *, owner: int, holder: int, count: int | None = 1
) -> bool:
    """移去 ``holder`` 身上 ``owner`` 来源的“凶”（``count=None`` = 清空该条）。"""
    return host.remove_marker(
        frame,
        int(holder),
        name=XIONG_MARK,
        source_seat=int(owner),
        source_skill_id=XIONG_SOURCE,
        count=count,
    )


def _clear_other_xiong(host: Any, frame: Frame, *, owner: int) -> None:
    """退境时清除**拥有者以外**所有角色身上 ``owner`` 来源的“凶”（04 明写保留 G 自己的）。"""
    for player in host.state.players:
        if int(player.seat) == int(owner):
            continue
        _remove_xiong(host, frame, owner=int(owner), holder=int(player.seat), count=None)


def _in_zhelie(state: GameState, owner: int) -> bool:
    """这个座位此刻在不在鸷烈境（唯一结构判据：**引擎魔境槽**上是鸷烈境，mo-realm 票 02）。

    旧判据是「拥有者身上那枚 `effect=ZHELIE` 的标记」——标记与 `MO_ZHELIE` 的 MARKER 定义
    已随本票删除，魔境状态由引擎持有（`:attr:`Player.realm_id`）。本函数是该读法的唯一入口。
    """
    return state.player(int(owner)).realm_id == MO_ZHELIE


def conversion_voice_variant(state: GameState, seat: int, skill_id: str) -> str | None:
    """转化技**发动那一刻**的台词变体目录（今天只有【武魔】：在鸷烈境里 ⇒ ``境内``）。

    转化技走的是"普通使用"记录面（没有帧、也没有 handler 的 ``announce_skill`` 调用点），
    故变体只能由引擎在记那条发动时现算（`Engine.note_skill_activation` 的 ``variant``）。
    口径与魔曹植 `_realm_variant` 相同：**在发动那一刻取**——接入层按当前座位状态重读会把
    同一批里后面刚退境的事件染成错分组（2026-12-15 实测：境内出的刀在退出后读成非境内）。
    """
    if str(skill_id) != WUMO:
        return None
    try:
        return "境内" if _in_zhelie(state, int(seat)) else None
    except (AttributeError, IndexError, TypeError, ValueError):
        return None


def _announce(
    host: Any, seat: int, skill_id: str, *, variant: str | None = None
) -> None:
    """播一次**真的发生**的技能表现（墨字 + 语音）；测试替身没有这条入口时静默跳过。

    ``variant`` 只服务素材分组（用户 2026-12-15 的语音口径，与 ``build-skill-voices.py`` 的
    ``voice/<技能>/<变体>/`` 一一对应）：凶变 = ``①`` / ``②``，鸷烈境 = ``开启`` / ``②`` / ``③``
    （圈号 = 牌面效果编号：② 出刀、③ 清算；用户 2026-12-15 把原 ①/② 顺延成 ②/③）。
    **没有素材的那一档不另造声音**——前端查不到文件就一声不出（「语音缺的先空着」），
    墨字照亮（同一份 ``announce_skill`` 缓冲，见 `Engine.announce_skill`）。
    """
    announce = getattr(host, "announce_skill", None)
    if announce is not None:
        announce(int(seat), skill_id, variant=variant)


def _enter_zhelie(host: Any, frame: Frame | None, owner: int) -> None:
    """进入鸷烈境（**唯一入口** = :meth:`Engine.enter_realm`；mo-realm 票 02）。

    本函数只是那一句的别名：入境（落魔境槽 + 取入境序号）由引擎做，进境副作用由本模块
    声明的 :func:`_zhelie_realm_enter` 跑（①的 `ALL_LOCKED` / `UNTIL_OTHER_DEATH` 失效记录
    + 「开启」播报）。已有境 / 已阵亡 ⇒ 引擎的 `enter_realm` 自己幂等返回。
    """
    host.enter_realm(frame, int(owner), MO_ZHELIE)


def _zhelie_realm_enter(host: Any, frame: Frame | None, owner: int) -> None:
    """鸷烈境的**进境副作用**（`RealmDecl.enter`）：① 的失效记录 + 「开启」播报。

    用户 2026-12-15 裁定 Q16：① 是**进 / 退境副作用**，不进同时机队列。魔境槽已由引擎落好
    （`Engine.enter_realm`），故这里只落"拥有者的所有锁定技失效直到退出此魔境"。
    后者是「凶变②」两个入口共同的进境动作，不提问、不压帧。
    """
    host.suppress_skills(
        int(owner),
        MO_ZHELIE,
        frame=frame,
        scope=SkillSuppressionScope.UNTIL_OTHER_DEATH,
        predicate=SkillSuppressionPredicate.ALL_LOCKED,
    )
    _announce(host, int(owner), _ZHELIE_ENTER_ID, variant="开启")


def _zhelie_realm_exit(
    host: Any, frame: Frame | None, owner: int, reason: RealmExitReason
) -> None:
    """鸷烈境的**退境副作用**（`RealmDecl.exit`）：解失效记录 → ④ 清别人同源“凶” → 播报。

    顺序与旧 `_leave_zhelie` 逐字相同：先解 `clear_suppression`（① 的作用域到期），再清
    **拥有者以外**所有角色身上本境来源的“凶”（保留拥有者自己的），最后播一句退境。
    **拥有者本人死亡**那一档不播报（旧 `_zhelie_death` 的 `announce=target != owner` 口径）。
    """
    owner = int(owner)
    _zhelie_realm_exit_quiet(host, frame, owner)
    if reason is not RealmExitReason.OWNER_DEATH:
        _announce(host, owner, _ZHELIE_EXIT_ID)


def _zhelie_realm_exit_quiet(host: Any, frame: Frame | None, owner: int) -> None:
    """退境副作用里**不出声**的那一半（解失效记录 + 清其他座位同源“凶”）。"""
    owner = int(owner)
    clear = getattr(host, "clear_suppression", None)
    if clear is not None:
        clear(owner, MO_ZHELIE, frame=frame)
    _clear_other_xiong(host, frame, owner=owner)


# ---------------------------------------------------------------------------
# 强制使用一张【杀】：陷围 / 鸷烈境②共用的窗口状态机
# ---------------------------------------------------------------------------


def _mandatory_slash(
    host: Any,
    frame: Frame,
    owner: int,
    timing: Timing,
    *,
    cause: WindowCause,
    prefix: str,
    fixed_targets: tuple[int, ...] = (),
    distance_exempt: bool = False,
    use_marker: str | None = None,
    target_ask: str | None = None,
    on_use: Callable[[], None] | None = None,
    use_timing: Timing | None = None,
    counts: bool = True,
    count_exempt: bool = False,
) -> str:
    """推进一次**必须使用【杀】**的响应窗口；返回 ``stay`` / ``done`` / ``none``。

    状态全部写在帧私有（``prefix`` 分桶），故 TURN_END 的挂起续跑从头重入也不会重问、重
    出牌。候选面与随后真询问读**同一份** ``RespondContext``（``mandatory=True``：没有 ``Pass``）。
    提供者产物（「合规提供者均可用」）：固定目标直接 ``start_use`` 到窗口目标；自由目标
    再问一次合法座位（``target_ask``）。**空候选不发死询问**（调用方据此决定是否收尾）。

    ``on_use``：这次窗口**真的开出一张【杀】**的那一刻回调（每张一次，用来播该技能的墨字 /
    语音）。出不了牌（``none`` / 还没走到 ``start_use``）不回调；挂起续跑不重复回调——
    ``start_use`` 之前就把 ``:stage`` 写成 ``"use"``，重入时走顶部 ``use → done`` 不再开牌。

    ``use_timing`` / ``counts`` = 这次使用的**时机标签**与**是否计入出牌次数**（缺省 = 引擎
    缺省：`None` / 计入）；``count_exempt`` = 候选生成时**不读次数上限**（武魔追杀的
    ``check_count`` 门槛）。武魔三级的追杀按【青龙偃月刀】的续杀口径传
    ``Timing.RESOLVE_BEFORE_EFFECT`` + ``counts=False`` + ``count_exempt=True``
    （Q4 A：豁免距离与次数——只关门槛、不记数）。
    """
    state = host.state
    stage_key = f"{prefix}:stage"
    providers_key = f"{prefix}:providers"
    produced_key = f"{prefix}:produced"
    target_key = f"{prefix}:target"

    def _issue(produced: Any, targets: tuple[int, ...], *, carry: bool) -> None:
        """窗口里真的开出一张【杀】：打标记、按路径交接代付者、回调表现。"""
        use = host.start_use(
            produced,
            source=owner,
            targets=targets,
            use_timing=use_timing,
            counts=counts,
        )
        if use_marker is not None:
            use.data[use_marker] = True
        if carry:
            _carry_payer(frame, use)
        if on_use is not None:
            on_use()

    while True:
        stage = frame.data.get(stage_key)
        if stage == "use":
            frame.data[stage_key] = "done"
            return "done"
        if stage in ("done", "none"):
            return str(stage)
        if stage == "provider_target":
            produced = frame.data.get(produced_key)
            if produced is None:
                frame.data[stage_key] = "none"
                return "none"
            pool = check_targets(state, owner, produced)
            if not pool:
                frame.data[stage_key] = "none"
                return "none"
            target = frame.data.get(target_key)
            if target is None:
                if len(pool) == 1:
                    target = int(pool[0])
                elif target_ask is None:
                    frame.data[stage_key] = "none"
                    return "none"
                else:
                    answer = host.ask_option(
                        frame,
                        owner,
                        timing,
                        skill_id=target_ask,
                        options=tuple(seat_choice(seat) for seat in pool),
                        optional=False,
                    )
                    if host.suspended(answer):
                        return "stay"
                    if host.cancelled(answer):
                        frame.data[stage_key] = "none"
                        return "none"
                    target = option_seat(answer)
                frame.data[target_key] = int(target)
            frame.data[stage_key] = "use"
            _issue(produced, (int(target),), carry=False)
            return "stay"
        # 提供者展开中 ⇒ 先把它续完
        control, satisfied, produced = host.advance_provider(frame, timing)
        if control is not None:
            return "stay"
        if satisfied is not None and satisfied and produced is not None:
            if fixed_targets:
                target = int(fixed_targets[0])
                if target in check_targets(
                    state, owner, produced, distance_exempt=distance_exempt
                ):
                    frame.data[stage_key] = "use"
                    _issue(produced, (target,), carry=True)
                    return "stay"
            else:
                pool = check_targets(state, owner, produced)
                if pool:
                    if len(pool) == 1:
                        frame.data[stage_key] = "use"
                        _issue(produced, (int(pool[0]),), carry=True)
                        return "stay"
                    frame.data[produced_key] = produced
                    frame.data[stage_key] = "provider_target"
                    continue
            # 产物目标不合法 / 供不起 ⇒ 视同这次提供者作废，回到窗口
        providers_used = tuple(frame.data.get(providers_key, ()))
        ctx = host.respond_context(
            frame,
            owner,
            cause=cause,
            required=SLASH_FAMILY_KEY,
            target=owner,
            mode=RespondMode.USE,
            use_targets=tuple(int(seat) for seat in fixed_targets),
            providers_used=providers_used,
            distance_exempt=distance_exempt,
            mandatory=True,
            count_exempt=count_exempt,
        )
        if not host.respond_candidates(owner, ctx):
            frame.data[stage_key] = "none"
            return "none"
        action = host.ask_respond(frame, owner, timing, ctx)
        if host.suspended(action):
            return "stay"
        if host.cancelled(action):
            frame.data[stage_key] = "none"
            return "none"
        if isinstance(action, ActivateSkill):
            if not host.provider_registered(action.skill_id):
                raise NotImplementedError(
                    f"{cause.value} 窗口没有判定式提供者：{action.skill_id!r}"
                )
            frame.data[providers_key] = (*providers_used, action.skill_id)
            from .lord_request import LORD_REQUEST_DELIVER_KEY

            frame.data[LORD_REQUEST_DELIVER_KEY] = True
            control, satisfied, produced = host.start_provider(
                frame,
                action.skill_id,
                owner,
                timing,
                required=SLASH_FAMILY_KEY,
            )
            if control is not None:
                return "stay"
            if satisfied and produced is not None:
                # 本轮提供者已收尾：立刻按产物处理（同一条路径的下一圈还没走）
                frame.data[stage_key] = None
                frame.data[produced_key] = produced
                if fixed_targets:
                    target = int(fixed_targets[0])
                    if target in check_targets(
                        state, owner, produced, distance_exempt=distance_exempt
                    ):
                        frame.data[stage_key] = "use"
                        _issue(produced, (target,), carry=True)
                        return "stay"
                    frame.data[stage_key] = None
                    continue
                pool = check_targets(state, owner, produced)
                if pool:
                    if len(pool) == 1:
                        frame.data[stage_key] = "use"
                        _issue(produced, (int(pool[0]),), carry=True)
                        return "stay"
                    frame.data[stage_key] = "provider_target"
                    continue
                frame.data[stage_key] = None
                continue
            continue
        if isinstance(action, UseCard):
            frame.data[stage_key] = "use"
            _issue(
                action.card,
                tuple(int(seat) for seat in action.targets),
                carry=False,
            )
            return "stay"
        # 其余（理论上只有 Pass；mandatory 下引擎不会给）⇒ 视为无牌可出
        frame.data[stage_key] = "none"
        return "none"


def _carry_payer(window_frame: Frame, use_frame: Frame) -> None:
    """把求助型提供者的代付者搬到 USE 帧（与乱武 / 借刀同一条交接）。"""
    from .lord_request import carry_payer

    carry_payer(window_frame, use_frame)


# ---------------------------------------------------------------------------
# 毒侵
# ---------------------------------------------------------------------------


_DUQIN_REQUIREMENT = (
    "锁定技，当你使用或打出一张牌时，你须选择一项："
    "1.失去1点体力并获得1枚“凶”；2.弃置1张手牌。"
)
_DUQIN_STEPS = {
    "choose": "毒侵：请选择一项",
    "card": "毒侵：请弃置1张手牌",
}


def _duqin_condition(host: Any, frame: Frame) -> bool:
    """「当你使用或打出一张牌时」：这次的用牌 / 打出者就是持有者本人。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    return owner is not None and frame.data.get("source") == owner


def _duqin_discardable(state: GameState, owner: int, frame: Frame) -> tuple[int, ...]:
    """可弃的手牌：自己手牌区里**排除已付来源**（这次使用 / 打出的那张或它的虚拟来源）。"""
    player = state.player(int(owner))
    banned: set[int] = set()
    card = frame.data.get("card")
    if card is not None:
        if getattr(card, "virtual_sources", ()):
            banned.update(int(card_id) for card_id in card.virtual_sources)
        else:
            banned.add(int(getattr(card, "card_id", -1)))
    return tuple(
        int(card_id) for card_id in player.hand if int(card_id) not in banned
    )


def _duqin_face(
    host: Any, state: GameState, owner: int, frame: Frame
) -> tuple[tuple[Any, ...], tuple[int, ...]]:
    """毒侵弃牌面：自己的手牌槽里**剔掉已付来源**（正在使用 / 打出的那张或虚拟来源）。"""
    slots, card_ids = host.selection_face(owner, (Zone.HAND,), reveal_hand=True)
    allowed = set(_duqin_discardable(state, owner, frame))
    kept = [
        (slot, int(card_id))
        for slot, card_id in zip(slots, card_ids)
        if int(card_id) in allowed
    ]
    return tuple(slot for slot, _ in kept), tuple(card_id for _, card_id in kept)


def _duqin(host: Any, frame: Frame) -> Control:
    """毒侵的强制段：选项 ① 失体力得「凶」/ ② 弃 1 张手牌；重入按帧私有游标。"""
    state = host.state
    owner = int(frame.data[MATCH_OWNER_KEY])
    stage = frame.data.get(_DUQIN_STAGE)
    if stage == "done":
        return None
    if stage is None:
        available = _duqin_discardable(state, owner, frame)
        if not available:
            choice = "duqin:lose_hp"
        else:
            answer = host.ask_option(
                frame,
                owner,
                Timing.USE_ON_USE if frame.kind is FrameKind.USE else Timing.PLAY_ON_PLAY,
                skill_id=f"{DUQIN}:choose",
                options=tuple(DUQIN_OPTION_TEXTS),
                optional=False,
                option_texts=DUQIN_OPTION_TEXTS,
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                return None
            choice = str(answer.choice)
        frame.data[_DUQIN_CHOICE] = choice
        frame.data[_DUQIN_STAGE] = (
            "lose_hp" if choice == "duqin:lose_hp" else "discard"
        )
        stage = frame.data[_DUQIN_STAGE]
    if stage == "lose_hp":
        frame.data[_DUQIN_STAGE] = "hp_pushed"
        host.push_frame(
            FrameKind.LIFE_DECREASE,
            {"target": owner, "source": None, "amount": 1},
            timing=Timing.LIFE_DECREASE_BEFORE,
        )
        return "stay"
    if stage == "hp_pushed":
        _add_xiong(host, frame, owner=owner, holder=owner)
        frame.data[_DUQIN_STAGE] = "done"
        _announce(host, owner, DUQIN)
        return None
    if stage == "discard":
        answer = host.ask_selection(
            frame,
            owner=_ASK_DUQIN_DISCARD,
            key="card",
            actor=owner,
            timing=Timing.USE_ON_USE
            if frame.kind is FrameKind.USE
            else Timing.PLAY_ON_PLAY,
            spec=SelectionSpec(zones=(Zone.HAND,), total=(1, 1), optional=False),
            build_face=lambda: _duqin_face(host, state, owner, frame),
            skill_id=DUQIN,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            return None
        chosen = tuple(int(card_id) for card_id in answer)
        if not chosen:
            frame.data[_DUQIN_STAGE] = "done"
            return None
        # 从选择面里排除已付来源：面已经由 build_face 铺出，但那张牌若仍在手牌区
        # （PLAY_ON_PLAY 的时机），仍在面上。这里再挡一次——选了来源牌就换成 ① 之外
        # 的“先付后弃”不成立，按等价空选取消（不发第二问）。
        if not set(chosen) <= set(_duqin_discardable(state, owner, frame)):
            frame.data[_DUQIN_STAGE] = "done"
            return None
        control = host.move_in_frame(
            frame,
            state.refs(chosen),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
        frame.data[_DUQIN_STAGE] = "done"
        _announce(host, owner, DUQIN)
        return None
    return None


# ---------------------------------------------------------------------------
# 陷围
# ---------------------------------------------------------------------------


_XIANWEI_REQUIREMENT = (
    "锁定技，一名其他角色的回合结束时，若你有“凶”，你须移去1枚“凶”并对其使用一张"
    "无距离限制的【杀】。此【杀】结算后，若你仍有“凶”，你减1点体力上限，然后对一名角色"
    "造成1点火焰伤害。"
)
_XIANWEI_STEPS = {
    "fire": "陷围：请选择一名角色，对其造成1点火焰伤害",
}


def _turn_end_set_key(owner: int) -> str:
    return f"{_TURN_END_SET_PREFIX}:{int(owner)}"


def _xianwei_condition(host: Any, frame: Frame) -> bool:
    """「一名**其他**角色的回合结束时 ∧ 你有凶」：另一个人的回合末、G 有凶。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    turn = frame.data.get("source")
    if owner is None or turn is None:
        return False
    owner = int(owner)
    state = host.state
    if int(turn) == owner or not state.player(owner).alive:
        return False
    if _in_zhelie(state, owner):
        return False
    if _xiong_total(state, owner, owner) <= 0:
        return False
    chosen = frame.data.get(_turn_end_set_key(owner))
    return chosen in (None, "xianwei")


def _xianwei_turn_end(host: Any, frame: Frame) -> Control:
    """陷围的回合末强制段（Q1 A：先去 1 凶，出不了杀就结束；结算后仍有凶才烧）。"""
    state = host.state
    owner = int(frame.data[MATCH_OWNER_KEY])
    turn = int(frame.data["source"])
    prefix = f"{XIANWEI}:{owner}"
    memo_key = _turn_end_set_key(owner)
    chosen = frame.data.get(memo_key)
    if chosen not in (None, "xianwei"):
        return None
    frame.data[memo_key] = "xianwei"
    while True:
        stage = frame.data.get(f"{prefix}:stage")
        if stage == "done":
            return None
        if stage is None:
            if not _remove_xiong(host, frame, owner=owner, holder=owner):
                frame.data[f"{prefix}:stage"] = "done"
                return None
            frame.data[f"{prefix}:stage"] = "window"
            _announce(host, owner, XIANWEI)
            stage = "window"
        if stage == "window":
            status = _mandatory_slash(
                host,
                frame,
                owner,
                Timing.TURN_END,
                cause=WindowCause.XIANWEI,
                prefix=f"{prefix}:window",
                fixed_targets=(turn,),
                distance_exempt=True,
            )
            if status == "stay":
                return "stay"
            if status == "none":
                frame.data[f"{prefix}:stage"] = "done"
                return None
            frame.data[f"{prefix}:stage"] = "post"
            stage = "post"
        if stage == "post":
            if not state.player(owner).alive or _xiong_total(state, owner, owner) <= 0:
                frame.data[f"{prefix}:stage"] = "done"
                return None
            frame.data[f"{prefix}:stage"] = "maxlife"
            # 二段（减上限 + 火伤）也演一次：用户 2026-12-15「限围二段效果补上语音」。
            # 与一段（移凶出刀，stage None 的那一次）各一条墨字 / 语音；本分支只进一次
            # （下一行的阶段先写成 maxlife，挂起续跑走 maxlife 那支）。
            _announce(host, owner, XIANWEI)
            if host.reduce_hp_max(frame, owner, 1) == "stay":
                return "stay"
            return None
        if stage == "maxlife":
            if not state.player(owner).alive:
                frame.data[f"{prefix}:stage"] = "done"
                return None
            pool = alive_seats(state)
            if not pool:
                frame.data[f"{prefix}:stage"] = "done"
                return None
            if len(pool) == 1:
                target = int(pool[0])
            else:
                answer = host.ask_option(
                    frame,
                    owner,
                    Timing.TURN_END,
                    skill_id=f"{XIANWEI}:fire",
                    options=tuple(seat_choice(seat) for seat in pool),
                    optional=False,
                )
                if host.suspended(answer):
                    return "stay"
                if host.cancelled(answer):
                    frame.data[f"{prefix}:stage"] = "done"
                    return None
                target = option_seat(answer)
            frame.data[f"{prefix}:stage"] = "fire"
            host.push_frame(
                FrameKind.DAMAGE,
                {
                    "source": owner,
                    "targets": (int(target),),
                    "card": None,
                    "channel": None,
                    "use_timing": frame.data.get("use_timing"),
                    "target": int(target),
                    "nature": DamageNature.FIRE,
                    "chain": False,
                    "amount": 1,
                },
                timing=Timing.DAMAGE_DEAL,
            )
            return "stay"
        if stage == "fire":
            frame.data[f"{prefix}:stage"] = "done"
            return None
        return None


# ---------------------------------------------------------------------------
# 武魔
# ---------------------------------------------------------------------------


_WUMO_REQUIREMENT = (
    "一级：你可以将一张牌当任意一种【杀】使用或打出。二级：你以此法使用的【杀】无距离"
    "限制，当你本回合第二次以此法使用【杀】结算后摸1张牌。三级：你以此法使用的【杀】被"
    "【闪】抵消后，你可以移去目标角色1枚“凶”，再对其使用一张【杀】。四级：你以此法使用"
    "的【杀】对一名目标造成伤害时，你可以移去你1枚“凶”，令此伤害+1。"
    "当此技能升级时，你摸1张牌。"
)


def _seat_variant(prefix: str, text: str) -> dict[str, str]:
    """按座位号 1..8 生成 `prefix:<seat>` 的逐步文案（服务端替换“方括号里的数字”）。"""
    return {
        f"{prefix}:{seat}": text.replace("[座位]", f"{seat + 1}号位")
        for seat in range(8)
    }


_WUMO_STEPS: dict[str, str] = {
    "card": "武魔：请选择一张牌当【杀】使用或打出",
    "product": "武魔：请选择【杀】的种类",
    "seat": "武魔：请选择【杀】的目标",
    "damage": "武魔：是否移去你的1枚“凶”，令此伤害+1？",
}
_WUMO_STEPS.update(
    _seat_variant(
        "chase", "武魔：是否移去[座位]的1枚“凶”，再对其使用一张【杀】？"
    )
)
_WUMO_STEPS.update(
    _seat_variant("chase_card", "武魔：请对[座位]再使用一张【杀】")
)


def _wumo_candidates(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """【武魔】① 的转化候选：手牌 ∪ 装备区的一张牌 × 三种【杀】。"""
    if ctx.card is not None or ctx.owner != ctx.subject:
        return current
    player = state.player(ctx.subject)
    cards = (*player.hand, *player.equip)
    if not cards:
        return current
    found = list(current)
    for product in _WUMO_PRODUCTS:
        found.extend(
            single_conversion(
                state,
                ctx,
                target_type_id=product,
                cards=cards,
                scopes=(CandidateScope.PLAY, CandidateScope.RESPOND),
            )
        )
    return tuple(found)


def _wumo_source_filter(
    state: GameState, seat: int, product: str, sources: tuple[int, ...]
) -> bool:
    """来源谓词：恰好 1 张、在手牌或装备区（判定区不算），产物是三种【杀】之一。"""
    if product not in _WUMO_PRODUCTS:
        return False
    player = state.player(int(seat))
    pool = (*player.hand, *player.equip)
    return len(sources) == 1 and source_available(state, tuple(sources), pool)


def _wumo_range_exempt(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """二级：**以此法使用的【杀】无距离限制**（追加全部存活座位；只豁免距离两条判据）。"""
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    if not is_slash(behavior_for(ctx.card)):
        return current
    if skill_level(state, int(ctx.subject), WUMO) < 2:
        return current
    if WUMO not in conversion_skill_ids(state, int(ctx.subject), ctx.card):
        return current
    return tuple(dict.fromkeys((*current, *alive_seats(state))))


def _wumo_use_condition(host: Any, frame: Frame) -> bool:
    """「你以此法使用【杀】」= 用牌者是我 ∧ 渠道牌是【杀】族 ∧ 归属含【武魔】。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    card = frame.data.get("card")
    if card is None or not is_slash(behavior_for(card)):
        return False
    return WUMO in conversion_skill_ids(host.state, int(owner), card)


def _wumo_note_use(host: Any, frame: Frame) -> None:
    """簿记段（不进「先结哪一条」的面）：一级起记每回合序号；第 2 张且使用时已二级才挂摸牌。"""
    owner = int(frame.data[MATCH_OWNER_KEY])
    state = host.state
    player = state.player(owner)
    if player.wumo_use_turn != state.turn_seq:
        player.wumo_use_turn = state.turn_seq
        player.wumo_use_count = 0
    player.wumo_use_count += 1
    if (
        player.wumo_use_count == 2
        and skill_level(state, owner, WUMO) >= 2
    ):
        frame.data[_WUMO_DRAW_KEY] = True


def _wumo_draw_condition(host: Any, frame: Frame) -> bool:
    owner = frame.data.get(MATCH_OWNER_KEY)
    return (
        owner is not None
        and frame.data.get("source") == owner
        and bool(frame.data.get(_WUMO_DRAW_KEY))
    )


def _wumo_draw(host: Any, frame: Frame) -> Control:
    """二级：第 2 张武魔【杀】**整次结算后**摸 1 张（按 USE 帧旗标，嵌套不提前 / 不重复）。"""
    if frame.data.get(_WUMO_DRAWN_KEY):
        return None
    frame.data[_WUMO_DRAWN_KEY] = True
    owner = int(frame.data[MATCH_OWNER_KEY])
    control = host.draw_for_hand(frame, owner, 1)
    if control == "stay":
        return "stay"
    return None


def _wumo_damage_condition(host: Any, frame: Frame) -> bool:
    """四级：此武魔杀的直接目标受伤时（传导不算）、等级 ≥ 4 ∧ 我有凶 ∧ 非防止 / 归零。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    if bool(frame.data.get("chain")):
        return False
    amount = int(frame.data.get("amount", 0) or 0)
    if amount <= 0 or has_tag(frame, Tag.PREVENTED):
        return False
    card = frame.data.get("card")
    if card is None or not is_slash(behavior_for(card)):
        return False
    state = host.state
    if skill_level(state, int(owner), WUMO) < 4:
        return False
    if WUMO not in conversion_skill_ids(state, int(owner), card):
        return False
    return _xiong_total(state, int(owner), int(owner)) > 0


def _wumo_damage(host: Any, frame: Frame) -> Control:
    """四级：每个直接目标分别问一次；确认才移去自己 1 凶并令本次伤害 +1（写入 amount）。"""
    if frame.data.get(_WUMO_DAMAGE_DONE):
        return None
    owner = int(frame.data[MATCH_OWNER_KEY])
    answer = host.ask_option(
        frame,
        owner,
        Timing.DAMAGE_DEAL,
        skill_id=f"{WUMO}:damage",
        options=("wumo:damage",),
        optional=True,
    )
    if host.suspended(answer):
        return "stay"
    if host.cancelled(answer) or isinstance(answer, Pass):
        frame.data[_WUMO_DAMAGE_DONE] = True
        return None
    if not _remove_xiong(host, frame, owner=owner, holder=owner):
        frame.data[_WUMO_DAMAGE_DONE] = True
        return None
    frame.data[_WUMO_DAMAGE_DONE] = True
    frame.data["amount"] = int(frame.data.get("amount", 0) or 0) + 1
    return None


def _chase_available(state: GameState, frame: Frame, owner: int) -> bool:
    """三级：自己的武魔杀被闪抵消 ∧ 等级 ≥ 3 ∧ 该目标有我的凶 ∧ 我真供得起一张【杀】。"""
    if not state.player(int(owner)).alive:
        return False
    if frame.data.get("source") != owner:
        return False
    card = frame.data.get("card")
    if card is None or not is_slash(behavior_for(card)):
        return False
    if WUMO not in conversion_skill_ids(state, int(owner), card):
        return False
    if skill_level(state, int(owner), WUMO) < 3:
        return False
    target = _current_target_of(frame)
    if target is None or not state.player(int(target)).alive:
        return False
    if _xiong_total(state, int(target), int(owner)) <= 0:
        return False
    return bool(provide_face(state, int(owner), SLASH_FAMILY_KEY, (Zone.HAND, Zone.EQUIP))[0])


def _wumo_activation_plans() -> dict[str, Any]:
    """`ACTIVATION_PLANS` 的武魔条目：**只**给被闪抵消的接缝做可用性闸门。"""

    def _plan(state: GameState, frame: Frame, instance: Any) -> ActivationPlan:
        if frame.kind is FrameKind.RESOLVE and frame.data.get("canceled"):
            return ActivationPlan(
                optional=True,
                available=_chase_available(state, frame, int(instance.owner)),
            )
        return ActivationPlan(optional=True, available=True)

    return {WUMO: _plan}


def mo_guanyu_activation_plans() -> dict[str, Any]:
    """对外入口：`CATALOG` 的 `ACTIVATION_PLANS` 末尾并入本模块的武魔闸门。"""
    return _wumo_activation_plans()


def _wumo_chase(host: Any, frame: Frame) -> Control:
    """三级（接缝，强制段）：确认 → 追杀的【杀】窗口 → 移目标 1 凶 → 沿用目标续杀。

    **追杀那一步走响应窗口**（`WindowCause.WUMO_CHASE`，与陷围 / 鸷烈境②同一个
    `_mandatory_slash`）：固定目标、豁免距离与次数（Q4 A：按【青龙偃月刀】的续杀口径）、
    确认之后没有 ``Pass``。**必须是窗口而不是 `ask_selection` 的“提供一张 B”面**：
    后者一张来源牌只映射到第一个产物（用户 2026-12-15 报障：「追杀的杀没法使用武魔自由
    选择属性」）——window 的转化清单才是普通 / 火 / 雷三种产物各一条。移去目标 1 凶排在
    `on_use`（真的开出这一刀的那一刻；出不了牌不扣）。
    """
    owner_raw = frame.data.get(MATCH_OWNER_KEY)
    if owner_raw is None:
        return None
    owner = int(owner_raw)
    if not _chase_available(host.state, frame, owner):
        return None
    target = _current_target_of(frame)
    if target is None:
        return None
    prefix = f"{WUMO}:{owner}:chase"
    if frame.data.get(f"{prefix}:done"):
        return None
    stage = frame.data.get(f"{prefix}:stage")
    if stage is None:
        answer = host.ask_option(
            frame,
            owner,
            Timing.RESOLVE_BEFORE_EFFECT,
            skill_id=f"{WUMO}:chase:{target}",
            options=(_CHASE,),
            optional=True,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer) or isinstance(answer, Pass):
            return None
        frame.data[f"{prefix}:stage"] = "window"
        stage = "window"
    if stage == "window":
        status = _mandatory_slash(
            host,
            frame,
            owner,
            Timing.RESOLVE_BEFORE_EFFECT,
            cause=WindowCause.WUMO_CHASE,
            prefix=f"{prefix}:window",
            fixed_targets=(int(target),),
            distance_exempt=True,
            use_timing=Timing.RESOLVE_BEFORE_EFFECT,
            counts=False,
            count_exempt=True,
            on_use=lambda: _remove_xiong(
                host, frame, owner=owner, holder=int(target), count=1
            ),
        )
        if status == "stay":
            return "stay"
        frame.data[f"{prefix}:done"] = True
        return None
    return None


# ---------------------------------------------------------------------------
# 凶变
# ---------------------------------------------------------------------------


_XIONGBIAN_REQUIREMENT = (
    "锁定技，①你的出牌阶段结束时，攻击范围内包含你的所有角色依次选择一项："
    "1.失去1点体力，令你获得1枚“凶”；2.弃置1张牌并获得1枚“凶”。"
    "②每轮限一次，当你失去所有手牌/进入濒死状态时，摸2张牌/回复1点体力并进入"
    "【鸷烈境】直到一名其它角色死亡。"
)
_XIONGBIAN_STEPS = {
    "choose": "凶变：请选择一项",
    "card": "凶变：请弃置1张牌",
}


def _xiongbian_play_end_condition(host: Any, frame: Frame) -> bool:
    """「你的出牌阶段结束时」= 帧的回合角色 / `source` 就是持有者，且有人在范围内。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    return bool(_xiongbian_targets(host.state, int(owner)))


def _xiongbian_targets(state: GameState, owner: int) -> tuple[int, ...]:
    """攻击范围内包含 G 的其他存活角色（按当前回合角色起的行动顺序）。"""
    in_range = {
        int(player.seat)
        for player in state.players
        if player.alive
        and int(player.seat) != int(owner)
        and int(owner) in targets_within_attack_range(state, int(player.seat))
    }
    return tuple(
        seat
        for seat in seats_from(state, owner, len(state.players))
        if seat in in_range
    )


def _xiongbian_play_end(host: Any, frame: Frame) -> Control:
    """凶变①：出牌阶段结束定名单 → 逐人二选一（不能弃则直行①；临问重算资格）。"""
    state = host.state
    owner = int(frame.data[MATCH_OWNER_KEY])
    prefix = f"{XIONGBIAN}:{owner}:play_end"
    order = frame.data.get(f"{prefix}:order")
    if order is None:
        order = _xiongbian_targets(state, owner)
        frame.data[f"{prefix}:order"] = order
        frame.data[f"{prefix}:cursor"] = 0
        if order:
            _announce(host, owner, XIONGBIAN, variant="①")
    cursor = int(frame.data.get(f"{prefix}:cursor", 0))
    order = tuple(int(seat) for seat in order)
    while cursor < len(order):
        seat = order[cursor]
        stage = frame.data.get(f"{prefix}:stage:{seat}")
        if stage == "done":
            cursor += 1
            frame.data[f"{prefix}:cursor"] = cursor
            continue
        if stage == "hp_pushed":
            # ① 的半句「令你获得 1 枚“凶”」是**这一次选择**的效果：该角色可能在刚失去体力
            # 的濒死结算里阵亡，但受益者 G 仍在场 ⇒ 照常兑现（排在"跳过已死亡者"之前）。
            _add_xiong(host, frame, owner=owner, holder=owner)
            frame.data[f"{prefix}:stage:{seat}"] = "done"
            cursor += 1
            frame.data[f"{prefix}:cursor"] = cursor
            continue
        if not state.player(seat).alive:
            frame.data[f"{prefix}:stage:{seat}"] = "done"
            cursor += 1
            frame.data[f"{prefix}:cursor"] = cursor
            continue
        if stage is None:
            player = state.player(seat)
            if not player.hand and not player.equip:
                choice = "xiongbian:lose_hp"
            else:
                answer = host.ask_option(
                    frame,
                    seat,
                    Timing.PHASE_PLAY_END,
                    skill_id=f"{XIONGBIAN}:choose",
                    options=tuple(XIONGBIAN_OPTION_TEMPLATES),
                    optional=False,
                    option_texts={
                        option: text.format(name=_seat_name(state, owner))
                        for option, text in XIONGBIAN_OPTION_TEMPLATES.items()
                    },
                )
                if host.suspended(answer):
                    return "stay"
                if host.cancelled(answer):
                    return None
                choice = str(answer.choice)
            frame.data[f"{prefix}:choice:{seat}"] = choice
            frame.data[f"{prefix}:stage:{seat}"] = (
                "lose_hp" if choice == "xiongbian:lose_hp" else "discard"
            )
            stage = frame.data[f"{prefix}:stage:{seat}"]
        if stage == "lose_hp":
            frame.data[f"{prefix}:stage:{seat}"] = "hp_pushed"
            host.push_frame(
                FrameKind.LIFE_DECREASE,
                {"target": seat, "source": None, "amount": 1},
                timing=Timing.LIFE_DECREASE_BEFORE,
            )
            return "stay"
        if stage == "discard":
            player = state.player(seat)
            if not player.hand and not player.equip:
                # 临问重算：前面步骤把牌清空了 ⇒ 改走 ①（失体力 + G 得凶）
                frame.data[f"{prefix}:choice:{seat}"] = "xiongbian:lose_hp"
                frame.data[f"{prefix}:stage:{seat}"] = "lose_hp"
                continue
            picked = host.ask_selection(
                frame,
                owner=_ASK_XIONGBIAN_DISCARD,
                key=f"card:{seat}",
                actor=seat,
                timing=Timing.PHASE_PLAY_END,
                spec=SelectionSpec(
                    zones=(Zone.HAND, Zone.EQUIP),
                    total=(1, 1),
                    optional=False,
                ),
                build_face=lambda: host.selection_face(
                    seat, (Zone.HAND, Zone.EQUIP), reveal_hand=True
                ),
                skill_id=XIONGBIAN,
            )
            if host.suspended(picked):
                return "stay"
            if host.cancelled(picked):
                return None
            cards = tuple(int(card_id) for card_id in picked)
            if not cards:
                return None
            control = host.move_in_frame(
                frame,
                state.refs(cards),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=seat,
                actor=seat,
            )
            if control == "stay":
                return "stay"
            _add_xiong(host, frame, owner=owner, holder=seat)
            frame.data[f"{prefix}:stage:{seat}"] = "done"
            cursor += 1
            frame.data[f"{prefix}:cursor"] = cursor
            continue
        return None
    return None


def _xiongbian_last_hand_condition(host: Any, frame: Frame) -> bool:
    """「当你失去所有手牌时」：失去手牌后手牌归零 ∧ 本轮额度未用 ∧ 不在境内。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    state = host.state
    if not state.player(owner).alive or _in_zhelie(state, owner):
        return False
    if round_skill_uses(state, owner, XIONGBIAN) > 0:
        return False
    move = move_event(frame)
    if move is None or not lost_cards(move, owner, zone=Zone.HAND):
        return False
    frozen = hand_count_after(move, state.uid_of(owner))
    if frozen is not None:
        return frozen == 0
    return not state.player(owner).hand


def _xiongbian_last_hand(host: Any, frame: Frame) -> Control:
    """凶变② 的失去手牌分支：先占本轮额度 → 摸 2 → 进鸷烈境（重入按帧私有旗标）。"""
    owner = int(frame.data[MATCH_OWNER_KEY])
    prefix = f"{XIONGBIAN}:{owner}:last_hand"
    if frame.data.get(f"{prefix}:done"):
        return None
    if not frame.data.get(f"{prefix}:started"):
        frame.data[f"{prefix}:started"] = True
        mark_round_skill_used(host.state, owner, XIONGBIAN)
        _announce(host, owner, XIONGBIAN, variant="②")
        control = host.draw_for_hand(frame, owner, 2)
        if control == "stay":
            return "stay"
    if not frame.data.get(f"{prefix}:entered"):
        frame.data[f"{prefix}:entered"] = True
        _enter_zhelie(host, frame, owner)
    frame.data[f"{prefix}:done"] = True
    return None


def _xiongbian_dying_condition(host: Any, frame: Frame) -> bool:
    """凶变② 的濒死分支：进入濒死的是持有者本人 ∧ 本轮额度未用 ∧ 不在境内。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("target") != owner:
        return False
    owner = int(owner)
    state = host.state
    if not state.player(owner).alive or _in_zhelie(state, owner):
        return False
    return round_skill_uses(state, owner, XIONGBIAN) <= 0


def _xiongbian_dying(host: Any, frame: Frame) -> Control:
    """凶变② 的濒死分支：先占本轮额度 → 回复 1 → 进鸷烈境。"""
    owner = int(frame.data[MATCH_OWNER_KEY])
    prefix = f"{XIONGBIAN}:{owner}:dying"
    if frame.data.get(f"{prefix}:done"):
        return None
    if not frame.data.get(f"{prefix}:started"):
        frame.data[f"{prefix}:started"] = True
        mark_round_skill_used(host.state, owner, XIONGBIAN)
        _announce(host, owner, XIONGBIAN, variant="②")
        frame.data[f"{prefix}:recovering"] = True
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
        return "stay"
    if frame.data.get(f"{prefix}:recovering") and not frame.data.get(f"{prefix}:entered"):
        frame.data[f"{prefix}:entered"] = True
        _enter_zhelie(host, frame, owner)
    frame.data[f"{prefix}:done"] = True
    return None


# ---------------------------------------------------------------------------
# 鸷烈境（标记自身效果，carrier=MARKER）
# ---------------------------------------------------------------------------


_ZHELIE_REQUIREMENT = (
    "魔状态：①魔境拥有者的所有锁定技失效直到退出此魔境。②一名角色回合结束时，你须使用"
    "一张【杀】，此【杀】造成伤害后，受伤角色获得等同于伤害值的“凶”。③一名角色回合结束时，"
    "若其有“凶”，其须选择以下X项不同的选项（X为其“凶”数，至多为4）：1.其移去1枚“凶”，"
    "你回复1点体力。若其不为你，你获得1枚“凶”。2.你摸1张牌，然后你令另一名角色获得1枚“凶”"
    "（若没有符合的角色，你摸1张牌）。"
    "3.你升级【武魔】（若已满级或没有【武魔】，其失去1点体力）。4.其死亡。然后其失去所有的"
    "“凶”标记。④退境时清除魔境拥有者外所有角色的“凶”。"
)
_ZHELIE_STEPS: dict[str, str] = {
    "target": "鸷烈境：请选择【杀】的目标",
    "spread": "鸷烈境：请选择另一名角色，令其获得1枚“凶”",
}
for _x in range(5):
    _ZHELIE_STEPS[f"clear:{_x}"] = (
        f"鸷烈境：请选择{_x}项不同的效果" if _x else "鸷烈境：清结算"
    )


def _zhelie_turn_end_condition(host: Any, frame: Frame) -> bool:
    """回合末的鸷烈境段：只在**拥有者身上有鸷烈境标记**时成立，且一套流程只选一次。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    if not _in_zhelie(host.state, owner):
        return False
    chosen = frame.data.get(_turn_end_set_key(owner))
    return chosen in (None, "zhelie")


def _zhelie_turn_end(host: Any, frame: Frame) -> Control:
    """鸷烈境②→③：先被动出【杀】，再按 T 的“凶”数清算；中途退境立即停止。"""
    state = host.state
    owner = int(frame.data[MATCH_OWNER_KEY])
    turn = int(frame.data["source"])
    memo_key = _turn_end_set_key(owner)
    chosen = frame.data.get(memo_key)
    if chosen not in (None, "zhelie"):
        return None
    frame.data[memo_key] = "zhelie"
    prefix = f"{MO_ZHELIE}:{owner}"
    stage = frame.data.get(f"{prefix}:stage")
    if stage == "done":
        return None
    if stage is None:
        frame.data[f"{prefix}:turn"] = turn
        status = _mandatory_slash(
            host,
            frame,
            owner,
            Timing.TURN_END,
            cause=WindowCause.ZHELIE,
            prefix=f"{prefix}:window",
            fixed_targets=(),
            distance_exempt=False,
            use_marker=_ZHELIE_USE_KEY,
            target_ask=f"{MO_ZHELIE}:target",
            on_use=lambda: _announce(host, owner, MO_ZHELIE, variant="②"),
        )
        if status == "stay":
            return "stay"
        if not _in_zhelie(state, owner):
            frame.data[f"{prefix}:stage"] = "done"
            return None
        if getattr(host, "outcome_decided", lambda: False)():
            frame.data[f"{prefix}:stage"] = "done"
            return None
        frame.data[f"{prefix}:stage"] = "clear"
        stage = "clear"
    if stage == "clear":
        turn = int(frame.data.get(f"{prefix}:turn", turn))
        status = _zhelie_clear(host, frame, owner, turn, prefix=f"{prefix}:clear")
        if status == "stay":
            return "stay"
        frame.data[f"{prefix}:stage"] = "done"
        return None
    return None


def _zhelie_clear(
    host: Any, frame: Frame, owner: int, turn: int, *, prefix: str
) -> Control:
    """③ 的清算：按锁定 X 多选，按①②③④结算，最后清 T 的全部同源“凶”。"""
    state = host.state
    stage_key = f"{prefix}:stage"
    stage = frame.data.get(stage_key)
    if stage == "done":
        return None
    if stage is None:
        if not state.player(turn).alive:
            frame.data[stage_key] = "done"
            return None
        total = _xiong_total(state, turn, owner)
        x = min(total, 4)
        if x <= 0:
            frame.data[stage_key] = "done"
            return None
        name = _seat_name(state, owner)
        if not frame.data.get(f"{prefix}:announced"):
            frame.data[f"{prefix}:announced"] = True
            _announce(host, owner, MO_ZHELIE, variant="③")
        answer = host.ask_options(
            frame,
            turn,
            Timing.TURN_END,
            skill_id=f"{MO_ZHELIE}:clear:{x}",
            options=tuple(ZHELIE_OPTION_TEMPLATES),
            min_selected=x,
            max_selected=x,
            optional=False,
            option_texts={
                option: text.format(name=name)
                for option, text in ZHELIE_OPTION_TEMPLATES.items()
            },
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            return None
        chosen = tuple(str(choice) for choice in answer.choices)
        ordered = tuple(
            choice
            for choice in ("zhelie:1", "zhelie:2", "zhelie:3", "zhelie:4")
            if choice in set(chosen)
        )
        frame.data[f"{prefix}:choices"] = ordered
        frame.data[f"{prefix}:cursor"] = 0
        frame.data[stage_key] = "run"
        stage = "run"
    if stage != "run":
        return None
    choices = tuple(frame.data.get(f"{prefix}:choices", ()))
    cursor = int(frame.data.get(f"{prefix}:cursor", 0))
    while cursor < len(choices):
        if not _in_zhelie(state, owner) or state.player(owner).alive is False:
            return None
        if getattr(host, "outcome_decided", lambda: False)():
            return None
        choice = choices[cursor]
        sub = frame.data.get(f"{prefix}:sub:{cursor}")
        if choice == "zhelie:1":
            if sub is None:
                _remove_xiong(host, frame, owner=owner, holder=turn, count=1)
                frame.data[f"{prefix}:sub:{cursor}"] = "recovering"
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
                return "stay"
            if sub == "recovering":
                if int(turn) != int(owner):
                    _add_xiong(host, frame, owner=owner, holder=owner)
                frame.data[f"{prefix}:sub:{cursor}"] = "done"
                cursor += 1
                frame.data[f"{prefix}:cursor"] = cursor
                continue
        if choice == "zhelie:2":
            if sub is None:
                frame.data[f"{prefix}:sub:{cursor}"] = "drawing"
                control = host.draw_for_hand(frame, owner, 1)
                if control == "stay":
                    return "stay"
                sub = frame.data.get(f"{prefix}:sub:{cursor}")
            if sub == "drawing":
                frame.data[f"{prefix}:sub:{cursor}"] = "drawn"
                sub = "drawn"
            if sub == "drawn":
                pool = tuple(
                    int(player.seat)
                    for player in state.players
                    if player.alive and int(player.seat) != int(turn)
                )
                if not pool:
                    # 用户 2026-12-15 追补：没有符合的角色（② 的池子 = T 以外的存活者）⇒
                    # G 再摸 1 张。与上面那次摸牌同一条挂起姿态（`"bonus"` 之后不重摸）。
                    frame.data[f"{prefix}:sub:{cursor}"] = "bonus"
                    control = host.draw_for_hand(frame, owner, 1)
                    if control == "stay":
                        return "stay"
                    sub = frame.data.get(f"{prefix}:sub:{cursor}")
                elif len(pool) == 1:
                    _add_xiong(host, frame, owner=owner, holder=int(pool[0]))
                    frame.data[f"{prefix}:sub:{cursor}"] = "done"
                else:
                    picked = host.ask_option(
                        frame,
                        owner,
                        Timing.TURN_END,
                        skill_id=f"{MO_ZHELIE}:spread",
                        options=tuple(seat_choice(seat) for seat in pool),
                        optional=False,
                    )
                    if host.suspended(picked):
                        return "stay"
                    if host.cancelled(picked):
                        return None
                    _add_xiong(host, frame, owner=owner, holder=option_seat(picked))
                    frame.data[f"{prefix}:sub:{cursor}"] = "done"
                if frame.data.get(f"{prefix}:sub:{cursor}") == "done":
                    cursor += 1
                    frame.data[f"{prefix}:cursor"] = cursor
                    continue
                if sub == "bonus":
                    frame.data[f"{prefix}:sub:{cursor}"] = "done"
                    cursor += 1
                    frame.data[f"{prefix}:cursor"] = cursor
                    continue
        if choice == "zhelie:3":
            if sub is None:
                if host.upgrade_skill(frame, owner, WUMO, 1):
                    # 用户 2026-12-15 追补：武魔升级时摸 1 张（武魔自己的新效果）。
                    frame.data[f"{prefix}:sub:{cursor}"] = "upgrading"
                    control = host.draw_for_hand(frame, owner, 1)
                    if control == "stay":
                        return "stay"
                    sub = frame.data.get(f"{prefix}:sub:{cursor}")
                else:
                    frame.data[f"{prefix}:sub:{cursor}"] = "losing"
                    host.push_frame(
                        FrameKind.LIFE_DECREASE,
                        {"target": turn, "source": None, "amount": 1},
                        timing=Timing.LIFE_DECREASE_BEFORE,
                    )
                    return "stay"
            if sub == "upgrading":
                frame.data[f"{prefix}:sub:{cursor}"] = "done"
                cursor += 1
                frame.data[f"{prefix}:cursor"] = cursor
                continue
            if sub == "losing":
                frame.data[f"{prefix}:sub:{cursor}"] = "done"
                cursor += 1
                frame.data[f"{prefix}:cursor"] = cursor
                continue
        if choice == "zhelie:4":
            if sub is None:
                frame.data[f"{prefix}:sub:{cursor}"] = "dying"
                host.pass_away(frame, turn)
                return "stay"
            if sub == "dying":
                frame.data[f"{prefix}:sub:{cursor}"] = "done"
                cursor += 1
                frame.data[f"{prefix}:cursor"] = cursor
                continue
        return None
    if _in_zhelie(state, owner):
        _remove_xiong(host, frame, owner=owner, holder=turn, count=None)
    frame.data[stage_key] = "done"
    return None


def _zhelie_damage_condition(host: Any, frame: Frame) -> bool:
    """境② 的“此【杀】造成伤害后”：这次伤害的 USE 祖先打了鸷烈境②的标记 ∧ 未防止。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    amount = int(frame.data.get("amount", 0) or 0)
    if amount <= 0 or has_tag(frame, Tag.PREVENTED):
        return False
    use = host.proximate_cause(frame, FrameKind.USE)
    if use is None or not use.data.get(_ZHELIE_USE_KEY):
        return False
    return use.data.get("source") == owner


def _zhelie_damage(host: Any, frame: Frame) -> Control:
    """境②：受伤角色获得等同于伤害值的“凶”（同渠道的传导 / 转移也算）。"""
    owner = int(frame.data[MATCH_OWNER_KEY])
    target = frame.data.get("target")
    if target is None:
        return None
    amount = int(frame.data.get("amount", 0) or 0)
    if amount <= 0:
        return None
    _add_xiong(host, frame, owner=owner, holder=int(target), count=amount)
    return None


# ---------------------------------------------------------------------------
# 声明
# ---------------------------------------------------------------------------


def _duqin_def() -> SkillDef:
    return SkillDef(
        skill_id=DUQIN,
        locked=True,
        carrier=CarrierKind.HERO,
        skill_type=SkillType.NORMAL,
        hooks=(
            Hook(
                Timing.USE_ON_USE,
                handler=_duqin,
                condition=_duqin_condition,
                forced=True,
            ),
            Hook(
                Timing.PLAY_ON_PLAY,
                handler=_duqin,
                condition=_duqin_condition,
                forced=True,
            ),
        ),
        requirement=_DUQIN_REQUIREMENT,
        step_requirements=_DUQIN_STEPS,
    )


def _xianwei_def() -> SkillDef:
    return SkillDef(
        skill_id=XIANWEI,
        locked=True,
        carrier=CarrierKind.HERO,
        skill_type=SkillType.NORMAL,
        hooks=(
            Hook(
                Timing.TURN_END,
                handler=_xianwei_turn_end,
                condition=_xianwei_condition,
                forced=True,
            ),
        ),
        requirement=_XIANWEI_REQUIREMENT,
        timed_requirements={Timing.TURN_END: "陷围：请对该回合角色使用一张无距离限制的【杀】"},
        step_requirements=_XIANWEI_STEPS,
    )


def _wumo_def() -> SkillDef:
    return SkillDef(
        skill_id=WUMO,
        locked=False,
        carrier=CarrierKind.HERO,
        skill_type=SkillType.NORMAL,
        hooks=(
            Hook(
                Timing.USE_ON_USE,
                handler=_wumo_note_use,
                condition=_wumo_use_condition,
                forced=True,
                bookkeeping=True,
            ),
            Hook(
                Timing.RESOLVE_AFTER_END,
                handler=_wumo_draw,
                condition=_wumo_draw_condition,
                forced=True,
            ),
            Hook(
                Timing.DAMAGE_DEAL,
                handler=_wumo_damage,
                condition=_wumo_damage_condition,
                forced=True,
            ),
        ),
        seams=(Seam(SeamKind.SLASH_CANCELED, handler=_wumo_chase, forced=True),),
        modifiers=(
            Modifier(ModifierPoint.CANDIDATES, _wumo_candidates),
            Modifier(ModifierPoint.TARGET_RANGE_EXEMPT, _wumo_range_exempt),
        ),
        virtual_type_ids=_WUMO_PRODUCTS,
        virtual_source_counts=(1,),
        virtual_source_filter=_wumo_source_filter,
        requirement=_WUMO_REQUIREMENT,
        step_requirements=_WUMO_STEPS,
        level_min=1,
        level_max=4,
    )


def _xiongbian_def() -> SkillDef:
    return SkillDef(
        skill_id=XIONGBIAN,
        locked=True,
        carrier=CarrierKind.HERO,
        skill_type=SkillType.NORMAL,
        per_round_limit=True,
        hooks=(
            Hook(
                Timing.PHASE_PLAY_END,
                handler=_xiongbian_play_end,
                condition=_xiongbian_play_end_condition,
                forced=True,
            ),
            Hook(
                Timing.MOVE_AFTER,
                handler=_xiongbian_last_hand,
                condition=_xiongbian_last_hand_condition,
                forced=True,
            ),
            Hook(
                Timing.NEAR_DEATH_ENTER,
                handler=_xiongbian_dying,
                condition=_xiongbian_dying_condition,
                forced=True,
            ),
        ),
        requirement=_XIONGBIAN_REQUIREMENT,
        step_requirements=_XIONGBIAN_STEPS,
    )


def _zhelie_def() -> SkillDef:
    """鸷烈境的**魔境效果定义**（`carrier=REALM`；mo-realm 票 02）。

    - ②③ 是 ``TURN_END`` 的**一个**强制候选（Q4 / Q12：先②后③，中间不插入别的技能）；
    - ②的伤害回写是 ``DAMAGE_AFTER_TAKE`` 的强制钩子（它随「这一刀是鸷烈境②开的」的
      USE 帧标记走，不是魔境候选）；
    - ① 的失效与 ④ 的退境清凶是**进 / 退境副作用**（`RealmDecl.enter` / `exit`），
      退境点由引擎魔境生命周期处理（Q16）：**任何角色确认死亡**（`exits_on_other_death`）
      与被替换 / 死亡清理；这些都不进同时机队列。
    """
    return SkillDef(
        skill_id=MO_ZHELIE,
        locked=False,
        carrier=CarrierKind.REALM,
        skill_type=SkillType.NORMAL,
        badge=BadgeKind.WINDOW,
        hooks=(
            Hook(
                Timing.TURN_END,
                handler=_zhelie_turn_end,
                condition=_zhelie_turn_end_condition,
                forced=True,
            ),
            Hook(
                Timing.DAMAGE_AFTER_TAKE,
                handler=_zhelie_damage,
                condition=_zhelie_damage_condition,
                forced=True,
            ),
        ),
        realm=RealmDecl(
            enter=_zhelie_realm_enter,
            exit=_zhelie_realm_exit,
            exits_on_other_death=True,
        ),
        requirement=_ZHELIE_REQUIREMENT,
        timed_requirements={Timing.TURN_END: "鸷烈境：请使用一张【杀】"},
        step_requirements=_ZHELIE_STEPS,
    )


def mo_guanyu_skill_definitions() -> tuple[SkillDef, ...]:
    """魔·关羽的四条技能与鸷烈境的标记效果定义（由 `CATALOG` 末尾并入）。"""
    return (_duqin_def(), _xianwei_def(), _wumo_def(), _xiongbian_def(), _zhelie_def())

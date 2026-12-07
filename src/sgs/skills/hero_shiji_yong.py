"""始计篇-勇包：神马超（驭雳 / 霆威 / 寂灭；shiji-yong-shenmachao 票 01）。

牌面权威 = 用户录入 `D:\\SGS_HEROS\\始计篇-勇包\\神马超\\技能.txt`（逐字）：

    驭雳
    　锁定技，①当你造成伤害时，若此伤害为：
    　【雷电伤害】令此伤害+1；
    　【非雷电伤害】将此伤害改为雷电伤害。
    　②当你受到雷电伤害时，你防止此伤害，然后你摸X张牌（X为你以此法防止的伤害值）。

    霆威
    　当你使用【杀】指定目标后，你获得4个“霆”标记并选择一名目标角色，然后你令其选择执行
    　以下任意个选项（其以此法每选择一项，你失去1个“霆”标记）：
    　【1】非锁定技失效至其下个回合结束；
    　【2】交给你一张装备牌；
    　【3】此牌对其造成伤害+1；
    　【4】随机弃置一张牌。
    　若其没有执行任何一项，则其进入连环状态。

    寂灭
    　限定技，出牌阶段结束时，你可以失去8个“霆”，然后你对一名角色造成等同于其体力上限值
    　的伤害。然后你“驭雳”的两项均执行后，该技能可再次发动

三条落地口径（用户 2026-12-03 逐条签，票面 = `.scratch/shiji-yong-shenmachao/`）：

- **驭雳①的两分支互斥**：雷电 ⇒ 伤害值 +1；非雷电 ⇒ 改成雷电（**不再 +1**）。判定用
  "此刻这个伤害事件的属性"，一次事件只走一支（`spec.md` R2）。**传导帧同样 +1**（用户实机
  报障 1）：牌面写的是"当你造成伤害时"，铁索连环传出去的那一次也是**你造成的伤害**、是一个
  独立事件 ⇒ 它自己的那一份 +1 照加（与界【烈弓】② 那种"烘进基数"的静态加成不是一回事）。
  于是"传导过来的雷电"在②那里被防止时，X 是**加过 1** 的值。
- **霆威强制**：牌面全句没有「可以」⇒ `Hook.forced`；每个选项的可用性**在勾选那一刻各自
  现算**——【2】要目标有装备牌、【4】要目标有牌，两条互不占用（只剩一张装备牌时两者同时
  可选，`spec.md` R10）。
- **激昂 / 昂扬**：「驭雳的两项」= **① 与 ②**（① 的两个分支触发任一都算 ① 已执行，但只
  触发两个 ① 分支**不算**满足）；寂灭结算时两位归零，两位齐 ⇒ **立刻**刷新寂灭（清限定技
  的"整局已用"位）。记录住**技能侧**（`skill_state` 的 per-instance 位段，`spec.md` R17 / R18）。

三个框架件由同批的票先落成，本模块只是消费者：

- 票 02：失效的新作用域 ``SkillSuppressionScope.UNTIL_OWN_TURN_END``（【1】"至其下个回合结束"）；
- 票 03：``sgs.skills.catalog.refresh_limited_skill``（昂扬的唯一刷新入口）；
- 票 04：``Engine.random_card_of`` + ``random_discard`` 子流（【4】"随机弃置一张牌"）。

**驭雳①的两处帧私有协议**（本次伤害事件一次、重入幂等）：

- ``nature``：非雷电 ⇒ 钩子把它改写成 ``DamageNature.THUNDER``。引擎的
  ``damage_finalize_amount`` / ``damage_amount`` / 连环传导 / ``note_damage`` / 大雾类回调
  读的都是这一处 ⇒ 不必另立机制（与【绝情】写 ``damage_rewritten`` 同一姿态；首个**技能侧**
  ``nature`` 写入者 = 本条）。链序 = 规则 §4.16 的两级顺序（从当前回合角色起逆时针），故神马超
  在自己回合造成伤害时，本钩子先于目标侧的"防止非雷电"一类效果。
- ``amount``：雷电 ⇒ 直接 +1（= 伤害值基数 +1，与界【烈弓】② / 【裸衣】同一档；**传导帧不跟**
  ——``chain=True`` 的来源侧加成已经烘进传导基数里，重算会翻倍）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Category, SkillType, card_category, hero_skill_id
from sgs.effects import (
    CarrierKind,
    DamageNature,
    Modifier,
    ModifierContext,
    ModifierPoint,
    behavior_for,
    damage_amount,
    is_slash,
    locate,
)
from sgs.resolution import Control, Frame, Tag, add_tag
from sgs.state import (
    FrameKind,
    GameState,
    MoveReason,
    SelectionSpec,
    SkillSuppressionScope,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
    ActivationPlan,
    Hook,
    Seam,
    SeamKind,
    SkillDef,
    instance_key,
    refresh_limited_skill,
    resolve_instances,
)
from .beishui import beishui_id, beishui_options, run_beishui
from .flow import FlowAnswers, PickOption, PickSeats, SkillFlow, zero_step_effect

__all__ = [
    "CHENWU_DONGXI",
    "FENMING",
    "JIMIE",
    "JIMIE_FLOW",
    "SHEN_MACHAO",
    "TINGWEI",
    "TINGWEI_FLOW",
    "TINGWEI_MARK",
    "TINGWEI_OPTION_TEXTS",
    "TINGWEI_OPTIONS",
    "YILIE",
    "YILIE_BEISHUI",
    "YILIE_FLOW",
    "YILIE_OPTIONS",
    "YULI",
    "chenwu_dongxi_skill_definitions",
    "shen_machao_activation_plans",
    "shen_machao_skill_definitions",
]

SHEN_MACHAO = "shen_machao"
"""武将 id（数据面 = ``heroes.shiji_yong.json`` 的唯一条目）。"""

YULI = hero_skill_id(SHEN_MACHAO, "yuli")
TINGWEI = hero_skill_id(SHEN_MACHAO, "tingwei")
JIMIE = hero_skill_id(SHEN_MACHAO, "jimie")

TINGWEI_MARK = "霆"
"""标记名（牌面用字：「霆」）。来源 = 自己的座位 + :data:`TINGWEI` ⇒ 同名同来源合并计数。"""

TINGWEI_GAIN = 4
"""每次发动获得几枚「霆」（牌面「获得4个“霆”标记」）。"""

TINGWEI_SPEND_PER_OPTION = 1
"""目标每选择一项、神马超失去几枚（牌面「每选择一项，你失去1个“霆”标记」）。"""

JIMIE_COST = 8
"""寂灭的代价（牌面「失去8个“霆”」）。"""

TINGWEI_OPTION_SUPPRESS = "tingwei:1"
TINGWEI_OPTION_GIVE = "tingwei:2"
TINGWEI_OPTION_BONUS = "tingwei:3"
TINGWEI_OPTION_RANDOM = "tingwei:4"

TINGWEI_OPTIONS: tuple[str, ...] = (
    TINGWEI_OPTION_SUPPRESS,
    TINGWEI_OPTION_GIVE,
    TINGWEI_OPTION_BONUS,
    TINGWEI_OPTION_RANDOM,
)
"""四项的选项 id（闭集；顺序 = 牌面序 = 结算序）。"""

TINGWEI_OPTION_TEXTS: dict[str, str] = {
    TINGWEI_OPTION_SUPPRESS: "你非锁定技失效至下个回合结束",
    TINGWEI_OPTION_GIVE: "交出一张装备牌",
    TINGWEI_OPTION_BONUS: "此杀对你造成伤害+1",
    TINGWEI_OPTION_RANDOM: "你随机弃置一张牌",
}
"""四项按钮上的**中文文案**（唯一真源；用户 2026-12-03 实机二轮：这个弹窗是**给目标看的**
⇒ 人称换成第二人称、去掉序号：「你…」「对你…」）。先是 `技能.txt` 的第三人称摘抄，
目标点开面时读不出"这说的是我"，故按用户给的逐字重写。

两个消费者必须逐字一致：引擎侧 ``ask_options(..., option_texts=...)`` 的载荷；前端侧
``tools/sgs_web/static/options.js`` 的 ``OPTION_LABELS``。
``tests/test_web.py::test_the_shen_machao_option_labels_are_chinese_on_both_sides`` 把两份
逐条对齐（与锋·关羽【义云】的 ``OPTION_TEXTS`` 同一条纪律）。
"""

_ASK_TINGWEI_GIVE = "hero.shen_machao.tingwei.give"
"""手写询问位置：【2】的"交给你一张装备牌"（``ask_selection`` 的 ``owner``，逐处唯一）。"""

# ---------------------------------------------------------------------------
# 技能侧记录：驭雳 ①② 两项是否都"执行过"（昂扬 / 激昂）
# ---------------------------------------------------------------------------

_YULI_DEAL_BIT = 1 << 55
"""驭雳① 已执行（雷电 +1 或非雷电改雷，**任一分支都算**）。"""

_YULI_TAKE_BIT = 1 << 117
"""驭雳② 已执行（受到雷电伤害并防止过）。

**为什么从 117 起**（2026-12-08 retro 的位段审计抓到撞号）：原来取 56，而 56..57 是留赞
【奋音】的**花色位段**（``hero_xiuli._FENYIN_COLOR_BITS``）——同局时驭雳② 与奋音共用
bit 56，先写的一方会把另一方的记录改坏。位 102..115 属自制包·锋·司马懿、116 属【回天】，
故从这里往后排。"""

_YULI_BOTH = _YULI_DEAL_BIT | _YULI_TAKE_BIT
"""两项齐 = 激昂条件成立 ⇒ 立刻刷新寂灭。

两位都在 ``skill_state`` 的**阶段 / 回合复位段**之外（0..54 与 56..57 各有主人、58..101 已
分配、116 是【回天】），故随实例存活、回合末与出牌阶段初都不清（与【义云】的花色位段同一
条寿命口径）。"""


def _yuli_instance_for(state: GameState, seat: int) -> Any:
    """``seat`` 的驭雳实例（含失效：失效 ≠ 没执行过；没有 = 技能不在 / 已失去）。"""
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.skill_id == YULI and instance.owner == int(seat):
            return instance
    return None


def yuli_recorded_branches(state: GameState, seat: int) -> tuple[bool, bool]:
    """**公开读口**：驭雳 ①② 各是否已执行（没有实例 ⇒ ``(False, False)``）。

    唯一消费者 = 寂灭的昂扬判据（以及将来的显示面）；判据本身不缓存，随时现算。
    """
    instance = _yuli_instance_for(state, int(seat))
    if instance is None:
        return (False, False)
    flags = int(state.skill_state.get(instance_key(instance), 0))
    return (bool(flags & _YULI_DEAL_BIT), bool(flags & _YULI_TAKE_BIT))


def _note_yuli_branch(state: GameState, seat: int, bit: int) -> None:
    """把驭雳的一项记成"已执行"；两项齐 ⇒ **立刻**刷新寂灭（用户 2026-12-03 的注意 ②）。

    记录位不因刷新清零（用户只说"寂灭后从零记录"）——下一次寂灭结算时才归零。
    """
    instance = _yuli_instance_for(state, int(seat))
    if instance is None:
        return
    key = instance_key(instance)
    flags = int(state.skill_state.get(key, 0))
    if flags & bit:
        return
    flags |= bit
    state.skill_state[key] = flags
    if flags & _YULI_BOTH == _YULI_BOTH:
        refresh_limited_skill(state, int(seat), JIMIE)


def _clear_yuli_record(state: GameState, seat: int) -> None:
    """寂灭结算时把两位归零（"寂灭后，开始从零记录"）。没有记录 ⇒ 零动作（键也删）。"""
    instance = _yuli_instance_for(state, int(seat))
    if instance is None:
        return
    key = instance_key(instance)
    flags = int(state.skill_state.get(key, 0)) & ~_YULI_BOTH
    if flags:
        state.skill_state[key] = flags
    else:
        state.skill_state.pop(key, None)


# ---------------------------------------------------------------------------
# 驭雳：锁定技，①造成伤害时（改基数 / 改属性）②受到雷电伤害时（防止 + 摸 X）
# ---------------------------------------------------------------------------

_YULI_DEAL_DONE = "yuli_deal_done"
"""帧私有：本次伤害事件的 ① 已经处理过（同一 DAMAGE 帧重入不重复 +1 / 不重复改写）。"""

_YULI_TAKE_DONE = "yuli_take_done"
"""帧私有：本次伤害事件的 ② 已经处理过（重入不重复防止 / 不重复摸牌）。"""

_YULI_REQUIREMENT = (
    "锁定技，①当你造成伤害时，若此伤害为：【雷电伤害】令此伤害+1；"
    "【非雷电伤害】将此伤害改为雷电伤害。"
    "②当你受到雷电伤害时，你防止此伤害，然后你摸X张牌（X为你以此法防止的伤害值）。"
)


def _is_thunder(nature: Any) -> bool:
    """帧上的属性是不是雷电（``DamageNature`` 是 str 枚举，与裸字符串同值）。"""
    return nature is not None and nature == DamageNature.THUNDER


def _yuli_deal_condition(host: Any, frame: Frame) -> bool:
    """①的触发条件：**我造成的**伤害（来源 = 持有者本人）。

    不加阶段 / 回合判据：牌面没有限定，故【借刀杀人】逼出的【杀】、技能造成的伤害都算。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    return owner is not None and frame.data.get("source") == owner


def _yuli_deal(host: Any, frame: Frame) -> Control:
    """①：雷电 ⇒ 伤害值基数 +1；非雷电 ⇒ 把本次伤害的属性改成雷电（互斥，一次事件一支）。

    **传导帧不 +1**（``chain=True``）：来源侧加成已经烘进传导基数里（账本【烈弓】② 同一口径）。
    改写属性写在引擎读的**同一处** ``frame.data["nature"]``：``damage_finalize_amount`` 的
    连环重置 / 传导触发、``damage_amount`` 的目标侧回调、``note_damage`` 的展示事实都读它。
    """
    if frame.data.get(_YULI_DEAL_DONE):
        return None
    frame.data[_YULI_DEAL_DONE] = True
    owner = int(frame.data["skill_owner"])
    if _is_thunder(frame.data.get("nature")):
        frame.data["amount"] = int(frame.data.get("amount", 0)) + 1
    else:
        frame.data["nature"] = DamageNature.THUNDER
    _note_yuli_branch(host.state, owner, _YULI_DEAL_BIT)
    return None


def _yuli_take_condition(host: Any, frame: Frame) -> bool:
    """②的触发条件：**我受到的**伤害、且属性是雷电。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("target") != owner:
        return False
    return _is_thunder(frame.data.get("nature"))


def _final_damage_value(state: GameState, frame: Frame) -> int:
    """本次伤害**最终会是多少点**——走共享读口 :func:`~sgs.effects.damage_amount`。

    参数与 ``steps.damage_finalize_amount`` 的调用**逐项相同**（来源 / 目标 / 渠道牌 / 基数 /
    传导标记 / 【酒】的加成 / 属性）：② 在"受到伤害时"防止整段伤害，数值定稿那一步因
    ``PREVENTED`` 被跳过，故这里替它算一次——同一个函数、同一条修饰器链，不另写一份判据。
    """
    return damage_amount(
        state,
        source=frame.data.get("source"),
        target=int(frame.data["target"]),
        card=frame.data.get("channel"),
        base=int(frame.data.get("amount", 0)),
        chain=bool(frame.data.get("chain")),
        deal_bonus=int(frame.data.get("deal_bonus", 0)),
        nature=frame.data.get("nature"),
    )


def _yuli_take(host: Any, frame: Frame) -> Control:
    """②：防止本次雷电伤害（帧标签 ``PREVENTED``），然后摸 X 张（X = 被防止的伤害值）。

    X 在**防止那一刻**求值一次（用户 2026-12-03 签 Q5 = 最终伤害值，过目标侧加数与封顶）。
    摸牌可能内联派发"获得牌后"钩子并挂起 ⇒ 游标**先落再摸**（重入不重摸）。
    """
    if frame.data.get(_YULI_TAKE_DONE):
        return None
    frame.data[_YULI_TAKE_DONE] = True
    owner = int(frame.data["skill_owner"])
    amount = _final_damage_value(host.state, frame)
    add_tag(frame, Tag.PREVENTED)
    _note_yuli_branch(host.state, owner, _YULI_TAKE_BIT)
    if amount > 0 and host.draw_for_hand(frame, owner, amount) == "stay":
        return "stay"
    return None


_YULI = SkillDef(
    skill_id=YULI,
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # 强制段的公告默认静默（bug-batch 票 06 / R5-③）⇒ 两条钩子都显式 `announce=True`：
        # 用户 2026-12-03 实机报障「驭雳 ①② 触发时没有墨字」，期望各飘一次技能名。
        Hook(
            Timing.DAMAGE_DEAL,
            handler=_yuli_deal,
            forced=True,
            announce=True,
            condition=_yuli_deal_condition,
        ),
        Hook(
            Timing.DAMAGE_TAKE,
            handler=_yuli_take,
            forced=True,
            announce=True,
            condition=_yuli_take_condition,
        ),
    ),
    requirement=_YULI_REQUIREMENT,
)


# ---------------------------------------------------------------------------
# 霆威：使用【杀】指定目标后——4 个霆 + 选一名目标 + 其任选若干项
# ---------------------------------------------------------------------------

_TINGWEI_GAINED = "tingwei_gained"
_TINGWEI_TARGET = "tingwei_target"
_TINGWEI_PICKS = "tingwei_picks"
_TINGWEI_PAID = "tingwei_paid"
_TINGWEI_CHAINED = "tingwei_chained"
"""帧私有的完成位（挂起续跑：每一段各自一格，重入不重做）。"""

_TINGWEI_PICK = "tingwei_pick"
_TINGWEI_DONE = "tingwei_done"
"""帧私有：第 n 项选到的那张牌 / 第 n 项已经结算过（键后缀 = 项序号）。"""

_TINGWEI_REQUIREMENT = (
    "当你使用【杀】指定目标后，你获得4个“霆”标记并选择一名目标角色，然后你令其选择执行"
    "以下任意个选项（其以此法每选择一项，你失去1个“霆”标记）："
    "【1】非锁定技失效至其下个回合结束；【2】交给你一张装备牌；"
    "【3】此牌对其造成伤害+1；【4】随机弃置一张牌。"
    "若其没有执行任何一项，则其进入连环状态。"
)

_TINGWEI_STEP_REQUIREMENTS = {
    "target": "选择一名目标角色（这张【杀】已指定的目标之一）",
    "items": "选择执行以下任意个选项（每选择一项，神马超失去1个“霆”标记）",
    "card": "交给你一张装备牌",
}
"""逐步文案：``SELECT_OPTION`` 读 ``skill_id`` 冒号后那段、``SELECT_CARDS`` 恒读 ``card``。"""


def _tingwei_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**我使用的【杀】**指定目标后（自校来源 + 牌族，两者缺一不可）。

    牌族判据走共享的 :func:`~sgs.effects.is_slash`（普通 / 火 / 雷与一切转化、虚拟产物），
    不按牌名写死；没有这个自校，"我使用【桃】/【无中生有】"同样会落在这个时机上。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    card = frame.data.get("card")
    return card is not None and is_slash(behavior_for(card))


def _ting_count(state: GameState, seat: int) -> int:
    """``seat`` 身上「霆」标记的总数（同名同来源合并成一条，故求和即可）。"""
    return sum(
        marker.count
        for marker in state.player(seat).markers
        if marker.name == TINGWEI_MARK
    )


def _is_equipment(state: GameState, card: Any) -> bool:
    """这张牌是不是**装备牌**（大类读数据层，与【神速】"弃置一张装备牌"同一判据）。"""
    return card_category(state.pack_id, card.type) is Category.EQUIPMENT


def _zone_card_ids(state: GameState, seat: int) -> tuple[int, ...]:
    """``seat`` 的**手牌 ∪ 装备区**（默认读法（一）②：「一张牌」不限区就是这两处）。"""
    player = state.player(seat)
    return (*player.hand, *player.equip)


def _equipment_card_ids(state: GameState, seat: int) -> tuple[int, ...]:
    """``seat`` 手牌 ∪ 装备区里的**装备牌**（默认读法（一）③：「装备牌」含手牌）。"""
    return tuple(
        card_id
        for card_id in _zone_card_ids(state, seat)
        if _is_equipment(state, state.card(card_id))
    )


def _tingwei_disabled(state: GameState, target: int) -> tuple[str, ...]:
    """此刻哪几项**列出来但不可选**（用户 2026-12-03 的注意 ①，两条各自现算）。

    【1】【3】恒可选；【2】要目标有装备牌；【4】要目标有牌。两条判据**互不占用**：只剩一张
    装备牌时【2】【4】同时可选（② 先把它拿走 ⇒ ④ 落地时无牌可弃、无事发生，见 `spec.md` R12）。
    """
    disabled: list[str] = []
    if not _equipment_card_ids(state, target):
        disabled.append(TINGWEI_OPTION_GIVE)
    if not _zone_card_ids(state, target):
        disabled.append(TINGWEI_OPTION_RANDOM)
    return tuple(disabled)


def _gain_ting(host: Any, frame: Frame, owner: int) -> None:
    """获得 4 个「霆」（每发动一次各发一次；标记**无上限**、可累积）。"""
    if frame.data.get(_TINGWEI_GAINED):
        return
    frame.data[_TINGWEI_GAINED] = True
    host.add_marker(
        frame,
        owner,
        name=TINGWEI_MARK,
        source_seat=owner,
        source_skill_id=TINGWEI,
        count=TINGWEI_GAIN,
        description="霆威：目标每选择一项消耗 1 个；寂灭消耗 8 个。",
    )


def _choose_target(host: Any, frame: Frame, owner: int) -> Any:
    """「选择一名目标角色」= 这张【杀】已指定的目标之一；只有一个目标时**不问**（直提态）。"""
    cached = frame.data.get(_TINGWEI_TARGET)
    if cached is not None:
        return int(cached)
    candidates = tuple(int(seat) for seat in frame.data.get("targets", ()))
    if not candidates:
        return None
    if len(candidates) == 1:
        frame.data[_TINGWEI_TARGET] = candidates[0]
        return candidates[0]
    answer = host.ask_option(
        frame,
        owner,
        Timing.USE_AFTER_DESIGNATE_TARGET,
        skill_id=f"{TINGWEI}:target",
        options=tuple(f"seat:{seat}" for seat in candidates),
        optional=False,
    )
    if host.suspended(answer):
        return "stay"
    if host.cancelled(answer):
        # 应答者已阵亡、窗口外 ⇒ 取消不是 Pass：不选目标，整段收口。
        return None
    target = int(str(answer.choice).split(":", 1)[1])
    frame.data[_TINGWEI_TARGET] = target
    return target


def _choose_options(host: Any, frame: Frame, target: int, owner: int) -> Any:
    """令目标**任选**若干项（应答者 = 目标；0 项合法 ⇒ 之后横置）。"""
    cached = frame.data.get(_TINGWEI_PICKS)
    if cached is not None:
        return tuple(cached)
    answer = host.ask_options(
        frame,
        target,
        Timing.USE_AFTER_DESIGNATE_TARGET,
        skill_id=f"{TINGWEI}:items",
        options=TINGWEI_OPTIONS,
        disabled=_tingwei_disabled(host.state, target),
        min_selected=0,
        max_selected=min(len(TINGWEI_OPTIONS), _ting_count(host.state, owner)),
        option_texts=TINGWEI_OPTION_TEXTS,
    )
    if host.suspended(answer):
        return "stay"
    if host.cancelled(answer):
        # 取消不是"0 项"（0 项合法、会派生横置）：返回 None，调用方整段收口。
        return None
    picks = tuple(getattr(answer, "choices", ()) or ())
    frame.data[_TINGWEI_PICKS] = picks
    return picks


def _pay_options(host: Any, frame: Frame, owner: int, picks: tuple[str, ...]) -> None:
    """每选中一项扣 1 个「霆」（一次性扣完；已选项因故兑现不了也不退，`spec.md` R12）。"""
    if frame.data.get(_TINGWEI_PAID) or not picks:
        return
    frame.data[_TINGWEI_PAID] = True
    host.remove_marker(
        frame,
        owner,
        name=TINGWEI_MARK,
        source_seat=owner,
        source_skill_id=TINGWEI,
        count=TINGWEI_SPEND_PER_OPTION * len(picks),
    )


def _tingwei_suppress(host: Any, frame: Frame, target: int) -> None:
    """【1】非锁定技失效至其下个回合结束（作用域 = 目标自己的下个回合末）。"""
    host.suppress_skills(
        target,
        TINGWEI,
        frame=frame,
        scope=SkillSuppressionScope.UNTIL_OWN_TURN_END,
        sticky=host.state.turn_seat == target,
    )


def _equipment_face(host: Any, seat: int) -> tuple[tuple[Any, ...], tuple[int, ...]]:
    """【2】的选择面：目标自己的手牌 ∪ 装备区，再按"是不是装备牌"收窄（槽与 id 同序）。"""
    slots, card_ids = host.selection_face(
        seat, (Zone.HAND, Zone.EQUIP), reveal_hand=True
    )
    kept = [
        (slot, card_id)
        for slot, card_id in zip(slots, card_ids, strict=True)
        if _is_equipment(host.state, host.state.card(card_id))
    ]
    return tuple(slot for slot, _ in kept), tuple(card_id for _, card_id in kept)


def _tingwei_give(host: Any, frame: Frame, target: int, owner: int, index: int) -> Control:
    """【2】目标选一张装备牌**交给你**（进你的手牌；`MoveReason.PUT` = "交给"的既有口径）。"""
    done_key = f"{_TINGWEI_DONE}:{index}"
    if frame.data.get(done_key):
        return None
    pick_key = f"{_TINGWEI_PICK}:{index}"
    picked = frame.data.get(pick_key)
    if picked is None:
        face = _equipment_face(host, target)
        if not face[1]:
            frame.data[done_key] = True
            return None
        answer = host.ask_selection(
            frame,
            owner=_ASK_TINGWEI_GIVE,
            key=f"tingwei:give:{index}",
            actor=target,
            timing=Timing.USE_AFTER_DESIGNATE_TARGET,
            spec=SelectionSpec(
                zones=(Zone.HAND, Zone.EQUIP), total=(1, 1), optional=False
            ),
            face=face,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 取消不是空选：记号落定、不交牌，整段收口。
            frame.data[done_key] = True
            return None
        if not answer:
            frame.data[done_key] = True
            return None
        picked = tuple(int(card_id) for card_id in answer)
        frame.data[pick_key] = picked
    # 游标先落、再搬牌：搬牌可能内联派发"失去牌后"钩子并挂起，重入据此不再搬一次。
    frame.data[done_key] = True
    cards = tuple(
        card_id
        for card_id in picked
        if locate(host.state, card_id)
        in (ZoneRef(Zone.HAND, target), ZoneRef(Zone.EQUIP, target))
    )
    if not cards:
        return None
    return host.move_in_frame(
        frame,
        host.state.refs(cards),
        to_zone=ZoneRef(Zone.HAND, owner),
        reason=MoveReason.PUT,
        owner=owner,
        actor=target,
    )


def _tingwei_random(host: Any, frame: Frame, target: int, index: int) -> Control:
    """【4】从目标的手牌 ∪ 装备区里**随机**弃置一张（引擎的唯一随机源入口）。"""
    done_key = f"{_TINGWEI_DONE}:{index}"
    if frame.data.get(done_key):
        return None
    pick_key = f"{_TINGWEI_PICK}:{index}"
    card_id = frame.data.get(pick_key)
    if card_id is None:
        card_id = host.random_card_of(target)
        if card_id is None:
            frame.data[done_key] = True
            return None
        frame.data[pick_key] = card_id
    frame.data[done_key] = True
    if locate(host.state, card_id) not in (
        ZoneRef(Zone.HAND, target),
        ZoneRef(Zone.EQUIP, target),
    ):
        return None
    return host.move_in_frame(
        frame,
        host.state.refs((card_id,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=target,
        actor=target,
    )


def _tingwei_bonus(host: Any, frame: Frame, target: int, owner: int) -> None:
    """【3】记下"这张牌对该目标 +1"（读取方 = 本技能上的 ``DAMAGE_BASE_AMOUNT`` 修饰器）。"""
    card = frame.data.get("card")
    if card is None:
        return
    host.add_tingwei_bonus(owner, int(card.card_id), target)


def _tingwei(host: Any, frame: Frame) -> Control:
    """霆威的段机：4 个霆 → 选目标 → 目标多选 → 逐项按牌面序结算 → 空选则横置。

    每一段一个帧私有完成位（挂起续跑既不重做也不漏做）。段的顺序 = 牌面序 1→2→3→4。
    """
    owner = int(frame.data["skill_owner"])
    _gain_ting(host, frame, owner)
    target = _choose_target(host, frame, owner)
    if target == "stay":
        return "stay"
    if target is None:
        return None
    picks = _choose_options(host, frame, int(target), owner)
    if picks == "stay":
        return "stay"
    if picks is None:
        return None
    _pay_options(host, frame, owner, tuple(picks))
    for index, option in enumerate(TINGWEI_OPTIONS):
        if option not in picks:
            continue
        done_key = f"{_TINGWEI_DONE}:{index}"
        if frame.data.get(done_key):
            continue
        if option == TINGWEI_OPTION_SUPPRESS:
            frame.data[done_key] = True
            _tingwei_suppress(host, frame, int(target))
        elif option == TINGWEI_OPTION_GIVE:
            if _tingwei_give(host, frame, int(target), owner, index) == "stay":
                return "stay"
        elif option == TINGWEI_OPTION_BONUS:
            frame.data[done_key] = True
            _tingwei_bonus(host, frame, int(target), owner)
        elif _tingwei_random(host, frame, int(target), index) == "stay":
            return "stay"
    if not picks and not frame.data.get(_TINGWEI_CHAINED):
        frame.data[_TINGWEI_CHAINED] = True
        host.set_chained(frame, int(target), True)
    return None


TINGWEI_FLOW = SkillFlow(name="tingwei", steps=(), effect=zero_step_effect(_tingwei))
"""霆威的零步流水线：整条段机住 :func:`_tingwei`（与界马超【铁骑】同一姿态）。

它**不是**"是否发动"用的：牌面没有「可以」⇒ ``Hook.forced``，这一问从不出现；``flow``
在这里只是"钩子上带一条可执行体"的既有挂法（``Hook.flow`` + ``zero_step_effect`` 同形）。
"""


def _tingwei_bonus_modifier(
    state: GameState, ctx: ModifierContext, current: Any
) -> Any:
    """``DAMAGE_BASE_AMOUNT``：**这张牌对这个目标**的伤害 +1（【3】）。

    只认 ``(渠道牌 id, 目标)`` 与 ``Engine.add_tingwei_bonus`` 记下的那一条，故不会串到本回合
    后续的【杀】；``chain=True`` 的传导帧不派发来源侧链，传导因此不跟 +1（与界【烈弓】② 同框）。
    """
    if ctx.card is None or ctx.target is None:
        return current
    record = state.player(ctx.owner).tingwei_bonus
    if record is None or record[0] != int(ctx.card.card_id):
        return current
    if int(ctx.target) not in record[1]:
        return current
    return current + 1


_TINGWEI = SkillDef(
    skill_id=TINGWEI,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # 同上：强制段默认静默 ⇒ 显式公告（用户 2026-12-03 实机报障「霆威触发时期望有墨字」）。
        Hook(
            Timing.USE_AFTER_DESIGNATE_TARGET,
            flow=TINGWEI_FLOW,
            forced=True,
            announce=True,
            condition=_tingwei_condition,
        ),
    ),
    modifiers=(Modifier(ModifierPoint.DAMAGE_BASE_AMOUNT, _tingwei_bonus_modifier),),
    requirement=_TINGWEI_REQUIREMENT,
    step_requirements=_TINGWEI_STEP_REQUIREMENTS,
)


# ---------------------------------------------------------------------------
# 寂灭：限定技 + 昂扬——出牌阶段结束时失去 8 个霆，对一个角色造成其体力上限值的伤害
# ---------------------------------------------------------------------------

_JIMIE_PAID = "jimie_paid"
"""帧私有：8 个「霆」已失去（重入不重扣）。"""

_JIMIE_DONE = "jimie_done"
"""帧私有：DAMAGE 帧已经压过（重入不重复压帧；这一位也是"寂灭结算完毕"的判据）。"""

_JIMIE_REQUIREMENT = (
    "限定技，出牌阶段结束时，你可以失去8个“霆”，然后你对一名角色造成等同于其体力上限值的"
    "伤害。然后你“驭雳”的两项均执行后，该技能可再次发动"
)

_JIMIE_STEP_REQUIREMENTS = {"seat": "选择一名角色（含自己）"}


def _jimie_plan(state: GameState, frame: Frame, instance: Any) -> ActivationPlan:
    """发动形态：**我的**出牌阶段结束时 ∧ 「霆」≥ 8（限定技的"整局已用"门在派发环里）。"""
    if frame.data.get("source") != instance.owner:
        return ActivationPlan(available=False)
    if _ting_count(state, int(instance.owner)) < JIMIE_COST:
        return ActivationPlan(available=False)
    return ActivationPlan()


def _alive_seats(
    state: GameState, frame: Frame, owner: int, answers: FlowAnswers
) -> tuple[int, ...]:
    """「一名角色」的池：**存活角色（含自己）**——默认读法（二）①。"""
    del frame, owner, answers
    return tuple(player.seat for player in state.players if player.alive)


def _jimie_effect(host: Any, frame: Frame, answers: FlowAnswers) -> Control:
    """提交点：失去 8 个「霆」→ **驭雳两位归零** → 对所选角色造成其体力上限值的伤害。

    伤害 = **无属性**（随后被驭雳① 改成雷电；不走 +1 分支）。选自己时伤害同样被驭雳②
    防止并摸 X 张——按牌面的直接后果（用户 2026-12-03 确认）。

    **归零点 = 付完 8 个「霆」之后、压 DAMAGE 帧之前**（bug-batch-2026q5 票 02 / 用户 R2）：
    牌面「寂灭**后**，开始从零记录」在实现上取"寂灭**生效前**归零"，于是寂灭自己那一发
    伤害照常执行驭雳 ①②——打自己时 ``source == 持有者`` 记 ①、``target == 持有者 ∧ 雷电``
    记 ② ⇒ **自寂灭当场满足昂扬、立刻刷新寂灭**。旧实现的归零点在 DAMAGE 帧**出栈之后**
    （重入分支），那两次记录会被抹掉，"两位齐才刷新"永远触发不了。
    """
    owner = int(frame.data["skill_owner"])
    if frame.data.get(_JIMIE_DONE):
        return None
    seats = tuple(int(seat) for seat in (answers.get("seat") or ()))
    if not seats:
        return None
    target = seats[0]
    if not frame.data.get(_JIMIE_PAID):
        frame.data[_JIMIE_PAID] = True
        host.remove_marker(
            frame,
            owner,
            name=TINGWEI_MARK,
            source_seat=owner,
            source_skill_id=TINGWEI,
            count=JIMIE_COST,
        )
    # 归零点在压帧**之前**：寂灭自己的伤害从 (0, 0) 起算（票 02 的裁定）。
    _clear_yuli_record(host.state, owner)
    frame.data[_JIMIE_DONE] = True
    amount = int(host.state.player(target).hp_max)
    host.push_frame(
        FrameKind.DAMAGE,
        {
            "source": owner,
            "targets": (target,),
            "card": None,
            "channel": None,
            "use_timing": frame.data.get("use_timing"),
            "target": target,
            "nature": None,
            "chain": False,
            "amount": amount,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    return "stay"


JIMIE_FLOW = SkillFlow(
    name="jimie",
    steps=(PickSeats(lo=1, hi=1, pool=_alive_seats, key="seat", optional=False),),
    effect=_jimie_effect,
)
"""寂灭的一步流水线：选一名角色（含自己）→ 失去 8 个霆 → 压 DAMAGE 帧。"""


_JIMIE = SkillDef(
    skill_id=JIMIE,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.LIMITED,
    hooks=(
        Hook(
            Timing.PHASE_PLAY_END,
            flow=JIMIE_FLOW,
        ),
    ),
    requirement=_JIMIE_REQUIREMENT,
    step_requirements=_JIMIE_STEP_REQUIREMENTS,
)


def shen_machao_skill_definitions() -> tuple[SkillDef, ...]:
    """神马超三条技能的声明（驭雳 / 霆威 / 寂灭）。"""
    return (_YULI, _TINGWEI, _JIMIE)


def shen_machao_activation_plans() -> dict[str, Any]:
    """寂灭的发动形态（出牌阶段结束时、霆 ≥ 8；限定技的门在派发环里）。"""
    return {JIMIE: _jimie_plan}


# ---------------------------------------------------------------------------
# 陈武董袭【毅烈】（背水批·票 01；关键词「背水」的首个载体）
#
# 牌面（用户录入 `D:\SGS_HEROS\始计篇-勇包\陈武董袭\技能.txt`，逐字；OL 现行文本）：
#
#     毅烈
#     　出牌阶段开始时，你可以选择一项：1.本阶段使用【杀】的次数上限+1；2.当你本阶段使用
#       【杀】被其他角色的【闪】抵消时，你摸一张牌；背水：你失去1点体力。
#
# 「背水」（用户 2026-12-04 口述，机制权威 = `.scratch/beishui-batch/spec.md` §1）：
# 前置成立（本将**没有**前置）⇒ 选项闭集里多一条「背水」；选它 ⇒ **先失去 1 点体力**、
# 再依次执行两项。三条不变量由 `src/sgs/skills/beishui.py` 统一兑现（B1 选项面现算 /
# B2 段序 / B3 先压栈后执行）。
#
# 两个"本阶段"事实住 `Player.yilie_count_bonus` / `Player.yilie_cancel_draw`，**只在出牌
# 阶段末（+ 回合末兜底）清**——不放 `skill_state` 的阶段位段：本钩子一提问就挂起、续跑会
# 重入 `_phase_play_start`，那一步的复位段会把阶段位段每次重入都抹掉（票 01 §1.9 R1）。
#
# ②的接缝是**强制段**（`Seam.forced=True`，票 00）：牌面在这一句里没有「可以」——"选择"
# 发生在出牌阶段开始时的选项步，触发时不该再问一次"是否发动"。
# ---------------------------------------------------------------------------

CHENWU_DONGXI = "chenwu_dongxi"

YILIE = hero_skill_id(CHENWU_DONGXI, "yilie")
FENMING = hero_skill_id(CHENWU_DONGXI, "fenming")

YILIE_SLASH_LIMIT = "yilie:1"
YILIE_CANCEL_DRAW = "yilie:2"
YILIE_BEISHUI = beishui_id("yilie")

YILIE_OPTIONS: tuple[str, ...] = (YILIE_SLASH_LIMIT, YILIE_CANCEL_DRAW)
"""两项的选项 id（顺序 = 牌面序 = 背水时的结算序）。"""

_YILIE_DRAW_DONE = "yilie_draw_done"

_YILIE_REQUIREMENT = (
    "出牌阶段开始时，你可以选择一项：1.本阶段使用【杀】的次数上限+1；"
    "2.当你本阶段使用【杀】被其他角色的【闪】抵消时，你摸一张牌；背水：你失去1点体力。"
)

_YILIE_STEP_REQUIREMENTS = {
    "option": (
        "选择一项：1.本阶段使用【杀】的次数上限+1；2.当你本阶段使用【杀】被其他角色的"
        "【闪】抵消时，你摸一张牌；背水：你失去1点体力"
    ),
}


def _yilie_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**自己的**出牌阶段开始（本时机对每个存活座位各派发一次）。

    帧 ``source`` = 当前回合角色（``_dispatch_phase_body`` 的 ``actor=_TURN_SEAT``）⇒
    「这是**我的**出牌阶段」= ``source == 持有者``，不再另读 ``turn_seat``（同一个值，
    读两份只会在探针里要求两处同时成立）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    return frame.data.get("source") == int(owner)


def _yilie_options(
    state: GameState, frame: Frame, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """选项闭集：本将的背水**没有前置**，两项也恒可执行 ⇒ 恒三条。"""
    del state, frame, owner, answers
    return beishui_options(YILIE_OPTIONS, beishui=YILIE_BEISHUI)


def _yilie_cost(host: Any, frame: Frame) -> Any:
    """背水代价：失去 1 点体力（压 ``LIFE_DECREASE`` 帧，无来源、非伤害）。"""
    owner = int(frame.data["skill_owner"])
    host.push_frame(
        FrameKind.LIFE_DECREASE,
        {"target": owner, "source": None, "amount": 1},
        timing=Timing.LIFE_DECREASE_BEFORE,
    )
    return "stay"


def _yilie_slash_limit(host: Any, frame: Frame) -> None:
    """选项 1：本阶段使用【杀】的次数上限 +1（读点 = 本模块的 ``COUNT_LIMIT`` 修饰器）。"""
    host.add_yilie_count_bonus(int(frame.data["skill_owner"]), 1)


def _yilie_cancel_draw_flag(host: Any, frame: Frame) -> None:
    """选项 2：本阶段【杀】被【闪】抵消时摸一张（读点 = 本模块的接缝回调）。"""
    host.set_yilie_cancel_draw(int(frame.data["skill_owner"]), True)


def _yilie_effect(host: Any, frame: Frame, answers: FlowAnswers) -> Any:
    """提交点：按「背水」约定跑段序（代价 → ① → ②；普通项只跑它自己）。"""
    return run_beishui(
        host,
        frame,
        chosen=str(answers["option"]),
        options=YILIE_OPTIONS,
        cost=_yilie_cost,
        effects={
            YILIE_SLASH_LIMIT: _yilie_slash_limit,
            YILIE_CANCEL_DRAW: _yilie_cancel_draw_flag,
        },
    )


def _yilie_extra_slash(
    state: GameState, ctx: ModifierContext, current: Any
) -> Any:
    """``COUNT_LIMIT``：本阶段你使用【杀】的次数上限 +N（"无次数限制"者保持无限）。

    与界黄盖【诈降】的同一条加式逐字同形：只认**本人在本阶段的**那一位，
    ``current is None``（无次数限制）⇒ 原样返回 ``None``。
    """
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    bonus = int(getattr(state.player(ctx.owner), "yilie_count_bonus", 0) or 0)
    if not bonus or not is_slash(behavior_for(ctx.card)):
        return current
    if current is None:
        return None
    return int(current) + bonus


def _yilie_canceled(host: Any, frame: Frame) -> Any:
    """``SLASH_CANCELED`` 接缝：**本阶段选了 ②** 且这张【杀】是**我用的** ⇒ 摸一张牌。

    接缝对所有存活实例派发，故先自校``source == skill_owner``（与界张飞【咆哮】同姿态）。
    逐目标各摸一次（接缝本身逐目标派发）；完成位**先落再摸**——摸牌会内联派发"获得牌后"
    钩子，可能挂起。
    """
    owner = int(frame.data["skill_owner"])
    if frame.data.get("source") != owner:
        return None
    if not bool(getattr(host.state.player(owner), "yilie_cancel_draw", False)):
        return None
    key = f"{_YILIE_DRAW_DONE}:{frame.data.get('cursor', 0)}"
    if frame.data.get(key):
        return None
    frame.data[key] = True
    host.draw_for_hand(frame, owner, 1)
    return None


YILIE_FLOW = SkillFlow(
    name="yilie",
    steps=(PickOption(options=_yilie_options, optional=False, key="option"),),
    effect=_yilie_effect,
)
"""【毅烈】的一步流水线：选一项（含「背水」）→ 按段序结算。"""

_YILIE = SkillDef(
    skill_id=YILIE,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(Hook(Timing.PHASE_PLAY_START, flow=YILIE_FLOW, condition=_yilie_condition),),
    modifiers=(Modifier(ModifierPoint.COUNT_LIMIT, _yilie_extra_slash),),
    seams=(Seam(SeamKind.SLASH_CANCELED, handler=_yilie_canceled, forced=True),),
    requirement=_YILIE_REQUIREMENT,
    step_requirements=_YILIE_STEP_REQUIREMENTS,
)
"""【毅烈】：钩子（出牌阶段开始时）+ 一步选项流水线 + 两个读点挂在**同一条**声明上。"""


def chenwu_dongxi_skill_definitions() -> tuple[SkillDef, ...]:
    """陈武董袭在**被动侧**的声明（【毅烈】；【奋命】是 A 族，住 ``active.py``）。"""
    return (_YILIE,)


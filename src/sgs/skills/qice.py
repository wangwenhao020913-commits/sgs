r"""【奇策】——荀攸 / 势桓阶共用的「所有手牌当任意普通锦囊牌使用」。

牌面（用户素材逐字；两版同文）：

    出牌阶段限一次，你可以将所有手牌（至少一张）当任意一张普通锦囊牌使用。

实现只写一份：``QICE_FLOW`` + 下列回调被两个武将的 A 族声明共用（势桓阶的
``hero.shi_huanjie.qice`` 由【共谋】授予）。差别只有全限定 id / 数据归属，故这是一条
C 档同文对。

形状：

- **A 族主动技**，已翻预发动：清单第 1 步是牌名（``PickOption``，列全普通锦囊名、
  此刻用不了的置灰）；目标 / 借刀附带指定在提交后手写，沿用【蛊惑】的形状；
- 来源 = 发动时的**全部手牌**，走既有「全集转化」构造器
  （``virtual.collective_transformed_card``，来源张数无上界、按局分配 id、不枚举组合）；
- 目标 / 目标数 / 附带指定全部委托 ``check_targets`` / ``TargetRule.target_range`` /
  ``needs_designation``，不另抄一套牌面规则；
- 牌名步的候选必须至少有一个「此刻可用」的普通锦囊，否则连入口都不出现；每阶段的提交位
  由流水线在提交点落。

**为什么不用一条「所有手牌 → 任意牌名」的 ``ConversionSkill``**：转化声明必须静态写出
``target_type_id``，而奇策的产物牌名是运行时选择；现有的动态牌名先例（蛊惑 / 渐营② /
默识）都走 A 族流水线 + 手写目标段。故奇策是一条共用流水线，不是新原语。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Category, SkillType, hero_skill_id, load_content_pack
from sgs.effects import (
    CarrierKind,
    Modifier,
    ModifierContext,
    ModifierPoint,
    behavior_for,
    check_targets,
    check_usable,
    needs_designation,
    targets_within_attack_range,
)
from sgs.state import ActivateSkill, GameState
from sgs.timing import Timing

from .active import (
    _ASKING,
    ActiveSkill,
    _activation_handler,
    _ask_multi_target_seats,
    _can_offer,
    _option_seat,
    _seat_choice,
)
from .catalog import SkillDef
from .flow import FlowAnswers, PickOption, SkillFlow
from .virtual import (
    collective_sources,
    collective_transformed_card,
    pure_virtual_card,
)

__all__ = [
    "QICE_FLOW",
    "QICE_REQUIREMENT",
    "QICE_STEP_REQUIREMENTS",
    "XUNYOU_QICE",
    "XUNYOU_QICE_ACTIVATION",
    "XUNYOU_QICE_DEF",
    "SHI_HUANJIE_QICE",
    "SHI_HUANJIE_QICE_ACTIVATION",
    "SHI_HUANJIE_QICE_DEF",
    "qice_definition",
    "qice_declaration",
]

XUNYOU_QICE = hero_skill_id("xunyou", "qice")
"""荀攸【奇策】的全限定技能 id（势桓阶的同文对另立 id，共用本模块的回调与流水线）。"""

SHI_HUANJIE_QICE = hero_skill_id("shi_huanjie", "qice")
"""势桓阶 ☆【奇策】的全限定技能 id（只经【共谋】的 ``grant_skill`` 获得）。"""

QICE_REQUIREMENT = (
    "出牌阶段限一次，你可以将所有手牌（至少一张）当任意一张普通锦囊牌使用"
)
"""【奇策】的牌面逐字（两个武将共用；行末句号不进 requirement）。"""

QICE_STEP_REQUIREMENTS: dict[str, str] = {
    "name": "选择当作哪一张普通锦囊牌使用",
    "target": "选择这张牌的目标",
    "designation": "选择【借刀杀人】的【杀】目标",
}
"""逐步文案：牌名步走清单，目标 / 借刀附带指定是提交后的手写询问（键 = 冒号后的段）。"""

_QICE_TARGETS_KEY = "qice_targets"
_QICE_DESIGNATION_KEY = "qice_designation"
_QICE_CARD_KEY = "qice_card"
_QICE_STARTED_KEY = "qice_started"
"""帧私有游标：已选目标 / 已选附带指定 / 已构建的产物 / 已发起使用（重入幂等）。"""


def _every_hand_card(state: GameState, card_id: int) -> bool:
    """全集转化的取牌谓词：所有手牌（不筛牌面）。"""
    del state, card_id
    return True


def _qice_name_table(state: GameState) -> dict[str, str]:
    """此刻可作为奇策产物的牌名：``显示名 → 牌型 id``。

    取**本内容包数据表的全部普通锦囊牌名**（不含延时锦囊），不按实体牌堆里有没有裁：
    虚拟产物名是数据文件的事实（`docs/agents/skill-authoring/shapes.md` 的 sp12 复盘项 2）。
    顺序 = ``card_types`` 的数据序（确定性，AI / 清单 / 测试都读这一份）。
    """
    pack = load_content_pack(state.pack_id)
    return {
        card_type.name: card_type.id
        for card_type in pack.card_types
        if card_type.category is Category.TRICK and not card_type.delayed
    }


def _qice_probe(state: GameState, owner: int, type_id: str) -> Any:
    """给牌名步的置灰 / 候选闸用的**牌面探针**（不分配虚拟 id）。

    产物是「全部手牌」的转化牌：单张继承来源花色 / 点数 / 颜色，多张只在全部同色时有颜色
    （``virtual.transformed_card`` 的规则 §16.3）。目标池里有按**颜色**判的修饰器（【帷幕】
    的黑锦囊不能指定其持有者），故探针必须带上同样的颜色，不能拿纯虚拟牌的无色去问。
    这里只复制牌面事实、不碰来源；真正的产物在 effect 里用 ``collective_transformed_card``
    构造一次（按局 id 只在真的发动时消耗）。
    """
    probe = pure_virtual_card(state, type_id)
    sources = collective_sources(state, owner, _every_hand_card)
    if not sources:
        return probe
    if len(sources) == 1:
        source = state.card(sources[0])
        return probe.model_copy(
            update={
                "suit": source.suit,
                "rank": source.rank,
                "color": source.color,
            }
        )
    colors = [state.card(card_id).color for card_id in sources]
    color = colors[0] if all(item is colors[0] for item in colors) else None
    return probe.model_copy(update={"color": color})


def _qice_name_options(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """牌名步的**全量闭集**（列全；此刻用不了的进 :func:`_qice_name_disabled` 置灰）。"""
    del frame, owner, answers
    return tuple(_qice_name_table(state))


def _qice_name_disabled(
    state: GameState, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """全量闭集里**此刻用不了**的名字（界面置灰，校验器同样拒收）。"""
    del frame, answers
    table = _qice_name_table(state)
    return tuple(
        name
        for name, type_id in table.items()
        if not check_usable(state, owner, _qice_probe(state, owner, type_id))
    )


def _qice_has_usable_name(state: GameState, owner: int) -> bool:
    """候选闸：手里至少一张牌 ∧ 至少一个普通锦囊名此刻可用。"""
    if not state.player(owner).hand:
        return False
    return any(
        check_usable(state, owner, _qice_probe(state, owner, type_id))
        for type_id in _qice_name_table(state).values()
    )


def _qice_offers(
    state: GameState, ctx: ModifierContext, current: Any
) -> Any:
    """出牌阶段候选：一条骨架；没有可用牌名 / 没有手牌 / 本阶段已用 ⇒ 不产候选。"""
    if not _can_offer(state, ctx):
        return current
    if not _qice_has_usable_name(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _qice_target_plan(
    state: GameState, owner: int, card: Any
) -> tuple[tuple[int, ...], int, int]:
    """产物的合法目标池 + 玩家要选几个（0 = 由牌名决定，直取整池）。

    目标数与池都读与真牌同一条规则：``check_targets`` + ``TargetRule.target_range``。
    ``low == high == len(pool)``（全体存活 / 仅自己 / 只有一名候选等）⇒ 不问、直取整池。
    """
    pool = tuple(int(seat) for seat in check_targets(state, owner, card))
    rule = behavior_for(card).target_rule
    low, high = rule.target_range(len(pool))
    if not pool or low <= 0 or high < low:
        return pool, 0, 0
    if low == high == len(pool):
        return pool, 0, 0
    return pool, low, high


def _qice_ask_targets(
    host: Any,
    frame: Any,
    owner: int,
    skill_id: str,
    card: Any,
    plan: tuple[tuple[int, ...], int, int],
) -> Any:
    """选目标：单选走 ``ask_option``，多选（【铁索连环】1–2）走唯一的多选 helper。

    返回 ``"stay"`` / ``None`` / 座位元组。调用方负责把结果写回帧私有游标。
    """
    pool, low, high = plan
    if low <= 0:
        return tuple(pool)
    if high == 1:
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            skill_id=f"{skill_id}:target",
            options=tuple(_seat_choice(seat) for seat in pool),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            return None
        picked = int(_option_seat(answer))
        if picked not in pool:
            return None
        return (picked,)
    chosen = _ask_multi_target_seats(
        host,
        frame,
        owner,
        skill_id=f"{skill_id}:target",
        pool=pool,
        lo=low,
        hi=high,
        timing=Timing.PHASE_PLAY_IDLE,
        ordered=behavior_for(card).preserve_target_order,
    )
    if chosen is _ASKING:
        return "stay"
    if not chosen:
        return None
    return tuple(int(seat) for seat in chosen)


def _qice_ask_designation(
    host: Any,
    frame: Any,
    owner: int,
    skill_id: str,
    targets: tuple[int, ...],
) -> Any:
    """【借刀杀人】的附带指定 Bn；返回 ``"stay"`` / ``None`` / 座位号。"""
    if not targets:
        return None
    holder = int(targets[0])
    pool = tuple(int(seat) for seat in targets_within_attack_range(host.state, holder))
    if not pool:
        return None
    if len(pool) == 1:
        return int(pool[0])
    answer = host.ask_option(
        frame,
        owner,
        Timing.PHASE_PLAY_IDLE,
        skill_id=f"{skill_id}:designation",
        options=tuple(_seat_choice(seat) for seat in pool),
        optional=False,
    )
    if host.suspended(answer):
        return "stay"
    if host.cancelled(answer):
        return None
    picked = int(_option_seat(answer))
    if picked not in pool:
        return None
    return picked


def _qice_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：构建全集转化牌 → 选目标 / 附带指定 → ``start_use``。

    牌名步已经由流水线提交；这一步只处理提交之后的手写询问。每个可能挂起的段都先落
    帧私有游标：目标 / 附带指定一问一存，重入既不重问，也不重新分配虚拟 id。
    """
    state = host.state
    owner = int(frame.data["source"])
    skill_id = str(frame.data.get("skill_id") or XUNYOU_QICE)
    declared = str(answers.get("name") or "")
    type_id = _qice_name_table(state).get(declared)
    if type_id is None:
        return None
    if frame.data.get(_QICE_STARTED_KEY):
        return None
    card = frame.data.get(_QICE_CARD_KEY)
    if card is None:
        if not state.player(owner).hand:
            return None
        card = collective_transformed_card(
            state, owner, _every_hand_card, type_id
        )
        # 用真正的产物复核一次（含颜色相关的目标池 / 可用性判据）。
        if not check_usable(state, owner, card):
            return None
        frame.data[_QICE_CARD_KEY] = card
    if _QICE_TARGETS_KEY not in frame.data:
        plan = _qice_target_plan(state, owner, card)
        if not plan[0]:
            return None
        targets = _qice_ask_targets(host, frame, owner, skill_id, card, plan)
        if targets == "stay":
            return "stay"
        if targets is None:
            return None
        frame.data[_QICE_TARGETS_KEY] = tuple(int(seat) for seat in targets)
    targets = tuple(int(seat) for seat in frame.data[_QICE_TARGETS_KEY])
    designations: tuple[int, ...] = ()
    if needs_designation(card):
        if _QICE_DESIGNATION_KEY not in frame.data:
            chosen = _qice_ask_designation(
                host, frame, owner, skill_id, targets
            )
            if chosen == "stay":
                return "stay"
            if chosen is None:
                return None
            frame.data[_QICE_DESIGNATION_KEY] = int(chosen)
        designations = (int(frame.data[_QICE_DESIGNATION_KEY]),)
    frame.data[_QICE_STARTED_KEY] = True
    host.start_use(
        card,
        source=owner,
        targets=targets,
        designations=designations,
        use_timing=Timing.PHASE_PLAY_IDLE,
    )
    return None


QICE_FLOW = SkillFlow(
    name="qice",
    steps=(
        # 步 1：声明牌名。列全普通锦囊名、此刻用不了的置灰（`show_disabled=True` 让逐步问
        # 也保留灰项，与清单口径同源；用户 2026-12-23 裁定「沿用蛊惑」）。
        PickOption(
            options=_qice_name_options,
            disabled=_qice_name_disabled,
            show_disabled=True,
            optional=False,
            key="name",
        ),
    ),
    effect=_qice_effect,
)
"""【奇策】的共享流水线：牌名 →（提交后手写）目标 / 附带指定 → 使用全集转化牌。"""


def qice_declaration(hero_id: str) -> ActiveSkill:
    """给一个武将建奇策的 A 族声明（两个武将共用回调 / 流水线，各持自己的 id）。"""
    return ActiveSkill(
        hero_id,
        "qice",
        _qice_offers,
        flow=QICE_FLOW,
        preactivated=True,
        requirement=QICE_REQUIREMENT,
        step_requirements=dict(QICE_STEP_REQUIREMENTS),
    )


def qice_definition(skill_id: str) -> SkillDef:
    """奇策的 ``SkillDef``（候选挂点 + 声明级流水线；只差 skill id）。"""
    return SkillDef(
        skill_id=skill_id,
        locked=False,
        carrier=CarrierKind.HERO,
        skill_type=SkillType.NORMAL,
        modifiers=(Modifier(ModifierPoint.CANDIDATES, _qice_offers),),
        requirement=QICE_REQUIREMENT,
        step_requirements=dict(QICE_STEP_REQUIREMENTS),
        preactivated=True,
        flow=QICE_FLOW,
    )


XUNYOU_QICE_DEF = qice_definition(XUNYOU_QICE)
"""荀攸【奇策】的 ``SkillDef``（势桓阶的同文对另建一条，共用同一份流水线 / 回调）。"""

XUNYOU_QICE_ACTIVATION = _activation_handler(qice_declaration("xunyou"))
"""荀攸【奇策】的发动回调（由 ``catalog.py`` 末尾登记进 ``ACTIVATIONS``）。"""

SHI_HUANJIE_QICE_DEF = qice_definition(SHI_HUANJIE_QICE)
"""势桓阶 ☆【奇策】的 ``SkillDef``（与荀攸同一条流水线 / 回调，只换 id 与数据归属）。"""

SHI_HUANJIE_QICE_ACTIVATION = _activation_handler(qice_declaration("shi_huanjie"))
"""势桓阶 ☆【奇策】的发动回调（由 ``catalog.py`` 末尾登记进 ``ACTIVATIONS``）。"""

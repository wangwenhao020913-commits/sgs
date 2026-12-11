r"""兵势篇-节包·势鲁肃（bingshi-shi-lusu 票 03）：【好施】/【缔盟】。

牌面逐字取自 ``D:\SGS_HEROS\兵势篇-节包\势鲁肃\技能.txt`` L12–L17：

.. code-block:: text

    好施
    　结束阶段，你可以选择一名其他角色：直至你的下回合开始前，其可以如手牌般使用或者
    　打出你的手牌。
    　当你前两次因此失去最后的手牌时，你将手牌数摸至三张。

    缔盟
    　出牌阶段限一次，你可以选择两名手牌数之差小于等于3的角色交换手牌，然后你选择
    　一项：1.交换后手牌数较少的角色摸X张牌（X为你已损失的体力值）；2.弃置X张牌
    　（不足则全弃）。

形状（``docs/agents/skill-authoring/shapes.md`` §2）：

- 【好施】= **阶段体**（``PHASE_FINISH`` 零步流水线；座位问住在 ``effect`` 里，
  ``PickSeats`` 放不进零步阶段体）+ 01 的**附随技能**（``attach_skill``）+ 附随技能上的
  ``MOVE_AFTER`` **强制**钩子。三半必须在**同一条主技能声明**下串起来：附随技能由
  ``derived_skills`` 声明、运行期目标读 ``attached_holders``，账本行见 ``06`` §5。
- 【缔盟】= A 族主动技 + 两次 ``PickSeats`` + 手写主体（交换 + 选项 + 弃置）。交换整段交给
  04 的通用原语 ``Engine.exchange_hands``（票面 §2）；选项在交换**之后**问，故不能放进
  ``steps``（``steps`` 是定长元组、没有"交换结算完再说"这一步）。

【好施】的因果（用户 2026-12-11 §2.3.2）：

1. 这次 ``MOVE_AFTER`` 里有一步从**势鲁肃**的手牌区、以 ``USE`` 为由离开（使用 / 打出；
   弃置 / 重铸 / 拼点都不算）；
2. 操使者 = 附随技能的**持有者**（借来的手牌搬牌时 ``actor`` = 使用者；虚拟来源那一路
   没有逐条 actor，回落读承载帧的 ``source``）；
3. 操作末态势鲁肃手牌为空（读 ``hand_count_after`` 的**派发前定格**，不被插入结算翻案）；
4. 该附随 grant 的 ``payload`` > 0（每次发动刷新两次）。

⇒ ``payload -= 1``，然后摸 ``max(0, 3 - 当前手牌数)``。**一次操作只触发一次**：丈八蛇矛
两张来源牌是一次使用、一个 ``MOVE_AFTER`` 事件，因此只减一次、只摸一次。

【好施】的 ``MOVE_AFTER`` 钩子挂在**附随技能**上（不是主技能）：触发条件里的"因此"就是
"这名持有者借用了势鲁肃的手牌"，钩子随附随实例生灭；效果里的「你」仍读
``frame.data[SKILL_SOURCE_OWNER_KEY]``（01 的口径）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import SkillType, hero_skill_id
from sgs.effects import CarrierKind, Modifier, ModifierContext, ModifierPoint
from sgs.state import (
    ActivateSkill,
    GameState,
    MoveReason,
    Pass,
    SelectionSpec,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from .active import ActiveSkill, _activation_handler, _can_offer
from .catalog import (
    MATCH_OWNER_KEY,
    RUNNING_SKILL_KEY,
    SKILL_SOURCE_OWNER_KEY,
    ActivationPlan,
    DerivedSkill,
    Hook,
    SkillDef,
    _move_by_source,
    attached_holders,
)
from .flow import FlowAnswers, PickSeats, SkillFlow
from .move_after import MoveEvent, hand_count_after, move_event, operation_steps

__all__ = [
    "DIMENG",
    "DIMENG_ACTIVATION",
    "DIMENG_FLOW",
    "HAOSHI",
    "HAOSHI_ATTACHED",
    "HAOSHI_ATTACHED_DRAW_FLOW",
    "HAOSHI_FLOW",
    "SHI_LUSU",
    "bingshi_lusu_activation_plans",
    "bingshi_lusu_skill_definitions",
]

SHI_LUSU = "shi_lusu"
"""势鲁肃的武将 id（数据面 = ``heroes.bingshi_shi.json``；真名鲁肃）。"""

HAOSHI = hero_skill_id(SHI_LUSU, "haoshi")
"""势鲁肃【好施】的全限定技能 id（主技能）。"""

HAOSHI_ATTACHED = hero_skill_id(SHI_LUSU, "haoshi_attached")
"""【好施】的**附随技能** id（01 的独立 id；不进英雄表、不进价值表）。"""

DIMENG = hero_skill_id(SHI_LUSU, "dimeng")
"""势鲁肃【缔盟】的全限定技能 id（A 族主动技）。"""

_HAOSHI_TARGET_ASK = f"{HAOSHI}:target"
"""手写座位问的位置：``skill_id`` 冒号后的 ``target`` 只服务逐步文案，不是领域概念。"""

_HAOSHI_TARGET_KEY = "haoshi_target"
"""帧私有：选定的目标座位（重入不重问）。"""

_HAOSHI_PAYLOAD = 2
"""每次发动刷新「两次摸至三张」的机会（用户 §2.3.1 / §2.3.4）。"""

_HAOSHI_DRAW_TO = 3
"""「将手牌数摸至三张」的 target（当前手牌数 < 3 ⇒ 补到 3）。"""

_HAOSHI_DRAWN_KEY = "haoshi_drawn"
"""帧私有：这次 ``MOVE_AFTER`` 已经结算过（重入不重复摸 / 不重复减计数）。

键按**这批牌**分桶：一次操作里的两张来源牌共用一个键，故丈八蛇矛是**一次**触发。
"""

_HAOSHI_ANNOUNCE_KEY = "haoshi_announce_pending"
"""帧私有：摸牌已经挂起、**摸完之后**还要补一次「好施」演出（不重复公告）。"""

_DIMENG_ANNOUNCED_KEY = "dimeng_announced"
"""帧私有：选项效果已经公告过一次（重入不重复出声 / 飘字）。"""

_HAOSHI_REQUIREMENT = (
    "结束阶段，你可以选择一名其他角色：直至你的下回合开始前，其可以如手牌般使用或者"
    "打出你的手牌。当你前两次因此失去最后的手牌时，你将手牌数摸至三张。"
)
_HAOSHI_ATTACHED_REQUIREMENT = (
    "直至你的下回合开始前，其可以如手牌般使用或者打出你的手牌。"
)
_HAOSHI_TARGET_REQUIREMENT = "结束阶段，你可以选择一名其他角色"

_DIMENG_OPTION_DRAW = "dimeng:draw"
_DIMENG_OPTION_DISCARD = "dimeng:discard"
"""【缔盟】的选项闭集：交换后手牌数较少者摸 X 张 / 弃置 X 张（不足则全弃）。"""

_DIMENG_OPTION_TEXTS = {
    _DIMENG_OPTION_DRAW: "摸 X 张牌（X 为已损失体力值）",
    _DIMENG_OPTION_DISCARD: "弃置 X 张牌（不足则全弃）",
}
"""选项按钮文案的唯一引擎侧来源（前端 ``options.js:OPTION_LABELS`` 同文一份）。"""

_DIMENG_CHOICE_ASK = f"{DIMENG}:choice"
_ASK_DIMENG_DISCARD = f"{DIMENG}:discard"
"""手写询问位置（`tests/test_ask_points.py` 的 `_ASK_` 前缀约定：位置常量必须能被
"发现 == 声明"那条审计认出；2026-12-16 retro 收口改名，问什么没变）。"""

_DIMENG_PAIR_KEY = "dimeng_pair"
"""帧私有：``(a, b)`` —— 两名被选中的座位（结算内定格）。"""

_DIMENG_X_KEY = "dimeng_x"
"""帧私有：定格的 X = 势鲁肃已损失的体力值（交换后实时读一次）。"""

_DIMENG_SWAPPED_KEY = "dimeng_swapped"
"""帧私有：交换已经完成（挂起续跑不重换）。"""

_DIMENG_PICKED_KEY = "dimeng_picked"
"""帧私有：选出的弃置牌（搬牌挂起后重入不重选）。"""

_DIMENG_DONE_KEY = "dimeng_done"
"""帧私有：整条结算收尾（重入不做第二遍）。"""

_DIMENG_MAX_GAP = 3
"""牌面「手牌数之差小于等于3」的硬上界（与 X = 已损失体力值无关）。"""


# ---------------------------------------------------------------------------
# ① 好施：结束阶段给一名其他角色「借来的手牌」通行证
# ---------------------------------------------------------------------------


def _haoshi_seats(state: GameState, owner: int) -> tuple[int, ...]:
    """「一名其他角色」的池：除势鲁肃外的存活座位（牌面写「其他」，用户 §2.4）。"""
    return tuple(
        player.seat
        for player in state.players
        if player.alive and int(player.seat) != int(owner)
    )


def _haoshi_grant(state: GameState, source: int, holder: int) -> Any:
    """这一对 ``(source, holder)`` 的附随记录；没有 ⇒ ``None``（纯读）。"""
    for grant in state.attached_skills:
        if (
            grant.source_owner == int(source)
            and grant.skill_id == HAOSHI_ATTACHED
            and grant.holder == int(holder)
        ):
            return grant
    return None


def _announce(host: Any, seat: int, skill_id: str, targets: tuple[int, ...] = ()) -> None:
    """表现层公告（墨字 + 语音）：引擎有 ``announce_skill`` 才调，测试替身静默跳过。"""
    announce = getattr(host, "announce_skill", None)
    if announce is not None:
        announce(int(seat), str(skill_id), targets=tuple(int(seat) for seat in targets))


def _haoshi_plan(state: GameState, frame: Any, instance: Any) -> ActivationPlan:
    """阶段体的「自己的结束阶段 + 有别的活人」闸。

    与 ``phase_body.phase_body_activation_plans`` 同一条判据（阶段体帧的 ``source`` =
    当前回合角色）；没有其他存活角色 ⇒ 候选不产出（票面 G1）。
    """
    if frame.data.get("source") != instance.owner:
        return ActivationPlan(available=False)
    if not _haoshi_seats(state, int(instance.owner)):
        return ActivationPlan(available=False)
    return ActivationPlan()


def _haoshi_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：手写座位问 → ``attach_skill`` → 把两次机会写进 grant 的 ``payload``。"""
    del answers
    state = host.state
    owner = int(frame.data.get("skill_owner", frame.data["source"]))
    target = frame.data.get(_HAOSHI_TARGET_KEY)
    if target is None:
        seats = _haoshi_seats(state, owner)
        if not seats:
            # 候选期已经挡住（G1）；这里只是重入防御，不静默造一个目标。
            return None
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_FINISH,
            skill_id=_HAOSHI_TARGET_ASK,
            options=tuple(f"seat:{seat}" for seat in seats),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            return None
        if isinstance(answer, Pass):
            return None
        target = int(str(answer.choice).split(":", 1)[1])
        frame.data[_HAOSHI_TARGET_KEY] = target
    target = int(target)
    if not state.player(target).alive:
        return None
    host.attach_skill(
        target,
        HAOSHI_ATTACHED,
        source_skill_id=HAOSHI,
        frame=frame,
        expires_on_turn_start_of=owner,
        source_owner=owner,
    )
    grant = _haoshi_grant(state, owner, target)
    if grant is not None:
        # 每次发动刷新两次（01 的 attach 刷新已把 payload 归零；这里恢复成 2）。
        grant.payload = _HAOSHI_PAYLOAD
    return None


HAOSHI_FLOW = SkillFlow(name="shi_lusu_haoshi", steps=(), effect=_haoshi_effect)
"""【好施】的零步阶段体流水线：座位问住在 ``effect`` 里（``steps`` 只收零步）。"""


def _haoshi_user(frame: Any, step: Any) -> int | None:
    """这一步的**使用者**：逐条 ``actor`` 优先，虚拟来源那一路回落读承载帧的 ``source``。"""
    if step.actor is not None:
        return int(step.actor)
    source = frame.data.get("source")
    return None if source is None else int(source)


def _haoshi_borrowed_use(
    frame: Any, move: MoveEvent, source: int, holder: int
) -> bool:
    """这次操作里有没有「持有者**使用 / 打出**了势鲁肃的手牌」的那一步。"""
    for step in operation_steps(move):
        if step.reason is not MoveReason.USE:
            # 弃置 / 重铸 / 拼点 / 交给都不算「使用或者打出」。
            continue
        if step.from_zone.zone is not Zone.HAND:
            continue
        if step.from_zone.seat is None or int(step.from_zone.seat) != int(source):
            continue
        if step.to_zone.zone not in (Zone.PROCESSING, Zone.DISCARD):
            continue
        if _haoshi_user(frame, step) != int(holder):
            continue
        return True
    return False


def _haoshi_emptied(state: GameState, move: MoveEvent, source: int) -> bool:
    """操作末态势鲁肃的手牌为空（读派发前定格，缺省回落活状态）。"""
    frozen = hand_count_after(move, state.uid_of(source))
    if frozen is not None:
        return int(frozen) == 0
    return not state.player(source).hand


def _haoshi_trigger(
    state: GameState, frame: Any, move: MoveEvent
) -> tuple[int, int, Any] | None:
    """这次 ``MOVE_AFTER`` 对【好施】成立吗；成立返回 ``(source, holder, grant)``。

    四条因果缺一不可（票面「钩子的因果」）：
    移动形状（使用 / 打出手牌）、操使者 = 持有者、操作末态来源手牌为空、grant 还有次数。
    """
    holder = frame.data.get(MATCH_OWNER_KEY)
    if holder is None:
        holder = frame.data.get("skill_owner")
    source = frame.data.get(SKILL_SOURCE_OWNER_KEY)
    if source is None:
        source = frame.data.get("skill_owner")
    if holder is None or source is None:
        return None
    holder, source = int(holder), int(source)
    if holder == source:
        return None
    if not state.player(holder).alive or not state.player(source).alive:
        return None
    grant = _haoshi_grant(state, source, holder)
    if grant is None or int(grant.payload) <= 0:
        return None
    if not _haoshi_borrowed_use(frame, move, source, holder):
        return None
    if not _haoshi_emptied(state, move, source):
        return None
    return source, holder, grant


def _haoshi_draw_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """「前两次因此失去最后的手牌」的提交点：先减次数、再摸到三张（G7 的次序）。

    摸牌可能内联派发「获得牌后」的钩子并挂起：游标在**摸牌之前**落位，续跑既不重复减
    次数、也不重复摸；``"stay"`` 原样上抛。
    """
    del answers
    state = host.state
    move = move_event(frame)
    if move is None:
        return None
    trigger = _haoshi_trigger(state, frame, move)
    if trigger is None:
        return None
    source, _holder, grant = trigger
    key = f"{RUNNING_SKILL_KEY}:{_HAOSHI_DRAWN_KEY}:" + ",".join(
        str(card_id) for card_id in move.card_ids
    )
    if frame.data.get(key):
        # 上一次摸牌挂起了：续跑的这一步先补公告（「摸牌后」的次序不因挂起改变）。
        if frame.data.pop(_HAOSHI_ANNOUNCE_KEY, False):
            _announce(host, source, HAOSHI, (int(_holder),))
        return None
    frame.data[key] = True
    grant.payload = int(grant.payload) - 1
    missing = _HAOSHI_DRAW_TO - len(state.player(source).hand)
    if missing <= 0:
        return None
    frame.data[_HAOSHI_ANNOUNCE_KEY] = True
    control = host.draw_for_hand(frame, source, missing)
    if control == "stay":
        return "stay"
    frame.data.pop(_HAOSHI_ANNOUNCE_KEY, None)
    if control is False:
        # 两堆皆空 ⇒ 短摸即平局：不再演出一条"摸到三张"。
        return None
    _announce(host, source, HAOSHI, (int(_holder),))
    return None


HAOSHI_ATTACHED_DRAW_FLOW = SkillFlow(
    name="haoshi_draw", steps=(), effect=_haoshi_draw_effect
)
"""附随【好施】的零步流水线：``MOVE_AFTER`` 强制段（不问"是否发动"）。"""

_HAOSHI_DEF = SkillDef(
    skill_id=HAOSHI,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # 阶段体：结束阶段问一次「是否发动」，座位问在 effect 里手写。
        Hook(Timing.PHASE_FINISH, flow=HAOSHI_FLOW),
    ),
    derived_skills=(
        # 运行期目标只有一种：目标角色此刻有「势鲁肃 → 他」的记录（01 的规范读口）。
        DerivedSkill(
            HAOSHI_ATTACHED,
            targets=lambda state, source: attached_holders(
                state, source, HAOSHI, HAOSHI_ATTACHED
            ),
        ),
    ),
    requirement=_HAOSHI_REQUIREMENT,
    step_requirements={"target": _HAOSHI_TARGET_REQUIREMENT},
)
"""主【好施】的完整声明（阶段体 + 附随技能声明）。"""

_HAOSHI_ATTACHED_DEF = SkillDef(
    skill_id=HAOSHI_ATTACHED,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # 强制段：没有「是否发动」；条件不成立时 handler 自己早退（不打扰玩家）。
        Hook(
            Timing.MOVE_AFTER,
            flow=HAOSHI_ATTACHED_DRAW_FLOW,
            forced=True,
        ),
    ),
    borrowed_hand=True,
    requirement=_HAOSHI_ATTACHED_REQUIREMENT,
)
"""附随【好施】：借来的手牌声明 + 「失去最后的手牌」强制钩子。"""


# ---------------------------------------------------------------------------
# ② 缔盟：两名角色一次交换，然后二选一
# ---------------------------------------------------------------------------


def _dimeng_pair_ok(state: GameState, first: int, second: int) -> bool:
    """这一对合法吗：不同、都存活、手牌数之差 ≤ 3（票面 §2 的目标池）。"""
    if int(first) == int(second):
        return False
    if not state.player(first).alive or not state.player(second).alive:
        return False
    return abs(len(state.player(first).hand) - len(state.player(second).hand)) <= (
        _DIMENG_MAX_GAP
    )


def _dimeng_seats(state: GameState, owner: int) -> tuple[int, ...]:
    """候选座位 = 全部存活角色（**含自己**，用户 §4.3.1）。"""
    del owner
    return tuple(player.seat for player in state.players if player.alive)


def _dimeng_has_pair(state: GameState, owner: int) -> bool:
    seats = _dimeng_seats(state, owner)
    for index, first in enumerate(seats):
        for second in seats[index + 1 :]:
            if _dimeng_pair_ok(state, first, second):
                return True
    return False


def _dimeng_offers(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """候选：一条骨架；没有合法对（活人 < 2 / 不存在差 ≤ 3 的一对）⇒ 不产出。"""
    if not _can_offer(state, ctx):
        return current
    if not _dimeng_has_pair(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _dimeng_first_pool(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """第 1 步：存在合法第二人的座位（池含自己）。"""
    del frame, chosen
    seats = _dimeng_seats(state, owner)
    return tuple(
        seat
        for seat in seats
        if any(
            other != seat and _dimeng_pair_ok(state, seat, other) for other in seats
        )
    )


def _dimeng_second_pool(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """第 2 步：排除第 1 步选中的那位，且这一对合法（差 ≤ 3）。

    池依赖前序答案 ⇒ 从 :func:`~sgs.skills.flow._with_answers` 挂上的
    ``frame.data["preactivation_answers"]`` 读（清单渲染与校验器共用的唯一通道）。
    """
    del chosen
    answers = (getattr(frame, "data", {}) or {}).get("preactivation_answers") or {}
    first = answers.get("first") or ()
    if not first:
        return ()
    taken = int(first[0])
    return tuple(
        seat
        for seat in _dimeng_seats(state, owner)
        if seat != taken and _dimeng_pair_ok(state, taken, seat)
    )


def _dimeng_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：一次交换 → 交换后实时读 → 选项 1 置灰判定 → 摸牌 / 弃置。"""
    state = host.state
    owner = int(frame.data["source"])
    if not frame.data.get(_DIMENG_SWAPPED_KEY):
        first = int(tuple(answers["first"])[0])
        second = int(tuple(answers["second"])[0])
        control = host.exchange_hands(frame, first, second, actor=owner)
        if control == "stay":
            return "stay"
        frame.data[_DIMENG_PAIR_KEY] = (first, second)
        frame.data[_DIMENG_SWAPPED_KEY] = True
    pair = frame.data.get(_DIMENG_PAIR_KEY)
    if pair is None:
        pair = (int(tuple(answers["first"])[0]), int(tuple(answers["second"])[0]))
    a, b = int(pair[0]), int(pair[1])
    if frame.data.get(_DIMENG_DONE_KEY):
        return None

    if _DIMENG_X_KEY not in frame.data:
        # X = 势鲁肃已损失的体力值（交换后实时读，用户 §4.3.4）。
        frame.data[_DIMENG_X_KEY] = max(
            0, int(state.player(owner).hp_max) - int(state.player(owner).hp)
        )
    x = int(frame.data[_DIMENG_X_KEY])

    # 交换后**实时**判「谁较少」：两人相等 ⇒ 选项 1 不可执行、置灰（不是删掉）。
    counts = {a: len(state.player(a).hand), b: len(state.player(b).hand)}
    if counts[a] == counts[b]:
        fewer = None
    else:
        fewer = a if counts[a] < counts[b] else b
    if fewer is not None and not state.player(fewer).alive:
        # 交换的钩子把"较少者"打死了 ⇒ 选项 1 不可执行（置灰，而不是给死者摸牌）。
        fewer = None
    answer = host.ask_option(
        frame,
        owner,
        Timing.PHASE_PLAY_IDLE,
        skill_id=_DIMENG_CHOICE_ASK,
        options=(_DIMENG_OPTION_DRAW, _DIMENG_OPTION_DISCARD),
        optional=False,
        disabled=() if fewer is not None else (_DIMENG_OPTION_DRAW,),
        option_texts=_DIMENG_OPTION_TEXTS,
    )
    if host.suspended(answer):
        return "stay"
    if host.cancelled(answer):
        # 势鲁肃在交换的钩子里阵亡：这一问没有发生（不向死者要选项）。
        return None
    choice = str(answer.choice)
    if not frame.data.get(_DIMENG_ANNOUNCED_KEY):
        # 「执行选项效果时」的演出：选项 1 指向交换后较少的那名，选项 2 指向自己。
        frame.data[_DIMENG_ANNOUNCED_KEY] = True
        if choice == _DIMENG_OPTION_DRAW:
            # 目标 = 交换后手牌较少的那名；较少者是自己时不画目标线（只飘名）。
            _announce(host, owner, DIMENG, () if fewer in (None, owner) else (fewer,))
        elif choice == _DIMENG_OPTION_DISCARD:
            _announce(host, owner, DIMENG)
    if choice == _DIMENG_OPTION_DRAW:
        if fewer is None:
            # 引擎侧已经置灰；真走到了只能说明候选面与选项面被改岔了（fail-closed）。
            raise ValueError("【缔盟】选项 1 在两人手牌数相等时不可选（应已置灰）")
        frame.data[_DIMENG_DONE_KEY] = True
        if x <= 0:
            return None
        control = host.draw_for_hand(frame, fewer, x)
        if control == "stay":
            return "stay"
        return None

    if choice != _DIMENG_OPTION_DISCARD:
        raise ValueError(f"【缔盟】收到未知选项 {choice!r}")
    if x <= 0:
        frame.data[_DIMENG_DONE_KEY] = True
        return None
    available = tuple(
        (*state.player(owner).hand, *state.player(owner).equip)
    )
    if len(available) <= x:
        # 「不足则全弃」：不铺选牌面，整批弃置（含恰好等于 X 的情形）。
        picked = available
    else:
        picked = frame.data.get(_DIMENG_PICKED_KEY)
        if picked is None:
            chosen = host.ask_selection(
                frame,
                owner=_ASK_DIMENG_DISCARD,
                key="dimeng:discard",
                actor=owner,
                timing=Timing.PHASE_PLAY_IDLE,
                spec=SelectionSpec(
                    zones=(Zone.HAND, Zone.EQUIP), total=(x, x), optional=False
                ),
                build_face=lambda: host.selection_face(
                    owner, (Zone.HAND, Zone.EQUIP), reveal_hand=True
                ),
            )
            if host.suspended(chosen):
                return "stay"
            if host.cancelled(chosen):
                return None
            picked = tuple(chosen or ())
            frame.data[_DIMENG_PICKED_KEY] = picked
    control = _move_by_source(
        host,
        frame,
        tuple(int(card_id) for card_id in picked),
        to_zone=ZoneRef(Zone.DISCARD),
        owner=owner,
        key="dimeng:discard_move",
    )
    if control == "stay":
        return "stay"
    frame.data[_DIMENG_DONE_KEY] = True
    return None


DIMENG_FLOW = SkillFlow(
    # 流水线名全仓唯一（`tests/test_ask_points.py`）：标准鲁肃【缔盟】那份也叫 `dimeng`
    # ⇒ 势鲁肃这一份带武将前缀（2026-12-16 retro 收口；询问 id 的 `<name>:<步骤>` 随之变，
    # 只影响本技能自己的询问标识）。
    name="shi_lusu_dimeng",
    steps=(
        PickSeats(lo=1, hi=1, pool=_dimeng_first_pool, optional=False, key="first"),
        PickSeats(lo=1, hi=1, pool=_dimeng_second_pool, optional=False, key="second"),
    ),
    effect=_dimeng_effect,
)
"""【缔盟】的两步流水线：选第一名 → 选第二名（不同）→ 交换 + 选项 + 弃置住 effect。"""

_DIMENG_DECL = ActiveSkill(
    SHI_LUSU,
    "dimeng",
    _dimeng_offers,
    flow=DIMENG_FLOW,
    preactivated=True,
    requirement=(
        "出牌阶段限一次，你可以选择两名手牌数之差小于等于3的角色交换手牌，然后你选择"
        "一项：1.交换后手牌数较少的角色摸X张牌（X为你已损失的体力值）；2.弃置X张牌"
        "（不足则全弃）"
    ),
    step_requirements={
        "first": "选择两名角色（第一名）",
        "second": "选择两名角色（第二名，不能与第一名相同）",
    },
)
"""【缔盟】的 A 族声明（翻预发动：两步座位清单）。"""

_DIMENG_DEF = SkillDef(
    skill_id=DIMENG,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    modifiers=(Modifier(ModifierPoint.CANDIDATES, _dimeng_offers),),
    requirement=_DIMENG_DECL.requirement,
    step_requirements=dict(_DIMENG_DECL.step_requirements or {}),
    preactivated=True,
    # 声明级**发动**流水线：A 族的 `flow` 由 `ACTIVE_SKILLS` 派生，本声明不在那张表里，
    # 故必须挂在定义上才会进 `preactivation.FLOWS`（清单 / 校验 / 预览三条路共用）。
    flow=DIMENG_FLOW,
)
"""【缔盟】的 ``SkillDef``（与 A 族同一份候选挂点；声明主体仍住 ``_DIMENG_DECL``）。"""

DIMENG_ACTIVATION = _activation_handler(_DIMENG_DECL)
"""【缔盟】的发动回调（由 ``catalog.py`` 末尾登记进 ``ACTIVATIONS``）。"""


def bingshi_lusu_activation_plans() -> dict[str, Any]:
    """【好施】的发动形态：技能持有者就是当前回合角色才 ``available``。"""

    def plan(state: GameState, frame: Any, instance: Any) -> ActivationPlan:
        return _haoshi_plan(state, frame, instance)

    return {HAOSHI: plan}


def bingshi_lusu_skill_definitions() -> tuple[SkillDef, ...]:
    """势鲁肃的两条武将技能 + 一条附随技能定义（由 ``CATALOG`` 末尾并入）。"""
    return (_HAOSHI_DEF, _HAOSHI_ATTACHED_DEF, _DIMENG_DEF)

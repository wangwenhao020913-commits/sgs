"""始计篇-严包·皇甫嵩（huangfusong 票 01）：讨乱 / 势击 / 整军。

用户 2026-12-02 的裁定见 `.scratch/shiji-yan-huangfusong/`：``spec.md``（来源与逐字文本）、
``issues/01-huangfusong.md``（六问与询问剧本）、``issues/02-zhongzhi-panding.md``（终止判定）、
``issues/03-zhengsu.md``（整肃机制与组件）。

本模块只放**这三条技能**；两个新机制的引擎面在别处：

- **终止判定** = ``src/sgs/timing/enum.py`` 的 ``JUDGE_CARD_EFFECT`` +
  ``steps.judge_effective`` + ``Engine.terminate_judgment``（票 02）；
- **整肃** = ``src/sgs/skills/zhengsu.py``（票 03）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Color, SkillType, Suit, color_of_suit, hero_skill_id
from sgs.effects import CarrierKind, DamageNature, locate
from sgs.state import MoveReason, Zone, ZoneRef
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
    BadgeKind,
    ActivationPlan,
    Hook,
    SkillDef,
    mark_skill_used_this_turn,
    skill_used_this_turn,
)
from .flow import FlowAnswers, PickOption, SkillFlow
from .zhengsu import (
    ZHENGJUN_FLOW,
    ZHENGJUN_REQUIREMENT,
    ZHENGJUN_REWARD_FLOW,
    _zhengjun_condition,
    _zhengjun_reward_condition,
)
from .virtual import pure_virtual_card

__all__ = [
    "HUANGFUSONG",
    "SHIJI",
    "SHIJI_FLOW",
    "ZHENGJUN",
    "TAOLUAN",
    "TAOLUAN_FLOW",
    "TAOLUAN_GAIN",
    "TAOLUAN_SLASH",
    "huangfusong_activation_plans",
    "huangfusong_skill_definitions",
]

HUANGFUSONG = "huangfusong"
"""武将 id（数据面 ``heroes.shiji_yan.json`` 的条目）。"""

TAOLUAN = hero_skill_id(HUANGFUSONG, "taoluan")
SHIJI = hero_skill_id(HUANGFUSONG, "shiji")
ZHENGJUN = hero_skill_id(HUANGFUSONG, "zhengjun")
TAOLUAN_GAIN = "taoluan:gain"
TAOLUAN_SLASH = "taoluan:slash"
"""二选一的选项 id（选项文本在 ``SkillDef.step_requirements`` 与 `options.js` 里）。"""


# ---------------------------------------------------------------------------
# 讨乱：判定牌生效时（JUDGE_CARD_EFFECT）——终止此次判定 + 二选一
# ---------------------------------------------------------------------------

_TAOLUAN_REQUIREMENT = (
    "每回合限一次，当一名角色的判定牌生效时，若结果为♠，你可以终止此次判定并选择一项："
    "1.获得此牌；2.若该角色不为你，视为对其使用一张无距离且无次数限制的火【杀】。"
)


def _taoluan_plan(state: Any, frame: Any, instance: Any) -> ActivationPlan:
    """发动形态：判定结果是 **♠** ∧ 本回合**还没发动过**（"每回合限一次"）。

    判据全落在 ``available`` 上（照【颂威】的姿态）：花色不对 / 本回合已用 ⇒ 实例不进候选、
    连"是否发动"都不问。判定牌读 ``judge_card``——改判之后就是**新牌**（改判窗口在本时点
    之前，规则 §3.3 L171→L173）。
    """
    owner = int(instance.owner)
    card = frame.data.get("judge_card")
    if card is None or card.suit != Suit.SPADE.value:
        return ActivationPlan(available=False)
    if skill_used_this_turn(state, owner, TAOLUAN):
        return ActivationPlan(available=False)
    return ActivationPlan(optional=True)


def _taoluan_options(
    state: Any, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """选项闭集：被判定者**不是你**时两项；是你时**只留一项**（用户 2026-12-02 Q2）。"""
    del state, answers
    subject = frame.data.get("subject")
    if subject is None or int(subject) == owner:
        return (TAOLUAN_GAIN,)
    return (TAOLUAN_GAIN, TAOLUAN_SLASH)


def _taoluan_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """提交点：**先终止此次判定**，再执行选中的那一项。

    终止落在判定帧的私有位上（``Engine.terminate_judgment``）：后续「生效后」整段不执行、
    判定结果不生效——对延时锦囊就是"牌不生效、仍挂在判定区"。判定牌的去向：
    选项 1 搬进手牌（``PUT``），否则由 ``judge_finish`` 照常收尾进弃牌堆（``force`` 压过
    【慧识】的 ``keep_card``）。
    """
    owner = int(frame.data["skill_owner"])
    mark_skill_used_this_turn(host.state, owner, TAOLUAN)
    choice = str(answers["choice"])
    card = frame.data.get("judge_card")
    host.terminate_judgment(frame)
    if card is None:
        return None
    if choice == TAOLUAN_GAIN:
        if locate(host.state, card.card_id) == ZoneRef(Zone.HAND, owner):
            return None
        control = host.move_in_frame(
            frame,
            (card,),
            to_zone=ZoneRef(Zone.HAND, owner),
            reason=MoveReason.PUT,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
        return None
    subject = frame.data.get("subject")
    if subject is None:
        return None
    target = int(subject)
    if target == owner or not host.state.player(target).alive:
        return None
    # 「无距离且无次数限制」：目标**固定**（不做目标询问 ⇒ 不经距离判据），``counts=False``
    # 让这一张不进【杀】的次数记账。
    fire_slash = pure_virtual_card(host.state, "fire_slash")
    host.start_use(
        fire_slash,
        source=owner,
        targets=(target,),
        use_timing=Timing.JUDGE_CARD_EFFECT,
        counts=False,
    )
    return None


TAOLUAN_FLOW = SkillFlow(
    name="taoluan",
    steps=(PickOption(options=_taoluan_options, optional=False, key="choice"),),
    effect=_taoluan_effect,
)
"""【讨乱】一步流水线：二选一 → 终止判定 + 执行所选（零步的终止由 effect 自己做）。"""


# ---------------------------------------------------------------------------
# 势击：对其他角色造成属性伤害时——观看其手牌、弃置其中红牌、摸等量
# ---------------------------------------------------------------------------

_SHIZI_REQUIREMENT = (
    "当你对其他角色造成属性伤害时，若你的手牌数不为全场唯一最大，你可以观看该角色的"
    "手牌并弃置其中的红色牌，然后你摸等量的牌。"
)

_ASK_SHIJI_VIEW = "hero.huangfusong.shiji.view"
"""观看窗口的询问标识。

用户 2026-12-02 报障：`SELECT_CARDS` 的"空提交"在界面上点不动 ⇒ 改成**单选选项询问**
（``SELECT_OPTION`` + ``revealed``）：弹窗里铺目标整副手牌，底下只有一个「观看完毕」按钮，
点它就是提交、关窗、进入弃牌那一步。
"""

SHIJI_VIEW_OK = "shiji:ok"
"""观看窗唯一的按钮（中文标签在 ``options.js`` 的 ``OPTION_LABELS``）。"""

_SHIJI_STAGE = "shiji_stage"
_SHIJI_COUNT = "shiji_count"
"""帧私有游标：``view``（观看窗）→ ``discard``（弃红牌）→ ``draw``（摸等量）。"""


def _shiji_hand_counts(state: Any) -> dict[int, int]:
    return {player.seat: len(player.hand) for player in state.players if player.alive}


def _shiji_unique_max(state: Any, owner: int) -> bool:
    """``owner`` 的手牌数是否为**全场唯一最大**（严格大于其余每名存活角色）。"""
    counts = _shiji_hand_counts(state)
    mine = counts.get(owner, 0)
    return all(counts[seat] < mine for seat in counts if seat != owner)


def _shiji_condition(host: Any, frame: Any) -> bool:
    """触发条件：**自己**造成的**属性**伤害 ∧ 目标不是自己 ∧ 非唯一最大 ∧ 目标有手牌。

    「目标有手牌」是【观看】的前置条件（账本「观看手牌的前置条件」；用户 2026-12-02 Q3
    确认"不满足观看手牌的前置条件所以无法触发"）。属性 = 帧上的 ``nature``（火 / 雷），
    不读牌面——与「连环传导」一节同姿态。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    nature = frame.data.get("nature")
    if nature not in (DamageNature.FIRE, DamageNature.THUNDER):
        return False
    target = frame.data.get("target")
    if target is None or int(target) == int(owner):
        return False
    state = host.state
    seat = int(target)
    if not state.player(seat).alive or not state.player(seat).hand:
        return False
    return not _shiji_unique_max(state, int(owner))


def _shiji_reds(host: Any, target: int) -> tuple[int, ...]:
    return tuple(
        card_id
        for card_id in host.state.player(target).hand
        if color_of_suit(host.state.card(card_id).suit) is Color.RED
    )


def _shiji(host: Any, frame: Any) -> Any:
    """段机：观看窗（唯一的"提交"）→ 弃置全部红牌 → 摸等量。

    「弃置其中的红色牌」= **全部**红牌（不是任意张、也不是选择），故看完就整批搬走；
    搬牌会内联派发"失去牌后"，游标落在搬牌**之前**，续跑不重搬。
    """
    owner = int(frame.data["skill_owner"])
    target = int(frame.data["target"])
    stage = frame.data.get(_SHIJI_STAGE)
    if stage is None:
        stage = "view"
    if stage == "view":
        hand = tuple(host.state.player(target).hand)
        if not hand:
            return None
        answer = host.ask_option(
            frame,
            owner,
            Timing.DAMAGE_DEAL,
            skill_id=_ASK_SHIJI_VIEW,
            options=(SHIJI_VIEW_OK,),
            optional=False,
            revealed=tuple(host.state.refs(hand)),
        )
        if host.suspended(answer):
            return "stay"
        frame.data[_SHIJI_STAGE] = "discard"
        stage = "discard"
    if stage == "discard":
        reds = _shiji_reds(host, target)
        frame.data[_SHIJI_STAGE] = "draw"
        frame.data[_SHIJI_COUNT] = len(reds)
        if reds:
            control = host.move_in_frame(
                frame,
                host.state.refs(reds),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=target,
                actor=owner,
            )
            if control == "stay":
                return "stay"
        stage = "draw"
    count = int(frame.data.get(_SHIJI_COUNT, 0))
    frame.data[_SHIJI_STAGE] = "done"
    if count <= 0:
        return None
    control = host.draw_for_hand(frame, owner, count)
    if control == "stay":
        return "stay"
    return None


SHIJI_FLOW = SkillFlow(name="shiji", steps=(), effect=lambda host, frame, answers: _shiji(host, frame))
"""【势击】零步流水线：观看 / 弃牌 / 摸牌都在回调里（没有任何步骤询问）。"""


# ---------------------------------------------------------------------------
# 技能声明
# ---------------------------------------------------------------------------


def huangfusong_skill_definitions() -> tuple[SkillDef, ...]:
    """皇甫嵩两条已落地的技能声明（讨乱 / 势击）。

    **【整军】不在本切片**：它要的整肃机制 + 「整肃-擂进」组件住裁定票
    ``03-zhengsu.md``（机制 + 新 UI 能力），按票面顺序后落——票 01 的「摘出记录」已登记。
    """
    return (
        SkillDef(
            skill_id=TAOLUAN,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=(Hook(Timing.JUDGE_CARD_EFFECT, flow=TAOLUAN_FLOW),),
            requirement=_TAOLUAN_REQUIREMENT,
            step_requirements={
                "choice": (
                    "选择一项：1. 获得此牌；2. 若该角色不为你，视为对其使用一张无距离且"
                    "无次数限制的火【杀】"
                )
            },
        ),
        SkillDef(
            skill_id=ZHENGJUN,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            badge=BadgeKind.ZHENGSU,
            hooks=(
                Hook(
                    Timing.PHASE_PLAY_START,
                    flow=ZHENGJUN_FLOW,
                    condition=_zhengjun_condition,
                ),
                # 自己的奖励是**强制**的（牌面「你获得」没有「可以」）⇒ forced：不问"是否发动"，
                # 结算段里的两问才是询问（奖励二选一 / 是否给别人）。
                Hook(
                    Timing.PHASE_DISCARD_END,
                    flow=ZHENGJUN_REWARD_FLOW,
                    condition=_zhengjun_reward_condition,
                    forced=True,
                ),
            ),
            requirement=ZHENGJUN_REQUIREMENT,
            step_requirements={
                "choice": "选择一项整肃：擂进 / 变阵 / 鸣止",
            },
        ),
        SkillDef(
            skill_id=SHIJI,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=(Hook(Timing.DAMAGE_DEAL, flow=SHIJI_FLOW, condition=_shiji_condition),),
            requirement=_SHIZI_REQUIREMENT,
        ),
    )


def huangfusong_activation_plans() -> dict[str, Any]:
    """【讨乱】的发动形态：♠ ∧ 本回合未发动（花色 / 次数都在 ``available`` 上挡）。"""
    return {TAOLUAN: _taoluan_plan}

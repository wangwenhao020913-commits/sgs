"""始计篇-严包：皇甫嵩（讨乱 / 势击 / 整军）+ 朱儁（拒降 / 厚俸）。

用户 2026-12-02 的裁定见 `.scratch/shiji-yan-huangfusong/`（皇甫嵩，``spec.md`` / ``issues/01``
/ ``issues/02-zhongzhi-panding.md`` / ``issues/03-zhengsu.md``）与
`.scratch/shiji-yan-zhujun/`（朱儁，``spec.md`` / ``issues/01``–``04``）。

本模块只放**武将技能**；新机制的引擎面在别处：

- **终止判定** = ``src/sgs/timing/enum.py`` 的 ``JUDGE_CARD_EFFECT`` +
  ``steps.judge_effective`` + ``Engine.terminate_judgment``（huangfusong 票 02）；
- **整肃** = ``src/sgs/skills/zhengsu.py``（huangfusong 票 03；zhujun 票 02 起 = 座位标记 +
  两条标记自身效果，本模块的整军 / 厚俸只负责**授予**）；
- **濒死嵌套护栏** = ``Engine.near_death_active_for`` + ``steps.near_death_after`` 的
  ``settled`` / 死亡闸（zhujun 票 04）。

【佯解】不在这里：它是 A 族主动技，声明与回调必须住 :mod:`sgs.skills.active`
（``ACTIVATIONS`` 的闭集），与【驱虎】同处一行。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Color, SkillType, Suit, color_of_suit, hero_skill_id
from sgs.effects import (
    CarrierKind,
    DamageNature,
    locate,
    targets_within_attack_range,
)
from sgs.state import FrameKind, MoveReason, Zone, ZoneRef
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
    ActivationPlan,
    Hook,
    SkillDef,
    mark_skill_used_this_turn,
    mark_round_skill_used,
    round_skill_uses,
    skill_used_this_turn,
)
from .flow import FlowAnswers, PickOption, SkillFlow
from .zhengsu import (
    HOUFENG,
    HOUFENG_FLOW,
    HOUFENG_REQUIREMENT,
    ZHENGJUN,
    ZHENGJUN_FLOW,
    ZHENGJUN_REQUIREMENT,
    ZHENGSU_DESCRIPTIONS,
    _CHOICE_WORDING,
    _zhengjun_condition,
    available_kinds,
)
from .virtual import pure_virtual_card

__all__ = [
    "HUANGFUSONG",
    "HOUFENG",
    "HOUFENG_FLOW",
    "JUJIANG",
    "JUJIANG_FLOW",
    "SHIJI",
    "SHIJI_FLOW",
    "ZHENGJUN",
    "TAOLUAN",
    "TAOLUAN_FLOW",
    "TAOLUAN_GAIN",
    "TAOLUAN_SLASH",
    "ZHUJUN",
    "huangfusong_activation_plans",
    "huangfusong_skill_definitions",
    "zhujun_activation_plans",
    "zhujun_skill_definitions",
]

HUANGFUSONG = "huangfusong"
"""武将 id（数据面 ``heroes.shiji_yan.json`` 的条目）。"""

ZHUJUN = "zhujun"
"""朱儁的武将 id（同一份数据文件的第二个条目；zhujun 票 01）。"""

TAOLUAN = hero_skill_id(HUANGFUSONG, "taoluan")
SHIJI = hero_skill_id(HUANGFUSONG, "shiji")
JUJIANG = hero_skill_id(ZHUJUN, "jujiang")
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

_SHIJI_VIEW_STEP = "hero.huangfusong.shiji.view"
"""观看窗口的询问标识（``SELECT_OPTION`` 的 ``skill_id``）。

用户 2026-12-02 报障：`SELECT_CARDS` 的"空提交"在界面上点不动 ⇒ 改成**单选选项询问**
（``SELECT_OPTION`` + ``revealed``）：弹窗里铺目标整副手牌，底下只有一个「观看完毕」按钮，
点它就是提交、关窗、进入弃牌那一步。

**名字不带 ``_ASK_`` 前缀**（背水批·票 04）：`tests/test_ask_points.py` 的
"声明 == 发现"把 `_ASK_*` 定义为**手写 ``ask_selection`` 的位置常量**；这一格是
``ask_option(skill_id=…)`` 的选项步标识，不是选牌询问的位置。旧名 ``_ASK_SHIJI_VIEW``
让那条用例判红（只有声明、没有 ask_selection 调用点）。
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
            skill_id=_SHIJI_VIEW_STEP,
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
# 朱儁·拒降：其他角色脱离濒死状态时（NEAR_DEATH_AFTER + 存活）——造成 1 点伤害
#
#     拒降　限定技，当其他角色脱离濒死状态时，你可以对其造成1点伤害。
#
# 「脱离濒死状态时」不是一个官方时机（zhujun 票 04 的一手查证：2018 规则集第四章 N 的濒死
# 事件只有 进入时 / 进入后 / 处于时 / **濒死结算结束后** 四个，没有「脱离时」）⇒ 映射到既有
# `Timing.NEAR_DEATH_AFTER` + `hp > 0` 的存活条件（**用户 2026-12-02 选读法 A**），不新增
# 枚举位。**只看 `alive` 是错的**：没救回的角色在这一步 `alive` 仍为真（`enter_death` 在
# 派发**之后**才落 `alive=False`），只有 `hp > 0` 才是"真的脱离"。
#
# 同票还落了两道护栏（用户签：**明确偏离官方移动版**的改进）：濒死中再受伤不重开新的一幕
# （`life_decrease_trigger_near_death` 读 `Engine.near_death_active_for`）、死亡入口加
# 「目标仍活着」的闸（`steps.near_death_after`）——拒降把刚救回的人再打回 0 时，同一个死者
# 因此只进一次 DEATH 帧。
# ---------------------------------------------------------------------------

_JUJIANG_REQUIREMENT = "限定技，当其他角色脱离濒死状态时，你可以对其造成 1 点伤害。"


def _jujiang_condition(host: Any, frame: Any) -> bool:
    """别的角色 ∧ 真的脱离（``hp > 0``；未救回时 ``alive`` 仍为真，不能只看它）。

    「其他角色」是关于**别人**的条件（与【行殇】/【送丧】同一类），故换一个持有者也照样
    成立——它不自校持有者，只自校"不是自己"（`tests/test_hero_catalog.py` 的豁免表登记）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    target = frame.data.get("target")
    if owner is None or target is None:
        return False
    if int(target) == int(owner):
        return False
    player = host.state.player(int(target))
    return bool(player.alive) and player.hp > 0


def _jujiang(host: Any, frame: Any) -> Any:
    """对其造成 1 点伤害（来源 = 朱儁、无渠道牌、无属性）——照 ``_quhu_burn`` 的帧形状。"""
    owner = int(frame.data["skill_owner"])
    target = int(frame.data["target"])
    if not host.state.player(target).alive:
        return None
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
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    return None


JUJIANG_FLOW = SkillFlow(
    name="jujiang", steps=(), effect=lambda host, frame, answers: _jujiang(host, frame)
)
"""【拒降】的零步流水线：唯一的"是否发动"由钩子问，效果是一个 DAMAGE 帧。"""


# ---------------------------------------------------------------------------
# 朱儁·厚俸：一名角色的出牌阶段开始时（其在我攻击范围内）——令其选一项整肃
#
#     厚俸　每轮限一次，一名角色的出牌阶段开始时，若其在你攻击范围内，你可以令其选择一项
#           "整肃"，然后本回合的弃牌阶段结束后，若"整肃"未失败，你与其均获得"整肃"奖励。
#
# 三条用户裁定（2026-12-02）：① 受赠者是**别的**角色、且必须**在朱儁攻击范围内**（官方
# 2018 第三章「角色不在自己的攻击范围内」⇒ 不含自己）；② **选整肃的人是朱儁**（应答者 =
# 授予者，流水线步骤的 `actor` 取缺省 ⇒ owner）；③ 「每轮限一次」= **发动即计数**
# （`mark_round_skill_used` 在挂标记时落，不等整肃成功）。
#
# 结算 = 标记自身效果 `hero.zhujun.houfeng_mark`（与整军的奖励段同座位同时机同档 ⇒ 两条都
# 成功时由玩家选先后）。
# ---------------------------------------------------------------------------

def _houfeng_condition(host: Any, frame: Any) -> bool:
    """轮到的**不是**自己 ∧ 其在你攻击范围内 ∧ 本轮还没发动过 ∧ 其还有能选的整肃项。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    turn = host.state.turn_seat
    if turn is None or int(turn) == owner:
        return False
    target = host.state.player(int(turn))
    if not target.alive:
        return False
    if round_skill_uses(host.state, owner, HOUFENG) >= 1:
        return False
    if int(turn) not in targets_within_attack_range(host.state, owner):
        return False
    return bool(available_kinds(target))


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
        # 【整军】（huangfusong 票 03；zhujun 票 02 改成"授予一枚标记"）：
        # **只留出牌阶段开始的选项步**——奖励段已挪到标记自身效果
        # `hero.huangfusong.zhengjun_mark`（同一座位同时机同档 ⇒ 与厚俸合成"先结哪一条"的
        # 面）；组件（`BadgeKind.ZHENGSU`）也随之声明在**效果定义**上，因为标签画在标记
        # 持有者的座位上（授予者身上没有）。
        SkillDef(
            skill_id=ZHENGJUN,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=(
                Hook(
                    Timing.PHASE_PLAY_START,
                    flow=ZHENGJUN_FLOW,
                    condition=_zhengjun_condition,
                ),
            ),
            requirement=ZHENGJUN_REQUIREMENT,
            step_requirements={"choice": _CHOICE_WORDING},
            # zhujun 票 03：三选一改成"带解释的弹窗"——每行的解释与座位标签的悬浮说明
            # 是**同一份**数据（`ZHENGSU_DESCRIPTIONS`），不抄第二份。
            option_descriptions=ZHENGSU_DESCRIPTIONS,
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


def zhujun_skill_definitions() -> tuple[SkillDef, ...]:
    """朱儁两条**钩子型**技能的声明（拒降 / 厚俸）。

    【佯解】不在这里：它是 A 族主动技，声明住 :mod:`sgs.skills.active` 的 ``ACTIVATIONS``
    （与【驱虎】同一行；A 族的候选挂点、流水线登记、预发动清单都只认那张闭集表）。
    """
    return (
        SkillDef(
            skill_id=JUJIANG,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.LIMITED,
            hooks=(
                Hook(
                    Timing.NEAR_DEATH_AFTER,
                    condition=_jujiang_condition,
                    flow=JUJIANG_FLOW,
                ),
            ),
            requirement=_JUJIANG_REQUIREMENT,
        ),
        # 【厚俸】（zhujun 票 01 §3）：出牌阶段开始的**选项步**（应答者 = 朱儁）+ 标记自身
        # 效果的奖励段。`per_round_limit=True` 让轮次变化进记录流（`round_limit_present`
        # 的唯一判据），次数本身由 `_houfeng_condition` 读、`_houfeng_effect` 落。
        SkillDef(
            skill_id=HOUFENG,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            per_round_limit=True,
            hooks=(
                Hook(
                    Timing.PHASE_PLAY_START,
                    flow=HOUFENG_FLOW,
                    condition=_houfeng_condition,
                ),
            ),
            requirement=HOUFENG_REQUIREMENT,
            step_requirements={"choice": _CHOICE_WORDING},
            option_descriptions=ZHENGSU_DESCRIPTIONS,
        ),
    )


def zhujun_activation_plans() -> dict[str, Any]:
    """朱儁的发动形态表（今天为空：【佯解】的候选由 A 族自己的 offer 回调追加）。"""
    return {}

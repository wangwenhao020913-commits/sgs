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
    behavior_for,
    is_slash,
    locate,
    targets_within_attack_range,
)
from sgs.state import FrameKind, MoveReason, SelectionSpec, Slot, SlotKind, Zone, ZoneRef
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
    ActivationPlan,
    Hook,
    SkillDef,
    instance_key,
    mark_skill_used_this_turn,
    mark_round_skill_used,
    resolve_instances,
    round_skill_uses,
    skill_used_this_turn,
)
from .flow import FlowAnswers, PickOption, SkillFlow, option_seat, seat_choice
from .move_after import move_event, operation_steps
from .phase_body import PhaseBodySkill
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
    "JIANGQIN",
    "JIANYI",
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
    "jiangqin_skill_definitions",
    # 神姜维（shiji-yan-shenjiangwei 票 01）
    "HUITIAN",
    "HUITIAN_FLOW",
    "SHENPEI",
    "SHENPEI_FLOW",
    "SHEN_JIANGWEI",
    "TIANTAO",
    "TIANTAO_FLOW",
    "TIANTAO_HAND",
    "TIANTAO_EQUIP",
    "TIANTAO_JUDGE",
    "TIANTAO_OPTION_TEXTS",
    "shen_jiangwei_activation_plans",
    "shen_jiangwei_skill_definitions",
]

HUANGFUSONG = "huangfusong"
"""武将 id（数据面 ``heroes.shiji_yan.json`` 的条目）。"""

ZHUJUN = "zhujun"
"""朱儁的武将 id（同一份数据文件的第二个条目；zhujun 票 01）。"""

JIANGQIN = "jiangqin"
"""蒋钦的武将 id（同一份数据文件的第四个条目；shiji-yan-jiangqin 票 01）。"""

TAOLUAN = hero_skill_id(HUANGFUSONG, "taoluan")
SHIJI = hero_skill_id(HUANGFUSONG, "shiji")
JUJIANG = hero_skill_id(ZHUJUN, "jujiang")
JIANYI = hero_skill_id(JIANGQIN, "jianyi")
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


# ---------------------------------------------------------------------------
# 神姜维（始计篇-严包；shiji-yan-shenjiangwei 票 01）
#
#     星魂　出牌阶段限一次，你可以观看牌堆顶的五张牌…（A 族，住 `active.py`）
#     天涛　锁定技，结束阶段，你选择一个区域并弃置其中所有牌，然后依次弃置任意名其他角色
#           相同区域的各一张牌。若如此做，你与这些角色中所有未因此弃置【杀】的角色各失去
#           1 点体力。
#     神霈　限定技，当你进入濒死状态时，你可以回复X点体力（X为你本局游戏进入过濒死状态的
#           次数），然后对一名其它角色造成等量点雷电伤害并获得技能"回天"。
#     ☆回天　一名体力值大于你的其他角色回合结束时，你可摸一张牌并执行一个额外的回合；
#           每轮开始时，若你发动过此技能，你死亡
#
# 【星魂】不在这里：它是 A 族主动技，声明与回调必须住 :mod:`sgs.skills.active`
# （`ACTIVATIONS` 的闭集与 `deck_arrange` 的透传都只认那张表）。
#
# 用户 2026-12-04 的签字（Q1–Q13 逐字见 `.scratch/shiji-yan-shenjiangwei/spec.md` §0.1）与
# 本票的三条注意都在各段注释里逐条落到代码：天涛的失体力范围取**移动版**读法（弃 0 张不失，
# 偏离 OL 文本 = 账本 L2）、神霈不能电自己（Q6=A = L5）、回天的死亡由**回天自己派发**
# （失效 / 失去 ⇒ 不死亡 = L4）。
# ---------------------------------------------------------------------------

SHEN_JIANGWEI = "shen_jiangwei"
"""神姜维的武将 id（数据面 ``heroes.shiji_yan.json`` 的第三个条目）。"""

TIANTAO = hero_skill_id(SHEN_JIANGWEI, "tiantao")
SHENPEI = hero_skill_id(SHEN_JIANGWEI, "shenpei")
HUITIAN = hero_skill_id(SHEN_JIANGWEI, "huitian")
"""三条技能的 id（☆【回天】由数据侧的 ``granted_by: "shenpei"`` 标记「只有获得才有」）。"""

_TIANTAO_ZONE_ASK = f"{TIANTAO}:zone"
_TIANTAO_SEAT_ASK = f"{TIANTAO}:seat"
"""逐座询问的 ``skill_id`` 前缀（实际发的带序号 ``tiantao:seat:<i>``；投影的 ``_step_wording``
剥掉序号段命中 ``seat`` 那一行文案）。"""
_ASK_TIANTAO_CARD = "tiantao:card"
"""逐座选牌那几问的**询问位置**（帧内缓存按 `(owner, key)` 分桶；座位带在 `key` 上）。

名字带 `_ASK_` 前缀是 `tests/test_ask_points.py` 的机械闸要求（手写 `ask_selection` 的位置
只能是模块级常量）。"""

TIANTAO_HAND = "tiantao:hand"
TIANTAO_EQUIP = "tiantao:equip"
TIANTAO_JUDGE = "tiantao:judge"
"""三区选项的 id（**中文唯一真源**在 ``options.js:OPTION_LABELS``，引擎侧用
:data:`TIANTAO_OPTION_TEXTS` 逐字同文下发 —— 两处都要有，`tests/test_web.py` 机械对齐）。"""

TIANTAO_OPTION_TEXTS: dict[str, str] = {
    TIANTAO_HAND: "手牌区",
    TIANTAO_EQUIP: "装备区",
    TIANTAO_JUDGE: "判定区",
}
"""三区选项的**显示文本**（与 ``options.js:OPTION_LABELS`` 逐字一致）。"""

_TIANTAO_ZONES: dict[str, Zone] = {
    TIANTAO_HAND: Zone.HAND,
    TIANTAO_EQUIP: Zone.EQUIP,
    TIANTAO_JUDGE: Zone.JUDGE,
}
"""选项 id → 区域（三区恒可选，用户注意 ②：自己的该区空着也照样能选）。"""

_TIANTAO_STAGE = "tiantao_stage"
_TIANTAO_ZONE = "tiantao_zone"
_TIANTAO_OWN = "tiantao_own"
_TIANTAO_SEATS = "tiantao_seats"
_TIANTAO_DISCARDED = "tiantao_discarded"
_TIANTAO_HP_DONE = "tiantao_hp_done"
"""帧私有游标：段机 + 自己弃掉的牌 + 选中的座位（**顺序即语义**）+ 逐座弃置结果 + 失体力
段已经压过帧。"""

_TIANTAO_REQUIREMENT = (
    "锁定技，结束阶段，你选择一个区域并弃置其中所有牌，然后依次弃置任意名其他角色相同"
    "区域的各一张牌。若如此做，你与这些角色中所有未因此弃置【杀】的角色各失去1点体力"
)


def _tiantao_zone_ids(state: Any, seat: int, zone: Zone) -> tuple[int, ...]:
    """座位 ``seat`` 在 ``zone`` 里的牌（手牌 / 装备 / 判定三区，顺序同状态里的原序）。"""
    player = state.player(seat)
    if zone is Zone.HAND:
        return tuple(player.hand)
    if zone is Zone.EQUIP:
        return tuple(player.equip)
    return tuple(player.judge)


def _tiantao_own_finish(host: Any, frame: Any) -> bool:
    """「自己的结束阶段」：帧 ``source`` = 当前回合角色（`_dispatch_phase_body` 写）。

    阶段体自带的那道闸（``phase_body_activation_plans``）在这里是**同一条判据**——
    声明住本模块不走 `PHASE_BODY_SKILLS` 那张表，故闸写进计划（见
    :func:`shen_jiangwei_activation_plans`）与条件两处，读同一个值。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    return owner is not None and frame.data.get("source") == int(owner)


def _tiantao_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """段机：选区域（三项恒可选）→ 弃自己整区 → 逐座选人（「放弃」收尾）→ 逐座弃一张 →
    「你 → 选 1 → 选 2 …」逐人失去 1 点体力。

    失体力判据（用户注意 ② / Q7=A / 账本 L2，**偏离 OL 文本**）：该角色**因此弃了牌** ∧
    该批牌里**没有【杀】**。弃 0 张 ⇒ 不失（自己区空、目标区在结算中变空都按 0 张算）。
    """
    state = host.state
    owner = int(frame.data["skill_owner"])
    stage = frame.data.get(_TIANTAO_STAGE, "zone")
    if stage == "zone":
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_FINISH,
            skill_id=_TIANTAO_ZONE_ASK,
            options=(TIANTAO_HAND, TIANTAO_EQUIP, TIANTAO_JUDGE),
            optional=False,
            option_texts=TIANTAO_OPTION_TEXTS,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            return None
        frame.data[_TIANTAO_ZONE] = str(answer.choice)
        frame.data[_TIANTAO_STAGE] = "self"
        stage = "self"
    zone = _TIANTAO_ZONES[str(frame.data[_TIANTAO_ZONE])]
    if stage == "self":
        own = _tiantao_zone_ids(state, owner, zone)
        frame.data[_TIANTAO_OWN] = own
        # 游标**先落再搬**：搬牌会内联派发"失去牌后"（连营 / 枭姬一类）并可能挂起。
        frame.data[_TIANTAO_STAGE] = "seats"
        if own:
            control = host.move_in_frame(
                frame,
                state.refs(own),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=owner,
                actor=owner,
            )
            if control == "stay":
                return "stay"
        stage = "seats"
    if stage == "seats":
        # 目标池 = 该区**有牌**的其它存活角色；池空 ⇒ 整段"然后"跳过（不询问）。
        # **一次选齐 + 保留点击序**（bug-batch 票 13）：旧口径是逐座发问（第一问不给
        # 「放弃」、其后每问带），玩家要连点多次；现在一问给整池，`lo=1` = 至少 1 名、
        # `hi` = 池大小 = 最多全选，答案的次序就是弃牌 / 失体力的结算序。
        pool = tuple(
            player.seat
            for player in state.players
            if player.alive
            and player.seat != owner
            and _tiantao_zone_ids(state, player.seat, zone)
        )
        picked_seats: tuple[int, ...] = tuple(frame.data.get(_TIANTAO_SEATS, ()))
        if not picked_seats and pool:
            answer = host.ask_seats(
                frame,
                owner,
                Timing.PHASE_FINISH,
                # 与旧第一问同名（`:0`）：帧内答案缓存键不变，挂起续跑照旧命中。
                skill_id=f"{_TIANTAO_SEAT_ASK}:0",
                pool=pool,
                lo=1,
                hi=len(pool),
                optional=False,
                ordered=True,
            )
            if host.suspended(answer):
                return "stay"
            # 取消（询问者在选人前已阵亡）⇒ 没选人，照旧走完弃牌 / 失体力两段
            # （空的座位表让这两段零动作，与旧 `break` 同一条出口）。
            if not host.cancelled(answer):
                picked_seats = tuple(int(seat) for seat in answer)
        frame.data[_TIANTAO_SEATS] = picked_seats
        frame.data[_TIANTAO_STAGE] = "cards"
        stage = "cards"
    if stage == "cards":
        seats = tuple(int(seat) for seat in frame.data.get(_TIANTAO_SEATS, ()))
        discarded: dict[int, tuple[int, ...]] = frame.data.setdefault(
            _TIANTAO_DISCARDED, {}
        )
        for seat in seats:
            if seat in discarded:
                continue
            ids = _tiantao_zone_ids(state, seat, zone)
            if not ids:
                # 该座此刻没牌（结算中变了）⇒ 这一座弃 0 张、不失体力，继续下一座。
                discarded[seat] = ()
                continue
            # 手牌是**隐藏面**（盲挑）；装备 / 判定是可见槽（牌桌上本来就看得见）。
            slots, card_ids = host.selection_face(
                seat, (zone,), reveal_hand=zone is not Zone.HAND
            )
            answer = host.ask_selection(
                frame,
                owner=_ASK_TIANTAO_CARD,
                key=f"card:{seat}",
                actor=owner,
                timing=Timing.PHASE_FINISH,
                spec=SelectionSpec(
                    zones=(zone,),
                    total=(1, 1),
                    optional=False,
                    # 装备 / 判定是**公开区**（牌桌上看得到）⇒ 声明座位维，前端按
                    # `candidates.js:isPublicZonePick` 在**场上直选**（点目标座位卡上的那张牌），
                    # 不在提示区铺一排选项按钮。手牌是隐藏面 ⇒ `seats` 留空，走未知区域弹窗
                    # （用户 2026-12-04 验收口径）。
                    seats=None if zone is Zone.HAND else (seat,),
                ),
                face=(slots, card_ids),
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                discarded[seat] = ()
                continue
            chosen = tuple(int(card_id) for card_id in answer)
            discarded[seat] = chosen
            if chosen:
                control = host.move_in_frame(
                    frame,
                    state.refs(chosen),
                    to_zone=ZoneRef(Zone.DISCARD),
                    reason=MoveReason.DISCARD,
                    owner=seat,
                    actor=owner,
                )
                if control == "stay":
                    return "stay"
        frame.data[_TIANTAO_STAGE] = "hp"
        stage = "hp"
    if stage == "hp":
        if frame.data.get(_TIANTAO_HP_DONE):
            return None
        frame.data[_TIANTAO_HP_DONE] = True
        own = tuple(frame.data.get(_TIANTAO_OWN, ()))
        lost = [seat for seat, ids in ((owner, own),) if _tiantao_loses(state, ids)]
        discarded = frame.data.get(_TIANTAO_DISCARDED, {})
        for seat in frame.data.get(_TIANTAO_SEATS, ()):
            if _tiantao_loses(state, tuple(discarded.get(int(seat), ()))):
                lost.append(int(seat))
        # 压栈序 = **你 → 选 1 → 选 2 …**：后压的先结算，故倒序压。
        for seat in reversed(lost):
            host.push_frame(
                FrameKind.LIFE_DECREASE,
                {"target": seat, "source": None, "amount": 1},
                timing=Timing.LIFE_DECREASE_BEFORE,
            )
        return "stay" if lost else None
    return None


def _tiantao_loses(state: Any, ids: tuple[int, ...]) -> bool:
    """「因此弃了牌、且这批牌里没有【杀】」⇒ 失去 1 点体力（弃 0 张**不**失）。"""
    if not ids:
        return False
    return not any(is_slash(behavior_for(state.card(card_id))) for card_id in ids)


TIANTAO_FLOW = SkillFlow(name="tiantao", steps=(), effect=_tiantao_effect)
"""【天涛】的零步流水线：三区选项 / 逐座选人 / 逐座弃牌 / 失体力全在 `effect` 里。

`steps=()` 是必须的：逐座循环是**变长**的（座数由局面定），步骤语言表达不了；
锁定技的"是否发动"由 `locked=True` 的强制段直接跑，连那一问也没有。
"""

_TIANTAO = PhaseBodySkill(
    # 锁定技 + 结束阶段：阶段体自带「`frame.source == instance.owner`」闸（见
    # `phase_body.phase_body_activation_plans`）。**裸 `Hook(PHASE_FINISH)` 不行**——派发环
    # 会遍历每个座位的实例 ⇒ 别人的结束阶段也会轮到神姜维这条（界【英姿】/【闭月】的同款坑）。
    # 本声明的闸与 `PHASE_BODY_SKILLS` 那十七条**是同一个判据**，只是住在本模块（该表只收
    # 本模块的三区段机会被 `phase_body` 反向 import 破坏加载顺序），见
    # :func:`shen_jiangwei_activation_plans`。
    hero_id=SHEN_JIANGWEI,
    short_id="tiantao",
    timing=Timing.PHASE_FINISH,
    locked=True,
    flow=TIANTAO_FLOW,
    requirement=_TIANTAO_REQUIREMENT,
    step_requirements={
        "zone": "选择一个区域（手牌区 / 装备区 / 判定区，三项恒可选）",
        # bug-batch 票 13：座位段改成**一次选齐**（牌桌多点 + 提交），点击序即弃牌 /
        # 失体力的结算序；旧文案的「点「放弃」结束」随逐座发问一起退役。
        "seat": "选择该区域有牌的其他角色（可多选，选好后提交；顺序即结算顺序）",
        "card": "弃置该角色该区域的一张牌",
    },
)


# ---- 神霈（进入濒死状态时：回复 X → 雷电 X → 获得回天）----------------------

_SHENPEI_SEAT_ASK = f"{SHENPEI}:seat"
_SHENPEI_STAGE = "shenpei_stage"
_SHENPEI_TARGET = "shenpei_target"
_SHENPEI_GRANTED = "shenpei_granted"
"""帧私有游标：段机 + 选中的目标 + 回天已经授予（`grant_skill` 幂等，但不重复调）。"""

_SHENPEI_REQUIREMENT = (
    "限定技，当你进入濒死状态时，你可以回复X点体力（X为你本局游戏进入过濒死状态的次数），"
    "然后对一名其它角色造成等量点雷电伤害并获得技能“回天”"
)


def _other_alive_seats(state: Any, owner: int) -> tuple[int, ...]:
    """**除持有者本人外**的存活座位（座位序）。神霈 / 天涛的目标池同一形状。"""
    return tuple(
        player.seat
        for player in state.players
        if player.alive and int(player.seat) != int(owner)
    )


def _shenpei_entering(host: Any, frame: Any) -> bool:
    """濒死的是**持有者本人**（帧 ``target`` = 进入濒死的座位）。技能归属两条钩子共用。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    target = frame.data.get("target")
    if owner is None or target is None:
        return False
    return int(target) == int(owner)


_SHENPEI_COUNTED = "shenpei_counted"
"""帧私有：**这一帧**的"进入濒死"已经记过数（`NEAR_DEATH` 帧跨子帧重入 ⇒ 幂等位）。

`Engine` 的 `NEAR_DEATH` 帧在 `NEAR_DEATH_ENTER` 那一步**每次重入都重新派发**（神霈的
effect 压 `RECOVER` / `DAMAGE` 子帧后 `return "stay"`，子帧出栈后同一步原地重跑）——没有
这一位的话，一次濒死会被记 2～4 次、X 跟着虚高。位挂在**帧**上（同一次濒死 = 同一个
`NEAR_DEATH` 帧）⇒ "一次濒死一条计数"，且下一幕濒死是另一个帧、照常 +1。
"""


def _shenpei_count(host: Any, frame: Any) -> None:
    """簿记段：`Player.near_death_entries += 1`（Q11：X 住技能侧；Q8 同姿态）。

    派发环的**簿记段先跑、不问**（`catalog._dispatch` 的第 2 步）⇒ 可放弃段读到的 X
    已经含这一次。失效 / 失去期间钩子不派发 ⇒ 那段濒死不计数（账本 L7 的已记录偏离）。
    """
    if frame.data.get(_SHENPEI_COUNTED):
        return None
    frame.data[_SHENPEI_COUNTED] = True
    owner = int(frame.data[MATCH_OWNER_KEY])
    host.state.player(owner).near_death_entries += 1
    return None


def _shenpei_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """回复 X → 选一名**其它**存活角色 → 雷电 X → 获得【回天】（牌面序）。"""
    state = host.state
    owner = int(frame.data["skill_owner"])
    x = int(state.player(owner).near_death_entries)
    stage = frame.data.get(_SHENPEI_STAGE, "recover")
    if stage == "recover":
        frame.data[_SHENPEI_STAGE] = "seat"
        host.push_frame(
            FrameKind.RECOVER,
            {
                "source": owner,
                "targets": (owner,),
                "card": None,
                "use_timing": frame.data.get("use_timing"),
                "amount": x,
            },
            timing=Timing.RECOVER_VALUE,
        )
        return "stay"
    if stage == "seat":
        target = frame.data.get(_SHENPEI_TARGET)
        if target is None:
            # Q6=A：「一名**其它**角色」——不能电自己；池空 ⇒ 伤害段跳过（回天照给）。
            pool = _other_alive_seats(state, owner)
            if pool:
                answer = host.ask_option(
                    frame,
                    owner,
                    Timing.NEAR_DEATH_ENTER,
                    skill_id=_SHENPEI_SEAT_ASK,
                    options=tuple(seat_choice(seat) for seat in pool),
                    optional=False,
                )
                if host.suspended(answer):
                    return "stay"
                if not host.cancelled(answer):
                    target = option_seat(answer)
                    frame.data[_SHENPEI_TARGET] = target
        if target is None:
            frame.data[_SHENPEI_STAGE] = "grant"
            stage = "grant"
        else:
            frame.data[_SHENPEI_STAGE] = "damage"
            host.push_frame(
                FrameKind.DAMAGE,
                {
                    "source": owner,
                    "targets": (int(target),),
                    "card": None,
                    "channel": None,
                    "use_timing": frame.data.get("use_timing"),
                    "target": int(target),
                    "nature": DamageNature.THUNDER,
                    "chain": False,
                    "amount": x,
                },
                timing=Timing.DAMAGE_DEAL,
            )
            return "stay"
    if stage == "damage":
        frame.data[_SHENPEI_STAGE] = "grant"
        stage = "grant"
    if stage == "grant":
        if not frame.data.get(_SHENPEI_GRANTED):
            frame.data[_SHENPEI_GRANTED] = True
            host.grant_skill(owner, HUITIAN, frame=frame)
        return None
    return None


SHENPEI_FLOW = SkillFlow(name="shenpei", steps=(), effect=_shenpei_effect)
"""【神霈】的零步流水线：回复 / 选目标 / 伤害 / 授予全在 `effect` 里（三段帧序）。"""

_SHENPEI = SkillDef(
    skill_id=SHENPEI,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.LIMITED,
    hooks=(
        # ① 簿记段：把"这一次进入濒死"记进座位事实（**不问、不进面**）。
        Hook(
            Timing.NEAR_DEATH_ENTER,
            handler=_shenpei_count,
            condition=_shenpei_entering,
            forced=True,
            bookkeeping=True,
        ),
        # ② 可放弃段：派发环问"是否发动"，效果见 flow。
        Hook(Timing.NEAR_DEATH_ENTER, flow=SHENPEI_FLOW, condition=_shenpei_entering),
    ),
    requirement=_SHENPEI_REQUIREMENT,
    step_requirements={"seat": "对一名其它角色造成等量点雷电伤害"},
)
"""神霈 = `NEAR_DEATH_ENTER` 上的两条钩子（簿记段 + 可放弃段）+ 限定技的整局一位。"""


# ---- ☆回天（别人回合结束时的额外回合 + 每轮开始时的技能直接致死）-----------

_HUITIAN_SHIFT = 116
"""「发动过」位在 per-instance ``skill_state`` 里的起始位（bit 116，**整局**）。

**为什么从 116 起**（2026-12-08 retro 的位段审计抓到撞号）：原来取 24，而 24..31 是
锋·于禁【定乱】的**座位位段**（``hero_yujin._SEAT_BITS = 0xFF << 24``）——两名角色同局时
定乱的座位 0 与回天的"发动过"共用 bit 24，先写的一方会把另一方的记录改坏。位 102..115 是
自制包·锋·司马懿（锋藏 / 覆朝），故从这里往后排。

整局作用域的理由不变：``skill_state`` 的同一个整数里还住着 A 族的阶段位段（每个出牌阶段
开始被清）与 ``_TURN_USED``（每个回合末被清），回天要的是**整局累计**（Q8=A，不清位），
放低位会被阶段复位抹掉。
"""

_HUITIAN_FIRED = 1 << _HUITIAN_SHIFT
"""「本局发动过回天」那一位（整局累计，不清位）。"""

_HUITIAN_DRAWN = "huitian_drawn"
_HUITIAN_QUEUED = "huitian_queued"
"""帧私有游标：摸牌已经做过 / 额外回合已经排入（摸牌可能挂起 ⇒ 不能靠重入重做）。"""

_HUITIAN_REQUIREMENT = (
    "一名体力值大于你的其他角色回合结束时，你可摸一张牌并执行一个额外的回合；"
    "每轮开始时，若你发动过此技能，你死亡"
)


def _huitian_key(state: Any, owner: int) -> str | None:
    """``owner`` 身上这条 ☆ 回天的 ``skill_state`` 键（没有实例 ⇒ ``None``）。"""
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.skill_id == HUITIAN and int(instance.owner) == int(owner):
            return instance_key(instance)
    return None


def _huitian_fired(state: Any, owner: int) -> bool:
    """本局是否**发动过**回天（整局累计；Q8=A，不清位）。"""
    key = _huitian_key(state, owner)
    if key is None:
        return False
    return bool(int(state.skill_state.get(key, 0)) & _HUITIAN_FIRED)


def _mark_huitian_fired(state: Any, owner: int) -> None:
    """记一次"发动过回天"（整局位，不随阶段 / 回合复位）。"""
    key = _huitian_key(state, owner)
    if key is not None:
        state.skill_state[key] = int(state.skill_state.get(key, 0)) | _HUITIAN_FIRED


def _huitian_ready(host: Any, frame: Any) -> bool:
    """① 的条件：回合结束的是**别的**角色 ∧ 其体力**大于**你（自己不可能大于自己）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    source = frame.data.get("source")
    if owner is None or source is None:
        return False
    owner = int(owner)
    source = int(source)
    if source == owner:
        return False
    state = host.state
    holder = state.player(owner)
    turn = state.player(source)
    if not holder.alive or not turn.alive:
        return False
    return turn.hp > holder.hp


def _huitian_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """① 的效果：摸一张牌 → 执行一个额外的回合（摸牌可能挂起，游标先落）。"""
    owner = int(frame.data["skill_owner"])
    if not frame.data.get(_HUITIAN_DRAWN):
        frame.data[_HUITIAN_DRAWN] = True
        # 「发动过」位在**摸牌之前**落：短摸判平局时这一位不回退（已经发动了）。
        _mark_huitian_fired(host.state, owner)
        control = host.draw_for_hand(frame, owner, 1)
        if control == "stay":
            return "stay"
        if not control:
            return None
    if not frame.data.get(_HUITIAN_QUEUED):
        frame.data[_HUITIAN_QUEUED] = True
        host.schedule_extra_turn(owner)
    return None


HUITIAN_FLOW = SkillFlow(name="huitian", steps=(), effect=_huitian_effect)
"""【回天】① 的零步流水线：摸 1 + 额外回合（"是否发动"由钩子问）。"""


def _huitian_death(host: Any, frame: Any) -> Any:
    """② 每轮开始时：**发动过**回天 ⇒ 技能自己派发死亡（`pass_away`：无来源、不进濒死）。

    用户注意 ③ / Q8：死亡是**技能侧**的 ⇒ 回天失效 / 失去时钩子不派发 ⇒ **不会死**。
    游戏已判胜 ⇒ 整段跳过（武魂② 同款）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return None
    owner = int(owner)
    state = host.state
    if host.outcome_decided() or not state.player(owner).alive:
        return None
    if not _huitian_fired(state, owner):
        return None
    host.pass_away(frame, owner)
    return "stay"


_HUITIAN = SkillDef(
    skill_id=HUITIAN,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # ① 别人的回合结束（体力大于你）：可以 → 摸 1 + 额外回合。
        Hook(Timing.TURN_END, flow=HUITIAN_FLOW, condition=_huitian_ready),
        # ② 每轮开始：发动过 ⇒ **强制**致死（不问；墨字走 `INK_FORCED`）。
        Hook(
            Timing.ROUND_START,
            handler=_huitian_death,
            forced=True,
            announce=True,
        ),
    ),
    requirement=_HUITIAN_REQUIREMENT,
)
"""☆【回天】：两条帧外钩子（`TURN_END` 可选 / `ROUND_START` 强制致死）。"""


def shen_jiangwei_skill_definitions() -> tuple[SkillDef, ...]:
    """神姜维的三条**钩子型**技能声明（天涛 / 神霈 / ☆回天）。

    【星魂】不在这里：它是 A 族主动技，声明住 :mod:`sgs.skills.active`（与【佯解】同姿态）。
    """
    return (
        SkillDef(
            skill_id=_TIANTAO.skill_id,
            locked=_TIANTAO.locked,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=(Hook(_TIANTAO.timing, flow=_TIANTAO.flow),),
            requirement=_TIANTAO.requirement,
            step_requirements=dict(_TIANTAO.step_requirements or {}),
        ),
        _SHENPEI,
        _HUITIAN,
    )


def shen_jiangwei_activation_plans() -> dict[str, Any]:
    """【天涛】的发动形态：**技能持有者就是当前回合角色**才 ``available``。

    与 `phase_body.phase_body_activation_plans` 的 `plan_for` 是**同一条判据**（阶段体帧的
    ``source`` = 当前回合角色）：本声明没有并进 `PHASE_BODY_SKILLS`（那张表住
    `phase_body.py`，反向 import 会破坏加载顺序），故在这里登记同一份闸。
    """

    def plan(state: Any, frame: Any, instance: Any) -> ActivationPlan:
        del state
        if frame.data.get("source") != instance.owner:
            return ActivationPlan(available=False)
        return ActivationPlan()

    return {TIANTAO: plan}


# ---------------------------------------------------------------------------
# 始计篇-严包·蒋钦【俭衣】（shiji-yan-jiangqin 票 01 / 02；J3 = A 技能自记）
#
#     俭衣：锁定技，其他角色的回合结束时，若弃牌堆中有本回合因弃置而置入的防具牌，
#           你选择一张获得之。
#
# 用户 2026-12-23 签：Q1/Q2/Q3（尚义）与 02 的 A1（按 OL「回合结束时」= TURN_END；
# 移动版「回合结束后」只登记平台差异、不实现）；J3/J4 选 A（本仓既有技能自记惯例，
# 不动引擎）。「因弃置」的两档见账本「落英」读法行：
# DISCARD 或（LOSE ∧ 落点弃牌堆 ∧ 有操使者）；顶替 / 重铸 / 拼点 / 判定不算。
# 本回合的记录按 `turn_seq` 过滤（不靠 `_clear_turn_effects`）；失效 / 失去期间不补记。
# ---------------------------------------------------------------------------

_JIANYI_REQUIREMENT = (
    "锁定技，其他角色的回合结束时，若弃牌堆中有本回合因弃置而置入的防具牌，"
    "你选择一张获得之。"
)

_JIANYI_TIMED_REQUIREMENT = "俭衣：选择一张本回合因弃置而置入弃牌堆的防具牌获得之"

_ASK_JIANYI_PICK = "jianyi:pick"
"""【俭衣】选牌的询问位置（`ask_selection` 的 owner；不是技能 id）。"""


def _jianyi_was_discarded(step: Any) -> bool:
    """这一步算不算**弃置**——与 :func:`sgs.skills.move_after.discard_loss` 同一两档。

    直接弃置 = ``DISCARD``；【过河拆桥】这类「别人动手」的弃置 = ``LOSE`` + 落点弃牌堆
    + 有操使者；重铸 / 拼点 / 判定区离场 / 顶替都不算。
    """
    if step.reason is MoveReason.DISCARD:
        return True
    return (
        step.reason is MoveReason.LOSE
        and step.to_zone.zone is Zone.DISCARD
        and step.actor is not None
    )


def _jianyi_entry(
    entries: tuple[tuple[int, bool, int], ...], card_id: int, turn: int
) -> bool | None:
    """本回合这张防具牌最后一次入弃的原因（True = 因弃置）；没有记录 ⇒ None。"""
    for entry_id, discarded, seq in entries:
        if entry_id == card_id and seq == turn:
            return discarded
    return None


def _jianyi_candidates(state: Any, owner: int) -> tuple[int, ...]:
    """候选：此刻仍在弃牌堆、本回合最后原因为「弃置」的**实体防具牌**（弃牌堆序）。"""
    turn = int(state.turn_seq)
    entries = state.player(owner).jianyi_armor_entries
    candidates: list[int] = []
    for card_id in state.discard:
        card = state.card(card_id)
        if card.slot is not SlotKind.ARMOR:
            continue
        if _jianyi_entry(entries, int(card_id), turn) is True:
            candidates.append(int(card_id))
    return tuple(candidates)


def _jianyi_record_condition(host: Any, frame: Any) -> bool:
    """簿记条件：这次移动里有防具牌落进弃牌堆（任意原因，非弃置也要覆盖旧记录）。"""
    del host
    if frame.data.get(MATCH_OWNER_KEY) is None:
        return False
    move = move_event(frame)
    if move is None:
        return False
    for step in operation_steps(move):
        if step.to_zone.zone is not Zone.DISCARD:
            continue
        if any(card.slot is SlotKind.ARMOR for card in step.cards):
            return True
    return False


def _jianyi_record(host: Any, frame: Any) -> Any:
    """`MOVE_AFTER` 强制 / 簿记：记本回合每张防具牌**最后一次**进弃牌堆的原因。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return None
    owner = int(owner)
    move = move_event(frame)
    if move is None:
        return None
    state = host.state
    turn = int(state.turn_seq)
    entries = [
        (int(entry_id), bool(discarded), int(seq))
        for entry_id, discarded, seq in state.player(owner).jianyi_armor_entries
        if int(seq) == turn
    ]
    for step in operation_steps(move):
        if step.to_zone.zone is not Zone.DISCARD:
            continue
        discarded = _jianyi_was_discarded(step)
        for card in step.cards:
            if card.slot is not SlotKind.ARMOR:
                continue
            card_id = int(card.card_id)
            entries = [entry for entry in entries if entry[0] != card_id]
            entries.append((card_id, discarded, turn))
    state.player(owner).jianyi_armor_entries = tuple(entries)
    return None


def _jianyi_condition(host: Any, frame: Any) -> bool:
    """触发条件：自己活着 ∧ 不是自己的回合 ∧ 弃牌堆里有符合条件的防具牌。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    state = host.state
    if not state.player(owner).alive:
        return False
    if state.turn_seat is None or int(state.turn_seat) == owner:
        return False
    return bool(_jianyi_candidates(state, owner))


def _jianyi_turn_end(host: Any, frame: Any) -> Any:
    """`TURN_END` 强制段：选一张（多于一张才问）获得之；拿牌挂起走帧内游标。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return None
    owner = int(owner)
    state = host.state
    prefix = f"jianyi:{owner}"
    if frame.data.get(f"{prefix}:done"):
        return None
    if not state.player(owner).alive:
        return None
    if state.turn_seat is None or int(state.turn_seat) == owner:
        return None
    candidates = _jianyi_candidates(state, owner)
    if not candidates:
        return None
    picked = frame.data.get(f"{prefix}:picked")
    if picked is None:
        cards = tuple(state.card(card_id) for card_id in candidates)
        slots = tuple(
            Slot(ref=ZoneRef(Zone.DISCARD), card=card) for card in cards
        )
        answer = host.ask_selection(
            frame,
            owner=_ASK_JIANYI_PICK,
            key="jianyi:pick",
            actor=owner,
            timing=Timing.TURN_END,
            spec=SelectionSpec(zones=(Zone.DISCARD,), total=(1, 1), optional=False),
            face=(slots, candidates),
            revealed=cards,
            skill_id=JIANYI,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer) or not answer:
            return None
        picked = tuple(int(card_id) for card_id in answer)
        frame.data[f"{prefix}:picked"] = picked
    if not picked:
        return None
    chosen = int(picked[0])
    frame.data[f"{prefix}:done"] = True
    if chosen not in state.discard:
        return None
    control = host.move_in_frame(
        frame,
        state.refs((chosen,)),
        to_zone=ZoneRef(Zone.HAND, owner),
        reason=MoveReason.PUT,
        owner=owner,
        actor=owner,
    )
    if control == "stay":
        return "stay"
    return None


def jiangqin_skill_definitions() -> tuple[SkillDef, ...]:
    """蒋钦的**钩子型**技能声明（俭衣）。【尚义】是 A 族主动技，住 `active.py`。"""
    return (
        SkillDef(
            skill_id=JIANYI,
            locked=True,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=(
                Hook(
                    Timing.MOVE_AFTER,
                    condition=_jianyi_record_condition,
                    handler=_jianyi_record,
                    forced=True,
                    bookkeeping=True,
                ),
                Hook(
                    Timing.TURN_END,
                    condition=_jianyi_condition,
                    handler=_jianyi_turn_end,
                    forced=True,
                    announce=True,
                ),
            ),
            requirement=_JIANYI_REQUIREMENT,
            timed_requirements={Timing.TURN_END: _JIANYI_TIMED_REQUIREMENT},
        ),
    )

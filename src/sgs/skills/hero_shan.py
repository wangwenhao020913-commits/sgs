"""神话再临-山包·姜维（龙的衣钵）：**【志继】**（shanbao-jiangwei 票 01）。

牌面（用户素材 ``/mnt/d/SGS_HEROS/神话再临-山包/姜维/技能.txt`` 逐字）：

    挑衅
    　出牌阶段限一次，你可以令一名攻击范围内含你的其他角色选择一项：1.对你使用一张【杀】；
    　2.令你弃置其一张牌。

    志继
    　觉醒技，准备阶段，若你没有手牌，你选择一项：
    　【1】回复1点体力；
    　【2】摸两张牌。
    　若如此做，你减少1点体力上限，然后你获得技能“观星”。

    ☆ 观星
    　准备阶段，你可以观看牌堆顶的X张牌（X为存活角色数且至多为5），然后将这些牌以任意
    　顺序置于牌堆顶或牌堆底。

本模块只放【志继】：另外两条的声明住**各自的族模块**（A 族声明只能住 ``active.py``、
G 族住 ``arrange.py``），本模块只持有它们的 id。

**【志继】与钟会【自立】同文**（只把「获得技能“排异”」换成「获得技能“观星”」）⇒ 段机照
``hero_yijiang_2012._zili_effect_for`` 落地：零步流水线 + effect 首行 ``announce_skill``
（用户 2026-12-08 签：觉醒演出**在选项之前**）+ 手写 ``ask_option`` + ``reduce_hp_max`` +
``grant_skill``。"减死即收尾"同【潜心】/【破势】：上限减到 0 ⇒ 角色在 ``MAXLIFE`` 帧里
直接死亡 ⇒ 不再授予观星。

**用户 2026-12-08 签的口径**（票 01 §0）：

- 「若你没有手牌」= **手牌区**为空（不含装备区、判定区、武将牌上的牌）；
- 选项在减上限**之前**问（牌面「你选择一项…若如此做，你减少1点体力上限」）；
- 满体力选「回复1点体力」回复 0 点**仍算「若如此做」成立**（减上限 / 授予照做）；
- 摸两张遇两堆皆空 ⇒ 平局 ⇒ 减上限 / 授予都不结算（短摸即平局，既有口径）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import SkillType, hero_skill_id
from sgs.effects import CarrierKind
from sgs.state import FrameKind
from sgs.timing import Timing

from .arrange import JIANGWEI_GUANXING
from .awakening import awakening_skill_verdict
from .catalog import MATCH_OWNER_KEY, Hook, SkillDef
from .flow import SkillFlow

__all__ = [
    "JIANGWEI",
    "JIANGWEI_ZHIZHI",
    "ZHIZHI_DRAW",
    "ZHIZHI_FLOW",
    "ZHIZHI_RECOVER",
    "shan_skill_definitions",
]

JIANGWEI = "jiangwei"
"""神话再临-山包·姜维的武将 id。"""

JIANGWEI_ZHIZHI = hero_skill_id(JIANGWEI, "zhiji")
"""【志继】的全限定技能 id。"""

ZHIZHI_RECOVER = "zhiji:recover_one"
ZHIZHI_DRAW = "zhiji:draw_two"
"""【志继】的两项（牌面次序：1 回复1点体力；2 摸两张牌）。

**选项 id 带技能前缀**（与钟会【自立】的 `zili:recover_one` 同一写法）：`_OPTION_VALUES`
按选项 id 直接登记（`tests/test_hero_ai_option_values.py` 机械扫 `options=` 的字面量），
故前缀写在常量里、不在 `ask_option` 那一侧再拼一次。
"""

ZHIZHI_OPTIONS: tuple[str, ...] = (ZHIZHI_RECOVER, ZHIZHI_DRAW)
"""选项闭集：两项恒可执行（满体力回复 0 仍合法），故**永不置灰、永不删项**。"""

_ZHIZHI_ANNOUNCED = "zhiji_announced"
"""帧私有：觉醒演出已经放出去（重入不重复念）。"""

_ZHIZHI_EFFECT_DONE = "zhiji_effect_done"
"""帧私有：选项的效果（回复子帧 / 摸两张）已经落过。"""

_ZHIZHI_HP_MAX_DONE = "zhiji_hp_max_done"
"""帧私有：减上限已经压过 ``MAXLIFE`` 帧（游标先落、再压帧）。"""

_ZHIZHI_GRANTED = "zhiji_granted"
"""帧私有：☆【观星】已经授予。"""

_ZHIZHI_CHOICE = "zhiji:choice"
"""选项询问的 ``skill_id``（= ``ask_option`` 的分桶键；``OPTION_LABELS`` 按它配文案）。"""


def _zhiji_condition(host: Any, frame: Any) -> bool:
    """【志继】的条件：**自己的**准备阶段 ∧ 没有手牌（觉醒技两段判定）。

    **时机**由 :func:`~sgs.skills.awakening.awakening_skill_verdict` 恒判（阶段体帧的
    ``source`` = 当前回合角色 ⇒ "自己的准备阶段"）；**条件**（手牌为空）可被【辉逝】视为
    满足。任一半不成立就整条不触发——没有"只减上限 / 只给技能"的部分效果。
    """
    verdict = awakening_skill_verdict(host, frame, JIANGWEI_ZHIZHI)
    if verdict is not None:
        return verdict
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    return not host.state.player(int(owner)).hand


def _zhiji_effect(host: Any, frame: Any, answers: Any) -> Any:
    """提交点：演出 → 选项 → 回复 1 点 / 摸两张 → 减 1 点上限 → 授予 ☆【观星】。

    次序 = 牌面「你选择一项：…。若如此做，你减少1点体力上限，然后你获得技能“观星”」。

    **觉醒是演出**（用户 2026-12-08 的窗口口径，与钟会【自立】同一条）：觉醒技是强制段、
    派发环默认不公告，而这一句要念在**选项之前**，故由效果自己调 ``announce_skill``。

    **重入纪律**（帧私有键）：演出只念一次；选项答案由 ``ask_option`` 的帧内缓存给出；
    回复子帧 / 摸两张出栈后跳过选项效果、只补减上限与授予；减上限的游标在压帧**之前**落。

    **短摸即平局**：摸两张遇两堆皆空 ⇒ ``draw_for_hand`` 返回 ``False`` ⇒ 减上限 / 授予
    都不再结算（对局已结束；账本「所有情况下的短牌必须判平局」）。
    """
    del answers  # 零步流水线：选项由这里手写询问
    owner = int(frame.data["skill_owner"])
    if not frame.data.get(_ZHIZHI_ANNOUNCED):
        frame.data[_ZHIZHI_ANNOUNCED] = True
        announce = getattr(host, "announce_skill", None)
        if announce is not None:
            announce(owner, JIANGWEI_ZHIZHI)
    answer = host.ask_option(
        frame,
        owner,
        Timing.PHASE_PREPARE,
        skill_id=_ZHIZHI_CHOICE,
        options=ZHIZHI_OPTIONS,
    )
    if host.suspended(answer):
        return "stay"
    if host.cancelled(answer):
        # 取消 = 这一问没有发生（持有者窗口外已阵亡，dead-actor-in-flight 票 01）：
        # 不读 ``answer.choice``、不回复 / 摸牌、不减上限、不授予 ☆【观星】。
        return None
    if not frame.data.get(_ZHIZHI_EFFECT_DONE):
        frame.data[_ZHIZHI_EFFECT_DONE] = True
        if answer.choice == ZHIZHI_RECOVER:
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
        control = host.draw_for_hand(frame, owner, 2)
        if control == "stay":
            return "stay"
        if control is False:
            return None  # 短摸即平局
    if not frame.data.get(_ZHIZHI_HP_MAX_DONE):
        frame.data[_ZHIZHI_HP_MAX_DONE] = True  # 游标先落、再压帧（§3.1）
        if host.reduce_hp_max(frame, owner, 1) == "stay":
            return "stay"
    if not host.state.player(owner).alive:
        return None  # 减死即收尾（规则 4.18）：不再授予
    if not frame.data.get(_ZHIZHI_GRANTED):
        frame.data[_ZHIZHI_GRANTED] = True
        host.grant_skill(owner, JIANGWEI_GUANXING, frame=frame)
    return None


ZHIZHI_FLOW = SkillFlow(name="zhiji", steps=(), effect=_zhiji_effect)
"""【志继】的零步流水线：演出 → 选项 → 回复 / 摸两张 → 减上限 → 授予 ☆【观星】。

零步是**有意的**（与【自立】/【勤学】同一条）：觉醒技走派发环的 ``forced`` 分支，而
"强制段跑 ``PickOption`` 步骤"今天零载体；且选项必须在**演出之后**才问。
"""


def _zhiji_definition() -> SkillDef:
    """【志继】的声明（觉醒技：条件满足时强制发动，不问"是否发动"）。"""
    return SkillDef(
        skill_id=JIANGWEI_ZHIZHI,
        locked=False,
        carrier=CarrierKind.HERO,
        # 觉醒技：满足条件时**强制**发动（派发环按 `skill_type` 判，不并进 `locked`）。
        skill_type=SkillType.AWAKENING,
        hooks=(
            Hook(
                Timing.PHASE_PREPARE,
                flow=ZHIZHI_FLOW,
                condition=_zhiji_condition,
            ),
        ),
        requirement=(
            "觉醒技，准备阶段，若你没有手牌，你选择一项：1.回复1点体力；2.摸两张牌。"
            "若如此做，你减少1点体力上限，然后你获得技能“观星”"
        ),
        step_requirements={
            "choice": "选择一项：1.回复1点体力；2.摸两张牌",
        },
    )


def shan_skill_definitions() -> tuple[SkillDef, ...]:
    """山包住本模块的武将技能（今天只有姜维【志继】；挑衅住 A 族、观星住 G 族）。"""
    return (_zhiji_definition(),)

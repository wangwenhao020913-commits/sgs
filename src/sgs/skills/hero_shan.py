"""神话再临-山包·姜维（龙的衣钵）与神赵云（神威如龙）。

**姜维**（shanbao-jiangwei 票 01）：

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

**神赵云**（shan-shenzhaoyun 票 08a；OL 现行文本，用户素材 ``技能.txt`` 逐字）：

    绝境　锁定技，①你的手牌上限+2；
    　　　②当你进入或脱离濒死状态时，你摸一张牌。

    龙魂　你可以将一至两张花色相同的牌当对应牌使用或打出：♥️当【桃】；♦️当火【杀】；
    　　　♣️当【闪】；♠️当【无懈可击】。若你以此法转化了两张：红色牌，此牌使用时回复值
    　　　或伤害值+1；黑色牌，你弃置当前回合角色的一张牌。

两条技能的族归属（`docs/agents/skill-authoring.md` §3「一将一票」与族模块纪律）：

- 【绝境】= 纯修饰器 + 帧外钩子（`HAND_LIMIT_REPLACE` / `NEAR_DEATH_*`）⇒ 住本模块
  （同姿态：神姜维【神霈】的 `NEAR_DEATH_ENTER`、朱儁【拒降】的 `NEAR_DEATH_AFTER`）；
- 【龙魂】= **H 族**的散装转化（产物按花色现算、来源张数 1–2 可变，塞不进
  ``ConversionSkill`` 的单产物 / 单张数声明）⇒ 与谋刘备【章武】②、袁绍【乱击】同一姿态：
  声明用 ``SkillDef.virtual_type_ids`` + ``virtual_source_counts`` + 一个 ``CANDIDATES``
  回调，住本模块。H 族声明表（``CONVERSION_SKILLS``）里没有这一行——那张表只表达"一个
  技能一个产物、固定张数"。

**蔡文姬**（shan-caiwenji 票 03；OL 现行文本，用户素材 ``技能.txt`` 逐字）：

    悲歌　当一名角色受到【杀】造成的伤害后，你可以弃置一张牌，令其进行一次判定，若结果为：
    　　　♥️，其回复1点体力；♦️，其摸两张牌；♣️，伤害来源弃置两张牌；♠️，伤害来源翻面。

    断肠　锁定技，当你死亡时，杀死你的角色失去所有武将技能。

两条技能的族归属：

- 【悲歌】= **B 族**「钩子 + 一步选牌 + 提交点手写段机」（`shapes.md` §2「手写询问」那一格，
  样板 = 满宠【御策】）：条件**不关于持有者**（任何人挨【杀】族伤害都问），持有者身份只决定
  成本步问谁 ⇒ 条件进 `tests/test_hero_catalog.py` 的 `EXEMPT_OWNER_SELF_CHECK`；
- 【断肠】= `DEATH_ON` 上的**零询问纯 handler**（`shapes.md` §2 第 1 行「零步流水线」的锁定技
  变体，样板 = 神关羽【武魂】②）：它不问「是否发动」、不产 `SkillFlow`，效果就是"逐条让
  `lose_skill`"——循环骨架抄陶谦【义起】的 `_YIQI_LOST_KEY` 幂等位。

**邓艾**（shan-dengai 票 01；OL 现行文本，用户素材 ``技能.txt`` 逐字）：

    屯田　当你于回合外失去牌时，你可以进行一次判定，若结果不为♥️，你将此判定牌置于你的
    　　　武将牌上，称为“田”（你计算与其他角色的距离时减少“田”的数量）。

    凿险　觉醒技，准备阶段，若“田”的数量不小于3，你减1点体力上限，然后获得技能“急袭”。

    ☆ 急袭　出牌阶段，你可以将一张“田”当【顺手牵羊】使用。

三条技能的族归属（用户 2026-12-19 签的 §0 四条口径）：

- 【屯田】= **B 族**「`MOVE_AFTER` 钩子 + 一步『是否发动』 + 提交点手写段机（判定 → 放置）」
  + 一条**纯修饰器**（`DISTANCE`）⇒ 住本模块（同姿态 = 谋诸葛瑾【明哲】：它也住自己的武将
  模块、也读 `move_after.loses_card` 与 `state.turn_seat`）。判定牌**留在处理区**
  （`open_skill_judgment(..., keep_card=True)`，框架 = 神郭嘉【慧识】）：非♥ 直接置于武将牌上，
  ♥ 才由技能自己搬进弃牌堆（声明了 `keep_card` 就必须自己搬出处理区）；
- 【凿险】= 觉醒技（零步流水线 + 减上限 + 授予）⇒ 住本模块（同包【志继】/【魂姿】同形）；
  觉醒后**不失去自身**（只落 `_AWAKENED` 位，与仓内既有觉醒技一致，用户 Q3）；
- ☆【急袭】= **A 族声明只能住 `active.py`**（`ACTIVE_SKILLS`），本模块只持 id / 区键 /
  「田」的读取口。**武将牌上的牌在牌桌上点不动**（☆【排异】的 2026-12-06 窗口结论）⇒ 它走
  「零步 + `heroPick` 弹窗选田 + 座位步 + `start_use(转化牌)`」，**不是**转化清单（用户 Q1）。
"""

from __future__ import annotations

from collections.abc import Callable
from itertools import combinations
from typing import Any

from sgs.data import SkillType, Suit, hero_skill_id
from sgs.effects import (
    DODGE_RESPONSE_CARD,
    NULLIFY_RESPONSE_CARD,
    CandidateScope,
    CarrierKind,
    Modifier,
    ModifierPoint,
    behavior_for,
    is_slash,
    locate,
)
from sgs.state import FrameKind, MoveReason, SelectionSpec, Zone, ZoneRef
from sgs.timing import Timing

from .arrange import JIANGWEI_GUANXING, JIE_JIANGWEI_GUANXING
from .awakening import awakening_skill_verdict
from .catalog import (
    MATCH_ACTOR_KEY,
    MATCH_OWNER_KEY,
    RUNNING_SKILL_KEY,
    SKILL_JUDGMENT_CARD_KEY,
    BadgeKind,
    Hook,
    SkillDef,
    SkillSourceKind,
    hero_card_zone_key,
    judgment_terminated,
    resolve_instances,
)
from .flow import PickCards, SkillFlow
from .hero_lin import JIE_SUNCE_YINGHUN, SUNCE_YINGHUN
from .move_after import loses_card, move_event
from .phase_body import JIE_SUNCE_YINGZI, SUNCE_YINGZI
from .virtual import source_available, virtual_candidates

__all__ = [
    "BANGE",
    "BANGE_FLOW",
    "BANGE_REQUIREMENT",
    "CAIWENJI",
    "DENGAI",
    "DENGAI_JIXI",
    "DENGAI_TUNTIAN",
    "DENGAI_ZAOXIAN",
    "DUANCHANG",
    "DUANCHANG_REQUIREMENT",
    "HUNZI_FLOW",
    "HUNZI_REQUIREMENT",
    "JIE_BANGE",
    "JIE_BANGE_FLOW",
    "JIE_BANGE_REQUIREMENT",
    "JIE_CAIWENJI",
    "JIE_DUANCHANG",
    "JIE_DENGAI",
    "JIE_DENGAI_JIXI",
    "JIE_DENGAI_TUNTIAN",
    "JIE_DENGAI_ZAOXIAN",
    "JIE_JIANGWEI",
    "JIE_JIANGWEI_ZHIZHI",
    "JIE_TUNTIAN_REQUIREMENT",
    "JIE_ZHIZHI_REQUIREMENT",
    "JIE_HUNZI_REQUIREMENT",
    "JIE_SUNCE",
    "JIE_SUNCE_HUNZI",
    "JIE_SUNCE_JIANG",
    "JIANGWEI",
    "JIANGWEI_ZHIZHI",
    "JIANG_FLOW",
    "JIANG_REQUIREMENT",
    "JUEJING",
    "JUEJING_REQUIREMENT",
    "LONGHUN",
    "LONGHUN_REQUIREMENT",
    "PEACH_SOURCE_GROUP_RESOLVERS",
    "SHEN_ZHAOYUN",
    "SUNCE",
    "SUNCE_HUNZI",
    "SUNCE_JIANG",
    "TUNTIAN_FLOW",
    "ZAOXIAN_FLOW",
    "ZHIZHI_DRAW",
    "ZHIZHI_FLOW",
    "ZHIZHI_RECOVER",
    "dengai_tian_ids",
    "dengai_tian_zone_key",
    "longhun_suited_groups",
    "shan_skill_definitions",
]

JIANGWEI = "jiangwei"
"""神话再临-山包·姜维的武将 id。"""

JIANGWEI_ZHIZHI = hero_skill_id(JIANGWEI, "zhiji")
"""【志继】的全限定技能 id。"""

JIE_JIANGWEI = "jie_jiangwei"
"""界限突破-山包·界姜维的武将 id（数据表 ``heroes.jie.json``；jie-shan-batch 票 03）。"""

JIE_JIANGWEI_ZHIZHI = hero_skill_id(JIE_JIANGWEI, "zhiji")
"""界姜维【志继】的全限定技能 id。"""

JIE_ZHIZHI_REQUIREMENT = (
    "觉醒技，准备阶段，若你没有手牌，你选择一项：1.回复1点体力；2.摸两张牌。"
    "若如此做，你减1点体力上限，获得技能“观星”"
)
"""界【志继】的牌面逐字（素材盘 `界限突破-山包/界姜维/技能.txt` L15）。"""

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

_ZHIZHI_SKILL_KEY = "zhiji_skill"
"""帧私有：这一趟【志继】跑的是哪一版（演出与授予表按它取；jie-shan-batch 票 03）。"""


def _zhiji_condition_for(skill_id: str):
    """【志继】的条件（按技能 id 现建闭包：标 / 界两版各一条；jie-shan-batch 票 03）。

    **时机**由 :func:`~sgs.skills.awakening.awakening_skill_verdict` 恒判（阶段体帧的
    ``source`` = 当前回合角色 ⇒ "自己的准备阶段"）；**条件**（手牌为空）可被【辉逝】视为
    满足。任一半不成立就整条不触发——没有"只减上限 / 只给技能"的部分效果。

    条件在**候选收集期**求值，那时派发环还没把 ``running_skill`` 写进帧 ⇒ 技能 id 必须
    烘进闭包（先例 = 界孙策的 `_hunzi_condition_for`）。
    """

    def condition(host: Any, frame: Any) -> bool:
        verdict = awakening_skill_verdict(host, frame, skill_id)
        if verdict is not None:
            return verdict
        owner = frame.data.get(MATCH_OWNER_KEY)
        if owner is None:
            return False
        return not host.state.player(int(owner)).hand

    return condition


_zhiji_condition = _zhiji_condition_for(JIANGWEI_ZHIZHI)
"""标版【志继】的条件（保留旧名；界版用 :func:`_zhiji_condition_for`）。"""

_ZHIZHI_GRANTS: dict[str, str] = {
    JIANGWEI_ZHIZHI: JIANGWEI_GUANXING,
    JIE_JIANGWEI_ZHIZHI: JIE_JIANGWEI_GUANXING,
}
"""觉醒成功时授予的 ☆ 技能，按技能 id 查表（界版授予界版【观星】）。"""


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
    skill_id = frame.data.get(_ZHIZHI_SKILL_KEY)
    if skill_id is None:
        skill_id = _running_skill(frame, JIANGWEI_ZHIZHI)
        frame.data[_ZHIZHI_SKILL_KEY] = skill_id
    if not frame.data.get(_ZHIZHI_ANNOUNCED):
        frame.data[_ZHIZHI_ANNOUNCED] = True
        announce = getattr(host, "announce_skill", None)
        if announce is not None:
            announce(owner, skill_id)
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
        granted = _ZHIZHI_GRANTS.get(skill_id, JIANGWEI_GUANXING)
        host.grant_skill(owner, granted, frame=frame)
    return None


ZHIZHI_FLOW = SkillFlow(name="zhiji", steps=(), effect=_zhiji_effect)
"""【志继】的零步流水线：演出 → 选项 → 回复 / 摸两张 → 减上限 → 授予 ☆【观星】。

零步是**有意的**（与【自立】/【勤学】同一条）：觉醒技走派发环的 ``forced`` 分支，而
"强制段跑 ``PickOption`` 步骤"今天零载体；且选项必须在**演出之后**才问。
"""


def _zhiji_definition(skill_id: str, requirement: str) -> SkillDef:
    """【志继】的声明（觉醒技：条件满足时强制发动，不问"是否发动"）。

    ``skill_id`` / ``requirement`` 参数化给界版共用段机（jie-shan-batch 票 03）。
    """
    return SkillDef(
        skill_id=skill_id,
        locked=False,
        carrier=CarrierKind.HERO,
        # 觉醒技：满足条件时**强制**发动（派发环按 `skill_type` 判，不并进 `locked`）。
        skill_type=SkillType.AWAKENING,
        hooks=(
            Hook(
                Timing.PHASE_PREPARE,
                flow=ZHIZHI_FLOW,
                condition=_zhiji_condition_for(skill_id),
            ),
        ),
        requirement=requirement,
        step_requirements={
            "choice": "选择一项：1.回复1点体力；2.摸两张牌",
        },
    )



# ---------------------------------------------------------------------------
# 孙策（江东的小霸王）：【激昂】+【魂姿】+ ☆【英姿】/ ☆【英魂】（shanbao-sunce 票 01）
#
# 牌面（用户素材 ``/mnt/d/SGS_HEROS/神话再临-山包/孙策/技能.txt`` 逐字）：
#
#     激昂
#     　当你使用【决斗】或红色【杀】指定目标后，或成为【决斗】或红色【杀】的目标后，你可以摸一张牌。
#
#     魂姿
#     　觉醒技，准备阶段，若你的体力值为1，你减1点体力上限，获得技能“英姿”和“英魂”。
#
# 两条技能的族归属：都是"钩子"⇒ 住本模块（同姿态 = 姜维【志继】、神赵云【绝境】）。
# 制霸（主公技·跨座位注入）住 ``active.py`` 的 ``ACTIVE_SKILLS``；☆英姿住
# ``phase_body.py``（L 族阶段体）、☆英魂住 ``hero_lin.py``（英魂族）——**段机各回各家**。
#
# **激昂的两半挂在两个不同的时机上**（这是本条的关键读法，用户 2026-12-10 签、并定为范例）：
#
# - 「当你使用…指定目标后」= :attr:`~sgs.timing.Timing.USE_AFTER_DESIGNATE_TARGET`。
#   引擎**一次使用只派发一次**该时机（``steps.use_after_designate_target`` 不循环目标）⇒
#   多目标【杀】也只摸一张。牌面写的是「指定目标后」而**不是**「指定一名角色为目标后」
#   ——后者才逐目标（富完【谋溃】，账本 L2255）。
# - 「或成为…的目标后」= :attr:`~sgs.timing.Timing.USE_AFTER_BECOME_TARGET`。引擎**逐目标**
#   派发（``steps.use_after_become_target`` 的 ``for target in targets``），条件读
#   ``MATCH_ACTOR_KEY``（"这一次的目标是我"）。
#
# 判"这一次使用的牌"用 :func:`~sgs.skills.life_after.red_slash`（唯一一份「红色【杀】」
# 判据，转化牌继承来源颜色）+ 牌名 ``duel``。**不写第二份**。
#
# **魂姿与姜维【志继】同段机**（同包、同为"觉醒 → 减上限 → 授予"）：零步流水线 + effect
# 首行 ``announce_skill``（演出在减上限之前）+ ``reduce_hp_max``（唯一写入口，压 ``MAXLIFE``
# 帧）+ ``grant_skill``。区别只有两处：没有选项段；授予的是**两条**技能。
# 觉醒条件按 ``skill_id`` 查表：标 = ``hp == 1``（牌面「体力值为1」）；界版（票 02）= ``hp < 3``
# **不设下限**（用户 2026-12-10：将来若有不屈一类效果，0 点体力也觉醒）。
# ---------------------------------------------------------------------------

SUNCE = "sunce"
"""神话再临-山包·孙策的武将 id。"""

JIE_SUNCE = "jie_sunce"
"""界限突破-山包·界孙策的武将 id（数据表 ``heroes.jie.json``）。"""

SUNCE_JIANG = hero_skill_id(SUNCE, "jiang")
SUNCE_HUNZI = hero_skill_id(SUNCE, "hunzi")
JIE_SUNCE_JIANG = hero_skill_id(JIE_SUNCE, "jiang")
JIE_SUNCE_HUNZI = hero_skill_id(JIE_SUNCE, "hunzi")
"""孙策 / 界孙策的【激昂】【魂姿】全限定技能 id（制霸的 id 住 ``active.py``：声明在那里）。"""

JIANG_REQUIREMENT = (
    "当你使用【决斗】或红色【杀】指定目标后，或成为【决斗】或红色【杀】的目标后，"
    "你可以摸一张牌"
)
"""【激昂】的牌面逐字（`requirement` = 界面显示的那一句）。"""

DUEL_CARD_TYPE = "duel"
"""【决斗】的牌名 id（与 :mod:`sgs.skills.hero_lei` 的【父荫】同一处牌名事实）。"""


def _jiang_triggers(card: Any) -> bool:
    """这次事件的渠道牌是不是【决斗】或**红色【杀】**（两条钩子共用的唯一判据）。"""
    if card is None:
        return False
    if card.type == DUEL_CARD_TYPE:
        return True
    from .life_after import red_slash

    return red_slash(card)


def _jiang_used_side(host: Any, frame: Any) -> bool:
    """「当你**使用**…指定目标后」：使用者 = 持有者，且渠道牌是决斗 / 红色【杀】。

    时机本身已保证"一次使用一次"（见文件头），条件只补"是不是我用的"与"是不是那种牌"。
    """
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    return _jiang_triggers(frame.data.get("card"))


def _jiang_target_side(host: Any, frame: Any) -> bool:
    """「或**成为**…的目标后」：这一次成为目标的是持有者（``MATCH_ACTOR_KEY`` 逐目标）。"""
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get(MATCH_ACTOR_KEY) != owner:
        return False
    return _jiang_triggers(frame.data.get("card"))


def _jiang_draw(host: Any, frame: Any, answers: Any) -> Any:
    """摸一张（零步流水线的 effect；两条钩子共用）。

    短摸（两堆皆空）⇒ ``draw_for_hand`` 判平局并返回 ``False`` ⇒ 本段收尾；摸牌可能内联
    派发"获得牌后"的钩子而挂起 ⇒ ``"stay"`` 原样透传（与【绝境】``_juejing_draw_once``
    同一姿态）。
    """
    del answers
    control = host.draw_for_hand(frame, int(frame.data[MATCH_OWNER_KEY]), 1)
    if control == "stay":
        return "stay"
    return None


JIANG_FLOW = SkillFlow(name="jiang", steps=(), effect=_jiang_draw)
"""【激昂】的零步流水线：[是否发动] → 摸一张牌（无步骤）。"""

HUNZI_REQUIREMENT = "觉醒技，准备阶段，若你的体力值为1，你减1点体力上限，获得技能“英姿”和“英魂”"
"""【魂姿】的牌面逐字（标孙策）。"""

JIE_HUNZI_REQUIREMENT = (
    "觉醒技，准备阶段，若你的体力值小于3，你减1点体力上限，获得技能“英姿”和“英魂”"
)
"""界孙策【魂姿】的牌面逐字（条件不同：**小于 3**）。"""

_HUNZI_ANNOUNCED = "hunzi_announced"
"""帧私有：觉醒演出已经放出去（重入不重复念）。"""

_HUNZI_HP_MAX_DONE = "hunzi_hp_max_done"
"""帧私有：减上限已经压过 ``MAXLIFE`` 帧（游标**先落、再压帧**）。"""

_HUNZI_GRANTED = "hunzi_granted"
"""帧私有：两条 ☆ 技能已经授予。"""

_HUNZI_HP_OK: dict[str, Callable[[int], bool]] = {
    # 标孙策：牌面「若你的体力值为1」⇒ **恰好 1 点**（0 点不觉醒，与界版互为对照）。
    SUNCE_HUNZI: (lambda hp: hp == 1),
    # 界孙策：牌面「体力值小于3」⇒ **不设下限**（用户 2026-12-10：将来出现不屈一类
    # "0 点体力仍存活"的效果时，0 点也照常觉醒）。
    JIE_SUNCE_HUNZI: (lambda hp: hp < 3),
}
"""觉醒条件里"体力值"那一半，按技能 id 查表（两版逐字不同、互为对照）。"""

_HUNZI_GRANTS: dict[str, tuple[str, str]] = {
    # 授予次序 = 牌面次序（「英姿」在前、「英魂」在后）。
    SUNCE_HUNZI: (SUNCE_YINGZI, SUNCE_YINGHUN),
    JIE_SUNCE_HUNZI: (JIE_SUNCE_YINGZI, JIE_SUNCE_YINGHUN),
}
"""觉醒成功时授予的 ☆ 技能，按技能 id 查表（界版授予的是**界版**英姿 + 同一条英魂）。"""


def _running_skill(frame: Any, fallback: str) -> str:
    """这一问跑的是哪条技能：**``running_skill`` 先读**，``skill_id`` 其次，缺省用标版那条。

    两个键同时在、值又不同时，**当前跑的那条是 ``running_skill``**（派发环在回调前写入、
    返回时还原）：主动技的 SKILL 帧写 ``skill_id``（承载技），而**被动钩子跑在别人的 SKILL
    帧里**时两键并存。读序的既有口径 = `flow.py:_flow_option_id` 票 05 的修正（同一条
    复盘：旧读序会让"被动钩子跑在承载技帧里"的询问记在承载技名下）。

    jie-shan-batch 票 04 的报障（界华佗【除疠】弃置邓艾的牌触发【屯田】）：旧读序先读
    ``skill_id`` ⇒ 屯田把 ``hero.jie_huatuo.chuli`` 当成自己的 id 传给
    ``open_skill_judgment`` / ``place_on_hero_card`` ⇒ ``ValueError``（不是 PlacementDecl
    的放置技）。改成 ``running_skill`` 先读后：标 / 界【屯田】【凿险】【志继】【魂姿】在
    承载帧里拿到的仍是自己的 id；没有 ``running_skill`` 的帧（阶段体帧 / 觉醒帧）行为不变。
    """
    return str(frame.data.get(RUNNING_SKILL_KEY) or frame.data.get("skill_id") or fallback)


def _hunzi_condition_for(skill_id: str):
    """【魂姿】的条件（按技能 id 现建一个闭包：标 / 界两版各一条）。

    条件在**候选收集期**求值，那时派发环还没把 ``running_skill`` 写进帧（它是回调前才写的）
    ⇒ 版本必须**烘进闭包**，不能读帧。

    **时机**由 :func:`~sgs.skills.awakening.awakening_skill_verdict` 恒判（阶段体帧的
    ``source`` = 当前回合角色 ⇒ "自己的准备阶段"；辉逝只旁路条件那一半）；**条件**按
    :data:`_HUNZI_HP_OK` 查本版本的体力判据。任一半不成立就整条不触发——没有"只减上限 /
    只给技能"的部分效果。
    """

    def condition(host: Any, frame: Any) -> bool:
        verdict = awakening_skill_verdict(host, frame, skill_id)
        if verdict is not None:
            return verdict
        owner = frame.data.get(MATCH_OWNER_KEY)
        if owner is None:
            return False
        predicate = _HUNZI_HP_OK.get(skill_id)
        return predicate is not None and predicate(host.state.player(int(owner)).hp)

    return condition


def _hunzi_effect(host: Any, frame: Any, answers: Any) -> Any:
    """提交点：演出 → 减 1 点体力上限 → 授予 ☆【英姿】→ ☆【英魂】。

    次序 = 牌面「你减1点体力上限，获得技能…」；演出（墨字 + 语音）在减上限**之前**
    （与【志继】同一条口径：觉醒是"演出 → 结算"，不是"结算完再飘字"）。

    **重入纪律**（帧私有键）：演出只念一次；减上限的游标在压帧**之前**落；减死（0 档 ⇒
    角色在 ``MAXLIFE`` 帧里直接死亡）⇒ 续跑时已阵亡，一条技能都不授予。
    """
    del answers
    owner = int(frame.data["skill_owner"])
    skill_id = _running_skill(frame, SUNCE_HUNZI)
    if not frame.data.get(_HUNZI_ANNOUNCED):
        frame.data[_HUNZI_ANNOUNCED] = True
        announce = getattr(host, "announce_skill", None)
        if announce is not None:
            announce(owner, skill_id)
    if not frame.data.get(_HUNZI_HP_MAX_DONE):
        frame.data[_HUNZI_HP_MAX_DONE] = True  # 游标先落、再压帧
        if host.reduce_hp_max(frame, owner, 1) == "stay":
            return "stay"
    if not host.state.player(owner).alive:
        return None  # 减死即收尾（规则 4.18）：不再授予
    if not frame.data.get(_HUNZI_GRANTED):
        frame.data[_HUNZI_GRANTED] = True
        for granted in _HUNZI_GRANTS.get(skill_id, ()):
            host.grant_skill(owner, granted, frame=frame)
    return None


HUNZI_FLOW = SkillFlow(name="hunzi", steps=(), effect=_hunzi_effect)
"""【魂姿】的零步流水线：演出 → 减上限 → 授予两条 ☆ 技能（无步骤、无选项）。

零步是**有意的**（与【志继】/【自立】同一条）：觉醒技走派发环的 ``forced`` 分支，
强制段没有"步骤"可问。
"""


def _hunzi_definition(skill_id: str, requirement: str) -> SkillDef:
    """【魂姿】的声明（觉醒技：条件满足时强制发动，不问"是否发动"）。

    `skill_id` / `requirement` 参数化给界版共用段机（票 02）：两版只有觉醒条件与文案不同。
    """
    return SkillDef(
        skill_id=skill_id,
        locked=False,
        carrier=CarrierKind.HERO,
        # 觉醒技：满足条件时**强制**发动（派发环按 `skill_type` 判，不并进 `locked`）。
        skill_type=SkillType.AWAKENING,
        hooks=(
            Hook(
                Timing.PHASE_PREPARE,
                flow=HUNZI_FLOW,
                condition=_hunzi_condition_for(skill_id),
            ),
        ),
        requirement=requirement,
    )


def _jiang_definition(skill_id: str) -> SkillDef:
    """【激昂】的一条声明（一条声明两条钩子；两版同文、共用同一个流水线）。"""
    return SkillDef(
        skill_id=skill_id,
        locked=False,
        carrier=CarrierKind.HERO,
        skill_type=SkillType.NORMAL,
        # 一条声明两条钩子（先例 = 风包魏延【狂骨】）：两个时机、两个条件，效果同一段。
        hooks=(
            Hook(
                Timing.USE_AFTER_DESIGNATE_TARGET,
                flow=JIANG_FLOW,
                condition=_jiang_used_side,
            ),
            Hook(
                Timing.USE_AFTER_BECOME_TARGET,
                flow=JIANG_FLOW,
                condition=_jiang_target_side,
            ),
        ),
        requirement=JIANG_REQUIREMENT,
    )


def _sunce_skill_definitions() -> tuple[SkillDef, ...]:
    """孙策（标 / 界）的四条技能声明：激昂 ×2 + 魂姿 ×2。

    两个孙策的**激昂 / 制霸同文**（段机与文案共用），只有【魂姿】的觉醒条件与文案不同，
    ☆ 英姿 / ☆ 英魂 各回各的族模块（``phase_body.py`` / ``hero_lin.py``）。
    """
    return (
        _jiang_definition(SUNCE_JIANG),
        _hunzi_definition(SUNCE_HUNZI, HUNZI_REQUIREMENT),
        _jiang_definition(JIE_SUNCE_JIANG),
        _hunzi_definition(JIE_SUNCE_HUNZI, JIE_HUNZI_REQUIREMENT),
    )


# ---------------------------------------------------------------------------
# 神赵云（神威如龙）：【绝境】+【龙魂】（shan-shenzhaoyun 票 08a）
# ---------------------------------------------------------------------------

SHEN_ZHAOYUN = "shen_zhaoyun"
"""神话再临-山包·神赵云的武将 id。"""

JUEJING = hero_skill_id(SHEN_ZHAOYUN, "juejing")
LONGHUN = hero_skill_id(SHEN_ZHAOYUN, "longhun")
"""神赵云两条技能的全限定 id。"""

JUEJING_REQUIREMENT = (
    "锁定技，你的手牌上限+2。当你进入或脱离濒死状态时，你摸一张牌"
)
LONGHUN_REQUIREMENT = "选择一至两张花色相同的牌"

# ---- 【绝境】①：手牌上限 +2（HAND_LIMIT_REPLACE 的持续加式）---------------

_JUEJING_HAND_LIMIT = 2
"""「你的手牌上限+2」的加数（查询期加在链值上，**不写** permanent 字段，Q3）。"""

_JUEJING_ENTER_DRAWN = "juejing_enter_drawn"
"""帧私有：这一次濒死的**进入**已经摸过（`NEAR_DEATH` 帧跨子帧重入 ⇒ 幂等位）。"""

_JUEJING_LEAVE_DRAWN = "juejing_leave_drawn"
"""帧私有：这一次濒死的**脱离**已经摸过。"""


def _juejing_hand_limit(state: Any, ctx: Any, current: Any) -> Any:
    """``HAND_LIMIT_REPLACE`` 回调：持有者自己的手牌上限 +2（**持续加式**）。

    与袁绍【血裔】/ 势钟会【权计】同一姿态：``ctx.owner != ctx.subject`` ⇒ 原样返回
    （修饰器链遍历全体存活实例，缺这一条会给所有人都加上限）；加在 ``current`` 上而不是
    替换它——界【英姿】② 的替换式与本条按修饰器管道序先后落，两者语义互不覆盖。
    查询期现算：技能失去 / 武将阵亡 ⇒ 下一次读取立刻回落（没有 permanent 字段可清）。
    """
    if ctx.owner != ctx.subject:
        return current
    return current + _JUEJING_HAND_LIMIT


def _juejing_dying_self(host: Any, frame: Any) -> bool:
    """「**你**进入或脱离濒死状态」：濒死的是持有者本人（帧 ``target`` = 进入濒死的座位）。

    派发环对每个存活实例求条件，故必须自校 ``MATCH_OWNER_KEY == target``（与神姜维
    【神霈】的 ``_shenpei_entering`` 同一条判据）；少了它谁濒死都会摸牌。
    """
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    target = frame.data.get("target")
    if owner is None or target is None:
        return False
    return int(owner) == int(target)


def _juejing_leaving(host: Any, frame: Any) -> bool:
    """「脱离濒死状态」= ``NEAR_DEATH_AFTER`` ∧ **该角色体力值 > 0**（Q2，账本 L1279）。

    只看 ``alive`` 是错的：没救回的角色在 ``NEAR_DEATH_AFTER`` 这一步仍存活（死亡入口
    ``enter_death`` 在派发**之后**才落 ``alive=False``），只有 ``hp > 0`` 才是"真的脱离"
    （与朱儁【拒降】同一条读法）。
    """
    if not _juejing_dying_self(host, frame):
        return False
    return host.state.player(int(frame.data["target"])).hp > 0


def _juejing_draw_once(host: Any, frame: Any, key: str) -> Any:
    """帧私有游标**先落位、再摸牌**（§3.1 / 边角 G7）：重入不重摸，挂起原样透传。

    ``draw_for_hand`` 的三态：``True`` = 摸到了；``False`` = 两堆皆空、已判平局
    （不再有"后续效果"可言，返回 ``None`` 让帧正常收尾）；``"stay"`` = 摸牌里内联的钩子
    挂起了（摸牌算「获得牌」⇒ 可能触发【清俭】一类），必须原样透传。
    """
    if frame.data.get(key):
        return None
    frame.data[key] = True
    if host.draw_for_hand(frame, int(frame.data[MATCH_OWNER_KEY]), 1) == "stay":
        return "stay"
    return None


def _juejing_enter_draw(host: Any, frame: Any) -> Any:
    """进入濒死：摸一张（`NEAR_DEATH_ENTER`；锁定钩子不问「是否发动」）。"""
    return _juejing_draw_once(host, frame, _JUEJING_ENTER_DRAWN)


def _juejing_leave_draw(host: Any, frame: Any) -> Any:
    """脱离濒死：摸一张（`NEAR_DEATH_AFTER` ∧ hp > 0；被【拒降】打回后再进 ⇒ 再摸）。"""
    return _juejing_draw_once(host, frame, _JUEJING_LEAVE_DRAWN)


# ---- 【龙魂】①：一至两张同花色牌 → 桃 / 火杀 / 闪 / 无懈（散装转化）---------

_LONGHUN_TWO_SOURCES = 2
"""「两张」的判据（红色 +1 / 黑色弃牌都只在这一档发生）。"""

_LONGHUN_PRODUCTS: dict[str, tuple[str, tuple[CandidateScope, ...]]] = {
    # 花色 → (产物牌名, 产出它的候选语境)。语境逐产物不同（`shapes.md` §3.3 的
    # `CandidateScope`）：桃在出牌阶段 / 濒死求桃；火杀在使用与"要【杀】"的响应窗口；
    # 闪在【杀】的闪窗口与"要【闪】"的响应窗口；无懈只在**收集式**无懈窗口（它是声明，
    # 不是直接的打出 / 使用）。
    Suit.HEART.value: ("peach", (CandidateScope.PLAY, CandidateScope.PEACH)),
    Suit.DIAMOND.value: ("fire_slash", (CandidateScope.PLAY, CandidateScope.RESPOND)),
    Suit.CLUB.value: ("dodge", (CandidateScope.DODGE, CandidateScope.RESPOND)),
    Suit.SPADE.value: ("nullify", (CandidateScope.NULLIFY,)),
}


def _longhun_sources(state: Any, seat: int) -> tuple[int, ...]:
    """龙魂的来源区 = **区域默认**（手牌 ∪ 装备；牌面没写区域，账本「区域默认」）。

    复用 H 族的 :func:`~sgs.skills.heroes._hand_equip`，不在这里另写一份"手牌 + 装备"
    （它同时带上「如手牌般使用」的牌堆顶，与武圣 / 龙胆 / 丈八蛇矛同一条区域口径）。
    延迟 import：`heroes` ↔ `catalog` 在 import 期互相引用，本模块只能在调用期取。
    """
    from .heroes import _hand_equip

    return _hand_equip(state, seat)


def _longhun_candidate(state: Any, ctx: Any, current: Any) -> Any:
    """``CANDIDATES`` 回调：逐产物取 :func:`longhun_suited_groups` 的**合法来源组**。

    与票 05 的合成载体逐条同形（`tests/test_hero_transform.py` 的
    ``VARIABLE_CONVERSION``）：同一问里既有单张、也有同花色的一对，故清单来源步的
    张数区间是 ``min=1 / max=2``、``groups`` 按张数分组。"哪些牌能当哪个产物"
    （花色 → 产物、同花色硬条件、来源区）只在 :func:`longhun_suited_groups` 里写一次
    ——濒死求桃窗口的 offer 层（票 10）读**同一份**判据。

    ``ctx.card is not None or ctx.owner != ctx.subject`` ⇒ 原样返回：前者是逐张牌的
    第二趟（转化只由技能自己追加），后者是"这条技能不属于被查询的座位"。
    """
    if ctx.card is not None or ctx.owner != ctx.subject:
        return current
    found = list(current)
    for product, scopes in _LONGHUN_PRODUCTS.values():
        found.extend(
            virtual_candidates(
                state,
                ctx,
                target_type_id=product,
                sources=longhun_suited_groups(state, ctx.subject, product),
                scopes=scopes,
            )
        )
    return tuple(found)


def longhun_suited_groups(
    state: Any,
    seat: int,
    target_type_id: str,
    *,
    scope: CandidateScope | None = None,
) -> tuple[tuple[int, ...], ...]:
    """【龙魂】在 ``target_type_id`` 上的**合法来源组**（同花色：1 张、或同花色 2 张）。

    这是龙魂"哪些牌能当哪个产物"的**唯一**判据，两条路径共用（票 10 的收口要求）：

    - ``CANDIDATES`` 回调 :func:`_longhun_candidate`（出牌 / 响应窗口的候选）；
    - 濒死求桃窗口的 offer 层（:func:`~sgs.skills.heroes.near_death_conversion_offers`
      经 :data:`PEACH_SOURCE_GROUP_RESOLVERS` 取这一档）——1 张与 2 张的♥【桃】因此
      都能在求桃窗口声明。

    花色 → 产物读 :data:`_LONGHUN_PRODUCTS`（牌面事实）；来源区读 :func:`_longhun_sources`
    （区域默认：手牌 ∪ 装备，含"如手牌般使用"的牌堆顶）。「花色相同」是 2 张档的**硬
    条件**——组合只在**同一花色**那一组牌内部枚举，绝不跨花色配对。次序 = 声明序
    （♥ / ♦ / ♣ / ♠）内先 1 张、后同花色 2 张，与候选原先的产出次序一致。

    ``scope`` 非空 ⇒ 只收该产物**声明了这一档语境**的（求桃窗口传
    ``CandidateScope.PEACH``：四行里只有 ♥→【桃】声明了它）；``None`` = 不筛语境。
    """
    groups: list[tuple[int, ...]] = []
    for suit, (product, scopes) in _LONGHUN_PRODUCTS.items():
        if product != target_type_id:
            continue
        if scope is not None and scope not in scopes:
            continue
        cards = tuple(
            card_id
            for card_id in _longhun_sources(state, seat)
            if state.card(card_id).suit == suit
        )
        for size in range(1, min(len(cards), _LONGHUN_TWO_SOURCES) + 1):
            groups.extend(combinations(cards, size))
    return tuple(groups)


PEACH_SOURCE_GROUP_RESOLVERS: dict[
    str, Callable[..., tuple[tuple[int, ...], ...]]
] = {LONGHUN: longhun_suited_groups}
"""求桃窗口**多源**来源组的解析器：技能 id → 回调 ``(state, seat, 产物, *, scope)``。

票 10 的 offer 层（:func:`~sgs.skills.heroes.near_death_conversion_offers`）只认这一张表：
"合法来源组"是**技能自己的**牌面判据，散装转化（``virtual_type_ids`` +
``virtual_source_counts`` + 一个 ``CANDIDATES`` 回调，塞不进 ``CONVERSION_SKILLS`` 的单源
声明）在这里登记自己那一份，求桃窗口才摊得出 2 张档。**没登记 ⇒ 只出单源 offer**
（H 族八条恒 ``(1,)``，一律不进这张表）。

**不是"多源就自动开口"**（本票的边界）：登记一门 = 明确声明"这条技能的来源组可以在濒死
求桃窗口声明"。今天唯一载体 = 【龙魂】（:func:`longhun_suited_groups`：同花色分组、
♥→【桃】、来源区 = 手牌 ∪ 装备）。要扩到别的技能，得先在那一处有可复用的来源组判据，
再在这里加一行。
"""


def _longhun_two_card_product(state: Any, ctx: Any, product: str) -> bool:
    """这次**使用**的牌是不是"龙魂两张红色牌"转出的 ``product``（值 +1 的共用判据）。

    四条：``ctx.owner == ctx.subject``（这条技能属于这次的使用者）∧ 产物牌名匹配 ∧
    来源恰两张 ∧ 归属是龙魂（:func:`~sgs.skills.heroes.conversion_skill_ids`，票 05 的
    集合归属——2 张同花色的虚拟牌因此判得出"是谁转的"）。

    **仅「使用」**：红色 +1 落在伤害基数 / 回复数值两个**结算**点上，而"打出"的牌
    永远不进这两个点（打出不造伤害、不结算回复）⇒ 这条"仅使用"是结构事实，不需要
    再读一次 mode；黑色那半"仅使用"由 ``USE_ON_USE`` 承担（票 02 起打出走
    ``PLAY_ON_PLAY``，不进这个时机）。
    """
    card = ctx.card
    if card is None or ctx.owner != ctx.subject:
        return False
    if card.type != product or len(card.virtual_sources) != _LONGHUN_TWO_SOURCES:
        return False
    from .heroes import conversion_skill_ids

    return LONGHUN in conversion_skill_ids(state, ctx.owner, card)


def _longhun_fire_slash_bonus(state: Any, ctx: Any, current: Any) -> Any:
    """``DAMAGE_BASE_AMOUNT``：两张♦当火【杀】**使用** ⇒ 伤害值 +1（加在基数档）。"""
    if not _longhun_two_card_product(state, ctx, "fire_slash"):
        return current
    return current + 1


def _longhun_peach_bonus(state: Any, ctx: Any, current: Any) -> Any:
    """``RECOVER_AMOUNT``：两张♥当【桃】**使用** ⇒ 回复值 +1（与【救援】同一个读点）。"""
    if not _longhun_two_card_product(state, ctx, "peach"):
        return current
    return current + 1


_ASK_LONGHUN_DISCARD = "hero.shen_zhaoyun.longhun.discard"
"""黑色附加段的询问位置（`SelectionSpec` 之外的帧内答案 / 选择面分桶键）。

字面量而不是 ``f"{LONGHUN}.discard"``：``tests/test_ask_points.py`` 扫 ``_ASK_*`` 常量时
要求它是**非空字符串字面量**（fail-closed，见该文件的 ast 判据），值必须与 ``LONGHUN`` 一致。
"""

_LONGHUN_DISCARD_STEP = f"{LONGHUN}:discard"
"""这一问的 ``skill_id``：让投影按 ``step_requirements['discard']`` 取逐步文案。"""


def _longhun_black_product(state: Any, owner: int, card: Any) -> bool:
    """两张**黑色**产物（♣闪 / ♠无懈）是不是龙魂转出的（黑色附加段的触发判据）。"""
    if card is None or len(card.virtual_sources) != _LONGHUN_TWO_SOURCES:
        return False
    if card.type not in (DODGE_RESPONSE_CARD, NULLIFY_RESPONSE_CARD):
        return False
    from .heroes import conversion_skill_ids

    return LONGHUN in conversion_skill_ids(state, owner, card)


def _longhun_black_condition(host: Any, frame: Any) -> bool:
    """「若你以此法转化了两张黑牌」：**持有者自己**使用的那张产物才触发（不问是否发动）。

    ``USE_ON_USE`` 只在使用这一侧派发（票 02 的 D10：万箭的转化【闪】是**打出**，
    走 ``PLAY_ON_PLAY``）⇒ "仅使用"由挂点本身承担，条件里不再读 mode。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    return _longhun_black_product(host.state, int(owner), frame.data.get("card"))


def _longhun_black_discard(host: Any, frame: Any) -> Any:
    """黑色附加段：**你**弃置**当前回合角色的一张牌**（手牌 ∪ 装备，由你选）。

    **一张，不是两张**：票面 §2 的要点行写的是「手牌 + 装备区各一张」，但同一张票的
    **已签**「询问剧本」表与官方 OL 文本（用户素材 ``技能.txt``：「你弃置当前回合角色的
    **一张**牌」）都读作**一张**——按已签口径实现一张，票面要点行的那句是笔误（交付说明
    里已登记）。选牌面 = 该角色的 **手牌 ∪ 装备区**：装备是公开区 ⇒ 声明座位维
    （``seats=(turn,)``）让牌桌直选；手牌在**别人的回合**是隐藏面 ⇒ 走未知区域弹窗
    （`shapes.md` §4.1 的两行各取其一，与朱儁【天涛】的选牌面同一姿态）；在**自己的回合**
    挑的就是自己的手牌 ⇒ ``reveal_hand=True`` 铺可见槽（own-zone-pick 牌桌直选）。

    该角色**没有牌** ⇒ 整段不发生、**不提问**（总纪律 1：不发没有候选的询问）。
    重入：询问答案与选择面都由 ``(owner, key)`` 帧内缓存；搬牌走 ``move_in_frame``
    自己的操作游标（单步操作重入不重搬），故这里**不再另记**游标。
    """
    owner = int(frame.data[MATCH_OWNER_KEY])
    turn = host.state.turn_seat
    if turn is None:
        return None
    turn = int(turn)
    player = host.state.player(turn)
    if not player.alive or not (player.hand or player.equip):
        return None
    answer = host.ask_selection(
        frame,
        owner=_ASK_LONGHUN_DISCARD,
        key="card",
        actor=owner,
        timing=Timing.USE_ON_USE,
        spec=SelectionSpec(
            zones=(Zone.HAND, Zone.EQUIP),
            total=(1, 1),
            optional=False,
            # 公开区（装备）声明座位维 ⇒ `isPublicZonePick` 在场直选；面里含隐藏手牌槽时
            # 它自然落回未知区域弹窗（`isUnknownZoneStep`），不需要第二套声明。
            seats=(turn,),
        ),
        build_face=lambda: host.selection_face(
            turn,
            (Zone.HAND, Zone.EQUIP),
            # 神赵云**自己的回合**时，挑的就是他自己的手牌 / 装备区 ⇒ 牌面对本人可见
            # （own-zone-pick 牌桌直选）；别人的回合仍铺隐藏手牌（未知区域弹窗）。
            reveal_hand=(turn == owner),
        ),
        skill_id=_LONGHUN_DISCARD_STEP,
    )
    if host.suspended(answer):
        return "stay"
    if host.cancelled(answer):
        return None
    chosen = tuple(int(card_id) for card_id in answer)
    if chosen:
        control = host.move_in_frame(
            frame,
            host.state.refs(chosen),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=turn,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    return None


def _juejing_definition() -> SkillDef:
    """【绝境】的声明：锁定技（不问「是否发动」，也不受"非锁定技失效"影响）。

    形状 = 纯修饰器（手牌上限）+ 帧外钩子（濒死两时机）——`shapes.md` §2 的
    「钩子 + 修饰器」行；样板 = 袁绍移动版【血裔】（加式）+ 神姜维【神霈】/
    朱儁【拒降】（`NEAR_DEATH_ENTER` / `AFTER` 的自校条件）。

    **两个濒死段各声明 ``announce=True``**（用户 2026-12-09 报障：「绝境补上语音墨字演出，
    进出濒死触发绝境摸牌时播放」）：锁定技的强制段默认静默，显式声明才产出一条技能公告
    （墨字 + 语音），先例 = 谋关羽【义绝】的 ``DAMAGE_TAKE`` 段
    （``hero_mou_gong_neng.py``：锁定技的强制段默认静默）。条件不成立（濒死的不是本人 /
    脱离时体力仍是 0）⇒ 这一条钩子根本不进候选 ⇒ **不公告**——公告跟着"摸牌真的发生了"
    走，不是"锁定技就无条件飘字"。**不**进 ``ink_announce.INK_FORCED``：那张表是给
    "没有声明 ``announce`` 的既有强制段"兜底的名单，新代码显式声明。
    """
    return SkillDef(
        skill_id=JUEJING,
        locked=True,
        carrier=CarrierKind.HERO,
        skill_type=SkillType.NORMAL,
        modifiers=(
            Modifier(ModifierPoint.HAND_LIMIT_REPLACE, _juejing_hand_limit),
        ),
        hooks=(
            Hook(
                Timing.NEAR_DEATH_ENTER,
                handler=_juejing_enter_draw,
                condition=_juejing_dying_self,
                announce=True,
            ),
            Hook(
                Timing.NEAR_DEATH_AFTER,
                handler=_juejing_leave_draw,
                condition=_juejing_leaving,
                announce=True,
            ),
        ),
        requirement=JUEJING_REQUIREMENT,
    )


def _longhun_source_filter(
    state: Any, seat: int, product: str, sources: tuple[int, ...]
) -> bool:
    """【龙魂】的 E2 来源谓词 = **它自己的合法来源组**（`longhun_suited_groups`）。

    直接问那份"哪些牌能当哪个产物"的唯一判据：同花色 1–2 张、来源区 = 手牌 ∪ 装备（含
    如手牌般使用的牌堆顶）。归层多任何一条同产物多源转化时，这条谓词保证互不认领。
    """
    sources = tuple(int(source) for source in sources)
    if len(sources) not in (1, _LONGHUN_TWO_SOURCES):
        return False
    if not source_available(state, sources, _longhun_sources(state, int(seat))):
        return False
    suits = {state.card(source).suit for source in sources}
    if len(suits) != 1:
        return False
    return _LONGHUN_PRODUCTS.get(next(iter(suits)), (None,))[0] == str(product)


def _longhun_definition() -> SkillDef:
    """【龙魂】的声明：H 族的**散装转化**（1–2 张、产物按花色现算）。

    声明面三件事缺一不可：
    ① ``virtual_type_ids``（4 个产物）——引擎的转化候选从 ``legal_actions`` 收回，
       没有这一格就**一条候选都点不出来**（谋刘备【章武】② 的同款坑）；归属走
       :func:`~sgs.skills.heroes.conversion_skill_ids` 的"产物牌名 + 张数集合"；
    ② ``virtual_source_counts=(1, 2)``——票 05 的可变张数声明（清单来源步
       ``min=1 / max=2`` + 按张数分组的 ``groups``）；
    ③ ``CANDIDATES`` 回调——产物按花色现算，塞不进 ``ConversionSkill`` 的静态
       ``target_type_id``。

    两个值修饰器（红 +1）与一条 ``USE_ON_USE`` 钩子（黑弃牌）是同一句牌面的两半；
    黑色那半是**强制段**（牌面没有"可以"）⇒ ``forced=True``（只影响"问不问"，不改
    ``locked``，故它仍随实例失效而停摆）。
    """
    return SkillDef(
        skill_id=LONGHUN,
        locked=False,
        carrier=CarrierKind.HERO,
        skill_type=SkillType.NORMAL,
        modifiers=(
            Modifier(ModifierPoint.CANDIDATES, _longhun_candidate),
            Modifier(ModifierPoint.DAMAGE_BASE_AMOUNT, _longhun_fire_slash_bonus),
            Modifier(ModifierPoint.RECOVER_AMOUNT, _longhun_peach_bonus),
        ),
        hooks=(
            Hook(
                Timing.USE_ON_USE,
                handler=_longhun_black_discard,
                condition=_longhun_black_condition,
                forced=True,
            ),
        ),
        virtual_type_ids=("peach", "fire_slash", "dodge", "nullify"),
        virtual_source_counts=(1, _LONGHUN_TWO_SOURCES),
        virtual_source_filter=_longhun_source_filter,
        requirement=LONGHUN_REQUIREMENT,
        step_requirements={"discard": "弃置当前回合角色的一张牌"},
    )


def _shen_zhaoyun_skill_definitions() -> tuple[SkillDef, ...]:
    """神赵云的两条技能声明（绝境 / 龙魂）。"""
    return (_juejing_definition(), _longhun_definition())


# ---------------------------------------------------------------------------
# 神话再临-山包·蔡文姬【悲歌】【断肠】（shan-caiwenji 票 03；用户 2026-12-19 签 §0）
#
# 两张框架票是前提：票 01（失去 ≠ 永久封禁 id ⇒ 断肠统一走 `lose_skill`）与票 02
# （附随技能只随源头 ⇒ 断肠不碰 `DERIVED`）。逐字读法见文件头。
# ---------------------------------------------------------------------------

CAIWENJI = "caiwenji"
"""神话再临-山包·蔡文姬的武将 id。"""

BANGE = hero_skill_id(CAIWENJI, "bange")
"""【悲歌】的全限定技能 id。"""

DUANCHANG = hero_skill_id(CAIWENJI, "duanchang")
"""【断肠】的全限定技能 id（也是「断肠」标签的 ``source_skill_id``）。"""

BANGE_REQUIREMENT = (
    "当一名角色受到【杀】造成的伤害后，你可以弃置一张牌，令其进行一次判定，若结果为："
    "♥️，其回复1点体力；♦️，其摸两张牌；♣️，伤害来源弃置两张牌；♠️，伤害来源翻面"
)
"""【悲歌】的牌面逐字（``requirement`` 槽位）。"""

DUANCHANG_REQUIREMENT = "锁定技，当你死亡时，杀死你的角色失去所有武将技能"
"""【断肠】的牌面逐字（``requirement`` 槽位）。"""

# ---- 界限突破-山包·界蔡文姬（jie-shan-batch 票 01；用户 2026-12-15 签「同意」）----
# 【悲歌】= B 档小改（源 `hero.caiwenji.bange`）：♥ 回复量 1 → **X（= 此次伤害的最终伤害值）**、
# ♦ 摸牌 2 → **3**，其余逐字同源；【断肠】= C 档同文对（源 `hero.caiwenji.duanchang`）。
# 标 / 界两条【悲歌】能**在同一伤害帧里各触发一次**（任一条「一名角色」的受伤都问）
# ⇒ 帧私有游标、流水线名与 ♣ 的手写询问位置都按版本隔离（只换全限定 id 不够）。

JIE_CAIWENJI = "jie_caiwenji"
"""界限突破-山包·界蔡文姬的武将 id（数据表 ``heroes.jie.json``）。"""

JIE_BANGE = hero_skill_id(JIE_CAIWENJI, "bange")
"""界蔡文姬【悲歌】的全限定技能 id。"""

JIE_DUANCHANG = hero_skill_id(JIE_CAIWENJI, "duanchang")
"""界蔡文姬【断肠】的全限定技能 id（也是界版「断肠」标签的 ``source_skill_id``）。"""

JIE_BANGE_REQUIREMENT = (
    "当一名角色受到【杀】造成的伤害后，你可以弃置一张牌，令其进行一次判定，若结果为："
    "♥️，其回复X点体力（X为此次伤害的伤害值）；♦️，其摸三张牌；♣️，伤害来源弃置两张牌；"
    "♠️，伤害来源翻面"
)
"""界【悲歌】的牌面逐字（素材盘 `界限突破-山包/界蔡文姬/技能.txt` L12）。"""

_BANGE_STEP_REQUIREMENTS: dict[str, str] = {
    # 成本步：第一步是选**自己的**牌 ⇒ 键恒为 ``card``（投影对 SELECT_CARDS 的既有读法）。
    "card": "弃置一张牌",
    # ♣ 分支：**手写询问**，投影按询问 id 冒号后那段（``bange:discard``）查这一行。
    "discard": "伤害来源弃置两张牌",
}
"""两步的逐步文案；``discard`` 不是流水线叶子步骤，故**不**登记 `visibility.py`。"""

_BANGE_PAID_KEY = "bange_paid"
"""帧私有：成本牌已经离开手牌 / 装备区（``move_in_frame`` 会内联派发「失去牌后」并挂起）。"""

_BANGE_JUDGED_KEY = "bange_judged"
"""帧私有：判定帧已经压出（重入不再压第二个 JUDGE 帧）。"""

_BANGE_SUIT_KEY = "bange_suit"
"""帧私有：判定牌的花色（判定牌本身取完即弹）。"""

_BANGE_DONE_KEY = "bange_done"
"""帧私有：四花色里的那一段已经结算（判定被终止时也落它，整段不再结算）。"""

_BANGE_ANNOUNCED_KEY = "bange_announced"
"""帧私有：判定之后那一次演出（墨字 + 语音）已经公告过（挂起续跑不重飘）。

公告点是**效果开跑那一刻**（用户 2026-12-19 窗口裁定），不是"是否发动"那一次：
后者由接入层从已接受的 ``ActivateSkill`` 记录派生，两条通道各自一次、互不替代。
"""

_ASK_BANGE_DISCARD = "hero.caiwenji.bange.discard"
"""手写询问位置：♣ 分支「伤害来源弃置两张牌」的选牌步。"""

_BANGE_DISCARD_STEP = f"{BANGE}:discard"
"""这一问的 ``skill_id``：投影按冒号后那段查 ``step_requirements['discard']``
（「伤害来源弃置两张牌」）。不给会退回 SELECT_CARDS 的兜底键 ``card`` ⇒ 提示区显示成本步的
「弃置一张牌」（用户 2026-12-19 实机报障）。"""

_BANGE_DISCARD_COUNT = 2
"""♣ 分支的常量张数；**不足则弃光**（账本 L1487，《规则集》算例 =【英魂】）。"""

_BANGE_DRAW_COUNT = 2
"""♦ 分支的摸牌张数（牌面「两张」）。"""

_JIE_BANGE_DRAW_COUNT = 3
"""界【悲歌】♦ 分支的摸牌张数（牌面「三张」）。"""

_BANGE_X_KEY = "bange_x"
"""帧私有：界【悲歌】♥ 段的 X（**首次进入效果时定格**的此次伤害值，重入不重算）。"""

_ASK_JIE_BANGE_DISCARD = "hero.jie_caiwenji.bange.discard"
"""界【悲歌】♣ 分支的手写询问位置（`tests/test_ask_points.py` 要求逐处唯一）。"""

_JIE_BANGE_DISCARD_STEP = f"{JIE_BANGE}:discard"
"""界【悲歌】♣ 那一问的 ``skill_id``（投影按冒号后那段查 ``step_requirements['discard']``）。"""


def _bange_skill_id(frame: Any) -> str:
    """这一趟【悲歌】跑的是标版还是界版（被动钩子帧只有 ``running_skill``）。"""
    return str(frame.data.get(RUNNING_SKILL_KEY) or BANGE)


def _bange_key(skill_id: str, key: str) -> str:
    """帧私有键按版本隔离：标 / 界两条【悲歌】能在同一伤害帧里各跑一次。"""
    return f"jie_{key}" if skill_id == JIE_BANGE else key


def _bange_source(state: Any, frame: Any) -> int | None:
    """这次伤害的**来源**座位；无来源 / 已阵亡 ⇒ ``None``（♣♠ 两段整段不发生）。"""
    source = frame.data.get("source")
    if source is None:
        return None
    source = int(source)
    if not state.player(source).alive:
        return None
    return source


def _bange_condition(host: Any, frame: Any) -> bool:
    """触发条件：**任何角色**受到【杀】**家族**造成的伤害 ∧ 持有者有牌可弃。

    三处故意的读法：

    - **不判"挨打的是谁"**（「一名角色」含自己，账本 L1253）：持有者身份只决定成本步问谁，
      故这条条件进 `EXEMPT_OWNER_SELF_CHECK`（与【仁心】/【霜怀】同形）。
    - **牌族**走 :func:`~sgs.effects.is_slash`（普通 / 火 / 雷 / 转化与虚拟产物同族），
      不写牌名字面量 —— 该站点在 `tests/test_card_family_sites.py` 登记为 `FAMILY`。
    - **付得起**才问：自己手牌 + 装备区都空 ⇒ 候选阶段就不产出（连「是否发动」都不发）。
      「一张牌」= 手牌 + 装备区，**不含判定区**（默认读法（一）②⑤，账本 L1252）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    card = frame.data.get("card")
    if card is None or not is_slash(behavior_for(card)):
        return False
    player = host.state.player(int(owner))
    return bool(player.alive and (player.hand or player.equip))


def _bange_effect(host: Any, frame: Any, answers: Any) -> Any:
    """提交点：弃成本牌 → 判定 → 四花色四结局。

    **标 / 界共用**这一份段机（按帧上的 ``running_skill`` 分版本，jie-shan-batch 票 01）：
    界版差异只有三处——帧私有键加 ``jie_`` 前缀（标 / 界两条【悲歌】能在同一伤害帧里各跑
    一次，游标不能串）、♥ 回复量 = **此次伤害的最终伤害值**（``frame.data["amount"]``，
    账本 L1406 / L1514 / L2364）、♦ 摸三张。X 首次进入效果时**定格**进帧私有键。

    四段各一个帧私有游标（成本 / 判定 / 花色 / 收尾）：弃牌会内联派发「失去牌后」、
    判定压 JUDGE 子帧、♣ 的弃置也会挂起，重入既不重做也不漏做（G7）。
    ♣ 的选牌步在**收尾游标之前**：``ask_selection`` 的答案靠帧内缓存续跑，先落收尾位会把
    重入时该领的那份答案跳过。
    """
    state = host.state
    skill_id = _bange_skill_id(frame)
    paid_key = _bange_key(skill_id, _BANGE_PAID_KEY)
    judged_key = _bange_key(skill_id, _BANGE_JUDGED_KEY)
    suit_key = _bange_key(skill_id, _BANGE_SUIT_KEY)
    done_key = _bange_key(skill_id, _BANGE_DONE_KEY)
    announced_key = _bange_key(skill_id, _BANGE_ANNOUNCED_KEY)
    owner = int(frame.data.get("skill_owner", frame.data[MATCH_OWNER_KEY]))
    victim = int(frame.data.get("target", owner))
    if not frame.data.get(paid_key):
        picked = tuple(int(card_id) for card_id in answers.get("card", ()))
        if not picked:
            # 防御分支：``optional=False`` 时引擎不会给空答案；直接调用方硬塞空元组时收尾。
            return None
        frame.data[paid_key] = True
        control = host.move_in_frame(
            frame,
            state.refs(picked),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    if not frame.data.get(judged_key):
        frame.data[judged_key] = True
        host.open_skill_judgment(frame, victim, skill_id)
        return "stay"
    if judgment_terminated(frame):
        # 判定被【讨乱】一类终止（皇甫嵩票 02）：结果不生效 ⇒ 四花色一段都不结算。
        frame.data[done_key] = True
        return None
    if suit_key not in frame.data:
        judge_card = frame.data.pop(SKILL_JUDGMENT_CARD_KEY, None)
        # 同帧的布尔结果只有本技能读（判定是刚开的、没有别人写），取完即弹。
        frame.data.pop("skill_result", None)
        frame.data[suit_key] = None if judge_card is None else judge_card.suit
    if frame.data.get(done_key):
        return None
    suit = frame.data[suit_key]
    if not frame.data.get(announced_key):
        # **判定之后的演出**（用户 2026-12-19 窗口裁定："为悲歌判定后执行效果时，增加演出
        # （语音 + 墨字）"）：公告点在"效果真的开跑"那一刻，不是"是否发动"那一次。
        # 只有一条帧内游标 ⇒ 挂起续跑（♣ 的选牌 / ♦ 的摸牌 / 子帧）不重飘；判定被终止的
        # 那一支在上面就返回了，故**不公告**（效果没执行）。它只写帧外缓冲
        # （`Engine.skill_activations`，墨字 + 语音由接入层读），不进记录流、不消耗随机数。
        frame.data[announced_key] = True
        host.announce_skill(owner, skill_id)
    if suit == Suit.CLUB.value:
        return _bange_club(host, frame, skill_id=skill_id)
    frame.data[done_key] = True
    if suit == Suit.HEART.value:
        if state.player(victim).alive:
            # 满体力时回复 0 点，仍算结算过（张数 / 点数由帧夹住）。
            x_key = _bange_key(skill_id, _BANGE_X_KEY)
            if x_key not in frame.data:
                # 界版：X = 此次伤害的**最终**伤害值（过 DAMAGE_TAKE_AMOUNT / DAMAGE_CAP；
                # 护甲吸收仍算全额）。首次进入效果时定格，重入不重算。
                frame.data[x_key] = max(0, int(frame.data.get("amount", 0)))
            host.push_frame(
                FrameKind.RECOVER,
                {
                    "source": owner,
                    "targets": (victim,),
                    "card": None,
                    "use_timing": frame.data.get("use_timing"),
                    "amount": int(frame.data[x_key]) if skill_id == JIE_BANGE else 1,
                },
                timing=Timing.RECOVER_VALUE,
            )
        return None
    if suit == Suit.DIAMOND.value:
        if state.player(victim).alive:
            draw = _JIE_BANGE_DRAW_COUNT if skill_id == JIE_BANGE else _BANGE_DRAW_COUNT
            # 两堆皆空 ⇒ 平局（既有口径），由引擎自己收口。
            if host.draw_for_hand(frame, victim, draw) == "stay":
                return "stay"
        return None
    if suit == Suit.SPADE.value:
        source = _bange_source(state, frame)
        if source is not None:
            # 「翻面」是 **toggle**：背面朝上时翻回正面、不跳回个回合。
            host.set_flipped(frame, source, not state.player(source).flipped)
        return None
    return None


def _bange_club(host: Any, frame: Any, *, skill_id: str) -> Any:
    """♣ 分支的入口（标 / 界各一枚询问位置常量；选牌体是下面那个转发 helper）。"""
    done_key = _bange_key(skill_id, _BANGE_DONE_KEY)
    if skill_id == JIE_BANGE:
        return _bange_club_pick(
            host,
            frame,
            done_key=done_key,
            ask_owner=_ASK_JIE_BANGE_DISCARD,
            skill_id_text=_JIE_BANGE_DISCARD_STEP,
        )
    return _bange_club_pick(
        host,
        frame,
        done_key=done_key,
        ask_owner=_ASK_BANGE_DISCARD,
        skill_id_text=_BANGE_DISCARD_STEP,
    )


def _bange_club_pick(
    host: Any, frame: Any, *, done_key: str, ask_owner: str, skill_id_text: str
) -> Any:
    """♣ 分支：伤害来源**由自己选**弃置两张牌（手牌 + 装备区；不足则弃光）。

    ``ask_owner`` = 询问位置常量（转发形参，`tests/test_ask_points.py` 的唯一约定）；
    ``skill_id_text`` = 这一问的 ``skill_id``（投影按冒号后那段查 ``step_requirements``）。
    """
    state = host.state
    source = _bange_source(state, frame)
    if source is None:
        # 无来源 / 来源在结算中已死 ⇒ 该段整段不发生（不发空询问）。
        frame.data[done_key] = True
        return None
    player = state.player(source)
    available = len(player.hand) + len(player.equip)
    if available <= 0:
        frame.data[done_key] = True
        return None
    count = min(_BANGE_DISCARD_COUNT, available)
    picked = host.ask_selection(
        frame,
        owner=ask_owner,
        key="bange:source_discard",
        actor=source,
        timing=Timing.DAMAGE_AFTER_TAKE,
        spec=SelectionSpec(
            zones=(Zone.HAND, Zone.EQUIP),
            total=(count, count),
            optional=False,
        ),
        # 应答的是**来源本人**（"伤害来源弃置"由他挑）⇒ 铺他自己的手牌 + 装备区，
        # 且牌面对本人可见（`reveal_hand=True`）：前端据此走 own-zone-pick 牌桌直选，
        # 不落到提示区的卡牌选项（用户 2026-12-19 报障）。
        build_face=lambda: host.selection_face(
            source, (Zone.HAND, Zone.EQUIP), reveal_hand=True
        ),
        # 提示区的问法读 `:discard` 那一步（「伤害来源弃置两张牌」）；漏了它投影会退回
        # SELECT_CARDS 的兜底键 `card` = 成本步的「弃置一张牌」（用户 2026-12-19 报障）。
        skill_id=skill_id_text,
    )
    if host.suspended(picked):
        return "stay"
    frame.data[done_key] = True
    if host.cancelled(picked) or not picked:
        return None
    control = host.move_in_frame(
        frame,
        state.refs(tuple(int(card_id) for card_id in picked)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=source,
        actor=source,
    )
    return "stay" if control == "stay" else None


BANGE_FLOW = SkillFlow(
    name="bange",
    steps=(
        PickCards(zones=(Zone.HAND, Zone.EQUIP), lo=1, hi=1, key="card", optional=False),
    ),
    effect=_bange_effect,
)
"""【悲歌】的一步清单（弃置一张自己的牌）；判定与四花色住在 ``effect`` 里。

必须是**模块级具名常量**：`tests/test_ask_points.py` 只发现模块级 ``SkillFlow`` 实例。
"""

JIE_BANGE_FLOW = SkillFlow(
    name="jie_bange",
    steps=(
        PickCards(zones=(Zone.HAND, Zone.EQUIP), lo=1, hi=1, key="card", optional=False),
    ),
    effect=_bange_effect,
)
"""界【悲歌】的一步清单：与标版**同一步骤、同一 effect**，只多一枚**逐流程唯一**的名字。

名字必须另起：标 / 界两条【悲歌】能在**同一伤害帧**里各触发一次（任一角色挨【杀】都问），
而步骤的询问位置是 ``(flow.name, index)``、答案按 ``(owner, key)`` 帧内缓存 —— 共用
``"bange"`` 会让后一条读回前一条已用掉的成本牌。
"""


def _bange_definition(skill_id: str, requirement: str, flow: SkillFlow) -> SkillDef:
    """【悲歌】的声明（B 族：``DAMAGE_AFTER_TAKE`` 钩子 + 一步清单；``preactivated`` 让成本步进清单）。

    ``skill_id`` / ``requirement`` / ``flow`` 参数化给界版共用段机（jie-shan-batch 票 01）。
    """
    return SkillDef(
        skill_id=skill_id,
        locked=False,
        carrier=CarrierKind.HERO,
        skill_type=SkillType.NORMAL,
        hooks=(
            Hook(
                Timing.DAMAGE_AFTER_TAKE,
                condition=_bange_condition,
                flow=flow,
            ),
        ),
        requirement=requirement,
        step_requirements=_BANGE_STEP_REQUIREMENTS,
        preactivated=True,
    )


# 「断肠」标签的名称与说明（Q4 / Q5：无效果标记 + 座位标签，两条通道共用这一个字面量）。
DUANCHANG_MARKER = "断肠"
DUANCHANG_MARKER_DESCRIPTION = "因蔡文姬【断肠】失去所有武将技能"


def _duanchang_condition(host: Any, frame: Any) -> bool:
    """触发条件：**死的是持有者自己** ∧ 有一个可结算的 ``killer``。

    ``killer`` 由 ``death_before_start`` 定格（= 致死的伤害来源 ∧ 来源 ≠ 死者，账本 L2006）：
    失去体力 / 闪电 / 自杀 / 技能直接致死都没有它 ⇒ 整段不发生（零 delta、不贴标签）；
    同批先死的那位在 ``enter_death`` 里已经 ``alive=False`` ⇒ 也整段不发生。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("target") != owner:
        return False
    killer = frame.data.get("killer")
    if killer is None:
        return False
    killer = int(killer)
    if killer == int(owner):
        return False
    return bool(host.state.player(killer).alive)


def _duanchang_skill_ids(state: Any, killer: int) -> tuple[str, ...]:
    """killer 此刻**拥有**的、会被失去的技能 id（解析序；去重）。

    两条判据（用户 2026-12-19 裁定 Q1–Q3 / 票 01 / 02）：

    - ``include_suppressed=True``：被「非锁定技失效」挡住的技能**仍然是**他有的技能，照样失去；
    - 只认 ``HERO_CARD`` + ``GRANTED``：``DERIVED``（同座位派生随 A 一起不产出、附随技能
      只随源头 ⇒ 票 02）、``MARKER`` / ``CARD_TAG``（状态类效果）、``EQUIPMENT_CARD`` /
      ``VIRTUAL_GRANT``（装备技能）、``RELIC`` / ``GLOBAL``（遗物 / 副本技能）**都不失去**
      ——即 tip 的「除因其他角色的技能的状态类效果、因其他角色的技能赋予的衍生附随技能外」。
    """
    found: list[str] = []
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner != killer:
            continue
        if instance.source.kind not in (
            SkillSourceKind.HERO_CARD,
            SkillSourceKind.GRANTED,
        ):
            continue
        if instance.skill_id in found:
            continue
        found.append(instance.skill_id)
    return tuple(found)


def _duanchang(host: Any, frame: Any) -> Any:
    """【断肠】：**先**逐条 ``lose_skill``、**后**贴「断肠」标签。

    顺序不能反：``lose_skill`` 的后果链里有 ``_drop_markers_of_lost_skill``（按
    ``source_seat`` + ``source_skill_id`` 擦标记），而标签记的正是【断肠】自己的 id —— 先贴
    再失去，标签会被自己擦掉（用户 Q4：killer 本来一条技能都没有也**贴**）。

    标签的 ``source_seat`` 记 **killer 自己**（不是蔡文姬）：``_clear_dead_markers`` 清两类
    标记——"死者自己的"与"``source_seat`` == 死者的"——而蔡文姬正是这一刻死的；记成她就
    「刚贴上就被清」。记 killer ⇒ 寿命正好是"一直存在到**他**阵亡"。
    """
    state = host.state
    killer = int(frame.data["killer"])
    skill_id = str(frame.data.get(RUNNING_SKILL_KEY) or DUANCHANG)
    for skill_id_lost in _duanchang_skill_ids(state, killer):
        host.lose_skill(killer, skill_id_lost, frame=frame)
    host.add_marker(
        frame,
        killer,
        name=DUANCHANG_MARKER,
        source_seat=killer,
        source_skill_id=skill_id,
        count=1,
        max_count=1,
        description=DUANCHANG_MARKER_DESCRIPTION,
    )
    return None


def _duanchang_definition(skill_id: str, requirement: str) -> SkillDef:
    """【断肠】的声明：锁定技 ⇒ 零询问、零步骤的**纯 handler**（样板 = 【武魂】②）。

    ``badge = BadgeKind.WINDOW``（用户 Q5）：座位标签「断肠」走既有的 ``hero_tags`` 通道
    （`tools/sgs_web/projection.py` 的 ``BADGE_PROVIDERS``，``ANY_SEAT`` 档）；无效果标记
    那一半是**引擎事实**（``marker_change`` + 座位的 marker 行），不经过这里。

    标 / 界共用这一条声明工厂（jie-shan-batch 票 01）：差异只有全限定 id，标签的
    ``source_skill_id`` 由 handler 按帧上的 ``running_skill`` 取（界版自己的 id）。
    """
    return SkillDef(
        skill_id=skill_id,
        locked=True,
        carrier=CarrierKind.HERO,
        skill_type=SkillType.NORMAL,
        hooks=(
            Hook(
                Timing.DEATH_ON,
                condition=_duanchang_condition,
                handler=_duanchang,
            ),
        ),
        requirement=requirement,
        badge=BadgeKind.WINDOW,
    )


def _caiwenji_skill_definitions() -> tuple[SkillDef, ...]:
    """蔡文姬（标 / 界）的四条技能声明：悲歌 ×2 + 断肠 ×2（jie-shan-batch 票 01）。"""
    return (
        _bange_definition(BANGE, BANGE_REQUIREMENT, BANGE_FLOW),
        _duanchang_definition(DUANCHANG, DUANCHANG_REQUIREMENT),
        _bange_definition(JIE_BANGE, JIE_BANGE_REQUIREMENT, JIE_BANGE_FLOW),
        _duanchang_definition(JIE_DUANCHANG, DUANCHANG_REQUIREMENT),
    )


# ---------------------------------------------------------------------------
# 邓艾（矫然的壮士）：【屯田】+【凿险】+ ☆【急袭】（shan-dengai 票 01）
#
# 牌面逐字见文件头。三条技能的关键取值（用户 2026-12-19 签）：
#
# - **触发粒度**＝「于回合外失去牌」没有「一张」这类限定词 ⇒ **一次操作一次**
#   （账本 L1994，同 text 的谋【明哲】已签）。判据只有一份：`move_after.loses_card`
#   （L2210 §5.53：牌真正离开自己的手牌区 / 装备区；上装备、装备收回手牌、区内重排、
#   使用装备牌都不算）。「回合外」= `state.turn_seat` 不是自己（额外回合算自己的回合）。
# - **判定牌的去处**：非♥ ⇒ 不经弃牌堆、直接置于自己武将牌上（`keep_card=True` +
#   `place_on_hero_card`；区键 = `owner:屯田`）；♥ ⇒ 按正常判定结算进弃牌堆。
#   判定被【讨乱】一类终止 / 判定牌已被别人获得 ⇒ 零田（`judgment_terminated` /
#   `locate != PROCESSING`）。
# - **距离**：`DISTANCE` 主体侧 −(田数)（`ctx.owner != ctx.subject` ⇒ 原样返回），
#   下限 1 由距离管道在链后夹住（`effects/actions.py:distance`）。
# - **田离开不算失去牌**（L2210 + `GLOSSARY.md`「失去（牌）」）⇒ 屯田**不会**被急袭回环触发。
# ---------------------------------------------------------------------------

DENGAI = "dengai"
"""神话再临-山包·邓艾的武将 id。"""

DENGAI_TUNTIAN = hero_skill_id(DENGAI, "tuntian")
"""【屯田】的全限定技能 id。"""

DENGAI_ZAOXIAN = hero_skill_id(DENGAI, "zaoxian")
"""【凿险】的全限定技能 id（觉醒技）。"""

DENGAI_JIXI = hero_skill_id(DENGAI, "jixi")
"""☆【急袭】的全限定技能 id（由【凿险】授予；声明住 ``active.py`` 的 ``ACTIVE_SKILLS``）。"""

DENGAI_TIAN = "田"
"""武将牌上那个放置区的名字（牌面「称为“田”」）。只作展示/说明用——区键仍取技能实例。"""

_TUNTIAN_STAGE = "tuntian_stage"
"""帧私有段游标：``None`` = 还没判定；``"judge"`` = 判定已压帧、等它出栈；``"done"`` = 收尾。"""

_ZAOXIAN_TIAN_MIN = 3
"""「“田”的数量不小于3」的下限。"""

_ZAOXIAN_ANNOUNCED = "zaoxian_announced"
"""帧私有：觉醒演出已经放出去（重入不重复念）。"""

_ZAOXIAN_HP_MAX_DONE = "zaoxian_hp_max_done"
"""帧私有：减上限已经压过 ``MAXLIFE`` 帧（游标先落、再压帧）。"""

_ZAOXIAN_GRANTED = "zaoxian_granted"
"""帧私有：☆【急袭】已经授予。"""

TUNTIAN_REQUIREMENT = (
    "当你于回合外失去牌时，你可以进行一次判定，若结果不为♥️，你将此判定牌置于你的武将牌上，"
    "称为“田”（你计算与其他角色的距离时减少“田”的数量）"
)

ZAOXIAN_REQUIREMENT = (
    "觉醒技，准备阶段，若“田”的数量不小于3，你减1点体力上限，然后获得技能“急袭”"
)

# ---- 界限突破-山包·界邓艾（jie-shan-batch 票 02；用户 2026-12-15 签「同意」）----
# 【屯田】= B 档小改（源 `hero.dengai.tuntian`）：唯一行为差 = ♥ 分支从「判定牌进弃牌堆」
#   改成**获得此判定牌**（进手牌，PUT；先例【天妒】）；其余逐条沿用源。
# 【凿险】= B 档小改（源 `hero.dengai.zaoxian`）：牌面逐字同，**授予表换 `hero.jie_dengai.jixi`**。
# ☆【急袭】= C 档同文对（源 `hero.dengai.jixi`）：同一段机，按 `skill_id` 映射读各自的「田」区。
# 标 / 界两版「田」区键各自独立（`owner:hero.<武将>.tuntian`）⇒ 同局互不可见。

JIE_DENGAI = "jie_dengai"
"""界限突破-山包·界邓艾的武将 id（数据表 ``heroes.jie.json``）。"""

JIE_DENGAI_TUNTIAN = hero_skill_id(JIE_DENGAI, "tuntian")
"""界邓艾【屯田】的全限定技能 id（也是界版「田」区的区键实例段）。"""

JIE_DENGAI_ZAOXIAN = hero_skill_id(JIE_DENGAI, "zaoxian")
"""界邓艾【凿险】的全限定技能 id（觉醒技）。"""

JIE_DENGAI_JIXI = hero_skill_id(JIE_DENGAI, "jixi")
"""界邓艾 ☆【急袭】的全限定技能 id（由界凿险授予；声明住 ``active.py``）。"""

JIE_TUNTIAN_REQUIREMENT = (
    "当你于回合外失去牌时，你可以进行一次判定，若结果为♥️，则你获得此判定牌，否则你将此判定牌"
    "置于你的武将牌上，称为“田”（你计算与其他角色的距离时减去“田”的数量）"
)
"""界【屯田】的牌面逐字（素材盘 `界限突破-山包/界邓艾/技能.txt` L13）。"""

_TUNTIAN_SKILL_KEY = "tuntian_skill"
"""帧私有：这一趟【屯田】跑的是哪一版（判定续跑帧会继承该格；`running_skill` 随派发返回还原）。"""

_ZAOXIAN_SKILL_KEY = "zaoxian_skill"
"""帧私有：这一趟【凿险】跑的是哪一版（授予表 / 演出按它取）。"""


def _tuntian_key(skill_id: str, key: str) -> str:
    """帧私有键按版本隔离（标 / 界两条【屯田】能在同一失去牌帧里各触发一次）。"""
    return f"jie_{key}" if skill_id == JIE_DENGAI_TUNTIAN else key



def dengai_tian_zone_key(seat: int, skill_id: str = DENGAI_TUNTIAN) -> str:
    """邓艾**自己**武将牌上那个「田」区的区键（`owner:屯田`）。

    区键的 `owner` = 放置技能实例的持有者（邓艾自己），宿主座位也是他（田只扣在自己身上）。
    取 :func:`~sgs.skills.catalog.hero_card_zone_key` 而不是自己拼字符串：区键形状是
    `place_on_hero_card` / `_drop_hero_zones_of_lost_skill` / 投影三处共用的同一份事实。

    ``skill_id`` 缺省 = 标准【屯田】；界邓艾传 ``JIE_DENGAI_TUNTIAN``（两版「田」区各自独立，
    jie-shan-batch 票 02）。
    """
    return hero_card_zone_key(seat, skill_id)


def dengai_tian_ids(
    state: Any, seat: int, skill_id: str = DENGAI_TUNTIAN
) -> tuple[int, ...]:
    """``seat`` 武将牌上「田」区的牌 id（没有区 / 区空 ⇒ 空元组）。

    **纯读**：不建区、不变状态。距离修饰器与急袭的候选面都读这一个口子（第三份实现就是漂移）。
    """
    return state.hero_zone(seat, dengai_tian_zone_key(seat, skill_id))


def _tuntian_condition(host: Any, frame: Any) -> bool:
    """「当你于回合外失去牌时」：回合外 ∧ 这次操作里我真的失去了牌。

    - **回合外** = ``state.turn_seat != 自己``（`turn_seat is None` 的人为局面算回合外，
      与 `heroes._outside_turn` 同一条判据）；
    - **失去** = :func:`~sgs.skills.move_after.loses_card`（唯一判据，读**操作末态**）：
      上装备 / 装备收回手牌 / 区内重排 / 使用装备牌都不算；一次操作失去 N 张只算**一次**事件；
    - 已阵亡者不再发动（同【明哲】：死者不派发、也不问死者）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    seat = int(owner)
    state = host.state
    if not state.player(seat).alive:
        return False
    if state.turn_seat == seat:
        return False
    move = move_event(frame)
    return move is not None and loses_card(move, seat)


def _tuntian_effect(host: Any, frame: Any, answers: Any) -> Any:
    """提交点：判定 → 非♥ 置于武将牌上 / ♥ 进弃牌堆（界版：♥ **获得此判定牌**）。

    **判定牌留在处理区**（`keep_card=True`，框架 = 神郭嘉【慧识】）：声明了它就必须在收尾前
    把牌搬出处理区，故 ♥ 那一支由本函数自己搬（判定帧那时已出栈，`Engine.discard_judge_card`
    够不着它）：标版进弃牌堆，**界版进手牌（`move_in_frame(HAND, PUT)`，先例【天妒】）**。

    段游标先落、再压帧 / 再搬牌（§3.1 的重入纪律）：判定帧出栈、放置搬牌内联的钩子提问都会
    重入本函数，已经做过的段不能再来一遍。标 / 界共用这一份段机（按帧上的 ``running_skill``
    分版本）：技能 id 首进时**定格**进帧私有（判定续跑帧会继承该格），游标键按版本隔离。
    """
    del answers
    state = host.state
    owner = int(frame.data["skill_owner"])
    skill_id = frame.data.get(_TUNTIAN_SKILL_KEY)
    if skill_id is None:
        skill_id = _running_skill(frame, DENGAI_TUNTIAN)
        frame.data[_TUNTIAN_SKILL_KEY] = skill_id
    stage_key = _tuntian_key(skill_id, _TUNTIAN_STAGE)
    stage = frame.data.get(stage_key)
    if stage is None:
        frame.data[stage_key] = "judge"
        host.open_skill_judgment(frame, owner, skill_id, keep_card=True)
        return "stay"
    if stage != "judge":
        return None
    if judgment_terminated(frame):
        # 判定被【讨乱】一类终止：结果不生效 ⇒ 零田（终止判定牌的收尾由引擎 force 兜住）。
        frame.data[stage_key] = "done"
        return None
    if SKILL_JUDGMENT_CARD_KEY not in frame.data:
        # **判定还在飞**：MOVE_AFTER 的续跑帧不在结算栈上，引擎"先把这一帧跑完"那条契约
        # 对它不成立（`_step` 里 `_flush_pending_move` 排在 `stack.step` **之前**）⇒ 判完
        # 之前会被重入一次。这里原地等一下，下一次 `_step` 把 JUDGE 帧推进一步。
        return "stay"
    frame.data[stage_key] = "done"
    judge_card = frame.data.pop(SKILL_JUDGMENT_CARD_KEY, None)
    frame.data.pop("skill_result", None)  # 同帧的布尔结果只有本技能读，取完即弹
    if judge_card is None:
        return None  # 判定没产出（短摸平局已收局）
    if locate(state, judge_card.card_id) != ZoneRef(Zone.PROCESSING):
        # 判定牌已被别人拿走（【天妒】一类）：这张牌不再由本技能搬。
        return None
    if judge_card.suit == Suit.HEART.value:
        if skill_id == JIE_DENGAI_TUNTIAN:
            # 界版：获得此判定牌（进手牌 = 获得，账本 L1271；先例 = 天妒 tiandu_handler）。
            control = host.move_in_frame(
                frame,
                (judge_card,),
                to_zone=ZoneRef(Zone.HAND, owner),
                reason=MoveReason.PUT,
                owner=owner,
                actor=owner,
            )
            return "stay" if control == "stay" else None
        control = host.move_in_frame(
            frame,
            (judge_card,),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.JUDGE,
            owner=owner,
            actor=owner,
        )
        return "stay" if control == "stay" else None
    control = host.place_on_hero_card(
        frame,
        owner=owner,
        skill_id=skill_id,
        holder=owner,
        cards=(judge_card,),
    )
    return "stay" if control == "stay" else None


TUNTIAN_FLOW = SkillFlow(name="tuntian", steps=(), effect=_tuntian_effect)
"""【屯田】的零步流水线：判定与放置都住 ``effect``（"是否发动"那一问由派发环发）。

零步是**有意的**：判定牌只有处理区里那张，步骤语言表达不了"先判、再按花色决定去处"；
同姿态 = 【慧识】/【排异】。
"""


def _tuntian_distance(state: Any, ctx: Any, current: Any) -> Any:
    """``DISTANCE`` 回调：「你计算与其他角色的距离时减少“田”的数量」。

    主体侧才减（``ctx.owner != ctx.subject`` ⇒ 原样返回；修饰器链遍历全体存活实例，缺这一条
    会把别人算邓艾的距离也减掉）。**纯读**：只数武将牌上那个区的张数，不调
    :func:`~sgs.effects.distance`（会重入自己）。下限 1 由距离管道在链后夹住。

    标 / 界共用（按 ``ctx.skill_id`` 取各自版本「田」区；jie-shan-batch 票 02）。
    """
    if ctx.owner != ctx.subject:
        return current
    tuntian_id = (
        JIE_DENGAI_TUNTIAN if ctx.skill_id == JIE_DENGAI_TUNTIAN else DENGAI_TUNTIAN
    )
    fields = len(dengai_tian_ids(state, int(ctx.owner), tuntian_id))
    return current if not fields else current - fields


def _tuntian_definition(skill_id: str, requirement: str) -> SkillDef:
    """【屯田】的声明：非锁定触发技（问"是否发动"）+ 一条距离修饰器 + 放置类技能。

    ``skill_id`` / ``requirement`` 参数化给界版共用段机（jie-shan-batch 票 02）。
    """
    return SkillDef(
        skill_id=skill_id,
        locked=False,
        carrier=CarrierKind.HERO,
        skill_type=SkillType.NORMAL,
        # 放置类技能必须在代码侧登记（数据侧还要写 placement 三项，加载期双向核对）。
        places_on_hero_card=True,
        hooks=(Hook(Timing.MOVE_AFTER, flow=TUNTIAN_FLOW, condition=_tuntian_condition),),
        modifiers=(Modifier(ModifierPoint.DISTANCE, _tuntian_distance),),
        requirement=requirement,
    )


def _zaoxian_condition_for(skill_id: str):
    """【凿险】的条件（按技能 id 现建闭包：标 / 界两版各一条）。

    条件在**候选收集期**求值，那时派发环还没把 ``running_skill`` 写进帧 ⇒ 版本必须烘进
    闭包（先例 = `_hunzi_condition_for`）。时机由 ``awakening_skill_verdict`` 恒判；
    条件 = 自己那张武将牌上的「田」≥ 3（界版读界版的田区）。
    """
    tuntian_id = (
        JIE_DENGAI_TUNTIAN if skill_id == JIE_DENGAI_ZAOXIAN else DENGAI_TUNTIAN
    )

    def condition(host: Any, frame: Any) -> bool:
        verdict = awakening_skill_verdict(host, frame, skill_id)
        if verdict is not None:
            return verdict
        owner = frame.data.get(MATCH_OWNER_KEY)
        if owner is None:
            return False
        return (
            len(dengai_tian_ids(host.state, int(owner), tuntian_id)) >= _ZAOXIAN_TIAN_MIN
        )

    return condition


_zaoxian_condition = _zaoxian_condition_for(DENGAI_ZAOXIAN)
"""标版【凿险】的条件（保留旧名：既有断言按它取；界版用 :func:`_zaoxian_condition_for`）。"""


def _zaoxian_effect(host: Any, frame: Any, answers: Any) -> Any:
    """提交点：演出 → 减 1 点体力上限 → 存活检查 → 授予 ☆【急袭】。

    次序 = 牌面「你减1点体力上限，然后获得技能“急袭”」。觉醒是**演出**（与【志继】同一条：
    强制段派发环默认不公告，这一句由效果自己念，位置在减上限之前）。
    **减死即收尾**（规则 4.18）：上限减到 0 ⇒ ``MAXLIFE`` 帧里直接死亡 ⇒ 不再授予。
    觉醒后**不失去自身**（只落 `_AWAKENED` 位，整局一次），故这里不 ``lose_skill``。

    标 / 界共用（jie-shan-batch 票 02）：授予表按技能 id 查（界版授 `hero.jie_dengai.jixi`）。
    """
    del answers
    owner = int(frame.data["skill_owner"])
    skill_id = frame.data.get(_ZAOXIAN_SKILL_KEY)
    if skill_id is None:
        skill_id = _running_skill(frame, DENGAI_ZAOXIAN)
        frame.data[_ZAOXIAN_SKILL_KEY] = skill_id
    if not frame.data.get(_ZAOXIAN_ANNOUNCED):
        frame.data[_ZAOXIAN_ANNOUNCED] = True
        announce = getattr(host, "announce_skill", None)
        if announce is not None:
            announce(owner, skill_id)
    if not frame.data.get(_ZAOXIAN_HP_MAX_DONE):
        frame.data[_ZAOXIAN_HP_MAX_DONE] = True  # 游标先落、再压帧（§3.1）
        if host.reduce_hp_max(frame, owner, 1) == "stay":
            return "stay"
    if not host.state.player(owner).alive:
        return None  # 减死即收尾（规则 4.18）：不再授予
    if not frame.data.get(_ZAOXIAN_GRANTED):
        frame.data[_ZAOXIAN_GRANTED] = True
        granted = (
            JIE_DENGAI_JIXI if skill_id == JIE_DENGAI_ZAOXIAN else DENGAI_JIXI
        )
        host.grant_skill(owner, granted, frame=frame)
    return None


ZAOXIAN_FLOW = SkillFlow(name="zaoxian", steps=(), effect=_zaoxian_effect)
"""【凿险】的零步流水线：演出 → 减上限 → 授予（"强制段跑步骤"今天零载体，与【志继】同形）。"""


def _zaoxian_definition(skill_id: str, requirement: str) -> SkillDef:
    """【凿险】的声明（觉醒技：条件满足时强制发动，不问"是否发动"）。"""
    return SkillDef(
        skill_id=skill_id,
        locked=False,
        carrier=CarrierKind.HERO,
        # 觉醒技：满足条件时**强制**发动（派发环按 `skill_type` 判，不并进 `locked`）。
        skill_type=SkillType.AWAKENING,
        hooks=(
            Hook(
                Timing.PHASE_PREPARE,
                flow=ZAOXIAN_FLOW,
                condition=_zaoxian_condition_for(skill_id),
            ),
        ),
        requirement=requirement,
    )


def _dengai_skill_definitions() -> tuple[SkillDef, ...]:
    """邓艾（标 / 界）的四条技能声明：屯田 ×2 + 凿险 ×2（☆【急袭】的声明住 ``active.py``）。"""
    return (
        _tuntian_definition(DENGAI_TUNTIAN, TUNTIAN_REQUIREMENT),
        _zaoxian_definition(DENGAI_ZAOXIAN, ZAOXIAN_REQUIREMENT),
        _tuntian_definition(JIE_DENGAI_TUNTIAN, JIE_TUNTIAN_REQUIREMENT),
        _zaoxian_definition(JIE_DENGAI_ZAOXIAN, ZAOXIAN_REQUIREMENT),
    )


def shan_skill_definitions() -> tuple[SkillDef, ...]:
    """山包住本模块的武将技能（姜维【志继】/ 孙策【激昂】【魂姿】/ 神赵云【绝境】【龙魂】/
    蔡文姬【悲歌】【断肠】/ 邓艾【屯田】【凿险】）。

    姜维的另外两条住各自的族模块（A 族【挑衅】、G 族 ☆【观星】）；孙策的另外三条也各回
    各家（A 族主公技【制霸】住 ``active.py``、L 族 ☆【英姿】住 ``phase_body.py``、
    英魂族 ☆【英魂】住 ``hero_lin.py``）；神赵云的两条都是"钩子 + 修饰器 / 散装转化"
    ⇒ 本模块（族归属见文件头）；蔡文姬的两条都是"钩子 + handler / 一步清单" ⇒ 本模块；
    邓艾的 ☆【急袭】是 A 族 ⇒ 声明住 ``active.py``，本模块只留 id 与「田」的读取口。
    """
    return (
        _zhiji_definition(
            JIANGWEI_ZHIZHI,
            "觉醒技，准备阶段，若你没有手牌，你选择一项：1.回复1点体力；2.摸两张牌。"
            "若如此做，你减少1点体力上限，然后你获得技能“观星”",
        ),
        _zhiji_definition(JIE_JIANGWEI_ZHIZHI, JIE_ZHIZHI_REQUIREMENT),
        *_sunce_skill_definitions(),
        *_shen_zhaoyun_skill_definitions(),
        *_caiwenji_skill_definitions(),
        *_dengai_skill_definitions(),
    )

r"""一将成名-2012·钟会 / 界一将成名-2012·界钟会：**【权计】【自立】**（yijiang-2012-zhonghui 票 01 / 02）。

牌面（用户资产 `D:\SGS_HEROS\一将成名-2012\钟会\技能.txt` 逐字，OL 现行）：

    权计　当你受到1点伤害后，你可以摸一张牌并将一张手牌置于你的武将牌上，称为“权”
          （你的手牌上限增加“权”的数量）。
    自立　觉醒技，准备阶段，若“权”的数量不小于3，你选择一项：1.回复1点体力；2.摸两张牌。
          若如此做，你减1点体力上限，获得技能“排异”。

界钟会（`D:\SGS_HEROS\界一将成名-2012\界钟会\技能.txt`）只把【权计】的首句扩成两个触发面：

    权计　出牌阶段结束时，若你的手牌数大于体力值，**或**当你受到1点伤害后，你可以摸一张牌
          并将一张手牌置于你的武将牌上……

【自立】与 ☆【排异】两版**逐字相同** ⇒ 两个武将各持一条 ``SkillDef``、共用同一份流水线与回调
（skill id 各归各的），文案走**声明级覆盖**（`skill-authoring.md` §4 的 A4：短 id 表 ``_REQUIREMENTS``
按短 id 索引，标 / 界同短 id 会把另一版遮住）。

三处读法（票面 §0 / 账本）：

- **「1 点」⇒ 逐点**（账本 L1244 / L1249）：``Hook.per_point=True``，2 点伤害 = 两次完整发动；
- **「一张手牌」⇒ 只手牌**（账本 L1242②③；牌面明写"手牌"，不套"手牌 + 装备区"默认）；
- **「权」= `Zone.HERO` 上的真区域**（账本 L1236）：区键 = （座位, 本技能的实例键），
  故 `权计` 的区与别的放置区互不可见、互不归还；手牌上限的 **+ 权数** 是**查询期持续加式**
  （``HAND_LIMIT_REPLACE``；账本 L1233「手牌上限 = 双轴」）。

**放牌的时机**：牌面「摸一张牌**并**将一张手牌置于…」——摸到的牌也在候选里，故摸牌走
:attr:`~sgs.skills.flow.SkillFlow.prelude`（**接受之后、清单的牌池之前**），先例 = 界郭嘉【遗计】
（`damage_after.py:727` 的 ``_jie_yiji_prelude``）。拒绝发动 ⇒ 零摸牌；摸牌短牌堆 ⇒ 平局。

**自立为什么不写成 `PickOption` 步骤**：觉醒技走派发环的 ``forced`` 分支（不问"是否发动"），
而**强制段跑 `PickOption` 步骤今天零载体**（`catalog._run_item` 只判 ``flow`` 是否为空，代码上能跑，
但没有一条现成技能这么做过）⇒ 按【勤学】的既有形状落地：零步流水线 + effect 里手写
``ask_option``（`awakening.py:_qinxue_effect`）。"减死即收尾"同【潜心】/【破势】：上限减到 0 ⇒
体力置 0、直接死亡（账本 L1449），后续的授予不再结算。
"""

from __future__ import annotations

from typing import Any

from sgs.data import SkillType, color_of_suit, hero_skill_id
from sgs.effects import CarrierKind, Modifier, ModifierContext, ModifierPoint
from sgs.state import FrameKind, GameState, MoveReason, SelectionSpec, Zone, ZoneRef
from sgs.timing import Timing

from .awakening import awakening_skill_verdict
from .catalog import (
    MATCH_OWNER_KEY,
    RUNNING_SKILL_KEY,
    Hook,
    SkillDef,
    hero_card_zone_key,
)
from .damage_after import DAMAGE_POINT_KEY
from .flow import SkillFlow

__all__ = [
    "JIE_ZHONG_HUI",
    "JIE_ZHONGHUI_PAIYI",
    "JIE_ZHONGHUI_QUANJI",
    "JIE_ZHONGHUI_ZILI",
    "QUANJI_FLOW",
    "ZHONG_HUI",
    "ZHONGHUI_PAIYI",
    "ZHONGHUI_QUANJI",
    "ZHONGHUI_ZILI",
    "ZILI_DRAW",
    "ZILI_RECOVER",
    "XUNYOU",
    "ZHIYU",
    "ZHIYU_FLOW",
    "jie_zhonghui_skill_definitions",
    "quanji_count",
    "quanji_zone_key",
    "xunyou_skill_definitions",
    "zhonghui_skill_definitions",
]

ZHONG_HUI = "zhong_hui"
"""钟会（一将成名-2012）的武将 id。"""

JIE_ZHONG_HUI = "jie_zhong_hui"
"""界钟会（界一将成名-2012）的武将 id。"""

ZHONGHUI_QUANJI = hero_skill_id(ZHONG_HUI, "quanji")
ZHONGHUI_ZILI = hero_skill_id(ZHONG_HUI, "zili")
ZHONGHUI_PAIYI = hero_skill_id(ZHONG_HUI, "paiyi")
JIE_ZHONGHUI_QUANJI = hero_skill_id(JIE_ZHONG_HUI, "quanji")
JIE_ZHONGHUI_ZILI = hero_skill_id(JIE_ZHONG_HUI, "zili")
JIE_ZHONGHUI_PAIYI = hero_skill_id(JIE_ZHONG_HUI, "paiyi")
"""六个全限定技能 id（☆【排异】的声明住 ``active.py``：A 族声明只能住那一处）。"""

XUNYOU = "xunyou"
"""荀攸（一将成名-2012）的武将 id。"""

ZHIYU = hero_skill_id(XUNYOU, "zhiyu")
"""荀攸【智愚】的全限定技能 id。"""

_ASK_ZHIYU_DISCARD = "hero.xunyou.zhiyu.discard"
"""手写询问位置：【智愚】让伤害来源从自己的手牌里弃一张的选牌步。"""

_ZHIYU_DRAWN = "zhiyu_drawn"
_ZHIYU_REVEALED = "zhiyu_revealed"
_ZHIYU_UNIFORM = "zhiyu_uniform"
_ZHIYU_DISCARD_DONE = "zhiyu_discard_done"
"""帧私有游标：已摸 / 已展示 / 同色判据 / 来源已弃（每段可挂起，重入不重做）。"""

_QUANJI_DRAWN_KEY = "quanji_drawn"
"""帧私有槽名前缀：本次触发的"摸一张"已经做过（槽名再带伤害点号）。"""

_ASK_QUANJI_CARD = "quanji:card"
"""手写询问位置（选一张手牌置为「权」）：`tests/test_ask_points.py` ② 要求 ``owner=``
用模块级 ``_ASK_*`` 常量（closeout 轮把原来的字符串字面量登记成常量；值逐字不变）。"""

_QUANJI_PLACED_KEY = "quanji_placed"
"""帧私有槽名前缀：本次触发的牌已经搬到武将牌上（重入不重搬）。"""

_ZILI_CHOICE_KEY = "zili_choice"
"""帧私有：本次觉醒选的那一项（``zili:recover_one`` / ``zili:draw_two``）。"""

_ZILI_ANNOUNCED = "zili_announced"
"""帧私有：这次觉醒已经公告过（墨字 + 语音），重入不重复演出。"""

_ZILI_EFFECT_DONE = "zili_effect_done"
"""帧私有：选项效果（回复子帧 / 摸两张）已经发起（重入不重做）。"""

_ZILI_HP_MAX_DONE = "zili_hp_max_done"
"""帧私有：减 1 点体力上限已经做过（重入不重减）。"""

_ZILI_GRANTED = "zili_granted"
"""帧私有：☆【排异】已经授予（重入不重复授予）。"""

ZILI_RECOVER = "zili:recover_one"
ZILI_DRAW = "zili:draw_two"
"""【自立】两项的 id（文案在 ``tools/sgs_web/static/options.js:OPTION_LABELS``）。"""

ZILI_OPTIONS: tuple[str, ...] = (ZILI_RECOVER, ZILI_DRAW)
"""【自立】的选项闭集（顺序 = 牌面「1.回复1点体力；2.摸两张牌」）。"""


# ---------------------------------------------------------------------------
# 「权」：区键 / 现有张数 / 手牌上限的持续加式
# ---------------------------------------------------------------------------


def quanji_zone_key(seat: int, quanji_id: str) -> str:
    """该座位的「权」区键（区键 = ``owner:quanji_id``；账本 L1236）。"""
    return hero_card_zone_key(int(seat), str(quanji_id))


def quanji_count(state: GameState, seat: int, quanji_id: str) -> int:
    """该座位（= 持有者本人）武将牌上「权」的张数——查询期现算，不缓存。"""
    return len(state.hero_zone(int(seat), quanji_zone_key(seat, quanji_id)))


def _quanji_hand_limit(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """``HAND_LIMIT_REPLACE`` 的**持续加式**：手牌上限 + 「权」的张数（账本 L1233）。

    与【血裔】同姿态（`lord_request.py:_xueyi_hand_limit`）：``ctx.owner == ctx.subject`` 自校
    "这条技能属于被查询的座位"（修饰器链遍历全体存活实例，缺这一条会替所有人加上限）；
    加数取**本实例**的区（``ctx.skill_id`` ⇒ 标 / 界各自的「权」互不相干）。
    """
    if ctx.owner != ctx.subject:
        return current
    return current + quanji_count(state, ctx.subject, str(ctx.skill_id))


# ---------------------------------------------------------------------------
# 【权计】：当你受到 1 点伤害后（界：另加"出牌阶段结束时"）
# ---------------------------------------------------------------------------


def _quanji_point_suffix(frame: Any) -> str:
    """逐点触发的帧私有键后缀（``Hook.per_point=True`` 时同一帧会派发多轮）。"""
    return f":{frame.data.get(DAMAGE_POINT_KEY, 0)}"


def _quanji_hurt_owner(frame: Any) -> bool:
    """这次伤害打在持有者身上吗（与 `damage_after._hurt_owner` 同一判据）。

    条件求值期读 ``MATCH_OWNER_KEY``（``skill_owner`` 要到回调前才写）；**必须自校**——
    派发环遍历每个存活玩家的实例，条件恒真等于"任何人挨打都触发"。
    """
    return frame.data.get(MATCH_OWNER_KEY) == frame.data.get("target")


def _quanji_damage_condition(host: Any, frame: Any) -> bool:
    """受伤侧触发条件：「当你受到 1 点伤害后」（逐点由 ``Hook.per_point`` 展开）。"""
    del host
    return _quanji_hurt_owner(frame)


def _quanji_play_end_condition(host: Any, frame: Any) -> bool:
    """界钟会触发①：**自己的**出牌阶段结束时 ∧ 手牌数 ＞ 体力值（票 02 的 Q1 = 读法 A）。

    「出牌阶段结束时」= 自己的回合（默认读法（二）④）⇒ 帧 ``source`` = 当前回合角色，
    故自校 ``source == 持有者``；被【乐不思蜀】跳过的出牌阶段**根本没有这个时点**
    （`shapes.md` §3.1 的 `PHASE_PLAY_END` 行），故这里不需要另判。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    player = host.state.player(int(owner))
    return len(player.hand) > player.hp


def _quanji_ask_timing(frame: Any) -> Timing:
    """这一步选牌挂在哪个时机（只进询问上下文 / 记录流，不参与结算）。

    标钟会只有一个触发面（伤害后）；界钟会另加"出牌阶段结束时"（阶段体帧没有
    ``amount``）⇒ 按帧形区分，别把阶段体的那一问记成伤害时机。
    """
    if frame.data.get("amount") is None:
        return Timing.PHASE_PLAY_END
    return Timing.DAMAGE_AFTER_TAKE


def _quanji_effect(host: Any, frame: Any, answers: Any) -> Any:
    """提交点：**先摸一张**，再问一张手牌，置于自己的武将牌上（称"权"）。

    为什么不用 ``SkillFlow.prelude`` + 步骤（界【遗计】那一形）：权计的唯一一步是**选手牌**，
    而它的候选依赖刚摸的那一张 ⇒ 受理之前清单的牌池是空的，前端因此落进
    "被动入口 + 空清单 = 没有入口"的死路（`pending.js:renderPreactivationEntry` 只在
    ``manifest`` 非空时画「进入预发动」，而 ``btn-submit`` 恒灰）。按 `shapes.md` §4 的准入
    表，首步候选**不恒非空**就不该翻预发动 ⇒ 走手写段机（先例 = 界李典【忘隙】：
    受伤后摸牌 + 从摸到的牌里挑一张）。

    三段各一个逐点游标（``Hook.per_point=True`` 时同一帧会派发多轮）：摸牌会内联派发
    "获得牌后"、选牌会挂起、搬牌会内联派发"失去牌后"——重入既不重摸也不重搬。
    """
    del answers  # 零步流水线：这一问由这里手写
    owner = int(frame.data["skill_owner"])
    skill_id = str(frame.data.get(RUNNING_SKILL_KEY) or "")
    if not skill_id:
        return None
    suffix = _quanji_point_suffix(frame)
    drawn_key = f"{_QUANJI_DRAWN_KEY}{suffix}"
    if not frame.data.get(drawn_key):
        # 先落位、再摸牌：``draw_for_hand`` 的 "stay" 含义是"牌已经搬完、只是钩子挂起了"。
        frame.data[drawn_key] = True
        if host.draw_for_hand(frame, owner, 1) == "stay":
            return "stay"
    placed_key = f"{_QUANJI_PLACED_KEY}{suffix}"
    if frame.data.get(placed_key):
        return None
    picked = host.ask_selection(
        frame,
        owner=_ASK_QUANJI_CARD,
        key=f"quanji:card{suffix}",
        actor=owner,
        timing=_quanji_ask_timing(frame),
        spec=SelectionSpec(zones=(Zone.HAND,), total=(1, 1), optional=False),
        # 挑的是**自己**的手牌 ⇒ 可见槽（`selection_face(reveal_hand=True)` 的既有口径）。
        build_face=lambda: host.selection_face(owner, (Zone.HAND,), reveal_hand=True),
    )
    if host.suspended(picked):
        return "stay"
    if not picked:
        return None
    card = int(tuple(picked)[0])
    frame.data[placed_key] = card
    return host.place_on_hero_card(
        frame,
        owner=owner,
        skill_id=skill_id,
        holder=owner,
        cards=host.state.refs((card,)),
    )


QUANJI_FLOW = SkillFlow(name="quanji", steps=(), effect=_quanji_effect)
"""【权计】的零步流水线：摸一张 → 问一张手牌 → 置于武将牌上（段机住 effect）。

**零步是有意的**：唯一那一步的候选依赖刚摸的牌 ⇒ 清单渲不出来（见 :func:`_quanji_effect`
的 docstring）。询问仍是一条 ``Hook`` / 一条流水线，形状与【忘隙】【勤学】同族。
"""

_QUANJI_DRAW_SIDE = (
    "当你受到1点伤害后，你可以摸一张牌并将一张手牌置于你的武将牌上，称为“权”"
    "（你的手牌上限增加“权”的数量）"
)
"""钟会【权计】的牌面（``requirement`` 槽位；界版另写一份，A4）。"""

_JIE_QUANJI_REQUIREMENT = (
    "出牌阶段结束时，若你的手牌数大于体力值，或当你受到1点伤害后，你可以摸一张牌并将"
    "一张手牌置于你的武将牌上，称为“权”（你的手牌上限增加“权”的数量）"
)
"""界钟会【权计】的牌面（与标版**同短 id、不同文本** ⇒ 声明级覆盖）。"""

_QUANJI_STEP_REQUIREMENTS: dict[str, str] = {
    "card": "将一张手牌置于你的武将牌上（称为“权”）",
}


def _quanji_definition(
    skill_id: str, requirement: str, *, play_phase_end: bool
) -> SkillDef:
    """造一条【权计】声明（``play_phase_end`` 只有界钟会为真：多一个出牌阶段结束时的触发面）。"""
    hooks: list[Hook] = []
    if play_phase_end:
        hooks.append(
            Hook(
                Timing.PHASE_PLAY_END,
                flow=QUANJI_FLOW,
                condition=_quanji_play_end_condition,
            )
        )
    hooks.append(
        Hook(
            Timing.DAMAGE_AFTER_TAKE,
            flow=QUANJI_FLOW,
            condition=_quanji_damage_condition,
            per_point=True,
        )
    )
    return SkillDef(
        skill_id=skill_id,
        locked=False,
        carrier=CarrierKind.HERO,
        skill_type=SkillType.NORMAL,
        hooks=tuple(hooks),
        modifiers=(Modifier(ModifierPoint.HAND_LIMIT_REPLACE, _quanji_hand_limit),),
        # 放置类技能（数据侧三项声明必须同写；加载期双向核对）。
        places_on_hero_card=True,
        requirement=requirement,
        step_requirements=_QUANJI_STEP_REQUIREMENTS,
    )


# ---------------------------------------------------------------------------
# 【自立】：觉醒技，准备阶段，若「权」≥ 3 ⇒ 二选一 → 减 1 上限 → 获得 ☆【排异】
# ---------------------------------------------------------------------------


def _zili_condition_for(quanji_id: str, zili_id: str):
    """造【自立】的条件：时机 + 「权 ≥ 3」（觉醒技两段判定，账本 L1601）。

    **时机**由 :func:`~sgs.skills.awakening.awakening_skill_verdict` 恒判（阶段体帧的
    ``source`` = 当前回合角色 ⇒ "自己的准备阶段"）；**条件**（权 ≥ 3）可被【辉逝】视为满足。
    """

    def condition(host: Any, frame: Any) -> bool:
        verdict = awakening_skill_verdict(host, frame, zili_id)
        if verdict is not None:
            return verdict
        owner = frame.data.get(MATCH_OWNER_KEY)
        if owner is None:
            return False
        return quanji_count(host.state, int(owner), quanji_id) >= 3

    return condition


def _zili_effect_for(zili_id: str, paiyi_id: str):
    """造【自立】的提交点：选项 → 减上限 → 授予 ☆【排异】（段机住帧私有游标）。

    次序 = 牌面「你选择一项：…。若如此做，你减1点体力上限，获得技能“排异”」。
    "减死即收尾"：0 档 ⇒ 角色在 ``MAXLIFE`` 帧里直接死亡（bingshi-shi-zhonghui 票 06 起
    减上限走该帧，``DEATH`` 帧已跑完）⇒ 续跑时已阵亡 ⇒ 不再授予（同【潜心】/【破势】）。
    """

    def effect(host: Any, frame: Any, answers: Any) -> Any:
        del answers  # 零步流水线：选项由这里手写询问
        owner = int(frame.data["skill_owner"])
        # **觉醒是演出**（用户 2026-12-06 的窗口口径：准备阶段若「权」≥ 3，自动演出自立 =
        # 墨字 + 语音）。觉醒技是强制段、派发环默认**静默**（`Hook.announce` 缺省 False），
        # 而这条技能的公告要发生在**选项之前**（"我觉醒了，然后选一项"），故由效果自己调
        # `announce_skill`（与【勤政】同一入口；`ink=True` ⇒ 亮字 + 白光 + 语音）。
        if not frame.data.get(_ZILI_ANNOUNCED):
            frame.data[_ZILI_ANNOUNCED] = True
            announce = getattr(host, "announce_skill", None)
            if announce is not None:
                announce(owner, zili_id)
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PREPARE,
            skill_id="zili:choice",
            options=ZILI_OPTIONS,
        )
        if host.suspended(answer):
            return "stay"
        frame.data[_ZILI_CHOICE_KEY] = answer.choice
        if not frame.data.get(_ZILI_EFFECT_DONE):
            frame.data[_ZILI_EFFECT_DONE] = True
            if answer.choice == ZILI_RECOVER:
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
        if not frame.data.get(_ZILI_HP_MAX_DONE):
            frame.data[_ZILI_HP_MAX_DONE] = True  # 游标先落、再压帧（§3.1）
            if host.reduce_hp_max(frame, owner, 1) == "stay":
                return "stay"
        if not host.state.player(owner).alive:
            return None
        if not frame.data.get(_ZILI_GRANTED):
            frame.data[_ZILI_GRANTED] = True
            host.grant_skill(owner, paiyi_id, frame=frame)
        return None

    return effect


def _zili_flow_for(hero_id: str, zili_id: str, paiyi_id: str) -> SkillFlow:
    """造【自立】的流水线（零步 + effect 里手写选项，样板 = 界吕蒙【勤学】）。

    ``name`` 按武将分开（``tests/test_ask_points.py`` 要求流程名**逐流程唯一**）：
    两条【自立】是两份 ``SkillFlow`` 对象，但都是"零步 + 一个 ``ask_option``"。
    """
    return SkillFlow(
        name=f"zili_{hero_id}", steps=(), effect=_zili_effect_for(zili_id, paiyi_id)
    )


# 两条流水线必须是**模块级具名常量**：`tests/test_ask_points.py` ① 只机械发现模块级
# `SkillFlow` 实例，工厂里现造的实例无法被"名字两两不同"那条断言覆盖（会判"登记处引用了
# 非模块级流水线"）。`SkillFlow` 是无状态 dataclass ⇒ 提前到 import 期构造不改变行为。
_ZHONG_HUI_ZILI_FLOW = _zili_flow_for(ZHONG_HUI, ZHONGHUI_ZILI, ZHONGHUI_PAIYI)
_JIE_ZHONG_HUI_ZILI_FLOW = _zili_flow_for(
    JIE_ZHONG_HUI, JIE_ZHONGHUI_ZILI, JIE_ZHONGHUI_PAIYI
)


def _zili_definition(zili_id: str, quanji_id: str, flow: SkillFlow) -> SkillDef:
    """造一条【自立】声明（标 / 界各一条，共用条件与段机的形状）。

    ``flow`` 由调用方给上面那两条**模块级具名常量**：``tests/test_ask_points.py`` ①
    只机械发现模块级 ``SkillFlow`` 实例，工厂里现造的流水线会被当成"登记处引用了
    非模块级流水线"判红。
    """
    return SkillDef(
        skill_id=zili_id,
        locked=False,
        carrier=CarrierKind.HERO,
        # 觉醒技：满足条件时**强制**发动（派发环按 `skill_type` 判，不并进 `locked`）。
        skill_type=SkillType.AWAKENING,
        hooks=(
            Hook(
                Timing.PHASE_PREPARE,
                flow=flow,
                condition=_zili_condition_for(quanji_id, zili_id),
            ),
        ),
        requirement=(
            "觉醒技，准备阶段，若“权”的数量不小于3，你选择一项：1.回复1点体力；2.摸两张牌。"
            "若如此做，你减1点体力上限，获得技能“排异”"
        ),
        step_requirements={
            "choice": "选择一项：1.回复1点体力；2.摸两张牌",
        },
    )


# ---------------------------------------------------------------------------
# 荀攸【智愚】
#
#     智愚　当你受到伤害后，你可以摸一张牌，并展示所有手牌。若你的手牌颜色均相同，
#           伤害来源弃置一张手牌。
#
# 形状 = `DAMAGE_AFTER_TAKE` 钩子（每次伤害事件一次、非锁定）+ 零步流水线 + 手写主体：
# 发动后再摸一张并展示全部手牌（展示在摸牌之后；一次一批）；颜色判据在**展示那一刻**
# 定格；同色时让伤害来源从自己的手牌里选一张弃置（`reveal_hand=True`，自己的牌直选）。
# ---------------------------------------------------------------------------


def _zhiyu_condition(host: Any, frame: Any) -> bool:
    """触发条件：受伤者就是持有者（与【权计】`_quanji_hurt_owner` 同一判据）。"""
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    target = frame.data.get("target")
    return (
        owner is not None
        and target is not None
        and int(owner) == int(target)
    )


def _zhiyu_uniform_color(state: GameState, card_ids: tuple[int, ...]) -> bool:
    """展示的手牌颜色是否**全部相同**；空手牌 / 任一张无颜色 ⇒ 不成立（fail-closed）。

    1 张 = 平凡成立；颜色优先读 ``CardRef.color``，缺省回落到花色派生（与【秉壹】、
    `virtual._common_color` 同一读法）。
    """
    if not card_ids:
        return False
    colors: list[Any] = []
    for card_id in card_ids:
        card = state.card(card_id)
        color = card.color if card.color is not None else color_of_suit(card.suit)
        if color is None:
            return False
        colors.append(color)
    return len(set(colors)) <= 1


def _zhiyu_effect(host: Any, frame: Any, answers: Any) -> Any:
    """提交点：摸一张 → 展示全部手牌 → 同色则伤害来源自选弃一张。

    三个可能挂起的段各一枚帧私有游标：摸牌（会内联派发「获得牌后」）、展示（一次一批）、
    来源弃牌（会内联派发「失去牌后」）。重入不重摸、不重展示、不重问。
    """
    del answers
    state = host.state
    owner = int(frame.data["skill_owner"])
    if not frame.data.get(_ZHIYU_DRAWN):
        # 先落位、再摸牌：``draw_for_hand`` 的 ``"stay"`` 表示"牌已搬完，只是钩子挂起"。
        frame.data[_ZHIYU_DRAWN] = True
        drawn = host.draw_for_hand(frame, owner, 1)
        if drawn == "stay":
            return "stay"
        if drawn is False:
            return None
    if not frame.data.get(_ZHIYU_REVEALED):
        hand = tuple(state.player(owner).hand)
        if hand:
            host.reveal_cards(frame, owner, state.refs(hand))
        frame.data[_ZHIYU_REVEALED] = True
        frame.data[_ZHIYU_UNIFORM] = _zhiyu_uniform_color(state, hand)
    if not frame.data.get(_ZHIYU_UNIFORM):
        return None
    if frame.data.get(_ZHIYU_DISCARD_DONE):
        return None
    source = frame.data.get("source")
    if source is None:
        frame.data[_ZHIYU_DISCARD_DONE] = True
        return None
    source = int(source)
    if not state.player(source).alive or not state.player(source).hand:
        frame.data[_ZHIYU_DISCARD_DONE] = True
        return None
    picked = host.ask_selection(
        frame,
        owner=_ASK_ZHIYU_DISCARD,
        key="zhiyu:discard",
        actor=source,
        timing=Timing.DAMAGE_AFTER_TAKE,
        spec=SelectionSpec(zones=(Zone.HAND,), total=(1, 1), optional=False),
        # 应答者是手牌持有者本人 ⇒ 可见槽（与【刚烈】/【贯石斧】同一口径）。
        build_face=lambda: host.selection_face(
            source, (Zone.HAND,), reveal_hand=True
        ),
        skill_id=ZHIYU,
    )
    if host.suspended(picked):
        return "stay"
    if not picked:
        frame.data[_ZHIYU_DISCARD_DONE] = True
        return None
    card_id = int(tuple(picked)[0])
    # 进度先落、再搬牌：搬牌挂起后的重入不得再弃一张。
    frame.data[_ZHIYU_DISCARD_DONE] = True
    control = host.move_in_frame(
        frame,
        state.refs((card_id,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=source,
        actor=source,
    )
    if control == "stay":
        return "stay"
    return None


ZHIYU_FLOW = SkillFlow(name="zhiyu", steps=(), effect=_zhiyu_effect)
"""【智愚】的零步流水线：发动 → 摸一张 → 展示 →（同色时）伤害来源弃一张。"""

_ZHIYU_DEF = SkillDef(
    skill_id=ZHIYU,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.DAMAGE_AFTER_TAKE,
            flow=ZHIYU_FLOW,
            condition=_zhiyu_condition,
        ),
    ),
    requirement=(
        "当你受到伤害后，你可以摸一张牌，并展示所有手牌。"
        "若你的手牌颜色均相同，伤害来源弃置一张手牌"
    ),
    step_requirements={"card": "伤害来源弃置一张手牌"},
)


# ---------------------------------------------------------------------------
# 逐武将落位
# ---------------------------------------------------------------------------


def xunyou_skill_definitions() -> tuple[SkillDef, ...]:
    """荀攸（一将成名-2012）的【奇策】【智愚】两条声明。

    【奇策】的声明与流水线住 ``qice.py``（与势桓阶的同文对共用）；这里只并同一条定义。
    **局部 import**：本模块在 ``active.py`` 的导入链里被加载，而 ``qice`` 又依赖
    ``active`` 的私有回调；模块级导入会成环（`active → hero_yijiang_2012 → qice → active`）。
    """
    from .qice import XUNYOU_QICE_DEF

    return (XUNYOU_QICE_DEF, _ZHIYU_DEF)


def zhonghui_skill_definitions() -> tuple[SkillDef, ...]:
    """钟会（一将成名-2012）的【权计】【自立】两条声明。

    ☆【排异】的声明住 ``active.py``（A 族声明只能住那一处），这里只提供它的 id。
    """
    return (
        _quanji_definition(ZHONGHUI_QUANJI, _QUANJI_DRAW_SIDE, play_phase_end=False),
        _zili_definition(ZHONGHUI_ZILI, ZHONGHUI_QUANJI, _ZHONG_HUI_ZILI_FLOW),
    )


def jie_zhonghui_skill_definitions() -> tuple[SkillDef, ...]:
    """界钟会（界一将成名-2012）的【权计】【自立】两条声明。

    与标版的**唯一文本差异**在【权计】**多一个触发面**（出牌阶段结束时 ∧ 手牌数 > 体力值）；
    【自立】与 ☆【排异】逐字相同 ⇒ 共用回调、各持 skill id（A4：文案走声明级覆盖）。
    """
    return (
        _quanji_definition(JIE_ZHONGHUI_QUANJI, _JIE_QUANJI_REQUIREMENT, play_phase_end=True),
        _zili_definition(JIE_ZHONGHUI_ZILI, JIE_ZHONGHUI_QUANJI, _JIE_ZHONG_HUI_ZILI_FLOW),
    )

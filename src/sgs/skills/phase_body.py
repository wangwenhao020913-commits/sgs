r"""L 族：阶段体触发与数值（票 12 登记；机制由票 10 的通用阶段体派发落地）。

本模块与 :mod:`sgs.skills.heroes` / :mod:`sgs.skills.active` 等同构：一条
:class:`~sgs.skills.catalog.SkillDef` = 一个 ``hero.<武将 id>.<短 id>`` 技能，
定义与回调住本模块，:data:`sgs.skills.CATALOG` 仍是**唯一入口**。

L 族的形态差别只有一处：它挂在**阶段体**（``PHASE_PREPARE`` / ``PHASE_DRAW`` /
``PHASE_FINISH`` …）上，而阶段体没有结算帧——票 10 的 ``Engine._dispatch_phase_body``
已经在"当前局面存在注册在该时机上的实例"时惰性建一个不压栈的持久帧，故本票**只需登记**
（票 10 §读法 4 明写【英姿】【闭月】因此是"照表登记"、不新增机制）：

=============  ========  =========================  ==========================
技能            类型       阶段                        效果
=============  ========  =========================  ==========================
周瑜【英姿】     非锁定    ``PHASE_DRAW``             摸牌阶段多摸一张（规则 1018）
貂蝉【闭月】     非锁定    ``PHASE_FINISH``           结束阶段摸一张（规则 1054）
张辽【突袭】     非锁定    ``PHASE_DRAW``             放弃摸牌，改为获得至多两名其他角色各一张手牌（§九 L964）
许褚【裸衣】     非锁定    ``PHASE_DRAW``             少摸一张；本回合【杀】/【决斗】伤害 +1（§九 L968）
吕蒙【克己】     非锁定    ``PHASE_DISCARD_START``    本回合未出【杀】⇒ 跳过弃牌阶段（§九 L1027）
界张飞【替身】   **限定**  ``PHASE_PREPARE``         体力回复至上限，摸以此法回复的体力值数张牌（§十九 L2095–L2097）
界李典【恂恂】   非锁定    ``PHASE_DRAW``             观看牌堆顶四张，两张置顶、其余置底（§十九 L2067–L2070）
=============  ========  =========================  ==========================

除【替身】外都是**非锁定技**（技能面写了"你可以"）⇒ 先发"是否发动"询问，答
``ActivateSkill`` 才执行；"技能持有者就是当前回合角色"这一前提由
:func:`phase_body_activation_plans` 的 ``available`` 表达（阶段体帧的 ``source`` 就是当前
回合角色），与【观星】同一姿态：``available=False`` ⇒ 别人的阶段里该实例连"是否发动"
都不问。【突袭】另有一条前提"至少一名其他角色有手牌"（没有可拿的牌就不该问），由
:attr:`PhaseBodySkill.available` 声明。

【替身】是 M6 的第一个**限定技**载体：整局只能发动一次，发动后由 :mod:`sgs.skills.catalog`
的派发环落"整局已用"位（与锁定 / 非锁定正交——它仍是非锁定，先问再执行）。

摸牌走 :meth:`~sgs.engine.Engine.draw_for_hand`（沿用 ``shuffle`` 子流、短摸判平局），
与摸牌阶段 / 奖惩摸牌同一口径；【突袭】/【裸衣】改的是**阶段的基础摸牌数**，经
:meth:`~sgs.engine.Engine.set_draw_phase_count` / ``reduce_draw_phase_by`` 交给
``_phase_draw`` 统一摸（而不是各画一份摸牌循环）。【英姿】/【闭月】/【裸衣】**不提问**，
走零步流水线、不让出控制权；【突袭】的座位步（``PickSeats``）会提问，走 ``SkillFlow``
的常规挂起 / 续跑；【替身】的回血先压 ``RECOVER`` 帧、出栈后才按"以此法回复的体力值"
摸牌（"然后"的严格次序，与【苦肉】的先失去体力再摸牌同形）。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from sgs.data import (
    Category,
    Color,
    SkillType,
    Suit,
    card_category,
    color_of_suit,
    hero_skill_id,
)
from sgs.effects import (
    CandidateScope,
    CarrierKind,
    Modifier,
    ModifierContext,
    ModifierPoint,
    behavior_for,
    check_targets,
    is_slash,
    locate,
    place_on_deck,
)
from sgs.resolution import Control, Frame
from sgs.state import (
    FrameKind,
    GameState,
    MoveReason,
    Pass,
    SelectionSpec,
    Slot,
    SlotKind,
    Zone,
    ZoneRef,
    seats_from,
)
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
    RUNNING_SKILL_KEY,
    SKILL_JUDGMENT_CARD_KEY,
    ActivationPlan,
    BadgeKind,
    HeroSkillDecl,
    Hook,
    HookCondition,
    SkillDef,
    VirtualSourceFilter,
    instance_key,
    mark_round_skill_used,
    resolve_instances,
    round_skill_uses,
)
from .flow import (
    Arrange,
    DeckTopArrange,
    FixedSplit,
    FlowAnswers,
    PickOption,
    PickSeats,
    SkillFlow,
    watched_cards,
    zero_step_effect,
)
from .virtual import pure_virtual_card, source_available, virtual_candidates

__all__ = [
    "BINGYI",
    "BIYUE_FLOW",
    "BOTU_FLOW",
    "BOTU_ROUND_LIMIT",
    "GUYONG_BINGYI_FLOW",
    "JIE_BINGYI",
    "JIE_SUNCE_YINGZI",
    "JIE_BOTU",
    "JIE_SHUANGXIONG",
    "JIE_SHUANGXIONG_FLOW",
    "JIE_SHUANGXIONG_SHOW",
    "JIE_GUYONG_BINGYI_FLOW",
    "JIE_LUOYI",
    "JIE_LUOYI_FLOW",
    "JIE_LUOYI_GAIN",
    "JIE_LUOYI_OPTIONS",
    "JIE_LUOYI_REVEAL",
    "JIE_LUOYI_SKIP",
    "JIE_TUXI",
    "JIE_TUXI_FLOW",
    "KEJI",
    "KEJI_FLOW",
    "LUOYI_DAMAGE_BONUS",
    "LUOYI_FLOW",
    "PHASE_BODY_SKILLS",
    "QINYIN",
    "QINYIN_FLOW",
    "QINYIN_LOSE",
    "QINYIN_RECOVER",
    "PhaseBodySkill",
    "SHELIE",
    "SHELIE_FLOW",
    "SHUANGXIONG",
    "SHUANGXIONG_FLOW",
    "SUNCE_YINGZI",
    "SHENSU",
    "SHENSU_BOTH",
    "SHENSU_FLOW",
    "XIAHOUBA_SHENSU",
    "XIAHOUBA_SHENSU_FLOW",
    "SHENSU_OPTIONS",
    "SHENSU_SKIP_JUDGE_DRAW",
    "SHENSU_SKIP_PLAY_EQUIP",
    "TISHEN",
    "TISHEN_FLOW",
    "TUXI_FLOW",
    "XUNXUN",
    "XUNXUN_ARRANGE",
    "XUNXUN_FLOW",
    "YINGZI_FLOW",
    "phase_body_skill_definitions",
]


@dataclass(frozen=True, slots=True)
class PhaseBodySkill(HeroSkillDecl):
    """L 族一条技能的**声明**：阶段体时机 + 摸牌数 + 执行路径。

    ``flow``（W6-01）：零步技能的 ``SkillFlow``（``steps=()``）；旧回调
    :meth:`handler` 保留，由 flow 的 ``effect`` 原样转调。
    ``modifiers``（M6 票 01）：这条技能随身带的修饰器（【裸衣】的伤害 +1）；
    ``available``（M6 票 01）：除"自己的阶段"外的额外前提（【突袭】：有牌可拿）；
    ``skill_type``（M6 票 05）：技能类型（缺省 ``NORMAL``；【替身】是 ``LIMITED``，
    派发环据此落"整局已用"位）。
    ``per_round_limit``（M6 票 11）：这条技能有没有「每轮限 X 次」（【博图】是唯一载体）；
    直接透进 :class:`~sgs.skills.catalog.SkillDef` 的同名字段，见那里的注释。
    ``hooks``（jie-huo-yanliang 票 01 的加法）：**阶段体那一位之外**再挂的钩子——首个载体 =
    界颜良文丑【双雄】（"受到以此法使用的【决斗】造成的伤害后"是同一句牌面里的第二段，
    必须与阶段体、转化半住在**同一条** ``SkillDef`` 上；两条声明同 id 会被 ``CATALOG``
    的字典推导静默覆盖）。缺省空元组 ⇒ 既有十九条声明一字不改、零新钩子注册。
    """

    timing: Timing
    draws: int = 0
    """额外摸 ``N`` 张（**独立的一次摸牌**；【闭月】这类"摸一张牌"用它）。"""
    draw_phase_bonus: int = 0
    """**摸牌阶段的基础摸牌数 +N**（lei-shenganning 票 94；【英姿】/界【英姿】用它）。

    与 :attr:`draws` 是两件事：``draws`` 追加一次摸牌（两条 ``card_move``），本字段把张数
    **折进基础数**（``_phase_draw`` 一次摸 3 张 ⇒ 一条 ``card_move``）。用户 2026-11-07 裁定：
    "一次摸3张牌，英姿也该如此，不是摸2+摸1而是直接摸3"。写入口是
    :meth:`~sgs.engine.Engine.set_draw_phase_count`，故与标记自身效果（同一条写入口）自然叠加。
    """
    flow: Any = None
    modifiers: tuple[Modifier, ...] = ()
    available: Callable[[GameState, int], bool] | None = None
    skill_type: SkillType = SkillType.NORMAL
    locked: bool = False
    """这条技能是不是**锁定技**（M6 票 08；缺省 ``False`` = 非锁定，先问"是否发动"）。

    界周瑜【英姿】是锁定技（§十九 L2168–L2170 牌面写"锁定技"），故它**不问**"是否发动"、
    满足条件即执行（派发环 ``forced = locked or AWAKENING``）。与 ``skill_type`` 正交：
    锁定 / 非锁定管"要不要问"，``skill_type`` 管技能规则类型（普通 / 限定 / 觉醒）。
    """
    condition: HookCondition | None = None
    """钩子的**触发条件**（huo-shenzhouyu-mobile 票 03 的加法；缺省 ``None`` = 无条件）。

    形状与 :data:`~sgs.skills.catalog.HookCondition` 同一份（``(host, frame) -> bool``）：
    条件为假 ⇒ 这条技能在本次时机里连"是否发动"都不问。它存在的理由是
    ``available`` 只拿得到 ``(state, owner)``，而【琴音】的触发条件要读**帧私有**事实
    （本弃牌阶段弃置的手牌数）——阶段体帧由 :meth:`Engine._dispatch_phase_body` 建，
    只有 ``condition`` 拿得到它。既有十六条声明不传 ⇒ ``Hook`` 的 condition 为
    ``None``（恒真），行为逐字节不变。
    """
    virtual_type_ids: tuple[str, ...] = ()
    """这条阶段体技能**能转化出哪些虚拟牌名**（huo-wolong-yanliang 票 02 的加法）。

    缺省空元组 ⇒ 既有十七条声明一字不改。非空时透进
    :attr:`~sgs.skills.catalog.SkillDef.virtual_type_ids`：转化清单的技能归属
    （:func:`~sgs.skills.heroes.owned_conversion_skill_ids` /
    ``_candidate_skill_ids``）读它，故带转化那一半的阶段体技能（【双雄】）必须声明。
    """

    virtual_source_counts: tuple[int, ...] = (1,)
    """这条阶段体技能的虚拟牌**每次消耗几张来源牌**（缺省 ``(1,)`` = 单源转化）。

    shan-shenzhaoyun 票 05 起与 :attr:`~sgs.skills.catalog.SkillDef.virtual_source_counts`
    同一形状（集合）：可变张数用 ``(1, 2)`` 这类多元素元组声明。
    """

    virtual_source_filter: VirtualSourceFilter | None = None
    """这条阶段体技能的虚拟牌**来源谓词**（E2 裁定票 02；缺省 ``None`` = 不读）。

    直接透进 :attr:`~sgs.skills.catalog.SkillDef.virtual_source_filter`：带转化那一半的
    阶段体技能（【双雄】）用它回答"这组来源算不算我转的"，避免与同产物单源转化互认。
    """

    per_round_limit: bool = False
    """这条技能有没有**每轮限 X 次**（M6 票 11；缺省 ``False`` ⇒ 既有九条声明一字不改）。

    ``True`` 时：本技能的发动次数记在 ``GameState.round_use_counts``（每轮复位），并让轮次
    变化进记录流（``skills.round_limit_present`` 的判据）。上限 X 由技能自己的
    :attr:`available` 每次重算（【博图】：X = 存活角色数且至多 3）。
    """
    requirement: str | None = None
    """这条技能"需要玩家做什么"的**覆盖文案**（M6 票 07；缺省 ``None`` = 读
    :data:`_REQUIREMENTS` 的短 id 那一行）。

    同一短 id 的两版（标准【闭月】摸一张 / 界【闭月】有手牌摸一、没有手牌摸二）
    牌面不同、文案也就不同；键仍是短 id，故给界版一条显式覆盖，而不是再抄一份表。
    """
    step_requirements: dict[str, str] | None = None
    """逐步文案的**覆盖表**（jie-feng-batch2 票 01 的加法；缺省 ``None`` = 读
    :data:`_STEP_REQUIREMENTS` 的短 id 那一行）。

    与 :attr:`requirement` 同一条理由：标准 / 界两版共用短 id（界夏侯渊仍是 ``shensu``），
    而逐步问法不同（界版是「至多三项」+ 多选面）。**先例 = B 族的** ``DamageAfterSkill``
    （M6 票 15 的 ``step_requirements``，标/界【遗计】同短 id 而分配步问法不同）。
    """

    deck_arrange: DeckTopArrange | None = None
    """这条阶段体技能带的**牌堆顶排列规格**（M6 票 15；缺省 ``None`` = 不排列）。

    与 :meth:`flow` 的 ``Arrange`` 步引用**同一个对象**（一份声明，不是两份）：执行器读它
    求张数 / 切分，接入层（``sgs_web.projection._arrange_spec``）读 ``SkillDef.deck_arrange``
    做投影。本票的唯一消费者是界李典【恂恂】（固定切分 2 / 2）。
    """

    timed_requirements: Mapping[Timing, str] | None = None
    """**逐时机**的"需要做什么"（jie-huo-yanliang 票 01 的加法；缺省 ``None`` = 只读一句话文案）。

    直接透进 :attr:`~sgs.skills.catalog.SkillDef.timed_requirements`。首个载体 = 界颜良文丑
    【双雄】：同一句牌面里两段效果（摸牌阶段展示取牌 / 受到此【决斗】伤害后获得【杀】），
    两问各自要一句自己的问法。键 = :class:`~sgs.timing.Timing`，查不到退回一句话文案。
    """

    badge: BadgeKind | None = None
    """这条阶段体技能有没有**座位常驻状态标签**（skill-display 票 01；缺省 ``None``）。

    直接透进 :class:`~sgs.skills.catalog.SkillDef` 的同名字段（见那里的注释）；数据构造器
    住投影侧登记表 ``sgs_web.projection.BADGE_PROVIDERS``（键 = 本技能的 ``skill_id``）。
    首个消费者是【裸衣】的两版（标准 / 界）：它们记的作用域事实（``Player.luoyi_active`` /
    ``Player.luoyi_until_next_turn``）在持有者的座位卡上画成「裸衣」。
    """

    hooks: tuple[Hook, ...] = ()
    """这条阶段体技能在**阶段体那一位之外**再挂的钩子（jie-huo-yanliang 票 01 的加法）。

    形状与 :class:`~sgs.skills.catalog.Hook` 同一份；:func:`phase_body_skill_definitions`
    把它们**排在阶段体那一条之后**一并交给 ``SkillDef.hooks``。首个载体 = 界颜良文丑
    【双雄】：同一句牌面里既有"摸牌阶段改为…"（阶段体 + 转化半）、又有"当你受到此牌造成的
    伤害后…"（第二段），后者必须与前者住在**同一条** ``SkillDef`` 上——两条声明同 id 会被
    ``CATALOG`` 的字典推导静默覆盖（`shapes.md` §3.9 的坑）。
    """

    def handler(self, host: Any, frame: Frame) -> Control:
        """阶段体钩子：是否发动已由派发器问过；这里把效果兑现。

        两个张数字段是**两条不同的路**（票 94）：``draw_phase_bonus`` 改写本阶段的基础摸牌数
        （一次摸 N 张），``draws`` 追加一次摸牌（【闭月】"摸一张牌"）。
        """
        owner = frame.data["skill_owner"]
        if self.draw_phase_bonus:
            host.set_draw_phase_count(owner, host.draw_phase_count() + self.draw_phase_bonus)
        if self.draws:
            host.draw_for_hand(frame, owner, self.draws)
        return None


# W6-01 / W6-07：零步流水线。effect 由 :func:`sgs.skills.flow.zero_step_effect` 生成，只把
# 旧回调 :meth:`PhaseBodySkill.handler` 包一层。**晚绑定**是必须的：``_YINGZI`` / ``_BIYUE``
# 又要引用这两条流水线（``flow=…``），故绑定方法只能在它们定义**之后**取（import 期不读）。
def _yingzi_delegate(host: Any, frame: Frame) -> Control:
    """【英姿】的旧回调（``_YINGZI`` 在下方定义 ⇒ 取绑定方法要晚一步）。"""
    return _YINGZI.handler(host, frame)


def _biyue_delegate(host: Any, frame: Frame) -> Control:
    """【闭月】的旧回调（同 :func:`_yingzi_delegate`）。"""
    return _BIYUE.handler(host, frame)


YINGZI_FLOW = SkillFlow(name="yingzi", steps=(), effect=zero_step_effect(_yingzi_delegate))
"""【英姿】的零步流水线（W6-01）：[是否发动] → 多摸一张牌（无步骤）。

必须是**模块级具名常量**：``tests/test_ask_points.py`` 只发现模块级 ``SkillFlow`` 实例，
并拒绝"注册了但不在模块里"的 flow（先例 :data:`~sgs.skills.damage_after.FANKUI_FLOW`）。
"""

BIYUE_FLOW = SkillFlow(name="biyue", steps=(), effect=zero_step_effect(_biyue_delegate))
"""【闭月】的零步流水线（W6-01）：[是否发动] → 摸一张牌（无步骤）。"""


_YINGZI = PhaseBodySkill(
    # 周瑜【英姿】：摸牌阶段，你可以多摸一张牌（规则 1018）。
    # 票 94：改成**基础摸牌数 +1**（一次摸 3 张），不是"摸 2 再摸 1"（用户 2026-11-07 裁定）。
    hero_id="zhouyu",
    short_id="yingzi",
    timing=Timing.PHASE_DRAW,
    draw_phase_bonus=1,
    flow=YINGZI_FLOW,
)


_SUNCE_YINGZI = PhaseBodySkill(
    # 孙策 ☆【英姿】（shanbao-sunce 票 01）：与周瑜【英姿】**同结算**（摸牌阶段多摸一张、
    # 折进基础摸牌数），故流水线与 `draw_phase_bonus` 原样复用；本行只提供 id 与本将盘上
    # 逐字的 `requirement`（用户 2026-12-10 签：措辞取孙策盘上那一版，不改周瑜那条）。
    # 它不是武将牌上的初始技能：数据里 `granted_by = "hunzi"`，由【魂姿】觉醒时授予。
    hero_id="sunce",
    short_id="yingzi",
    timing=Timing.PHASE_DRAW,
    draw_phase_bonus=1,
    flow=YINGZI_FLOW,
    requirement="摸牌阶段，你可以多摸一张牌",
)

SUNCE_YINGZI = _SUNCE_YINGZI.skill_id
"""孙策 ☆【英姿】的全限定技能 id（供【魂姿】的 ``grant_skill`` 与界版对照读）。"""



def _jie_yingzi_hand_limit(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """``HAND_LIMIT_REPLACE`` 回调：界【英姿】②"你的手牌上限等于体力上限"。

    ``current`` 是**当前体力值**（下限 0），返回**体力上限**——替换式，不是加式（加式住
    ``Player.hand_limit_bonus``）。``ctx.owner == ctx.subject`` 是"这条技能属于被查询的
    座位"的自校（修饰器链遍历全体存活实例，缺这一条会替所有人改上限）。
    """
    if ctx.owner != ctx.subject:
        return current
    return max(state.player(ctx.subject).hp_max, 0)


_JIE_YINGZI = PhaseBodySkill(
    # 界周瑜【英姿】（§十九 L2168–L2170）：锁定技，①摸牌阶段你多摸一张牌；
    # ②你的手牌上限等于体力上限（X = 体力上限）。票 94：①同样折进基础摸牌数。
    hero_id="jie_zhouyu",
    short_id="yingzi",
    timing=Timing.PHASE_DRAW,
    draw_phase_bonus=1,
    flow=YINGZI_FLOW,
    modifiers=(Modifier(ModifierPoint.HAND_LIMIT_REPLACE, _jie_yingzi_hand_limit),),
    locked=True,
    requirement="摸牌阶段你多摸一张牌；你的手牌上限等于体力上限",
)
_JIE_SUNCE_YINGZI = PhaseBodySkill(
    # 界孙策 ☆【英姿】（shanbao-sunce 票 02）：**锁定技**，①摸牌阶段多摸一张；②手牌上限 = 体力上限。
    # 与界周瑜【英姿】同一条判据、同一份修饰器回调，故段机与 `_JIE_YINGZI` 完全同形；本行只提供
    # 本将的 id 与盘上逐字文案（用户 2026-12-10：「界孙策：复用界英姿 + 英魂」）。
    hero_id="jie_sunce",
    short_id="yingzi",
    timing=Timing.PHASE_DRAW,
    draw_phase_bonus=1,
    flow=YINGZI_FLOW,
    modifiers=(Modifier(ModifierPoint.HAND_LIMIT_REPLACE, _jie_yingzi_hand_limit),),
    locked=True,
    requirement="锁定技，①摸牌阶段，你多摸一张牌；②你的手牌上限等于X（X为你的体力上限）",
)

JIE_SUNCE_YINGZI = _JIE_SUNCE_YINGZI.skill_id
"""界孙策 ☆【英姿】的全限定技能 id。"""


_BIYUE = PhaseBodySkill(
    # 貂蝉【闭月】：结束阶段（回合结束阶段）开始时，你可以摸一张牌（规则 1054）。
    hero_id="diaochan",
    short_id="biyue",
    timing=Timing.PHASE_FINISH,
    draws=1,
    flow=BIYUE_FLOW,
)


def _jie_biyue_effect(host: Any, frame: Frame, answers: Any) -> Any:
    """界貂蝉【闭月】的提交点：**当时**有手牌摸 1、没有手牌摸 2（§十九 L2215）。

    张数在提交点读**发动那一刻**的手牌数（结束阶段的当前事实），不是摸牌阶段的快照；
    与标准版共用同一条"是否发动"询问与阶段体挂点，差别只在摸几张。
    """
    del answers
    owner = frame.data["skill_owner"]
    count = 1 if host.state.player(owner).hand else 2
    host.draw_for_hand(frame, owner, count)
    return None


JIE_BIYUE_FLOW = SkillFlow(name="jie_biyue", steps=(), effect=_jie_biyue_effect)
"""界貂蝉【闭月】的零步流水线（M6 票 07）：[是否发动] → 有手牌摸 1 / 没有手牌摸 2。"""


_JIE_BIYUE = PhaseBodySkill(
    # 界貂蝉【闭月】（§十九 L2215）：结束阶段，若你有 / 没有手牌，你可以摸一 / 两张牌。
    # 与标准版【闭月】同一条阶段体挂点、同一条"是否发动"询问；牌面分叉只在摸几张。
    hero_id="jie_diaochan",
    short_id="biyue",
    timing=Timing.PHASE_FINISH,
    flow=JIE_BIYUE_FLOW,
    requirement="有手牌摸一张牌 / 没有手牌摸两张牌",
)


# ---------------------------------------------------------------------------
# 界曹仁（移动版）【据守】：结束阶段摸三张，然后**翻面**
#
# 移动版牌面（`界曹仁移动版`，用户录入）：
#
#     据守：结束阶段，你可以摸三张牌，然后翻面。
#
# 形状 = 阶段体零步（摸 N）+ 一段状态翻转 ⇒ 复用界【闭月】的"窗口自定义 effect"。
# "翻面"是 **toggle**（正 → 背、背 → 正；规则集 13.1），不是"置为背面"：自己在回合内
# 被翻成背面时发动据守，应当是翻回正面。
# ---------------------------------------------------------------------------

JUSHSOU_DRAWS = 3
"""【据守】摸牌数（移动版牌面："摸三张牌"；OL 版是四张，两版并存见账本）。"""


def _jushou_effect(host: Any, frame: Frame, answers: Any) -> Any:
    """【据守】的提交点：先摸三张（短摸 ⇒ 平局），再把自己的武将牌翻一个面。

    "然后"的次序是牌面写死的：先摸、后翻面。摸牌走 :meth:`~sgs.engine.Engine.draw_for_hand`，
    可能派发"获得牌后"（票 24 的 Q1 起摸牌也算获得）并**挂起**。挂起时原样上抛 ``"stay"``，
    让续跑先跑完这一次移动的钩子、再回来翻面——与"先摸、后翻面"的牌面次序同源。
    平局（牌堆两空）时游戏已结束，不再翻面。

    **两个段落各一个游标**（票 25）：``jushou_drawn`` 在摸牌**之前**落，重入不重摸；
    ``jushou_flipped`` 在翻面**之后**落，重入不重翻。旧实现只有一个"整段已走"的游标且
    在摸牌前落——摸牌挂起后续跑会把它当成"翻面也做过了"，只摸不翻。
    """
    del answers
    owner = frame.data["skill_owner"]
    if frame.data.get(_JUSHSOU_FLIPPED):
        return None
    if not frame.data.get(_JUSHSOU_DRAWN):
        frame.data[_JUSHSOU_DRAWN] = True
        if host.draw_for_hand(frame, owner, JUSHSOU_DRAWS) == "stay":
            return "stay"
    if host.finished:
        return None
    host.set_flipped(frame, owner, not host.state.player(owner).flipped)
    frame.data[_JUSHSOU_FLIPPED] = True
    return None


_JUSHSOU_DRAWN = "jushou_drawn"
"""帧私有：本次【据守】的三张已经摸过（重入不重摸；摸牌可能挂起）。"""

_JUSHSOU_FLIPPED = "jushou_flipped"
"""帧私有：本次【据守】的翻面已经落过（重入不重翻；落点在翻面**之后**）。"""

JUSHSOU_FLOW = SkillFlow(name="jushou", steps=(), effect=_jushou_effect)
"""【据守】的零步流水线：[是否发动] → 摸三张 → 翻面。"""


_JUSHSOU = PhaseBodySkill(
    hero_id="jie_caoren_mobile",
    short_id="jushou",
    timing=Timing.PHASE_FINISH,
    flow=JUSHSOU_FLOW,
)


# ---------------------------------------------------------------------------
# 界李典【恂恂】（M6 票 15）：摸牌阶段开始时看四张，两张置顶、其余置底
# ---------------------------------------------------------------------------

XUNXUN = hero_skill_id("jie_lidian", "xunxun")
"""界李典【恂恂】的全限定技能 id（§十九 L2067–L2070）。"""

_XUNXUN_STEP = "cards"
"""``Arrange`` 步的步骤键（效果读 ``answers`` 的键，也是 :func:`watched_cards` 的定位）。"""

_XUNXUN_DONE_KEY = "xunxun_done"
"""放回完成的帧私有幂等位：``run_flow`` 重入时不得重复放回（与【观星】同姿态）。"""

XUNXUN_ARRANGE = DeckTopArrange(count=4, split=FixedSplit(2, 2))
"""【恂恂】的牌堆顶排列规格：**定数四张、固定切分 2 / 2**（"两张置于牌堆顶，其余置于牌堆底"）。

``FixedSplit`` 让候选生成只铺"置顶 2 张"这一种切分（两张的顺序仍任意）；同一个对象同时
被 :data:`XUNXUN_FLOW` 的 ``Arrange`` 步与 ``SkillDef.deck_arrange`` 引用——执行器与接入层
读的是**同一份声明**。
"""


def _xunxun_effect(host: Any, frame: Frame, answers: FlowAnswers) -> None:
    """提交点：按 ``ArrangeCards`` 把四张牌放回牌堆——上两行置顶、下两行置底。

    位置 → 实体牌读 ``Arrange`` 步首跑时存下的牌面（:func:`watched_cards`），不二次看牌
    （spec B3）。"置底"接在**原有牌堆底之下**（:func:`~sgs.effects.place_on_deck` 的
    ``to_top=False``），与【观星】逐字同口径；``_XUNXUN_DONE_KEY`` 短路保证续跑只放回一次。
    """
    if frame.data.get(_XUNXUN_DONE_KEY):
        return None
    action = answers[_XUNXUN_STEP]
    assert hasattr(action, "order") and hasattr(action, "split")  # 候选只有 ArrangeCards
    cards = watched_cards(frame, XUNXUN_FLOW, _XUNXUN_STEP)
    place_on_deck(
        host.state,
        tuple(cards[index] for index in action.order[: action.split]),
        to_top=True,
    )
    place_on_deck(
        host.state,
        tuple(cards[index] for index in action.order[action.split :]),
        to_top=False,
    )
    frame.data[_XUNXUN_DONE_KEY] = True
    return None


XUNXUN_FLOW = SkillFlow(
    name="xunxun",
    steps=(Arrange(key=_XUNXUN_STEP, spec=XUNXUN_ARRANGE),),
    effect=_xunxun_effect,
)
"""【恂恂】的一步流水线：排列（固定切分 2 / 2）→ 按答案放回牌堆顶 / 牌堆底。

**模块级具名常量**：``tests/test_ask_points.py`` 只发现模块级 ``SkillFlow``，并要求它被
某个 ``Hook.flow`` 登记、``name`` 两两不同；``manifest`` 对含 ``Arrange`` 的流水线返回
空元组（排列无法用 ``Step.pool`` 表达），故恂恂不翻预发动。
"""


_XUNXUN = PhaseBodySkill(
    # 界李典【恂恂】（§十九 L2067–L2070）：摸牌阶段开始时，你可以观看牌堆顶的四张牌，
    # 然后将其中的两张牌置于牌堆顶，其余置于牌堆底。
    hero_id="jie_lidian",
    short_id="xunxun",
    timing=Timing.PHASE_DRAW,
    flow=XUNXUN_FLOW,
    deck_arrange=XUNXUN_ARRANGE,
)


# ---------------------------------------------------------------------------
# 神吕蒙移动版【涉猎】（用户裁定 2026-10-31）：摸牌阶段，改为亮出牌堆顶的五张牌，
#                           获得其中每种花色的牌各一张
#
# 规则原文（用户 `神吕蒙/技能.txt` 逐字）：
#
#     涉猎：摸牌阶段，你可以改为亮出牌堆顶的五张牌，然后获得其中每种花色的牌各一张。
#
# 用户的补充（同一轮命令，**是解释不是牌面**）：亮出的五张公开（处理区）；点选 0~4 张、
# 每种花色至多一张；同花色其余牌置灰；已选可再点取消；提交 / 放弃 / 超时同义（按当前
# 选择结算，未获得的置入弃牌堆）；任何短摸 ⇒ 游戏直接结束、平局。
#
# 结算口径：
# - "改为" = **替换**本次摸牌：`set_draw_phase_count(owner, 0)`（与【突袭】同一条）。
# - 亮牌进**处理区**（`draw_open`，公开、牌面全员可见；与【五谷丰登】同区）。
# - 选牌由提交点手写 `ask_selection` 下发给发动者（处理区自铺槽位，与五谷
#   `pick_harvest` 同形）；约束 `total=(0, 4)` + `max_per_suit=1` 落在
#   `SelectionSpec` 上（候选生成期收窄，不是技能代码里过滤）。
# - 获得 = 进手牌（`MoveReason.PUT`，与五谷同口径）；未获得的置入弃牌堆
#   （`MoveReason.PUT`，与界【裸衣】"不获得 ⇒ 置入弃牌堆"同口径）。
# - 短摸（两堆合计不足 5 张）⇒ `both_decks_empty` 平局并立即终止（用户裁定）。
# ---------------------------------------------------------------------------

SHELIE = hero_skill_id("shen_lvmeng_mobile", "shelie")
"""神吕蒙移动版【涉猎】的全限定技能 id。"""

SHELIE_REVEAL = 5
"""「亮出牌堆顶的五张牌」的张数（亮不满即短摸 = 平局，用户裁定）。"""

_SHELIE_REVEALED = "shelie_revealed"
"""帧私有：本次亮出的牌 id（自顶向下；重入不重亮、不重复消耗随机数）。"""

_ASK_SHELIE = "hero.shen_lvmeng_mobile.shelie.pick"
"""手写询问位置：【涉猎】"每种花色至多一张"的那次 ``ask_selection``。"""


def _shelie_effect(host: Any, frame: Frame, answers: Any) -> Any:
    """提交点：亮五张（短摸即平局）→ 选 0~4 张（每花色至多一张）→ 分进手牌 / 弃牌堆。

    "亮出"走 :meth:`~sgs.engine.Engine.draw_open`（处理区、公开）；选牌的面在提交点自铺
    （五张都在处理区、牌面公开），故不是 ``PickCards`` 步骤。重入：亮牌缓存在帧私有
    ``_SHELIE_REVEALED``，选牌答案由 ``ask_selection`` 的帧内缓存返回，搬牌由
    ``move_in_frame`` 的"同一次移动"守卫挡住——续跑既不重亮也不重搬。
    """
    del answers
    owner = frame.data["skill_owner"]
    if _SHELIE_REVEALED not in frame.data:
        revealed = host.draw_open(frame, SHELIE_REVEAL, owner=owner)
        frame.data[_SHELIE_REVEALED] = tuple(card.card_id for card in revealed)
        # "改为"先把摸牌数改成 0：短摸终止时 ``_phase_draw`` 也不会再摸（0 张不抽随机数）。
        host.set_draw_phase_count(owner, 0)
        if len(revealed) < SHELIE_REVEAL:
            host.check_game_end(draw_reason="both_decks_empty")
            host.finish()
            return None
    card_ids = tuple(frame.data[_SHELIE_REVEALED])
    if not card_ids:
        return None
    slots = tuple(
        Slot(ref=ZoneRef(Zone.PROCESSING), card=host.state.card(card_id))
        for card_id in card_ids
    )
    picked = host.ask_selection(
        frame,
        owner=_ASK_SHELIE,
        key="shelie:pick",
        actor=owner,
        timing=Timing.PHASE_DRAW,
        spec=SelectionSpec(
            zones=(Zone.PROCESSING,), total=(0, len(Suit)), max_per_suit=1
        ),
        face=(slots, card_ids),
    )
    if host.suspended(picked):
        return "stay"
    chosen = {int(card_id) for card_id in picked}
    gained = tuple(card_id for card_id in card_ids if card_id in chosen)
    rest = tuple(card_id for card_id in card_ids if card_id not in chosen)
    if gained:
        control = host.move_in_frame(
            frame,
            host.state.refs(gained),
            to_zone=ZoneRef(Zone.HAND, owner),
            reason=MoveReason.PUT,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    if rest:
        control = host.move_in_frame(
            frame,
            host.state.refs(rest),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.PUT,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    return None


SHELIE_FLOW = SkillFlow(name="shelie", steps=(), effect=_shelie_effect)
"""【涉猎】的零步流水线：[是否发动] → 亮五张 → 选 0~4 张 → 分进手牌 / 弃牌堆。

含选牌的面在提交点自铺（处理区），故本流水线没有步骤；形状与界【裸衣】的"亮牌 → 问"
同族（零步 + 手写提交点询问）。
"""


_SHELIE = PhaseBodySkill(
    # 神吕蒙移动版【涉猎】：摸牌阶段，你可以改为亮出牌堆顶的五张牌，然后获得其中每种
    # 花色的牌各一张（用户裁定：0~4 张、每花色至多一张、未获得的置入弃牌堆）。
    hero_id="shen_lvmeng_mobile",
    short_id="shelie",
    timing=Timing.PHASE_DRAW,
    flow=SHELIE_FLOW,
)


# ---------------------------------------------------------------------------
# 张辽【突袭】（M6 P0 票 01）：放弃摸牌，改为获得至多两名其他角色各一张手牌
# ---------------------------------------------------------------------------

TUXI_TARGETS = 2
"""「至多两名其他角色」的上限（§九 L964–965）。"""

_TUXI_TAKEN = "tuxi_taken"
"""帧私有：本次发动里**已经交过牌**的座位（重入时跳过，不会重复拿）。"""


def _tuxi_targets(state: GameState, owner: int) -> tuple[int, ...]:
    """可以选的角色：**其他存活角色里手牌非空**的（没牌可拿的不进候选）。"""
    return tuple(
        player.seat
        for player in state.players
        if player.alive and player.seat != owner and player.hand
    )


def _tuxi_pool(
    state: GameState, frame: Frame, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """``PickSeats`` 的池：上次已选的人不再出现（同一角色只取一张手牌）。"""
    del frame
    return tuple(seat for seat in _tuxi_targets(state, owner) if seat not in chosen)


def _tuxi_effect(host: Any, frame: Frame, answers: Any) -> Any:
    """提交点：逐个被选角色取**一张暗手牌**进张辽手牌，然后放弃本次摸牌。

    "暗牌"= 走 :meth:`Engine.selection_face` 的隐藏槽（``select`` 子流打乱位置），
    牌面在移动前对任何人都不出现；移动照常落 ``card_move``（``reason = PUT``、
    归属 = 获得者），不泄露给第三方（记录流按区域可见性裁剪）。
    进度记在帧私有 ``tuxi_taken``：搬牌可能内联派发"失去牌后"而挂起，重入不会二次搬。
    全部取完才把本阶段的摸牌数改成 0——中途挂起时基础摸牌还没开始，不会先摸再放弃。
    """
    owner = frame.data["skill_owner"]
    taken: list[int] = frame.data.setdefault(_TUXI_TAKEN, [])
    for seat in tuple(int(seat) for seat in answers["seat"]):
        if seat in taken:
            continue
        _slots, card_ids = host.selection_face(seat, (Zone.HAND,), reveal_hand=False)
        # 隐藏槽只提供"位置"；本次取第一张（位置序已由 ``select`` 子流打乱）。
        taken.append(seat)
        if not card_ids:
            continue
        control = host.move_in_frame(
            frame,
            host.state.refs((card_ids[0],)),
            to_zone=ZoneRef(Zone.HAND, owner),
            reason=MoveReason.PUT,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    host.set_draw_phase_count(owner, 0)
    return None


TUXI_FLOW = SkillFlow(
    name="tuxi",
    steps=(
        # 「至多两名」：1–2 名、可少选（``optional=True`` ⇒ 第二问起有 ``Pass``；
        # 第一问就放弃 ⇒ 整条流水线取消，按"没发动"回到正常摸两张）。
        PickSeats(lo=1, hi=TUXI_TARGETS, pool=_tuxi_pool, optional=True),
    ),
    effect=_tuxi_effect,
)
"""【突袭】的一步流水线：选 1–2 名其他角色 → 各取一张暗手牌 → 放弃摸牌。"""


def _tuxi_available(state: GameState, owner: int) -> bool:
    """额外前提：至少有一名其他角色手里有牌（没有可拿的就不问"是否发动"）。"""
    return bool(_tuxi_targets(state, owner))


_TUXI = PhaseBodySkill(
    # 张辽【突袭】：摸牌阶段，你可以放弃摸牌，改为获得至多两名其他角色的各一张手牌。
    hero_id="zhangliao",
    short_id="tuxi",
    timing=Timing.PHASE_DRAW,
    flow=TUXI_FLOW,
    available=_tuxi_available,
)


# ---------------------------------------------------------------------------
# 界张辽【突袭】（M6 票 14）：摸牌阶段，你可以**少摸任意张**牌，然后获得**等量**名其他
# 角色的各一张手牌（§十九 L2046–L2047）。
#
# 与标准版（"放弃摸牌，改为获得至多两名…"）**共用**触发时机、可拿的座位池 / 排除已选
# 的池、以及同一条一步座位流水线的**形状**（1–2 名、可少选 ⇒ X 就是选了几名）；差别只在
# 提交点：标准版把本阶段摸牌数改成 0，界版**按实际拿到的张数**减（少摸 X 张）。
# ---------------------------------------------------------------------------

JIE_TUXI = hero_skill_id("jie_zhangliao", "tuxi")
"""界张辽【突袭】的全限定技能 id（§十九 L2046–L2047）。"""

_TUXI_GAINED_KEY = "tuxi_gained"
"""帧私有：本次发动**已经真的拿到几张**（减摸牌张数的依据；搬牌挂起后续跑不丢计数）。"""

_TUXI_REDUCED_KEY = "tuxi_reduced"
"""帧私有：本阶段的摸牌数已经减过（重入不重复减）。"""


def _jie_tuxi_effect(host: Any, frame: Frame, answers: Any) -> Any:
    """提交点：逐个被选角色取一张暗手牌，然后**少摸等量张**（与标准版只差最后一步）。

    进度计数住帧私有 ``tuxi_gained``：搬牌可能内联派发"失去牌后"而挂起，重入时先把
    已拿到的张数写回、再继续；摸牌数的减法只做一次（``tuxi_reduced``）。空手牌的座位
    （理论上不进候选池）不算"获得"，故也不减摸牌数——牌面写的是"获得**等量名**"。
    """
    owner = frame.data["skill_owner"]
    taken: list[int] = frame.data.setdefault(_TUXI_TAKEN, [])
    gained = int(frame.data.get(_TUXI_GAINED_KEY, 0))
    for seat in tuple(int(seat) for seat in answers["seat"]):
        if seat in taken:
            continue
        _slots, card_ids = host.selection_face(seat, (Zone.HAND,), reveal_hand=False)
        taken.append(seat)
        if not card_ids:
            continue
        gained += 1
        frame.data[_TUXI_GAINED_KEY] = gained
        control = host.move_in_frame(
            frame,
            host.state.refs((card_ids[0],)),
            to_zone=ZoneRef(Zone.HAND, owner),
            reason=MoveReason.PUT,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    if not frame.data.get(_TUXI_REDUCED_KEY):
        frame.data[_TUXI_REDUCED_KEY] = True
        host.reduce_draw_phase_by(owner, gained)
    return None


JIE_TUXI_FLOW = SkillFlow(
    name="jie_tuxi",
    steps=(
        # 「获得**等量名**其他角色的各一张手牌」：选几名 = 少摸几张；1–2 名、可少选。
        PickSeats(lo=1, hi=TUXI_TARGETS, pool=_tuxi_pool, optional=True),
    ),
    effect=_jie_tuxi_effect,
)
"""界【突袭】的一步流水线：选 1–2 名其他角色 → 各取一张暗手牌 → 少摸等量张。"""


_JIE_TUXI = PhaseBodySkill(
    # 界张辽【突袭】：摸牌阶段，你可以少摸任意张牌，然后获得等量名其他角色的各一张手牌。
    hero_id="jie_zhangliao",
    short_id="tuxi",
    timing=Timing.PHASE_DRAW,
    flow=JIE_TUXI_FLOW,
    available=_tuxi_available,
    requirement="少摸任意张牌，然后获得等量名其他角色的各一张手牌",
)


# ---------------------------------------------------------------------------
# 许褚【裸衣】（M6 P0 票 01）：少摸一张；本回合【杀】/【决斗】伤害 +1
# ---------------------------------------------------------------------------

LUOYI_DAMAGE_BONUS = 1
"""【裸衣】的伤害增量（§九 L968–970：使用【杀】或【决斗】造成的伤害 +1）。"""

LUOYI_DUEL_TYPE = "duel"
"""【决斗】的牌名 id（与【杀】家族并列的第二个受益牌型）。"""


def _luoyi_effect(host: Any, frame: Frame, answers: Any) -> Any:
    """提交点：本阶段少摸一张，并落"本回合伤害 +1"的座位状态（回合末清）。"""
    del answers
    owner = frame.data["skill_owner"]
    host.reduce_draw_phase_by(owner, 1)
    host.set_luoyi_active(owner, True)
    return None


LUOYI_FLOW = SkillFlow(name="luoyi", steps=(), effect=_luoyi_effect)
"""【裸衣】的零步流水线：[是否发动] → 少摸一张 + 本回合伤害 +1（无步骤）。"""


def _luoyi_damage_bonus(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """``DAMAGE_BASE_AMOUNT`` 回调：本回合内许褚的【杀】/【决斗】基础伤害 +1。

    只认**来源侧**（``ctx.owner == ctx.subject``：许褚是造成伤害的人）与**渠道牌**
    （【杀】家族按行为表判 — 普通 / 火 / 雷 / 转化 / 虚拟同族；【决斗】按牌名 id）；
    传导帧不派发本挂点（``damage_amount`` 只对 ``chain=False`` 的源头帧派发），
    故不会把 +1 重复算进连环传导。"是否发动过"记在**座位级状态** ``Player.luoyi_active``
    （一次性效果，不挂到技能实例上；回合末由引擎清理），而"伤害 +1"本身是本技能随身
    携带的**连续型修饰器**——随实例存亡（`06`（§5「程序化约定与偏离一手」）/ spec D9）。
    """
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    return _luoyi_bonus(state, ctx, current, active=state.player(ctx.owner).luoyi_active)


def _luoyi_bonus(
    state: GameState, ctx: ModifierContext, current: Any, *, active: bool
) -> Any:
    """``DAMAGE_BASE_AMOUNT`` 的**共用判据**：来源侧 + 【杀】/【决斗】+ 座位状态已置位。

    标准 / 界两版【裸衣】的差别只有"哪个座位状态字段"（作用域不同），故判据只此一份；
    ``active`` 由各自的回调从自己的字段读出来（调用方已保证 ``ctx.owner`` 是合法座位）。
    """
    del state
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    if not active:
        return current
    if is_slash(behavior_for(ctx.card)) or ctx.card.type == LUOYI_DUEL_TYPE:
        return current + LUOYI_DAMAGE_BONUS
    return current


_LUOYI = PhaseBodySkill(
    # 许褚【裸衣】：摸牌阶段，你可以少摸一张牌；若如此做，你使用【杀】或【决斗】造成的
    # 伤害 +1（直到回合结束）。
    hero_id="xuchu",
    short_id="luoyi",
    timing=Timing.PHASE_DRAW,
    flow=LUOYI_FLOW,
    modifiers=(Modifier(ModifierPoint.DAMAGE_BASE_AMOUNT, _luoyi_damage_bonus),),
    # skill-display 票 01：座位卡上的「裸衣」迁到声明 + 登记表（载荷一字不改）。
    badge=BadgeKind.WINDOW,
)


# ---------------------------------------------------------------------------
# 界许褚【裸衣】（M6 票 14；用户裁定修订）：摸牌阶段开始时，你亮出牌堆顶的三张牌，然后
# **你可以获得**其中的基本牌、武器牌和【决斗】。若如此做，你放弃摸牌，且直到你的下个
# 回合开始，你为伤害来源的【杀】或【决斗】造成的**基础伤害值** +1（§十九 L2051–L2055）。
#
# 与标准版不是同一句（"少摸一张换本回合 +1"），故不复用标准版的流水线；共用的是
# **伤害加成判据**（:func:`_luoyi_bonus`：来源侧 + 【杀】/【决斗】）与修饰器挂点。
# 三个作用域事实各有唯一落点：
#
# - **亮出 3 张**：``peek_deck`` 只看不移（牌仍在牌堆顶，没拿走的自然留在原处），每张落
#   一条公开的 ``card_reveal``——"亮出"是公开事实，不是私有观看；
# - **放弃摸牌**：``set_draw_phase_count(owner, 0)``（与【突袭】同一个写入口）；
# - **直到你的下个回合开始**：座位状态 ``Player.luoyi_until_next_turn``，清理点 = 该座位
#   自己的 ``TURN_START``（与标准版"回合末清"分开，见 :class:`~sgs.state.Player`）。
#
# **第二次询问**（用户裁定，已登记 §5「程序化约定与偏离一手」）：亮出后问一次
# 「是否获得」，二选一、不可取消。获得 ⇒ 搬走三张里的合格牌 + 放弃摸牌 + 加伤；不获得 ⇒
# 把**亮出的三张全部置入弃牌堆**，不改摸牌数、不加伤。后者**不是官方原文**（原文只写
# "亮出"，没写不获得时牌的去处），是本仓明知而偏离，改回去等于回归官方。
#
# **退化档**：三张里一张合格牌都没有时，没有"获得"这一项，故**不发**第二次询问，直接按
# "不获得"结算（三张置入弃牌堆 + 正常摸两张）。这确实会让发动者在没有收益时白掉三张；
# 但"不获得 ⇒ 置入弃牌堆"是用户给这条技能的统一落点，而"没有可选项"不应变成一次空询问。
# ---------------------------------------------------------------------------

JIE_LUOYI = hero_skill_id("jie_xuchu", "luoyi")
"""界许褚【裸衣】的全限定技能 id（§十九 L2051–L2055）。"""

JIE_LUOYI_REVEAL = 3
"""「亮出牌堆顶的三张牌」的张数（§十九 L2051）。"""

JIE_LUOYI_GAIN = "luoyi_gain"
"""第二次询问的选项：获得亮出牌里的合格者（并放弃摸牌 + 加伤）。"""

JIE_LUOYI_SKIP = "luoyi_skip"
"""第二次询问的选项：不获得（亮出的三张置入弃牌堆，正常摸两张）。"""

JIE_LUOYI_OPTIONS: tuple[str, ...] = (JIE_LUOYI_GAIN, JIE_LUOYI_SKIP)
"""「是否获得」的闭集；顺序即界面按钮顺序（获得在前）。"""

_LUOYI_REVEALED_KEY = "jie_luoyi_revealed"
"""帧私有：本次亮出的牌 id（自顶向下；续跑沿用它，不重看牌堆）。"""

_LUOYI_CHOICE_KEY = "jie_luoyi_choice"
"""帧私有：第二次询问的答案（``JIE_LUOYI_GAIN`` / ``JIE_LUOYI_SKIP``）；重入不重问。"""

_LUOYI_GAINED_KEY = "jie_luoyi_gained"
"""帧私有：其中的"基本牌 / 武器牌 / 【决斗】"已经搬进手牌。"""

_LUOYI_DISCARDED_KEY = "jie_luoyi_discarded"
"""帧私有：亮出的牌已经置入弃牌堆（不获得路径的幂等位）。"""

_LUOYI_SETTLED_KEY = "jie_luoyi_settled"
"""帧私有：放弃摸牌 + 加伤已经落过（搬牌挂起后的续跑不重复落）。"""


def _jie_luoyi_keeps(state: GameState, card: Any) -> bool:
    """这三张里的这一张能不能拿：**基本牌** ∨ **武器牌** ∨ 【决斗】（§十九 L2051–L2052）。

    三种判据都读数据层的事实，不抄牌名清单：大类读 :func:`sgs.data.card_category`，
    武器读 :class:`~sgs.state.SlotKind`（``CardType.subcategory`` 在实例化时派生的牌面事实），
    【决斗】按牌名 id（与标准版同一个 :data:`LUOYI_DUEL_TYPE`）。
    """
    if card_category(state.pack_id, card.type) is Category.BASIC:
        return True
    if card.slot is SlotKind.WEAPON:
        return True
    return card.type == LUOYI_DUEL_TYPE


def _jie_luoyi_effect(host: Any, frame: Frame, answers: Any) -> Any:
    """提交点：亮出三张 → 问「是否获得」→ 获得或置入弃牌堆。

    顺序即牌面的顺序（"然后"）。四段各一个帧私有游标：亮出只做一次（续跑不重看），
    第二次询问只发一次（``ask_option`` 的帧内缓存 + 本帧私有键），搬牌可能内联派发
    "失去牌后"而挂起（续跑不重搬），"若如此做"的两件副作用只落一次。

    **不获得**走用户裁定：三张亮出的牌全部置入弃牌堆，**不**改摸牌数、**不**加伤。
    置入用 :data:`~sgs.state.MoveReason.PUT` 而不是 ``DISCARD``——它不是任何人"弃置"
    手牌 / 装备，而是规则性置入弃牌堆；这样事件流不会把它记成一次弃置动作。

    **退化档**：没有合格牌 ⇒ 不提问，直接按不获得结算（三张置入弃牌堆 + 正常摸两张）。

    两堆合计不足三张 ⇒ ``both_decks_empty`` 平局并终止（R3 / 用户 2026-11-29 裁定）：
    由 :meth:`~sgs.engine.Engine.need_deck_cards` 收口，平局后不亮牌、不发「是否获得」。
    """
    owner = frame.data["skill_owner"]
    state = host.state
    if _LUOYI_REVEALED_KEY not in frame.data:
        revealed = host.need_deck_cards(frame, JIE_LUOYI_REVEAL)
        if revealed is None:
            return None
        frame.data[_LUOYI_REVEALED_KEY] = tuple(card.card_id for card in revealed)
        # 阶段体帧缺省 frame_id = 0，而 0 号展示项只停留 1s：这次亮牌后面还要问
        # 「是否获得」，必须绑到一条真实的承载帧上，问完由阶段体收尾 pop。
        host.open_phase_body_frame(frame)
        # "亮出"= 公开事实（与【火攻】的亮牌同一个记录面），牌本身仍留在牌堆顶。
        # 牌面写的是「亮出牌堆顶的三张牌」（没有"依次"）⇒ 三张**一次全展示**：一批一条 `show`。
        host.reveal_cards(frame, owner, revealed)
    revealed = state.refs(tuple(frame.data[_LUOYI_REVEALED_KEY]))
    kept = tuple(card for card in revealed if _jie_luoyi_keeps(state, card))

    # 第二次询问：有可拿的牌才有二选一；没有就退化成"不获得"，不发空询问。
    choice = frame.data.get(_LUOYI_CHOICE_KEY)
    if kept and choice is None:
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_DRAW,
            skill_id="luoyi:gain",
            options=JIE_LUOYI_OPTIONS,
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        choice = str(answer.choice)
        frame.data[_LUOYI_CHOICE_KEY] = choice
    if choice == JIE_LUOYI_GAIN:
        if not frame.data.get(_LUOYI_GAINED_KEY):
            control = host.move_in_frame(
                frame,
                kept,
                to_zone=ZoneRef(Zone.HAND, owner),
                reason=MoveReason.PUT,
                owner=owner,
                actor=owner,
            )
            if control == "stay":
                return "stay"
            frame.data[_LUOYI_GAINED_KEY] = True
        if not frame.data.get(_LUOYI_SETTLED_KEY):
            frame.data[_LUOYI_SETTLED_KEY] = True
            host.set_draw_phase_count(owner, 0)
            host.set_luoyi_until_next_turn(owner, True)
        return None

    # ``choice`` 为 None = 没有合格牌的退化档；与显式「不获得」走同一落点。
    if revealed and not frame.data.get(_LUOYI_DISCARDED_KEY):
        frame.data[_LUOYI_DISCARDED_KEY] = True
        control = host.move_in_frame(
            frame,
            revealed,
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.PUT,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    return None


JIE_LUOYI_FLOW = SkillFlow(name="jie_luoyi", steps=(), effect=_jie_luoyi_effect)
"""界【裸衣】的零步流水线：[是否发动] → 亮三张 → 是否获得 → 拿牌 + 弃摸牌 + 跨回合 +1。"""


def _jie_luoyi_damage_bonus(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """界【裸衣】的 ``DAMAGE_BASE_AMOUNT`` 回调：读**跨回合**的座位状态。

    判据与标准版共用 :func:`_luoyi_bonus`；只有"作用域字段"不同——界版的作用域是
    "直到你的下个回合开始"，住 ``Player.luoyi_until_next_turn``（见那里的注释）。
    """
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    return _luoyi_bonus(
        state, ctx, current, active=state.player(ctx.owner).luoyi_until_next_turn
    )


_JIE_LUOYI = PhaseBodySkill(
    # 界许褚【裸衣】：摸牌阶段开始时亮出牌堆顶三张，可获得其中的基本牌 / 武器牌 /【决斗】；
    # 若如此做，放弃摸牌，且直到你的下个回合开始【杀】/【决斗】基础伤害 +1。
    hero_id="jie_xuchu",
    short_id="luoyi",
    timing=Timing.PHASE_DRAW,
    flow=JIE_LUOYI_FLOW,
    modifiers=(Modifier(ModifierPoint.DAMAGE_BASE_AMOUNT, _jie_luoyi_damage_bonus),),
    # skill-display 票 01：与标准版同一个登记项（同一种作用域事实的另一种字段）。
    badge=BadgeKind.WINDOW,
    requirement=(
        "亮出牌堆顶三张牌，可获得其中的基本牌 / 武器牌 /【决斗】；若如此做，放弃摸牌，"
        "且直到你的下个回合开始【杀】或【决斗】造成的基础伤害 +1"
    ),
)

# ---------------------------------------------------------------------------
# 吕蒙【克己】（M6 票 03）：本回合出牌阶段内未使用 / 打出过【杀】⇒ 可以跳过弃牌阶段
# ---------------------------------------------------------------------------

KEJI = hero_skill_id("lvmeng", "keji")
"""吕蒙【克己】的全限定技能 id。"""


def _keji_effect(host: Any, frame: Frame, answers: Any) -> Any:
    """提交点：置"跳过弃牌阶段"——由 :meth:`Engine._phase_discard_start` 消费。"""
    del answers
    host.skip_discard_phase(frame.data["skill_owner"])
    return None


KEJI_FLOW = SkillFlow(name="keji", steps=(), effect=_keji_effect)
"""【克己】的零步流水线：[是否发动] → 跳过弃牌阶段（无步骤）。"""


def _keji_available(state: GameState, owner: int) -> bool:
    """额外前提：本回合出牌阶段内**没有**使用 / 打出过【杀】（引擎记的座位级事实）。"""
    return not state.player(owner).slash_in_play_phase


_KEJI = PhaseBodySkill(
    # 吕蒙【克己】：若你于出牌阶段内没有使用或打出过【杀】，你可以跳过弃牌阶段（§九 L1027）。
    hero_id="lvmeng",
    short_id="keji",
    timing=Timing.PHASE_DISCARD_START,
    flow=KEJI_FLOW,
    available=_keji_available,
)
_KEJI_JIE = PhaseBodySkill(
    # 界吕蒙【克己】（M6 票 06）：牌面与标准版**逐字相同**（§十九 L2151），故共用同一条
    # 流水线与同一条"本阶段没用过【杀】"前提；界版只是另一个武将 id（同一真名的两版不并存）。
    hero_id="jie_lvmeng",
    short_id="keji",
    timing=Timing.PHASE_DISCARD_START,
    flow=KEJI_FLOW,
    available=_keji_available,
)


# ---------------------------------------------------------------------------
# 界吕蒙【博图】（M6 票 11）：每轮限 X 次，回合结束时，若本回合置入弃牌堆的牌中包含
# 四种花色，你可以执行一个额外的回合（§十九 L2156–L2158）。
#
# 规则原文：
#
#     博图：每轮限 X 次（X 为存活角色数且至多为 3），回合结束时，若本回合置入弃牌堆的
#          牌中包含四种花色，你可以执行一个额外的回合。
#
# 三个落点各自只有一处真源：
#
# - **条件**（本回合置入弃牌堆的牌含四种花色）读 ``GameState.discard_suits_this_turn``：
#   写入点在搬牌原语里（"计入本回合**所有来源**置入的牌"，`06`（§5「程序化约定与偏离
#   一手」）的裁定），作用域 = 一个回合（``TURN_START`` 复位）；
# - **上限 X** 在 :func:`_botu_available` 里**每次发动时重算**（存活角色数且至多 3，
#   `06`（§5「程序化约定与偏离一手」）的第二条裁定）——已用次数住
#   ``GameState.round_use_counts``，轮次 +1 才清空，故额外回合不会刷新它；
# - **效果** = 压一个额外回合进待执行栈（``Engine.schedule_extra_turn``），由回合环在下一个
#   回合边界弹出接管，**自然指针不前进**（D13）。
# ---------------------------------------------------------------------------

JIE_BOTU = hero_skill_id("jie_lvmeng", "botu")
"""界吕蒙【博图】的全限定技能 id。"""

BOTU_ROUND_LIMIT = 3
"""【博图】「至多 3」的硬上限（§十九 L2157）：X = ``min(存活角色数, 3)``。"""

_SUITS: tuple[Suit, ...] = tuple(Suit)
"""四种花色（"包含四种花色"的判据长度；取值与 ``CardRef.suit`` 的字符串同源）。"""


def _botu_available(state: GameState, owner: int) -> bool:
    """【博图】的两个前提：本回合弃牌堆含四花色 ∧ 本轮次数还没用完。

    四条花色是**去重后的花色种类数**（``discard_suits_this_turn`` 按首次出现序去重）：
    "包含四种花色"读作"里面出现过全部四种色"，而不是"恰好四张"。
    X **每次发动时重算**（`06`（§5「程序化约定与偏离一手」））：存活角色数会中途
    变小，写成开场快照会让已经死人的对局多发动几次。
    """
    if len(state.discard_suits_this_turn) < len(_SUITS):
        return False
    alive = sum(1 for player in state.players if player.alive)
    return round_skill_uses(state, owner, JIE_BOTU) < min(alive, BOTU_ROUND_LIMIT)


def _botu_effect(host: Any, frame: Frame, answers: Any) -> Control:
    """提交点：记一次「本轮已发动」并把一个额外回合压进待执行栈（两件事同一处）。"""
    del answers
    owner = frame.data["skill_owner"]
    mark_round_skill_used(host.state, owner, JIE_BOTU)
    host.schedule_extra_turn(owner)
    return None


BOTU_FLOW = SkillFlow(name="botu", steps=(), effect=_botu_effect)
"""【博图】的零步流水线：[是否发动] → 压一个额外回合（无步骤）。"""


_BOTU = PhaseBodySkill(
    # 界吕蒙【博图】：回合结束时，若本回合置入弃牌堆的牌包含四种花色，可以执行一个
    # 额外的回合；每轮限 X 次（X = 存活角色数且至多 3，每次发动时重算）。
    hero_id="jie_lvmeng",
    short_id="botu",
    timing=Timing.TURN_END,
    flow=BOTU_FLOW,
    available=_botu_available,
    per_round_limit=True,
    # 座位常驻标签「博图 ♠♥♣」= 本回合进过弃牌堆的花色（skill-display 票 05；
    # 构造器在 `sgs_web.projection._botu_badge`）。只加显示，不动上面的判据。
    badge=BadgeKind.WINDOW,
)


# ---------------------------------------------------------------------------
# 界张飞【替身】（M6 票 05）：限定技——准备阶段，体力回复至上限，摸回复量张牌
#
# 规则原文（§十九 L2095–L2097）：
#
#     替身：限定技，准备阶段，你可以将体力回复至体力上限，摸以此法回复的体力值数张牌。
#
# "限定技"= **整局只能发动一次**（§四 L350–L355），落点是 `sgs.skills.catalog` 的派发环
# （非限定技零动作）：它与本技能的 `skill_type = LIMITED` 一起构成唯一判据，"已用"位住
# per-instance 的 `GameState.skill_state`。与 locked 正交——技能面写"你可以"，故仍是非锁定。
# ---------------------------------------------------------------------------

TISHEN = hero_skill_id("jie_zhangfei", "tishen")
"""界张飞【替身】的全限定技能 id。"""

_TISHEN_HP_BEFORE = "tishen_hp_before"
"""帧私有：发动前的体力（重入时用来算"**以此法**回复的体力值"）。"""


def _tishen_effect(host: Any, frame: Frame, answers: Any) -> Any:
    """提交点：先压 ``RECOVER`` 帧回满，出栈后摸"实际回复值"张牌（"然后"的次序）。

    回复量声明为 ``hp_max - hp``（"回复至体力上限"），但**摸几张按实际回复的体力值**算：
    重入时比较发动前后的体力，而不是把声明的量再算一遍（【救援】一类回复量修饰器把量
    抬高后仍被上限夹住，读声明值会摸多）。回复 0（本来就满）⇒ 不压帧、不摸牌。
    """
    del answers
    owner = frame.data["skill_owner"]
    if _TISHEN_HP_BEFORE not in frame.data:
        player = host.state.player(owner)
        frame.data[_TISHEN_HP_BEFORE] = player.hp
        healed = player.hp_max - player.hp
        if healed <= 0:
            return None
        host.push_frame(
            FrameKind.RECOVER,
            {
                "source": owner,
                "targets": (owner,),
                "card": None,
                "use_timing": frame.data.get("use_timing"),
                "amount": healed,
            },
            timing=Timing.RECOVER_VALUE,
        )
        return "stay"
    healed = host.state.player(owner).hp - int(frame.data[_TISHEN_HP_BEFORE])
    if healed > 0:
        host.draw_for_hand(frame, owner, healed)
    return None


TISHEN_FLOW = SkillFlow(name="tishen", steps=(), effect=_tishen_effect)
"""【替身】的零步流水线：[是否发动] → 回复至上限 → 摸回复量张牌（无步骤）。"""


_TISHEN = PhaseBodySkill(
    # 界张飞【替身】：限定技，准备阶段，你可以将体力回复至体力上限，摸以此法回复的
    # 体力值数张牌（§十九 L2095–L2097）。
    hero_id="jie_zhangfei",
    short_id="tishen",
    timing=Timing.PHASE_PREPARE,
    flow=TISHEN_FLOW,
    skill_type=SkillType.LIMITED,
)


# ---------------------------------------------------------------------------
# 夏侯渊【神速】（风包，票 01）：回合开始时一至两项 → 跳阶段 + 无距离【杀】
#
# 牌面（`D:\SGS_HEROS\神话再临-风包\夏侯渊\技能.txt`，逐字）：
#   回合开始时，你可以选择一至两项：
#   【1】跳过判定阶段和摸牌阶段；
#   【2】跳过出牌阶段并弃置一张装备牌。
#   你每以此法选择一项，便视为你使用一张无距离限制的普通【杀】。
#
# 三条落地判据（票面 §1.6 的 R1–R4）：
# - **一至两项** = 三档单选项（`{【1】}` / `{【2】}` / `{两项都选}`）：`SELECT_OPTION` 只有
#   单选控件，把子集摊成三档**不引入新询问形态**；两项按【1】→【2】逐项结算完。
# - **无距离限制** = 这一次使用的距离条件豁免：目标池走**同一套**分层判据
#   （`check_targets(..., distance_exempt=True)` = ② 距离整条跳过、③④⑤ 照常）。**不**在
#   技能侧预先摊"全体其他存活"再喂 `TARGET_POOL`：那是票 03 之前的手法，`TARGET_POOL` 的
#   链序（修饰器管道序 = `resolve_instances` 的解析序，按 skill_id 字典序；
#   `hero.xiahouyuan.shensu` 排在 `hero.jie_zhugeliang.kongcheng` 之后）会让"并集"一类回调
#   把【空城】刚删掉的目标加回来（探针 `.scratch/feng-xiahouyuan/probe_target_pool_order.py`）。
# - **跳过阶段** = 阶段推进状态（`host.skip_*_phase`），不新增 `Timing`；被跳过的判定阶段
#   **不消费**判定区里的牌（规则 §11.5 / 账本行）。
# ---------------------------------------------------------------------------

SHENSU = hero_skill_id("xiahouyuan", "shensu")
"""夏侯渊【神速】的全限定技能 id。"""

SHENSU_SKIP_JUDGE_DRAW = "shensu_skip_judge_draw"
SHENSU_SKIP_PLAY_EQUIP = "shensu_skip_play_equip"
SHENSU_BOTH = "shensu_both"
"""三档单选项的 id（闭集；不用裸序号，避免与别的选项表撞键）。"""

SHENSU_OPTIONS: tuple[str, ...] = (
    SHENSU_SKIP_JUDGE_DRAW,
    SHENSU_SKIP_PLAY_EQUIP,
    SHENSU_BOTH,
)
"""选项顺序 = 牌面【1】→【2】→"两项"；没有装备牌时只剩【1】（O1：走不通的项不出现）。"""

SHENSU_TARGET_WORDING = "选择一张无距离限制的普通【杀】的目标"
"""手写选目标询问的逐步文案（`step_requirements["target"]`）。"""

_SHENSU_ITEM1 = "shensu_item1"
"""帧私有：【1】的跳过阶段已置位（续跑不重置）。"""

_SHENSU_PAID = "shensu_paid"
"""帧私有：【2】的装备牌已弃置（续跑不重弃）。"""

_SHENSU_USED = "shensu_used"
"""帧私有：第 n 张虚拟【杀】已经发起（续跑不重复使用）。"""

_SHENSU_TARGET = "shensu_target"
"""帧私有：第 n 张虚拟【杀】已经选定的目标座位（续跑不重问）。"""


def _shensu_is_equipment(state: GameState, card: Any) -> bool:
    """这张牌是不是**装备牌**（大类读数据层，与【裸衣】的"基本牌 / 武器牌"同一判据）。"""
    return card_category(state.pack_id, card.type) is Category.EQUIPMENT


def _shensu_equipment_cards(state: GameState, owner: int) -> tuple[int, ...]:
    """可弃的装备牌：**手牌 + 装备区**里的装备牌（默认读法（一）③"装备牌"含手牌）。"""
    player = state.player(owner)
    return tuple(
        card_id
        for card_id in (*player.hand, *player.equip)
        if _shensu_is_equipment(state, state.card(card_id))
    )


def _shensu_equipment_face(host: Any, owner: int) -> Any:
    """弃牌面的**收窄**：自己的手牌 + 装备区，再按"是不是装备牌"过滤（槽位与 id 同序）。"""
    slots, card_ids = host.selection_face(
        owner, (Zone.HAND, Zone.EQUIP), reveal_hand=True
    )
    kept = [
        (slot, card_id)
        for slot, card_id in zip(slots, card_ids, strict=True)
        if _shensu_is_equipment(host.state, host.state.card(card_id))
    ]
    return tuple(slot for slot, _ in kept), tuple(card_id for _, card_id in kept)


def _shensu_options(
    state: GameState, frame: Frame, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """选项步的闭集（可调用档）：付不起【2】时它不出现，故本步恒有候选。"""
    del frame, answers
    if not _shensu_equipment_cards(state, owner):
        return (SHENSU_SKIP_JUDGE_DRAW,)
    return SHENSU_OPTIONS


def _shensu_target_pool(state: GameState, owner: int, card: Any) -> tuple[int, ...]:
    """虚拟【杀】的目标池：**距离整条豁免**（② 跳过）后照常过 ③④⑤。

    距离条件整条豁免（规则 §17.3 L1702–L1704：声明"使用【杀】无距离限制"即可指定任意
    其他**合法**角色），但"不能成为目标"那一层照常——走 `check_targets` 的**同一套分层**，
    只是用 ``distance_exempt=True`` 声明"这一次使用不看距离"（票 03：③④⑤ 必须照常跑，
    否则【空城】/【谦逊】删掉的座位会被池的构造方式悄悄复活）。池因此逐值等于"全体其他
    存活角色"，只是"合法"那几层由引擎算，不在技能侧手写一遍。
    """
    return check_targets(state, owner, card, distance_exempt=True)


def _shensu_use_slash(
    host: Any, frame: Frame, owner: int, index: int, skill_id: str
) -> Control:
    """发起第 ``index`` 张虚拟【杀】：选目标 → ``start_use``，返回 ``"stay"`` / ``None``。

    ``skill_id`` = 跑这条流水线的**全限定技能 id**（夏侯渊【神速】与 ☆神速共用同一份实现，
    询问身份必须跟着各自的实例走；sp1-xiahouba 票 02）。
    """
    used_key = f"{_SHENSU_USED}:{index}"
    if frame.data.get(used_key):
        return None
    card = pure_virtual_card(host.state, "slash")
    pool = _shensu_target_pool(host.state, owner, card)
    if not pool:
        # 一个合法目标都没有（其他存活角色全部"不能成为目标"）：不发空询问，这一张【杀】
        # 不发生；已选的跳过阶段照旧生效（牌面没有回退项）。
        frame.data[used_key] = True
        return None
    target_key = f"{_SHENSU_TARGET}:{index}"
    target = frame.data.get(target_key)
    if target is None:
        answer = host.ask_option(
            frame,
            owner,
            Timing.TURN_START,
            skill_id=f"{skill_id}:target:{index}",
            options=tuple(f"seat:{seat}" for seat in pool),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        target = int(str(answer.choice).split(":", 1)[1])
        frame.data[target_key] = target
    frame.data[used_key] = True
    # ``counts=False``：这次使用**不计入**出牌阶段的【杀】次数（规则 §17.10 A2 只约束
    # "于出牌阶段的空闲时间点使用【杀】"）。照常记账会让回合开始时的这张【杀】把出牌阶段的
    # 额度用掉（`check_count` 只在自己的出牌阶段读计数）。
    host.start_use(
        card,
        source=owner,
        targets=(int(target),),
        use_timing=Timing.TURN_START,
        counts=False,
    )
    return "stay"


def _shensu_pay_equipment(
    host: Any, frame: Frame, owner: int, skill_id: str, ask_owner: str
) -> Any:
    """【2】的**代价步**：弃一张装备牌。

    牌面「跳过出牌阶段**并弃置一张装备牌**」里的弃牌是**这项选择的代价**，不是结果：
    选项一交出去就立刻付（用户裁定 2026-11-01），付不起这一项就不成立——故这一步排在
    **任何结果（跳阶段 / 第一张【杀】）之前**，不是"先选目标出杀、再回头弃牌"。

    ``ask_owner`` = 询问位置常量的转发形参（`tests/test_ask_points.py` 的约定）：标版与
    ☆【神速】共用本段机，但询问位置必须**逐处唯一**（shanbao-jiangwei 票 01 补：
    sp1-xiahouba 批原先写的是 `f"{skill_id}.equip"`，那不是模块级 `_ASK_*` 常量，
    全局审计一直红）。

    返回 ``"paid"``（已付）/ ``"stay"``（挂起）/ ``None``（付不起 ⇒ 这一项不成立）。
    最后一种是防御分支：选项步的候选已按"有没有装备牌"收窄，选完到付款之间没有任何结算，
    正常局面走不到；真走到就只作废【2】（另一项与已付的都不回退）。
    """
    if frame.data.get(_SHENSU_PAID):
        return "paid"
    if not _shensu_equipment_cards(host.state, owner):
        return None
    picked = host.ask_selection(
        frame,
        owner=ask_owner,
        key="shensu:equip",
        actor=owner,
        timing=Timing.TURN_START,
        spec=SelectionSpec(
            zones=(Zone.HAND, Zone.EQUIP), total=(1, 1), optional=False
        ),
        build_face=lambda: _shensu_equipment_face(host, owner),
    )
    if host.suspended(picked):
        return "stay"
    if not picked:
        return None
    control = host.move_in_frame(
        frame,
        host.state.refs((int(picked[0]),)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=owner,
        actor=owner,
    )
    if control == "stay":
        return "stay"
    frame.data[_SHENSU_PAID] = True
    return "paid"


def _shensu_effect(
    host: Any, frame: Frame, answers: FlowAnswers, skill_id: str, *, pay: Any
) -> Any:
    """提交点：**先付【2】的代价**，再按【1】→【2】依次执行各项结果。

    次序是用户裁定的（2026-11-01）：「两个选项都是在回合开始时选择，第 2 个选项需要**立刻**
    付出代价才能选择成功；选择完毕后依次执行跳过对应阶段」。故：
    ① 选了两项 ⇒ **立刻**弃一张装备牌（`pay` = `_shensu_pay_equipment` 的薄包装，
       只有询问位置不同），付不起就【2】不成立；
    ② 然后执行结果：先【1】（跳判定 + 摸牌 → 一张【杀】），再【2】（跳出牌 → 一张【杀】）。
    每段一个帧私有游标：跳过阶段只置一次、装备只弃一次、第 n 张【杀】只发起一次。
    """
    owner = frame.data["skill_owner"]
    items = str(answers["items"])
    want_one = items in (SHENSU_SKIP_JUDGE_DRAW, SHENSU_BOTH)
    want_two = items in (SHENSU_SKIP_PLAY_EQUIP, SHENSU_BOTH)
    if want_two:
        paid = pay(host, frame, owner, skill_id)
        if paid == "stay":
            return "stay"
        want_two = paid == "paid"
    if want_one:
        if not frame.data.get(_SHENSU_ITEM1):
            host.skip_judge_phase(owner)
            host.skip_draw_phase(owner)
            frame.data[_SHENSU_ITEM1] = True
        if _shensu_use_slash(host, frame, owner, 0, skill_id) == "stay":
            return "stay"
    if want_two:
        host.skip_play_phase(owner)
        if _shensu_use_slash(host, frame, owner, 1, skill_id) == "stay":
            return "stay"
    return None


_ASK_SHENSU_EQUIP = "hero.xiahouyuan.shensu.equip"
"""手写询问位置：夏侯渊【神速】【2】的代价步（弃一张装备牌）。"""

_ASK_XIAHOUBA_SHENSU_EQUIP = "hero.xiahouba.shensu.equip"
"""手写询问位置：夏侯霸 ☆【神速】【2】的代价步（与标版**逐处唯一**）。

shanbao-jiangwei 票 01 补：sp1-xiahouba 批原先写的是 `f"{skill_id}.equip"`（不是模块级
`_ASK_*` 常量），`tests/test_ask_points.py` 的全局审计因此一直红。
"""


def _shensu_pay_xiahouyuan(host: Any, frame: Frame, owner: int, skill_id: str) -> Any:
    """夏侯渊【神速】的代价步（询问位置 = ``_ASK_SHENSU_EQUIP``）。"""
    return _shensu_pay_equipment(
        host, frame, owner, skill_id, ask_owner=_ASK_SHENSU_EQUIP
    )


def _shensu_pay_xiahouba(host: Any, frame: Frame, owner: int, skill_id: str) -> Any:
    """夏侯霸 ☆【神速】的代价步（询问位置 = ``_ASK_XIAHOUBA_SHENSU_EQUIP``）。"""
    return _shensu_pay_equipment(
        host, frame, owner, skill_id, ask_owner=_ASK_XIAHOUBA_SHENSU_EQUIP
    )


def _make_shensu_flow(skill_id: str, name: str, pay: Any) -> SkillFlow:
    """按全限定技能 id 造一份【神速】流水线（夏侯渊与 ☆神速共用实现，只换询问身份）。

    ``name`` 必须**逐流程唯一**（`tests/test_ask_points.py`）：sp1-xiahouba 批两条流水线
    都叫 ``shensu``，全局审计因此一直红；`pay` = 代价步的薄包装（只差询问位置常量）。
    """
    return SkillFlow(
        name=name,
        steps=(PickOption(options=_shensu_options, optional=False, key="items"),),
        effect=lambda host, frame, answers: _shensu_effect(
            host, frame, answers, skill_id, pay=pay
        ),
    )


SHENSU_FLOW = _make_shensu_flow(SHENSU, "shensu", _shensu_pay_xiahouyuan)
"""【神速】的一步流水线：选一至两项（三档单选项）→ 按项结算（两张【杀】各自选目标）。"""


_SHENSU = PhaseBodySkill(
    hero_id="xiahouyuan",
    short_id="shensu",
    timing=Timing.TURN_START,
    flow=SHENSU_FLOW,
)


# 夏侯霸 ☆【神速】（sp1-xiahouba 票 01/02）：牌面与夏侯渊【神速】逐字相同 ⇒ **复用同一份
# 实现**（`_make_shensu_flow` 只换询问身份）。实例只由【豹变】的 `derived_skills` 产出
# （数据侧 `granted_by: "baobian"`），武将牌载体不产出它。
XIAHOUBA_SHENSU = hero_skill_id("xiahouba", "shensu")
"""夏侯霸 ☆【神速】的全限定技能 id。"""

XIAHOUBA_SHENSU_FLOW = _make_shensu_flow(
    XIAHOUBA_SHENSU, "xiahouba_shensu", _shensu_pay_xiahouba
)
"""☆【神速】的流水线：与标版同一份实现、询问身份换成 `hero.xiahouba.shensu`。"""

_XIAOHOUBA_SHENSU = PhaseBodySkill(
    hero_id="xiahouba",
    short_id="shensu",
    timing=Timing.TURN_START,
    flow=XIAHOUBA_SHENSU_FLOW,
)



# ---------------------------------------------------------------------------
# 界夏侯渊【神速】（jie-feng-batch2 票 01）：至多三项（多选面）+ 第三项翻面
#
# 牌面（用户 `D:\\SGS_HEROS\\界限突破-风包\\界夏侯渊\\技能.txt` L13，2026-11-08 改后，逐字）：
#   回合开始时，你可以选择至多三项：1.跳过判定阶段和摸牌阶段；2.跳过出牌阶段并弃置一张
#   装备牌；3.跳过弃牌阶段并翻面。你每选择一项，便视为你使用一张无距离限制的【杀】。
#
# 与标版的三处实质差异：
# - **至多三项**：选项面是**多选**（`QueryKind.SELECT_OPTIONS`，框 01a 新造的面），
#   任意组合 0~3 项；没有可弃的装备牌时【2】**置灰不可勾**（引擎侧同时把它从候选域里去掉）。
# - **第三项**「跳过弃牌阶段并翻面」：`skip_discard_phase` + `set_flipped`，翻面 = 下个回合
#   整个被跳过（账本 L783）。
# - 文案槽位：短 id 仍是 `shensu`，但逐步文案走 `PhaseBodySkill.step_requirements` 覆盖
#   （A4 的显式区分；`_STEP_REQUIREMENTS["shensu"]` 是标版的「一至两项」，不能共用）。
#
# 结算序（用户 2026-11-08 裁 Q3 = A）：【2】的弃牌是**代价**，选完立刻付（付不起 ⇒ 这一项作废）；
# 结果按牌面 1→2→3 逐项：跳阶段（第三项还翻面）→ 它那一张【杀】。
# ---------------------------------------------------------------------------

JIE_SHENSU = hero_skill_id("jie_xiahouyuan_mobile", "shensu")
"""界夏侯渊【神速】的全限定技能 id（数据面 = `jie_feng_mobile` 表，用户裁定 D0 = B）。"""

JIE_SHENSU_OPTIONS: tuple[str, ...] = (
    "jie_shensu_1",
    "jie_shensu_2",
    "jie_shensu_3",
)
"""三项的选项 id（闭集；与 `options.js:OPTION_LABELS` 的键一一对应）。"""

JIE_SHENSU_OPTION_TEXTS: dict[str, str] = {
    "jie_shensu_1": "【1】跳过判定阶段和摸牌阶段",
    "jie_shensu_2": "【2】跳过出牌阶段并弃置一张装备牌（没有可弃的装备牌时置灰）",
    "jie_shensu_3": "【3】跳过弃牌阶段并翻面",
}
"""选项按钮上的显示文本（逐字按牌面子句；第 2 项额外说明置灰条件）。"""

JIE_SHENSU_REQUIREMENT = (
    "回合开始时，你可以选择至多三项：1.跳过判定阶段和摸牌阶段；"
    "2.跳过出牌阶段并弃置一张装备牌；3.跳过弃牌阶段并翻面。"
    "你每选择一项，便视为你使用一张无距离限制的【杀】。"
)
"""界版牌面全文（逐字；与 `_REQUIREMENTS["shensu"]` 的标版文案显式区分）。"""

JIE_SHENSU_STEP_REQUIREMENTS: dict[str, str] = {
    "items": "选择至多三项（可勾选任意组合；没有可弃的装备牌时【2】置灰）",
    "card": "弃置一张装备牌（手牌或装备区）",
    "target": "选择一张无距离限制的【杀】的目标",
}
"""逐步文案（覆盖表；键与询问 `skill_id` 冒号后那段对齐）。"""

_ASK_JIE_SHENSU_EQUIP = "hero.jie_xiahouyuan_mobile.shensu.equip"
"""手写询问位置：弃置一张装备牌（`ask_selection` 的询问位置，逐处唯一）。"""

_JIE_SHENSU_ITEMS = "jie_shensu_items"
"""帧私有：这一发选中的项（定格；续跑不重问）。"""

_JIE_SHENSU_PAID = "jie_shensu_paid"
"""帧私有：【2】的装备牌已弃置（续跑不重弃）。"""

_JIE_SHENSU_SKIPPED = "jie_shensu_skipped"
"""帧私有：第 n 项的阶段已跳过 / 已翻面（键后缀 = 项号）。"""

_JIE_SHENSU_USED = "jie_shensu_used"
"""帧私有：第 n 项那张【杀】已经发起（键后缀 = 项号）。"""

_JIE_SHENSU_TARGET = "jie_shensu_target"
"""帧私有：第 n 项那张【杀】已经选定的目标座位（键后缀 = 项号）。"""


def _jie_shensu_disabled(state: GameState, owner: int) -> tuple[str, ...]:
    """【2】此刻能不能选：手牌 + 装备区里没有装备牌 ⇒ 置灰（引擎侧同时把它排除出候选）。"""
    if _shensu_equipment_cards(state, owner):
        return ()
    return ("jie_shensu_2",)


def _jie_shensu_choose(host: Any, frame: Frame, owner: int) -> Any:
    """多选询问（**只问一次**，答案定格在帧私有；挂起重入返回 ``"stay"`` 的哨兵）。

    选项区间 ``[0, 3]``：0 项 = 什么都不做（用户口径「任意复选」；「可以」的放弃出口仍在
    上一问"是否发动"里，账本 L816/L827）。置灰项由 :func:`_jie_shensu_disabled` 现算。

    **仍是按子集枚举档**（yijiang-2014-round2 票 21 只翻了【秉壹】）：选项恒 3 个 ⇒ 至多
    ``2³ = 8`` 条候选，不在指数爆炸的形状上；而翻成不枚举档会让既有断言改口（
    `tests/test_hero_jie_feng.py` 的两条测试逐条枚举这 8 个子集、并靠"勾中 wanted 的那条
    候选"驱动【神速】），属"翻转本身逼出测试 churn"。票 21 的裁定是"只有爆炸的那一面才翻"，
    故这里保留现状，等真有消费者需要时再单开一票。
    """
    chosen = frame.data.get(_JIE_SHENSU_ITEMS)
    if chosen is not None:
        return chosen
    answer = host.ask_options(
        frame,
        owner,
        Timing.TURN_START,
        skill_id=f"{JIE_SHENSU}:items",
        options=JIE_SHENSU_OPTIONS,
        disabled=_jie_shensu_disabled(host.state, owner),
        min_selected=0,
        max_selected=len(JIE_SHENSU_OPTIONS),
        option_texts=JIE_SHENSU_OPTION_TEXTS,
    )
    if host.suspended(answer):
        return "stay"
    chosen = tuple(getattr(answer, "choices", ()) or ())
    frame.data[_JIE_SHENSU_ITEMS] = chosen
    return chosen


def _jie_shensu_pay_equipment(host: Any, frame: Frame, owner: int) -> Any:
    """【2】的**代价步**：弃一张装备牌（与标版同一姿态：选完立刻付，付不起这一项作废）。

    返回 ``"paid"`` / ``"stay"`` / ``None``（付不起）。
    """
    if frame.data.get(_JIE_SHENSU_PAID):
        return "paid"
    if not _shensu_equipment_cards(host.state, owner):
        return None
    picked = host.ask_selection(
        frame,
        owner=_ASK_JIE_SHENSU_EQUIP,
        key="jie_shensu:equip",
        actor=owner,
        timing=Timing.TURN_START,
        spec=SelectionSpec(
            zones=(Zone.HAND, Zone.EQUIP), total=(1, 1), optional=False
        ),
        build_face=lambda: _shensu_equipment_face(host, owner),
    )
    if host.suspended(picked):
        return "stay"
    if not picked:
        return None
    control = host.move_in_frame(
        frame,
        host.state.refs((int(picked[0]),)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=owner,
        actor=owner,
    )
    if control == "stay":
        return "stay"
    frame.data[_JIE_SHENSU_PAID] = True
    return "paid"


def _jie_shensu_use_slash(host: Any, frame: Frame, owner: int, index: int) -> Control:
    """第 ``index`` 张虚拟【杀】：选目标 → ``start_use``，返回 ``"stay"`` / ``None``。"""
    used_key = f"{_JIE_SHENSU_USED}:{index}"
    if frame.data.get(used_key):
        return None
    card = pure_virtual_card(host.state, "slash")
    pool = _shensu_target_pool(host.state, owner, card)
    if not pool:
        frame.data[used_key] = True
        return None
    target_key = f"{_JIE_SHENSU_TARGET}:{index}"
    target = frame.data.get(target_key)
    if target is None:
        answer = host.ask_option(
            frame,
            owner,
            Timing.TURN_START,
            skill_id=f"{JIE_SHENSU}:target:{index}",
            options=tuple(f"seat:{seat}" for seat in pool),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        target = int(str(answer.choice).split(":", 1)[1])
        frame.data[target_key] = target
    frame.data[used_key] = True
    host.start_use(
        card,
        source=owner,
        targets=(int(target),),
        use_timing=Timing.TURN_START,
        counts=False,
    )
    return "stay"


def _jie_shensu_effect(host: Any, frame: Frame, answers: FlowAnswers) -> Any:
    """提交点：多选一次 → 付【2】的代价 → 按 1→2→3 逐项（跳阶段 / 翻面 → 它那张【杀】）。"""
    del answers
    owner = frame.data["skill_owner"]
    chosen = _jie_shensu_choose(host, frame, owner)
    if chosen == "stay":
        return "stay"
    want = set(chosen)
    if "jie_shensu_2" in want and not frame.data.get(_JIE_SHENSU_PAID):
        paid = _jie_shensu_pay_equipment(host, frame, owner)
        if paid == "stay":
            return "stay"
        if paid != "paid":
            want.discard("jie_shensu_2")
    for index, option, skip in (
        (0, "jie_shensu_1", None),
        (1, "jie_shensu_2", "play"),
        (2, "jie_shensu_3", "discard"),
    ):
        if option not in want:
            continue
        skipped_key = f"{_JIE_SHENSU_SKIPPED}:{index}"
        if not frame.data.get(skipped_key):
            if index == 0:
                host.skip_judge_phase(owner)
                host.skip_draw_phase(owner)
            elif skip == "play":
                host.skip_play_phase(owner)
            else:
                host.skip_discard_phase(owner)
                host.set_flipped(frame, owner, True)
            frame.data[skipped_key] = True
        if _jie_shensu_use_slash(host, frame, owner, index) == "stay":
            return "stay"
    return None


JIE_SHENSU_FLOW = SkillFlow(
    name="jie_shensu",
    steps=(),
    effect=_jie_shensu_effect,
)
"""【神速】（界版）的零步流水线：唯一的一问（多选面）住在 effect 里（手写询问）。"""

_JIE_SHENSU = PhaseBodySkill(
    hero_id="jie_xiahouyuan_mobile",
    short_id="shensu",
    timing=Timing.TURN_START,
    flow=JIE_SHENSU_FLOW,
    requirement=JIE_SHENSU_REQUIREMENT,
    step_requirements=JIE_SHENSU_STEP_REQUIREMENTS,
)



# ---------------------------------------------------------------------------
# 神周瑜移动版【琴音】（huo-shenzhouyu-mobile 票 01 / 框架票 03）
#
# 牌面（用户 2026-11-02 录入，移动版）：
#
#     琴音
#     　弃牌阶段结束时，若你于此阶段内弃置过你至少两张手牌，则你可以选择一项：
#     　1.令所有角色各回复1点体力；2.令所有角色各失去1点体力。
#
# 形状 = **阶段体（帧外时机 PHASE_DISCARD_END）+ 单步选项 + 手写主体**：
# - 触发条件是**帧私有**事实（本弃牌阶段弃置的手牌数，由 ``_phase_discard`` 计数、
#   ``_phase_discard_end`` 经 ``_dispatch_phase_body`` 的 ``data`` 并进阶段体帧）⇒
#   用 :attr:`PhaseBodySkill.condition` 表达；条件不成立 = 连"是否发动"都不问。
# - 选项步两项恒可执行（满体力时"回复 0 点"也合法）⇒ 闭集恒非空、发动后不给 Pass。
# - 主体逐座位压帧（回复 / 失去体力各一条），座位序 = **从使用者开始的行动顺序**
#   （账本「默认读法（二）④」+ §4.16 的"从当前回合角色开始、按逆时针"）。
# ---------------------------------------------------------------------------

QINYIN = hero_skill_id("shen_zhouyu_mobile", "qinyin")
"""神周瑜移动版【琴音】的全限定技能 id。"""

QINYIN_RECOVER = "qinyin_recover"
"""选项 1：令所有角色各回复 1 点体力。"""

QINYIN_LOSE = "qinyin_lose"
"""选项 2：令所有角色各失去 1 点体力。"""

QINYIN_HAND_DISCARDS_KEY = "discard_phase_hand_discards"
"""阶段体帧私有：本弃牌阶段**实际弃置的手牌数**（`Engine._phase_discard` 计数）。"""

_QINYIN_DONE = "qinyin_done"
"""帧私有：本技能已经结算过的座位（重入既不重做也不漏做）。"""

_QINYIN_ORDER = "qinyin_order"
"""帧私有：本次发动的结算名单（首次进入时定格，见 :func:`_qinyin_effect`）。"""


def _qinyin_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**我的**弃牌阶段内我弃置过**至少两张手牌**。

    "是不是我的阶段"自校一次（``frame.source == 持有者``，与 `tests/test_hero_catalog.py`
    的"关于我"机械检查同一口径——阶段体的 ``available`` 另挡一层是防御而非替代）；
    张数读帧私有计数（``_phase_discard`` 累积、``_phase_discard_end`` 并入阶段体帧）。
    条件为假 ⇒ 派发环连"是否发动"都不问。
    """
    del host
    owner = frame.data.get("source")
    matched = frame.data.get(MATCH_OWNER_KEY)
    if matched is not None and owner != matched:
        return False
    return int(frame.data.get(QINYIN_HAND_DISCARDS_KEY, 0)) >= 2


def _qinyin_effect(host: Any, frame: Frame, answers: FlowAnswers) -> Any:
    """提交点：按选项逐座位压 `RECOVER` / `LIFE_DECREASE` 子帧（座位序 = 行动顺序）。

    重入：剩余座位的子帧**一次性全部压出**（倒序压栈，结算顺序仍是行动顺序），已结算的
    座位记进帧私有 ``qinyin_done``。名单在**首次进入时定格**（``qinyin_order`` 没写就按
    当时的存活座位算）——结算中有人阵亡不改变名单。

    **为什么不是"压一帧、``return "stay"``、出栈后重入再压下一帧"**（dead-actor-in-flight
    票 03）：本技能是**阶段体**（帧住 ``_turn_data``、不压栈）。使用者在自己这一格失去体力
    阵亡时，回合环在同一 ``_step`` 里判 ``_turn_is_over`` ⇒ 结束其回合并清掉阶段体帧；
    还没压出的座位就随阶段体帧一起丢了。已压出的子帧在结算栈上，``_step`` 先清栈 ⇒
    它们照常逐座结算（spec §1.4 第 13 行）。这也解释了为什么"死座位跳过"的判据放在
    **压帧前**：名单里已阵亡的座位不压帧（01 的闸也会拒绝向死者写体力）。
    """
    owner = frame.data.get("skill_owner")
    if owner is None:
        return None
    choice = str(answers.get("option") or "")
    order = frame.data.get(_QINYIN_ORDER)
    if order is None:
        order = seats_from(host.state, int(owner), len(host.state.players))
        frame.data[_QINYIN_ORDER] = tuple(order)
    done = tuple(frame.data.get(_QINYIN_DONE, ()))
    pending = tuple(seat for seat in order if seat not in done)
    if not pending:
        return None
    for seat in reversed(pending):
        # 已阵亡的座位：不压帧（不向死者写体力 / 回复），照记进度免得重入再判一遍。
        if not host.state.player(seat).alive:
            frame.data[_QINYIN_DONE] = (*frame.data.get(_QINYIN_DONE, ()), seat)
            continue
        frame.data[_QINYIN_DONE] = (*frame.data.get(_QINYIN_DONE, ()), seat)
        if choice == QINYIN_RECOVER:
            host.push_frame(
                FrameKind.RECOVER,
                {
                    "source": owner,
                    "targets": (seat,),
                    "card": None,
                    "use_timing": frame.data.get("use_timing"),
                    "amount": 1,
                },
                timing=Timing.RECOVER_VALUE,
            )
        else:
            # 失去体力 ≠ 受到伤害：只压 LIFE_DECREASE 帧（无来源、无属性）。
            host.push_frame(
                FrameKind.LIFE_DECREASE,
                {"target": seat, "source": None, "amount": 1},
                timing=Timing.LIFE_DECREASE_BEFORE,
            )
    return "stay"


QINYIN_FLOW = SkillFlow(
    name="qinyin",
    steps=(PickOption(options=(QINYIN_RECOVER, QINYIN_LOSE), optional=False, key="option"),),
    effect=_qinyin_effect,
)
"""【琴音】的一步流水线：选一项 → 逐座位回复 / 失去 1 点体力。"""

_QINYIN = PhaseBodySkill(
    hero_id="shen_zhouyu_mobile",
    short_id="qinyin",
    timing=Timing.PHASE_DISCARD_END,
    flow=QINYIN_FLOW,
    condition=_qinyin_condition,
    requirement=(
        "弃牌阶段结束时，若你于此阶段内弃置过至少两张手牌，"
        "你可以选择一项：令所有角色各回复1点体力，或令所有角色各失去1点体力"
    ),
)

# ---------------------------------------------------------------------------
# 颜良文丑【双雄】（huo-wolong-yanliang 票 02，火包·OL）
#
#     摸牌阶段，你可以改为进行一次判定，然后你获得此判定牌。若如此做，本回合你可以将
#     任意一张与判定结果颜色不同的手牌当【决斗】使用。
#
# 形状 = `shapes.md` §2 第 53 行「钩子 + 修饰器」：**判定后写一个座位级事实（颜色），
# 再由 `CANDIDATES` 修饰器在查询期读它**。载体是阶段体（`PHASE_DRAW`），故仍用
# `PhaseBodySkill` 声明；转化那半是同一个 `SkillDef` 上的第二条修饰器（与【连环】同姿态）。
# ---------------------------------------------------------------------------

SHUANGXIONG = hero_skill_id("yanliang_wenchou", "shuangxiong")
"""火包·OL 颜良文丑【双雄】的全限定技能 id。"""

_STAGE_KEY = "shuangxiong_stage"
"""帧私有：本次发动的进度（``judge`` → ``gain`` → 完成）。"""

_GAINED_KEY = "shuangxiong_gained"
"""帧私有：本次拿到的判定牌（续跑不重拿）。"""


def _shuangxiong_effect(host: Any, frame: Frame, answers: Any) -> Any:
    """提交点：整段替换本次摸牌 → 一次判定 → 获得判定牌 → 记下判定结果的颜色。

    「改为」是**整段替换**（与【涉猎】同一条：先 ``set_draw_phase_count(owner, 0)``），
    判定走技能自己的判定帧（``open_skill_judgment`` + ``RUNNING_SKILL_KEY``：阶段体帧的
    ``frame_id`` 恒 0，回写靠"正在跑哪个技能"找发起帧，见 `Engine.note_skill_judgment`）。

    「获得此判定牌」抄【洛神】的形状：判定帧出栈时那张牌已进弃牌堆，故按 ``locate`` 守卫
    搬回手牌（被【天妒】一类先拿走的则不搬，免得对同一张牌搬出 ``hand → hand`` 的幻影
    移动）。「本回合」的作用域由
    :meth:`~sgs.engine.Engine.set_shuangxiong_judge_color` 写进座位状态、回合末清。
    """
    owner = frame.data["skill_owner"]
    stage = frame.data.get(_STAGE_KEY)
    if stage is None:
        # 「改为」：先把本阶段的摸牌数改成 0，再压判定帧（顺序与【涉猎】一致）。
        host.set_draw_phase_count(owner, 0)
        frame.data[_STAGE_KEY] = "judge"
        host.open_skill_judgment(
            frame, owner, frame.data.get(RUNNING_SKILL_KEY, SHUANGXIONG)
        )
        return "stay"
    if stage == "judge":
        judge_card = frame.data.pop(SKILL_JUDGMENT_CARD_KEY, None)
        frame.data.pop("skill_result", None)
        if judge_card is None:
            frame.data[_STAGE_KEY] = "done"
            return None
        frame.data[_GAINED_KEY] = judge_card
        frame.data[_STAGE_KEY] = "gain"
        stage = "gain"
    if stage == "gain":
        card = frame.data[_GAINED_KEY]
        frame.data[_STAGE_KEY] = "done"
        if locate(host.state, card.card_id) != ZoneRef(Zone.HAND, owner):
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
        frame.data.pop(_GAINED_KEY, None)
        color = color_of_suit(card.suit)
        if color is not None:
            host.set_shuangxiong_judge_color(owner, color)
    return None


SHUANGXIONG_FLOW = SkillFlow(name="shuangxiong", steps=(), effect=_shuangxiong_effect)
"""【双雄】的零步流水线：[是否发动] → 判定 → 获得判定牌 → 记下颜色（无步骤）。"""


def _shuangxiong_candidate(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """【双雄】的转化候选：本回合判定结果颜色**不同**的手牌，一张当【决斗】**使用**。

    三条早退与【乱击】的 bespoke 回调同形（``ctx.card is not None``／``ctx.owner !=
    ctx.subject``／只认出牌阶段）：转化入口只在出牌阶段的询问里补候选，别的地方不产生。

    **已知偏离**（账本 06 §5.2 有一行 `偏离一手`）：这个候选来源挂在**技能实例**上，
    故「失去所有武将技能」之后本回合的转化入口随之消失——一手（《规则集》第二章 L195）
    要求的是"依然能执行"。座位状态 ``shuangxiong_judge_color`` 不被撤回，缺的是"与实例
    解耦的候选来源"这条原语（架构缺口票 06）。

    **不走 `ConversionSkill` 声明**：那份声明的 ``predicate`` 只拿得到牌 id（
    ``(state, card_id) -> bool``），读不出"本回合的判定颜色"这个**座位级**事实。

    颜色谓词与 :func:`~sgs.skills.heroes._convertible` 同一处读法：牌面事实取
    ``CardRef.color``，空则按花色派生（实体牌的 ``color`` 字段通常是空的）。
    空集（判定红 + 手里全红）⇒ ``sources=()`` ⇒ 零候选、清单不出现（`edge-cases.md` 的 G1）。
    """
    if ctx.card is not None or ctx.owner != ctx.subject:
        return current
    if ctx.scope is not CandidateScope.PLAY:
        return current
    color = state.player(ctx.subject).shuangxiong_judge_color
    if color is None:
        return current
    sources = tuple(
        (card_id,)
        for card_id in state.player(ctx.subject).hand
        if color_of_suit(state.card(card_id).suit) is not color
    )
    if not sources:
        return current
    return (
        *current,
        *virtual_candidates(
            state,
            ctx,
            target_type_id="duel",
            sources=sources,
            scopes=(CandidateScope.PLAY,),
        ),
    )


def _shuangxiong_source_filter(
    state: GameState, seat: int, product: str, sources: tuple[int, ...]
) -> bool:
    """【双雄】的 E2 来源谓词：**一张、在手牌、颜色与本回合判定结果不同**。

    与 :func:`_shuangxiong_candidate` 同一份判据（读座位状态 ``shuangxiong_judge_color``）；
    没有判定色 / 不在手牌 / 同色 ⇒ 不归它，别家同产物（【决斗】）的单源转化不会互认。
    """
    del product
    if len(sources) != 1:
        return False
    color = state.player(int(seat)).shuangxiong_judge_color
    if color is None:
        return False
    card_id = int(sources[0])
    if not source_available(state, (card_id,), state.player(int(seat)).hand):
        return False
    return color_of_suit(state.card(card_id).suit) is not color


_SHUANGXIONG = PhaseBodySkill(
    # 颜良文丑【双雄】：摸牌阶段，你可以改为进行一次判定，然后你获得此判定牌；
    # 若如此做，本回合你可以将一张与判定结果颜色不同的手牌当【决斗】使用。
    hero_id="yanliang_wenchou",
    short_id="shuangxiong",
    timing=Timing.PHASE_DRAW,
    flow=SHUANGXIONG_FLOW,
    modifiers=(Modifier(ModifierPoint.CANDIDATES, _shuangxiong_candidate),),
    virtual_type_ids=("duel",),
    virtual_source_filter=_shuangxiong_source_filter,
)
"""【双雄】的声明（阶段体 + 随身 `CANDIDATES` 修饰器 + 产物牌名【决斗】）。"""


# ---------------------------------------------------------------------------
# 界限突破-火包·界颜良文丑移动版【双雄】（jie-huo-yanliang 票 01；用户 2026-12-13 签 Q1–Q6）
#
#     摸牌阶段，你可以改为展示牌堆顶的两张牌，然后你选择并获得其中一张。若如此做，本回合
#     你可以将任意一张与以此法获得的牌颜色不同的手牌当【决斗】使用，然后当你受到此牌造成的
#     伤害后，你可以获得对方打出的所有【杀】。
#
# 与上面标版的三处差异，逐条落在声明上：
# - **取牌**：标版「一次判定 + 获得判定牌」；界版「展示牌堆顶两张 + 选一张获得」。
#   「展示」= 公开**不移动**（`GLOSSARY.md`「展示」+ 账本 §5「【润微】展示 = 牌不移动」行）：
#   没被拿走的那张留在牌堆顶、牌序不变（用户 Q2 = 甲），走 :meth:`Engine.reveal_deck_cards`
#   （``ShowEventDelta``）。选牌面抄【遗计】的"从亮牌里选一张"（``revealed=`` 授牌面）。
# - **颜色**：标版记「判定结果的颜色」（``Player.shuangxiong_judge_color``）；界版记「以此法
#   获得的牌的颜色」。界版**不碰**标版那个字段（两版同场时不互相覆盖），改记**实例位段**
#   （用户 Q5），复位点 = 持有者自己的 ``TURN_END`` 簿记钩子。
# - **新段**：受到以此法使用的【决斗】造成的伤害后，可获得**对方**在此次【决斗】中打出的
#   所有【杀】（Q1：按"打出者座位 = 对方"判，【激将】代打的牌按``source``记为对方打出；
#   Q3：虚拟 / 转化【杀】获得其来源实体牌，已不在弃牌堆的跳过）。落点 = ``PLAY_ON_PLAY``
#   簿记（把这一刀记在**那张 USE 帧**的私有 ``data`` 里）+ ``DAMAGE_AFTER_TAKE`` 询问。
#
# 「这一刀是不是双雄的【决斗】」读**帧来历链**（``proximate_cause(frame, USE)``）：
# 虚拟【决斗】+ 单来源 + 来源颜色与本回合记下的颜色不同 + 使用者是我。既不认技能名，
# 也不读标版那个座位字段。
# ---------------------------------------------------------------------------

JIE_SHUANGXIONG = hero_skill_id("jie_yanliang_wenchou_mobile", "shuangxiong")
"""界颜良文丑移动版【双雄】的全限定技能 id。"""

JIE_SHUANGXIONG_SHOW = 2
"""「展示牌堆顶的两张牌」的那个 2。"""

_JSX_STAGE = "jie_shuangxiong_stage"
"""帧私有：本次发动的进度（``shown`` → ``done``）。"""

_JSX_SHOWN = "jie_shuangxiong_shown"
"""帧私有：本次展示的两张牌 id（自顶向下；续跑不重复展示）。"""

_JSX_PICKED = "jie_shuangxiong_picked"
"""帧私有：本次选中的那张（续跑不重问）。"""

_JSX_MOVED = "jie_shuangxiong_moved"
"""帧私有：那张牌已经搬进手牌、颜色已经记下（续跑不重搬、也不重记）。"""

_JSX_PLAYS = "jie_shuangxiong_plays"
"""**决斗帧私有**（写在承载那次使用的 USE 帧上，随帧出栈消失）：

对方在此次【决斗】里打出的每一张【杀】所对应的**实体牌 id 组**（虚拟 / 转化【杀】记它的
来源实体牌，Q3 = 甲）。记录点是 ``PLAY_ON_PLAY`` 的强制簿记钩子，读点是
``DAMAGE_AFTER_TAKE``（两条都靠帧来历链认同一张 USE 帧）。``FrameRecord`` 不记帧私有
``data``（`journal.py` 的 ``FrameRecord`` 明文），故不碰记录流。
"""

_JSX_GAIN_DONE = "jie_shuangxiong_gain_done"
"""伤害帧私有：这次伤害的"获得【杀】"已经收口（续跑不重搬）。"""

_ASK_JSX_PICK = "hero.jie_yanliang_wenchou_mobile.shuangxiong.pick"
"""手写询问位置：从展示的两张里选一张（``ask_selection`` 的 ``owner=``）。"""

_JSX_COLOR_SHIFT = 203
"""【双雄】本回合颜色的实例位段起点（2 位：0 = 没有 / 1 = 红 / 2 = 黑）。

作用域 = **一个回合**，复位点 = 持有者自己的 ``TURN_END`` 簿记钩子（不并入
``_PHASE_STATE_MASK``：本回合的转化许可要活到出牌阶段之后的弃牌 / 结束阶段）。
"""

_JSX_COLOR_WIDTH = 2
"""颜色位段宽度（见 :data:`_JSX_COLOR_SHIFT`）。"""

_JSX_COLOR_NONE = 0
"""位段取值：本回合还没有颜色（= 不提供转化）。"""

_JSX_COLOR_RED = 1
"""位段取值：本回合获得的牌是红色。"""

_JSX_COLOR_BLACK = 2
"""位段取值：本回合获得的牌是黑色。"""

_JSX_COLOR_CODES = {Color.RED: _JSX_COLOR_RED, Color.BLACK: _JSX_COLOR_BLACK}
"""颜色 → 位段取值（无色 / 无花色的牌不进表 ⇒ 拿不到转化入口）。"""

_JSX_COLOR_VALUE = {code: color for color, code in _JSX_COLOR_CODES.items()}
""":data:`_JSX_COLOR_CODES` 的反查表（读侧用）。"""


def _jie_shuangxiong_state_key(state: GameState, seat: int) -> str | None:
    """``seat`` 的界【双雄】实例键（实例不在 ⇒ ``None``，抄【润微】的读法）。"""
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == JIE_SHUANGXIONG:
            return instance_key(instance)
    return None


def _jie_shuangxiong_flags(state: GameState, seat: int) -> int:
    """``seat`` 的界【双雄】实例位（实例不在 ⇒ ``0``）。"""
    key = _jie_shuangxiong_state_key(state, seat)
    return 0 if key is None else int(state.skill_state.get(key, 0))


def _jie_shuangxiong_write(state: GameState, seat: int, value: int) -> None:
    """覆盖写界【双雄】实例位（实例不在 ⇒ 零动作）。"""
    key = _jie_shuangxiong_state_key(state, seat)
    if key is not None:
        state.skill_state[key] = int(value)


def _jie_shuangxiong_color(state: GameState, seat: int) -> Color | None:
    """本回合"以此法获得的牌"的颜色（没有 ⇒ ``None``）。"""
    bits = (_jie_shuangxiong_flags(state, seat) >> _JSX_COLOR_SHIFT) & (
        (1 << _JSX_COLOR_WIDTH) - 1
    )
    return _JSX_COLOR_VALUE.get(bits)


def _jie_shuangxiong_set_color(state: GameState, seat: int, color: Color | None) -> None:
    """写本回合的颜色（``None`` = 清回"没有"，回合末复位走同一条写入口）。"""
    mask = ((1 << _JSX_COLOR_WIDTH) - 1) << _JSX_COLOR_SHIFT
    flags = _jie_shuangxiong_flags(state, seat) & ~mask
    _jie_shuangxiong_write(
        state, seat, flags | (_JSX_COLOR_CODES.get(color, _JSX_COLOR_NONE) << _JSX_COLOR_SHIFT)
    )


def _jie_shuangxiong_effect(host: Any, frame: Frame, answers: Any) -> Control:
    """提交点：整段替换本次摸牌 → 展示牌堆顶两张 → 选一张获得 → 记下它的颜色。

    四段各一个帧私有游标（展示只做一次、选牌只问一次、搬牌只搬一次、颜色只记一次）；
    搬牌会内联派发"获得牌后"（【清俭】一类）而挂起 ⇒ 续跑从 ``_JSX_MOVED`` 之后接着走。

    「改为」是**整段替换**（与标版 / 【涉猎】同一条：``set_draw_phase_count(owner, 0)``）。
    展示走 :meth:`Engine.reveal_deck_cards`：牌**不动**、牌序不变，没被拿走的那张留在牌堆顶
    （用户 Q2 = 甲）。两堆合计不足两张 ⇒ ``both_decks_empty`` 平局并终止（不发询问）。
    """
    del answers
    owner = frame.data["skill_owner"]
    state = host.state
    if _JSX_STAGE not in frame.data:
        host.set_draw_phase_count(owner, 0)
        frame.data[_JSX_STAGE] = "shown"
        # 阶段体帧缺省 frame_id = 0，而 0 号展示项只停留 1s：这次展示后面还要问一次，
        # 必须绑到一条真实的承载帧上（与界【裸衣】同一条理由）。
        host.open_phase_body_frame(frame)
        shown = host.reveal_deck_cards(frame, seat=owner, count=JIE_SHUANGXIONG_SHOW)
        if shown is None:
            frame.data[_JSX_STAGE] = "done"
            return None
        frame.data[_JSX_SHOWN] = tuple(int(card.card_id) for card in shown)
    shown_ids = tuple(frame.data.get(_JSX_SHOWN, ()))
    if not shown_ids:
        return None
    picked = frame.data.get(_JSX_PICKED)
    if picked is None:
        answer = host.ask_selection(
            frame,
            owner=_ASK_JSX_PICK,
            key="jie_shuangxiong:pick",
            actor=owner,
            timing=Timing.PHASE_DRAW,
            spec=SelectionSpec(zones=(Zone.HAND,), total=(1, 1), optional=False),
            build_face=lambda: (
                tuple(
                    Slot(ref=ZoneRef(Zone.HAND, owner), card=state.card(card_id))
                    for card_id in shown_ids
                ),
                shown_ids,
            ),
            revealed=state.refs(shown_ids),
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 取消 ⇒ 停本段：不选牌、不搬牌、不记颜色（展示过的牌不动）。
            return None
        if not answer:
            # ``optional=False`` ⇒ 引擎不会给空答案；宿主级直接调回调的测试塞空元组时
            # 按"这一步结束"收口，不再追问。
            return None
        picked = int(answer[0])
        frame.data[_JSX_PICKED] = picked
    if not frame.data.get(_JSX_MOVED):
        control = host.move_in_frame(
            frame,
            state.refs((picked,)),
            to_zone=ZoneRef(Zone.HAND, owner),
            reason=MoveReason.PUT,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
        frame.data[_JSX_MOVED] = True
        _jie_shuangxiong_set_color(
            state, owner, color_of_suit(state.card(picked).suit)
        )
    return None


JIE_SHUANGXIONG_FLOW = SkillFlow(
    name="jie_shuangxiong", steps=(), effect=_jie_shuangxiong_effect
)
"""界【双雄】的零步流水线：[是否发动] → 展示两张 → 选一张 → 搬牌 + 记色（无步骤）。"""


def _jie_shuangxiong_candidate(state: GameState, ctx: ModifierContext, current: Any) -> Any:
    """界【双雄】的转化候选：与**以此法获得的牌**颜色不同的手牌，一张当【决斗】**使用**。

    早退三条与标版同形（``ctx.card is not None`` / ``ctx.owner != ctx.subject`` / 只认出牌
    阶段）。判据读**实例位段**（不是 ``Player.shuangxiong_judge_color``：那是标版的字段，
    两版同场时不互相覆盖）。颜色对不上 / 没有颜色 ⇒ ``sources=()`` ⇒ 零候选、清单不出现。
    """
    if ctx.card is not None or ctx.owner != ctx.subject:
        return current
    if ctx.scope is not CandidateScope.PLAY:
        return current
    color = _jie_shuangxiong_color(state, ctx.subject)
    if color is None:
        return current
    sources = tuple(
        (card_id,)
        for card_id in state.player(ctx.subject).hand
        if color_of_suit(state.card(card_id).suit) is not color
    )
    if not sources:
        return current
    return (
        *current,
        *virtual_candidates(
            state,
            ctx,
            target_type_id="duel",
            sources=sources,
            scopes=(CandidateScope.PLAY,),
        ),
    )


def _jie_shuangxiong_source_filter(
    state: GameState, seat: int, product: str, sources: tuple[int, ...]
) -> bool:
    """界【双雄】的 E2 来源谓词：**一张、在手牌、颜色与本回合记下的颜色不同**。

    与 :func:`_jie_shuangxiong_candidate` 同一份判据（同一处读实例位段）；没有颜色 /
    不在手牌 / 同色 ⇒ 不归它，别家同产物（【决斗】）的单源转化不会互认。
    """
    del product
    if len(sources) != 1:
        return False
    color = _jie_shuangxiong_color(state, int(seat))
    if color is None:
        return False
    card_id = int(sources[0])
    if not source_available(state, (card_id,), state.player(int(seat)).hand):
        return False
    return color_of_suit(state.card(card_id).suit) is not color


def _jie_shuangxiong_duel_frame(
    host: Any, frame: Frame, owner: int
) -> Frame | None:
    """这一帧是不是在"我以此法使用的那张【决斗】"的子树里；是则返回那张 USE 帧。

    判据全在帧载荷上（不认技能名）：最近的 USE 祖先的使用者是持有者 · 产物是**虚拟**
    【决斗】 · 单来源 · 来源颜色与本回合记下的颜色不同。
    """
    use = host.proximate_cause(frame, FrameKind.USE)
    if use is None:
        return None
    card = use.data.get("card")
    if card is None or not getattr(card, "is_virtual", False):
        return None
    if str(card.type) != "duel":
        return None
    if int(use.data.get("source", -1)) != owner:
        return None
    color = _jie_shuangxiong_color(host.state, owner)
    if color is None:
        return None
    sources = tuple(int(source) for source in card.virtual_sources)
    if len(sources) != 1:
        return None
    if color_of_suit(host.state.card(sources[0]).suit) is color:
        return None
    return use


def _jie_shuangxiong_record_condition(host: Any, frame: Frame) -> bool:
    """``PLAY_ON_PLAY`` 的触发条件：**对方**在"我以此法使用的【决斗】"里打出了一张【杀】。

    我方打出的不算（"对方打出的"）；沿用 Q1 的口径，判据只看**打出者座位**——
    【激将】这类代打走 ``play_card(..., source=对方)``，按牌面语义记在对方头上。
    """
    matched = frame.data.get(MATCH_OWNER_KEY)
    if matched is None:
        return False
    owner = int(matched)
    if frame.data.get("source") == owner:
        return False
    card = frame.data.get("card")
    if card is None or not is_slash(behavior_for(card)):
        return False
    return _jie_shuangxiong_duel_frame(host, frame, owner) is not None


def _jie_shuangxiong_record(host: Any, frame: Frame) -> Control:
    """``PLAY_ON_PLAY`` 的簿记：把这一张【杀】的**实体牌 id 组**记进那张 USE 帧。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return None
    use = _jie_shuangxiong_duel_frame(host, frame, int(owner))
    if use is None:
        return None
    played = frame.data.get("card")
    if played is None:
        return None
    if getattr(played, "is_virtual", False):
        ids = tuple(int(source) for source in played.virtual_sources)
    else:
        ids = (int(played.card_id),)
    if not ids:
        return None
    plays = use.data.setdefault(_JSX_PLAYS, [])
    if ids not in plays:
        plays.append(ids)
    return None


def _jie_shuangxiong_gainable(state: GameState, use: Frame) -> tuple[int, ...]:
    """这次【决斗】里对方打出的【杀】中**此刻仍在弃牌堆**的那些实体牌 id。"""
    ids: list[int] = []
    for group in use.data.get(_JSX_PLAYS, ()):
        for card_id in group:
            if int(card_id) in ids:
                continue
            if locate(state, int(card_id)).zone is Zone.DISCARD:
                ids.append(int(card_id))
    return tuple(ids)


def _jie_shuangxiong_gain_condition(host: Any, frame: Frame) -> bool:
    """``DAMAGE_AFTER_TAKE`` 的触发条件：**我输掉了那张【决斗】**且还有可拿的【杀】。

    四道门（用户 2026-12-13 报障后补上前两道——旧实现只判"渠道牌对得上"，于是**对方挨打**
    时也来问我一次，第二张【决斗】明明赢了还能再收一次【杀】）：

    1. **受伤的是我**（``DAMAGE_AFTER_TAKE`` 的 ``target`` = 持有者）——派发环会给每个存活
       玩家的实例求条件，不自校就变成"谁挨打都算我"（抄【奸雄】`_hurt_owner` 的判据）；
    2. **伤害来源 = 这张【决斗】的目标**（= 对方）——输了才会被对方打；
    3. 渠道牌就是那张【决斗】；
    4. 对方的【杀】还有能拿的（没有可拿的牌时不发空询问，``edge-cases.md`` 总纪律 1）。

    "没被免疫"由引擎兜住：``damage_after_take`` 在 ``damage_is_prevented`` 时**整步早退**，
    伤害被防止就没有这个时机。
    """
    matched = frame.data.get(MATCH_OWNER_KEY)
    if matched is None:
        return False
    owner = int(matched)
    if int(frame.data.get("target", -1)) != owner:
        return False
    damage_card = frame.data.get("card")
    use = _jie_shuangxiong_duel_frame(host, frame, owner)
    if use is None:
        return False
    targets = tuple(int(seat) for seat in use.data.get("targets", ()))
    if len(targets) != 1 or int(frame.data.get("source", -1)) != targets[0]:
        return False
    if damage_card is None or damage_card.card_id != use.data.get("card").card_id:
        return False
    return bool(_jie_shuangxiong_gainable(host.state, use))


def _jie_shuangxiong_gain(host: Any, frame: Frame) -> Control:
    """``DAMAGE_AFTER_TAKE`` 的效果：把对方在此次【决斗】里打出的【杀】**全拿到手**。

    搬牌前先落"已收口"位（``_JSX_GAIN_DONE``）：``move_in_frame`` 返回 ``"stay"`` 的含义是
    "牌已经搬完、只是『获得牌后』的钩子挂起了"，续跑既不重搬也不重复询问。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return None
    if frame.data.get(_JSX_GAIN_DONE):
        return None
    use = _jie_shuangxiong_duel_frame(host, frame, int(owner))
    if use is None:
        frame.data[_JSX_GAIN_DONE] = True
        return None
    ids = _jie_shuangxiong_gainable(host.state, use)
    if not ids:
        frame.data[_JSX_GAIN_DONE] = True
        return None
    control = host.move_in_frame(
        frame,
        host.state.refs(ids),
        to_zone=ZoneRef(Zone.HAND, int(owner)),
        reason=MoveReason.PUT,
        owner=int(owner),
        actor=int(owner),
    )
    if control == "stay":
        return "stay"
    frame.data[_JSX_GAIN_DONE] = True
    use.data[_JSX_PLAYS] = []
    return None


def _jie_shuangxiong_turn_end_condition(host: Any, frame: Frame) -> bool:
    """``TURN_END`` 的触发条件：**持有者自己的**回合末 ∧ 本回合记过颜色。"""
    matched = frame.data.get(MATCH_OWNER_KEY)
    if matched is None:
        return False
    if frame.data.get("source") != matched:
        return False
    return _jie_shuangxiong_color(host.state, int(matched)) is not None


def _jie_shuangxiong_turn_end(host: Any, frame: Frame) -> Control:
    """``TURN_END`` 的簿记：本回合的转化许可随回合结束清回"没有"。"""
    matched = frame.data.get(MATCH_OWNER_KEY)
    if matched is None:
        return None
    _jie_shuangxiong_set_color(host.state, int(matched), None)
    return None


_JIE_SHUANGXIONG = PhaseBodySkill(
    # 界颜良文丑移动版【双雄】：摸牌阶段改为展示牌堆顶两张、选择并获得其中一张；本回合可
    # 将一张与此牌颜色不同的手牌当【决斗】使用；受到此【决斗】伤害后可获得对方打出的【杀】。
    hero_id="jie_yanliang_wenchou_mobile",
    short_id="shuangxiong",
    timing=Timing.PHASE_DRAW,
    flow=JIE_SHUANGXIONG_FLOW,
    modifiers=(Modifier(ModifierPoint.CANDIDATES, _jie_shuangxiong_candidate),),
    virtual_type_ids=("duel",),
    virtual_source_filter=_jie_shuangxiong_source_filter,
    hooks=(
        Hook(
            Timing.PLAY_ON_PLAY,
            condition=_jie_shuangxiong_record_condition,
            handler=_jie_shuangxiong_record,
            forced=True,
            bookkeeping=True,
        ),
        Hook(
            Timing.DAMAGE_AFTER_TAKE,
            condition=_jie_shuangxiong_gain_condition,
            handler=_jie_shuangxiong_gain,
        ),
        Hook(
            Timing.TURN_END,
            condition=_jie_shuangxiong_turn_end_condition,
            handler=_jie_shuangxiong_turn_end,
            forced=True,
            bookkeeping=True,
        ),
    ),
    requirement=(
        "摸牌阶段，你可以改为展示牌堆顶的两张牌，然后你选择并获得其中一张。若如此做，"
        "本回合你可以将任意一张与以此法获得的牌颜色不同的手牌当【决斗】使用，"
        "然后当你受到此牌造成的伤害后，你可以获得对方打出的所有【杀】"
    ),
    # 两段效果各问各的（用户 2026-12-13 报障：伤害后那一问原来读的是"摸牌阶段…"整句）。
    # 键 = 询问自带的 ``timing``，不新增协议字段；一句话的 ``requirement`` 仍是**完整牌面**，
    # 武将面板 / `descriptions.json` 照旧读它。
    timed_requirements={
        Timing.PHASE_DRAW: (
            "摸牌阶段，你可以改为展示牌堆顶的两张牌，然后你选择并获得其中一张；"
            "若如此做，本回合你可以将任意一张与以此法获得的牌颜色不同的手牌当【决斗】使用"
        ),
        Timing.DAMAGE_AFTER_TAKE: (
            "当你受到此牌造成的伤害后，你可以获得对方打出的所有【杀】"
        ),
    },
    step_requirements={"card": "选择并获得展示的两张牌中的一张"},
)
"""界【双雄】的声明（阶段体 + 转化的 `CANDIDATES` + 两条簿记 / 询问钩子）。"""


# ---------------------------------------------------------------------------
# 一将成名-2014·顾雍【秉壹】（yijiang-2014 票 09 / W5b）
#
#     结束阶段，你可以展示所有手牌。若你的手牌颜色均相同，
#     你令至多等同于你手牌数名角色各摸一张牌。
#
# 用户 2026-11-09 签 Q-G2 = A（按用户源文件那一版）：**只看颜色**（界顾雍移动版是「颜色
# **或类别**均相同」，本版没有类别那一支）、座位池**含自己**、N = **展示那一刻**的手牌数。
# 两条已签的边界直接沿用：1 张手牌「均相同」= 平凡成立（`04-bingyi-uniform.md`）、
# 0 张手牌**不给入口**（`02-guyong.md` Q3 = A）。
#
# 形状 = `shapes.md` §2 第 9 行「手写主体」+ 阶段体：流水线**一步都不装**（零步），
# "展示 → 判条件 → 选至多 N 名角色 → 逐座位摸一张"整段住 ``effect``。座位步**不能**做成
# ``PickSeats`` 步骤：流水线的任一步「没有候选」= 取消整条（零副作用），而本技能在条件
# 不成立时仍必须**已经展示过手牌**——放进流水线，那一支就只剩取消、展示随之丢失。
#
# 与界版【秉壹】A4：``requirement`` / ``step_requirements`` 在声明级**逐字**写自己那一版
# （短 id 表 ``_REQUIREMENTS`` / ``_STEP_REQUIREMENTS`` 里**不加** ``"bingyi"`` 一行，
# 否则两条声明会抢同一行）；两版的 ``SkillFlow.name`` 也各起各的。
#
# **界版（yijiang-2014-round2 票 13）与 OL 版的差别只有条件一处**：
#
#     结束阶段，你可以展示所有手牌。若你的手牌颜色**或类别**均相同，
#     你令至多等同于你手牌数名角色各摸一张牌。
#
# ⇒ **第二条声明 + 同一个手写主体**（不复制那 200 行）：判据按 ``skill_id`` 切换（先例 =
# 界张角【黄天】按 ``skill_id`` 参数化三个 helper），其余（逐张 ``reveal_card`` → 定格 N →
# 座位多选面 → 逐座位 ``draw_for_hand``）界版一行都不另写。技能帧里"此刻在跑哪条技能"的
# 事实就是 ``running_skill``（派发环在每次进回调前写下），故主体不需要闭包 / 参数化声明。
# ---------------------------------------------------------------------------

BINGYI = hero_skill_id("guyong", "bingyi")
"""顾雍【秉壹】的全限定技能 id（一将成名-2014 / OL 版）。"""

JIE_BINGYI = hero_skill_id("jie_guyong_mobile", "bingyi")
"""界顾雍移动版【秉壹】的全限定技能 id（jie-yijiang-2014-mobile；票 13 追加的第二条技能）。

与 :data:`BINGYI` 共用同一份手写主体与同一条 ``condition``，**只有**「均相同」的判据按本 id
分叉（界版多「或类别」那一支，见 :func:`_bingyi_uniform`）。
"""

_BINGYI_REVEALED = "bingyi_revealed"
"""帧私有：这批手牌已经展示过（重入不重复亮；展示段本身不挂起，游标是幂等闸）。"""

_BINGYI_CAP = "bingyi_cap"
"""帧私有：N = **展示那一刻**的手牌数（G9①：选人 / 摸牌期间手牌再变**不重算**）。"""

_BINGYI_UNIFORM = "bingyi_uniform"
"""帧私有：「均相同」在**展示那一刻**是否成立（同上：定格，不随途中手牌变化重判）。"""

_BINGYI_DRAWN = "bingyi_drawn"
"""帧私有：**已经摸过的座位**（摸牌可能内联挂起；续跑据此不重摸）。"""


def _bingyi_uniform_color(state: GameState, card_ids: tuple[int, ...]) -> bool:
    """这批手牌的颜色是否**全部相同**（OL 版的条件；界版「颜色或类别」的第一支）。

    1 张 = **平凡成立**（`04-bingyi-uniform.md` 的 A 裁定）；无颜色的牌 ⇒ fail-closed 不成立
    （账本 L896：无点数的牌遇到比较一律 fail-closed）。空手牌**进不到这里**（入口在
    ``condition`` 那一层就挡掉了，Q3 = A）；万一进来也只给 0 个名额 ⇒ 按不成立处理，
    不构造 ``[1, 0]`` 这种没有候选的面（`edge-cases.md` 总纪律 1：不发没有候选的询问）。
    """
    if not card_ids:
        return False
    colors = {color_of_suit(state.card(card_id).suit) for card_id in card_ids}
    if None in colors:
        return False
    return len(colors) <= 1


def _bingyi_uniform_category(state: GameState, card_ids: tuple[int, ...]) -> bool:
    """这批手牌的**大类**（基本 / 锦囊 / 装备）是否全部相同——只有界版会问这一支。

    读数据层的大类（:func:`sgs.data.card_category`），不抄牌名清单；无大类（虚拟牌 /
    未注册牌名）的那一张 ⇒ 这一支 fail-closed 不成立（与颜色那一支同一条口径：缺事实的
    比较不成立）。空手牌同上不进这里。
    """
    if not card_ids:
        return False
    categories = {
        card_category(state.pack_id, state.card(card_id).type) for card_id in card_ids
    }
    if None in categories:
        return False
    return len(categories) <= 1


def _bingyi_uniform(
    state: GameState, card_ids: tuple[int, ...], skill_id: str = BINGYI
) -> bool:
    """条件判据：这批手牌是否「均相同」——**按 ``skill_id`` 切换哪一版**（票 13）。

    - ``BINGYI``（一将成名-2014 / OL）⇒ **只看颜色**（牌面没有"类别"那半句）；
    - ``JIE_BINGYI``（界顾雍移动版）⇒ 颜色 **或** 类别均相同。

    「或」是**两支各自判**：颜色那一支因缺花色而不成立时，类别那一支仍可成立（反过来也
    一样）；这与"缺事实的那一支 fail-closed"同一条口径，不是整条条件 fail-closed。
    """
    if _bingyi_uniform_color(state, card_ids):
        return True
    return skill_id == JIE_BINGYI and _bingyi_uniform_category(state, card_ids)


def _bingyi_reveal(host: Any, frame: Frame, owner: int) -> None:
    """效果第 1 段：把手牌**整批**标成公开事实（一条 ``show``），一张都不搬。

    「展示」不是移动（规则 §4.8 / 账本 L775③），故走 :meth:`Engine.reveal_cards` 这条既有
    通道（与【火攻】/界【清俭】同一条）——牌面是「展示所有手牌」、没写"依次展示" ⇒ 一次
    全展示；舞台的「展示组」由它渲染，技能不另造形态。
    """
    if frame.data.get(_BINGYI_REVEALED):
        return
    frame.data[_BINGYI_REVEALED] = True
    hand = tuple(host.state.player(owner).hand)
    host.reveal_cards(frame, owner, host.state.refs(hand))


def _bingyi_seats(host: Any, frame: Frame, owner: int, skill_id: str = BINGYI) -> Any:
    """效果第 2 段：**一次**多选至多 N 名角色（可放弃）；返回座位元组 / ``"stay"``。

    面 = W1 的座位多选面（本模板的**首个载体**）：``options`` 全是 ``seat:N`` ⇒ 服务端派生的
    ``option_seats`` 非空 ⇒ 界面进牌桌多选、**一次提交**（用户 2026-11-09 的 Q-W1 原话：
    "一次点选多个座位（类似【铁索连环】），不要选好一个提交再继续选"）。池 = 全部存活角色
    （**含自己**，Q-G2 = A），按座位序；``[1, N]`` + ``optional=True`` = 「至多」（上限 +
    可放弃，账本 L775 / L753）。

    table-ux-overhaul 票 13 起这一问走 :meth:`Engine.ask_seats`（"一次选多名角色"的唯一入口）：
    载荷（不枚举档）与返回形状都收在那里，"至多 N 名"不再由每个技能各写一遍。

    ``skill_id`` = **正在跑的那一版**（两版各自一条声明，A4）：它拼出这一步的询问 id
    （``hero.jie_guyong_mobile.bingyi:seat``），投影的 ``_step_requirement`` 据此查**那条
    声明**的逐步文案——写成常量 ``BINGYI`` 会让界版显示 OL 那一行。
    """
    cap = int(frame.data[_BINGYI_CAP])
    pool = tuple(player.seat for player in host.state.players if player.alive)
    answer = host.ask_seats(
        frame,
        owner,
        Timing.PHASE_FINISH,
        skill_id=f"{skill_id}:seat",
        pool=pool,
        lo=1,
        hi=cap,
        optional=True,
    )
    if host.suspended(answer):
        return "stay"
    return tuple(answer)


def _bingyi_draw(host: Any, frame: Frame, chosen: tuple[int, ...]) -> Any:
    """效果第 3 段：逐座位**各摸一张**（G5；不是"整次一次性摸 N 张"），返回 ``"stay"`` / ``None``。

    帧内游标 ``bingyi_drawn`` 在**摸牌之前**前进（与【连营】同姿态）：摸牌会内联派发
    "获得牌后"的钩子（【清俭】一类）并挂起，续跑据此跳过已摸过的座位。
    G9②：已选座位在途中阵亡 ⇒ 跳过（给死者摸牌没有意义）。
    """
    drawn: list[int] = frame.data.setdefault(_BINGYI_DRAWN, [])
    for seat in chosen:
        if seat in drawn:
            continue
        drawn.append(seat)
        if not host.state.player(seat).alive:
            continue
        # 摸牌也算「获得牌」（票 24）：逐座摸牌会在中途触发钩子并挂起 ⇒ 原样上抛，
        # 否则引擎会带着待答询问继续摸下一座，答复随后错配（【连营】注释里的实机根因）。
        if host.draw_for_hand(frame, seat, 1) == "stay":
            return "stay"
    return None


def _bingyi_effect(host: Any, frame: Frame, answers: Any) -> Any:
    """提交点：展示所有手牌 → （「均相同」则）一次多选至多 N 名角色 → 逐座位各摸一张。

    **两版共用这一份主体**（票 13）：哪一版在跑由帧私有 ``running_skill`` 回答——派发环在
    每次进回调前写下它（:func:`~sgs.skills.catalog._enter_skill_keys`），挂起重入时写回的
    仍是同一个值，故它就是"条件该按哪一版判"的既有事实；没写时（直接调用）缺省 OL 那一版。
    """
    del answers
    owner = int(frame.data["skill_owner"])
    skill_id = str(frame.data.get(RUNNING_SKILL_KEY) or BINGYI)
    hand = tuple(host.state.player(owner).hand)
    if not frame.data.get(_BINGYI_REVEALED):
        # N 与「均相同」都在**展示那一刻**定格（G9①）：之后手牌再变不重算。
        frame.data[_BINGYI_CAP] = len(hand)
        frame.data[_BINGYI_UNIFORM] = _bingyi_uniform(host.state, hand, skill_id)
    _bingyi_reveal(host, frame, owner)
    if not frame.data.get(_BINGYI_UNIFORM):
        return None
    chosen = _bingyi_seats(host, frame, owner, skill_id)
    if chosen == "stay":
        return "stay"
    return _bingyi_draw(host, frame, chosen)


def _bingyi_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**我的**结束阶段 ∧ 我手上**有牌**。

    - "关于我"自校一次（``frame.data["source"] == 持有者``，抄【琴音】`_qinyin_condition`
      的写法；阶段体的 ``available`` 另挡一层是防御而非替代）⇒ 别人的结束阶段连问都不问；
    - **0 张手牌不给入口**（`02-guyong.md` Q3 = A，直接沿用）：没有可展示的东西，
      名额也是 0 ⇒ 不构造没有候选的面。

    条件为假 ⇒ 派发环连"是否发动"都不问（零副作用）。
    """
    matched = frame.data.get(MATCH_OWNER_KEY)
    if matched is None:
        return False
    if frame.data.get("source") != matched:
        return False
    return bool(host.state.player(int(matched)).hand)


GUYONG_BINGYI_FLOW = SkillFlow(name="guyong_bingyi", steps=(), effect=_bingyi_effect)
"""【秉壹】的零步流水线：[是否发动] → 展示 → （「均相同」则）至多 N 名角色各摸一张（无步骤）。

必须是**模块级具名常量**（``tests/test_ask_points.py`` 的"全部模块级 flow 的 name 两两
不同"）；``guyong_bingyi`` 与本模块界版那份 ``jie_guyong_bingyi`` 各叫各的（A4）。
"""

JIE_GUYONG_BINGYI_FLOW = SkillFlow(
    name="jie_guyong_bingyi", steps=(), effect=_bingyi_effect
)
"""界顾雍移动版【秉壹】的零步流水线（票 13）：**同一个主体**（:func:`_bingyi_effect`），
只是 ``SkillFlow.name`` 另起（A4 + ``tests/test_ask_points.py`` 的唯一性）。
"""


_GUYONG_BINGYI = PhaseBodySkill(
    # 顾雍【秉壹】（一将成名-2014 / OL）：结束阶段，你可以展示所有手牌。若你的手牌颜色
    # 均相同，你令至多等同于你手牌数名角色各摸一张牌。**只看颜色**（没有「或类别」那一支）。
    hero_id="guyong",
    short_id="bingyi",
    timing=Timing.PHASE_FINISH,
    flow=GUYONG_BINGYI_FLOW,
    condition=_bingyi_condition,
    requirement=(
        "结束阶段，你可以展示所有手牌。若你的手牌颜色均相同，"
        "你令至多等同于你手牌数名角色各摸一张牌"
    ),
    # 逐步文案的键 = 询问 ``skill_id`` 冒号后那段（``hero.guyong.bingyi:seat``）：投影的
    # ``_step_requirement`` 按它查本表，故座位多选面在提示条上显示这一句（票 09 §2.6）。
    step_requirements={
        "seat": "选择令其摸一张牌的角色（可多选，选好后提交）"
    },
)


_JIE_GUYONG_BINGYI = PhaseBodySkill(
    # 界顾雍移动版【秉壹】（界一将成名-2014·移动版）：与 OL 版**只差条件那一处**——
    # 「颜色**或类别**均相同」。主体 / 条件 / 座位面全部复用上面那一份，界版一行不复制。
    hero_id="jie_guyong_mobile",
    short_id="bingyi",
    timing=Timing.PHASE_FINISH,
    flow=JIE_GUYONG_BINGYI_FLOW,
    condition=_bingyi_condition,
    requirement=(
        "结束阶段，你可以展示所有手牌。若你的手牌颜色或类别均相同，"
        "你令至多等同于你手牌数名角色各摸一张牌"
    ),
    # 逐步文案同样在声明级逐字写（A4）：键 = 询问 ``skill_id`` 冒号后那段，而这句询问挂在
    # **本版**的技能 id 上（``hero.jie_guyong_mobile.bingyi:seat``）⇒ 投影查到的是这一行。
    step_requirements={
        "seat": "选择令其摸一张牌的角色（可多选，选好后提交）"
    },
)


PHASE_BODY_SKILLS: tuple[PhaseBodySkill, ...] = (
    _YINGZI,
    _JIE_YINGZI,
    _SUNCE_YINGZI,
    _JIE_SUNCE_YINGZI,
    _BIYUE,
    _TUXI,
    _JIE_TUXI,
    _LUOYI,
    _JIE_LUOYI,
    _KEJI,
    _KEJI_JIE,
    _TISHEN,
    _JIE_BIYUE,
    _JUSHSOU,
    _BOTU,
    _XUNXUN,
    _SHELIE,
    _SHENSU,
    _JIE_SHENSU,
    _XIAOHOUBA_SHENSU,
    _QINYIN,
    _SHUANGXIONG,
    _JIE_SHUANGXIONG,
    _GUYONG_BINGYI,
    _JIE_GUYONG_BINGYI,
)
"""L 族十三条技能的逐字声明（票 12 §落地表第 17/27 行 + M6 票 01 的【突袭】/【裸衣】、
票 03 的【克己】、票 05 的【替身】、票 06 的界【克己】、票 07 的界【闭月】、
票 08 的界【英姿】、票 11 的【博图】、票 14 的界【突袭】/界【裸衣】、票 15 的界【恂恂】
——【博图】挂在**回合结束时**而不是阶段体上，派发机制相同，见
:meth:`Engine._dispatch_phase_body`）。yijiang-2014 票 09 起加顾雍【秉壹】（**手写主体**
+ ``PHASE_FINISH``；座位步是手写的座位多选面，故流水线零步）；yijiang-2014-round2 票 13
起加**界顾雍移动版**【秉壹】（第二条声明 + **同一个手写主体**，条件按 ``skill_id`` 切换
「颜色 **或** 类别」，见 :func:`_bingyi_uniform`）。"""

_REQUIREMENTS: dict[str, str] = {
    "yingzi": "多摸一张牌",
    "biyue": "摸一张牌",
    "tuxi": "放弃摸牌，改为获得至多两名其他角色的各一张手牌",
    "luoyi": "少摸一张牌；本回合你的【杀】或【决斗】造成的伤害 +1",
    "keji": "跳过弃牌阶段",
    "tishen": "将体力回复至体力上限，然后摸以此法回复的体力值数张牌",
    "botu": "执行一个额外的回合",
    "xunxun": "观看牌堆顶四张牌，两张置于牌堆顶、其余置于牌堆底",
    "jushou": "摸三张牌，然后翻面",
    "shelie": "亮出牌堆顶的五张牌，然后获得其中每种花色的牌各一张",
    "shensu": (
        "回合开始时，你可以选择一至两项：【1】跳过判定阶段和摸牌阶段；"
        "【2】跳过出牌阶段并弃置一张装备牌。你每以此法选择一项，"
        "便视为你使用一张无距离限制的普通【杀】"
    ),
    "shuangxiong": (
        "改为进行一次判定，然后你获得此判定牌；本回合你可以将一张与判定结果颜色不同的"
        "手牌当【决斗】使用"
    ),
    "qinyin": (
        "弃牌阶段结束时，若你于此阶段内弃置过至少两张手牌，"
        "你可以选择一项：令所有角色各回复1点体力，或令所有角色各失去1点体力"
    ),
}
"""L 族八条技能的"需要做什么"文案（item 4）；键 = 短 id，与声明同处。"""

_STEP_REQUIREMENTS: dict[str, dict[str, str]] = {
    # M6 票 01【突袭】：座位步的询问 ``skill_id`` 是 ``tuxi:seat:<序号>`` ⇒ 键 = ``seat``。
    "tuxi": {"seat": "选择至多两名其他角色（各获得其中一张手牌）"},
    # 用户裁定：界【裸衣】亮出三张后的第二次询问（``luoyi:gain``）⇒ 键 = ``gain``。
    "luoyi": {
        "gain": "选择是否获得亮出牌里的基本牌 / 武器牌 /【决斗】；"
        "不获得则三张置入弃牌堆，正常摸两张"
    },
    # 神吕蒙移动版【涉猎】：选牌面是"亮出的五张"（处理区，公开）⇒ 键 = "card"。
    "shelie": {
        "card": "获得其中每种花色的牌各一张（每种花色至多一张，可一张不选；"
        "未获得的置入弃牌堆）"
    },
    # 风包夏侯渊【神速】（票 01）：选项步 / 手写选目标 / 弃装备三处逐步文案。
    "qinyin": {
        "option": "选择一项：令所有角色各回复1点体力 / 令所有角色各失去1点体力",
    },
    "shensu": {
        "items": "选择一至两项：【1】跳过判定阶段和摸牌阶段；【2】跳过出牌阶段并弃置一张装备牌",
        "target": SHENSU_TARGET_WORDING,
        "card": "弃置一张装备牌（手牌或装备区）",
    },
}
"""多步阶段体技能的逐步文案（M6 票 01）；键 = 短 id → 步骤名 → 文案。"""


def phase_body_activation_plans() -> dict[str, Any]:
    """L 族的发动形态注册表（由 :data:`sgs.skills.catalog.ACTIVATION_PLANS` 末尾并入）。

    六条技能的形态同形：**技能持有者就是当前回合角色**才 ``available``——阶段体帧的
    ``source`` 由 :meth:`Engine._dispatch_phase_body` 设成当前回合角色。别的人摸牌 /
    结束阶段里，这条实例连"是否发动"都不问（与【观星】的 ``_guanxing_plan`` 同一条理由）。
    声明了 :attr:`PhaseBodySkill.available` 的（【突袭】"有牌可拿"）再叠一层前提。
    限定技的"已用"门在派发环（:func:`sgs.skills.catalog.dispatch_timing`）里，不在这里
    重复——本函数只回答"这一问在不在这个人的阶段里"。

    **"是谁的阶段"这一问只对帧外时机成立**（jie-huo-yanliang 票 01）：``PhaseBodySkill.hooks``
    把别的时机也挂进同一条声明之后，本函数仍会被问（注册表按 ``skill_id`` 一张表）。真实结算
    帧（``USE`` / ``PLAY`` / ``DAMAGE`` …）的 ``source`` 是**动作发起者**、不是"谁的阶段"——
    界【双雄】的两条钩子正是在"别人打出【杀】""别人对我造成伤害"的帧上触发，拿 ``source``
    比 ``owner`` 会把它们整条挡掉。故判据加一层"这条帧是不是帧外时机造的那条"：
    :meth:`Engine._dispatch_phase_body` 造的帧 ``frame_id`` 恒 0（不压栈、无记录身份），
    真实结算帧的 id 由 :meth:`Engine.push_frame` 分配、恒为正。
    """

    def plan_for(skill: PhaseBodySkill) -> Any:
        def plan(state: GameState, frame: Frame, instance: Any) -> ActivationPlan:
            if frame.frame_id == 0 and frame.data.get("source") != instance.owner:
                return ActivationPlan(available=False)
            if skill.available is not None and not skill.available(state, instance.owner):
                return ActivationPlan(available=False)
            return ActivationPlan()

        return plan

    return {skill.skill_id: plan_for(skill) for skill in PHASE_BODY_SKILLS}


def phase_body_skill_definitions() -> tuple[SkillDef, ...]:
    """L 族十条技能的 :class:`~sgs.skills.catalog.SkillDef`（每条技能一个）。

    除界【英姿】外都**非锁定**（技能面写"你可以"）⇒ 先问"是否发动"再执行；界【英姿】
    牌面写"锁定技" ⇒ ``locked=True``、不问即执行（M6 票 08）。``carrier = HERO``
    ⇒ 优先级档由载体派生；``skill_type`` 取自声明（缺省 ``NORMAL``，【替身】是
    ``LIMITED``——锁定 / 非锁定与它正交）。
    挂点是**阶段体**（``Hook(timing)``），消费方是票 10 的 ``_dispatch_phase_body``；
    【裸衣】/ 界【英姿】各带一条随身修饰器（随实例存亡）。
    """
    return tuple(
        SkillDef(
            skill_id=skill.skill_id,
            locked=skill.locked,
            carrier=CarrierKind.HERO,
            skill_type=skill.skill_type,
            hooks=(
                Hook(skill.timing, flow=skill.flow, condition=skill.condition),
                *skill.hooks,
            ),
            modifiers=skill.modifiers,
            deck_arrange=skill.deck_arrange,
            timed_requirements=skill.timed_requirements,
            requirement=skill.requirement or _REQUIREMENTS[skill.short_id],
            step_requirements=skill.step_requirements
            or _STEP_REQUIREMENTS.get(skill.short_id),
            per_round_limit=skill.per_round_limit,
            virtual_type_ids=skill.virtual_type_ids,
            virtual_source_counts=skill.virtual_source_counts,
            virtual_source_filter=skill.virtual_source_filter,
            badge=skill.badge,
        )
        for skill in PHASE_BODY_SKILLS
    )

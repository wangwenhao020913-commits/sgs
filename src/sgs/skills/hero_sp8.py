r"""SP武将组8 的武将技能：刘焉【图射】/ 鲁芝【清忠】（``sp8`` 包）。

**模块内的技能归属**（一条技能住哪一族，就住那个模块）：

- 刘焉【图射】= 本模块（``USE_AFTER_DESIGNATE_TARGET`` 钩子 + 零步流水线 + 摸 X 张）；
- 刘焉【立牧】= **A 族主动技**（牌面「出牌阶段，你可以…」= 点击即发动），住
  :mod:`sgs.skills.active`——A 族的唯一装载点是那边的 ``ACTIVE_SKILLS``（与马云騄【马术】
  住 :mod:`sgs.skills.target_change` 同一条理由：一族一声明面，不按武将分文件）。
  立牧的询问剧本 / 读法表见 ``.scratch/sp8-liuyan/issues/01-liuyan.md`` §2。
- 鲁芝【清忠】= 本模块（两条帧外时机钩子 + 手写段机，见文件末尾那一节）；
- 鲁芝【卫境】= **A 族主动技 + 提供者**，住 :mod:`sgs.skills.active`（同上理由；
  询问剧本 / 读法表见 ``.scratch/sp8-luzhi/issues/01-luzhi.md`` §2）。

牌面权威 = **OL 现行**（账本 L963「技能文本以 OL 现行为准」）：OL 刘焉页
（``https://www.sanguosha.com/hero/634``，2026-11-17 抓取）与移动版官方页
（``https://www.sanguosha.cn/pc/hero-detail-239.html``，同日）**同文**：

    图射：当你使用非装备牌指定目标后，若你没有基本牌，则你可以摸X张牌
          （X为此牌指定的目标数）。

用户 2026-11-17 签的裁定（票 01「询问剧本」+ §0.2 的 Q-A）：

- **闸门是"产物大类不是装备牌"，不是"有没有目标"**（用户逐字口径）：「装备牌也是指定目标
  的，但是该技能限制了『非装备牌』，也就是说使用『装备牌』不摸牌的原因不是没有指定目标，
  而是技能硬限制」⇒ 装备牌照样把**自己**指定为目标，挡它的是文本；反过来，**自用的非装备
  牌**（【桃】/【无中生有】/【酒】/【闪电】/转化【乐不思蜀】）照样触发、X = 1；
- **Q-A = 不触发**：0 个座位目标的使用（无懈可击）不产出询问、不摸牌（`X = 0`）；
- **X = 本次使用的座位目标数**，含自己（官方移动版攻略：「像桃、酒、闪、杀等很多牌打出时
  仅能指定一个目标而摸一牌」）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Category, SkillType, card_category, hero_skill_id
from sgs.effects import CarrierKind
from sgs.resolution import Control, Frame
from sgs.state import GameState
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
    _QINGZHONG_PENDING,
    Hook,
    SkillDef,
    instance_key,
    resolve_instances,
)
from .flow import SkillFlow, zero_step_effect

__all__ = [
    "LUZHI",
    "QINGZHONG",
    "QINGZHONG_DRAW_FLOW",
    "QINGZHONG_SWAP_FLOW",
    "TUSHE",
    "TUSHE_FLOW",
    "liuyan_skill_definitions",
    "luzhi_skill_definitions",
]

TUSHE = hero_skill_id("liuyan", "tushe")
"""刘焉【图射】的全限定技能 id。"""

_TUSHE_DRAWN = "tushe_drawn"
"""帧私有：本次发动的摸牌段已经跑过（挂起续跑不重摸）。"""

_TUSHE_X = "tushe_x"
"""帧私有：本次发动的 X（首次执行时定格；摸牌会改手牌，重入不得重算）。"""

_REQUIREMENT_TUSHE = (
    "当你使用非装备牌指定目标后，若你没有基本牌，则你可以摸X张牌"
    "（X为此牌指定的目标数）。"
)
"""【图射】的牌面逐字（OL 现行；``requirement`` 槽位）。"""


def _hand_has_basic(state: GameState, seat: int) -> bool:
    """``seat`` 的**手牌**里有没有基本牌（牌面「若你没有基本牌」）。

    判据 = 内容包的牌名大类（:func:`sgs.data.card_category`），不抄牌名清单。区域口径：
    默认读法（一）③「『基本牌』= **手牌中的**该类」；装备区 / 判定区都不可能装基本牌，
    故"手牌区"与"所有区域"在这一条上等价。
    """
    return any(
        card_category(state.pack_id, state.card(card_id).type) is Category.BASIC
        for card_id in state.player(seat).hand
    )


def _tushe_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**本人**使用 ∧ 产物不是装备牌 ∧ 手牌没有基本牌 ∧ 至少 1 个座位目标。

    「本人」读 :data:`~sgs.skills.catalog.MATCH_OWNER_KEY` + 使用帧的 ``source``（样板
    ``hero.mayunlu.fengpo`` 的 ``_fengpo_condition``）；「非装备牌」读**产物**的牌名大类
    ——转化 / 纯虚拟牌因此按产物判（【武圣】的虚拟【杀】算非装备，见默认读法（一）④
    「使用类效果不看区域」）。

    目标数 < 1 直接把条件判假：`X = 0` 时"摸 0 张"与不触发在结算上相同，而多发一条询问
    只涨噪音（用户 2026-11-17 签 Q-A = 不触发）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    if len(tuple(frame.data.get("targets", ()))) < 1:
        return False
    card = frame.data.get("card")
    if card is None:
        return False
    if card_category(host.state.pack_id, card.type) is Category.EQUIPMENT:
        return False
    return not _hand_has_basic(host.state, int(owner))


def _tushe(host: Any, frame: Frame) -> Control:
    """效果：摸 X 张（X = 本次使用的座位目标数）。

    **游标先落、再摸**：摸牌会内联派发「获得牌后」并可能挂起（``Engine.draw_for_hand``
    的 docstring 逐字要求"调用方必须把 ``"stay"`` 原样返回"）⇒ 挂起续跑会重跑本函数，
    没有 :data:`_TUSHE_DRAWN` 就会多摸一次。
    """
    if frame.data.get(_TUSHE_DRAWN):
        return None
    x = frame.data.get(_TUSHE_X)
    if x is None:
        x = len(tuple(frame.data.get("targets", ())))
        frame.data[_TUSHE_X] = x
    if int(x) <= 0:
        return None
    frame.data[_TUSHE_DRAWN] = True
    if host.draw_for_hand(frame, int(frame.data["skill_owner"]), int(x)) == "stay":
        return "stay"
    return None


TUSHE_FLOW = SkillFlow(name="tushe", steps=(), effect=zero_step_effect(_tushe))
"""【图射】的零步流水线：[是否发动] → 摸 X 张（无步骤）。

必须是**模块级具名常量**：``tests/test_ask_points.py`` 只发现模块级 ``SkillFlow`` 实例。
"""

_TUSHE_DEF = SkillDef(
    skill_id=TUSHE,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.USE_AFTER_DESIGNATE_TARGET,
            condition=_tushe_condition,
            flow=TUSHE_FLOW,
        ),
    ),
    requirement=_REQUIREMENT_TUSHE,
)

LIUYAN_SKILL_DEFS: tuple[SkillDef, ...] = (_TUSHE_DEF,)
"""刘焉的技能定义：只装**非 A 族**那一条（【立牧】由 ``ACTIVE_SKILLS`` 派生，见模块头）。"""


def liuyan_skill_definitions() -> tuple[SkillDef, ...]:
    """SP武将组8 的技能定义（由 :data:`sgs.skills.CATALOG` 末尾并入）。"""
    return LIUYAN_SKILL_DEFS


# ---------------------------------------------------------------------------
# SP武将组8·鲁芝【清忠】（sp8-luzhi 票 01；用户 2026-12-13 签 Q1–Q4 / Q8）
#
# 牌面（本地素材逐字 = OL 现行；移动版在官网写「手牌数最少的角色（除你以外）」且用
# 「若如此做」——用户 Q1 裁定取本地素材，二者**实质同义**，差异登记在账本提案里）：
#
#     清忠：出牌阶段开始时，你可以摸两张牌，然后本阶段结束时，你与一名全场手牌数最少的
#           角色（除你以外）交换手牌。
#
# 读法（票面 §1；逐条都有用户裁定或账本行）：
#
# - **Q1 = 除你以外**：池恒排除鲁芝本人（不是"含自己但选自己无事发生"）。
# - **Q3 = 交换前现算**：「手牌数最少」在**交换效果生效的那一刻**读手牌数，不是钩子命中
#   压帧时记录；池函数因此只在 ``effect`` 里调用，不做任何快照。
# - **Q4 = 并列自选**：并列最少者全列、由鲁芝自选（一手依据 = 《规则集》技能要素条
#   「合法目标数超过额定目标数，则由其自行从合法的目标中选择额定数量的目标」，
#   ``.scratch/m1-engine-skeleton/research/raw/rule_element.txt:69``；同一条也是【好施】的
#   并列自选依据）。**池里只有一名 ⇒ 不问**（与【好施】同一姿态：唯一 = 直提、不发空询问）。
# - **Q8 = 一帧内完成**：选人与交换都在 ``PHASE_PLAY_END`` 的那一帧里，预发动期间不产生
#   任何事件帧 ⇒ 「选定后、交换前目标阵亡」这个窗口**不存在**，故没有重算 / 重选分支。
#
# 形状（`shapes.md` §2「帧外时机钩子 + 手写主体」两段拼装）：
#
# 1. ``PHASE_PLAY_START``：零步流水线（问「是否发动」）→ ``draw_for_hand(2)``，并落
#    :data:`~sgs.skills.catalog._QINGZHONG_PENDING`（本出牌阶段已发动、阶段末要交换）。
#    该位并入 ``_PHASE_STATE_MASK`` ⇒ 每个出牌阶段起点自动复位（额外出牌阶段各算一次）。
# 2. ``PHASE_PLAY_END``：``forced=True`` 的零步流水线（牌面第二段没有「可以」）→ 现算池 →
#    （并列才问）→ :meth:`~sgs.engine.Engine.exchange_hands`。交换整段交给通用原语
#    （bingshi-shi-lusu 票 04）：两段各派发一次 ``MOVE_AFTER``，记录流只留一条
#    ``hand_swap``（只有座位与张数，第三方看不到换到的牌面）。
# ---------------------------------------------------------------------------

LUZHI = "lu_zhi"
"""鲁芝的武将 id（数据表 ``heroes.sp8.json``）。"""

QINGZHONG = hero_skill_id(LUZHI, "qingzhong")
"""鲁芝【清忠】的全限定技能 id。"""

QINGZHONG_DRAW = 2
"""【清忠】「摸两张牌」的张数（定值）。"""

_REQUIREMENT_QINGZHONG = (
    "出牌阶段开始时，你可以摸两张牌，然后本阶段结束时，"
    "你与一名全场手牌数最少的角色（除你以外）交换手牌。"
)
"""【清忠】的牌面逐字（本地素材；``requirement`` 槽位）。"""

_QINGZHONG_DRAWN = "qingzhong_drawn"
"""帧私有：本次发动的摸牌段已经跑过（挂起续跑不重摸）。"""

_QINGZHONG_TARGET = "qingzhong_target"
"""帧私有：选定的交换对象（并列时问过一次之后定格，续跑不重问）。"""

_QINGZHONG_SWAPPED = "qingzhong_swapped"
"""帧私有：交换已经收尾（重入不再进 ``exchange_hands``）。"""

_QINGZHONG_ANNOUNCED = "qingzhong_announced"
"""帧私有：交换那一刻的演出（墨字 + 语音）已经公告过（挂起续跑不重飘）。

公告点 = **交换真的发生那一刻**（用户 2026-12-13 窗口裁定：「阶段结束时清忠交换手牌时，
也要有墨字+语音演出」），不是"是否发动"那一次。它只写帧外缓冲
（``Engine.skill_activations`` ⇒ ``ink=True``），不进记录流、不消耗随机数。"""

_QINGZHONG_STEP_WORDING = {
    "seat": "与一名全场手牌数最少的角色（除你以外）交换手牌",
}


def _qingzhong_instance_key(state: GameState, seat: int) -> str | None:
    """``(seat, 清忠)`` 的实例键（没有实例 ⇒ ``None``；失效**也算**有实例）。"""
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == QINGZHONG:
            return instance_key(instance)
    return None


def _qingzhong_pending(state: GameState, seat: int) -> bool:
    """本出牌阶段发动过【清忠】吗（读 :data:`~sgs.skills.catalog._QINGZHONG_PENDING`）。"""
    key = _qingzhong_instance_key(state, seat)
    if key is None:
        return False
    return bool(int(state.skill_state.get(key, 0)) & _QINGZHONG_PENDING)


def _mark_qingzhong_pending(state: GameState, seat: int, *, pending: bool) -> None:
    """置 / 清"本阶段已发动、阶段末要交换"位（实例不在 ⇒ 零动作；值归零时删键）。"""
    key = _qingzhong_instance_key(state, seat)
    if key is None:
        return
    flags = int(state.skill_state.get(key, 0))
    value = (flags | _QINGZHONG_PENDING) if pending else (flags & ~_QINGZHONG_PENDING)
    if value:
        state.skill_state[key] = value
    else:
        state.skill_state.pop(key, None)


def qingzhong_fewest_others(state: GameState, owner: int) -> tuple[int, ...]:
    """「除你以外全场手牌数最少」的**候选集**（并列时给全部并列者；池空 = 没有别的活人）。

    不含自己（Q1 的「除你以外」）、不含死者；并列由鲁芝在候选里自选（Q4；一手依据见节首）。
    池空 = 场上没有其他存活角色 ⇒ 调用方按"这一段整体不出现"处理（不发没有候选的询问）。
    """
    others = [
        player for player in state.players if player.alive and player.seat != owner
    ]
    if not others:
        return ()
    fewest = min(len(player.hand) for player in others)
    return tuple(player.seat for player in others if len(player.hand) == fewest)


def _qingzhong_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**自己的**出牌阶段开始（本时机对每个存活座位各派发一次）。

    帧 ``source`` = 当前回合角色（``_dispatch_phase_body`` 的 ``actor=_TURN_SEAT``）⇒
    「这是我的出牌阶段」= ``source == 持有者``（与【图射】/【毅烈】同一条自校）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    return frame.data.get("source") == int(owner)


def _qingzhong_swap_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**自己的**出牌阶段结束 ∧ 本阶段发动过（待交换位为真）。

    牌面第二段没有「可以」⇒ 这一问**不问**是否发动（``forced=True``）；两个判据都可从
    ``state`` / 帧上纯函数地算出，故条件里不落任何写操作。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != int(owner):
        return False
    return _qingzhong_pending(host.state, int(owner))


def _qingzhong_draw(host: Any, frame: Frame) -> Control:
    """效果：摸两张牌，并落"阶段末要交换"位。

    **先落位、再摸牌**：``draw_for_hand`` 会内联派发「获得牌后」并可能挂起
    （挂起续跑会重跑本函数）⇒ 位必须在摸牌之前落，游标 :data:`_QINGZHONG_DRAWN` 同时挡住
    第二次摸牌。两堆皆空 ⇒ 既有短摸口径**平局**，不再往下结算。
    """
    owner = int(frame.data["skill_owner"])
    if frame.data.get(_QINGZHONG_DRAWN):
        return None
    frame.data[_QINGZHONG_DRAWN] = True
    _mark_qingzhong_pending(host.state, owner, pending=True)
    if host.draw_for_hand(frame, owner, QINGZHONG_DRAW) == "stay":
        return "stay"
    return None


def _qingzhong_swap(host: Any, frame: Frame) -> Control:
    """效果：现算池 →（并列才问）→ **强制**与选中者交换手牌（Q3 / Q4 / Q8）。

    - 池**只在这一次效果生效时**算一次（Q3）：算完到交换之间不压帧、不派发任何事件
      ⇒ 池不可能在途中变形（Q8），故没有"重算 / 退回重选"分支。
    - 只有一名候选 ⇒ **不问**，直接交换（与【好施】"唯一 = 直提"同一姿态）。
    - 交换整段交给 :meth:`~sgs.engine.Engine.exchange_hands`：它自己按段推进并扛挂起续跑，
      故本函数在续跑时**照常再调一次**（帧私有目标已定格，不会重问）。
    """
    state = host.state
    owner = int(frame.data["skill_owner"])
    target = frame.data.get(_QINGZHONG_TARGET)
    if target is None:
        pool = qingzhong_fewest_others(state, owner)
        if not pool:
            # 没有别的存活角色 ⇒ 这一段整体不发生（零副作用）。
            _mark_qingzhong_pending(state, owner, pending=False)
            return None
        if len(pool) == 1:
            target = pool[0]
        else:
            answer = host.ask_option(
                frame,
                owner,
                Timing.PHASE_PLAY_END,
                # 询问位置就地给（与【好施】的 ``hero.lu_su_mobile.haoshi.seat`` 同姿态）：
                # 冒号后的 ``seat`` 正是 ``step_requirements`` 的键 ⇒ 逐步文案读得到。
                skill_id=f"{QINGZHONG}:seat",
                options=tuple(f"seat:{seat}" for seat in pool),
                optional=False,
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                # 取消 ⇒ 这一段不发生（不交换、不写目标）。
                return None
            target = int(answer.choice.split(":", 1)[1])
        frame.data[_QINGZHONG_TARGET] = int(target)
    if frame.data.get(_QINGZHONG_SWAPPED):
        return None
    if not frame.data.get(_QINGZHONG_ANNOUNCED):
        # 演出：交换**真的发生**那一刻飘一次墨字 + 语音。游标先落 ⇒ 挂起续跑（交换两段各派发
        # 一次 ``MOVE_AFTER``、可能内联提问）不重飘；池空 / 没交换到的那条出口在上面就返回了，
        # 故不会"没换也飘"。引擎之外的最小宿主没有这条入口 ⇒ 用 ``getattr`` 兜底。
        frame.data[_QINGZHONG_ANNOUNCED] = True
        announce = getattr(host, "announce_skill", None)
        if announce is not None:
            announce(owner, QINGZHONG)
    control = host.exchange_hands(frame, owner, int(target), actor=owner)
    if control == "stay":
        return "stay"
    frame.data[_QINGZHONG_SWAPPED] = True
    _mark_qingzhong_pending(state, owner, pending=False)
    return None


QINGZHONG_DRAW_FLOW = SkillFlow(
    name="qingzhong_draw", steps=(), effect=zero_step_effect(_qingzhong_draw)
)
"""【清忠】第 1 段：零步流水线（只问「是否发动」）→ 摸两张 + 落待交换位。"""

QINGZHONG_SWAP_FLOW = SkillFlow(
    name="qingzhong_swap", steps=(), effect=zero_step_effect(_qingzhong_swap)
)
"""【清忠】第 2 段：零步、强制（不问）→ 现算池 →（并列才问）→ 交换手牌。"""

_QINGZHONG_DEF = SkillDef(
    skill_id=QINGZHONG,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.PHASE_PLAY_START,
            condition=_qingzhong_condition,
            flow=QINGZHONG_DRAW_FLOW,
        ),
        Hook(
            Timing.PHASE_PLAY_END,
            condition=_qingzhong_swap_condition,
            flow=QINGZHONG_SWAP_FLOW,
            forced=True,
        ),
    ),
    requirement=_REQUIREMENT_QINGZHONG,
    step_requirements=_QINGZHONG_STEP_WORDING,
)
"""鲁芝【清忠】的完整声明（两个帧外时机钩子 + 两段零步流水线）。"""

LUZHI_SKILL_DEFS: tuple[SkillDef, ...] = (_QINGZHONG_DEF,)
"""鲁芝的技能定义：只装**非 A 族**那一条（【卫境】由 ``ACTIVE_SKILLS`` 派生，见模块头）。"""


def luzhi_skill_definitions() -> tuple[SkillDef, ...]:
    """SP武将组8 的技能定义（由 :data:`sgs.skills.CATALOG` 末尾并入）。"""
    return LUZHI_SKILL_DEFS

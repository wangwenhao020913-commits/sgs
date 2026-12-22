r"""谋攻篇-能包·谋诸葛瑾【缓释】【弘援】【明哲】（zhugejin-sp-mou 票 02）
+ 谋公孙瓒【义从】【趫猛】（mou-gongsunzan 票 01）。

数据面住 ``heroes.mou_gong_neng.json``（``pack_id = mou_gong_neng``，本票新建的包）。
牌面权威 = 用户素材 ``/mnt/d/SGS_HEROS/谋攻篇-能包/谋诸葛瑾/技能.txt``（2026-12-06 现读）：

    缓释
    　当一名角色的判定牌生效前，你观看牌堆顶的一张牌，然后你可以用此牌/手牌中的其中一张牌替换之。

    弘援
    　蓄力技，（1/3）
    　①当你一次性获得至少两张牌时，你可以消耗1点“蓄力”点令至多两名角色各摸一张牌。
    　②当一名其他角色一次性失去至少两张牌时，你可以消耗1点“蓄力”点令其摸两张牌。

    明哲
    　锁定技，每轮限两次。当你于回合外失去牌时，你选择一名角色，然后
      ①若其有“蓄力”技，令其获得1点“蓄力”点。
    　②若你失去的牌中有非基本牌，则其摸一张牌。

三条技能的落地面（逐条口径见各技能上方注释）：

- **缓释** = 改判窗口的能力位（``rejudge_capable`` + ``rejudge_sources=(DECK_TOP,)`` +
  ``rejudge_original_to=HAND`` + ``rejudge_original_to_deck_top=DISCARD``）。与 SP 版的差别只有
  "谁挑牌 / 候选从哪来"：本版是**持有者自己挑**、候选多一张**观看的牌堆顶**；原判定牌的去向
  按用户 2026-12-06 的裁定**按来源分档**（手牌 ⇒ 进手牌，牌堆顶 ⇒ 进弃牌堆）。
  **不挂钩子**（钩子会抢到窗口前面，违反规则 §11.3 L1264–L1266）；剧本见票 02 §3。
- **弘援** = 两条 ``MOVE_AFTER`` 钩子 + 各自的确认步（``forced=True``：引擎不合成"是否发动"
  面，两条子句各问一次 = **两次发动**）。用户 2026-12-06 的**最终裁定**：一张牌从别人的手牌
  进诸葛瑾的手牌是**一个事件、不分先后**，故两条询问按**技能文本顺序**派发——**先 ① 再 ②**；
  且**每一条在轮到自己时重新查池**：① 花掉最后 1 点后，② 轮到时已付不起 ⇒ **直接跳过、不发
  询问**（不是弹出一个点了必被拒的面）。
- **明哲** = 锁定技 + ``Hook(MOVE_AFTER, forced=True)`` + 每轮限两次 + **必选**一名角色
  （含自己）；①② **并列**（用户 Q8：哪一条满足就生效哪一条，可以同时满足同时生效）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import (
    Category,
    ChargeDecl,
    Identity,
    SkillType,
    card_category,
    hero_skill_id,
)
from sgs.effects import (
    CandidateScope,
    CarrierKind,
    Modifier,
    ModifierContext,
    ModifierPoint,
    behavior_for,
    damage_amount,
    is_slash,
)
from sgs.resolution import Control, Frame, Tag, add_tag, has_tag
from sgs.state import (
    FrameKind,
    GameState,
    MoveReason,
    NamedCardRequest,
    Pass,
    RejudgeSource,
    SelectionSpec,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
    MATCH_SUBJECT_KEY,
    BadgeKind,
    Hook,
    RejudgeOriginal,
    SkillDef,
    charge_capability,
    hero_card_zone_key,
    instance_key,
    mark_round_skill_used,
    resolve_instances,
    round_skill_uses,
)
# 界【趫猛】的**前半句判据**（"我用【杀】对一名角色造成伤害后"）与谋版逐字同形，复用同一份
# 判据而不是另写一遍：来源是我 ∧ 渠道牌是【杀】族 ∧ 受伤者是别人（P3）。私有名跨模块 import
# 是刻意的——两版行为必须同进退，抄一份就会各改各的。
from .damage_after import _slash_damage_target
from .awakening import awakening_skill_verdict
from .beishui import BEISHUI_SUFFIX, beishui_id, beishui_options, run_beishui
from .flow import PickCards, PickOption, PickSeats, SkillFlow
from .move_after import gained_cards, gains_card, loses_card, lost_cards, move_event
from .negation import mark_targets_ineffective
from .virtual import single_conversion, source_available

__all__ = [
    "BEIFA_EFFECT",
    "BEIFA_MARK",
    "BEIFA_MARK_DEF",
    "MOU_JIANGWEI",
    "MOU_JIANGWEI_ZHIJI",
    "ZHIJI_FLOW",
    "mou_jiangwei_skill_definitions",
    "HUANSHI",
    "HONGYUAN",
    "MINGZHE",
    "MOU_GONG_NENG_SKILL_DEFS",
    "MOU_GONGSUNZAN",
    "MOU_ZHUGEXIN",
    "QIAOMENG",
    "YICONG",
    "mou_gong_neng_skill_definitions",
    "DENGFENG_BEISHUI",
    "DENGFENG_OPTIONS",
    "DENGFENG_SLASH",
    "DENGFENG_STRIP",
    "MOU_DENGFENG",
    "MOU_DENGFENG_FLOW",
    "MOU_TUXI",
    "MOU_TUXI_FLOW",
    "MOU_ZHANGLIAO",
    "mou_zhangliao_skill_definitions",
    "MOU_GUANYU",
    "MOU_WUSHENG",
    "MOU_YIJUE",
    "mou_guanyu_skill_definitions",
    "yijue_recorded_seats",
]

MOU_ZHUGEXIN = "mou_zhugejin"
"""武将 id（数据面 = ``heroes.mou_gong_neng.json`` 的唯一条目）。"""

HUANSHI = hero_skill_id(MOU_ZHUGEXIN, "huanshi")
"""【缓释】（能力位；DECK_TOP 候选源 + HAND 替换档）。"""

HONGYUAN = hero_skill_id(MOU_ZHUGEXIN, "hongyuan")
"""【弘援】（蓄力技 1/3；两条 MOVE_AFTER 钩子）。"""

MINGZHE = hero_skill_id(MOU_ZHUGEXIN, "mingzhe")
"""【明哲】（锁定技，每轮限两次）。"""

# ---------------------------------------------------------------- 缓释 -----

# 逐步文案（键 = 询问 `skill_id` 冒号后那段；`SELECT_CARDS` 无冒号 ⇒ 键固定为 "card"）。
_HUANSHI_STEP_REQUIREMENTS = {
    "card": "观看牌堆顶的一张牌，然后选择其中一张作为新的判定牌（也可以放弃）。",
}

_HUANSHI_DEF = SkillDef(
    skill_id=HUANSHI,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    rejudge_capable=True,
    # 「此牌/手牌中的其中一张」⇒ 两只**手牌**；不含装备区（readings.md §3）。
    rejudge_zones=(Zone.HAND,),
    # 「你观看牌堆顶的一张牌，然后…用此牌」⇒ 候选 = 观看的那张 + 手牌。
    rejudge_sources=(RejudgeSource.DECK_TOP,),
    # 用户 2026-12-06 的裁定：**两种来源的去向不同**——用手牌替换 ⇒ 原判定牌进**自己手牌**
    # （与【鬼道】的「替换」相同）；用观看的**牌堆顶**那张替换 ⇒ 原判定牌进**弃牌堆**。
    rejudge_original_to=RejudgeOriginal.HAND,
    rejudge_original_to_deck_top=RejudgeOriginal.DISCARD,
    requirement=(
        "当一名角色的判定牌生效前，你观看牌堆顶的一张牌，"
        "然后你可以用此牌/手牌中的其中一张牌替换之。"
    ),
    step_requirements=_HUANSHI_STEP_REQUIREMENTS,
)
"""【缓释】：改判窗口的 SELF + DECK_TOP 档（窗口一问，见票 02 §3.1）。"""


# ---------------------------------------------------------------- 弘援 -----

_HONGYUAN_CONFIRM = "activate"
"""两条子句各自的确认步里那个唯一选项的取值（单选项 + Pass = 提交 / 放弃）。"""

_HONGYUAN_LOSS_PAID = "hongyuan_loss_paid"
_HONGYUAN_LOSS_ANNOUNCED = "hongyuan_loss_announced"
"""帧私有：② 的 1 点已经付掉（挂起续跑不重复花）。"""

_HONGYUAN_LOSS_DRAWN = "hongyuan_loss_drawn"
"""帧私有：② 的摸两张已经结算（重入不重摸）。"""

_HONGYUAN_GAIN_PAID = "hongyuan_gain_paid"
_HONGYUAN_GAIN_ANNOUNCED = "hongyuan_gain_announced"
"""帧私有：① 的 1 点已经付掉。"""

_HONGYUAN_GAIN_DRAWN = "hongyuan_gain_drawn"
"""帧私有：① 里已经摸过的座位（逐座摸牌逐个走，重入不重摸）。"""



_HONGYUAN_CHARGE = ChargeDecl(x=1, y=3, cost=1)
"""蓄力技（1/3）：初值 1 点、为座位上限贡献 3 点、每条子句消耗 1 点（数据侧逐值对账）。"""


def _hongyuan_cost() -> int:
    """本技能一次消耗几点（声明的唯一定义 = :data:`_HONGYUAN_CHARGE`）。"""
    return _HONGYUAN_CHARGE.cost


def _hongyuan_pool_ok(host: Any, owner: int) -> bool:
    """付得起吗：池 ≥ 本技能声明的消耗（付不起 ⇒ 连确认步都不发）。"""
    pool = host.charge_pool(owner)
    return pool is not None and pool.can_pay(_hongyuan_cost())


def _hongyuan_loss_subjects(host: Any, frame: Frame) -> tuple[int, ...]:
    """② 「当一名**其他**角色一次性失去至少两张牌时」的**触发主体**（角色 ``uid``，票 06）。

    用户 2026-12-13 第 2 条：一次失去事件可能有**多个**角色，引擎要能全部知道、逐个触发。
    主体 = 这条操作里**按规则判据**失去 ≥ 2 张、且不是持有者本人的角色。

    - 判据 = :class:`~sgs.skills.CharacterDelta` 的 ``judged_lost``（票 04 的"操作末态"：
      手牌 / 装备真正离开才算；判定区 / 武将牌上的区离开只进事实、不算失去）；
    - 「一次性」= **同一条操作**里（跨区的一手牌 + 一装备也算一次）；
    - 已阵亡者不再发动（死亡时技能窗口只放开死者**自己的**死亡时技能）；
    - 付得起蓄力点才产出主体（与 :func:`_hongyuan_confirm_options` 同一条池判据）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return ()
    owner = int(owner)
    if not host.state.player(owner).alive:
        return ()
    move = move_event(frame)
    if move is None:
        return ()
    if not _hongyuan_pool_ok(host, owner):
        return ()
    owner_uid = host.state.uid_of(owner)
    operation = getattr(move, "operation", None)
    if operation is None or not operation.facts:
        # **兼容**：手工构造的载荷（旧形状 / 测试探针）没有按角色的定格，只有首条兼容
        # 字段。按操作里的步骤（或那一条移动）现算判据失去——与 ``lost_cards`` 同一条
        # 口径，不是第二条规则。
        seats = (
            {
                int(step.from_zone.seat)
                for step in operation.moves
                if step.from_zone.seat is not None
            }
            if operation is not None
            else (
                {int(move.from_zone.seat)}
                if move.from_zone.seat is not None
                else set()
            )
        )
        victims = []
        for seat in sorted(seats):
            if seat == owner or not host.state.player(seat).alive:
                continue
            if len(lost_cards(move, seat)) < 2:
                continue
            victims.append(host.state.uid_of(seat))
        return tuple(victims)
    victims: list[int] = []
    for delta in operation.facts:
        if int(delta.uid) == owner_uid:
            continue
        if len(delta.judged_lost) < 2:
            continue
        seat = host.state.seat_of(int(delta.uid))
        if seat is None or not host.state.player(seat).alive:
            continue
        victims.append(int(delta.uid))
    return tuple(victims)


def _hongyuan_loss_condition(host: Any, frame: Frame) -> bool:
    """② 的"有没有触发实例"闸门（与 :func:`_hongyuan_loss_subjects` 同一条判据）。

    条件与主体分开声明：条件回答"这一次有没有至少一个失去 ≥2 张的其他角色"（钩子级别的
    收集闸门，与既有的"条件不成立就别打扰玩家"同一条纪律），主体回答"具体是哪几个角色"。
    """
    return bool(_hongyuan_loss_subjects(host, frame))


def _hongyuan_gain_condition(host: Any, frame: Frame) -> bool:
    """① 「当**你**一次性获得至少两张牌时」：一条操作里进入持有者手牌 ≥2 张。

    ``gains_card`` 是获得的唯一判据（来源不限：摸牌也算，票 24 的 Q1）；票 04 起按**整条
    操作**数张数（``gained_cards``）——获得的那一步不在首条时不再漏。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    # 同 :func:`_hongyuan_loss_condition`：死者的钩子不问、不发动。
    if not host.state.player(int(owner)).alive:
        return False
    move = move_event(frame)
    if move is None:
        return False
    if len(gained_cards(move, int(owner))) < 2:
        return False
    return _hongyuan_pool_ok(host, int(owner))


def _hongyuan_confirm_options(
    state: GameState, frame: Frame, owner: int, answers: Any
) -> tuple[str, ...]:
    """确认步的选项：**轮到自己时才查池**——付不起 ⇒ 空闭集 ⇒ 整步取消、不发询问。

    这正是用户 2026-12-06 的口径：一次移动同时满足 ①② 时按 ② → ① 各问一次；若 ② 花掉了
    最后 1 点，那么 ① 轮到时"没有足够的蓄力点可以直接无法发动、直接跳过"。
    空闭集在 :func:`~sgs.skills.flow._flow_step_option` 里走"与空池同一条纪律：不发询问、
    整条流水线取消（零副作用）"。
    """
    del frame, answers
    pool = charge_capability(state, owner)
    if pool is None or not pool.can_pay(_hongyuan_cost()):
        return ()
    return (_HONGYUAN_CONFIRM,)


def _announce_hongyuan(host: Any, owner: int) -> None:
    """可见效果真的发生 ⇒ 记一次技能公告（墨字 / 语音）；测试替身没有入口时静默跳过。"""
    announce = getattr(host, "announce_skill", None)
    if announce is not None:
        announce(owner, HONGYUAN)


def _hongyuan_loss_effect(host: Any, frame: Frame, answers: Any) -> Control:
    """提交点：② 先付 1 点，再令**这一次的失去者**摸**两张**（固定 2 张，无选项步）。

    失去者读 :data:`~sgs.skills.catalog.MATCH_SUBJECT_KEY`（票 06 的主体；手工构造的载荷
    没有主体时退回"首条移动的来源座位"）。同一条操作里**两个**失去者各触发一次 ⇒ 支付与
    摸牌的帧私有位都**按主体**记（``<位>:<uid>``），两条各付各的点、各摸各的人。
    """
    del answers
    owner = int(frame.data["skill_owner"])
    subject = frame.data.get(MATCH_SUBJECT_KEY)
    if subject is None:
        # 兼容：手工构造的事件（无 facts / 无主体）按旧读法挑唯一的失去者。
        move = move_event(frame)
        if move is None or move.from_zone.seat is None:
            return None
        victim = int(host.state.uid_of(int(move.from_zone.seat)))
    else:
        victim = int(subject)
    seat = host.state.seat_of(victim)
    if seat is None:
        return None
    paid_key = f"{_HONGYUAN_LOSS_PAID}:{victim}"
    announced_key = f"{_HONGYUAN_LOSS_ANNOUNCED}:{victim}"
    drawn_key = f"{_HONGYUAN_LOSS_DRAWN}:{victim}"
    if not frame.data.get(paid_key):
        frame.data[paid_key] = True
        paid = host.spend_charge(frame, owner, _hongyuan_cost())
        if paid == "stay":
            return "stay"
        if not paid:
            return None
    if not frame.data.get(announced_key):
        frame.data[announced_key] = True
        _announce_hongyuan(host, owner)
    if frame.data.get(drawn_key):
        return None
    if not host.state.player(seat).alive:
        frame.data[drawn_key] = True
        return None
    result = host.draw_for_hand(frame, seat, 2)
    if result == "stay":
        return "stay"
    frame.data[drawn_key] = True
    return None


def _hongyuan_gain_pool(
    state: GameState, frame: Frame, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """① 「至多两名**角色**」的池：全部存活角色，**含自己**（用户 Q4：牌面无「其他」）。"""
    del frame, owner
    return tuple(
        player.seat
        for player in state.players
        if player.alive and player.seat not in chosen
    )


def _hongyuan_gain_effect(host: Any, frame: Frame, answers: Any) -> Control:
    """提交点：① 先付 1 点，再令被选的至多两名角色**各摸一张**（逐座、座位序）。

    逐座摸牌会内联派发钩子并挂起 ⇒ **先落游标再摸**（重入既不重摸也不漏摸）；已选角色
    在途中阵亡 ⇒ 跳过（G9 / G11），仍算付过点。
    """
    owner = int(frame.data["skill_owner"])
    if not frame.data.get(_HONGYUAN_GAIN_PAID):
        frame.data[_HONGYUAN_GAIN_PAID] = True
        paid = host.spend_charge(frame, owner, _hongyuan_cost())
        if paid == "stay":
            return "stay"
        if not paid:
            return None
    if not frame.data.get(_HONGYUAN_GAIN_ANNOUNCED):
        frame.data[_HONGYUAN_GAIN_ANNOUNCED] = True
        _announce_hongyuan(host, owner)
    drawn: list[int] = frame.data.setdefault(_HONGYUAN_GAIN_DRAWN, [])
    for raw in tuple(answers["seat"]):
        seat = int(raw)
        if seat in drawn:
            continue
        drawn.append(seat)
        if not host.state.player(seat).alive:
            continue
        if host.draw_for_hand(frame, seat, 1) == "stay":
            return "stay"
    return None


_HONGYUAN_LOSS_FLOW = SkillFlow(
    name="loss_hongyuan",  # `_activation_belongs` 认 `<前缀>_<短 id>` 的形状
    steps=(
        # 确认步（单选项 + Pass = 提交 / 放弃）：题目由 `step_requirements["activate_loss"]` 给。
        PickOption(_hongyuan_confirm_options, optional=True, key="activate_loss"),
    ),
    effect=_hongyuan_loss_effect,
)
"""② 的流水线：只问"是否发动②"，答提交即付 1 点、摸两张。"""

_HONGYUAN_GAIN_FLOW = SkillFlow(
    name="gain_hongyuan",
    steps=(
        PickOption(_hongyuan_confirm_options, optional=True, key="activate_gain"),
        # 「至多两名角色」：1–2 名、可少选（第一问不可空选；满员后不再问）。
        PickSeats(lo=1, hi=2, pool=_hongyuan_gain_pool, optional=True, key="seat"),
    ),
    effect=_hongyuan_gain_effect,
)
"""① 的流水线：问"是否发动①" → 选 1–2 名角色 → 付 1 点、各摸一张。"""

_HONGYUAN_DEF = SkillDef(
    skill_id=HONGYUAN,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    charge=_HONGYUAN_CHARGE,
    hooks=(
        # ① 声明在 ② **前面**：同一次移动两条都成立时（牌从别人手里进诸葛瑾手里），
        # 用户 2026-12-06 的**最终裁定**是"一个事件、不分先后 ⇒ 按技能文本顺序先①再②"
        # （两次发动）。① 花完最后一点后，② 的确认步会因付不起而**整步取消**。
        Hook(
            Timing.MOVE_AFTER,
            flow=_HONGYUAN_GAIN_FLOW,
            condition=_hongyuan_gain_condition,
            forced=True,
        ),
        Hook(
            Timing.MOVE_AFTER,
            flow=_HONGYUAN_LOSS_FLOW,
            # 票 06：条件 = "有没有触发实例"，主体 = "具体是哪几个角色"（每个各触发一次）。
            condition=_hongyuan_loss_condition,
            subjects=_hongyuan_loss_subjects,
            forced=True,
        ),
    ),
    requirement="蓄力技（1/3）。①一次性获得至少两张牌时，可消耗1点“蓄力”令至多两名角色各摸一张牌；②一名其他角色一次性失去至少两张牌时，可消耗1点“蓄力”令其摸两张牌。",
    step_requirements={
        "activate_loss": "是否发动【弘援】②？（消耗1点“蓄力”点，令失去牌的角色摸两张牌）",
        "activate_gain": "是否发动【弘援】①？（消耗1点“蓄力”点，令至多两名角色各摸一张牌）",
        "seat": "选择至多两名角色，各摸一张牌",
    },
)
"""【弘援】：蓄力技（1/3）的两条子句，各一条 ``MOVE_AFTER`` 钩子 + 一个确认步。

同一次移动两条都成立时，派发环按声明序（① → ② = 技能文本顺序）逐个问——每个确认步各自
花 1 点蓄力，等价于两次独立的发动；轮到自己时才查池，付不起的**整步不出现**。
"""


# ---------------------------------------------------------------- 明哲 -----

_MINGZHE_SELECTED = "mingzhe_selected"
"""帧私有：本轮已用次数 / ①② 已经结算过（重入不重复记、不重复摸）。"""

_MINGZHE_DRAWN = "mingzhe_drawn"
"""帧私有：② 的摸一张已经结算。"""


def _mingzhe_pool(
    state: GameState, frame: Frame, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """「选择一名角色」的池：**全部存活角色，含自己**（默认读法（二）① + 用户 Q8）。"""
    del frame, owner, chosen
    return tuple(player.seat for player in state.players if player.alive)


def _mingzhe_condition(host: Any, frame: Frame) -> bool:
    """「当你于回合外失去牌时」∧ 本轮未满两次。

    失去判据 = :func:`loses_card`（2026-12-08 专有规则：牌**真正离开**其手牌 / 装备区才算，
    上装备 / 使用装备牌不算）；「回合外」= 这次失去牌不
    发生在自己的回合里；每轮上限 = ``round_skill_uses < 2``（复位点 = 轮次 +1，额外回合
    不刷新）。条件是锁定技**不问**"是否发动"的那一半，故这里不判代价。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    # 已阵亡者不再发动（同弘援的两条：死者不派发、也不问死者）。
    if not host.state.player(int(owner)).alive:
        return False
    move = move_event(frame)
    if move is None or not loses_card(move, int(owner)):
        return False
    state = host.state
    if state.turn_seat == int(owner):
        return False
    return round_skill_uses(state, int(owner), MINGZHE) < 2


def _announce_mingzhe(host: Any, owner: int) -> None:
    announce = getattr(host, "announce_skill", None)
    if announce is not None:
        announce(owner, MINGZHE)


def _mingzhe_has_non_basic(state: GameState, frame: Frame, owner: int) -> bool:
    """「你失去的牌中有**非基本牌**」：**这条操作里失去的**牌按数据层类别判（基本 / 锦囊 / 装备）。

    票 04 起读整条操作失去的牌（:func:`lost_cards`），不是首条移动的 ``cards``——跨区一次
    失去（手牌 + 装备）里非基本牌可能不在首条。
    """
    move = move_event(frame)
    if move is None:
        return False
    return any(
        card_category(state.pack_id, state.card(int(card.card_id)).type)
        is not Category.BASIC
        for card in lost_cards(move, owner)
    )


def _mingzhe_effect(host: Any, frame: Frame, answers: Any) -> Control:
    """提交点：①② **并列、各自判**（用户 Q8）——① 授 1 点蓄力（其有蓄力技时），② 摸一张
    （失去的牌里有非基本牌时）；两条可以同时生效。

    "本轮已用"在**效果开始**时落（先落再结算：摸牌会内联派发钩子并挂起，重入不能再记一次）。
    """
    owner = int(frame.data["skill_owner"])
    target = int(answers["seat"][0])
    state = host.state
    if not frame.data.get(_MINGZHE_SELECTED):
        frame.data[_MINGZHE_SELECTED] = True
        mark_round_skill_used(state, owner, MINGZHE)
    acted = False
    # ①「若其有“蓄力”技，令其获得1点“蓄力”点」——目录查询，上限处截断（gain 自带夹取）。
    if host.charge_pool(target) is not None:
        if host.gain_charge(frame, target, 1):
            acted = True
    # ②「若你失去的牌中有非基本牌，则其摸一张牌」——与 ① 并列，独立判。
    if not frame.data.get(_MINGZHE_DRAWN):
        if _mingzhe_has_non_basic(state, frame, owner):
            if not state.player(target).alive:
                frame.data[_MINGZHE_DRAWN] = True
            else:
                result = host.draw_for_hand(frame, target, 1)
                if result == "stay":
                    return "stay"
                frame.data[_MINGZHE_DRAWN] = True
                acted = True
    if acted:
        _announce_mingzhe(host, owner)
    return None


_MINGZHE_FLOW = SkillFlow(
    # 加 `mou_` 前缀：流水线 `name` 是**询问位置**的一半，必须全仓唯一（`run_flow` 按
    # `(flow.name, index)` 发问，见 `sgs.skills.flow.AskIdentity`）。D 族 SP 诸葛瑾
    # 【明哲】的零步流水线已经叫 `mingzhe`（`sgs.skills.move_after.MINGZHE_FLOW`，
    # zhugejin-sp-mou 票 01）：SP 版目前零步、撞不上，但本版**已经有座位步**，同名会让
    # 两者共用 `("mingzhe", 0)` 这个位置命名（票 22 的机械闸也要求名字唯一）。
    # 前缀口径同 `mou_rende`。
    name="mou_mingzhe",
    steps=(
        # 「你选择一名角色」：**必选**、恒有候选（自己至少活着）⇒ 不发空询问。
        PickSeats(lo=1, hi=1, pool=_mingzhe_pool, optional=False, key="seat"),
    ),
    effect=_mingzhe_effect,
)
"""【明哲】的流水线：锁定技不问"是否发动"，直接选一名角色 → ①② 各自判。"""

_MINGZHE_DEF = SkillDef(
    skill_id=MINGZHE,
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.MOVE_AFTER,
            flow=_MINGZHE_FLOW,
            condition=_mingzhe_condition,
            forced=True,
        ),
    ),
    requirement=(
        "锁定技，每轮限两次。当你于回合外失去牌时，你选择一名角色："
        "①若其有“蓄力”技，令其获得1点“蓄力”点；②若你失去的牌中有非基本牌，则其摸一张牌。"
    ),
    step_requirements={
        "seat": "选择一名角色（其有“蓄力”技则获得1点“蓄力”点；你失去的牌中有非基本牌则其摸一张牌）",
    },
)
"""【明哲】：锁定技 + ``MOVE_AFTER`` 强制钩子 + 必选一名角色 + ①② 并列。"""


# ---------------------------------------------------------------------------
# 谋攻篇-能包·谋公孙瓒（mou-gongsunzan 票 01）：【义从】①②③ 与【趫猛】
#
# 牌面（用户素材 `/mnt/d/SGS_HEROS/谋攻篇-能包/谋公孙瓒/技能.txt` 逐字；旁证 = 移动版
# BWiki 现行版，两条技能都逐字相同）：
#
#     义从
#       蓄力技，（2/4）
#       ①每轮开始时，你可以消耗任意点“蓄力”点并选择一项：1.直至本轮结束，你计算与其他
#         角色的距离-1（X为你消耗的“蓄力”点的数量），然后你将牌堆中的X张【杀】置于武将
#         牌上（X为你本次消耗的蓄力点数）；2.直至本轮结束，其他角色计算与你的距离+1，
#         然后你将牌堆中的X张【闪】置于武将牌上。
#       ②你以此法置于武将牌上的牌称为“扈”，且你至多拥有四张“扈”。
#       ③你可以将“扈”当做你的手牌使用或打出。
#
#     趫猛
#       当你使用【杀】对一名角色造成伤害后，若你拥有技能“义从”，你可以选择一项：
#       1.弃置其区域里的一张牌并摸一张牌；2.获得3点“蓄力”点。
#
# 用户 2026-12-07 签的口径（`.scratch/mou-gongsunzan/issues/01-mou-gongsunzan.md` §0）：
#
# - **P1 = 距离恒 -1**：牌面括注「（X为你消耗的“蓄力”点的数量）」是**测试版 `-X` 的残句**，
#   按用户裁定**删掉不看**；X 只决定置几张「扈」。故距离是**常数**、不是动态量 ⇒
#   ``DISTANCE`` 回调里一个字都不读 X；
# - **P2 = X ∈ [1, 蓄力点]**：置牌时按"至多四张"封顶（多出来的点只为距离花掉），封顶**不是**
#   消耗上限 ⇒ 「扈」满 4 张时照样能发动（只拿距离那半）；
# - **P3 = 趫猛不含自己**（沿用界【趫猛】的 ``_slash_damage_target``：来源是我 ∧ 渠道牌是
#   【杀】族 ∧ 受伤者是别人）；
# - **P4 = 其区域无牌时选项 1 不进候选**（收窄，不置灰）；
# - **P5 = 牌堆里没有该牌名 ⇒ 该张不发生**（不洗牌堆、不取弃牌堆、不判平局、不耗随机位；
#   与星甘宁【锦帆】③ 同一条口径）；
# - **P6 =「直至本轮结束」= 记 `round + 1` 的位段**：DISTANCE 回调只读"这一段是不是本轮"
#   （``_yicong_round_active``），**不需要清位**——轮次 +1 之后旧值自然对不上。额外回合不
#   推进轮次 ⇒ 效果延续到额外回合之后（账本 L1233）。
#
# 三条技能的落点：
#
# - **义从①** = ``ROUND_START`` 帧外钩子（样板 = 锋·于禁【定乱】）+ 手写两问（X 的「N 点」
#   闭集照抄势钟会【肆恣】，选项两档走 ``ask_option``）+ 逐张 ``place_named_card_from_deck``
#   （框架票 F1：牌名检索 + 落点在武将牌上）；
# - **义从②** = 放置封顶（数区里的牌），不是新形状；
# - **义从③** = **无代码**：``hand_equivalent_zone=True``（框架 = 星甘宁票 01）——「扈」当手牌
#   使用 / 打出、公开可见、前端武将块行 / 额外手牌区全都由这一个声明驱动；
# - **趫猛** = ``DAMAGE_AFTER_DEAL`` 钩子 + 手写"选择一项"（样板 = 界魏延移动版【狂骨】）+
#   选项 1 的选牌面（样板 = 界【趫猛】的 ``PickCards``：三区、他人手牌盲选）。
# ---------------------------------------------------------------------------

MOU_GONGSUNZAN = "mou_gongsunzan"
"""谋公孙瓒的武将 id（``heroes.mou_gong_neng.json`` 的条目）。"""

YICONG = hero_skill_id(MOU_GONGSUNZAN, "yicong")
"""【义从】的全限定技能 id（① 本轮距离 + 置「扈」；② 封顶；③ 手牌等价）。"""

QIAOMENG = hero_skill_id(MOU_GONGSUNZAN, "qiaomeng")
"""【趫猛】的全限定技能 id（造伤后二选一）。"""

_YC_CHARGE = ChargeDecl(x=2, y=4, cost=1)
"""蓄力技（2/4）：开局播种 2 点、为座位上限贡献 4 点、``cost=1`` 只作"付得起"的最小消耗。

「任意点」不由 ``ChargeDecl`` 表达（与势钟会【肆恣】同一条口径：``cost`` 是**最小**消耗，
不是固定消耗）；数据侧 ``heroes.mou_gong_neng.json`` 的 ``charge`` 三项与这里**逐值对账**。
"""

YC_MAX_HU = 4
"""「扈」的持有限额（② 的「你至多拥有四张“扈”」）。"""

_YC_ROUND_SHIFT = 119
_YC_ROUND_WIDTH = 10
"""位段：**本轮已发动**时记 ``round + 1``（0 = 本轮没发动）。

为什么从 **119** 起：``skill_state`` 的位段是全仓共用的一张表，102..117 已分给
锋·司马懿（102..115）/【回天】116 /【驭雳】② 117，下一段起点 = 118；118 留给选项位。
**不进** ``_PHASE_STATE_MASK`` / ``_TURN_USED``：它的作用域是**一个轮次**
（额外回合不推进轮次 ⇒ 位保留），既不是出牌阶段也不是回合。宽度 10 位写 ``round + 1``，
游戏最多 ``ROUND_LIMIT`` 轮，够用。

登记表 = `tests/test_hero_skill_state_bits.py` 的 ``_BITS``（不登记即红）。
"""

_YC_DEFENSE_BIT = 1 << 118
"""位 118：本轮选的是**第 2 项**（置位 = "其他角色计算与你的距离 +1"；清位 = 选 1）。

只有 :func:`_yicong_round_active` 为真时才有意义（同一个位段里"本轮没发动"用 0 表示）。
"""

_YC_AMOUNT_TEXT = "{} 点"
"""X 的显示文本模板（选项 id 与显示文本同一句，与【肆恣】的「N 点」同形）。"""

_YC_AMOUNT_SUFFIX = " 点"

_YC_ASK_AMOUNT = f"{YICONG}:amount"
"""手写询问位置：X「消耗几点蓄力点（1~N）」（逐步文案键 = ``amount``）。"""

_YC_ASK_CHOICE = f"{YICONG}:choice"
"""手写询问位置：① 的「选择一项」（逐步文案键 = ``choice``）。"""

_YC_ATTACK = "yicong:attack"
"""选项 1 的 id（"直至本轮结束，你计算与其他角色的距离 -1，然后置 X 张【杀】"）。"""

_YC_DEFENSE = "yicong:defense"
"""选项 2 的 id（"直至本轮结束，其他角色计算与你的距离 +1，然后置 X 张【闪】"）。"""

_YC_AMOUNT_KEY = "yicong_amount"
"""帧私有：这次选定的 X（重入不重问）。"""

_YC_CHOICE_KEY = "yicong_choice"
"""帧私有：这次选定的一项（重入不重问）。"""

_YC_PAID_KEY = "yicong_paid"
_YC_ACTIVATED_KEY = "yicong_activated"
"""帧私有：义从的距离/标记已落（spend_charge 可能压 CHARGE_SPENT 子帧挂起）。"""
"""帧私有：点数已付、位段已落（付点数与写位段之间没有挂起点，仍需标记挡住重入）。"""

_YC_TARGET_KEY = "yicong_target"
"""帧私有：这一趟要凑到的「扈」总数（首跑定格 = ``min(已有 + X, 4)``）。

**置几张不需要另记游标**：区里已有的张数就是进度（逐张放置、每张一次搬牌），重入时
``len(zone)`` 已经长过，循环从下一张接着走（与界陆逊【谦逊】"已经搬完就跳过"同一条重入手法）。
"""


def _yicong_key(state: GameState, seat: int) -> str | None:
    """``seat`` 的【义从】实例键；没有这条技能 ⇒ ``None``。

    用 ``include_suppressed=True`` 找键：**失效 ≠ 失去**（失效期间修饰器不生效，但位段要留着，
    恢复后接着读——与【迂难】/ 锋藏同一条口径）。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == YICONG:
            return instance_key(instance)
    return None


def _yicong_state(state: GameState, seat: int) -> int:
    """``seat`` 的【义从】位段（没有实例 ⇒ 0）。"""
    key = _yicong_key(state, seat)
    if key is None:
        return 0
    return int(state.skill_state.get(key, 0))


def _yicong_round_active(state: GameState, seat: int) -> bool:
    """本轮的【义从】① 是否已经发动过（位段 == ``round + 1``）。"""
    return (
        _yicong_state(state, seat) >> _YC_ROUND_SHIFT
    ) & ((1 << _YC_ROUND_WIDTH) - 1) == int(state.round) + 1


def _yicong_defense(state: GameState, seat: int) -> bool:
    """本轮选的是不是第 2 项（距离 +1 那一侧）。"""
    return bool(_yicong_state(state, seat) & _YC_DEFENSE_BIT)


def _yicong_activate(state: GameState, seat: int, *, defense: bool) -> None:
    """落「本轮」位段：``round + 1`` 记本轮 + 选项位（其余位不动）。

    **不在别处清位**：轮次 +1 之后 ``round + 1`` 自然对不上，旧值读出来就是"没发动"
    （P6）。这样"玩家这一轮放弃了"也不需要任何清位动作——放弃 = 位段还是上一轮的值。
    """
    key = _yicong_key(state, seat)
    if key is None:  # pragma: no cover - 条件已挡（实例在才会有候选）
        return
    round_mask = ((1 << _YC_ROUND_WIDTH) - 1) << _YC_ROUND_SHIFT
    value = int(state.skill_state.get(key, 0)) & ~round_mask & ~_YC_DEFENSE_BIT
    value |= ((int(state.round) + 1) << _YC_ROUND_SHIFT) & round_mask
    if defense:
        value |= _YC_DEFENSE_BIT
    state.skill_state[key] = value


def _yicong_zone(state: GameState, owner: int) -> tuple[int, ...]:
    """``owner`` 的【义从】放置区里的「扈」（区键 = ``owner:hero.mou_gongsunzan.yicong``）。"""
    return tuple(state.hero_zone(owner, hero_card_zone_key(owner, YICONG)))


def _slash_card_names(state: GameState) -> tuple[str, ...]:
    """牌堆检索用的**【杀】族牌名集合**：按行为表派生（普通 / 火 / 雷），不手抄牌名。

    与谋田豫【扬师】的 ``_yangshi_slash_names`` 同一判据（`tests/test_card_family_sites.py`）：
    「是不是【杀】」只读 :func:`sgs.effects.is_slash`，牌名取当前内容包的 ``CardRef.name``
    （取牌入口按显示名匹配）。**没有**提公用到共享模块：今天只有这两处 3 行同形代码，
    为它开一张框架票不划算（本票注释里点名，谁先加第三处谁提案）。
    """
    return tuple(
        dict.fromkeys(card.name for card in state.cards if is_slash(behavior_for(card)))
    )


def _dodge_card_names(state: GameState) -> tuple[str, ...]:
    """牌堆检索用的**【闪】牌名集合**（按牌的 ``type`` 派生，不写死"闪"这个字）。"""
    return tuple(
        dict.fromkeys(card.name for card in state.cards if str(card.type) == "dodge")
    )


def _yicong_pool_points(host: Any, owner: int) -> int:
    """这一问的 X 上限：``min(点数, 上限)``（种子 / 上限修正之后余额可能越界，夹一道）。"""
    pool = host.charge_pool(owner)
    if pool is None:
        return 0
    return max(0, min(int(pool.points), int(pool.cap)))


def _yicong_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**我**的每轮开始时 ∧ 我有【义从】实例 ∧ 付得起 1 点蓄力。

    「付不起就不问」（`edge-cases.md` G1）：0 点连"是否发动"都不发。**不判**「扈」是否已满
    （P2：满 4 张仍可发动——只拿距离那半），也不判"牌堆里还剩几张对应牌名"（P5：取不到就是
    该张不发生，不构成不可发动）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    if not host.state.player(owner).alive:
        return False
    return _yicong_pool_points(host, owner) >= _YC_CHARGE.cost


def _yicong_effect(host: Any, frame: Frame) -> Any:
    """①：问 X（「N 点」）→ 问一项 → 付点数 / 落本轮位段 → 逐张置「扈」。

    重入纪律（`edge-cases.md` G7）：

    - 两问的答案各自落**帧私有**（``ask_option`` 本身也按 ``(skill_id, actor)`` 帧内缓存，
      但仍先读自己的键：语义键与缓存键是两件事，读自己的那份不依赖引擎的内部记忆）；
    - 付点数与落位段之间**没有挂起点**，``_YC_PAID_KEY`` 只挡"整段重跑时再付一次"；
    - 逐张放置**不需要额外游标**：区里的张数就是进度（见 :data:`_YC_TARGET_KEY`）；
    - ``place_named_card_from_deck`` **不幂等**（每调一次抽一次签、搬一张牌），故一次 handler
      只走到"下一张该取"之前就 ``return "stay"``，让这一次搬牌压出的子帧先结算。
    """
    owner = int(frame.data["skill_owner"])
    state = host.state
    amount = frame.data.get(_YC_AMOUNT_KEY)
    if amount is None:
        points = _yicong_pool_points(host, owner)
        if points <= 0:  # pragma: no cover - 条件已挡
            return None
        choices = tuple(_YC_AMOUNT_TEXT.format(n) for n in range(1, points + 1))
        answer = host.ask_option(
            frame,
            owner,
            Timing.ROUND_START,
            skill_id=_YC_ASK_AMOUNT,
            options=choices,
            optional=True,
            option_texts={choice: choice for choice in choices},
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 发起者在窗口外已阵亡 / 已失效：这一问没有发生（不是 `Pass`）。
            return None
        if isinstance(answer, Pass):
            # 「放弃」= 整条不发动，代价**未付**（Q3 的兜底与【肆恣】同一句）。
            return None
        text = str(answer.choice)
        if text not in choices:
            return None
        amount = int(text.removesuffix(_YC_AMOUNT_SUFFIX))
        frame.data[_YC_AMOUNT_KEY] = amount
    amount = int(amount)
    choice = frame.data.get(_YC_CHOICE_KEY)
    if choice is None:
        answer = host.ask_option(
            frame,
            owner,
            Timing.ROUND_START,
            skill_id=_YC_ASK_CHOICE,
            options=(_YC_ATTACK, _YC_DEFENSE),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            return None
        choice = str(answer.choice)
        if choice not in (_YC_ATTACK, _YC_DEFENSE):
            return None
        frame.data[_YC_CHOICE_KEY] = choice
    choice = str(choice)
    if not frame.data.get(_YC_PAID_KEY):
        frame.data[_YC_PAID_KEY] = True
        paid = host.spend_charge(frame, owner, amount)
        if paid == "stay":
            return "stay"
        if not paid:
            return None
    if not frame.data.get(_YC_ACTIVATED_KEY):
        frame.data[_YC_ACTIVATED_KEY] = True
        _yicong_activate(state, owner, defense=choice == _YC_DEFENSE)
    target = frame.data.get(_YC_TARGET_KEY)
    if target is None:
        target = min(len(_yicong_zone(state, owner)) + amount, YC_MAX_HU)
        frame.data[_YC_TARGET_KEY] = target
    target = int(target)
    names = (
        _dodge_card_names(state) if choice == _YC_DEFENSE else _slash_card_names(state)
    )
    while len(_yicong_zone(state, owner)) < target:
        placed = host.place_named_card_from_deck(
            frame, names=names, owner=owner, skill_id=YICONG
        )
        if placed is None:
            # 牌堆里没有该牌名 ⇒ 该张不发生（P5：不洗牌堆、不取弃牌堆、不判平局）。
            break
        if len(_yicong_zone(state, owner)) < target:
            # 还有下一张：先让这一次搬牌压出的子帧结算（挂起可跨重入）。
            return "stay"
    return None


def _yicong_distance(
    state: GameState, ctx: ModifierContext, current: Any
) -> Any:
    """``DISTANCE`` 回调：本轮已发动时，按选项修正一端（与界【义从】同一两条判据）。

    - 选项 1「**你**计算与其他角色的距离 -1」⇒ 持有者是**主体**时 −1；
    - 选项 2「**其他角色**计算与你的距离 +1」⇒ 持有者是**客体**时 +1。

    两个方向**互斥**（主体与客体不可能同时是同一人，自己到自己的距离也不进这条链）。
    与界版的差别只有一处：本版是**本轮条件生效**（读位段），界版是锁定技恒常。
    """
    if ctx.owner != ctx.subject and ctx.owner != ctx.target:
        return current
    if not _yicong_round_active(state, int(ctx.owner)):
        return current
    if _yicong_defense(state, int(ctx.owner)):
        return current + 1 if ctx.owner == ctx.target else current
    return current - 1 if ctx.owner == ctx.subject else current


_YICONG_DEF = SkillDef(
    skill_id=YICONG,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # ① 每轮开始时问一次（非共享 ⇒ 派发环只在持有者自己那一格给候选）。
        Hook(
            Timing.ROUND_START,
            handler=_yicong_effect,
            condition=_yicong_condition,
        ),
    ),
    modifiers=(Modifier(ModifierPoint.DISTANCE, _yicong_distance),),
    places_on_hero_card=True,
    # ③ 的**全部实现** = 这一个声明（框架 = 星甘宁票 01）：使用 / 打出的候选来源、公开可见、
    # 前端武将块行 / 额外手牌区都读它。手牌数 / 上限 / 弃牌阶段 / 拆顺 / `from_hand` 全不变。
    hand_equivalent_zone=True,
    charge=_YC_CHARGE,
    requirement=(
        "蓄力技，（2/4）①每轮开始时，你可以消耗任意点“蓄力”点并选择一项："
        "1.直至本轮结束，你计算与其他角色的距离-1，然后你将牌堆中的X张【杀】置于武将牌上；"
        "2.直至本轮结束，其他角色计算与你的距离+1，然后你将牌堆中的X张【闪】置于武将牌上。"
        "②你以此法置于武将牌上的牌称为“扈”，且你至多拥有四张“扈”。"
        "③你可以将“扈”当做你的手牌使用或打出。"
    ),
    step_requirements={
        "amount": "消耗几点“蓄力”点？（1~N；X = 你本次消耗的点数）",
        "choice": (
            "选择一项：1.直至本轮结束，你计算与其他角色的距离-1，然后置X张【杀】为“扈”；"
            "2.直至本轮结束，其他角色计算与你的距离+1，然后置X张【闪】为“扈”"
        ),
    },
)
"""【义从】：``ROUND_START`` 钩子（非锁定 ⇒ 问是否发动）+ ``DISTANCE`` 修饰器 + 放置区。"""


_QM_DISCARD = "qiaomeng:discard"
"""选项 1 的 id（弃置其区域里的一张牌并摸一张牌）。"""

_QM_CHARGE = "qiaomeng:charge"
"""选项 2 的 id（获得 3 点蓄力点）。"""

_QM_GAIN = 3
"""选项 2 获得的蓄力点数（超过上限的部分由 ``gain_charge`` 夹掉）。"""

_QM_ASK_OPTION = f"{QIAOMENG}:opt"
"""手写询问位置：「选择一项」（逐步文案键 = ``opt``）。"""

_ASK_QIAOMENG_CARD = "hero.mou_gongsunzan.qiaomeng.card"
"""**手写询问位置**（``ask_selection`` 的 ``owner=``）：选项 1 的选牌面。

名字必须以 ``_ASK_`` 开头、值是**字符串字面量**——`tests/test_ask_points.py` 的机械闸只认
这一种形状（它双向核"调用点解析出的常量" == "源码里声明的 `_ASK_*`"，f-string 会判红）。
``owner`` 只作帧内缓存的分桶键（不进记录流、不上界面）；这一问的**逐步文案**走
``SELECT_CARDS`` 的固定键 ``card``，与本常量无关。
"""

_QM_OPTION_KEY = "qiaomeng_option"
"""帧私有：这次选定的一项（重入不重问）。"""

_QM_DISCARDED = "qiaomeng_discarded"
"""帧私有：选项 1 的那张牌已经弃置（搬牌可能挂起，重入不重搬）。"""

_QM_DRAWN = "qiaomeng_drawn"
"""帧私有：选项 1 的摸一张已经结算（摸牌会内联派发钩子并可能挂起）。"""

_QM_MATCHED = "qiaomeng_matched"
"""帧私有：本帧上【趫猛】已经过闸（条件求值在每次重入都重跑）。

与界【趫猛】的同名标记同一理由：选项 1 会把受伤者的那张牌搬走，重入时"其区域里有牌"不再
成立——不认这个标记，选牌 / 弃置之后的摸牌那一段会被条件挡回去、整条效果静默丢掉。
"""


def _qiaomeng_has_cards(state: GameState, target: int) -> bool:
    """受伤者的**区域**（手牌 + 装备 + 判定）里有没有牌可选（P4 的收窄判据）。"""
    if not state.player(target).alive:
        return False
    player = state.player(target)
    return bool(player.hand or player.equip or player.judge)


def _qiaomeng_owns_yicong(state: GameState, owner: int) -> bool:
    """「若你拥有技能“义从”」：按**实例**判（失效仍算拥有：失效 ≠ 失去）。

    读目录而不是读"趫猛自己在不在"——两条技能是分开的实例，义从被别的技能夺走时
    （``lose_skill``）本技能必须停摆，而失效（``suppress_skills``）不停。
    """
    return _yicong_key(state, owner) is not None


def _qiaomeng_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**我用【杀】**对一名其他角色造成伤害 ∧ 我拥有【义从】。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    if frame.data.get(_QM_MATCHED) == owner:
        # 重入：这条钩子本帧已经过闸（前半段可能已经把受伤者的牌搬走了）。
        return True
    if not host.state.player(owner).alive:
        return False
    if _slash_damage_target(host.state, frame, owner) is None:
        return False
    if not _qiaomeng_owns_yicong(host.state, owner):
        return False
    frame.data[_QM_MATCHED] = owner
    return True


def _qiaomeng_card_spec(target: int) -> SelectionSpec:
    """选牌规格：受伤者的**手牌 + 装备 + 判定**、恰好一张、不可放弃。

    ``seats=(target,)`` 是硬要求（`skill-authoring.md` §3.2①）：同座位三区里有**公开区**
    （装备 / 判定），声明座位维之后前端才走 ``isPublicZonePick``、牌桌上点得动；手牌仍是
    隐藏槽（``reveal_hand=False``），由未知区域弹窗铺位置。
    """
    return SelectionSpec(
        zones=(Zone.HAND, Zone.EQUIP, Zone.JUDGE),
        total=(1, 1),
        optional=False,
        seats=(target,),
    )


def _qiaomeng_effect(host: Any, frame: Frame) -> Any:
    """趫猛：问一项 → 选项 1（选其一张牌 → 弃置 → 摸一张）/ 选项 2（获得 3 点蓄力）。

    次序按牌面：「弃置…**并**摸一张牌」（弃置先、摸牌后）；选项 2 是一次加点。
    选项 1 的可用性在**发问时**现算（P4）：其区域里没牌 ⇒ 只给选项 2（不铺一个点了
    必被拒的按钮）。选牌面本身仍 fail-closed（面空 ⇒ 整条取消）。
    """
    owner = int(frame.data["skill_owner"])
    state = host.state
    option = frame.data.get(_QM_OPTION_KEY)
    if option is None:
        target = _slash_damage_target(state, frame, owner)
        can_discard = target is not None and _qiaomeng_has_cards(state, target)
        options = (_QM_DISCARD, _QM_CHARGE) if can_discard else (_QM_CHARGE,)
        answer = host.ask_option(
            frame,
            owner,
            Timing.DAMAGE_AFTER_DEAL,
            skill_id=_QM_ASK_OPTION,
            options=options,
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            return None
        option = str(answer.choice)
        if option not in options:
            return None
        frame.data[_QM_OPTION_KEY] = option
    option = str(option)
    if option == _QM_CHARGE:
        host.gain_charge(frame, owner, _QM_GAIN)
        return None
    target = _slash_damage_target(state, frame, owner)
    if target is None:  # pragma: no cover - 条件与发问都已挡
        return None
    if not frame.data.get(_QM_DISCARDED):
        picked = host.ask_selection(
            frame,
            owner=_ASK_QIAOMENG_CARD,
            key=f"qiaomeng:card:{owner}",
            actor=owner,
            timing=Timing.DAMAGE_AFTER_DEAL,
            spec=_qiaomeng_card_spec(target),
            build_face=lambda: host.selection_face(
                target,
                (Zone.HAND, Zone.EQUIP, Zone.JUDGE),
                reveal_hand=False,
                seats=(target,),
            ),
        )
        if host.suspended(picked):
            return "stay"
        if host.cancelled(picked):
            # 取消 = 这一问没有发生（持有者窗口外已阵亡，dead-actor-in-flight 票 01）：
            # 不索引 ``picked``、不弃牌、不摸牌。
            return None
        cards = tuple(int(card_id) for card_id in picked)
        if not cards:
            return None
        frame.data[_QM_DISCARDED] = True
        control = host.move_in_frame(
            frame,
            state.refs(cards),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=target,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    if not frame.data.get(_QM_DRAWN):
        drawn = host.draw_for_hand(frame, owner, 1)
        if drawn == "stay":
            return "stay"
        frame.data[_QM_DRAWN] = True
        if drawn is False:  # 短摸 ⇒ 已判平局并终止
            return None
    return None


_QIAOMENG_DEF = SkillDef(
    skill_id=QIAOMENG,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.DAMAGE_AFTER_DEAL,
            handler=_qiaomeng_effect,
            condition=_qiaomeng_condition,
        ),
    ),
    requirement=(
        "当你使用【杀】对一名角色造成伤害后，若你拥有技能“义从”，你可以选择一项："
        "1.弃置其区域里的一张牌并摸一张牌；2.获得3点“蓄力”点。"
    ),
    step_requirements={
        "opt": "选择一项：1.弃置其区域里的一张牌并摸一张牌；2.获得3点“蓄力”点",
        "card": "选择其区域里的一张牌（手牌 + 装备 + 判定；其手牌看不到牌面，按位置盲选）",
    },
)
"""【趫猛】：``DAMAGE_AFTER_DEAL`` 钩子（非锁定 ⇒ 问是否发动）+ 手写二选一。"""


MOU_GONG_NENG_SKILL_DEFS: tuple[SkillDef, ...] = (
    _HUANSHI_DEF,
    _HONGYUAN_DEF,
    _MINGZHE_DEF,
    _YICONG_DEF,
    _QIAOMENG_DEF,
)
"""谋诸葛瑾的三条技能（顺序 = 数据文件里的技能顺序）。"""


def mou_gong_neng_skill_definitions() -> tuple[SkillDef, ...]:
    """谋攻篇-能包的技能定义（由 :data:`sgs.skills.CATALOG` 末尾并入）。"""
    return MOU_GONG_NENG_SKILL_DEFS


# ---------------------------------------------------------------------------
# 谋攻篇-能包·谋姜维【志继】（觉醒技）+「北伐」标记自身效果（mou-jiangwei 票 01）
#
#     志继　觉醒技，准备阶段，若你发动“挑衅”选择过至少四名角色，你减1点体力上限，令任意名
#           角色获得“北伐”标记直到你的下回合开始（拥有“北伐”标记的角色只能对你或自己使用牌）。
#
# 用户 2026-12-08 的 D1 口径：计数 = **整局累计·人次**（D1-1，写在
# `Player.taoxin_selected_ever`）；「任意名角色」下限 **1**（D1-2，含自己 / 含姜维）；
# 北伐遇目标集合固定的牌 ⇒ **过滤目标池**（D1-3，`TARGET_POOL` 的剔除语义）；
# 到期清扫挂**标记自身效果**（D1-7，永不受技能失效影响）；双来源 = 每枚各要求（D1-8）；
# 限制**不管打出**（D1-9，`TARGET_POOL` 只在 `check_targets`）。
# ---------------------------------------------------------------------------

MOU_JIANGWEI = "mou_jiangwei"
"""谋姜维的武将 id（`files/heroes.mou_gong_neng.json`）。"""

MOU_JIANGWEI_ZHIJI = hero_skill_id(MOU_JIANGWEI, "zhiji")
"""【志继】的全限定技能 id。"""

BEIFA_EFFECT = hero_skill_id(MOU_JIANGWEI, "beifa")
"""「北伐」标记**自身效果**的定义 id（`Marker.effect` 指向它，`carrier = MARKER`）。"""

BEIFA_MARK = "北伐"
"""标记名（中文，与「营」「创」同一写法；投影按它画 chip）。"""

_ZHIJI_TAOXIN_SELECTED = 4
"""觉醒条件：「发动“挑衅”选择过**至少四名**角色」（整局累计·人次，D1-1）。"""

_ZHIJI_HP_MAX_DONE = "mou_zhiji_hp_max_done"
_ZHIJI_PICKED = "mou_zhiji_picked"
_ZHIJI_MARKED = "mou_zhiji_marked"
_ZHIJI_ASK = "zhiji:seats"
"""帧私有游标 / 手写询问位置（`ask_seats` 的 ``skill_id``）。"""


def _zhiji_condition(host: Any, frame: Any) -> bool:
    """觉醒条件：**自己的**准备阶段 ∧ 本局「挑衅」累计选过 ≥ 4 人次。

    时机那一半由 :func:`~sgs.skills.awakening.awakening_skill_verdict` 恒判。
    """
    verdict = awakening_skill_verdict(host, frame, MOU_JIANGWEI_ZHIJI)
    if verdict is not None:
        return verdict
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    return int(host.state.player(int(owner)).taoxin_selected_ever) >= _ZHIJI_TAOXIN_SELECTED


def _zhiji_effect(host: Any, frame: Any, answers: Any) -> Any:
    """提交点：减 1 点体力上限 → 选任意名角色 → 每人一枚「北伐」（来源 = 持有者）。"""
    del answers
    owner = int(frame.data["skill_owner"])
    if not frame.data.get(_ZHIJI_HP_MAX_DONE):
        frame.data[_ZHIJI_HP_MAX_DONE] = True  # 游标先落、再压帧（§3.1）
        if host.reduce_hp_max(frame, owner, 1) == "stay":
            return "stay"
    if not host.state.player(owner).alive:
        return None  # 减死即收尾
    chosen = tuple(frame.data.get(_ZHIJI_PICKED, ()))
    if not frame.data.get(_ZHIJI_PICKED):
        pool = tuple(player.seat for player in host.state.players if player.alive)
        if not pool:
            return None
        answer = host.ask_seats(
            frame,
            owner,
            Timing.PHASE_PREPARE,
            skill_id=_ZHIJI_ASK,
            pool=pool,
            lo=1,  # D1-2：「任意名角色」下限 1
            hi=len(pool),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 取消 = 这一问没有发生（持有者窗口外已阵亡，dead-actor-in-flight 票 01）：
            # 不选人、不给「北伐」标记。
            return None
        chosen = tuple(int(seat) for seat in answer)
        frame.data[_ZHIJI_PICKED] = chosen
    marked = set(frame.data.get(_ZHIJI_MARKED, ()))
    for target in chosen:
        if target in marked:
            continue
        host.add_marker(
            frame,
            int(target),
            name=BEIFA_MARK,
            source_seat=owner,
            source_skill_id=MOU_JIANGWEI_ZHIJI,
            count=1,
            effect=BEIFA_EFFECT,
            description="拥有“北伐”标记的角色只能对其施加者或自己使用牌",
        )
        marked.add(int(target))
        frame.data[_ZHIJI_MARKED] = tuple(sorted(marked))
    return None


ZHIJI_FLOW = SkillFlow(name="mou_zhiji", steps=(), effect=_zhiji_effect)
"""【志继】的零步流水线：减上限 → 选任意名角色 → 授「北伐」（与【自立】/【勤学】同一形状）。"""


def _beifa_sources(state: GameState, seat: int) -> set[int]:
    """这个座位身上**全部**「北伐」标记的来源座位（同一来源合并成一条，座位集合即可）。"""
    return {
        int(marker.source_seat)
        for marker in state.player(int(seat)).markers
        if marker.name == BEIFA_MARK and marker.source_seat >= 0
    }


def _beifa_pool(state: GameState, ctx: Any, current: Any) -> Any:
    """「北伐」的限制：持标者使用牌时，目标只能是**该枚标记的来源**或自己。

    - 只作用于**持标者自己**使用牌（``ctx.subject == ctx.owner``）；别人用牌不受影响；
    - **D1-8**：身上有多枚不同来源的北伐 ⇒ 每枚各要求"只能对该枚来源或自己"⇒ 交集，
      只剩"自己"（同一来源的多枚合并成一条）；
    - 只做**剔除**（`TARGET_POOL` 的既定语义），空池由 `check_usable` 判"这张牌不可用"；
    - **D1-9**：打出不经过 `check_targets` ⇒ 天然不受限（牌面写的是"使用牌"）。
    """
    if ctx.subject != ctx.owner:
        return current
    sources = _beifa_sources(state, int(ctx.owner))
    if not sources:
        return current
    allowed = {int(ctx.owner)}
    if len(sources) == 1:
        allowed |= sources
    return tuple(seat for seat in current if seat in allowed)


def _beifa_expire_condition(host: Any, frame: Frame) -> bool:
    """到期条件：**来源的下个回合开始**（当前回合角色 == 某枚标记的来源）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    turn_seat = host.state.turn_seat
    if turn_seat is None:
        return False
    return int(turn_seat) in _beifa_sources(host.state, int(owner))


def _beifa_expire(host: Any, frame: Frame) -> Any:
    """来源的下个回合开始时，清掉**该来源**的全部北伐标记（簿记段，不问）。"""
    owner = int(frame.data[MATCH_OWNER_KEY])
    if host.state.turn_seat is None:
        return None
    source = int(host.state.turn_seat)
    for marker in tuple(host.state.player(owner).markers):
        if marker.name != BEIFA_MARK or marker.source_seat != source:
            continue
        host.remove_marker(
            frame,
            owner,
            name=BEIFA_MARK,
            source_seat=source,
            source_skill_id=MOU_JIANGWEI_ZHIJI,
        )
    return None


BEIFA_MARK_DEF = SkillDef(
    skill_id=BEIFA_EFFECT,
    locked=False,
    # 载体单列一档：它不是任何角色"拥有"的技能（见 `CarrierKind.MARKER` 的 docstring）。
    carrier=CarrierKind.MARKER,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.TURN_START,
            handler=_beifa_expire,
            condition=_beifa_expire_condition,
            forced=True,
            bookkeeping=True,
        ),
    ),
    modifiers=(Modifier(ModifierPoint.TARGET_POOL, _beifa_pool),),
    requirement="拥有“北伐”标记的角色只能对其施加者或自己使用牌",
)
"""「北伐」的自身效果：目标池限制 + 到期清扫（`Marker.effect` 指向这里）。"""


_MOU_JIANGWEI_ZHIJI_DEF = SkillDef(
    skill_id=MOU_JIANGWEI_ZHIJI,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.AWAKENING,
    hooks=(
        Hook(
            Timing.PHASE_PREPARE,
            flow=ZHIJI_FLOW,
            condition=_zhiji_condition,
        ),
    ),
    requirement=(
        "觉醒技，准备阶段，若你发动“挑衅”选择过至少四名角色，你减1点体力上限，令任意名"
        "角色获得“北伐”标记直到你的下回合开始（拥有“北伐”标记的角色只能对你或自己使用牌）"
    ),
    step_requirements={"give": "令任意名角色获得“北伐”标记"},
)
"""【志继】：`PHASE_PREPARE` 觉醒（强制）；减上限 + 授标记住零步流水线。"""


def mou_jiangwei_skill_definitions() -> tuple[SkillDef, ...]:
    """谋姜维住本模块的两条（【挑衅】在 A 族 `active.py`）+「北伐」标记效果。"""
    return (_MOU_JIANGWEI_ZHIJI_DEF, BEIFA_MARK_DEF)



# ---------------------------------------------------------------------------
# 谋攻篇-能包·谋张辽【突袭】【登锋】（mou-gong-neng-zhangliao-guanyu 票 01）
#
# 牌面（用户素材 `/mnt/d/SGS_HEROS/谋攻篇-能包/谋张辽/技能.txt` 逐字；旁证 = 台服官方公告
# <https://sanguosha.com.tw/newsinfo_1439.html>，措辞逐字相同）：
#
#     突袭
#     　你的回合内限两次，当你不因此技能获得牌后，你可以将其中任意张牌置入弃牌堆，
#       然后你获得至多X名其他角色各一张手牌（X为你此次以此法置入弃牌堆的牌数）。
#
#     登锋
#     　准备阶段，你可以选择一名其他角色并选择一项：1.选择其装备区里至多两张牌，
#       令其获得之；2.你从牌堆中获得一张【杀】。背水：失去1点体力。
#
# 用户 2026-12-08 的口径（票 01 §0 已签）：①【突袭】**全模式两次**；②【登锋】第二个「其」
# = **该其他角色**（卸装：牌从对方装备区进**对方手牌**）；③牌堆没有【杀】算"可执行"
# （背水是否出现只取决于选项 1）；④目标装备区为空 ⇒ 删掉选项 1、背水一并消失。
# ---------------------------------------------------------------------------

MOU_ZHANGLIAO = "mou_zhangliao"
"""谋张辽的武将 id（`files/heroes.mou_gong_neng.json`）。"""

MOU_TUXI = hero_skill_id(MOU_ZHANGLIAO, "tuxi")
"""【突袭】的全限定技能 id（短 id 已有标 / 界两版，本票是第三版 ⇒ 一切前缀用 `mou_`）。"""

MOU_DENGFENG = hero_skill_id(MOU_ZHANGLIAO, "dengfeng")
"""【登锋】的全限定技能 id。"""

_MOU_TUXI_USES_SHIFT = 148
"""【突袭】"本回合已发动几次"的位段起点（2 位；只用 0..2）。

**不进共享复位**：`reset_turn_skill_state` 只清它自己那几个掩码，往里加 = 改共享原语
（E2）。这里由**自己的** `TURN_START` 簿记段清位——段体是模块级函数、不问玩家
（`bookkeeping=True`），清理点 = 自己回合的回合开始。
"""

_MOU_TUXI_USES_MASK = 0b11 << _MOU_TUXI_USES_SHIFT
_MOU_TUXI_LIMIT = 2
"""「你的回合内限两次」的那个 2（用户 2026-12-08 裁：全模式两次，不读 `Mode`）。"""

_MOU_TUXI_GUARD = "mou_tuxi_self"
"""帧私有：本技能自己的结算期间置位（"**不因此技能**获得牌"的唯一判据）。

引擎**没有**"这次移动是某技能造成的"的通用判据（`MoveEvent.causer` 只在"装备区 → 弃牌堆"
那条接缝由引擎填），故按【展骥】/【自书】② 的同一手法：自己的 effect 一进来就置位、
跑完才清；嵌套派发的 `MOVE_AFTER` 看到它就闭嘴。不置位 ⇒ 本技能"各一张手牌"那一步会再
触发自己（递归拿牌，直到次数用尽）。
"""

_MOU_TUXI_COUNTED = "mou_tuxi_counted"
"""帧私有：本次发动已经记过一次数（重入不重复记、也不重复公告）。"""

_MOU_TUXI_HELD = "mou_tuxi_held"
"""帧私有：这一次要置入弃牌堆的牌 id（首跑定格，重入读同一份）。"""

_MOU_TUXI_HELD_DONE = "mou_tuxi_held_done"
"""帧私有：那批牌已经搬完（重入不重搬）。"""

_MOU_TUXI_TAKEN = "mou_tuxi_taken"
"""帧私有：已经取过牌的座位（重入不重复取）。"""


def _mou_tuxi_key(state: GameState, seat: int) -> str | None:
    """``seat`` 的【突袭】实例键；没有这条技能 ⇒ ``None``。

    ``include_suppressed=True``：「失效 ≠ 失去」——失效期间位段要留着，恢复后接着数。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == MOU_TUXI:
            return instance_key(instance)
    return None


def _mou_tuxi_uses(state: GameState, seat: int) -> int:
    """``seat`` 本回合已经发动过几次【突袭】（0/1/2）。"""
    key = _mou_tuxi_key(state, seat)
    if key is None:
        return 0
    return (int(state.skill_state.get(key, 0)) & _MOU_TUXI_USES_MASK) >> _MOU_TUXI_USES_SHIFT


def _mou_tuxi_mark_used(state: GameState, seat: int) -> None:
    """记一次发动（上限夹在 2；不动位段里的其它位）。"""
    key = _mou_tuxi_key(state, seat)
    if key is None:  # pragma: no cover - 条件已挡（实例在才有候选）
        return
    uses = min(_mou_tuxi_uses(state, seat) + 1, _MOU_TUXI_LIMIT)
    value = (int(state.skill_state.get(key, 0)) & ~_MOU_TUXI_USES_MASK) | (
        uses << _MOU_TUXI_USES_SHIFT
    )
    state.skill_state[key] = value


def _mou_tuxi_clear_uses(state: GameState, seat: int) -> None:
    """清本回合计数（自己的回合开始时调用）；位段清空时把键也删掉（与共享复位同姿态）。"""
    key = _mou_tuxi_key(state, seat)
    if key is None:
        return
    remaining = int(state.skill_state.get(key, 0)) & ~_MOU_TUXI_USES_MASK
    if remaining:
        state.skill_state[key] = remaining
    else:
        state.skill_state.pop(key, None)


def _mou_tuxi_others(state: GameState, owner: int) -> tuple[int, ...]:
    """「其他角色」候选：除我以外、**存活且有手牌**的角色（没牌可拿的不进池）。"""
    return tuple(
        player.seat
        for player in state.players
        if player.alive and player.seat != owner and player.hand
    )


def _mou_tuxi_gained(frame: Frame, owner: int) -> tuple[int, ...]:
    """这条操作里**进了 ``owner`` 手牌**的那批牌（= 牌面的「其中」）。

    票 04b：读整条操作（``gained_cards``），不再取首条移动的 ``event.cards`` ——
    跨区分组的操作里"获得"那一步可能不是首条。
    """
    event = move_event(frame)
    if event is None:
        return ()
    return tuple(int(card.card_id) for card in gained_cards(event, owner))


def _mou_tuxi_exclude(
    state: GameState, frame: Frame, owner: int, answers: Any
) -> tuple[int, ...]:
    """选牌面只铺**本次获得的那批**：把"手牌里不属于这批的"交补集排除。

    `PickCards` 没有"只许这几张"的白名单（`exclude_cards` 是唯一收窄口，edge-cases C4），
    故这里交**补集**（先例 = 沙摩柯第 2 步 / 界遗计按帧私有批次收窄）。
    """
    del answers
    batch = set(_mou_tuxi_gained(frame, owner))
    return tuple(
        int(card_id)
        for card_id in state.player(owner).hand
        if int(card_id) not in batch
    )


def _mou_tuxi_condition(host: Any, frame: Frame) -> bool:
    """「你的回合内限两次，当你不因此技能获得牌后」——四条的合取。

    ① ``state.turn_seat == owner``（「你的回合内」是**作用域 + 上限**，用户 2026-12-08 口径）；
    ② 本次操作是**进我手牌**（``gains_card``：来源不限，**摸牌也算**，账本 L1585）；
    ③ 不是本技能自己搬的（``_MOU_TUXI_GUARD``）；
    ④ 本回合未满两次，且场上**还有其他角色有手牌**（没牌可拿 ⇒ 不发入口，G1 / S4）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    state = host.state
    if not state.player(owner).alive:
        return False
    if state.turn_seat != owner:
        return False
    if frame.data.get(_MOU_TUXI_GUARD):
        return False
    if _mou_tuxi_uses(state, owner) >= _MOU_TUXI_LIMIT:
        return False
    event = move_event(frame)
    if event is None or not gains_card(event, owner):
        return False
    return bool(_mou_tuxi_others(state, owner))


def _mou_tuxi_turn_reset_condition(host: Any, frame: Frame) -> bool:
    """自己的回合开始 ⇒ 清本次数（别人的回合开始不动我的计数）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    return owner is not None and host.state.turn_seat == int(owner)


def _mou_tuxi_turn_reset(host: Any, frame: Frame) -> None:
    """簿记段：把本回合的【突袭】计数清零（静默、不公告、不进玩家可见面）。"""
    _mou_tuxi_clear_uses(host.state, int(frame.data[MATCH_OWNER_KEY]))


def _announce_mou_tuxi(host: Any, owner: int) -> None:
    """表现层公告一次可见效果（测试替身没有这条入口时静默跳过）。"""
    announce = getattr(host, "announce_skill", None)
    if announce is not None:
        announce(owner, MOU_TUXI)


def _mou_tuxi_effect(host: Any, frame: Frame, answers: Any) -> Control:
    """提交点：记数 → 把那批牌置入弃牌堆 → 逐座取一张**暗手牌**。

    三段各一个帧私有游标：

    - 记数在**效果开始**时落（先落再结算：搬牌会内联派发"失去 / 获得牌后"并可能挂起，
      重入不能再记一次、也不能再公告一次）；
    - 「其中任意张」的 id 首跑定格进 ``_MOU_TUXI_HELD``（面已收窄成这批，玩家的答案就是它）；
    - 取牌逐座推进：``_MOU_TUXI_TAKEN`` 记已取过的座位，重入既不重取也不漏取
      （与标张辽【突袭】的 ``tuxi_taken`` 同形）。
    """
    owner = int(frame.data["skill_owner"])
    state = host.state
    if not frame.data.get(_MOU_TUXI_COUNTED):
        frame.data[_MOU_TUXI_COUNTED] = True
        _mou_tuxi_mark_used(state, owner)
        _announce_mou_tuxi(host, owner)
    # 本技能的整段结算期间闭嘴（"不因此技能获得牌"）：嵌套派发的 MOVE_AFTER 看这一位。
    frame.data[_MOU_TUXI_GUARD] = True
    if not frame.data.get(_MOU_TUXI_HELD):
        frame.data[_MOU_TUXI_HELD] = tuple(int(card_id) for card_id in answers["card"])
    held = tuple(int(card_id) for card_id in frame.data[_MOU_TUXI_HELD])
    if not frame.data.get(_MOU_TUXI_HELD_DONE):
        if held:
            # 「置入弃牌堆」（不是「弃置」）：本仓没有按 MoveReason 判"弃置"的触发，
            # 与荐言的"其余置入弃牌堆"同一口径（`MoveReason.DISCARD`，去向 = 弃牌堆）。
            control = host.move_in_frame(
                frame,
                state.refs(held),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=owner,
                actor=owner,
            )
            if control == "stay":
                return "stay"
        frame.data[_MOU_TUXI_HELD_DONE] = True
    seats = frame.data.get(_MOU_TUXI_SEATS)
    if seats is None:
        # 「至多 X 名」：X = 置入弃牌堆的张数（**发问时现算**，用户 2026-12-08 口径）。
        # 池 = 其他存活且有手牌的角色；至少 1 名（「至多」不含 0）。
        answer = host.ask_seats(
            frame,
            owner,
            Timing.MOVE_AFTER,
            skill_id=_MOU_TUXI_ASK_SEATS,
            pool=_mou_tuxi_others(state, owner),
            lo=1,
            hi=max(1, len(held)),
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 询问在飞时持有者已阵亡（dead-actor-in-flight 票 01）：停本段、不派生。
            frame.data.pop(_MOU_TUXI_GUARD, None)
            return None
        seats = tuple(int(seat) for seat in answer)
        frame.data[_MOU_TUXI_SEATS] = seats
    taken: list[int] = frame.data.setdefault(_MOU_TUXI_TAKEN, [])
    for seat in (int(seat) for seat in seats):
        if seat in taken:
            continue
        # 「各一张手牌」：隐藏槽只给"位置"，取打乱后的第一张（玩家不挑具体那张）。
        _slots, card_ids = host.selection_face(seat, (Zone.HAND,), reveal_hand=False)
        taken.append(seat)
        if not card_ids:
            continue
        control = host.move_in_frame(
            frame,
            state.refs((card_ids[0],)),
            to_zone=ZoneRef(Zone.HAND, owner),
            reason=MoveReason.PUT,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
    frame.data.pop(_MOU_TUXI_GUARD, None)
    return None


MOU_TUXI_FLOW = SkillFlow(
    # `mou_` 前缀：流水线 `name` 是**询问位置**的一半（`run_flow` 按 `(name, index)` 发问），
    # 标 / 界【突袭】与本技能同短 id ⇒ 必须全仓唯一（口径同【明哲】的 `mou_mingzhe`）。
    name="mou_tuxi",
    steps=(
        # 「将**其中**任意张牌置入弃牌堆」：只铺本次获得的那批（补集收窄），1 张起、可全弃。
        PickCards(
            zones=(Zone.HAND,),
            lo=1,
            hi=None,
            optional=True,
            key="card",
            exclude_cards=_mou_tuxi_exclude,
        ),
    ),
    effect=_mou_tuxi_effect,
)
"""【突袭】的预发动 = 只填"弃哪几张"；座位那一问在效果里由 ``ask_seats`` 发。

**为什么座位步不在流水线里**（与票面 §1「两步流水线」的偏差，评审请核这一条）：
「至多 X 名」的 X = **前一步多选答案的张数**。`PickSeats.hi` 的可调用档确实能表达它，
但 `flow.manifest` 对"前序是多选步"有一条**既定退化**（`multi_prior`：逐选项行与"选中的
那几张"对不上 ⇒ 该步的行收成空候选，`flow.py:2597-2611`），实测后果 = 预发动清单里座位步
一个候选都没有（整条技能点不动）。座位那一问改由 effect 里的
:meth:`Engine.ask_seats` 发（与界甘宁【奋威】同一入口、同一 `seat-multi` 面），
X 在发问时**现算**——清单不会退化，引擎的 `min_selected/max_selected` 仍由这一处裁决。
"""

_MOU_TUXI_SEATS = "mou_tuxi_seats"
"""帧私有：这一次选定的人（首跑定格；重入不重问——`ask_seats` 自身也按帧缓存）。"""

_MOU_TUXI_ASK_SEATS = "mou_tuxi:seat"
"""座位那一问的询问位置（`ask_seats` 的 ``skill_id``，与清单里的步名区分开）。"""

_MOU_TUXI_DEF = SkillDef(
    skill_id=MOU_TUXI,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.MOVE_AFTER,
            flow=MOU_TUXI_FLOW,
            condition=_mou_tuxi_condition,
        ),
        # 自己的回合开始清计数（簿记段：静默、不进面、不公告）。
        Hook(
            Timing.TURN_START,
            handler=_mou_tuxi_turn_reset,
            condition=_mou_tuxi_turn_reset_condition,
            forced=True,
            bookkeeping=True,
        ),
    ),
    # **不翻 `preactivated`**（走"直提态 + 逐步问"）：本技能的选牌面必须只铺**本次获得的
    # 那批**，而清单在"确认复核"时会**再铺一次面**（`validate_activation` 读
    # `self.stack.top`，那时 `MOVE_EVENT_KEY` 已被派发收尾还原/弹掉 ⇒ 面退化成"全部手牌"，
    # 正常提交会被判"牌不在可选范围"）。逐步问在**同一次派发**里铺面，载荷还在。
    # 同档先例 = 标【突袭】/【明哲】（shapes §4 准入表的"座位步 ⇒ 直提态 + 逐步问"）。
    requirement=(
        "你的回合内限两次，当你不因此技能获得牌后，你可以将其中任意张牌置入弃牌堆，"
        "然后你获得至多X名其他角色各一张手牌（X为你此次以此法置入弃牌堆的牌数）"
    ),
    step_requirements={
        "card": "将其中任意张牌置入弃牌堆",
        "seat": "获得至多X名其他角色各一张手牌（X为你此次以此法置入弃牌堆的牌数）",
    },
)
"""【突袭】：`MOVE_AFTER` 钩子 + 两步流水线 + 自有位段（回合内两次）。"""

# —— 登锋（准备阶段 / 二选一 + 背水） ---------------------------------------

DENGFENG_STRIP = "dengfeng:1"
"""选项 1：选择其装备区里至多两张牌，令其获得之。"""

DENGFENG_SLASH = "dengfeng:2"
"""选项 2：你从牌堆中获得一张【杀】。"""

DENGFENG_BEISHUI = beishui_id("dengfeng")
"""关键词「背水」的选项 id（代价 = 失去 1 点体力）。"""

DENGFENG_OPTIONS: tuple[str, ...] = (DENGFENG_STRIP, DENGFENG_SLASH)
"""两项的选项 id（顺序 = 牌面序 = 背水时的结算序）。"""

_DENG_TARGET = "mou_dengfeng_target"
"""帧私有：这一步选定的角色（选项面 / 选牌面 / 段体都读它）。"""

_DENG_PICK = "mou_dengfeng_pick"
"""帧私有：选项 1 选中的牌 id（首跑定格）。"""

_DENG_PICKED = "mou_dengfeng_picked"
"""帧私有：那批牌已经交给其（重入不重搬）。"""

_DENG_DECK_DONE = "mou_dengfeng_deck_done"
"""帧私有：牌堆检索已经跑过（`take_named_card_from_deck` **不幂等** ⇒ 先落位再取）。"""

_DENG_COST_PAID = "mou_dengfeng_cost_paid"
"""帧私有：背水的 1 点体力已经压帧（重入不再压第二帧）。"""

_DENG_ANNOUNCED = "mou_dengfeng_announced"
"""帧私有：这一趟已经公告过（代价让出后重入不重复发音）。"""


def _mou_deng_others(
    state: GameState, frame: Frame, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """「一名其他角色」：除我以外的存活角色（不看手牌 / 装备 —— 没有装备也能选，选项 1 会消失）。"""
    del frame, chosen
    return tuple(player.seat for player in state.players if player.alive and player.seat != owner)


def _mou_deng_target(answers: Any) -> int | None:
    """前序座位步选定的角色（没有 ⇒ ``None``）。"""
    seats = answers.get("seat") or ()
    seats = tuple(seats)
    if not seats:
        return None
    return int(seats[0])


def _mou_deng_options(
    state: GameState, frame: Frame, owner: int, answers: Any
) -> tuple[str, ...]:
    """选项闭集**现算**（B1）：目标装备区为空 ⇒ 删掉选项 1，且「背水」一并消失。

    用户 2026-12-08 的口径：牌堆里没有【杀】**不**算"不可执行"（该次不发生 = 既有口径，
    账本 L1836），故背水是否出现只取决于选项 1。
    """
    del frame, owner
    target = _mou_deng_target(answers)
    if target is None:
        return DENGFENG_OPTIONS
    plain = (DENGFENG_STRIP,) if state.player(target).equip else ()
    return beishui_options(
        (*plain, DENGFENG_SLASH),
        beishui=DENGFENG_BEISHUI,
        all_available=bool(plain),
    )


def _mou_deng_needs_pick(
    state: GameState, frame: Frame, owner: int, answers: Any
) -> bool:
    """选牌步只在"选项 1 在这一次里"时存在（选背水 ⇒ 选项 1 也在）。"""
    del frame, owner
    chosen = str(answers.get("option", ""))
    if chosen == DENGFENG_SLASH:
        return False
    target = _mou_deng_target(answers)
    return target is not None and bool(state.player(target).equip)


def _mou_deng_seats(
    state: GameState, frame: Frame, owner: int, answers: Any
) -> tuple[int, ...]:
    """选牌面铺**谁**的装备区（公开区直选：`SelectionSpec.seats` 的同一份声明）。"""
    del state, frame, owner
    target = _mou_deng_target(answers)
    return () if target is None else (target,)


def _mou_deng_condition(host: Any, frame: Frame) -> bool:
    """「准备阶段」= **自己的**准备阶段（本时机对每个座位各派发一次，必须自校）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    return bool(_mou_deng_others(host.state, frame, int(owner), ()))


def _mou_deng_cost(host: Any, frame: Frame) -> Any:
    """背水代价：失去 1 点体力（压 ``LIFE_DECREASE`` 帧，无来源、非伤害）。"""
    owner = int(frame.data["skill_owner"])
    host.push_frame(
        FrameKind.LIFE_DECREASE,
        {"target": owner, "source": None, "amount": 1},
        timing=Timing.LIFE_DECREASE_BEFORE,
    )
    return "stay"


def _mou_deng_strip(host: Any, frame: Frame) -> Any:
    """选项 1：把选中的装备牌**交给其**（装备区 → **该角色手牌**，卸装）。

    「令**其**获得之」的「其」= 被选的那名其他角色（用户 2026-12-08 裁；台服公告逐字同）。
    本仓 2026-12-08 的专有规则：装备区 → **自己的**手牌**不算失去牌**（`loses_card`）⇒
    不触发枭姬一类；它**算获得**（进其手牌）⇒ 其的"获得牌后"钩子照常（可能挂起，故先落位）。
    """
    if frame.data.get(_DENG_PICKED):
        return None
    cards = tuple(int(card_id) for card_id in frame.data.get(_DENG_PICK, ()))
    if not cards:
        frame.data[_DENG_PICKED] = True
        return None
    owner = int(frame.data["skill_owner"])
    target = int(frame.data[_DENG_TARGET])
    control = host.move_in_frame(
        frame,
        host.state.refs(cards),
        to_zone=ZoneRef(Zone.HAND, target),
        reason=MoveReason.PUT,
        owner=target,
        actor=owner,
    )
    if control == "stay":
        return "stay"
    frame.data[_DENG_PICKED] = True
    return None


def _mou_deng_slash(host: Any, frame: Frame) -> Any:
    """选项 2：从**牌堆**中获得一张【杀】（无候选 ⇒ 该次不发生：不洗牌堆、不判平局）。

    取牌走 ``Engine.request_named_cards`` 的**单区**请求（FW02）：只统一"不足"的私有反馈
    （F1，只给本人看、不进记录流），搜索面仍是纯牌堆（不加弃牌堆兜底）。
    """
    if frame.data.get(_DENG_DECK_DONE):
        return None
    owner = int(frame.data["skill_owner"])
    frame.data[_DENG_DECK_DONE] = True
    host.request_named_cards(
        frame,
        NamedCardRequest(
            names=_slash_card_names(host.state),
            zones=(Zone.DECK,),
            to_seat=owner,
        ),
    )
    return None


def _mou_deng_effect(host: Any, frame: Frame, answers: Any) -> Any:
    """提交点：**背水代价先结算完**，再跑选项 1 / 选项 2。

    代价与效果的次序（用户 2026-12-08 窗口报障 = 验收口径）：背水的 1 点体力必须**先**
    落地，两项可见效果（卸装 / 从牌堆取【杀】）**后**落地。故这里不套 `run_beishui` 的
    "代价与段序同一 pass"写法（那一种会先把两项效果写完、再让代价帧结算）——代价压
    ``LIFE_DECREASE`` 帧后**立即让出**，等它结算完再重入本段跑两项。

    已知取舍（与 `beishui` 模块的 B3 相反、按用户口径选择）：若这 1 点体力把操作者打进
    濒死并阵亡，帧外时机（准备阶段）的承载帧会随回合收尾清掉 ⇒ 两项效果**不发生**。
    """
    owner = int(frame.data["skill_owner"])
    target = _mou_deng_target(answers)
    if target is not None:
        frame.data[_DENG_TARGET] = target
    frame.data[_DENG_PICK] = tuple(int(card_id) for card_id in (answers.get("card") or ()))
    if not frame.data.get(_DENG_ANNOUNCED):
        frame.data[_DENG_ANNOUNCED] = True
        announce = getattr(host, "announce_skill", None)
        if announce is not None:
            announce(owner, MOU_DENGFENG)
    chosen = str(answers["option"])
    if chosen.endswith(BEISHUI_SUFFIX) and not frame.data.get(_DENG_COST_PAID):
        # 代价先行：压帧 + 让出；重入时这一位已落 ⇒ 直接跑两项效果。
        frame.data[_DENG_COST_PAID] = True
        _mou_deng_cost(host, frame)
        return "stay"
    plain = (
        (DENGFENG_STRIP, DENGFENG_SLASH)
        if target is not None and host.state.player(target).equip
        else (DENGFENG_SLASH,)
    )
    return run_beishui(
        host,
        frame,
        chosen=chosen,
        options=plain,
        cost=None,
        effects={
            DENGFENG_STRIP: _mou_deng_strip,
            DENGFENG_SLASH: _mou_deng_slash,
        },
    )


MOU_DENGFENG_FLOW = SkillFlow(
    name="mou_dengfeng",
    steps=(
        # 「选择一名其他角色」
        PickSeats(lo=1, hi=1, pool=_mou_deng_others, optional=False, key="seat"),
        # 「并选择一项」：闭集现算（选项 1 不可执行 ⇒ 删掉，背水一并消失）
        PickOption(options=_mou_deng_options, optional=False, key="option"),
        # 「选择其装备区里至多两张牌」：公开区直选（`seats` = 目标的座位），只在选项 1 在时出场
        PickCards(
            zones=(Zone.EQUIP,),
            lo=1,
            hi=2,
            optional=False,
            key="card",
            seats=_mou_deng_seats,
            when=_mou_deng_needs_pick,
        ),
    ),
    effect=_mou_deng_effect,
)
"""【登锋】的三步流水线：选人 → 选一项 → （选项 1）选其装备区的至多两张牌。"""

_MOU_DENGFENG_DEF = SkillDef(
    skill_id=MOU_DENGFENG,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.PHASE_PREPARE,
            flow=MOU_DENGFENG_FLOW,
            condition=_mou_deng_condition,
        ),
    ),
    requirement=(
        "准备阶段，你可以选择一名其他角色并选择一项：1.选择其装备区里至多两张牌，"
        "令其获得之；2.你从牌堆中获得一张【杀】。背水：失去1点体力"
    ),
    step_requirements={
        "seat": "选择一名其他角色",
        "option": (
            "选择一项：1.选择其装备区里至多两张牌，令其获得之；"
            "2.你从牌堆中获得一张【杀】；背水：失去1点体力"
        ),
        "card": "选择其装备区里至多两张牌（令其获得之）",
    },
)
"""【登锋】：准备阶段钩子 + 三步流水线 + 背水公共件（代价 = 失去 1 点体力）。"""


def mou_zhangliao_skill_definitions() -> tuple[SkillDef, ...]:
    """谋张辽住本模块的两条（【突袭】【登锋】）。"""
    return (_MOU_TUXI_DEF, _MOU_DENGFENG_DEF)


# ---------------------------------------------------------------------------
# 谋攻篇-能包·谋关羽【武圣】【义绝】（mou-gong-neng-zhangliao-guanyu 票 04）
#
# 牌面（用户素材 `/mnt/d/SGS_HEROS/谋攻篇-能包/谋关羽/技能.txt` 逐字）：
#
#     武圣
#     　①你可以将一张手牌当任意一种【杀】使用或打出；
#     　②出牌阶段开始时，你可以选择一名主公以外的其他角色，然后你获得以下效果直至此阶段结束：
#     　　1.你对其使用【杀】无距离无次数限制；2.你使用【杀】指定其为目标后，你摸两张牌；
#     　　3.你对其使用三张【杀】后，其不再成为你使用【杀】指定的目标。
#
#     义绝
#     　锁定技，当一名其他角色于你的回合内受到你造成的伤害时，若此伤害会令其进入濒死状态，
#     　则你防止之（每名角色限一次）。若如此做，直至本回合结束，你使用牌指定其为目标时，
#     　取消之。
#
# 用户 2026-12-08 签的口径：① 一律按素材文本（**不做模式分支**）：武圣① 三种产物、
# 武圣② **任何模式统一摸两张**、义绝**一整局**每名角色限一次；② 武圣② 的选定角色与
# 用杀数住 `Player` 字段（`mou_wusheng_*`）；③「取消之」= **目标级无效**（A 层：牌照常
# 指定、轮到该目标时终止结算，**其它目标不受影响**）；④「会令其进入濒死」取**最终伤害值**
# （过完四段修饰器链，与【驭雳】② 同一读法）；⑤「主公以外」在无身份 / PvE（没有主公）时
# **不排除任何人**。
#
# 用户 2026-12-09 的两处修订（script-batch-2 票 04 / Q8；账本 §5 有反转裁定行）：
# - **义绝的「取消之」挪到 B3「指定目标时」**（牌面写的就是"指定其为目标时"）：语义不变
#   （目标级无效、其它目标不受影响），只是不再挂在 B5「指定目标后」。
# - **武圣③ 的"用了几张"计数挪到 B2「使用时」**：「使用后」在「指定目标时」之前，义绝
#   取消不掉它 ⇒ 被取消的那一刀**照样计数**；只有"摸两张"留在 B5 并保留义绝排除。
# ---------------------------------------------------------------------------

MOU_GUANYU = "mou_guanyu"
"""谋关羽的武将 id（`files/heroes.mou_gong_neng.json`）。"""

MOU_WUSHENG = hero_skill_id(MOU_GUANYU, "wusheng")
"""【武圣】的全限定技能 id（短 id 已有标 / 界两版，本票是第三版 ⇒ 一切前缀用 `mou_`）。"""

MOU_YIJUE = hero_skill_id(MOU_GUANYU, "yijue")
"""【义绝】的全限定技能 id。"""

_WUSHENG_PRODUCTS: tuple[str, ...] = ("slash", "fire_slash", "thunder_slash")
"""「任意一种【杀】」的三种产物（普通 / 火 / 雷；牌名 id 由数据层给）。"""

_WUSHENG_SCOPES: tuple[CandidateScope, ...] = (
    CandidateScope.PLAY,
    CandidateScope.RESPOND,
)
"""使用（出牌阶段）与打出（响应窗口）两档——牌面写「使用**或打出**」。"""

_WUSHENG_LOCK_AFTER = 3
"""「你对其使用**三张**【杀】后，其不再成为你使用【杀】指定的目标」的那个 3。"""

_WUSHENG_DRAWN = "mou_wusheng_drawn"
"""帧私有：这一次"指定其为目标"的摸两张已经结算（重入不重摸）。"""

_WUSHENG_COUNTED = "mou_wusheng_counted"
"""帧私有：这一次使用的"用了几张【杀】"已经记过（B2 钩子重入不重记）。"""


def _mou_wusheng_lord(state: GameState) -> int | None:
    """当前的主公座位（无身份局 / PvE 没有主公 ⇒ ``None``）。"""
    for player in state.players:
        if player.identity is Identity.LORD:
            return player.seat
    return None


def _mou_wusheng_seat_pool(
    state: GameState, frame: Frame, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """「一名**主公以外**的**其他**角色」：不含自己、不含主公（没有主公 ⇒ 只排除自己）。"""
    del frame, chosen
    lord = _mou_wusheng_lord(state)
    return tuple(
        player.seat
        for player in state.players
        if player.alive and player.seat != owner and player.seat != lord
    )


def _mou_wusheng_condition(host: Any, frame: Frame) -> bool:
    """「出牌阶段开始时」= **我的**出牌阶段（本时机对每个座位各派发一次）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    return bool(_mou_wusheng_seat_pool(host.state, frame, int(owner), ()))


def _mou_wusheng_effect(host: Any, frame: Frame, answers: Any) -> Control:
    """提交点：把选定角色写进 `Player.mou_wusheng_target`（本阶段三项效果的收窄面）。

    **不在这里公告**（与【鹰视】/【覆朝】同一条纪律，用户 2026-12-08 窗口 1 的"演出"口径）：
    这一支是可选段，接入层已从记录流里那条已接受的 ``ActivateSkill`` 派生了一次演出
    （``skill_events_after`` 通道 ①），再 ``announce_skill`` 就是两遍。
    """
    owner = int(frame.data["skill_owner"])
    target = int(answers["seat"][0])
    host.set_mou_wusheng_target(owner, target)
    return None


MOU_WUSHENG_FLOW = SkillFlow(
    name="mou_wusheng",
    steps=(
        PickSeats(
            lo=1,
            hi=1,
            pool=_mou_wusheng_seat_pool,
            optional=False,
            key="seat",
        ),
    ),
    effect=_mou_wusheng_effect,
)
"""【武圣】②的第一步：选一名主公以外的其他角色（无主公 ⇒ 其他存活角色）。"""


def _mou_wusheng_candidates(state: GameState, ctx: Any, current: Any) -> Any:
    """【武圣】①：**每张手牌 × 三种【杀】**各一条候选（清单由"产物步"让玩家挑）。

    与【章武】同一构造器（`single_conversion`）：散装转化的产物按声明现算，塞不进 H 族
    静态 `target_type_id`。**声明 `virtual_type_ids` 是硬要件**：漏了它候选会在内部池里
    存在、界面上一条都点不到（章武票的实机报障）。
    """
    if ctx.card is not None or ctx.owner != ctx.subject:
        return current
    cards = tuple(state.player(ctx.subject).hand)
    if not cards:
        return current
    found = list(current)
    for product in _WUSHENG_PRODUCTS:
        found.extend(
            single_conversion(
                state,
                ctx,
                target_type_id=product,
                cards=cards,
                scopes=_WUSHENG_SCOPES,
            )
        )
    return tuple(found)


def _mou_wusheng_count_condition(host: Any, frame: Frame) -> bool:
    """「你对其使用【杀】」的**计数**闸（B2「使用时」；用户 2026-12-09 裁定）。

    只要求"这次使用是我、牌是【杀】族、目标含选定座位"——**不看【义绝】**：
    "使用后"在"指定目标时"之前，取消目标改不掉"这一刀已经用出去"这件事。
    ③ 的判据因此是"用了几张"，不是"生效了几张"。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    state = host.state
    target = state.player(int(owner)).mou_wusheng_target
    if target is None or not state.player(target).alive:
        return False
    card = frame.data.get("card")
    if card is None or not is_slash(behavior_for(card)):
        return False
    return target in tuple(int(seat) for seat in (frame.data.get("targets") or ()))


def _mou_wusheng_count(host: Any, frame: Frame) -> Control:
    """B2「使用时」：记一张（第三项的"用了几张"）；与"摸两张"分住两个时机。

    帧私有完成位**先落再记**：强制段挂起续跑会重入，不重记。
    """
    if frame.data.get(_WUSHENG_COUNTED):
        return None
    frame.data[_WUSHENG_COUNTED] = True
    host.note_mou_wusheng_slash(int(frame.data["skill_owner"]))
    return None


def _mou_wusheng_designate_condition(host: Any, frame: Frame) -> bool:
    """「你使用【杀】指定其为目标后」：这次使用是我、牌是【杀】族、目标含选定座位。

    **被【义绝】取消的座位不触发（只挡"摸两张"）**（用户 2026-12-08 窗口 1 报障的口径）：
    义绝写的是「你使用牌指定其为目标时，**取消之**」——指定那一刻就取消了，故这一座位的
    「指定其为目标**后**」时点不存在，武圣② 的摸两张不发生。
    ③ 的"用了几张"**不**受这条影响（2026-12-09 修订：计数挪到 B2「使用时」，
    取消目标改不掉"已经用出去"），见 :func:`_mou_wusheng_count_condition`。
    其它目标不受影响（Q6-A）：本条件只看**选定座位**这一位。
    """
    # **条件**里读 `MATCH_OWNER_KEY`（派发环求值条件时 `skill_owner` 还没写；那两个键由
    # `_enter_skill_keys` 在**回调前**才落，见 `catalog._run_item`）。
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    state = host.state
    target = state.player(int(owner)).mou_wusheng_target
    if target is None or not state.player(target).alive:
        return False
    if _yijue_cancel_active(state, int(owner), target):
        return False
    card = frame.data.get("card")
    if card is None or not is_slash(behavior_for(card)):
        return False
    return target in tuple(int(seat) for seat in (frame.data.get("targets") or ()))


def _mou_wusheng_draw_announce(state: GameState, frame: Frame) -> bool:
    """②效果 2 的摸牌要不要公告（`Hook.announce` 的谓词形态）。

    **这张【杀】本身就是我用【武圣】①转化出来的** ⇒ 不重复公告：转化候选被接受的那一刻
    引擎已经记过一次发动（`note_skill_activation`，同一个技能、同一瞬），再公告一次就是
    同一条语音连播两遍（用户 2026-12-08 报障"演出两遍"那条纪律）。
    普通【杀】/ 别的技能转出来的【杀】照常公告。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    card = frame.data.get("card")
    if owner is None or card is None or not getattr(card, "virtual_sources", ()):
        return True
    from .heroes import conversion_skill_ids

    return MOU_WUSHENG not in conversion_skill_ids(state, int(owner), card)


def _mou_wusheng_designate(host: Any, frame: Frame) -> Control:
    """指定其为目标后：**摸两张**（第二项；任何模式统一两张）。

    计数已挪到 B2「使用时」（:func:`_mou_wusheng_count`）：被【义绝】取消的那一刀照样
    计入③，但**不摸两张**——牌面写的是「指定其为目标**后**」，被取消的座位没有这个时点。
    帧私有完成位**先落再摸**：摸牌会内联派发"获得牌后"钩子并可能挂起，重入不重摸。
    """
    if frame.data.get(_WUSHENG_DRAWN):
        return None
    frame.data[_WUSHENG_DRAWN] = True
    owner = int(frame.data["skill_owner"])
    return host.draw_for_hand(frame, owner, 2)


def _mou_wusheng_range_exempt(state: GameState, ctx: Any, current: Any) -> Any:
    """效果 1（距离）：我对其使用【杀】**无距离限制**（只跳过距离两条判据）。"""
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    if not is_slash(behavior_for(ctx.card)):
        return current
    target = state.player(ctx.subject).mou_wusheng_target
    if target is None or not state.player(target).alive:
        return current
    return (*current, target)


def _mou_wusheng_count_exempt(state: GameState, ctx: Any, current: Any) -> Any:
    """效果 1（次数）：这一次使用的目标集合 ⊆ {其} ⇒ 不受次数上限。"""
    if ctx.owner != ctx.subject or not ctx.use_targets or ctx.card is None:
        return current
    if not is_slash(behavior_for(ctx.card)):
        return current
    target = state.player(ctx.subject).mou_wusheng_target
    if target is None or not state.player(target).alive:
        return current
    if any(int(seat) != target for seat in ctx.use_targets):
        return current
    return True


def _mou_wusheng_target_pool(state: GameState, ctx: Any, current: Any) -> Any:
    """效果 3：对其使用三张【杀】之后，**把它从我使用【杀】的目标池里剔掉**（只收窄）。"""
    if ctx.owner != ctx.subject or ctx.card is None:
        return current
    if not is_slash(behavior_for(ctx.card)):
        return current
    player = state.player(ctx.subject)
    target = player.mou_wusheng_target
    if target is None or player.mou_wusheng_slash_count < _WUSHENG_LOCK_AFTER:
        return current
    return tuple(seat for seat in current if int(seat) != target)


def _mou_wusheng_source_filter(
    state: GameState, seat: int, product: str, sources: tuple[int, ...]
) -> bool:
    """【武圣】① 的 E2 来源谓词：**一张、在手牌**（产物 = 普通 / 火 / 雷【杀】三种）。

    与 :func:`_mou_wusheng_candidates` 同一份来源池（``state.player.hand``）；没有这一条，
    它与【龙胆】/【武圣】一类同产物单源转化同座时（化身 / 附随技能）会互相认领。
    """
    del product
    return len(sources) == 1 and source_available(
        state, (int(sources[0]),), state.player(int(seat)).hand
    )


_MOU_WUSHENG_DEF = SkillDef(
    skill_id=MOU_WUSHENG,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.PHASE_PLAY_START,
            flow=MOU_WUSHENG_FLOW,
            condition=_mou_wusheng_condition,
        ),
        # ③ 的"用了几张"计数落在 B2「使用时」（用户 2026-12-09 裁定）：它在「指定目标时」之前，
        # 被【义绝】取消的那一刀**也算**——否则义绝之后永远满不了三张，目标永远留在目标池里。
        Hook(
            Timing.USE_ON_USE,
            handler=_mou_wusheng_count,
            condition=_mou_wusheng_count_condition,
            forced=True,
        ),
        # 「指定其为目标后你摸两张」——牌面没有「可以」⇒ 强制段（不问）。
        # `announce=True`：强制段默认静默，用户 2026-12-08 窗口 1 点名"②效果 2 摸牌时也要
        # 演出（语音 + 墨字）" ⇒ 这一钩子运行即公告一次（`skill_events_after` 通道 ②）。
        Hook(
            Timing.USE_AFTER_DESIGNATE_TARGET,
            handler=_mou_wusheng_designate,
            condition=_mou_wusheng_designate_condition,
            forced=True,
            announce=_mou_wusheng_draw_announce,
        ),
    ),
    modifiers=(
        Modifier(ModifierPoint.CANDIDATES, _mou_wusheng_candidates),
        Modifier(ModifierPoint.TARGET_RANGE_EXEMPT, _mou_wusheng_range_exempt),
        Modifier(ModifierPoint.COUNT_EXEMPT, _mou_wusheng_count_exempt),
        Modifier(ModifierPoint.TARGET_POOL, _mou_wusheng_target_pool),
    ),
    virtual_type_ids=_WUSHENG_PRODUCTS,
    virtual_source_filter=_mou_wusheng_source_filter,
    requirement=(
        "①你可以将一张手牌当任意一种【杀】使用或打出；②出牌阶段开始时，你可以选择一名"
        "主公以外的其他角色，然后你获得以下效果直至此阶段结束：1.你对其使用【杀】无距离"
        "无次数限制；2.你使用【杀】指定其为目标后，你摸两张牌；3.你对其使用三张【杀】后，"
        "其不再成为你使用【杀】指定的目标"
    ),
    step_requirements={"seat": "选择一名主公以外的其他角色"},
)
"""【武圣】：散装三产物转化（`CANDIDATES`）+ 阶段钩子 + 三条连续型修饰器。

**一条声明装齐**：①②必须同一条 `SkillDef`（同 id 的两条会被 `CATALOG` 的字典推导静默
覆盖，见 shapes §3.9）；转化那一半走 `CANDIDATES`（章武形状），②的选定角色住
`Player.mou_wusheng_target`（用户 2026-12-08 裁 Q4）。
"""

_YIJUE_USED_SHIFT = 150
"""【义绝】"本局每个角色限一次"的**已触发**座位掩码起点（8 位，座位 0..7）。

作用域 = **整局**（用户 2026-12-08 口径；官方移动版文本「本局游戏每名角色限一次」）⇒ 住
技能位段、回合末**不清**；失去技能时随实例 `prune_skill_state` 清掉。
"""

_YIJUE_CANCEL_SHIFT = 158
"""【义绝】"直至本回合结束取消其为目标"的**本回合**座位掩码起点（8 位）。

与 :data:`_YIJUE_USED_SHIFT` 分列：这一格**回合末清**（`TURN_END` 簿记段）。
"""

_YIJUE_USED_MASK = 0xFF << _YIJUE_USED_SHIFT
"""「本局已触发」掩码（8 个座位）。"""

_YIJUE_CANCEL_MASK = 0xFF << _YIJUE_CANCEL_SHIFT
"""「本回合取消」掩码（8 个座位）。"""


def _yijue_key(state: GameState, seat: int) -> str | None:
    """``seat`` 的【义绝】实例键（含失效：失效 ≠ 失去）。"""
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == MOU_YIJUE:
            return instance_key(instance)
    return None


def _yijue_flags(state: GameState, seat: int) -> int:
    key = _yijue_key(state, seat)
    if key is None:
        return 0
    return int(state.skill_state.get(key, 0))


def _yijue_used(state: GameState, owner: int, target: int) -> bool:
    return bool(
        (_yijue_flags(state, owner) >> _YIJUE_USED_SHIFT) & (1 << target)
    )


def yijue_recorded_seats(state: GameState, owner: int) -> tuple[int, ...]:
    """【义绝】**整局已记录**的座位（升序）。

    公开读口，只读技能位段：网页座位的「义绝：N」标签读它（``sgs_web.projection`` 的
    ``BADGE_PROVIDERS``），悬浮说明里的名字也由调用方按座位自己取。
    """
    flags = _yijue_flags(state, owner)
    return tuple(
        seat
        for seat in range(len(state.players))
        if (flags >> _YIJUE_USED_SHIFT) & (1 << seat)
    )


def _yijue_cancel_active(state: GameState, owner: int, target: int) -> bool:
    return bool(
        (_yijue_flags(state, owner) >> _YIJUE_CANCEL_SHIFT) & (1 << target)
    )


def _yijue_set_flag(state: GameState, owner: int, shift: int, target: int) -> None:
    key = _yijue_key(state, owner)
    if key is None:  # pragma: no cover - 条件已挡（实例在才有触发）
        return
    state.skill_state[key] = int(state.skill_state.get(key, 0)) | (
        (1 << target) << shift
    )


def _yijue_mark_used(state: GameState, owner: int, target: int) -> None:
    _yijue_set_flag(state, owner, _YIJUE_USED_SHIFT, target)


def _yijue_mark_cancel(state: GameState, owner: int, target: int) -> None:
    _yijue_set_flag(state, owner, _YIJUE_CANCEL_SHIFT, target)


def _yijue_clear_cancel(state: GameState, owner: int) -> None:
    """清"本回合取消"掩码（回合末）；整局"已触发"位**不动**。"""
    key = _yijue_key(state, owner)
    if key is None:
        return
    remaining = int(state.skill_state.get(key, 0)) & _YIJUE_USED_MASK
    if remaining:
        state.skill_state[key] = remaining
    else:
        state.skill_state.pop(key, None)


def _yijue_final_amount(state: GameState, frame: Frame) -> int:
    """本次伤害的**最终数值**（过完四段修饰器链；与【驭雳】② 同一读法）。

    `DAMAGE_TAKE` 在 `damage_finalize_amount` **之前**，故这里替它算一次——同一个共享
    读口（`damage_amount`）、同一条修饰器链，不另写一份判据。
    """
    return damage_amount(
        state,
        source=frame.data.get("source"),
        target=int(frame.data["target"]),
        card=frame.data.get("channel"),
        base=int(frame.data.get("amount", 0)),
        chain=bool(frame.data.get("chain")),
        deal_bonus=int(frame.data.get("deal_bonus", 0)),
        nature=frame.data.get("nature"),
    )


def _yijue_condition(host: Any, frame: Frame) -> bool:
    """「一名其他角色于**你的回合内**受到**你造成的**伤害时，若此伤害会令其进入濒死状态」。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    state = host.state
    if state.turn_seat != owner:
        return False
    if frame.data.get("source") != owner:
        return False
    target = frame.data.get("target")
    if target is None or int(target) == owner:
        return False
    target = int(target)
    if not state.player(target).alive:
        return False
    if has_tag(frame, Tag.PREVENTED):
        return False
    if _yijue_used(state, owner, target):
        return False
    amount = _yijue_final_amount(state, frame)
    # 护甲先吸收：扣完护甲后剩余的伤害 ≥ 体力 ⇒ 会进入濒死。
    return amount > 0 and amount >= state.player(target).hp + state.player(target).armor


def _yijue_prevent(host: Any, frame: Frame) -> None:
    """防止这次伤害（数值减 0、事件仍在），并记"本局已触发"与"本回合取消"两枚座位位。"""
    owner = int(frame.data["skill_owner"])
    target = int(frame.data["target"])
    add_tag(frame, Tag.PREVENTED)
    _yijue_mark_used(host.state, owner, target)
    _yijue_mark_cancel(host.state, owner, target)


def _yijue_cancel_condition(host: Any, frame: Frame) -> bool:
    """「你使用牌指定其为目标时」：这次使用是我、目标里有本回合被取消的座位。

    时机 = ``USE_DESIGNATE_TARGET``（B3；用户 2026-12-09 裁定「指定目标时」，不再挂 B5）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    if frame.data.get("card") is None:
        return False
    for target in frame.data.get("targets") or ():
        if _yijue_cancel_active(host.state, int(owner), int(target)):
            return True
    return False


def _yijue_cancel(host: Any, frame: Frame) -> None:
    """**A 层**（目标级无效）：牌照常指定、轮到该目标时终止结算；**其它目标不受影响**。"""
    owner = int(frame.data["skill_owner"])
    targets = tuple(
        int(target)
        for target in (frame.data.get("targets") or ())
        if _yijue_cancel_active(host.state, owner, int(target))
    )
    if targets and not frame.data.get("_yijue_cancelled"):
        frame.data["_yijue_cancelled"] = True
        mark_targets_ineffective(frame, targets)


def _yijue_turn_end_condition(host: Any, frame: Frame) -> bool:
    owner = frame.data.get(MATCH_OWNER_KEY)
    return owner is not None and host.state.turn_seat == int(owner)


def _yijue_turn_end(host: Any, frame: Frame) -> None:
    """「直至本回合结束」的右界：清"本回合取消"掩码（簿记段、不问、不公告）。"""
    _yijue_clear_cancel(host.state, int(frame.data[MATCH_OWNER_KEY]))


_MOU_YIJUE_DEF = SkillDef(
    skill_id=MOU_YIJUE,
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # `announce=True`：锁定技的强制段默认静默，用户 2026-12-08 窗口 1 点名"义绝防止
        # 伤害时也要演出（语音 + 墨字）" ⇒ 这一钩子运行即公告一次。取消段 / 回合末簿记段
        # **不**公告（前者不是"防止"，后者是纯簿记）。
        Hook(
            Timing.DAMAGE_TAKE,
            condition=_yijue_condition,
            handler=_yijue_prevent,
            forced=True,
            announce=True,
        ),
        # 「取消之」落在 B3「指定目标时」（用户 2026-12-09 裁定；牌面逐字就是"指定其为目标时"）：
        # 语义不变（目标级无效、其它目标不受影响），写入随 `use_push_resolve` 继承进 RESOLVE 帧。
        Hook(
            Timing.USE_DESIGNATE_TARGET,
            condition=_yijue_cancel_condition,
            handler=_yijue_cancel,
            forced=True,
        ),
        Hook(
            Timing.TURN_END,
            condition=_yijue_turn_end_condition,
            handler=_yijue_turn_end,
            forced=True,
            bookkeeping=True,
        ),
    ),
    requirement=(
        "锁定技，当一名其他角色于你的回合内受到你造成的伤害时，若此伤害会令其进入濒死状态，"
        "则你防止之（每名角色限一次）。若如此做，直至本回合结束，你使用牌指定其为目标时，取消之"
    ),
    # 座位常驻标签「义绝：N」（用户 2026-12-08 窗口 1 点名要组件）：声明 ⇔ 登记强相等，
    # 数据构造器在 `sgs_web.projection.BADGE_PROVIDERS`。
    badge=BadgeKind.WINDOW,
)
"""【义绝】：`DAMAGE_TAKE` 防止（锁定、不问）+ 目标级无效（`mark_targets_ineffective`）+
`TURN_END` 清"本回合取消"位。"""


def mou_guanyu_skill_definitions() -> tuple[SkillDef, ...]:
    """谋关羽住本模块的两条（【武圣】【义绝】）。"""
    return (_MOU_WUSHENG_DEF, _MOU_YIJUE_DEF)

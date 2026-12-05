r"""谋攻篇-能包·谋诸葛瑾【缓释】【弘援】【明哲】（zhugejin-sp-mou 票 02）。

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

from sgs.data import Category, ChargeDecl, SkillType, card_category, hero_skill_id
from sgs.effects import CarrierKind
from sgs.resolution import Control, Frame
from sgs.state import GameState, RejudgeSource, Zone
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
    Hook,
    RejudgeOriginal,
    SkillDef,
    charge_capability,
    mark_round_skill_used,
    round_skill_uses,
)
from .flow import PickOption, PickSeats, SkillFlow
from .move_after import gains_card, loses_card, move_event

__all__ = [
    "HUANSHI",
    "HONGYUAN",
    "MINGZHE",
    "MOU_ZHUGEXIN",
    "mou_gong_neng_skill_definitions",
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
"""帧私有：② 的 1 点已经付掉（挂起续跑不重复花）。"""

_HONGYUAN_LOSS_DRAWN = "hongyuan_loss_drawn"
"""帧私有：② 的摸两张已经结算（重入不重摸）。"""

_HONGYUAN_GAIN_PAID = "hongyuan_gain_paid"
"""帧私有：① 的 1 点已经付掉。"""

_HONGYUAN_GAIN_DRAWN = "hongyuan_gain_drawn"
"""帧私有：① 里已经摸过的座位（逐座摸牌逐个走，重入不重摸）。"""

_HONGYUAN_VICTIM = "hongyuan_victim"
"""帧私有：② 里那位失去牌的角色（首跑定格，重入不再读移动载荷）。"""


_HONGYUAN_CHARGE = ChargeDecl(x=1, y=3, cost=1)
"""蓄力技（1/3）：初值 1 点、为座位上限贡献 3 点、每条子句消耗 1 点（数据侧逐值对账）。"""


def _hongyuan_cost() -> int:
    """本技能一次消耗几点（声明的唯一定义 = :data:`_HONGYUAN_CHARGE`）。"""
    return _HONGYUAN_CHARGE.cost


def _hongyuan_pool_ok(host: Any, owner: int) -> bool:
    """付得起吗：池 ≥ 本技能声明的消耗（付不起 ⇒ 连确认步都不发）。"""
    pool = host.charge_pool(owner)
    return pool is not None and pool.can_pay(_hongyuan_cost())


def _hongyuan_loss_condition(host: Any, frame: Frame) -> bool:
    """② 「当一名**其他**角色一次性失去至少两张牌时」：一次移动里失去 ≥2 张的**别人**。

    ``loses_card`` 是失去的唯一判据（手牌 / 装备区离开，去向不限）；「其他角色」= 移动的
    来源座位不是持有者本人；「一次性」= **同一条** ``MoveEvent`` 的 ``cards`` 张数 ≥ 2
    （同一次移动 = 一次性，引擎已按批记录）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    # 已阵亡者不再发动（「死亡时技能窗口」只放开死者**自己的死亡时技能**；弘援不是）。
    # 少了这一条，死亡清区那一串移动会让死者的钩子去问一个已经死掉的应答者（引擎拒答
    # ⇒ 流水线拿到取消态）——AI 扫 seed 173 的崩溃就是它。
    if not host.state.player(int(owner)).alive:
        return False
    move = move_event(frame)
    if move is None:
        return False
    loser = move.from_zone.seat
    if loser is None or int(loser) == int(owner):
        return False
    if not loses_card(move, int(loser)) or len(move.cards) < 2:
        return False
    return _hongyuan_pool_ok(host, int(owner))


def _hongyuan_gain_condition(host: Any, frame: Frame) -> bool:
    """① 「当**你**一次性获得至少两张牌时」：进入持有者手牌的一次移动有 ≥2 张。

    ``gains_card`` 是获得的唯一判据（来源不限：摸牌也算，票 24 的 Q1）。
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
    if not gains_card(move, int(owner)) or len(move.cards) < 2:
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
    """提交点：② 先付 1 点，再令失去牌的那名角色摸**两张**（牌面固定 2 张，无选项步）。

    支付与摸牌各一个帧私有位：摸牌会内联派发「获得牌后」的钩子并挂起，重入既不重付也不
    重摸。失去牌的角色在途中阵亡 ⇒ 不摸（G11），仍算付过点。
    """
    del answers
    owner = int(frame.data["skill_owner"])
    victim = frame.data.get(_HONGYUAN_VICTIM)
    if victim is None:
        move = move_event(frame)
        if move is None or move.from_zone.seat is None:
            return None
        victim = int(move.from_zone.seat)
        frame.data[_HONGYUAN_VICTIM] = victim
    if not frame.data.get(_HONGYUAN_LOSS_PAID):
        frame.data[_HONGYUAN_LOSS_PAID] = True
        if not host.spend_charge(frame, owner, _hongyuan_cost()):
            return None
        _announce_hongyuan(host, owner)
    if frame.data.get(_HONGYUAN_LOSS_DRAWN):
        return None
    if not host.state.player(victim).alive:
        frame.data[_HONGYUAN_LOSS_DRAWN] = True
        return None
    result = host.draw_for_hand(frame, victim, 2)
    if result == "stay":
        return "stay"
    frame.data[_HONGYUAN_LOSS_DRAWN] = True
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
        if not host.spend_charge(frame, owner, _hongyuan_cost()):
            return None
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
            condition=_hongyuan_loss_condition,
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

    失去判据 = :func:`loses_card`（手牌 / 装备区离开，去向不限）；「回合外」= 这次失去牌不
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


def _mingzhe_has_non_basic(state: GameState, frame: Frame) -> bool:
    """「你失去的牌中有**非基本牌**」：本次移动的每张牌按数据层的类别判（基本 / 锦囊 / 装备）。"""
    move = move_event(frame)
    if move is None:
        return False
    return any(
        card_category(state.pack_id, state.card(int(card.card_id)).type)
        is not Category.BASIC
        for card in move.cards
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
        if _mingzhe_has_non_basic(state, frame):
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


MOU_GONG_NENG_SKILL_DEFS: tuple[SkillDef, ...] = (
    _HUANSHI_DEF,
    _HONGYUAN_DEF,
    _MINGZHE_DEF,
)
"""谋诸葛瑾的三条技能（顺序 = 数据文件里的技能顺序）。"""


def mou_gong_neng_skill_definitions() -> tuple[SkillDef, ...]:
    """谋攻篇-能包的技能定义（由 :data:`sgs.skills.CATALOG` 末尾并入）。"""
    return MOU_GONG_NENG_SKILL_DEFS

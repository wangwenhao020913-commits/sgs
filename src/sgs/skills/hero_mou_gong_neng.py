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

from sgs.data import Category, ChargeDecl, SkillType, card_category, hero_skill_id
from sgs.effects import (
    CarrierKind,
    Modifier,
    ModifierContext,
    ModifierPoint,
    behavior_for,
    is_slash,
)
from sgs.resolution import Control, Frame
from sgs.state import (
    GameState,
    MoveReason,
    Pass,
    RejudgeSource,
    SelectionSpec,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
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
from .flow import PickOption, PickSeats, SkillFlow
from .move_after import gains_card, loses_card, move_event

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

    ``loses_card`` 是失去的唯一判据（2026-12-08 专有规则：牌**真正离开**其手牌 / 装备区
    才算，上装备 / 使用装备牌不算）；「其他角色」= 移动的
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
        if not host.spend_charge(frame, owner, amount):
            return None
        frame.data[_YC_PAID_KEY] = True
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


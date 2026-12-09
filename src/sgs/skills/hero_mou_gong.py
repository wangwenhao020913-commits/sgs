r"""谋攻篇-同包·谋刘赪（mou-gong-tong 票 01）：【掠影】【莺舞】。

数据面住 ``heroes.mou_gong_tong.json``（``pack_id = mou_gong_tong``）。牌面（用户
``技能.txt`` = **OL 现行文本**，逐字；移动版官网把「出牌阶段内」写在整条技能开头，差异
按账本「技能文本以 OL 现行为准」只登记、不实现）：

    掠影
      ①当你使用【杀】结算结束后，若你的“椎”标记数不小于2，你移去2个“椎”标记，你摸一张牌，
        然后可以视为使用一张【过河拆桥】；
      ②出牌阶段限两次，当你使用【杀】指定其他角色为目标时，你获得1个“椎”标记。

    莺舞
      ①当你使用非伤害类普通锦囊牌结算结束后，若你的“椎”标记数不小于2，你移去2个“椎”标记，
        你摸一张牌，然后你可以视为使用一张无次数限制的【杀】；
      ②出牌阶段限两次，当你使用非伤害类普通锦囊牌指定一名角色为目标时，若你拥有技能“掠影”，
        你获得1个“椎”标记。

读法（票 01 §0 / §2.1 / §3.1 的逐条依据）：

- 「出牌阶段限两次」⇒ **只在自己的出牌阶段**、每阶段至多 2 次发动（2022 规则集第二章
  L81：时机 = 出牌阶段的空闲时间点，条件 = 本阶段发动次数 < X；与账本「界【渐营】② 只在
  持有者自己的出牌阶段内」同一口径）。故 ② 的条件自己写 ``is_own_play_phase``——
  ``reset_phase_skill_state`` 是 key-agnostic 的，它**不**区分"谁的出牌阶段"。
- 牌面没有「可」⇒ 触发段**强制**（2022 第二章 L147：「关键是要找是否有『可』这个字」），
  只有「然后可以视为使用…」那一段有放弃出口（用户裁定「可以 = 该句效果必含放弃」）。
- ② 是**逐目标**触发（用户 2026-11-21 裁定：「一名目标=1个标记，两名目标=发动两次=2个标记，
  大于两名目标=发动两次=2个标记」）⇒ 一次使用按**目标数**折算 min(N, 剩余额度) 次发动。
- 时机：② 是「指定目标**时**」（规则 §17.4 的 ①，`USE_DESIGNATE_TARGET`；不是铁骑 / 烈弓
  用的「指定目标后」③）；① 是「使用结算结束后」（`RESOLVE_AFTER_END`，每次使用恰一次）。
- 「非伤害类普通锦囊牌」按 2022 第三章 L66 的**官方牌名名单**判（不是"这张牌实际会不会
  造成伤害"——数据层的锦囊效果是一整个不透明 ``CallOp``，静态推不出来）。
- 「无次数限制」= **② 档**（规则 §17.2 L1667–L1692 的旧"无次数限制"：**达到上限后仍可
  使用、但照常计入次数**）。用户 2026-11-21 裁定推翻本票原先的 Q8 = A（那取的是 2022 合并后
  的 ③ 档"也不消耗次数"）⇒ 产物【杀】走 ``start_use(..., counts=True)``（缺省），"越过上限"
  由"技能自己发起的使用不查 ``check_count``"保证。
- 「若你拥有技能『掠影』」= **实例还在**（2022 第三章 L27；失效仍算拥有，失去才不算）。

「椎」标记（账本「标记（marker）机制」）：两条技能都以**掠影**为 ``source_skill_id``
⇒ 单一池（票 01 的 Q3 = A）：UI 上是一条 ``椎×N``，失去【掠影】时整池清空、失效不动。
「出牌阶段限两次」的计数复用 ``catalog`` 的每阶段计数位段（bit 32..35，与界顾雍移动版
【慎行】同一段、同一复位点），按**实例键**分桶 ⇒ 两条技能的计数互不串。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Category, Color, SkillType, card_category, hero_skill_id
from sgs.effects import (
    CarrierKind,
    behavior_for,
    check_targets,
    is_own_play_phase,
    is_slash,
)
from sgs.state import GameState, MoveReason, Pass, SelectionSpec, Zone, ZoneRef
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
    Hook,
    SkillDef,
    _PHASE_USE_MASK,
    _PHASE_USE_SHIFT,
    instance_key,
    resolve_instances,
)
# 谋夏侯惇【刚烈】复用同族的三件判据（mou-xiahoudun 票 01：不抄第二份"无来源 ⇒ 不触发"）：
# 受伤者自校、可结算来源、无渠道牌的 1 点伤害子帧。`hero_mou_gong_neng.py` 已有同姿态的
# 跨模块私有 import（它取 `_slash_damage_target`），不是本模块新开的先例。
from .damage_after import _ganglie_source, _hurt_owner, _push_ganglie_damage
from .move_after import discard_loss, lost_cards, move_event
from .virtual import pure_virtual_card

__all__ = [
    "LVEYING",
    "MARKER",
    "YINGWU",
    "mou_gong_tong_skill_definitions",
]

LVEYING = hero_skill_id("mou_liucheng", "lveying")
"""谋刘赪【掠影】的全限定技能 id（也是「椎」标记的**唯一来源**）。"""

YINGWU = hero_skill_id("mou_liucheng", "yingwu")
"""谋刘赪【莺舞】的全限定技能 id。"""

MARKER = "椎"
"""标记名（两条技能共用的池）。"""

PHASE_LIMIT = 2
"""「出牌阶段限两次」的那个 2。"""

DISMANTLEMENT = "dismantlement"
"""【掠影】① 的产物牌名【过河拆桥】（纯虚拟牌，无来源实体牌）。"""

SLASH = "slash"
"""【莺舞】① 的产物牌名【杀】。"""

_DAMAGE_TRICKS = frozenset(
    {
        # 2022 规则集第三章 L66 的官方名单（伤害类锦囊牌 = 牌名为以下这些牌的牌的集合）。
        # 本仓现有牌面数据只覆盖前四项里的四项；奇正相生 / 火烧连营 / 水淹七军 / 出其不意 /
        # 趁火打劫 尚无牌堆数据 —— 将来加牌时必须把它们登记进本集合（`tests/test_card_family_sites`
        # 的"新牌族必须登记"同一条纪律）。
        "duel",  # 决斗
        "fire_attack",  # 火攻
        "barbarian_invasion",  # 南蛮入侵
        "arrow_barrage",  # 万箭齐发
    }
)
"""**伤害类**普通锦囊的牌名 id 集合（官方名单的落地）。"""

# 帧私有游标（每个"已付 / 已问 / 已发起"一个）：钩子挂起重入时不重做、也不漏做。
_SPENT = "mou_spent"
"""这次发动已经移去 2 个「椎」标记。"""

_DREW = "mou_drew"
"""这次发动已经摸过那一张牌。"""

_OPTION = "mou_option"
"""「是否视为使用」那一问的答案（``""`` = 放弃；续跑不重问）。"""

_TARGET = "mou_target"
"""选中的目标座位（续跑不重问）。"""

_USED = "mou_used"
"""虚拟牌已经发起（重入不重复 ``start_use``）。"""


# ---------------------------------------------------------------------------
# 「椎」标记与每阶段计数
# ---------------------------------------------------------------------------


def _marker_count(state: GameState, seat: int) -> int:
    """``seat`` 身上名字为「椎」的标记**合计**（不按来源过滤：Q3 = A 时只有一条，Q3 = B
    时也是"读合计"——牌面写的是"你的『椎』标记数"，不是"某条技能产生的"）。"""
    return sum(int(marker.count) for marker in state.player(seat).markers if marker.name == MARKER)


def _possesses(state: GameState, seat: int, skill_id: str) -> bool:
    """``seat`` **拥有** ``skill_id`` 这条技能吗：【莺舞】② 的「若你拥有技能『掠影』」。

    ``resolve_instances`` 已经减掉 ``lost_skills``，故这里要的是
    ``include_suppressed=True``（**失效 ≠ 失去**：失效仍算拥有，见 GLOSSARY「技能失效」）。
    """
    return any(
        instance.owner == seat and instance.skill_id == skill_id
        for instance in resolve_instances(state, include_suppressed=True)
    )


def _phase_uses(state: GameState, seat: int, skill_id: str) -> int:
    """本出牌阶段该实例已经发动几次（``catalog._PHASE_USE_MASK`` 的 4 位计数位段）。

    位段与界顾雍移动版【慎行】共用：``reset_phase_skill_state`` 按同一掩码复位，而
    ``skill_state`` 按**实例键**分桶 ⇒ 两条技能各数各的，互不串。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == skill_id:
            flags = state.skill_state.get(instance_key(instance), 0)
            return (flags & _PHASE_USE_MASK) >> _PHASE_USE_SHIFT
    return 0


def _mark_phase_use(state: GameState, seat: int, skill_id: str) -> None:
    """给实例的每阶段计数 +1（实例不在 ⇒ 零动作；上限 15 = 位段宽）。"""
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == skill_id:
            key = instance_key(instance)
            flags = state.skill_state.get(key, 0)
            used = (flags & _PHASE_USE_MASK) >> _PHASE_USE_SHIFT
            capped = min(used + 1, 0b1111)
            state.skill_state[key] = (flags & ~_PHASE_USE_MASK) | (capped << _PHASE_USE_SHIFT)
            return


# ---------------------------------------------------------------------------
# 牌型判据
# ---------------------------------------------------------------------------


def _is_ordinary_trick(state: GameState, card: Any) -> bool:
    """「普通锦囊牌」= 大类是锦囊 ∧ **非延时**（转化 / 虚拟牌按产物牌型判）。"""
    if card_category(state.pack_id, card.type) is not Category.TRICK:
        return False
    return not behavior_for(card).is_delayed


def _is_non_damage_trick(state: GameState, card: Any) -> bool:
    """「非伤害类普通锦囊牌」= 普通锦囊 ∧ 牌名不在官方伤害类名单里（2022 第三章 L66）。"""
    return _is_ordinary_trick(state, card) and card.type not in _DAMAGE_TRICKS


# ---------------------------------------------------------------------------
# ② 的半边：逐目标折算的「获得 1 个椎标记」（强制段，无询问）
# ---------------------------------------------------------------------------


def _owned_marker_targets(frame: Any, owner: int, *, others_only: bool) -> tuple[int, ...]:
    """这一次使用的目标里**算数**的那几个座位（座位序即派发序）。

    【掠影】② 写「指定**其他角色**为目标」⇒ 排除自己；【莺舞】② 写「指定一名角色」⇒
    含自己（默认读法（二）①）。
    """
    targets = tuple(int(seat) for seat in frame.data.get("targets", ()))
    if not others_only:
        return targets
    return tuple(seat for seat in targets if seat != owner)


def _gain_marker_condition(host: Any, frame: Any, skill_id: str, *, others_only: bool) -> bool:
    """② 的共同条件：**自己的**出牌阶段 ∧ 额度未满 ∧ 是自己的这张牌 ∧ 有算数的目标。

    目标侧的牌型判据由 :func:`_lveying_target_condition` / :func:`_yingwu_target_condition`
    补（【杀】/ 非伤害类普通锦囊 + 后者的"拥有掠影"）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    if frame.data.get("source") != owner:
        return False
    if not is_own_play_phase(host.state, owner):
        return False
    if _phase_uses(host.state, owner, skill_id) >= PHASE_LIMIT:
        return False
    return bool(_owned_marker_targets(frame, owner, others_only=others_only))


def _lveying_target_condition(host: Any, frame: Any) -> bool:
    """【掠影】②：自己使用【杀】指定其他角色为目标时（指定目标**时**，规则 §17.4 的 ①）。"""
    card = frame.data.get("card")
    if card is None or not is_slash(behavior_for(card)):
        return False
    return _gain_marker_condition(host, frame, LVEYING, others_only=True)


def _yingwu_target_condition(host: Any, frame: Any) -> bool:
    """【莺舞】②：自己使用**非伤害类普通锦囊牌**指定一名角色为目标时，且**拥有**「掠影」。"""
    card = frame.data.get("card")
    if card is None or not _is_non_damage_trick(host.state, card):
        return False
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or not _possesses(host.state, int(owner), LVEYING):
        return False
    return _gain_marker_condition(host, frame, YINGWU, others_only=False)


def _gain_markers(host: Any, frame: Any, skill_id: str, *, others_only: bool) -> Any:
    """提交点：按目标数折算，**逐个** ``add_marker(count=1)``（每次发动一条 delta）。

    折算 = ``min(目标数, 2 − 本阶段已发动次数)``（用户裁定：一名目标 = 1 次、两名 = 2 次、
    > 两名也只结算 2 次）。**不发询问**（牌面无「可」）⇒ 声明成「簿记段」：不撑"先结哪
    一条"的面。帧私有游标记住"这一帧已经加过"，挂起重入不重复加。
    """
    done_key = f"mou_gained:{skill_id}"
    if frame.data.get(done_key):
        return None
    state = host.state
    owner = int(frame.data[MATCH_OWNER_KEY])
    remaining = PHASE_LIMIT - _phase_uses(state, owner, skill_id)
    targets = _owned_marker_targets(frame, owner, others_only=others_only)
    frame.data[done_key] = True
    for _seat in targets[: max(0, remaining)]:
        host.add_marker(
            frame,
            owner,
            name=MARKER,
            source_seat=owner,
            source_skill_id=LVEYING,
            description="移去2个，摸一张牌，然后可以视为使用一张牌",
        )
        _mark_phase_use(state, owner, skill_id)
    return None


def _lveying_gain(host: Any, frame: Any) -> Any:
    return _gain_markers(host, frame, LVEYING, others_only=True)


def _yingwu_gain(host: Any, frame: Any) -> Any:
    return _gain_markers(host, frame, YINGWU, others_only=False)


# ---------------------------------------------------------------------------
# ① 的半边：移去 2 个 → 摸 1 张 →（可以）视为使用一张牌（强制段 + 一个放弃出口）
# ---------------------------------------------------------------------------


def _spent_marker_condition(host: Any, frame: Any, skill_id: str) -> bool:
    """① 的共同条件：自己的这张牌结算结束 ∧ 「椎」≥ 2。

    阶段**不锁**（OL 文本的 ① 没有「出牌阶段内」；移动版的差异见模块头注）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    if frame.data.get("source") != owner:
        return False
    if not _possesses(host.state, owner, skill_id):
        return False
    return _marker_count(host.state, owner) >= PHASE_LIMIT


def _lveying_finish_condition(host: Any, frame: Any) -> bool:
    """【掠影】①：自己使用的【杀】结算结束后。"""
    card = frame.data.get("card")
    if card is None or not is_slash(behavior_for(card)):
        return False
    return _spent_marker_condition(host, frame, LVEYING)


def _yingwu_finish_condition(host: Any, frame: Any) -> bool:
    """【莺舞】①：自己使用的非伤害类普通锦囊牌结算结束后。"""
    card = frame.data.get("card")
    if card is None or not _is_non_damage_trick(host.state, card):
        return False
    return _spent_marker_condition(host, frame, YINGWU)


def _finish_effect(
    host: Any, frame: Any, *, product: str, counts: bool, ask_id: str, option_id: str
) -> Any:
    """① 的段机：移去 2 个「椎」→ 摸一张牌 → 可以视为使用一张 ``product``。

    段序是牌面的"然后"：先付（强制、不可放弃）、再摸、最后才问"可以视为使用"。四个帧私有
    游标各自守住一段——``draw_for_hand`` 会内联派发"获得牌后"的钩子而挂起，``start_use``
    会开出整条使用链（含无懈窗口），两处都必须 ``"stay"`` 原样透传。
    """
    state = host.state
    owner = int(frame.data[MATCH_OWNER_KEY])
    if frame.data.get(_USED):
        return None
    if not frame.data.get(_SPENT):
        if _marker_count(state, owner) < PHASE_LIMIT:
            return None
        host.remove_marker(
            frame,
            owner,
            name=MARKER,
            source_seat=owner,
            source_skill_id=LVEYING,
            count=PHASE_LIMIT,
        )
        frame.data[_SPENT] = True
    if not frame.data.get(_DREW):
        control = host.draw_for_hand(frame, owner, 1)
        if control == "stay":
            return "stay"
        frame.data[_DREW] = True
    card = pure_virtual_card(state, product)
    option = frame.data.get(_OPTION)
    if option is None:
        # 没有合法目标 ⇒ 这一问整段不出现（强制段照做：标记已移去、牌已摸）。
        if not check_targets(state, owner, card):
            frame.data[_USED] = True
            return None
        answer = host.ask_option(
            frame,
            owner,
            Timing.RESOLVE_AFTER_END,
            skill_id=f"{ask_id}:use",
            options=(option_id,),
            optional=True,
        )
        if host.suspended(answer):
            return "stay"
        option = "" if isinstance(answer, Pass) else str(answer.choice)
        frame.data[_OPTION] = option
    if not option:
        frame.data[_USED] = True
        return None
    pool = check_targets(state, owner, card)
    seat = frame.data.get(_TARGET)
    if seat is None:
        if not pool:
            frame.data[_USED] = True
            return None
        answer = host.ask_option(
            frame,
            owner,
            Timing.RESOLVE_AFTER_END,
            skill_id=f"{ask_id}:target",
            options=tuple(f"seat:{item}" for item in pool),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        seat = int(str(answer.choice).split(":", 1)[1])
        frame.data[_TARGET] = seat
    frame.data[_USED] = True
    host.start_use(
        card,
        source=owner,
        targets=(int(seat),),
        use_timing=Timing.RESOLVE_AFTER_END,
        counts=counts,
    )
    return None


def _lveying_finish(host: Any, frame: Any) -> Any:
    return _finish_effect(
        host,
        frame,
        product=DISMANTLEMENT,
        counts=True,
        ask_id=LVEYING,
        option_id="lveying:use",
    )


def _yingwu_finish(host: Any, frame: Any) -> Any:
    # 「无次数限制」= **② 档**（规则 §17.2：越过上限仍可使用、但**照常计入次数**；用户
    # 2026-11-21 裁定，取代票 01 的 Q8 = A）⇒ `counts=True`。"越过上限"不需要额外豁免：
    # 技能自己发起的使用根本不过 `check_count`（那只在候选生成器里读）。
    return _finish_effect(
        host,
        frame,
        product=SLASH,
        counts=True,
        ask_id=YINGWU,
        option_id="yingwu:use",
    )


# ---------------------------------------------------------------------------
# 谋攻篇-同包·谋夏侯惇（mou-xiahoudun 票 01）：【刚烈】【清俭】
#
# 牌面（用户素材 `/mnt/d/SGS_HEROS/谋攻篇-同包/谋夏侯惇/技能.txt`，逐字；**移动版最新重置版**，
# 旧版即 `谋夏侯惇_旧/` 那一份、按用户 2026-12-08 的裁定**不实现**）：
#
#     刚烈：当你受到伤害后，可选择一项：1.弃置你或伤害来源的一张牌，若为黑色，执行选项2；
#           2.对伤害来源造成1点伤害，若你与其手牌数相同，执行选项1
#     清俭：每轮每名角色限一次，一名角色的仅一张牌被弃置后，你可令其获得之，然后你摸一张牌
#
# 读法与逐条裁定见 `.scratch/mou-xiahoudun/issues/01-mou-xiahoudun.md`（用户 2026-12-08 签）：
#
# - **【刚烈】逐事件**：牌面没有「1 点」⇒ 一次受 N 点伤害只触发一次（`per_point=False`；
#   与标准 / 界【刚烈】的「受到 1 点伤害后」不同，**不要**抄那两条的逐点）。
# - **链式续跑**：选项 1 弃黑 ⇒ 强制执行选项 2；选项 2 打完后**手牌数相同 ⇒ 强制执行选项 1**。
#   两条"执行"都不再询问、不可放弃；轮次记 ``k``，询问 id 带 ``:<k>``（`edge-cases.md` G8：
#   同一流程里问多遍必须各有一个身份，否则第 2 问直接读回第 1 问的答案）。
# - **手牌数相同的读点 = 造成伤害事件完全结算完之后**（用户 2026-12-08 的郭嘉遗计算例）：
#   伤害子帧整段结算（含遗计一类"受到伤害后"的插入结算）之后才读 `len(hand)`。压子帧 +
#   `return "stay"` 天然给出这个次序。
# - **无来源 / 来源是自己 / 来源已阵亡 ⇒ 整条不触发**：复用同族的
#   :func:`sgs.skills.damage_after._ganglie_source`（账本 L1932 的同一判据）。
# - **链的终止**：不加人为轮数上限；"执行选项 1 时两侧都没牌"⇒ 该段不执行、链收口；
#   "执行选项 2 时来源已阵亡"⇒ 不压帧、链收口（L1824 的"无合法目标 ⇒ 该段不执行"）。
# - **【清俭】的「仅一张」= 这条操作里恰好一张失去**（用户裁「这批恰好一张」；票 04b 起读
#   **整条操作**的 ``lost_cards``，不是首条移动的 ``len(move.cards)``）：一次弃 2 张（弃牌
#   阶段 / 缔盟 / 寒冰剑）整条不触发；跨区分组的一条操作里"被弃置的那张"不是首条时照常问。
# - **【清俭】的"是否发动"是手写确认**（不走引擎的 `SKILL_ACTIVATION`）：引擎那一问的
#   答案缓存不含"这次派发的范围"（账本 L1255），同一帧里第二次弃置会复用第一次的 Pass；
#   `ask_option` 的缓存带范围键（M6 票 20）⇒ 每次移动各问一次（用户 2026-12-08 窗口报障）。
# - **【清俭】的额度 = 每轮每名角色各一次**，按**角色 id**（``Player.hero``）记账、记在**技能侧**
#   （``round_use_counts`` 的组合键 = 实例键 + 角色 id），复位点 = 引擎的
#   ``reset_round_skill_state``（轮次 +1 那一刻清空，即"每轮结束后"——新轮第一次发动读到 0，
#   故"每轮开始时技能弃牌"不会被上一轮的记录挡住）。用户 2026-12-08 逐条裁定。
# - 「被弃置」= :func:`~sgs.skills.move_after.lost_cards`（操作末态的失去）+ :func:`~sgs.skills.move_after.discard_loss`
#   （重铸 / 拼点 / 顶替 / 置入弃牌堆 / 判定区离场都不算）。
# ---------------------------------------------------------------------------

MOU_GANGLIE = hero_skill_id("mou_xiahoudun", "ganglie")
"""谋夏侯惇【刚烈】的全限定技能 id。"""

MOU_QINGJIAN = hero_skill_id("mou_xiahoudun", "qingjian")
"""谋夏侯惇【清俭】的全限定技能 id。"""

GANGLIE_DISCARD_ONE = "弃置一张牌"
"""【刚烈】选项 1 的选项 id（中文直用，先例 = 势钟会【肆恣】；前端 `optionText` 原样显示）。"""

GANGLIE_TAKE_DAMAGE = "对伤害来源造成1点伤害"
"""【刚烈】选项 2 的选项 id。"""

_ASK_MOU_GANGLIE_DISCARD = "hero.mou_xiahoudun.ganglie.discard"
"""【刚烈】选牌步的询问位置（`ask_selection` 的 ``owner``）。"""

_GL_STAGE = "mou_ganglie_stage"
"""帧私有：链式段机的当前段（见 :func:`_mou_ganglie` 的说明）。"""

_GL_EXEC = "mou_ganglie_exec"
"""帧私有：下一次要执行哪一项（1 / 2）。"""

_GL_ROUND = "mou_ganglie_round"
"""帧私有：本帧第几次"执行选项 1"（询问 id 的序号）。"""

_GL_SEAT = "mou_ganglie_seat"
"""帧私有：本次"执行选项 1"要弃谁的牌（座位）。"""

_GL_CARDS = "mou_ganglie_cards"
"""帧私有：本次要弃的那张牌（已选、尚未搬）。"""

_GL_BLACK = "mou_ganglie_black"
"""帧私有：那张牌是不是黑色（搬牌**之前**定格，重入不重算）。"""

_GL_DONE = "mou_ganglie_done"
"""帧私有：整条刚烈已经收口（重入直接返回）。"""

_QJ_ASK = "qingjian:activate"
"""【清俭】"是否发动"的 ``skill_id``（逐次移动；`ask_option` 按 ``(skill_id, actor)`` 分桶，
见 :func:`_mou_qingjian` 的说明）。

**不是** `ask_selection` 的 ``owner=`` 询问位置：`tests/test_ask_points.py` 把模块级
``_ASK_*`` 前缀当作"手写询问位置"的登记口径，故本常量改名 `_QJ_ASK`（2026-12-09
master-reds 修名，值不变 → 记录流 / 界面文案不变）。
"""

_QJ_YES = "qingjian:yes"
"""【清俭】发动确认的选项 id（单选项 + Pass；先例 = 伏完【谋溃】的 `moukui:yes`）。"""

_QJ_ACCEPTED = "mou_qingjian_accepted"
"""帧私有：这一次的发动询问已经答过（True = 发动 / False = 放弃；重入不重问）。"""

_QJ_MARKED = "mou_qingjian_marked"
"""帧私有：本轮额度已记（发动被接受那一刻落，重入不重复记）。"""

_QJ_GAINED = "mou_qingjian_gained"
"""帧私有：那张牌已经还回去（**先落再搬**：搬牌会内联派发"失去牌后"并可能挂起）。"""

_QJ_DRAWN = "mou_qingjian_drawn"
"""帧私有：摸一张已经发出（先落再摸：摸牌会内联派发"获得牌后"并可能挂起）。"""


def _mou_ganglie_zone_ids(state: GameState, seat: int) -> tuple[int, ...]:
    """某个座位的**可选牌**：手牌 + 装备区（「一张牌」无区域限定 ⇒ 手牌 + 装备；判定区不算）。"""
    player = state.player(int(seat))
    return (*player.hand, *player.equip)


def _mou_ganglie_can_discard(state: GameState, owner: int, source: int) -> bool:
    """选项 1 付得起吗（你或伤害来源任意一侧有牌）。"""
    return bool(_mou_ganglie_zone_ids(state, owner) or _mou_ganglie_zone_ids(state, source))


def _mou_ganglie_options(state: GameState, owner: int, source: int) -> tuple[str, ...]:
    """选项闭集：付不起的选项**删掉**（`edge-cases.md` O1；界【刚烈】`_ganglie_options` 同形）。"""
    if _mou_ganglie_can_discard(state, owner, source):
        return (GANGLIE_DISCARD_ONE, GANGLIE_TAKE_DAMAGE)
    return (GANGLIE_TAKE_DAMAGE,)


def _mou_ganglie_condition(host: Any, frame: Any) -> bool:
    """触发条件：**受伤的是持有者自己** ∧ 有一个可结算的伤害来源。

    两条都复用同族判据（:func:`_hurt_owner` / :func:`_ganglie_source`）：无来源（【闪电】一类）/
    来源是自己 / 来源已阵亡 ⇒ 连"是否发动"都不问。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    return _hurt_owner(frame) and _ganglie_source(host.state, frame, owner) is not None


def _mou_ganglie_hand_counts_equal(state: GameState, owner: int, source: int) -> bool:
    """「你与其手牌数相同」——**只能在伤害子帧整段结算完之后**读（遗计一类会改手牌数）。"""
    return len(state.player(int(owner)).hand) == len(state.player(int(source)).hand)


def _mou_ganglie(host: Any, frame: Any) -> Any:
    """谋【刚烈】的段机：选项 → （选项 1：选人 → 选牌 → 弃 → 黑？）→ （选项 2：打 1 点 →
    手牌数相同？）→ 循环。

    每一段都写帧私有游标：``"stay"`` 之后引擎**从头重跑**同一个 handler（`_run_items` 的口径），
    故每个"已做过"的事实都必须先落帧私有、再动手（搬牌 / 摸牌 / 压伤害子帧都可能内联挂起）。
    询问 id 带轮次 ``:<k>``：链里"选谁 / 选牌"会问很多遍，共用身份会让第 2 问读回第 1 问的答案。
    """
    state = host.state
    owner = int(frame.data["skill_owner"])
    while True:
        if frame.data.get(_GL_DONE):
            return None
        stage = frame.data.get(_GL_STAGE)
        if stage is None:
            source = _ganglie_source(state, frame, owner)
            if source is None:
                frame.data[_GL_DONE] = True
                return None
            answer = host.ask_option(
                frame,
                owner,
                Timing.DAMAGE_AFTER_TAKE,
                skill_id="ganglie:choice",
                options=_mou_ganglie_options(state, owner, source),
                optional=False,
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                frame.data[_GL_DONE] = True
                return None
            frame.data[_GL_EXEC] = 1 if str(answer.choice) == GANGLIE_DISCARD_ONE else 2
            frame.data[_GL_ROUND] = 0
            frame.data[_GL_STAGE] = "exec"
            continue
        if stage == "exec":
            if int(frame.data[_GL_EXEC]) == 1:
                frame.data[_GL_ROUND] = int(frame.data.get(_GL_ROUND, 0)) + 1
                frame.data[_GL_STAGE] = "whose"
            else:
                frame.data[_GL_STAGE] = "damage"
            continue
        if stage == "whose":
            source = _ganglie_source(state, frame, owner)
            pool = tuple(
                seat
                for seat in (owner, source)
                if seat is not None and _mou_ganglie_zone_ids(state, int(seat))
            )
            if not pool:
                # 双侧都没牌 ⇒ 该段不执行、链收口（用户 D1-4；不发空询问）。
                frame.data[_GL_DONE] = True
                return None
            if len(pool) == 1:
                seat = int(pool[0])
            else:
                round_no = int(frame.data[_GL_ROUND])
                answer = host.ask_option(
                    frame,
                    owner,
                    Timing.DAMAGE_AFTER_TAKE,
                    skill_id=f"ganglie:whose:{round_no}",
                    options=tuple(f"seat:{seat}" for seat in pool),
                    optional=False,
                )
                if host.suspended(answer):
                    return "stay"
                if host.cancelled(answer):
                    frame.data[_GL_DONE] = True
                    return None
                seat = int(str(answer.choice).removeprefix("seat:"))
            frame.data[_GL_SEAT] = seat
            frame.data[_GL_STAGE] = "card"
            continue
        if stage == "card":
            seat = int(frame.data[_GL_SEAT])
            round_no = int(frame.data[_GL_ROUND])
            if not _mou_ganglie_zone_ids(state, seat):
                # 牌在结算中没了（例如上一段把它弃掉）⇒ 该段零动作、链收口。
                frame.data[_GL_DONE] = True
                return None
            zones = (Zone.HAND, Zone.EQUIP)
            face = host.selection_face(seat, zones, reveal_hand=(seat == owner))
            answer = host.ask_selection(
                frame,
                owner=_ASK_MOU_GANGLIE_DISCARD,
                key=f"ganglie:card:{round_no}",
                actor=owner,
                timing=Timing.DAMAGE_AFTER_TAKE,
                spec=SelectionSpec(zones=zones, total=(1, 1), optional=False),
                face=face,
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer) or not answer:
                frame.data[_GL_DONE] = True
                return None
            frame.data[_GL_CARDS] = tuple(int(card_id) for card_id in answer)
            frame.data[_GL_STAGE] = "move"
            continue
        if stage == "move":
            cards = tuple(int(card_id) for card_id in frame.data[_GL_CARDS])
            seat = int(frame.data[_GL_SEAT])
            # **先落进度、再搬牌**（与标准【遗计】/【连营】同一条重入纪律）：重入跳过这一段。
            frame.data[_GL_BLACK] = state.card(cards[0]).color is Color.BLACK
            frame.data[_GL_STAGE] = "color"
            control = host.move_in_frame(
                frame,
                state.refs(cards),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=seat,
                actor=owner,
            )
            if control == "stay":
                return "stay"
            continue
        if stage == "color":
            if not frame.data.get(_GL_BLACK):
                frame.data[_GL_DONE] = True
                return None
            frame.data[_GL_EXEC] = 2
            frame.data[_GL_STAGE] = "damage"
            continue
        if stage == "damage":
            source = _ganglie_source(state, frame, owner)
            if source is None:
                # 来源已阵亡 ⇒ 该段没有合法目标、不压帧，链收口（用户 D1-2 / L1824）。
                frame.data[_GL_DONE] = True
                return None
            frame.data[_GL_STAGE] = "check"
            _push_ganglie_damage(host, frame, source=owner, target=source)
            return "stay"
        if stage == "check":
            source = _ganglie_source(state, frame, owner)
            if source is None:
                frame.data[_GL_DONE] = True
                return None
            if not _mou_ganglie_hand_counts_equal(state, owner, source):
                frame.data[_GL_DONE] = True
                return None
            frame.data[_GL_EXEC] = 1
            frame.data[_GL_STAGE] = "exec"
            continue
        frame.data[_GL_DONE] = True
        return None


def _qingjian_record_key(state: GameState, owner: int, seat: int) -> str | None:
    """【清俭】本轮额度的记账键：**实例键 + 角色 id**（用户 2026-12-08：「按 id 来，不要按座位」）。

    角色 id = ``Player.hero``（武将 id）；无武将的合成局面退化为 ``seat:<n>``。
    键挂在实例键后面 ⇒ 落在**技能侧**；``round_use_counts`` 由引擎在轮次 +1 时整表清空
    ⇒ 复位点就是"每轮结束后 / 新轮开始前"。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == int(owner) and instance.skill_id == MOU_QINGJIAN:
            target = state.player(int(seat)).hero or f"seat:{int(seat)}"
            return f"{instance_key(instance)}#{target}"
    return None


def _qingjian_used(state: GameState, owner: int, seat: int) -> bool:
    """本轮已经对 ``seat`` 发动过吗。"""
    key = _qingjian_record_key(state, owner, seat)
    return key is not None and state.round_use_counts.get(key, 0) > 0


def _mark_qingjian_used(state: GameState, owner: int, seat: int) -> None:
    """记一次"本轮已对该角色发动"（在**发动被接受那一刻**落，Pass 不记账）。"""
    key = _qingjian_record_key(state, owner, seat)
    if key is not None:
        state.round_use_counts[key] = state.round_use_counts.get(key, 0) + 1


def _mou_qingjian_condition(host: Any, frame: Any) -> bool:
    """触发条件：某角色**恰好一张**牌被弃置（这条操作里恰好一张失去）∧ 本轮还没对他用过。

    弃置判据 = :func:`discard_loss`（直接弃置 / 别人动手弃置）；重铸、拼点、顶替、置入
    弃牌堆、判定区离场都不算。**「仅一张」= 整条操作里失去的牌恰好一张**（票 04b）：
    旧读法取首条移动的 ``len(move.cards)``，跨区 / 多步操作里"那一步"不是首条就会读错
    张数（首条是别的一组 ⇒ 或误判成一张、或漏掉真正被弃置的那张）。

    这一条同时是"哪张"的判据：:func:`_mou_qingjian` 取的就是这条操作里唯一失去的那张。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    state = host.state
    move = move_event(frame)
    if move is None or move.from_zone.seat is None:
        return False
    seat = int(move.from_zone.seat)
    if not state.player(seat).alive:
        # 不向死者授予（dead-actor-in-flight 票 01 的入口闸）；死者区域清空本来也不派发。
        return False
    if not discard_loss(move):
        return False
    if len(lost_cards(move, seat)) != 1:
        return False
    return not _qingjian_used(state, int(owner), seat)


def _mou_qingjian(host: Any, frame: Any) -> Any:
    """谋【清俭】：令其获得之（弃牌堆 → 其手牌），然后你摸一张。

    两段各一个帧私有游标（**先落再动手**）：搬牌会内联派发"失去牌后"、摸牌会内联派发
    "获得牌后"，两处都可能挂起。

    票 04b："哪张"读**整条操作里唯一失去的那张**（``lost_cards``），不是首条移动的
    ``move.cards[0]``——跨区分组的操作里首条可能是一张**没有被弃置**的牌（例如手牌上装备
    的那一组），拿它去弃牌堆里找会静默落空。
    """
    state = host.state
    owner = int(frame.data["skill_owner"])
    move = move_event(frame)
    if move is None or move.from_zone.seat is None:
        return None
    seat = int(move.from_zone.seat)
    lost = lost_cards(move, seat)
    if len(lost) != 1:
        return None
    card_id = int(lost[0].card_id)
    # **逐次移动各问一次**：「是否发动」走**手写** `ask_option`，不走引擎的
    # `SKILL_ACTIVATION`——后者的答案缓存键只按 `(时机, 派发键, 层号, 座位, 轮次)` 取槽、
    # **不含这次派发的范围**（账本 L1255 的既有裁定），于是同一帧里第二次"恰好一张被弃置"
    # 会直接复用第一次的 **Pass**（用户 2026-12-08 窗口报障：刚烈的链里第二张弃置不再问）。
    # `ask_option` 的缓存键带 `_DISPATCH_SCOPE`（M6 票 20），故每次移动各问一次、
    # 同一次移动的挂起续跑仍命中缓存（重入不重问）。
    if _QJ_ACCEPTED not in frame.data:
        answer = host.ask_option(
            frame,
            owner,
            Timing.MOVE_AFTER,
            skill_id=_QJ_ASK,
            options=(_QJ_YES,),
            optional=True,
        )
        if host.suspended(answer):
            return "stay"
        accepted = not host.cancelled(answer) and not isinstance(answer, Pass)
        frame.data[_QJ_ACCEPTED] = accepted
    if not frame.data.get(_QJ_ACCEPTED):
        # 放弃 / 取消 ⇒ 零副作用（**不**记本轮额度；用户 2026-12-08 报障的第二半）。
        return None
    if not frame.data.get(_QJ_MARKED):
        frame.data[_QJ_MARKED] = True
        _mark_qingjian_used(state, owner, seat)
        # 公告由 handler 在**真的发动**时发（`SkillDef.announce` 不置：手写确认的那一支
        # 没有已接受的 `ActivateSkill` 记录可以派生墨字 / 语音）。
        announce = getattr(host, "announce_skill", None)
        if announce is not None:
            announce(owner, MOU_QINGJIAN, (seat,))
    if not frame.data.get(_QJ_GAINED):
        frame.data[_QJ_GAINED] = True
        if card_id in state.discard:
            control = host.move_in_frame(
                frame,
                state.refs((card_id,)),
                to_zone=ZoneRef(Zone.HAND, seat),
                reason=MoveReason.PUT,
                owner=seat,
                actor=seat,
            )
            if control == "stay":
                return "stay"
        else:
            # 那张牌已不在弃牌堆 ⇒ 前置没生效、后续不派生（L1824）：连摸牌也不摸。
            frame.data[_QJ_DRAWN] = True
    if not frame.data.get(_QJ_DRAWN):
        # **先落再摸**（连营的摸牌口径）：摸牌挂起时游标已经前进，续跑不再摸第二张。
        frame.data[_QJ_DRAWN] = True
        if host.draw_for_hand(frame, owner, 1) == "stay":
            return "stay"
    return None


# ---------------------------------------------------------------------------
# 声明
# ---------------------------------------------------------------------------


def mou_gong_tong_skill_definitions() -> tuple[SkillDef, ...]:
    """谋攻篇-同包的武将声明：谋刘赪两条（各 = 一条声明 + 两个钩子）+ 谋夏侯惇两条。

    谋夏侯惇（mou-xiahoudun 票 01）：
    - 【刚烈】= ``DAMAGE_AFTER_TAKE`` 上的手写段机（``per_point=False``：牌面没有「1 点」）；
      链式续跑全在 :func:`_mou_ganglie` 里，无流水线、不翻 ``preactivated``。
    - 【清俭】= ``MOVE_AFTER`` 上的手写回调（零步：还牌 → 摸一张）；``per_round_limit=True``
      让 ``turn_change`` 进记录流，额度按"实例键 + 角色 id"记在 ``round_use_counts``。
    谋刘赪两条的形状见原有说明。

    ② 的钩子声明 ``forced=True``（牌面无「可」）**且** ``bookkeeping=True``：它是"加一个
    标记"的纯记账段，没有可选的发动形态、先后也无意义 ⇒ 不撑"先结哪一条"的面。
    ① 的钩子是 ``forced`` 但**不是**簿记：它有真效果（移去 / 摸牌 / 可选视为使用）。
    """
    return (
        SkillDef(
            skill_id=LVEYING,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=(
                Hook(
                    Timing.USE_DESIGNATE_TARGET,
                    condition=_lveying_target_condition,
                    handler=_lveying_gain,
                    forced=True,
                    bookkeeping=True,
                ),
                Hook(
                    Timing.RESOLVE_AFTER_END,
                    condition=_lveying_finish_condition,
                    handler=_lveying_finish,
                    forced=True,
                ),
            ),
            requirement=(
                "①当你使用【杀】结算结束后，若你的“椎”标记数不小于2，你移去2个“椎”标记，"
                "你摸一张牌，然后可以视为使用一张【过河拆桥】；②出牌阶段限两次，当你使用"
                "【杀】指定其他角色为目标时，你获得1个“椎”标记。"
            ),
            step_requirements={
                "use": "是否视为使用一张【过河拆桥】",
                "target": "选择视为使用【过河拆桥】的目标",
            },
        ),
        SkillDef(
            skill_id=YINGWU,
            locked=False,
            carrier=CarrierKind.HERO,
            skill_type=SkillType.NORMAL,
            hooks=(
                Hook(
                    Timing.USE_DESIGNATE_TARGET,
                    condition=_yingwu_target_condition,
                    handler=_yingwu_gain,
                    forced=True,
                    bookkeeping=True,
                ),
                Hook(
                    Timing.RESOLVE_AFTER_END,
                    condition=_yingwu_finish_condition,
                    handler=_yingwu_finish,
                    forced=True,
                ),
            ),
            requirement=(
                "①当你使用非伤害类普通锦囊牌结算结束后，若你的“椎”标记数不小于2，你移去2个"
                "“椎”标记，你摸一张牌，然后你可以视为使用一张无次数限制的【杀】；②出牌阶段"
                "限两次，当你使用非伤害类普通锦囊牌指定一名角色为目标时，若你拥有技能“掠影”，"
                "你获得1个“椎”标记。"
            ),
            step_requirements={
                "use": "是否视为使用一张【杀】",
                "target": "选择视为使用【杀】的目标",
            },
        ),
        _mou_ganglie_definition(),
        _mou_qingjian_definition(),
    )


def _mou_ganglie_definition() -> SkillDef:
    """谋【刚烈】的声明：``DAMAGE_AFTER_TAKE`` + 手写段机（逐事件、不问点）。

    牌面「可选择一项」的那个「可以」= **发动询问上的放弃出口**；选项步自己
    ``optional=False``（与界【刚烈】同形）。选项 1 的"选谁 / 选牌"两步原文是派生的
    （「你**或**伤害来源」），用户 2026-12-08 裁"先选角色再选牌"。
    """
    return SkillDef(
        skill_id=MOU_GANGLIE,
        locked=False,
        carrier=CarrierKind.HERO,
        skill_type=SkillType.NORMAL,
        hooks=(
            Hook(
                Timing.DAMAGE_AFTER_TAKE,
                condition=_mou_ganglie_condition,
                handler=_mou_ganglie,
            ),
        ),
        requirement=(
            "当你受到伤害后，可选择一项：1.弃置你或伤害来源的一张牌，若为黑色，执行选项2；"
            "2.对伤害来源造成1点伤害，若你与其手牌数相同，执行选项1。"
        ),
        step_requirements={
            "choice": "选择一项：弃置你或伤害来源的一张牌 / 对伤害来源造成1点伤害",
            "whose": "弃置你或伤害来源的一张牌（选择要弃置谁的牌）",
            "card": "弃置该角色的一张牌",
        },
    )


def _mou_qingjian_definition() -> SkillDef:
    """谋【清俭】的声明：``MOVE_AFTER`` + 手写回调（零步：还牌 → 摸一张）。

    ``per_round_limit=True``：本技能有"每轮每名角色一次"的额度 ⇒ 轮次变化要落
    ``turn_change``（账本 L1223 的同一判据）。
    """
    return SkillDef(
        skill_id=MOU_QINGJIAN,
        locked=False,
        carrier=CarrierKind.HERO,
        skill_type=SkillType.NORMAL,
        hooks=(
            # `forced=True` 只表示"这一条不由引擎发『是否发动』"——牌面的「可以」由
            # handler 自己问（逐次移动一问，见 `_mou_qingjian`）；`locked` 仍是 False，
            # 失效语义与既有非锁定技一致。
            Hook(
                Timing.MOVE_AFTER,
                condition=_mou_qingjian_condition,
                handler=_mou_qingjian,
                forced=True,
            ),
        ),
        requirement=(
            "每轮每名角色限一次，一名角色的仅一张牌被弃置后，你可令其获得之，然后你摸一张牌。"
        ),
        step_requirements={
            "activate": "是否发动【清俭】（令其获得这张牌，然后你摸一张牌）",
        },
        per_round_limit=True,
    )

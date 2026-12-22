r"""SP武将组1 的武将技能：马良【自书】【应援】（``sp1`` 包；sp1-sunshangxiang-maliang 票 01）。

**模块内的技能归属**（一条技能住哪一族，就住那个模块）：

- 马良【自书】= 本模块（``MOVE_AFTER`` ×2 + ``PHASE_FINISH_END`` + ``TURN_AFTER_END`` 簿记：
  锁定技、零询问、没有流水线）；
- 马良【应援】= 本模块（``MOVE_AFTER`` 钩子 + 一步选座位流水线）；
- 同一包的另一名武将（SP孙尚香）的【良助】【返乡】住本模块（票 02 追加），
  ☆【枭姬】住 :mod:`sgs.skills.move_after`（D 族"失去牌后"的唯一装载点，与马云騄【马术】
  住 :mod:`sgs.skills.target_change` 同一条理由）。

**SP孙尚香**（票 02）同样住本模块：**良助**（`RECOVER_AFTER` 钩子 + 一步选项）、**返乡**
（觉醒技：`PHASE_PREPARE` + 零步流水线）；☆**枭姬**住 :mod:`sgs.skills.move_after`（D 族"失去
牌后"的唯一装载点，与标准 / 界【枭姬】**同一份牌面、同一个回调**）。

票 01 牌面权威 = **用户资产**（``D:\\SGS_HEROS\\SP武将组1\\马良\\技能.txt``；用户 2026-11-18 逐条签）：

    自书：锁定技，①其他角色的结束阶段结束时，你将本回合获得的牌置入弃牌堆；
          ②你的回合内，当你不因此技能获得牌时，你摸一张牌。
    应援：当你于回合内使用牌结算结束置入弃牌堆时，你可以将之交给一名其他角色
          （每种牌名的牌每回合限一次）。

用户 2026-11-18 签的口径（票 01 §0.2 / `03-zishu-card-tag-ruling.md`）：

- **应援按移动版现行 = OL 历史第 2 版**（用户资产）实现；OL 现行是**另一个技能**
  （每种类别 / 让目标随机从牌堆获得同类型牌），**不实现**、账本留档（A1 事实成立）；
- **自书① 的结算点 = ``PHASE_FINISH_END``**（**bug-batch-2026q6 票 02**：用户 2026-12-22
  明确把牌面逐字的"其他角色的结束阶段结束时"与"回合结束时"分开，结算点从 ``TURN_END`` 移来）
  **+「回合角色存活 ∧ 回合角色 ≠ 我」守卫**——身份局里死者是回合角色时
  ``steps.py:death_before_start`` 会补发一条 ``TURN_END``，没有守卫就会违背"当前角色阵亡则
  不弃置"；而阵亡会跳过整个结束阶段 ⇒ ``PHASE_FINISH_END`` 根本不派发（与 13 票的标记清扫
  同一条事实）；
- **自书① 的写入窗口**（**bug-batch-2026q6 票 12**）：回合外获得只在本回合的
  ``PHASE_FINISH_END`` 弃置窗口**尚未来到**时打标（读可读回合事实
  ``GameState.finish_phase_end_window_open``）；窗口之后（典型 = ``TURN_END`` 的破军归还）
  或本回合不会再有窗口（回合角色阵亡）时获得的牌**不打标**（打上就永远等不到弃置）；
- **自书标记 = 牌标签**（``CardTagType.ZISHU`` + 新读取方 ``CardTagReader.SKILL_LOCAL``）：
  寿命两条都由**载体自己**兑现——离开手牌（``LEAVE_ZONE``，本模块的 ``MOVE_AFTER`` 调
  ``clear_card_tags(..., cards=…)``）+ **当前回合结束后清除**（``TURN_AFTER_END`` 簿记钩子；
  **bug-batch-2026q6 票 13** 从"下一回合 `TURN_START`"移来——阵亡跳过结束阶段 / 下一位角色
  翻面跳过都不会把上一回合的标记带下去，阵亡时自书①不弃置但清扫照常）；
- **自书② 是「获得牌」不是「摸牌」**（用户逐字补一句）：判据 = :func:`gains_card`（落点
  是自己手牌），**来源不限**（摸牌 / 顺手牵羊 / 交给 / 遗计都算）；粒度 = **逐事件**
  （一次移动 N 张只摸 1 张）；
- **「每种牌名」= 产物牌名**（转化 / 虚拟牌按产物），但【杀】族共用一个牌名计数键（读行为表
  `CardBehavior.count_key`：普通 / 火 / 雷 / 转化产物【杀】都算 `"slash"`，每回合合计只占一次；
  bug-batch-2026q6 票 03）；**发动（提交）即占位**、放弃不占位；
  交出的是**进入弃牌堆的那批来源实体牌**（丈八蛇矛的两张手牌当【杀】⇒ 交 2 张）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import CardTagClear, CardTagType, SkillType, hero_skill_id
from sgs.effects import (
    CarrierKind,
    Modifier,
    ModifierPoint,
    behavior_for,
    check_targets,
    distance,
    is_own_play_phase,
    is_slash,
    locate,
)
from sgs.resolution import Control, Frame
from sgs.state import (
    CardRef,
    CardTag,
    FrameKind,
    GameState,
    MoveReason,
    Pass,
    SelectionSpec,
    Zone,
    ZoneRef,
    alive_seats,
    order_targets,
)
from sgs.timing import Timing

from .awakening import _AWAKENING_COMMITTED, _awakening_verdict
from .catalog import (
    MATCH_OWNER_KEY,
    _move_by_source,
    RECOVERED_AMOUNT_KEY,
    DerivedSkill,
    Hook,
    RejudgeChooser,
    Seam,
    SeamKind,
    SkillDef,
    instance_key,
)
from .flow import PickOption, PickSeats, SkillFlow
from .limits import _paoxiao_announces_own_slash, _paoxiao_count_limit
from .move_after import gained_cards, gains_card, move_event, operation_steps

__all__ = [
    "BAOBIAN",
    "FANXIANG",
    "FANXIANG_FLOW",
    "DINGFENG_DUANBING",
    "DINGFENG_FENXUN",
    "DINGFENG_SKILL_DEFS",
    "DUANBING_FLOW",
    "FUWAN_MOUKUI",
    "FUWAN_SKILL_DEFS",
    "LIANGZHU",
    "LIANGZHU_FLOW",
    "MALIANG_SKILL_DEFS",
    "SUNSHANGXIANG_SP_SKILL_DEFS",
    "XIAHOUBA_PAOXIAO",
    "XIAHOUBA_SKILL_DEFS",
    "XIAHOUBA_TAOXIN",
    "XIAHOUBA_SHENSU",
    "XIAOJI_SP",
    "ZISHU",
    "ZISHU_TAG",
    "ZHUGEXUN_SKILL_DEFS",
    "YINGYUAN",
    "YINGYUAN_FLOW",
    "HONGYUAN",
    "HONGYUAN_FLOW",
    "HUANSHI",
    "liangzhu_used_on",
    "maliang_skill_definitions",
    "dingfeng_skill_definitions",
    "fenxun_distance",
    "fenxun_effect",
    "fenxun_offers",
    "fenxun_target_seats",
    "fenxun_turn_end",
    "fenxun_turn_end_condition",
    "fuwan_skill_definitions",
    "xiahouba_skill_definitions",
    "sp1_skill_definitions",
    "sunshangxiang_sp_skill_definitions",
    "zhugejin_skill_definitions",
]

ZISHU = hero_skill_id("maliang", "zishu")
"""马良【自书】的全限定技能 id。"""

YINGYUAN = hero_skill_id("maliang", "yingyuan")
"""马良【应援】的全限定技能 id。"""

ZISHU_TAG = CardTagType.ZISHU
"""「自书」牌面标记的标签类型（登记表在 :data:`sgs.data.CARD_TAG_TYPES`）。"""

_ZISHU_LAST = "zishu_last"
"""帧私有：已为哪一次获得事件追加过那"单独一张"（同一个帧会被多次移动复用 ⇒ 按事件去重）。"""

_ZISHU_GUARD = "zishu_guard"
"""帧私有：本次摸牌**是自书自己摸的**（嵌套派发期间置位，摸完清掉）。"""

_ZISHU_BATCH = "zishu_batch"
"""帧私有：本次 `PHASE_FINISH_END` 要弃置的那批牌（在飞帧定格，挂起续跑不重算）。"""

_ZISHU_SWEPT = "zishu_swept"
"""帧私有：本次 `TURN_AFTER_END` 的到期清扫已经做过（重入不重扫）。"""

_YINGYUAN_DONE = "yingyuan_done"
"""帧私有：本次发动的"牌名占位"已经落过（提交点重入不重复追加）。"""

_YINGYUAN_MOVED = "yingyuan_moved"
"""帧私有：这张牌已经交给目标（搬牌挂起后的续跑不重搬）。"""

_YINGYUAN_MINE = "yingyuan_mine"
"""帧私有：这一次是「**我使用**的那张牌」进弃牌堆（**打出不算**）。

`MoveReason.USE` 是**使用与打出共用的**（`Engine.move_processing_card_to_discard` 与
`move_played_card_to_discard` 都写 `USE`）⇒ 单看移动原因会把"别人响应打出的【闪】"
误判成"我使用的牌"（用户 2026-11-18 实机报障）。判据 = **承载帧是 USE 帧** ∧ 帧的
`source` 是持有者；结论缓存到帧私有——挂起续跑帧的 `kind` 是 `RESOLVE`、`source` 被改写成
`event.actor`，现算会翻假，只有帧私有会被继承。
"""

_YINGYUAN_CARD = "yingyuan_card"
"""帧私有：本次触发对应的**那张被使用的牌**。

`_resume_frame` 会把帧语义键 ``card`` 重写成 ``None``（续跑帧的形状与"帧外移动"一致），
而**帧私有数据**会被继承 ⇒ "这一问在问哪张牌"必须另存一份，否则挂起续跑后条件翻假、
整条流水线被静默丢掉（【清俭】用 `MoveEvent` 避开同一个坑；本技能还要**产物牌名**，
只能把牌面本身记下来）。写的是自己的私有槽、且幂等（只在缺失时写一次）。
"""

_REQUIREMENT_ZISHU = (
    "锁定技，①其他角色的结束阶段结束时，你将本回合获得的牌置入弃牌堆；"
    "②你的回合内，当你不因此技能获得牌时，你摸一张牌。"
)
"""【自书】的牌面逐字（用户资产；``requirement`` 槽位）。"""

_REQUIREMENT_YINGYUAN = (
    "当你于回合内使用牌结算结束置入弃牌堆时，你可以将之交给一名其他角色"
    "（每种牌名的牌每回合限一次）。"
)
"""【应援】的牌面逐字（用户资产 = 移动版现行 = OL 历史第 2 版；``requirement`` 槽位）。"""


# ---------------------------------------------------------------------------
# 【自书】：锁定技，三段（打标记 / 弃置 / 寿命清扫）+ ② 的摸牌
# ---------------------------------------------------------------------------


def _tagged_cards(state: GameState, seat: int, tag_type: CardTagType) -> tuple[int, ...]:
    """``seat`` **手牌里**带 ``tag_type`` 标签的牌 id（按手牌序）。"""
    return tuple(
        card_id
        for card_id in state.player(seat).hand
        if any(tag.tag_type is tag_type for tag in state.tags_of(card_id))
    )


def _hand_leavers(event: Any, owner: int) -> tuple[CardRef, ...]:
    """这条操作里**离开我的手牌**的牌（寿命②的判据；手牌 → 自己的手牌如重排不算）。

    **票 04b：读整条操作**（``operation_steps``）。一次跨区分组的操作里，"离开手牌"那一步
    可能不是首条移动（首条 = 装备区那组）；只读 ``MoveEvent`` 的兼容字段会漏清标记。
    逐条判据不变：来源是 ``(HAND, owner)`` ∧ 去向不是 ``(HAND, owner)``。
    """
    found: list[CardRef] = []
    seen: set[int] = set()
    for step in operation_steps(event):
        if step.from_zone.zone is not Zone.HAND or step.from_zone.seat != owner:
            continue
        if step.to_zone.zone is Zone.HAND and step.to_zone.seat == owner:
            continue
        for card in step.cards:
            if card.card_id in seen:
                continue
            seen.add(card.card_id)
            found.append(card)
    return tuple(found)


def _leaves_my_hand(event: Any, owner: int) -> bool:
    """这次操作里有没有"牌离开我的手牌"（寿命②的布尔版）。"""
    return bool(_hand_leavers(event, owner))


def _zishu_move_condition(host: Any, frame: Frame) -> bool:
    """触发条件：这次移动**关于我**——我获得了牌，或牌离开了我的手牌。

    ① 的"回合外获得"与 ② 的"回合内获得"共用这一问（两者互斥，由处理段按
    `state.turn_seat` 分支）；寿命②（离开手牌即清）也在这里一次判掉。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    event = move_event(frame)
    if event is None:
        return False
    return gains_card(event, owner) or _leaves_my_hand(event, owner)


def _zishu_move(host: Any, frame: Frame) -> Control:
    """一次移动里的三段（互斥，按事件判；**票 04b 起按整条操作判**）：

    - **离开我的手牌** ⇒ 寿命②：清掉这批牌上的「自书」标记（``LEAVE_ZONE`` 的触发点由
      载体自己调——登记表不替它接）；
    - **回合外获得** ⇒ ①：给这次获得的**每一张**牌打标记（逐张，用户裁定"给这个牌一个标记"）
      ——但只在当前回合的 ``PHASE_FINISH_END`` 弃置窗口**还在前方**时
      （``GameState.finish_phase_end_window_open``；**票 12**）。窗口已过（典型 =
      ``TURN_END`` 的破军归还）或本回合不会再有窗口（回合角色阵亡）时**不打标**；
    - **自己的回合内获得** ⇒ ②：摸一张（单独一次摸牌，防自递归）。

    跨区分组的操作里"离开手牌"与"获得"都可能不在首条移动上，故两处都读
    :func:`~sgs.skills.move_after.operation_steps` / ``gained_cards``，不再读兼容字段。
    """
    owner = int(frame.data["skill_owner"])
    event = move_event(frame)
    if event is None:
        return None
    leavers = _hand_leavers(event, owner)
    if leavers:
        host.clear_card_tags(
            CardTagClear.LEAVE_ZONE, cards=tuple(card.card_id for card in leavers)
        )
    gained = gained_cards(event, owner)
    if not gained:
        return None
    state = host.state
    if state.turn_seat is None:
        # 没有"当前回合角色"（开局发牌一类）：既不是"其他角色的回合"、也不是"你的回合"。
        return None
    if int(state.turn_seat) != owner:
        # ① 只跟踪**会进入本回合弃置窗口**的回合外获得（bug-batch-2026q6 票 12）：
        # 窗口（当前回合的 `PHASE_FINISH_END`）已过 / 本回合不会再来 ⇒ 不打标。判据是
        # 可读的回合事实，不按牌名 / 技能名排除破军。
        if state.finish_phase_end_window_open():
            for card in gained:
                host.add_card_tag(
                    int(card.card_id),
                    CardTag(tag_type=ZISHU_TAG, owner=owner, skill_id=ZISHU),
                )
        return None
    return _zishu_draw(host, frame, owner, event)


def _zishu_discard_condition(host: Any, frame: Frame) -> bool:
    """① 的结算条件：**其他角色的结束阶段结束时** ∧ 回合角色**存活** ∧ 我手里有带标记的牌。

    「存活」这一条是用户 2026-11-18 明写的「如果当前角色阵亡，则不会弃置这些牌」——
    身份局里死者是回合角色时，``steps.py`` 的 ``death_before_start`` 会补发一条
    ``TURN_END``，没有守卫就会在那一刻弃置。阵亡跳过整个结束阶段时
    ``PHASE_FINISH_END`` 本就不派发，本守卫仍是两道闸里的第二道。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    state = host.state
    seat = state.turn_seat
    if seat is None or int(seat) == owner:
        return False
    if not state.player(int(seat)).alive:
        return False
    return bool(_tagged_cards(state, owner, ZISHU_TAG))


def _zishu_discard(host: Any, frame: Frame) -> Control:
    """① 把**本回合获得的那些牌**（= 带标记的手牌）置入弃牌堆。

    这批牌在飞帧里定格（``_ZISHU_BATCH``）：弃置会内联派发"失去牌后"并可能挂起，
    续跑时按同一批牌重入（``move_in_frame`` 用 ``_OPERATION_CURSOR`` 认出"这次移动已搬完"）。
    """
    owner = int(frame.data["skill_owner"])
    state = host.state
    batch = frame.data.get(_ZISHU_BATCH)
    if batch is None:
        batch = _tagged_cards(state, owner, ZISHU_TAG)
        frame.data[_ZISHU_BATCH] = batch
    if not batch:
        return None
    return host.move_in_frame(
        frame,
        state.refs(batch),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=owner,
        actor=owner,
    )


def _zishu_sweep_condition(host: Any, frame: Frame) -> bool:
    """寿命①的条件：我名下**还有**带标记的牌（没有 ⇒ 这条簿记钩子零动作）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    return bool(_tagged_cards(host.state, int(owner), ZISHU_TAG))


def _zishu_sweep(host: Any, frame: Frame) -> None:
    """寿命①：**当前回合结束后清除**——由载体自己的簿记钩子兑现，清到零。

    **bug-batch-2026q6 票 13**：清扫点从"下一回合 `TURN_START`"移到当前回合的
    `TURN_AFTER_END`。挂在下一回合的 `TURN_START` 会在下一位角色被翻面跳过（不发
    `TURN_START`）时把上一回合的标记带过去；`TURN_AFTER_END` 在每个回合收尾都会派发
    （被跳过的回合也派发钩子，只是不发那条时机记录）。阵亡跳过结束阶段时自书①不弃置，
    但这里的清扫照常清掉残标记。

    为什么不是 `CardTagClear.TURN_START`：登记表是一类一格（``clear_trigger`` 单值），
    而本技能要两条寿命；「回合结束后清除」由技能自己清扫即可表达，**不改共享数据模型**
    （样板 = 神诸葛亮【狂风】/【大雾】的 `TURN_START` 到期清扫）。
    """
    if frame.data.get(_ZISHU_SWEPT):
        return None
    frame.data[_ZISHU_SWEPT] = True
    owner = int(frame.data["skill_owner"])
    ids = _tagged_cards(host.state, owner, ZISHU_TAG)
    if ids:
        host.clear_card_tags(CardTagClear.LEAVE_ZONE, cards=ids)
    return None


def _zishu_event_key(event: Any, owner: int) -> tuple[Any, ...]:
    """一次获得事件的帧内去重键（同一个帧会被多次移动复用 ⇒ 不能只看"摸过没有"）。

    票 04b：键 = **这条操作里实际进 ``owner`` 手牌的那批牌**（``gained_cards``），不再取
    首条移动的 ``to_zone`` / ``cards``——跨区分组的操作里"获得"那一步可能不是首条。
    """
    return (owner, tuple(int(card.card_id) for card in gained_cards(event, owner)))


def _zishu_draw(host: Any, frame: Frame, owner: int, event: Any) -> Control:
    """② 摸一张（**单独的一次摸牌**，不是把本次获得数 +1）。

    重入纪律（照【展骥】`_zhanji`）：``_ZISHU_LAST`` 按事件去重，``_ZISHU_GUARD`` 在嵌套
    派发期间置位（自书自己摸的那一张不再触发自己）。
    """
    key = _zishu_event_key(event, owner)
    if frame.data.get(_ZISHU_LAST) == key:
        # 挂起后的续跑：同一次事件已经摸过，收掉 guard 返回（既不重摸也不多问）。
        frame.data.pop(_ZISHU_GUARD, None)
        return None
    if frame.data.get(_ZISHU_GUARD):
        # 嵌套派发：正在搬的是**自书自己摸出来的那一张**，不再触发自己。
        return None
    frame.data[_ZISHU_LAST] = key
    frame.data[_ZISHU_GUARD] = True
    control = host.draw_for_hand(frame, owner, 1)
    if control == "stay":
        return "stay"
    frame.data.pop(_ZISHU_GUARD, None)
    return None


_ZISHU_DEF = SkillDef(
    skill_id=ZISHU,
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        # 一次移动里的三段（打标记 / 清标记 / 摸一张）合并**一条**钩子：三者都由同一个
        # `MoveEvent` 判、互斥，且"是否关于我"是一条判据（与【连营】【枭姬】的
        # `condition` 同姿态；同技能同时机挂多条钩子会把"关于我"的探针拆成互相矛盾的两问）。
        Hook(Timing.MOVE_AFTER, handler=_zishu_move, condition=_zishu_move_condition),
        # ① 其他角色的**结束阶段结束时**弃置那批牌（bug-batch-2026q6 票 02；锁定技：不问，
        # `forced` 只表达"这一段强制"）。时点在 `PHASE_FINISH_END`，早于 `TURN_END` 的
        # 破军归还段。
        Hook(
            Timing.PHASE_FINISH_END,
            handler=_zishu_discard,
            condition=_zishu_discard_condition,
        ),
        # 寿命① 当前回合结束后清除（簿记段：静默、不进玩家的面；bug-batch-2026q6 票 13
        # 从下一回合的 `TURN_START` 移来，阵亡 / 翻面跳过也不残留）。
        Hook(
            Timing.TURN_AFTER_END,
            handler=_zishu_sweep,
            condition=_zishu_sweep_condition,
            forced=True,
            bookkeeping=True,
        ),
    ),
    requirement=_REQUIREMENT_ZISHU,
)
"""【自书】：锁定技，五条钩子、零询问（`locked=True` ⇒ 派发环的 forced 分支直接跑）。"""


# ---------------------------------------------------------------------------
# 【应援】：使用牌结算结束置入弃牌堆 → 交给一名其他角色（每种牌名每回合一次）
# ---------------------------------------------------------------------------


def _other_alive_seats(
    state: GameState, frame: Any, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """「一名**其他**角色」的目标池：除持有者外的存活座位（座位序）。"""
    del frame, chosen
    return tuple(p.seat for p in state.players if p.alive and p.seat != owner)


def _yingyuan_count_key(card: Any) -> str:
    """这张牌**作为什么牌名计数**被使用：行为表的共享计数键（产物牌型；转化 / 虚拟牌按产物）。

    【杀】族归一（bug-batch-2026q6 票 03）：普通 / 火 / 雷与转化产物【杀】的
    ``behavior_for(card).count_key`` 都是 ``"slash"``，故三种杀在本回合只占一次；
    其余牌名的键 = 产物牌型 id（与原来的 ``card.type`` 等价）。
    """
    return behavior_for(card).count_key


def _yingyuan_used_card(frame: Frame) -> Any:
    """本次派发对应的"那张被使用的牌"：优先读帧私有缓存，其次读帧语义键 ``card``。

    首次派发时把牌面记进 :data:`_YINGYUAN_CARD`（挂起续跑帧会继承它）。
    """
    card = frame.data.get(_YINGYUAN_CARD)
    if card is not None:
        return card
    card = frame.data.get("card")
    if card is not None:
        frame.data[_YINGYUAN_CARD] = card
    return card


def _yingyuan_source_ids(card: Any) -> tuple[int, ...]:
    """这次使用的那张牌落到弃牌堆时对应的**实体牌 id**（虚拟牌 = 它的来源实体牌）。"""
    if card.is_virtual:
        return tuple(int(card_id) for card_id in card.virtual_sources)
    return (int(card.card_id),)


def _yingyuan_discard_step(event: Any, card: Any) -> Any:
    """这条操作里"这张使用牌**落进弃牌堆**"的那一步（票 04：判据读整条操作）。

    票 04 把整条使用链（手牌 → 处理区 → 弃牌堆）装成**一条操作**，``MOVE_AFTER`` 的载荷
    首条兼容字段因此是"手牌 → 处理区"那一步（``to_zone = 处理区``）——只读首条的话，应援
    永远不会触发。判据改为遍历 ``operation_steps``：找 ``reason = USE`` ∧ 落点弃牌堆 ∧
    这批牌正是本次使用的那张（虚拟牌 = 它的来源实体牌）的那一步。

    多源转化（丈八的来源跨手牌 / 牌堆顶）时，来源实体牌可能分在**多条**步骤里；应援只认
    整批来源都进了弃牌堆的那一步（即最终落点那一步）。
    """
    if event is None:
        return None
    wanted = _yingyuan_source_ids(card)
    for step in operation_steps(event):
        if step.reason is not MoveReason.USE:
            continue
        if step.to_zone.zone is not Zone.DISCARD:
            continue
        if tuple(step.card_ids) != wanted:
            continue
        return step
    return None


def _yingyuan_condition(host: Any, frame: Frame) -> bool:
    """触发条件：**我的回合**里，这张我使用的牌**刚进弃牌堆**，且该牌名还没发动过。

    判据全是帧载荷上的事实（不认技能名）：
    ① 操作里有一步 ``reason = USE`` 且 ``to_zone`` 是弃牌堆（票 04 起读整条操作，不读首条：
       首条是"手牌 → 处理区"）；②这步的牌就是本次使用的那张（虚拟牌 = 它的来源实体牌）；
    ③ 回合角色是我；④ 场上有其他存活角色；⑤ 该牌名本回合还没发动过。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    state = host.state
    event = move_event(frame)
    if event is None:
        return False
    if state.turn_seat is None or int(state.turn_seat) != owner:
        return False
    if frame.data.get(_YINGYUAN_MINE) is None:
        # 只有「**我使用**的牌」算：打出（别人的响应 / 我自己打出的【闪】【杀】）不算。
        if frame.kind is not FrameKind.USE or frame.data.get("source") != owner:
            return False
        frame.data[_YINGYUAN_MINE] = True
    card = _yingyuan_used_card(frame)
    if card is None:
        return False
    if _yingyuan_discard_step(event, card) is None:
        return False
    if not _other_alive_seats(state, frame, owner, ()):
        return False
    return _yingyuan_count_key(card) not in state.player(owner).yingyuan_names


def _yingyuan_effect(host: Any, frame: Frame, answers: Any) -> Control:
    """提交点：**先占位**（发动即占，用户 2026-11-18 签 Q7），再把那张牌交给目标。

    交出的牌必须**仍在弃牌堆**（结算期间可能被别人的技能拿去 —— 那时零副作用返回，
    占位照旧：这次发动已经发生）。要交的是**落进弃牌堆那一步**的实体牌（票 04：不读首条）。
    """
    owner = int(frame.data["skill_owner"])
    target = int(answers["seat"][0])
    state = host.state
    event = move_event(frame)
    if event is None:
        return None
    if not frame.data.get(_YINGYUAN_DONE):
        frame.data[_YINGYUAN_DONE] = True
        card = _yingyuan_used_card(frame)
        if card is not None:
            name = _yingyuan_count_key(card)
            player = state.player(owner)
            if name not in player.yingyuan_names:
                player.yingyuan_names = (*player.yingyuan_names, name)
    if frame.data.get(_YINGYUAN_MOVED):
        return None
    card = _yingyuan_used_card(frame)
    step = _yingyuan_discard_step(event, card) if card is not None else None
    if step is None:
        frame.data[_YINGYUAN_MOVED] = True
        return None
    ids = tuple(
        int(used.card_id)
        for used in step.cards
        if locate(state, int(used.card_id)).zone is Zone.DISCARD
    )
    if not ids:
        frame.data[_YINGYUAN_MOVED] = True
        return None
    control = host.move_in_frame(
        frame,
        state.refs(ids),
        to_zone=ZoneRef(Zone.HAND, target),
        reason=MoveReason.PUT,
        owner=target,
        actor=owner,
    )
    if control == "stay":
        return "stay"
    frame.data[_YINGYUAN_MOVED] = True
    return None


YINGYUAN_FLOW = SkillFlow(
    name="yingyuan",
    steps=(PickSeats(lo=1, hi=1, pool=_other_alive_seats, key="seat"),),
    effect=_yingyuan_effect,
)
"""【应援】的一步流水线：选一名**其他**角色（放弃出口在发动那一问，本步必答）。"""

_YINGYUAN_DEF = SkillDef(
    skill_id=YINGYUAN,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(Hook(Timing.MOVE_AFTER, flow=YINGYUAN_FLOW, condition=_yingyuan_condition),),
    requirement=_REQUIREMENT_YINGYUAN,
    step_requirements={"seat": "将之交给一名其他角色"},
)
"""【应援】：触发技，钩子 + 一步选座位（`preactivated=False` ⇒ 直提态 + 逐步问）。"""


# ---------------------------------------------------------------------------
# SP孙尚香【良助】：当一名角色于**其**出牌阶段内回复体力后，你可以选择一项
# （sp1-sunshangxiang-maliang 票 02；用户 2026-11-18 签 Q1–Q5）
#
#     良助：当一名角色于其出牌阶段内回复体力后，你可以选择一项：1.摸一张牌；2.令其摸两张牌。
#     返乡：觉醒技，准备阶段，若场上有已受伤的角色且你对其发动过"良助"令其以此法获得过牌，
#           你加1点体力上限并回复1点体力，然后失去技能"良助"并获得技能"枭姬"。
#
# 读法（票 02 §1.1 / §2.1）：
# - 「于**其**出牌阶段内」= **回复者自己的**出牌阶段（一手：华佗对别人【青囊】时孙尚香不能
#   对他发动良助）；判据 = `is_own_play_phase(state, 回复者)`；
# - 触发粒度 = **逐事件**（`RECOVER` 帧一次派发一次；单体回复 2 点仍只问一次）；
# - **回复 0 点不算事件**（用户签 Q7）：读 `RECOVERED_AMOUNT_KEY`（帧私有、被体力上限夹过）；
# - 「令其以此法获得过牌」= **只由选项 2 写入**、**整局**寿命的按座位事实（用户签 Q1 / Q2），
#   落 `skill_state` 的座位位段（bit 36..43，照【定乱】的 24..31），失去【良助】时随实例清；
# - 返乡两条件**同一个座位**（一手三源同读，Q3）；**含自己**（用户 2026-11-18 补例：
#   「对自己用选项 2，然后准备阶段自己已受伤也觉醒」）；
# - 次序 = **先加上限、再回复**（一手「觉醒后从 3 勾玉满血变成 4 勾玉满血」），然后失去 / 获得。
# ---------------------------------------------------------------------------

LIANGZHU = hero_skill_id("sunshangxiang_sp", "liangzhu")
"""SP孙尚香【良助】的全限定技能 id。"""

FANXIANG = hero_skill_id("sunshangxiang_sp", "fanxiang")
"""SP孙尚香【返乡】（觉醒技）的全限定技能 id。"""

XIAOJI_SP = hero_skill_id("sunshangxiang_sp", "xiaoji")
"""SP孙尚香 ☆【枭姬】的全限定技能 id（只经【返乡】的 ``grant_skill`` 获得）。"""

_LIANGZHU_DRAW_ONE = "liangzhu:draw_one"
_LIANGZHU_DRAW_TWO = "liangzhu:draw_two"

_LIANGZHU_SHIFT = 36
"""【良助】"我对座位 i 发动过良助②"位段的起始位（整局）。

**为什么从 36 起**：`GameState.skill_state` 的同一个整数里还住着别的位段——0..22 是 A 族阶段位
（每个出牌阶段清）、24..31 是【定乱】的整局座位位段、32..35 是【慎行】的本阶段次数。本事实是
**整局**位，故取 36..43（`int` 无位宽上限；与【定乱】同一条理由）。
"""

_LIANGZHU_SEAT_BITS = 0xFF << _LIANGZHU_SHIFT
"""座位位段：bit (36 + i) = **座位 i 被我用过良助②**（整局至多一次，无上限）。"""

_LIANGZHU_DRAWN = "liangzhu_drawn"
"""帧私有：这一次良助的摸牌已经发过（挂起续跑不重摸——照【涅槃】`_NIEPAN_DRAWN` 范式）。"""

_FANXIANG_STAGE = "fanxiang:stage"
"""帧私有段机游标：``maxlife`` / ``recover`` / ``grant`` / ``done``。"""

_REQUIREMENT_LIANGZHU = (
    "当一名角色于其出牌阶段内回复体力后，你可以选择一项：1.摸一张牌；2.令其摸两张牌。"
)
"""【良助】的牌面逐字（用户资产；OL 官网页同文）。"""

_REQUIREMENT_FANXIANG = (
    "觉醒技，准备阶段，若场上有已受伤的角色且你对其发动过\"良助\"令其以此法获得过牌，"
    "你加1点体力上限并回复1点体力，然后失去技能\"良助\"并获得技能\"枭姬\"。"
)
"""【返乡】的牌面逐字（用户资产；OL 官网页同义）。"""


def _liangzhu_instance(state: GameState, owner: int) -> Any:
    """``owner`` 名下的【良助】实例（不在场 = ``None``）。"""
    from .catalog import resolve_instances

    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == owner and instance.skill_id == LIANGZHU:
            return instance
    return None


def liangzhu_used_on(state: GameState, owner: int, seat: int) -> bool:
    """``owner`` 是否**对这个座位**发动过【良助】②（整局事实的唯一读点）。"""
    instance = _liangzhu_instance(state, owner)
    if instance is None:
        return False
    bits = int(state.skill_state.get(instance_key(instance), 0))
    return bool(bits >> (_LIANGZHU_SHIFT + int(seat)) & 1)


def _mark_liangzhu_used(state: GameState, owner: int, seat: int) -> None:
    """落"我对这个座位用过良助②"（唯一写入口；实例不在场时零动作）。"""
    instance = _liangzhu_instance(state, owner)
    if instance is None:
        return None
    key = instance_key(instance)
    state.skill_state[key] = state.skill_state.get(key, 0) | (
        1 << (_LIANGZHU_SHIFT + int(seat))
    )
    return None


def _liangzhu_condition(host: Any, frame: Frame) -> bool:
    """触发条件：回复发生在**回复者自己的出牌阶段**，且这次**真的回复了 ≥1 点**。

    「其」= 回复体力的那名角色（一手：华佗对别人【青囊】时不能发动），故判据读帧的
    ``targets[0]``（RECOVER 帧的回复者）而不是持有者的阶段。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    targets = tuple(frame.data.get("targets") or ())
    if not targets:
        return False
    recoverer = int(targets[0])
    state = host.state
    if not state.player(recoverer).alive:
        return False
    if not is_own_play_phase(state, recoverer):
        return False
    return int(frame.data.get(RECOVERED_AMOUNT_KEY, 0)) > 0


def _liangzhu_effect(host: Any, frame: Frame, answers: Any) -> Control:
    """提交点：选项 1 = 我摸一张；选项 2 = **回复者**摸两张 + 记一枚按座位的整局事实。

    摸牌可能内联触发"获得牌后"并挂起（【清俭】一类）——游标**先写再摸**（挂起 = 移动已发生），
    故续跑既不重摸、也不重复记事实。
    """
    owner = int(frame.data["skill_owner"])
    target = int(tuple(frame.data["targets"])[0])
    choice = str(answers.get("option") or "")
    if frame.data.get(_LIANGZHU_DRAWN):
        return None
    frame.data[_LIANGZHU_DRAWN] = True
    if choice == _LIANGZHU_DRAW_TWO:
        # 「令其以此法获得过牌」= **只由选项 2** 写入（用户 2026-11-18 签 Q1）；
        # 记在搬牌**之前**（先写再摸：挂起 = 这次发动已经发生）。
        _mark_liangzhu_used(host.state, owner, target)
        return host.draw_for_hand(frame, target, 2)
    return host.draw_for_hand(frame, owner, 1)


LIANGZHU_FLOW = SkillFlow(
    name="liangzhu",
    steps=(
        # 二选一（「可以选择一项」）：放弃出口在**发动那一问**，本步必答。
        PickOption(
            options=(_LIANGZHU_DRAW_ONE, _LIANGZHU_DRAW_TWO),
            optional=False,
            key="option",
        ),
    ),
    effect=_liangzhu_effect,
)
"""【良助】的一步流水线：二选一（两项恒可执行 ⇒ 永不置灰）。"""

_LIANGZHU_DEF = SkillDef(
    skill_id=LIANGZHU,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(Hook(Timing.RECOVER_AFTER, flow=LIANGZHU_FLOW, condition=_liangzhu_condition),),
    requirement=_REQUIREMENT_LIANGZHU,
    step_requirements={"option": "选择一项：1.摸一张牌；2.令其摸两张牌"},
)
"""【良助】：`RECOVER_AFTER` 的**首个载体**（帧外事件：任何人的出牌阶段都可能触发）。"""


def _fanxiang_condition(host: Any, frame: Frame) -> bool:
    """觉醒条件：**存在一个座位**同时满足「已受伤」∧「我对它用过良助②」（同一个座位，Q3）。

    时机半边（自己的准备阶段）由 :func:`~sgs.skills.awakening._awakening_verdict` 恒判。
    「场上有已受伤的角色」**含自己**（用户 2026-11-18 补例）。
    """
    verdict = _awakening_verdict(host, frame, FANXIANG)
    if verdict is not None:
        return verdict
    owner = int(frame.data[MATCH_OWNER_KEY])
    state = host.state
    return any(
        state.player(seat).hp < state.player(seat).hp_max
        and liangzhu_used_on(state, owner, seat)
        for seat in alive_seats(state)
    )


def _fanxiang_effect(host: Any, frame: Frame, answers: Any) -> Control:
    """提交点：+1 上限（`MAXLIFE` 帧）→ 回复 1 点（`RECOVER` 帧）→ 失去【良助】→ 获得 ☆【枭姬】。

    段机住帧私有游标（照【天翊】）：每段"先写游标再压帧 / 授予"，重入既不重做也不漏做。
    次序 = **先加上限、再回复**（一手「觉醒后从 3 勾玉满血变成 4 勾玉满血」）。
    """
    del answers
    owner = int(frame.data["skill_owner"])
    frame.data[_AWAKENING_COMMITTED] = owner
    stage = frame.data.get(_FANXIANG_STAGE)
    if stage is None:
        frame.data[_FANXIANG_STAGE] = "recover"
        host.raise_hp_max(owner, 1)
        return "stay"
    if stage == "recover":
        frame.data[_FANXIANG_STAGE] = "grant"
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
    if stage == "grant":
        frame.data[_FANXIANG_STAGE] = "done"
        state = host.state
        if not state.player(owner).alive:
            # 觉醒过程中阵亡（极端情形）：后续段不再结算（照【破势】/【勤学】）。
            return None
        host.lose_skill(owner, LIANGZHU, frame=frame)
        host.grant_skill(owner, XIAOJI_SP, frame=frame)
        return None
    return None


FANXIANG_FLOW = SkillFlow(name="fanxiang", steps=(), effect=_fanxiang_effect)
"""【返乡】的零步流水线：四段全在 effect 里（"先变更状态、再压帧 / 授予"表达不成步骤）。"""

_FANXIANG_DEF = SkillDef(
    skill_id=FANXIANG,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.AWAKENING,
    hooks=(Hook(Timing.PHASE_PREPARE, flow=FANXIANG_FLOW, condition=_fanxiang_condition),),
    requirement=_REQUIREMENT_FANXIANG,
)
"""【返乡】：觉醒技（强制发动，不问"是否发动"），自己的准备阶段。"""

SUNSHANGXIANG_SP_SKILL_DEFS: tuple[SkillDef, ...] = (_LIANGZHU_DEF, _FANXIANG_DEF)
"""SP孙尚香的技能定义（☆【枭姬】住 :mod:`sgs.skills.move_after`）。"""


# ---------------------------------------------------------------------------
# SP武将组1·诸葛瑾【缓释】（zhugejin-sp-mou 票 05；框架票 03 落地的「选牌者」维）
#
#     当一名角色的判定牌生效前，你可以令其观看你的手牌并选择你的一张牌，
#     然后你用此牌代替判定牌。
#
# 三条口径：
#
# - **形状** = 改判窗口的**能力位**（`rejudge_capable`），但选牌者不是持有者
#   （`rejudge_chooser = SUBJECT`）⇒ 窗口走三步流：问持有者「是否发动」→ **被判定者**在持有者的
#   手牌里挑一张（不可放弃）→ 再问持有者「是否用这张牌改判」（可放弃）。**不挂钩子**——钩子会被
#   派发在改判窗口**之前**，违反规则 §11.3 L1264 的「从当前回合角色起、逆时针」（用户 2026-12-05
#   D1①；框架 `src/sgs/engine/steps.py:_rejudge_subject_offer`）；
# - **区域** = 只手牌：牌面明写「观看你的手牌」⇒ W4-3「描述指明区域的按描述」，**不含装备区**；
# - **代替档** = `rejudge_original_to` 缺省 `DISCARD`（规则 §11.3 L1257–1258：原判定牌进弃牌堆、
#   改判者不获得），与【鬼道】的 `HAND`（替换）相反。
# ---------------------------------------------------------------------------

HUANSHI = hero_skill_id("zhugejin", "huanshi")
"""SP诸葛瑾【缓释】的全限定技能 id。"""

_REQUIREMENT_HUANSHI = "令其观看你的手牌并选择你的一张牌，然后你用此牌代替判定牌"

# 三步流的逐步文案（键 = 询问 `skill_id` 冒号后那段；投影 `_step_requirement` 读）。
_HUANSHI_STEP_REQUIREMENTS = {
    "activate": "令被判定者观看你的手牌并选择你的一张牌，代替此判定牌。",
    "card": "观看其手牌，选择其中一张作为新的判定牌。",
    "confirm": "是否用这张选择的牌代替此判定牌？",
}

_HUANSHI_DEF = SkillDef(
    skill_id=HUANSHI,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    rejudge_capable=True,
    rejudge_zones=(Zone.HAND,),
    rejudge_chooser=RejudgeChooser.SUBJECT,
    requirement=_REQUIREMENT_HUANSHI,
    step_requirements=_HUANSHI_STEP_REQUIREMENTS,
)
"""【缓释】：改判窗口的 SUBJECT 档（三步流由引擎的 `_rejudge_window` 消费）。"""


# ---------------------------------------------------------------------------
# SP武将组1·诸葛瑾【弘援】（zhugejin-sp-mou 票 01；用户 2026-12-05 签 Q1 / Q2）
#
#     摸牌阶段，你可以少摸一张牌，令至多两名其他角色各摸一张牌。
#
# 三条口径：
#
# - **形状** = 阶段体入口（`PHASE_DRAW` 上的一条钩子 + 一步选座流水线），样板 = 界张辽
#   【突袭】（`phase_body.py` 的 `JIE_TUXI_FLOW`）：钩子跑在**基础摸牌之前**，故"少摸"
#   改的是本阶段将要摸的张数；
# - **代价闸**（用户 Q2）：「少摸」类技能要支付 cost，**本阶段摸牌数付得起才可发动**——
#   摸牌数 < 1 时连"是否发动"都不问。仓内 `draw_phase_count` 是阶段体帧外的状态，故这一
#   闸只能落在 `Hook.condition`（拿得到 ``host``）而不是 ``PhaseBodySkill.available``；
# - **目标池**（用户 Q1「至少1人至多2人」）= 除自己外的存活角色，1–2 名、可少选
#   （``lo=1, hi=2, optional=True``；第一问放弃 ⇒ 整条流水线取消 = 没发动）。
# ---------------------------------------------------------------------------

HONGYUAN = hero_skill_id("zhugejin", "hongyuan")
"""SP诸葛瑾【弘援】的全限定技能 id。"""

_HONGYUAN_PAID = "hongyuan_paid"
"""帧私有：这一发动已经把"少摸一张"付掉（摸牌内联挂起后续跑不重复付）。"""

_HONGYUAN_DRAWN = "hongyuan_drawn"
"""帧私有：已经摸过的座位（逐座摸牌逐个走；挂起续跑不重摸同一人）。"""

_REQUIREMENT_HONGYUAN = "摸牌阶段，你可以少摸一张牌，令至多两名其他角色各摸一张牌"


def _hongyuan_pool(
    state: GameState, frame: Frame, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """``PickSeats`` 的池：**其他**存活角色（「其他角色」不含自己，默认读法（二）②）。"""
    del frame
    return tuple(
        player.seat
        for player in state.players
        if player.alive and player.seat != owner and player.seat not in chosen
    )


def _hongyuan_condition(host: Any, frame: Frame) -> bool:
    """触发条件：自己的摸牌阶段 ∧ 摸牌数 ≥ 1（付得起"少摸一张"）∧ 至少一名其他角色。

    第一条是"这条阶段体技能属于谁"的自校（派发环会遍历每个存活实例）；第二条就是用户
    2026-12-05 Q2 的 cost 闸——摸牌数被别的"少摸 / 改为"扣到 0 时，这一问**不出现**。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    state = host.state
    if state.turn_seat != owner:
        return False
    if host.draw_phase_count() < 1:
        return False
    return bool(_hongyuan_pool(state, frame, owner, ()))


def _hongyuan_effect(host: Any, frame: Frame, answers: Any) -> Control:
    """提交点：先付"少摸一张"，再令每个被选角色各摸一张（逐座，座位序）。

    两段各一个帧私有游标：支付只做一次（``_HONGYUAN_PAID``）、逐座摸牌的进度住
    ``_HONGYUAN_DRAWN``（摸牌会内联派发"获得牌后"的钩子并挂起，续跑既不重付也不重摸）。
    已选座位在途中阵亡 ⇒ 跳过（给死者摸牌没有意义，G9 / G11）。
    """
    owner = int(frame.data["skill_owner"])
    if not frame.data.get(_HONGYUAN_PAID):
        frame.data[_HONGYUAN_PAID] = True
        host.reduce_draw_phase_by(owner, 1)
    drawn: list[int] = frame.data.setdefault(_HONGYUAN_DRAWN, [])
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


HONGYUAN_FLOW = SkillFlow(
    name="hongyuan",
    steps=(
        # 「至多两名其他角色」：1–2 名、可少选（``optional=True`` ⇒ 第二问起有 ``Pass``；
        # 第一问就放弃 ⇒ 整条流水线取消，"少摸一张"还没付，零副作用）。
        PickSeats(lo=1, hi=2, pool=_hongyuan_pool, optional=True),
    ),
    effect=_hongyuan_effect,
)
"""【弘援】的一步流水线：选 1–2 名其他角色 → 少摸一张 + 各自摸一张。"""

_HONGYUAN_DEF = SkillDef(
    skill_id=HONGYUAN,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(Hook(Timing.PHASE_DRAW, flow=HONGYUAN_FLOW, condition=_hongyuan_condition),),
    requirement=_REQUIREMENT_HONGYUAN,
    step_requirements={"seat": "选择至多两名其他角色，各摸一张牌"},
)
"""【弘援】：摸牌阶段的阶段体入口（代价闸住 ``Hook.condition``）。"""

ZHUGEXUN_SKILL_DEFS: tuple[SkillDef, ...] = (_HUANSHI_DEF, _HONGYUAN_DEF)
"""SP诸葛瑾的技能定义（【明哲】是 D 族声明，住 :mod:`sgs.skills.move_after`）。

【缓释】= 改判窗口的 SUBJECT 档（票 05；三步流由票 03 的框架件消费，本模块只声明）。
"""


# ---------------------------------------------------------------------------
# 夏侯霸（SP武将组1；sp1-xiahouba 票 01/02）
#
#     豹变　锁定技，若你的体力值：不大于3，你视为拥有技能“挑衅”；不大于2，你视为拥有
#           技能“咆哮”；为1，你视为拥有技能“神速”。
#     ☆挑衅（A 族）/ ☆咆哮（P 族）/ ☆神速（L 族）三条 ☆ 技能住各自的族模块；本模块只放
#     **豹变**（派生源）与 **☆咆哮**（P 族的纯修饰器 + 只公告钩子，与张飞【咆哮】共用
#     回调）。
#
# 用户 2026-12-08 的口径：视为拥有的技能是**普通实例**（可删除 / 无效 / 复制），A 被失效 /
# 失去 ⇒ B 直接**失去**（不是失效），A 恢复 / 重新获得 ⇒ B 自动重新获得。落点 =
# `SkillDef.derived_skills` + `SkillSourceKind.DERIVED`（票 02 的框架）。
# ---------------------------------------------------------------------------

BAOBIAN = hero_skill_id("xiahouba", "baobian")
"""夏侯霸【豹变】的全限定技能 id（派生源）。"""

XIAHOUBA_TAOXIN = hero_skill_id("xiahouba", "taoxin")
"""夏侯霸 ☆【挑衅】的全限定技能 id（A 族，住 :mod:`sgs.skills.active`）。"""

XIAHOUBA_PAOXIAO = hero_skill_id("xiahouba", "paoxiao")
"""夏侯霸 ☆【咆哮】的全限定技能 id。"""

XIAHOUBA_SHENSU = hero_skill_id("xiahouba", "shensu")
"""夏侯霸 ☆【神速】的全限定技能 id（L 族，住 :mod:`sgs.skills.phase_body`）。"""


def _baobian_hp_at_most(limit: int):
    """【豹变】的派生命题：**当前**体力值 ≤ ``limit``（派生层每次解析现算，不读缓存）。"""
    def _condition(state: GameState, seat: int) -> bool:
        return int(state.player(int(seat)).hp) <= int(limit)

    return _condition


_REQUIREMENT_BAOBIAN = (
    "锁定技，若你的体力值：不大于3，你视为拥有技能“挑衅”；"
    "不大于2，你视为拥有技能“咆哮”；为1，你视为拥有技能“神速”"
)

_BAOBIAN_DEF = SkillDef(
    skill_id=BAOBIAN,
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    derived_skills=(
        DerivedSkill(XIAHOUBA_TAOXIN, _baobian_hp_at_most(3)),
        DerivedSkill(XIAHOUBA_PAOXIAO, _baobian_hp_at_most(2)),
        DerivedSkill(XIAHOUBA_SHENSU, _baobian_hp_at_most(1)),
    ),
    requirement=_REQUIREMENT_BAOBIAN,
)
"""【豹变】：锁定技 + 三条派生技能（阈值 ≤3 / ≤2 / =1）。"""

_XIAHOUBA_PAOXIAO_DEF = SkillDef(
    skill_id=XIAHOUBA_PAOXIAO,
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    # 与张飞【咆哮】① 逐字相同：共用 `COUNT_LIMIT` 回调 + 只公告钩子（skills-voice 票 02 的
    # 同一份谓词）。本 ☆ 版**没有**界版 ②（被【闪】抵消后的加伤），不抄。
    hooks=(
        Hook(
            Timing.USE_ON_USE,
            handler=lambda host, frame: None,
            condition=_paoxiao_announces_own_slash,
            forced=True,
            announce=True,
            announce_only=True,
        ),
    ),
    modifiers=(Modifier(ModifierPoint.COUNT_LIMIT, _paoxiao_count_limit),),
    requirement="锁定技，你使用【杀】无次数限制",
)
"""☆【咆哮】：锁定技 + `COUNT_LIMIT` 无上限（与张飞【咆哮】共用回调）。"""


# ---------------------------------------------------------------------------
# 伏完（SP武将组1；sp1-fuwan-dingfeng 票 01；用户 2026-12-08 签）
#
#     谋溃　当你使用【杀】指定一名角色为目标后，你可以选择一项：1.摸一张牌；2.弃置该角色
#           的一张牌。若如此做，当此【杀】被该角色的【闪】抵消时，其弃置你的一张牌。
#
# 三段落点（`shapes.md` §2「手写询问（循环 / 逐目标）」+「接缝」）：
#
# - **时机** = `USE_AFTER_DESIGNATE_TARGET`（指定目标后 = 规则 §17.4 的 ③）。该时机
#   **一次使用只派发一次**（`targets` 是整表）⇒ 逐目标由帧内游标推进（与界【铁骑】同一
#   姿态）。牌面写「指定**一名**角色为目标后」⇒ **逐目标**（用户 2026-12-08 签 Q1）。
# - **"是否发动"也逐目标**（同日签 Q2）：派发环那一道问**不发**（`forced=True`），两问都由
#   本段的 handler 按目标序号手写——「是否对X发动」+「选择一项」。只对其中一名目标发动因此
#   是合法的。
# - **回打** = `SeamKind.SLASH_CANCELED`（`Timing` 里没有"杀被抵消时"这个节点）。
#   **强制段**（`forced=True`：触发句没有「可以」），判据 = 这一名目标**记了"若如此做"**；
#   由**该目标**（不是伏完）从伏完的手牌 ∪ 装备区挑一张弃置（手牌是隐藏槽）。
#
# 用户 2026-12-08 签的其余口径：选项 2 在目标没牌时**删掉**（Q3）；「若如此做」绑**这一名
# 目标**的这一次发动（Q4）；【闪】的判据 = 该目标的响应窗口被满足（实体闪 / 八卦阵的视为闪 /
# 护驾代付**一律算**，Q5）；伏完没牌 ⇒ 回打整段不发生（Q6）。
# ---------------------------------------------------------------------------

FUWAN_MOUKUI = hero_skill_id("fuwan", "moukui")
"""伏完【谋溃】的全限定技能 id。"""

_MOUKUI_YES = "moukui:yes"
_MOUKUI_DRAW = "moukui:draw"
_MOUKUI_DISCARD = "moukui:discard"
"""三个选项 id：发动确认 + 二选一（`options.js:OPTION_LABELS` 与 `_OPTION_VALUES` 同键）。"""

_MOUKUI_ASK = "hero.fuwan.moukui"
"""【谋溃】"是否发动"的 ``skill_id``（逐目标；`ask_option` 按 ``(skill_id, actor)`` 分桶，
G8 的逐目标序号 `:<seat>` 就拼在它后面）。

**不是** `ask_selection` 的 ``owner=`` 询问位置：`tests/test_ask_points.py` 把模块级
``_ASK_*`` 前缀当作"手写询问位置"的登记口径，故本常量改名 `_MOUKUI_ASK`（2026-12-09
master-reds 修名，值不变 → 记录流 / 界面文案不变）。
"""

_MOUKUI_ASK_OPTION = "hero.fuwan.moukui:option"
"""【谋溃】"选择一项"的 ``skill_id``（逐目标；同上，按 ``skill_id`` 分桶、不是 ``owner``）。"""

_ASK_MOUKUI_DISCARD = "hero.fuwan.moukui.discard"
"""手写询问位置：选项 2 —— 伏完从该目标的区里挑一张弃置。"""

_ASK_MOUKUI_BACKLASH = "hero.fuwan.moukui.backlash"
"""手写询问位置：回打 —— **该目标**从伏完的区里挑一张弃置（`actor` ≠ 持有者）。"""

_MOUKUI_PLAN = "moukui_plan"
"""帧私有：逐目标的决定（座位 → 「摸牌」/「弃牌」/`None` = 放弃；重入不重问）。"""

_MOUKUI_DONE = "moukui_done"
"""帧私有：已经处理完的目标座位（推进游标）。"""

_MOUKUI_TAKEN = "moukui_taken"
"""帧私有：记了"若如此做"的座位（随 `dict(frame.data)` 继承进 RESOLVE 帧）。"""

_MOUKUI_MOVED = "moukui_moved"
"""帧私有：效果已经兑现过的座位（摸牌 / 弃牌都可能内联挂起，重入不重做）。"""

_MOUKUI_PICK = "moukui_pick"
"""帧私有：逐目标选中的那张牌（座位 → 牌 id 元组）。"""

_MOUKUI_BACKLASH_PICK = "moukui_backlash_pick"
"""帧私有：回打选中的牌（座位 → 牌 id 元组）；逐目标分槽，不跨目标串味。"""

_MOUKUI_BACKLASH_DONE = "moukui_backlash_done"
"""帧私有：已经回打过的座位。"""

_MOUKUI_REQUIREMENT = (
    "当你使用【杀】指定一名角色为目标后，你可以选择一项：1.摸一张牌；"
    "2.弃置该角色的一张牌。若如此做，当此【杀】被该角色的【闪】抵消时，其弃置你的一张牌。"
)


def _moukui_condition(host: Any, frame: Frame) -> bool:
    """条件：**我**使用的【杀】指定目标后（其余判据由 handler 逐目标现算）。

    自校两件（`tests/test_hero_catalog.py` 的机械检查）：``MATCH_OWNER_KEY`` 指向我、
    帧的 ``source`` 是我；另要渠道牌是【杀】族（含火 / 雷 / 转化 / 虚拟产物）。
    """
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    card = frame.data.get("card")
    return card is not None and is_slash(behavior_for(card))


def _moukui_can_draw(state: GameState) -> bool:
    """「摸一张牌」此刻可不可执行：两堆合计一张都没有 ⇒ 摸了就是平局，不算候选。

    （`Engine.draw_for_hand` 的短摸出口本来就会判平局；这里先一步不让它成为**唯一**的选项，
    否则会发一条"只能摸牌然后平局"的询问。）
    """
    return bool(state.deck) or bool(state.discard)


def _moukui_options(state: GameState, seat: int) -> tuple[str, ...]:
    """该目标此刻能执行的项（牌面序）：`1.摸一张牌`，目标**有牌**时再加 `2.弃置其一张牌`。"""
    options: list[str] = []
    if _moukui_can_draw(state):
        options.append(_MOUKUI_DRAW)
    player = state.player(int(seat))
    if player.hand or player.equip:
        options.append(_MOUKUI_DISCARD)
    return tuple(options)


def _moukui_effect(
    host: Any, frame: Frame, owner: int, seat: int, choice: str
) -> Control:
    """选项 1 = 伏完摸一张；选项 2 = 伏完在该目标的区里挑一张弃置。"""
    if choice == _MOUKUI_DRAW:
        control = host.draw_for_hand(frame, owner, 1)
        return "stay" if control == "stay" else None
    picks: dict[int, tuple[int, ...]] = frame.data.setdefault(_MOUKUI_PICK, {})
    picked = picks.get(seat)
    if picked is None:
        slots, cards = host.selection_face(
            seat, (Zone.HAND, Zone.EQUIP), reveal_hand=False
        )
        if not cards:
            return None
        answer = host.ask_selection(
            frame,
            owner=_ASK_MOUKUI_DISCARD,
            key=f"moukui:discard:{seat}",
            actor=owner,
            timing=Timing.USE_AFTER_DESIGNATE_TARGET,
            spec=SelectionSpec(
                zones=(Zone.HAND, Zone.EQUIP), total=(1, 1), optional=False
            ),
            face=(slots, cards),
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer) or not answer:
            return None
        picked = tuple(int(card) for card in answer)
        picks[seat] = picked
    control = host.move_in_frame(
        frame,
        host.state.refs(picked),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=seat,
        actor=owner,
    )
    return "stay" if control == "stay" else None


def _moukui(host: Any, frame: Frame) -> Control:
    """段机：逐目标问「是否对X发动」→「选择一项」→ 立刻兑现，并记下"若如此做"。

    **逐目标**是牌面的读法（「指定**一名**角色为目标后」）：多目标【杀】里每名目标各一次
    独立的发动机会，放弃其中一名不影响其余。三件事都住帧私有游标里（``_MOUKUI_PLAN`` /
    ``_MOUKUI_DONE`` / ``_MOUKUI_MOVED``），故摸牌或弃牌内联挂起后重入既不重问也不重做。
    """
    state = host.state
    owner = int(frame.data["skill_owner"])
    targets = tuple(int(seat) for seat in frame.data.get("targets", ()))
    if not targets:
        return None
    plan: dict[int, str | None] = frame.data.setdefault(_MOUKUI_PLAN, {})
    done: list[int] = frame.data.setdefault(_MOUKUI_DONE, [])
    for seat in targets:
        if seat in done:
            continue
        if not state.player(seat).alive:
            done.append(seat)
            continue
        options = _moukui_options(state, seat)
        if not options:
            # 两项此刻都不可执行 ⇒ 这名目标整段不出现（不发没有候选的询问）。
            done.append(seat)
            continue
        if seat not in plan:
            answer = host.ask_option(
                frame,
                owner,
                Timing.USE_AFTER_DESIGNATE_TARGET,
                skill_id=f"{_MOUKUI_ASK}:{seat}",
                options=(_MOUKUI_YES,),
                optional=True,
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                done.append(seat)
                continue
            if isinstance(answer, Pass):
                plan[seat] = None
                done.append(seat)
                continue
            answer = host.ask_option(
                frame,
                owner,
                Timing.USE_AFTER_DESIGNATE_TARGET,
                skill_id=f"{_MOUKUI_ASK_OPTION}:{seat}",
                options=options,
                optional=False,
            )
            if host.suspended(answer):
                return "stay"
            if host.cancelled(answer):
                done.append(seat)
                continue
            plan[seat] = str(answer.choice)
            frame.data.setdefault(_MOUKUI_TAKEN, []).append(seat)
            announce = getattr(host, "announce_skill", None)
            if announce is not None:
                announce(owner, FUWAN_MOUKUI, (seat,))
        choice = plan.get(seat)
        if choice is None:
            done.append(seat)
            continue
        moved: list[int] = frame.data.setdefault(_MOUKUI_MOVED, [])
        if seat not in moved:
            control = _moukui_effect(host, frame, owner, seat, choice)
            if control == "stay":
                return "stay"
            moved.append(seat)
        done.append(seat)
    return None


def _moukui_backlash(host: Any, frame: Frame) -> Control:
    """接缝：此【杀】被**该角色**的【闪】抵消 ⇒ 其弃置伏完的一张牌。

    强制段（触发句没有「可以」）：不问"是否发动"。三段判据都读**别处写下的事实**，不现算：

    - 「该角色」= RESOLVE 帧的**当前目标**（`current_target`，就是刚出【闪】的那一名）；
    - 「若如此做」= 这次使用指定目标后，**这一名**目标记下的 `_MOUKUI_TAKEN`；
    - 伏完没牌 / 已阵亡 ⇒ 整段不发生（阵亡清区后它就是"没牌"）。
    """
    state = host.state
    taken = tuple(frame.data.get(_MOUKUI_TAKEN) or ())
    if not taken:
        return None
    owner = int(frame.data["skill_owner"])
    seat = int(host.current_target(frame))
    if seat not in taken:
        return None
    done: list[int] = frame.data.setdefault(_MOUKUI_BACKLASH_DONE, [])
    if seat in done:
        return None
    holder = state.player(owner)
    if not holder.hand and not holder.equip:
        done.append(seat)
        return None
    picks: dict[int, tuple[int, ...]] = frame.data.setdefault(_MOUKUI_BACKLASH_PICK, {})
    picked = picks.get(seat)
    if picked is None:
        slots, cards = host.selection_face(
            owner, (Zone.HAND, Zone.EQUIP), reveal_hand=False
        )
        if not cards:
            done.append(seat)
            return None
        answer = host.ask_selection(
            frame,
            owner=_ASK_MOUKUI_BACKLASH,
            key=f"moukui:backlash:{seat}",
            actor=seat,
            timing=Timing.RESOLVE_BEFORE_EFFECT,
            spec=SelectionSpec(
                zones=(Zone.HAND, Zone.EQUIP), total=(1, 1), optional=False
            ),
            face=(slots, cards),
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer) or not answer:
            done.append(seat)
            return None
        picked = tuple(int(card) for card in answer)
        picks[seat] = picked
    control = host.move_in_frame(
        frame,
        state.refs(picked),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=owner,
        actor=seat,
    )
    if control == "stay":
        return "stay"
    done.append(seat)
    return None


_MOUKUI_DEF = SkillDef(
    skill_id=FUWAN_MOUKUI,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    # **强制段**：这一条没有派发环的"是否发动"询问——逐目标那一问住在 handler 里
    # （用户 2026-12-08 签 Q2）。`announce` 不置：公告由 handler 在**真的选了一项**时
    # 自己飘（效果级，账本 L1395）。
    hooks=(
        Hook(
            Timing.USE_AFTER_DESIGNATE_TARGET,
            handler=_moukui,
            condition=_moukui_condition,
            forced=True,
        ),
    ),
    seams=(Seam(SeamKind.SLASH_CANCELED, handler=_moukui_backlash, forced=True),),
    requirement=_MOUKUI_REQUIREMENT,
)
"""【谋溃】：逐目标二选一 + 「若如此做」的回打（接缝）。"""


FUWAN_SKILL_DEFS: tuple[SkillDef, ...] = (_MOUKUI_DEF,)
"""伏完的全部技能定义。"""


# ---------------------------------------------------------------------------
# 丁奉（SP武将组1；sp1-fuwan-dingfeng 票 02；用户 2026-12-08 签）
#
#     短兵　你使用【杀】时可以多选择一名距离为1的角色为目标。
#     奋迅　出牌阶段限一次，你可以弃置一张牌，令你本回合计算与一名其他角色的距离视为1。
#           （A 族：声明住 `active.py`，本模块给候选 / 流水线 / 距离覆盖）
#
# 【短兵】的落点 = `USE_DESIGNATE_TARGET`（指定目标时 = 规则 §17.4 的 ①，**早于**「成为
# 目标时」）。追加进 `frame.data["targets"]` 的那一名因此照常吃 ②③④ 与逐目标结算。
# 规则书 §17.4 逐字把【短兵】列进「①指定目标时」类，并写明"增加的目标一般必须满足该牌原本
# 的合法目标条件" ⇒ 池 = `check_targets` 出池 ∧ 你计算距离恰为 1 ∧ 不是已有目标。
#
# 【奋迅】的落点 = A 族两步流水线（弃一张牌 → 一名其他角色）+ `DISTANCE_OVERRIDE`
# （本仓第一条"覆盖最终值"的修饰器；框架见 `ModifierPoint.DISTANCE_OVERRIDE`）+
# 一条 `TURN_END` 簿记段（"本回合"到期清位）。座位住 `skill_state` 的位段 166..173
# （值 = 座位 + 1，0 = 未落位）。
# ---------------------------------------------------------------------------

DINGFENG_DUANBING = hero_skill_id("dingfeng", "duanbing")
DINGFENG_FENXUN = hero_skill_id("dingfeng", "fenxun")

_REQUIREMENT_DUANBING = "你使用【杀】时可以多选择一名距离为1的角色为目标。"
_REQUIREMENT_FENXUN = (
    "出牌阶段限一次，你可以弃置一张牌，令你本回合计算与一名其他角色的距离视为1。"
)

_FENXUN_SHIFT = 166
"""【奋迅】"本回合视为 1 的那个座位"位段的起始位。

**为什么从 166 起**：`skill_state` 是全仓共用的一个 `int`，登记表（
`tests/test_hero_skill_state_bits.py::_BITS`）里最高的一段到 165（谋关羽【义绝】的取消段
158..165）⇒ 本段取 166..173（8 位够 8 人局；值 = 座位 + 1，0 = 本回合没落位）。
"""

_FENXUN_SEAT_BITS = 0xFF << _FENXUN_SHIFT
"""座位位段：bit 166..173 = "本回合我计算与其距离视为 1 的那个座位 + 1"。"""


def _duanbing_pool(
    state: GameState, frame: Frame, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """可选座位：`check_targets` 出池 ∧ 距离 1（你到它）∧ 不是已有目标。

    ``chosen`` 恒为空（只选一名）。池空 ⇒ 这一步不存在（清单渲不出、整条取消）。
    """
    del chosen
    card = frame.data.get("card")
    if card is None:
        return ()
    existing = {int(seat) for seat in frame.data.get("targets", ())}
    return tuple(
        int(seat)
        for seat in check_targets(state, int(owner), card)
        if int(seat) not in existing and distance(state, int(owner), int(seat)) == 1
    )


def _duanbing_condition(host: Any, frame: Frame) -> bool:
    """条件：**我**使用的【杀】指定目标时 ∧ 至少有一名"距离 1、尚不是目标"的合法座位。

    自校两件（`tests/test_hero_catalog.py` 的机械检查）：``MATCH_OWNER_KEY`` 指向我、
    帧的 ``source`` 是我；牌面按**族**判（火 / 雷 / 转化 / 虚拟【杀】一视同仁）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get("source") != owner:
        return False
    card = frame.data.get("card")
    if card is None or not is_slash(behavior_for(card)):
        return False
    return bool(_duanbing_pool(host.state, frame, int(owner), ()))


def _duanbing_effect(host: Any, frame: Frame, answers: Any) -> Control:
    """提交点：把选中的座位**追加**为本次使用的目标（并重排目标序）。

    只写帧私有事实、不搬牌：次数已在 `start_use` 记过，追加的目标在 ②成为目标时 之后照常
    拿到自己的 RESOLVE 帧（`steps.use_push_resolve` 用**当时**的 `targets` 压栈）。
    """
    owner = int(frame.data["skill_owner"])
    picked = tuple(int(seat) for seat in answers.get("seat", ()))
    if not picked:
        return None
    seat = int(picked[0])
    if seat not in _duanbing_pool(host.state, frame, owner, ()):
        return None
    targets = tuple(int(seat_id) for seat_id in frame.data.get("targets", ()))
    if seat in targets:
        return None
    frame.data["targets"] = order_targets(host.state, (*targets, seat))
    return None


DUANBING_FLOW = SkillFlow(
    name="duanbing",
    steps=(PickSeats(lo=1, hi=1, pool=_duanbing_pool, key="seat"),),
    effect=_duanbing_effect,
)
"""【短兵】的单步流水线：点场上那一名"距离 1、尚不是目标"的角色 → 追加为额外目标。"""

_DUANBING_DEF = SkillDef(
    skill_id=DINGFENG_DUANBING,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.USE_DESIGNATE_TARGET,
            flow=DUANBING_FLOW,
            condition=_duanbing_condition,
        ),
    ),
    # 首步是**座位步**、池由条件保证非空 ⇒ 按 `shapes.md` §4 的准入表可以翻（点场上武将）。
    preactivated=True,
    requirement=_REQUIREMENT_DUANBING,
    step_requirements={
        "seat": "选择一名你计算与其距离为 1 的其他角色，令其成为此【杀】的额外目标"
    },
)
"""【短兵】：指定目标时的钩子 + 单步座位流水线（追加目标）。"""


# ---------------------------------------------------------------------------
# 【奋迅】：A 族（声明住 active.py）+ 距离最终值覆盖 + 回合末清位
# ---------------------------------------------------------------------------


def _fenxun_instance(state: GameState, owner: int) -> Any:
    """``owner`` 名下的【奋迅】实例（不在场 = ``None``）。"""
    from .catalog import resolve_instances

    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == owner and instance.skill_id == DINGFENG_FENXUN:
            return instance
    return None


def fenxun_target(state: GameState, owner: int) -> int | None:
    """本回合"视为 1"的那名角色（唯一读点）；没落位 = ``None``。"""
    instance = _fenxun_instance(state, owner)
    if instance is None:
        return None
    bits = int(state.skill_state.get(instance_key(instance), 0))
    stored = (bits & _FENXUN_SEAT_BITS) >> _FENXUN_SHIFT
    return None if stored == 0 else int(stored) - 1


def _mark_fenxun_target(state: GameState, owner: int, seat: int) -> None:
    """落位（唯一写入口；实例不在场时零动作）。"""
    instance = _fenxun_instance(state, owner)
    if instance is None:
        return None
    key = instance_key(instance)
    bits = int(state.skill_state.get(key, 0)) & ~_FENXUN_SEAT_BITS
    state.skill_state[key] = bits | ((int(seat) + 1) << _FENXUN_SHIFT)
    return None


def _clear_fenxun_target(state: GameState, owner: int) -> None:
    """清位（"本回合"到期的唯一出口）。"""
    instance = _fenxun_instance(state, owner)
    if instance is None:
        return None
    key = instance_key(instance)
    state.skill_state[key] = int(state.skill_state.get(key, 0)) & ~_FENXUN_SEAT_BITS
    return None


def fenxun_offers(state: GameState, ctx: Any, current: Any) -> Any:
    """候选：**出牌阶段**的 PLAY 池 ∧ 本阶段没用过 ∧ 付得起 ∧ 有目标（与【青囊】同姿态）。

    闸门读 :func:`sgs.skills.active._can_offer` 那**一份**（本人 / 追加段 / `PLAY` 上下文 /
    `_USED` 位）——缺了它，`CANDIDATES` 会在**每一扇要牌窗口**里把这条主动技塞进去
    （症状 = 无懈窗口里出现一条 `ActivateSkill`，引擎按提供者去解析它 ⇒ 报错）。
    """
    from sgs.state import ActivateSkill

    from .active import _can_offer

    if not _can_offer(state, ctx):
        return current
    if not _fenxun_ready(state, ctx.subject):
        return current
    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _fenxun_ready(state: GameState, seat: int) -> bool:
    """付得起 ∧ 有目标：自己还有牌，且场上还有别的存活角色。"""
    player = state.player(int(seat))
    if not player.hand and not player.equip:
        return False
    return any(other.alive and int(other.seat) != int(seat) for other in state.players)


def fenxun_target_seats(
    state: GameState, frame: Frame, owner: int, chosen: tuple[int, ...]
) -> tuple[int, ...]:
    """目标池：其他存活角色（含装备 / 判定区的判定不需要，只按座位）。"""
    del frame, chosen
    return tuple(
        int(other.seat)
        for other in state.players
        if other.alive and int(other.seat) != int(owner)
    )


def fenxun_effect(host: Any, frame: Frame, answers: Any) -> Control:
    """提交点：先弃成本（游标），再把"本回合的座位"落位。"""
    owner = int(frame.data["source"])
    seats = tuple(int(seat) for seat in answers.get("seat", ()))
    cards = tuple(int(card) for card in answers.get("card", ()))
    if not seats or not cards:
        return None
    if not frame.data.get("fenxun:cost"):
        control = _move_by_source(
            host,
            frame,
            cards,
            to_zone=ZoneRef(Zone.DISCARD),
            owner=owner,
            key="fenxun:cost",
        )
        if control == "stay":
            return "stay"
        frame.data["fenxun:cost"] = True
    if not frame.data.get("fenxun:armed"):
        frame.data["fenxun:armed"] = True
        _mark_fenxun_target(host.state, owner, int(seats[0]))
        announce = getattr(host, "announce_skill", None)
        if announce is not None:
            announce(owner, DINGFENG_FENXUN, (int(seats[0]),))
    return None


def fenxun_distance(state: GameState, ctx: Any, current: Any) -> Any:
    """``DISTANCE_OVERRIDE``：本回合"我计算与其的距离"= 1（覆盖坐骑与其它距离修正）。

    只认**主体侧**（``ctx.owner == ctx.subject``：我在算距离）且只在该座位对；先看"现在是
    不是我的回合"（连续型，无需清位就自然失效），再读落位。
    """
    if ctx.owner != ctx.subject or ctx.target is None:
        return current
    if state.turn_seat != ctx.owner:
        return current
    target = fenxun_target(state, int(ctx.owner))
    if target is None or int(ctx.target) != target:
        return current
    return 1


def fenxun_turn_end_condition(host: Any, frame: Frame) -> bool:
    """簿记段的条件：**我的**回合结束了（别人回合末不动这位段）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    return owner is not None and frame.data.get("source") == owner


def fenxun_turn_end(host: Any, frame: Frame) -> None:
    """``TURN_END`` 簿记段：「本回合」到期 ⇒ 清掉座位位段（静默，不进任何面）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return None
    _clear_fenxun_target(host.state, int(owner))
    return None


DINGFENG_SKILL_DEFS: tuple[SkillDef, ...] = (_DUANBING_DEF,)
"""丁奉住本模块的技能定义（【奋迅】是 A 族，由 `active.py` 的 `ACTIVE_SKILLS` 声明）。"""


MALIANG_SKILL_DEFS: tuple[SkillDef, ...] = (_ZISHU_DEF, _YINGYUAN_DEF)
"""马良的全部技能定义。"""


XIAHOUBA_SKILL_DEFS: tuple[SkillDef, ...] = (_BAOBIAN_DEF, _XIAHOUBA_PAOXIAO_DEF)
"""夏侯霸住本模块的两条（☆挑衅 / ☆神速 住各自族模块，由 CATALOG 末尾并入）。"""


def maliang_skill_definitions() -> tuple[SkillDef, ...]:
    """马良的技能定义（票 01 落地；由 :func:`sp1_skill_definitions` 汇总）。"""
    return MALIANG_SKILL_DEFS


def sunshangxiang_sp_skill_definitions() -> tuple[SkillDef, ...]:
    """SP孙尚香的技能定义（票 02 落地；由 :func:`sp1_skill_definitions` 汇总）。"""
    return SUNSHANGXIANG_SP_SKILL_DEFS


def zhugejin_skill_definitions() -> tuple[SkillDef, ...]:
    """诸葛瑾的技能定义（zhugejin-sp-mou 票 01 落地；由 :func:`sp1_skill_definitions` 汇总）。"""
    return ZHUGEXUN_SKILL_DEFS


def xiahouba_skill_definitions() -> tuple[SkillDef, ...]:
    """夏侯霸的**本模块**技能定义（【豹变】+ ☆【咆哮】；☆挑衅 / ☆神速 住各自的族模块）。"""
    return XIAHOUBA_SKILL_DEFS


def fuwan_skill_definitions() -> tuple[SkillDef, ...]:
    """伏完的技能定义（sp1-fuwan-dingfeng 票 01 落地；由 :func:`sp1_skill_definitions` 汇总）。"""
    return FUWAN_SKILL_DEFS


def dingfeng_skill_definitions() -> tuple[SkillDef, ...]:
    """丁奉住本模块的技能定义（【短兵】；【奋迅】是 A 族，声明住 :mod:`sgs.skills.active`）。"""
    return DINGFENG_SKILL_DEFS


def sp1_skill_definitions() -> tuple[SkillDef, ...]:
    """SP武将组1 的技能定义（由 :data:`sgs.skills.CATALOG` 末尾并入）。"""
    return (
        *maliang_skill_definitions(),
        *sunshangxiang_sp_skill_definitions(),
        *zhugejin_skill_definitions(),
        *xiahouba_skill_definitions(),
        *fuwan_skill_definitions(),
        *dingfeng_skill_definitions(),
    )

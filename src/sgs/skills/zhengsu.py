"""整肃机制（皇甫嵩票 03，用户 2026-12-02 逐条裁定）。

一个**座位级的回合任务**：出牌阶段开始时从擂进 / 变阵 / 鸣止里选一项，本回合的弃牌阶段
结束时判定成败；成功 ⇒ 领「整肃奖励」（摸两张 / 回复 1 点）。

- **判据只写这一份**（三条任务 + 奖励 + 组件文案）。严包后续武将（朱儁 / 蒋琬……）只挂钩子、
  不重写判据。
- **增量记账、不存牌列表**：擂进只需要"上一张的点数 + 还严格递增吗"，变阵 / 鸣止只需要
  一个花色位掩码 ⇒ 状态是一个 `int`（:data:`Player.zhengsu_state` 的位段见下）加一个
  `str | None`（:data:`Player.zhengsu_kind`）。
- **只在有任务时动作**：`note_use` / `note_discard` 先看 `kind`，没有任务直接返回 ⇒
  没有皇甫嵩的对局零开销、零记录（金录像逐字节不变）。

位段（``Player.zhengsu_state``）::

    bits  0..7   used        出牌阶段使用过的牌数
    bit   8      rank_ok     到目前为止点数严格递增
    bits  9..15  last_rank   上一张使用的牌的点数（0 = 还没有）
    bits 16..19  suit_mask   使用过的牌的花色位（Suit 的 4 个值各一位）
    bits 20..27  discarded  弃牌阶段弃置过的牌数
    bits 28..31  discard_mask 被弃置的牌的花色位
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from sgs.data import Suit, color_of_suit  # noqa: F401  （对外文档里的口径引用）
from sgs.state import FrameKind, Pass, Player
from sgs.timing import Timing

from .catalog import MATCH_OWNER_KEY
from .flow import FlowAnswers, PickOption, SkillFlow

__all__ = [
    "ZHENGJUN_FLOW",
    "ZHENGJUN_REQUIREMENT",
    "ZHENGJUN_REWARD_FLOW",
    "ZHENGSU_LABELS",
    "ZHENGSU_OPTIONS",
    "ZhengsuKind",
    "clear_zhengsu",
    "note_discard",
    "note_use",
    "succeeded",
]


class ZhengsuKind(str, Enum):
    """三种整肃。值是**载荷 / 记录里的字面量**（进 `SkillActivationQuery` 的选项 id）。"""

    JINJIN = "zhengjun:jinjin"
    BIANZHEN = "zhengjun:bianzhen"
    MINGZHI = "zhengjun:mingzhi"


ZHENGSU_OPTIONS: tuple[str, ...] = (
    ZhengsuKind.JINJIN.value,
    ZhengsuKind.BIANZHEN.value,
    ZhengsuKind.MINGZHI.value,
)
"""整肃三选一的闭集（与 ``hero_yan`` 的选项步共用）。"""

ZHENGSU_LABELS: dict[str, str] = {
    ZhengsuKind.JINJIN.value: "整肃-擂进",
    ZhengsuKind.BIANZHEN.value: "整肃-变阵",
    ZhengsuKind.MINGZHI.value: "整肃-鸣止",
}
"""座位标签文案（用户点名：「整肃-擂进」这样）。"""

ZHENGSU_DESCRIPTIONS: dict[str, str] = {
    ZhengsuKind.JINJIN.value: "出牌阶段内，使用过至少三张牌，且这些牌的点数均严格递增。",
    ZhengsuKind.BIANZHEN.value: "出牌阶段内，使用过至少两张牌，且这些牌的花色均相同。",
    ZhengsuKind.MINGZHI.value: "弃牌阶段内，弃置过至少两张牌，且这些牌的花色均不相同。",
}
"""悬浮描述（tips 的对应效果；**括号里的用户说明不上界面**，用户 2026-12-02 第 2 条）。"""

REWARD_DRAW_TWO = "zhengjun:draw_two"
REWARD_RECOVER_ONE = "zhengjun:recover_one"
ZHENGSU_REWARDS: tuple[str, ...] = (REWARD_DRAW_TWO, REWARD_RECOVER_ONE)

GIVE_OTHER = "zhengjun:give"
"""「可以令一名其他角色也获得奖励」的**意向**选项（用户 2026-12-02 第 2 窗裁定）。

牌面「**可以**令一名其他角色也获得」= 这句话必含放弃出口（账本「技能描述里的『可以』」）
⇒ 先问一句「令一名其他角色也获得奖励」+ `Pass`（不给了），选定了再点座位上的人。
自己的奖励**不是**「可以」：整肃成功即强制获得，没有发动询问、也不能取消。
"""

# 位段
_USED_MASK = 0xFF
_RANK_OK = 1 << 8
_RANK_SHIFT = 9
_LAST_RANK_MASK = 0x7F
_SUIT_SHIFT = 16
_SUIT_MASK = 0xF << _SUIT_SHIFT
_DISCARDED_SHIFT = 20
_DISCARDED_MASK = 0xFF << _DISCARDED_SHIFT
_DISCARD_SUIT_SHIFT = 28
_DISCARD_SUIT_MASK = 0xF << _DISCARD_SUIT_SHIFT


def set_zhengsu(player: Player, kind: str) -> None:
    """给座位挂一项整肃任务（本轮开始）——同一座位一次只挂一项。"""
    player.zhengsu_kind = str(kind)
    player.zhengsu_state = _RANK_OK  # 「还没有上一张」= 递增成立


def clear_zhengsu(player: Player) -> None:
    player.zhengsu_kind = None
    player.zhengsu_state = 0


def _used(bits: int) -> int:
    return bits & _USED_MASK


def _last_rank(bits: int) -> int:
    return (bits >> _RANK_SHIFT) & _LAST_RANK_MASK


def _suit_mask(bits: int) -> int:
    return (bits >> _SUIT_SHIFT) & 0xF


def _discarded(bits: int) -> int:
    return (bits >> _DISCARDED_SHIFT) & 0xFF


def _discard_mask(bits: int) -> int:
    return (bits >> _DISCARD_SUIT_SHIFT) & 0xF


def note_use(player: Player, card: Any) -> None:
    """记一次**出牌阶段的使用**（擂进比点数、变阵比花色；鸣止不记）。"""
    kind = player.zhengsu_kind
    if kind not in (ZhengsuKind.JINJIN.value, ZhengsuKind.BIANZHEN.value):
        return
    bits = player.zhengsu_state
    count = min(_used(bits) + 1, _USED_MASK)
    bits = (bits & ~_USED_MASK) | count
    if card.suit is not None:
        # 花色**累积**（位掩码），不是覆盖：变阵要看"这些牌的花色是否全同"。
        mask = _suit_mask(bits) | (1 << _suit_bit(card.suit))
        bits = (bits & ~_SUIT_MASK) | (mask << _SUIT_SHIFT)
    if kind == ZhengsuKind.JINJIN.value:
        rank = card.rank or 0
        last = _last_rank(bits)
        ok = bool(bits & _RANK_OK) and (last == 0 or rank > last)
        bits = (bits & ~_RANK_OK) | (_RANK_OK if ok else 0)
        bits = (bits & ~(_LAST_RANK_MASK << _RANK_SHIFT)) | (rank << _RANK_SHIFT)
    player.zhengsu_state = bits


def _suit_bit(suit: Any) -> int:
    order = {"spade": 0, "heart": 1, "club": 2, "diamond": 3}
    value = suit.value if hasattr(suit, "value") else str(suit)
    return order.get(value, 0)


def note_discard(player: Player, cards: Any) -> None:
    """记**弃牌阶段的弃置**（鸣止：花色互不相同）。来源不限（用户 2026-12-02 第 6 条）。"""
    if player.zhengsu_kind != ZhengsuKind.MINGZHI.value:
        return
    bits = player.zhengsu_state
    for card in cards:
        count = min(_discarded(bits) + 1, 0xFF)
        bits = (bits & ~_DISCARDED_MASK) | (count << _DISCARDED_SHIFT)
        if getattr(card, "suit", None) is not None:
            # 重复的花色也照记一位：`succeeded` 用"掩码位数 == 张数"判"花色互不相同"，
            # 重复时两者不等，判据自然失败（不需要在记账期单独判失败）。
            mask = _discard_mask(bits) | (1 << _suit_bit(card.suit))
            bits = (bits & ~_DISCARD_SUIT_MASK) | (mask << _DISCARD_SUIT_SHIFT)
    player.zhengsu_state = bits


def succeeded(player: Player) -> bool:
    """这次整肃**未失败**吗（三条判据各自的"至少 N 张"门槛也在里面）。"""
    kind = player.zhengsu_kind
    bits = player.zhengsu_state
    if kind == ZhengsuKind.JINJIN.value:
        return _used(bits) >= 3 and bool(bits & _RANK_OK)
    if kind == ZhengsuKind.BIANZHEN.value:
        return _used(bits) >= 2 and bin(_suit_mask(bits)).count("1") <= 1
    if kind == ZhengsuKind.MINGZHI.value:
        discarded = _discarded(bits)
        return discarded >= 2 and bin(_discard_mask(bits)).count("1") == discarded
    return False


ZHENGJUN_REQUIREMENT = (
    "出牌阶段开始时，你可以选择一项「整肃」，然后本回合的弃牌阶段结束后，若「整肃」未失败，"
    "你获得「整肃」奖励，并可以令一名其他角色也获得「整肃」奖励。"
)

_ZHENGJUN_STAGE = "zhengjun_stage"
_ZHENGJUN_OTHERS = "zhengjun_others"


def _zhengjun_condition(host: Any, frame: Any) -> bool:
    """自己的出牌阶段开始时（牌面没写"一名角色的"⇒ 只在自己的回合）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    return owner is not None and int(owner) == host.state.turn_seat


def _zhengjun_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    owner = int(frame.data["skill_owner"])
    set_zhengsu(host.state.player(owner), str(answers["choice"]))
    return None


ZHENGJUN_FLOW = SkillFlow(
    name="zhengjun",
    steps=(PickOption(options=ZHENGSU_OPTIONS, optional=False, key="choice"),),
    effect=_zhengjun_effect,
)
"""【整军】选整肃的那一步（一项选项步）。"""


def _zhengjun_reward_condition(host: Any, frame: Any) -> bool:
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or int(owner) != host.state.turn_seat:
        return False
    player = host.state.player(int(owner))
    if player.zhengsu_kind is None:
        return False
    # 注定失败的整肃**不问**"是否发动"（用户 2026-12-02 报障：变阵空过回合也提示发动）。
    return succeeded(player)


def _ask_reward(host: Any, frame: Any, seat: int, label: str) -> Any:
    return host.ask_option(
        frame,
        seat,
        Timing.PHASE_DISCARD_END,
        skill_id=label,
        options=ZHENGSU_REWARDS,
        optional=False,
    )


def _apply_reward(host: Any, frame: Any, seat: int, reward: str) -> Any:
    if reward == REWARD_DRAW_TWO:
        return host.draw_for_hand(frame, seat, 2)
    host.push_frame(
        FrameKind.RECOVER,
        {
            "source": seat,
            "targets": (seat,),
            "card": None,
            "use_timing": frame.data.get("use_timing"),
            "amount": 1,
        },
        timing=Timing.RECOVER_VALUE,
    )
    return None


def _zhengjun_reward_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    """本回合弃牌阶段结束：判定成败 → **强制**自己二选一领奖 → **可以**令一名其他角色也二选一。

    两段的可选性由**牌面**定（用户 2026-12-02 第 2 窗报障：原先写反了）：
    「你获得『整肃』奖励」没有「可以」⇒ 强制（外层钩子 `forced=True`，连"是否发动"都不问）；
    「**可以**令一名其他角色也获得」⇒ 先问一句可放弃的意向（`Pass` = 不给了），再选人。
    """
    del answers
    owner = int(frame.data["skill_owner"])
    player = host.state.player(owner)
    if player.zhengsu_kind is None:
        return None
    stage = frame.data.get(_ZHENGJUN_STAGE)
    if stage is None:
        if not succeeded(player):
            clear_zhengsu(player)
            return None
        frame.data[_ZHENGJUN_STAGE] = "self"
        stage = "self"
    if stage == "self":
        reward = frame.data.get("zhengjun_reward")
        if reward is None:
            answer = _ask_reward(host, frame, owner, "zhengjun:reward")
            if host.suspended(answer):
                return "stay"
            reward = str(answer.choice)
            frame.data["zhengjun_reward"] = reward
        control = _apply_reward(host, frame, owner, reward)
        if control == "stay":
            return "stay"
        frame.data[_ZHENGJUN_STAGE] = "others"
        stage = "others"
    if stage == "others":
        seat = frame.data.get(_ZHENGJUN_OTHERS)
        if seat is None:
            pool = tuple(
                int(other.seat)
                for other in host.state.players
                if other.alive and int(other.seat) != owner
            )
            if not pool:
                clear_zhengsu(player)
                return None
            give = frame.data.get("zhengjun_give")
            if give is None:
                answer = host.ask_option(
                    frame,
                    owner,
                    Timing.PHASE_DISCARD_END,
                    skill_id="zhengjun:give",
                    options=(GIVE_OTHER,),
                    optional=True,
                )
                if host.suspended(answer):
                    return "stay"
                give = not isinstance(answer, Pass)
                frame.data["zhengjun_give"] = give
            if not give:
                clear_zhengsu(player)
                return None
            answer = host.ask_option(
                frame,
                owner,
                Timing.PHASE_DISCARD_END,
                skill_id="zhengjun:others",
                options=tuple(f"seat:{item}" for item in pool),
                optional=False,
            )
            if host.suspended(answer):
                return "stay"
            seat = int(str(answer.choice).split(":", 1)[1])
            frame.data[_ZHENGJUN_OTHERS] = seat
        reward = frame.data.get("zhengjun_other_reward")
        if reward is None:
            answer = _ask_reward(host, frame, int(seat), "zhengjun:other_reward")
            if host.suspended(answer):
                return "stay"
            reward = str(answer.choice)
            frame.data["zhengjun_other_reward"] = reward
        control = _apply_reward(host, frame, int(seat), reward)
        if control == "stay":
            return "stay"
    clear_zhengsu(player)
    return None


ZHENGJUN_REWARD_FLOW = SkillFlow(
    name="zhengjun_reward", steps=(), effect=_zhengjun_reward_effect
)
"""【整军】的结算段（弃牌阶段结束后；零步流水线，全部询问在回调里）。"""

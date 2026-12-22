"""整肃机制（皇甫嵩票 03；zhujun 票 02 起 = **座位上的标记**）。

一个**座位级的回合任务**：出牌阶段开始时从擂进 / 变阵 / 鸣止里选一项挂在该座位上，本回合
的弃牌阶段结束时判定成败；成功 ⇒ 领「整肃奖励」（摸两张 / 回复 1 点）。用户 2026-12-02 的
三轮裁定见 `.scratch/shiji-yan-zhujun/spec.md` §2 与 `issues/02-zhengsu-stack.md`。

- **一项整肃 = 一枚标记**（用户第二轮：「整肃类似于一个标记挂在皇甫嵩身上（一个来源于
  皇甫嵩，一个来源于朱儁）」）：`:class:`~sgs.state.Marker` 的 ``name`` = 「整肃-擂进」、
  ``source_seat`` / ``source_skill_id`` = **授予者**与其技能、``effect`` = **标记自身效果**
  的定义 id、``payload`` = 进度位段。两枚标记都在**持有者**身上（授予者身上没有）；同一
  座位可以同时挂两枚（不同授予者、不同项），同一种整肃不能重复挂（:func:`available_kinds`）。
- **组件的显示寿命**（同一条用户裁定）：「整肃-<名>」的标签按 :func:`impossible` / 成功 /
  已派发三档决定——一旦这一项**已经不可能成功**（用了第二种花色 / 点数链断了 / 弃置出现
  重复花色）就当场不画，不等回合末；派发完的那一枚随标记移去。判据只读标记的 payload，
  故它在**每一次使用 / 弃置之后的投影**里现算（``note_use`` / ``note_discard`` 是唯一写口）。
- **奖励 = 标记自身效果**：两条奖励段（整军 / 厚俸）都声明成 ``carrier = MARKER`` +
  ``Hook(PHASE_DISCARD_END, forced=True)``——标记载体的**激活档**缺省就是武将档（mo-realm 票 01），
  不用再写 ``dispatch_tier``。两枚
  标记在同一座位、同一时机、同一档 ⇒ 派发环给出「先结哪一条」的面（与界徐盛【破军】的
  归还段同一先例）；选完一条后剩下的那条是唯一强制段 ⇒ 不问、直接跑。**每项成功各发一次**
  它授予者的奖励，技能效果不翻倍。
- **判据只写这一份**（三条任务 + 奖励 + 组件文案）。
- **只在有任务时动作**：:func:`note_use` / :func:`note_discard` 先看该座位有没有整肃标记，
  没有就直接返回 ⇒ 没有整肃的对局零开销。

进度位段（``Marker.payload``）::

    bits  0..7   used        出牌阶段使用过的牌数
    bit   8      rank_ok     到目前为止点数严格递增
    bits  9..15  last_rank   上一张使用的牌的点数（0 = 还没有）
    bits 16..19  suit_mask   使用过的牌的花色位（Suit 的 4 个值各一位）
    bits 20..27  discarded   弃牌阶段弃置过的牌数
    bits 28..31  discard_mask 被弃置的牌的花色位

**纯虚拟牌不算进比较**（用户 2026-12-02 签；官方对整肃的暗改，**不推广到别的技能**：
潘濬【观微】一类"使用虚拟 / 转化牌会打断"仍按原口径）：``rank is None`` 的牌照旧计入
"使用过至少 N 张"，但**跳过**点数 / 花色比较（``suit is None`` 本来就跳过花色）；转化牌
继承来源牌的花色 / 点数，照常参与。
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from sgs.data import Color, SkillType, color_of_suit, hero_skill_id  # noqa: F401
from sgs.effects import CarrierKind
from sgs.state import FrameKind, Marker, Pass, Player
from sgs.timing import Timing

from .catalog import (
    MATCH_OWNER_KEY,
    BadgeKind,
    Hook,
    SkillDef,
    mark_round_skill_used,
)
from .flow import FlowAnswers, PickOption, SkillFlow

__all__ = [
    "HOUFENG",
    "HOUFENG_FLOW",
    "HOUFENG_MARK",
    "HOUFENG_REQUIREMENT",
    "ZHENGJUN",
    "ZHENGJUN_FAILURE_VARIANT",
    "ZHENGJUN_FLOW",
    "ZHENGJUN_MARK",
    "ZHENGJUN_REQUIREMENT",
    "ZHENGJUN_SUCCESS_VARIANT",
    "ZHENGSU_LABELS",
    "ZHENGSU_OPTIONS",
    "ZhengsuKind",
    "available_kinds",
    "grant",
    "impossible",
    "is_zhengsu_marker",
    "kind_of",
    "note_discard",
    "note_use",
    "remove",
    "succeeded",
    "zhengsu_markers",
    "zhengsu_skill_definitions",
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
"""标记名 / 座位标签文案（用户点名：「整肃-擂进」这样）。"""

ZHENGSU_DESCRIPTIONS: dict[str, str] = {
    ZhengsuKind.JINJIN.value: "出牌阶段内，使用过至少三张牌，且这些牌的点数均严格递增。",
    ZhengsuKind.BIANZHEN.value: "出牌阶段内，使用过至少两张牌，且这些牌的花色均相同。",
    ZhengsuKind.MINGZHI.value: "弃牌阶段内，弃置过至少两张牌，且这些牌的花色均不相同。",
}
"""标记的 ``description``（= 三选一弹窗每行的解释**同一份**；括号里的用户说明不上界面）。"""

_KIND_BY_LABEL: dict[str, str] = {label: kind for kind, label in ZHENGSU_LABELS.items()}
"""「整肃-<名>」→ 选项 id（``Marker.name`` 的反查源）。"""

REWARD_DRAW_TWO = "zhengjun:draw_two"
REWARD_RECOVER_ONE = "zhengjun:recover_one"
ZHENGSU_REWARDS: tuple[str, ...] = (REWARD_DRAW_TWO, REWARD_RECOVER_ONE)

GIVE_OTHER = "zhengjun:give"
"""「可以令一名其他角色也获得奖励」的**意向**选项（用户 2026-12-02 第 2 窗裁定）。

牌面「**可以**令一名其他角色也获得」= 这句话必含放弃出口（账本「技能描述里的『可以』」）
⇒ 先问一句「令一名其他角色也获得奖励」+ `Pass`（不给了），选定了再点座位上的人。
自己的奖励**不是**「可以」：整肃成功即强制获得，没有发动询问、也不能取消。
"""

# ---- 两条授予技能 / 两条标记效果定义 ----------------------------------------

ZHENGJUN = hero_skill_id("huangfusong", "zhengjun")
HOUFENG = hero_skill_id("zhujun", "houfeng")
"""两个**授予者**的技能 id（``Marker.source_skill_id``；也是"失去技能清标记"的判据）。"""

ZHENGJUN_MARK = f"{ZHENGJUN}_mark"
HOUFENG_MARK = f"{HOUFENG}_mark"
"""两条**标记自身效果**的定义 id（``Marker.effect``；与授予技能 id **不撞** ⇒ 不会在该
座位的实例去重里被武将牌上的那份吃掉，先例 = 界徐盛【破军】的 ``_return`` 段）。"""

_MARK_OF_SKILL: dict[str, str] = {ZHENGJUN: ZHENGJUN_MARK, HOUFENG: HOUFENG_MARK}
_MARK_EFFECTS: tuple[str, ...] = (ZHENGJUN_MARK, HOUFENG_MARK)

ZHENGJUN_SUCCESS_VARIANT = "成功"
ZHENGJUN_FAILURE_VARIANT = "失败"
"""【整军】台词的两个**变体目录名**（skills-voice 票 02；``.scratch/skills-voice/spec.md`` §3）。

它们是**自由串**：引擎只把它塞进 :attr:`~sgs.engine.SkillActivation.variant`，规则一层不读；
接入层 / 前端按它去下一层目录（``voice/整军/成功/``、``voice/整军/失败/``）。素材命名规则
（``皇甫嵩_整军_1/2`` = 成功、``_3`` = 失败）是搬运脚本的事，不在引擎里。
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

_USE_KINDS = (ZhengsuKind.JINJIN.value, ZhengsuKind.BIANZHEN.value)
"""会记"出牌阶段的使用"的两项（鸣止只在弃牌阶段记弃置）。"""

_ONLY_DISCARD_KIND = ZhengsuKind.MINGZHI.value


# ---------------------------------------------------------------------------
# 标记的读写（进度的唯一写口 = 这里的两个 note_*，与旧实现"技能自己写字段"同姿态）
# ---------------------------------------------------------------------------


def is_zhengsu_marker(marker: Marker) -> bool:
    """这枚标记是不是**整肃任务**（判据 = 它的效果定义是两条整肃效果之一）。

    不认标记名：名字是界面文案（``ZHENGSU_LABELS``），效果 id 才是"这枚标记会做什么"。
    """
    return marker.effect in _MARK_EFFECTS


def kind_of(marker: Marker) -> str | None:
    """整肃标记 → 选项 id（``ZHENGSU_OPTIONS`` 的成员）；不是整肃 / 名字不认识 ⇒ ``None``。"""
    return _KIND_BY_LABEL.get(marker.name)


def zhengsu_markers(player: Player) -> tuple[Marker, ...]:
    """``player`` 身上的全部整肃标记（插入序）。"""
    return tuple(marker for marker in player.markers if is_zhengsu_marker(marker))


def _marker_with_effect(player: Player, effect_id: str) -> Marker | None:
    """``player`` 身上**那一条**整肃标记（同一 effect id 至多一枚：同项不重挂）。"""
    for marker in player.markers:
        if marker.effect == effect_id:
            return marker
    return None


def available_kinds(player: Player) -> tuple[str, ...]:
    """``player`` 此刻**还能挂**的整肃项（三选一减已有；用户：「不能选择同一个整肃选项」）。

    同一种整肃不能重复挂：第二个授予者的选项池用这个剔除；一项都不剩时由调用方的
    ``available`` 判据挡掉（连"是否发动"都不问）。
    """
    taken = {kind_of(marker) for marker in zhengsu_markers(player)}
    return tuple(kind for kind in ZHENGSU_OPTIONS if kind not in taken)


def initial_payload() -> int:
    """一项新任务的进度初值（「还没有上一张」= 递增成立）。"""
    return _RANK_OK


def new_marker(
    kind: str, *, source_seat: int, source_skill_id: str, effect: str | None = None
) -> Marker:
    """造一枚整肃标记（**不落状态**：授予走 :func:`grant`，这里只服务合成局面 / 测试）。

    ``effect`` 缺省按授予技能反查（``hero.huangfusong.zhengjun`` ⇒ ``…_mark``）。
    """
    resolved = effect if effect is not None else _MARK_OF_SKILL.get(source_skill_id)
    if resolved is None:
        raise ValueError(f"不是整肃的授予技能：{source_skill_id!r}（闭集 {sorted(_MARK_OF_SKILL)}）")
    return Marker(
        name=ZHENGSU_LABELS[kind],
        source_seat=int(source_seat),
        source_skill_id=source_skill_id,
        count=1,
        effect=resolved,
        description=ZHENGSU_DESCRIPTIONS[kind],
        payload=initial_payload(),
    )


def grant(
    host: Any,
    frame: Any,
    seat: int,
    kind: str,
    *,
    source_seat: int,
    source_skill_id: str,
) -> bool:
    """给 ``seat`` 挂一项整肃（**唯一授予口**）；座位已死 / 已有同项 ⇒ 零动作 ``False``。

    标记的合并键 ``(name, source_seat, source_skill_id)`` 本来就挡"同一授予者挂两次同项"，
    而"**另一个**授予者挂同项"要由 :func:`available_kinds` 在选项池剔除（用户裁定）；
    两层都在，是因为池过滤服务"选不到"，合并键服务"就算选到也只会是一枚"。
    """
    marker = new_marker(kind, source_seat=source_seat, source_skill_id=source_skill_id)
    return host.add_marker(
        frame,
        seat,
        name=marker.name,
        source_seat=marker.source_seat,
        source_skill_id=marker.source_skill_id,
        effect=marker.effect,
        description=marker.description,
        payload=marker.payload,
    )


def remove(host: Any, frame: Any, seat: int, effect_id: str) -> bool:
    """移去 ``seat`` 身上那一条整肃标记（结算完 / 放弃给别人那一支的收尾）。"""
    marker = _marker_with_effect(host.state.player(seat), effect_id)
    if marker is None:
        return False
    return host.remove_marker(
        frame,
        seat,
        name=marker.name,
        source_seat=marker.source_seat,
        source_skill_id=marker.source_skill_id,
    )


def _advance_use(bits: int, kind: str, suit: Any, rank: int | None) -> int:
    """记一次出牌阶段的使用（**纯函数**：入参 = 旧位段，返回 = 新位段）。"""
    count = min(_used(bits) + 1, _USED_MASK)
    bits = (bits & ~_USED_MASK) | count
    if suit is not None:
        # 花色**累积**（位掩码），不是覆盖：变阵要看"这些牌的花色是否全同"。
        mask = _suit_mask(bits) | (1 << _suit_bit(suit))
        bits = (bits & ~_SUIT_MASK) | (mask << _SUIT_SHIFT)
    if kind == ZhengsuKind.JINJIN.value and rank is not None:
        # **纯虚拟牌不参与点数比较**（用户 2026-12-02：「虚拟牌不会破坏整肃的变阵 / 擂进」）：
        # `rank is None` 的牌照旧计入张数，但不动 `rank_ok` / `last_rank`——旧写法
        # `card.rank or 0` 会把它当 0 点，于是"4 → 虚拟 → 6"被判成打断。
        last = _last_rank(bits)
        ok = bool(bits & _RANK_OK) and (last == 0 or rank > last)
        bits = (bits & ~_RANK_OK) | (_RANK_OK if ok else 0)
        bits = (bits & ~(_LAST_RANK_MASK << _RANK_SHIFT)) | (rank << _RANK_SHIFT)
    return bits


def _note_use_all(player: Player, card: Any) -> None:
    suit = getattr(card, "suit", None)
    rank = getattr(card, "rank", None)
    updated: list[Marker] = []
    touched = False
    for marker in player.markers:
        kind = kind_of(marker) if is_zhengsu_marker(marker) else None
        if kind is None or kind not in _USE_KINDS:
            updated.append(marker)
            continue
        payload = _advance_use(marker.payload, kind, suit, rank)
        updated.append(marker.model_copy(update={"payload": payload}))
        touched = True
    if touched:
        # **不发 delta**：进度是回放按同一串动作重建的派生量（见 `Marker.payload`）。
        player.markers = tuple(updated)


def note_use(player: Player, card: Any) -> None:
    """记一次**出牌阶段的使用**（擂进比点数、变阵比花色；鸣止不记）。"""
    _note_use_all(player, card)


def note_discard(player: Player, cards: Any) -> None:
    """记**弃牌阶段的弃置**（鸣止：花色互不相同）。来源不限（用户 2026-12-02 第 6 条）。"""
    updated: list[Marker] = []
    touched = False
    for marker in player.markers:
        kind = kind_of(marker) if is_zhengsu_marker(marker) else None
        if kind != _ONLY_DISCARD_KIND:
            updated.append(marker)
            continue
        bits = marker.payload
        for card in cards:
            count = min(_discarded(bits) + 1, 0xFF)
            bits = (bits & ~_DISCARDED_MASK) | (count << _DISCARDED_SHIFT)
            if getattr(card, "suit", None) is not None:
                # 重复的花色也照记一位：`succeeded` 用"掩码位数 == 张数"判"花色互不相同"，
                # 重复时两者不等，判据自然失败（不需要在记账期单独判失败）。
                mask = _discard_mask(bits) | (1 << _suit_bit(card.suit))
                bits = (bits & ~_DISCARD_SUIT_MASK) | (mask << _DISCARD_SUIT_SHIFT)
        updated.append(marker.model_copy(update={"payload": bits}))
        touched = True
    if touched:
        player.markers = tuple(updated)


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


def _suit_bit(suit: Any) -> int:
    order = {"spade": 0, "heart": 1, "club": 2, "diamond": 3}
    value = suit.value if hasattr(suit, "value") else str(suit)
    return order.get(value, 0)


def impossible(marker: Marker) -> bool:
    """这一项任务**还能不能成功**（已经不可能 ⇒ 界面上的「整肃-<名>」组件当场消失）。

    用户 2026-12-02 第 2 窗：「标签还应该在使用牌后判定消失的（例如我选择变阵，然后使用 1
    张红桃，此时标记还在，当我再使用一张虚拟牌，也还在，当我在再使用一张黑桃牌，则立刻
    消失；擂进也是如此）」。三条判据的"不可能"都是**单调**的（攒进去的证据不会自己消失）：

    - **擂进**：点数链一旦断了（``rank_ok`` 假）就永远断了——之后再怎么用牌也接不回来；
    - **变阵**：花色位掩码一旦有 **≥2 位**（用了第二种花色）就不可能"全同"；
    - **鸣止**：弃置张数 > 花色位数 ⇒ 已经出现过重复花色（掩码只增不减）。

    虚拟牌不参与花色 / 点数比较（用户签），故它既不会让任务变得不可能、也不改变这里的判据。
    ``0`` / 空掩码这些"还没开始"的状态**不是**不可能（任务仍然成立）。
    """
    kind = kind_of(marker)
    bits = marker.payload
    if kind == ZhengsuKind.JINJIN.value:
        return not bool(bits & _RANK_OK)
    if kind == ZhengsuKind.BIANZHEN.value:
        return bin(_suit_mask(bits)).count("1") >= 2
    if kind == ZhengsuKind.MINGZHI.value:
        return _discarded(bits) > bin(_discard_mask(bits)).count("1")
    return False


def succeeded(marker: Marker) -> bool:
    """**这一枚**任务未失败吗（三条判据各自的"至少 N 张"门槛也在里面）。"""
    kind = kind_of(marker)
    bits = marker.payload
    if kind == ZhengsuKind.JINJIN.value:
        return _used(bits) >= 3 and bool(bits & _RANK_OK)
    if kind == ZhengsuKind.BIANZHEN.value:
        return _used(bits) >= 2 and bin(_suit_mask(bits)).count("1") <= 1
    if kind == ZhengsuKind.MINGZHI.value:
        discarded = _discarded(bits)
        return discarded >= 2 and bin(_discard_mask(bits)).count("1") == discarded
    return False


# ---------------------------------------------------------------------------
# 授予段：两条技能的选项步 / 条件
# ---------------------------------------------------------------------------

ZHENGJUN_REQUIREMENT = (
    "出牌阶段开始时，你可以选择一项「整肃」，然后本回合的弃牌阶段结束后，若「整肃」未失败，"
    "你获得「整肃」奖励，并可以令一名其他角色也获得「整肃」奖励。"
)

HOUFENG_REQUIREMENT = (
    "每轮限一次，一名角色的出牌阶段开始时，若其在你攻击范围内，你可以令其选择一项「整肃」，"
    "然后本回合的弃牌阶段结束后，若「整肃」未失败，你与其均获得「整肃」奖励。"
)

_CHOICE_WORDING = "选择一项整肃"
"""两条技能**选项步**的文案（用户 2026-12-02：三选一改成弹窗，每项带解释）。"""


def _zhengjun_condition(host: Any, frame: Any) -> bool:
    """自己的出牌阶段开始时（牌面没写"一名角色的"⇒ 只在自己的回合）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    return owner is not None and int(owner) == host.state.turn_seat


def _zhengjun_kinds(
    state: Any, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """整军的选项池 = 三选一减该座位**已有**的整肃（同项不重挂，用户裁定）。"""
    del frame, answers
    return available_kinds(state.player(owner))


def _zhengjun_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    owner = int(frame.data["skill_owner"])
    grant(
        host,
        frame,
        owner,
        str(answers["choice"]),
        source_seat=owner,
        source_skill_id=ZHENGJUN,
    )
    return None


ZHENGJUN_FLOW = SkillFlow(
    name="zhengjun",
    steps=(PickOption(options=_zhengjun_kinds, optional=False, key="choice"),),
    effect=_zhengjun_effect,
)
"""【整军】选整肃的那一步（一项选项步；应答者 = 皇甫嵩本人 = ``owner``）。"""


def _houfeng_kinds(
    state: Any, frame: Any, owner: int, answers: FlowAnswers
) -> tuple[str, ...]:
    """厚俸的选项池 = 三选一减**受赠者**已有的整肃（应答者是朱儁，挑给对方的那一项）。"""
    del frame, answers
    if state.turn_seat is None:
        return ()
    return available_kinds(state.player(int(state.turn_seat)))


def _houfeng_effect(host: Any, frame: Any, answers: FlowAnswers) -> Any:
    owner = int(frame.data["skill_owner"])
    target = int(host.state.turn_seat)
    grant(
        host,
        frame,
        target,
        str(answers["choice"]),
        source_seat=owner,
        source_skill_id=HOUFENG,
    )
    # **发动即计数**（用户 2026-12-02 签「是」）：不等整肃成功，也不看它后来成没成。
    mark_round_skill_used(host.state, owner, HOUFENG)
    return None


HOUFENG_FLOW = SkillFlow(
    name="houfeng",
    steps=(PickOption(options=_houfeng_kinds, optional=False, key="choice"),),
    effect=_houfeng_effect,
)
"""【厚俸】选整肃的那一步（一项选项步；**应答者 = 朱儁**，默认 ``actor=None`` ⇒ owner）。"""


# ---------------------------------------------------------------------------
# 结算段：两条**标记自身效果**（弃牌阶段结束后，强制、不问"是否发动"）
# ---------------------------------------------------------------------------

_ZHENGJUN_STAGE = "zhengjun_stage"
_ZHENGJUN_OTHERS = "zhengjun_others"
_HOUFENG_STAGE = "houfeng_stage"


def _reward_condition_for(effect_id: str) -> Any:
    """结算段的触发条件（按效果 id 闭包）：**轮到我** ∧ 我身上**这一条**任务真的没失败。

    失败的那条**没有候选** ⇒ 不出面、不显示失败态（用户 2026-12-02 第 6 条）。
    """

    def condition(host: Any, frame: Any) -> bool:
        owner = frame.data.get(MATCH_OWNER_KEY)
        if owner is None or int(owner) != host.state.turn_seat:
            return False
        marker = _marker_with_effect(host.state.player(int(owner)), effect_id)
        return marker is not None and succeeded(marker)

    return condition


def _ask_reward(host: Any, frame: Any, seat: int, label: str) -> Any:
    answer = host.ask_option(
        frame,
        seat,
        Timing.PHASE_DISCARD_END,
        skill_id=label,
        options=ZHENGSU_REWARDS,
        optional=False,
    )
    if host.cancelled(answer):
        # 应答者已阵亡、窗口外 ⇒ 取消不是 Pass / 空选：返回 None（调用方就此整段收口，
        # 不领奖、也不把奖励按"已接受"派生下去）。
        return None
    return answer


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


def _zhengjun_reward(host: Any, frame: Any) -> Any:
    """【整军】段：**强制**自己二选一领奖 → **可以**令一名其他角色也二选一 → 移去标记。

    两段的可选性由**牌面**定（用户 2026-12-02 第 2 窗报障：原先写反了）：
    「你获得『整肃』奖励」没有「可以」⇒ 强制（外层钩子 ``forced=True``，连"是否发动"都不问）；
    「**可以**令一名其他角色也获得」⇒ 先问一句可放弃的意向（``Pass`` = 不给了），再选人。

    这一问**折在标记效果里**而不是另立一条整军钩子（zhujun 票 02 §2.3）：派发环的既有次序
    是"强制段先于可选项"，另立钩子会把"给别人"排到厚俸**之后**，与用户给的顺序
    （自领 → 给别人 → 厚俸）相反。
    """
    owner = int(frame.data["skill_owner"])
    marker = _marker_with_effect(host.state.player(owner), ZHENGJUN_MARK)
    if marker is None:
        return None
    stage = frame.data.get(_ZHENGJUN_STAGE)
    if stage is None:
        frame.data[_ZHENGJUN_STAGE] = "self"
        stage = "self"
    if stage == "self":
        reward = frame.data.get("zhengjun_reward")
        if reward is None:
            answer = _ask_reward(host, frame, owner, "zhengjun:reward")
            if host.suspended(answer):
                return "stay"
            if answer is None:
                return None
            reward = str(answer.choice)
            frame.data["zhengjun_reward"] = reward
        # **先推进阶段、再执行奖励**（bug-batch-2026q6 票 08）：奖励摸牌会内联派发
        # 「获得牌后」（【突袭】一类）并挂起；本段随后从头重入。若等 `_apply_reward`
        # 返回再推进，就会把同一次奖励再执行一遍（多摸一次、重复询问）。游标写在
        # 副作用之前（CODING_STANDARDS §3 / §3.1）。
        frame.data[_ZHENGJUN_STAGE] = "others"
        control = _apply_reward(host, frame, owner, reward)
        if control == "stay":
            return "stay"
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
                remove(host, frame, owner, ZHENGJUN_MARK)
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
                if host.cancelled(answer):
                    # 取消不是 Pass：不派生"可以给"的后续，整段收口。
                    return None
                give = not isinstance(answer, Pass)
                frame.data["zhengjun_give"] = give
            if not give:
                remove(host, frame, owner, ZHENGJUN_MARK)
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
            if host.cancelled(answer):
                # 选人这一步被取消 ⇒ 整段收口（标记留给下一次派发，不在取消路径上摘）。
                return None
            seat = int(str(answer.choice).split(":", 1)[1])
            frame.data[_ZHENGJUN_OTHERS] = seat
        reward = frame.data.get("zhengjun_other_reward")
        if reward is None:
            answer = _ask_reward(host, frame, int(seat), "zhengjun:other_reward")
            if host.suspended(answer):
                return "stay"
            if answer is None:
                return None
            reward = str(answer.choice)
            frame.data["zhengjun_other_reward"] = reward
        # 同「自己领奖」：先落"这一段已执行"的游标，再摸牌 / 回复，重入不重发。
        frame.data[_ZHENGJUN_STAGE] = "done"
        control = _apply_reward(host, frame, int(seat), reward)
        if control == "stay":
            return "stay"
    remove(host, frame, owner, ZHENGJUN_MARK)
    return None


def _houfeng_reward(host: Any, frame: Any) -> Any:
    """【厚俸】段：**持有者**（= 本回合角色）二选一 → **朱儁**二选一（座次顺序）→ 移去标记。

    「你与其均获得」两笔都是**强制**的（牌面没有「可以」）⇒ 外层钩子 ``forced=True``，
    连"是否发动"都不问；次序按用户 2026-12-02 第三轮：「先是目标二选一，因为是目标回合，
    然后到朱儁二选一，座次顺序来」。
    """
    holder = int(frame.data["skill_owner"])
    marker = _marker_with_effect(host.state.player(holder), HOUFENG_MARK)
    if marker is None:
        return None
    granter = int(marker.source_seat)
    stage = frame.data.get(_HOUFENG_STAGE)
    if stage is None:
        frame.data[_HOUFENG_STAGE] = "holder"
        stage = "holder"
    if stage == "holder":
        reward = frame.data.get("houfeng_reward")
        if reward is None:
            answer = _ask_reward(host, frame, holder, "houfeng:reward")
            if host.suspended(answer):
                return "stay"
            if answer is None:
                return None
            reward = str(answer.choice)
            frame.data["houfeng_reward"] = reward
        # 先推进阶段、再执行奖励（同 `_zhengjun_reward` 的票 08 重入游标）。
        frame.data[_HOUFENG_STAGE] = "granter"
        control = _apply_reward(host, frame, holder, reward)
        if control == "stay":
            return "stay"
        stage = "granter"
    if stage == "granter":
        reward = frame.data.get("houfeng_granter_reward")
        if reward is None:
            answer = _ask_reward(host, frame, granter, "houfeng:granter_reward")
            if host.suspended(answer):
                return "stay"
            if answer is None:
                return None
            reward = str(answer.choice)
            frame.data["houfeng_granter_reward"] = reward
        frame.data[_HOUFENG_STAGE] = "done"
        control = _apply_reward(host, frame, granter, reward)
        if control == "stay":
            return "stay"
    remove(host, frame, holder, HOUFENG_MARK)
    return None


def _judgment_condition_for(effect_id: str) -> Any:
    """**整肃判定出结果**那一刻的公告条件（skills-voice 票 02；按效果 id 闭包）。

    判据 = 轮到我（= 这枚标记的结算时机，与奖励段 / 清扫段同一句）∧ 我身上**这一条**任务
    还在。成功 / 失败**都**成立——失败那条的奖励段不跑，故公告不能挂在奖励段上；判定结果
    由 handler 现读 :func:`succeeded`（同一个谓词，没有第二份判据）。
    """

    def condition(host: Any, frame: Any) -> bool:
        owner = frame.data.get(MATCH_OWNER_KEY)
        if owner is None or int(owner) != host.state.turn_seat:
            return False
        return _marker_with_effect(host.state.player(int(owner)), effect_id) is not None

    return condition


def _judgment_announce_for(effect_id: str, skill_id: str) -> Any:
    """**整肃判定出结果**那一刻记一条带 ``variant`` 的公告（skills-voice 票 02）。

    唯一行为 = ``host.announce_skill(owner, skill_id, variant=…)``（帧外只增缓冲：不写状态、
    不落记录、不取随机数）⇒ 引擎侧不改任何结算，47 条金录像逐字节不变。

    **必须在清扫段之前跑**：失败那一支的簿记段会把标记移去，之后就读不到判定结果了。
    次序由这条钩子在 ``SkillDef.hooks`` 里排第一保证（同一条候选的项按声明序执行）。
    """

    def handler(host: Any, frame: Any) -> Any:
        owner = frame.data.get("skill_owner", frame.data.get(MATCH_OWNER_KEY))
        if owner is None:
            return None
        owner = int(owner)
        marker = _marker_with_effect(host.state.player(owner), effect_id)
        if marker is None:
            return None
        announce = getattr(host, "announce_skill", None)
        if announce is None:
            # 引擎之外的测试替身没有这条入口（与 `catalog._note_activation` 同一姿态）。
            return None
        announce(
            owner,
            skill_id,
            variant=(
                ZHENGJUN_SUCCESS_VARIANT
                if succeeded(marker)
                else ZHENGJUN_FAILURE_VARIANT
            ),
        )
        return None

    return handler


def _failed_cleanup_condition_for(effect_id: str) -> Any:
    """**失败即清**的触发条件（按效果 id 闭包）：轮到我 ∧ 我身上这一条任务**已经失败**。

    用户 2026-12-02 实机（第 1 窗）：「一旦不满足条件…则立刻清除这个标签」——任务在弃牌
    阶段结束时没成功，它的「整肃-<名>」组件当场就该消失，而不是挂到回合末。
    """

    def condition(host: Any, frame: Any) -> bool:
        owner = frame.data.get(MATCH_OWNER_KEY)
        if owner is None or int(owner) != host.state.turn_seat:
            return False
        marker = _marker_with_effect(host.state.player(int(owner)), effect_id)
        return marker is not None and not succeeded(marker)

    return condition


def _failed_cleanup_for(effect_id: str) -> Any:
    """失败任务的清扫段（**簿记段**：不问、不公告、不进"先结哪一条"的面）。

    它必须排在奖励段**之前**跑完（`Hook.bookkeeping` 的既有次序）：这样两条任务
    （一条成功、一条失败）在同一时机上时，失败那条的标记先被清掉，
    「先结哪一条」的面里只剩成功的那一条、`players[].hero_tags` 也当场少一枚 chip。
    """

    def handler(host: Any, frame: Any) -> Any:
        remove(host, frame, int(frame.data["skill_owner"]), effect_id)
        return None

    return handler


def _mark_definition(
    effect_id: str, requirement: str, handler: Any, *, announce_judgment: bool = False
) -> SkillDef:
    """一条**标记自身效果**的声明（两条同形：`carrier = MARKER` + 强制段）。

    **激活档 = 载体激活档**（`MARKER` → `HERO`，mo-realm 票 01 的合档）：整肃的奖励段与该座位的
    武将技能段**并列**（两张标记 = 一张"先结哪一条"的面），先例 = 界徐盛【破军】的归还段。
    zhujun 票 02 §2.3 曾为此显式写 ``dispatch_tier = PriorityClass.HERO``——合档后那行空转，
    2026-12-15 清掉（`.scratch/mo-realm` 票 06），语义不变。

    ``badge = BadgeKind.ZHENGSU``：座位上的「整肃-<名>」标签由**这条效果定义**声明
    （从两条武将技能挪过来，zhujun 票 02 §2.5）——载体解析给出的实例 ``skill_id`` 就是
    ``effect_id``，`projection._badge_tags` 的 ``SELF`` 闸因此按"这枚标记在不在"画标签，
    授予者身上没有。**显示寿命**（用户 2026-12-02 第 2 窗）：投影的构造器另判
    :func:`impossible`——这一项一旦不可能成功，标签当场不画。

    ``announce_judgment``（skills-voice 票 02，缺省 ``False`` = 与改造前逐字相同）：
    给**整军**那一条加一段"整肃判定出结果"的公告（成功 / 失败各一条，带 ``variant``）。
    它声明成 ``bookkeeping=True``（纯记账动作：既不撑起"先结哪一条"的面，也不让候选自动
    公告——公告由 handler 自己调 :meth:`~sgs.engine.Engine.announce_skill` 落一条带变体的
    事件），并且**排第一**：失败那一支的清扫段会把标记移去，公告必须读得到它。
    """
    hooks: list[Hook] = []
    if announce_judgment:
        hooks.append(
            Hook(
                Timing.PHASE_DISCARD_END,
                handler=_judgment_announce_for(effect_id, ZHENGJUN),
                condition=_judgment_condition_for(effect_id),
                forced=True,
                bookkeeping=True,
                # 纯表现段（handler 只调 `announce_skill`，不改任何结算）⇒ 不算"真效果
                # 提供者"（惰性时机"要不要落记录"的那一位）。`PHASE_DISCARD_END` 本来就必落
                # 记录，这里声明它是为了口径完整：这一段在任何时机上都不该点亮时机记录。
                announce_only=True,
            ),
        )
    hooks.extend(
        (
            # **先清扫失败的那一枚**（簿记段：不问、不公告、不进任何面）：任务没成功的当场
            # 就把「整肃-<名>」组件清掉（用户 2026-12-02 第 1 窗："一旦不满足条件…直接
            # 清除"）。它排在奖励段之前，故"一条失败一条成功"时面里只剩成功那条。
            Hook(
                Timing.PHASE_DISCARD_END,
                handler=_failed_cleanup_for(effect_id),
                condition=_failed_cleanup_condition_for(effect_id),
                forced=True,
                bookkeeping=True,
            ),
            Hook(
                Timing.PHASE_DISCARD_END,
                handler=handler,
                condition=_reward_condition_for(effect_id),
                forced=True,
            ),
        )
    )
    return SkillDef(
        skill_id=effect_id,
        locked=False,
        carrier=CarrierKind.MARKER,
        skill_type=SkillType.NORMAL,
        badge=BadgeKind.ZHENGSU,
        hooks=tuple(hooks),
        requirement=requirement,
    )


ZHENGJUN_MARK_DEF = _mark_definition(
    ZHENGJUN_MARK,
    "本回合的弃牌阶段结束后，「整肃」未失败：获得「整肃」奖励，并可以令一名其他角色也获得",
    _zhengjun_reward,
    announce_judgment=True,
)
HOUFENG_MARK_DEF = _mark_definition(
    HOUFENG_MARK,
    "本回合的弃牌阶段结束后，「整肃」未失败：你与其均获得「整肃」奖励",
    _houfeng_reward,
)


def zhengsu_skill_definitions() -> tuple[SkillDef, ...]:
    """两条**标记自身效果**的定义（由 :data:`sgs.skills.CATALOG` 末尾并入）。

    它们不是任何武将的技能（不在 ``heroes.*.json`` 的 ``skills`` 里）：载体是 ``MARKER``、
    由 :func:`sgs.skills.resolve_instances` 从 ``Marker.effect`` 产出实例。
    """
    return (ZHENGJUN_MARK_DEF, HOUFENG_MARK_DEF)

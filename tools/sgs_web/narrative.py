"""叙事契约（U1-05）：把**观察者能读懂的行动**从全知记录流里挑出来。

事件流此前是"引擎日志"（``query RESPOND`` / ``结算帧 push`` / ``#seq``），玩家读不懂。
本模块把记录流翻成**一条行动一行**的简易叙事：谁对谁做了什么、看见哪些牌，全部由
服务端判定；前端只按 ``segments[].cls`` 上色，**不做任何隐藏信息判断**。

边界与纪律：

- **只读**记录流，不读引擎状态、不写状态、不进录像。牌桌（``serve.GameRegistry.view``）
  与回放（``replay.load_run``）消费**同一个生成器**；输入既可以是引擎记录模型，也可以
  是录像里已序列化的 JSON 记录（同一份 canonical 形状）。
- **观察者过滤**：``viewer`` = 查看者座位；``None`` = 上帝视角（U2 才接入口）。
  牌堆 / 手牌这类隐藏区的牌只写张数，公开区（弃牌堆 / 处理区 / 装备区 / 判定区）才写牌名；
  身份只写在记录流里**明确亮明**的那一次（阵亡亮明）；主公的默认明置由顶栏配比 / 座位
  牌面承担，不在叙事里重复。
- **展示契约同源**：卡名 / 属性都走 :func:`sgs_web.display.card_display`（火杀 / 雷杀显示
  「杀」并按火焰 / 雷电分色）；技能名来自武将面数据与装备牌名，不在 JS 里另抄一份。
- **不编事实**：记录流里读不出的事件不写；被拒的应答、未公开的身份 / 牌面一条都不出现。

条目形状（稳定契约）::

    {"kind": "line", "seq": 119, "text": "座位1 司马懿 受到 1 点伤害",
     "segments": [{"text": "座位1", "cls": "seat"},
                  {"text": " 司马懿", "cls": "hero"},
                  {"text": " 受到 ", "cls": "act"},
                  {"text": "1", "cls": "dmg"},
                  {"text": " 点伤害", "cls": "act"}]}
    {"kind": "divider", "seq": 13, "text": "第 1 轮 · 座位0 郭嘉 的回合"}

``text`` 是 ``segments`` 的拼接（同一次构造里生成），供测试 / 无障碍读；**颜色只认
``segments[].cls``**。``seq`` 是产生这条叙事的记录序号——增量下发与回放定位都按它。
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from functools import lru_cache
from typing import Any, Final

from sgs.data import (
    IDENTITY_LABELS,
    CardTagType,
    hero_skill_names,
    load_content_pack,
    load_hero_tables,
)
from sgs.engine import record_json
from sgs.state import CardRef

from .display import card_display
from .visibility import cards_visible, is_reveal_move

__all__ = [
    "NARRATIVE_SEGMENT_CLASSES",
    "NO_VIEWER",
    "NarrativeCursor",
    "build_narrative",
    "narrative_after",
]

NO_VIEWER: Final[int] = -1
"""没有人类座位的**观察者**（全是 AI 的录像）：公开区照写，隐藏区只给张数。

它不是"全知"：全知是 ``viewer=None``，只留给 U2 的上帝视角开关。U1 的回放页在没有
人类座位的录像上用它，避免"查不到座位"退化成把对手手牌 / 牌堆顺序写进叙事。
"""

NARRATIVE_SEGMENT_CLASSES: Final[tuple[str, ...]] = (
    "seat",
    "hero",
    "card",
    "card-fire",
    "card-thunder",
    "skill",
    "act",
    "dmg",
    "dmg-fire",
    "dmg-thunder",
)
"""``segments[].cls`` 的闭集；CSS 的 ``.nar-*`` 类名与它逐字对应（跨线契约）。

这个闭集在**四处**各有一份副本：本常量、``tests/test_web.py`` 的契约断言、
``tests/support/ui_smoke.mjs`` 的 ``colorClasses``、``static/style.css`` 的 ``.nar-*``。
新增一种颜色要四处同批改；任何一处单独漂移都不会被编译期拦住。
"""

_SIDE_LABELS: Final[dict[str, str]] = {
    "lord": "主公方",
    "rebel": "反贼方",
    "renegade": "内奸方",
}

_PHASE_BY_TIMING: Final[dict[str, str]] = {
    "PHASE_PREPARE": "准备阶段",
    "PHASE_JUDGE": "判定阶段",
    "PHASE_DRAW": "摸牌阶段",
    "PHASE_PLAY_START": "出牌阶段",
    "PHASE_DISCARD_START": "弃牌阶段",
    "PHASE_FINISH": "结束阶段",
}

_IDENTITY_BY_VALUE: Final[dict[str, str]] = {
    getattr(identity, "value", str(identity)): label
    for identity, label in IDENTITY_LABELS.items()
}


class NarrativeCursor:
    """一局的叙事**增量缓存**（table-ux-overhaul 票 01）：只处理还没派生的那一截。

    旧实现每请求 `build_narrative(整条记录流)` 再按 `seq` 过滤——记录流只增，于是每次
    轮询都把一局的记录重放一遍（实测 6612 条 ≈ 200 ms/次，且随局内记录数线性增长）。
    记录流单调 ⇒ 生成器（:class:`_Narrator`）的状态可以**攒着**：首见喂全量，之后只喂
    ``seq`` 超过已处理上界的新记录。条目按产生它的记录 `seq` 升序追加，故"过滤缓存"与
    "整份重建再过滤"逐条相同。

    **不是第二份真源**：只缓存生成器的派生结果，记录流仍是唯一事实来源；本对象随会话
    （``Session.narrative_cursor``）一起丢，不落盘、不进录像、不进记录流。

    键（``viewer`` / ``heroes`` / ``pack_id``）一条会话内不变；真的变了 ⇒ :meth:`accepts`
    为假，调用方重建（从整条记录流重新喂），不会静默用旧名字。
    """

    def __init__(
        self,
        *,
        viewer: int | None,
        heroes: Sequence[str | None] = (),
        pack_id: str,
    ) -> None:
        self.viewer = viewer
        self.heroes = tuple(heroes)
        self.pack_id = pack_id
        self.processed_seq: int | None = None
        # 票 08：已经出过行的技能发动（缓冲是只增的，按 (seq, seat, skill_id) 去重；
        # 传入的永远是**全量缓冲**，调用方不必自己算窗口）。
        self._skill_lines: set[tuple[int, int, str]] = set()
        self._hero_table, skill_names = _name_tables(pack_id)
        self._narrator = _Narrator(
            viewer=viewer,
            seat_names={
                seat: name
                for seat, hero_id in enumerate(self.heroes)
                if hero_id is not None
                and (name := self._hero_table.get(str(hero_id))) is not None
            },
            skill_names=skill_names,
        )

    def accepts(
        self, *, viewer: int | None, heroes: Sequence[str | None], pack_id: str
    ) -> bool:
        """这份缓存能不能服务这个（查看者, 阵容, 内容包）三元组。"""
        return (
            self.viewer == viewer
            and self.heroes == tuple(heroes)
            and self.pack_id == pack_id
        )

    def extend(
        self,
        records: Iterable[object],
        *,
        activations: Iterable[object] | None = None,
        queue_face_queries: Iterable[int] = (),
    ) -> None:
        """把**还没处理过**的记录喂给生成器（``seq`` 不增的记录重复喂也不会重复出条目）。

        先读 ``seq``（一次属性读）再决定要不要 `_payload`：轮询里传进来的尾部窗口可能
        包含**已经派生过**的记录（客户端游标比服务端缓存旧），那些连 `model_dump` 都不做。

        ``activations``（票 08）= ``Engine.skill_activations``（**全量缓冲**，只增）。每条
        按它的 ``seq``（= 写这条账时的最后一条记录）插在**那条记录之后**：锁定技 / 强制段 /
        转化技因此也有「发动【X】」行。按 ``(seq, seat, skill_id)`` 去重，重复传入无副作用。
        缺省 ``None`` = **只喂静态记录流**（录像 / 单测）：那一路没有缓冲，记录流里那条
        已接受的 ``ActivateSkill`` 仍是「发动」的唯一来源。

        ``queue_face_queries``（用户 2026-12-13）= 排队面的询问 ``seq``：只在上面的活会话
        模式（``activations`` 非 ``None``）里生效——记录流那条点选不算发动，改由缓冲里
        "效果真的开跑"补记的那条出行；取消掉的那次一条都不出。
        """
        self._narrator.queue_faces = (
            frozenset(int(seq) for seq in queue_face_queries)
            if activations is not None
            else frozenset()
        )
        pending = sorted(
            (
                item
                for item in (activations or ())
                if self._new_skill_activation(item)
            ),
            key=lambda item: (
                int(getattr(item, "seq", 0) or 0),
                int(getattr(item, "seat", 0) or 0),
                str(getattr(item, "skill_id", "")),
            ),
        )
        index = 0
        for raw in records:
            seq = _record_seq(raw)
            if not isinstance(seq, int):
                continue
            if self.processed_seq is not None and seq <= self.processed_seq:
                continue
            while index < len(pending) and int(getattr(pending[index], "seq", 0)) < seq:
                self._emit_skill_activation(pending[index])
                index += 1
            self.processed_seq = seq
            self._narrator.absorb(_payload(raw))
            while index < len(pending) and int(getattr(pending[index], "seq", 0)) <= seq:
                self._emit_skill_activation(pending[index])
                index += 1
        # 批次末尾：seq 落在已处理范围内的发动照样出行（增量窗口不会漏）。
        while index < len(pending):
            self._emit_skill_activation(pending[index])
            index += 1

    def _new_skill_activation(self, activation: object) -> bool:
        """这条发动还没出过行吗（``ink`` = 与飘字同一判据；簿记段不在缓冲里）。

        去重按**发动号**（``activation_id``）：一次发动里可能有多条公告（handler 现数的
        可见效果 / 派发环补记的那一条），它们共用一个号、一个 ``seq``，事件流只写一行。
        没有号的载荷（测试替身 / 旧缓冲）退回 ``(seq, seat, skill_id)``。
        """
        if not bool(getattr(activation, "ink", True)):
            return False
        activation_id = getattr(activation, "activation_id", None)
        if activation_id is not None:
            key: tuple[object, ...] = ("id", int(activation_id), str(getattr(activation, "skill_id", "")))
        else:
            key = (
                "seq",
                int(getattr(activation, "seq", 0) or 0),
                int(getattr(activation, "seat", 0) or 0),
                str(getattr(activation, "skill_id", "")),
            )
        if key in self._skill_lines:
            return False
        self._skill_lines.add(key)
        return True

    def _emit_skill_activation(self, activation: object) -> None:
        self._narrator.skill_activation_line(
            seq=int(getattr(activation, "seq", 0) or 0),
            seat=int(getattr(activation, "seat", 0) or 0),
            skill_id=str(getattr(activation, "skill_id", "")),
            targets=tuple(int(target) for target in getattr(activation, "targets", ()) or ()),
        )

    @property
    def entries(self) -> list[dict[str, Any]]:
        """到目前为止派生出的**全部**条目（按 ``seq`` 升序，与 :func:`build_narrative` 同形）。"""
        return self._narrator.entries

    def entries_after(self, after: int) -> list[dict[str, Any]]:
        """``seq > after`` 的条目（缓存条目按 ``seq`` 升序，故可直接过滤）。"""
        return [entry for entry in self._narrator.entries if entry["seq"] > after]


def build_narrative(
    records: Iterable[object],
    *,
    viewer: int | None,
    heroes: Sequence[str | None] = (),
    pack_id: str,
    activations: Iterable[object] | None = None,
    queue_face_queries: Iterable[int] = (),
) -> list[dict[str, Any]]:
    """把一局记录流翻成**观察者视角**的叙事条目（按 ``seq`` 升序）。

    ``viewer`` = 查看者座位（牌桌 = 人类座位；回放 = 录像的人类座位）；
    :data:`NO_VIEWER` = 没有人类座位的观察者（只写公开区，隐藏区只给张数）；
    ``None`` = 全知（U2 的上帝视角；U1 没有入口）。
    ``heroes`` = 逐座位武将 id（``Session.hero_assignments`` / 录像 meta），只用于把座位
    换成武将中文名；空序列时只写座位号。``pack_id`` 决定武将名 / 装备技能名 / 牌名的数据源。

    一次性用法（录像 / 单测）：每次都从头生成。牌桌的增量路径走 :class:`NarrativeCursor`。
    ``activations`` / ``queue_face_queries`` 与 :meth:`NarrativeCursor.extend` 同义：活会话
    传引擎的发动缓冲（以及排队面的询问 seq），静态录像两个都缺省。
    """
    cursor = NarrativeCursor(viewer=viewer, heroes=heroes, pack_id=pack_id)
    cursor.extend(
        records, activations=activations, queue_face_queries=queue_face_queries
    )
    return cursor.entries


def narrative_after(
    records: Iterable[object],
    *,
    after: int,
    viewer: int | None,
    heroes: Sequence[str | None] = (),
    pack_id: str,
    activations: Iterable[object] | None = None,
    queue_face_queries: Iterable[int] = (),
) -> list[dict[str, Any]]:
    """``seq > after`` 的叙事条目（HTTP 增量游标与记录流共用同一个 ``seq``）。

    一次性用法（录像 / 单测 / 旧录像回放）：从头生成再过滤，**纯函数**。牌桌的增量路径
    由 :class:`NarrativeCursor` 缓存生成器状态（票 01）——调用方传不起它时才走这里。
    分隔线的 ``seq`` 取**它所引出的那一行**，故跨批次时不会丢上下文。
    """
    cursor = NarrativeCursor(viewer=viewer, heroes=heroes, pack_id=pack_id)
    cursor.extend(
        records, activations=activations, queue_face_queries=queue_face_queries
    )
    return cursor.entries_after(after)


# ---------------------------------------------------------------------------
# 记录流 → 条目
# ---------------------------------------------------------------------------


class _Narrator:
    """一次生成过程中的**只读派生状态**（轮次 / 阶段 / 待判定的伤害）。

    这里只记"读记录流时需要记住的上下文"，不复制任何引擎事实：轮次由 ``TURN_START``
    的座位重复累计（与顶栏 ``roundNumber`` 同口径），阶段由 ``PHASE_*`` 时机给出。
    """

    def __init__(
        self,
        *,
        viewer: int | None,
        seat_names: Mapping[int, str],
        skill_names: Mapping[str, str],
    ) -> None:
        self.viewer = viewer
        self.seat_names = seat_names
        self.skill_names = skill_names
        self.entries: list[dict[str, Any]] = []
        self.started = False
        self.round = 0
        self.seen_turn_seats: set[int] = set()
        self.phase: str | None = None
        self.phase_dirty = False
        self.pending_damage: tuple[int, str] | None = None
        self.damage_class = "dmg"
        self.last_query_actor: int | None = None
        # 用户 2026-12-13：排队面（多候选面）的询问 seq —— 那种面上点中的技能还能取消，
        # 记录流那条已接受的 `ActivateSkill` **不**出「发动【X】」行（改由发动缓冲在效果
        # 真的开跑时补记的那条出）。只在活会话模式（有发动缓冲）里非空。
        self.queue_faces: frozenset[int] = frozenset()
        # M5-08a：【火攻】亮牌（`card_reveal`）按**帧**记「亮出后有没有弃牌 / 放弃」。
        # 引擎在"无同花色"时根本不发弃牌询问（自动放弃），故这条只能从记录流派生：
        # 同一帧里出现 Pass 动作 = 显式放弃；出现手牌 → 弃牌堆的移动 = 弃置；
        # 两者都没有 ⇒ 自动放弃（无可弃的同花色牌）。纯展示派生，不写状态。
        self.reveal_frames: dict[int, dict[str, bool]] = {}
        # 票 12：交换的牌面公开性。两格都由记录流增量维护，与
        # `sgs_web.projection.processing_entry_faces` 同一条规则（入口形状 + 持久事实）：
        # - `public_faces` = 带 `PUBLIC_FACE` 标签的牌——一次性 `card_reveal` **不算**：
        #   明置是持久逐牌事实，亮牌只让那一帧的牌面公开；
        # - `processing_faces` = 每张牌**最近一次进处理区**时牌面是否公开
        #   （`(HAND → PROCESSING, LOSE)` 且不公开 ⇒ False；与引擎
        #   `Engine.processing_concealed` 读同一份持久事实）。
        # 叙事只读第二格：`_gain` 用它回答"回手腿该不该写牌名"。
        self.public_faces: set[int] = set()
        self.processing_faces: dict[int, bool] = {}
        # 票 08：已经由**记录流**（已接受的 `ActivateSkill`）出过行的发动
        # `(seq, seat, skill_id)`。缓冲里同一次发动（handler 的 `announce_skill`）不再写
        # 第二行；没有应答的静默段（锁定 / 强制 / 簿记 / 纯表现）只能从缓冲来。
        self.activation_lines: set[tuple[int, int, str]] = set()

    # -- 单条记录 -----------------------------------------------------------

    def absorb(self, record: dict[str, Any]) -> None:
        seq = record.get("seq")
        if not isinstance(seq, int):
            return
        kind = record.get("kind")
        if kind == "query":
            query = record.get("query") or {}
            actor = query.get("actor")
            self.last_query_actor = int(actor) if isinstance(actor, int) else None
        elif kind == "timing":
            self._timing(record, seq)
        elif kind == "delta":
            self._delta(record, seq)
        elif kind == "action":
            self._action(record, seq)
        elif kind == "game_end":
            self._game_end(record, seq)

    # -- 时机 ---------------------------------------------------------------

    def _timing(self, record: dict[str, Any], seq: int) -> None:
        timing = str(record.get("timing") or "")
        if timing == "TURN_START":
            self._turn_start(record, seq)
            return
        if not self.started:
            return
        phase = _PHASE_BY_TIMING.get(timing)
        if phase is not None:
            self.phase = phase
            self.phase_dirty = True
            return
        if timing == "DAMAGE_DEAL":
            self.damage_class = _damage_class(record.get("cards") or ())
            return
        if timing == "DAMAGE_TAKE":
            actor = record.get("actor")
            if actor is None:
                return
            cards = record.get("cards") or ()
            self.pending_damage = (
                int(actor),
                _damage_class(cards) if cards else self.damage_class,
            )
            return
        if timing == "JUDGE_ON":
            cards = record.get("cards") or ()
            if cards:
                self._line(
                    seq,
                    [
                        *self._seat(record.get("actor")),
                        _act(" 判定"),
                        *_cards(cards),
                    ],
                )
            return
        if timing == "NEAR_DEATH_ENTER":
            self._line(seq, [*self._seat(record.get("actor")), _act(" 濒死")])
            return
        if timing == "DEATH_ON":
            self._line(seq, [*self._seat(record.get("actor")), _act(" 阵亡")])
            return
        if timing == "RESOLVE_END":
            self._fire_attack_end(record, seq)
            return
        if timing in ("DAMAGE_END", "TURN_END"):
            self.pending_damage = None

    def _turn_start(self, record: dict[str, Any], seq: int) -> None:
        seat = record.get("actor")
        if seat is None:
            return
        seat = int(seat)
        # 与 `static/table.js:roundNumber` 同一口径：同一座位再次先手 = 进入下一轮。
        if not self.started:
            self.round = 1
        elif seat in self.seen_turn_seats:
            self.round += 1
            self.seen_turn_seats.clear()
        self.seen_turn_seats.add(seat)
        self.started = True
        self.pending_damage = None
        self.phase = None
        self.phase_dirty = False
        turn = f"座位{seat}"
        if hero := self.seat_names.get(seat):
            turn += f" {hero}"
        self.entries.append(_divider(seq, f"第 {self.round} 轮 · {turn} 的回合"))

    # -- 增量 ---------------------------------------------------------------

    def _delta(self, record: dict[str, Any], seq: int) -> None:
        delta_type = record.get("delta_type")
        # 票 12：交换的公开性记账与"开始讲第一回合"无关——记录流从头喂时也要把
        # 标签增删 / 亮牌 / 进处理区的形状记下来，故先记再按 `started` 写条目。
        self._track_card_faces(record)
        if delta_type == "hp_change":
            self._hp_change(record, seq)
        elif delta_type == "card_move":
            self._card_move(record, seq)
        elif delta_type == "card_reveal":
            self._card_reveal(record, seq)
        elif delta_type == "deck_reveal":
            self._deck_reveal(record, seq)
        elif delta_type == "show":
            self._show(record, seq)
        elif delta_type == "chained_change":
            self._chained_change(record, seq)
        elif delta_type == "flipped_change":
            self._flipped_change(record, seq)
        elif delta_type == "armor_change":
            self._armor_change(record, seq)
        elif delta_type == "charge_point":
            self._charge_point(record, seq)
        elif delta_type == "wine_change":
            self._wine_change(record, seq)
        elif delta_type == "pindian":
            self._pindian(record, seq)
        elif delta_type == "hand_swap":
            self._hand_swap(record, seq)
        elif delta_type == "identity_reveal":
            label = _IDENTITY_BY_VALUE.get(str(record.get("identity")))
            if label is None:
                return
            self._line(
                seq,
                [
                    *self._seat(record.get("seat")),
                    _act(" 亮明身份："),
                    _act(label),
                ],
            )

    def _track_card_faces(self, record: dict[str, Any]) -> None:
        """记录交换 / 明置的**牌面公开性**（ai-view 票 12；只记账，不写叙事行）。

        与 :func:`sgs_web.projection.processing_entry_faces` 同一条规则，只是这里逐条增量维护：
        标签增删（``PUBLIC_FACE``）改"这张牌的牌面是否**持久**公开"，牌进处理区的
        **形状**决定它在效果区算不算公开——``(HAND → PROCESSING, LOSE)`` 且不公开 ⇒ 背面。
        进区**之前**的一次性 ``card_reveal``（【展示】/【火攻】亮牌）**不**写这条持久事实；
        牌已经在处理区里被亮出 / 标成明置时，回手表从那一刻翻成公开。

        ``processing_faces`` 只在**同一张牌的回手腿**上被读（``_gain``）：标记成 ``False``
        的牌对第三方只写张数；标成 ``True``（或没有登记的入口，例如五谷从牌堆亮出）照写
        牌名。标记**不删**：同一张牌再进处理区时按新入口覆盖，表的大小以牌数为界。
        """
        delta_type = record.get("delta_type")
        if delta_type in ("tag_add", "tag_remove"):
            tag_type = str(record.get("tag_type") or "")
            if tag_type != CardTagType.PUBLIC_FACE.value:
                return
            card = record.get("card")
            if not isinstance(card, dict) or card.get("card_id") is None:
                return
            card_id = int(card["card_id"])
            if delta_type == "tag_add":
                self.public_faces.add(card_id)
                # 在处理区里被标成明置 ⇒ 这张牌此刻起牌面公开（与引擎 / 回手表同步）。
                if card_id in self.processing_faces:
                    self.processing_faces[card_id] = True
            else:
                self.public_faces.discard(card_id)
            return
        if delta_type == "card_reveal":
            card = record.get("card")
            if isinstance(card, dict) and card.get("card_id") is not None:
                card_id = int(card["card_id"])
                # 处理区里被亮出（【蛊惑】验明）：此刻起牌面公开；进区**之前**的亮牌
                # 不制造表项，故不改变"交换前是否公开"。
                if card_id in self.processing_faces:
                    self.processing_faces[card_id] = True
            return
        if delta_type == "show":
            # 票 02：展示统一成一条（旧档 ``card_reveal`` / ``deck_reveal`` 各走上面两支）。
            for card in record.get("cards") or ():
                if isinstance(card, dict) and card.get("card_id") is not None:
                    card_id = int(card["card_id"])
                    if card_id in self.processing_faces:
                        self.processing_faces[card_id] = True
            return
        if delta_type != "card_move":
            return
        to_zone = record.get("to_zone") or {}
        if to_zone.get("zone") != "processing":
            return
        from_zone = record.get("from_zone") or {}
        concealed = (
            from_zone.get("zone") == "hand" and record.get("reason") == "LOSE"
        )
        for card in record.get("cards") or ():
            if not isinstance(card, dict) or card.get("card_id") is None:
                continue
            card_id = int(card["card_id"])
            self.processing_faces[card_id] = (
                (not concealed) or card_id in self.public_faces
            )

    def _card_reveal(self, record: dict[str, Any], seq: int) -> None:
        """旧录像的一条手牌亮牌（票 02 前的 ``card_reveal``）：走 :meth:`_show` 同一条分支。

        票 07 起叙事把「展示」与「亮出」分开：展示（``show`` / 旧 ``card_reveal``）写
        「展示」，亮出（``card_move`` 进处理区）才写「亮出」。旧录像仍要能读，故这里只把
        旧的单张形状**归一**成 ``show`` 的 ``cards`` + ``from_zone``，行文仍由同一份生成器
        产出（不另写一套措辞）。旧档没有 ``from_zone`` ⇒ 按手牌档（火攻）处理。
        """
        card = record.get("card")
        cards = [card] if isinstance(card, dict) else []
        self._show_cards(
            seq,
            record.get("seat"),
            cards,
            from_zone={"zone": "hand", "seat": record.get("seat")},
            frame_id=record.get("frame_id"),
        )

    def _deck_reveal(self, record: dict[str, Any], seq: int) -> None:
        """牌堆顶的公开展示（bingshi-jie-lu-yusheng 票 02 的旧 ``deck_reveal``）。

        票 02 起新记录统一成 ``show``；旧录像的这一条按 :meth:`_show` 的牌堆档讲
        「展示牌堆顶 …」，不登记 ``reveal_frames``（那个表服务火攻的弃牌 / 放弃结算）。
        """
        cards = [card for card in record.get("cards") or () if isinstance(card, dict)]
        self._show_cards(
            seq,
            record.get("seat"),
            cards,
            from_zone={"zone": "deck"},
            frame_id=None,
        )

    def _show(self, record: dict[str, Any], seq: int) -> None:
        """一次展示（票 02 的 ``show`` / 票 07 的叙事）：牌堆档「展示牌堆顶」，其余「展示」。

        ``from_zone.zone == "deck"`` ⇒ 一条「座位N 展示牌堆顶 【牌】…」，不登记
        ``reveal_frames``（牌不移动，火攻的弃牌 / 放弃表与它无关）；
        其余（手牌 / 装备 / 处理区）⇒ 一条「座位N 展示 【牌】…」，并登记 ``reveal_frames``
        ——【火攻】结算结束时要按帧补「亮出之后弃置 / 放弃」那一行。

        旧档 ``card_reveal`` / ``deck_reveal`` 由 :meth:`_card_reveal` / :meth:`_deck_reveal`
        归一后进同一个 :meth:`_show_cards`：措辞只有这一份。
        """
        cards = [card for card in record.get("cards") or () if isinstance(card, dict)]
        self._show_cards(
            seq,
            record.get("seat"),
            cards,
            from_zone=record.get("from_zone") or {},
            frame_id=record.get("frame_id"),
        )

    def _show_cards(
        self,
        seq: int,
        seat: object,
        cards: Sequence[Mapping[str, Any]],
        *,
        from_zone: Mapping[str, Any],
        frame_id: object,
    ) -> None:
        """展示的唯一行文口（旧档两种形状都归一到这里；票 07 起措辞是「展示」）。"""
        if not self.started or seat is None or not cards:
            return
        if from_zone.get("zone") == "deck":
            self._line(seq, [*self._seat(seat), _act(" 展示牌堆顶 "), *_cards(cards)])
            return
        self._line(seq, [*self._seat(seat), _act(" 展示 "), *_cards(cards)])
        if isinstance(frame_id, int):
            self.reveal_frames[frame_id] = {"passed": False, "discarded": False}

    def _charge_point(self, record: dict[str, Any], seq: int) -> None:
        """蓄力点变化（zhugejin-sp-mou 票 00）：加点 / 花点各一行中文。"""
        if not self.started:
            return
        seat = record.get("seat")
        if seat is None:
            return
        before = int(record.get("before", 0))
        after = int(record.get("after", 0))
        if after == before:
            return
        gained = after > before
        self._line(
            seq,
            [
                *self._seat(seat),
                _act(" 获得蓄力点 " if gained else " 消耗蓄力点 "),
                _number(abs(after - before), "dmg"),
                _act(f" 点（蓄力点 {after}）"),
            ],
        )

    def _armor_change(self, record: dict[str, Any], seq: int) -> None:
        """护甲值变化（W7 的第二条体力轴）：获得护甲 / 被伤害吸收各一行中文。

        ``after > before`` = 获得护甲（【矢北】的开局 3 点）；``after < before`` = 本次伤害
        先扣掉了护甲——**被吸收的伤害仍算一次全额伤害**，``hp_change`` 那行照写全值
        （护甲全吸收时没有那一行）。
        """
        if not self.started:
            return
        seat = record.get("seat")
        if seat is None:
            return
        before = int(record.get("before", 0))
        after = int(record.get("after", 0))
        if after == before:
            return
        gained = after > before
        segments = [
            *self._seat(seat),
            _act(" 获得护甲 " if gained else " 护甲吸收伤害 "),
            _number(abs(after - before), "dmg"),
            _act(f" 点（护甲 {after}）"),
        ]
        self._line(seq, segments)

    def _flipped_change(self, record: dict[str, Any], seq: int) -> None:
        """翻面 / 翻回正面：一行中文。跳过回合的因果**不**在这里解释（事件流只写状态）。"""
        if not self.started:
            return
        seat = record.get("seat")
        if seat is None:
            return
        self._line(
            seq,
            [
                *self._seat(seat),
                _act(" 翻面（背面朝上）" if record.get("flipped") else " 翻回正面"),
            ],
        )

    def _chained_change(self, record: dict[str, Any], seq: int) -> None:
        """横置 / 重置（M5-03 的 ``chained_change``）：一行中文，不读牌名、不判原因。

        delta 只给"哪个座位、新值是什么"；铁索的 toggle 与属性伤害命中的结算后重置
        都是同一个状态变化，事件流因此只写「横置」/「重置」，不替引擎解释是谁造成的。
        """
        if not self.started:
            return
        seat = record.get("seat")
        if seat is None:
            return
        self._line(
            seq,
            [*self._seat(seat), _act(" 横置" if record.get("chained") else " 重置")],
        )

    def _wine_change(self, record: dict[str, Any], seq: int) -> None:
        """【酒】加伤状态（M5-04 的 ``wine_change``）：置位 / 消失各一行中文。

        ``active=True`` = 出牌阶段使用【酒】置上加伤（濒死自救不产生这条）；
        ``active=False`` = 下一张【杀】兑现或回合末清理——玩家因此看得见"加伤还在不在"。
        """
        if not self.started:
            return
        seat = record.get("seat")
        if seat is None:
            return
        text = " 进入【酒】状态" if record.get("active") else " 的【酒】加伤消失"
        self._line(seq, [*self._seat(seat), _act(text)])

    def _mark_reveal_action(self, kind: str) -> None:
        """亮牌之后、结算结束之前的 ``Pass`` ⇒ 显式放弃（有同花色也可以放弃）。"""
        if kind != "Pass":
            return
        for state in self.reveal_frames.values():
            state["passed"] = True

    def _fire_attack_end(self, record: dict[str, Any], seq: int) -> None:
        """【火攻】结算结束：把「亮出之后发生了什么」补成一行。

        - 弃了一张同花色牌 ⇒ 弃置行已经由 ``card_move`` 写过，这里不再补；
        - 显式放弃 ⇒ 写「放弃」；
        - 两者都没有 ⇒ 引擎没发弃牌询问（没有同花色）⇒「放弃（无可弃的同花色牌）」。
        """
        frame_id = record.get("frame_id")
        state = self.reveal_frames.pop(frame_id, None) if isinstance(frame_id, int) else None
        if state is None or state["discarded"]:
            return
        source = record.get("source")
        if state["passed"]:
            self._line(seq, [*self._subject(source), _act(" 放弃")])
        else:
            self._line(
                seq,
                [*self._subject(source), _act(" 放弃（无可弃的同花色牌）")],
            )

    def _hp_change(self, record: dict[str, Any], seq: int) -> None:
        if not self.started:
            return
        seat = record.get("seat")
        if seat is None:
            return
        seat = int(seat)
        amount = int(record.get("amount", 0))
        if amount == 0:
            return
        pending = self.pending_damage
        self.pending_damage = None
        if amount > 0:
            self._line(
                seq,
                [
                    *self._seat(seat),
                    _act(" 回复 "),
                    _number(amount, "dmg"),
                    _act(" 点体力"),
                ],
            )
            return
        if pending is not None and pending[0] == seat:
            self._line(
                seq,
                [
                    *self._seat(seat),
                    _act(" 受到 "),
                    _number(-amount, pending[1]),
                    _act(" 点伤害"),
                ],
            )
            return
        self._line(
            seq,
            [
                *self._seat(seat),
                _act(" 失去 "),
                _number(-amount, "dmg"),
                _act(" 点体力"),
            ],
        )

    def _card_move(self, record: dict[str, Any], seq: int) -> None:
        if not self.started:
            return  # 开局发牌不进叙事：牌桌从第一个回合开始讲
        cards = record.get("cards") or ()
        if not cards:
            return
        to_zone = record.get("to_zone") or {}
        to = to_zone.get("zone")
        frame_id = record.get("frame_id")
        if (
            to == "discard"
            and isinstance(frame_id, int)
            and frame_id in self.reveal_frames
        ):
            self.reveal_frames[frame_id]["discarded"] = True
        if to == "hand":
            from_zone = record.get("from_zone") or {}
            from_seat = from_zone.get("seat")
            to_seat = to_zone.get("seat")
            if (
                str(record.get("reason") or "") == "PUT"
                and from_zone.get("zone") == "hand"
                and from_seat is not None
                and to_seat is not None
                and int(from_seat) != int(to_seat)
            ):
                # **交给**（票 08）：`PUT` 的手牌 → 手牌是"给出"，与顺手牵羊的 `LOSE`
                # （拿走）同形状分开。给牌者与收牌者各写一句，牌面按查看者可见性。
                self._give(record, seq, cards)
                return
            self._gain(record, seq, cards)
            return
        if is_reveal_move(record):
            # 票 07：**亮出**（五谷 / 涉猎的牌堆顶 N 张、判定牌、判定区里的牌、蛊惑验明）
            # 走 `card_move` 进处理区 ⇒ 一行「座位N 武将 亮出 【牌】…」。使用 / 打出同样是
            # hand → processing，但 `reason = USE`：那是"使用段"，由上面 `_action` 的
            # 「使用 / 打出」一行讲，不在这里重复（判据住 `visibility.is_reveal_move`）。
            subject = record.get("owner")
            if subject is None:
                subject = (record.get("from_zone") or {}).get("seat")
            self._line(seq, [*self._seat(subject), _act(" 亮出 "), *_cards(cards)])
            return
        if to == "discard":
            # 使用 / 判定牌离开处理区已有各自的行；其余弃置（弃牌阶段、拆牌、死亡清场）
            # 是公开事实，牌名可以写。
            reason = record.get("reason")
            if reason == "REFORGE":
                # 重铸是**失去**不是弃置（M5-08b / §5.1.3）：事件流写「重铸」。
                self._reforge(record, seq, cards)
                return
            if reason == "PINDIAN":
                # 拼点牌置入弃牌堆：算失去、**不算弃置**（huo-taishici-xunyu 票 03 /
                # `06` §5 的拼点裁定行）⇒ 事件流不写「弃置」。
                self._pindian_card(record, seq, cards)
                return
            if reason in ("USE", "JUDGE"):
                return
            self._discard(record, seq, cards)
            return
        # 进处理区（亮出已由上面那一支讲；使用段归 action）/ 装备区 / 判定区 / 牌堆：
        # 牌堆顺序不公开，其余已有各自的行。

    def _give(
        self, record: dict[str, Any], seq: int, cards: Sequence[Mapping[str, Any]]
    ) -> None:
        """「A 交给 B N 张牌」（票 08）：给牌者出现在事件流里，不再只写接收者的"获得"。

        判据由**记录的形状**给出（不需要新的记录字段）：``reason == PUT`` ∧ 手牌 → 手牌 ∧
        两个座位不同。顺手牵羊是 ``LOSE``（拿走），仍走 :meth:`_gain`。
        """
        from_zone = record.get("from_zone") or {}
        to_zone = record.get("to_zone") or {}
        giver = from_zone.get("seat")
        receiver = to_zone.get("seat")
        segments = [*self._subject(giver), _act(" 交给 "), *self._subject(receiver)]
        if cards_visible(record, self.viewer, exchange_faces=self.processing_faces):
            segments.extend([_act(" "), *_cards(cards)])
        else:
            segments.append(_act(f" {len(cards)} 张牌"))
        self._line(seq, segments)

    def _gain(
        self, record: dict[str, Any], seq: int, cards: Sequence[Mapping[str, Any]]
    ) -> None:
        """进手牌：**牌堆来源写「摸牌」**（D14 / U4-06），其余来源（顺 / 借刀 / 获得）写「获得」。

        `GLOSSARY「获得」` 的规则定义不动：摸牌在规则上也算获得；这里只换玩家语言。
        """
        to_zone = record.get("to_zone") or {}
        seat = to_zone.get("seat")
        if seat is None:
            return
        from_zone = record.get("from_zone") or {}
        verb = " 摸牌" if from_zone.get("zone") == "deck" else " 获得"
        segments = [*self._subject(seat), _act(verb)]
        # 票 12：交换的回手腿按**进处理区那一刻的公开性**回答——非公开的牌对第三方
        # 只写"获得 N 张牌"（收到它的本人照常可见，判据住 `cards_visible`）。
        if cards_visible(
            record, self.viewer, exchange_faces=self.processing_faces
        ):
            segments.extend(_cards(cards))
        else:
            segments.append(_act(f" {len(cards)} 张牌"))
        self._line(seq, segments)

    def _discard(
        self, record: dict[str, Any], seq: int, cards: Sequence[Mapping[str, Any]]
    ) -> None:
        from_zone = record.get("from_zone") or {}
        owner = record.get("owner")
        origin = from_zone.get("seat")
        if owner is None:
            owner = origin
        if owner is None:
            self._line(seq, [_act("弃置"), *_cards(cards)])
            return
        if origin is not None and int(origin) != int(owner):
            # 过河拆桥这类：牌从别人的区域离开，写成"武将 的【牌】被弃置"。
            segments = [
                *self._subject(origin),
                _act(" 的"),
                *_cards(cards),
                _act("被弃置"),
            ]
        else:
            segments = [*self._subject(owner), _act(" 弃置"), *_cards(cards)]
        self._line(seq, segments)

    def _hand_swap(self, record: dict[str, Any], seq: int) -> None:
        """一次**交换手牌**（bingshi-shi-lusu 票 04）：**一条摘要**，不写任何牌面。

        交换是私密信息的交换——牌面既不从哪一边亮出、也不进事件流，公开的事实只有"谁和
        谁换了、各几张"（记录流里那条 ``hand_swap`` 的类型上就没有牌）。所以这一档**不**
        走 ``_cards``：文案里没有牌 id / 牌名 / 花色 / 点数。

        措辞固定：``座位A 与 座位B 交换了手牌（A 失去 N 张、获得 M 张；B 失去 M 张、获得 N 张）``
        ——两侧的计数是同一份事实的两半（A 失去的 = B 获得的），故四格都写出来。
        """
        a = record.get("a")
        b = record.get("b")
        if a is None or b is None:
            return
        a_lost = int(record.get("a_lost") or 0)
        a_gained = int(record.get("a_gained") or 0)
        b_lost = int(record.get("b_lost") or 0)
        b_gained = int(record.get("b_gained") or 0)
        self._line(
            seq,
            [
                *self._seat(a),
                _act(" 与 "),
                *self._seat(b),
                _act(" 交换了手牌（"),
                *self._subject(a),
                _act(f" 失去 {a_lost} 张、获得 {a_gained} 张；"),
                *self._subject(b),
                _act(f" 失去 {b_lost} 张、获得 {b_gained} 张）"),
            ],
        )

    def _pindian(
        self, record: dict[str, Any], seq: int
    ) -> None:
        """一次拼点的揭晓（huo-taishici-xunyu 票 03）：双方各一张牌 + 每一对的结果。

        平点 = 双方都没赢（规则第十二章 12.1 L1318–L1319 / 12.4），按「没赢」写。
        """
        initiator = record.get("initiator")
        targets = tuple(record.get("targets") or ())
        cards = tuple(record.get("cards") or ())
        won = tuple(record.get("won") or ())
        if initiator is None or not targets or len(cards) < len(targets) + 1:
            return
        for index, target in enumerate(targets):
            subject = self._subject(initiator)
            other = self._subject(target)
            verdict = "赢" if index < len(won) and won[index] else "没赢"
            self._line(
                seq,
                [
                    *subject,
                    _act(" 与 "),
                    *other,
                    _act(" 拼点："),
                    *_cards((cards[0],)),
                    _act(" vs "),
                    *_cards((cards[index + 1],)),
                    _act(f"——{verdict}"),
                ],
            )

    def _pindian_card(
        self, record: dict[str, Any], seq: int, cards: Sequence[Mapping[str, Any]]
    ) -> None:
        """拼点牌置入弃牌堆：写「拼点牌…置入弃牌堆」，不写「弃置」。"""
        owner = record.get("owner")
        origin = (record.get("from_zone") or {}).get("seat")
        if owner is None:
            owner = origin
        segments = [*self._subject(owner), _act(" 的拼点牌"), *_cards(cards), _act("置入弃牌堆")]
        self._line(seq, segments)

    def _reforge(
        self, record: dict[str, Any], seq: int, cards: Sequence[Mapping[str, Any]]
    ) -> None:
        """重铸（M5-08b / §5.1.3）：**失去**一张牌并摸一张，事件流写「重铸」不写「弃置」。"""
        from_zone = record.get("from_zone") or {}
        owner = record.get("owner")
        origin = from_zone.get("seat")
        if owner is None:
            owner = origin
        if owner is None:
            self._line(seq, [_act("重铸"), *_cards(cards)])
            return
        self._line(seq, [*self._subject(owner), _act(" 重铸"), *_cards(cards)])

    # -- 应答 ---------------------------------------------------------------

    def _action(self, record: dict[str, Any], seq: int) -> None:
        if not record.get("accepted"):
            return
        action = record.get("action") or {}
        kind = action.get("kind")
        actor = self.last_query_actor
        if actor is None:
            return
        self._mark_reveal_action(str(kind))
        if kind == "ActivateSkill":
            answers_seq = action.get("answers_seq")
            # 排队面上点中的技能还能在它自己的流程里取消 ⇒ 点选不是发动（用户 2026-12-13）；
            # 真发动由发动缓冲里"效果真的开跑"的那条出行，取消掉的一条都不出。
            if isinstance(answers_seq, int) and answers_seq in self.queue_faces:
                return
            skill_id = str(action.get("skill_id") or "")
            name = self._skill_name(skill_id)
            self.activation_lines.add((int(seq), int(actor), skill_id))
            self._line(
                seq,
                [*self._subject(actor), _act(" 发动"), _span(f"【{name}】", "skill")],
            )
            return
        card = action.get("card")
        if not isinstance(card, dict):
            return
        if kind == "UseCard":
            segments = [*self._subject(actor), _act(" 使用"), *_cards((card,))]
            targets = tuple(int(target) for target in action.get("targets") or ())
            if targets and targets != (actor,):
                segments.append(_act(" → "))
                for index, target in enumerate(targets):
                    if index:
                        segments.append(_act("、"))
                    segments.append(_span(f"座位{target}", "seat"))
            self._line(seq, segments)
        elif kind == "PlayCard":
            self._line(seq, [*self._subject(actor), _act(" 打出"), *_cards((card,))])
        elif kind == "SubstituteJudgeCard":
            # 改判**不是打出**（feng-zhangjiao 票 02）：叙事写「改判」，与打出 / 使用分开。
            self._line(seq, [*self._subject(actor), _act(" 改判 → "), *_cards((card,))])

    # -- 终局 ---------------------------------------------------------------

    def _game_end(self, record: dict[str, Any], seq: int) -> None:
        result = record.get("result")
        side = record.get("side")
        winners = tuple(int(seat) for seat in record.get("winners") or ())
        segments: list[dict[str, Any]] = [_act("对局结束")]
        reason = str(record.get("reason") or "")
        if result == "draw":
            segments.append(_act(" · 平局"))
            if reason == "round_limit":
                # 用户 2026-11-04：第 300 回合结束 = 平局（大战三百回合，鸣金收兵）。
                segments.append(_act(" · 大战300回合不分胜负，鸣金收兵"))
        else:
            label = _SIDE_LABELS.get(str(side)) if side is not None else None
            if label is not None:
                segments.append(_act(f" · {label}获胜"))
        if winners:
            segments.append(_act(" · 获胜座位："))
            for index, seat in enumerate(winners):
                if index:
                    segments.append(_act("、"))
                segments.append(_span(f"座位{seat}", "seat"))
        self._line(seq, segments)

    # -- 小工具 -------------------------------------------------------------

    def _seat(self, seat: object) -> list[dict[str, str]]:
        if seat is None:
            return []
        index = int(seat)
        segments = [_span(f"座位{index}", "seat")]
        if name := self.seat_names.get(index):
            segments.append(_span(f" {name}", "hero"))
        return segments

    def _subject(self, seat: object) -> list[dict[str, str]]:
        """行动者：有武将名时只写武将名（票面示例 ``郭嘉 发动【遗计】``），没有才写座位号。

        受动的一侧（受伤 / 阵亡 / 判定）仍用 :meth:`_seat` 写"座位N 武将"，让"谁在场上的
        哪个位置"一眼可见。
        """
        if seat is None:
            return []
        index = int(seat)
        if name := self.seat_names.get(index):
            return [_span(name, "hero")]
        return [_span(f"座位{index}", "seat")]

    def _skill_name(self, skill_id: str) -> str:
        base = skill_id.split(":", 1)[0]
        if name := self.skill_names.get(base):
            return name
        return base.rsplit(".", 1)[-1] or "技能"

    # -- 技能发动（票 08：锁定 / 强制 / 转化）--------------------------------

    def skill_activation_line(
        self, *, seq: int, seat: int, skill_id: str, targets: tuple[int, ...]
    ) -> None:
        """一条「发动【X】」行（票 08）：来源 = 引擎的 ``skill_activations`` 缓冲。

        记录流里**只有经应答的**发动（``ActivateSkill`` 动作）才有行；锁定技 / 强制段 /
        转化技没有这个动作，旧事件流因此整段没有技能行（用户 2026-12-13 报障）。
        本方法把那条缓冲接进来，落在**触发它的那条记录之后**（``seq`` = 缓冲里定格的值）。
        """
        key = (int(seq), int(seat), str(skill_id))
        if key in self.activation_lines:
            return  # 记录流已经为这一次发动出过行（同 seq / 同座位 / 同技能）
        self.activation_lines.add(key)
        segments = [
            *self._subject(seat),
            _act(" 发动"),
            _span(f"【{self._skill_name(skill_id)}】", "skill"),
        ]
        if targets:
            segments.append(_act(" → "))
            for index, target in enumerate(targets):
                if index:
                    segments.append(_act("、"))
                segments.append(_span(f"座位{target}", "seat"))
        self._line(seq, segments)

    def _line(self, seq: int, segments: list[dict[str, str]]) -> None:
        if self.phase_dirty and self.phase is not None:
            self.entries.append(_divider(seq, self.phase))
            self.phase_dirty = False
        self.entries.append(_line(seq, segments))


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _record_seq(record: object) -> object:
    """记录的 ``seq``（只读属性 / 已序列化 dict 的键）；``header`` 没有它 ⇒ ``None``。"""
    if isinstance(record, Mapping):
        return record.get("seq")
    return getattr(record, "seq", None)


def _payload(record: object) -> dict[str, Any]:
    """记录模型 / 已序列化 JSON → 同一种 dict（生成器只认这一种形状）。

    ``query`` 记录**不 dump 候选与视角**：生成器从它只读 ``query.actor``
    （见 :meth:`_Narrator.absorb`），而 ``legal_actions`` 是 ``C(可弃池, count)`` 的全枚举
    （20 张手牌 4,845 条）、``view`` 是整桌视角 —— 整份 dump 实测 0.54 s（10,626 条时
    1 秒以上），那一下正好卡在弃牌阶段切进来的时候。记录模型 / 记录流 / 金录像一个字节不动。
    """
    if isinstance(record, Mapping):
        return dict(record)
    dump = getattr(record, "model_dump", None)
    if callable(dump):
        if getattr(record, "kind", None) == "query":
            return dump(mode="json", exclude={"query": {"legal_actions", "view"}})
        return dump(mode="json")
    return json.loads(record_json(record))


def _span(text: str, cls: str) -> dict[str, str]:
    return {"text": text, "cls": cls}


def _act(text: str) -> dict[str, str]:
    return _span(text, "act")


def _number(amount: int, cls: str) -> dict[str, str]:
    return _span(str(amount), cls)


def _display(card: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """一张记录里的牌 → 展示契约；坏牌面返回 ``None``（调用方显式占位，不猜牌名）。"""
    try:
        return card_display(CardRef.model_validate(dict(card)))
    except (ValueError, TypeError):
        return None


def _cards(cards: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """牌名分段：火杀 / 雷杀显示「杀」并按展示契约的 ``attribute`` 分色。"""
    segments: list[dict[str, str]] = []
    for index, card in enumerate(cards):
        if index:
            segments.append(_act("、"))
        display = _display(card)
        if display is None:
            segments.append(_span("【？】", "card"))
            continue
        segments.append(_span(f"【{display['display_name']}】", _card_class(display)))
    return segments


def _card_class(display: Mapping[str, Any]) -> str:
    return {"火焰": "card-fire", "雷电": "card-thunder"}.get(
        str(display.get("attribute")), "card"
    )


def _damage_class(cards: Sequence[Mapping[str, Any]]) -> str:
    """伤害数字的颜色：火伤红 / 雷伤蓝；读的是伤害来源牌的展示属性。"""
    for card in cards:
        display = _display(card)
        if display is None:
            continue
        if display.get("attribute") == "火焰":
            return "dmg-fire"
        if display.get("attribute") == "雷电":
            return "dmg-thunder"
    return "dmg"


def _divider(seq: int, text: str) -> dict[str, Any]:
    return {"kind": "divider", "seq": seq, "text": text}


def _line(seq: int, segments: list[dict[str, str]]) -> dict[str, Any]:
    return {
        "kind": "line",
        "seq": seq,
        "text": "".join(segment["text"] for segment in segments),
        "segments": segments,
    }


@lru_cache(maxsize=8)
def _name_tables(pack_id: str) -> tuple[dict[str, str], dict[str, str]]:
    """``pack_id`` → （武将 id → 中文名，技能 id → 中文名）。

    数据文件是只读进料；同一进程里反复生成叙事时不必每次重读 / 重校验。装备技能的
    中文名取它所依附的**装备牌名**（与 ``build_skills`` 同一条派生）。
    """
    tables = load_hero_tables(pack_id)
    hero_names = {hero.id: hero.name for table in tables for hero in table.heroes}
    skill_names: dict[str, str] = {}
    for table in tables:
        for hero in table.heroes:
            # 票 08 A：与武将面 / 候选面同一口径——名字表由数据层的唯一构造口给（显式
            # skill_id 按被引用的 id 建键），否则会多出一个短 id 派生的幽灵键。
            skill_names.update(hero_skill_names(hero))
    for card_type in load_content_pack(pack_id).card_types:
        skill_names[f"equip.{card_type.id}"] = card_type.name
    return hero_names, skill_names

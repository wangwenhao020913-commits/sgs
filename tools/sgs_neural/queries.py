"""完整候选、规范化键与老师动作映射（ai-neural-pilot 票 01 / spec §4.3）。

三条硬口径：

1. **候选 = 引擎这一问的完整并集**：``PLAY_PHASE`` 时
   ``legal_actions ∪ transform_actions ∪ designation_actions``；不读 v16 / 老师的短名单，
   预发动清单非空直接停机点名。
2. **规范化键是语义面**：忽略 ``answers_seq``、忽略物理 ``card_id``，卡面按
   （牌名 / 花色 / 点数 / 槽位 / 射程 / 颜色 / 虚拟来源牌面）表达；目标、附带指定保留
   次序；**来源牌面顺序按引擎**（顺序是语义，见 spec §4.3 的来源顺序裁定）。固定语义排序、
   重复键去重。
3. **同面复制牌只在真实引擎验证等价后合并**：对每个同键但物理牌号不同的组，先用引擎
   的 ``Engine.submit`` + 下一步询问 / 终局与状态指纹验证“换一张同面实体牌结果相同”；
   不等价则把组原样写进报告并抛 :class:`SameFaceConflictError`，不静默合并。

老师映射（:func:`resolve_teacher_action`）：

- 已在本池 → 直接取；
- 转化技的 ``ActivateSkill`` → 调引擎同源的
  :func:`sgs.skills.resolve_conversion_confirmation` 解析回普通使用 / 打出，再查唯一候选；
- 借刀附带指定 → 用 ``targets`` + ``designations`` 直接匹配；
- 不在池里 / 转换失败 / 键不唯一 → :class:`TeacherMappingError`，**绝不退回 v16**。
"""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sgs.effects import locate
from sgs.engine import Engine
from sgs.skills import resolve_conversion_confirmation
from sgs.state import (
    Action,
    ActivateSkill,
    ArrangeCards,
    CardRef,
    DiscardCards,
    Distribute,
    EndPhase,
    Pass,
    PlayCard,
    PlayerView,
    Query,
    Reforge,
    SelectCards,
    SelectOption,
    SelectOptions,
    SubstituteJudgeCard,
    UseCard,
)

__all__ = [
    "Candidate",
    "CandidateError",
    "CandidatePool",
    "SameFaceConflictError",
    "SameFaceGroup",
    "SameFaceReport",
    "TeacherMapping",
    "TeacherMappingError",
    "build_candidate_pool",
    "canonical_action_key",
    "ensure_no_play_phase_preactivations",
    "normalize_action",
    "resolve_teacher_action",
    "same_face_equivalence_report",
    "visible_card_resolver",
]

_ACTION_SOURCE_ORDER: tuple[str, ...] = ("legal", "transform", "designation")
"""同一语义候选的来源标签次序（去重时按这一序合并）。"""

_KIND_ORDER: Mapping[str, int] = {
    "UseCard": 0,
    "PlayCard": 0,
    "Reforge": 1,
    "ActivateSkill": 2,
    "SubstituteJudgeCard": 3,
    "DiscardCards": 4,
    "SelectCards": 5,
    "SelectOption": 6,
    "SelectOptions": 7,
    "Distribute": 8,
    "ArrangeCards": 9,
    "Pass": 10,
    "EndPhase": 11,
}
"""固定语义排序的构造子次序（白板出牌阶段是 UseCard / Reforge / EndPhase）。"""


class CandidateError(Exception):
    """候选构建 / 规范化失败（fail-closed；消息点名 seed / seq / seat / action）。"""


class TeacherMappingError(CandidateError):
    """老师动作无法唯一映射回完整候选。"""


class SameFaceConflictError(CandidateError):
    """同面不同物理牌在真实引擎上不等价：保留组并停机，不静默合并。"""

    def __init__(self, message: str, *, report: "SameFaceReport") -> None:
        super().__init__(message)
        self.report = report


@dataclass(frozen=True)
class SameFaceGroup:
    """一组“规范化键相同、物理牌号不同”的动作及其引擎验证结果。"""

    key: str
    actions: tuple[Action, ...]
    equivalent: bool
    reason: str | None = None

    @property
    def card_ids(self) -> tuple[int, ...]:
        return tuple(
            sorted(
                {
                    card_id
                    for action in self.actions
                    for card_id in _action_card_ids(action)
                }
            )
        )


@dataclass(frozen=True)
class SameFaceReport:
    """同面组的完整报告（不等价组仍在 ``actions`` 里，未丢任何物理候选）。"""

    groups: tuple[SameFaceGroup, ...]

    @property
    def equivalent(self) -> bool:
        return all(group.equivalent for group in self.groups)


@dataclass(frozen=True)
class Candidate:
    """一条完整候选：语义键 + 可提交代表 + 来源池标签 + 规范化动作。"""

    key: str
    action: Action
    sources: tuple[str, ...]
    normalized: dict[str, Any]


@dataclass(frozen=True)
class CandidatePool:
    """一次 ``PLAY_PHASE`` 询问的完整候选集（不含老师答案 / 模型特征）。"""

    seed: int
    learning_seat: int
    query_kind: str
    seq: int
    actor: int
    candidates: tuple[Candidate, ...]
    candidate_mask: tuple[bool, ...]
    legal_count: int
    transform_count: int
    designation_count: int
    preactivation_skills: tuple[str, ...]
    activate_skill_candidates: int
    same_face_groups: tuple[SameFaceGroup, ...]
    merged_same_face: int

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(candidate.key for candidate in self.candidates)

    @property
    def actions(self) -> tuple[Action, ...]:
        return tuple(candidate.action for candidate in self.candidates)

    @property
    def sources(self) -> tuple[tuple[str, ...], ...]:
        return tuple(candidate.sources for candidate in self.candidates)

    @property
    def mask(self) -> tuple[bool, ...]:
        return self.candidate_mask

    @property
    def count(self) -> int:
        return len(self.candidates)

    def __len__(self) -> int:
        return len(self.candidates)

    @staticmethod
    def sort_key(key: str) -> tuple[int, str]:
        """候选键的固定语义序：先按构造子族，再按规范化 JSON 字典序。"""
        try:
            payload = json.loads(key)
        except (TypeError, ValueError) as error:  # pragma: no cover - 键只由本模块生成
            raise CandidateError(f"候选键不是 canonical JSON：{key!r}") from error
        kind = payload.get("kind")
        if not isinstance(kind, str):
            raise CandidateError(f"候选键缺少 kind：{key!r}")
        rank = _KIND_ORDER.get(kind)
        if rank is None:
            raise CandidateError(f"未登记的候选构造子：{kind!r}")
        return (rank, key)

    def index_of_key(self, key: str) -> int:
        indices = [index for index, candidate in enumerate(self.candidates) if candidate.key == key]
        if not indices:
            raise TeacherMappingError(
                f"老师动作不在完整候选里（seed={self.seed} seq={self.seq} seat={self.actor}）：{key}"
            )
        if len(indices) > 1:
            raise TeacherMappingError(
                f"老师动作映射不唯一（seed={self.seed} seq={self.seq} seat={self.actor}，"
                f"{len(indices)} 条候选同键）：{key}"
            )
        return indices[0]


@dataclass(frozen=True)
class TeacherMapping:
    """老师动作 → 完整候选的唯一映射。"""

    index: int
    key: str
    action: Action
    via: str
    """``direct``（已在完整候选内）或 ``conversion``（引擎同源解析后命中）。"""


# ---------------------------------------------------------------------------
# 可见牌面 / 规范化
# ---------------------------------------------------------------------------


def visible_card_resolver(
    view: PlayerView, revealed: Sequence[CardRef] = ()
) -> dict[int, CardRef]:
    """观察者这一问能看见的实体牌（hand / equip / judge / 公共区 / 授予牌）。

    **不含** ``processing_concealed`` 指出的扣置牌：它们的牌面不许被任何候选 / 快照
    编码解析出来。同一 ``card_id`` 只应有一种牌面；冲突即 fail-closed。
    """
    concealed = frozenset(int(card_id) for card_id in view.processing_concealed)
    cards: list[CardRef] = []
    cards.extend(view.self_hand)
    for player in view.players:
        cards.extend(player.equip)
        cards.extend(player.judge)
    cards.extend(view.discard)
    cards.extend(view.processing)
    cards.extend(view.deck_top)
    cards.extend(view.borrowed_hand)
    cards.extend(view.hero_zone_cards)
    cards.extend(revealed)
    resolver: dict[int, CardRef] = {}
    for card in cards:
        card_id = int(card.card_id)
        if card_id in concealed:
            continue
        existing = resolver.get(card_id)
        if existing is not None and existing != card:
            raise CandidateError(
                f"可见牌 id={card_id} 出现两种牌面：{existing!r} vs {card!r}"
            )
        resolver[card_id] = card
    return resolver


def _enum_value(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


def _card_face(card: CardRef) -> dict[str, Any]:
    """一张牌的**语义牌面**（不含物理 ``card_id`` / 虚拟 id）。"""
    return {
        "type": card.type,
        "name": card.name,
        "suit": _enum_value(card.suit),
        "rank": card.rank,
        "slot": _enum_value(card.slot),
        "attack_range": card.attack_range,
        "color": _enum_value(card.color),
        "virtual": bool(card.is_virtual),
        "virtual_sources": [],
    }


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _normalized_card(
    card: CardRef,
    resolver: Mapping[int, CardRef],
    *,
    context: str,
) -> dict[str, Any]:
    face = _card_face(card)
    if not card.is_virtual:
        visible = resolver.get(int(card.card_id))
        if visible is None:
            raise CandidateError(
                f"{context}：实体牌 id={card.card_id} 不在本问可见牌面里"
                "（拒绝泄露 / 猜牌 / 非法提交）"
            )
        if _card_face(visible) != face:
            raise CandidateError(
                f"{context}：实体牌 id={card.card_id} 的牌面与可见面不符"
            )
    sources: list[dict[str, Any]] = []
    if card.virtual_sources:
        for source_id in card.virtual_sources:
            source = resolver.get(int(source_id))
            if source is None:
                raise CandidateError(
                    f"{context}：转化来源牌 id={source_id} 不在本问可见牌面里（拒绝泄露 / 猜牌）"
                )
            sources.append(_card_face(source))
        # 来源牌面顺序 = 引擎 `virtual_sources` 的顺序；真实引擎已证明来源顺序影响处理区 /
        # 弃牌顺序与后续洗牌，故**不排序**、不做多重集合并。同面等价复制牌仍由真实引擎
        # 转移验证后合并（它们的牌面序列相同）。
    face["virtual_sources"] = sources
    return face


@dataclass(frozen=True)
class _Click:
    """规范化时的上下文（只用于报错点名）。"""

    seed: int
    seq: int
    seat: int
    action: str

    def text(self) -> str:
        return f"seed={self.seed} seq={self.seq} seat={self.seat} action={self.action}"


def normalize_action(
    action: Action,
    *,
    view: PlayerView,
    revealed: Sequence[CardRef] = (),
    context: _Click | str | None = None,
) -> dict[str, Any]:
    """动作的语义面（JSON 可写，忽略 ``answers_seq`` 与物理牌号）。

    ``kind`` 为判别；卡牌按 :func:`_card_face` + 虚拟来源牌面表达。目标 / 附带指定 /
    选择顺序保留，来源牌面顺序按引擎保留（顺序是语义）。未登记的构造子 fail-closed。
    """
    label = (
        context.text()
        if isinstance(context, _Click)
        else (context or "normalize_action")
    )
    resolver = visible_card_resolver(view, revealed)
    base: dict[str, Any] = {"kind": action.kind}
    if isinstance(action, UseCard):
        base["card"] = _normalized_card(action.card, resolver, context=label)
        base["targets"] = list(action.targets)
        base["designations"] = list(action.designations)
        return base
    if isinstance(action, PlayCard | Reforge):
        base["card"] = _normalized_card(action.card, resolver, context=label)
        return base
    if isinstance(action, SubstituteJudgeCard):
        base["skill_id"] = action.skill_id
        base["card"] = _normalized_card(action.card, resolver, context=label)
        return base
    if isinstance(action, DiscardCards):
        base["cards"] = [
            _normalized_card(card, resolver, context=label) for card in action.cards
        ]
        return base
    if isinstance(action, SelectCards):
        base["picks"] = list(action.picks)
        return base
    if isinstance(action, ActivateSkill):
        base["skill_id"] = action.skill_id
        base["choices"] = list(action.choices)
        base["picks"] = list(action.picks)
        return base
    if isinstance(action, SelectOption):
        base["choice"] = action.choice
        return base
    if isinstance(action, SelectOptions):
        base["choices"] = list(action.choices)
        return base
    if isinstance(action, Distribute):
        base["counts"] = [[int(seat), int(count)] for seat, count in action.counts]
        return base
    if isinstance(action, ArrangeCards):
        base["order"] = list(action.order)
        base["split"] = int(action.split)
        return base
    if isinstance(action, Pass | EndPhase):
        return base
    raise CandidateError(f"{label}：未登记的候选构造子 {type(action).__name__}")


def canonical_action_key(
    action: Action,
    *,
    view: PlayerView,
    revealed: Sequence[CardRef] = (),
    context: _Click | str | None = None,
) -> str:
    """规范化动作的 canonical JSON（忽略 ``answers_seq``）。"""
    return _canonical_json(
        normalize_action(action, view=view, revealed=revealed, context=context)
    )


# ---------------------------------------------------------------------------
# 候选池构建
# ---------------------------------------------------------------------------


def _validate_seed(seed: int) -> None:
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 1 << 64:
        raise CandidateError(f"seed 必须是 [0, 2**64) 的整数：{seed!r}")


def _validate_learning_seat(learning_seat: int, players: int) -> None:
    if (
        isinstance(learning_seat, bool)
        or not isinstance(learning_seat, int)
        or not 0 <= learning_seat < players
    ):
        raise CandidateError(
            f"learning_seat 必须是单个合法座位（0..{players - 1}）：{learning_seat!r}"
        )


def ensure_no_play_phase_preactivations(query: Query, *, seed: int) -> None:
    """白板 ``PLAY_PHASE`` 只要出现预发动清单就停机点名（学习 / 代答分流前也用）。

    白板没有武将主动技，预发动清单在 ``PLAY_PHASE`` 应为空；非空表示出现白板特有技能或
    清单口径变化，按 spec 不猜复合动作、不退回 v16。
    """
    if query.kind != "PLAY_PHASE" or not query.preactivations:
        return
    names = ", ".join(sorted(query.preactivations))
    raise CandidateError(
        f"seed={seed} seq={int(query.seq)} seat={int(query.actor)} action=PLAY_PHASE："
        f"标准白板 PLAY_PHASE 出现预发动清单（{names}），"
        "按 spec 先停止报告，不猜复合动作"
    )


def _pool_context(seed: int, query: Query) -> _Click:
    return _Click(
        seed=seed,
        seq=int(query.seq),
        seat=int(query.actor),
        action=query.kind,
    )


def build_candidate_pool(
    query: Query,
    *,
    seed: int,
    learning_seat: int,
    engine: Engine | None = None,
) -> CandidatePool:
    """构建 ``PLAY_PHASE`` 的完整候选池（fail-closed）。

    ``engine`` 只在出现同面不同物理牌时需要（真实引擎验证等价）；没有引擎时若发现
    同面重复就抛 :class:`CandidateError`，**不**静默按牌面合并。
    """
    _validate_seed(seed)
    context = _pool_context(seed, query)
    players = len(query.view.players)
    _validate_learning_seat(learning_seat, players)
    if query.kind != "PLAY_PHASE":
        raise CandidateError(
            f"{context.text()}：完整候选只对 PLAY_PHASE 定义，实得 {query.kind}"
        )
    ensure_no_play_phase_preactivations(query, seed=seed)

    pools: tuple[tuple[str, tuple[Action, ...]], ...] = (
        ("legal", tuple(query.legal_actions)),
        ("transform", tuple(getattr(query, "transform_actions", ()) or ())),
        ("designation", tuple(getattr(query, "designation_actions", ()) or ())),
    )
    grouped: dict[str, list[tuple[Action, str]]] = {}
    for source, actions in pools:
        for action in actions:
            key = canonical_action_key(
                action,
                view=query.view,
                revealed=query.revealed,
                context=context,
            )
            grouped.setdefault(key, []).append((action, source))
    if not grouped:
        raise CandidateError(f"{context.text()}：这一问没有任何候选（legal / transform / designation 全空）")

    verified_groups: list[SameFaceGroup] = []
    merged_same_face = 0
    candidates: list[Candidate] = []
    for key, entries in grouped.items():
        distinct: list[Action] = []
        for action, _source in entries:
            if not any(action == existing for existing in distinct):
                distinct.append(action)
        if len(distinct) > 1:
            if engine is None:
                raise CandidateError(
                    f"{context.text()}：候选 {key} 有 {len(distinct)} 条同面不同实体牌，"
                    "但没有引擎可用于等价验证（不静默合并）"
                )
            report = _verify_same_face_against_engine(engine, query, distinct)
            verified_groups.extend(report.groups)
            if not report.equivalent:
                conflict = next(group for group in report.groups if not group.equivalent)
                raise SameFaceConflictError(
                    f"{context.text()}：同面实体牌在真实引擎上不等价（{conflict.reason}）："
                    f"{key}；已保留全部物理候选并停止",
                    report=report,
                )
            merged_same_face += len(distinct) - 1
            representative = distinct[0]
        else:
            representative = distinct[0]
        source_set = {
            source for _action, source in entries
        }
        sources = tuple(
            source for source in _ACTION_SOURCE_ORDER if source in source_set
        )
        candidates.append(
            Candidate(
                key=key,
                action=representative,
                sources=sources,
                normalized=json.loads(key),
            )
        )

    candidates.sort(key=lambda candidate: CandidatePool.sort_key(candidate.key))
    return CandidatePool(
        seed=seed,
        learning_seat=learning_seat,
        query_kind=query.kind,
        seq=int(query.seq),
        actor=int(query.actor),
        candidates=tuple(candidates),
        candidate_mask=tuple(True for _ in candidates),
        legal_count=len(query.legal_actions),
        transform_count=len(getattr(query, "transform_actions", ()) or ()),
        designation_count=len(getattr(query, "designation_actions", ()) or ()),
        preactivation_skills=tuple(sorted(query.preactivations)),
        activate_skill_candidates=sum(
            1 for candidate in candidates if isinstance(candidate.action, ActivateSkill)
        ),
        same_face_groups=tuple(verified_groups),
        merged_same_face=merged_same_face,
    )


# ---------------------------------------------------------------------------
# 同面牌的真实引擎等价验证
# ---------------------------------------------------------------------------


def _action_card_ids(action: Action) -> tuple[int, ...]:
    card_ids: list[int] = []
    card = getattr(action, "card", None)
    if isinstance(card, CardRef):
        if not card.is_virtual:
            card_ids.append(int(card.card_id))
        card_ids.extend(int(source) for source in card.virtual_sources)
    cards = getattr(action, "cards", ())
    if isinstance(cards, tuple):
        for item in cards:
            if isinstance(item, CardRef) and not item.is_virtual:
                card_ids.append(int(item.card_id))
    return tuple(sorted(set(card_ids)))


def _action_role_signature(
    action: Action, signatures: Mapping[int, str]
) -> tuple[Any, ...]:
    card = getattr(action, "card", None)
    main: Any = None
    sources: tuple[Any, ...] = ()
    if isinstance(card, CardRef):
        if not card.is_virtual:
            main = signatures[int(card.card_id)]
        sources = tuple(
            signatures[int(source)] for source in card.virtual_sources
        )
    cards = tuple(
        signatures[int(item.card_id)]
        for item in getattr(action, "cards", ())
        if isinstance(item, CardRef) and not item.is_virtual
    )
    return (main, sources, cards)


def _card_engine_signature(engine: Engine, card_id: int) -> tuple[Any, ...]:
    state = engine.state
    card = state.card(card_id)
    tags = tuple(
        sorted(
            (
                tag.tag_type.value,
                int(tag.owner),
                str(tag.skill_id),
            )
            for tag in state.tags_of(card_id)
        )
    )
    locks = tuple(
        sorted(
            int(player.seat)
            for player in state.players
            if int(card_id) in (int(value) for value in player.chouli_locks)
        )
    )
    virtual = state.virtual_judge.get(int(card_id))
    virtual_face = None if virtual is None else _card_face(virtual)
    zone = locate(state, int(card_id))
    weiqing = tuple(
        sorted(int(uid) for uid, value in state.weiqing_records if int(value) == int(card_id))
    )
    return _canonical_json(
        {
            "face": _card_face(card),
            "tags": tags,
            "locks": locks,
            "virtual_judge": virtual_face,
            "zone": [zone.zone.value, zone.seat, zone.skill_instance],
            "weiqing": weiqing,
        }
    )


def _view_fingerprint(view: PlayerView) -> str:
    """可见视图的语义指纹（不读隐藏牌 / 不使用 ``model_dump`` 的 exclude 面）。"""
    players = []
    for player in view.players:
        players.append(
            {
                "seat": player.seat,
                "hp": player.hp,
                "hp_max": player.hp_max,
                "armor": player.armor,
                "charge_points": player.charge_points,
                "hand_count": player.hand_count,
                "alive": player.alive,
                "equip": [_card_face(card) for card in player.equip],
                "judge": [_card_face(card) for card in player.judge],
                "sealed_zones": list(player.sealed_zones),
                "hero_zone_count": player.hero_zone_count,
                "chained": player.chained,
                "flipped": player.flipped,
                "wine_active": player.wine_active,
                "zhichi_active": player.zhichi_active,
                "markers": [
                    [marker.name, marker.source_seat, marker.source_skill_id, marker.count]
                    for marker in player.markers
                ],
                "identity": _enum_value(player.identity),
                "hero": player.hero,
                "kingdom": _enum_value(player.kingdom),
                "gender": _enum_value(player.gender),
            }
        )
    concealed = frozenset(int(card_id) for card_id in view.processing_concealed)
    processing = [
        _card_face(card)
        for card in view.processing
        if int(card.card_id) not in concealed
    ]
    return _canonical_json(
        {
            "seat": view.seat,
            "players": players,
            "self_hand": [_card_face(card) for card in view.self_hand],
            "deck_count": view.deck_count,
            "discard": [_card_face(card) for card in view.discard],
            "processing": processing,
            "processing_hidden_count": len(
                [
                    card
                    for card in view.processing
                    if int(card.card_id) in concealed
                ]
            ),
            "turn_seat": view.turn_seat,
            "phase": _enum_value(view.phase),
            "variant": view.variant,
            "hero_zone_cards": [_card_face(card) for card in view.hero_zone_cards],
            "deck_top": [_card_face(card) for card in view.deck_top],
            "borrowed_hand": [_card_face(card) for card in view.borrowed_hand],
            "public_counts": [
                [count.owner, count.seat, count.kind, count.count]
                for count in view.public_counts
            ],
            "public_history": len(view.public_history),
            "self_card_use_counts": [
                [key, count] for key, count in view.self_card_use_counts
            ],
        }
    )


def _query_semantic_signature(query: Query) -> str:
    """下一问的公开语义指纹（用于同面牌换牌后的结果比较）。"""
    union = (
        tuple(query.legal_actions)
        + tuple(getattr(query, "transform_actions", ()) or ())
        + tuple(getattr(query, "designation_actions", ()) or ())
    )
    action_keys = sorted(
        canonical_action_key(action, view=query.view, revealed=query.revealed)
        for action in union
    )
    return _canonical_json(
        {
            "kind": query.kind,
            "actor": query.actor,
            "seq": query.seq,
            "view": _view_fingerprint(query.view),
            "actions": action_keys,
        }
    )


def _transition_signature(engine: Engine) -> str:
    if engine.pending is not None:
        return _canonical_json(
            {"state": "pending", "query": json.loads(_query_semantic_signature(engine.pending))}
        )
    if engine.finished:
        outcome = engine.pending_outcome
        return _canonical_json(
            {
                "state": "finished",
                "outcome": None
                if outcome is None
                else {
                    "result": outcome.result,
                    "winner": outcome.winner,
                    "side": _enum_value(outcome.side),
                    "winners": list(outcome.winners),
                    "reason": outcome.reason,
                },
            }
        )
    return _canonical_json({"state": "idle"})


def _drive_one_action(engine: Engine, action: Action) -> Engine:
    clone = copy.deepcopy(engine)
    if clone.pending is None:
        raise CandidateError("引擎没有待应答询问，无法验证同面牌的转移")
    clone.submit(action)

    class _Unused:
        def respond(self, query):  # pragma: no cover - stop_when 在派出参与者之前截停
            raise AssertionError(f"同面牌验证不应回答下一问：{query!r}")

    participants = [_Unused() for _ in range(len(clone.state.players))]
    clone.run(
        participants,
        stop_when=lambda: clone.pending is not None or clone.finished,
    )
    return clone


def _verify_same_face_against_engine(
    engine: Engine, query: Query, actions: Sequence[Action]
) -> SameFaceReport:
    if engine.pending is None or (
        engine.pending is not query and engine.pending != query
    ):
        raise CandidateError(
            f"同面牌验证要求引擎停在本次询问上（seed 未知，seq={query.seq}）："
            f"引擎 pending={None if engine.pending is None else engine.pending.seq}"
        )
    groups: list[SameFaceGroup] = []
    key = canonical_action_key(
        actions[0], view=query.view, revealed=query.revealed
    )
    reasons: list[str] = []
    card_ids = sorted(
        {
            card_id
            for action in actions
            for card_id in _action_card_ids(action)
        }
    )
    signatures = {
        card_id: _card_engine_signature(engine, card_id) for card_id in card_ids
    }
    # 只比较**各动作用到的角色牌签名**，不要求整组牌面都相同：丈八蛇矛的
    # {同面 A1 + 异面 B} 与 {同面 A2 + 异面 B} 是合法同语义来源对，B 本身可以
    # 与 A 不同面。主动作 / 转化来源的角色位置分开比较（不按物理牌号）。
    role_maps = {
        _action_role_signature(action, signatures) for action in actions
    }
    if len(role_maps) > 1:
        reasons.append("同面实体牌在所提交动作里的角色 / 引擎状态 / 标签 / 区域不同")

    transition_signatures: list[str] = []
    if not reasons:
        for action in actions:
            try:
                clone = _drive_one_action(engine, action)
            except Exception as error:  # noqa: BLE001 - 拒绝提交就是不等价的真实证据
                reasons.append(f"引擎拒绝其中一条提交：{type(error).__name__}: {error}")
                break
            transition_signatures.append(_transition_signature(clone))
    if not reasons and len(set(transition_signatures)) > 1:
        reasons.append("换一张同面实体牌后，下一问 / 终局与状态指纹不同")
    groups.append(
        SameFaceGroup(
            key=key,
            actions=tuple(actions),
            equivalent=not reasons,
            reason="；".join(reasons) if reasons else None,
        )
    )
    return SameFaceReport(groups=tuple(groups))


def same_face_equivalence_report(
    engine: Engine, query: Query, actions: Sequence[Action]
) -> SameFaceReport:
    """对外暴露的等价验证（测试与调用方查报告用；不修改引擎）。"""
    return _verify_same_face_against_engine(engine, query, actions)


# ---------------------------------------------------------------------------
# 老师映射
# ---------------------------------------------------------------------------


def _candidate_pool_binding_problem(
    pool: CandidatePool, query: Query
) -> str | None:
    """候选池是否确实绑定这一问（语义并集 / 排序 / 来源 / 计数 / 遮罩 / 代表动作）。"""
    raw_pools = (
        ("legal", tuple(query.legal_actions)),
        ("transform", tuple(getattr(query, "transform_actions", ()) or ())),
        ("designation", tuple(getattr(query, "designation_actions", ()) or ())),
    )
    raw_actions: list[Action] = []
    expected_source_sets: dict[str, set[str]] = {}
    try:
        for label, actions in raw_pools:
            for action in actions:
                key = canonical_action_key(
                    action,
                    view=query.view,
                    revealed=query.revealed,
                    context=_pool_context(pool.seed, query),
                )
                expected_source_sets.setdefault(key, set()).add(label)
                raw_actions.append(action)
    except CandidateError as error:
        return f"无法重建这一问的合法并集：{error}"
    if not expected_source_sets:
        return "这一问没有任何候选（legal / transform / designation 全空）"
    expected_keys = tuple(
        sorted(expected_source_sets, key=CandidatePool.sort_key)
    )
    expected_sources = {
        key: tuple(
            label for label in _ACTION_SOURCE_ORDER if label in labels
        )
        for key, labels in expected_source_sets.items()
    }
    if pool.keys != expected_keys:
        return (
            "候选池的语义并集 / 排序与当前询问不一致："
            f"expected={len(expected_keys)} keys, pool={len(pool.keys)} keys"
        )
    if (
        int(pool.legal_count) != len(query.legal_actions)
        or int(pool.transform_count)
        != len(tuple(getattr(query, "transform_actions", ()) or ()))
        or int(pool.designation_count)
        != len(tuple(getattr(query, "designation_actions", ()) or ()))
    ):
        return "候选池的三类计数与当前询问不一致"
    if len(pool.candidate_mask) != len(pool.candidates) or not all(
        pool.candidate_mask
    ):
        return "候选遮罩不完整（必须与候选同长且全为 true）"
    if pool.preactivation_skills != tuple(sorted(query.preactivations)):
        return "候选池的预发动技能清单与当前询问不一致"
    if pool.activate_skill_candidates != sum(
        1 for candidate in pool.candidates if isinstance(candidate.action, ActivateSkill)
    ):
        return "候选池的 ActivateSkill 骨架计数不一致"
    if any(not group.equivalent for group in pool.same_face_groups):
        return "候选池带着未通过真实引擎验证的同面组"
    for candidate in pool.candidates:
        if candidate.action not in raw_actions:
            return "候选代表动作不是当前询问原始候选池的成员"
        if (
            canonical_action_key(
                candidate.action,
                view=query.view,
                revealed=query.revealed,
                context=_pool_context(pool.seed, query),
            )
            != candidate.key
        ):
            return "候选代表动作与规范化键不一致"
        if candidate.sources != expected_sources.get(candidate.key):
            return "候选来源标签与当前询问的三类来源不一致"
        if candidate.normalized != json.loads(candidate.key):
            return "候选的规范化缓存与键不一致"
    return None


def resolve_teacher_action(
    pool: CandidatePool,
    query: Query,
    action: Action,
    *,
    engine: Engine | None = None,
) -> TeacherMapping:
    """老师动作 → 完整候选中的唯一索引。

    顺序是**先验证当前询问与原始动作合法性，再做语义映射**：

    1. 引擎必须停在这一问（``engine.pending`` 与 ``query`` 一致）；
    2. ``answers_seq`` 必须等于当前询问序号（陈旧应答立即拒绝）；
    3. 原始动作必须精确是这一问的候选池成员（``legal_actions`` / ``transform_actions`` /
       ``designation_actions`` 的原始对象；反转 ``virtual_sources`` 等非法形式不因语义相同
       而放行）；
    4. 只有转化技的复合 ``ActivateSkill`` 允许走引擎同源的
       :func:`sgs.skills.resolve_conversion_confirmation` 解析，解析结果仍须是内部转化池
       的原始成员；
    5. 最后才按规范化键映射到完整候选里的唯一一条。

    失败一律 :class:`TeacherMappingError`，绝不退回 v16。
    """
    if engine is None:
        raise TeacherMappingError(
            f"老师映射需要引擎来校验当前询问与原始动作合法性（seed={pool.seed} "
            f"seq={pool.seq} seat={pool.actor}）"
        )
    if engine.pending is None or (
        engine.pending is not query and engine.pending != query
    ):
        raise TeacherMappingError(
            f"老师映射的询问不是当前挂起询问（seed={pool.seed} seq={pool.seq} "
            f"seat={pool.actor}；引擎 pending="
            f"{None if engine.pending is None else engine.pending.seq}）："
            f"{query.kind} seq={query.seq} seat={query.actor}"
        )
    if (
        pool.query_kind != query.kind
        or int(pool.seq) != int(query.seq)
        or int(pool.actor) != int(query.actor)
    ):
        raise TeacherMappingError(
            f"候选池与询问不对应（pool={pool.query_kind}/{pool.seq}/{pool.actor}，"
            f"query={query.kind}/{query.seq}/{query.actor}）"
        )
    binding_problem = _candidate_pool_binding_problem(pool, query)
    if binding_problem is not None:
        raise TeacherMappingError(
            f"老师映射的候选池与当前询问不绑定（seed={pool.seed} seq={pool.seq} "
            f"seat={pool.actor}）：{binding_problem}"
        )
    if getattr(action, "answers_seq", None) != query.seq:
        raise TeacherMappingError(
            f"老师动作 answers_seq 陈旧 / 缺失（seed={pool.seed} seq={pool.seq} "
            f"seat={pool.actor}，实得 {getattr(action, 'answers_seq', None)!r}）："
            f"{action!r}"
        )

    legal_actions = (
        tuple(query.legal_actions)
        + tuple(getattr(query, "transform_actions", ()) or ())
        + tuple(getattr(query, "designation_actions", ()) or ())
    )
    if action in legal_actions:
        direct_key = canonical_action_key(
            action, view=query.view, revealed=query.revealed
        )
        if direct_key not in pool.keys:
            raise TeacherMappingError(
                f"老师原始动作合法但不在完整候选里（seed={pool.seed} seq={pool.seq} "
                f"seat={pool.actor}）：{direct_key}"
            )
        return TeacherMapping(
            index=pool.index_of_key(direct_key),
            key=direct_key,
            action=action,
            via="direct",
        )

    if isinstance(action, ActivateSkill):
        steps = (query.transform_preactivations or {}).get(action.skill_id)
        if steps:
            resolved = resolve_conversion_confirmation(
                engine.state,
                int(query.actor),
                action.skill_id,
                action.picks,
                action.choices,
                tuple(getattr(query, "transform_actions", ()) or ()),
                steps=steps,
            )
            if isinstance(resolved, str):
                raise TeacherMappingError(
                    f"老师转化确认解析失败（seed={pool.seed} seq={pool.seq} "
                    f"seat={pool.actor}）：{resolved}；action={action!r}"
                )
            if resolved not in tuple(getattr(query, "transform_actions", ()) or ()):
                raise TeacherMappingError(
                    f"老师转化确认解析出的动作不是内部转化池的原始成员（seed={pool.seed} "
                    f"seq={pool.seq} seat={pool.actor}）：{resolved!r}"
                )
            resolved_key = canonical_action_key(
                resolved, view=query.view, revealed=query.revealed
            )
            if resolved_key not in pool.keys:
                raise TeacherMappingError(
                    f"老师转化确认解析出的动作不在完整候选里（seed={pool.seed} "
                    f"seq={pool.seq} seat={pool.actor}）：{resolved_key}"
                )
            return TeacherMapping(
                index=pool.index_of_key(resolved_key),
                key=resolved_key,
                action=resolved,
                via="conversion",
            )

    raise TeacherMappingError(
        f"老师原始动作不在当前询问的合法候选池里（seed={pool.seed} seq={pool.seq} "
        f"seat={pool.actor} action={action!r}）"
    )

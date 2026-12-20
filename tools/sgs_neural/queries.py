"""完整候选、规范化键与老师动作映射（ai-neural-pilot 票 01 / spec §4.3）。

三条硬口径：

1. **候选 = 引擎这一问的完整并集**：``PLAY_PHASE`` 时
   ``legal_actions ∪ transform_actions ∪ designation_actions``；不读 v16 / 老师的短名单，
   预发动清单非空直接停机点名。
2. **基础规范化键是语义面**：忽略 ``answers_seq``、忽略物理 ``card_id``，卡面按
   （牌名 / 花色 / 点数 / 槽位 / 射程 / 颜色 / 虚拟来源牌面）表达；目标、附带指定保留
   次序；**来源牌面顺序按引擎**（顺序是语义，见 spec §4.3 的来源顺序裁定）。基础键相同
   的重复动作固定排序。
3. **候选身份先由公开信息决定，引擎只能否决合并**：在当前三个合法候选池上，按 2 维
   公开材料先后签名（每个实体材料之前的不同牌面实体数；单实体主牌复用槽 0，双来源虚拟
   牌按来源顺序占两个槽）先分成公开身份组。公开组数 = 模型可见候选数；这个数量不读取
   引擎、后继、老师或终局。只有公开身份相同的多物理动作组才交给真实引擎验证；严格口径
   要求“换一张同面实体牌结果完全相同”，签收的 ``semantic-v1``（单张实体主牌）与
   ``semantic-v2``（另加恰好两张有序实体来源的虚拟牌）只在自身受限范围内比较。验证否定
   时把公开组原样写进报告并抛 :class:`SameFaceConflictError`，**不会**把组拆成额外候选；
   公开签名不同的动作在调用引擎前就是不同候选。

老师映射（:func:`resolve_teacher_action`）：

- 已在本池 → 直接取；
- 转化技的 ``ActivateSkill`` → 调引擎同源的
  :func:`sgs.skills.resolve_conversion_confirmation` 解析回普通使用 / 打出，再查唯一候选；
- 借刀附带指定 → 用 ``targets`` + ``designations`` 直接匹配；
- 不在池里 / 转换失败 / 键不唯一 → :class:`TeacherMappingError`，**绝不退回 v16**。
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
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
    "PublicCandidateGroup",
    "SameFaceConflictError",
    "SameFaceGroup",
    "SameFaceReport",
    "SAME_FACE_POLICY_SEMANTIC_V1",
    "SAME_FACE_POLICY_SEMANTIC_V2",
    "SAME_FACE_POLICY_STRICT",
    "SAME_FACE_POLICY_VERSIONS",
    "TeacherMapping",
    "validate_same_face_policy",
    "TeacherMappingError",
    "build_candidate_pool",
    "canonical_action_key",
    "candidate_identity_key",
    "material_before_counts",
    "material_signature_for_action",
    "public_candidate_groups",
    "public_candidates",
    "ensure_no_play_phase_preactivations",
    "normalize_action",
    "resolve_teacher_action",
    "same_face_equivalence_report",
    "visible_card_resolver",
]

_ACTION_SOURCE_ORDER: tuple[str, ...] = ("legal", "transform", "designation")
"""同一语义候选的来源标签次序（去重时按这一序合并）。"""

SAME_FACE_POLICY_STRICT = "strict"
"""默认同面校验：公开身份相同的组换一张实体牌后，下一问 / 终局 / 状态指纹必须完全相同。"""

SAME_FACE_POLICY_SEMANTIC_V1 = "semantic-v1"
"""研究侧受限抽象版本（票 03 第一轮签收修订）：

只对“无虚拟来源、无多牌组合、无特殊状态差异”的单张主牌同面组放宽为
“仅自身手牌排列不同”；仍要求其它合法可见内容（含公开历史的实际规范化内容）、
规范化候选、模型状态/动作特征完全相同（含 2 维公开材料先后特征）。该模式不宣称普遍
策略等价或固定随机轨迹等价；采集阶段仍原样提交 v16 实际动作，仅模型 / 参照动作空间
使用最小 card_id 代表牌。
"""

SAME_FACE_POLICY_SEMANTIC_V2 = "semantic-v2"
"""票 03 第二轮签收的受限抽象版本：

在 v1 的单张实体主牌规则之外，只再接纳 **恰好两张有序、互不重复的实体来源**组成的
虚拟牌（``UseCard`` / ``PlayCard``，无额外牌载荷）。按动作角色形状判断，不按装备名或
牌名特判；``Reforge``、单来源虚拟牌、三张及以上来源仍走严格校验。角色签名、来源顺序、
真实引擎逐支验证、下一问 / 终局比较、模型特征（含 2 维公开材料特征）与候选重复次数
检查原样保留；引擎验证只在公开身份相同的组内进行。
"""

SAME_FACE_POLICY_VERSIONS: tuple[str, ...] = (
    SAME_FACE_POLICY_STRICT,
    SAME_FACE_POLICY_SEMANTIC_V1,
    SAME_FACE_POLICY_SEMANTIC_V2,
)
"""已登记的同面策略版本；未知版本 fail-closed。"""


def validate_same_face_policy(policy: str) -> str:
    if policy not in SAME_FACE_POLICY_VERSIONS:
        raise CandidateError(
            f"未知 same_face_policy：{policy!r}；允许 {SAME_FACE_POLICY_VERSIONS}"
        )
    return policy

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
    policy: str = SAME_FACE_POLICY_STRICT
    semantic_only: bool = False
    strict_equivalent: bool | None = None
    representative_card_id: int | None = None
    card_signatures: Mapping[str, Any] = field(default_factory=dict)
    role_signatures: tuple[Any, ...] = field(default_factory=tuple)
    transition_signatures: tuple[str, ...] = field(default_factory=tuple)
    transition_details: tuple[Mapping[str, Any], ...] = field(default_factory=tuple)
    differences: tuple[Mapping[str, Any], ...] = field(default_factory=tuple)
    representative_role_ids: tuple[int, ...] = ()
    material_signature: tuple[int, int] = ()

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
    policy: str = SAME_FACE_POLICY_STRICT

    @property
    def equivalent(self) -> bool:
        return all(group.equivalent for group in self.groups)


@dataclass(frozen=True)
class Candidate:
    """一条公开候选：公开身份 + 可提交代表 + 来源池标签 + 规范化动作。"""

    key: str
    action: Action
    sources: tuple[str, ...]
    normalized: dict[str, Any]
    material_signature: tuple[int, int] = (0, 0)


@dataclass(frozen=True)
class PublicCandidateGroup:
    """由当前合法可见材料关系先验分出的公开候选组（引擎不能增删组）。"""

    identity: str
    base_key: str
    material_signature: tuple[int, int]
    actions: tuple[Action, ...]
    sources: tuple[str, ...]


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
    same_face_policy: str = SAME_FACE_POLICY_STRICT

    @property
    def keys(self) -> tuple[str, ...]:
        """公开候选身份（基础动作 + 公开材料签名），不是基础动作键。"""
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
    def sort_key(key: str) -> tuple[int, str, int, int]:
        """候选身份的固定语义序：构造子族、基础规范化动作、公开材料签名。"""
        try:
            payload = json.loads(key)
        except (TypeError, ValueError) as error:  # pragma: no cover - 键由本模块生成
            raise CandidateError(f"候选键不是 canonical JSON：{key!r}") from error
        if (
            isinstance(payload, Mapping)
            and isinstance(payload.get("action"), Mapping)
            and "material_before" in payload
        ):
            action = payload["action"]
            signature = payload["material_before"]
            if (
                not isinstance(signature, list)
                or len(signature) != 2
                or any(
                    isinstance(value, bool)
                    or not isinstance(value, int)
                    or value < 0
                    for value in signature
                )
            ):
                raise CandidateError(f"候选公开材料签名非法：{signature!r}")
        else:
            action = payload
            signature = [0, 0]
        kind = action.get("kind")
        if not isinstance(kind, str):
            raise CandidateError(f"候选键缺少 kind：{key!r}")
        rank = _KIND_ORDER.get(kind)
        if rank is None:
            raise CandidateError(f"未登记的候选构造子：{kind!r}")
        return (rank, _canonical_json(action), int(signature[0]), int(signature[1]))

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
# 公开候选身份（2 维材料先后）
# ---------------------------------------------------------------------------

def _material_slot_ids(action: Action) -> tuple[int, ...]:
    """动作的实体材料槽（最多两个）；无槽返回空元组。

    双来源虚拟牌按引擎顺序取两个来源；单来源 / 单实体主牌取一个材料。三张及以上来源
    保留既有“不放宽”边界，这里不给 2 维公开签名。其它无主牌的复合动作也返回空元组。
    """
    card = getattr(action, "card", None)
    if not isinstance(card, CardRef):
        return ()
    sources = tuple(int(source) for source in card.virtual_sources)
    if sources:
        if len(sources) in (1, 2):
            return sources
        return ()
    if not card.is_virtual:
        return (int(card.card_id),)
    return ()


def material_before_counts(query: Query) -> dict[int, int]:
    """当前合法可见材料对中，每个实体材料之前的**不同牌面实体**数量。

    只读取当前询问的三类合法候选及可见牌面；同面材料之间不计，同一对物理材料跨目标
    重复只计一次。按物理引用内部关联，但结果只有整数，不含 card_id 本身。
    """
    resolver = visible_card_resolver(query.view, query.revealed)
    actions = (
        tuple(query.legal_actions)
        + tuple(getattr(query, "transform_actions", ()) or ())
        + tuple(getattr(query, "designation_actions", ()) or ())
    )
    pairs: list[tuple[int, int]] = []
    faces: dict[int, dict[str, Any]] = {}
    for action in actions:
        card = getattr(action, "card", None)
        if not isinstance(card, CardRef):
            continue
        sources = tuple(int(source) for source in card.virtual_sources)
        if len(sources) != 2:
            continue
        for source in sources:
            if source not in faces:
                visible = resolver.get(source)
                if visible is None:
                    raise CandidateError(
                        f"材料来源 id={source} 不在本问可见牌面里，拒绝计算公开材料顺序"
                    )
                faces[source] = _card_face(visible)
        pairs.append(sources)
    before: dict[int, set[int]] = {}
    for left, right in pairs:
        if faces[left] != faces[right]:
            before.setdefault(right, set()).add(left)
    return {source: len(before.get(source, ())) for source in faces}


def material_signature_for_action(
    action: Action, counts: Mapping[int, int]
) -> tuple[int, int]:
    """动作两个材料槽的公共签名（原始计数；模型特征另行归一化）。"""
    slots = _material_slot_ids(action)
    if not slots:
        return (0, 0)
    first = int(counts.get(slots[0], 0))
    second = int(counts.get(slots[1], 0)) if len(slots) > 1 else 0
    return (first, second)


def candidate_identity_key(
    base_key: str, material_signature: Sequence[int]
) -> str:
    """基础动作键 + 2 维公开材料签名 → 唯一候选身份。"""
    try:
        base = json.loads(base_key)
    except (TypeError, ValueError) as error:  # pragma: no cover - 键由本模块生成
        raise CandidateError(f"候选基础动作键不是 canonical JSON：{base_key!r}") from error
    if not isinstance(base, Mapping):
        raise CandidateError(f"候选基础动作键必须是对象：{base_key!r}")
    if len(material_signature) != 2:
        raise CandidateError(
            f"公开材料签名必须是 2 个数：{tuple(material_signature)!r}"
        )
    values = tuple(int(value) for value in material_signature)
    if any(value < 0 for value in values):
        raise CandidateError(f"公开材料签名必须非负：{values!r}")
    return _canonical_json(
        {"action": base, "material_before": [values[0], values[1]]}
    )


def public_candidate_groups(
    query: Query, *, seed: int | None = None
) -> tuple[PublicCandidateGroup, ...]:
    """只由当前合法可见动作材料关系决定的公开候选组；不接收引擎。"""
    counts = material_before_counts(query)
    context = _pool_context(seed, query) if seed is not None else None
    pools = (
        ("legal", tuple(query.legal_actions)),
        ("transform", tuple(getattr(query, "transform_actions", ()) or ())),
        ("designation", tuple(getattr(query, "designation_actions", ()) or ())),
    )
    grouped: dict[str, dict[str, Any]] = {}
    for label, actions in pools:
        for action in actions:
            base_key = canonical_action_key(
                action, view=query.view, revealed=query.revealed, context=context
            )
            signature = material_signature_for_action(action, counts)
            identity = candidate_identity_key(base_key, signature)
            entry = grouped.setdefault(
                identity,
                {
                    "base_key": base_key,
                    "material_signature": signature,
                    "actions": [],
                    "sources": set(),
                },
            )
            if not any(action == existing for existing in entry["actions"]):
                entry["actions"].append(action)
            entry["sources"].add(label)
    groups: list[PublicCandidateGroup] = []
    for identity in sorted(grouped, key=CandidatePool.sort_key):
        entry = grouped[identity]
        sources = tuple(
            label for label in _ACTION_SOURCE_ORDER if label in entry["sources"]
        )
        groups.append(
            PublicCandidateGroup(
                identity=identity,
                base_key=entry["base_key"],
                material_signature=entry["material_signature"],
                actions=tuple(entry["actions"]),
                sources=sources,
            )
        )
    return tuple(groups)


def public_candidates(
    query: Query,
) -> tuple[PublicCandidateGroup, ...]:
    """公开候选构造：只收当前可见询问，不接收引擎 / 老师 / 终局 / seed。"""
    return public_candidate_groups(query)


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
    same_face_policy: str = SAME_FACE_POLICY_STRICT,
) -> CandidatePool:
    """构建 ``PLAY_PHASE`` 的完整候选池（fail-closed）。

    先用 :func:`public_candidates` 由当前可见材料关系确定公开候选组数和顺序；``engine``
    只在公开身份相同的多物理动作组上验证等价。验证只能否决（抛
    :class:`SameFaceConflictError`），不能增加 / 拆出候选；没有引擎时发现此类组抛
    :class:`CandidateError`，**不**静默按牌面合并。

    ``same_face_policy`` 默认 ``strict``（原签收口径）；``semantic-v1`` 只放宽单张实体
    主牌同面组，``semantic-v2`` 另接纳恰好两张有序、互不重复实体来源的虚拟牌。模型动作
    面用固定角色向量代表动作；采集提交老师原始动作的路径不在这里替换。
    """
    _validate_seed(seed)
    same_face_policy = validate_same_face_policy(same_face_policy)
    context = _pool_context(seed, query)
    players = len(query.view.players)
    _validate_learning_seat(learning_seat, players)
    if query.kind != "PLAY_PHASE":
        raise CandidateError(
            f"{context.text()}：完整候选只对 PLAY_PHASE 定义，实得 {query.kind}"
        )
    ensure_no_play_phase_preactivations(query, seed=seed)

    public_groups = public_candidate_groups(query, seed=seed)
    if not public_groups:
        raise CandidateError(f"{context.text()}：这一问没有任何候选（legal / transform / designation 全空）")

    verified_groups: list[SameFaceGroup] = []
    merged_same_face = 0
    candidates: list[Candidate] = []
    for group in public_groups:
        distinct = list(group.actions)
        if len(distinct) > 1:
            if engine is None:
                raise CandidateError(
                    f"{context.text()}：候选 {group.base_key} 有 {len(distinct)} 条公开身份"
                    "相同的实体牌，但没有引擎可用于等价验证（不静默合并）"
                )
            report = _verify_same_face_against_engine(
                engine, query, distinct, policy=same_face_policy
            )
            if not report.equivalent:
                conflict = next(
                    group_info for group_info in report.groups if not group_info.equivalent
                )
                detail = _conflict_detail_text(conflict)
                raise SameFaceConflictError(
                    f"{context.text()}：同面实体牌在真实引擎上不等价"
                    f"（policy={same_face_policy}；{conflict.reason}）：{group.base_key}"
                    f"；公开材料签名={list(group.material_signature)}"
                    + (f"；{detail}" if detail else "")
                    + "；已保留全部物理候选并停止",
                    report=report,
                )
            merged_same_face += len(distinct) - 1
            for group_info in report.groups:
                verified_groups.append(
                    replace(group_info, material_signature=group.material_signature)
                )
            representative = _representative_action(distinct, same_face_policy)
        else:
            representative = distinct[0]
        candidates.append(
            Candidate(
                key=group.identity,
                action=representative,
                sources=group.sources,
                normalized=json.loads(group.base_key),
                material_signature=group.material_signature,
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
        same_face_policy=same_face_policy,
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


def _action_role_ids(action: Action) -> tuple[int, ...]:
    """动作的物理牌角色向量（顺序与 :func:`_action_role_signature` 相同）。

    实体主牌 → 有序虚拟来源牌 → 额外 ``cards``。这是 v2 代表动作与报告审计的唯一
    角色顺序；不排序来源、不按牌号大小重排角色。
    """
    role_ids: list[int] = []
    card = getattr(action, "card", None)
    if isinstance(card, CardRef):
        if not card.is_virtual:
            role_ids.append(int(card.card_id))
        role_ids.extend(int(source) for source in card.virtual_sources)
    cards = getattr(action, "cards", ())
    if isinstance(cards, tuple):
        for item in cards:
            if isinstance(item, CardRef) and not item.is_virtual:
                role_ids.append(int(item.card_id))
    return tuple(role_ids)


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
    """兼容旧诊断脚本的视图指纹；生产等价路径已改用完整快照可见面。"""
    from .snapshot import _jsonable_public

    resolver = visible_card_resolver(view)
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
            "public_history": [
                _jsonable_public(event, resolver) for event in view.public_history
            ],
            "self_card_use_counts": [
                [key, count] for key, count in view.self_card_use_counts
            ],
        }
    )


def _full_view_body(query: Query) -> dict[str, Any]:
    """可见询问的完整规范化视图（含公开历史的实际内容，不用长度代替内容）。"""
    from .snapshot import _view_body

    return _view_body(query)


def _preactivations_public(query: Query) -> Any:
    from .snapshot import _preactivations_body

    return _preactivations_body(getattr(query, "preactivations", {}) or {})


def _query_semantic_signature(query: Query) -> str:
    """下一问的公开语义指纹（用于同面牌换牌后的结果比较）。

    ``view`` 直接使用快照的完整可见面（含公开历史实际规范化内容）；不再只比历史长度。
    """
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
            "view": _full_view_body(query),
            "actions": action_keys,
            "preactivations": _preactivations_public(query),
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


def _semantic_view_body(body: Mapping[str, Any]) -> dict[str, Any]:
    """semantic-v1 / v2 的可见面比较：仅把 ``self_hand`` 按规范化牌面排序。

    其余字段（含公开历史实际内容、装备/判定顺序、公开计数、revealed 等）逐字段比较；
    因此只有自身手牌排列可以不同。
    """
    out = dict(body)
    hand = list(body.get("self_hand", ()) or ())
    out["self_hand"] = sorted(hand, key=_canonical_json)
    return out


def _semantic_candidate_keys(
    query: Query,
) -> tuple[list[str], dict[str, list[str]]]:
    """下一问的基础语义候选：并集去重 + 三类来源各自的重复键（旧报告面）。

    这里保留基础规范化键（不含 2 维公开材料签名），以保持独立引擎验证报告与旧
    回归的路径契约；模型动作面另由 :func:`_semantic_model_detail` 按公开身份
    （基础键 + 2 维签名）计算，公开表差异仍会由模型特征摘要发现。
    """
    pools = (
        ("legal", tuple(query.legal_actions)),
        ("transform", tuple(getattr(query, "transform_actions", ()) or ())),
        ("designation", tuple(getattr(query, "designation_actions", ()) or ())),
    )
    per_source: dict[str, list[str]] = {}
    all_keys: set[str] = set()
    for label, actions in pools:
        keys = sorted(
            [
                canonical_action_key(
                    action, view=query.view, revealed=query.revealed
                )
                for action in actions
            ],
            key=CandidatePool.sort_key,
        )
        per_source[label] = keys
        all_keys.update(keys)
    return sorted(all_keys, key=CandidatePool.sort_key), per_source


def _feature_digest(payload: Any) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _semantic_model_detail(
    query: Query,
) -> Mapping[str, Any] | None:
    """下一问的模型输入摘要；只有 PLAY_PHASE 才有模型决策动作面。

    候选行 / 顺序按公开身份（基础动作 + 2 维公开材料签名），与真正的候选池和
    模型输入一致；基础键报告面仍由 :func:`_semantic_candidate_keys` 提供。
    """
    if query.kind != "PLAY_PHASE":
        return None
    from .features import encode_action_features, encode_state_features
    from .snapshot import SNAPSHOT_SCHEMA_VERSION

    state = encode_state_features(
        {
            "header": {"schema_version": SNAPSHOT_SCHEMA_VERSION},
            "body": {
                "query_kind": "PLAY_PHASE",
                "view": _full_view_body(query),
            },
        }
    )
    groups = public_candidate_groups(query)
    action_features = [
        encode_action_features(
            json.loads(group.base_key),
            material_signature=group.material_signature,
        )
        for group in groups
    ]
    return {
        "state_features_sha256": _feature_digest(list(state)),
        "action_features_sha256": _feature_digest(
            [list(item) for item in action_features]
        ),
        "candidate_count": len(groups),
    }


def _semantic_next_detail(engine: Engine) -> dict[str, Any]:
    """semantic-v1 / v2 评审的下一询问 / 终局面（公开面 + 候选 + 模型特征摘要）。"""
    if engine.pending is not None:
        query = engine.pending
        candidate_keys, per_source = _semantic_candidate_keys(query)
        return {
            "state": "pending",
            "query": {
                "kind": query.kind,
                "actor": int(query.actor),
                "seq": int(query.seq),
                "view": _semantic_view_body(_full_view_body(query)),
                "preactivations": _preactivations_public(query),
                "candidate_keys": candidate_keys,
                "source_candidate_keys": per_source,
                "model": _semantic_model_detail(query),
            },
        }
    if engine.finished:
        outcome = engine.pending_outcome
        return {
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
    return {"state": "idle"}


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


def _json_differences(left: Any, right: Any, path: str = "") -> list[dict[str, Any]]:
    """递归列出两个 JSON 值之间的叶级差异（诊断用，不参与等价判定）。"""
    if type(left) is not type(right):
        return [{"path": path or "<root>", "left": left, "right": right}]
    if isinstance(left, dict):
        out: list[dict[str, Any]] = []
        for key in sorted(set(left) | set(right)):
            child = f"{path}.{key}" if path else str(key)
            if key not in left:
                out.append({"path": child, "left": "<missing>", "right": right[key]})
            elif key not in right:
                out.append({"path": child, "left": left[key], "right": "<missing>"})
            else:
                out.extend(_json_differences(left[key], right[key], child))
        return out
    if isinstance(left, list):
        if len(left) != len(right):
            return [{"path": path or "<root>", "left": left, "right": right}]
        out = []
        for index, (a, b) in enumerate(zip(left, right, strict=True)):
            out.extend(_json_differences(a, b, f"{path}[{index}]"))
        return out
    if left != right:
        return [{"path": path or "<root>", "left": left, "right": right}]
    return []


def _transition_detail(engine: Engine) -> dict[str, Any]:
    """下一询问 / 终局的可分解诊断面（比单串指纹多保留字段路径）。"""
    if engine.pending is not None:
        query = engine.pending
        semantic = json.loads(_query_semantic_signature(query))
        return {
            "state": "pending",
            "query": {
                "kind": query.kind,
                "actor": int(query.actor),
                "seq": int(query.seq),
                "view": _full_view_body(query),
                "preactivations": _preactivations_public(query),
            },
            "actions": semantic["actions"],
        }
    if engine.finished:
        outcome = engine.pending_outcome
        return {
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
    return {"state": "idle"}


def _conflict_detail_text(group: SameFaceGroup) -> str:
    parts: list[str] = []
    if group.card_ids:
        parts.append("牌id=" + ",".join(str(card_id) for card_id in group.card_ids))
    paths: list[str] = []
    for item in group.differences:
        path = str(item.get("path", ""))
        if path and path not in paths:
            paths.append(path)
    if paths:
        shown = paths[:24]
        suffix = f" ...共{len(paths)}项" if len(paths) > len(shown) else ""
        parts.append("差异字段=" + ",".join(shown) + suffix)
    elif group.reason and ("角色 / 引擎状态 / 标签 / 区域" in group.reason):
        parts.append("差异字段=card_signatures")
    return "；".join(parts)


def _semantic_scope_action(
    action: Action,
    *,
    policy: str = SAME_FACE_POLICY_SEMANTIC_V1,
) -> bool:
    """该动作是否进入指定语义版本的受限放宽形状。

    - ``semantic-v1``：无虚拟来源 / 无多牌 / 无额外物理牌载荷的单张实体主牌；
    - ``semantic-v2``：在 v1 形状之外，只接受恰好两张有序、互不重复、非负（实体）来源
      的虚拟牌；来源牌面顺序与角色由规范化键 / 角色向量继续检查；
    - ``Reforge``、单来源 / 三张及以上来源、其它构造子与额外 ``cards`` 载荷一律不在此处
      放宽（调用方会走严格校验）。

    v2 的结构扩展不是按装备名 / 牌名判断；谁是两张来源的虚拟牌由动作形状回答。
    """
    if not isinstance(action, (UseCard, PlayCard)):
        return False
    card = getattr(action, "card", None)
    if not isinstance(card, CardRef):
        return False
    if getattr(action, "cards", ()):
        return False
    if policy == SAME_FACE_POLICY_SEMANTIC_V1:
        if card.is_virtual or card.virtual_sources:
            return False
        return len(_action_card_ids(action)) == 1
    if policy == SAME_FACE_POLICY_SEMANTIC_V2:
        if not card.is_virtual and not card.virtual_sources:
            return len(_action_card_ids(action)) == 1
        if not card.is_virtual:
            return False
        sources = tuple(int(source) for source in card.virtual_sources)
        if len(sources) != 2 or len(set(sources)) != 2:
            return False
        if any(source < 0 for source in sources):
            return False
        return len(_action_card_ids(action)) == 2
    return False


def _semantic_representative_key(action: Action) -> tuple[Any, ...]:
    """固定代表牌的稳定键：按主牌 / 来源 / 额外牌的角色顺序取物理牌号。"""
    card = getattr(action, "card", None)
    main = (
        (int(card.card_id),)
        if isinstance(card, CardRef) and not card.is_virtual
        else ()
    )
    sources = (
        tuple(int(source) for source in card.virtual_sources)
        if isinstance(card, CardRef)
        else ()
    )
    extra = tuple(
        int(item.card_id)
        for item in getattr(action, "cards", ())
        if isinstance(item, CardRef) and not item.is_virtual
    )
    return (main, sources, extra)


def _representative_action(
    actions: Sequence[Action], policy: str
) -> Action:
    validate_same_face_policy(policy)
    if policy == SAME_FACE_POLICY_STRICT:
        return actions[0]
    return min(actions, key=_semantic_representative_key)


def _representative_card_id(actions: Sequence[Action], policy: str) -> int | None:
    action = _representative_action(actions, policy)
    card_ids = _action_card_ids(action)
    return min(card_ids) if card_ids else None


def _representative_role_ids(
    actions: Sequence[Action], policy: str
) -> tuple[int, ...]:
    """固定代表动作的完整角色牌号向量（主牌 / 来源 / 额外牌的顺序）。"""
    return _action_role_ids(_representative_action(actions, policy))


def _verify_same_face_strict(
    engine: Engine,
    query: Query,
    actions: Sequence[Action],
    *,
    policy: str = SAME_FACE_POLICY_STRICT,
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
    raw_signatures = {
        card_id: _card_engine_signature(engine, card_id) for card_id in card_ids
    }
    parsed_signatures = {
        str(card_id): json.loads(raw_signatures[card_id])
        for card_id in card_ids
    }
    # 只比较**各动作用到的角色牌签名**，不要求整组牌面都相同：丈八蛇矛的
    # {同面 A1 + 异面 B} 与 {同面 A2 + 异面 B} 是合法同语义来源对，B 本身可以
    # 与 A 不同面。主动作 / 转化来源的角色位置分开比较（不按物理牌号）。
    role_maps = tuple(
        _action_role_signature(action, raw_signatures) for action in actions
    )
    role_signatures = role_maps
    if len(set(role_maps)) > 1:
        reasons.append("同面实体牌在所提交动作里的角色 / 引擎状态 / 标签 / 区域不同")
    transition_signatures: list[str] = []
    transition_details: list[Mapping[str, Any]] = []
    if not reasons:
        for action in actions:
            try:
                clone = _drive_one_action(engine, action)
            except Exception as error:  # noqa: BLE001 - 拒绝提交就是不等价的真实证据
                reasons.append(f"引擎拒绝其中一条提交：{type(error).__name__}: {error}")
                break
            transition_signatures.append(_transition_signature(clone))
            transition_details.append(_transition_detail(clone))
    if not reasons and len(set(transition_signatures)) > 1:
        reasons.append("换一张同面实体牌后，下一问 / 终局与状态指纹不同")
    differences: list[Mapping[str, Any]] = []
    if reasons:
        if len(set(role_maps)) > 1:
            for card_id in card_ids[1:]:
                differences.extend(
                    _json_differences(
                        parsed_signatures[str(card_ids[0])],
                        parsed_signatures[str(card_id)],
                        f"card_signatures[{card_id}]",
                    )
                )
        if len(set(transition_signatures)) > 1:
            for index in range(1, len(transition_signatures)):
                if transition_signatures[0] != transition_signatures[index]:
                    differences.extend(
                        _json_differences(
                            transition_details[0],
                            transition_details[index],
                            "",
                        )
                    )
                    break
    groups.append(
        SameFaceGroup(
            key=key,
            actions=tuple(actions),
            equivalent=not reasons,
            reason="；".join(reasons) if reasons else None,
            policy=policy,
            semantic_only=False,
            strict_equivalent=not reasons,
            representative_card_id=_representative_card_id(actions, policy),
            representative_role_ids=_representative_role_ids(actions, policy),
            card_signatures=parsed_signatures if reasons else {},
            role_signatures=role_signatures if reasons else (),
            transition_signatures=tuple(transition_signatures) if reasons else (),
            transition_details=tuple(transition_details) if reasons else (),
            differences=tuple(differences) if reasons else (),
        )
    )
    return SameFaceReport(groups=tuple(groups), policy=policy)


def _verify_same_face_semantic(
    engine: Engine,
    query: Query,
    actions: Sequence[Action],
    *,
    policy: str = SAME_FACE_POLICY_SEMANTIC_V1,
) -> SameFaceReport:
    """semantic-v1 / v2：只允许下一询问的自身手牌排列不同；其它可见面 / 候选 / 模型特征须全同。"""
    if engine.pending is None or (
        engine.pending is not query and engine.pending != query
    ):
        raise CandidateError(
            f"同面牌语义验证要求引擎停在本次询问上（seq={query.seq}）："
            f"引擎 pending={None if engine.pending is None else engine.pending.seq}"
        )
    key = canonical_action_key(
        actions[0], view=query.view, revealed=query.revealed
    )
    card_ids = sorted(
        {
            card_id
            for action in actions
            for card_id in _action_card_ids(action)
        }
    )
    raw_signatures = {
        card_id: _card_engine_signature(engine, card_id) for card_id in card_ids
    }
    parsed_signatures = {
        str(card_id): json.loads(raw_signatures[card_id])
        for card_id in card_ids
    }
    role_maps = tuple(
        _action_role_signature(action, raw_signatures) for action in actions
    )
    reasons: list[str] = []
    if len(set(role_maps)) > 1:
        reasons.append("同面实体牌在动作角色 / 引擎状态 / 标签 / 区域上不同")
    transition_signatures: list[str] = []
    transition_details: list[Mapping[str, Any]] = []
    strict_transition_signatures: list[str] = []
    if not reasons:
        for action in actions:
            try:
                clone = _drive_one_action(engine, action)
            except Exception as error:  # noqa: BLE001
                reasons.append(f"引擎拒绝其中一条提交：{type(error).__name__}: {error}")
                break
            try:
                detail = _semantic_next_detail(clone)
            except Exception as error:  # noqa: BLE001 - 特征/规范化不可比就不合并
                reasons.append(
                    f"下一询问的可见内容 / 候选 / 模型特征无法规范化："
                    f"{type(error).__name__}: {error}"
                )
                break
            transition_signatures.append(_canonical_json(detail))
            transition_details.append(detail)
            strict_transition_signatures.append(_transition_signature(clone))
    if not reasons and len(set(transition_signatures)) > 1:
        reasons.append(
            f"{policy}：换一张同面实体牌后，除自身手牌排列外的可见内容 / "
            "规范化候选 / 模型特征不同"
        )
    differences: list[Mapping[str, Any]] = []
    if reasons:
        if len(set(role_maps)) > 1:
            for card_id in card_ids[1:]:
                differences.extend(
                    _json_differences(
                        parsed_signatures[str(card_ids[0])],
                        parsed_signatures[str(card_id)],
                        f"card_signatures[{card_id}]",
                    )
                )
        if len(set(transition_signatures)) > 1:
            for index in range(1, len(transition_signatures)):
                if transition_signatures[0] != transition_signatures[index]:
                    differences.extend(
                        _json_differences(
                            transition_details[0],
                            transition_details[index],
                            "",
                        )
                    )
                    break
    strict_equivalent = (
        not reasons and len(set(strict_transition_signatures)) == 1
    )
    if not reasons:
        reason = (
            f"{policy}：下一询问仅自身手牌排列不同，其它可见内容 / 规范化候选 / "
            "模型特征一致"
            + ("（该组也满足 strict）" if strict_equivalent else "")
        )
    else:
        reason = "；".join(reasons)
    groups = [
        SameFaceGroup(
            key=key,
            actions=tuple(actions),
            equivalent=not reasons,
            reason=reason,
            policy=policy,
            semantic_only=not reasons and not strict_equivalent,
            strict_equivalent=strict_equivalent,
            representative_card_id=_representative_card_id(actions, policy),
            representative_role_ids=_representative_role_ids(actions, policy),
            card_signatures=parsed_signatures if reasons else {},
            role_signatures=role_maps if reasons else (),
            transition_signatures=tuple(transition_signatures) if reasons else (),
            transition_details=tuple(transition_details) if reasons else (),
            differences=tuple(differences) if reasons else (),
        )
    ]
    return SameFaceReport(groups=tuple(groups), policy=policy)


def _verify_same_face_against_engine(
    engine: Engine,
    query: Query,
    actions: Sequence[Action],
    *,
    policy: str = SAME_FACE_POLICY_STRICT,
) -> SameFaceReport:
    policy = validate_same_face_policy(policy)
    if policy in (
        SAME_FACE_POLICY_SEMANTIC_V1,
        SAME_FACE_POLICY_SEMANTIC_V2,
    ) and all(
        _semantic_scope_action(action, policy=policy) for action in actions
    ):
        return _verify_same_face_semantic(engine, query, actions, policy=policy)
    # 默认严格模式；semantic-v1 / v2 都只对各自签署范围内的组放宽。Reforge、
    # 来源数不合规 / 多牌 / 标签等仍走原来的严格验证，不放宽。
    return _verify_same_face_strict(engine, query, actions, policy=policy)


def same_face_equivalence_report(
    engine: Engine,
    query: Query,
    actions: Sequence[Action],
    *,
    policy: str = SAME_FACE_POLICY_STRICT,
) -> SameFaceReport:
    """公开组内同面等价的引擎验证（测试 / 调用方查报告用；不修改引擎，也不增删公开组）。"""
    return _verify_same_face_against_engine(
        engine, query, actions, policy=validate_same_face_policy(policy)
    )


# ---------------------------------------------------------------------------
# 老师映射
# ---------------------------------------------------------------------------


def _candidate_pool_binding_problem(
    pool: CandidatePool, query: Query
) -> str | None:
    """候选池是否确实绑定这一问（公开分组 / 排序 / 来源 / 计数 / 代表动作）。"""
    try:
        groups = public_candidate_groups(query, seed=pool.seed)
    except CandidateError as error:
        return f"无法重建这一问的公开候选并集：{error}"
    if not groups:
        return "这一问没有任何候选（legal / transform / designation 全空）"
    expected_keys = tuple(group.identity for group in groups)
    if pool.keys != expected_keys:
        return (
            "候选池的公开身份并集 / 排序与当前询问不一致："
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
    if pool.same_face_policy not in SAME_FACE_POLICY_VERSIONS:
        return f"候选池同面策略未登记：{pool.same_face_policy!r}"
    if (
        isinstance(pool.merged_same_face, bool)
        or not isinstance(pool.merged_same_face, int)
        or pool.merged_same_face < 0
    ):
        return f"候选重复次数非法：{pool.merged_same_face!r}"

    expected_groups = {
        group.identity: group for group in groups if len(group.actions) > 1
    }
    expected_merged = sum(
        len(group.actions) - 1 for group in expected_groups.values()
    )
    if int(pool.merged_same_face) != expected_merged:
        return (
            "候选重复次数与公开组不符："
            f"pool={pool.merged_same_face} expected={expected_merged}"
        )
    if len(pool.same_face_groups) != len(expected_groups):
        return (
            "同面组数量与公开组不符："
            f"pool={len(pool.same_face_groups)} expected={len(expected_groups)}"
        )
    seen_group_ids: set[str] = set()
    for group in pool.same_face_groups:
        try:
            identity = candidate_identity_key(group.key, group.material_signature)
        except CandidateError as error:
            return f"同面组的公开材料签名非法：{error}"
        if identity in seen_group_ids:
            return f"同面组公开身份重复：{identity}"
        seen_group_ids.add(identity)
        expected = expected_groups.get(identity)
        if expected is None:
            return f"同面组不在公开分组里：{identity}"
        if tuple(group.actions) != expected.actions:
            return (
                f"同面组动作与公开分组不一致：{identity} "
                f"pool={len(group.actions)} expected={len(expected.actions)}"
            )
        if not group.equivalent:
            return f"候选池带着未通过真实引擎验证的同面组：{identity}"
        if group.policy != pool.same_face_policy:
            return (
                f"同面组策略与候选池不一致：{group.policy!r} / "
                f"{pool.same_face_policy!r}"
            )
        expected_rep_id = _representative_card_id(group.actions, pool.same_face_policy)
        if int(group.representative_card_id or -1) != int(expected_rep_id or -1):
            return (
                f"同面组代表牌与固定代表牌不一致：{group.representative_card_id!r} / "
                f"{expected_rep_id!r}"
            )
        expected_role_ids = _representative_role_ids(
            group.actions, pool.same_face_policy
        )
        if tuple(group.representative_role_ids) != expected_role_ids:
            return (
                "同面组代表角色向量与固定代表动作不一致："
                f"{group.representative_role_ids!r} / {expected_role_ids!r}"
            )

    expected_by_identity = {group.identity: group for group in groups}
    raw_actions = (
        tuple(query.legal_actions)
        + tuple(getattr(query, "transform_actions", ()) or ())
        + tuple(getattr(query, "designation_actions", ()) or ())
    )
    for candidate in pool.candidates:
        if candidate.action not in raw_actions:
            return "候选代表动作不是当前询问原始候选池的成员"
        if candidate.key not in expected_by_identity:
            return f"候选不在公开分组里：{candidate.key}"
        expected = expected_by_identity[candidate.key]
        if candidate.material_signature != expected.material_signature:
            return "候选材料签名与公开分组不一致"
        if candidate.normalized != json.loads(expected.base_key):
            return "候选的规范化缓存与基础动作键不一致"
        if (
            canonical_action_key(
                candidate.action,
                view=query.view,
                revealed=query.revealed,
                context=_pool_context(pool.seed, query),
            )
            != expected.base_key
        ):
            return "候选代表动作与基础动作键不一致"
        expected_rep = _representative_action(expected.actions, pool.same_face_policy)
        if candidate.action != expected_rep:
            return (
                "候选代表动作不符合当前同面策略的固定代表牌规则："
                f"identity={candidate.key}"
            )
        if candidate.sources != expected.sources:
            return "候选来源标签与当前询问的三类来源不一致"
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
    counts = material_before_counts(query)

    legal_actions = (
        tuple(query.legal_actions)
        + tuple(getattr(query, "transform_actions", ()) or ())
        + tuple(getattr(query, "designation_actions", ()) or ())
    )
    if action in legal_actions:
        direct_base_key = canonical_action_key(
            action, view=query.view, revealed=query.revealed
        )
        direct_key = candidate_identity_key(
            direct_base_key, material_signature_for_action(action, counts)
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
            resolved_base_key = canonical_action_key(
                resolved, view=query.view, revealed=query.revealed
            )
            resolved_key = candidate_identity_key(
                resolved_base_key,
                material_signature_for_action(resolved, counts),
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

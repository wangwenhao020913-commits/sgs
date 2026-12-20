"""可见查询快照（ai-neural-pilot 票 01 / spec §4.5 数据边界）。

为什么不用默认 ``QueryRecord`` / ``model_dump``：``exclude=True`` 的
``transform_actions`` / ``designation_actions`` / ``preactivations`` /
``processing_concealed`` / ``public_history`` / ``public_counts`` /
``PlayerPublic.gender`` / ``PlayerView.self_card_use_counts`` 会被默认序列化整块丢掉。
本模块**显式迭代字段**，建一个版本化的封闭枚举：

    {"header": {...}, "body": {...}}

- ``header``：schema 版本、询问身份、**game seed（只作溯源）**、学习座位 / 角色 / 阵营、
  教师或策略版本、代码 / 环境 / 特征编码器摘要。特征编码器不得读 header 的 seed，也不得
  用 seed 派生特征。
- ``body``：合法可见视图（含 01a 的性别 / 自用牌计数、公开历史 / 计数、牌堆数、回合、阶段、
  variant、revealed、deck_top / borrowed_hand / hero_zone_cards）、三类候选池、规范化候选
  与来源标签 / 2 维公开材料签名 / 遮罩。处理区只保存**可见牌面 + processing_hidden_count**；
  扣置牌的 id / 牌面不出现。``body`` 里没有对手手牌、牌堆顺序、终局、老师答案。

字段清单是封闭枚举；新增字段必须升 :data:`SNAPSHOT_SCHEMA_VERSION` 并补重编码测试。
"""

from __future__ import annotations

import copy
import dataclasses
import json
from collections.abc import Mapping, Sequence
from enum import Enum
from typing import Any

from sgs.data import Identity
from sgs.state import CardRef, Query

from .queries import (
    CandidatePool,
    _card_face,
    _normalized_card,
    candidate_identity_key,
    normalize_action,
    visible_card_resolver,
)

__all__ = [
    "SNAPSHOT_SCHEMA_VERSION",
    "SnapshotError",
    "SnapshotSchemaError",
    "build_visible_snapshot",
    "load_snapshot",
    "snapshot_json",
    "validate_snapshot",
]

SNAPSHOT_SCHEMA_VERSION = 2
"""可见查询快照 schema 版本（字段封闭枚举一改就 +1）。"""

HEADER_FIELDS: tuple[str, ...] = (
    "schema_version",
    "query_kind",
    "actor",
    "seq",
    "game_seed",
    "learning_seat",
    "role",
    "side",
    "teacher_version",
    "policy_version",
    "code_commit",
    "environment",
    "feature_encoder_sha",
    "feature_schema_sha",
)
BODY_FIELDS: tuple[str, ...] = (
    "query_kind",
    "actor",
    "seq",
    "timing",
    "view",
    "legal_actions",
    "transform_actions",
    "designation_actions",
    "preactivations",
    "candidates",
    "candidate_sources",
    "candidate_material_signatures",
    "candidate_mask",
    "candidate_counts",
    "preactivation_skills",
    "activate_skill_candidates",
)
VIEW_FIELDS: tuple[str, ...] = (
    "seat",
    "players",
    "self_hand",
    "deck_count",
    "discard",
    "processing",
    "processing_hidden_count",
    "turn_seat",
    "phase",
    "variant",
    "hero_zone_cards",
    "deck_top",
    "borrowed_hand",
    "public_counts",
    "public_history",
    "self_card_use_counts",
    "revealed",
)
PLAYER_FIELDS: tuple[str, ...] = (
    "seat",
    "hp",
    "hp_max",
    "armor",
    "charge_points",
    "hand_count",
    "alive",
    "equip",
    "judge",
    "sealed_zones",
    "hero_zone_count",
    "chained",
    "flipped",
    "wine_active",
    "zhichi_active",
    "markers",
    "identity",
    "hero",
    "kingdom",
    "gender",
)
CARD_FIELDS: tuple[str, ...] = (
    "type",
    "name",
    "suit",
    "rank",
    "slot",
    "attack_range",
    "color",
    "virtual",
    "virtual_sources",
)
MARKER_FIELDS: tuple[str, ...] = (
    "name",
    "source_seat",
    "source_skill_id",
    "count",
    "max_count",
    "effect",
    "description",
    "payload",
)
PUBLIC_COUNT_FIELDS: tuple[str, ...] = ("owner", "seat", "kind", "count")
PUBLIC_EVENT_FIELDS: tuple[str, ...] = (
    "seq",
    "kind",
    "fact_class",
    "actor",
    "targets",
    "window",
    "cause",
    "payload",
)
CAUSE_FIELDS: tuple[str, ...] = ("owner", "skill_id", "source", "trigger", "order")
PUBLIC_PAYLOAD_FIELDS: frozenset[str] = frozenset(
    {
        "a",
        "a_gained",
        "a_lost",
        "active",
        "after",
        "amount",
        "answers_seq",
        "attack_range",
        "b",
        "b_gained",
        "b_lost",
        "before",
        "card",
        "card_id",
        "cards",
        "chained",
        "choice",
        "choices",
        "color",
        "count",
        "counts",
        "delta_type",
        "depth",
        "description",
        "designations",
        "effect",
        "extra",
        "flipped",
        "frame_id",
        "from_zone",
        "hidden_count",
        "identity",
        "initiator",
        "kind",
        "max_count",
        "mode",
        "name",
        "order",
        "owner",
        "payload",
        "picks",
        "predicate",
        "product",
        "rank",
        "ranks",
        "reason",
        "round",
        "scope",
        "seat",
        "seq",
        "skill_id",
        "skill_instance",
        "slot",
        "source",
        "source_seat",
        "source_skill_id",
        "sources",
        "split",
        "suit",
        "suppressed",
        "tag_type",
        "targets",
        "tied",
        "title",
        "to_top",
        "to_zone",
        "trigger",
        "type",
        "virtual",
        "virtual_sources",
        "won",
        "zone",
    }
)
"""公开历史 ``payload`` 的封闭字段全集：新增引擎字段必须同时升快照 schema。"""

ACTION_FIELDS: frozenset[str] = frozenset(
    {
        "kind",
        "card",
        "targets",
        "designations",
        "cards",
        "picks",
        "skill_id",
        "choices",
        "choice",
        "counts",
        "order",
        "split",
    }
)
ACTION_REQUIRED_FIELDS: Mapping[str, frozenset[str]] = {
    "UseCard": frozenset({"kind", "card", "targets", "designations"}),
    "PlayCard": frozenset({"kind", "card"}),
    "Reforge": frozenset({"kind", "card"}),
    "SubstituteJudgeCard": frozenset({"kind", "skill_id", "card"}),
    "DiscardCards": frozenset({"kind", "cards"}),
    "SelectCards": frozenset({"kind", "picks"}),
    "ActivateSkill": frozenset({"kind", "skill_id", "choices", "picks"}),
    "SelectOption": frozenset({"kind", "choice"}),
    "SelectOptions": frozenset({"kind", "choices"}),
    "Distribute": frozenset({"kind", "counts"}),
    "ArrangeCards": frozenset({"kind", "order", "split"}),
    "Pass": frozenset({"kind"}),
    "EndPhase": frozenset({"kind"}),
}
STEP_FIELDS: tuple[str, ...] = (
    "name",
    "kind",
    "zones",
    "min",
    "max",
    "pool",
    "order",
    "wording",
    "groups",
)
STEP_POOL_FIELDS: tuple[str, ...] = ("when", "options", "max", "disabled")
CANDIDATE_COUNT_FIELDS: tuple[str, ...] = (
    "legal",
    "transform",
    "designation",
    "candidates",
)
CANDIDATE_SOURCE_ORDER: tuple[str, ...] = ("legal", "transform", "designation")
_FORBIDDEN_BODY_KEYS: frozenset[str] = frozenset(
    {
        "seed",
        "game_seed",
        "card_id",
        "answers_seq",
        "processing_concealed",
        "teacher_action",
        "outcome",
        "winners",
    }
)


class SnapshotError(Exception):
    """快照构建 / 读取失败。"""


class SnapshotSchemaError(SnapshotError):
    """快照字段不在封闭枚举里 / schema 版本不认识。"""


# ---------------------------------------------------------------------------
# 构建
# ---------------------------------------------------------------------------


def _enum_value(value: Any) -> Any:
    return value.value if isinstance(value, Enum) else value


def _list(value: Sequence[Any]) -> list[Any]:
    return list(value)


def _card_faces(cards: Sequence[CardRef]) -> list[dict[str, Any]]:
    return [_card_face(card) for card in cards]


def _marker_body(marker: Any) -> dict[str, Any]:
    return {
        "name": marker.name,
        "source_seat": int(marker.source_seat),
        "source_skill_id": marker.source_skill_id,
        "count": int(marker.count),
        "max_count": marker.max_count,
        "effect": marker.effect,
        "description": marker.description,
        "payload": int(marker.payload),
    }


def _player_body(player: Any) -> dict[str, Any]:
    return {
        "seat": int(player.seat),
        "hp": int(player.hp),
        "hp_max": int(player.hp_max),
        "armor": int(player.armor),
        "charge_points": int(player.charge_points),
        "hand_count": int(player.hand_count),
        "alive": bool(player.alive),
        "equip": _card_faces(player.equip),
        "judge": _card_faces(player.judge),
        "sealed_zones": list(player.sealed_zones),
        "hero_zone_count": int(player.hero_zone_count),
        "chained": bool(player.chained),
        "flipped": bool(player.flipped),
        "wine_active": bool(player.wine_active),
        "zhichi_active": bool(player.zhichi_active),
        "markers": [_marker_body(marker) for marker in player.markers],
        "identity": _enum_value(player.identity),
        "hero": player.hero,
        "kingdom": _enum_value(player.kingdom),
        "gender": _enum_value(player.gender),
    }


def _public_count_body(count: Any) -> dict[str, Any]:
    return {
        "owner": count.owner,
        "seat": count.seat,
        "kind": count.kind,
        "count": int(count.count),
    }


def _public_card_face(
    card: CardRef, resolver: Mapping[int, CardRef]
) -> dict[str, Any]:
    """公共历史里的牌面：来源牌当前不可见时只保留产物牌面（不回退到原始 id）。"""
    try:
        return _normalized_card(card, resolver, context="public_history")
    except Exception:
        face = _card_face(card)
        face["virtual_sources"] = []
        return face


def _jsonable_public(value: Any, resolver: Mapping[int, CardRef]) -> Any:
    """公开历史载荷的显式 JSON 化（不进 ``model_dump`` 的 exclude 面）。"""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, CardRef):
        return _public_card_face(value, resolver)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: _jsonable_public(getattr(value, field.name), resolver)
            for field in dataclasses.fields(value)
        }
    if isinstance(value, Mapping):
        return {
            str(key): _jsonable_public(child, resolver) for key, child in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_jsonable_public(child, resolver) for child in value]
    model_fields = getattr(type(value), "model_fields", None)
    if model_fields is not None:
        result: dict[str, Any] = {}
        for name in model_fields:
            if name == "answers_seq":
                continue
            result[name] = _jsonable_public(getattr(value, name), resolver)
        return result
    if isinstance(value, (set, frozenset)):
        return [
            _jsonable_public(child, resolver)
            for child in sorted(value, key=repr)
        ]
    raise SnapshotError(f"公开历史载荷出现未登记的 JSON 类型：{type(value).__name__}")


def _preactivation_step(step: Any) -> dict[str, Any]:
    return {
        "name": step.name,
        "kind": step.kind,
        "zones": [_enum_value(zone) for zone in step.zones],
        "min": int(step.min),
        "max": step.max,
        "pool": [
            {
                "when": list(row.when),
                "options": list(row.options),
                "max": row.max,
                "disabled": list(row.disabled),
            }
            for row in step.pool
        ],
        "order": int(step.order),
        "wording": step.wording,
        "groups": [list(group) for group in step.groups],
    }


def _preactivations_body(preactivations: Mapping[str, Sequence[Any]]) -> dict[str, Any]:
    return {
        str(skill_id): [_preactivation_step(step) for step in steps]
        for skill_id, steps in preactivations.items()
    }


def _view_body(query: Query) -> dict[str, Any]:
    view = query.view
    resolver = visible_card_resolver(view, query.revealed)
    concealed = frozenset(int(card_id) for card_id in view.processing_concealed)
    processing = [card for card in view.processing if int(card.card_id) not in concealed]
    hidden_count = len(
        [card for card in view.processing if int(card.card_id) in concealed]
    )
    return {
        "seat": int(view.seat),
        "players": [_player_body(player) for player in view.players],
        "self_hand": _card_faces(view.self_hand),
        "deck_count": int(view.deck_count),
        "discard": _card_faces(view.discard),
        "processing": _card_faces(processing),
        "processing_hidden_count": hidden_count,
        "turn_seat": view.turn_seat,
        "phase": _enum_value(view.phase),
        "variant": view.variant,
        "hero_zone_cards": _card_faces(view.hero_zone_cards),
        "deck_top": _card_faces(view.deck_top),
        "borrowed_hand": _card_faces(view.borrowed_hand),
        "public_counts": [_public_count_body(count) for count in view.public_counts],
        "public_history": [
            _jsonable_public(event, resolver) for event in view.public_history
        ],
        "self_card_use_counts": [
            [str(key), int(count)] for key, count in view.self_card_use_counts
        ],
        "revealed": _card_faces(query.revealed),
    }


def _action_body(action: Any, query: Query) -> dict[str, Any]:
    return normalize_action(
        action, view=query.view, revealed=query.revealed, context="snapshot_action"
    )


def _header_role_side(query: Query) -> tuple[str | None, str | None]:
    player = query.view.players[query.actor]
    identity = player.identity
    if identity is Identity.ENEMY:
        return "landlord", "enemy"
    if identity is Identity.ALLY:
        return "farmer", "ally"
    return None, _enum_value(identity)


def build_visible_snapshot(
    query: Query,
    *,
    seed: int,
    learning_seat: int,
    candidate_pool: CandidatePool,
    teacher_version: str | None = None,
    policy_version: str | None = None,
    code_commit: str | None = None,
    environment: Mapping[str, Any] | None = None,
    feature_encoder_sha: str | None = None,
    feature_schema_sha: str | None = None,
) -> dict[str, Any]:
    """构建一版可见查询快照（**不读 ``GameState``**；只读 query / candidate_pool）。"""
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 1 << 64:
        raise SnapshotError(f"game seed 必须是 [0, 2**64) 的整数：{seed!r}")
    if (
        isinstance(learning_seat, bool)
        or not isinstance(learning_seat, int)
        or not 0 <= learning_seat < len(query.view.players)
    ):
        raise SnapshotError(
            f"learning_seat 必须是单个合法座位（0..{len(query.view.players) - 1}）："
            f"{learning_seat!r}"
        )
    if (
        candidate_pool.query_kind != query.kind
        or int(candidate_pool.seq) != int(query.seq)
        or int(candidate_pool.actor) != int(query.actor)
    ):
        raise SnapshotError(
            f"候选池与询问不对应：pool={candidate_pool.query_kind}/"
            f"{candidate_pool.seq}/{candidate_pool.actor}，"
            f"query={query.kind}/{query.seq}/{query.actor}"
        )
    role, side = _header_role_side(query)
    header = {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "query_kind": query.kind,
        "actor": int(query.actor),
        "seq": int(query.seq),
        "game_seed": int(seed),
        "learning_seat": int(learning_seat),
        "role": role,
        "side": side,
        "teacher_version": teacher_version,
        "policy_version": policy_version,
        "code_commit": code_commit,
        "environment": dict(environment or {}),
        "feature_encoder_sha": feature_encoder_sha,
        "feature_schema_sha": feature_schema_sha,
    }
    body = {
        "query_kind": query.kind,
        "actor": int(query.actor),
        "seq": int(query.seq),
        "timing": _enum_value(query.timing),
        "view": _view_body(query),
        "legal_actions": [
            _action_body(action, query) for action in query.legal_actions
        ],
        "transform_actions": [
            _action_body(action, query)
            for action in getattr(query, "transform_actions", ()) or ()
        ],
        "designation_actions": [
            _action_body(action, query)
            for action in getattr(query, "designation_actions", ()) or ()
        ],
        "preactivations": _preactivations_body(
            getattr(query, "preactivations", {}) or {}
        ),
        "candidates": [
            _action_body(candidate.action, query)
            for candidate in candidate_pool.candidates
        ],
        "candidate_sources": [
            list(candidate.sources) for candidate in candidate_pool.candidates
        ],
        "candidate_material_signatures": [
            list(candidate.material_signature) for candidate in candidate_pool.candidates
        ],
        "candidate_mask": list(candidate_pool.candidate_mask),
        "candidate_counts": {
            "legal": int(candidate_pool.legal_count),
            "transform": int(candidate_pool.transform_count),
            "designation": int(candidate_pool.designation_count),
            "candidates": len(candidate_pool),
        },
        "preactivation_skills": sorted(
            getattr(query, "preactivations", {}) or {}
        ),
        "activate_skill_candidates": int(candidate_pool.activate_skill_candidates),
    }
    snapshot = {"header": header, "body": body}
    validate_snapshot(snapshot)
    return snapshot


def snapshot_json(snapshot: Mapping[str, Any]) -> str:
    """canonical JSON（sort_keys + 紧凑分隔符 + 非 ASCII 原样）。"""
    validate_snapshot(snapshot)
    return json.dumps(
        snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def load_snapshot(payload: Mapping[str, Any] | str | bytes | bytearray) -> dict[str, Any]:
    """重新加载快照：解析 JSON（若给的是字符串）→ 全套校验 → 返回独立副本。"""
    if isinstance(payload, (str, bytes, bytearray)):
        try:
            data = json.loads(payload)
        except (TypeError, ValueError) as error:
            raise SnapshotSchemaError(f"快照不是合法 JSON：{error}") from error
    elif isinstance(payload, Mapping):
        data = payload
    else:
        raise SnapshotSchemaError(
            f"快照必须是 JSON 字符串或对象，实得 {type(payload).__name__}"
        )
    validate_snapshot(data)
    return copy.deepcopy(dict(data))


# ---------------------------------------------------------------------------
# 封闭枚举校验
# ---------------------------------------------------------------------------


def _expect_keys(
    value: Any, allowed: Sequence[str], *, where: str, required: Sequence[str] = ()
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise SnapshotSchemaError(f"{where} 必须是对象，实得 {type(value).__name__}")
    keys = set(value)
    allowed_set = set(allowed)
    unknown = sorted(str(key) for key in keys - allowed_set)
    missing = sorted(str(key) for key in set(required) - keys)
    if unknown or missing:
        raise SnapshotSchemaError(
            f"{where} 字段不在封闭枚举里：未知={unknown} 缺={missing}；"
            f"允许={sorted(allowed_set)}"
        )
    return value


def _validate_card(value: Any, *, where: str) -> None:
    card = _expect_keys(value, CARD_FIELDS, where=where, required=CARD_FIELDS)
    _require_str(card["type"], where=f"{where}.type", nonempty=True)
    _require_str(card["name"], where=f"{where}.name")
    _require_optional_str(card["suit"], where=f"{where}.suit")
    _require_optional_int(card["rank"], where=f"{where}.rank", minimum=1)
    _require_optional_str(card["slot"], where=f"{where}.slot")
    _require_optional_int(
        card["attack_range"], where=f"{where}.attack_range", minimum=0
    )
    _require_optional_str(card["color"], where=f"{where}.color")
    virtual = _require_bool(card["virtual"], where=f"{where}.virtual")
    sources = card["virtual_sources"]
    if not isinstance(sources, list):
        raise SnapshotSchemaError(f"{where}.virtual_sources 必须是数组")
    if not virtual and sources:
        raise SnapshotSchemaError(f"{where} 非虚拟牌不得带 virtual_sources")
    for index, source in enumerate(sources):
        _validate_card(source, where=f"{where}.virtual_sources[{index}]")


def _validate_cards(value: Any, *, where: str) -> None:
    if not isinstance(value, list):
        raise SnapshotSchemaError(f"{where} 必须是数组")
    for index, card in enumerate(value):
        _validate_card(card, where=f"{where}[{index}]")


def _validate_action(value: Any, *, where: str) -> None:
    if not isinstance(value, Mapping):
        raise SnapshotSchemaError(f"{where} 必须是对象")
    kind = value.get("kind")
    if not isinstance(kind, str) or kind not in ACTION_REQUIRED_FIELDS:
        raise SnapshotSchemaError(f"{where}.kind 不在候选构造子闭集里：{kind!r}")
    unknown = sorted(str(key) for key in set(value) - ACTION_FIELDS)
    if unknown:
        raise SnapshotSchemaError(f"{where} 有未登记的候选字段：{unknown}")
    required = ACTION_REQUIRED_FIELDS[kind]
    if not required <= set(value):
        raise SnapshotSchemaError(
            f"{where} 缺字段：{sorted(required - set(value))}（kind={kind}）"
        )
    if "card" in value:
        _validate_card(value["card"], where=f"{where}.card")
    if "cards" in value:
        _validate_cards(value["cards"], where=f"{where}.cards")
    if "targets" in value:
        _require_int_list(value["targets"], where=f"{where}.targets")
    if "designations" in value:
        _require_int_list(value["designations"], where=f"{where}.designations")
    if "picks" in value:
        _require_int_list(value["picks"], where=f"{where}.picks")
    if "choices" in value:
        _require_str_list(value["choices"], where=f"{where}.choices")
    if "skill_id" in value:
        _require_str(value["skill_id"], where=f"{where}.skill_id", nonempty=True)
    if "choice" in value:
        _require_str(value["choice"], where=f"{where}.choice", nonempty=True)
    if "order" in value:
        _require_int_list(value["order"], where=f"{where}.order")
    if "split" in value:
        _require_int(value["split"], where=f"{where}.split", minimum=0)
    if "counts" in value:
        counts = value["counts"]
        if not isinstance(counts, list):
            raise SnapshotSchemaError(f"{where}.counts 必须是数组")
        for index, pair in enumerate(counts):
            pair_where = f"{where}.counts[{index}]"
            if not isinstance(pair, list) or len(pair) != 2:
                raise SnapshotSchemaError(f"{pair_where} 必须是 [seat, count] 二元组")
            _require_int(pair[0], where=f"{pair_where}[0]", minimum=0)
            _require_int(pair[1], where=f"{pair_where}[1]", minimum=0)


def _validate_step(value: Any, *, where: str) -> None:
    step = _expect_keys(value, STEP_FIELDS, where=where, required=STEP_FIELDS)
    _require_str(step["name"], where=f"{where}.name", nonempty=True)
    kind = step["kind"]
    if kind is not None:
        if not isinstance(kind, str) or kind not in {"card", "seat", "option"}:
            raise SnapshotSchemaError(
                f"{where}.kind 不在步骤类型闭集里：{kind!r}"
            )
    _require_str_list(step["zones"], where=f"{where}.zones")
    _require_int(step["min"], where=f"{where}.min", minimum=0)
    _require_optional_int(step["max"], where=f"{where}.max", minimum=0)
    if step["max"] is not None and step["max"] < step["min"]:
        raise SnapshotSchemaError(f"{where}.max 不得小于 min")
    _require_int(step["order"], where=f"{where}.order", minimum=0)
    _require_str(step["wording"], where=f"{where}.wording")
    groups = step["groups"]
    if not isinstance(groups, list) or any(
        not isinstance(group, list)
        or any(not isinstance(item, str) for item in group)
        for group in groups
    ):
        raise SnapshotSchemaError(f"{where}.groups 必须是字符串数组的数组")
    if not isinstance(step["pool"], list):
        raise SnapshotSchemaError(f"{where}.pool 必须是数组")
    for index, row in enumerate(step["pool"]):
        row_where = f"{where}.pool[{index}]"
        row = _expect_keys(
            row,
            STEP_POOL_FIELDS,
            where=row_where,
            required=STEP_POOL_FIELDS,
        )
        _require_str_list(row["when"], where=f"{row_where}.when")
        _require_str_list(row["options"], where=f"{row_where}.options")
        _require_optional_int(row["max"], where=f"{row_where}.max", minimum=0)
        _require_str_list(row["disabled"], where=f"{row_where}.disabled")


def _validate_public_payload(value: Any, *, where: str) -> None:
    if isinstance(value, Mapping):
        for key, child in value.items():
            if key not in PUBLIC_PAYLOAD_FIELDS:
                raise SnapshotSchemaError(
                    f"{where} 出现未登记的公开载荷字段 {key!r}；"
                    "新增字段必须升 SNAPSHOT_SCHEMA_VERSION"
                )
            _validate_public_payload(child, where=f"{where}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _validate_public_payload(child, where=f"{where}[{index}]")
    elif not (value is None or isinstance(value, (bool, int, float, str))):
        raise SnapshotSchemaError(
            f"{where} 必须是 JSON 可写值，实得 {type(value).__name__}"
        )


def _validate_public_event(value: Any, *, where: str) -> None:
    event = _expect_keys(
        value, PUBLIC_EVENT_FIELDS, where=where, required=PUBLIC_EVENT_FIELDS
    )
    _require_int(event["seq"], where=f"{where}.seq", minimum=0)
    _require_str(event["kind"], where=f"{where}.kind", nonempty=True)
    _require_str(event["fact_class"], where=f"{where}.fact_class", nonempty=True)
    _require_optional_int(event["actor"], where=f"{where}.actor", minimum=0)
    targets = event["targets"]
    if not isinstance(targets, list) or any(not _is_int(item) for item in targets):
        raise SnapshotSchemaError(f"{where}.targets 必须是整数数组")
    _require_optional_str(event["window"], where=f"{where}.window")
    if event["cause"] is not None:
        cause_where = f"{where}.cause"
        cause = _expect_keys(
            event["cause"], CAUSE_FIELDS, where=cause_where, required=CAUSE_FIELDS
        )
        _require_int(cause["owner"], where=f"{cause_where}.owner", minimum=0)
        _require_str(cause["skill_id"], where=f"{cause_where}.skill_id")
        _require_str(cause["source"], where=f"{cause_where}.source")
        _require_str(cause["trigger"], where=f"{cause_where}.trigger")
        _require_int(cause["order"], where=f"{cause_where}.order", minimum=0)
    _validate_public_payload(event["payload"], where=f"{where}.payload")


def _validate_marker(value: Any, *, where: str) -> None:
    marker = _expect_keys(
        value, MARKER_FIELDS, where=where, required=MARKER_FIELDS
    )
    _require_str(marker["name"], where=f"{where}.name", nonempty=True)
    _require_int(marker["source_seat"], where=f"{where}.source_seat", minimum=0)
    _require_str(marker["source_skill_id"], where=f"{where}.source_skill_id")
    _require_int(marker["count"], where=f"{where}.count", minimum=1)
    _require_optional_int(marker["max_count"], where=f"{where}.max_count", minimum=1)
    _require_optional_str(marker["effect"], where=f"{where}.effect")
    _require_optional_str(marker["description"], where=f"{where}.description")
    _require_int(marker["payload"], where=f"{where}.payload")


def _validate_player(value: Any, *, index: int, where: str) -> None:
    row = _expect_keys(value, PLAYER_FIELDS, where=where, required=PLAYER_FIELDS)
    _require_int(row["seat"], where=f"{where}.seat", minimum=0)
    if row["seat"] != index:
        raise SnapshotSchemaError(
            f"{where}.seat 必须等于座位下标 {index}，实得 {row['seat']!r}"
        )
    # 阵亡后的合法体力可以是 0 或负值（真实引擎酒杀可到 -1）：只校验是严格整数，
    # 不截断、不设非负下限。
    _require_int(row["hp"], where=f"{where}.hp")
    _require_int(row["hp_max"], where=f"{where}.hp_max", minimum=1)
    _require_int(row["armor"], where=f"{where}.armor", minimum=0)
    _require_int(row["charge_points"], where=f"{where}.charge_points", minimum=0)
    _require_int(row["hand_count"], where=f"{where}.hand_count", minimum=0)
    _require_bool(row["alive"], where=f"{where}.alive")
    _validate_cards(row["equip"], where=f"{where}.equip")
    _validate_cards(row["judge"], where=f"{where}.judge")
    _require_str_list(row["sealed_zones"], where=f"{where}.sealed_zones")
    _require_int(row["hero_zone_count"], where=f"{where}.hero_zone_count", minimum=0)
    _require_bool(row["chained"], where=f"{where}.chained")
    _require_bool(row["flipped"], where=f"{where}.flipped")
    _require_bool(row["wine_active"], where=f"{where}.wine_active")
    _require_bool(row["zhichi_active"], where=f"{where}.zhichi_active")
    if not isinstance(row["markers"], list):
        raise SnapshotSchemaError(f"{where}.markers 必须是数组")
    for marker_index, marker in enumerate(row["markers"]):
        _validate_marker(marker, where=f"{where}.markers[{marker_index}]")
    _require_optional_str(row["identity"], where=f"{where}.identity")
    _require_optional_str(row["hero"], where=f"{where}.hero")
    _require_optional_str(row["kingdom"], where=f"{where}.kingdom")
    _require_optional_str(row["gender"], where=f"{where}.gender")


def _validate_public_count(value: Any, *, where: str) -> None:
    count = _expect_keys(
        value, PUBLIC_COUNT_FIELDS, where=where, required=PUBLIC_COUNT_FIELDS
    )
    _require_optional_int(count["owner"], where=f"{where}.owner", minimum=0)
    _require_optional_int(count["seat"], where=f"{where}.seat", minimum=0)
    _require_str(count["kind"], where=f"{where}.kind", nonempty=True)
    _require_int(count["count"], where=f"{where}.count", minimum=0)


def _validate_view(value: Any, *, where: str) -> None:
    view = _expect_keys(value, VIEW_FIELDS, where=where, required=VIEW_FIELDS)
    _require_int(view["seat"], where=f"{where}.seat", minimum=0)
    if not isinstance(view["players"], list) or not view["players"]:
        raise SnapshotSchemaError(f"{where}.players 必须是非空数组")
    for index, player in enumerate(view["players"]):
        _validate_player(player, index=index, where=f"{where}.players[{index}]")
    for field in (
        "self_hand",
        "discard",
        "processing",
        "hero_zone_cards",
        "deck_top",
        "borrowed_hand",
        "revealed",
    ):
        _validate_cards(view[field], where=f"{where}.{field}")
    _require_int(view["deck_count"], where=f"{where}.deck_count", minimum=0)
    _require_int(
        view["processing_hidden_count"],
        where=f"{where}.processing_hidden_count",
        minimum=0,
    )
    _require_optional_int(view["turn_seat"], where=f"{where}.turn_seat", minimum=0)
    if (
        view["turn_seat"] is not None
        and not 0 <= view["turn_seat"] < len(view["players"])
    ):
        raise SnapshotSchemaError(f"{where}.turn_seat 越出玩家座位")
    _require_optional_str(view["phase"], where=f"{where}.phase")
    _require_optional_str(view["variant"], where=f"{where}.variant")
    if not isinstance(view["public_counts"], list):
        raise SnapshotSchemaError(f"{where}.public_counts 必须是数组")
    for index, count in enumerate(view["public_counts"]):
        _validate_public_count(count, where=f"{where}.public_counts[{index}]")
    if not isinstance(view["public_history"], list):
        raise SnapshotSchemaError(f"{where}.public_history 必须是数组")
    for index, event in enumerate(view["public_history"]):
        _validate_public_event(event, where=f"{where}.public_history[{index}]")
    use_counts = view["self_card_use_counts"]
    if not isinstance(use_counts, list):
        raise SnapshotSchemaError(f"{where}.self_card_use_counts 必须是数组")
    for index, pair in enumerate(use_counts):
        pair_where = f"{where}.self_card_use_counts[{index}]"
        if not isinstance(pair, list) or len(pair) != 2:
            raise SnapshotSchemaError(f"{pair_where} 必须是 [count_key, count] 二元组")
        _require_str(pair[0], where=f"{pair_where}[0]", nonempty=True)
        _require_int(pair[1], where=f"{pair_where}[1]", minimum=0)


def _forbidden_body_keys(value: Any, *, where: str = "body") -> None:
    if isinstance(value, Mapping):
        for key, child in value.items():
            if key in _FORBIDDEN_BODY_KEYS:
                raise SnapshotSchemaError(f"{where} 出现禁止字段 {key!r}")
            _forbidden_body_keys(child, where=f"{where}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _forbidden_body_keys(child, where=f"{where}[{index}]")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_int(value: Any, *, where: str, minimum: int | None = None) -> int:
    if not _is_int(value) or (minimum is not None and value < minimum):
        raise SnapshotSchemaError(
            f"{where} 必须是整数"
            + ("" if minimum is None else f"且 >= {minimum}")
            + f"，实得 {value!r}"
        )
    return value


def _require_optional_int(
    value: Any, *, where: str, minimum: int | None = None
) -> None:
    if value is not None:
        _require_int(value, where=where, minimum=minimum)


def _require_bool(value: Any, *, where: str) -> bool:
    if not isinstance(value, bool):
        raise SnapshotSchemaError(f"{where} 必须是布尔，实得 {value!r}")
    return value


def _require_str(value: Any, *, where: str, nonempty: bool = False) -> str:
    if not isinstance(value, str) or (nonempty and not value):
        raise SnapshotSchemaError(f"{where} 必须是字符串，实得 {value!r}")
    return value


def _require_optional_str(value: Any, *, where: str) -> None:
    if value is not None:
        _require_str(value, where=where)


def _require_str_list(value: Any, *, where: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise SnapshotSchemaError(f"{where} 必须是字符串数组，实得 {value!r}")
    return value


def _require_int_list(value: Any, *, where: str) -> list[int]:
    if not isinstance(value, list) or any(not _is_int(item) for item in value):
        raise SnapshotSchemaError(f"{where} 必须是整数数组，实得 {value!r}")
    return value


def _validate_json_value(value: Any, *, where: str) -> None:
    if value is None or isinstance(value, (bool, int, float, str)):
        return
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise SnapshotSchemaError(f"{where} 的键必须是字符串")
        for key, child in value.items():
            _validate_json_value(child, where=f"{where}.{key}")
        return
    if isinstance(value, list):
        for index, child in enumerate(value):
            _validate_json_value(child, where=f"{where}[{index}]")
        return
    raise SnapshotSchemaError(
        f"{where} 必须是 JSON 可写值，实得 {type(value).__name__}"
    )


def _action_key(action: Mapping[str, Any]) -> str:
    return json.dumps(action, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _validate_candidate_consistency(body: Mapping[str, Any]) -> None:
    """候选完整性 / 来源 / 遮罩 / 计数 / 排序 / 预发动跨字段一致性。"""
    branch_keys: dict[str, set[str]] = {}
    for field, label in (
        ("legal_actions", "legal"),
        ("transform_actions", "transform"),
        ("designation_actions", "designation"),
    ):
        branch_keys[label] = {_action_key(action) for action in body[field]}

    candidate_keys: list[str] = []
    candidate_identities: list[str] = []
    candidate_sources: list[tuple[str, ...]] = []
    for index, action in enumerate(body["candidates"]):
        candidate_keys.append(_action_key(action))
        candidate_identities.append(
            candidate_identity_key(
                candidate_keys[-1], body["candidate_material_signatures"][index]
            )
        )
        sources = body["candidate_sources"][index]
        if not isinstance(sources, list) or not sources:
            raise SnapshotSchemaError(
                f"body.candidate_sources[{index}] 必须是非空数组（来源标签）"
            )
        if any(
            not isinstance(source, str) or source not in CANDIDATE_SOURCE_ORDER
            for source in sources
        ):
            raise SnapshotSchemaError(
                f"body.candidate_sources[{index}] 有未登记的来源标签：{sources!r}"
            )
        if len(set(sources)) != len(sources):
            raise SnapshotSchemaError(
                f"body.candidate_sources[{index}] 来源重复：{sources!r}"
            )
        if sources != sorted(sources, key=CANDIDATE_SOURCE_ORDER.index):
            raise SnapshotSchemaError(
                f"body.candidate_sources[{index}] 未按固定来源次序排序：{sources!r}"
            )
        candidate_sources.append(tuple(sources))

    if not candidate_keys:
        raise SnapshotSchemaError("body.candidates 不能为空（空池）")
    if len(set(candidate_identities)) != len(candidate_identities):
        raise SnapshotSchemaError("body.candidates 有重复的公开候选身份")
    union = set().union(*branch_keys.values())
    if set(candidate_keys) != union:
        raise SnapshotSchemaError(
            "body.candidates 与 legal / transform / designation 的完整并集不一致"
            f"（缺 {sorted(union - set(candidate_keys))[:3]}，"
            f"多 {sorted(set(candidate_keys) - union)[:3]}）"
        )
    for label in CANDIDATE_SOURCE_ORDER:
        from_source = {
            key
            for key, sources in zip(candidate_keys, candidate_sources, strict=True)
            if label in sources
        }
        if from_source != branch_keys[label]:
            raise SnapshotSchemaError(
                f"来源标签 {label!r} 与 {label}_actions 不一致"
                f"（缺 {sorted(branch_keys[label] - from_source)[:3]}，"
                f"多 {sorted(from_source - branch_keys[label])[:3]}）"
            )
    if candidate_identities != sorted(candidate_identities, key=CandidatePool.sort_key):
        raise SnapshotSchemaError("body.candidates 未按公开候选身份排序")
    if not body["candidate_mask"] or not all(body["candidate_mask"]):
        raise SnapshotSchemaError("body.candidate_mask 必须全为 true（候选完整、无无效位置）")
    if not all(
        _is_int(body["candidate_counts"][key]) and body["candidate_counts"][key] >= 0
        for key in CANDIDATE_COUNT_FIELDS
    ):
        raise SnapshotSchemaError("body.candidate_counts 必须是非负整数")
    expected_counts = {
        "legal": len(body["legal_actions"]),
        "transform": len(body["transform_actions"]),
        "designation": len(body["designation_actions"]),
        "candidates": len(body["candidates"]),
    }
    if dict(body["candidate_counts"]) != expected_counts:
        raise SnapshotSchemaError(
            f"body.candidate_counts 与实际列表长度不一致："
            f"{dict(body['candidate_counts'])} != {expected_counts}"
        )
    preactivation_skills = tuple(body["preactivation_skills"])
    if any(not isinstance(skill_id, str) for skill_id in preactivation_skills):
        raise SnapshotSchemaError("body.preactivation_skills 必须是字符串数组")
    if preactivation_skills != tuple(sorted(body["preactivations"])):
        raise SnapshotSchemaError(
            "body.preactivation_skills 与 body.preactivations 的键不一致"
        )
    activate_skill_count = sum(
        1 for action in body["candidates"] if action.get("kind") == "ActivateSkill"
    )
    if (
        not _is_int(body["activate_skill_candidates"])
        or body["activate_skill_candidates"] != activate_skill_count
    ):
        raise SnapshotSchemaError(
            "body.activate_skill_candidates 与候选里的 ActivateSkill 数不一致"
        )


def validate_snapshot(snapshot: Mapping[str, Any]) -> None:
    """按封闭枚举校验一版快照；未知字段 / 未升版本即拒绝。"""
    top = _expect_keys(snapshot, ("header", "body"), where="snapshot", required=("header", "body"))
    header = _expect_keys(
        top["header"],
        HEADER_FIELDS,
        where="header",
        required=HEADER_FIELDS,
    )
    if header["schema_version"] != SNAPSHOT_SCHEMA_VERSION:
        raise SnapshotSchemaError(
            f"未知的快照 schema_version={header['schema_version']!r}："
            f"当前只认 {SNAPSHOT_SCHEMA_VERSION}"
        )
    if not isinstance(header["environment"], Mapping):
        raise SnapshotSchemaError("header.environment 必须是对象")
    _validate_json_value(header["environment"], where="header.environment")
    _require_str(header["query_kind"], where="header.query_kind", nonempty=True)
    _require_int(header["actor"], where="header.actor", minimum=0)
    _require_int(header["seq"], where="header.seq", minimum=0)
    _require_int(header["game_seed"], where="header.game_seed", minimum=0)
    _require_int(header["learning_seat"], where="header.learning_seat", minimum=0)
    _require_optional_str(header["role"], where="header.role")
    _require_optional_str(header["side"], where="header.side")
    for field in (
        "teacher_version",
        "policy_version",
        "code_commit",
        "feature_encoder_sha",
        "feature_schema_sha",
    ):
        _require_optional_str(header[field], where=f"header.{field}")
    body = _expect_keys(
        top["body"], BODY_FIELDS, where="body", required=BODY_FIELDS
    )
    if body["query_kind"] != "PLAY_PHASE":
        raise SnapshotSchemaError(f"快照 query_kind 必须是 PLAY_PHASE：{body['query_kind']!r}")
    _require_str(body["timing"], where="body.timing", nonempty=True)
    _validate_view(body["view"], where="body.view")
    for field in ("legal_actions", "transform_actions", "designation_actions", "candidates"):
        if not isinstance(body[field], list):
            raise SnapshotSchemaError(f"body.{field} 必须是数组")
        for index, action in enumerate(body[field]):
            _validate_action(action, where=f"body.{field}[{index}]")
    if not isinstance(body["preactivations"], Mapping) or any(
        not isinstance(skill_id, str) for skill_id in body["preactivations"]
    ):
        raise SnapshotSchemaError("body.preactivations 必须是字符串键的对象")
    for skill_id, steps in body["preactivations"].items():
        if not isinstance(steps, list):
            raise SnapshotSchemaError(f"body.preactivations[{skill_id!r}] 必须是数组")
        for index, step in enumerate(steps):
            _validate_step(step, where=f"body.preactivations[{skill_id!r}][{index}]")
    if not isinstance(body["preactivation_skills"], list) or any(
        not isinstance(skill_id, str) for skill_id in body["preactivation_skills"]
    ):
        raise SnapshotSchemaError("body.preactivation_skills 必须是字符串数组")
    if not isinstance(body["candidate_sources"], list):
        raise SnapshotSchemaError("body.candidate_sources 必须是数组")
    if not isinstance(body["candidate_material_signatures"], list):
        raise SnapshotSchemaError("body.candidate_material_signatures 必须是数组")
    for index, signature in enumerate(body["candidate_material_signatures"]):
        if (
            not isinstance(signature, list)
            or len(signature) != 2
            or any(
                isinstance(value, bool) or not isinstance(value, int) or value < 0
                for value in signature
            )
        ):
            raise SnapshotSchemaError(
                f"body.candidate_material_signatures[{index}] 必须是两个非负整数"
            )
    if not isinstance(body["candidate_mask"], list) or not all(
        isinstance(item, bool) for item in body["candidate_mask"]
    ):
        raise SnapshotSchemaError("body.candidate_mask 必须是布尔数组")
    if not (
        len(body["candidate_sources"])
        == len(body["candidate_mask"])
        == len(body["candidates"])
        == len(body["candidate_material_signatures"])
    ):
        raise SnapshotSchemaError("候选 / 来源 / 材料签名 / 遮罩长度不一致")
    _expect_keys(
        body["candidate_counts"],
        CANDIDATE_COUNT_FIELDS,
        where="body.candidate_counts",
        required=CANDIDATE_COUNT_FIELDS,
    )
    # header / body / view 的跨字段一致性（当前询问 / 座位 / 身份）。
    if header["query_kind"] != body["query_kind"]:
        raise SnapshotSchemaError("header.query_kind 与 body.query_kind 不一致")
    for field in ("actor", "seq"):
        if not _is_int(header[field]) or not _is_int(body[field]):
            raise SnapshotSchemaError(f"header/body.{field} 必须是整数")
        if header[field] != body[field]:
            raise SnapshotSchemaError(f"header.{field} 与 body.{field} 不一致")
    view = body["view"]
    if not _is_int(view["seat"]) or view["seat"] != body["actor"]:
        raise SnapshotSchemaError("body.view.seat 必须等于 body.actor")
    players = view["players"]
    if not 0 <= body["actor"] < len(players):
        raise SnapshotSchemaError("body.actor 越出 body.view.players")
    if not _is_int(header["learning_seat"]) or not 0 <= header["learning_seat"] < len(players):
        raise SnapshotSchemaError("header.learning_seat 越出 body.view.players")
    if not _is_int(view["processing_hidden_count"]) or view["processing_hidden_count"] < 0:
        raise SnapshotSchemaError("body.view.processing_hidden_count 必须是非负整数")
    identity = players[body["actor"]]["identity"]
    if identity in {"ally", "enemy"}:
        expected_role = "farmer" if identity == "ally" else "landlord"
        if header["side"] != identity:
            raise SnapshotSchemaError(
                f"header.side 与 body.view.players[actor].identity 不一致：{identity!r}"
            )
        if header["role"] != expected_role:
            raise SnapshotSchemaError(
                f"header.role 与 body.view.players[actor].identity 不一致：{identity!r}"
            )
    _validate_candidate_consistency(body)
    _forbidden_body_keys(body)

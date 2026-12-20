"""可见查询快照 → 状态 / 动作特征（ai-neural-pilot 票 02 / spec §4.2）。

**纯 Python 冻结编码器**：门禁 ``.venv`` 不装 NumPy，编码与测试都不依赖 NumPy。
输入是票 01 的**可见查询快照**（``sgs_neural.snapshot`` schema v2），不是 ``GameState`` /
``QueryRecord``。编码器只读快照封闭枚举里的合法公开面，并刻意不读：

- header 的 ``game_seed``（只作溯源）、``teacher_version`` / ``policy_version`` / 代码 / 环境；
- 候选序号、候选来源标签、老师标签、终局、牌堆顺序、物理 ``card_id``、``answers_seq``；
- 对手手牌 / 暗牌 / 处理区扣置牌面（快照只有 ``processing_hidden_count``）。

编码规则冻结如下（改动必须升 :data:`FEATURE_SCHEMA_VERSION` 并补重编码测试）：

- 牌面按**牌名（type）one-hot 43 + 花色 one-hot 4 + 点数标量 rank/13**表示；手牌 / 装备 /
  判定 / 弃牌 / 处理区可见牌按**多重集**求和（顺序不敏感）。动作里的**虚拟来源牌按序占两个
  槽位**（引擎顺序是语义；白板只有丈八蛇矛的至多两张来源）；超过两张 fail-closed。
- 状态特征 ``S=1847``：全局 + 3 座 + 13 个牌区 + 7 个区计数 + 公开计数
  （4×4 座位对 × 46 事实类）+ 最近 16 条公开事实（每条 22 维，**时间序**，不足左补零）。
- 动作特征 ``A=254``：构造子 one-hot 13 + 主牌 48 + 有序来源槽 2×48 + 数量 / 目标（有序）
  / 附带指定（有序）/ 额外牌集合 / 技能与选项 / picks / counts / 顺序 / EndPhase 标记
  + 2 维公开材料先后计数（log1p 归一化；由快照 ``candidate_material_signatures`` 传入）。
  ``A`` 是**单个动作**的维数，与候选个数 ``K`` 无关。
- 数值只用 ``log1p`` / 固定除数归一化；不读取终局统计、人工牌分、v16 分数或名次。
- 公开计数 / 公开历史里出现未登记的 ``fact_class``、未登记的牌名、非 3 人白板座位或非
  ``PLAY_PHASE`` 询问，一律 :class:`FeatureError`（不静默截断 / 丢弃）。

``encode_state_features`` 不接收 ``Query`` / ``GameState``；``encode_action_features`` 接收
快照 body 的规范化候选字典。候选集变化不改变状态特征（价值头只读状态主干）。
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .snapshot import ACTION_REQUIRED_FIELDS, SNAPSHOT_SCHEMA_VERSION

__all__ = [
    "ACTION_FEATURE_DIM",
    "ACTION_FEATURE_LAYOUT",
    "ACTION_KINDS",
    "ACTION_SCHEMA_VERSION",
    "CARD_FACE_DIM",
    "CARD_TYPE_IDS",
    "FACT_CLASSES",
    "FEATURE_ENCODER_SHA",
    "FEATURE_SCHEMA_SHA",
    "FEATURE_SCHEMA_VERSION",
    "FeatureError",
    "PUBLIC_HISTORY_WINDOW",
    "STATE_FEATURE_DIM",
    "STATE_FEATURE_LAYOUT",
    "STATE_SCHEMA_VERSION",
    "derived_distance",
    "encode_action_features",
    "encode_state_features",
    "snapshot_action_features",
]

FEATURE_SCHEMA_VERSION = 2
STATE_SCHEMA_VERSION = 1
ACTION_SCHEMA_VERSION = 2

PLAYER_COUNT = 3
PUBLIC_HISTORY_WINDOW = 16
PUBLIC_EVENT_DIM = 22
ZONE_COUNT_FEATURES = 7

CARD_TYPE_IDS: tuple[str, ...] = (
    "ancient_scimitar",
    "arrow_barrage",
    "axe",
    "barbarian_invasion",
    "borrowed_sword",
    "chitu",
    "crossbow",
    "dawan",
    "dilu",
    "dismantlement",
    "dodge",
    "double_sword",
    "duel",
    "eight_diagrams",
    "ex_nihilo",
    "fire_attack",
    "fire_slash",
    "green_dragon_blade",
    "halberd",
    "harvest",
    "hualiu",
    "ice_sword",
    "indulgence",
    "iron_chain",
    "jueying",
    "lightning",
    "nullify",
    "peach",
    "peach_garden",
    "qilin_bow",
    "qinggang_sword",
    "renwang_shield",
    "serpent_spear",
    "silver_lion",
    "slash",
    "snatch",
    "supply_shortage",
    "thunder_slash",
    "vermilion_feather_fan",
    "vine_armor",
    "wine",
    "zhuahuang_feidian",
    "zixing",
)
"""``standard_ex_160`` 的牌名闭集（43）；新增牌名必须升 feature / snapshot schema。"""

SUIT_IDS: tuple[str, ...] = ("spade", "heart", "club", "diamond")
CARD_FACE_DIM = len(CARD_TYPE_IDS) + len(SUIT_IDS) + 1
"""48 = 牌名 43 + 花色 4 + 点数标量 1。"""

FACT_CLASSES: tuple[str, ...] = (
    "answer:ActivateSkill",
    "answer:ArrangeCards",
    "answer:DiscardCards",
    "answer:Distribute",
    "answer:EndPhase",
    "answer:Pass",
    "answer:PlayCard",
    "answer:Reforge",
    "answer:SelectCards",
    "answer:SelectOption",
    "answer:SelectOptions",
    "answer:SubstituteJudgeCard",
    "answer:UseCard",
    "delta:armor_change",
    "delta:card_event",
    "delta:card_reveal",
    "delta:cards_created",
    "delta:chained_change",
    "delta:charge_point",
    "delta:deck_reveal",
    "delta:deck_shuffle",
    "delta:flipped_change",
    "delta:hand_swap",
    "delta:hp_change",
    "delta:hp_max_change",
    "delta:identity_deal",
    "delta:identity_reveal",
    "delta:marker_change",
    "delta:pindian",
    "delta:show",
    "delta:skill_gain",
    "delta:skill_level_change",
    "delta:skill_lose",
    "delta:skill_suppress",
    "delta:tag_add",
    "delta:tag_remove",
    "delta:turn_change",
    "delta:wine_change",
    "move:DISCARD",
    "move:DRAW",
    "move:JUDGE",
    "move:LOSE",
    "move:PINDIAN",
    "move:PUT",
    "move:REFORGE",
    "move:USE",
)
"""公开事实类闭集：与 ``sgs.state.ENGINE_LEVEL_FACT_CLASSES`` 逐项一致（测试钉住）。"""

ACTION_KINDS: tuple[str, ...] = (
    "UseCard",
    "PlayCard",
    "Reforge",
    "ActivateSkill",
    "SubstituteJudgeCard",
    "DiscardCards",
    "SelectCards",
    "SelectOption",
    "SelectOptions",
    "Distribute",
    "ArrangeCards",
    "Pass",
    "EndPhase",
)

PHASES: tuple[str, ...] = ("prepare", "judge", "draw", "play", "discard", "finish")
GENDERS: tuple[str | None, ...] = ("male", "female", None)
KINGDOMS: tuple[str | None, ...] = ("wei", "shu", "wu", "qun", "shen", "mo", None)
IDENTITIES: tuple[str | None, ...] = ("ally", "enemy", None)
SEAT_WITH_NONE: tuple[int | None, ...] = (0, 1, 2, None)

GLOBAL_FEATURE_DIM = 23
SEAT_FEATURE_DIM = 35
ZONE_CARD_FEATURE_DIM = 13 * CARD_FACE_DIM
PUBLIC_COUNT_FEATURE_DIM = len(SEAT_WITH_NONE) ** 2 * len(FACT_CLASSES)
PUBLIC_HISTORY_FEATURE_DIM = PUBLIC_HISTORY_WINDOW * PUBLIC_EVENT_DIM

STATE_FEATURE_LAYOUT: tuple[tuple[str, int], ...] = (
    ("global", GLOBAL_FEATURE_DIM),
    ("seats", PLAYER_COUNT * SEAT_FEATURE_DIM),
    ("card_zones", ZONE_CARD_FEATURE_DIM),
    ("zone_counts", ZONE_COUNT_FEATURES),
    ("public_counts", PUBLIC_COUNT_FEATURE_DIM),
    ("public_history", PUBLIC_HISTORY_FEATURE_DIM),
)
STATE_FEATURE_DIM = sum(dim for _, dim in STATE_FEATURE_LAYOUT)

ACTION_FEATURE_LAYOUT: tuple[tuple[str, int], ...] = (
    ("kind", len(ACTION_KINDS)),
    ("primary_card", CARD_FACE_DIM),
    ("virtual_source_0", CARD_FACE_DIM),
    ("virtual_source_1", CARD_FACE_DIM),
    ("virtual_source_count", 1),
    ("target_slots", 3 * 3),
    ("target_count", 1),
    ("designation_slots", 3 * 3),
    ("designation_count", 1),
    ("extra_cards", CARD_FACE_DIM),
    ("extra_card_count", 1),
    ("skill_present", 1),
    ("skill_hash", 8),
    ("choices_count", 1),
    ("choices_hash", 8),
    ("picks_count", 1),
    ("picks_sum", 1),
    ("counts_count", 1),
    ("counts_sum", 1),
    ("order_len", 1),
    ("split", 1),
    ("end_phase", 1),
    ("material_before_0", 1),
    ("material_before_1", 1),
)
ACTION_FEATURE_DIM = sum(dim for _, dim in ACTION_FEATURE_LAYOUT)

CARD_TYPE_INDEX: Mapping[str, int] = {value: index for index, value in enumerate(CARD_TYPE_IDS)}
SUIT_INDEX: Mapping[str, int] = {value: index for index, value in enumerate(SUIT_IDS)}
FACT_CLASS_INDEX: Mapping[str, int] = {
    value: index for index, value in enumerate(FACT_CLASSES)
}
PHASE_INDEX: Mapping[str, int] = {value: index for index, value in enumerate(PHASES)}
ACTION_KIND_INDEX: Mapping[str, int] = {
    value: index for index, value in enumerate(ACTION_KINDS)
}
GENDER_INDEX = {value: index for index, value in enumerate(GENDERS)}
KINGDOM_INDEX = {value: index for index, value in enumerate(KINGDOMS)}
IDENTITY_INDEX = {value: index for index, value in enumerate(IDENTITIES)}
SEAT_INDEX = {value: index for index, value in enumerate(SEAT_WITH_NONE)}


class FeatureError(Exception):
    """快照或候选的字段 / 类型不在冻结编码范围里（fail-closed）。"""


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise FeatureError(f"{label} 必须是映射，实得 {type(value).__name__}")
    return value


def _sequence(value: Any, label: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise FeatureError(f"{label} 必须是序列，实得 {type(value).__name__}")
    return value


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FeatureError(f"{label} 必须是数值，实得 {value!r}")
    return float(value)


def _int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise FeatureError(f"{label} 必须是整数，实得 {value!r}")
    return value


def _count(value: Any, label: str) -> float:
    number = _number(value, label)
    if number < 0:
        raise FeatureError(f"{label} 必须非负，实得 {value!r}")
    return math.log1p(number)


def _signed_log1p(value: Any, label: str) -> float:
    number = _number(value, label)
    if number == 0:
        return 0.0
    return math.copysign(math.log1p(abs(number)), number)


def _seat(value: Any, label: str, *, allow_none: bool = True) -> int | None:
    if value is None and allow_none:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < PLAYER_COUNT:
        raise FeatureError(
            f"{label} 必须是 0..{PLAYER_COUNT - 1} 或 None，实得 {value!r}"
        )
    return int(value)


def _stable_hash_bucket(text: str, buckets: int) -> int:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % buckets


# ---------------------------------------------------------------------------
# 牌面 / 区域
# ---------------------------------------------------------------------------


def _card_parts(card: Any, label: str) -> tuple[int, int | None, int]:
    """一张牌的（牌名下标、花色下标、整数点数）；只校验信息边界，不读物理 id。"""
    payload = _mapping(card, label)
    type_id = payload.get("type")
    type_index = CARD_TYPE_INDEX.get(type_id) if isinstance(type_id, str) else None
    if type_index is None:
        raise FeatureError(f"{label}.type 不在 standard_ex_160 闭集里：{type_id!r}")
    suit = payload.get("suit")
    suit_index = SUIT_INDEX.get(suit) if isinstance(suit, str) else None
    rank = payload.get("rank")
    if rank is None:
        rank_value = 0
    elif isinstance(rank, bool) or not isinstance(rank, int) or not 1 <= rank <= 13:
        raise FeatureError(f"{label}.rank 必须是 1..13 或 None，实得 {rank!r}")
    else:
        rank_value = rank
    return type_index, suit_index, rank_value


def _card_vector(card: Any, label: str, out: list[float]) -> None:
    """单张动作牌：牌名 / 花色 one-hot + 点数标量 rank/13。"""
    type_index, suit_index, rank = _card_parts(card, label)
    out[type_index] += 1.0
    if suit_index is not None:
        out[len(CARD_TYPE_IDS) + suit_index] += 1.0
    out[-1] += rank / 13.0


def _card_multiset_vector(cards: Any, label: str) -> list[float]:
    """手牌 / 区域多重集：点数先按**整数**累加，再统一除 ``13×张数``。

    这样牌面顺序变化不会把浮点加法的舍入顺序带进特征（真实手牌
    ``[1,1,2,6]`` 反序也必须逐项相等）。牌名 / 花色计数再按 log1p 归一化。
    """
    values = [0.0] * CARD_FACE_DIM
    sequence = _sequence(cards, label)
    rank_sum = 0
    for index, card in enumerate(sequence):
        type_index, suit_index, rank = _card_parts(card, f"{label}[{index}]")
        values[type_index] += 1.0
        if suit_index is not None:
            values[len(CARD_TYPE_IDS) + suit_index] += 1.0
        rank_sum += rank
    for index in range(len(CARD_TYPE_IDS) + len(SUIT_IDS)):
        values[index] = math.log1p(values[index])
    values[-1] = rank_sum / (13.0 * max(1, len(sequence)))
    return values


def _alive_players(players: Sequence[Mapping[str, Any]]) -> list[bool]:
    return [bool(_mapping(player, f"players[{index}]").get("alive")) for index, player in enumerate(players)]


def _base_distance(source: int, target: int, alive: Sequence[bool]) -> int:
    if source == target or not alive[source] or not alive[target]:
        return 0
    ring = [seat for seat, living in enumerate(alive) if living]
    if len(ring) < 2:
        return 0
    left = ring.index(source)
    right = ring.index(target)
    size = len(ring)
    return min((right - left) % size, (left - right) % size)


def _has_slot(player: Mapping[str, Any], slot: str) -> bool:
    equip = _sequence(player.get("equip"), "player.equip")
    return any(
        _mapping(card, "player.equip.card").get("slot") == slot for card in equip
    )


def _attack_range(player: Mapping[str, Any]) -> float:
    equip = _sequence(player.get("equip"), "player.equip")
    ranges = [
        _number(card["attack_range"], "player.equip.attack_range")
        for card in (_mapping(item, "player.equip.card") for item in equip)
        if card.get("attack_range") is not None
    ]
    return max(ranges) if ranges else 1.0


def _distance_after_horses(
    source: int, target: int, alive: Sequence[bool], players: Sequence[Mapping[str, Any]]
) -> int:
    base = _base_distance(source, target, alive)
    if base == 0:
        return 0
    offense = 1 if _has_slot(players[source], "horse_offense") else 0
    defense = 1 if _has_slot(players[target], "horse_defense") else 0
    return max(1, base - offense + defense)


# ---------------------------------------------------------------------------
# 状态特征
# ---------------------------------------------------------------------------


def _public_count_vector(view: Mapping[str, Any]) -> tuple[list[float], float]:
    size = PUBLIC_COUNT_FEATURE_DIM
    values = [0.0] * size
    totals: dict[tuple[int | None, int | None, str], int] = {}
    total = 0.0
    for index, raw in enumerate(_sequence(view.get("public_counts"), "view.public_counts")):
        entry = _mapping(raw, f"view.public_counts[{index}]")
        owner = _seat(entry.get("owner"), f"public_counts[{index}].owner")
        seat = _seat(entry.get("seat"), f"public_counts[{index}].seat")
        kind = entry.get("kind")
        if not isinstance(kind, str) or kind not in FACT_CLASS_INDEX:
            raise FeatureError(f"public_counts[{index}].kind 未登记：{kind!r}")
        count = _int(entry.get("count"), f"public_counts[{index}].count")
        if count < 0:
            raise FeatureError(f"public_counts[{index}].count 必须非负：{count}")
        key = (owner, seat, str(kind))
        totals[key] = totals.get(key, 0) + count
        total += count
    for (owner, seat, kind), count in totals.items():
        pair = SEAT_INDEX[owner] * len(SEAT_WITH_NONE) + SEAT_INDEX[seat]
        values[pair * len(FACT_CLASSES) + FACT_CLASS_INDEX[kind]] = math.log1p(count)
    return values, total


def _payload_counts(payload: Any) -> tuple[float, float, float, float]:
    """公开历史的公开载荷：只抽四个有界标量，不读未知 / 隐藏字段。"""
    if not isinstance(payload, Mapping):
        return 0.0, 0.0, 0.0, 0.0
    amount = payload.get("amount")
    amount_value = _signed_log1p(amount, "public_history.payload.amount") if amount is not None else 0.0
    count = payload.get("count")
    count_value = _count(count, "public_history.payload.count") if count is not None else 0.0
    cards = payload.get("cards")
    if cards is None:
        cards_value = 0.0
    elif isinstance(cards, (Mapping, Sequence)) and not isinstance(cards, (str, bytes, bytearray)):
        cards_value = math.log1p(len(cards))
    else:
        raise FeatureError(f"public_history.payload.cards 类型不支持：{type(cards).__name__}")
    hidden = payload.get("hidden_count")
    hidden_value = (
        _count(hidden, "public_history.payload.hidden_count") if hidden is not None else 0.0
    )
    return amount_value, count_value, cards_value, hidden_value


def _history_vector(view: Mapping[str, Any]) -> list[float]:
    events = list(_sequence(view.get("public_history"), "view.public_history"))
    events = events[-PUBLIC_HISTORY_WINDOW:]
    padded = [None] * (PUBLIC_HISTORY_WINDOW - len(events)) + events
    values: list[float] = []
    for index, raw in enumerate(padded):
        block = [0.0] * PUBLIC_EVENT_DIM
        if raw is not None:
            event = _mapping(raw, f"public_history[{index}]")
            actor = _seat(event.get("actor"), "public_history.actor")
            block[SEAT_INDEX[actor]] = 1.0
            targets = _sequence(event.get("targets"), "public_history.targets")
            for target in targets:
                seat = _seat(target, "public_history.target")
                if seat is not None:
                    block[4 + seat] = 1.0
            kind = event.get("kind")
            if kind == "delta":
                block[7] = 1.0
            elif kind == "answer":
                block[8] = 1.0
            else:
                raise FeatureError(f"public_history.kind 未登记：{kind!r}")
            fact_class = event.get("fact_class")
            fact_index = FACT_CLASS_INDEX.get(fact_class) if isinstance(fact_class, str) else None
            if fact_index is None:
                raise FeatureError(f"public_history.fact_class 未登记：{fact_class!r}")
            block[9] = fact_index / max(1, len(FACT_CLASSES) - 1)
            block[10] = 1.0
            cause = event.get("cause")
            if cause is not None:
                cause_map = _mapping(cause, "public_history.cause")
                block[11] = 1.0
                owner = _seat(cause_map.get("owner"), "public_history.cause.owner")
                block[12 + SEAT_INDEX[owner]] = 1.0
                order = cause_map.get("order")
                block[16] = _count(order, "public_history.cause.order") if order is not None else 0.0
            payload = event.get("payload")
            if payload is not None:
                block[17] = 1.0
                amount_value, count_value, cards_value, hidden_value = _payload_counts(payload)
                block[18] = amount_value
                block[19] = count_value
                block[20] = cards_value
                block[21] = hidden_value
        values.extend(block)
    return values


def _self_count_features(view: Mapping[str, Any]) -> list[float]:
    pairs = _sequence(view.get("self_card_use_counts"), "view.self_card_use_counts")
    known = {"slash": 0, "wine": 1}
    totals = {"slash": 0, "wine": 0}
    other_sum = 0
    other_max = 0
    for index, raw in enumerate(pairs):
        pair = _sequence(raw, f"self_card_use_counts[{index}]")
        if len(pair) != 2:
            raise FeatureError(f"self_card_use_counts[{index}] 必须是 (key, count)")
        key, count = pair
        if not isinstance(key, str):
            raise FeatureError(f"self_card_use_counts[{index}].key 必须是字符串")
        value = _int(count, f"self_card_use_counts[{index}].count")
        if value < 0:
            raise FeatureError(f"self_card_use_counts[{index}].count 必须非负")
        if key in known:
            totals[key] += value
        else:
            other_sum += value
            other_max = max(other_max, value)
    return [
        math.log1p(totals["slash"]),
        math.log1p(totals["wine"]),
        math.log1p(other_sum),
        math.log1p(other_max),
    ]



def derived_distance(view: Mapping[str, Any], source: int, target: int) -> int:
    """从公开视图推导两座之间的当前距离（存活环 + 攻防马；死亡座 = 0）。

    3 人白板的存活环上任意两名存活角色基础距离为 1；进攻马 -1、防御马 +1，下限 1。
    这是公开装备 / 存活可解释的派生量，不是“杀余量”或次数上限；当前合法性仍以引擎
    候选掩码为准。
    """
    mapped_view = _mapping(view, "view")
    players = list(_sequence(mapped_view.get("players"), "view.players"))
    if len(players) != PLAYER_COUNT:
        raise FeatureError(f"距离推导固定 {PLAYER_COUNT} 人，实得 {len(players)} 人")
    mapped_players = [
        _mapping(player, f"view.players[{index}]") for index, player in enumerate(players)
    ]
    source_index = _seat(source, "distance.source", allow_none=False)
    target_index = _seat(target, "distance.target", allow_none=False)
    assert source_index is not None and target_index is not None
    return _distance_after_horses(
        source_index, target_index, _alive_players(mapped_players), mapped_players
    )


def encode_state_features(snapshot: Mapping[str, Any]) -> tuple[float, ...]:
    """把可见查询快照编码成冻结状态向量（``S=1847``）。只读 schema header 与 body.view。"""
    snap = _mapping(snapshot, "snapshot")
    header = _mapping(snap.get("header"), "snapshot.header")
    if header.get("schema_version") != SNAPSHOT_SCHEMA_VERSION:
        raise FeatureError(
            f"快照 schema_version={header.get('schema_version')!r}，"
            f"本编码器只认 {SNAPSHOT_SCHEMA_VERSION}"
        )
    body = _mapping(snap.get("body"), "snapshot.body")
    if body.get("query_kind") != "PLAY_PHASE":
        raise FeatureError(f"特征编码只接收 PLAY_PHASE，实得 {body.get('query_kind')!r}")
    view = _mapping(body.get("view"), "snapshot.body.view")
    players = list(_sequence(view.get("players"), "view.players"))
    if len(players) != PLAYER_COUNT:
        raise FeatureError(f"状态编码固定 {PLAYER_COUNT} 人白板，实得 {len(players)} 人")
    mapped_players = [
        _mapping(player, f"view.players[{index}]") for index, player in enumerate(players)
    ]
    seat = _seat(view.get("seat"), "view.seat", allow_none=False)
    if seat is None:  # pragma: no cover - allow_none=False 已挡住
        raise FeatureError("view.seat 不能为空")
    phase = view.get("phase")
    phase_index = PHASE_INDEX.get(phase) if isinstance(phase, str) else None
    if phase_index is None:
        raise FeatureError(f"view.phase 未登记：{phase!r}")
    turn_seat = _seat(view.get("turn_seat"), "view.turn_seat")
    alive = _alive_players(mapped_players)
    self_identity = mapped_players[seat].get("identity")
    if self_identity is not None and self_identity not in IDENTITY_INDEX:
        raise FeatureError(f"view.players[{seat}].identity 未登记：{self_identity!r}")

    values: list[float] = []

    # 1) 全局 23 维。
    values.extend([1.0 if seat == item else 0.0 for item in range(PLAYER_COUNT)])
    values.extend([1.0 if turn_seat == item else 0.0 for item in SEAT_WITH_NONE])
    values.append(1.0 if turn_seat == seat else 0.0)
    values.extend([1.0 if phase_index == item else 0.0 for item in range(len(PHASES))])
    values.append(1.0 if view.get("variant") == "doudizhu" else 0.0)
    values.append(1.0)
    values.append(_count(view.get("deck_count"), "view.deck_count"))
    history_length = len(_sequence(view.get("public_history"), "view.public_history"))
    values.append(_count(min(history_length, PUBLIC_HISTORY_WINDOW), "history count"))
    public_values, public_total = _public_count_vector(view)
    values.append(math.log1p(public_total))
    values.extend(_self_count_features(view))

    # 2) 每座 35 维（座次 / 身份关系 / 公开数值 / 性别势力 / 公开标记 / 距离）。
    self_range = _attack_range(mapped_players[seat])
    for index, player in enumerate(mapped_players):
        relative = (index - seat) % PLAYER_COUNT
        identity = player.get("identity")
        if identity is not None and identity not in IDENTITY_INDEX:
            raise FeatureError(f"view.players[{index}].identity 未登记：{identity!r}")
        same_side = 1.0 if self_identity is not None and identity == self_identity else 0.0
        opponent = (
            1.0
            if self_identity is not None and identity is not None and identity != self_identity
            else 0.0
        )
        values.extend([1.0 if relative == item else 0.0 for item in range(PLAYER_COUNT)])
        values.append(1.0 if index == seat else 0.0)
        values.extend([1.0 if identity == item else 0.0 for item in IDENTITIES])
        values.extend((same_side, opponent))
        values.append(_signed_log1p(player.get("hp"), "player.hp") / 4.0)
        values.append(_count(player.get("hp_max"), "player.hp_max") / 4.0)
        values.append(1.0 if alive[index] else 0.0)
        values.append(_count(player.get("armor", 0), "player.armor") / 2.0)
        values.append(_count(player.get("hand_count"), "player.hand_count") / 4.0)
        gender = player.get("gender")
        if gender not in GENDER_INDEX:
            raise FeatureError(f"view.players[{index}].gender 未登记：{gender!r}")
        values.extend([1.0 if gender == item else 0.0 for item in GENDERS])
        kingdom = player.get("kingdom")
        if kingdom not in KINGDOM_INDEX:
            raise FeatureError(f"view.players[{index}].kingdom 未登记：{kingdom!r}")
        values.extend([1.0 if kingdom == item else 0.0 for item in KINGDOMS])
        values.append(1.0 if player.get("chained") else 0.0)
        values.append(1.0 if player.get("flipped") else 0.0)
        values.append(1.0 if player.get("wine_active") else 0.0)
        values.append(1.0 if player.get("zhichi_active") else 0.0)
        values.append(_count(len(_sequence(player.get("equip"), "player.equip")), "equip count"))
        values.append(_count(len(_sequence(player.get("judge"), "player.judge")), "judge count"))
        values.append(_count(player.get("hero_zone_count", 0), "player.hero_zone_count"))
        values.append(
            _count(len(_sequence(player.get("sealed_zones"), "player.sealed_zones")), "sealed count")
        )
        values.append(_attack_range(player) / 5.0)
        distance = _distance_after_horses(seat, index, alive, mapped_players)
        values.append(distance / 5.0)
        values.append(
            1.0
            if index != seat and alive[index] and 0 < distance <= self_range
            else 0.0
        )

    # 3) 13 个牌区 × 48 维（手牌 / 共享区 / 逐座装备与判定；顺序不敏感）。
    zone_cards: list[list[Any]] = [
        _sequence(view.get("self_hand"), "view.self_hand"),
        _sequence(view.get("discard"), "view.discard"),
        _sequence(view.get("processing"), "view.processing"),
        _sequence(view.get("revealed"), "view.revealed"),
        _sequence(view.get("deck_top"), "view.deck_top"),
        _sequence(view.get("borrowed_hand"), "view.borrowed_hand"),
        _sequence(view.get("hero_zone_cards"), "view.hero_zone_cards"),
    ]
    zone_cards.extend(_sequence(player.get("equip"), "player.equip") for player in mapped_players)
    zone_cards.extend(_sequence(player.get("judge"), "player.judge") for player in mapped_players)
    for index, cards in enumerate(zone_cards):
        values.extend(_card_multiset_vector(cards, f"card_zone[{index}]"))

    # 4) 7 个区计数（仅公开张数；处理区隐藏牌只以隐藏张数出现）。
    values.extend(
        (
            _count(len(zone_cards[1]), "discard count"),
            _count(len(zone_cards[2]), "processing count"),
            _count(view.get("processing_hidden_count"), "processing_hidden_count"),
            _count(len(zone_cards[3]), "revealed count"),
            _count(len(zone_cards[4]), "deck_top count"),
            _count(len(zone_cards[5]), "borrowed_hand count"),
            _count(len(zone_cards[6]), "hero_zone_cards count"),
        )
    )

    # 5) 公开计数 736 维。
    assert len(public_values) == PUBLIC_COUNT_FEATURE_DIM
    values.extend(public_values)

    # 6) 最近 16 条公开事实 × 22 维（时间序；不足左补零）。
    values.extend(_history_vector(view))

    if len(values) != STATE_FEATURE_DIM:  # pragma: no cover - 维度冻结的自检
        raise FeatureError(f"状态特征维数错误：期望 {STATE_FEATURE_DIM}，实得 {len(values)}")
    return tuple(values)


# ---------------------------------------------------------------------------
# 动作特征
# ---------------------------------------------------------------------------


def _targets_block(raw: Any, label: str) -> tuple[list[float], int]:
    targets = list(_sequence(raw, label))
    if len(targets) > 3:
        raise FeatureError(f"{label} 超过 3 个目标：{targets!r}")
    block = [0.0] * 9
    for position, target in enumerate(targets):
        seat = _seat(target, f"{label}[{position}]", allow_none=False)
        if seat is None:  # pragma: no cover
            raise FeatureError(f"{label} 不能为空")
        block[position * 3 + seat] = 1.0
    return block, len(targets)


def _choices_block(raw: Any, label: str) -> list[float]:
    choices = list(_sequence(raw, label))
    hashes = [0.0] * 8
    for choice in choices:
        hashes[_stable_hash_bucket(str(choice), len(hashes))] += 1.0
    for index, value in enumerate(hashes):
        hashes[index] = math.log1p(value)
    return hashes


def encode_action_features(
    candidate: Mapping[str, Any],
    material_signature: Sequence[int] | None = None,
) -> tuple[float, ...]:
    """把快照 body 的一条规范化候选编码为冻结动作向量（``A=254``）。

    最后两维是候选的公开材料先后计数（log1p 归一化）。调用方必须从快照的
    ``candidate_material_signatures`` 传入；直接编码裸规范化动作时默认 (0, 0)。
    """
    action = _mapping(candidate, "candidate")
    kind = action.get("kind")
    kind_index = ACTION_KIND_INDEX.get(kind) if isinstance(kind, str) else None
    if kind_index is None:
        raise FeatureError(f"候选 kind 未登记：{kind!r}")
    required = ACTION_REQUIRED_FIELDS.get(str(kind))
    if required is not None:
        missing = sorted(field for field in required if field not in action)
        if missing:
            raise FeatureError(
                f"候选 {kind} 缺少字段：{','.join(missing)}"
            )
    values: list[float] = [1.0 if kind_index == index else 0.0 for index in range(len(ACTION_KINDS))]

    card_kinds = {"UseCard", "PlayCard", "Reforge", "SubstituteJudgeCard"}
    card = action.get("card") if kind in card_kinds else None
    if kind in card_kinds and card is None:
        raise FeatureError(f"{kind} 缺少 card")
    primary = [0.0] * CARD_FACE_DIM
    source_cards: list[Any] = []
    if card is not None:
        card_map = _mapping(card, "candidate.card")
        _card_vector(card_map, "candidate.card", primary)
        source_cards = list(
            _sequence(card_map.get("virtual_sources", []), "candidate.card.virtual_sources")
        )
    if len(source_cards) > 2:
        raise FeatureError(
            f"候选虚拟来源 {len(source_cards)} 张，动作特征只冻结了 2 个有序槽位"
        )
    values.extend(primary)
    for slot in range(2):
        slot_values = [0.0] * CARD_FACE_DIM
        if slot < len(source_cards):
            _card_vector(source_cards[slot], f"candidate.card.virtual_sources[{slot}]", slot_values)
        values.extend(slot_values)
    values.append(_count(len(source_cards), "virtual source count"))

    targets_raw = action.get("targets", [])
    target_block, target_count = _targets_block(targets_raw, "candidate.targets")
    values.extend(target_block)
    values.append(_count(target_count, "target count"))

    designations_raw = action.get("designations", [])
    designation_block, designation_count = _targets_block(
        designations_raw, "candidate.designations"
    )
    values.extend(designation_block)
    values.append(_count(designation_count, "designation count"))

    extra_cards: list[Any] = []
    if kind == "DiscardCards":
        extra_cards = list(_sequence(action.get("cards"), "candidate.cards"))
    values.extend(_card_multiset_vector(extra_cards, "candidate.cards"))
    values.append(_count(len(extra_cards), "extra card count"))

    skill_id = action.get("skill_id")
    if skill_id is None:
        values.append(0.0)
        values.extend([0.0] * 8)
    elif isinstance(skill_id, str):
        values.append(1.0)
        hashes = [0.0] * 8
        hashes[_stable_hash_bucket(skill_id, 8)] = 1.0
        values.extend(hashes)
    else:
        raise FeatureError(f"candidate.skill_id 类型不支持：{type(skill_id).__name__}")

    choices = action.get("choices", [])
    choices_hashes = _choices_block(choices, "candidate.choices")
    values.append(_count(len(_sequence(choices, "candidate.choices")), "choices count"))
    values.extend(choices_hashes)

    picks = action.get("picks", [])
    picks_list = list(_sequence(picks, "candidate.picks"))
    picks_sum = 0.0
    for index, value in enumerate(picks_list):
        number = _int(value, f"candidate.picks[{index}]")
        if number < 0:
            raise FeatureError(f"candidate.picks[{index}] 必须非负：{number}")
        picks_sum += number
    values.append(_count(len(picks_list), "picks count"))
    values.append(math.log1p(picks_sum))

    counts = action.get("counts", [])
    counts_list = list(_sequence(counts, "candidate.counts"))
    counts_sum = 0.0
    for index, raw in enumerate(counts_list):
        pair = list(_sequence(raw, f"candidate.counts[{index}]"))
        if len(pair) != 2:
            raise FeatureError(f"candidate.counts[{index}] 必须是 (seat, count)")
        _seat(pair[0], f"candidate.counts[{index}].seat", allow_none=False)
        counts_sum += _int(pair[1], f"candidate.counts[{index}].count")
    values.append(_count(len(counts_list), "counts count"))
    values.append(math.log1p(counts_sum))

    order = action.get("order", [])
    order_list = list(_sequence(order, "candidate.order"))
    split = action.get("split")
    values.append(_count(len(order_list), "order length"))
    values.append(_signed_log1p(split, "candidate.split") if split is not None else 0.0)
    values.append(1.0 if kind == "EndPhase" else 0.0)
    signature = (0, 0) if material_signature is None else tuple(material_signature)
    if len(signature) != 2:
        raise FeatureError(f"材料签名必须是 2 个数：{signature!r}")
    for index, raw in enumerate(signature):
        count = _int(raw, f"material_signature[{index}]")
        if count < 0:
            raise FeatureError(
                f"material_signature[{index}] 必须非负：{count}"
            )
        values.append(_count(count, f"material_before_{index}"))

    if len(values) != ACTION_FEATURE_DIM:  # pragma: no cover - 维度冻结的自检
        raise FeatureError(
            f"动作特征维数错误：期望 {ACTION_FEATURE_DIM}，实得 {len(values)}"
        )
    return tuple(values)


def snapshot_action_features(
    snapshot: Mapping[str, Any],
) -> tuple[tuple[float, ...], ...]:
    """读取快照 body 的候选 + 公开材料签名，编码整组动作特征。"""
    snapshot_map = _mapping(snapshot, "snapshot")
    body = _mapping(snapshot_map.get("body"), "snapshot.body")
    candidates = _sequence(body.get("candidates"), "snapshot.body.candidates")
    signatures = _sequence(
        body.get("candidate_material_signatures"),
        "snapshot.body.candidate_material_signatures",
    )
    if len(candidates) != len(signatures):
        raise FeatureError(
            "快照候选与材料签名数量不一致："
            f"{len(candidates)} != {len(signatures)}"
        )
    return tuple(
        encode_action_features(
            _mapping(candidate, f"snapshot.body.candidates[{index}]"),
            material_signature=_sequence(
                signatures[index],
                f"snapshot.body.candidate_material_signatures[{index}]",
            ),
        )
        for index, candidate in enumerate(candidates)
    )


# ---------------------------------------------------------------------------
# schema 摘要 / 编码器摘要
# ---------------------------------------------------------------------------


def _schema_payload() -> dict[str, Any]:
    return {
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "snapshot_schema_version": SNAPSHOT_SCHEMA_VERSION,
        "state_schema_version": STATE_SCHEMA_VERSION,
        "action_schema_version": ACTION_SCHEMA_VERSION,
        "state_layout": [list(row) for row in STATE_FEATURE_LAYOUT],
        "action_layout": [list(row) for row in ACTION_FEATURE_LAYOUT],
        "card_type_ids": list(CARD_TYPE_IDS),
        "fact_classes": list(FACT_CLASSES),
        "public_history_window": PUBLIC_HISTORY_WINDOW,
    }


FEATURE_SCHEMA_SHA = hashlib.sha256(
    json.dumps(_schema_payload(), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
).hexdigest()
"""状态 + 动作编码 schema 的 sha256（快照 header 的 ``feature_schema_sha`` 入口）。"""

FEATURE_ENCODER_SHA = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
"""本编码器源文件的 sha256（快照 header 的 ``feature_encoder_sha`` 入口）。"""

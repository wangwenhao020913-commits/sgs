"""12,000 局标准白板教师示范采集（ai-neural-pilot 票 03 / spec §4.5）。

采集对象与边界（已签票面）：

- 批次 = 已登记的 ``neural-bc-1``（12,000 副），按副切为 train 10,000 / val 1,000 /
  quality 1,000；每局一个学习座位 = **批次种子序** ``i % 3``（不是切分内序号）；三席均
  冻结 ``ai-v16``，因此学习座位的动作也是真实老师动作。
- 只记录学习座位 ``PLAY_PHASE`` 的**可见查询快照**（票 01 schema v2），并附：
  老师动作的公开候选索引 / 公开候选身份（基础动作 + 2 维公开材料签名）/ 规范化动作 /
  映射路径（direct / conversion）、
  映射校验成功标记；终局归属在校验后的 ``bc_game`` 记录里（result / winners / 每座胜负）。
- 快照是权威；本模块不存特征。特征缓存在 ``bc.py`` 从快照重编码并绑定 sha。
- 所有大件写 D 盘批量根（``storage.DEFAULT_RUN_ROOT``）；默认根不存在即停，不落回
  ``/home`` / C 盘。快照按 split/片写顺序大 JSONL，manifest 记片级条数、字节与 sha256。

正式 12k 采集需用户在实现交卡后单独授权；本模块不自己决定跑不跑。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import multiprocessing
import os
import sys
import tempfile
import time
from collections import Counter, deque
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[2]
for _entry in (ROOT / "src", ROOT / "tools"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))


def _pool_context() -> multiprocessing.context.BaseContext:
    """优先 fork：worker 继承父进程已加载的 v16 版本缓存，避免 forkserver 的并发冻结副本写。"""
    if "fork" in multiprocessing.get_all_start_methods():
        return multiprocessing.get_context("fork")
    return multiprocessing.get_context()

from ai_eval.versions import load_version  # noqa: E402
from sgs.engine import ai_stream  # noqa: E402
from sgs_neural import storage  # noqa: E402
from sgs_neural.features import FEATURE_ENCODER_SHA, FEATURE_SCHEMA_SHA  # noqa: E402
from sgs_neural.participants import outcome_label  # noqa: E402
from sgs_neural.queries import (  # noqa: E402
    SAME_FACE_POLICY_SEMANTIC_V2,
    SAME_FACE_POLICY_STRICT,
    SAME_FACE_POLICY_VERSIONS,
    CandidateError,
    build_candidate_pool,
    candidate_identity_key,
    ensure_no_play_phase_preactivations,
    resolve_teacher_action,
    validate_same_face_policy,
)
from sgs_neural.seeds import (  # noqa: E402
    BC_SPLIT_DEALS,
    BC_SPLIT_NAMES,
    NeuralSeedError,
    bc_ref_run,
    bc_split,
    derive_neural_batch,
)
from sgs_neural.snapshot import SNAPSHOT_SCHEMA_VERSION, build_visible_snapshot, load_snapshot  # noqa: E402
from sgs_neural.whiteboard import whiteboard_deal, whiteboard_engine  # noqa: E402

__all__ = [
    "COLLECTION_SCHEMA_VERSION",
    "DEFAULT_RUN_NAME",
    "DEFAULT_SHARD_GAMES",
    "DEFAULT_WORKERS",
    "DIAGNOSTIC_SPLIT",
    "RECORD_SCHEMA_VERSION",
    "TEACHER_POLICY_VERSION",
    "TEACHER_REF",
    "CollectionError",
    "CollectionPlan",
    "DRAW_REASONS",
    "DecisionInfo",
    "GameRecordInfo",
    "GameSpec",
    "RecordError",
    "ShardSpec",
    "SplitSpec",
    "build_collection_plan",
    "build_decision_record",
    "build_game_record",
    "collect_dataset",
    "collect_game",
    "collection_same_face_policy",
    "collect_shard",
    "data_sha256",
    "load_collection_manifest",
    "outcome_record",
    "role_position",
    "run_bounded_tasks",
    "seed_digest",
    "validate_collection_manifest",
    "WINNER_REASONS",
    "validate_decision_record",
    "validate_outcome_contract",
    "validate_game_record",
    "verify_collection_files",
    "whiteboard_facts",
]

COLLECTION_SCHEMA_VERSION = 2
RECORD_SCHEMA_VERSION = 2
TEACHER_REF = "ai-v16"
TEACHER_POLICY_VERSION = "v16-teacher"
DEFAULT_RUN_NAME = "neural-bc-1"
DEFAULT_SHARD_GAMES = 250
DEFAULT_WORKERS = 8

_MANIFEST_STATUS_COMPLETE = "complete"

_GAME_RECORD_FIELDS = frozenset(
    {
        "kind",
        "schema_version",
        "game_seed",
        "game_index",
        "split",
        "split_index",
        "learning_seat",
        "role",
        "position",
        "whiteboard",
        "seat_roles",
        "seat_positions",
        "outcome",
        "learning_decisions",
        "queries_by_kind",
        "teacher_version",
        "policy_version",
        "wall_seconds",
        "error",
    }
)
_DECISION_RECORD_FIELDS = frozenset(
    {
        "kind",
        "schema_version",
        "game_seed",
        "game_index",
        "split",
        "split_index",
        "learning_seat",
        "role",
        "position",
        "decision_index",
        "seq",
        "snapshot",
        "teacher",
    }
)
_TEACHER_FIELDS = frozenset({"index", "key", "action", "via", "candidate_count", "mapping_ok"})
_OUTCOME_FIELDS = frozenset({"result", "winners", "side", "reason", "seat_outcomes"})
_WHITEBOARD_FIELDS = frozenset({"seed", "landlord_seat", "sides", "seats", "deck_profile"})

_SPLIT_SET = frozenset(BC_SPLIT_NAMES)
DIAGNOSTIC_SPLIT = "stress"
"""非登记诊断记录专用 split。正式校验默认拒绝；只有显式诊断调用可接纳。"""


def _split_allowed(split: str, *, allow_diagnostic_split: bool) -> bool:
    """正式 split 严格受限；诊断 split 必须由调用方逐次显式放行。"""
    return split in _SPLIT_SET or (
        allow_diagnostic_split and split == DIAGNOSTIC_SPLIT
    )


_ROLES = frozenset({"landlord", "farmer"})
_POSITIONS = frozenset({"landlord", "first_farmer", "second_farmer"})
DRAW_REASONS = frozenset({"both_decks_empty", "round_limit", "no_survivor"})
WINNER_REASONS = frozenset({"landlord_dead", "peasants_dead"})


class CollectionError(RuntimeError):
    """采集 / 记录校验 / 预算门失败（fail-closed）。"""


class RecordError(CollectionError):
    """JSONL 记录不符合票 03 的封闭 schema。"""


@dataclass(frozen=True)
class GameSpec:
    seed: int
    game_index: int
    split: str
    split_index: int
    learning_seat: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "game_index": self.game_index,
            "split": self.split,
            "split_index": self.split_index,
            "learning_seat": self.learning_seat,
        }


@dataclass(frozen=True)
class ShardSpec:
    split: str
    shard_index: int
    path: str
    games: tuple[GameSpec, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "split": self.split,
            "shard_index": self.shard_index,
            "path": self.path,
            "games": [game.to_dict() for game in self.games],
        }


@dataclass(frozen=True)
class SplitSpec:
    name: str
    seeds: tuple[int, ...]
    games: tuple[GameSpec, ...]
    shards: tuple[ShardSpec, ...]


@dataclass(frozen=True)
class CollectionPlan:
    batch_name: str
    batch_deals: int
    batch_sha256: str
    shard_games: int
    splits: Mapping[str, SplitSpec]

    def all_shards(self) -> tuple[ShardSpec, ...]:
        return tuple(
            shard
            for name in BC_SPLIT_NAMES
            for shard in self.splits[name].shards
        )


@dataclass(frozen=True)
class DecisionInfo:
    """校验后的学习座位决策（纯 Python 面，给 bc.py 重编码 / 多数类 / 评测用）。

    ``teacher_key`` / ``candidate_keys`` 是公开候选身份（基础动作 + 2 维公开材料签名）。
    """

    game_seed: int
    game_index: int
    split: str
    split_index: int
    learning_seat: int
    role: str
    position: str
    decision_index: int
    seq: int
    teacher_index: int
    teacher_key: str
    candidate_keys: tuple[str, ...]
    candidate_kinds: tuple[str, ...]
    candidate_targets: tuple[tuple[int, ...], ...]

    @property
    def candidate_count(self) -> int:
        return len(self.candidate_keys)

    @property
    def single_candidate(self) -> bool:
        return self.candidate_count == 1


@dataclass(frozen=True)
class GameRecordInfo:
    game_seed: int
    game_index: int
    split: str
    split_index: int
    learning_seat: int
    role: str
    position: str
    landlord_seat: int
    seat_roles: tuple[str, ...]
    seat_positions: tuple[str, ...]
    seat_outcomes: tuple[str, ...]
    learning_decisions: int


def seed_digest(seeds: Iterable[int]) -> str:
    """与 ``seeds.py`` 同一口径：排序后每行一个种子 + 换行，sha256。"""
    text = "".join(f"{int(seed)}\n" for seed in sorted(int(seed) for seed in seeds))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def role_position(seat: int, landlord_seat: int) -> str:
    """座位 → 角色位置（地主 / 先手农民 / 后手农民）。"""
    for value in (seat, landlord_seat):
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 3:
            raise CollectionError(f"座位必须是 0/1/2：{value!r}")
    if seat == landlord_seat:
        return "landlord"
    delta = (seat - landlord_seat) % 3
    if delta == 1:
        return "first_farmer"
    if delta == 2:
        return "second_farmer"
    raise CollectionError(f"无法确定角色位置：seat={seat} landlord={landlord_seat}")


def whiteboard_facts(seed: int) -> dict[str, Any]:
    """一局白板事实：WhiteboardDeal 字典 + 三座角色 / 角色位置（只由 seed 派生）。"""
    deal = whiteboard_deal(seed)
    whiteboard = deal.to_dict()
    sides = whiteboard["sides"]
    landlord = int(whiteboard["landlord_seat"])
    if len(sides) != 3 or sides.count("enemy") != 1:
        raise CollectionError(f"seed={seed} 的斗地主身份不是一地主两农民：{sides!r}")
    seat_roles = tuple("landlord" if side == "enemy" else "farmer" for side in sides)
    seat_positions = tuple(role_position(seat, landlord) for seat in range(3))
    return {
        "whiteboard": whiteboard,
        "landlord_seat": landlord,
        "seat_roles": seat_roles,
        "seat_positions": seat_positions,
    }


def outcome_record(outcome: Any) -> dict[str, Any]:
    """终局 → JSON 记录；缺少 / 未终局 / 未知 result 一律 fail-closed。"""
    if outcome is None:
        raise CollectionError("游戏未产生 Outcome；错误不能当平局")
    result = str(getattr(outcome, "result", ""))
    if result not in {"winner", "draw"}:
        raise CollectionError(f"未知的 Outcome.result：{result!r}")
    seats = 3
    seat_outcomes = [outcome_label(outcome, seat) for seat in range(seats)]
    if any(label not in {"win", "loss", "draw"} for label in seat_outcomes):
        raise CollectionError(f"终局座位结果未完成：{seat_outcomes!r}")
    winners = [int(seat) for seat in getattr(outcome, "winners", ())]
    if winners != sorted(set(winners)):
        raise CollectionError(f"winner 座位必须有序且不重复：{winners!r}")
    side = getattr(outcome, "side", None)
    side_value = getattr(side, "value", side)
    side_text = None if side_value is None else str(side_value)
    reason = getattr(outcome, "reason", "")
    if not isinstance(reason, str) or not reason:
        raise CollectionError(f"终局必须有非空 reason：{reason!r}")
    if result == "draw":
        if winners:
            raise CollectionError(f"draw 终局不能带 winners：{winners!r}")
        if side_text is not None:
            raise CollectionError(f"draw 终局不能带获胜阵营 side：{side_text!r}")
        if reason not in DRAW_REASONS:
            raise CollectionError(f"draw 终局的 reason 不在闭集：{reason!r}")
        if seat_outcomes != ["draw", "draw", "draw"]:
            raise CollectionError(f"draw 终局的三座结果必须全是 draw：{seat_outcomes!r}")
    else:
        if not winners:
            raise CollectionError("winner 终局没有 winners")
        if sum(1 for label in seat_outcomes if label == "win") != len(winners):
            raise CollectionError("winner 终局的 seat_outcomes 与 winners 数量不一致")
        if side_text not in {"ally", "enemy"}:
            raise CollectionError(f"winner 终局 side 必须是 ally / enemy：{side_text!r}")
        if side_text == "enemy" and len(winners) != 1:
            raise CollectionError(f"地主胜必须恰有 1 个获胜座位：{winners!r}")
        if side_text == "ally" and len(winners) != 2:
            raise CollectionError(f"农民胜必须恰有 2 个获胜座位：{winners!r}")
        expected_labels = [
            "win" if seat in winners else "loss" for seat in range(3)
        ]
        if seat_outcomes != expected_labels:
            raise CollectionError(
                f"winner 终局的三座结果与获胜座位不一致：{seat_outcomes!r} != {expected_labels!r}"
            )
        expected_reason = "landlord_dead" if side_text == "ally" else "peasants_dead"
        if reason != expected_reason:
            raise CollectionError(
                f"winner 终局的 reason 与 side 不一致：{reason!r} / {side_text!r}"
            )
    return {
        "result": result,
        "winners": winners,
        "side": side_text,
        "reason": reason,
        "seat_outcomes": seat_outcomes,
    }


def validate_outcome_contract(
    outcome: Mapping[str, Any],
    *,
    sides: Sequence[str],
    landlord_seat: int,
) -> tuple[str, ...]:
    """严格终局契约（采集记录与配对参照共用）。

    除了通用 result / winners / side / reason / 三座结果检查外，必须按当前白板的
    地主 / 农民身份核对获胜座位集合；三座同胜、draw 带 side 或错误 reason 一律拒绝。
    """
    if not isinstance(outcome, Mapping):
        raise RecordError("outcome 必须是对象")
    if (
        not isinstance(sides, Sequence)
        or isinstance(sides, (str, bytes))
        or len(sides) != 3
        or sorted(sides) != ["ally", "ally", "enemy"]
    ):
        raise RecordError(f"whiteboard.sides 必须是两 ally 一 enemy：{sides!r}")
    if (
        isinstance(landlord_seat, bool)
        or not isinstance(landlord_seat, int)
        or not 0 <= landlord_seat < 3
        or sides[landlord_seat] != "enemy"
    ):
        raise RecordError(f"landlord_seat 非法：{landlord_seat!r}")
    result = outcome.get("result")
    if result not in {"winner", "draw"}:
        raise RecordError(f"未知 outcome.result：{result!r}")
    winners = outcome.get("winners")
    if (
        not isinstance(winners, list)
        or any(
            isinstance(seat, bool)
            or not isinstance(seat, int)
            or not 0 <= seat < 3
            for seat in winners
        )
        or winners != sorted(set(winners))
    ):
        raise RecordError(f"outcome.winners 非法（须有序、不重复、0..2）：{winners!r}")
    side = outcome.get("side")
    if side is not None and side not in {"ally", "enemy"}:
        raise RecordError(f"outcome.side 非法：{side!r}")
    reason = outcome.get("reason")
    if not isinstance(reason, str) or not reason:
        raise RecordError(f"outcome.reason 必须是非空字符串：{reason!r}")
    seat_outcomes = outcome.get("seat_outcomes")
    if (
        not isinstance(seat_outcomes, list)
        or len(seat_outcomes) != 3
        or any(label not in {"win", "loss", "draw"} for label in seat_outcomes)
    ):
        raise RecordError("outcome.seat_outcomes 必须是三座 win / loss / draw")
    enemy_seats = [seat for seat, value in enumerate(sides) if value == "enemy"]
    ally_seats = [seat for seat, value in enumerate(sides) if value == "ally"]
    if result == "draw":
        if winners:
            raise RecordError("draw 终局不能有 winners")
        if side is not None:
            raise RecordError(f"draw 终局不能带获胜阵营 side：{side!r}")
        if reason not in DRAW_REASONS:
            raise RecordError(f"draw 终局的 reason 不在闭集：{reason!r}")
        expected_outcomes = ["draw", "draw", "draw"]
    else:
        if not winners:
            raise RecordError("winner 终局必须有 winners")
        if side == "enemy":
            if winners != enemy_seats or reason != "peasants_dead":
                raise RecordError(
                    f"地主胜的 winners / reason 非法：{winners!r} / {reason!r}"
                )
        elif side == "ally":
            if winners != ally_seats or reason != "landlord_dead":
                raise RecordError(
                    f"农民胜的 winners / reason 非法：{winners!r} / {reason!r}"
                )
        else:
            raise RecordError(f"winner 终局 side 必须是 ally / enemy：{side!r}")
        expected_outcomes = [
            "win" if seat in winners else "loss" for seat in range(3)
        ]
    if seat_outcomes != expected_outcomes:
        raise RecordError("outcome.seat_outcomes 与 result / winners 不一致")
    return tuple(seat_outcomes)


# ---------------------------------------------------------------------------
# 计划：已登记批次 → split / game / shard
# ---------------------------------------------------------------------------


def build_collection_plan(
    *, batch_name: str = "neural-bc-1", shard_games: int = DEFAULT_SHARD_GAMES
) -> CollectionPlan:
    """按已登记 ``neural-bc-1`` 生成 12k / 按副切分 / 每局学习座位 / 分片计划。"""
    if batch_name != "neural-bc-1":
        raise CollectionError(
            f"票 03 只采已登记的 neural-bc-1；拒绝 {batch_name!r}"
        )
    if isinstance(shard_games, bool) or not isinstance(shard_games, int) or shard_games < 1:
        raise CollectionError(f"shard_games 必须是正整数：{shard_games!r}")
    try:
        batch = derive_neural_batch(batch_name)
        split = bc_split()
    except NeuralSeedError as error:
        raise CollectionError(str(error)) from error
    ordered = tuple(batch.seeds)
    if tuple(sorted(ordered)) != ordered or len(set(ordered)) != len(ordered):
        raise CollectionError("neural-bc-1 的登记种子不是唯一且已排序")
    if tuple(seed for name in BC_SPLIT_NAMES for seed in split[name]) != ordered:
        raise CollectionError("bc_split() 与 neural-bc-1 登记种子序不一致")
    if {name: len(split[name]) for name in BC_SPLIT_NAMES} != dict(BC_SPLIT_DEALS):
        raise CollectionError("bc_split() 的副数与登记不符")
    positions = {seed: index for index, seed in enumerate(ordered)}
    result: dict[str, SplitSpec] = {}
    for name in BC_SPLIT_NAMES:
        seeds = tuple(split[name])
        games = tuple(
            GameSpec(
                seed=seed,
                game_index=positions[seed],
                split=name,
                split_index=split_index,
                learning_seat=positions[seed] % 3,
            )
            for split_index, seed in enumerate(seeds)
        )
        shards = tuple(
            ShardSpec(
                split=name,
                shard_index=shard_index,
                path=f"snapshots/{name}/shard-{shard_index:05d}.jsonl",
                games=games[start : start + shard_games],
            )
            for shard_index, start in enumerate(range(0, len(games), shard_games))
        )
        result[name] = SplitSpec(
            name=name, seeds=seeds, games=games, shards=shards
        )
    return CollectionPlan(
        batch_name=batch.name,
        batch_deals=batch.deals,
        batch_sha256=batch.sha256,
        shard_games=shard_games,
        splits=result,
    )


# ---------------------------------------------------------------------------
# 记录构造 / 封闭 schema 校验
# ---------------------------------------------------------------------------


def _require_int(value: Any, label: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise RecordError(f"{label} 必须是 ≥{minimum} 的整数：{value!r}")
    return value


def _require_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise RecordError(f"{label} 必须是非空字符串：{value!r}")
    return value


def _require_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RecordError(f"{label} 必须是数值：{value!r}")
    number = float(value)
    if not number >= 0.0 or number == float("inf"):
        raise RecordError(f"{label} 必须是非负有限数：{value!r}")
    return number


def _require_fields(record: Any, allowed: frozenset[str], label: str) -> Mapping[str, Any]:
    if not isinstance(record, Mapping):
        raise RecordError(f"{label} 必须是对象，实得 {type(record).__name__}")
    keys = set(record)
    unknown = sorted(keys - allowed)
    missing = sorted(allowed - keys)
    if unknown or missing:
        raise RecordError(f"{label} 字段不在封闭枚举里：未知={unknown} 缺={missing}")
    return record


def canonical_candidate_key(candidate: Mapping[str, Any]) -> str:
    """快照里的规范化候选 dict → 基础动作 canonical JSON。

    公开候选身份还要叠加 ``candidate_identity_key`` 的 2 维材料签名。
    """
    return json.dumps(candidate, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _landlord_from_view(view: Mapping[str, Any]) -> int:
    players = view.get("players")
    if not isinstance(players, list) or len(players) != 3:
        raise RecordError("快照 view.players 必须是三座")
    landlords: list[int] = []
    for player in players:
        if not isinstance(player, Mapping):
            raise RecordError("快照 view.players 的元素必须是对象")
        if player.get("identity") == "enemy":
            landlords.append(_require_int(player.get("seat"), "view.players.seat"))
    if len(landlords) != 1:
        raise RecordError(f"快照里必须恰有一个地主（enemy），实得 {landlords!r}")
    return landlords[0]


def build_decision_record(
    *,
    spec: GameSpec,
    decision_index: int,
    snapshot: Mapping[str, Any],
    teacher_index: int,
    teacher_key: str,
    teacher_action: Mapping[str, Any],
    mapping_via: str,
    candidate_count: int,
    role: str,
    position: str,
) -> dict[str, Any]:
    header = snapshot["header"]
    return {
        "kind": "bc_decision",
        "schema_version": RECORD_SCHEMA_VERSION,
        "game_seed": int(spec.seed),
        "game_index": int(spec.game_index),
        "split": spec.split,
        "split_index": int(spec.split_index),
        "learning_seat": int(spec.learning_seat),
        "role": role,
        "position": position,
        "decision_index": int(decision_index),
        "seq": int(header["seq"]),
        "snapshot": snapshot,
        "teacher": {
            "index": int(teacher_index),
            "key": str(teacher_key),
            "action": dict(teacher_action),
            "via": str(mapping_via),
            "candidate_count": int(candidate_count),
            "mapping_ok": True,
        },
    }


def build_game_record(
    *,
    spec: GameSpec,
    whiteboard: Mapping[str, Any],
    seat_roles: Sequence[str],
    seat_positions: Sequence[str],
    outcome: Mapping[str, Any],
    learning_decisions: int,
    queries_by_kind: Mapping[str, int],
    wall_seconds: float,
    teacher_ref: str = TEACHER_REF,
    policy_version: str = TEACHER_POLICY_VERSION,
) -> dict[str, Any]:
    return {
        "kind": "bc_game",
        "schema_version": RECORD_SCHEMA_VERSION,
        "game_seed": int(spec.seed),
        "game_index": int(spec.game_index),
        "split": spec.split,
        "split_index": int(spec.split_index),
        "learning_seat": int(spec.learning_seat),
        "role": seat_roles[spec.learning_seat],
        "position": seat_positions[spec.learning_seat],
        "whiteboard": dict(whiteboard),
        "seat_roles": list(seat_roles),
        "seat_positions": list(seat_positions),
        "outcome": dict(outcome),
        "learning_decisions": int(learning_decisions),
        "queries_by_kind": dict(sorted(queries_by_kind.items())),
        "teacher_version": teacher_ref,
        "policy_version": policy_version,
        "wall_seconds": round(float(wall_seconds), 6),
        "error": None,
    }


def validate_decision_record(
    record: Mapping[str, Any],
    *,
    check_snapshot: bool = True,
    expected_same_face_policy: str | None = None,
    allow_diagnostic_split: bool = False,
) -> DecisionInfo:
    """校验 ``bc_decision`` 的封闭字段、快照绑定与老师标签映射；返回轻量视图。

    传入 ``expected_same_face_policy`` 时，还要求快照 header 的 environment 记录了同一
    策略版本，防止采集 / 缓存 / 质量读到跨策略记录。
    """
    record = _require_fields(record, _DECISION_RECORD_FIELDS, "bc_decision")
    if record["kind"] != "bc_decision":
        raise RecordError(f"不是 bc_decision：{record['kind']!r}")
    if record["schema_version"] != RECORD_SCHEMA_VERSION:
        raise RecordError(f"bc_decision schema 版本不符：{record['schema_version']!r}")
    split = _require_str(record["split"], "split")
    if not _split_allowed(split, allow_diagnostic_split=allow_diagnostic_split):
        raise RecordError(f"未知 split：{split!r}")
    game_seed = _require_int(record["game_seed"], "game_seed")
    game_index = _require_int(record["game_index"], "game_index")
    split_index = _require_int(record["split_index"], "split_index")
    learning_seat = _require_int(record["learning_seat"], "learning_seat")
    if learning_seat >= 3:
        raise RecordError(f"learning_seat 越界：{learning_seat!r}")
    if learning_seat != game_index % 3:
        raise RecordError(
            f"learning_seat 必须等于 game_index % 3：seat={learning_seat} "
            f"game_index={game_index}"
        )
    role = _require_str(record["role"], "role")
    position = _require_str(record["position"], "position")
    if role not in _ROLES or position not in _POSITIONS:
        raise RecordError(f"role / position 未登记：{role!r} / {position!r}")
    decision_index = _require_int(record["decision_index"], "decision_index")
    seq = _require_int(record["seq"], "seq")
    snapshot = record["snapshot"]
    if not isinstance(snapshot, Mapping) or "header" not in snapshot or "body" not in snapshot:
        raise RecordError("snapshot 必须含 header / body")
    if check_snapshot:
        snapshot = load_snapshot(snapshot)
    header = snapshot["header"]
    body = snapshot["body"]
    if not isinstance(header, Mapping) or not isinstance(body, Mapping):
        raise RecordError("snapshot.header / body 必须是对象")
    if expected_same_face_policy is not None:
        expected_policy = validate_same_face_policy(expected_same_face_policy)
        environment = header.get("environment")
        if not isinstance(environment, Mapping):
            raise RecordError("snapshot.header.environment 必须是对象")
        actual_policy = environment.get("same_face_policy")
        if actual_policy != expected_policy:
            raise RecordError(
                "决策快照的 same_face_policy 与 collection manifest 不一致："
                f"{actual_policy!r} != {expected_policy!r}"
            )
    if header.get("game_seed") != game_seed:
        raise RecordError("snapshot.header.game_seed 与记录不一致")
    if header.get("learning_seat") != learning_seat:
        raise RecordError("snapshot.header.learning_seat 与记录不一致")
    if header.get("query_kind") != "PLAY_PHASE":
        raise RecordError("bc_decision 只收 PLAY_PHASE 快照")
    if header.get("actor") != learning_seat:
        raise RecordError("bc_decision 的 actor 必须是学习座位")
    if header.get("seq") != seq:
        raise RecordError("bc_decision 的 seq 与快照不一致")
    if header.get("role") != role:
        raise RecordError("bc_decision 的 role 与快照不一致")
    candidates = body.get("candidates")
    mask = body.get("candidate_mask")
    signatures = body.get("candidate_material_signatures")
    if not isinstance(candidates, list) or not candidates:
        raise RecordError("快照候选不能为空")
    if (
        not isinstance(signatures, list)
        or len(signatures) != len(candidates)
        or any(
            not isinstance(signature, list)
            or len(signature) != 2
            or any(
                isinstance(value, bool) or not isinstance(value, int) or value < 0
                for value in signature
            )
            for signature in signatures
        )
    ):
        raise RecordError("快照候选必须带同长、两个非负整数的材料签名")
    if not isinstance(mask, list) or len(mask) != len(candidates) or not all(
        item is True for item in mask
    ):
        raise RecordError("快照 candidate_mask 必须是同长全真")
    view = body.get("view")
    if not isinstance(view, Mapping):
        raise RecordError("快照 body.view 缺失")
    landlord = _landlord_from_view(view)
    if position != role_position(learning_seat, landlord):
        raise RecordError(
            f"position 与快照身份不一致：{position!r}，"
            f"learning_seat={learning_seat} landlord={landlord}"
        )
    expected_role = "landlord" if learning_seat == landlord else "farmer"
    if role != expected_role:
        raise RecordError(f"role 与快照身份不一致：{role!r}，期望 {expected_role!r}")
    teacher = record["teacher"]
    teacher = _require_fields(teacher, _TEACHER_FIELDS, "bc_decision.teacher")
    teacher_index = _require_int(teacher["index"], "teacher.index")
    if teacher_index >= len(candidates):
        raise RecordError("teacher.index 越界")
    teacher_key = _require_str(teacher["key"], "teacher.key")
    teacher_action = teacher["action"]
    if not isinstance(teacher_action, Mapping):
        raise RecordError("teacher.action 必须是对象")
    if teacher_action != candidates[teacher_index]:
        raise RecordError("teacher.action 与快照候选不一致")
    candidate_keys = tuple(
        candidate_identity_key(canonical_candidate_key(item), signature)
        for item, signature in zip(candidates, signatures, strict=True)
    )
    if teacher_key != candidate_keys[teacher_index]:
        raise RecordError("teacher.key 与快照候选的公开身份不一致")
    if teacher["candidate_count"] != len(candidates):
        raise RecordError("teacher.candidate_count 与快照候选数不一致")
    if teacher["mapping_ok"] is not True:
        raise RecordError("teacher.mapping_ok 不是 true")
    if teacher["via"] not in {"direct", "conversion"}:
        raise RecordError(f"未登记的 teacher.via：{teacher['via']!r}")
    kinds = tuple(str(item.get("kind")) for item in candidates)
    targets = tuple(
        tuple(int(value) for value in (item.get("targets") or ()))
        if isinstance(item.get("targets"), list)
        else ()
        for item in candidates
    )
    return DecisionInfo(
        game_seed=game_seed,
        game_index=game_index,
        split=split,
        split_index=split_index,
        learning_seat=learning_seat,
        role=role,
        position=position,
        decision_index=decision_index,
        seq=seq,
        teacher_index=teacher_index,
        teacher_key=teacher_key,
        candidate_keys=candidate_keys,
        candidate_kinds=kinds,
        candidate_targets=targets,
    )


def validate_game_record(
    record: Mapping[str, Any], *, allow_diagnostic_split: bool = False
) -> GameRecordInfo:
    """校验 ``bc_game``：白板身份、角色位置、终局三座一致，error 不能混进终局。"""
    record = _require_fields(record, _GAME_RECORD_FIELDS, "bc_game")
    if record["kind"] != "bc_game":
        raise RecordError(f"不是 bc_game：{record['kind']!r}")
    if record["schema_version"] != RECORD_SCHEMA_VERSION:
        raise RecordError(f"bc_game schema 版本不符：{record['schema_version']!r}")
    split = _require_str(record["split"], "split")
    if not _split_allowed(split, allow_diagnostic_split=allow_diagnostic_split):
        raise RecordError(f"未知 split：{split!r}")
    game_seed = _require_int(record["game_seed"], "game_seed")
    game_index = _require_int(record["game_index"], "game_index")
    split_index = _require_int(record["split_index"], "split_index")
    learning_seat = _require_int(record["learning_seat"], "learning_seat")
    if learning_seat >= 3 or learning_seat != game_index % 3:
        raise RecordError("bc_game 的 learning_seat / game_index 不一致")
    whiteboard = _require_fields(record["whiteboard"], _WHITEBOARD_FIELDS, "whiteboard")
    if whiteboard["seed"] != game_seed:
        raise RecordError("whiteboard.seed 与 game_seed 不一致")
    landlord = _require_int(whiteboard["landlord_seat"], "whiteboard.landlord_seat")
    if landlord >= 3:
        raise RecordError("whiteboard.landlord_seat 越界")
    sides = whiteboard["sides"]
    if (
        not isinstance(sides, list)
        or len(sides) != 3
        or sorted(sides) != ["ally", "ally", "enemy"]
    ):
        raise RecordError(f"whiteboard.sides 必须是两 ally 一 enemy：{sides!r}")
    if sides[landlord] != "enemy":
        raise RecordError("whiteboard.landlord_seat 不是 enemy 座位")
    seat_roles = tuple("landlord" if side == "enemy" else "farmer" for side in sides)
    seat_positions = tuple(role_position(seat, landlord) for seat in range(3))
    if tuple(record["seat_roles"]) != seat_roles:
        raise RecordError("bc_game.seat_roles 与 whiteboard.sides 不一致")
    if tuple(record["seat_positions"]) != seat_positions:
        raise RecordError("bc_game.seat_positions 与地主座位不一致")
    if record["role"] != seat_roles[learning_seat]:
        raise RecordError("bc_game.role 与学习座位身份不一致")
    if record["position"] != seat_positions[learning_seat]:
        raise RecordError("bc_game.position 与学习座位位置不一致")
    outcome = _require_fields(record["outcome"], _OUTCOME_FIELDS, "bc_game.outcome")
    seat_outcomes = validate_outcome_contract(
        outcome, sides=sides, landlord_seat=landlord
    )
    if record["error"] is not None:
        raise RecordError(f"错误记录不能当成终局：{record['error']!r}")
    learning_decisions = _require_int(
        record["learning_decisions"], "learning_decisions"
    )
    queries = record["queries_by_kind"]
    if not isinstance(queries, Mapping):
        raise RecordError("queries_by_kind 必须是对象")
    for key, value in queries.items():
        if not isinstance(key, str) or not key:
            raise RecordError(f"queries_by_kind 键非法：{key!r}")
        _require_int(value, f"queries_by_kind[{key!r}]")
    _require_str(record["teacher_version"], "teacher_version")
    _require_str(record["policy_version"], "policy_version")
    _require_number(record["wall_seconds"], "wall_seconds")
    return GameRecordInfo(
        game_seed=game_seed,
        game_index=game_index,
        split=split,
        split_index=split_index,
        learning_seat=learning_seat,
        role=record["role"],
        position=record["position"],
        landlord_seat=landlord,
        seat_roles=seat_roles,
        seat_positions=seat_positions,
        seat_outcomes=tuple(seat_outcomes),
        learning_decisions=learning_decisions,
    )


# ---------------------------------------------------------------------------
# 一局采集（同一条 v16 玩家实例回答该座位所有询问，保证三席全 v16）
# ---------------------------------------------------------------------------


class _NeverRespond:
    def respond(self, query: Any) -> Any:  # pragma: no cover - stop_when 先截停
        raise AssertionError(f"引擎不应直接询问占位参与者：{query!r}")


def collect_game(
    spec: GameSpec,
    *,
    teacher_version: Any,
    teacher_ref: str = TEACHER_REF,
    code_commit: str | None = None,
    environment: Mapping[str, Any] | None = None,
    feature_encoder_sha: str = FEATURE_ENCODER_SHA,
    feature_schema_sha: str = FEATURE_SCHEMA_SHA,
    policy_version: str = TEACHER_POLICY_VERSION,
    same_face_policy: str = SAME_FACE_POLICY_STRICT,
    allow_diagnostic_split: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """跑一局三席 v16 的白板局，返回（仅学习座位 PLAY_PHASE 的决策记录, 局记录）。

    同一座位的 v16 实例回答该座位**所有**询问（含非 PLAY 响应），所以学习座位拿到的
    仍是完整三席 v16 的真实老师动作，不是“另起一个只看出牌”的伪老师。

    ``allow_diagnostic_split=True`` 只供非登记压力 / 诊断 worker 显式放行
    ``DIAGNOSTIC_SPLIT``；正式采集与默认调用仍只接受 train / val / quality。
    """
    if spec.learning_seat != spec.game_index % 3:
        raise CollectionError(
            f"学习座位与 game_index % 3 不一致：{spec.learning_seat} / {spec.game_index}"
        )
    same_face_policy = validate_same_face_policy(same_face_policy)
    decision_environment = dict(environment or {})
    declared_policy = decision_environment.get("same_face_policy")
    if declared_policy is not None and declared_policy != same_face_policy:
        raise CollectionError(
            f"environment.same_face_policy={declared_policy!r} 与采集参数 "
            f"{same_face_policy!r} 不一致"
        )
    decision_environment["same_face_policy"] = same_face_policy
    facts = whiteboard_facts(spec.seed)
    seat_roles = facts["seat_roles"]
    seat_positions = facts["seat_positions"]
    role = seat_roles[spec.learning_seat]
    position = seat_positions[spec.learning_seat]
    engine = whiteboard_engine(spec.seed)
    teachers = tuple(
        teacher_version.player_class(ai_stream(spec.seed, seat)) for seat in range(3)
    )
    unused = tuple(_NeverRespond() for _ in range(3))
    decisions: list[dict[str, Any]] = []
    queries_by_kind: Counter[str] = Counter()
    decision_index = 0
    started = time.perf_counter()
    while not engine.finished:
        if engine.pending is None:
            engine.run(
                unused,
                stop_when=lambda: engine.pending is not None or engine.finished,
            )
            continue
        query = engine.pending
        kind = str(query.kind)
        queries_by_kind[kind] += 1
        if kind == "PLAY_PHASE":
            ensure_no_play_phase_preactivations(query, seed=spec.seed)
        teacher = teachers[query.actor]
        if kind == "PLAY_PHASE" and query.actor == spec.learning_seat:
            pool = build_candidate_pool(
                query,
                seed=spec.seed,
                learning_seat=spec.learning_seat,
                engine=engine,
                same_face_policy=same_face_policy,
            )
            action = teacher.respond(query)
            mapping = resolve_teacher_action(pool, query, action, engine=engine)
            candidate = pool.candidates[mapping.index]
            if mapping.key != candidate.key:
                raise CollectionError(
                    f"老师映射 key 与候选不一致（seed={spec.seed} seq={query.seq}）："
                    f"{mapping.key} / {candidate.key}"
                )
            snapshot = build_visible_snapshot(
                query,
                seed=spec.seed,
                learning_seat=spec.learning_seat,
                candidate_pool=pool,
                teacher_version=teacher_ref,
                policy_version=policy_version,
                code_commit=code_commit,
                environment=decision_environment,
                feature_encoder_sha=feature_encoder_sha,
                feature_schema_sha=feature_schema_sha,
            )
            decision = build_decision_record(
                spec=spec,
                decision_index=decision_index,
                snapshot=snapshot,
                teacher_index=mapping.index,
                teacher_key=mapping.key,
                teacher_action=candidate.normalized,
                mapping_via=mapping.via,
                candidate_count=len(pool),
                role=role,
                position=position,
            )
            validate_decision_record(
                decision,
                check_snapshot=False,
                expected_same_face_policy=same_face_policy,
                allow_diagnostic_split=allow_diagnostic_split,
            )
            decisions.append(decision)
            decision_index += 1
            engine.submit(action)
        else:
            engine.submit(teacher.respond(query))
    if not engine.finished or engine.pending_outcome is None:
        raise CollectionError(
            f"游戏结束后没有终局（seed={spec.seed}）：finished={engine.finished} "
            f"outcome={engine.pending_outcome!r}"
        )
    outcome = outcome_record(engine.pending_outcome)
    game = build_game_record(
        spec=spec,
        whiteboard=facts["whiteboard"],
        seat_roles=seat_roles,
        seat_positions=seat_positions,
        outcome=outcome,
        learning_decisions=len(decisions),
        queries_by_kind=dict(queries_by_kind),
        wall_seconds=time.perf_counter() - started,
        teacher_ref=teacher_ref,
        policy_version=policy_version,
    )
    validate_game_record(
        game, allow_diagnostic_split=allow_diagnostic_split
    )
    return decisions, game


# ---------------------------------------------------------------------------
# 分片 worker / 采集主流程
# ---------------------------------------------------------------------------


def _teacher_version_for(teacher_ref: str) -> Any:
    global _TEACHER_CACHE
    key = (teacher_ref, str(ROOT))
    version = _TEACHER_CACHE.get(key)
    if version is None:
        version = load_version(teacher_ref, repo_root=ROOT)
        if version.commit is None:
            raise CollectionError(f"教师版本 {teacher_ref} 没有 commit 摘要")
        _TEACHER_CACHE[key] = version
    return version


_TEACHER_CACHE: dict[tuple[str, str], Any] = {}


def _shard_result(
    shard: ShardSpec,
    *,
    status: str,
    games_started: int,
    games_completed: int,
    decisions: int,
    candidates: int,
    elapsed: float,
    error: str | None = None,
    last_started_game_index: int | None = None,
    last_completed_game_index: int | None = None,
    digest: str | None = None,
    byte_count: int | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status": status,
        "task_id": f"{shard.split}/{shard.shard_index:05d}",
        "split": shard.split,
        "shard_index": shard.shard_index,
        "path": shard.path,
        "games": games_completed,
        "games_started": games_started,
        "games_completed": games_completed,
        "decisions": decisions,
        "candidates": candidates,
        "first_game_index": shard.games[0].game_index if shard.games else None,
        "last_game_index": shard.games[-1].game_index if shard.games else None,
        "last_started_game_index": last_started_game_index,
        "last_completed_game_index": last_completed_game_index,
        "elapsed_seconds": round(elapsed, 6),
        "peak_rss_mib": storage.peak_rss_mib(),
        "error": error,
    }
    if digest is not None:
        result["sha256"] = digest
    if byte_count is not None:
        result["bytes"] = byte_count
    return result


def collect_shard(task: Mapping[str, Any]) -> dict[str, Any]:
    """一个分片任务：失败 / 收到停止旗标时返回实际已完成局数，不提交半片。"""
    shard: ShardSpec = task["shard"]
    collection_dir = Path(task["collection_dir"])
    output_path = collection_dir / shard.path
    started = time.perf_counter()
    games_started = 0
    games_completed = 0
    decisions_count = 0
    candidates_count = 0
    last_started_game_index: int | None = None
    last_completed_game_index: int | None = None
    temp_path: Path | None = None
    status = "failed"
    error_text: str | None = None
    digest = hashlib.sha256()
    byte_count = 0
    stop_file = Path(task["stop_file"]) if task.get("stop_file") else None
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if output_path.exists():
            raise CollectionError(f"分片文件已存在，拒绝覆盖：{output_path}")
        if stop_file is not None and stop_file.exists():
            return _shard_result(
                shard,
                status="stopped",
                games_started=0,
                games_completed=0,
                decisions=0,
                candidates=0,
                elapsed=time.perf_counter() - started,
            )
        if storage.current_rss_mib() > storage.WORKER_MEMORY_LIMIT_MIB:
            raise storage.MemoryLimitError(
                f"worker RSS {storage.current_rss_mib():.1f} MiB 超过上限 "
                f"{storage.WORKER_MEMORY_LIMIT_MIB:.1f} MiB"
            )
        version = _teacher_version_for(str(task["teacher_ref"]))
        environment = task["environment"]
        same_face_policy = validate_same_face_policy(
            str(task.get("same_face_policy", SAME_FACE_POLICY_STRICT))
        )
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{output_path.name}.", suffix=".tmp", dir=output_path.parent
        )
        temp_path = Path(temp_name)
        status = "complete"
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            for game_spec in shard.games:
                if stop_file is not None and stop_file.exists():
                    status = "stopped"
                    break
                if storage.current_rss_mib() > storage.WORKER_MEMORY_LIMIT_MIB:
                    raise storage.MemoryLimitError(
                        f"worker RSS {storage.current_rss_mib():.1f} MiB 超过上限 "
                        f"{storage.WORKER_MEMORY_LIMIT_MIB:.1f} MiB"
                    )
                games_started += 1
                last_started_game_index = game_spec.game_index
                try:
                    decisions, game = collect_game(
                        game_spec,
                        teacher_version=version,
                        teacher_ref=str(task["teacher_ref"]),
                        code_commit=task["code_commit"],
                        environment=environment,
                        feature_encoder_sha=task["feature_encoder_sha"],
                        feature_schema_sha=task["feature_schema_sha"],
                        policy_version=task["policy_version"],
                        same_face_policy=same_face_policy,
                    )
                except Exception as error:  # noqa: BLE001 - 记录已完成局数后停机
                    status = "failed"
                    error_text = f"{type(error).__name__}: {error}"
                    break
                games_completed += 1
                last_completed_game_index = game_spec.game_index
                for record in (game, *decisions):
                    line = storage.canonical_json(record) + "\n"
                    handle.write(line)
                    payload = line.encode("utf-8")
                    digest.update(payload)
                    byte_count += len(payload)
                decisions_count += len(decisions)
                candidates_count += sum(
                    int(record["teacher"]["candidate_count"]) for record in decisions
                )
            if status == "complete":
                handle.flush()
                os.fsync(handle.fileno())
        if status == "complete":
            os.replace(temp_path, output_path)
            temp_path = None
            try:
                directory_fd = os.open(output_path.parent, os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            except OSError:
                pass
    except Exception as error:  # noqa: BLE001 - 返回实际计数给父进程记账
        status = "failed"
        error_text = f"{type(error).__name__}: {error}"
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
    elapsed = time.perf_counter() - started
    if status == "complete":
        return _shard_result(
            shard,
            status="complete",
            games_started=games_started,
            games_completed=games_completed,
            decisions=decisions_count,
            candidates=candidates_count,
            elapsed=elapsed,
            last_completed_game_index=last_completed_game_index,
            digest=digest.hexdigest(),
            byte_count=byte_count,
        )
    return _shard_result(
        shard,
        status=status,
        games_started=games_started,
        games_completed=games_completed,
        decisions=decisions_count,
        candidates=candidates_count,
        elapsed=elapsed,
        error=error_text,
        last_started_game_index=last_started_game_index,
        last_completed_game_index=last_completed_game_index,
    )


def new_stop_file(base: str | os.PathLike[str], *, label: str) -> Path:
    """在 D 根内建一个唯一的停止旗标路径；调用方负责删除。"""
    directory = Path(base)
    directory.mkdir(parents=True, exist_ok=True)
    for _ in range(16):
        path = directory / f".stop-{label}-{os.getpid()}-{time.time_ns()}.flag"
        if not path.exists():
            return path
    raise CollectionError(f"无法生成唯一停止旗标路径：{directory}")


def run_bounded_tasks(
    tasks: Sequence[Mapping[str, Any]],
    *,
    executor: Any,
    task_fn: Callable[[Mapping[str, Any]], Mapping[str, Any]],
    max_in_flight: int,
    stop_file: str | os.PathLike[str],
    poll: Callable[[], None] | None = None,
    on_result: Callable[[Mapping[str, Any]], None] | None = None,
    in_flight_state: dict[str, Any] | None = None,
    poll_interval: float = 1.0,
) -> dict[str, Any]:
    """有界派发：最多 ``max_in_flight`` 个任务在飞；首个错误即停止派发并设停止旗标。"""
    if isinstance(max_in_flight, bool) or not isinstance(max_in_flight, int) or max_in_flight < 1:
        raise CollectionError(f"max_in_flight 必须是正整数：{max_in_flight!r}")
    stop_path = Path(stop_file)
    if stop_path.exists():
        raise CollectionError(f"停止旗标已存在：{stop_path}")
    stop_path.parent.mkdir(parents=True, exist_ok=True)
    pending: deque[Mapping[str, Any]] = deque(tasks)
    futures: dict[Any, Mapping[str, Any]] = {}
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    stop_requested = False
    submitted = 0
    if in_flight_state is not None:
        in_flight_state.setdefault("tasks_in_flight", 0)
        in_flight_state.setdefault("units_in_flight", 0.0)
        in_flight_state.setdefault("tasks_completed", 0)

    def update_inflight() -> None:
        if in_flight_state is None:
            return
        in_flight_state["tasks_in_flight"] = len(futures)
        in_flight_state["units_in_flight"] = round(
            sum(
                float(task.get("work_units", 0.0))
                for task in futures.values()
            ),
            6,
        )

    def request_stop() -> None:
        nonlocal stop_requested
        if stop_requested:
            return
        stop_requested = True
        try:
            storage.atomic_write_text(stop_path, "stop\n")
        except OSError as error:
            errors.append(
                {"task_id": "stop-file", "error": f"{type(error).__name__}: {error}"}
            )

    def submit_one() -> None:
        nonlocal submitted
        if stop_requested or not pending:
            return
        task = pending[0]
        try:
            future = executor.submit(task_fn, task)
        except Exception as error:  # noqa: BLE001 - 派发失败即停
            errors.append(
                {
                    "task_id": task.get("task_id"),
                    "error": f"派发失败：{type(error).__name__}: {error}",
                }
            )
            request_stop()
            return
        pending.popleft()
        futures[future] = task
        submitted += 1
        update_inflight()

    while len(futures) < max_in_flight and pending and not stop_requested:
        submit_one()
    try:
        while futures:
            done, _ = wait(
                futures,
                timeout=poll_interval if poll is not None else None,
                return_when=FIRST_COMPLETED,
            )
            if not done:
                if poll is not None and not stop_requested:
                    try:
                        poll()
                    except Exception as error:  # noqa: BLE001 - 预算 / 内存检查停机
                        errors.append(
                            {
                                "task_id": "guard",
                                "error": f"{type(error).__name__}: {error}",
                            }
                        )
                        request_stop()
                continue
            for future in done:
                task = futures.pop(future)
                update_inflight()
                try:
                    raw_result = future.result()
                except Exception as error:  # noqa: BLE001 - 记录失败并停派发
                    raw_result = {
                        "status": "failed",
                        "task_id": task.get("task_id"),
                        "games_started": 0,
                        "games_completed": 0,
                        "elapsed_seconds": 0.0,
                        "peak_rss_mib": 0.0,
                        "error": f"{type(error).__name__}: {error}",
                    }
                if not isinstance(raw_result, Mapping):
                    raw_result = {
                        "status": "failed",
                        "task_id": task.get("task_id"),
                        "games_started": 0,
                        "games_completed": 0,
                        "error": f"worker 返回非对象：{type(raw_result).__name__}",
                    }
                result = dict(raw_result)
                results.append(result)
                if in_flight_state is not None:
                    in_flight_state["tasks_completed"] = int(
                        in_flight_state.get("tasks_completed", 0)
                    ) + 1
                if result.get("status") != "complete":
                    errors.append(
                        {
                            "task_id": result.get("task_id", task.get("task_id")),
                            "status": result.get("status"),
                            "error": result.get("error"),
                        }
                    )
                    request_stop()
                if on_result is not None:
                    try:
                        on_result(result)
                    except Exception as error:  # noqa: BLE001 - 进度 / 内存 / 预算停机
                        errors.append(
                            {
                                "task_id": result.get("task_id", task.get("task_id")),
                                "error": f"{type(error).__name__}: {error}",
                            }
                        )
                        request_stop()
            if not stop_requested:
                while (
                    len(futures) < max_in_flight
                    and pending
                    and not stop_requested
                ):
                    submit_one()
            else:
                for future in futures:
                    future.cancel()
    finally:
        try:
            stop_path.unlink(missing_ok=True)
        except OSError:
            pass
    return {
        "results": results,
        "errors": errors,
        "stop_requested": stop_requested,
        "tasks_total": len(tasks),
        "tasks_submitted": submitted,
        "tasks_not_submitted": len(pending),
        "tasks_completed": sum(
            1 for result in results if result.get("status") == "complete"
        ),
        "tasks_failed": sum(
            1 for result in results if result.get("status") == "failed"
        ),
        "tasks_stopped": sum(
            1 for result in results if result.get("status") == "stopped"
        ),
        "stop_file": str(stop_path),
    }


def _expected_plan_batch(plan: CollectionPlan) -> dict[str, Any]:
    batch = derive_neural_batch(plan.batch_name)
    return batch.to_dict()


def _collection_data_sha(shards: Sequence[Mapping[str, Any]]) -> str:
    entries = [
        {
            "split": str(item["split"]),
            "shard_index": int(item["shard_index"]),
            "path": str(item["path"]),
            "sha256": str(item["sha256"]),
        }
        for item in shards
    ]
    return storage.sha256_text(storage.canonical_json(entries))


def data_sha256(shards: Sequence[Mapping[str, Any]]) -> str:
    return _collection_data_sha(shards)


def _manifest_splits(
    plan: CollectionPlan,
    results: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    by_split: dict[str, list[Mapping[str, Any]]] = {name: [] for name in BC_SPLIT_NAMES}
    for item in results:
        by_split[str(item["split"])].append(item)
    splits: dict[str, Any] = {}
    for name in BC_SPLIT_NAMES:
        split_plan = plan.splits[name]
        shards = sorted(by_split[name], key=lambda item: int(item["shard_index"]))
        if len(shards) != len(split_plan.shards):
            raise CollectionError(
                f"split {name} 分片数不符：期望 {len(split_plan.shards)}，实得 {len(shards)}"
            )
        for actual, expected in zip(shards, split_plan.shards, strict=True):
            if actual["path"] != expected.path or actual["games"] != len(expected.games):
                raise CollectionError(
                    f"split {name} 分片 {expected.shard_index} 与计划不符："
                    f"{actual['path']} / {actual['games']} vs {expected.path} / {len(expected.games)}"
                )
        splits[name] = {
            "name": name,
            "games": len(split_plan.games),
            "decisions": sum(int(item["decisions"]) for item in shards),
            "candidates": sum(int(item["candidates"]) for item in shards),
            "seeds": list(split_plan.seeds),
            "seed_sha256": seed_digest(split_plan.seeds),
            "shards": [dict(item) for item in shards],
        }
    return splits


def _collection_identity(plan: CollectionPlan) -> dict[str, Any]:
    return {
        "batch": plan.batch_name,
        "seed_sha256": plan.batch_sha256,
        "games": plan.batch_deals,
        "teacher": TEACHER_REF,
    }


def _sorted_results(results: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    def key(item: Mapping[str, Any]) -> tuple[str, int, str]:
        shard_index = item.get("shard_index")
        return (
            str(item.get("split", "")),
            int(shard_index) if isinstance(shard_index, int) and not isinstance(shard_index, bool) else -1,
            str(item.get("task_id", "")),
        )

    return [dict(item) for item in sorted(results, key=key)]


def collect_dataset(
    root: str | os.PathLike[str],
    run_name: str = DEFAULT_RUN_NAME,
    *,
    workers: int = DEFAULT_WORKERS,
    shard_games: int = DEFAULT_SHARD_GAMES,
    progress: Any = None,
    allow_rerun: bool = False,
    rerun_reason: str | None = None,
    ledger_root: str | os.PathLike[str] | None = None,
    same_face_policy: str = SAME_FACE_POLICY_SEMANTIC_V2,
) -> dict[str, Any]:
    """跑完整 12,000 局并落盘 manifest；首个错误立即停止派发并保留执行记录。

    正式采集批使用签收的 ``semantic-v2``（默认记录在 manifest / environment）；
    候选池、LearningSession 与 ``collect_game`` 的底层缺省仍是 ``strict``，需要显式选择。
    """
    same_face_policy = validate_same_face_policy(same_face_policy)
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise CollectionError(f"workers 必须是正整数：{workers!r}")
    if workers > storage.MAX_WORKERS:
        raise CollectionError(
            f"workers={workers} 超过上限 {storage.MAX_WORKERS}（memory 纪律：8 workers × 1GiB）"
        )
    plan = build_collection_plan(shard_games=shard_games)
    resolved_root = storage.require_run_root(root)
    before = storage.require_free_space(
        resolved_root, storage.COLLECTION_MIN_FREE_BYTES, label="12k 示范采集"
    )
    run_dir = storage.run_directory(resolved_root, run_name)
    collection_dir = run_dir / "collection"
    if collection_dir.exists():
        raise CollectionError(
            f"采集目录已存在，拒绝覆盖：{collection_dir}（换 run 名或先人工审计）"
        )
    ledger = storage.ExecutionLedger(ledger_root)
    planned_seconds = storage.TICKET03_STAGE_PLANS["collect"]
    cap_seconds = storage.TICKET03_STAGE_CAPS["collect"]
    handle = ledger.begin(
        identity=_collection_identity(plan),
        stage="collect",
        run_name=run_name,
        run_dir=run_dir,
        planned_seconds=planned_seconds,
        cap_seconds=cap_seconds,
        allow_rerun=allow_rerun,
        rerun_reason=rerun_reason,
        metadata={
            "batch": plan.batch_name,
            "games": plan.batch_deals,
            "teacher": TEACHER_REF,
            "same_face_policy": same_face_policy,
        },
    )
    progress_state: dict[str, Any] = {
        "games_started": 0,
        "games_completed": 0,
        "decisions": 0,
        "candidates": 0,
        "worker_seconds": 0.0,
        "peak_rss_worker_mib": 0.0,
    }
    guard: storage.RuntimeGuard | None = None
    started = time.perf_counter()
    started_iso = str(handle.record.get("started_utc"))
    failure_written = False
    scheduler_result: Mapping[str, Any] | None = None

    def guard_counts() -> dict[str, Any]:
        return {
            "games_started": int(progress_state["games_started"]),
            "games_completed": int(progress_state["games_completed"]),
            "decisions_completed": int(progress_state["decisions"]),
            "candidates_completed": int(progress_state["candidates"]),
            "worker_seconds": round(float(progress_state["worker_seconds"]), 6),
            "peak_rss_worker_mib": round(float(progress_state["peak_rss_worker_mib"]), 2),
        }

    def failure_payload(
        error: str,
        scheduler: Mapping[str, Any] | None,
        *,
        wall_seconds: float,
    ) -> dict[str, Any]:
        results = _sorted_results(scheduler.get("results", []) if scheduler else [])
        errors = list(scheduler.get("errors", []) if scheduler else [])
        if not errors:
            errors = [{"task_id": "stage", "error": error}]
        return {
            "kind": "bc_collection_failure",
            "schema_version": COLLECTION_SCHEMA_VERSION,
            "status": "failed",
            "run_name": run_name,
            "same_face_policy": same_face_policy,
            "error": error,
            "errors": errors,
            "task_results": results,
            "executed": {
                "games_started": int(progress_state["games_started"]),
                "games_completed": int(progress_state["games_completed"]),
                "decisions_completed": int(progress_state["decisions"]),
                "candidates_completed": int(progress_state["candidates"]),
                "worker_seconds": round(float(progress_state["worker_seconds"]), 6),
                "peak_rss_worker_mib": round(
                    float(progress_state["peak_rss_worker_mib"]), 2
                ),
            },
            "tasks_total": int(scheduler.get("tasks_total", len(plan.all_shards())) if scheduler else len(plan.all_shards())),
            "tasks_submitted": int(scheduler.get("tasks_submitted", 0) if scheduler else 0),
            "tasks_not_submitted": int(scheduler.get("tasks_not_submitted", len(plan.all_shards())) if scheduler else len(plan.all_shards())),
            "tasks_completed": int(scheduler.get("tasks_completed", 0) if scheduler else 0),
            "tasks_failed": int(scheduler.get("tasks_failed", 0) if scheduler else 0),
            "tasks_stopped": int(scheduler.get("tasks_stopped", 0) if scheduler else 0),
            "stop_requested": bool(scheduler.get("stop_requested", False) if scheduler else False),
            "retries": int(handle.attempt - 1),
            "execution": {
                "key": handle.execution_key,
                "attempt": handle.attempt,
                "authorized_rerun": bool(handle.record.get("authorized_rerun")),
                "rerun_reason": handle.record.get("rerun_reason"),
                "ledger_root": str(ledger.root),
                "planned_seconds": planned_seconds,
                "cap_seconds": cap_seconds,
            },
            "guard": guard.last_summary if guard is not None else None,
            "wall_seconds": round(wall_seconds, 6),
            "storage": {"start": before, "end": storage.filesystem_identity(resolved_root)},
            "started_utc": started_iso,
            "finished_utc": storage.now_iso(),
        }

    try:
        guard = storage.RuntimeGuard(
            ledger,
            handle,
            stage="collect",
            planned_seconds=planned_seconds,
            cap_seconds=cap_seconds,
            planned_overhead_seconds=storage.TICKET03_STAGE_OVERHEAD_SECONDS["collect"],
        )
        guard.check(completed=0, total=plan.batch_deals, label="start", counts=guard_counts())
        teacher_version = _teacher_version_for(TEACHER_REF)
        if teacher_version.commit is None:
            raise CollectionError(f"教师版本 {TEACHER_REF} 没有 commit 摘要")
        git = storage.git_state()
        environment = storage.environment_summary(
            {
                "mode": "collect_v16",
                "workers_requested": workers,
                "same_face_policy": same_face_policy,
            }
        )
        run_dir.mkdir(parents=True, exist_ok=True)
        for split in BC_SPLIT_NAMES:
            (collection_dir / "snapshots" / split).mkdir(parents=True, exist_ok=True)
        stop_path = new_stop_file(run_dir, label="collect")
        shards = plan.all_shards()
        tasks = [
            {
                "task_id": f"{shard.split}/{shard.shard_index:05d}",
                "shard": shard,
                "collection_dir": str(collection_dir),
                "teacher_ref": TEACHER_REF,
                "code_commit": git.get("commit"),
                "environment": environment,
                "feature_encoder_sha": FEATURE_ENCODER_SHA,
                "feature_schema_sha": FEATURE_SCHEMA_SHA,
                "policy_version": TEACHER_POLICY_VERSION,
                "same_face_policy": same_face_policy,
                "stop_file": str(stop_path),
                "work_units": len(shard.games),
            }
            for shard in shards
        ]
        worker_count = min(workers, len(tasks))
        in_flight_state: dict[str, Any] = {
            "tasks_in_flight": 0,
            "units_in_flight": 0.0,
            "tasks_completed": 0,
        }

        def on_result(result: Mapping[str, Any]) -> None:
            progress_state["games_started"] += int(result.get("games_started", 0))
            progress_state["games_completed"] += int(result.get("games_completed", 0))
            progress_state["decisions"] += int(result.get("decisions", 0))
            progress_state["candidates"] += int(result.get("candidates", 0))
            progress_state["worker_seconds"] += float(result.get("elapsed_seconds", 0.0))
            peak = float(result.get("peak_rss_mib", 0.0))
            progress_state["peak_rss_worker_mib"] = max(
                float(progress_state["peak_rss_worker_mib"]), peak
            )
            if peak > storage.WORKER_MEMORY_LIMIT_MIB:
                raise storage.MemoryLimitError(
                    f"worker {result.get('task_id', '?')} 峰值 RSS {peak:.1f} MiB "
                    f"超过上限 {storage.WORKER_MEMORY_LIMIT_MIB:.1f} MiB"
                )
            guard.check(
                completed=int(progress_state["games_completed"]),
                total=plan.batch_deals,
                label=f"shard {result.get('task_id', '?')}",
                counts=guard_counts(),
                in_flight_units=float(in_flight_state["units_in_flight"]),
                warmup=int(in_flight_state["tasks_completed"]) < worker_count,
            )
            if progress is not None:
                progress(result)

        def poll() -> None:
            guard.check(
                completed=int(progress_state["games_completed"]),
                total=plan.batch_deals,
                label="poll",
                counts=guard_counts(),
                in_flight_units=float(in_flight_state["units_in_flight"]),
                warmup=int(in_flight_state["tasks_completed"]) < worker_count,
            )

        guard.check(
            completed=0,
            total=plan.batch_deals,
            label="setup-done",
            counts=guard_counts(),
        )
        guard.begin_work()
        with ProcessPoolExecutor(
            max_workers=worker_count, mp_context=_pool_context()
        ) as executor:
            scheduler = run_bounded_tasks(
                tasks,
                executor=executor,
                task_fn=collect_shard,
                max_in_flight=worker_count,
                stop_file=stop_path,
                poll=poll,
                on_result=on_result,
                in_flight_state=in_flight_state,
                poll_interval=5.0,
            )
        scheduler_result = scheduler
        wall_seconds = time.perf_counter() - started
        failed = (
            scheduler["stop_requested"]
            or bool(scheduler["errors"])
            or scheduler["tasks_not_submitted"] != 0
            or scheduler["tasks_completed"] != len(tasks)
            or scheduler["tasks_failed"] != 0
            or scheduler["tasks_stopped"] != 0
        )
        if failed:
            error_texts = [
                str(item.get("error"))
                for item in scheduler["errors"]
                if item.get("error")
            ]
            first_error = error_texts[0] if error_texts else "任务未全部完成"
            payload = failure_payload(first_error, scheduler, wall_seconds=wall_seconds)
            storage.atomic_write_json(collection_dir / "failure.json", payload)
            failure_written = True
            ledger.finish(
                handle,
                status="failed",
                wall_seconds=wall_seconds,
                worker_seconds=float(progress_state["worker_seconds"]),
                games_started=int(progress_state["games_started"]),
                games_completed=int(progress_state["games_completed"]),
                error=first_error,
                extra={
                    "failure_file": str(collection_dir / "failure.json"),
                    **payload["executed"],
                    "not_started_tasks": scheduler["tasks_not_submitted"],
                },
            )
            raise CollectionError(
                f"采集失败（{len(scheduler['errors'])} 个错误，"
                f"已执行 {progress_state['games_completed']}/"
                f"{plan.batch_deals} 局）；已写 {collection_dir / 'failure.json'}；"
                f"首个错误：{first_error}"
            )
        guard.check(
            completed=plan.batch_deals,
            total=plan.batch_deals,
            label="complete",
            counts=guard_counts(),
            in_flight_units=0.0,
            warmup=False,
        )
        split_manifest = _manifest_splits(plan, scheduler["results"])
        sorted_shards = [
            dict(item)
            for name in BC_SPLIT_NAMES
            for item in split_manifest[name]["shards"]
        ]
        data_sha = _collection_data_sha(sorted_shards)
        after = storage.filesystem_identity(resolved_root)
        manifest = {
            "kind": "bc_collection",
            "schema_version": COLLECTION_SCHEMA_VERSION,
            "status": _MANIFEST_STATUS_COMPLETE,
            "run_name": run_name,
            "batch": _expected_plan_batch(plan),
            "seed_batch_derivation": (
                "tools/sgs_neural/seeds.py:derive_neural_batch('neural-bc-1') "
                "（named:<name> + 仓库 LCG；跳过已登记种子带 / Q/V/教师命名批 / 先前 neural-* 批）"
            ),
            "split_rule": (
                "sorted neural-bc-1 seeds → train 10,000 / val 1,000 / quality 1,000；"
                "learning seat = global batch seed index % 3"
            ),
            "record_schema": "bc_game + bc_decision（可见查询快照 schema v2）",
            "shard_games": shard_games,
            "splits": split_manifest,
            "quality_reference": bc_ref_run().to_dict(),
            "total_games": sum(int(split_manifest[name]["games"]) for name in BC_SPLIT_NAMES),
            "total_decisions": sum(
                int(split_manifest[name]["decisions"]) for name in BC_SPLIT_NAMES
            ),
            "total_candidates": sum(
                int(split_manifest[name]["candidates"]) for name in BC_SPLIT_NAMES
            ),
            "data_sha256": data_sha,
            "teacher": {"ref": TEACHER_REF, "commit": teacher_version.commit},
            "student_policy_version": TEACHER_POLICY_VERSION,
            "same_face_policy": same_face_policy,
            "feature": {
                "snapshot_schema_version": SNAPSHOT_SCHEMA_VERSION,
                "encoder_sha256": FEATURE_ENCODER_SHA,
                "schema_sha256": FEATURE_SCHEMA_SHA,
            },
            "code": git,
            "environment": environment,
            "workers_requested": workers,
            "workers_used": worker_count,
            "wall_seconds": round(wall_seconds, 6),
            "worker_seconds": round(float(progress_state["worker_seconds"]), 6),
            "peak_rss_parent_mib": storage.peak_rss_mib(),
            "peak_rss_worker_mib": round(
                float(progress_state["peak_rss_worker_mib"]), 2
            ),
            "failures": [],
            "retries": int(handle.attempt - 1),
            "execution": {
                "key": handle.execution_key,
                "attempt": handle.attempt,
                "prior_attempts": int(handle.attempt - 1),
                "authorized_rerun": bool(handle.record.get("authorized_rerun")),
                "rerun_reason": handle.record.get("rerun_reason"),
                "ledger_root": str(ledger.root),
                "planned_seconds": planned_seconds,
                "cap_seconds": cap_seconds,
            },
            "guard": guard.last_summary,
            "storage": {"start": before, "end": after},
            "started_utc": started_iso,
            "finished_utc": storage.now_iso(),
        }
        storage.atomic_write_json(collection_dir / "manifest.json", manifest)
        ledger.finish(
            handle,
            status="completed",
            wall_seconds=wall_seconds,
            worker_seconds=float(progress_state["worker_seconds"]),
            games_started=int(progress_state["games_started"]),
            games_completed=int(progress_state["games_completed"]),
            extra={
                "manifest": str(collection_dir / "manifest.json"),
                "data_sha256": data_sha,
                "not_started_tasks": scheduler["tasks_not_submitted"],
            },
        )
        return manifest
    except BaseException as error:
        if not handle.finished:
            try:
                if not failure_written and collection_dir.is_dir():
                    payload = failure_payload(
                        f"{type(error).__name__}: {error}",
                        scheduler_result,
                        wall_seconds=time.perf_counter() - started,
                    )
                    storage.atomic_write_json(collection_dir / "failure.json", payload)
                elif failure_written and collection_dir.is_dir():
                    # A guard / manifest failure after a partial scheduler run still
                    # preserves the stage error without overwriting task results.
                    try:
                        existing = json.loads(
                            (collection_dir / "failure.json").read_text(encoding="utf-8")
                        )
                        existing["stage_error"] = f"{type(error).__name__}: {error}"
                        storage.atomic_write_json(collection_dir / "failure.json", existing)
                    except (OSError, ValueError):
                        pass
            finally:
                try:
                    ledger.finish(
                        handle,
                        status="failed",
                        wall_seconds=time.perf_counter() - started,
                        worker_seconds=float(progress_state["worker_seconds"]),
                        games_started=int(progress_state["games_started"]),
                        games_completed=int(progress_state["games_completed"]),
                        error=f"{type(error).__name__}: {error}",
                        extra={
                            "stage_error": f"{type(error).__name__}: {error}",
                            **guard_counts(),
                        },
                    )
                except Exception:
                    pass
        raise


# ---------------------------------------------------------------------------
# manifest / 文件校验
# ---------------------------------------------------------------------------


def collection_same_face_policy(manifest: Mapping[str, Any]) -> str:
    """读取并校验 collection manifest 的同面策略版本（下游阶段共用）。

    顶层 ``same_face_policy`` 与 ``environment.same_face_policy`` 必须同时存在且一致；
    缺失 / 未知 / 冲突均 fail-closed。
    """
    policy = manifest.get("same_face_policy")
    if policy not in SAME_FACE_POLICY_VERSIONS:
        raise CollectionError(f"manifest.same_face_policy 未登记：{policy!r}")
    environment = manifest.get("environment")
    if not isinstance(environment, Mapping):
        raise CollectionError("manifest.environment 缺失或不是对象")
    environment_policy = environment.get("same_face_policy")
    if environment_policy not in SAME_FACE_POLICY_VERSIONS:
        raise CollectionError(
            f"manifest.environment.same_face_policy 未登记 / 缺失：{environment_policy!r}"
        )
    if environment_policy != policy:
        raise CollectionError(
            "manifest.same_face_policy 与 environment.same_face_policy 不一致："
            f"{policy!r} != {environment_policy!r}"
        )
    return str(policy)


def validate_collection_manifest(manifest: Mapping[str, Any]) -> None:
    """校验 12k manifest 的批次 / split / seeds / 分片清单；不读大文件。"""
    if not isinstance(manifest, Mapping):
        raise CollectionError("collection manifest 必须是对象")
    if manifest.get("kind") != "bc_collection":
        raise CollectionError(f"manifest.kind 不是 bc_collection：{manifest.get('kind')!r}")
    if manifest.get("schema_version") != COLLECTION_SCHEMA_VERSION:
        raise CollectionError("manifest schema 版本不符")
    collection_same_face_policy(manifest)
    if manifest.get("status") != _MANIFEST_STATUS_COMPLETE:
        raise CollectionError(f"manifest 不是完成态：{manifest.get('status')!r}")
    if manifest.get("failures") not in ([], 0):
        raise CollectionError("manifest 带 failures，不能当完成批")
    retries = manifest.get("retries")
    if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
        raise CollectionError(f"manifest.retries 非法：{retries!r}")
    execution = manifest.get("execution")
    if isinstance(execution, Mapping) and execution.get("attempt") != retries + 1:
        raise CollectionError("manifest.retries 与 execution.attempt 不一致")
    batch = manifest.get("batch")
    if not isinstance(batch, Mapping):
        raise CollectionError("manifest.batch 缺失")
    try:
        expected_batch = derive_neural_batch("neural-bc-1")
        expected_split = bc_split()
    except NeuralSeedError as error:
        raise CollectionError(str(error)) from error
    if batch.get("name") != "neural-bc-1":
        raise CollectionError(f"manifest 批次名不是 neural-bc-1：{batch.get('name')!r}")
    if batch.get("deals") != expected_batch.deals:
        raise CollectionError("manifest 批次数与登记不符")
    if batch.get("sha256") != expected_batch.sha256:
        raise CollectionError("manifest 批次 sha 与登记不符")
    shard_games = manifest.get("shard_games")
    if isinstance(shard_games, bool) or not isinstance(shard_games, int) or shard_games < 1:
        raise CollectionError("manifest.shard_games 非法")
    plan = build_collection_plan(shard_games=shard_games)
    splits = manifest.get("splits")
    if not isinstance(splits, Mapping) or set(splits) != _SPLIT_SET:
        raise CollectionError(f"manifest.splits 必须是 {sorted(_SPLIT_SET)}")
    all_seeds: list[int] = []
    all_shards: list[Mapping[str, Any]] = []
    for name in BC_SPLIT_NAMES:
        row = splits[name]
        if not isinstance(row, Mapping):
            raise CollectionError(f"split {name} 不是对象")
        seeds = row.get("seeds")
        if not isinstance(seeds, list):
            raise CollectionError(f"split {name}.seeds 缺失")
        if tuple(seeds) != expected_split[name]:
            raise CollectionError(f"split {name} 的种子不是登记切分")
        if row.get("seed_sha256") != seed_digest(seeds):
            raise CollectionError(f"split {name} seed_sha256 不符")
        if row.get("games") != len(plan.splits[name].games):
            raise CollectionError(f"split {name} game 数不符")
        all_seeds.extend(seeds)
        shards = row.get("shards")
        if not isinstance(shards, list) or len(shards) != len(plan.splits[name].shards):
            raise CollectionError(f"split {name} 分片数不符")
        for actual, expected in zip(shards, plan.splits[name].shards, strict=True):
            if not isinstance(actual, Mapping):
                raise CollectionError(f"split {name} 分片不是对象")
            if actual.get("split") != name or actual.get("shard_index") != expected.shard_index:
                raise CollectionError(f"split {name} 分片序号 / split 不符")
            if actual.get("path") != expected.path:
                raise CollectionError(f"split {name} 分片路径不符：{actual.get('path')!r}")
            if actual.get("games") != len(expected.games):
                raise CollectionError(f"split {name} 分片 {expected.shard_index} 局数不符")
            if actual.get("first_game_index") != expected.games[0].game_index:
                raise CollectionError(f"split {name} 分片首局索引不符")
            if actual.get("last_game_index") != expected.games[-1].game_index:
                raise CollectionError(f"split {name} 分片末局索引不符")
            all_shards.append(actual)
    if len(set(all_seeds)) != len(all_seeds) or tuple(sorted(all_seeds)) != tuple(expected_batch.seeds):
        raise CollectionError("manifest 的 split 种子并集不是 neural-bc-1 全批")
    if manifest.get("total_games") != expected_batch.deals:
        raise CollectionError("manifest.total_games 不是 12,000")
    if manifest.get("total_decisions") != sum(
        int(splits[name].get("decisions", -1)) for name in BC_SPLIT_NAMES
    ):
        raise CollectionError("manifest.total_decisions 与 split 之和不一致")
    if manifest.get("total_candidates") != sum(
        int(splits[name].get("candidates", -1)) for name in BC_SPLIT_NAMES
    ):
        raise CollectionError("manifest.total_candidates 与 split 之和不一致")
    if manifest.get("data_sha256") != _collection_data_sha(all_shards):
        raise CollectionError("manifest.data_sha256 与分片 sha 不一致")
    ref = manifest.get("quality_reference")
    if not isinstance(ref, Mapping):
        raise CollectionError("manifest.quality_reference 缺失")
    expected_ref = bc_ref_run()
    if (
        ref.get("name") != expected_ref.name
        or ref.get("source_batch") != expected_ref.source_batch
        or ref.get("subset") != expected_ref.subset
        or ref.get("deals") != len(expected_ref.seeds)
        or ref.get("sha256") != expected_ref.sha256
        or ref.get("executions") != expected_ref.executions
    ):
        raise CollectionError("manifest.quality_reference 与 neural-bc-ref-1 登记不符")
    feature = manifest.get("feature")
    if not isinstance(feature, Mapping):
        raise CollectionError("manifest.feature 缺失")
    if feature.get("encoder_sha256") != FEATURE_ENCODER_SHA:
        raise CollectionError("manifest 特征编码器 sha 不是当前编码器")
    if feature.get("schema_sha256") != FEATURE_SCHEMA_SHA:
        raise CollectionError("manifest 特征 schema sha 不是当前 schema")


def load_collection_manifest(collection_dir: str | os.PathLike[str]) -> dict[str, Any]:
    path = Path(collection_dir) / "manifest.json"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CollectionError(f"读不到 / 解析不了采集 manifest：{path}：{error}") from error
    validate_collection_manifest(manifest)
    return manifest


def verify_collection_files(
    collection_dir: str | os.PathLike[str], manifest: Mapping[str, Any]
) -> None:
    """按 manifest 的片级 sha / 字节校验实际文件；missing / 修改即停。"""
    validate_collection_manifest(manifest)
    base = Path(collection_dir)
    for name in BC_SPLIT_NAMES:
        for shard in manifest["splits"][name]["shards"]:
            path = base / shard["path"]
            if not path.is_file():
                raise CollectionError(f"分片文件缺失：{path}")
            if path.stat().st_size != int(shard["bytes"]):
                raise CollectionError(f"分片字节数不符：{path}")
            actual = storage.sha256_file(path)
            if actual != shard["sha256"]:
                raise CollectionError(f"分片 sha 不符：{path}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _print_progress(result: Mapping[str, Any]) -> None:
    status = result.get("status", "?")
    split = result.get("split", result.get("task_id", "?"))
    shard_index = result.get("shard_index")
    shard = f"{split}/{shard_index:05d}" if isinstance(shard_index, int) else str(split)
    games_completed = result.get("games_completed", result.get("games", 0))
    if status == "complete":
        print(
            f"[collect] {shard} complete games={games_completed} "
            f"decisions={result.get('decisions', 0)} "
            f"sha={str(result.get('sha256', ''))[:12]}",
            flush=True,
        )
    else:
        print(
            f"[collect] {shard} {status} games_started={result.get('games_started', 0)} "
            f"games_completed={games_completed} error={result.get('error')}",
            flush=True,
        )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="采集 neural-bc-1 的 12,000 局标准白板 v16 教师示范（D 盘）。"
    )
    parser.add_argument("--run-root", default=None, help="批量根（默认 D 盘；env SGS_NEURAL_RUN_ROOT）")
    parser.add_argument("--run-name", default=DEFAULT_RUN_NAME)
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument("--shard-games", type=int, default=DEFAULT_SHARD_GAMES)
    parser.add_argument(
        "--dry-run", action="store_true", help="只检查存储根 / 余量并打印采集计划，不跑牌局"
    )
    parser.add_argument(
        "--allow-rerun",
        action="store_true",
        help="已获单独授权的重跑；不给出则已有执行记录即停",
    )
    parser.add_argument("--rerun-reason", default=None)
    parser.add_argument(
        "--same-face-policy",
        default=SAME_FACE_POLICY_SEMANTIC_V2,
        choices=SAME_FACE_POLICY_VERSIONS,
        help="同面动作空间版本；正式采集默认 semantic-v2，strict 为原口径",
    )
    args = parser.parse_args(argv)
    try:
        root = storage.require_run_root(storage.resolve_run_root(args.run_root))
        plan = build_collection_plan(shard_games=args.shard_games)
        identity = storage.require_free_space(
            root, storage.COLLECTION_MIN_FREE_BYTES, label="12k 示范采集"
        )
        run_dir = storage.run_directory(root, args.run_name)
        if args.dry_run:
            summary = {
                "run_root": str(root),
                "run_name": args.run_name,
                "run_dir": str(run_dir),
                "collection_dir": str(run_dir / "collection"),
                "shard_games": args.shard_games,
                "workers": args.workers,
                "same_face_policy": args.same_face_policy,
                "splits": {
                    name: {
                        "games": len(plan.splits[name].games),
                        "shards": len(plan.splits[name].shards),
                        "seed_sha256": seed_digest(plan.splits[name].seeds),
                    }
                    for name in BC_SPLIT_NAMES
                },
                "total_games": sum(len(plan.splits[name].games) for name in BC_SPLIT_NAMES),
                "storage": identity,
                "collection_exists": (run_dir / "collection").exists(),
            }
            print(json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2))
            return 0
        manifest = collect_dataset(
            root,
            args.run_name,
            workers=args.workers,
            shard_games=args.shard_games,
            progress=_print_progress,
            allow_rerun=args.allow_rerun,
            rerun_reason=args.rerun_reason,
            same_face_policy=args.same_face_policy,
        )
        print(
            f"collection complete: {run_dir / 'collection' / 'manifest.json'}\n"
            f"games={manifest['total_games']} decisions={manifest['total_decisions']} "
            f"data_sha256={manifest['data_sha256']}",
            flush=True,
        )
        return 0
    except (CollectionError, storage.StorageError, ValueError, OSError) as error:
        print(f"COLLECT_ERROR: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

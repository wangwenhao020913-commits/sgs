"""票 03 ``semantic-v2`` 的 2,000 局非登记压力测试。

边界：
- 只调用 ``collect_game`` 跑独立、非登记的种子；不写正式 ``runs/``、不碰正式执行账本、
  不生成缓存 / 权重 / 训练数据。
- 运行前冻结 2,000 个 64-bit 种子与其 sha256，并核对与全部已登记命名批、保留种子带、
  上一轮非登记冒烟与两次正式诊断种子的零交集。
- 8 workers、单阶段墙钟硬上限 20 分钟、无重试。任一语义校验 / 引擎 / 映射 / 预算 / 内存
  失败即停派发并保留已完成局与失败证据。
- 分类统计：公开材料先后特征拆出的额外候选、严格等价合并、semantic-v1 放宽合并、
  semantic-v2 新增放宽合并。
- 当前动作表示 ``public-material-before-2d-v1``；``STRESS_LABEL`` 保持不变以复用原
  2,000 局种子，默认输出目录另带该版本后缀，报告 / 失败账本 schema v2。

本模块只做脚本准备；实际执行必须由用户另行授权（CLI 需要 ``--execute``）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[2]
for _entry in (ROOT / "src", ROOT / "tools"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

from ai_eval.seeds import (  # noqa: E402
    QEVAL_BATCHES,
    TEACHER_BATCHES,
    VEVAL_BATCHES,
    derive_qeval_batch,
    derive_teacher_batch,
    derive_veval_batch,
    is_registered_band_seed,
)
from sgs.state import (  # noqa: E402
    CardRef,
    EndPhase,
    Pass,
    PlayCard,
    Reforge,
    UseCard,
)
from sgs_neural import collect, storage  # noqa: E402
from sgs_neural.features import (  # noqa: E402
    ACTION_FEATURE_DIM,
    ACTION_SCHEMA_VERSION,
    FEATURE_SCHEMA_SHA,
    FEATURE_SCHEMA_VERSION,
)
from sgs_neural.queries import (  # noqa: E402
    SAME_FACE_POLICY_SEMANTIC_V1,
    SAME_FACE_POLICY_SEMANTIC_V2,
    _semantic_scope_action,
)
from sgs_neural.seeds import bc_ref_run, derive_all_neural_batches  # noqa: E402
from sgs_neural.snapshot import SNAPSHOT_SCHEMA_VERSION  # noqa: E402

__all__ = [
    "DEFAULT_PRIOR_SEED_REPORTS",
    "DEFAULT_OUTPUT_ROOT",
    "DIAGNOSTIC_SEEDS",
    "MERGE_CATEGORIES",
    "STRESS_ACTION_REPRESENTATION",
    "STRESS_GAMES",
    "STRESS_LABEL",
    "STRESS_MAX_MINUTES",
    "STRESS_MAX_WORKERS",
    "STRESS_SHARD_GAMES",
    "STRESS_OUTPUT_SUFFIX",
    "StressError",
    "action_shape",
    "build_seed_plan",
    "merge_category",
    "run_stress",
]

STRESS_LABEL = "sameface-v2-stress-20261221-v1"
"""非登记压力批标签；**保持不变**，因为它决定原 2,000 局种子清单。"""

STRESS_ACTION_REPRESENTATION = "public-material-before-2d-v1"
"""压力批的动作表示版本：公开候选身份 = 基础动作 + 2 维材料先后签名。"""

STRESS_OUTPUT_SUFFIX = "public-material-before-2d-v1"
"""新版本默认输出目录后缀；不改变 label 或种子派生。"""

STRESS_GAMES = 2_000
"""主压力批局数（硬上限同此值）。"""

STRESS_MAX_WORKERS = 8
STRESS_SHARD_GAMES = 250
STRESS_WORKERS = 8
STRESS_MAX_MINUTES = 20.0
STRESS_DEFAULT_OUTPUT_ROOT = Path("/mnt/d/sgs-neural/ai-neural-pilot/diagnostics")

DEFAULT_OUTPUT_ROOT = STRESS_DEFAULT_OUTPUT_ROOT
FORMAL_RUNS_ROOT = Path("/mnt/d/sgs-neural/ai-neural-pilot/runs")
DEFAULT_PRIOR_SEED_REPORTS = (
    Path(
        "/mnt/d/sgs-neural/ai-neural-pilot/diagnostics/"
        "2026-12-21-sameface-smoke/smoke-report.json"
    ),
)
DIAGNOSTIC_SEEDS = (2346499238723490064, 2434984865921484282)
"""两次正式失败诊断用过的种子；压力批不得复用。"""

MERGE_CATEGORIES = (
    "strict_equivalent",
    "semantic_v1_relaxed",
    "semantic_v2_relaxed",
    "unclassified",
)

KNOWN_SHAPES = frozenset(
    {
        "end_phase",
        "pass",
        "reforge",
        "use_single_physical",
        "use_two_source_virtual",
        "use_one_source_virtual",
        "use_three_plus_source_virtual",
        "use_pure_virtual",
    }
)
"""当前机制清单能解释的动作形状；未知构造子 / 额外牌载荷仍停报。"""


class StressError(Exception):
    """非登记压力测试的配置 / 隔离 / 运行错误。"""


def _require_int(value: Any, label: str, *, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise StressError(f"{label} 必须是 [{low}, {high}] 的整数：{value!r}")
    return value


def _representation_versions() -> dict[str, Any]:
    return {
        "action_representation": STRESS_ACTION_REPRESENTATION,
        "snapshot_schema_version": SNAPSHOT_SCHEMA_VERSION,
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "action_schema_version": ACTION_SCHEMA_VERSION,
        "feature_schema_sha256": FEATURE_SCHEMA_SHA,
        "action_feature_dim": ACTION_FEATURE_DIM,
    }


def _stress_output_name(label: str) -> str:
    return f"{label}-{STRESS_OUTPUT_SUFFIX}"


def _seed_digest(seeds: Sequence[int]) -> str:
    payload = "".join(f"{int(seed)}\n" for seed in seeds)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _named_seed_sets() -> dict[str, tuple[int, ...]]:
    """全部已登记命名批的种子集合（只读）。"""
    sets: dict[str, tuple[int, ...]] = {}
    for name, batch in derive_all_neural_batches().items():
        sets[f"neural:{name}"] = tuple(int(seed) for seed in batch.seeds)
    sets["neural:neural-bc-ref-1"] = tuple(int(seed) for seed in bc_ref_run().seeds)
    for name in QEVAL_BATCHES:
        sets[f"qeval:{name}"] = tuple(
            int(seed) for seed in derive_qeval_batch(name).seeds
        )
    for name in VEVAL_BATCHES:
        sets[f"veval:{name}"] = tuple(
            int(seed) for seed in derive_veval_batch(name).seeds
        )
    for name in TEACHER_BATCHES:
        sets[f"teacher:{name}"] = tuple(
            int(seed) for seed in derive_teacher_batch(name).seeds
        )
    return sets


def _prior_seed_sets(paths: Sequence[str | Path]) -> dict[str, tuple[int, ...]]:
    """读取额外非登记种子报告（JSON 的 ``seeds`` 列表）与两次诊断种子。"""
    sets: dict[str, tuple[int, ...]] = {
        "diagnostic_formal_seeds": tuple(DIAGNOSTIC_SEEDS)
    }
    for raw in paths:
        path = Path(raw)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise StressError(f"读不到 / 解析不了前置种子报告：{path}：{error}") from error
        seeds = payload.get("seeds") if isinstance(payload, Mapping) else None
        if not isinstance(seeds, list) or not all(
            isinstance(seed, int) and not isinstance(seed, bool)
            and 0 <= seed < 1 << 64
            for seed in seeds
        ):
            raise StressError(f"前置种子报告的 seeds 非法：{path}")
        sets[str(path)] = tuple(int(seed) for seed in seeds)
    return sets


def _draw_seeds(
    label: str,
    count: int,
    *,
    forbidden: frozenset[int],
) -> list[int]:
    """按标签独立抽取 64-bit 种子；拒绝保留带 / 已登记 / 已抽过的值。"""
    if not isinstance(label, str) or not label:
        raise StressError("压力批标签必须是非空字符串")
    rng = random.Random(label)
    seen = set(forbidden)
    seeds: list[int] = []
    while len(seeds) < count:
        seed = rng.getrandbits(64)
        if seed in seen or is_registered_band_seed(seed):
            continue
        seen.add(seed)
        seeds.append(seed)
    return seeds


def build_seed_plan(
    *,
    label: str = STRESS_LABEL,
    games: int = STRESS_GAMES,
    prior_seed_reports: Sequence[str | Path] = (),
) -> dict[str, Any]:
    """冻结压力批种子并逐项核对隔离；不写盘、不跑牌局。"""
    games = _require_int(games, "games", low=1, high=STRESS_GAMES)
    named = _named_seed_sets()
    prior = _prior_seed_sets(prior_seed_reports)
    forbidden: set[int] = set()
    for seeds in named.values():
        forbidden.update(seeds)
    for seeds in prior.values():
        forbidden.update(seeds)

    seeds = _draw_seeds(label, games, forbidden=frozenset(forbidden))
    if len(set(seeds)) != games:
        raise StressError("压力批种子出现重复")
    if any(seed < 0 or seed >= 1 << 64 for seed in seeds):
        raise StressError("压力批种子越界")

    overlap_counts = {
        name: len(set(seeds) & set(values))
        for name, values in {**named, **prior}.items()
    }
    nonzero = {name: count for name, count in overlap_counts.items() if count}
    if nonzero:
        raise StressError(f"压力批种子与已登记 / 前置种子相交：{nonzero}")
    reserved = sum(1 for seed in seeds if is_registered_band_seed(seed))
    if reserved:
        raise StressError(f"压力批种子落在保留种子带：{reserved}")

    return {
        "kind": "sameface_v2_stress_seed_plan",
        "schema_version": 2,
        "label": label,
        "action_representation": STRESS_ACTION_REPRESENTATION,
        "versions": _representation_versions(),
        "games": games,
        "seed_sha256": _seed_digest(seeds),
        "seeds": seeds,
        "rng": (
            "python random.Random(label).getrandbits(64)，拒绝已登记 / 前置 / "
            "保留种子带值；按抽取顺序记录"
        ),
        "excluded_set_counts": {
            name: len(values) for name, values in {**named, **prior}.items()
        },
        "overlap_counts": overlap_counts,
        "reserved_band_overlap": reserved,
        "prior_seed_reports": [
            {"path": str(path), "seeds": len(prior[str(Path(path))])}
            for path in prior_seed_reports
        ],
        "diagnostic_seeds": list(DIAGNOSTIC_SEEDS),
        "formal_seed_batch": "neural-bc-1",
        "formal_seed_sha256": (
            "8611b56b80e45fae15ace8c4f15a8415f81c2070a1219ded757a20d47f0771b1"
        ),
        "same_face_policy": SAME_FACE_POLICY_SEMANTIC_V2,
        "notes": [
            "不登记进 seeds.py，不是正式 neural-* 种子批。",
            "抽取顺序即 game_index 顺序；learning_seat = game_index % 3。",
            "正式 12k 种子与已登记命名批只用于隔离核对，不用于本压力批。",
        ],
    }


def action_shape(action: Any) -> str:
    """当前白板出牌动作的可读形状名；未知构造子返回 ``unknown:*``。"""
    if isinstance(action, EndPhase):
        return "end_phase"
    if isinstance(action, Pass):
        return "pass"
    if isinstance(action, Reforge):
        return "reforge"
    if isinstance(action, (UseCard, PlayCard)):
        card = getattr(action, "card", None)
        if getattr(action, "cards", ()):
            return "unknown:use_with_extra_cards"
        if not isinstance(card, CardRef):
            return "unknown:use_without_card_ref"
        if not card.is_virtual and not card.virtual_sources:
            return "use_single_physical"
        if not card.is_virtual:
            return "unknown:physical_with_virtual_sources"
        sources = tuple(int(source) for source in card.virtual_sources)
        if any(source < 0 for source in sources) or len(set(sources)) != len(sources):
            return "unknown:virtual_sources_invalid"
        if not sources:
            return "use_pure_virtual"
        if len(sources) == 1:
            return "use_one_source_virtual"
        if len(sources) == 2:
            return "use_two_source_virtual"
        return "use_three_plus_source_virtual"
    return f"unknown:{getattr(action, 'kind', type(action).__name__)}"


def _record_shapes(stats: dict[str, Any], query: Any) -> None:
    actions = (
        tuple(query.legal_actions)
        + tuple(getattr(query, "transform_actions", ()) or ())
        + tuple(getattr(query, "designation_actions", ()) or ())
    )
    for action in actions:
        shape = action_shape(action)
        stats["shape_counts"][shape] = stats["shape_counts"].get(shape, 0) + 1
        if shape not in KNOWN_SHAPES:
            raise StressError(
                f"seed={stats.get('seed')} seq={getattr(query, 'seq', '?')}："
                f"出现机制清单之外的候选形状 {shape!r}：{action!r}"
            )


def merge_category(group: Any) -> str:
    """该同面组按已签收版本如何归类（strict / v1 / v2）。"""
    if not bool(getattr(group, "equivalent", False)):
        return "unclassified"
    if getattr(group, "strict_equivalent", None) is True:
        return "strict_equivalent"
    actions = tuple(getattr(group, "actions", ()))
    if actions and all(
        _semantic_scope_action(action, policy=SAME_FACE_POLICY_SEMANTIC_V1)
        for action in actions
    ):
        return "semantic_v1_relaxed"
    if actions and all(
        _semantic_scope_action(action, policy=SAME_FACE_POLICY_SEMANTIC_V2)
        for action in actions
    ):
        return "semantic_v2_relaxed"
    return "unclassified"


def _empty_stats() -> dict[str, Any]:
    return {
        "pools": 0,
        "public_candidates": 0,
        "base_candidate_groups": 0,
        "public_split_extra_candidates": 0,
        "same_face_groups": 0,
        "merged_same_face": 0,
        "shape_counts": {},
        "merge_classification": {
            category: {"groups": 0, "merged_actions": 0}
            for category in MERGE_CATEGORIES
        },
    }


def _record_pool(stats: dict[str, Any], pool: Any) -> None:
    if pool.same_face_policy != SAME_FACE_POLICY_SEMANTIC_V2:
        raise StressError(
            f"压力批候选池策略不是 semantic-v2：{pool.same_face_policy!r}"
        )
    stats["pools"] += 1
    candidates = tuple(getattr(pool, "candidates", ()))
    stats["public_candidates"] += len(candidates)
    base_keys = {
        json.dumps(
            candidate.normalized,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        for candidate in candidates
    }
    stats["base_candidate_groups"] += len(base_keys)
    stats["public_split_extra_candidates"] += len(candidates) - len(base_keys)
    stats["same_face_groups"] += len(pool.same_face_groups)
    stats["merged_same_face"] += int(pool.merged_same_face)
    for group in pool.same_face_groups:
        category = merge_category(group)
        if category == "unclassified":
            raise StressError(f"同面组无法按 strict / v1 / v2 归类：{group.key}")
        bucket = stats["merge_classification"][category]
        bucket["groups"] += 1
        bucket["merged_actions"] += len(group.actions) - 1


def _error_fields(error: BaseException) -> dict[str, Any]:
    return {
        "error_type": type(error).__name__,
        "error": str(error),
    }


def run_stress_shard(task: Mapping[str, Any]) -> dict[str, Any]:
    """一个压力分片：顺序跑切片；首个冲突 / 错误即返回实际完成局。"""
    task_id = str(task["task_id"])
    label = str(task["label"])
    games = list(task["games"])
    stop_file = Path(task["stop_file"])
    deadline = float(task["deadline_monotonic"])
    started = time.perf_counter()
    entries: list[dict[str, Any]] = []
    games_completed = 0
    status = "complete"
    error_text: str | None = None
    holder: dict[str, Any] = {"stats": None}
    original_build = collect.build_candidate_pool

    def wrapped(query, *, seed, learning_seat, engine=None, same_face_policy):
        stats = holder["stats"]
        if stats is None:
            raise StressError(f"seed={seed}：压力分片没有当前局统计")
        stats["seed"] = seed
        _record_shapes(stats, query)
        pool = original_build(
            query,
            seed=seed,
            learning_seat=learning_seat,
            engine=engine,
            same_face_policy=same_face_policy,
        )
        _record_pool(stats, pool)
        return pool

    try:
        version = collect._teacher_version_for(collect.TEACHER_REF)
    except Exception as error:  # noqa: BLE001 - 返回失败账本
        return {
            "task_id": task_id,
            "status": "failed",
            "games": [],
            "games_started": 0,
            "games_completed": 0,
            "elapsed_seconds": round(time.perf_counter() - started, 6),
            "peak_rss_mib": storage.peak_rss_mib(),
            "error": f"无法加载教师 {collect.TEACHER_REF}：{type(error).__name__}: {error}",
        }

    collect.build_candidate_pool = wrapped  # type: ignore[assignment]
    try:
        for game in games:
            if stop_file.exists():
                status = "stopped"
                break
            if time.monotonic() > deadline:
                status = "failed"
                error_text = "超过压力测试墙钟硬上限"
                break
            if storage.current_rss_mib() > storage.WORKER_MEMORY_LIMIT_MIB:
                status = "failed"
                error_text = (
                    f"worker RSS {storage.current_rss_mib():.1f} MiB 超过上限 "
                    f"{storage.WORKER_MEMORY_LIMIT_MIB:.1f} MiB"
                )
                break
            seed = int(game["seed"])
            game_index = int(game["game_index"])
            learning_seat = int(game["learning_seat"])
            stats = _empty_stats()
            holder["stats"] = stats
            t0 = time.perf_counter()
            try:
                decisions, record = collect.collect_game(
                    collect.GameSpec(
                        seed=seed,
                        game_index=game_index,
                        split=collect.DIAGNOSTIC_SPLIT,
                        split_index=game_index,
                        learning_seat=learning_seat,
                    ),
                    teacher_version=version,
                    code_commit=task["code_commit"],
                    environment={
                        "mode": "sameface-v2-material-before-2d-stress",
                        "stress_label": label,
                        "action_representation": STRESS_ACTION_REPRESENTATION,
                        "snapshot_schema_version": SNAPSHOT_SCHEMA_VERSION,
                        "feature_schema_version": FEATURE_SCHEMA_VERSION,
                        "action_schema_version": ACTION_SCHEMA_VERSION,
                        "feature_schema_sha256": FEATURE_SCHEMA_SHA,
                    },
                    same_face_policy=SAME_FACE_POLICY_SEMANTIC_V2,
                    allow_diagnostic_split=True,
                )
            except Exception as error:  # noqa: BLE001 - 保留该局失败证据
                entry = {
                    "seed": seed,
                    "game_index": game_index,
                    "learning_seat": learning_seat,
                    "status": "error",
                    "elapsed_seconds": round(time.perf_counter() - t0, 6),
                    **_error_fields(error),
                    "merge_stats": stats,
                }
                entries.append(entry)
                status = "failed"
                error_text = f"seed={seed} game_index={game_index}：{type(error).__name__}: {error}"
                break
            games_completed += 1
            outcome = record.get("outcome", {})
            entries.append(
                {
                    "seed": seed,
                    "game_index": game_index,
                    "learning_seat": learning_seat,
                    "status": "complete",
                    "decisions": len(decisions),
                    "elapsed_seconds": round(time.perf_counter() - t0, 6),
                    "outcome": {
                        "result": outcome.get("result"),
                        "winners": list(outcome.get("winners", ())),
                        "side": outcome.get("side"),
                        "reason": outcome.get("reason"),
                    },
                    "merge_stats": stats,
                }
            )
    finally:
        collect.build_candidate_pool = original_build  # type: ignore[assignment]

    return {
        "task_id": task_id,
        "status": status,
        "games": entries,
        "games_started": len(entries),
        "games_completed": games_completed,
        "elapsed_seconds": round(time.perf_counter() - started, 6),
        "peak_rss_mib": storage.peak_rss_mib(),
        "error": error_text,
    }


def _empty_aggregate() -> dict[str, Any]:
    return {
        "games_requested": 0,
        "games_started": 0,
        "games_completed": 0,
        "games_failed": 0,
        "decisions": 0,
        "pools": 0,
        "public_candidates": 0,
        "base_candidate_groups": 0,
        "public_split_extra_candidates": 0,
        "same_face_groups": 0,
        "merged_same_face": 0,
        "shape_counts": {},
        "merge_classification": {
            category: {"groups": 0, "merged_actions": 0}
            for category in MERGE_CATEGORIES
        },
    }


def _accumulate_game(aggregate: dict[str, Any], entry: Mapping[str, Any]) -> None:
    if not isinstance(entry, Mapping):
        return
    aggregate["games_started"] += 1
    if entry.get("status") == "complete":
        aggregate["games_completed"] += 1
        aggregate["decisions"] += int(entry.get("decisions", 0))
    else:
        aggregate["games_failed"] += 1
    stats = entry.get("merge_stats") or {}
    aggregate["pools"] += int(stats.get("pools", 0))
    aggregate["public_candidates"] += int(stats.get("public_candidates", 0))
    aggregate["base_candidate_groups"] += int(stats.get("base_candidate_groups", 0))
    aggregate["public_split_extra_candidates"] += int(
        stats.get("public_split_extra_candidates", 0)
    )
    aggregate["same_face_groups"] += int(stats.get("same_face_groups", 0))
    aggregate["merged_same_face"] += int(stats.get("merged_same_face", 0))
    for category, count in (stats.get("merge_classification") or {}).items():
        bucket = aggregate["merge_classification"][category]
        bucket["groups"] += int(count.get("groups", 0))
        bucket["merged_actions"] += int(count.get("merged_actions", 0))
    for shape, count in (stats.get("shape_counts") or {}).items():
        aggregate["shape_counts"][shape] = (
            aggregate["shape_counts"].get(shape, 0) + int(count)
        )


def _entry_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _entry_sort_key(entry: Any) -> int:
    if not isinstance(entry, Mapping):
        return -1
    game_index = _entry_int(entry.get("game_index"))
    return -1 if game_index is None else game_index


def _validate_result_entries(
    entries: Sequence[Mapping[str, Any]],
    plan: Mapping[str, Any],
    games: int,
) -> list[dict[str, Any]]:
    """逐局核对 scheduler 返回账本：唯一、完整、seed / seat 与计划错绑都拒绝。"""
    errors: list[dict[str, Any]] = []
    if plan.get("games") != games:
        errors.append(
            {
                "task_id": "results",
                "error": f"种子计划 games={plan.get('games')!r} 与请求 {games} 不一致",
            }
        )
    seeds = plan.get("seeds")
    if not isinstance(seeds, (list, tuple)) or len(seeds) != games:
        errors.append(
            {
                "task_id": "results",
                "error": f"种子计划长度 {len(seeds) if isinstance(seeds, (list, tuple)) else '?'} "
                f"与请求 {games} 不一致",
            }
        )
        return errors
    expected_seeds: dict[int, int] = {}
    for index in range(games):
        seed = _entry_int(seeds[index])
        if seed is None:
            errors.append(
                {"task_id": "results", "error": f"种子计划第 {index} 项不是整数"}
            )
            continue
        expected_seeds[index] = seed
    seen: dict[int, Mapping[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, Mapping):
            errors.append({"task_id": "results", "error": "逐局结果不是对象"})
            continue
        game_index = _entry_int(entry.get("game_index"))
        seed = _entry_int(entry.get("seed"))
        learning_seat = _entry_int(entry.get("learning_seat"))
        if game_index is None or seed is None or learning_seat is None:
            errors.append(
                {
                    "task_id": "results",
                    "error": (
                        "逐局结果缺整数 game_index / seed / learning_seat："
                        f"{entry.get('game_index')!r} / {entry.get('seed')!r} / "
                        f"{entry.get('learning_seat')!r}"
                    ),
                }
            )
            continue
        if game_index not in expected_seeds:
            errors.append(
                {"task_id": "results", "error": f"非预期 game_index={game_index}"}
            )
            continue
        if game_index in seen:
            errors.append(
                {"task_id": "results", "error": f"重复 game_index={game_index}"}
            )
            continue
        seen[game_index] = entry
        if seed != expected_seeds[game_index]:
            errors.append(
                {
                    "task_id": "results",
                    "error": (
                        f"game_index={game_index} seed 错绑："
                        f"{seed} != {expected_seeds[game_index]}"
                    ),
                }
            )
        if learning_seat != game_index % 3:
            errors.append(
                {
                    "task_id": "results",
                    "error": (
                        f"game_index={game_index} learning_seat 错绑："
                        f"{learning_seat} != {game_index % 3}"
                    ),
                }
            )
    missing = [index for index in range(games) if index not in seen]
    if missing:
        errors.append(
            {
                "task_id": "results",
                "error": f"缺少 game_index：{missing}",
            }
        )
    return errors


def _parse_prior_reports(values: Sequence[str] | None) -> tuple[Path, ...]:
    if values:
        return tuple(Path(value) for value in values)
    return DEFAULT_PRIOR_SEED_REPORTS


def _print_json(payload: Mapping[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), flush=True)


def _plan_summary(plan: Mapping[str, Any], *, output_dir: Path | None = None) -> dict[str, Any]:
    return {
        "kind": plan["kind"],
        "label": plan["label"],
        "games": plan["games"],
        "seed_sha256": plan["seed_sha256"],
        "overlap_counts": plan["overlap_counts"],
        "reserved_band_overlap": plan["reserved_band_overlap"],
        "same_face_policy": plan["same_face_policy"],
        "action_representation": plan.get("action_representation"),
        "versions": plan.get("versions"),
        "output_dir": None if output_dir is None else str(output_dir),
    }


def run_stress(
    *,
    output_root: str | Path = STRESS_DEFAULT_OUTPUT_ROOT,
    label: str = STRESS_LABEL,
    games: int = STRESS_GAMES,
    workers: int = STRESS_WORKERS,
    max_minutes: float = STRESS_MAX_MINUTES,
    prior_seed_reports: Sequence[str | Path] = DEFAULT_PRIOR_SEED_REPORTS,
    output_dir: str | Path | None = None,
) -> dict[str, Any]:
    """运行 2,000 局压力批并写独立报告；不碰正式批 / 账本。"""
    if not isinstance(max_minutes, (int, float)) or isinstance(max_minutes, bool):
        raise StressError(f"max_minutes 必须是数值：{max_minutes!r}")
    if not 0 < float(max_minutes) <= STRESS_MAX_MINUTES:
        raise StressError(f"max_minutes 必须在 (0, {STRESS_MAX_MINUTES}] 内")
    _require_int(games, "games", low=1, high=STRESS_GAMES)
    _require_int(workers, "workers", low=1, high=STRESS_MAX_WORKERS)

    root = storage.require_run_root(Path(output_root).resolve(strict=False))
    target = (
        Path(output_dir).resolve(strict=False)
        if output_dir is not None
        else storage.run_directory(root, _stress_output_name(label))
    )
    formal = FORMAL_RUNS_ROOT.resolve(strict=False)
    if target == formal or formal in target.parents:
        raise StressError(f"压力测试输出不得落在正式 runs 根：{target}")
    if target.exists():
        raise StressError(f"压力测试输出目录已存在，拒绝覆盖 / 续跑：{target}")
    git = storage.git_state()
    if git.get("dirty") is not False:
        raise StressError(f"正式压力批要求干净工作树：{git}")
    storage.require_free_space(root, 1 << 30, label="2,000 局压力测试")

    started = time.monotonic()
    plan = build_seed_plan(
        label=label,
        games=games,
        prior_seed_reports=prior_seed_reports,
    )
    deadline = started + float(max_minutes) * 60.0
    target.mkdir(parents=True, exist_ok=False)
    storage.atomic_write_json(target / "stress-plan.json", plan)
    stop_file = collect.new_stop_file(target, label="stress")
    tasks = []
    for start in range(0, games, STRESS_SHARD_GAMES):
        chunk = list(range(start, min(start + STRESS_SHARD_GAMES, games)))
        tasks.append(
            {
                "task_id": f"stress/{start // STRESS_SHARD_GAMES:05d}",
                "label": label,
                "games": [
                    {
                        "seed": int(plan["seeds"][index]),
                        "game_index": index,
                        "learning_seat": index % 3,
                    }
                    for index in chunk
                ],
                "code_commit": git.get("commit"),
                "deadline_monotonic": deadline,
                "stop_file": str(stop_file),
            }
        )

    controller_error: str | None = None
    scheduler_result: dict[str, Any] | None = None
    peak_parent = 0.0

    def check_guard() -> None:
        nonlocal peak_parent
        current = storage.current_rss_mib()
        peak_parent = max(peak_parent, current)
        if current > storage.PARENT_MEMORY_LIMIT_MIB:
            raise storage.MemoryLimitError(
                f"parent RSS {current:.1f} MiB 超过上限 "
                f"{storage.PARENT_MEMORY_LIMIT_MIB:.1f} MiB"
            )
        if time.monotonic() > deadline:
            raise StressError("超过压力测试墙钟硬上限")

    def on_result(_result: Mapping[str, Any]) -> None:
        check_guard()

    try:
        check_guard()
        with ProcessPoolExecutor(
            max_workers=min(workers, len(tasks)),
            mp_context=collect._pool_context(),
        ) as executor:
            scheduler_result = collect.run_bounded_tasks(
                tasks,
                executor=executor,
                task_fn=run_stress_shard,
                max_in_flight=workers,
                stop_file=stop_file,
                poll=check_guard,
                on_result=on_result,
                poll_interval=1.0,
            )
    except Exception as error:  # noqa: BLE001 - 控制器错误也要写报告
        controller_error = f"{type(error).__name__}: {error}"
        if scheduler_result is None:
            scheduler_result = {
                "results": [],
                "errors": [{"task_id": "controller", "error": controller_error}],
                "tasks_total": len(tasks),
                "tasks_submitted": 0,
                "tasks_not_submitted": len(tasks),
                "tasks_completed": 0,
                "tasks_failed": 0,
                "tasks_stopped": 0,
                "stop_requested": True,
            }
    finally:
        try:
            stop_file.unlink(missing_ok=True)
        except OSError:
            pass

    assert scheduler_result is not None
    scheduler_results = list(scheduler_result.get("results", ()))
    all_entries = sorted(
        (
            entry
            for result in scheduler_results
            for entry in result.get("games", ())
        ),
        key=_entry_sort_key,
    )
    # 统一从调度器返回的逐局账本汇总，避免与 on_result 重复计数。
    aggregate = _empty_aggregate()
    for entry in all_entries:
        _accumulate_game(aggregate, entry)
    aggregate["games_requested"] = games

    wall_seconds = round(time.monotonic() - started, 6)
    wall_limit_seconds = float(max_minutes) * 60.0
    peak_parent = max(peak_parent, storage.peak_rss_mib())
    peak_worker = max(
        (float(result.get("peak_rss_mib", 0.0)) for result in scheduler_results),
        default=0.0,
    )
    worker_seconds = round(
        sum(float(result.get("elapsed_seconds", 0.0)) for result in scheduler_results),
        6,
    )
    failure_errors = list(scheduler_result.get("errors", ()))
    if controller_error:
        failure_errors.insert(0, {"task_id": "controller", "error": controller_error})
    failure_errors.extend(_validate_result_entries(all_entries, plan, games))
    if peak_worker > storage.WORKER_MEMORY_LIMIT_MIB:
        failure_errors.append(
            {
                "task_id": "memory",
                "error": (
                    f"worker 峰值 RSS {peak_worker:.1f} MiB 超过上限 "
                    f"{storage.WORKER_MEMORY_LIMIT_MIB:.1f} MiB"
                ),
            }
        )
    if peak_parent > storage.PARENT_MEMORY_LIMIT_MIB:
        failure_errors.append(
            {
                "task_id": "memory",
                "error": (
                    f"parent 峰值 RSS {peak_parent:.1f} MiB 超过上限 "
                    f"{storage.PARENT_MEMORY_LIMIT_MIB:.1f} MiB"
                ),
            }
        )
    if wall_seconds > wall_limit_seconds:
        failure_errors.append(
            {
                "task_id": "wall",
                "error": (
                    f"最终墙钟 {wall_seconds:.3f}s 超过上限 "
                    f"{wall_limit_seconds:.3f}s"
                ),
            }
        )
    scheduler_mismatch = (
        scheduler_result.get("tasks_total") != len(tasks)
        or scheduler_result.get("tasks_completed") != len(tasks)
        or scheduler_result.get("tasks_failed") != 0
        or scheduler_result.get("tasks_stopped") != 0
        or scheduler_result.get("tasks_not_submitted") != 0
    )
    if scheduler_mismatch:
        failure_errors.append(
            {"task_id": "scheduler", "error": "调度器任务账本与计划不一致"}
        )
    if aggregate["games_completed"] != games and not failure_errors:
        failure_errors.append(
            {
                "task_id": "summary",
                "error": (
                    f"完成 {aggregate['games_completed']} / {games} 局，"
                    f"失败 {aggregate['games_failed']} 局"
                ),
            }
        )
    failed = (
        controller_error is not None
        or bool(failure_errors)
        or scheduler_mismatch
        or aggregate["games_completed"] != games
        or aggregate["games_failed"] != 0
    )
    report = {
        "kind": "sameface_v2_stress_report",
        "schema_version": 2,
        "status": "failed" if failed else "complete",
        "label": label,
        "action_representation": STRESS_ACTION_REPRESENTATION,
        "versions": _representation_versions(),
        "same_face_policy": SAME_FACE_POLICY_SEMANTIC_V2,
        "teacher_ref": collect.TEACHER_REF,
        "code": git,
        "seed_plan": _plan_summary(plan, output_dir=target),
        "games": aggregate,
        "budget": {
            "games_max": STRESS_GAMES,
            "workers": workers,
            "max_minutes": float(max_minutes),
            "wall_limit_seconds": wall_limit_seconds,
            "wall_seconds": wall_seconds,
            "worker_seconds": worker_seconds,
            "peak_worker_rss_mib": peak_worker,
            "peak_worker_limit_mib": storage.WORKER_MEMORY_LIMIT_MIB,
            "peak_parent_rss_mib": peak_parent,
            "peak_parent_limit_mib": storage.PARENT_MEMORY_LIMIT_MIB,
            "retries": 0,
        },
        "scheduler": {
            key: scheduler_result.get(key)
            for key in (
                "tasks_total",
                "tasks_submitted",
                "tasks_not_submitted",
                "tasks_completed",
                "tasks_failed",
                "tasks_stopped",
                "stop_requested",
            )
        },
        "errors": failure_errors,
        "formal_data_written": False,
        "output_dir": str(target),
        "games_file": str(target / "stress-games.jsonl"),
        "plan_file": str(target / "stress-plan.json"),
        "notes": [
            "非登记诊断批；不写正式 runs / 账本，不进入正式 12k / 88,112 局分母。",
            "按审查卡：8 workers、20 分钟硬上限、无重试；任何失败即停。",
            "每局只保存总结 / 统计，不保存正式训练快照。",
        ],
    }
    storage.atomic_write_text(
        target / "stress-games.jsonl",
        "".join(
            json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n"
            for entry in all_entries
        ),
    )
    storage.atomic_write_json(target / "stress-report.json", report)
    if failed:
        storage.atomic_write_json(
            target / "stress-failure.json",
            {
                "kind": "sameface_v2_stress_failure",
                "schema_version": 2,
                "label": label,
                "action_representation": STRESS_ACTION_REPRESENTATION,
                "versions": _representation_versions(),
                "status": "failed",
                "errors": failure_errors,
                "games_completed": aggregate["games_completed"],
                "games_failed": aggregate["games_failed"],
                "games_started": aggregate["games_started"],
                "games_requested": games,
                "same_face_policy": SAME_FACE_POLICY_SEMANTIC_V2,
                "formal_data_written": False,
            },
        )
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "semantic-v2 的 2,000 局非登记压力测试。"
            "默认只展示计划；真正运行必须显式 --execute。"
        )
    )
    parser.add_argument("--check-only", action="store_true", help="只核对隔离与计划，不跑牌局")
    parser.add_argument("--execute", action="store_true", help="运行非登记压力批（需另行授权）")
    parser.add_argument("--label", default=STRESS_LABEL)
    parser.add_argument("--games", type=int, default=STRESS_GAMES)
    parser.add_argument("--workers", type=int, default=STRESS_WORKERS)
    parser.add_argument("--max-minutes", type=float, default=STRESS_MAX_MINUTES)
    parser.add_argument("--output-root", default=str(STRESS_DEFAULT_OUTPUT_ROOT))
    parser.add_argument(
        "--prior-seed-report",
        action="append",
        default=None,
        help="额外前置非登记种子报告（可重复）；缺省读取已记录的 smoke-report",
    )
    args = parser.parse_args(argv)
    if args.check_only == args.execute:
        parser.error("必须且只能指定 --check-only 或 --execute")
    prior_reports = _parse_prior_reports(args.prior_seed_report)
    try:
        if args.check_only:
            root = storage.require_run_root(
                Path(args.output_root).resolve(strict=False)
            )
            plan = build_seed_plan(
                label=args.label,
                games=args.games,
                prior_seed_reports=prior_reports,
            )
            target = storage.run_directory(root, args.label)
            _print_json({**_plan_summary(plan, output_dir=target), "mode": "check-only"})
            return 0
        report = run_stress(
            output_root=args.output_root,
            label=args.label,
            games=args.games,
            workers=args.workers,
            max_minutes=args.max_minutes,
            prior_seed_reports=prior_reports,
        )
        _print_json(
            {
                "mode": "execute",
                "status": report["status"],
                "label": report["label"],
                "games": report["games"],
                "budget": report["budget"],
                "errors": report["errors"],
                "output_dir": report["output_dir"],
            }
        )
        return 0 if report["status"] == "complete" else 1
    except StressError as error:
        print(f"STRESS_ERROR: {error}", file=sys.stderr)
        return 2
    except (storage.StorageError, OSError, ValueError) as error:
        print(f"STRESS_ERROR: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

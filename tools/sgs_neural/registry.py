"""运行登记 / 防重 / 断点续跑校验与预算账本（ai-neural-pilot 票 04；spec §4.7–§4.8）。

本模块是纯 Python（**不 import NumPy**），给票 04 的正式运行单与后续训练 / 评估使用：

1. 按「协议版本 + 批名 / 种子清单 sha + 阶段 + 模型 / 对照版本 + 代码 commit + 环境摘要」
   登记唯一 run；键只看身份，**不看 run-name / run-dir**。登记前对全部扫描根（含归档与
   其他工作目录）做**递归**扫描，并用每键文件锁 + 原子写保证只有一个 primary；显式
   ``primary=False, replicate_of=<primary run_id>`` 才允许独立的重复验证，单独标记。
2. 训练块级续跑只在块边界接受，权重 / 优化器 / 批次种子 / 已完成块摘要 / 策略版本必须
   全部一致；评估批次必须整批齐全，半批不得拼装，并留下 ``status="invalid"`` 的报告。
3. spec §4.8 的正式计划与账本：88,112 局 = 正式 87,600 + 短测 512；A/B/C 加权成本与
   24 小时（86,400 秒）预算复核；按实际记录分别汇总 formal / audit / failure / retry /
   replicate 与 reuse，重复验证永不并入正式样本。

**存储约定**：每条登记记录同时写到 ``<run_dir>/run-registry.json`` 与
``<index_root>/<protocol>/records/<run_key>/<run_id>/run-registry.json``，两份内容相同；
扫描时按 ``(run_key, run_id)`` 去重，``revision`` 最高的副本为准，同一 revision 内容冲突
即 fail-closed。记录文件损坏、身份与 ``run_key`` 不一致、同一键出现多个 primary 都会
报 :class:`RegistryError`，不静默跳过。
"""

from __future__ import annotations

import copy
import fcntl
import json
import math
import os
import re
import socket
from collections.abc import Iterable, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from . import storage

__all__ = [
    "BC_DEMO_GAMES",
    "BC_QUALITY_REFERENCE_GAMES",
    "CHECKPOINT_BINDING_FIELDS",
    "COST_BUCKETS",
    "COST_GROUPS",
    "CoverageError",
    "DEFAULT_PROTOCOL",
    "DEV_GAMES",
    "DIRECT_CONFRONTATION_GAMES",
    "DuplicateRunError",
    "EXECUTION_CATEGORIES",
    "EvaluationBatchError",
    "FINAL_GAMES",
    "FORMAL_GAMES",
    "FORMAL_GROUP_GAMES",
    "FORMAL_PLAN",
    "PPO_TRAIN_DOUBLE_GAMES",
    "PPO_TRAIN_SINGLE_GAMES",
    "REGISTRY_RECORD_FILENAME",
    "REGISTRY_RECORD_KIND",
    "REGISTRY_SCHEMA_VERSION",
    "RUN_IDENTITY_FIELDS",
    "ReplicateError",
    "RegistryError",
    "RegistryLockError",
    "ResumeError",
    "SHORT_EARLY_GROUPS",
    "SHORT_REMAINING_GAMES",
    "SHORT_TEST_GAMES",
    "TICKET02_SHORT_EARLY_GAMES",
    "TICKET03_EXECUTED",
    "TICKET04_PROTOCOL",
    "TICKET08_BALANCE_AFTER_TICKET05_SECONDS",
    "TICKET08_CAP_SECONDS",
    "TICKET08_FORK_REGISTRY_PROTOCOL",
    "TICKET08_GROUPS",
    "TICKET08_PLAN",
    "TICKET08_PLANNED_GAMES",
    "TICKET08_PLANNED_SECONDS",
    "TICKET08_PROTOCOL",
    "TICKET08_RESERVE_SECONDS",
    "TICKET08_ROWS",
    "TOTAL_BUDGET_SECONDS",
    "TOTAL_PLANNED_GAMES",
    "RunRegistry",
    "account_executions",
    "build_run_identity",
    "bundle_sha256",
    "check_coverage",
    "checkpoint_binding",
    "completed_blocks_digest",
    "deal_sha256",
    "recompose_formal_cost",
    "run_key",
    "scan_roots_digest",
    "validate_checkpoint_resume",
    "validate_evaluation_batch",
    "weighted_game_seconds",
]

# ---------------------------------------------------------------------------
# 协议 / 记录格式
# ---------------------------------------------------------------------------

TICKET04_PROTOCOL = "ai-neural-pilot-ticket04"
TICKET08_PROTOCOL = "ai-neural-pilot-ticket08"
TICKET08_FORK_REGISTRY_PROTOCOL = "ai-neural-pilot-ticket08-fork"
DEFAULT_PROTOCOL = TICKET04_PROTOCOL
REGISTRY_RECORD_KIND = "run_registry_record"
REGISTRY_SCHEMA_VERSION = 1
REGISTRY_RECORD_FILENAME = "run-registry.json"

# ---------------------------------------------------------------------------
# spec §4.8：正式计划与成本分组
# ---------------------------------------------------------------------------

BC_DEMO_GAMES = 12_000
PPO_TRAIN_SINGLE_GAMES = 31_000
PPO_TRAIN_DOUBLE_GAMES = 17_000
DEV_GAMES = 7_168
FINAL_GAMES = 16_384
BC_QUALITY_REFERENCE_GAMES = 2_000
DIRECT_CONFRONTATION_GAMES = 2_048
SHORT_TEST_GAMES = 512
TICKET02_SHORT_EARLY_GAMES = 64
SHORT_REMAINING_GAMES = 448
SHORT_EARLY_GROUPS: dict[str, int] = {"A": 24, "B": 24, "C": 16}
TOTAL_BUDGET_SECONDS = 86_400.0

COST_GROUPS: tuple[str, ...] = ("A", "B", "C")
FORMAL_GROUP_GAMES: dict[str, int] = {
    "A": BC_DEMO_GAMES,
    "B": (
        PPO_TRAIN_SINGLE_GAMES
        + DEV_GAMES
        + FINAL_GAMES
        + BC_QUALITY_REFERENCE_GAMES
    ),
    "C": PPO_TRAIN_DOUBLE_GAMES + DIRECT_CONFRONTATION_GAMES,
}
FORMAL_GAMES = 87_600
TOTAL_PLANNED_GAMES = 88_112

FORMAL_PLAN: dict[str, Any] = {
    "formal_games": FORMAL_GAMES,
    "short_games": SHORT_TEST_GAMES,
    "total_games": TOTAL_PLANNED_GAMES,
    "groups": dict(FORMAL_GROUP_GAMES),
    "plan_items": {
        "bc_demos": BC_DEMO_GAMES,
        "ppo_train_single": PPO_TRAIN_SINGLE_GAMES,
        "ppo_train_double": PPO_TRAIN_DOUBLE_GAMES,
        "dev": DEV_GAMES,
        "final": FINAL_GAMES,
        "bc_quality_reference": BC_QUALITY_REFERENCE_GAMES,
        "direct": DIRECT_CONFRONTATION_GAMES,
        "short_test": SHORT_TEST_GAMES,
    },
    "short": {
        "early_games": TICKET02_SHORT_EARLY_GAMES,
        "early_groups": dict(SHORT_EARLY_GROUPS),
        "remaining_games": SHORT_REMAINING_GAMES,
    },
}
"""冻结的 88,112 局计划。短测单列；BC/BC+ 训练复用示范，不另计 12,000 局执行。"""

TICKET08_PLANNED_SECONDS = 45_477.0
TICKET08_CAP_SECONDS = 50_000.0
TICKET08_BALANCE_AFTER_TICKET05_SECONDS = 66_531.0
TICKET08_RESERVE_SECONDS = 3_600.0
TICKET08_PLANNED_GAMES = 71_696
TICKET08_GROUPS: dict[str, int] = {"B": 71_172, "C": 524}
TICKET08_ROWS: tuple[dict[str, Any], ...] = (
    {
        "item": "no_snapshot_train",
        "games": 40_000,
        "groups": {"B": 40_000},
        "planned_seconds": 25_616.0,
        "reuses_ticket05_control": False,
    },
    {
        "item": "new_dev_checkpoints",
        "games": 5_120,
        "groups": {"B": 5_120},
        "planned_seconds": 2_561.0,
        "reuses_ticket05_control": False,
    },
    {
        "item": "final_six_arm",
        "games": 24_576,
        "groups": {"B": 24_576},
        "planned_seconds": 12_292.0,
        "reuses_ticket05_control": False,
    },
    {
        "item": "control_equivalence_preflight",
        "games": 2_000,
        "groups": {"B": 1_476, "C": 524},
        "planned_seconds": 1_408.0,
        "reuses_ticket05_control": True,
    },
    {
        "item": "reserve",
        "games": 0,
        "groups": {},
        "planned_seconds": 3_600.0,
        "reuses_ticket05_control": False,
    },
)
TICKET08_PLAN: dict[str, Any] = {
    "protocol": TICKET08_PROTOCOL,
    "planned_games": TICKET08_PLANNED_GAMES,
    "planned_seconds": TICKET08_PLANNED_SECONDS,
    "cap_seconds": TICKET08_CAP_SECONDS,
    "balance_after_ticket05_seconds": TICKET08_BALANCE_AFTER_TICKET05_SECONDS,
    "remaining_after_plan_seconds": (
        TICKET08_BALANCE_AFTER_TICKET05_SECONDS - TICKET08_PLANNED_SECONDS
    ),
    "groups": dict(TICKET08_GROUPS),
    "rows": [dict(row) for row in TICKET08_ROWS],
    "reserve_seconds": TICKET08_RESERVE_SECONDS,
    "fork_prefix_blocks_per_line": 4,
    "fork_new_games_per_line": 20_000,
    "control_equivalence_preflight_games": 2_000,
    "final_batch": "neural-final-2",
    "final_arms": 6,
    "final_deals": 4_096,
}
"""票 08 已签方案预算：新训练 / 新 dev / 六臂最终 / 2,000 局对照预检 + 3,600s 预留。

`neural-final-2` 只读一次；旧 mixed control 复用须先通过 1 块等价预检，失败时 20k control
回退不在本计划内（另需授权）。fork 前缀 4k 不重复计新局，所以新训练只算 2×20,000 局。
"""

COST_BUCKETS: tuple[str, ...] = (
    "short_test_execution",
    "training_update_checkpoint",
    "short_test_overhead",
    "reserve",
)
"""预算复核必需的非游戏分桶（秒）；``weighted_game_seconds`` 另算正式 87,600 局。"""

TICKET03_EXECUTED: tuple[dict[str, Any], ...] = (
    {
        "run_id": "neural-bc-1",
        "plan_item": "bc_demos",
        "category": "formal",
        "group": "A",
        "games": BC_DEMO_GAMES,
        "reused": False,
    },
    {
        "run_id": "neural-bc-ref-1",
        "plan_item": "bc_quality_reference",
        "category": "formal",
        "group": "B",
        "games": BC_QUALITY_REFERENCE_GAMES,
        "reused": False,
    },
)
"""票 03 已执行的计数：12,000 局 BC 示范（A）与 2,000 局 BC/BC+ 参照（B，新的执行）。

BC+ 训练复用同一份示范不需要另计执行；不要把它写成新的 12,000 局。
"""

EXECUTION_CATEGORIES: tuple[str, ...] = (
    "formal",
    "audit",
    "failure",
    "retry",
    "replicate",
)
"""实际执行分类：正式 / 审计（含隔离短测的路径测量）/ 失败 / 重试 / 重复验证。"""


# ---------------------------------------------------------------------------
# 错误
# ---------------------------------------------------------------------------


class RegistryError(storage.StorageError):
    """运行登记 / 续跑 / 评估 / 账本错误；一律 fail-closed。"""


class RegistryLockError(RegistryError):
    """同一 run 键正被另一个进程 / 线程持有文件锁。"""


class DuplicateRunError(RegistryError):
    """同一身份已有 primary，或 run_id 在该键下已被占用。"""


class ReplicateError(RegistryError):
    """显式 replicate 缺失、指向不存在的 primary，或标记方式非法。"""


class ResumeError(RegistryError):
    """训练 / 评估断点续跑的绑定不匹配或不在块边界。"""


class CoverageError(RegistryError):
    """实际执行 / 计划覆盖有缺失或多余；``report`` 保存逐项差异。"""

    def __init__(self, message: str, *, report: Mapping[str, Any]) -> None:
        super().__init__(message)
        self.report = dict(report)


class EvaluationBatchError(RegistryError):
    """评估批次不完整 / 损坏；``report`` 的 ``status="invalid"`` 可用于落账。"""

    def __init__(self, message: str, *, report: Mapping[str, Any]) -> None:
        super().__init__(message)
        self.report = dict(report)


# ---------------------------------------------------------------------------
# 计划 / 成本 / 执行账本
# ---------------------------------------------------------------------------


def _non_negative_seconds(value: Any, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RegistryError(f"{label} 必须是非负有限秒数：{value!r}")
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        raise RegistryError(f"{label} 必须是非负有限秒数：{value!r}")
    return number


def _non_negative_int(value: Any, *, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RegistryError(f"{label} 必须是非负整数：{value!r}")
    return int(value)


def weighted_game_seconds(per_group_seconds: Mapping[str, Any]) -> dict[str, Any]:
    """用每组每局秒数计算正式 87,600 局的加权成本。

    ``per_group_seconds`` 必须恰好给出 A / B / C 三组（缺失、额外、负数、布尔、NaN、
    无穷都拒绝）。短测 512 局不在本函数里，按实际测量值另放进预算分桶。
    """
    if not isinstance(per_group_seconds, Mapping):
        raise RegistryError("per_group_seconds 必须是 A/B/C 映射")
    keys = set(per_group_seconds)
    expected = set(COST_GROUPS)
    if keys != expected:
        missing = sorted(expected - keys)
        extra = sorted(keys - expected)
        raise RegistryError(
            f"per_group_seconds 必须恰好包含 A/B/C；缺 {missing}，多 {extra}"
        )
    normalized = {
        group: _non_negative_seconds(
            per_group_seconds[group], label=f"per_group_seconds[{group!r}]"
        )
        for group in COST_GROUPS
    }
    weighted = {
        group: float(FORMAL_GROUP_GAMES[group]) * normalized[group]
        for group in COST_GROUPS
    }
    return {
        "per_group_seconds": normalized,
        "formal_games": dict(FORMAL_GROUP_GAMES),
        "weighted_seconds": weighted,
        "formal_games_total": FORMAL_GAMES,
        "formal_seconds": sum(weighted.values()),
    }


def recompose_formal_cost(
    per_group_seconds: Mapping[str, Any],
    buckets: Mapping[str, Any],
    *,
    budget_seconds: float = TOTAL_BUDGET_SECONDS,
    strict: bool = True,
) -> dict[str, Any]:
    """正式游戏加权秒数 + 非游戏分桶，直接与 86,400 秒比较。

    ``buckets`` 是秒数映射，必需 :data:`COST_BUCKETS` 四项（短测执行、训练 / 更新 /
    检查点、短测开销、预留）；额外分桶也计入总量。超预算默认抛 :class:`RegistryError`；
    ``strict=False`` 时返回 ``within_budget=False`` 的报告，供先写异常账本再停。
    """
    if not isinstance(buckets, Mapping):
        raise RegistryError("预算分桶必须是映射")
    for key in buckets:
        if not isinstance(key, str) or not key:
            raise RegistryError(f"预算分桶名必须是非空字符串：{key!r}")
    missing = [name for name in COST_BUCKETS if name not in buckets]
    if missing:
        raise RegistryError(f"预算分桶缺少必需项：{missing}")
    normalized_buckets = {
        name: _non_negative_seconds(value, label=f"buckets[{name!r}]")
        for name, value in buckets.items()
    }
    budget = _non_negative_seconds(budget_seconds, label="budget_seconds")
    weighted = weighted_game_seconds(per_group_seconds)
    bucket_seconds = sum(normalized_buckets.values())
    total = float(weighted["formal_seconds"]) + bucket_seconds
    within_budget = total <= budget + 1e-9
    report: dict[str, Any] = {
        **weighted,
        "buckets": normalized_buckets,
        "bucket_seconds": bucket_seconds,
        "total_seconds": total,
        "budget_seconds": budget,
        "remaining_seconds": budget - total,
        "within_budget": within_budget,
    }
    if not within_budget and strict:
        raise RegistryError(
            f"预计总时长 {total:.1f} 秒超过 24h 上限 {budget:,.0f} 秒（86,400 秒）；"
            "先停并交缩小方案或优化建议"
        )
    return report


def _record_execution_fields(
    record: Any, *, index: int
) -> tuple[str, str, int, bool, str | None]:
    if not isinstance(record, Mapping):
        raise RegistryError(f"执行记录 #{index} 必须是对象：{record!r}")
    category = record.get("category")
    if category not in EXECUTION_CATEGORIES:
        raise RegistryError(
            f"执行记录 #{index} 的 category 非法：{category!r}；"
            f"允许 {list(EXECUTION_CATEGORIES)}"
        )
    group = record.get("group")
    if group not in COST_GROUPS:
        raise RegistryError(
            f"执行记录 #{index} 的 group 非法：{group!r}；允许 {list(COST_GROUPS)}"
        )
    if "games" not in record:
        raise RegistryError(f"执行记录 #{index} 缺少 games")
    games = _non_negative_int(record["games"], label=f"执行记录 #{index} 的 games")
    if "reused" not in record:
        raise RegistryError(f"执行记录 #{index} 必须显式标记 reused（true=复用，false=新执行）")
    reused = record["reused"]
    if not isinstance(reused, bool):
        raise RegistryError(f"执行记录 #{index} 的 reused 必须是布尔值：{reused!r}")
    plan_item = record.get("plan_item")
    if plan_item is not None and (
        not isinstance(plan_item, str) or not plan_item
    ):
        raise RegistryError(f"执行记录 #{index} 的 plan_item 必须是非空字符串：{plan_item!r}")
    return category, group, games, reused, plan_item


def account_executions(records: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """按实际执行记录汇总新执行 / 复用与 formal / audit / failure / retry / replicate。

    记录是简单映射，字段：

    - ``category``：上面的五类之一；
    - ``group``：A / B / C（按本局神经席数分组）；
    - ``games``：非负整数，实际完成（或失败）的局数；
    - ``reused``：**必须显式给出**的布尔值；``True`` 表示复用既有执行 / 数据，不计入
      ``new_games``，也不进正式样本；
    - ``plan_item``（可选）：对应 ``FORMAL_PLAN["plan_items"]`` 的条目名；
    - 其他字段（如 ``run_id``）原样忽略。

    失败 / 重试 / 审计 / 重复验证都是实际新执行，计入 ``new_games`` 与 ``new_by_*``，
    但只有 ``category="formal"`` 且非复用的记录进入 ``formal_*``。重复验证不会并入正式。
    """
    if isinstance(records, (str, bytes)) or not isinstance(records, Iterable):
        raise RegistryError("records 必须是执行记录的可迭代对象")
    new_by_category = {name: 0 for name in EXECUTION_CATEGORIES}
    reused_by_category = {name: 0 for name in EXECUTION_CATEGORIES}
    new_by_group = {name: 0 for name in COST_GROUPS}
    reused_by_group = {name: 0 for name in COST_GROUPS}
    new_by_plan_item: dict[str, int] = {}
    reused_by_plan_item: dict[str, int] = {}
    formal_by_group = {name: 0 for name in COST_GROUPS}
    formal_by_plan_item: dict[str, int] = {}
    replicate_by_group = {name: 0 for name in COST_GROUPS}
    new_games = 0
    reused_games = 0
    count = 0
    for index, record in enumerate(records):
        category, group, games, reused, plan_item = _record_execution_fields(
            record, index=index
        )
        count += 1
        if reused:
            reused_games += games
            reused_by_category[category] += games
            reused_by_group[group] += games
            if plan_item is not None:
                reused_by_plan_item[plan_item] = (
                    reused_by_plan_item.get(plan_item, 0) + games
                )
            continue
        new_games += games
        new_by_category[category] += games
        new_by_group[group] += games
        if plan_item is not None:
            new_by_plan_item[plan_item] = new_by_plan_item.get(plan_item, 0) + games
        if category == "formal":
            formal_by_group[group] += games
            if plan_item is not None:
                formal_by_plan_item[plan_item] = (
                    formal_by_plan_item.get(plan_item, 0) + games
                )
        if category == "replicate":
            replicate_by_group[group] += games

    return {
        "record_count": count,
        "new_games": new_games,
        "reused_games": reused_games,
        "new_by_category": new_by_category,
        "reused_by_category": reused_by_category,
        "new_by_group": new_by_group,
        "reused_by_group": reused_by_group,
        "new_by_plan_item": dict(sorted(new_by_plan_item.items())),
        "reused_by_plan_item": dict(sorted(reused_by_plan_item.items())),
        "formal_games": new_by_category["formal"],
        "formal_by_group": formal_by_group,
        "formal_by_plan_item": dict(sorted(formal_by_plan_item.items())),
        "replicate_games": new_by_category["replicate"],
        "replicate_by_group": replicate_by_group,
        "audit_games": new_by_category["audit"],
        "failure_games": new_by_category["failure"],
        "retry_games": new_by_category["retry"],
    }


def _count_mapping(value: Any, *, label: str) -> dict[str, int]:
    if not isinstance(value, Mapping):
        raise RegistryError(f"{label} 必须是 名称 → 局数 的映射")
    normalized: dict[str, int] = {}
    for key, count in value.items():
        if not isinstance(key, str) or not key:
            raise RegistryError(f"{label} 的键必须是非空字符串：{key!r}")
        normalized[key] = _non_negative_int(count, label=f"{label}[{key!r}]")
    return normalized


def check_coverage(
    actual: Mapping[str, Any],
    expected: Mapping[str, Any],
    *,
    strict: bool = True,
    label: str = "plan",
) -> dict[str, Any]:
    """逐项比较实际与新计划；缺少 / 多余 / 数量偏差都报告。

    默认 ``strict=True`` 时任何差异抛 :class:`CoverageError`（``report`` 保存差异）；
    ``strict=False`` 时返回同样的报告供写账本。键集合必须一致；一边有零值键、另一边没有
    也算差异（fail-closed）。
    """
    expected_counts = _count_mapping(expected, label="expected")
    actual_counts = _count_mapping(actual, label="actual")
    missing_keys = sorted(set(expected_counts) - set(actual_counts))
    extra_keys = sorted(set(actual_counts) - set(expected_counts))
    missing = {
        key: expected_counts[key] - actual_counts.get(key, 0)
        for key in sorted(expected_counts)
        if expected_counts[key] > actual_counts.get(key, 0)
    }
    extra = {
        key: actual_counts[key] - expected_counts.get(key, 0)
        for key in sorted(actual_counts)
        if actual_counts[key] > expected_counts.get(key, 0)
    }
    ok = not missing_keys and not extra_keys and not missing and not extra
    report: dict[str, Any] = {
        "label": label,
        "ok": ok,
        "expected": expected_counts,
        "actual": actual_counts,
        "missing": missing,
        "extra": extra,
        "missing_keys": missing_keys,
        "extra_keys": extra_keys,
        "missing_games": sum(missing.values()),
        "extra_games": sum(extra.values()),
    }
    if not ok and strict:
        raise CoverageError(
            f"{label} 覆盖不符：缺 {missing or missing_keys}，多 {extra or extra_keys}",
            report=report,
        )
    return report


# ---------------------------------------------------------------------------
# 训练块级续跑 / 评估整批
# ---------------------------------------------------------------------------

CHECKPOINT_BINDING_FIELDS: tuple[str, ...] = (
    "weights_sha256",
    "optimizer_sha256",
    "batch_seeds_sha256",
    "completed_blocks",
    "completed_blocks_digest",
    "policy_version",
    "block_boundary",
)


def completed_blocks_digest(block_digests: Iterable[str]) -> str:
    """按已完成块的次序计算摘要（块内顺序有意义，不排序）。"""
    if isinstance(block_digests, (str, bytes)) or not isinstance(block_digests, Iterable):
        raise RegistryError("block_digests 必须是块摘要的可迭代对象")
    values: list[str] = []
    for index, item in enumerate(block_digests):
        if not isinstance(item, str) or not item:
            raise RegistryError(f"第 {index} 个已完成块摘要必须是非空字符串：{item!r}")
        values.append(item)
    return storage.sha256_text(storage.canonical_json(values))


def _checkpoint_string(value: Any, *, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ResumeError(f"{label} 必须是非空字符串：{value!r}")
    return value


def _checkpoint_state(state: Any, *, label: str) -> dict[str, Any]:
    if not isinstance(state, Mapping):
        raise ResumeError(f"{label} 必须是 checkpoint 绑定对象")
    for name in CHECKPOINT_BINDING_FIELDS:
        if name not in state:
            raise ResumeError(f"{label} 缺少续跑绑定字段：{name}")
    if state.get("partial_block") is True or state.get("block_in_progress") is True:
        raise ResumeError(f"{label} 处于半块 / 块内状态，不能续跑")
    if state["block_boundary"] is not True:
        raise ResumeError(f"{label} 不在块边界（半块 checkpoint 不接受续跑）")
    completed_blocks = _non_negative_int(
        state["completed_blocks"], label=f"{label}.completed_blocks"
    )
    return {
        "weights_sha256": _checkpoint_string(
            state["weights_sha256"], label=f"{label}.weights_sha256"
        ),
        "optimizer_sha256": _checkpoint_string(
            state["optimizer_sha256"], label=f"{label}.optimizer_sha256"
        ),
        "batch_seeds_sha256": _checkpoint_string(
            state["batch_seeds_sha256"], label=f"{label}.batch_seeds_sha256"
        ),
        "completed_blocks": completed_blocks,
        "completed_blocks_digest": _checkpoint_string(
            state["completed_blocks_digest"],
            label=f"{label}.completed_blocks_digest",
        ),
        "policy_version": _checkpoint_string(
            state["policy_version"], label=f"{label}.policy_version"
        ),
        "block_boundary": True,
    }


def checkpoint_binding(
    *,
    weights_sha256: str,
    optimizer_sha256: str,
    batch_seeds_sha256: str,
    completed_blocks: int,
    completed_blocks_digest: str,
    policy_version: str,
) -> dict[str, Any]:
    """生成训练块级续跑需要的绑定字段（只表示**完整块**边界）。"""
    if (
        isinstance(completed_blocks, bool)
        or not isinstance(completed_blocks, int)
        or completed_blocks < 0
    ):
        raise ResumeError(f"completed_blocks 必须是非负整数：{completed_blocks!r}")
    binding = {
        "weights_sha256": _checkpoint_string(
            weights_sha256, label="weights_sha256"
        ),
        "optimizer_sha256": _checkpoint_string(
            optimizer_sha256, label="optimizer_sha256"
        ),
        "batch_seeds_sha256": _checkpoint_string(
            batch_seeds_sha256, label="batch_seeds_sha256"
        ),
        "completed_blocks": int(completed_blocks),
        "completed_blocks_digest": _checkpoint_string(
            completed_blocks_digest, label="completed_blocks_digest"
        ),
        "policy_version": _checkpoint_string(
            policy_version, label="policy_version"
        ),
        "block_boundary": True,
    }
    return binding


def validate_checkpoint_resume(
    previous: Mapping[str, Any],
    current: Mapping[str, Any],
    *,
    next_block: int,
) -> dict[str, Any]:
    """校验块边界续跑：绑定字段全部一致，且 ``next_block == completed_blocks + 1``。

    模型权重、优化器状态、批次 / 种子 sha、已完成块摘要与数量、策略版本任一不同都拒绝；
    checkpoint 标了半块、当前仍想续在同一块内、或试图跳块都拒绝。返回校验后的绑定。
    """
    previous_state = _checkpoint_state(previous, label="previous")
    current_state = _checkpoint_state(current, label="current")
    mismatched = [
        name
        for name in (
            "weights_sha256",
            "optimizer_sha256",
            "batch_seeds_sha256",
            "completed_blocks",
            "completed_blocks_digest",
            "policy_version",
        )
        if previous_state[name] != current_state[name]
    ]
    if mismatched:
        raise ResumeError(f"续跑绑定不匹配：{mismatched}")
    if isinstance(next_block, bool) or not isinstance(next_block, int):
        raise ResumeError(f"next_block 必须是整数：{next_block!r}")
    expected_next = int(current_state["completed_blocks"]) + 1
    if next_block != expected_next:
        raise ResumeError(
            f"不在块边界：已完成 {current_state['completed_blocks']} 块，"
            f"下一块必须是 {expected_next}，实得 {next_block}"
        )
    return {
        "weights_sha256": current_state["weights_sha256"],
        "optimizer_sha256": current_state["optimizer_sha256"],
        "batch_seeds_sha256": current_state["batch_seeds_sha256"],
        "completed_blocks": current_state["completed_blocks"],
        "completed_blocks_digest": current_state["completed_blocks_digest"],
        "policy_version": current_state["policy_version"],
        "block_boundary": True,
        "next_block": next_block,
    }


def _deal_sequence(value: Any, *, label: str) -> tuple[int, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise RegistryError(f"{label} 必须是副 id 的序列")
    identifiers: list[int] = []
    for index, item in enumerate(value):
        if isinstance(item, bool) or not isinstance(item, int):
            raise RegistryError(f"{label}[{index}] 必须是整数副 id：{item!r}")
        identifiers.append(int(item))
    return tuple(identifiers)


def deal_sha256(deal_ids: Iterable[int]) -> str:
    """副 id 清单摘要：排序后每行一个 id + 换行，sha256（与种子清单同一口径）。"""
    if isinstance(deal_ids, (str, bytes)) or not isinstance(deal_ids, Iterable):
        raise RegistryError("deal_ids 必须是整数副 id 的可迭代对象")
    identifiers: list[int] = []
    for index, item in enumerate(deal_ids):
        if isinstance(item, bool) or not isinstance(item, int):
            raise RegistryError(f"第 {index} 个副 id 必须是整数：{item!r}")
        identifiers.append(int(item))
    if len(set(identifiers)) != len(identifiers):
        raise RegistryError("副 id 有重复，不能作为评估批次")
    return storage.sha256_text(
        "".join(f"{identifier}\n" for identifier in sorted(identifiers))
    )


def validate_evaluation_batch(
    *,
    expected_deals: Any,
    completed_deals: Any,
    deal_ids: Sequence[int] | None = None,
    expected_deal_sha: str | None = None,
    strict: bool = True,
) -> dict[str, Any]:
    """校验评估整批：局数齐全、副 id 不重复、不丢副、不补副，且 sha 对得上。

    ``expected_deals`` / ``completed_deals`` 可以是局数（整数）或副 id 序列。若给出期望
    副清单而完成侧没有可核对的副清单、或给了 ``expected_deal_sha`` 却无副清单可核对，
    一律判 invalid（不静默通过）。``strict=True`` 时 invalid 抛
    :class:`EvaluationBatchError`，其 ``report["status"] == "invalid"`` 可直接落账。
    """
    reasons: list[str] = []

    expected_ids: tuple[int, ...] | None
    if isinstance(expected_deals, bool):
        raise RegistryError("expected_deals 不能是布尔值")
    if isinstance(expected_deals, int):
        if expected_deals <= 0:
            raise RegistryError(f"expected_deals 必须是正整数：{expected_deals!r}")
        expected_count = int(expected_deals)
        expected_ids = None
    else:
        expected_ids = _deal_sequence(expected_deals, label="expected_deals")
        if not expected_ids:
            raise RegistryError("expected_deals 不能为空")
        expected_count = len(expected_ids)
        if len(set(expected_ids)) != len(expected_ids):
            reasons.append("expected_deals 有重复")

    if isinstance(completed_deals, bool):
        raise RegistryError("completed_deals 不能是布尔值")
    completed_ids: tuple[int, ...] | None
    if isinstance(completed_deals, int):
        if completed_deals < 0:
            raise RegistryError(f"completed_deals 不能为负：{completed_deals!r}")
        completed_count = int(completed_deals)
        completed_ids = None
    else:
        completed_ids = _deal_sequence(completed_deals, label="completed_deals")
        completed_count = len(completed_ids)
        if len(set(completed_ids)) != len(completed_ids):
            reasons.append("completed_deals 有重复")

    actual_ids: tuple[int, ...] | None = completed_ids
    if deal_ids is not None:
        deal_sequence = _deal_sequence(deal_ids, label="deal_ids")
        if len(set(deal_sequence)) != len(deal_sequence):
            reasons.append("deal_ids 有重复")
        if isinstance(completed_deals, int):
            if len(deal_sequence) != completed_count:
                reasons.append(
                    f"deal_ids 数量 {len(deal_sequence)} 与 completed_deals 局数 "
                    f"{completed_count} 不一致"
                )
        else:
            if set(deal_sequence) != set(completed_ids or ()) or len(deal_sequence) != len(
                completed_ids or ()
            ):
                reasons.append("deal_ids 与 completed_deals 清单不一致")
        actual_ids = deal_sequence

    if completed_count != expected_count:
        reasons.append(
            f"评估批次不完整 / 过量：期望 {expected_count} 副，完成 {completed_count} 副"
        )

    if expected_ids is not None and actual_ids is None:
        reasons.append("期望副清单已给出，但没有 deal_ids 或 completed_deals 清单可核对")
    if expected_deal_sha is not None and (
        not isinstance(expected_deal_sha, str) or not expected_deal_sha
    ):
        raise RegistryError("expected_deal_sha 必须是非空字符串")

    missing_ids: list[int] = []
    extra_ids: list[int] = []
    if expected_ids is not None and actual_ids is not None:
        expected_set = set(expected_ids)
        actual_set = set(actual_ids)
        missing_ids = sorted(expected_set - actual_set)
        extra_ids = sorted(actual_set - expected_set)
        if missing_ids:
            reasons.append(f"缺少副：{missing_ids}")
        if extra_ids:
            reasons.append(f"多余副：{extra_ids}")
    elif actual_ids is None:
        if completed_count < expected_count:
            reasons.append(f"缺少 {expected_count - completed_count} 副，且无副清单")
        elif completed_count > expected_count:
            reasons.append(f"多出 {completed_count - expected_count} 副，且无副清单")

    actual_sha: str | None = None
    if actual_ids is not None and len(set(actual_ids)) == len(actual_ids):
        actual_sha = deal_sha256(actual_ids)
    elif expected_ids is not None and len(set(expected_ids)) == len(expected_ids):
        actual_sha = deal_sha256(expected_ids)

    if expected_deal_sha is not None:
        sha_source: tuple[int, ...] | None = None
        if actual_ids is not None and len(set(actual_ids)) == len(actual_ids):
            sha_source = actual_ids
        elif expected_ids is not None and len(set(expected_ids)) == len(expected_ids):
            sha_source = expected_ids
        if sha_source is None:
            reasons.append("给了 expected_deal_sha 但没有可核对的副清单")
        else:
            computed = deal_sha256(sha_source)
            if computed != expected_deal_sha:
                reasons.append(
                    f"expected_deal_sha 不符：期望 {expected_deal_sha}，实得 {computed}"
                )
            actual_sha = computed

    missing_deals = len(missing_ids)
    extra_deals = len(extra_ids)
    if expected_ids is None or actual_ids is None:
        missing_deals = missing_deals or max(expected_count - completed_count, 0)
        extra_deals = extra_deals or max(completed_count - expected_count, 0)

    report: dict[str, Any] = {
        "schema_version": 1,
        "status": "invalid" if reasons else "valid",
        "valid": not reasons,
        "expected_deals": expected_count,
        "completed_deals": completed_count,
        "missing_deals": missing_deals,
        "extra_deals": extra_deals,
        "missing_ids": missing_ids,
        "extra_ids": extra_ids,
        "deal_sha256": actual_sha,
        "expected_deal_sha": expected_deal_sha,
        "reason": "；".join(reasons) if reasons else None,
    }
    if reasons and strict:
        raise EvaluationBatchError(
            f"评估批次无效（不得拼装）：{'；'.join(reasons)}", report=report
        )
    return report


# ---------------------------------------------------------------------------
# 文件 / 扫描根摘要
# ---------------------------------------------------------------------------


def _iter_tree_files(root: Path) -> Iterator[Path]:
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for name in sorted(filenames):
            yield Path(dirpath) / name


def bundle_sha256(
    paths: Iterable[str | os.PathLike[str]],
    *,
    base: str | os.PathLike[str] | None = None,
) -> str:
    """对若干文件 / 目录（递归）计算内容摘要；目录按相对路径排序，不含 mtime 等元数据。

    ``base`` 给出时，条目路径必须在其下并记录相对路径；否则记录绝对路径。同一路径内容
    冲突或缺失文件都 fail-closed。
    """
    if isinstance(paths, (str, bytes)) or not isinstance(paths, Iterable):
        raise RegistryError("paths 必须是路径的可迭代对象")
    base_path: Path | None = None
    if base is not None:
        base_path = Path(base).expanduser().resolve(strict=False)
        if not base_path.is_dir():
            raise RegistryError(f"bundle base 不是目录：{base_path}")
    entries: dict[str, str] = {}
    for raw in paths:
        path = Path(raw).expanduser().resolve(strict=False)
        if not path.exists():
            raise RegistryError(f"待摘要路径不存在：{path}")
        if path.is_dir():
            files = list(_iter_tree_files(path))
        elif path.is_file():
            files = [path]
        else:
            raise RegistryError(f"待摘要路径既不是文件也不是目录：{path}")
        for file_path in files:
            if base_path is not None:
                try:
                    label = file_path.relative_to(base_path).as_posix()
                except ValueError as error:
                    raise RegistryError(
                        f"路径不在 bundle base 下：{file_path}（base={base_path}）"
                    ) from error
            else:
                label = str(file_path)
            digest = storage.sha256_file(file_path)
            existing = entries.get(label)
            if existing is not None and existing != digest:
                raise RegistryError(f"bundle 条目重复且内容不同：{label}")
            entries[label] = digest
    return storage.sha256_text(
        storage.canonical_json([[label, entries[label]] for label in sorted(entries)])
    )


def scan_roots_digest(
    roots: Iterable[str | os.PathLike[str]],
    *,
    record_filename: str = REGISTRY_RECORD_FILENAME,
) -> dict[str, Any]:
    """递归扫描若干根下的登记记录文件并返回内容摘要，用来发现归档 / 工作目录的变化。"""
    if isinstance(roots, (str, bytes)) or not isinstance(roots, Iterable):
        raise RegistryError("roots 必须是目录的可迭代对象")
    if not isinstance(record_filename, str) or not record_filename:
        raise RegistryError("record_filename 必须是非空字符串")
    resolved: list[Path] = []
    for raw in roots:
        path = Path(raw).expanduser().resolve(strict=False)
        if not path.exists():
            raise RegistryError(f"扫描根不存在：{path}")
        if not path.is_dir():
            raise RegistryError(f"扫描根不是目录：{path}")
        if path not in resolved:
            resolved.append(path)
    if not resolved:
        raise RegistryError("至少需要一个扫描根")
    resolved.sort(key=lambda item: str(item))
    files: dict[str, str] = {}
    for root in resolved:
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames.sort()
            if record_filename in filenames:
                path = Path(dirpath) / record_filename
                files[str(path)] = storage.sha256_file(path)
    entries = [
        {"path": path, "sha256": files[path]} for path in sorted(files)
    ]
    return {
        "roots": [str(root) for root in resolved],
        "record_filename": record_filename,
        "count": len(entries),
        "files": entries,
        "digest": storage.sha256_text(
            storage.canonical_json([[entry["path"], entry["sha256"]] for entry in entries])
        ),
    }


# ---------------------------------------------------------------------------
# 运行身份
# ---------------------------------------------------------------------------

RUN_IDENTITY_FIELDS: tuple[str, ...] = (
    "batch_name",
    "batch_seeds_sha256",
    "stage",
    "models",
    "code_commit",
    "environment_sha256",
)

_SAFE_COMPONENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _non_empty_text(value: Any, *, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise RegistryError(f"{label} 必须是非空字符串：{value!r}")
    return value


def _safe_component(value: str, *, label: str) -> str:
    if not isinstance(value, str) or not _SAFE_COMPONENT.fullmatch(value):
        raise RegistryError(
            f"{label} 必须是单个安全路径组件（[A-Za-z0-9][A-Za-z0-9._-]*）：{value!r}"
        )
    return value


def _json_mapping_copy(value: Any, *, label: str) -> dict[str, Any]:
    if not isinstance(value, Mapping) or not value:
        raise RegistryError(f"{label} 必须是非空对象")
    try:
        payload = json.loads(storage.canonical_json(dict(value)))
    except (TypeError, ValueError) as error:
        raise RegistryError(f"{label} 必须是可序列化 JSON：{error}") from error
    if not isinstance(payload, dict) or not payload:
        raise RegistryError(f"{label} 必须是非空对象")
    return payload


def _normalize_identity(identity: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(identity, Mapping):
        raise RegistryError("identity 必须是对象")
    keys = set(identity)
    expected = set(RUN_IDENTITY_FIELDS)
    missing = sorted(expected - keys)
    extra = sorted(keys - expected)
    if missing:
        raise RegistryError(f"identity 缺少字段：{missing}")
    if extra:
        raise RegistryError(f"identity 有多余字段：{extra}")
    return {
        "batch_name": _non_empty_text(identity["batch_name"], label="identity.batch_name"),
        "batch_seeds_sha256": _non_empty_text(
            identity["batch_seeds_sha256"], label="identity.batch_seeds_sha256"
        ),
        "stage": _non_empty_text(identity["stage"], label="identity.stage"),
        "models": _json_mapping_copy(identity["models"], label="identity.models"),
        "code_commit": _non_empty_text(
            identity["code_commit"], label="identity.code_commit"
        ),
        "environment_sha256": _non_empty_text(
            identity["environment_sha256"], label="identity.environment_sha256"
        ),
    }


def build_run_identity(
    *,
    batch_name: str,
    batch_seeds_sha256: str,
    stage: str,
    models: Mapping[str, Any],
    code_commit: str,
    environment_sha256: str,
) -> dict[str, Any]:
    """构造运行身份（协议版本单独作为 ``run_key`` 的参数）。

    ``models`` 包括学习模型与对照模型版本（如 ``policy`` / ``control`` / ``opponent``）；
    键只看这六项，不看 run-name / run-dir，也不看登记时间或路径。
    """
    return _normalize_identity(
        {
            "batch_name": batch_name,
            "batch_seeds_sha256": batch_seeds_sha256,
            "stage": stage,
            "models": models,
            "code_commit": code_commit,
            "environment_sha256": environment_sha256,
        }
    )


def run_key(identity: Mapping[str, Any], *, protocol: str = DEFAULT_PROTOCOL) -> str:
    """协议版本 + 身份六字段的 sha256；换 run-name / run-dir 不改变键。"""
    protocol = _non_empty_text(protocol, label="protocol")
    payload = {
        "protocol": protocol,
        "identity": _normalize_identity(identity),
    }
    return storage.sha256_text(storage.canonical_json(payload))


# ---------------------------------------------------------------------------
# RunRegistry：文件锁 + 递归扫描 + 原子写
# ---------------------------------------------------------------------------

_RECORD_REQUIRED_FIELDS: tuple[str, ...] = (
    "kind",
    "schema_version",
    "protocol",
    "run_key",
    "run_id",
    "run_dir",
    "identity",
    "primary",
    "replicate",
    "replicate_of",
    "status",
    "revision",
    "created_utc",
    "updated_utc",
    "finished_utc",
    "host",
    "pid",
    "metadata",
    "error",
)
_RECORD_IMMUTABLE_FIELDS: tuple[str, ...] = (
    "kind",
    "schema_version",
    "protocol",
    "run_key",
    "run_id",
    "run_dir",
    "identity",
    "primary",
    "replicate",
    "replicate_of",
    "created_utc",
    "host",
    "pid",
)
_RECORD_STATUSES = ("registered", "completed", "failed", "invalid")
_FINISH_STATUSES = ("completed", "failed", "invalid")


class RunRegistry:
    """按协议与运行身份去重的登记表；扫描全部根（含归档），每键一把 flock。"""

    def __init__(
        self,
        roots: Sequence[str | os.PathLike[str]] | str | os.PathLike[str],
        *,
        index_root: str | os.PathLike[str],
        protocol: str = DEFAULT_PROTOCOL,
    ) -> None:
        if isinstance(roots, (str, bytes, os.PathLike)):
            raw_roots: Sequence[str | os.PathLike[str]] = (roots,)
        elif isinstance(roots, Iterable):
            raw_roots = tuple(roots)
        else:
            raise RegistryError("roots 必须是目录序列")
        if not raw_roots:
            raise RegistryError("RunRegistry 至少需要一个扫描根")
        resolved_roots: list[Path] = []
        for raw in raw_roots:
            path = Path(raw).expanduser().resolve(strict=False)
            if not path.exists():
                raise RegistryError(f"扫描根不存在：{path}")
            if not path.is_dir():
                raise RegistryError(f"扫描根不是目录：{path}")
            if path not in resolved_roots:
                resolved_roots.append(path)
        resolved_roots.sort(key=lambda item: str(item))
        self.roots: tuple[Path, ...] = tuple(resolved_roots)
        self.protocol = _safe_component(protocol, label="protocol")
        self.index_root = Path(index_root).expanduser().resolve(strict=False)
        if self.index_root.exists():
            if not self.index_root.is_dir():
                raise RegistryError(f"index_root 不是目录：{self.index_root}")
        elif not self.index_root.parent.is_dir():
            raise RegistryError(
                f"index_root 的父目录不存在：{self.index_root.parent}；拒绝静默创建"
            )
        self.protocol_dir = self.index_root / self.protocol

    # -- 路径 / 布局 -------------------------------------------------------

    def _ensure_layout(self) -> None:
        try:
            self.index_root.mkdir(parents=True, exist_ok=True)
            (self.protocol_dir / "locks").mkdir(parents=True, exist_ok=True)
            (self.protocol_dir / "records").mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise RegistryError(f"无法创建登记表目录：{self.protocol_dir}：{error}") from error

    def _lock_path(self, key: str) -> Path:
        return self.protocol_dir / "locks" / f"{key}.lock"

    def _index_record_path(self, key: str, run_id: str) -> Path:
        return (
            self.protocol_dir
            / "records"
            / key
            / run_id
            / REGISTRY_RECORD_FILENAME
        )

    def _iter_record_paths(self) -> Iterator[Path]:
        roots: list[Path] = list(self.roots)
        index_records = self.protocol_dir / "records"
        if index_records.is_dir():
            roots.append(index_records)
        seen: set[str] = set()
        for root in roots:
            if not root.exists():
                raise RegistryError(f"扫描根不存在：{root}；不能静默跳过")
            if not root.is_dir():
                raise RegistryError(f"扫描根不是目录：{root}")
            for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                dirnames.sort()
                if REGISTRY_RECORD_FILENAME not in filenames:
                    continue
                path = Path(dirpath) / REGISTRY_RECORD_FILENAME
                resolved = str(path.resolve(strict=False))
                if resolved in seen:
                    continue
                seen.add(resolved)
                yield path

    @contextmanager
    def _key_lock(self, key: str) -> Iterator[None]:
        lock_path = self._lock_path(key)
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
        except OSError as error:
            raise RegistryError(f"无法打开登记锁：{lock_path}：{error}") from error
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise RegistryLockError(
                    f"该运行键正在被另一个进程 / 线程登记（锁被占用）：{key}"
                ) from error
            try:
                yield
            finally:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            os.close(fd)

    # -- 记录读取 / 校验 ---------------------------------------------------

    def _read_record_file(self, path: Path) -> dict[str, Any]:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise RegistryError(f"登记记录损坏：{path}：{error}") from error
        if not isinstance(payload, dict):
            raise RegistryError(f"登记记录不是对象：{path}")
        if payload.get("kind") != REGISTRY_RECORD_KIND:
            raise RegistryError(f"登记记录 kind 不符：{path}")
        protocol = payload.get("protocol")
        if not isinstance(protocol, str) or not protocol:
            raise RegistryError(f"登记记录缺少合法 protocol：{path}")
        return payload

    def _validate_record(self, payload: Mapping[str, Any], *, source: Path) -> dict[str, Any]:
        missing = [name for name in _RECORD_REQUIRED_FIELDS if name not in payload]
        if missing:
            raise RegistryError(f"登记记录缺少字段 {missing}：{source}")
        if payload["schema_version"] != REGISTRY_SCHEMA_VERSION:
            raise RegistryError(f"登记记录 schema_version 不符：{source}")
        protocol = _non_empty_text(payload["protocol"], label=f"{source}.protocol")
        if protocol != self.protocol:
            raise RegistryError(f"登记记录 protocol 与登记表不符：{source}")
        identity = _normalize_identity(payload["identity"])
        if payload["run_key"] != run_key(identity, protocol=protocol):
            raise RegistryError(f"登记记录 run_key 与身份摘要不一致：{source}")
        _non_empty_text(payload["run_key"], label=f"{source}.run_key")
        _safe_component(payload["run_id"], label=f"{source}.run_id")
        run_dir = payload["run_dir"]
        if not isinstance(run_dir, str) or not run_dir:
            raise RegistryError(f"登记记录 run_dir 必须是非空字符串：{source}")
        if not Path(run_dir).is_absolute():
            raise RegistryError(f"登记记录 run_dir 必须是绝对路径：{source}")
        primary = payload["primary"]
        replicate = payload["replicate"]
        replicate_of = payload["replicate_of"]
        if not isinstance(primary, bool) or not isinstance(replicate, bool):
            raise RegistryError(f"登记记录 primary / replicate 必须是布尔值：{source}")
        if primary:
            if replicate is not False:
                raise RegistryError(f"primary 不能同时标 replicate：{source}")
            if replicate_of is not None:
                raise RegistryError(f"primary 不能带 replicate_of：{source}")
        else:
            if replicate is not True:
                raise RegistryError(f"非 primary 必须标 replicate：{source}")
            if (
                not isinstance(replicate_of, str)
                or not replicate_of
                or replicate_of == payload["run_id"]
            ):
                raise RegistryError(f"replicate_of 必须指向另一个 primary run_id：{source}")
        if payload["status"] not in _RECORD_STATUSES:
            raise RegistryError(f"登记记录 status 非法：{source}")
        _non_negative_int(payload["revision"], label=f"{source}.revision")
        for name in ("created_utc", "updated_utc"):
            _non_empty_text(payload[name], label=f"{source}.{name}")
        if payload["finished_utc"] is not None:
            _non_empty_text(payload["finished_utc"], label=f"{source}.finished_utc")
        _non_empty_text(payload["host"], label=f"{source}.host")
        if isinstance(payload["pid"], bool) or not isinstance(payload["pid"], int):
            raise RegistryError(f"登记记录 pid 必须是整数：{source}")
        if not isinstance(payload["metadata"], Mapping):
            raise RegistryError(f"登记记录 metadata 必须是对象：{source}")
        if payload["error"] is not None and not isinstance(payload["error"], str):
            raise RegistryError(f"登记记录 error 必须是字符串或 null：{source}")
        return dict(payload)

    def _resolve_record_copies(
        self, raw: Sequence[tuple[Path, dict[str, Any]]]
    ) -> list[dict[str, Any]]:
        groups: dict[tuple[str, str], list[tuple[Path, dict[str, Any]]]] = {}
        for path, record in raw:
            groups.setdefault((record["run_key"], record["run_id"]), []).append(
                (path, record)
            )
        resolved: list[dict[str, Any]] = []
        for (key, run_id), copies in groups.items():
            reference = storage.canonical_json(
                {
                    name: copies[0][1][name]
                    for name in _RECORD_IMMUTABLE_FIELDS
                }
            )
            for path, record in copies[1:]:
                if (
                    storage.canonical_json(
                        {name: record[name] for name in _RECORD_IMMUTABLE_FIELDS}
                    )
                    != reference
                ):
                    raise RegistryError(
                        f"同一登记记录的不变字段副本冲突：key={key} run_id={run_id}：{path}"
                    )
            highest = max(int(record["revision"]) for _, record in copies)
            top = [
                (path, record)
                for path, record in copies
                if int(record["revision"]) == highest
            ]
            top_reference = storage.canonical_json(top[0][1])
            for path, record in top[1:]:
                if storage.canonical_json(record) != top_reference:
                    raise RegistryError(
                        f"同一 revision 的登记记录内容冲突："
                        f"key={key} run_id={run_id} revision={highest}：{path}"
                    )
            resolved.append(top[0][1])
        resolved.sort(key=lambda record: (record["run_key"], record["run_id"]))
        return resolved

    def _validate_invariants(self, records: Sequence[dict[str, Any]]) -> None:
        by_key: dict[str, list[dict[str, Any]]] = {}
        for record in records:
            by_key.setdefault(record["run_key"], []).append(record)
        for key, key_records in by_key.items():
            primaries = [record for record in key_records if record["primary"]]
            if len(primaries) > 1:
                raise RegistryError(
                    f"同一个运行键出现多个 primary：{key}："
                    f"{[record['run_id'] for record in primaries]}"
                )
            if primaries:
                primary_run_id = primaries[0]["run_id"]
                for record in key_records:
                    if record["primary"]:
                        continue
                    if record["replicate_of"] != primary_run_id:
                        raise RegistryError(
                            f"replicate_of 不指向该键的唯一 primary：{key} "
                            f"{record['run_id']}"
                        )

    def _scan_records(self) -> list[dict[str, Any]]:
        raw: list[tuple[Path, dict[str, Any]]] = []
        for path in self._iter_record_paths():
            payload = self._read_record_file(path)
            if payload.get("protocol") != self.protocol:
                continue
            raw.append((path, self._validate_record(payload, source=path)))
        records = self._resolve_record_copies(raw)
        self._validate_invariants(records)
        return records

    # -- 公共读取 ----------------------------------------------------------

    def records(self) -> list[dict[str, Any]]:
        """返回当前协议在全部根中登记的去重记录（按 run_key / run_id 排序）。"""
        return [copy.deepcopy(record) for record in self._scan_records()]

    def lookup(self, key: str) -> list[dict[str, Any]]:
        """返回某个运行键的 primary 与全部显式 replicate 记录。"""
        records = self._scan_records()
        return [
            copy.deepcopy(record)
            for record in records
            if record["run_key"] == key
        ]

    def find_primary(self, key: str) -> dict[str, Any] | None:
        """返回某个运行键唯一的 primary；未登记返回 ``None``。"""
        records = self._scan_records()
        primaries = [
            record
            for record in records
            if record["run_key"] == key and record["primary"]
        ]
        if not primaries:
            return None
        if len(primaries) > 1:  # pragma: no cover - 已由 _validate_invariants 拒绝
            raise RegistryError(f"同一个运行键出现多个 primary：{key}")
        return copy.deepcopy(primaries[0])

    # -- 登记 --------------------------------------------------------------

    def register(
        self,
        *,
        run_id: str,
        run_dir: str | os.PathLike[str],
        identity: Mapping[str, Any],
        primary: bool = True,
        replicate_of: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """登记一个 run；键只由协议 + 身份决定，已有 primary 时换目录也会被拒绝。

        ``primary=False`` 必须同时给 ``replicate_of=<已有 primary run_id>``，且使用新的
        ``run_id``；replicate 单独标记，永不当作 primary / 正式样本。
        """
        if not isinstance(primary, bool):
            raise RegistryError(f"primary 必须是布尔值：{primary!r}")
        run_id = _safe_component(run_id, label="run_id")
        normalized_identity = _normalize_identity(identity)
        key = run_key(normalized_identity, protocol=self.protocol)
        if replicate_of is not None:
            replicate_of = _non_empty_text(replicate_of, label="replicate_of")
        if metadata is not None and not isinstance(metadata, Mapping):
            raise RegistryError("metadata 必须是对象或 None")
        if metadata is None or not metadata:
            metadata_payload: dict[str, Any] = {}
        else:
            metadata_payload = _json_mapping_copy(metadata, label="metadata")
        target_run_dir = Path(run_dir).expanduser().resolve(strict=False)
        if target_run_dir.exists() and not target_run_dir.is_dir():
            raise RegistryError(f"run_dir 不是目录：{target_run_dir}")

        self._ensure_layout()
        with self._key_lock(key):
            records = self._scan_records()
            existing = [record for record in records if record["run_key"] == key]
            existing_ids = {record["run_id"] for record in existing}
            if run_id in existing_ids:
                raise DuplicateRunError(
                    f"run_id 在该运行键下已登记：{run_id}；更换目录不能绕过"
                )
            if primary:
                if replicate_of is not None:
                    raise ReplicateError("primary=True 时不能同时给 replicate_of")
                if existing:
                    raise DuplicateRunError(
                        f"该运行键已有登记（primary="
                        f"{[record['run_id'] for record in existing if record['primary']]}"
                        f"）；更换 run-name / run-dir 不能绕过"
                    )
            else:
                if replicate_of is None:
                    raise ReplicateError(
                        "重复验证必须显式 primary=False 且 replicate_of=<primary run_id>"
                    )
                primaries = [record for record in existing if record["primary"]]
                if len(primaries) != 1:
                    raise ReplicateError(
                        "replicate 需要该运行键已有唯一 primary；"
                        f"现有 {[record['run_id'] for record in primaries]}"
                    )
                if replicate_of != primaries[0]["run_id"]:
                    raise ReplicateError(
                        f"replicate_of={replicate_of!r} 不匹配该键 primary "
                        f"{primaries[0]['run_id']!r}"
                    )

            target_record_path = target_run_dir / REGISTRY_RECORD_FILENAME
            if target_record_path.exists():
                try:
                    existing_payload = json.loads(
                        target_record_path.read_text(encoding="utf-8")
                    )
                except (OSError, ValueError) as error:
                    raise RegistryError(
                        f"run_dir 中已有损坏的登记记录：{target_record_path}：{error}"
                    ) from error
                if (
                    isinstance(existing_payload, dict)
                    and existing_payload.get("protocol") == self.protocol
                    and existing_payload.get("run_key") == key
                ):
                    raise DuplicateRunError(
                        f"run_dir 中已有同一运行键的登记记录：{target_record_path}"
                    )
                raise RegistryError(
                    f"run_dir 中已有其他登记记录，拒绝覆盖：{target_record_path}"
                )
            index_path = self._index_record_path(key, run_id)
            if index_path.exists():
                raise RegistryError(f"中心索引已有记录，拒绝覆盖：{index_path}")

            now = storage.now_iso()
            record: dict[str, Any] = {
                "kind": REGISTRY_RECORD_KIND,
                "schema_version": REGISTRY_SCHEMA_VERSION,
                "protocol": self.protocol,
                "run_key": key,
                "run_id": run_id,
                "run_dir": str(target_run_dir),
                "identity": normalized_identity,
                "primary": primary,
                "replicate": not primary,
                "replicate_of": replicate_of if not primary else None,
                "status": "registered",
                "revision": 0,
                "created_utc": now,
                "updated_utc": now,
                "finished_utc": None,
                "host": socket.gethostname(),
                "pid": os.getpid(),
                "metadata": metadata_payload,
                "error": None,
            }
            try:
                storage.atomic_write_json(index_path, record)
                storage.atomic_write_json(target_record_path, record)
            except OSError as error:
                raise RegistryError(
                    f"写登记记录失败（已按 fail-closed 停止）：{error}"
                ) from error
            return copy.deepcopy(record)

    # -- 结束 / 状态 -------------------------------------------------------

    def finish(
        self,
        run_id: str,
        *,
        status: str,
        key: str | None = None,
        error: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """把已登记 run 标为 completed / failed / invalid；写回两份记录。

        ``run_id`` 在不同运行键下复用时必须显式给 ``key``，否则拒绝猜测。重复 finish 拒绝；
        评估半批等无效结果可用 ``status="invalid"`` 落账。
        """
        if status not in _FINISH_STATUSES:
            raise RegistryError(
                f"未登记的 finish status：{status!r}；允许 {list(_FINISH_STATUSES)}"
            )
        run_id = _safe_component(run_id, label="run_id")
        if key is not None:
            key = _non_empty_text(key, label="key")
        if error is not None and not isinstance(error, str):
            raise RegistryError("error 必须是字符串或 None")
        if metadata is not None and not isinstance(metadata, Mapping):
            raise RegistryError("metadata 必须是对象或 None")

        self._ensure_layout()

        def choose(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
            candidates = [
                record
                for record in records
                if record["run_id"] == run_id
                and (key is None or record["run_key"] == key)
            ]
            if not candidates:
                raise RegistryError(
                    f"未登记 run_id={run_id!r}"
                    + (f"（key={key}）" if key is not None else "")
                )
            if len(candidates) > 1:
                raise RegistryError(
                    f"run_id={run_id!r} 在多个运行键下登记；finish 必须显式给 key"
                )
            return candidates[0]

        target_key = choose(self._scan_records())["run_key"]
        with self._key_lock(target_key):
            target = choose(self._scan_records())
            if target["status"] != "registered":
                raise RegistryError(
                    f"该 run 已结束（status={target['status']}），不能重复 finish"
                )
            updated = copy.deepcopy(target)
            if metadata is not None:
                merged = dict(updated.get("metadata") or {})
                merged.update(
                    _json_mapping_copy(metadata, label="metadata")
                    if metadata
                    else {}
                )
                updated["metadata"] = merged
            now = storage.now_iso()
            updated["status"] = status
            updated["error"] = error
            updated["updated_utc"] = now
            updated["finished_utc"] = now
            updated["revision"] = int(target["revision"]) + 1
            try:
                storage.atomic_write_json(
                    self._index_record_path(target["run_key"], target["run_id"]),
                    updated,
                )
                run_dir = Path(target["run_dir"])
                if run_dir.is_dir():
                    storage.atomic_write_json(
                        run_dir / REGISTRY_RECORD_FILENAME, updated
                    )
            except OSError as write_error:
                raise RegistryError(
                    f"更新登记记录失败（已按 fail-closed 停止）：{write_error}"
                ) from write_error
            return copy.deepcopy(updated)

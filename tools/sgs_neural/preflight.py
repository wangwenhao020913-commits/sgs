"""票 08b：4k control block-0004 的 snapshot-on 预检与语义等价投影。

本模块**不启动任何预检 / 训练 / 评测**。它只提供：

1. 预检入口（调用方显式启动才跑两条 snapshot-on fork 线各 1 个块）；
2. 把 block-0004 产物投影成不受代码 commit / 机器 / 路径 / 时间影响的语义对象；
3. 旧 ``ppo-1`` / ``ppo-2`` block-0004 的冻结语义基准；
4. 现场可复算的等价校验（``validate_control_preflight``），final-2 必须调用它。

语义投影仍覆盖训练状态（权重、AdamW、optimizer_step / config）、更新指标、B/C 分派、
1,000 局逐局结果、逐局账本、紧凑决策内容与 cache 内容；只去掉不改变训练轨迹的字段：
时间 / 内存、代码与环境摘要、绝对路径、构建 / 保存时间、worker 分片 / task_id、gzip /
文件级包装哈希，以及由 snapshot header 携带代码 / 环境而必然变化的 snapshot / cache
辅助哈希。block-0004 没有可跨运行比较的 legacy digest；冻结基准用 prefix 链 + 语义块摘要
（``semantic_sha256``）作为规范化替换，并在证据里给出显式的 normalized chain。
"""

from __future__ import annotations

import gzip
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from . import ppo, registry, storage

CONTROL_EQUIVALENCE_PROTOCOL = "ticket08-control-equivalence-v1"
SEMANTIC_BLOCK_PROTOCOL = "ticket08-block-0004-semantic-v1"
BLOCK_INDEX = 4
COMPLETED_BLOCKS = 5
PREFLIGHT_GAME_COUNT = 1_000
SOURCE_LINES = ("ppo-1", "ppo-2")

UPDATE_EXECUTION_FIELDS = ("elapsed_seconds", "peak_rss_mib")
"""update 里只有运行时间 / 内存属于执行噪音；其它字段全部进入语义投影。"""

CHECKPOINT_EXECUTION_FIELDS = (
    "binding",
    "code_commit",
    "environment",
    "model_manifest_sha256",
    "saved_utc",
)
CHECKPOINT_BINDING_EXECUTION_FIELDS = ("completed_blocks_digest",)
"""checkpoint binding 的真实权重 / 优化器 / 批与策略版本保留，legacy 块摘要链除外。"""

GAME_ROW_EXECUTION_FIELDS = ("task_id", "metrics")
"""task_id 随 shard_games 调度变化；metrics 另行投影。"""

GAME_ROW_REQUIRED_FIELDS = (
    "schema_version",
    "line",
    "block_index",
    "game_index",
    "seed",
    "learning_seat",
    "frozen_seat",
    "frozen_snapshot",
    "frozen_policy_version",
    "frozen_weights_sha256",
    "group",
    "outcome",
    "policy_version",
    "policy_weights_sha256",
    "learning_decisions",
    "frozen_decisions",
    "queries_by_kind",
)

GAME_METRIC_EXECUTION_FIELDS = (
    "frozen_snapshot_bytes_sum",
    "learning_snapshot_bytes_sum",
    "learning_snapshot_write_bytes",
    "max_frozen_snapshot_bytes",
    "max_learning_snapshot_bytes",
)
"""时间字段按 ``*_seconds`` 排除；这些 snapshot 字节统计也不是训练语义。"""

CACHE_MANIFEST_EXECUTION_FIELDS = (
    "built_utc",
    "code",
    "environment",
    "storage",
    "elapsed_seconds",
    "peak_rss_mib",
    "snapshot_sha256s",
    "source",
)

BLOCK_REPORT_EXECUTION_FIELDS = (
    "block_digest_sha256",
    "cache_manifest_sha256",
    "cache_manifest_copy_sha256",
    "game_ledger",
    "game_ledger_sha256",
    "compact_ledger",
)

# 紧凑账本只去掉由 snapshot 行 header 派生的行哈希；该 header 含 code_commit / environment。
COMPACT_DECISION_EXCLUDED_FIELDS = ("snapshot_sha256",)


class PreflightError(RuntimeError):
    """预检线 / 语义投影 / 冻结基准 / final-2 门禁错误（一律 fail-closed）。"""


def _require_mapping(value: Any, *, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise PreflightError(f"{label} 必须是对象")
    return value


def _read_json(path: Path, *, label: str) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise PreflightError(f"读不到 / 解析不了{label}：{path}：{error}") from error
    if not isinstance(payload, dict):
        raise PreflightError(f"{label}必须是对象：{path}")
    return payload


def _sha256_json(value: Any) -> str:
    return storage.sha256_text(storage.canonical_json(value))


def _project_update(update: Mapping[str, Any]) -> dict[str, Any]:
    update = _require_mapping(update, label="block-report.update")
    return {
        key: value
        for key, value in sorted(update.items())
        if key not in UPDATE_EXECUTION_FIELDS and not key.endswith("_seconds")
    }


def _project_game_row(row: Mapping[str, Any]) -> dict[str, Any]:
    row = _require_mapping(row, label="game ledger row")
    missing = [field for field in GAME_ROW_REQUIRED_FIELDS if field not in row]
    if missing:
        raise PreflightError(f"逐局账本行缺语义字段：{missing}")
    metrics = _require_mapping(row.get("metrics"), label="game ledger metrics")
    projected = {
        key: value
        for key, value in row.items()
        if key not in GAME_ROW_EXECUTION_FIELDS
    }
    projected["queries_by_kind"] = {
        str(key): int(value)
        for key, value in sorted((row.get("queries_by_kind") or {}).items())
    }
    # B 组没有冻结座位，旧账本会省略 frozen_* / 阵亡后继续字段；缺失语义上等于 0。
    # 时间字段（*_seconds）与 snapshot 字节统计属执行噪音；其余未知字段全部保留，
    # 未来新增语义字段默认进入投影，不会静默丢失。
    projected["metrics"] = {
        key: value
        for key, value in sorted(metrics.items())
        if key not in GAME_METRIC_EXECUTION_FIELDS and not key.endswith("_seconds")
    }
    return projected


def project_game_ledger(path: Path, *, expected: Mapping[str, Any]) -> dict[str, Any]:
    """逐局账本 → 规范化结果摘要；不保留运行时间 / snapshot 字节等执行噪音。"""
    local_path = Path(path)
    try:
        raw_sha = storage.sha256_file(local_path)
    except OSError as error:
        raise PreflightError(f"读不到逐局账本：{local_path}：{error}") from error
    if raw_sha != str(expected.get("sha256")):
        raise PreflightError("逐局账本原始 sha 与 block-report 不符")
    try:
        rows = [
            json.loads(text)
            for text in local_path.read_text(encoding="utf-8").splitlines()
            if text.strip()
        ]
    except (OSError, ValueError) as error:
        raise PreflightError(f"逐局账本读不回：{local_path}：{error}") from error
    if len(rows) != PREFLIGHT_GAME_COUNT:
        raise PreflightError(
            f"逐局账本行数 {len(rows)} != {PREFLIGHT_GAME_COUNT}"
        )
    if int(expected.get("count", -1)) != len(rows):
        raise PreflightError("逐局账本行数与 block-report 不符")
    projected = [_project_game_row(row) for row in rows]
    game_indices = [int(row["game_index"]) for row in projected]
    if len(set(game_indices)) != len(game_indices):
        raise PreflightError("逐局账本 game_index 重复")
    group_counts = dict(sorted(Counter(row["group"] for row in projected).items()))
    outcome_counts = dict(sorted(Counter(row["outcome"] for row in projected).items()))
    by_group: dict[str, dict[str, int]] = {}
    for group in sorted(group_counts):
        by_group[group] = dict(
            sorted(
                Counter(
                    row["outcome"] for row in projected if row["group"] == group
                ).items()
            )
        )
    queries: Counter[str] = Counter()
    for row in projected:
        queries.update(row["queries_by_kind"])
    summary = {
        "rows": len(projected),
        "group_counts": group_counts,
        "outcome_counts": outcome_counts,
        "outcome_counts_by_group": by_group,
        "learning_decisions": sum(int(row["learning_decisions"]) for row in projected),
        "frozen_decisions": sum(int(row["frozen_decisions"]) for row in projected),
        "queries_by_kind": dict(sorted(queries.items())),
        "projected_rows_sha256": _sha256_json(projected),
    }
    summary["semantic_sha256"] = _sha256_json(summary)
    return summary


def _project_compact_decision(decision: Mapping[str, Any]) -> dict[str, Any]:
    decision = _require_mapping(decision, label="compact ledger decision")
    return {
        key: value
        for key, value in decision.items()
        if key not in COMPACT_DECISION_EXCLUDED_FIELDS
    }


def project_compact_ledger(path: Path, *, expected: Mapping[str, Any]) -> dict[str, Any]:
    local_path = Path(path)
    try:
        raw_sha = storage.sha256_file(local_path)
    except OSError as error:
        raise PreflightError(f"读不到紧凑账本：{local_path}：{error}") from error
    if raw_sha != str(expected.get("sha256")):
        raise PreflightError("紧凑账本原始 sha 与 block-report 不符")
    try:
        with gzip.open(local_path, "rt", encoding="utf-8") as handle:
            decisions = [
                _project_compact_decision(json.loads(line))
                for line in handle
                if line.strip()
            ]
    except (OSError, ValueError, EOFError) as error:
        raise PreflightError(f"紧凑账本读不回：{local_path}：{error}") from error
    if len(decisions) != int(expected.get("count", -1)):
        raise PreflightError("紧凑账本行数与 block-report 不符")
    payload = {
        "count": len(decisions),
        "decisions_sha256": _sha256_json(decisions),
    }
    payload["semantic_sha256"] = _sha256_json(payload)
    return payload


def project_cache_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    manifest = _require_mapping(manifest, label="cache manifest")
    try:
        ppo.validate_ppo_cache_manifest(manifest)
    except ppo.PPOError as error:
        raise PreflightError(f"cache manifest 不合法：{error}") from error
    source = _require_mapping(manifest.get("source"), label="cache manifest.source")
    # shard / task_count 随 shard_games 调度与 snapshot 文件划分变化；cache 文件内容哈希
    # 已覆盖编码后的训练数据，这里只保留“来源是可见快照重编码”这一语义标记。
    projected = {
        key: value
        for key, value in manifest.items()
        if key not in CACHE_MANIFEST_EXECUTION_FIELDS
    }
    projected["source"] = {
        "reencoded_from_visible_snapshots": bool(
            source.get("reencoded_from_visible_snapshots")
        )
    }
    projected = json.loads(storage.canonical_json(projected))
    projected["semantic_sha256"] = _sha256_json(projected)
    return projected


def project_checkpoint(
    manifest: Mapping[str, Any], *, source_line: str
) -> dict[str, Any]:
    checkpoints = _require_mapping(manifest.get("checkpoints"), label="manifest.checkpoints")
    entry = _require_mapping(
        checkpoints.get(str(BLOCK_INDEX)), label=f"manifest checkpoint {BLOCK_INDEX}"
    )
    checkpoint_dir = Path(str(entry.get("dir")))
    checkpoint = _read_json(checkpoint_dir / "checkpoint.json", label="block-0004 checkpoint")
    binding = _require_mapping(checkpoint.get("binding"), label="checkpoint.binding")
    for field in ("weights_sha256", "optimizer_sha256", "optimizer_step",
                  "optimizer_config_sha256", "feature_encoder_sha", "feature_schema_sha"):
        if field not in checkpoint:
            raise PreflightError(f"checkpoint 缺 {field}")
    if checkpoint.get("weights_sha256") != entry.get("weights_sha256"):
        raise PreflightError("checkpoint 权重与 manifest 条目不符")
    if checkpoint.get("optimizer_sha256") != entry.get("optimizer_sha256"):
        raise PreflightError("checkpoint AdamW 与 manifest 条目不符")
    if binding.get("weights_sha256") != checkpoint.get("weights_sha256"):
        raise PreflightError("checkpoint binding 权重不符")
    if binding.get("optimizer_sha256") != checkpoint.get("optimizer_sha256"):
        raise PreflightError("checkpoint binding AdamW 不符")
    if binding.get("line") != source_line:
        raise PreflightError("checkpoint binding line 不是来源 line")
    if binding.get("completed_blocks") != COMPLETED_BLOCKS:
        raise PreflightError("block-0004 checkpoint completed_blocks 不符")
    projected = {
        key: value
        for key, value in checkpoint.items()
        if key not in CHECKPOINT_EXECUTION_FIELDS
    }
    projected["binding"] = {
        key: value
        for key, value in binding.items()
        if key not in CHECKPOINT_BINDING_EXECUTION_FIELDS
    }
    projected = json.loads(storage.canonical_json(projected))
    projected["semantic_sha256"] = _sha256_json(projected)
    return projected


def _project_block_report(report: Mapping[str, Any], *, source_line: str) -> dict[str, Any]:
    report = _require_mapping(report, label="block-report")
    required = (
        "line",
        "block_index",
        "completed_blocks",
        "games",
        "rows",
        "candidates",
        "weights_before",
        "weights_after",
        "behavior_policy_version",
        "policy_version",
        "game_groups",
        "game_validation_strict",
        "update",
    )
    missing = [field for field in required if field not in report]
    if missing:
        raise PreflightError(f"block-report 缺语义字段：{missing}")
    if report.get("line") != source_line:
        raise PreflightError("block-report line 不等于来源 line")
    if report.get("block_index") != BLOCK_INDEX:
        raise PreflightError("block-report block_index 不是 4")
    if report.get("completed_blocks") != COMPLETED_BLOCKS:
        raise PreflightError("block-report completed_blocks 不是 5")
    if report.get("games") != PREFLIGHT_GAME_COUNT:
        raise PreflightError("block-report games 不是 1000")
    if report.get("game_validation_strict") is not True:
        raise PreflightError("block-report 没有严格逐局校验")
    projected = {
        key: value
        for key, value in report.items()
        if key not in BLOCK_REPORT_EXECUTION_FIELDS
    }
    projected["game_groups"] = dict(sorted((report.get("game_groups") or {}).items()))
    projected["update"] = _project_update(report["update"])
    projected = json.loads(storage.canonical_json(projected))
    projected["semantic_sha256"] = _sha256_json(projected)
    return projected


def semantic_block_digest(projection: Mapping[str, Any]) -> str:
    """规范化 block-0004 语义摘要；旧 prefix 链由独立的 frozen chain 字段承载。"""
    projection = _require_mapping(projection, label="semantic block projection")
    payload = {
        key: value
        for key, value in projection.items()
        if key not in ("prefix_block_digests", "semantic_sha256")
    }
    return _sha256_json(payload)


def semantic_block_projection(
    manifest: Mapping[str, Any],
    *,
    source_line: str,
) -> dict[str, Any]:
    """对一条线的 block-0004 产物计算可复算语义投影（不读 .scratch 外的东西）。"""
    manifest = _require_mapping(manifest, label="line manifest")
    if manifest.get("line") != source_line and manifest.get("line") not in (
        source_line,
        ppo.PPO_PREFLIGHT_LINES[source_line],
    ):
        raise PreflightError("line manifest 线路与来源不符")
    block_digests = list(manifest.get("block_digests") or ())
    if len(block_digests) <= BLOCK_INDEX:
        raise PreflightError("line manifest 缺 block-0004 摘要")
    checkpoints = _require_mapping(manifest.get("checkpoints"), label="manifest.checkpoints")
    block_entry = _require_mapping(
        checkpoints.get(str(BLOCK_INDEX)), label="manifest block-0004 条目"
    )
    block_dir = Path(str(block_entry.get("block_dir")))
    if not block_dir.is_dir():
        raise PreflightError(f"block-0004 目录不存在：{block_dir}")
    report = _read_json(block_dir / "block-report.json", label="block-0004 报告")
    checkpoint = project_checkpoint(manifest, source_line=source_line)
    block = _project_block_report(report, source_line=source_line)
    if block["weights_after"] != checkpoint["weights_sha256"]:
        raise PreflightError("block-report weights_after 与 checkpoint 不符")
    if block["policy_version"] != checkpoint["binding"]["policy_version"]:
        raise PreflightError("block-report policy_version 与 checkpoint 不符")
    if checkpoint["weights_sha256"] != str(block_entry.get("weights_sha256")):
        raise PreflightError("checkpoint 权重与 block 条目不符")
    cache_path = block_dir / "cache-manifest.json"
    if not cache_path.is_file():
        raise PreflightError(f"缺 cache-manifest.json：{cache_path}")
    if storage.sha256_file(cache_path) != report.get("cache_manifest_copy_sha256"):
        raise PreflightError("cache-manifest 副本 sha 与 block-report 不符")
    cache = project_cache_manifest(_read_json(cache_path, label="cache manifest"))
    if cache["rows"] != block["rows"] or cache["candidates"] != block["candidates"]:
        raise PreflightError("cache manifest 与 block-report 的 rows / candidates 不符")
    game_expected = _require_mapping(report.get("game_ledger"), label="block-report.game_ledger")
    game = project_game_ledger(block_dir / "games.jsonl", expected=game_expected)
    if game["rows"] != PREFLIGHT_GAME_COUNT:
        raise PreflightError("block-0004 局数不是 1000")
    if game["group_counts"] != block["game_groups"]:
        raise PreflightError("B/C 分派与 block-report 不符")
    if game["learning_decisions"] != block["rows"]:
        raise PreflightError("学习决策合计与 cache rows 不符")
    compact_expected = _require_mapping(
        report.get("compact_ledger"), label="block-report.compact_ledger"
    )
    compact = project_compact_ledger(block_dir / "ledger.jsonl.gz", expected=compact_expected)
    if compact["count"] != game["learning_decisions"]:
        raise PreflightError("紧凑账本行数与逐局学习决策合计不符")
    projection = {
        "protocol": SEMANTIC_BLOCK_PROTOCOL,
        "line": source_line,
        "block_index": BLOCK_INDEX,
        "completed_blocks": COMPLETED_BLOCKS,
        "prefix_block_digests": block_digests[:BLOCK_INDEX],
        "block_report_sha256": block["semantic_sha256"],
        "cache_manifest_sha256": cache["semantic_sha256"],
        "game_ledger_sha256": game["semantic_sha256"],
        "compact_ledger_sha256": compact["semantic_sha256"],
        "checkpoint_sha256": checkpoint["semantic_sha256"],
        "rows": game["learning_decisions"],
        "candidates": block["candidates"],
        "game_groups": game["group_counts"],
        "outcome_counts": game["outcome_counts"],
        "outcome_counts_by_group": game["outcome_counts_by_group"],
        "learning_decisions": game["learning_decisions"],
        "frozen_decisions": game["frozen_decisions"],
        "weights_before": block["weights_before"],
        "weights_after": block["weights_after"],
        "policy_version": block["policy_version"],
        "behavior_policy_version": block["behavior_policy_version"],
        "optimizer_sha256": checkpoint["optimizer_sha256"],
        "optimizer_step": checkpoint["optimizer_step"],
        "optimizer_config_sha256": checkpoint["optimizer_config_sha256"],
        "feature_encoder_sha": checkpoint["feature_encoder_sha"],
        "feature_schema_sha": checkpoint["feature_schema_sha"],
    }
    projection["semantic_sha256"] = semantic_block_digest(projection)
    return projection


# 冻结基准由旧 ticket 05 的 ppo-1 / ppo-2 block-0004 产物（旧 control）计算并写死。
# 这里只固定规范化投影，不固定旧 block_digest / cache manifest 等含代码与时间包装的哈希。
FROZEN_BLOCK_0004_BASELINE: dict[str, dict[str, Any]] = {
    "ppo-1": {
        "behavior_policy_version": "ppo-1-b0004-9fee0bc26e8b",
        "block_index": 4,
        "block_report_sha256": "74e00e3c8a409f422a3eb499df4d325d66e4e940e5ee91dbd7bf82ea55b7ae0c",
        "cache_manifest_sha256": "d0a7b1751db0a5901822989329886cdb8c684252aa0571bd46767447508904d7",
        "candidates": 126173,
        "checkpoint_sha256": "2f2186f7dc8d64da16b954cd151606094598f3563fbf05072ce921f57ee0ca07",
        "compact_ledger_sha256": "b0da87ca460530184e80be3a58e372c305185bfe594bd2dbf2f6078137479403",
        "completed_blocks": 5,
        "feature_encoder_sha": "f87e50955312866d8c1222a7a4e3c77b0bb60a01dfebaa400982f997a96d67db",
        "feature_schema_sha": "c1e1260f832db621e6900da014bcf6eb495fe6cf154a5ba170a3a57fee5cffb2",
        "frozen_decisions": 8144,
        "game_groups": {
            "B": 750,
            "C": 250
        },
        "game_ledger_sha256": "97146f837963dd16592042aaceb91b9d77fcad7cfed2ae118fdcae9af563f708",
        "learning_decisions": 32223,
        "line": "ppo-1",
        "optimizer_config_sha256": "6b9db9841c2df9b4a2eefd213a6dccf2e9c5d6f84ad5bb09a64686a26fbe85b3",
        "optimizer_sha256": "d61d05fd4f939dfc3a4af6868ab3ac346008ae573f88c605f4d9a62bfb542f88",
        "optimizer_step": 2576,
        "outcome_counts": {
            "loss": 447,
            "win": 553
        },
        "outcome_counts_by_group": {
            "B": {
                "loss": 326,
                "win": 424
            },
            "C": {
                "loss": 121,
                "win": 129
            }
        },
        "policy_version": "ppo-1-a0004-885c3fd2a62b",
        "prefix_block_digests": [
            "c43c1037917457f461f42142aa5d638558b45336dadb25be9244ee6bb3722e84",
            "acb8814dae4f7a076d1e2bda61783a095f51102741aa490c37fbdf3520a0221e",
            "e81beedb96d766098cc97108646e5e33ca7e03434d87c53e225a99b7c53c904f",
            "39fefaeb5d00996397f1f888cc24e527f0612aca0745f1c7d5c83dc0c059ccac"
        ],
        "protocol": "ticket08-block-0004-semantic-v1",
        "rows": 32223,
        "semantic_sha256": "f63d7aee50e986b3509090491ff56b531b59671473ac81391f3e3f0fd52179df",
        "weights_after": "885c3fd2a62b1d69177405e401c8f8883df12970e324e3d51fe442776983d24e",
        "weights_before": "9fee0bc26e8b09a7fd9f59a41832f4cb61ae226f01d1d66ee6638763afbb974b"
    },
    "ppo-2": {
        "behavior_policy_version": "ppo-2-b0004-d195390d0a7a",
        "block_index": 4,
        "block_report_sha256": "ede4cf9603ebd3f6d491cd17cd37c0f3503f832c5bd6d9596e9c50a624756679",
        "cache_manifest_sha256": "2b926be166e14ec9e50e4ddf6bd0e46e1f4238e75696e83360fcc189fdbeaa51",
        "candidates": 124232,
        "checkpoint_sha256": "e663def3b74aee2f3c4d34a429e80d3af2e065f3892fa80ef9ea64695b645dd7",
        "compact_ledger_sha256": "9aff9ea0841ebac48a1416b347b683e32d69d964e412ecf388b0dc45a31a4410",
        "completed_blocks": 5,
        "feature_encoder_sha": "f87e50955312866d8c1222a7a4e3c77b0bb60a01dfebaa400982f997a96d67db",
        "feature_schema_sha": "c1e1260f832db621e6900da014bcf6eb495fe6cf154a5ba170a3a57fee5cffb2",
        "frozen_decisions": 9510,
        "game_groups": {
            "B": 726,
            "C": 274
        },
        "game_ledger_sha256": "14afeef1f9716a7037a3a55fc6ff74535bfd04da154fdb67181404f261538c84",
        "learning_decisions": 31269,
        "line": "ppo-2",
        "optimizer_config_sha256": "6b9db9841c2df9b4a2eefd213a6dccf2e9c5d6f84ad5bb09a64686a26fbe85b3",
        "optimizer_sha256": "32ec51f98186b57a7cced5434955da258150d3b17bbf74856e282f4480eff350",
        "optimizer_step": 2532,
        "outcome_counts": {
            "loss": 446,
            "win": 554
        },
        "outcome_counts_by_group": {
            "B": {
                "loss": 304,
                "win": 422
            },
            "C": {
                "loss": 142,
                "win": 132
            }
        },
        "policy_version": "ppo-2-a0004-254784ed448d",
        "prefix_block_digests": [
            "e951de07564419a05e2a2d193cbeebd513f8110dadb421b5876f9932ae8180e9",
            "14cf6f2cdec8c5a448c96cdd965bd720c1935fab765252e7f3d6c8d1c960e6a6",
            "e3ae4bf0c3db54d2f49081dbc20e083a72b45fc21477684ef389b4ea5a1bd19b",
            "1fcb627633b4ac206d22e1da7f68997ee3b6e312ea2cd60e08c24b5d4508a335"
        ],
        "protocol": "ticket08-block-0004-semantic-v1",
        "rows": 31269,
        "semantic_sha256": "33fc3747c4edbb024da0947b88982b9b33b719005bcbe27dc24a07548c3b69d6",
        "weights_after": "254784ed448d74bccc7d07c82689754b0ca55106bb8513fc78df7f9e6e2e6c20",
        "weights_before": "d195390d0a7a4697c197164e8acbad3f875a422a191914cb4a136f665f4bc501"
    }
}


def _projection_mismatch_fields(
    left: Mapping[str, Any], right: Mapping[str, Any]
) -> list[str]:
    keys = sorted(set(left) | set(right))
    return [key for key in keys if left.get(key) != right.get(key)]


def _load_manifest(run_dir: Path) -> tuple[dict[str, Any], Path]:
    path = run_dir / "line-manifest.json"
    return _read_json(path, label="line manifest"), path


def _control_baseline_entry(
    source_line: str, control_root: Path
) -> tuple[dict[str, Any], Path, str, dict[str, Any]]:
    if not control_root.is_dir():
        raise PreflightError(f"旧 control run 目录不存在：{control_root}")
    control_manifest, control_manifest_path = _load_manifest(control_root)
    if control_manifest.get("line") != source_line:
        raise PreflightError(f"control manifest 线路不是 {source_line}")
    if control_manifest.get("fork"):
        raise PreflightError("control manifest 不应是 fork")
    control_sha = storage.sha256_file(control_manifest_path)
    old_projection = semantic_block_projection(
        control_manifest, source_line=source_line
    )
    baseline = FROZEN_BLOCK_0004_BASELINE.get(source_line)
    if not isinstance(baseline, Mapping):
        raise PreflightError(f"缺 {source_line} 的冻结语义基准")
    if old_projection != baseline:
        raise PreflightError(
            f"{source_line} 旧 control block-0004 与冻结基准不符："
            f"{_projection_mismatch_fields(old_projection, baseline)}"
        )
    return control_manifest, control_manifest_path, control_sha, old_projection


def validate_control_baseline(
    *, control_run_dirs: Mapping[str, str | Path]
) -> dict[str, Any]:
    """在跑任何预检局前，先确认两条旧 control 本身仍等于冻结语义基准。"""
    control_dirs = _require_mapping(control_run_dirs, label="control_run_dirs")
    if set(control_dirs) != set(SOURCE_LINES):
        raise PreflightError(f"control_run_dirs 必须恰好是 {SOURCE_LINES}")
    lines: dict[str, Any] = {}
    for source_line in SOURCE_LINES:
        root = Path(str(control_dirs[source_line])).expanduser().resolve()
        _manifest, _path, control_sha, projection = _control_baseline_entry(
            source_line, root
        )
        lines[source_line] = {
            "control_run_dir": str(root),
            "control_manifest_sha256": control_sha,
            "semantic_sha256": projection["semantic_sha256"],
        }
    return {
        "kind": "control_baseline_check",
        "protocol": CONTROL_EQUIVALENCE_PROTOCOL,
        "status": "passed",
        "lines": lines,
    }


def validate_control_preflight(
    *,
    control_run_dirs: Mapping[str, str | Path],
    preflight_run_dirs: Mapping[str, str | Path],
    sources: Sequence[str] | None = None,
    expected_code_commit: str | None = None,
    expected_environment_sha256: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """现场重算 block-0004 语义等价；不信任调用方自填的 pass 字段。

    ``sources`` 允许只校验一条线，预检入口用它在每条线跑完后立即失败即停。
    """
    control_dirs = _require_mapping(control_run_dirs, label="control_run_dirs")
    preflight_dirs = _require_mapping(preflight_run_dirs, label="preflight_run_dirs")
    requested = tuple(SOURCE_LINES if sources is None else sources)
    if not requested or len(set(requested)) != len(requested):
        raise PreflightError("sources 必须是非空且不重复的来源线序列")
    if not set(requested) <= set(SOURCE_LINES):
        raise PreflightError(f"sources 只能包含 {SOURCE_LINES}")
    if set(control_dirs) != set(requested):
        raise PreflightError(f"control_run_dirs 必须恰好是 {requested}")
    if set(preflight_dirs) != set(requested):
        raise PreflightError(f"preflight_run_dirs 必须恰好是 {requested}")
    if expected_environment_sha256 is not None and set(
        expected_environment_sha256
    ) != set(requested):
        raise PreflightError("expected_environment_sha256 必须恰好覆盖请求的来源线")
    lines: dict[str, Any] = {}
    for source_line in requested:
        control_root = Path(str(control_dirs[source_line])).expanduser().resolve()
        preflight_root = Path(str(preflight_dirs[source_line])).expanduser().resolve()
        control_manifest, control_manifest_path, control_sha, old_projection = (
            _control_baseline_entry(source_line, control_root)
        )
        if not preflight_root.is_dir():
            raise PreflightError(f"预检 run 目录不存在：{preflight_root}")
        preflight_line = ppo.PPO_PREFLIGHT_LINES[source_line]
        preflight_manifest, preflight_manifest_path = _load_manifest(preflight_root)
        if preflight_manifest.get("line") != preflight_line:
            raise PreflightError(
                f"preflight manifest 线路不是 {preflight_line}："
                f"{preflight_manifest.get('line')!r}"
            )
        if preflight_manifest.get("snapshot_mode") != "mixed":
            raise PreflightError("preflight manifest 不是 snapshot-on（mixed）")
        if preflight_manifest.get("status") != "completed":
            raise PreflightError(
                f"preflight 线路未完成：{preflight_manifest.get('status')!r}"
            )
        if preflight_manifest.get("completed_blocks") != COMPLETED_BLOCKS:
            raise PreflightError("preflight 线路不是只跑 5 块（4k + 1 block）")
        if preflight_manifest.get("block_in_progress") is not None:
            raise PreflightError("preflight 线路仍有在途块")
        if preflight_manifest.get("pending_dev_checkpoint") is not None:
            raise PreflightError("preflight 线路仍有待完成开发检查点")
        fork = _require_mapping(preflight_manifest.get("fork"), label="preflight.fork")
        if fork.get("source_manifest_sha256") != control_sha:
            raise PreflightError("预检 fork 的来源 manifest sha 不是当前旧 control")
        registry_record = _read_json(
            preflight_root / "run-registry.json", label="预检 run 登记"
        )
        if registry_record.get("protocol") != registry.TICKET08_FORK_REGISTRY_PROTOCOL:
            raise PreflightError("预检 run 不是 ticket08-fork 登记协议")
        if registry_record.get("status") != "completed":
            raise PreflightError("预检 run 登记不是 completed")
        identity = _require_mapping(
            registry_record.get("identity"), label="预检 run identity"
        )
        models = _require_mapping(identity.get("models"), label="预检 run identity.models")
        if identity.get("stage") != "train" or models.get("line") != preflight_line:
            raise PreflightError("预检 run 登记身份不是该预检线的 train")
        if models.get("fork_snapshot_mode") != "mixed":
            raise PreflightError("预检 run 登记不是 snapshot-on")
        for identity_field, manifest_field in (
            ("code_commit", "code_commit"),
            ("environment_sha256", "environment_sha256"),
            ("batch_name", "batch"),
            ("batch_seeds_sha256", "batch_seeds_sha256"),
        ):
            if identity.get(identity_field) != preflight_manifest.get(manifest_field):
                raise PreflightError(
                    f"预检 run 登记的 {identity_field} 与 line manifest 不符"
                )
        if expected_code_commit is not None and (
            preflight_manifest.get("code_commit") != expected_code_commit
        ):
            raise PreflightError(
                f"{source_line} 预检代码 commit 不是当前 treatment 代码："
                f"{preflight_manifest.get('code_commit')!r} != {expected_code_commit!r}"
            )
        if expected_environment_sha256 is not None and (
            preflight_manifest.get("environment_sha256")
            != expected_environment_sha256[source_line]
        ):
            raise PreflightError(f"{source_line} 预检环境摘要不是当前环境")
        ppo._validate_fork_manifest_prefix(preflight_manifest, line=preflight_line)
        ppo._verify_line_completed_artifacts(
            preflight_manifest,
            run_dir=preflight_root,
            line=preflight_line,
            batch_name=str(preflight_manifest.get("batch")),
            batch_seeds_sha256=str(preflight_manifest.get("batch_seeds_sha256")),
            completed_blocks=COMPLETED_BLOCKS,
            start_block=ppo.PPO_FORK_PREFIX_BLOCKS,
            training_line=source_line,
        )
        new_projection = semantic_block_projection(
            preflight_manifest, source_line=source_line
        )
        baseline = FROZEN_BLOCK_0004_BASELINE.get(source_line)
        if not isinstance(baseline, Mapping):
            raise PreflightError(f"缺 {source_line} 的冻结语义基准")
        if new_projection != baseline:
            raise PreflightError(
                f"{source_line} 预检 block-0004 与冻结基准不符："
                f"{_projection_mismatch_fields(new_projection, baseline)}"
            )
        if new_projection != old_projection:
            raise PreflightError(
                f"{source_line} 预检与旧 control 语义不等价："
                f"{_projection_mismatch_fields(new_projection, old_projection)}"
            )
        prefix = list(new_projection["prefix_block_digests"])
        semantic_digest = str(new_projection["semantic_sha256"])
        lines[source_line] = {
            "control_line": source_line,
            "preflight_line": preflight_line,
            "control_run_dir": str(control_root),
            "preflight_run_dir": str(preflight_root),
            "control_manifest_sha256": control_sha,
            "preflight_manifest_path": str(preflight_manifest_path),
            "preflight_code_commit": preflight_manifest.get("code_commit"),
            "preflight_environment_sha256": preflight_manifest.get(
                "environment_sha256"
            ),
            "semantic_sha256": semantic_digest,
            "semantic_projection": new_projection,
            "block_digest_chain": {
                "kind": "legacy_prefix_plus_normalized_block_0004",
                "prefix_block_digests": prefix,
                "block_0004_semantic_digest": semantic_digest,
                "normalized_chain": prefix + [semantic_digest],
                "legacy_block_digest_cross_run_comparable": False,
            },
        }
    return {
        "kind": "control_equivalence_preflight",
        "protocol": CONTROL_EQUIVALENCE_PROTOCOL,
        "status": "passed",
        "block_index": BLOCK_INDEX,
        "completed_blocks": COMPLETED_BLOCKS,
        "snapshot_mode": "mixed",
        "source_lines": list(requested),
        "lines": lines,
    }


def run_control_preflight(
    *,
    bc_run_dir: str | Path,
    control_run_dirs: Mapping[str, str | Path],
    run_root: str | Path,
    ledger_root: str | Path,
    planned_seconds_per_line: float,
    cap_seconds_per_line: float,
    workers: int = 8,
    shard_games: int = 25,
    run_names: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """跑两条 snapshot-on 预检线各 1 个块并现场校验；本票只实现，不调用。

    不提供自动重试。任一线失败 / 等价失败即抛出；通过的 preflight run 目录才可作为
    ``run_final_evaluation_v2(control_preflight_run_dirs=...)`` 的门禁输入。
    """
    control_dirs = _require_mapping(control_run_dirs, label="control_run_dirs")
    if set(control_dirs) != set(SOURCE_LINES):
        raise PreflightError(f"control_run_dirs 必须恰好是 {SOURCE_LINES}")
    names = (
        {line: str(ppo.PPO_FORK_SPECS[ppo.PPO_PREFLIGHT_LINES[line]]["default_run_name"])
         for line in SOURCE_LINES}
        if run_names is None
        else _require_mapping(run_names, label="run_names")
    )
    if set(names) != set(SOURCE_LINES):
        raise PreflightError(f"run_names 必须恰好是 {SOURCE_LINES}")
    for source_line, run_name in names.items():
        if not isinstance(run_name, str) or not run_name:
            raise PreflightError(f"run_names[{source_line}] 必须是非空字符串")
    # 先确认旧 control 本身仍等于冻结基准，再花任何新对局。
    validate_control_baseline(control_run_dirs=control_dirs)
    lines: dict[str, Any] = {}
    for source_line in SOURCE_LINES:
        line = ppo.PPO_PREFLIGHT_LINES[source_line]
        result = ppo.run_ppo_line(
            line=line,
            bc_run_dir=bc_run_dir,
            run_root=run_root,
            run_name=names[source_line],
            workers=workers,
            shard_games=shard_games,
            max_blocks=COMPLETED_BLOCKS,
            ledger_root=ledger_root,
            checkpoint_evaluator=None,
            planned_seconds=float(planned_seconds_per_line),
            cap_seconds=float(cap_seconds_per_line),
            fork_source_run_dir=control_dirs[source_line],
        )
        if result.get("status") != "completed" or result.get("completed_blocks") != COMPLETED_BLOCKS:
            raise PreflightError(
                f"预检线 {line} 未只完成 1 个新块："
                f"status={result.get('status')!r} "
                f"completed_blocks={result.get('completed_blocks')!r}"
            )
        # 每跑完一条立即校验；失败即停，绝不为第二条再花 1,000 局。
        report = validate_control_preflight(
            control_run_dirs={source_line: control_dirs[source_line]},
            preflight_run_dirs={source_line: str(result["run_dir"])},
            sources=(source_line,),
        )
        lines[source_line] = report["lines"][source_line]
    return {
        "kind": "control_equivalence_preflight",
        "protocol": CONTROL_EQUIVALENCE_PROTOCOL,
        "status": "passed",
        "block_index": BLOCK_INDEX,
        "completed_blocks": COMPLETED_BLOCKS,
        "snapshot_mode": "mixed",
        "source_lines": list(SOURCE_LINES),
        "lines": lines,
    }


__all__ = [
    "BLOCK_INDEX",
    "COMPLETED_BLOCKS",
    "CONTROL_EQUIVALENCE_PROTOCOL",
    "FROZEN_BLOCK_0004_BASELINE",
    "PREFLIGHT_GAME_COUNT",
    "PreflightError",
    "SEMANTIC_BLOCK_PROTOCOL",
    "SOURCE_LINES",
    "project_cache_manifest",
    "project_checkpoint",
    "project_compact_ledger",
    "project_game_ledger",
    "run_control_preflight",
    "semantic_block_digest",
    "semantic_block_projection",
    "validate_control_baseline",
    "validate_control_preflight",
]

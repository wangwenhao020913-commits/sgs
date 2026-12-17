"""Q 尺子 canary 读数（ai-qeval 票 06 / spec §2.6）。

**canary 只抓大错**（spec §2.6 / §7 Q32A）：在**留出批** ``qeval-dev-1`` 的参照对局上，
每个**有得选**（``len(legal_actions) >= 2``）的决定点同时取：

- 现行启发式（参照策略）当场的应答；
- ``RandomPlayer`` 的应答（``ai_stream(seed, seat)``，确定性）；
- 合法放弃 ``legal_decline`` 的应答（:mod:`ai_eval.compat` 的口径）。

然后读 ``Q(s, heuristic) - Q(s, canary)``——现行启发式应当**比随机 / 合法放弃更好**。
这是「读数方向」的体检，不是强度判决：不判 verdict、不打胜率、不写报告之外的任何东西，
也**不进决策路径**。留出批不使用 sealed 命名批（sealed 只在票 06 的考卷里用一次）。

用法（仓根、``PYTHONPATH=tools``）::

    PYTHONPATH=tools .venv/bin/python -m ai_eval qcanary \\
        --out runs/ai-q-eval/qeval-canary-1.report.json --workers 4
"""

from __future__ import annotations

import hashlib
import json
import multiprocessing
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from .compat import legal_decline
from .director import reference_game
from .doudizhu import PLAYERS
from .errors import AiEvalSpecError
from .qmodels import Q_EVAL_V1, Q_EVAL_V1_META
from .qreadout import q_value
from .seeds import derive_qeval_batch
from .stats import BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED, bootstrap_mean_ci

__all__ = [
    "CANARY_BATCH",
    "CANARY_REPORT_SCHEMA",
    "build_report",
    "render_summary_md",
    "run_qcanary",
]

CANARY_BATCH = "qeval-dev-1"
"""canary 的留出批（spec §2.6：不得用 sealed；dev 不参与拟合）。"""

CANARY_REPORT_SCHEMA = "sgs.qeval.canary.v1"

_ROLES: tuple[str, ...] = ("landlord", "farmer")
_METRICS: tuple[str, ...] = ("heuristic_vs_random", "heuristic_vs_decline")
_MAX_WORKERS = 8


def _deal(seed: int) -> dict[str, Any]:
    """跑一局参照对局并在每个有得选的询问上比 Q（纯读，不改参照对局）。"""
    from sgs.agents import RandomPlayer
    from sgs.engine import ai_stream

    randoms = [RandomPlayer(ai_stream(int(seed), seat)) for seat in range(PLAYERS)]
    stats: dict[str, dict[str, dict[str, Any]]] = {
        metric: {
            role: {"sum": 0.0, "n": 0, "win": 0, "tie": 0, "loss": 0} for role in _ROLES
        }
        for metric in _METRICS
    }
    counts = {"points": 0, "choice_points": 0, "forced_points": 0}
    errors: list[str] = []

    def observer(query: Any, action: Any, point: Any) -> None:
        counts["points"] += 1
        actions = list(query.legal_actions)
        if len(actions) < 2:
            counts["forced_points"] += 1
            return
        counts["choice_points"] += 1
        q_heuristic = q_value(query, action, model=Q_EVAL_V1)
        try:
            random_action = randoms[point.seat].respond(query)
        except Exception as error:  # noqa: BLE001 - 单点 canary 失败记下来（未测 ≠ 通过）
            errors.append(f"random: {type(error).__name__}: {error}")
            return
        try:
            decline_action = legal_decline(query)
        except Exception as error:  # noqa: BLE001
            errors.append(f"decline: {type(error).__name__}: {error}")
            return
        q_random = q_value(query, random_action, model=Q_EVAL_V1)
        q_decline = q_value(query, decline_action, model=Q_EVAL_V1)
        for metric, other in (
            ("heuristic_vs_random", q_random),
            ("heuristic_vs_decline", q_decline),
        ):
            bucket = stats[metric][point.role]
            bucket["sum"] += q_heuristic - other
            bucket["n"] += 1
            if q_heuristic > other:
                bucket["win"] += 1
            elif q_heuristic < other:
                bucket["loss"] += 1
            else:
                bucket["tie"] += 1

    reference_game(int(seed), observer=observer)
    return {"seed": int(seed), "counts": counts, "stats": stats, "errors": errors}


def _run_deals(
    seeds: Sequence[int],
    *,
    workers: int,
    progress: Callable[[str, int, int], None] | None = None,
) -> list[dict[str, Any]]:
    total = len(seeds)
    if workers <= 1:
        results = []
        for index, seed in enumerate(seeds, start=1):
            results.append(_deal(int(seed)))
            if progress is not None and (index % 25 == 0 or index == total):
                progress("canary", index, total)
        return results
    context = (
        multiprocessing.get_context("fork")
        if "fork" in multiprocessing.get_all_start_methods()
        else None
    )
    with ProcessPoolExecutor(max_workers=workers, mp_context=context) as pool:
        results = []
        for index, result in enumerate(pool.map(_deal, [int(seed) for seed in seeds]), start=1):
            results.append(result)
            if progress is not None and (index % 25 == 0 or index == total):
                progress("canary", index, total)
    return results


def _slice_summary(deals: Sequence[Mapping[str, Any]], metric: str, role: str | None) -> dict[str, Any]:
    """按副的均值 → 配对 bootstrap（同一副内的决定不独立）。"""
    means: list[float] = []
    total_sum = 0.0
    total_n = 0
    win = tie = loss = 0
    for deal in deals:
        if role is None:
            buckets = [deal["stats"][metric][name] for name in _ROLES]
            n = sum(int(bucket["n"]) for bucket in buckets)
            value = sum(float(bucket["sum"]) for bucket in buckets)
            wins = sum(int(bucket["win"]) for bucket in buckets)
            ties = sum(int(bucket["tie"]) for bucket in buckets)
            losses = sum(int(bucket["loss"]) for bucket in buckets)
        else:
            bucket = deal["stats"][metric][role]
            n = int(bucket["n"])
            value = float(bucket["sum"])
            wins = int(bucket["win"])
            ties = int(bucket["tie"])
            losses = int(bucket["loss"])
        if not n:
            continue
        means.append(value / n)
        total_sum += value
        total_n += n
        win += wins
        tie += ties
        loss += losses
    if not means:
        return {
            "deals": 0,
            "points": 0,
            "mean_diff": None,
            "point_mean_diff": None,
            "ci95": None,
            "win": 0,
            "tie": 0,
            "loss": 0,
        }
    low, high = bootstrap_mean_ci(means, resamples=BOOTSTRAP_RESAMPLES, seed=BOOTSTRAP_SEED)
    return {
        "deals": len(means),
        "points": total_n,
        "mean_diff": round(sum(means) / len(means), 4),
        "point_mean_diff": round(total_sum / total_n, 4),
        "ci95": [round(low, 4), round(high, 4)],
        "win": win,
        "tie": tie,
        "loss": loss,
    }


def build_report(
    *,
    batch: str,
    deals: int,
    batch_deals: int,
    batch_sha256: str,
    seed_sha256: str,
    partial: bool,
    results: Sequence[Mapping[str, Any]],
    cost: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """逐副结果 → canary 报告（整体 + 按角色 + 两种 canary）。"""
    errors: list[dict[str, Any]] = []
    for result in results:
        for message in result.get("errors", []):
            errors.append({"seed": result["seed"], "error": message})
    readings = {
        metric: {
            "overall": _slice_summary(results, metric, None),
            "landlord": _slice_summary(results, metric, "landlord"),
            "farmer": _slice_summary(results, metric, "farmer"),
        }
        for metric in _METRICS
    }
    counts = {
        "deals": len(results),
        "points": sum(int(result["counts"]["points"]) for result in results),
        "choice_points": sum(int(result["counts"]["choice_points"]) for result in results),
        "forced_points": sum(int(result["counts"]["forced_points"]) for result in results),
    }
    return {
        "schema": CANARY_REPORT_SCHEMA,
        "tier": "qcanary",
        "batch": {
            "name": batch,
            "deals": batch_deals,
            "sha256": batch_sha256,
            "seed_sha256": seed_sha256,
        },
        "partial": bool(partial),
        "deals": deals,
        "q_model": {
            "name": Q_EVAL_V1.name,
            "status": Q_EVAL_V1_META["status"],
            "meta": dict(Q_EVAL_V1_META),
        },
        "counts": counts,
        "readings": readings,
        "errors": errors,
        "cost": dict(cost) if cost is not None else None,
    }


def _fmt(value: float | None) -> str:
    return "—" if value is None else f"{value:.4f}"


def render_summary_md(report: Mapping[str, Any]) -> str:
    """canary 人读稿（阈值由 `qthresholds` 判；这里只列读数）。"""
    batch = report["batch"]
    readings = report["readings"]
    counts = report["counts"]
    lines = [
        "# Q 尺子 canary 读数（ai-qeval 票 06）",
        "",
        f"- 留出批：`{batch['name']}`（{batch['deals']} 副；种子 sha `{str(batch['sha256'])[:12]}…`）",
        f"- 决定点：{counts['points']}（有得选 {counts['choice_points']} / 强制 {counts['forced_points']}）",
        f"- Q 尺子：`{report['q_model']['name']}`（{report['q_model']['status']}）",
        f"- 失败：{len(report['errors'])}",
        "",
        "## Q 读数方向（现行启发式 − canary；正 = 现行更高）",
        "",
        "| 对比 | 组 | 副 | 点 | 副均值 | 点均值 | 95% CI | 胜 / 平 / 负 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for metric, label in (
        ("heuristic_vs_random", "现行 vs 随机"),
        ("heuristic_vs_decline", "现行 vs 合法放弃"),
    ):
        for group in ("overall", "landlord", "farmer"):
            entry = readings[metric][group]
            low, high = entry["ci95"] if entry["ci95"] else (None, None)
            lines.append(
                f"| {label} | {group} | {entry['deals']} | {entry['points']} | "
                f"{_fmt(entry['mean_diff'])} | {_fmt(entry['point_mean_diff'])} | "
                f"[{_fmt(low)}, {_fmt(high)}] | {entry['win']} / {entry['tie']} / {entry['loss']} |"
            )
    lines.extend(["", "（canary 只抓大错：方向对即可；不判 verdict、不打胜率。）"])
    return "\n".join(lines) + "\n"


def run_qcanary(
    *,
    batch: str = CANARY_BATCH,
    out: Path | None = None,
    summary: Path | None = None,
    workers: int = 1,
    limit: int | None = None,
    progress: Callable[[str, int, int], None] | None = None,
) -> dict[str, Any]:
    """跑 canary（只开 ``qeval-dev-1``；留出批，不碰 sealed / gold / train）。"""
    if batch != CANARY_BATCH:
        raise AiEvalSpecError(
            f"canary 只跑留出批 {CANARY_BATCH}（{batch!r} 不经过 canary；sealed 不在本入口）"
        )
    if isinstance(workers, bool) or not isinstance(workers, int) or not 1 <= workers <= _MAX_WORKERS:
        raise AiEvalSpecError(f"workers 必须在 1..{_MAX_WORKERS} 内，得到 {workers!r}")
    named = derive_qeval_batch(batch)
    seeds = named.seeds
    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= named.deals:
            raise AiEvalSpecError(f"--limit 必须在 1..{named.deals} 内，得到 {limit!r}")
        seeds = seeds[:limit]
    started = time.perf_counter()
    results = _run_deals(seeds, workers=workers, progress=progress)
    elapsed = time.perf_counter() - started
    seed_sha256 = hashlib.sha256(
        "".join(f"{int(seed)}\n" for seed in sorted(seeds)).encode("utf-8")
    ).hexdigest()
    report = build_report(
        batch=named.name,
        deals=len(seeds),
        batch_deals=named.deals,
        batch_sha256=named.sha256,
        seed_sha256=seed_sha256,
        partial=len(seeds) != named.deals,
        results=results,
        cost={"workers": workers, "elapsed_s": round(elapsed, 1), "deals": len(seeds)},
    )
    if out is not None:
        path = Path(out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
            newline="",
        )
    if summary is not None:
        path = Path(summary)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render_summary_md(report), encoding="utf-8", newline="")
    return report

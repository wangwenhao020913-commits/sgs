"""50 点金标 rollout + Q 一致性读数（ai-qeval 票 05 / spec §2.5 / §2.6 / §2.9）。

**金标**（反事实标签）：从 ``qeval-gold-1``（25 副）的参照对局里，按**角色 × 询问类型**
分层抽 **50 个决定点**；每个点取**全部合法候选**（`query.legal_actions` 原序），
每个候选**续播 R=16 局**、用**同一组续播种子**（共同随机数：同一颗续播种子下所有候选看
同一个未来，候选之间配对可比）；标签 = 终局该座位所在方胜负（`winners` / 胜方一侧，
两处不一致即 fail-closed）。分支可复现：同一 `(seed, seq, 候选, r)` 恒得同一条分支。

- **导演**在 :mod:`ai_eval.director`：重放到决定点 → 注入引擎 `Action` → 参照策略打到终局；
  「续播」= 分叉那一刻按续播种子重采样还没摸到的牌堆顺序 + 三座位的平分抽签流（见那边
  docstring；**不改引擎**）。
- **读数**：Q（``q-eval-v1`` 草稿，:func:`ai_eval.qreadout.q_value`）与 rollout 胜率的一致 /
  差异 —— top-1 一致率、候选对方向一致率（Concordant）、平均 |Q − 胜率|（MAE）、
  |Q 差 − 胜率差|、按角色分报、以及分支级 log loss / Brier（同一候选的 16 条不独立，只作描述量）。
- **纪律**：金标**只验证不拟合**（spec §6 风险表）；`qeval-gold-1` 与 train / dev / sealed
  互斥（入口再断言一次）；sealed 不经过这个入口；若据金标改 Q ⇒ 另立新 `q-eval` 版本（门 1）。
  样本与报告落 ``runs/ai-q-eval/``（gitignored、可重生成）；**不进决策路径**。

用法（仓根、``PYTHONPATH=tools``）::

    PYTHONPATH=tools .venv/bin/python -m ai_eval qgold \\
        --out runs/ai-q-eval/qeval-gold-1.rollouts.jsonl.gz \\
        --report runs/ai-q-eval/qeval-gold-1.report.json \\
        --summary runs/ai-q-eval/qeval-gold-1.md --workers 4
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import math
import multiprocessing
import subprocess
import time
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from sgs.engine import RandomSource

from .director import (
    Point,
    ReferenceGame,
    canonical_action,
    directed_game,
    point_query,
    reference_game,
)
from .doudizhu import DECK_PROFILE, PLAYERS, SIDES
from .errors import AiEvalSpecError
from .qmodels import Q_EVAL_V1, Q_EVAL_V1_META
from .qreadout import QModel, q_value
from .seeds import NamedBatch, derive_qeval_batch
from .versions import git_commit, repository_root

__all__ = [
    "GOLD_BATCH",
    "GOLD_CONTINUATION_STREAM",
    "GOLD_POINTS",
    "GOLD_REPORT_SCHEMA",
    "GOLD_ROLLOUTS",
    "GOLD_SCHEMA",
    "build_report",
    "continuation_seed",
    "gold_pool",
    "load_gold",
    "point_reading",
    "reference_facts",
    "reference_games",
    "render_summary_md",
    "run_qgold",
    "sample_points",
    "select_gold_points",
]

GOLD_SCHEMA = "sgs.qeval.gold.v1"
"""金标样本（``.jsonl.gz``）的 schema：header + point 行 + end 行。"""

GOLD_REPORT_SCHEMA = "sgs.qeval.gold.report.v1"
"""金标读数报告（JSON）的 schema（票 07 的尺子报告读它）。"""

GOLD_BATCH = "qeval-gold-1"
"""金标批（25 副；spec §2.3 / §8.1）。**只跑这一批**（sealed / train / dev 不走这个入口）。"""

GOLD_POINTS = 50
"""金标决定点数（spec §2.5：50 个）。"""

GOLD_ROLLOUTS = 16
"""每个候选的续播局数 R（spec §2.5：R=16）。"""

GOLD_CONTINUATION_STREAM = "qeval_gold"
"""共同续播种子的派生名（``qeval_gold:<seq>:<r>``；与洗牌 / 选牌 / 抽签子流分开）。"""

_OTHER_QEVAL_BATCHES: tuple[str, ...] = (
    "qeval-train-1",
    "qeval-dev-1",
    "qeval-sealed-1",
    "qeval-sealed-2",
)
"""金标不得与之相交的其余 Q 尺子命名批（spec §2.3 / §4.5）。"""

REFERENCE_FILES: Mapping[str, str] = {
    "heuristic_sha256": "src/sgs/agents/heuristic.py",
    "weights_sha256": "src/sgs/agents/weights_data.py",
    "features_sha256": "src/sgs/agents/features.py",
    "weights_module_sha256": "src/sgs/agents/weights.py",
}
"""参照策略 / 特征源的钉死文件（与票 04 采集同一组；sha256 写进样本 header 与报告）。"""

Q_WEIGHTS_PATH = "tools/ai_eval/qweights_data.py"
"""``q-eval-v1`` 权重模块（读 Q 读数用的那一份；sha256 写进 header）。"""

_MAX_WORKERS = 8
_LOG_FLOOR = 1e-12


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha256(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _git_file_sha256(root: Path, ref: str, relative: str) -> str | None:
    """``git show <ref>:<relative>`` 的 sha256；路径不在该提交里 ⇒ ``None``。"""
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "show", f"{ref}:{relative}"],
            capture_output=True,
            check=False,
        )
    except FileNotFoundError as error:  # pragma: no cover - 仓内总有 git
        raise AiEvalSpecError(f"找不到 git 可执行文件（要读 {ref}:{relative}）：{error}") from error
    if completed.returncode != 0:
        return None
    return _sha256_bytes(completed.stdout)


def reference_facts(repo_root: Path | None = None) -> dict[str, Any]:
    """钉死参照 commit + 参照策略 / 特征源的 sha256（与票 04 采集同一条口径）。

    四份文件必须与 ``HEAD`` 逐字节一致（工作树有未提交改动 ⇒ 拒绝，避免把脏工作树当
    参照策略采进金标）。另记 ``q_weights_sha256``（读 Q 读数的那份权重模块）。
    """
    root = Path(repo_root) if repo_root is not None else repository_root()
    commit = git_commit("HEAD", repo_root=root)
    facts: dict[str, Any] = {"commit": commit}
    for name, relative in REFERENCE_FILES.items():
        path = root / relative
        if not path.exists():
            raise AiEvalSpecError(f"参照文件不存在：{relative}（仓库根 {root}）")
        worktree = _file_sha256(path)
        committed = _git_file_sha256(root, "HEAD", relative)
        if committed is None:
            raise AiEvalSpecError(f"HEAD 里没有参照文件 {relative}：参照 commit 与工作树不同源")
        if worktree != committed:
            raise AiEvalSpecError(
                f"参照文件 {relative} 与 HEAD 不一致（工作树有未提交改动）："
                f"工作树 {worktree[:12]} ≠ HEAD {committed[:12]}；先提交或还原再采金标"
            )
        facts[name] = worktree
    weights = root / Q_WEIGHTS_PATH
    if not weights.exists():
        raise AiEvalSpecError(f"读 Q 读数的权重模块不存在：{Q_WEIGHTS_PATH}")
    facts["q_weights_sha256"] = _file_sha256(weights)
    return facts


# ---------------------------------------------------------------------------
# 选点：qeval-gold-1 的参照对局池 → 按 (角色 × 询问类型) 分层抽 50 点
# ---------------------------------------------------------------------------


def _seed_digest(seeds: Sequence[int]) -> str:
    """种子批摘要（与 ``ai_eval.seeds`` 同一口径：排序后逐行 ``<seed>\\n``）。"""
    text = "".join(f"{int(seed)}\n" for seed in sorted(seeds))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _gold_batch(batch: str) -> NamedBatch:
    """只开 ``qeval-gold-1``，并再断言一次与其余 Q 尺子批互斥（spec §2.3）。"""
    if batch != GOLD_BATCH:
        raise AiEvalSpecError(
            f"金标只跑 {GOLD_BATCH}（{batch!r} 不经过这个入口；"
            "sealed / train / dev 不走金标）"
        )
    named = derive_qeval_batch(batch)
    mine = set(named.seeds)
    for other in _OTHER_QEVAL_BATCHES:
        overlap = mine & set(derive_qeval_batch(other).seeds)
        if overlap:
            raise AiEvalSpecError(
                f"{batch} 与 {other} 的种子有 {len(overlap)} 个重叠（金标须与其余批互斥）"
            )
    return named


def reference_games(seeds: Sequence[int]) -> tuple[ReferenceGame, ...]:
    """逐个种子跑参照对局（按种子升序；产品发牌 + 参照策略）。"""
    return tuple(reference_game(int(seed)) for seed in sorted(seeds))


def gold_pool(seeds: Sequence[int]) -> tuple[Point, ...]:
    """金标决定点池 = 这些种子的参照对局里**全部询问**（含只有一条合法候选的强制应答）。"""
    return tuple(point for game in reference_games(seeds) for point in game.points)


def sample_points(pool: Sequence[Point], *, total: int = GOLD_POINTS) -> tuple[Point, ...]:
    """按 ``(角色, 询问类型)`` 分层抽 ``total`` 个决定点（确定性、可复算）。

    - 配额 = 按层规模比例的最大余数法（余数平票按层键升序）；
    - 非空层至少 1（从配额最大的层借；层数 > ``total`` 时按比例即可）；
    - 层内按 ``(seed, seq)`` 排序后**均匀间隔**取（同一池子恒取到同一批点）。
    """
    if isinstance(total, bool) or not isinstance(total, int) or total < 1:
        raise AiEvalSpecError(f"金标点数必须是正整数，得到 {total!r}")
    items = list(pool)
    if total > len(items):
        raise AiEvalSpecError(f"决定点池只有 {len(items)} 个点，抽不出 {total} 个")
    strata: dict[tuple[str, str], list[Point]] = defaultdict(list)
    for point in items:
        strata[(point.role, point.kind)].append(point)
    keys = sorted(strata)
    n_total = len(items)
    exact = {key: total * len(strata[key]) / n_total for key in keys}
    quota = {key: int(exact[key]) for key in keys}
    remainder = total - sum(quota.values())
    order = sorted(keys, key=lambda key: (-(exact[key] - quota[key]), key))
    for key in order[:remainder]:
        quota[key] += 1
    for key in keys:
        if quota[key]:
            continue
        donors = [donor for donor in keys if quota[donor] > 1]
        if not donors:
            break
        donor = max(donors, key=lambda item: (quota[item], item))
        quota[donor] -= 1
        quota[key] = 1
    picks: list[Point] = []
    for key in keys:
        bucket = sorted(strata[key], key=lambda point: (point.seed, point.seq))
        count = quota[key]
        for index in range(count):
            position = ((2 * index + 1) * len(bucket)) // (2 * count)
            picks.append(bucket[position])
    picks.sort(key=lambda point: (point.seed, point.seq))
    return tuple(picks)


def select_gold_points(*, batch: str = GOLD_BATCH, total: int = GOLD_POINTS) -> tuple[Point, ...]:
    """``qeval-gold-1`` 的参照对局池 → 分层抽 ``total`` 个决定点。"""
    named = _gold_batch(batch)
    return sample_points(gold_pool(named.seeds), total=total)


# ---------------------------------------------------------------------------
# 共同续播种子（Q 的 R=16 分支；同一询问的所有候选共用同一组）
# ---------------------------------------------------------------------------


def continuation_seed(seed: int, seq: int, index: int) -> int:
    """决定点 ``(seed, seq)`` 的第 ``index`` 颗共同续播种子（与候选无关 ⇒ 候选配对）。

    派生：``RandomSource(seed).substream("qeval_gold:<seq>:<index>").randbelow(2**64)``
    —— 名字派生、确定性、与发牌 / ``ai:<seat>`` 子流互不消耗。
    """
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        raise AiEvalSpecError(f"续播序号必须是非负整数，得到 {index!r}")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        raise AiEvalSpecError(f"询问 seq 必须是非负整数，得到 {seq!r}")
    stream = RandomSource(int(seed)).substream(f"{GOLD_CONTINUATION_STREAM}:{seq}:{index}")
    return stream.randbelow(1 << 64)


# ---------------------------------------------------------------------------
# 读数：每个决定点上全部候选的 Q（一次性重放到那一问算出来）
# ---------------------------------------------------------------------------


def point_reading(point: Point, *, model: QModel = Q_EVAL_V1) -> tuple[float, ...]:
    """该决定点上每个合法候选的 Q 读数（与候选表**同一次重放**；不一致即 fail-closed）。"""
    query = point_query(point.seed, seq=point.seq, seat=point.seat)
    actions = list(query.legal_actions)
    texts = tuple(canonical_action(action) for action in actions)
    if texts != point.candidates:
        raise AiEvalSpecError(
            f"seed={point.seed} seq={point.seq}：重放出的候选与选点时不一致"
        )
    return tuple(q_value(query, action, model=model) for action in actions)


# ---------------------------------------------------------------------------
# rollout：一个候选一条分支（worker 里跑；payload 全是可 pickle 的标量）
# ---------------------------------------------------------------------------


def _rollout_one(payload: tuple[int, int, int, str, int, int, str, int]) -> dict[str, Any]:
    """一条分支：``(seed, seq, seat, side, candidate, r, answer, continuation_seed)`` → 终局事实。"""
    seed, seq, seat, side, candidate, index, answer, cont = payload
    try:
        result = directed_game(
            seed, seq=seq, seat=seat, answer=answer, continuation_seed=cont
        )
    except Exception as error:  # noqa: BLE001 - 单分支失败记成本分支的 error（fail-closed）
        return {"error": f"{type(error).__name__}: {error}"}
    if result.side not in SIDES or not result.winners:
        return {"error": f"终局没有胜方：side={result.side!r} winners={result.winners!r}"}
    won = seat in result.winners
    if (result.side == side) != won:
        return {
            "error": (
                f"标签口径不一致：side={side} winners={list(result.winners)} "
                f"win_side={result.side}"
            )
        }
    return {"winners": list(result.winners), "win_side": result.side, "y": 1 if won else 0}


def _run_branches(
    payloads: Sequence[tuple[int, int, int, str, int, int, str, int]],
    *,
    workers: int,
    progress: Callable[[str, int, int], None] | None = None,
) -> list[dict[str, Any]]:
    total = len(payloads)
    if workers <= 1:
        results: list[dict[str, Any]] = []
        for index, payload in enumerate(payloads, start=1):
            results.append(_rollout_one(payload))
            if progress is not None and (index % 100 == 0 or index == total):
                progress("gold", index, total)
        return results
    context = (
        multiprocessing.get_context("fork")
        if "fork" in multiprocessing.get_all_start_methods()
        else None
    )
    with ProcessPoolExecutor(max_workers=workers, mp_context=context) as pool:
        results = []
        for index, result in enumerate(pool.map(_rollout_one, payloads), start=1):
            results.append(result)
            if progress is not None and (index % 100 == 0 or index == total):
                progress("gold", index, total)
    return results


# ---------------------------------------------------------------------------
# 样本文件（gold rollout）：header + point 行 + end 行
# ---------------------------------------------------------------------------


def _write_line(handle: Any, payload: Mapping[str, Any]) -> None:
    handle.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True))
    handle.write("\n")


def _write_samples(path: Path, header: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], *, branches: int, errors: int) -> None:
    """写金标样本（gzip ``mtime=0`` + 固定名字 ⇒ 同批同树重跑逐字节同文件）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as raw:
        with gzip.GzipFile(
            filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9
        ) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as handle:
                _write_line(handle, header)
                for row in rows:
                    _write_line(handle, row)
                _write_line(
                    handle,
                    {
                        "t": "end",
                        "points": len(rows),
                        "branches": branches,
                        "errors": errors,
                    },
                )


def load_gold(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """读金标样本（``.jsonl.gz``）→ ``(header, point 行)``；结构坏 / 计数不符 ⇒ fail-closed。"""
    header: dict[str, Any] | None = None
    rows: list[dict[str, Any]] = []
    end: dict[str, Any] | None = None
    with gzip.open(Path(path), "rt", encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            row = json.loads(line)
            kind = row.get("t")
            if kind == "header":
                if header is not None or number != 1:
                    raise AiEvalSpecError(f"金标样本第 {number} 行的 header 位置不对")
                header = row
            elif kind == "point":
                rows.append(row)
            elif kind == "end":
                if end is not None:
                    raise AiEvalSpecError(f"金标样本第 {number} 行出现了第二个 end 行")
                end = row
            else:
                raise AiEvalSpecError(f"金标样本第 {number} 行的类型不认识：{kind!r}")
    if header is None or end is None:
        raise AiEvalSpecError("金标样本缺 header / end 行")
    if header.get("schema") != GOLD_SCHEMA:
        raise AiEvalSpecError(f"金标样本的 schema 不对：{header.get('schema')!r}")
    if int(end.get("points", -1)) != len(rows):
        raise AiEvalSpecError(
            f"金标样本的 end 行点数（{end.get('points')}）≠ point 行数（{len(rows)}）"
        )
    return header, rows


# ---------------------------------------------------------------------------
# 报告：Q vs rollout 的一致 / 差异
# ---------------------------------------------------------------------------


def _branch_rows(item: Mapping[str, Any]) -> list[dict[str, Any]]:
    branches = item.get("branches")
    if not isinstance(branches, list):
        raise AiEvalSpecError(f"候选 {item.get('i')!r} 缺 branches")
    return branches


def _point_metrics(row: Mapping[str, Any]) -> dict[str, Any]:
    """一个决定点的候选表 → Q vs rollout 读数（含 top-1 / 候选对 / MAE / 差）。"""
    seed = int(row["seed"])
    seq = int(row["seq"])
    seat = int(row["seat"])
    side = str(row["side"])
    candidates: list[dict[str, Any]] = []
    for item in row["candidates"]:
        branches = _branch_rows(item)
        ok = [branch for branch in branches if "error" not in branch]
        wins = 0
        for branch in ok:
            y = int(branch["y"])
            winners = tuple(int(entry) for entry in branch["winners"])
            win_side = branch.get("win_side")
            if (seat in winners) != bool(y) or (win_side == side) != bool(y):
                raise AiEvalSpecError(
                    f"seed={seed} seq={seq} 候选 {item.get('i')} 的标签不自洽："
                    f"winners={winners} win_side={win_side} side={side} y={y}"
                )
            wins += y
        candidates.append(
            {
                "i": int(item["i"]),
                "chosen": bool(item["chosen"]),
                "q": float(item["q"]),
                "wins": wins,
                "rollouts": len(ok),
                "errors": len(branches) - len(ok),
                "win_rate": (wins / len(ok)) if ok else None,
            }
        )
    usable = [entry for entry in candidates if entry["win_rate"] is not None]
    qs = [entry["q"] for entry in usable]
    rates = [entry["win_rate"] for entry in usable]
    point: dict[str, Any] = {
        "seed": seed,
        "seq": seq,
        "seat": seat,
        "kind": str(row["kind"]),
        "role": str(row["role"]),
        "side": side,
        "candidates": candidates,
        "reference": dict(row.get("reference", {})),
        "q_top": [],
        "rollout_top": [],
        "top1_agree": None,
        "pairs": {"concordant": 0, "discordant": 0, "tied": 0},
        "mae": None,
        "gap_q": None,
        "gap_rollout": None,
        "gap_diff": None,
    }
    if len(usable) != len(candidates) or not usable:
        # 有候选一个分支都没跑成 / 候选表空：这个点不进一致性读数（errors 单列）
        return point
    best_q = max(qs)
    best_rate = max(rates)
    point["q_top"] = [entry["i"] for entry in usable if entry["q"] == best_q]
    point["rollout_top"] = [entry["i"] for entry in usable if entry["win_rate"] == best_rate]
    if len(usable) >= 2:
        point["top1_agree"] = bool(set(point["q_top"]) & set(point["rollout_top"]))
    pairs = {"concordant": 0, "discordant": 0, "tied": 0}
    for left in range(len(usable)):
        for right in range(left + 1, len(usable)):
            q_gap = usable[left]["q"] - usable[right]["q"]
            r_gap = usable[left]["win_rate"] - usable[right]["win_rate"]
            if q_gap == 0 or r_gap == 0:
                pairs["tied"] += 1
            elif (q_gap > 0) == (r_gap > 0):
                pairs["concordant"] += 1
            else:
                pairs["discordant"] += 1
    point["pairs"] = pairs
    point["mae"] = sum(abs(entry["q"] - entry["win_rate"]) for entry in usable) / len(usable)
    point["gap_q"] = best_q - min(qs)
    point["gap_rollout"] = best_rate - min(rates)
    point["gap_diff"] = abs(point["gap_q"] - point["gap_rollout"])
    return point


def _agreement(points: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """一致 / 差异的聚合读数（全体 + 按角色）。

    MAE 按**候选**平均（每个候选一条 ``|Q − rollout 胜率|``；只算候选齐全、无分支
    缺失的点）；``gap`` 只算有得选（≥2 候选）的点。
    """
    choice = [point for point in points if point["top1_agree"] is not None]
    top1_agree = sum(1 for point in choice if point["top1_agree"])
    # rollout 全并列（所有候选同胜率）的点上「top-1 一致」按定义自动成立（交集非空）——
    # 单独报一份「rollout 分得开」的点（最大胜率 > 最小胜率），免得被并列灌水。
    distinct = [
        point for point in choice if (point["gap_rollout"] or 0.0) > 0.0
    ]
    distinct_agree = sum(1 for point in distinct if point["top1_agree"])
    concordant = sum(point["pairs"]["concordant"] for point in points)
    discordant = sum(point["pairs"]["discordant"] for point in points)
    tied = sum(point["pairs"]["tied"] for point in points)
    maes = [
        abs(entry["q"] - entry["win_rate"])
        for point in points
        if point["mae"] is not None
        for entry in point["candidates"]
        if entry["win_rate"] is not None
    ]
    gaps = [point["gap_diff"] for point in choice if point["gap_diff"] is not None]
    return {
        "points": len(points),
        "points_with_choice": len(choice),
        "top1": {
            "agree": top1_agree,
            "total": len(choice),
            "rate": (top1_agree / len(choice)) if choice else None,
        },
        "top1_distinct": {
            "agree": distinct_agree,
            "total": len(distinct),
            "rate": (distinct_agree / len(distinct)) if distinct else None,
        },
        "pairwise": {
            "concordant": concordant,
            "discordant": discordant,
            "tied": tied,
            "rate": (concordant / (concordant + discordant)) if (concordant + discordant) else None,
        },
        "mae": {
            "mean": (sum(maes) / len(maes)) if maes else None,
            "count": len(maes),
        },
        "gap": {
            "mean_abs_diff": (sum(gaps) / len(gaps)) if gaps else None,
            "points": len(gaps),
        },
    }


def _calibration(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """分支级 log loss / Brier vs 恒先验（**同一候选的 R 条不独立，只作描述量**）。"""
    total = 0
    log_loss = 0.0
    brier = 0.0
    labels: list[int] = []
    for row in rows:
        for item in row["candidates"]:
            q = float(item["q"])
            p = min(max(q, _LOG_FLOOR), 1.0 - _LOG_FLOOR)
            for branch in _branch_rows(item):
                if "error" in branch:
                    continue
                y = int(branch["y"])
                labels.append(y)
                log_loss += -(y * math.log(p) + (1 - y) * math.log(1.0 - p))
                brier += (y - p) ** 2
                total += 1
    if not total:
        return {"branches": 0, "log_loss": None, "brier": None, "constant_log_loss": None, "constant_brier": None, "base_rate": None}
    base = sum(labels) / total
    p_const = min(max(base, _LOG_FLOOR), 1.0 - _LOG_FLOOR)
    return {
        "branches": total,
        "log_loss": log_loss / total,
        "brier": brier / total,
        "base_rate": base,
        "constant_log_loss": -(base * math.log(p_const) + (1 - base) * math.log(1.0 - p_const)),
        "constant_brier": base * (1.0 - base),
    }


def build_report(
    header: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    cost: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """样本 header + point 行 → 金标读数报告（全体 + 按角色 + 分支级校准 + 成本）。"""
    points = [_point_metrics(row) for row in rows]
    by_role = {
        role: _agreement([point for point in points if point["role"] == role])
        for role in ("landlord", "farmer")
    }
    errors = 0
    branches = 0
    candidates = 0
    for row in rows:
        for item in row["candidates"]:
            candidates += 1
            for branch in _branch_rows(item):
                branches += 1
                if "error" in branch:
                    errors += 1
    return {
        "schema": GOLD_REPORT_SCHEMA,
        "tier": "qgold",
        "batch": {
            "name": header.get("batch"),
            "deals": header.get("batch_deals"),
            "sha256": header.get("batch_sha256"),
            "seed_sha256": header.get("seed_sha256"),
        },
        "profile": header.get("profile"),
        "mode": header.get("mode"),
        "players": header.get("players"),
        "deck_profile": header.get("deck_profile"),
        "q_model": dict(header.get("q_model", {})),
        "reference": dict(header.get("reference", {})),
        "selection": dict(header.get("selection", {})),
        "continuation": dict(header.get("continuation", {})),
        "rollouts": header.get("rollouts"),
        "points_requested": header.get("points"),
        "partial": bool(header.get("partial")),
        "cost": dict(cost) if cost is not None else None,
        "points": points,
        "agreement": _agreement(points),
        "by_role": by_role,
        "calibration": _calibration(rows),
        "counts": {
            "points": len(rows),
            "candidates": candidates,
            "branches": branches,
            "errors": errors,
        },
        "errors": errors,
    }


def _fmt_rate(value: float | None) -> str:
    return "—" if value is None else f"{value:.3f}"


def _fmt_num(value: float | None) -> str:
    return "—" if value is None else f"{value:.4f}"


def render_summary_md(report: Mapping[str, Any]) -> str:
    """金标读数的人读稿（JSON 全量在报告里；这里只列一致 / 差异与成本）。"""
    batch = report.get("batch", {})
    counts = report.get("counts", {})
    agreement = report.get("agreement", {})
    calibration = report.get("calibration", {})
    cost = report.get("cost") or {}
    q_model = report.get("q_model", {})
    reference = report.get("reference", {})
    lines = [
        f"# 金标 rollout 读数（{batch.get('name')}；ai-qeval 票 05）",
        "",
        f"- 批次：`{batch.get('name')}`（{batch.get('deals')} 副；种子批 sha `{str(batch.get('sha256'))[:12]}…`）",
        f"- 决定点：{counts.get('points')} 个（按 角色 × 询问类型 分层）；候选 {counts.get('candidates')} 条；"
        f"分支 {counts.get('branches')} 条（R={report.get('rollouts')} / 候选；失败 {counts.get('errors')} 条）",
        f"- Q 尺子：`{q_model.get('name')}`（{q_model.get('status')}）；权重模块 sha `{str(reference.get('q_weights_sha256'))[:12]}…`",
        f"- 参照 commit：`{str(reference.get('commit'))[:12]}`；heuristic sha `{str(reference.get('heuristic_sha256'))[:12]}…`",
        f"- 部分批：{'是' if report.get('partial') else '否'}",
        "",
        "## 成本",
        "",
    ]
    if cost:
        lines.extend(
            [
                "| 项 | 值 |",
                "|---|---|",
                f"| 参照对局（25 副） | {cost.get('reference_games_s')} s |",
                f"| rollout（{cost.get('branches')} 分支） | {cost.get('rollout_s')} s（{cost.get('workers')} 进程） |",
                f"| 单分支 | {cost.get('ms_per_branch')} ms |",
                f"| 合计 | {cost.get('total_s')} s |",
            ]
        )
    else:
        lines.append("（从样本重建的报告：没有当次成本记录）")
    lines.extend(
        [
            "",
            "## Q vs rollout 的一致 / 差异",
            "",
            "| 指标 | 值 |",
            "|---|---|",
            f"| 决定点 | {agreement.get('points')} |",
            f"| 有得选的点（≥2 候选） | {agreement.get('points_with_choice')} |",
            f"| top-1 一致（按定义，含 rollout 全并列的点） | {agreement['top1']['agree']} / {agreement['top1']['total']}（{_fmt_rate(agreement['top1']['rate'])}） |",
            f"| top-1 一致（只看 rollout 分得开的点） | {agreement['top1_distinct']['agree']} / {agreement['top1_distinct']['total']}（{_fmt_rate(agreement['top1_distinct']['rate'])}） |",
            f"| 候选对方向一致 | {agreement['pairwise']['concordant']} / "
            f"{agreement['pairwise']['concordant'] + agreement['pairwise']['discordant']}"
            f"（{_fmt_rate(agreement['pairwise']['rate'])}；并列 {agreement['pairwise']['tied']}） |",
            f"| 平均 abs(Q − rollout 胜率) | {_fmt_num(agreement['mae']['mean'])}（n={agreement['mae']['count']}） |",
            f"| 平均 abs(Q 差 − 胜率差) | {_fmt_num(agreement['gap']['mean_abs_diff'])}（{agreement['gap']['points']} 个有得选的点） |",
            f"| 分支 log loss / Brier | {_fmt_num(calibration.get('log_loss'))} / "
            f"{_fmt_num(calibration.get('brier'))}（恒先验 {_fmt_num(calibration.get('constant_log_loss'))} / "
            f"{_fmt_num(calibration.get('constant_brier'))}，base rate {_fmt_num(calibration.get('base_rate'))}） |",
            "",
            "（分支级校准：同一候选的 R 条分支不独立，只作描述量；主判据是候选排序 / 概率差。）",
            "",
            "### 按角色",
            "",
            "| 角色 | 点 | 有得选 | top-1 一致 | top-1（分得开） | 方向一致 | 平均 MAE |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for role in ("landlord", "farmer"):
        entry = report.get("by_role", {}).get(role, {})
        pair = entry.get("pairwise", {})
        total_pairs = pair.get("concordant", 0) + pair.get("discordant", 0)
        lines.append(
            f"| {role} | {entry.get('points')} | {entry.get('points_with_choice')} | "
            f"{entry.get('top1', {}).get('agree')} / {entry.get('top1', {}).get('total')} | "
            f"{entry.get('top1_distinct', {}).get('agree')} / {entry.get('top1_distinct', {}).get('total')} | "
            f"{pair.get('concordant')} / {total_pairs}（{_fmt_rate(pair.get('rate'))}） | "
            f"{_fmt_num(entry.get('mae', {}).get('mean'))} |"
        )
    points = report.get("points", [])
    mismatches = [
        point
        for point in points
        if point.get("top1_agree") is False
    ]
    mismatches.sort(key=lambda point: (-(point.get("mae") or 0.0), point["seed"], point["seq"]))
    lines.extend(["", f"### top-1 不一致的点（{len(mismatches)} 个）", ""])
    if mismatches:
        lines.extend(
            [
                "| seed | seq | seat | kind | Q top（q） | rollout top（胜率） | MAE |",
                "|---|---|---|---|---|---|---|",
            ]
        )
        for point in mismatches[:20]:
            candidates = {entry["i"]: entry for entry in point["candidates"]}
            q_top = "、".join(
                f"#{index}({candidates[index]['q']:.3f})" for index in point["q_top"]
            )
            r_top = "、".join(
                f"#{index}({candidates[index]['win_rate']:.3f})" for index in point["rollout_top"]
            )
            lines.append(
                f"| {point['seed']} | {point['seq']} | {point['seat']} | {point['kind']} | "
                f"{q_top} | {r_top} | {_fmt_num(point['mae'])} |"
            )
        if len(mismatches) > 20:
            lines.append("")
            lines.append(f"（其余 {len(mismatches) - 20} 个见报告 JSON 的 `points`）")
    else:
        lines.append("（无：所有 ≥2 候选的点上 Q 的 top 与 rollout 的 top 都对得上）")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# 一条龙：选点 → Q 读数 → rollout → 样本 → 报告 → 人读稿
# ---------------------------------------------------------------------------


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
        newline="",
    )


def _write_text(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="")


def _gold_header(
    named: NamedBatch,
    *,
    pool_points: int,
    selected: Sequence[Point],
    rollouts: int,
    reference: Mapping[str, Any],
) -> dict[str, Any]:
    candidates = sum(len(point.candidates) for point in selected)
    return {
        "t": "header",
        "schema": GOLD_SCHEMA,
        "batch": named.name,
        "batch_deals": named.deals,
        "batch_sha256": named.sha256,
        "deals": named.deals,
        "seed_sha256": _seed_digest(named.seeds),
        "points": len(selected),
        "rollouts": rollouts,
        "partial": len(selected) != GOLD_POINTS or rollouts != GOLD_ROLLOUTS,
        "players": PLAYERS,
        "mode": "pve",
        "profile": "doudizhu",
        "deck_profile": DECK_PROFILE,
        "selection": {
            "pool": "qeval-gold-1 全部参照对局的每一次询问（含单候选的强制应答）",
            "stratified_by": ["role", "kind"],
            "allocation": "规模比例最大余数法 + 非空层至少 1",
            "within_stratum": "(seed, seq) 升序后均匀间隔",
            "pool_points": pool_points,
            "points": len(selected),
            "candidates": candidates,
        },
        "continuation": {
            "rollouts": rollouts,
            "stream": GOLD_CONTINUATION_STREAM,
            "derivation": "RandomSource(seed).substream('qeval_gold:<seq>:<r>').randbelow(2**64)",
            "fork": "分叉点重采样还没摸到的牌堆顺序 + 三座位换 ai_stream(continuation_seed, seat)",
            "shared": "同一决定点的 R 颗续播种子对所有候选相同（共同随机数）",
        },
        "reference": dict(reference),
        "q_model": {
            "name": Q_EVAL_V1.name,
            "status": Q_EVAL_V1_META["status"],
            "meta": dict(Q_EVAL_V1_META),
            "weights_sha256": reference.get("q_weights_sha256"),
        },
    }


def run_qgold(
    *,
    batch: str = GOLD_BATCH,
    out: Path | None = None,
    report: Path | None = None,
    summary: Path | None = None,
    source: Path | None = None,
    workers: int = 1,
    points: int = GOLD_POINTS,
    rollouts: int = GOLD_ROLLOUTS,
    progress: Callable[[str, int, int], None] | None = None,
) -> dict[str, Any]:
    """跑（或重算）金标：选点 → Q 读数 → R 条分支 rollout → 样本 → 报告 → 人读稿。

    - ``out``：金标样本 ``.jsonl.gz``（跑 rollout 时必填；``source`` 给出时不用）；
    - ``source``：已有的金标样本——只重算报告 / 人读稿，不重跑 rollout（成本记为 ``None``）；
    - ``points`` / ``rollouts``：只给小步验证用（≠ 50 / 16 时 header 标 ``partial``）。
    """
    if isinstance(workers, bool) or not isinstance(workers, int) or not 1 <= workers <= _MAX_WORKERS:
        raise AiEvalSpecError(f"workers 必须在 1..{_MAX_WORKERS} 内，得到 {workers!r}")
    if isinstance(rollouts, bool) or not isinstance(rollouts, int) or rollouts < 1:
        raise AiEvalSpecError(f"rollouts 必须是正整数，得到 {rollouts!r}")
    if isinstance(points, bool) or not isinstance(points, int) or points < 1:
        raise AiEvalSpecError(f"points 必须是正整数，得到 {points!r}")
    if source is not None:
        header, rows = load_gold(Path(source))
        report_obj = build_report(header, rows)
        if report is not None:
            _write_json(Path(report), report_obj)
        if summary is not None:
            _write_text(Path(summary), render_summary_md(report_obj))
        return report_obj
    if out is None:
        raise AiEvalSpecError("qgold 需要 --out（金标样本 .jsonl.gz）或 --from（已有样本）")
    named = _gold_batch(batch)
    started = time.perf_counter()
    games = reference_games(named.seeds)
    pool = tuple(point for game in games for point in game.points)
    selected = sample_points(pool, total=points)
    reference = reference_facts()
    reference_elapsed = time.perf_counter() - started
    winners_by_seed = {game.seed: game.winners for game in games}
    readings = [point_reading(point) for point in selected]
    header = _gold_header(
        named,
        pool_points=len(pool),
        selected=selected,
        rollouts=rollouts,
        reference=reference,
    )
    payloads: list[tuple[int, int, int, str, int, int, str, int]] = []
    for point in selected:
        for candidate, answer in enumerate(point.candidates):
            for index in range(rollouts):
                payloads.append(
                    (
                        point.seed,
                        point.seq,
                        point.seat,
                        point.side,
                        candidate,
                        index,
                        answer,
                        continuation_seed(point.seed, point.seq, index),
                    )
                )
    rollout_started = time.perf_counter()
    results = _run_branches(payloads, workers=workers, progress=progress)
    rollout_elapsed = time.perf_counter() - rollout_started
    rows: list[dict[str, Any]] = []
    branches = 0
    errors = 0
    cursor = 0
    for point, q_values in zip(selected, readings):
        candidates: list[dict[str, Any]] = []
        for candidate, (answer, qv) in enumerate(zip(point.candidates, q_values)):
            branch_rows: list[dict[str, Any]] = []
            for index in range(rollouts):
                result = results[cursor]
                cursor += 1
                branches += 1
                if "error" in result:
                    errors += 1
                    branch_rows.append({"r": index, "error": result["error"]})
                else:
                    branch_rows.append(
                        {
                            "r": index,
                            "winners": result["winners"],
                            "win_side": result["win_side"],
                            "y": result["y"],
                        }
                    )
            candidates.append(
                {
                    "i": candidate,
                    "action": json.loads(answer),
                    "chosen": candidate == point.chosen,
                    "q": qv,
                    "branches": branch_rows,
                }
            )
        winners = winners_by_seed[point.seed]
        rows.append(
            {
                "t": "point",
                "seed": point.seed,
                "seq": point.seq,
                "seat": point.seat,
                "kind": point.kind,
                "role": point.role,
                "side": point.side,
                "candidates": candidates,
                "reference": {
                    "winners": list(winners),
                    "y": 1 if point.seat in winners else 0,
                    "action": json.loads(point.chosen_action),
                    "chosen": point.chosen,
                },
            }
        )
    _write_samples(Path(out), header, rows, branches=branches, errors=errors)
    total_elapsed = time.perf_counter() - started
    cost = {
        "reference_games_s": round(reference_elapsed, 1),
        "rollout_s": round(rollout_elapsed, 1),
        "total_s": round(total_elapsed, 1),
        "workers": workers,
        "games": len(games),
        "points": len(selected),
        "candidates": sum(len(point.candidates) for point in selected),
        "branches": branches,
        "ms_per_branch": round(1000.0 * rollout_elapsed / branches, 1) if branches else None,
        "errors": errors,
    }
    report_obj = build_report(header, rows, cost=cost)
    if report is not None:
        _write_json(Path(report), report_obj)
    if summary is not None:
        _write_text(Path(summary), render_summary_md(report_obj))
    return report_obj

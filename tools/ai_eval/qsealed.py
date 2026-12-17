"""sealed 768 考卷 + 双读数 + 胜率护栏（ai-qeval 票 06 / spec §2.6 / §2.8）。

**考卷**（``qeval-sealed-2``，一次用后退役；``qeval-sealed-1`` 已用后退役）：

- 参照策略（钉死的 HEAD 启发式）在 768 副上打完整局；**每一局的每一次询问**都是考试点
  （`seed + seq + 作答座位` 可定位；含只有一条合法候选的强制应答）。
- 参战版本（candidate / baseline）在**同一批考试点**各答一次：参照局本身不改，版本只在
  旁路被问一次（`reference_game(observer=...)`），所以同一张考卷不随版本换题。
- 每个点读 Q（``q-eval-v1``）：**所选 Q** = 该版所选动作的 Q；**悔值** = 全合法候选最高 Q
  − 所选 Q。按地主 / 农民分组；每副取该副全部考试点的均值，再对**副**做配对 bootstrap
  （同一副内的决策不独立）。
- **胜率护栏**：同一批 768 副跑完整对局（换座配对口径：A 局 candidate 坐抽签席 0、其余
  两席 baseline；B 局三席全 baseline），只报胜率 / 配对差 / CI 与 δ，不给过程。
- **阈值**：从 :mod:`ai_eval.qthresholds` 读冻结值（pilot 后、开卷前写死）；本模块不调参、
  不回写阈值。**不拿 sealed 调参**；跑完即退役（``runs/ai-q-eval/qeval-sealed-2.used.json``）。
- **报告**：JSON / 人读稿 / 样本（``runs/ai-q-eval/``，gitignored、可重生成）给票 07 / 08；
  报告含校淮 / 金标 / canary 三件质量读数与 top-N 反应点。**不改引擎、不改决策 / 记录流**。
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import math
import multiprocessing
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from sgs_batch import run_one
from sgs.engine import ai_stream

from .director import Point, canonical_action, reference_game
from .doudizhu import DECK_PROFILE, PLAYERS, doudizhu_deal, doudizhu_spec
from .errors import AiEvalSpecError
from .gold import reference_facts
from .qmodels import Q_EVAL_V1, Q_EVAL_V1_META
from .qreadout import q_value
from .seeds import derive_qeval_batch
from .stats import BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED, bootstrap_mean_ci
from .versions import DEFAULT_VERSIONS_DIR, LoadedVersion, load_version, repository_root

__all__ = [
    "SEALED_BATCH",
    "SEALED_REPORT_SCHEMA",
    "SEALED_SCHEMA",
    "SEALED_TOP_N",
    "build_report",
    "exam_points",
    "load_sealed",
    "render_summary_md",
    "run_exam",
    "run_guardrail",
    "run_qguardrail_pilot",
    "run_qsealed",
]

SEALED_BATCH = "qeval-sealed-2"
"""sealed 考卷 / 胜率护栏的当前命名批（768 副；票 06 换卷，sealed-1 已退役）。"""

SEALED_SCHEMA = "sgs.qeval.sealed.v1"
"""样本（``.jsonl.gz``）的 schema：header + deal / win / reaction 行 + end。"""

SEALED_REPORT_SCHEMA = "sgs.qeval.sealed.report.v1"
"""读数报告（JSON）的 schema（票 07 / 08 读它）。"""

SEALED_TOP_N = 20
"""top-N 反应点（spec §8.4：默认 20 / 版本）。"""

_ROLES: tuple[str, ...] = ("landlord", "farmer")
_MAX_WORKERS = 8
_USED_MARKER = Path("runs") / "ai-q-eval" / f"{SEALED_BATCH}.used.json"
_QUALITY_FILES = {
    "calibration": Path("runs") / "ai-q-eval" / "q-eval-v1-draft.report.json",
    "gold": Path("runs") / "ai-q-eval" / "qeval-gold-1.report.json",
    "canary": Path("runs") / "ai-q-eval" / "qeval-canary-1.report.json",
}
"""三件质量读数的默认落点（都在 ``runs/ai-q-eval/``，gitignored、可重生成）。"""


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha256(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _seed_digest(seeds: Sequence[int]) -> str:
    text = "".join(f"{int(seed)}\n" for seed in sorted(seeds))
    return _sha256_bytes(text.encode("utf-8"))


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


def _version_entry(loaded: LoadedVersion) -> dict[str, Any]:
    return {
        "ref": loaded.ref,
        "commit": loaded.commit,
        "heuristic_sha256": loaded.heuristic_sha256,
        "weights_sha256": loaded.weights_sha256,
        "weights_frozen": loaded.weights_frozen,
        "capability_gap_kinds": list(loaded.capability_gap_kinds),
    }


def _resolve_versions(
    refs: Sequence[str],
    *,
    repo_root: Path | None = None,
    versions_dir: Path | None = None,
) -> list[LoadedVersion]:
    root = Path(repo_root) if repo_root is not None else repository_root()
    target = Path(versions_dir) if versions_dir is not None else root / DEFAULT_VERSIONS_DIR
    return [load_version(ref, repo_root=root, versions_dir=target) for ref in refs]


# ---------------------------------------------------------------------------
# 考卷：参照局 + 旁路问答（同一张卷子不随版本换题）
# ---------------------------------------------------------------------------


def exam_points(seed: int) -> tuple[Point, ...]:
    """``seed`` 的参照对局全部决定点（与 :func:`ai_eval.director.reference_game` 同一口径）。"""
    return reference_game(int(seed)).points


def _exam_candidate_actions(query: Any) -> tuple[Any, ...]:
    """考卷候选池 = 引擎这一问的合法池（票 12）。

    强制转化窗口（``W4-fix-2`` 把转化候选从暴露面收回）里 ``legal_actions`` 为空、
    ``transform_actions`` 非空（与 ``RandomPlayer`` 的兜底同一口径）；两者都为空才是
    无候选，由调用方 fail-closed。
    """
    legal = tuple(query.legal_actions)
    if legal:
        return legal
    return tuple(getattr(query, "transform_actions", ()) or ())


def _update_point_digest(hasher: Any, point: Point, candidates: Sequence[str]) -> None:
    hasher.update(
        (
            _canonical_json(
                {
                    "seed": point.seed,
                    "seq": point.seq,
                    "seat": point.seat,
                    "kind": point.kind,
                    "role": point.role,
                    "side": point.side,
                    "candidates": list(candidates),
                    "chosen": point.chosen,
                    "action": point.chosen_action,
                }
            )
            + "\n"
        ).encode("utf-8")
    )


def _point_action(record: Mapping[str, Any], ref: str) -> Mapping[str, Any] | None:
    entry = record.get("versions", {}).get(ref)
    return entry if isinstance(entry, Mapping) else None


def _top_key(record: Mapping[str, Any], category: str, *, ref: str | None, candidate: str, baseline: str) -> tuple[Any, ...]:
    seed = int(record["seed"])
    seq = int(record["seq"])
    seat = int(record["seat"])
    if category == "regret":
        entry = _point_action(record, ref or candidate)
        assert entry is not None
        return (-float(entry["regret"]), seed, seq, seat)
    if category == "low_confidence":
        return (abs(float(record["best_q"]) - 0.5), seed, seq, seat)
    if category in ("q_diff", "differs"):
        candidate_entry = _point_action(record, candidate)
        baseline_entry = _point_action(record, baseline)
        if candidate_entry is None or baseline_entry is None:
            return (0.0, seed, seq, seat)
        q_diff = abs(float(candidate_entry["q"]) - float(baseline_entry["q"]))
        if category == "q_diff":
            return (-q_diff, seed, seq, seat)
        # differs：动作不同，按候选悔值（大 → 小）、|Q 差|（大 → 小）排
        return (
            -float(candidate_entry["regret"]),
            -q_diff,
            seed,
            seq,
            seat,
        )
    raise AiEvalSpecError(f"未知的反应点类别：{category!r}")


def _top_records(
    records: Sequence[Mapping[str, Any]],
    category: str,
    *,
    ref: str | None,
    candidate: str,
    baseline: str,
    limit: int = SEALED_TOP_N,
) -> list[Mapping[str, Any]]:
    if category == "differs":
        usable = [
            record
            for record in records
            if _point_action(record, candidate) is not None
            and _point_action(record, baseline) is not None
            and _point_action(record, candidate)["action"]
            != _point_action(record, baseline)["action"]
        ]
    elif category in ("q_diff", "differs"):
        usable = [
            record
            for record in records
            if _point_action(record, candidate) is not None
            and _point_action(record, baseline) is not None
        ]
    elif ref is not None:
        usable = [record for record in records if _point_action(record, ref) is not None]
    else:
        usable = list(records)
    usable.sort(key=lambda record: _top_key(record, category, ref=ref, candidate=candidate, baseline=baseline))
    return usable[:limit]


def _deal(seed: int, *, refs: tuple[str, str], root: Path, versions_dir: Path) -> dict[str, Any]:
    """一场考卷：参照局 + 两个参战版本旁路作答 + Q 读数（只读，不改参照局）。"""
    candidate_ref, baseline_ref = refs
    try:
        loaded = _resolve_versions(refs, repo_root=root, versions_dir=versions_dir)
        players = {
            version.ref: [
                version.player_class(ai_stream(int(seed), seat)) for seat in range(PLAYERS)
            ]
            for version in loaded
        }
    except Exception as error:  # noqa: BLE001 - 版本加载失败在父进程已拦；这里 fail-closed
        return {"seed": int(seed), "error": f"{type(error).__name__}: {error}"}

    role_stats: dict[str, dict[str, dict[str, Any]]] = {
        ref: {role: {"n": 0, "selected": 0.0, "regret": 0.0} for role in _ROLES}
        for ref in refs
    }
    errors: dict[str, list[str]] = {ref: [] for ref in refs}
    error_counts: dict[str, int] = {ref: 0 for ref in refs}
    off_sheet: dict[str, int] = {ref: 0 for ref in refs}
    ref_agree: dict[str, int] = {ref: 0 for ref in refs}
    points_by_role: dict[str, int] = {role: 0 for role in _ROLES}
    empty_legal_points = 0
    records: list[dict[str, Any]] = []
    digest = hashlib.sha256()

    def observer(query: Any, action: Any, point: Point) -> None:
        nonlocal empty_legal_points
        actions = _exam_candidate_actions(query)
        if not actions:
            raise AiEvalSpecError(
                f"seed={seed} seq={point.seq} seat={point.seat} 的询问没有候选"
                f"（legal_actions 与 transform_actions 都为空）"
            )
        candidate_texts = tuple(canonical_action(item) for item in actions)
        if not query.legal_actions:
            empty_legal_points += 1
        _update_point_digest(digest, point, candidate_texts)
        points_by_role[point.role] += 1
        qs = [q_value(query, item, model=Q_EVAL_V1) for item in actions]
        best_q = max(qs)
        record_versions: dict[str, dict[str, Any]] = {}
        for ref in refs:
            try:
                answer = players[ref][point.seat].respond(query)
            except Exception as error:  # noqa: BLE001 - 单版本 / 单点失败记下来，不静默当通过
                error_counts[ref] += 1
                if len(errors[ref]) < 5:
                    errors[ref].append(
                        f"seq={point.seq} seat={point.seat}: {type(error).__name__}: {error}"
                    )
                continue
            answer_text = canonical_action(answer)
            index = candidate_texts.index(answer_text) if answer_text in candidate_texts else None
            if answer_text == point.chosen_action:
                ref_agree[ref] += 1
            if index is None:
                off_sheet[ref] += 1
                selected_q = q_value(query, answer, model=Q_EVAL_V1)
            else:
                selected_q = qs[index]
            regret = best_q - selected_q
            bucket = role_stats[ref][point.role]
            bucket["n"] += 1
            bucket["selected"] += selected_q
            bucket["regret"] += regret
            record_versions[ref] = {
                "action": answer_text,
                "index": index,
                "q": selected_q,
                "regret": regret,
                "changed": answer_text != point.chosen_action,
            }
        records.append(
            {
                "seed": int(seed),
                "seq": int(point.seq),
                "seat": int(point.seat),
                "role": point.role,
                "side": point.side,
                "kind": point.kind,
                "n_candidates": len(candidate_texts),
                "best_q": best_q,
                "ref_q": (
                    qs[point.chosen]
                    if point.chosen is not None and 0 <= point.chosen < len(qs)
                    else q_value(query, action, model=Q_EVAL_V1)
                ),
                "versions": record_versions,
            }
        )

    try:
        game = reference_game(int(seed), observer=observer)
    except Exception as error:  # noqa: BLE001 - 单副失败记错误（不把“未测”写成通过）
        return {"seed": int(seed), "error": f"{type(error).__name__}: {error}"}

    top: dict[str, Any] = {
        "by_version": {
            ref: {
                "regret": _top_records(
                    records, "regret", ref=ref, candidate=candidate_ref, baseline=baseline_ref
                ),
                "low_confidence": _top_records(
                    records, "low_confidence", ref=ref, candidate=candidate_ref, baseline=baseline_ref
                ),
            }
            for ref in refs
        },
        "comparisons": {
            "q_diff": _top_records(
                records, "q_diff", ref=None, candidate=candidate_ref, baseline=baseline_ref
            ),
            "differs": _top_records(
                records, "differs", ref=None, candidate=candidate_ref, baseline=baseline_ref
            ),
        },
    }
    return {
        "seed": int(seed),
        "error": None,
        "landlord": int(game.landlord_seat),
        "sides": list(game.sides),
        "winners": [int(seat) for seat in game.winners],
        "points": len(records),
        "points_by_role": points_by_role,
        "role_stats": role_stats,
        "valid": {ref: error_counts[ref] == 0 for ref in refs},
        "errors": error_counts,
        "error_samples": {ref: list(errors[ref]) for ref in refs},
        "off_sheet": off_sheet,
        "ref_agree": ref_agree,
        "empty_legal_points": empty_legal_points,
        "exam_digest": digest.hexdigest(),
        "top": top,
    }


def _run_exam(
    seeds: Sequence[int],
    *,
    candidate_ref: str,
    baseline_ref: str,
    workers: int,
    repo_root: Path | None = None,
    versions_dir: Path | None = None,
    progress: Callable[[str, int, int], None] | None = None,
) -> list[dict[str, Any]]:
    root = Path(repo_root) if repo_root is not None else repository_root()
    target = Path(versions_dir) if versions_dir is not None else root / DEFAULT_VERSIONS_DIR
    refs = (candidate_ref, baseline_ref)
    # 先在父进程加载一次（坏 ref 立刻参数错误；fork 的 worker 继承缓存）。
    _resolve_versions(refs, repo_root=root, versions_dir=target)
    payloads = [(int(seed), refs, str(root), str(target)) for seed in seeds]
    total = len(payloads)
    if workers <= 1:
        results = []
        for index, payload in enumerate(payloads, start=1):
            seed, refs, root_text, target_text = payload
            results.append(
                _deal(
                    int(seed),
                    refs=refs,
                    root=Path(root_text),
                    versions_dir=Path(target_text),
                )
            )
            if progress is not None and (index % 25 == 0 or index == total):
                progress("exam", index, total)
        return results
    context = (
        multiprocessing.get_context("fork")
        if "fork" in multiprocessing.get_all_start_methods()
        else None
    )
    with ProcessPoolExecutor(max_workers=workers, mp_context=context) as pool:
        results = []
        for index, result in enumerate(pool.map(_deal_payload, payloads), start=1):
            results.append(result)
            if progress is not None and (index % 25 == 0 or index == total):
                progress("exam", index, total)
    return results


def _deal_payload(payload: tuple[int, tuple[str, str], str, str]) -> dict[str, Any]:
    seed, refs, root, target = payload
    return _deal(int(seed), refs=refs, root=Path(root), versions_dir=Path(target))


# ---------------------------------------------------------------------------
# 胜率护栏：换座配对（candidate 坐抽签席 0 / 三席 baseline）
# ---------------------------------------------------------------------------


def _guardrail_arm(
    payload: tuple[int, str, str, str, str, str],
) -> dict[str, Any]:
    seed, arm, candidate_ref, baseline_ref, root_text, target_text = payload
    root = Path(root_text)
    target = Path(target_text)
    try:
        deal = doudizhu_deal(int(seed))
        refs = (
            (candidate_ref, baseline_ref, baseline_ref)
            if arm == "candidate"
            else (baseline_ref, baseline_ref, baseline_ref)
        )
        loaded = {
            ref: load_version(ref, repo_root=root, versions_dir=target)
            for ref in sorted(set(refs))
        }
        classes = [loaded[ref].player_class for ref in refs]

        class _Factory:
            def __call__(self, spec: Any) -> list[Any]:
                return [
                    classes[seat](ai_stream(spec.seed, seat)) for seat in range(PLAYERS)
                ]

        result = run_one(doudizhu_spec(int(seed)), participants_factory=_Factory())
    except Exception as error:  # noqa: BLE001 - 单臂失败记 error（未测 ≠ 通过）
        return {
            "seed": int(seed),
            "arm": arm,
            "role": None,
            "won": None,
            "error": f"{type(error).__name__}: {error}",
        }
    role = "landlord" if deal.landlord_seat == 0 else "farmer"
    if not result.finished or result.error is not None or not result.seats:
        return {
            "seed": int(seed),
            "arm": arm,
            "role": role,
            "won": None,
            "error": result.error or "未完成的局",
        }
    seats = {int(item.seat): item for item in result.seats}
    return {
        "seed": int(seed),
        "arm": arm,
        "role": role,
        "won": bool(seats[0].won),
        "error": None,
    }


def _guardrail_arm_payload(
    payload: tuple[int, str, str, str, str, str],
) -> dict[str, Any]:
    return _guardrail_arm(payload)


def _run_guardrail(
    seeds: Sequence[int],
    *,
    candidate_ref: str,
    baseline_ref: str,
    workers: int,
    repo_root: Path | None = None,
    versions_dir: Path | None = None,
    progress: Callable[[str, int, int], None] | None = None,
) -> list[dict[str, Any]]:
    root = Path(repo_root) if repo_root is not None else repository_root()
    target = Path(versions_dir) if versions_dir is not None else root / DEFAULT_VERSIONS_DIR
    _resolve_versions((candidate_ref, baseline_ref), repo_root=root, versions_dir=target)
    payloads: list[tuple[int, str, str, str, str, str]] = []
    for seed in seeds:
        payloads.append(
            (int(seed), "candidate", candidate_ref, baseline_ref, str(root), str(target))
        )
        payloads.append(
            (int(seed), "baseline", candidate_ref, baseline_ref, str(root), str(target))
        )
    total = len(payloads)
    if workers <= 1:
        results = []
        for index, payload in enumerate(payloads, start=1):
            results.append(_guardrail_arm(payload))
            if progress is not None and (index % 50 == 0 or index == total):
                progress("guardrail", index, total)
    else:
        context = (
            multiprocessing.get_context("fork")
            if "fork" in multiprocessing.get_all_start_methods()
            else None
        )
        with ProcessPoolExecutor(max_workers=workers, mp_context=context) as pool:
            results = []
            for index, result in enumerate(pool.map(_guardrail_arm_payload, payloads), start=1):
                results.append(result)
                if progress is not None and (index % 50 == 0 or index == total):
                    progress("guardrail", index, total)
    # 配对：逐副一行（candidate / baseline 两臂都齐才进配对；失败臂留在 errors）
    by_seed: dict[int, dict[str, Any]] = {}
    for result in results:
        slot = by_seed.setdefault(int(result["seed"]), {"seed": int(result["seed"])})
        slot[result["arm"]] = result
    rows: list[dict[str, Any]] = []
    for seed in sorted(int(item) for item in seeds):
        slot = by_seed.get(seed, {"seed": seed})
        candidate = slot.get("candidate")
        baseline = slot.get("baseline")
        role = None
        for arm in (candidate, baseline):
            if isinstance(arm, Mapping) and arm.get("role"):
                role = arm.get("role")
                break
        rows.append(
            {
                "seed": seed,
                "role": role,
                "candidate_won": None if candidate is None else candidate.get("won"),
                "baseline_won": None if baseline is None else baseline.get("won"),
                "candidate_error": None if candidate is None else candidate.get("error"),
                "baseline_error": None if baseline is None else baseline.get("error"),
            }
        )
    return rows


def run_guardrail(
    seeds: Sequence[int],
    *,
    candidate_ref: str,
    baseline_ref: str,
    workers: int = 1,
    repo_root: Path | None = None,
    versions_dir: Path | None = None,
    progress: Callable[[str, int, int], None] | None = None,
) -> list[dict[str, Any]]:
    """跑一整批换座配对完整对局，返回逐副配对行。"""
    if isinstance(workers, bool) or not isinstance(workers, int) or not 1 <= workers <= _MAX_WORKERS:
        raise AiEvalSpecError(f"workers 必须在 1..{_MAX_WORKERS} 内，得到 {workers!r}")
    return _run_guardrail(
        seeds,
        candidate_ref=candidate_ref,
        baseline_ref=baseline_ref,
        workers=workers,
        repo_root=repo_root,
        versions_dir=versions_dir,
        progress=progress,
    )


def _guardrail_summary(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """逐副配对行 → 胜率 / 配对差 / CI（整体 + 按抽签席角色）。"""
    paired = [
        row
        for row in rows
        if row.get("candidate_won") is not None and row.get("baseline_won") is not None
    ]

    def _entry(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        if not items:
            return {
                "deals": 0,
                "candidate_wins": 0,
                "baseline_wins": 0,
                "win_rate_candidate": None,
                "win_rate_baseline": None,
                "diff": None,
                "ci95": None,
            }
        differences = [
            float(int(bool(row["candidate_won"])) - int(bool(row["baseline_won"])))
            for row in items
        ]
        candidate_wins = sum(1 for row in items if row["candidate_won"])
        baseline_wins = sum(1 for row in items if row["baseline_won"])
        low, high = bootstrap_mean_ci(
            differences, resamples=BOOTSTRAP_RESAMPLES, seed=BOOTSTRAP_SEED
        )
        return {
            "deals": len(items),
            "candidate_wins": candidate_wins,
            "baseline_wins": baseline_wins,
            "win_rate_candidate": round(candidate_wins / len(items), 4),
            "win_rate_baseline": round(baseline_wins / len(items), 4),
            "diff": round(sum(differences) / len(differences), 4),
            "ci95": [round(low, 4), round(high, 4)],
        }

    by_role = {
        role: _entry([row for row in paired if row.get("role") == role]) for role in _ROLES
    }
    return {
        "deals": len(paired),
        "candidate_wins": _entry(paired)["candidate_wins"],
        "baseline_wins": _entry(paired)["baseline_wins"],
        "win_rate_candidate": _entry(paired)["win_rate_candidate"],
        "win_rate_baseline": _entry(paired)["win_rate_baseline"],
        "diff": _entry(paired)["diff"],
        "ci95": _entry(paired)["ci95"],
        "by_role": by_role,
    }


# ---------------------------------------------------------------------------
# 质量读数：校准 / 金标 / canary（读已有报告；不重跑、不进 sealed）
# ---------------------------------------------------------------------------


def _quality_calibration(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    calibration = payload.get("calibration", {})
    dev = calibration.get("dev", {}) if isinstance(calibration, Mapping) else {}
    slices: dict[str, Any] = {}
    for name in ("overall", "landlord", "farmer"):
        entry = dev.get(name, {}) if isinstance(dev, Mapping) else {}
        slices[name] = {
            key: entry.get(key)
            for key in ("n", "log_loss", "base_log_loss", "brier", "base_brier", "ece")
        }
    return {
        "source": str(path),
        "sha256": _file_sha256(path),
        "version": payload.get("version"),
        "status": payload.get("status"),
        "weights_source_sha256": payload.get("weights_source_sha256"),
        "slices": slices,
    }


def _quality_gold(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    agreement = payload.get("agreement", {})
    calibration = payload.get("calibration", {})
    return {
        "source": str(path),
        "sha256": _file_sha256(path),
        "batch": payload.get("batch"),
        "q_model": payload.get("q_model"),
        "partial": payload.get("partial"),
        "counts": payload.get("counts"),
        "agreement": {
            "top1": agreement.get("top1"),
            "top1_distinct": agreement.get("top1_distinct"),
            "pairwise": agreement.get("pairwise"),
            "mae": agreement.get("mae"),
            "gap": agreement.get("gap"),
        },
        "calibration": {
            key: calibration.get(key)
            for key in ("branches", "log_loss", "brier", "constant_log_loss", "constant_brier", "base_rate")
        },
    }


def _quality_canary(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return {
        "source": str(path),
        "sha256": _file_sha256(path),
        "batch": payload.get("batch"),
        "q_model": payload.get("q_model"),
        "partial": payload.get("partial"),
        "counts": payload.get("counts"),
        "readings": payload.get("readings"),
        "errors": len(payload.get("errors", [])),
    }


def collect_quality(
    *,
    calibration: Path | None = None,
    gold: Path | None = None,
    canary: Path | None = None,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """读三件质量读数（默认 ``runs/ai-q-eval/``）；缺文件 fail-closed。"""
    root = Path(repo_root) if repo_root is not None else repository_root()
    paths = {
        "calibration": Path(calibration)
        if calibration is not None
        else root / _QUALITY_FILES["calibration"],
        "gold": Path(gold) if gold is not None else root / _QUALITY_FILES["gold"],
        "canary": Path(canary) if canary is not None else root / _QUALITY_FILES["canary"],
    }
    missing = [str(path) for path in paths.values() if not path.exists()]
    if missing:
        raise AiEvalSpecError(f"质量读数报告不存在（先跑票 04 / 05 / canary）：{missing}")
    return {
        "calibration": _quality_calibration(paths["calibration"]),
        "gold": _quality_gold(paths["gold"]),
        "canary": _quality_canary(paths["canary"]),
    }


# ---------------------------------------------------------------------------
# 样本文件（header + deal / win / reaction 行 + end）
# ---------------------------------------------------------------------------


def _write_line(handle: Any, payload: Mapping[str, Any]) -> None:
    handle.write(_canonical_json(payload))
    handle.write("\n")


def _write_samples(
    path: Path,
    header: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    counts: Mapping[str, Any],
) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as handle:
                _write_line(handle, header)
                for row in rows:
                    _write_line(handle, row)
                _write_line(handle, {"t": "end", **dict(counts)})


def load_sealed(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """读 sealed 样本 → ``(header, rows)``；结构 / 计数坏 ⇒ fail-closed。"""
    header: dict[str, Any] | None = None
    rows: list[dict[str, Any]] = []
    end: dict[str, Any] | None = None
    with gzip.open(Path(path), "rt", encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            row = json.loads(line)
            kind = row.get("t")
            if kind == "header":
                if header is not None or number != 1:
                    raise AiEvalSpecError(f"sealed 样本第 {number} 行的 header 位置不对")
                header = row
            elif kind in ("deal", "win", "reaction"):
                rows.append(row)
            elif kind == "end":
                if end is not None:
                    raise AiEvalSpecError(f"sealed 样本第 {number} 行出现了第二个 end 行")
                end = row
            else:
                raise AiEvalSpecError(f"sealed 样本第 {number} 行的类型不认识：{kind!r}")
    if header is None or end is None:
        raise AiEvalSpecError("sealed 样本缺 header / end 行")
    if header.get("schema") != SEALED_SCHEMA:
        raise AiEvalSpecError(f"sealed 样本的 schema 不对：{header.get('schema')!r}")
    counted = sum(1 for row in rows if row.get("t") == "deal")
    if int(end.get("deals", -1)) != counted:
        raise AiEvalSpecError(
            f"sealed 样本的 end 行副数（{end.get('deals')}）≠ deal 行数（{counted}）"
        )
    return header, rows


# ---------------------------------------------------------------------------
# 报告：Q 读数 / 胜率 / 反应点 / 阈值
# ---------------------------------------------------------------------------


def _deal_mean(deal: Mapping[str, Any], ref: str, role: str | None, field: str) -> tuple[float, int]:
    stats = deal["role_stats"][ref]
    if role is None:
        total = 0.0
        n = 0
        for name in _ROLES:
            bunch = stats[name]
            total += float(bunch[field])
            n += int(bunch["n"])
    else:
        bunch = stats[role]
        total = float(bunch[field])
        n = int(bunch["n"])
    return (total / n, n) if n else (0.0, 0)


def _q_report(deals: Sequence[Mapping[str, Any]], *, candidate: str, baseline: str) -> dict[str, Any]:
    refs = [candidate, baseline]
    by_version: dict[str, Any] = {}
    for ref in refs:
        version_entry: dict[str, Any] = {}
        for role in (None, "landlord", "farmer"):
            label = role or "overall"
            means_selected: list[float] = []
            means_regret: list[float] = []
            total_selected = 0.0
            total_regret = 0.0
            total_n = 0
            for deal in deals:
                if not (
                    deal.get("valid", {}).get(candidate)
                    and deal.get("valid", {}).get(baseline)
                ):
                    continue
                mean_selected, n = _deal_mean(deal, ref, role, "selected")
                if not n:
                    continue
                mean_regret, _ = _deal_mean(deal, ref, role, "regret")
                means_selected.append(mean_selected)
                means_regret.append(mean_regret)
                total_selected += float(mean_selected) * n
                total_regret += float(mean_regret) * n
                total_n += n
            version_entry[label] = {
                "deals": len(means_selected),
                "points": total_n,
                "selected_q_mean": round(sum(means_selected) / len(means_selected), 6)
                if means_selected
                else None,
                "selected_q_point_mean": round(total_selected / total_n, 6) if total_n else None,
                "regret_mean": round(sum(means_regret) / len(means_regret), 6)
                if means_regret
                else None,
                "regret_point_mean": round(total_regret / total_n, 6) if total_n else None,
            }
        by_version[ref] = version_entry

    def _comparison(role: str | None) -> dict[str, Any]:
        selected_diff: list[float] = []
        regret_diff: list[float] = []
        cand_selected: list[float] = []
        base_selected: list[float] = []
        cand_regret: list[float] = []
        base_regret: list[float] = []
        for deal in deals:
            if not (
                deal.get("valid", {}).get(candidate)
                and deal.get("valid", {}).get(baseline)
            ):
                continue
            cs, n_c = _deal_mean(deal, candidate, role, "selected")
            bs, n_b = _deal_mean(deal, baseline, role, "selected")
            cr, _ = _deal_mean(deal, candidate, role, "regret")
            br, _ = _deal_mean(deal, baseline, role, "regret")
            if not n_c or not n_b:
                continue
            cand_selected.append(cs)
            base_selected.append(bs)
            cand_regret.append(cr)
            base_regret.append(br)
            selected_diff.append(cs - bs)
            regret_diff.append(cr - br)

        def _stat(candidate_values: list[float], baseline_values: list[float], diffs: list[float]) -> dict[str, Any]:
            if not diffs:
                return {
                    "deals": 0,
                    "mean_candidate": None,
                    "mean_baseline": None,
                    "diff": None,
                    "ci95": None,
                    "ci_lower": None,
                    "ci_upper": None,
                }
            low, high = bootstrap_mean_ci(diffs, resamples=BOOTSTRAP_RESAMPLES, seed=BOOTSTRAP_SEED)
            return {
                "deals": len(diffs),
                "mean_candidate": round(sum(candidate_values) / len(candidate_values), 6),
                "mean_baseline": round(sum(baseline_values) / len(baseline_values), 6),
                "diff": round(sum(diffs) / len(diffs), 6),
                "ci95": [round(low, 6), round(high, 6)],
                "ci_lower": round(low, 6),
                "ci_upper": round(high, 6),
            }

        return {
            "selected_q": _stat(cand_selected, base_selected, selected_diff),
            "regret": _stat(cand_regret, base_regret, regret_diff),
        }

    comparison = {
        role or "overall": _comparison(role) for role in (None, "landlord", "farmer")
    }
    return {
        "candidate": candidate,
        "baseline": baseline,
        "bootstrap": {
            "resamples": BOOTSTRAP_RESAMPLES,
            "seed": BOOTSTRAP_SEED,
            "unit": "deal",
            "note": "每副取该副全部考试点的均值，再对副做配对 bootstrap（同一副内的决策不独立）",
        },
        "by_version": by_version,
        "comparison": comparison,
    }


def _win_report(rows: Sequence[Mapping[str, Any]], *, candidate: str, baseline: str, delta: float) -> dict[str, Any]:
    summary = _guardrail_summary(rows)
    errors = [
        {
            "seed": row["seed"],
            "candidate_error": row.get("candidate_error"),
            "baseline_error": row.get("baseline_error"),
        }
        for row in rows
        if row.get("candidate_error") or row.get("baseline_error")
    ]
    overall = {
        "deals": summary["deals"],
        "candidate_wins": summary["candidate_wins"],
        "baseline_wins": summary["baseline_wins"],
        "win_rate_candidate": summary["win_rate_candidate"],
        "win_rate_baseline": summary["win_rate_baseline"],
        "diff": summary["diff"],
        "ci95": summary["ci95"],
        "delta": delta,
        "non_inferior": None
        if summary["ci95"] is None
        else bool(summary["ci95"][0] >= -float(delta)),
    }
    by_role = {}
    for role, entry in summary["by_role"].items():
        by_role[role] = {
            **entry,
            "delta": delta,
            "non_inferior": None
            if entry["ci95"] is None
            else bool(entry["ci95"][0] >= -float(delta)),
        }
    return {
        "candidate": candidate,
        "baseline": baseline,
        "design": "换座配对：A 局 candidate 坐抽签席 0、其余两席 baseline；B 局三席全 baseline；逐副配对",
        "overall": overall,
        "by_role": by_role,
        "errors": errors,
        "error_count": len(errors),
    }


def _reactions_from_rows(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        if row.get("t") != "reaction":
            continue
        grouped.setdefault((str(row["category"]), str(row["version"])), []).append(dict(row))
    for entries in grouped.values():
        entries.sort(key=lambda entry: int(entry.get("rank", 0)))
    return {
        "top_n": SEALED_TOP_N,
        "groups": {
            f"{category}::{version}": entries
            for (category, version), entries in sorted(grouped.items())
        },
    }


def _reaction_rows(
    *,
    top: Mapping[str, Any],
    candidate: str,
    baseline: str,
) -> list[dict[str, Any]]:
    """worker 的本地 top → 最终 top-N 行（种子序 + 类别排序，确定）。"""
    rows: list[dict[str, Any]] = []

    def emit(
        records: Sequence[Mapping[str, Any]],
        category: str,
        version: str,
        ref: str | None,
    ) -> None:
        chosen = _top_records(
            records, category, ref=ref, candidate=candidate, baseline=baseline
        )
        for rank, record in enumerate(chosen, start=1):
            candidate_entry = _point_action(record, candidate)
            baseline_entry = _point_action(record, baseline)
            if candidate_entry is None or baseline_entry is None:
                continue
            q_diff = float(candidate_entry["q"]) - float(baseline_entry["q"])
            rows.append(
                {
                    "t": "reaction",
                    "category": category,
                    "version": version,
                    "rank": rank,
                    "seed": int(record["seed"]),
                    "seq": int(record["seq"]),
                    "seat": int(record["seat"]),
                    "role": record["role"],
                    "side": record["side"],
                    "kind": record["kind"],
                    "n_candidates": int(record["n_candidates"]),
                    "best_q": float(record["best_q"]),
                    "q_diff": q_diff,
                    "differs": candidate_entry["action"] != baseline_entry["action"],
                    "candidate": {
                        "action": json.loads(candidate_entry["action"]),
                        "q": float(candidate_entry["q"]),
                        "regret": float(candidate_entry["regret"]),
                        "index": candidate_entry["index"],
                    },
                    "baseline": {
                        "action": json.loads(baseline_entry["action"]),
                        "q": float(baseline_entry["q"]),
                        "regret": float(baseline_entry["regret"]),
                        "index": baseline_entry["index"],
                    },
                }
            )

    for version in (candidate, baseline):
        ref = version
        for category in ("regret", "low_confidence"):
            records = [
                record
                for deal_top in top.get("by_version", {}).get(version, {}).get(category, [])
                for record in [deal_top]
            ]
            emit(records, category, version, ref)
    for category in ("q_diff", "differs"):
        records = list(top.get("comparisons", {}).get(category, []))
        emit(records, category, "comparison", None)
    return rows


def _top_union(
    results: Sequence[Mapping[str, Any]],
    *,
    candidate: str,
    baseline: str,
) -> dict[str, Any]:
    """把各副的本地 top 合并成全局 top（每个列表只留最高 N）。"""
    union: dict[str, Any] = {
        "by_version": {ref: {"regret": [], "low_confidence": []} for ref in (candidate, baseline)},
        "comparisons": {"q_diff": [], "differs": []},
    }
    for result in results:
        if result.get("error"):
            continue
        top = result.get("top", {})
        for ref in (candidate, baseline):
            for category in ("regret", "low_confidence"):
                union["by_version"][ref][category].extend(
                    top.get("by_version", {}).get(ref, {}).get(category, [])
                )
        for category in ("q_diff", "differs"):
            union["comparisons"][category].extend(
                top.get("comparisons", {}).get(category, [])
            )
    for ref in (candidate, baseline):
        for category in ("regret", "low_confidence"):
            union["by_version"][ref][category] = _top_records(
                union["by_version"][ref][category],
                category,
                ref=ref,
                candidate=candidate,
                baseline=baseline,
            )
    for category in ("q_diff", "differs"):
        union["comparisons"][category] = _top_records(
            union["comparisons"][category],
            category,
            ref=None,
            candidate=candidate,
            baseline=baseline,
        )
    return union


def _deal_row(result: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "t": "deal",
        "seed": int(result["seed"]),
        "landlord": int(result["landlord"]),
        "sides": list(result["sides"]),
        "winners": list(result["winners"]),
        "points": int(result["points"]),
        "points_by_role": dict(result["points_by_role"]),
        "role_stats": result["role_stats"],
        "valid": dict(result["valid"]),
        "errors": dict(result["errors"]),
        "error_samples": result["error_samples"],
        "off_sheet": dict(result["off_sheet"]),
        "ref_agree": dict(result["ref_agree"]),
        "empty_legal_points": int(result.get("empty_legal_points", 0)),
        "exam_digest": result["exam_digest"],
    }


def _error_row(result: Mapping[str, Any]) -> dict[str, Any]:
    return {"t": "deal", "seed": int(result["seed"]), "error": result["error"]}


def build_report(
    header: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    cost: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """样本 header + 行 → sealed 报告（Q 读数 / 胜率 / 质量三件 / 阈值 / 反应点）。"""
    from . import qthresholds

    deals = [row for row in rows if row.get("t") == "deal" and not row.get("error")]
    error_deals = [row for row in rows if row.get("t") == "deal" and row.get("error")]
    win_rows = [row for row in rows if row.get("t") == "win"]
    reaction_rows = [row for row in rows if row.get("t") == "reaction"]
    candidate = str(header["candidate"])
    baseline = str(header["baseline"])
    q_readout = _q_report(deals, candidate=candidate, baseline=baseline)
    winrate = _win_report(
        win_rows,
        candidate=candidate,
        baseline=baseline,
        delta=float(header["thresholds"]["winrate"]["delta"]),
    )
    quality = dict(header.get("quality", {}))
    verdict = qthresholds.evaluate(
        quality=quality,
        q_readout=q_readout,
        winrate=winrate,
        exam_errors=int(header.get("exam", {}).get("errors", len(error_deals))),
        winrate_errors=winrate["error_count"],
        total_deals=int(header.get("batch", {}).get("deals", len(deals))),
        scored_deals=len(deals),
    )
    return {
        "schema": SEALED_REPORT_SCHEMA,
        "tier": "qsealed",
        "batch": dict(header.get("batch", {})),
        "profile": header.get("profile"),
        "mode": header.get("mode"),
        "players": header.get("players"),
        "deck_profile": header.get("deck_profile"),
        "q_model": dict(header.get("q_model", {})),
        "reference": dict(header.get("reference", {})),
        "versions": list(header.get("versions", [])),
        "candidate": candidate,
        "baseline": baseline,
        "exam": dict(header.get("exam", {})),
        "thresholds": dict(header.get("thresholds", {})),
        "quality": quality,
        "q_readout": q_readout,
        "winrate": winrate,
        "reactions": _reactions_from_rows(reaction_rows),
        "counts": {
            "deals": len(deals),
            "error_deals": len(error_deals),
            "error_deal_samples": error_deals[:5],
            "points": sum(int(deal["points"]) for deal in deals),
            "empty_legal_points": sum(int(deal.get("empty_legal_points", 0)) for deal in deals),
            "win_pairs": len(win_rows),
        },
        "verdict": verdict,
        "cost": dict(cost) if cost is not None else None,
        "errors": error_deals[:20],
    }


def _fmt(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "过" if value else "未过"
    if isinstance(value, (int, float)):
        return f"{value:.4f}" if isinstance(value, float) else str(value)
    return str(value)


def _fmt_ci(ci: Any) -> str:
    if not ci:
        return "—"
    return f"[{_fmt(float(ci[0]))}, {_fmt(float(ci[1]))}]"


def render_summary_md(report: Mapping[str, Any]) -> str:
    """sealed 读数的人读稿（JSON 全量；这里只列要判的东西）。"""
    batch = report.get("batch", {})
    exam = report.get("exam", {})
    counts = report.get("counts", {})
    q = report.get("q_readout", {})
    comparison = q.get("comparison", {})
    win = report.get("winrate", {})
    quality = report.get("quality", {})
    verdict = report.get("verdict", {})
    lines = [
        f"# sealed 考卷读数（{batch.get('name')}；ai-qeval 票 06）",
        "",
        f"- 批次：`{batch.get('name')}`（{batch.get('deals')} 副；种子 sha `{str(batch.get('sha256'))[:12]}…`）",
        f"- 考卷：{exam.get('points')} 个考试点；考卷 sha `{str(exam.get('sha256'))[:12]}…`；"
        f"错误副 {counts.get('error_deals')}；参战 `{report.get('candidate')}` vs `{report.get('baseline')}`",
        f"- Q 尺子：`{report.get('q_model', {}).get('name')}`（{report.get('q_model', {}).get('status')}）",
        f"- 总判定：{'全过' if verdict.get('all_passed') else '未过 / 有未测项'}",
        "",
        "## 判据（阈值开卷前写死，见报告 JSON 的 `thresholds`）",
        "",
        "| 项 | 判定 |",
        "|---|---|",
        f"| 校准（dev 留出） | {_fmt(verdict.get('calibration'))} |",
        f"| 金标（gold 一致性） | {_fmt(verdict.get('gold'))} |",
        f"| canary（方向） | {_fmt(verdict.get('canary'))} |",
        f"| 所选 Q（候选 − 基线 CI 下界 > 0） | {_fmt(verdict.get('q_selected'))} |",
        f"| 悔值（候选 − 基线 CI 上界 < 0） | {_fmt(verdict.get('q_regret'))} |",
        f"| 胜率护栏（CI 下界 ≥ −δ） | {_fmt(verdict.get('winrate_guardrail'))} |",
        f"| errors 为零 | {_fmt(verdict.get('errors_zero'))} |",
        "",
        "## Q 读数（每副均值 → 配对 bootstrap；候选 − 基线）",
        "",
        "| 组 | 所选 Q 差 | 95% CI | 悔值差 | 95% CI | 副 |",
        "|---|---|---|---|---|---|",
    ]
    for group in ("overall", "landlord", "farmer"):
        entry = comparison.get(group, {})
        selected = entry.get("selected_q", {})
        regret = entry.get("regret", {})
        lines.append(
            f"| {group} | {_fmt(selected.get('diff'))} | {_fmt_ci(selected.get('ci95'))} | "
            f"{_fmt(regret.get('diff'))} | {_fmt_ci(regret.get('ci95'))} | {selected.get('deals')} |"
        )
    lines.extend(
        [
            "",
            "## 胜率护栏（换座配对：抽签席 0）",
            "",
            f"- 配对 {win.get('overall', {}).get('deals')} 副；候选胜率 "
            f"{_fmt(win.get('overall', {}).get('win_rate_candidate'))} / 基线 "
            f"{_fmt(win.get('overall', {}).get('win_rate_baseline'))}；差 "
            f"{_fmt(win.get('overall', {}).get('diff'))}，CI {_fmt_ci(win.get('overall', {}).get('ci95'))}；"
            f"δ = {_fmt(win.get('overall', {}).get('delta'))}",
            "",
            "| 角色 | 副 | 候选胜率 | 基线胜率 | 差 | 95% CI | 非劣 |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for role in ("landlord", "farmer"):
        entry = win.get("by_role", {}).get(role, {})
        lines.append(
            f"| {role} | {entry.get('deals')} | {_fmt(entry.get('win_rate_candidate'))} | "
            f"{_fmt(entry.get('win_rate_baseline'))} | {_fmt(entry.get('diff'))} | "
            f"{_fmt_ci(entry.get('ci95'))} | {_fmt(entry.get('non_inferior'))} |"
        )
    lines.extend(
        [
            "",
            "## 质量三件（pilot / 留出读数，非 sealed 调参）",
            "",
            "| 项 | 值 | 判定 |",
            "|---|---|---|",
        ]
    )
    cal = quality.get("calibration", {}).get("slices", {}).get("overall", {})
    lines.append(
        f"| 校准 overall | logloss {_fmt(cal.get('log_loss'))}（恒先验 {_fmt(cal.get('base_log_loss'))}）、"
        f"Brier {_fmt(cal.get('brier'))}（{_fmt(cal.get('base_brier'))}）、ECE {_fmt(cal.get('ece'))} | "
        f"{_fmt(verdict.get('calibration'))} |"
    )
    gold = quality.get("gold", {})
    agree = gold.get("agreement", {})
    gold_cal = gold.get("calibration", {})
    lines.append(
        f"| 金标一致 | top1（分得开）{agree.get('top1_distinct', {}).get('agree')}/"
        f"{agree.get('top1_distinct', {}).get('total')}、方向 "
        f"{agree.get('pairwise', {}).get('concordant')}/"
        f"{int(agree.get('pairwise', {}).get('concordant', 0)) + int(agree.get('pairwise', {}).get('discordant', 0))}"
        f"、MAE {_fmt(agree.get('mae', {}).get('mean'))}、分支 logloss {_fmt(gold_cal.get('log_loss'))} | "
        f"{_fmt(verdict.get('gold'))} |"
    )
    canary = quality.get("canary", {}).get("readings", {})
    rand = canary.get("heuristic_vs_random", {}).get("overall", {})
    decline = canary.get("heuristic_vs_decline", {}).get("overall", {})
    lines.append(
        f"| canary | 现行 − 随机 {_fmt(rand.get('mean_diff'))}（CI {_fmt_ci(rand.get('ci95'))}）；"
        f"现行 − 合法放弃 {_fmt(decline.get('mean_diff'))}（CI {_fmt_ci(decline.get('ci95'))}） | "
        f"{_fmt(verdict.get('canary'))} |"
    )
    lines.extend(
        [
            "",
            "## 反应点（top-N；详见 JSON 的 `reactions`，票 08 生成观战局用）",
            "",
        ]
    )
    groups = report.get("reactions", {}).get("groups", {})
    for key in sorted(groups):
        entries = groups[key]
        lines.append(f"- `{key}`：{len(entries)} 条")
    lines.extend(
        [
            "",
            "> 说明：sealed 批一次用后退役；本报告不用于调参、不改变决策 / 记录流。",
        ]
    )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# 一条龙
# ---------------------------------------------------------------------------


def _thresholds_payload() -> dict[str, Any]:
    from . import qthresholds

    return {
        "source": "tools/ai_eval/qthresholds.py",
        "sha256": qthresholds.thresholds_digest(),
        "winrate": {"delta": qthresholds.WINRATE_DELTA},
        "values": qthresholds.THRESHOLDS,
    }


def _used_marker(repo_root: Path | None = None) -> Path:
    root = Path(repo_root) if repo_root is not None else repository_root()
    return root / _USED_MARKER


def _assert_batch_unused(marker: Path) -> None:
    if marker.exists():
        raise AiEvalSpecError(
            f"{SEALED_BATCH} 已用后退役（标记 {marker} 存在）；否决 / 想改 ⇒ 下一轮换新 sealed 批，"
            "不得重考同一批（spec §2.6）"
        )


def run_exam(
    seeds: Sequence[int],
    *,
    candidate_ref: str,
    baseline_ref: str,
    workers: int = 1,
    repo_root: Path | None = None,
    versions_dir: Path | None = None,
    quality: Mapping[str, Any] | None = None,
    thresholds: Mapping[str, Any] | None = None,
    batch_name: str = SEALED_BATCH,
    batch_deals: int | None = None,
    batch_sha256: str | None = None,
    partial: bool = False,
    progress: Callable[[str, int, int], None] | None = None,
) -> dict[str, Any]:
    """**库级**考卷（测试 / 复用）：不检查一次性标记、不写 runs 标记。

    生产入口 :func:`run_qsealed` 才做批名 / 一次性 / 默认路径的检查。
    """
    if isinstance(workers, bool) or not isinstance(workers, int) or not 1 <= workers <= _MAX_WORKERS:
        raise AiEvalSpecError(f"workers 必须在 1..{_MAX_WORKERS} 内，得到 {workers!r}")
    root = Path(repo_root) if repo_root is not None else repository_root()
    target = Path(versions_dir) if versions_dir is not None else root / DEFAULT_VERSIONS_DIR
    if isinstance(seeds, (str, bytes)) or not seeds:
        raise AiEvalSpecError("seeds 必须是非空种子序列")
    seed_list = [int(seed) for seed in seeds]
    loaded = _resolve_versions((candidate_ref, baseline_ref), repo_root=root, versions_dir=target)
    reference = reference_facts(root)
    started = time.perf_counter()
    results = _run_exam(
        seed_list,
        candidate_ref=candidate_ref,
        baseline_ref=baseline_ref,
        workers=workers,
        repo_root=root,
        versions_dir=target,
        progress=progress,
    )
    exam_elapsed = time.perf_counter() - started
    win_started = time.perf_counter()
    win_rows = _run_guardrail(
        seed_list,
        candidate_ref=candidate_ref,
        baseline_ref=baseline_ref,
        workers=workers,
        repo_root=root,
        versions_dir=target,
        progress=progress,
    )
    win_elapsed = time.perf_counter() - win_started
    top = _top_union(results, candidate=candidate_ref, baseline=baseline_ref)
    rows: list[dict[str, Any]] = []
    for result in results:
        if result.get("error"):
            rows.append(_error_row(result))
        else:
            rows.append(_deal_row(result))
    for row in win_rows:
        rows.append(
            {
                "t": "win",
                "seed": int(row["seed"]),
                "role": row.get("role"),
                "candidate_won": row.get("candidate_won"),
                "baseline_won": row.get("baseline_won"),
                "candidate_error": row.get("candidate_error"),
                "baseline_error": row.get("baseline_error"),
            }
        )
    rows.extend(_reaction_rows(top=top, candidate=candidate_ref, baseline=baseline_ref))
    points = sum(int(result.get("points", 0)) for result in results if not result.get("error"))
    exam_digest = hashlib.sha256(
        "".join(
            f"{int(result['seed'])}:{result.get('exam_digest', '')}\n"
            for result in sorted(results, key=lambda item: int(item["seed"]))
            if not result.get("error")
        ).encode("utf-8")
    ).hexdigest()
    exam_errors = sum(1 for result in results if result.get("error"))
    header = {
        "t": "header",
        "schema": SEALED_SCHEMA,
        "batch": {
            "name": batch_name,
            "deals": int(batch_deals) if batch_deals is not None else len(seed_list),
            "sha256": batch_sha256,
            "seed_sha256": _seed_digest(seed_list),
        },
        "deals": len(seed_list),
        "partial": bool(partial),
        "players": PLAYERS,
        "mode": "pve",
        "profile": "doudizhu",
        "deck_profile": DECK_PROFILE,
        "candidate": candidate_ref,
        "baseline": baseline_ref,
        "versions": [_version_entry(version) for version in loaded],
        "q_model": {
            "name": Q_EVAL_V1.name,
            "status": Q_EVAL_V1_META["status"],
            "meta": dict(Q_EVAL_V1_META),
            "weights_sha256": reference.get("q_weights_sha256"),
        },
        "reference": reference,
        "exam": {"deals": len(seed_list), "points": points, "sha256": exam_digest, "errors": exam_errors},
        "thresholds": dict(thresholds) if thresholds is not None else _thresholds_payload(),
        "quality": dict(quality) if quality is not None else {},
        "bootstrap": {"resamples": BOOTSTRAP_RESAMPLES, "seed": BOOTSTRAP_SEED, "unit": "deal"},
        "top_n": SEALED_TOP_N,
    }
    counts = {
        "deals": sum(1 for row in rows if row.get("t") == "deal"),
        "win": len(win_rows),
        "reaction": sum(1 for row in rows if row.get("t") == "reaction"),
        "errors": exam_errors,
    }
    cost = {
        "exam_s": round(exam_elapsed, 1),
        "guardrail_s": round(win_elapsed, 1),
        "total_s": round(exam_elapsed + win_elapsed, 1),
        "workers": workers,
        "deals": len(seed_list),
        "points": points,
    }
    report = build_report(header, rows, cost=cost)
    return {
        "header": header,
        "rows": rows,
        "counts": counts,
        "report": report,
        "cost": cost,
        "seeds": seed_list,
    }


def run_qsealed(
    *,
    batch: str = SEALED_BATCH,
    candidate_ref: str = "HEAD",
    baseline_ref: str = "ai-v14",
    out: Path | None = None,
    report_path: Path | None = None,
    summary: Path | None = None,
    workers: int = 1,
    quality_paths: Mapping[str, Path] | None = None,
    repo_root: Path | None = None,
    versions_dir: Path | None = None,
    progress: Callable[[str, int, int], None] | None = None,
    used_marker: Path | None = None,
) -> dict[str, Any]:
    """跑 sealed 768 考卷 + 胜率护栏（生产入口；未退役才可跑；跑完写退役标记）。"""
    if batch != SEALED_BATCH:
        raise AiEvalSpecError(
            f"qsealed 只开 {SEALED_BATCH}（{batch!r} 不经过 sealed 入口；一次用后退役）"
        )
    if isinstance(workers, bool) or not isinstance(workers, int) or not 1 <= workers <= _MAX_WORKERS:
        raise AiEvalSpecError(f"workers 必须在 1..{_MAX_WORKERS} 内，得到 {workers!r}")
    root = Path(repo_root) if repo_root is not None else repository_root()
    marker = Path(used_marker) if used_marker is not None else _used_marker(root)
    _assert_batch_unused(marker)
    named = derive_qeval_batch(batch)
    quality_kwargs = dict(quality_paths or {})
    quality = collect_quality(
        calibration=quality_kwargs.get("calibration"),
        gold=quality_kwargs.get("gold"),
        canary=quality_kwargs.get("canary"),
        repo_root=root,
    )
    thresholds = _thresholds_payload()
    started = time.perf_counter()
    bundle = run_exam(
        named.seeds,
        candidate_ref=candidate_ref,
        baseline_ref=baseline_ref,
        workers=workers,
        repo_root=root,
        versions_dir=versions_dir,
        quality=quality,
        thresholds=thresholds,
        batch_name=named.name,
        batch_deals=named.deals,
        batch_sha256=named.sha256,
        partial=False,
        progress=progress,
    )
    _write_samples(
        out if out is not None else root / "runs" / "ai-q-eval" / f"{named.name}.exam.jsonl.gz",
        bundle["header"],
        bundle["rows"],
        counts=bundle["counts"],
    )
    final_report = bundle["report"]
    final_report["cost"] = {
        **bundle["cost"],
        "total_wall_s": round(time.perf_counter() - started, 1),
    }
    if report_path is not None:
        _write_json(Path(report_path), final_report)
    if summary is not None:
        _write_text(Path(summary), render_summary_md(final_report))
    if not marker.exists():
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(
            json.dumps(
                {
                    "batch": batch,
                    "used": True,
                    "candidate": candidate_ref,
                    "baseline": baseline_ref,
                    "report": str(report_path) if report_path is not None else None,
                    "thresholds_sha256": thresholds["sha256"],
                },
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
            newline="",
        )
    return final_report


def run_qguardrail_pilot(
    *,
    batch: str = "qeval-dev-1",
    candidate_ref: str = "HEAD",
    baseline_ref: str = "ai-v14",
    out: Path | None = None,
    workers: int = 1,
    limit: int | None = None,
    repo_root: Path | None = None,
    versions_dir: Path | None = None,
    progress: Callable[[str, int, int], None] | None = None,
) -> dict[str, Any]:
    """δ 的 pilot：在留出批上量胜率配对差的方差（不碰 sealed）。

    只开放 ``qeval-dev-1``；输出 ``variance_factor`` = ``Var(逐副配对差) / (2·0.25)``
    （与身份局 ``PAIRED_VARIANCE_FACTOR`` 同一口径，但数值由本批实测）。
    """
    if batch != "qeval-dev-1":
        raise AiEvalSpecError("qguardrail pilot 只跑留出批 qeval-dev-1（不碰 sealed）")
    named = derive_qeval_batch(batch)
    seeds = named.seeds if limit is None else named.seeds[:limit]
    rows = run_guardrail(
        seeds,
        candidate_ref=candidate_ref,
        baseline_ref=baseline_ref,
        workers=workers,
        repo_root=repo_root,
        versions_dir=versions_dir,
        progress=progress,
    )
    summary = _guardrail_summary(rows)
    paired = [
        row
        for row in rows
        if row.get("candidate_won") is not None and row.get("baseline_won") is not None
    ]
    differences = [
        float(int(bool(row["candidate_won"])) - int(bool(row["baseline_won"]))) for row in paired
    ]
    if len(differences) >= 2:
        mean = sum(differences) / len(differences)
        variance = sum((value - mean) ** 2 for value in differences) / (len(differences) - 1)
    else:
        variance = None
    variance_factor = None if variance is None else variance / 0.5
    payload = {
        "schema": "sgs.qeval.guardrail.pilot.v1",
        "tier": "qguardrail-pilot",
        "batch": {
            "name": named.name,
            "deals": named.deals,
            "sha256": named.sha256,
            "seed_sha256": _seed_digest(seeds),
        },
        "candidate": candidate_ref,
        "baseline": baseline_ref,
        "summary": summary,
        "pairs": len(paired),
        "variance": variance,
        "variance_factor": variance_factor,
        "delta_768": None
        if variance_factor is None
        else round(1.96 * math.sqrt(2.0 * 0.25 * variance_factor / 768.0), 4),
        "errors": [
            row
            for row in rows
            if row.get("candidate_error") or row.get("baseline_error")
        ],
    }
    if out is not None:
        _write_json(Path(out), payload)
    return payload

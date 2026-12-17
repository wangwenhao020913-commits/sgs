"""Q 尺子训练：斗地主自弈采集 + 行为 Q 拟合（ai-qeval 票 04 / spec §2.3 / §2.4 / §2.9）。

两段式（采集贵、拟合便宜）：

1. ``collect`` —— 跑一个**已登记的命名批**（``qeval-train-1`` / ``qeval-dev-1``；
   ai-value 票 02 起也开 ``vval-1`` 全参照验证批），每局走产品发牌
   （:mod:`sgs_doudizhu` 一份，经 :mod:`ai_eval.doudizhu`），全 AI 自弈。
   ``qeval-train-1`` 按种子确定性混约 20% 随机席位（``RandomPlayer``；专用子流
   ``qeval_policy``，不消耗发牌 / ``ai:<seat>`` 子流），``qeval-dev-1`` 全参照策略。
   每一条询问只记录**实际被选中**的动作的可见面特征（:func:`ai_eval.qreadout.q_features`，
   与 Q 读数同一份）与终局 ``seat.won`` 标签；**不读隐藏信息**，**不记未选候选**
   （未选动作不进拟合）。
2. ``fit`` —— 只读 ``qeval-train-1`` 拟合行为 Q（logistic；局面项 + 候选项 + 身份交叉，
   锚 = manifest v1 的 :func:`ai_eval.qreadout.q_anchor`，橡皮筋 λ），在留出的
   ``qeval-dev-1`` 上校准（log loss / Brier / ECE vs 恒先验）。输出 ``q-eval-v1`` 草稿
   报告 + 整数权重模块（tool 侧 data 模块，可复现）；**不接决策**。

样本文件（``.jsonl.gz``）的 schema = :data:`SCHEMA`：首行 header，随后每局
``{"t": "game", ...}`` + 若干 ``{"t": "samp", ..., "f": [键, 值, 键, 值, ...]}``；
失败局写 ``{"t": "error", ...}``；末行 ``{"t": "end", ...}``。``f`` 只来自
``q_features(query, chosen_action)``，键序按字典序、只留非零（与 Q 读数同一条提取路径）。

用法（仓根、仓内 ``.venv``）::

    PYTHONPATH=tools .venv/bin/python -m sgs_train.qeval collect \\
        --batch qeval-train-1 --out runs/ai-q-eval/qeval-train-1.samples.jsonl.gz --workers 4
    PYTHONPATH=tools .venv/bin/python -m sgs_train.qeval collect \\
        --batch qeval-dev-1 --out runs/ai-q-eval/qeval-dev-1.samples.jsonl.gz --workers 4

拟合（训练 venv；本仓约定是仓外 ``../.venv-train``，有 numpy 时走 numpy 后端）::

    PYTHONPATH=src:tools ../.venv-train/bin/python -m sgs_train.qeval fit \\
        --train runs/ai-q-eval/qeval-train-1.samples.jsonl.gz \\
        --dev runs/ai-q-eval/qeval-dev-1.samples.jsonl.gz \\
        --report runs/ai-q-eval/q-eval-v1-draft.report.json \\
        --emit tools/ai_eval/qweights_data.py \\
        --summary runs/ai-q-eval/q-eval-v1-draft.md
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import math
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sgs.agents.weights import WEIGHT_SCALE
from sgs.data import enabled_hero_ids, hero_by_id, hero_skill_ids
from sgs.engine import RandomSource
from sgs.skills import CATALOG
from sgs.state import QueryKind

from ai_eval import (
    QEVAL_BATCHES,
    VEVAL_BATCHES,
    NamedBatch,
    derive_qeval_batch,
    derive_veval_batch,
    q_anchor,
    q_features,
)
from ai_eval.doudizhu import DECK_PROFILE, PLAYERS, doudizhu_spec
from ai_eval.qreadout import Q_TEMPERATURE
from ai_eval.versions import git_commit, repository_root

__all__ = [
    "DATASET_SCHEMA",
    "DEV_BATCH",
    "FIT_BATCHES",
    "GOLD_BATCH",
    "INTERCEPT_LAMBDA",
    "LAMBDA_GRID",
    "Q_FORMULA",
    "Q_WEIGHT_SCALE",
    "RANDOM_SEAT_DENOMINATOR",
    "RANDOM_SEAT_RATE",
    "RANDOM_SEAT_STREAM",
    "REPORT_SCHEMA",
    "SEALED_BATCH",
    "SEALED_BATCHES",
    "TRAIN_BATCH",
    "VERSION",
    "VVAL_BATCHES",
    "Dataset",
    "Design",
    "FitResult",
    "GameMeta",
    "Sample",
    "calibration_metrics",
    "collect_batch",
    "coverage_report",
    "evaluate_dataset",
    "fit_behavior_q",
    "leakage_report",
    "load_samples",
    "main",
    "predict_probs",
    "quantize",
    "reference_facts",
    "render_coverage_md",
    "render_summary_md",
    "render_weights_data",
    "run_fit",
    "seat_policies",
]

DATASET_SCHEMA = "sgs.qeval.samples.v1"
"""样本文件 schema（票 04）：header + game/samp/error/end 四类行。"""

REPORT_SCHEMA = "sgs.qeval.report.v1"
"""``q-eval-v1`` 草稿报告 schema（票 04；票 07 在它上面生成 HTML / 台账）。"""

VERSION = "q-eval-v1"
"""本工具产出的尺子版本名（草稿；门 1 由票 07 签）。"""

TRAIN_BATCH = "qeval-train-1"
"""拟合批（500 局；spec §2.3 / §8.1）。"""

DEV_BATCH = "qeval-dev-1"
"""留出校准批（128 局；spec §2.3 / §8.1）。"""

SEALED_BATCH = "qeval-sealed-2"
"""当前封闭考卷批（768 局；**不进训练 / 校准**，只用于泄漏检查）。"""

SEALED_BATCHES: tuple[str, ...] = ("qeval-sealed-1", "qeval-sealed-2")
"""已登记的全部 sealed 批（sealed-1 已退役；两者都不得进训练 / 校准）。"""

GOLD_BATCH = "qeval-gold-1"
"""金标批（25 局；**不进训练 / 校准**，只用于泄漏检查）。"""

FIT_BATCHES: tuple[str, ...] = (TRAIN_BATCH, DEV_BATCH)
"""本工具（训练 / 校准）允许读的批；sealed / gold 一律 fail-closed。"""

VVAL_BATCHES: tuple[str, ...] = tuple(VEVAL_BATCHES)
"""V 读数独立验证批（ai-value 票 02 / spec §2.4）：只做全参照采集，不进 Q 训练 / 校准。"""

RANDOM_SEAT_RATE = 0.2
"""``qeval-train-1`` 的随机席位比例（约 20%；spec §2.3）。"""

RANDOM_SEAT_DENOMINATOR = 5
"""按座位确定性抽：``random_seat_stream.randbelow(5) == 0`` ⇒ 20%。"""

RANDOM_SEAT_STREAM = "qeval_policy"
"""随机席位抽签的专用子流（不消耗 ``identity`` / ``hero`` / ``ai:<seat>``）。"""

LAMBDA_GRID: tuple[float, ...] = (
    0.1,
    0.3,
    1.0,
    3.0,
    10.0,
    30.0,
    100.0,
    300.0,
    1000.0,
    3000.0,
    10000.0,
    30000.0,
    100000.0,
)
"""锚（橡皮筋）λ 的预注册候选网格：``λ·Σ(w − anchor)²``（和式目标）。"""

INTERCEPT_LAMBDA = 1.0
"""截距 ``b`` 的弱先验（锚 0）：相对样本和式 NLL 可忽略，但避免完全无约束。"""

Q_WEIGHT_SCALE = WEIGHT_SCALE
"""整数权重刻度（与 ``weights_data.py`` 同一条：``round(w × 1000)``）。"""

Q_FORMULA = "Q(s,a) = sigmoid((b + sum_f w_f * f(s,a)) / T)"
"""读数公式（manifest v1；T 锚 5.0，b 锚 0）。"""

REFERENCE_FILES: Mapping[str, str] = {
    "heuristic_sha256": "src/sgs/agents/heuristic.py",
    "weights_sha256": "src/sgs/agents/weights_data.py",
    "features_sha256": "src/sgs/agents/features.py",
    "weights_module_sha256": "src/sgs/agents/weights.py",
}
"""参照策略 / 特征源的钉死文件（sha256 写进样本 header 与报告）。"""


class QEvalError(ValueError):
    """Q 训练 / 拟合的规格或数据错误（CLI 退出码 2）。"""


# ---------------------------------------------------------------------------
# 参照 commit 与文件 sha（先钉后采）
# ---------------------------------------------------------------------------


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
        raise QEvalError(f"找不到 git 可执行文件（要读 {ref}:{relative}）：{error}") from error
    if completed.returncode != 0:
        return None
    return _sha256_bytes(completed.stdout)


def reference_facts(repo_root: Path | None = None) -> dict[str, Any]:
    """钉死参照 commit + 参照策略 / 特征源的 sha256（票面「先钉参照」）。

    四份文件必须与 ``HEAD`` 逐字节一致（工作树有未提交改动 ⇒ 拒绝，避免把脏工作树当
    参照策略采进 500 局）。``manifest-v1.json`` 只在存在时记 sha（仓外 / gitignore 的
    effort 目录，不是运行必需）。
    """
    root = Path(repo_root) if repo_root is not None else repository_root()
    commit = git_commit("HEAD", repo_root=root)
    facts: dict[str, Any] = {"commit": commit}
    for name, relative in REFERENCE_FILES.items():
        path = root / relative
        if not path.exists():
            raise QEvalError(f"参照文件不存在：{relative}（仓库根 {root}）")
        worktree = _file_sha256(path)
        committed = _git_file_sha256(root, "HEAD", relative)
        if committed is None:
            raise QEvalError(f"HEAD 里没有参照文件 {relative}：参照 commit 与工作树不同源")
        if worktree != committed:
            raise QEvalError(
                f"参照文件 {relative} 与 HEAD 不一致（工作树有未提交改动）："
                f"工作树 {worktree[:12]} ≠ HEAD {committed[:12]}；先提交或还原再采集"
            )
        facts[name] = worktree
    manifest = root / ".scratch" / "ai-qeval" / "manifest-v1.json"
    facts["manifest_v1_sha256"] = _file_sha256(manifest) if manifest.exists() else None
    return facts


# ---------------------------------------------------------------------------
# 采集：产品发牌 + 全 AI（train 混 20% 随机席位）
# ---------------------------------------------------------------------------


def seat_policies(seed: int, *, random_seats: bool) -> tuple[str, ...]:
    """这一局的座位档位（``heuristic`` / ``random``；按种子确定性）。

    ``random_seats`` 开 ⇒ 每座位用专用子流抽 ``randbelow(5) == 0``（期望 20% 随机席位）；
    关 ⇒ 全参照启发式（``qeval-dev-1`` 口径）。子流只按名字派生，不消耗发牌 / AI 子流。
    """
    if not random_seats:
        return ("heuristic",) * PLAYERS
    stream = RandomSource(seed).substream(RANDOM_SEAT_STREAM)
    return tuple(
        "random" if stream.randbelow(RANDOM_SEAT_DENOMINATOR) == 0 else "heuristic"
        for _ in range(PLAYERS)
    )


_SINKS: list[list[tuple[int, str, list[Any]]]] = []
"""当前局各座位的采集旁路（只在 worker 进程内、一次 :func:`_collect_one` 生命周期有效）。"""

_POLICIES: tuple[str, ...] = ()
"""当前局的座位档位（worker 进程内、:func:`_q_factory` 读）。"""


class _Capture:
    """包一层参与者：应答原样返回，旁路记 ``(seq, kind, 可见面特征)``（只记被选中的动作）。"""

    def __init__(self, inner: Any, sink: list[tuple[int, str, list[Any]]]) -> None:
        self._inner = inner
        self._sink = sink

    def respond(self, query: Any) -> Any:
        action = self._inner.respond(query)
        features = q_features(query, action)
        flat: list[Any] = []
        for key, value in features.items():
            flat.append(key)
            flat.append(float(value))
        self._sink.append((int(query.seq), QueryKind(query.kind).name, flat))
        return action


def _q_factory(spec: Any) -> list[Any]:
    """``participants_factory``：按 :data:`_POLICIES` 造每座位玩家 + 采集旁路。"""
    from sgs.agents import HeuristicPlayer, RandomPlayer
    from sgs.engine import ai_stream

    policies = _POLICIES
    if len(policies) != spec.players:
        raise QEvalError(
            f"座位档位有 {len(policies)} 项，与本局 players={spec.players} 不一致"
        )
    del _SINKS[:]
    players: list[Any] = []
    for seat, policy in enumerate(policies):
        sink: list[tuple[int, str, list[Any]]] = []
        _SINKS.append(sink)
        cls = HeuristicPlayer if policy == "heuristic" else RandomPlayer
        players.append(_Capture(cls(ai_stream(spec.seed, seat)), sink))
    return players


def _collect_one(payload: tuple[int, bool]) -> dict[str, Any]:
    """跑**一局**并把它的 game / sample 行交回父进程（纯数据、可 pickle）。"""
    from sgs_batch import run_one

    global _POLICIES
    seed, random_seats = payload
    policies = seat_policies(seed, random_seats=random_seats)
    _POLICIES = policies
    del _SINKS[:]
    spec = doudizhu_spec(seed)
    result = run_one(spec, participants_factory=_q_factory)
    if not result.finished or result.error is not None:
        del _SINKS[:]
        return {
            "seed": seed,
            "error": result.error or "未完成的局",
            "game": None,
            "samples": [],
        }
    rule_config = spec.rule_config
    if rule_config is None or rule_config.pve is None:  # pragma: no cover - doudizhu_spec 保证
        raise QEvalError(f"seed={seed} 的产品建局缺 PveConfig")
    pve = rule_config.pve
    sides = tuple(identity.value for identity in pve.identities)
    heroes = tuple(seat.hero for seat in pve.seats)
    landlord = sides.index("enemy")
    seat_rows = {seat.seat: seat for seat in result.seats}
    won = [bool(seat_rows[seat].won) for seat in range(PLAYERS)]
    game = {
        "t": "game",
        "s": seed,
        "l": landlord,
        "sides": list(sides),
        "heroes": list(heroes),
        "policies": list(policies),
        "won": won,
    }
    samples: list[dict[str, Any]] = []
    for seat, sink in enumerate(_SINKS):
        role = "landlord" if seat == landlord else "farmer"
        y = 1 if won[seat] else 0
        for seq, kind, flat in sink:
            samples.append(
                {
                    "t": "samp",
                    "s": seed,
                    "p": seat,
                    "q": seq,
                    "k": kind,
                    "y": y,
                    "side": sides[seat],
                    "role": role,
                    "f": flat,
                }
            )
    del _SINKS[:]
    return {"seed": seed, "error": None, "game": game, "samples": samples}


def _seed_digest(seeds: Iterable[int]) -> str:
    """种子批摘要（与 ``ai_eval.seeds`` 同一口径：排序后逐行 ``<seed>\\n``）。"""
    text = "".join(f"{seed}\n" for seed in sorted(seeds))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _write_line(handle: Any, payload: Mapping[str, Any]) -> None:
    handle.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True))
    handle.write("\n")


def _named_batch(batch: str) -> NamedBatch:
    """按名字取已登记的命名批（Q 尺子五批 / V 验证批）；未知名字 fail-closed。"""
    if batch in VEVAL_BATCHES:
        return derive_veval_batch(batch)
    if batch in QEVAL_BATCHES:
        return derive_qeval_batch(batch)
    known = "、".join((*QEVAL_BATCHES, *VEVAL_BATCHES))
    raise QEvalError(f"未知的命名批：{batch!r}（已登记：{known}）")


def collect_batch(
    batch: str,
    *,
    out_path: Path,
    limit: int | None = None,
    workers: int = 1,
    random_seats: bool | None = None,
    progress: bool = False,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """跑一个已登记的命名批并写 ``jsonl.gz``；返回摘要（局数 / 询问数 / 失败种子）。

    ``limit`` 只给小步验证用（取批内前 N 个种子，header 标记 ``partial = true``）；
    正式采集不传（整批）。``random_seats`` 缺省 = ``batch == qeval-train-1``（train 混
    20% 随机席位、dev 全参照）。V 验证批（:data:`VVAL_BATCHES`，ai-value 票 02）走同一个
    采集入口、**只许全参照**（``random_seats=False``；显式开随机席位 fail-closed）。
    **sealed / gold 不经过这个训练采集入口**（写进 fit 的泄漏检查；这里也拒绝，避免误把
    考卷当训练数据）。
    """
    if batch in (*SEALED_BATCHES, GOLD_BATCH):
        raise QEvalError(
            f"{batch} 是 sealed / 金标批，不经过训练采集入口（票 04 只采 train / dev）"
        )
    if random_seats is None:
        random_seats = batch == TRAIN_BATCH
    if batch in VEVAL_BATCHES and random_seats:
        raise QEvalError(
            f"{batch} 是全参照 V 验证批（random_seats=False），不接受混随机席位"
        )
    named = _named_batch(batch)
    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= named.deals:
            raise QEvalError(f"--limit 必须在 1..{named.deals} 内，得到 {limit!r}")
        seeds = named.seeds[:limit]
    else:
        seeds = named.seeds
    if isinstance(workers, bool) or not isinstance(workers, int) or not 1 <= workers <= 8:
        raise QEvalError(f"workers 必须在 1..8 内，得到 {workers!r}")
    reference = reference_facts(repo_root)
    header: dict[str, Any] = {
        "schema": DATASET_SCHEMA,
        "batch": batch,
        "batch_deals": named.deals,
        "batch_sha256": named.sha256,
        "deals": len(seeds),
        "seed_sha256": _seed_digest(seeds),
        "partial": len(seeds) != named.deals,
        "players": PLAYERS,
        "mode": "pve",
        "profile": "doudizhu",
        "deck_profile": DECK_PROFILE,
        "random_seats": bool(random_seats),
        "random_seat_rate": RANDOM_SEAT_RATE if random_seats else 0.0,
        "random_seat_stream": RANDOM_SEAT_STREAM,
        "reference": reference,
    }
    payloads = [(int(seed), bool(random_seats)) for seed in seeds]
    started = time.perf_counter()
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    games = 0
    samples = 0
    errors: list[dict[str, Any]] = []
    pool: ProcessPoolExecutor | None = None
    # gzip 的 mtime / 文件名会进头；固定 mtime=0 + 空名，保证同种子重跑逐字节同文件。
    with open(out_path, "wb") as raw:
        with gzip.GzipFile(
            filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9
        ) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as handle:
                _write_line(handle, header)
                if workers <= 1:
                    results: Iterable[dict[str, Any]] = map(_collect_one, payloads)
                else:
                    pool = ProcessPoolExecutor(max_workers=workers)
                    results = pool.map(_collect_one, payloads)
                try:
                    for index, result in enumerate(results, start=1):
                        if result["error"] is not None:
                            errors.append({"seed": result["seed"], "error": result["error"]})
                            _write_line(
                                handle,
                                {"t": "error", "s": result["seed"], "e": result["error"]},
                            )
                        else:
                            games += 1
                            _write_line(handle, result["game"])
                            for row in result["samples"]:
                                samples += 1
                                _write_line(handle, row)
                        if progress and (index % 25 == 0 or index == len(payloads)):
                            elapsed = time.perf_counter() - started
                            rate = index / elapsed if elapsed else 0.0
                            print(
                                f"  {index}/{len(payloads)} 局 · {samples} 询问 · "
                                f"{rate:.1f} 局/s · 失败 {len(errors)}",
                                file=sys.stderr,
                            )
                finally:
                    if pool is not None:
                        pool.shutdown()
                _write_line(
                    handle,
                    {"t": "end", "games": games, "samples": samples, "errors": len(errors)},
                )
    file_sha256 = _file_sha256(out_path)
    return {
        "schema": DATASET_SCHEMA,
        "batch": batch,
        "deals": len(seeds),
        "batch_deals": named.deals,
        "partial": len(seeds) != named.deals,
        "games": games,
        "samples": samples,
        "errors": errors,
        "seed_sha256": header["seed_sha256"],
        "file": str(out_path),
        "file_sha256": file_sha256,
        "elapsed_s": round(time.perf_counter() - started, 1),
    }


# ---------------------------------------------------------------------------
# 读取：样本文件 → Dataset
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GameMeta:
    """一局的产品建局事实 + 座位档位 + 终局标签。"""

    seed: int
    landlord: int
    sides: tuple[str, ...]
    heroes: tuple[str, ...]
    policies: tuple[str, ...]
    won: tuple[bool, ...]


@dataclass(frozen=True, slots=True)
class Sample:
    """一次询问的样本：只含**被选中**动作的可见面特征 + 终局标签。"""

    seed: int
    seat: int
    seq: int
    kind: str
    side: str
    role: str
    y: int
    features: Mapping[str, float]


@dataclass(frozen=True)
class Dataset:
    """一个样本文件的全量内容（header / 局 / 询问 / 失败种子）。"""

    header: Mapping[str, Any]
    games: tuple[GameMeta, ...]
    samples: tuple[Sample, ...]
    errors: tuple[Mapping[str, Any], ...]
    path: Path | None = None

    def all_keys(self) -> tuple[str, ...]:
        """这批样本里出现过的全部特征键（字典序）。"""
        keys: set[str] = set()
        for sample in self.samples:
            keys.update(sample.features)
        return tuple(sorted(keys))

    def seeds(self) -> tuple[int, ...]:
        return tuple(sorted(game.seed for game in self.games))


def _require_int(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise QEvalError(f"{what} 必须是整数，得到 {value!r}")
    return value


def _require_sequence(value: Any, length: int, what: str) -> Sequence[Any]:
    if not isinstance(value, list) or len(value) != length:
        raise QEvalError(f"{what} 必须是长度 {length} 的列表，得到 {value!r}")
    return value


def _parse_features(raw: Any, what: str) -> dict[str, float]:
    if not isinstance(raw, list) or len(raw) % 2 != 0:
        raise QEvalError(f"{what} 必须是成对的 [键, 值, ...] 列表")
    features: dict[str, float] = {}
    for index in range(0, len(raw), 2):
        key = raw[index]
        value = raw[index + 1]
        if not isinstance(key, str) or not key or "|" not in key:
            raise QEvalError(f"{what} 的特征键不合法：{key!r}")
        if key in features:
            raise QEvalError(f"{what} 的特征键重复：{key!r}")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise QEvalError(f"{what} 的特征值不是数字：{key!r}={value!r}")
        number = float(value)
        if not math.isfinite(number):
            raise QEvalError(f"{what} 的特征值不是有限数：{key!r}={value!r}")
        features[key] = number
    if not features:
        raise QEvalError(f"{what} 的特征为空")
    return features


def load_samples(path: Path, *, allowed_batches: Iterable[str] | None = None) -> Dataset:
    """读一个 ``sgs.qeval.samples.v1`` 文件并做形状 / 批次 / 摘要校验（fail-closed）。

    缺省只接受 :data:`FIT_BATCHES`（train / dev）；sealed / gold 或未登记批一律拒绝。
    ``allowed_batches`` 给别的只读读数口显式放开（如 V 校准报告只放 ``("vval-1",)``）；
    **Q fit 对 sealed / gold 的拒绝不放松**——默认仍是 fit 白名单。
    校验：schema、批名 / 副数 / sha、种子的批内归属与摘要、行形状、末行 ``end``、
    游戏行与询问行的一致性（含 role / side / y 与产品建局一致）。
    """
    path = Path(path)
    allowed = tuple(FIT_BATCHES if allowed_batches is None else allowed_batches)
    if not allowed:
        raise QEvalError("allowed_batches 不能为空")
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        first = handle.readline()
        if not first:
            raise QEvalError(f"{path} 是空文件")
        header = json.loads(first)
        if header.get("schema") != DATASET_SCHEMA:
            raise QEvalError(
                f"{path} 的 schema 是 {header.get('schema')!r}，要 {DATASET_SCHEMA!r}"
            )
        batch = header.get("batch")
        if batch not in allowed:
            raise QEvalError(
                f"{path} 的批 {batch!r} 不在允许的批里（允许：{allowed}；"
                "sealed / gold 不进训练）"
            )
        named = _named_batch(batch)
        if header.get("batch_deals") != named.deals or header.get("batch_sha256") != named.sha256:
            raise QEvalError(f"{path} 的批登记与 {batch} 不一致（副数 / sha）")
        deals = _require_int(header.get("deals"), f"{path} header.deals")
        if deals <= 0 or deals > named.deals:
            raise QEvalError(f"{path} 的 header.deals={deals} 越界（批副数 {named.deals}）")
        if bool(header.get("partial")) != (deals != named.deals):
            raise QEvalError(f"{path} 的 partial 与 deals 不一致")
        reference = header.get("reference")
        if not isinstance(reference, dict) or not reference.get("commit"):
            raise QEvalError(f"{path} 缺参照 commit（reference.commit）")
        games: list[GameMeta] = []
        samples: list[Sample] = []
        errors: list[dict[str, Any]] = []
        game_by_seed: dict[int, GameMeta] = {}
        current: GameMeta | None = None
        ended = False
        for number, raw in enumerate(handle, start=2):
            try:
                row = json.loads(raw)
            except json.JSONDecodeError as error:
                raise QEvalError(f"{path}:{number} 不是合法 JSON：{error}") from error
            kind = row.get("t")
            if kind == "game":
                if ended:
                    raise QEvalError(f"{path}:{number} 在 end 行之后还有内容")
                seed = _require_int(row.get("s"), f"{path}:{number} game.s")
                if seed in game_by_seed:
                    raise QEvalError(f"{path}:{number} 种子 {seed} 的 game 行重复")
                landlord = _require_int(row.get("l"), f"{path}:{number} game.l")
                if not 0 <= landlord < PLAYERS:
                    raise QEvalError(f"{path}:{number} game.l={landlord} 越界")
                sides = _require_sequence(row.get("sides"), PLAYERS, f"{path}:{number} game.sides")
                heroes = _require_sequence(
                    row.get("heroes"), PLAYERS, f"{path}:{number} game.heroes"
                )
                policies = _require_sequence(
                    row.get("policies"), PLAYERS, f"{path}:{number} game.policies"
                )
                won = _require_sequence(row.get("won"), PLAYERS, f"{path}:{number} game.won")
                if any(side not in ("ally", "enemy") for side in sides):
                    raise QEvalError(f"{path}:{number} game.sides 非法：{sides!r}")
                if sides.count("enemy") != 1 or sides[landlord] != "enemy":
                    raise QEvalError(f"{path}:{number} 两侧标签与地主座位不一致：{sides!r} / {landlord}")
                if any(policy not in ("heuristic", "random") for policy in policies):
                    raise QEvalError(f"{path}:{number} game.policies 非法：{policies!r}")
                if any(not isinstance(value, bool) for value in won):
                    raise QEvalError(f"{path}:{number} game.won 不是布尔表：{won!r}")
                if any(not isinstance(hero, str) or not hero for hero in heroes):
                    raise QEvalError(f"{path}:{number} game.heroes 非法：{heroes!r}")
                current = GameMeta(
                    seed=seed,
                    landlord=landlord,
                    sides=tuple(sides),
                    heroes=tuple(heroes),
                    policies=tuple(policies),
                    won=tuple(won),
                )
                game_by_seed[seed] = current
                games.append(current)
            elif kind == "samp":
                if ended:
                    raise QEvalError(f"{path}:{number} 在 end 行之后还有内容")
                if current is None:
                    raise QEvalError(f"{path}:{number} samp 行之前没有 game 行")
                seed = _require_int(row.get("s"), f"{path}:{number} samp.s")
                if seed != current.seed:
                    raise QEvalError(f"{path}:{number} samp.s={seed} 不属于当前局 {current.seed}")
                seat = _require_int(row.get("p"), f"{path}:{number} samp.p")
                if not 0 <= seat < PLAYERS:
                    raise QEvalError(f"{path}:{number} samp.p={seat} 越界")
                seq = _require_int(row.get("q"), f"{path}:{number} samp.q")
                kind_value = row.get("k")
                if not isinstance(kind_value, str) or not kind_value:
                    raise QEvalError(f"{path}:{number} samp.k 非法：{kind_value!r}")
                y = _require_int(row.get("y"), f"{path}:{number} samp.y")
                if y not in (0, 1):
                    raise QEvalError(f"{path}:{number} samp.y 必须是 0/1，得到 {y!r}")
                side = row.get("side")
                if side != current.sides[seat]:
                    raise QEvalError(f"{path}:{number} samp.side 与产品建局不一致")
                role = "landlord" if seat == current.landlord else "farmer"
                if row.get("role") != role:
                    raise QEvalError(f"{path}:{number} samp.role 与地主座位不一致")
                if y != (1 if current.won[seat] else 0):
                    raise QEvalError(f"{path}:{number} samp.y 与终局 seat.won 不一致")
                features = _parse_features(row.get("f"), f"{path}:{number} samp.f")
                samples.append(
                    Sample(
                        seed=seed,
                        seat=seat,
                        seq=seq,
                        kind=kind_value,
                        side=side,
                        role=role,
                        y=y,
                        features=features,
                    )
                )
            elif kind == "error":
                if ended:
                    raise QEvalError(f"{path}:{number} 在 end 行之后还有内容")
                seed = _require_int(row.get("s"), f"{path}:{number} error.s")
                message = row.get("e")
                if not isinstance(message, str) or not message:
                    raise QEvalError(f"{path}:{number} error.e 非法")
                errors.append({"seed": seed, "error": message})
                current = None
            elif kind == "end":
                if ended:
                    raise QEvalError(f"{path} 有两条 end 行")
                ended = True
                if _require_int(row.get("games"), f"{path} end.games") != len(games):
                    raise QEvalError(f"{path} end.games 与 game 行数不一致")
                if _require_int(row.get("samples"), f"{path} end.samples") != len(samples):
                    raise QEvalError(f"{path} end.samples 与 samp 行数不一致")
                if _require_int(row.get("errors"), f"{path} end.errors") != len(errors):
                    raise QEvalError(f"{path} end.errors 与 error 行数不一致")
            else:
                raise QEvalError(f"{path}:{number} 未知行类型：{kind!r}")
        if not ended:
            raise QEvalError(f"{path} 缺 end 行（文件被截断？）")
        all_seeds = {game.seed for game in games} | {entry["seed"] for entry in errors}
        if len(games) + len(errors) != deals:
            raise QEvalError(
                f"{path} 的局数 {len(games) + len(errors)} 与 header.deals={deals} 不一致"
            )
        if len(all_seeds) != len(games) + len(errors):
            raise QEvalError(f"{path} 的种子清单有重复")
        named_seeds = set(named.seeds)
        if not all_seeds <= named_seeds:
            extra = sorted(all_seeds - named_seeds)[:5]
            raise QEvalError(f"{path} 有种子不属于 {batch}：{extra}")
        if _seed_digest(all_seeds) != header.get("seed_sha256"):
            raise QEvalError(f"{path} 的种子摘要与 header.seed_sha256 不一致")
        ordered = sorted(all_seeds)
        if ordered != list(named.seeds[: len(ordered)]):
            raise QEvalError(f"{path} 的种子不是 {batch} 的前缀子批（--limit 只取前 N 个）")
    return Dataset(
        header=header,
        games=tuple(games),
        samples=tuple(samples),
        errors=tuple(errors),
        path=path,
    )


# ---------------------------------------------------------------------------
# 覆盖 / 泄漏
# ---------------------------------------------------------------------------


def skill_of_key(key: str) -> str | None:
    """从 Q 特征键里读出它引用的技能 id（没有则 ``None``）。"""
    parts = key.split("|")
    if not parts:
        return None
    head = parts[0]
    if head == "a" and len(parts) >= 2 and parts[1]:
        return parts[1]
    if head == "x" and len(parts) >= 3 and parts[1] == "skill" and parts[2]:
        return parts[2]
    if head == "q" and len(parts) >= 3:
        # q|step|<step_id> 是步骤 id（可带 :seat / :choice 后缀），不当作技能 id 聚合；
        # 它的出现次数在 key 覆盖里逐键可见。
        if parts[1] == "skill" and parts[2]:
            return parts[2]
        if parts[1] == "answer" and len(parts) >= 5 and parts[3] not in ("", "-"):
            return parts[3]
    return None


def _all_skill_ids() -> tuple[str, ...]:
    """全部登记技能 id（``sgs.skills.CATALOG`` 的键，字典序）。"""
    return tuple(sorted(str(key) for key in CATALOG))


def _all_hero_ids() -> tuple[str, ...]:
    return tuple(sorted(enabled_hero_ids()))


def coverage_report(
    dataset: Dataset, *, weights: Mapping[str, float] | None = None
) -> dict[str, Any]:
    """样本覆盖：每个特征键 / 每个技能版本 / 每条技能的出现次数与对局数（train 口径）。

    ``weights``（score 单位）给出时，每个键多带 ``fitted`` / ``delta`` / ``status``；
    键按字典序、技能版本与技能都列全（0 次出现也列，不藏）。
    """
    key_samples: Counter[str] = Counter()
    key_games: Counter[str] = Counter()
    skill_samples: Counter[str] = Counter()
    skill_games: Counter[str] = Counter()
    skill_keys: dict[str, set[str]] = {}
    current_seed: int | None = None
    game_key_set: set[str] = set()
    game_skill_set: set[str] = set()

    def flush() -> None:
        for key in game_key_set:
            key_games[key] += 1
        for skill in game_skill_set:
            skill_games[skill] += 1
        game_key_set.clear()
        game_skill_set.clear()

    for sample in dataset.samples:
        if sample.seed != current_seed:
            if current_seed is not None:
                flush()
            current_seed = sample.seed
        sample_skills: set[str] = set()
        for key, value in sample.features.items():
            if value == 0.0:
                continue
            key_samples[key] += 1
            game_key_set.add(key)
            skill = skill_of_key(key)
            if skill is not None:
                sample_skills.add(skill)
                skill_keys.setdefault(skill, set()).add(key)
        for skill in sample_skills:
            skill_samples[skill] += 1
            game_skill_set.add(skill)
    if current_seed is not None:
        flush()

    keys_payload: list[dict[str, Any]] = []
    for key in sorted(key_samples):
        anchor = q_anchor(key)
        entry: dict[str, Any] = {
            "key": key,
            "samples": key_samples[key],
            "games": key_games[key],
            "anchor": anchor,
        }
        if weights is not None and key in weights:
            fitted = float(weights[key])
            entry["fitted"] = fitted
            entry["delta"] = fitted - anchor
            entry["status"] = "fitted"
        else:
            entry["fitted"] = None
            entry["delta"] = None
            entry["status"] = "anchor"
        keys_payload.append(entry)

    seat_sample_counts = Counter((sample.seed, sample.seat) for sample in dataset.samples)
    hero_games: Counter[str] = Counter()
    hero_samples: Counter[str] = Counter()
    for game in dataset.games:
        for seat, hero in enumerate(game.heroes):
            hero_games[hero] += 1
            hero_samples[hero] += seat_sample_counts.get((game.seed, seat), 0)
    heroes_payload: list[dict[str, Any]] = []
    for hero_id in _all_hero_ids():
        hero = hero_by_id(hero_id)
        heroes_payload.append(
            {
                "hero": hero_id,
                "true_name": None if hero is None else hero.true_name,
                "games": hero_games.get(hero_id, 0),
                "samples": hero_samples.get(hero_id, 0),
                "skills": list(hero_skill_ids(hero_id)),
            }
        )
    observed_skills = set(skill_keys) | set(skill_games)
    all_skills = set(_all_skill_ids())
    skills_payload: list[dict[str, Any]] = []
    for skill_id in sorted(all_skills | observed_skills):
        skills_payload.append(
            {
                "skill": skill_id,
                "samples": skill_samples.get(skill_id, 0),
                "games": skill_games.get(skill_id, 0),
                "keys": sorted(skill_keys.get(skill_id, ())),
                "known": skill_id in all_skills,
            }
        )
    return {
        "keys": keys_payload,
        "heroes": heroes_payload,
        "skills": skills_payload,
        "summary": {
            "keys_seen": len(keys_payload),
            "keys_with_fitted": sum(1 for entry in keys_payload if entry["status"] == "fitted"),
            "heroes_seen": sum(1 for entry in heroes_payload if entry["games"] > 0),
            "heroes_total": len(heroes_payload),
            "skills_seen": sum(1 for entry in skills_payload if entry["games"] > 0),
            "skills_total": len(skills_payload),
        },
    }


def leakage_report(train: Dataset, dev: Dataset) -> dict[str, Any]:
    """sealed / gold / train-dev 的种子交集检查（本票只采 train / dev；0 才算过）。"""
    train_seeds = set(train.seeds()) | {entry["seed"] for entry in train.errors}
    dev_seeds = set(dev.seeds()) | {entry["seed"] for entry in dev.errors}
    sealed_seeds: set[int] = set()
    sealed_shas: dict[str, str] = {}
    for name in SEALED_BATCHES:
        batch = derive_qeval_batch(name)
        sealed_seeds.update(batch.seeds)
        sealed_shas[name] = batch.sha256
    sealed = sealed_seeds
    gold = set(derive_qeval_batch(GOLD_BATCH).seeds)
    result = {
        "sealed_sha256": sealed_shas[SEALED_BATCH],
        "sealed_batches": sealed_shas,
        "gold_sha256": derive_qeval_batch(GOLD_BATCH).sha256,
        "train_sealed_overlap": len(train_seeds & sealed),
        "train_gold_overlap": len(train_seeds & gold),
        "dev_sealed_overlap": len(dev_seeds & sealed),
        "dev_gold_overlap": len(dev_seeds & gold),
        "train_dev_overlap": len(train_seeds & dev_seeds),
    }
    result["ok"] = all(
        value == 0
        for key, value in result.items()
        if key.endswith("_overlap")
    )
    return result


# ---------------------------------------------------------------------------
# 拟合：行为 Q（logistic） + 锚 / 橡皮筋
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Design:
    """稀疏设计矩阵（CSR，Python 列表；numpy 后端在拟合时转换一次）。"""

    keys: tuple[str, ...]
    indptr: tuple[int, ...]
    indices: tuple[int, ...]
    values: tuple[float, ...]
    labels: tuple[int, ...]


@dataclass(frozen=True)
class FitResult:
    """一次行为 Q 拟合的原始读数（浮点权重 + 量化权重）。"""

    keys: tuple[str, ...]
    weights: Mapping[str, float]
    intercept: float
    temperature: float
    lambda_weight: float
    intercept_lambda: float
    objective: float
    iterations: int
    converged: bool
    gradient_norm: float
    gradient_norm_scaled: float
    backend: str
    samples: int
    rows: tuple[tuple[str, int], ...]
    intercept_milli: int


def _build_design(samples: Sequence[Sample], keys: Sequence[str]) -> Design:
    index = {key: position for position, key in enumerate(keys)}
    indptr: list[int] = [0]
    indices: list[int] = []
    values: list[float] = []
    labels: list[int] = []
    for sample in samples:
        labels.append(sample.y)
        for key, value in sample.features.items():
            position = index.get(key)
            if position is None:
                raise QEvalError(f"样本里有设计矩阵之外的特征键：{key!r}")
            indices.append(position)
            values.append(float(value))
        indptr.append(len(indices))
    return Design(
        keys=tuple(keys),
        indptr=tuple(indptr),
        indices=tuple(indices),
        values=tuple(values),
        labels=tuple(labels),
    )


def _sigmoid(value: float) -> float:
    if value >= 0.0:
        z = math.exp(-value)
        return 1.0 / (1.0 + z)
    z = math.exp(value)
    return z / (1.0 + z)


def _softplus(value: float) -> float:
    if value > 0.0:
        return value + math.log1p(math.exp(-value))
    return math.log1p(math.exp(value))


def _objective_gradient_python(
    params: Sequence[float],
    design: Design,
    anchors: Sequence[float],
    *,
    temperature: float,
    lambda_weight: float,
    intercept_lambda: float,
) -> tuple[float, list[float]]:
    """和式 NLL + ``λ·Σ(w − anchor)²`` + 截距先验的纯 Python 目标 / 梯度。"""
    dimension = len(design.keys)
    weights = params[:dimension]
    intercept = params[dimension]
    gradient = [0.0] * (dimension + 1)
    total = 0.0
    indptr = design.indptr
    indices = design.indices
    values = design.values
    for row in range(len(design.labels)):
        start, end = indptr[row], indptr[row + 1]
        score = intercept
        for position in range(start, end):
            score += weights[indices[position]] * values[position]
        logit = score / temperature
        label = design.labels[row]
        total += _softplus(logit) - label * logit
        residual = (_sigmoid(logit) - label) / temperature
        for position in range(start, end):
            gradient[indices[position]] += values[position] * residual
        gradient[dimension] += residual
    for key_index in range(dimension):
        difference = weights[key_index] - anchors[key_index]
        total += lambda_weight * difference * difference
        gradient[key_index] += 2.0 * lambda_weight * difference
    total += intercept_lambda * intercept * intercept
    gradient[dimension] += 2.0 * intercept_lambda * intercept
    return total, gradient


def _dot(left: Sequence[float], right: Sequence[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


def _lbfgs(
    objective_gradient: Any,
    start: Sequence[float],
    *,
    max_iterations: int,
    memory: int = 10,
    tolerance: float = 1e-4,
) -> tuple[list[float], float, list[float], int, bool]:
    """确定性的 L-BFGS（Armijo 回溯线搜索；无随机、无时钟）。"""
    x = [float(value) for value in start]
    value, gradient = objective_gradient(x)
    history_s: list[list[float]] = []
    history_y: list[list[float]] = []
    history_rho: list[float] = []
    iterations = 0
    converged = False
    for iterations in range(1, max_iterations + 1):
        if max((abs(item) for item in gradient), default=0.0) <= tolerance:
            converged = True
            iterations -= 1
            break
        q = list(gradient)
        alphas: list[float] = []
        for s, y, rho in zip(
            reversed(history_s), reversed(history_y), reversed(history_rho), strict=True
        ):
            alpha = rho * _dot(s, q)
            alphas.append(alpha)
            q = [qi - alpha * yi for qi, yi in zip(q, y, strict=True)]
        if history_s:
            sy = _dot(history_s[-1], history_y[-1])
            yy = _dot(history_y[-1], history_y[-1])
            gamma = sy / yy if yy > 0.0 else 1.0
        else:
            gamma = 1.0
        r = [gamma * qi for qi in q]
        for (s, y, rho), alpha in zip(
            zip(history_s, history_y, history_rho, strict=True), reversed(alphas), strict=True
        ):
            beta = rho * _dot(y, r)
            r = [ri + si * (alpha - beta) for ri, si in zip(r, s, strict=True)]
        direction = [-ri for ri in r]
        slope = _dot(gradient, direction)
        if slope >= 0.0:
            direction = [-gi for gi in gradient]
            slope = _dot(gradient, direction)
            history_s.clear()
            history_y.clear()
            history_rho.clear()
        step = 1.0
        accepted = False
        new_x = x
        new_value = value
        new_gradient = gradient
        for _ in range(40):
            candidate = [xi + step * di for xi, di in zip(x, direction, strict=True)]
            candidate_value, candidate_gradient = objective_gradient(candidate)
            if candidate_value <= value + 1e-4 * step * slope:
                accepted = True
                new_x = candidate
                new_value = candidate_value
                new_gradient = candidate_gradient
                break
            step *= 0.5
        if not accepted:
            break
        s = [nx - ox for nx, ox in zip(new_x, x, strict=True)]
        y = [ng - og for ng, og in zip(new_gradient, gradient, strict=True)]
        sy = _dot(s, y)
        if sy > 1e-12:
            if len(history_s) == memory:
                history_s.pop(0)
                history_y.pop(0)
                history_rho.pop(0)
            history_s.append(s)
            history_y.append(y)
            history_rho.append(1.0 / sy)
        x, value, gradient = new_x, new_value, new_gradient
    else:
        iterations = max_iterations
    return x, value, gradient, iterations, converged


def __lazy_numpy() -> Any | None:  # pragma: no cover - 仅训练 venv 有 numpy
    try:
        import numpy as np
    except ImportError:
        return None
    return np


def _preconditioner_scales(
    design: Design,
    *,
    start: Sequence[float],
    temperature: float,
    lambda_weight: float,
    intercept_lambda: float,
    np: Any | None,
) -> list[float]:
    """对角预条件：``scale_j = 1/sqrt(H_jj)``（在当前点的 Fisher 对角 + 2λ）。

    6422 个键里大量罕见键与高价特征的值域差几个数量级，裸 L-BFGS 在 300 步内不收敛；
    按对角 Hessian 缩放变量（**不改模型公式**）把条件数拉回同一量级。
    """
    dimension = len(design.keys)
    weights = [float(value) for value in start[:dimension]]
    intercept = float(start[dimension])
    if np is not None:
        indptr = np.asarray(design.indptr, dtype=np.int64)
        indices = np.asarray(design.indices, dtype=np.int64)
        values = np.asarray(design.values, dtype=np.float64)
        counts = np.diff(indptr)
        rows = np.repeat(np.arange(len(design.labels), dtype=np.int64), counts)
        row_scores = np.bincount(
            rows,
            weights=values * np.asarray(weights, dtype=np.float64)[indices],
            minlength=len(design.labels),
        )
        logits = (row_scores + intercept) / temperature
        probabilities = 1.0 / (1.0 + np.exp(-np.clip(logits, -700.0, 700.0)))
        curvature = probabilities * (1.0 - probabilities) / (temperature * temperature)
        diagonal = np.full(dimension + 1, 2.0 * lambda_weight, dtype=np.float64)
        diagonal[:dimension] = np.bincount(
            indices,
            weights=values * values * np.repeat(curvature, counts),
            minlength=dimension,
        ) + 2.0 * lambda_weight
        diagonal[dimension] = float(np.sum(curvature)) + 2.0 * intercept_lambda
        return [1.0 / math.sqrt(max(float(value), 1e-12)) for value in diagonal]
    diagonal = [2.0 * lambda_weight] * (dimension + 1)
    diagonal[dimension] = 2.0 * intercept_lambda
    indptr = design.indptr
    indices = design.indices
    values = design.values
    for row in range(len(design.labels)):
        score = intercept
        for position in range(indptr[row], indptr[row + 1]):
            score += weights[indices[position]] * values[position]
        logit = score / temperature
        probability = _sigmoid(logit)
        curvature = probability * (1.0 - probability) / (temperature * temperature)
        for position in range(indptr[row], indptr[row + 1]):
            index = indices[position]
            diagonal[index] += curvature * values[position] * values[position]
        diagonal[dimension] += curvature
    return [1.0 / math.sqrt(max(value, 1e-12)) for value in diagonal]


def _fit_design(
    design: Design,
    anchors: Sequence[float],
    *,
    lambda_weight: float,
    intercept_lambda: float,
    temperature: float,
    max_iterations: int,
    tolerance: float,
    start: Sequence[float] | None = None,
    use_numpy: bool | None = None,
) -> FitResult:
    """在一个稀疏设计矩阵上拟合行为 Q；返回原始 + 量化权重。"""
    if not temperature > 0.0:
        raise QEvalError(f"Q 温度必须 > 0，得到 {temperature!r}")
    if not lambda_weight >= 0.0 or not intercept_lambda >= 0.0:
        raise QEvalError("lambda 必须非负")
    if not design.keys:
        raise QEvalError("没有可拟合的特征键（空样本？）")
    anchors_list = [float(value) for value in anchors]
    if len(anchors_list) != len(design.keys):
        raise QEvalError("锚表长度与键数不一致")
    dimension = len(design.keys)
    if start is None:
        x0 = anchors_list + [0.0]
    else:
        x0 = [float(value) for value in start]
        if len(x0) != dimension + 1:
            raise QEvalError(f"初值长度 {len(x0)} 与参数数 {dimension + 1} 不一致")
    np = __lazy_numpy() if use_numpy is not False else None
    if np is not None:
        indptr = np.asarray(design.indptr, dtype=np.int64)
        indices = np.asarray(design.indices, dtype=np.int64)
        values = np.asarray(design.values, dtype=np.float64)
        labels = np.asarray(design.labels, dtype=np.float64)
        anchors_np = np.asarray(anchors_list, dtype=np.float64)
        counts = np.diff(indptr)
        rows = np.repeat(np.arange(len(design.labels), dtype=np.int64), counts)

        def numpy_objective_gradient(params: Sequence[float]) -> tuple[float, list[float]]:
            weights = np.asarray(params[:dimension], dtype=np.float64)
            intercept = float(params[dimension])
            row_scores = np.bincount(
                rows, weights=values * weights[indices], minlength=len(design.labels)
            )
            logits = (row_scores + intercept) / temperature
            total = float(
                np.sum(np.logaddexp(0.0, logits) - labels * logits)
                + lambda_weight * np.sum((weights - anchors_np) ** 2)
                + intercept_lambda * intercept * intercept
            )
            probabilities = 1.0 / (1.0 + np.exp(-np.clip(logits, -700.0, 700.0)))
            residual = (probabilities - labels) / temperature
            gradient_w = np.bincount(
                indices,
                weights=values * np.repeat(residual, counts),
                minlength=dimension,
            ) + 2.0 * lambda_weight * (weights - anchors_np)
            gradient_b = float(np.sum(residual)) + 2.0 * intercept_lambda * intercept
            gradient = np.empty(dimension + 1, dtype=np.float64)
            gradient[:dimension] = gradient_w
            gradient[dimension] = gradient_b
            return total, gradient.tolist()

        objective_gradient = numpy_objective_gradient
        backend = f"numpy {np.__version__}"
    else:

        def python_objective_gradient(params: Sequence[float]) -> tuple[float, list[float]]:
            return _objective_gradient_python(
                params,
                design,
                anchors_list,
                temperature=temperature,
                lambda_weight=lambda_weight,
                intercept_lambda=intercept_lambda,
            )

        objective_gradient = python_objective_gradient
        backend = "python"
    scales = _preconditioner_scales(
        design,
        start=x0,
        temperature=temperature,
        lambda_weight=lambda_weight,
        intercept_lambda=intercept_lambda,
        np=np,
    )
    scaled_start = [x0[index] / scales[index] for index in range(dimension + 1)]

    def scaled_objective_gradient(scaled: Sequence[float]) -> tuple[float, list[float]]:
        params = [scaled[index] * scales[index] for index in range(dimension + 1)]
        value, gradient = objective_gradient(params)
        return value, [gradient[index] * scales[index] for index in range(dimension + 1)]

    scaled_params, objective, scaled_gradient, iterations, _ = _lbfgs(
        scaled_objective_gradient,
        scaled_start,
        max_iterations=max_iterations,
        tolerance=tolerance,
    )
    params = [scaled_params[index] * scales[index] for index in range(dimension + 1)]
    gradient = [scaled_gradient[index] / scales[index] for index in range(dimension + 1)]
    gradient_norm = max((abs(item) for item in gradient), default=0.0)
    gradient_norm_scaled = max((abs(item) for item in scaled_gradient), default=0.0)
    converged = gradient_norm_scaled <= tolerance
    weights = {key: float(params[position]) for position, key in enumerate(design.keys)}
    intercept = float(params[dimension])
    rows_payload = tuple(
        (key, int(round(weights[key] * Q_WEIGHT_SCALE))) for key in design.keys
    )
    return FitResult(
        keys=design.keys,
        weights=weights,
        intercept=intercept,
        temperature=temperature,
        lambda_weight=lambda_weight,
        intercept_lambda=intercept_lambda,
        objective=objective,
        iterations=iterations,
        converged=converged,
        gradient_norm=gradient_norm,
        gradient_norm_scaled=gradient_norm_scaled,
        backend=backend,
        samples=len(design.labels),
        rows=rows_payload,
        intercept_milli=int(round(intercept * Q_WEIGHT_SCALE)),
    )


def fit_behavior_q(
    dataset: Dataset,
    *,
    lambda_weight: float,
    temperature: float = Q_TEMPERATURE,
    intercept_lambda: float = INTERCEPT_LAMBDA,
    max_iterations: int = 300,
    tolerance: float = 1e-4,
    start: Sequence[float] | None = None,
    use_numpy: bool | None = None,
) -> FitResult:
    """在 ``dataset`` 的**被选动作样本**上拟合行为 Q（只读样本自带特征 + 终局标签）。"""
    keys = dataset.all_keys()
    design = _build_design(dataset.samples, keys)
    anchors = [q_anchor(key) for key in keys]
    return _fit_design(
        design,
        anchors,
        lambda_weight=lambda_weight,
        intercept_lambda=intercept_lambda,
        temperature=temperature,
        max_iterations=max_iterations,
        tolerance=tolerance,
        start=start,
        use_numpy=use_numpy,
    )


def quantize(fit: FitResult) -> tuple[tuple[tuple[str, int], ...], int]:
    """整数权重行（按字典序）与截距（milli）。"""
    return fit.rows, fit.intercept_milli


# ---------------------------------------------------------------------------
# 校准读数（dev 留出：log loss / Brier / ECE vs 恒先验）
# ---------------------------------------------------------------------------


def _log_loss(probs: Sequence[float], labels: Sequence[int]) -> float:
    if not probs:
        raise QEvalError("空样本无法算 log loss")
    total = 0.0
    for probability, label in zip(probs, labels, strict=True):
        clipped = min(max(probability, 1e-12), 1.0 - 1e-12)
        total -= math.log(clipped) if label else math.log(1.0 - clipped)
    return total / len(probs)


def _brier(probs: Sequence[float], labels: Sequence[int]) -> float:
    total = sum(
        (probability - label) ** 2
        for probability, label in zip(probs, labels, strict=True)
    )
    return total / len(probs)


def _ece(
    probs: Sequence[float], labels: Sequence[int], *, bins: int = 10
) -> tuple[float, list[dict[str, Any]]]:
    counts = [0] * bins
    probability_sum = [0.0] * bins
    positive_sum = [0] * bins
    for probability, label in zip(probs, labels, strict=True):
        bucket = min(int(probability * bins), bins - 1)
        if bucket < 0:
            bucket = 0
        counts[bucket] += 1
        probability_sum[bucket] += probability
        positive_sum[bucket] += label
    total = len(probs)
    ece = 0.0
    reliability: list[dict[str, Any]] = []
    for bucket, count in enumerate(counts):
        if count:
            mean_probability = probability_sum[bucket] / count
            mean_label = positive_sum[bucket] / count
            ece += count / total * abs(mean_probability - mean_label)
            reliability.append(
                {
                    "lo": bucket / bins,
                    "hi": (bucket + 1) / bins,
                    "count": count,
                    "mean_probability": mean_probability,
                    "mean_label": mean_label,
                }
            )
    return ece, reliability


def calibration_metrics(probs: Sequence[float], labels: Sequence[int]) -> dict[str, Any]:
    """一组预测的三个读数 + 恒先验（本组 base rate）基线的三读数。"""
    if len(probs) != len(labels):
        raise QEvalError("预测数与标签数不一致")
    if not probs:
        return {
            "n": 0,
            "base_rate": None,
            "log_loss": None,
            "brier": None,
            "ece": None,
            "base_log_loss": None,
            "base_brier": None,
            "base_ece": None,
            "delta_log_loss": None,
            "delta_brier": None,
            "reliability": [],
        }
    base_rate = sum(labels) / len(labels)
    baseline = [base_rate] * len(labels)
    ece, reliability = _ece(probs, labels)
    base_ece, _ = _ece(baseline, labels)
    log_loss = _log_loss(probs, labels)
    brier = _brier(probs, labels)
    base_log_loss = _log_loss(baseline, labels)
    base_brier = _brier(baseline, labels)
    return {
        "n": len(probs),
        "base_rate": base_rate,
        "log_loss": log_loss,
        "brier": brier,
        "ece": ece,
        "base_log_loss": base_log_loss,
        "base_brier": base_brier,
        "base_ece": base_ece,
        "delta_log_loss": base_log_loss - log_loss,
        "delta_brier": base_brier - brier,
        "reliability": reliability,
    }


def predict_probs(
    dataset: Dataset,
    weight_map: Mapping[str, float],
    *,
    intercept: float,
    temperature: float,
) -> list[float]:
    """对每个样本（只含被选动作特征）算 Q 概率。"""
    outputs: list[float] = []
    for sample in dataset.samples:
        score = intercept
        for key, value in sample.features.items():
            try:
                weight = weight_map[key]
            except KeyError as error:  # pragma: no cover - 权重表必须覆盖并集
                raise QEvalError(f"权重表缺键 {key!r}（先构造含锚的并集权重表）") from error
            score += weight * value
        outputs.append(_sigmoid(score / temperature))
    return outputs


def evaluate_dataset(
    dataset: Dataset,
    weight_map: Mapping[str, float],
    *,
    intercept: float,
    temperature: float,
) -> dict[str, Any]:
    """按全体 + 地主 / 农民分组给校准读数（恒先验基线按各自组内 base rate）。"""
    probs = predict_probs(
        dataset, weight_map, intercept=intercept, temperature=temperature
    )
    labels = [sample.y for sample in dataset.samples]
    roles = [sample.role for sample in dataset.samples]
    slices = {
        "overall": calibration_metrics(probs, labels),
        "landlord": calibration_metrics(
            [p for p, role in zip(probs, roles, strict=True) if role == "landlord"],
            [y for y, role in zip(labels, roles, strict=True) if role == "landlord"],
        ),
        "farmer": calibration_metrics(
            [p for p, role in zip(probs, roles, strict=True) if role == "farmer"],
            [y for y, role in zip(labels, roles, strict=True) if role == "farmer"],
        ),
    }
    return slices


# ---------------------------------------------------------------------------
# 报告 / 权重模块渲染
# ---------------------------------------------------------------------------


def _anchor_map(train: Dataset, dev: Dataset) -> dict[str, float]:
    keys = set(train.all_keys()) | set(dev.all_keys())
    return {key: q_anchor(key) for key in keys}


def _weight_map(
    anchors: Mapping[str, float], rows: Sequence[tuple[str, int]]
) -> dict[str, float]:
    weights = dict(anchors)
    for key, value in rows:
        weights[key] = value / Q_WEIGHT_SCALE
    return weights


def _dataset_summary(dataset: Dataset) -> dict[str, Any]:
    header = dataset.header
    path = dataset.path
    labels = [sample.y for sample in dataset.samples]
    policies = Counter(
        policy for game in dataset.games for policy in game.policies
    )
    return {
        "batch": header["batch"],
        "deals": header["deals"],
        "batch_deals": header["batch_deals"],
        "partial": header["partial"],
        "games": len(dataset.games),
        "samples": len(dataset.samples),
        "errors": list(dataset.errors),
        "complete": (not header["partial"]) and not dataset.errors,
        "seed_sha256": header["seed_sha256"],
        "batch_sha256": header["batch_sha256"],
        "random_seats": header["random_seats"],
        "random_seat_rate": header["random_seat_rate"],
        "random_seat_count": policies.get("random", 0),
        "random_seat_fraction": (
            policies.get("random", 0) / (len(dataset.games) * PLAYERS)
            if dataset.games
            else 0.0
        ),
        "positive": sum(labels),
        "negative": len(labels) - sum(labels),
        "file": None if path is None else str(path),
        "file_sha256": None if path is None else _file_sha256(path),
    }


def run_fit(
    train_path: Path,
    dev_path: Path,
    *,
    lambda_grid: Sequence[float] = LAMBDA_GRID,
    temperature: float = Q_TEMPERATURE,
    intercept_lambda: float = INTERCEPT_LAMBDA,
    max_iterations: int = 300,
    tolerance: float = 1e-4,
    use_numpy: bool | None = None,
    require_full: bool = True,
    allow_errors: bool = False,
) -> dict[str, Any]:
    """读 train / dev → λ 网格拟合 + dev 选择 → ``q-eval-v1`` 草稿报告（纯数据）。"""
    if not lambda_grid:
        raise QEvalError("λ 网格不能为空")
    values = [float(value) for value in lambda_grid]
    if any(value < 0.0 for value in values):
        raise QEvalError("λ 必须非负")
    train = load_samples(train_path)
    dev = load_samples(dev_path)
    if train.header["batch"] != TRAIN_BATCH:
        raise QEvalError(f"--train 必须是 {TRAIN_BATCH}，得到 {train.header['batch']!r}")
    if dev.header["batch"] != DEV_BATCH:
        raise QEvalError(f"--dev 必须是 {DEV_BATCH}，得到 {dev.header['batch']!r}")
    for name, dataset in (("train", train), ("dev", dev)):
        if dataset.errors and not allow_errors:
            raise QEvalError(
                f"{name} 有失败的局：{list(dataset.errors)[:3]}"
                "（草稿可用 --allow-errors；失败种子不得写成通过）"
            )
        if not dataset.samples:
            raise QEvalError(f"{name} 一个询问样本都没有")
        if require_full and dataset.header["partial"]:
            raise QEvalError(
                f"{name} 是 partial 批（deals={dataset.header['deals']} / "
                f"{dataset.header['batch_deals']}）；正式拟合要整批（小步请 --allow-partial）"
            )
    leak = leakage_report(train, dev)
    if not leak["ok"]:
        raise QEvalError(f"种子泄漏检查失败：{leak}")
    train_keys = train.all_keys()
    anchors = _anchor_map(train, dev)
    design = _build_design(train.samples, train_keys)
    anchor_vector = [anchors[key] for key in train_keys]
    ordered_lambdas = sorted(values, reverse=True)
    selection: list[dict[str, Any]] = []
    best: dict[str, Any] | None = None
    warm_start: list[float] | None = None
    for lambda_weight in ordered_lambdas:
        fit = _fit_design(
            design,
            anchor_vector,
            lambda_weight=lambda_weight,
            intercept_lambda=intercept_lambda,
            temperature=temperature,
            max_iterations=max_iterations,
            tolerance=tolerance,
            start=warm_start,
            use_numpy=use_numpy,
        )
        warm_start = [fit.weights[key] for key in fit.keys] + [fit.intercept]
        weight_map = _weight_map(anchors, fit.rows)
        dev_metrics = evaluate_dataset(
            dev,
            weight_map,
            intercept=fit.intercept_milli / Q_WEIGHT_SCALE,
            temperature=temperature,
        )["overall"]
        entry = {
            "lambda": float(lambda_weight),
            "objective": fit.objective,
            "iterations": fit.iterations,
            "converged": fit.converged,
            "gradient_norm": fit.gradient_norm,
            "gradient_norm_scaled": fit.gradient_norm_scaled,
            "backend": fit.backend,
            "dev_log_loss": dev_metrics["log_loss"],
            "dev_brier": dev_metrics["brier"],
            "dev_ece": dev_metrics["ece"],
            "dev_base_log_loss": dev_metrics["base_log_loss"],
            "dev_delta_log_loss": dev_metrics["delta_log_loss"],
            "dev_delta_brier": dev_metrics["delta_brier"],
        }
        selection.append(entry)
        key = (dev_metrics["log_loss"], -float(lambda_weight))
        if best is None or key < best["key"]:
            best = {"key": key, "entry": entry, "fit": fit, "weight_map": weight_map}
    if best is None:  # pragma: no cover - λ 网格非空，循环至少跑一次
        raise QEvalError("λ 网格没有产生任何拟合结果")
    best_fit: FitResult = best["fit"]
    best_entry = best["entry"]
    best_weight_map = best["weight_map"]
    best_intercept = best_fit.intercept_milli / Q_WEIGHT_SCALE
    calibration = {
        "train": evaluate_dataset(
            train,
            best_weight_map,
            intercept=best_intercept,
            temperature=temperature,
        ),
        "dev": evaluate_dataset(
            dev,
            best_weight_map,
            intercept=best_intercept,
            temperature=temperature,
        ),
    }
    coverage = coverage_report(train, weights=best_weight_map)
    dev_only_keys = sorted(set(dev.all_keys()) - set(train_keys))
    coverage["dev_only_keys"] = dev_only_keys
    selection.sort(key=lambda entry: entry["lambda"])
    train_summary = _dataset_summary(train)
    dev_summary = _dataset_summary(dev)
    complete = bool(train_summary["complete"] and dev_summary["complete"])
    notes = [
        "q-eval-v1 草稿：权重未冻结，门 1 由票 07 交用户签。",
        "拟合只用 qeval-train-1 的被选动作样本；qeval-dev-1 只做 λ 选择与校准，不参与拟合。",
        "sealed / gold 种子未进入训练或校准（见 leakage）。",
    ]
    if not complete:
        notes.append(
            "**不完整草稿**：train 有失败种子或 partial 批（games="
            f"{train_summary['games']}/{train_summary['batch_deals']}，"
            f"errors={len(train_summary['errors'])}，partial={train_summary['partial']}）；"
            "失败种子必须在报告里点名，修好后重采 / 重拟合，不计为完整 pilot 读数。"
        )
    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "version": VERSION,
        "status": "draft",
        "complete": complete,
        "formula": Q_FORMULA,
        "generated_by": "tools/sgs_train/qeval.py",
        "reference": train.header["reference"],
        "data": {
            "train": train_summary,
            "dev": dev_summary,
        },
        "model": {
            "temperature": temperature,
            "intercept": best_intercept,
            "intercept_milli": best_fit.intercept_milli,
            "weight_scale": Q_WEIGHT_SCALE,
            "lambda": float(best_entry["lambda"]),
            "lambda_grid": sorted(float(value) for value in values),
            "intercept_lambda": intercept_lambda,
            "keys_seen": len(train_keys),
            "keys_fitted": len(best_fit.rows),
            "samples": best_fit.samples,
            "games": len(train.games),
            "optimizer": {
                "backend": best_fit.backend,
                "objective": best_fit.objective,
                "iterations": best_fit.iterations,
                "converged": best_fit.converged,
                "gradient_norm": best_fit.gradient_norm,
                "gradient_norm_scaled": best_fit.gradient_norm_scaled,
                "max_iterations": max_iterations,
                "tolerance": tolerance,
            },
        },
        "selection": selection,
        "calibration": calibration,
        "coverage": coverage,
        "leakage": leak,
        "weights": {
            "scale": Q_WEIGHT_SCALE,
            "intercept_milli": best_fit.intercept_milli,
            "rows": [[key, value] for key, value in best_fit.rows],
        },
        "notes": notes,
    }
    source = render_weights_data(report)
    report["weights_source_sha256"] = _sha256_bytes(source.encode("utf-8"))
    return report


def _format_literal(value: Any) -> str:
    if isinstance(value, str):
        return repr(value)
    if isinstance(value, bool):
        return "True" if value else "False"
    if value is None:
        return "None"
    return repr(value)


def render_weights_data(report: Mapping[str, Any]) -> str:
    """把 ``q-eval-v1`` 草稿报告渲染成 ``tools/ai_eval/qweights_data.py``（整块源码）。"""
    model = report["model"]
    data = report["data"]["train"]
    reference = report["reference"]
    rows = [tuple(row) for row in report["weights"]["rows"]]
    if not rows:
        raise QEvalError("权重表为空，拒绝渲染")
    keys = [str(key) for key, _value in rows]
    if keys != sorted(keys) or len(set(keys)) != len(keys):
        raise QEvalError("权重行必须按字典序且不重复")
    if model["weight_scale"] != Q_WEIGHT_SCALE:
        raise QEvalError("报告的权重刻度与代码不一致")
    lines = [
        '"""Q 尺子 q-eval-v1 的拟合权重（**草稿**；由 ``tools/sgs_train/qeval.py`` 生成，不要手改）。',
        "",
        "行为 Q 拟合：``Q = sigmoid((b + Σ w·f) / T)``，T 固定 5.0、b 拟合；锚 = manifest v1。",
        f"数据：{data['batch']}（{data['games']} 局 / {data['samples']} 询问 / "
        f"失败 {len(data['errors'])} 条 / 完整 {data['complete']} / "
        f"seed sha256 {data['seed_sha256']} / 文件 sha256 {data['file_sha256']}）。",
        f"参照 commit {reference['commit']} · heuristic sha256 {reference['heuristic_sha256']} · "
        f"weights_data sha256 {reference['weights_sha256']}。",
        f"λ = {model['lambda']!r}（网格 {model['lambda_grid']!r}）· "
        f"截距 λ = {model['intercept_lambda']!r} · "
        f"最优步数 {model['optimizer']['iterations']} · 收敛 {model['optimizer']['converged']}。",
        "状态：草稿（门 1 由票 07 签）；不进决策路径。",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "__all__ = [",
        '    "Q_EVAL_V1_COMPLETE",',
        '    "Q_EVAL_V1_ERRORS",',
        '    "Q_EVAL_V1_FEATURES_SHA256",',
        '    "Q_EVAL_V1_GAMES",',
        '    "Q_EVAL_V1_HEURISTIC_SHA256",',
        '    "Q_EVAL_V1_INTERCEPT_LAMBDA",',
        '    "Q_EVAL_V1_INTERCEPT_MILLI",',
        '    "Q_EVAL_V1_LAMBDA",',
        '    "Q_EVAL_V1_MANIFEST_V1_SHA256",',
        '    "Q_EVAL_V1_NAME",',
        '    "Q_EVAL_V1_REFERENCE_COMMIT",',
        '    "Q_EVAL_V1_REFERENCE_WEIGHTS_SHA256",',
        '    "Q_EVAL_V1_ROWS",',
        '    "Q_EVAL_V1_SAMPLES",',
        '    "Q_EVAL_V1_SEED_SHA256",',
        '    "Q_EVAL_V1_STATUS",',
        '    "Q_EVAL_V1_TEMPERATURE",',
        '    "Q_WEIGHT_SCALE",',
        "]",
        "",
        f"Q_EVAL_V1_NAME = {_format_literal(VERSION)}",
        f"Q_EVAL_V1_STATUS = {_format_literal(report['status'])}",
        f"Q_WEIGHT_SCALE = {Q_WEIGHT_SCALE}",
        f"Q_EVAL_V1_TEMPERATURE = {float(model['temperature'])!r}",
        f"Q_EVAL_V1_INTERCEPT_MILLI = {int(report['weights']['intercept_milli'])}",
        f"Q_EVAL_V1_LAMBDA = {float(model['lambda'])!r}",
        f"Q_EVAL_V1_INTERCEPT_LAMBDA = {float(model['intercept_lambda'])!r}",
        f"Q_EVAL_V1_SAMPLES = {int(data['samples'])}",
        f"Q_EVAL_V1_GAMES = {int(data['games'])}",
        f"Q_EVAL_V1_ERRORS = {len(data['errors'])}",
        f"Q_EVAL_V1_COMPLETE = {_format_literal(bool(data['complete']))}",
        f"Q_EVAL_V1_SEED_SHA256 = {_format_literal(data['seed_sha256'])}",
        f"Q_EVAL_V1_REFERENCE_COMMIT = {_format_literal(reference['commit'])}",
        f"Q_EVAL_V1_HEURISTIC_SHA256 = {_format_literal(reference['heuristic_sha256'])}",
        f"Q_EVAL_V1_REFERENCE_WEIGHTS_SHA256 = {_format_literal(reference['weights_sha256'])}",
        f"Q_EVAL_V1_FEATURES_SHA256 = {_format_literal(reference.get('features_sha256'))}",
        f"Q_EVAL_V1_MANIFEST_V1_SHA256 = {_format_literal(reference.get('manifest_v1_sha256'))}",
        "",
        "Q_EVAL_V1_ROWS: tuple[tuple[str, int], ...] = (",
    ]
    lines.extend(f"    ({key!r}, {int(value)})," for key, value in rows)
    lines.append(")")
    lines.append("")
    return "\n".join(lines)


def _calibration_table(slices: Mapping[str, Any]) -> list[str]:
    lines = [
        "| 切片 | n | 正例率 | log loss | Brier | ECE | "
        "恒先验 log loss | 恒先验 Brier | Δ log loss | Δ Brier |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name in ("overall", "landlord", "farmer"):
        entry = slices[name]
        if not entry["n"]:
            lines.append(f"| {name} | 0 | — | — | — | — | — | — | — | — |")
            continue
        lines.append(
            f"| {name} | {entry['n']} | {entry['base_rate']:.4f} | "
            f"{entry['log_loss']:.4f} | {entry['brier']:.4f} | {entry['ece']:.4f} | "
            f"{entry['base_log_loss']:.4f} | {entry['base_brier']:.4f} | "
            f"{entry['delta_log_loss']:+.4f} | {entry['delta_brier']:+.4f} |"
        )
    return lines


def _coverage_tables(report: Mapping[str, Any], *, full: bool) -> list[str]:
    coverage = report["coverage"]
    summary = coverage["summary"]
    lines = [
        f"- 特征键：出现 **{summary['keys_seen']}** 个（已拟合 {summary['keys_with_fitted']}）",
        f"- 技能版本：出现 **{summary['heroes_seen']} / {summary['heroes_total']}**",
        f"- 技能：出现 **{summary['skills_seen']} / {summary['skills_total']}**",
    ]
    if not full:
        return lines
    heroes = coverage["heroes"]
    lines.extend(
        [
            "",
            "### 技能版本覆盖（全部启用版本）",
            "",
            "| 武将版本 | 真名 | 对局 | 询问 |",
            "|---|---|---|---|",
        ]
    )
    for entry in heroes:
        lines.append(
            f"| {entry['hero']} | {entry['true_name'] or ''} | "
            f"{entry['games']} | {entry['samples']} |"
        )
    skills = coverage["skills"]
    lines.extend(
        [
            "",
            "### 技能覆盖（全部登记技能）",
            "",
            "| 技能 | 询问 | 对局 | 键 |",
            "|---|---|---|---|",
        ]
    )
    for entry in skills:
        keys = "、".join(entry["keys"]) if entry["keys"] else "—"
        lines.append(
            f"| {entry['skill']} | {entry['samples']} | {entry['games']} | {keys} |"
        )
    return lines


def render_summary_md(report: Mapping[str, Any]) -> str:
    """``q-eval-v1`` 草稿的可读摘要（门 1 前的阅读稿；全量在 JSON）。"""
    data = report["data"]
    model = report["model"]
    lines = [
        "# q-eval-v1 草稿报告（ai-qeval 票 04）",
        "",
        f"- 状态：**{report['status']}**（未冻结；门 1 由票 07 交用户签）；"
        f"完整 = **{bool(report.get('complete', True))}**",
        f"- 参照 commit：`{report['reference']['commit']}`",
        f"- heuristic sha256：`{report['reference']['heuristic_sha256']}`",
        f"- weights_data sha256：`{report['reference']['weights_sha256']}`",
        f"- 训练批：`{data['train']['batch']}`（{data['train']['games']}/{data['train']['deals']} 局，"
        f"{data['train']['samples']} 询问，partial={data['train']['partial']}，"
        f"errors={len(data['train']['errors'])}，complete={data['train']['complete']}，"
        f"随机席位 {data['train']['random_seat_count']} / "
        f"{data['train']['games'] * PLAYERS} = {data['train']['random_seat_fraction']:.1%}）",
        f"- 校准批：`{data['dev']['batch']}`（{data['dev']['games']}/{data['dev']['deals']} 局，"
        f"{data['dev']['samples']} 询问，errors={len(data['dev']['errors'])}）",
        f"- 模型：`{report['formula']}`；T = {model['temperature']}；"
        f"λ = {model['lambda']}（网格 {model['lambda_grid']}）；"
        f"截距 b = {model['intercept']:.6f}；键 {model['keys_seen']} 个",
        f"- 优化：backend={model['optimizer']['backend']}，迭代 {model['optimizer']['iterations']}，"
        f"收敛 {model['optimizer']['converged']}，"
        f"梯度范数 {model['optimizer']['gradient_norm']:.3e}"
        f"（预条件后 {model['optimizer'].get('gradient_norm_scaled', 0.0):.3e}）",
        "",
    ]
    failed = list(data["train"]["errors"]) + list(data["dev"]["errors"])
    if failed:
        lines.extend(["## 失败种子（不得写成通过）", ""])
        lines.extend(f"- `{entry['seed']}`：{entry['error']}" for entry in failed)
        lines.append("")
    lines.extend(
        [
            "## 校准（留出批 qeval-dev-1）",
            "",
        ]
    )
    lines.extend(_calibration_table(report["calibration"]["dev"]))
    lines.extend(
        [
            "",
            "## λ 选择（dev 上按 log loss）",
            "",
            "| λ | dev log loss | dev Brier | dev ECE | Δ log loss vs 恒先验 | 迭代 | 收敛 |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for entry in report["selection"]:
        lines.append(
            f"| {entry['lambda']} | {entry['dev_log_loss']:.4f} | {entry['dev_brier']:.4f} | "
            f"{entry['dev_ece']:.4f} | {entry['dev_delta_log_loss']:+.4f} | "
            f"{entry['iterations']} | {entry['converged']} |"
        )
    lines.extend(
        [
            "",
            "## 覆盖（qeval-train-1，全量见 JSON / 覆盖报告）",
            "",
            *_coverage_tables(report, full=False),
            "",
            "## 泄漏检查",
            "",
            f"- sealed / gold / train-dev 交集：`{report['leakage']}`",
            "",
            "## 注",
            "",
        ]
    )
    lines.extend(f"- {note}" for note in report["notes"])
    lines.append("")
    return "\n".join(lines)


def render_coverage_md(report: Mapping[str, Any]) -> str:
    """覆盖报告（技能版本 / 技能 / 特征键全表）。"""
    lines = [
        "# q-eval-v1 覆盖报告（qeval-train-1）",
        "",
        f"批次：`{report['data']['train']['batch']}` · "
        f"{report['data']['train']['games']} 局 / {report['data']['train']['samples']} 询问 · "
        f"seed sha256 `{report['data']['train']['seed_sha256']}`",
        "",
        *_coverage_tables(report, full=True),
        "",
        "### 特征键覆盖（全部出现过的键）",
        "",
        "| 键 | 样本 | 对局 | 锚 | 拟合 | Δ | 状态 |",
        "|---|---|---|---|---|---|---|",
    ]
    for entry in sorted(
        report["coverage"]["keys"], key=lambda item: (item["samples"], item["key"])
    ):
        fitted = "—" if entry["fitted"] is None else f"{entry['fitted']:.3f}"
        delta = "—" if entry["delta"] is None else f"{entry['delta']:+.3f}"
        lines.append(
            f"| {entry['key']} | {entry['samples']} | {entry['games']} | "
            f"{entry['anchor']:.3f} | {fitted} | {delta} | {entry['status']} |"
        )
    dev_only = report["coverage"].get("dev_only_keys", [])
    if dev_only:
        lines.extend(["", "### 只在 dev 出现（拟合表没有，回落锚）", ""])
        lines.extend(f"- {key}" for key in dev_only)
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sgs_train.qeval", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    collect = sub.add_parser("collect", help="跑一个已登记的命名批并写 jsonl.gz（仓内 .venv）。")
    collect.add_argument(
        "--batch", required=True, help="qeval-train-1 / qeval-dev-1 / vval-1（已登记批）"
    )
    collect.add_argument("--out", type=Path, required=True)
    collect.add_argument(
        "--limit", type=int, default=None, help="只采批内前 N 个种子（小步验证；header 标 partial）"
    )
    collect.add_argument("--workers", type=int, default=1, help="进程数 1..8（默认 1）")
    collect.add_argument(
        "--random-seats",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="混约 20%% 随机席位（缺省 = batch 是 qeval-train-1）",
    )
    collect.add_argument("--summary", type=Path, default=None)
    collect.add_argument("--quiet", action="store_true")

    fit = sub.add_parser("fit", help="拟合行为 Q + 校准 + 渲染 q-eval-v1 草稿（训练 venv）。")
    fit.add_argument("--train", type=Path, required=True)
    fit.add_argument("--dev", type=Path, required=True)
    fit.add_argument("--report", type=Path, required=True)
    fit.add_argument("--emit", type=Path, default=None, help="写整数权重模块（qweights_data.py）")
    fit.add_argument("--summary", type=Path, default=None, help="写可读摘要 markdown")
    fit.add_argument("--coverage", type=Path, default=None, help="写覆盖报告 markdown")
    fit.add_argument(
        "--lambda-grid", nargs="+", type=float, default=list(LAMBDA_GRID), help="λ 候选网格"
    )
    fit.add_argument("--temperature", type=float, default=Q_TEMPERATURE)
    fit.add_argument("--intercept-lambda", type=float, default=INTERCEPT_LAMBDA)
    fit.add_argument("--max-iterations", type=int, default=300)
    fit.add_argument("--tolerance", type=float, default=1e-4)
    fit.add_argument(
        "--allow-partial", action="store_true", help="允许 partial 批（只给小步验证；不可 --emit）"
    )
    fit.add_argument(
        "--allow-errors",
        action="store_true",
        help="允许失败种子（草稿报告如实列出；不可把失败写成通过）",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "collect":
            summary = collect_batch(
                args.batch,
                out_path=args.out,
                limit=args.limit,
                workers=args.workers,
                random_seats=args.random_seats,
                progress=not args.quiet,
            )
            text = json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True)
            print(text)
            if args.summary is not None:
                args.summary.parent.mkdir(parents=True, exist_ok=True)
                args.summary.write_text(text + "\n", encoding="utf-8")
            return 0
        report = run_fit(
            args.train,
            args.dev,
            lambda_grid=args.lambda_grid,
            temperature=args.temperature,
            intercept_lambda=args.intercept_lambda,
            max_iterations=args.max_iterations,
            tolerance=args.tolerance,
            require_full=not args.allow_partial,
            allow_errors=args.allow_errors,
        )
        text = (
            json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        )
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text, encoding="utf-8")
        summary = render_summary_md(report)
        if args.summary is not None:
            args.summary.parent.mkdir(parents=True, exist_ok=True)
            args.summary.write_text(summary, encoding="utf-8")
        if args.coverage is not None:
            args.coverage.parent.mkdir(parents=True, exist_ok=True)
            args.coverage.write_text(render_coverage_md(report), encoding="utf-8")
        if args.emit is not None:
            if report["data"]["train"]["partial"] or report["data"]["dev"]["partial"]:
                raise QEvalError("partial 批不允许 --emit 权重模块")
            if not report.get("complete", False) and not args.allow_errors:
                raise QEvalError("不完整草稿不允许 --emit 权重模块（草稿请显式 --allow-errors）")
            args.emit.parent.mkdir(parents=True, exist_ok=True)
            args.emit.write_text(render_weights_data(report), encoding="utf-8")
        print(
            json.dumps(
                {
                    "version": report["version"],
                    "status": report["status"],
                    "lambda": report["model"]["lambda"],
                    "dev": report["calibration"]["dev"]["overall"],
                    "report": str(args.report),
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
        return 0
    except QEvalError as error:
        print(f"参数 / 数据错误：{error}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())

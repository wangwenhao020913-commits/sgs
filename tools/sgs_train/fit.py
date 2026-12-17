"""离线拟合权重（`ai-view` 票 08c；spec §2.7 / §2.8）：自弈样本 → 整数权重。

**两段式**（采集贵、拟合便宜，spec §2.8）：

1. ``collect`` —— 跑自弈批，把**每个询问**的
   ``(选中候选的 B 分项, 至多 K 个其它候选的 B 分项, 阵营结局)`` 写成 ``jsonl.gz``。
   这一段必须用**仓内** ``.venv``（它要 ``import sgs``）；多进程采集，进程数 = ``--workers``。
   `ai-train` 票 06 起，``--bucket-set`` 把输出升到 **v3**（header 带 ``buckets``、每行
   带询问级桶 token ``u``）；``--weights-ref`` 用 ai_eval 的**版本玩家**重采旧 seeds
   （同一策略才谈得上"只补元数据"）。两者缺省 = v2 / 主树，旧命令逐字节同口径。
2. ``fit`` —— 读样本、拟合、量化成**整数**、打印 ``weights_data.py`` 的整块源码。这一段用
   **训练 venv**（numpy；§2.8 的常设约束：训练栈不进 ``SGS/.venv``）：仓库外那个
   ``../.venv-train``，命令见票面。

**拟合目标**（票 08c：成对偏好 / 行为克隆；`ai-train` 票 01 加三个旋钮）：

    minimize  Σ_pairs w_pair·softplus(−S·(s_chosen − s_alt)) + λ_B·Σ(w − anchor)²
    s.t.      ‖w − anchor‖∞ ≤ ε

- 每一对是**同一次询问**里的"选中动作 vs 另一个候选"：**选中动作恒为被偏好的一方**
  （行为克隆），``S`` = 样本里**选中候选分的中位数**（08b 的同一口径）。``w = 1`` 必须读出
  "手写价"，故目标量纲取分数本身，而不是 ±1（理由见 08b 的模块 docstring）。
- **结局只作样本权重**（票 01）：``w_pair`` = 1.0（该座位所在方胜）/ ``lose_weight``（负）。
  ``lose_weight = 1.0``（默认）就是 08c 的等权读数；``0.0`` = 只用胜方 pair。样本表里每局的
  ``y = ±1``（采集口径不变）只在这里被读，**不进** softplus 的方向位。
- **主正则 = 信任域**（票 01）：λ 锚先验保留，但每次 Newton 步把 ``w`` 投影到
  ``[anchor − ε, anchor + ε]``（贴界键只许朝域内走，其余键在自由集上重解 Newton），
  Armijo 线搜索走投影后的可行方向；收敛判据在 ``ε > 0`` 时取投影梯度（KKT 残差）。
  ``ε = 0``（默认）= 关闭，逐字节复现 08c 的落仓权重。
- **按局切分**（票 01）：``valid = seed % valid_mod == 0``；``valid_mod = 0``（默认）不切分。
  拟合只用 train，valid 只报**未加权** pair log loss 与 accuracy，不参与拟合。
- **没有截距**——只约束候选间的**差**，故 anchor = 1.0 在差尺度上天然成立，不会被结局的均值
  压平（08b 值回归的根因）。
- 其余候选**按值域截断**：每条询问只留**手写分最高**的 ``K`` 个（``--alternatives``，
  缺省 8）。选中动作永远在样本里（它可能来自 AI 自己拼的复合候选，不在 ``legal_actions``
  里——那时它仍是第 0 号候选）。
- ``anchor`` = ``sgs.agents.weights.anchor``（**同一函数**，不抄第二份）：本票只拟合 B 族
  （锚 1.0）；A / C 族沿用 08b 第一轮的值，由 ``fit --ac-report`` 从那份报告里原样搬进
  渲染结果（票 09 的输入，与决策无关）。
- 0 样本的键**不进表** ⇒ 读方回落 ``anchor``（票面"0 样本不归零"）。

**整数量化**：仓库里的表存 ``round(w × WEIGHT_SCALE)``（``WEIGHT_SCALE = 1000``），读口
除回去。整数是为了**逐字节可复现**（浮点 repr 跨平台会漂），并让"整数权重 vs 浮点参考"
这条 parity 可机械断言。

**候选矩阵**（`ai-train` 票 07）：每个 Newton 步只需要矩阵的三个动作——乘向量取分、转置乘
累加梯度、按对取候选差（Hessian）。10k 局 × 6 桶后键 492、候选 7,060,912：dense
``(候选, 键)`` float64 ≈ 27.8GB，故 :class:`CandidateMatrix` 把这三件事抽成两种表示：
:class:`DenseCandidateMatrix` 包既有 dense 矩阵（**默认路径逐位复现 ai-v14**）；
:class:`SparseCandidateMatrix` 用样本的 CSR 三件套（``np.add.reduceat`` / ``np.bincount`` /
按块物化的差矩阵）。``auto`` 规则（design-04 §5.2）：键 > :data:`DENSE_KEY_LIMIT` 或 dense
估算 > :data:`DENSE_BYTE_BUDGET` ⇒ sparse；``--matrix`` / ``--matrix-chunk`` 可显式接管，
report 记 ``matrix`` / ``nnz`` / 估算值 / 分块。矩阵类只在训练 venv 里构造（要 numpy）。

用法（采集在仓根、用仓内 venv）::

    PYTHONPATH=tools .venv/bin/python -m sgs_train.fit collect \\
        --games 4000 --players 5 --seed-start 90000 --workers 10 \\
        --out .scratch/ai-view/t08c/samples.jsonl.gz

拟合（用仓外训练 venv；numpy 只在这条命令里被 import）::

    PYTHONPATH=src:tools /home/admin2026/code/.venv-train/bin/python -m sgs_train.fit fit \\
        --samples .scratch/ai-view/t08c/samples.jsonl.gz --lambda-b 10000 \\
        --ac-report .scratch/ai-view/t08b/fit-report.json \\
        --out /tmp/weights_data.py --report .scratch/ai-view/t08c/report-1e4.json
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import multiprocessing
import statistics
import sys
import time
from array import array
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import semantic_constraints

__all__ = [
    "ALTERNATIVES",
    "AUTO_MATRIX",
    "DENSE_BYTE_BUDGET",
    "DENSE_DIFFERENCE_CHUNK",
    "DENSE_KEY_LIMIT",
    "DEFAULT_LOSE_WEIGHT",
    "DEFAULT_TRUST_REGION",
    "DEFAULT_VALID_MOD",
    "LAMBDA_GRID",
    "MATRIX_KINDS",
    "SCHEMA",
    "SCHEMA_BUCKETED",
    "SPARSE_DIFFERENCE_CHUNK",
    "CandidateMatrix",
    "DenseCandidateMatrix",
    "MatrixPlan",
    "PairSamples",
    "SparseCandidateMatrix",
    "build_candidate_matrix",
    "choose_matrix_kind",
    "collect_games",
    "estimate_dense_bytes",
    "estimate_sparse_bytes",
    "fit_pairwise",
    "load_pair_samples",
    "main",
    "matrix_plan",
    "pair_weights_from_sign",
    "parse_bucket_set",
    "project_weights_to_trust_region",
    "render_weights_data",
    "repair_quantized_constraints",
    "split_train_valid_masks",
]

SCHEMA = "sgs.fit.samples.v2"
"""样本文件的 schema 标（v2 = 成对偏好：``c`` 选中候选 + ``o`` 其它候选）。

换字段口径必须换它：老文件不许被新拟合器静默读成新口径。
"""

SCHEMA_BUCKETED = "sgs.fit.samples.v3"
"""样本文件的 schema 标（v3 = v2 + 每行的局面桶 token ``u``）。

桶集与边界在 header 的 ``buckets`` 里（:func:`_buckets_header`）；``c`` / ``o`` 仍存
**基键**，由 :func:`load_pair_samples` 按 ``u`` 展开成 ``b|<项名>@<token>``
（design-04 §4.3 / §8）。
"""

ALTERNATIVES = 8
"""每条询问保留的**其它候选**上限（``K``，票面建议 6–8）。

"按值域截断"= **手写分最高**的 K 个：低分候选与选中候选的差通常很大、对成对损失的贡献
接近 0，但每条都要算一遍特征与梯度。截断只影响采集体积，不影响"选中永远在样本里"。
"""

LAMBDA_GRID: tuple[float, ...] = (1e3, 3e3, 1e4, 3e4, 1e5, 3e5)
"""B 族 λ 的候选网格（票 08c）：1e3–1e5 是预注册网格；**3e5 是 2026-11-26 用户裁定补的**。

补的理由（见票面 ``## Comments`` 与 ``## Answer``）：行为克隆口径下 1e5 仍差 D4 一条 0.1 分
margin 的用例（79/80），3e5 是第一个三条判据全过的候选。网格仍按"跑完不许改"执行一次，
不因为结果再动。"""

DEFAULT_LOSE_WEIGHT = 1.0
"""负方 pair 的默认权重：1.0 = 等权（08c 的读数；票 01 的默认路径必须逐字节复现它）。"""

DEFAULT_TRUST_REGION = 0.0
"""信任域默认 ``ε``：0 = 关闭（08c 的无投影路径；票 01 的默认路径）。"""

DEFAULT_VALID_MOD = 0
"""valid 切分默认：0 = 不切分（全量拟合；票 01 的默认路径）。"""

AUTO_MATRIX = "auto"
"""``--matrix auto``：按 :func:`choose_matrix_kind` 的预注册规则选表示（票 07 默认）。"""

MATRIX_KINDS: tuple[str, ...] = (AUTO_MATRIX, "dense", "sparse")
"""候选矩阵表示的闭集（CLI ``choices`` 与 :func:`choose_matrix_kind` 共用）。"""

DENSE_KEY_LIMIT = 128
"""键数上限：``keys > 128`` 时 dense 不再划算（design-04 §5.2 的 auto 阈值）。"""

DENSE_BYTE_BUDGET = 8 * 1024**3
"""dense 估算的字节预算（8 GiB）：超过它 ⇒ sparse（design-04 §5.2）。"""

DENSE_DIFFERENCE_CHUNK = 262_144
"""dense 路径物化多少对的差行（既有值；换它会改浮点累加顺序 ⇒ 不再是 ai-v14 的字节）。"""

SPARSE_DIFFERENCE_CHUNK = 131_072
"""sparse 路径的差矩阵分块（492 键时 ≈0.5GB；预算超了就调它，不降数据量）。"""


# ---------------------------------------------------------------------------
# 采集
# ---------------------------------------------------------------------------


_SINKS: list[list[tuple[Any, Any]]] = []
"""当前局各座位的 ``(query, chosen action)`` 旁路。**只在 worker 进程内**用：
一次 :func:`_collect_one` 生命周期内有效（多进程各持一份，互不影响）。"""


class _Capture:
    """包一层参与者：应答原样返回，旁路记下"这一问、选了什么"。"""

    def __init__(self, inner: Any, sink: list[tuple[Any, Any]]) -> None:
        self._inner = inner
        self._sink = sink

    def respond(self, query: Any) -> Any:
        action = self._inner.respond(query)
        self._sink.append((query, action))
        return action


def _factory(spec: Any) -> list[Any]:
    """``participants_factory``：每座位一个 ``HeuristicPlayer`` + 旁路。

    随机源与 ``sgs_batch`` 的缺省口径**逐字相同**（``ai_stream(seed, seat)``，票 12 的
    每座位子流）——采集口径与线上对局必须是同一条，否则拟合的是另一个 AI。
    """
    from sgs.agents import HeuristicPlayer
    from sgs.engine import ai_stream

    del _SINKS[:]
    players: list[Any] = []
    for seat in range(spec.players):
        sink: list[tuple[Any, Any]] = []
        _SINKS.append(sink)
        players.append(_Capture(HeuristicPlayer(ai_stream(spec.seed, seat)), sink))
    return players


def _participants_factory(weights_ref: str | None) -> Any:
    """``participants_factory``：默认主树玩家；给了 ref 就换成 ai_eval 的版本玩家。

    版本玩家加载的是**冻结副本**（heuristic + weights_data 均按 ref），所以重采同一批
    seeds 才是"同一个策略"，而不是"当前主树 + 旧标签"（design-04 §4.2）。
    """
    if weights_ref is None:
        return _factory
    from ai_eval.versions import load_version

    player_class = load_version(weights_ref).player_class

    def version_factory(spec: Any) -> list[Any]:
        from sgs.engine import ai_stream

        del _SINKS[:]
        players: list[Any] = []
        for seat in range(spec.players):
            sink: list[tuple[Any, Any]] = []
            _SINKS.append(sink)
            players.append(_Capture(player_class(ai_stream(spec.seed, seat)), sink))
        return players

    return version_factory


def _worker_context(weights_ref: str | None) -> Any:
    """采集池的 multiprocessing 上下文。

    ``--weights-ref`` 时**先**在父进程加载一次版本（冻结副本落到 ``runs/ai-versions/``），
    再让 worker 用 ``fork`` 继承进程内缓存。Python 3.14 的默认 ``forkserver`` 不继承：
    12 个 worker 会同时重写同一份副本，读回校验可能撞上半写文件。默认路径不动。
    """
    if weights_ref is None:
        return None
    from ai_eval.versions import load_version

    load_version(weights_ref)
    if "fork" in multiprocessing.get_all_start_methods():
        return multiprocessing.get_context("fork")
    return None


def _buckets_header(bucket_set: Sequence[str]) -> dict[str, Any]:
    """v3 header 的 ``buckets`` 块（design-04 §4.3 的预注册形状，唯一真源）。

    只描述**本次采集实际启用的维度**；``alive`` 记闭区间（5 人局上界 5），``phase`` 的
    ``play`` / ``other`` 对应 ``p0`` / ``p1``。loader 用同一个函数核 header（多一个字段 /
    改一个边界都判红）。
    """
    from sgs.agents import features

    dimensions = features.bucket_dimensions(bucket_set)
    block: dict[str, Any] = {
        "version": features.BUCKET_VERSION,
        "set": list(dimensions),
    }
    if features.BUCKET_ALIVE in dimensions:
        block["alive"] = [[low, high] for low, high in features.BUCKET_ALIVE_BOUNDS]
    if features.BUCKET_PHASE in dimensions:
        block["phase"] = ["play", "other"]
    return block


def _b_items(features: Any, query: Any, action: Any) -> list[list[Any]]:
    """一个候选的 B 族分项（同名项累加；键与值都保持既有打分的原样）。

    ``features._scored_items`` 是 :func:`sgs.agents.features.frame` 的**同一个** trace 入口
    （同一个打分器、同一条派发），``features.b_family`` 是同一个改名 / 归并函数；这里只跳过
    A / C 两族——它们在一条询问的**全部候选**上逐键相同，成对损失只约束候选差，存下来是纯浪费。
    """
    grouped = features.b_family(features._scored_items(query, action))
    return [[key, float(value)] for key, value in grouped.items()]


def _sample_row(
    seed: int,
    seat: int,
    query: Any,
    action: Any,
    y: int,
    alternatives: int,
    bucket_set: Sequence[str] | None = None,
) -> dict[str, Any]:
    """一次询问的样本行：选中候选 + 手写分最高的 ``alternatives`` 个其它候选。

    给了 ``bucket_set`` 时多写 ``"u": <token>``（v3；桶是询问级属性，全部候选共享它）。
    ``c`` / ``o`` 仍存**基键**，展开留给 :func:`load_pair_samples`。
    """
    from sgs.agents import features
    from sgs.agents import heuristic as heuristic_scoring

    kind = heuristic_scoring.QueryKind(query.kind)
    scorer = heuristic_scoring._SCORERS[kind]
    ranked = [
        (float(scorer(query, other)), position, other)
        for position, other in enumerate(query.legal_actions)
        if other != action
    ]
    # 平局按候选原序（确定性）：同一份样本表在任何进程里逐字节相同。
    ranked.sort(key=lambda item: (-item[0], item[1]))
    row: dict[str, Any] = {"s": seed, "p": seat, "k": kind.name}
    if bucket_set is not None:
        row["u"] = features.bucket(query, bucket_set)
    row.update(
        {
            "q": int(query.seq),
            "y": y,
            "v": float(scorer(query, action)),
            "c": _b_items(features, query, action),
            "o": [
                _b_items(features, query, other)
                for _score, _position, other in ranked[:alternatives]
            ],
        }
    )
    return row


def _collect_one(
    payload: tuple[int, int, str, int, tuple[str, ...] | None, str | None],
) -> dict[str, Any]:
    """跑**一局**并交出它的样本行（纯数据、可 pickle 回父进程）。"""
    seed, players, mode, alternatives, bucket_set, weights_ref = payload
    from sgs.data import Mode
    from sgs_batch import GameSpec, run_one

    spec = GameSpec(seed=seed, mode=Mode(mode), players=players)
    result = run_one(spec, participants_factory=_participants_factory(weights_ref))
    if not result.finished:
        return {"seed": seed, "error": result.error or "未完成的局", "samples": []}

    won_by_seat = {seat.seat: seat.won for seat in result.seats}
    rows: list[dict[str, Any]] = []
    for seat, sink in enumerate(_SINKS):
        won = won_by_seat.get(seat)
        y = 1 if won else -1
        for query, action in sink:
            rows.append(
                _sample_row(seed, seat, query, action, y, alternatives, bucket_set)
            )
    del _SINKS[:]
    return {"seed": seed, "error": None, "samples": rows}


def collect_games(
    seeds: Iterable[int],
    *,
    players: int = 5,
    mode: str = "identity",
    workers: int = 8,
    alternatives: int = ALTERNATIVES,
    bucket_set: Sequence[str] | None = None,
    weights_ref: str | None = None,
    out_path: Path,
    progress: bool = True,
) -> dict[str, Any]:
    """跑整批自弈并写 ``jsonl.gz``；返回摘要（局数 / 样本数 / 失败种子）。

    ``bucket_set``（如 ``("alive", "phase")``）把输出升到 v3：header 带 ``buckets``、
    每行带 ``u``。``weights_ref``（如 ``"ai-v13"``）把主树玩家换成 ai_eval 的版本玩家
    ——重采同一批 seeds 时策略必须与旧样本同源（design-04 §4.2）。两者缺省都关，输出与
    v2 同一口径（header / 行字段一个不多）。
    """
    if alternatives < 1:
        raise SystemExit(f"--alternatives 必须 ≥ 1：{alternatives}")
    if bucket_set is not None:
        from sgs.agents import features

        bucket_set = features.bucket_dimensions(bucket_set)
    if weights_ref is not None:
        weights_ref = str(weights_ref).strip()
        if not weights_ref:
            raise SystemExit("--weights-ref 不能为空（缺省 = 主树玩家）")
    seed_list = list(seeds)
    payloads = [
        (seed, players, mode, alternatives, bucket_set, weights_ref)
        for seed in seed_list
    ]
    failures: list[tuple[int, str]] = []
    samples = 0
    games = 0
    started = time.perf_counter()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    header: dict[str, Any] = {
        "schema": SCHEMA if bucket_set is None else SCHEMA_BUCKETED,
        "players": players,
        "mode": mode,
        "alternatives": alternatives,
        "games_requested": len(payloads),
    }
    if bucket_set is not None:
        header["buckets"] = _buckets_header(bucket_set)
    with gzip.open(out_path, "wt", encoding="utf-8") as handle, ProcessPoolExecutor(
        max_workers=workers, mp_context=_worker_context(weights_ref)
    ) as pool:
        handle.write(json.dumps(header, ensure_ascii=False, separators=(",", ":")))
        handle.write("\n")
        for index, result in enumerate(pool.map(_collect_one, payloads), start=1):
            if result["error"] is not None:
                failures.append((result["seed"], result["error"]))
                continue
            games += 1
            for row in result["samples"]:
                handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
                handle.write("\n")
                samples += 1
            if progress and index % 50 == 0:
                elapsed = time.perf_counter() - started
                rate = index / elapsed if elapsed else 0.0
                print(
                    f"  {index}/{len(payloads)} 局 · {samples} 询问 · "
                    f"{rate:.1f} 局/s · 失败 {len(failures)}",
                    file=sys.stderr,
                )
    summary: dict[str, Any] = {
        "schema": header["schema"],
        "players": players,
        "mode": mode,
        "alternatives": alternatives,
        "games": games,
        "samples": samples,
        "failures": failures,
        "elapsed_s": round(time.perf_counter() - started, 1),
        "file": str(out_path),
    }
    if weights_ref is not None:
        summary["weights_ref"] = weights_ref
    if bucket_set is not None:
        summary["buckets"] = header["buckets"]
    return summary


# ---------------------------------------------------------------------------
# 拟合
# ---------------------------------------------------------------------------


# 纯 Python 辅助（票 01）：门禁的仓内 venv **没有 numpy**，`tests/test_ai_train_fit.py`
# 只测这一段；numpy 只在 `fit_pairwise` 里被 import，且口径必须与这里逐式一致。

def pair_weights_from_sign(
    query_sign: Iterable[int], lose_weight: float
) -> list[float]:
    """结局符号 → 每对的样本权重：胜方 1.0，负方 ``lose_weight``（票 01）。

    ``query_sign`` 是样本行里的 ``y``（每局胜负，±1）；``0`` 或负数一律按负方处理
    （采集口径只写 ±1，这里只钉容错方向，不新增语义）。
    """
    winner = 1.0
    loser = float(lose_weight)
    return [winner if int(sign) > 0 else loser for sign in query_sign]


def project_weights_to_trust_region(
    fitted: Sequence[float], anchor: Sequence[float], epsilon: float
) -> list[float]:
    """逐键投影到 ``[a − ε, a + ε]``（票 01 的 ``‖w − anchor‖∞ ≤ ε``）。

    ``ε <= 0`` = **关闭**：原样返回（不是投影到锚——08c 的默认路径必须无投影）。
    端点用 ``min/max`` 夹取，确定性、无浮点随机源。
    """
    values = [float(value) for value in fitted]
    if epsilon <= 0.0:
        return values
    limits = [float(value) for value in anchor]
    if len(values) != len(limits):
        raise ValueError(f"权重与锚的键数不同：{len(values)} != {len(limits)}")
    return [
        min(max(value, base - epsilon), base + epsilon)
        for value, base in zip(values, limits, strict=True)
    ]


def repair_quantized_constraints(
    quantized: Mapping[str, int],
    *,
    keys: Sequence[str],
    anchor_int: Mapping[str, int],
    constraints: Sequence[Any],
    scale: int,
    lower_int: Mapping[str, int] | None = None,
    upper_int: Mapping[str, int] | None = None,
) -> tuple[dict[str, int], dict[str, int]]:
    """整数表上的语义约束修补（票 13 的 D4 整数 gap；ai-v16 拟合暴露的边界舍入）。

    连续拟合的边界解恰好贴在 ``margin`` 上（``a·w = margin``）；整数量化（1/scale）的舍入
    误差可达 ``Σ|a| / (2·scale)``——公开身份 D4 的 ``Σ|a| = 18.1`` ⇒ ±0.009。v15 的整数
    gap 0.0517 是舍入运气；v16 落在 0.049（< 0.0499 门槛）。**不改连续解**，只在整数表上修：
    某条约束 gap < margin 时，在它的非零系数键里挑 ``|a|`` 最小、朝增大 gap 方向挪一格仍
    在 ``[lower_int, upper_int]`` 内、且不把其它已满足约束挪破的键，挪 ±1 格；重复到全部满足。

    返回 ``(修好的整数表, 调整记录)``——记录 = ``{键: 净挪格数}``。空约束或已满足 ⇒ 原样
    返回（默认路径不调用本函数，08c 的落仓表仍逐字节不变）。修不动时停下并原样返回，
    由 report 的 ``integer_satisfied=False`` 响亮报出。
    """
    step = float(scale)
    adjusted = {key: int(value) for key, value in quantized.items()}
    changes: dict[str, int] = {}
    if not constraints:
        return adjusted, changes
    for constraint in constraints:
        if tuple(constraint.keys) != tuple(keys):
            raise ValueError(
                f"语义约束 {constraint.name!r} 的键序与样本键序不一致（整数修补要求同序）"
            )

    def value(key: str) -> int:
        return adjusted[key] if key in adjusted else int(anchor_int.get(key, scale))

    def gaps() -> list[float]:
        values = [value(key) / step for key in keys]
        return [constraint.gap(values) for constraint in constraints]

    for _ in range(100000):
        current = gaps()
        violated_index = next(
            (
                index
                for index, constraint in enumerate(constraints)
                if current[index] < constraint.margin - 1e-12
            ),
            None,
        )
        if violated_index is None:
            break
        violated = constraints[violated_index]
        best: tuple[tuple[float, int], str, int] | None = None
        for index, key in enumerate(keys):
            coefficient = float(violated.coefficients[index])
            if coefficient == 0.0:
                continue
            move = 1 if coefficient > 0.0 else -1
            target = value(key) + move
            if lower_int is not None and target < int(lower_int.get(key, -10**18)):
                continue
            if upper_int is not None and target > int(upper_int.get(key, 10**18)):
                continue
            ok = True
            for other_index, other in enumerate(constraints):
                if other_index == violated_index:
                    continue
                delta = float(other.coefficients[index]) * move / step
                if current[other_index] + delta < other.margin - 1e-12:
                    ok = False
                    break
            if not ok:
                continue
            rank = (abs(coefficient), index)
            if best is None or rank < best[0]:
                best = (rank, key, move)
        if best is None:
            break
        _, key, move = best
        adjusted[key] = value(key) + move
        changes[key] = changes.get(key, 0) + move
    return adjusted, changes


def split_train_valid_masks(
    query_seed: Iterable[int], valid_mod: int
) -> tuple[list[bool], list[bool]]:
    """按**局种子**切 train / valid：``seed % valid_mod == 0`` 进 valid（票 01）。

    返回 ``(train_mask, valid_mask)``，每个询问一个布尔，二者互补；``valid_mod <= 0`` =
    不切分（全部进 train、valid 为空）。切分单位是**局**而不是样本：同一局的所有询问
    必须落在同一侧，否则同一局内的相关样本会同时进训练和验证。
    """
    seeds = [int(seed) for seed in query_seed]
    if valid_mod <= 0:
        return [True] * len(seeds), [False] * len(seeds)
    valid = [seed % valid_mod == 0 for seed in seeds]
    return [not flag for flag in valid], valid


@dataclass
class PairSamples:
    """一次成对拟合的样本面（紧凑平铺：候选 × 特征 + 询问 × 候选对）。

    - ``index`` / ``values`` / ``starts``：**候选**的稀疏特征（CSR 形状；候选按出现序）；
    - ``query_sign`` / ``query_seed`` / ``query_value``：每个询问的结局符号（±1）、所在
      **局种子**（train / valid 按它切）与选中候选分（定 S 用）；
    - ``chosen``：每个询问的选中候选下标；
    - ``pair_query`` / ``pair_alt``：每一对 = ``(询问, 另一个候选)``（选中侧由 ``chosen`` 查）；
    - ``data_sha256``：样本文件的字节摘要（报表留痕；``PairSamples()`` 手建时为空串）；
    - ``bucket_set`` / ``buckets``：v3 的桶集与 header 块（v2 为空——默认路径不读它们）。

    用 ``array`` 而不是 Python 对象：10⁶ 量级的询问 × 9 个候选，``list[tuple[...]]`` 会
    吃掉十几 GB；平铺数组在 numpy 侧可零拷贝。
    """

    keys: dict[str, int] = field(default_factory=dict)
    index: array = field(default_factory=lambda: array("i"))
    values: array = field(default_factory=lambda: array("d"))
    starts: array = field(default_factory=lambda: array("q"))
    query_sign: array = field(default_factory=lambda: array("b"))
    query_seed: array = field(default_factory=lambda: array("q"))
    query_value: array = field(default_factory=lambda: array("d"))
    chosen: array = field(default_factory=lambda: array("i"))
    pair_query: array = field(default_factory=lambda: array("i"))
    pair_alt: array = field(default_factory=lambda: array("i"))
    scale: float = 0.0
    games: int = 0
    data_sha256: str = ""
    bucket_set: tuple[str, ...] = ()
    buckets: dict[str, Any] = field(default_factory=dict)

    @property
    def queries(self) -> int:
        return len(self.query_sign)

    @property
    def pairs(self) -> int:
        return len(self.pair_query)

    @property
    def candidates(self) -> int:
        return len(self.starts) - 1


def _file_sha256(path: Path) -> str:
    """样本文件的字节摘要（报表 ``data_sha256``；只读原始字节，不改读法）。"""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def load_pair_samples(
    path: Path, *, bucket_set: Sequence[str] | None = None
) -> PairSamples:
    """读样本 ``jsonl.gz``；``S`` 取**选中候选分 > 0** 的中位数（口径同 08b）。

    默认（``bucket_set=None``）只收 **v2**，读法与返回值一个不改——默认 fit 必须逐字节
    复现 ai-v14。给了 ``bucket_set`` 则只收 **v3**：逐行校验 header 的桶集 / 边界与 ``u``，
    并把每个基键展开成 ``b|<项名>@<u>``（design-04 §4.3；``c`` / ``o`` 仍存基键）。

    同时把每行的局种子（``s``）收进 ``query_seed``（票 01 的按局切分用），并对**文件字节**
    取 sha256 存进 ``data_sha256``——报表留痕到具体一份样本表，不换 schema、不新增字段。
    """
    from sgs.agents import features
    from sgs.agents import weights as weight_module

    dimensions: tuple[str, ...] = ()
    expected_buckets: dict[str, Any] | None = None
    if bucket_set is not None:
        dimensions = features.bucket_dimensions(bucket_set)
        expected_buckets = _buckets_header(dimensions)

    store = PairSamples()
    store.data_sha256 = _file_sha256(path)
    store.bucket_set = dimensions
    if expected_buckets is not None:
        store.buckets = dict(expected_buckets)
    seeds: set[int] = set()
    opener = gzip.open if path.suffix == ".gz" else open

    def add(entries: Sequence[Sequence[Any]], where: str, token: str | None) -> int:
        candidate = len(store.starts)
        store.starts.append(len(store.index))
        if not entries:
            raise SystemExit(f"{where} 的候选没有任何 B 分项：B 族只能从打分器 trace 派生")
        for key, value in entries:
            text = str(key)
            if token is not None:
                try:
                    if weight_module.family(text) != weight_module.FAMILY_B:
                        raise ValueError(f"不是 B 族键：{text!r}")
                    item = text.partition("|")[2]
                    # 键的拼法只有一处（`weights.bucket_key`）：采集 / loader / 读路径共用，
                    # 项名含 '@' 在那里响亮失败。
                    text = weight_module.bucket_key(item, token)
                except ValueError as error:
                    raise SystemExit(f"{where} 的候选键不合法：{error}") from error
            found = store.keys.get(text)
            if found is None:
                found = len(store.keys)
                store.keys[text] = found
            store.index.append(found)
            store.values.append(float(value))
        return candidate

    with opener(path, "rt", encoding="utf-8") as handle:
        header = json.loads(handle.readline())
        schema = header.get("schema")
        if dimensions:
            if schema != SCHEMA_BUCKETED:
                if schema == SCHEMA:
                    raise SystemExit(
                        f"--bucket-set 需要 {SCHEMA_BUCKETED} 样本，读到 v2（{schema}）："
                        "v2 没有 u / 存活数，不能事后补桶"
                    )
                raise SystemExit(f"样本 schema 不是 {SCHEMA_BUCKETED}：{schema!r}")
            if header.get("buckets") != expected_buckets:
                raise SystemExit(
                    "样本 header 的桶集 / 边界与 --bucket-set 不一致："
                    f"{header.get('buckets')!r} != {expected_buckets!r}"
                )
        elif schema == SCHEMA_BUCKETED:
            raise SystemExit(
                f"样本是 {SCHEMA_BUCKETED}（带桶元数据）：必须给 --bucket-set；"
                "不静默丢掉 u 当 v2 读"
            )
        elif schema != SCHEMA:
            raise SystemExit(f"样本 schema 不是 {SCHEMA}：{schema!r}")
        for line_number, line in enumerate(handle, start=2):
            row = json.loads(line)
            query = len(store.query_value)
            seeds.add(int(row["s"]))
            store.query_sign.append(int(row["y"]))
            store.query_seed.append(int(row["s"]))
            store.query_value.append(float(row["v"]))
            where = f"seed={row['s']} seat={row['p']} seq={row['q']}"
            token: str | None = None
            if dimensions:
                raw = row.get("u")
                if raw is None:
                    raise SystemExit(
                        f"{where}（第 {line_number} 行）缺 u：v3 每行都要带桶 token"
                    )
                try:
                    token = features.validate_bucket_token(str(raw), dimensions)
                except ValueError as error:
                    raise SystemExit(f"{where} 的 u 不合法：{error}") from error
            store.chosen.append(add(row["c"], where, token))
            for alternative in row["o"]:
                store.pair_query.append(query)
                store.pair_alt.append(add(alternative, where, token))
    store.starts.append(len(store.index))
    store.games = len(seeds)
    positive = [float(value) for value in store.query_value if value > 0]
    if not positive:
        raise SystemExit("样本里没有正的选中候选分：无法定目标量纲 S")
    store.scale = statistics.median(positive)
    if store.scale <= 0:
        raise SystemExit("目标量纲 S 非正：样本表坏了")
    return store


def _matrix(np: Any, samples: PairSamples) -> Any:
    """候选特征 → 稠密 ``(候选数, 键数)`` 矩阵（B 键只有几十个，稠密比稀疏快得多）。

    每个候选至少一个分项（:func:`load_pair_samples` 已断言），故 ``starts`` 严格递增。
    """
    starts = np.frombuffer(samples.starts, dtype=np.int64)
    index = np.frombuffer(samples.index, dtype=np.int32)
    values = np.frombuffer(samples.values, dtype=np.float64)
    candidates = len(starts) - 1
    counts = np.diff(starts)
    if np.any(counts <= 0):
        raise SystemExit("样本里有空候选：starts 必须严格递增")
    rows = np.repeat(np.arange(candidates, dtype=np.int64), counts)
    matrix = np.zeros((candidates, len(samples.keys)), dtype=np.float64)
    matrix[rows, index.astype(np.int64)] = values
    return matrix


def estimate_dense_bytes(candidates: int, keys: int) -> int:
    """dense ``(候选, 键)`` float64 矩阵的字节数（票 07 的 auto 判据输入）。"""
    return int(candidates) * int(keys) * 8


def estimate_sparse_bytes(candidates: int, nnz: int) -> int:
    """稀疏三元组的常驻字节数：值 8 B + 键 4 B 各一项，外加每候选一个 int64 边界。"""
    return int(nnz) * 12 + (int(candidates) + 1) * 8


def choose_matrix_kind(
    candidates: int, keys: int, nnz: int, *, requested: str = AUTO_MATRIX
) -> str:
    """``auto`` 的预注册规则（design-04 §5.2）：键 >128 **或** dense 估算 >8 GiB ⇒ sparse。

    显式 ``requested``（``dense`` / ``sparse``）时不再按估算改判：等价性读数要在**同一份
    小样本**上各走一遍，被 auto 规则换掉就测不到另一条路径。未知取值响亮失败。
    """
    if requested not in MATRIX_KINDS:
        raise ValueError(
            f"未知的矩阵表示：{requested!r}（可选 {', '.join(MATRIX_KINDS)}）"
        )
    if requested != AUTO_MATRIX:
        return requested
    if int(keys) > DENSE_KEY_LIMIT:
        return "sparse"
    if estimate_dense_bytes(candidates, keys) > DENSE_BYTE_BUDGET:
        return "sparse"
    return "dense"


@dataclass(frozen=True)
class MatrixPlan:
    """候选矩阵的**表示选择**（票 07）：纯数据，门禁 venv 里不 import numpy 也能断言。

    - ``nnz`` = 样本候选三元组的非零项数（dense 实际存 ``candidates × keys``，故它是
      "压缩了多少"的参照，不是 dense 的存储量）；
    - ``dense_bytes_estimate`` = auto 规则的输入（dense 估算）；
    - ``matrix_bytes_estimate`` = **选中表示**的常驻估算（dense: 8 B/格；sparse:
      12 B/nnz + 8 B/候选边界）；
    - ``chunk`` = 一次物化多少对的差行（dense 保持 08c 的 262,144 以复现字节）。
    """

    kind: str
    candidates: int
    keys: int
    nnz: int
    dense_bytes_estimate: int
    matrix_bytes_estimate: int
    chunk: int

    def report(self) -> dict[str, Any]:
        """report 的矩阵块：字段名即票面 07 的验收口径（``keys`` 与顶层同名同值）。"""
        return {
            "matrix": self.kind,
            "keys": self.keys,
            "nnz": self.nnz,
            "matrix_bytes_estimate": self.matrix_bytes_estimate,
            "dense_bytes_estimate": self.dense_bytes_estimate,
            "matrix_chunk": self.chunk,
        }


def matrix_plan(
    candidates: int,
    keys: int,
    nnz: int,
    *,
    requested: str = AUTO_MATRIX,
    chunk: int | None = None,
) -> MatrixPlan:
    """选表示 + 估算 + 分块（纯函数；:func:`build_candidate_matrix` 照它构造）。

    ``chunk=None`` 取该表示的缺省值（dense 262,144 / sparse 131,072）；显式给值必须为正。
    """
    kind = choose_matrix_kind(candidates, keys, nnz, requested=requested)
    if chunk is None:
        chunk = SPARSE_DIFFERENCE_CHUNK if kind == "sparse" else DENSE_DIFFERENCE_CHUNK
    if int(chunk) <= 0:
        raise ValueError(f"差矩阵分块必须为正：{chunk}")
    dense_bytes = estimate_dense_bytes(candidates, keys)
    return MatrixPlan(
        kind=kind,
        candidates=int(candidates),
        keys=int(keys),
        nnz=int(nnz),
        dense_bytes_estimate=dense_bytes,
        matrix_bytes_estimate=(
            dense_bytes if kind == "dense" else estimate_sparse_bytes(candidates, nnz)
        ),
        chunk=int(chunk),
    )


class CandidateMatrix:
    """候选 × 键矩阵的**共用面**（票 07）：拟合只依赖这三个动作与只读元数据。

    - :meth:`scores` = ``M @ w``（每个候选一个分）；
    - :meth:`transpose_mul` = ``Mᵀ @ coeff``（梯度里的逐键累加）；
    - :meth:`difference` = 一对候选的**差行**（Hessian 的 ``d dᵀ`` 用；按 ``chunk`` 切）。

    dense / sparse 的等价性读数见票面 07：同一份小样本上 ``scores`` / 梯度 / Hessian
    的差 ≤1e-12（绝对；Hessian 用相对读数 ≤2e-16），差行与"同一份 weight"的 Hessian
    逐位相同；**默认 dense 路径与 08c/ai-v14 逐位相同**。
    """

    kind = ""

    def __init__(self, plan: MatrixPlan) -> None:
        self.plan = plan
        self.kind = plan.kind
        self.candidates = plan.candidates
        self.keys = plan.keys
        self.chunk = plan.chunk

    def scores(self, weights: Any) -> Any:
        raise NotImplementedError

    def transpose_mul(self, coefficients: Any) -> Any:
        raise NotImplementedError

    def difference(self, chosen: Any, alternative: Any) -> Any:
        raise NotImplementedError


class DenseCandidateMatrix(CandidateMatrix):
    """dense 候选矩阵：包既有 :func:`_matrix`（默认路径，数值必须逐位等于 ai-v14）。"""

    kind = "dense"

    def __init__(self, np: Any, samples: PairSamples, plan: MatrixPlan) -> None:
        super().__init__(plan)
        self._matrix = _matrix(np, samples)

    def scores(self, weights: Any) -> Any:
        return self._matrix @ weights

    def transpose_mul(self, coefficients: Any) -> Any:
        return self._matrix.T @ coefficients

    def difference(self, chosen: Any, alternative: Any) -> Any:
        return self._matrix[chosen] - self._matrix[alternative]


class SparseCandidateMatrix(CandidateMatrix):
    """稀疏候选矩阵：保留样本的 CSR 三元组，只在 Hessian 里按块物化候选差。

    - ``scores``：每个候选的分项段在扁平数组里连续 ⇒ ``np.add.reduceat``；
    - ``transpose_mul``：``np.repeat(coeff, counts) * values`` 把"候选系数 × 该 nnz 的 B 值"
      铺到 nnz 上（与 ``coeff[rows] * values`` 逐项相同，省一个 nnz 长的行号数组），
      ``np.bincount`` 按 nnz 序累加——**必须乘 ``values``**：票面公式的
      ``coeff[rows]`` 只在 0/1 指示矩阵上成立，B 项的值不是 1（等价性读数抓到的第一版偏差）；
    - ``difference``：对 ``chunk`` 个对建 ``(chunk, keys)`` 的 dense 差，
      ``np.add.at`` 先加选中、再减另一项（每格最多两次触碰，结果与 dense 的 ``v − u``
      逐位相同）。

    ``np.add.at`` 在 (pair, key) 上无重复下标（每个候选的 B 项名已归并），故是无缓冲散加，
    不走 ``np.add.at`` 的慢路径兜底；Hessian 本身仍交给 BLAS。
    """

    kind = "sparse"

    def __init__(self, np: Any, samples: PairSamples, plan: MatrixPlan) -> None:
        super().__init__(plan)
        starts = np.frombuffer(samples.starts, dtype=np.int64)
        counts = np.diff(starts)
        if np.any(counts <= 0):
            raise SystemExit("样本里有空候选：starts 必须严格递增")
        self._starts = starts
        self._index = np.frombuffer(samples.index, dtype=np.int32)
        self._values = np.frombuffer(samples.values, dtype=np.float64)

    def scores(self, weights: Any) -> Any:
        import numpy as np

        return np.add.reduceat(
            self._values * weights[self._index], self._starts[:-1]
        )

    def transpose_mul(self, coefficients: Any) -> Any:
        import numpy as np

        return np.bincount(
            self._index,
            weights=np.repeat(coefficients, np.diff(self._starts)) * self._values,
            minlength=self.keys,
        )

    def difference(self, chosen: Any, alternative: Any) -> Any:
        import numpy as np

        count = len(chosen)
        difference = np.zeros((count, self.keys), dtype=np.float64)
        rows = np.arange(count, dtype=np.int64)
        self._scatter(difference, rows, chosen, 1.0)
        self._scatter(difference, rows, alternative, -1.0)
        return difference

    def _scatter(
        self, target: Any, rows: Any, candidates: Any, sign: float
    ) -> None:
        """把 ``candidates`` 的稀疏分项按 ``sign`` 散加进 ``target[rows]``。"""
        import numpy as np

        starts = self._starts[candidates]
        counts = self._starts[candidates + 1] - starts
        # 每个候选的 nnz 段在扁平数组里连续：把 (对, 候选) 映射回段内位置。
        prefix = np.cumsum(counts) - counts
        positions = np.arange(int(counts.sum()), dtype=np.int64) + np.repeat(
            starts - prefix, counts
        )
        np.add.at(
            target,
            (np.repeat(rows, counts), self._index[positions]),
            sign * self._values[positions],
        )


def build_candidate_matrix(
    samples: PairSamples, *, kind: str = AUTO_MATRIX, chunk: int | None = None
) -> CandidateMatrix:
    """按 :func:`matrix_plan` 构造候选矩阵（**只在训练 venv 里调用**：要 numpy）。

    返回的矩阵带 ``plan``；``fit_pairwise`` 把 ``plan.report()`` 并进报表。未知表示 /
    非法分块 ⇒ :class:`ValueError`（CLI 面转成 ``SystemExit``）。
    """
    import numpy as np

    plan = matrix_plan(
        samples.candidates,
        len(samples.keys),
        len(samples.index),
        requested=kind,
        chunk=chunk,
    )
    constructor = DenseCandidateMatrix if plan.kind == "dense" else SparseCandidateMatrix
    matrix = constructor(np, samples, plan)
    if (matrix.candidates, matrix.keys) != (plan.candidates, plan.keys):
        raise SystemExit(
            "候选矩阵的形状与样本不一致："
            f"{(matrix.candidates, matrix.keys)} != {(plan.candidates, plan.keys)}"
        )
    return matrix


def _sigmoid(np: Any, z: Any) -> Any:
    """数值稳定的 logistic（正负两段各自 exp，避免 ``exp(大正数)`` 溢出）。"""
    out = np.empty_like(z)
    positive = z >= 0
    out[positive] = 1.0 / (1.0 + np.exp(-z[positive]))
    exponent = np.exp(z[~positive])
    out[~positive] = exponent / (1.0 + exponent)
    return out


def _objective(
    np: Any, matrix: CandidateMatrix, pair_chosen: Any, pair_alt: Any, y_pair: Any,
    pair_weight: Any, w: Any, anchor: Any, lambda_b: float,
) -> float:
    """加权成对 logistic 损失 + 锚先验（标量；线搜索与收敛判据共用）。"""
    scores = matrix.scores(w)
    delta = scores[pair_chosen] - scores[pair_alt]
    z = -y_pair * delta
    loss = float((pair_weight * np.logaddexp(0.0, z)).sum())
    gap = w - anchor
    return loss + lambda_b * float(gap @ gap)


def _gradient_hessian(
    np: Any, matrix: CandidateMatrix, pair_chosen: Any, pair_alt: Any, y_pair: Any,
    pair_weight: Any, w: Any, anchor: Any, lambda_b: float, *, chunk: int | None = None,
) -> tuple[Any, Any, float, float]:
    """返回 ``(∇, ∇², 总目标, 加权成对损失)``；Hessian 按对分批累加（不物化全部候选差）。

    Hessian = ``Σ w_pair·h_p d_p d_pᵀ + 2λI``（``d_p`` = 选中候选 − 另一候选的特征差、
    ``h_p`` = σ(1−σ)）；只是候选**差**的函数，故没有截距、也不受"多数决策同分"影响。
    ``w_pair`` 是每对的结局权重（票 01）：梯度与 Hessian 都乘它，``1.0`` 时与 08c 逐位相同。

    ``matrix`` 是票 07 的 :class:`CandidateMatrix`（dense / sparse）；``chunk`` 缺省取
    ``matrix.chunk``（dense 262,144 = 08c 的既有分块，避免改浮点累加顺序）。
    """
    scores = matrix.scores(w)
    delta = scores[pair_chosen] - scores[pair_alt]
    z = -y_pair * delta
    data_loss = float((pair_weight * np.logaddexp(0.0, z)).sum())
    gap = w - anchor
    loss = data_loss + lambda_b * float(gap @ gap)
    probability = _sigmoid(np, z)
    coefficient = -y_pair * probability * pair_weight
    candidates = matrix.candidates
    per_candidate = np.bincount(pair_chosen, weights=coefficient, minlength=candidates)
    per_candidate -= np.bincount(pair_alt, weights=coefficient, minlength=candidates)
    gradient = matrix.transpose_mul(per_candidate) + 2.0 * lambda_b * (w - anchor)

    dim = matrix.keys
    hessian = np.zeros((dim, dim), dtype=np.float64)
    # 链式法则里 dz/dw = −y·d，故二阶项带 y²（y = ±S，S ≠ 1：漏掉它 Hessian 会小 S² 倍）。
    weight = probability * (1.0 - probability) * (y_pair * y_pair) * pair_weight
    total = len(pair_chosen)
    step = matrix.chunk if chunk is None else int(chunk)
    if step <= 0:
        raise SystemExit(f"差矩阵分块必须为正：{step}")
    for start in range(0, total, step):
        stop = min(start + step, total)
        difference = matrix.difference(pair_chosen[start:stop], pair_alt[start:stop])
        hessian += difference.T @ (difference * weight[start:stop, None])
    hessian = hessian + 2.0 * lambda_b * np.eye(dim)
    return gradient, hessian, loss, data_loss


def fit_pairwise(
    samples: PairSamples,
    *,
    lambda_b: float,
    lose_weight: float = DEFAULT_LOSE_WEIGHT,
    trust_region: float = DEFAULT_TRUST_REGION,
    valid_mod: int = DEFAULT_VALID_MOD,
    max_iterations: int = 60,
    tolerance: float = 1e-6,
    constraints: Sequence[Any] = (),
    matrix: str = AUTO_MATRIX,
    matrix_chunk: int | None = None,
) -> dict[str, Any]:
    """单个 ``λ_B`` 的成对拟合（Newton + 投影 + Armijo；确定性、不取随机数）。

    三个旋钮（票 01）都有"复现 08c"的默认值：``lose_weight=1.0`` / ``trust_region=0`` /
    ``valid_mod=0``。默认路径的数值（含迭代轨迹）与 08c **逐位相同**——这是本票的硬验收。

    - 加权：每对乘 ``w_pair``（胜 1.0 / 负 ``lose_weight``），梯度与 Hessian 同步乘；
    - 信任域：``trust_region > 0`` 时每次 Newton 步投影到 ``[anchor−ε, anchor+ε]``；贴界键
      按方向进活跃集（只许朝域内走），其余键在自由集上重解 Newton，线搜索走投影后的可行
      方向（必要时退到投影梯度）；收敛判据换成投影梯度（KKT 残差，``history[*].kkt_inf``）；
    - 切分：``valid_mod > 0`` 时只用 train 拟合；``valid`` 只算未加权 pair log loss 与
      accuracy（严格 ``选中分 > 其它分``），不参与拟合、不当判据；
    - 候选矩阵（票 07）：``matrix`` = ``auto`` / ``dense`` / ``sparse``，``auto`` 按键数与
      dense 估算选（:func:`matrix_plan`）；``matrix_chunk`` 覆盖该表示的差行分块。默认
      ``auto`` 在 v2（82 键）上选 dense，数值仍逐位等于 ai-v14。
    """
    import numpy as np

    from sgs.agents import weights as weight_module

    if lambda_b <= 0:
        raise SystemExit(f"λ_B 必须为正：{lambda_b}")
    if not 0.0 <= lose_weight <= 1.0:
        raise SystemExit(f"--lose-weight 必须在 [0, 1]（1.0 = 08c 等权）：{lose_weight}")
    if trust_region < 0.0:
        raise SystemExit(f"--trust-region 必须 ≥ 0（0 = 关闭）：{trust_region}")
    if valid_mod < 0:
        raise SystemExit(f"--valid-mod 必须 ≥ 0（0 = 不切分）：{valid_mod}")
    keys = tuple(samples.keys)
    if not keys:
        raise SystemExit("样本里没有任何 B 键")
    for key in keys:
        if weight_module.family(key) != weight_module.FAMILY_B:
            raise SystemExit(f"成对拟合只收 B 族键，收到 {key!r}")
    constraints = tuple(constraints)
    for constraint in constraints:
        if tuple(constraint.keys) != keys:
            raise SystemExit(
                f"语义约束 {constraint.name!r} 的键序与样本键序不一致："
                "约束必须由同一份 samples.keys 展开"
            )
    anchor = np.asarray([weight_module.anchor(key) for key in keys], dtype=np.float64)
    anchor_values = anchor.tolist()
    try:
        matrix = build_candidate_matrix(samples, kind=matrix, chunk=matrix_chunk)
    except ValueError as error:
        raise SystemExit(f"--matrix / --matrix-chunk 不合法：{error}") from error

    pair_query = np.frombuffer(samples.pair_query, dtype=np.int32)
    pair_chosen = np.frombuffer(samples.chosen, dtype=np.int32)[pair_query]
    pair_alt = np.frombuffer(samples.pair_alt, dtype=np.int32)
    query_sign = np.frombuffer(samples.query_sign, dtype=np.int8)
    query_seed = np.frombuffer(samples.query_seed, dtype=np.int64)
    if len(query_sign) != samples.queries or len(query_seed) != samples.queries:
        raise SystemExit("样本平铺数组长度不一致：query_sign / query_seed / queries")
    # 行为克隆方向：选中候选恒为被偏好方（用户 2026-11-26 裁定）；每局的胜负
    # （query_sign）只作 pair 的样本权重（票 01），不进 softplus 的方向位。
    y_pair = np.full(len(pair_query), samples.scale, dtype=np.float64)
    pair_weight = np.asarray(
        pair_weights_from_sign(query_sign[pair_query], lose_weight), dtype=np.float64
    )

    train_query_mask, valid_query_mask = split_train_valid_masks(query_seed, valid_mod)
    train_query = np.asarray(train_query_mask, dtype=bool)
    valid_query = np.asarray(valid_query_mask, dtype=bool)
    train_pairs = train_query[pair_query]
    valid_pairs = valid_query[pair_query]
    if not bool(train_pairs.any()):
        raise SystemExit("train 集没有成对样本：检查 --valid-mod 与样本种子")
    if valid_mod > 0:
        if not bool(valid_query.any()):
            raise SystemExit(f"valid 集为空：seed % {valid_mod} == 0 的局一条都没有")
        if not bool(valid_pairs.any()):
            raise SystemExit("valid 集没有成对样本（全是被截断的单候选询问）")
    train_chosen = pair_chosen[train_pairs]
    train_alt = pair_alt[train_pairs]
    train_y = y_pair[train_pairs]
    train_weight = pair_weight[train_pairs]

    lower_values = (
        [value - trust_region for value in anchor_values] if trust_region > 0.0 else None
    )
    upper_values = (
        [value + trust_region for value in anchor_values] if trust_region > 0.0 else None
    )

    def project(point: Any) -> Any:
        """投影到信任域（有约束时再投影到语义约束）；默认路径逐位保持 08c。"""
        if trust_region <= 0.0 and not constraints:
            return point
        if trust_region > 0.0:
            point = np.asarray(
                project_weights_to_trust_region(point.tolist(), anchor_values, trust_region),
                dtype=np.float64,
            )
        if constraints:
            point = np.asarray(
                semantic_constraints.project_to_feasible(
                    point.tolist(), constraints, lower_values, upper_values
                ),
                dtype=np.float64,
            )
        return point

    w = anchor.copy()
    if constraints:
        # 锚点是约束的可行点（D4 的 +0.1 手写 margin 在锚点 gap=0.1）；通用约束也先投影一次。
        w = project(w)
    history: list[dict[str, Any]] = []
    started = time.perf_counter()
    converged = False
    loss = float("nan")
    for iteration in range(max_iterations):
        gradient, hessian, loss, data_loss = _gradient_hessian(
            np, matrix, train_chosen, train_alt, train_y, train_weight,
            w, anchor, lambda_b,
        )
        raw_inf = float(np.max(np.abs(gradient)))
        entry: dict[str, Any] = {
            "iteration": iteration,
            "loss": loss,
            "gradient_inf": raw_inf,
        }
        if trust_region > 0.0:
            # 约束面上的收敛判据 = 投影梯度（KKT 残差）：贴界键的原始梯度带着乘子，
            # 不会归零（λ 锚项在边界上仍有 ~2λε），拿它当收敛判据会空转到 max_iterations。
            kkt_inf = float(np.max(np.abs(w - project(w - gradient))))
            entry["kkt_inf"] = kkt_inf
            norm = kkt_inf
        else:
            norm = raw_inf
        history.append(entry)
        if norm <= tolerance:
            converged = True
            break
        try:
            direction = np.linalg.solve(hessian, -gradient)
        except np.linalg.LinAlgError as error:
            raise SystemExit(f"Newton 步的 Hessian 奇异（λ_B={lambda_b}）：{error}") from error
        slope = float(gradient @ direction)
        if slope >= 0:
            raise SystemExit(f"Newton 方向不是下降方向（λ_B={lambda_b}）：{slope}")
        if constraints and trust_region > 0.0:
            # 语义约束活跃时，在"约束面 + 盒子活跃集"上解**等式约束 Newton**：
            #   [H_ff  Aᵀ] [d_f]   [-g_f]
            #   [A     0 ] [λ ] = [ 0  ]
            # A 的每一行 = 一条活跃约束在自由键上的系数。票 13 起 D4 按形状 / 桶有多条
            # （同一桶的无身份与公开身份两条可能同时活跃），故把**所有活跃行**一起进 KKT，
            # 而不是只看 constraints[0]。方向切于所有活跃约束面；投影线搜索负责盒子与
            # 数值重整。只走无约束 Newton + 投影时实测 60 步 KKT 停在 0.1，故活跃面上
            # 必须解等式系统。
            upper = anchor + trust_region
            lower = anchor - trust_region
            blocked = ((w >= upper - 1e-12) & (gradient < 0.0)) | (
                (w <= lower + 1e-12) & (gradient > 0.0)
            )
            free = ~blocked
            active_rows = [
                row
                for row in (
                    np.asarray(constraint.coefficients, dtype=np.float64)[free]
                    for constraint in constraints
                    if constraint.gap(w.tolist()) <= constraint.margin + 1e-7
                )
                if row.size and float(np.max(np.abs(row))) > 0.0
            ]
            if active_rows and bool(free.any()):
                count = int(free.sum())
                active_count = len(active_rows)
                kkt = np.zeros(
                    (count + active_count, count + active_count), dtype=np.float64
                )
                kkt[:count, :count] = hessian[np.ix_(free, free)]
                for index, row in enumerate(active_rows):
                    kkt[:count, count + index] = row
                    kkt[count + index, :count] = row
                rhs = np.zeros(count + active_count, dtype=np.float64)
                rhs[:count] = -gradient[free]
                try:
                    solution = np.linalg.solve(kkt, rhs)
                except np.linalg.LinAlgError:
                    solution = None
                if solution is not None:
                    reduced = np.zeros_like(w)
                    reduced[free] = solution[:count]
                    direction = reduced
                else:
                    direction = project(w - gradient) - w
            elif not bool(free.all()):
                # 盒子活跃集（约束不在边界）：与下面的无约束分支同一条纪律——贴界键钉住后
                # 其余键在自由集上重解 Newton。没有这一格时，无约束方向被盒子削平可能不再是
                # 下降方向，Armijo 直接失败（ai-v16 的 10k 拟合：第 1 步线搜索失败，两条
                # D4 约束其实都还没活跃，gap 0.088 / 0.068 > margin 0.05）。
                reduced = None
                if bool(free.any()):
                    try:
                        reduced = np.zeros_like(direction)
                        reduced[free] = np.linalg.solve(
                            hessian[np.ix_(free, free)], -gradient[free]
                        )
                    except np.linalg.LinAlgError:
                        reduced = None
                if reduced is None or float(gradient @ reduced) >= 0.0:
                    reduced = project(w - gradient) - w
                direction = reduced
            # 否则（约束不在边界、盒子也无活跃键）：保留无约束 Newton。
            slope = float(gradient @ direction)
            if slope >= 0.0:
                direction = project(w - gradient) - w
                slope = float(gradient @ direction)
            if slope >= 0.0:
                converged = True
                break
            if np.array_equal(project(w + direction), w):
                direction = project(w - gradient) - w
                slope = float(gradient @ direction)
                if slope >= 0.0:
                    converged = True
                    break
            step_direction = direction
        elif trust_region > 0.0:
            # 活跃集：贴上界且梯度想再往上（g < 0）、贴下界且想再往下（g > 0）的键**钉住**；
            # 其余键在自由集上重解 Newton——整步被约束面挡住时若直接退到投影梯度，
            # 收敛会慢几十倍。判据用**梯度**而不是未约束的 Newton 方向：自由集解出来的
            # 方向可能把某个贴界键推出去，投影会把它整段削掉（Armijo 随即失败）。
            upper = anchor + trust_region
            lower = anchor - trust_region
            blocked = ((w >= upper - 1e-12) & (gradient < 0.0)) | (
                (w <= lower + 1e-12) & (gradient > 0.0)
            )
            free = ~blocked
            if not bool(free.all()):
                reduced: Any = None
                if bool(free.any()):
                    try:
                        reduced = np.zeros_like(direction)
                        reduced[free] = np.linalg.solve(
                            hessian[np.ix_(free, free)], -gradient[free]
                        )
                    except np.linalg.LinAlgError:
                        reduced = None
                if reduced is None or float(gradient @ reduced) >= 0.0:
                    # 兜底：投影梯度（凸集投影保证下降）；再不行 = 约束面上的驻点。
                    reduced = project(w - gradient) - w
                direction = reduced
            slope = float(gradient @ direction)
            if slope >= 0.0:
                converged = True
                break
            if np.array_equal(project(w + direction), w):
                # 整步被约束面削平（自由集耦合把某个贴界键推出去）：改走投影梯度。
                direction = project(w - gradient) - w
                slope = float(gradient @ direction)
                if slope >= 0.0:
                    converged = True
                    break
            step_direction = direction
        else:
            step_direction = direction
        step = 1.0
        for _ in range(30):
            candidate = project(w + step * step_direction)
            if trust_region > 0.0 and np.array_equal(candidate, w):
                converged = True
                break
            value = _objective(
                np, matrix, train_chosen, train_alt, train_y, train_weight,
                candidate, anchor, lambda_b,
            )
            if value <= loss + 1e-4 * step * slope:
                break
            step *= 0.5
        else:
            raise SystemExit(f"线搜索失败（λ_B={lambda_b}，第 {iteration} 步）")
        if converged:
            break
        # 无投影时保持 08c 的原式（`step * direction`），避免多余的减法舍入。
        moved = (
            float(np.max(np.abs(step * step_direction)))
            if trust_region <= 0.0
            else float(np.max(np.abs(candidate - w)))
        )
        if moved <= 1e-12:
            w = candidate
            converged = True
            break
        w = candidate
    else:
        gradient, hessian, loss, data_loss = _gradient_hessian(
            np, matrix, train_chosen, train_alt, train_y, train_weight,
            w, anchor, lambda_b,
        )

    final_gradient_inf = history[-1]["gradient_inf"] if history else float("nan")
    final_kkt = history[-1].get("kkt_inf") if history else None
    if constraints and trust_region > 0.0:
        # 约束步的终点在**最后一步之后**：最后一步可能只动了一点点但跨过了活跃集，
        # 用最后一步**开始前**的 KKT 会把已收敛的解误报成残差 0.025。终点重算一次。
        final_gradient, _hessian_final, _loss_final, _data_final = _gradient_hessian(
            np, matrix, train_chosen, train_alt, train_y, train_weight,
            w, anchor, lambda_b,
        )
        final_gradient_inf = float(np.max(np.abs(final_gradient)))
        final_kkt = float(np.max(np.abs(w - project(w - final_gradient))))
        converged = converged and final_kkt <= tolerance
    elif trust_region > 0.0 and history:
        # 约束面 / 盒子活跃集上，"投影后无位移"只是驻点近似；只有 KKT 残差到阈值才算收敛。
        converged = converged and float(history[-1].get("kkt_inf", float("inf"))) <= tolerance

    fitted = {
        key: float(value)
        for key, value in zip(keys, w, strict=True)
        if float(value) != float(weight_module.anchor(key))
    }
    quantized = {
        key: round(value * weight_module.WEIGHT_SCALE) for key, value in fitted.items()
    }
    integer_adjustments: dict[str, int] = {}
    if constraints:
        # 连续解贴着 margin、整数舍入把它掉到下面时，在整数表上补回（见函数 docstring；
        # 默认无约束路径不走这里 ⇒ 08c / ai-v14 的表仍逐字节不变）。
        anchor_int = {
            key: round(float(weight_module.anchor(key)) * weight_module.WEIGHT_SCALE)
            for key in keys
        }
        lower_int = (
            {
                key: round((float(value) - trust_region) * weight_module.WEIGHT_SCALE)
                for key, value in zip(keys, anchor, strict=True)
            }
            if trust_region > 0.0
            else None
        )
        upper_int = (
            {
                key: round((float(value) + trust_region) * weight_module.WEIGHT_SCALE)
                for key, value in zip(keys, anchor, strict=True)
            }
            if trust_region > 0.0
            else None
        )
        quantized, integer_adjustments = repair_quantized_constraints(
            quantized,
            keys=keys,
            anchor_int=anchor_int,
            constraints=constraints,
            scale=weight_module.WEIGHT_SCALE,
            lower_int=lower_int,
            upper_int=upper_int,
        )

    train_pairs_count = int(train_pairs.sum())
    train_scores = matrix.scores(w)
    train_delta = train_scores[train_chosen] - train_scores[train_alt]
    train_games = int(np.unique(query_seed[train_query]).size)
    train_block = {
        "games": train_games,
        "samples": int(train_query.sum()),
        "pairs": train_pairs_count,
        "pair_loss": float(data_loss),
        "mean_pair_loss": float(data_loss / train_pairs_count),
        "pair_weight_sum": float(train_weight.sum()),
        "accuracy": float(np.count_nonzero(train_delta > 0)) / train_pairs_count,
    }

    valid_block: dict[str, Any] | None = None
    if valid_mod > 0:
        valid_chosen = pair_chosen[valid_pairs]
        valid_alt = pair_alt[valid_pairs]
        valid_y = y_pair[valid_pairs]
        valid_scores = matrix.scores(w)
        valid_delta = valid_scores[valid_chosen] - valid_scores[valid_alt]
        valid_pointwise = np.logaddexp(0.0, -valid_y * valid_delta)
        valid_loss = float(valid_pointwise.sum())
        valid_pairs_count = len(valid_chosen)
        valid_block = {
            "games": int(np.unique(query_seed[valid_query]).size),
            "samples": int(valid_query.sum()),
            "pairs": valid_pairs_count,
            "pair_loss": valid_loss,
            # spec §2.3：valid 只报**未加权** pair log loss（= 每对 softplus 的均值）。
            "pair_log_loss": float(valid_loss / valid_pairs_count),
            "accuracy": float(np.count_nonzero(valid_delta > 0)) / valid_pairs_count,
        }

    trust_region_bound_keys = 0
    if trust_region > 0.0:
        trust_region_bound_keys = int(
            np.count_nonzero(np.abs(np.abs(w - anchor) - trust_region) <= 1e-12)
        )

    constraint_blocks: list[dict[str, Any]] = []
    if constraints:
        integer_values = [
            float(
                quantized.get(
                    key, round(weight_module.anchor(key) * weight_module.WEIGHT_SCALE)
                )
            )
            / weight_module.WEIGHT_SCALE
            for key in keys
        ]
        constraint_blocks = [
            semantic_constraints.report_block(constraint, w.tolist(), integer_values)
            for constraint in constraints
        ]

    report: dict[str, Any] = {
        "schema": "sgs.fit.pairwise.report.v2",
        "samples": samples.queries,
        "pairs": samples.pairs,
        "games": samples.games,
        "keys": len(keys),
        "lambda_b": float(lambda_b),
        "lose_weight": float(lose_weight),
        "trust_region": float(trust_region),
        "valid_mod": int(valid_mod),
        "constraints": constraint_blocks,
        "trust_region_bound_keys": trust_region_bound_keys,
        "target_scale": samples.scale,
        "target": "chosen-over-alternative",
        "outcome": (
            "pair weight only (behavior cloning): winner 1.0 / loser lose_weight"
        ),
        "data_sha256": samples.data_sha256 or None,
        "loss": float(loss),
        "pair_loss": float(data_loss),
        "mean_pair_loss": float(data_loss / train_pairs_count),
        "iterations": len(history),
        "converged": converged,
        "gradient_inf": final_gradient_inf,
        "kkt_inf": final_kkt,
        "elapsed_s": round(time.perf_counter() - started, 1),
        "history": history,
        "train": train_block,
        "valid": valid_block,
        "float_weights": fitted,
        "integer_weights": quantized,
        "anchor": {
            key: float(value) for key, value in zip(keys, anchor, strict=True)
        },
    }
    # 票 07：矩阵表示 / nnz / 估算 / 分块（auto 决策可复核；这是 report 的新增字段，
    # 权重渲染不读它们 ⇒ ai-v14 的 weights_data.py 字节不变）。
    report.update(matrix.plan.report())
    if integer_adjustments:
        # 整数量化修补的留痕（只有真挪过才有这一格；约束 gap 的整数读数已经反映修补后）。
        report["integer_adjustments"] = dict(integer_adjustments)
    if samples.buckets:
        report["buckets"] = dict(samples.buckets)
    return report


def render_weights_data(
    report: dict[str, Any], ac_rows: Iterable[tuple[str, int]] = ()
) -> str:
    """把报告渲染成 ``src/sgs/agents/weights_data.py`` 的**整块**源码。

    B 族来自成对拟合（本票），A / C 族由 ``--ac-report`` 从 08b 的首轮报告原样搬入
    （票面：A/C 是票 09 的输入，与决策无关）。行长固定、键序按字典序——同一份报告渲染
    两次逐字节相同。

    **配置行**（票 01）：报告里的 ``lose_weight`` / ``trust_region`` / ``valid_mod`` 非默认时，
    生成文件的模块 docstring 多一行配置读数（含 ``data_sha256``，票 02 要求落仓权重自带
    "用哪份样本拟合的"），**默认配置不写这一行**——默认路径必须与 08c 的落仓文件逐字节
    相同（票 01 验收 1）。语义约束（票 03）另占一行，记名字 / margin / 拟合 gap / 量化 gap。
    """
    shared = sorted(report["integer_weights"].items())
    position = sorted(tuple(row) for row in ac_rows)
    for key, _value in shared:
        if not key.startswith("b|"):
            raise SystemExit(f"成对拟合的报告里混进了非 B 键：{key!r}")
    for key, _value in position:
        if key.startswith("b|"):
            raise SystemExit(f"A / C 块里混进了 B 键：{key!r}")
    lose_weight = float(report.get("lose_weight", DEFAULT_LOSE_WEIGHT))
    trust_region = float(report.get("trust_region", DEFAULT_TRUST_REGION))
    valid_mod = int(report.get("valid_mod", DEFAULT_VALID_MOD))
    configuration = ""
    if (lose_weight, trust_region, valid_mod) != (
        DEFAULT_LOSE_WEIGHT,
        DEFAULT_TRUST_REGION,
        DEFAULT_VALID_MOD,
    ):
        data_sha = report.get("data_sha256")
        digest = f" · 数据 sha256 = {data_sha}" if data_sha else ""
        configuration = (
            f"配置：lose_weight = {lose_weight!r} · trust_region = {trust_region!r} · "
            f"valid_mod = {valid_mod}（默认 1.0 / 0 / 0 = 08c 等权无投影全量）{digest}。"
        )
    lines = [
        '"""拟合出来的整数权重（`ai-view` 票 08c；生成文件，**不要手改**）。',
        "",
        "由 ``tools/sgs_train/fit.py`` 整块重写；每行 = ``(键, round(w × 1000))``。",
        "B 族 = 成对偏好拟合（票 08c）；A / C 族沿用 08b 第一轮的值（票 09 的输入）。",
        f"样本 {report['samples']} 条询问 / {report['pairs']} 对 · 键 {report['keys']} 个 · "
        f"λ_B = {report['lambda_b']!r} · 目标量纲 S = {report['target_scale']!r}"
        "（行为克隆：选中动作恒被偏好）。",
    ]
    if configuration:
        lines.append(configuration)
    buckets = report.get("buckets")
    if buckets:
        lines.append(
            f"桶集：{','.join(buckets['set'])}（version {buckets['version']}；"
            "B 键按 u 展开成 b|<项名>@<u>）。"
        )
    for block in report.get("constraints", []):
        lines.append(
            f"语义约束：{block['name']} · margin = {block['margin']!r} · "
            f"拟合 gap = {block['gap']!r} · 整数量化 gap = {block.get('integer_gap')!r}"
            f"（整数量化满足 = {block.get('integer_satisfied')}）。"
        )
    adjustments = report.get("integer_adjustments")
    if adjustments:
        lines.append(
            "整数量化修补（保住约束 gap）："
            + "、".join(
                f"{key} {delta:+d} 格" for key, delta in sorted(adjustments.items())
            )
            + "。"
        )
    lines.extend(
        [
            '"""',
            "",
            "from __future__ import annotations",
            "",
            "__all__ = [",
            '    "FIT_LAMBDA",',
            '    "FIT_SAMPLES",',
            '    "IDENTITY_AC_ROWS",',
            '    "SHARED_B_ROWS",',
            "]",
            "",
            f"FIT_SAMPLES = {report['samples']}",
            "",
            f"FIT_LAMBDA = {float(report['lambda_b'])!r}",
            "",
            "SHARED_B_ROWS: tuple[tuple[str, int], ...] = (",
        ]
    )
    lines.extend(f"    ({key!r}, {value})," for key, value in shared)
    lines.append(")")
    lines.append("")
    lines.append("IDENTITY_AC_ROWS: tuple[tuple[str, int], ...] = (")
    lines.extend(f"    ({key!r}, {value})," for key, value in position)
    lines.append(")")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _ac_rows(path: Path) -> list[tuple[str, int]]:
    """从 08b 的拟合报告里取 A / C 族的整数值（B 族由本票重拟合，不收）。"""
    report = json.loads(path.read_text(encoding="utf-8"))
    rows = report.get("integer_weights")
    if not isinstance(rows, dict):
        raise SystemExit(f"{path} 不是拟合报告（缺 integer_weights）")
    return [
        (str(key), int(value))
        for key, value in rows.items()
        if not str(key).startswith("b|")
    ]


def parse_bucket_set(text: str | None) -> tuple[str, ...] | None:
    """CLI ``--bucket-set alive,phase`` → 预注册桶集；``None`` = 不启用（v2 路径）。

    空串 / 未知维度 / 顺序不对都 ``SystemExit``（与 loader 的 fail-closed 同一口径）。
    """
    if text is None:
        return None
    from sgs.agents import features

    names = tuple(part.strip() for part in str(text).split(",") if part.strip())
    try:
        return features.bucket_dimensions(names)
    except ValueError as error:
        raise SystemExit(f"--bucket-set 不合法：{error}") from error


def _build_parser() -> argparse.ArgumentParser:
    """CLI 定义（单独拆出来，测试不用跑拟合就能钉默认旋钮）。"""
    parser = argparse.ArgumentParser(prog="sgs_train.fit", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    collect = sub.add_parser("collect", help="跑自弈批并写样本文件（仓内 .venv）。")
    collect.add_argument("--games", type=int, required=True)
    collect.add_argument("--players", type=int, default=5)
    collect.add_argument("--mode", default="identity")
    collect.add_argument("--seed-start", type=int, default=90000)
    collect.add_argument("--workers", type=int, default=8)
    collect.add_argument(
        "--alternatives",
        type=int,
        default=ALTERNATIVES,
        help=f"每条询问保留的其它候选上限 K（缺省 {ALTERNATIVES}）",
    )
    collect.add_argument(
        "--bucket-set",
        default=None,
        help="局面桶集（逗号分隔；当前只登记 alive,phase；缺省 = v2 无桶）",
    )
    collect.add_argument(
        "--weights-ref",
        default=None,
        help="用 ai_eval 版本玩家采样本（如 ai-v13；缺省 = 主树玩家）",
    )
    collect.add_argument("--out", type=Path, required=True)
    collect.add_argument("--summary", type=Path, default=None)

    fit = sub.add_parser("fit", help="拟合并打印 weights_data.py（训练 venv）。")
    fit.add_argument("--samples", type=Path, required=True)
    fit.add_argument("--lambda-b", type=float, required=True, help="B 族的 λ（预注册网格之一）")
    fit.add_argument(
        "--lose-weight",
        type=float,
        default=DEFAULT_LOSE_WEIGHT,
        help="负方 pair 的样本权重（1.0 = 08c 等权；0.0 = 只用胜方 pair）",
    )
    fit.add_argument(
        "--trust-region",
        type=float,
        default=DEFAULT_TRUST_REGION,
        help="信任域 ε：‖w − 1‖∞ ≤ ε（0 = 关闭，08c 路径）",
    )
    fit.add_argument(
        "--valid-mod",
        type=int,
        default=DEFAULT_VALID_MOD,
        help="valid = seed %% valid_mod == 0（0 = 不切分，08c 路径）",
    )
    fit.add_argument(
        "--constraint",
        action="append",
        default=[],
        choices=("d4",),
        help="语义约束（票 03；可重复，当前只登记 d4 = 古锭刀先手）",
    )
    fit.add_argument(
        "--bucket-set",
        default=None,
        help="局面桶集（逗号分隔；给了就按 v3 展开 b|<项名>@<u>）",
    )
    fit.add_argument(
        "--matrix",
        default=AUTO_MATRIX,
        choices=MATRIX_KINDS,
        help=(
            "候选矩阵表示：auto（键 >128 或 dense 估算 >8GB ⇒ sparse）/ dense / sparse；"
            "等价性读数用显式 dense|sparse 各跑一遍同一份样本"
        ),
    )
    fit.add_argument(
        "--matrix-chunk",
        type=int,
        default=None,
        help="差矩阵分块（对）；缺省 dense 262144 / sparse 131072，超预算先调它",
    )
    fit.add_argument("--out", type=Path, default=None)
    fit.add_argument("--report", type=Path, default=None)
    fit.add_argument(
        "--ac-report",
        type=Path,
        default=None,
        help="08b 第一轮报告：把它的 A / C 族整数值原样并进 weights_data.py",
    )
    fit.add_argument("--max-iterations", type=int, default=60)
    fit.add_argument("--tolerance", type=float, default=1e-6)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "collect":
        summary = collect_games(
            range(args.seed_start, args.seed_start + args.games),
            players=args.players,
            mode=args.mode,
            workers=args.workers,
            alternatives=args.alternatives,
            bucket_set=parse_bucket_set(args.bucket_set),
            weights_ref=args.weights_ref,
            out_path=args.out,
        )
        text = json.dumps(summary, ensure_ascii=False, indent=2)
        print(text)
        if args.summary is not None:
            args.summary.parent.mkdir(parents=True, exist_ok=True)
            args.summary.write_text(text + "\n", encoding="utf-8")
        return 0

    samples = load_pair_samples(
        args.samples, bucket_set=parse_bucket_set(args.bucket_set)
    )
    constraints = tuple(
        constraint
        for name in args.constraint
        for constraint in semantic_constraints.build(name, samples.keys)
    )
    report = fit_pairwise(
        samples,
        lambda_b=args.lambda_b,
        lose_weight=args.lose_weight,
        trust_region=args.trust_region,
        valid_mod=args.valid_mod,
        max_iterations=args.max_iterations,
        tolerance=args.tolerance,
        constraints=constraints,
        matrix=args.matrix,
        matrix_chunk=args.matrix_chunk,
    )
    source = render_weights_data(
        report,
        () if args.ac_report is None else _ac_rows(args.ac_report),
    )
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    if args.out is not None:
        args.out.write_text(source, encoding="utf-8")
        print(f"已写 {args.out}", file=sys.stderr)
    else:
        print(source)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

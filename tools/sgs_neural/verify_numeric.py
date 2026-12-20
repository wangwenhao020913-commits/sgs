"""票 02 数值检查、微基准、64 局早测与成本投影（训练 venv 运行）。

本脚本只在**仓外训练 venv**（``../.venv-train``，NumPy）运行；门禁 ``.venv`` 不装 NumPy，
也不运行本脚本。它不做正式 BC / PPO 训练、不采集 12k、不跑开发 / 最终批：

1. 数值梯度检查（解析梯度 vs 中心差分）；
2. 参数计数核对、模型保存 / 加载往返、NumPy 与纯 Python 参照前向一致性；
3. ``neural-short-1`` 前 64 副的 **A 24 / B 24 / C 16** 早测：
   A = 三席 v16（仍为指定学习席构建快照 / 候选，模拟 BC 采集路径，无模型前向）；
   B = 1 个神经学习席（占位初始化，采样）+ 2 席 v16；
   C = 1 个神经学习席（占位初始化，采样）+ 1 个冻结神经快照（占位副本，确定性 argmax）
       + 1 席 v16；
4. 前向 / 反向 / 候选编码 / 采样微基准；
5. BC / BC+ / PPO 更新 / 检查点 / 重编码成本投影，**直接与 86,400 秒比较**。

固定线程：本脚本在 import NumPy 前把 BLAS / OpenMP 线程数设为 1，保证复算。早测的 64 副
全部来自已登记的 ``neural-short-1``；正式 PPO 端到端成本仍标“未测”，余下 448 副由票 04
用实际模型补齐。早测后只做一次最小 PPO 更新来验证反向路径，不保存更新后的权重。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import resource
import subprocess
import sys
import time
from collections import Counter
from threading import Event, Thread
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
for entry in (ROOT / "src", ROOT / "tools"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

# 固定线程必须在 NumPy 首次 import 之前生效。
for _thread_key in (
    "OPENBLAS_NUM_THREADS",
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
):
    os.environ[_thread_key] = "1"

import numpy as np  # noqa: E402

from ai_eval.versions import load_version  # noqa: E402
from sgs.engine import ai_stream  # noqa: E402
from sgs_neural.features import (  # noqa: E402
    ACTION_FEATURE_DIM,
    FEATURE_ENCODER_SHA,
    FEATURE_SCHEMA_SHA,
    STATE_FEATURE_DIM,
    encode_action_features,
    encode_state_features,
    snapshot_action_features,
)
from sgs_neural.model import (  # noqa: E402
    AdamW,
    ModelConfig,
    ModelError,
    NumpyModel,
    ReferenceModel,
    deterministic_choice,
    load_model,
    sample_index,
    save_model,
)
from sgs_neural.participants import outcome_label  # noqa: E402
from sgs_neural.queries import build_candidate_pool  # noqa: E402
from sgs_neural.seeds import (  # noqa: E402
    NEURAL_BATCH_SHA256,
    NEURAL_SHORT_REMAINING_DEALS,
    SHORT_EARLY_GROUP_SIZES,
    derive_neural_batch,
    short_early_cohort,
)
from sgs_neural.snapshot import (  # noqa: E402
    build_visible_snapshot,
    load_snapshot,
    snapshot_json,
)
from sgs_neural.whiteboard import whiteboard_engine  # noqa: E402

PLACEHOLDER_SEED = 20261220
PPO_DECISION_LIMIT = 256
TRAIN_BATCH = 256
FORMAL_GAMES = {"A": 12_000, "B": 56_552, "C": 19_048}
SHORT_GAMES = 512
SHORT_OVERHEAD_SECONDS = 0.9 * 3600.0
RESERVE_SECONDS = 1.0 * 3600.0
BC_TRAIN_GAMES = 10_000
BC_MAX_EPOCHS = 50
PPO_GAMES_PER_LINE = 24_000
PPO_B_SINGLE_GAMES = 31_000
PPO_C_DOUBLE_GAMES = 17_000
PPO_EPOCHS_PER_BLOCK = 4
AUX_GAMES_PER_LINE = 4_000
TOTAL_BUDGET_SECONDS = 86_400.0


class VerifyError(RuntimeError):
    """早测 / 数值检查 / 成本门失败。"""


@dataclass
class GroupMetrics:
    name: str
    games: int = 0
    wall_seconds: float = 0.0
    queries_total: int = 0
    play_queries_all: int = 0
    learning_decisions: int = 0
    frozen_decisions: int = 0
    accounted_decisions: int = 0
    sum_k: int = 0
    max_k: int = 0
    single_candidate: int = 0
    transform_candidates: int = 0
    designation_candidates: int = 0
    decisions_with_transform: int = 0
    decisions_with_designation: int = 0
    pool_seconds: float = 0.0
    snapshot_seconds: float = 0.0
    snapshot_serialize_seconds: float = 0.0
    snapshot_bytes_sum: int = 0
    snapshot_bytes_max: int = 0
    encode_seconds: float = 0.0
    forward_seconds: float = 0.0
    turns: int = 0
    peak_rss_mib: float = 0.0
    learning_seat_counts: Counter[int] = None  # type: ignore[assignment]
    frozen_seat_counts: Counter[int] = None  # type: ignore[assignment]
    queries_by_kind: Counter[str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        self.learning_seat_counts = Counter()
        self.frozen_seat_counts = Counter()
        self.queries_by_kind = Counter()

    def to_dict(self) -> dict[str, Any]:
        decisions = self.accounted_decisions
        avg_k = self.sum_k / decisions if decisions else 0.0
        transform_share = (
            self.transform_candidates / self.sum_k if self.sum_k else 0.0
        )
        designation_share = (
            self.designation_candidates / self.sum_k if self.sum_k else 0.0
        )
        decision_transform_share = (
            self.decisions_with_transform / decisions if decisions else 0.0
        )
        decision_designation_share = (
            self.decisions_with_designation / decisions if decisions else 0.0
        )
        games = max(1, self.games)
        return {
            "name": self.name,
            "games": self.games,
            "wall_seconds": self.wall_seconds,
            "seconds_per_game": self.wall_seconds / games,
            "queries_total": self.queries_total,
            "queries_per_game": self.queries_total / games,
            "play_queries_all": self.play_queries_all,
            "learning_decisions": self.learning_decisions,
            "frozen_decisions": self.frozen_decisions,
            "accounted_decisions": self.accounted_decisions,
            "accounted_decisions_per_game": self.accounted_decisions / games,
            "sum_k": self.sum_k,
            "avg_k": avg_k,
            "max_k": self.max_k,
            "single_candidate": self.single_candidate,
            "transform_candidates": self.transform_candidates,
            "designation_candidates": self.designation_candidates,
            "transform_candidate_share": transform_share,
            "designation_candidate_share": designation_share,
            "decisions_with_transform": self.decisions_with_transform,
            "decisions_with_designation": self.decisions_with_designation,
            "transform_decision_share": decision_transform_share,
            "designation_decision_share": decision_designation_share,
            "pool_seconds": self.pool_seconds,
            "snapshot_seconds": self.snapshot_seconds,
            "snapshot_serialize_seconds": self.snapshot_serialize_seconds,
            "snapshot_seconds_per_decision": self.snapshot_seconds / decisions
            if decisions
            else 0.0,
            "snapshot_serialize_seconds_per_decision": self.snapshot_serialize_seconds
            / decisions
            if decisions
            else 0.0,
            "snapshot_bytes_sum": self.snapshot_bytes_sum,
            "snapshot_bytes_mean": self.snapshot_bytes_sum / decisions
            if decisions
            else 0.0,
            "snapshot_bytes_max": self.snapshot_bytes_max,
            "encode_seconds": self.encode_seconds,
            "forward_seconds": self.forward_seconds,
            "encode_seconds_per_decision": self.encode_seconds / decisions
            if decisions
            else 0.0,
            "forward_seconds_per_decision": self.forward_seconds / decisions
            if decisions
            else 0.0,
            "turns": self.turns,
            "turns_per_game": self.turns / games,
            "peak_rss_mib": self.peak_rss_mib,
            "learning_seat_counts": {
                str(key): value for key, value in sorted(self.learning_seat_counts.items())
            },
            "frozen_seat_counts": {
                str(key): value for key, value in sorted(self.frozen_seat_counts.items())
            },
            "queries_by_kind": dict(sorted(self.queries_by_kind.items())),
        }


HEADER_ENVIRONMENT = {
    "threads": {
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "NUMEXPR_NUM_THREADS": "1",
    },
    "model_dtype": "float64",
}


def _sha8(text: str) -> int:
    return int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big")


def _git_state() -> dict[str, Any]:
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as error:
        return {"commit": None, "dirty": None, "error": str(error)}
    return {
        "commit": commit,
        "dirty": bool(status.strip()),
        "status_sha256": hashlib.sha256(status.encode("utf-8")).hexdigest()
        if status
        else hashlib.sha256(b"").hexdigest(),
    }


def _environment() -> dict[str, Any]:
    return {
        "python": sys.version.replace("\n", " "),
        "numpy": np.__version__,
        "platform": sys.platform,
        "cpu_count": os.cpu_count(),
        "threads": dict(HEADER_ENVIRONMENT["threads"]),
        "model_dtype": HEADER_ENVIRONMENT["model_dtype"],
        "peak_rss_mib_before_early": round(
            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2
        ),
    }


def _current_rss_mib() -> float:
    try:
        pages = int(Path("/proc/self/statm").read_text(encoding="ascii").split()[1])
        return pages * os.sysconf("SC_PAGE_SIZE") / (1024.0 * 1024.0)
    except (OSError, ValueError, IndexError):
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


class _RssSampler:
    """按 5 ms 采样的单组峰值 RSS（不依赖 /proc/self/clear_refs 的写权限）。"""

    def __init__(self, interval: float = 0.005) -> None:
        self.interval = interval
        self.peak_mib = 0.0
        self._stop = Event()
        self._thread: Thread | None = None

    def _sample(self) -> None:
        value = _current_rss_mib()
        if value > self.peak_mib:
            self.peak_mib = value

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self._sample()

    def __enter__(self) -> "_RssSampler":
        self.peak_mib = _current_rss_mib()
        self._stop.clear()
        self._thread = Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
        self._sample()


def _logprob_chosen(logits: Any, mask: Any, chosen: int) -> float:
    legal = np.asarray(mask, dtype=bool)
    values = np.asarray(logits, dtype=np.float64)[legal]
    if values.size == 0:
        raise VerifyError("没有合法候选")
    peak = float(np.max(values))
    logsum = peak + math.log(float(np.sum(np.exp(values - peak))))
    return float(logits[chosen]) - logsum


def _sample_rng(seed: int) -> random.Random:
    return random.Random(_sha8(f"neural-short-1:{seed}:policy-sample"))


class EarlyRunner:
    """一局早测驱动：按组替换指定座位的参与者，其余询问一律冻结 v16。"""

    def __init__(
        self,
        *,
        teacher_version: Any,
        feature_encoder_sha: str,
        feature_schema_sha: str,
        code_commit: str | None,
        environment: dict[str, Any],
        benchmark: dict[str, Any],
    ) -> None:
        self.teacher_version = teacher_version
        self.feature_encoder_sha = feature_encoder_sha
        self.feature_schema_sha = feature_schema_sha
        self.code_commit = code_commit
        self.environment = environment
        self.benchmark = benchmark

    def run_game(
        self,
        *,
        seed: int,
        group: str,
        game_index: int,
        learning_seat: int,
        frozen_seat: int | None,
        model: NumpyModel,
        frozen_model: NumpyModel | None,
        metrics: GroupMetrics,
        trajectories: list[dict[str, Any]],
    ) -> str:
        engine = whiteboard_engine(seed)
        teachers = tuple(
            self.teacher_version.player_class(ai_stream(seed, seat)) for seat in range(3)
        )

        class _NeverRespond:
            def respond(self, query):  # pragma: no cover - stop_when 先截停
                raise AssertionError(f"引擎不应直接询问占位参与者：{query!r}")

        unused = tuple(_NeverRespond() for _ in range(3))
        rng = _sample_rng(seed)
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
            metrics.queries_total += 1
            metrics.queries_by_kind[kind] += 1
            if kind == "PLAY_PHASE":
                metrics.play_queries_all += 1
                if query.actor == learning_seat:
                    metrics.learning_seat_counts[learning_seat] += 1
                    self._learning_decision(
                        engine=engine,
                        query=query,
                        seed=seed,
                        group=group,
                        game_index=game_index,
                        learning_seat=learning_seat,
                        model=model,
                        teacher=teachers[query.actor],
                        metrics=metrics,
                        trajectories=trajectories,
                        rng=rng,
                    )
                    continue
                if group == "C" and frozen_seat == query.actor:
                    metrics.frozen_seat_counts[query.actor] += 1
                    self._frozen_decision(
                        engine=engine,
                        query=query,
                        seed=seed,
                        learning_seat=learning_seat,
                        model=frozen_model,
                        metrics=metrics,
                    )
                    continue
            self._delegate(engine, query, teachers[query.actor])
        outcome = outcome_label(engine.pending_outcome, learning_seat)
        metrics.games += 1
        metrics.wall_seconds += time.perf_counter() - started
        metrics.turns += int(engine.state.turn_seq)
        return outcome

    def _delegate(self, engine: Any, query: Any, teacher: Any) -> None:
        engine.submit(teacher.respond(query))

    def _learning_decision(
        self,
        *,
        engine: Any,
        query: Any,
        seed: int,
        group: str,
        game_index: int,
        learning_seat: int,
        model: NumpyModel,
        teacher: Any,
        metrics: GroupMetrics,
        trajectories: list[dict[str, Any]],
        rng: random.Random,
    ) -> None:
        pool, snapshot, state, actions = self._measure_with_engine(
            engine=engine,
            query=query,
            seed=seed,
            learning_seat=learning_seat,
            policy_version="initial-placeholder" if group != "A" else "v16-all",
            metrics=metrics,
        )
        metrics.learning_decisions += 1
        if group == "A":
            # A 组三席 v16：只走采集 / 编码成本路径，动作仍由冻结 v16 提交。
            action = teacher.respond(query)
            engine.submit(action)
            return
        started = time.perf_counter()
        logits, value = model.score(
            state, actions, snapshot["body"]["candidate_mask"]
        )
        metrics.forward_seconds += time.perf_counter() - started
        chosen = sample_index(
            logits, snapshot["body"]["candidate_mask"], rng
        )
        if len(trajectories) < PPO_DECISION_LIMIT:
            trajectories.append(
                {
                    "game_index": game_index,
                    "state": np.asarray(state, dtype=np.float64),
                    "actions": np.asarray(actions, dtype=np.float64),
                    "mask": np.asarray(
                        snapshot["body"]["candidate_mask"], dtype=bool
                    ),
                    "chosen": chosen,
                    "old_logprob": _logprob_chosen(
                        logits, snapshot["body"]["candidate_mask"], chosen
                    ),
                    "old_value": float(value),
                }
            )
        try:
            engine.submit(pool.actions[chosen])
        except Exception as error:  # noqa: BLE001 - 早测路径必须 fail-closed
            raise VerifyError(
                f"学习动作被引擎拒绝（seed={seed} seq={query.seq} seat={query.actor}）："
                f"{type(error).__name__}: {error}"
            ) from error

    def _frozen_decision(
        self,
        *,
        engine: Any,
        query: Any,
        seed: int,
        learning_seat: int,
        model: NumpyModel | None,
        metrics: GroupMetrics,
    ) -> None:
        if model is None:
            raise VerifyError("C 组缺少冻结神经快照")
        pool, snapshot, state, actions = self._measure_with_engine(
            engine=engine,
            query=query,
            seed=seed,
            learning_seat=learning_seat,
            policy_version="frozen-placeholder",
            metrics=metrics,
        )
        metrics.frozen_decisions += 1
        started = time.perf_counter()
        logits, _value = model.score(
            state, actions, snapshot["body"]["candidate_mask"]
        )
        metrics.forward_seconds += time.perf_counter() - started
        chosen = deterministic_choice(
            logits, snapshot["body"]["candidate_mask"]
        )
        try:
            engine.submit(pool.actions[chosen])
        except Exception as error:  # noqa: BLE001
            raise VerifyError(
                f"冻结快照动作被引擎拒绝（seed={seed} seq={query.seq}）："
                f"{type(error).__name__}: {error}"
            ) from error

    def _measure_with_engine(
        self,
        *,
        engine: Any,
        query: Any,
        seed: int,
        learning_seat: int,
        policy_version: str,
        metrics: GroupMetrics,
    ) -> tuple[Any, Any, tuple[float, ...], list[tuple[float, ...]]]:
        started = time.perf_counter()
        pool = build_candidate_pool(
            query, seed=seed, learning_seat=learning_seat, engine=engine
        )
        metrics.pool_seconds += time.perf_counter() - started
        started = time.perf_counter()
        snapshot = build_visible_snapshot(
            query,
            seed=seed,
            learning_seat=learning_seat,
            candidate_pool=pool,
            teacher_version="ai-v16",
            policy_version=policy_version,
            code_commit=self.code_commit,
            environment=self.environment,
            feature_encoder_sha=self.feature_encoder_sha,
            feature_schema_sha=self.feature_schema_sha,
        )
        metrics.snapshot_seconds += time.perf_counter() - started
        started = time.perf_counter()
        serialized = snapshot_json(snapshot)
        metrics.snapshot_serialize_seconds += time.perf_counter() - started
        serialized_bytes = len(serialized.encode("utf-8"))
        metrics.snapshot_bytes_sum += serialized_bytes
        metrics.snapshot_bytes_max = max(metrics.snapshot_bytes_max, serialized_bytes)
        started = time.perf_counter()
        state = encode_state_features(snapshot)
        actions = list(snapshot_action_features(snapshot))
        metrics.encode_seconds += time.perf_counter() - started
        if self.benchmark.get("snapshot") is None:
            self.benchmark["snapshot"] = snapshot
        elif self.benchmark.get("snapshot_with_special") is None and (
            any("transform" in source for source in pool.sources)
            or any("designation" in source for source in pool.sources)
        ):
            self.benchmark["snapshot_with_special"] = snapshot
        metrics.accounted_decisions += 1
        metrics.sum_k += len(pool)
        metrics.max_k = max(metrics.max_k, len(pool))
        if len(pool) == 1:
            metrics.single_candidate += 1
        transform = any("transform" in source for source in pool.sources)
        designation = any("designation" in source for source in pool.sources)
        if transform:
            metrics.decisions_with_transform += 1
        if designation:
            metrics.decisions_with_designation += 1
        for sources in pool.sources:
            if "transform" in sources:
                metrics.transform_candidates += 1
            if "designation" in sources:
                metrics.designation_candidates += 1
        return pool, snapshot, state, actions


def _gradient_check() -> dict[str, Any]:
    """多种子场景的解析梯度 vs 中心差分（含稳定 BCE / 裁剪 / 合法平局）。"""
    rng = np.random.default_rng(20261220)
    batch, count = 4, 3
    states = rng.normal(size=(batch, STATE_FEATURE_DIM))
    actions = rng.normal(size=(batch, count, ACTION_FEATURE_DIM))
    mask = np.array(
        [
            [True, True, False],
            [True, False, True],
            [True, True, True],
            [True, True, False],
        ],
        dtype=bool,
    )
    chosen = np.array([0, 2, 1, 0], dtype=np.int64)
    labels = np.array([1.0, 0.0, 0.5, 0.5], dtype=np.float64)
    advantages = np.array([1.0, -1.0, 0.5, -0.5], dtype=np.float64)
    scenarios: list[dict[str, Any]] = []
    overall_checked = 0
    overall_max_abs = 0.0
    overall_max_rel = 0.0
    tolerance = 1e-5
    epsilon = 1e-6

    def run_scenario(
        name: str,
        *,
        value_scale: float = 0.0,
        value_bias: float = 0.0,
        clip_active: bool = False,
    ) -> None:
        nonlocal overall_checked, overall_max_abs, overall_max_rel
        model = NumpyModel(seed=17)
        if value_scale:
            model.parameters["value_w"][:] = rng.normal(
                0.0, value_scale, size=model.parameters["value_w"].shape
            )
        if value_bias:
            model.parameters["value_b"][:] = value_bias
        forward = model.forward_arrays(states, actions, mask)
        current = np.array(
            [
                _logprob_chosen(forward["logits_masked"][row], mask[row], int(chosen[row]))
                for row in range(batch)
            ]
        )
        old_logprobs = current.copy()
        if clip_active:
            old_logprobs = current + np.array([0.0, 0.0, -0.5, 0.5])
        result = model.loss_and_gradients(
            states,
            actions,
            mask,
            chosen,
            old_logprobs,
            advantages,
            labels,
            clip=0.2,
            value_coef=0.5,
        )
        if not all(
            bool(np.all(np.isfinite(gradient)))
            for gradient in result["gradients"].values()
        ):
            raise VerifyError(f"{name}：解析梯度含非有限数")
        if not math.isfinite(result["value_loss"]):
            raise VerifyError(f"{name}：价值 BCE 非有限")
        if clip_active and result["clipped_fraction"] <= 0.0:
            raise VerifyError(f"{name}：PPO 裁剪没有实际生效")
        if not clip_active and result["clipped_fraction"] > 0.0:
            raise VerifyError(f"{name}：未触发裁剪的场景出现了裁剪")
        # 独立按 logits 稳定式核算 BCE（避免只看模型自报的 loss）。
        value_logit = forward["value_logit"]
        reference_bce = float(
            np.mean(
                np.maximum(value_logit, 0.0)
                - value_logit * labels
                + np.log1p(np.exp(-np.abs(value_logit)))
            )
        )
        if not math.isfinite(reference_bce) or not math.isclose(
            result["value_loss"], reference_bce, rel_tol=0.0, abs_tol=1e-9
        ):
            raise VerifyError(
                f"{name}：稳定 BCE 与 logits 参考不一致"
                f"（{result['value_loss']} vs {reference_bce}）"
            )
        checked = 0
        max_abs = 0.0
        max_rel = 0.0
        for parameter_name, array in model.parameters.items():
            flat = array.reshape(-1)
            gradient = result["gradients"][parameter_name].reshape(-1)
            indices = rng.choice(
                flat.size, size=min(3, flat.size), replace=False
            )
            for raw_index in indices:
                index = int(raw_index)
                original = float(flat[index])
                flat[index] = original + epsilon
                plus = model.loss_and_gradients(
                    states, actions, mask, chosen, old_logprobs, advantages, labels
                )["total_loss"]
                flat[index] = original - epsilon
                minus = model.loss_and_gradients(
                    states, actions, mask, chosen, old_logprobs, advantages, labels
                )["total_loss"]
                flat[index] = original
                numeric = (plus - minus) / (2.0 * epsilon)
                analytic = float(gradient[index])
                absolute = abs(numeric - analytic)
                relative = absolute / max(1.0, abs(numeric), abs(analytic))
                checked += 1
                max_abs = max(max_abs, absolute)
                max_rel = max(max_rel, relative)
                if not math.isfinite(absolute) or relative > tolerance:
                    raise VerifyError(
                        f"{name} 数值梯度不通过：{parameter_name}[{index}]"
                        f" numeric={numeric} analytic={analytic}"
                        f" abs={absolute} rel={relative}"
                    )
        if checked < 30:
            raise VerifyError(f"{name} 梯度检查覆盖过少：{checked}")
        scenarios.append(
            {
                "name": name,
                "checked_scalars": checked,
                "max_abs_error": max_abs,
                "max_relative_error": max_rel,
                "loss_total": result["total_loss"],
                "loss_policy": result["policy_loss"],
                "loss_value": result["value_loss"],
                "value_logit_min": result["value_logit_min"],
                "value_logit_max": result["value_logit_max"],
                "value_mean": result["value_mean"],
                "clipped_fraction": result["clipped_fraction"],
                "labels": labels.tolist(),
                "passed": True,
            }
        )
        overall_checked += checked
        overall_max_abs = max(overall_max_abs, max_abs)
        overall_max_rel = max(overall_max_rel, max_rel)

    run_scenario("nonzero_value_head_with_draw_labels", value_scale=0.1, value_bias=0.2)
    run_scenario("extreme_positive_value_logits", value_bias=1000.0)
    run_scenario("extreme_negative_value_logits", value_bias=-1000.0)
    run_scenario(
        "ppo_clip_active_nonzero_value_head",
        value_scale=0.1,
        value_bias=0.2,
        clip_active=True,
    )
    return {
        "checked_scalars": overall_checked,
        "max_abs_error": overall_max_abs,
        "max_relative_error": overall_max_rel,
        "epsilon": epsilon,
        "tolerance": tolerance,
        "passed": True,
        "scenarios": scenarios,
    }


def _setup_benchmark(*, teacher_ref: str = "ai-v16", count: int = 24) -> dict[str, Any]:
    """只测建局 / 载入对手初始化，不跑任何一局；种子不属于研究批。"""
    if count <= 0:
        raise VerifyError("setup benchmark 需要正数样本")
    seed_base = 6_000_000_000
    seeds = [seed_base + index for index in range(count)]
    started = time.perf_counter()
    version = load_version(teacher_ref, repo_root=ROOT)
    v16_load_seconds = time.perf_counter() - started
    engine_seconds: list[float] = []
    teacher_seconds: list[float] = []
    for seed in seeds:
        started = time.perf_counter()
        engine = whiteboard_engine(seed)
        engine_seconds.append(time.perf_counter() - started)
        started = time.perf_counter()
        players = tuple(
            version.player_class(ai_stream(seed, seat)) for seat in range(3)
        )
        teacher_seconds.append(time.perf_counter() - started)
        del engine, players
    per_game_engine = sum(engine_seconds) / count
    per_game_teachers = sum(teacher_seconds) / count
    return {
        "teacher_ref": teacher_ref,
        "samples": count,
        "seed_base": seed_base,
        "seed_scope": "synthetic_setup_probe_not_a_study_game",
        "engine_seconds_per_game": per_game_engine,
        "teacher_objects_seconds_per_game": per_game_teachers,
        "per_game_setup_seconds": per_game_engine + per_game_teachers,
        "v16_load_seconds_per_process": v16_load_seconds,
        "note": "Early 64 局墙钟在引擎 / 教师对象创建之后才开始；这里补回每局建局初始化成本。",
    }


def _training_memory_probe(*, batch: int = TRAIN_BATCH, k: int = 32) -> dict[str, Any]:
    """单次训练批（B=256,K=32）的 RSS 采样；不更新任何正式模型 / 不保存权重。"""
    baseline = _current_rss_mib()
    model = NumpyModel(seed=29)
    optimizer = AdamW(model.parameters)
    rng = np.random.default_rng(20261224)
    with _RssSampler() as sampler:
        states = rng.normal(size=(batch, STATE_FEATURE_DIM))
        actions = rng.normal(size=(batch, k, ACTION_FEATURE_DIM))
        mask = np.ones((batch, k), dtype=bool)
        chosen = np.zeros(batch, dtype=np.int64)
        forward = model.forward_arrays(states, actions, mask)
        old = np.array(
            [
                _logprob_chosen(forward["logits_masked"][row], mask[row], 0)
                for row in range(batch)
            ],
            dtype=np.float64,
        )
        advantages = rng.normal(size=batch)
        labels = rng.choice(
            np.array([0.0, 0.5, 1.0], dtype=np.float64), size=batch
        )
        result = model.loss_and_gradients(
            states, actions, mask, chosen, old, advantages, labels
        )
        optimizer.step(model.parameters, result["gradients"])
    return {
        "batch": batch,
        "k": k,
        "baseline_rss_mib": baseline,
        "peak_rss_mib": sampler.peak_mib,
        "incremental_rss_mib": sampler.peak_mib - baseline,
        "note": "含模型参数 / 梯度 / AdamW 状态与 float64 训练批；不含特征缓存读缓冲。",
    }


def _contract_checks() -> dict[str, Any]:
    """P1-2：训练 / 推理 / 采样路径的严格输入契约回归（禁止静默广播 / 转整数 / 转布尔）。"""
    model = NumpyModel(seed=23)
    rng = np.random.default_rng(20261223)
    states = rng.normal(size=(2, STATE_FEATURE_DIM))
    actions = rng.normal(size=(2, 3, ACTION_FEATURE_DIM))
    mask = np.array([[True, True, False], [True, False, True]], dtype=bool)
    chosen = np.array([0, 2], dtype=np.int64)
    labels = np.array([1.0, 0.5], dtype=np.float64)
    advantages = np.array([1.0, -0.5], dtype=np.float64)
    forward = model.forward_arrays(states, actions, mask)
    old = np.array(
        [
            _logprob_chosen(forward["logits_masked"][0], mask[0], 0),
            _logprob_chosen(forward["logits_masked"][1], mask[1], 2),
        ],
        dtype=np.float64,
    )

    def valid_loss() -> None:
        model.loss_and_gradients(
            states, actions, mask, chosen, old, advantages, labels
        )

    valid_loss()
    valid_python_numeric = model.loss_and_gradients(
        states.tolist(),
        actions.tolist(),
        mask.tolist(),
        chosen.tolist(),
        old.tolist(),
        advantages.tolist(),
        labels.tolist(),
    )
    single_logits, single_value = model.score(states[0], actions[0], mask[0])
    if len(single_logits) != 3 or not math.isfinite(single_value):
        raise VerifyError("单询问 score 合法输入返回异常")
    cases: list[dict[str, Any]] = []

    def expect_error(name: str, callback) -> None:
        try:
            callback()
        except ModelError:
            cases.append({"name": name, "rejected": True})
            return
        raise VerifyError(f"输入契约未拒绝：{name}")

    expect_error(
        "labels_broadcast_shape_1_to_batch_2",
        lambda: model.loss_and_gradients(
            states, actions, mask, chosen, old, advantages,
            np.array([1.0], dtype=np.float64),
        ),
    )
    expect_error(
        "label_not_in_zero_half_one",
        lambda: model.loss_and_gradients(
            states, actions, mask, chosen, old, advantages,
            np.array([1.0, 0.25], dtype=np.float64),
        ),
    )
    expect_error(
        "label_bool_dtype",
        lambda: model.loss_and_gradients(
            states, actions, mask, chosen, old, advantages,
            np.array([True, False], dtype=bool),
        ),
    )
    expect_error(
        "label_string_dtype",
        lambda: model.loss_and_gradients(
            states, actions, mask, chosen, old, advantages,
            np.array(["1", "0"]),
        ),
    )
    expect_error(
        "chosen_float_dtype",
        lambda: model.loss_and_gradients(
            states, actions, mask, np.array([0.0, 2.0]), old, advantages, labels
        ),
    )
    expect_error(
        "chosen_bool_dtype",
        lambda: model.loss_and_gradients(
            states, actions, mask, np.array([True, False]), old, advantages, labels
        ),
    )
    expect_error(
        "chosen_points_to_masked_candidate",
        lambda: model.loss_and_gradients(
            states, actions, mask, np.array([2, 0]), old, advantages, labels
        ),
    )
    expect_error(
        "chosen_out_of_range",
        lambda: model.loss_and_gradients(
            states, actions, mask, np.array([0, 3]), old, advantages, labels
        ),
    )
    expect_error(
        "mask_int_dtype_no_bool_coercion",
        lambda: model.loss_and_gradients(
            states, actions, mask.astype(np.int64), chosen, old, advantages, labels
        ),
    )
    expect_error(
        "mask_all_false_row",
        lambda: model.loss_and_gradients(
            states, actions,
            np.array([[True, True, False], [False, False, False]], dtype=bool),
            chosen, old, advantages, labels,
        ),
    )
    expect_error(
        "mask_wrong_ndim",
        lambda: model.loss_and_gradients(
            states, actions, mask[0], chosen, old, advantages, labels
        ),
    )
    expect_error(
        "states_int_dtype",
        lambda: model.loss_and_gradients(
            (states * 10).astype(np.int64), actions, mask, chosen, old, advantages, labels
        ),
    )
    expect_error(
        "actions_int_dtype",
        lambda: model.loss_and_gradients(
            states, (actions * 10).astype(np.int64), mask, chosen, old, advantages, labels
        ),
    )
    bad_states = states.copy()
    bad_states[0, 0] = np.nan
    expect_error(
        "states_nonfinite",
        lambda: model.loss_and_gradients(
            bad_states, actions, mask, chosen, old, advantages, labels
        ),
    )
    bad_actions = actions.copy()
    bad_actions[0, 0, 0] = np.inf
    expect_error(
        "actions_nonfinite",
        lambda: model.loss_and_gradients(
            states, bad_actions, mask, chosen, old, advantages, labels
        ),
    )
    bad_old = old.copy()
    bad_old[0] = np.nan
    expect_error(
        "old_logprobs_nonfinite",
        lambda: model.loss_and_gradients(
            states, actions, mask, chosen, bad_old, advantages, labels
        ),
    )
    expect_error(
        "old_logprobs_int_dtype",
        lambda: model.loss_and_gradients(
            states, actions, mask, chosen, np.array([0, 1]), advantages, labels
        ),
    )
    expect_error(
        "advantages_wrong_length",
        lambda: model.loss_and_gradients(
            states, actions, mask, chosen, old, np.array([1.0]), labels
        ),
    )
    expect_error(
        "states_wrong_ndim",
        lambda: model.loss_and_gradients(
            states[0], actions, mask, chosen, old, advantages, labels
        ),
    )
    expect_error(
        "states_actions_batch_mismatch",
        lambda: model.loss_and_gradients(
            states[:1], actions, mask, chosen[:1], old[:1], advantages[:1], labels[:1]
        ),
    )
    expect_error(
        "inference_mask_int_dtype",
        lambda: model.forward_arrays(states, actions, mask.astype(np.int64)),
    )
    expect_error(
        "inference_nonfinite_state",
        lambda: model.forward_arrays(bad_states, actions, mask),
    )
    import random as _random

    expect_error(
        "sample_mask_int_dtype",
        lambda: sample_index([1.0, 2.0], [1, 1], _random.Random(0)),
    )
    expect_error(
        "deterministic_choice_mask_int_dtype",
        lambda: deterministic_choice([1.0, 2.0], [1, 1]),
    )
    expect_error(
        "sample_nan_logit",
        lambda: sample_index([math.nan, 1.0], [True, True], _random.Random(0)),
    )
    expect_error(
        "reference_model_mask_int_dtype",
        lambda: ReferenceModel().score(
            [0.0] * STATE_FEATURE_DIM,
            [[0.0] * ACTION_FEATURE_DIM],
            [1],
        ),
    )
    # P1-2 第三轮：Python 数字列表中混入 bool 不得被 np.asarray 静默提升。
    expect_error(
        "labels_mixed_python_bool",
        lambda: model.loss_and_gradients(
            states, actions, mask, chosen, old, advantages, [1.0, True]
        ),
    )
    expect_error(
        "labels_mixed_python_numpy_bool",
        lambda: model.loss_and_gradients(
            states, actions, mask, chosen, old, advantages,
            [1.0, np.bool_(False)],
        ),
    )
    expect_error(
        "chosen_mixed_python_bool",
        lambda: model.loss_and_gradients(
            states, actions, mask, [0, True], old, advantages, labels
        ),
    )
    expect_error(
        "advantages_mixed_python_bool",
        lambda: model.loss_and_gradients(
            states, actions, mask, chosen, old, [1.0, False], labels
        ),
    )
    expect_error(
        "old_logprobs_mixed_python_bool",
        lambda: model.loss_and_gradients(
            states, actions, mask, chosen, [0.0, True], advantages, labels
        ),
    )
    states_mixed = states.tolist()
    states_mixed[0][0] = True
    expect_error(
        "states_mixed_python_bool",
        lambda: model.loss_and_gradients(
            states_mixed, actions, mask, chosen, old, advantages, labels
        ),
    )
    actions_mixed = actions.tolist()
    actions_mixed[0][0][0] = False
    expect_error(
        "actions_mixed_python_bool",
        lambda: model.loss_and_gradients(
            states, actions_mixed, mask, chosen, old, advantages, labels
        ),
    )
    expect_error(
        "states_numpy_bool_dtype",
        lambda: model.loss_and_gradients(
            np.ones_like(states, dtype=bool), actions, mask, chosen, old, advantages, labels
        ),
    )
    # P1-2 第三轮：score 只接受单询问；批量 / 任意 batch 维必须拒绝。
    expect_error(
        "score_batched_states",
        lambda: model.score(states, actions, mask),
    )
    expect_error(
        "score_batched_actions",
        lambda: model.score(states[0], actions, mask[0]),
    )
    expect_error(
        "score_batched_mask",
        lambda: model.score(states[0], actions[0], mask),
    )
    expect_error(
        "score_batch_of_one_still_rejected",
        lambda: model.score(states[:1], actions[:1], mask[:1]),
    )
    # 批量推理明确走 forward_arrays，仍接受 B>1。
    batch_forward = model.forward_arrays(states, actions, mask)
    if tuple(batch_forward["logits_masked"].shape) != (2, 3):
        raise VerifyError("forward_arrays 批量返回形状异常")
    return {
        "passed": True,
        "valid_case": True,
        "valid_python_numeric_lists": True,
        "valid_single_score": True,
        "valid_batch_forward_arrays": True,
        "cases": cases,
        "note": "遵守 dtype / shape / 有限性 / 批次长度 / 合法候选；不静默广播或转换；"
        "Python 混合列表在 np.asarray 前拒绝混入 bool；score 拒绝 batch 维。",
    }


def _save_load_check(
    output_dir: Path,
    initial_model: NumpyModel,
    *,
    code_commit: str | None,
    environment: dict[str, Any],
) -> tuple[NumpyModel, NumpyModel, dict[str, Any]]:
    model_dir = output_dir / "placeholder-model"
    if model_dir.exists():
        for child in model_dir.iterdir():
            if child.is_file():
                child.unlink()
    started = time.perf_counter()
    manifest = save_model(
        initial_model,
        model_dir,
        code_commit=code_commit,
        environment=environment,
    )
    save_seconds = time.perf_counter() - started
    started = time.perf_counter()
    loaded = load_model(model_dir)
    load_seconds = time.perf_counter() - started
    if loaded.weights_sha256() != initial_model.weights_sha256():
        raise VerifyError("模型保存 / 加载权重 hash 不一致")
    loaded_again = load_model(model_dir)
    if loaded_again.weights_sha256() != initial_model.weights_sha256():
        raise VerifyError("冻结副本加载权重 hash 不一致")
    return loaded, loaded_again, {
        "manifest": manifest,
        "save_seconds": save_seconds,
        "load_seconds": load_seconds,
        "model_dir": str(model_dir),
        "arrays_file_bytes": (model_dir / "arrays.npz").stat().st_size,
        "roundtrip_weights_sha256_equal": True,
    }


def _model_parity(
    model: NumpyModel, snapshot: dict[str, Any]
) -> dict[str, Any]:
    state = encode_state_features(snapshot)
    actions = list(snapshot_action_features(snapshot))
    mask = list(snapshot["body"]["candidate_mask"])
    numpy_logits, numpy_value = model.score(state, actions, mask)
    reference = ReferenceModel(
        model.config,
        parameters={name: value.tolist() for name, value in model.parameters.items()},
    )
    reference_logits, reference_value = reference.score(state, actions, mask)
    numpy_logits_array = np.asarray(numpy_logits, dtype=np.float64)
    reference_logits_array = np.asarray(reference_logits, dtype=np.float64)
    legal = np.asarray(mask, dtype=bool)
    logit_error = float(
        np.max(np.abs(numpy_logits_array[legal] - reference_logits_array[legal]))
    )
    value_error = abs(float(numpy_value) - float(reference_value))
    if logit_error > 1e-9 or value_error > 1e-12:
        raise VerifyError(
            f"NumPy / 纯 Python 参照前向不一致：logit={logit_error} value={value_error}"
        )
    return {
        "candidates": len(actions),
        "max_logit_abs_error": logit_error,
        "value_abs_error": value_error,
        "passed": True,
    }


def _training_benchmark(
    model: NumpyModel,
    *,
    k_values: list[int],
    batch: int = TRAIN_BATCH,
    repeats: int = 8,
) -> dict[str, Any]:
    rng = np.random.default_rng(20261220)
    output: dict[str, Any] = {}
    for k in sorted(set(k_values)):
        if k <= 0:
            continue
        states = rng.normal(size=(batch, model.config.state_dim))
        actions = rng.normal(size=(batch, k, model.config.action_dim))
        mask = np.ones((batch, k), dtype=bool)
        chosen = np.zeros(batch, dtype=np.int64)
        forward = model.forward_arrays(states, actions, mask)
        old = np.array(
            [
                _logprob_chosen(forward["logits_masked"][index], mask[index], 0)
                for index in range(batch)
            ]
        )
        advantages = rng.normal(size=batch)
        labels = rng.choice(np.array([0.0, 0.5, 1.0]), size=batch)
        optimizer = AdamW(model.parameters)
        # 预热一次，避免首次 BLAS 初始化进入计时。
        warm = model.loss_and_gradients(
            states, actions, mask, chosen, old, advantages, labels
        )
        optimizer.step(model.parameters, warm["gradients"])
        started = time.perf_counter()
        for _ in range(repeats):
            result = model.loss_and_gradients(
                states, actions, mask, chosen, old, advantages, labels
            )
            optimizer.step(model.parameters, result["gradients"])
        elapsed = time.perf_counter() - started
        output[str(k)] = {
            "batch": batch,
            "repeats": repeats,
            "seconds": elapsed,
            "seconds_per_decision": elapsed / (batch * repeats),
            "seconds_per_batch": elapsed / repeats,
            "total_loss_after": result["total_loss"],
            "policy_loss_after": result["policy_loss"],
            "value_loss_after": result["value_loss"],
        }
    return output


def _forward_benchmark(
    model: NumpyModel, *, k_values: list[int], repeats: int = 20
) -> dict[str, Any]:
    rng = np.random.default_rng(20261221)
    output: dict[str, Any] = {}
    for k in sorted(set(k_values)):
        if k <= 0:
            continue
        states = rng.normal(size=(1, model.config.state_dim))
        actions = rng.normal(size=(1, k, model.config.action_dim))
        mask = np.ones((1, k), dtype=bool)
        model.forward_arrays(states, actions, mask)
        started = time.perf_counter()
        for _ in range(repeats * 10):
            model.forward_arrays(states, actions, mask)
        elapsed = time.perf_counter() - started
        batch_states = rng.normal(size=(TRAIN_BATCH, model.config.state_dim))
        batch_actions = rng.normal(
            size=(TRAIN_BATCH, k, model.config.action_dim)
        )
        batch_mask = np.ones((TRAIN_BATCH, k), dtype=bool)
        model.forward_arrays(batch_states, batch_actions, batch_mask)
        started = time.perf_counter()
        for _ in range(repeats):
            model.forward_arrays(batch_states, batch_actions, batch_mask)
        batch_elapsed = time.perf_counter() - started
        output[str(k)] = {
            "single_decision_seconds": elapsed / (repeats * 10),
            "batch": TRAIN_BATCH,
            "batch_forward_seconds_per_decision": batch_elapsed
            / (TRAIN_BATCH * repeats),
            "batch_forward_seconds_per_batch": batch_elapsed / repeats,
        }
    return output


def _encoder_benchmark(
    snapshot: dict[str, Any], *, k_values: list[int], repeats: int
) -> dict[str, Any]:
    state_repeats = 200
    candidates = list(snapshot["body"]["candidates"])
    signatures = list(snapshot["body"]["candidate_material_signatures"])
    if not candidates:
        raise VerifyError("编码微基准需要至少一条候选")
    if len(signatures) != len(candidates):
        raise VerifyError("编码微基准需要候选与材料签名同长")
    started = time.perf_counter()
    for _ in range(state_repeats):
        encode_state_features(snapshot)
    state_seconds = time.perf_counter() - started
    result: dict[str, Any] = {
        "state_repeats": state_repeats,
        "state_seconds": state_seconds,
        "state_seconds_per_encode": state_seconds / state_repeats,
        "actions": {},
    }
    for k in sorted(set(k_values)):
        if k <= 0:
            continue
        padded = [
            (candidates[index % len(candidates)], signatures[index % len(candidates)])
            for index in range(k)
        ]
        encode_action_features(padded[0][0], material_signature=padded[0][1])
        started = time.perf_counter()
        for _ in range(repeats):
            for candidate, signature in padded:
                encode_action_features(candidate, material_signature=signature)
        elapsed = time.perf_counter() - started
        result["actions"][str(k)] = {
            "repeats": repeats,
            "seconds": elapsed,
            "seconds_per_candidate": elapsed / (repeats * k),
            "seconds_per_decision": elapsed / repeats,
        }
    return result


def _snapshot_io_benchmark(snapshot: dict[str, Any], *, repeats: int = 50) -> dict[str, Any]:
    text = snapshot_json(snapshot)
    started = time.perf_counter()
    for _ in range(repeats):
        load_snapshot(text)
    elapsed = time.perf_counter() - started
    return {
        "serialized_bytes": len(text.encode("utf-8")),
        "repeats": repeats,
        "load_seconds": elapsed,
        "load_seconds_per_decision": elapsed / repeats,
        "note": "load_snapshot 包含 schema 校验与独立副本，是从已保存快照重编码的输入成本。",
    }


def _sampling_benchmark(*, k: int, repeats: int = 20000) -> dict[str, Any]:
    rng = random.Random(20261222)
    logits = [float(index % 7) * 0.1 for index in range(k)]
    mask = [True] * k
    sample_index(logits, mask, rng)
    started = time.perf_counter()
    for _ in range(repeats):
        sample_index(logits, mask, rng)
    elapsed = time.perf_counter() - started
    return {
        "k": k,
        "repeats": repeats,
        "seconds": elapsed,
        "seconds_per_sample": elapsed / repeats,
    }


def _one_ppo_update(
    model: NumpyModel, trajectories: list[dict[str, Any]], game_outcomes: dict[int, str]
) -> dict[str, Any]:
    if not trajectories:
        raise VerifyError("没有可用的学习轨迹，无法验证 PPO 更新路径")
    batch = len(trajectories)
    chosen = np.array([item["chosen"] for item in trajectories], dtype=np.int64)
    max_k = max(item["actions"].shape[0] for item in trajectories)
    states = np.stack([item["state"] for item in trajectories], axis=0)
    actions = np.zeros((batch, max_k, model.config.action_dim), dtype=np.float64)
    mask = np.zeros((batch, max_k), dtype=bool)
    for index, item in enumerate(trajectories):
        k = item["actions"].shape[0]
        actions[index, :k] = item["actions"]
        mask[index, :k] = item["mask"]
    old_logprobs = np.array([item["old_logprob"] for item in trajectories])
    old_values = np.array([item["old_value"] for item in trajectories])
    labels = np.zeros(batch, dtype=np.float64)
    rewards = np.zeros(batch, dtype=np.float64)
    for index, item in enumerate(trajectories):
        outcome = game_outcomes[item["game_index"]]
        if outcome == "win":
            labels[index] = 1.0
            rewards[index] = 1.0
        elif outcome == "loss":
            labels[index] = 0.0
            rewards[index] = -1.0
        elif outcome == "draw":
            labels[index] = 0.5
            rewards[index] = 0.0
        else:
            raise VerifyError(f"学习轨迹的终局标签非法：{outcome!r}")
    advantages = rewards - (2.0 * old_values - 1.0)
    optimizer = AdamW(model.parameters)
    started = time.perf_counter()
    result = model.loss_and_gradients(
        states,
        actions,
        mask,
        chosen,
        old_logprobs,
        advantages,
        labels,
        clip=0.2,
        value_coef=0.5,
    )
    optimizer_step = optimizer.step(model.parameters, result["gradients"])
    elapsed = time.perf_counter() - started
    return {
        "decisions": batch,
        "max_k": max_k,
        "wall_seconds": elapsed,
        "loss_total": result["total_loss"],
        "loss_policy": result["policy_loss"],
        "loss_value": result["value_loss"],
        "mean_ratio": result["mean_ratio"],
        "clipped_fraction": result["clipped_fraction"],
        "grad_norm": optimizer_step["grad_norm"],
        "clipped_grad_scale": optimizer_step["clipped_grad_scale"],
        "optimizer": "AdamW(lr=3e-4, wd=1e-4, grad_clip=0.5)",
        "note": "早测只做一次最小 PPO 更新以验证反向路径；不保存更新后的权重，不是正式训练。",
    }


def _cost_projection(
    metrics: dict[str, GroupMetrics],
    *,
    forward: dict[str, Any],
    training: dict[str, Any],
    encoder: dict[str, Any],
    sampling: dict[str, Any],
    save_load: dict[str, Any],
    snapshot_io: dict[str, Any],
    setup: dict[str, Any],
    one_update: dict[str, Any],
    memory_probe: dict[str, Any] | None = None,
) -> dict[str, Any]:
    a, b, c = metrics["A"], metrics["B"], metrics["C"]
    for name, group in (("A", a), ("B", b), ("C", c)):
        if group.games <= 0:
            raise VerifyError(f"{name} 组没有完成任何一局")
    t_game = {
        "A": a.wall_seconds / a.games,
        "B": b.wall_seconds / b.games,
        "C": c.wall_seconds / c.games,
    }
    formal_game_seconds = {
        "A": FORMAL_GAMES["A"] * t_game["A"],
        "B": FORMAL_GAMES["B"] * t_game["B"],
        "C": FORMAL_GAMES["C"] * t_game["C"],
    }
    formal_total = sum(formal_game_seconds.values())
    formal_games_total = sum(FORMAL_GAMES.values())
    # 512 短测按早测 64 副的 A/B/C 配比放大 8 倍；与早测 64 不重复计。
    short_game_seconds = 8.0 * (
        24 * t_game["A"] + 24 * t_game["B"] + 16 * t_game["C"]
    )
    per_game_setup = float(setup["per_game_setup_seconds"])
    formal_setup_seconds = formal_games_total * per_game_setup
    short_setup_seconds = SHORT_GAMES * per_game_setup
    # 进程级载入（每 worker 一次）：8 workers × 4 个阶段启动的保守假设。
    worker_count = 8
    stage_starts = 4
    process_setup_seconds = (
        worker_count
        * stage_starts
        * (
            float(setup["v16_load_seconds_per_process"])
            + float(save_load["load_seconds"])
        )
    )
    # 训练成本用早测观察到的最大 K 作保守上界。
    k_bc = max(1, a.max_k)
    k_ppo = max(1, max(b.max_k, c.max_k))
    train_bc = training[str(k_bc)]["seconds_per_decision"]
    train_ppo = training[str(k_ppo)]["seconds_per_decision"]
    encode_state = encoder["state_seconds_per_encode"]
    encode_action = encoder["actions"][str(k_bc)]["seconds_per_candidate"]
    snapshot_load = snapshot_io["load_seconds_per_decision"]
    reencode_bc = snapshot_load + encode_state + k_bc * encode_action
    reencode_ppo = snapshot_load + encode_state + k_ppo * encode_action
    forward_bc = forward[str(k_bc)]["batch_forward_seconds_per_decision"]
    d_a = a.learning_decisions / max(1, a.games)
    d_b = b.learning_decisions / max(1, b.games)
    d_c = c.learning_decisions / max(1, c.games)
    bc_train_decisions = BC_TRAIN_GAMES * d_a
    validation_decisions = 1_000 * d_a
    # 正式 PPO 单神经席 31,000 副在 B、双神经席 17,000 副在 C。
    ppo_decisions = PPO_B_SINGLE_GAMES * d_b + PPO_C_DOUBLE_GAMES * d_c
    bc_aux = 2 * bc_train_decisions * train_bc
    checkpoints = 50 + 2 + 2 * (PPO_GAMES_PER_LINE // 4_000)
    checkpoint_seconds = checkpoints * (
        save_load["save_seconds"] + save_load["load_seconds"]
    )
    fixed_seconds = (
        formal_total
        + formal_setup_seconds
        + short_game_seconds
        + short_setup_seconds
        + SHORT_OVERHEAD_SECONDS
        + process_setup_seconds
        + RESERVE_SECONDS
    )

    # 方案 A（正式计划）：特征缓存。BC / BC+ / PPO 辅助模仿共享训练演示缓存；
    # 验证集首次编码一次；PPO on-policy 每块缓存一次并在 4 epoch 内复用。
    cached_training = {
        "bc_train_cache_build_seconds": bc_train_decisions * reencode_bc,
        "bc_validation_cache_build_seconds": validation_decisions * reencode_bc,
        "bc_train_epochs_seconds": bc_train_decisions * BC_MAX_EPOCHS * train_bc,
        "bc_validation_epochs_seconds": validation_decisions
        * BC_MAX_EPOCHS
        * forward_bc,
        "bc_plus_seconds": bc_train_decisions * train_bc,
        "ppo_cache_build_seconds": ppo_decisions * reencode_ppo,
        "ppo_update_seconds": ppo_decisions * PPO_EPOCHS_PER_BLOCK * train_ppo,
        "ppo_aux_imitation_seconds": bc_aux,
        "checkpoint_seconds": checkpoint_seconds,
    }
    cached_bc_total = (
        cached_training["bc_train_cache_build_seconds"]
        + cached_training["bc_validation_cache_build_seconds"]
        + cached_training["bc_train_epochs_seconds"]
        + cached_training["bc_validation_epochs_seconds"]
    )
    cached_bc_plus_total = cached_training["bc_plus_seconds"]
    cached_ppo_total = (
        cached_training["ppo_cache_build_seconds"]
        + cached_training["ppo_update_seconds"]
        + cached_training["ppo_aux_imitation_seconds"]
    )
    cached_training_total = (
        cached_bc_total + cached_bc_plus_total + cached_ppo_total + checkpoint_seconds
    )
    cached_total = fixed_seconds + cached_training_total

    # 方案 B（审计 / 上界）：每个训练 epoch 从已保存快照重编码；PPO 4 个 epoch 全部重编码
    # （修正旧投影只算 1 次、漏 3 次）。PPO 辅助模仿仍复用训练演示缓存，不重复算。
    reencode_training = {
        "bc_train_epochs_seconds": bc_train_decisions
        * BC_MAX_EPOCHS
        * (train_bc + reencode_bc),
        "bc_validation_epochs_seconds": validation_decisions
        * BC_MAX_EPOCHS
        * (forward_bc + reencode_bc),
        "bc_plus_seconds": bc_train_decisions * (train_bc + reencode_bc),
        "ppo_epochs_seconds": ppo_decisions
        * PPO_EPOCHS_PER_BLOCK
        * (train_ppo + reencode_ppo),
        "ppo_aux_imitation_seconds": bc_aux,
        "checkpoint_seconds": checkpoint_seconds,
    }
    reencode_bc_total = (
        reencode_training["bc_train_epochs_seconds"]
        + reencode_training["bc_validation_epochs_seconds"]
    )
    reencode_bc_plus_total = reencode_training["bc_plus_seconds"]
    reencode_ppo_total = (
        reencode_training["ppo_epochs_seconds"]
        + reencode_training["ppo_aux_imitation_seconds"]
    )
    reencode_training_total = (
        reencode_bc_total
        + reencode_bc_plus_total
        + reencode_ppo_total
        + checkpoint_seconds
    )
    reencode_total = fixed_seconds + reencode_training_total

    # 特征缓存：S/A 维 float32、变长 K（actions/offsets/masks）+ float32 state。
    avg_k_a = a.sum_k / max(1, a.accounted_decisions)
    avg_k_b = b.sum_k / max(1, b.accounted_decisions)
    avg_k_c = c.sum_k / max(1, c.accounted_decisions)

    def cache_bytes(decisions: float, k: float) -> int:
        return int(
            round(
                decisions
                * (
                    STATE_FEATURE_DIM * 4
                    + k * ACTION_FEATURE_DIM * 4
                    + k
                    + 8
                )
            )
        )

    bc_train_cache_bytes = cache_bytes(bc_train_decisions, avg_k_a)
    bc_validation_cache_bytes = cache_bytes(validation_decisions, avg_k_a)
    ppo_b_block_bytes = cache_bytes(1_000 * d_b, avg_k_b)
    ppo_c_block_bytes = cache_bytes(1_000 * d_c, avg_k_c)
    batch_buffer_bytes = TRAIN_BATCH * (
        STATE_FEATURE_DIM * 4
        + k_bc * ACTION_FEATURE_DIM * 4
        + k_bc
    )
    base_peak = (
        float(memory_probe["peak_rss_mib"])
        if memory_probe is not None
        else float(source_peak_rss_mib(metrics))
    )
    projected_worker_peak_mib = base_peak + batch_buffer_bytes / (1024.0 * 1024.0)
    cache_plan = {
        "formal_plan": "cached_features",
        "storage": {
            "format": (
                "按 split/块的 memmap 分片：states float32 (N,S) + actions float32 "
                "(sum K,A) + offsets int64 (N+1) + masks uint8 (sum K)；manifest 绑定"
                "快照批 sha、encoder sha 与 feature schema sha"
            ),
            "cache_root": "每次研究的 run 目录内（gitignored），不落产品目录",
            "bc_train_cache_bytes": bc_train_cache_bytes,
            "bc_validation_cache_bytes": bc_validation_cache_bytes,
            "ppo_block_single_neural_bytes": ppo_b_block_bytes,
            "ppo_block_double_neural_bytes": ppo_c_block_bytes,
            "ppo_concurrent_two_lines_block_bytes": ppo_b_block_bytes
            + ppo_c_block_bytes,
            "note": (
                "PPO 只保留当前 1,000 副收集块的完整特征；更新完丢弃完整快照与缓存，"
                "永久账本不存完整特征张量。"
            ),
        },
        "peak_memory": {
            "training_batch": TRAIN_BATCH,
            "k_for_buffer": k_bc,
            "batch_cache_buffer_mib": batch_buffer_bytes / (1024.0 * 1024.0),
            "measured_training_step_peak_rss_mib": base_peak,
            "projected_worker_peak_rss_mib": projected_worker_peak_mib,
            "worker_limit_mib": 1024.0,
            "parent_limit_mib": 2048.0,
            "total_limit_mib": 10240.0,
            "projected_8_workers_rss_mib": projected_worker_peak_mib * 8.0,
            "within_memory_limits": (
                projected_worker_peak_mib <= 1024.0
                and projected_worker_peak_mib * 8.0 <= 10240.0
            ),
            "note": (
                "不把训练集全量缓存读入内存：训练/验证按 256 决策批用 memmap 切片读取；"
                "峰值 = 进程基线 + 单批训练工作集 + 一批缓存读缓冲。"
            ),
        },
        "binding": "snapshot_batch_sha + feature_encoder_sha + feature_schema_sha；任一不符即重建/拒绝",
        "cache_reuse": {
            "bc_train": "BC 50 epoch 与 BC+ 一个完整 pass、PPO 辅助模仿共用同一训练演示缓存",
            "bc_validation": "首次编码一次，50 epoch 验证前向复用",
            "ppo_on_policy": "每 1,000 副块首次编码一次，4 个 PPO epoch 复用；块后丢弃",
        },
    }

    cached_scheme = {
        "name": "cached_features",
        "description": "正式计划：一次建缓存，训练 epoch 读缓存。",
        "training": cached_training,
        "bc_total_seconds": cached_bc_total,
        "bc_plus_total_seconds": cached_bc_plus_total,
        "ppo_total_seconds": cached_ppo_total,
        "training_total_seconds": cached_training_total,
        "game_execution_seconds": formal_total + short_game_seconds,
        "setup_seconds": formal_setup_seconds + short_setup_seconds + process_setup_seconds,
        "total_seconds": cached_total,
        "budget_fraction": cached_total / TOTAL_BUDGET_SECONDS,
        "within_budget": cached_total <= TOTAL_BUDGET_SECONDS,
    }
    reencode_scheme = {
        "name": "reencode_each_epoch",
        "description": "审计上界：BC 50 epoch、验证 50 epoch、BC+ 1 pass、PPO 4 epoch 都重编码。",
        "training": reencode_training,
        "bc_total_seconds": reencode_bc_total,
        "bc_plus_total_seconds": reencode_bc_plus_total,
        "ppo_total_seconds": reencode_ppo_total,
        "training_total_seconds": reencode_training_total,
        "game_execution_seconds": formal_total + short_game_seconds,
        "setup_seconds": formal_setup_seconds + short_setup_seconds + process_setup_seconds,
        "total_seconds": reencode_total,
        "budget_fraction": reencode_total / TOTAL_BUDGET_SECONDS,
        "within_budget": reencode_total <= TOTAL_BUDGET_SECONDS,
    }
    return {
        "budget_seconds": TOTAL_BUDGET_SECONDS,
        "formal_games": dict(FORMAL_GAMES),
        "formal_games_total": formal_games_total,
        "second_per_game": t_game,
        "formal_game_seconds": formal_game_seconds,
        "formal_game_seconds_total": formal_total,
        "formal_setup_seconds": formal_setup_seconds,
        "short_test": {
            "games": SHORT_GAMES,
            "early_games_already_measured": 64,
            "remaining_games": NEURAL_SHORT_REMAINING_DEALS,
            "remaining_games_measured_here": False,
            "projection_assumption": "余下 448 副沿用早测 64 副的 A/B/C=24/24/16 配比放大 8 倍",
            "game_seconds": short_game_seconds,
            "setup_seconds": short_setup_seconds,
            "overhead_seconds": SHORT_OVERHEAD_SECONDS,
        },
        "process_setup_seconds": process_setup_seconds,
        "process_setup_assumption": {
            "workers": worker_count,
            "stage_starts": stage_starts,
            "per_stage_seconds": setup["v16_load_seconds_per_process"]
            + save_load["load_seconds"],
        },
        "setup_measurement": setup,
        "training_volume": {
            "bc_train_decisions": bc_train_decisions,
            "bc_validation_decisions": validation_decisions,
            "ppo_learning_decisions": ppo_decisions,
            "formal_ppo_game_mix": {
                "B_single_neural": PPO_B_SINGLE_GAMES,
                "C_double_neural": PPO_C_DOUBLE_GAMES,
            },
            "bc_epochs_upper_bound": BC_MAX_EPOCHS,
            "k_bc": k_bc,
            "k_ppo": k_ppo,
            "seconds_per_decision_bc": train_bc,
            "seconds_per_decision_ppo": train_ppo,
            "forward_seconds_per_decision_bc": forward_bc,
            "snapshot_load_seconds_per_decision": snapshot_load,
            "reencode_seconds_per_decision_bc": reencode_bc,
            "reencode_seconds_per_decision_ppo": reencode_ppo,
        },
        "cache_plan": cache_plan,
        "schemes": {
            "cached_features": cached_scheme,
            "reencode_each_epoch": reencode_scheme,
        },
        "training": cached_training,
        "reserve_seconds": RESERVE_SECONDS,
        "total_seconds": cached_total,
        "total_seconds_reencode_each_epoch_upper_bound": reencode_total,
        "within_budget": cached_scheme["within_budget"],
        "within_budget_cached_features": cached_scheme["within_budget"],
        "within_budget_reencode_each_epoch": reencode_scheme["within_budget"],
        "formal_ppo_end_to_end_untested": True,
        "limitations": [
            "正式 PPO 端到端成本仍未测；余下 448 副短测由票 04 用实际 BC/PPO 模型补齐。",
            "早测 B/C 是占位初始化模型；game 墙钟与训练微基准沿用保留的 64 局报告，"
            "本轮不重跑对局，也不消耗余下 448 局。",
            "训练微基准使用含 PPO-Clip 与价值 BCE 的全损失，作为动作 CE 的保守上界；"
            "正式计划使用特征缓存，重编码方案只作审计上界。",
            "每局建局初始化（引擎 + v16 教师对象）由新的 setup 微基准补回；"
            "每 worker 载入按 8 workers × 4 阶段启动保守计。",
            "磁盘实际写入 / fsync 仍由票 04 端到端复测；缓存实现与哈希校验由票 03 落。",
        ],
        "microbench": {
            "forward": forward,
            "training": training,
            "encoder": encoder,
            "snapshot_io": snapshot_io,
            "sampling": sampling,
            "setup": setup,
            "memory_probe": memory_probe,
            "one_ppo_update": one_update,
        },
    }


def source_peak_rss_mib(metrics: dict[str, GroupMetrics]) -> float:
    return max((group.peak_rss_mib for group in metrics.values()), default=0.0)


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _group_metrics_from_report(report: dict[str, Any]) -> dict[str, GroupMetrics]:
    groups = report.get("early", {}).get("groups")
    if not isinstance(groups, dict) or set(groups) != {"A", "B", "C"}:
        raise VerifyError("原报告缺少 A/B/C 早测组")
    metrics: dict[str, GroupMetrics] = {}
    for name in ("A", "B", "C"):
        row = groups[name]
        required = (
            "games",
            "wall_seconds",
            "learning_decisions",
            "frozen_decisions",
            "accounted_decisions",
            "sum_k",
            "max_k",
        )
        missing = [key for key in required if key not in row]
        if missing:
            raise VerifyError(f"原报告 {name} 组缺少字段：{missing}")
        metrics[name] = GroupMetrics(
            name=name,
            games=int(row["games"]),
            wall_seconds=float(row["wall_seconds"]),
            learning_decisions=int(row["learning_decisions"]),
            frozen_decisions=int(row["frozen_decisions"]),
            accounted_decisions=int(row["accounted_decisions"]),
            sum_k=int(row["sum_k"]),
            max_k=int(row["max_k"]),
            peak_rss_mib=float(row.get("peak_rss_mib", 0.0)),
        )
    return metrics


def _revision_report(
    source_path: Path,
    *,
    output_dir: Path,
    git_state: dict[str, Any],
    environment: dict[str, Any],
) -> dict[str, Any]:
    """只做修订后的数值检查与成本重聚合；不跑 64 局、不消耗余下 448 局。"""
    try:
        source = json.loads(source_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise VerifyError(f"源报告读取失败：{error}") from error
    if not isinstance(source, dict):
        raise VerifyError("源报告不是 JSON 对象")
    for key in ("early", "microbench", "save_load", "feature", "cost_projection"):
        if key not in source:
            raise VerifyError(f"源报告缺少 {key}，不能重聚合成本")
    source_encoder = source["feature"].get("encoder_sha256")
    source_schema = source["feature"].get("schema_sha256")
    if not isinstance(source_encoder, str) or not isinstance(source_schema, str):
        raise VerifyError("源报告缺少 feature.encoder_sha256 / feature.schema_sha256")
    if source.get("early", {}).get("total_games") != 64:
        raise VerifyError("源报告不是预登记的 64 局早测（total_games != 64）")
    source_report_sha = _file_sha256(source_path)
    metrics = _group_metrics_from_report(source)
    setup = _setup_benchmark()
    memory_probe = _training_memory_probe(k=max(1, metrics["A"].max_k))
    gradient = _gradient_check()
    contracts = _contract_checks()
    micro = source["microbench"]
    required_micro = ("forward", "training", "encoder", "snapshot_io", "sampling")
    missing_micro = [key for key in required_micro if key not in micro]
    if missing_micro:
        raise VerifyError(f"源报告 microbench 缺少：{missing_micro}")
    cost = _cost_projection(
        metrics,
        forward=micro["forward"],
        training=micro["training"],
        encoder=micro["encoder"],
        sampling=micro["sampling"],
        save_load=source["save_load"],
        snapshot_io=micro["snapshot_io"],
        setup=setup,
        one_update=source.get("ppo_update"),
        memory_probe=memory_probe,
    )
    placeholder_dir = source_path.parent / "placeholder-model"
    manifest_path = placeholder_dir / "manifest.json"
    arrays_path = placeholder_dir / "arrays.npz"
    if manifest_path.is_file() and arrays_path.is_file():
        try:
            placeholder_manifest = json.loads(
                manifest_path.read_text(encoding="utf-8")
            )
        except (OSError, ValueError) as error:
            raise VerifyError(f"占位模型 manifest 读取失败：{error}") from error
        placeholder = {
            "path": str(placeholder_dir),
            "manifest_sha256": _file_sha256(manifest_path),
            "arrays_sha256": _file_sha256(arrays_path),
            "manifest_feature_encoder_sha": placeholder_manifest.get(
                "feature_encoder_sha"
            ),
            "manifest_feature_schema_sha": placeholder_manifest.get(
                "feature_schema_sha"
            ),
            "weights_sha256": placeholder_manifest.get("weights_sha256"),
            "parameter_count": placeholder_manifest.get("parameter_count"),
            "note": "原占位模型原样保留；它绑定旧编码器摘要，新校验不使用、不覆盖它。",
        }
    else:
        raise VerifyError(f"原占位模型缺失：{placeholder_dir}")
    old_total = source.get("cost_projection", {}).get("total_seconds")
    report = {
        "ticket": "02-network-revision",
        "stage": "revision",
        "started_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "finished_at_utc": None,
        "git": git_state,
        "environment": environment,
        "no_new_games": True,
        "new_games_executed": 0,
        "remaining_448_untouched": True,
        "source_report": {
            "path": str(source_path),
            "sha256": source_report_sha,
            "games": 64,
            "original_total_seconds": old_total,
            "original_encoder_sha256": source_encoder,
            "original_feature_schema_sha256": source_schema,
        },
        "feature": {
            "state_dim": STATE_FEATURE_DIM,
            "action_dim": ACTION_FEATURE_DIM,
            "encoder_sha256": FEATURE_ENCODER_SHA,
            "schema_sha256": FEATURE_SCHEMA_SHA,
        },
        "encoder_change": {
            "source_encoder_sha256": source_encoder,
            "new_encoder_sha256": FEATURE_ENCODER_SHA,
            "encoder_changed": source_encoder != FEATURE_ENCODER_SHA,
            "source_feature_schema_sha256": source_schema,
            "new_feature_schema_sha256": FEATURE_SCHEMA_SHA,
            "schema_changed": source_schema != FEATURE_SCHEMA_SHA,
            "applicability": {
                "game_timings": "沿用原 64 局报告（旧编码器实测）；本轮未重跑对局。",
                "training_update_microbench": "沿用原报告微基准；P2-2 稳定 BCE 与 P1-2 严格校验另由本轮数值回归验证，不据新微基准改成本。",
                "setup_memory": "本轮新测（引擎 / 教师建局初始化、单批训练内存、布局）。",
                "numeric_checks": "本轮新编码器 + 新模型校验；梯度 / 契约 / BCE / 裁剪回归均在修订目录。",
                "formal_runs": "正式运行必须使用新编码器摘要；票 04 端到端短测重新计游戏墙钟。",
                "original_placeholder_model": "原样保留并绑定旧编码器摘要，不能作为新编码器下的推理权重。",
            },
        },
        "original_placeholder_model": placeholder,
        "gradient_check": gradient,
        "contract_checks": contracts,
        "setup": setup,
        "training_memory_probe": memory_probe,
        "cost_projection": cost,
        "seed_batches": source.get("seeds"),
    }
    report["encoder_change"]["new_feature_schema_sha256"] = FEATURE_SCHEMA_SHA
    report["finished_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    report["peak_rss_mib"] = round(
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2
    )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        default=str(ROOT / ".scratch" / "ai-neural-pilot" / "ticket02-early"),
        help="早测 JSON / 占位模型输出目录（研究产物，不应进 Git）",
    )
    parser.add_argument(
        "--stage",
        choices=("all", "numeric", "revision"),
        default="all",
        help=(
            "numeric=梯度/微基准/保存加载；all=全部（含 64 局早测与成本投影）；"
            "revision=读原 64 局报告，只跑修订数值检查并重聚合成本（不重跑对局）"
        ),
    )
    parser.add_argument(
        "--source-report",
        default=None,
        help="revision 模式的原 64 局报告 JSON 路径",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="允许覆盖输出目录里已存在的 report.json（默认拒绝，保护原报告）",
    )
    parser.add_argument("--skip-early", action="store_true", help="等同于 --stage numeric")
    args = parser.parse_args(argv)
    stage = "numeric" if args.skip_early else args.stage
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / "report.json"
    if report_path.exists() and not args.overwrite:
        raise VerifyError(
            f"输出报告已存在，拒绝覆盖：{report_path}（换 --output-dir，或显式 --overwrite）"
        )
    git_state = _git_state()
    code_commit = git_state.get("commit")
    environment = _environment()
    if stage == "revision":
        if args.source_report is None:
            raise VerifyError("--stage revision 必须给 --source-report")
        source_path = Path(args.source_report)
        if (
            source_path.resolve() == report_path.resolve()
            or source_path.parent.resolve() == output_dir.resolve()
        ):
            raise VerifyError("revision 输出目录不得与源报告目录重合")
        report = _revision_report(
            source_path,
            output_dir=output_dir,
            git_state=git_state,
            environment=environment,
        )
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(f"revision report: {report_path}")
        print("no new games executed; original 64-game report and placeholder model preserved")
        gradient = report["gradient_check"]
        print(
            f"gradient check: {gradient['checked_scalars']} scalars in "
            f"{len(gradient['scenarios'])} scenarios, passed={gradient['passed']}"
        )
        print(
            "contract checks: "
            f"{sum(1 for case in report['contract_checks']['cases'] if case['rejected'])} "
            "invalid inputs rejected"
        )
        projection = report["cost_projection"]
        for name, scheme in projection["schemes"].items():
            print(
                f"  {name}: total={scheme['total_seconds']:.1f}s "
                f"within_24h={scheme['within_budget']}"
            )
        print(
            "  encoder: "
            f"{report['encoder_change']['source_encoder_sha256']} -> "
            f"{report['encoder_change']['new_encoder_sha256']}"
        )
        return 0
    report: dict[str, Any] = {
        "ticket": "02-network",
        "stage": stage,
        "started_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "git": git_state,
        "environment": environment,
        "feature": {
            "state_dim": STATE_FEATURE_DIM,
            "action_dim": ACTION_FEATURE_DIM,
            "schema_sha256": FEATURE_SCHEMA_SHA,
            "encoder_sha256": FEATURE_ENCODER_SHA,
            "snapshot_schema_version": 1,
        },
        "model": {
            "architecture": "sgs_neural_shared_mlp_v1",
            "config": {
                "state_dim": STATE_FEATURE_DIM,
                "action_dim": ACTION_FEATURE_DIM,
                "state_hidden": [128, 128],
                "action_hidden": [64, 64],
                "policy_hidden": 64,
            },
            "parameter_count": ModelConfig().parameter_count(),
            "placeholder_init_seed": PLACEHOLDER_SEED,
            "dtype": "float64",
        },
        "seeds": {
            "neural-short-1": {
                "deals": 512,
                "sha256": NEURAL_BATCH_SHA256["neural-short-1"],
            },
            "early_groups": {
                name: {
                    "deals": deals,
                    "first_seed": short_early_cohort()[name][0],
                    "last_seed": short_early_cohort()[name][-1],
                }
                for name, deals in SHORT_EARLY_GROUP_SIZES
            },
            "remaining": NEURAL_SHORT_REMAINING_DEALS,
            "learning_seat_rule": "64 副按 neural-short-1 种子序编号 i，学习席 = i % 3",
            "c_frozen_seat_rule": "C 组冻结快照席位 = (学习席 + 1) % 3",
        },
        "gradient_check": None,
        "save_load": None,
        "model_parity": None,
        "early": None,
    }
    if stage in ("all", "numeric"):
        report["gradient_check"] = _gradient_check()
        initial_model = NumpyModel(seed=PLACEHOLDER_SEED)
        loaded, frozen, save_load_info = _save_load_check(
            output_dir,
            initial_model,
            code_commit=code_commit,
            environment=environment,
        )
        report["save_load"] = {
            key: save_load_info[key]
            for key in (
                "save_seconds",
                "load_seconds",
                "model_dir",
                "arrays_file_bytes",
                "roundtrip_weights_sha256_equal",
            )
        }
        report["save_load"]["manifest"] = {
            key: save_load_info["manifest"][key]
            for key in (
                "format_version",
                "architecture",
                "parameter_count",
                "parameter_count_expected",
                "weights_sha256",
                "feature_schema_sha",
                "feature_encoder_sha",
                "array_names",
                "code_commit",
                "environment",
            )
        }
        # 这里先用一个真实 snapshot 做 parity；若只跑 numeric 则从一小局采集一个。
        model = loaded
        if stage == "numeric":
            # 仅取一个 1 局样本做 parity（非早测样本、不记账、不进任何批）。
            parity_snapshot = _single_snapshot_for_parity()
            report["model_parity"] = _model_parity(model, parity_snapshot)
        if stage == "all":
            report["_internal"] = {
                "model": model,
                "frozen": frozen,
                "initial_model": initial_model,
                "save_load_info": save_load_info,
            }
    if stage == "all":
        internal = report.pop("_internal")
        model = internal["model"]
        frozen = internal["frozen"]
        save_load_info = internal["save_load_info"]
        teacher_version = load_version("ai-v16", repo_root=ROOT)
        if teacher_version.commit is None:
            raise VerifyError("ai-v16 缺少 commit 溯源")
        benchmark: dict[str, Any] = {}
        runner = EarlyRunner(
            teacher_version=teacher_version,
            feature_encoder_sha=FEATURE_ENCODER_SHA,
            feature_schema_sha=FEATURE_SCHEMA_SHA,
            code_commit=code_commit,
            environment=environment,
            benchmark=benchmark,
        )
        cohorts = short_early_cohort()
        metrics = {name: GroupMetrics(name) for name in ("A", "B", "C")}
        trajectories: list[dict[str, Any]] = []
        game_outcomes: dict[int, str] = {}
        game_index = 0
        for group, seeds in cohorts.items():
            with _RssSampler() as sampler:
                for seed in seeds:
                    learning_seat = game_index % 3
                    frozen_seat = (learning_seat + 1) % 3 if group == "C" else None
                    outcome = runner.run_game(
                        seed=seed,
                        group=group,
                        game_index=game_index,
                        learning_seat=learning_seat,
                        frozen_seat=frozen_seat,
                        model=model,
                        frozen_model=frozen if group == "C" else None,
                        metrics=metrics[group],
                        trajectories=trajectories,
                    )
                    game_outcomes[game_index] = outcome
                    game_index += 1
            metrics[group].peak_rss_mib = round(sampler.peak_mib, 2)
        report["early"] = {
            "groups": {name: metrics[name].to_dict() for name in ("A", "B", "C")},
            "group_sizes": dict(SHORT_EARLY_GROUP_SIZES),
            "total_games": game_index,
            "peak_rss_mib": round(
                resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2
            ),
            "sampled_peak_rss_mib_max": max(
                metrics[name].peak_rss_mib for name in ("A", "B", "C")
            ),
            "benchmark_snapshot_source": (
                "benchmark_snapshot_with_special"
                if benchmark.get("snapshot_with_special") is not None
                else "benchmark_snapshot"
            ),
            "note": (
                "主动决策 = 该组装入神经学习 / 冻结快照的座位（A 组为指定学习席的采集路径，"
                "仍由 v16 行动；B 为学习席；C 为学习席 + 冻结快照席）。all seats 的 "
                "PLAY_PHASE 询问另见 play_queries_all。"
            ),
        }
        parity_snapshot = benchmark.get("snapshot_with_special") or benchmark["snapshot"]
        report["model_parity"] = _model_parity(model, parity_snapshot)
        report["ppo_update"] = _one_ppo_update(model, trajectories, game_outcomes)
        # 微基准：K 取早测观察到的最大 / 平均候选数；训练用 max 作为保守上界。
        k_values = sorted(
            {
                max(1, group.max_k)
                for group in metrics.values()
            }
            | {
                max(1, round(group.sum_k / max(1, group.accounted_decisions)))
                for group in metrics.values()
            }
        )
        k_max = max(k_values)
        benchmark_snapshot = parity_snapshot
        forward = _forward_benchmark(model, k_values=k_values)
        training = _training_benchmark(model, k_values=k_values)
        encoder = _encoder_benchmark(benchmark_snapshot, k_values=k_values, repeats=50)
        snapshot_io = _snapshot_io_benchmark(benchmark_snapshot)
        sampling = _sampling_benchmark(k=k_max)
        setup = _setup_benchmark()
        memory_probe = _training_memory_probe(k=k_max)
        projection = _cost_projection(
            metrics,
            forward=forward,
            training=training,
            encoder=encoder,
            sampling=sampling,
            save_load=save_load_info,
            snapshot_io=snapshot_io,
            setup=setup,
            one_update=report["ppo_update"],
            memory_probe=memory_probe,
        )
        report["cost_projection"] = projection
        report["microbench"] = {
            "k_values": k_values,
            "forward": forward,
            "training": training,
            "encoder": encoder,
            "snapshot_io": snapshot_io,
            "sampling": sampling,
            "setup": setup,
            "memory_probe": memory_probe,
        }
    report["finished_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    report["peak_rss_mib"] = round(
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2
    )
    if report.get("gradient_check") and not report["gradient_check"]["passed"]:
        raise VerifyError("梯度检查未通过")
    if report.get("cost_projection") and not report["cost_projection"]["within_budget"]:
        raise VerifyError(
            f"成本投影超过 86,400 秒：{report['cost_projection']['total_seconds']:.3f}"
        )
    report_path = output_dir / "report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"report: {report_path}")
    if report.get("cost_projection"):
        projection = report["cost_projection"]
        cached = projection["schemes"]["cached_features"]
        reencode = projection["schemes"]["reencode_each_epoch"]
        print(
            "cost projection (cached formal plan):"
            f" total={cached['total_seconds']:.1f}s"
            f" / budget={projection['budget_seconds']:.0f}s"
            f" within={cached['within_budget']}"
        )
        print(
            "cost projection (reencode every epoch):"
            f" total={reencode['total_seconds']:.1f}s"
            f" within={reencode['within_budget']}"
        )
        print(
            "  games formal="
            f"{projection['formal_game_seconds_total']:.1f}s"
            f" setup={projection['formal_setup_seconds']:.1f}s"
            f" short={projection['short_test']['game_seconds']:.1f}s"
            f" training={cached['training_total_seconds']:.1f}s"
        )
    if report.get("early"):
        for name, row in report["early"]["groups"].items():
            print(
                f"  {name}: games={row['games']} seconds={row['wall_seconds']:.3f}"
                f" decisions={row['accounted_decisions']} sumK={row['sum_k']}"
                f" maxK={row['max_k']}"
            )
    if report.get("gradient_check"):
        check = report["gradient_check"]
        print(
            f"gradient check: {check['checked_scalars']} scalars,"
            f" max_abs={check['max_abs_error']:.3e} passed={check['passed']}"
        )
    return 0


def _single_snapshot_for_parity() -> dict[str, Any]:
    """numeric-only 阶段取一个真实白板询问做 parity；不落入任何正式批。"""
    from sgs_neural.snapshot import build_visible_snapshot as build
    from sgs_neural.queries import build_candidate_pool as build_pool
    from sgs_neural.whiteboard import whiteboard_engine as new_engine

    seed = 5
    engine = new_engine(seed)
    version = load_version("ai-v16", repo_root=ROOT)
    players = tuple(
        version.player_class(ai_stream(seed, seat)) for seat in range(3)
    )
    while not engine.finished:
        if engine.pending is None:
            engine.run(
                players,
                stop_when=lambda: engine.pending is not None or engine.finished,
            )
            continue
        query = engine.pending
        if query.kind == "PLAY_PHASE":
            pool = build_pool(query, seed=seed, learning_seat=query.actor, engine=engine)
            return build(
                query,
                seed=seed,
                learning_seat=query.actor,
                candidate_pool=pool,
                teacher_version="ai-v16",
                environment=environment_snapshot(),
                feature_encoder_sha=FEATURE_ENCODER_SHA,
                feature_schema_sha=FEATURE_SCHEMA_SHA,
            )
        engine.submit(players[query.actor].respond(query))
    raise VerifyError("parity 样本局没有 PLAY_PHASE 询问")


def environment_snapshot() -> dict[str, Any]:
    return {"model_dtype": "float64", "note": "numeric-only parity fixture"}


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except VerifyError as error:
        print(f"VERIFY_ERROR: {error}", file=sys.stderr)
        raise SystemExit(2)

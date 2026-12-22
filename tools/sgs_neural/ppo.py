"""ai-neural-pilot 票 04：PPO、自博弈快照、检查点与防重（spec §4.5–§4.8）。

本模块**顶层不 import NumPy**：纯 Python 的调度 / 采样流 / 对局驱动可以直接进门禁测试；
数值训练（反向传播 / 优化器 / 特征缓存读写）只在训练 venv 的函数里延迟 import。

核心边界
--------
- 每局只有一个学习座位；只有它的 ``PLAY_PHASE`` 动作进入 PPO 动作损失。其他询问、其他座位
  一律由冻结 ``ai-v16`` 代答（C 组的冻结神经快照只接管它自己的 ``PLAY_PHASE``，其余仍由
  v16 代答）。
- 学习座位按合法候选 softmax 抽样；采样用游戏 seed 的专用 ``policy_sample`` 子流，不碰引擎
  RNG，也不碰对手混合的 ``opponent_mix`` 子流。
- 终局奖励：胜 +1 / 负 −1 / 合法平局 0；价值标签：胜 1 / 负 0 / 平局 0.5。错误 / 超时不是
  平局。
- 对手混合只使用**本线自己**在 4k / 8k / 12k / 16k / 20k 冻结的快照；池中不含 BC / BC+ /
  v16 / 产品模型。另一个非学习座位永远是 v16。
"""

from __future__ import annotations

import fcntl
import gzip
import hashlib
import json
import math
import multiprocessing
import os
import random
import shutil
import sys
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Mapping, Sequence

from ai_eval.versions import load_version
from sgs.engine import ai_stream
from sgs.engine.rng import RandomSource

from . import bc, registry, stats, storage
from .collect import new_stop_file, run_bounded_tasks
from .features import (
    ACTION_FEATURE_DIM,
    FEATURE_ENCODER_SHA,
    FEATURE_SCHEMA_SHA,
    STATE_FEATURE_DIM,
    encode_state_features,
    snapshot_action_features,
)
from .model import deterministic_choice, load_model, sample_index, save_model
from .participants import outcome_label
from .queries import (
    SAME_FACE_POLICY_SEMANTIC_V2,
    build_candidate_pool,
    ensure_no_play_phase_preactivations,
)
from .snapshot import build_visible_snapshot, load_snapshot, snapshot_json
from .whiteboard import whiteboard_engine

ROOT = Path(__file__).resolve().parents[2]

# ---------------------------------------------------------------------------
# 超参与冻结调度
# ---------------------------------------------------------------------------

PPO_PROTOCOL = "ai-neural-pilot-ticket04"
PPO_GAMES_PER_LINE = 24_000
PPO_BLOCK_GAMES = 1_000
PPO_BLOCKS_PER_LINE = PPO_GAMES_PER_LINE // PPO_BLOCK_GAMES
PPO_EPOCHS_PER_BLOCK = 4
PPO_BATCH_SIZE = 256
PPO_LR = 3e-4
PPO_WEIGHT_DECAY = 1e-4
PPO_ADAMW_BETAS = (0.9, 0.999)
PPO_ADAMW_EPS = 1e-8
PPO_CLIP = 0.2
PPO_VALUE_COEF = 0.5
PPO_MAX_GRAD_NORM = 0.5
PPO_AUX_GAMES = 4_000
PPO_AUX_BLOCKS = PPO_AUX_GAMES // PPO_BLOCK_GAMES
PPO_DEV_CHECKPOINT_GAMES = (
    4_000,
    8_000,
    12_000,
    16_000,
    20_000,
    24_000,
)
PPO_DEV_CHECKPOINT_BLOCKS = tuple(
    value // PPO_BLOCK_GAMES for value in PPO_DEV_CHECKPOINT_GAMES
)
PPO_SNAPSHOT_BLOCKS = (4, 8, 12, 16, 20)
PPO_LINE_PROJECTED_SECONDS = 17_616.849691988347
"""票 05 冻结的单线保守投影（预算单 §5.2）；开发检查点按父线已用时间动态扣减。"""

POLICY_SAMPLE_SUBSTREAM = "policy_sample"
OPPONENT_MIX_SUBSTREAM = "opponent_mix"
POLICY_SAMPLE_STREAM_TEXT = f"sgs/rng/v1:{POLICY_SAMPLE_SUBSTREAM}"
OPPONENT_MIX_STREAM_TEXT = f"sgs/rng/v1:{OPPONENT_MIX_SUBSTREAM}"

def early_stop_threshold_pp() -> float:
    """早停阈值的正数幅度（stats.EARLY_STOP_PP 是负向效应；CheckpointTracker 要正数）。"""
    return abs(float(stats.EARLY_STOP_PP))


PPO_EPOCH_ORDER_SEED_TEXT = "ai-neural-pilot:ppo-block-order:v1"
OPPONENT_MIX_SEED_TEXT = "ai-neural-pilot:ppo-opponent-mix:v1"

SHORT_REMAINING_GROUP_SIZES: tuple[tuple[str, int], ...] = (
    ("A", 168),
    ("B", 168),
    ("C", 112),
)

# 对手混合 p 表：每档的 (游戏序号上界, p 分子, p 分母, 可用快照数)。半开区间。
_OPPONENT_MIX_TABLE: tuple[tuple[int, int, int, int], ...] = (
    (4_000, 0, 8, 0),
    (8_000, 2, 8, 1),
    (12_000, 3, 8, 2),
    (16_000, 4, 8, 3),
    (20_000, 4, 8, 4),
    (24_000, 4, 8, 5),
)
_SNAPSHOT_OFF_TABLE: tuple[tuple[int, int, int, int], ...] = tuple(
    (upper, 0, 1, 0) for upper, _numerator, _denominator, _pool_size in _OPPONENT_MIX_TABLE
)
"""票 08 snapshot-off：同样 24k 分段，但每档 p=0、快照池 0；不替换任何座位。"""


class PPOError(RuntimeError):
    """PPO 调度 / 数据 / 轨迹 / 快照边界错误（一律 fail-closed）。"""


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _add(metrics: dict[str, Any], key: str, value: float) -> None:
    metrics[key] = metrics.get(key, 0) + value


def _max(metrics: dict[str, Any], key: str, value: float) -> None:
    metrics[key] = max(metrics.get(key, 0), value)


def merge_metrics(target: dict[str, Any], source: Mapping[str, Any]) -> None:
    """把一串 ``_add`` / ``_max`` 指标合并进目标；仅用于同一个阶段的账本。"""
    for key, value in source.items():
        if key.startswith("max_"):
            _max(target, key, value)
        else:
            _add(target, key, value)


def training_targets(label: str) -> tuple[float, float]:
    """终局标签 → (奖励, 价值标签)。错误 / 超时 / 未知一律抛错。"""
    if label == "win":
        return 1.0, 1.0
    if label == "loss":
        return -1.0, 0.0
    if label == "draw":
        return 0.0, 0.5
    raise PPOError(f"终局标签非法，不能当平局：{label!r}")


def advantages(rewards: Sequence[float], old_values: Sequence[float]) -> tuple[float, ...]:
    """``A = R − (2 V_old − 1)``（无 GAE、无折扣、不标准化）。"""
    if len(rewards) != len(old_values):
        raise PPOError("rewards / old_values 长度不一致")
    result: list[float] = []
    for reward, old_value in zip(rewards, old_values, strict=True):
        if not math.isfinite(float(reward)) or not 0.0 <= float(old_value) <= 1.0:
            raise PPOError(
                f"优势输入非法：reward={reward!r} old_value={old_value!r}"
            )
        result.append(float(reward) - (2.0 * float(old_value) - 1.0))
    return tuple(result)


def ppo_update_count(row_count: int, *, epochs: int = PPO_EPOCHS_PER_BLOCK, batch_size: int = PPO_BATCH_SIZE) -> int:
    """一个收集块的 PPO 实际更新数（每个小批一次 optimizer step）。"""
    if isinstance(row_count, bool) or not isinstance(row_count, int) or row_count < 1:
        raise PPOError(f"row_count 必须是正整数：{row_count!r}")
    if isinstance(epochs, bool) or not isinstance(epochs, int) or epochs < 1:
        raise PPOError(f"epochs 必须是正整数：{epochs!r}")
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise PPOError(f"batch_size 必须是正整数：{batch_size!r}")
    return epochs * ((row_count + batch_size - 1) // batch_size)


# ---------------------------------------------------------------------------
# 随机流：策略采样与对手混合各自派生
# ---------------------------------------------------------------------------


class FloatRandom:
    """把仓库 ``RandomSource`` 适配成 ``sample_index`` 需要的 ``.random()`` 接口。

    用 53 位 ``randbelow`` 直接构造 [0,1) 的浮点；不接触引擎其他子流。
    """

    __slots__ = ("_source",)

    def __init__(self, source: RandomSource) -> None:
        self._source = source

    def random(self) -> float:
        return self._source.randbelow(1 << 53) / float(1 << 53)


def policy_sample_rng(seed: int) -> FloatRandom:
    """学习座位本局策略采样的专用子流（与发牌 / 对手混合互不消耗）。"""
    return FloatRandom(RandomSource(int(seed)).substream(POLICY_SAMPLE_SUBSTREAM))


def opponent_mix_stream(seed: int) -> RandomSource:
    """本局对手混合的专用子流。"""
    return RandomSource(int(seed)).substream(OPPONENT_MIX_SUBSTREAM)


def opponent_mix_schedule(
    game_index: int, *, snapshot_mode: str = "mixed"
) -> dict[str, Any]:
    """按本线局序号返回 (p, 可用快照数)。表来自 spec §4.6，半开区间。

    ``snapshot_mode="off"`` 使用票 08 的 p=0 表；默认仍为旧 mixed 表，旧行为不变。
    """
    if snapshot_mode not in ("mixed", "off"):
        raise PPOError(f"未知 snapshot_mode：{snapshot_mode!r}")
    if isinstance(game_index, bool) or not isinstance(game_index, int) or game_index < 0:
        raise PPOError(f"game_index 必须是非负整数：{game_index!r}")
    table = _OPPONENT_MIX_TABLE if snapshot_mode == "mixed" else _SNAPSHOT_OFF_TABLE
    lower = 0
    for upper, numerator, denominator, pool_size in table:
        if lower <= game_index < upper:
            if not 0 <= numerator <= denominator or denominator < 1:
                raise PPOError("对手混合 p 表非法")
            return {
                "game_index": game_index,
                "p_numerator": numerator,
                "p_denominator": denominator,
                "p": numerator / denominator,
                "pool_size": pool_size,
                "snapshot_mode": snapshot_mode,
            }
        lower = upper
    raise PPOError(
        f"game_index 超出 24,000 局的对手混合表：{game_index!r}"
    )


def line_opponent_mix_schedule(line: str, game_index: int) -> dict[str, Any]:
    """按线路规格取对手混合表；fork 的 snapshot-off 全程 p=0。"""
    return opponent_mix_schedule(
        game_index, snapshot_mode=line_snapshot_mode(line)
    )


def select_opponent(
    seed: int,
    learning_seat: int,
    *,
    p_numerator: int,
    p_denominator: int,
    available_snapshots: Sequence[str],
) -> dict[str, Any]:
    """按固定次序抽：是否替换 → 两个非学习座位均匀 → 快照池均匀。

    永远只替换**一个**非学习座位；另一个非学习座位保持 v16。快照池为空 / 不足时 fail-closed。
    """
    if learning_seat not in (0, 1, 2):
        raise PPOError(f"learning_seat 必须是 0/1/2：{learning_seat!r}")
    if not 0 <= p_numerator <= p_denominator or p_denominator < 1:
        raise PPOError("对手混合 p 必须满足 0 <= numerator <= denominator")
    available = tuple(str(item) for item in available_snapshots)
    non_learning = tuple(seat for seat in range(3) if seat != learning_seat)
    result: dict[str, Any] = {
        "replace": False,
        "seat": None,
        "snapshot": None,
        "p": p_numerator / p_denominator,
        "pool": available,
    }
    if p_numerator == 0:
        return result
    rng = opponent_mix_stream(int(seed))
    if rng.randbelow(int(p_denominator)) >= int(p_numerator):
        return result
    if not available:
        raise PPOError("抽到替换但快照池为空（不能让 v16 被静默替换）")
    seat = non_learning[rng.randbelow(len(non_learning))]
    snapshot = available[rng.randbelow(len(available))]
    result.update({"replace": True, "seat": seat, "snapshot": snapshot})
    return result


def opponent_assignment(
    seed: int,
    game_index: int,
    learning_seat: int,
    available_snapshots: Sequence[str],
    *,
    snapshot_mode: str = "mixed",
) -> dict[str, Any]:
    """按本线局序号 + 本局 seed 的专用流确定对手替换；返回可复现的分配。"""
    schedule = opponent_mix_schedule(game_index, snapshot_mode=snapshot_mode)
    pool_size = int(schedule["pool_size"])
    available = tuple(str(item) for item in available_snapshots)
    if pool_size == 0:
        return {
            "replace": False,
            "seat": None,
            "snapshot": None,
            "p": 0.0,
            "pool": (),
            "game_index": game_index,
        }
    if len(available) < pool_size:
        raise PPOError(
            f"game_index={game_index} 需要 {pool_size} 个快照，实得 {len(available)} 个："
            f"{available!r}"
        )
    result = select_opponent(
        seed,
        learning_seat,
        p_numerator=int(schedule["p_numerator"]),
        p_denominator=int(schedule["p_denominator"]),
        available_snapshots=available[:pool_size],
    )
    result["game_index"] = game_index
    return result


def ppo_epoch_order(
    row_count: int,
    *,
    line: str,
    block_index: int,
    epoch: int,
) -> tuple[int, ...]:
    """一个 PPO epoch 的固定行顺序（按 line / block / epoch 派生，块间不复用）。"""
    if isinstance(row_count, bool) or not isinstance(row_count, int) or row_count < 1:
        raise PPOError(f"row_count 必须是正整数：{row_count!r}")
    if not isinstance(line, str) or not line:
        raise PPOError("line 必须是非空字符串")
    if isinstance(block_index, bool) or not isinstance(block_index, int) or block_index < 0:
        raise PPOError(f"block_index 必须是非负整数：{block_index!r}")
    if isinstance(epoch, bool) or not isinstance(epoch, int) or epoch < 0:
        raise PPOError(f"epoch 必须是非负整数：{epoch!r}")
    seed_value = bc.deterministic_seed(
        f"{PPO_EPOCH_ORDER_SEED_TEXT}:{line}:{block_index}:{epoch}"
    )
    rng = random.Random(seed_value)
    order = list(range(row_count))
    rng.shuffle(order)
    return tuple(order)


# ---------------------------------------------------------------------------
# 辅助模仿：与 BC+ 共用冻结批表，切成四个 1k 区段
# ---------------------------------------------------------------------------


def aux_block_range(batch_count: int, block_index: int) -> tuple[int, int]:
    """把冻结的辅助模仿 pass 均分到前 4 个 1k 区段（余数给靠前的区段）。"""
    if isinstance(batch_count, bool) or not isinstance(batch_count, int) or batch_count < 1:
        raise PPOError(f"batch_count 必须是正整数：{batch_count!r}")
    if isinstance(block_index, bool) or not isinstance(block_index, int) or block_index < 0:
        raise PPOError(f"block_index 必须是非负整数：{block_index!r}")
    if block_index >= PPO_AUX_BLOCKS:
        return 0, 0
    base, remainder = divmod(batch_count, PPO_AUX_BLOCKS)
    start = block_index * base + min(block_index, remainder)
    end = start + base + (1 if block_index < remainder else 0)
    return start, end


def aux_pairs_for_block(
    schedule: Mapping[str, Any],
    *,
    block_index: int,
    total_steps: int,
) -> dict[int, tuple[int, float]]:
    """把一个区段要消耗的辅助批，按顺序铺到该块 PPO 的 optimizer steps 上。

    返回 ``{step_index: (aux_batch_index, batch_weight)}``。辅助批必须全部用完、按顺序、
    权重来自冻结表；若 PPO 步数不足（Q > steps）则 fail-closed，不静默重抽 / 重排。
    """
    bc.validate_aux_schedule(schedule)
    batch_count = int(schedule["batch_count"])
    start, end = aux_block_range(batch_count, block_index)
    if start == end:
        return {}
    q = end - start
    if isinstance(total_steps, bool) or not isinstance(total_steps, int) or total_steps < 1:
        raise PPOError(f"total_steps 必须是正整数：{total_steps!r}")
    if q > total_steps:
        raise PPOError(
            f"辅助模仿批数 {q} 超过本块 PPO 步数 {total_steps}；不得重排 / 重抽 / 丢掉批次"
        )
    positions: dict[int, tuple[int, float]] = {}
    for offset in range(q):
        step = int(math.floor((offset + 0.5) * total_steps / q))
        if step in positions:
            raise PPOError(
                f"辅助批 {start + offset} 映射到重复 step {step}（步数不足）"
            )
        positions[step] = (start + offset, float(schedule["weights"][start + offset]))
    return positions


def aux_probe_batches(
    schedule: Mapping[str, Any], count: int
) -> tuple[tuple[int, float], ...]:
    """短测探针用：取冻结批表的前 count 批（不用于正式训练 / 不用于选模）。"""
    bc.validate_aux_schedule(schedule)
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise PPOError(f"count 必须是非负整数：{count!r}")
    if count > int(schedule["batch_count"]):
        raise PPOError("短测辅助探针批数超过冻结批表")
    return tuple(
        (index, float(schedule["weights"][index])) for index in range(count)
    )


# ---------------------------------------------------------------------------
# 短测分组（448 局 → A/B/C = 168/168/112）
# ---------------------------------------------------------------------------


def short_test_group_plan() -> list[dict[str, Any]]:
    """``neural-short-1`` 余下 448 局的预登记 A/B/C 分层（票 04 短测）。"""
    from .seeds import short_remaining_seeds

    seeds = short_remaining_seeds()
    expected = sum(deals for _, deals in SHORT_REMAINING_GROUP_SIZES)
    if len(seeds) != expected:
        raise PPOError(
            f"neural-short-1 余下种子数 {len(seeds)} != {expected}"
        )
    plan: list[dict[str, Any]] = []
    cursor = 0
    for group, deals in SHORT_REMAINING_GROUP_SIZES:
        for _ in range(deals):
            game_index = cursor
            plan.append(
                {
                    "group": group,
                    "game_index": game_index,
                    "seed": int(seeds[game_index]),
                    "learning_seat": game_index % 3,
                }
            )
            cursor += 1
    if cursor != expected:
        raise PPOError(f"短测分组计数 {cursor} != {expected}")
    return plan


# ---------------------------------------------------------------------------
# 对局指标 / 采集分片写出
# ---------------------------------------------------------------------------


def new_game_metrics() -> dict[str, Any]:
    return {}


def _to_float_list(values: Any) -> list[float]:
    if hasattr(values, "tolist"):
        values = values.tolist()
    result = [float(value) for value in values]
    for value in result:
        if math.isnan(value):
            raise PPOError("模型 logit 出现 NaN")
    return result


def _logprob_chosen(logits: Sequence[float], mask: Sequence[bool], chosen: int) -> float:
    legal = [index for index, allowed in enumerate(mask) if allowed]
    if chosen not in legal:
        raise PPOError(f"chosen={chosen} 不在合法候选 {legal} 内")
    values = [float(logits[index]) for index in legal]
    peak = max(values)
    partition_log = peak + math.log(sum(math.exp(value - peak) for value in values))
    logprob = float(logits[chosen]) - partition_log
    if not math.isfinite(logprob):
        raise PPOError(f"策略 logprob 非有限：{logprob!r}")
    return logprob


class SnapshotShardWriter:
    """写一版当前块的可见快照 JSONL 分片（临时文件 → fsync → 原子 rename）。"""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            raise PPOError(f"快照分片已存在，拒绝覆盖：{self.path}")
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{self.path.name}.", suffix=".tmp", dir=self.path.parent
        )
        self._temp_path = Path(temp_name)
        self._handle = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
        self._digest = hashlib.sha256()
        self._count = 0
        self._byte_count = 0
        self._closed = False

    def write_text(self, text: str) -> dict[str, Any]:
        """写一行 canonical JSON 文本；返回行号 / 内容 sha / 未压缩字节数。"""
        if self._closed:
            raise PPOError("快照分片已关闭")
        if not isinstance(text, str) or not text:
            raise PPOError("快照文本必须是非空字符串")
        line = text + "\n"
        self._handle.write(line)
        payload = line.encode("utf-8")
        self._digest.update(payload)
        self._byte_count += len(payload)
        index = self._count
        self._count += 1
        return {
            "index": index,
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "bytes": len(text.encode("utf-8")),
        }

    def write_snapshot(self, snapshot: Mapping[str, Any]) -> dict[str, Any]:
        return self.write_text(snapshot_json(snapshot))

    def finalize(self) -> dict[str, Any]:
        if self._closed:
            raise PPOError("快照分片已经 finalize / abort")
        self._handle.flush()
        os.fsync(self._handle.fileno())
        self._handle.close()
        os.replace(self._temp_path, self.path)
        self._temp_path = None
        self._closed = True
        try:
            directory_fd = os.open(self.path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            pass
        return {
            "path": str(self.path),
            "count": self._count,
            "bytes": self._byte_count,
            "sha256": self._digest.hexdigest(),
        }

    def abort(self) -> None:
        if self._closed:
            return
        try:
            self._handle.close()
        except OSError:
            pass
        self._closed = True
        if self._temp_path is not None:
            try:
                self._temp_path.unlink(missing_ok=True)
            except OSError:
                pass

    def __enter__(self) -> "SnapshotShardWriter":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.abort()


# ---------------------------------------------------------------------------
# 一局 PPO 会话：v16 教师、学习策略、可选冻结快照策略
# ---------------------------------------------------------------------------

_TEACHER_CACHE: dict[tuple[str, str], Any] = {}


def teacher_version_for(teacher_ref: str = "ai-v16") -> Any:
    key = (teacher_ref, str(ROOT))
    version = _TEACHER_CACHE.get(key)
    if version is None:
        version = load_version(teacher_ref, repo_root=ROOT)
        _TEACHER_CACHE[key] = version
    return version


class _NeverRespond:
    def respond(self, query: Any) -> Any:  # pragma: no cover - stop_when 先截停
        raise AssertionError(f"引擎不应直接询问占位参与者：{query!r}")


def _capture_decision(
    *,
    query: Any,
    seed: int,
    learning_seat: int,
    pool: Any,
    policy_version: str,
    teacher_version: str | None,
    code_commit: str | None,
    environment: Mapping[str, Any],
    feature_encoder_sha: str,
    feature_schema_sha: str,
    snapshot_sink: SnapshotShardWriter | None,
    metrics: dict[str, Any],
    prefix: str,
) -> tuple[Mapping[str, Any], str, tuple[float, ...], list[tuple[float, ...]], list[str]]:
    started = time.perf_counter()
    snapshot = build_visible_snapshot(
        query,
        seed=seed,
        learning_seat=learning_seat,
        candidate_pool=pool,
        teacher_version=teacher_version,
        policy_version=policy_version,
        code_commit=code_commit,
        environment=dict(environment),
        feature_encoder_sha=feature_encoder_sha,
        feature_schema_sha=feature_schema_sha,
    )
    _add(metrics, f"{prefix}_snapshot_seconds", time.perf_counter() - started)
    started = time.perf_counter()
    text = snapshot_json(snapshot)
    _add(metrics, f"{prefix}_serialize_seconds", time.perf_counter() - started)
    encoded = text.encode("utf-8")
    _add(metrics, f"{prefix}_snapshot_bytes_sum", len(encoded))
    _max(metrics, f"max_{prefix}_snapshot_bytes", len(encoded))
    if snapshot_sink is not None:
        started = time.perf_counter()
        sink_info = snapshot_sink.write_text(text)
        _add(metrics, f"{prefix}_snapshot_write_seconds", time.perf_counter() - started)
        _add(metrics, f"{prefix}_snapshot_write_bytes", sink_info["bytes"])
    started = time.perf_counter()
    state = tuple(float(value) for value in encode_state_features(snapshot))
    actions = [
        tuple(float(value) for value in action)
        for action in snapshot_action_features(snapshot)
    ]
    _add(metrics, f"{prefix}_encode_seconds", time.perf_counter() - started)
    candidate_keys = [str(candidate.key) for candidate in pool.candidates]
    return snapshot, text, state, actions, candidate_keys


class SamplingPolicy:
    """学习座位策略：可见快照 → 特征 → 模型前向 → 合法 softmax 抽样，并记一条轨迹。"""

    def __init__(
        self,
        *,
        model: Any,
        seed: int,
        game_index: int,
        learning_seat: int,
        policy_version: str,
        policy_weights_sha256: str | None,
        code_commit: str | None,
        environment: Mapping[str, Any],
        feature_encoder_sha: str,
        feature_schema_sha: str,
        snapshot_sink: SnapshotShardWriter | None,
        metrics: dict[str, Any],
        decisions: list[dict[str, Any]],
        rng: Any,
        teacher_version: str | None = None,
        deterministic: bool = False,
        record_decisions: bool = True,
        value_records: list[float] | None = None,
    ) -> None:
        if not callable(getattr(model, "score", None)):
            raise PPOError("学习策略模型必须实现 score(state, actions, mask)")
        self.model = model
        self.seed = int(seed)
        self.game_index = int(game_index)
        self.learning_seat = int(learning_seat)
        self.policy_version = str(policy_version)
        self.policy_weights_sha256 = policy_weights_sha256
        self.code_commit = code_commit
        self.environment = dict(environment)
        self.feature_encoder_sha = feature_encoder_sha
        self.feature_schema_sha = feature_schema_sha
        self.snapshot_sink = snapshot_sink
        self.metrics = metrics
        self.decisions = decisions
        self.rng = rng
        self.teacher_version = teacher_version
        self.deterministic = bool(deterministic)
        self.record_decisions = bool(record_decisions)
        self.value_records = value_records

    def choose(self, query: Any, candidates: Any) -> Any:
        snapshot, text, state, actions, candidate_keys = _capture_decision(
            query=query,
            seed=self.seed,
            learning_seat=self.learning_seat,
            pool=candidates,
            policy_version=self.policy_version,
            teacher_version=self.teacher_version,
            code_commit=self.code_commit,
            environment=self.environment,
            feature_encoder_sha=self.feature_encoder_sha,
            feature_schema_sha=self.feature_schema_sha,
            snapshot_sink=self.snapshot_sink,
            metrics=self.metrics,
            prefix="learning",
        )
        mask = [bool(item) for item in snapshot["body"]["candidate_mask"]]
        started = time.perf_counter()
        logits_raw, value_raw = self.model.score(state, actions, mask)
        _add(self.metrics, "learning_forward_seconds", time.perf_counter() - started)
        logits = _to_float_list(logits_raw)
        if len(logits) != len(mask) or len(actions) != len(mask):
            raise PPOError("模型 score 返回的 logits 长度与候选数不一致")
        started = time.perf_counter()
        chosen = (
            deterministic_choice(logits, mask)
            if self.deterministic
            else sample_index(logits, mask, self.rng)
        )
        _add(self.metrics, "learning_sample_seconds", time.perf_counter() - started)
        value = float(value_raw)
        if not math.isfinite(value) or not 0.0 <= value <= 1.0:
            raise PPOError(f"价值头输出非法：{value_raw!r}")
        if self.value_records is not None:
            self.value_records.append(value)
        k = len(candidates)
        if self.record_decisions:
            old_logprob = _logprob_chosen(logits, mask, chosen)
            chosen_key = candidate_keys[chosen]
            snapshot_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
            decision = {
                "game_seed": self.seed,
                "game_index": self.game_index,
                "learning_seat": self.learning_seat,
                "actor": self.learning_seat,
                "seq": int(query.seq),
                "query_kind": str(query.kind),
                "chosen_index": int(chosen),
                "chosen_key": chosen_key,
                "candidate_keys": candidate_keys,
                "candidate_count": int(k),
                "single_candidate": bool(k == 1),
                "old_logprob": old_logprob,
                "old_value": value,
                "policy_version": self.policy_version,
                "policy_weights_sha256": self.policy_weights_sha256,
                "policy_sample_stream": POLICY_SAMPLE_STREAM_TEXT,
                "snapshot_sha256": snapshot_sha,
                "role": snapshot["header"].get("role"),
                "side": snapshot["header"].get("side"),
            }
            self.decisions.append(decision)
        _add(self.metrics, "learning_decisions", 1)
        _add(self.metrics, "learning_candidates", k)
        _max(self.metrics, "max_learning_candidates", k)
        if k == 1:
            _add(self.metrics, "learning_single_candidate", 1)
        return candidates.actions[chosen]


class DeterministicPolicy:
    """冻结快照策略：学习座位以外的神经座位，只接管自己的 ``PLAY_PHASE``，确定性 argmax。"""

    def __init__(
        self,
        *,
        model: Any,
        seed: int,
        game_index: int,
        learning_seat: int,
        policy_version: str,
        policy_weights_sha256: str | None,
        code_commit: str | None,
        environment: Mapping[str, Any],
        feature_encoder_sha: str,
        feature_schema_sha: str,
        metrics: dict[str, Any],
        teacher_version: str | None = None,
    ) -> None:
        if not callable(getattr(model, "score", None)):
            raise PPOError("冻结快照模型必须实现 score(state, actions, mask)")
        self.model = model
        self.seed = int(seed)
        self.game_index = int(game_index)
        self.learning_seat = int(learning_seat)
        self.policy_version = str(policy_version)
        self.policy_weights_sha256 = policy_weights_sha256
        self.code_commit = code_commit
        self.environment = dict(environment)
        self.feature_encoder_sha = feature_encoder_sha
        self.feature_schema_sha = feature_schema_sha
        self.metrics = metrics
        self.teacher_version = teacher_version

    def choose(self, query: Any, candidates: Any) -> Any:
        snapshot, _text, state, actions, _keys = _capture_decision(
            query=query,
            seed=self.seed,
            learning_seat=self.learning_seat,
            pool=candidates,
            policy_version=self.policy_version,
            teacher_version=self.teacher_version,
            code_commit=self.code_commit,
            environment=self.environment,
            feature_encoder_sha=self.feature_encoder_sha,
            feature_schema_sha=self.feature_schema_sha,
            snapshot_sink=None,
            metrics=self.metrics,
            prefix="frozen",
        )
        mask = [bool(item) for item in snapshot["body"]["candidate_mask"]]
        started = time.perf_counter()
        logits_raw, _value = self.model.score(state, actions, mask)
        _add(self.metrics, "frozen_forward_seconds", time.perf_counter() - started)
        logits = _to_float_list(logits_raw)
        chosen = deterministic_choice(logits, mask)
        k = len(candidates)
        _add(self.metrics, "frozen_decisions", 1)
        _add(self.metrics, "frozen_candidates", k)
        _max(self.metrics, "max_frozen_candidates", k)
        if k == 1:
            _add(self.metrics, "frozen_single_candidate", 1)
        return candidates.actions[chosen]


def run_ppo_game(
    *,
    seed: int,
    game_index: int,
    learning_seat: int,
    model: Any | None = None,
    frozen_model: Any | None = None,
    frozen_seat: int | None = None,
    policy_version: str = "self-play",
    policy_weights_sha256: str | None = None,
    frozen_policy_version: str | None = None,
    frozen_weights_sha256: str | None = None,
    teacher_only: bool = False,
    teacher_version: Any | None = None,
    teacher_ref: str = "ai-v16",
    code_commit: str | None = None,
    environment: Mapping[str, Any] | None = None,
    same_face_policy: str = SAME_FACE_POLICY_SEMANTIC_V2,
    snapshot_sink: SnapshotShardWriter | None = None,
    record_decisions: bool = True,
    deterministic: bool = False,
    value_records: list[float] | None = None,
) -> dict[str, Any]:
    """跑一局白板斗地主，返回结果、学习座位轨迹与分项计时。

    C 组的冻结快照座位在 ``PLAY_PHASE`` 用模型确定性 argmax；该座位其他询问、以及所有非
    学习座位的非 ``PLAY_PHASE`` 询问仍由 v16 代答。``teacher_only=True`` 是短测 A 组：
    学习座位仍按 v16 出牌，但照常构建快照 / 编码以量成本，不产生 PPO 轨迹。
    """
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 1 << 64:
        raise PPOError(f"seed 必须是 [0, 2**64) 的整数：{seed!r}")
    if learning_seat not in (0, 1, 2):
        raise PPOError(f"learning_seat 必须是 0/1/2：{learning_seat!r}")
    if frozen_seat is not None and (
        frozen_seat == learning_seat or frozen_seat not in (0, 1, 2)
    ):
        raise PPOError(
            f"frozen_seat 必须是学习座位以外的 0/1/2：{frozen_seat!r} / {learning_seat!r}"
        )
    if teacher_only and (model is not None or frozen_model is not None):
        raise PPOError("teacher_only 短测组不能同时给学习模型或冻结模型")
    if not teacher_only and model is None:
        raise PPOError("非 teacher_only 对局必须提供学习模型")
    if frozen_model is not None and frozen_seat is None:
        raise PPOError("提供冻结模型时必须指定 frozen_seat")
    if frozen_model is None and frozen_seat is not None:
        raise PPOError("指定 frozen_seat 时必须提供冻结模型")
    environment = dict(environment or {})
    version = teacher_version if teacher_version is not None else teacher_version_for(teacher_ref)
    engine = whiteboard_engine(seed)
    teachers = tuple(
        version.player_class(ai_stream(seed, seat)) for seat in range(3)
    )
    unused = tuple(_NeverRespond() for _ in range(3))
    metrics = new_game_metrics()
    decisions: list[dict[str, Any]] = []
    queries_by_kind: Counter[str] = Counter()
    rng = policy_sample_rng(seed)
    learning_policy: SamplingPolicy | None = None
    frozen_policy: DeterministicPolicy | None = None
    if not teacher_only:
        learning_policy = SamplingPolicy(
            model=model,
            seed=seed,
            game_index=game_index,
            learning_seat=learning_seat,
            policy_version=policy_version,
            policy_weights_sha256=policy_weights_sha256,
            code_commit=code_commit,
            environment=environment,
            feature_encoder_sha=FEATURE_ENCODER_SHA,
            feature_schema_sha=FEATURE_SCHEMA_SHA,
            snapshot_sink=snapshot_sink,
            metrics=metrics,
            decisions=decisions,
            rng=rng,
            deterministic=deterministic,
            record_decisions=record_decisions,
            value_records=value_records,
        )
    if frozen_model is not None:
        frozen_policy = DeterministicPolicy(
            model=frozen_model,
            seed=seed,
            game_index=game_index,
            learning_seat=learning_seat,
            policy_version=str(frozen_policy_version or "frozen-snapshot"),
            policy_weights_sha256=frozen_weights_sha256,
            code_commit=code_commit,
            environment=environment,
            feature_encoder_sha=FEATURE_ENCODER_SHA,
            feature_schema_sha=FEATURE_SCHEMA_SHA,
            metrics=metrics,
        )
    started = time.perf_counter()
    continued_after_learning_seat_death = False
    while not engine.finished:
        if engine.pending is None:
            engine.run(
                unused,
                stop_when=lambda: engine.pending is not None or engine.finished,
            )
            continue
        query = engine.pending
        kind = str(query.kind)
        actor = int(query.actor)
        if not engine.state.players[learning_seat].alive:
            continued_after_learning_seat_death = True
        queries_by_kind[kind] += 1
        if kind == "PLAY_PHASE":
            ensure_no_play_phase_preactivations(query, seed=seed)
        is_learner_play = kind == "PLAY_PHASE" and actor == learning_seat
        is_frozen_play = (
            kind == "PLAY_PHASE"
            and frozen_policy is not None
            and actor == frozen_seat
        )
        if not is_learner_play and not is_frozen_play:
            _add(metrics, "delegated_queries", 1)
        if kind == "PLAY_PHASE" and actor == learning_seat:
            started_pool = time.perf_counter()
            pool = build_candidate_pool(
                query,
                seed=seed,
                learning_seat=learning_seat,
                engine=engine,
                same_face_policy=same_face_policy,
            )
            pool_seconds = time.perf_counter() - started_pool
            if teacher_only:
                _add(metrics, "teacher_learning_pool_seconds", pool_seconds)
                _capture_decision(
                    query=query,
                    seed=seed,
                    learning_seat=learning_seat,
                    pool=pool,
                    policy_version="v16-teacher",
                    teacher_version=teacher_ref,
                    code_commit=code_commit,
                    environment=environment,
                    feature_encoder_sha=FEATURE_ENCODER_SHA,
                    feature_schema_sha=FEATURE_SCHEMA_SHA,
                    snapshot_sink=snapshot_sink,
                    metrics=metrics,
                    prefix="teacher_learning",
                )
                _add(metrics, "teacher_learning_decisions", 1)
                _add(metrics, "teacher_learning_candidates", len(pool))
                _max(metrics, "max_teacher_learning_candidates", len(pool))
                if len(pool) == 1:
                    _add(metrics, "teacher_learning_single_candidate", 1)
                engine.submit(teachers[actor].respond(query))
                continue
            assert learning_policy is not None
            _add(metrics, "learning_pool_seconds", pool_seconds)
            action = learning_policy.choose(query, pool)
            if action not in pool.actions:
                raise PPOError("学习策略返回的动作不在完整候选内")
            engine.submit(action)
            continue
        if is_frozen_play:
            started_pool = time.perf_counter()
            pool = build_candidate_pool(
                query,
                seed=seed,
                learning_seat=learning_seat,
                engine=engine,
                same_face_policy=same_face_policy,
            )
            _add(metrics, "frozen_pool_seconds", time.perf_counter() - started_pool)
            action = frozen_policy.choose(query, pool)
            if action not in pool.actions:
                raise PPOError("冻结快照策略返回的动作不在完整候选内")
            engine.submit(action)
            continue
        try:
            action = teachers[actor].respond(query)
        except Exception as error:  # noqa: BLE001 - 代答失败必须停报
            raise PPOError(
                f"v16 代答失败（seed={seed} seq={query.seq} actor={actor}）："
                f"{type(error).__name__}: {error}"
            ) from error
        engine.submit(action)
    if not engine.finished or engine.pending_outcome is None:
        raise PPOError(
            f"对局结束后没有终局（seed={seed}）：finished={engine.finished} "
            f"outcome={engine.pending_outcome!r}"
        )
    label = outcome_label(engine.pending_outcome, learning_seat)
    if label not in {"win", "loss", "draw"}:
        raise PPOError(f"终局标签非法（seed={seed}）：{label!r}")
    reward, value_label = training_targets(label)
    wall_seconds = time.perf_counter() - started
    for decision in decisions:
        decision["outcome"] = label
        decision["reward"] = reward
        decision["value_label"] = value_label
    metrics["wall_seconds"] = wall_seconds
    metrics["turns"] = int(engine.state.turn_seq)
    if continued_after_learning_seat_death:
        metrics["continued_after_learning_seat_death"] = 1
    metrics["learning_decisions"] = metrics.get("learning_decisions", 0)
    metrics["frozen_decisions"] = metrics.get("frozen_decisions", 0)
    metrics["teacher_learning_decisions"] = metrics.get("teacher_learning_decisions", 0)
    return {
        "status": "complete",
        "seed": seed,
        "game_index": game_index,
        "learning_seat": learning_seat,
        "frozen_seat": frozen_seat,
        "teacher_only": bool(teacher_only),
        "outcome": label,
        "decisions": decisions if (record_decisions and not teacher_only) else [],
        "metrics": metrics,
        "queries_by_kind": dict(sorted(queries_by_kind.items())),
    }


# ---------------------------------------------------------------------------
# 块边界：完整快照 / 特征缓存丢弃，紧凑账本保留
# ---------------------------------------------------------------------------

PPO_CACHE_SCHEMA_VERSION = 1
PPO_LEDGER_SCHEMA_VERSION = 1

_PPO_CACHE_DTYPES = {
    "states": "float32",
    "actions": "float32",
    "offsets": "int64",
    "masks": "uint8",
    "chosen": "int64",
    "old_logprobs": "float64",
    "old_values": "float64",
    "rewards": "float64",
    "value_labels": "float64",
    "game_indices": "int64",
}


def discard_block_artifacts(block_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """丢弃当前块完整快照与特征缓存；紧凑账本不动（跨块不得复用 on-policy 轨迹）。"""
    block = Path(block_dir)
    if not block.is_dir():
        raise PPOError(f"块目录不存在：{block}")
    removed: list[str] = []
    for name in ("snapshots", "cache"):
        target = block / name
        if target.is_dir():
            shutil.rmtree(target)
            removed.append(name)
        elif target.exists():
            target.unlink()
            removed.append(name)
    return {
        "block": str(block),
        "removed": removed,
        "kept": sorted(
            item.name for item in block.iterdir() if item.name not in removed
        ),
    }


def write_compact_ledger(
    path: str | os.PathLike[str],
    decisions: Sequence[Mapping[str, Any]],
    *,
    binding: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """永久紧凑账本：gzip JSONL（每决策一行），只保留审计必需字段。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise PPOError(f"紧凑账本已存在，拒绝覆盖：{target}")
    with gzip.open(target, "wt", encoding="utf-8", newline="\n") as handle:
        for decision in decisions:
            handle.write(storage.canonical_json(dict(decision)) + "\n")
    return {
        "schema_version": PPO_LEDGER_SCHEMA_VERSION,
        "kind": "ppo_compact_ledger",
        "path": str(target),
        "count": len(decisions),
        "bytes": target.stat().st_size,
        "sha256": storage.sha256_file(target),
        "binding": dict(binding or {}),
    }


def validate_ppo_cache_manifest(manifest: Mapping[str, Any]) -> None:
    """不 import NumPy 的缓存清单校验；shape / dtype / sha / rows 逐项钉住。"""
    if not isinstance(manifest, Mapping):
        raise PPOError("PPO 缓存 manifest 必须是对象")
    if manifest.get("kind") != "ppo_feature_cache":
        raise PPOError("PPO 缓存 manifest.kind 不符")
    if manifest.get("schema_version") != PPO_CACHE_SCHEMA_VERSION:
        raise PPOError("PPO 缓存 manifest schema 版本不符")
    if manifest.get("status") != "complete":
        raise PPOError("PPO 缓存不是完成态")
    rows = manifest.get("rows")
    candidates = manifest.get("candidates")
    if isinstance(rows, bool) or not isinstance(rows, int) or rows < 1:
        raise PPOError("PPO 缓存 rows 非法")
    if isinstance(candidates, bool) or not isinstance(candidates, int) or candidates < 1:
        raise PPOError("PPO 缓存 candidates 非法")
    feature = manifest.get("feature")
    if not isinstance(feature, Mapping):
        raise PPOError("PPO 缓存 feature 缺失")
    if feature.get("encoder_sha256") != FEATURE_ENCODER_SHA:
        raise PPOError("PPO 缓存绑定的特征编码器 sha 不是当前编码器")
    if feature.get("schema_sha256") != FEATURE_SCHEMA_SHA:
        raise PPOError("PPO 缓存绑定的特征 schema sha 不是当前 schema")
    if feature.get("state_dim") != STATE_FEATURE_DIM or feature.get("action_dim") != ACTION_FEATURE_DIM:
        raise PPOError("PPO 缓存特征维度不是当前编码器")
    files = manifest.get("files")
    if not isinstance(files, Mapping):
        raise PPOError("PPO 缓存 files 缺失")
    expected = {
        "states": [rows, STATE_FEATURE_DIM],
        "actions": [candidates, ACTION_FEATURE_DIM],
        "offsets": [rows + 1],
        "masks": [candidates],
        "chosen": [rows],
        "old_logprobs": [rows],
        "old_values": [rows],
        "rewards": [rows],
        "value_labels": [rows],
        "game_indices": [rows],
    }
    for name, shape in expected.items():
        entry = files.get(name)
        if not isinstance(entry, Mapping):
            raise PPOError(f"PPO 缓存缺文件条目 {name}")
        if list(entry.get("shape") or ()) != shape:
            raise PPOError(f"PPO 缓存 {name} 形状不符：{entry.get('shape')!r} != {shape}")
        if entry.get("dtype") != _PPO_CACHE_DTYPES[name]:
            raise PPOError(f"PPO 缓存 {name} dtype 不符")
        digest = entry.get("sha256")
        if not isinstance(digest, str) or len(digest) != 64:
            raise PPOError(f"PPO 缓存 {name} sha256 缺失 / 非法")
        byte_count = entry.get("bytes")
        if isinstance(byte_count, bool) or not isinstance(byte_count, int) or byte_count < 0:
            raise PPOError(f"PPO 缓存 {name} bytes 非法")
    if not isinstance(manifest.get("source"), Mapping):
        raise PPOError("PPO 缓存 source 缺失")
    if not isinstance(manifest.get("binding"), Mapping):
        raise PPOError("PPO 缓存 binding 缺失")


def _cache_file_entry(path: Path, *, dtype: str, shape: Sequence[int]) -> dict[str, Any]:
    return {
        "path": path.name,
        "dtype": dtype,
        "shape": [int(value) for value in shape],
        "bytes": path.stat().st_size,
        "sha256": storage.sha256_file(path),
    }


# ---------------------------------------------------------------------------
# 模型加载 / 对局 worker
# ---------------------------------------------------------------------------

_MODEL_CACHE: dict[tuple[str, str], Any] = {}


def _load_checked_model(spec: Mapping[str, Any]) -> Any:
    directory = str(spec["dir"])
    expected = str(spec["sha256"])
    key = (directory, expected)
    model = _MODEL_CACHE.get(key)
    if model is None:
        model = load_model(directory)
        actual = str(model.weights_sha256())
        if actual != expected:
            raise PPOError(
                f"模型 weights_sha256 不符：{directory} 实得 {actual} != {expected}"
            )
        _MODEL_CACHE[key] = model
    return model


def load_checked_model(spec: Mapping[str, Any]) -> Any:
    """公开入口：按 dir + sha256 加载并校验模型（评测 worker 复用）。"""
    return _load_checked_model(spec)


def _pool_context() -> multiprocessing.context.BaseContext:
    if "fork" in multiprocessing.get_all_start_methods():
        return multiprocessing.get_context("fork")
    return multiprocessing.get_context()


def ppo_game_task(task: Mapping[str, Any]) -> dict[str, Any]:
    """一个 PPO 采集分片：失败 / 停止时返回实际完成的局数，不提交半块。"""
    bc.configure_single_thread()
    started = time.perf_counter()
    task_id = str(task.get("task_id", "?"))
    group = str(task.get("group", ""))
    teacher_only = group == "A"
    stop_file = Path(task["stop_file"]) if task.get("stop_file") else None
    games = list(task.get("games", ()))
    games_started = 0
    games_completed = 0
    decisions: list[dict[str, Any]] = []
    game_rows: list[dict[str, Any]] = []
    metrics: dict[str, Any] = {}
    snapshot_info: dict[str, Any] | None = None
    writer: SnapshotShardWriter | None = None
    status = "failed"
    error_text: str | None = None
    try:
        if stop_file is not None and stop_file.exists():
            return {
                "status": "stopped",
                "task_id": task_id,
                "group": group,
                "games_started": 0,
                "games_completed": 0,
                "decisions": [],
                "game_rows": [],
                "metrics": {},
                "snapshot": None,
                "elapsed_seconds": round(time.perf_counter() - started, 6),
                "peak_rss_mib": storage.peak_rss_mib(),
                "error": None,
            }
        if storage.current_rss_mib() > storage.WORKER_MEMORY_LIMIT_MIB:
            raise storage.MemoryLimitError(
                f"worker RSS {storage.current_rss_mib():.1f} MiB 超过上限 "
                f"{storage.WORKER_MEMORY_LIMIT_MIB:.1f} MiB"
            )
        model_spec = task.get("model")
        model = _load_checked_model(model_spec) if model_spec else None
        frozen_specs = dict(task.get("frozen_models") or {})
        frozen_models = {
            snapshot_id: _load_checked_model(spec)
            for snapshot_id, spec in frozen_specs.items()
        }
        teacher = teacher_version_for(str(task.get("teacher_ref", "ai-v16")))
        if task.get("write_snapshots", True):
            writer = SnapshotShardWriter(task["snapshot_file"])
        else:
            writer = None
        status = "complete"
        for game in games:
            if stop_file is not None and stop_file.exists():
                status = "stopped"
                break
            if storage.current_rss_mib() > storage.WORKER_MEMORY_LIMIT_MIB:
                raise storage.MemoryLimitError(
                    f"worker RSS {storage.current_rss_mib():.1f} MiB 超过上限 "
                    f"{storage.WORKER_MEMORY_LIMIT_MIB:.1f} MiB"
                )
            games_started += 1
            frozen_snapshot = game.get("frozen_snapshot")
            frozen_seat = game.get("frozen_seat")
            frozen_model = None
            frozen_policy_version = None
            frozen_weights_sha = None
            if frozen_snapshot is not None:
                if frozen_snapshot not in frozen_models:
                    raise PPOError(f"未知冻结快照 id：{frozen_snapshot!r}")
                frozen_model = frozen_models[frozen_snapshot]
                frozen_policy_version = str(
                    frozen_specs[frozen_snapshot].get("policy_version", frozen_snapshot)
                )
                frozen_weights_sha = str(frozen_specs[frozen_snapshot]["sha256"])
            result = run_ppo_game(
                seed=int(game["seed"]),
                game_index=int(game["game_index"]),
                learning_seat=int(game["learning_seat"]),
                model=model,
                frozen_model=frozen_model,
                frozen_seat=frozen_seat,
                policy_version=str(task.get("policy_version", "ppo")),
                policy_weights_sha256=(
                    str(model_spec["sha256"]) if model_spec is not None else None
                ),
                frozen_policy_version=frozen_policy_version,
                frozen_weights_sha256=frozen_weights_sha,
                teacher_only=teacher_only,
                teacher_version=teacher,
                teacher_ref=str(task.get("teacher_ref", "ai-v16")),
                code_commit=task.get("code_commit"),
                environment=task.get("environment") or {},
                same_face_policy=task.get("same_face_policy", SAME_FACE_POLICY_SEMANTIC_V2),
                snapshot_sink=writer,
                record_decisions=not teacher_only,
            )
            games_completed += 1
            decisions.extend(result["decisions"])
            row = {
                "seed": result["seed"],
                "game_index": result["game_index"],
                "learning_seat": result["learning_seat"],
                "frozen_seat": result["frozen_seat"],
                "frozen_snapshot": frozen_snapshot,
                "frozen_policy_version": frozen_policy_version,
                "frozen_weights_sha256": frozen_weights_sha,
                "policy_version": str(task.get("policy_version", "ppo")),
                "policy_weights_sha256": (
                    str(model_spec["sha256"]) if model_spec is not None else None
                ),
                "outcome": result["outcome"],
                "teacher_only": bool(result["teacher_only"]),
                "metrics": result["metrics"],
                "queries_by_kind": result["queries_by_kind"],
            }
            game_rows.append(row)
            merge_metrics(metrics, result["metrics"])
        if writer is not None:
            if status == "complete":
                snapshot_info = writer.finalize()
                expected_count = (
                    int(metrics.get("teacher_learning_decisions", 0))
                    if teacher_only
                    else len(decisions)
                )
                if snapshot_info["count"] != expected_count:
                    raise PPOError(
                        f"快照行数 {snapshot_info['count']} != 学习决策数 {expected_count}"
                    )
            else:
                writer.abort()
                writer = None
    except Exception as error:  # noqa: BLE001 - 返回实际计数给父进程记账
        status = "failed"
        error_text = f"{type(error).__name__}: {error}"
        if writer is not None:
            writer.abort()
            writer = None
    elapsed = max(0.0, time.perf_counter() - started)
    return {
        "status": status,
        "task_id": task_id,
        "group": group,
        "games_started": games_started,
        "games_completed": games_completed,
        "decisions": decisions,
        "game_rows": game_rows,
        "metrics": metrics,
        "snapshot": snapshot_info,
        "elapsed_seconds": round(elapsed, 6),
        "peak_rss_mib": storage.peak_rss_mib(),
        "error": error_text,
    }


def _chunks(items: Sequence[Any], size: int) -> list[list[Any]]:
    return [list(items[start : start + size]) for start in range(0, len(items), size)]


def run_ppo_tasks(
    tasks: Sequence[Mapping[str, Any]],
    *,
    workers: int,
    stop_file: str | os.PathLike[str],
    on_result: Any | None = None,
    poll: Any | None = None,
    in_flight_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """有界派发 PPO 分片；进程数上限沿用仓库 8 worker / 1 GiB 纪律。"""
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise PPOError(f"workers 必须是正整数：{workers!r}")
    if workers > storage.MAX_WORKERS:
        raise PPOError(f"workers={workers} 超过上限 {storage.MAX_WORKERS}")
    with ProcessPoolExecutor(
        max_workers=min(workers, max(1, len(tasks))), mp_context=_pool_context()
    ) as executor:
        return run_bounded_tasks(
            tasks,
            executor=executor,
            task_fn=ppo_game_task,
            max_in_flight=min(workers, max(1, len(tasks))),
            stop_file=stop_file,
            on_result=on_result,
            poll=poll,
            in_flight_state=in_flight_state,
            poll_interval=1.0,
        )


def write_ppo_cache_manifest(
    manifest: Mapping[str, Any], directory: str | os.PathLike[str]
) -> dict[str, Any]:
    """把已校验的缓存清单原子写到目录。"""
    validate_ppo_cache_manifest(manifest)
    storage.atomic_write_json(Path(directory) / "manifest.json", dict(manifest))
    return dict(manifest)


# ---------------------------------------------------------------------------
# NumPy 面：特征缓存、PPO 更新、检查点（延迟 import）
# ---------------------------------------------------------------------------


def _numpy() -> Any:
    if "numpy" not in sys.modules:
        bc.configure_single_thread()
    import numpy as np

    return np


def build_ppo_feature_cache(
    task_results: Sequence[Mapping[str, Any]],
    *,
    output_dir: str | os.PathLike[str],
    binding: Mapping[str, Any],
    code_commit: str | None = None,
    environment: Mapping[str, Any] | None = None,
    on_progress: Any | None = None,
) -> dict[str, Any]:
    """把当前块的学习座位可见快照重新编码成 PPO 特征缓存（快照是权威）。"""
    np = _numpy()
    target = Path(output_dir)
    if target.exists():
        raise PPOError(f"PPO 特征缓存目录已存在，拒绝覆盖：{target}")
    if not isinstance(binding, Mapping):
        raise PPOError("PPO 缓存 binding 必须是对象")
    tasks = sorted(
        [
            result
            for result in task_results
            if result.get("status") == "complete"
            and str(result.get("group", "")) != "A"
            and (result.get("decisions") or (result.get("snapshot") or {}).get("count"))
        ],
        key=lambda item: str(item.get("task_id", "")),
    )
    if not tasks:
        raise PPOError("没有可建 PPO 特征缓存的学习轨迹")
    rows = sum(len(result.get("decisions") or ()) for result in tasks)
    candidates = sum(
        int(decision.get("candidate_count", 0))
        for result in tasks
        for decision in (result.get("decisions") or ())
    )
    if rows < 1 or candidates < 1:
        raise PPOError("PPO 特征缓存没有决策 / 候选")
    snapshot_shards: list[dict[str, Any]] = []
    for result in tasks:
        info = result.get("snapshot")
        if not isinstance(info, Mapping):
            raise PPOError(f"PPO 任务缺快照分片：{result.get('task_id')}")
        snapshot_shards.append(
            {
                "task_id": str(result.get("task_id")),
                "path": str(info.get("path")),
                "sha256": str(info.get("sha256")),
                "count": int(info.get("count", -1)),
                "bytes": int(info.get("bytes", -1)),
            }
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    before = storage.require_free_space(
        target.parent, storage.CACHE_MIN_FREE_BYTES, label="PPO 特征缓存"
    )
    temp_dir = Path(tempfile.mkdtemp(prefix=".ppo-cache.tmp-", dir=target.parent))
    started = time.perf_counter()
    try:
        offsets = np.empty(rows + 1, dtype=np.int64)
        chosen = np.empty(rows, dtype=np.int64)
        old_logprobs = np.empty(rows, dtype=np.float64)
        old_values = np.empty(rows, dtype=np.float64)
        rewards = np.empty(rows, dtype=np.float64)
        value_labels = np.empty(rows, dtype=np.float64)
        game_indices = np.empty(rows, dtype=np.int64)
        snapshot_shas = bytearray()
        masks = bytearray()
        row = 0
        cursor = 0
        with (
            (temp_dir / "states.f32").open("wb", buffering=1024 * 1024) as states_handle,
            (temp_dir / "actions.f32").open("wb", buffering=1024 * 1024) as actions_handle,
        ):
            for result in tasks:
                decisions = list(result.get("decisions") or ())
                info = result["snapshot"]
                snapshot_path = Path(info["path"])
                if not snapshot_path.is_file():
                    raise PPOError(f"快照分片缺失：{snapshot_path}")
                if storage.sha256_file(snapshot_path) != str(info["sha256"]):
                    raise PPOError(f"快照分片 sha 不符：{snapshot_path}")
                with snapshot_path.open("r", encoding="utf-8") as handle:
                    for decision in decisions:
                        line = handle.readline()
                        if not line:
                            raise PPOError(
                                f"快照分片提前结束：{snapshot_path} row={row}"
                            )
                        text = line.rstrip("\n")
                        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
                        if sha != decision.get("snapshot_sha256"):
                            raise PPOError(
                                f"行级快照 sha 不符：{snapshot_path} row={row}"
                            )
                        snapshot = load_snapshot(text)
                        body = snapshot["body"]
                        if (
                            body["actor"] != int(decision.get("actor", -1))
                            or int(body["seq"]) != int(decision.get("seq", -1))
                            or int(snapshot["header"]["game_seed"])
                            != int(decision.get("game_seed", -1))
                        ):
                            raise PPOError(
                                f"快照与决策身份不符：{snapshot_path} row={row}"
                            )
                        state = np.asarray(
                            encode_state_features(snapshot), dtype=np.float32
                        )
                        features = np.asarray(
                            snapshot_action_features(snapshot), dtype=np.float32
                        )
                        k = len(features)
                        mask = body["candidate_mask"]
                        if k != len(mask) or k != int(decision["candidate_count"]):
                            raise PPOError(
                                f"快照候选数与决策不符：{snapshot_path} row={row}"
                            )
                        chosen_index = int(decision["chosen_index"])
                        if not 0 <= chosen_index < k or not mask[chosen_index]:
                            raise PPOError(
                                f"chosen 不在合法候选：{snapshot_path} row={row}"
                            )
                        if cursor + k > candidates:
                            raise PPOError("PPO 缓存的候选数超过预计算总数")
                        states_handle.write(state.tobytes())
                        actions_handle.write(features.tobytes())
                        masks.extend(1 if item else 0 for item in mask)
                        offsets[row] = cursor
                        chosen[row] = chosen_index
                        old_logprobs[row] = float(decision["old_logprob"])
                        old_values[row] = float(decision["old_value"])
                        rewards[row] = float(decision["reward"])
                        value_labels[row] = float(decision["value_label"])
                        game_indices[row] = int(decision.get("game_index", -1))
                        snapshot_shas.extend(bytes.fromhex(sha))
                        cursor += k
                        row += 1
                        if on_progress is not None and row % 5_000 == 0:
                            on_progress(row, rows)
                    if handle.readline():
                        raise PPOError(
                            f"快照分片行数多于学习决策：{snapshot_path}"
                        )
                if int(info.get("count", -1)) != len(decisions):
                    raise PPOError(
                        f"快照分片计数 {info.get('count')} != 决策数 {len(decisions)}"
                    )
            states_handle.flush()
            os.fsync(states_handle.fileno())
            actions_handle.flush()
            os.fsync(actions_handle.fileno())
        offsets[rows] = cursor
        if row != rows or cursor != candidates:
            raise PPOError(
                f"PPO 缓存计数不符：rows={row}/{rows} candidates={cursor}/{candidates}"
            )
        storage.atomic_write_bytes(
            temp_dir / "offsets.i64", offsets.astype("<i8").tobytes()
        )
        storage.atomic_write_bytes(
            temp_dir / "chosen.i64", chosen.astype("<i8").tobytes()
        )
        storage.atomic_write_bytes(
            temp_dir / "old_logprobs.f64", old_logprobs.astype("<f8").tobytes()
        )
        storage.atomic_write_bytes(
            temp_dir / "old_values.f64", old_values.astype("<f8").tobytes()
        )
        storage.atomic_write_bytes(
            temp_dir / "rewards.f64", rewards.astype("<f8").tobytes()
        )
        storage.atomic_write_bytes(
            temp_dir / "value_labels.f64", value_labels.astype("<f8").tobytes()
        )
        storage.atomic_write_bytes(
            temp_dir / "game_indices.i64", game_indices.astype("<i8").tobytes()
        )
        storage.atomic_write_bytes(temp_dir / "masks.u8", bytes(masks))
        storage.atomic_write_bytes(
            temp_dir / "snapshot_sha256s.bin", bytes(snapshot_shas)
        )
        expected_sizes = {
            "states.f32": rows * STATE_FEATURE_DIM * 4,
            "actions.f32": candidates * ACTION_FEATURE_DIM * 4,
            "offsets.i64": (rows + 1) * 8,
            "chosen.i64": rows * 8,
            "old_logprobs.f64": rows * 8,
            "old_values.f64": rows * 8,
            "rewards.f64": rows * 8,
            "value_labels.f64": rows * 8,
            "game_indices.i64": rows * 8,
            "masks.u8": candidates,
            "snapshot_sha256s.bin": rows * 32,
        }
        for name, expected_size in expected_sizes.items():
            actual = (temp_dir / name).stat().st_size
            if actual != expected_size:
                raise PPOError(f"PPO 缓存文件 {name} 大小 {actual} != {expected_size}")
        file_entries = {
            "states": _cache_file_entry(
                temp_dir / "states.f32",
                dtype=_PPO_CACHE_DTYPES["states"],
                shape=(rows, STATE_FEATURE_DIM),
            ),
            "actions": _cache_file_entry(
                temp_dir / "actions.f32",
                dtype=_PPO_CACHE_DTYPES["actions"],
                shape=(candidates, ACTION_FEATURE_DIM),
            ),
            "offsets": _cache_file_entry(
                temp_dir / "offsets.i64",
                dtype=_PPO_CACHE_DTYPES["offsets"],
                shape=(rows + 1,),
            ),
            "masks": _cache_file_entry(
                temp_dir / "masks.u8",
                dtype=_PPO_CACHE_DTYPES["masks"],
                shape=(candidates,),
            ),
            "chosen": _cache_file_entry(
                temp_dir / "chosen.i64",
                dtype=_PPO_CACHE_DTYPES["chosen"],
                shape=(rows,),
            ),
            "old_logprobs": _cache_file_entry(
                temp_dir / "old_logprobs.f64",
                dtype=_PPO_CACHE_DTYPES["old_logprobs"],
                shape=(rows,),
            ),
            "old_values": _cache_file_entry(
                temp_dir / "old_values.f64",
                dtype=_PPO_CACHE_DTYPES["old_values"],
                shape=(rows,),
            ),
            "rewards": _cache_file_entry(
                temp_dir / "rewards.f64",
                dtype=_PPO_CACHE_DTYPES["rewards"],
                shape=(rows,),
            ),
            "value_labels": _cache_file_entry(
                temp_dir / "value_labels.f64",
                dtype=_PPO_CACHE_DTYPES["value_labels"],
                shape=(rows,),
            ),
            "game_indices": _cache_file_entry(
                temp_dir / "game_indices.i64",
                dtype=_PPO_CACHE_DTYPES["game_indices"],
                shape=(rows,),
            ),
        }
        manifest = {
            "kind": "ppo_feature_cache",
            "schema_version": PPO_CACHE_SCHEMA_VERSION,
            "status": "complete",
            "rows": int(rows),
            "candidates": int(candidates),
            "feature": {
                "state_dim": STATE_FEATURE_DIM,
                "action_dim": ACTION_FEATURE_DIM,
                "encoder_sha256": FEATURE_ENCODER_SHA,
                "schema_sha256": FEATURE_SCHEMA_SHA,
            },
            "source": {
                "snapshot_shards": snapshot_shards,
                "task_count": len(tasks),
                "reencoded_from_visible_snapshots": True,
            },
            "files": file_entries,
            "snapshot_sha256s": {
                "path": "snapshot_sha256s.bin",
                "rows": rows,
                "bytes": rows * 32,
                "sha256": storage.sha256_file(temp_dir / "snapshot_sha256s.bin"),
            },
            "binding": dict(binding),
            "code": {"commit": code_commit} if code_commit is not None else storage.git_state(),
            "environment": dict(
                environment
                or storage.environment_summary({"mode": "ppo_feature_cache"})
            ),
            "storage": {
                "start": before,
                "end": storage.filesystem_identity(target.parent),
            },
            "elapsed_seconds": round(time.perf_counter() - started, 6),
            "peak_rss_mib": storage.peak_rss_mib(),
            "built_utc": storage.now_iso(),
        }
        validate_ppo_cache_manifest(manifest)
        storage.atomic_write_json(temp_dir / "manifest.json", manifest)
        if target.exists():
            raise PPOError(f"PPO 特征缓存目录在构建期间出现，拒绝覆盖：{target}")
        os.replace(temp_dir, target)
        return manifest
    except BaseException:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


class PPOFeatureCache:
    """PPO 收集块的有界特征缓存（与 BC 缓存同形 + 轨迹标量）。"""

    def __init__(self, directory: str | os.PathLike[str], manifest: Mapping[str, Any]) -> None:
        np = _numpy()
        validate_ppo_cache_manifest(manifest)
        self._np = np
        self.directory = Path(directory)
        self.manifest = dict(manifest)
        self.rows = int(manifest["rows"])
        self.candidates = int(manifest["candidates"])
        self._state_dim = int(manifest["feature"]["state_dim"])
        self._action_dim = int(manifest["feature"]["action_dim"])
        files = manifest["files"]
        self._states_path = self.directory / files["states"]["path"]
        self._actions_path = self.directory / files["actions"]["path"]
        self._state_row_bytes = self._state_dim * 4
        self._action_row_bytes = self._action_dim * 4
        self.offsets = np.fromfile(
            self.directory / files["offsets"]["path"], dtype=np.int64, count=self.rows + 1
        )
        if self.offsets.shape != (self.rows + 1,) or int(self.offsets[0]) != 0 or int(self.offsets[-1]) != self.candidates:
            raise PPOError("PPO 缓存 offsets 端点不符")
        if bool(np.any(self.offsets[1:] < self.offsets[:-1])):
            raise PPOError("PPO 缓存 offsets 不是单调不减")
        self.chosen = np.fromfile(
            self.directory / files["chosen"]["path"], dtype=np.int64, count=self.rows
        )
        self.old_logprobs = np.fromfile(
            self.directory / files["old_logprobs"]["path"], dtype=np.float64, count=self.rows
        )
        self.old_values = np.fromfile(
            self.directory / files["old_values"]["path"], dtype=np.float64, count=self.rows
        )
        self.rewards = np.fromfile(
            self.directory / files["rewards"]["path"], dtype=np.float64, count=self.rows
        )
        self.value_labels = np.fromfile(
            self.directory / files["value_labels"]["path"], dtype=np.float64, count=self.rows
        )
        self.game_indices = np.fromfile(
            self.directory / files["game_indices"]["path"], dtype=np.int64, count=self.rows
        )
        self.masks = np.frombuffer(
            (self.directory / files["masks"]["path"]).read_bytes(), dtype=np.uint8
        )
        if self.masks.shape != (self.candidates,):
            raise PPOError("PPO 缓存 masks 长度不符")
        if int(np.sum(self.chosen < 0)) or bool(
            np.any(self.chosen >= (self.offsets[1:] - self.offsets[:-1]))
        ):
            raise PPOError("PPO 缓存 chosen 越界")
        self._states_fd: int | None = os.open(self._states_path, os.O_RDONLY)
        self._actions_fd: int | None = os.open(self._actions_path, os.O_RDONLY)

    def close(self) -> None:
        for attribute in ("_states_fd", "_actions_fd"):
            fd = getattr(self, attribute, None)
            if fd is not None:
                try:
                    os.close(int(fd))
                except OSError:
                    pass
                setattr(self, attribute, None)

    def __enter__(self) -> "PPOFeatureCache":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _pread_exact(self, fd: int, length: int, offset: int) -> bytes:
        chunks: list[bytes] = []
        remaining = length
        cursor = offset
        while remaining > 0:
            chunk = os.pread(fd, remaining, cursor)
            if not chunk:
                raise PPOError(f"PPO 缓存文件提前结束：offset={offset}")
            chunks.append(chunk)
            remaining -= len(chunk)
            cursor += len(chunk)
        return b"".join(chunks)

    def batch(self, rows: Sequence[int]) -> dict[str, Any]:
        np = self._np
        if self._states_fd is None or self._actions_fd is None:
            raise PPOError("PPO 缓存已关闭")
        indices = np.asarray(rows, dtype=np.int64)
        if indices.ndim != 1 or indices.size == 0:
            raise PPOError("PPO 缓存 batch 的 rows 必须是非空一维")
        if bool(np.any(indices < 0)) or bool(np.any(indices >= self.rows)):
            raise PPOError("PPO 缓存 batch 行号越界")
        counts = self.offsets[indices + 1] - self.offsets[indices]
        if bool(np.any(counts < 1)):
            raise PPOError("PPO 缓存出现空候选行")
        max_count = int(np.max(counts))
        batch = len(indices)
        states = np.empty((batch, self._state_dim), dtype=np.float64)
        actions = np.zeros((batch, max_count, self._action_dim), dtype=np.float64)
        mask = np.zeros((batch, max_count), dtype=bool)
        for position, row in enumerate(indices):
            row_int = int(row)
            start = int(self.offsets[row_int])
            end = int(self.offsets[row_int + 1])
            k = end - start
            states[position, :] = np.frombuffer(
                self._pread_exact(
                    self._states_fd, self._state_row_bytes, row_int * self._state_row_bytes
                ),
                dtype=np.float32,
            )
            actions[position, :k, :] = np.frombuffer(
                self._pread_exact(
                    self._actions_fd,
                    k * self._action_row_bytes,
                    start * self._action_row_bytes,
                ),
                dtype=np.float32,
            ).reshape(k, self._action_dim)
            mask[position, :k] = self.masks[start:end].astype(bool)
        chosen = np.asarray(self.chosen[indices], dtype=np.int64)
        return {
            "rows": indices,
            "states": states,
            "actions": actions,
            "mask": mask,
            "chosen": chosen,
            "counts": counts,
            "old_logprobs": np.asarray(self.old_logprobs[indices], dtype=np.float64),
            "old_values": np.asarray(self.old_values[indices], dtype=np.float64),
            "rewards": np.asarray(self.rewards[indices], dtype=np.float64),
            "value_labels": np.asarray(self.value_labels[indices], dtype=np.float64),
            "game_indices": np.asarray(self.game_indices[indices], dtype=np.int64),
        }


def load_ppo_feature_cache(
    directory: str | os.PathLike[str], *, verify: bool = True
) -> PPOFeatureCache:
    path = Path(directory)
    try:
        manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise PPOError(f"读不到 / 解析不了 PPO 缓存 manifest：{path}：{error}") from error
    validate_ppo_cache_manifest(manifest)
    for name, entry in manifest["files"].items():
        file_path = path / entry["path"]
        if not file_path.is_file():
            raise PPOError(f"PPO 缓存文件缺失：{file_path}")
        if file_path.stat().st_size != int(entry["bytes"]):
            raise PPOError(f"PPO 缓存文件字节数不符：{file_path}")
        if verify and storage.sha256_file(file_path) != entry["sha256"]:
            raise PPOError(f"PPO 缓存文件 sha 不符：{file_path}")
    return PPOFeatureCache(path, manifest)


def _log_probs_numpy(
    np: Any, forward: Mapping[str, Any], mask: Any, chosen: Any
) -> Any:
    masked = forward["logits_masked"]
    batch = int(masked.shape[0])
    row_max = np.max(masked, axis=1)
    shifted = np.where(mask, masked - row_max[:, None], -np.inf)
    exp_values = np.where(mask, np.exp(shifted), 0.0)
    denominator = row_max + np.log(np.sum(exp_values, axis=1))
    return masked[np.arange(batch), chosen] - denominator


def train_ppo_on_cache(
    cache: PPOFeatureCache,
    model: Any,
    optimizer: Any,
    *,
    line: str,
    block_index: int,
    aux_provider: Any | None = None,
    epochs: int = PPO_EPOCHS_PER_BLOCK,
    batch_size: int = PPO_BATCH_SIZE,
    on_progress: Any | None = None,
) -> dict[str, Any]:
    """按 1k 块 / 4 epoch / batch 256 做 PPO-Clip + 价值 BCE；可选辅助模仿梯度相加。"""
    np = _numpy()
    started = time.perf_counter()
    if cache.rows < 1:
        raise PPOError("PPO 缓存为空")
    if isinstance(epochs, bool) or not isinstance(epochs, int) or epochs < 1:
        raise PPOError(f"epochs 必须是正整数：{epochs!r}")
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise PPOError(f"batch_size 必须是正整数：{batch_size!r}")
    total_batches = epochs * ((cache.rows + batch_size - 1) // batch_size)
    step = 0
    updates = 0
    aux_steps = 0
    aux_zero_weight = 0
    policy_loss_sum = 0.0
    value_loss_sum = 0.0
    total_loss_sum = 0.0
    ratio_sum = 0.0
    clipped_sum = 0.0
    grad_norm_max = 0.0
    for epoch in range(epochs):
        order = ppo_epoch_order(
            cache.rows,
            line=line,
            block_index=block_index,
            epoch=epoch,
        )
        for start in range(0, len(order), batch_size):
            rows = order[start : start + batch_size]
            batch = cache.batch(rows)
            advantages = np.asarray(
                batch["rewards"] - (2.0 * batch["old_values"] - 1.0),
                dtype=np.float64,
            )
            result = model.loss_and_gradients(
                batch["states"],
                batch["actions"],
                batch["mask"],
                batch["chosen"],
                batch["old_logprobs"],
                advantages,
                batch["value_labels"],
                clip=PPO_CLIP,
                value_coef=PPO_VALUE_COEF,
            )
            gradients = {name: value for name, value in result["gradients"].items()}
            aux_payload = aux_provider(step) if aux_provider is not None else None
            if aux_payload is not None:
                aux_batch, aux_weight, _aux_index = aux_payload
                if float(aux_weight) == 0.0:
                    aux_zero_weight += 1
                else:
                    forward = model.forward_arrays(
                        aux_batch["states"],
                        aux_batch["actions"],
                        aux_batch["mask"],
                    )
                    aux_log_probs = _log_probs_numpy(
                        np, forward, aux_batch["mask"], aux_batch["chosen"]
                    )
                    row_weights = np.asarray(
                        bc.bc_row_weights(
                            aux_batch["counts"].tolist(),
                            batch_weight=float(aux_weight),
                        ),
                        dtype=np.float64,
                    )
                    aux_result = model.loss_and_gradients(
                        aux_batch["states"],
                        aux_batch["actions"],
                        aux_batch["mask"],
                        aux_batch["chosen"],
                        aux_log_probs,
                        row_weights,
                        np.zeros(len(aux_batch["chosen"]), dtype=np.float64),
                        clip=PPO_CLIP,
                        value_coef=0.0,
                    )
                    for name, value in aux_result["gradients"].items():
                        gradients[name] = gradients[name] + value
                    aux_steps += 1
            step_info = optimizer.step(model.parameters, gradients)
            updates += 1
            grad_norm_max = max(grad_norm_max, float(step_info["grad_norm"]))
            policy_loss_sum += float(result["policy_loss"])
            value_loss_sum += float(result["value_loss"])
            total_loss_sum += float(result["total_loss"])
            ratio_sum += float(result["mean_ratio"])
            clipped_sum += float(result["clipped_fraction"])
            step += 1
            if on_progress is not None:
                on_progress(step, total_batches)
    return {
        "schema_version": 1,
        "stage": "ppo_block_update",
        "line": line,
        "block_index": int(block_index),
        "rows": int(cache.rows),
        "candidates": int(cache.candidates),
        "epochs": int(epochs),
        "batch_size": int(batch_size),
        "batches": int(total_batches),
        "updates": int(updates),
        "aux_updates": int(aux_steps),
        "aux_zero_weight_batches": int(aux_zero_weight),
        "policy_loss_mean": policy_loss_sum / updates if updates else None,
        "value_loss_mean": value_loss_sum / updates if updates else None,
        "total_loss_mean": total_loss_sum / updates if updates else None,
        "mean_ratio": ratio_sum / updates if updates else None,
        "clipped_fraction_mean": clipped_sum / updates if updates else None,
        "grad_norm_max": grad_norm_max,
        "elapsed_seconds": round(time.perf_counter() - started, 6),
        "peak_rss_mib": storage.peak_rss_mib(),
    }


def make_aux_provider(
    schedule: Mapping[str, Any],
    bc_cache: Any,
    *,
    block_index: int,
    total_steps: int,
    probe_count: int | None = None,
):
    """构造 PPO step → 冻结辅助批的 provider；短测可用前 probe_count 批探针。"""
    bc.validate_aux_schedule(schedule)
    if probe_count is not None:
        probe = aux_probe_batches(schedule, probe_count)
        if len(probe) > total_steps:
            raise PPOError(
                f"短测辅助探针 {len(probe)} 批超过 PPO 步数 {total_steps}"
            )
        positions = {
            int(math.floor((offset + 0.5) * total_steps / len(probe))): pair
            for offset, pair in enumerate(probe)
        }
    else:
        positions = aux_pairs_for_block(
            schedule, block_index=block_index, total_steps=total_steps
        )
    batch_size = int(schedule["batch_size"])
    order = schedule["order"]

    def provider(step_index: int):
        pair = positions.get(int(step_index))
        if pair is None:
            return None
        batch_index, weight = pair
        start = batch_index * batch_size
        end = min(int(schedule["decision_count"]), start + batch_size)
        rows = order[start:end]
        return bc_cache.batch(rows), float(weight), int(batch_index)

    return provider


# ---------------------------------------------------------------------------
# 检查点：模型 + AdamW 状态 + 块级绑定
# ---------------------------------------------------------------------------


def _optimizer_state_bytes(optimizer: Any) -> bytes:
    np = _numpy()
    digest = hashlib.sha256()
    digest.update(repr(int(optimizer.state.step)).encode("ascii"))
    for name in sorted(optimizer.state.m):
        for label, value in (("m", optimizer.state.m[name]), ("v", optimizer.state.v[name])):
            array = np.ascontiguousarray(value, dtype=np.float64)
            digest.update(name.encode("utf-8"))
            digest.update(label.encode("ascii"))
            digest.update(repr(tuple(array.shape)).encode("ascii"))
            digest.update(array.tobytes())
    return digest.digest()


def optimizer_state_sha256(optimizer: Any) -> str:
    """AdamW 状态的独立摘要（续跑绑定用；与 checkpoint.json 的 optimizer_sha256 同源）。"""
    return _optimizer_state_bytes(optimizer).hex()


def optimizer_config_sha256(
    *,
    lr: float,
    weight_decay: float,
    betas: Sequence[float],
    eps: float,
    max_grad_norm: float,
    parameters: Sequence[str],
) -> str:
    """冻结优化器配置 / 参数集合的独立摘要（不含矩，与状态摘要分开）。"""
    return storage.sha256_text(
        storage.canonical_json(
            {
                "lr": float(lr),
                "weight_decay": float(weight_decay),
                "betas": [float(value) for value in betas],
                "eps": float(eps),
                "max_grad_norm": float(max_grad_norm),
                "parameters": [str(name) for name in parameters],
            }
        )
    )


def _validate_frozen_optimizer_config(
    manifest: Mapping[str, Any], model: Any
) -> dict[str, Any]:
    """校验冻结的 AdamW 超参与参数集合；旧短测 checkpoint 缺 config_sha256 也校验值。"""
    try:
        lr = float(manifest["lr"])
        weight_decay = float(manifest["weight_decay"])
        betas = [float(value) for value in manifest["betas"]]
        eps = float(manifest["eps"])
        max_grad_norm = float(manifest["max_grad_norm"])
        parameters = [str(name) for name in manifest["parameters"]]
    except (KeyError, TypeError, ValueError) as error:
        raise PPOError(f"优化器配置缺字段 / 类型非法：{error}") from error
    if lr != float(PPO_LR):
        raise PPOError(f"冻结优化器 lr 不符：{lr!r} != {PPO_LR!r}")
    if weight_decay != float(PPO_WEIGHT_DECAY):
        raise PPOError(
            f"冻结优化器 weight_decay 不符：{weight_decay!r} != {PPO_WEIGHT_DECAY!r}"
        )
    if betas != [float(value) for value in PPO_ADAMW_BETAS]:
        raise PPOError(f"冻结优化器 betas 不符：{betas!r} != {list(PPO_ADAMW_BETAS)!r}")
    if eps != float(PPO_ADAMW_EPS):
        raise PPOError(f"冻结优化器 eps 不符：{eps!r} != {PPO_ADAMW_EPS!r}")
    if max_grad_norm != float(PPO_MAX_GRAD_NORM):
        raise PPOError(
            f"冻结优化器 max_grad_norm 不符：{max_grad_norm!r} != {PPO_MAX_GRAD_NORM!r}"
        )
    model_names = set(model.parameters.keys())
    if len(parameters) != len(set(parameters)) or set(parameters) != model_names:
        raise PPOError("优化器参数集合与模型参数集合不一致")
    expected_config = optimizer_config_sha256(
        lr=lr,
        weight_decay=weight_decay,
        betas=betas,
        eps=eps,
        max_grad_norm=max_grad_norm,
        parameters=parameters,
    )
    stored_config = manifest.get("config_sha256")
    if stored_config is not None and stored_config != expected_config:
        raise PPOError("优化器配置摘要与冻结值不一致")
    return {
        "lr": lr,
        "weight_decay": weight_decay,
        "betas": betas,
        "eps": eps,
        "max_grad_norm": max_grad_norm,
        "parameters": parameters,
        "config_sha256": expected_config,
    }


def save_ppo_checkpoint(
    directory: str | os.PathLike[str],
    model: Any,
    optimizer: Any,
    *,
    binding: Mapping[str, Any],
    code_commit: str | None = None,
    environment: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """原子保存 PPO 检查点（模型、AdamW 状态、绑定摘要）。"""
    np = _numpy()
    target = Path(directory)
    if target.exists():
        raise PPOError(f"检查点目录已存在，拒绝覆盖：{target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix=".ppo-checkpoint.tmp-", dir=target.parent))
    try:
        from .model import save_model

        model_manifest = save_model(
            model,
            temp / "model",
            code_commit=code_commit,
            environment=environment,
        )
        names = sorted(optimizer.state.m)
        arrays = {
            f"m_{name}": optimizer.state.m[name]
            for name in names
        } | {
            f"v_{name}": optimizer.state.v[name]
            for name in names
        }
        np.savez(temp / "optimizer.npz", **arrays)
        optimizer_manifest = {
            "kind": "ppo_adamw_state",
            "schema_version": 1,
            "step": int(optimizer.state.step),
            "lr": float(optimizer.lr),
            "weight_decay": float(optimizer.weight_decay),
            "betas": [float(value) for value in optimizer.betas],
            "eps": float(optimizer.eps),
            "max_grad_norm": float(optimizer.max_grad_norm),
            "parameters": names,
            "sha256": _optimizer_state_bytes(optimizer).hex(),
            "config_sha256": optimizer_config_sha256(
                lr=float(optimizer.lr),
                weight_decay=float(optimizer.weight_decay),
                betas=[float(value) for value in optimizer.betas],
                eps=float(optimizer.eps),
                max_grad_norm=float(optimizer.max_grad_norm),
                parameters=names,
            ),
        }
        storage.atomic_write_json(temp / "optimizer.json", optimizer_manifest)
        checkpoint = {
            "kind": "ppo_checkpoint",
            "schema_version": 1,
            "binding": dict(binding),
            "weights_sha256": str(model.weights_sha256()),
            "model_manifest_sha256": storage.sha256_file(temp / "model" / "manifest.json"),
            "optimizer_sha256": optimizer_manifest["sha256"],
            "optimizer_config_sha256": optimizer_manifest["config_sha256"],
            "optimizer_step": int(optimizer.state.step),
            "model_parameter_count": model.parameter_count(),
            "feature_schema_sha": model_manifest["feature_schema_sha"],
            "feature_encoder_sha": model_manifest["feature_encoder_sha"],
            "code_commit": code_commit,
            "environment": dict(environment or {}),
            "saved_utc": storage.now_iso(),
        }
        storage.atomic_write_json(temp / "checkpoint.json", checkpoint)
        if target.exists():
            raise PPOError(f"检查点目录在保存期间出现：{target}")
        os.replace(temp, target)
        return checkpoint
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise


def load_ppo_checkpoint(
    directory: str | os.PathLike[str], *, require_binding: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """读取并校验 PPO 检查点；绑定不匹配即拒绝。"""
    np = _numpy()
    from .model import AdamW, load_model

    path = Path(directory)
    try:
        checkpoint = json.loads((path / "checkpoint.json").read_text(encoding="utf-8"))
        optimizer_manifest = json.loads(
            (path / "optimizer.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError) as error:
        raise PPOError(f"读不到 / 解析不了检查点：{path}：{error}") from error
    if checkpoint.get("kind") != "ppo_checkpoint" or checkpoint.get("schema_version") != 1:
        raise PPOError("检查点 kind / schema 不认识")
    if require_binding is not None and dict(checkpoint.get("binding") or {}) != dict(require_binding):
        raise PPOError("检查点绑定与当前续跑请求不一致")
    if optimizer_manifest.get("kind") != "ppo_adamw_state" or optimizer_manifest.get("schema_version") != 1:
        raise PPOError("AdamW 状态 manifest 不认识")
    model = load_model(path / "model")
    if str(model.weights_sha256()) != checkpoint.get("weights_sha256"):
        raise PPOError("检查点 weights_sha256 与模型不符")
    if storage.sha256_file(path / "model" / "manifest.json") != checkpoint.get("model_manifest_sha256"):
        raise PPOError("检查点模型 manifest sha 不符")
    optimizer_config = _validate_frozen_optimizer_config(optimizer_manifest, model)
    if (
        checkpoint.get("optimizer_config_sha256") is not None
        and checkpoint.get("optimizer_config_sha256")
        != optimizer_config["config_sha256"]
    ):
        raise PPOError("检查点 optimizer_config_sha256 与优化器配置不符")
    optimizer = AdamW(
        model.parameters,
        lr=optimizer_config["lr"],
        weight_decay=optimizer_config["weight_decay"],
        betas=tuple(optimizer_config["betas"]),
        eps=optimizer_config["eps"],
        max_grad_norm=optimizer_config["max_grad_norm"],
    )
    with np.load(path / "optimizer.npz") as payload:
        names = list(optimizer_manifest["parameters"])
        for name in names:
            for prefix, target in (("m_", optimizer.state.m), ("v_", optimizer.state.v)):
                key = f"{prefix}{name}"
                if key not in payload:
                    raise PPOError(f"优化器状态缺 {key}")
                array = np.asarray(payload[key], dtype=np.float64)
                if tuple(array.shape) != tuple(model.parameters[name].shape):
                    raise PPOError(f"优化器状态 {key} 形状不符")
                target[name] = array
    optimizer.state.step = int(optimizer_manifest["step"])
    if _optimizer_state_bytes(optimizer).hex() != checkpoint.get("optimizer_sha256"):
        raise PPOError("检查点 AdamW 状态 sha 不符")
    return {
        "model": model,
        "optimizer": optimizer,
        "checkpoint": checkpoint,
        "optimizer_manifest": optimizer_manifest,
    }


def measure_eval_forward(
    cache: PPOFeatureCache,
    model: Any,
    *,
    batch_size: int = 256,
) -> dict[str, Any]:
    """确定性评测前向路径的微基准（不跑新对局、不用于选模）。"""
    np = _numpy()
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise PPOError(f"batch_size 必须是正整数：{batch_size!r}")
    started = time.perf_counter()
    rows_seen = 0
    candidates_seen = 0
    for start in range(0, cache.rows, batch_size):
        rows = list(range(start, min(cache.rows, start + batch_size)))
        batch = cache.batch(rows)
        forward = model.forward_arrays(
            batch["states"], batch["actions"], batch["mask"]
        )
        _ = np.argmax(forward["logits_masked"], axis=1)
        rows_seen += len(rows)
        candidates_seen += int(np.sum(batch["counts"]))
    elapsed = time.perf_counter() - started
    return {
        "rows": int(cache.rows),
        "rows_seen": rows_seen,
        "candidates_seen": candidates_seen,
        "batch_size": int(batch_size),
        "wall_seconds": elapsed,
        "rows_per_second": rows_seen / elapsed if elapsed > 0 else None,
        "forward_seconds_per_row": elapsed / rows_seen if rows_seen else None,
    }


TICKET03_FROZEN_INPUT_SHA256: dict[str, str] = {
    "bc_weights": "78c44718927320160a411ca62f3767d2659423a6f15b10b6ba6fd0a528246d90",
    "bc_plus_weights": "0dc0f88d851ec1c9ee59d9f82518937f268eb9a37623e4cf4ea919a2e44076e9",
    "bc_model_manifest": "8659791eb993e418277fe3bd6b77c70c8dd9f10c57055a906ca98677086990fd",
    "bc_plus_model_manifest": "d1a15f83898224b2a17fdedb84de245f25b79b7b56cf4ae8453a0b5167e2eb8a",
    "collection_manifest": "05c05c5c7494d78a09aa97adde4a1c9395514dc886a5c60f2e425340ec723c6d",
    "train_cache_manifest": "8253358d00eecc38d89076c12c98d3239a7e3e0505464d90917a8fa64161ede4",
    "aux_schedule": "4155f16f132d0f7374d00595bf061031358c1bb9d06ab5325a9e68eab022754d",
    "reference_results": "302b80d544a3a21ea9795a621ec7a544cc6d86cacc19f720fa9606739875f743",
}
"""运行单 §1 的票 03 冻结模型 / 数据摘要（任何不符即停，不重选 / 重采）。"""


def verify_ticket03_frozen_inputs(bc_run_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """正式入口 / 唯一启动器 preflight：核对票 03 八项冻结输入与实际摘要。"""
    run_path = Path(bc_run_dir)
    actual: dict[str, str] = {}
    try:
        for arm_dir, weights_key, manifest_key in (
            ("bc", "bc_weights", "bc_model_manifest"),
            ("bc-plus", "bc_plus_weights", "bc_plus_model_manifest"),
        ):
            manifest_path = run_path / arm_dir / "model" / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            actual[weights_key] = str(manifest.get("weights_sha256"))
            actual[manifest_key] = storage.sha256_file(manifest_path)
        actual["collection_manifest"] = storage.sha256_file(
            run_path / "collection" / "manifest.json"
        )
        actual["train_cache_manifest"] = storage.sha256_file(
            run_path / "cache" / "train" / "manifest.json"
        )
        actual["aux_schedule"] = storage.sha256_file(
            run_path / "bc-plus" / "schedule.json"
        )
        actual["reference_results"] = storage.sha256_file(
            run_path / "reference" / "results.json"
        )
    except (OSError, ValueError) as error:
        raise PPOError(f"读不到票 03 冻结输入：{run_path}：{error}") from error
    mismatches = {
        key: {"expected": expected, "actual": actual.get(key)}
        for key, expected in TICKET03_FROZEN_INPUT_SHA256.items()
        if actual.get(key) != expected
    }
    if mismatches:
        raise PPOError(f"票 03 冻结输入摘要不符，停止：{mismatches}")
    frozen = load_ticket03_models(run_path)
    return {
        "run_dir": str(run_path),
        "sha256": {key: actual[key] for key in sorted(actual)},
        "models": frozen["models"],
        "guardrail": frozen["guardrail"],
    }


def verify_formal_preflight(bc_run_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """唯一正式启动器入口：先查工作树清洁，再查票 03 冻结输入。"""
    code = storage.git_state()
    if code.get("dirty"):
        raise PPOError("正式运行拒绝 dirty worktree；先提交并保持工作树清洁")
    result = verify_ticket03_frozen_inputs(bc_run_dir)
    return {"code": dict(code), **result}


def load_ticket03_models(bc_run_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """读取票 03 冻结的 BC / BC+ 模型与 guardrail；未通过 / 触发即停。"""
    run_path = Path(bc_run_dir)
    try:
        reference = json.loads(
            (run_path / "reference" / "results.json").read_text(encoding="utf-8")
        )
        quality = json.loads(
            (run_path / "quality" / "metrics.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError) as error:
        raise PPOError(f"读不到票 03 的冻结结果：{run_path}：{error}") from error
    if reference.get("kind") != "bc_reference" or reference.get("status") != "complete":
        raise PPOError("票 03 配对参照不是完成态")
    if quality.get("quality_passed") is not True:
        raise PPOError("票 03 质量门未通过，不能进入 PPO")
    guardrail = reference.get("guardrail")
    if not isinstance(guardrail, Mapping):
        raise PPOError("票 03 参照缺 BC+ guardrail")
    if guardrail.get("triggered") is not False:
        raise PPOError("BC+ guardrail 已触发，不能进入票 04 PPO")
    if guardrail.get("status") == "control_weak":
        raise PPOError("BC+ 控制偏弱，须用户裁定后才能进入正式 PPO")
    models_raw = reference.get("models")
    if not isinstance(models_raw, Mapping):
        raise PPOError("票 03 参照缺模型清单")
    models: dict[str, dict[str, Any]] = {}
    for arm in ("bc", "bc_plus"):
        entry = models_raw.get(arm)
        if not isinstance(entry, Mapping):
            raise PPOError(f"票 03 参照缺 {arm} 模型")
        directory = Path(str(entry.get("dir")))
        expected = str(entry.get("sha256"))
        if not directory.is_dir():
            raise PPOError(f"{arm} 模型目录不存在：{directory}")
        try:
            manifest = json.loads(
                (directory / "manifest.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError) as error:
            raise PPOError(f"{arm} 模型 manifest 读不回：{error}") from error
        if manifest.get("weights_sha256") != expected:
            raise PPOError(
                f"{arm} 模型 weights_sha256 与票 03 参照不符："
                f"{manifest.get('weights_sha256')} != {expected}"
            )
        models[arm] = {
            "dir": str(directory),
            "sha256": expected,
            "weights_sha256": expected,
        }
    return {
        "run_dir": str(run_path),
        "models": models,
        "guardrail": dict(guardrail),
        "quality_passed": True,
    }


def remaining_seed_sha256() -> tuple[tuple[int, ...], str]:
    from .seeds import short_remaining_seeds

    seeds = short_remaining_seeds()
    digest = storage.sha256_text(storage.canonical_json(list(seeds)))
    return seeds, digest


def build_short_test_tasks(
    *,
    plan: Sequence[Mapping[str, Any]],
    bc_model: Mapping[str, Any],
    bc_plus_model: Mapping[str, Any],
    snapshot_dir: str | os.PathLike[str],
    stop_file: str | os.PathLike[str],
    environment: Mapping[str, Any],
    code_commit: str | None,
    same_face_policy: str = SAME_FACE_POLICY_SEMANTIC_V2,
    shard_games: int = 25,
) -> list[dict[str, Any]]:
    """把 448 局短测计划切成 worker 任务；C 组快照座位由专用流决定。"""
    if isinstance(shard_games, bool) or not isinstance(shard_games, int) or shard_games < 1:
        raise PPOError(f"shard_games 必须是正整数：{shard_games!r}")
    snapshot_root = Path(snapshot_dir)
    snapshot_root.mkdir(parents=True, exist_ok=True)
    bc_sha = str(bc_model["sha256"])
    bc_plus_sha = str(bc_plus_model["sha256"])
    frozen_id = "frozen-bc-plus"
    frozen_spec = {
        "dir": str(bc_plus_model["dir"]),
        "sha256": bc_plus_sha,
        "policy_version": f"frozen-bc-plus-{bc_plus_sha[:12]}",
    }
    tasks: list[dict[str, Any]] = []
    for group in ("A", "B", "C"):
        group_plan = [item for item in plan if item["group"] == group]
        for shard_index, chunk in enumerate(_chunks(group_plan, shard_games)):
            games: list[dict[str, Any]] = []
            for item in chunk:
                game = {
                    "seed": int(item["seed"]),
                    "game_index": int(item["game_index"]),
                    "learning_seat": int(item["learning_seat"]),
                }
                if group == "C":
                    assignment = select_opponent(
                        int(item["seed"]),
                        int(item["learning_seat"]),
                        p_numerator=8,
                        p_denominator=8,
                        available_snapshots=(frozen_id,),
                    )
                    if not assignment["replace"]:
                        raise PPOError("短测 C 组必须替换一个非学习座位")
                    game["frozen_seat"] = int(assignment["seat"])
                    game["frozen_snapshot"] = frozen_id
                games.append(game)
            task_id = f"{group.lower()}/{shard_index:05d}"
            task = {
                "task_id": task_id,
                "group": group,
                "games": games,
                "model": (
                    None
                    if group == "A"
                    else {
                        "dir": str(bc_model["dir"]),
                        "sha256": bc_sha,
                    }
                ),
                "frozen_models": {frozen_id: frozen_spec} if group == "C" else {},
                "teacher_ref": "ai-v16",
                "policy_version": (
                    "v16-teacher" if group == "A" else f"bc-{bc_sha[:12]}"
                ),
                "code_commit": code_commit,
                "environment": dict(environment),
                "same_face_policy": same_face_policy,
                "snapshot_file": str(snapshot_root / f"{group.lower()}-{shard_index:05d}.jsonl"),
                "stop_file": str(stop_file),
                "write_snapshots": True,
                "work_units": len(games),
            }
            tasks.append(task)
    return tasks


TICKET04_SHORT_PLANNED_SECONDS = 600.0
TICKET04_SHORT_CAP_SECONDS = 1_800.0


def run_short_test(
    *,
    bc_run_dir: str | os.PathLike[str],
    run_root: str | os.PathLike[str] | None = None,
    run_name: str = "neural-short-1-remainder",
    workers: int = 8,
    shard_games: int = 25,
    allow_rerun: bool = False,
    rerun_reason: str | None = None,
    ledger_root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """跑 `neural-short-1` 余下 448 局的端到端短测；交账本与可复算报告。"""
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise PPOError(f"workers 必须是正整数：{workers!r}")
    if workers > storage.MAX_WORKERS:
        raise PPOError(f"workers={workers} 超过上限 {storage.MAX_WORKERS}")
    bc.configure_single_thread()
    resolved_root = storage.require_run_root(storage.resolve_run_root(run_root))
    run_dir = storage.run_directory(resolved_root, run_name)
    if run_dir.exists():
        raise PPOError(f"短测 run 目录已存在，拒绝覆盖：{run_dir}")
    frozen = load_ticket03_models(bc_run_dir)
    bc_model = frozen["models"]["bc"]
    bc_plus_model = frozen["models"]["bc_plus"]
    plan = short_test_group_plan()
    seeds, seed_sha = remaining_seed_sha256()
    if tuple(item["seed"] for item in plan) != seeds:
        raise PPOError("短测计划的种子与 neural-short-1 余下种子不一致")
    policy = SAME_FACE_POLICY_SEMANTIC_V2
    code = storage.git_state()
    environment = storage.environment_summary(
        {
            "mode": "ticket04-short-test",
            "same_face_policy": policy,
            "workers_requested": workers,
            "shard_games": shard_games,
        }
    )
    identity = {
        "protocol": "ticket04-short-test-v1",
        "batch": "neural-short-1",
        "cohort": "remaining-448",
        "seed_sha256": seed_sha,
        "groups": [
            {"group": group, "games": deals}
            for group, deals in SHORT_REMAINING_GROUP_SIZES
        ],
        "models": {
            "bc_weights_sha256": bc_model["sha256"],
            "bc_plus_weights_sha256": bc_plus_model["sha256"],
        },
        "same_face_policy": policy,
        "code_commit": code.get("commit"),
    }
    ledger = storage.ExecutionLedger(ledger_root)
    handle = ledger.begin(
        identity=identity,
        stage="short-test",
        run_name=run_name,
        run_dir=run_dir,
        planned_seconds=TICKET04_SHORT_PLANNED_SECONDS,
        cap_seconds=TICKET04_SHORT_CAP_SECONDS,
        allow_rerun=allow_rerun,
        rerun_reason=rerun_reason,
        metadata={
            "batch": "neural-short-1",
            "cohort": "remaining-448",
            "games": 448,
            "bc_run_dir": str(Path(bc_run_dir)),
            "guardrail": frozen["guardrail"],
        },
    )
    progress_state: dict[str, Any] = {
        "games_started": 0,
        "games_completed": 0,
        "decisions": 0,
        "candidates": 0,
        "worker_seconds": 0.0,
        "peak_rss_worker_mib": 0.0,
        "tasks_completed": 0,
    }
    guard: storage.RuntimeGuard | None = None
    scheduler_result: Mapping[str, Any] | None = None
    started = time.perf_counter()
    stage_started_iso = str(handle.record.get("started_utc"))
    failure_written = False
    short_dir = run_dir / "short-test"
    registry_record: dict[str, Any] | None = None
    registry_handle: Any | None = None

    def guard_counts() -> dict[str, Any]:
        return {
            "games_started": int(progress_state["games_started"]),
            "games_completed": int(progress_state["games_completed"]),
            "decisions_completed": int(progress_state["decisions"]),
            "candidates_completed": int(progress_state["candidates"]),
            "worker_seconds": round(float(progress_state["worker_seconds"]), 6),
            "peak_rss_worker_mib": round(
                float(progress_state["peak_rss_worker_mib"]), 2
            ),
        }

    def failure_payload(
        error: str, scheduler: Mapping[str, Any] | None, *, wall_seconds: float
    ) -> dict[str, Any]:
        return {
            "kind": "ppo_short_test_failure",
            "schema_version": 1,
            "status": "failed",
            "run_name": run_name,
            "error": error,
            "scheduler": dict(scheduler or {}),
            "executed": guard_counts(),
            "execution": {
                "key": handle.execution_key,
                "attempt": handle.attempt,
                "ledger_root": str(ledger.root),
                "planned_seconds": TICKET04_SHORT_PLANNED_SECONDS,
                "cap_seconds": TICKET04_SHORT_CAP_SECONDS,
            },
            "wall_seconds": round(wall_seconds, 6),
            "started_utc": stage_started_iso,
            "finished_utc": storage.now_iso(),
        }

    try:
        guard = storage.RuntimeGuard(
            ledger,
            handle,
            stage="short-test",
            planned_seconds=TICKET04_SHORT_PLANNED_SECONDS,
            cap_seconds=TICKET04_SHORT_CAP_SECONDS,
            planned_overhead_seconds=60.0,
        )
        guard.check(completed=0, total=448, label="start", counts=guard_counts())
        run_dir.mkdir(parents=True, exist_ok=False)
        registry_root = Path(ledger.root).parent / "registry"
        registry_handle = registry.RunRegistry(
            [resolved_root],
            index_root=registry_root,
        )
        registry_identity = registry.build_run_identity(
            batch_name="neural-short-1",
            batch_seeds_sha256=seed_sha,
            stage="short-test",
            models={
                "policy": bc_model["sha256"],
                "frozen_snapshot": bc_plus_model["sha256"],
            },
            code_commit=str(code.get("commit") or "unknown"),
            environment_sha256=storage.sha256_text(storage.canonical_json(environment)),
        )
        registry_record = registry_handle.register(
            run_id=run_name,
            run_dir=run_dir,
            identity=registry_identity,
            metadata={
                "protocol": "ticket04-short-test-v1",
                "batch": "neural-short-1",
                "cohort": "remaining-448",
                "games": 448,
                "bc_run_dir": str(Path(bc_run_dir)),
            },
        )
        short_dir.mkdir(parents=True, exist_ok=False)
        snapshot_dir = short_dir / "snapshots"
        stop_path = new_stop_file(short_dir, label="short")
        tasks = build_short_test_tasks(
            plan=plan,
            bc_model=bc_model,
            bc_plus_model=bc_plus_model,
            snapshot_dir=snapshot_dir,
            stop_file=stop_path,
            environment=environment,
            code_commit=code.get("commit"),
            same_face_policy=policy,
            shard_games=shard_games,
        )
        in_flight_state: dict[str, Any] = {
            "tasks_in_flight": 0,
            "units_in_flight": 0.0,
            "tasks_completed": 0,
        }

        def on_result(result: Mapping[str, Any]) -> None:
            progress_state["games_started"] += int(result.get("games_started", 0))
            progress_state["games_completed"] += int(result.get("games_completed", 0))
            progress_state["decisions"] += len(result.get("decisions") or ())
            progress_state["candidates"] += sum(
                int(decision.get("candidate_count", 0))
                for decision in (result.get("decisions") or ())
            )
            progress_state["worker_seconds"] += float(result.get("elapsed_seconds", 0.0))
            peak = float(result.get("peak_rss_mib", 0.0))
            progress_state["peak_rss_worker_mib"] = max(
                float(progress_state["peak_rss_worker_mib"]), peak
            )
            progress_state["tasks_completed"] += 1
            if peak > storage.WORKER_MEMORY_LIMIT_MIB:
                raise storage.MemoryLimitError(
                    f"worker {result.get('task_id', '?')} 峰值 RSS {peak:.1f} MiB "
                    f"超过上限 {storage.WORKER_MEMORY_LIMIT_MIB:.1f} MiB"
                )
            guard.check(
                completed=int(progress_state["games_completed"]),
                total=448.0,
                label=f"task {result.get('task_id', '?')}",
                counts=guard_counts(),
                in_flight_units=float(in_flight_state["units_in_flight"]),
                warmup=int(in_flight_state["tasks_completed"]) < min(workers, len(tasks)),
            )

        def poll() -> None:
            guard.check(
                completed=int(progress_state["games_completed"]),
                total=448.0,
                label="poll",
                counts=guard_counts(),
                in_flight_units=float(in_flight_state["units_in_flight"]),
                warmup=int(in_flight_state["tasks_completed"]) < min(workers, len(tasks)),
            )

        guard.begin_work()
        scheduler_result = run_ppo_tasks(
            tasks,
            workers=workers,
            stop_file=stop_path,
            on_result=on_result,
            poll=poll,
            in_flight_state=in_flight_state,
        )
        if (
            scheduler_result.get("errors")
            or scheduler_result.get("stop_requested")
            or int(scheduler_result.get("tasks_completed", 0)) != len(tasks)
            or int(scheduler_result.get("tasks_not_submitted", 0)) != 0
        ):
            raise PPOError(
                "短测采集未完成："
                f"errors={scheduler_result.get('errors')} "
                f"tasks_completed={scheduler_result.get('tasks_completed')}/{len(tasks)}"
            )
        task_results = sorted(
            scheduler_result["results"], key=lambda item: str(item.get("task_id", ""))
        )
        total_games = sum(int(item.get("games_completed", 0)) for item in task_results)
        if total_games != 448:
            raise PPOError(f"短测完成局数 {total_games} != 448")
        for group, deals in SHORT_REMAINING_GROUP_SIZES:
            actual = sum(
                int(item.get("games_completed", 0))
                for item in task_results
                if item.get("group") == group
            )
            if actual != deals:
                raise PPOError(f"短测 {group} 组完成 {actual} != {deals}")
        collection_wall_seconds = time.perf_counter() - started
        guard.check(
            completed=448, total=448, label="collection-complete", counts=guard_counts()
        )
        # 当前块的完整快照 → PPO 特征缓存（重编码路径）。
        cache_binding = {
            "protocol": "ticket04-short-test-v1",
            "batch": "neural-short-1",
            "cohort": "remaining-448",
            "seed_sha256": seed_sha,
            "bc_weights_sha256": bc_model["sha256"],
            "bc_plus_weights_sha256": bc_plus_model["sha256"],
            "groups": [
                {"group": group, "games": deals}
                for group, deals in SHORT_REMAINING_GROUP_SIZES
            ],
            "short_test": True,
        }
        cache_started = time.perf_counter()
        cache_manifest = build_ppo_feature_cache(
            task_results,
            output_dir=short_dir / "cache",
            binding=cache_binding,
            code_commit=code.get("commit"),
            environment=environment,
        )
        cache_seconds = time.perf_counter() - cache_started
        storage.atomic_write_json(
            short_dir / "cache-manifest.json", cache_manifest
        )
        guard.check(
            completed=448, total=448, label="cache-built", counts=guard_counts()
        )
        model = load_model(bc_model["dir"])
        if str(model.weights_sha256()) != bc_model["sha256"]:
            raise PPOError("短测起始 BC 模型 weights_sha256 不符")
        from .model import AdamW

        optimizer = AdamW(
            model.parameters,
            lr=PPO_LR,
            weight_decay=PPO_WEIGHT_DECAY,
            betas=PPO_ADAMW_BETAS,
            eps=PPO_ADAMW_EPS,
            max_grad_norm=PPO_MAX_GRAD_NORM,
        )
        schedule_path = Path(bc_run_dir) / "bc-plus" / "schedule.json"
        try:
            schedule = json.loads(schedule_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise PPOError(f"读不到冻结辅助模仿批表：{schedule_path}：{error}") from error
        bc.validate_aux_schedule(schedule)
        aux_cache = bc.load_feature_cache(Path(bc_run_dir) / "cache" / "train", verify=True)
        if int(schedule["decision_count"]) != aux_cache.rows:
            raise PPOError(
                f"辅助批表 decision_count={schedule['decision_count']} != "
                f"BC 训练缓存 rows={aux_cache.rows}"
            )
        ppo_cache = load_ppo_feature_cache(short_dir / "cache", verify=True)
        if int(ppo_cache.rows) != sum(
            len(item.get("decisions") or ())
            for item in task_results
            if item.get("group") != "A"
        ):
            raise PPOError("PPO 特征缓存行数与短测学习决策数不一致")
        total_steps = PPO_EPOCHS_PER_BLOCK * (
            (ppo_cache.rows + PPO_BATCH_SIZE - 1) // PPO_BATCH_SIZE
        )
        aux_provider = make_aux_provider(
            schedule,
            aux_cache,
            block_index=0,
            total_steps=total_steps,
            probe_count=4,
        )
        update = train_ppo_on_cache(
            ppo_cache,
            model,
            optimizer,
            line="short-test",
            block_index=0,
            aux_provider=aux_provider,
        )
        guard.check(
            completed=448, total=448, label="ppo-update", counts=guard_counts()
        )
        checkpoint_binding = {
            "protocol": "ticket04-short-test-v1",
            "batch": "neural-short-1",
            "cohort": "remaining-448",
            "seed_sha256": seed_sha,
            "bc_weights_sha256": bc_model["sha256"],
            "bc_plus_weights_sha256": bc_plus_model["sha256"],
            "short_test": True,
            "ppo_update_batches": int(update["batches"]),
            "ppo_update_updates": int(update["updates"]),
        }
        checkpoint_started = time.perf_counter()
        checkpoint_manifest = save_ppo_checkpoint(
            short_dir / "checkpoint",
            model,
            optimizer,
            binding=checkpoint_binding,
            code_commit=code.get("commit"),
            environment=environment,
        )
        checkpoint_save_seconds = time.perf_counter() - checkpoint_started
        checkpoint_started = time.perf_counter()
        loaded = load_ppo_checkpoint(
            short_dir / "checkpoint", require_binding=checkpoint_binding
        )
        checkpoint_load_seconds = time.perf_counter() - checkpoint_started
        eval_forward = measure_eval_forward(ppo_cache, loaded["model"], batch_size=256)
        # 永久紧凑账本：只留学习决策；A 组是 v16 采集路径，不进 PPO 账本。
        decisions = [
            decision
            for item in task_results
            if item.get("group") != "A"
            for decision in (item.get("decisions") or ())
        ]
        if len(decisions) != cache_manifest["rows"]:
            raise PPOError("短测紧凑账本行数与特征缓存不一致")
        ledger_info = write_compact_ledger(
            short_dir / "ledger.jsonl.gz",
            decisions,
            binding={
                **cache_binding,
                "rows": len(decisions),
                "cache_manifest_sha256": storage.sha256_file(
                    short_dir / "cache" / "manifest.json"
                ),
            },
        )
        storage.atomic_write_json(
            short_dir / "ledger.json",
            {key: value for key, value in ledger_info.items() if key != "path"} | {
                "path": str(Path("ledger.jsonl.gz"))
            },
        )
        games_path = short_dir / "games.jsonl"
        with games_path.open("w", encoding="utf-8", newline="\n") as games_handle:
            for result in task_results:
                for row in result.get("game_rows") or ():
                    games_handle.write(
                        storage.canonical_json(
                            {"group": result.get("group"), **dict(row)}
                        )
                        + "\n"
                    )
                for _decision in result.get("decisions") or ():
                    # 紧凑账本已保存决策；这里不再重复写大字段。
                    pass
        game_rows = [
            {"group": result.get("group"), **dict(row)}
            for result in task_results
            for row in (result.get("game_rows") or ())
        ]
        group_summary: dict[str, Any] = {}
        for group, deals in SHORT_REMAINING_GROUP_SIZES:
            rows = [row for row in game_rows if row["group"] == group]
            metrics_rows = [row["metrics"] for row in rows]
            aggregate: dict[str, Any] = {}
            for row_metrics in metrics_rows:
                merge_metrics(aggregate, row_metrics)
            group_summary[group] = {
                "games": len(rows),
                "metrics": aggregate,
                "per_game_wall_seconds": (
                    sum(float(row["metrics"].get("wall_seconds", 0.0)) for row in rows)
                    / len(rows)
                    if rows
                    else None
                ),
                "per_game_learning_decisions": (
                    sum(
                        int(row["metrics"].get("learning_decisions", 0))
                        + int(row["metrics"].get("teacher_learning_decisions", 0))
                        for row in rows
                    )
                    / len(rows)
                    if rows
                    else None
                ),
                "outcomes": dict(
                    sorted(Counter(row["outcome"] for row in rows).items())
                ),
            }
        input_sha = storage.sha256_file(Path(bc_run_dir) / "reference" / "results.json")
        report = {
            "kind": "ppo_short_test",
            "schema_version": 1,
            "status": "complete",
            "run_name": run_name,
            "batch": "neural-short-1",
            "cohort": "remaining-448",
            "seed_sha256": seed_sha,
            "groups": group_summary,
            "total_games": total_games,
            "game_rows": len(game_rows),
            "workers_requested": workers,
            "workers_used": min(workers, len(tasks)),
            "shard_games": shard_games,
            "tasks": len(tasks),
            "collection_wall_seconds": round(collection_wall_seconds, 6),
            "worker_seconds": round(float(progress_state["worker_seconds"]), 6),
            "parent_peak_rss_mib": storage.peak_rss_mib(),
            "worker_peak_rss_mib": round(
                float(progress_state["peak_rss_worker_mib"]), 2
            ),
            "cache": {
                "rows": int(cache_manifest["rows"]),
                "candidates": int(cache_manifest["candidates"]),
                "build_seconds": round(cache_seconds, 6),
                "path": str(short_dir / "cache"),
                "manifest_copy": str(short_dir / "cache-manifest.json"),
                "manifest_sha256": storage.sha256_file(
                    short_dir / "cache" / "manifest.json"
                ),
            },
            "ppo_update": {
                **update,
                "aux_probe_batches": 4,
                "note": "短测只验证路径与成本；不是正式 1k 块 / 不是 4k 辅助 pass / 不用于选模",
            },
            "checkpoint": {
                "save_seconds": round(checkpoint_save_seconds, 6),
                "load_seconds": round(checkpoint_load_seconds, 6),
                "weights_sha256": checkpoint_manifest["weights_sha256"],
                "optimizer_step": checkpoint_manifest["optimizer_step"],
                "optimizer_sha256": checkpoint_manifest["optimizer_sha256"],
                "path": str(short_dir / "checkpoint"),
            },
            "eval_forward": eval_forward,
            "compact_ledger": ledger_info,
            "game_ledger": {
                "path": str(games_path),
                "count": len(game_rows),
                "sha256": storage.sha256_file(games_path),
            },
            "sources": {
                "bc_run_dir": str(Path(bc_run_dir)),
                "reference_sha256": input_sha,
                "guardrail": frozen["guardrail"],
                "models": frozen["models"],
                "same_face_policy": policy,
            },
            "code": code,
            "environment": environment,
            "storage": {
                "start": storage.filesystem_identity(run_dir),
                "end": storage.filesystem_identity(run_dir),
            },
            "execution": {
                "key": handle.execution_key,
                "attempt": handle.attempt,
                "prior_attempts": int(handle.attempt - 1),
                "authorized_rerun": bool(handle.record.get("authorized_rerun")),
                "rerun_reason": handle.record.get("rerun_reason"),
                "ledger_root": str(ledger.root),
            },
            "registry": registry_record,
            "started_utc": stage_started_iso,
            "finished_utc": None,
        }
        # 清理当前块完整快照与特征缓存；保留检查点 / 紧凑账本 / 报告。
        discarded = discard_block_artifacts(short_dir)
        report["discarded"] = discarded
        if ppo_cache is not None:
            ppo_cache.close()
        if aux_cache is not None:
            aux_cache.close()
        report["finished_utc"] = storage.now_iso()
        report["wall_seconds"] = round(time.perf_counter() - started, 6)
        report_path = short_dir / "report.json"
        storage.atomic_write_json(report_path, report)
        wall_seconds = time.perf_counter() - started
        guard.check(
            completed=448, total=448, label="complete", counts=guard_counts()
        )
        if registry_handle is not None and registry_record is not None:
            registry_handle.finish(
                run_name,
                status="completed",
                key=registry_record["run_key"],
                metadata={
                    "rows": int(cache_manifest["rows"]),
                    "updates": int(update["updates"]),
                    "report_path": str(report_path),
                    "report_sha256": storage.sha256_file(report_path),
                },
            )
        ledger.finish(
            handle,
            status="completed",
            wall_seconds=wall_seconds,
            worker_seconds=float(progress_state["worker_seconds"]),
            games_started=int(progress_state["games_started"]),
            games_completed=int(progress_state["games_completed"]),
            extra={
                "rows": int(cache_manifest["rows"]),
                "candidates": int(cache_manifest["candidates"]),
                "ppo_updates": int(update["updates"]),
                "groups": dict(SHORT_REMAINING_GROUP_SIZES),
                "report_path": str(report_path),
                "report_sha256": storage.sha256_file(report_path),
            },
        )
        return report
    except BaseException as error:
        if registry_handle is not None and registry_record is not None:
            try:
                registry_handle.finish(
                    run_name,
                    status="failed",
                    key=registry_record["run_key"],
                    error=f"{type(error).__name__}: {error}",
                )
            except Exception:
                pass
        if not handle.finished:
            try:
                ledger.finish(
                    handle,
                    status="failed",
                    wall_seconds=time.perf_counter() - started,
                    worker_seconds=float(progress_state["worker_seconds"]),
                    games_started=int(progress_state["games_started"]),
                    games_completed=int(progress_state["games_completed"]),
                    error=f"{type(error).__name__}: {error}",
                )
            except Exception:
                pass
        if not failure_written and short_dir.exists():
            try:
                failure_written = True
                storage.atomic_write_json(
                    short_dir / "failure.json",
                    failure_payload(
                        f"{type(error).__name__}: {error}",
                        scheduler_result,
                        wall_seconds=time.perf_counter() - started,
                    ),
                )
            except Exception:
                pass
        raise


# ---------------------------------------------------------------------------
# 正式两条线的块级训练（票 05 调用；票 04 只实现，不运行 24k）
# ---------------------------------------------------------------------------

PPO_LINE_BATCHES = {
    "ppo-1": "neural-ppo-1",
    "ppo-2": "neural-ppo-2",
}
PPO_SNAPSHOT_IDS = ("S1", "S2", "S3", "S4", "S5")
PPO_FORK_PREFIX_BLOCKS = 4
PPO_PREFLIGHT_BLOCK_LIMIT = PPO_FORK_PREFIX_BLOCKS + 1
PPO_FORK_SNAPSHOT_MODE = "off"
PPO_FORK_LINES = ("ppo-1-nosnap", "ppo-2-nosnap")
"""票 08 两条 no-snapshot 分支：显示 / 登记名与保留的旧 line RNG 标识。"""

# 票 08 §2/§5 冻结的旧 4k 资产与前缀链。分叉前必须逐项相符；这些值来自票 05 的旧 control，
# 不得由当前机器上的其他 checkpoint 顶替。
PPO_FORK_SPECS: dict[str, dict[str, Any]] = {
    "ppo-1-nosnap": {
        "source_line": "ppo-1",
        "batch": "neural-ppo-1",
        "default_run_name": "neural-ppo-1-nosnap",
        "line_rng_id": "ppo-1",
        "snapshot_mode": PPO_FORK_SNAPSHOT_MODE,
        "source_checkpoint_block": 3,
        "source_policy_version": "ppo-1-a0003-9fee0bc26e8b",
        "source_weights_sha256": (
            "9fee0bc26e8b09a7fd9f59a41832f4cb61ae226f01d1d66ee6638763afbb974b"
        ),
        "source_optimizer_sha256": (
            "10124a5c4234d27faf082962de307978142cc573a842d83254350a31f918edf7"
        ),
        "source_optimizer_step": 2_072,
        "source_prefix_block_digests": (
            "c43c1037917457f461f42142aa5d638558b45336dadb25be9244ee6bb3722e84",
            "acb8814dae4f7a076d1e2bda61783a095f51102741aa490c37fbdf3520a0221e",
            "e81beedb96d766098cc97108646e5e33ca7e03434d87c53e225a99b7c53c904f",
            "39fefaeb5d00996397f1f888cc24e527f0612aca0745f1c7d5c83dc0c059ccac",
        ),
        "source_dev_4k_mean_pp": 0.78125,
    },
    "ppo-2-nosnap": {
        "source_line": "ppo-2",
        "batch": "neural-ppo-2",
        "default_run_name": "neural-ppo-2-nosnap",
        "line_rng_id": "ppo-2",
        "snapshot_mode": PPO_FORK_SNAPSHOT_MODE,
        "source_checkpoint_block": 3,
        "source_policy_version": "ppo-2-a0003-d195390d0a7a",
        "source_weights_sha256": (
            "d195390d0a7a4697c197164e8acbad3f875a422a191914cb4a136f665f4bc501"
        ),
        "source_optimizer_sha256": (
            "8c68b9f75f9961f3d5f18b1c93e3773d22d5c4f803c2908f2bab89478e2b6fba"
        ),
        "source_optimizer_step": 2_040,
        "source_prefix_block_digests": (
            "e951de07564419a05e2a2d193cbeebd513f8110dadb421b5876f9932ae8180e9",
            "14cf6f2cdec8c5a448c96cdd965bd720c1935fab765252e7f3d6c8d1c960e6a6",
            "e3ae4bf0c3db54d2f49081dbc20e083a72b45fc21477684ef389b4ea5a1bd19b",
            "1fcb627633b4ac206d22e1da7f68997ee3b6e312ea2cd60e08c24b5d4508a335",
        ),
        "source_dev_4k_mean_pp": 0.5859375,
    },
}
PPO_PREFLIGHT_LINES: dict[str, str] = {
    "ppo-1": "ppo-1-preflight",
    "ppo-2": "ppo-2-preflight",
}
"""票 08b 对照等价预检线（旧 control → snapshot-on fork）；本轮只实现，不启动。"""
for _source_line, _preflight_line in PPO_PREFLIGHT_LINES.items():
    PPO_FORK_SPECS[_preflight_line] = {
        **PPO_FORK_SPECS[f"{_source_line}-nosnap"],
        "default_run_name": f"neural-{_preflight_line}",
        "snapshot_mode": "mixed",
        "block_limit": PPO_PREFLIGHT_BLOCK_LIMIT,
    }
del _source_line, _preflight_line
TICKET04_PPO_LINE_PLANNED_SECONDS = 18_000.0
TICKET04_PPO_LINE_CAP_SECONDS = 19_800.0


def ppo_line_spec(line: str) -> dict[str, Any]:
    """返回一条 PPO 线的冻结规格（旧 mixed 线或票 08 fork 分支）；未知线 fail-closed。"""
    line = str(line)
    if line in PPO_LINE_BATCHES:
        batch = PPO_LINE_BATCHES[line]
        return {
            "line": line,
            "batch": batch,
            "default_run_name": batch,
            "line_rng_id": line,
            "snapshot_mode": "mixed",
            "fork": False,
            "prefix_blocks": 0,
            "block_limit": PPO_BLOCKS_PER_LINE,
        }
    spec = PPO_FORK_SPECS.get(line)
    if spec is None:
        raise PPOError(f"未知 PPO 线：{line!r}")
    snapshot_mode = str(spec["snapshot_mode"])
    if snapshot_mode not in ("mixed", "off"):
        raise PPOError(f"fork 线路的 snapshot_mode 非法：{snapshot_mode!r}")
    return {
        "line": line,
        "batch": str(spec["batch"]),
        "default_run_name": str(spec["default_run_name"]),
        "line_rng_id": str(spec["line_rng_id"]),
        "snapshot_mode": snapshot_mode,
        "fork": True,
        "prefix_blocks": PPO_FORK_PREFIX_BLOCKS,
        "block_limit": int(spec.get("block_limit", PPO_BLOCKS_PER_LINE)),
    }


def line_block_limit(line: str) -> int:
    """一条线允许训练到的最大块数；预检线只允许 block 4 的单块。"""
    return int(ppo_line_spec(line)["block_limit"])


def line_rng_id(line: str) -> str:
    """该线用于 PPO epoch 顺序派生的 RNG 标识；fork 保留旧 line 标识。"""
    return str(ppo_line_spec(line)["line_rng_id"])


def line_snapshot_mode(line: str) -> str:
    return str(ppo_line_spec(line)["snapshot_mode"])


def line_start_block(line: str) -> int:
    """fork 从 4k 后开始；普通线从 block 0 开始。"""
    return int(ppo_line_spec(line)["prefix_blocks"])


def line_new_games(line: str, max_blocks: int = PPO_BLOCKS_PER_LINE) -> int:
    """该线在 ``max_blocks`` 前真正新跑的对局数；fork 前缀 4k 不计新局。"""
    if isinstance(max_blocks, bool) or not isinstance(max_blocks, int):
        raise PPOError(f"max_blocks 必须是整数：{max_blocks!r}")
    if not 1 <= max_blocks <= PPO_BLOCKS_PER_LINE:
        raise PPOError(f"max_blocks 必须是 1..24：{max_blocks!r}")
    start = line_start_block(line)
    return max(0, max_blocks - start) * PPO_BLOCK_GAMES


def line_registration_models(
    line: str,
    *,
    bc_weights_sha256: str,
    aux_schedule_sha256: str,
) -> dict[str, Any]:
    """登记身份里的模型 / 协议绑定；fork 额外绑定来源 4k 与前缀链，防止换绑重试。"""
    spec = ppo_line_spec(line)
    models: dict[str, Any] = {
        "line": str(line),
        "start_bc": str(bc_weights_sha256),
        "aux_schedule": str(aux_schedule_sha256),
    }
    if spec["fork"]:
        fork = PPO_FORK_SPECS[str(line)]
        models.update(
            {
                "fork_protocol": "ticket08-4k-fork-prefix-v1",
                "fork_source_line": str(fork["source_line"]),
                "fork_source_checkpoint_block": int(fork["source_checkpoint_block"]),
                "fork_source_weights_sha256": str(fork["source_weights_sha256"]),
                "fork_source_optimizer_sha256": str(fork["source_optimizer_sha256"]),
                "fork_source_optimizer_step": int(fork["source_optimizer_step"]),
                "fork_source_policy_version": str(fork["source_policy_version"]),
                "fork_prefix_blocks": PPO_FORK_PREFIX_BLOCKS,
                "fork_prefix_block_digests": list(fork["source_prefix_block_digests"]),
                "fork_line_rng_id": str(spec["line_rng_id"]),
                "fork_snapshot_mode": str(spec["snapshot_mode"]),
            }
        )
    return models


def training_environment_summary(line: str) -> dict[str, Any]:
    """训练线环境摘要的唯一构造函数；正式最终 / 直接入口按线路复算同一摘要。

    旧 mixed 线的环境字段保持票 04 原样；fork 分支额外冻结 RNG 标识、快照模式与来源，
    不改变旧线摘要，也不把分支名混入旧 line RNG。
    """
    spec = ppo_line_spec(line)
    if not spec["fork"]:
        return storage.environment_summary(
            {
                "mode": "ppo-train-line",
                "line": str(line),
                "same_face_policy": SAME_FACE_POLICY_SEMANTIC_V2,
            }
        )
    fork = PPO_FORK_SPECS[str(line)]
    return storage.environment_summary(
        {
            "mode": "ppo-fork-train-line",
            "line": str(line),
            "line_rng_id": str(spec["line_rng_id"]),
            "source_line": str(fork["source_line"]),
            "snapshot_mode": str(spec["snapshot_mode"]),
            "prefix_blocks": PPO_FORK_PREFIX_BLOCKS,
            "source_weights_sha256": str(fork["source_weights_sha256"]),
            "source_optimizer_sha256": str(fork["source_optimizer_sha256"]),
            "source_optimizer_step": int(fork["source_optimizer_step"]),
            "source_prefix_block_digests": list(fork["source_prefix_block_digests"]),
            "same_face_policy": SAME_FACE_POLICY_SEMANTIC_V2,
        }
    )


def line_seed_batch(line: str) -> Any:
    from .seeds import derive_neural_batch

    spec = ppo_line_spec(line)
    batch = derive_neural_batch(str(spec["batch"]))
    if len(batch.seeds) != PPO_GAMES_PER_LINE:
        raise PPOError(
            f"{batch.name} 种子数 {len(batch.seeds)} != {PPO_GAMES_PER_LINE}"
        )
    return batch


def line_available_snapshot_ids(
    block_index: int, *, line: str | None = None
) -> tuple[str, ...]:
    """第 block_index 个 1k 块开始前可参与对手混合的本线快照前缀。

    fork 的 snapshot-off 分支返回空：快照即使作为谱系保存，也不能被选入任何座位。
    ``line=None`` 保留旧调用口径（旧 mixed 线）。
    """
    if isinstance(block_index, bool) or not isinstance(block_index, int) or block_index < 0:
        raise PPOError(f"block_index 必须是非负整数：{block_index!r}")
    if block_index >= PPO_BLOCKS_PER_LINE:
        raise PPOError(f"block_index 超出 24k：{block_index!r}")
    if line is not None and line_snapshot_mode(line) == "off":
        return ()
    return PPO_SNAPSHOT_IDS[: min(len(PPO_SNAPSHOT_IDS), block_index // 4)]



def line_block_game_specs(
    line: str,
    block_index: int,
    *,
    batch: Any | None = None,
) -> list[dict[str, Any]]:
    """一个 1k 块的全部对局规格（学习座位 i % 3、对手混合由本局 seed 的专用流决定）。"""
    if isinstance(block_index, bool) or not isinstance(block_index, int) or not 0 <= block_index < PPO_BLOCKS_PER_LINE:
        raise PPOError(f"block_index 必须是 0..23：{block_index!r}")
    batch = batch if batch is not None else line_seed_batch(line)
    mode = line_snapshot_mode(line)
    available = line_available_snapshot_ids(block_index, line=line)
    start = block_index * PPO_BLOCK_GAMES
    specs: list[dict[str, Any]] = []
    for game_index in range(start, start + PPO_BLOCK_GAMES):
        seed = int(batch.seeds[game_index])
        learning_seat = game_index % 3
        assignment = opponent_assignment(
            seed,
            game_index,
            learning_seat,
            available,
            snapshot_mode=mode,
        )
        game: dict[str, Any] = {
            "seed": seed,
            "game_index": game_index,
            "learning_seat": learning_seat,
        }
        if assignment["replace"]:
            game["frozen_seat"] = int(assignment["seat"])
            game["frozen_snapshot"] = str(assignment["snapshot"])
        specs.append(game)
    return specs


def build_ppo_line_block_tasks(
    *,
    line: str,
    block_index: int,
    model_spec: Mapping[str, Any],
    policy_version: str,
    snapshot_specs: Mapping[str, Mapping[str, Any]],
    block_dir: str | os.PathLike[str],
    stop_file: str | os.PathLike[str],
    environment: Mapping[str, Any],
    code_commit: str | None,
    same_face_policy: str = SAME_FACE_POLICY_SEMANTIC_V2,
    shard_games: int = 25,
    batch: Any | None = None,
) -> list[dict[str, Any]]:
    """把本线一个 1k 块切成 worker 任务；快照池只含本线已冻结的 S1…S5。"""
    if isinstance(shard_games, bool) or not isinstance(shard_games, int) or shard_games < 1:
        raise PPOError(f"shard_games 必须是正整数：{shard_games!r}")
    available_ids = line_available_snapshot_ids(block_index, line=line)
    frozen_models: dict[str, dict[str, Any]] = {}
    for snapshot_id in available_ids:
        if snapshot_id not in snapshot_specs:
            raise PPOError(f"缺少本线快照 {snapshot_id} 的模型规格")
        frozen_models[snapshot_id] = dict(snapshot_specs[snapshot_id])
    specs = line_block_game_specs(line, block_index, batch=batch)
    used_ids = {
        str(game["frozen_snapshot"])
        for game in specs
        if game.get("frozen_snapshot") is not None
    }
    missing = sorted(used_ids - set(frozen_models))
    if missing:
        raise PPOError(f"对局引用了未冻结 / 非本线快照：{missing}")
    root = Path(block_dir)
    snapshot_root = root / "snapshots"
    snapshot_root.mkdir(parents=True, exist_ok=True)
    tasks: list[dict[str, Any]] = []
    for shard_index, chunk in enumerate(_chunks(specs, shard_games)):
        task = {
            "task_id": f"train/{block_index:04d}/{shard_index:05d}",
            "group": "train",
            "games": chunk,
            "model": {
                "dir": str(model_spec["dir"]),
                "sha256": str(model_spec["sha256"]),
            },
            "frozen_models": frozen_models,
            "teacher_ref": "ai-v16",
            "policy_version": policy_version,
            "code_commit": code_commit,
            "environment": dict(environment),
            "same_face_policy": same_face_policy,
            "snapshot_file": str(snapshot_root / f"train-{shard_index:05d}.jsonl"),
            "stop_file": str(stop_file),
            "write_snapshots": True,
            "work_units": len(chunk),
        }
        tasks.append(task)
    return tasks


def save_snapshot_model(
    model: Any,
    directory: str | os.PathLike[str],
    *,
    code_commit: str | None = None,
    environment: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """把当前权重冻结为本线快照（只存模型，不存优化器）。"""
    target = Path(directory)
    if target.exists():
        raise PPOError(f"快照模型目录已存在，拒绝覆盖：{target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix=".snapshot.tmp-", dir=target.parent))
    try:
        save_model(
            model,
            temp / "model",
            code_commit=code_commit,
            environment=environment,
        )
        os.replace(temp, target)
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    return {
        "dir": str(target / "model"),
        "sha256": str(model.weights_sha256()),
    }


def _line_manifest_path(run_dir: Path) -> Path:
    return run_dir / "line-manifest.json"


def _acquire_line_lock(run_dir: Path) -> int:
    """一条线同一时刻只允许一个训练 / 恢复进程（flock，进程退出自动释放）。"""
    lock_path = run_dir / "train.lock"
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
    except OSError as error:
        raise PPOError(f"无法打开线锁：{lock_path}：{error}") from error
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        os.close(fd)
        raise PPOError(
            f"同一线正在训练 / 恢复（锁被占用）：{lock_path}"
        ) from error
    return fd


def _release_line_lock(fd: int | None) -> None:
    if fd is None:
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        os.close(fd)
    except OSError:
        pass


def _new_ppo_optimizer(model: Any) -> Any:
    from .model import AdamW

    return AdamW(
        model.parameters,
        lr=PPO_LR,
        weight_decay=PPO_WEIGHT_DECAY,
        betas=PPO_ADAMW_BETAS,
        eps=PPO_ADAMW_EPS,
        max_grad_norm=PPO_MAX_GRAD_NORM,
    )


def _read_json_file(path: Path, label: str) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise PPOError(f"读不到 / 解析不了{label}：{path}：{error}") from error
    if not isinstance(payload, dict):
        raise PPOError(f"{label}必须是对象：{path}")
    return payload


def _read_json_file_with_sha256(path: Path, label: str) -> tuple[dict[str, Any], str]:
    """同一次读字节得到 manifest 对象与 sha256；避免读后被并发改动造成错绑。"""
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise PPOError(f"读不到{label}：{path}：{error}") from error
    try:
        payload = json.loads(raw.decode("utf-8"))
    except ValueError as error:
        raise PPOError(f"解析不了{label}：{path}：{error}") from error
    if not isinstance(payload, dict):
        raise PPOError(f"{label}必须是对象：{path}")
    return payload, storage.sha256_bytes(raw)


def _coerce_dev_metric(payload: Any) -> tuple[float, dict[str, Any]]:
    if isinstance(payload, Mapping):
        if "mean_pp" not in payload:
            raise PPOError("开发检查点回调必须返回含 mean_pp 的对象或数值")
        value = payload["mean_pp"]
        stored = dict(payload)
    else:
        value = payload
        stored = {"mean_pp": payload}
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise PPOError(f"开发检查点指标非法：{payload!r}")
    return float(value), stored


def _dev_result_entry(
    *,
    line: str,
    completed_blocks: int,
    batch_seeds_sha256: str,
    checkpoint_entry: Mapping[str, Any],
    payload: Any,
) -> tuple[float, dict[str, Any]]:
    """把检查点评测结果与权重 / line / batch 绑定后存入 manifest。"""
    metric, base = _coerce_dev_metric(payload)
    clean = {key: value for key, value in base.items() if key != "_binding"}
    content_sha = storage.sha256_text(storage.canonical_json(clean))
    binding = {
        "line": line,
        "completed_blocks": int(completed_blocks),
        "batch_seeds_sha256": str(batch_seeds_sha256),
        "checkpoint_weights_sha256": str(checkpoint_entry["weights_sha256"]),
        "optimizer_sha256": checkpoint_entry.get("optimizer_sha256"),
        "policy_version": str(checkpoint_entry["policy_version"]),
        "mean_pp": metric,
        "content_sha256": content_sha,
    }
    return metric, {**clean, "_binding": binding}


def _validate_dev_result_entry(
    manifest: Mapping[str, Any],
    *,
    line: str,
    completed_blocks: int,
    batch_seeds_sha256: str,
    entry: Any,
) -> float:
    """恢复时校验 dev_results 与 checkpoint / 权重 / 历史一致；不用信任摘要字符串。"""
    if not isinstance(entry, Mapping):
        raise PPOError(f"开发检查点 {completed_blocks} 结果不是对象")
    metric, _base = _coerce_dev_metric(entry)
    binding = entry.get("_binding")
    if not isinstance(binding, Mapping):
        raise PPOError(
            f"开发检查点 {completed_blocks} 结果缺权重绑定（需重新授权评测或停报）"
        )
    checkpoint_entry = manifest.get("checkpoints", {}).get(str(completed_blocks - 1))
    if not isinstance(checkpoint_entry, Mapping):
        raise PPOError(f"开发检查点 {completed_blocks} 缺 block checkpoint")
    checks = {
        "line": line,
        "completed_blocks": int(completed_blocks),
        "batch_seeds_sha256": str(batch_seeds_sha256),
        "checkpoint_weights_sha256": str(checkpoint_entry["weights_sha256"]),
        "optimizer_sha256": checkpoint_entry.get("optimizer_sha256"),
        "policy_version": str(checkpoint_entry["policy_version"]),
        "mean_pp": metric,
    }
    for key, expected in checks.items():
        if binding.get(key) != expected:
            raise PPOError(
                f"开发检查点 {completed_blocks} 绑定 {key} 不符："
                f"{binding.get(key)!r} != {expected!r}"
            )
    clean = {key: value for key, value in entry.items() if key != "_binding"}
    if binding.get("content_sha256") != storage.sha256_text(
        storage.canonical_json(clean)
    ):
        raise PPOError(f"开发检查点 {completed_blocks} 结果内容 sha 不符")
    return metric


def _fork_prefix_state_sha256(
    *,
    block_digests: Sequence[str],
    checkpoints: Mapping[str, Any],
    snapshots: Mapping[str, Any],
    dev_history: Sequence[Mapping[str, Any]],
    dev_metric: float,
    provenance: Mapping[str, Any],
) -> str:
    payload = {
        "protocol": "ticket08-4k-fork-prefix-v1",
        "block_digests": list(block_digests),
        "checkpoints": {
            str(key): value for key, value in sorted(checkpoints.items())
        },
        "snapshots": {
            str(key): value for key, value in sorted(snapshots.items())
        },
        "dev_history": [dict(item) for item in dev_history],
        "dev_metric_4k": float(dev_metric),
        "provenance": dict(provenance),
    }
    return storage.sha256_text(storage.canonical_json(payload))


def build_fork_prefix_plan(
    source_manifest: Mapping[str, Any],
    *,
    line: str,
    source_manifest_sha256: str,
    source_manifest_path: str | os.PathLike[str],
    source_run_dir: str | os.PathLike[str],
) -> dict[str, Any]:
    """从旧 line manifest 冻结 4k fork 前缀；纯 Python，不读 checkpoint 文件。

    只接受冻结规格里的旧线 / seed 批 / 4k 权重 + AdamW + step / 4 块前缀摘要 / 4k 开发
    行。返回可写入新 line manifest 的前缀副本与来源绑定；实际 checkpoint 文件与块账本
    由运行入口另行逐项核验。任何来源或前缀不符都 fail-closed。
    """
    spec = PPO_FORK_SPECS.get(str(line))
    if spec is None:
        raise PPOError(f"不是已登记的 fork 分支：{line!r}")
    source_line = str(spec["source_line"])
    if not isinstance(source_manifest, Mapping):
        raise PPOError("来源 line manifest 不是对象")
    if source_manifest.get("kind") != "ppo_line_manifest":
        raise PPOError("来源 manifest kind 不是 ppo_line_manifest")
    if source_manifest.get("fork"):
        raise PPOError("fork 来源只能是旧 mixed control，不能嵌套 fork")
    if source_manifest.get("line") != source_line:
        raise PPOError(
            f"来源 manifest 线路不符：{source_manifest.get('line')!r} != {source_line!r}"
        )
    batch = line_seed_batch(source_line)
    if source_manifest.get("batch") != spec["batch"]:
        raise PPOError("来源 manifest 的 seed 批不符")
    if source_manifest.get("batch_seeds_sha256") != batch.sha256:
        raise PPOError("来源 manifest 的 seed 批摘要不符")
    digests = list(source_manifest.get("block_digests") or [])
    expected_digests = tuple(str(item) for item in spec["source_prefix_block_digests"])
    if len(digests) < PPO_FORK_PREFIX_BLOCKS:
        raise PPOError("来源 manifest 缺 4k 前缀块摘要")
    prefix_digests = tuple(str(item) for item in digests[:PPO_FORK_PREFIX_BLOCKS])
    if prefix_digests != expected_digests:
        raise PPOError("来源 manifest 的 4k 前缀块摘要与冻结值不符")
    prefix_chain = registry.completed_blocks_digest(prefix_digests)
    checkpoints = source_manifest.get("checkpoints")
    if not isinstance(checkpoints, Mapping):
        raise PPOError("来源 manifest 缺 checkpoints")
    prefix_checkpoints: dict[str, Any] = {}
    for block_index in range(PPO_FORK_PREFIX_BLOCKS):
        entry = checkpoints.get(str(block_index))
        if not isinstance(entry, Mapping):
            raise PPOError(f"来源 manifest 缺 block {block_index} checkpoint")
        copied = json.loads(storage.canonical_json(entry))
        binding = copied.get("binding")
        if not isinstance(binding, Mapping):
            raise PPOError(f"来源 block {block_index} 缺 checkpoint 绑定")
        checks = {
            "weights_sha256": copied.get("weights_sha256"),
            "optimizer_sha256": copied.get("optimizer_sha256"),
            "policy_version": copied.get("policy_version"),
        }
        for field, expected in checks.items():
            if binding.get(field) != expected:
                raise PPOError(
                    f"来源 block {block_index} 的 {field} 与 checkpoint 绑定不符"
                )
        if binding.get("batch_seeds_sha256") != batch.sha256:
            raise PPOError(f"来源 block {block_index} 的 seed 批绑定不符")
        if binding.get("completed_blocks") != block_index + 1:
            raise PPOError(f"来源 block {block_index} 的 completed_blocks 不符")
        if binding.get("completed_blocks_digest") != registry.completed_blocks_digest(
            prefix_digests[: block_index + 1]
        ):
            raise PPOError(f"来源 block {block_index} 的前缀摘要链不符")
        if binding.get("block_boundary") is not True:
            raise PPOError(f"来源 block {block_index} 不在块边界")
        if (
            binding.get("line") not in (None, source_line)
            or copied.get("line") not in (None, source_line)
        ):
            raise PPOError(f"来源 block {block_index} 绑定到其他线")
        prefix_checkpoints[str(block_index)] = copied
    source_4k = prefix_checkpoints[str(spec["source_checkpoint_block"])]
    if source_4k.get("weights_sha256") != spec["source_weights_sha256"]:
        raise PPOError("来源 4k 权重 sha 与冻结值不符")
    if source_4k.get("optimizer_sha256") != spec["source_optimizer_sha256"]:
        raise PPOError("来源 4k AdamW sha 与冻结值不符")
    if source_4k.get("policy_version") != spec["source_policy_version"]:
        raise PPOError("来源 4k policy_version 与冻结值不符")

    dev_history = source_manifest.get("dev_history")
    if not isinstance(dev_history, list) or not dev_history:
        raise PPOError("来源 manifest 缺 4k 开发历史")
    first_history = dev_history[0]
    if not isinstance(first_history, Mapping) or first_history.get("checkpoint") != 4:
        raise PPOError("来源开发历史首项不是 4k")
    dev_entry = (source_manifest.get("dev_results") or {}).get("4")
    dev_metric = _validate_dev_result_entry(
        source_manifest,
        line=source_line,
        completed_blocks=4,
        batch_seeds_sha256=batch.sha256,
        entry=dev_entry,
    )
    expected_metric = float(spec["source_dev_4k_mean_pp"])
    if abs(dev_metric - expected_metric) > 1e-9:
        raise PPOError(
            f"来源 4k 开发结果 {dev_metric!r} != 冻结值 {expected_metric!r}"
        )
    if abs(float(first_history.get("mean_pp")) - dev_metric) > 1e-9:
        raise PPOError("来源 4k 开发历史与 dev_results 不一致")
    dev_clean = {
        key: value
        for key, value in dict(dev_entry).items()
        if key != "_binding"
    }

    snapshots = source_manifest.get("snapshots")
    if not isinstance(snapshots, Mapping):
        raise PPOError("来源 manifest 缺 snapshots")
    snapshot_s1 = snapshots.get("S1")
    if not isinstance(snapshot_s1, Mapping):
        raise PPOError("来源 manifest 缺 S1（4k 快照谱系）")
    if int(snapshot_s1.get("block_index", -1)) != 3:
        raise PPOError("来源 S1 不是 4k 边界快照")
    snapshot_copy = json.loads(storage.canonical_json(snapshot_s1))
    prefix_snapshots = {"S1": snapshot_copy}
    prefix_dev_history = [dict(first_history)]
    provenance = {
        "source_manifest_sha256": str(source_manifest_sha256),
        "source_manifest_path": str(source_manifest_path),
        "source_run_dir": str(source_run_dir),
        "source_code_commit": str(source_manifest.get("code_commit") or ""),
        "source_environment_sha256": str(
            source_manifest.get("environment_sha256") or ""
        ),
        "source_bc_weights_sha256": str(
            source_manifest.get("bc_weights_sha256") or ""
        ),
        "source_aux_schedule_sha256": str(
            source_manifest.get("aux_schedule_sha256") or ""
        ),
    }
    for field, value in provenance.items():
        if not value:
            raise PPOError(f"来源 manifest 缺可冻结的来源字段：{field}")
    prefix_state_sha = _fork_prefix_state_sha256(
        block_digests=prefix_digests,
        checkpoints=prefix_checkpoints,
        snapshots=prefix_snapshots,
        dev_history=prefix_dev_history,
        dev_metric=dev_metric,
        provenance=provenance,
    )
    fork_record = {
        "protocol": "ticket08-4k-fork-prefix-v1",
        "source_line": source_line,
        "source_batch": str(spec["batch"]),
        **provenance,
        "source_checkpoint_block": int(spec["source_checkpoint_block"]),
        "source_weights_sha256": str(spec["source_weights_sha256"]),
        "source_optimizer_sha256": str(spec["source_optimizer_sha256"]),
        "source_optimizer_step": int(spec["source_optimizer_step"]),
        "source_policy_version": str(spec["source_policy_version"]),
        "prefix_blocks": PPO_FORK_PREFIX_BLOCKS,
        "prefix_block_digests": list(prefix_digests),
        "prefix_completed_blocks_digest": prefix_chain,
        "prefix_state_sha256": prefix_state_sha,
        "line_rng_id": str(spec["line_rng_id"]),
        "snapshot_mode": str(spec["snapshot_mode"]),
        "source_snapshot_ids": ["S1"],
        "source_dev_4k_mean_pp": dev_metric,
    }
    return {
        "fork": fork_record,
        "block_digests": list(prefix_digests),
        "checkpoints": prefix_checkpoints,
        "snapshots": prefix_snapshots,
        "dev_history": prefix_dev_history,
        "dev_metric_4k": dev_metric,
        "dev_payload_4k": dev_clean,
    }


def _validate_fork_manifest_prefix(
    manifest: Mapping[str, Any], *, line: str
) -> dict[str, Any]:
    """恢复 / 最终资格 / 续跑复核 fork 前缀；只读 manifest，失败即停。"""
    spec = PPO_FORK_SPECS.get(str(line))
    if spec is None:
        raise PPOError(f"不是已登记的 fork 分支：{line!r}")
    if manifest.get("line") != line:
        raise PPOError("fork manifest 线路不符")
    if manifest.get("batch") != spec["batch"]:
        raise PPOError("fork manifest 的 seed 批不符")
    if manifest.get("line_rng_id") != spec["line_rng_id"]:
        raise PPOError("fork manifest 的 line RNG 标识不符")
    if manifest.get("snapshot_mode") != spec["snapshot_mode"]:
        raise PPOError("fork manifest 的 snapshot_mode 不符")
    fork = manifest.get("fork")
    if not isinstance(fork, Mapping):
        raise PPOError("fork manifest 缺来源前缀记录")
    checks = {
        "protocol": "ticket08-4k-fork-prefix-v1",
        "source_line": str(spec["source_line"]),
        "source_batch": str(spec["batch"]),
        "source_checkpoint_block": int(spec["source_checkpoint_block"]),
        "source_weights_sha256": str(spec["source_weights_sha256"]),
        "source_optimizer_sha256": str(spec["source_optimizer_sha256"]),
        "source_optimizer_step": int(spec["source_optimizer_step"]),
        "source_policy_version": str(spec["source_policy_version"]),
        "prefix_blocks": PPO_FORK_PREFIX_BLOCKS,
        "line_rng_id": str(spec["line_rng_id"]),
        "snapshot_mode": str(spec["snapshot_mode"]),
    }
    for field, expected in checks.items():
        if fork.get(field) != expected:
            raise PPOError(f"fork 来源绑定 {field} 不符：{fork.get(field)!r} != {expected!r}")
    provenance = {
        "source_manifest_sha256": fork.get("source_manifest_sha256"),
        "source_manifest_path": fork.get("source_manifest_path"),
        "source_run_dir": fork.get("source_run_dir"),
        "source_code_commit": fork.get("source_code_commit"),
        "source_environment_sha256": fork.get("source_environment_sha256"),
        "source_bc_weights_sha256": fork.get("source_bc_weights_sha256"),
        "source_aux_schedule_sha256": fork.get("source_aux_schedule_sha256"),
    }
    for field, value in provenance.items():
        if not isinstance(value, str) or not value:
            raise PPOError(f"fork 来源绑定缺 {field}")
    digests = list(manifest.get("block_digests") or [])
    if len(digests) < PPO_FORK_PREFIX_BLOCKS:
        raise PPOError("fork manifest 缺 4k 前缀摘要")
    prefix_digests = tuple(str(item) for item in digests[:PPO_FORK_PREFIX_BLOCKS])
    expected_digests = tuple(str(item) for item in spec["source_prefix_block_digests"])
    if prefix_digests != expected_digests:
        raise PPOError("fork manifest 的 4k 前缀摘要与冻结值不符")
    if list(fork.get("prefix_block_digests") or []) != list(prefix_digests):
        raise PPOError("fork manifest 的前缀摘要与来源绑定不符")
    if registry.completed_blocks_digest(prefix_digests) != fork.get(
        "prefix_completed_blocks_digest"
    ):
        raise PPOError("fork manifest 的前缀摘要链摘要不符")
    checkpoints = manifest.get("checkpoints")
    if not isinstance(checkpoints, Mapping):
        raise PPOError("fork manifest 缺 checkpoints")
    prefix_checkpoints: dict[str, Any] = {}
    for block_index in range(PPO_FORK_PREFIX_BLOCKS):
        entry = checkpoints.get(str(block_index))
        if not isinstance(entry, Mapping):
            raise PPOError(f"fork manifest 缺前缀 block {block_index} checkpoint")
        binding = entry.get("binding")
        if not isinstance(binding, Mapping):
            raise PPOError(f"fork manifest 前缀 block {block_index} 缺绑定")
        if binding.get("completed_blocks") != block_index + 1:
            raise PPOError(f"fork manifest 前缀 block {block_index} completed_blocks 不符")
        if binding.get("completed_blocks_digest") != registry.completed_blocks_digest(
            prefix_digests[: block_index + 1]
        ):
            raise PPOError(f"fork manifest 前缀 block {block_index} 摘要链不符")
        if binding.get("weights_sha256") != entry.get("weights_sha256"):
            raise PPOError(f"fork manifest 前缀 block {block_index} 权重绑定不符")
        if binding.get("optimizer_sha256") != entry.get("optimizer_sha256"):
            raise PPOError(f"fork manifest 前缀 block {block_index} 优化器绑定不符")
        if binding.get("policy_version") != entry.get("policy_version"):
            raise PPOError(f"fork manifest 前缀 block {block_index} 策略版本绑定不符")
        prefix_checkpoints[str(block_index)] = json.loads(
            storage.canonical_json(entry)
        )
    source_4k = prefix_checkpoints[str(spec["source_checkpoint_block"])]
    if source_4k.get("weights_sha256") != spec["source_weights_sha256"]:
        raise PPOError("fork manifest 的 4k 权重不是冻结值")
    if source_4k.get("optimizer_sha256") != spec["source_optimizer_sha256"]:
        raise PPOError("fork manifest 的 4k AdamW 不是冻结值")
    if source_4k.get("policy_version") != spec["source_policy_version"]:
        raise PPOError("fork manifest 的 4k policy_version 不是冻结值")
    snapshots = manifest.get("snapshots")
    if not isinstance(snapshots, Mapping) or not isinstance(snapshots.get("S1"), Mapping):
        raise PPOError("fork manifest 缺 S1 前缀快照")
    prefix_snapshots = {"S1": json.loads(storage.canonical_json(snapshots["S1"]))}
    history = manifest.get("dev_history")
    if not isinstance(history, list) or not history:
        raise PPOError("fork manifest 缺 4k 开发历史")
    first_history = history[0]
    if not isinstance(first_history, Mapping) or first_history.get("checkpoint") != 4:
        raise PPOError("fork manifest 开发历史首项不是 4k")
    metric = _validate_dev_result_entry(
        manifest,
        line=line,
        completed_blocks=4,
        batch_seeds_sha256=str(manifest.get("batch_seeds_sha256")),
        entry=(manifest.get("dev_results") or {}).get("4"),
    )
    if abs(metric - float(spec["source_dev_4k_mean_pp"])) > 1e-9:
        raise PPOError("fork manifest 的 4k 开发结果与冻结值不符")
    expected_state_sha = _fork_prefix_state_sha256(
        block_digests=prefix_digests,
        checkpoints=prefix_checkpoints,
        snapshots=prefix_snapshots,
        dev_history=[dict(first_history)],
        dev_metric=metric,
        provenance=provenance,
    )
    if fork.get("prefix_state_sha256") != expected_state_sha:
        raise PPOError("fork manifest 的前缀状态 sha 不符")
    return dict(fork)


def _fork_source_manifest_for_verification(
    source_manifest: Mapping[str, Any], prefix_plan: Mapping[str, Any]
) -> dict[str, Any]:
    """只保留前缀字段，供旧 artifact 逐块核验（不含 4k 之后的块 / 开发历史）。"""
    return {
        "kind": "ppo_line_manifest",
        "line": source_manifest.get("line"),
        "batch": source_manifest.get("batch"),
        "batch_seeds_sha256": source_manifest.get("batch_seeds_sha256"),
        "bc_weights_sha256": source_manifest.get("bc_weights_sha256"),
        "block_digests": list(prefix_plan["block_digests"]),
        "checkpoints": dict(prefix_plan["checkpoints"]),
        "snapshots": dict(prefix_plan["snapshots"]),
        "dev_history": list(prefix_plan["dev_history"]),
        "dev_results": {"4": source_manifest.get("dev_results", {}).get("4")},
    }


def _load_fork_source_state(
    *,
    line: str,
    source_run_dir: Path,
    source_manifest: Mapping[str, Any],
    prefix_plan: Mapping[str, Any],
) -> tuple[dict[str, Any], Any, Any]:
    """核验旧 4k 资产并加载 model + AdamW；返回前缀 manifest 片段。"""
    spec = PPO_FORK_SPECS[str(line)]
    source_line = str(spec["source_line"])
    batch = line_seed_batch(source_line)
    verification_manifest = _fork_source_manifest_for_verification(
        source_manifest, prefix_plan
    )
    _verify_line_completed_artifacts(
        verification_manifest,
        run_dir=source_run_dir,
        line=source_line,
        batch_name=str(source_manifest.get("batch")),
        batch_seeds_sha256=batch.sha256,
        completed_blocks=PPO_FORK_PREFIX_BLOCKS,
    )
    source_4k = prefix_plan["checkpoints"][str(spec["source_checkpoint_block"])]
    loaded = load_ppo_checkpoint(Path(str(source_4k["dir"])))
    model = loaded["model"]
    optimizer = loaded["optimizer"]
    checkpoint = loaded.get("checkpoint") or {}
    if str(model.weights_sha256()) != spec["source_weights_sha256"]:
        raise PPOError("来源 4k 模型权重与冻结值不符")
    if checkpoint.get("optimizer_sha256") != spec["source_optimizer_sha256"]:
        raise PPOError("来源 4k 优化器状态 sha 与冻结值不符")
    if optimizer_state_sha256(optimizer) != spec["source_optimizer_sha256"]:
        raise PPOError("来源 4k AdamW 状态摘要与冻结值不符")
    optimizer_manifest = loaded.get("optimizer_manifest") or {}
    if int(optimizer_manifest.get("step", -1)) != int(spec["source_optimizer_step"]):
        raise PPOError("来源 4k optimizer_step 与冻结值不符")
    if int(optimizer.state.step) != int(spec["source_optimizer_step"]):
        raise PPOError("来源 4k 优化器步数与冻结值不符")
    if str(source_4k.get("policy_version")) != spec["source_policy_version"]:
        raise PPOError("来源 4k policy_version 与冻结值不符")
    return prefix_plan, model, optimizer


def _write_game_ledger(
    path: str | os.PathLike[str], rows: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise PPOError(f"逐局账本已存在，拒绝覆盖：{target}")
    text = "".join(storage.canonical_json(dict(row)) + "\n" for row in rows)
    storage.atomic_write_text(target, text)
    return {
        "schema_version": 1,
        "kind": "ppo_block_game_ledger",
        "path": str(target),
        "count": len(rows),
        "bytes": target.stat().st_size,
        "sha256": storage.sha256_file(target),
    }


def _validate_block_game_results(
    *,
    task_results: Sequence[Mapping[str, Any]],
    tasks: Sequence[Mapping[str, Any]],
    block_index: int,
    line: str,
    batch: Any,
    training_line: str | None = None,
) -> dict[str, Any]:
    """按派发任务逐局核验；返回统一逐局账本行与 B/C 分派。

    若结果完全没有 game_rows 且决策没有 game_index（旧合成夹具）则退回总数校验；
    一旦出现任一种明细字段，就严格要求任务 / 种子 / 座位 / 快照 / 决策数 / 终局齐全。
    """
    if training_line is not None and (not isinstance(training_line, str) or not training_line):
        raise PPOError("training_line 必须是非空字符串")
    artifact_line = str(training_line if training_line is not None else line)
    task_by_id = {str(task["task_id"]): task for task in tasks}
    results_by_id: dict[str, Mapping[str, Any]] = {}
    for result in task_results:
        task_id = str(result.get("task_id"))
        if task_id in results_by_id:
            raise PPOError(f"块 {block_index} 出现重复 task_id：{task_id!r}")
        if task_id not in task_by_id:
            raise PPOError(f"块 {block_index} 出现计划外 task_id：{task_id!r}")
        results_by_id[task_id] = result
    if set(results_by_id) != set(task_by_id):
        missing = sorted(set(task_by_id) - set(results_by_id))
        raise PPOError(f"块 {block_index} 任务结果缺失：{missing[:5]}")
    strict = any("game_rows" in result for result in task_results) or any(
        "game_index" in decision
        for result in task_results
        for decision in (result.get("decisions") or ())
    )
    if not strict:
        completed = sum(int(result.get("games_completed", 0)) for result in task_results)
        started = sum(int(result.get("games_started", 0)) for result in task_results)
        if started != PPO_BLOCK_GAMES or completed != PPO_BLOCK_GAMES:
            raise PPOError(
                f"块 {block_index} 旧路径完成局数 {completed}/{started} != {PPO_BLOCK_GAMES}"
            )
        return {
            "strict": False,
            "game_rows": [],
            "group_counts": {},
            "decision_count": sum(
                len(result.get("decisions") or ()) for result in task_results
            ),
        }
    canonical_specs = line_block_game_specs(line, block_index, batch=batch)
    canonical_by_index = {
        int(game["game_index"]): game for game in canonical_specs
    }
    if len(canonical_by_index) != PPO_BLOCK_GAMES:
        raise PPOError(f"块 {block_index} 计划局数不是 {PPO_BLOCK_GAMES}")
    task_games: list[Mapping[str, Any]] = [
        game for task in tasks for game in (task.get("games") or ())
    ]
    if len(task_games) != PPO_BLOCK_GAMES:
        raise PPOError(f"块 {block_index} 任务计划局数不是 {PPO_BLOCK_GAMES}")
    expected_game_indices = {int(game["game_index"]) for game in task_games}
    if len(expected_game_indices) != PPO_BLOCK_GAMES:
        raise PPOError(f"块 {block_index} 任务计划含重复 game_index")
    for game in task_games:
        expected = canonical_by_index.get(int(game["game_index"]))
        if expected is None:
            raise PPOError(f"块 {block_index} 任务计划含计划外局：{game!r}")
        for field in (
            "seed",
            "game_index",
            "learning_seat",
            "frozen_seat",
            "frozen_snapshot",
        ):
            if game.get(field) != expected.get(field):
                raise PPOError(
                    f"块 {block_index} 任务计划 {field} 不符：{game.get(field)!r} != "
                    f"{expected.get(field)!r}"
                )
    ledger_rows: list[dict[str, Any]] = []
    expected_keys: set[tuple[int, int]] = set()
    for task in tasks:
        task_id = str(task["task_id"])
        result = results_by_id[task_id]
        if result.get("status") != "complete":
            raise PPOError(f"块 {block_index} 任务 {task_id} 状态不是完成")
        if result.get("group") not in (None, "train"):
            raise PPOError(f"块 {block_index} 任务 {task_id} group 非法")
        expected_games = list(task.get("games") or ())
        supplied_rows = result.get("game_rows")
        if not isinstance(supplied_rows, list):
            raise PPOError(f"块 {block_index} 任务 {task_id} 结果缺 game_rows")
        if len(supplied_rows) != len(expected_games):
            raise PPOError(
                f"块 {block_index} 任务 {task_id} 逐局行数 {len(supplied_rows)} != "
                f"{len(expected_games)}"
            )
        if int(result.get("games_started", -1)) != len(expected_games) or int(
            result.get("games_completed", -1)
        ) != len(expected_games):
            raise PPOError(f"块 {block_index} 任务 {task_id} games_started/completed 不符")
        rows_by_key: dict[tuple[int, int], Mapping[str, Any]] = {}
        for row in supplied_rows:
            try:
                key = (int(row["seed"]), int(row["game_index"]))
            except (KeyError, TypeError, ValueError) as error:
                raise PPOError(
                    f"块 {block_index} 任务 {task_id} 逐局行缺 seed / game_index"
                ) from error
            if key in rows_by_key:
                raise PPOError(f"块 {block_index} 任务 {task_id} 逐局行重复：{key}")
            rows_by_key[key] = row
        expected_pairs = {
            (int(game["seed"]), int(game["game_index"])) for game in expected_games
        }
        if set(rows_by_key) != expected_pairs:
            raise PPOError(
                f"块 {block_index} 任务 {task_id} 逐局行与派发计划不一致"
            )
        decisions_by_game: dict[int, list[Mapping[str, Any]]] = defaultdict(list)
        for decision in result.get("decisions") or ():
            if "game_index" not in decision:
                raise PPOError(f"块 {block_index} 任务 {task_id} 决策缺 game_index")
            decisions_by_game[int(decision["game_index"])].append(decision)
        for game in expected_games:
            game_index = int(game["game_index"])
            seed = int(game["seed"])
            learning_seat = int(game["learning_seat"])
            row = rows_by_key[(seed, game_index)]
            frozen_seat = game.get("frozen_seat")
            frozen_snapshot = game.get("frozen_snapshot")
            if row.get("learning_seat") != learning_seat:
                raise PPOError(f"块 {block_index} 局 {game_index} learning_seat 不符")
            if row.get("frozen_seat") != frozen_seat:
                raise PPOError(f"块 {block_index} 局 {game_index} frozen_seat 不符")
            if row.get("frozen_snapshot") != frozen_snapshot:
                raise PPOError(f"块 {block_index} 局 {game_index} frozen_snapshot 不符")
            if row.get("teacher_only") is not False:
                raise PPOError(f"块 {block_index} 局 {game_index} 不应是 teacher_only")
            if row.get("policy_version") != task.get("policy_version"):
                raise PPOError(f"块 {block_index} 局 {game_index} policy_version 不符")
            if row.get("policy_weights_sha256") != (task.get("model") or {}).get("sha256"):
                raise PPOError(f"块 {block_index} 局 {game_index} 学习模型绑定不符")
            group = "B"
            if frozen_snapshot is not None:
                group = "C"
                snapshot_spec = (task.get("frozen_models") or {}).get(str(frozen_snapshot))
                if not isinstance(snapshot_spec, Mapping):
                    raise PPOError(
                        f"块 {block_index} 局 {game_index} 冻结快照未派发：{frozen_snapshot!r}"
                    )
                if row.get("frozen_policy_version") != snapshot_spec.get("policy_version"):
                    raise PPOError(f"块 {block_index} 局 {game_index} 快照版本不符")
                if row.get("frozen_weights_sha256") != snapshot_spec.get("sha256"):
                    raise PPOError(f"块 {block_index} 局 {game_index} 快照权重不符")
            elif (
                row.get("frozen_policy_version") is not None
                or row.get("frozen_weights_sha256") is not None
            ):
                raise PPOError(f"块 {block_index} 局 {game_index} B 组不应冻结快照")
            decisions = decisions_by_game.get(game_index, [])
            metrics = row.get("metrics")
            if not isinstance(metrics, Mapping):
                raise PPOError(f"块 {block_index} 局 {game_index} 缺 metrics")
            learning_decisions = metrics.get("learning_decisions")
            if (
                isinstance(learning_decisions, bool)
                or not isinstance(learning_decisions, int)
                or learning_decisions < 0
            ):
                raise PPOError(f"块 {block_index} 局 {game_index} learning_decisions 非法")
            frozen_decisions = metrics.get("frozen_decisions", 0)
            if (
                isinstance(frozen_decisions, bool)
                or not isinstance(frozen_decisions, int)
                or frozen_decisions < 0
            ):
                raise PPOError(f"块 {block_index} 局 {game_index} frozen_decisions 非法")
            if group == "B" and frozen_decisions != 0:
                raise PPOError(f"块 {block_index} 局 {game_index} B 组不应有冻结决策")
            if len(decisions) != learning_decisions:
                raise PPOError(
                    f"块 {block_index} 局 {game_index} 决策数 {len(decisions)} != "
                    f"{learning_decisions}"
                )
            for decision in decisions:
                if int(decision.get("game_seed", -1)) != seed:
                    raise PPOError(f"块 {block_index} 局 {game_index} 决策 seed 不符")
                if int(decision.get("learning_seat", -1)) != learning_seat:
                    raise PPOError(f"块 {block_index} 局 {game_index} 决策座位不符")
                if int(decision.get("actor", -1)) != learning_seat:
                    raise PPOError(f"块 {block_index} 局 {game_index} 决策 actor 不符")
                if decision.get("policy_version") != task.get("policy_version"):
                    raise PPOError(f"块 {block_index} 局 {game_index} 决策 policy_version 不符")
                if decision.get("policy_weights_sha256") != (task.get("model") or {}).get(
                    "sha256"
                ):
                    raise PPOError(f"块 {block_index} 局 {game_index} 决策权重不符")
            stats.outcome_indicator(str(row.get("outcome")))
            ledger_rows.append(
                {
                    "schema_version": 1,
                    "line": artifact_line,
                    "block_index": int(block_index),
                    "task_id": task_id,
                    "game_index": game_index,
                    "seed": seed,
                    "learning_seat": learning_seat,
                    "frozen_seat": frozen_seat,
                    "frozen_snapshot": frozen_snapshot,
                    "frozen_policy_version": row.get("frozen_policy_version"),
                    "frozen_weights_sha256": row.get("frozen_weights_sha256"),
                    "group": group,
                    "outcome": str(row.get("outcome")),
                    "policy_version": row.get("policy_version"),
                    "policy_weights_sha256": row.get("policy_weights_sha256"),
                    "learning_decisions": learning_decisions,
                    "frozen_decisions": int(metrics.get("frozen_decisions", 0)),
                    "metrics": dict(metrics),
                    "queries_by_kind": dict(row.get("queries_by_kind") or {}),
                }
            )
            expected_keys.add((seed, game_index))
    if len(expected_keys) != PPO_BLOCK_GAMES or len(ledger_rows) != PPO_BLOCK_GAMES:
        raise PPOError(
            f"块 {block_index} 逐局账本行数 {len(ledger_rows)} / "
            f"唯一局数 {len(expected_keys)} != {PPO_BLOCK_GAMES}"
        )
    counts = Counter(str(row["group"]) for row in ledger_rows)
    return {
        "strict": True,
        "game_rows": ledger_rows,
        "group_counts": dict(sorted(counts.items())),
        "decision_count": sum(
            len(result.get("decisions") or ()) for result in task_results
        ),
    }


def _block_digest_payload(
    *,
    line: str,
    batch_name: str,
    batch_seeds_sha256: str,
    block_index: int,
    behavior_policy_version: str,
    policy_version: str,
    weights_before: str,
    weights_after: str,
    cache_manifest_sha256: str,
    cache_manifest_copy_sha256: str,
    game_ledger_sha256: str,
    group_counts: Mapping[str, Any],
    update: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "line": line,
        "batch": batch_name,
        "batch_seeds_sha256": batch_seeds_sha256,
        "block_index": int(block_index),
        "games": PPO_BLOCK_GAMES,
        "behavior_policy_version": behavior_policy_version,
        "policy_version": policy_version,
        "weights_before": weights_before,
        "weights_after": weights_after,
        "cache_manifest_sha256": cache_manifest_sha256,
        "cache_manifest_copy_sha256": cache_manifest_copy_sha256,
        "game_ledger_sha256": game_ledger_sha256,
        "group_counts": dict(group_counts),
        "update": dict(update),
    }


def _verify_line_completed_artifacts(
    manifest: Mapping[str, Any],
    *,
    run_dir: Path,
    line: str,
    batch_name: str,
    batch_seeds_sha256: str,
    completed_blocks: int,
    start_block: int = 0,
    training_line: str | None = None,
) -> None:
    """复核块 checkpoint / 块报告 / 摘要 / 逐局账本 / 紧凑账本 / 快照。

    fork 前缀（block < 4）由 :func:`_validate_fork_manifest_prefix` 与来源登记负责；这里
    默认仍从 0 开始，调用方对 fork 显式传 ``start_block=4``，不重复读旧 control 的块。
    ``training_line`` 是训练 / RNG 谱系标识（fork 保留旧 line）；块报告与逐局账本用它，
    派发计划（快照模式 / 座位）仍按分支 ``line``。
    """
    if isinstance(start_block, bool) or not isinstance(start_block, int) or start_block < 0:
        raise PPOError(f"start_block 必须是非负整数：{start_block!r}")
    if training_line is not None and (not isinstance(training_line, str) or not training_line):
        raise PPOError("training_line 必须是非空字符串")
    artifact_line = str(training_line if training_line is not None else line)
    block_digests = list(manifest.get("block_digests", []))
    if len(block_digests) != completed_blocks:
        raise PPOError(
            f"已完成块摘要数 {len(block_digests)} != {completed_blocks}"
        )
    batch = line_seed_batch(line)
    if batch.sha256 != batch_seeds_sha256:
        raise PPOError("线路种子批摘要与当前种子不符")
    checkpoints = manifest.get("checkpoints", {})
    for block_index in range(start_block, completed_blocks):
        entry = checkpoints.get(str(block_index))
        if not isinstance(entry, Mapping):
            raise PPOError(f"缺 block {block_index} checkpoint 条目")
        checkpoint_dir = Path(str(entry.get("dir")))
        loaded = load_ppo_checkpoint(checkpoint_dir)
        checkpoint = loaded.get("checkpoint")
        if not isinstance(checkpoint, Mapping):
            raise PPOError(f"block {block_index} checkpoint 不是对象")
        for field, expected in (
            ("weights_sha256", entry.get("weights_sha256")),
            ("optimizer_sha256", entry.get("optimizer_sha256")),
        ):
            actual = checkpoint.get(field)
            if actual is not None and actual != expected:
                raise PPOError(f"block {block_index} checkpoint {field} 不符")
        if dict(checkpoint.get("binding") or {}) != dict(entry.get("binding") or {}):
            raise PPOError(f"block {block_index} checkpoint 绑定与清单不符")
        binding = checkpoint.get("binding") or {}
        if binding.get("completed_blocks") != block_index + 1:
            raise PPOError(f"block {block_index} checkpoint completed_blocks 不符")
        if binding.get("completed_blocks_digest") != registry.completed_blocks_digest(
            block_digests[: block_index + 1]
        ):
            raise PPOError(f"block {block_index} checkpoint 块摘要链不符")
        if binding.get("batch_seeds_sha256") != batch_seeds_sha256:
            raise PPOError(f"block {block_index} checkpoint 种子批不符")
        if binding.get("policy_version") != entry.get("policy_version"):
            raise PPOError(f"block {block_index} checkpoint policy_version 不符")
        if binding.get("weights_sha256") != entry.get("weights_sha256"):
            raise PPOError(f"block {block_index} checkpoint 权重绑定不符")
        if binding.get("optimizer_sha256") != entry.get("optimizer_sha256"):
            raise PPOError(f"block {block_index} checkpoint 优化器绑定不符")
        block_dir = entry.get("block_dir")
        if not isinstance(block_dir, str) or not Path(block_dir).is_dir():
            raise PPOError(f"block {block_index} 缺 block_dir")
        report_path = Path(block_dir) / "block-report.json"
        try:
            block_report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise PPOError(
                f"block {block_index} 读不到 block-report.json：{report_path}：{error}"
            ) from error
        if not isinstance(block_report, dict):
            raise PPOError(f"block {block_index} block-report 不是对象")
        if (
            block_report.get("line") != artifact_line
            or block_report.get("block_index") != block_index
            or block_report.get("completed_blocks") != block_index + 1
        ):
            raise PPOError(f"block {block_index} block-report 的 line / index 不符")
        if block_report.get("weights_after") != entry.get("weights_sha256"):
            raise PPOError(f"block {block_index} block-report 权重不符")
        if block_report.get("policy_version") != entry.get("policy_version"):
            raise PPOError(f"block {block_index} block-report policy_version 不符")
        if block_report.get("block_digest_sha256") != block_digests[block_index]:
            raise PPOError(f"block {block_index} block-report 摘要与清单不符")
        expected_digest = storage.sha256_text(
            storage.canonical_json(
                _block_digest_payload(
                    line=artifact_line,
                    batch_name=batch_name,
                    batch_seeds_sha256=batch_seeds_sha256,
                    block_index=block_index,
                    behavior_policy_version=str(block_report.get("behavior_policy_version")),
                    policy_version=str(block_report.get("policy_version")),
                    weights_before=str(block_report.get("weights_before")),
                    weights_after=str(block_report.get("weights_after")),
                    cache_manifest_sha256=str(block_report.get("cache_manifest_sha256")),
                    cache_manifest_copy_sha256=str(
                        block_report.get("cache_manifest_copy_sha256")
                    ),
                    game_ledger_sha256=str(block_report.get("game_ledger_sha256")),
                    group_counts=block_report.get("game_groups") or {},
                    update=block_report.get("update") or {},
                )
            )
        )
        if expected_digest != block_digests[block_index]:
            raise PPOError(f"block {block_index} block-report 重算摘要不符")
        copy_path = Path(block_dir) / "cache-manifest.json"
        if not copy_path.is_file():
            raise PPOError(f"block {block_index} 缺 cache-manifest.json 副本")
        if storage.sha256_file(copy_path) != block_report.get("cache_manifest_copy_sha256"):
            raise PPOError(f"block {block_index} cache-manifest 副本 sha 不符")
        if entry.get("block_report_sha256") not in (None, storage.sha256_file(report_path)):
            raise PPOError(f"block {block_index} block-report sha 不符")
        compact = block_report.get("compact_ledger")
        if not isinstance(compact, Mapping):
            raise PPOError(f"block {block_index} block-report 缺 compact_ledger")
        ledger_path = Path(str(compact.get("path")))
        if not ledger_path.is_file():
            raise PPOError(f"block {block_index} 紧凑账本缺失：{ledger_path}")
        if storage.sha256_file(ledger_path) != compact.get("sha256"):
            raise PPOError(f"block {block_index} 紧凑账本 sha 不符")
        if block_report.get("game_validation_strict") is not True:
            raise PPOError(f"block {block_index} 缺逐局严格校验 / B/C 分派")
        game_ledger = block_report.get("game_ledger")
        if not isinstance(game_ledger, Mapping):
            raise PPOError(f"block {block_index} block-report 缺逐局账本")
        game_path = Path(str(game_ledger.get("path")))
        if not game_path.is_file():
            raise PPOError(f"block {block_index} 逐局账本缺失：{game_path}")
        if storage.sha256_file(game_path) != game_ledger.get("sha256"):
            raise PPOError(f"block {block_index} 逐局账本 sha 不符")
        if game_ledger.get("sha256") != block_report.get("game_ledger_sha256"):
            raise PPOError(f"block {block_index} 逐局账本摘要与报告不符")
        if int(game_ledger.get("count", -1)) != PPO_BLOCK_GAMES:
            raise PPOError(f"block {block_index} 逐局账本行数不符")
        try:
            game_rows = [
                json.loads(text)
                for text in game_path.read_text(encoding="utf-8").splitlines()
                if text.strip()
            ]
        except (OSError, ValueError) as error:
            raise PPOError(f"block {block_index} 逐局账本读不回：{error}") from error
        if len(game_rows) != PPO_BLOCK_GAMES:
            raise PPOError(f"block {block_index} 逐局账本实际行数不符")
        rows_by_game: dict[int, Mapping[str, Any]] = {}
        for game_row in game_rows:
            if not isinstance(game_row, Mapping):
                raise PPOError(f"block {block_index} 逐局账本行不是对象")
            if (
                game_row.get("line") != artifact_line
                or game_row.get("block_index") != block_index
            ):
                raise PPOError(f"block {block_index} 逐局账本 line / block 不符")
            game_index = int(game_row.get("game_index"))
            if game_index in rows_by_game:
                raise PPOError(f"block {block_index} 逐局账本重复局 {game_index}")
            rows_by_game[game_index] = game_row
        expected_specs = line_block_game_specs(line, block_index, batch=batch)
        expected_indices = {int(spec["game_index"]) for spec in expected_specs}
        if set(rows_by_game) != expected_indices:
            raise PPOError(f"block {block_index} 逐局账本的局号与派发计划不符")
        behavior_sha = (
            str(manifest.get("bc_weights_sha256"))
            if block_index == 0
            else str(
                manifest["checkpoints"][str(block_index - 1)]["weights_sha256"]
            )
        )
        behavior_policy_version = f"{artifact_line}-b{block_index:04d}-{behavior_sha[:12]}"
        group_counts: Counter[str] = Counter()
        total_learning_decisions = 0
        for spec in expected_specs:
            game_index = int(spec["game_index"])
            game_row = rows_by_game[game_index]
            for field in ("seed", "learning_seat", "frozen_seat", "frozen_snapshot"):
                if game_row.get(field) != spec.get(field):
                    raise PPOError(
                        f"block {block_index} 局 {game_index} 逐局账本 {field} 与计划不符"
                    )
            if game_row.get("policy_version") != behavior_policy_version:
                raise PPOError(f"block {block_index} 局 {game_index} 学习策略版本不符")
            if game_row.get("policy_weights_sha256") != behavior_sha:
                raise PPOError(f"block {block_index} 局 {game_index} 学习策略权重不符")
            group = "C" if spec.get("frozen_snapshot") is not None else "B"
            if game_row.get("group") != group:
                raise PPOError(f"block {block_index} 局 {game_index} B/C 分组不符")
            if group == "C":
                snapshot_id = str(spec["frozen_snapshot"])
                snapshot = (manifest.get("snapshots") or {}).get(snapshot_id)
                if not isinstance(snapshot, Mapping):
                    raise PPOError(f"block {block_index} 局 {game_index} 缺本线快照记录")
                if game_row.get("frozen_policy_version") != snapshot.get("policy_version"):
                    raise PPOError(f"block {block_index} 局 {game_index} 冻结快照版本不符")
                if game_row.get("frozen_weights_sha256") != snapshot.get("sha256"):
                    raise PPOError(f"block {block_index} 局 {game_index} 冻结快照权重不符")
            elif (
                game_row.get("frozen_policy_version") is not None
                or game_row.get("frozen_weights_sha256") is not None
            ):
                raise PPOError(f"block {block_index} 局 {game_index} B 组不应绑定快照")
            learning_decisions = game_row.get("learning_decisions")
            if (
                isinstance(learning_decisions, bool)
                or not isinstance(learning_decisions, int)
                or learning_decisions < 0
            ):
                raise PPOError(f"block {block_index} 局 {game_index} 决策数非法")
            frozen_decisions = game_row.get("frozen_decisions")
            if (
                isinstance(frozen_decisions, bool)
                or not isinstance(frozen_decisions, int)
                or frozen_decisions < 0
            ):
                raise PPOError(f"block {block_index} 局 {game_index} 冻结决策数非法")
            if group == "B" and frozen_decisions != 0:
                raise PPOError(f"block {block_index} 局 {game_index} B 组不应有冻结决策")
            stats.outcome_indicator(str(game_row.get("outcome")))
            group_counts[group] += 1
            total_learning_decisions += learning_decisions
        if dict(sorted(group_counts.items())) != dict(
            block_report.get("game_groups") or {}
        ):
            raise PPOError(f"block {block_index} B/C 分派计数与报告不符")
        if total_learning_decisions != compact.get("count"):
            raise PPOError(f"block {block_index} 逐局决策合计与紧凑账本不符")
    for snapshot_id, snapshot in (manifest.get("snapshots") or {}).items():
        if not isinstance(snapshot, Mapping):
            raise PPOError(f"快照 {snapshot_id} 记录不是对象")
        snapshot_dir = Path(str(snapshot.get("dir")))
        try:
            snapshot_manifest = json.loads(
                (snapshot_dir / "manifest.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError) as error:
            raise PPOError(
                f"读不到快照 {snapshot_id} 模型 manifest：{snapshot_dir}：{error}"
            ) from error
        if snapshot_manifest.get("weights_sha256") != snapshot.get("sha256"):
            raise PPOError(f"快照 {snapshot_id} 权重 sha 不符")
    if manifest.get("best_checkpoint") is not None:
        history = list(manifest.get("dev_history") or [])
        if history:
            values = [float(item["mean_pp"]) for item in history]
            best_position = stats.select_best_checkpoint(values)
            expected_best = int(history[best_position]["checkpoint"])
            if int(manifest["best_checkpoint"]) != expected_best:
                raise PPOError("line manifest 的 best_checkpoint 与开发历史最佳不符")


def _validate_line_final_eligibility(
    manifest: Mapping[str, Any], *, line: str, batch_seeds_sha256: str
) -> dict[str, Any]:
    """正式最终入口资格：跑满 24 块或按冻结规则确实早停；逐项核对开发历史与权重绑定。"""
    if manifest.get("block_in_progress") is not None:
        raise PPOError("线路仍有未结束的块，不能进入最终评测")
    if manifest.get("pending_dev_checkpoint") is not None:
        raise PPOError("线路仍有待完成的开发检查点，不能进入最终评测")
    status = manifest.get("status")
    if status not in {"completed", "early_stopped"}:
        raise PPOError(f"线路未完成 / 未合法早停：status={status!r}")
    completed_blocks = int(manifest.get("completed_blocks", 0))
    if completed_blocks not in PPO_DEV_CHECKPOINT_BLOCKS and not (
        status == "completed" and completed_blocks == PPO_BLOCKS_PER_LINE
    ):
        raise PPOError(f"线路完成块数 {completed_blocks} 不是合法终局")
    if len(manifest.get("block_digests", [])) != completed_blocks:
        raise PPOError("线路已完成块摘要数不符")
    if status == "completed":
        if completed_blocks != PPO_BLOCKS_PER_LINE:
            raise PPOError(
                f"线路只跑了 {completed_blocks}/{PPO_BLOCKS_PER_LINE} 块，不能以 completed 进入最终评测"
            )
        expected = list(PPO_DEV_CHECKPOINT_BLOCKS)
    else:
        if completed_blocks not in PPO_DEV_CHECKPOINT_BLOCKS:
            raise PPOError(
                f"早停完成块数 {completed_blocks} 不是 4k 检查点，不能进入最终评测"
            )
        expected = [
            checkpoint
            for checkpoint in PPO_DEV_CHECKPOINT_BLOCKS
            if checkpoint <= completed_blocks
        ]
    history = list(manifest.get("dev_history") or [])
    if not history:
        raise PPOError("线路缺开发检查点历史，不能确定最佳检查点")
    checkpoints: list[int] = []
    values: list[float] = []
    for index, item in enumerate(history):
        if not isinstance(item, Mapping):
            raise PPOError(f"dev_history[{index}] 不是对象")
        checkpoint = item.get("checkpoint")
        if isinstance(checkpoint, bool) or not isinstance(checkpoint, int):
            raise PPOError(f"dev_history[{index}].checkpoint 非法")
        value = item.get("mean_pp")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise PPOError(f"dev_history[{index}].mean_pp 非法")
        checkpoints.append(checkpoint)
        values.append(float(value))
    if checkpoints != expected:
        raise PPOError(
            f"开发历史检查点 {checkpoints} 不是唯一 / 有序 / 无缺口的 {expected}"
        )
    tracker = stats.CheckpointTracker(early_stop_threshold_pp())
    last_decision: Mapping[str, Any] | None = None
    for position, (checkpoint, value) in enumerate(zip(expected, values)):
        try:
            decision = tracker.record(checkpoint, value)
        except stats.StatsError as error:
            raise PPOError(f"开发历史早停 / 检查点顺序非法：{error}") from error
        last_decision = decision
        if tracker.stopped and position != len(expected) - 1:
            raise PPOError("开发历史在首次早停后仍有后续检查点")
    if status == "completed":
        if tracker.stopped or (last_decision or {}).get("stop"):
            raise PPOError("completed 线路的开发历史触发了早停，状态不一致")
        if len(expected) != len(PPO_DEV_CHECKPOINT_BLOCKS):
            raise PPOError("completed 线路未覆盖全部 6 个开发检查点")
    else:
        if not tracker.stopped or not (last_decision or {}).get("stop"):
            raise PPOError("early_stopped 线路未由冻结规则触发早停（伪早停）")
        detail = manifest.get("status_detail")
        if not isinstance(detail, Mapping) or detail.get("stop") is not True:
            raise PPOError("early_stopped 线路缺与冻结规则一致的 status_detail")
    best_position = stats.select_best_checkpoint(values)
    expected_best = int(expected[best_position])
    if manifest.get("best_checkpoint") is None:
        raise PPOError("线路缺 best_checkpoint")
    if int(manifest["best_checkpoint"]) != expected_best:
        raise PPOError(
            f"best_checkpoint {manifest.get('best_checkpoint')} != 开发历史最佳 {expected_best}"
        )
    dev_results = manifest.get("dev_results")
    if not isinstance(dev_results, Mapping):
        raise PPOError("线路缺 dev_results")
    expected_keys = {str(checkpoint) for checkpoint in expected}
    if set(dev_results) != expected_keys:
        raise PPOError(
            f"dev_results 检查点 {sorted(dev_results)} 不是已到达检查点 {sorted(expected_keys)}"
        )
    for checkpoint, value in zip(expected, values):
        entry = dev_results.get(str(checkpoint))
        metric = _validate_dev_result_entry(
            manifest,
            line=line,
            completed_blocks=checkpoint,
            batch_seeds_sha256=batch_seeds_sha256,
            entry=entry,
        )
        if abs(metric - value) > 1e-9:
            raise PPOError(f"开发检查点 {checkpoint} 的结果与历史不一致")
        if not isinstance(manifest.get("checkpoints", {}).get(str(checkpoint - 1)), Mapping):
            raise PPOError(f"开发检查点 {checkpoint} 缺 block checkpoint")
    return {
        "status": status,
        "expected_checkpoints": expected,
        "history_pp": values,
        "best_checkpoint": expected_best,
        "best_position": best_position,
        "last_early_stop_decision": dict(last_decision or {}),
    }


def best_checkpoint_model_from_line(
    line_run_dir: str | os.PathLike[str], line: str
) -> dict[str, Any]:
    """正式最终 / 直接交锋前核对一条线已完成或合法早停，并取出开发最佳检查点。"""
    run_dir = Path(line_run_dir)
    manifest_path = _line_manifest_path(run_dir)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise PPOError(f"读不到 line manifest：{manifest_path}：{error}") from error
    if not isinstance(manifest, dict):
        raise PPOError("line manifest 不是对象")
    if manifest.get("line") != line:
        raise PPOError(f"line manifest 线路不符：{manifest.get('line')!r} != {line!r}")
    status = manifest.get("status")
    if status not in {"completed", "early_stopped"}:
        raise PPOError(f"线路未完成 / 未合法早停：status={status!r}")
    if status == "early_stopped" and not manifest.get("status_detail"):
        raise PPOError("早停线路缺 status_detail")
    completed_blocks = int(manifest.get("completed_blocks", 0))
    if completed_blocks < 1:
        raise PPOError("线路没有已完成块，不能进入最终评测")
    if len(manifest.get("block_digests", [])) != completed_blocks:
        raise PPOError("线路已完成块摘要数不符")
    spec = ppo_line_spec(line)
    if spec["fork"]:
        _validate_fork_manifest_prefix(manifest, line=line)
    elif manifest.get("fork"):
        raise PPOError("旧 mixed 线路的 manifest 不应带 fork 记录")
    _verify_line_completed_artifacts(
        manifest,
        run_dir=run_dir,
        line=line,
        batch_name=str(manifest.get("batch")),
        batch_seeds_sha256=str(manifest.get("batch_seeds_sha256")),
        completed_blocks=completed_blocks,
        start_block=int(spec["prefix_blocks"]),
        training_line=str(spec["line_rng_id"]),
    )
    eligibility = _validate_line_final_eligibility(
        manifest,
        line=line,
        batch_seeds_sha256=str(manifest.get("batch_seeds_sha256")),
    )
    best = int(eligibility["best_checkpoint"])
    best_entry = manifest.get("checkpoints", {}).get(str(best - 1))
    if not isinstance(best_entry, Mapping):
        raise PPOError(f"缺最佳检查点 block {best - 1} 的 checkpoint 条目")
    model_dir = Path(str(best_entry["dir"])) / "model"
    try:
        model_manifest = json.loads(
            (model_dir / "manifest.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError) as error:
        raise PPOError(f"读不到最佳检查点模型 manifest：{model_dir}：{error}") from error
    if model_manifest.get("weights_sha256") != best_entry.get("weights_sha256"):
        raise PPOError("最佳检查点模型 weights_sha256 与条目不符")
    return {
        "line": line,
        "line_dir": str(run_dir),
        "manifest": manifest,
        "manifest_path": str(manifest_path),
        "status": status,
        "best_checkpoint": best,
        "model": {
            "dir": str(model_dir),
            "sha256": str(best_entry["weights_sha256"]),
            "policy_version": str(best_entry["policy_version"]),
        },
        "code_commit": manifest.get("code_commit"),
        "environment_sha256": manifest.get("environment_sha256"),
    }


def _save_line_manifest(path: Path, manifest: Mapping[str, Any]) -> None:
    storage.atomic_write_json(path, dict(manifest))


def _run_ppo_line_locked(
    *,
    line: str,
    bc_run_dir: str | os.PathLike[str],
    run_root: str | os.PathLike[str] | None = None,
    run_name: str | None = None,
    workers: int = 8,
    shard_games: int = 25,
    max_blocks: int | None = None,
    resume: bool = False,
    allow_rerun: bool = False,
    rerun_reason: str | None = None,
    ledger_root: str | os.PathLike[str] | None = None,
    checkpoint_evaluator: Any | None = None,
    planned_seconds: float = TICKET04_PPO_LINE_PLANNED_SECONDS,
    cap_seconds: float = TICKET04_PPO_LINE_CAP_SECONDS,
    planned_remaining_seconds: float | None = None,
    fork_source_run_dir: str | os.PathLike[str] | None = None,
    _prepared_dir: bool = False,
) -> dict[str, Any]:
    """线锁已由 ``run_ppo_line`` 持有；本函数负责 manifest / 登记 / 训练主体。

    ``checkpoint_evaluator`` 在每个 4k 检查点返回相对 BC 逐副配对差（百分点），由
    :class:`sgs_neural.stats.CheckpointTracker` 判早停 / 选模。正式运行必须提供它；它为
    ``None`` 时拒绝到达第一个开发检查点。块级续跑只在最新 checkpoint 的模型 / 优化器 /
    批次 / 已完成块摘要全部匹配时允许。
    """
    if isinstance(workers, bool) or not isinstance(workers, int) or not 1 <= workers <= storage.MAX_WORKERS:
        raise PPOError(f"workers 必须是 1..{storage.MAX_WORKERS}：{workers!r}")
    if isinstance(shard_games, bool) or not isinstance(shard_games, int) or shard_games < 1:
        raise PPOError(f"shard_games 必须是正整数：{shard_games!r}")
    line = str(line)
    spec = ppo_line_spec(line)
    limit = int(spec["block_limit"])
    if max_blocks is None:
        max_blocks = limit
    if isinstance(max_blocks, bool) or not isinstance(max_blocks, int) or not 1 <= max_blocks <= limit:
        raise PPOError(f"{line} 的 max_blocks 必须是 1..{limit}：{max_blocks!r}")
    training_line = str(spec["line_rng_id"])
    batch_name = str(spec["batch"])
    run_name = run_name or str(spec["default_run_name"])
    batch = line_seed_batch(line)
    frozen = load_ticket03_models(bc_run_dir)
    bc_model = frozen["models"]["bc"]
    schedule = _read_json_file(
        Path(bc_run_dir) / "bc-plus" / "schedule.json", "辅助模仿批表"
    )
    bc.validate_aux_schedule(schedule)
    schedule_sha = storage.sha256_file(
        Path(bc_run_dir) / "bc-plus" / "schedule.json"
    )
    bc.configure_single_thread()
    resolved_root = storage.require_run_root(storage.resolve_run_root(run_root))
    run_dir = storage.run_directory(resolved_root, run_name)
    code = storage.git_state()
    if code.get("dirty"):
        raise PPOError("正式 PPO 训练拒绝 dirty worktree；先提交并保持工作树清洁")
    code_commit = str(code.get("commit") or "unknown")
    environment = training_environment_summary(line)
    environment_sha = storage.sha256_text(storage.canonical_json(environment))
    identity = registry.build_run_identity(
        batch_name=batch_name,
        batch_seeds_sha256=batch.sha256,
        stage="train",
        models=line_registration_models(
            line,
            bc_weights_sha256=bc_model["sha256"],
            aux_schedule_sha256=schedule_sha,
        ),
        code_commit=code_commit,
        environment_sha256=environment_sha,
    )
    registry_protocol = (
        registry.TICKET08_FORK_REGISTRY_PROTOCOL
        if spec["fork"]
        else registry.DEFAULT_PROTOCOL
    )
    ledger = storage.ExecutionLedger(ledger_root)
    registry_root = Path(ledger.root).parent / "registry"
    registry_handle = registry.RunRegistry(
        [resolved_root],
        index_root=registry_root,
        protocol=registry_protocol,
    )
    run_key = registry.run_key(identity, protocol=registry_protocol)
    manifest_path = _line_manifest_path(run_dir)
    existing_registry: dict[str, Any] | None = None
    manifest: dict[str, Any]
    if resume:
        if not run_dir.is_dir():
            raise PPOError(f"续跑 run 目录不存在：{run_dir}")
        manifest = _read_json_file(manifest_path, "线 manifest")
        if manifest.get("line") != line or manifest.get("batch") != batch_name:
            raise PPOError("续跑 manifest 与 line / batch 不符")
        if manifest.get("batch_seeds_sha256") != batch.sha256:
            raise PPOError("续跑 manifest 的种批摘要不符")
        if manifest.get("bc_weights_sha256") != bc_model["sha256"]:
            raise PPOError("续跑 manifest 的 BC 起点不符")
        if manifest.get("aux_schedule_sha256") != schedule_sha:
            raise PPOError("续跑 manifest 的辅助批表摘要不符")
        if manifest.get("code_commit") != code_commit:
            raise PPOError("续跑代码 commit 与训练时不一致")
        if manifest.get("environment_sha256") != environment_sha:
            raise PPOError("续跑环境摘要与训练时不一致")
        if spec["fork"]:
            if manifest.get("line_rng_id") != spec["line_rng_id"]:
                raise PPOError("续跑 manifest 的 line RNG 标识不符")
            if manifest.get("snapshot_mode") != spec["snapshot_mode"]:
                raise PPOError("续跑 manifest 的 snapshot_mode 不符")
            _validate_fork_manifest_prefix(manifest, line=line)
        elif manifest.get("fork") or manifest.get("line_rng_id") not in (None, line):
            raise PPOError("非 fork 线路的 manifest 不应带 fork / 异线 RNG 前缀")
        if manifest.get("status") not in {"running", "failed"}:
            raise PPOError(f"续跑 manifest 状态不允许：{manifest.get('status')!r}")
        existing_registry = registry_handle.find_primary(run_key)
        if existing_registry is None:
            raise PPOError("续跑找不到该线的 primary 登记")
        if existing_registry.get("status") != "registered":
            raise PPOError(
                f"续跑登记状态不是 registered：{existing_registry.get('status')!r}"
            )
        completed_blocks_manifest = int(manifest.get("completed_blocks", 0))
        if completed_blocks_manifest < 0:
            raise PPOError("续跑 manifest 的 completed_blocks 非法")
        if completed_blocks_manifest < int(spec["prefix_blocks"]):
            raise PPOError(
                f"fork 续跑 completed_blocks={completed_blocks_manifest} 小于前缀 "
                f"{spec['prefix_blocks']}"
            )
        in_progress_block = manifest.get("block_in_progress")
        if in_progress_block is not None:
            if (
                isinstance(in_progress_block, bool)
                or not isinstance(in_progress_block, int)
                or in_progress_block != completed_blocks_manifest
            ):
                raise PPOError(
                    f"在途块 {in_progress_block!r} 与已完成块数 "
                    f"{completed_blocks_manifest} 不一致"
                )
            if not allow_rerun or not (rerun_reason or "").strip():
                raise PPOError(
                    f"block {in_progress_block} 已启动但未完成；重跑半块需显式 "
                    "allow_rerun + rerun_reason（单独授权），不能拼接半块"
                )
        if completed_blocks_manifest == 0:
            if manifest.get("block_digests") or manifest.get("checkpoints"):
                raise PPOError("completed_blocks=0 的 manifest 不应有块摘要 / checkpoint")
            if manifest.get("dev_history"):
                raise PPOError("completed_blocks=0 的 manifest 不应有开发历史")
            if not allow_rerun or not (rerun_reason or "").strip():
                raise PPOError(
                    "首块失败后的重试没有可续跑的 checkpoint；必须显式 allow_rerun "
                    "并给 rerun_reason（单独授权）"
                )
            model = load_model(bc_model["dir"])
            if str(model.weights_sha256()) != bc_model["sha256"]:
                raise PPOError("BC 起点模型 weights_sha256 不符")
            optimizer = _new_ppo_optimizer(model)
            start_block = 0
            invocation = int(manifest.get("invocations", 0)) + 1
            tracker = stats.CheckpointTracker(early_stop_threshold_pp())
        else:
            checkpoint_entry = manifest.get("checkpoints", {}).get(
                str(completed_blocks_manifest - 1)
            )
            if not isinstance(checkpoint_entry, Mapping):
                raise PPOError("续跑 manifest 缺最新块 checkpoint")
            checkpoint_dir = Path(str(checkpoint_entry["dir"]))
            loaded = load_ppo_checkpoint(checkpoint_dir)
            checkpoint_binding = dict(loaded["checkpoint"].get("binding") or {})
            current_binding = registry.checkpoint_binding(
                weights_sha256=str(loaded["model"].weights_sha256()),
                optimizer_sha256=str(loaded["checkpoint"]["optimizer_sha256"]),
                batch_seeds_sha256=batch.sha256,
                completed_blocks=completed_blocks_manifest,
                completed_blocks_digest=registry.completed_blocks_digest(
                    manifest.get("block_digests", [])
                ),
                policy_version=str(manifest.get("policy_version", "")),
            )
            registry.validate_checkpoint_resume(
                checkpoint_binding,
                current_binding,
                next_block=completed_blocks_manifest + 1,
            )
            if len(manifest.get("block_digests", [])) != completed_blocks_manifest:
                raise PPOError("续跑 manifest 的已完成块摘要数不符")
            _verify_line_completed_artifacts(
                manifest,
                run_dir=run_dir,
                line=line,
                batch_name=batch_name,
                batch_seeds_sha256=batch.sha256,
                completed_blocks=completed_blocks_manifest,
                start_block=int(spec["prefix_blocks"]),
                training_line=training_line,
            )
            model = loaded["model"]
            optimizer = loaded["optimizer"]
            start_block = completed_blocks_manifest
            invocation = int(manifest.get("invocations", 0)) + 1
            tracker = stats.CheckpointTracker(early_stop_threshold_pp())
            for entry in manifest.get("dev_history", []):
                tracker.record(int(entry["checkpoint"]), float(entry["mean_pp"]))
            if tracker.stopped:
                raise PPOError("该线已触发早停，不能续跑")
    else:
        if not _prepared_dir:
            if run_dir.exists():
                raise PPOError(f"run 目录已存在，拒绝覆盖：{run_dir}（续跑请显式 resume）")
            run_dir.mkdir(parents=True)
        registry_record = registry_handle.register(
            run_id=run_name,
            run_dir=run_dir,
            identity=identity,
            metadata={
                "line": line,
                "batch": batch_name,
                "protocol": (
                    "ticket08-ppo-fork-v1"
                    if spec["fork"]
                    else "ticket04-ppo-line-v1"
                ),
            },
        )
        existing_registry = registry_record
        manifest = {
            "kind": "ppo_line_manifest",
            "schema_version": 2 if spec["fork"] else 1,
            "status": "running",
            "line": line,
            "batch": batch_name,
            "batch_seeds_sha256": batch.sha256,
            "bc_weights_sha256": bc_model["sha256"],
            "aux_schedule_sha256": schedule_sha,
            "code_commit": code_commit,
            "environment_sha256": environment_sha,
            "invocations": 0,
            "completed_blocks": 0,
            "block_in_progress": None,
            "pending_dev_checkpoint": None,
            "block_digests": [],
            "checkpoints": {},
            "snapshots": {},
            "dev_history": [],
            "dev_results": {},
            "policy_version": "",
            "best_checkpoint": None,
            "status_detail": None,
            "started_utc": storage.now_iso(),
        }
        if spec["fork"]:
            if fork_source_run_dir is None:
                raise PPOError("fork 分支必须提供旧 control run 目录")
            source_run_dir = Path(fork_source_run_dir).expanduser().resolve()
            if not source_run_dir.is_dir():
                raise PPOError(f"fork 来源 run 目录不存在：{source_run_dir}")
            source_manifest_path = _line_manifest_path(source_run_dir)
            source_manifest, source_manifest_sha256 = _read_json_file_with_sha256(
                source_manifest_path, "来源线 manifest"
            )
            if (
                source_manifest.get("bc_weights_sha256") != bc_model["sha256"]
                or source_manifest.get("aux_schedule_sha256") != schedule_sha
            ):
                raise PPOError("fork 来源的 BC 起点或辅助批表与本次不一致")
            prefix_plan = build_fork_prefix_plan(
                source_manifest,
                line=line,
                source_manifest_sha256=source_manifest_sha256,
                source_manifest_path=source_manifest_path,
                source_run_dir=source_run_dir,
            )
            _prefix_plan, model, optimizer = _load_fork_source_state(
                line=line,
                source_run_dir=source_run_dir,
                source_manifest=source_manifest,
                prefix_plan=prefix_plan,
            )
            inherited_payload = dict(prefix_plan["dev_payload_4k"])
            inherited_payload["inherited_from"] = {
                "source_line": source_manifest["line"],
                "source_manifest_sha256": prefix_plan["fork"][
                    "source_manifest_sha256"
                ],
                "source_checkpoint_block": int(
                    PPO_FORK_SPECS[line]["source_checkpoint_block"]
                ),
                "prefix_blocks": PPO_FORK_PREFIX_BLOCKS,
            }
            _inherited_metric, inherited_entry = _dev_result_entry(
                line=line,
                completed_blocks=4,
                batch_seeds_sha256=batch.sha256,
                checkpoint_entry=prefix_plan["checkpoints"][
                    str(int(PPO_FORK_SPECS[line]["source_checkpoint_block"]))
                ],
                payload=inherited_payload,
            )
            manifest.update(
                {
                    "line_rng_id": str(spec["line_rng_id"]),
                    "snapshot_mode": str(spec["snapshot_mode"]),
                    "fork": dict(prefix_plan["fork"]),
                    "completed_blocks": PPO_FORK_PREFIX_BLOCKS,
                    "block_digests": list(prefix_plan["block_digests"]),
                    "checkpoints": dict(prefix_plan["checkpoints"]),
                    "snapshots": dict(prefix_plan["snapshots"]),
                    "dev_history": list(prefix_plan["dev_history"]),
                    "dev_results": {"4": inherited_entry},
                    "policy_version": str(
                        PPO_FORK_SPECS[line]["source_policy_version"]
                    ),
                    "best_checkpoint": 4,
                }
            )
            _validate_fork_manifest_prefix(manifest, line=line)
            start_block = PPO_FORK_PREFIX_BLOCKS
            invocation = 1
            tracker = stats.CheckpointTracker(early_stop_threshold_pp())
            for entry in manifest["dev_history"]:
                tracker.record(int(entry["checkpoint"]), float(entry["mean_pp"]))
        else:
            model = load_model(bc_model["dir"])
            if str(model.weights_sha256()) != bc_model["sha256"]:
                raise PPOError("BC 起点模型 weights_sha256 不符")
            optimizer = _new_ppo_optimizer(model)
            start_block = 0
            invocation = 1
            tracker = stats.CheckpointTracker(early_stop_threshold_pp())
    manifest["invocations"] = invocation
    manifest["status"] = "running"
    _save_line_manifest(manifest_path, manifest)
    line_dir = run_dir
    blocks_dir = line_dir / "blocks"
    blocks_dir.mkdir(parents=True, exist_ok=True)
    checkpoints_dir = line_dir / "checkpoints"
    checkpoints_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_eval = checkpoint_evaluator
    # 账本：续跑用独立 invocation / resume 标记的执行键，不计成原块的重跑。
    ledger_protocol = (
        "ticket08-ppo-fork-v1" if spec["fork"] else "ticket04-ppo-line-v1"
    )
    ledger_identity = {
        "protocol": ledger_protocol,
        "line": line,
        "batch": batch_name,
        "batch_seeds_sha256": batch.sha256,
        "bc_weights_sha256": bc_model["sha256"],
        "aux_schedule_sha256": schedule_sha,
        "invocation": invocation,
        "resume_from_block": start_block if resume else None,
    }
    if spec["fork"]:
        ledger_identity.update(
            {
                "line_rng_id": str(spec["line_rng_id"]),
                "prefix_blocks": PPO_FORK_PREFIX_BLOCKS,
                "source_line": str(PPO_FORK_SPECS[line]["source_line"]),
                "source_weights_sha256": str(
                    PPO_FORK_SPECS[line]["source_weights_sha256"]
                ),
                "source_optimizer_sha256": str(
                    PPO_FORK_SPECS[line]["source_optimizer_sha256"]
                ),
                "snapshot_mode": str(spec["snapshot_mode"]),
            }
        )
    remaining_blocks = max(0, max_blocks - start_block)
    ledger_handle = ledger.begin(
        identity=ledger_identity,
        stage="ppo-train",
        run_name=run_name,
        run_dir=run_dir,
        planned_seconds=float(planned_seconds),
        cap_seconds=float(cap_seconds),
        allow_rerun=allow_rerun,
        rerun_reason=rerun_reason,
        metadata={
            "line": line,
            "batch": batch_name,
            "start_block": start_block,
            "max_blocks": max_blocks,
            "reused_prefix_blocks": int(spec["prefix_blocks"]),
            "reused_prefix_games": int(spec["prefix_blocks"]) * PPO_BLOCK_GAMES,
        },
    )
    progress = {
        "games_started": 0,
        "games_completed": 0,
        "worker_seconds": 0.0,
        "peak_rss_worker_mib": 0.0,
        "decisions": 0,
        "candidates": 0,
    }
    guard: storage.RuntimeGuard | None = None
    started = time.perf_counter()
    nested_eval_seconds = 0.0
    aux_cache: Any | None = None
    active_ppo_cache: PPOFeatureCache | None = None

    def _budget_clock() -> float:
        """训练侧墙钟；独立记账的开发评测耗时从本线预算时钟里扣除（只计一次）。"""
        return time.perf_counter() - nested_eval_seconds

    def _child_eval_wall_seconds(
        before_paths: set[Path], parent_execution_key: str
    ) -> float:
        """只汇总本次回调期间新增的 dev-checkpoint 子账本实际耗时。"""
        new_records: list[tuple[Path, Mapping[str, Any]]] = []
        for path, record in ledger.attempt_records():
            if path in before_paths or record.get("stage") != "dev-checkpoint":
                continue
            new_records.append((path, record))
        if not new_records:
            return 0.0
        parent_matched: list[Mapping[str, Any]] = []
        legacy_candidates: list[Mapping[str, Any]] = []
        for _path, record in new_records:
            metadata = record.get("metadata")
            owner = (
                metadata.get("budget_parent_execution_key")
                if isinstance(metadata, Mapping)
                else None
            )
            if owner == parent_execution_key:
                parent_matched.append(record)
                continue
            if owner not in (None, ""):
                # 明确绑定到别的父执行：绝不能被本线认领。
                continue
            run_dir_value = record.get("run_dir")
            if not isinstance(run_dir_value, str):
                continue
            try:
                if Path(run_dir_value).resolve().is_relative_to(resolved_root):
                    legacy_candidates.append(record)
            except OSError:
                continue
        if parent_matched:
            matched = parent_matched
        elif len(legacy_candidates) == 1:
            # 只兼容无父键、且能被本线 run root 唯一归属的历史替身。
            matched = legacy_candidates
        elif not legacy_candidates:
            matched = []
        else:
            raise PPOError(
                f"开发检查点子账本有 {len(legacy_candidates)} 条无父键记录无法唯一归属"
            )
        total = 0.0
        for record in matched:
            wall = record.get("wall_seconds", 0.0)
            if (
                isinstance(wall, bool)
                or not isinstance(wall, (int, float))
                or not math.isfinite(float(wall))
                or float(wall) < 0.0
            ):
                raise PPOError(f"开发检查点子账本 wall_seconds 非法：{wall!r}")
            total += float(wall)
        return total

    def _call_checkpoint_eval(**kwargs: Any) -> Any:
        nonlocal nested_eval_seconds
        if checkpoint_eval is None:
            raise PPOError(
                "正式训练到达开发检查点但未提供 checkpoint_evaluator（拒绝静默训练）"
            )
        before_paths = {path for path, _record in ledger.attempt_records()}
        parent_execution_key = ledger_handle.execution_key
        parent_wall_value = ledger_handle.record.get("wall_seconds", 0.0)
        if (
            isinstance(parent_wall_value, bool)
            or not isinstance(parent_wall_value, (int, float))
            or not math.isfinite(float(parent_wall_value))
            or float(parent_wall_value) < 0.0
        ):
            raise PPOError(f"父训练线 wall_seconds 非法：{parent_wall_value!r}")
        call_kwargs = {
            **kwargs,
            "allow_rerun": allow_rerun,
            "rerun_reason": rerun_reason,
            "parent_wall_seconds": float(parent_wall_value),
            "parent_ledger_root": str(ledger.root),
            "parent_execution_key": parent_execution_key,
        }
        try:
            payload = checkpoint_eval(**call_kwargs)
        except BaseException:
            nested_eval_seconds += _child_eval_wall_seconds(
                before_paths, parent_execution_key
            )
            raise
        nested_eval_seconds += _child_eval_wall_seconds(
            before_paths, parent_execution_key
        )
        return payload

    def _call_recover(**kwargs: Any) -> Any:
        # 验真复用不新增开发账本记录，其开销留在训练线账本内（只计一次）。
        recover = getattr(checkpoint_eval, "recover", None)
        if recover is None:
            return None
        return recover(**kwargs)

    def _accounted_wall_seconds() -> float:
        return max(0.0, (time.perf_counter() - started) - nested_eval_seconds)

    try:
        guard = storage.RuntimeGuard(
            ledger,
            ledger_handle,
            stage="ppo-train",
            planned_seconds=float(planned_seconds),
            cap_seconds=float(cap_seconds),
            planned_overhead_seconds=min(120.0, float(planned_seconds) * 0.1),
            planned_remaining_seconds=planned_remaining_seconds,
            clock=_budget_clock,
        )
        total_games = remaining_blocks * PPO_BLOCK_GAMES
        guard.check(completed=0, total=float(total_games) if total_games else 0.0, label="start")
        if start_block < PPO_AUX_BLOCKS:
            aux_cache = bc.load_feature_cache(
                Path(bc_run_dir) / "cache" / "train", verify=True
            )
            if int(schedule["decision_count"]) != aux_cache.rows:
                raise PPOError(
                    f"辅助批表 decision_count={schedule['decision_count']} != "
                    f"BC 训练缓存 rows={aux_cache.rows}"
                )
        guard.begin_work()
        loop_start = start_block
        last_dev_decision: Mapping[str, Any] | None = None
        completed_before_loop = int(manifest.get("completed_blocks", 0))
        history_by_checkpoint = {
            int(item["checkpoint"]): float(item["mean_pp"])
            for item in manifest.get("dev_history", [])
        }
        allowed_dev_keys = {
            str(checkpoint_number)
            for checkpoint_number in PPO_DEV_CHECKPOINT_BLOCKS
            if checkpoint_number <= completed_before_loop
        }
        extra_results = set(manifest.get("dev_results", {})) - allowed_dev_keys
        extra_history = {
            str(checkpoint_number) for checkpoint_number in history_by_checkpoint
        } - allowed_dev_keys
        if extra_results or extra_history:
            raise PPOError(
                "line manifest 含未到达 / 重复开发检查点记录："
                f"results={sorted(extra_results)} history={sorted(extra_history)}"
            )
        for checkpoint_number in PPO_DEV_CHECKPOINT_BLOCKS:
            if checkpoint_number > completed_before_loop:
                break
            if spec["fork"] and checkpoint_number <= int(spec["prefix_blocks"]):
                # 4k 行来自旧 control 前缀：已由 fork 前缀绑定复核；它没有新分支的
                # dev_report，不得要求当前 evaluator 重新验真或重评。
                continue
            checkpoint_entry = manifest.get("checkpoints", {}).get(
                str(checkpoint_number - 1)
            )
            existing = manifest.get("dev_results", {}).get(str(checkpoint_number))
            existing_metric: float | None = None
            if existing is not None:
                try:
                    existing_metric = _validate_dev_result_entry(
                        manifest,
                        line=line,
                        completed_blocks=checkpoint_number,
                        batch_seeds_sha256=batch.sha256,
                        entry=existing,
                    )
                    if existing_metric is not None and isinstance(checkpoint_entry, Mapping):
                        verify_result = getattr(checkpoint_eval, "verify_result", None)
                        if verify_result is not None:
                            verify_result(
                                existing,
                                line=line,
                                block_index=checkpoint_number - 1,
                                completed_blocks=checkpoint_number,
                                checkpoint_dir=str(checkpoint_entry["dir"]),
                                checkpoint_binding=checkpoint_entry.get("binding"),
                                policy_version=str(checkpoint_entry["policy_version"]),
                            )
                except Exception:
                    existing_metric = None
            if existing_metric is not None:
                if history_by_checkpoint.get(checkpoint_number) != existing_metric:
                    raise PPOError(
                        f"开发检查点 {checkpoint_number} 的 dev_results 与 dev_history 不一致"
                    )
                if manifest.get("pending_dev_checkpoint") == checkpoint_number:
                    manifest["pending_dev_checkpoint"] = None
                    _save_line_manifest(manifest_path, manifest)
                continue
            if not isinstance(checkpoint_entry, Mapping):
                raise PPOError(f"开发检查点 {checkpoint_number} 缺 block checkpoint")
            kwargs = {
                "line": line,
                "block_index": checkpoint_number - 1,
                "completed_blocks": checkpoint_number,
                "checkpoint_dir": str(checkpoint_entry["dir"]),
                "checkpoint_binding": checkpoint_entry.get("binding"),
                "policy_version": str(checkpoint_entry["policy_version"]),
            }
            payload = _call_recover(**kwargs)
            if payload is None:
                if not (allow_rerun and (rerun_reason or "").strip()):
                    raise PPOError(
                        f"开发检查点 {checkpoint_number} 缺已完成 / 验真的 512 副评测；"
                        "恢复不得跳过，需 recover 验真复用或显式 allow_rerun + rerun_reason 补测"
                    )
                payload = _call_checkpoint_eval(**kwargs)
            metric, stored = _dev_result_entry(
                line=line,
                completed_blocks=checkpoint_number,
                batch_seeds_sha256=batch.sha256,
                checkpoint_entry=checkpoint_entry,
                payload=payload,
            )
            recorded = history_by_checkpoint.get(checkpoint_number)
            if recorded is not None and recorded != metric:
                raise PPOError(
                    f"开发检查点 {checkpoint_number} 补测结果 {metric!r} 与历史 "
                    f"{recorded!r} 不一致"
                )
            manifest["dev_results"][str(checkpoint_number)] = stored
            if recorded is None:
                last_dev_decision = tracker.record(checkpoint_number, metric)
                manifest["dev_history"].append(
                    {"checkpoint": checkpoint_number, "mean_pp": metric}
                )
                history_by_checkpoint[checkpoint_number] = metric
                manifest["best_checkpoint"] = int(last_dev_decision["best_index"])
            if manifest.get("pending_dev_checkpoint") == checkpoint_number:
                manifest["pending_dev_checkpoint"] = None
            _save_line_manifest(manifest_path, manifest)
        if tracker.stopped:
            loop_start = max_blocks
            manifest["status"] = "early_stopped"
            manifest["status_detail"] = last_dev_decision or {
                "stop": True,
                "stop_reason": "restored_history",
                "best_checkpoint": manifest.get("best_checkpoint"),
            }
            _save_line_manifest(manifest_path, manifest)
        for block_index in range(loop_start, max_blocks):
            completed = block_index + 1
            guard.check(
                completed=float(progress["games_completed"]),
                total=float(total_games) if total_games else 0.0,
                label=f"block {block_index:04d} start",
                counts=dict(progress),
            )
            manifest["block_in_progress"] = block_index
            manifest.setdefault("pending_dev_checkpoint", None)
            _save_line_manifest(manifest_path, manifest)
            # 当前行为策略来自上一块 checkpoint；第 0 块是 BC 起点（含授权首块重试）。
            if block_index == 0:
                behavior_model_spec = {
                    "dir": bc_model["dir"],
                    "sha256": bc_model["sha256"],
                }
            else:
                previous_entry = manifest["checkpoints"].get(str(block_index - 1))
                if not isinstance(previous_entry, Mapping):
                    raise PPOError(f"缺少 block {block_index - 1} 的 checkpoint")
                behavior_model_spec = {
                    "dir": str(previous_entry["dir"]) + "/model",
                    "sha256": str(previous_entry["weights_sha256"]),
                }
            behavior_sha = str(behavior_model_spec["sha256"])
            behavior_policy_version = (
                f"{training_line}-b{block_index:04d}-{behavior_sha[:12]}"
            )
            snapshot_specs: dict[str, dict[str, Any]] = {}
            for snapshot_id in line_available_snapshot_ids(block_index, line=line):
                entry = manifest["snapshots"].get(snapshot_id)
                if not isinstance(entry, Mapping):
                    raise PPOError(f"缺少本线快照 {snapshot_id} 的 manifest 记录")
                snapshot_specs[snapshot_id] = {
                    "dir": str(entry["dir"]),
                    "sha256": str(entry["sha256"]),
                    "policy_version": str(entry["policy_version"]),
                }
            block_dir = blocks_dir / f"block-{block_index:04d}-inv-{invocation:02d}"
            block_dir.mkdir(parents=True, exist_ok=False)
            stop_path = new_stop_file(block_dir, label="ppo")
            tasks = build_ppo_line_block_tasks(
                line=line,
                block_index=block_index,
                model_spec=behavior_model_spec,
                policy_version=behavior_policy_version,
                snapshot_specs=snapshot_specs,
                block_dir=block_dir,
                stop_file=stop_path,
                environment=environment,
                code_commit=code_commit,
                same_face_policy=SAME_FACE_POLICY_SEMANTIC_V2,
                shard_games=shard_games,
                batch=batch,
            )
            in_flight_state: dict[str, Any] = {
                "tasks_in_flight": 0,
                "units_in_flight": 0.0,
                "tasks_completed": 0,
            }

            def on_result(result: Mapping[str, Any]) -> None:
                progress["games_started"] += int(result.get("games_started", 0))
                progress["games_completed"] += int(result.get("games_completed", 0))
                progress["decisions"] += len(result.get("decisions") or ())
                progress["candidates"] += sum(
                    int(decision.get("candidate_count", 0))
                    for decision in (result.get("decisions") or ())
                )
                progress["worker_seconds"] += float(result.get("elapsed_seconds", 0.0))
                progress["peak_rss_worker_mib"] = max(
                    float(progress["peak_rss_worker_mib"]),
                    float(result.get("peak_rss_mib", 0.0)),
                )
                if float(result.get("peak_rss_mib", 0.0)) > storage.WORKER_MEMORY_LIMIT_MIB:
                    raise storage.MemoryLimitError(
                        f"worker 峰值 RSS 超限：{result.get('peak_rss_mib')} MiB"
                    )
                guard.check(
                    completed=float(progress["games_completed"]),
                    total=float(total_games),
                    label=f"block {block_index:04d} task {result.get('task_id')}",
                    counts=dict(progress),
                    in_flight_units=float(in_flight_state["units_in_flight"]),
                    warmup=int(in_flight_state["tasks_completed"]) < min(workers, len(tasks)),
                )

            def poll() -> None:
                guard.check(
                    completed=float(progress["games_completed"]),
                    total=float(total_games),
                    label=f"block {block_index:04d} poll",
                    counts=dict(progress),
                    in_flight_units=float(in_flight_state["units_in_flight"]),
                    warmup=int(in_flight_state["tasks_completed"]) < min(workers, len(tasks)),
                )

            scheduler = run_ppo_tasks(
                tasks,
                workers=workers,
                stop_file=stop_path,
                on_result=on_result,
                poll=poll,
                in_flight_state=in_flight_state,
            )
            if (
                scheduler.get("errors")
                or scheduler.get("stop_requested")
                or int(scheduler.get("tasks_completed", 0)) != len(tasks)
                or int(scheduler.get("tasks_not_submitted", 0)) != 0
            ):
                raise PPOError(
                    f"块 {block_index} 采集未完成：errors={scheduler.get('errors')} "
                    f"tasks={scheduler.get('tasks_completed')}/{len(tasks)}"
                )
            task_results = sorted(
                scheduler["results"], key=lambda item: str(item.get("task_id", ""))
            )
            if sum(int(item.get("games_completed", 0)) for item in task_results) != PPO_BLOCK_GAMES:
                raise PPOError(f"块 {block_index} 完成局数不是 1000")
            game_validation = _validate_block_game_results(
                task_results=task_results,
                tasks=tasks,
                block_index=block_index,
                line=line,
                batch=batch,
                training_line=training_line,
            )
            if not game_validation["strict"] and PPO_BLOCK_GAMES >= 1000:
                raise PPOError(
                    f"块 {block_index} 缺逐局 game_rows / 决策 game_index，正式块拒绝 fallback"
                )
            game_ledger: dict[str, Any] | None = None
            if game_validation["strict"]:
                game_ledger = _write_game_ledger(
                    block_dir / "games.jsonl", game_validation["game_rows"]
                )
            game_ledger_sha = (
                str(game_ledger["sha256"])
                if game_ledger is not None
                else storage.sha256_text(
                    storage.canonical_json({"legacy_no_game_rows": True})
                )
            )
            game_group_counts = dict(game_validation["group_counts"])
            cache_binding = {
                "protocol": "ticket04-ppo-line-v1",
                "line": training_line,
                "batch": batch_name,
                "batch_seeds_sha256": batch.sha256,
                "block_index": block_index,
                "policy_version": behavior_policy_version,
                "policy_weights_sha256": behavior_sha,
                "bc_weights_sha256": bc_model["sha256"],
            }
            cache_manifest = build_ppo_feature_cache(
                task_results,
                output_dir=block_dir / "cache",
                binding=cache_binding,
                code_commit=code_commit,
                environment=environment,
            )
            storage.atomic_write_json(
                block_dir / "cache-manifest.json", cache_manifest
            )
            cache_manifest_sha = storage.sha256_file(
                block_dir / "cache" / "manifest.json"
            )
            cache_manifest_copy_sha = storage.sha256_file(
                block_dir / "cache-manifest.json"
            )
            active_ppo_cache = load_ppo_feature_cache(block_dir / "cache", verify=True)
            total_steps = PPO_EPOCHS_PER_BLOCK * (
                (active_ppo_cache.rows + PPO_BATCH_SIZE - 1) // PPO_BATCH_SIZE
            )
            aux_provider = None
            if block_index < PPO_AUX_BLOCKS:
                if aux_cache is None:
                    raise PPOError("辅助模仿块缺 BC 训练缓存")
                aux_provider = make_aux_provider(
                    schedule,
                    aux_cache,
                    block_index=block_index,
                    total_steps=total_steps,
                )
            update = train_ppo_on_cache(
                active_ppo_cache,
                model,
                optimizer,
                line=training_line,
                block_index=block_index,
                aux_provider=aux_provider,
            )
            active_ppo_cache.close()
            active_ppo_cache = None
            model_sha = str(model.weights_sha256())
            optimizer_sha = optimizer_state_sha256(optimizer)
            after_policy_version = (
                f"{training_line}-a{block_index:04d}-{model_sha[:12]}"
            )
            block_digest = storage.sha256_text(
                storage.canonical_json(
                    _block_digest_payload(
                        line=training_line,
                        batch_name=batch_name,
                        batch_seeds_sha256=batch.sha256,
                        block_index=block_index,
                        behavior_policy_version=behavior_policy_version,
                        policy_version=after_policy_version,
                        weights_before=behavior_sha,
                        weights_after=model_sha,
                        cache_manifest_sha256=cache_manifest_sha,
                        cache_manifest_copy_sha256=cache_manifest_copy_sha,
                        game_ledger_sha256=game_ledger_sha,
                        group_counts=game_group_counts,
                        update=update,
                    )
                )
            )
            binding = registry.checkpoint_binding(
                weights_sha256=model_sha,
                optimizer_sha256=optimizer_sha,
                batch_seeds_sha256=batch.sha256,
                completed_blocks=completed,
                completed_blocks_digest=registry.completed_blocks_digest(
                    list(manifest["block_digests"]) + [block_digest]
                ),
                policy_version=after_policy_version,
            )
            binding.update(
                {
                    "line": training_line,
                    "batch": batch_name,
                    "protocol": "ticket04-ppo-line-v1",
                }
            )
            checkpoint_dir = checkpoints_dir / f"block-{block_index:04d}-inv-{invocation:02d}"
            checkpoint_manifest = save_ppo_checkpoint(
                checkpoint_dir,
                model,
                optimizer,
                binding=binding,
                code_commit=code_commit,
                environment=environment,
            )
            checkpoint_entry = {
                "dir": str(checkpoint_dir),
                "block_dir": str(block_dir),
                "weights_sha256": model_sha,
                "optimizer_sha256": optimizer_sha,
                "policy_version": after_policy_version,
                "binding": binding,
            }
            snapshot_id: str | None = None
            snapshot_entry: dict[str, Any] | None = None
            if completed in PPO_SNAPSHOT_BLOCKS:
                snapshot_id = f"S{completed // 4}"
                snapshot_dir = line_dir / "snapshots" / f"{snapshot_id}-inv-{invocation:02d}"
                snapshot = save_snapshot_model(
                    model,
                    snapshot_dir,
                    code_commit=code_commit,
                    environment=environment,
                )
                snapshot_entry = {
                    "dir": snapshot["dir"],
                    "sha256": snapshot["sha256"],
                    "policy_version": f"{line}-snapshot-{snapshot_id}-{snapshot['sha256'][:12]}",
                    "block_index": block_index,
                }
            decisions = [
                decision
                for result in task_results
                for decision in (result.get("decisions") or ())
            ]
            ledger_info = write_compact_ledger(
                block_dir / "ledger.jsonl.gz",
                decisions,
                binding={
                    **cache_binding,
                    "rows": len(decisions),
                    "cache_manifest_sha256": cache_manifest_sha,
                    "cache_manifest_copy_sha256": cache_manifest_copy_sha,
                    "block_digest_sha256": block_digest,
                },
            )
            storage.atomic_write_json(
                block_dir / "ledger.json",
                {key: value for key, value in ledger_info.items() if key != "path"}
                | {"path": "ledger.jsonl.gz"},
            )
            storage.atomic_write_json(
                block_dir / "block-report.json",
                {
                    "line": training_line,
                    "block_index": block_index,
                    "completed_blocks": completed,
                    "games": PPO_BLOCK_GAMES,
                    "rows": cache_manifest["rows"],
                    "candidates": cache_manifest["candidates"],
                    "cache_manifest_sha256": cache_manifest_sha,
                    "cache_manifest_copy_sha256": cache_manifest_copy_sha,
                    "game_ledger_sha256": game_ledger_sha,
                    "game_groups": game_group_counts,
                    "game_ledger": game_ledger,
                    "game_validation_strict": bool(game_validation["strict"]),
                    "update": update,
                    "behavior_policy_version": behavior_policy_version,
                    "policy_version": after_policy_version,
                    "weights_before": behavior_sha,
                    "weights_after": model_sha,
                    "block_digest_sha256": block_digest,
                    "snapshot_id": f"S{completed // 4}" if completed in PPO_SNAPSHOT_BLOCKS else None,
                    "compact_ledger": ledger_info,
                },
            )
            checkpoint_entry["block_report_sha256"] = storage.sha256_file(
                block_dir / "block-report.json"
            )
            discard_block_artifacts(block_dir)
            manifest["block_digests"].append(block_digest)
            manifest["checkpoints"][str(block_index)] = checkpoint_entry
            if snapshot_id is not None and snapshot_entry is not None:
                manifest["snapshots"][snapshot_id] = snapshot_entry
            manifest["policy_version"] = after_policy_version
            manifest["completed_blocks"] = completed
            manifest["block_in_progress"] = None
            manifest["pending_dev_checkpoint"] = (
                completed if completed in PPO_DEV_CHECKPOINT_BLOCKS else None
            )
            _save_line_manifest(manifest_path, manifest)
            guard.check(
                completed=float(progress["games_completed"]),
                total=float(total_games),
                label=f"block {block_index:04d} done",
                counts=dict(progress),
            )
            if completed in PPO_DEV_CHECKPOINT_BLOCKS:
                cached = manifest["dev_results"].get(str(completed))
                if cached is not None:
                    metric = _validate_dev_result_entry(
                        manifest,
                        line=line,
                        completed_blocks=completed,
                        batch_seeds_sha256=batch.sha256,
                        entry=cached,
                    )
                else:
                    payload = _call_checkpoint_eval(
                        line=line,
                        block_index=block_index,
                        completed_blocks=completed,
                        checkpoint_dir=checkpoint_dir,
                        checkpoint_binding=binding,
                        policy_version=after_policy_version,
                    )
                    metric, stored = _dev_result_entry(
                        line=line,
                        completed_blocks=completed,
                        batch_seeds_sha256=batch.sha256,
                        checkpoint_entry=checkpoint_entry,
                        payload=payload,
                    )
                    manifest["dev_results"][str(completed)] = stored
                if history_by_checkpoint.get(completed) is None:
                    decision = tracker.record(completed, metric)
                    manifest["dev_history"].append(
                        {"checkpoint": completed, "mean_pp": metric}
                    )
                    history_by_checkpoint[completed] = metric
                    manifest["best_checkpoint"] = int(decision["best_index"])
                    manifest["pending_dev_checkpoint"] = None
                    _save_line_manifest(manifest_path, manifest)
                    if decision["stop"]:
                        manifest["status"] = "early_stopped"
                        manifest["status_detail"] = decision
                        manifest["best_checkpoint"] = decision["best_index"]
                        break
                else:
                    manifest["pending_dev_checkpoint"] = None
                    _save_line_manifest(manifest_path, manifest)
            _save_line_manifest(manifest_path, manifest)
        else:
            manifest["status"] = "completed"
        if tracker.stopped and manifest["status"] != "early_stopped":
            manifest["status"] = "early_stopped"
            manifest["status_detail"] = last_dev_decision or {
                "stop": True,
                "stop_reason": "restored_history",
                "best_checkpoint": manifest.get("best_checkpoint"),
            }
        if manifest["status"] == "running":
            manifest["status"] = "completed"
        if manifest["best_checkpoint"] is None and manifest["completed_blocks"]:
            manifest["best_checkpoint"] = int(manifest["completed_blocks"])
        end_to_end_wall_seconds = time.perf_counter() - started
        manifest["end_to_end_wall_seconds"] = round(end_to_end_wall_seconds, 6)
        manifest["nested_eval_seconds"] = round(nested_eval_seconds, 6)
        manifest["accounted_wall_seconds"] = round(_accounted_wall_seconds(), 6)
        manifest["finished_utc"] = storage.now_iso()
        _save_line_manifest(manifest_path, manifest)
        wall_seconds = _accounted_wall_seconds()
        final_total = float(progress["games_completed"])
        guard.check(
            completed=final_total,
            total=final_total if final_total > 0 else 1.0,
            label="complete",
            counts=dict(progress),
        )
        if existing_registry is not None:
            registry_handle.finish(
                run_name,
                status="completed",
                key=existing_registry["run_key"],
                metadata={
                    "completed_blocks": manifest["completed_blocks"],
                    "status": manifest["status"],
                    "best_checkpoint": manifest["best_checkpoint"],
                    "line_manifest": str(manifest_path),
                },
            )
        ledger.finish(
            ledger_handle,
            status="completed",
            wall_seconds=wall_seconds,
            worker_seconds=float(progress["worker_seconds"]),
            games_started=int(progress["games_started"]),
            games_completed=int(progress["games_completed"]),
            extra={
                "line": line,
                "completed_blocks": manifest["completed_blocks"],
                "status": manifest["status"],
                "manifest": str(manifest_path),
            },
        )
        return {
            "line": line,
            "run_dir": str(run_dir),
            "status": manifest["status"],
            "completed_blocks": manifest["completed_blocks"],
            "best_checkpoint": manifest["best_checkpoint"],
            "manifest": str(manifest_path),
            "execution": {
                "key": ledger_handle.execution_key,
                "attempt": ledger_handle.attempt,
            },
            "registry": existing_registry,
        }
    except BaseException as error:
        if active_ppo_cache is not None:
            active_ppo_cache.close()
        manifest["status"] = "failed"
        manifest["status_detail"] = {
            "error": f"{type(error).__name__}: {error}",
            "completed_blocks": manifest.get("completed_blocks", 0),
        }
        end_to_end_wall_seconds = time.perf_counter() - started
        manifest["end_to_end_wall_seconds"] = round(end_to_end_wall_seconds, 6)
        manifest["nested_eval_seconds"] = round(nested_eval_seconds, 6)
        manifest["accounted_wall_seconds"] = round(_accounted_wall_seconds(), 6)
        try:
            _save_line_manifest(manifest_path, manifest)
        except Exception:
            pass
        if not ledger_handle.finished:
            try:
                ledger.finish(
                    ledger_handle,
                    status="failed",
                    wall_seconds=_accounted_wall_seconds(),
                    worker_seconds=float(progress["worker_seconds"]),
                    games_started=int(progress["games_started"]),
                    games_completed=int(progress["games_completed"]),
                    error=f"{type(error).__name__}: {error}",
                )
            except Exception:
                pass
        raise
    finally:
        if aux_cache is not None:
            aux_cache.close()


def run_ppo_line(
    *,
    line: str,
    bc_run_dir: str | os.PathLike[str],
    run_root: str | os.PathLike[str] | None = None,
    run_name: str | None = None,
    workers: int = 8,
    shard_games: int = 25,
    max_blocks: int | None = None,
    resume: bool = False,
    allow_rerun: bool = False,
    rerun_reason: str | None = None,
    ledger_root: str | os.PathLike[str] | None = None,
    checkpoint_evaluator: Any | None = None,
    planned_seconds: float = TICKET04_PPO_LINE_PLANNED_SECONDS,
    cap_seconds: float = TICKET04_PPO_LINE_CAP_SECONDS,
    planned_remaining_seconds: float | None = None,
    fork_source_run_dir: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """一条 PPO 线的公开入口：先拿线锁，再读取 / 校验 / 写入 manifest 与账本。

    fork 线（票 08）必须提供旧 control 的 run 目录；未指定时默认使用同一 run root 下旧线
    的规范 run 目录。fork 只读旧 4k，不修改来源。非 fork 线拒绝该参数以免错绑。
    """
    line = str(line)
    spec = ppo_line_spec(line)
    limit = int(spec["block_limit"])
    if max_blocks is None:
        max_blocks = limit
    if isinstance(max_blocks, bool) or not isinstance(max_blocks, int) or not 1 <= max_blocks <= limit:
        raise PPOError(f"{line} 的 max_blocks 必须是 1..{limit}：{max_blocks!r}")
    if not spec["fork"] and fork_source_run_dir is not None:
        raise PPOError("只有 fork 分支可以指定 fork_source_run_dir")
    resolved_root = storage.require_run_root(storage.resolve_run_root(run_root))
    effective_run_name = run_name or str(spec["default_run_name"])
    source_dir: str | os.PathLike[str] | None = fork_source_run_dir
    if spec["fork"] and source_dir is None:
        source_spec = ppo_line_spec(
            str(PPO_FORK_SPECS[line]["source_line"])
        )
        source_dir = resolved_root / str(source_spec["default_run_name"])
    run_dir = storage.run_directory(resolved_root, effective_run_name)
    if resume:
        if not run_dir.is_dir():
            raise PPOError(f"续跑 run 目录不存在：{run_dir}")
    else:
        if run_dir.exists():
            raise PPOError(f"run 目录已存在，拒绝覆盖：{run_dir}（续跑请显式 resume）")
        run_dir.mkdir(parents=True)
    lock_fd = _acquire_line_lock(run_dir)
    try:
        return _run_ppo_line_locked(
            line=line,
            bc_run_dir=bc_run_dir,
            run_root=run_root,
            run_name=run_name,
            workers=workers,
            shard_games=shard_games,
            max_blocks=max_blocks,
            resume=resume,
            allow_rerun=allow_rerun,
            rerun_reason=rerun_reason,
            ledger_root=ledger_root,
            checkpoint_evaluator=checkpoint_evaluator,
            planned_seconds=planned_seconds,
            cap_seconds=cap_seconds,
            planned_remaining_seconds=planned_remaining_seconds,
            fork_source_run_dir=source_dir,
            _prepared_dir=not resume,
        )
    finally:
        _release_line_lock(lock_fd)


def main(argv: Sequence[str] | None = None) -> int:
    """票 04 受控入口：只提供短测（不提供正式 24k / 开发 / 最终批的入口）。"""
    import argparse

    parser = argparse.ArgumentParser(
        description="ai-neural-pilot 票 04：448 局端到端短测（不跑正式 24k）。"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    short = sub.add_parser("short-test", help="跑 neural-short-1 余下 448 局")
    short.add_argument("--bc-run-dir", required=True, help="票 03 冻结 run 目录")
    short.add_argument("--run-root", default=None, help="批量根（默认 D 盘；env SGS_NEURAL_RUN_ROOT）")
    short.add_argument("--run-name", default="neural-short-1-remainder")
    short.add_argument("--workers", type=int, default=8)
    short.add_argument("--shard-games", type=int, default=25)
    short.add_argument("--allow-rerun", action="store_true")
    short.add_argument("--rerun-reason", default=None)
    args = parser.parse_args(argv)
    if args.command == "short-test":
        report = run_short_test(
            bc_run_dir=args.bc_run_dir,
            run_root=args.run_root,
            run_name=args.run_name,
            workers=args.workers,
            shard_games=args.shard_games,
            allow_rerun=args.allow_rerun,
            rerun_reason=args.rerun_reason,
        )
        print(
            json.dumps(
                {
                    "run_name": report["run_name"],
                    "groups": {
                        group: data["games"]
                        for group, data in report["groups"].items()
                    },
                    "cache": report["cache"],
                    "ppo_update": {
                        "rows": report["ppo_update"]["rows"],
                        "updates": report["ppo_update"]["updates"],
                        "aux_updates": report["ppo_update"]["aux_updates"],
                        "elapsed_seconds": report["ppo_update"]["elapsed_seconds"],
                    },
                    "checkpoint": report["checkpoint"],
                    "compact_ledger": {
                        "count": report["compact_ledger"]["count"],
                        "sha256": report["compact_ledger"]["sha256"],
                    },
                    "wall_seconds": report["wall_seconds"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "PPOError",
    "PPOFeatureCache",
    "PPO_CACHE_SCHEMA_VERSION",
    "PPO_LEDGER_SCHEMA_VERSION",
    "PPO_LINE_BATCHES",
    "PPO_FORK_LINES",
    "PPO_FORK_PREFIX_BLOCKS",
    "PPO_FORK_SPECS",
    "PPO_PREFLIGHT_BLOCK_LIMIT",
    "PPO_PREFLIGHT_LINES",
    "PPO_PROTOCOL",
    "PPO_SNAPSHOT_IDS",
    "PPO_GAMES_PER_LINE",
    "PPO_BLOCK_GAMES",
    "PPO_BLOCKS_PER_LINE",
    "PPO_EPOCHS_PER_BLOCK",
    "PPO_BATCH_SIZE",
    "PPO_LR",
    "PPO_WEIGHT_DECAY",
    "PPO_CLIP",
    "PPO_VALUE_COEF",
    "PPO_MAX_GRAD_NORM",
    "PPO_AUX_GAMES",
    "PPO_DEV_CHECKPOINT_GAMES",
    "PPO_SNAPSHOT_BLOCKS",
    "PPO_LINE_PROJECTED_SECONDS",
    "POLICY_SAMPLE_SUBSTREAM",
    "OPPONENT_MIX_SUBSTREAM",
    "POLICY_SAMPLE_STREAM_TEXT",
    "OPPONENT_MIX_STREAM_TEXT",
    "SHORT_REMAINING_GROUP_SIZES",
    "TICKET04_SHORT_CAP_SECONDS",
    "TICKET04_SHORT_PLANNED_SECONDS",
    "FloatRandom",
    "SamplingPolicy",
    "DeterministicPolicy",
    "SnapshotShardWriter",
    "advantages",
    "aux_block_range",
    "aux_pairs_for_block",
    "aux_probe_batches",
    "best_checkpoint_model_from_line",
    "build_fork_prefix_plan",
    "build_ppo_feature_cache",
    "build_ppo_line_block_tasks",
    "build_short_test_tasks",
    "discard_block_artifacts",
    "early_stop_threshold_pp",
    "load_checked_model",
    "load_ppo_checkpoint",
    "load_ppo_feature_cache",
    "line_available_snapshot_ids",
    "line_block_game_specs",
    "line_block_limit",
    "line_new_games",
    "line_opponent_mix_schedule",
    "line_registration_models",
    "line_rng_id",
    "line_seed_batch",
    "line_snapshot_mode",
    "line_start_block",
    "ppo_line_spec",
    "load_ticket03_models",
    "make_aux_provider",
    "measure_eval_forward",
    "merge_metrics",
    "remaining_seed_sha256",
    "run_short_test",
    "opponent_assignment",
    "opponent_mix_schedule",
    "opponent_mix_stream",
    "optimizer_config_sha256",
    "optimizer_state_sha256",
    "policy_sample_rng",
    "ppo_epoch_order",
    "ppo_game_task",
    "ppo_update_count",
    "run_ppo_tasks",
    "save_ppo_checkpoint",
    "select_opponent",
    "short_test_group_plan",
    "teacher_version_for",
    "train_ppo_on_cache",
    "training_environment_summary",
    "training_targets",
    "run_ppo_game",
    "run_ppo_line",
    "save_snapshot_model",
    "validate_ppo_cache_manifest",
    "verify_formal_preflight",
    "verify_ticket03_frozen_inputs",
    "write_compact_ledger",
    "write_ppo_cache_manifest",
]

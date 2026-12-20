"""纯模仿版（BC）与纯模仿版+（BC+）：缓存、训练、质量读数和配对参照。

ai-neural-pilot 票 03 / spec §4.5、§4.7。四段工作：

1. 从权威可见快照建**特征缓存**（train / val；顺序文件写入 + 有界 pread 行读取，绑定采集
   manifest、split seed sha、特征编码器 / schema sha）；
2. BC：只用训练分割、多候选交叉熵、单候选零梯度；验证分割按**多候选验证 NLL** 早停 /
   选轮（最多 50 epoch、patience 5）；价值头不训练、不接触终局；
3. BC+：从 BC 权重起、新 AdamW、训练分割**一个完整演示 pass**（固定排批、batch 256、
   权重 0.10→0 线性降），不按验证换轮次；批表冻结供后续 PPO 辅助模仿复用；
4. 1,000 副质量测试的 BC / BC+ 读数与平凡基线；1,000 副 BC/BC+ 配对参照（焦点席 0、
   另两席 v16）与 BC+ 控制 guardrail。

**NumPy 延迟加载**：本模块顶层不 ``import numpy``；门禁测试只 import 纯 Python 面（存储 /
计划 / 记录校验 / 批表 / 指标 / guardrail 公式）。重活由训练 venv 跑单独运行记录。

读数的口径（票 03 冻结）：

- “多候选一致率 / EndPhase 率 / 目标选择”的主口径 = **K ≥ 2 的决策**；单候选单列；
  另报全决策 EndPhase 率作诊断。多数类基线按训练分割的 (学习座位, 角色) 分组，取最常见
  规范化老师动作；测试询问不合法时退回 EndPhase。
- BC 质量门：整体多候选一致率高于随机合法 / 总是结束 / (座位,角色) 多数类各 ≥5pp；按学习
  座位（0/1/2）与角色（地主/农民）不低于各自对应的三个平凡基线；EndPhase 率 ≤ 老师 +5pp。
- BC+ 质量门：硬门 + 优于随机合法 / 总是结束 + EndPhase 率 ≤ 老师 +5pp；不要求多数类 / 5pp。
- BC+ 控制 guardrail：质量测试 1,000 副上 BC+ 相对 BC 的逐副配对胜率低 ≥2pp 且双侧 95%
  区间上界 <0；不是非劣检验。区间 = 10,000 次逐副配对 percentile bootstrap、seed 20261220。
"""

from __future__ import annotations

import argparse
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
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
for _entry in (ROOT / "src", ROOT / "tools"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))


def _pool_context() -> multiprocessing.context.BaseContext:
    """优先 fork：worker 继承父进程已预载的 ai-v16 版本缓存，避免并发重写冻结副本。"""
    if "fork" in multiprocessing.get_all_start_methods():
        return multiprocessing.get_context("fork")
    return multiprocessing.get_context()

from ai_eval.versions import load_version  # noqa: E402
from sgs_neural import storage  # noqa: E402
from sgs_neural.collect import (  # noqa: E402
    BC_SPLIT_NAMES,
    DEFAULT_RUN_NAME,
    TEACHER_REF,
    CollectionError,
    DecisionInfo,
    GameRecordInfo,
    build_collection_plan,
    collection_same_face_policy,
    load_collection_manifest,
    new_stop_file,
    outcome_record,
    run_bounded_tasks,
    validate_collection_manifest,
    validate_decision_record,
    validate_game_record,
    validate_outcome_contract,
    whiteboard_facts,
)
from sgs_neural.features import (  # noqa: E402
    ACTION_FEATURE_DIM,
    FEATURE_ENCODER_SHA,
    FEATURE_SCHEMA_SHA,
    STATE_FEATURE_DIM,
    encode_action_features,
    encode_state_features,
)
from sgs_neural.model import (  # noqa: E402
    AdamW,
    ModelError,
    NumpyModel,
    deterministic_choice,
    load_model,
    parameter_shapes,
    save_model,
)
from sgs_neural.participants import LearningSession  # noqa: E402
from sgs_neural.queries import (  # noqa: E402
    SAME_FACE_POLICY_SEMANTIC_V1,
    SAME_FACE_POLICY_SEMANTIC_V2,
    validate_same_face_policy,
)
from sgs_neural.seeds import bc_ref_run, bc_split  # noqa: E402
from sgs_neural.snapshot import build_visible_snapshot  # noqa: E402

__all__ = [
    "AUX_WEIGHT_START",
    "BC_BATCH_SIZE",
    "BC_INIT_SEED_TEXT",
    "BC_LR",
    "BC_MAX_EPOCHS",
    "BC_PATIENCE",
    "BC_PLUS_LR",
    "BCRowSchedule",
    "BCError",
    "GuardrailError",
    "MajorityAccumulator",
    "QUALITY_SCHEMA_VERSION",
    "REFERENCE_SCHEMA_VERSION",
    "SCHEDULE_SCHEMA_VERSION",
    "aux_schedule_batches",
    "bc_plus_quality_gate",
    "bc_quality_gate",
    "bc_row_weights",
    "build_aux_schedule",
    "build_majority",
    "iter_split_events",
    "majority_prediction",
    "paired_difference_summary",
    "quality_baseline_rows",
    "quality_metrics",
    "validate_candidate_mask_bytes",
    "reference_summary",
    "validate_aux_schedule",
]

BC_BATCH_SIZE = 256
BC_LR = 1e-3
BC_PLUS_LR = 3e-4
WEIGHT_DECAY = 1e-4
ADAMW_BETAS = (0.9, 0.999)
ADAMW_EPS = 1e-8
MAX_GRAD_NORM = 0.5
BC_MAX_EPOCHS = 50
BC_PATIENCE = 5
AUX_WEIGHT_START = 0.10
EARLY_STOP_METRIC = "validation_multi_candidate_nll"

BC_INIT_SEED_TEXT = "neural-bc-1:bc-init:v1"
BC_EPOCH_ORDER_SEED_TEXT = "neural-bc-1:bc-epoch-order:v1"
AUX_ORDER_SEED_TEXT = "neural-bc-1:aux-imitation:v1"
QUALITY_RANDOM_SEED_TEXT = "neural-bc-1:quality-random-legal:v1"
PAIRED_BOOTSTRAP_SEED = 20261220
PAIRED_BOOTSTRAP_RESAMPLES = 10_000

BC_MIN_MARGIN = 0.05
END_PHASE_MARGIN = 0.05
GUARDRAIL_TRIGGER_PP = -2.0

QUALITY_SCHEMA_VERSION = 1
SCHEDULE_SCHEMA_VERSION = 1
CACHE_SCHEMA_VERSION = 1
TRAINING_SCHEMA_VERSION = 1
REFERENCE_SCHEMA_VERSION = 1

HARD_CHECK_KEYS = ("illegal_actions", "unmapped_teacher", "leakage")

_GROUP_SEATS = ("0", "1", "2")
_GROUP_ROLES = ("landlord", "farmer")
_GROUP_POSITIONS = ("landlord", "first_farmer", "second_farmer")


class BCError(RuntimeError):
    """BC / BC+ / 质量 / 参照 / 缓存失败（fail-closed）。"""


class GuardrailError(BCError):
    """BC+ 控制 guardrail 触发：停，不进入票 04。"""


# ---------------------------------------------------------------------------
# 纯 Python：种子 / 批表
# ---------------------------------------------------------------------------


def _model_side_same_face_policy(
    manifest: Mapping[str, Any], *, stage: str
) -> str:
    """模型侧（缓存 / 训练 / 质量 / 参照）只接受已签收的 semantic-v1 / semantic-v2 采集。"""
    policy = collection_same_face_policy(manifest)
    if policy not in (
        SAME_FACE_POLICY_SEMANTIC_V1,
        SAME_FACE_POLICY_SEMANTIC_V2,
    ):
        raise BCError(
            f"{stage} 的模型动作面要求 collection same_face_policy="
            f"({SAME_FACE_POLICY_SEMANTIC_V1!r}, {SAME_FACE_POLICY_SEMANTIC_V2!r})，"
            f"实得 {policy!r}"
        )
    return policy


def deterministic_seed(text: str) -> int:
    if not isinstance(text, str) or not text:
        raise BCError("确定性种子文本必须是非空字符串")
    return int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big")


def _require_flag(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value not in (0, 1):
        raise BCError(f"{label} 必须是 0/1 整数：{value!r}")
    return value


def bc_row_weights(
    candidate_counts: Sequence[int], *, batch_weight: float = 1.0
) -> tuple[float, ...]:
    """BC 行权重：K=1 的行为 0；K≥2 的行把梯度归一化到只在多候选上取平均。

    配合 ``loss_and_gradients``（PPO surrogate 在旧策略=当前策略、advantage=权重时梯度
    等于交叉熵梯度；见 ``_bc_gradient_step``）：权重乘 ``B / eligible``，模型内部再除 B，
    于是多候选行的梯度是平均交叉熵，单候选行是零梯度。
    """
    if isinstance(batch_weight, bool) or not isinstance(batch_weight, (int, float)):
        raise BCError(f"batch_weight 必须是数值：{batch_weight!r}")
    weight = float(batch_weight)
    if not math.isfinite(weight) or weight < 0.0:
        raise BCError(f"batch_weight 必须非负有限：{batch_weight!r}")
    if not isinstance(candidate_counts, Sequence):
        raise BCError("candidate_counts 必须是序列")
    counts: list[int] = []
    for index, item in enumerate(candidate_counts):
        if isinstance(item, bool) or not isinstance(item, int) or item < 1:
            raise BCError(f"candidate_counts[{index}] 必须是正整数：{item!r}")
        counts.append(item)
    eligible = sum(1 for item in counts if item > 1)
    if eligible == 0 or weight == 0.0:
        return tuple(0.0 for _ in counts)
    scale = weight * len(counts) / eligible
    return tuple(scale if item > 1 else 0.0 for item in counts)


def epoch_permutation(decision_count: int, epoch: int) -> tuple[int, ...]:
    """BC 某一 epoch 的固定随机顺序（epoch 0 起；由文本种子派生）。"""
    if isinstance(decision_count, bool) or not isinstance(decision_count, int) or decision_count < 1:
        raise BCError(f"decision_count 必须是正整数：{decision_count!r}")
    if isinstance(epoch, bool) or not isinstance(epoch, int) or epoch < 0:
        raise BCError(f"epoch 必须是非负整数：{epoch!r}")
    rng = random.Random(deterministic_seed(f"{BC_EPOCH_ORDER_SEED_TEXT}:{epoch}"))
    order = list(range(decision_count))
    rng.shuffle(order)
    return tuple(order)


_AUX_SCHEDULE_FIELDS = frozenset(
    {
        "schema_version",
        "purpose",
        "batch_size",
        "decision_count",
        "batch_count",
        "weight_start",
        "weight_formula",
        "weights",
        "order",
        "order_sha256",
        "seed_text",
        "seed",
        "algorithm",
        "binding",
    }
)


def _compose_aux_schedule(decision_count: int) -> dict[str, Any]:
    if isinstance(decision_count, bool) or not isinstance(decision_count, int) or decision_count < 1:
        raise BCError(f"decision_count 必须是正整数：{decision_count!r}")
    rng = random.Random(deterministic_seed(AUX_ORDER_SEED_TEXT))
    order = list(range(decision_count))
    rng.shuffle(order)
    batch_count = (decision_count + BC_BATCH_SIZE - 1) // BC_BATCH_SIZE
    if batch_count == 1:
        weights = [0.0]
    else:
        weights = [
            float(AUX_WEIGHT_START) * (batch_count - 1 - index) / (batch_count - 1)
            for index in range(batch_count)
        ]
    return {
        "schema_version": SCHEDULE_SCHEMA_VERSION,
        "purpose": "auxiliary_imitation_one_pass",
        "batch_size": int(BC_BATCH_SIZE),
        "decision_count": int(decision_count),
        "batch_count": int(batch_count),
        "weight_start": float(AUX_WEIGHT_START),
        "weight_formula": "weight_start * (batch_count - 1 - batch_index) / (batch_count - 1)",
        "weights": weights,
        "order": order,
        "order_sha256": storage.sha256_text(storage.canonical_json(order)),
        "seed_text": AUX_ORDER_SEED_TEXT,
        "seed": deterministic_seed(AUX_ORDER_SEED_TEXT),
        "algorithm": "python random.Random(sha256(seed_text)[:8]).shuffle",
        "binding": (
            "frozen schedule; BC+ and PPO auxiliary imitation must use this exact order / "
            "batch size / per-batch weights"
        ),
    }


def build_aux_schedule(decision_count: int) -> dict[str, Any]:
    """冻结 BC+ / PPO 辅助模仿共用的“一个完整演示 pass”批表（batch 256、权重 0.10→0）。"""
    schedule = _compose_aux_schedule(decision_count)
    validate_aux_schedule(schedule)
    return schedule


def validate_aux_schedule(schedule: Mapping[str, Any]) -> None:
    """按冻结参数重算并逐字段比较；篡改种子 / 顺序 / 权重 / batch size 均拒绝。"""
    if not isinstance(schedule, Mapping):
        raise BCError("辅助模仿批表必须是对象")
    if set(schedule) != _AUX_SCHEDULE_FIELDS:
        raise BCError(
            "辅助模仿批表字段不在冻结闭集："
            f"未知={sorted(set(schedule) - _AUX_SCHEDULE_FIELDS)} "
            f"缺={sorted(_AUX_SCHEDULE_FIELDS - set(schedule))}"
        )
    decision_count = schedule.get("decision_count")
    if isinstance(decision_count, bool) or not isinstance(decision_count, int) or decision_count < 1:
        raise BCError("辅助模仿批表 decision_count 非法")
    expected = _compose_aux_schedule(decision_count)
    for field in sorted(_AUX_SCHEDULE_FIELDS):
        if schedule.get(field) != expected[field]:
            raise BCError(
                f"辅助模仿批表 {field} 与冻结参数的重算结果不一致"
            )


def aux_schedule_batches(schedule: Mapping[str, Any]) -> Iterator[tuple[int, int, float]]:
    """迭代 ``(batch_index, start, end)``；权重从 ``schedule['weights']`` 读。"""
    validate_aux_schedule(schedule)
    batch_size = int(schedule["batch_size"])
    count = int(schedule["decision_count"])
    for index in range(int(schedule["batch_count"])):
        yield index, index * batch_size, min(count, (index + 1) * batch_size)


@dataclass(frozen=True)
class BCRowSchedule:
    """把冻结批表落到某份缓存的 row 集合上（PPO 未来也读同一份 order）。"""

    batch_size: int
    batch_count: int
    order: tuple[int, ...]
    weights: tuple[float, ...]

    def batches(self) -> Iterator[tuple[int, tuple[int, ...], float]]:
        for index in range(self.batch_count):
            start = index * self.batch_size
            end = min(len(self.order), start + self.batch_size)
            yield index, self.order[start:end], self.weights[index]


# ---------------------------------------------------------------------------
# 纯 Python：多数类 / 基线 / 质量读数
# ---------------------------------------------------------------------------


def validate_candidate_mask_bytes(
    payload: bytes | bytearray | memoryview,
    *,
    expected_length: int,
    require_all_legal: bool = True,
    return_values: bool = True,
) -> tuple[bool, ...]:
    """严格校验缓存 ``masks.u8``：每字节只能是 0/1；正式候选要求全 1。

    不做 ``!= 0`` 的静默布尔化：字节 2 等非法值必须拒绝。
    """
    if isinstance(expected_length, bool) or not isinstance(expected_length, int) or expected_length < 0:
        raise BCError(f"expected_length 必须是非负整数：{expected_length!r}")
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise BCError(f"mask 必须是字节序列：{type(payload).__name__}")
    if len(payload) != expected_length:
        raise BCError(
            f"mask 长度 {len(payload)} != {expected_length}"
        )
    values: list[bool] = []
    for index, value in enumerate(payload):
        if value not in (0, 1):
            raise BCError(f"mask[{index}]={value!r} 不是 0/1")
        if require_all_legal and value != 1:
            raise BCError(
                f"mask[{index}]={value} 不是合法候选（PLAY_PHASE 候选遮罩必须全 1）"
            )
        if return_values:
            values.append(bool(value))
    return tuple(values)


def _pick_majority(counter: Mapping[str, int]) -> dict[str, Any]:
    if not counter:
        raise BCError("多数类计数为空")
    best_count = max(int(value) for value in counter.values())
    key = min(key for key, value in counter.items() if int(value) == best_count)
    return {
        "key": str(key),
        "count": int(best_count),
        "total": int(sum(int(value) for value in counter.values())),
    }


class MajorityAccumulator:
    """按 (学习座位, 角色) 统计训练分割的老师规范化动作。"""

    def __init__(self) -> None:
        self.groups: dict[tuple[int, str], Counter[str]] = defaultdict(Counter)
        self.global_counts: Counter[str] = Counter()

    def add(self, info: DecisionInfo) -> None:
        self.add_key(info.learning_seat, info.role, info.teacher_key)

    def add_key(self, learning_seat: int, role: str, teacher_key: str) -> None:
        if learning_seat not in (0, 1, 2):
            raise BCError(f"学习座位必须是 0/1/2：{learning_seat!r}")
        if role not in _GROUP_ROLES:
            raise BCError(f"角色未登记：{role!r}")
        if not isinstance(teacher_key, str) or not teacher_key:
            raise BCError("多数类标签必须是非空 key")
        self.groups[(learning_seat, role)][teacher_key] += 1
        self.global_counts[teacher_key] += 1

    def result(self) -> dict[str, Any]:
        if not self.global_counts:
            raise BCError("训练分割没有老师标签，不能建多数类基线")
        return {
            "schema_version": 1,
            "group_field": "learning_seat:role",
            "groups": {
                f"{seat}:{role}": _pick_majority(counter)
                for (seat, role), counter in sorted(self.groups.items())
            },
            "global": _pick_majority(self.global_counts),
        }


def build_majority(decisions: Sequence[DecisionInfo]) -> dict[str, Any]:
    accumulator = MajorityAccumulator()
    for info in decisions:
        accumulator.add(info)
    return accumulator.result()


def _majority_key(
    majority: Mapping[str, Any], info: DecisionInfo, *, grouped: bool
) -> str:
    if not isinstance(majority, Mapping):
        raise BCError("多数类基线必须是对象")
    if grouped:
        groups = majority.get("groups")
        if not isinstance(groups, Mapping):
            raise BCError("多数类基线缺少 groups")
        row = groups.get(f"{info.learning_seat}:{info.role}")
        if isinstance(row, Mapping) and isinstance(row.get("key"), str):
            return row["key"]
    global_row = majority.get("global")
    if isinstance(global_row, Mapping) and isinstance(global_row.get("key"), str):
        return global_row["key"]
    raise BCError("多数类基线没有可用 key")


def endphase_index(info: DecisionInfo) -> int:
    indices = [
        index for index, kind in enumerate(info.candidate_kinds) if kind == "EndPhase"
    ]
    if len(indices) != 1:
        raise BCError(
            f"PLAY_PHASE 必须恰有一条 EndPhase 候选（实得 {len(indices)}）："
            f"seed={info.game_seed} seq={info.seq}"
        )
    return indices[0]


def majority_prediction(
    info: DecisionInfo, majority: Mapping[str, Any], *, grouped: bool = True
) -> int:
    """多数类基线：命中 key 就选它；该 key 在本问不合法时退回 EndPhase。"""
    key = _majority_key(majority, info, grouped=grouped)
    try:
        return info.candidate_keys.index(key)
    except ValueError:
        return endphase_index(info)


def baseline_predictions(
    decisions: Sequence[DecisionInfo],
    majority: Mapping[str, Any],
    *,
    random_seed_text: str = QUALITY_RANDOM_SEED_TEXT,
) -> dict[str, tuple[int, ...]]:
    rng = random.Random(deterministic_seed(random_seed_text))
    random_legal: list[int] = []
    always_end: list[int] = []
    group_majority: list[int] = []
    global_majority: list[int] = []
    for info in decisions:
        random_legal.append(rng.randrange(info.candidate_count))
        always_end.append(endphase_index(info))
        group_majority.append(majority_prediction(info, majority, grouped=True))
        global_majority.append(majority_prediction(info, majority, grouped=False))
    return {
        "random_legal": tuple(random_legal),
        "always_end": tuple(always_end),
        "group_majority": tuple(group_majority),
        "global_majority": tuple(global_majority),
    }


def _rate(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return numerator / denominator


def _validate_prediction(info: DecisionInfo, index: Any, label: str) -> int:
    if isinstance(index, bool) or not isinstance(index, int):
        raise BCError(f"{label} 预测必须是整数：{index!r}")
    if not 0 <= index < info.candidate_count:
        raise BCError(
            f"{label} 预测越界（非法动作）：{index} / K={info.candidate_count} "
            f"(seed={info.game_seed} seq={info.seq})"
        )
    return index


def quality_metrics(
    decisions: Sequence[DecisionInfo],
    predictions: Sequence[int],
    *,
    majority: Mapping[str, Any],
    hard_checks: Mapping[str, Any] | None = None,
    random_seed_text: str = QUALITY_RANDOM_SEED_TEXT,
) -> dict[str, Any]:
    """BC 质量读数：多候选口径 + 按座位 / 角色 / 角色位置分组 + 平凡基线。"""
    items = tuple(decisions)
    if len(items) != len(predictions):
        raise BCError(
            f"预测数 {len(predictions)} 与决策数 {len(items)} 不一致"
        )
    if not items:
        raise BCError("质量读数没有决策")
    model_predictions = tuple(
        _validate_prediction(info, index, "model")
        for info, index in zip(items, predictions, strict=True)
    )
    baselines = baseline_predictions(
        items, majority, random_seed_text=random_seed_text
    )
    arms: dict[str, tuple[int, ...]] = {"model": model_predictions, **baselines}
    for arm, values in arms.items():
        if len(values) != len(items):
            raise BCError(f"基线 {arm} 的预测数不符")

    multi = tuple(info.candidate_count > 1 for info in items)
    teacher_is_end = tuple(
        info.candidate_kinds[info.teacher_index] == "EndPhase" for info in items
    )
    teacher_targets = tuple(
        info.candidate_targets[info.teacher_index] for info in items
    )
    pred_is_end = {
        arm: tuple(
            info.candidate_kinds[index] == "EndPhase"
            for info, index in zip(items, values, strict=True)
        )
        for arm, values in arms.items()
    }
    pred_targets = {
        arm: tuple(
            info.candidate_targets[index]
            for info, index in zip(items, values, strict=True)
        )
        for arm, values in arms.items()
    }
    teacher_index = tuple(info.teacher_index for info in items)
    arm_correct = {
        arm: tuple(
            value == teacher_index[index]
            for index, value in enumerate(values)
        )
        for arm, values in arms.items()
    }

    def summarize(indices: Sequence[int]) -> dict[str, Any]:
        all_indices = tuple(indices)
        multi_indices = tuple(index for index in all_indices if multi[index])
        multi_count = len(multi_indices)
        single_count = len(all_indices) - multi_count
        correct = sum(1 for index in multi_indices if arm_correct["model"][index])
        baseline_rows = {}
        for arm in ("random_legal", "always_end", "group_majority", "global_majority"):
            count = sum(1 for index in multi_indices if arm_correct[arm][index])
            baseline_rows[arm] = {
                "correct": count,
                "accuracy": _rate(count, multi_count),
            }
        teacher_end_name = sum(1 for index in multi_indices if teacher_is_end[index])
        model_end_name = sum(1 for index in multi_indices if pred_is_end["model"][index])
        teacher_end_all = sum(1 for index in all_indices if teacher_is_end[index])
        model_end_all = sum(1 for index in all_indices if pred_is_end["model"][index])
        target_indices = tuple(
            index for index in multi_indices if teacher_targets[index]
        )
        target_correct = sum(
            1
            for index in target_indices
            if pred_targets["model"][index] == teacher_targets[index]
        )
        return {
            "decisions": len(all_indices),
            "single_decisions": single_count,
            "multi_decisions": multi_count,
            "correct": correct,
            "accuracy": _rate(correct, multi_count),
            "baselines": baseline_rows,
            "endphase": {
                "teacher_count": teacher_end_name,
                "teacher_rate": _rate(teacher_end_name, multi_count),
                "model_count": model_end_name,
                "model_rate": _rate(model_end_name, multi_count),
                "population": "multi_candidate",
            },
            "endphase_all": {
                "teacher_count": teacher_end_all,
                "teacher_rate": _rate(teacher_end_all, len(all_indices)),
                "model_count": model_end_all,
                "model_rate": _rate(model_end_all, len(all_indices)),
                "population": "all_decisions",
            },
            "target_selection": {
                "decisions": len(target_indices),
                "correct": target_correct,
                "accuracy": _rate(target_correct, len(target_indices)),
            },
        }

    all_indices = tuple(range(len(items)))
    groups = {
        "seat": {
            name: summarize(
                [
                    index
                    for index, info in enumerate(items)
                    if info.learning_seat == int(name)
                ]
            )
            for name in _GROUP_SEATS
        },
        "role": {
            name: summarize(
                [
                    index
                    for index, info in enumerate(items)
                    if info.role == name
                ]
            )
            for name in _GROUP_ROLES
        },
        "position": {
            name: summarize(
                [
                    index
                    for index, info in enumerate(items)
                    if info.position == name
                ]
            )
            for name in _GROUP_POSITIONS
        },
    }
    return {
        "schema_version": QUALITY_SCHEMA_VERSION,
        "population": (
            "primary=multi_candidate (K>=2); single candidates counted separately and "
            "excluded from accuracy / endphase / target selection; endphase_all is diagnostic"
        ),
        "decisions_total": len(items),
        "single_decisions": sum(1 for index in all_indices if not multi[index]),
        "multi_decisions": sum(1 for index in all_indices if multi[index]),
        "overall": summarize(all_indices),
        "groups": groups,
        "hard_checks": dict(hard_checks or {}),
    }


def _gate_check(
    name: str, passed: bool, *, observed: Any, required: Any
) -> dict[str, Any]:
    return {
        "name": name,
        "passed": bool(passed),
        "observed": observed,
        "required": required,
    }


def _hard_checks(metrics: Mapping[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    checks: list[dict[str, Any]] = []
    raw = metrics.get("hard_checks")
    hard = raw if isinstance(raw, Mapping) else {}
    passed_all = True
    for key in HARD_CHECK_KEYS:
        value = hard.get(key)
        ok = value == 0 and not isinstance(value, bool)
        passed_all = passed_all and ok
        checks.append(_gate_check(f"hard_{key}", ok, observed=value, required=0))
    return checks, passed_all


def _accuracy(metrics: Mapping[str, Any], arm: str | None = None) -> float | None:
    if arm is None:
        value = metrics.get("accuracy")
    else:
        baselines = metrics.get("baselines")
        if not isinstance(baselines, Mapping):
            return None
        row = baselines.get(arm)
        value = row.get("accuracy") if isinstance(row, Mapping) else None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _group_gate_checks(
    metrics: Mapping[str, Any],
    *,
    group_kind: str,
    group_names: Sequence[str],
    margin: float,
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    groups = metrics.get("groups")
    group_map = groups.get(group_kind) if isinstance(groups, Mapping) else None
    if not isinstance(group_map, Mapping):
        return [
            _gate_check(
                f"{group_kind}_groups_missing", False, observed=None, required="present"
            )
        ]
    for name in group_names:
        row = group_map.get(name)
        if not isinstance(row, Mapping):
            checks.append(
                _gate_check(
                    f"{group_kind}.{name}.present", False, observed=None, required="present"
                )
            )
            continue
        multi = int(row.get("multi_decisions", 0))
        if multi == 0:
            checks.append(
                _gate_check(
                    f"{group_kind}.{name}.multi_decisions", False, observed=0, required=">0"
                )
            )
            continue
        accuracy = _accuracy(row)
        for baseline in ("random_legal", "always_end", "group_majority"):
            baseline_accuracy = _accuracy(row, baseline)
            if accuracy is None or baseline_accuracy is None:
                passed = False
                required = None
                observed = accuracy
            else:
                required = round(baseline_accuracy + margin, 12)
                observed = round(accuracy, 12)
                passed = accuracy + 1e-12 >= baseline_accuracy + margin
            checks.append(
                _gate_check(
                    f"{group_kind}.{name}.accuracy_vs_{baseline}",
                    passed,
                    observed=observed,
                    required=required,
                )
            )
    return checks


def _endphase_gate_check(
    metrics: Mapping[str, Any], *, margin: float
) -> dict[str, Any]:
    overall = metrics.get("overall")
    row = overall.get("endphase") if isinstance(overall, Mapping) else None
    if not isinstance(row, Mapping):
        return _gate_check("overall_endphase_present", False, observed=None, required="present")
    teacher = row.get("teacher_rate")
    model = row.get("model_rate")
    if not isinstance(teacher, (int, float)) or not isinstance(model, (int, float)):
        return _gate_check("overall_endphase_data", False, observed=model, required=teacher)
    required = round(float(teacher) + margin, 12)
    passed = float(model) <= float(teacher) + margin + 1e-12
    return _gate_check(
        "overall_endphase_vs_teacher",
        passed,
        observed=round(float(model), 12),
        required=required,
    )


def bc_quality_gate(
    metrics: Mapping[str, Any],
    *,
    margin: float = BC_MIN_MARGIN,
    endphase_margin: float = END_PHASE_MARGIN,
) -> dict[str, Any]:
    checks, _hard_ok = _hard_checks(metrics)
    overall = metrics.get("overall")
    if not isinstance(overall, Mapping):
        raise BCError("质量读数缺少 overall")
    accuracy = _accuracy(overall)
    if accuracy is None:
        checks.append(
            _gate_check("overall_multi_decisions", False, observed=0, required=">0")
        )
    else:
        checks.append(
            _gate_check(
                "overall_multi_decisions",
                int(overall.get("multi_decisions", 0)) > 0,
                observed=int(overall.get("multi_decisions", 0)),
                required=">0",
            )
        )
    for baseline in ("random_legal", "always_end", "group_majority"):
        baseline_accuracy = _accuracy(overall, baseline)
        if accuracy is None or baseline_accuracy is None:
            checks.append(
                _gate_check(
                    f"overall_accuracy_vs_{baseline}",
                    False,
                    observed=accuracy,
                    required=None,
                )
            )
        else:
            checks.append(
                _gate_check(
                    f"overall_accuracy_vs_{baseline}",
                    accuracy + 1e-12 >= baseline_accuracy + margin,
                    observed=round(accuracy, 12),
                    required=round(baseline_accuracy + margin, 12),
                )
            )
    checks.extend(
        _group_gate_checks(
            metrics, group_kind="seat", group_names=_GROUP_SEATS, margin=0.0
        )
    )
    checks.extend(
        _group_gate_checks(
            metrics, group_kind="role", group_names=_GROUP_ROLES, margin=0.0
        )
    )
    checks.append(_endphase_gate_check(metrics, margin=endphase_margin))
    return {
        "name": "bc_quality_gate",
        "passed": all(item["passed"] for item in checks),
        "checks": checks,
        "margin_pp": margin * 100.0,
        "endphase_margin_pp": endphase_margin * 100.0,
    }


def bc_plus_quality_gate(
    metrics: Mapping[str, Any], *, endphase_margin: float = END_PHASE_MARGIN
) -> dict[str, Any]:
    checks, _hard_ok = _hard_checks(metrics)
    overall = metrics.get("overall")
    if not isinstance(overall, Mapping):
        raise BCError("质量读数缺少 overall")
    accuracy = _accuracy(overall)
    for baseline in ("random_legal", "always_end"):
        baseline_accuracy = _accuracy(overall, baseline)
        if accuracy is None or baseline_accuracy is None:
            checks.append(
                _gate_check(
                    f"overall_accuracy_vs_{baseline}",
                    False,
                    observed=accuracy,
                    required=None,
                )
            )
        else:
            checks.append(
                _gate_check(
                    f"overall_accuracy_vs_{baseline}",
                    accuracy > baseline_accuracy + 1e-12,
                    observed=round(accuracy, 12),
                    required=round(baseline_accuracy, 12),
                )
            )
    checks.append(_endphase_gate_check(metrics, margin=endphase_margin))
    return {
        "name": "bc_plus_quality_gate",
        "passed": all(item["passed"] for item in checks),
        "checks": checks,
        "endphase_margin_pp": endphase_margin * 100.0,
        "note": (
            "BC+ 只要求硬门 + 优于随机合法 / 总是结束 + EndPhase 不高于老师 +5pp；"
            "不要求 BC 的 5pp / 多数类门槛"
        ),
    }


# ---------------------------------------------------------------------------
# 纯 Python：配对参照 / guardrail
# ---------------------------------------------------------------------------


def outcome_to_win_indicator(outcome: Any) -> int:
    """胜=1；负 / 合法平局=0；错误 / 未终局 / 未知一律抛错（错误不是平局）。"""
    if outcome == "win":
        return 1
    if outcome in {"loss", "draw"}:
        return 0
    raise BCError(f"终局结果非法，不能当平局：{outcome!r}")


def percentile(sorted_values: Sequence[float], probability: float) -> float:
    if not sorted_values:
        raise BCError("percentile 的样本为空")
    if not 0.0 <= probability <= 1.0:
        raise BCError(f"probability 越界：{probability!r}")
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    position = (len(sorted_values) - 1) * probability
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return float(sorted_values[lower])
    fraction = position - lower
    return float(sorted_values[lower]) * (1.0 - fraction) + float(
        sorted_values[upper]
    ) * fraction


def paired_difference_summary(
    left: Sequence[int],
    right: Sequence[int],
    *,
    resamples: int = PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = PAIRED_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """逐副配对差 ``left - right``（百分点）与双侧 95% percentile bootstrap 区间。"""
    if not isinstance(resamples, int) or isinstance(resamples, bool) or resamples < 1:
        raise BCError(f"resamples 必须是正整数：{resamples!r}")
    if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
        raise BCError(f"seed 必须是非负整数：{seed!r}")
    if len(left) != len(right):
        raise BCError(f"配对样本长度不一致：{len(left)} / {len(right)}")
    if not left:
        raise BCError("配对样本为空")
    differences = tuple(
        _require_flag(a, "left") - _require_flag(b, "right")
        for a, b in zip(left, right, strict=True)
    )
    n = len(differences)
    observed = sum(differences) / n * 100.0
    rng = random.Random(seed)
    estimates: list[float] = []
    for _ in range(resamples):
        total = 0
        for _ in range(n):
            total += differences[rng.randrange(n)]
        estimates.append(total / n * 100.0)
    estimates.sort()
    lower = percentile(estimates, 0.025)
    upper = percentile(estimates, 0.975)
    return {
        "n": n,
        "mean_pp": observed,
        "ci95_pp": [lower, upper],
        "method": "paired percentile bootstrap (linear interpolation)",
        "resamples": resamples,
        "seed": seed,
    }


def guardrail_decision(summary: Mapping[str, Any]) -> dict[str, Any]:
    """BC+ 控制 guardrail（不是非劣检验）；输入 = BC+ − BC 的配对差摘要。"""
    mean_pp = summary.get("mean_pp")
    ci = summary.get("ci95_pp")
    if not isinstance(mean_pp, (int, float)) or not isinstance(ci, Sequence) or len(ci) != 2:
        raise BCError("guardrail summary 缺少 mean_pp / ci95_pp")
    upper = ci[1]
    if not isinstance(upper, (int, float)):
        raise BCError("guardrail 区间上界不是数值")
    triggered = float(mean_pp) <= GUARDRAIL_TRIGGER_PP and float(upper) < 0.0
    if triggered:
        status = "guardrail_triggered"
    elif float(mean_pp) < 0.0:
        status = "control_weak"
    else:
        status = "not_triggered"
    return {
        "status": status,
        "triggered": triggered,
        "mean_pp": float(mean_pp),
        "ci95_upper_pp": float(upper),
        "threshold_pp": GUARDRAIL_TRIGGER_PP,
        "note": (
            "BC+ 比 BC 低 ≥2pp 且双侧 95% 上界 <0 ⇒ 触发，停，不进入票 04；"
            "点估计偏低但未触发 ⇒ 控制偏弱，交用户裁定；不是非劣检验"
        ),
    }


def _mean_pp(values: Sequence[int]) -> float:
    if not values:
        raise BCError("分组为空")
    return sum(values) / len(values) * 100.0


def reference_summary(
    rows: Sequence[Mapping[str, Any]],
    *,
    resamples: int = PAIRED_BOOTSTRAP_RESAMPLES,
    seed: int = PAIRED_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """1,000 副 BC / BC+ 配对参照的汇总：三组差、guardrail、角色分组。"""
    if not rows:
        raise BCError("配对参照没有 deal")
    arms = ("v16", "bc", "bc_plus")
    indicators: dict[str, list[int]] = {arm: [] for arm in arms}
    for index, row in enumerate(rows):
        for arm in arms:
            if arm not in row:
                raise BCError(f"deal {index} 缺少 {arm} 的结果")
            indicators[arm].append(outcome_to_win_indicator(row[arm]))
    comparisons = {
        "bc_minus_v16": paired_difference_summary(
            indicators["bc"], indicators["v16"], resamples=resamples, seed=seed
        ),
        "bc_plus_minus_v16": paired_difference_summary(
            indicators["bc_plus"], indicators["v16"], resamples=resamples, seed=seed
        ),
        "bc_plus_minus_bc": paired_difference_summary(
            indicators["bc_plus"], indicators["bc"], resamples=resamples, seed=seed
        ),
    }
    guardrail = guardrail_decision(comparisons["bc_plus_minus_bc"])
    groups: dict[str, Any] = {}
    for field in ("role", "position"):
        members: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        for row in rows:
            value = row.get(field)
            if not isinstance(value, str) or not value:
                raise BCError(f"配对参照行缺少 {field}")
            members[value].append(row)
        groups[field] = {
            name: {
                "n": len(group),
                "bc_minus_v16_pp": _mean_pp(
                    [
                        outcome_to_win_indicator(row["bc"])
                        - outcome_to_win_indicator(row["v16"])
                        for row in group
                    ]
                ),
                "bc_plus_minus_v16_pp": _mean_pp(
                    [
                        outcome_to_win_indicator(row["bc_plus"])
                        - outcome_to_win_indicator(row["v16"])
                        for row in group
                    ]
                ),
                "bc_plus_minus_bc_pp": _mean_pp(
                    [
                        outcome_to_win_indicator(row["bc_plus"])
                        - outcome_to_win_indicator(row["bc"])
                        for row in group
                    ]
                ),
            }
            for name, group in sorted(members.items())
        }
    outcome_counts = {
        arm: dict(
            sorted(
                Counter(str(row[arm]) for row in rows).items()
            )
        )
        for arm in arms
    }
    return {
        "schema_version": REFERENCE_SCHEMA_VERSION,
        "n_deals": len(rows),
        "comparisons": comparisons,
        "guardrail": guardrail,
        "groups": groups,
        "outcome_counts": outcome_counts,
    }


# ---------------------------------------------------------------------------
# 纯 Python：split 事件流（调用方负责先验证 manifest / 文件）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SplitEvent:
    kind: str
    game: GameRecordInfo
    decision: DecisionInfo | None = None
    record: Mapping[str, Any] | None = None


def iter_split_events(
    collection_dir: str | os.PathLike[str],
    manifest: Mapping[str, Any],
    split: str,
) -> Iterator[SplitEvent]:
    """按片顺序读一个 split 的 JSONL，校验记录顺序、老师映射与片级计数。"""
    if split not in BC_SPLIT_NAMES:
        raise BCError(f"未知 split：{split!r}")
    base = Path(collection_dir)
    policy = collection_same_face_policy(manifest)
    plan = build_collection_plan(shard_games=int(manifest["shard_games"]))
    split_plan = plan.splits[split]
    manifest_split = manifest["splits"][split]
    entries = manifest_split["shards"]
    if len(entries) != len(split_plan.shards):
        raise BCError(f"split {split} 的分片数与计划不符")
    for entry, expected_shard in zip(entries, split_plan.shards, strict=True):
        if entry["path"] != expected_shard.path:
            raise BCError(f"split {split} 分片路径不符：{entry['path']!r}")
        path = base / entry["path"]
        expected_games = iter(expected_shard.games)
        current_game: GameRecordInfo | None = None
        decision_index = 0
        games_seen = 0
        decisions_seen = 0
        candidates_seen = 0
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    raise BCError(f"{path}:{line_number} 空行")
                try:
                    record = json.loads(line)
                except ValueError as error:
                    raise BCError(f"{path}:{line_number} 不是合法 JSON：{error}") from error
                if not isinstance(record, Mapping):
                    raise BCError(f"{path}:{line_number} 记录必须是对象")
                kind = record.get("kind")
                if kind == "bc_game":
                    if current_game is not None and (
                        decision_index != current_game.learning_decisions
                    ):
                        raise BCError(
                            f"{path}:{line_number} 上一局学习决策数 {decision_index} "
                            f"!= 记录 {current_game.learning_decisions}"
                        )
                    expected = next(expected_games, None)
                    if expected is None:
                        raise BCError(f"{path}:{line_number} 多出一局")
                    info = validate_game_record(record)
                    if (
                        info.game_seed != expected.seed
                        or info.game_index != expected.game_index
                        or info.split != expected.split
                        or info.split_index != expected.split_index
                        or info.learning_seat != expected.learning_seat
                    ):
                        raise BCError(
                            f"{path}:{line_number} bc_game 与计划局面不符："
                            f"seed={info.game_seed} index={info.game_index}"
                        )
                    current_game = info
                    decision_index = 0
                    games_seen += 1
                    yield SplitEvent(kind="game", game=info)
                elif kind == "bc_decision":
                    if current_game is None:
                        raise BCError(f"{path}:{line_number} 决策出现在局记录之前")
                    info = validate_decision_record(
                        record, expected_same_face_policy=policy
                    )
                    if (
                        info.game_seed != current_game.game_seed
                        or info.game_index != current_game.game_index
                        or info.split != current_game.split
                        or info.split_index != current_game.split_index
                        or info.learning_seat != current_game.learning_seat
                        or info.role != current_game.role
                        or info.position != current_game.position
                    ):
                        raise BCError(
                            f"{path}:{line_number} bc_decision 与当前局不一致："
                            f"seed={info.game_seed} index={info.game_index}"
                        )
                    if info.decision_index != decision_index:
                        raise BCError(
                            f"{path}:{line_number} decision_index={info.decision_index} "
                            f"!= {decision_index}"
                        )
                    decision_index += 1
                    decisions_seen += 1
                    candidates_seen += info.candidate_count
                    yield SplitEvent(
                        kind="decision", game=current_game, decision=info, record=record
                    )
                else:
                    raise BCError(f"{path}:{line_number} 未知记录 kind：{kind!r}")
        if current_game is not None and decision_index != current_game.learning_decisions:
            raise BCError(
                f"{path} 末局学习决策数 {decision_index} != 记录 "
                f"{current_game.learning_decisions}"
            )
        if next(expected_games, None) is not None:
            raise BCError(f"{path} 缺少计划内的局")
        if (
            games_seen != int(entry["games"])
            or decisions_seen != int(entry["decisions"])
            or candidates_seen != int(entry["candidates"])
        ):
            raise BCError(
                f"{path} 片级计数不符：games={games_seen} decisions={decisions_seen} "
                f"candidates={candidates_seen} / manifest={entry['games']}/"
                f"{entry['decisions']}/{entry['candidates']}"
            )


# ---------------------------------------------------------------------------
# NumPy 延迟加载
# ---------------------------------------------------------------------------


def configure_single_thread() -> None:
    """在 NumPy 首次 import 前固定 BLAS / OpenMP 线程为 1。"""
    for key in (
        "OPENBLAS_NUM_THREADS",
        "OMP_NUM_THREADS",
        "MKL_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
    ):
        os.environ[key] = "1"


def _numpy() -> Any:
    if "numpy" not in sys.modules:
        configure_single_thread()
    import numpy as np

    return np


# remainder implemented below


# ---------------------------------------------------------------------------
# 特征缓存（顺序文件写入 + 有界 pread 行读取）
# ---------------------------------------------------------------------------


_CACHE_DTYPES = {
    "states": "float32",
    "actions": "float32",
    "offsets": "int64",
    "masks": "uint8",
    "chosen": "int64",
}


def _verify_split_files(
    collection_dir: str | os.PathLike[str], manifest: Mapping[str, Any], split: str
) -> None:
    base = Path(collection_dir)
    for shard in manifest["splits"][split]["shards"]:
        path = base / shard["path"]
        if not path.is_file():
            raise BCError(f"采集分片缺失：{path}")
        if path.stat().st_size != int(shard["bytes"]):
            raise BCError(f"采集分片字节数不符：{path}")
        if storage.sha256_file(path) != shard["sha256"]:
            raise BCError(f"采集分片 sha 不符：{path}")


def _cache_file_entry(path: Path, *, dtype: str, shape: Sequence[int]) -> dict[str, Any]:
    return {
        "path": path.name,
        "dtype": dtype,
        "shape": [int(value) for value in shape],
        "bytes": path.stat().st_size,
        "sha256": storage.sha256_file(path),
    }


def _validate_cache_manifest(manifest: Mapping[str, Any]) -> None:
    if not isinstance(manifest, Mapping):
        raise BCError("缓存 manifest 必须是对象")
    if manifest.get("kind") != "bc_feature_cache":
        raise BCError(f"缓存 manifest.kind 不符：{manifest.get('kind')!r}")
    if manifest.get("schema_version") != CACHE_SCHEMA_VERSION:
        raise BCError("缓存 manifest schema 版本不符")
    if manifest.get("status") != "complete":
        raise BCError(f"缓存 manifest 不是完成态：{manifest.get('status')!r}")
    rows = manifest.get("rows")
    candidates = manifest.get("candidates")
    if isinstance(rows, bool) or not isinstance(rows, int) or rows < 1:
        raise BCError("缓存 manifest rows 非法")
    if isinstance(candidates, bool) or not isinstance(candidates, int) or candidates < 1:
        raise BCError("缓存 manifest candidates 非法")
    feature = manifest.get("feature")
    if not isinstance(feature, Mapping):
        raise BCError("缓存 manifest.feature 缺失")
    if feature.get("encoder_sha256") != FEATURE_ENCODER_SHA:
        raise BCError("缓存绑定的特征编码器 sha 不是当前编码器")
    if feature.get("schema_sha256") != FEATURE_SCHEMA_SHA:
        raise BCError("缓存绑定的特征 schema sha 不是当前 schema")
    if feature.get("state_dim") != STATE_FEATURE_DIM or feature.get("action_dim") != ACTION_FEATURE_DIM:
        raise BCError("缓存特征维度不是当前编码器")
    files = manifest.get("files")
    if not isinstance(files, Mapping):
        raise BCError("缓存 manifest.files 缺失")
    expected_shapes = {
        "states": [rows, STATE_FEATURE_DIM],
        "actions": [candidates, ACTION_FEATURE_DIM],
        "offsets": [rows + 1],
        "masks": [candidates],
        "chosen": [rows],
    }
    for name, shape in expected_shapes.items():
        entry = files.get(name)
        if not isinstance(entry, Mapping):
            raise BCError(f"缓存缺文件条目 {name}")
        if list(entry.get("shape") or ()) != shape:
            raise BCError(f"缓存 {name} 形状不符：{entry.get('shape')!r} != {shape}")
        if entry.get("dtype") != _CACHE_DTYPES[name]:
            raise BCError(f"缓存 {name} dtype 不符")
        if not isinstance(entry.get("sha256"), str) or len(entry["sha256"]) != 64:
            raise BCError(f"缓存 {name} sha256 缺失 / 非法")
        if isinstance(entry.get("bytes"), bool) or not isinstance(entry.get("bytes"), int):
            raise BCError(f"缓存 {name} bytes 非法")
    source = manifest.get("source")
    if not isinstance(source, Mapping):
        raise BCError("缓存 source 缺失")
    if not isinstance(source.get("collection_manifest_sha256"), str):
        raise BCError("缓存 source.collection_manifest_sha256 缺失")
    if not isinstance(source.get("split_seed_sha256"), str):
        raise BCError("缓存 source.split_seed_sha256 缺失")
    labels = manifest.get("labels")
    if manifest.get("split") == "train":
        if not isinstance(labels, Mapping) or not isinstance(labels.get("sha256"), str):
            raise BCError("train 缓存缺多数类 labels 条目")
    elif labels is not None:
        raise BCError("val 缓存不应带 labels")


class FeatureCache:
    """有界缓存读取：只把 offsets / chosen / masks 元数据读入内存，行数据用 pread。

    不把 3.18 GiB 状态文件整份 ``mmap`` 进来，避免随机训练时页面缓存把 RSS 推到 worker /
    parent 上限以上。
    """

    def __init__(self, directory: str | os.PathLike[str], manifest: Mapping[str, Any]) -> None:
        np = _numpy()
        _validate_cache_manifest(manifest)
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
        self._state_dtype = np.dtype(files["states"]["dtype"])
        self._action_dtype = np.dtype(files["actions"]["dtype"])
        self._state_row_bytes = self._state_dim * self._state_dtype.itemsize
        self._action_row_bytes = self._action_dim * self._action_dtype.itemsize
        offsets = np.fromfile(
            self.directory / files["offsets"]["path"],
            dtype=np.dtype(files["offsets"]["dtype"]),
            count=self.rows + 1,
        )
        if offsets.shape != (self.rows + 1,):
            raise BCError("缓存 offsets 行数不符")
        if int(offsets[0]) != 0 or int(offsets[-1]) != self.candidates:
            raise BCError("缓存 offsets 端点不符")
        if bool(np.any(offsets[1:] < offsets[:-1])):
            raise BCError("缓存 offsets 不是单调不减")
        self.offsets = offsets
        chosen = np.fromfile(
            self.directory / files["chosen"]["path"],
            dtype=np.dtype(files["chosen"]["dtype"]),
            count=self.rows,
        )
        if chosen.shape != (self.rows,):
            raise BCError("缓存 chosen 行数不符")
        self.chosen = chosen
        mask_payload = (self.directory / files["masks"]["path"]).read_bytes()
        validate_candidate_mask_bytes(
            mask_payload,
            expected_length=self.candidates,
            require_all_legal=True,
            return_values=False,
        )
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

    def __enter__(self) -> "FeatureCache":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def __del__(self) -> None:  # pragma: no cover - 进程退出兜底
        try:
            self.close()
        except Exception:
            pass

    def _pread_exact(self, fd: int, length: int, offset: int) -> bytes:
        chunks: list[bytes] = []
        remaining = length
        cursor = offset
        while remaining > 0:
            chunk = os.pread(fd, remaining, cursor)
            if not chunk:
                raise BCError(
                    f"缓存文件提前结束：offset={offset} need={length} "
                    f"read={length - remaining}"
                )
            chunks.append(chunk)
            remaining -= len(chunk)
            cursor += len(chunk)
        return b"".join(chunks)

    def batch(self, rows: Sequence[int]) -> dict[str, Any]:
        np = self._np
        if self._states_fd is None or self._actions_fd is None:
            raise BCError("缓存已关闭")
        indices = np.asarray(rows, dtype=np.int64)
        if indices.ndim != 1 or indices.size == 0:
            raise BCError("缓存 batch 的 rows 必须是非空一维")
        if bool(np.any(indices < 0)) or bool(np.any(indices >= self.rows)):
            raise BCError("缓存 batch 的 row 下标越界")
        counts = self.offsets[indices + 1] - self.offsets[indices]
        if bool(np.any(counts < 1)):
            raise BCError("缓存中出现空候选行")
        max_count = int(np.max(counts))
        batch = len(indices)
        states = np.empty((batch, self._state_dim), dtype=np.float64)
        actions = np.zeros(
            (batch, max_count, self._action_dim), dtype=np.float64
        )
        mask = np.zeros((batch, max_count), dtype=bool)
        chosen = np.asarray(self.chosen[indices], dtype=np.int64)
        for position, row in enumerate(indices):
            row_int = int(row)
            start = int(self.offsets[row_int])
            end = int(self.offsets[row_int + 1])
            k = end - start
            if k < 1:
                raise BCError("缓存中出现空候选行")
            raw_state = self._pread_exact(
                self._states_fd,
                self._state_row_bytes,
                row_int * self._state_row_bytes,
            )
            states[position, :] = np.frombuffer(
                raw_state, dtype=self._state_dtype
            )
            raw_actions = self._pread_exact(
                self._actions_fd,
                k * self._action_row_bytes,
                start * self._action_row_bytes,
            )
            actions[position, :k, :] = np.frombuffer(
                raw_actions, dtype=self._action_dtype
            ).reshape(k, self._action_dim)
            mask[position, :k] = True
        if bool(np.any(chosen < 0)) or bool(np.any(chosen >= counts)):
            raise BCError("缓存 chosen 越界")
        return {
            "rows": indices,
            "states": states,
            "actions": actions,
            "mask": mask,
            "chosen": chosen,
            "counts": counts,
        }


def load_feature_cache(
    cache_dir: str | os.PathLike[str],
    *,
    verify: bool = True,
    expected_collection_manifest_sha256: str | None = None,
    expected_split_seed_sha256: str | None = None,
) -> FeatureCache:
    path = Path(cache_dir)
    manifest_path = path / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise BCError(f"读不到 / 解析不了缓存 manifest：{manifest_path}：{error}") from error
    _validate_cache_manifest(manifest)
    source = manifest["source"]
    if (
        expected_collection_manifest_sha256 is not None
        and source.get("collection_manifest_sha256") != expected_collection_manifest_sha256
    ):
        raise BCError("缓存绑定的采集 manifest sha 不符")
    if (
        expected_split_seed_sha256 is not None
        and source.get("split_seed_sha256") != expected_split_seed_sha256
    ):
        raise BCError("缓存绑定的 split seed sha 不符")
    for name, entry in manifest["files"].items():
        file_path = path / entry["path"]
        if not file_path.is_file():
            raise BCError(f"缓存文件缺失：{file_path}")
        if file_path.stat().st_size != int(entry["bytes"]):
            raise BCError(f"缓存文件字节数不符：{file_path}")
        if verify and storage.sha256_file(file_path) != entry["sha256"]:
            raise BCError(f"缓存文件 sha 不符：{file_path}")
    return FeatureCache(path, manifest)


def _read_json(path: Path, label: str) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise BCError(f"读不到 / 解析不了{label}：{path}：{error}") from error
    if not isinstance(payload, dict):
        raise BCError(f"{label}必须是对象：{path}")
    return payload


def load_labels(labels_path: str | os.PathLike[str], *, expected_sha256: str | None = None) -> dict[str, Any]:
    path = Path(labels_path)
    if expected_sha256 is not None:
        if not path.is_file():
            raise BCError(f"多数类 labels 文件缺失：{path}")
        if storage.sha256_file(path) != expected_sha256:
            raise BCError(f"多数类 labels 文件 sha 不符：{path}")
    payload = _read_json(path, "多数类 labels")
    if payload.get("schema_version") != 1:
        raise BCError("多数类 labels schema 版本不符")
    if not isinstance(payload.get("groups"), Mapping) or not isinstance(payload.get("global"), Mapping):
        raise BCError("多数类 labels 缺少 groups / global")
    return payload


def _load_train_majority(
    run_dir: Path, collection_manifest: Mapping[str, Any]
) -> dict[str, Any]:
    train_cache = run_dir / "cache" / "train"
    manifest = _read_json(train_cache / "manifest.json", "train 缓存 manifest")
    _validate_cache_manifest(manifest)
    collection_sha = storage.sha256_file(run_dir / "collection" / "manifest.json")
    if manifest["source"]["collection_manifest_sha256"] != collection_sha:
        raise BCError("train 缓存绑定的采集 manifest sha 不符")
    if manifest["source"]["split_seed_sha256"] != collection_manifest["splits"]["train"]["seed_sha256"]:
        raise BCError("train 缓存绑定的 split seed sha 不符")
    labels_entry = manifest.get("labels")
    if not isinstance(labels_entry, Mapping):
        raise BCError("train 缓存缺少 labels 条目")
    labels_path = train_cache / labels_entry["path"]
    if labels_path.stat().st_size != int(labels_entry["bytes"]):
        raise BCError("多数类 labels 文件字节数不符")
    return load_labels(labels_path, expected_sha256=labels_entry["sha256"])


def _fsync_bytes(path: Path, payload: bytes) -> None:
    with path.open("wb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())


def _build_feature_cache(
    collection_dir: str | os.PathLike[str],
    run_dir: str | os.PathLike[str],
    manifest: Mapping[str, Any],
    split: str,
    *,
    on_progress: Callable[[int], None] | None = None,
    verify: bool = True,
) -> dict[str, Any]:
    np = _numpy()
    if split not in ("train", "val"):
        raise BCError(f"特征缓存只建 train / val：{split!r}")
    if verify:
        _verify_split_files(collection_dir, manifest, split)
    collection = Path(collection_dir)
    run_path = Path(run_dir)
    rows = int(manifest["splits"][split]["decisions"])
    candidates = int(manifest["splits"][split]["candidates"])
    if rows < 1 or candidates < 1:
        raise BCError(f"split {split} 没有决策，不能建缓存")
    cache_root = run_path / "cache"
    final_dir = cache_root / split
    if final_dir.exists():
        raise BCError(f"缓存目录已存在，拒绝覆盖：{final_dir}")
    cache_root.mkdir(parents=True, exist_ok=True)
    before = storage.require_free_space(
        run_path, storage.CACHE_MIN_FREE_BYTES, label=f"{split} 特征缓存"
    )
    temp_dir = Path(tempfile.mkdtemp(prefix=f".{split}.tmp-", dir=cache_root))
    started = time.perf_counter()
    try:
        offsets = np.empty(rows + 1, dtype=np.int64)
        chosen = np.empty(rows, dtype=np.int64)
        accumulator = MajorityAccumulator() if split == "train" else None
        row = 0
        cursor = 0
        with (temp_dir / "states.f32").open("wb", buffering=1024 * 1024) as states_handle, (
            temp_dir / "actions.f32"
        ).open("wb", buffering=1024 * 1024) as actions_handle:
            for event in iter_split_events(collection, manifest, split):
                if event.kind != "decision":
                    continue
                if row >= rows:
                    raise BCError(f"split {split} 决策数超过 manifest")
                info = event.decision
                record = event.record
                if info is None or record is None:
                    raise BCError("split event 缺 decision / record")
                snapshot = record["snapshot"]
                candidate_rows = snapshot["body"]["candidates"]
                if len(candidate_rows) != info.candidate_count:
                    raise BCError("快照候选数与 DecisionInfo 不一致")
                state = np.asarray(
                    encode_state_features(snapshot), dtype=np.float32
                )
                features = np.asarray(
                    [
                        encode_action_features(candidate)
                        for candidate in candidate_rows
                    ],
                    dtype=np.float32,
                )
                k = len(features)
                if cursor + k > candidates:
                    raise BCError(f"split {split} 候选数超过 manifest")
                states_handle.write(state.tobytes())
                actions_handle.write(features.tobytes())
                offsets[row] = cursor
                chosen[row] = info.teacher_index
                if accumulator is not None:
                    accumulator.add(info)
                cursor += k
                row += 1
                if on_progress is not None and row % 5_000 == 0:
                    on_progress(row)
            states_handle.flush()
            os.fsync(states_handle.fileno())
            actions_handle.flush()
            os.fsync(actions_handle.fileno())
        offsets[rows] = cursor
        if row != rows or cursor != candidates:
            raise BCError(
                f"缓存计数不符：rows={row}/{rows} candidates={cursor}/{candidates}"
            )
        _fsync_bytes(temp_dir / "offsets.i64", offsets.astype("<i8").tobytes())
        _fsync_bytes(temp_dir / "chosen.i64", chosen.astype("<i8").tobytes())
        _fsync_bytes(temp_dir / "masks.u8", b"\x01" * candidates)
        expected_sizes = {
            "states.f32": rows * STATE_FEATURE_DIM * 4,
            "actions.f32": candidates * ACTION_FEATURE_DIM * 4,
            "offsets.i64": (rows + 1) * 8,
            "chosen.i64": rows * 8,
            "masks.u8": candidates,
        }
        for name, expected_size in expected_sizes.items():
            actual_size = (temp_dir / name).stat().st_size
            if actual_size != expected_size:
                raise BCError(
                    f"缓存文件 {name} 大小 {actual_size} != {expected_size}"
                )
        file_entries = {
            "states": _cache_file_entry(
                temp_dir / "states.f32",
                dtype=_CACHE_DTYPES["states"],
                shape=(rows, STATE_FEATURE_DIM),
            ),
            "actions": _cache_file_entry(
                temp_dir / "actions.f32",
                dtype=_CACHE_DTYPES["actions"],
                shape=(candidates, ACTION_FEATURE_DIM),
            ),
            "offsets": _cache_file_entry(
                temp_dir / "offsets.i64",
                dtype=_CACHE_DTYPES["offsets"],
                shape=(rows + 1,),
            ),
            "masks": _cache_file_entry(
                temp_dir / "masks.u8",
                dtype=_CACHE_DTYPES["masks"],
                shape=(candidates,),
            ),
            "chosen": _cache_file_entry(
                temp_dir / "chosen.i64",
                dtype=_CACHE_DTYPES["chosen"],
                shape=(rows,),
            ),
        }
        labels_entry: dict[str, Any] | None = None
        if accumulator is not None:
            labels = accumulator.result()
            labels_path = temp_dir / "labels.json"
            storage.atomic_write_json(labels_path, labels)
            labels_entry = {
                "path": labels_path.name,
                "bytes": labels_path.stat().st_size,
                "sha256": storage.sha256_file(labels_path),
                "schema_version": labels["schema_version"],
            }
        after = storage.filesystem_identity(run_path)
        cache_manifest = {
            "kind": "bc_feature_cache",
            "schema_version": CACHE_SCHEMA_VERSION,
            "status": "complete",
            "split": split,
            "rows": rows,
            "candidates": candidates,
            "feature": {
                "state_dim": STATE_FEATURE_DIM,
                "action_dim": ACTION_FEATURE_DIM,
                "encoder_sha256": FEATURE_ENCODER_SHA,
                "schema_sha256": FEATURE_SCHEMA_SHA,
            },
            "source": {
                "collection_manifest_sha256": storage.sha256_file(
                    collection / "manifest.json"
                ),
                "split_seed_sha256": manifest["splits"][split]["seed_sha256"],
                "split_games": manifest["splits"][split]["games"],
                "shards": [
                    {"path": shard["path"], "sha256": shard["sha256"]}
                    for shard in manifest["splits"][split]["shards"]
                ],
            },
            "files": file_entries,
            "labels": labels_entry,
            "binding": (
                "collection_manifest_sha256 + split_seed_sha256 + shard sha + "
                "feature encoder/schema sha; mismatch rejects"
            ),
            "code": storage.git_state(),
            "environment": storage.environment_summary({"mode": "bc_feature_cache"}),
            "storage": {"start": before, "end": after},
            "elapsed_seconds": round(time.perf_counter() - started, 6),
            "peak_rss_mib": storage.peak_rss_mib(),
            "built_utc": storage.now_iso(),
        }
        _validate_cache_manifest(cache_manifest)
        storage.atomic_write_json(temp_dir / "manifest.json", cache_manifest)
        if final_dir.exists():
            raise BCError(f"缓存目录在构建期间出现，拒绝覆盖：{final_dir}")
        os.replace(temp_dir, final_dir)
        return cache_manifest
    except BaseException:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def build_feature_caches(
    run_dir: str | os.PathLike[str],
    *,
    collection_manifest: Mapping[str, Any] | None = None,
    allow_rerun: bool = False,
    rerun_reason: str | None = None,
    ledger_root: str | os.PathLike[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """建 train / val 两个缓存；阶段受执行账本与预算 / 内存 guard 保护。"""
    run_path = Path(run_dir)
    collection = run_path / "collection"
    manifest = (
        dict(collection_manifest)
        if collection_manifest is not None
        else load_collection_manifest(collection)
    )
    validate_collection_manifest(manifest)
    policy = _model_side_same_face_policy(manifest, stage="build-cache")
    targets = [run_path / "cache" / split for split in ("train", "val")]
    for target in targets:
        if target.exists():
            raise BCError(f"缓存目录已存在，拒绝覆盖：{target}")
    collection_sha = storage.sha256_file(collection / "manifest.json")
    identity = {
        "collection_manifest_sha256": collection_sha,
        "feature_encoder_sha256": FEATURE_ENCODER_SHA,
        "feature_schema_sha256": FEATURE_SCHEMA_SHA,
        "splits": ["train", "val"],
    }
    ledger = storage.ExecutionLedger(ledger_root)
    planned_seconds = storage.TICKET03_STAGE_PLANS["build-cache"]
    cap_seconds = storage.TICKET03_STAGE_CAPS["build-cache"]
    handle = ledger.begin(
        identity=identity,
        stage="build-cache",
        run_name=run_path.name,
        run_dir=run_path,
        planned_seconds=planned_seconds,
        cap_seconds=cap_seconds,
        allow_rerun=allow_rerun,
        rerun_reason=rerun_reason,
        metadata={"splits": ["train", "val"], "same_face_policy": policy},
    )
    guard: storage.RuntimeGuard | None = None
    started = time.perf_counter()
    state = {"rows_encoded": 0}
    total_rows = sum(
        int(manifest["splits"][split]["decisions"]) for split in ("train", "val")
    )
    if total_rows < 1:
        ledger.finish(
            handle,
            status="failed",
            wall_seconds=time.perf_counter() - started,
            error="train / val 没有决策，不能建缓存",
        )
        raise BCError("train / val 没有决策，不能建缓存")
    try:
        guard = storage.RuntimeGuard(
            ledger,
            handle,
            stage="build-cache",
            planned_seconds=planned_seconds,
            cap_seconds=cap_seconds,
            planned_overhead_seconds=storage.TICKET03_STAGE_OVERHEAD_SECONDS["build-cache"],
        )

        def counts() -> dict[str, Any]:
            return {"rows_encoded": int(state["rows_encoded"])}

        guard.check(completed=0, total=total_rows, label="start", counts=counts())
        for split in ("train", "val"):
            _verify_split_files(collection, manifest, split)
        guard.check(
            completed=0,
            total=total_rows,
            label="verified",
            counts=counts(),
        )
        guard.begin_work()
        manifests: dict[str, dict[str, Any]] = {}
        offset = 0
        for split in ("train", "val"):
            rows = int(manifest["splits"][split]["decisions"])

            def on_progress(
                row: int, *, _offset: int = offset, _split: str = split
            ) -> None:
                state["rows_encoded"] = _offset + row
                guard.check(
                    completed=_offset + row,
                    total=total_rows,
                    label=f"cache {_split}",
                    counts=counts(),
                )

            manifests[split] = _build_feature_cache(
                collection,
                run_path,
                manifest,
                split,
                on_progress=on_progress,
                verify=False,
            )
            offset += rows
            state["rows_encoded"] = offset
            guard.check(
                completed=offset,
                total=total_rows,
                label=f"cache {split} done",
                counts=counts(),
            )
        guard.check(
            completed=total_rows,
            total=total_rows,
            label="complete",
            counts=counts(),
        )
        wall_seconds = time.perf_counter() - started
        ledger.finish(
            handle,
            status="completed",
            wall_seconds=wall_seconds,
            games_started=0,
            games_completed=0,
            extra={
                "rows_encoded": int(state["rows_encoded"]),
                "manifests": {
                    split: str(run_path / "cache" / split / "manifest.json")
                    for split in ("train", "val")
                },
            },
        )
        return manifests
    except BaseException as error:
        if not handle.finished:
            try:
                ledger.finish(
                    handle,
                    status="failed",
                    wall_seconds=time.perf_counter() - started,
                    error=f"{type(error).__name__}: {error}",
                    extra={"rows_encoded": int(state["rows_encoded"])},
                )
            except Exception:
                pass
        raise


# ---------------------------------------------------------------------------
# NumPy 训练（BC / BC+）
# ---------------------------------------------------------------------------


def _trainable_names(model: Any) -> tuple[str, ...]:
    return tuple(
        name
        for name, _shape in parameter_shapes(model.config)
        if name not in {"value_w", "value_b"}
    )


def _trainable_parameters(model: Any) -> dict[str, Any]:
    return {name: model.parameters[name] for name in _trainable_names(model)}


def _copy_parameters(model: Any) -> dict[str, Any]:
    np = _numpy()
    return {name: np.array(value, copy=True) for name, value in model.parameters.items()}


def _log_probs(np: Any, forward: Mapping[str, Any], mask: Any, chosen: Any) -> Any:
    masked = forward["logits_masked"]
    batch = int(masked.shape[0])
    row_max = np.max(masked, axis=1)
    shifted = np.where(mask, masked - row_max[:, None], -np.inf)
    exp_values = np.where(mask, np.exp(shifted), 0.0)
    log_denominator = row_max + np.log(np.sum(exp_values, axis=1))
    return masked[np.arange(batch), chosen] - log_denominator


def _batch_stats(
    np: Any,
    forward: Mapping[str, Any],
    mask: Any,
    chosen: Any,
    counts: Any,
    log_probs: Any | None = None,
) -> dict[str, Any]:
    if log_probs is None:
        log_probs = _log_probs(np, forward, mask, chosen)
    eligible = counts > 1
    eligible_count = int(np.sum(eligible))
    single_count = int(np.sum(~eligible))
    predictions = np.argmax(
        np.where(mask, forward["logits_masked"], -np.inf), axis=1
    )
    correct = int(np.sum((predictions == chosen) & eligible))
    if eligible_count:
        nll = float(np.mean(-log_probs[eligible]))
        accuracy = correct / eligible_count
    else:
        nll = None
        accuracy = None
    return {
        "nll": nll,
        "accuracy": accuracy,
        "eligible": eligible_count,
        "single": single_count,
        "correct": correct,
        "decisions": int(len(counts)),
    }


def _evaluate_cache(model: Any, cache: FeatureCache, *, batch_size: int = BC_BATCH_SIZE) -> dict[str, Any]:
    np = _numpy()
    nll_sum = 0.0
    correct = 0
    eligible_total = 0
    single_total = 0
    decisions = 0
    for start in range(0, cache.rows, batch_size):
        rows = list(range(start, min(cache.rows, start + batch_size)))
        batch = cache.batch(rows)
        forward = model.forward_arrays(batch["states"], batch["actions"], batch["mask"])
        stats = _batch_stats(
            np, forward, batch["mask"], batch["chosen"], batch["counts"]
        )
        decisions += stats["decisions"]
        single_total += stats["single"]
        if stats["nll"] is not None:
            nll_sum += stats["nll"] * stats["eligible"]
            correct += stats["correct"]
            eligible_total += stats["eligible"]
    return {
        "nll": nll_sum / eligible_total if eligible_total else None,
        "accuracy": correct / eligible_total if eligible_total else None,
        "correct": correct,
        "eligible": eligible_total,
        "single": single_total,
        "decisions": decisions,
    }


def _bc_gradient_step(
    model: Any,
    optimizer: Any,
    trainable: Mapping[str, Any],
    batch: Mapping[str, Any],
    *,
    batch_weight: float,
) -> tuple[dict[str, Any], bool]:
    """在“旧策略 = 当前策略、advantage = 行权重”下取交叉熵梯度（见 bc_row_weights）。"""
    np = _numpy()
    forward = model.forward_arrays(batch["states"], batch["actions"], batch["mask"])
    log_probs = _log_probs(np, forward, batch["mask"], batch["chosen"])
    stats = _batch_stats(
        np,
        forward,
        batch["mask"],
        batch["chosen"],
        batch["counts"],
        log_probs,
    )
    eligible = batch["counts"] > 1
    if not bool(np.any(eligible)) or batch_weight == 0.0:
        return stats, False
    row_weights = np.asarray(
        bc_row_weights(batch["counts"].tolist(), batch_weight=batch_weight),
        dtype=np.float64,
    )
    result = model.loss_and_gradients(
        batch["states"],
        batch["actions"],
        batch["mask"],
        batch["chosen"],
        log_probs,
        row_weights,
        np.zeros(len(batch["chosen"]), dtype=np.float64),
        clip=0.2,
        value_coef=0.0,
    )
    gradients = {name: result["gradients"][name] for name in trainable}
    optimizer.step(trainable, gradients)
    return stats, True


def _model_hyperparameters() -> dict[str, Any]:
    return {
        "optimizer": "AdamW",
        "lr": BC_LR,
        "weight_decay": WEIGHT_DECAY,
        "betas": list(ADAMW_BETAS),
        "eps": ADAMW_EPS,
        "max_grad_norm": MAX_GRAD_NORM,
        "batch_size": BC_BATCH_SIZE,
        "max_epochs": BC_MAX_EPOCHS,
        "patience": BC_PATIENCE,
        "early_stop_metric": EARLY_STOP_METRIC,
        "value_head_trained": False,
        "single_candidate": "zero gradient (excluded from action loss denominator)",
    }


def train_bc_model(
    train_cache: FeatureCache,
    val_cache: FeatureCache,
    *,
    progress_callback: Callable[[int], None] | None = None,
) -> tuple[Any, dict[str, Any]]:
    """纯模仿训练：验证多候选 NLL 选轮 / 早停；返回最佳权重模型与训练账本。"""
    np = _numpy()
    started = time.perf_counter()
    seed = deterministic_seed(BC_INIT_SEED_TEXT)
    model = NumpyModel(seed=seed)
    trainable = _trainable_parameters(model)
    optimizer = AdamW(
        trainable,
        lr=BC_LR,
        weight_decay=WEIGHT_DECAY,
        betas=ADAMW_BETAS,
        eps=ADAMW_EPS,
        max_grad_norm=MAX_GRAD_NORM,
    )
    best_val = math.inf
    best_epoch = -1
    best_params: dict[str, Any] | None = None
    patience = 0
    epoch_rows: list[dict[str, Any]] = []
    stopped_by = "max_epochs"
    for epoch in range(BC_MAX_EPOCHS):
        order = epoch_permutation(train_cache.rows, epoch)
        nll_sum = 0.0
        correct = 0
        eligible_total = 0
        updates = 0
        batches = 0
        for start in range(0, train_cache.rows, BC_BATCH_SIZE):
            rows = order[start : start + BC_BATCH_SIZE]
            batch = train_cache.batch(rows)
            stats, updated = _bc_gradient_step(
                model, optimizer, trainable, batch, batch_weight=1.0
            )
            batches += 1
            updates += int(updated)
            if stats["nll"] is not None:
                nll_sum += stats["nll"] * stats["eligible"]
                correct += stats["correct"]
                eligible_total += stats["eligible"]
        train_stats = {
            "nll": nll_sum / eligible_total if eligible_total else None,
            "accuracy": correct / eligible_total if eligible_total else None,
            "correct": correct,
            "eligible": eligible_total,
            "updates": updates,
            "batches": batches,
        }
        val_stats = _evaluate_cache(model, val_cache)
        if val_stats["nll"] is None:
            raise BCError("验证分割没有多候选决策，不能选轮 / 早停")
        improved = float(val_stats["nll"]) < best_val
        if improved:
            best_val = float(val_stats["nll"])
            best_epoch = epoch
            best_params = _copy_parameters(model)
            patience = 0
        else:
            patience += 1
        epoch_rows.append(
            {
                "epoch": epoch,
                "train": train_stats,
                "validation": val_stats,
                "improved": improved,
                "patience": patience,
                "best_epoch": best_epoch,
            }
        )
        if progress_callback is not None:
            progress_callback(epoch + 1)
        if patience >= BC_PATIENCE:
            stopped_by = "patience"
            break
    if best_params is None:
        raise BCError("BC 没有选出最佳轮次")
    best_model = NumpyModel(
        config=model.config, seed=model.seed, parameters=best_params
    )
    metrics = {
        "schema_version": TRAINING_SCHEMA_VERSION,
        "stage": "bc",
        "init_seed_text": BC_INIT_SEED_TEXT,
        "init_seed": seed,
        "hyperparameters": _model_hyperparameters(),
        "best_epoch": best_epoch,
        "best_validation_nll": best_val,
        "best_parameters_sha256": best_model.weights_sha256(),
        "epochs_run": len(epoch_rows),
        "stopped_by": stopped_by,
        "epochs": epoch_rows,
        "elapsed_seconds": round(time.perf_counter() - started, 6),
        "peak_rss_mib": storage.peak_rss_mib(),
        "data": {
            "train_rows": train_cache.rows,
            "train_candidates": train_cache.candidates,
            "val_rows": val_cache.rows,
            "val_candidates": val_cache.candidates,
        },
    }
    return best_model, metrics


def train_bc_plus_model(
    start_model: Any,
    train_cache: FeatureCache,
    schedule: Mapping[str, Any],
    *,
    progress_callback: Callable[[float], None] | None = None,
) -> tuple[Any, dict[str, Any]]:
    """BC+：从 BC 权重起、新 AdamW、一个完整演示 pass；不按验证换轮次。"""
    np = _numpy()
    started = time.perf_counter()
    validate_aux_schedule(schedule)
    if int(schedule["decision_count"]) != train_cache.rows:
        raise BCError(
            f"BC+ 批表 decision_count={schedule['decision_count']} != train rows={train_cache.rows}"
        )
    model = start_model
    trainable = _trainable_parameters(model)
    optimizer = AdamW(
        trainable,
        lr=BC_PLUS_LR,
        weight_decay=WEIGHT_DECAY,
        betas=ADAMW_BETAS,
        eps=ADAMW_EPS,
        max_grad_norm=MAX_GRAD_NORM,
    )
    nll_sum = 0.0
    correct = 0
    eligible_total = 0
    updates = 0
    skipped_zero_weight = 0
    skipped_no_eligible = 0
    total_batches = int(schedule["batch_count"])
    for batch_index, start, end in aux_schedule_batches(schedule):
        weight = float(schedule["weights"][batch_index])
        rows = schedule["order"][start:end]
        batch = train_cache.batch(rows)
        stats, updated = _bc_gradient_step(
            model, optimizer, trainable, batch, batch_weight=weight
        )
        if not updated:
            if weight == 0.0:
                skipped_zero_weight += 1
            else:
                skipped_no_eligible += 1
        updates += int(updated)
        if stats["nll"] is not None:
            nll_sum += stats["nll"] * stats["eligible"]
            correct += stats["correct"]
            eligible_total += stats["eligible"]
        if progress_callback is not None and (
            batch_index % 50 == 0 or batch_index + 1 == total_batches
        ):
            progress_callback((batch_index + 1) / total_batches)
    metrics = {
        "schema_version": TRAINING_SCHEMA_VERSION,
        "stage": "bc_plus",
        "hyperparameters": {
            "optimizer": "AdamW",
            "lr": BC_PLUS_LR,
            "weight_decay": WEIGHT_DECAY,
            "betas": list(ADAMW_BETAS),
            "eps": ADAMW_EPS,
            "max_grad_norm": MAX_GRAD_NORM,
            "batch_size": int(schedule["batch_size"]),
            "new_optimizer_state": True,
            "validation_used": False,
            "value_head_trained": False,
        },
        "schedule": {
            "batch_count": int(schedule["batch_count"]),
            "decision_count": int(schedule["decision_count"]),
            "weights_first": float(schedule["weights"][0]),
            "weights_last": float(schedule["weights"][-1]),
            "order_sha256": schedule["order_sha256"],
            "seed_text": schedule["seed_text"],
        },
        "updates": updates,
        "skipped_zero_weight_batches": skipped_zero_weight,
        "skipped_no_eligible_batches": skipped_no_eligible,
        "train": {
            "nll": nll_sum / eligible_total if eligible_total else None,
            "accuracy": correct / eligible_total if eligible_total else None,
            "eligible": eligible_total,
        },
        "elapsed_seconds": round(time.perf_counter() - started, 6),
        "peak_rss_mib": storage.peak_rss_mib(),
    }
    return model, metrics


# ---------------------------------------------------------------------------
# 质量测试（K=1 单列；BC / BC+ 各报一组）
# ---------------------------------------------------------------------------


def quality_baseline_rows(
    game_infos: Sequence[GameRecordInfo], quality_seeds: Sequence[int]
) -> list[dict[str, Any]]:
    """1,000 副质量测试的 all-v16 基线（来自采集，不重新执行）。

    焦点席固定 0；每行保留三座胜负与焦点席的角色 / 角色位置。错误 / 未终局不能混入。
    """
    ordered = sorted(game_infos, key=lambda info: info.split_index)
    if len(ordered) != len(quality_seeds):
        raise BCError(
            f"质量测试 game 数 {len(ordered)} != 种子数 {len(quality_seeds)}"
        )
    rows: list[dict[str, Any]] = []
    for index, (info, seed) in enumerate(zip(ordered, quality_seeds, strict=True)):
        if info.split != "quality" or info.split_index != index or info.game_seed != seed:
            raise BCError(
                f"质量测试第 {index} 副与登记种子不符："
                f"{info.game_seed} split_index={info.split_index} split={info.split}"
            )
        if len(info.seat_outcomes) != 3:
            raise BCError("质量测试基线缺少三座胜负")
        rows.append(
            {
                "deal_index": index,
                "game_seed": info.game_seed,
                "game_index": info.game_index,
                "split_index": info.split_index,
                "focus_seat": 0,
                "role": info.seat_roles[0],
                "position": info.seat_positions[0],
                "seat_outcomes": list(info.seat_outcomes),
                "v16": info.seat_outcomes[0],
            }
        )
    return rows


def _quality_baseline_payload(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {
        "kind": "bc_quality_v16_baseline",
        "schema_version": 1,
        "source": (
            "neural-bc-1 quality split; all-v16 as collected in 12k demonstration run; "
            "never re-executed for this baseline"
        ),
        "focus_seat": 0,
        "deals": [dict(row) for row in rows],
    }


def _model_file_sha(model: Any) -> str:
    return str(model.weights_sha256())


def _quality_execution_identity(bindings: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "collection_manifest_sha256": bindings["collection_sha"],
        "quality_seed_sha256": bindings["quality_split"]["seed_sha256"],
        "bc_weights_sha256": bindings["bc_weights_sha256"],
        "bc_plus_weights_sha256": bindings["bc_plus_weights_sha256"],
        "bc_training_manifest_sha256": bindings["bc_training_sha256"],
        "bc_plus_training_manifest_sha256": bindings["bc_plus_training_sha256"],
        "train_cache_manifest_sha256": bindings["train_cache_sha"],
        "val_cache_manifest_sha256": bindings["val_cache_sha"],
        "bc_plus_schedule_sha256": bindings["schedule_sha"],
    }


def _load_quality_bindings(run_path: Path) -> dict[str, Any]:
    """加载并校验 quality 之前的文件链；不验证 quality 分片大文件。"""
    collection = run_path / "collection"
    manifest = load_collection_manifest(collection)
    collection_sha = storage.sha256_file(collection / "manifest.json")
    policy = _model_side_same_face_policy(manifest, stage="quality")
    labels = _load_train_majority(run_path, manifest)
    quality_split = manifest["splits"]["quality"]
    quality_seeds = tuple(quality_split["seeds"])
    train_seeds = set(manifest["splits"]["train"]["seeds"])
    val_seeds = set(manifest["splits"]["val"]["seeds"])
    ref = bc_ref_run()
    if tuple(ref.seeds) != quality_seeds:
        raise BCError("quality split 不是 neural-bc-ref-1 的登记子集")
    if set(quality_seeds) & (train_seeds | val_seeds):
        raise BCError("quality split 与 train / val 种子重叠（泄漏）")
    bc_dir = run_path / "bc" / "model"
    bc_plus_dir = run_path / "bc-plus" / "model"
    bc_model = load_model(bc_dir)
    bc_plus_model = load_model(bc_plus_dir)
    if int(bc_model.seed) != int(bc_plus_model.seed):
        raise BCError("BC / BC+ 的初始化 seed 不一致，不能视为同一 BC 起点")
    bc_training_path = run_path / "bc" / "training.json"
    plus_training_path = run_path / "bc-plus" / "training.json"
    bc_training = _read_json(bc_training_path, "BC 训练 manifest")
    plus_training = _read_json(plus_training_path, "BC+ 训练 manifest")
    train_cache_sha = storage.sha256_file(run_path / "cache" / "train" / "manifest.json")
    val_cache_sha = storage.sha256_file(run_path / "cache" / "val" / "manifest.json")
    schedule_sha = storage.sha256_file(run_path / "bc-plus" / "schedule.json")
    if (
        bc_training.get("kind") != "bc_training"
        or plus_training.get("kind") != "bc_plus_training"
    ):
        raise BCError("训练 manifest 的类型不符")
    bc_weights_sha = _model_file_sha(bc_model)
    bc_plus_weights_sha = _model_file_sha(bc_plus_model)
    if bc_training.get("model", {}).get("weights_sha256") != bc_weights_sha:
        raise BCError("BC 训练 manifest 与磁盘 BC 权重 sha 不一致")
    if plus_training.get("model", {}).get("weights_sha256") != bc_plus_weights_sha:
        raise BCError("BC+ 训练 manifest 与磁盘 BC+ 权重 sha 不一致")
    if plus_training.get("start_weights_sha256") != bc_weights_sha:
        raise BCError("BC+ 起点权重不是当前 BC 权重")
    bc_binding = bc_training.get("data_binding")
    plus_binding = plus_training.get("data_binding")
    if not isinstance(bc_binding, Mapping) or not isinstance(plus_binding, Mapping):
        raise BCError("训练 manifest 缺 data_binding")
    if (
        bc_binding.get("collection_manifest_sha256") != collection_sha
        or plus_binding.get("collection_manifest_sha256") != collection_sha
        or bc_binding.get("train_cache_manifest_sha256") != train_cache_sha
        or plus_binding.get("train_cache_manifest_sha256") != train_cache_sha
        or bc_binding.get("val_cache_manifest_sha256") != val_cache_sha
    ):
        raise BCError("训练 manifest 的数据绑定与当前 collection / 缓存不一致")
    schedule_file = plus_training.get("schedule_file")
    if not isinstance(schedule_file, Mapping) or schedule_file.get("sha256") != schedule_sha:
        raise BCError("BC+ 训练 manifest 的 schedule sha 与冻结批表不符")
    return {
        "run_path": run_path,
        "collection": collection,
        "manifest": manifest,
        "collection_sha": collection_sha,
        "labels": labels,
        "quality_split": quality_split,
        "quality_seeds": quality_seeds,
        "same_face_policy": policy,
        "bc_dir": bc_dir,
        "bc_plus_dir": bc_plus_dir,
        "bc_model": bc_model,
        "bc_plus_model": bc_plus_model,
        "bc_training": bc_training,
        "plus_training": plus_training,
        "bc_weights_sha256": bc_weights_sha,
        "bc_plus_weights_sha256": bc_plus_weights_sha,
        "bc_training_sha256": storage.sha256_file(bc_training_path),
        "bc_plus_training_sha256": storage.sha256_file(plus_training_path),
        "train_cache_sha": train_cache_sha,
        "val_cache_sha": val_cache_sha,
        "schedule_sha": schedule_sha,
    }


def _quality_readout(
    run_path: Path,
    bindings: Mapping[str, Any],
    *,
    verify_files: bool = True,
    progress: Callable[[int, int, int], None] | None = None,
) -> dict[str, Any]:
    """从当前质量 split 与当前模型重算读数 / 硬门 / 质量门 / 全 v16 基线。"""
    np = _numpy()
    collection = bindings["collection"]
    manifest = bindings["manifest"]
    quality_split = bindings["quality_split"]
    quality_seeds = bindings["quality_seeds"]
    if verify_files:
        _verify_split_files(collection, manifest, "quality")
    bc_model = bindings["bc_model"]
    bc_plus_model = bindings["bc_plus_model"]
    labels = bindings["labels"]
    decisions: list[DecisionInfo] = []
    predictions_bc: list[int] = []
    predictions_bc_plus: list[int] = []
    game_infos: list[GameRecordInfo] = []
    started = time.perf_counter()
    total_decisions = int(quality_split["decisions"])
    for event in iter_split_events(collection, manifest, "quality"):
        if event.kind == "game":
            game_infos.append(event.game)
            continue
        info = event.decision
        record = event.record
        if info is None or record is None:
            raise BCError("quality event 缺 decision / record")
        snapshot = record["snapshot"]
        state = encode_state_features(snapshot)
        actions = [
            encode_action_features(candidate)
            for candidate in snapshot["body"]["candidates"]
        ]
        mask = snapshot["body"]["candidate_mask"]
        for model, sink in (
            (bc_model, predictions_bc),
            (bc_plus_model, predictions_bc_plus),
        ):
            logits, _value = model.score(state, actions, mask)
            sink.append(deterministic_choice(logits.tolist(), mask))
        decisions.append(info)
        if progress is not None and len(decisions) % 2_000 == 0:
            progress(len(decisions), len(game_infos), total_decisions)
    if len(game_infos) != int(quality_split["games"]):
        raise BCError("质量测试 game 数不符")
    if len(decisions) != total_decisions:
        raise BCError("质量测试 decision 数不符")
    if len(predictions_bc) != len(decisions) or len(predictions_bc_plus) != len(decisions):
        raise BCError("质量测试预测数不符")
    baseline_rows = quality_baseline_rows(game_infos, quality_seeds)
    hard_checks = {
        "illegal_actions": 0,
        "unmapped_teacher": 0,
        "leakage": 0,
        "quality_games": len(game_infos),
        "quality_decisions": len(decisions),
        "quality_seeds": len(quality_seeds),
    }
    bc_metrics = quality_metrics(
        decisions, predictions_bc, majority=labels, hard_checks=hard_checks
    )
    bc_plus_metrics = quality_metrics(
        decisions, predictions_bc_plus, majority=labels, hard_checks=hard_checks
    )
    bc_gate = bc_quality_gate(bc_metrics)
    bc_plus_gate = bc_plus_quality_gate(bc_plus_metrics)
    if progress is not None:
        progress(len(decisions), len(game_infos), total_decisions)
    return {
        "elapsed_seconds": round(time.perf_counter() - started, 6),
        "peak_rss_mib": storage.peak_rss_mib(),
        "data": {
            "quality_games": len(game_infos),
            "quality_decisions": len(decisions),
            "quality_single_decisions": sum(
                1 for info in decisions if info.candidate_count == 1
            ),
            "quality_multi_decisions": sum(
                1 for info in decisions if info.candidate_count > 1
            ),
        },
        "baseline_rows": baseline_rows,
        "hard_checks": hard_checks,
        "bc": bc_metrics,
        "bc_plus": bc_plus_metrics,
        "gates": {"bc": bc_gate, "bc_plus": bc_plus_gate},
        "quality_passed": bool(bc_gate["passed"] and bc_plus_gate["passed"]),
    }


def evaluate_quality(
    run_dir: str | os.PathLike[str],
    *,
    allow_rerun: bool = False,
    rerun_reason: str | None = None,
    ledger_root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """在 1,000 副质量测试上算 BC / BC+ 读数、硬门与质量门；受账本 / guard 保护。"""
    run_path = Path(run_dir)
    bindings = _load_quality_bindings(run_path)
    policy = str(bindings["same_face_policy"])
    quality_dir = run_path / "quality"
    if quality_dir.exists():
        raise BCError(f"质量目录已存在，拒绝覆盖：{quality_dir}")
    identity = _quality_execution_identity(bindings)
    ledger = storage.ExecutionLedger(ledger_root)
    planned_seconds = storage.TICKET03_STAGE_PLANS["quality"]
    cap_seconds = storage.TICKET03_STAGE_CAPS["quality"]
    handle = ledger.begin(
        identity=identity,
        stage="quality",
        run_name=run_path.name,
        run_dir=run_path,
        planned_seconds=planned_seconds,
        cap_seconds=cap_seconds,
        allow_rerun=allow_rerun,
        rerun_reason=rerun_reason,
        metadata={
            "quality_seeds": len(bindings["quality_seeds"]),
            "same_face_policy": policy,
        },
    )
    guard: storage.RuntimeGuard | None = None
    started = time.perf_counter()
    total_decisions = int(bindings["quality_split"]["decisions"])
    execution = {
        "key": handle.execution_key,
        "attempt": handle.attempt,
        "prior_attempts": int(handle.attempt - 1),
        "authorized_rerun": bool(handle.record.get("authorized_rerun")),
        "rerun_reason": handle.record.get("rerun_reason"),
        "ledger_root": str(ledger.root),
        "planned_seconds": planned_seconds,
        "cap_seconds": cap_seconds,
    }
    temp_dir: Path | None = None
    try:
        guard = storage.RuntimeGuard(
            ledger,
            handle,
            stage="quality",
            planned_seconds=planned_seconds,
            cap_seconds=cap_seconds,
            planned_overhead_seconds=storage.TICKET03_STAGE_OVERHEAD_SECONDS["quality"],
        )
        guard.check(
            completed=0.0,
            total=float(total_decisions),
            label="start",
            counts={"quality_games_scored": 0, "quality_decisions_scored": 0},
        )

        _verify_split_files(
            bindings["collection"], bindings["manifest"], "quality"
        )
        guard.check(
            completed=0.0,
            total=float(total_decisions),
            label="verified",
            counts={"quality_games_scored": 0, "quality_decisions_scored": 0},
        )
        guard.begin_work()

        def on_progress(decisions_done: int, games_done: int, _total: int) -> None:
            guard.check(
                completed=float(decisions_done),
                total=float(total_decisions),
                label=f"quality games {games_done}",
                counts={
                    "quality_games_scored": games_done,
                    "quality_decisions_scored": decisions_done,
                },
            )

        readout = _quality_readout(
            run_path, bindings, verify_files=False, progress=on_progress
        )
        guard.check(
            completed=float(total_decisions),
            total=float(total_decisions),
            label="complete",
            counts={
                "quality_games_scored": len(bindings["quality_seeds"]),
                "quality_decisions_scored": total_decisions,
            },
        )
        temp_dir = Path(tempfile.mkdtemp(prefix=".quality.tmp-", dir=run_path))
        baseline = _quality_baseline_payload(readout["baseline_rows"])
        baseline_path = temp_dir / "baseline.json"
        storage.atomic_write_json(baseline_path, baseline)
        baseline_sha = storage.sha256_file(baseline_path)
        report = {
            "kind": "bc_quality",
            "schema_version": QUALITY_SCHEMA_VERSION,
            "status": "complete",
            "run_name": run_path.name,
            "collection": {
                "manifest_sha256": bindings["collection_sha"],
                "quality_seed_sha256": bindings["quality_split"]["seed_sha256"],
            },
            "models": {
                "bc": {
                    "dir": str(bindings["bc_dir"]),
                    "weights_sha256": bindings["bc_weights_sha256"],
                },
                "bc_plus": {
                    "dir": str(bindings["bc_plus_dir"]),
                    "weights_sha256": bindings["bc_plus_weights_sha256"],
                },
            },
            "training": {
                "bc_manifest_sha256": bindings["bc_training_sha256"],
                "bc_plus_manifest_sha256": bindings["bc_plus_training_sha256"],
                "bc_plus_schedule_sha256": bindings["schedule_sha"],
                "train_cache_manifest_sha256": bindings["train_cache_sha"],
                "val_cache_manifest_sha256": bindings["val_cache_sha"],
            },
            "majority_labels": bindings["labels"],
            "labels_source": str(run_path / "cache" / "train" / "labels.json"),
            "data": readout["data"],
            "hard_checks": readout["hard_checks"],
            "bc": readout["bc"],
            "bc_plus": readout["bc_plus"],
            "gates": readout["gates"],
            "quality_passed": readout["quality_passed"],
            "same_face_policy": policy,
            "baseline_file": {"path": "baseline.json", "sha256": baseline_sha},
            "execution": execution,
            "retries": int(handle.attempt - 1),
            "guard": guard.last_summary,
            "code": storage.git_state(),
            "environment": storage.environment_summary({"mode": "bc_quality"}),
            "storage": storage.filesystem_identity(run_path),
            "elapsed_seconds": readout["elapsed_seconds"],
            "peak_rss_mib": readout["peak_rss_mib"],
            "started_utc": str(handle.record.get("started_utc")),
            "finished_utc": storage.now_iso(),
        }
        storage.atomic_write_json(temp_dir / "metrics.json", report)
        os.replace(temp_dir, quality_dir)
        temp_dir = None
        report_sha = storage.sha256_file(quality_dir / "metrics.json")
        wall_seconds = time.perf_counter() - started
        guard.check(
            completed=float(total_decisions),
            total=float(total_decisions),
            label="saved",
            counts={
                "quality_games_scored": len(bindings["quality_seeds"]),
                "quality_decisions_scored": total_decisions,
            },
        )
        ledger.finish(
            handle,
            status="completed",
            wall_seconds=wall_seconds,
            extra={
                "quality_report_sha256": report_sha,
                "quality_passed": readout["quality_passed"],
                "bc_weights_sha256": bindings["bc_weights_sha256"],
                "bc_plus_weights_sha256": bindings["bc_plus_weights_sha256"],
                "baseline_sha256": baseline_sha,
            },
        )
        return report
    except BaseException as error:
        if temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)
        if not handle.finished:
            try:
                ledger.finish(
                    handle,
                    status="failed",
                    wall_seconds=time.perf_counter() - started,
                    error=f"{type(error).__name__}: {error}",
                )
            except Exception:
                pass
        raise


def _require_equal(actual: Any, expected: Any, label: str) -> None:
    if actual != expected:
        raise BCError(f"质量报告 {label} 与当前重算 / 文件链不一致")


def validate_quality_report(
    run_path: Path,
    *,
    progress: Callable[[int, int, int], None] | None = None,
    ledger_root: str | os.PathLike[str] | None = None,
    require_quality_ledger: bool = True,
) -> dict[str, Any]:
    """完整重算质量报告：训练 / 模型 / 数据 / 硬门 / 门判词 / 基线 / 账本链。

    这是配对参照启动前的强制闸门；任何字段被伪造、改名目录、换模型或换基线都拒绝。
    """
    quality_dir = run_path / "quality"
    quality_report_path = quality_dir / "metrics.json"
    quality_report = _read_json(quality_report_path, "质量报告")
    if quality_report.get("kind") != "bc_quality" or quality_report.get("status") != "complete":
        raise BCError("质量报告 kind / status 不符")
    bindings = _load_quality_bindings(run_path)
    quality_report_sha = storage.sha256_file(quality_report_path)
    _require_equal(
        quality_report.get("same_face_policy"),
        bindings["same_face_policy"],
        "same_face_policy",
    )
    report_collection = quality_report.get("collection")
    if not isinstance(report_collection, Mapping):
        raise BCError("质量报告缺 collection")
    _require_equal(
        report_collection.get("manifest_sha256"),
        bindings["collection_sha"],
        "collection.manifest_sha256",
    )
    _require_equal(
        report_collection.get("quality_seed_sha256"),
        bindings["quality_split"]["seed_sha256"],
        "collection.quality_seed_sha256",
    )
    models = quality_report.get("models")
    if not isinstance(models, Mapping):
        raise BCError("质量报告缺 models")
    for arm, expected_dir, expected_sha in (
        ("bc", bindings["bc_dir"], bindings["bc_weights_sha256"]),
        ("bc_plus", bindings["bc_plus_dir"], bindings["bc_plus_weights_sha256"]),
    ):
        entry = models.get(arm)
        if not isinstance(entry, Mapping):
            raise BCError(f"质量报告缺 {arm} 模型")
        if not isinstance(entry.get("dir"), str) or not isinstance(
            entry.get("weights_sha256"), str
        ):
            raise BCError(f"质量报告 {arm} 模型缺 dir / weights_sha256")
        if Path(entry["dir"]).resolve(strict=False) != expected_dir.resolve(strict=False):
            raise BCError(f"质量报告 {arm} 模型目录不是当前 run 的 canonical 路径")
        _require_equal(
            entry["weights_sha256"], expected_sha, f"models.{arm}.weights_sha256"
        )
    training = quality_report.get("training")
    if not isinstance(training, Mapping):
        raise BCError("质量报告缺 training")
    _require_equal(
        training.get("bc_manifest_sha256"),
        bindings["bc_training_sha256"],
        "training.bc_manifest_sha256",
    )
    _require_equal(
        training.get("bc_plus_manifest_sha256"),
        bindings["bc_plus_training_sha256"],
        "training.bc_plus_manifest_sha256",
    )
    _require_equal(
        training.get("bc_plus_schedule_sha256"),
        bindings["schedule_sha"],
        "training.bc_plus_schedule_sha256",
    )
    _require_equal(
        training.get("train_cache_manifest_sha256"),
        bindings["train_cache_sha"],
        "training.train_cache_manifest_sha256",
    )
    _require_equal(
        training.get("val_cache_manifest_sha256"),
        bindings["val_cache_sha"],
        "training.val_cache_manifest_sha256",
    )
    _require_equal(
        quality_report.get("majority_labels"),
        bindings["labels"],
        "majority_labels",
    )
    _require_equal(
        quality_report.get("labels_source"),
        str(run_path / "cache" / "train" / "labels.json"),
        "labels_source",
    )
    execution = quality_report.get("execution")
    if not isinstance(execution, Mapping):
        raise BCError("质量报告缺 execution 登记")
    identity = _quality_execution_identity(bindings)
    expected_key = storage.make_execution_key(
        storage.TICKET03_PROTOCOL, "quality", identity
    )
    _require_equal(execution.get("key"), expected_key, "execution.key")
    retries = quality_report.get("retries")
    if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
        raise BCError(f"质量报告 retries 非法：{retries!r}")
    attempt = execution.get("attempt")
    if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1:
        raise BCError(f"质量报告 execution.attempt 非法：{attempt!r}")
    _require_equal(attempt, retries + 1, "execution.attempt")
    if require_quality_ledger:
        ledger = storage.ExecutionLedger(ledger_root)
        _require_equal(
            Path(str(execution.get("ledger_root", ""))).resolve(strict=False),
            ledger.root,
            "execution.ledger_root",
        )
        matches = [
            record
            for path, record in ledger.attempt_records()
            if record.get("execution_key") == expected_key
            and record.get("stage") == "quality"
            and record.get("attempt") == execution.get("attempt")
        ]
        if len(matches) != 1:
            raise BCError("质量报告没有唯一对应的执行账本尝试")
        attempt_record = matches[0]
        if attempt_record.get("status") != "completed":
            raise BCError("质量阶段的执行账本尝试未 completed")
        _require_equal(attempt_record.get("identity"), identity, "quality ledger identity")
        extra = attempt_record.get("extra")
        if not isinstance(extra, Mapping):
            raise BCError("质量阶段执行账本缺 extra")
        _require_equal(
            extra.get("quality_report_sha256"),
            quality_report_sha,
            "quality ledger quality_report_sha256",
        )
        if extra.get("quality_passed") is not True:
            raise BCError("质量阶段执行账本未记录 quality_passed=true")
    readout = _quality_readout(
        run_path, bindings, verify_files=True, progress=progress
    )
    _require_equal(readout["data"], quality_report.get("data"), "data")
    _require_equal(readout["hard_checks"], quality_report.get("hard_checks"), "hard_checks")
    _require_equal(readout["bc"], quality_report.get("bc"), "bc")
    _require_equal(readout["bc_plus"], quality_report.get("bc_plus"), "bc_plus")
    _require_equal(readout["gates"], quality_report.get("gates"), "gates")
    _require_equal(
        readout["quality_passed"], quality_report.get("quality_passed"), "quality_passed"
    )
    if readout["quality_passed"] is not True:
        raise BCError("质量报告重算后质量门未通过；拒绝跑配对参照")
    for key in ("illegal_actions", "unmapped_teacher", "leakage"):
        if readout["hard_checks"].get(key) != 0:
            raise BCError(f"质量报告硬门 {key} 非 0；拒绝跑配对参照")
    baseline_entry = quality_report.get("baseline_file")
    if not isinstance(baseline_entry, Mapping) or baseline_entry.get("path") != "baseline.json":
        raise BCError("质量报告 baseline_file.path 必须是 baseline.json")
    baseline_path = quality_dir / "baseline.json"
    baseline_sha = storage.sha256_file(baseline_path)
    _require_equal(baseline_entry.get("sha256"), baseline_sha, "baseline_file.sha256")
    baseline = _read_json(baseline_path, "质量基线")
    if baseline.get("kind") != "bc_quality_v16_baseline" or baseline.get("focus_seat") != 0:
        raise BCError("质量基线 kind / focus_seat 不符")
    deals = baseline.get("deals")
    if not isinstance(deals, list):
        raise BCError("质量基线缺 deals")
    _require_equal(deals, readout["baseline_rows"], "baseline.deals")
    return {
        "quality_report": quality_report,
        "quality_report_sha256": quality_report_sha,
        "bindings": bindings,
        "readout": readout,
        "baseline": baseline,
        "baseline_sha256": baseline_sha,
        "baseline_rows": readout["baseline_rows"],
    }


# ---------------------------------------------------------------------------
# 训练落盘 / 模型策略 / 配对参照执行
# ---------------------------------------------------------------------------


def _publish_directory(temp_dir: Path, final_dir: Path) -> None:
    if final_dir.exists():
        raise BCError(f"输出目录已存在，拒绝覆盖：{final_dir}")
    os.replace(temp_dir, final_dir)


def _assert_value_head_untouched(model: Any) -> None:
    np = _numpy()
    for name in ("value_w", "value_b"):
        if not bool(np.all(model.parameters[name] == 0.0)):
            raise BCError(f"价值头 {name} 在 BC / BC+ 阶段被改动了")


def _predict_snapshot(model: Any, snapshot: Mapping[str, Any]) -> int:
    state = encode_state_features(snapshot)
    actions = [
        encode_action_features(candidate)
        for candidate in snapshot["body"]["candidates"]
    ]
    mask = snapshot["body"]["candidate_mask"]
    logits, _value = model.score(state, actions, mask)
    return deterministic_choice(logits.tolist(), mask)


def train_bc_and_bc_plus(
    run_dir: str | os.PathLike[str],
    *,
    allow_rerun: bool = False,
    rerun_reason: str | None = None,
    ledger_root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """建 BC 与 BC+ 的冻结权重；阶段受执行账本与 24h / 内存 guard 保护。"""
    run_path = Path(run_dir)
    collection = run_path / "collection"
    manifest = load_collection_manifest(collection)
    collection_sha = storage.sha256_file(collection / "manifest.json")
    policy = _model_side_same_face_policy(manifest, stage="train")
    bc_dir = run_path / "bc"
    bc_plus_dir = run_path / "bc-plus"
    for target in (bc_dir, bc_plus_dir):
        if target.exists():
            raise BCError(f"训练输出目录已存在，拒绝覆盖：{target}")
    cache_root = run_path / "cache"
    try:
        train_cache_manifest = _read_json(
            cache_root / "train" / "manifest.json", "train 缓存 manifest"
        )
        val_cache_manifest = _read_json(
            cache_root / "val" / "manifest.json", "val 缓存 manifest"
        )
    except BCError:
        raise
    _validate_cache_manifest(train_cache_manifest)
    _validate_cache_manifest(val_cache_manifest)
    train_cache_sha = storage.sha256_file(cache_root / "train" / "manifest.json")
    val_cache_sha = storage.sha256_file(cache_root / "val" / "manifest.json")
    for split, cache_manifest in (("train", train_cache_manifest), ("val", val_cache_manifest)):
        source = cache_manifest["source"]
        if source["collection_manifest_sha256"] != collection_sha:
            raise BCError(f"{split} 缓存绑定的采集 manifest sha 不符")
        if source["split_seed_sha256"] != manifest["splits"][split]["seed_sha256"]:
            raise BCError(f"{split} 缓存绑定的 split seed sha 不符")
    identity = {
        "collection_manifest_sha256": collection_sha,
        "train_cache_manifest_sha256": train_cache_sha,
        "val_cache_manifest_sha256": val_cache_sha,
        "training_protocol": "ticket03-bc-bcplus-v1",
        "init_seed_text": BC_INIT_SEED_TEXT,
    }
    ledger = storage.ExecutionLedger(ledger_root)
    planned_seconds = storage.TICKET03_STAGE_PLANS["train"]
    cap_seconds = storage.TICKET03_STAGE_CAPS["train"]
    handle = ledger.begin(
        identity=identity,
        stage="train",
        run_name=run_path.name,
        run_dir=run_path,
        planned_seconds=planned_seconds,
        cap_seconds=cap_seconds,
        allow_rerun=allow_rerun,
        rerun_reason=rerun_reason,
        metadata={
            "collection_manifest_sha256": collection_sha,
            "same_face_policy": policy,
        },
    )
    guard: storage.RuntimeGuard | None = None
    train_cache: FeatureCache | None = None
    val_cache: FeatureCache | None = None
    started = time.perf_counter()
    execution = {
        "key": handle.execution_key,
        "attempt": handle.attempt,
        "prior_attempts": int(handle.attempt - 1),
        "authorized_rerun": bool(handle.record.get("authorized_rerun")),
        "rerun_reason": handle.record.get("rerun_reason"),
        "ledger_root": str(ledger.root),
        "planned_seconds": planned_seconds,
        "cap_seconds": cap_seconds,
    }
    try:
        guard = storage.RuntimeGuard(
            ledger,
            handle,
            stage="train",
            planned_seconds=planned_seconds,
            cap_seconds=cap_seconds,
            planned_overhead_seconds=storage.TICKET03_STAGE_OVERHEAD_SECONDS["train"],
        )
        guard.check(
            completed=0.0,
            total=float(BC_MAX_EPOCHS + 1),
            label="start",
            counts={"bc_epochs_completed": 0},
        )
        train_cache = load_feature_cache(
            cache_root / "train",
            verify=True,
            expected_collection_manifest_sha256=collection_sha,
            expected_split_seed_sha256=manifest["splits"]["train"]["seed_sha256"],
        )
        val_cache = load_feature_cache(
            cache_root / "val",
            verify=True,
            expected_collection_manifest_sha256=collection_sha,
            expected_split_seed_sha256=manifest["splits"]["val"]["seed_sha256"],
        )
        guard.check(
            completed=0.0,
            total=float(BC_MAX_EPOCHS + 1),
            label="caches-loaded",
            counts={"bc_epochs_completed": 0},
        )
        guard.begin_work()
        code = storage.git_state()
        environment = storage.environment_summary(
            {"mode": "bc_train", "batch_size": BC_BATCH_SIZE}
        )
        bc_storage_start = storage.filesystem_identity(run_path)
        epochs_run_box = {"value": 0}

        def on_bc_epoch(epochs_done: int) -> None:
            epochs_run_box["value"] = epochs_done
            guard.check(
                completed=float(epochs_done),
                total=float(BC_MAX_EPOCHS + 1),
                label=f"bc epoch {epochs_done}",
                counts={"bc_epochs_completed": epochs_done},
            )

        bc_model, bc_metrics = train_bc_model(
            train_cache, val_cache, progress_callback=on_bc_epoch
        )
        bc_epochs_run = int(bc_metrics["epochs_run"])
        epochs_run_box["value"] = bc_epochs_run
        _assert_value_head_untouched(bc_model)
        guard.check(
            completed=float(bc_epochs_run),
            total=float(bc_epochs_run + 1),
            label="bc done",
            counts={"bc_epochs_completed": bc_epochs_run},
        )
        temp_bc = Path(tempfile.mkdtemp(prefix=".bc.tmp-", dir=run_path))
        try:
            save_model(
                bc_model,
                temp_bc / "model",
                code_commit=code.get("commit"),
                environment=environment,
            )
            bc_training = dict(bc_metrics)
            bc_training.update(
                {
                    "kind": "bc_training",
                    "run_name": run_path.name,
                    "data_binding": {
                        "collection_manifest_sha256": collection_sha,
                        "train_cache_manifest_sha256": train_cache_sha,
                        "val_cache_manifest_sha256": val_cache_sha,
                        "train_seed_sha256": manifest["splits"]["train"]["seed_sha256"],
                        "val_seed_sha256": manifest["splits"]["val"]["seed_sha256"],
                    },
                    "model": {
                        "dir": "model",
                        "weights_sha256": bc_model.weights_sha256(),
                    },
                    "code": code,
                    "environment": environment,
                    "storage": {
                        "start": bc_storage_start,
                        "end": storage.filesystem_identity(run_path),
                    },
                    "execution": execution,
                    "output_dir": str(bc_dir),
                }
            )
            storage.atomic_write_json(temp_bc / "training.json", bc_training)
            _publish_directory(temp_bc, bc_dir)
        except BaseException:
            shutil.rmtree(temp_bc, ignore_errors=True)
            raise
        start_model = load_model(bc_dir / "model")
        plus_storage_start = storage.filesystem_identity(run_path)
        schedule = build_aux_schedule(train_cache.rows)

        def on_bc_plus(fraction: float) -> None:
            guard.check(
                completed=float(bc_epochs_run) + float(fraction),
                total=float(bc_epochs_run + 1),
                label="bc+ pass",
                counts={
                    "bc_epochs_completed": bc_epochs_run,
                    "bc_plus_fraction": round(float(fraction), 6),
                },
            )

        bc_plus_model, bc_plus_metrics = train_bc_plus_model(
            start_model,
            train_cache,
            schedule,
            progress_callback=on_bc_plus,
        )
        _assert_value_head_untouched(bc_plus_model)
        guard.check(
            completed=float(bc_epochs_run + 1),
            total=float(bc_epochs_run + 1),
            label="complete",
            counts={
                "bc_epochs_completed": bc_epochs_run,
                "bc_plus_fraction": 1.0,
            },
        )
        temp_plus = Path(tempfile.mkdtemp(prefix=".bc-plus.tmp-", dir=run_path))
        try:
            save_model(
                bc_plus_model,
                temp_plus / "model",
                code_commit=code.get("commit"),
                environment=environment,
            )
            schedule_path = temp_plus / "schedule.json"
            storage.atomic_write_json(schedule_path, schedule, indent=None)
            plus_training = dict(bc_plus_metrics)
            plus_training.update(
                {
                    "kind": "bc_plus_training",
                    "run_name": run_path.name,
                    "data_binding": {
                        "collection_manifest_sha256": collection_sha,
                        "train_cache_manifest_sha256": train_cache_sha,
                        "train_seed_sha256": manifest["splits"]["train"]["seed_sha256"],
                    },
                    "start_weights_sha256": bc_model.weights_sha256(),
                    "model": {
                        "dir": "model",
                        "weights_sha256": bc_plus_model.weights_sha256(),
                    },
                    "schedule_file": {
                        "path": "schedule.json",
                        "sha256": storage.sha256_file(schedule_path),
                        "batch_count": schedule["batch_count"],
                        "decision_count": schedule["decision_count"],
                    },
                    "code": code,
                    "environment": environment,
                    "storage": {
                        "start": plus_storage_start,
                        "end": storage.filesystem_identity(run_path),
                    },
                    "execution": execution,
                    "output_dir": str(bc_plus_dir),
                }
            )
            storage.atomic_write_json(temp_plus / "training.json", plus_training)
            _publish_directory(temp_plus, bc_plus_dir)
        except BaseException:
            shutil.rmtree(temp_plus, ignore_errors=True)
            raise
        wall_seconds = time.perf_counter() - started
        guard.check(
            completed=float(bc_epochs_run + 1),
            total=float(bc_epochs_run + 1),
            label="saved",
            counts={
                "bc_epochs_completed": bc_epochs_run,
                "bc_plus_fraction": 1.0,
            },
        )
        ledger.finish(
            handle,
            status="completed",
            wall_seconds=wall_seconds,
            extra={
                "bc_weights_sha256": bc_model.weights_sha256(),
                "bc_plus_weights_sha256": bc_plus_model.weights_sha256(),
                "bc_plus_schedule_sha256": storage.sha256_file(
                    bc_plus_dir / "schedule.json"
                ),
                "bc_epochs_run": bc_epochs_run,
                "bc_best_epoch": bc_metrics.get("best_epoch"),
                "bc_plus_batch_count": schedule["batch_count"],
            },
        )
        return {
            "run_dir": str(run_path),
            "bc": {
                "model": str(bc_dir / "model"),
                "weights_sha256": bc_model.weights_sha256(),
                "best_epoch": bc_metrics.get("best_epoch"),
                "epochs_run": bc_metrics.get("epochs_run"),
                "stopped_by": bc_metrics.get("stopped_by"),
            },
            "bc_plus": {
                "model": str(bc_plus_dir / "model"),
                "weights_sha256": bc_plus_model.weights_sha256(),
                "batch_count": schedule["batch_count"],
                "schedule": str(bc_plus_dir / "schedule.json"),
            },
            "execution": execution,
        }
    except BaseException as error:
        if not handle.finished:
            try:
                ledger.finish(
                    handle,
                    status="failed",
                    wall_seconds=time.perf_counter() - started,
                    error=f"{type(error).__name__}: {error}",
                    extra={
                        "bc_epochs_completed": int(epochs_run_box["value"])
                        if "epochs_run_box" in locals()
                        else 0
                    },
                )
            except Exception:
                pass
        raise
    finally:
        if train_cache is not None:
            train_cache.close()
        if val_cache is not None:
            val_cache.close()


class _ModelPolicy:
    """评估臂的确定性策略：学习座位 PLAY_PHASE 用模型 argmax，其余由 LearningSession 代答。"""

    def __init__(
        self,
        *,
        model: Any,
        seed: int,
        learning_seat: int,
        policy_version: str,
        code_commit: str | None,
        environment: Mapping[str, Any] | None,
    ) -> None:
        self.model = model
        self.seed = int(seed)
        self.learning_seat = int(learning_seat)
        self.policy_version = str(policy_version)
        self.code_commit = code_commit
        self.environment = dict(environment or {})

    def choose(self, query: Any, candidates: Any) -> Any:
        snapshot = build_visible_snapshot(
            query,
            seed=self.seed,
            learning_seat=self.learning_seat,
            candidate_pool=candidates,
            teacher_version=TEACHER_REF,
            policy_version=self.policy_version,
            code_commit=self.code_commit,
            environment=self.environment,
            feature_encoder_sha=FEATURE_ENCODER_SHA,
            feature_schema_sha=FEATURE_SCHEMA_SHA,
        )
        index = _predict_snapshot(self.model, snapshot)
        return candidates.actions[index]


_REFERENCE_MODEL_CACHE: dict[tuple[str, str], Any] = {}


def _reference_model(directory: str, expected_sha256: str) -> Any:
    key = (str(directory), str(expected_sha256))
    model = _REFERENCE_MODEL_CACHE.get(key)
    if model is None:
        model = load_model(directory)
        actual = str(model.weights_sha256())
        if actual != expected_sha256:
            raise BCError(
                f"模型 weights_sha256 不符：{directory} 实得 {actual} != {expected_sha256}"
            )
        _REFERENCE_MODEL_CACHE[key] = model
    return model


def _chunks(items: Sequence[int], size: int) -> Iterator[list[int]]:
    for start in range(0, len(items), size):
        yield list(items[start : start + size])


def _reference_task_result(
    task: Mapping[str, Any],
    *,
    status: str,
    results: list[dict[str, Any]],
    partial_results: list[dict[str, Any]],
    deals_started: int,
    deals_completed: int,
    games_started: int,
    games_completed: int,
    started: float,
    error: str | None = None,
) -> dict[str, Any]:
    return {
        "status": status,
        "task_id": task.get("task_id"),
        "seeds": list(task["seeds"]),
        "results": results,
        "partial_results": partial_results,
        "deals_started": deals_started,
        "deals_completed": deals_completed,
        "games_started": games_started,
        "games_completed": games_completed,
        "elapsed_seconds": round(time.perf_counter() - started, 6),
        "peak_rss_mib": storage.peak_rss_mib(),
        "error": error,
    }


def reference_chunk_task(task: Mapping[str, Any]) -> dict[str, Any]:
    """一个 worker 任务：对一组质量测试 seed 跑 BC / BC+ 两臂（焦点席 0）。

    在 seed / arm 的安全边界检查停止旗标与自身 RSS；失败 / 停止时返回实际完成的局数，
    不提交半局，不把错误当平局。
    """
    configure_single_thread()
    started = time.perf_counter()
    same_face_policy = validate_same_face_policy(
        str(task.get("same_face_policy", ""))
    )
    if same_face_policy not in (
        SAME_FACE_POLICY_SEMANTIC_V1,
        SAME_FACE_POLICY_SEMANTIC_V2,
    ):
        return _reference_task_result(
            task,
            status="failed",
            results=[],
            partial_results=[],
            deals_started=0,
            deals_completed=0,
            games_started=0,
            games_completed=0,
            started=started,
            error=(
                f"参照任务同面策略不是 semantic-v1 / semantic-v2："
                f"{same_face_policy!r}"
            ),
        )
    stop_file = Path(task["stop_file"]) if task.get("stop_file") else None
    results: list[dict[str, Any]] = []
    partial_results: list[dict[str, Any]] = []
    deals_started = 0
    deals_completed = 0
    games_started = 0
    games_completed = 0
    status = "failed"
    error_text: str | None = None
    try:
        if stop_file is not None and stop_file.exists():
            return _reference_task_result(
                task,
                status="stopped",
                results=[],
                partial_results=[],
                deals_started=0,
                deals_completed=0,
                games_started=0,
                games_completed=0,
                started=started,
            )
        if storage.current_rss_mib() > storage.WORKER_MEMORY_LIMIT_MIB:
            raise storage.MemoryLimitError(
                f"worker RSS {storage.current_rss_mib():.1f} MiB 超过上限 "
                f"{storage.WORKER_MEMORY_LIMIT_MIB:.1f} MiB"
            )
        models = {
            arm: _reference_model(
                str(task["models"][arm]["dir"]), str(task["models"][arm]["sha256"])
            )
            for arm in ("bc", "bc_plus")
        }
        status = "complete"
        for seed in task["seeds"]:
            if stop_file is not None and stop_file.exists():
                status = "stopped"
                break
            if storage.current_rss_mib() > storage.WORKER_MEMORY_LIMIT_MIB:
                raise storage.MemoryLimitError(
                    f"worker RSS {storage.current_rss_mib():.1f} MiB 超过上限 "
                    f"{storage.WORKER_MEMORY_LIMIT_MIB:.1f} MiB"
                )
            seed_int = int(seed)
            deals_started += 1
            row: dict[str, Any] = {"seed": seed_int}
            for arm in ("bc", "bc_plus"):
                if stop_file is not None and stop_file.exists():
                    status = "stopped"
                    break
                if storage.current_rss_mib() > storage.WORKER_MEMORY_LIMIT_MIB:
                    raise storage.MemoryLimitError(
                        f"worker RSS {storage.current_rss_mib():.1f} MiB 超过上限 "
                        f"{storage.WORKER_MEMORY_LIMIT_MIB:.1f} MiB"
                    )
                games_started += 1
                model_policy = _ModelPolicy(
                    model=models[arm],
                    seed=seed_int,
                    learning_seat=0,
                    policy_version=arm,
                    code_commit=task.get("code_commit"),
                    environment=task.get("environment"),
                )
                session = LearningSession(
                    seed=seed_int,
                    learning_seat=0,
                    policy=model_policy,
                    teacher_ref=TEACHER_REF,
                    repo_root=ROOT,
                    same_face_policy=same_face_policy,
                )
                try:
                    report = session.run()
                    normalized = outcome_record(session.engine.pending_outcome)
                    facts = whiteboard_facts(seed_int)
                    validate_outcome_contract(
                        normalized,
                        sides=facts["whiteboard"]["sides"],
                        landlord_seat=facts["landlord_seat"],
                    )
                    label = normalized["seat_outcomes"][0]
                    if label not in {"win", "loss", "draw"}:
                        raise BCError(
                            f"参照局终局标签非法（seed={seed_int} arm={arm}）：{label!r}"
                        )
                    if report.policy_errors or report.fallback_to_v16:
                        raise BCError(
                            f"参照局策略错误 / 回退 v16（seed={seed_int} arm={arm}）："
                            f"policy_errors={report.policy_errors} fallback={report.fallback_to_v16}"
                        )
                except Exception as error:  # noqa: BLE001 - 记录完成局数后停机
                    if any(arm_name in row for arm_name in ("bc", "bc_plus")):
                        partial_results.append(row)
                    raise BCError(
                        f"参照局失败（seed={seed_int} arm={arm}）："
                        f"{type(error).__name__}: {error}"
                    ) from error
                games_completed += 1
                row[arm] = label
                row[f"{arm}_outcome"] = normalized
            if all(arm_name in row for arm_name in ("bc", "bc_plus")):
                results.append(row)
                deals_completed += 1
            else:
                # stopped between arms: 该副未完成，保留已完成的臂作为部分结果。
                if any(arm_name in row for arm_name in ("bc", "bc_plus")):
                    partial_results.append(row)
                break
        return _reference_task_result(
            task,
            status=status,
            results=results,
            partial_results=partial_results,
            deals_started=deals_started,
            deals_completed=deals_completed,
            games_started=games_started,
            games_completed=games_completed,
            started=started,
            error=error_text,
        )
    except Exception as error:  # noqa: BLE001 - 返回实际计数给父进程记账
        if len(results) == 0 and len(partial_results) == 0:
            pass
        return _reference_task_result(
            task,
            status="failed",
            results=results,
            partial_results=partial_results,
            deals_started=deals_started,
            deals_completed=deals_completed,
            games_started=games_started,
            games_completed=games_completed,
            started=started,
            error=f"{type(error).__name__}: {error}",
        )


def _sorted_reference_results(
    results: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    return [dict(item) for item in sorted(results, key=lambda item: str(item.get("task_id", "")))]


def evaluate_reference(
    run_dir: str | os.PathLike[str],
    *,
    workers: int = 8,
    allow_rerun: bool = False,
    rerun_reason: str | None = None,
    ledger_root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """2,000 局配对参照（1,000 副 × BC/BC+ 两臂；焦点席 0，另两席 v16）。

    启动前完整重算质量报告 / 训练链 / 模型 / 基线 / 硬门与质量门；参照阶段自身也受
    执行账本、24h 预算、阶段预测与内存 guard 保护，首个错误即停派发。
    """
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise BCError(f"workers 必须是正整数：{workers!r}")
    if workers > storage.MAX_WORKERS:
        raise BCError(
            f"workers={workers} 超过上限 {storage.MAX_WORKERS}（memory 纪律：8 workers × 1GiB）"
        )
    run_path = Path(run_dir)
    collection = run_path / "collection"
    manifest = load_collection_manifest(collection)
    policy = _model_side_same_face_policy(manifest, stage="reference")
    quality_split = manifest["splits"]["quality"]
    quality_seeds = tuple(int(seed) for seed in quality_split["seeds"])
    reference_dir = run_path / "reference"
    failure_path = run_path / "reference-failure.json"
    if reference_dir.exists() or failure_path.exists():
        raise BCError("参照目录 / 上次失败账本已存在，拒绝覆盖")
    identity = {
        "source_batch": manifest["batch"]["name"],
        "subset": "quality",
        "quality_seed_sha256": quality_split["seed_sha256"],
    }
    ledger = storage.ExecutionLedger(ledger_root)
    planned_seconds = storage.TICKET03_STAGE_PLANS["reference"]
    cap_seconds = storage.TICKET03_STAGE_CAPS["reference"]
    handle = ledger.begin(
        identity=identity,
        stage="reference",
        run_name=run_path.name,
        run_dir=run_path,
        planned_seconds=planned_seconds,
        cap_seconds=cap_seconds,
        allow_rerun=allow_rerun,
        rerun_reason=rerun_reason,
        metadata={
            "quality_deals": len(quality_seeds),
            "executions": 2 * len(quality_seeds),
            "same_face_policy": policy,
        },
    )
    progress_state: dict[str, Any] = {
        "deals_started": 0,
        "deals_completed": 0,
        "games_started": 0,
        "games_completed": 0,
        "worker_seconds": 0.0,
        "peak_rss_worker_mib": 0.0,
    }
    guard: storage.RuntimeGuard | None = None
    validation: Mapping[str, Any] | None = None
    scheduler_result: Mapping[str, Any] | None = None
    failure_written = False
    temp_dir: Path | None = None
    started = time.perf_counter()
    game_started = started
    stage_started_iso = str(handle.record.get("started_utc"))
    execution = {
        "key": handle.execution_key,
        "attempt": handle.attempt,
        "prior_attempts": int(handle.attempt - 1),
        "authorized_rerun": bool(handle.record.get("authorized_rerun")),
        "rerun_reason": handle.record.get("rerun_reason"),
        "ledger_root": str(ledger.root),
        "planned_seconds": planned_seconds,
        "cap_seconds": cap_seconds,
    }

    def guard_counts() -> dict[str, Any]:
        return {
            "deals_started": int(progress_state["deals_started"]),
            "deals_completed": int(progress_state["deals_completed"]),
            "games_started": int(progress_state["games_started"]),
            "games_completed": int(progress_state["games_completed"]),
            "worker_seconds": round(float(progress_state["worker_seconds"]), 6),
            "peak_rss_worker_mib": round(
                float(progress_state["peak_rss_worker_mib"]), 2
            ),
        }

    def failure_payload(
        error: str, scheduler: Mapping[str, Any] | None, *, wall_seconds: float
    ) -> dict[str, Any]:
        results = _sorted_reference_results(
            scheduler.get("results", []) if scheduler else []
        )
        errors = list(scheduler.get("errors", []) if scheduler else [])
        if not errors:
            errors = [{"task_id": "stage", "error": error}]
        payload: dict[str, Any] = {
            "kind": "bc_reference_failure",
            "schema_version": REFERENCE_SCHEMA_VERSION,
            "status": "failed",
            "run_name": run_path.name,
            "same_face_policy": policy,
            "error": error,
            "errors": errors,
            "task_results": results,
            "executed": {
                "deals_started": int(progress_state["deals_started"]),
                "deals_completed": int(progress_state["deals_completed"]),
                "games_started": int(progress_state["games_started"]),
                "games_completed": int(progress_state["games_completed"]),
                "worker_seconds": round(float(progress_state["worker_seconds"]), 6),
                "peak_rss_worker_mib": round(
                    float(progress_state["peak_rss_worker_mib"]), 2
                ),
            },
            "tasks_total": int(
                scheduler.get("tasks_total", 0) if scheduler else 0
            ),
            "tasks_submitted": int(
                scheduler.get("tasks_submitted", 0) if scheduler else 0
            ),
            "tasks_not_submitted": int(
                scheduler.get("tasks_not_submitted", 0) if scheduler else 0
            ),
            "tasks_completed": int(
                scheduler.get("tasks_completed", 0) if scheduler else 0
            ),
            "tasks_failed": int(
                scheduler.get("tasks_failed", 0) if scheduler else 0
            ),
            "tasks_stopped": int(
                scheduler.get("tasks_stopped", 0) if scheduler else 0
            ),
            "stop_requested": bool(
                scheduler.get("stop_requested", False) if scheduler else False
            ),
            "execution": execution,
            "retries": int(handle.attempt - 1),
            "guard": guard.last_summary if guard is not None else None,
            "wall_seconds": round(wall_seconds, 6),
            "quality": None,
            "storage": {
                "start": storage.filesystem_identity(run_path),
                "end": storage.filesystem_identity(run_path),
            },
            "started_utc": stage_started_iso,
            "finished_utc": storage.now_iso(),
        }
        if validation is not None:
            quality_report = validation["quality_report"]
            payload["quality"] = {
                "metrics_sha256": validation["quality_report_sha256"],
                "quality_passed": bool(quality_report.get("quality_passed")),
                "revalidated": True,
                "baseline_sha256": validation["baseline_sha256"],
                "quality_execution_key": quality_report.get("execution", {}).get("key"),
                "quality_attempt": quality_report.get("execution", {}).get("attempt"),
            }
        return payload

    try:
        guard = storage.RuntimeGuard(
            ledger,
            handle,
            stage="reference",
            planned_seconds=planned_seconds,
            cap_seconds=cap_seconds,
            planned_overhead_seconds=storage.TICKET03_STAGE_OVERHEAD_SECONDS["reference"],
        )
        guard.check(
            completed=0.0,
            total=float(len(quality_seeds)),
            label="start",
            counts=guard_counts(),
        )

        def on_quality_progress(
            decisions_done: int, games_done: int, _total: int
        ) -> None:
            guard.check(
                completed=0.0,
                total=float(len(quality_seeds)),
                label=f"quality revalidation games {games_done}",
                counts={
                    **guard_counts(),
                    "quality_games_rechecked": games_done,
                    "quality_decisions_rechecked": decisions_done,
                },
            )

        validation = validate_quality_report(
            run_path,
            progress=on_quality_progress,
            ledger_root=ledger_root,
            require_quality_ledger=True,
        )
        quality_report = validation["quality_report"]
        bindings = validation["bindings"]
        baseline_rows = list(validation["baseline_rows"])
        baseline = validation["baseline"]
        guard.check(
            completed=0.0,
            total=float(len(quality_seeds)),
            label="validation done",
            counts={
                **guard_counts(),
                "quality_games_rechecked": len(quality_seeds),
                "quality_decisions_rechecked": int(quality_split["decisions"]),
            },
        )
        teacher = load_version(TEACHER_REF, repo_root=ROOT)
        if teacher.commit is None:
            raise BCError("教师版本没有 commit 摘要")
        model_dirs = {
            "bc": {
                "dir": str(bindings["bc_dir"]),
                "sha256": bindings["bc_weights_sha256"],
            },
            "bc_plus": {
                "dir": str(bindings["bc_plus_dir"]),
                "sha256": bindings["bc_plus_weights_sha256"],
            },
        }
        stop_path = new_stop_file(run_path, label="reference")
        batches = list(_chunks(list(quality_seeds), 25))
        code_commit = storage.git_state().get("commit")
        environment = storage.environment_summary(
            {
                "mode": "bc_reference",
                "same_face_policy": policy,
            }
        )
        tasks = [
            {
                "task_id": f"reference/{index:05d}",
                "seeds": batch,
                "models": model_dirs,
                "code_commit": code_commit,
                "environment": environment,
                "same_face_policy": policy,
                "stop_file": str(stop_path),
                "work_units": len(batch),
            }
            for index, batch in enumerate(batches)
        ]
        worker_count = min(workers, len(tasks))
        in_flight_state: dict[str, Any] = {
            "tasks_in_flight": 0,
            "units_in_flight": 0.0,
            "tasks_completed": 0,
        }

        def on_result(result: Mapping[str, Any]) -> None:
            progress_state["deals_started"] += int(result.get("deals_started", 0))
            progress_state["deals_completed"] += int(
                result.get("deals_completed", 0)
            )
            progress_state["games_started"] += int(result.get("games_started", 0))
            progress_state["games_completed"] += int(
                result.get("games_completed", 0)
            )
            progress_state["worker_seconds"] += float(
                result.get("elapsed_seconds", 0.0)
            )
            peak = float(result.get("peak_rss_mib", 0.0))
            progress_state["peak_rss_worker_mib"] = max(
                float(progress_state["peak_rss_worker_mib"]), peak
            )
            if peak > storage.WORKER_MEMORY_LIMIT_MIB:
                raise storage.MemoryLimitError(
                    f"worker {result.get('task_id', '?')} 峰值 RSS {peak:.1f} MiB "
                    f"超过上限 {storage.WORKER_MEMORY_LIMIT_MIB:.1f} MiB"
                )
            guard.check(
                completed=int(progress_state["deals_completed"]),
                total=len(quality_seeds),
                label=f"chunk {result.get('task_id', '?')}",
                counts=guard_counts(),
                in_flight_units=float(in_flight_state["units_in_flight"]),
                warmup=int(in_flight_state["tasks_completed"]) < worker_count,
            )

        def poll() -> None:
            guard.check(
                completed=int(progress_state["deals_completed"]),
                total=len(quality_seeds),
                label="poll",
                counts=guard_counts(),
                in_flight_units=float(in_flight_state["units_in_flight"]),
                warmup=int(in_flight_state["tasks_completed"]) < worker_count,
            )

        guard.check(
            completed=0.0,
            total=float(len(quality_seeds)),
            label="setup-done",
            counts=guard_counts(),
        )
        guard.begin_work()
        game_started = time.perf_counter()
        with ProcessPoolExecutor(
            max_workers=worker_count, mp_context=_pool_context()
        ) as executor:
            scheduler = run_bounded_tasks(
                tasks,
                executor=executor,
                task_fn=reference_chunk_task,
                max_in_flight=worker_count,
                stop_file=stop_path,
                poll=poll,
                on_result=on_result,
                in_flight_state=in_flight_state,
                poll_interval=5.0,
            )
        scheduler_result = scheduler
        game_wall_seconds = time.perf_counter() - game_started
        wall_seconds = time.perf_counter() - started
        failed = (
            scheduler["stop_requested"]
            or bool(scheduler["errors"])
            or scheduler["tasks_not_submitted"] != 0
            or scheduler["tasks_completed"] != len(tasks)
            or scheduler["tasks_failed"] != 0
            or scheduler["tasks_stopped"] != 0
        )
        if failed:
            error_texts = [
                str(item.get("error"))
                for item in scheduler["errors"]
                if item.get("error")
            ]
            first_error = error_texts[0] if error_texts else "参照任务未全部完成"
            payload = failure_payload(first_error, scheduler, wall_seconds=wall_seconds)
            storage.atomic_write_json(failure_path, payload)
            failure_written = True
            ledger.finish(
                handle,
                status="failed",
                wall_seconds=wall_seconds,
                worker_seconds=float(progress_state["worker_seconds"]),
                games_started=int(progress_state["games_started"]),
                games_completed=int(progress_state["games_completed"]),
                error=first_error,
                extra={
                    "failure_file": str(failure_path),
                    "deals_started": int(progress_state["deals_started"]),
                    "deals_completed": int(progress_state["deals_completed"]),
                    "not_started_tasks": scheduler["tasks_not_submitted"],
                    "game_wall_seconds": round(game_wall_seconds, 6),
                },
            )
            raise BCError(
                f"配对参照失败（{len(scheduler['errors'])} 个错误，已执行 "
                f"{progress_state['games_completed']}/{2 * len(quality_seeds)} 局）；"
                f"已写 {failure_path}；首个错误：{first_error}"
            )
        completed_chunks = scheduler["results"]
        by_seed: dict[int, dict[str, Any]] = {}
        for chunk in completed_chunks:
            for row in chunk["results"]:
                seed = int(row["seed"])
                if seed in by_seed:
                    raise BCError(f"配对参照出现重复 seed：{seed}")
                by_seed[seed] = row
        if set(by_seed) != set(quality_seeds):
            raise BCError("配对参照结果覆盖的 seed 与质量 split 不一致")
        rows: list[dict[str, Any]] = []
        for baseline_row in baseline_rows:
            seed = int(baseline_row["game_seed"])
            result = by_seed[seed]
            row = dict(baseline_row)
            row["bc"] = result["bc"]
            row["bc_plus"] = result["bc_plus"]
            row["bc_outcome"] = result["bc_outcome"]
            row["bc_plus_outcome"] = result["bc_plus_outcome"]
            rows.append(row)
        summary = reference_summary(rows)
        guard.check(
            completed=float(len(quality_seeds)),
            total=float(len(quality_seeds)),
            label="complete",
            counts={**guard_counts(), "quality_games_rechecked": len(quality_seeds)},
            in_flight_units=0.0,
            warmup=False,
        )
        temp_dir = Path(tempfile.mkdtemp(prefix=".reference.tmp-", dir=run_path))
        completed_at = storage.now_iso()
        report = {
            "kind": "bc_reference",
            "schema_version": REFERENCE_SCHEMA_VERSION,
            "status": "complete",
            "run_name": run_path.name,
            "focus_seat": 0,
            "other_seats": "v16",
            "same_face_policy": policy,
            "deals": len(rows),
            "arms": ["bc", "bc_plus"],
            "executions": {
                "new": 2 * len(rows),
                "baseline_all_v16_reused": len(rows),
                "note": "BC / BC+ 各 1,000 局是新执行；all-v16 基线来自 12k 示范采集，不重复执行",
            },
            "baseline": {
                "source": baseline.get("source"),
                "file": "quality/baseline.json",
                "sha256": validation["baseline_sha256"],
                "reused": True,
            },
            "quality": {
                "metrics_sha256": validation["quality_report_sha256"],
                "quality_passed": True,
                "revalidated": True,
                "baseline_sha256": validation["baseline_sha256"],
                "quality_execution_key": quality_report["execution"]["key"],
                "quality_attempt": quality_report["execution"]["attempt"],
                "quality_decisions_rechecked": int(quality_split["decisions"]),
            },
            "models": model_dirs,
            "rows": rows,
            "summary": summary,
            "guardrail": summary["guardrail"],
            "workers_requested": workers,
            "workers_used": worker_count,
            "wall_seconds": round(game_wall_seconds, 6),
            "stage_wall_seconds": round(wall_seconds, 6),
            "quality_revalidation_seconds": round(game_started - started, 6),
            "worker_seconds": round(
                sum(float(chunk["elapsed_seconds"]) for chunk in completed_chunks), 6
            ),
            "peak_rss_worker_mib": max(
                (float(chunk["peak_rss_mib"]) for chunk in completed_chunks),
                default=0.0,
            ),
            "execution": execution,
            "retries": int(handle.attempt - 1),
            "guard": guard.last_summary,
            "code": storage.git_state(),
            "environment": environment,
            "storage": storage.filesystem_identity(run_path),
            "peak_rss_parent_mib": storage.peak_rss_mib(),
            "started_utc": stage_started_iso,
            "finished_utc": completed_at,
        }
        storage.atomic_write_json(temp_dir / "results.json", report)
        _publish_directory(temp_dir, reference_dir)
        temp_dir = None
        wall_seconds = time.perf_counter() - started
        guard.check(
            completed=float(len(quality_seeds)),
            total=float(len(quality_seeds)),
            label="saved",
            counts={**guard_counts(), "quality_games_rechecked": len(quality_seeds)},
            in_flight_units=0.0,
            warmup=False,
        )
        ledger.finish(
            handle,
            status="completed",
            wall_seconds=wall_seconds,
            worker_seconds=float(progress_state["worker_seconds"]),
            games_started=int(progress_state["games_started"]),
            games_completed=int(progress_state["games_completed"]),
            extra={
                "result_file": str(reference_dir / "results.json"),
                "reference_report_sha256": storage.sha256_file(
                    reference_dir / "results.json"
                ),
                "deals_completed": len(rows),
                "game_wall_seconds": round(game_wall_seconds, 6),
                "quality_report_sha256": validation["quality_report_sha256"],
            },
        )
        return report
    except BaseException as error:
        if temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)
        if not handle.finished:
            if not failure_written and not failure_path.exists():
                payload = failure_payload(
                    f"{type(error).__name__}: {error}",
                    scheduler_result,
                    wall_seconds=time.perf_counter() - started,
                )
                storage.atomic_write_json(failure_path, payload)
                failure_written = True
            try:
                ledger.finish(
                    handle,
                    status="failed",
                    wall_seconds=time.perf_counter() - started,
                    worker_seconds=float(progress_state["worker_seconds"]),
                    games_started=int(progress_state["games_started"]),
                    games_completed=int(progress_state["games_completed"]),
                    error=f"{type(error).__name__}: {error}",
                    extra={
                        "failure_file": str(failure_path) if failure_path.exists() else None,
                        **guard_counts(),
                    },
                )
            except Exception:
                pass
        raise


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _print_json(payload: Mapping[str, Any]) -> None:
    print(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2),
        flush=True,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="ai-neural-pilot 票 03：BC / BC+ 缓存、训练、质量读数与配对参照。"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(command: argparse.ArgumentParser) -> None:
        command.add_argument("--run-root", default=None, help="批量根（默认 D 盘；env SGS_NEURAL_RUN_ROOT）")
        command.add_argument("--run-name", default=DEFAULT_RUN_NAME)
        command.add_argument(
            "--allow-rerun",
            action="store_true",
            help="已获单独授权的重跑；不给出则已有执行记录即停",
        )
        command.add_argument("--rerun-reason", default=None)

    add_common(sub.add_parser("build-cache", help="从采集快照建 train / val 特征缓存"))

    add_common(sub.add_parser("train", help="训练 BC 与 BC+ 并冻结权重 / 批表"))

    add_common(sub.add_parser("quality", help="在 1,000 副质量测试上算 BC / BC+ 读数与质量门"))

    reference_parser = sub.add_parser(
        "reference", help="跑 1,000 副 × BC/BC+ 两臂配对参照（2,000 局）并判 guardrail"
    )
    add_common(reference_parser)
    reference_parser.add_argument("--workers", type=int, default=8)

    args = parser.parse_args(argv)
    try:
        configure_single_thread()
        root = storage.require_run_root(storage.resolve_run_root(args.run_root))
        run_dir = storage.run_directory(root, args.run_name)
        if not run_dir.is_dir():
            raise BCError(f"run 目录不存在：{run_dir}")
        if args.command == "build-cache":
            manifests = build_feature_caches(
                run_dir,
                allow_rerun=args.allow_rerun,
                rerun_reason=args.rerun_reason,
            )
            _print_json(
                {
                    "run_dir": str(run_dir),
                    "cache": {
                        split: {
                            "dir": str(run_dir / "cache" / split),
                            "rows": manifest["rows"],
                            "candidates": manifest["candidates"],
                            "labels": manifest.get("labels"),
                        }
                        for split, manifest in manifests.items()
                    },
                }
            )
            return 0
        if args.command == "train":
            result = train_bc_and_bc_plus(
                run_dir,
                allow_rerun=args.allow_rerun,
                rerun_reason=args.rerun_reason,
            )
            _print_json(result)
            return 0
        if args.command == "quality":
            report = evaluate_quality(
                run_dir,
                allow_rerun=args.allow_rerun,
                rerun_reason=args.rerun_reason,
            )
            _print_json(
                {
                    "run_dir": str(run_dir),
                    "quality_dir": str(run_dir / "quality"),
                    "quality_passed": report["quality_passed"],
                    "bc_gate": report["gates"]["bc"]["passed"],
                    "bc_plus_gate": report["gates"]["bc_plus"]["passed"],
                    "bc_accuracy": report["bc"]["overall"]["accuracy"],
                    "bc_plus_accuracy": report["bc_plus"]["overall"]["accuracy"],
                    "bc_endphase": report["bc"]["overall"]["endphase"],
                    "bc_plus_endphase": report["bc_plus"]["overall"]["endphase"],
                }
            )
            return 0 if report["quality_passed"] else 3
        if args.command == "reference":
            report = evaluate_reference(
                run_dir,
                workers=args.workers,
                allow_rerun=args.allow_rerun,
                rerun_reason=args.rerun_reason,
            )
            guardrail = report["guardrail"]
            _print_json(
                {
                    "run_dir": str(run_dir),
                    "reference_dir": str(run_dir / "reference"),
                    "deals": report["deals"],
                    "new_executions": report["executions"]["new"],
                    "guardrail": guardrail,
                    "comparisons": {
                        key: {
                            "mean_pp": value["mean_pp"],
                            "ci95_pp": value["ci95_pp"],
                        }
                        for key, value in report["summary"]["comparisons"].items()
                    },
                }
            )
            if guardrail["triggered"]:
                return 4
            if guardrail["status"] == "control_weak":
                return 5
            return 0
        raise BCError(f"未知命令：{args.command!r}")
    except (BCError, CollectionError, storage.StorageError, ModelError, ValueError, OSError) as error:
        print(f"BC_ERROR: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

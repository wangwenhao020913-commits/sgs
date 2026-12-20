"""共享 MLP、策略头与价值头（ai-neural-pilot 票 02 / spec §4.4）。

**NumPy 懒加载**：本模块顶层不 ``import numpy``。门禁测试只构造 :class:`ReferenceModel`
（同架构的纯 Python 推理参照）或调用参数计数 / 确定性 argmax / 采样辅助函数；训练、保存
加载、梯度检查与早测微基准在仓外训练 venv 中由 ``verify_numeric.py`` 运行 :class:`NumpyModel`。

架构（票 02 冻结，参数量 :func:`ModelConfig.parameter_count` 核对在 10 万～50 万）：

- 状态 ``S=1847`` → 128 ReLU → 128 ReLU；
- 动作 ``A=252`` → 64 ReLU → 64 ReLU；
- 状态 / 动作拼 192 → 64 ReLU → 1 个候选 logit；
- 状态 128 → 1 个胜率 logit（sigmoid）。

共享状态主干同时收到动作损失与价值损失梯度：这是有意的多任务训练，不是梯度隔离。价值头
只从状态主干读特征，**不读动作特征**，价值输出不参与候选排序。动作特征维 ``A`` 与候选
个数 ``K`` 分开；前向 / 遮罩支持可变 ``K``（批内补齐 + ``mask``），没有 ``K ≤ 256`` 假设。

推理 / 训练口径：候选遮罩把无效位置置 ``-inf``；单候选退化为该候选；确定性选择取 argmax，
**平分按传入的固定候选顺序取第一个**；训练按合法候选 softmax 采样（采样 RNG 由调用方注入，
不碰引擎随机流）。
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from .features import (
    ACTION_FEATURE_DIM,
    FEATURE_ENCODER_SHA,
    FEATURE_SCHEMA_SHA,
    STATE_FEATURE_DIM,
)

__all__ = [
    "AdamW",
    "AdamWState",
    "MODEL_ARCHITECTURE",
    "MODEL_FORMAT_VERSION",
    "ModelConfig",
    "ModelError",
    "NumpyModel",
    "ReferenceModel",
    "count_parameters",
    "deterministic_choice",
    "load_model",
    "model_manifest",
    "parameter_shapes",
    "sample_index",
    "save_model",
    "validate_value_labels",
]

MODEL_ARCHITECTURE = "sgs_neural_shared_mlp_v1"
MODEL_FORMAT_VERSION = 1
PARAMETER_COUNT_MIN = 100_000
PARAMETER_COUNT_MAX = 500_000


class ModelError(Exception):
    """模型 / 候选遮罩 / 清单校验失败（fail-closed）。"""


@dataclass(frozen=True)
class ModelConfig:
    state_dim: int = STATE_FEATURE_DIM
    action_dim: int = ACTION_FEATURE_DIM
    state_hidden: tuple[int, int] = (128, 128)
    action_hidden: tuple[int, int] = (64, 64)
    policy_hidden: int = 64

    def __post_init__(self) -> None:
        if self.state_dim <= 0 or self.action_dim <= 0:
            raise ModelError("state_dim / action_dim 必须为正")
        if len(self.state_hidden) != 2 or min(self.state_hidden) <= 0:
            raise ModelError("状态主干固定两层正隐藏维")
        if len(self.action_hidden) != 2 or min(self.action_hidden) <= 0:
            raise ModelError("动作主干固定两层正隐藏维")
        if self.policy_hidden <= 0:
            raise ModelError("策略头隐藏维必须为正")

    def parameter_count(self) -> int:
        return sum(math.prod(shape) for _, shape in parameter_shapes(self))


def parameter_shapes(config: ModelConfig) -> tuple[tuple[str, tuple[int, ...]], ...]:
    """参数名 / 形状（顺序固定；动作与价值分支互不读对方特征）。"""
    hs1, hs2 = config.state_hidden
    ha1, ha2 = config.action_hidden
    hp = config.policy_hidden
    return (
        ("state_w1", (hs1, config.state_dim)),
        ("state_b1", (hs1,)),
        ("state_w2", (hs2, hs1)),
        ("state_b2", (hs2,)),
        ("action_w1", (ha1, config.action_dim)),
        ("action_b1", (ha1,)),
        ("action_w2", (ha2, ha1)),
        ("action_b2", (ha2,)),
        ("policy_w1", (hp, hs2 + ha2)),
        ("policy_b1", (hp,)),
        ("policy_w2", (1, hp)),
        ("policy_b2", (1,)),
        ("value_w", (1, hs2)),
        ("value_b", (1,)),
    )


def count_parameters(parameters: Mapping[str, Any]) -> int:
    """**独立**参数计数器：直接对传入数组 / 嵌套列表的形状求和，不用配置公式代替。"""
    total = 0
    for name, value in parameters.items():
        shape = getattr(value, "shape", None)
        if shape is None:
            shape = _nested_shape(value, name)
        if not shape:
            total += 1
            continue
        product = 1
        for size in shape:
            product *= int(size)
        total += product
    return total


def _nested_shape(value: Any, name: str) -> tuple[int, ...]:
    if isinstance(value, (int, float)):
        return ()
    if isinstance(value, (list, tuple)):
        if not value:
            return (0,)
        first = _nested_shape(value[0], name)
        for index, child in enumerate(value[1:], start=1):
            if _nested_shape(child, name) != first:
                raise ModelError(f"参数 {name} 嵌套形状不规则（第 {index} 项）")
        return (len(value),) + first
    raise ModelError(f"参数 {name} 类型不支持：{type(value).__name__}")


# ---------------------------------------------------------------------------
# 纯 Python 推理参照 + 推理辅助
# ---------------------------------------------------------------------------


def _matvec(vector: Sequence[float], matrix: Sequence[Sequence[float]], bias: Sequence[float]) -> list[float]:
    return [
        sum(value * weight for value, weight in zip(vector, row, strict=True)) + bias[index]
        for index, row in enumerate(matrix)
    ]


def _relu(values: Sequence[float]) -> list[float]:
    return [value if value > 0.0 else 0.0 for value in values]


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exp = math.exp(value)
    return exp / (1.0 + exp)


def _strict_mask(mask: Any, label: str, expected_length: int | None = None) -> list[bool]:
    """遮罩只收真正的布尔序列；整数 / 浮点 / 字符串一律拒绝（不做静默 bool 转换）。"""
    if isinstance(mask, (str, bytes, bytearray)) or not isinstance(mask, Sequence):
        raise ModelError(f"{label} 必须是布尔序列，实得 {type(mask).__name__}")
    if expected_length is not None and len(mask) != expected_length:
        raise ModelError(f"{label} 长度 {len(mask)} != {expected_length}")
    values: list[bool] = []
    for index, item in enumerate(mask):
        if type(item) is not bool:
            raise ModelError(
                f"{label}[{index}] 必须是 bool，实得 {type(item).__name__}：{item!r}"
            )
        values.append(item)
    return values


def _strict_finite(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ModelError(f"{label} 必须是实数，实得 {type(value).__name__}：{value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ModelError(f"{label} 必须是有限数，实得 {value!r}")
    return number


def _reject_python_bool_mix(value: Any, label: str) -> None:
    """仅用于 Python list/tuple：在 np.asarray 之前拒绝数字中混入 bool。

    原生 NumPy 数组不经过这个递归扫描，继续走高效 dtype 校验。Python 混合列表会被
    ``np.asarray`` 静默提升（例如 ``[1.0, True]`` -> float64），故必须先拦截。
    """
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            child_label = f"{label}[{index}]"
            if isinstance(item, (list, tuple)):
                _reject_python_bool_mix(item, child_label)
            elif isinstance(item, bool) or (
                type(item).__module__ == "numpy" and type(item).__name__ == "bool"
            ):
                raise ModelError(
                    f"{child_label} 混入布尔值 {item!r}；Python 数字列表不会静默提升 bool"
                )


def deterministic_choice(logits: Sequence[float], mask: Sequence[bool]) -> int:
    """合法候选中取最大 logit；平分按传入顺序取第一个；无合法候选 fail-closed。"""
    frozen_mask = _strict_mask(mask, "mask", len(logits))
    for index, logit in enumerate(logits):
        if isinstance(logit, bool) or not isinstance(logit, (int, float)):
            raise ModelError(
                f"logits[{index}] 必须是实数，实得 {type(logit).__name__}：{logit!r}"
            )
        if math.isnan(float(logit)):
            raise ModelError(f"logits[{index}] 不得为 NaN")
    best_index: int | None = None
    best_value = -math.inf
    for index, (logit, legal) in enumerate(zip(logits, frozen_mask, strict=True)):
        if not legal:
            continue
        value = _strict_finite(logit, f"logits[{index}]")
        if best_index is None or value > best_value:
            best_index = index
            best_value = value
    if best_index is None:
        raise ModelError("没有合法候选（遮罩全为 False）")
    return best_index


def sample_index(logits: Sequence[float], mask: Sequence[bool], rng: Any) -> int:
    """按合法候选 softmax 采样；单候选返回 0；遮罩 / 概率异常 fail-closed。"""
    frozen_mask = _strict_mask(mask, "mask", len(logits))
    legal = [index for index, allowed in enumerate(frozen_mask) if allowed]
    if not legal:
        raise ModelError("没有合法候选（遮罩全为 False）")
    for index in range(len(logits)):
        raw = logits[index]
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ModelError(
                f"logits[{index}] 必须是实数，实得 {type(raw).__name__}：{raw!r}"
            )
        if math.isnan(float(raw)):
            raise ModelError(f"logits[{index}] 不得为 NaN")
    if len(legal) == 1:
        value = _strict_finite(logits[legal[0]], f"logits[{legal[0]}]")
        return legal[0]
    values = [_strict_finite(logits[index], f"logits[{index}]") for index in legal]
    peak = max(values)
    weights = [math.exp(value - peak) for value in values]
    total = sum(weights)
    if not math.isfinite(total) or total <= 0.0:
        raise ModelError("合法候选 softmax 归一化失败")
    threshold = float(rng.random())
    if not 0.0 <= threshold < 1.0:
        raise ModelError(f"采样 RNG 返回 [0,1) 之外的数：{threshold!r}")
    cumulative = 0.0
    for index, weight in zip(legal, weights, strict=True):
        cumulative += weight / total
        if threshold < cumulative:
            return index
    return legal[-1]


class ReferenceModel:
    """同架构的**纯 Python** 推理参照（门禁测试用，不用于训练 / 不读 NumPy）。

    ``parameters`` 全是嵌套列表；只实现前向。测试可手工放稀疏权重验证“换价值头权重不改动作
    logit / 候选集变化不改价值 / 价值头不读动作特征”。数组布局与 ``NumpyModel`` 相同。
    """

    def __init__(self, config: ModelConfig | None = None, *, parameters: Mapping[str, Any] | None = None):
        self.config = config or ModelConfig()
        if parameters is None:
            self.parameters = self._zeros()
        else:
            expected = dict(parameter_shapes(self.config))
            if set(parameters) != set(expected):
                raise ModelError("ReferenceModel 参数名集合与配置不一致")
            self.parameters = {
                name: _copy_nested(parameters[name]) for name in expected
            }
            for name, shape in parameter_shapes(self.config):
                if _nested_shape(self.parameters[name], name) != shape:
                    raise ModelError(f"ReferenceModel 参数 {name} 形状不符")

    def _zeros(self) -> dict[str, Any]:
        def zeros(shape: tuple[int, ...]) -> Any:
            if not shape:
                return 0.0
            if len(shape) == 1:
                return [0.0] * shape[0]
            return [zeros(shape[1:]) for _ in range(shape[0])]

        return {name: zeros(shape) for name, shape in parameter_shapes(self.config)}

    def parameter_count(self) -> int:
        return count_parameters(self.parameters)

    def score(
        self, state: Sequence[float], actions: Sequence[Sequence[float]], mask: Sequence[bool]
    ) -> tuple[list[float], float]:
        if len(state) != self.config.state_dim:
            raise ModelError(f"状态特征维数 {len(state)} != {self.config.state_dim}")
        if len(actions) != len(mask):
            raise ModelError("actions 与 mask 长度不一致")
        if not actions:
            raise ModelError("候选个数 K 不能为 0")
        frozen_mask = _strict_mask(mask, "mask", len(actions))
        if not any(frozen_mask):
            raise ModelError("没有合法候选（遮罩全为 False）")
        for index, value in enumerate(state):
            _strict_finite(value, f"state[{index}]")
        for action_index, action in enumerate(actions):
            if len(action) != self.config.action_dim:
                raise ModelError(
                    f"动作特征维数 {len(action)} != {self.config.action_dim}"
                )
            for value_index, value in enumerate(action):
                _strict_finite(value, f"actions[{action_index}][{value_index}]")
        p = self.parameters
        hs1 = _relu(_matvec(state, p["state_w1"], p["state_b1"]))
        hs2 = _relu(_matvec(hs1, p["state_w2"], p["state_b2"]))
        value = _sigmoid(
            sum(value * weight for value, weight in zip(hs2, p["value_w"][0], strict=True))
            + p["value_b"][0]
        )
        logits: list[float] = []
        for action, legal in zip(actions, frozen_mask, strict=True):
            ha1 = _relu(_matvec(action, p["action_w1"], p["action_b1"]))
            ha2 = _relu(_matvec(ha1, p["action_w2"], p["action_b2"]))
            policy_input = list(hs2) + list(ha2)
            hidden = _relu(_matvec(policy_input, p["policy_w1"], p["policy_b1"]))
            logit = (
                sum(value * weight for value, weight in zip(hidden, p["policy_w2"][0], strict=True))
                + p["policy_b2"][0]
            )
            logits.append(logit if legal else -math.inf)
        return logits, value

    def choose(
        self, state: Sequence[float], actions: Sequence[Sequence[float]], mask: Sequence[bool]
    ) -> int:
        logits, _ = self.score(state, actions, mask)
        return deterministic_choice(logits, _strict_mask(mask, "mask", len(logits)))


def _copy_nested(value: Any) -> Any:
    if isinstance(value, list):
        return [_copy_nested(child) for child in value]
    return value


# ---------------------------------------------------------------------------
# NumPy 训练 / 数值面（顶层不 import numpy）
# ---------------------------------------------------------------------------


def _require_numpy() -> Any:
    try:
        import numpy as np
    except ImportError as error:  # pragma: no cover - 门禁环境走不到
        raise ModelError(
            "NumPyModel 需要训练 venv 的 NumPy（仓内门禁 .venv 不装 NumPy；"
            "测试只用 ReferenceModel）"
        ) from error
    return np


def _strict_float_array(value: Any, label: str) -> Any:
    np = _require_numpy()
    if not isinstance(value, np.ndarray):
        _reject_python_bool_mix(value, label)
    try:
        raw = np.asarray(value)
    except (TypeError, ValueError) as error:
        raise ModelError(f"{label} 不是规则数值数组：{error}") from error
    if not np.issubdtype(raw.dtype, np.floating):
        raise ModelError(f"{label} 必须是浮点数组，实得 dtype={raw.dtype}")
    if not bool(np.all(np.isfinite(raw))):
        raise ModelError(f"{label} 含非有限数")
    return raw.astype(np.float64, copy=False)


def _strict_bool_array(value: Any, label: str) -> Any:
    np = _require_numpy()
    try:
        raw = np.asarray(value)
    except (TypeError, ValueError) as error:
        raise ModelError(f"{label} 不是规则布尔数组：{error}") from error
    if raw.dtype != np.bool_:
        raise ModelError(f"{label} 必须是布尔数组，实得 dtype={raw.dtype}")
    return raw


def _strict_float_vector(value: Any, label: str, expected: int) -> Any:
    np = _require_numpy()
    raw = _strict_float_array(value, label)
    if raw.ndim != 1 or raw.shape[0] != expected:
        raise ModelError(f"{label} 形状必须是 ({expected},)，实得 {raw.shape}")
    return raw


def _strict_int_vector(value: Any, label: str, expected: int) -> Any:
    np = _require_numpy()
    if not isinstance(value, np.ndarray):
        _reject_python_bool_mix(value, label)
    try:
        raw = np.asarray(value)
    except (TypeError, ValueError) as error:
        raise ModelError(f"{label} 不是规则整数数组：{error}") from error
    if not np.issubdtype(raw.dtype, np.integer) or np.issubdtype(raw.dtype, np.bool_):
        raise ModelError(f"{label} 必须是整数数组（不能是浮点 / 布尔），实得 dtype={raw.dtype}")
    if raw.ndim != 1 or raw.shape[0] != expected:
        raise ModelError(f"{label} 形状必须是 ({expected},)，实得 {raw.shape}")
    return raw.astype(np.int64, copy=False)


class NumpyModel:
    """NumPy 共享 MLP：前向、候选遮罩、采样、PPO / 价值 BCE 反向、保存加载。"""

    def __init__(
        self,
        config: ModelConfig | None = None,
        *,
        seed: int = 0,
        parameters: Mapping[str, Any] | None = None,
    ) -> None:
        self._np = _require_numpy()
        self.config = config or ModelConfig()
        self.seed = int(seed)
        if parameters is None:
            self.parameters = self._initial_parameters(self.seed)
        else:
            self.parameters = self._validate_parameters(parameters)
        self._validate_parameter_count()

    # -- 初始化 / 校验 -------------------------------------------------------

    def _initial_parameters(self, seed: int) -> dict[str, Any]:
        np = self._np
        if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
            raise ModelError(f"初始化 seed 必须是非负整数：{seed!r}")
        rng = np.random.Generator(np.random.PCG64(seed))
        params: dict[str, Any] = {}
        for name, shape in parameter_shapes(self.config):
            if name.startswith("value_") or name in {"policy_b2", "policy_w2"}:
                # 初始 value head 输出 0.5（BC 阶段不训练价值头）；动作头保留非零随机权重，
                # 让早测的最小 PPO 更新真实流过共享主干。
                if name == "policy_w2":
                    fan_in = shape[1]
                    params[name] = rng.normal(0.0, math.sqrt(1.0 / fan_in), size=shape)
                else:
                    params[name] = np.zeros(shape, dtype=np.float64)
                continue
            if len(shape) == 2:
                fan_in = shape[1]
                params[name] = rng.normal(0.0, math.sqrt(2.0 / fan_in), size=shape)
            else:
                params[name] = np.zeros(shape, dtype=np.float64)
        return params

    def _validate_parameters(self, parameters: Mapping[str, Any]) -> dict[str, Any]:
        np = self._np
        expected = dict(parameter_shapes(self.config))
        if set(parameters) != set(expected):
            raise ModelError("模型参数名集合与配置不一致")
        result: dict[str, Any] = {}
        for name, shape in parameter_shapes(self.config):
            array = np.asarray(parameters[name], dtype=np.float64)
            if tuple(array.shape) != shape:
                raise ModelError(f"模型参数 {name} 形状 {array.shape} != {shape}")
            if not np.all(np.isfinite(array)):
                raise ModelError(f"模型参数 {name} 含非有限数")
            result[name] = array
        return result

    def _validate_parameter_count(self) -> None:
        count = count_parameters(self.parameters)
        expected = self.config.parameter_count()
        if count != expected:
            raise ModelError(f"模型参数计数 {count} != 配置 {expected}")
        if not PARAMETER_COUNT_MIN <= count <= PARAMETER_COUNT_MAX:
            raise ModelError(f"模型参数计数 {count} 不在 10 万～50 万内")

    def parameter_count(self) -> int:
        return count_parameters(self.parameters)

    # -- 前向 ---------------------------------------------------------------

    def _forward(
        self,
        states: Any,
        actions: Any,
        mask: Any = None,
        *,
        cache: bool = False,
    ) -> dict[str, Any]:
        np = self._np
        x = _strict_float_array(states, "states")
        if x.ndim == 1:
            x = x[None, :]
        if x.ndim != 2 or x.shape[1] != self.config.state_dim:
            raise ModelError(f"states 形状必须是 (B,{self.config.state_dim})，实得 {x.shape}")
        a = _strict_float_array(actions, "actions")
        if a.ndim == 2:
            a = a[None, :, :]
        if a.ndim != 3 or a.shape[2] != self.config.action_dim:
            raise ModelError(f"actions 形状必须是 (B,K,{self.config.action_dim})，实得 {a.shape}")
        batch, count = a.shape[:2]
        if x.shape[0] != batch:
            raise ModelError("states 与 actions 的 batch 维不一致")
        if count == 0:
            raise ModelError("候选个数 K 不能为 0")
        if mask is None:
            legal = np.ones((batch, count), dtype=bool)
        else:
            raw_mask = _strict_bool_array(mask, "mask")
            if raw_mask.ndim == 1:
                raw_mask = raw_mask[None, :]
            if tuple(raw_mask.shape) != (batch, count):
                raise ModelError(f"mask 形状必须是 {(batch, count)}，实得 {raw_mask.shape}")
            if not bool(np.all(np.any(raw_mask, axis=1))):
                raise ModelError("存在没有合法候选的样本（mask 整行 False）")
            legal = raw_mask
        p = self.parameters
        zs1 = x @ p["state_w1"].T + p["state_b1"]
        hs1 = np.maximum(zs1, 0.0)
        zs2 = hs1 @ p["state_w2"].T + p["state_b2"]
        hs2 = np.maximum(zs2, 0.0)
        value_logit = (hs2 @ p["value_w"].T + p["value_b"])[:, 0]
        value = np.empty_like(value_logit)
        non_negative = value_logit >= 0.0
        value[non_negative] = 1.0 / (
            1.0 + np.exp(-value_logit[non_negative])
        )
        exp_negative = np.exp(value_logit[~non_negative])
        value[~non_negative] = exp_negative / (1.0 + exp_negative)

        flat = a.reshape(batch * count, self.config.action_dim)
        za1 = flat @ p["action_w1"].T + p["action_b1"]
        ha1 = np.maximum(za1, 0.0)
        za2 = ha1 @ p["action_w2"].T + p["action_b2"]
        ha2 = np.maximum(za2, 0.0).reshape(
            batch, count, self.config.action_hidden[-1]
        )
        hs2_repeated = np.broadcast_to(hs2[:, None, :], (batch, count, hs2.shape[1]))
        policy_input = np.concatenate((hs2_repeated, ha2), axis=2)
        zp = policy_input @ p["policy_w1"].T + p["policy_b1"]
        hp = np.maximum(zp, 0.0)
        logits = (hp @ p["policy_w2"].T + p["policy_b2"])[:, :, 0]
        masked = np.where(legal, logits, -np.inf)
        result: dict[str, Any] = {
            "logits": logits,
            "logits_masked": masked,
            "value": value,
            "value_logit": value_logit,
            "mask": legal,
        }
        if cache:
            result.update(
                {
                    "states": x,
                    "actions": a,
                    "action_flat": flat,
                    "zs1": zs1,
                    "hs1": hs1,
                    "zs2": zs2,
                    "hs2": hs2,
                    "value_logit": value_logit,
                    "za1": za1,
                    "ha1": ha1,
                    "za2": za2,
                    "ha2": ha2,
                    "policy_input": policy_input,
                    "zp": zp,
                    "hp": hp,
                    "batch": batch,
                    "count": count,
                }
            )
        return result

    def score(
        self, state: Sequence[float], actions: Sequence[Sequence[float]], mask: Sequence[bool]
    ) -> tuple[Any, float]:
        """单询问：返回带遮罩的 logits（ndarray）与价值标量。

        只接受 ``state(1D,S) / actions(2D,K,A) / mask(1D,K)``；任何 batch 维（哪怕 B=1）
        都拒绝，避免静默只返回第一条。批量推理请调用 :meth:`forward_arrays`。
        """
        np = self._np
        try:
            shapes = (
                np.asarray(state).ndim,
                np.asarray(actions).ndim,
                np.asarray(mask).ndim,
            )
        except (TypeError, ValueError) as error:
            raise ModelError(f"score 单询问输入形状不规则：{error}") from error
        if shapes != (1, 2, 1):
            raise ModelError(
                "NumpyModel.score 只接受单询问 state(1D)/actions(2D)/mask(1D)，"
                f"实得 ndim={shapes}；批量推理请用 forward_arrays"
            )
        forward = self._forward(state, actions, mask)
        return forward["logits_masked"][0], float(forward["value"][0])

    def forward_arrays(self, states: Any, actions: Any, mask: Any = None) -> dict[str, Any]:
        """批量前向（不建反向 cache）；返回 logits / 带遮罩 logits / value。"""
        return self._forward(states, actions, mask, cache=False)

    # -- 损失 / 反传 ---------------------------------------------------------

    def loss_and_gradients(
        self,
        states: Any,
        actions: Any,
        mask: Any,
        chosen: Any,
        old_logprobs: Any,
        advantages: Any,
        value_labels: Any,
        *,
        clip: float = 0.2,
        value_coef: float = 0.5,
    ) -> dict[str, Any]:
        """PPO-Clip 动作损失 + BCE 价值损失，返回总损失与分析梯度。

        - 动作损失**只**对传入的 chosen（学习座位 PLAY_PHASE 的合法动作）计算；
        - 价值标签必须是 1 / 0 / 0.5（胜 / 负 / 合法平局）；BCE 逐样本平均；
        - 共享状态主干同时收到两类梯度（有意多任务，不隔离）；
        - 不做优势批内标准化、无熵项、无 GAE。
        """
        np = self._np
        if not 0.0 < clip < 1.0:
            raise ModelError(f"clip 必须在 (0,1)：{clip}")
        if not math.isfinite(value_coef) or value_coef < 0.0:
            raise ModelError(f"value_coef 必须非负有限：{value_coef}")
        # 训练批必须显式给出 (B,S)/(B,K,A)/(B,K)；不做隐式升维或跨批广播。
        try:
            ndims = (
                np.asarray(states).ndim,
                np.asarray(actions).ndim,
                np.asarray(mask).ndim,
            )
        except (TypeError, ValueError) as error:
            raise ModelError(f"训练批数组形状不规则：{error}") from error
        if ndims != (2, 3, 2):
            raise ModelError(
                "训练输入形状必须是 states(B,S) / actions(B,K,A) / mask(B,K)，"
                f"实得 {ndims}"
            )
        forward = self._forward(states, actions, mask, cache=True)
        legal = forward["mask"]
        batch, count = forward["batch"], forward["count"]
        chosen_array = _strict_int_vector(chosen, "chosen", batch)
        old = _strict_float_vector(old_logprobs, "old_logprobs", batch)
        adv = _strict_float_vector(advantages, "advantages", batch)
        labels = validate_value_labels(value_labels, expected_length=batch)
        if np.any(chosen_array < 0) or np.any(chosen_array >= count):
            raise ModelError("chosen 候选下标越界")
        if not bool(np.all(legal[np.arange(batch), chosen_array])):
            raise ModelError("chosen 指向被遮罩的候选")

        masked = forward["logits_masked"]
        row_max = np.max(masked, axis=1)
        shifted = np.where(legal, masked - row_max[:, None], -np.inf)
        exp_values = np.where(legal, np.exp(shifted), 0.0)
        partition = np.sum(exp_values, axis=1)
        probs = exp_values / partition[:, None]
        chosen_logits = masked[np.arange(batch), chosen_array]
        logprobs = chosen_logits - (row_max + np.log(partition))
        ratio = np.exp(logprobs - old)
        surrogate_1 = ratio * adv
        clipped_ratio = np.clip(ratio, 1.0 - clip, 1.0 + clip)
        surrogate_2 = clipped_ratio * adv
        policy_loss = -float(np.mean(np.minimum(surrogate_1, surrogate_2)))
        # 只统计未被 clip 的样本梯度（min 选到 clip 分支时动作损失导数为 0）。
        active = surrogate_1 <= surrogate_2
        dlogp = np.where(active, -adv * ratio / batch, 0.0)

        one_hot = np.zeros((batch, count), dtype=np.float64)
        one_hot[np.arange(batch), chosen_array] = 1.0
        dlogits = dlogp[:, None] * (one_hot - probs)
        dlogits = np.where(legal, dlogits, 0.0)

        value = forward["value"]
        value_logit = forward["value_logit"]
        # 基于 logits 的稳定 BCE（软标签 1/0/0.5）：max(z,0) - z*y + log1p(exp(-|z|))。
        # 不走“先 sigmoid 再 log”的在 0/1 处截断路径，极端正负 logits 仍有限。
        value_loss = float(
            np.mean(
                np.maximum(value_logit, 0.0)
                - value_logit * labels
                + np.log1p(np.exp(-np.abs(value_logit)))
            )
        )
        if not math.isfinite(value_loss):
            raise ModelError(f"价值 BCE 出现非有限值：{value_loss!r}")
        total_loss = policy_loss + value_coef * value_loss
        dz_value = (value - labels) / batch * value_coef

        p = self.parameters
        grads: dict[str, Any] = {}
        # value head: 只读状态主干 hs2。
        grads["value_w"] = (dz_value[:, None] * forward["hs2"]).sum(axis=0, keepdims=True)
        grads["value_b"] = np.array([dz_value.sum()], dtype=np.float64)
        dhs2_value = dz_value[:, None] * p["value_w"]

        # policy head。
        dzp = dlogits[:, :, None] * p["policy_w2"]
        dzp = np.where(forward["zp"] > 0.0, dzp, 0.0)
        dzp_flat = dzp.reshape(batch * count, -1)
        pin_flat = forward["policy_input"].reshape(batch * count, -1)
        grads["policy_w2"] = (
            (dlogits[:, :, None] * forward["hp"])
            .sum(axis=(0, 1))
            .reshape(1, -1)
        )
        grads["policy_b2"] = np.array([dlogits.sum()], dtype=np.float64)
        grads["policy_w1"] = dzp_flat.T @ pin_flat
        grads["policy_b1"] = dzp_flat.sum(axis=0)
        dpin = dzp @ p["policy_w1"]
        dhs2_policy = dpin[:, :, : self.config.state_hidden[-1]].sum(axis=1)
        dha2 = dpin[:, :, self.config.state_hidden[-1] :]

        # action trunk。
        dza2 = np.where(forward["za2"].reshape(batch, count, -1) > 0.0, dha2, 0.0)
        dza2_flat = dza2.reshape(batch * count, -1)
        ha1_flat = forward["ha1"]
        grads["action_w2"] = dza2_flat.T @ ha1_flat
        grads["action_b2"] = dza2_flat.sum(axis=0)
        dha1 = dza2 @ p["action_w2"]
        dza1 = np.where(
            forward["za1"] > 0.0, dha1.reshape(batch * count, -1), 0.0
        )
        grads["action_w1"] = dza1.T @ forward["action_flat"]
        grads["action_b1"] = dza1.sum(axis=0)

        # 共享状态主干：动作 + 价值两路梯度相加（不是隔离）。
        dhs2 = dhs2_policy + dhs2_value
        dzs2 = np.where(forward["zs2"] > 0.0, dhs2, 0.0)
        grads["state_w2"] = dzs2.T @ forward["hs1"]
        grads["state_b2"] = dzs2.sum(axis=0)
        dhs1 = dzs2 @ p["state_w2"]
        dzs1 = np.where(forward["zs1"] > 0.0, dhs1, 0.0)
        grads["state_w1"] = dzs1.T @ forward["states"]
        grads["state_b1"] = dzs1.sum(axis=0)

        if set(grads) != set(p):  # pragma: no cover - 自检
            raise ModelError("梯度键集合与参数不一致")
        return {
            "total_loss": total_loss,
            "policy_loss": policy_loss,
            "value_loss": value_loss,
            "gradients": grads,
            "mean_ratio": float(np.mean(ratio)),
            "clipped_fraction": float(np.mean(~active)),
            "value_mean": float(np.mean(value)),
            "value_logit_min": float(np.min(value_logit)),
            "value_logit_max": float(np.max(value_logit)),
            "mean_logprob": float(np.mean(logprobs)),
        }

    # -- 保存 / 加载 ---------------------------------------------------------

    def weights_sha256(self) -> str:
        np = self._np
        digest = hashlib.sha256()
        for name, shape in parameter_shapes(self.config):
            array = np.ascontiguousarray(self.parameters[name])
            digest.update(name.encode("utf-8"))
            digest.update(repr(tuple(shape)).encode("ascii"))
            digest.update(array.tobytes())
        return digest.hexdigest()

def validate_value_labels(labels: Any, *, expected_length: int | None = None) -> Any:
    """价值标签只收胜 1 / 负 0 / 合法平局 0.5；不允许字符串 / 布尔 / 隐式广播。

    整型 0/1 是精确标签，可以接收；任何其他值（含 0.25、2、NaN、inf）都 fail-closed。
    """
    np = _require_numpy()
    if not isinstance(labels, np.ndarray):
        _reject_python_bool_mix(labels, "value_labels")
    try:
        raw = np.asarray(labels)
    except (TypeError, ValueError) as error:
        raise ModelError(f"value_labels 不是规则数值数组：{error}") from error
    if raw.dtype == np.bool_ or not (
        np.issubdtype(raw.dtype, np.floating) or np.issubdtype(raw.dtype, np.integer)
    ):
        raise ModelError(f"value_labels 必须是实数数组，实得 dtype={raw.dtype}")
    if raw.ndim != 1:
        raise ModelError(f"value_labels 必须是一维，实得 {raw.shape}")
    if expected_length is not None and raw.shape[0] != expected_length:
        raise ModelError(
            f"value_labels 长度 {raw.shape[0]} != batch {expected_length}（禁止隐式广播）"
        )
    values = raw.astype(np.float64, copy=False)
    if not bool(np.all(np.isfinite(values))):
        raise ModelError("value_labels 含非有限数")
    if not bool(np.all(np.isin(values, (0.0, 0.5, 1.0)))):
        raise ModelError("value_labels 只允许 1 / 0 / 0.5")
    return values


class AdamWState:
    """AdamW 一阶 / 二阶矩与步数（可在检查点中与模型一起保存）。"""

    def __init__(self, parameters: Mapping[str, Any]) -> None:
        np = _require_numpy()
        self.step = 0
        self.m = {name: np.zeros_like(value) for name, value in parameters.items()}
        self.v = {name: np.zeros_like(value) for name, value in parameters.items()}


class AdamW:
    """最小 AdamW（票 02 早测用；也按 spec 超参给票 03/04 复用）。"""

    def __init__(
        self,
        parameters: Mapping[str, Any],
        *,
        lr: float = 3e-4,
        weight_decay: float = 1e-4,
        betas: tuple[float, float] = (0.9, 0.999),
        eps: float = 1e-8,
        max_grad_norm: float = 0.5,
    ) -> None:
        if lr <= 0.0 or weight_decay < 0.0 or eps <= 0.0:
            raise ModelError("AdamW 超参非法")
        if not 0.0 <= betas[0] < 1.0 or not 0.0 <= betas[1] < 1.0:
            raise ModelError("AdamW beta 非法")
        self.lr = float(lr)
        self.weight_decay = float(weight_decay)
        self.betas = betas
        self.eps = float(eps)
        self.max_grad_norm = float(max_grad_norm)
        self.state = AdamWState(parameters)

    def step(self, parameters: Mapping[str, Any], gradients: Mapping[str, Any]) -> dict[str, float]:
        np = _require_numpy()
        if set(parameters) != set(gradients) or set(parameters) != set(self.state.m):
            raise ModelError("AdamW 参数 / 梯度键不一致")
        total_norm_sq = 0.0
        for name in parameters:
            grad = np.asarray(gradients[name], dtype=np.float64)
            if tuple(grad.shape) != tuple(parameters[name].shape):
                raise ModelError(f"梯度 {name} 形状与参数不一致")
            if not np.all(np.isfinite(grad)):
                raise ModelError(f"梯度 {name} 含非有限数")
            total_norm_sq += float(np.sum(grad * grad))
        total_norm = math.sqrt(total_norm_sq)
        scale = 1.0
        if self.max_grad_norm > 0.0 and total_norm > self.max_grad_norm:
            scale = self.max_grad_norm / (total_norm + 1e-12)
        self.state.step += 1
        step = self.state.step
        beta1, beta2 = self.betas
        bias_correction1 = 1.0 - beta1**step
        bias_correction2 = 1.0 - beta2**step
        lr = self.lr
        for name, value in parameters.items():
            grad = np.asarray(gradients[name], dtype=np.float64) * scale
            m = self.state.m[name] = beta1 * self.state.m[name] + (1.0 - beta1) * grad
            v = self.state.v[name] = beta2 * self.state.v[name] + (1.0 - beta2) * (grad * grad)
            update = (m / bias_correction1) / (np.sqrt(v / bias_correction2) + self.eps)
            if self.weight_decay:
                value *= 1.0 - lr * self.weight_decay
            value -= lr * update
        return {"grad_norm": total_norm, "clipped_grad_scale": scale}


# ---------------------------------------------------------------------------
# manifest / 保存加载
# ---------------------------------------------------------------------------


def _manifest_base(
    model: NumpyModel,
    *,
    code_commit: str | None,
    environment: Mapping[str, Any] | None,
) -> dict[str, Any]:
    return {
        "format_version": MODEL_FORMAT_VERSION,
        "architecture": MODEL_ARCHITECTURE,
        "config": {
            "state_dim": model.config.state_dim,
            "action_dim": model.config.action_dim,
            "state_hidden": list(model.config.state_hidden),
            "action_hidden": list(model.config.action_hidden),
            "policy_hidden": model.config.policy_hidden,
        },
        "parameter_count": model.parameter_count(),
        "parameter_count_expected": model.config.parameter_count(),
        "weights_sha256": model.weights_sha256(),
        "feature_schema_sha": FEATURE_SCHEMA_SHA,
        "feature_encoder_sha": FEATURE_ENCODER_SHA,
        "init_seed": model.seed,
        "code_commit": code_commit,
        "environment": dict(environment or {}),
        "array_names": [name for name, _ in parameter_shapes(model.config)],
    }


def model_manifest(
    model: NumpyModel,
    *,
    code_commit: str | None = None,
    environment: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """模型清单（数组名 / 形状 / 版本 / 参数计数 / 代码与环境摘要入口）。"""
    manifest = _manifest_base(model, code_commit=code_commit, environment=environment)
    manifest["arrays"] = [
        {"name": name, "shape": list(shape), "dtype": "float64"}
        for name, shape in parameter_shapes(model.config)
    ]
    return manifest


def save_model(
    model: NumpyModel,
    directory: str | Path,
    *,
    code_commit: str | None = None,
    environment: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """把模型数组与 manifest 写入目录（``arrays.npz`` + ``manifest.json``）。"""
    np = _require_numpy()
    target = Path(directory)
    if target.exists() and not target.is_dir():
        raise ModelError(f"模型输出路径不是目录：{target}")
    target.mkdir(parents=True, exist_ok=True)
    manifest = model_manifest(model, code_commit=code_commit, environment=environment)
    array_path = target / "arrays.npz"
    np.savez(array_path, **{name: model.parameters[name] for name, _ in parameter_shapes(model.config)})
    # np.savez 的 zip 时间戳不稳定，清单记录的是数组内容哈希（weights_sha256）。
    manifest["arrays_file"] = array_path.name
    (target / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


def load_model(directory: str | Path) -> NumpyModel:
    """读取并校验 ``manifest.json`` + ``arrays.npz``，形状 / 哈希 / 参数量不符即失败。"""
    np = _require_numpy()
    target = Path(directory)
    manifest_path = target / "manifest.json"
    arrays_path = target / "arrays.npz"
    if not manifest_path.is_file() or not arrays_path.is_file():
        raise ModelError(f"模型目录缺少 manifest.json / arrays.npz：{target}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ModelError(f"manifest 不是合法 JSON：{error}") from error
    if not isinstance(manifest, dict) or manifest.get("format_version") != MODEL_FORMAT_VERSION:
        raise ModelError("模型 manifest 版本不认识")
    if manifest.get("architecture") != MODEL_ARCHITECTURE:
        raise ModelError(f"模型架构不认识：{manifest.get('architecture')!r}")
    if manifest.get("feature_schema_sha") != FEATURE_SCHEMA_SHA:
        raise ModelError("模型 manifest 的 feature_schema_sha 与当前特征 schema 不符")
    if manifest.get("feature_encoder_sha") != FEATURE_ENCODER_SHA:
        raise ModelError("模型 manifest 的 feature_encoder_sha 与当前编码器不符")
    config_raw = manifest.get("config")
    if not isinstance(config_raw, dict):
        raise ModelError("模型 manifest 缺少 config")
    try:
        config = ModelConfig(
            state_dim=int(config_raw["state_dim"]),
            action_dim=int(config_raw["action_dim"]),
            state_hidden=tuple(int(v) for v in config_raw["state_hidden"]),
            action_hidden=tuple(int(v) for v in config_raw["action_hidden"]),
            policy_hidden=int(config_raw["policy_hidden"]),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ModelError(f"模型 config 字段非法：{error}") from error
    expected = dict(parameter_shapes(config))
    if manifest.get("parameter_count") != config.parameter_count():
        raise ModelError("模型 manifest 参数计数与配置不符")
    if not PARAMETER_COUNT_MIN <= config.parameter_count() <= PARAMETER_COUNT_MAX:
        raise ModelError("模型参数计数不在 10 万～50 万内")
    try:
        with np.load(arrays_path, allow_pickle=False) as archive:
            names = set(archive.files)
            if names != set(expected):
                raise ModelError(
                    f"模型数组名集合不符：缺 {sorted(set(expected) - names)}，"
                    f"多 {sorted(names - set(expected))}"
                )
            parameters = {
                name: np.asarray(archive[name], dtype=np.float64) for name in expected
            }
    except (OSError, ValueError) as error:
        raise ModelError(f"模型数组文件读取失败：{error}") from error
    for name, shape in expected.items():
        if tuple(parameters[name].shape) != shape:
            raise ModelError(f"模型数组 {name} 形状不符")
    model = NumpyModel(config, seed=int(manifest.get("init_seed", 0)), parameters=parameters)
    actual = model.weights_sha256()
    if actual != manifest.get("weights_sha256"):
        raise ModelError("模型数组内容 hash 与 manifest 不符")
    return model

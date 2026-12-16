"""Q 尺子的版本表（``q-eval-vN``；ai-qeval 票 04 / spec §2.4 / §2.7）。

把 tool 侧 data 模块（:mod:`ai_eval.qweights_data`，由 ``tools/sgs_train/qeval.py`` 生成）
里的**整数字面量**读成 :class:`ai_eval.qreadout.QModel`：

    Q(s, a) = sigmoid((b + Σ_f w_f · f(s, a)) / T)

- ``Q_EVAL_V1``：``q-eval-v1`` 草稿（票 04；门 1 由票 07 签）。权重表只读；表里没有的键
  由 :meth:`QModel.weight` 回落 :func:`ai_eval.qreadout.q_anchor`（0 样本不归零）。
- ``ANCHOR_MODEL``（``q-eval-anchors-v1``）：票 01 manifest v1 的锚，不在本模块构造，
  仍由 :mod:`ai_eval.qreadout` 提供。
- ``Q_MODELS`` / ``q_model(name)``：按名字取版本（未知名字 fail-closed，不静默回退锚）。

**不进决策路径**：本模块只在 tool 侧；``src/sgs/agents/heuristic.py`` 不 import 它
（``tests/test_ai_qeval.py`` 的源码扫描钉住）。
"""

from __future__ import annotations

from types import MappingProxyType

from .qreadout import ANCHOR_MODEL, QModel
from .qweights_data import (
    Q_EVAL_V1_COMPLETE,
    Q_EVAL_V1_ERRORS,
    Q_EVAL_V1_FEATURES_SHA256,
    Q_EVAL_V1_GAMES,
    Q_EVAL_V1_HEURISTIC_SHA256,
    Q_EVAL_V1_INTERCEPT_LAMBDA,
    Q_EVAL_V1_INTERCEPT_MILLI,
    Q_EVAL_V1_LAMBDA,
    Q_EVAL_V1_MANIFEST_V1_SHA256,
    Q_EVAL_V1_NAME,
    Q_EVAL_V1_REFERENCE_COMMIT,
    Q_EVAL_V1_REFERENCE_WEIGHTS_SHA256,
    Q_EVAL_V1_ROWS,
    Q_EVAL_V1_SAMPLES,
    Q_EVAL_V1_SEED_SHA256,
    Q_EVAL_V1_STATUS,
    Q_EVAL_V1_TEMPERATURE,
    Q_WEIGHT_SCALE,
)

__all__ = ["Q_EVAL_V1", "Q_EVAL_V1_META", "Q_MODELS", "q_model"]


def _weights_from_rows(rows: tuple[tuple[str, int], ...]) -> dict[str, float]:
    """整数行 → score 单位权重（与 ``weights.read_table`` 同一条刻度）。"""
    weights: dict[str, float] = {}
    for key, value in rows:
        if not isinstance(key, str) or "|" not in key:
            raise ValueError(f"q-eval 权重行的键不合法：{key!r}")
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"q-eval 权重行的值不是整数：{key!r}={value!r}")
        if key in weights:
            raise ValueError(f"q-eval 权重行的键重复：{key!r}")
        weights[key] = value / Q_WEIGHT_SCALE
    return weights


Q_EVAL_V1 = QModel(
    name=Q_EVAL_V1_NAME,
    weights=_weights_from_rows(Q_EVAL_V1_ROWS),
    temperature=Q_EVAL_V1_TEMPERATURE,
    intercept=Q_EVAL_V1_INTERCEPT_MILLI / Q_WEIGHT_SCALE,
)
"""``q-eval-v1`` 草稿读数模型（票 04；未冻结、不进决策）。"""

Q_EVAL_V1_META = MappingProxyType(
    {
        "name": Q_EVAL_V1_NAME,
        "status": Q_EVAL_V1_STATUS,
        "weight_scale": Q_WEIGHT_SCALE,
        "lambda": Q_EVAL_V1_LAMBDA,
        "intercept_lambda": Q_EVAL_V1_INTERCEPT_LAMBDA,
        "samples": Q_EVAL_V1_SAMPLES,
        "games": Q_EVAL_V1_GAMES,
        "errors": Q_EVAL_V1_ERRORS,
        "complete": Q_EVAL_V1_COMPLETE,
        "seed_sha256": Q_EVAL_V1_SEED_SHA256,
        "reference_commit": Q_EVAL_V1_REFERENCE_COMMIT,
        "heuristic_sha256": Q_EVAL_V1_HEURISTIC_SHA256,
        "reference_weights_sha256": Q_EVAL_V1_REFERENCE_WEIGHTS_SHA256,
        "features_sha256": Q_EVAL_V1_FEATURES_SHA256,
        "manifest_v1_sha256": Q_EVAL_V1_MANIFEST_V1_SHA256,
    }
)
"""``q-eval-v1`` 的版本自证（与生成的 ``qweights_data.py`` 同源；报告 / 台账引用）。"""

Q_MODELS = MappingProxyType(
    {
        ANCHOR_MODEL.name: ANCHOR_MODEL,
        Q_EVAL_V1.name: Q_EVAL_V1,
    }
)
"""已加载的 Q 尺子版本表（锚 + ``q-eval-v1`` 草稿）。"""


def q_model(name: str) -> QModel:
    """按名字取版本；未知名字 fail-closed（不静默回退锚）。"""
    try:
        return Q_MODELS[name]
    except KeyError as error:
        known = "、".join(Q_MODELS)
        raise ValueError(f"未知的 Q 尺子版本：{name!r}（已登记：{known}）") from error

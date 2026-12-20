"""共享 MLP 推理边界（ai-neural-pilot 票 02 / spec §4.4）。

纯 Python（不 import NumPy）：用同架构的 :class:`ReferenceModel` 测试参数计数、确定性 argmax
与平分、可变候选 / 遮罩 / 单候选 / 空候选、价值头与动作头边界（换价值权重不改动作 logit、
候选集变化不改价值、价值头不读动作特征）。训练与数值梯度由 ``verify_numeric.py`` 在训练
venv 单独跑。
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT / "tools", ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from sgs_neural.features import ACTION_FEATURE_DIM, STATE_FEATURE_DIM  # noqa: E402
from sgs_neural.model import (  # noqa: E402
    ModelConfig,
    ModelError,
    ReferenceModel,
    count_parameters,
    deterministic_choice,
    parameter_shapes,
    sample_index,
)

STATE = [0.0] * STATE_FEATURE_DIM
ACTION = [0.0] * ACTION_FEATURE_DIM


def _probe_model() -> ReferenceModel:
    """只接通 state[0]、action[0] 与 value 的稀疏权重（其余为 0）。"""
    model = ReferenceModel()
    p = model.parameters
    p["state_w1"][0][0] = 1.0
    p["state_w2"][0][0] = 1.0
    p["value_w"][0][0] = 1.0
    p["value_b"][0] = -0.5
    p["action_w1"][0][0] = 1.0
    p["action_w2"][0][0] = 1.0
    # policy input = [state_hidden 128, action_hidden 64]；把 action_hidden[0] 接到 logit。
    p["policy_w1"][0][128] = 1.0
    p["policy_w2"][0][0] = 1.0
    return model


def _state(first: float) -> list[float]:
    vector = list(STATE)
    vector[0] = first
    return vector


def _actions(*first_values: float) -> list[list[float]]:
    vectors = []
    for first in first_values:
        vector = list(ACTION)
        vector[0] = first
        vectors.append(vector)
    return vectors


class _FixedRng:
    def __init__(self, value: float) -> None:
        self.value = value

    def random(self) -> float:
        return self.value


def test_parameter_count_is_in_the_signed_range_and_value_reads_only_state() -> None:
    config = ModelConfig()
    shapes = dict(parameter_shapes(config))
    assert shapes["state_w1"] == (128, STATE_FEATURE_DIM)
    assert shapes["action_w1"] == (64, ACTION_FEATURE_DIM)
    assert shapes["policy_w1"] == (64, 128 + 64)
    assert shapes["value_w"] == (1, 128), "价值头只接状态主干，不接动作特征"
    assert config.parameter_count() == 285_954
    assert 100_000 <= config.parameter_count() <= 500_000
    model = ReferenceModel(config)
    assert count_parameters(model.parameters) == config.parameter_count()
    assert model.parameter_count() == config.parameter_count()


def test_changing_value_head_weights_does_not_change_action_logits() -> None:
    model = _probe_model()
    state = _state(2.0)
    actions = _actions(1.0, 3.0)
    mask = [True, True]
    logits_before, value_before = model.score(state, actions, mask)
    assert value_before != 0.5
    chosen_before = model.choose(state, actions, mask)

    model.parameters["value_w"][0][0] = 0.25
    model.parameters["value_b"][0] = -1.25
    logits_after, value_after = model.score(state, actions, mask)
    assert logits_after == logits_before
    assert value_after != value_before
    assert model.choose(state, actions, mask) == chosen_before


def test_value_does_not_read_action_features_or_candidate_set() -> None:
    model = _probe_model()
    state = _state(2.0)
    mask = [True, True]
    _logits, value = model.score(state, _actions(1.0, 3.0), mask)
    _logits_one, value_one = model.score(state, _actions(1.0), [True])
    _logits_other, value_other = model.score(
        state, _actions(10.0, -4.0), mask
    )
    _logits_subset, value_subset = model.score(state, _actions(3.0), [True])
    assert value == value_one == value_other == value_subset
    _logits_changed, value_changed = model.score(
        _state(1.0), _actions(1.0), [True]
    )
    assert value_changed != value


def test_candidate_order_is_equivariant_and_ties_break_on_input_order() -> None:
    model = _probe_model()
    state = _state(2.0)
    actions = _actions(1.0, 3.0, 2.0)
    mask = [True, True, True]
    first = model.choose(state, actions, mask)
    reversed_choice = model.choose(
        state, list(reversed(actions)), list(reversed(mask))
    )
    assert first == 1
    assert reversed_choice == 1  # 3.0 在反向列表的下标 1

    tied = ReferenceModel()
    assert tied.choose(state, actions, mask) == 0
    assert deterministic_choice([1.0, 1.0, 1.0], [True, True, True]) == 0
    assert deterministic_choice([1.0, 1.0, 1.0], [False, True, True]) == 1


def test_single_candidate_and_mask_semantics() -> None:
    model = _probe_model()
    state = _state(2.0)
    actions = _actions(1.0, 5.0)
    logits, _value = model.score(state, actions, [True, False])
    assert logits[0] == pytest.approx(1.0)
    assert logits[1] == -math.inf
    assert deterministic_choice(logits, [True, False]) == 0
    single_logits, _value = model.score(state, _actions(2.0), [True])
    assert len(single_logits) == 1
    assert model.choose(state, _actions(2.0), [True]) == 0


def test_empty_and_all_masked_candidate_sets_fail_closed() -> None:
    model = ReferenceModel()
    state = _state(0.0)
    actions = _actions(0.0)
    with pytest.raises(ModelError):
        model.score(state, [], [])
    with pytest.raises(ModelError):
        model.choose(state, actions, [False])
    with pytest.raises(ModelError):
        deterministic_choice([], [])
    with pytest.raises(ModelError):
        deterministic_choice([1.0], [False])
    with pytest.raises(ModelError):
        deterministic_choice([math.nan], [True])


def test_sampling_only_draws_from_legal_candidates_and_single_is_fixed() -> None:
    assert sample_index([5.0], [True], _FixedRng(0.5)) == 0
    assert sample_index([100.0, 0.0], [False, True], _FixedRng(0.0)) == 1
    # 固定随机数 -> 按合法候选的 softmax 落在指定一侧。
    assert sample_index([10.0, 0.0], [True, True], _FixedRng(0.0)) == 0
    assert sample_index([10.0, 0.0], [True, True], _FixedRng(0.999999)) == 1
    with pytest.raises(ModelError):
        sample_index([1.0, 2.0], [False, False], _FixedRng(0.5))
    # 单候选退化不消耗随机数（也不关心 RNG 值）。
    assert sample_index([1.0], [True], _FixedRng(1.0)) == 0
    with pytest.raises(ModelError):
        sample_index([1.0, 2.0], [True, True], _FixedRng(1.0))
    with pytest.raises(ModelError):
        sample_index([math.inf, 0.0], [True, True], _FixedRng(0.5))


def test_masks_must_be_real_bools_and_are_not_coerced() -> None:
    model = ReferenceModel()
    state = _state(0.0)
    actions = _actions(1.0, 2.0)
    with pytest.raises(ModelError):
        model.score(state, actions, [1, 1])
    with pytest.raises(ModelError):
        model.score(state, actions, [1.0, 0.0])
    with pytest.raises(ModelError):
        deterministic_choice([1.0, 2.0], [1, 1])
    with pytest.raises(ModelError):
        sample_index([1.0, 2.0], [1, 1], _FixedRng(0.5))
    # 被遮罩的 -inf 允许；NaN 与非法类型任何位置都拒绝。
    assert deterministic_choice([1.0, -math.inf], [True, False]) == 0
    with pytest.raises(ModelError):
        deterministic_choice([math.nan, 1.0], [True, True])
    with pytest.raises(ModelError):
        deterministic_choice([1.0, "x"], [True, False])
    with pytest.raises(ModelError):
        sample_index([math.nan, 1.0], [True, True], _FixedRng(0.5))


def test_nonfinite_state_or_action_features_are_rejected() -> None:
    model = ReferenceModel()
    state = _state(0.0)
    actions = _actions(1.0)
    broken_state = list(state)
    broken_state[0] = math.nan
    with pytest.raises(ModelError):
        model.score(broken_state, actions, [True])
    broken_actions = [list(actions[0])]
    broken_actions[0][0] = math.inf
    with pytest.raises(ModelError):
        model.score(state, broken_actions, [True])


def test_actions_with_wrong_dimensions_and_bad_masks_fail() -> None:
    model = _probe_model()
    with pytest.raises(ModelError):
        model.score(_state(0.0), [[0.0] * (ACTION_FEATURE_DIM - 1)], [True])
    with pytest.raises(ModelError):
        model.score([0.0] * (STATE_FEATURE_DIM - 1), _actions(1.0), [True])
    with pytest.raises(ModelError):
        model.score(_state(0.0), _actions(1.0), [True, False])


def test_numpy_import_is_lazy_at_module_top_level() -> None:
    import sgs_neural.model as model_module

    source = Path(model_module.__file__).read_text(encoding="utf-8")
    top_level = [
        line
        for line in source.splitlines()
        if line.startswith("import numpy") or line.startswith("from numpy")
    ]
    assert top_level == []
    assert "def _require_numpy" in source

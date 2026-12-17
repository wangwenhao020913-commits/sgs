"""局势打分（V 读数；ai-value 票 01 / spec §1 ①② / §2.1–2.2 / §4）。

**V（局势打分）**是**局面级**的只读读数（`GLOSSARY.md`「局势打分」）：同一询问的所有候选
共享同一个数，不判这一手、不进决策：

    V(s) = sigmoid((b + Σ_{f∈s|} w_f · f(s)) / T)

- **版本**：:data:`V_EVAL_V1` = ``v-eval-v1``，绑定冻结的 ``q-eval-v1``：``w_f`` 读
  :data:`ai_eval.qmodels.Q_EVAL_V1` 的 ``s|`` 行（:meth:`ai_eval.qreadout.QModel.weight`
  语义：表里有读表值、缺键回落 :func:`ai_eval.qreadout.q_anchor`；**不复制权重表**）；
  ``b = -1.362``、``T = 5.0``。
- **特征**：只 ``s|`` 局面项，经 :func:`ai_eval.qreadout.q_state_features` 提取——与 Q
  读数同一条路径（不另算第二份），只读 ``PlayerView`` 的公开面 + 本人手牌。
- **输出**：:class:`VReading`——行动者所在阵营胜率 ``p_actor_side``，再按行动者是否地主
  （与 ``s|actor_landlord`` 同源）折成阵营分布 ``p_landlord`` / ``p_farmer``（和 = 1）。
- **确定性**：纯函数；无 IO / 时钟 / 随机 / numpy；``s|`` 键按字典序累加，同输入同输出、
  跨 ``PYTHONHASHSEED`` 逐字节一致。
- **范围**：只定义斗地主 3 人（PvE 的 ``ally`` / ``enemy`` 两侧；``enemy`` 即地主）。
  人数不符 / 身份局 / 行动者没有 PvE 两侧身份 ⇒ **fail-closed**（``ValueError``），
  不静默当农民。

**不进决策路径**：``src/sgs/agents/heuristic.py`` 不 import 本模块（``tests/test_ai_value.py``
源码扫描钉住）；不 import ``sgs.engine``、不读 ``GameState`` / 他人隐藏手牌 / 牌堆顺序、
不写记录流、不改引擎。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

from sgs.data import Identity
from sgs.state import PlayerView

from . import qreadout
from .qmodels import Q_EVAL_V1

__all__ = [
    "V_EVAL_V1",
    "VModel",
    "VReading",
    "v_readout",
    "v_value",
]

_DOUDIZHU_PLAYERS = 3
"""``v-eval-v1`` 只定义的斗地主局人数（spec §2.1 / Q3）。"""

_SHA256_CHARS = frozenset("0123456789abcdef")


@dataclass(frozen=True, slots=True)
class VModel:
    """一版局势打分（``v-eval-vN``）的版本参数；**不含权重表**（权重只读 ``Q_EVAL_V1``）。"""

    name: str
    source: str
    intercept: float
    temperature: float
    weights_source_sha256: str

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError(f"V 版本名必须是非空字符串：{self.name!r}")
        if not isinstance(self.source, str) or not self.source:
            raise ValueError(f"V 版本来源必须是非空字符串：{self.source!r}")
        for field_name in ("intercept", "temperature"):
            value = getattr(self, field_name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"V 版本 {field_name} 必须是数字：{value!r}")
            if not math.isfinite(float(value)):
                raise ValueError(f"V 版本 {field_name} 必须是有限数：{value!r}")
        if self.temperature <= 0.0:
            raise ValueError(f"V 读数温度必须 > 0，得到 {self.temperature!r}")
        sha = self.weights_source_sha256
        if (
            not isinstance(sha, str)
            or len(sha) != 64
            or any(character not in _SHA256_CHARS for character in sha)
        ):
            raise ValueError(f"V 权重来源 sha256 必须是 64 位小写十六进制：{sha!r}")


V_EVAL_V1 = VModel(
    name="v-eval-v1",
    source="q-eval-v1",
    intercept=-1.362,
    temperature=5.0,
    weights_source_sha256="8e20aaf46b0e329280507f1f7a5f6c5009ebf4aea4cca8499ff695841f15e5d8",
)
"""``v-eval-v1``：``q-eval-v1`` 的 ``s|`` 行派生读数（b = -1.362、T = 5.0；零训练）。"""


@dataclass(frozen=True, slots=True)
class VReading:
    """一次局势打分读数：行动者阵营胜率 + 地主 / 农民两侧概率。"""

    p_actor_side: float
    p_landlord: float
    p_farmer: float

    def __post_init__(self) -> None:
        for name in ("p_actor_side", "p_landlord", "p_farmer"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"V 读数 {name} 必须是数字：{value!r}")
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(f"V 读数 {name} 必须是有限数：{value!r}")
            if not 0.0 <= number <= 1.0:
                raise ValueError(f"V 读数 {name} 必须落在 [0, 1]：{value!r}")
            object.__setattr__(self, name, number)
        if not math.isclose(self.p_landlord + self.p_farmer, 1.0, rel_tol=0.0, abs_tol=1e-12):
            raise ValueError(
                "V 读数的阵营分布之和必须为 1："
                f"p_landlord={self.p_landlord!r} + p_farmer={self.p_farmer!r}"
            )


def v_value(state_features: Mapping[str, float]) -> float:
    """``s|`` 局面项映射 → 行动者所在阵营胜率 ``V(s)`` ∈ [0, 1]（纯函数）。

    ``V(s) = sigmoid((b + Σ_{s|} w_f·f(s)) / T)``；``w_f`` 逐个键读
    ``Q_EVAL_V1.weight(key)``（**不复制权重表**），``b / T`` 取 :data:`V_EVAL_V1`。
    ``state_features`` 来自 :func:`ai_eval.qreadout.q_state_features`（或样本里的 ``s|``
    子集——同一条提取路径）；键按字典序累加，故同输入同输出。非 ``s|`` 键 / 非有限值 /
    空映射 **fail-closed**。
    """
    if not isinstance(state_features, Mapping):
        raise TypeError(f"v_value 只接受特征映射，得到 {type(state_features).__name__}")
    if not state_features:
        raise ValueError("V 读数的 s| 特征为空（至少要有局面项）")
    for key in state_features:
        if not isinstance(key, str) or not key.startswith("s|"):
            raise ValueError(f"V 读数只接受 s| 局面项：{key!r}")
    total = float(V_EVAL_V1.intercept)
    for key in sorted(state_features):
        value = state_features[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"V 特征值必须是数字：{key!r}={value!r}")
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"V 特征值必须是有限数：{key!r}={value!r}")
        weight = Q_EVAL_V1.weight(key)
        if isinstance(weight, bool) or not isinstance(weight, (int, float)):
            raise ValueError(f"V 权重必须是数字：{key!r}={weight!r}")
        weight = float(weight)
        if not math.isfinite(weight):
            raise ValueError(f"V 权重必须是有限数：{key!r}={weight!r}")
        total += weight * number
    if not math.isfinite(total):
        raise ValueError("V 读数 logit 溢出（特征或权重过大）")
    probability = _sigmoid(total / float(V_EVAL_V1.temperature))
    if not math.isfinite(probability) or not 0.0 <= probability <= 1.0:
        raise ValueError(f"V 读数的概率非法：{probability!r}")
    return probability


def v_readout(view: PlayerView) -> VReading:
    """这个局面的 V 读数（只读；不进决策）。

    ``s|`` 特征经 :func:`ai_eval.qreadout.q_state_features` 取（同一条路径）；
    派生的阵营分布按 ``s|actor_landlord``（与 qreadout 同源）折算并校验。
    """
    if not isinstance(view, PlayerView):
        raise TypeError(f"v_readout 只接受 PlayerView，得到 {type(view).__name__}")
    if len(view.players) != _DOUDIZHU_PLAYERS:
        raise ValueError(
            f"v-eval-v1 只定义斗地主 {_DOUDIZHU_PLAYERS} 人局："
            f"得到 {len(view.players)} 名玩家"
        )
    if not 0 <= view.seat < len(view.players):
        raise ValueError(f"PlayerView.seat 越界：seat={view.seat}, players={len(view.players)}")
    actor = view.players[view.seat]
    if actor.identity not in (Identity.ALLY, Identity.ENEMY):
        raise ValueError(
            "v-eval-v1 只定义斗地主的 ally / enemy 两侧，"
            f"得到行动者身份 {actor.identity!r}"
        )
    state = qreadout.q_state_features(view)
    p_actor_side = v_value(state)
    landlord = "s|actor_landlord" in state
    if landlord != (actor.identity is Identity.ENEMY):
        raise ValueError("s|actor_landlord 与行动者身份不一致（不是同一条提取路径？）")
    p_landlord = p_actor_side if landlord else 1.0 - p_actor_side
    p_farmer = 1.0 - p_landlord
    return VReading(
        p_actor_side=p_actor_side,
        p_landlord=p_landlord,
        p_farmer=p_farmer,
    )


def _sigmoid(x: float) -> float:
    """数值稳定的 sigmoid（与 :func:`ai_eval.qreadout.q_value` 用同一个式子）。"""
    if x >= 0.0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)

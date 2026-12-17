"""Q 读数（ai-qeval 票 03 / spec §2.1 / §2.4 / §2.9）。

**Q 读数**回答的是「这一步选下去，行动者所在阵营最终胜出的概率有多大」：

    Q(s, a) = sigmoid((b + Σ_f w_f · f(s, a)) / T)

本模块是**工具侧纯函数**（不进决策路径）：

- **输入边界**：只读 ``query.view``（行动者可见面：公开面 + 自己的手牌）、询问自带面
  （``kind`` / 目标座位 / 技能归属）与当前候选 ``action``，外加静态规则表；**不 import
  ``sgs.engine``**、不读 ``GameState``、不读隐藏手牌 / 牌堆顺序 / 上帝视角。
- **特征**：B / A / C 三族**只从** :func:`sgs.agents.features.frame` 取（同一次提取、
  不另算第二份）；局面项（``s|``）由 :func:`q_state_features` 单点提取（Q / V 读数同源）、
  上下文（``q|`` / ``k|``）、选项身份（``o|option|``）、
  身份交叉（``x|``）按票 01 签收的 manifest v1 键语法派生。
- **权重**：本票不拟合。默认 :data:`ANCHOR_MODEL` 的权重 = manifest v1 的**锚**
  （B 恒 1.0；C 用 ``weights.C_ANCHORS``；A 用 ``weights.anchor``；状态项 = position.py
  四个因子 × 关系符号；自己手牌 = 现有牌价；选项 = ``_OPTION_VALUES``；其余 0）。
  :class:`QModel` 优先读传入的拟合权重、没有则回落锚——票 04 的 ``q-eval-v1`` 只往
  ``weights`` 里塞拟合行，不改本模块。
- **确定性**：纯函数、无 IO / 时钟 / 随机 / numpy；特征按 key 排序后累加，故同输入同输出、
  跨 ``PYTHONHASHSEED`` 逐字节一致。

**不进决策路径**：``src/sgs/agents/heuristic.py`` 不 import 本模块（测试机械扫）。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from sgs.agents import features, heuristic, weights
from sgs.data import Identity
from sgs.skills import SEAT_PREFIX
from sgs.state import (
    ActivateSkill,
    Action,
    Distribute,
    DistributeQuery,
    FactKind,
    PeachQuery,
    Phase,
    PlayerView,
    Query,
    QueryKind,
    RespondQuery,
    SelectCardsQuery,
    SelectOption,
    SelectOptionQuery,
    SelectOptions,
    SelectOptionsQuery,
    SkillActivationQuery,
    UseCard,
)

__all__ = [
    "ANCHOR_MODEL",
    "Q_INTERCEPT",
    "Q_TEMPERATURE",
    "QModel",
    "q_anchor",
    "q_features",
    "q_state_features",
    "q_value",
]

Q_TEMPERATURE = 5.0
"""读数温度 ``T`` 的锚 = 5.0（manifest v1；来源 ``position.py:_TEMPERATURE``）。"""

Q_INTERCEPT = 0.0
"""截距 ``b`` 的锚 = 0.0（manifest v1；拟合时可动）。"""

_RELATION_SIGN: Mapping[str, float] = MappingProxyType(
    {
        "self": 1.0,
        "known_ally": 1.0,
        "unknown": 0.0,
        "known_enemy": -1.0,
        "lord": 0.0,
    }
)
"""关系类的锚符号（manifest v1：self / ally 取正，enemy 取负，unknown / lord 不猜 = 0）。"""

_STATE_RELATION_ANCHOR: Mapping[str, float] = MappingProxyType(
    {
        "hp": 1.0,
        "armor": 1.0,
        "equip_count": 0.2,
        "alive": 1.0,
        "hand_count": 0.7,
    }
)
"""关系类聚合项的单位锚（manifest v1；来源 ``position.py`` 的四个因子 + 手牌 0.7）。"""

_PHASE_VALUES = frozenset(phase.value for phase in Phase)
"""合法的 ``s|phase|<value>`` 段（闭集：``Phase`` 的成员）。"""

_EMPTY_WEIGHTS: Mapping[str, float] = MappingProxyType({})


# ---------------------------------------------------------------------------
# 锚：manifest v1 的键 → 分数（拟合先验，不是拟合权重）
# ---------------------------------------------------------------------------


def q_anchor(key: str) -> float:
    """Q 特征键的**锚**（manifest v1 的拟合先验）。

    三族归属（键的族就是前缀）：

    - ``b|``：恒 1.0（现有手写分项已经烘在 B 值里；已学 B 权重只作参照、**不是**锚）；
    - ``c|`` / ``a|``：``weights.anchor(key)``（现有关系系数 / 技能手写值）；
    - ``s|``：局面项（关系类聚合 = ``position.py`` 因子 × 符号；自己手牌 = 现有牌价；
      全局 / 阶段 = 0）；
    - ``o|option|<id>``：``heuristic._OPTION_VALUES``，未登记 = 0（含蛊惑的
      ``guohuo_trust`` / ``guohuo_doubt``——manifest v1 显式锚 0）；
    - ``q|`` / ``k|`` / ``x|``：0（上下文 / 动作种类 / 身份交叉全由数据学）。

    键形状不合法 **fail-closed**（``ValueError``）：静默回 0 会让"键写错了"变成
    "这条特征恰好中性"，那种错不会有人发现。
    """
    if not isinstance(key, str) or "|" not in key:
        raise ValueError(f"Q 特征键必须是非空且含 '|' 的字符串：{key!r}")
    head, _, rest = key.partition("|")
    if head in ("b", "a", "c"):
        return float(weights.anchor(key))
    if head in ("q", "k", "x"):
        if not rest:
            raise ValueError(f"Q 特征键缺段：{key!r}")
        return 0.0
    if head == "o":
        section, sep, option_id = rest.partition("|")
        if section != "option" or not sep or not option_id:
            raise ValueError(f"选项键必须是 o|option|<option_id>：{key!r}")
        return float(heuristic._OPTION_VALUES.get(option_id, 0.0))
    if head == "s":
        return _state_anchor(rest, key)
    raise ValueError(f"未知的 Q 特征键族：{key!r}")


def _state_anchor(rest: str, key: str) -> float:
    """``s|<项>|<段>`` 的锚（局面项）；形状不对 ⇒ ``ValueError``。"""
    parts = rest.split("|")
    name = parts[0]
    if name in ("actor_landlord", "deck_count"):
        if len(parts) != 1:
            raise ValueError(f"全局局面项不带额外段：{key!r}")
        return 0.0
    if name == "phase":
        if len(parts) != 2 or parts[1] not in _PHASE_VALUES:
            raise ValueError(f"阶段键必须是 s|phase|<Phase 值>：{key!r}")
        return 0.0
    if name == "own_hand":
        if len(parts) != 2 or not parts[1]:
            raise ValueError(f"手牌键必须是 s|own_hand|<牌名>：{key!r}")
        return float(heuristic._pool_card_value(parts[1]))
    unit = _STATE_RELATION_ANCHOR.get(name)
    if unit is None or len(parts) != 2:
        raise ValueError(f"未知的局面项键：{key!r}")
    relation = parts[1]
    if relation not in _RELATION_SIGN:
        raise ValueError(f"关系类必须取自闭集 {weights.RELATION_CLASSES}：{key!r}")
    if name == "hand_count" and relation == "self":
        # manifest v1：自己的手牌按牌型展开（s|own_hand|...），不设 hand_count|self。
        raise ValueError(f"manifest v1 不设 s|hand_count|self（自己的手牌按牌型展开）：{key!r}")
    return unit * _RELATION_SIGN[relation]


# ---------------------------------------------------------------------------
# 权重读口：拟合表优先，没有则回落锚（0 样本不归零）
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class QModel:
    """一版 Q 读数（``q-eval-vN``）的参数：权重表 + ``T`` + ``b``。

    ``weights`` 是**拟合权重**（键 → 分）；表里没有的键回落 :func:`q_anchor`。本票的
    :data:`ANCHOR_MODEL` 是空表（全部读锚）；票 04 的 ``q-eval-v1`` 往表里塞拟合行，
    读法不改。
    """

    name: str
    weights: Mapping[str, float] = field(default_factory=lambda: _EMPTY_WEIGHTS)
    temperature: float = Q_TEMPERATURE
    intercept: float = Q_INTERCEPT

    def __post_init__(self) -> None:
        # 冻结成只读映射：拟合表读进来之后不该被任何调用方就地改掉（版本可复现）。
        object.__setattr__(self, "weights", MappingProxyType(dict(self.weights)))

    def weight(self, key: str) -> float:
        """这个键的权重：表里有读表值，没有回落锚。"""
        fitted = self.weights.get(key)
        return q_anchor(key) if fitted is None else float(fitted)


ANCHOR_MODEL = QModel(name="q-eval-anchors-v1")
"""票 01 manifest v1 的锚读数：没有拟合权重（空表），T = 5.0、b = 0。"""


# ---------------------------------------------------------------------------
# 特征：B / A / C 来自 features.frame；s / q / k / o / x 按 manifest v1 派生
# ---------------------------------------------------------------------------


def q_features(query: Query, action: Action) -> dict[str, float]:
    """**一个候选**的 Q 特征向量（键按字典序、只留非零值）。

    B / A / C **只从** :func:`sgs.agents.features.frame` 取（同一次提取，不另算）；
    ``s|`` 只读 ``query.view``；``q|`` / ``k|`` / ``o|option|`` 只读询问面与当前 ``action``；
    ``x|`` 的目标集合按 manifest v1 由动作 / 询问的公开座位字段拼出。
    """
    frame = features.frame(query, action)
    out: dict[str, float] = {}
    _merge(out, q_state_features(query.view))
    _merge(out, _context_features(query))
    _merge(out, _action_features(action))
    _merge(out, _option_features(action))
    _merge(out, frame.a)
    _merge(out, frame.c)
    b_items = frame.b()
    _merge(out, b_items)
    _merge(out, _interaction_features(query, action, b_items))
    return {key: out[key] for key in sorted(out) if out[key] != 0.0}


def _merge(target: dict[str, float], source: Mapping[str, float]) -> None:
    """同名累加（浮点加法的次序由调用方固定；这里只维护一张映射）。"""
    for key, value in source.items():
        target[key] = target.get(key, 0.0) + float(value)


def q_state_features(view: PlayerView) -> dict[str, float]:
    """``s|...`` 局面项（只读 ``view`` 的公开面 + 自己的手牌；键按字典序、只留非零值）。

    与 :func:`q_features` 的 ``s|`` 部分**同一条提取路径**（同一个实现，不另算第二份）：
    Q 读数与 V 读数（:mod:`ai_eval.vreadout`）都从这里取局面项。
    """
    features = _state_features(view)
    return {key: features[key] for key in sorted(features)}


def _state_features(view: PlayerView) -> dict[str, float]:
    """``s|...`` 局面项（只读 ``query.view`` 的公开面 + 自己的手牌）。"""
    out: dict[str, float] = {}

    def add(key: str, value: float) -> None:
        if value:
            out[key] = out.get(key, 0.0) + float(value)

    # 关系类聚合：逐个座位按 features.relation_class 归类（同一个敌我判据，不另算）。
    for seat, player in enumerate(view.players):
        if not player.alive:
            continue
        relation = features.relation_class(view, seat)
        add(f"s|hp|{relation}", player.hp)
        add(f"s|armor|{relation}", player.armor)
        add(f"s|equip_count|{relation}", len(player.equip))
        add(f"s|alive|{relation}", 1.0)
        if seat != view.seat:
            add(f"s|hand_count|{relation}", player.hand_count)

    actor = view.players[view.seat] if 0 <= view.seat < len(view.players) else None
    if actor is not None and actor.identity is Identity.ENEMY:
        add("s|actor_landlord", 1.0)
    add("s|deck_count", view.deck_count)
    if view.phase is not None:
        add(f"s|phase|{view.phase.value}", 1.0)
    for card in view.self_hand:
        add(f"s|own_hand|{card.type}", 1.0)
    return out


def _action_features(action: Action) -> dict[str, float]:
    """``k|action|<kind>``：当前候选的动作种类（1 当命中，否则缺键 = 0）。"""
    return {f"k|action|{action.kind}": 1.0}


def _context_features(query: Query) -> dict[str, float]:
    """``q|`` 上下文（询问面的公开字段）。"""
    out: dict[str, float] = {}
    kind = QueryKind(query.kind)
    out[f"q|kind|{kind.value}"] = 1.0
    for seat in _query_target_seats(query):
        relation = features.relation_class(query.view, seat)
        out[f"q|target|{relation}"] = 1.0
    if query.ask_skill:
        out[f"q|skill|{query.ask_skill}"] = 1.0
    step = _step_skill_id(query)
    if step:
        out[f"q|step|{step}"] = 1.0
    for key, value in _answer_features(query.view).items():
        out[key] = out.get(key, 0.0) + value
    return out


def _query_target_seats(query: Query) -> tuple[int, ...]:
    """询问级目标座位（manifest v1：``RespondQuery.target`` / ``PeachQuery.dying``）。"""
    if isinstance(query, RespondQuery) and query.target is not None:
        return (query.target,)
    if isinstance(query, PeachQuery):
        return (query.dying,)
    return ()


def _step_skill_id(query: Query) -> str | None:
    """``q|step|<query.skill_id>`` 的步骤级 id（只有带 ``skill_id`` 的询问有）。"""
    if isinstance(
        query,
        (
            SelectCardsQuery,
            SkillActivationQuery,
            SelectOptionQuery,
            SelectOptionsQuery,
            DistributeQuery,
        ),
    ):
        value = query.skill_id
        return value or None
    return None


def _answer_features(view: PlayerView) -> dict[str, float]:
    """``q|answer|<relation>|<skill_id>|<choice>``：公开答案的声称值 / 选项 id 计数。

    只读 ``view.public_history`` 的 ``ANSWER`` 事件载荷里的 ``choice`` / ``choices``；
    **不读 ``picks``、不读处理区真牌**。
    """
    out: dict[str, float] = {}
    for event in view.public_history:
        if event.kind is not FactKind.ANSWER or event.actor is None:
            continue
        choices = _public_choices(event.payload)
        if not choices:
            continue
        relation = features.relation_class(view, event.actor)
        skill_id = event.cause.skill_id if event.cause is not None else "-"
        for choice in choices:
            key = f"q|answer|{relation}|{skill_id}|{choice}"
            out[key] = out.get(key, 0.0) + 1.0
    return out


def _public_choices(payload: Any) -> tuple[str, ...]:
    """公开答案里的 ``choice`` / ``choices``（只这三类动作；不碰 ``picks``）。"""
    if isinstance(payload, SelectOption):
        return (payload.choice,)
    if isinstance(payload, (SelectOptions, ActivateSkill)):
        return tuple(payload.choices)
    return ()


def _option_features(action: Action) -> dict[str, float]:
    """``o|option|<option_id>``：候选动作选中的选项（0/1）。"""
    out: dict[str, float] = {}
    if isinstance(action, SelectOption):
        out[f"o|option|{action.choice}"] = 1.0
    elif isinstance(action, (SelectOptions, ActivateSkill)):
        for choice in action.choices:
            key = f"o|option|{choice}"
            out[key] = out.get(key, 0.0) + 1.0
    return out


def _interaction_features(
    query: Query, action: Action, b_items: Mapping[str, float]
) -> dict[str, float]:
    """``x|`` 身份交叉（manifest v1：landlord × B 项 / 目标关系 × B 项 / 技能）。

    ``<b_item>`` 是 **Score 项名**（``b|<项名>`` 去掉 ``b|`` 前缀），值 = 该 B 项的值；
    目标集合 = ``UseCard.targets ∪ designations ∪ Distribute.counts 的座位 ∪
    RespondQuery.target / PeachQuery.dying ∪ 选项 id 以 ``seat:`` 开头的座位``。
    """
    out: dict[str, float] = {}
    view = query.view
    actor = view.players[view.seat] if 0 <= view.seat < len(view.players) else None
    landlord = actor is not None and actor.identity is Identity.ENEMY
    target_seats = _target_seats(query, action)
    present = {
        features.relation_class(view, seat)
        for seat in target_seats
        if 0 <= seat < len(view.players)
    }
    relations = tuple(
        relation for relation in weights.RELATION_CLASSES if relation in present
    )
    for b_key, value in sorted(b_items.items()):
        if value == 0.0:
            continue
        name = b_key.partition("|")[2]
        if landlord:
            out[f"x|role|landlord|{name}"] = value
        for relation in relations:
            out[f"x|target|{relation}|{name}"] = value
    if isinstance(action, ActivateSkill):
        out[f"x|skill|{action.skill_id}"] = 1.0
    return out


def _target_seats(query: Query, action: Action) -> tuple[int, ...]:
    """动作 / 询问的**目标座位集合**（manifest v1；去重后按首次出现序）。"""
    seats: list[int] = list(_query_target_seats(query))
    if isinstance(action, UseCard):
        seats.extend(action.targets)
        seats.extend(action.designations)
    elif isinstance(action, Distribute):
        seats.extend(seat for seat, _count in action.counts)
    for option_id in _action_option_ids(action):
        if not option_id.startswith(SEAT_PREFIX):
            continue
        try:
            seats.append(int(option_id.removeprefix(SEAT_PREFIX)))
        except ValueError:
            continue
    return tuple(dict.fromkeys(seats))


def _action_option_ids(action: Action) -> tuple[str, ...]:
    """动作里是「选项 id」的那几段（``SelectOption.choice`` / ``choices``）。"""
    if isinstance(action, SelectOption):
        return (action.choice,)
    if isinstance(action, (SelectOptions, ActivateSkill)):
        return tuple(action.choices)
    return ()


# ---------------------------------------------------------------------------
# 读数
# ---------------------------------------------------------------------------


def q_value(query: Query, action: Action, model: QModel = ANCHOR_MODEL) -> float:
    """这个候选的 Q 读数：``sigmoid((b + Σ_f w_f·f(s,a)) / T)`` ∈ (0, 1)。

    ``model`` 缺省 = 票 01 manifest v1 的锚读数；同询问内可比、跨询问不可比。
    """
    if not model.temperature > 0.0:
        raise ValueError(f"Q 读数温度必须 > 0，得到 {model.temperature!r}")
    total = float(model.intercept)
    for key, value in q_features(query, action).items():
        total += model.weight(key) * value
    return _sigmoid(total / float(model.temperature))


def _sigmoid(x: float) -> float:
    """数值稳定的 sigmoid（``exp`` 溢出方向分开算，结果确定性同 ``math``）。"""
    if x >= 0.0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)

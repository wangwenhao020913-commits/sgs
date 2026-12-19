"""ai-v18 票 02 / 03：斗地主修正表的**教师小样 / 放大门 / 软标签拟合**纯函数核。

本模块只放纯函数与常量：分层与配额、动作的「可见等价类 / 策略签名」、备选抽取、筛选 /
复核标签、按整副牌 cluster bootstrap 的放大门判词、软标签拟合与量化。重活（重放 500 副、
9,600 分支 rollout）在 ``.scratch/ai-v18/probe_teacher.py``，读写都在 ``.scratch/ai-v18/``；
本模块不读文件、不联网、不 import numpy，也不取任何不受控的随机数（只有
``random.Random(固定种子)``，同输入恒同输出）。

口径（spec §2.4 / 票 02 签前写死，**看结果不改**）：

- **种子切分**：``qeval-train-1`` 的 500 颗种子升序后，第 5、10、…、500 颗进**内部验证侧**
  （100），其余 **400 颗 = 拟合侧**；同一副的所有动作与续播只进一边。
- **层**：身份三档（``landlord`` / ``farmer_first`` / ``farmer_second``）× 询问类型三档
  （``play`` = ``PLAY_PHASE``、``respond_rescue`` = ``RESPOND`` / ``DODGE`` / ``PEACH``、其余 =
  ``skill_resource``）× 阶段三档（该副参照对局的询问进度三等分）。每身份 40 出牌 / 20 响应或
  救援 / 20 技能或资源；格内按阶段三等分（余数按 开局 → 中盘 → 残局 的顺序各 +1）。
- **筛点**：每副 ≤ 2 个；层内固定种子洗牌后贪心取，层不足单列、不跨层补。
- **候选与备选**：候选 = ``HeuristicPlayer.respond`` 的真实候选集（``heuristic._candidates``）；
  按**玩家可见信息**合并等价类（同类取 canonical JSON 最小的那条做固定代表）；分数带 =
  与实动的 v16 分差不超过 :data:`SCORE_BAND`（8.0 分 = 一个特征盒子的宽度）；竞争备选在带内
  等概率抽，策略不同备选在「与实动 / 竞争备选签名都不同」的带内类里等概率抽。
- **复核**：每（身份 × 类型）格对半分成潜力池 / 对照池；潜力池按筛选增益取 40 高潜力
  （增益 > 0 且第一步「可区分 + 盒内可换招」），对照池不看筛选结果、按格配额等概率抽 40；
  复核每副 ≤ 1 个。
- **筛选比较**：挑战动作与**筛选增益**都在**共同有效续播**（所有候选都有结果的那些 r）上
  算（:func:`paired_win_rates`）——某一支注入失败记 ``None``，各算各的胜率就不是配对差。
- **标签**：``W`` 挑战独赢、``L`` 原动作独赢；``p = (W+1)/(W+L+2)``、``weight = (W+L)/R``、
  ``value = (W−L)/R``（R = 24）；``W+L = 0`` 不给方向（``has_direction = False``），负结果照留。
- **放大门**：高潜力层 ``mean(value) > 0`` 且**按整副牌 cluster bootstrap** 的 95% 下界 > 0；
  至少 :data:`MIN_POSITIVE_DEALS` 副牌贡献正收益点；留一副外均值仍 > 0；单一牌局贡献 ≤
  正收益总和的 :data:`MAX_SINGLE_DEAL_SHARE`。随机对照层**只报不设门**。
- **pilot2 新协议**（`ai-v18-pilot2` 票 01 / spec §3.4）：``pilot2_action_signature`` /
  ``pilot2_visible_class`` 按引擎 ``CardBehavior.preserve_target_order`` 保留 ``targets``
  原序（旧 ``action_signature`` / ``visible_class`` 不改、旧读数原样可复算）；
  ``pilot2_first_choice_proof`` 做两动作上界 + 五档全表首选证明（1000 倍整数刻度
  ``CorrectionTable``、对全部候选含带外重打分；分类 witness / dominated / locked_tie /
  unresolved），纯函数、先于任何续播胜负。
- **软标签拟合**：只拟合新表（共用块 + 身份块，键 ``ddz|<块>|<特征>``，锚 0）；
  目标 ``min Σ ω_i·BCE(p_i, σ((g_i + w·Δ_i)/T)) / Σ ω_i + (λ/2)·‖w‖²``，``g_i`` = v16 分差、
  ``Δ_i`` = 特征差、``T`` = :data:`FIT_TEMPERATURE`；**不读** ``query_sign`` / ``lose_weight``
  （教师对不能因为原局输了被清零）；``|w_块| ≤ box`` 与 ``|shared + 身份块| ≤ box`` **都在
  拟合里**（优化变量是合成权重、‖w‖² 取最小范数拆分）；解用**活跃集 Newton**（贴边且梯度
  朝外的维度冻结、自由维重解）+ **投影梯度 / Newton 减量**判收敛；量化成整数刻度并守住
  :class:`~sgs.agents.weights.CorrectionTable` 的盒子。
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from sgs.agents import weights
from sgs.effects import CARD_BEHAVIORS

__all__ = [
    "BOUND_TOL",
    "CLUSTER_BOOTSTRAP_RESAMPLES",
    "CLUSTER_BOOTSTRAP_SEED",
    "CONTROL_TOTAL",
    "CORRECTION_UNIT",
    "FIT_DECREMENT_TOLERANCE",
    "FIT_LAMBDAS",
    "FIT_MAX_ITERATIONS",
    "FIT_TEMPERATURE",
    "FIT_TOLERANCE",
    "HIGH_POTENTIAL_TOTAL",
    "MAX_SINGLE_DEAL_SHARE",
    "MIN_POSITIVE_DEALS",
    "PHASES",
    "PILOT2_PROTOCOL",
    "PILOT2_PROOF_TIERS",
    "PILOT2_PROOF_TOL",
    "QUERY_TYPES",
    "QUERY_TYPE_OF_KIND",
    "REVIEW_CONTINUATIONS",
    "REVIEW_CONTINUATION_OFFSET",
    "REVIEW_PER_DEAL",
    "ROLES",
    "SCORE_BAND",
    "SCREENING_CONTINUATIONS",
    "SCREENING_CONTINUATION_OFFSET",
    "SCREENING_PER_DEAL",
    "SCREENING_PER_ROLE",
    "VALIDATION_STRIDE",
    "action_signature",
    "band_representatives",
    "choose_alternatives",
    "cluster_bootstrap_ci",
    "deployable_weights",
    "fit_soft_label",
    "gate_verdict",
    "layer_statistics",
    "leave_one_deal_out",
    "pair_loss",
    "pair_labels",
    "paired_win_rates",
    "phase_of",
    "phase_quotas",
    "pick_challenge",
    "pilot2_action_signature",
    "pilot2_class_representatives",
    "pilot2_first_choice_proof",
    "pilot2_visible_class",
    "quantize_correction",
    "query_type",
    "screening_gain",
    "screening_quota_plan",
    "select_lambda",
    "select_review_points",
    "select_screening_points",
    "split_seeds",
    "stable_seed",
    "visible_class",
    "win_rate",
    "yield_per_thousand",
]

# ---------------------------------------------------------------------------
# 预注册常量（票 02；看结果不改）
# ---------------------------------------------------------------------------

VALIDATION_STRIDE = 5
"""内部验证侧的步长：升序后每 5 颗取 1（500 副 ⇒ 400 拟合 / 100 内部验证）。"""

ROLES: tuple[str, ...] = ("landlord", "farmer_first", "farmer_second")
"""三个身份层：地主 / 先行动农民 / 后行动农民（从地主座位起算的行动圈）。"""

QUERY_TYPES: tuple[str, ...] = ("play", "respond_rescue", "skill_resource")
"""三种询问类型层：出牌 / 响应或救援 / 技能或资源。"""

PHASES: tuple[str, ...] = ("opening", "middle", "endgame")
"""三个阶段层：该副参照对局的询问进度三等分。"""

QUERY_TYPE_OF_KIND: Mapping[str, str] = {
    "PLAY_PHASE": "play",
    "RESPOND": "respond_rescue",
    "DODGE": "respond_rescue",
    "PEACH": "respond_rescue",
    "DISCARD": "skill_resource",
    "SELECT_CARDS": "skill_resource",
    "SKILL_ACTIVATION": "skill_resource",
    "SELECT_OPTION": "skill_resource",
    "SELECT_OPTIONS": "skill_resource",
    "ARRANGE": "skill_resource",
    "DISTRIBUTE": "skill_resource",
}
"""询问类型 → 三档类型层的**闭集**（九类 + M1 四类全收；未知类型 fail-closed）。"""

SCREENING_PER_ROLE: Mapping[str, int] = {
    "play": 40,
    "respond_rescue": 20,
    "skill_resource": 20,
}
"""每个身份层的筛点配额（合计 80 / 身份 ⇒ 240 个筛点）。"""

SCREENING_PER_DEAL = 2
"""每副牌最多几个筛点（票 02：「筛点每副 ≤ 2 个」）。"""

HIGH_POTENTIAL_TOTAL = 40
"""复核的**高潜力**配额（40 = 潜力池里按筛选增益取的 40 个）。"""

CONTROL_TOTAL = 40
"""复核的**随机对照**配额（不看筛选结果、分层随机 40 个）。"""

REVIEW_PER_DEAL = 1
"""每副牌最多几个复核点（票 02：「复核每副 ≤ 1 个」）。"""

CORRECTION_UNIT = weights.CORRECTION_BOX / weights.WEIGHT_SCALE
"""一个特征盒子的宽度（分）：8.0。既有分数带的宽度，也是「盒内可翻上界」的系数。"""

SCORE_BAND = CORRECTION_UNIT
"""**分数带**：备选与实动的 v16 分差不超过 8.0 分（一个盒子的宽度）才进备选池。"""

PILOT2_PROTOCOL = "pilot2-v1"
"""新协议（`ai-v18-pilot2`）的版本前缀：``stable_seed`` 的域与缓存协议版本都用它。"""

PILOT2_PROOF_TIERS: tuple[float, ...] = (0.5, 1.0, 2.0, 4.0, 8.0)
"""全表首选证明的五档 ``t``（spec §3.4：固定尝试、看结果不改）。"""

PILOT2_PROOF_TOL = 1e-9
"""首选证明里的浮点判等阈值（与零 rollout 门 / 审计同一个 1e-9 口径）。"""

SCREENING_CONTINUATIONS = 8
"""筛选用的共同续播条数（R=8）。"""

REVIEW_CONTINUATIONS = 24
"""复核用的共同续播条数（R=24）。"""

SCREENING_CONTINUATION_OFFSET = 100
"""筛选的续播序号起点：r = 100..107（新域，避开 ai-v17 recon 用过的 r=0..15）。"""

REVIEW_CONTINUATION_OFFSET = 200
"""复核的续播序号起点：r = 200..223（全新域，与筛选的 8 条不重叠）。"""

CLUSTER_BOOTSTRAP_RESAMPLES = 2000
"""按整副牌 cluster bootstrap 的重采样次数（票 02 写死）。"""

CLUSTER_BOOTSTRAP_SEED = 20261028
"""cluster bootstrap 的固定种子（与 ``ai_eval.stats.BOOTSTRAP_SEED`` 同值）。"""

MIN_POSITIVE_DEALS = 10
"""放大门：至少多少副牌贡献正收益点。"""

MAX_SINGLE_DEAL_SHARE = 0.25
"""放大门：单一牌局贡献不超过正收益总和的比例。"""

FIT_LAMBDAS: tuple[float, ...] = (0.01, 0.1, 1.0, 10.0)
"""原型 λ 网格（留一副外选；并列取**更大**的 λ = 更保守）。"""

FIT_TEMPERATURE = 1.0
"""软标签 logit 的温度（写死；票 02：目标量纲 / 温度固定，不在判决批上调）。"""

FIT_MAX_ITERATIONS = 80
"""纯 Python Newton 的迭代上限（λ > 0 ⇒ Hessian 正定）。"""

FIT_TOLERANCE = 1e-10
"""收敛判据：**投影梯度**（贴边且梯度朝外的维度记 0）最大分量的绝对值。"""

BOUND_TOL = 1e-12
"""判「这个维度已经贴在盒子边界上」的容差（活跃集 Newton 的冻结判据用）。"""

FIT_DECREMENT_TOLERANCE = 1e-12
"""收敛判据之二：**Newton 减量**（``−g_F·Δ_F/2``，≈ 还能降多少目标）小于它就停。

投影梯度判据（:data:`FIT_TOLERANCE`）在双精度下够不到时，减量已经降到 1e-20 量级——线搜索
再也找不到「严格下降」的点（目标变化 ≤ 1e-16）。没有这一条，拟合会在机器精度上被判
「未收敛」（2026-12-19 验收 P1 的 λ=1 折就卡在这里）。
"""


# ---------------------------------------------------------------------------
# 种子切分 / 分层
# ---------------------------------------------------------------------------


def split_seeds(seeds: Iterable[int]) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """``qeval-train-1`` 的**确定性 4:1 切分**（票 02，写死）。

    规则：把种子升序排列，**第 5、10、…、5k 颗**（1 基）进**内部验证侧**，其余进**拟合侧**。
    同一副牌的所有动作与续播跟种子走，因此只会落在一侧。500 颗 ⇒ 400 / 100。

    返回 ``(fit_seeds, validation_seeds)``，两者都按升序。
    """
    ordered = sorted(int(seed) for seed in seeds)
    if len(set(ordered)) != len(ordered):
        raise ValueError("种子切分收到重复种子（同一副只能进一边）")
    validation = tuple(seed for index, seed in enumerate(ordered, 1) if index % VALIDATION_STRIDE == 0)
    fit = tuple(seed for index, seed in enumerate(ordered, 1) if index % VALIDATION_STRIDE != 0)
    return fit, validation


def query_type(kind: str) -> str:
    """询问类型 → 三档类型层；不在闭集 ⇒ ``ValueError``（fail-closed，不猜）。"""
    name = str(kind)
    if name not in QUERY_TYPE_OF_KIND:
        raise ValueError(f"未知的询问类型 {kind!r}：类型层是闭集 {tuple(QUERY_TYPE_OF_KIND)}")
    return QUERY_TYPE_OF_KIND[name]


def phase_of(index: int, total: int) -> str:
    """阶段层：该副参照对局的**询问进度三等分**（第 ``index`` 个 / 共 ``total`` 个，0 基）。

    ``(3 * index) // total`` 取 0 / 1 / 2 ⇒ ``opening`` / ``middle`` / ``endgame``。同一副牌里
    每个询问恰好落在一个阶段。
    """
    if isinstance(index, bool) or isinstance(total, bool) or not isinstance(index, int) or not isinstance(total, int):
        raise ValueError(f"阶段层只收整数下标：index={index!r} total={total!r}")
    if total <= 0 or not 0 <= index < total:
        raise ValueError(f"阶段层下标越界：index={index!r} total={total!r}")
    return PHASES[(3 * index) // total]


def phase_quotas(total: int) -> dict[str, int]:
    """一个（身份 × 类型）格子的总数按**阶段三等分**：余数按 开局 → 中盘 → 残局 顺序各 +1。"""
    if total < 0:
        raise ValueError(f"配额不能为负：{total}")
    base, rest = divmod(int(total), len(PHASES))
    return {phase: base + (1 if order < rest else 0) for order, phase in enumerate(PHASES)}


def screening_quota_plan() -> dict[tuple[str, str, str], int]:
    """240 个筛点的**完整分层配额**：``(身份, 类型, 阶段) -> 个数``（合计 240）。"""
    plan: dict[tuple[str, str, str], int] = {}
    for role in ROLES:
        for qtype in QUERY_TYPES:
            per_phase = phase_quotas(SCREENING_PER_ROLE[qtype])
            for phase in PHASES:
                plan[role, qtype, phase] = per_phase[phase]
    return plan


# ---------------------------------------------------------------------------
# 动作的可见等价类 / 策略签名
# ---------------------------------------------------------------------------


def stable_seed(*parts: object) -> int:
    """固定种子的来源：把若干标识串 sha256 成 63 位整数（跨进程 / 跨平台同值）。"""
    payload = "\x1f".join(str(part) for part in parts).encode("utf-8")
    return int.from_bytes(hashlib.sha256(payload).digest()[:8], "big") >> 1


def _face(card: Mapping[str, Any]) -> tuple[object, ...]:
    """一张牌的**可见牌面**（type / name / suit / rank；不读 card_id）。"""
    return (card.get("type"), card.get("name"), card.get("suit"), card.get("rank"))


def _sorted_seats(value: Any) -> list[int]:
    return sorted(int(seat) for seat in (value or ()))


def _preserves_target_order(action: Mapping[str, Any]) -> bool:
    """这张牌的行为是否声明了 ``preserve_target_order``（有顺序语义）。

    判据只走引擎的 :class:`~sgs.effects.CardBehavior`（``action["card"]["type"]`` →
    ``CARD_BEHAVIORS``）；没有牌对象 / 未知牌型 ⇒ ``False``（沿用旧排序，不猜）。
    当前唯一命中 =【铁索连环】（``ai-v18-pilot2`` spec §3.4）。
    """
    card = action.get("card")
    if not isinstance(card, Mapping):
        return False
    type_id = card.get("type")
    behavior = CARD_BEHAVIORS.get(type_id) if isinstance(type_id, str) else None
    return bool(behavior is not None and behavior.preserve_target_order)


def _signature_text(action: Mapping[str, Any], *, ordered_targets: bool) -> str:
    """签名体的唯一写法；``ordered_targets`` = 有顺序语义的牌**保留 targets 原序**。"""
    kind = str(action.get("kind"))
    card = action.get("card")
    subject = str(card.get("name")) if isinstance(card, Mapping) else ""
    if not subject:
        subject = str(action.get("skill_id") or "")
    choices: tuple[str, ...] = tuple(sorted(str(item) for item in (action.get("choices") or ())))
    if action.get("choice") is not None:
        choices = (str(action["choice"]),)
    targets = (
        [int(seat) for seat in (action.get("targets") or ())]
        if ordered_targets
        else _sorted_seats(action.get("targets"))
    )
    payload = {
        "kind": kind,
        "subject": subject,
        "targets": targets,
        "designations": _sorted_seats(action.get("designations")),
        "choices": list(choices),
        "picks": len(action.get("picks") or ()),
        "cards": sorted(str(_face(item)[1]) for item in (action.get("cards") or ())),
        "split": action.get("split"),
        "counts": [list(pair) for pair in (action.get("counts") or ())],
        "pass": kind == "Pass",
    }
    return json.dumps(payload, sort_keys=True, ensure_ascii=False)


def action_signature(action: Mapping[str, Any]) -> str:
    """动作的**策略签名**（票 02）：牌 / 技能、目标集合、选项集合、响应 / 放弃、张数。

    入参是 :func:`ai_eval.director.canonical_action` 的 JSON 解析结果。签名回答的是
    「这条动作在策略上是不是一类」：同牌名打同一组目标是同签名，换牌名 / 换目标 / 换选项 /
    改张数 / 放弃（``Pass``）都不同签名。**只看牌名**（不看花色 / 点数 / 实体牌 id）——同名的
    两张【杀】在策略上是同一类（可见等价类的区分另由 :func:`visible_class` 负责）。

    **旧协议**：``targets`` / ``designations`` 一律排序（把【铁索连环】的 ``[1,2]`` 与 ``[2,1]``
    合并成同一签名）。新协议（pilot2）走 :func:`pilot2_action_signature`，**不改本函数**——
    旧票 02 的完整表 / 门读数要原样可复算（`ai-v18-pilot2` spec §3.4）。
    """
    return _signature_text(action, ordered_targets=False)


def pilot2_action_signature(action: Mapping[str, Any]) -> str:
    """**pilot2 新协议**的策略签名（`ai-v18-pilot2` 票 01 / spec §3.4）：同旧签名，但
    **有顺序语义的动作保留 ``targets`` 的原始顺序**。

    判据只走引擎的 :attr:`~sgs.effects.CardBehavior.preserve_target_order`（当前 =【铁索
    连环】）——由 ``action["card"]["type"]`` 查 ``CARD_BEHAVIORS``，不另写牌名表。因此
    ``[1,2]`` 与 ``[2,1]`` 是两条不同的竞争动作，不得合并；无顺序语义的动作沿用旧排序。
    旧 :func:`action_signature` 原样保留（旧读数可复算）。
    """
    return _signature_text(action, ordered_targets=_preserves_target_order(action))


def _visible_class_text(
    action: Mapping[str, Any],
    *,
    slots: Sequence[object | None],
    cards: Mapping[int, object] | None,
    ordered_targets: bool,
    zones: Mapping[int, str] | None = None,
) -> str:
    """可见类的唯一写法；``ordered_targets`` 只作用于 ``targets`` 这一段。

    ``zones``（pilot2 用）：可见牌 id → **可见区标签**（手牌 / 武将牌区 / 借来的手牌 /
    装备区 / 牌堆顶…）。给了它就把牌所在可见区写进类键——同面牌在手牌与在手牌等价区是
    **不同的成本语义**（例：【闪】在手里 vs 在武将牌区，``g6_dodge_true_last`` 只认手牌），
    不得合并（`ai-v18-pilot2` spec §3.4 第 2 步）。
    """
    kind = str(action.get("kind"))
    lookup: Mapping[int, object] = cards or {}

    def slot_face(index: Any) -> object | None:
        if isinstance(index, int) and not isinstance(index, bool) and 0 <= index < len(slots):
            return slots[index]
        return None

    def zone_of(card_value: Any) -> str | None:
        if zones is None or not isinstance(card_value, Mapping):
            return None
        card_id = card_value.get("card_id")
        if isinstance(card_id, int) and not isinstance(card_id, bool):
            return zones.get(card_id)
        return None

    if kind == "SelectCards":
        visible: list[object] = []
        hidden = 0
        for index in action.get("picks") or ():
            face = slot_face(index)
            if face is None:
                hidden += 1
            else:
                visible.append(list(face) if isinstance(face, (tuple, list)) else face)
        payload: dict[str, Any] = {
            "kind": kind,
            "visible": sorted(visible, key=repr),
            "hidden": hidden,
        }
        return json.dumps(payload, sort_keys=True, ensure_ascii=False, default=repr)
    if kind == "ArrangeCards":
        order: list[object] = []
        for index in action.get("order") or ():
            face = slot_face(index)
            if face is None:
                order.append("*")
            else:
                order.append(list(face) if isinstance(face, (tuple, list)) else face)
        payload = {"kind": kind, "order": order, "split": action.get("split")}
        return json.dumps(payload, sort_keys=True, ensure_ascii=False, default=repr)
    picks: list[object] = []
    for value in action.get("picks") or ():
        if isinstance(value, int) and not isinstance(value, bool) and value in lookup:
            face = lookup[value]
            entry: object = (
                list(face) if isinstance(face, (tuple, list)) else face
            )
            if zones is not None:
                entry = (
                    [*entry, zones.get(value)]
                    if isinstance(entry, list)
                    else [entry, zones.get(value)]
                )
            picks.append(entry)
        else:
            picks.append(value)
    targets = (
        [int(seat) for seat in (action.get("targets") or ())]
        if ordered_targets
        else _sorted_seats(action.get("targets"))
    )
    payload = {
        "kind": kind,
        "card": list(_face(action["card"])) if isinstance(action.get("card"), Mapping) else None,
        "cards": sorted(str(_face(item)) for item in (action.get("cards") or ())),
        "picks": sorted(picks, key=repr),
        "targets": targets,
        "designations": _sorted_seats(action.get("designations")),
        "skill_id": action.get("skill_id"),
        "choices": [str(item) for item in (action.get("choices") or ())],
        "choice": action.get("choice"),
        "counts": [list(pair) for pair in (action.get("counts") or ())],
        "pass": kind == "Pass",
    }
    if zones is not None:
        payload["card_zone"] = zone_of(action.get("card"))
        payload["cards"] = sorted(
            str((*_face(item), zone_of(item))) for item in (action.get("cards") or ())
        )
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, default=repr)


def visible_class(
    action: Mapping[str, Any],
    *,
    slots: Sequence[object | None] = (),
    cards: Mapping[int, object] | None = None,
) -> str:
    """动作在**玩家可见信息**下的等价类键（票 02：合并等价类、不学暗牌槽位）。

    - ``slots``：选择面每个位置的**可见牌面**（``None`` = 隐藏槽，只有位置没有牌面）；
    - ``cards``：可见牌 id → 可见牌面的映射（``ActivateSkill.picks`` 用的是牌 id）。

    ``SelectCards``：只按**可见牌面的多重集 + 隐藏张数**分类 ⇒ 同一张数的暗牌槽位全部合并；
    ``ArrangeCards``：隐藏槽一律记 ``*``（只有可见位置的牌面顺序有意义）；其余动作：牌对象
    归约成牌面（同牌面的两张实体牌合并）、``picks`` 归约成可见牌面（认不出就留原值）、
    ``answers_seq`` 不进类键。

    **旧协议**：``targets`` 一律排序。新协议走 :func:`pilot2_visible_class`（有序语义的牌
    保留原始顺序），本函数原样保留给旧读数复算。
    """
    return _visible_class_text(
        action, slots=slots, cards=cards, ordered_targets=False
    )


def pilot2_visible_class(
    action: Mapping[str, Any],
    *,
    slots: Sequence[object | None] = (),
    cards: Mapping[int, object] | None = None,
    zones: Mapping[int, str] | None = None,
) -> str:
    """**pilot2 新协议**的可见等价类（`ai-v18-pilot2` 票 01 / spec §3.4）：与旧
    :func:`visible_class` 同规矩，但**有顺序语义的动作保留 ``targets`` 原始顺序**。

    判据 = 引擎 :attr:`~sgs.effects.CardBehavior.preserve_target_order`（当前 =【铁索连环】）。
    ``[1,2]`` 与 ``[2,1]`` 因此是**两个不同竞争类**，不合并；无顺序语义沿用旧排序。暗牌槽位
    仍按可见信息 / 张数合并（``SelectCards`` / ``ArrangeCards`` 的那两条分支不变）。

    ``slots`` 传**本次可见**的位置牌面：``ARRANGE`` 的牌面住 ``query.revealed``（本次授予、
    读点登记为「读」），调用方应把它传进来；否则玩家看得见的排列会被合并成 ``[*,*,*]``。
    ``zones`` = 可见牌 id → **可见区标签**：给定时把牌所在可见区写进类键——同面牌在手里 / 在
    手牌等价区是不同成本语义（S1 审计实测：【闪】♦11 在 ``self_hand`` 与 ``hero_zone_cards``
    各一张，``g6_dodge_true_last`` 只认手牌，旧写法会把两者并成一类、特征却不一致）。
    """
    return _visible_class_text(
        action,
        slots=slots,
        cards=cards,
        ordered_targets=_preserves_target_order(action),
        zones=zones,
    )


def _row_by_index(rows: Sequence[Mapping[str, Any]], index: int) -> Mapping[str, Any]:
    """按 ``index`` 取一行；缺失 / 重复都 ``ValueError``（候选表坏了就停，不猜）。"""
    matches = [row for row in rows if int(row["index"]) == int(index)]
    if len(matches) != 1:
        raise ValueError(f"候选表里 index={index!r} 有 {len(matches)} 行（应恰好 1 行）")
    return matches[0]


def _feature_diff(left: Mapping[str, float], right: Mapping[str, float]) -> dict[str, float]:
    """两个**修正特征**向量的差 ``left − right``（只留非零项，键升序）。"""
    keys = sorted(set(left) | set(right))
    diff: dict[str, float] = {}
    for key in keys:
        value = float(left.get(key, 0.0)) - float(right.get(key, 0.0))
        if value != 0.0:
            diff[key] = value
    return diff


def _same_features(
    left: Mapping[str, float], right: Mapping[str, float], *, tol: float
) -> bool:
    """两个特征向量在 ``tol`` 内是否**逐键相同**（缺键 = 0）。"""
    keys = set(left) | set(right)
    return all(
        abs(float(left.get(key, 0.0)) - float(right.get(key, 0.0))) <= tol
        for key in keys
    )


def _pilot2_classes(
    rows: Sequence[Mapping[str, Any]],
    *,
    tol: float,
) -> dict[str, dict[str, Any]]:
    """按**新协议可见类**分组，并审计「同类的分数 / 特征一致」。

    `ai-v18-pilot2` spec §3.4：同类的分数 / 特征不一致 ⇒ 先审计等价定义、不继续。这里
    直接 ``ValueError``（响亮失败，不静默取一个代表）。
    """
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(str(row["class"]), []).append(row)
    audited: dict[str, dict[str, Any]] = {}
    for key in sorted(grouped):
        members = grouped[key]
        first = members[0]
        score = float(first["v16_score"])
        features = dict(first.get("features") or {})
        for other in members[1:]:
            if abs(float(other["v16_score"]) - score) > tol:
                raise ValueError(
                    f"同一可见类 {key!r} 的 v16 分不一致：{score} vs "
                    f"{float(other['v16_score'])}（先审计等价定义，不继续）"
                )
            if not _same_features(dict(other.get("features") or {}), features, tol=tol):
                raise ValueError(
                    f"同一可见类 {key!r} 的修正特征不一致（先审计等价定义，不继续）："
                    f"{sorted((other.get('features') or {}).items())} vs {sorted(features.items())}"
                )
        audited[key] = {"members": tuple(members), "v16_score": score, "features": features}
    return audited


def pilot2_class_representatives(
    rows: Sequence[Mapping[str, Any]],
    chosen: int,
    *,
    band: float = SCORE_BAND,
    tol: float = PILOT2_PROOF_TOL,
) -> list[dict[str, Any]]:
    """**新协议**的可见类代表（`ai-v18-pilot2` spec §3.4 第 2 步）。

    - 按 :func:`pilot2_visible_class` 的类键分组（行里已有 ``class`` 字段）；
    - **排除实际动作的等价类**；v16 分差超过 ``band``（8 分）的类不进备选池；
    - 同类取 **canonical JSON 最小**的带内成员做固定代表；
    - 同类的分数 / 特征不一致 ⇒ ``ValueError``（先审计等价定义，不继续）。

    返回代表行（按 ``index`` 升序）。旧 :func:`band_representatives` 原样保留。
    """
    actual = _row_by_index(rows, chosen)
    actual_class = str(actual["class"])
    classes = _pilot2_classes(rows, tol=tol)
    picked: list[dict[str, Any]] = []
    for key in sorted(classes):
        if key == actual_class:
            continue
        in_band = [
            row
            for row in classes[key]["members"]
            if float(row["v16_score"]) >= float(actual["v16_score"]) - band
        ]
        if not in_band:
            continue
        representative = min(in_band, key=lambda row: str(row["action"]))
        picked.append(dict(representative))
    picked.sort(key=lambda row: int(row["index"]))
    return picked


def pilot2_first_choice_proof(
    rows: Sequence[Mapping[str, Any]],
    chosen: int,
    *,
    identity: str,
    band: float = SCORE_BAND,
    tiers: Sequence[float] = PILOT2_PROOF_TIERS,
    tol: float = PILOT2_PROOF_TOL,
) -> dict[str, Any]:
    """**全表首选证明**（`ai-v18-pilot2` spec §3.4 第 3–4 步）——纯函数，所有步骤都在看到
    续播胜负之前。

    ``rows`` 每项：``{"index", "action", "class", "signature", "v16_score", "features"}``
    （``class`` = :func:`pilot2_visible_class`，``signature`` = :func:`pilot2_action_signature`，
    ``features`` = 全部修正特征的非零映射，``v16_score`` = 冻结 v16 的候选分）。

    对每个**带内可见类代表 b**（排除实动 a 的等价类）：

    3. **两动作上界**：``d = φ(b) − φ(a)``、``gap = B16(b) − B16(a)``；要求特征有差且
       ``gap + 8 × Σ|d_j| > 1e-9``（只证明能反超实动 a）。
    4. **五档全表证明**：对 ``t ∈ tiers`` 只给当前身份块设 ``w_j = t × sign(d_j)``
       （整数刻度 ``×1000``，过 :class:`~sgs.agents.weights.CorrectionTable`；共用块与另一
       身份块为零），对**全部候选（含带外动作）**重打分。b 的代表分比所有其它可见类最高分
       高出 ``tol`` ⇒ 记录**最小通过档 / 最强竞争者 / 胜出分差**（``witness``）；
       同特征且分数更低 ⇒ **严格受压**（``dominated``）；同特征且同分 ⇒ **锁定并列**
       （``locked_tie``）；其余 ⇒ **未证实**（``unresolved``）。五档法是充分条件：未证实不等于
       不可能。

    返回点级摘要（``alternatives`` 逐类的分类 / 最小通过档 / 最强竞争者 / 分差；点级
    ``classification`` 的优先级 = witness > dominated > locked_tie > unresolved）。
    """
    if identity not in weights.CORRECTION_IDENTITIES:
        raise ValueError(
            f"身份块必须取自 {weights.CORRECTION_IDENTITIES}（当前身份块）：{identity!r}"
        )
    actual = _row_by_index(rows, chosen)
    actual_class = str(actual["class"])
    actual_features = dict(actual.get("features") or {})
    actual_score = float(actual["v16_score"])
    classes = _pilot2_classes(rows, tol=tol)
    alternatives: list[dict[str, Any]] = []
    for key in sorted(classes):
        if key == actual_class:
            continue
        members = classes[key]["members"]
        in_band = [
            row for row in members if float(row["v16_score"]) >= actual_score - band
        ]
        if not in_band:
            continue
        representative = min(in_band, key=lambda row: str(row["action"]))
        chosen_features = dict(representative.get("features") or {})
        difference = _feature_diff(chosen_features, actual_features)
        distance = sum(abs(value) for value in difference.values())
        gap = float(representative["v16_score"]) - actual_score
        upper = gap + CORRECTION_UNIT * distance
        record: dict[str, Any] = {
            "alternative_index": int(representative["index"]),
            "alternative_class": key,
            "signature": str(representative.get("signature", "")),
            "v16_gap": gap,
            "feature_distance": distance,
            "upper_bound": upper,
            "distinguishable": distance > tol,
            "can_overtake_actual": distance > tol and upper > tol,
            "classification": "cannot_overtake_actual",
            "passing_tier": None,
            "strongest_competitor": None,
            "margin": None,
            "best_tier": None,
            "best_margin": None,
            "blocked_by": None,
            "correction_rows": None,
        }
        if record["can_overtake_actual"]:
            signs = {
                name: (1 if value > 0 else -1)
                for name, value in sorted(difference.items())
            }
            best_tier: float | None = None
            best_margin: float | None = None
            witness = False
            for tier in tiers:
                table = weights.CorrectionTable(
                    name=f"pilot2-proof-{tier}",
                    rows=tuple(
                        (
                            weights.correction_key(identity, name),
                            int(round(float(tier) * sign * weights.WEIGHT_SCALE)),
                        )
                        for name, sign in signs.items()
                    ),
                )
                weights_by_feature = {
                    name: (table.value(weights.correction_key(identity, name)) or 0)
                    / weights.WEIGHT_SCALE
                    for name in signs
                }

                def rescore(row: Mapping[str, Any]) -> float:
                    total = float(row["v16_score"])
                    values = row.get("features") or {}
                    for name in sorted(signs):
                        weight = weights_by_feature[name]
                        if weight:
                            total += weight * float(values.get(name, 0.0))
                    return total

                tier_scores = {int(row["index"]): rescore(row) for row in rows}
                own_score = tier_scores[int(representative["index"])]
                best_other: tuple[float, str, int] | None = None
                for other_key in sorted(classes):
                    if other_key == key:
                        continue
                    best_score: float | None = None
                    best_index = 0
                    for other_row in classes[other_key]["members"]:
                        other_index = int(other_row["index"])
                        other_score = tier_scores[other_index]
                        if best_score is None or other_score > best_score:
                            best_score = other_score
                            best_index = other_index
                    candidate = (
                        best_score if best_score is not None else float("-inf"),
                        other_key,
                        best_index,
                    )
                    if best_other is None or candidate[0] > best_other[0] + tol:
                        best_other = candidate
                if best_other is None:  # 实际动作的类至少存在 ⇒ 正常不会发生
                    raise ValueError("首选证明找不到任何其它可见类（候选表坏了）")
                margin = own_score - best_other[0]
                if best_margin is None or margin > best_margin:
                    best_margin = margin
                    best_tier = float(tier)
                if margin > tol and not witness:
                    witness = True
                    record["classification"] = "witness"
                    record["passing_tier"] = float(tier)
                    record["strongest_competitor"] = {
                        "class": best_other[1],
                        "index": best_other[2],
                        "score": best_other[0],
                        "own_score": own_score,
                    }
                    record["margin"] = margin
                    record["correction_rows"] = [
                        (key, value) for key, value in table.rows
                    ]
                    record["best_tier"] = float(tier)
                    record["best_margin"] = margin
                    break
            if not witness:
                record["best_tier"] = best_tier
                record["best_margin"] = best_margin
                same_feature_higher: dict[str, Any] | None = None
                same_feature_equal: dict[str, Any] | None = None
                for other_key in sorted(classes):
                    if other_key == key:
                        continue
                    other = classes[other_key]
                    if not _same_features(other["features"], chosen_features, tol=tol):
                        continue
                    competitor = {
                        "class": other_key,
                        "index": int(
                            min(other["members"], key=lambda row: str(row["action"]))[
                                "index"
                            ]
                        ),
                        "score": other["v16_score"],
                    }
                    if other["v16_score"] > float(representative["v16_score"]) + tol:
                        if same_feature_higher is None:
                            same_feature_higher = competitor
                    elif (
                        abs(other["v16_score"] - float(representative["v16_score"])) <= tol
                    ):
                        if same_feature_equal is None:
                            same_feature_equal = competitor
                if same_feature_higher is not None:
                    record["classification"] = "dominated"
                    record["blocked_by"] = same_feature_higher
                elif same_feature_equal is not None:
                    record["classification"] = "locked_tie"
                    record["blocked_by"] = same_feature_equal
                else:
                    record["classification"] = "unresolved"
        alternatives.append(record)

    classifications = [record["classification"] for record in alternatives]
    if "witness" in classifications:
        point_classification = "witness"
    elif "dominated" in classifications:
        point_classification = "dominated"
    elif "locked_tie" in classifications:
        point_classification = "locked_tie"
    elif "unresolved" in classifications:
        point_classification = "unresolved"
    elif alternatives:
        point_classification = "no_switchable_alternative"
    else:
        point_classification = "no_in_band_alternative"
    counts = {
        name: sum(1 for value in classifications if value == name)
        for name in (
            "witness",
            "dominated",
            "locked_tie",
            "unresolved",
            "cannot_overtake_actual",
        )
    }
    return {
        "chosen_index": int(chosen),
        "identity": identity,
        "actual_class": actual_class,
        "actual_score": actual_score,
        "band": band,
        "correction_unit": CORRECTION_UNIT,
        "tiers": [float(tier) for tier in tiers],
        "class_count": len(classes),
        "alternatives": alternatives,
        "counts": counts,
        "classification": point_classification,
    }


def band_representatives(
    rows: Sequence[Mapping[str, Any]],
    chosen: int,
    *,
    band: float = SCORE_BAND,
) -> list[dict[str, Any]]:
    """**分数带内、按可见等价类合并后**的备选代表（票 02）。

    ``rows`` 每项：``{"index", "action", "class", "signature", "v16_score"}``，``index`` 就是它
    在 ``query`` 的应答候选集里的下标。返回按 ``index`` 升序的代表行：

    - 实动自身（``index == chosen``）与**同可见类**的一律不进（等价类折叠掉）；
    - v16 分差（实动 − 备选）超过 ``band`` 的进不了带；
    - 同一类有多个候选时取 **canonical JSON 最小**的那条做**固定代表**（slot 等价类只留一个）。
    """
    actual = next((row for row in rows if row["index"] == chosen), None)
    if actual is None:
        raise ValueError(f"实动下标 {chosen!r} 不在候选行里")
    picked: dict[str, Mapping[str, Any]] = {}
    for row in rows:
        if row["index"] == chosen or row["class"] == actual["class"]:
            continue
        if float(row["v16_score"]) < float(actual["v16_score"]) - band:
            continue
        current = picked.get(row["class"])
        if current is None or str(row["action"]) < str(current["action"]):
            picked[row["class"]] = row
    return [dict(picked[key]) for key in sorted(picked, key=lambda cls: picked[cls]["index"])]


def choose_alternatives(
    representatives: Sequence[Mapping[str, Any]],
    chosen_signature: str,
    *,
    rng_parts: Sequence[object] = (),
) -> dict[str, int | None]:
    """从**带内代表**里抽两个备选槽（票 02；固定种子、按类别随机、不按旧分取前三）。

    - **竞争备选**：在带内代表里等概率抽一条（类内已合并、每类一个固定代表）；
    - **策略不同备选**：在「签名与实际、与竞争备选**都不同**」的剩余代表里等概率再抽一条；
      抽不到 ⇒ ``None``（这一问只有 2 个动作：实动 + 竞争备选；票面「最多 3 动作」）。

    两槽共用一条 ``random.Random(stable_seed("alternatives", *rng_parts))`` 流（先竞争后策略）。
    """
    ordered = sorted(representatives, key=lambda row: row["index"])
    if not ordered:
        return {"competitive": None, "strategy_different": None}
    rng = random.Random(stable_seed("alternatives", *rng_parts))
    competitive = ordered[rng.randrange(len(ordered))]
    rest = [
        row
        for row in ordered
        if row["index"] != competitive["index"]
        and row["signature"] != chosen_signature
        and row["signature"] != competitive["signature"]
    ]
    strategy = rest[rng.randrange(len(rest))] if rest else None
    return {
        "competitive": int(competitive["index"]),
        "strategy_different": None if strategy is None else int(strategy["index"]),
    }


# ---------------------------------------------------------------------------
# 筛选 / 复核标签
# ---------------------------------------------------------------------------


def win_rate(won: Sequence[object]) -> float | None:
    """单个动作在**自己**的有效续播上的胜率（``None`` 不计；全 ``None`` ⇒ ``None``）。

    只作分动作读数；**筛选比较**（增益 / 挑战动作）必须走 :func:`paired_win_rates`——不同
    动作的有效条数可能不一样（某一支注入失败 ⇒ ``None``），各算各的胜率就不是配对差。
    """
    values = [bool(item) for item in won if item is not None]
    if not values:
        return None
    return sum(values) / len(values)


def paired_win_rates(rows: Sequence[Sequence[object]]) -> dict[str, Any]:
    """**同一组有效续播**上的胜率（筛选的比较口径；2026-12-19 验收 P1-2）。

    ``rows`` = 每个动作的续播结果（``True`` / ``False`` / ``None``，``None`` = 该条失败）。
    先取「**所有动作都有结果**」的续播下标作为**共同有效续播**，再逐动作在那同一组下标上
    算胜率：这样「挑战 − 实际」才是配对差。返回
    ``{"rates": [...], "effective": n, "positions": [...]}``（``positions`` = 共同有效下标）；
    没有任何共有有效续播 ⇒ 每个动作 ``None``。
    """
    length = min((len(row) for row in rows), default=0)
    positions = [
        index for index in range(length) if all(row[index] is not None for row in rows)
    ]
    rates: list[float | None] = []
    for row in rows:
        if not positions:
            rates.append(None)
            continue
        wins = sum(1 for index in positions if bool(row[index]))
        rates.append(wins / len(positions))
    return {"rates": rates, "effective": len(positions), "positions": positions}


def pick_challenge(rates: Sequence[float | None], alternatives: Sequence[int]) -> int | None:
    """筛选定**挑战动作** = 胜率更高的那个备选；并列取**先列**的那条（竞争备选在前）。"""
    best: int | None = None
    for index in alternatives:
        if index < 0 or index >= len(rates):
            raise ValueError(f"备选下标越界：{index!r}")
        rate = rates[index]
        if rate is None:
            continue
        if best is None or float(rate) > float(rates[best]):
            best = index
    return best


def screening_gain(actual_rate: float | None, challenge_rate: float | None) -> float | None:
    """**筛选增益** = 挑战胜率 − 实际动作胜率（只用筛选选点 / 选挑战动作，不进标签）。"""
    if actual_rate is None or challenge_rate is None:
        return None
    return float(challenge_rate) - float(actual_rate)


def pair_labels(actual_won: Sequence[object], challenge_won: Sequence[object]) -> dict[str, Any]:
    """复核标签（票 02 / spec §2.4）：``W`` 挑战独赢、``L`` 原动作独赢、其余同胜 / 同负。

    返回 ``{"R", "W", "L", "same", "p", "weight", "value", "has_direction"}``：

    - ``p = (W+1)/(W+L+2)``（软标签；``W+L=0`` 时 ``has_direction = False``，p 仍给 0.5）；
    - ``weight = (W+L)/R``（有效权重；``R`` 是名义续播条数 24，不是有效条数）；
    - ``value = (W−L)/R``（放大门的**复核收益**；负结果照留，不丢）。

    单边缺失（某条续播报错 ⇒ ``None``）的续播不计入 W / L / same，但 ``R`` 不变。
    """
    if len(actual_won) != len(challenge_won):
        raise ValueError("两条续播数组长度不一致（共同续播必须一一对应）")
    total = len(actual_won)
    wins = losses = same = 0
    for actual, challenge in zip(actual_won, challenge_won, strict=True):
        if actual is None or challenge is None:
            continue
        left, right = bool(actual), bool(challenge)
        if right and not left:
            wins += 1
        elif left and not right:
            losses += 1
        else:
            same += 1
    divided = total or 1
    return {
        "R": total,
        "W": wins,
        "L": losses,
        "same": same,
        "p": (wins + 1) / (wins + losses + 2),
        "weight": (wins + losses) / divided,
        "value": (wins - losses) / divided,
        "has_direction": (wins + losses) > 0,
    }


# ---------------------------------------------------------------------------
# 抽样：240 筛点 / 80 复核点（纯函数，输入都是小 dict）
# ---------------------------------------------------------------------------


def _shuffled(items: Sequence[Mapping[str, Any]], *parts: object) -> list[Mapping[str, Any]]:
    rng = random.Random(stable_seed(*parts))
    ordered = list(items)
    rng.shuffle(ordered)
    return ordered


def _largest_remainder(total: int, sizes: Mapping[Any, int], order: Sequence[Any]) -> dict[Any, int]:
    """按份额把 ``total`` 个配额分给各格（最大余数法；并列按 ``order`` 先到先得）。"""
    keys = [key for key in order if key in sizes]
    pool = sum(int(sizes[key]) for key in keys)
    quotas = {key: 0 for key in keys}
    if total <= 0 or pool <= 0:
        return quotas
    if total >= pool:
        return {key: int(sizes[key]) for key in keys}
    remainders = []
    assigned = 0
    for key in keys:
        share = total * int(sizes[key]) / pool
        quota = int(math.floor(share))
        quotas[key] = quota
        assigned += quota
        remainders.append((share - quota, key))
    for _fraction, key in sorted(remainders, key=lambda item: (-item[0], keys.index(item[1]))):
        if assigned >= total:
            break
        quotas[key] += 1
        assigned += 1
    return quotas


def select_screening_points(
    pool: Sequence[Mapping[str, Any]],
    *,
    quotas: Mapping[tuple[str, str, str], int] | None = None,
    per_deal: int = SCREENING_PER_DEAL,
) -> dict[str, Any]:
    """从**拟合侧合格点**里选 240 个筛点（票 02；确定性、层不足单列、不跨层补）。

    ``pool`` 每项：``{"seed", "seq", "role", "type", "phase"}``。层内先按 ``(seed, seq)``
    排好、再用固定种子洗牌，贪心取到该层配额；某副牌已经取满 ``per_deal`` 个就跳过。
    返回 ``{"selected", "layers", "total", "plan_total"}``；``layers`` 逐层记
    ``quota / available / selected / shortfall``。
    """
    plan = screening_quota_plan() if quotas is None else {key: int(value) for key, value in quotas.items()}
    layers: dict[tuple[str, str, str], list[Mapping[str, Any]]] = {}
    for point in pool:
        key = (str(point["role"]), str(point["type"]), str(point["phase"]))
        layers.setdefault(key, []).append(point)
    per_seed: dict[int, int] = {}
    selected: list[dict[str, Any]] = []
    report: dict[str, dict[str, int]] = {}
    for role in ROLES:
        for qtype in QUERY_TYPES:
            for phase in PHASES:
                key = (role, qtype, phase)
                quota = int(plan.get(key, 0))
                candidates = sorted(
                    layers.get(key, ()), key=lambda point: (int(point["seed"]), int(point["seq"]))
                )
                taken = 0
                for point in _shuffled(candidates, "screening", role, qtype, phase):
                    if taken >= quota:
                        break
                    seed = int(point["seed"])
                    if per_seed.get(seed, 0) >= per_deal:
                        continue
                    per_seed[seed] = per_seed.get(seed, 0) + 1
                    selected.append(
                        {
                            "seed": seed,
                            "seq": int(point["seq"]),
                            "role": role,
                            "type": qtype,
                            "phase": phase,
                        }
                    )
                    taken += 1
                report[f"{role}|{qtype}|{phase}"] = {
                    "quota": quota,
                    "available": len(candidates),
                    "selected": taken,
                    "shortfall": quota - taken,
                }
    selected.sort(key=lambda point: (point["seed"], point["seq"]))
    return {
        "selected": selected,
        "layers": report,
        "total": len(selected),
        "plan_total": sum(plan.values()),
        "per_deal_cap": per_deal,
    }


def select_review_points(
    screening: Sequence[Mapping[str, Any]],
    *,
    high_total: int = HIGH_POTENTIAL_TOTAL,
    control_total: int = CONTROL_TOTAL,
    per_deal: int = REVIEW_PER_DEAL,
) -> dict[str, Any]:
    """从**已筛过的 240 个筛点**里选 80 个复核点（票 02；签前写死）。

    每项：``{"seed", "seq", "role", "type", "phase", "screening_gain",
    "distinguishable", "switchable"}``。规则：

    1. 每（身份 × 类型）格内按 ``(seed, seq)`` 排好、固定种子洗牌，前半（奇数时向上取整）
       进**潜力池**、后半进**对照池**；
    2. **高潜力 40**：潜力池里过滤「筛选增益 > 0 且可区分且盒内可换招」，按
       ``(增益降序, seed, seq)`` 排，逐副占位（每副 ≤ 1）取到 40；
    3. **随机对照 40**：不看筛选结果，按各格对照池大小的**最大余数配额**分配 40，格内固定
       种子洗牌后逐副占位抽（跳过已被高潜力占掉的副）；格内不足就单列、不补。

    返回 ``{"high_potential", "control", "pools", "members", "control_quotas", "shortfall"}``：
    ``members`` 逐格记潜力池 / 对照池的 ``[seed, seq]``（供复算 / 抽查）；两组都按
    ``(seed, seq)`` 升序。**不足只记进 ``shortfall``、不跨层补**（票面「不足就单列、不补」）。
    """

    def cell(point: Mapping[str, Any]) -> tuple[str, str]:
        return (str(point["role"]), str(point["type"]))

    cells: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for point in screening:
        cells.setdefault(cell(point), []).append(point)
    potential: dict[tuple[str, str], list[dict[str, Any]]] = {}
    control: dict[tuple[str, str], list[dict[str, Any]]] = {}
    pools: dict[str, dict[str, int]] = {}
    members: dict[str, dict[str, list[list[int]]]] = {}
    for key in sorted(cells, key=lambda item: (ROLES.index(item[0]), QUERY_TYPES.index(item[1]))):
        rows = sorted(cells[key], key=lambda point: (int(point["seed"]), int(point["seq"])))
        shuffled = [dict(point) for point in _shuffled(rows, "pool", key[0], key[1])]
        half = (len(shuffled) + 1) // 2
        potential[key] = shuffled[:half]
        control[key] = shuffled[half:]
        cell_name = f"{key[0]}|{key[1]}"
        pools[cell_name] = {
            "screening": len(rows),
            "potential": half,
            "control": len(rows) - half,
        }
        members[cell_name] = {
            "potential": [[int(point["seed"]), int(point["seq"])] for point in potential[key]],
            "control": [[int(point["seed"]), int(point["seq"])] for point in control[key]],
        }

    used: set[int] = set()
    high: list[dict[str, Any]] = []
    eligible = [
        point
        for key in potential
        for point in potential[key]
        if float(point.get("screening_gain", 0.0) or 0.0) > 0.0
        and bool(point.get("distinguishable"))
        and bool(point.get("switchable"))
    ]
    eligible.sort(key=lambda point: (-float(point["screening_gain"]), int(point["seed"]), int(point["seq"])))
    for point in eligible:
        if len(high) >= high_total:
            break
        seed = int(point["seed"])
        if seed in used:
            continue
        used.add(seed)
        high.append(dict(point))

    order = [
        (role, qtype)
        for role in ROLES
        for qtype in QUERY_TYPES
    ]
    sizes = {key: len(control.get(key, ())) for key in order}
    quotas = _largest_remainder(control_total, sizes, order)
    chosen: list[dict[str, Any]] = []
    control_shortfall: dict[str, int] = {}
    for key in order:
        need = int(quotas.get(key, 0))
        taken = 0
        for point in _shuffled(sorted(control.get(key, ()), key=lambda p: (int(p["seed"]), int(p["seq"]))), "control", key[0], key[1]):
            if taken >= need:
                break
            seed = int(point["seed"])
            if seed in used:
                continue
            used.add(seed)
            chosen.append(dict(point))
            taken += 1
        control_shortfall[f"{key[0]}|{key[1]}"] = need - taken
    high.sort(key=lambda point: (int(point["seed"]), int(point["seq"])))
    chosen.sort(key=lambda point: (int(point["seed"]), int(point["seq"])))
    return {
        "high_potential": high,
        "control": chosen,
        "pools": pools,
        "members": members,
        "control_quotas": {f"{key[0]}|{key[1]}": int(value) for key, value in quotas.items()},
        "shortfall": {
            "high_potential": max(0, high_total - len(high)),
            "control": sum(control_shortfall.values()),
            "control_by_cell": control_shortfall,
        },
        "per_deal_cap": per_deal,
    }


# ---------------------------------------------------------------------------
# 放大门统计（按整副牌 cluster bootstrap）
# ---------------------------------------------------------------------------


def _percentile(sorted_values: Sequence[float], quantile: float) -> float:
    """线性插值分位数（与 ``ai_eval.stats._percentile`` 同一口径）。"""
    if not sorted_values:
        raise ValueError("分位数需要非空样本")
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    position = quantile * (len(sorted_values) - 1)
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return float(sorted_values[low])
    weight = position - low
    return float(sorted_values[low]) * (1.0 - weight) + float(sorted_values[high]) * weight


def cluster_bootstrap_ci(
    values_by_cluster: Mapping[Any, Sequence[float]],
    *,
    resamples: int = CLUSTER_BOOTSTRAP_RESAMPLES,
    seed: int = CLUSTER_BOOTSTRAP_SEED,
) -> tuple[float, float]:
    """**按整副牌 cluster bootstrap** 的均值 95% 区间（固定种子、重采样整副）。

    每一步：有放回抽 ``len(clusters)`` 副牌，把抽到的副的**全部点**摊平求均值。整副一起进
    一起出，同副内相关（同一未来牌堆）因此不会被当独立样本低估方差。
    """
    keys = sorted(values_by_cluster)
    if not keys:
        raise ValueError("cluster bootstrap 需要至少一副牌")
    flattened = {key: [float(value) for value in values_by_cluster[key]] for key in keys}
    count = len(keys)
    rng = random.Random(int(seed))
    means: list[float] = []
    for _ in range(int(resamples)):
        total = 0.0
        numbers = 0
        for _draw in range(count):
            values = flattened[keys[rng.randrange(count)]]
            total += sum(values)
            numbers += len(values)
        means.append(total / numbers if numbers else 0.0)
    means.sort()
    return (_percentile(means, 0.025), _percentile(means, 0.975))


def layer_statistics(
    points: Sequence[Mapping[str, Any]],
    *,
    resamples: int = CLUSTER_BOOTSTRAP_RESAMPLES,
    seed: int = CLUSTER_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """一层复核点的读数：均值、cluster 区间、正收益副数、留一副外、单副占比。

    ``points`` 每项至少要有 ``seed``（整副牌）与 ``value``（``(W−L)/R``，没方向的点记 0）。
    """
    values = [float(point["value"]) for point in points]
    by_deal: dict[int, list[float]] = {}
    for point in points:
        by_deal.setdefault(int(point["seed"]), []).append(float(point["value"]))
    if not values:
        return {
            "points": 0,
            "deals": 0,
            "mean": None,
            "ci95": None,
            "positive_deals": 0,
            "positive_total": 0.0,
            "largest_deal_positive": 0.0,
            "largest_deal_share": None,
            "leave_one_deal_out_min": None,
            "leave_one_deal_out_positive": False,
        }
    mean = sum(values) / len(values)
    low, high = cluster_bootstrap_ci(by_deal, resamples=resamples, seed=seed)
    positive_total = sum(value for value in values if value > 0.0)
    deal_positive = {
        key: sum(value for value in group if value > 0.0) for key, group in by_deal.items()
    }
    largest = max(deal_positive.values())
    leave_one_out = [
        (sum(values) - sum(group)) / (len(values) - len(group))
        for group in by_deal.values()
        if len(values) - len(group) > 0
    ]
    leave_min = min(leave_one_out) if leave_one_out else None
    return {
        "points": len(values),
        "deals": len(by_deal),
        "mean": mean,
        "ci95": [low, high],
        "positive_deals": sum(1 for value in deal_positive.values() if value > 0.0),
        "positive_total": positive_total,
        "largest_deal_positive": largest,
        "largest_deal_share": (largest / positive_total) if positive_total > 0 else None,
        "leave_one_deal_out_min": leave_min,
        "leave_one_deal_out_positive": leave_min is not None and leave_min > 0.0,
    }


def yield_per_thousand(
    points: Sequence[Mapping[str, Any]],
    branches: int,
    *,
    switch_key: str = "switchable",
) -> dict[str, Any]:
    """每千条分支里「可区分 + 可换招 + 复核为正」的**独立局面**数（票 02「分身份报」）。"""
    if branches <= 0:
        return {"situations": 0, "branches": 0, "per_thousand": None}
    situations = sum(
        1
        for point in points
        if bool(point.get("distinguishable"))
        and bool(point.get(switch_key))
        and float(point.get("value", 0.0)) > 0.0
    )
    return {
        "situations": situations,
        "branches": int(branches),
        "per_thousand": 1000.0 * situations / int(branches),
    }


def gate_verdict(
    high_points: Sequence[Mapping[str, Any]],
    control_points: Sequence[Mapping[str, Any]],
    *,
    resamples: int = CLUSTER_BOOTSTRAP_RESAMPLES,
    seed: int = CLUSTER_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """**放大门**判词（spec §2.4；签前写死、看结果不改）。

    门 = 高潜力层五项全真：均值 > 0、cluster 95% 下界 > 0、正收益副数 ≥ 10、
    留一副外均值 > 0、单一牌局贡献 ≤ 正收益总和的 25%。随机对照层只报不设门；
    另报「对照显著为负」（区间上界 < 0）供「先改采样 / 特征」参考。
    """
    high = layer_statistics(high_points, resamples=resamples, seed=seed)
    control = layer_statistics(control_points, resamples=resamples, seed=seed)
    checks = {
        "mean_positive": high["mean"] is not None and high["mean"] > 0.0,
        "cluster_ci_low_positive": high["ci95"] is not None and high["ci95"][0] > 0.0,
        "enough_positive_deals": high["positive_deals"] >= MIN_POSITIVE_DEALS,
        "leave_one_deal_out_positive": bool(high["leave_one_deal_out_positive"]),
        "single_deal_share_within_cap": high["largest_deal_share"] is not None
        and high["largest_deal_share"] <= MAX_SINGLE_DEAL_SHARE,
    }
    return {
        "high_potential": high,
        "control": control,
        "checks": checks,
        "pass": all(checks.values()),
        "control_significantly_negative": control["ci95"] is not None
        and control["ci95"][1] < 0.0,
        "thresholds": {
            "min_positive_deals": MIN_POSITIVE_DEALS,
            "max_single_deal_share": MAX_SINGLE_DEAL_SHARE,
            "bootstrap_resamples": resamples,
            "bootstrap_seed": seed,
        },
    }


# ---------------------------------------------------------------------------
# 软标签拟合（只拟合新表；零锚 + 有效权重归一 + L2）
# ---------------------------------------------------------------------------


def _softplus(value: float) -> float:
    """数值稳定的 ``log(1 + exp(value))``。"""
    if value > 0.0:
        return value + math.log1p(math.exp(-value))
    return math.log1p(math.exp(value))


def _bce(p: float, z: float) -> float:
    """目标 ``p`` 对 logit ``z`` 的二元交叉熵（``p·softplus(−z) + (1−p)·softplus(z)``）。"""
    return float(p) * _softplus(-float(z)) + (1.0 - float(p)) * _softplus(float(z))


def _sigmoid(value: float) -> float:
    if value >= 0.0:
        return 1.0 / (1.0 + math.exp(-value))
    exp = math.exp(value)
    return exp / (1.0 + exp)


def _solve_linear(matrix: Sequence[Sequence[float]], rhs: Sequence[float]) -> list[float]:
    """列主元高斯消元（纯 Python；``λ > 0`` ⇒ Hessian 正定，不会退化）。"""
    size = len(rhs)
    aug = [list(matrix[row]) + [float(rhs[row])] for row in range(size)]
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(aug[row][column]))
        if abs(aug[pivot][column]) < 1e-14:
            raise ValueError("Hessian 奇异（λ 必须为正）")
        if pivot != column:
            aug[column], aug[pivot] = aug[pivot], aug[column]
        divisor = aug[column][column]
        for row in range(column + 1, size):
            factor = aug[row][column] / divisor
            if factor == 0.0:
                continue
            for inner in range(column, size + 1):
                aug[row][inner] -= factor * aug[column][inner]
    solution = [0.0] * size
    for row in range(size - 1, -1, -1):
        total = aug[row][size] - sum(
            aug[row][inner] * solution[inner] for inner in range(row + 1, size)
        )
        solution[row] = total / aug[row][row]
    return solution


def _design(
    pairs: Sequence[Mapping[str, Any]],
) -> tuple[list[tuple[str, str]], list[dict[str, Any]]]:
    """把教师对展开成**合成权重**的设计行（列 = ``(身份, 特征)``，即 ``shared + 身份块``）。

    拟合变量是**合成权重** ``c[身份, 特征]``（读口交出去的那个和）；单块 / 合成的两道盒子
    由「``|c| ≤ box`` + 特征级**块范数**」承担——见 :func:`fit_soft_label` 与
    :func:`_block_norm`（2026-12-19 验收 P1-1：旧版只在量化时夹合成盒子，选 λ 时评的权重
    根本没法部署）。
    """
    keys: list[tuple[str, str]] = []
    index_of: dict[tuple[str, str], int] = {}
    rows: list[dict[str, Any]] = []
    for pair in pairs:
        weight = float(pair.get("weight", 0.0))
        if weight <= 0.0:
            continue
        identity = str(pair["identity"])
        if identity not in weights.CORRECTION_IDENTITIES:
            raise ValueError(f"未知的身份块 {identity!r}")
        entries: list[tuple[int, float]] = []
        for feature, delta in sorted((pair.get("diff") or {}).items()):
            value = float(delta)
            if value == 0.0:
                continue
            column = (identity, str(feature))
            if column not in index_of:
                index_of[column] = len(keys)
                keys.append(column)
            entries.append((index_of[column], value))
        rows.append(
            {
                "seed": int(pair.get("seed", 0)),
                "gap": float(pair.get("gap", 0.0)),
                "p": float(pair["p"]),
                "weight": weight,
                "entries": entries,
            }
        )
    return keys, rows


def _feature_groups(keys: Sequence[tuple[str, str]]) -> list[list[int]]:
    """同一特征的合成权重列（各身份）分一组——块范数的二次型按特征耦合。"""
    groups: dict[str, list[int]] = {}
    for index, (_identity, feature) in enumerate(keys):
        groups.setdefault(str(feature), []).append(index)
    return [groups[name] for name in sorted(groups)]


def _block_norm(groups: Sequence[Sequence[int]], vector: Sequence[float]) -> float:
    """**块权重平方和** ``‖w‖²``：合成权重 ``c`` 在**最小范数拆分**下的值。

    一个特征有 k 个身份在数据里出现过（k = 1 或 2）：拆分 ``s = Σc/(k+1)``、
    ``i_I = c_I − s`` 正是 ``min ‖w‖² s.t. shared + i_I = c_I`` 的解 ⇒
    ``‖w‖² = s² + Σ_I (c_I − s)²``。**两道盒子同时被守住**：``|c_I| ≤ box`` 时
    ``|s| ≤ k·box/(k+1) < box``、``|i_I| = |(k c_I − Σ_{J≠I} c_J)/(k+1)| ≤ box``（k ≤ 2）。
    """
    total = 0.0
    for indices in groups:
        count = len(indices)
        values = [float(vector[index]) for index in indices]
        shared = sum(values) / (count + 1.0)
        total += shared * shared + sum((value - shared) ** 2 for value in values)
    return total


def _split_blocks(vector: Sequence[float], keys: Sequence[tuple[str, str]]) -> dict[str, float]:
    """合成权重 → 可部署的**块权重**（``ddz|shared|f`` + ``ddz|<身份>|f`` 的最小范数拆分）。"""
    by_feature: dict[str, list[tuple[str, int]]] = {}
    for index, (identity, feature) in enumerate(keys):
        by_feature.setdefault(str(feature), []).append((str(identity), index))
    out: dict[str, float] = {}
    for feature in sorted(by_feature):
        entries = by_feature[feature]
        count = len(entries)
        total = sum(float(vector[index]) for _identity, index in entries)
        shared = total / (count + 1.0)
        out[weights.correction_key("shared", feature)] = shared
        for identity, index in entries:
            out[weights.correction_key(identity, feature)] = float(vector[index]) - shared
    return out


def _row_dot(entries: Sequence[tuple[int, float]], vector: Sequence[float]) -> float:
    return sum(value * vector[index] for index, value in entries)


def pair_loss(
    weights_map: Mapping[str, float],
    pairs: Sequence[Mapping[str, Any]],
    *,
    temperature: float = FIT_TEMPERATURE,
) -> float:
    """按**有效权重总和归一**的软标签平均损失（不加 L2；``Σω = 0`` ⇒ 0.0）。

    ``weights_map`` 是 ``{ddz|<块>|<特征>: 权重}``（零修正传 ``{}``）；教师对的 ``p`` /
    ``weight`` 原样读，**不经过** ``query_sign`` / ``lose_weight``。
    """
    total_weight = 0.0
    total = 0.0
    for pair in pairs:
        weight = float(pair.get("weight", 0.0))
        if weight <= 0.0:
            continue
        identity = str(pair["identity"])
        delta = 0.0
        for feature, value in (pair.get("diff") or {}).items():
            if float(value) == 0.0:
                continue
            for block in ("shared", identity):
                key = weights.correction_key(block, str(feature))
                delta += float(value) * float(weights_map.get(key, 0.0))
        z = (float(pair.get("gap", 0.0)) + delta) / float(temperature)
        total += weight * _bce(float(pair["p"]), z)
        total_weight += weight
    return total / total_weight if total_weight > 0.0 else 0.0


def fit_soft_label(
    pairs: Sequence[Mapping[str, Any]],
    *,
    lam: float,
    temperature: float = FIT_TEMPERATURE,
    max_iterations: int = FIT_MAX_ITERATIONS,
    tolerance: float = FIT_TOLERANCE,
    box: float = CORRECTION_UNIT,
) -> dict[str, Any]:
    """**软标签成对拟合**（票 02 原型 / 票 03 正式；只拟合新表）。

    ``pairs`` 每项：``{"seed", "identity"(lord|farmer), "diff"({特征: 挑战−实际}),
    "gap"(v16 挑战−实际), "p", "weight"}``。目标：

        min  Σ_i ω_i · BCE(p_i, σ((g_i + w·Δ_i)/T)) / Σ_i ω_i  +  (λ/2) · ‖w‖²
        s.t. |w_块| ≤ box  且  |w_shared + w_身份块| ≤ box（**两个盒子都在拟合里**）

    - **两个盒子都在拟合里**（2026-12-19 验收 P1-1）：优化变量是**合成权重**
      ``c[身份, 特征]``（= 读口交出去的 ``shared + 身份块``），盒子落在 ``|c| ≤ box`` 上；
      ``‖w‖²`` 用 :func:`_block_norm`（**最小范数拆分**下的块范数），而那个拆分的单块必然
      也在盒子里（``k ≤ 2``，见 :func:`_block_norm`）⇒ 返回的块权重**直接可部署**。旧版
      只夹单块、合成只在量化时夹，选 λ 时评的权重根本没法部署；
    - **零锚**：没有 λ 以外的先验，``w = 0`` 就是「不加修正」；
    - **有效权重归一**：损失除以 ``Σ ω_i``（平均损失，不是求和）；
    - **不混行为克隆锚对**：``pairs`` 里只有复核教师对；签名里**没有** ``lose_weight`` /
      ``query_sign`` 入口（教师对不因原局输了被清零）；
    - **「没有方向」≠「没有可学特征」**（2026-12-19 验收 P2-1）：``Σω = 0`` ⇒ 空权重、损失 0；
      ``Σω > 0`` 但 ``diff`` 全空 ⇒空权重、**损失照 :func:`pair_loss` 算**（不是 0）；
    - 解法：**活跃集 Newton**（2026-12-19 验收 P1）：贴边且梯度朝外的维度**冻结**（KKT 乘子
      为正）、只在自由维度上解 Newton 步、回溯线搜索 + 投影；**收敛判据 = 投影梯度**
      max|pg| < tolerance（贴边且朝外 ⇒ pg = 0，不算未收敛）或 **Newton 减量**
      ``−g_F·Δ_F/2 < FIT_DECREMENT_TOLERANCE``（双精度下够不到投影梯度判据时用）。旧版
      「无约束步 + 逐维截断」在一个权重贴边后会把别的权重也卡死（两维反例停在 (−4.09, 8)、
      目标 2.438，最优 (0.81, 8)、0.867）。``λ > 0`` ⇒ Hessian 正定 ⇒ 唯一最优；
    - **未收敛的结果不能直接用于 λ 选择**（:func:`select_lambda` 会跳过 ``converged=False``
      的折并把该 λ 的留出损失记 ``None``）。

    返回 ``{"weights"{块键: 浮点}, "keys", "iterations", "converged", "loss", "loss_at_zero",
    "effective_weight", "direction_points"}``；``weights`` 是**块权重**（``shared`` +
    各身份块），其合成权重（``shared + 身份块``）就是拟合变量 ⇒ 单块与合成都在盒子里。
    """
    if lam <= 0.0:
        raise ValueError(f"λ 必须为正：{lam}")
    if temperature <= 0.0:
        raise ValueError(f"温度必须为正：{temperature}")
    if box <= 0.0:
        raise ValueError(f"盒子必须为正：{box}")
    keys, rows = _design(pairs)
    effective = sum(row["weight"] for row in rows)
    direction = len(rows)
    if effective <= 0.0:
        # 没有方向（Σω = 0）：参数与损失都无从谈起，空权重 + 0 损失
        return {
            "weights": {},
            "keys": (),
            "iterations": 0,
            "converged": True,
            "loss": 0.0,
            "loss_at_zero": 0.0,
            "effective_weight": 0.0,
            "direction_points": direction,
        }
    if not keys:
        # 有方向但没有一条可学的特征差：空权重，**损失照 pair_loss 算**（不是 0）
        loss = pair_loss({}, pairs, temperature=temperature)
        return {
            "weights": {},
            "keys": (),
            "iterations": 0,
            "converged": True,
            "loss": loss,
            "loss_at_zero": loss,
            "effective_weight": effective,
            "direction_points": direction,
        }
    groups = _feature_groups(keys)
    size = len(keys)

    def objective(vector: Sequence[float]) -> float:
        total = 0.0
        for row in rows:
            z = (row["gap"] + _row_dot(row["entries"], vector)) / temperature
            total += row["weight"] * _bce(row["p"], z)
        return total / effective + 0.5 * lam * _block_norm(groups, vector)

    def gradient_hessian(point: Sequence[float]) -> tuple[list[float], list[list[float]]]:
        gradient = [0.0] * size
        hessian = [[0.0] * size for _ in range(size)]
        for row in rows:
            z = (row["gap"] + _row_dot(row["entries"], point)) / temperature
            sigma = _sigmoid(z)
            coefficient = row["weight"] / effective / temperature
            first = coefficient * (sigma - row["p"])
            second = coefficient * sigma * (1.0 - sigma) / temperature
            entries = row["entries"]
            for left, left_value in entries:
                gradient[left] += first * left_value
                for right, right_value in entries:
                    hessian[left][right] += second * left_value * right_value
        for indices in groups:
            count = len(indices)
            shared = sum(point[index] for index in indices) / (count + 1.0)
            for left in indices:
                gradient[left] += lam * (point[left] - shared)
                for right in indices:
                    hessian[left][right] += lam * (
                        (1.0 if left == right else 0.0) - 1.0 / (count + 1.0)
                    )
        return gradient, hessian

    vector = [0.0] * size
    loss_at_zero = objective(vector)
    converged = False
    iterations = 0
    # **活跃集 Newton**（2026-12-19 验收 P1：旧版「无约束步 + 逐维截断」在某个权重贴到
    # 边界后会把别的权重也卡死——两维反例停在 (−4.09, 8)、目标 2.438 而最优 (0.81, 8)、
    # 0.867）。现在：贴边且梯度朝外的维度**冻结**（KKT 乘子为正），只在自由维度上解 Newton；
    # 收敛判据 = **投影梯度** max|pg| < tol（贴边且朝外 ⇒ pg=0，不算未收敛）。
    for iterations in range(1, max_iterations + 1):
        gradient, hessian = gradient_hessian(vector)
        binding = [
            (vector[index] <= -box + BOUND_TOL and gradient[index] > 0.0)
            or (vector[index] >= box - BOUND_TOL and gradient[index] < 0.0)
            for index in range(size)
        ]
        projected = [0.0 if binding[index] else gradient[index] for index in range(size)]
        if max(abs(value) for value in projected) < tolerance:
            converged = True
            break
        free = [index for index in range(size) if not binding[index]]
        if not free:
            converged = True
            break
        step = [0.0] * size
        if len(free) == size:
            solution = _solve_linear(hessian, [-value for value in gradient])
            for index in range(size):
                step[index] = solution[index]
        else:
            reduced = [[hessian[left][right] for right in free] for left in free]
            solution = _solve_linear(reduced, [-gradient[index] for index in free])
            for position, index in enumerate(free):
                step[index] = solution[position]
        # Newton 减量（还能降多少目标）：双精度下投影梯度判据够不到时，这里会先到 1e-20 量级
        decrease = -0.5 * sum(gradient[index] * step[index] for index in free)
        if decrease < FIT_DECREMENT_TOLERANCE:
            converged = True
            break
        current = objective(vector)
        alpha = 1.0
        moved = False
        for _attempt in range(80):
            trial = [
                min(box, max(-box, vector[index] + alpha * step[index]))
                for index in range(size)
            ]
            if objective(trial) < current:
                vector = trial
                moved = True
                break
            alpha *= 0.5
        if not moved:
            break
    loss = objective(vector)
    blended = _split_blocks(vector, keys)
    return {
        "weights": blended,
        "keys": tuple(blended),
        "iterations": iterations,
        "converged": converged,
        "loss": loss,
        "loss_at_zero": loss_at_zero,
        "effective_weight": effective,
        "direction_points": direction,
    }


def quantize_correction(
    fitted: Mapping[str, float],
    *,
    scale: float = float(weights.WEIGHT_SCALE),
    box: int = weights.CORRECTION_BOX,
) -> tuple[tuple[str, int], ...]:
    """拟合值 → ``CorrectionTable`` 的**整数刻度行**（守住单块 + 合成两道盒子）。

    逐行 ``round(w × scale)`` 并夹到 ``[−box, +box]``；再按特征把 ``shared + 身份块`` 的**合成**
    也夹进盒子（读口交出去的是那个和）——越界时先动身份块。返回按键升序的 ``(键, 整数)`` 行，
    零值行**不进表**（0 样本 / 零权重 = 读方回落锚 0）。
    """
    rows = {str(key): int(round(float(value) * scale)) for key, value in fitted.items()}
    for key, value in list(rows.items()):
        if abs(value) > box:
            rows[key] = box if value > 0 else -box
    by_feature: dict[str, dict[str, int]] = {}
    for key, value in rows.items():
        block, _sep, feature = key.partition("|")[2].partition("|")
        by_feature.setdefault(feature, {})[block] = value
    for feature, blocks in by_feature.items():
        shared = blocks.get("shared", 0)
        for identity in weights.CORRECTION_IDENTITIES:
            if identity not in blocks:
                continue
            total = shared + blocks[identity]
            if abs(total) > box:
                cap = box if total > 0 else -box
                blocks[identity] = max(-box, min(box, cap - shared))
    out: list[tuple[str, int]] = []
    for key in sorted(rows):
        value = rows[key]
        block, _sep, feature = key.partition("|")[2].partition("|")
        current = by_feature.get(feature, {}).get(block, value)
        if current:
            out.append((key, int(current)))
    return tuple(out)


def deployable_weights(
    fitted: Mapping[str, float],
    *,
    scale: float = float(weights.WEIGHT_SCALE),
    box: int = weights.CORRECTION_BOX,
) -> dict[str, float]:
    """拟合值 → **实际可部署**的块权重（先 :func:`quantize_correction` 量化 + 夹两道盒子，
    再除回分）。留一副外评估、以及「学到的东西能不能落地」的读数都用这一份。"""
    return {
        str(key): value / float(scale)
        for key, value in quantize_correction(fitted, scale=scale, box=box)
    }


def select_lambda(
    pairs: Sequence[Mapping[str, Any]],
    *,
    lambdas: Sequence[float] = FIT_LAMBDAS,
    temperature: float = FIT_TEMPERATURE,
) -> dict[str, Any]:
    """**留一副外**（leave-one-deal-out）选 λ（票 02：按副留一或固定保守 λ）。

    对每个 λ：逐副留出（掉该副的所有教师对）用其余对拟合、在留出副上算按有效权重归一的
    平均损失；λ 的读数是各折的均值。**并列取更大的 λ**（更保守）。同时报零修正
    （``w = 0``）在同一批留出副上的基线损失，供「有没有学到东西」对照。

    **评估用的是实际可部署的权重**（2026-12-19 验收 P1-1）：拟合值先过
    :func:`deployable_weights`（整数刻度量化 + 两道盒子）再算留出损失，所以
    ``held_out_loss`` 与部署后一致；浮点权重那一列只作诊断（``held_out_loss_float``）。

    **未收敛的折不参与**（2026-12-19 验收 P1）：某折 ``fit_soft_label(...)["converged"]``
    为假 ⇒ 那一折的留出损失不算、该 λ 的 ``held_out_loss`` 记 ``None``（不参与最优比较），
    并记 ``converged`` / ``unconverged_folds``；全部 λ 都不收敛 ⇒ ``best_lambda = None``。
    """
    seeds = sorted({int(pair["seed"]) for pair in pairs if float(pair.get("weight", 0.0)) > 0.0})
    report: dict[str, Any] = {}
    if not seeds:
        return {"lambdas": {}, "best_lambda": max(lambdas), "folds": 0, "zero_baseline": None}
    fold_data: list[tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]] = []
    for seed in seeds:
        train = [pair for pair in pairs if int(pair.get("seed", 0)) != seed]
        held = [
            pair
            for pair in pairs
            if int(pair.get("seed", 0)) == seed and float(pair.get("weight", 0.0)) > 0.0
        ]
        if held:
            fold_data.append((train, held))
    baseline_folds = [pair_loss({}, held, temperature=temperature) for _train, held in fold_data]
    for lam in lambdas:
        folds: list[float] = []
        float_folds: list[float] = []
        unconverged = 0
        for train, held in fold_data:
            fitted = fit_soft_label(train, lam=float(lam), temperature=temperature)
            if not fitted["converged"]:
                unconverged += 1
                continue
            folds.append(
                pair_loss(deployable_weights(fitted["weights"]), held, temperature=temperature)
            )
            float_folds.append(pair_loss(fitted["weights"], held, temperature=temperature))
        report[f"{float(lam):g}"] = {
            "lambda": float(lam),
            "held_out_loss": (sum(folds) / len(folds)) if folds and unconverged == 0 else None,
            "held_out_loss_float": (sum(float_folds) / len(float_folds))
            if float_folds and unconverged == 0
            else None,
            "folds": len(fold_data),
            "converged_folds": len(folds),
            "converged": unconverged == 0,
            "unconverged_folds": unconverged,
        }
    best = None
    for name, entry in report.items():
        if entry["held_out_loss"] is None:
            continue
        if best is None or entry["held_out_loss"] < report[best]["held_out_loss"] - 1e-12:
            best = name
        elif abs(entry["held_out_loss"] - report[best]["held_out_loss"]) <= 1e-12 and entry["lambda"] > report[best]["lambda"]:
            best = name
    return {
        "lambdas": report,
        "best_lambda": None if best is None else report[best]["lambda"],
        "folds": len(fold_data),
        "zero_baseline": (sum(baseline_folds) / len(baseline_folds)) if baseline_folds else None,
    }


def leave_one_deal_out(
    pairs: Sequence[Mapping[str, Any]],
    *,
    lambdas: Sequence[float] = FIT_LAMBDAS,
    temperature: float = FIT_TEMPERATURE,
) -> dict[str, Any]:
    """**按副留一选 λ**（票面用词；实现就是 :func:`select_lambda`）。"""
    return select_lambda(pairs, lambdas=lambdas, temperature=temperature)

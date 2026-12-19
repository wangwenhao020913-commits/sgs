"""``ai-v18-v-teacher`` 协议 ``vteacher-v1`` 的纯函数核与离线接口（票 02 / 票 03）。

本模块是**冻结 V 的离线短推演教师**（`ai-v18-v-teacher` spec §2 / §3 / §10）的唯一实现处：

- **协议常量**：``vteacher-v1`` 的哈希域、固定独立研究种子 ``VTEACHER_RESEARCH_SEED``、
  研究随机流派生 ``research_seed(purpose, slot_no, j)``、复核续播种子派生
  ``vteacher_review_continuation_seed(seed, seq, r)``；
- **选择规则 C / C0**（spec §5.3）：8 个可能局面的配对差，前 4 / 后 4 两半均值各自严格
  ``> 1e-9`` 才换 B；平局 / 回退 / 不足一律保留 A；
- **回退汇总与判词**（spec §6.3–§6.4）：按点去重、总回退 ≥ 39 或任一原因 ≥ 20 ⇒
  ``readout_infeasible``；``effect_positive`` / ``pass`` 公式；分层 cluster bootstrap；
- **缓存 / 行绑定校验**（spec §3.5）：协议 / 环境 / 清单 / 样本域 / 动作 canonical JSON /
  下标 / j·r / choices 摘要逐项绑定，缺键、重复、假布尔、非严格整数一律 fail-closed；
- **回合收尾只读观测点、V 边界读法、隐藏可能局面采样、研究随机流 / 引擎随机流隔离**：
  见本文件后半（票 02 实现；不改引擎）。

口径边界（spec §0.4 / §11 / §12）：

- 本模块**不**训练、不拟合权重、不改线上策略、不写记录流、不改 ``heuristic.py`` /
  ``weights_data.py``；``v-eval-v1`` 只在预注册的离线研究规则里被读。
- 教师侧只接收根合法视角、候选、冻结 A / B、独立研究随机流与 U；**不接收**原局 seed、
  真实隐藏牌分配、真实牌堆顺序或终局结果。隔离驱动另见 :mod:`sgs_train.vteacher` 的
  重放段（票 02 实现）。

本文件只放纯函数与离线接口；重活（旧批扫描 / 成本试算 / 票 03 的 192 点试点）在
``.scratch/ai-v18-v-teacher/probe_vteacher.py``，不进 ``tests/run_all.sh``。
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from collections.abc import Iterable, Mapping, Sequence
from fractions import Fraction
from typing import Any

from sgs_train.ddz_fit import stable_seed

__all__ = [
    "VTeacherDataError",
    "VTeacherError",
    "VTeacherHiddenExclusion",
    "VTeacherReadoutFailure",
    "VTEACHER_BOOTSTRAP_RESAMPLES",
    "VTEACHER_BOOTSTRAP_SEED",
    "VTEACHER_CACHE_KEYS",
    "VTEACHER_CHOICE_DELTA",
    "VTEACHER_DATA_ERROR_REASONS",
    "VTEACHER_FALLBACK_REASONS",
    "VTEACHER_FALLBACK_REASON_LIMIT",
    "VTEACHER_FALLBACK_TOTAL_LIMIT",
    "VTEACHER_HASH_DOMAINS",
    "VTEACHER_HIDDEN_EXCLUSION_REASONS",
    "VTEACHER_MAX_ASKS",
    "VTEACHER_MAX_STEPS",
    "VTEACHER_PROTOCOL",
    "VTEACHER_RESEARCH_PURPOSES",
    "VTEACHER_RESEARCH_SEED",
    "VTEACHER_REVIEW_CONTINUATIONS",
    "VTEACHER_ROLES",
    "VTEACHER_SAMPLE_DOMAINS",
    "VTEACHER_SHORT_SAMPLES",
    "VTEACHER_SLOTS_PER_ROLE",
    "VTEACHER_SLOT_TOTAL",
    "vteacher_choose",
    "vteacher_selection",
    "vteacher_match_slots",
    "vteacher_hash",
    "vteacher_research_seed",
    "vteacher_review_continuation_seed",
    "vteacher_seed_int",
    "vteacher_root_reading",
    "vteacher_idle_problems",
    "VTeacherTurnEndObserver",
    "vteacher_at_turn_end",
    "vteacher_boundary_flags",
    "vteacher_terminal_outcome",
    "vteacher_view_snapshot",
    "vteacher_known_card_ids",
    "vteacher_role_stratum",
    "vteacher_state_hidden_audit",
    "vteacher_hidden_safety",
    "vteacher_hidden_sync",
    "vteacher_replay_prefix",
    "vteacher_short_branch",
    "vteacher_short_rollout_point",
    "vteacher_review_branch",
    "vteacher_review_point",
    "vteacher_hidden_plan",
    "vteacher_sample_hidden",
    "vteacher_apply_hidden",
    "vteacher_state_layout_problem",
    "vteacher_point_contributions",
    "vteacher_metrics",
    "vteacher_bootstrap",
    "vteacher_gate",
    "vteacher_fallback_summary",
    "vteacher_cache_key",
    "vteacher_cache_matches",
    "vteacher_short_rows_problem",
    "vteacher_review_rows_problem",
    "vteacher_won_array_problem",
    "vteacher_threshold_crossing",
]


# ---------------------------------------------------------------------------
# 协议常量（spec §2 签收冻结，看结果不改）
# ---------------------------------------------------------------------------

VTEACHER_PROTOCOL = "vteacher-v1"
"""新协议前缀：所有哈希域 / 缓存协议版本 / 研究随机流都带它（spec §1.3 / §4.3）。"""

VTEACHER_RESEARCH_SEED = 20261219
"""固定独立研究种子（spec §2；**不从原局 seed / seq 派生**）。"""

VTEACHER_BOOTSTRAP_SEED = 20261220
"""分层 bootstrap 的固定域种子（spec §6.3：每层 ``stable_seed(..., "bootstrap", role, 20261220)``）。"""

VTEACHER_HASH_DOMAINS: tuple[str, ...] = (
    "match",
    "query",
    "signature",
    "representative",
    "bootstrap",
)
"""选择 / bootstrap 的哈希域闭集（spec §4.3；短推演 ``hidden`` / ``ai`` / ``engine`` 不是选择域）。"""

VTEACHER_RESEARCH_PURPOSES: tuple[str, ...] = ("hidden", "ai", "engine")
"""短推演研究随机流的三个用途（spec §3.3 / §4.3）。"""

VTEACHER_SAMPLE_DOMAINS: tuple[str, ...] = ("short", "review")
"""样本域闭集：``short`` = 短推演（j=0…7），``review`` = 终局复核（r=500…515）。"""

VTEACHER_ROLES: tuple[str, ...] = ("landlord", "farmer_first", "farmer_second")
"""三身份层（固定顺序；spec §4.3）。"""

VTEACHER_SLOTS_PER_ROLE = 64
"""每身份层的配额点数（spec §2 / §4.2）：64 × 3 = 192。"""

VTEACHER_SLOT_TOTAL = VTEACHER_SLOTS_PER_ROLE * len(VTEACHER_ROLES)
"""预注册总点数 192。"""

VTEACHER_SHORT_SAMPLES = 8
"""每点短推演的可能局面数 j = 0…7（spec §5.1）。"""

VTEACHER_REVIEW_CONTINUATIONS: tuple[int, ...] = tuple(range(500, 516))
"""终局复核的 16 个全新 r 域（spec §6.1：r = 500…515；旧批域不复用）。"""

VTEACHER_CHOICE_DELTA = 1e-9
"""两半均值的严格门槛 δ（spec §2 / §5.3：固定 δ=0，浮点判等容差 1e-9，看结果不改）。"""

VTEACHER_BOOTSTRAP_RESAMPLES = 2000
"""分层 cluster bootstrap 重抽次数（spec §6.3）。"""

VTEACHER_FALLBACK_TOTAL_LIMIT = 39
"""总回退点达到 39（>20% of 192）⇒ ``readout_infeasible``（spec §2 / §6.4）。"""

VTEACHER_FALLBACK_REASON_LIMIT = 20
"""任一原因达到 20 点（>10% of 192）⇒ ``readout_infeasible``（spec §2 / §6.4）。"""

VTEACHER_MAX_STEPS = 16384
"""短推演单支 ``_step`` 上限（spec §2；票 02 实测旧批最坏值后只许上调一次）。"""

VTEACHER_MAX_ASKS = 512
"""短推演单支询问上限（spec §2；票 02 实测旧批最坏值后只许上调一次）。"""

VTEACHER_FALLBACK_REASONS: tuple[str, ...] = (
    "root_actor_dead",
    "legal_draw",
    "boundary_missed",
    "boundary_dirty",
    "limit_exceeded",
    "v_readout_error",
    "not_doudizhu_three_player",
    "actor_identity_not_side",
    "camp_extinct_unfinished",
    "readout_failure",
)
"""观测失败（== 回退）的合法原因闭集（spec §3.2 / §5.2 / §6.4）。

- ``root_actor_dead``：未终局但原行动者已阵亡；C 与 C0 都保留 A、仍入 192、单列；
- ``legal_draw``：合法平局 / 无胜方（如 ``round_limit`` / 双牌堆空）——**不记 0**；
- ``boundary_missed``：没有在预注册观测点命中（分支未到收尾且未终局）；
- ``boundary_dirty``：首次回卷（``_turn_pc == 0``）时仍有挂起残留（如旧批 seed
  ``10830410544973124292`` 的 ``_move_pending`` 永久非空）——fail-closed 立即中止，**不等**
  下一次回卷（下一回合若被翻面跳过会 ``turn_seq`` 不增、造成假命中）；观测点限制，计回退；
- ``limit_exceeded``：步数 / 询问超限；
- ``v_readout_error`` / ``not_doudizhu_three_player`` / ``actor_identity_not_side`` /
  ``camp_extinct_unfinished``：合法但无法可靠读 V 的细分原因；
- ``readout_failure``：兜底的无法读数（不猜、不静默记 0）。

**正常策略保留 A（两半不一致 / 不够好）不在本表**——它不算回退。数据错误（缺配对 /
非法动作 / 泄漏 / 快照错位 / 丢失终局标签 / 分支未完成 / 缓存冲突）也不在本表，见
:data:`VTEACHER_DATA_ERROR_REASONS`，必须立即停、不能用回退掩盖。
"""

VTEACHER_DATA_ERROR_REASONS: tuple[str, ...] = (
    "missing_terminal_label",
    "branch_incomplete",
    "illegal_action",
    "leak",
    "pair_missing",
    "match_invalid",
    "state_mismatch",
    "cache_conflict",
    "sampling_mismatch",
    "validation_failed",
)
"""数据错误原因闭集（spec §6.4 ③）：出现即数据无效 / 立即停，**不得**回退或补抽掩盖。"""

VTEACHER_HIDDEN_EXCLUSION_REASONS: tuple[str, ...] = (
    # 继承 pilot2 的四类顶牌依赖（spec §3.3「继承 pilot2」）
    "deck_arrange_known_top",
    "revealed_top_or_unclassified",
    "rejudge_deck_top_or_unclassified",
    "unclassified_top_dependency",
    # 签收冻结的新隐藏安全初始清单（spec §3.3 / 票 02 第 3 条；只可追加、不可删除放宽）
    "processing_concealed",
    "borrowed_hand",
    "hidden_hero_zone",
    "known_face_in_hidden_zone",
    "candidate_or_history_leak",
    "hidden_card_tag",
    "deck_ledger_not_reconstructible",
    "view_state_mismatch",
    "sampling_mismatch",
    "non_card_hidden_info",
    "public_top_not_in_root_view",
    "non_zone_card_reference",
    "virtual_source_undetermined",
    "view_inconsistent",
    "audit_unclassified",
)
"""隐藏安全整询问排除原因闭集（spec §3.3 / 票 02；**只增不减**，签收前冻结清单）。

前三类四格继承旧 `pilot2_top_dependency_reason`（`deck_arrange` / 非空 `revealed` /
`REJUDGE` / 未登记声明）；其余为本轮新增初始清单：`processing_concealed`、`borrowed_hand`、
`hidden_hero_zone`、`known_face_in_hidden_zone`（公开后回手 / 公开历史）、`hidden_card_tag`、
`deck_ledger_not_reconstructible`（创建 / 移除牌或账本对不上）、`view_state_mismatch`、
`sampling_mismatch`、`non_card_hidden_info`、`public_top_not_in_root_view`（舌剑公开顶不在
根视角）、`non_zone_card_reference`（被替换 / 未知牌 id 出现在未同步的非牌区字段）、
`virtual_source_undetermined`、`view_inconsistent`、`audit_unclassified`（审计不能完成）。
排除必须在看任何续播胜负前按冻结清单执行并计数；冻结后混入已排除点 ⇒ 数据无效。
"""

VTEACHER_CACHE_KEYS: tuple[str, ...] = (
    "protocol",
    "environment_sha256",
    "manifest_sha256",
    "sample_domain",
    "slot_no",
    "seed",
    "seq",
    "seat",
    "action",
    "index",
    "j",
    "r",
    "choices_sha256",
)
"""缓存复用必须逐项匹配的字段（spec §3.5）。

含协议 / 环境 / 清单 / 样本域 / 动作 canonical JSON / 下标 / j·r / **choices 摘要**；
另带 ``slot_no / seed / seq / seat`` 把结果行绑回冻结清单里的那一点（防"头对、行错配"）。
短推演行 ``j`` 非空、``r`` / ``choices_sha256`` 为 ``None``；复核行相反且 ``choices_sha256``
必须是 64 位小写十六进制。缺键 / 任一值变化 / 假布尔 / 非严格整数 ⇒ 拒绝复用（fail-closed）。
"""


# ---------------------------------------------------------------------------
# 小工具：严格类型 / 种子规范 / canonical JSON
# ---------------------------------------------------------------------------


def _strict_int(value: Any, name: str) -> int:
    """只接受真正的 ``int``（拒绝 ``bool`` / 数字字符串 / 浮点）。"""
    if type(value) is not int:
        raise ValueError(f"{name} 必须是严格整数：{value!r}（{type(value).__name__}）")
    return value


def _strict_bool(value: Any, name: str) -> bool:
    """只接受真正的 ``bool``（**拒绝** ``"false"`` / ``0`` / ``1`` 的 ``bool()`` 转换）。"""
    if type(value) is not bool:
        raise ValueError(f"{name} 必须是严格布尔：{value!r}（{type(value).__name__}）")
    return value


def _bounded_int(value: Any, name: str, *, low: int, high: int) -> int:
    number = _strict_int(value, name)
    if not low <= number <= high:
        raise ValueError(f"{name} 必须落在 [{low}, {high}]：{number}")
    return number


def _hex64(value: Any, name: str) -> str:
    if not isinstance(value, str) or len(value) != 64:
        raise ValueError(f"{name} 必须是 64 位小写十六进制字符串：{value!r}")
    if any(character not in "0123456789abcdef" for character in value):
        raise ValueError(f"{name} 必须是 64 位小写十六进制字符串：{value!r}")
    return value


def _canonical_json(value: Any) -> str:
    """固定字段序的 canonical JSON（``ensure_ascii=False`` + 紧凑分隔符）。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def vteacher_seed_int(value: Any) -> int:
    """seed 的规范整数：完整整数或 ASCII 十进制字符串同值；其余 fail-closed。

    与旧 ``pilot2_seed_int`` 同口径（整数 / 十进制字符串同值，便于跨 JavaScript 存储），
    但不接受布尔、浮点、符号、空白穿插或非 ASCII 数字：拿不准就拒绝，不猜。
    """
    if type(value) is int:
        if value < 0:
            raise ValueError(f"seed 必须是非负整数：{value!r}")
        return value
    if isinstance(value, str):
        text = value.strip()
        if text and text.isascii() and text.isdigit():
            return int(text)
    raise ValueError(f"seed 必须是完整整数或十进制字符串：{value!r}")


# ---------------------------------------------------------------------------
# 哈希域 / 研究随机流 / 续播派生（spec §4.3 / §3.4）
# ---------------------------------------------------------------------------


def vteacher_hash(domain: str, *fields: object) -> int:
    """新协议选择 / bootstrap 哈希域之一的种子（spec §4.3）。

    ``= stable_seed("vteacher-v1", <域>, <字段…>)``：字段按调用顺序逐个 ``str()``（数字用
    十进制整数、字符串原样），不用进程相关的 ``hash()``、不加盐、不重抽。``domain`` 必须在
    :data:`VTEACHER_HASH_DOMAINS` 里（未知域 fail-closed）。
    """
    name = str(domain)
    if name not in VTEACHER_HASH_DOMAINS:
        raise ValueError(
            f"未知的 vteacher 哈希域 {domain!r}：签收冻结的闭集是 {VTEACHER_HASH_DOMAINS}"
        )
    return stable_seed(VTEACHER_PROTOCOL, name, *fields)


def vteacher_research_seed(purpose: str, slot_no: int, j: int) -> int:
    """短推演的独立研究随机流种子（spec §3.3 / §4.3）。

    ``= stable_seed("vteacher-v1", "research", VTEACHER_RESEARCH_SEED, purpose, slot_no, j)``；
    ``purpose ∈ {"hidden", "ai", "engine"}``，``slot_no ∈ 0…191``，``j ∈ 0…7``。
    **不从原局 seed / seq 派生**：同 ``(purpose, slot_no, j)`` 恒同，动作 / 下标 / 候选顺序 /
    原局随机消耗都不进派生。
    """
    name = str(purpose)
    if name not in VTEACHER_RESEARCH_PURPOSES:
        raise ValueError(
            f"未知的研究随机流用途 {purpose!r}：签收冻结的闭集是 {VTEACHER_RESEARCH_PURPOSES}"
        )
    slot = _bounded_int(slot_no, "slot_no", low=0, high=VTEACHER_SLOT_TOTAL - 1)
    sample = _bounded_int(j, "j", low=0, high=VTEACHER_SHORT_SAMPLES - 1)
    return stable_seed(
        VTEACHER_PROTOCOL, "research", VTEACHER_RESEARCH_SEED, name, slot, sample
    )


def vteacher_review_continuation_seed(seed: int, seq: int, r: int) -> int:
    """终局复核的续播种子（spec §3.4）：新域 ``vteacher_review:<seq>:<r>``。

    ``= RandomSource(seed).substream(f"vteacher_review:{seq}:{r}").randbelow(2**64)``：
    与旧 ``qeval_gold:<seq>:<r>`` 域分开，不能拿旧续播种子冒充新域；``r`` 必须是
    :data:`VTEACHER_REVIEW_CONTINUATIONS` 之一（500…515）。
    """
    from sgs.engine import RandomSource

    deal = vteacher_seed_int(seed)
    sequence = _strict_int(seq, "seq")
    if sequence < 0:
        raise ValueError(f"seq 必须是非负整数：{sequence}")
    sample = _strict_int(r, "r")
    if sample not in VTEACHER_REVIEW_CONTINUATIONS:
        raise ValueError(
            f"复核 r 必须在 {VTEACHER_REVIEW_CONTINUATIONS[0]}…"
            f"{VTEACHER_REVIEW_CONTINUATIONS[-1]}：{sample!r}"
        )
    return RandomSource(deal).substream(f"vteacher_review:{sequence}:{sample}").randbelow(1 << 64)


def vteacher_match_slots(
    seeds_by_role: Mapping[str, Sequence[int | str]],
    *,
    slots_per_role: int = VTEACHER_SLOTS_PER_ROLE,
    total_slots: int = VTEACHER_SLOT_TOTAL,
) -> dict[str, Any]:
    """固定顺序 Kuhn 最大匹配（spec §4.3）：给 192 个配额槽挑候选副。

    真实规则：
    - 槽 ``slot_no`` 的身份**只由槽号**决定：``0…63 landlord``、``64…127 farmer_first``、
      ``128…191 farmer_second``；邻接边只在**该槽身份**的合格副集合内；
    - 槽序 ``slot_no`` 升序；邻接边按 ``(hash(match; slot_no, seed), seed)`` 升序；第一条
      增广路径即采用，不重排 / 不重试 / 不换种子；
    - **递归增广时也必须按被重排的旧槽号推导身份**（不能沿用当前槽的身份）；匹配结束后
      逐槽复核 seed 属于该槽身份，任何跨身份分配都 fail-closed 抛
      :class:`VTeacherDataError`（``match_invalid``）。

    返回 ``matched`` / ``gaps`` / ``edge_counts`` / ``unique_seeds`` /
    ``adjacent_distinct_seeds`` / ``slot_assignments`` / ``hard_constraints`` 等；``seed`` 的
    整数与十进制字符串同值，重复 seed 在单个身份清单里 fail-closed。
    """
    slots_per = _strict_int(slots_per_role, "slots_per_role")
    total = _strict_int(total_slots, "total_slots")
    if slots_per <= 0 or total != slots_per * len(VTEACHER_ROLES):
        raise ValueError(
            f"槽布局非法：slots_per_role={slots_per} total_slots={total}（应为 {len(VTEACHER_ROLES)} 层）"
        )
    if not isinstance(seeds_by_role, Mapping):
        raise ValueError("seeds_by_role 必须是映射")
    unknown_roles = [role for role in seeds_by_role if role not in VTEACHER_ROLES]
    if unknown_roles:
        raise ValueError(f"seeds_by_role 含未知身份：{unknown_roles}")
    seed_sets: dict[str, set[int]] = {}
    for role in VTEACHER_ROLES:
        raw = seeds_by_role.get(role, ())
        if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
            raise ValueError(f"seeds_by_role[{role}] 必须是 seed 序列")
        values = [vteacher_seed_int(value) for value in raw]
        if len(set(values)) != len(values):
            raise ValueError(f"seeds_by_role[{role}] 有重复 seed")
        seed_sets[role] = set(values)

    def role_of(slot_no: int) -> str:
        return VTEACHER_ROLES[slot_no // slots_per]

    def ordered_neighbors(slot_no: int) -> list[int]:
        role = role_of(slot_no)
        return sorted(
            seed_sets[role],
            key=lambda seed: (vteacher_hash("match", slot_no, seed), seed),
        )

    match_seed: dict[int, int] = {}

    def augment(slot_no: int, seen: set[int]) -> bool:
        # 关键：递归进入旧槽时，旧槽的身份由旧 slot_no 推导；不能用当前槽的身份。
        neighbors = ordered_neighbors(slot_no)
        for seed in neighbors:
            if seed in seen:
                continue
            seen.add(seed)
            owner = match_seed.get(seed)
            if owner is None or augment(owner, seen):
                match_seed[seed] = slot_no
                return True
        return False

    gaps: list[int] = []
    for slot_no in range(total):
        if not augment(slot_no, set()):
            gaps.append(slot_no)
    slot_seed = {slot: seed for seed, slot in match_seed.items()}
    invalid_slots: list[dict[str, Any]] = []
    for slot_no in range(total):
        seed = slot_seed.get(slot_no)
        if seed is None:
            continue
        role = role_of(slot_no)
        if seed not in seed_sets[role]:
            invalid_slots.append({"slot_no": slot_no, "role": role, "seed": seed})
    if invalid_slots:
        raise VTeacherDataError(
            "match_invalid",
            f"匹配结果有跨身份分配：{invalid_slots[:8]}",
        )
    role_block_quota = {
        role: sum(1 for slot_no in range(total) if role_of(slot_no) == role)
        for role in VTEACHER_ROLES
    }
    assignments = [
        {"slot_no": slot_no, "role": role_of(slot_no), "seed": slot_seed[slot_no]}
        for slot_no in range(total)
        if slot_no in slot_seed
    ]
    ordered_slots = [slot_seed.get(slot_no) for slot_no in range(total)]
    adjacent_distinct = all(
        ordered_slots[index] is not None
        and ordered_slots[index + 1] is not None
        and ordered_slots[index] != ordered_slots[index + 1]
        for index in range(total - 1)
    )
    return {
        "slots": total,
        "slots_per_role": slots_per,
        "matched": len(match_seed),
        "gaps": gaps,
        "edge_counts": {role: len(seed_sets[role]) for role in VTEACHER_ROLES},
        "unique_seeds": len(match_seed),
        "adjacent_distinct_seeds": adjacent_distinct,
        "slot_assignments": assignments,
        "hard_constraints": {
            "one_seed_per_slot": len(match_seed) == total - len(gaps),
            "adjacent_slots_different_seed": adjacent_distinct,
            "per_slot_role_valid": not invalid_slots,
            "invalid_slots": invalid_slots,
            "role_block_quota": role_block_quota,
        },
        "rule": 'slots 0…63 landlord / 64…127 farmer_first / 128…191 farmer_second；邻接边按 (vteacher_hash("match", slot_no, seed), seed) 升序；固定顺序 Kuhn 第一条增广路径；递归按旧槽身份重排',
    }


# ---------------------------------------------------------------------------
# 异常 / V 边界读法 / 回合收尾观测谓词（spec §3.1–§3.2）
# ---------------------------------------------------------------------------


class VTeacherError(RuntimeError):
    """``vteacher`` 离线接口的基类异常。"""


class VTeacherDataError(VTeacherError):
    """**数据错误**（spec §6.4 ③）：立即停，**不得**用回退或补抽掩盖。

    ``reason`` ∈ :data:`VTEACHER_DATA_ERROR_REASONS`；非法动作、泄漏、配对缺失、
    快照错位、丢失终局标签、分支未完成、缓存冲突都走这一类。
    """

    def __init__(self, reason: str, message: str = "") -> None:
        if reason not in VTEACHER_DATA_ERROR_REASONS:
            raise ValueError(f"未知的数据错误原因 {reason!r}")
        self.reason = reason
        super().__init__(f"{reason}: {message}" if message else reason)


class VTeacherReadoutFailure(VTeacherError):
    """**合法但无法读 V**（回退原因，spec §3.2 / §5.2）：调用方整点保留 A、记原因。

    ``reason`` ∈ :data:`VTEACHER_FALLBACK_REASONS`；不是数据错误，不抛给引擎。
    """

    def __init__(self, reason: str, message: str = "") -> None:
        if reason not in VTEACHER_FALLBACK_REASONS:
            raise ValueError(f"未知的回退原因 {reason!r}")
        self.reason = reason
        super().__init__(f"{reason}: {message}" if message else reason)


class VTeacherHiddenExclusion(VTeacherError):
    """**整询问隐藏安全排除**（spec §3.3）：该询问不进教师 / 不跑短推演，计数但不补抽。

    ``reason`` ∈ :data:`VTEACHER_HIDDEN_EXCLUSION_REASONS`；排除在看任何续播胜负前执行；
    属于「样本不可用」，不是回退、不是数据无效（同一个询问在覆盖报告里计原因）。
    """

    def __init__(self, reason: str, message: str = "") -> None:
        if reason not in VTEACHER_HIDDEN_EXCLUSION_REASONS:
            raise ValueError(f"未知的隐藏安全排除原因 {reason!r}")
        self.reason = reason
        super().__init__(f"{reason}: {message}" if message else reason)


def vteacher_root_reading(view: Any, seat: int) -> dict[str, Any]:
    """从**根决策座位**的合法视角读 V 与根阵营（spec §3.2 / §5.2）。

    - 只接受 ``variant == "doudizhu"`` 的三人 ``PlayerView``；
    - 原阵营：根座位身份 ``ENEMY`` ⇒ 地主（``p_landlord``），``ALLY`` ⇒ 农民（``p_farmer``）；
      **不读** ``p_actor_side`` 代替（``v_readout`` 内部会校验 ``s|actor_landlord`` 一致性）；
    - 失败按合法不可读分类抛 :class:`VTeacherReadoutFailure`（不猜、不当 0）：
      ``not_doudizhu_three_player`` / ``actor_identity_not_side`` / ``v_readout_error``。

    返回 ``{"camp", "side", "v", "p_landlord", "p_farmer", "p_actor_side", "root_seat"}``；
    ``side == "enemy"``（地主）或 ``"ally"``（农民），供终局标签判定使用。
    """
    from ai_eval.vreadout import v_readout
    from sgs.data import Identity
    from sgs.state import PlayerView

    root_seat = _strict_int(seat, "seat")
    if not isinstance(view, PlayerView):
        raise VTeacherReadoutFailure(
            "v_readout_error", f"根视角不是 PlayerView：{type(view).__name__}"
        )
    if root_seat != int(view.seat) or not 0 <= root_seat < len(view.players):
        raise VTeacherReadoutFailure(
            "v_readout_error",
            f"根座位不一致：seat={root_seat} / view.seat={view.seat}",
        )
    if getattr(view, "variant", None) != "doudizhu":
        raise VTeacherReadoutFailure(
            "not_doudizhu_three_player",
            f"根视角 variant={getattr(view, 'variant', None)!r}，不是 doudizhu",
        )
    if len(view.players) != 3:
        raise VTeacherReadoutFailure(
            "not_doudizhu_three_player", f"根视角玩家数={len(view.players)}，不是三人"
        )
    actor = view.players[root_seat]
    if actor.identity not in (Identity.ALLY, Identity.ENEMY):
        raise VTeacherReadoutFailure(
            "actor_identity_not_side",
            f"根座位身份={actor.identity!r}，不是 ally / enemy",
        )
    try:
        reading = v_readout(view)
    except (TypeError, ValueError) as error:
        message = str(error)
        if "斗地主" in message or "玩家" in message:
            reason = "not_doudizhu_three_player"
        elif "ally" in message or "enemy" in message or "身份" in message:
            reason = "actor_identity_not_side"
        else:
            reason = "v_readout_error"
        raise VTeacherReadoutFailure(reason, message) from error
    landlord = actor.identity is Identity.ENEMY
    value = reading.p_landlord if landlord else reading.p_farmer
    if not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise VTeacherReadoutFailure("v_readout_error", f"V 读数越界：{value!r}")
    return {
        "root_seat": root_seat,
        "camp": "landlord" if landlord else "farmer",
        "side": "enemy" if landlord else "ally",
        "v": float(value),
        "p_landlord": reading.p_landlord,
        "p_farmer": reading.p_farmer,
        "p_actor_side": reading.p_actor_side,
    }


def vteacher_idle_problems(engine: Any) -> list[str]:
    """返回「还不能算回合收尾观测点」的结构事实（空列表 = 干净，spec §3.1）。

    逐项只读：终局已判定 / 仍在询问 / 结算栈 / 挂起移动 / 挂起状态事件 / 死亡批次 /
    回合环游标未复位 / 尚未开局。**不含**合法收尾可残留的字段：``_move_operation``、
    ``_queue_face_queries``、``_activation_frame``、``_l0_in_progress``（后者开局后恒真）、
    ``_round_end_pending`` / ``_round_start_pending`` / ``_round_advance_owed``（轮边界待派发
    标志，观测点就在它们派发之前）。字段清单与反例见票 02 调研 `obs.md` §1.2 / §1.5。
    """
    bad: list[str] = []
    if engine.finished:
        bad.append("finished")
    if engine.pending is not None:
        bad.append("pending")
    if getattr(engine, "pending_outcome", None) is not None:
        bad.append("pending_outcome")
    if getattr(engine, "_check_seq", None) is not None:
        bad.append("check_seq")
    if not getattr(engine, "_started", False):
        bad.append("not_started")
    if int(getattr(engine, "_turn_pc", -1)) != 0:
        bad.append(f"turn_pc={getattr(engine, '_turn_pc', None)}")
    turn_data = getattr(engine, "_turn_data", None)
    if turn_data:
        bad.append(f"turn_data={sorted(turn_data)}")
    stack = getattr(engine, "stack", None)
    if stack is not None and getattr(stack, "frames", None):
        bad.append(f"stack={len(stack.frames)}")
    if getattr(engine, "_move_pending", None):
        bad.append(f"move_pending={len(engine._move_pending)}")
    if getattr(engine, "_state_pending", None):
        bad.append(f"state_pending={len(engine._state_pending)}")
    if int(getattr(engine, "_deaths_pending", 0) or 0) != 0:
        bad.append(f"deaths_pending={engine._deaths_pending}")
    if getattr(engine, "_batch_facts", None):
        bad.append(f"batch_facts={len(engine._batch_facts)}")
    if getattr(engine, "_conduction", None) is not None:
        bad.append("conduction")
    if getattr(engine, "_answers", None):
        bad.append(f"answers={len(engine._answers)}")
    if getattr(engine, "_asked_identity", None) is not None:
        bad.append("asked_identity")
    return bad


class VTeacherTurnEndObserver:
    """「首次 ``_turn_pc == 0`` 即决断」的只读观测器（spec §3.1；`obs.md` §1.3）。

    用法：注入动作后 ``engine.run(participants, stop_when=observer)``；随后读
    ``observer.hit`` / ``dirty`` / ``dirty_problems`` / ``limit_kind`` / ``steps``。

    - ``stop_when`` 每次 ``_step`` 后调用一次（调用次数 == ``_step`` 次数）；本对象只读引擎；
    - 第一次出现「``pending is None`` 且 ``not finished`` 且 ``_turn_pc == 0`` 且
      ``turn_seq == root_turn_seq``」时**立即决断**：:func:`vteacher_idle_problems` 空 ⇒
      ``hit=True``；非空（如 ``_move_pending`` 残留）⇒ ``dirty=True`` 并中止，**不**等下一次
      回卷（下一回合若被翻面跳过，``turn_seq`` 不增，会假命中）；
    - 终局（``finished``）返回 False，由 ``run`` 自行退出，调用方按终局处理（不读 V）；
    - ``step_limit`` 按 ``steps > limit`` 中止；``ask_limit`` 在「下一个待答询问将超过上限」
      时于应答前中止（``stop_when`` 返回 True 时 ``pending`` 可能未答，调用方按超限处理）。
    """

    def __init__(
        self,
        engine: Any,
        *,
        root_turn_seq: int,
        step_limit: int | None = None,
        ask_limit: int | None = None,
        ask_count: Any | None = None,
    ) -> None:
        self.engine = engine
        self.root_turn_seq = _strict_int(root_turn_seq, "root_turn_seq")
        if step_limit is not None:
            step_limit = _strict_int(step_limit, "step_limit")
            if step_limit <= 0:
                raise ValueError(f"step_limit 必须为正：{step_limit}")
        if ask_limit is not None:
            ask_limit = _strict_int(ask_limit, "ask_limit")
            if ask_limit < 0:
                raise ValueError(f"ask_limit 不能为负：{ask_limit}")
        self.step_limit = step_limit
        self.ask_limit = ask_limit
        self.ask_count = ask_count if ask_count is not None else (lambda: 0)
        self.steps = 0
        self.hit = False
        self.dirty = False
        self.dirty_problems: list[str] = []
        self.limit_kind: str | None = None
        self.decided = False

    def __call__(self) -> bool:
        engine = self.engine
        self.steps += 1
        if self.step_limit is not None and self.steps > self.step_limit:
            self.limit_kind = "steps"
            return True
        if engine.finished:
            return False
        if engine.pending is not None:
            if self.ask_limit is not None and int(self.ask_count()) >= self.ask_limit:
                self.limit_kind = "asks"
                return True
            return False
        state = engine.state
        if self.decided:
            return False
        if int(state.turn_seq) > self.root_turn_seq:
            # 第一次回卷被脏状态 / 待答询问放过，下一回合已经 TURN_START：fail-closed
            self.decided = True
            self.dirty = True
            self.dirty_problems = ["turn_seq_advanced"]
            return True
        if int(state.turn_seq) == self.root_turn_seq and int(engine._turn_pc) == 0:
            self.decided = True
            problems = vteacher_idle_problems(engine)
            if problems:
                self.dirty = True
                self.dirty_problems = list(problems)
            else:
                self.hit = True
            return True
        return False


def vteacher_at_turn_end(engine: Any, *, root_turn_seq: int) -> bool:
    """只读判定：是否恰好停在「原行动者当前回合收尾」观测点（spec §3.1）。

    判据（**不单凭座位变化或 ``turn_seq``**；全部条件同时成立）：

    1. :func:`vteacher_idle_problems` 为空（未终局、无 pending / 挂起结算 / 待派发事件、
       已开局、回合环游标已复位、死亡批次与陈旧应答等均干净）；
    2. 下一回合尚未开始：``state.turn_seq == root_turn_seq``（``TURN_START`` 会 +1；被跳过的
       回合不发 ``TURN_START``，但观测点在 ``TURN_BEFORE_START`` 之前就停）；
    3. **不**要求 ``_round_end_pending`` / ``_round_start_pending`` 为空：它们正是「下一轮事件
       待派发」的标志，观测点在它们派发之前（spec §3.2 轮边界）。

    **必须「首次 ``_turn_pc == 0`` 即决断」**（见调研 `obs.md` §1.3 / §1.5）：若第一次回卷
    不干净（如 ``_move_pending`` 残留），不得返回 False 等下一次——下一回合若被翻面跳过，
    ``turn_seq`` 不增，之后会假命中；驱动 closure 应记 ``boundary_dirty`` 并中止。
    本函数只回报「此刻是否命中」；latch 与首次决断由调用方 closure 负责。

    纯读、不写引擎；``stop_when`` 回调里直接调用即可。若引擎已 ``finished``，返回 False
    （调用方按终局处理）。
    """
    if vteacher_idle_problems(engine):
        return False
    if int(engine.state.turn_seq) != _strict_int(root_turn_seq, "root_turn_seq"):
        return False
    return True


def vteacher_boundary_flags(
    engine: Any,
    *,
    root_turn_seq: int,
    root_round: int,
    root_turn_extra: bool,
    root_seat: int,
) -> dict[str, Any]:
    """观测点 / 终局点的边界组成标记（只读；供 ``feasibility.json`` 统计；spec §3.2）。

    记录根行动者回合当时 / 之后的额外回合、轮边界、空手、阵亡、阶段等事实；不改引擎。
    ``round_boundary`` = 下一轮事件待派发（``_round_end_pending`` / ``_round_start_pending``）
    或轮次已推进（``state.round != root_round``）——已知局限：观测点在 ``ROUND_END`` /
    ``ROUND_START`` 派发之前，故这类收益不会记到 V 上。
    """
    state = engine.state
    phase = getattr(state, "phase", None)
    phase_text = getattr(phase, "value", phase)
    if not isinstance(phase_text, str) or not phase_text:
        phase_text = None if phase is None else str(phase)
    if isinstance(phase, bool):
        phase_text = None
    round_boundary = bool(
        getattr(engine, "_round_end_pending", None) is not None
        or getattr(engine, "_round_start_pending", False)
        or int(state.round) != _strict_int(root_round, "root_round")
    )
    # 根行动者可能已在回合内阵亡；用「原行动者」而不是「下一回合角色」读存活 / 手牌。
    actor_seat = _strict_int(root_seat, "root_seat")
    if not 0 <= actor_seat < len(state.players):
        raise ValueError(f"root_seat 越界：{actor_seat}")
    root_player = state.player(actor_seat)
    root_alive = bool(root_player.alive)
    root_hand_count = len(root_player.hand)
    alive_seats = [int(player.seat) for player in state.players if player.alive]
    return {
        "root_turn_seq": int(root_turn_seq),
        "root_round": int(root_round),
        "root_turn_extra": bool(root_turn_extra),
        "next_turn_extra": bool(state.turn_extra),
        "extra_turns_pending": len(state.extra_turns),
        "round": int(state.round),
        "round_boundary": round_boundary,
        "round_advanced": int(state.round) != int(root_round),
        "phase": phase_text,
        "turn_seat": state.turn_seat,
        "alive_seats": alive_seats,
        "root_actor_alive": root_alive,
        "root_hand_count": root_hand_count,
        "empty_hand": None if root_hand_count is None else root_hand_count == 0,
    }


def vteacher_terminal_outcome(
    outcome: Any,
    *,
    root_side: str,
    seats_by_side: Mapping[str, Sequence[int]] | None = None,
) -> dict[str, Any]:
    """终局标签 → 原阵营胜负（spec §3.2 / §5.2）。

    - ``outcome is None`` / ``result`` 缺失 / ``result == "winner"`` 但 ``side`` / ``winners``
      不合法 ⇒ :class:`VTeacherDataError`（``missing_terminal_label``；**丢失终局标签不是
      负局**，不能当 0）；
    - ``result == "draw"``（含 ``round_limit`` / 双牌堆空 / 无胜方）⇒ 返回回退 ``legal_draw``
      （C 与 C0 都保留 A；**不记 0**）；
    - ``result == "winner"`` 且 ``side ∈ {"ally", "enemy"}`` ⇒ 按根阵营换算 1 / 0；
      ``seats_by_side`` 给出时核对 ``winners`` 恰为该侧全座（漏座 / 错座 / 空 ⇒ 数据错误）。
    """
    if outcome is None:
        raise VTeacherDataError("missing_terminal_label", "pending_outcome 为空")
    result = getattr(outcome, "result", None)
    if result == "draw":
        return {
            "kind": "fallback",
            "reason": "legal_draw",
            "u": None,
            "outcome": "draw",
            "draw_reason": getattr(outcome, "reason", None),
        }
    if result != "winner":
        raise VTeacherDataError(
            "missing_terminal_label", f"未知的终局 result：{result!r}"
        )
    side = getattr(outcome, "side", None)
    if side not in ("ally", "enemy"):
        raise VTeacherDataError(
            "missing_terminal_label", f"终局 side 不是 ally / enemy：{side!r}"
        )
    winners_raw = getattr(outcome, "winners", None)
    if winners_raw is None:
        raise VTeacherDataError("missing_terminal_label", "终局 winners 缺失")
    try:
        winners = tuple(int(seat) for seat in winners_raw)
    except (TypeError, ValueError) as error:
        raise VTeacherDataError(
            "missing_terminal_label", f"终局 winners 不可解析：{winners_raw!r}"
        ) from error
    if not winners:
        raise VTeacherDataError("missing_terminal_label", "终局 winners 为空")
    if seats_by_side is not None:
        expected = tuple(sorted(int(seat) for seat in seats_by_side.get(side, ())))
        if not expected or tuple(sorted(winners)) != expected:
            raise VTeacherDataError(
                "missing_terminal_label",
                f"终局 winners={winners} 与 side={side} 的全座 {expected} 不一致",
            )
    if root_side not in ("ally", "enemy"):
        raise VTeacherReadoutFailure(
            "actor_identity_not_side", f"根阵营不是 ally / enemy：{root_side!r}"
        )
    won = side == root_side
    return {
        "kind": "terminal",
        "reason": None,
        "u": 1.0 if won else 0.0,
        "outcome": "winner",
        "winner_side": side,
        "winners": winners,
        "won": won,
    }


# ---------------------------------------------------------------------------
# 隐藏可能局面：根视角 → 已知 / 未知 / 隐藏槽 → 研究采样 → 写回（spec §3.3）
# ---------------------------------------------------------------------------


def _jsonable(value: Any) -> Any:
    """把 pydantic 模型 / 元组 / 枚举递归转成可哈希比较的 JSON 形态。"""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(item) for item in value]
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        return _jsonable(dump(mode="json"))
    return str(value)


def vteacher_view_snapshot(view: Any) -> dict[str, Any]:
    """``PlayerView`` 的**全字段**快照（含 ``exclude=True`` 字段；用于采样前后回证）。

    ``model_dump()`` 会漏掉 ``exclude=True`` 的可见字段（``variant`` / ``deck_top`` /
    ``hero_zone_cards`` / ``borrowed_hand`` / ``processing_concealed`` / ``public_*`` 等），
    故按 ``type(view).model_fields`` 逐字段取属性补齐；嵌套模型递归 JSON 化。纯读。
    """
    from sgs.state import PlayerView

    if not isinstance(view, PlayerView):
        raise TypeError(f"vteacher_view_snapshot 只接受 PlayerView：{type(view).__name__}")
    snapshot = _jsonable(view.model_dump(mode="json"))
    for name in PlayerView.model_fields:
        if name not in snapshot:
            snapshot[name] = _jsonable(getattr(view, name))
    return snapshot


def vteacher_known_card_ids(view: Any) -> tuple[int, ...]:
    """根节点合法视角能确定的**已知牌 id**（升序、去重；重复 ⇒ ``view_inconsistent``）。

    已知牌 = 根视角里牌面与位置都能确定的牌：本人手牌、各座位装备 / 判定、弃牌堆、
    处理区（``processing_concealed`` 非空时由 :func:`vteacher_hidden_plan` 先排除）、
    可见武将区牌、根可见的牌堆顶前缀、根可借用的手牌（``borrowed_hand`` 非空同样先排除）。
    **不读**对手手牌牌面、牌堆后缀、隐藏武将区牌面。
    """
    from sgs.state import PlayerView

    if not isinstance(view, PlayerView):
        raise VTeacherHiddenExclusion("view_inconsistent", "根视角不是 PlayerView")
    collected: list[int] = []

    def add_refs(refs: Any, label: str) -> None:
        for ref in refs:
            card_id = getattr(ref, "card_id", None)
            if type(card_id) is not int:
                raise VTeacherHiddenExclusion(
                    "view_inconsistent", f"{label} 里出现非实体牌引用：{ref!r}"
                )
            collected.append(card_id)

    add_refs(view.self_hand, "self_hand")
    for player in view.players:
        add_refs(player.equip, f"players[{player.seat}].equip")
        add_refs(player.judge, f"players[{player.seat}].judge")
    add_refs(view.discard, "discard")
    add_refs(view.processing, "processing")
    add_refs(view.hero_zone_cards, "hero_zone_cards")
    add_refs(view.deck_top, "deck_top")
    add_refs(view.borrowed_hand, "borrowed_hand")
    if len(set(collected)) != len(collected):
        duplicates = sorted({card for card in collected if collected.count(card) > 1})
        raise VTeacherHiddenExclusion(
            "view_inconsistent", f"根视角里同一张已知牌出现在多个位置：{duplicates}"
        )
    return tuple(sorted(collected))


def vteacher_hidden_plan(
    view: Any, *, pack_card_count: int, extra_deck_top: Sequence[int] = ()
) -> dict[str, Any]:
    """从根视角构造「已知 / 未知 / 隐藏槽」计划；不可安全采样的询问抛排除异常（spec §3.3）。

    - **只读根视角**与公开牌包张数；**不读**真实隐藏牌面、真实牌堆后缀、未公开 tag；
    - ``extra_deck_top`` 是**根视角未暴露、但公开顶牌事实**（【舌剑】公开顶）要保住的牌堆顶
      前缀（`hidden.md` §5.2 方案 A）：它们计入已知牌、保持在牌堆顶，不参与采样；根视角快照
      仍不变（``project`` 不暴露它们）；
    - 排除：``processing_concealed`` 非空、``borrowed_hand`` 非空、他人隐藏武将区
      （``hero_zone_count > 可见武将区牌数``）、已知牌重复 / 根手牌数与 ``self_hand`` 不符、
      牌堆顶大于牌堆数、账本对不上（隐藏槽数 ≠ 牌包张数 − 已知牌数）；
    - 隐藏槽 = 对手手牌（按 ``hand_count``，座位升序、槽内按手牌位序）→ 牌堆后缀（按
      ``deck_top`` 之后的位置升序）。**槽位标签只由公开张数 / 位置决定**，与真实隐藏牌面无关；
    - 未知多重集 = ``0…pack_card_count−1`` 减去已知牌 id（**补集构造，不在真实隐藏牌之间
      洗牌**）；
    - 返回：``unknown``（升序 id）、``slots``（有序槽描述）、``known``、``pack_card_count``、
      ``root_seat``、``deck_top_count``、``unknown_count``、``slot_count``。
    """
    from sgs.state import PlayerView

    if not isinstance(view, PlayerView):
        raise VTeacherHiddenExclusion("view_inconsistent", "根视角不是 PlayerView")
    pack_count = _strict_int(pack_card_count, "pack_card_count")
    if pack_count <= 0:
        raise VTeacherHiddenExclusion(
            "deck_ledger_not_reconstructible", f"牌包张数非法：{pack_count}"
        )
    root_seat = _strict_int(view.seat, "view.seat")
    if len(view.players) != 3 or not 0 <= root_seat < 3:
        raise VTeacherHiddenExclusion(
            "view_inconsistent", f"根视角不是 3 人座次：seat={root_seat} players={len(view.players)}"
        )
    if view.processing_concealed:
        raise VTeacherHiddenExclusion(
            "processing_concealed",
            f"根询问 processing_concealed 非空：{tuple(view.processing_concealed)}",
        )
    if view.borrowed_hand:
        raise VTeacherHiddenExclusion(
            "borrowed_hand", f"根询问 borrowed_hand 非空：{len(view.borrowed_hand)} 张"
        )
    if int(view.players[root_seat].hand_count) != len(view.self_hand):
        raise VTeacherHiddenExclusion(
            "view_inconsistent",
            f"根座位 hand_count={view.players[root_seat].hand_count} ≠ self_hand={len(view.self_hand)}",
        )
    hero_total = sum(int(player.hero_zone_count) for player in view.players)
    hero_visible = len(view.hero_zone_cards)
    if hero_visible > hero_total:
        raise VTeacherHiddenExclusion(
            "view_inconsistent",
            f"可见武将区牌 {hero_visible} > 公开张数合计 {hero_total}",
        )
    if hero_visible < hero_total:
        raise VTeacherHiddenExclusion(
            "hidden_hero_zone",
            f"存在隐藏武将区牌：可见 {hero_visible} / 合计 {hero_total}",
        )
    known = list(vteacher_known_card_ids(view))
    extra: list[int] = []
    for item in extra_deck_top:
        card_id = _strict_int(item, "extra_deck_top[]")
        if card_id < 0 or card_id >= pack_count:
            raise VTeacherHiddenExclusion(
                "deck_ledger_not_reconstructible",
                f"公开顶牌 id 越界：{card_id}",
            )
        extra.append(card_id)
    if len(set(extra)) != len(extra):
        raise VTeacherHiddenExclusion("view_inconsistent", f"公开顶牌有重复：{extra}")
    if set(extra) & set(known):
        raise VTeacherHiddenExclusion(
            "view_inconsistent",
            f"公开顶牌与根视角已知牌重复：{sorted(set(extra) & set(known))}",
        )
    known = sorted(known + extra)
    if any(card < 0 or card >= pack_count for card in known):
        raise VTeacherHiddenExclusion(
            "deck_ledger_not_reconstructible",
            f"已知牌 id 超出牌包范围 [0, {pack_count})：{known[:8]}…",
        )
    deck_top_count = len(view.deck_top) + len(extra)
    deck_count = int(view.deck_count)
    if deck_count < deck_top_count:
        raise VTeacherHiddenExclusion(
            "view_inconsistent", f"牌堆顶 {deck_top_count} 张 > deck_count {deck_count}"
        )
    slots: list[dict[str, Any]] = []
    for seat in range(3):
        if seat == root_seat:
            continue
        count = int(view.players[seat].hand_count)
        if count < 0:
            raise VTeacherHiddenExclusion("view_inconsistent", f"座位 {seat} hand_count<0：{count}")
        for index in range(count):
            slots.append({"zone": "hand", "seat": seat, "index": index})
    for position in range(deck_top_count, deck_count):
        slots.append({"zone": "deck", "position": position})
    known_set = set(known)
    unknown = [card for card in range(pack_count) if card not in known_set]
    if len(slots) != len(unknown):
        raise VTeacherHiddenExclusion(
            "deck_ledger_not_reconstructible",
            f"隐藏槽 {len(slots)} ≠ 牌包补集 {len(unknown)}（创建 / 移除牌 / 账本不可重建）",
        )
    return {
        "root_seat": root_seat,
        "pack_card_count": pack_count,
        "deck_top_count": deck_top_count,
        "deck_count": deck_count,
        "known": list(known),
        "extra_deck_top": extra,
        "unknown": unknown,
        "slots": slots,
        "known_count": len(known),
        "unknown_count": len(unknown),
        "slot_count": len(slots),
    }


def vteacher_sample_hidden(
    plan: Mapping[str, Any], *, slot_no: int, j: int
) -> tuple[int, ...]:
    """按 ``(slot_no, j)`` 的研究随机流把未知牌**均匀分配**到隐藏槽（spec §3.3 / §4.3）。

    ``unknown`` 升序副本用 ``RandomSource(research_seed("hidden", slot_no, j))`` 做
    Fisher–Yates，再按 ``plan["slots"]`` 固定次序落位；**不读**真实隐藏牌面 / 牌堆顺序 /
    原局 seed / 动作 / 候选顺序。同 ``(slot_no, j)`` 恒同；动作改变不改变采样结果。
    """
    if not isinstance(plan, Mapping):
        raise ValueError("plan 必须是映射")
    seed = vteacher_research_seed("hidden", slot_no, j)
    unknown = list(plan.get("unknown", ()))
    if any(type(card) is not int for card in unknown):
        raise ValueError(f"plan.unknown 必须是整数 id 序列：{unknown[:8]!r}")
    if len(unknown) != len(plan.get("slots", ())):
        raise ValueError(
            f"隐藏槽与未知牌数不一致：slots={len(plan.get('slots', ()))} unknown={len(unknown)}"
        )
    from sgs.engine import RandomSource

    shuffled = sorted(unknown)
    RandomSource(seed).shuffle(shuffled)
    return tuple(shuffled)


def vteacher_state_layout_problem(
    engine: Any, view: Any, *, pack_card_count: int
) -> str | None:
    """校验「实际引擎状态 ↔ 根视角 ↔ 牌包账本」一致（spec §3.3 第 7 条；``None`` = 通过）。

    返回 :data:`VTEACHER_HIDDEN_EXCLUSION_REASONS` 里的原因代码（不猜、不静默继续）：
    - ``deck_ledger_not_reconstructible``：``state.cards`` 数与牌包不符、实体牌不在区域内 /
      重复 / 越界、``virtual_judge`` 引用不在判定区；
    - ``view_state_mismatch``：根手牌 / 弃牌 / 处理区 / 装备 / 判定 / 牌堆顶前缀 / 张数与视角
      不一致，或已知牌位置不对；
    - ``view_inconsistent``：视角自身字段矛盾。
    """
    from sgs.state import PlayerView

    if not isinstance(view, PlayerView):
        return "view_inconsistent"
    state = engine.state
    pack_count = _strict_int(pack_card_count, "pack_card_count")
    if len(state.cards) != pack_count:
        return "deck_ledger_not_reconstructible"
    if getattr(state, "chouli_injected", False):
        # 【愁醴】创建 4 张牌：牌包账本不能从公开信息重建（spec §3.3）
        return "deck_ledger_not_reconstructible"
    if pack_count == len(_doudizhu_pack().deck.cards):
        from sgs.engine.game import instantiate_cards

        if tuple(state.cards) != instantiate_cards(_doudizhu_pack()):
            return "deck_ledger_not_reconstructible"
    if len(state.players) != 3:
        return "view_state_mismatch"
    # 1) 全部实体牌在所有区域里恰好各出现一次
    zone_cards: list[int] = []
    zone_cards.extend(state.deck)
    zone_cards.extend(state.discard)
    zone_cards.extend(state.processing)
    for player in state.players:
        zone_cards.extend(player.hand)
        zone_cards.extend(player.equip)
        zone_cards.extend(player.judge)
        for zone in player.hero_cards.values():
            zone_cards.extend(zone.cards)
    if len(zone_cards) != len(set(zone_cards)):
        return "deck_ledger_not_reconstructible"
    if sorted(zone_cards) != list(range(pack_count)):
        return "deck_ledger_not_reconstructible"
    judge_ids = {card_id for player in state.players for card_id in player.judge}
    if not set(state.virtual_judge).issubset(judge_ids):
        return "view_state_mismatch"
    if any(card_id not in range(pack_count) for card_id in state.card_tags):
        return "deck_ledger_not_reconstructible"
    # 2) 可见面逐项对照
    root_seat = int(view.seat)
    if not 0 <= root_seat < 3:
        return "view_inconsistent"
    def ids(refs: Any) -> list[int]:
        return [int(ref.card_id) for ref in refs]

    if ids(view.self_hand) != list(state.players[root_seat].hand):
        return "view_state_mismatch"
    if ids(view.discard) != list(state.discard):
        return "view_state_mismatch"
    if ids(view.processing) != list(state.processing):
        return "view_state_mismatch"
    if len(state.deck) != int(view.deck_count):
        return "view_state_mismatch"
    top = ids(view.deck_top)
    if list(state.deck[: len(top)]) != top:
        return "view_state_mismatch"
    for player in view.players:
        actual = state.players[int(player.seat)]
        if int(player.hand_count) != len(actual.hand):
            return "view_state_mismatch"
        if ids(player.equip) != list(actual.equip):
            return "view_state_mismatch"
        if ids(player.judge) != list(actual.judge):
            return "view_state_mismatch"
        if int(player.hero_zone_count) != sum(
            len(zone.cards) for zone in actual.hero_cards.values()
        ):
            return "view_state_mismatch"
    hero_total = sum(int(player.hero_zone_count) for player in view.players)
    if len(view.hero_zone_cards) == hero_total:
        all_hero_ids = {
            card_id for player in state.players for zone in player.hero_cards.values() for card_id in zone.cards
        }
        if set(ids(view.hero_zone_cards)) != all_hero_ids:
            return "view_state_mismatch"
    return None


def vteacher_apply_hidden(
    engine: Any,
    plan: Mapping[str, Any],
    sampled: Sequence[int],
    *,
    view: Any | None = None,
) -> dict[str, Any]:
    """把采样结果写回重放出来的引擎状态（只动对手手牌与牌堆后缀；已知牌原位）。

    - ``sampled`` 必须是 ``plan["unknown"]`` 的一个排列、长度等于隐藏槽数；否则 ``ValueError``；
    - 只改 ``state.players[seat].hand[index]`` 与 ``state.deck[position]``；不碰已知牌、不碰
      其它区域 / 非牌区字段（非牌区引用由审计单独负责）；
    - 给了 ``view`` 时先做 :func:`vteacher_state_layout_problem` 并写后再回证一次；
      布局不符抛 :class:`VTeacherHiddenExclusion`（整个询问排除，不静默继续）。
    - 返回写回的槽数 / 采样摘要（供 ``feasibility.json`` 审计）。
    """
    if not isinstance(plan, Mapping):
        raise ValueError("plan 必须是映射")
    slots = plan.get("slots")
    unknown = plan.get("unknown")
    if not isinstance(slots, Sequence) or isinstance(slots, (str, bytes)):
        raise ValueError("plan.slots 必须是序列")
    if not isinstance(unknown, Sequence) or isinstance(unknown, (str, bytes)):
        raise ValueError("plan.unknown 必须是序列")
    values = [_strict_int(value, "sampled[]") for value in sampled]
    if len(values) != len(slots):
        raise ValueError(f"采样长度 {len(values)} ≠ 隐藏槽数 {len(slots)}")
    if sorted(values) != sorted(int(card) for card in unknown):
        raise ValueError("采样结果不是 plan.unknown 的排列（已知牌不许交换）")
    if view is not None:
        problem = vteacher_state_layout_problem(
            engine, view, pack_card_count=int(plan["pack_card_count"])
        )
        if problem is not None:
            raise VTeacherHiddenExclusion(problem, "写回前状态 / 视角 / 账本校验不通过")
    state = engine.state
    for index, (slot, card_id) in enumerate(zip(slots, values, strict=True)):
        zone = slot.get("zone")
        if zone == "hand":
            seat = _strict_int(slot.get("seat"), f"slots[{index}].seat")
            position = _strict_int(slot.get("index"), f"slots[{index}].index")
            if not 0 <= seat < len(state.players):
                raise ValueError(f"隐藏槽座位越界：{seat}")
            hand = state.players[seat].hand
            if not 0 <= position < len(hand):
                raise ValueError(f"隐藏槽手牌位越界：seat={seat} index={position}")
            hand[position] = card_id
        elif zone == "deck":
            position = _strict_int(slot.get("position"), f"slots[{index}].position")
            if not 0 <= position < len(state.deck):
                raise ValueError(f"隐藏槽牌堆位越界：position={position}")
            state.deck[position] = card_id
        else:
            raise ValueError(f"未知隐藏槽类型：{zone!r}")
    if view is not None:
        problem = vteacher_state_layout_problem(
            engine, view, pack_card_count=int(plan["pack_card_count"])
        )
        if problem is not None:
            raise VTeacherHiddenExclusion(problem, "写回后状态 / 视角 / 账本回证不通过")
    digest = hashlib.sha256(
        json.dumps(list(values), separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {"applied": len(values), "sampled_sha256": digest}


# ---------------------------------------------------------------------------
# 选择规则 C / C0（spec §5.3）
# ---------------------------------------------------------------------------


def vteacher_choose(deltas: Sequence[float]) -> dict[str, Any]:
    """8 个配对差 ``d[j] = U(B,j) − U(A,j)`` → 选择规则（spec §5.3）。

    ``m1 = mean(d[0..3])``、``m2 = mean(d[4..7])``；**两半均值都各自严格 > 1e-9**（δ=0 固定）
    ⇒ ``choice="B"``，否则 ``"A"``（含平局 / 浮点精度内 / 回退）。只返回选择与两半均值，
    不是统计显著检验；「两半方向一致」是策略过滤器（spec §7.5）。
    """
    if isinstance(deltas, (str, bytes)) or not isinstance(deltas, Sequence):
        raise TypeError(f"deltas 必须是长度 8 的序列：{type(deltas).__name__}")
    if len(deltas) != VTEACHER_SHORT_SAMPLES:
        raise ValueError(
            f"deltas 长度必须是 {VTEACHER_SHORT_SAMPLES}（j=0…7）：得到 {len(deltas)}"
        )
    numbers: list[float] = []
    for index, value in enumerate(deltas):
        if isinstance(value, bool) or not isinstance(value, (int, float, Fraction)):
            raise ValueError(f"d[{index}] 必须是数字：{value!r}")
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"d[{index}] 必须是有限数：{value!r}")
        numbers.append(number)
    m1 = math.fsum(numbers[:4]) / 4.0
    m2 = math.fsum(numbers[4:]) / 4.0
    half_agree = m1 > VTEACHER_CHOICE_DELTA and m2 > VTEACHER_CHOICE_DELTA
    return {
        "choice": "B" if half_agree else "A",
        "m1": m1,
        "m2": m2,
        "half_agree": half_agree,
    }


def vteacher_selection(
    deltas: Sequence[float],
    deltas0: Sequence[float],
    *,
    force_a_reason: str | None = None,
) -> dict[str, Any]:
    """同一点上 C 与 C0 的选择（spec §5.2–§5.3）。

    - ``deltas`` 用边界 U；``deltas0`` 用 ``U0``（终局同 U；未终局统一取根局面 V）；
    - ``force_a_reason`` 非空（票 03 的 ``root_actor_dead`` 等）⇒ **C 与 C0 都强制保留 A**，
      但两半均值仍照算、原选择写在 ``raw_choice`` 里（便于审计），不假装它是策略性保留 A；
    ``forced_a`` 表示本次是回退强制，不是正常策略选择。
    """
    if force_a_reason is not None and not isinstance(force_a_reason, str):
        raise ValueError(f"force_a_reason 必须是字符串或 None：{force_a_reason!r}")
    c_raw = vteacher_choose(deltas)
    c0_raw = vteacher_choose(deltas0)
    forced = force_a_reason is not None and force_a_reason != ""
    c = {
        **c_raw,
        "raw_choice": c_raw["choice"],
        "choice": "A" if forced else c_raw["choice"],
        "forced_a": forced,
        "forced_reason": force_a_reason if forced else None,
    }
    c0 = {
        **c0_raw,
        "raw_choice": c0_raw["choice"],
        "choice": "A" if forced else c0_raw["choice"],
        "forced_a": forced,
        "forced_reason": force_a_reason if forced else None,
    }
    return {"C": c, "C0": c0}


# ---------------------------------------------------------------------------
# 回退汇总 / 判词（spec §6.4）
# ---------------------------------------------------------------------------


def _fallback_point_reasons(point: Mapping[str, Any]) -> tuple[str, ...]:
    """一个点的回退原因（去重、保持闭集顺序；未知原因 fail-closed）。"""
    if "fallback_reasons" in point:
        raw = point["fallback_reasons"]
        if raw is None:
            values: list[Any] = []
        elif isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
            raise ValueError(f"fallback_reasons 必须是序列：{raw!r}")
        else:
            values = list(raw)
    elif "fallback_reason" in point:
        raw = point["fallback_reason"]
        values = [] if raw is None else [raw]
    else:
        raise ValueError("点缺 fallback_reasons / fallback_reason（缺判据 fail-closed）")
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str) or value not in VTEACHER_FALLBACK_REASONS:
            raise ValueError(
                f"未知回退原因 {value!r}：闭集是 {VTEACHER_FALLBACK_REASONS}（只增不减、须签收）"
            )
        seen.add(value)
    return tuple(reason for reason in VTEACHER_FALLBACK_REASONS if reason in seen)


def vteacher_fallback_summary(points: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """按**点**去重的回退汇总与 ``readout_infeasible`` 判据（spec §6.4）。

    - 同一点多个原因各自最多计 1 回；**总回退只计 1 点**；
    - ``root_actor_dead`` 计入回退（C 与 C0 都保留 A 的保守口径）；
    - 正常策略性保留 A 不传回退原因 ⇒ 不计；
    - 总回退点 **≥ 39** 或任一原因 **≥ 20** ⇒ ``infeasible=True``（下界正也必须停）。
    """
    if isinstance(points, (str, bytes)) or not isinstance(points, Sequence):
        raise ValueError(f"points 必须是序列：{type(points).__name__}")
    seen_slots: set[int] = set()
    seen_deals: set[int] = set()
    per_reason: dict[str, int] = {reason: 0 for reason in VTEACHER_FALLBACK_REASONS}
    total = 0
    for index, point in enumerate(points):
        if not isinstance(point, Mapping):
            raise ValueError(f"第 {index} 点不是对象")
        if "slot_no" in point:
            slot = _strict_int(point["slot_no"], f"points[{index}].slot_no")
            if slot in seen_slots:
                raise ValueError(f"重复 slot_no={slot}：拒绝静默覆盖")
            seen_slots.add(slot)
        if "seed" in point:
            deal = vteacher_seed_int(point["seed"])
            if deal in seen_deals:
                raise ValueError(f"重复 seed={deal}（每副 ≤ 1 点；重复 fail-closed）")
            seen_deals.add(deal)
        reasons = _fallback_point_reasons(point)
        if reasons:
            total += 1
            for reason in reasons:
                per_reason[reason] += 1
    reasons_triggered = [
        reason
        for reason in VTEACHER_FALLBACK_REASONS
        if per_reason[reason] >= VTEACHER_FALLBACK_REASON_LIMIT
    ]
    total_triggered = total >= VTEACHER_FALLBACK_TOTAL_LIMIT
    infeasible = total_triggered or bool(reasons_triggered)
    return {
        "points": len(points),
        "total_fallback": total,
        "per_reason": per_reason,
        "total_limit": VTEACHER_FALLBACK_TOTAL_LIMIT,
        "reason_limit": VTEACHER_FALLBACK_REASON_LIMIT,
        "total_triggered": total_triggered,
        "reasons_triggered": reasons_triggered,
        "infeasible": infeasible,
    }


def _numeric_lower(value: Any, name: str = "lower") -> Fraction:
    """下界判词参数：有限数字（含 Fraction）；不接受 bool / NaN / inf。"""
    if isinstance(value, bool):
        raise ValueError(f"{name} 不能是布尔：{value!r}")
    if isinstance(value, Fraction):
        return value
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"{name} 必须是有限数：{value!r}")
        return Fraction(value)
    raise ValueError(f"{name} 必须是数字：{value!r}")


def vteacher_gate(
    *,
    data_valid: bool,
    quota_complete: bool,
    readout_infeasible: bool,
    lower: int | float | Fraction,
    budget_ok: bool = True,
) -> dict[str, Any]:
    """判词公式（spec §6.4）：``pass = data_valid ∧ quota_complete ∧ !readout_infeasible ∧ effect_positive``。

    - ``effect_positive = lower > 0``（下界 **= 0 也停**；精确比较，浮点下界只作声明值）；
    - **预算超限不产生通过判词**（``budget_ok=False`` ⇒ ``verdict="budget_exceeded"``、``pass=False``）；
    - 下界正但回退过多（``readout_infeasible=True``）必须停；
    - ``data_valid`` / ``quota_complete`` / ``readout_infeasible`` / ``budget_ok`` 必须是严格布尔
      （缺判据由 Python 缺关键字参数直接失败，不默认放行）。
    """
    valid = _strict_bool(data_valid, "data_valid")
    quota = _strict_bool(quota_complete, "quota_complete")
    infeasible = _strict_bool(readout_infeasible, "readout_infeasible")
    budget = _strict_bool(budget_ok, "budget_ok")
    bound = _numeric_lower(lower)
    effect_positive = bound > 0
    if not budget:
        verdict = "budget_exceeded"
    elif not valid:
        verdict = "data_invalid"
    elif not quota:
        verdict = "quota_incomplete"
    elif infeasible:
        verdict = "readout_infeasible"
    elif not effect_positive:
        verdict = "evidence_insufficient"
    else:
        verdict = "pass"
    return {
        "data_valid": valid,
        "quota_complete": quota,
        "readout_infeasible": infeasible,
        "budget_ok": budget,
        "lower": bound,
        "effect_positive": effect_positive,
        "pass": verdict == "pass",
        "verdict": verdict,
    }


# ---------------------------------------------------------------------------
# 点贡献 / 主指标（spec §6.2）
# ---------------------------------------------------------------------------


def _point_choice_flag(point: Mapping[str, Any], flag_key: str, choice_key: str) -> int:
    """取 ``z`` / ``z0``：优先严格 0/1 或布尔，其次 ``C`` / ``C0`` 的 ``"A"`` / ``"B"``。"""
    if flag_key in point:
        value = point[flag_key]
        if type(value) is bool:
            return int(value)
        if type(value) is int and value in (0, 1):
            return value
        raise ValueError(f"{flag_key} 必须是布尔或严格 0/1：{value!r}")
    if choice_key in point:
        choice = point[choice_key]
        if choice not in ("A", "B"):
            raise ValueError(f"{choice_key} 必须是 'A' 或 'B'：{choice!r}")
        return 1 if choice == "B" else 0
    raise ValueError(f"点缺 {flag_key} / {choice_key}（缺判据 fail-closed）")


def vteacher_point_contributions(point: Mapping[str, Any]) -> dict[str, int]:
    """一个点的四个指标贡献（spec §6.2；``D_i`` = 16 对里 B 独赢数 − A 独赢数）。

    - ``C-A   = z_i · D_i``
    - ``C-B   = (z_i − 1) · D_i``
    - ``C-C0  = (z_i − z0_i) · D_i``
    - ``B-A   = D_i``
    - ``C0-A  = z0_i · D_i``（补报）

    ``D_i`` 必须是严格整数且落在 ``[-16, 16]``；``z_i`` / ``z0_i`` 只接受布尔或严格 0/1；
    缺判据 / 假布尔 / 非严格整数一律 fail-closed。
    """
    if not isinstance(point, Mapping):
        raise ValueError(f"点必须是对象：{type(point).__name__}")
    pair_count = len(VTEACHER_REVIEW_CONTINUATIONS)
    if "D" not in point:
        raise ValueError("点缺 D（缺判据 fail-closed）")
    difference = _strict_int(point["D"], "D")
    if not -pair_count <= difference <= pair_count:
        raise ValueError(f"D 必须落在 [-{pair_count}, {pair_count}]：{difference}")
    z = _point_choice_flag(point, "z", "C")
    z0 = _point_choice_flag(point, "z0", "C0")
    return {
        "C-A": z * difference,
        "C-B": (z - 1) * difference,
        "C-C0": (z - z0) * difference,
        "B-A": difference,
        "C0-A": z0 * difference,
    }


def _normalized_points(points: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """校验并规范化点列表（role / seed / D / z / z0 / 唯一性 / slot_no）。"""
    if isinstance(points, (str, bytes)) or not isinstance(points, Sequence):
        raise ValueError(f"points 必须是序列：{type(points).__name__}")
    rows: list[dict[str, Any]] = []
    seen_seeds: set[int] = set()
    seen_slots: set[int] = set()
    for index, point in enumerate(points):
        if not isinstance(point, Mapping):
            raise ValueError(f"points[{index}] 不是对象")
        role = point.get("role")
        if not isinstance(role, str) or role not in VTEACHER_ROLES:
            raise ValueError(f"points[{index}].role 非法：{role!r}")
        if "seed" not in point:
            raise ValueError(f"points[{index}] 缺 seed")
        deal = vteacher_seed_int(point["seed"])
        if deal in seen_seeds:
            raise ValueError(f"重复 seed={deal}（每副 ≤ 1 点；重复 fail-closed）")
        seen_seeds.add(deal)
        slot: int | None = None
        if "slot_no" in point:
            slot = _strict_int(point["slot_no"], f"points[{index}].slot_no")
            if slot in seen_slots:
                raise ValueError(f"重复 slot_no={slot}（重复 fail-closed）")
            seen_slots.add(slot)
        contributions = vteacher_point_contributions(point)
        rows.append(
            {
                "slot_no": slot,
                "role": role,
                "seed": deal,
                "contributions": contributions,
                "z": _point_choice_flag(point, "z", "C"),
                "z0": _point_choice_flag(point, "z0", "C0"),
                "D": _strict_int(point["D"], "D"),
            }
        )
    return rows


def vteacher_metrics(
    points: Sequence[Mapping[str, Any]],
    *,
    denominator_slots: Sequence[int] | None = None,
) -> dict[str, Any]:
    """主指标与补报（spec §6.2）：``C−A = Σ z_i D_i / (16 × N)``，全部分母。

    - **所有冻结点入分母**（含不换招 / 回退 / 0 换招）；返回精确 ``Fraction``，展示为百分点
      再 ×100。``C−B`` / ``C−C0`` / ``B−A`` / ``C0−A`` 只是补报，不补救主判据；
    - ``denominator_slots`` 若给出，必须是**全部点**的 ``slot_no`` 集合；传入「只统计换招点」
      或任何真子集 ⇒ ``ValueError``（spec §10：只统计换招点的对照必须报错）。
    """
    rows = _normalized_points(points)
    if not rows:
        raise ValueError("points 不能为空（至少 1 点）")
    if denominator_slots is not None:
        if isinstance(denominator_slots, (str, bytes)) or not isinstance(
            denominator_slots, Sequence
        ):
            raise ValueError("denominator_slots 必须是整数序列")
        given = [_strict_int(value, "denominator_slots[]") for value in denominator_slots]
        if len(set(given)) != len(given):
            raise ValueError("denominator_slots 有重复")
        if any(row["slot_no"] is None for row in rows):
            raise ValueError("点缺 slot_no，无法用 denominator_slots 绑定全部分母")
        all_slots = {int(row["slot_no"]) for row in rows}
        if set(given) != all_slots or len(given) != len(rows):
            raise ValueError(
                "denominator_slots 必须是全部冻结点（所有冻结点入分母；"
                "只统计换招点 / 真子集不允许作为判据）"
            )
    pair_count = len(VTEACHER_REVIEW_CONTINUATIONS)
    denominator = pair_count * len(rows)
    names = ("C-A", "C-B", "C-C0", "B-A", "C0-A")
    totals = {name: sum(row["contributions"][name] for row in rows) for name in names}
    return {
        "points": len(rows),
        "pairs_per_point": pair_count,
        "denominator": denominator,
        "totals": totals,
        "values": {name: Fraction(total, denominator) for name, total in totals.items()},
        "pp": {name: float(Fraction(total, denominator)) * 100.0 for name, total in totals.items()},
        "switched": sum(row["z"] for row in rows),
        "switched_c0": sum(row["z0"] for row in rows),
        "switched_rate": Fraction(sum(row["z"] for row in rows), len(rows)),
    }


def _bootstrap_quantile(sorted_totals: Sequence[int], numerator: int, denominator: int) -> Fraction:
    """线性插值分位数的**精确有理数**：``(n−1)·num/den`` 处插值。

    2000 次重抽下 2.5% 位 = ``(s[49] + 39·s[50]) / 40``（``(2000−1)×0.025 = 49.975``），
    97.5% 位 = ``(39·s[1949] + s[1950]) / 40``；不转 float 判正负（spec §6.3）。
    """
    if not sorted_totals:
        raise ValueError("bootstrap 分位数需要非空序列")
    if numerator < 0 or not 0 < numerator < denominator:
        raise ValueError(f"分位参数非法：{numerator}/{denominator}")
    count = len(sorted_totals)
    position_num = (count - 1) * numerator
    low, remainder = divmod(position_num, denominator)
    if low >= count - 1:
        return Fraction(int(sorted_totals[-1]), 1)
    value = int(sorted_totals[low]) * (denominator - remainder) + int(
        sorted_totals[low + 1]
    ) * remainder
    return Fraction(value, denominator)


def vteacher_bootstrap(points: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """按身份分层、按**副** cluster bootstrap 的区间（spec §6.3，精确口径）。

    - 三层 ``landlord → farmer_first → farmer_second``，每层恰好 64 副（每副 1 点）；
      每层按 ``seed`` **整数数值升序**；重复 / 不可解析 / 数量不符 ⇒ fail-closed；
    - 每层独立 ``random.Random(stable_seed("vteacher-v1", "bootstrap", role, 20261220))``；
      每个重抽 b=1…2000：每层连续 ``rng.randrange(64)`` 抽 64 副（有放回，整副一起进）；
    - 四个指标（``C−A`` 主判据 / ``C−B`` / ``C−C0`` / ``B−A`` / ``C0−A``）用**同一批下标**；
      主判据 95% 下界 ``> 0`` 才算正向证据；下界 = 0 也停；
    - 区间若报成胜率差须除以 ``16 × 192``；返回 ``Fraction`` 精确值与百分点近似。
    """
    rows = _normalized_points(points)
    expected_points = VTEACHER_SLOT_TOTAL
    if len(rows) != expected_points:
        raise ValueError(
            f"bootstrap 需要 {expected_points} 个冻结点（每身份 {VTEACHER_SLOTS_PER_ROLE}）："
            f"得到 {len(rows)}"
        )
    by_role: dict[str, list[dict[str, Any]]] = {role: [] for role in VTEACHER_ROLES}
    for row in rows:
        by_role[row["role"]].append(row)
    ordered: dict[str, list[dict[str, Any]]] = {}
    for role in VTEACHER_ROLES:
        bucket = by_role[role]
        if len(bucket) != VTEACHER_SLOTS_PER_ROLE:
            raise ValueError(
                f"bootstrap 身份层 {role} 必须恰好 {VTEACHER_SLOTS_PER_ROLE} 副：得到 {len(bucket)}"
            )
        ordered[role] = sorted(bucket, key=lambda item: int(item["seed"]))
    names = ("C-A", "C-B", "C-C0", "B-A", "C0-A")
    rngs = {
        role: random.Random(
            stable_seed(VTEACHER_PROTOCOL, "bootstrap", role, VTEACHER_BOOTSTRAP_SEED)
        )
        for role in VTEACHER_ROLES
    }
    totals: dict[str, list[int]] = {name: [] for name in names}
    for _ in range(VTEACHER_BOOTSTRAP_RESAMPLES):
        batch = {name: 0 for name in names}
        for role in VTEACHER_ROLES:
            bucket = ordered[role]
            rng = rngs[role]
            for _draw in range(VTEACHER_SLOTS_PER_ROLE):
                row = bucket[rng.randrange(VTEACHER_SLOTS_PER_ROLE)]
                contributions = row["contributions"]
                for name in names:
                    batch[name] += contributions[name]
        for name in names:
            totals[name].append(batch[name])
    denominator = len(VTEACHER_REVIEW_CONTINUATIONS) * expected_points
    metrics: dict[str, dict[str, Any]] = {}
    for name in names:
        values = sorted(totals[name])
        low_t = _bootstrap_quantile(values, 1, 40)
        high_t = _bootstrap_quantile(values, 39, 40)
        low_value = low_t / denominator
        high_value = high_t / denominator
        metrics[name] = {
            "lower_T": low_t,
            "upper_T": high_t,
            "lower_value": low_value,
            "upper_value": high_value,
            "lower_pp": float(low_value) * 100.0,
            "upper_pp": float(high_value) * 100.0,
            "lower_positive": low_t > 0,
        }
    return {
        "resamples": VTEACHER_BOOTSTRAP_RESAMPLES,
        "per_role": VTEACHER_SLOTS_PER_ROLE,
        "roles": list(VTEACHER_ROLES),
        "bootstrap_seed": VTEACHER_BOOTSTRAP_SEED,
        "denominator_per_resample": denominator,
        "metrics": metrics,
        "effect_positive": metrics["C-A"]["lower_positive"],
        "lower": metrics["C-A"]["lower_value"],
        "upper": metrics["C-A"]["upper_value"],
        "lower_formula": "(s[49] + 39*s[50]) / 40",
        "upper_formula": "(39*s[1949] + s[1950]) / 40",
    }


def vteacher_threshold_crossing(
    total_fallback: int | None = None,
    reason_counts: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """回退阈值单点查询（便于测试边界 38/39、19/20）：返回 ``infeasible`` 与触发项。

    ``total_fallback`` 与 ``reason_counts`` 至少给一个；用严格整数，不接受假布尔。
    """
    if total_fallback is None and reason_counts is None:
        raise ValueError("至少给出 total_fallback 或 reason_counts")
    total_triggered = False
    reasons_triggered: list[str] = []
    if total_fallback is not None:
        total = _strict_int(total_fallback, "total_fallback")
        if total < 0:
            raise ValueError(f"total_fallback 不能为负：{total}")
        total_triggered = total >= VTEACHER_FALLBACK_TOTAL_LIMIT
    if reason_counts is not None:
        if not isinstance(reason_counts, Mapping):
            raise ValueError("reason_counts 必须是映射")
        for reason, count in reason_counts.items():
            if not isinstance(reason, str) or reason not in VTEACHER_FALLBACK_REASONS:
                raise ValueError(f"未知回退原因 {reason!r}")
            number = _strict_int(count, f"reason_counts[{reason}]")
            if number < 0:
                raise ValueError(f"reason_counts[{reason}] 不能为负：{number}")
            if number >= VTEACHER_FALLBACK_REASON_LIMIT:
                reasons_triggered.append(reason)
    reasons_triggered = [
        reason for reason in VTEACHER_FALLBACK_REASONS if reason in set(reasons_triggered)
    ]
    return {
        "total_limit": VTEACHER_FALLBACK_TOTAL_LIMIT,
        "reason_limit": VTEACHER_FALLBACK_REASON_LIMIT,
        "total_triggered": total_triggered,
        "reasons_triggered": reasons_triggered,
        "infeasible": total_triggered or bool(reasons_triggered),
    }


# ---------------------------------------------------------------------------
# 缓存 / 结果行绑定校验（spec §3.5；票 02 复现性 / 票 03 故障测试）
# ---------------------------------------------------------------------------


def vteacher_cache_key(
    *,
    environment_sha256: str,
    manifest_sha256: str,
    sample_domain: str,
    slot_no: int,
    seed: int | str,
    seq: int,
    seat: int,
    action: str,
    index: int,
    j: int | None = None,
    r: int | None = None,
    choices_sha256: str | None = None,
) -> dict[str, Any]:
    """构造一条缓存绑定键（spec §3.5）。

    ``sample_domain="short"`` ⇒ ``j ∈ 0…7``、``r=None``、``choices_sha256=None``；
    ``sample_domain="review"`` ⇒ ``r ∈ 500…515``、``j=None``、``choices_sha256`` 为 64 位
    小写十六进制（choices 冻结摘要）。其余组合 fail-closed。
    """
    domain = str(sample_domain)
    if domain not in VTEACHER_SAMPLE_DOMAINS:
        raise ValueError(f"未知样本域 {sample_domain!r}：闭集是 {VTEACHER_SAMPLE_DOMAINS}")
    slot = _bounded_int(slot_no, "slot_no", low=0, high=VTEACHER_SLOT_TOTAL - 1)
    deal = vteacher_seed_int(seed)
    sequence = _strict_int(seq, "seq")
    spot = _bounded_int(seat, "seat", low=0, high=2)
    if sequence < 0:
        raise ValueError(f"seq 必须是非负整数：{sequence}")
    if not isinstance(action, str) or not action:
        raise ValueError(f"action 必须是非空 canonical JSON 字符串：{action!r}")
    action_index = _strict_int(index, "index")
    if action_index < 0:
        raise ValueError(f"index 必须是非负整数：{action_index}")
    if domain == "short":
        if j is None or r is not None or choices_sha256 is not None:
            raise ValueError("short 缓存行必须 j 非空、r=None、choices_sha256=None")
        sample_j: int | None = _bounded_int(j, "j", low=0, high=VTEACHER_SHORT_SAMPLES - 1)
        sample_r: int | None = None
        choices: str | None = None
    else:
        if r is None or j is not None or choices_sha256 is None:
            raise ValueError("review 缓存行必须 r 非空、j=None、choices_sha256 非空")
        sample_j = None
        sample_r = _strict_int(r, "r")
        if sample_r not in VTEACHER_REVIEW_CONTINUATIONS:
            raise ValueError(
                f"复核 r 必须在 {VTEACHER_REVIEW_CONTINUATIONS[0]}…"
                f"{VTEACHER_REVIEW_CONTINUATIONS[-1]}：{sample_r!r}"
            )
        choices = _hex64(choices_sha256, "choices_sha256")
    return {
        "protocol": VTEACHER_PROTOCOL,
        "environment_sha256": _hex64(environment_sha256, "environment_sha256"),
        "manifest_sha256": _hex64(manifest_sha256, "manifest_sha256"),
        "sample_domain": domain,
        "slot_no": slot,
        "seed": deal,
        "seq": sequence,
        "seat": spot,
        "action": action,
        "index": action_index,
        "j": sample_j,
        "r": sample_r,
        "choices_sha256": choices,
    }


def vteacher_cache_matches(
    cached: Mapping[str, Any], expected: Mapping[str, Any]
) -> bool:
    """缓存复用逐项绑定（spec §3.5）：:data:`VTEACHER_CACHE_KEYS` 全部匹配才 ``True``。

    缺键 / 任一值变化 / 假布尔 / 非严格整数 / ``seed`` 不可解析 ⇒ ``False``（fail-closed）；
    ``seed`` 的整数与十进制字符串同值；不看 ``cached`` 的额外字段，也不信它自带的 ``pass``。
    """
    if not isinstance(cached, Mapping) or not isinstance(expected, Mapping):
        return False
    for key in VTEACHER_CACHE_KEYS:
        if key not in cached or key not in expected:
            return False
        left, right = cached[key], expected[key]
        if key == "seed":
            try:
                if vteacher_seed_int(left) != vteacher_seed_int(right):
                    return False
            except ValueError:
                return False
            continue
        if type(left) is not type(right):
            return False
        if left != right:
            return False
    return True


def vteacher_won_array_problem(values: Any, *, expected_length: int) -> str | None:
    """一条动作的胜负数组校验（``None`` = 合法）：只允许严格布尔，长度恰等于 r 清单。

    缺测（``None`` / 缺元素）、假布尔（``"false"`` / ``0``）、重复 / 长度不符 ⇒ 问题代码；
    缺测**不能当平局**（spec §5.2 / §6.1）。
    """
    length = _strict_int(expected_length, "expected_length")
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes)):
        return "won_not_sequence"
    if len(values) != length:
        return f"won_length:{len(values)}!={length}"
    for index, value in enumerate(values):
        if value is None:
            return f"won_missing:{index}"
        if type(value) is not bool:
            return f"won_type:{index}"
    return None


def _action_plan_problem(point: Mapping[str, Any], action_slot: str) -> str | None:
    entry = point.get(action_slot)
    if not isinstance(entry, Mapping):
        return f"expected_{action_slot}_missing"
    action = entry.get("action")
    if not isinstance(action, str) or not action:
        return f"expected_{action_slot}_action"
    index = entry.get("index")
    if type(index) is not int or index < 0:
        return f"expected_{action_slot}_index"
    return None


def _result_probability_problem(value: Any, name: str) -> str | None:
    """结果概率字段校验：``None`` 或严格 ``int`` / ``float``（非 ``bool``）、有限、在 ``[0,1]``。"""
    if value is None:
        return None
    if type(value) is bool or not isinstance(value, (int, float)):
        return f"{name}_type"
    number = float(value)
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        return f"{name}_range"
    return None


def _short_result_problem(row: Mapping[str, Any], index: int) -> str | None:
    """短推演行的结果契约（独立于终局复核；spec §5.2）。

    真实短分支输出映射为行后必须有 ``kind`` ∈ ``terminal`` / ``boundary`` / ``fallback``、
    ``u``、``u0``、``reason``、``u0_reason``；不允许用复核的 ``won`` 字段代替短推演读数：

    - ``terminal``：``u`` / ``u0`` ∈ {0.0, 1.0} 且 **``u0 == u``**；``reason`` /
      ``u0_reason`` 为 ``None``；
    - ``boundary``：``u`` 为概率（非 ``None``）；``reason`` 为 ``None``；``u0`` 为概率或
      ``None``（为 ``None`` 时 ``u0_reason`` 必须在回退闭集）；
    - ``fallback``：``u`` 为 ``None``、``reason`` 在回退闭集；``u0`` 为概率或 ``None``，
      为 ``None`` 时 ``u0_reason`` 必须在回退闭集；
    - **合法平局 `legal_draw`**：必须 ``kind=fallback``、``u=u0=None``、``reason`` 与
      ``u0_reason`` **两端同为 `legal_draw`**（任一非空或两端不一致即拒绝）；
    - **`root_actor_dead`**：必须带严格布尔 ``root_actor_dead=True``，且
      ``kind=fallback``、``reason="root_actor_dead"``、``u=u0=None``、
      ``u0_reason="root_actor_dead"``；若仅原因提到 ``root_actor_dead`` 而标志为假 / 缺失，
      或标志为真而任一端不是该回退形态，均拒绝；标志为假而原因不是 ``root_actor_dead``
      才是一般行。
    """
    if "won" in row:
        return f"row_won_unexpected:{index}"
    for key in ("kind", "u", "u0", "reason", "u0_reason", "root_actor_dead"):
        if key not in row:
            return f"row_{key}_missing:{index}"
    kind = row["kind"]
    if kind not in ("terminal", "boundary", "fallback"):
        return f"row_kind:{index}"
    u = row["u"]
    u0 = row["u0"]
    reason = row["reason"]
    u0_reason = row["u0_reason"]
    dead = row["root_actor_dead"]
    if type(dead) is not bool:
        return f"row_root_actor_dead_type:{index}"
    for name, value in (("u", u), ("u0", u0)):
        problem = _result_probability_problem(value, name)
        if problem is not None:
            return f"row_{problem}:{index}"
    for name, value in (("reason", reason), ("u0_reason", u0_reason)):
        if value is not None and (
            not isinstance(value, str) or value not in VTEACHER_FALLBACK_REASONS
        ):
            return f"row_{name}:{index}"
    if kind == "terminal":
        if u not in (0.0, 1.0) or u0 not in (0.0, 1.0):
            return f"row_terminal_value:{index}"
        if u0 != u:
            return f"row_terminal_u0_mismatch:{index}"
        if reason is not None or u0_reason is not None:
            return f"row_terminal_reason:{index}"
    elif kind == "boundary":
        if u is None:
            return f"row_u_none:{index}"
        if reason is not None:
            return f"row_reason_unexpected:{index}"
        if u0 is None:
            if u0_reason is None:
                return f"row_u0_reason_missing:{index}"
        elif u0_reason is not None:
            return f"row_u0_reason_unexpected:{index}"
    else:
        if u is not None:
            return f"row_u_unexpected:{index}"
        if reason is None:
            return f"row_reason_missing:{index}"
        if u0 is None:
            if u0_reason is None:
                return f"row_u0_reason_missing:{index}"
        elif u0_reason is not None:
            return f"row_u0_reason_unexpected:{index}"
    # 合法平局：双端空值 + 两端原因一致为 legal_draw（任一原因提到即按平局契约核）。
    if reason == "legal_draw" or u0_reason == "legal_draw":
        if (
            kind != "fallback"
            or u is not None
            or u0 is not None
            or reason != "legal_draw"
            or u0_reason != "legal_draw"
            or dead is not False
        ):
            return f"row_legal_draw_inconsistent:{index}"
    # 原行动者阵亡：标志为真或任一原因提到，都必须按 root_actor_dead 双端回退形态。
    if dead is True or reason == "root_actor_dead" or u0_reason == "root_actor_dead":
        if (
            dead is not True
            or kind != "fallback"
            or reason != "root_actor_dead"
            or u0_reason != "root_actor_dead"
            or u is not None
            or u0 is not None
        ):
            return f"row_root_actor_dead_inconsistent:{index}"
    return None


def _review_result_problem(row: Mapping[str, Any], index: int) -> str | None:
    """终局复核行的结果契约（独立于短推演；spec §6.1）。

    - 必须有 ``won``、``outcome``、``draw_reason``；``won`` 只允许严格布尔或 ``None``；
    - ``outcome == "winner"`` ⇔ ``won`` 是严格布尔、``draw_reason is None``；
    - ``outcome == "draw"`` ⇔ ``won is None``、``draw_reason`` 是 ``None`` 或非空字符串；
    - 缺 ``won`` 键（与 ``won=None`` 不同）、假布尔、``winner`` 却 ``won=None`` 或
      ``draw`` 却给布尔、``draw_reason`` 与 outcome 矛盾 ⇒ 问题代码。
    """
    for key in ("won", "outcome", "draw_reason"):
        if key not in row:
            return f"row_{key}_missing:{index}"
    won = row["won"]
    outcome = row["outcome"]
    draw_reason = row["draw_reason"]
    if outcome not in ("winner", "draw"):
        return f"row_outcome:{index}"
    if won is not None and type(won) is not bool:
        return f"row_won_type:{index}"
    if won is None:
        if outcome != "draw":
            return f"row_draw_outcome:{index}"
        if draw_reason is not None and (
            not isinstance(draw_reason, str) or not draw_reason
        ):
            return f"row_draw_reason_type:{index}"
    else:
        if outcome != "winner":
            return f"row_winner_outcome:{index}"
        if draw_reason is not None:
            return f"row_draw_reason_winner:{index}"
    return None


def _rows_problem(
    rows: Any,
    *,
    expected_points: Mapping[int, Mapping[str, Any]],
    domain: str,
    samples: Sequence[int],
    sample_key: str,
) -> str | None:
    """短推演 / 终局复核结果行的完整绑定校验（内部共用；``None`` = 合法）。"""
    try:
        if isinstance(rows, (str, bytes)) or not isinstance(rows, Sequence):
            return "rows_not_sequence"
        if not isinstance(expected_points, Mapping) or not expected_points:
            return "expected_points_missing"
        if not isinstance(samples, Sequence) or isinstance(samples, (str, bytes)):
            return "samples_bad"
        sample_values = [_strict_int(value, "sample") for value in samples]
        if len(set(sample_values)) != len(sample_values):
            return "samples_duplicate"
        expected_actions = ("actual", "challenge")
        expected_keys: set[tuple[int, str, int]] = set()
        for slot_no, point in expected_points.items():
            if type(slot_no) is not int:
                return "expected_slot_type"
            if not isinstance(point, Mapping):
                return f"expected_point_{slot_no}"
            for action_slot in expected_actions:
                problem = _action_plan_problem(point, action_slot)
                if problem is not None:
                    return f"expected_{slot_no}:{problem}"
            for sample in sample_values:
                for action_slot in expected_actions:
                    expected_keys.add((slot_no, action_slot, sample))
        seen: set[tuple[int, str, int]] = set()
        for index, row in enumerate(rows):
            if not isinstance(row, Mapping):
                return f"row_not_mapping:{index}"
            slot_no = row.get("slot_no")
            if type(slot_no) is not int:
                return f"row_slot_type:{index}"
            if slot_no not in expected_points:
                return f"row_slot_unknown:{slot_no}"
            point = expected_points[slot_no]
            action_slot = row.get("slot")
            if action_slot not in expected_actions:
                return f"row_action_slot:{index}"
            if "seed" not in row or "seq" not in row or "seat" not in row:
                return f"row_binding_missing:{index}"
            try:
                if vteacher_seed_int(row["seed"]) != vteacher_seed_int(point["seed"]):
                    return f"row_seed:{index}"
            except (KeyError, ValueError):
                return f"row_seed:{index}"
            for key in ("seq", "seat"):
                if key not in point:
                    return f"expected_{key}_missing"
                if type(row[key]) is not int or type(point[key]) is not int:
                    return f"row_{key}_type:{index}"
                if row[key] != point[key]:
                    return f"row_{key}:{index}"
            plan = point[action_slot]
            if not isinstance(row.get("action"), str) or row["action"] != plan["action"]:
                return f"row_action:{index}"
            if type(row.get("index")) is not int or row["index"] != plan["index"]:
                return f"row_index:{index}"
            sample = row.get(sample_key)
            if type(sample) is not int:
                return f"row_{sample_key}_type:{index}"
            if sample not in sample_values:
                return f"row_{sample_key}_value:{index}"
            key = (slot_no, action_slot, sample)
            if key in seen:
                return f"row_duplicate:{slot_no}:{action_slot}:{sample}"
            seen.add(key)
            if domain == "short":
                result_problem = _short_result_problem(row, index)
                if result_problem is not None:
                    return result_problem
                if "r" in row and row["r"] is not None:
                    return f"row_r_unexpected:{index}"
            else:
                result_problem = _review_result_problem(row, index)
                if result_problem is not None:
                    return result_problem
                if "j" in row and row["j"] is not None:
                    return f"row_j_unexpected:{index}"
        if seen != expected_keys:
            missing = sorted(expected_keys - seen)
            return f"rows_missing:{len(missing)}"
        return None
    except Exception as error:  # noqa: BLE001 - fail-closed 成问题字符串
        return f"error:{type(error).__name__}:{error}"


def vteacher_short_rows_problem(
    rows: Any,
    *,
    expected_points: Mapping[int, Mapping[str, Any]],
) -> str | None:
    """短推演结果行校验：绑定 + **短推演结果契约**（``kind`` / ``u`` / ``u0`` / 原因），完整 16 行。

    ``expected_points``：``slot_no -> {"seed","seq","seat","actual":{"action","index"},
    "challenge":{"action","index"}}``；每点 2 动作 × ``j=0…7``，无重复 / 缺行 / 多行。

    短推演行必须是 ``kind ∈ {"terminal","boundary","fallback"}`` + ``u`` / ``u0`` +
    ``reason`` / ``u0_reason``；**不接受复核的 ``won`` 代替**（出现即问题）；终局是
    ``kind=terminal, u/u0 ∈ {0,1}``；合法平局是 ``fallback/legal_draw``；缺 U / U0 / 分类、
    伪造布尔或越界概率 ⇒ 问题代码（调用方立即停，不当平局）。
    """
    return _rows_problem(
        rows,
        expected_points=expected_points,
        domain="short",
        samples=tuple(range(VTEACHER_SHORT_SAMPLES)),
        sample_key="j",
    )


def vteacher_review_rows_problem(
    rows: Any,
    *,
    expected_points: Mapping[int, Mapping[str, Any]],
) -> str | None:
    """终局复核结果行校验：绑定 + **复核结果契约**（``won`` / ``outcome`` / ``draw_reason``）。

    每点 2 动作 × ``r=500…515``，完整 32 行、无重复；``won`` 必须是严格布尔或 ``None``
    （``None`` 仅用于合法平局，且必须 ``outcome="draw"``）；``winner`` 必须布尔且
    ``draw_reason=None``；缺 ``won`` 键、假布尔（``0`` / ``"false"``）、outcome / 平局原因
    矛盾 ⇒ 问题代码。
    """
    return _rows_problem(
        rows,
        expected_points=expected_points,
        domain="review",
        samples=VTEACHER_REVIEW_CONTINUATIONS,
        sample_key="r",
    )


# ---------------------------------------------------------------------------
# 隐藏安全：静态谓词 / 状态非牌区引用审计 / 安全判定（spec §3.3；票 02 第 3 条）
# ---------------------------------------------------------------------------

_CARD_KEYS = frozenset(
    {
        "card",
        "cards",
        "picks",
        "virtual_sources",
        "sources",
        "source_cards",
        "give",
        "give1",
        "give2",
        "gained",
        "taken",
        "chosen",
        "selected",
        "discarded",
        "materials",
        "material",
        "gift",
        "gifts",
    }
)
_SAFE_SCALAR_KEYS = frozenset(
    {
        "targets",
        "target",
        "seat",
        "seat1",
        "seat2",
        "seat3",
        "actor",
        "owner",
        "amount",
        "count",
        "seq",
        "round",
        "turn_seq",
        "phase_seq",
        "frame_id",
        "depth",
        "pc",
        "timing",
        "kind",
        "reason",
        "trigger",
        "order",
        "skill_id",
        "hook_owner",
        "_activation_query_seq",
        "answers_seq",
        "cursor",
        "_card_use_event_index",
        "damage_point_index",
        "damage_deal_point_index",
        "first_trick_record",
        "become_target_done",
        "ineffective_targets",
        "move_events",
        "n",
        "index",
        "size",
        "position",
        "hp",
        "hp_max",
        "armor",
        "max",
        "min",
        "limit",
        "left",
        "right",
        "from_zone",
        "to_zone",
        "owner_uid",
        "n_cards",
        "slots",
        "seat_a",
        "seat_b",
        "old_seat",
        "new_seat",
        "discard_count",
        "draw_count",
        "rank",
        "suit",
        "color",
        "attack_range",
        "slot",
    }
)
_SAFE_STR_KEYS = frozenset(
    {
        "kind",
        "reason",
        "skill_id",
        "frame_kind",
        "from_zone",
        "to_zone",
        "trigger",
        "window",
        "step",
        "tag_type",
        "name",
        "suit",
        "type",
    }
)


def _parse_choice_card_ids(value: Any) -> set[int]:
    """``choices`` 里的 ``"card:<id>"`` 串 → 卡牌 id（``"seat:<n>"`` / 选项 id 忽略）。"""
    found: set[int] = set()
    if isinstance(value, str):
        if value.startswith("card:"):
            try:
                found.add(int(value.split(":", 1)[1]))
            except ValueError:
                pass
    elif isinstance(value, (list, tuple)):
        for item in value:
            found |= _parse_choice_card_ids(item)
    return found


def _action_is_card_bearing(obj: Any) -> bool:
    """pydantic 动作模型（``answers_seq`` + ``kind``）——只按动作的牌字段取 id。"""
    fields = getattr(type(obj), "model_fields", None)
    if not isinstance(fields, Mapping):
        return False
    return "answers_seq" in fields and "kind" in fields


def _extract_card_ids(obj: Any, *, key: str | None = None, depth: int = 0) -> set[int]:
    """从引擎 / 状态的非牌区对象里**结构化**抽取卡牌 id（审计用；纯读）。

    - ``CardRef``：取 ``card_id`` 与 ``virtual_sources``；
    - 动作模型（``answers_seq`` + ``kind``）：只取 ``card`` / ``cards`` / ``picks`` /
      ``virtual_sources`` 与 ``choices`` 里的 ``card:<id>``；``SelectCards.picks`` 是面内
      位置，**不**当卡牌 id（避免误报）；``targets`` / ``designations`` / ``counts`` /
      ``order`` 是座位 / 位置 / 计数，不取；
    - 其它 pydantic 模型 / dataclass：按字段名递归（``card`` / ``cards`` / ``picks`` /
      ``virtual_sources`` 等被视为卡牌位置；``targets`` / ``seat`` / ``seq`` 等标量跳过）；
    - dict：``ask_answers`` / ``activation_prefilled`` 只遍历值（键是询问身份 / 签名）；
      卡牌键与 ``*give*`` / ``*given*`` / ``*pick*`` 等取整数；安全标量键跳过；
    - ``"card:<id>"`` 串只在明确是卡牌来源的字段（``choices`` / ``Cause.source``）解析。
    """
    from sgs.state import CardRef

    if depth > 14 or obj is None:
        return set()
    if isinstance(obj, CardRef):
        found: set[int] = set()
        if type(obj.card_id) is int and obj.card_id >= 0:
            found.add(int(obj.card_id))
        found |= {
            int(item) for item in (obj.virtual_sources or ()) if type(item) is int and item >= 0
        }
        return found
    if _action_is_card_bearing(obj):
        fields = type(obj).model_fields
        kind = str(getattr(obj, "kind", ""))
        # 面内位置 / 选项 / 计数类动作：`picks` / `order` / `counts` / `choices` 不是实体牌 id
        if kind in (
            "SelectCards",
            "SelectOption",
            "SelectOptions",
            "Distribute",
            "ArrangeCards",
            "Pass",
            "EndPhase",
        ):
            return set()
        found = set()
        if "card" in fields:
            value = getattr(obj, "card", None)
            if isinstance(value, CardRef):
                found |= _extract_card_ids(value, key="card", depth=depth + 1)
            elif type(value) is int:
                found.add(int(value))
        for name in ("cards", "picks", "virtual_sources"):
            if name not in fields:
                continue
            value = getattr(obj, name, None)
            if value is None:
                continue
            if name == "virtual_sources":
                found |= {int(item) for item in value if type(item) is int and item >= 0}
                continue
            found |= _extract_card_ids(value, key=name, depth=depth + 1)
        if "choices" in fields:
            found |= _parse_choice_card_ids(getattr(obj, "choices", ()))
        return found
    if isinstance(obj, Mapping):
        found = set()
        for raw_key, value in obj.items():
            name = str(raw_key)
            if name in ("ask_answers", "activation_prefilled"):
                if isinstance(value, Mapping):
                    for item in value.values():
                        found |= _extract_card_ids(item, key=None, depth=depth + 1)
                continue
            if name in _SAFE_SCALAR_KEYS:
                continue
            cardish = (
                name in _CARD_KEYS
                or "card" in name
                or "give" in name
                or "given" in name
                or "pick" in name
                or "chosen" in name
                or "selected" in name
                or "gift" in name
            )
            if cardish:
                found |= _extract_card_ids(value, key=name, depth=depth + 1)
            elif isinstance(value, (Mapping, list, tuple, set, frozenset)) or hasattr(
                value, "model_dump"
            ) or hasattr(value, "__dict__"):
                found |= _extract_card_ids(value, key=name, depth=depth + 1)
        return found
    if isinstance(obj, (list, tuple, set, frozenset)):
        found = set()
        cardish = bool(
            key
            and (
                key in _CARD_KEYS
                or "card" in key
                or "give" in key
                or "given" in key
                or "pick" in key
                or "chosen" in key
                or "selected" in key
                or "gift" in key
            )
        )
        for item in obj:
            if type(item) is int:
                if cardish:
                    found.add(item)
            elif isinstance(item, CardRef):
                found |= _extract_card_ids(item, key=key, depth=depth + 1)
            else:
                found |= _extract_card_ids(item, key=key if cardish else None, depth=depth + 1)
        return found
    if type(obj) is int:
        cardish = bool(
            key
            and (
                key in _CARD_KEYS
                or "card" in key
                or "give" in key
                or "given" in key
                or "pick" in key
                or "chosen" in key
                or "selected" in key
                or "gift" in key
            )
        )
        return {obj} if cardish else set()
    # Cause（source 形如 ``card:57``）等带来源串的模型
    if hasattr(obj, "model_dump") and not isinstance(obj, (str, bytes)):
        fields = getattr(type(obj), "model_fields", None)
        if isinstance(fields, Mapping):
            source = getattr(obj, "source", None)
            if isinstance(source, str) and source.startswith("card:"):
                try:
                    return {int(source.split(":", 1)[1])}
                except ValueError:
                    return set()
            if _action_is_card_bearing(obj):  # pragma: no cover - 上面已处理
                return _extract_card_ids(obj, key=None, depth=depth + 1)
            found = set()
            for name in fields:
                if name in _SAFE_SCALAR_KEYS or name in _SAFE_STR_KEYS:
                    continue
                value = getattr(obj, name, None)
                found |= _extract_card_ids(value, key=name, depth=depth + 1)
            return found
    if hasattr(obj, "__dict__") and not isinstance(obj, (str, bytes, int, float, bool)):
        return _extract_card_ids(dict(obj.__dict__), key=key, depth=depth + 1)
    # dataclass（含 slots）：PublicEvent / PublicMove / MoveEvent / MoveStep / StageCause 等
    try:
        import dataclasses

        if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
            found = set()
            for field in dataclasses.fields(obj):
                name = field.name
                if name in _SAFE_SCALAR_KEYS:
                    continue
                value = getattr(obj, name, None)
                cardish = (
                    name in _CARD_KEYS
                    or "card" in name
                    or "give" in name
                    or "given" in name
                    or "pick" in name
                    or "chosen" in name
                    or "selected" in name
                    or "gift" in name
                )
                found |= _extract_card_ids(
                    value, key=name if cardish else None, depth=depth + 1
                )
            return found
    except Exception:  # noqa: BLE001
        pass
    return set()


def _frame_card_ids(frame: Any) -> set[int]:
    """一个结算帧（含 ``origin`` 链）的私有载荷里结构化抽出的卡牌 id（只读）。"""
    found: set[int] = set()
    seen: set[int] = set()
    while frame is not None and id(frame) not in seen:
        seen.add(id(frame))
        data = getattr(frame, "data", None)
        if isinstance(data, Mapping):
            found |= _extract_card_ids(data, depth=0)
        frame = getattr(frame, "origin", None)
    return found


def _public_card_ids_in_history(view: Any) -> set[int]:
    """根视角**可见**公共历史里的卡牌 id（``view.public_history`` 的投影裁剪之后）。"""
    found: set[int] = set()
    for event in getattr(view, "public_history", ()) or ():
        dump = getattr(event, "model_dump", None)
        if callable(dump):
            found |= _extract_card_ids(dump(mode="json"), depth=0)
        else:
            found |= _extract_card_ids(event, depth=0)
    return found


def _player_hidden_card_refs(state: Any) -> dict[str, set[int]]:
    """``Player`` 非牌区字段里可能引用实体牌 id 的**规则可读**位置（审计用；只读）。

    只取文档声明为牌 id / CardRef 的字段；座位、序号、阶段、计数与虚拟牌（负 id）跳过。
    清单见 `hidden.md` §2.2。
    """
    found: dict[str, set[int]] = {}

    def add(name: str, *ids: Any) -> None:
        bucket = found.setdefault(name, set())
        for item in ids:
            if type(item) is int and item >= 0:
                bucket.add(item)

    for player in state.players:
        label = f"seat{player.seat}"
        add(f"{label}.chouli_locks", *(getattr(player, "chouli_locks", ()) or ()))
        for name in ("shejian_slash_card", "cui_feng_duel"):
            value = getattr(player, name, None)
            if type(value) is int:
                add(f"{label}.{name}", value)
        for name in ("play_phase_last_card", "play_phase_previous_card"):
            ref = getattr(player, name, None)
            if ref is not None:
                add(f"{label}.{name}", getattr(ref, "card_id", None))
                add(f"{label}.{name}.virtual_sources", *(getattr(ref, "virtual_sources", ()) or ()))
        if int(getattr(player, "jie_benxi_seq", -1)) == int(state.phase_seq) and not getattr(
            player, "jie_benxi_armed", True
        ):
            # 哨兵歧义：seq==phase_seq ∧ not armed 时 card==0 表示「消费了牌 0」
            add(f"{label}.jie_benxi_card", getattr(player, "jie_benxi_card", 0))
        for entry in getattr(player, "turn_card_entries", ()) or ():
            if isinstance(entry, (tuple, list)) and entry:
                add(f"{label}.turn_card_entries", entry[0])
        for name in ("liegong_bonus", "tingwei_bonus", "fengpo_bonus"):
            value = getattr(player, name, None)
            if isinstance(value, (tuple, list)) and value:
                add(f"{label}.{name}", value[0])
    return found


def vteacher_state_hidden_audit(
    engine: Any, view: Any, plan: Mapping[str, Any], *, after_sync: bool = False
) -> dict[str, Any]:
    """状态侧隐藏安全审计：规则可读的非牌区字段是否引用**未知牌 id**（spec §3.3 第 8 条）。

    返回 ``{"reasons": [...], "diagnostics": {...}}``；``reasons`` 按
    :data:`VTEACHER_HIDDEN_EXCLUSION_REASONS` 闭集次序去重。口径（`hidden.md` §4.2）：

    **硬条件（必须同步 / 排除，否则整询问排除）**

    - ``state.card_tags`` 里的未知牌 ⇒ ``hidden_card_tag``（带 ``PUBLIC_FACE`` 则
      ``known_face_in_hidden_zone``）；
    - 根**可见**公共历史 ``view.public_history``（含 dataclass ``PublicEvent`` /
      ``PublicMove``）里出现未知牌 ⇒ ``known_face_in_hidden_zone``（公开后回手）；
    - ``state.turn_discard_log`` / ``state.weiqing_records`` / ``Player`` 的
      ``play_phase_last_card`` / ``play_phase_previous_card`` / ``turn_card_entries``（过滤
      负虚拟 id）里的未知牌 ⇒ ``known_face_in_hidden_zone``；
    - ``Player`` 内部记账（``chouli_locks`` / ``shejian_slash_card`` / ``cui_feng_duel`` /
      ``jie_benxi_card`` 有效态 / ``liegong_bonus`` / ``tingwei_bonus`` / ``fengpo_bonus``）、
      ``_turn_data`` 活帧、``_hand_swap_state``、``_move_pending``、``_state_pending``、结算栈、
      ``_answers`` / ``_conversion_answer`` / ``_structured_activation`` /
      ``_pending_answer_cause`` / ``_move_operation`` 里的未知牌 ⇒ ``non_zone_card_reference``；
    - 非牌隐藏信息：``state.drawn_true_names`` / ``state.attached_skills`` / 任一玩家
      ``avatar_cards``（只有自己可见的化身牌）/ ``sidi_marks``（秘密预测）非空 ⇒
      ``non_card_hidden_info``（spec §3.3 初始清单：出现即排除 / 报告）。

    **表现层 / 陈旧缓冲（分叉时清空或 π 重映射；这里只记诊断，不据此排除）**：
    ``_activation_frame``、``_stage_causes`` / ``_stage_cause_by_card``、``_hand_swap_cards``、
    ``_card_events`` / 技能 / 伤害等只增缓冲、``_move_recorded``、原始
    ``public_surface.recent`` 载荷。``after_sync=True`` 时这些已被清空 / 重映射，仍记录计数。

    - 其它不明引用（遍历失败等）⇒ ``audit_unclassified``（宁可排除，不静默放行）。
    """
    state = engine.state
    unknown = set(int(card) for card in plan["unknown"])
    reasons: set[str] = set()
    diagnostics: dict[str, Any] = {}
    try:
        # 1) 卡牌标签（公开过牌面 / 其它持久标签）
        tagged = {cid for cid in state.card_tags if cid in unknown}
        if tagged:
            from sgs.data import CardTagType

            public_face = any(
                any(tag.tag_type is CardTagType.PUBLIC_FACE for tag in state.card_tags[cid])
                for cid in tagged
            )
            reasons.add("known_face_in_hidden_zone" if public_face else "hidden_card_tag")
            diagnostics["hidden_card_tag_count"] = len(tagged)
        # 2) 本回合弃牌日志（曾进公开区、现处隐藏区）
        discard_log = {cid for cid, _why in state.turn_discard_log if cid in unknown}
        if discard_log:
            reasons.add("known_face_in_hidden_zone")
            diagnostics["turn_discard_log_hidden"] = len(discard_log)
        # 3) 根可见公共历史（PublicEvent / PublicMove 是 dataclass；必须按 dataclass 取牌 id）
        history_ids = _public_card_ids_in_history(view)
        if history_ids & unknown:
            reasons.add("known_face_in_hidden_zone")
            diagnostics["known_history_in_hidden"] = len(history_ids & unknown)
        # 4) 魏轻记录（(uid, card_id)）；记录牌应仍在已知位置
        weiqing_ids: set[int] = set()
        for entry in getattr(state, "weiqing_records", ()) or ():
            if isinstance(entry, (tuple, list)) and len(entry) >= 2 and type(entry[1]) is int:
                weiqing_ids.add(int(entry[1]))
        if weiqing_ids & unknown:
            reasons.add("known_face_in_hidden_zone")
            diagnostics["weiqing_hidden"] = len(weiqing_ids & unknown)
        # 5) Player 非牌区字段
        player_refs = _player_hidden_card_refs(state)
        player_hits = {
            name: len(ids & unknown) for name, ids in player_refs.items() if ids & unknown
        }
        if player_hits:
            public_fields = {
                name: count
                for name, count in player_hits.items()
                if any(
                    name.endswith(suffix)
                    for suffix in (
                        "play_phase_last_card",
                        "play_phase_previous_card",
                        "turn_card_entries",
                    )
                )
            }
            if public_fields:
                reasons.add("known_face_in_hidden_zone")
            if len(public_fields) != len(player_hits):
                reasons.add("non_zone_card_reference")
            diagnostics["player_hidden_refs"] = player_hits
        # 6) 非牌隐藏信息（spec §3.3 初始清单：出现即排除 / 报告）
        non_card: list[str] = []
        if getattr(state, "drawn_true_names", ()):
            non_card.append("drawn_true_names")
        if getattr(state, "attached_skills", ()):
            non_card.append("attached_skills")
        for player in state.players:
            if getattr(player, "avatar_cards", None):
                non_card.append(f"avatar_cards:seat{player.seat}")
            if getattr(player, "sidi_marks", None):
                non_card.append(f"sidi_marks:seat{player.seat}")
        if non_card:
            reasons.add("non_card_hidden_info")
            diagnostics["non_card_hidden"] = non_card
        # 7) 规则可读内部字段（PLAY_PHASE 根应为空 / None；非空则审计实际牌 id）
        internal: dict[str, set[int]] = {}
        pending_ids: set[int] = set()
        for entry in engine._move_pending:
            pending_ids |= _extract_card_ids(getattr(entry, "event", None), depth=0)
            pending_ids |= _frame_card_ids(getattr(entry, "resume_frame", None))
            carrying = getattr(entry, "carrying", None)
            if carrying is not None:
                pending_ids |= _frame_card_ids(carrying)
            for frame in getattr(entry, "awaiting", ()) or ():
                pending_ids |= _frame_card_ids(frame)
        internal["move_pending"] = pending_ids
        state_pending_ids: set[int] = set()
        for entry in engine._state_pending:
            frame = getattr(entry, "frame", None)
            if frame is not None:
                state_pending_ids |= _frame_card_ids(frame)
        internal["state_pending"] = state_pending_ids
        stack_ids: set[int] = set()
        for frame in engine.stack.frames:
            stack_ids |= _frame_card_ids(frame)
        internal["stack"] = stack_ids
        internal["turn_data"] = _extract_card_ids(engine._turn_data, depth=0)
        answer_ids: set[int] = set()
        for _identity, value in engine._answers.items():
            action = value[0] if isinstance(value, tuple) else value
            answer_ids |= _extract_card_ids(action, depth=0)
        internal["answers"] = answer_ids
        for name in (
            "_conversion_answer",
            "_structured_activation",
            "_pending_answer_cause",
        ):
            value = getattr(engine, name, None)
            internal[name] = _extract_card_ids(value, depth=0) if value is not None else set()
        operation = engine._move_operation
        internal["move_operation"] = (
            _extract_card_ids(operation, depth=0) if operation is not None else set()
        )
        hand_swap_state = engine._hand_swap_state
        if hand_swap_state is not None:
            state_ids: set[int] = set()
            hands = hand_swap_state.get("hands") if isinstance(hand_swap_state, Mapping) else None
            if isinstance(hands, Mapping):
                for cards in hands.values():
                    state_ids |= {int(card) for card in cards if type(card) is int}
            else:
                state_ids = _extract_card_ids(hand_swap_state, key=None, depth=0)
            internal["hand_swap_state"] = state_ids
        hidden_internal: dict[str, int] = {}
        for name, ids in internal.items():
            hit = ids & unknown
            if hit:
                hidden_internal[name] = len(hit)
        if hidden_internal:
            reasons.add("non_zone_card_reference")
            diagnostics["non_zone_card_reference_fields"] = hidden_internal
        # 8) 表现层 / 陈旧缓冲诊断（清空 / π 重映射后仍记录；不据此排除）
        presentation: dict[str, int] = {}
        frame_ids = _frame_card_ids(engine._activation_frame)
        if frame_ids & unknown:
            presentation["activation_frame"] = len(frame_ids & unknown)
        stage_cards = {
            int(card.card_id)
            for card in (getattr(sc, "card", None) for sc in engine._stage_causes)
            if card is not None
        }
        if stage_cards & unknown:
            presentation["stage_causes"] = len(stage_cards & unknown)
        if set(engine._stage_cause_by_card) & unknown:
            presentation["stage_cause_by_card"] = len(
                set(engine._stage_cause_by_card) & unknown
            )
        swap_ids: set[int] = set()
        for _seq, hands in engine._hand_swap_cards.items():
            for hand in hands:
                swap_ids |= {int(card) for card in hand if type(card) is int}
        if swap_ids & unknown:
            presentation["hand_swap_cards"] = len(swap_ids & unknown)
        if engine._move_recorded is not None:
            try:
                recorded = {int(card) for card in engine._move_recorded[1]}
            except (TypeError, IndexError):
                recorded = set()
            if recorded & unknown:
                presentation["move_recorded"] = len(recorded & unknown)
        raw_public = 0
        for fact in state.public_surface.recent:
            payload = fact.payload
            if _extract_card_ids(payload, depth=0) & unknown:
                raw_public += 1
        diagnostics["presentation_hidden_refs"] = presentation
        diagnostics["raw_public_surface_hidden_ref_facts"] = raw_public
        diagnostics["after_sync"] = bool(after_sync)
    except Exception as error:  # noqa: BLE001 - 审计不能完成 ⇒ 整询问排除（fail-closed）
        reasons.add("audit_unclassified")
        diagnostics["audit_error"] = f"{type(error).__name__}: {error}"
    ordered = [reason for reason in VTEACHER_HIDDEN_EXCLUSION_REASONS if reason in reasons]
    return {"reasons": ordered, "diagnostics": diagnostics}


def vteacher_hidden_safety(
    engine: Any,
    query: Any,
    view: Any,
    *,
    prior_arranged: bool,
    pack_card_count: int | None = None,
) -> dict[str, Any]:
    """隐藏安全总判定（静态）：旧继承顶牌排除 + 新初始清单 + 内部引用审计（spec §3.3）。

    返回 ``{"ok", "reason", "reasons", "plan", "audit", "top_dependency"}``；``ok=False`` 时
    该询问整询问排除、不补抽（覆盖报告按原因计数）。``pack_card_count`` 缺省用斗地主牌包
    ``standard_ex_160`` 的张数（160）。不看任何续播胜负。
    """
    from ai_eval import director
    from sgs_train.ddz_fit import pilot2_top_dependency_reason

    reasons: list[str] = []
    diagnostics: dict[str, Any] = {}
    if pack_card_count is None:
        pack_card_count = len(_doudizhu_pack().deck.cards)
    state = engine.state
    top_declarations: Any = None
    try:
        declared = director.top_dependency_declarations(state)
        top_declarations = {
            str(key): [str(item) for item in values]
            for key, values in sorted(declared.items())
        }
    except Exception as error:  # noqa: BLE001
        top_declarations = {"__error__": [f"{type(error).__name__}: {error}"]}
    old_reason = pilot2_top_dependency_reason(
        kind=str(getattr(query, "kind", "")),
        cause=getattr(query, "cause", None),
        revealed=bool(getattr(query, "revealed", ()) or ()),
        prior_arranged=bool(prior_arranged),
        declarations=top_declarations,
    )
    if old_reason is not None:
        reasons.append(old_reason)
    public_top = False
    try:
        public_top = bool(
            director._deck_top_is_public(state) or director._query_reads_deck_top(query)
        )
    except Exception as error:  # noqa: BLE001
        diagnostics["public_top_probe_error"] = f"{type(error).__name__}: {error}"
        reasons.append("audit_unclassified")
    extra_deck_top: list[int] = []
    if public_top:
        view_top = [int(card.card_id) for card in (getattr(view, "deck_top", ()) or ())]
        state_deck = [int(card) for card in state.deck]
        if state_deck:
            if len(view_top) > len(state_deck):
                reasons.append("view_state_mismatch")
            elif state_deck[: len(view_top)] != view_top:
                reasons.append("view_state_mismatch")
            else:
                keep = max(len(view_top), 1)
                if keep > len(state_deck):
                    keep = len(state_deck)
                # 【舌剑】公开顶：根视角没暴露的顶牌按公开事实保留（hidden.md §5.2 方案 A）
                extra_deck_top = state_deck[len(view_top) : keep]
        diagnostics["public_top_overlay"] = [int(card) for card in extra_deck_top]
    plan: dict[str, Any] | None = None
    try:
        plan = vteacher_hidden_plan(
            view, pack_card_count=pack_card_count, extra_deck_top=extra_deck_top
        )
    except VTeacherHiddenExclusion as error:
        reasons.append(error.reason)
    if plan is not None:
        layout_problem = vteacher_state_layout_problem(
            engine, view, pack_card_count=pack_card_count
        )
        if layout_problem is not None:
            reasons.append(layout_problem)
        else:
            audit = vteacher_state_hidden_audit(engine, view, plan)
            reasons.extend(audit["reasons"])
            diagnostics.update(audit["diagnostics"])
    ordered: list[str] = []
    for reason in VTEACHER_HIDDEN_EXCLUSION_REASONS:
        if reason in reasons and reason not in ordered:
            ordered.append(reason)
    diagnostics["top_dependency_declarations"] = top_declarations
    diagnostics["public_top_known"] = public_top
    return {
        "ok": not ordered,
        "reason": ordered[0] if ordered else None,
        "reasons": ordered,
        "plan": plan,
        "audit": diagnostics,
        "top_dependency": top_declarations,
        "pack_card_count": pack_card_count,
    }


# ---------------------------------------------------------------------------
# 离线分支器（票 02：前缀重放 / 短推演 / 终局续播；不改引擎）
# ---------------------------------------------------------------------------

_TEACHER_PACK: Any = None
_FROZEN_V16_CLASS: Any = None


def _doudizhu_pack() -> Any:
    """斗地主产品牌包（``standard_ex_160``；进程内只加载一次，worker fork 继承）。"""
    global _TEACHER_PACK
    if _TEACHER_PACK is None:
        from ai_eval.doudizhu import DECK_PROFILE
        from sgs.data import load_content_pack

        _TEACHER_PACK = load_content_pack(deck_profile=DECK_PROFILE)
    return _TEACHER_PACK


def _frozen_v16_class() -> Any:
    """冻结 ``ai-v16`` 的玩家类（``load_version("ai-v16").player_class``；缓存）。"""
    global _FROZEN_V16_CLASS
    if _FROZEN_V16_CLASS is None:
        from ai_eval.versions import load_version

        _FROZEN_V16_CLASS = load_version("ai-v16").player_class
    return _FROZEN_V16_CLASS


def vteacher_role_stratum(view: Any, seat: int) -> str:
    """三身份层（``landlord`` / ``farmer_first`` / ``farmer_second``；与旧 pilot2 同义）。

    地主 = ``identity == ENEMY`` 的唯一座位；农民按从地主起的一圈座位序（含地主）取
    第一位农民为 ``farmer_first``、另一位为 ``farmer_second``（复用
    ``sgs.agents.features._correction_ring``，不另写座位环规则）。
    """
    from sgs.agents import features
    from sgs.data import Identity

    actor = _strict_int(seat, "seat")
    if not 0 <= actor < len(view.players):
        raise ValueError(f"seat 越界：{actor}")
    landlord = next(
        (int(player.seat) for player in view.players if player.identity is Identity.ENEMY),
        None,
    )
    if landlord is None:
        raise ValueError("斗地主视角里找不到地主（identity == ENEMY）")
    if actor == landlord:
        return "landlord"
    ring = features._correction_ring(view, landlord)
    farmers = [index for index in ring if view.players[index].identity is Identity.ALLY]
    if farmers and farmers[0] == actor:
        return "farmer_first"
    return "farmer_second"


def _root_side_and_seats(view: Any, seat: int) -> dict[str, Any]:
    """根阵营 / 两侧全座（只读根视角的公开身份；不依赖 V 读数是否成功）。"""
    from sgs.data import Identity

    actor_seat = _strict_int(seat, "seat")
    actor = view.players[actor_seat].identity
    if actor is Identity.ENEMY:
        side, camp = "enemy", "landlord"
    elif actor is Identity.ALLY:
        side, camp = "ally", "farmer"
    else:
        side, camp = None, None
    seats_by_side: dict[str, tuple[int, ...]] = {
        "ally": tuple(
            int(player.seat) for player in view.players if player.identity is Identity.ALLY
        ),
        "enemy": tuple(
            int(player.seat) for player in view.players if player.identity is Identity.ENEMY
        ),
    }
    return {
        "root_seat": actor_seat,
        "root_side": side,
        "root_camp": camp,
        "seats_by_side": seats_by_side,
    }


def _validated_candidates(query: Any, expected_candidates: Sequence[str]) -> tuple[tuple[Any, ...], list[str]]:
    """从根询问重建协议候选表（``heuristic._candidates``）并逐项对照冻结清单。"""
    from ai_eval.director import canonical_action
    from sgs.agents import heuristic

    try:
        actions = tuple(heuristic._candidates(query))
        texts = [canonical_action(action) for action in actions]
    except Exception as error:  # noqa: BLE001 - 候选重建失败 = 数据错误
        raise VTeacherDataError(
            "state_mismatch", f"heuristic._candidates 失败：{type(error).__name__}: {error}"
        ) from error
    expected = [str(item) for item in expected_candidates]
    if texts != expected:
        raise VTeacherDataError(
            "state_mismatch",
            f"候选表与冻结清单不同（seq={getattr(query, 'seq', '?')}）："
            f"实际 {len(texts)} 条 / 期望 {len(expected)} 条；"
            f"首个差异 {next((i for i, (a, b) in enumerate(zip(texts, expected)) if a != b), '长度')}",
        )
    return actions, texts


def vteacher_replay_prefix(
    *,
    seed: int | str,
    seq: int,
    seat: int,
    player_class: Any | None = None,
    max_prefix_steps: int = 1_000_000,
) -> dict[str, Any]:
    """从 ``seed`` 重放到 ``seq`` 那一问并停在 ``engine.pending``（只读重放；不注入）。

    前缀参与者用**冻结 v16** + 原 ``ai_stream(seed, seat)``；``stop_when`` 在目标询问出现
    的那一步后返回 True（只读），因此不会应答目标询问。返回引擎 / 目标 Query / 复用的
    前缀参与者（``inner_players``）/ ``prior_arranged`` / 前缀步数与询问数。
    捕获不了目标询问（终局 / seq 跳过 / 座位或 kind 不符）⇒ :class:`VTeacherDataError`。
    """
    from ai_eval.doudizhu import doudizhu_spec
    from sgs.engine import Engine, ai_stream

    deal_seed = vteacher_seed_int(seed)
    target_seq = _strict_int(seq, "seq")
    target_seat = _strict_int(seat, "seat")
    if target_seq < 0:
        raise ValueError(f"seq 必须是非负整数：{target_seq}")
    cap = _strict_int(max_prefix_steps, "max_prefix_steps")
    if cap <= 0:
        raise ValueError(f"max_prefix_steps 必须为正：{cap}")
    cls = player_class or _frozen_v16_class()
    spec = doudizhu_spec(deal_seed)
    engine = Engine.new_game(
        seed=spec.seed,
        rule_config=spec.rule_config,
        pack=_doudizhu_pack(),
        heroes=spec.heroes,
        hero_pool=spec.hero_pool,
        journal=False,
    )
    inner_players = [cls(ai_stream(deal_seed, inner_seat)) for inner_seat in range(3)]
    tracker = {"steps": 0, "asks": 0, "prior_arranged": False}

    class _Prefix:
        def __init__(self, inner_seat: int) -> None:
            self._seat = inner_seat

        def respond(self, query: Any) -> Any:
            tracker["asks"] += 1
            if str(getattr(query, "kind", "")) == "ARRANGE":
                tracker["prior_arranged"] = True
            return inner_players[self._seat].respond(query)

    def _stop() -> bool:
        tracker["steps"] += 1
        if tracker["steps"] > cap:
            raise VTeacherDataError(
                "branch_incomplete", f"前缀重放超过步数保险线 {cap}（seed={deal_seed}）"
            )
        pending = engine.pending
        if pending is not None:
            pending_seq = int(pending.seq)
            if pending_seq == target_seq:
                return True
            if pending_seq > target_seq:
                raise VTeacherDataError(
                    "state_mismatch",
                    f"目标 seq={target_seq} 被跳过（重放到 seq={pending_seq}）",
                )
        return False

    engine.run([_Prefix(inner_seat) for inner_seat in range(3)], stop_when=_stop)
    pending = engine.pending
    if pending is None or int(pending.seq) != target_seq:
        raise VTeacherDataError(
            "state_mismatch",
            f"前缀重放没有停在 seq={target_seq}（pending={None if pending is None else pending.seq}）",
        )
    if int(pending.actor) != target_seat:
        raise VTeacherDataError(
            "state_mismatch",
            f"seq={target_seq} 的询问属于座位 {pending.actor}，不是 {target_seat}",
        )
    if str(pending.kind) != "PLAY_PHASE":
        raise VTeacherDataError(
            "state_mismatch",
            f"seq={target_seq} 的询问 kind={pending.kind}，不是 PLAY_PHASE",
        )
    return {
        "engine": engine,
        "query": pending,
        "inner_players": inner_players,
        "prior_arranged": bool(tracker["prior_arranged"]),
        "prefix_steps": int(tracker["steps"]),
        "prefix_asks": int(tracker["asks"]) + 1,
    }


def _reset_engine_streams(engine: Any, research_engine_seed: int) -> None:
    """按 ``engine`` 研究种子重置分叉后的引擎随机流（spec §3.3 / §4.3）。

    引擎的六条随机流：``_shuffle``（洗牌 / 重洗）、``_select``（隐藏槽乱序）、懒取
    ``_hero_cards`` / ``_deck_search`` / ``_random_discard`` / ``_random_skill``。
    重置方式：``_seed`` 指向研究种子（懒取流据此派生），``_shuffle`` / ``_select`` 重新
    从同名子流派生，四个懒取槽清空（首次使用时按新 ``_seed`` 重新派生）。原局 seed 只在
    前缀重放中使用；注入之后引擎内部随机性只由研究种子决定。
    """
    from sgs.engine import RandomSource

    seed = _strict_int(research_engine_seed, "research_engine_seed")
    engine._seed = seed
    engine._shuffle = RandomSource(seed).substream("shuffle")
    engine._select = RandomSource(seed).substream("select")
    engine._hero_cards = None
    engine._deck_search = None
    engine._random_discard = None
    engine._random_skill = None


def _short_branch_classify(
    *,
    engine: Any,
    root_seat: int,
    root_side: str | None,
    root_v: float | None,
    root_failure_reason: str | None,
    seats_by_side: Mapping[str, Sequence[int]],
    root_turn_seq: int,
    root_round: int,
    root_turn_extra: bool,
    hit: bool,
    dirty: bool,
    dirty_problems: Sequence[str],
    limit_kind: str | None,
) -> dict[str, Any]:
    """短推演分支收尾后的只读分类（終局 / 边界 / 回退；spec §3.2 / §5.2）。"""
    from sgs.state import project

    state = engine.state
    flags: dict[str, Any] = {}
    try:
        flags = vteacher_boundary_flags(
            engine,
            root_turn_seq=root_turn_seq,
            root_round=root_round,
            root_turn_extra=root_turn_extra,
            root_seat=root_seat,
        )
    except Exception:  # noqa: BLE001 - 边界组成是诊断；分类仍 fail-closed
        flags = {}
    result: dict[str, Any] = {
        "kind": "fallback",
        "reason": None,
        "u": None,
        "u0": None,
        "u0_reason": None,
        "v": None,
        "readout": None,
        "terminal": None,
        "direct_terminal": False,
        "boundary_hit": bool(hit),
        "boundary_dirty": bool(dirty),
        "dirty_problems": list(dirty_problems),
        "limit_exceeded": bool(limit_kind),
        "root_actor_dead": False,
        "camp_extinct_unfinished": False,
        "flags": flags,
    }
    root_alive = bool(state.player(root_seat).alive) if 0 <= root_seat < len(state.players) else None
    alive_seats = [int(player.seat) for player in state.players if player.alive]
    if limit_kind:
        result["reason"] = "limit_exceeded"
        result["limit_kind"] = limit_kind
        result["u0"] = root_v
        result["u0_reason"] = root_failure_reason if root_v is None else None
        return result
    if engine.finished:
        result["direct_terminal"] = True
        try:
            terminal = vteacher_terminal_outcome(
                engine.pending_outcome,
                root_side=root_side or "",
                seats_by_side=seats_by_side,
            )
        except VTeacherDataError:
            raise
        except VTeacherReadoutFailure as error:
            result["reason"] = error.reason
            result["u0"] = None
            result["u0_reason"] = error.reason
            return result
        result["terminal"] = terminal
        if terminal["kind"] == "fallback":  # 合法平局 / 无胜方：C 与 C0 都回退（不记 0）
            result["reason"] = terminal["reason"]
            result["u0_reason"] = terminal["reason"]
            return result
        result["kind"] = "terminal"
        result["u"] = terminal["u"]
        result["u0"] = terminal["u"]
        return result
    if hit:
        if root_alive is False:
            result["root_actor_dead"] = True
            result["reason"] = "root_actor_dead"
            result["u0_reason"] = "root_actor_dead"
            return result
        camp = seats_by_side.get(root_side or "", ())
        if camp and not any(int(seat) in alive_seats for seat in camp):
            result["camp_extinct_unfinished"] = True
            result["reason"] = "camp_extinct_unfinished"
            result["u0"] = root_v
            result["u0_reason"] = root_failure_reason if root_v is None else None
            return result
        try:
            boundary_view = project(
                state, root_seat, concealed_processing=engine.processing_concealed
            )
            reading = vteacher_root_reading(boundary_view, root_seat)
        except VTeacherReadoutFailure as error:
            result["reason"] = error.reason
            result["u0"] = root_v
            result["u0_reason"] = root_failure_reason if root_v is None else None
            return result
        result["kind"] = "boundary"
        result["u"] = reading["v"]
        result["v"] = reading["v"]
        result["readout"] = reading
        result["u0"] = root_v
        result["u0_reason"] = root_failure_reason if root_v is None else None
        return result
    if dirty:
        result["reason"] = "boundary_dirty"
        result["u0"] = root_v
        result["u0_reason"] = root_failure_reason if root_v is None else None
        return result
    raise VTeacherDataError(
        "branch_incomplete", "短推演 run 返回但既非终局、也非观测点 / 超限 / 边界脏"
    )


def vteacher_short_branch(
    *,
    seed: int | str,
    seq: int,
    seat: int,
    action_text: str,
    expected_candidates: Sequence[str],
    action_label: str = "A",
    role: str | None = None,
    research_slot_no: int | None = None,
    j: int | None = None,
    sample_hidden: bool = True,
    player_class: Any | None = None,
    step_limit: int | None = VTEACHER_MAX_STEPS,
    ask_limit: int | None = VTEACHER_MAX_ASKS,
    pack_card_count: int | None = None,
) -> dict[str, Any]:
    """跑一条短推演分支：前缀重放 →（可选）可能局面采样 / 写回 / 回证 → 注入 → 到回合收尾。

    - ``sample_hidden=True``（票 03 短推演 / 成本试算）：要求 ``research_slot_no`` / ``j``；
      隐藏采样用 ``research_seed("hidden", slot_no, j)``，注入后三座位 AI 用
      ``ai_stream(research_seed("ai", slot_no, j), seat)``，引擎流按
      ``research_seed("engine", slot_no, j)`` 重置；采样后从**实际状态**重建候选并回证
      ``project`` 快照，不一致 ⇒ :class:`VTeacherHiddenExclusion`；
    - ``sample_hidden=False``（旧批边界组成审计）：用真实隐藏状态与**前缀原 AI 流**续跑
      （不读可能局面、不做研究采样），只观察边界 / 终局；
    - 上限只约束**注入之后的短推演段**（前缀重放另记 ``prefix_steps`` / ``prefix_asks``、
      注入询问另记 ``injected_ask=1``）；超限 ⇒ ``limit_exceeded`` 回退（不把超限当平局）；
    - **首次 ``_turn_pc == 0`` 即决断**：干净 ⇒ 命中；不干净 ⇒ ``boundary_dirty`` 立即中止，
      不等下一回合（反例见 `obs.md` §1.5）。
    """
    from ai_eval import director
    from sgs.engine import ai_stream, RandomSource

    if sample_hidden:
        if research_slot_no is None or j is None:
            raise ValueError("sample_hidden=True 必须给 research_slot_no 与 j")
        research_slot = _bounded_int(
            research_slot_no, "research_slot_no", low=0, high=VTEACHER_SLOT_TOTAL - 1
        )
        sample_j = _bounded_int(j, "j", low=0, high=VTEACHER_SHORT_SAMPLES - 1)
    else:
        if research_slot_no is not None or j is not None:
            raise ValueError("sample_hidden=False 时 research_slot_no / j 必须为 None")
        research_slot = None
        sample_j = None
    if step_limit is not None:
        step_limit = _strict_int(step_limit, "step_limit")
        if step_limit <= 0:
            raise ValueError(f"step_limit 必须为正：{step_limit}")
    if ask_limit is not None:
        ask_limit = _strict_int(ask_limit, "ask_limit")
        if ask_limit < 0:
            raise ValueError(f"ask_limit 不能为负：{ask_limit}")

    import time

    t_start = time.perf_counter()
    prefix = vteacher_replay_prefix(
        seed=seed,
        seq=seq,
        seat=seat,
        player_class=player_class,
    )
    t_prefix = time.perf_counter()
    engine = prefix["engine"]
    query = prefix["query"]
    actions, texts = _validated_candidates(query, expected_candidates)
    action_text = str(action_text)
    if action_text not in texts:
        raise VTeacherDataError(
            "state_mismatch", f"注入动作不在冻结候选表里：{action_text[:120]}"
        )
    action_index = texts.index(action_text)
    original_action = actions[action_index]
    from sgs.state import project

    root_view = project(engine.state, seat, concealed_processing=engine.processing_concealed)
    root_info = _root_side_and_seats(root_view, seat)
    root_side = root_info["root_side"]
    seats_by_side = root_info["seats_by_side"]
    root_failure_reason: str | None = None
    root_v: float | None = None
    try:
        root_reading = vteacher_root_reading(root_view, seat)
        root_v = root_reading["v"]
    except VTeacherReadoutFailure as error:
        root_failure_reason = error.reason
    if role is None:
        try:
            role = vteacher_role_stratum(root_view, seat)
        except Exception:  # noqa: BLE001 - role 是报告字段；不阻断分类
            role = None

    post_inner: list[Any]
    t_hidden_start = time.perf_counter()
    t_safety = t_hidden_start
    t_sync = t_hidden_start
    t_readback = t_hidden_start
    if sample_hidden:
        safety = vteacher_hidden_safety(
            engine,
            query,
            root_view,
            prior_arranged=prefix["prior_arranged"],
            pack_card_count=pack_card_count,
        )
        t_safety = time.perf_counter()
        if not safety["ok"]:
            raise VTeacherHiddenExclusion(
                str(safety["reason"]), f"隐藏安全排除（{safety['reasons']}）"
            )
        plan = safety["plan"]
        assert plan is not None
        unknown = set(int(card) for card in plan["unknown"])
        candidate_cards: set[int] = set()
        for action in actions:
            candidate_cards |= _extract_card_ids(action, depth=0)
        if candidate_cards & unknown:
            raise VTeacherHiddenExclusion(
                "candidate_or_history_leak",
                f"候选动作引用了隐藏牌 id：{sorted(candidate_cards & unknown)[:8]}",
            )
        sampled = vteacher_sample_hidden(plan, slot_no=research_slot, j=sample_j)
        vteacher_hidden_sync(engine, plan, sampled, view=root_view)
        t_sync = time.perf_counter()
        view_after = project(
            engine.state, seat, concealed_processing=engine.processing_concealed
        )
        if vteacher_view_snapshot(view_after) != vteacher_view_snapshot(root_view):
            raise VTeacherHiddenExclusion(
                "sampling_mismatch", "写回采样后根视角与采样前不一致"
            )
        from sgs.state import QueryKind

        try:
            rebuilt = engine._build_query(
                QueryKind.PLAY_PHASE, seat, query.timing, int(query.seq)
            )
        except Exception as error:  # noqa: BLE001 - 实际状态重建失败 = 不可用
            raise VTeacherHiddenExclusion(
                "sampling_mismatch",
                f"从采样后实际状态重建询问失败：{type(error).__name__}: {error}",
            ) from error
        rebuilt_view = project(
            engine.state, seat, concealed_processing=engine.processing_concealed
        )
        if vteacher_view_snapshot(rebuilt.view) != vteacher_view_snapshot(rebuilt_view):
            raise VTeacherHiddenExclusion(
                "sampling_mismatch", "重建询问的视图与实际状态投影不一致"
            )
        rebuilt_actions, rebuilt_texts = _validated_candidates(rebuilt, expected_candidates)
        try:
            injected_action = director.match_injected_answer(rebuilt, original_action)
        except Exception as error:  # noqa: BLE001 - A/B 在实际状态不合法
            raise VTeacherHiddenExclusion(
                "sampling_mismatch",
                f"注入动作在采样后实际状态不合法：{type(error).__name__}: {error}",
            ) from error
        del rebuilt_actions, rebuilt_texts
        engine_seed = vteacher_research_seed("engine", research_slot, sample_j)
        ai_seed = vteacher_research_seed("ai", research_slot, sample_j)
        _reset_engine_streams(engine, engine_seed)
        post_inner = [
            (player_class or _frozen_v16_class())(ai_stream(ai_seed, inner_seat))
            for inner_seat in range(3)
        ]
        t_readback = time.perf_counter()
    else:
        injected_action = original_action
        post_inner = list(prefix["inner_players"])

    root_turn_seq = int(engine.state.turn_seq)
    root_round = int(engine.state.round)
    root_turn_extra = bool(engine.state.turn_extra)
    t_rollout_start = time.perf_counter()
    try:
        engine.submit(injected_action)
    except Exception as error:  # noqa: BLE001 - 注入被拒 = 数据错误
        raise VTeacherDataError(
            "illegal_action", f"注入动作被引擎拒绝：{type(error).__name__}: {error}"
        ) from error

    post_asks = 0

    class _Post:
        def __init__(self, inner_seat: int) -> None:
            self._seat = inner_seat

        def respond(self, post_query: Any) -> Any:
            nonlocal post_asks
            post_asks += 1
            return post_inner[self._seat].respond(post_query)

    observer = VTeacherTurnEndObserver(
        engine,
        root_turn_seq=root_turn_seq,
        step_limit=step_limit,
        ask_limit=ask_limit,
        ask_count=lambda: post_asks,
    )
    try:
        engine.run([_Post(inner_seat) for inner_seat in range(3)], stop_when=observer)
    except VTeacherDataError:
        raise
    except Exception as error:  # noqa: BLE001 - 分支未完成 / 引擎异常 = 数据错误
        raise VTeacherDataError(
            "branch_incomplete", f"短推演异常：{type(error).__name__}: {error}"
        ) from error

    classification = _short_branch_classify(
        engine=engine,
        root_seat=seat,
        root_side=root_side,
        root_v=root_v,
        root_failure_reason=root_failure_reason,
        seats_by_side=seats_by_side,
        root_turn_seq=root_turn_seq,
        root_round=root_round,
        root_turn_extra=root_turn_extra,
        hit=observer.hit,
        dirty=observer.dirty,
        dirty_problems=observer.dirty_problems,
        limit_kind=observer.limit_kind,
    )
    t_end = time.perf_counter()
    return {
        **classification,
        "seed": vteacher_seed_int(seed),
        "seq": int(seq),
        "seat": _strict_int(seat, "seat"),
        "role": role,
        "slot": action_label,
        "action": action_text,
        "action_index": action_index,
        "j": sample_j,
        "sample_hidden": bool(sample_hidden),
        "timings": {
            "prefix_replay": round(t_prefix - t_start, 6),
            "hidden_safety": round(t_safety - t_hidden_start, 6),
            "hidden_sync": round(t_sync - t_safety, 6),
            "readback": round(t_readback - t_sync, 6),
            "short_rollout": round(t_end - t_rollout_start, 6),
            "total": round(t_end - t_start, 6),
        },
        "root_side": root_side,
        "root_camp": root_info["root_camp"],
        "root_v": root_v,
        "root_reading_failure": root_failure_reason,
        "prefix_steps": prefix["prefix_steps"],
        "prefix_asks": prefix["prefix_asks"],
        "injected_ask": 1,
        "steps": observer.steps,
        "asks": post_asks,
    }


def vteacher_short_rollout_point(
    *,
    slot_no: int,
    seed: int | str,
    seq: int,
    seat: int,
    expected_candidates: Sequence[str],
    action_a: str,
    action_b: str,
    role: str | None = None,
    player_class: Any | None = None,
    step_limit: int | None = VTEACHER_MAX_STEPS,
    ask_limit: int | None = VTEACHER_MAX_ASKS,
) -> dict[str, Any]:
    """一个点的完整短推演：``j=0…7`` × ``A / B`` = 16 支，输出 C / C0 / 回退（spec §5）。

    - 每点固定 ``A``（冻结实动）与 ``B``（冻结挑战），``A != B``；8 个独立可能局面
      ``j`` 由 ``research_seed("hidden", slot_no, j)`` 生成；A / B 共用同 j 可能局面与同一
      研究 AI / 引擎流**初态**、各自 fresh 发生器；
    - ``d[j] = U(B,j) − U(A,j)``、``d0[j] = U0(B,j) − U0(A,j)``；前 4 / 后 4 两半均值各自
      严格 ``> 1e-9`` 才换 B；``root_actor_dead`` ⇒ C 与 C0 都保留 A，仍入 192；
    - 合法不可读 ⇒ C 整点回退 A、记原因；C0 按自身 U0 可读性单独决定（同样规则）；
      正常策略性保留 A **不**记回退；数据错误 / 隐藏排除直接抛出（不静默）；
    - 上限只约束注入后的短推演段；前缀重放与注入询问另记（``injected_ask=1``）。
    """
    slot = _bounded_int(slot_no, "slot_no", low=0, high=VTEACHER_SLOT_TOTAL - 1)
    deal = vteacher_seed_int(seed)
    target_seq = _strict_int(seq, "seq")
    target_seat = _strict_int(seat, "seat")
    a_text, b_text = str(action_a), str(action_b)
    if a_text == b_text:
        raise ValueError("A 与 B 必须不同（冻结清单要求 A != B）")
    expected = [str(item) for item in expected_candidates]
    if a_text not in expected or b_text not in expected:
        raise ValueError("A / B 必须都在冻结候选表里")
    branches: list[dict[str, Any]] = []
    for sample_j in range(VTEACHER_SHORT_SAMPLES):
        for label, text in (("A", a_text), ("B", b_text)):
            branch = vteacher_short_branch(
                seed=deal,
                seq=target_seq,
                seat=target_seat,
                action_text=text,
                expected_candidates=expected,
                action_label=label,
                role=role,
                research_slot_no=slot,
                j=sample_j,
                sample_hidden=True,
                player_class=player_class,
                step_limit=step_limit,
                ask_limit=ask_limit,
            )
            branches.append(branch)
    role_value = role
    if role_value is None:
        role_value = next(
            (branch["role"] for branch in branches if branch.get("role") is not None), None
        )
    if role_value is None or role_value not in VTEACHER_ROLES:
        raise VTeacherDataError("state_mismatch", f"无法确定点 {slot} 的身份层：{role_value!r}")
    root_actor_dead = any(bool(branch["root_actor_dead"]) for branch in branches)

    pairs: dict[int, dict[str, dict[str, Any]]] = {}
    for branch in branches:
        pairs.setdefault(int(branch["j"]), {})[str(branch["slot"])] = branch
    deltas: list[float | None] = []
    deltas0: list[float | None] = []
    for sample_j in range(VTEACHER_SHORT_SAMPLES):
        pair = pairs.get(sample_j, {})
        a_branch = pair.get("A")
        b_branch = pair.get("B")
        if a_branch is None or b_branch is None:
            raise VTeacherDataError(
                "pair_missing", f"点 {slot} j={sample_j} 缺 A / B 配对分支"
            )
        if a_branch["u"] is None or b_branch["u"] is None:
            deltas.append(None)
        else:
            deltas.append(float(b_branch["u"]) - float(a_branch["u"]))
        if a_branch["u0"] is None or b_branch["u0"] is None:
            deltas0.append(None)
        else:
            deltas0.append(float(b_branch["u0"]) - float(a_branch["u0"]))

    c_reasons: set[str] = set()
    c0_reasons: set[str] = set()
    for branch in branches:
        if branch["u"] is None:
            reason = branch.get("reason")
            if not reason:
                raise VTeacherDataError(
                    "branch_incomplete", f"点 {slot} 分支缺 U 且无回退原因"
                )
            c_reasons.add(str(reason))
        if branch["u0"] is None:
            reason = branch.get("u0_reason")
            if not reason:
                raise VTeacherDataError(
                    "branch_incomplete", f"点 {slot} 分支缺 U0 且无回退原因"
                )
            c0_reasons.add(str(reason))
    if root_actor_dead:
        c_reasons.add("root_actor_dead")
        c0_reasons.add("root_actor_dead")

    def _ordered(reasons: set[str]) -> list[str]:
        unknown = [reason for reason in reasons if reason not in VTEACHER_FALLBACK_REASONS]
        if unknown:
            raise VTeacherDataError("validation_failed", f"未知回退原因：{unknown}")
        return [reason for reason in VTEACHER_FALLBACK_REASONS if reason in reasons]

    c_reasons_list = _ordered(c_reasons)
    c0_reasons_list = _ordered(c0_reasons)
    c_choice: dict[str, Any] | None = None
    c0_choice: dict[str, Any] | None = None
    if root_actor_dead:
        choice_c = "A"
        choice_c0 = "A"
    else:
        if all(value is not None for value in deltas):
            c_choice = vteacher_choose([float(value) for value in deltas])
            choice_c = c_choice["choice"]
        else:
            choice_c = "A"
        if all(value is not None for value in deltas0):
            c0_choice = vteacher_choose([float(value) for value in deltas0])
            choice_c0 = c0_choice["choice"]
        else:
            choice_c0 = "A"
    # 数据错误：若某分支标记了非回退类原因（不应发生），fail-closed
    for branch in branches:
        for reason in (branch.get("reason"), branch.get("u0_reason")):
            if reason is not None and reason not in VTEACHER_FALLBACK_REASONS:
                raise VTeacherDataError("validation_failed", f"未知回退原因：{reason}")
    return {
        "slot_no": slot,
        "seed": deal,
        "seq": target_seq,
        "seat": target_seat,
        "role": role_value,
        "A": {"action": a_text, "index": expected.index(a_text)},
        "B": {"action": b_text, "index": expected.index(b_text)},
        "root_side": branches[0].get("root_side"),
        "root_camp": branches[0].get("root_camp"),
        "root_v": branches[0].get("root_v"),
        "root_reading_failure": branches[0].get("root_reading_failure"),
        "d": deltas,
        "d0": deltas0,
        "C": choice_c,
        "C0": choice_c0,
        "C_choice": c_choice,
        "C0_choice": c0_choice,
        "C_raw": None if c_choice is None else c_choice["choice"],
        "C0_raw": None if c0_choice is None else c0_choice["choice"],
        "root_actor_dead": root_actor_dead,
        "fallback_reasons": c_reasons_list,
        "c0_fallback_reasons": c0_reasons_list,
        "forced_a": root_actor_dead,
        "branches": branches,
        "branches_count": len(branches),
        "max_steps": max(int(branch["steps"]) for branch in branches),
        "max_asks": max(int(branch["asks"]) for branch in branches),
        "max_prefix_steps": max(int(branch["prefix_steps"]) for branch in branches),
        "max_prefix_asks": max(int(branch["prefix_asks"]) for branch in branches),
    }


def vteacher_review_branch(
    *,
    seed: int | str,
    seq: int,
    seat: int,
    action_text: str,
    expected_candidates: Sequence[str],
    r: int,
    action_label: str = "A",
    role: str | None = None,
    player_class: Any | None = None,
    step_limit: int | None = None,
    ask_limit: int | None = None,
) -> dict[str, Any]:
    """跑一条终局复核分支：真实隐藏状态 + 新域续播 ``vteacher_review:<seq>:<r>``（spec §3.4 / §6.1）。

    ``r ∈ 500…515``；与旧 ``qeval_gold`` 域分开。注入 A/B 后：牌堆后缀按
    ``continuation_keep_prefix`` 保留公开顶牌、用 ``resample_deck`` 重排；三座位 AI 换
    ``ai_stream(vteacher_review_continuation_seed(seed, seq, r), seat)``；引擎其余子流仍按
    原 `seed`（与旧导演同一语义）。跑至终局；``won`` 为 ``True/False``，合法平局（draw）为
    ``None``（不计作负局）；未终局 / 丢标签 / 非法动作 ⇒ :class:`VTeacherDataError`。
    """
    from ai_eval import director
    from sgs.engine import ai_stream

    deal = vteacher_seed_int(seed)
    target_seq = _strict_int(seq, "seq")
    target_seat = _strict_int(seat, "seat")
    sample_r = _strict_int(r, "r")
    if sample_r not in VTEACHER_REVIEW_CONTINUATIONS:
        raise ValueError(
            f"复核 r 必须在 {VTEACHER_REVIEW_CONTINUATIONS[0]}…"
            f"{VTEACHER_REVIEW_CONTINUATIONS[-1]}：{sample_r!r}"
        )
    text = str(action_text)
    expected = [str(item) for item in expected_candidates]
    if text not in expected:
        raise ValueError(f"复核动作不在冻结候选表里：{text[:120]}")
    import time

    t_start = time.perf_counter()
    prefix = vteacher_replay_prefix(
        seed=deal, seq=target_seq, seat=target_seat, player_class=player_class
    )
    t_prefix = time.perf_counter()
    engine = prefix["engine"]
    query = prefix["query"]
    actions, texts = _validated_candidates(query, expected)
    original_action = actions[texts.index(text)]
    from sgs.state import project

    root_view = project(engine.state, target_seat, concealed_processing=engine.processing_concealed)
    root_info = _root_side_and_seats(root_view, target_seat)
    root_side = root_info["root_side"]
    seats_by_side = root_info["seats_by_side"]
    if role is None:
        try:
            role = vteacher_role_stratum(root_view, target_seat)
        except Exception:  # noqa: BLE001
            role = None
    continuation_seed = vteacher_review_continuation_seed(deal, target_seq, sample_r)
    keep = int(director.continuation_keep_prefix(engine.state, query))
    engine.state.deck[:] = director.resample_deck(
        engine.state.deck, continuation_seed, keep=keep
    )
    cls = player_class or _frozen_v16_class()
    post_inner = [cls(ai_stream(continuation_seed, inner_seat)) for inner_seat in range(3)]
    t_rollout = time.perf_counter()
    try:
        engine.submit(original_action)
    except Exception as error:  # noqa: BLE001
        raise VTeacherDataError(
            "illegal_action", f"复核注入被拒绝：{type(error).__name__}: {error}"
        ) from error
    post_asks = 0
    post_steps = 0

    class _Post:
        def __init__(self, inner_seat: int) -> None:
            self._seat = inner_seat

        def respond(self, post_query: Any) -> Any:
            nonlocal post_asks
            post_asks += 1
            return post_inner[self._seat].respond(post_query)

    def _observe() -> bool:
        nonlocal post_steps
        post_steps += 1
        if step_limit is not None and post_steps > step_limit:
            raise VTeacherDataError("branch_incomplete", f"复核分支超过步数上限 {step_limit}")
        if engine.pending is not None and ask_limit is not None and post_asks >= ask_limit:
            raise VTeacherDataError("branch_incomplete", f"复核分支超过询问上限 {ask_limit}")
        return False

    try:
        engine.run([_Post(inner_seat) for inner_seat in range(3)], stop_when=_observe)
    except VTeacherDataError:
        raise
    except Exception as error:  # noqa: BLE001
        raise VTeacherDataError(
            "branch_incomplete", f"复核分支异常：{type(error).__name__}: {error}"
        ) from error
    if engine.finished is not True:
        raise VTeacherDataError("branch_incomplete", "复核分支未终局")
    try:
        terminal = vteacher_terminal_outcome(
            engine.pending_outcome,
            root_side=root_side or "",
            seats_by_side=seats_by_side,
        )
    except VTeacherReadoutFailure as error:
        raise VTeacherDataError("missing_terminal_label", str(error)) from error
    if terminal["kind"] == "fallback":  # 合法平局：不是负局，不计独赢
        won: bool | None = None
        outcome_text = "draw"
        draw_reason = terminal.get("draw_reason")
    else:
        won = bool(terminal["won"])
        outcome_text = "winner"
        draw_reason = None
    t_end = time.perf_counter()
    return {
        "seed": deal,
        "seq": target_seq,
        "seat": target_seat,
        "role": role,
        "r": sample_r,
        "slot": action_label,
        "action": text,
        "action_index": expected.index(text),
        "won": won,
        "outcome": outcome_text,
        "draw_reason": draw_reason,
        "terminal": terminal,
        "root_side": root_side,
        "continuation_seed": continuation_seed,
        "continuation_keep": keep,
        "prefix_steps": prefix["prefix_steps"],
        "prefix_asks": prefix["prefix_asks"],
        "steps": post_steps,
        "asks": post_asks,
        "timings": {
            "prefix_replay": round(t_prefix - t_start, 6),
            "resample_readback": round(t_rollout - t_prefix, 6),
            "continuation": round(t_end - t_rollout, 6),
            "total": round(t_end - t_start, 6),
        },
    }


def vteacher_review_point(
    *,
    slot_no: int,
    seed: int | str,
    seq: int,
    seat: int,
    expected_candidates: Sequence[str],
    action_a: str,
    action_b: str,
    r_values: Sequence[int] = VTEACHER_REVIEW_CONTINUATIONS,
    role: str | None = None,
    player_class: Any | None = None,
) -> dict[str, Any]:
    """一个点的终局复核：``r=500…515`` × ``A / B`` = 32 支；输出 ``D_i = B 独赢 − A 独赢``。

    - 同点同 ``r`` 的 A / B 共用同一真隐藏状态、同一 resample / 同一续播种子；``D_i`` 是
      16 对里 B 独赢数 − A 独赢数（同胜同负 / 合法平局不计入 D，但保留）；
    - 16 / 16 完整配对才算合法；任何分支未完成 / 丢标签 / 非法动作 ⇒ 数据错误；
    - 不读旧 ``review.json`` 标签、不复用旧 r 域；``role`` 缺省从根视角推。
    """
    slot = _bounded_int(slot_no, "slot_no", low=0, high=VTEACHER_SLOT_TOTAL - 1)
    deal = vteacher_seed_int(seed)
    target_seq = _strict_int(seq, "seq")
    target_seat = _strict_int(seat, "seat")
    a_text, b_text = str(action_a), str(action_b)
    if a_text == b_text:
        raise ValueError("A 与 B 必须不同")
    expected = [str(item) for item in expected_candidates]
    if a_text not in expected or b_text not in expected:
        raise ValueError("A / B 必须都在冻结候选表里")
    r_list = [_strict_int(value, "r") for value in r_values]
    if not r_list or any(value not in VTEACHER_REVIEW_CONTINUATIONS for value in r_list):
        raise ValueError("r_values 必须是 500…515 的非空子集")
    if len(set(r_list)) != len(r_list):
        raise ValueError("r_values 有重复")
    rows: list[dict[str, Any]] = []
    for sample_r in r_list:
        for label, text in (("A", a_text), ("B", b_text)):
            rows.append(
                vteacher_review_branch(
                    seed=deal,
                    seq=target_seq,
                    seat=target_seat,
                    action_text=text,
                    expected_candidates=expected,
                    r=sample_r,
                    action_label=label,
                    role=role,
                    player_class=player_class,
                )
            )
    role_value = role
    if role_value is None:
        role_value = next((row["role"] for row in rows if row.get("role") is not None), None)
    if role_value is None or role_value not in VTEACHER_ROLES:
        raise VTeacherDataError("state_mismatch", f"无法确定点 {slot} 的身份层：{role_value!r}")
    by_r: dict[int, dict[str, dict[str, Any]]] = {}
    for row in rows:
        by_r.setdefault(int(row["r"]), {})[str(row["slot"])] = row
    wins_b = wins_a = same_win = same_loss = draws = 0
    both_draw = a_draw_only = b_draw_only = 0
    d_value = 0
    pair_rows: list[dict[str, Any]] = []

    def _won_of(row: Mapping[str, Any], label: str, sample_r: int) -> bool | None:
        """复核行的终局标签校验：缺失标签是数据错误；合法平局才允许 ``won=None``。"""
        if "won" not in row or "outcome" not in row:
            raise VTeacherDataError(
                "missing_terminal_label",
                f"点 {slot} r={sample_r} {label} 缺 won / outcome 终局标签",
            )
        won = row["won"]
        outcome = row["outcome"]
        if type(won) is bool and outcome == "winner":
            return won
        if won is None and outcome == "draw":
            return None
        raise VTeacherDataError(
            "missing_terminal_label",
            f"点 {slot} r={sample_r} {label} 终局标签不自洽：won={won!r} outcome={outcome!r}",
        )

    for sample_r in r_list:
        pair = by_r.get(sample_r, {})
        a_row = pair.get("A")
        b_row = pair.get("B")
        if a_row is None or b_row is None:
            raise VTeacherDataError("pair_missing", f"点 {slot} r={sample_r} 缺 A / B 配对")
        a_won = _won_of(a_row, "A", sample_r)
        b_won = _won_of(b_row, "B", sample_r)
        pair_d = 0
        draw_kind: str | None = None
        if a_won is None and b_won is None:
            draws += 1
            both_draw += 1
            draw_kind = "both"
        elif a_won is None:
            # 单边合法平局：保留配对、不贡献 D，单列 A 侧平局。
            draws += 1
            a_draw_only += 1
            draw_kind = "A_only"
        elif b_won is None:
            draws += 1
            b_draw_only += 1
            draw_kind = "B_only"
        elif a_won is True and b_won is False:
            wins_a += 1
            pair_d = -1
        elif a_won is False and b_won is True:
            wins_b += 1
            pair_d = 1
        elif a_won is True and b_won is True:
            same_win += 1
        else:  # a_won is False and b_won is False
            same_loss += 1
        d_value += pair_d
        pair_rows.append(
            {
                "r": sample_r,
                "A_won": a_won,
                "B_won": b_won,
                "A_outcome": a_row["outcome"],
                "B_outcome": b_row["outcome"],
                "draw_kind": draw_kind,
                "D": pair_d,
            }
        )
    pair_count = len(r_list)
    one_sided_draw = a_draw_only + b_draw_only
    return {
        "slot_no": slot,
        "seed": deal,
        "seq": target_seq,
        "seat": target_seat,
        "role": role_value,
        "A": {"action": a_text, "index": expected.index(a_text)},
        "B": {"action": b_text, "index": expected.index(b_text)},
        "r_values": r_list,
        "pairs": pair_count,
        "D": d_value,
        "W": wins_b,
        "L": wins_a,
        "same_win": same_win,
        "same_loss": same_loss,
        "draws": draws,
        "both_draw": both_draw,
        "a_draw_only": a_draw_only,
        "b_draw_only": b_draw_only,
        "one_sided_draw": one_sided_draw,
        "pairs_complete": pair_count == len(VTEACHER_REVIEW_CONTINUATIONS),
        "pair_rows": pair_rows,
        "rows": rows,
        "max_steps": max(int(row["steps"]) for row in rows),
        "max_asks": max(int(row["asks"]) for row in rows),
        "max_prefix_steps": max(int(row["prefix_steps"]) for row in rows),
        "max_prefix_asks": max(int(row["prefix_asks"]) for row in rows),
    }


# ---------------------------------------------------------------------------
# 隐藏同步：清表现层缓冲 + π 重映射 + 写回后审计（hidden.md §4.3 / §6）
# ---------------------------------------------------------------------------


def _slot_card_ids(engine: Any, plan: Mapping[str, Any]) -> list[int]:
    """按 ``plan["slots"]`` 顺序读出当前隐藏槽里的真实牌 id（仅驱动侧用于构造 π）。"""
    state = engine.state
    ids: list[int] = []
    for slot in plan["slots"]:
        zone = slot.get("zone")
        if zone == "hand":
            ids.append(int(state.players[int(slot["seat"])].hand[int(slot["index"])]))
        elif zone == "deck":
            ids.append(int(state.deck[int(slot["position"])]))
        else:  # pragma: no cover - plan 只产 hand / deck 槽
            raise ValueError(f"未知隐藏槽：{slot!r}")
    return ids


def _clear_presentation_buffers(engine: Any) -> None:
    """清空**只读表现层 / 陈旧缓冲**（规则 / AI / PlayerView 不读；Hidden §4.3 / §4.2 B）。

    只动表现缓冲，不动牌区；``_activation_frame`` 置 None（任何 ``SKILL_ACTIVATION`` 都会
    在发问时覆盖它，PLAY_PHASE 结构化校验传 ``frame=None``）；``_stage_causes`` /
    ``_stage_cause_by_card`` / ``_hand_swap_cards`` / 技能 / 伤害 / 卡牌事件等只增缓冲清空。
    """
    engine._activation_frame = None
    for name in (
        "_stage_causes",
        "_card_events",
        "_skill_activations",
        "_skill_target_hints",
        "_damage_events",
        "_damage_prevented_events",
        "_life_loss_events",
        "_card_notices",
    ):
        collection = getattr(engine, name, None)
        if isinstance(collection, list):
            collection.clear()
    by_card = getattr(engine, "_stage_cause_by_card", None)
    if isinstance(by_card, dict):
        by_card.clear()
    swap_cards = getattr(engine, "_hand_swap_cards", None)
    if isinstance(swap_cards, dict):
        swap_cards.clear()


def _remap_public_payload(payload: Any, mapping: Mapping[int, int], state: Any) -> Any:
    """把 ``public_surface`` 单条载荷里的隐藏牌 id 按 π 重映射（hidden.md §6）。

    只允许投影时会被裁掉 / 隐藏的字段：``CardMoveRecord.cards``、``DeckShuffleRecord.cards``、
    ``ActivateSkill.picks``。公开可见载荷（Show / Use / Play / Discard / Reforge /
    SubstituteJudge / TagAdd / TagRemove / Pindian 等）里出现 π 键 ⇒ fail-closed 抛
    ``VTeacherHiddenExclusion``（这些点本应已被 ``known_history_in_hidden`` / ``tag_on_hidden``
    排除）。
    """
    from sgs.state import CardRef

    class_name = type(payload).__name__
    mapping_keys = set(mapping)
    original_ids = _extract_card_ids(payload, depth=0)

    def expected_ids() -> set[int]:
        return {mapping.get(card, card) for card in original_ids}

    if _action_is_card_bearing(payload):
        kind = str(getattr(payload, "kind", ""))
        if kind == "ActivateSkill":
            picks = tuple(getattr(payload, "picks", ()) or ())
            new_picks = tuple(mapping.get(int(p), int(p)) if type(p) is int else p for p in picks)
            if new_picks != picks:
                new_payload = payload.model_copy(update={"picks": new_picks})
                if _extract_card_ids(new_payload, depth=0) != expected_ids():
                    raise VTeacherHiddenExclusion(
                        "non_zone_card_reference",
                        "ActivateSkill.picks 重映射后校验不通过",
                    )
                return new_payload
            return payload
        if original_ids & mapping_keys:
            raise VTeacherHiddenExclusion(
                "known_face_in_hidden_zone",
                f"公开动作载荷 {class_name} 引用隐藏牌",
            )
        return payload
    if any(
        token in class_name
        for token in ("Show", "TagAdd", "TagRemove", "Pindian", "CardReveal", "DeckReveal")
    ):
        if original_ids & mapping_keys:
            raise VTeacherHiddenExclusion(
                "known_face_in_hidden_zone", f"公开载荷 {class_name} 引用隐藏牌"
            )
        return payload
    # 持有 cards: tuple[CardRef, ...] 的 pydantic / dataclass 载荷（CardMove / DeckShuffle）
    fields: Mapping[str, Any] | None = None
    is_dataclass = False
    try:
        import dataclasses

        if dataclasses.is_dataclass(payload) and not isinstance(payload, type):
            is_dataclass = True
            fields = {field.name: field for field in dataclasses.fields(payload)}
    except Exception:  # noqa: BLE001
        fields = None
    if fields is None and hasattr(payload, "model_copy"):
        fields = getattr(type(payload), "model_fields", None)
    updates: dict[str, Any] = {}
    if isinstance(fields, Mapping) and "cards" in fields:
        cards = getattr(payload, "cards", None)
        if isinstance(cards, (list, tuple)) and cards and all(
            isinstance(card, CardRef) for card in cards
        ):
            new_cards: list[Any] = []
            changed = False
            for card in cards:
                card_id = int(card.card_id)
                if card_id in mapping:
                    new_cards.append(state.cards[mapping[card_id]])
                    changed = True
                else:
                    new_cards.append(card)
            if changed:
                updates["cards"] = tuple(new_cards) if isinstance(cards, tuple) else new_cards
    if isinstance(fields, Mapping) and "card" in fields:
        card = getattr(payload, "card", None)
        if isinstance(card, CardRef) and int(card.card_id) in mapping:
            raise VTeacherHiddenExclusion(
                "known_face_in_hidden_zone", f"公开载荷 {class_name}.card 引用隐藏牌"
            )
    if updates:
        if is_dataclass:
            import dataclasses

            new_payload = dataclasses.replace(payload, **updates)
        else:
            new_payload = payload.model_copy(update=updates)
    else:
        new_payload = payload
    if _extract_card_ids(new_payload, depth=0) != expected_ids():
        raise VTeacherHiddenExclusion(
            "non_zone_card_reference", f"载荷 {class_name} 的隐藏牌引用无法重映射"
        )
    return new_payload


def vteacher_hidden_sync(
    engine: Any,
    plan: Mapping[str, Any],
    sampled: Sequence[int],
    *,
    view: Any,
) -> dict[str, Any]:
    """写回可能局面并同步**表现层 / 陈旧引用**，随后做写后审计（hidden.md §4.3 / §6）。

    步骤：
    1. 记录每个隐藏槽的**原真实牌 id** → 与采样结果构造双射 π（仅驱动侧同步用，不参与采样）；
    2. :func:`vteacher_apply_hidden` 写回（写前 / 写后布局回证）；
    3. 清空只增表现缓冲（``_activation_frame`` / 阶段起因 / 手牌交换 / 技能 / 伤害 / 卡牌事件）；
    4. ``_move_recorded[1]`` 与 ``public_surface.recent`` 的隐藏字段按 π 重映射
       （公开可见载荷里出现隐藏牌 ⇒ 排除；应由 ``known_history_in_hidden`` 先挡住）；
    5. :func:`vteacher_state_hidden_audit` 写后审计：仍命中硬条件 ⇒ 整询问排除。
    返回 ``{"mapping_size", "remapped_public_facts", "audit"}``。
    """
    old_ids = _slot_card_ids(engine, plan)
    values = [_strict_int(value, "sampled[]") for value in sampled]
    if len(old_ids) != len(values):
        raise ValueError("采样长度与隐藏槽数不一致")
    mapping = {old: new for old, new in zip(old_ids, values, strict=True) if old != new}
    vteacher_apply_hidden(engine, plan, values, view=view)
    _clear_presentation_buffers(engine)
    if engine._move_recorded is not None:
        try:
            timing, cards, count = engine._move_recorded
            engine._move_recorded = (
                timing,
                tuple(mapping.get(int(card), int(card)) for card in cards),
                count,
            )
        except (TypeError, ValueError):
            raise VTeacherHiddenExclusion(
                "non_zone_card_reference", "_move_recorded 结构无法重映射"
            )
    remapped = 0
    new_recent: list[Any] = []
    for fact in engine.state.public_surface.recent:
        payload = _remap_public_payload(fact.payload, mapping, engine.state)
        if payload is not fact.payload:
            remapped += 1
            fact = fact.model_copy(update={"payload": payload})
        new_recent.append(fact)
    engine.state.public_surface.recent[:] = new_recent
    audit = vteacher_state_hidden_audit(engine, view, plan, after_sync=True)
    if audit["reasons"]:
        raise VTeacherHiddenExclusion(
            audit["reasons"][0], f"写后审计仍命中：{audit['reasons']}"
        )
    return {
        "mapping_size": len(mapping),
        "remapped_public_facts": remapped,
        "cleared_presentation": True,
        "audit": audit["diagnostics"],
    }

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
- **pilot2 选点**（`ai-v18-pilot2` 票 02 / spec §4）：六个签收冻结的哈希域
  （``pilot2_hash``）、384 槽枚举（``pilot2_slot_plan``）、询问子类
  （``pilot2_query_subcategory``）、未覆盖顶牌依赖的整询问排除谓词
  （``pilot2_top_dependency_reason`` / ``pilot2_manifest_top_dependency_hits``）、固定顺序
  Kuhn 最大匹配（``pilot2_maximum_matching``）、槽内询问 / 签名 / 代表选择
  （``pilot2_pick_*``）、对照预分（``pilot2_assign_controls``）、清单摘要
  （``pilot2_manifest_digest``）与缓存复用校验（``pilot2_cache_matches``）。全部纯函数、
  固定哈希域、跨 1 / N worker 同值。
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
    "PILOT2_CACHE_KEYS",
    "PILOT2_CONTROL_PER_ROLE",
    "PILOT2_GATE_BOOTSTRAP_LOWER_QUANTILE",
    "PILOT2_GATE_BOOTSTRAP_UPPER_QUANTILE",
    "PILOT2_GATE_CHECK_NAMES",
    "PILOT2_GATE_MIN_POSITIVE_DEALS",
    "PILOT2_GATE_SINGLE_DEAL_DENOMINATOR",
    "PILOT2_HASH_DOMAINS",
    "PILOT2_KNOWN_TOP_DECLARATIONS",
    "PILOT2_MODE_CHOICE_SKILLS",
    "PILOT2_PER_ROLE",
    "PILOT2_POINT_TOTAL",
    "PILOT2_POTENTIAL_PER_ROLE",
    "PILOT2_PROTOCOL",
    "PILOT2_PROOF_TIERS",
    "PILOT2_PROOF_TOL",
    "PILOT2_REVIEW_CONTROL_TOTAL",
    "PILOT2_REVIEW_GLOBAL_HIGH",
    "PILOT2_REVIEW_HIGH_PER_ROLE",
    "PILOT2_REVIEW_HIGH_TOTAL",
    "PILOT2_REVIEW_POINT_TOTAL",
    "PILOT2_REVIEW_R",
    "PILOT2_SCREENING_R",
    "PILOT2_SUBCATEGORY_ORDER",
    "PILOT2_SUBCATEGORY_QUOTAS",
    "PILOT2_TOP_DECLARATION_KINDS",
    "PILOT2_TOP_DEPENDENCY_REASONS",
    "PILOT2_TOP_FACT_KEYS",
    "PILOT2_VISIBLE_SELECT_KINDS",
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
    "pilot2_assign_controls",
    "pilot2_cache_matches",
    "pilot2_cached_outcomes_problem",
    "pilot2_cached_result_problem",
    "pilot2_cached_rollout_problem",
    "pilot2_cache_point_index",
    "pilot2_class_representatives",
    "pilot2_final_verdict",
    "pilot2_first_choice_proof",
    "pilot2_hash",
    "pilot2_integer_gate",
    "pilot2_integer_layer",
    "pilot2_manifest_digest",
    "pilot2_manifest_top_dependency_hits",
    "pilot2_maximum_matching",
    "pilot2_outer_cause_problem",
    "pilot2_pair_counts",
    "pilot2_pairs_complete",
    "pilot2_pick_query",
    "pilot2_pick_representative",
    "pilot2_pick_signature",
    "pilot2_point_problem",
    "pilot2_query_subcategory",
    "pilot2_quota_complete",
    "pilot2_quota_summary",
    "pilot2_review_plan",
    "pilot2_review_plan_digest",
    "pilot2_seed_int",
    "pilot2_slot_plan",
    "pilot2_top_dependency_reason",
    "pilot2_top_snapshot_problem",
    "pilot2_unknown_top_declarations",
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

PILOT2_POINT_TOTAL = 384
"""预注册 384 点（`ai-v18-pilot2` spec §4.2）：三身份 × 每身份 128 = 240 / 96 / 48。"""

PILOT2_PER_ROLE = 128
"""每身份层的点数：潜力池 120 + 随机对照 8。"""

PILOT2_POTENTIAL_PER_ROLE: Mapping[str, int] = {
    "play": 75,
    "respond_rescue": 30,
    "skill_resource": 15,
}
"""每身份层的**潜力池**配额（75 / 30 / 15 = 120；spec §4.2）。"""

PILOT2_CONTROL_PER_ROLE: Mapping[str, int] = {
    "play": 5,
    "respond_rescue": 2,
    "skill_resource": 1,
}
"""每身份层的**随机对照**配额（5 / 2 / 1 = 8；spec §4.2 / §4.3.4）。"""

PILOT2_SUBCATEGORY_ORDER: Mapping[str, tuple[str, ...]] = {
    "play": ("opening", "middle", "endgame"),
    "respond_rescue": ("nullify", "dodge_rescue"),
    "skill_resource": ("mode_choice", "visible_select"),
}
"""每大类下的**子类枚举次序**（spec §4.3.1：slot 枚举按 角色 → 大类 → 子类 → 子类内编号）。"""

PILOT2_SUBCATEGORY_QUOTAS: Mapping[str, Mapping[str, int]] = {
    "play": {"opening": 27, "middle": 27, "endgame": 26},
    "respond_rescue": {"nullify": 16, "dodge_rescue": 16},
    "skill_resource": {"mode_choice": 8, "visible_select": 8},
}
"""每个身份层的**子类配额**（spec §4.2）：出牌 27 / 27 / 26、响应 16 / 16、技能 8 / 8。"""

PILOT2_HASH_DOMAINS: tuple[str, ...] = (
    "match",
    "query",
    "signature",
    "representative",
    "control",
    "gain_tie",
)
"""六个哈希域（spec §4.3，签收冻结）：``stable_seed("pilot2-v1", <域>, <字段…>)``。"""

PILOT2_MODE_CHOICE_SKILLS: tuple[str, ...] = (
    "mode.doudizhu.feiyang",
    "doudizhu:reward",
)
"""模式选择子类只认的两条斗地主模式技能：地主【飞扬】/ 农民阵亡奖励（spec §4.2）。"""

PILOT2_VISIBLE_SELECT_KINDS: tuple[str, ...] = ("SELECT_CARDS", "DISCARD")
"""「可见有别的选牌或弃牌」子类只收的询问类型（spec §4.2）。"""

PILOT2_TOP_DEPENDENCY_REASONS: tuple[str, ...] = (
    "deck_arrange_known_top",
    "revealed_top_or_unclassified",
    "rejudge_deck_top_or_unclassified",
    "unclassified_top_dependency",
)
"""未覆盖顶牌依赖的四类排除原因（spec §4.3.5；判定按此枚举次序取**第一条**命中）。"""

PILOT2_TOP_FACT_KEYS: tuple[str, ...] = (
    "kind",
    "cause",
    "revealed",
    "prior_arranged",
    "declarations",
)
"""冻结点 ``top_dependency`` 快照必须齐全的五个字段（P1-2：缺键 / 类型错 / 内外 kind 不一致 ⇒
``unclassified_top_dependency``；``cause`` 可以显式 ``None`` 但不能缺键）。"""

PILOT2_KNOWN_TOP_DECLARATIONS: Mapping[str, frozenset[str]] = {
    "deck_arrange": frozenset(
        {
            "hero.jiangwei.guanxing",
            "hero.jie_jiangwei.guanxing",
            "hero.jie_lidian.xunxun",
            "hero.jie_zhugeliang.guanxing",
            "hero.shen_jiangwei.xinghun",
            "hero.shen_zhugeliang.qixing",
            "hero.zhugeliang.guanxing",
            "hero.zhugezhan.zuilun",
        }
    ),
    "rejudge_deck_top": frozenset({"hero.mou_zhugejin.huanshi"}),
    "rejudge_original_deck_top": frozenset({"hero.mou_zhugejin.huanshi"}),
}
"""已登记的顶牌依赖声明（2026-12-19 镜像，按 ``sgs.skills.catalog.CATALOG`` 枚举冻结）。

**新出现、未登记的** ``deck_arrange`` / ``RejudgeSource.DECK_TOP`` /
``rejudge_original_to_deck_top`` 声明 ⇒ :func:`pilot2_top_dependency_reason` 记
``unclassified_top_dependency``、整询问排除（spec §4.3.5）。``SkillDef.deck_top``（【鹰视】）
与【舌剑】公开顶牌**不在这里**：它们由 ``continuation_keep_prefix`` 覆盖，不排除。
"""

PILOT2_TOP_DECLARATION_KINDS: tuple[str, ...] = (
    "deck_arrange",
    "rejudge_deck_top",
    "rejudge_original_deck_top",
)
"""顶牌依赖声明快照必须齐全的三类（S3 加固 / P2-2：缺任一格 ⇒ 数据无效、不启动续播）。"""

PILOT2_CACHE_KEYS: tuple[str, ...] = (
    "protocol",
    "director_sha256",
    "engine_sha256",
    "reference_sha256",
    "features_sha256",
    "batch_sha256",
    "domain",
    "seed",
    "seq",
    "seat",
    "candidates_sha256",
    "actual_action",
    "challenge_action",
    "r",
)
"""缓存复用必须逐项匹配的字段（spec §4.4）：任一变化/缺失 ⇒ 拒绝复用（fail-closed）。

含 ``engine_sha256``（P2：引擎修复前后的续播结果不能混用；`manifest.cache` 已记录它）。
"""

PILOT2_SCREENING_R: tuple[int, ...] = tuple(range(300, 308))
"""新协议筛选的续播 r（300…307；八条，与旧 0…15 / 100…107 / 200…223 分开；spec §5.2）。"""

PILOT2_REVIEW_R: tuple[int, ...] = tuple(range(400, 424))
"""新协议复核的续播 r（400…423；二十四条全新；spec §5.3）。"""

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

PILOT2_REVIEW_HIGH_PER_ROLE = 8
"""新协议复核高潜力层：每身份先在潜力池（筛选正收益）里取前 8（spec §5.2）。"""

PILOT2_REVIEW_GLOBAL_HIGH = 24
"""新协议复核高潜力层：再从剩余正收益点全局取前 24（spec §5.2）。"""

PILOT2_REVIEW_HIGH_TOTAL = PILOT2_REVIEW_HIGH_PER_ROLE * len(ROLES) + PILOT2_REVIEW_GLOBAL_HIGH
"""新协议复核高潜力层总数 = 3 × 8 + 24 = 48（spec §5.2）。"""

PILOT2_REVIEW_CONTROL_TOTAL = 24
"""新协议复核随机对照总数（S2 对照预分 5 / 2 / 1 × 3 身份 = 24；全部保留、绝不借点）。"""

PILOT2_REVIEW_POINT_TOTAL = PILOT2_REVIEW_HIGH_TOTAL + PILOT2_REVIEW_CONTROL_TOTAL
"""新协议复核总点数 = 48 + 24 = 72（spec §5.3）。"""

PILOT2_GATE_MIN_POSITIVE_DEALS = MIN_POSITIVE_DEALS
"""整数判门第 3 条（沿用旧阈值 10）。"""

PILOT2_GATE_CHECK_NAMES: tuple[str, ...] = (
    "mean_positive",
    "cluster_ci_low_positive",
    "enough_positive_deals",
    "leave_one_deal_out_positive",
    "single_deal_share_within_cap",
)
"""新协议五门检查的冻结名字（S3 复验 P1：缺任一键 ⇒ ``five_gates = False``，绝不当成全真）。"""

PILOT2_GATE_BOOTSTRAP_LOWER_QUANTILE: tuple[int, int] = (1, 40)
"""整数判门 2.5% 分位 = ``(s[49] + 39 × s[50]) / 40``（精确有理数，不转 float）。"""

PILOT2_GATE_BOOTSTRAP_UPPER_QUANTILE: tuple[int, int] = (39, 40)
"""整数判门 / 对照 97.5% 分位 = ``(39 × s[1949] + s[1950]) / 40``。"""

PILOT2_GATE_SINGLE_DEAL_DENOMINATOR = 4
"""整数判门第 5 条：``4 × max(D⁺) ≤ ΣD⁺``（≤ 25%，精确整数）。"""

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


# ---------------------------------------------------------------------------
# pilot2 选点（`ai-v18-pilot2` 票 02 / spec §4）：哈希域 / 配额槽 / 固定匹配 / 对照预分
# ---------------------------------------------------------------------------


def _enum_text(value: Any) -> Any:
    """枚举 / 字面量都归约成它的字符串值（``WindowCause.NULLIFY`` → ``"NULLIFY"``）。

    也认 ``str(WindowCause.NULLIFY)`` 这种带类名的写法（记录 / JSON 里有可能这么落）：
    只有 ``WindowCause.`` / ``RejudgeSource.`` / ``RejudgeOriginal.`` / ``RespondMode.``
    前缀才拆最后一段，不改普通字符串。
    """
    text = getattr(value, "value", value)
    if isinstance(text, str):
        for prefix in ("WindowCause.", "RejudgeSource.", "RejudgeOriginal.", "RespondMode."):
            if text.startswith(prefix):
                return text.rsplit(".", 1)[-1]
    return text


def pilot2_hash(domain: str, *fields: object) -> int:
    """六个**签收冻结**哈希域之一的种子（spec §4.3）。

    = ``stable_seed("pilot2-v1", <域>, <字段…>)``：字段按调用顺序逐个 ``str()``（数字用
    十进制整数、字符串用原样 id / canonical JSON），不用进程相关的 ``hash()``、不加盐、
    不重抽。``domain`` 必须在 :data:`PILOT2_HASH_DOMAINS` 里（未知域 fail-closed）。
    """
    name = str(domain)
    if name not in PILOT2_HASH_DOMAINS:
        raise ValueError(
            f"未知的 pilot2 哈希域 {domain!r}：签收冻结的闭集是 {PILOT2_HASH_DOMAINS}"
        )
    return stable_seed(PILOT2_PROTOCOL, name, *fields)


def pilot2_slot_plan() -> list[dict[str, Any]]:
    """**384 个配额槽**的唯一枚举（spec §4.3.1）：``slot_no`` 0…383。

    次序写死：``role``（landlord → farmer_first → farmer_second）→ ``category``（play →
    respond_rescue → skill_resource）→ 子类（:data:`PILOT2_SUBCATEGORY_ORDER`）→ 子类内
    ``0…quota−1``（:data:`PILOT2_SUBCATEGORY_QUOTAS`）。每个槽带 ``slot_no / role /
    category / subcategory / index``。
    """
    slots: list[dict[str, Any]] = []
    slot_no = 0
    for role in ROLES:
        for category in QUERY_TYPES:
            for subcategory in PILOT2_SUBCATEGORY_ORDER[category]:
                for index in range(PILOT2_SUBCATEGORY_QUOTAS[category][subcategory]):
                    slots.append(
                        {
                            "slot_no": slot_no,
                            "role": role,
                            "category": category,
                            "subcategory": subcategory,
                            "index": index,
                        }
                    )
                    slot_no += 1
    if slot_no != PILOT2_POINT_TOTAL:
        raise ValueError(f"配额槽总数 {slot_no} 不是预注册的 {PILOT2_POINT_TOTAL}")
    return slots


def pilot2_query_subcategory(
    kind: str,
    *,
    cause: object = None,
    required: object = None,
    skill_ids: Iterable[object] = (),
    phase: str | None = None,
    visible_class_count: int = 0,
) -> str | None:
    """一个询问落在哪个**子类**（spec §4.2）；不属于任何子类 ⇒ ``None``。

    - ``play``：按该副参照对局的询问进度三等分（``phase`` 必填，取自 :func:`phase_of`）；
    - ``respond_rescue``（P1-1 修正后的冻结口径）：``RESPOND`` + ``WindowCause.NULLIFY`` ⇒
      ``nullify``（明确无懈窗口）；``DODGE`` / ``PEACH`` / ``RESPOND`` 且
      ``required == "dodge"`` ⇒ ``dodge_rescue``（出闪或救援）；**其余响应一律 ``None``**
      （借刀 / 决斗 / 南蛮等要【杀】的窗口不混进出闪或救援配额）；
    - ``skill_resource``：斗地主模式技能（【飞扬】/ 阵亡奖励）⇒ ``mode_choice``；
      ``SELECT_CARDS`` / ``DISCARD`` 且可见类 ≥ 2（「可见有别」）⇒ ``visible_select``；
      其余稀少窗口（别的技能询问 / 多选 / 分配…）⇒ ``None``（**不进 384 槽**，只记阶段分布）。

    ``required`` = 引擎 ``RespondQuery.required`` 的原值（`"dodge"` / `"nullify"` /
    `"slash"` / `"peach"` / ``None``；DODGE / PEACH 询问不带这个字段）。
    """
    name = str(kind)
    category = query_type(name)
    if category == "play":
        if phase not in PHASES:
            raise ValueError(f"出牌子类需要合法阶段 phase（{PHASES}），得到 {phase!r}")
        return str(phase)
    if category == "respond_rescue":
        if name == "RESPOND" and _enum_text(cause) == "NULLIFY":
            return "nullify"
        if name in ("DODGE", "PEACH"):
            return "dodge_rescue"
        if name == "RESPOND" and _enum_text(required) == "dodge":
            return "dodge_rescue"
        return None
    ids = {str(item) for item in skill_ids}
    if name == "SKILL_ACTIVATION" and PILOT2_MODE_CHOICE_SKILLS[0] in ids:
        return "mode_choice"
    if name == "SELECT_OPTION" and PILOT2_MODE_CHOICE_SKILLS[1] in ids:
        return "mode_choice"
    if name in PILOT2_VISIBLE_SELECT_KINDS and int(visible_class_count) >= 2:
        return "visible_select"
    return None


def pilot2_unknown_top_declarations(
    declarations: Mapping[str, Iterable[object]] | None,
) -> list[tuple[str, str]]:
    """状态里**未登记**的顶牌依赖声明（按 ``(kind, skill_id)`` 升序；空 = 全已知）。

    ``declarations`` 的形状 = ``ai_eval.director.top_dependency_declarations(state)``。
    未知**类型**记 ``(kind, "*")``；未知技能 id 记 ``(kind, skill_id)``。缺省 / ``None`` = 没有声明。
    """
    unknown: list[tuple[str, str]] = []
    for kind, skill_ids in sorted((declarations or {}).items()):
        known = PILOT2_KNOWN_TOP_DECLARATIONS.get(str(kind))
        values = sorted({str(item) for item in (skill_ids or ())})
        if known is None:
            unknown.append((str(kind), "*"))
            continue
        for skill_id in values:
            if skill_id not in known:
                unknown.append((str(kind), skill_id))
    return unknown


def pilot2_top_dependency_reason(
    *,
    kind: str,
    cause: object = None,
    revealed: object = False,
    prior_arranged: bool = False,
    declarations: Mapping[str, Iterable[object]] | None = None,
) -> str | None:
    """未覆盖顶牌依赖的**整询问排除**谓词（spec §4.3.5）；``None`` = 不排除。

    按冻结次序取**第一条**命中：

    1. ``ARRANGE`` 询问或本副已见过 ``ARRANGE``（``prior_arranged``）⇒
       ``deck_arrange_known_top``；
    2. ``query.revealed`` 非空 ⇒ ``revealed_top_or_unclassified``；
    3. ``WindowCause.REJUDGE`` ⇒ ``rejudge_deck_top_or_unclassified``；
    4. 新出现、未登记的 ``deck_arrange`` / ``RejudgeSource.DECK_TOP`` /
       ``rejudge_original_to_deck_top`` 声明（或无法可靠判定的顶牌依赖）⇒
       ``unclassified_top_dependency``。

    **不排除**：``SkillDef.deck_top``（【鹰视】）与【舌剑】公开顶牌 / 舌剑之杀——它们由
    ``ai_eval.director.continuation_keep_prefix`` 覆盖。判据只在**看任何续播胜负之前**用。
    """
    if str(kind) == "ARRANGE" or prior_arranged:
        return "deck_arrange_known_top"
    if bool(revealed):
        return "revealed_top_or_unclassified"
    if _enum_text(cause) == "REJUDGE":
        return "rejudge_deck_top_or_unclassified"
    if pilot2_unknown_top_declarations(declarations):
        return "unclassified_top_dependency"
    return None


def pilot2_maximum_matching(
    slots: Sequence[Mapping[str, Any]],
    deal_cells: Mapping[int, Iterable[tuple[str, str, str]]],
) -> dict[str, Any]:
    """固定顺序 Kuhn 最大匹配：把**配额槽**分给**副**（spec §4.3.2；先选副、再选点）。

    - ``slots``：:func:`pilot2_slot_plan` 的输出（按 ``slot_no`` 升序遍历）；
    - ``deal_cells``：``seed → 该副至少有一个通过首选证明（且未被顶牌排除）询问的
      (role, category, subcategory) 格``（布尔集合即可——边只问"有没有"）；
    - 槽的邻接边 = 有该格的所有副，按 ``(hash(match; slot_no, seed), seed)`` 升序；
    - 每个槽按邻接边顺序跑深度优先 Kuhn（副已被别的槽匹配 ⇒ 递归给那个槽找别的副），
      每轮外层槽重置访问集合，**第一条成功路径即采用**；无增广路径 ⇒ 记缺口并继续。
      不随机重排、不重试、不换排序。

    返回 ``{"matches": {slot_no: seed}, "gaps": [slot_no…], "adjacency": {slot_no: [seed…]}}``。
    """
    ordered = sorted((dict(slot) for slot in slots), key=lambda slot: int(slot["slot_no"]))
    if len(ordered) != PILOT2_POINT_TOTAL:
        raise ValueError(f"匹配只收预注册的 {PILOT2_POINT_TOTAL} 个配额槽，得到 {len(ordered)}")
    cells_by_slot = [
        (str(slot["role"]), str(slot["category"]), str(slot["subcategory"])) for slot in ordered
    ]
    normalized_cells = {
        int(seed): {tuple(item) for item in cells} for seed, cells in deal_cells.items()
    }
    adjacency: dict[int, list[int]] = {}
    for slot_index, slot in enumerate(ordered):
        slot_no = int(slot["slot_no"])
        cell = cells_by_slot[slot_index]
        seeds = [
            seed for seed, cells in normalized_cells.items() if cell in cells
        ]
        seeds.sort(key=lambda seed: (pilot2_hash("match", slot_no, seed), seed))
        adjacency[slot_no] = seeds

    match_deal: dict[int, int] = {}
    matches: dict[int, int] = {}

    def augment(slot_index: int, visited: set[int]) -> bool:
        slot_no = int(ordered[slot_index]["slot_no"])
        for seed in adjacency[slot_no]:
            if seed in visited:
                continue
            visited.add(seed)
            other = match_deal.get(seed)
            if other is None or augment(other, visited):
                match_deal[seed] = slot_index
                matches[slot_no] = seed
                return True
        return False

    gaps: list[int] = []
    for slot_index in range(len(ordered)):
        if not augment(slot_index, set()):
            gaps.append(int(ordered[slot_index]["slot_no"]))
    return {"matches": matches, "gaps": gaps, "adjacency": adjacency}


def pilot2_pick_query(slot_no: int, seed: int, seqs: Iterable[int]) -> int:
    """槽内**询问**：按 ``(hash(query; slot_no, seed, seq), seq)`` 升序取第一条（spec §4.3.3）。"""
    values = sorted({int(seq) for seq in seqs})
    if not values:
        raise ValueError(f"槽 {slot_no} 的副 {seed} 在该格没有合格询问")
    return min(
        values,
        key=lambda seq: (pilot2_hash("query", slot_no, seed, seq), seq),
    )


def pilot2_pick_signature(
    slot_no: int, seed: int, seq: int, signatures: Iterable[str]
) -> str:
    """槽内**策略签名**：只在通过全表首选证明的签名里按哈希取第一类（spec §4.3.3）。"""
    values = sorted({str(item) for item in signatures if str(item)})
    if not values:
        raise ValueError(f"槽 {slot_no} 的询问 {seed}/{seq} 没有通过首选证明的签名")
    return min(
        values,
        key=lambda signature: (
            pilot2_hash("signature", slot_no, seed, seq, signature),
            signature,
        ),
    )


def pilot2_pick_representative(
    slot_no: int,
    seed: int,
    seq: int,
    signature: str,
    witnesses: Sequence[Mapping[str, Any]],
) -> Mapping[str, Any]:
    """该签名下**可见代表**：按 ``(hash(representative; …), class_key, action_json)`` 升序取第一
    个 witness 类作**唯一挑战**（spec §4.3.3）。

    ``witnesses`` 每项至少有 ``class``（或 ``alternative_class``）与 ``action``（或
    ``alternative_action``）两个字段；返回原项（不复制、不重排）。
    """
    if not witnesses:
        raise ValueError(f"槽 {slot_no} 的签名 {signature!r} 没有 witness 可见类")

    def key(item: Mapping[str, Any]) -> tuple[int, str, str]:
        class_key = str(item.get("class", item.get("alternative_class", "")))
        action_json = str(item.get("action", item.get("alternative_action", "")))
        return (
            pilot2_hash("representative", slot_no, seed, seq, signature, class_key),
            class_key,
            action_json,
        )

    return min(witnesses, key=key)


def pilot2_assign_controls(points: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """对照预分（spec §4.3.4）：每（身份 × 大类）格内按 ``control`` 域取前 5 / 2 / 1 个对照。

    排序键 = ``(hash(control; role, category, seed, seq), seed, seq)`` 升序。其余归潜力池。
    返回按 ``slot_no`` 升序的新列表，每项新增 ``"pool": "control" | "potential"``。
    格内点数不足该格对照配额 ⇒ ``ValueError``（配额格取不满 = 停止，不加样）。
    """
    result = [dict(point) for point in points]
    for role in ROLES:
        for category in QUERY_TYPES:
            members = [
                point
                for point in result
                if str(point.get("role")) == role and str(point.get("category")) == category
            ]
            quota = int(PILOT2_CONTROL_PER_ROLE[category])
            if len(members) < quota:
                raise ValueError(
                    f"对照配额格 {role}|{category} 只有 {len(members)} 个点，少于 {quota}"
                )
            ranked = sorted(
                members,
                key=lambda point: (
                    pilot2_hash(
                        "control", role, category, int(point["seed"]), int(point["seq"])
                    ),
                    int(point["seed"]),
                    int(point["seq"]),
                ),
            )
            control = {
                (int(point["seed"]), int(point["seq"])) for point in ranked[:quota]
            }
            for point in members:
                key = (int(point["seed"]), int(point["seq"]))
                point["pool"] = "control" if key in control else "potential"
    return sorted(result, key=lambda point: int(point["slot_no"]))


def pilot2_manifest_digest(points: Sequence[Mapping[str, Any]]) -> str:
    """清单摘要：点列表（按 ``slot_no`` 升序）canonical JSON 的 sha256（spec §4.3.4）。"""
    ordered = sorted(
        (dict(point) for point in points),
        key=lambda point: (
            int(point.get("slot_no", -1)),
            int(point.get("seed", 0)),
            int(point.get("seq", 0)),
        ),
    )
    text = json.dumps(ordered, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _seed_text(value: Any) -> str | None:
    """seed 的规范文本：完整整数或十进制字符串同值；浮点 / 布尔 / 其它 ⇒ ``None``。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            return str(int(text))
    return None


def pilot2_cache_matches(
    cached: Mapping[str, Any], expected: Mapping[str, Any]
) -> bool:
    """缓存复用校验（spec §4.4）：:data:`PILOT2_CACHE_KEYS` **逐项匹配**才为 ``True``。

    - 缺键 / 任一值变化 / seed 不是完整整数或十进制字符串 ⇒ ``False``（fail-closed，不猜）；
    - ``seed`` 的整数与十进制字符串同值（跨 JavaScript 不做浮点往返）；
    - 不看 ``cached`` 里的额外字段（缓存行可以带结果 / 诊断），也不信它的 ``pass`` 字段。
    """
    for key in PILOT2_CACHE_KEYS:
        if key not in cached or key not in expected:
            return False
        left, right = cached[key], expected[key]
        if key == "seed":
            left_text = _seed_text(left)
            right_text = _seed_text(right)
            if left_text is None or right_text is None or left_text != right_text:
                return False
            continue
        if isinstance(left, bool) != isinstance(right, bool):
            return False
        if left != right:
            return False
    return True


def pilot2_cached_result_problem(
    cached: Mapping[str, Any],
    *,
    expected_plans: Sequence[Mapping[str, Any]],
    continuations: Sequence[int],
) -> str | None:
    """S3 缓存**结果内容**与冻结动作 / 续播的绑定校验（P1 复验 / fail-closed）。

    ``cached`` = 一条点级缓存（含 ``results`` 每个动作的 ``slot`` / ``index`` / ``action`` /
    ``won``）。交换实动与挑战的**结果标记**（或动作 / 下标）后，即使元数据缓存行没变，
    也必须拒绝复用：每个槽的 ``slot`` 必须唯一且恰覆盖期望计划，``action`` / ``index``
    必须逐字等于冻结清单，``won`` 长度必须等于续播条数且只允许 ``bool`` / ``None``；
    ``errors`` / ``retries`` 里的槽 / 下标 / r 也必须对得上（**键齐全 + 严格整数**，
    不接受 ``int()`` 截断小数）。

    返回问题代码（``None`` = 通过；任何异常都转成问题字符串）。不判断胜负，只核对绑定。
    """
    try:
        results = cached.get("results")
        if not isinstance(results, Sequence) or isinstance(results, (str, bytes)):
            return "results_missing"
        by_slot: dict[str, Mapping[str, Any]] = {}
        for entry in results:
            if not isinstance(entry, Mapping):
                return "result_not_mapping"
            slot = str(entry.get("slot", ""))
            if slot in by_slot:
                return f"duplicate_slot_{slot}"
            by_slot[slot] = entry
        expected = {str(plan["slot"]): plan for plan in expected_plans}
        if set(by_slot) != set(expected):
            return "slots_mismatch"
        expected_r = [int(value) for value in continuations]
        for slot, plan in expected.items():
            entry = by_slot[slot]
            if str(entry.get("action")) != str(plan["action"]):
                return f"action_mismatch_{slot}"
            plan_index = plan.get("index")
            if type(plan_index) is not int:
                return "plan_index_type"
            entry_index = entry.get("index")
            if type(entry_index) is not int:
                return f"index_type_{slot}"
            if entry_index != plan_index:
                return f"index_mismatch_{slot}"
            won = entry.get("won")
            if not isinstance(won, Sequence) or isinstance(won, (str, bytes)):
                return f"won_missing_{slot}"
            if len(won) != len(expected_r):
                return f"won_length_{slot}"
            for value in won:
                if value is not None and type(value) is not bool:
                    return f"won_value_{slot}"
        for field in ("errors", "retries"):
            entries = cached.get(field)
            if entries is None:
                continue
            if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes)):
                return f"bad_{field}"
            for entry in entries:
                if not isinstance(entry, Mapping):
                    return f"bad_{field}_entry"
                if "slot" not in entry:
                    return f"{field}_slot_missing"
                slot = str(entry["slot"])
                if slot not in expected:
                    return f"{field}_slot_{slot}"
                plan = expected[slot]
                for key in ("index", "r"):
                    if key not in entry:
                        return f"{field}_{key}_missing_{slot}"
                    if type(entry[key]) is not int:
                        return f"{field}_{key}_type_{slot}"
                plan_index = plan.get("index")
                if type(plan_index) is not int:
                    return "plan_index_type"
                if entry["index"] != plan_index:
                    return f"{field}_index_{slot}"
                if entry["r"] not in expected_r:
                    return f"{field}_r_{slot}"
        return None
    except Exception as error:  # noqa: BLE001 - fail-closed 成问题字符串
        return f"error:{type(error).__name__}:{error}"


def pilot2_cached_rollout_problem(
    cached: Mapping[str, Any],
    *,
    expected_cache: Mapping[str, Any],
    expected_plans: Sequence[Mapping[str, Any]],
    continuations: Sequence[int],
) -> str | None:
    """S3 一条缓存的**完整复用校验**：元数据缓存行 + 结果内容绑定（P1 复验）。"""
    if not isinstance(cached, Mapping):
        return "not_mapping"
    if not pilot2_cache_matches(cached.get("cache") or {}, expected_cache):
        return "cache_metadata_mismatch"
    expected_seed = _seed_text(expected_cache.get("seed"))
    if expected_seed is None or _seed_text(cached.get("seed")) != expected_seed:
        return "seed_mismatch"
    for key in ("seq", "seat"):
        if key not in cached or key not in expected_cache:
            return f"missing_{key}"
        if (
            type(cached[key]) is not int
            or type(expected_cache[key]) is not int
            or cached[key] != expected_cache[key]
        ):
            return f"{key}_mismatch"
    return pilot2_cached_result_problem(
        cached, expected_plans=expected_plans, continuations=continuations
    )


def pilot2_cache_point_index(
    entries: Sequence[Mapping[str, Any]],
) -> dict[tuple[int, int], Mapping[str, Any]]:
    """按规范化 ``(seed, seq)`` 建缓存索引；**重复点一律 ValueError（不静默覆盖）**。

    ``seed`` 用 :func:`pilot2_seed_int`（整数 / 十进制字符串同值），``seq`` 必须是非负整数。
    同一输入文件里出现两条冲突或同内容重复的 ``(seed, seq)`` ⇒ 拒绝；不猜哪条是对的。
    """
    if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes)):
        raise ValueError(f"缓存结果列表类型错：{type(entries).__name__}")
    index: dict[tuple[int, int], Mapping[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise ValueError("缓存条目不是对象")
        if "seed" not in entry or "seq" not in entry:
            raise ValueError("缓存条目缺 seed / seq")
        seed = pilot2_seed_int(entry["seed"])
        seq = entry["seq"]
        if type(seq) is not int or seq < 0:
            raise ValueError(f"缓存条目的 seq 必须是非负整数：{seq!r}")
        key = (seed, seq)
        if key in index:
            raise ValueError(f"重复缓存点 (seed, seq)={key}：拒绝静默覆盖")
        index[key] = entry
    return index


def pilot2_cached_outcomes_problem(
    left: Mapping[str, Any], right: Mapping[str, Any]
) -> str | None:
    """同一 ``(seed, seq)`` 的跨阶段复用一致性：动作、胜负、errors / retries 必须一致。"""
    try:
        def outcomes(item: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
            results = item.get("results")
            if not isinstance(results, Sequence) or isinstance(results, (str, bytes)):
                raise ValueError("results_missing")
            table: dict[str, dict[str, Any]] = {}
            for entry in results:
                if not isinstance(entry, Mapping):
                    raise ValueError("result_not_mapping")
                slot = str(entry.get("slot", ""))
                if slot in table:
                    raise ValueError(f"duplicate_slot_{slot}")
                table[slot] = {
                    "action": entry.get("action"),
                    "index": entry.get("index"),
                    "won": list(entry.get("won") or ()),
                }
            return table

        left_rows, right_rows = outcomes(left), outcomes(right)
        if set(left_rows) != set(right_rows):
            return "cross_stage_slots_mismatch"
        for slot in sorted(left_rows):
            if left_rows[slot] != right_rows[slot]:
                return f"cross_stage_outcome_mismatch_{slot}"
        if left.get("errors") != right.get("errors"):
            return "cross_stage_errors_mismatch"
        if left.get("retries") != right.get("retries"):
            return "cross_stage_retries_mismatch"
        return None
    except Exception as error:  # noqa: BLE001 - fail-closed 成问题字符串
        return f"error:{type(error).__name__}:{error}"


def pilot2_top_snapshot_problem(point: Mapping[str, Any]) -> str | None:
    """冻结点顶牌快照的完整性检查（P1-2 / spec §4.3.5 **fail-closed**）；``None`` = 完整。

    返回问题代码（`missing_top_dependency` / `missing_<字段>` / `bad_<字段>` /
    `kind_mismatch` / `missing_declaration_<类别>`）。缺失或类型错误**不得默认成安全状态**：
    调用方一律读成 ``unclassified_top_dependency``（整批数据无效）。

    S3 加固（P2-2）：``declarations`` 必须同时含 :data:`PILOT2_TOP_DECLARATION_KINDS`
    三类声明（删掉内部某一格 ⇒ 不能默认成"没有这类依赖"）。
    """
    facts = point.get("top_dependency")
    if not isinstance(facts, Mapping):
        return "missing_top_dependency"
    for key in PILOT2_TOP_FACT_KEYS:
        if key not in facts:
            return f"missing_{key}"
    kind = facts.get("kind")
    if not isinstance(kind, str) or not kind:
        return "bad_kind"
    outer_kind = point.get("kind")
    if not isinstance(outer_kind, str) or outer_kind != kind:
        return "kind_mismatch"
    cause = facts.get("cause")
    if cause is not None and not isinstance(cause, str):
        return "bad_cause"
    for key in ("revealed", "prior_arranged"):
        if type(facts.get(key)) is not bool:
            return f"bad_{key}"
    declarations = facts.get("declarations")
    if not isinstance(declarations, Mapping):
        return "bad_declarations"
    for name in PILOT2_TOP_DECLARATION_KINDS:
        if name not in declarations:
            return f"missing_declaration_{name}"
    for key, value in declarations.items():
        if not isinstance(key, str):
            return "bad_declaration_kind"
        if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
            return "bad_declaration_value"
        if any(not isinstance(item, str) for item in value):
            return "bad_declaration_value"
    return None


def pilot2_outer_cause_problem(point: Mapping[str, Any]) -> str | None:
    """外层 ``point.cause`` 与快照 ``top_dependency.cause`` 的一致性（S3 加固 / P2-2）。

    ``None`` = 一致；否则返回 ``missing_outer_cause`` / ``bad_outer_cause`` /
    ``cause_mismatch``。缺失 / 类型错 / 不一致 ⇒ 调用方记 ``unclassified_top_dependency``
    （整批数据无效）；不默认成"外层与快照一样"。
    """
    if "cause" not in point:
        return "missing_outer_cause"
    outer = point.get("cause")
    facts = point.get("top_dependency")
    inner = facts.get("cause") if isinstance(facts, Mapping) else None
    if outer is not None and not isinstance(outer, str):
        return "bad_outer_cause"
    if outer != inner:
        return "cause_mismatch"
    return None


def pilot2_manifest_top_dependency_hits(
    points: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """**冻结后复验**（spec §4.3.5）：对 manifest 里每个冻结点再跑同一谓词。

    点里记的 ``top_dependency`` 事实（``kind`` / ``cause`` / ``revealed`` / ``prior_arranged``
    / ``declarations``）就是选点当时的分叉点快照；快照缺失 / 字段不完整 / 类型错误 /
    内外 ``kind`` 不一致 ⇒ **fail-closed** 记 ``unclassified_top_dependency``（不默认成安全
    状态）。任一冻结点命中 ⇒ 返回逐条命中，调用方读成**整批数据无效**
    （``data_valid = False``，不启动续播、不换点、不换 r）。
    """
    hits: list[dict[str, Any]] = []
    for point in points:
        problem = pilot2_top_snapshot_problem(point)
        if problem is not None:
            hits.append(
                {
                    "slot_no": point.get("slot_no"),
                    "seed": point.get("seed"),
                    "seq": point.get("seq"),
                    "seat": point.get("seat"),
                    "reason": "unclassified_top_dependency",
                    "problem": problem,
                }
            )
            continue
        facts = point["top_dependency"]
        reason = pilot2_top_dependency_reason(
            kind=str(point["kind"]),
            cause=facts["cause"],
            revealed=facts["revealed"],
            prior_arranged=facts["prior_arranged"],
            declarations=facts["declarations"],
        )
        if reason is not None:
            hits.append(
                {
                    "slot_no": point.get("slot_no"),
                    "seed": point.get("seed"),
                    "seq": point.get("seq"),
                    "seat": point.get("seat"),
                    "reason": reason,
                }
            )
            continue
        outer_problem = pilot2_outer_cause_problem(point)
        if outer_problem is not None:
            hits.append(
                {
                    "slot_no": point.get("slot_no"),
                    "seed": point.get("seed"),
                    "seq": point.get("seq"),
                    "seat": point.get("seat"),
                    "reason": "unclassified_top_dependency",
                    "problem": outer_problem,
                }
            )
    hits.sort(
        key=lambda hit: (
            int(hit["slot_no"]) if hit["slot_no"] is not None else -1,
            str(hit["seed"]),
            str(hit["seq"]),
        )
    )
    return hits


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
# pilot2 筛选 / 复核 / 整数判门（`ai-v18-pilot2` 票 03 / spec §5）
# ---------------------------------------------------------------------------


def pilot2_seed_int(value: Any) -> int:
    """seed 规范整数（完整整数或十进制字符串同值；浮点 / 布尔 / 其它 ⇒ fail-closed）。"""
    text = _seed_text(value)
    if text is None:
        raise ValueError(f"seed 必须是整数或十进制字符串：{value!r}")
    return int(text)


def _pilot2_nonneg_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} 必须是非负整数：{value!r}")
    return int(value)


def pilot2_pair_counts(rows: Sequence[Sequence[object]]) -> dict[str, Any]:
    """一对动作的**共同有效续播**计数（spec §5.3 / §5.4）：``W`` 挑战独赢、``L`` 实动独赢。

    ``rows = [actual_won, challenge_won]``，逐条 ``True`` / ``False`` / ``None``（``None`` =
    该条失败）。只在**双方都有结果**的下标上数 ``W`` / ``L`` / ``same``；``missing`` 是名义
    条数减共同有效条数（缺测不当平局）。整数 ``D = W − L``。
    """
    if len(rows) != 2:
        raise ValueError("pilot2_pair_counts 需要恰好两条动作的续播结果")
    actual, challenge = rows[0], rows[1]
    if len(actual) != len(challenge):
        raise ValueError("两条续播数组长度不一致（共同续播必须一一对应）")
    positions = [
        index
        for index in range(len(actual))
        if actual[index] is not None and challenge[index] is not None
    ]
    wins = losses = same = 0
    for index in positions:
        left, right = bool(actual[index]), bool(challenge[index])
        if right and not left:
            wins += 1
        elif left and not right:
            losses += 1
        else:
            same += 1
    return {
        "R": len(actual),
        "common": len(positions),
        "positions": positions,
        "W": wins,
        "L": losses,
        "D": wins - losses,
        "same": same,
        "missing": len(actual) - len(positions),
    }


def pilot2_pairs_complete(
    rows: Sequence[Sequence[object]], *, expected: int
) -> bool:
    """共同有效续播是否**完整配对**（``common == expected`` 且零缺测；spec §5.3 的 8 / 24）。"""
    counts = pilot2_pair_counts(rows)
    return counts["common"] == int(expected) and counts["missing"] == 0


def _pilot2_digest(obj: Any) -> str:
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def pilot2_point_problem(point: Mapping[str, Any]) -> str | None:
    """S3 冻结清单单点审计（纯函数；fail-closed）：``None`` = 通过，否则返回问题代码。

    覆盖：字段齐全 / 身份与大类闭集 / 候选下标与摘要 / 实动与挑战同域配对 / 挑战的
    **全表首选证明复算**（第三候选压住挑战 ⇒ 非 witness ⇒ 问题）/ witness 选中集 /
    顶牌快照与内外 ``cause``。任何异常都转成问题字符串，不静默跳过。
    """
    try:
        if not isinstance(point, Mapping):
            return "not_mapping"
        for key in (
            "slot_no",
            "seed",
            "seq",
            "seat",
            "role",
            "category",
            "subcategory",
            "kind",
            "phase",
            "pool",
            "actual",
            "challenge",
            "candidates",
            "candidates_sha256",
            "proof",
            "identity",
            "top_dependency",
            "cause",
            "required",
            "witness_selection",
        ):
            if key not in point:
                return f"missing_{key}"
        if str(point["role"]) not in ROLES:
            return "bad_role"
        category = str(point["category"])
        if category not in QUERY_TYPES:
            return "bad_category"
        if str(point["pool"]) not in ("potential", "control"):
            return "bad_pool"
        kind = str(point["kind"])
        if query_type(kind) != category:
            return "category_kind"
        if str(point["phase"]) not in PHASES:
            return "bad_phase"
        subcategory = str(point["subcategory"])
        if subcategory not in PILOT2_SUBCATEGORY_ORDER[category]:
            return "bad_subcategory"
        if category == "play" and subcategory != str(point["phase"]):
            return "play_subcategory"
        if category == "respond_rescue":
            expected = pilot2_query_subcategory(
                kind, cause=point.get("cause"), required=point.get("required")
            )
            if expected != subcategory:
                return "respond_subcategory"
        if str(point["identity"]) not in weights.CORRECTION_IDENTITIES:
            return "bad_identity"
        if point.get("required") is not None and not isinstance(
            point.get("required"), str
        ):
            return "required_type"
        if not (0 <= int(point["seat"]) < 3):
            return "seat_range"
        candidates = point["candidates"]
        if not isinstance(candidates, Sequence) or isinstance(candidates, (str, bytes)):
            return "candidates_type"
        if not candidates:
            return "candidates_empty"
        for index, row in enumerate(candidates):
            if not isinstance(row, Mapping):
                return f"candidate_{index}_not_mapping"
            if int(row.get("index", -1)) != index:
                return f"candidate_{index}_index"
            for key in ("action", "class", "signature", "v16_score", "features"):
                if key not in row:
                    return f"candidate_{index}_missing_{key}"
        if _pilot2_digest([row["action"] for row in candidates]) != str(
            point["candidates_sha256"]
        ):
            return "candidates_digest"
        actual = point["actual"]
        challenge = point["challenge"]
        if not isinstance(actual, Mapping) or not isinstance(challenge, Mapping):
            return "actions_not_mapping"
        actual_index = int(actual["index"])
        challenge_index = int(challenge["index"])
        if not 0 <= actual_index < len(candidates):
            return "actual_index"
        if not 0 <= challenge_index < len(candidates):
            return "challenge_index"
        if actual_index == challenge_index:
            return "actual_challenge_same_index"
        if candidates[actual_index]["action"] != actual["action"]:
            return "actual_action"
        if candidates[challenge_index]["action"] != challenge["action"]:
            return "challenge_action"
        if actual["action"] == challenge["action"]:
            return "actual_challenge_same_action"
        if challenge.get("class") != candidates[challenge_index]["class"]:
            return "challenge_class"
        if challenge.get("signature") != candidates[challenge_index]["signature"]:
            return "challenge_signature"
        proof = point["proof"]
        if int(proof.get("chosen_index", -1)) != actual_index:
            return "proof_chosen_index"
        if proof.get("classification") != "witness":
            return "proof_not_witness"
        recomputed = pilot2_first_choice_proof(
            candidates, actual_index, identity=str(point["identity"])
        )
        if recomputed["classification"] != proof.get("classification"):
            return "proof_classification_mismatch"
        match = next(
            (
                record
                for record in recomputed["alternatives"]
                if int(record["alternative_index"]) == challenge_index
            ),
            None,
        )
        if match is None or match["classification"] != "witness":
            return "challenge_not_witness"
        if match["alternative_class"] != challenge.get("class"):
            return "challenge_class_mismatch"
        if match["signature"] != challenge.get("signature"):
            return "challenge_signature_mismatch"
        if match["passing_tier"] != challenge.get("passing_tier"):
            return "challenge_tier_mismatch"
        if abs(float(match["margin"]) - float(challenge["margin"])) > PILOT2_PROOF_TOL:
            return "challenge_margin_mismatch"
        strongest = challenge.get("strongest_competitor")
        if not isinstance(strongest, Mapping) or match["strongest_competitor"] is None:
            return "missing_strongest"
        for key in ("class", "index"):
            if strongest.get(key) != match["strongest_competitor"][key]:
                return f"strongest_{key}"
        for key in ("score", "own_score"):
            if (
                abs(
                    float(strongest[key])
                    - float(match["strongest_competitor"][key])
                )
                > PILOT2_PROOF_TOL
            ):
                return f"strongest_{key}"
        selection = point["witness_selection"]
        if not isinstance(selection, Mapping):
            return "bad_witness_selection"
        if str(challenge["signature"]) not in list(
            selection.get("signatures") or ()
        ):
            return "challenge_signature_not_selected"
        if str(challenge["class"]) not in list(selection.get("classes") or ()):
            return "challenge_class_not_selected"
        problem = pilot2_top_snapshot_problem(point)
        if problem is not None:
            return problem
        outer = pilot2_outer_cause_problem(point)
        if outer is not None:
            return outer
        return None
    except Exception as error:  # noqa: BLE001 - fail-closed 成问题字符串
        return f"error:{type(error).__name__}:{error}"


def pilot2_quota_summary(points: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """S2 384 点配额摘要（纯函数；S3 读冻结清单时复核，不读缓存 ``quota_complete``）。"""
    deals = [pilot2_seed_int(point["seed"]) for point in points]
    counts: dict[int, int] = {}
    for seed in deals:
        counts[seed] = counts.get(seed, 0) + 1
    return {
        "points": len(points),
        "unique_deals": len(counts),
        "per_deal_max": max(counts.values(), default=0),
        "role_counts": {
            role: sum(1 for point in points if str(point["role"]) == role)
            for role in ROLES
        },
        "category_counts": {
            category: sum(1 for point in points if str(point["category"]) == category)
            for category in QUERY_TYPES
        },
        "subcategory_counts": {
            f"{category}|{subcategory}": sum(
                1
                for point in points
                if str(point["category"]) == category
                and str(point["subcategory"]) == subcategory
            )
            for category in QUERY_TYPES
            for subcategory in PILOT2_SUBCATEGORY_ORDER[category]
        },
        "control_counts": {
            f"{role}|{category}": sum(
                1
                for point in points
                if str(point["role"]) == role
                and str(point["category"]) == category
                and str(point["pool"]) == "control"
            )
            for role in ROLES
            for category in QUERY_TYPES
        },
        "pool_counts": {
            pool: sum(1 for point in points if str(point["pool"]) == pool)
            for pool in ("potential", "control")
        },
    }


def pilot2_quota_complete(summary: Mapping[str, Any]) -> bool:
    """预注册 384 点配额是否完整（240 / 96 / 48、每身份 128、对照 24、每副 ≤ 1）。"""
    expected_controls = {
        f"{role}|{category}": PILOT2_CONTROL_PER_ROLE[category]
        for role in ROLES
        for category in QUERY_TYPES
    }
    expected_subcategories = {
        f"{category}|{subcategory}": quota * len(ROLES)
        for category in QUERY_TYPES
        for subcategory, quota in PILOT2_SUBCATEGORY_QUOTAS[category].items()
    }
    expected_roles = {role: PILOT2_PER_ROLE for role in ROLES}
    expected_categories = {
        category: sum(PILOT2_SUBCATEGORY_QUOTAS[category].values()) * len(ROLES)
        for category in QUERY_TYPES
    }
    return (
        summary.get("points") == PILOT2_POINT_TOTAL
        and summary.get("unique_deals") == PILOT2_POINT_TOTAL
        and summary.get("per_deal_max") == 1
        and summary.get("role_counts") == expected_roles
        and summary.get("category_counts") == expected_categories
        and summary.get("subcategory_counts") == expected_subcategories
        and summary.get("control_counts") == expected_controls
        and summary.get("pool_counts") == {"potential": 360, "control": 24}
    )


def _pilot2_plan_row(point: Mapping[str, Any]) -> dict[str, Any]:
    """复核计划候选点（只读冻结清单 / 筛选读数；缺字段 / 类型错 ⇒ fail-closed）。"""
    role = str(point.get("role", ""))
    if role not in ROLES:
        raise ValueError(f"复核计划的身份层不在闭集里：{role!r}")
    slot_no = _pilot2_nonneg_int(point.get("slot_no"), "slot_no")
    seed = pilot2_seed_int(point.get("seed"))
    seq = _pilot2_nonneg_int(point.get("seq"), "seq")
    w = _pilot2_nonneg_int(point.get("W_s"), "W_s")
    l = _pilot2_nonneg_int(point.get("L_s"), "L_s")
    if w + l > SCREENING_CONTINUATIONS:
        raise ValueError(f"筛选 W_s + L_s = {w + l} 超过 {SCREENING_CONTINUATIONS} 条续播")
    row = dict(point)
    row.update(
        {
            "slot_no": slot_no,
            "seed": seed,
            "seq": seq,
            "role": role,
            "W_s": w,
            "L_s": l,
            "D_s": w - l,
        }
    )
    return row


def _pilot2_plan_key(row: Mapping[str, Any]) -> tuple[int, int, int, int]:
    """高潜力排序键（spec §5.2）：``D_s`` 降序 → ``gain_tie`` 哈希升序 → ``(seed, seq)`` 碰撞。"""
    seed = int(row["seed"])
    seq = int(row["seq"])
    role = str(row["role"])
    return (
        -int(row["W_s"]) + int(row["L_s"]),
        pilot2_hash("gain_tie", role, seed, seq),
        seed,
        seq,
    )


def pilot2_review_plan(
    points: Sequence[Mapping[str, Any]],
    *,
    high_total: int = PILOT2_REVIEW_HIGH_TOTAL,
    control_total: int = PILOT2_REVIEW_CONTROL_TOTAL,
    per_role: int = PILOT2_REVIEW_HIGH_PER_ROLE,
    global_high: int = PILOT2_REVIEW_GLOBAL_HIGH,
) -> dict[str, Any]:
    """**复核点选择**（spec §5.2；看结果不改）：360 潜力点 → 48 高潜力 + 24 对照。

    - 潜力点先按 ``(W_s − L_s) / 8 > 0``（即整数 ``D_s = W_s − L_s > 0``）过滤；
    - 每个身份层取排序（``D_s`` 降序 → ``gain_tie(role, seed, seq)`` 哈希升序 → ``(seed, seq)``
      升序）前 ``per_role`` = 8；再从剩余正收益点按同一排序全局取前 ``global_high`` = 24；
    - 对照点全部保留（``control_total`` = 24），**绝不借点**；
    - 任一身份不足 8、总数不足 48、对照不足 24 ⇒ ``quota_complete = False``（样本不足停止）。

    返回 ``{"high_potential", "control", "shortfall", "quota_complete", "counts", "rules"}``；
    名单按 ``slot_no`` 升序（摘要见 :func:`pilot2_review_plan_digest`）。
    """
    controls: list[dict[str, Any]] = []
    potentials: list[dict[str, Any]] = []
    for point in points:
        pool = str(point.get("pool", ""))
        row = _pilot2_plan_row(point)
        if pool == "control":
            row["pool"] = "control"
            controls.append(row)
        elif pool == "potential":
            row["pool"] = "potential"
            potentials.append(row)
        else:
            raise ValueError(f"池标记不在闭集里：{pool!r}")
    role_shortfall: dict[str, int] = {}
    if len(controls) > control_total:
        raise ValueError(f"对照点 {len(controls)} 多于预注册 {control_total}（绝不借点）")
    selected: list[dict[str, Any]] = []
    selected_slots: set[int] = set()
    for role in ROLES:
        positives = [
            row
            for row in potentials
            if row["role"] == role and int(row["W_s"]) - int(row["L_s"]) > 0
        ]
        ranked = sorted(positives, key=_pilot2_plan_key)
        taken = ranked[:per_role]
        role_shortfall[role] = per_role - len(taken)
        for row in taken:
            selected.append(row)
            selected_slots.add(int(row["slot_no"]))
    remaining = [
        row
        for row in potentials
        if int(row["W_s"]) - int(row["L_s"]) > 0 and int(row["slot_no"]) not in selected_slots
    ]
    remaining.sort(key=_pilot2_plan_key)
    global_taken = remaining[:global_high]
    high = selected + global_taken
    high.sort(key=lambda row: int(row["slot_no"]))
    controls.sort(key=lambda row: int(row["slot_no"]))
    total_shortfall = max(0, int(high_total) - len(high))
    global_shortfall = max(0, int(global_high) - len(global_taken))
    control_shortfall = max(0, int(control_total) - len(controls))
    quota_complete = (
        all(value == 0 for value in role_shortfall.values())
        and global_shortfall == 0
        and total_shortfall == 0
        and control_shortfall == 0
        and len(high) == int(high_total)
        and len(controls) == int(control_total)
    )
    for row in high:
        row["layer"] = "high_potential"
    for row in controls:
        row["layer"] = "control"
    return {
        "high_potential": high,
        "control": controls,
        "shortfall": {
            "per_role": role_shortfall,
            "global": global_shortfall,
            "total": total_shortfall,
            "control": control_shortfall,
        },
        "quota_complete": bool(quota_complete),
        "counts": {
            "potential_points": len(potentials),
            "positive_potential_points": sum(
                1
                for row in potentials
                if int(row["W_s"]) - int(row["L_s"]) > 0
            ),
            "high_potential": len(high),
            "control": len(controls),
        },
        "rules": {
            "filter": "(W_s - L_s) / 8 > 0（整数 D_s > 0）",
            "order": "D_s 降序 → hash(gain_tie; role, seed, seq) 升序 → (seed, seq) 升序",
            "per_role": int(per_role),
            "global": int(global_high),
            "high_total": int(high_total),
            "control_total": int(control_total),
            "controls": "24 对照全部保留、绝不借点",
        },
    }


def pilot2_review_plan_digest(plan: Mapping[str, Any]) -> str:
    """复核计划摘要：高潜力 / 对照名单（按 ``slot_no`` 升序）canonical JSON 的 sha256。"""

    def ordered(key: str) -> list[dict[str, Any]]:
        rows = [dict(row) for row in (plan.get(key) or ())]
        return sorted(
            rows,
            key=lambda row: (
                int(row.get("slot_no", -1)),
                pilot2_seed_int(row.get("seed")),
                int(row.get("seq", -1)),
            ),
        )

    text = json.dumps(
        {"high_potential": ordered("high_potential"), "control": ordered("control")},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _pilot2_quantile_numerator(
    sorted_values: Sequence[int], q_num: int, q_den: int
) -> tuple[int, int]:
    """线性插值分位的**精确有理数分子 / 分母**（不转 float；qn/qd ∈ (0, 1)）。"""
    if not sorted_values:
        raise ValueError("分位数需要非空样本")
    if q_den <= 0 or not (0 < q_num < q_den):
        raise ValueError(f"分位必须是 (0, 1) 内的精确有理数：{q_num}/{q_den}")
    count = len(sorted_values)
    position = q_num * (count - 1)
    low = position // q_den
    remainder = position % q_den
    if remainder == 0:
        return int(sorted_values[low]), 1
    return (
        int(sorted_values[low]) * (q_den - remainder)
        + int(sorted_values[low + 1]) * remainder,
        q_den,
    )


def pilot2_integer_layer(
    points: Sequence[Mapping[str, Any]],
    *,
    resamples: int = CLUSTER_BOOTSTRAP_RESAMPLES,
    seed: int = CLUSTER_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """**整数判门单层读数**（spec §5.4）：按整副 ``seed`` 的整数净胜 ``D = W − L``。

    - 每个点 ``{"seed", "W", "L"}``；每副 ≤ 1 点（重复 / 不可解析 seed ⇒ fail-closed）；
    - 每副 ``seed`` 转成**整数**按数值升序；**独立初始化** ``random.Random(seed)``，每次
      ``rng.randrange(N)`` 抽 **N** 副（N = 该层独立副数）、有放回、每副 24 条一起进；
      2000 次记整数净胜总和 ``T_b`` 并排序；
    - 分位按精确有理数：2.5% = ``(s[49] + 39 × s[50]) / 40``，97.5% =
      ``(39 × s[1949] + s[1950]) / 40``；
    - 旧 :func:`gate_verdict` 的浮点比较**不用于**本函数（旧函数原样保留）。
    """
    rows = list(points)
    by_deal: dict[int, int] = {}
    total_w = total_l = 0
    positive_points = negative_points = zero_points = tie_points = same_points = 0
    for point in rows:
        deal = pilot2_seed_int(point.get("seed"))
        if deal in by_deal:
            raise ValueError(f"重复 seed {deal}（每副 ≤ 1 点；重复 fail-closed）")
        w = _pilot2_nonneg_int(point.get("W"), "W")
        l = _pilot2_nonneg_int(point.get("L"), "L")
        if w + l > REVIEW_CONTINUATIONS:
            raise ValueError(f"W + L = {w + l} 超过 {REVIEW_CONTINUATIONS} 条复核续播")
        difference = w - l
        by_deal[deal] = difference
        total_w += w
        total_l += l
        if difference > 0:
            positive_points += 1
        elif difference < 0:
            negative_points += 1
        else:
            zero_points += 1
            if w > 0:
                tie_points += 1
            else:
                same_points += 1
    if isinstance(resamples, bool) or not isinstance(resamples, int) or resamples <= 0:
        raise ValueError(f"resamples 必须是正整数：{resamples!r}")
    deals = len(by_deal)
    if deals == 0:
        return {
            "points": len(rows),
            "deals": 0,
            "total_W": 0,
            "total_L": 0,
            "sum_D": 0,
            "positive_points": 0,
            "negative_points": 0,
            "zero_points": 0,
            "tie_points": 0,
            "same_win_same_loss_points": 0,
            "positive_deals": 0,
            "negative_deals": 0,
            "zero_deals": 0,
            "positive_total": 0,
            "largest_deal_positive": 0,
            "single_deal_share": {
                "numerator": 0,
                "denominator": 0,
                "within_cap": False,
            },
            "leave_one_deal_out_min": None,
            "leave_one_deal_out_positive": False,
            "ci_low": {"numerator": 0, "denominator": 1, "positive": False},
            "ci_high": {"numerator": 0, "denominator": 1, "negative": False},
            "bootstrap": {
                "resamples": int(resamples),
                "seed": int(seed),
                "draws_per_resample": 0,
                "draw": "random.Random(seed); rng.randrange(N) × N 副（有放回；每副整副进）",
            },
            "display": {"mean": None, "ci95": None, "R_per_point": REVIEW_CONTINUATIONS},
        }
    keys = sorted(by_deal)
    rng = random.Random(int(seed))
    totals: list[int] = []
    for _ in range(int(resamples)):
        total = 0
        for _draw in range(deals):
            total += by_deal[keys[rng.randrange(deals)]]
        totals.append(total)
    totals.sort()
    low_num, low_den = _pilot2_quantile_numerator(
        totals, *PILOT2_GATE_BOOTSTRAP_LOWER_QUANTILE
    )
    high_num, high_den = _pilot2_quantile_numerator(
        totals, *PILOT2_GATE_BOOTSTRAP_UPPER_QUANTILE
    )
    sum_d = sum(by_deal.values())
    positive_total = sum(value for value in by_deal.values() if value > 0)
    largest = max((value for value in by_deal.values() if value > 0), default=0)
    leave_one = [sum_d - value for value in by_deal.values()]
    denominator = deals * REVIEW_CONTINUATIONS
    return {
        "points": len(rows),
        "deals": deals,
        "total_W": total_w,
        "total_L": total_l,
        "sum_D": sum_d,
        "positive_points": positive_points,
        "negative_points": negative_points,
        "zero_points": zero_points,
        "tie_points": tie_points,
        "same_win_same_loss_points": same_points,
        "positive_deals": sum(1 for value in by_deal.values() if value > 0),
        "negative_deals": sum(1 for value in by_deal.values() if value < 0),
        "zero_deals": sum(1 for value in by_deal.values() if value == 0),
        "positive_total": positive_total,
        "largest_deal_positive": largest,
        "single_deal_share": {
            "numerator": largest,
            "denominator": positive_total,
            "within_cap": PILOT2_GATE_SINGLE_DEAL_DENOMINATOR * largest <= positive_total,
        },
        "leave_one_deal_out_min": min(leave_one),
        "leave_one_deal_out_positive": all(value > 0 for value in leave_one),
        "ci_low": {"numerator": low_num, "denominator": low_den, "positive": low_num > 0},
        "ci_high": {"numerator": high_num, "denominator": high_den, "negative": high_num < 0},
        "bootstrap": {
            "resamples": int(resamples),
            "seed": int(seed),
            "draws_per_resample": deals,
            "draw": "random.Random(seed) 独立初始化；每次 rng.randrange(N) 抽 N 副（有放回；每副整副进）",
            "sorted_seed_order": "每副 seed 转整数按数值升序",
        },
        "display": {
            "mean": sum_d / denominator,
            "ci95": [
                low_num / (low_den * denominator),
                high_num / (high_den * denominator),
            ],
            "R_per_point": REVIEW_CONTINUATIONS,
        },
    }


def pilot2_integer_gate(
    high_points: Sequence[Mapping[str, Any]],
    control_points: Sequence[Mapping[str, Any]],
    *,
    resamples: int = CLUSTER_BOOTSTRAP_RESAMPLES,
    seed: int = CLUSTER_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """**新协议整数判门**（spec §5.4）：五门只看 48 副高潜力层；对照 24 副单报。

    五门 = ``ΣD > 0``；整数 bootstrap 2.5% 分位下界 > 0；≥10 副 ``D > 0``；留一副外
    ``ΣD − D_i > 0`` 对所有 i；``4 × max(D⁺) ≤ ΣD⁺``。``control_neg`` =
    对照 97.5% 分位上界 < 0。最终 ``pass`` 需 :func:`pilot2_final_verdict` 再合取
    ``data_valid ∧ quota_complete``。
    """
    high = pilot2_integer_layer(high_points, resamples=resamples, seed=seed)
    control = pilot2_integer_layer(control_points, resamples=resamples, seed=seed)
    checks = {
        "mean_positive": high["deals"] > 0 and high["sum_D"] > 0,
        "cluster_ci_low_positive": high["deals"] > 0 and bool(high["ci_low"]["positive"]),
        "enough_positive_deals": high["positive_deals"] >= PILOT2_GATE_MIN_POSITIVE_DEALS,
        "leave_one_deal_out_positive": high["deals"] > 0
        and bool(high["leave_one_deal_out_positive"]),
        "single_deal_share_within_cap": high["deals"] > 0
        and bool(high["single_deal_share"]["within_cap"]),
    }
    control_neg = control["deals"] > 0 and bool(control["ci_high"]["negative"])
    return {
        "high_potential": high,
        "control": control,
        "checks": checks,
        "five_gates": all(checks.values()),
        "control_neg": bool(control_neg),
        "thresholds": {
            "min_positive_deals": PILOT2_GATE_MIN_POSITIVE_DEALS,
            "max_single_deal_share": MAX_SINGLE_DEAL_SHARE,
            "single_deal_cap": "4 × max(D_i⁺) ≤ ΣD_i⁺（整数）",
            "bootstrap_resamples": int(resamples),
            "bootstrap_seed": int(seed),
            "bootstrap_draws_per_resample": "N = 该层独立副数（高潜力 48 / 对照 24）",
            "bootstrap_lower_quantile": list(PILOT2_GATE_BOOTSTRAP_LOWER_QUANTILE),
            "bootstrap_upper_quantile": list(PILOT2_GATE_BOOTSTRAP_UPPER_QUANTILE),
            "quantile_rule": "精确有理数：2.5% = (s[49] + 39 × s[50]) / 40；"
            "97.5% = (39 × s[1949] + s[1950]) / 40；不转 float",
        },
        "note": "新协议整数 D = W − L；旧 gate_verdict 的浮点比较与 pass 字段不用于本协议",
    }


def pilot2_final_verdict(
    gate: Mapping[str, Any],
    *,
    data_valid: bool,
    quota_complete: bool,
) -> dict[str, Any]:
    """**最终判词**（spec §5.4 / §5.5）：``pass = data_valid ∧ quota_complete ∧ five_gates ∧ not control_neg``。

    四部分必须同时成立；失败原因逐项写清（``data_invalid`` / ``quota_incomplete`` /
    ``gate:<检查名>`` / ``control_neg``）。不看任何缓存 ``pass`` 字段。

    S3 复验 P1（fail-closed）：五门**逐个名字**检查 ``is True``；删除唯一失败的检查
    （或任何检查缺键 / 非 bool）都按不通过处理，绝不让 ``all(剩余值)`` 变成真。
    """
    raw_checks = gate.get("checks") if isinstance(gate, Mapping) else None
    if not isinstance(raw_checks, Mapping):
        raw_checks = {}
    checks = {
        name: raw_checks.get(name) is True for name in PILOT2_GATE_CHECK_NAMES
    }
    missing_checks = [
        name for name in PILOT2_GATE_CHECK_NAMES if name not in raw_checks
        or not isinstance(raw_checks.get(name), bool)
    ]
    five = all(checks.values())
    control_raw = gate.get("control_neg") if isinstance(gate, Mapping) else None
    control_valid = isinstance(control_raw, bool)
    control_neg = control_raw is True
    data_ok = data_valid is True
    quota_ok = quota_complete is True
    reasons: list[str] = []
    if not data_ok:
        reasons.append("data_invalid")
        if not isinstance(data_valid, bool):
            reasons.append("data_valid_invalid")
    if not quota_ok:
        reasons.append("quota_incomplete")
        if not isinstance(quota_complete, bool):
            reasons.append("quota_complete_invalid")
    for name in PILOT2_GATE_CHECK_NAMES:
        if not checks[name]:
            reasons.append(f"gate:{name}")
    if missing_checks:
        reasons.append("gate_checks_incomplete")
    if not control_valid:
        reasons.append("control_neg_invalid")
    if control_neg:
        reasons.append("control_neg")
    return {
        "data_valid": data_ok,
        "quota_complete": quota_ok,
        "five_gates": five,
        "checks": checks,
        "missing_checks": missing_checks,
        "control_neg": control_neg,
        "control_neg_valid": control_valid,
        "pass": data_ok
        and quota_ok
        and five
        and control_valid
        and not control_neg,
        "reasons": reasons,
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

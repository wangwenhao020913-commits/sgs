"""评估基础设施（票 13；spec §2.1–§2.9 / §7.2）。

**不进 ``src/``**：评估是仓库工具，不是发行包的一部分（与 ``tools/sgs_batch`` 同层；
它要跑进程池、读 git、起子进程，``src/sgs`` 的源码纪律禁这三样）。用法::

    PYTHONPATH=tools .venv/bin/python -m ai_eval quick --baseline ai-v0 --out runs/q.json

``PYTHONPATH=tools`` 是**必须**的：``.venv`` 是 editable 只指 ``src/``，漏写会
``No module named ai_eval``——响亮失败，不是静默打错版本（spec §2.9）。

公开面分四组：

- **判决批**：:func:`derive_batch` / :func:`derive_sealed_batch` /
  :func:`identity_quota` / :func:`seat_zero_identity` / :func:`is_reserved_seed`
  （spec §2.7）；命名批 :func:`derive_qeval_batch` / :func:`derive_veval_batch` /
  :func:`derive_teacher_batch`（`ddz-teacher-pilot-2`，ai-v18-pilot2 票 02；
  `ddz-teacher-pilot-3`，ai-v18-v-teacher 票 03）；
- **统计纯函数**：:func:`paired_diff_ci` / :func:`noise_floor` / :func:`by_identity`
  （spec §2.3 / §2.5）；
- **漏动作口径**：:class:`DecisionFact` / :func:`count_misses` / :func:`fact_from_query`
  （spec §2.11；票 15 的 ``live`` 同源复用）；
- **三档评估命令**：:func:`run_quick` / :func:`run_promote` / :func:`run_seal` + :func:`main`
  （spec §2.8 / §2.9）与版本加载器 :func:`load_version`（spec §2.6；旧版本对未知
  ``QueryKind`` 的 fail-closed 兼容层在 :mod:`ai_eval.compat`，票 36）；
- **实机读数**：:func:`run_live` / :func:`render_live`（spec §5；一局 journal + meta，
  不判 verdict、不打胜率）。
- **回放台**：:func:`run_replay` / :func:`render_replay`（`ai-view` 票 03；explain /
  score / godview 共用一次引擎重放，不判 verdict、不打胜率）。
- **局势读数**：:func:`run_curve` / :func:`events_between` / :func:`prior_for_players`
  （`ai-view` 票 09；四类结局概率 + 局面曲线 + 事件打点，不判 verdict、不进决策）。
- **金标与导演**（`ai-qeval` 票 05）：:func:`reference_game` / :func:`directed_game` /
  :func:`point_query`（重放到决定点、注入引擎 Action、续播到终局）与 :func:`run_qgold`
  （50 点 × 全候选 × R=16 的反事实 rollout + Q 一致性读数；只开 ``qeval-gold-1``）。
- **sealed 考卷与双读数**（`ai-qeval` 票 06）：:func:`run_qsealed`（768 副考卷 + 所选 Q / 悔值 +
  胜率护栏；一次用后退役）；阈值在 :mod:`ai_eval.qthresholds`，canary 在 :mod:`ai_eval.qcanary`。
- **版本报告**（`ai-qeval` 票 07）：:func:`run_qreport`（``q-eval-vN`` 的静态 HTML + 全量 JSON；
  因素总表 / 技能表 / 质量三件 / 可疑项 / reaction / review 字段；模块在 :mod:`ai_eval.qreport`）。
- **牌桌只读观战**（`ai-qeval` 票 08）：:func:`plan_watch` / :func:`watch_run`（按
  ``(seed, seq, seat, version)`` 把一次考试作答导成普通 run；模块在 :mod:`ai_eval.watch`）。
- **局势打分（V 读数）**（`ai-value` 票 01）：:func:`v_readout` / :func:`v_value` /
  :class:`VReading` / :data:`V_EVAL_V1`（`q-eval-v1` 的 ``s|`` 局面项派生读数；只读、
  不进决策；模块在 :mod:`ai_eval.vreadout`）。
- **V 校准报告**（`ai-value` 票 02）：:func:`run_vreadout` / :func:`build_vreport` /
  :func:`render_vreport_md`（``vval-1`` 验证批的 log loss / Brier / ECE + V0b 参考读数；
  JSON + Markdown；只读、不跑对局；模块在 :mod:`ai_eval.vreport`）。
"""

from .cases import CasesResult, run_cases
from .curve import CurveGame, CurveReport, events_between, prior_for_players, run_curve
from .cli import main
from .decisions import Divergence, decision_diff, diff_decisions
from .director import (
    DirectedResult,
    Point,
    canonical_action,
    directed_engine,
    directed_game,
    point_query,
    reference_game,
    top_dependency_declarations,
)
from .doudizhu import DoudizhuDeal, doudizhu_deal, doudizhu_spec, seat_side, seat_won
from .gold import (
    GOLD_BATCH,
    GOLD_POINTS,
    GOLD_ROLLOUTS,
    build_report,
    continuation_seed,
    gold_pool,
    load_gold,
    render_summary_md,
    run_qgold,
    sample_points,
    select_gold_points,
)
from .errors import AiEvalError, AiEvalRunError, AiEvalSpecError, AiVersionError
from .live import LiveReading, render_live, run_live
from .misses import DecisionFact, MissCounts, count_misses, fact_from_query
from .qcanary import CANARY_BATCH, run_qcanary
from .qexam import run_qexam
from .qmodels import Q_EVAL_V1, Q_EVAL_V1_META, q_model
from .qreadout import ANCHOR_MODEL, QModel, q_anchor, q_features, q_state_features, q_value
from .qreport import run_qreport
from .qsealed import (
    SEALED_BATCH,
    SEALED_REPORT_SCHEMA,
    SEALED_SCHEMA,
    run_qguardrail_pilot,
    run_qsealed,
)
from .replay import ReplayReport, render_replay, run_replay
from .seeds import (
    NamedBatch,
    QEVAL_BATCHES,
    REGISTERED_SEED_BANDS,
    SeedBatch,
    TEACHER_BATCHES,
    VEVAL_BATCHES,
    derive_batch,
    derive_qeval_batch,
    derive_sealed_batch,
    derive_teacher_batch,
    derive_veval_batch,
    identity_quota,
    is_registered_band_seed,
    is_reserved_seed,
    seat_zero_identity,
)
from .run import run_promote, run_quick, run_seal
from .stats import PairedComparison, by_identity, compare_pairs, noise_floor, paired_diff_ci
from .versions import LoadedVersion, load_version
from .vreadout import V_EVAL_V1, VModel, VReading, v_readout, v_value
from .vreport import (
    VREPORT_SCHEMA,
    VVAL_BATCH,
    build_vreport,
    render_vreport_md,
    run_vreadout,
)
from .watch import WatchPlan, WatchRun, ensure_watch_run, plan_watch, watch_name, watch_run

__all__ = (
    "AiEvalError",
    "AiEvalRunError",
    "AiEvalSpecError",
    "AiVersionError",
    "ANCHOR_MODEL",
    "CasesResult",
    "CurveGame",
    "CurveReport",
    "Divergence",
    "DecisionFact",
    "DirectedResult",
    "DoudizhuDeal",
    "GOLD_BATCH",
    "GOLD_POINTS",
    "GOLD_ROLLOUTS",
    "LoadedVersion",
    "LiveReading",
    "MissCounts",
    "NamedBatch",
    "PairedComparison",
    "Point",
    "QEVAL_BATCHES",
    "Q_EVAL_V1",
    "Q_EVAL_V1_META",
    "QModel",
    "REGISTERED_SEED_BANDS",
    "ReplayReport",
    "CANARY_BATCH",
    "SEALED_BATCH",
    "SEALED_REPORT_SCHEMA",
    "SEALED_SCHEMA",
    "SeedBatch",
    "TEACHER_BATCHES",
    "VEVAL_BATCHES",
    "build_report",
    "by_identity",
    "canonical_action",
    "compare_pairs",
    "continuation_seed",
    "count_misses",
    "decision_diff",
    "directed_game",
    "directed_engine",
    "doudizhu_deal",
    "doudizhu_spec",
    "events_between",
    "diff_decisions",
    "derive_batch",
    "derive_qeval_batch",
    "derive_sealed_batch",
    "derive_teacher_batch",
    "derive_veval_batch",
    "fact_from_query",
    "gold_pool",
    "identity_quota",
    "is_registered_band_seed",
    "is_reserved_seed",
    "load_gold",
    "main",
    "load_version",
    "noise_floor",
    "paired_diff_ci",
    "point_query",
    "prior_for_players",
    "q_anchor",
    "q_features",
    "q_model",
    "q_state_features",
    "q_value",
    "reference_game",
    "render_live",
    "render_replay",
    "render_summary_md",
    "run_cases",
    "run_curve",
    "run_live",
    "run_promote",
    "run_qcanary",
    "run_qexam",
    "run_qgold",
    "run_qguardrail_pilot",
    "run_qsealed",
    "run_qreport",
    "run_quick",
    "run_replay",
    "run_seal",
    "sample_points",
    "select_gold_points",
    "seat_side",
    "seat_won",
    "seat_zero_identity",
    "top_dependency_declarations",
    "V_EVAL_V1",
    "VModel",
    "VReading",
    "VREPORT_SCHEMA",
    "VVAL_BATCH",
    "build_vreport",
    "render_vreport_md",
    "run_vreadout",
    "v_readout",
    "v_value",
    "WatchPlan",
    "WatchRun",
    "ensure_watch_run",
    "plan_watch",
    "watch_name",
    "watch_run",
)

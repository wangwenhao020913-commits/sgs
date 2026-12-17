"""``python -m ai_eval`` 的参数解析 / 摘要 / 退出码（票 13；spec §2.9 / §2.8）。

退出码（与 ``sgs_batch`` 同口径）：

- **0**：跑完且 ``errors == 0``；
- **1**：评估**运行期**失败——有对局报错 / worker 崩溃 / 用例子进程起不来（重跑可能变好，
  但结论不可用）；
- **2**：参数、规格、版本加载错误（缺 tag 是这一类——**没有**"静默打回 HEAD"）。

``errors`` 只数**真正的崩溃**（票 36）：旧版本对"它打 tag 之后才新增的 ``QueryKind``"
走兼容层的**合法放弃**，记进 ``capability_gaps``，既不进 ``errors``、也不改退出码；
摘要行用 ``gaps=N`` 标出，非 0 时另起一行按版本 / 类型展开（见 `ai_eval.compat`）。

摘要恒走 stderr（JSON 走 ``--out``，省略时走 stdout）：``seal`` 的摘要同样只有聚合
（批名 / 摘要 / 逐版本胜率），**不打印逐种子**（spec §2.4 B）。

例外是 ``live``（实机读数，spec §5）：它不产 JSON、不判 verdict、不打胜率，两行摘要与空
报账表直接写 **stdout**，供人 / agent 原地转写。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from sgs.data import DataLoadError
from sgs_batch import BatchSpecError, BatchWorkerError

from .curve import (
    DEFAULT_DEALS as CURVE_DEALS,
    DEFAULT_PLAYERS as CURVE_PLAYERS,
    DEFAULT_DECK_PROFILE as CURVE_DECK_PROFILE,
    batch_from_seeds,
    default_batch,
    run_curve,
)
from .errors import AiEvalError, AiEvalRunError
from .gold import GOLD_BATCH, GOLD_POINTS, GOLD_ROLLOUTS, run_qgold
from .live import DEFAULT_RUNS_DIR, render_live, run_live
from .qcanary import CANARY_BATCH, run_qcanary
from .qexam import run_qexam
from .qsealed import SEALED_BATCH, run_qguardrail_pilot, run_qsealed
from .qreport import DEFAULT_HTML, DEFAULT_REPORT, run_qreport
from .vreport import VVAL_BATCH, run_vreadout
from .watch import watch_run
from .replay import PUBLIC_WINDOW, render_replay, run_replay
from .run import run_promote, run_quick, run_seal
from .versions import HEURISTIC_PATH, load_version, repository_root

__all__ = ["main"]

DEFAULT_DEALS = {"quick": 128, "promote": 768}
"""判决批的缺省副数（spec §2.5）；``seal`` 的 1024 写死在 ``run.SEAL_DEALS``。"""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ai_eval",
        description="AI 评估：判决批上的决策 diff / 配对胜率差 / 封印聚合（spec §2.9）。",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def _common(
        sub: argparse.ArgumentParser, *, deals: int | None = None
    ) -> None:
        if deals is not None:
            sub.add_argument(
                "--deals",
                type=int,
                default=deals,
                help=f"判决批的副数（缺省 {deals}；测试用 4 副这种极小集）。",
            )
        sub.add_argument("--workers", type=int, default=1, help="进程数 1..8（默认 1）。")
        sub.add_argument(
            "--out", type=Path, default=None, help="结果 JSON 路径；省略 = 写 stdout。"
        )

    quick = commands.add_parser("quick", help="快检：128 副的决策 diff（不看胜负）。")
    quick.add_argument("--baseline", required=True, help="父版本 ref（tag，如 ai-v0）。")
    quick.add_argument(
        "--candidate-ref", default="HEAD", help="被评估的提交 ref（缺省 HEAD）。"
    )
    _common(quick, deals=DEFAULT_DEALS["quick"])
    quick.add_argument(
        "--no-cases", action="store_true", help="不跑 tests/test_ai_cases.py（cases 记为未测）。"
    )
    quick.add_argument(
        "--predicted-kind",
        action="append",
        default=[],
        help="预注册的询问类型（可重复）；给出后才判 diff_attributed。",
    )

    promote = commands.add_parser(
        "promote", help="晋级：换座配对 ×（父版本 + 原点基线）+ diff + 分身份。"
    )
    promote.add_argument("--baseline", required=True, help="父版本 ref（如 ai-vN）。")
    promote.add_argument("--anchor", required=True, help="原点基线 ref（如 ai-v0）。")
    promote.add_argument(
        "--candidate-ref", default="HEAD", help="被评估的提交 ref（缺省 HEAD）。"
    )
    _common(promote, deals=DEFAULT_DEALS["promote"])
    promote.add_argument(
        "--no-cases", action="store_true", help="不跑 tests/test_ai_cases.py（cases 记为未测）。"
    )
    promote.add_argument(
        "--predicted-kind",
        action="append",
        default=[],
        help="预注册的询问类型（可重复）；给出后才判 diff_attributed。",
    )

    seal = commands.add_parser(
        "seal", help="封印：1024 副固定批、只出聚合、不打印逐种子。"
    )
    seal.add_argument("--batch", required=True, help="封印批名字（如 sealed-1，用一次退役）。")
    seal.add_argument(
        "--versions",
        nargs="+",
        required=True,
        help="参与封印的版本 ref（至少一个；每个版本自身四副本对打）。",
    )
    # 副数**不暴露**：spec §2.4 B 的 1024 副写死，缩水就不是封印批了。
    _common(seal)

    live = commands.add_parser(
        "live", help="实机读数：一局 journal + meta 的两行摘要 + 空报账表（spec §5）。"
    )
    live.add_argument("--run", required=True, help="录像文件名（不含 .jsonl / .meta.json 后缀）。")
    live.add_argument(
        "--runs-dir",
        type=Path,
        default=DEFAULT_RUNS_DIR,
        help=f"录像目录（缺省 {DEFAULT_RUNS_DIR}）。",
    )

    curve = commands.add_parser(
        "curve",
        help="局势读数：四类结局概率 + 局面曲线 + 事件打点（ai-view 票 09；不进决策）。",
    )
    curve.add_argument(
        "--deals", type=int, default=CURVE_DEALS, help=f"副数（缺省 {CURVE_DEALS}）"
    )
    curve.add_argument(
        "--players", type=int, default=CURVE_PLAYERS, help=f"座位数（缺省 {CURVE_PLAYERS}）"
    )
    curve.add_argument(
        "--deck-profile", default=CURVE_DECK_PROFILE, help="牌堆档位（缺省 standard_108）"
    )
    curve.add_argument(
        "--seeds",
        default=None,
        help="开发 / 单测用：a:b 或逗号列表；省略 = HEAD 的 commit 派生批",
    )
    curve.add_argument("--out", type=Path, default=None, help="结果 JSON 路径；省略 = stdout")

    replay = commands.add_parser(
        "replay",
        help="回放台：一次引擎重放的 explain / score / godview（ai-view 票 03；spec §2.2）。",
    )
    replay.add_argument("run", help="录像文件名（不含 .jsonl / .meta.json 后缀）。")
    replay.add_argument(
        "--runs-dir",
        type=Path,
        default=DEFAULT_RUNS_DIR,
        help=f"录像目录（缺省 {DEFAULT_RUNS_DIR}）。",
    )
    replay.add_argument(
        "--explain",
        action="store_true",
        help="单步决策解释：输入 / 推断 / 剪枝 / 候选 / 对照五段。",
    )
    replay.add_argument(
        "--score",
        action="store_true",
        help="尺子：免费标签上的对数损失 / ECE / Brier（只统计当时还暗着的座位）。",
    )
    replay.add_argument(
        "--godview",
        action="store_true",
        help="上帝视角复盘：把错误判定与它的在位代价对齐。",
    )
    replay.add_argument(
        "--seq",
        type=int,
        default=None,
        help="只解释这一步（询问 seq 或动作记录 seq；与 --explain 同用）。",
    )
    replay.add_argument(
        "--seat",
        type=int,
        default=None,
        help="只解释这个座位的 AI 询问（与 --explain 同用）。",
    )
    replay.add_argument(
        "--window",
        type=int,
        default=PUBLIC_WINDOW,
        help=f"公开面窗口条数（缺省 {PUBLIC_WINDOW}）。",
    )

    qexam = commands.add_parser(
        "qexam",
        help="Q 考卷骨架：已登记命名批 + 斗地主产品建局表摘要（票 06 接读数）。",
    )
    qexam.add_argument(
        "--batch",
        required=True,
        help="已登记的 Q 尺子命名批（如 qeval-sealed-2；未知名字 fail-closed）。",
    )
    qexam.add_argument(
        "--versions",
        nargs="*",
        default=[],
        help="要加载的版本 ref（可省略；只记元数据、不跑对局）。",
    )
    qexam.add_argument(
        "--out", type=Path, default=None, help="结果 JSON 路径；省略 = 写 stdout。"
    )

    qgold = commands.add_parser(
        "qgold",
        help="Q 金标：50 点 × 全候选 × R=16 的反事实 rollout + Q 一致性读数（票 05）。",
    )
    qgold.add_argument(
        "--batch", default=GOLD_BATCH, help=f"金标批（只开 {GOLD_BATCH}；其余批 fail-closed）。"
    )
    qgold.add_argument(
        "--out", type=Path, default=None, help="金标样本 .jsonl.gz 输出路径（跑 rollout 时必填）。"
    )
    qgold.add_argument(
        "--from",
        dest="source",
        type=Path,
        default=None,
        help="已有的金标样本——只重算报告 / 人读稿，不重跑 rollout。",
    )
    qgold.add_argument(
        "--report", type=Path, default=None, help="读数报告 JSON 输出路径。"
    )
    qgold.add_argument(
        "--summary", type=Path, default=None, help="人读稿 markdown 输出路径。"
    )
    qgold.add_argument("--workers", type=int, default=1, help="进程数 1..8（默认 1）。")
    qgold.add_argument(
        "--points",
        type=int,
        default=GOLD_POINTS,
        help=f"决定点数（只给小步验证；默认 {GOLD_POINTS}，≠ 时 header 标 partial）。",
    )
    qgold.add_argument(
        "--rollouts",
        type=int,
        default=GOLD_ROLLOUTS,
        help=f"每候选续播局数 R（只给小步验证；默认 {GOLD_ROLLOUTS}，≠ 时 header 标 partial）。",
    )

    qcanary = commands.add_parser(
        "qcanary",
        help="Q 尺子 canary：留出批上现行启发式 vs 随机 / 合法放弃的 Q 方向读数（票 06）。",
    )
    qcanary.add_argument(
        "--batch",
        default=CANARY_BATCH,
        help=f"留出批（只开 {CANARY_BATCH}；sealed 不走 canary）。",
    )
    qcanary.add_argument("--out", type=Path, default=Path("runs/ai-q-eval/qeval-canary-1.report.json"))
    qcanary.add_argument("--summary", type=Path, default=Path("runs/ai-q-eval/qeval-canary-1.md"))
    qcanary.add_argument("--workers", type=int, default=4, help="进程数 1..8（默认 4）。")
    qcanary.add_argument(
        "--limit", type=int, default=None, help="只给小步验证（取批内前 N 个种子；header 标 partial）。"
    )

    qgpilot = commands.add_parser(
        "qgpilot",
        help="胜率护栏 δ pilot：留出批上的换座配对完整对局，只量配对差方差（票 06）。",
    )
    qgpilot.add_argument(
        "--batch", default="qeval-dev-1", help="留出批（只开 qeval-dev-1；不碰 sealed）。"
    )
    qgpilot.add_argument("--candidate-ref", default="HEAD", help="候选提交 ref（缺省 HEAD）。")
    qgpilot.add_argument("--baseline", default="ai-v14", help="父版本 ref（缺省 ai-v14）。")
    qgpilot.add_argument(
        "--out", type=Path, default=Path("runs/ai-q-eval/qeval-dev-1.guardrail-pilot.json")
    )
    qgpilot.add_argument("--workers", type=int, default=4, help="进程数 1..8（默认 4）。")
    qgpilot.add_argument("--limit", type=int, default=None, help="只给小步验证（前 N 副）。")

    qsealed = commands.add_parser(
        "qsealed",
        help="sealed 768 考卷 + 所选 Q / 悔值 + 胜率护栏（票 06；一次用后退役）。",
    )
    qsealed.add_argument(
        "--batch",
        default=SEALED_BATCH,
        help=f"已登记的 sealed 批（只开 {SEALED_BATCH}；一次用后退役）。",
    )
    qsealed.add_argument("--candidate-ref", default="HEAD", help="候选提交 ref（缺省 HEAD）。")
    qsealed.add_argument("--baseline", default="ai-v14", help="父 / 基线版本 ref（缺省 ai-v14）。")
    qsealed.add_argument(
        "--out",
        type=Path,
        default=Path("runs/ai-q-eval/qeval-sealed-2.exam.jsonl.gz"),
        help="sealed 样本 .jsonl.gz 路径。",
    )
    qsealed.add_argument(
        "--report",
        type=Path,
        default=Path("runs/ai-q-eval/qeval-sealed-2.report.json"),
        help="sealed 读数报告 JSON 路径。",
    )
    qsealed.add_argument(
        "--summary",
        type=Path,
        default=Path("runs/ai-q-eval/qeval-sealed-2.md"),
        help="sealed 人读稿 markdown 路径。",
    )
    qsealed.add_argument("--calibration-report", type=Path, default=None, help="校准报告覆盖路径。")
    qsealed.add_argument("--gold-report", type=Path, default=None, help="金标报告覆盖路径。")
    qsealed.add_argument("--canary-report", type=Path, default=None, help="canary 报告覆盖路径。")
    qsealed.add_argument("--workers", type=int, default=4, help="进程数 1..8（默认 4）。")

    qreport = commands.add_parser(
        "qreport",
        help="q-eval-vN 版本报告：元数据 / 因素总表 / 技能表 / 质量三件 / 可疑项 / reaction（票 07）。",
    )
    qreport.add_argument(
        "--report", type=Path, default=DEFAULT_REPORT, help="全量 JSON 输出路径。"
    )
    qreport.add_argument(
        "--html", type=Path, default=DEFAULT_HTML, help="单文件 HTML 输出路径（不起服务）。"
    )
    qreport.add_argument("--calibration-report", type=Path, default=None, help="校准报告覆盖路径。")
    qreport.add_argument("--gold-report", type=Path, default=None, help="金标报告覆盖路径。")
    qreport.add_argument("--canary-report", type=Path, default=None, help="canary 报告覆盖路径。")
    qreport.add_argument("--sealed-report", type=Path, default=None, help="sealed 报告覆盖路径（reaction 一节）。")
    qreport.add_argument("--manifest", type=Path, default=None, help="feature manifest 覆盖路径。")
    qreport.add_argument("--review", type=Path, default=None, help="review 字段覆盖路径。")
    qreport.add_argument(
        "--train-samples",
        type=Path,
        default=None,
        help="train 样本 .jsonl.gz（恒定 / 共线键扫描；缺文件则跳过共线判定）。",
    )
    qreport.add_argument(
        "--json", action="store_true", help="把全量 JSON 打印到 stdout（报告仍写 --report / --html）。"
    )
    qreport.add_argument(
        "--watch-base",
        default=None,
        help="牌桌只读观战入口的基 URL（缺省 http://127.0.0.1:8100/；起服务换端口时改这里）。",
    )

    vreadout = commands.add_parser(
        "vreadout",
        help="V 局势打分校准报告：vval-1 的 log loss / Brier / ECE（只读；不跑对局）。",
    )
    vreadout.add_argument(
        "--batch",
        default=VVAL_BATCH,
        help=f"V 验证批（只开 {VVAL_BATCH}；其余批 fail-closed）。",
    )
    vreadout.add_argument(
        "--samples",
        type=Path,
        default=Path("runs/ai-value/vval-1.samples.jsonl.gz"),
        help="vval-1 样本 .jsonl.gz 路径（sgs.qeval.samples.v1）。",
    )
    vreadout.add_argument(
        "--report",
        type=Path,
        default=Path("runs/ai-value/v-eval-v1.report.json"),
        help="校准报告 JSON 输出路径。",
    )
    vreadout.add_argument(
        "--summary",
        type=Path,
        default=Path("runs/ai-value/v-eval-v1.md"),
        help="校准报告人读稿 markdown 输出路径。",
    )
    qwatch = commands.add_parser(
        "qwatch",
        help="考卷观战（票 08）：按 (seed, seq, seat, version) 导出一份检查点 run。",
    )
    qwatch.add_argument("--seed", type=int, required=True, help="参考对局种子。")
    qwatch.add_argument("--seq", type=int, required=True, help="考试点的 seq（那一问的序号）。")
    qwatch.add_argument("--seat", type=int, required=True, help="作答座位（0..2）。")
    qwatch.add_argument("--version", default="HEAD", help="作答版本 ref（缺省 HEAD）。")
    qwatch.add_argument(
        "--out-dir", type=Path, default=Path("runs"), help="录像目录（缺省 runs/）。"
    )
    qwatch.add_argument("--out", type=Path, default=None, help="结果 JSON 路径；省略 = 写 stdout。")
    return parser


def _warn_if_worktree_differs(candidate_ref: str) -> None:
    """工作树的启发式与 candidate 提交字节不同就警告一行：本批评估的是**提交字节**。"""
    try:
        candidate = load_version(candidate_ref)
    except AiEvalError:
        return  # 真正的加载失败在 run_* 里点名 ref 报错（这里不抢先吞掉错误语义）
    worktree = repository_root() / HEURISTIC_PATH
    if not worktree.exists():
        return
    digest = hashlib.sha256(worktree.read_bytes()).hexdigest()
    if digest != candidate.heuristic_sha256:
        print(
            f"警告：工作树的 {HEURISTIC_PATH} 与 candidate={candidate_ref}"
            f"（{candidate.commit[:12]}）不一致；本批评估的是**提交字节** {candidate.heuristic_sha256[:12]}。",
            file=sys.stderr,
        )


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="")


def _capability_gap_lines(result: dict[str, Any]) -> list[str]:
    """``gaps > 0`` 时补一行按版本 / 类型展开（票 36；不进 ``errors`` 的那本账）。"""
    gaps = result["capability_gaps"]
    if not gaps["total"]:
        return []
    parts = []
    for ref, entry in gaps["by_version"].items():
        if not entry["queries"]:
            continue
        detail = " ".join(f"{kind}={count}" for kind, count in sorted(entry["queries"].items()))
        parts.append(f"{ref}[{detail}]")
    return ["capability gaps（兼容层合法放弃，不计入 errors）：" + " ".join(parts)]


def _summary(result: dict[str, Any]) -> list[str]:
    """摘要行（恒走 stderr）；封印批也只有聚合，逐种子一律不出现。"""
    tier = result["tier"]
    seed_batch = result["seed_batch"]
    if tier == "curve":
        readings = result["readings"]
        events = result["event_counts"]
        return [
            f"curve batch={seed_batch['sha256'][:12]} deals={readings['games']}"
            f"/{seed_batch['deals']} samples={readings['samples']} "
            f"logloss={readings['log_loss']:.4f} brier={readings['brier']:.4f} "
            f"baseline_logloss={readings['baseline_log_loss']:.4f} "
            f"baseline_brier={readings['baseline_brier']:.4f}",
            f"events death={events.get('death', 0)} "
            f"hp_zero={events.get('hp_zero', 0)} "
            f"equip_change={events.get('equip_change', 0)}",
        ]
    if tier == "qexam":
        exam = result["exam"]
        lines = [
            f"qexam batch={seed_batch['name']} sha256={seed_batch['sha256'][:12]} "
            f"deals={exam['deals']} exam={exam['sha256'][:12]} "
            f"errors={result['errors']}"
        ]
        for entry in result["versions"]:
            lines.append(f"version={entry['ref']} commit={entry['commit'][:12]}")
        return lines
    gaps = result["capability_gaps"]
    head = (
        f"{tier} batch={seed_batch['sha256'][:12]} deals={seed_batch['deals']} "
        f"errors={result['errors']} gaps={gaps['total']}"
    )
    if tier == "quick":
        diff = result["decision_diff"]
        cases = result["cases"]
        return [
            f"{head} differing={diff['deals_differing']}/{seed_batch['deals']} "
            f"kinds={diff['first_divergence_by_kind']}",
            *_capability_gap_lines(result),
            f"candidate={result['candidate']['ref'][:12]} "
            f"baseline={result['baseline']['ref']} "
            f"cases={cases['passed']}/{cases['total']} "
            f"pass_with_options={result['miss_rate']['pass_with_options']}",
        ]
    if tier == "promote":
        diff = result["decision_diff"]
        baseline = result["vs_baseline"]
        anchor = result["vs_anchor"]
        verdict = result["verdict"]
        return [
            f"{head} differing={diff['deals_differing']}/{seed_batch['deals']} "
            f"kinds={diff['first_divergence_by_kind']}",
            *_capability_gap_lines(result),
            f"vs_baseline candidate={baseline['win_rate_candidate']} "
            f"baseline={baseline['win_rate_baseline']} diff={baseline['diff']} "
            f"ci95={baseline['ci95']}",
            f"vs_anchor diff={anchor['diff']} ci95={anchor['ci95']}",
            f"verdict cases_green={verdict['cases_green']} "
            f"non_inferior={verdict['non_inferior']} "
            f"anchor_non_inferior={verdict['anchor_non_inferior']} "
            f"diff_attributed={verdict['diff_attributed']}",
        ]
    lines = [
        f"seal batch={seed_batch.get('batch')} sha256={seed_batch['sha256'][:12]} "
        f"deals={seed_batch['deals']} errors={result['errors']} gaps={gaps['total']}"
    ]
    lines.extend(_capability_gap_lines(result))
    for entry in result["versions"]:
        lines.append(
            f"version={entry['ref']} commit={entry['commit'][:12]} "
            f"deals={entry['deals']} win_rate={entry['win_rate']} "
            f"ci95={entry['ci95']}"
        )
    return lines


def _gold_summary(result: dict[str, Any]) -> list[str]:
    """``qgold`` 的摘要行（恒走 stderr）：批 / 点数 / 分支 + 一致读数 + 成本。"""
    agreement = result["agreement"]
    counts = result["counts"]
    cost = result.get("cost") or {}
    top1 = agreement["top1"]
    distinct = agreement["top1_distinct"]
    pair = agreement["pairwise"]
    decided = pair["concordant"] + pair["discordant"]
    mae = agreement["mae"]["mean"]
    if cost:
        cost_line = (
            f"cost reference_games={cost.get('reference_games_s')}s "
            f"rollout={cost.get('rollout_s')}s workers={cost.get('workers')} "
            f"ms_per_branch={cost.get('ms_per_branch')}"
        )
    else:
        cost_line = "cost 未记录（从样本重建的报告）"
    return [
        f"qgold batch={result['batch']['name']} sha256={str(result['batch']['sha256'])[:12]} "
        f"points={counts['points']} candidates={counts['candidates']} "
        f"branches={counts['branches']} errors={result['errors']} partial={result['partial']}",
        f"agreement top1={top1['agree']}/{top1['total']} "
        f"top1_distinct={distinct['agree']}/{distinct['total']} "
        f"concordance={pair['concordant']}/{decided} "
        f"mae={('%.4f' % mae) if mae is not None else '—'}",
        cost_line,
    ]


def _qcanary_summary(result: dict[str, Any]) -> list[str]:
    readings = result["readings"]
    lines = [
        f"qcanary batch={result['batch']['name']} deals={result['counts']['deals']} "
        f"choice_points={result['counts']['choice_points']} errors={len(result['errors'])}",
    ]
    for metric in ("heuristic_vs_random", "heuristic_vs_decline"):
        overall = readings[metric]["overall"]
        lines.append(
            f"{metric} mean_diff={overall['mean_diff']} ci95={overall['ci95']} "
            f"win/tie/loss={overall['win']}/{overall['tie']}/{overall['loss']}"
        )
    return lines


def _qgpilot_summary(result: dict[str, Any]) -> list[str]:
    return [
        f"qgpilot batch={result['batch']['name']} pairs={result['pairs']} "
        f"variance={result['variance']} variance_factor={result['variance_factor']} "
        f"delta_768={result['delta_768']}",
    ]


def _qsealed_summary(result: dict[str, Any], *, report_path: Path | None) -> list[str]:
    verdict = result.get("verdict", {})
    lines = [
        f"qsealed batch={result.get('batch', {}).get('name')} "
        f"deals={result.get('counts', {}).get('deals')} "
        f"points={result.get('exam', {}).get('points')} "
        f"candidate={result.get('candidate')} baseline={result.get('baseline')} "
        f"errors={result.get('counts', {}).get('error_deals', 0)}",
        "verdict " + " ".join(f"{key}={verdict.get(key)}" for key in (
            "calibration",
            "gold",
            "canary",
            "q_selected",
            "q_regret",
            "winrate_guardrail",
            "errors_zero",
            "all_passed",
        )),
    ]
    if report_path is not None:
        lines.append(f"report={report_path}")
    return lines


def _qreport_summary(
    result: dict[str, Any], *, report_path: Path | None, html_path: Path | None
) -> list[str]:
    factors = result.get("factor_summary", {})
    by_status = factors.get("by_status", {})
    quality = result.get("quality", {}).get("verdict", {})
    lines = [
        f"qreport version={result.get('version')} status={result.get('status')} "
        f"factors={factors.get('total')} learned={by_status.get('learned')} "
        f"anchor={by_status.get('anchor')} suspicious={by_status.get('suspicious')}",
        "quality " + " ".join(
            f"{key}={quality.get(key)}" for key in ("calibration", "gold", "canary", "all_passed")
        ),
    ]
    if report_path is not None:
        lines.append(f"report={report_path}")
    if html_path is not None:
        lines.append(f"html={html_path}")
    return lines


def _vreadout_summary(
    result: dict[str, Any], *, report_path: Path, summary_path: Path
) -> list[str]:
    batch = result["batch"]
    overall = result["calibration"]["v0a_s"]["overall"]

    def number(value: Any) -> str:
        return "—" if value is None else f"{float(value):.4f}"

    return [
        f"vreadout version={result['version']} batch={batch['name']} "
        f"deals={batch['deals_collected']}/{batch['deals']} "
        f"samples={result['counts']['samples']} errors={result['counts']['errors']} "
        f"partial={batch['partial']} complete={result['complete']}",
        f"v0a_s overall log_loss={number(overall['log_loss'])} "
        f"brier={number(overall['brier'])} ece={number(overall['ece'])} "
        f"base_log_loss={number(overall['base_log_loss'])} "
        f"base_brier={number(overall['base_brier'])} "
        f"base_ece={number(overall['base_ece'])}",
        f"report={report_path}",
        f"summary={summary_path}",
    ]


def _parse_seeds(text: str) -> list[int]:
    """``a:b``（闭开区间）或逗号列表；开发 / 单测缩小批用。"""
    text = text.strip()
    if ":" in text:
        start, end = text.split(":", 1)
        return list(range(int(start), int(end)))
    return [int(part) for part in text.split(",") if part.strip()]


def _emit(result: dict[str, Any], *, out: Path | None) -> None:
    text = json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    if out is None:
        sys.stdout.write(text)
    else:
        _write(out, text)
    for line in _summary(result):
        print(line, file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    """跑一档并返回退出码（0 / 1 / 2；spec §2.9 的命令面）。"""
    args = _parser().parse_args(argv)
    try:
        if args.command == "quick":
            _warn_if_worktree_differs(args.candidate_ref)
            result = run_quick(
                baseline=args.baseline,
                candidate_ref=args.candidate_ref,
                deals=args.deals,
                workers=args.workers,
                measure_cases=not args.no_cases,
                predicted_kinds=args.predicted_kind,
                progress=_progress,
            )
        elif args.command == "promote":
            _warn_if_worktree_differs(args.candidate_ref)
            result = run_promote(
                baseline=args.baseline,
                anchor=args.anchor,
                candidate_ref=args.candidate_ref,
                deals=args.deals,
                workers=args.workers,
                measure_cases=not args.no_cases,
                predicted_kinds=args.predicted_kind,
                progress=_progress,
            )
        elif args.command == "curve":
            batch = (
                default_batch(args.deals)
                if args.seeds is None
                else batch_from_seeds(_parse_seeds(args.seeds))
            )
            result = run_curve(
                batch, players=args.players, deck_profile=args.deck_profile
            ).to_dict()
        elif args.command == "live":
            # 实机读数不是判决批：只有两行摘要 + 空报账表，没有 JSON / verdict / 胜率。
            sys.stdout.write(render_live(run_live(run=args.run, runs_dir=args.runs_dir)))
            return 0
        elif args.command == "qexam":
            # Q 考卷骨架：命名批 + 产品建局表 + 版本元数据；读数由票 06 接入。
            result = run_qexam(batch=args.batch, versions=args.versions)
        elif args.command == "qgold":
            # Q 金标：50 点 × 全候选 × R=16 的反事实 rollout + 一致性读数（票 05）。
            result = run_qgold(
                batch=args.batch,
                out=args.out,
                report=args.report,
                summary=args.summary,
                source=args.source,
                workers=args.workers,
                points=args.points,
                rollouts=args.rollouts,
                progress=_progress,
            )
            for line in _gold_summary(result):
                print(line, file=sys.stderr)
            if args.report is None and args.summary is None:
                sys.stdout.write(
                    json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
                )
            return 0 if result["errors"] == 0 else 1
        elif args.command == "qcanary":
            result = run_qcanary(
                batch=args.batch,
                out=args.out,
                summary=args.summary,
                workers=args.workers,
                limit=args.limit,
                progress=_progress,
            )
            for line in _qcanary_summary(result):
                print(line, file=sys.stderr)
            return 0 if not result["errors"] else 1
        elif args.command == "qgpilot":
            result = run_qguardrail_pilot(
                batch=args.batch,
                candidate_ref=args.candidate_ref,
                baseline_ref=args.baseline,
                out=args.out,
                workers=args.workers,
                limit=args.limit,
                progress=_progress,
            )
            for line in _qgpilot_summary(result):
                print(line, file=sys.stderr)
            return 0 if not result["errors"] else 1
        elif args.command == "qsealed":
            result = run_qsealed(
                batch=args.batch,
                candidate_ref=args.candidate_ref,
                baseline_ref=args.baseline,
                out=args.out,
                report_path=args.report,
                summary=args.summary,
                workers=args.workers,
                quality_paths={
                    "calibration": args.calibration_report,
                    "gold": args.gold_report,
                    "canary": args.canary_report,
                },
                progress=_progress,
            )
            for line in _qsealed_summary(result, report_path=args.report):
                print(line, file=sys.stderr)
            errors = result.get("counts", {}).get("error_deals", 0) + result.get("winrate", {}).get(
                "error_count", 0
            )
            return 0 if errors == 0 else 1
        elif args.command == "qreport":
            # 版本报告（门 1）：只读落盘读数 + git 数据；不跑对局 / 不拟合 / 不重算读数。
            result = run_qreport(
                report_path=args.report,
                html_path=args.html,
                calibration_report=args.calibration_report,
                gold_report=args.gold_report,
                canary_report=args.canary_report,
                sealed_report=args.sealed_report,
                manifest_path=args.manifest,
                review_path=args.review,
                train_samples=args.train_samples,
                watch_base=args.watch_base,
            )
            for line in _qreport_summary(
                result, report_path=args.report, html_path=args.html
            ):
                print(line, file=sys.stderr)
            if args.json:
                sys.stdout.write(
                    json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
                )
            return 0
        elif args.command == "vreadout":
            # V 校准报告（ai-value 票 02）：只读 vval-1 样本；不跑对局 / 不重新采集。
            result = run_vreadout(
                batch=args.batch,
                samples=args.samples,
                report_path=args.report,
                summary_path=args.summary,
            )
            for line in _vreadout_summary(
                result, report_path=args.report, summary_path=args.summary
            ):
                print(line, file=sys.stderr)
            return 0
        elif args.command == "qwatch":
            # 检查点 run（票 08）：版本答案注入 + 其余参照打到终局 → 普通 .jsonl + .meta.json。
            run = watch_run(
                args.seed,
                seq=args.seq,
                seat=args.seat,
                version=args.version,
                out_dir=args.out_dir,
            )
            watch = run.meta.get("watch") or {}
            result = {
                "run": run.name,
                "journal": str(run.journal_path),
                "meta": str(run.meta_path),
                "reused": run.reused,
                "revisit": f"?watch={args.seed}:{args.seq}:{args.seat}&version={args.version}",
                "watch": watch,
            }
            for line in (
                f"qwatch run={run.name} seed={args.seed} seq={args.seq} "
                f"seat={args.seat} version={args.version} reused={run.reused}",
                f"watch caption={watch.get('caption')}",
            ):
                print(line, file=sys.stderr)
            text = json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
            if args.out is None:
                sys.stdout.write(text)
            else:
                _write(args.out, text)
            return 0
        elif args.command == "replay":
            # 回放台不判 verdict、不打胜率：explain / score / godview 共用一次引擎重放。
            report = run_replay(
                run=args.run,
                runs_dir=args.runs_dir,
                explain=args.explain,
                score=args.score,
                godview=args.godview,
                seq=args.seq,
                seat=args.seat,
                window=args.window,
            )
            sys.stdout.write(render_replay(report))
            if report.comparison_mismatches and not report.explained:
                print(
                    f"注意：对照不一致 {len(report.comparison_mismatches)} 步"
                    "（版本或输入不匹配）；读数仍以录像状态为准",
                    file=sys.stderr,
                )
            if report.mismatches:
                print(
                    f"对照失败：{len(report.mismatches)} 步的记录动作 ≠ 重算 argmax"
                    "（版本或输入不匹配）",
                    file=sys.stderr,
                )
                return 1
            return 0
        else:
            # 封印批副数写死（spec §2.4 B）：CLI 不传 deals。
            result = run_seal(
                batch=args.batch,
                versions=args.versions,
                workers=args.workers,
                progress=_progress,
            )
    except AiEvalRunError as error:
        print(f"评估失败：{error}", file=sys.stderr)
        return 1
    except (AiEvalError, BatchSpecError, DataLoadError) as error:
        print(f"参数错误：{error}", file=sys.stderr)
        return 2
    except BatchWorkerError as error:
        print(f"评估失败：{error}", file=sys.stderr)
        return 1
    _emit(result, out=args.out)
    return 0 if result["errors"] == 0 else 1


def _progress(label: str, done: int, total: int) -> None:
    print(f"  · {label}: {done}/{total}", file=sys.stderr)

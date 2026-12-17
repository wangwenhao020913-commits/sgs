"""Q 尺子 / sealed 考卷的**冻结阈值**（ai-qeval 票 06 / spec §2.6 / §8.5）。

**先把门槛写死，再开 sealed**（spec §2.6）：本文件在 sealed 考卷开卷前定稿，报告里的
``thresholds.sha256`` 就是本文件的 :func:`thresholds_digest`；开卷后**不改**（看后改阈值 =
拿 sealed 调参）。三件质量读数（校准 / 金标 / canary）来自 pilot / 留出批，sealed 批本身
不参与阈值选择。

阈值取值的实证依据（都在 ``runs/ai-q-eval/``，gitignored、可重生成）：

- **校准**（``q-eval-v1-draft.report.json``，留出 dev 128 副 / 23,455 询问）：
  overall log loss 0.4997 / Brier 0.1673 / ECE 0.0400，恒先验 0.6887 / 0.2478；
  按角色 ECE 0.0578（地主）/ 0.0667（农民）。⇒ 判「严格优于恒先验 + ECE 上限」。
- **金标**（``qeval-gold-1.report.json``，50 点 × 全候选 × R=16）：方向一致 70/115 = 0.609、
  MAE 0.2452、top-1（分得开）7/18 = 0.389、分支 log loss 0.6127（恒先验 0.6798）。
  ⇒ 判「方向 / MAE / top-1 / 分支 log loss 四道低门槛」。
- **canary**（``qeval-canary-1.report.json``，留出 dev 的 13,217 个有得选询问）：
  现行 − 随机 0.0416（CI [0.0390, 0.0443]）、现行 − 合法放弃 0.0373（CI [0.0346, 0.0399]）。
  ⇒ 判「方向为正（均值 ≥ 0.02 且 CI 下界 > 0）」，只抓大错。
- **胜率护栏 δ**（``qeval-dev-1.guardrail-pilot.json``，留出 dev 128 副，HEAD vs ai-v14 换座配对）：
  逐副配对差方差 0.12574 ⇒ ``variance_factor = 0.25148``（**不是**身份局的 0.408）；
  N=768 ⇒ ``delta = 1.96 * sqrt(2 * 0.25 * 0.25148 / 768) = 0.0251``。

判据（**Q 主判据**）：sealed 同批每副取均值，配对（每副）**平均所选 Q 的候选 − 基线差**，
95% bootstrap CI 下界 > 0；**悔值**同报，要求 CI 上界 < 0（候选悔值更低）；胜率护栏
CI 下界 ≥ −δ。**未测 ≠ 通过**：缺读数 / 非完整批 / 有错误的副一律判未过。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

__all__ = [
    "THRESHOLDS",
    "WINRATE_DELTA",
    "evaluate",
    "quality_verdict",
    "thresholds_digest",
]

THRESHOLDS: dict[str, Any] = {
    "schema": "sgs.qeval.thresholds.v1",
    "frozen": "2026-12-17",
    "calibration": {
        "slices": ["overall", "landlord", "farmer"],
        "require_log_loss_below_prior": True,
        "require_brier_below_prior": True,
        "max_ece_overall": 0.08,
        "max_ece_role": 0.10,
    },
    "gold": {
        "min_pairwise_concordance": 0.55,
        "max_mae": 0.30,
        "min_top1_distinct_rate": 0.30,
        "require_branch_log_loss_at_or_below_prior": True,
    },
    "canary": {
        "min_mean_diff": 0.02,
        "require_ci_lower_above_zero": True,
        "require_role_direction_positive": True,
    },
    "sealed": {
        "require_selected_q_ci_lower_gt_zero": True,
        "require_regret_ci_upper_lt_zero": True,
        "require_errors_zero": True,
        "require_all_deals_scored": True,
    },
    "winrate": {
        "paired_variance_factor": 0.25148,
        "delta": 0.0251,
        "deals": 768,
        "criterion": "ci95_low >= -delta",
    },
}
"""开卷前写死的门槛（数值依据见模块 docstring；改它就是新的一轮，不是调参）。"""

WINRATE_DELTA = float(THRESHOLDS["winrate"]["delta"])


def thresholds_digest() -> str:
    """本文件的规范化摘要（报告 header 的 ``thresholds.sha256``）。"""
    text = json.dumps(
        THRESHOLDS, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def quality_verdict(quality: Mapping[str, Any]) -> dict[str, bool]:
    """三件质量读数（校准 / 金标 / canary）的逐项判定；缺项写 ``False``（未测 ≠ 通过）。

    门 1（q-eval 冻结前）只看这三件；sealed / 胜率护栏是门 2 的事（见 :func:`evaluate`）。
    """
    return {
        "calibration": bool(_calibration_verdict(quality)),
        "gold": bool(_gold_verdict(quality)),
        "canary": bool(_canary_verdict(quality)),
    }


def _calibration_verdict(quality: Mapping[str, Any]) -> bool:
    calibration = quality.get("calibration")
    if not isinstance(calibration, Mapping):
        return False
    slices = calibration.get("slices")
    if not isinstance(slices, Mapping):
        return False
    rules = THRESHOLDS["calibration"]
    for name in rules["slices"]:
        entry = slices.get(name)
        if not isinstance(entry, Mapping):
            return False
        log_loss = _number(entry.get("log_loss"))
        base_log_loss = _number(entry.get("base_log_loss"))
        brier = _number(entry.get("brier"))
        base_brier = _number(entry.get("base_brier"))
        ece = _number(entry.get("ece"))
        if None in (log_loss, base_log_loss, brier, base_brier, ece):
            return False
        if rules["require_log_loss_below_prior"] and not log_loss < base_log_loss:
            return False
        if rules["require_brier_below_prior"] and not brier < base_brier:
            return False
        limit = rules["max_ece_overall"] if name == "overall" else rules["max_ece_role"]
        if not ece <= float(limit):
            return False
    return True


def _gold_verdict(quality: Mapping[str, Any]) -> bool:
    gold = quality.get("gold")
    if not isinstance(gold, Mapping):
        return False
    if gold.get("partial") is not False:
        return False
    counts = gold.get("counts")
    if not isinstance(counts, Mapping) or int(counts.get("errors", -1)) != 0:
        return False
    agreement = gold.get("agreement")
    calibration = gold.get("calibration")
    if not isinstance(agreement, Mapping) or not isinstance(calibration, Mapping):
        return False
    rules = THRESHOLDS["gold"]
    pairwise = agreement.get("pairwise")
    mae = agreement.get("mae")
    top1_distinct = agreement.get("top1_distinct")
    if not all(isinstance(entry, Mapping) for entry in (pairwise, mae, top1_distinct)):
        return False
    rate = _number(pairwise.get("rate"))
    mae_mean = _number(mae.get("mean"))
    top1_rate = _number(top1_distinct.get("rate"))
    log_loss = _number(calibration.get("log_loss"))
    constant = _number(calibration.get("constant_log_loss"))
    if None in (rate, mae_mean, top1_rate, log_loss, constant):
        return False
    if not rate >= float(rules["min_pairwise_concordance"]):
        return False
    if not mae_mean <= float(rules["max_mae"]):
        return False
    if not top1_rate >= float(rules["min_top1_distinct_rate"]):
        return False
    if rules["require_branch_log_loss_at_or_below_prior"] and not log_loss <= constant:
        return False
    return True


def _canary_verdict(quality: Mapping[str, Any]) -> bool:
    canary = quality.get("canary")
    if not isinstance(canary, Mapping):
        return False
    if canary.get("partial") is not False:
        return False
    if int(canary.get("errors", -1)) != 0:
        return False
    readings = canary.get("readings")
    if not isinstance(readings, Mapping):
        return False
    rules = THRESHOLDS["canary"]
    for metric in ("heuristic_vs_random", "heuristic_vs_decline"):
        groups = readings.get(metric)
        if not isinstance(groups, Mapping):
            return False
        overall = groups.get("overall")
        if not isinstance(overall, Mapping):
            return False
        mean_diff = _number(overall.get("mean_diff"))
        ci95 = overall.get("ci95")
        if mean_diff is None or not isinstance(ci95, (list, tuple)) or len(ci95) != 2:
            return False
        low = _number(ci95[0])
        if low is None:
            return False
        if not mean_diff >= float(rules["min_mean_diff"]):
            return False
        if rules["require_ci_lower_above_zero"] and not low > 0.0:
            return False
        if rules["require_role_direction_positive"]:
            for role in ("landlord", "farmer"):
                role_entry = groups.get(role)
                if not isinstance(role_entry, Mapping):
                    return False
                role_mean = _number(role_entry.get("mean_diff"))
                if role_mean is None or not role_mean > 0.0:
                    return False
    return True


def evaluate(
    *,
    quality: Mapping[str, Any],
    q_readout: Mapping[str, Any],
    winrate: Mapping[str, Any],
    exam_errors: int,
    winrate_errors: int,
    total_deals: int,
    scored_deals: int,
) -> dict[str, Any]:
    """把三件质量 + sealed 双读数折成**逐项判定**（缺项写 ``False``，不写通过）。"""
    comparison = q_readout.get("comparison", {})
    overall = comparison.get("overall", {}) if isinstance(comparison, Mapping) else {}
    selected = overall.get("selected_q", {}) if isinstance(overall, Mapping) else {}
    regret = overall.get("regret", {}) if isinstance(overall, Mapping) else {}
    selected_low = _number(selected.get("ci_lower"))
    regret_high = _number(regret.get("ci_upper"))
    selected_deals = int(selected.get("deals", 0) or 0)
    regret_deals = int(regret.get("deals", 0) or 0)
    all_scored = (
        int(scored_deals) == int(total_deals)
        and selected_deals == int(total_deals)
        and regret_deals == int(total_deals)
    )
    q_selected = (
        selected_low is not None
        and selected_low > 0.0
        and (all_scored or not THRESHOLDS["sealed"]["require_all_deals_scored"])
    )
    q_regret = (
        regret_high is not None
        and regret_high < 0.0
        and (all_scored or not THRESHOLDS["sealed"]["require_all_deals_scored"])
    )
    overall_win = winrate.get("overall", {}) if isinstance(winrate, Mapping) else {}
    win_ci = overall_win.get("ci95") if isinstance(overall_win, Mapping) else None
    win_low = None
    if isinstance(win_ci, (list, tuple)) and len(win_ci) == 2:
        win_low = _number(win_ci[0])
    win_deals = int(overall_win.get("deals", 0) or 0) if isinstance(overall_win, Mapping) else 0
    winrate_ok = (
        win_low is not None
        and win_low >= -WINRATE_DELTA
        and win_deals == int(total_deals)
    )
    errors_zero = int(exam_errors) == 0 and int(winrate_errors) == 0 and all_scored
    calibration = _calibration_verdict(quality)
    gold = _gold_verdict(quality)
    canary = _canary_verdict(quality)
    verdict = {
        "calibration": bool(calibration),
        "gold": bool(gold),
        "canary": bool(canary),
        "q_selected": bool(q_selected),
        "q_regret": bool(q_regret),
        "winrate_guardrail": bool(winrate_ok),
        "errors_zero": bool(errors_zero),
        "all_scored": bool(all_scored),
        "delta": WINRATE_DELTA,
    }
    verdict["all_passed"] = all(
        verdict[key]
        for key in (
            "calibration",
            "gold",
            "canary",
            "q_selected",
            "q_regret",
            "winrate_guardrail",
            "errors_zero",
        )
    )
    return verdict

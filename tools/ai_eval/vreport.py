"""局势打分 V 读数校准报告（ai-value 票 02 / spec §1③④ / §2.3–2.4 / §4.7）。

``ai_eval vreadout --batch vval-1`` 读 ``runs/ai-value/vval-1.samples.jsonl.gz``（与 Q 同一
``sgs.qeval.samples.v1`` schema / 校验，走 :mod:`sgs_train.qeval` 的 loader），输出
``runs/ai-value/v-eval-v1.report.json`` + ``v-eval-v1.md``：

- **V0a_s**（主读数）= :mod:`ai_eval.vreadout` 的 ``v-eval-v1``：``q-eval-v1`` 的 ``s|``
  局面项 + ``b = -1.362`` + ``T = 5.0``（零训练）；按全体 / 地主 / 农民给
  log loss / Brier / ECE 与组内恒先验基线。
- **V0b**（仅作参考读数）= ``Q(s, 被选动作)``（完整 Q：全部被选动作特征），不是状态 V。
- **不跑对局 / 不重新采集**：只读样本文件；同输入重生成逐字节一致（不写时间戳）；
  缺文件 / 批名不符 / 非 V 验证批 **fail-closed**。
- **两套参照 sha 都列**：``reference`` 是 vval-1 采集时的 HEAD（heuristic / weights_data）；
  ``q_model.training_reference`` 是 ``q-eval-v1`` 训练数据时的旧参照（``1176e6a``），
  两套 weights_data **不是同一套**（spec §2.4 / §6）。

**纯函数核心在** :mod:`ai_eval.vreadout`（无 IO / 时钟 / 随机 / numpy）；本模块只做
「读样本 → 算读数 → 写报告」，不新增第二份特征 / 公式实现。**不接决策 / 记录流 / UI**。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .errors import AiEvalSpecError
from .qmodels import Q_EVAL_V1, Q_EVAL_V1_META
from .seeds import VEVAL_BATCHES, derive_veval_batch
from .vreadout import V_EVAL_V1, v_value

__all__ = [
    "VREPORT_SCHEMA",
    "V_FORMULA",
    "VVAL_BATCH",
    "build_vreport",
    "render_vreport_md",
    "run_vreadout",
]

VREPORT_SCHEMA = "sgs.v-eval.report.v1"
"""V 读数校准报告（JSON）的 schema（V1 门报告；只读）。"""

VVAL_BATCH = "vval-1"
"""V 读数独立验证批的名字（256 副、全参照；spec §2.4）。"""

V_FORMULA = "V(s) = sigmoid((b + sum_f w_f * f(s)) / T)"
"""V 读数公式（``f`` = ``s|`` 局面项；与 :mod:`ai_eval.vreadout` 同一式）。"""


def _qeval_module() -> Any:
    """延迟 import :mod:`sgs_train.qeval`（它反过来 import ``ai_eval``；避免导入环）。"""
    from sgs_train import qeval as qeval_train

    return qeval_train


def _v_probabilities(samples: Sequence[Any]) -> list[float]:
    """每个样本只用 ``s|`` 子集算 V（与 :func:`ai_eval.vreadout.v_value` 同一公式）。"""
    probabilities: list[float] = []
    for sample in samples:
        state = {
            key: value
            for key, value in sample.features.items()
            if key.startswith("s|")
        }
        if not state:
            raise AiEvalSpecError(
                f"样本缺 s| 局面项：seed={sample.seed} seq={sample.seq} seat={sample.seat}"
            )
        try:
            probabilities.append(v_value(state))
        except (TypeError, ValueError) as error:
            raise AiEvalSpecError(
                f"样本 s| 特征无法算 V：seed={sample.seed} seq={sample.seq} "
                f"seat={sample.seat}：{error}"
            ) from error
    return probabilities


def _q_probabilities(dataset: Any) -> list[float]:
    """V0b 参考读数：``Q(s, 被选动作)``（完整 Q，读 ``Q_EVAL_V1`` 权重 / 表缺回落锚）。"""
    qeval_train = _qeval_module()
    weight_map = {key: Q_EVAL_V1.weight(key) for key in dataset.all_keys()}
    try:
        return qeval_train.predict_probs(
            dataset,
            weight_map,
            intercept=Q_EVAL_V1.intercept,
            temperature=Q_EVAL_V1.temperature,
        )
    except (TypeError, ValueError) as error:
        raise AiEvalSpecError(f"V0b（Q(s, 被选动作)）读数失败：{error}") from error


def _slice_metrics(
    probabilities: Sequence[float],
    labels: Sequence[int],
    roles: Sequence[str],
    calibration_metrics: Any,
) -> dict[str, Any]:
    """全体 + 地主 / 农民三片：log loss / Brier / ECE（含组内恒先验基线）。"""

    def pick(role: str) -> tuple[list[float], list[int]]:
        return (
            [
                probability
                for probability, item_role in zip(probabilities, roles, strict=True)
                if item_role == role
            ],
            [
                label
                for label, item_role in zip(labels, roles, strict=True)
                if item_role == role
            ],
        )

    landlord_probs, landlord_labels = pick("landlord")
    farmer_probs, farmer_labels = pick("farmer")
    return {
        "overall": calibration_metrics(list(probabilities), list(labels)),
        "landlord": calibration_metrics(landlord_probs, landlord_labels),
        "farmer": calibration_metrics(farmer_probs, farmer_labels),
    }


def build_vreport(dataset: Any, *, file_sha256: str) -> dict[str, Any]:
    """已校验的 vval-1 Dataset + 样本文件 sha → 校准报告（JSON 形状；不写时间戳）。

    调用方先用 ``sgs_train.qeval.load_samples(samples, allowed_batches=("vval-1",))``
    读；本函数只做读数与组装（不跑对局 / 不重新采集）。
    """
    header = dataset.header
    batch = header.get("batch")
    if batch not in VEVAL_BATCHES:
        raise AiEvalSpecError(
            f"vreadout 只读 V 验证批（{tuple(VEVAL_BATCHES)}）；样本批名是 {batch!r}"
        )
    named = derive_veval_batch(batch)
    if header.get("batch_deals") != named.deals or header.get("batch_sha256") != named.sha256:
        raise AiEvalSpecError(f"{batch} 的批登记（副数 / sha）与 header 不一致")
    if not dataset.samples:
        raise AiEvalSpecError(f"{batch} 样本里一个询问都没有")
    qeval_train = _qeval_module()
    labels = [sample.y for sample in dataset.samples]
    roles = [sample.role for sample in dataset.samples]
    v_probabilities = _v_probabilities(dataset.samples)
    q_probabilities = _q_probabilities(dataset)
    calibration = {
        "v0a_s": _slice_metrics(
            v_probabilities, labels, roles, qeval_train.calibration_metrics
        ),
        "v0b": _slice_metrics(q_probabilities, labels, roles, qeval_train.calibration_metrics),
    }
    partial = bool(header.get("partial"))
    errors = list(dataset.errors)
    complete = (not partial) and not errors
    policies = {
        "heuristic": sum(
            policy == "heuristic" for game in dataset.games for policy in game.policies
        ),
        "random": sum(
            policy == "random" for game in dataset.games for policy in game.policies
        ),
    }
    notes = [
        "V0a_s = v-eval-v1：q-eval-v1 的 s| 局面项 + b=-1.362 + T=5.0（零训练；只读；不进决策）。",
        "V0b = Q(s, 被选动作) 仅作参考读数（完整 Q；不是状态 V）；不把 V0b 当 V 的判据。",
        "两套参照 sha 都列：reference 是本次 vval-1 采集时的 HEAD（heuristic / weights_data）；"
        "q_model.training_reference 是 q-eval-v1 训练数据时的旧参照（1176e6a）；"
        "两套 weights_data 不是同一份。",
        "V1 门：用户看本报告后签收；V 只读，不进决策 / 记录流 / 引擎 / UI；"
        "本报告不跑对局、不重新采集。",
    ]
    if not complete:
        notes.append(
            "**不完整**：partial="
            f"{partial}，errors={len(errors)}（失败种子 {sorted(entry['seed'] for entry in errors)}）；"
            "不得写成完整 V1 读数。"
        )
    return {
        "schema": VREPORT_SCHEMA,
        "version": V_EVAL_V1.name,
        "source": V_EVAL_V1.source,
        "formula": V_FORMULA,
        "generated_by": "tools/ai_eval/vreport.py",
        "v_model": {
            "name": V_EVAL_V1.name,
            "source": V_EVAL_V1.source,
            "intercept": V_EVAL_V1.intercept,
            "temperature": V_EVAL_V1.temperature,
            "weights_source_sha256": V_EVAL_V1.weights_source_sha256,
            "weights_source": "tools/ai_eval/qweights_data.py",
        },
        "q_model": {
            "name": Q_EVAL_V1.name,
            "status": Q_EVAL_V1_META.get("status"),
            "intercept": Q_EVAL_V1.intercept,
            "temperature": Q_EVAL_V1.temperature,
            "weights_source_sha256": V_EVAL_V1.weights_source_sha256,
            "weights_source": "tools/ai_eval/qweights_data.py",
            "training_reference": {
                "commit": Q_EVAL_V1_META.get("reference_commit"),
                "heuristic_sha256": Q_EVAL_V1_META.get("heuristic_sha256"),
                "weights_data_sha256": Q_EVAL_V1_META.get("reference_weights_sha256"),
                "features_sha256": Q_EVAL_V1_META.get("features_sha256"),
            },
        },
        "batch": {
            "name": batch,
            "deals": named.deals,
            "deals_collected": header.get("deals"),
            "partial": partial,
            "sha256": named.sha256,
            "seed_sha256": header.get("seed_sha256"),
            "file": None if dataset.path is None else str(dataset.path),
            "file_sha256": file_sha256,
            "samples": len(dataset.samples),
            "games": len(dataset.games),
            "errors": len(errors),
            "error_seeds": sorted(entry["seed"] for entry in errors),
            "random_seats": bool(header.get("random_seats")),
            "policies": policies,
        },
        "reference": dict(header.get("reference") or {}),
        "counts": {
            "games": len(dataset.games),
            "samples": len(dataset.samples),
            "positive": sum(labels),
            "negative": len(labels) - sum(labels),
            "errors": len(errors),
        },
        "complete": complete,
        "calibration": calibration,
        "notes": notes,
    }


def _fmt(value: Any) -> str:
    return "—" if value is None else f"{float(value):.4f}"


def _calibration_rows(slices: Mapping[str, Any]) -> list[str]:
    rows: list[str] = []
    for name in ("overall", "landlord", "farmer"):
        metrics = slices.get(name, {})
        rows.append(
            f"| {name} | {metrics.get('n')} | {_fmt(metrics.get('base_rate'))} | "
            f"{_fmt(metrics.get('log_loss'))} | {_fmt(metrics.get('brier'))} | "
            f"{_fmt(metrics.get('ece'))} | {_fmt(metrics.get('base_log_loss'))} | "
            f"{_fmt(metrics.get('base_brier'))} | {_fmt(metrics.get('base_ece'))} | "
            f"{_fmt(metrics.get('delta_log_loss'))} | {_fmt(metrics.get('delta_brier'))} |"
        )
    return rows


def render_vreport_md(report: Mapping[str, Any]) -> str:
    """校准报告的人读稿（JSON 全量在报告里；不写时间戳，同输入逐字节一致）。"""
    v_model = report["v_model"]
    q_model = report["q_model"]
    batch = report["batch"]
    reference = report.get("reference", {})
    counts = report["counts"]
    training = q_model.get("training_reference", {})
    status = "完整" if report.get("complete") else "**不完整**（partial 或 errors>0）"
    lines = [
        "# v-eval-v1 校准报告（vval-1；ai-value 票 02）",
        "",
        f"- 状态：{status}；V1 门待用户签收（只读局势打分，不进决策）",
        f"- V 版本：`{v_model['name']}`（来源 `{v_model['source']}`）；"
        f"b = {v_model['intercept']}；T = {v_model['temperature']}；"
        f"公式：`{report['formula']}`（f = s| 局面项；零训练）",
        f"- 权重来源：`{v_model.get('weights_source')}` "
        f"sha256 `{v_model['weights_source_sha256']}`",
        f"- 批次：`{batch['name']}`（{batch['deals']} 副；采集 {batch['deals_collected']} 副 / "
        f"游戏 {counts['games']} / 询问 {counts['samples']}；partial={batch['partial']}，"
        f"errors={counts['errors']}）",
        f"- 种子批 sha256：`{batch['sha256']}`",
        f"- 样本文件：`{batch.get('file')}`；文件 sha256：`{batch['file_sha256']}`",
        f"- 采集时参照（新批）：commit `{reference.get('commit')}`；"
        f"heuristic sha256 `{reference.get('heuristic_sha256')}`；"
        f"weights_data sha256 `{reference.get('weights_sha256')}`",
        f"- Q 训练参照（q-eval-v1 的旧数据；**不是同一套 weights_data**）："
        f"commit `{training.get('commit')}`；heuristic sha256 `{training.get('heuristic_sha256')}`；"
        f"weights_data sha256 `{training.get('weights_data_sha256')}`",
        f"- 随机席位：`{batch.get('random_seats')}`；策略计数：{batch.get('policies')}",
        "",
        "## 校准：V0a_s（`v-eval-v1`，主读数）",
        "",
        "| 切片 | n | 正例率 | log loss | Brier | ECE | 恒先验 log loss | 恒先验 Brier | 恒先验 ECE | Δ log loss | Δ Brier |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    lines.extend(_calibration_rows(report["calibration"]["v0a_s"]))
    lines.extend(
        [
            "",
            "## 校准：V0b = `Q(s, 被选动作)`（**仅参考读数**）",
            "",
            "| 切片 | n | 正例率 | log loss | Brier | ECE | 恒先验 log loss | 恒先验 Brier | 恒先验 ECE | Δ log loss | Δ Brier |",
            "|---|---|---|---|---|---|---|---|---|---|---|",
        ]
    )
    lines.extend(_calibration_rows(report["calibration"]["v0b"]))
    lines.extend(["", "## 注", ""])
    lines.extend(f"- {note}" for note in report.get("notes", []))
    return "\n".join(lines) + "\n"


def run_vreadout(
    *,
    batch: str = VVAL_BATCH,
    samples: Path = Path("runs/ai-value/vval-1.samples.jsonl.gz"),
    report_path: Path = Path("runs/ai-value/v-eval-v1.report.json"),
    summary_path: Path = Path("runs/ai-value/v-eval-v1.md"),
) -> dict[str, Any]:
    """读 vval-1 样本 → 校准报告 JSON + Markdown（只读；不跑对局 / 不重新采集）。

    批名白名单 = :data:`ai_eval.seeds.VEVAL_BATCHES`（只开 V 验证批）；
    缺文件 / 批名不符 / schema 或摘要校验失败 **fail-closed**（``AiEvalSpecError``）。
    """
    if not isinstance(batch, str) or batch not in VEVAL_BATCHES:
        known = "、".join(VEVAL_BATCHES)
        raise AiEvalSpecError(
            f"vreadout 只开放 V 验证批：{batch!r}（已登记：{known}；"
            "不拿 qeval-dev-1 当正式验证、不碰 sealed）"
        )
    samples = Path(samples)
    if not samples.is_file():
        raise AiEvalSpecError(
            f"样本文件不存在：{samples}（先跑 sgs_train.qeval collect --batch {batch}）"
        )
    qeval_train = _qeval_module()
    try:
        dataset = qeval_train.load_samples(samples, allowed_batches=(batch,))
    except qeval_train.QEvalError as error:
        raise AiEvalSpecError(f"vreadout 样本读取失败：{error}") from error
    if dataset.header.get("batch") != batch:
        raise AiEvalSpecError(
            f"样本批名 {dataset.header.get('batch')!r} 与 --batch {batch!r} 不一致"
        )
    file_sha256 = hashlib.sha256(samples.read_bytes()).hexdigest()
    report = build_vreport(dataset, file_sha256=file_sha256)
    text = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    summary = render_vreport_md(report)
    report_path = Path(report_path)
    summary_path = Path(summary_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(text, encoding="utf-8", newline="")
    summary_path.write_text(summary, encoding="utf-8", newline="")
    return report

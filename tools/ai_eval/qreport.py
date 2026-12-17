"""Q 尺子的**版本报告**（ai-qeval 票 07 / spec §2.7）。

门 1 的阅读面：把 git 里的权重 / 清单 / review 字段与 ``runs/ai-q-eval/`` 里已落盘的
校准 / 金标 / canary / sealed 读数合成**一份静态 HTML + 一份全量 JSON**：

- 元数据（版本 / 参照 commit / 权重与清单 sha / 数据批 / 样本量 / 锚表来源 / λ / T / b）；
- 「怎么读分」（公式、logit 含义、锚与拟合、Δ、覆盖、状态）；
- **因素总表**：每个出现的特征键一行——分组 / 单位 / 锚 / 拟合 / Δ / 覆盖 / 状态；
- **技能表**：每条技能的 A 锚、样本加权 A 拟合、覆盖、Δ、状态（学不动的列「仍在锚上」）；
- 质量读数：校准（log loss / Brier / ECE）、金标一致、canary；冻结阈值与是否过线；
- 可疑项 / 要你判断的几条：方向与锚相反、低覆盖但偏离大、与上一版（锚）变动大；
- 考试反应（sealed 跑完后的一节）：top-N 的 seed / seq / 座位 / 动作 / Q / 悔值 / 入口键；
- review 字段：用户可改锚 / 约束（违反项标红、**不静默强制**）、门 1 / 门 2 审批记录。

**只读、可重建**：本模块不跑任何对局 / 不拟合 / 不重算读数，只读落盘报告 + git 里数据；
同输入 ⇒ 同 JSON、同 HTML 字节（不写时间戳）。HTML 是单文件（内联 CSS / JS，无外链），
不起服务；全量在 JSON（``--json`` 打印到 stdout）。

**证据校验 fail-closed**：校准报告的 ``weights_source_sha256``、金标 / sealed 报告的
``q_model.weights_sha256`` 必须等于当前 ``qweights_data.py`` 的字节 sha；清单 sha 必须等于
``Q_EVAL_V1_MANIFEST_V1_SHA256``；sealed 报告的阈值 sha 必须等于 :func:`thresholds_digest`。
对不上就点名失败——报告不能悄悄把不同版本的读数拼在一起。

**不进决策路径**：本模块只在 ``tools/``；``src/sgs/agents/heuristic.py`` 不 import 它。
"""

from __future__ import annotations

import gzip
import hashlib
import html
import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from .errors import AiEvalSpecError
from .qmodels import Q_EVAL_V1, Q_EVAL_V1_META
from .qreadout import q_anchor
from .qthresholds import THRESHOLDS, quality_verdict, thresholds_digest
from .versions import repository_root

__all__ = [
    "BIG_DELTA",
    "DEFAULT_CALIBRATION_REPORT",
    "DEFAULT_CANARY_REPORT",
    "DEFAULT_GOLD_REPORT",
    "DEFAULT_HTML",
    "DEFAULT_REPORT",
    "DEFAULT_SEALED_REPORT",
    "DEFAULT_TRAIN_SAMPLES",
    "LOW_COVERAGE_DELTA",
    "LOW_COVERAGE_SAMPLES",
    "MANIFEST_PATH",
    "REPORT_SCHEMA",
    "REVIEW_PATH",
    "THIN_COVERAGE_GAMES",
    "THIN_COVERAGE_SAMPLES",
    "TOP_N",
    "WATCH_BASE",
    "WEIGHTS_PATH",
    "build_qreport",
    "render_qreport_html",
    "run_qreport",
]

REPORT_SCHEMA = "sgs.qeval.qreport.v1"
"""版本报告 JSON 的 schema。"""

REVIEW_SCHEMA = "sgs.qeval.review.v1"
"""review 字段（可改锚 / 约束 / 审批）的 schema。"""

WEIGHTS_PATH = Path("tools/ai_eval/qweights_data.py")
MANIFEST_PATH = Path("tools/ai_eval/qmanifest_v1.json")
REVIEW_PATH = Path("tools/ai_eval/qreview.json")

DEFAULT_CALIBRATION_REPORT = Path("runs/ai-q-eval/q-eval-v1-draft.report.json")
DEFAULT_GOLD_REPORT = Path("runs/ai-q-eval/qeval-gold-1.report.json")
DEFAULT_CANARY_REPORT = Path("runs/ai-q-eval/qeval-canary-1.report.json")
DEFAULT_SEALED_REPORT = Path("runs/ai-q-eval/qeval-sealed-2.report.json")
DEFAULT_TRAIN_SAMPLES = Path("runs/ai-q-eval/qeval-train-1.samples.jsonl.gz")
DEFAULT_REPORT = Path("runs/ai-q-eval/q-eval-v1.report.json")
DEFAULT_HTML = Path("runs/ai-q-eval/q-eval-v1.html")

THIN_COVERAGE_GAMES = 10
THIN_COVERAGE_SAMPLES = 20
"""review 约束的覆盖门槛：任一侧 `games < 10` 或 `samples < 20` ⇒ 低覆盖不判（不标违反）。"""

_CONSTANT_NOTE = "该键在全部 train 样本里取同一个非零值（与截距共线）⇒ 单独的方向不可辨识"

LOW_COVERAGE_SAMPLES = 10
"""低覆盖判据：train 样本 ≤ 这个数（票 07 报告的可疑项口径）。"""

LOW_COVERAGE_DELTA = 1.0
"""低覆盖但偏离大：|Δ（分）| ≥ 这个数（与上面一条合用）。"""

BIG_DELTA = 2.0
"""与上一版（q-eval-v1 的上一版 = 锚表）变动大：|Δ（分）| ≥ 这个数。"""

TOP_N = 20
"""可疑项 / 考试反应各组的默认 top-N。"""

WATCH_BASE = "http://127.0.0.1:8100/"
"""牌桌只读观战入口的基 URL（票 08；与 `sgs_web.serve.DEFAULT_PORT = 8100` 对齐）。

报告的「考试反应」每行给两条链接（候选 / 基线），指向 `?watch=<seed>:<seq>:<seat>&version=<ref>`；
起服务换端口时用 ``--watch-base`` 换这一格——报告本身仍是单文件（不起服务也能读）。"""

_GROUP_LABELS: dict[str, str] = {
    "state.relation": "局面·关系类",
    "state.global": "局面·全局",
    "state.own_hand": "局面·自己手牌",
    "context.query": "上下文·询问",
    "context.action": "上下文·动作种类",
    "context.skill": "上下文·技能",
    "context.step": "上下文·步骤",
    "context.public_answer": "上下文·公开答案",
    "candidate.b": "候选·B 项",
    "candidate.option": "候选·选项身份",
    "relation.c": "效果·C 关系项",
    "skill.a": "技能·A 效果项",
    "interaction.role": "交互·地主角色×B",
    "interaction.target": "交互·目标关系×B",
    "interaction.skill": "交互·技能激活",
    "other": "其他",
}

_STATUS_LABELS: dict[str, str] = {
    "learned": "学到",
    "anchor": "保持锚",
    "suspicious": "可疑",
    "still_on_anchor": "仍在锚上",
    "pass": "通过",
    "violated": "违反",
    "skipped": "低覆盖不判",
    "disabled": "停用",
    "pending": "待签",
    "passed": "已签",
    "rejected": "不过",
    "signed": "已签",
    "draft": "待签",
}

_REASON_LABELS: dict[str, str] = {
    "direction_flip": "方向相反",
    "low_coverage": "低覆盖",
    "big_change": "变动大",
}

_SKILL_CATEGORY_LABELS: dict[str, str] = {
    "constant": "常量档（SKILL_VALUES）",
    "shape": "形状档（回落 2.0）",
    "unregistered": "未登记（回落 2.0）",
}

_REACTION_GROUP_LABELS: dict[str, str] = {
    "differs": "与 baseline 不同",
    "q_diff": "Q 差最大",
    "regret": "最高悔值",
    "low_confidence": "低置信",
}


# ---------------------------------------------------------------------------
# 小工具：路径 / 摘要 / JSON
# ---------------------------------------------------------------------------


def _resolve(root: Path, path: Path) -> Path:
    candidate = Path(path)
    return candidate if candidate.is_absolute() else root / candidate


def _rel_path(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_sha256(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return _sha256_text(text)


def _require_mapping(payload: Any, what: str) -> Mapping[str, Any]:
    if not isinstance(payload, Mapping):
        raise AiEvalSpecError(f"{what} 必须是 JSON 对象，得到 {type(payload).__name__}")
    return payload


def _load_json(path: Path, what: str) -> dict[str, Any]:
    if not path.exists():
        raise AiEvalSpecError(f"{what} 不存在：{path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise AiEvalSpecError(f"{what} 读不了：{path}（{error}）") from error
    return dict(_require_mapping(payload, what))


def _number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AiEvalSpecError(f"{what} 不是数：{value!r}")
    return float(value)


# ---------------------------------------------------------------------------
# 清单 / 键的读法（分组、单位、说明、来源）
# ---------------------------------------------------------------------------


def _group_of_key(key: str) -> str:
    parts = key.split("|")
    head = parts[0] if parts else ""
    if head == "s":
        name = parts[1] if len(parts) > 1 else ""
        if name in ("hp", "armor", "equip_count", "alive", "hand_count"):
            return "state.relation"
        if name == "own_hand":
            return "state.own_hand"
        return "state.global"
    if head == "q":
        sub = parts[1] if len(parts) > 1 else ""
        return {
            "kind": "context.query",
            "target": "context.query",
            "skill": "context.skill",
            "step": "context.step",
            "answer": "context.public_answer",
        }.get(sub, "context.query")
    if head == "k":
        return "context.action"
    if head == "o":
        return "candidate.option"
    if head == "b":
        return "candidate.b"
    if head == "c":
        return "relation.c"
    if head == "a":
        return "skill.a"
    if head == "x":
        sub = parts[1] if len(parts) > 1 else ""
        return {
            "role": "interaction.role",
            "target": "interaction.target",
            "skill": "interaction.skill",
        }.get(sub, "other")
    return "other"


def _unit_of_key(key: str) -> str:
    parts = key.split("|")
    head = parts[0] if parts else ""
    if head == "s":
        name = parts[1] if len(parts) > 1 else ""
        return {
            "hp": "每点体力",
            "armor": "每点护甲",
            "equip_count": "每件装备",
            "alive": "每个存活座位",
            "hand_count": "每张手牌",
            "own_hand": "每张该牌",
            "actor_landlord": "0/1 命中",
            "deck_count": "牌堆张数",
            "phase": "0/1 命中",
        }.get(name, "值")
    if head == "q":
        return "公开答案计数" if len(parts) > 1 and parts[1] == "answer" else "0/1 命中"
    if head in ("k", "o"):
        return "0/1 命中"
    if head == "b":
        return "Score 项值"
    if head == "a":
        return "效果命中值"
    if head == "c":
        return "关系项计数"
    if head == "x":
        if len(parts) > 1 and parts[1] == "skill":
            return "0/1 命中"
        return "B 项值×关系/角色"
    return "值"


def _skill_of_key(key: str) -> str | None:
    """键引用的技能 id（与 ``sgs_train.qeval.skill_of_key`` 同一口径；没有则 None）。"""
    parts = key.split("|")
    if not parts:
        return None
    head = parts[0]
    if head == "a" and len(parts) >= 2 and parts[1]:
        return parts[1]
    if head == "x" and len(parts) >= 3 and parts[1] == "skill" and parts[2]:
        return parts[2]
    if head == "q" and len(parts) >= 3:
        if parts[1] == "skill" and parts[2]:
            return parts[2]
        if parts[1] == "answer" and len(parts) >= 5 and parts[3] not in ("", "-"):
            return parts[3]
    return None


def _value_text_of_key(key: str, manifest_info: Mapping[str, Mapping[str, Any]]) -> str:
    entry = manifest_info.get(key)
    if entry and entry.get("value"):
        return str(entry["value"])
    parts = key.split("|")
    head = parts[0]
    if head == "b":
        return f"B 项「{'|'.join(parts[1:])}」的值（features.frame / Score.tracing）"
    if head == "a":
        trigger = parts[2] if len(parts) > 2 else "?"
        order = parts[3] if len(parts) > 3 else "?"
        fact = parts[4] if len(parts) > 4 else "?"
        relation = parts[5] if len(parts) > 5 else "?"
        skill = parts[1] if len(parts) > 1 else "?"
        return f"技能 {skill} 的 A 效果键（{trigger} / {order} / {fact} / {relation}）命中值"
    if head == "c":
        fact = parts[1] if len(parts) > 1 else "?"
        relation = parts[2] if len(parts) > 2 else "?"
        return f"C 关系项：{fact} × {relation} 的计数"
    if head == "o":
        option = "|".join(parts[2:]) if len(parts) > 2 else "?"
        return f"选项 id「{option}」命中 1"
    if head == "q":
        sub = parts[1] if len(parts) > 1 else ""
        if sub == "answer":
            relation = parts[2] if len(parts) > 2 else "?"
            skill = parts[3] if len(parts) > 3 else "?"
            choice = "|".join(parts[4:]) if len(parts) > 4 else "?"
            return f"公开答案声称值计数（{relation} / {skill} / {choice}）"
        if sub == "step":
            return f"步骤级 id「{'|'.join(parts[2:])}」命中"
        if sub == "skill":
            return f"1 当 query.ask_skill == {'|'.join(parts[2:])}"
        if sub == "kind":
            return f"1 当 query.kind == {'|'.join(parts[2:])}"
        if sub == "target":
            return f"1 当询问目标关系类 == {'|'.join(parts[2:])}"
    if head == "k":
        return f"1 当 action.kind == {'|'.join(parts[2:])}"
    if head == "x":
        sub = parts[1] if len(parts) > 1 else ""
        if sub == "target":
            relation = parts[2] if len(parts) > 2 else "?"
            item = "|".join(parts[3:]) if len(parts) > 3 else "?"
            return f"目标关系 {relation} × B 项「{item}」（值 = B 项值）"
        if sub == "role":
            item = "|".join(parts[3:]) if len(parts) > 3 else "?"
            return f"地主角色 × B 项「{item}」（值 = B 项值）"
        if sub == "skill":
            return f"1 当候选是 ActivateSkill({'|'.join(parts[2:])})"
    return f"局面项 {key}"


def _source_of_key(key: str, manifest_info: Mapping[str, Mapping[str, Any]]) -> str:
    entry = manifest_info.get(key)
    if entry and entry.get("source"):
        return str(entry["source"])
    parts = key.split("|")
    head = parts[0]
    if head == "a":
        return "SKILL_VALUES / 形状回落（weights.anchor）"
    if head == "c":
        return "weights.C_ANCHORS（关系系数）"
    if head == "b":
        return "features.frame / Score.tracing"
    if head == "o":
        return "heuristic._OPTION_VALUES（未登记 = 0）"
    if head == "q":
        sub = parts[1] if len(parts) > 1 else ""
        if sub == "answer":
            return "query.view.public_history（ANSWER 载荷；不读 picks）"
        if sub == "step":
            return "query.skill_id"
        if sub == "skill":
            return "query.ask_skill"
        if sub == "kind":
            return "query.kind"
        if sub == "target":
            return "RespondQuery.target / PeachQuery.dying"
    if head == "k":
        return "Action.kind（候选面）"
    if head == "x":
        return "manifest v1 交互键（身份交叉；锚 0）"
    if head == "s":
        return "manifest v1 状态项"
    return "manifest v1"


def _manifest_entries(manifest: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """静态清单里能枚举的键 → {group, value, source}（不藏 0 样本键）。"""
    info: dict[str, dict[str, Any]] = {}
    for section in (
        "state_features",
        "card_features",
        "context_features",
        "option_features",
        "b_items",
    ):
        for entry in manifest.get(section, []) or []:
            key = str(entry.get("key", ""))
            if not key:
                continue
            info[key] = {
                "group": str(entry.get("group") or _group_of_key(key)),
                "value": str(entry.get("value") or entry.get("note") or ""),
                "source": str(entry.get("source") or ""),
            }
    for entry in manifest.get("interaction_entries", []) or []:
        key = str(entry.get("key", ""))
        if not key:
            continue
        info.setdefault(
            key,
            {
                "group": _group_of_key(key),
                "value": str(entry.get("value") or ""),
                "source": str(entry.get("source") or "manifest v1 交互键"),
            },
        )
    for skill in manifest.get("skills", []) or []:
        skill_id = str(skill.get("skill_id", ""))
        q_key = str(skill.get("q_skill_key") or "")
        x_key = str(skill.get("x_skill_key") or "")
        if q_key:
            info.setdefault(
                q_key,
                {
                    "group": "context.skill",
                    "value": f"1 当 query.ask_skill == {skill_id}",
                    "source": "manifest v1 技能表",
                },
            )
        if x_key:
            info.setdefault(
                x_key,
                {
                    "group": "interaction.skill",
                    "value": f"1 当候选是 ActivateSkill({skill_id})",
                    "source": "manifest v1 技能表",
                },
            )
    return info


# ---------------------------------------------------------------------------
# review 字段（可改锚 / 约束 / 审批）
# ---------------------------------------------------------------------------


def _b_item_key(x_key: str) -> str | None:
    """``x|target|<relation>|<b_item>`` → ``b|<b_item>``（不是交互键则 None）。"""
    parts = x_key.split("|")
    if len(parts) >= 4 and parts[0] == "x" and parts[1] == "target":
        return "b|" + "|".join(parts[3:])
    return None


def _pair_spec(pair: Any, constraint_id: str) -> dict[str, Any]:
    """pair 规范成 ``{left, right, left_value, right_value}``；旧写法 ``[left, right]`` 兼容（+1）。

    ``left_value`` / ``right_value``（或兼容的 ``left_sign`` / ``right_sign``）是 **B 项本身
    在那一侧的取值**：无符号 B 项（期望伤害 / 伤害牌底价 / 斩杀 / …）两侧都是 +1；关系带
    符号的 B 项是实际值——救人 友 +6 / 敌 −6（``_SAVE_VALUE``），帮助座位 友 +2 / 敌 −2
    （``_SEAT_TARGET_VALUE``）。总效应 = (b 项拟合 + x 交互拟合) × 该侧 scale。
    """
    if isinstance(pair, Mapping):
        left = str(pair.get("left") or "")
        right = str(pair.get("right") or "")
        left_value = _number(
            pair.get("left_value", pair.get("left_sign", 1.0)),
            f"{constraint_id}.pairs.left_value",
        )
        right_value = _number(
            pair.get("right_value", pair.get("right_sign", 1.0)),
            f"{constraint_id}.pairs.right_value",
        )
    elif isinstance(pair, (list, tuple)) and len(pair) == 2:
        left, right = str(pair[0]), str(pair[1])
        left_value = right_value = 1.0
    else:
        raise AiEvalSpecError(
            f"review 约束 {constraint_id!r} 的 pairs 每项必须是 [left, right] 或 "
            "{left, right, left_value, right_value}"
        )
    if not left or not right:
        raise AiEvalSpecError(f"review 约束 {constraint_id!r} 的 pair 缺 left / right")
    return {
        "left": left,
        "right": right,
        "left_value": left_value,
        "right_value": right_value,
    }


def _review_key_sets(review: Mapping[str, Any]) -> set[str]:
    keys: set[str] = set()
    for key in (review.get("anchor_overrides") or {}):
        keys.add(str(key))
    for index, constraint in enumerate(review.get("constraints") or []):
        if not isinstance(constraint, Mapping):
            raise AiEvalSpecError(f"review.constraints[{index}] 必须是对象")
        constraint_id = str(constraint.get("id") or f"constraint-{index}")
        kind = constraint.get("kind")
        if kind == "sign":
            keys.update(str(key) for key in (constraint.get("keys") or []))
        elif kind == "pair_order":
            for pair in constraint.get("pairs") or []:
                spec = _pair_spec(pair, constraint_id)
                keys.update((spec["left"], spec["right"]))
                for side in ("left", "right"):
                    b_key = _b_item_key(spec[side])
                    if b_key is not None:
                        keys.add(b_key)
        else:
            raise AiEvalSpecError(f"review 约束 {constraint_id!r} 的 kind 未知：{kind!r}")
    return keys


def _normalize_overrides(review: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    overrides: dict[str, dict[str, Any]] = {}
    raw = review.get("anchor_overrides") or {}
    if not isinstance(raw, Mapping):
        raise AiEvalSpecError("review.anchor_overrides 必须是对象")
    for key, value in raw.items():
        if isinstance(value, Mapping):
            anchor = _number(value.get("anchor"), f"review.anchor_overrides[{key!r}].anchor")
            note = str(value.get("note") or "")
        else:
            anchor = _number(value, f"review.anchor_overrides[{key!r}]")
            note = ""
        overrides[str(key)] = {"anchor": anchor, "note": note}
    return overrides


def _coverage_too_thin(factor: Mapping[str, Any]) -> bool:
    """覆盖门槛：任一侧 games / samples 太少 ⇒ 低覆盖不判。"""
    return (
        int(factor["samples"]) < THIN_COVERAGE_SAMPLES
        or int(factor["games"]) < THIN_COVERAGE_GAMES
    )


def _evaluate_constraints(
    review: Mapping[str, Any], factors_by_key: Mapping[str, Mapping[str, Any]]
) -> list[dict[str, Any]]:
    evaluated: list[dict[str, Any]] = []
    for index, constraint in enumerate(review.get("constraints") or []):
        kind = str(constraint.get("kind"))
        constraint_id = str(constraint.get("id") or f"constraint-{index}")
        entry: dict[str, Any] = {
            "id": constraint_id,
            "statement": str(constraint.get("statement") or ""),
            "kind": kind,
            "note": str(constraint.get("note") or ""),
            "enabled": bool(constraint.get("enabled", True)),
        }
        if kind == "sign":
            keys = [str(key) for key in (constraint.get("keys") or [])]
            entry["keys"] = keys
            violations: list[dict[str, Any]] = []
            skipped: list[dict[str, Any]] = []
            checked = 0
            for key in keys:
                factor = factors_by_key[key]
                if _coverage_too_thin(factor):
                    skipped.append(
                        {
                            "key": key,
                            "samples": factor["samples"],
                            "games": factor["games"],
                            "reason": (
                                f"覆盖太薄（games < {THIN_COVERAGE_GAMES} 或 "
                                f"samples < {THIN_COVERAGE_SAMPLES}）"
                            ),
                        }
                    )
                    continue
                if factor.get("constant"):
                    skipped.append(
                        {
                            "key": key,
                            "samples": factor["samples"],
                            "games": factor["games"],
                            "reason": _CONSTANT_NOTE,
                        }
                    )
                    continue
                checked += 1
                anchor = factor["anchor"]
                fitted = factor["fitted"]
                if anchor != 0.0 and fitted != 0.0 and (fitted > 0) != (anchor > 0):
                    violations.append(factor)
            entry["checked"] = checked
            entry["violations"] = violations
            entry["skipped"] = skipped
            entry["status"] = "violated" if violations else "pass"
        else:
            pairs = [
                _pair_spec(pair, constraint_id) for pair in (constraint.get("pairs") or [])
            ]
            entry["pairs"] = pairs
            checks: list[dict[str, Any]] = []
            violations: list[dict[str, Any]] = []
            skipped = []
            checked = 0
            for spec in pairs:
                left_key, right_key = spec["left"], spec["right"]
                left = factors_by_key[left_key]
                right = factors_by_key[right_key]
                b_key = _b_item_key(left_key)
                b_factor = factors_by_key.get(b_key) if b_key is not None else None
                if _coverage_too_thin(left) or _coverage_too_thin(right):
                    check = {
                        "pair": [left_key, right_key],
                        "reason": (
                            f"覆盖太薄（games < {THIN_COVERAGE_GAMES} 或 "
                            f"samples < {THIN_COVERAGE_SAMPLES}）"
                        ),
                        "left_samples": left["samples"],
                        "left_games": left["games"],
                        "right_samples": right["samples"],
                        "right_games": right["games"],
                        "status": "skipped",
                    }
                    skipped.append(check)
                    checks.append(check)
                    continue
                checked += 1
                b_fitted = float(b_factor["fitted"]) if b_factor is not None else 0.0
                left_total = (b_fitted + float(left["fitted"])) * spec["left_value"]
                right_total = (b_fitted + float(right["fitted"])) * spec["right_value"]
                status = "violated" if left_total < right_total - 1e-9 else "pass"
                check = {
                    "pair": [left_key, right_key],
                    "b_key": b_key,
                    "b_fitted": b_fitted,
                    "left_value": spec["left_value"],
                    "right_value": spec["right_value"],
                    "left_total": left_total,
                    "right_total": right_total,
                    "diff": left_total - right_total,
                    "status": status,
                }
                checks.append(check)
                if status == "violated":
                    violations.append(
                        {**check, "left": left, "right": right, "b": b_factor}
                    )
            entry["checked"] = checked
            entry["checks"] = checks
            entry["violations"] = violations
            entry["skipped"] = skipped
            entry["status"] = "violated" if violations else "pass"
        if not entry["enabled"]:
            entry["status"] = "disabled"
        evaluated.append(entry)
    return evaluated


# ---------------------------------------------------------------------------
# 报告主体：读输入 → 校验 → 因素 / 技能 / 质量 / 反应 / review
# ---------------------------------------------------------------------------


def _factor_entry(
    key: str,
    *,
    manifest_info: Mapping[str, Mapping[str, Any]],
    weights_map: Mapping[str, float],
    coverage_map: Mapping[str, Mapping[str, Any]],
    temperature: float,
    constant_keys: Iterable[str] = (),
) -> dict[str, Any]:
    anchor = float(q_anchor(key))
    fitted_table = weights_map.get(key)
    in_table = fitted_table is not None
    fitted = anchor if fitted_table is None else float(fitted_table)
    delta = fitted - anchor
    coverage = coverage_map.get(key, {})
    samples = int(coverage.get("samples", 0) or 0)
    games = int(coverage.get("games", 0) or 0)
    constant = key in constant_keys
    reasons: list[str] = []
    # 恒定特征（全部样本取同一个非零值）与截距共线：单独方向的符号由岭先验分摊，不是训练结论。
    if not constant and anchor != 0.0 and fitted != 0.0 and (fitted > 0) != (anchor > 0):
        reasons.append("direction_flip")
    if samples <= LOW_COVERAGE_SAMPLES and abs(delta) >= LOW_COVERAGE_DELTA:
        reasons.append("low_coverage")
    if abs(delta) >= BIG_DELTA:
        reasons.append("big_change")
    if not in_table or abs(delta) <= 1e-12:
        status = "anchor"
    elif "direction_flip" in reasons or "low_coverage" in reasons:
        status = "suspicious"
    else:
        status = "learned"
    group = _group_of_key(key)
    return {
        "key": key,
        "group": group,
        "group_label": _GROUP_LABELS.get(group, group),
        "unit": _unit_of_key(key),
        "value": _value_text_of_key(key, manifest_info),
        "source": _source_of_key(key, manifest_info),
        "anchor": anchor,
        "anchor_logit": anchor / temperature,
        "fitted": fitted,
        "fitted_logit": fitted / temperature,
        "fitted_in_table": in_table,
        "constant": constant,
        "delta": delta,
        "delta_logit": delta / temperature,
        "samples": samples,
        "games": games,
        "status": status,
        "reasons": reasons,
        "skill": _skill_of_key(key),
    }


def _factor_priority(factor: Mapping[str, Any]) -> tuple[Any, ...]:
    """默认排序：变动大 → 低覆盖 → 可疑 → 学到 → 保持锚；同档按 |Δ|、覆盖。"""
    reasons = factor["reasons"]
    if "big_change" in reasons:
        tier = 0
    elif "low_coverage" in reasons:
        tier = 1
    elif factor["status"] == "suspicious":
        tier = 2
    elif factor["status"] == "learned":
        tier = 3
    else:
        tier = 4
    return (tier, -abs(factor["delta"]), -factor["samples"], factor["key"])


def _prepare_inputs(
    calibration: Mapping[str, Any],
    manifest: Mapping[str, Any],
) -> tuple[dict[str, float], float, dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    weights = _require_mapping(calibration.get("weights"), "校准报告的 weights")
    scale = int(weights.get("scale", 0) or 0)
    if scale <= 0:
        raise AiEvalSpecError("校准报告的 weights.scale 必须是正整数")
    rows = weights.get("rows")
    if not isinstance(rows, list):
        raise AiEvalSpecError("校准报告的 weights.rows 必须是列表")
    weights_map: dict[str, float] = {}
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            raise AiEvalSpecError(f"权重行必须是 [key, 整数]：{row!r}")
        key, value = str(row[0]), row[1]
        if isinstance(value, bool) or not isinstance(value, int):
            raise AiEvalSpecError(f"权重行的值不是整数：{key!r}={value!r}")
        if key in weights_map:
            raise AiEvalSpecError(f"权重行键重复：{key!r}")
        weights_map[key] = value / scale
    if set(weights_map) != set(Q_EVAL_V1.weights):
        raise AiEvalSpecError(
            "校准报告的权重行与当前权重模块不一致（先重跑 fit / 换对报告）"
        )
    for key, value in Q_EVAL_V1.weights.items():
        if abs(value - weights_map[key]) > 1e-9:
            raise AiEvalSpecError(f"权重模块与校准报告对不上：{key!r}")
    temperature = float(Q_EVAL_V1.temperature)
    if abs(temperature - float(calibration["model"]["temperature"])) > 1e-9:
        raise AiEvalSpecError("校准报告的 T 与权重模块不一致")
    if abs(float(Q_EVAL_V1.intercept) - float(calibration["model"]["intercept"])) > 1e-9:
        raise AiEvalSpecError("校准报告的截距与权重模块不一致")
    if abs(float(Q_EVAL_V1_META["intercept_lambda"]) - float(calibration["model"]["intercept_lambda"])) > 1e-9:
        raise AiEvalSpecError("校准报告的截距 λ 与权重模块不一致")

    coverage = _require_mapping(calibration.get("coverage"), "校准报告的 coverage")
    coverage_map: dict[str, dict[str, Any]] = {}
    for entry in coverage.get("keys", []) or []:
        key = str(entry.get("key", ""))
        if not key:
            continue
        anchor_now = float(q_anchor(key))
        if abs(float(entry.get("anchor", 0.0)) - anchor_now) > 1e-9:
            raise AiEvalSpecError(
                f"覆盖报告的锚与当前 manifest v1 规则不一致：{key!r}"
            )
        fitted = entry.get("fitted")
        if fitted is None:
            if key in weights_map:
                raise AiEvalSpecError(f"覆盖报告说 {key!r} 没拟合，但权重表有它")
        else:
            if key not in weights_map:
                raise AiEvalSpecError(f"覆盖报告说 {key!r} 有拟合，但权重表没有它")
            if abs(float(fitted) - weights_map[key]) > 1e-9:
                raise AiEvalSpecError(f"覆盖报告与权重表对不上：{key!r}")
        coverage_map[key] = entry
    if set(coverage_map) != set(weights_map):
        missing = sorted(set(weights_map) - set(coverage_map))[:3]
        extra = sorted(set(coverage_map) - set(weights_map))[:3]
        raise AiEvalSpecError(
            f"覆盖报告的键与权重表不一致（权重表缺覆盖：{missing}；覆盖率多键：{extra}）"
        )

    manifest_info = _manifest_entries(manifest)
    return weights_map, temperature, coverage_map, manifest_info


def _scan_train_support(path: Path, keys: Iterable[str]) -> dict[str, Any]:
    """扫 train 样本文件找**恒定特征**（全部 ``t=samp`` 行里取同一个非零值）。

    恒定特征 = 与截距共线：单独权重不可辨识（方向只是岭先验对 b+w 的分摊）。文件不存在
    不 fail-closed（报告仍可出；``checked=False``，不做共线判定）。
    """
    targets = set(keys)
    seen: Counter[str] = Counter()
    low: dict[str, float] = {}
    high: dict[str, float] = {}
    total = 0
    if not path.exists():
        return {
            "checked": False,
            "source": None,
            "total_samples": 0,
            "keys": [],
            "note": "train 样本文件不存在：未检查恒定 / 共线键。",
        }
    opener = gzip.open if path.suffix == ".gz" else open
    try:
        with opener(path, "rt", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                row = json.loads(line)
                if not isinstance(row, Mapping) or row.get("t") != "samp":
                    continue
                total += 1
                flat = row.get("f") or []
                for index in range(0, len(flat) - 1, 2):
                    key = flat[index]
                    if key not in targets:
                        continue
                    value = float(flat[index + 1])
                    seen[key] += 1
                    if key not in low or value < low[key]:
                        low[key] = value
                    if key not in high or value > high[key]:
                        high[key] = value
    except (OSError, ValueError) as error:
        raise AiEvalSpecError(f"train 样本文件读不了：{path}（{error}）") from error
    if total <= 0:
        return {
            "checked": False,
            "source": None,
            "total_samples": 0,
            "keys": [],
            "note": "train 样本文件没有 samp 行：未检查恒定 / 共线键。",
        }
    constants = [
        {"key": key, "value": low[key], "seen": seen[key], "total": total}
        for key in sorted(targets)
        if seen[key] == total and low[key] == high[key] and low[key] != 0.0
    ]
    return {
        "checked": True,
        "source": path,
        "total_samples": total,
        "keys": constants,
        "note": _CONSTANT_NOTE,
    }


def build_qreport(
    *,
    calibration_report: Path | None = None,
    gold_report: Path | None = None,
    canary_report: Path | None = None,
    sealed_report: Path | None = None,
    manifest_path: Path | None = None,
    review_path: Path | None = None,
    weights_module: Path | None = None,
    train_samples: Path | None = None,
    repo_root: Path | None = None,
    watch_base: str | None = None,
) -> dict[str, Any]:
    """读落盘读数 + git 数据，返回 ``q-eval-vN`` 版本报告（纯数据，不写文件）。

    ``watch_base``（票 08）= 观战入口的基 URL（缺省 :data:`WATCH_BASE` = 本机 8100）；
    只进 ``reactions.watch`` 与 HTML 的每行「候选 / 基线」链接，不改任何读数。
    """
    root = Path(repo_root).resolve() if repo_root is not None else repository_root()
    resolved_watch_base = (watch_base or WATCH_BASE).rstrip("/") + "/"
    weights_file = _resolve(root, weights_module or WEIGHTS_PATH)
    manifest_file = _resolve(root, manifest_path or MANIFEST_PATH)
    review_file = _resolve(root, review_path or REVIEW_PATH)
    calibration_file = _resolve(root, calibration_report or DEFAULT_CALIBRATION_REPORT)
    gold_file = _resolve(root, gold_report or DEFAULT_GOLD_REPORT)
    canary_file = _resolve(root, canary_report or DEFAULT_CANARY_REPORT)
    sealed_file = _resolve(root, sealed_report or DEFAULT_SEALED_REPORT)

    if not weights_file.exists():
        raise AiEvalSpecError(f"权重模块不存在：{weights_file}")
    weights_sha = _sha256_file(weights_file)
    manifest = _load_json(manifest_file, "feature manifest")
    manifest_sha = _sha256_file(manifest_file)
    expected_manifest = str(Q_EVAL_V1_META["manifest_v1_sha256"])
    if manifest_sha != expected_manifest:
        raise AiEvalSpecError(
            "feature manifest 的 sha256 与权重模块记录的 manifest_v1_sha256 不一致："
            f"{manifest_sha} != {expected_manifest}（清单被改过 / 拿错文件）"
        )
    review = _load_json(review_file, "review 字段")
    if review.get("schema") != REVIEW_SCHEMA:
        raise AiEvalSpecError(
            f"review 字段的 schema 必须是 {REVIEW_SCHEMA}，得到 {review.get('schema')!r}"
        )
    if str(review.get("version")) != Q_EVAL_V1.name:
        raise AiEvalSpecError(
            f"review 字段的 version 必须是 {Q_EVAL_V1.name}，得到 {review.get('version')!r}"
        )
    review_sha = _sha256_file(review_file)

    calibration = _load_json(calibration_file, "校准报告")
    if calibration.get("schema") != "sgs.qeval.report.v1":
        raise AiEvalSpecError(
            f"校准报告的 schema 不是 sgs.qeval.report.v1：{calibration.get('schema')!r}"
        )
    if str(calibration.get("version")) != Q_EVAL_V1.name:
        raise AiEvalSpecError(
            f"校准报告的 version 必须是 {Q_EVAL_V1.name}，得到 {calibration.get('version')!r}"
        )
    if str(calibration.get("weights_source_sha256")) != weights_sha:
        raise AiEvalSpecError(
            "校准报告的 weights_source_sha256 与当前权重模块不一致："
            f"{calibration.get('weights_source_sha256')} != {weights_sha}"
        )
    if calibration.get("complete") is not True:
        raise AiEvalSpecError("校准报告 complete 不是 true（不完整草稿不能出正式报告）")
    if calibration.get("leakage", {}).get("ok") is not True:
        raise AiEvalSpecError("校准报告的泄漏检查不是 ok（train / dev / gold / sealed 有交集）")

    weights_map, temperature, coverage_map, manifest_info = _prepare_inputs(
        calibration, manifest
    )
    samples_file = _resolve(root, train_samples or DEFAULT_TRAIN_SAMPLES)
    support = _scan_train_support(samples_file, weights_map)
    constant_keys = {entry["key"] for entry in support["keys"]}

    # 质量三件的输入形状（与 qsealed.collect_quality 同一口径；阈值函数读它）。
    cal_dev = calibration["calibration"]["dev"]
    gold = _load_json(gold_file, "金标报告")
    canary = _load_json(canary_file, "canary 报告")
    gold_model = gold.get("q_model") or {}
    if gold_model.get("name") != Q_EVAL_V1.name:
        raise AiEvalSpecError(f"金标报告的 Q 版本不是 {Q_EVAL_V1.name}")
    if gold_model.get("weights_sha256") not in (None, weights_sha):
        raise AiEvalSpecError(
            "金标报告的 q_model.weights_sha256 与当前权重模块不一致："
            f"{gold_model.get('weights_sha256')} != {weights_sha}"
        )
    canary_model = canary.get("q_model") or {}
    if canary_model.get("name") != Q_EVAL_V1.name:
        raise AiEvalSpecError(f"canary 报告的 Q 版本不是 {Q_EVAL_V1.name}")

    canary_errors = canary.get("errors")
    quality_input = {
        "calibration": {
            "slices": {name: cal_dev.get(name) for name in ("overall", "landlord", "farmer")},
            "version": calibration.get("version"),
            "status": calibration.get("status"),
            "weights_source_sha256": calibration.get("weights_source_sha256"),
        },
        "gold": {
            "agreement": gold.get("agreement"),
            "calibration": gold.get("calibration"),
            "counts": gold.get("counts"),
            "partial": gold.get("partial"),
            "batch": gold.get("batch"),
        },
        "canary": {
            "readings": canary.get("readings"),
            "counts": canary.get("counts"),
            "partial": canary.get("partial"),
            "errors": len(canary_errors) if isinstance(canary_errors, list) else canary_errors,
            "batch": canary.get("batch"),
        },
    }
    quality_flags = quality_verdict(quality_input)

    sealed_payload: dict[str, Any] | None = None
    sealed_sha: str | None = None
    if sealed_file.exists():
        sealed = _load_json(sealed_file, "sealed 报告")
        sealed_sha = _sha256_file(sealed_file)
        sealed_model = sealed.get("q_model") or {}
        if sealed_model.get("name") != Q_EVAL_V1.name:
            raise AiEvalSpecError(f"sealed 报告的 Q 版本不是 {Q_EVAL_V1.name}")
        if sealed_model.get("weights_sha256") not in (None, weights_sha):
            raise AiEvalSpecError(
                "sealed 报告的 q_model.weights_sha256 与当前权重模块不一致："
                f"{sealed_model.get('weights_sha256')} != {weights_sha}"
            )
        recorded_thresholds = (sealed.get("thresholds") or {}).get("sha256")
        if recorded_thresholds not in (None, thresholds_digest()):
            raise AiEvalSpecError(
                "sealed 报告的阈值 sha 与当前 qthresholds 不一致："
                f"{recorded_thresholds} != {thresholds_digest()}"
            )
        sealed_payload = sealed

    # 因素总表：静态清单键 ∪ 覆盖键 ∪ dev-only ∪ 权重表 ∪ review 引用的键（不藏 0 样本键）。
    review_keys = _review_key_sets(review)
    dev_only = [str(key) for key in (calibration["coverage"].get("dev_only_keys") or [])]
    all_keys = sorted(
        set(manifest_info)
        | set(coverage_map)
        | set(weights_map)
        | set(dev_only)
        | review_keys
    )
    factors: list[dict[str, Any]] = []
    for key in all_keys:
        try:
            factors.append(
                _factor_entry(
                    key,
                    manifest_info=manifest_info,
                    weights_map=weights_map,
                    coverage_map=coverage_map,
                    temperature=temperature,
                    constant_keys=constant_keys,
                )
            )
        except ValueError as error:
            raise AiEvalSpecError(f"特征键不合法（manifest / review / 报告里的键）：{error}") from error
    factors.sort(key=_factor_priority)
    factors_by_key = {factor["key"]: factor for factor in factors}

    status_counts = Counter(factor["status"] for factor in factors)
    group_counts = Counter(factor["group"] for factor in factors)
    reason_counts = Counter(
        reason for factor in factors for reason in factor["reasons"]
    )
    factor_summary = {
        "total": len(factors),
        "by_status": {
            "learned": status_counts.get("learned", 0),
            "anchor": status_counts.get("anchor", 0),
            "suspicious": status_counts.get("suspicious", 0),
        },
        "by_reason": {
            "direction_flip": reason_counts.get("direction_flip", 0),
            "low_coverage": reason_counts.get("low_coverage", 0),
            "big_change": reason_counts.get("big_change", 0),
        },
        "with_fitted": sum(1 for factor in factors if factor["fitted_in_table"]),
        "collinear": len(constant_keys),
        "by_group": [
            {"group": group, "label": _GROUP_LABELS.get(group, group), "count": count}
            for group, count in sorted(group_counts.items(), key=lambda item: (-item[1], item[0]))
        ],
        "criteria": {
            "low_coverage_samples": LOW_COVERAGE_SAMPLES,
            "low_coverage_delta": LOW_COVERAGE_DELTA,
            "big_delta": BIG_DELTA,
        },
        "review_coverage_gate": {
            "min_games": THIN_COVERAGE_GAMES,
            "min_samples": THIN_COVERAGE_SAMPLES,
        },
    }

    suspicious: dict[str, Any] = {
        "top_n": TOP_N,
        "criteria": dict(factor_summary["criteria"]),
        "counts": dict(factor_summary["by_reason"]),
        "items": {},
        "all": [
            {"key": factor["key"], "reasons": list(factor["reasons"])}
            for factor in factors
            if factor["reasons"]
        ],
    }
    for reason in ("direction_flip", "low_coverage", "big_change"):
        flagged = [factor for factor in factors if reason in factor["reasons"]]
        flagged.sort(key=lambda item: (-abs(item["delta"]), -item["samples"], item["key"]))
        suspicious["items"][reason] = flagged[:TOP_N]

    skills = _build_skills(manifest, calibration, factors_by_key)
    skill_summary = {
        "total": len(skills),
        "by_status": {
            "learned": sum(1 for skill in skills if skill["status"] == "learned"),
            "still_on_anchor": sum(
                1 for skill in skills if skill["status"] == "still_on_anchor"
            ),
            "suspicious": sum(1 for skill in skills if skill["status"] == "suspicious"),
        },
        "with_coverage": sum(1 for skill in skills if skill["samples"] > 0),
    }

    review_payload = {
        "source": _rel_path(root, review_file),
        "sha256": review_sha,
        "note": str(review.get("note") or ""),
        "anchor_overrides": _normalize_overrides(review),
        "constraints": _evaluate_constraints(review, factors_by_key),
        "coverage_gate": {
            "min_games": THIN_COVERAGE_GAMES,
            "min_samples": THIN_COVERAGE_SAMPLES,
            "note": "任一侧 games 或 samples 低于门槛 ⇒ 该键 / 该对标「低覆盖不判」，不算违反。",
        },
        "gate1": dict(review.get("gate1") or {}),
        "gate2": dict(review.get("gate2") or {}),
    }
    gate1_status = str((review.get("gate1") or {}).get("status") or "pending")
    status = {"passed": "signed", "signed": "signed", "rejected": "rejected"}.get(
        gate1_status, "draft"
    )

    reactions = _build_reactions(
        root, sealed_payload, sealed_sha, sealed_file, watch_base=resolved_watch_base
    )

    train = calibration["data"]["train"]
    dev = calibration["data"]["dev"]
    quality = {
        "calibration": {
            **quality_input["calibration"],
            "pass": bool(quality_flags["calibration"]),
            "source": _rel_path(root, calibration_file),
            "sha256": _sha256_file(calibration_file),
        },
        "gold": {
            **quality_input["gold"],
            "pass": bool(quality_flags["gold"]),
            "source": _rel_path(root, gold_file),
            "sha256": _sha256_file(gold_file),
        },
        "canary": {
            **quality_input["canary"],
            "pass": bool(quality_flags["canary"]),
            "source": _rel_path(root, canary_file),
            "sha256": _sha256_file(canary_file),
        },
        "verdict": {
            "calibration": bool(quality_flags["calibration"]),
            "gold": bool(quality_flags["gold"]),
            "canary": bool(quality_flags["canary"]),
            "all_passed": bool(all(quality_flags.values())),
        },
        "thresholds": {
            "source": "tools/ai_eval/qthresholds.py",
            "sha256": thresholds_digest(),
            "values": json.loads(json.dumps(THRESHOLDS, ensure_ascii=False)),
            "frozen": THRESHOLDS.get("frozen"),
        },
    }

    model = calibration["model"]
    samples_sha = _sha256_file(samples_file) if samples_file.exists() else None
    meta = {
        "schema": REPORT_SCHEMA,
        "generated_by": "tools/ai_eval/qreport.py",
        "name": Q_EVAL_V1.name,
        "status": status,
        "complete": True,
        "formula": str(calibration.get("formula") or "Q(s,a) = sigmoid((b + sum_f w_f * f(s,a)) / T)"),
        "reference_commit": str(Q_EVAL_V1_META["reference_commit"]),
        "weights": {
            "path": _rel_path(root, weights_file),
            "sha256": weights_sha,
            "rows_sha256": _canonical_sha256(
                {
                    "rows": [[key, int(round(weights_map[key] * int(model["weight_scale"])))] for key in sorted(weights_map)],
                    "scale": int(model["weight_scale"]),
                    "intercept_milli": int(model["intercept_milli"]),
                    "temperature": temperature,
                }
            ),
            "module_status": str(Q_EVAL_V1_META["status"]),
            "scale": int(model["weight_scale"]),
            "rows": len(weights_map),
        },
        "manifest": {
            "path": _rel_path(root, manifest_file),
            "sha256": manifest_sha,
            "schema": manifest.get("schema"),
            "source_commit": manifest.get("source_commit"),
            "source_sha256": manifest.get("source_sha256"),
            "deck_profile": manifest.get("deck_profile"),
            "anchor_table_source": "manifest v1（票 01；用户 2026-12-16 签 Q33A）",
        },
        "model": {
            "temperature": temperature,
            "intercept": float(model["intercept"]),
            "intercept_milli": int(model["intercept_milli"]),
            "lambda": float(model["lambda"]),
            "lambda_grid": list(model.get("lambda_grid") or []),
            "intercept_lambda": float(model["intercept_lambda"]),
            "keys_seen": int(model.get("keys_seen", 0)),
            "keys_fitted": int(model.get("keys_fitted", 0)),
            "samples": int(model.get("samples", 0)),
            "games": int(model.get("games", 0)),
            "optimizer": dict(model.get("optimizer") or {}),
        },
        "data": {
            "train": dict(train),
            "dev": dict(dev),
            "leakage": dict(calibration.get("leakage") or {}),
        },
        "coverage_summary": dict(calibration["coverage"].get("summary") or {}),
        "factor_keys": {
            "total": len(factors),
            "static_manifest": len(manifest_info),
            "dev_only": len(dev_only),
        },
        "sources": {
            "calibration": {
                "path": _rel_path(root, calibration_file),
                "sha256": _sha256_file(calibration_file),
            },
            "gold": {"path": _rel_path(root, gold_file), "sha256": _sha256_file(gold_file)},
            "canary": {"path": _rel_path(root, canary_file), "sha256": _sha256_file(canary_file)},
            "sealed": (
                {"path": _rel_path(root, sealed_file), "sha256": sealed_sha}
                if sealed_sha is not None
                else None
            ),
            "review": {"path": _rel_path(root, review_file), "sha256": review_sha},
            "thresholds": {"sha256": thresholds_digest()},
            "train_samples": {
                "path": _rel_path(root, samples_file),
                "sha256": samples_sha,
                "checked": bool(support["checked"]),
                "samples": int(support["total_samples"]),
            },
        },
        "evidence": {
            "weights_module_sha256": weights_sha,
            "manifest_v1_sha256": manifest_sha,
            "thresholds_sha256": thresholds_digest(),
            "calibration_report_sha256": _sha256_file(calibration_file),
            "gold_report_sha256": _sha256_file(gold_file),
            "canary_report_sha256": _sha256_file(canary_file),
            "sealed_report_sha256": sealed_sha,
            "review_sha256": review_sha,
            "train_samples_sha256": samples_sha,
        },
    }

    readme = {
        "formula": meta["formula"],
        "logit": (
            "每个键的权重是「分」（与 position.py / heuristic.py 的手写表同一量纲）；"
            "logit 贡献 = 权重 ÷ T × 特征值。Q = sigmoid((b + Σ w·f) / T)，"
            "取值在 (0, 1)，可读成「这一步选下去、行动者所在阵营最终胜出的概率读数」。"
        ),
        "anchor": (
            "锚 = manifest v1（票 01 签收）给的拟合先验：B 恒 1.0；C 用关系系数；A 用 "
            "SKILL_VALUES 手写值（形状档 / 未登记回落 2.0）；局面关系项 = position.py 因子 × "
            "关系符号；自己手牌 = 现有牌价；选项 = _OPTION_VALUES；其余（上下文 / 交互 / 身份交叉）0。"
        ),
        "fitted": (
            "拟合 = 行为 Q 在 qeval-train-1 上的 logistic 拟合值；权重表里没有的键回落锚"
            "（fitted_in_table=false，Δ = 0）。"
        ),
        "delta": (
            "Δ = 拟合 − 锚。q-eval-v1 的上一版就是 manifest v1 锚表；表里同时给 Δ（分）与 "
            "Δ ÷ T（logit/单位）。"
        ),
        "coverage": "覆盖 = 该键在 qeval-train-1 的样本里出现的次数（samples）与涉及的对局数（games）。",
        "status": {
            "learned": "学到：权重表有拟合值，且不是「保持锚」或「可疑」；恒定键也落这一类（另标 constant）。",
            "anchor": "保持锚：权重表没有这个键（回落锚）或拟合值恰等于锚。",
            "suspicious": (
                "可疑：方向与锚相反（fitted × anchor < 0，恒定 / 共线键除外），或低覆盖但偏离大"
                f"（samples ≤ {LOW_COVERAGE_SAMPLES} 且 |Δ| ≥ {LOW_COVERAGE_DELTA}）。"
                f"「变动大」（|Δ| ≥ {BIG_DELTA}）不单独改状态，但会进入「要你判断的几条」。"
            ),
        },
        "collinearity": (
            "恒定 / 共线键：该键在全部 train 样本里取同一个非零值（与截距共线）⇒ 单独权重的符号"
            "由岭先验对 b + w 的分摊决定、不可辨识；不判方向，另列在 collinearity。"
        ),
        "review_metrics": (
            "约束判法：pair_order 比较总效应 =（b 项拟合 + x 交互拟合）× 该侧 B 值"
            "（无符号 B 项两侧都 = 1；救人 友 +6 / 敌 −6、帮助座位 友 +2 / 敌 −2）；任一侧 "
            f"games < {THIN_COVERAGE_GAMES} 或 samples < {THIN_COVERAGE_SAMPLES} ⇒ 低覆盖不判；"
            "恒定键不判方向。违反项只标红、不静默强制。"
        ),
        "quality": (
            "质量三件（校准 / 金标 / canary）读自已落盘报告，按 qthresholds.py 的冻结阈值判"
            "是否过线；缺读数 = 未过（未测 ≠ 通过）。"
        ),
        "reactions": (
            "考试反应来自 sealed 考卷（已用后退役）；top-N 每组 20 条，字段 seed / seq / seat "
            "可在票 08 的牌桌只读观战入口定位（每行两条链接：候选 / 基线；入口 URL 的基址见 "
            "reactions.watch.base）；reaction 不用于调参。"
        ),
        "review": (
            "review 字段（tools/ai_eval/qreview.json）：用户可改锚（anchor_overrides）/ 约束"
            "（constraints）；报告把违反项标红、不静默强制。改锚 = 新 q-eval 版本（门 1 重签）。"
            "改锚 / 约束不改变本报告已显示的拟合值。"
        ),
        "weights_module_status": (
            "权重模块里的 Q_EVAL_V1_STATUS 保留拟合产物字面量 "
            f"{Q_EVAL_V1_META['status']!r}；它不承载签收状态（改字节会改权重 sha，"
            "已落盘读数的证据就对不上了）。签收状态在 review.gate1 / 台账。"
        ),
    }

    report = {
        "schema": REPORT_SCHEMA,
        "version": Q_EVAL_V1.name,
        "status": status,
        "meta": meta,
        "readme": readme,
        "factor_summary": factor_summary,
        "factors": factors,
        "collinearity": {
            "checked": bool(support["checked"]),
            "source": _rel_path(root, samples_file),
            "total_samples": int(support["total_samples"]),
            "keys": list(support["keys"]),
            "note": str(support["note"]),
        },
        "suspicious": suspicious,
        "skill_summary": skill_summary,
        "skills": skills,
        "quality": quality,
        "reactions": reactions,
        "review": review_payload,
        "weights": {
            "scale": int(model["weight_scale"]),
            "intercept_milli": int(model["intercept_milli"]),
            "rows": [[key, int(round(weights_map[key] * int(model["weight_scale"])))] for key in sorted(weights_map)],
        },
        "notes": [
            "本报告只读：不跑对局、不拟合、不重算读数；同输入重生成逐字节相同（不写时间戳）。",
            "质量三件全过才允许门 1 签；门 2 的 sealed reaction + 胜率护栏见 reactions 与台账 §2.2。",
            "Q 读数不进决策路径；不写记录流；不改身份局路径。",
            "恒定键（与截距共线）不判方向；review 约束按总效应比较、低覆盖不判"
            "（门槛见 review.coverage_gate）。",
            "sealed / gold 种子未进入训练或校准；sealed-2 已用后退役，不拿 sealed 调参。",
        ],
    }
    return report


def _build_skills(
    manifest: Mapping[str, Any],
    calibration: Mapping[str, Any],
    factors_by_key: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    manifest_skills = {
        str(entry.get("skill_id")): entry
        for entry in (manifest.get("skills") or [])
        if entry.get("skill_id")
    }
    coverage_map = {
        str(entry.get("skill")): entry
        for entry in (calibration["coverage"].get("skills") or [])
        if entry.get("skill")
    }
    skills: list[dict[str, Any]] = []
    for skill_id in sorted(set(manifest_skills) | set(coverage_map)):
        raw = manifest_skills.get(skill_id, {})
        coverage = coverage_map.get(skill_id, {})
        keys = [str(key) for key in (coverage.get("keys") or [])]
        a_keys = [
            key
            for key in keys
            if key.startswith(f"a|{skill_id}|") and key in factors_by_key
        ]
        anchor_raw = raw.get("a_anchor")
        if anchor_raw is None:
            anchor = factors_by_key[a_keys[0]]["anchor"] if a_keys else None
        else:
            anchor = float(anchor_raw)
        samples_total = sum(int(factors_by_key[key]["samples"]) for key in a_keys)
        if a_keys and samples_total > 0:
            raw_fitted = (
                sum(
                    factors_by_key[key]["fitted"] * int(factors_by_key[key]["samples"])
                    for key in a_keys
                )
                / samples_total
            )
        else:
            raw_fitted = None
        # 没有 A 键 / 没有覆盖 ⇒ A 拟合仍读锚（Δ = 0；状态仍是「仍在锚上」）。
        fitted = raw_fitted if raw_fitted is not None else anchor
        delta = fitted - anchor if fitted is not None and anchor is not None else None
        moved = [
            key
            for key in a_keys
            if factors_by_key[key]["fitted_in_table"]
            and abs(factors_by_key[key]["delta"]) > 1e-12
        ]
        if not moved or raw_fitted is None or abs(delta or 0.0) <= 1e-12:
            status = "still_on_anchor"
        elif any(factors_by_key[key]["status"] == "suspicious" for key in a_keys):
            status = "suspicious"
        else:
            status = "learned"
        skills.append(
            {
                "skill": skill_id,
                "category": raw.get("category") or ("unregistered" if skill_id not in manifest_skills else None),
                "known": bool(coverage.get("known", skill_id in manifest_skills)),
                "anchor": anchor,
                "fitted": fitted,
                "delta": delta,
                "samples": int(coverage.get("samples", 0) or 0),
                "games": int(coverage.get("games", 0) or 0),
                "key_count": len(keys),
                "a_key_count": len(a_keys),
                "keys": keys,
                "status": status,
            }
        )
    order = {"suspicious": 0, "learned": 1, "still_on_anchor": 2}
    skills.sort(key=lambda entry: (order.get(entry["status"], 3), -entry["samples"], entry["skill"]))
    return skills


def _build_reactions(
    root: Path,
    sealed: Mapping[str, Any] | None,
    sealed_sha: str | None,
    sealed_file: Path,
    *,
    watch_base: str = WATCH_BASE,
) -> dict[str, Any]:
    if sealed is None:
        return {
            "available": False,
            "note": "sealed 报告不存在（未跑 / 路径不对）；reaction 一节留空（门 1 不要求 sealed）。",
            "groups": {},
            "top_n": TOP_N,
            "watch": _watch_block(watch_base),
        }
    reactions = sealed.get("reactions") or {}
    q_readout = sealed.get("q_readout") or {}
    winrate = sealed.get("winrate") or {}
    return {
        "available": True,
        "source": _rel_path(root, sealed_file),
        "sha256": sealed_sha,
        "batch": sealed.get("batch"),
        "candidate": sealed.get("candidate"),
        "baseline": sealed.get("baseline"),
        "reference": sealed.get("reference"),
        "exam": sealed.get("exam"),
        "verdict": sealed.get("verdict"),
        "top_n": int(reactions.get("top_n", TOP_N) or TOP_N),
        "groups": dict(reactions.get("groups") or {}),
        "q_readout": {
            "comparison": q_readout.get("comparison"),
            "bootstrap": q_readout.get("bootstrap"),
        },
        "winrate": {
            "design": winrate.get("design"),
            "candidate": winrate.get("candidate"),
            "baseline": winrate.get("baseline"),
            "overall": winrate.get("overall"),
            "by_role": winrate.get("by_role"),
            "error_count": winrate.get("error_count"),
            "errors": winrate.get("errors"),
        },
        "watch": _watch_block(watch_base),
        "note": "sealed 批一次用后退役；reaction 只用于看 / 门 2，不拿 sealed 调参。",
    }


def _watch_block(base: str = WATCH_BASE) -> dict[str, Any]:
    """报告里的**观战入口**（票 08）：每行给候选 / 基线两条链接，按 seed / seq / seat + version 定位。"""
    return {
        "locator": ["seed", "seq", "seat"],
        "base": base,
        "url_template": f"{base}?watch={{seed}}:{{seq}}:{{seat}}&version={{version}}",
        "note": (
            "牌桌只读观战入口（ai-qeval 票 08）：每行两条链接（候选 / 基线）按 seed / seq / seat"
            " + version 定位；报告不复制观战界面（spec §2.7）。"
        ),
    }


def _watch_url(base: str, seed: Any, seq: Any, seat: Any, version: Any) -> str:
    """一个考试点 · 一个版本的观战链接（版本 ref 进 URL 前做一次 percent-encode）。"""
    from urllib.parse import quote

    return f"{base}?watch={int(seed)}:{int(seq)}:{int(seat)}&version={quote(str(version), safe='')}"


# ---------------------------------------------------------------------------
# HTML：单文件、只读、无外链
# ---------------------------------------------------------------------------


def _h(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _num(value: Any, digits: int = 3, *, sign: bool = False) -> str:
    if value is None:
        return "—"
    number = float(value)
    return f"{number:+.{digits}f}" if sign else f"{number:.{digits}f}"


def _badge(text: str, cls: str) -> str:
    return f'<span class="badge {cls}">{_h(text)}</span>'


def _status_badge(status: str) -> str:
    cls = {
        "learned": "ok",
        "anchor": "muted",
        "suspicious": "warn",
        "still_on_anchor": "muted",
        "pass": "ok",
        "violated": "bad",
        "disabled": "muted",
        "pending": "warn",
        "rejected": "bad",
        "signed": "ok",
        "draft": "warn",
    }.get(status, "muted")
    return _badge(_STATUS_LABELS.get(status, status), cls)


def _yes_no(value: Any) -> str:
    if value is None:
        return "—"
    return _badge("过", "ok") if value else _badge("未过", "bad")


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]], *, cls: str = "") -> str:
    out = [f'<table class="{cls}"><thead><tr>']
    out.extend(f"<th>{cell}</th>" for cell in headers)
    out.append("</tr></thead><tbody>")
    for row in rows:
        out.append("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>")
    out.append("</tbody></table>")
    return "".join(out)


_SUIT_SYMBOLS = {"spade": "♠", "heart": "♥", "club": "♣", "diamond": "♦"}


def _card_label(card: Mapping[str, Any]) -> str:
    """牌面短标签（名字 + 花色 + 点数）；两张同名【杀】靠花色 / 点数区分。"""
    name = str(card.get("name") or card.get("type") or "?")
    suit = _SUIT_SYMBOLS.get(str(card.get("suit") or ""), str(card.get("suit") or ""))
    rank = card.get("rank")
    return f"{name}{suit}{'' if rank is None else rank}"


def _format_action(action: Any) -> str:
    if not isinstance(action, Mapping):
        return str(action)
    parts = [str(action.get("kind", "?"))]
    card = action.get("card")
    if isinstance(card, Mapping):
        parts.append(_card_label(card))
    cards = action.get("cards")
    if isinstance(cards, list) and cards:
        names = []
        for item in cards:
            if isinstance(item, Mapping):
                names.append(_card_label(item))
            else:
                names.append(str(item))
        parts.append("cards=" + ",".join(names))
    if action.get("skill_id"):
        parts.append(str(action["skill_id"]))
    if action.get("choice"):
        parts.append(f"choice={action['choice']}")
    choices = action.get("choices")
    if isinstance(choices, list) and choices:
        parts.append("choices=" + ",".join(str(choice) for choice in choices))
    targets = action.get("targets")
    if isinstance(targets, list) and targets:
        parts.append("targets=" + ",".join(str(seat) for seat in targets))
    picks = action.get("picks")
    if isinstance(picks, list) and picks:
        parts.append("picks=" + ",".join(str(pick) for pick in picks))
    if action.get("designations"):
        parts.append("designations=" + ",".join(str(seat) for seat in action["designations"]))
    if action.get("counts"):
        parts.append("counts=" + json.dumps(action["counts"], ensure_ascii=False, separators=(",", ":")))
    return " ".join(part for part in parts if part)


def _factor_row_html(factor: Mapping[str, Any]) -> str:
    reasons = "、".join(_REASON_LABELS.get(reason, reason) for reason in factor["reasons"])
    status = _status_badge(factor["status"])
    if reasons:
        status += f'<span class="reason">{_h(reasons)}</span>'
    if factor.get("constant"):
        status += '<span class="reason">共线</span>'
    fitted = _num(factor["fitted"])
    if not factor["fitted_in_table"]:
        fitted += '<span class="muted">（锚）</span>'
    attrs = (
        f' data-group="{_h(factor["group"])}"'
        f' data-status="{_h(factor["status"])}"'
        f' data-key="{_h(factor["key"])}"'
        f' data-absdelta="{abs(float(factor["delta"])):.6f}"'
        f' data-samples="{int(factor["samples"])}"'
    )
    cells = [
        f'<code class="key" title="{_h(factor["value"])}">{_h(factor["key"])}</code>',
        _h(factor["group_label"]),
        _h(factor["unit"]),
        _num(factor["anchor"]),
        fitted,
        _num(factor["anchor_logit"], 4),
        _num(factor["fitted_logit"], 4),
        _num(factor["delta"], sign=True),
        _num(factor["delta_logit"], 4, sign=True),
        f'{int(factor["samples"])} / {int(factor["games"])}',
        status,
    ]
    return f"<tr{attrs}>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"


def _render_overview(report: Mapping[str, Any]) -> str:
    meta = report["meta"]
    data = meta["data"]
    train, dev, leak = data["train"], data["dev"], data["leakage"]
    coverage = meta["coverage_summary"]
    quality = report["quality"]
    review = report["review"]
    gate1 = review.get("gate1") or {}
    gate2 = review.get("gate2") or {}

    def _approval_badge(entry: Mapping[str, Any]) -> str:
        status = str(entry.get("status") or "pending")
        return _badge(_STATUS_LABELS.get(status, status), _status_badge_class(status))

    gate1_badge = _approval_badge(gate1)
    gate2_badge = _approval_badge(gate2)
    rows = [
        ["版本", f"<strong>{_h(meta['name'])}</strong> {_badge(_STATUS_LABELS.get(meta['status'], meta['status']), _status_badge_class(meta['status']))}"],
        ["参照 commit", f"<code>{_h(meta['reference_commit'])}</code>"],
        [
            "权重模块",
            f"<code>{_h(meta['weights']['path'])}</code><br>sha256 <code>{_h(meta['weights']['sha256'])}</code>"
            f"<br>行 {meta['weights']['rows']} 行 · 刻度 {meta['weights']['scale']} · 模块内状态字面量 "
            f"<code>{_h(meta['weights']['module_status'])}</code>",
        ],
        ["权重行摘要", f"<code>{_h(meta['weights']['rows_sha256'])}</code>"],
        [
            "feature manifest",
            f"<code>{_h(meta['manifest']['path'])}</code> · sha256 <code>{_h(meta['manifest']['sha256'])}</code>"
            f"<br>schema {_h(meta['manifest']['schema'])} · 源 commit <code>{_h(meta['manifest']['source_commit'])}</code>"
            f" · 牌堆 <code>{_h(meta['manifest']['deck_profile'])}</code>",
        ],
        ["锚表来源", _h(meta["manifest"]["anchor_table_source"])],
        [
            "模型参数",
            f"T = {_num(meta['model']['temperature'])}；b = {_num(meta['model']['intercept'])}"
            f"（{meta['model']['intercept_milli']}‰）；λ = {_num(meta['model']['lambda'])}"
            f"（网格 {_h(meta['model']['lambda_grid'])}）；截距 λ = {_num(meta['model']['intercept_lambda'])}",
        ],
        [
            "训练批",
            f"<code>{_h(train['batch'])}</code> · {train['games']}/{train['deals']} 局 · {train['samples']} 询问 · "
            f"seed sha <code>{_h(train['seed_sha256'])}</code> · 文件 sha <code>{_h(train['file_sha256'])}</code> · "
            f"errors {len(train['errors'])} · complete {train['complete']} · 随机席位 {train['random_seat_count']} "
            f"（{train['random_seat_fraction']:.1%}）",
        ],
        [
            "校准 / 留出批",
            f"<code>{_h(dev['batch'])}</code> · {dev['games']}/{dev['deals']} 局 · {dev['samples']} 询问 · "
            f"seed sha <code>{_h(dev['seed_sha256'])}</code> · 文件 sha <code>{_h(dev['file_sha256'])}</code> · "
            f"errors {len(dev['errors'])} · complete {dev['complete']}",
        ],
        [
            "泄漏检查",
            f"train-sealed {leak.get('train_sealed_overlap')} · train-gold {leak.get('train_gold_overlap')} · "
            f"dev-sealed {leak.get('dev_sealed_overlap')} · dev-gold {leak.get('dev_gold_overlap')} · "
            f"train-dev {leak.get('train_dev_overlap')} ⇒ ok = {leak.get('ok')}",
        ],
        [
            "覆盖",
            f"特征键 {coverage.get('keys_seen', '—')} 个（已拟合 {coverage.get('keys_with_fitted', '—')}）· "
            f"因素总表 {meta['factor_keys']['total']} 个键（静态清单键 {meta['factor_keys']['static_manifest']} · "
            f"dev-only {meta['factor_keys']['dev_only']}） · "
            f"技能版本 {coverage.get('heroes_seen', '—')}/{coverage.get('heroes_total', '—')} · "
            f"技能 {coverage.get('skills_seen', '—')}/{coverage.get('skills_total', '—')}",
        ],
        [
            "质量三件",
            f"校准 {_yes_no(quality['verdict']['calibration'])} · 金标 {_yes_no(quality['verdict']['gold'])} · "
            f"canary {_yes_no(quality['verdict']['canary'])} · 总判定 {_yes_no(quality['verdict']['all_passed'])}",
        ],
        [
            "冻结阈值",
            f"sha <code>{_h(quality['thresholds']['sha256'])}</code> · 冻结日 {_h(quality['thresholds']['frozen'])}"
            f"（{_h(quality['thresholds']['source'])}）",
        ],
        [
            "审批",
            f"门 1：{gate1_badge} {_h(gate1.get('decision', ''))} {_h(gate1.get('date', ''))}；"
            f"门 2：{gate2_badge} {_h(gate2.get('decision', ''))} {_h(gate2.get('date', ''))}",
        ],
        [
            "复算",
            "<code>PYTHONPATH=tools .venv/bin/python -m ai_eval qreport"
            " --report runs/ai-q-eval/q-eval-v1.report.json --html runs/ai-q-eval/q-eval-v1.html</code>",
        ],
    ]
    return _table(["项", "值"], rows, cls="kv")


def _status_badge_class(status: str) -> str:
    return {
        "passed": "ok",
        "signed": "ok",
        "rejected": "bad",
        "pending": "warn",
        "draft": "warn",
    }.get(status, "muted")


def _render_readme(report: Mapping[str, Any]) -> str:
    readme = report["readme"]
    status = readme["status"]
    status_rows = [
        [_status_badge("learned"), _h(status["learned"])],
        [_status_badge("anchor"), _h(status["anchor"])],
        [_status_badge("suspicious"), _h(status["suspicious"])],
    ]
    return (
        f'<p class="formula"><code>{_h(readme["formula"])}</code></p>'
        f'<p>{_h(readme["logit"])}</p>'
        f"<h3>锚 / 拟合 / Δ</h3><p>{_h(readme['anchor'])}</p><p>{_h(readme['fitted'])}</p>"
        f"<p>{_h(readme['delta'])}</p><h3>覆盖</h3><p>{_h(readme['coverage'])}</p>"
        f"<h3>状态</h3>{_table(['状态', '含义'], status_rows)}"
        f"<p>{_h(readme['collinearity'])}</p>"
        f"<p>{_h(readme['quality'])}</p><p>{_h(readme['reactions'])}</p>"
        f"<p>{_h(readme['review'])}</p><p>{_h(readme['review_metrics'])}</p>"
        f'<p class="muted">{_h(readme["weights_module_status"])}</p>'
    )


def _render_quality(report: Mapping[str, Any]) -> str:
    quality = report["quality"]
    calibration = quality["calibration"]
    gold = quality["gold"]
    canary = quality["canary"]
    verdict = quality["verdict"]
    slices = calibration.get("slices") or {}
    cal_rows = []
    for name in ("overall", "landlord", "farmer"):
        entry = slices.get(name) or {}
        cal_rows.append(
            [
                _h(name),
                str(entry.get("n", "—")),
                _num(entry.get("base_rate"), 4),
                _num(entry.get("log_loss"), 4),
                _num(entry.get("brier"), 4),
                _num(entry.get("ece"), 4),
                _num(entry.get("base_log_loss"), 4),
                _num(entry.get("base_brier"), 4),
                _num(entry.get("delta_log_loss"), 4, sign=True),
                _num(entry.get("delta_brier"), 4, sign=True),
            ]
        )
    agreement = gold.get("agreement") or {}
    gold_cal = gold.get("calibration") or {}
    top1 = agreement.get("top1") or {}
    top1d = agreement.get("top1_distinct") or {}
    pairwise = agreement.get("pairwise") or {}
    mae = agreement.get("mae") or {}
    gap = agreement.get("gap") or {}
    gold_rows = [
        ["top-1 一致（按定义）", f"{top1.get('agree', '—')} / {top1.get('total', '—')} = {_num(top1.get('rate'), 3)}"],
        ["top-1 一致（rollout 分得开）", f"{top1d.get('agree', '—')} / {top1d.get('total', '—')} = {_num(top1d.get('rate'), 3)}"],
        ["候选对方向一致", f"{pairwise.get('concordant', '—')} 对一致 / {pairwise.get('discordant', '—')} 对相反 / {pairwise.get('tied', '—')} 对并列 ⇒ 率 {_num(pairwise.get('rate'), 3)}"],
        ["平均 |Q − rollout 胜率|（MAE）", f"{_num(mae.get('mean'), 4)}（n={mae.get('count', '—')}）"],
        ["平均 |Q 差 − 胜率差|（gap）", f"{_num(gap.get('mean_abs_diff'), 4)}（n={gap.get('points', '—')}）"],
        ["分支级 log loss / Brier", f"{_num(gold_cal.get('log_loss'), 4)} / {_num(gold_cal.get('brier'), 4)}（恒先验 {_num(gold_cal.get('constant_log_loss'), 4)} / {_num(gold_cal.get('constant_brier'), 4)}；base rate {_num(gold_cal.get('base_rate'), 4)}）"],
    ]
    canary_rows = []
    readings = canary.get("readings") or {}
    for metric in ("heuristic_vs_random", "heuristic_vs_decline"):
        groups = readings.get(metric) or {}
        for name in ("overall", "landlord", "farmer"):
            entry = groups.get(name) or {}
            ci = entry.get("ci95")
            ci_text = f"[{_num(ci[0], 4)}, {_num(ci[1], 4)}]" if isinstance(ci, (list, tuple)) and len(ci) == 2 else "—"
            canary_rows.append(
                [
                    _h(metric),
                    _h(name),
                    _num(entry.get("mean_diff"), 4),
                    ci_text,
                    f"{entry.get('win', '—')} / {entry.get('tie', '—')} / {entry.get('loss', '—')}",
                    str(entry.get("points", "—")),
                ]
            )
    thresholds = quality["thresholds"]
    values = thresholds["values"]
    threshold_rows = [
        ["calibration", f"log_loss < 恒先验、Brier < 恒先验（三切片）；ECE ≤ {values['calibration']['max_ece_overall']}（overall）/ ≤ {values['calibration']['max_ece_role']}（按角色）"],
        ["gold", f"方向一致 ≥ {values['gold']['min_pairwise_concordance']}、MAE ≤ {values['gold']['max_mae']}、top-1（分得开）≥ {values['gold']['min_top1_distinct_rate']}、分支 log loss ≤ 恒先验"],
        ["canary", f"均值差 ≥ {values['canary']['min_mean_diff']} 且 CI 下界 > 0（两项）；按角色同向"],
        ["sealed（门 2）", f"所选 Q CI 下界 > 0、悔值 CI 上界 < 0、errors = 0、768 副全打分（见 reactions）"],
        ["winrate（门 2）", f"CI 下界 ≥ −δ，δ = {values['winrate']['delta']}（配对差因子 {values['winrate']['paired_variance_factor']}；不是身份局 0.408）"],
    ]
    return (
        f'<p class="verdict-line">总判定：{_yes_no(verdict["all_passed"])} —— '
        f'校准 {_yes_no(verdict["calibration"])} · 金标 {_yes_no(verdict["gold"])} · canary {_yes_no(verdict["canary"])}'
        f'（阈值 sha <code>{_h(thresholds["sha256"])}</code>，冻结 {_h(thresholds["frozen"])}）</p>'
        f"<h3>校准（留出批 qeval-dev-1）</h3>"
        + _table(
            ["切片", "n", "正例率", "log loss", "Brier", "ECE", "恒先验 log loss", "恒先验 Brier", "Δ log loss", "Δ Brier"],
            cal_rows,
        )
        + f"<p class='muted'>来源：<code>{_h(calibration.get('source'))}</code></p>"
        + "<h3>金标一致（qeval-gold-1 50 点 × 全候选 × R=16）</h3>"
        + _table(["读数", "值"], gold_rows)
        + f"<p class='muted'>来源：<code>{_h(gold.get('source'))}</code></p>"
        + "<h3>canary（留出批，现行启发式 vs 随机 / 合法放弃）</h3>"
        + _table(["对比", "切片", "均值差", "95% CI", "胜 / 平 / 负", "点数"], canary_rows)
        + f"<p class='muted'>来源：<code>{_h(canary.get('source'))}</code></p>"
        + "<h3>冻结阈值（开卷前写死；改它就是新一轮）</h3>"
        + _table(["组", "判据"], threshold_rows)
    )


def _render_judgement(report: Mapping[str, Any]) -> str:
    suspicious = report["suspicious"]
    counts = suspicious["counts"]
    criteria = suspicious["criteria"]
    parts = [
        f'<p class="muted">口径：低覆盖 = 样本 ≤ {criteria["low_coverage_samples"]} 且 |Δ| ≥ '
        f'{criteria["low_coverage_delta"]}；变动大 = |Δ| ≥ {criteria["big_delta"]}；方向相反 = '
        f'拟合与锚异号（锚非零；恒定 / 共线键除外）。全量键与原因在 JSON 的 factors'
        f'（reasons）与 suspicious.all。</p>'
    ]
    collinearity = report.get("collinearity") or {}
    keys = collinearity.get("keys") or []
    if collinearity.get("checked") and keys:
        parts.append(
            f'<h3>恒定 / 共线键（方向不判） <span class="muted">（{len(keys)} 个；'
            f'train 样本 {collinearity.get("total_samples")} 行）</span></h3>'
        )
        parts.append(
            _table(
                ["键", "样本内取值", "出现 / 总样本", "说明"],
                [
                    [
                        f"<code>{_h(entry['key'])}</code>",
                        _num(entry.get("value")),
                        f"{entry.get('seen')} / {entry.get('total')}",
                        _h(collinearity.get("note", "")),
                    ]
                    for entry in keys
                ],
            )
        )
    labels = {
        "direction_flip": "方向与锚相反",
        "low_coverage": "低覆盖但偏离大",
        "big_change": "与上一版（锚）变动大",
    }
    for reason in ("direction_flip", "low_coverage", "big_change"):
        items = suspicious["items"].get(reason) or []
        rows = [
            [
                f"<code>{_h(factor['key'])}</code>",
                _h(factor["group_label"]),
                _num(factor["anchor"]),
                _num(factor["fitted"]),
                _num(factor["delta"], sign=True),
                f"{factor['samples']} / {factor['games']}",
                _status_badge(factor["status"]),
            ]
            for factor in items
        ]
        parts.append(
            f'<h3>{_h(labels[reason])} <span class="muted">（共 {counts.get(reason, 0)} 条；下面前 {len(items)} 条）</span></h3>'
            + _table(["键", "分组", "锚", "拟合", "Δ", "覆盖（样本 / 对局）", "状态"], rows)
        )
    return "".join(parts)


def _render_factors(report: Mapping[str, Any]) -> str:
    summary = report["factor_summary"]
    factors = report["factors"]
    groups = summary["by_group"]
    group_options = "".join(
        f'<option value="{_h(entry["group"])}">{_h(entry["label"])}（{entry["count"]}）</option>'
        for entry in groups
    )
    rows = "".join(_factor_row_html(factor) for factor in factors)
    return (
        f'<p class="muted">共 {summary["total"]} 个键：学到 {summary["by_status"]["learned"]} · '
        f'保持锚 {summary["by_status"]["anchor"]} · 可疑 {summary["by_status"]["suspicious"]}；'
        f'变动大 {summary["by_reason"]["big_change"]} · 低覆盖 {summary["by_reason"]["low_coverage"]} · '
        f'方向相反 {summary["by_reason"]["direction_flip"]}。默认排序：变动大 → 低覆盖 → 可疑 → 学到 → 保持锚。</p>'
        '<div class="controls">'
        '<label>搜索 <input id="factor-search" type="search" placeholder="键 / 分组 / 来源里的词"></label>'
        f'<label>分组 <select id="factor-group"><option value="">全部分组</option>{group_options}</select></label>'
        '<label>状态 <select id="factor-status">'
        '<option value="">全部状态</option>'
        '<option value="suspicious">可疑</option>'
        '<option value="learned">学到</option>'
        '<option value="anchor">保持锚</option>'
        "</select></label>"
        '<label>排序 <select id="factor-sort">'
        '<option value="review">默认（review 排序）</option>'
        '<option value="absdelta">|Δ| 从大到小</option>'
        '<option value="samples">覆盖从多到少</option>'
        '<option value="key">键（字典序）</option>'
        "</select></label>"
        f'<span id="factor-count" class="muted">显示 {len(factors)} / {len(factors)}</span>'
        "</div>"
        '<div class="table-wrap"><table id="factor-table">'
        "<thead><tr>"
        "<th>键</th><th>分组</th><th>单位</th><th>锚（分）</th><th>拟合（分）</th>"
        "<th>锚 ÷ T</th><th>拟合 ÷ T</th><th>Δ（分）</th><th>Δ ÷ T</th>"
        "<th>覆盖（样本 / 对局）</th><th>状态</th>"
        f"</tr></thead><tbody>{rows}</tbody></table></div>"
    )


def _render_skills(report: Mapping[str, Any]) -> str:
    summary = report["skill_summary"]
    rows = []
    for entry in report["skills"]:
        category = entry.get("category")
        category_label = _SKILL_CATEGORY_LABELS.get(str(category), str(category))
        fitted = _num(entry["fitted"], 4) if entry["fitted"] is not None else "—"
        status = _status_badge(entry["status"])
        rows.append(
            f'<tr data-skill="{_h(entry["skill"])}" data-status="{_h(entry["status"])}" '
            f'data-samples="{int(entry["samples"])}">'
            f'<td><code>{_h(entry["skill"])}</code></td>'
            f"<td>{_h(category_label)}</td>"
            f"<td>{_num(entry['anchor'], 4)}</td>"
            f"<td>{fitted}</td>"
            f"<td>{_num(entry['delta'], 4, sign=True)}</td>"
            f"<td>{int(entry['samples'])} / {int(entry['games'])}</td>"
            f"<td>{int(entry['key_count'])}（A 键 {int(entry['a_key_count'])}）</td>"
            f"<td>{status}</td></tr>"
        )
    return (
        f'<p class="muted">共 {summary["total"]} 条技能：学到 {summary["by_status"]["learned"]} · '
        f'仍在锚上 {summary["by_status"]["still_on_anchor"]} · 可疑 {summary["by_status"]["suspicious"]}；'
        f'有覆盖 {summary["with_coverage"]}。拟合 = 该技能 A 键拟合值的样本加权均值。</p>'
        '<div class="controls"><label>搜索 <input id="skill-search" type="search" placeholder="技能 id"></label>'
        '<label>状态 <select id="skill-status"><option value="">全部</option>'
        '<option value="suspicious">可疑</option><option value="learned">学到</option>'
        '<option value="still_on_anchor">仍在锚上</option></select></label>'
        f'<span id="skill-count" class="muted">显示 {len(rows)} / {len(rows)}</span></div>'
        '<div class="table-wrap"><table id="skill-table"><thead><tr>'
        "<th>技能</th><th>类别</th><th>锚（分）</th><th>拟合（分，样本加权）</th><th>Δ（分）</th>"
        "<th>覆盖（样本 / 对局）</th><th>键数</th><th>状态</th>"
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def _render_review(report: Mapping[str, Any]) -> str:
    review = report["review"]
    gate1 = review.get("gate1") or {}
    gate2 = review.get("gate2") or {}
    overrides = review.get("anchor_overrides") or {}
    constraints = review.get("constraints") or []
    rows = []
    for key, value in sorted(overrides.items()):
        rows.append(
            f'<tr><td><code>{_h(key)}</code></td>'
            f'<td><input class="override-anchor" type="number" step="0.01" value="{_num(value.get("anchor"), 3)}"></td>'
            f'<td><input class="override-note" type="text" value="{_h(value.get("note", ""))}"></td>'
            '<td><button class="remove-override" type="button">删除</button></td></tr>'
        )
    constraint_html = []
    for index, constraint in enumerate(constraints):
        structure = {
            key: value
            for key, value in constraint.items()
            if key
            not in (
                "statement",
                "note",
                "enabled",
                "checked",
                "violations",
                "skipped",
                "checks",
                "status",
            )
        }
        status = constraint["status"]
        skipped = constraint.get("skipped") or []
        header = (
            f'<h3><code>{_h(constraint["id"])}</code> {_status_badge(status)}'
            f' <span class="muted">已查 {constraint["checked"]} 项 · 跳过 {len(skipped)} 项 · '
            f'违反 {len(constraint["violations"])} 项</span></h3>'
        )
        form = (
            f'<div class="constraint-form" data-structure="{_h(json.dumps(structure, ensure_ascii=False))}">'
            f'<label><input class="constraint-enabled" type="checkbox"'
            f'{" checked" if constraint["enabled"] else ""}> 启用</label>'
            f'<label>规则说明 <input class="constraint-statement" type="text" value="{_h(constraint["statement"])}"></label>'
            f'<label>备注 <input class="constraint-note" type="text" value="{_h(constraint["note"])}"></label>'
            "</div>"
        )
        body = ""
        if constraint["kind"] == "sign":
            sign_rows = []
            for factor in constraint["violations"]:
                sign_rows.append(
                    [
                        f"<code>{_h(factor['key'])}</code>",
                        _num(factor["anchor"]),
                        _num(factor["fitted"]),
                        _num(factor["delta"], sign=True),
                        f"{factor['samples']} / {factor['games']}",
                        '<span class="bad">与锚异号</span>',
                    ]
                )
            for entry in skipped:
                sign_rows.append(
                    [
                        f"<code>{_h(entry['key'])}</code>",
                        "—",
                        "—",
                        "—",
                        f"{entry.get('samples', '—')} / {entry.get('games', '—')}",
                        f'<span class="muted">{_h(entry["reason"])}</span>',
                    ]
                )
            body = (
                _table(["键", "锚", "拟合", "Δ", "覆盖（样本 / 对局）", "判定"], sign_rows)
                if sign_rows
                else '<p class="ok-text">未发现与锚异号的项。</p>'
            )
        else:
            pair_rows = []
            for check in constraint.get("checks", []):
                if check.get("status") == "skipped":
                    pair_rows.append(
                        [
                            f"<code>{_h(check['pair'][0])}</code>",
                            "—",
                            f"<code>{_h(check['pair'][1])}</code>",
                            "—",
                            "—",
                            "—",
                            f'<span class="muted">低覆盖不判（左 {check.get("left_samples")}/'
                            f'{check.get("left_games")} · 右 {check.get("right_samples")}/'
                            f'{check.get("right_games")}）</span>',
                        ]
                    )
                    continue
                verdict = (
                    '<span class="bad">违反：左总效 < 右总效</span>'
                    if check.get("status") == "violated"
                    else '<span class="ok-text">通过</span>'
                )
                b_key = check.get("b_key") or "—"
                pair_rows.append(
                    [
                        f"<code>{_h(check['pair'][0])}</code>",
                        _num(check.get("left_total"), 4, sign=True),
                        f"<code>{_h(check['pair'][1])}</code>",
                        _num(check.get("right_total"), 4, sign=True),
                        _num(check.get("diff"), 4, sign=True),
                        f"<code>{_h(b_key)}</code> {_num(check.get('b_fitted'), 3)}"
                        f"（B 值 ×{_num(check.get('left_value'), 0)} / ×{_num(check.get('right_value'), 0)}）",
                        verdict,
                    ]
                )
            body = (
                _table(
                    [
                        "左键",
                        "左总效",
                        "右键",
                        "右总效",
                        "差（左−右）",
                        "B 项（拟合） / B 值（左 / 右）",
                        "判定",
                    ],
                    pair_rows,
                )
                if pair_rows
                else '<p class="ok-text">未发现违反项。</p>'
            )
        constraint_html.append(f'<div class="constraint" id="constraint-{index}">{header}{form}{body}</div>')
    override_options = "".join(
        f'<option value="{_h(key)}"></option>' for key in _review_candidate_keys(report)
    )
    return (
        f'<p>{_h(review.get("note", ""))}</p>'
        f'<span id="review-meta" data-note="{_h(review.get("note", ""))}"'
        f' data-gate1="{_h(json.dumps(gate1, ensure_ascii=False))}"'
        f' data-gate2="{_h(json.dumps(gate2, ensure_ascii=False))}"></span>'
        f'<p class="muted">来源：<code>{_h(review.get("source"))}</code> · sha256 <code>{_h(review.get("sha256"))}</code></p>'
        f"<h3>门 1（这次要你签）</h3>"
        f"<p>状态：{_badge(_STATUS_LABELS.get(str(gate1.get('status', 'pending')), str(gate1.get('status', 'pending'))), _status_badge_class(str(gate1.get('status', 'pending'))))}"
        f' · 范围：{_h(gate1.get("scope", ""))}</p>'
        f'<div class="review-grid">'
        f'<label>裁定 <select id="gate1-decision"><option value="">（保持）</option>'
        f'<option value="过"{" selected" if str(gate1.get("decision", "")) == "过" else ""}>过</option>'
        f'<option value="不过"{" selected" if str(gate1.get("decision", "")) == "不过" else ""}>不过</option></select></label>'
        f'<label>你的原话 <input id="gate1-user-words" type="text" value="{_h(gate1.get("user_words", ""))}"></label>'
        f'<label>日期 <input id="gate1-date" type="date" value="{_h(gate1.get("date", ""))}"></label>'
        f'<label>备注 <input id="gate1-note" type="text" value="{_h(gate1.get("note", ""))}"></label>'
        "</div>"
        f"<h3>门 2（记录，已签）</h3>"
        f"<p>{_badge(_STATUS_LABELS.get(str(gate2.get('status', 'pending')), str(gate2.get('status', 'pending'))), _status_badge_class(str(gate2.get('status', 'pending'))))}"
        f' · {_h(gate2.get("scope", ""))} · 裁定 {_h(gate2.get("decision", ""))} · 原话「{_h(gate2.get("user_words", ""))}」 · {_h(gate2.get("date", ""))}</p>'
        "<h3>约束（总效应判法；违反项标红，不静默强制）</h3>"
        + f'<p class="muted">{_h((review.get("coverage_gate") or {}).get("note", ""))}</p>'
        + "".join(constraint_html)
        + "<h3>改锚（anchor_overrides；改锚 = 新 q-eval 版本）</h3>"
        + '<p class="muted">这里的输入只在本页生成 review JSON；报告显示的拟合值不变。改锚会触发新版本（门 1 重签）。</p>'
        + '<div class="table-wrap"><table id="override-table"><thead><tr><th>键</th><th>新锚（分）</th><th>备注</th><th></th></tr></thead>'
        + f"<tbody>{''.join(rows)}</tbody></table></div>"
        + '<div class="review-grid">'
        + '<label>键 <input id="override-key" list="override-keys" type="text" placeholder="键（可从可疑项里选）"></label>'
        + '<label>新锚（分） <input id="override-anchor" type="number" step="0.01" value="0"></label>'
        + '<label>备注 <input id="override-note" type="text"></label>'
        + '<button id="add-override" type="button">添加改锚</button>'
        + "</div>"
        + f'<datalist id="override-keys">{override_options}</datalist>'
        + '<div class="controls"><button id="export-review" type="button">生成 review JSON</button>'
        + '<button id="copy-review" type="button">复制</button></div>'
        + '<textarea id="review-export" readonly rows="10"></textarea>'
        + '<p class="muted">把生成的 JSON 交回 agent → 写入 <code>tools/ai_eval/qreview.json</code>（审批 / 改锚 / 约束都从这里回到仓库）。</p>'
    )


def _review_candidate_keys(report: Mapping[str, Any]) -> list[str]:
    """改锚 datalist 的候选键：可疑项 top-N ∪ 当前 overrides（不把全部 7,945 键塞进 HTML）。"""
    seen: set[str] = set()
    picked: list[str] = []
    for reason in ("direction_flip", "low_coverage", "big_change"):
        for factor in report["suspicious"]["items"].get(reason, []):
            if factor["key"] not in seen:
                seen.add(factor["key"])
                picked.append(factor["key"])
    for key in report["review"].get("anchor_overrides", {}):
        if key not in seen:
            seen.add(key)
            picked.append(key)
    return picked[:200]


def _render_reactions(report: Mapping[str, Any]) -> str:
    reactions = report["reactions"]
    if not reactions.get("available"):
        return f"<p>{_h(reactions.get('note', ''))}</p>"
    watch = reactions.get("watch") or {}
    watch_base = str(watch.get("base") or WATCH_BASE)
    candidate_ref = reactions.get("candidate")
    baseline_ref = reactions.get("baseline")

    def watch_links(entry: Mapping[str, Any]) -> str:
        """一个考试点的两条观战链接（候选 / 基线）：按版本 ref 进 URL（票 08）。"""
        links = []
        for label, ref in (("看候选", candidate_ref), ("看基线", baseline_ref)):
            if not ref:
                continue
            url = _watch_url(
                watch_base, entry.get("seed"), entry.get("seq"), entry.get("seat"), ref
            )
            links.append(f'<a class="watch" href="{_h(url)}">{_h(label)}</a>')
        return " ".join(links)

    batch = reactions.get("batch") or {}
    exam = reactions.get("exam") or {}
    verdict = reactions.get("verdict") or {}
    comparison = (reactions.get("q_readout") or {}).get("comparison") or {}
    bootstrap = (reactions.get("q_readout") or {}).get("bootstrap") or {}
    bootstrap_note = str(bootstrap.get("note") or "") if isinstance(bootstrap, Mapping) else ""
    winrate = reactions.get("winrate") or {}
    comparison_rows = []
    for slice_name in ("overall", "landlord", "farmer"):
        entry = comparison.get(slice_name) or {}
        selected = entry.get("selected_q") or {}
        regret = entry.get("regret") or {}
        comparison_rows.append(
            [
                _h(slice_name),
                _num(selected.get("mean_candidate"), 6),
                _num(selected.get("mean_baseline"), 6),
                _num(selected.get("diff"), 6, sign=True),
                _h(selected.get("ci95")),
                _num(regret.get("diff"), 6, sign=True),
                _h(regret.get("ci95")),
                str(selected.get("deals", "—")),
            ]
        )
    win_rows = []
    for name, entry in [("overall", winrate.get("overall") or {})] + [
        (role, (winrate.get("by_role") or {}).get(role) or {}) for role in ("landlord", "farmer")
    ]:
        win_rows.append(
            [
                _h(name),
                _num(entry.get("win_rate_candidate"), 4),
                _num(entry.get("win_rate_baseline"), 4),
                _num(entry.get("diff"), 4, sign=True),
                _h(entry.get("ci95")),
                _yes_no(entry.get("non_inferior")),
                str(entry.get("deals", "—")),
            ]
        )
    parts = [
        f'<p>批次 <code>{_h(batch.get("name"))}</code>（{batch.get("deals")} 副 · seed sha '
        f'<code>{_h(batch.get("sha256"))}</code>）· 参战 <code>{_h(reactions.get("candidate"))}</code> vs '
        f'<code>{_h(reactions.get("baseline"))}</code> · 考卷 {exam.get("points")} 点 / errors {exam.get("errors")}'
        f' · 参照 commit <code>{_h((reactions.get("reference") or {}).get("commit"))}</code></p>'
        f'<p>sealed verdict：{_yes_no(verdict.get("all_passed"))}（所选 Q {_yes_no(verdict.get("q_selected"))} · '
        f'悔值 {_yes_no(verdict.get("q_regret"))} · 胜率护栏 {_yes_no(verdict.get("winrate_guardrail"))} · '
        f'errors=0 {_yes_no(verdict.get("errors_zero"))}）</p>'
        f"<h3>Q 双读数（sealed，配对按副）</h3>"
        + _table(
            ["切片", "候选均值", "基线均值", "所选 Q 差", "95% CI", "悔值差", "95% CI", "副数"],
            comparison_rows,
        )
        + "<h3>胜率护栏（换座配对，δ 写死）</h3>"
        + _table(["切片", "候选胜率", "基线胜率", "差", "95% CI", "非劣", "副数"], win_rows)
        + f'<p class="muted">{_h(bootstrap_note)}</p>'
        + f'<p class="muted">{_h((reactions.get("watch") or {}).get("note", ""))}</p>'
    ]
    labels = _REACTION_GROUP_LABELS
    for group_name in sorted((reactions.get("groups") or {})):
        entries = reactions["groups"][group_name]
        if not entries:
            continue
        category = group_name.split("::", 1)[0]
        version = group_name.split("::", 1)[1] if "::" in group_name else ""
        title = f"{labels.get(category, category)} · {version}"
        rows = []
        for entry in entries:
            candidate = entry.get("candidate") or {}
            baseline = entry.get("baseline") or {}
            watch = f"{entry.get('seed')}:{entry.get('seq')}:{entry.get('seat')}"
            rows.append(
                [
                    str(entry.get("rank", "—")),
                    f'<span class="watch">{_h(watch)}</span> {watch_links(entry)}',
                    _h(entry.get("role", "")),
                    _h(entry.get("kind", "")),
                    f"<code>{_h(_format_action(candidate.get('action')))}</code>",
                    _num(candidate.get("q"), 4),
                    f"<code>{_h(_format_action(baseline.get('action')))}</code>",
                    _num(baseline.get("q"), 4),
                    _num(entry.get("best_q"), 4),
                    _num(candidate.get("regret"), 4),
                    _num(baseline.get("regret"), 4),
                    _num(entry.get("q_diff"), 4, sign=True),
                    "是" if entry.get("differs") else "否",
                ]
            )
        parts.append(
            f"<h3>{_h(title)} <span class='muted'>（{len(entries)} 条）</span></h3>"
            + _table(
                [
                    "#",
                    "入口键 seed:seq:seat",
                    "角色",
                    "询问类型",
                    "候选动作",
                    "候选 Q",
                    "基线动作",
                    "基线 Q",
                    "最优 Q",
                    "候选悔值",
                    "基线悔值",
                    "Q 差",
                    "与 baseline 不同",
                ],
                rows,
            )
        )
    return "".join(parts)


def _render_sources(report: Mapping[str, Any]) -> str:
    meta = report["meta"]
    sources = meta["sources"]
    rows = []
    for name, entry in sorted(sources.items()):
        if isinstance(entry, Mapping):
            rows.append(
                [
                    _h(name),
                    f"<code>{_h(entry.get('path', '—'))}</code>",
                    f"<code>{_h(entry.get('sha256', '—'))}</code>",
                ]
            )
    notes = "".join(f"<li>{_h(note)}</li>" for note in report["notes"])
    return (
        _table(["输入", "路径", "sha256"], rows)
        + f"<h3>注</h3><ul>{notes}</ul>"
        + f'<p class="muted">权重行摘要（可复算）：<code>{_h(meta["weights"]["rows_sha256"])}</code></p>'
        + f'<p class="muted">审批证据：<code>{_h(json.dumps(meta["evidence"], ensure_ascii=False, sort_keys=True))}</code></p>'
    )


_CSS = """
:root { color-scheme: light; --fg:#1d2329; --muted:#6b7683; --bg:#fbfcfd; --line:#dfe5ea;
  --ok:#1a7f4b; --warn:#b26a00; --bad:#c0392b; --accent:#2456a6; }
* { box-sizing: border-box; }
body { margin:0; padding:0 0 48px; background:var(--bg); color:var(--fg);
  font:14px/1.55 -apple-system, "Segoe UI", "Noto Sans SC", "Microsoft YaHei", sans-serif; }
header { padding:22px 28px 10px; border-bottom:1px solid var(--line); background:#fff; }
h1 { margin:0 0 6px; font-size:24px; }
h2 { margin:34px 0 10px; font-size:19px; border-left:4px solid var(--accent); padding-left:8px; }
h3 { margin:20px 0 8px; font-size:15px; }
main { padding:0 28px; max-width:1600px; margin:0 auto; }
nav a { color:var(--accent); margin-right:12px; text-decoration:none; }
nav a:hover { text-decoration:underline; }
.badge { display:inline-block; padding:1px 8px; border-radius:10px; font-size:12px;
  border:1px solid transparent; white-space:nowrap; }
.badge.ok { color:var(--ok); border-color:#a7d9bd; background:#eefaf3; }
.badge.warn { color:var(--warn); border-color:#f0cf9a; background:#fff7e8; }
.badge.bad { color:var(--bad); border-color:#efb2aa; background:#fdf0ee; }
.badge.muted { color:var(--muted); border-color:#d6dde3; background:#f4f6f8; }
.muted { color:var(--muted); }
.reason { color:var(--warn); font-size:12px; margin-left:4px; }
.bad { color:var(--bad); }
.ok-text { color:var(--ok); }
code, .key { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size:12px; }
.key { word-break: break-all; }
table { border-collapse: collapse; width:100%; margin:6px 0 14px; background:#fff; }
th, td { border:1px solid var(--line); padding:4px 7px; vertical-align:top; text-align:left; }
th { background:#f2f5f8; position:sticky; top:0; z-index:1; font-weight:600; }
table.kv th:first-child { width:120px; white-space:nowrap; }
.table-wrap { max-height: 78vh; overflow:auto; border:1px solid var(--line); }
.table-wrap table { margin:0; }
.controls { display:flex; flex-wrap:wrap; gap:10px; align-items:center; margin:10px 0; }
.controls label, .review-grid label, .constraint-form label { display:flex; gap:6px; align-items:center; }
input[type=search], input[type=text], input[type=number], input[type=date], select, textarea {
  font:inherit; padding:4px 6px; border:1px solid #c6ced6; border-radius:4px; background:#fff; }
textarea { width:100%; font-family: ui-monospace, monospace; font-size:12px; }
button { font:inherit; padding:4px 10px; border:1px solid #b9c4ce; border-radius:4px;
  background:#fff; cursor:pointer; }
button:hover { background:#f0f5fa; }
.review-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(240px,1fr)); gap:8px 16px; margin:10px 0; }
.constraint { border:1px solid var(--line); border-radius:6px; padding:10px 12px; margin:10px 0; background:#fff; }
.constraint-form { display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:6px 16px; margin-bottom:8px; }
.formula { font-size:15px; }
.watch { font-family: ui-monospace, monospace; font-size:11px; white-space:nowrap; }
.verdict-line { font-size:15px; }
"""

_JS = r"""
(function () {
  function rowsOf(table) {
    return Array.prototype.slice.call(table.tBodies[0].rows);
  }
  function filterFactors() {
    var table = document.getElementById('factor-table');
    if (!table) return;
    var q = (document.getElementById('factor-search').value || '').trim().toLowerCase();
    var group = document.getElementById('factor-group').value;
    var status = document.getElementById('factor-status').value;
    var rows = rowsOf(table), shown = 0;
    rows.forEach(function (row) {
      var hay = (row.dataset.key + ' ' + row.textContent).toLowerCase();
      var ok = (!q || hay.indexOf(q) !== -1)
        && (!group || row.dataset.group === group)
        && (!status || row.dataset.status === status);
      row.style.display = ok ? '' : 'none';
      if (ok) shown += 1;
    });
    document.getElementById('factor-count').textContent =
      '显示 ' + shown + ' / ' + rows.length;
  }
  function sortFactors() {
    var table = document.getElementById('factor-table');
    if (!table) return;
    var how = document.getElementById('factor-sort').value;
    var tbody = table.tBodies[0];
    var rows = rowsOf(table);
    if (how === 'review') return; // 默认顺序 = 服务器生成的 review 排序
    rows.sort(function (a, b) {
      if (how === 'absdelta') {
        return parseFloat(b.dataset.absdelta) - parseFloat(a.dataset.absdelta);
      }
      if (how === 'samples') {
        return parseInt(b.dataset.samples, 10) - parseInt(a.dataset.samples, 10);
      }
      return a.dataset.key < b.dataset.key ? -1 : (a.dataset.key > b.dataset.key ? 1 : 0);
    });
    var frag = document.createDocumentFragment();
    rows.forEach(function (row) { frag.appendChild(row); });
    tbody.appendChild(frag);
  }
  function filterSkills() {
    var table = document.getElementById('skill-table');
    if (!table) return;
    var q = (document.getElementById('skill-search').value || '').trim().toLowerCase();
    var status = document.getElementById('skill-status').value;
    var rows = rowsOf(table), shown = 0;
    rows.forEach(function (row) {
      var ok = (!q || row.dataset.skill.toLowerCase().indexOf(q) !== -1)
        && (!status || row.dataset.status === status);
      row.style.display = ok ? '' : 'none';
      if (ok) shown += 1;
    });
    document.getElementById('skill-count').textContent =
      '显示 ' + shown + ' / ' + rows.length;
  }
  function wire() {
    var fs = document.getElementById('factor-search');
    if (fs) {
      fs.addEventListener('input', filterFactors);
      document.getElementById('factor-group').addEventListener('change', filterFactors);
      document.getElementById('factor-status').addEventListener('change', filterFactors);
      document.getElementById('factor-sort').addEventListener('change', sortFactors);
    }
    var ss = document.getElementById('skill-search');
    if (ss) {
      ss.addEventListener('input', filterSkills);
      document.getElementById('skill-status').addEventListener('change', filterSkills);
    }
    var overrideBody = document.querySelector('#override-table tbody');
    if (overrideBody) {
      overrideBody.addEventListener('click', function (event) {
        if (event.target && event.target.classList.contains('remove-override')) {
          event.target.closest('tr').remove();
        }
      });
      var add = document.getElementById('add-override');
      if (add) add.addEventListener('click', function () {
        var key = document.getElementById('override-key').value.trim();
        if (!key) return;
        var anchor = document.getElementById('override-anchor').value;
        var note = document.getElementById('override-note').value;
        var row = document.createElement('tr');
        var cells = [key, anchor, note];
        cells.forEach(function (text) {
          var td = document.createElement('td');
          var input = document.createElement('input');
          if (text === key) { var code = document.createElement('code'); code.textContent = text; td.appendChild(code); }
          else {
            input.type = text === anchor ? 'number' : 'text';
            input.step = '0.01';
            input.value = text;
            input.className = text === anchor ? 'override-anchor' : 'override-note';
            td.appendChild(input);
          }
          row.appendChild(td);
        });
        var last = document.createElement('td');
        var btn = document.createElement('button');
        btn.type = 'button'; btn.className = 'remove-override'; btn.textContent = '删除';
        last.appendChild(btn); row.appendChild(last);
        overrideBody.appendChild(row);
      });
    }
    var exportBtn = document.getElementById('export-review');
    if (exportBtn) exportBtn.addEventListener('click', function () {
      var overrides = {};
      rowsOf(document.getElementById('override-table')).forEach(function (row) {
        var key = (row.querySelector('code') || {}).textContent || '';
        if (!key.trim()) return;
        var anchor = parseFloat(row.querySelector('.override-anchor').value);
        var note = row.querySelector('.override-note').value;
        if (!isFinite(anchor)) return;
        overrides[key.trim()] = {anchor: anchor, note: note};
      });
      var constraints = [];
      Array.prototype.forEach.call(document.querySelectorAll('.constraint'), function (box) {
        var form = box.querySelector('.constraint-form');
        var structure = JSON.parse(form.dataset.structure || '{}');
        structure.statement = form.querySelector('.constraint-statement').value;
        structure.note = form.querySelector('.constraint-note').value;
        structure.enabled = form.querySelector('.constraint-enabled').checked;
        constraints.push(structure);
      });
      var decision = document.getElementById('gate1-decision').value;
      var version = document.querySelector('h1').dataset.version || '';
      var meta = document.getElementById('review-meta');
      var existingGate1 = meta ? JSON.parse(meta.dataset.gate1 || '{}') : {};
      var gate1 = Object.assign({}, existingGate1, {
        status: decision === '过' ? 'passed' : (decision === '不过' ? 'rejected' : (existingGate1.status || 'pending')),
        scope: version + ' 冻结前审报告（权重 / 锚 / 校准 / 金标 / canary）',
        approver: decision ? '用户' : (existingGate1.approver || ''),
        date: document.getElementById('gate1-date').value,
        decision: decision,
        user_words: document.getElementById('gate1-user-words').value,
        note: document.getElementById('gate1-note').value
      });
      var payload = {
        schema: 'sgs.qeval.review.v1',
        version: version,
        note: meta ? meta.dataset.note : '',
        anchor_overrides: overrides,
        constraints: constraints,
        gate1: gate1,
        gate2: meta ? JSON.parse(meta.dataset.gate2 || '{}') : {}
      };
      document.getElementById('review-export').value =
        JSON.stringify(payload, null, 2);
    });
    var copyBtn = document.getElementById('copy-review');
    if (copyBtn) copyBtn.addEventListener('click', function () {
      var area = document.getElementById('review-export');
      area.select();
      try { document.execCommand('copy'); } catch (err) { /* 选区已选中，手动复制 */ }
      copyBtn.textContent = '已选中（复制）';
    });
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', wire);
  } else {
    wire();
  }
})();
"""


def render_qreport_html(report: Mapping[str, Any]) -> str:
    """把版本报告渲染成**单文件** HTML（内联 CSS / JS、无外链、只读）。"""
    meta = report["meta"]
    gate1 = (report["review"] or {}).get("gate1") or {}
    gate1_status = str(gate1.get("status") or "pending")
    nav = [
        ("#overview", "元数据"),
        ("#readme", "怎么读分"),
        ("#quality", "质量读数"),
        ("#judge", "要你判断的几条"),
        ("#factors", "因素总表"),
        ("#skills", "技能表"),
        ("#review", "review / 审批"),
        ("#reactions", "考试反应"),
        ("#sources", "来源 / 复算"),
    ]
    nav_html = "".join(f'<a href="{href}">{label}</a>' for href, label in nav)
    sections = [
        ("overview", "元数据", _render_overview(report)),
        ("readme", "怎么读分", _render_readme(report)),
        ("quality", "质量读数（校准 / 金标 / canary）", _render_quality(report)),
        ("judge", "要你判断的几条", _render_judgement(report)),
        ("factors", "因素总表（每个出现的键）", _render_factors(report)),
        ("skills", "技能表", _render_skills(report)),
        ("review", "review 字段 / 审批", _render_review(report)),
        ("reactions", "考试反应（sealed）", _render_reactions(report)),
        ("sources", "来源 / 复算", _render_sources(report)),
    ]
    body = "".join(
        f'<section id="{section_id}"><h2>{_h(title)}</h2>{content}</section>'
        for section_id, title, content in sections
    )
    status = report["status"]
    return (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{_h(report['version'])} · Q 尺子报告</title>\n"
        f"<style>{_CSS}</style>\n</head>\n<body>\n"
        f'<header data-version="{_h(report["version"])}">\n'
        f"<h1 data-version=\"{_h(report['version'])}\">{_h(report['version'])} · Q 尺子报告</h1>\n"
        f'<p>{_badge(f"报告状态 {status}", _status_badge_class(status) if status in ("signed", "rejected", "draft") else "warn")}'
        f' · 门 1 {_badge(_STATUS_LABELS.get(gate1_status, gate1_status), _status_badge_class(gate1_status))}'
        f' · 权重 sha <code>{_h(meta["weights"]["sha256"][:16])}…</code>'
        f' · 清单 sha <code>{_h(meta["manifest"]["sha256"][:16])}…</code>'
        f' · 参照 commit <code>{_h(meta["reference_commit"][:12])}</code></p>\n'
        f"<nav>{nav_html}</nav>\n</header>\n<main>\n{body}\n</main>\n"
        f"<script>{_JS}</script>\n</body>\n</html>\n"
    )


# ---------------------------------------------------------------------------
# 入口：写盘
# ---------------------------------------------------------------------------


def run_qreport(
    *,
    report_path: Path | None = None,
    html_path: Path | None = None,
    calibration_report: Path | None = None,
    gold_report: Path | None = None,
    canary_report: Path | None = None,
    sealed_report: Path | None = None,
    manifest_path: Path | None = None,
    review_path: Path | None = None,
    weights_module: Path | None = None,
    train_samples: Path | None = None,
    watch_base: str | None = None,
) -> dict[str, Any]:
    """构建并写出 JSON + HTML（默认 ``runs/ai-q-eval/q-eval-v1.{report.json,html}``）。"""
    root = repository_root()
    report = build_qreport(
        calibration_report=calibration_report,
        gold_report=gold_report,
        canary_report=canary_report,
        sealed_report=sealed_report,
        manifest_path=manifest_path,
        review_path=review_path,
        weights_module=weights_module,
        train_samples=train_samples,
        repo_root=root,
        watch_base=watch_base,
    )
    json_file = _resolve(root, report_path or DEFAULT_REPORT)
    html_file = _resolve(root, html_path or DEFAULT_HTML)
    json_file.parent.mkdir(parents=True, exist_ok=True)
    html_file.parent.mkdir(parents=True, exist_ok=True)
    json_file.write_text(
        json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
        newline="",
    )
    html_file.write_text(render_qreport_html(report), encoding="utf-8", newline="")
    return report

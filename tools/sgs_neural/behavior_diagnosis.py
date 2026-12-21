"""ai-neural-pilot 票 07：训练行为只读诊断。

只读固定 val 特征缓存与已存权重，回答“训练在相同牌局上改了哪些选择”。不打开新对局、
不训练、不选模、不写 D 盘原始产物。重活（NumPy / 模型前向）在训练 venv 里跑；纯函数面
不 import NumPy，门禁测试只用合成小例。

口径：
- 输入固定为 ``runs/neural-bc-1-attempt-0003/cache/val``，主分析 25,409 个多候选决策；
  7,200 个单候选决策单列。
- 候选身份使用票 01/03 冻结的公开语义键（基础动作 + 2 维材料先后），按首选项索引比较。
- 首选动作按正式评测规则取合法候选的最大 logit，平分按输入候选顺序取第一个。
- 训练块只列辅助模仿更新次数、快照出场比例、裁剪比例、价值损失、梯度范数最大值；不据此
  重建历史全候选分布。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_ROOT = REPO_ROOT / "tools"
SRC_ROOT = REPO_ROOT / "src"
for _entry in (TOOLS_ROOT, SRC_ROOT):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

__all__ = [
    "BehaviorDiagnosisError",
    "CHECKPOINT_BLOCKS",
    "CHECKPOINT_GAMES",
    "NEAR_TIE_THRESHOLDS",
    "POSITIONS",
    "PROBABILITY_CHANGE_EPS",
    "TOP_CHANGE_CATEGORIES",
    "action_change_category",
    "build_behavior_diagnosis",
    "dev_transitions",
    "distribution_difference",
    "distribution_stats",
    "main",
    "render_summary_markdown",
]

DIAGNOSIS_SCHEMA_VERSION = 1
EXPECTED_DECISIONS = 32_609
EXPECTED_MULTI_CANDIDATE = 25_409
EXPECTED_SINGLE_CANDIDATE = 7_200
EXPECTED_CANDIDATES = 126_807
EXPECTED_GAMES = 1_000

CHECKPOINT_GAMES = (4, 8, 12, 16, 20, 24)
CHECKPOINT_BLOCKS = {4: 3, 8: 7, 12: 11, 16: 15, 20: 19, 24: 23}
CHECKPOINT_RANGES = {
    4: (0, 3),
    8: (4, 7),
    12: (8, 11),
    16: (12, 15),
    20: (16, 19),
    24: (20, 23),
}
POSITIONS = ("landlord", "first_farmer", "second_farmer")
TOP_CHANGE_CATEGORIES = ("play_to_end", "end_to_play", "target_only", "other_move")
NEAR_TIE_THRESHOLDS = (1e-6, 1e-4, 1e-3)
PROBABILITY_CHANGE_EPS = 1e-6
MATERIAL_TOP_CHANGE_THRESHOLD = 0.01
CATEGORY_LABELS = {
    "play_to_end": "出牌改结束",
    "end_to_play": "结束改出牌",
    "target_only": "仅换目标",
    "other_move": "其他换招",
}
_MODEL_KIND = {
    "bc": "reference_imitation",
    "bc_plus": "extra_imitation_control",
}


class BehaviorDiagnosisError(RuntimeError):
    """输入绑定 / 参数 / 诊断前置条件不成立（fail-closed）。"""


# ---------------------------------------------------------------------------
# 文件 / 原子写
# ---------------------------------------------------------------------------


def sha256_file(path: str | os.PathLike[str]) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: str | os.PathLike[str]) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise BehaviorDiagnosisError(f"读不到 / 解析不了 JSON：{path}：{error}") from error


def _atomic_write_json(path: str | os.PathLike[str], payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=f".{target.name}.tmp-", dir=str(target.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _require_numpy() -> Any:
    try:
        import numpy as np
    except ImportError as error:  # pragma: no cover - 训练 venv 才有 NumPy
        raise BehaviorDiagnosisError(
            "本工具的前向诊断需要训练 venv 的 NumPy；门禁 .venv 只跑纯函数测试"
        ) from error
    return np


# ---------------------------------------------------------------------------
# 冻结语义键 / 变化分类（纯函数，门禁用）
# ---------------------------------------------------------------------------


def _action_payload(key: str, label: str) -> dict[str, Any]:
    try:
        payload = json.loads(key)
    except (TypeError, ValueError) as error:
        raise BehaviorDiagnosisError(f"{label} 不是合法候选语义键：{key!r}") from error
    if not isinstance(payload, dict):
        raise BehaviorDiagnosisError(f"{label} 必须是候选语义键对象")
    action = payload.get("action")
    if not isinstance(action, dict):
        raise BehaviorDiagnosisError(f"{label} 缺少 action 对象")
    return payload


def _action_core(payload: Mapping[str, Any]) -> dict[str, Any]:
    action = dict(payload["action"])
    action.pop("targets", None)
    return {
        "action": action,
        "material_before": payload.get("material_before"),
    }


def action_change_category(bc_key: str, other_key: str) -> str | None:
    """同一候选顺序下，两首选语义键的变化类别；不变返回 None。

    语义键来自冻结的公开候选身份（基础动作 + 公开材料先后）；不读取原始实体牌号。
    “仅换目标”只忽略 ``targets``；材料签名、designations、cards、kind 等任一变化都算
    “其他换招”。EndPhase 与任意非 EndPhase 之间单列为出牌↔结束。
    """
    if bc_key == other_key:
        return None
    bc = _action_payload(bc_key, "bc")
    other = _action_payload(other_key, "other")
    bc_kind = bc["action"].get("kind")
    other_kind = other["action"].get("kind")
    if bc_kind == "EndPhase" and other_kind != "EndPhase":
        return "end_to_play"
    if bc_kind != "EndPhase" and other_kind == "EndPhase":
        return "play_to_end"
    if bc_kind != "EndPhase" and other_kind != "EndPhase":
        if _action_core(bc) == _action_core(other):
            return "target_only"
    return "other_move"


# ---------------------------------------------------------------------------
# 小样本纯 Python 概率口径（门禁测试用；生产路径用 NumPy 等价实现）
# ---------------------------------------------------------------------------


def _legal_indices(mask: Sequence[bool], label: str) -> list[int]:
    if isinstance(mask, (str, bytes, bytearray)) or not isinstance(mask, Sequence):
        raise BehaviorDiagnosisError(f"{label} mask 必须是布尔序列")
    legal = [index for index, allowed in enumerate(mask) if allowed is True]
    if not legal or len(legal) != sum(1 for allowed in mask if allowed):
        raise BehaviorDiagnosisError(f"{label} mask 必须全为真正的 bool 且有合法候选")
    if any(type(value) is not bool for value in mask):
        raise BehaviorDiagnosisError(f"{label} mask 必须只含 bool")
    return legal


def distribution_stats(
    logits: Sequence[float], mask: Sequence[bool]
) -> dict[str, Any]:
    """单询问 softmax、首选/次选概率、熵、平分与近似平分。"""
    legal = _legal_indices(mask, "distribution_stats")
    if len(logits) != len(mask):
        raise BehaviorDiagnosisError("logits 与 mask 长度不一致")
    numbers: list[float] = []
    for index, value in enumerate(logits):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise BehaviorDiagnosisError(f"logits[{index}] 必须是数值")
        number = float(value)
        if not math.isfinite(number):
            raise BehaviorDiagnosisError(f"logits[{index}] 必须是有限数")
        numbers.append(number)
    top = max(legal, key=lambda index: (numbers[index], -index))
    best = numbers[top]
    second_index: int | None = None
    second_logit: float | None = None
    for index in legal:
        if index == top:
            continue
        if second_logit is None or numbers[index] > second_logit:
            second_index = index
            second_logit = numbers[index]
    weights = [math.exp(numbers[index] - best) for index in legal]
    total = math.fsum(weights)
    probabilities = {
        index: weight / total for index, weight in zip(legal, weights, strict=True)
    }
    entropy = -math.fsum(
        probability * math.log(probability)
        for probability in probabilities.values()
        if probability > 0.0
    )
    top_probability = probabilities[top]
    second_probability = (
        probabilities[second_index] if second_index is not None else 0.0
    )
    top_logit = best
    second_logit_value = second_logit if second_logit is not None else -math.inf
    gap = top_logit - second_logit_value if second_logit is not None else math.inf
    return {
        "top_index": top,
        "second_index": second_index,
        "top_probability": top_probability,
        "second_probability": second_probability,
        "margin": top_probability - second_probability if second_index is not None else 0.0,
        "entropy": entropy,
        "exact_tie": sum(1 for index in legal if numbers[index] == best) > 1,
        "near_tie": {
            f"{threshold:g}": bool(second_index is not None and gap <= threshold)
            for threshold in NEAR_TIE_THRESHOLDS
        },
    }


def distribution_difference(
    left_logits: Sequence[float],
    right_logits: Sequence[float],
    mask: Sequence[bool],
) -> dict[str, Any]:
    """KL(left||right) 与 TV。right 概率为 0 而 left 正概率时 KL=inf。"""
    legal = _legal_indices(mask, "distribution_difference")
    if len(left_logits) != len(mask) or len(right_logits) != len(mask):
        raise BehaviorDiagnosisError("left/right logits 与 mask 长度不一致")
    left = [float(left_logits[index]) for index in legal]
    right = [float(right_logits[index]) for index in legal]
    if any(not math.isfinite(value) for value in left + right):
        raise BehaviorDiagnosisError("KL 输入含非有限数")

    def probabilities(values: Sequence[float]) -> list[float]:
        peak = max(values)
        weights = [math.exp(value - peak) for value in values]
        total = math.fsum(weights)
        return [weight / total for weight in weights]

    p = probabilities(left)
    q = probabilities(right)
    kl = 0.0
    for p_value, q_value in zip(p, q, strict=True):
        if p_value <= 0.0:
            continue
        if q_value <= 0.0:
            kl = math.inf
            break
        kl += p_value * math.log(p_value / q_value)
    tv = 0.5 * math.fsum(abs(p_value - q_value) for p_value, q_value in zip(p, q, strict=True))
    return {"kl_left_right": kl, "tv": tv, "left_entropy": -math.fsum(
        value * math.log(value) for value in p if value > 0.0
    )}


def dev_transitions(
    first: Mapping[int, str], second: Mapping[int, str]
) -> dict[str, Any]:
    """同副 4k→24k 的胜负转移；非胜包含负 / 平。"""
    if set(first) != set(second):
        raise BehaviorDiagnosisError("4k / 24k 开发种子集合不一致，不能同副配对")
    if not first:
        raise BehaviorDiagnosisError("开发转移没有可配对副")
    allowed = {"win", "loss", "draw"}
    if any(value not in allowed for value in first.values()):
        raise BehaviorDiagnosisError("开发结果含未登记值")
    if any(value not in allowed for value in second.values()):
        raise BehaviorDiagnosisError("开发结果含未登记值")
    counts = Counter()
    for seed in sorted(first):
        before = first[seed] == "win"
        after = second[seed] == "win"
        counts[("win" if before else "nonwin") + "_to_" + ("win" if after else "nonwin")] += 1
    return {
        "deals": len(first),
        "nonwin_to_win": counts["nonwin_to_win"],
        "win_to_nonwin": counts["win_to_nonwin"],
        "win_to_win": counts["win_to_win"],
        "nonwin_to_nonwin": counts["nonwin_to_nonwin"],
        "seeds_match": True,
    }


# ---------------------------------------------------------------------------
# 绑定校验
# ---------------------------------------------------------------------------


def _position_from_snapshot(snapshot: Mapping[str, Any], learning_seat: int) -> str:
    body = snapshot.get("body")
    if not isinstance(body, Mapping):
        raise BehaviorDiagnosisError("快照缺少 body")
    view = body.get("view")
    if not isinstance(view, Mapping):
        raise BehaviorDiagnosisError("快照缺少 view")
    players = view.get("players")
    if not isinstance(players, list) or len(players) != 3:
        raise BehaviorDiagnosisError("快照必须是三人白板")
    landlords = [
        player.get("seat")
        for player in players
        if isinstance(player, Mapping) and player.get("identity") == "enemy"
    ]
    if len(landlords) != 1 or not isinstance(landlords[0], int):
        raise BehaviorDiagnosisError("快照必须恰有一个地主")
    if learning_seat not in (0, 1, 2):
        raise BehaviorDiagnosisError("learning_seat 必须是 0/1/2")
    delta = (learning_seat - landlords[0]) % 3
    return {0: "landlord", 1: "first_farmer", 2: "second_farmer"}[delta]


def _candidate_keys_for_body(body: Mapping[str, Any]) -> tuple[str, ...]:
    from .collect import canonical_candidate_key
    from .queries import candidate_identity_key

    candidates = body.get("candidates")
    signatures = body.get("candidate_material_signatures")
    if not isinstance(candidates, list) or not isinstance(signatures, list):
        raise BehaviorDiagnosisError("快照缺少候选或材料签名")
    if len(candidates) != len(signatures):
        raise BehaviorDiagnosisError("候选与材料签名数量不一致")
    keys = tuple(
        candidate_identity_key(canonical_candidate_key(candidate), signature)
        for candidate, signature in zip(candidates, signatures, strict=True)
    )
    return keys


def _validate_manifest_and_files(
    cache_dir: Path,
    bc_run: Path,
    cache_manifest: Mapping[str, Any],
) -> dict[str, Any]:
    np = _require_numpy()
    collection_dir = bc_run / "collection"
    collection_manifest_path = collection_dir / "manifest.json"
    if not collection_manifest_path.is_file():
        raise BehaviorDiagnosisError(f"采集 manifest 缺失：{collection_manifest_path}")
    collection_manifest = _read_json(collection_manifest_path)
    collection_sha = sha256_file(collection_manifest_path)
    if cache_manifest.get("kind") != "bc_feature_cache":
        raise BehaviorDiagnosisError("val cache manifest kind 不是 bc_feature_cache")
    if cache_manifest.get("split") != "val":
        raise BehaviorDiagnosisError("固定输入必须是 val 缓存")
    if cache_manifest.get("status") != "complete":
        raise BehaviorDiagnosisError("val 缓存不是完成态")
    if cache_manifest.get("rows") != EXPECTED_DECISIONS:
        raise BehaviorDiagnosisError("val 缓存决策数不符")
    if cache_manifest.get("candidates") != EXPECTED_CANDIDATES:
        raise BehaviorDiagnosisError("val 缓存候选数不符")
    source = cache_manifest.get("source")
    if not isinstance(source, Mapping):
        raise BehaviorDiagnosisError("val 缓存缺少 source")
    if source.get("collection_manifest_sha256") != collection_sha:
        raise BehaviorDiagnosisError("val 缓存绑定的采集 manifest sha 不符")
    split = collection_manifest["splits"]["val"]
    if source.get("split_seed_sha256") != split.get("seed_sha256"):
        raise BehaviorDiagnosisError("val 缓存绑定的 split seed sha 不符")
    if collection_manifest.get("feature", {}).get("encoder_sha256") != cache_manifest["feature"]["encoder_sha256"]:
        raise BehaviorDiagnosisError("采集与缓存的特征编码器 sha 不一致")
    if collection_manifest.get("feature", {}).get("schema_sha256") != cache_manifest["feature"]["schema_sha256"]:
        raise BehaviorDiagnosisError("采集与缓存的特征 schema sha 不一致")

    cache_files = cache_manifest.get("files")
    if not isinstance(cache_files, Mapping):
        raise BehaviorDiagnosisError("val 缓存 manifest 缺少 files")
    file_checks: list[dict[str, Any]] = []
    for name, entry in sorted(cache_files.items()):
        path = cache_dir / str(entry.get("path"))
        if not path.is_file():
            raise BehaviorDiagnosisError(f"val 缓存文件缺失：{path}")
        actual_bytes = path.stat().st_size
        if actual_bytes != int(entry.get("bytes", -1)):
            raise BehaviorDiagnosisError(f"val 缓存文件字节数不符：{path}")
        actual_sha = sha256_file(path)
        if actual_sha != entry.get("sha256"):
            raise BehaviorDiagnosisError(f"val 缓存文件 sha 不符：{path}")
        file_checks.append(
            {
                "name": name,
                "path": str(path),
                "bytes": actual_bytes,
                "sha256": actual_sha,
                "dtype": entry.get("dtype"),
                "shape": entry.get("shape"),
            }
        )

    source_shards = source.get("shards")
    collection_shards = split.get("shards")
    if not isinstance(source_shards, list) or not isinstance(collection_shards, list):
        raise BehaviorDiagnosisError("val 缓存 / 采集缺少分片表")
    if len(source_shards) != len(collection_shards):
        raise BehaviorDiagnosisError("val 缓存与采集的分片数不一致")
    shard_checks: list[dict[str, Any]] = []
    for index, (cache_shard, collection_shard) in enumerate(
        zip(source_shards, collection_shards, strict=True)
    ):
        if cache_shard.get("path") != collection_shard.get("path"):
            raise BehaviorDiagnosisError(f"第 {index} 个 val 分片路径不一致")
        if cache_shard.get("sha256") != collection_shard.get("sha256"):
            raise BehaviorDiagnosisError(f"第 {index} 个 val 分片 sha 不一致")
        path = collection_dir / str(collection_shard.get("path"))
        if not path.is_file():
            raise BehaviorDiagnosisError(f"val 分片缺失：{path}")
        actual_sha = sha256_file(path)
        if actual_sha != collection_shard.get("sha256"):
            raise BehaviorDiagnosisError(f"val 分片文件 sha 不符：{path}")
        shard_checks.append(
            {
                "path": str(path),
                "bytes": path.stat().st_size,
                "sha256": actual_sha,
                "decisions": collection_shard.get("decisions"),
                "games": collection_shard.get("games"),
            }
        )

    return {
        "collection_manifest": collection_manifest,
        "collection_manifest_sha256": collection_sha,
        "split": split,
        "cache_file_checks": file_checks,
        "shard_checks": shard_checks,
    }


def _load_offsets_and_arrays(
    np: Any, cache_dir: Path, cache_manifest: Mapping[str, Any]
) -> dict[str, Any]:
    files = cache_manifest["files"]
    rows = int(cache_manifest["rows"])
    candidates = int(cache_manifest["candidates"])
    offsets = np.fromfile(
        cache_dir / files["offsets"]["path"],
        dtype=np.dtype(files["offsets"]["dtype"]),
        count=rows + 1,
    )
    if offsets.shape != (rows + 1,):
        raise BehaviorDiagnosisError("val offsets 形状不符")
    if int(offsets[0]) != 0 or int(offsets[-1]) != candidates:
        raise BehaviorDiagnosisError("val offsets 端点不符")
    if bool(np.any(offsets[1:] < offsets[:-1])):
        raise BehaviorDiagnosisError("val offsets 非单调不减")
    counts = offsets[1:] - offsets[:-1]
    if bool(np.any(counts < 1)):
        raise BehaviorDiagnosisError("val 缓存存在空候选行")
    chosen = np.fromfile(
        cache_dir / files["chosen"]["path"],
        dtype=np.dtype(files["chosen"]["dtype"]),
        count=rows,
    )
    if chosen.shape != (rows,):
        raise BehaviorDiagnosisError("val chosen 形状不符")
    mask_bytes = (cache_dir / files["masks"]["path"]).read_bytes()
    masks = np.frombuffer(mask_bytes, dtype=np.uint8)
    if masks.shape != (candidates,) or not bool(np.all(masks == 1)):
        raise BehaviorDiagnosisError("val masks 必须与 candidates 等长且全为合法")
    state_shape = tuple(int(value) for value in files["states"]["shape"])
    action_shape = tuple(int(value) for value in files["actions"]["shape"])
    if state_shape != (rows, int(cache_manifest["feature"]["state_dim"])):
        raise BehaviorDiagnosisError("val states 形状与 manifest 不符")
    if action_shape != (candidates, int(cache_manifest["feature"]["action_dim"])):
        raise BehaviorDiagnosisError("val actions 形状与 manifest 不符")
    states = np.memmap(
        cache_dir / files["states"]["path"],
        dtype=np.dtype(files["states"]["dtype"]),
        mode="r",
        shape=state_shape,
    )
    actions = np.memmap(
        cache_dir / files["actions"]["path"],
        dtype=np.dtype(files["actions"]["dtype"]),
        mode="r",
        shape=action_shape,
    )
    return {
        "offsets": offsets,
        "counts": counts,
        "chosen": chosen,
        "states": states,
        "actions": actions,
    }


def _choose_precision_rows(np: Any, counts: Any, sample_size: int = 512) -> set[int]:
    multi = np.flatnonzero(counts >= 2)
    if len(multi) == 0:
        return set()
    take = min(sample_size, len(multi))
    positions = np.linspace(0, len(multi) - 1, num=take, dtype=np.int64)
    return {int(multi[int(position)]) for position in positions}


def _validate_snapshots(
    bc_run: Path,
    cache_dir: Path,
    cache_manifest: Mapping[str, Any],
    validation: Mapping[str, Any],
    arrays: Mapping[str, Any],
) -> dict[str, Any]:
    """逐行重编码固定 val 缓存，核对样本、候选顺序、掩码、教师映射与精度。"""
    np = _require_numpy()
    from .features import encode_state_features, snapshot_action_features
    from .queries import CandidatePool

    offsets = arrays["offsets"]
    counts = arrays["counts"]
    chosen = arrays["chosen"]
    cache_states = arrays["states"]
    cache_actions = arrays["actions"]
    rows = int(cache_manifest["rows"])
    precision_rows = _choose_precision_rows(np, counts)
    positions: list[int] = []
    keys_by_row: list[tuple[str, ...]] = []
    precision_probe: dict[int, dict[str, Any]] = {}
    row = 0
    game_count = 0
    total_candidates = 0
    chosen_mismatches = 0
    teacher_mismatches = 0
    mask_mismatches = 0
    feature_state_max_diff = 0.0
    feature_action_max_diff = 0.0
    float32_state_max_diff = 0.0
    float32_action_max_diff = 0.0
    state_rounded = 0
    action_rounded = 0
    candidate_key_digest = hashlib.sha256()
    position_by_row: list[str] = []
    seen_games: set[int] = set()

    for shard_index, shard in enumerate(validation["shard_checks"]):
        shard_path = Path(shard["path"])
        with shard_path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except ValueError as error:
                    raise BehaviorDiagnosisError(
                        f"{shard_path}:{line_number} 不是合法 JSON：{error}"
                    ) from error
                if record.get("kind") == "bc_game":
                    game_count += 1
                    if record.get("game_index") in seen_games:
                        raise BehaviorDiagnosisError(f"val 重复 game_index：{record.get('game_index')}")
                    seen_games.add(record.get("game_index"))
                    continue
                if record.get("kind") != "bc_decision":
                    raise BehaviorDiagnosisError(
                        f"{shard_path}:{line_number} 未知记录类型：{record.get('kind')!r}"
                    )
                if row >= rows:
                    raise BehaviorDiagnosisError("val 决策数超过 cache manifest rows")
                snapshot = record.get("snapshot")
                if not isinstance(snapshot, Mapping):
                    raise BehaviorDiagnosisError(f"val 第 {row} 行缺少 snapshot")
                body = snapshot.get("body")
                if not isinstance(body, Mapping):
                    raise BehaviorDiagnosisError(f"val 第 {row} 行 snapshot 缺少 body")
                candidate_mask = body.get("candidate_mask")
                if not isinstance(candidate_mask, list) or not all(
                    item is True for item in candidate_mask
                ):
                    raise BehaviorDiagnosisError(f"val 第 {row} 行 candidate_mask 非全真")
                candidates = body.get("candidates")
                if not isinstance(candidates, list) or not candidates:
                    raise BehaviorDiagnosisError(f"val 第 {row} 行候选为空")
                k = len(candidates)
                if k != int(counts[row]):
                    raise BehaviorDiagnosisError(
                        f"val 第 {row} 行候选数 {k} != cache {int(counts[row])}"
                    )
                if len(candidate_mask) != k:
                    mask_mismatches += 1
                    raise BehaviorDiagnosisError(f"val 第 {row} 行 candidate_mask 长度不符")
                keys = _candidate_keys_for_body(body)
                if len(set(keys)) != len(keys):
                    raise BehaviorDiagnosisError(f"val 第 {row} 行候选语义键重复")
                if tuple(sorted(keys, key=CandidatePool.sort_key)) != keys:
                    raise BehaviorDiagnosisError(f"val 第 {row} 行候选未按冻结语义键排序")
                teacher = record.get("teacher")
                if not isinstance(teacher, Mapping):
                    raise BehaviorDiagnosisError(f"val 第 {row} 行缺少 teacher")
                teacher_index = teacher.get("index")
                if not isinstance(teacher_index, int) or not 0 <= teacher_index < k:
                    raise BehaviorDiagnosisError(f"val 第 {row} 行 teacher.index 非法")
                if teacher.get("key") != keys[teacher_index]:
                    teacher_mismatches += 1
                    raise BehaviorDiagnosisError(f"val 第 {row} 行 teacher.key 与候选不一致")
                if teacher.get("mapping_ok") is not True:
                    raise BehaviorDiagnosisError(f"val 第 {row} 行 teacher.mapping_ok 非真")
                if teacher.get("action") != candidates[teacher_index]:
                    teacher_mismatches += 1
                    raise BehaviorDiagnosisError(f"val 第 {row} 行 teacher.action 与候选不一致")
                if int(chosen[row]) != teacher_index:
                    chosen_mismatches += 1
                    raise BehaviorDiagnosisError(
                        f"val 第 {row} 行 cache chosen {int(chosen[row])} != teacher {teacher_index}"
                    )
                learning_seat = record.get("learning_seat")
                if not isinstance(learning_seat, int):
                    raise BehaviorDiagnosisError(f"val 第 {row} 行 learning_seat 非法")
                expected_position = _position_from_snapshot(snapshot, learning_seat)
                if record.get("position") != expected_position:
                    raise BehaviorDiagnosisError(
                        f"val 第 {row} 行 position {record.get('position')!r} != {expected_position!r}"
                    )
                expected_role = "landlord" if expected_position == "landlord" else "farmer"
                if record.get("role") != expected_role:
                    raise BehaviorDiagnosisError(
                        f"val 第 {row} 行 role {record.get('role')!r} != {expected_role!r}"
                    )
                if snapshot.get("header", {}).get("learning_seat") not in (None, learning_seat):
                    raise BehaviorDiagnosisError(f"val 第 {row} 行 header learning_seat 不一致")
                # 重编码：缓存值与快照编码必须逐元素一致（float32 存储）。
                state64 = np.asarray(encode_state_features(snapshot), dtype=np.float64)
                action64 = np.asarray(
                    snapshot_action_features(snapshot), dtype=np.float64
                )
                if state64.shape != (int(cache_manifest["feature"]["state_dim"]),):
                    raise BehaviorDiagnosisError(f"val 第 {row} 行状态特征维数不符")
                if action64.shape != (k, int(cache_manifest["feature"]["action_dim"])):
                    raise BehaviorDiagnosisError(f"val 第 {row} 行动作特征形状不符")
                state32 = state64.astype(np.float32)
                action32 = action64.astype(np.float32)
                cached_state = np.asarray(cache_states[row], dtype=np.float32)
                cached_action = np.asarray(cache_actions[offsets[row] : offsets[row + 1]], dtype=np.float32)
                if not np.array_equal(state32, cached_state):
                    diff = float(np.max(np.abs(state32.astype(np.float64) - cached_state.astype(np.float64))))
                    raise BehaviorDiagnosisError(
                        f"val 第 {row} 行状态缓存与快照重编码不一致（max diff={diff}）"
                    )
                if not np.array_equal(action32, cached_action):
                    diff = float(np.max(np.abs(action32.astype(np.float64) - cached_action.astype(np.float64))))
                    raise BehaviorDiagnosisError(
                        f"val 第 {row} 行动作缓存与快照重编码不一致（max diff={diff}）"
                    )
                state_rounded += int(np.count_nonzero(state64 != state32.astype(np.float64)))
                action_rounded += int(np.count_nonzero(action64 != action32.astype(np.float64)))
                if state64.size:
                    float32_state_max_diff = max(
                        float32_state_max_diff,
                        float(np.max(np.abs(state64 - state32.astype(np.float64)))),
                    )
                if action64.size:
                    float32_action_max_diff = max(
                        float32_action_max_diff,
                        float(np.max(np.abs(action64 - action32.astype(np.float64)))),
                    )
                keys_by_row.append(keys)
                position_by_row.append(expected_position)
                positions.append(POSITIONS.index(expected_position))
                total_candidates += k
                for key in keys:
                    candidate_key_digest.update(key.encode("utf-8"))
                    candidate_key_digest.update(b"\n")
                candidate_key_digest.update(b"\x00")
                if row in precision_rows:
                    precision_probe[row] = {
                        "state": state64.copy(),
                        "actions": action64.copy(),
                        "k": k,
                    }
                row += 1
                if rows and row % 5_000 == 0:
                    print(f"  verified {row:,}/{rows:,} val decisions", file=sys.stderr, flush=True)
    if row != rows:
        raise BehaviorDiagnosisError(f"val 重编码决策数 {row} != {rows}")
    if total_candidates != int(cache_manifest["candidates"]):
        raise BehaviorDiagnosisError("val 重编码候选总数不符")
    if game_count != EXPECTED_GAMES:
        raise BehaviorDiagnosisError(f"val game 数 {game_count} != {EXPECTED_GAMES}")
    expected_positions = Counter(position_by_row)
    if set(expected_positions) != set(POSITIONS):
        raise BehaviorDiagnosisError(f"val 角色位置覆盖不全：{dict(expected_positions)}")
    if int(counts.sum()) != EXPECTED_CANDIDATES:
        raise BehaviorDiagnosisError("val counts 总数不符")
    hist = Counter(int(value) for value in counts.tolist())
    return {
        "keys_by_row": keys_by_row,
        "positions_code": np.asarray(positions, dtype=np.int8),
        "position_by_row": position_by_row,
        "candidate_count_histogram": {str(key): value for key, value in sorted(hist.items())},
        "games": game_count,
        "decisions": row,
        "candidates": total_candidates,
        "multi_candidate_decisions": int((counts >= 2).sum()),
        "single_candidate_decisions": int((counts == 1).sum()),
        "by_position": {
            position: {
                "decisions": int(expected_positions[position]),
                "multi_candidate": int(
                    np.count_nonzero(
                        (np.asarray(positions) == POSITIONS.index(position)) & (counts >= 2)
                    )
                ),
                "single_candidate": int(
                    np.count_nonzero(
                        (np.asarray(positions) == POSITIONS.index(position)) & (counts == 1)
                    )
                ),
            }
            for position in POSITIONS
        },
        "candidate_keys_sha256": candidate_key_digest.hexdigest(),
        "chosen_mismatches": chosen_mismatches,
        "teacher_mismatches": teacher_mismatches,
        "mask_mismatches": mask_mismatches,
        "feature_state_max_abs_diff": feature_state_max_diff,
        "feature_action_max_abs_diff": feature_action_max_diff,
        "float32_state_max_abs_diff": float32_state_max_diff,
        "float32_action_max_abs_diff": float32_action_max_diff,
        "state_rounded_values": state_rounded,
        "action_rounded_values": action_rounded,
        "precision_rows": sorted(precision_rows),
        "precision_probe": precision_probe,
        "val_cache_dir": str(cache_dir),
    }


# ---------------------------------------------------------------------------
# 模型与开发 / 训练块
# ---------------------------------------------------------------------------


def _discover_models(
    root: Path, bc_run: Path, stop_b: Mapping[str, Any]
) -> list[dict[str, Any]]:
    runs = root / "runs"
    specs: list[dict[str, Any]] = []
    selected_weights = stop_b.get("weights") if isinstance(stop_b.get("weights"), Mapping) else {}
    for key, directory, policy in (
        ("bc", bc_run / "bc" / "model", "bc"),
        ("bc_plus", bc_run / "bc-plus" / "model", "bc_plus"),
    ):
        specs.append(
            {
                "id": key,
                "line": None,
                "checkpoint_games": None,
                "kind": _MODEL_KIND[key],
                "dir": directory,
                "expected_weights_sha256": selected_weights.get(key),
                "selected": False,
                "policy_version": policy,
            }
        )
    for line in ("ppo-1", "ppo-2"):
        line_dir = runs / f"neural-{line}"
        manifest_path = line_dir / "line-manifest.json"
        manifest = _read_json(manifest_path)
        checkpoints = manifest.get("checkpoints")
        if not isinstance(checkpoints, Mapping):
            raise BehaviorDiagnosisError(f"{line} line manifest 缺少 checkpoints")
        best = manifest.get("best_checkpoint")
        for games in CHECKPOINT_GAMES:
            checkpoint = checkpoints.get(str(CHECKPOINT_BLOCKS[games]))
            if not isinstance(checkpoint, Mapping):
                raise BehaviorDiagnosisError(f"{line} 缺少 {games}k 检查点")
            directory = Path(str(checkpoint.get("dir"))) / "model"
            expected = checkpoint.get("weights_sha256") or checkpoint.get("binding", {}).get("weights_sha256")
            selected = best == games
            if selected and selected_weights.get(line) not in (None, expected):
                raise BehaviorDiagnosisError(
                    f"{line} 入选 {games}k 权重与 stop-B 不一致"
                )
            specs.append(
                {
                    "id": f"{line}-{games}k",
                    "line": line,
                    "checkpoint_games": games,
                    "kind": "ppo_checkpoint",
                    "dir": directory,
                    "expected_weights_sha256": expected,
                    "selected": selected,
                    "policy_version": checkpoint.get("policy_version"),
                    "line_manifest_sha256": sha256_file(manifest_path),
                    "line_best_checkpoint": best,
                }
            )
    expected_ids = ["bc", "bc_plus"] + [
        f"ppo-{line}-{games}k" for line in ("1", "2") for games in CHECKPOINT_GAMES
    ]
    if [spec["id"] for spec in specs] != expected_ids:
        raise BehaviorDiagnosisError("诊断模型清单顺序 / 数量不符")
    return specs


def _load_models(
    specs: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    from .model import load_model

    loaded: dict[str, Any] = {}
    out: list[dict[str, Any]] = []
    for spec in specs:
        model = load_model(spec["dir"])
        actual = model.weights_sha256()
        expected = spec.get("expected_weights_sha256")
        if not isinstance(expected, str) or len(expected) != 64:
            raise BehaviorDiagnosisError(f"{spec['id']} 缺少冻结权重 sha")
        if actual != expected:
            raise BehaviorDiagnosisError(
                f"{spec['id']} 模型权重 sha 与冻结绑定不符：{actual} != {expected}"
            )
        manifest_path = Path(str(spec["dir"])) / "manifest.json"
        model_manifest = _read_json(manifest_path)
        loaded[str(spec["id"])] = model
        out.append(
            {
                **dict(spec),
                "dir": str(spec["dir"]),
                "weights_sha256": actual,
                "model_manifest_sha256": sha256_file(manifest_path),
                "feature_encoder_sha256": model_manifest.get("feature_encoder_sha"),
                "feature_schema_sha256": model_manifest.get("feature_schema_sha"),
                "architecture": model_manifest.get("architecture"),
                "model_code_commit": model_manifest.get("code_commit"),
            }
        )
    return loaded, out


def _read_game_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise BehaviorDiagnosisError(f"开发逐局文件缺失：{path}")
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                payload = json.loads(line)
            except ValueError as error:
                raise BehaviorDiagnosisError(f"{path}:{line_number} JSON 非法") from error
            if not isinstance(payload, dict):
                raise BehaviorDiagnosisError(f"{path}:{line_number} 不是对象")
            if payload.get("outcome") not in {"win", "loss", "draw"}:
                raise BehaviorDiagnosisError(f"{path}:{line_number} outcome 非法")
            records.append(payload)
    return records


def _dev_rows(path: Path) -> dict[int, dict[str, Any]]:
    rows: dict[int, dict[str, Any]] = {}
    for index, payload in enumerate(_read_game_rows(path), start=1):
        seed = payload.get("seed")
        if not isinstance(seed, int) or seed in rows:
            raise BehaviorDiagnosisError(f"{path}:{index} seed 非法或重复")
        rows[seed] = payload
    if len(rows) != 512:
        raise BehaviorDiagnosisError(f"开发文件 {path} 不是 512 个唯一 seed")
    return rows


def _dev_analysis(
    root: Path,
    line_manifests: Mapping[str, Mapping[str, Any]],
    stop_b: Mapping[str, Any],
) -> dict[str, Any]:
    from . import stats as stats_module

    runs = root / "runs"
    baseline_dir = runs / "neural-dev-baseline"
    baseline_records = _read_game_rows(baseline_dir / "games.jsonl")
    arms_rows: dict[str, dict[int, dict[str, Any]]] = {"bc": {}, "bc_plus": {}}
    for payload in baseline_records:
        arm = payload.get("arm")
        if arm not in arms_rows:
            raise BehaviorDiagnosisError(f"dev baseline 出现未知臂：{arm!r}")
        seed = payload.get("seed")
        if not isinstance(seed, int):
            raise BehaviorDiagnosisError("dev baseline seed 非法")
        if seed in arms_rows[arm]:
            raise BehaviorDiagnosisError(f"dev baseline {arm} 重复 seed")
        arms_rows[arm][seed] = payload
    for arm, rows in arms_rows.items():
        if len(rows) != 512:
            raise BehaviorDiagnosisError(f"dev baseline {arm} 不是 512 副")
        if any(int(row.get("focus_seat", -1)) not in (0, 1, 2) for row in rows.values()):
            raise BehaviorDiagnosisError(f"dev baseline {arm} focus_seat 非法")
    if set(arms_rows["bc"]) != set(arms_rows["bc_plus"]):
        raise BehaviorDiagnosisError("dev baseline 两臂 seed 集合不一致")
    seed_order = sorted(arms_rows["bc"])
    baseline_report_path = baseline_dir / "report.json"
    baseline_report = _read_json(baseline_report_path)
    baseline_summary = baseline_report.get("summary", {})
    if not isinstance(baseline_summary, Mapping) or baseline_summary.get("arms") != [
        "bc",
        "bc_plus",
    ]:
        raise BehaviorDiagnosisError("dev baseline 报告的 arms 不符")
    stop_b_weights = stop_b.get("weights", {}) if isinstance(stop_b.get("weights"), Mapping) else {}
    for arm in ("bc", "bc_plus"):
        weights = {row.get("weights_sha256") for row in arms_rows[arm].values()}
        if len(weights) != 1:
            raise BehaviorDiagnosisError(f"dev baseline {arm} 权重字段不唯一")
        if stop_b_weights.get(arm) not in (None, next(iter(weights))):
            raise BehaviorDiagnosisError(f"dev baseline {arm} 权重与 stop-B 不符")
    dev_arms: dict[str, list[float]] = {
        "bc": [
            1.0 if arms_rows["bc"][seed]["outcome"] == "win" else 0.0
            for seed in seed_order
        ],
        "bc_plus": [
            1.0 if arms_rows["bc_plus"][seed]["outcome"] == "win" else 0.0
            for seed in seed_order
        ],
    }
    maps: dict[str, dict[int, str]] = {
        "bc": {seed: str(arms_rows["bc"][seed]["outcome"]) for seed in seed_order},
        "bc_plus": {
            seed: str(arms_rows["bc_plus"][seed]["outcome"]) for seed in seed_order
        },
    }
    checkpoints: list[dict[str, Any]] = []
    selected_final: dict[str, Any] = {}
    for line in ("ppo-1", "ppo-2"):
        manifest = line_manifests[line]
        best = manifest.get("best_checkpoint")
        for games in CHECKPOINT_GAMES:
            run_dir = runs / f"dev-{line}-{games:05d}"
            path = run_dir / "games.jsonl"
            rows = _dev_rows(path)
            if set(rows) != set(seed_order):
                raise BehaviorDiagnosisError(f"dev {line}-{games}k seed 与基线不一致")
            arm_name = f"{line}-{games}k"
            if rows[seed_order[0]].get("arm") != arm_name:
                raise BehaviorDiagnosisError(f"dev {line}-{games}k arm 标签不符")
            weights = {row.get("weights_sha256") for row in rows.values()}
            if len(weights) != 1:
                raise BehaviorDiagnosisError(f"dev {line}-{games}k 权重字段不唯一")
            checkpoint = manifest.get("checkpoints", {}).get(
                str(CHECKPOINT_BLOCKS[games]), {}
            )
            expected_weights = checkpoint.get("weights_sha256") or checkpoint.get(
                "binding", {}
            ).get("weights_sha256")
            if expected_weights not in (None, next(iter(weights))):
                raise BehaviorDiagnosisError(f"dev {line}-{games}k 权重与 line manifest 不符")
            report_path = run_dir / "report.json"
            report = _read_json(report_path)
            report_compare = (
                report.get("summary", {})
                .get("comparisons", {})
                .get(f"{arm_name}_minus_bc")
            )
            if not isinstance(report_compare, Mapping):
                raise BehaviorDiagnosisError(f"dev {line}-{games}k 报告缺少相对 BC 比较")
            values = [
                1.0 if rows[seed]["outcome"] == "win" else 0.0 for seed in seed_order
            ]
            dev_arms[arm_name] = values
            maps[arm_name] = {seed: str(rows[seed]["outcome"]) for seed in seed_order}
            checkpoints.append(
                {
                    "line": line,
                    "checkpoint_games": games,
                    "arm": arm_name,
                    "selected": best == games,
                    "deals": len(seed_order),
                    "ppo_wins": int(sum(values)),
                    "bc_wins": int(sum(dev_arms["bc"])),
                    "mean_pp": float(report_compare["mean_pp"]),
                    "ci95_pp": [float(value) for value in report_compare["ci95_pp"]],
                    "ci_includes_zero": bool(
                        float(report_compare["ci95_pp"][0])
                        <= 0.0
                        <= float(report_compare["ci95_pp"][1])
                    ),
                    "dev_report_sha256": sha256_file(report_path),
                    "games_sha256": sha256_file(path),
                    "weights_sha256": next(iter(weights)),
                }
            )
        if best not in CHECKPOINT_GAMES:
            raise BehaviorDiagnosisError(f"{line} best_checkpoint 不在六个检查点内")
        selected_final[line] = {
            "best_checkpoint": best,
            "selected_weights_sha256": manifest.get("checkpoints", {})
            .get(str(CHECKPOINT_BLOCKS[best]), {})
            .get("weights_sha256"),
        }
    comparisons = [
        ("bc_plus", "bc"),
        *[
            (f"{line}-{games}k", "bc")
            for line in ("ppo-1", "ppo-2")
            for games in CHECKPOINT_GAMES
        ],
    ]
    bootstrap = stats_module.paired_bootstrap(dev_arms, comparisons)
    baseline_recomputed = bootstrap["comparisons"]["bc_plus_minus_bc"]
    for checkpoint in checkpoints:
        key = f"{checkpoint['arm']}_minus_bc"
        recomputed = bootstrap["comparisons"][key]
        if abs(float(recomputed["mean_pp"]) - checkpoint["mean_pp"]) > 1e-9:
            raise BehaviorDiagnosisError(f"{checkpoint['arm']} 开发点估计与重算不一致")
        if [round(float(value), 9) for value in recomputed["ci95_pp"]] != [
            round(float(value), 9) for value in checkpoint["ci95_pp"]
        ]:
            raise BehaviorDiagnosisError(f"{checkpoint['arm']} 开发区间与重算不一致")
    transitions = {
        line: dev_transitions(maps[f"{line}-4k"], maps[f"{line}-24k"])
        for line in ("ppo-1", "ppo-2")
    }
    final_context: dict[str, Any] = {}
    final_block = stop_b.get("final", {})
    final_summary = (
        final_block.get("summary", {}) if isinstance(final_block, Mapping) else {}
    )
    for line in ("ppo-1", "ppo-2"):
        item = final_summary.get("comparisons", {}).get(f"{line}_minus_bc")
        if isinstance(item, Mapping):
            final_context[line] = {
                "mean_pp": float(item.get("mean_pp")),
                "ci95_pp": [float(value) for value in item.get("ci95_pp", [])],
            }
    return {
        "deals": 512,
        "checkpoints": checkpoints,
        "all_12_ci_include_zero": all(
            checkpoint["ci_includes_zero"] for checkpoint in checkpoints
        ),
        "bootstrap": {
            "seed": bootstrap["seed"],
            "resamples": bootstrap["resamples"],
            "bc_plus_minus_bc": {
                "mean_pp": float(baseline_recomputed["mean_pp"]),
                "ci95_pp": [float(value) for value in baseline_recomputed["ci95_pp"]],
            },
            "all_checkpoint_comparisons": {
                key: {
                    "mean_pp": float(item["mean_pp"]),
                    "ci95_pp": [float(value) for value in item["ci95_pp"]],
                }
                for key, item in bootstrap["comparisons"].items()
                if key.endswith("_minus_bc") and not key.startswith("bc_plus")
            },
        },
        "transitions_4k_to_24k": transitions,
        "selected_final_context": selected_final,
        "final_context_for_selected": final_context,
        "baseline_report_sha256": sha256_file(baseline_report_path),
        "note": (
            f"{_dev_interval_note(checkpoints)}；开发集用于 PPO 选模，"
            "不是独立确认集。最终结果只引用已有入选版本读数，未对未入选检查点补跑。"
        ),
    }


def _training_blocks(
    root: Path, line_manifests: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    runs = root / "runs"
    out: dict[str, Any] = {}
    for line in ("ppo-1", "ppo-2"):
        blocks: list[dict[str, Any]] = []
        line_dir = runs / f"neural-{line}"
        for block_index in range(24):
            block_dir = line_dir / "blocks" / f"block-{block_index:04d}-inv-01"
            report_path = block_dir / "block-report.json"
            report = _read_json(report_path)
            update = report.get("update")
            if not isinstance(update, Mapping):
                raise BehaviorDiagnosisError(f"{line} 块 {block_index} 缺少 update")
            groups = report.get("game_groups", {}) if isinstance(report.get("game_groups"), Mapping) else {}
            total_games = int(report.get("games", 0))
            if total_games != 1_000:
                raise BehaviorDiagnosisError(
                    f"{line} 块 {block_index} 对局数 {total_games} != 1000"
                )
            snapshot_games = int(groups.get("C", 0))
            blocks.append(
                {
                    "block_index": block_index,
                    "games": total_games,
                    "games_by_class": {str(key): int(value) for key, value in groups.items()},
                    "snapshot_games": snapshot_games,
                    "snapshot_fraction": snapshot_games / total_games if total_games else None,
                    "aux_updates": int(update.get("aux_updates", 0)),
                    "clipped_fraction_mean": float(update.get("clipped_fraction_mean", 0.0)),
                    "value_loss_mean": float(update.get("value_loss_mean", 0.0)),
                    "grad_norm_max": float(update.get("grad_norm_max", 0.0)),
                    "report_sha256": sha256_file(report_path),
                }
            )
        periods: dict[str, Any] = {}
        for games in CHECKPOINT_GAMES:
            lower, upper = CHECKPOINT_RANGES[games]
            selected = [block for block in blocks if lower <= block["block_index"] <= upper]
            if len(selected) != 4:
                raise BehaviorDiagnosisError(f"{line} {games}k 周期块数不是 4")
            total_games = sum(int(block["games"]) for block in selected)
            snapshots = sum(int(block["snapshot_games"]) for block in selected)
            periods[f"{games}k"] = {
                "block_range": [selected[0]["block_index"], selected[-1]["block_index"]],
                "games": total_games,
                "snapshot_games": snapshots,
                "snapshot_fraction": snapshots / total_games if total_games else None,
                "aux_updates": sum(int(block["aux_updates"]) for block in selected),
                "clip_fraction_mean": sum(float(block["clipped_fraction_mean"]) for block in selected) / 4.0,
                "value_loss_mean": sum(float(block["value_loss_mean"]) for block in selected) / 4.0,
                "grad_norm_max": max(float(block["grad_norm_max"]) for block in selected),
            }
        snapshots = line_manifests[line].get("snapshots")
        out[line] = {
            "blocks": blocks,
            "periods_by_checkpoint": periods,
            "snapshots": snapshots,
            "complete_24_blocks": len(blocks) == 24,
            "games_per_block": 1_000,
            "aux_stops_after_4k": all(
                block["aux_updates"] == 0 for block in blocks if block["block_index"] >= 4
            ),
            "snapshot_games_start_at_block": next(
                (block["block_index"] for block in blocks if block["snapshot_games"] > 0), None
            ),
            "note": (
                "4k 后辅助模仿停止，同时快照席出现；本表只转录训练块现成信息，"
                "不能据此分离两者影响。"
            ),
        }
    return out


# ---------------------------------------------------------------------------
# NumPy 前向与分布统计
# ---------------------------------------------------------------------------


def _batch_distributions(np: Any, logits: Any, mask: Any, counts: Any) -> dict[str, Any]:
    masked = np.where(mask, logits, -np.inf)
    max_logit = np.max(masked, axis=1)
    shifted = masked - max_logit[:, None]
    exp_terms = np.exp(shifted)
    denom = np.sum(exp_terms, axis=1)
    log_sum_exp = max_logit + np.log(denom)
    log_probs = np.where(mask, logits - log_sum_exp[:, None], -np.inf)
    probs = np.where(mask, np.exp(log_probs), 0.0)
    top = np.argmax(masked, axis=1)
    second_masked = masked.copy()
    second_masked[np.arange(logits.shape[0]), top] = -np.inf
    second = np.argmax(second_masked, axis=1)
    row_index = np.arange(logits.shape[0])
    top_probability = probs[row_index, top]
    second_probability = probs[row_index, second]
    multi = counts >= 2
    margin = np.where(multi, top_probability - second_probability, 0.0)
    positive = probs > 0
    entropy = -np.sum(
        np.where(positive, probs * np.log(np.where(positive, probs, 1.0)), 0.0),
        axis=1,
    )
    max_count = np.sum((masked == max_logit[:, None]) & mask, axis=1)
    exact_tie = max_count > 1
    top_gap = np.full(logits.shape[0], np.inf)
    if bool(np.any(multi)):
        top_gap[multi] = max_logit[multi] - np.max(second_masked[multi], axis=1)
    near_tie = {
        f"{threshold:g}": multi & (top_gap <= threshold)
        for threshold in NEAR_TIE_THRESHOLDS
    }
    return {
        "top_index": top,
        "margin": margin,
        "entropy": entropy,
        "probs": probs,
        "log_probs": log_probs,
        "exact_tie": exact_tie,
        "near_tie": near_tie,
    }


def _batch_pair_difference(
    np: Any,
    left: Mapping[str, Any],
    right: Mapping[str, Any],
    mask: Any,
) -> dict[str, Any]:
    left_probs = left["probs"]
    left_log_probs = left["log_probs"]
    right_probs = right["probs"]
    right_log_probs = right["log_probs"]
    positive = left_probs > 0
    right_positive = right_probs > 0
    undefined = np.any(positive & mask & ~right_positive, axis=1)
    with np.errstate(invalid="ignore"):
        raw_diff = left_log_probs - right_log_probs
    diff = np.where(positive & right_positive, raw_diff, 0.0)
    kl = np.sum(np.where(positive, left_probs * diff, 0.0), axis=1)
    kl = np.where(undefined, np.nan, kl)
    tv = 0.5 * np.sum(np.where(mask, np.abs(left_probs - right_probs), 0.0), axis=1)
    return {"kl": kl, "tv": tv, "kl_undefined": undefined}


def _metric_summary(values: Any) -> dict[str, Any]:
    np = _require_numpy()
    finite = values[np.isfinite(values)]
    if len(finite) == 0:
        return {"n": 0, "mean": None, "median": None, "p25": None, "p75": None}
    return {
        "n": int(len(finite)),
        "mean": float(np.mean(finite)),
        "median": float(np.median(finite)),
        "p25": float(np.quantile(finite, 0.25)),
        "p75": float(np.quantile(finite, 0.75)),
    }


def _run_inference(
    np: Any,
    arrays: Mapping[str, Any],
    models: Mapping[str, Any],
    state_dim: int,
    action_dim: int,
    batch_size: int = 512,
) -> dict[str, Any]:
    offsets = arrays["offsets"]
    counts = arrays["counts"]
    cache_states = arrays["states"]
    cache_actions = arrays["actions"]
    rows = int(len(counts))
    arrays_by_model: dict[str, dict[str, Any]] = {}
    ties: dict[str, dict[str, Any]] = {}
    for model_id in models:
        arrays_by_model[model_id] = {
            "top": np.empty(rows, dtype=np.int16),
            "margin": np.empty(rows, dtype=np.float64),
            "entropy": np.empty(rows, dtype=np.float64),
            "kl": np.empty(rows, dtype=np.float64),
            "tv": np.empty(rows, dtype=np.float64),
        }
        ties[model_id] = {
            "exact": 0,
            "near": {f"{threshold:g}": 0 for threshold in NEAR_TIE_THRESHOLDS},
        }
    for start in range(0, rows, batch_size):
        end = min(rows, start + batch_size)
        batch_rows = np.arange(start, end, dtype=np.int64)
        counts_batch = counts[batch_rows]
        max_k = int(np.max(counts_batch))
        states = np.empty((len(batch_rows), state_dim), dtype=np.float64)
        states[:] = cache_states[batch_rows]
        actions = np.zeros((len(batch_rows), max_k, action_dim), dtype=np.float64)
        mask = np.zeros((len(batch_rows), max_k), dtype=bool)
        for position, row in enumerate(batch_rows.tolist()):
            begin = int(offsets[row])
            finish = int(offsets[row + 1])
            actions[position, : finish - begin] = cache_actions[begin:finish]
            mask[position, : finish - begin] = True
        raw_forward = models["bc"].forward_arrays(states, actions, mask)
        bc_distribution = _batch_distributions(np, raw_forward["logits"], mask, counts_batch)
        bc_top = bc_distribution["top_index"]
        for model_id, model in models.items():
            if model_id == "bc":
                distribution = bc_distribution
            else:
                forward = model.forward_arrays(states, actions, mask)
                logits = forward["logits"]
                if not bool(np.all(np.isfinite(logits[mask]))):
                    raise BehaviorDiagnosisError(f"{model_id} 前向 logits 存在非有限数")
                distribution = _batch_distributions(np, logits, mask, counts_batch)
            target = arrays_by_model[model_id]
            target["top"][batch_rows] = distribution["top_index"]
            target["margin"][batch_rows] = distribution["margin"]
            target["entropy"][batch_rows] = distribution["entropy"]
            if model_id == "bc":
                target["kl"][batch_rows] = 0.0
                target["tv"][batch_rows] = 0.0
            else:
                difference = _batch_pair_difference(
                    np, distribution, bc_distribution, mask
                )
                target["kl"][batch_rows] = difference["kl"]
                target["tv"][batch_rows] = difference["tv"]
            ties[model_id]["exact"] += int(
                np.count_nonzero(distribution["exact_tie"] & (counts_batch >= 2))
            )
            for label, values in distribution["near_tie"].items():
                ties[model_id]["near"][label] += int(np.count_nonzero(values))
        if rows and end % 5_000 < batch_size:
            print(f"  inferred {end:,}/{rows:,} rows × {len(models)} models", file=sys.stderr, flush=True)
    return {"metrics": arrays_by_model, "ties": ties, "bc_top": bc_top}


def _top_comparison(
    np: Any,
    keys_by_row: Sequence[Sequence[str]],
    positions_code: Any,
    multi_mask: Any,
    left_top: Any,
    right_top: Any,
    left_label: str,
    right_label: str,
) -> dict[str, Any]:
    denominators = {}
    for position_index, position in enumerate(POSITIONS):
        denominators[position] = int(
            np.count_nonzero(multi_mask & (positions_code == position_index))
        )
    category_template = {category: 0 for category in TOP_CHANGE_CATEGORIES}
    by_position = {
        position: {
            "denominator": denominators[position],
            "changed": 0,
            "unchanged": denominators[position],
            "categories": dict(category_template),
        }
        for position in POSITIONS
    }
    changed = 0
    categories = dict(category_template)
    for row in np.flatnonzero(multi_mask):
        left = int(left_top[int(row)])
        right = int(right_top[int(row)])
        if left == right:
            continue
        position = POSITIONS[int(positions_code[int(row)])]
        category = action_change_category(
            keys_by_row[int(row)][right], keys_by_row[int(row)][left]
        )
        if category is None:  # pragma: no cover - 唯一键与索引等价，出现即输入坏
            raise BehaviorDiagnosisError("首选索引不同但语义键相同")
        changed += 1
        categories[category] += 1
        by_position[position]["changed"] += 1
        by_position[position]["unchanged"] -= 1
        by_position[position]["categories"][category] += 1
    denominator = int(np.count_nonzero(multi_mask))
    return {
        "left": left_label,
        "right": right_label,
        "denominator": denominator,
        "changed": changed,
        "unchanged": denominator - changed,
        "categories": categories,
        "by_position": by_position,
    }


def _distribution_report(
    np: Any,
    metrics_by_model: Mapping[str, Mapping[str, Any]],
    ties: Mapping[str, Mapping[str, Any]],
    multi_mask: Any,
) -> dict[str, Any]:
    bc_top = metrics_by_model["bc"]["top"]
    report: dict[str, Any] = {}
    for model_id, metrics in metrics_by_model.items():
        top = metrics["top"]
        multi = multi_mask
        top_changed = multi & (top != bc_top)
        top_unchanged = multi & (top == bc_top)
        probability_changed = multi & (metrics["tv"] > PROBABILITY_CHANGE_EPS)
        top_unchanged_probability_changed = top_unchanged & probability_changed
        report[model_id] = {
            "overall": {
                "n": int(np.count_nonzero(multi)),
                "margin": _metric_summary(metrics["margin"][multi]),
                "entropy": _metric_summary(metrics["entropy"][multi]),
                "kl_model_minus_bc": _metric_summary(metrics["kl"][multi]),
                "tv": _metric_summary(metrics["tv"][multi]),
            },
            "top_changed": {
                "n": int(np.count_nonzero(top_changed)),
                "margin": _metric_summary(metrics["margin"][top_changed]),
                "entropy": _metric_summary(metrics["entropy"][top_changed]),
                "kl_model_minus_bc": _metric_summary(metrics["kl"][top_changed]),
                "tv": _metric_summary(metrics["tv"][top_changed]),
            },
            "top_unchanged": {
                "n": int(np.count_nonzero(top_unchanged)),
                "margin": _metric_summary(metrics["margin"][top_unchanged]),
                "entropy": _metric_summary(metrics["entropy"][top_unchanged]),
                "kl_model_minus_bc": _metric_summary(metrics["kl"][top_unchanged]),
                "tv": _metric_summary(metrics["tv"][top_unchanged]),
                "probability_changed": {
                    "threshold_tv": PROBABILITY_CHANGE_EPS,
                    "n": int(np.count_nonzero(top_unchanged_probability_changed)),
                    "fraction": (
                        float(np.count_nonzero(top_unchanged_probability_changed))
                        / float(np.count_nonzero(top_unchanged))
                        if int(np.count_nonzero(top_unchanged))
                        else 0.0
                    ),
                },
            },
            "probability_changed_any": {
                "threshold_tv": PROBABILITY_CHANGE_EPS,
                "n": int(np.count_nonzero(probability_changed)),
            },
            "ties": {
                "exact": int(ties[model_id]["exact"]),
                "near_logit_gap": {
                    label: int(value)
                    for label, value in ties[model_id]["near"].items()
                },
                "near_tie_thresholds": list(NEAR_TIE_THRESHOLDS),
            },
        }
    return report


# ---------------------------------------------------------------------------
# 报告 / 摘要
# ---------------------------------------------------------------------------


def _is_ppo_model_id(model_id: str) -> bool:
    return model_id.startswith(("ppo-1-", "ppo-2-"))


def _development_point_for_line(
    checkpoints: Sequence[Mapping[str, Any]], line: str, games: int = 24
) -> float | None:
    for checkpoint in checkpoints:
        if checkpoint.get("line") == line and checkpoint.get("checkpoint_games") == games:
            value = checkpoint.get("mean_pp")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return float(value)
    return None


def _development_checkpoint_for_line(
    checkpoints: Sequence[Mapping[str, Any]], line: str, games: int = 24
) -> Mapping[str, Any] | None:
    for checkpoint in checkpoints:
        if checkpoint.get("line") == line and checkpoint.get("checkpoint_games") == games:
            return checkpoint
    return None


def _checkpoint_ci_includes_zero(checkpoint: Mapping[str, Any]) -> bool:
    ci = checkpoint.get("ci95_pp")
    if isinstance(ci, Sequence) and len(ci) == 2:
        low, high = float(ci[0]), float(ci[1])
        return low <= 0.0 <= high
    value = checkpoint.get("ci_includes_zero")
    if isinstance(value, bool):
        return value
    raise BehaviorDiagnosisError("开发检查点缺 ci95_pp / ci_includes_zero")


def _checkpoint_ci_text(checkpoint: Mapping[str, Any]) -> str:
    ci = checkpoint.get("ci95_pp")
    if not isinstance(ci, Sequence) or len(ci) != 2:
        return "区间缺失"
    return f"[{float(ci[0]):+.3f}, {float(ci[1]):+.3f}]"


def _line_24k_direction_text(
    checkpoints: Sequence[Mapping[str, Any]],
) -> str | None:
    """只有 24k 点估计方向相反才返回方向文案；括号内区间读自对应 CI。"""
    tail = {
        line: _development_point_for_line(checkpoints, line)
        for line in ("ppo-1", "ppo-2")
    }
    if (
        tail["ppo-1"] is None
        or tail["ppo-2"] is None
        or not (
            (tail["ppo-1"] < 0.0 < tail["ppo-2"])
            or (tail["ppo-2"] < 0.0 < tail["ppo-1"])
        )
    ):
        return None
    items = {
        line: _development_checkpoint_for_line(checkpoints, line)
        for line in ("ppo-1", "ppo-2")
    }
    both_zero = all(
        isinstance(item, Mapping) and _checkpoint_ci_includes_zero(item)
        for item in items.values()
    )
    if both_zero:
        return "两条线 24k 开发点估计方向相反（24k 区间均含零）"
    detail = "，".join(
        f"{line} {_checkpoint_ci_text(item) if isinstance(item, Mapping) else '区间缺失'}"
        for line, item in items.items()
    )
    return f"两条线 24k 开发点估计方向相反（24k 区间：{detail}）"


def _dev_interval_note(checkpoints: Sequence[Mapping[str, Any]]) -> str:
    count = len(checkpoints)
    if count == 0:
        return "开发集检查点区间缺失"
    zero_count = sum(
        1 for checkpoint in checkpoints if _checkpoint_ci_includes_zero(checkpoint)
    )
    if zero_count == count:
        return f"{count} 个开发检查点相对 BC 的 95% 区间全部包含 0"
    return (
        f"{count} 个开发检查点相对 BC 的 95% 区间中 "
        f"{zero_count} 个包含 0、{count - zero_count} 个不包含 0"
    )


def _conclusion(report: Mapping[str, Any]) -> dict[str, Any]:
    checkpoints = list(report["dev"]["checkpoints"])
    models = report["top_action_changes"]["by_model"]
    # P1-2：BC+ 是控制臂，不是 PPO 训练漂移；只看 ppo-1-* / ppo-2-*。
    ppo_fractions = [
        float(item["vs_bc"]["changed"]) / float(item["vs_bc"]["denominator"])
        for model_id, item in models.items()
        if _is_ppo_model_id(model_id)
        and float(item["vs_bc"]["denominator"]) > 0.0
    ]
    max_change = max(ppo_fractions, default=0.0)
    material_changes = max_change >= MATERIAL_TOP_CHANGE_THRESHOLD
    dev_interval_zero_count = sum(
        1 for checkpoint in checkpoints if _checkpoint_ci_includes_zero(checkpoint)
    )
    dev_ci_all_zero = bool(checkpoints) and dev_interval_zero_count == len(checkpoints)
    if not checkpoints:
        dev_ci_all_zero = False
    final_context = report.get("dev", {}).get("final_context_for_selected")
    final_ci_all_zero: bool | None = None
    if isinstance(final_context, Mapping) and final_context:
        final_ci_all_zero = all(
            isinstance(item, Mapping)
            and isinstance(item.get("ci95_pp"), Sequence)
            and len(item["ci95_pp"]) == 2
            and float(item["ci95_pp"][0]) <= 0.0 <= float(item["ci95_pp"][1])
            for item in final_context.values()
        )
    direction = _line_24k_direction_text(checkpoints)
    line_evidence_opposite = direction is not None
    # P1-1：开发集参与过选模，任何开发区间都不能单独证明稳定收益。
    # 只有“PPO 实际漂移 + 开发集没有非零信号”才写成 no stable return；
    # 一旦开发集出现非零区间，只能写“开发信号未经确认”。
    if not material_changes:
        status = "few_top_changes"
    elif dev_ci_all_zero:
        status = "changed_but_no_stable_return"
    else:
        status = "changed_with_unconfirmed_dev_signal"
    if status == "few_top_changes":
        headline = "首选动作变化很少，优先检查概率移动与训练抽样 / 实战首选是否脱节。"
    elif status == "changed_but_no_stable_return":
        headline = (
            "首选动作确有实质变化，但没有稳定收益；机制暂不能定位，"
            "不把相关性写成因果。"
        )
    else:
        headline = (
            "PPO 首选确有变化，开发集出现非零信号；开发集参与选模，"
            "不能当稳定收益，需独立确认。"
        )
    dev_text = (
        f"{len(checkpoints)} 个检查点相对 BC 的区间均含零"
        if dev_ci_all_zero
        else (
            f"{len(checkpoints)} 个检查点中 {len(checkpoints) - dev_interval_zero_count} 个"
            "相对 BC 的区间不含零；开发集参与选模，不能当确认"
        )
    )
    direction_text = f"{direction}；" if direction else ""
    mechanism_text = (
        f"{direction_text}{dev_text}；4k 后辅助模仿停止与快照席出现同期，"
        "机制暂不能定位，不能把变化归因于快照或辅助模仿停止。"
    )
    if not material_changes and not line_evidence_opposite:
        mechanism_text = (
            "首选动作变化很少；本票只报告固定验证集行为变化，"
            "不据此作单一机制结论。"
        )
    if material_changes and dev_ci_all_zero:
        triggered_by = "many_top_changes_without_stable_return"
    elif material_changes:
        triggered_by = "many_top_changes_with_dev_signal_unconfirmed"
    else:
        triggered_by = "not_triggered"
    return {
        "status": status,
        "mechanism": "not_located" if material_changes else "not_assigned",
        "headline": headline,
        "mechanism_text": mechanism_text,
        "material_top_change": bool(material_changes),
        "material_top_change_threshold_fraction": MATERIAL_TOP_CHANGE_THRESHOLD,
        "no_stable_dev_gain": bool(dev_ci_all_zero),
        "dev_interval_count": len(checkpoints),
        "dev_interval_zero_count": dev_interval_zero_count,
        "final_selected_ci_all_include_zero": final_ci_all_zero,
        "line_evidence_opposite": bool(line_evidence_opposite),
        "line_24k_direction_text": direction,
        "max_top_change_fraction": max_change,
        "no_new_training_this_window": True,
        "next_variable_suggestion": {
            "status": "proposed_not_authorized",
            "name": "historical_snapshot_mixing",
            "description": (
                "若下一轮只改一个变量，建议单独检验历史快照混入：对照保留原混合；"
                "实验只关快照、余下两席全程 v16；同起点、同训练种子、对等预算；"
                "辅助模仿仍在 4k 停止，其他训练规则不变。先核旧记录基线可比性；"
                "新训练与新确认集另行预注册和授权，保留原定 2 个百分点目标。"
            ),
            "triggered_by": triggered_by,
        },
    }


def build_behavior_diagnosis(
    root: str | os.PathLike[str],
    *,
    repo_root: str | os.PathLike[str] | None = None,
    batch_size: int = 512,
) -> dict[str, Any]:
    base = Path(root)
    repo = Path(repo_root) if repo_root is not None else REPO_ROOT
    runs = base / "runs"
    bc_run = runs / "neural-bc-1-attempt-0003"
    cache_dir = bc_run / "cache" / "val"
    cache_manifest_path = cache_dir / "manifest.json"
    cache_manifest = _read_json(cache_manifest_path)
    stop_b = _read_json(runs / "ticket05-stop-b" / "stop-b.json")
    line_manifests = {
        line: _read_json(runs / f"neural-{line}" / "line-manifest.json")
        for line in ("ppo-1", "ppo-2")
    }
    validation = _validate_manifest_and_files(cache_dir, bc_run, cache_manifest)
    arrays = _load_offsets_and_arrays(_require_numpy(), cache_dir, cache_manifest)
    counts = arrays["counts"]
    multi_mask = counts >= 2
    single_mask = counts == 1
    if int(multi_mask.sum()) != EXPECTED_MULTI_CANDIDATE:
        raise BehaviorDiagnosisError("val 多候选决策数不是已冻结的 25,409")
    if int(single_mask.sum()) != EXPECTED_SINGLE_CANDIDATE:
        raise BehaviorDiagnosisError("val 单候选决策数不是已冻结的 7,200")
    metadata = _validate_snapshots(bc_run, cache_dir, cache_manifest, validation, arrays)
    if metadata["multi_candidate_decisions"] != EXPECTED_MULTI_CANDIDATE:
        raise BehaviorDiagnosisError("重编码后的多候选决策数不符")
    if metadata["single_candidate_decisions"] != EXPECTED_SINGLE_CANDIDATE:
        raise BehaviorDiagnosisError("重编码后的单候选决策数不符")
    specs = _discover_models(base, bc_run, stop_b)
    models, model_records = _load_models(specs)
    for model_record in model_records:
        if model_record["feature_encoder_sha256"] != cache_manifest["feature"]["encoder_sha256"]:
            raise BehaviorDiagnosisError(
                f"{model_record['id']} 模型特征编码器与 val 缓存不一致"
            )
        if model_record["feature_schema_sha256"] != cache_manifest["feature"]["schema_sha256"]:
            raise BehaviorDiagnosisError(
                f"{model_record['id']} 模型特征 schema 与 val 缓存不一致"
            )
    inference = _run_inference(
        _require_numpy(),
        arrays,
        models,
        int(cache_manifest["feature"]["state_dim"]),
        int(cache_manifest["feature"]["action_dim"]),
        batch_size=batch_size,
    )
    metrics_by_model = inference["metrics"]
    top_arrays = {model_id: values["top"] for model_id, values in metrics_by_model.items()}
    multi_mask = counts >= 2
    top_action_changes = {
        "denominator": int(multi_mask.sum()),
        "comparison_basis": (
            "同一缓存行内首选候选索引；候选用冻结公开语义键识别，键唯一且顺序绑定，"
            "因此索引相等等价于语义键相等。"
        ),
        "category_labels": CATEGORY_LABELS,
        "category_definitions": {
            "play_to_end": "BC / 对照首选为非 EndPhase，模型首选为 EndPhase",
            "end_to_play": "BC / 对照首选为 EndPhase，模型首选为非 EndPhase",
            "target_only": "两侧均非 EndPhase；忽略 targets 后动作与材料签名相同",
            "other_move": "其余首选变化（包括换牌、换构造子、换 designation、换材料签名）",
        },
        "by_model": {},
    }
    line_4k = {"ppo-1": "ppo-1-4k", "ppo-2": "ppo-2-4k"}
    for model_record in model_records:
        model_id = model_record["id"]
        vs_bc = _top_comparison(
            _require_numpy(),
            metadata["keys_by_row"],
            metadata["positions_code"],
            multi_mask,
            top_arrays[model_id],
            top_arrays["bc"],
            model_id,
            "bc",
        )
        vs_line = None
        line = model_record.get("line")
        if line in line_4k:
            vs_line = _top_comparison(
                _require_numpy(),
                metadata["keys_by_row"],
                metadata["positions_code"],
                multi_mask,
                top_arrays[model_id],
                top_arrays[line_4k[line]],
                model_id,
                line_4k[line],
            )
        top_action_changes["by_model"][model_id] = {
            "vs_bc": vs_bc,
            "vs_line_4k": vs_line,
        }
    distributions = _distribution_report(
        _require_numpy(), metrics_by_model, inference["ties"], multi_mask
    )
    # 精度敏感性：固定 512 个等距多候选，使用 live 重编码 double 输入重跑正式单询问路径。
    np = _require_numpy()
    precision_rows = metadata["precision_rows"]
    precision_diffs = {model_id: 0 for model_id in models}
    precision_checked = 0
    for row in precision_rows:
        probe = metadata["precision_probe"].get(row)
        if probe is None:
            continue
        k = int(probe["k"])
        mask_list = [True] * k
        for model_id, model in models.items():
            logits, _value = model.score(probe["state"], probe["actions"], mask_list)
            top_double = int(np.argmax(np.asarray(logits, dtype=np.float64)))
            if top_double != int(inference["metrics"][model_id]["top"][row]):
                precision_diffs[model_id] += 1
        precision_checked += 1
    final_context = _dev_analysis(base, line_manifests, stop_b)
    training_blocks = _training_blocks(base, line_manifests)
    report: dict[str, Any] = {
        "kind": "neural_training_behavior_diagnosis",
        "schema_version": DIAGNOSIS_SCHEMA_VERSION,
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "scope": {
            "read_only": True,
            "new_games": 0,
            "new_training": False,
            "model_selection": False,
            "unselected_final_evaluation": False,
            "complex_general_expansion": False,
            "question": "实战训练在相同固定牌局上改了哪些选择？",
        },
        "inputs": {
            "research_root": str(base),
            "repo_root": str(repo),
            "bc_run": str(bc_run),
            "val_cache": str(cache_dir),
            "cache_manifest_sha256": sha256_file(cache_manifest_path),
            "collection_manifest_sha256": validation["collection_manifest_sha256"],
            "stop_b_sha256": sha256_file(runs / "ticket05-stop-b" / "stop-b.json"),
            "feature_encoder_sha256": cache_manifest["feature"]["encoder_sha256"],
            "feature_schema_sha256": cache_manifest["feature"]["schema_sha256"],
            "cache_manifest_source": cache_manifest.get("source"),
        },
        "binding": {
            "valid": True,
            "errors": [],
            "candidate_order": "sorted_by_frozen_public_identity",
            "candidate_keys_sha256": metadata["candidate_keys_sha256"],
            "candidate_count_histogram": metadata["candidate_count_histogram"],
            "cache_file_checks": validation["cache_file_checks"],
            "shard_checks": validation["shard_checks"],
            "teacher_mapping_ok": True,
            "chosen_matches_teacher": metadata["chosen_mismatches"] == 0,
            "mask_all_legal": metadata["mask_mismatches"] == 0,
            "rows_reencoded": metadata["decisions"],
            "candidates_reencoded": metadata["candidates"],
            "games": metadata["games"],
            "feature_cache_vs_reencoded_state_max_abs_diff": metadata[
                "feature_state_max_abs_diff"
            ],
            "feature_cache_vs_reencoded_action_max_abs_diff": metadata[
                "feature_action_max_abs_diff"
            ],
            "float32_vs_double_state_max_abs_diff": metadata[
                "float32_state_max_abs_diff"
            ],
            "float32_vs_double_action_max_abs_diff": metadata[
                "float32_action_max_abs_diff"
            ],
            "state_rounded_values": metadata["state_rounded_values"],
            "action_rounded_values": metadata["action_rounded_values"],
            "note": "逐行重编码 val 32,609 个决策 / 126,807 个候选；缓存、候选顺序、遮罩、教师映射与模型编码器绑定全部通过。",
        },
        "precision": {
            "cache_state_dtype": "float32",
            "cache_action_dtype": "float32",
            "model_parameter_dtype": "float64",
            "forward_dtype": "float64",
            "formal_live_input": "float64（从实时快照编码）",
            "main_analysis_input": "float32 cache（按交接稿固定输入）",
            "live_reencoded_sensitivity": {
                "rows_checked": precision_checked,
                "row_selection": "512 evenly spaced multi-candidate val decisions",
                "models_checked": len(models),
                "top_action_differences_by_model": precision_diffs,
                "top_action_differences_total": sum(precision_diffs.values()),
            },
            "note": (
                "缓存输入以 float32 存储，前向升到 float64；上表给出缓存 float32 与"
                "同快照 double 重编码的最大差，以及 live double 单询问重跑与主分析"
                "缓存批量前向的首选差异。"
            ),
        },
        "denominators": {
            "decisions": EXPECTED_DECISIONS,
            "multi_candidate": EXPECTED_MULTI_CANDIDATE,
            "single_candidate": EXPECTED_SINGLE_CANDIDATE,
            "by_position": {
                position: {
                    "multi_candidate": int(
                        np.count_nonzero(
                            multi_mask & (metadata["positions_code"] == index)
                        )
                    ),
                    "single_candidate": int(
                        np.count_nonzero(
                            single_mask & (metadata["positions_code"] == index)
                        )
                    ),
                }
                for index, position in enumerate(POSITIONS)
            },
            "single_candidate_note": (
                "单候选 7,200 个不进入首选差异分母、首选/次选概率差和熵；"
                "它们构造上无首选变化。"
            ),
        },
        "models": model_records,
        "selection_rule": (
            "合法候选内取最大带遮罩 logit；精确平分按输入候选顺序取第一个；"
            "不做采样；单候选取该候选。"
        ),
        "top_action_changes": top_action_changes,
        "distributions": distributions,
        "dev": final_context,
        "training_blocks": training_blocks,
        "stop_b_selected_weights": stop_b.get("weights"),
        "limitations": [],
        "warnings": [],
    }
    report["conclusion"] = _conclusion(report)
    report["limitations"] = _limitations(report)
    report["warnings"] = _warnings(report)
    return report


def _limitations(report: Mapping[str, Any]) -> list[str]:
    precision = report["precision"]["live_reencoded_sensitivity"]
    return [
        "固定 val 缓存来自 v16 示范，并曾用于 BC+ 选轮；它只能诊断这一组 1,000 副 / 32,609 个决策上的行为，不是独立确认集，也不覆盖 PPO 自己走出的 on-policy 局面。",
        "主分析使用缓存 float32 特征；正式评测从实时快照编码为 Python double。已重编码并报告精度差与 512 行 live-double 首选敏感性；主结论仍依附固定 cache。",
        "历史 PPO 训练块只保留所选动作的旧对数概率，不能恢复当时所有候选的概率分布；本票不重建历史分布。",
        "4k 后辅助模仿停止，同时快照席出现（可作队友或对手）；现有训练块曲线无法分离这两项影响。",
        "开发集参与过 PPO 选模；入选版本的开发与最终差额不能直接解释为选模造成的偏差。未对未入选检查点做最终批评测。",
        "价值头对同一状态的所有动作输出相同，不能用于判断某个动作更优；本票只用策略头，不用价值头做动作排序。",
        "诊断无法从已有记录判断某次换招是否使这一局获胜，不把相关性写成因果。",
        f"live-double 敏感性只查 {precision['rows_checked']} 个等距多候选，不是全量 double 重放。",
    ]


def _warnings(report: Mapping[str, Any]) -> list[str]:
    warnings = []
    conclusion = report["conclusion"]
    if conclusion["line_evidence_opposite"]:
        checkpoints = report.get("dev", {}).get("checkpoints")
        direction = (
            _line_24k_direction_text(checkpoints)
            if isinstance(checkpoints, Sequence)
            else None
        )
        if direction is None:
            direction = conclusion.get("line_24k_direction_text") or "两条线 24k 开发点估计方向相反"
        warnings.append(f"{direction}；机制暂不能定位。")
    if conclusion["status"] == "changed_with_unconfirmed_dev_signal":
        warnings.append("开发集出现非零区间，但开发集参与选模，不能当作确认；需独立确认集。")
    if report["precision"]["live_reencoded_sensitivity"]["top_action_differences_total"]:
        warnings.append("缓存 float32 与 live double 的 512 行敏感性出现首选差异；见 precision。")
    return warnings


def render_summary_markdown(report: Mapping[str, Any]) -> str:
    conclusion = report["conclusion"]
    lines: list[str] = []
    lines.append("# ai-neural-pilot 票 07：训练行为只读诊断")
    lines.append("")
    lines.append(f"- 生成时间：{report['generated_utc']}")
    lines.append(f"- 主结论：**{conclusion['headline']}**")
    lines.append(f"- 判读状态：`{conclusion['status']}`；机制：`{conclusion['mechanism']}`")
    lines.append(
        f"- 固定输入：1,000 副 val / {report['denominators']['decisions']:,} 个决策；"
        f"主分析多候选 {report['denominators']['multi_candidate']:,} 个，"
        f"单候选 {report['denominators']['single_candidate']:,} 个单列。"
    )
    lines.append("")
    lines.append(
        "> 本票只读：未追加对局 / 训练、未选模、未替换产品 AI、未加入武将；"
        "候选按冻结公开语义键识别。"
    )
    lines.append("")
    lines.append("## 1. 输入绑定与精度")
    lines.append("")
    binding = report["binding"]
    lines.append(
        f"- 逐行重编码 {binding['rows_reencoded']:,} 个决策 / "
        f"{binding['candidates_reencoded']:,} 个候选；候选顺序、遮罩、teacher 映射与缓存一致。"
    )
    lines.append(
        f"- 缓存 float32 与重编码 double 最大差：state "
        f"{binding['float32_vs_double_state_max_abs_diff']:.3g}，action "
        f"{binding['float32_vs_double_action_max_abs_diff']:.3g}。"
    )
    lines.append(
        f"- 512 个等距多候选的 live-double 单询问重跑：首选差异共 "
        f"{report['precision']['live_reencoded_sensitivity']['top_action_differences_total']} 个模型-行。"
    )
    lines.append("")
    lines.append("## 2. 首选动作变化")
    lines.append("")
    lines.append(
        "分母均为多候选决策 25,409；单候选 7,200 构造上首选不变。"
        "类别为相对 BC 的首选变化。"
    )
    lines.append("")
    lines.append(
        "| 模型 | vs BC 变招 / 分母 | 比率 | 出牌→结束 | 结束→出牌 | 仅换目标 | 其他换招 | vs 本线 4k 变招 / 分母 |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
    for model_id, comparisons in report["top_action_changes"]["by_model"].items():
        vs_bc = comparisons["vs_bc"]
        vs_4k = comparisons["vs_line_4k"]
        lines.append(
            f"| {model_id} | {vs_bc['changed']:,} / {vs_bc['denominator']:,} | "
            f"{vs_bc['changed']/vs_bc['denominator']*100:.2f}% | "
            f"{vs_bc['categories']['play_to_end']} | {vs_bc['categories']['end_to_play']} | "
            f"{vs_bc['categories']['target_only']} | {vs_bc['categories']['other_move']} | "
            + (
                f"{vs_4k['changed']:,} / {vs_4k['denominator']:,}"
                if vs_4k is not None
                else "—"
            )
            + " |"
        )
    lines.append("")
    lines.append(
        "类别：出牌→结束 / 结束→出牌按是否选定 EndPhase 分；仅换目标指忽略 targets 后"
        "动作和材料签名相同；其余（换牌、换构造子、换 designation 等）为其他换招。"
    )
    lines.append("")
    lines.append("相对本线 4k 的完整类别如下（按位置分列见 `report.json`）：")
    lines.append("")
    lines.append("| 模型 | 变招 / 分母 | 出牌→结束 | 结束→出牌 | 仅换目标 | 其他换招 |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for model_id, comparisons in report["top_action_changes"]["by_model"].items():
        item = comparisons["vs_line_4k"]
        if item is None:
            continue
        lines.append(
            f"| {model_id} | {item['changed']:,} / {item['denominator']:,} | "
            f"{item['categories']['play_to_end']} | {item['categories']['end_to_play']} | "
            f"{item['categories']['target_only']} | {item['categories']['other_move']} |"
        )
    lines.append("")
    lines.append("### 按角色位置（相对 BC）")
    lines.append("")
    for position in POSITIONS:
        lines.append(f"#### {position}")
        lines.append("")
        lines.append("| 模型 | 变招 / 分母 | 出牌→结束 | 结束→出牌 | 仅换目标 | 其他换招 |")
        lines.append("|---|---:|---:|---:|---:|---:|")
        for model_id, comparisons in report["top_action_changes"]["by_model"].items():
            item = comparisons["vs_bc"]["by_position"][position]
            lines.append(
                f"| {model_id} | {item['changed']:,} / {item['denominator']:,} | "
                f"{item['categories']['play_to_end']} | {item['categories']['end_to_play']} | "
                f"{item['categories']['target_only']} | {item['categories']['other_move']} |"
            )
        lines.append("")
    lines.append("## 3. 概率分布")
    lines.append("")
    lines.append(
        "单位为多候选决策；margin = 首选概率−次选概率，熵与 KL 单位为 nats，TV 为全变差。"
        "KL 为模型相对 BC。"
    )
    lines.append("")
    lines.append(
        "| 模型 | margin 均值 / 中位 | 熵均值 / 中位 | KL(model∥BC) 均值 / 中位 | TV 均值 / 中位 | 实际首选变 / 分母 | 首选不变但概率变化 (TV>1e-6) |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for model_id, item in report["distributions"].items():
        overall = item["overall"]
        changed = item["top_changed"]["n"]
        probability_only = item["top_unchanged"]["probability_changed"]["n"]
        top_unchanged_n = item["top_unchanged"]["n"]
        probability_fraction = (
            f"{probability_only:,} / {top_unchanged_n:,} "
            f"({item['top_unchanged']['probability_changed']['fraction']*100:.1f}%)"
            if top_unchanged_n
            else "—"
        )
        lines.append(
            f"| {model_id} | {overall['margin']['mean']:.4f} / {overall['margin']['median']:.4f} | "
            f"{overall['entropy']['mean']:.4f} / {overall['entropy']['median']:.4f} | "
            f"{overall['kl_model_minus_bc']['mean']:.4f} / {overall['kl_model_minus_bc']['median']:.4f} | "
            f"{overall['tv']['mean']:.4f} / {overall['tv']['median']:.4f} | "
            f"{changed:,} / {overall['n']:,} | {probability_fraction} |"
        )
    lines.append("")
    lines.append("### 平分 / 近似平分")
    lines.append("")
    lines.append("| 模型 | 精确平分 | logit 差 ≤1e-6 | ≤1e-4 | ≤1e-3 |")
    lines.append("|---|---:|---:|---:|---:|")
    for model_id, item in report["distributions"].items():
        ties = item["ties"]
        near = ties["near_logit_gap"]
        lines.append(
            f"| {model_id} | {ties['exact']} | {near['1e-06']} | {near['0.0001']} | {near['0.001']} |"
        )
    lines.append("")
    lines.append("## 4. 与已有 512 副开发成绩并排")
    lines.append("")
    lines.append(
        "| 线 | 检查点 | 入选 | PPO−BC (pp) | 95% 区间 | 区间含 0 |"
    )
    lines.append("|---|---:|:---:|---:|---:|:---:|")
    for item in report["dev"]["checkpoints"]:
        lines.append(
            f"| {item['line']} | {item['checkpoint_games']}k | "
            f"{'是' if item['selected'] else '否'} | {item['mean_pp']:+.3f} | "
            f"[{item['ci95_pp'][0]:+.3f}, {item['ci95_pp'][1]:+.3f}] | "
            f"{'是' if item['ci_includes_zero'] else '否'} |"
        )
    lines.append("")
    zero_count = sum(
        1
        for item in report["dev"]["checkpoints"]
        if _checkpoint_ci_includes_zero(item)
    )
    checkpoint_count = len(report["dev"]["checkpoints"])
    if zero_count == checkpoint_count:
        lines.append(
            f"两条线 {checkpoint_count} 个检查点相对 BC 的区间均包含 0；"
            "开发集用于选模，不能当作确认集。"
        )
    else:
        lines.append(
            f"两条线 {checkpoint_count} 个检查点中 {checkpoint_count - zero_count} 个"
            "相对 BC 的区间不含 0；开发集用于选模，不能当作确认集。"
        )
    lines.append("")
    lines.append("### 4k→24k 同副转移")
    lines.append("")
    lines.append("| 线 | 非胜→胜 | 胜→非胜 | 胜→胜 | 非胜→非胜 | 副数 |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for line, item in report["dev"]["transitions_4k_to_24k"].items():
        lines.append(
            f"| {line} | {item['nonwin_to_win']} | {item['win_to_nonwin']} | "
            f"{item['win_to_win']} | {item['nonwin_to_nonwin']} | {item['deals']} |"
        )
    lines.append("")
    final_context = report["dev"].get("final_context_for_selected", {})
    if final_context:
        lines.append("入选版本已有最终读数（只引用，不补跑）：")
        lines.append("")
        for line, item in final_context.items():
            lines.append(
                f"- {line}：PPO−BC {item['mean_pp']:+.3f}pp，"
                f"95% 区间 [{item['ci95_pp'][0]:+.3f}, {item['ci95_pp'][1]:+.3f}]。"
            )
        lines.append("")
    lines.append("## 5. 训练块现成信息")
    lines.append("")
    lines.append(
        "每线 24 块、每块 1,000 局齐全；4k 后辅助模仿停止与快照席出现同期，"
        "旧曲线不能直接当“只关快照”的对照。"
    )
    lines.append("")
    for line, item in report["training_blocks"].items():
        lines.append(f"### {line}")
        lines.append("")
        lines.append(
            "| 检查点 | 块 | 辅助模仿更新 | 快照出场 / 局 | 快照比例 | 裁剪比例均值 | 价值损失均值 | 梯度范数最大值 |"
        )
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
        for label, period in item["periods_by_checkpoint"].items():
            lines.append(
                f"| {label} | {period['block_range'][0]}–{period['block_range'][1]} | "
                f"{period['aux_updates']} | {period['snapshot_games']} / {period['games']} | "
                f"{period['snapshot_fraction']*100:.2f}% | "
                f"{period['clip_fraction_mean']:.6f} | {period['value_loss_mean']:.6f} | "
                f"{period['grad_norm_max']:.4f} |"
            )
        lines.append("")
        lines.append(item["note"])
        lines.append("")
    lines.append("## 6. 主结论、局限与下一步")
    lines.append("")
    lines.append(conclusion["mechanism_text"])
    if conclusion["status"] == "changed_with_unconfirmed_dev_signal":
        lines.append("")
        lines.append(
            "开发集区间有非零读数，但开发集参与过选模，不能把这个读数当成稳定收益；"
            "需要独立确认集才能判“出现稳定收益”。"
        )
    lines.append("")
    lines.append("本窗口不启动新训练、不新增对局，也不对未入选检查点补跑最终批。")
    lines.append("")
    suggestion = conclusion["next_variable_suggestion"]
    lines.append(
        f"**下一轮变量建议（至多一个，未授权、不执行）**：{suggestion['description']}"
        if suggestion["triggered_by"] != "not_triggered"
        else "**下一轮变量建议**：本轮未触发“改招很多但无稳定收益”，不提出新训练变量。"
    )
    lines.append("")
    lines.append("局限：")
    for limitation in report["limitations"]:
        lines.append(f"- {limitation}")
    lines.append("")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="ai-neural-pilot 票 07：固定 val 训练行为只读诊断"
    )
    parser.add_argument(
        "--root",
        default="/mnt/d/sgs-neural/ai-neural-pilot",
        help="研究根（含 runs / ledger / registry）",
    )
    parser.add_argument(
        "--repo-root",
        default=str(REPO_ROOT),
        help="仓库根",
    )
    parser.add_argument("--output", required=True, help="输出 report.json 路径")
    parser.add_argument("--summary-output", help="可选：输出中文摘要 markdown")
    parser.add_argument("--sha-output", help="可选：输出 report / summary 的 sha256 旁车文件")
    parser.add_argument("--batch-size", type=int, default=512, help="前向批大小")
    arguments = parser.parse_args(list(argv) if argv is not None else None)
    try:
        report = build_behavior_diagnosis(
            arguments.root,
            repo_root=arguments.repo_root,
            batch_size=arguments.batch_size,
        )
    except BehaviorDiagnosisError as error:
        print(f"行为诊断失败：{error}", file=sys.stderr)
        return 2
    report_path = Path(arguments.output).expanduser().resolve()
    _atomic_write_json(report_path, report)
    report_sha = sha256_file(report_path)
    sha_lines = [f"{report_sha}  {report_path}"]
    summary_path = None
    if arguments.summary_output:
        summary_path = Path(arguments.summary_output).expanduser().resolve()
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(render_summary_markdown(report), encoding="utf-8")
        sha_lines.append(f"{sha256_file(summary_path)}  {summary_path}")
    if arguments.sha_output:
        sha_path = Path(arguments.sha_output).expanduser().resolve()
        sha_path.parent.mkdir(parents=True, exist_ok=True)
        sha_path.write_text("\n".join(sha_lines) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "report": str(report_path),
                "report_sha256": report_sha,
                "summary": str(summary_path) if summary_path else None,
                "summary_sha256": sha256_file(summary_path) if summary_path else None,
                "conclusion": report["conclusion"]["status"],
                "headline": report["conclusion"]["headline"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI
    raise SystemExit(main())

"""Q 考卷子命令的**骨架**（ai-qeval 票 03 / spec §2.6 / §2.9；读数是票 06 的交付）。

`python -m ai_eval qexam --batch <名字> [--versions ...]` 现在只铺考试底座：

1. **命名批**：`derive_qeval_batch(batch)`（票 02 的 `QEVAL_BATCHES`，名字派生、副数写死；
   未知名字 fail-closed）；
2. **产品建局表**：对批里的每个种子跑 `doudizhu_deal(seed)`（产品发牌 / 建局，一份纯函数），
   把整份 `RuleConfig` + 两侧标签 + 地主座位压成**摘要** `exam.sha256`（同批同环境逐字节
   可复现；票 06 的固定考卷以它为底稿）；
3. **版本加载**：`--versions` 的每个 ref 走 `load_version`（冻结副本 + 版本局部权重），只记
   元数据（ref / commit / heuristic sha / weights sha / 是否冻结）——**不跑对局**。

**本票不做**（票 06 接）：考试点枚举、参照策略完整局、所选 Q / 悔值、胜率护栏、top-N 反应。
骨架的判据是「同一批 + 同一个代码树 ⇒ 同一张建局表」，不把"未测"写成通过。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .doudizhu import DECK_PROFILE, MODE, PLAYERS, PROFILE, doudizhu_deal
from .errors import AiEvalSpecError
from .seeds import NamedBatch, derive_qeval_batch
from .versions import LoadedVersion, load_version

__all__ = ["QEXAM_TIER", "SCHEMA", "exam_sheet", "run_qexam"]

SCHEMA = "sgs.ai_eval.v1"
"""结果 JSON 的 schema（与身份局三档同一字符串，见 `ai_eval.run`）。"""

QEXAM_TIER = "qexam"
"""结果 JSON 的 `tier` 值：Q 考卷（mode-aware 的斗地主 profile）。"""


def _canonical_json(payload: Any) -> str:
    """与 `sgs_batch` 同一条 canonical JSON 口径（sort_keys + 紧凑分隔符 + 非 ASCII 原样）。"""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def exam_sheet(batch: NamedBatch) -> dict[str, Any]:
    """命名批 → 斗地主建局表摘要（`exam` 对象）。

    每副牌一行 canonical JSON：`seed` / `landlord_seat` / `sides` / `rule_config`（整份产品
    `RuleConfig` 的 JSON 形态）。摘要 = 逐行 `"<line>\\n"` 的 SHA-256（与种子批摘要同一
    口径）；`landlord_seats` 是三个座位各坐了几次地主（确定性、可肉眼判非空转）。
    """
    rows: list[str] = []
    landlord_counts = [0] * PLAYERS
    for seed in batch.seeds:
        deal = doudizhu_deal(seed)
        landlord_counts[deal.landlord_seat] += 1
        rows.append(
            _canonical_json(
                {
                    "seed": seed,
                    "landlord_seat": deal.landlord_seat,
                    "sides": list(deal.sides),
                    "rule_config": deal.rule_config.model_dump(mode="json"),
                }
            )
        )
    digest = hashlib.sha256(
        "".join(f"{row}\n" for row in rows).encode("utf-8")
    ).hexdigest()
    return {
        "deals": batch.deals,
        "sha256": digest,
        "landlord_seats": landlord_counts,
    }


def _version_entry(loaded: LoadedVersion) -> dict[str, Any]:
    """`LoadedVersion` → 结果 JSON 的 `versions[]` 一条（只记元数据，不跑对局）。"""
    return {
        "ref": loaded.ref,
        "commit": loaded.commit,
        "heuristic_sha256": loaded.heuristic_sha256,
        "weights_sha256": loaded.weights_sha256,
        "weights_frozen": loaded.weights_frozen,
    }


def run_qexam(
    *,
    batch: str,
    versions: Sequence[str] = (),
    repo_root: Path | None = None,
    versions_dir: Path | None = None,
) -> dict[str, Any]:
    """跑 Q 考卷骨架（命名批 + 产品建局表摘要 + 版本元数据）。

    `versions` 可省（只出考卷底稿）；重复 ref 拒绝（与 `seal` 同一条口径）。**不跑对局**：
    本函数的结果是票 06 的输入底座，不是 Q 读数本身。
    """
    if isinstance(versions, str):
        raise AiEvalSpecError(
            f"qexam 的 versions 必须是 ref 序列（如 ('HEAD',)），得到单个字符串：{versions!r}"
        )
    refs = list(versions)
    if len(set(refs)) != len(refs):
        raise AiEvalSpecError(f"qexam 的 --versions 不能重复：{refs}")
    named = derive_qeval_batch(batch)
    entries = [
        _version_entry(
            load_version(ref, repo_root=repo_root, versions_dir=versions_dir)
        )
        for ref in refs
    ]
    return {
        "schema": SCHEMA,
        "tier": QEXAM_TIER,
        "profile": PROFILE,
        "mode": MODE.value,
        "players": PLAYERS,
        "deck_profile": DECK_PROFILE,
        "seed_batch": named.to_dict(),
        "exam": exam_sheet(named),
        "versions": entries,
        "errors": 0,
    }

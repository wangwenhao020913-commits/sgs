"""研究试点命名批登记（ai-neural-pilot 票 02 / spec §4.8）。

本模块在票 02 一次登记全部已签 ``neural-*`` 种子批，票 03/04 只使用 / 校验，不再改批名或
副数；票 08 按同一派生次序追加已签的 ``neural-final-2`` 六臂确认集。派生沿用仓库的命名批
规则：``sha256("named:<name>")`` 取前 16 字节作 LCG 初态，
同一套 LCG 常数，跳过 ``< 97``、批内间距 ``< 97`` 和已登记种子带；另外**跳过既有命名批**
（Q 尺子 / V 验证 / 教师训练）以及先前登记的 ``neural-*`` 批，保证新批两两不交。

``neural-bc-ref-1`` **不是**新种子批：它是 ``neural-bc-1`` quality split（1,000 副）上的
run。这里冻结 ``neural-bc-1`` 的 train / val / quality 切分，并提供 :func:`bc_ref_run` 校验
其成员关系、数量与 sha；票 03 的 BC / BC+ 两臂各执行 1,000 局，共 2,000 局。

票 02 先用 ``neural-short-1`` 的前 64 副做 A/B/C = 24/24/16 早测；:func:`short_early_cohort`
把该分配写死，:func:`short_remaining_seeds` 返回余下 448 副，二者不交。
"""

from __future__ import annotations

import bisect
import hashlib
from dataclasses import dataclass
from functools import lru_cache
from typing import Iterable

from ai_eval.seeds import (
    LCG_INCREMENT,
    LCG_MULTIPLIER,
    MIN_GAP,
    MIN_SEED,
    MODULUS,
    QEVAL_BATCHES,
    TEACHER_BATCHES,
    VEVAL_BATCHES,
    derive_qeval_batch,
    derive_teacher_batch,
    derive_veval_batch,
    is_registered_band_seed,
)

__all__ = [
    "BC_SPLIT_NAMES",
    "BC_SPLIT_DEALS",
    "NEURAL_BATCHES",
    "NEURAL_BATCH_ORDER",
    "NEURAL_BATCH_SHA256",
    "NEURAL_REF_RUN",
    "NEURAL_SHORT_REMAINING_DEALS",
    "SHORT_EARLY_GROUP_SIZES",
    "NeuralBatch",
    "NeuralRun",
    "bc_ref_run",
    "bc_split",
    "derive_neural_batch",
    "derive_all_neural_batches",
    "short_early_cohort",
    "short_remaining_seeds",
]

# 登记次序就是派生次序：后面的批在抽种时排除前面的批。
NEURAL_BATCH_ORDER: tuple[str, ...] = (
    "neural-short-1",
    "neural-bc-1",
    "neural-ppo-1",
    "neural-ppo-2",
    "neural-dev-1",
    "neural-final-1",
    "neural-direct-1",
    "neural-final-2",
)

NEURAL_BATCHES: dict[str, int] = {
    "neural-short-1": 512,
    "neural-bc-1": 12_000,
    "neural-ppo-1": 24_000,
    "neural-ppo-2": 24_000,
    "neural-dev-1": 512,
    "neural-final-1": 4_096,
    "neural-direct-1": 512,
    "neural-final-2": 4_096,
}
"""全部已签 ``neural-*`` 命名批（名字 → 副数）；新名字必须先改 spec 再改这里。"""

NEURAL_BATCH_SHA256: dict[str, str] = {
    "neural-short-1": "c53915f8c44c34d3d6b290c35e888599e70c74276654cbe8d74d46b5ba0953c2",
    "neural-bc-1": "8611b56b80e45fae15ace8c4f15a8415f81c2070a1219ded757a20d47f0771b1",
    "neural-ppo-1": "9baa491e02bcd0f0225559cd02c0bc4c7f69c4a470caa225c97cb6342c342896",
    "neural-ppo-2": "b70159554ffcf047401671a8248b08d0fd5562d75977a97b439d48d37aa66e27",
    "neural-dev-1": "170bf7472ccf94669c07b1fa663e743fe0246aa7c688b491e3d43fac555fbb85",
    "neural-final-1": "34e6b16759db12faff1c0a75bde32fdaf1251387074a15dcbfc4aa2a4157f888",
    "neural-direct-1": "07bb692f47d81c41e3e6e8f313fd3fa9e90e80bdf9a035de246c384a5ee8278e",
    "neural-final-2": "4c80db3dae9c743083b31e9ab2eb98b5d3dcf1243c45b1cef3c7a5618f352f4e",
}
"""票 02 / 08 冻结的每批排序种子 sha256（实现时计算，测试钉住）。"""

BC_SPLIT_NAMES: tuple[str, ...] = ("train", "val", "quality")
BC_SPLIT_DEALS: dict[str, int] = {"train": 10_000, "val": 1_000, "quality": 1_000}

SHORT_EARLY_GROUP_SIZES: tuple[tuple[str, int], ...] = (("A", 24), ("B", 24), ("C", 16))
NEURAL_SHORT_REMAINING_DEALS = NEURAL_BATCHES["neural-short-1"] - sum(
    deals for _, deals in SHORT_EARLY_GROUP_SIZES
)


class NeuralSeedError(ValueError):
    """命名批 / run 登记或成员关系错误（未知名字一律 fail-closed）。"""


@dataclass(frozen=True)
class NeuralBatch:
    """一批 ``neural-*`` 种子及其冻结摘要。"""

    name: str
    deals: int
    seeds: tuple[int, ...]
    sha256: str
    batch_order: int

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": "neural_named",
            "name": self.name,
            "deals": self.deals,
            "sha256": self.sha256,
            "batch_order": self.batch_order,
        }


@dataclass(frozen=True)
class NeuralRun:
    """复用某个 seed batch 子集的 run（不是新的种子批）。"""

    name: str
    source_batch: str
    subset: str
    seeds: tuple[int, ...]
    sha256: str
    arms: tuple[str, ...]
    executions: int

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": "neural_run",
            "name": self.name,
            "source_batch": self.source_batch,
            "subset": self.subset,
            "deals": len(self.seeds),
            "sha256": self.sha256,
            "arms": list(self.arms),
            "executions": self.executions,
            "seed_batch": False,
        }


def _seed_digest(seeds: Iterable[int]) -> str:
    text = "".join(f"{seed}\n" for seed in sorted(seeds))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@lru_cache(maxsize=1)
def _existing_named_seeds() -> frozenset[int]:
    """既有 Q/V/教师命名批的全部种子（命名批互斥的另一半）。"""
    seeds: set[int] = set()
    for name in QEVAL_BATCHES:
        seeds.update(derive_qeval_batch(name).seeds)
    for name in VEVAL_BATCHES:
        seeds.update(derive_veval_batch(name).seeds)
    for name in TEACHER_BATCHES:
        seeds.update(derive_teacher_batch(name).seeds)
    return frozenset(seeds)


def _draw_against(name: str, deals: int, excluded: frozenset[int]) -> tuple[int, ...]:
    """命名批抽种：LCG + 下界 + 批内最小间距 + 种子带 + 已占种子。"""
    state = int.from_bytes(
        hashlib.sha256(f"named:{name}".encode("utf-8")).digest()[:16], "big"
    )
    selected: list[int] = []
    while len(selected) < deals:
        state = (state * LCG_MULTIPLIER + LCG_INCREMENT) % MODULUS
        if state < MIN_SEED or state in excluded:
            continue
        if is_registered_band_seed(state):
            continue
        index = bisect.bisect_left(selected, state)
        if index and state - selected[index - 1] < MIN_GAP:
            continue
        if index < len(selected) and selected[index] - state < MIN_GAP:
            continue
        selected.insert(index, state)
    return tuple(selected)


@lru_cache(maxsize=1)
def _all_batches() -> dict[str, NeuralBatch]:
    fixed = _existing_named_seeds()
    excluded: set[int] = set(fixed)
    result: dict[str, NeuralBatch] = {}
    for order, name in enumerate(NEURAL_BATCH_ORDER):
        deals = NEURAL_BATCHES[name]
        seeds = _draw_against(name, deals, frozenset(excluded))
        result[name] = NeuralBatch(
            name=name,
            deals=deals,
            seeds=seeds,
            sha256=_seed_digest(seeds),
            batch_order=order,
        )
        excluded.update(seeds)
    # 自检：两两、与既有命名批均不交。
    for index, name in enumerate(NEURAL_BATCH_ORDER):
        for earlier in NEURAL_BATCH_ORDER[:index]:
            if set(result[name].seeds) & set(result[earlier].seeds):
                raise NeuralSeedError(f"新批种子相交：{name} / {earlier}")
        if set(result[name].seeds) & fixed:
            raise NeuralSeedError(f"新批与既有命名批相交：{name}")
    return result


def derive_all_neural_batches() -> dict[str, NeuralBatch]:
    """按登记次序派生全部 ``neural-*`` 批（返回副本，防止调用方改缓存）。"""
    return dict(_all_batches())


def derive_neural_batch(name: str) -> NeuralBatch:
    """派生一个已登记的 ``neural-*`` 种子批；未知名字 / run 名字 fail-closed。"""
    if not isinstance(name, str) or name not in NEURAL_BATCHES:
        known = "、".join(NEURAL_BATCH_ORDER)
        extra = (
            "；neural-bc-ref-1 是 neural-bc-1 quality split 上的 run，请用 bc_ref_run()"
            if name == "neural-bc-ref-1"
            else ""
        )
        raise NeuralSeedError(
            f"未知的 neural 种子批：{name!r}（已登记：{known}{extra}）"
        )
    bit = _all_batches()[name]
    return NeuralBatch(
        name=bit.name,
        deals=bit.deals,
        seeds=tuple(bit.seeds),
        sha256=bit.sha256,
        batch_order=bit.batch_order,
    )


def bc_split(seeds: Iterable[int] | None = None) -> dict[str, tuple[int, ...]]:
    """冻结 ``neural-bc-1`` 的按副切分：前 10k 训练 / 中 1k 验证 / 后 1k 质量。

    按**批次种子序**（排序后的种子清单）切；切分在发牌前按整副完成，验证 / 质量不参与
    拟合。不传 ``seeds`` 时使用登记的 ``neural-bc-1``。
    """
    ordered = tuple(
        sorted(
            derive_neural_batch("neural-bc-1").seeds
            if seeds is None
            else (int(seed) for seed in seeds)
        )
    )
    expected = sum(BC_SPLIT_DEALS.values())
    if len(ordered) != expected:
        raise NeuralSeedError(
            f"BC split 需要 {expected} 副，实得 {len(ordered)} 副"
        )
    if len(set(ordered)) != len(ordered):
        raise NeuralSeedError("BC split 的种子有重复")
    result: dict[str, tuple[int, ...]] = {}
    cursor = 0
    for name in BC_SPLIT_NAMES:
        size = BC_SPLIT_DEALS[name]
        result[name] = ordered[cursor : cursor + size]
        cursor += size
    return result


def bc_ref_run() -> NeuralRun:
    """``neural-bc-ref-1``：``neural-bc-1`` quality split 上的 BC / BC+ 两臂 run。"""
    quality = bc_split()["quality"]
    return NeuralRun(
        name="neural-bc-ref-1",
        source_batch="neural-bc-1",
        subset="quality",
        seeds=quality,
        sha256=_seed_digest(quality),
        arms=("BC", "BC+"),
        executions=2 * len(quality),
    )


NEURAL_REF_RUN: NeuralRun = bc_ref_run()
"""票 02 冻结的只读 run 视图（不是种子批）。"""


def short_early_cohort() -> dict[str, tuple[int, ...]]:
    """``neural-short-1`` 前 64 副的预登记 A/B/C = 24/24/16 早测分配。"""
    seeds = derive_neural_batch("neural-short-1").seeds[: sum(
        deals for _, deals in SHORT_EARLY_GROUP_SIZES
    )]
    result: dict[str, tuple[int, ...]] = {}
    cursor = 0
    for name, deals in SHORT_EARLY_GROUP_SIZES:
        result[name] = seeds[cursor : cursor + deals]
        cursor += deals
    return result


def short_remaining_seeds() -> tuple[int, ...]:
    """``neural-short-1`` 余下 448 副（票 04 端到端复测；不得与早测 64 副重复）。"""
    early = sum(deals for _, deals in SHORT_EARLY_GROUP_SIZES)
    return derive_neural_batch("neural-short-1").seeds[early:]


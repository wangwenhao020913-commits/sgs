"""``neural-*`` 命名批登记（ai-neural-pilot 票 02 / spec §4.8）。

闭集、派生 / sha、与新批 / 既有命名批 / 种子带的互斥、``neural-bc-ref-1`` 的 quality 子集
关系，以及 ``neural-short-1`` 早测 64 副的 A/B/C = 24/24/16 预登记。
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT / "tools", ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from ai_eval.seeds import (  # noqa: E402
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
from sgs_neural.seeds import (  # noqa: E402
    BC_SPLIT_DEALS,
    BC_SPLIT_NAMES,
    NEURAL_BATCHES,
    NEURAL_BATCH_ORDER,
    NEURAL_BATCH_SHA256,
    NEURAL_REF_RUN,
    NEURAL_SHORT_REMAINING_DEALS,
    SHORT_EARLY_GROUP_SIZES,
    NeuralSeedError,
    bc_ref_run,
    bc_split,
    derive_all_neural_batches,
    derive_neural_batch,
    short_early_cohort,
    short_remaining_seeds,
)

ALL = derive_all_neural_batches()
"""测试夹具：只算一次全部批次（纯派生，不读 np 测试产物）。"""


def _digest(seeds: tuple[int, ...]) -> str:
    text = "".join(f"{seed}\n" for seed in sorted(seeds))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_the_registered_closed_set_has_the_signed_names_counts_and_frozen_shas() -> None:
    assert NEURAL_BATCH_ORDER == (
        "neural-short-1",
        "neural-bc-1",
        "neural-ppo-1",
        "neural-ppo-2",
        "neural-dev-1",
        "neural-final-1",
        "neural-direct-1",
        "neural-final-2",
    )
    assert NEURAL_BATCHES == {
        "neural-short-1": 512,
        "neural-bc-1": 12_000,
        "neural-ppo-1": 24_000,
        "neural-ppo-2": 24_000,
        "neural-dev-1": 512,
        "neural-final-1": 4_096,
        "neural-direct-1": 512,
        "neural-final-2": 4_096,
    }
    assert set(NEURAL_BATCH_SHA256) == set(NEURAL_BATCH_ORDER) == set(ALL)
    for name, batch in ALL.items():
        assert batch.name == name
        assert batch.deals == NEURAL_BATCHES[name]
        assert len(batch.seeds) == batch.deals
        assert batch.sha256 == NEURAL_BATCH_SHA256[name]
        assert batch.sha256 == _digest(batch.seeds)
        assert derive_neural_batch(name).seeds == batch.seeds


def test_lcg_derivation_spacing_lower_bound_bands_and_no_duplicates() -> None:
    for name, batch in ALL.items():
        seeds = batch.seeds
        assert all(seed >= MIN_SEED for seed in seeds), name
        assert len(set(seeds)) == len(seeds), name
        assert list(seeds) == sorted(seeds), name
        assert all(
            right - left >= MIN_GAP for left, right in zip(seeds, seeds[1:])
        ), name
        assert not any(is_registered_band_seed(seed) for seed in seeds), name
    # 抽种规则不是另起一套：前几个种子必须按 LCG 常数 / named: 输入复算出来。
    name = "neural-short-1"
    old: set[int] = set()
    for old_name in QEVAL_BATCHES:
        old.update(derive_qeval_batch(old_name).seeds)
    for old_name in VEVAL_BATCHES:
        old.update(derive_veval_batch(old_name).seeds)
    for old_name in TEACHER_BATCHES:
        old.update(derive_teacher_batch(old_name).seeds)
    state = int.from_bytes(
        hashlib.sha256(f"named:{name}".encode("utf-8")).digest()[:16], "big"
    )
    selected: list[int] = []
    while len(selected) < ALL[name].deals:
        state = (state * LCG_MULTIPLIER + LCG_INCREMENT) % MODULUS
        if state < MIN_SEED:
            continue
        if any(abs(state - seed) < MIN_GAP for seed in selected):
            continue
        if is_registered_band_seed(state) or state in old:
            continue
        selected.append(state)
    assert ALL[name].seeds[:4] == tuple(sorted(selected)[:4])


def test_new_batches_and_all_old_named_batches_are_pairwise_disjoint() -> None:
    old: set[int] = set()
    for name in QEVAL_BATCHES:
        old.update(derive_qeval_batch(name).seeds)
    for name in VEVAL_BATCHES:
        old.update(derive_veval_batch(name).seeds)
    for name in TEACHER_BATCHES:
        old.update(derive_teacher_batch(name).seeds)
    assert old
    seen: dict[int, str] = {}
    for name in NEURAL_BATCH_ORDER:
        for seed in ALL[name].seeds:
            assert seed not in old, f"{name} 与既有命名批相交：{seed}"
            assert seed not in seen, f"{name} 与 {seen[seed]} 相交：{seed}"
            seen[seed] = name
    for index, name in enumerate(NEURAL_BATCH_ORDER):
        for other in NEURAL_BATCH_ORDER[:index]:
            assert set(ALL[name].seeds).isdisjoint(ALL[other].seeds)


def test_unknown_batch_and_run_name_fail_closed() -> None:
    with pytest.raises(NeuralSeedError):
        derive_neural_batch("neural-unknown-1")
    with pytest.raises(NeuralSeedError) as excinfo:
        derive_neural_batch("neural-bc-ref-1")
    assert "bc_ref_run" in str(excinfo.value)


def test_bc_ref_is_a_run_on_the_quality_split_not_a_new_seed_batch() -> None:
    assert "neural-bc-ref-1" not in NEURAL_BATCHES
    split = bc_split()
    assert tuple(split) == BC_SPLIT_NAMES == ("train", "val", "quality")
    assert {name: len(seeds) for name, seeds in split.items()} == BC_SPLIT_DEALS
    assert sum(BC_SPLIT_DEALS.values()) == NEURAL_BATCHES["neural-bc-1"]
    ordered = ALL["neural-bc-1"].seeds
    assert split["train"] == ordered[:10_000]
    assert split["val"] == ordered[10_000:11_000]
    assert split["quality"] == ordered[11_000:12_000]
    assert tuple(sorted(seed for seeds in split.values() for seed in seeds)) == ordered
    for left, right in (
        ("train", "val"),
        ("train", "quality"),
        ("val", "quality"),
    ):
        assert set(split[left]).isdisjoint(split[right])
    run = bc_ref_run()
    assert run.name == "neural-bc-ref-1"
    assert run.source_batch == "neural-bc-1"
    assert run.subset == "quality"
    assert run.seeds == split["quality"]
    assert run.arms == ("BC", "BC+")
    assert run.executions == 2_000
    assert run.sha256 == _digest(run.seeds)
    assert NEURAL_REF_RUN == run
    assert run.to_dict()["seed_batch"] is False
    assert run.to_dict()["deals"] == 1_000
    assert run.to_dict()["executions"] == 2_000


def test_short_early_cohort_is_24_24_16_and_remaining_is_448() -> None:
    assert tuple(SHORT_EARLY_GROUP_SIZES) == (("A", 24), ("B", 24), ("C", 16))
    cohort = short_early_cohort()
    assert {name: len(seeds) for name, seeds in cohort.items()} == {
        "A": 24,
        "B": 24,
        "C": 16,
    }
    ordered = ALL["neural-short-1"].seeds
    assert cohort["A"] == ordered[:24]
    assert cohort["B"] == ordered[24:48]
    assert cohort["C"] == ordered[48:64]
    early = ordered[:64]
    assert tuple(sorted(seed for seeds in cohort.values() for seed in seeds)) == early
    assert NEURAL_SHORT_REMAINING_DEALS == 448
    remaining = short_remaining_seeds()
    assert len(remaining) == 448
    assert tuple(remaining) == ordered[64:]
    assert set(remaining).isdisjoint(early)
    assert set(remaining) | set(early) == set(ALL["neural-short-1"].seeds)
    assert all(len(set(seeds)) == len(seeds) for seeds in cohort.values())


def test_bc_split_rejects_wrong_size_and_duplicates() -> None:
    with pytest.raises(NeuralSeedError):
        bc_split(ALL["neural-bc-1"].seeds[:-1])
    duplicated = ALL["neural-bc-1"].seeds[:-1] + (ALL["neural-bc-1"].seeds[0],)
    with pytest.raises(NeuralSeedError):
        bc_split(duplicated)

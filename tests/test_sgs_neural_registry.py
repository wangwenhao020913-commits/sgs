"""ai-neural-pilot 票 04：运行登记 / 防重 / 断点续跑校验 / 正式预算账本。

纯 Python（不 import NumPy）；全部使用合成数据与临时目录，不读 `.scratch` 产物，不跑正式批。
覆盖票 04 §3 的防重边界（换目录 / 归档 / 并发 / 重复 / 不同批隔离 / 合法续跑 / 错绑拒绝 /
评估半批），以及 spec §4.8 的 88,112 局计划、A/B/C 加权成本与逐类实际执行账本。
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT / "tools", ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from sgs_neural import registry, storage  # noqa: E402


# ---------------------------------------------------------------------------
# spec §4.8：正式计划 / 成本分组 / 预算分桶
# ---------------------------------------------------------------------------


def test_formal_plan_matches_registered_totals_and_groups() -> None:
    assert registry.TOTAL_BUDGET_SECONDS == 86_400.0
    assert registry.SHORT_TEST_GAMES == 512
    assert registry.FORMAL_GAMES == 87_600
    assert registry.TOTAL_PLANNED_GAMES == 88_112
    assert registry.COST_GROUPS == ("A", "B", "C")
    assert registry.FORMAL_GROUP_GAMES == {"A": 12_000, "B": 56_552, "C": 19_048}
    assert sum(registry.FORMAL_GROUP_GAMES.values()) == registry.FORMAL_GAMES

    plan = registry.FORMAL_PLAN
    assert plan["formal_games"] == 87_600
    assert plan["short_games"] == 512
    assert plan["total_games"] == 88_112
    assert plan["groups"] == registry.FORMAL_GROUP_GAMES
    assert plan["plan_items"] == {
        "bc_demos": 12_000,
        "ppo_train_single": 31_000,
        "ppo_train_double": 17_000,
        "dev": 7_168,
        "final": 16_384,
        "bc_quality_reference": 2_000,
        "direct": 2_048,
        "short_test": 512,
    }
    # 正式 87,600 + 短测 512，合计 88,112；BC+ 复用示范不产生第二个 12,000。
    assert sum(plan["plan_items"].values()) == 88_112
    assert plan["plan_items"]["bc_demos"] == 12_000
    assert plan["formal_games"] == sum(
        value for key, value in plan["plan_items"].items() if key != "short_test"
    )
    # B = PPO 单神经席 31,000 + 开发 7,168 + 最终 16,384 + BC/BC+ 参照 2,000。
    assert (
        plan["plan_items"]["ppo_train_single"]
        + plan["plan_items"]["dev"]
        + plan["plan_items"]["final"]
        + plan["plan_items"]["bc_quality_reference"]
    ) == registry.FORMAL_GROUP_GAMES["B"] == 56_552
    # C = PPO 双神经席 17,000 + 直接交锋 2,048（直接交锋是 C，不能漏）。
    assert (
        plan["plan_items"]["ppo_train_double"] + plan["plan_items"]["direct"]
    ) == registry.FORMAL_GROUP_GAMES["C"] == 19_048
    # 短测 512 = 票 02 早测 64（A/B/C = 24/24/16）+ 票 04 余下 448。
    assert (
        plan["short"]["early_games"]
        + plan["short"]["remaining_games"]
    ) == registry.SHORT_TEST_GAMES == 512
    assert plan["short"]["early_groups"] == {"A": 24, "B": 24, "C": 16}
    assert registry.SHORT_REMAINING_GAMES == 448
    assert registry.TICKET02_SHORT_EARLY_GAMES == 64

    # 票 03 已执行：12,000 局 BC 示范（A）+ 2,000 局 BC/BC+ 参照（B，新的执行）。
    executed = list(registry.TICKET03_EXECUTED)
    assert [(row["plan_item"], row["group"], row["games"], row["reused"]) for row in executed] == [
        ("bc_demos", "A", 12_000, False),
        ("bc_quality_reference", "B", 2_000, False),
    ]


def test_weighted_game_seconds_multiplies_each_group_and_rejects_bad_input() -> None:
    seconds = {"A": 0.001, "B": 0.002, "C": 0.003}
    report = registry.weighted_game_seconds(seconds)
    assert report["per_group_seconds"] == seconds
    assert report["formal_games"] == registry.FORMAL_GROUP_GAMES
    assert report["weighted_seconds"]["A"] == pytest.approx(12.0)
    assert report["weighted_seconds"]["B"] == pytest.approx(113.104)
    assert report["weighted_seconds"]["C"] == pytest.approx(57.144)
    assert report["formal_seconds"] == pytest.approx(182.248)

    for bad in (
        {"A": 1.0, "B": 1.0},
        {"A": 1.0, "B": 1.0, "C": 1.0, "D": 1.0},
        {"A": -0.1, "B": 1.0, "C": 1.0},
        {"A": True, "B": 1.0, "C": 1.0},
        {"A": "1", "B": 1.0, "C": 1.0},
        {"A": float("nan"), "B": 1.0, "C": 1.0},
    ):
        with pytest.raises(registry.RegistryError):
            registry.weighted_game_seconds(bad)  # type: ignore[arg-type]


def test_recompose_formal_cost_adds_buckets_and_checks_86400() -> None:
    buckets = {
        "short_test_execution": 500.0,
        "training_update_checkpoint": 14_400.0,
        "short_test_overhead": 3_240.0,
        "reserve": 3_600.0,
    }
    report = registry.recompose_formal_cost(
        {"A": 0.05, "B": 0.20, "C": 0.30}, buckets
    )
    assert report["formal_seconds"] == pytest.approx(17_624.8)
    assert report["bucket_seconds"] == pytest.approx(21_740.0)
    assert report["total_seconds"] == pytest.approx(39_364.8)
    assert report["budget_seconds"] == 86_400.0
    assert report["within_budget"] is True
    assert report["remaining_seconds"] == pytest.approx(86_400.0 - 39_364.8)
    # 额外分桶也计入总量，不能漏算。
    extra = registry.recompose_formal_cost(
        {"A": 0.05, "B": 0.20, "C": 0.30}, {**buckets, "audit": 100.0}
    )
    assert extra["total_seconds"] == pytest.approx(39_464.8)

    for missing in registry.COST_BUCKETS:
        bad = dict(buckets)
        bad.pop(missing)
        with pytest.raises(registry.RegistryError, match="分桶"):
            registry.recompose_formal_cost({"A": 0.05, "B": 0.20, "C": 0.30}, bad)
    with pytest.raises(registry.RegistryError):
        registry.recompose_formal_cost(
            {"A": 0.05, "B": 0.20, "C": 0.30}, {**buckets, "reserve": -1.0}
        )

    over = registry.recompose_formal_cost(
        {"A": 1.0, "B": 1.0, "C": 1.0}, buckets, strict=False
    )
    assert over["within_budget"] is False
    assert over["total_seconds"] > 86_400.0
    with pytest.raises(registry.RegistryError, match="86,400|86400"):
        registry.recompose_formal_cost({"A": 1.0, "B": 1.0, "C": 1.0}, buckets)


# ---------------------------------------------------------------------------
# 实际执行账本 / 覆盖检查
# ---------------------------------------------------------------------------


def _execution_record(
    *,
    category: str = "formal",
    group: str = "B",
    games: int = 1,
    reused: bool = False,
    plan_item: str | None = "ppo_train_single",
    run_id: str = "synthetic",
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "run_id": run_id,
        "category": category,
        "group": group,
        "games": games,
        "reused": reused,
    }
    if plan_item is not None:
        record["plan_item"] = plan_item
    return record


def test_ticket03_executions_are_new_and_reused_demos_are_not_double_counted() -> None:
    summary = registry.account_executions(registry.TICKET03_EXECUTED)
    assert summary["new_games"] == 14_000
    assert summary["reused_games"] == 0
    assert summary["formal_games"] == 14_000
    assert summary["formal_by_group"] == {"A": 12_000, "B": 2_000, "C": 0}
    assert summary["formal_by_plan_item"] == {
        "bc_demos": 12_000,
        "bc_quality_reference": 2_000,
    }

    # BC+ 训练复用同一份示范：显式 reuse 标记，不算新的执行，也不进正式样本。
    reused = _execution_record(
        category="formal",
        group="A",
        games=12_000,
        reused=True,
        plan_item="bc_demos",
        run_id="neural-bc-plus",
    )
    summary = registry.account_executions([*registry.TICKET03_EXECUTED, reused])
    assert summary["new_games"] == 14_000
    assert summary["reused_games"] == 12_000
    assert summary["formal_games"] == 14_000
    assert summary["formal_by_group"] == {"A": 12_000, "B": 2_000, "C": 0}
    assert summary["formal_by_plan_item"]["bc_demos"] == 12_000
    assert summary["reused_by_group"] == {"A": 12_000, "B": 0, "C": 0}
    assert summary["reused_by_plan_item"] == {"bc_demos": 12_000}

    # 复用不重复计：覆盖仍与精确计划相符。
    coverage = registry.check_coverage(
        summary["formal_by_plan_item"],
        {"bc_demos": 12_000, "bc_quality_reference": 2_000},
    )
    assert coverage["ok"] is True


def test_account_executions_keeps_failures_retries_and_replicates_out_of_formal() -> None:
    records = [
        _execution_record(category="formal", group="A", games=12_000, plan_item="bc_demos"),
        _execution_record(
            category="formal", group="B", games=2_000, plan_item="bc_quality_reference"
        ),
        _execution_record(
            category="failure", group="B", games=300, plan_item="ppo_train_single"
        ),
        _execution_record(
            category="retry", group="B", games=300, plan_item="ppo_train_single"
        ),
        _execution_record(
            category="replicate", group="B", games=1_000, plan_item="ppo_train_single"
        ),
        _execution_record(category="audit", group="C", games=16, plan_item="short_test"),
    ]
    summary = registry.account_executions(records)
    assert summary["record_count"] == len(records)
    assert summary["new_games"] == 15_616
    assert summary["reused_games"] == 0
    assert summary["new_by_category"] == {
        "formal": 14_000,
        "audit": 16,
        "failure": 300,
        "retry": 300,
        "replicate": 1_000,
    }
    assert summary["reused_by_category"] == {
        "formal": 0,
        "audit": 0,
        "failure": 0,
        "retry": 0,
        "replicate": 0,
    }
    assert summary["new_by_group"] == {"A": 12_000, "B": 3_600, "C": 16}
    assert summary["reused_by_group"] == {"A": 0, "B": 0, "C": 0}
    # 只有 category=formal 才是正式样本；失败 / 重试 / 审计 / 重复验证都不并入。
    assert summary["formal_games"] == 14_000
    assert summary["formal_by_group"] == {"A": 12_000, "B": 2_000, "C": 0}
    assert summary["formal_by_plan_item"] == {
        "bc_demos": 12_000,
        "bc_quality_reference": 2_000,
    }
    assert summary["replicate_games"] == 1_000
    assert summary["replicate_by_group"] == {"A": 0, "B": 1_000, "C": 0}
    assert summary["audit_games"] == 16
    assert summary["failure_games"] == 300
    assert summary["retry_games"] == 300
    # 实际分派按全部新执行（含失败 / 重试 / 重复验证 / 审计）重算。
    assert summary["new_by_plan_item"] == {
        "bc_demos": 12_000,
        "bc_quality_reference": 2_000,
        "ppo_train_single": 1_600,
        "short_test": 16,
    }

    for bad in (
        _execution_record(category="short", games=1),
        _execution_record(group="D", games=1),
        _execution_record(games=-1),
        _execution_record(games=True),
        {"category": "formal", "group": "B", "games": 1},  # 缺显式 reuse/new 标记
        {**_execution_record(games=1), "reused": "no"},
        "not-a-mapping",
    ):
        with pytest.raises(registry.RegistryError):
            registry.account_executions([bad])


def test_check_coverage_reports_missing_extra_and_fails_closed() -> None:
    expected = registry.FORMAL_PLAN["plan_items"]
    report = registry.check_coverage(
        dict(expected), expected, label="formal-plan"
    )
    assert report["ok"] is True
    assert report["missing"] == {}
    assert report["extra"] == {}
    assert report["missing_keys"] == []
    assert report["extra_keys"] == []

    short = dict(expected)
    short.pop("direct")
    report = registry.check_coverage(short, expected, strict=False)
    assert report["ok"] is False
    assert report["missing"] == {"direct": 2_048}
    assert report["missing_keys"] == ["direct"]
    assert report["extra"] == {}
    assert report["missing_games"] == 2_048

    over = dict(expected)
    over["bc_demos"] = 12_500
    over["unexpected"] = 7
    report = registry.check_coverage(over, expected, strict=False)
    assert report["ok"] is False
    assert report["extra"] == {"bc_demos": 500, "unexpected": 7}
    assert report["extra_keys"] == ["unexpected"]
    assert report["extra_games"] == 507

    with pytest.raises(registry.CoverageError) as caught:
        registry.check_coverage(short, expected)
    assert caught.value.report["missing"] == {"direct": 2_048}
    with pytest.raises(registry.RegistryError):
        registry.check_coverage(
            {**expected, **{"bad": -1}}, expected
        )


# ---------------------------------------------------------------------------
# 训练块级续跑 / 评估整批 / 摘要
# ---------------------------------------------------------------------------


def _block_digests(count: int) -> list[str]:
    return [
        hashlib.sha256(f"block-{index}".encode()).hexdigest() for index in range(count)
    ]


def _checkpoint_binding(*, blocks: int = 3, **overrides: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "weights_sha256": hashlib.sha256(b"weights").hexdigest(),
        "optimizer_sha256": hashlib.sha256(b"optimizer").hexdigest(),
        "batch_seeds_sha256": hashlib.sha256(b"seeds").hexdigest(),
        "completed_blocks": blocks,
        "completed_blocks_digest": registry.completed_blocks_digest(
            _block_digests(blocks)
        ),
        "policy_version": "ppo-3",
    }
    fields.update(overrides)
    return registry.checkpoint_binding(**fields)


def test_checkpoint_binding_and_legal_resume_at_next_block() -> None:
    blocks = _block_digests(3)
    expected_digest = hashlib.sha256(
        json.dumps(blocks, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()
    assert registry.completed_blocks_digest(blocks) == expected_digest
    assert registry.completed_blocks_digest(list(reversed(blocks))) != expected_digest
    assert registry.completed_blocks_digest([]) == hashlib.sha256(b"[]").hexdigest()

    binding = _checkpoint_binding()
    assert binding["block_boundary"] is True
    assert set(binding) == set(registry.CHECKPOINT_BINDING_FIELDS)
    resumed = registry.validate_checkpoint_resume(
        binding, copy.deepcopy(binding), next_block=4
    )
    assert resumed["next_block"] == 4
    assert resumed["completed_blocks"] == 3
    assert resumed["block_boundary"] is True
    assert resumed["weights_sha256"] == binding["weights_sha256"]

    empty = _checkpoint_binding(blocks=0)
    resumed = registry.validate_checkpoint_resume(empty, empty, next_block=1)
    assert resumed["next_block"] == 1
    assert resumed["completed_blocks"] == 0


def test_checkpoint_resume_rejects_wrong_binding_digest_and_partial_block() -> None:
    previous = _checkpoint_binding()
    legal = copy.deepcopy(previous)
    with pytest.raises(registry.ResumeError, match="块边界"):
        registry.validate_checkpoint_resume(previous, legal, next_block=3)
    with pytest.raises(registry.ResumeError, match="块边界"):
        registry.validate_checkpoint_resume(previous, legal, next_block=5)

    for field, replacement in (
        ("weights_sha256", "w" * 64),
        ("optimizer_sha256", "o" * 64),
        ("batch_seeds_sha256", "b" * 64),
        ("completed_blocks", 2),
        ("completed_blocks_digest", "d" * 64),
        ("policy_version", "ppo-4"),
    ):
        current = copy.deepcopy(previous)
        current[field] = replacement
        with pytest.raises(registry.ResumeError, match="不匹配|不一致"):
            registry.validate_checkpoint_resume(previous, current, next_block=4)

    # 半块：checkpoint 自己标了部分块，或试图在块中间续跑，都拒绝。
    partial = copy.deepcopy(previous)
    partial["block_boundary"] = False
    with pytest.raises(registry.ResumeError, match="块边界|半块"):
        registry.validate_checkpoint_resume(previous, partial, next_block=4)
    partial_previous = copy.deepcopy(previous)
    partial_previous["block_boundary"] = False
    with pytest.raises(registry.ResumeError, match="块边界|半块"):
        registry.validate_checkpoint_resume(partial_previous, legal, next_block=4)
    marked = copy.deepcopy(previous)
    marked["partial_block"] = True
    with pytest.raises(registry.ResumeError, match="块边界|半块"):
        registry.validate_checkpoint_resume(previous, marked, next_block=4)

    missing = copy.deepcopy(previous)
    missing.pop("optimizer_sha256")
    with pytest.raises(registry.ResumeError, match="缺少"):
        registry.validate_checkpoint_resume(previous, missing, next_block=4)
    with pytest.raises(registry.ResumeError):
        registry.validate_checkpoint_resume(previous, legal, next_block=True)  # type: ignore[arg-type]

    with pytest.raises(registry.ResumeError):
        registry.checkpoint_binding(
            weights_sha256="",  # type: ignore[arg-type]
            optimizer_sha256="o" * 64,
            batch_seeds_sha256="s" * 64,
            completed_blocks=3,
            completed_blocks_digest="d" * 64,
            policy_version="ppo-3",
        )
    with pytest.raises(registry.ResumeError):
        registry.checkpoint_binding(
            weights_sha256="w" * 64,
            optimizer_sha256="o" * 64,
            batch_seeds_sha256="s" * 64,
            completed_blocks=-1,
            completed_blocks_digest="d" * 64,
            policy_version="ppo-3",
        )


def test_deal_sha256_matches_sorted_seed_digest_convention() -> None:
    expected = hashlib.sha256(b"1\n2\n3\n").hexdigest()
    assert registry.deal_sha256([3, 1, 2]) == expected
    assert registry.deal_sha256(iter([1, 2, 3])) == expected
    with pytest.raises(registry.RegistryError):
        registry.deal_sha256([1, 1, 2])
    with pytest.raises(registry.RegistryError):
        registry.deal_sha256([True])  # type: ignore[list-item]


def test_evaluation_batch_rejects_half_batch_and_missing_deals() -> None:
    expected = [100, 101, 102, 103]
    expected_sha = registry.deal_sha256(expected)
    report = registry.validate_evaluation_batch(
        expected_deals=expected,
        completed_deals=list(expected),
        deal_ids=list(expected),
        expected_deal_sha=expected_sha,
    )
    assert report["status"] == "valid" and report["valid"] is True
    assert report["expected_deals"] == 4
    assert report["completed_deals"] == 4
    assert report["missing_deals"] == 0
    assert report["extra_deals"] == 0
    assert report["deal_sha256"] == expected_sha
    # 计数 + deal_ids 同一条路径也接受。
    by_count = registry.validate_evaluation_batch(
        expected_deals=4,
        completed_deals=4,
        deal_ids=expected,
        expected_deal_sha=expected_sha,
    )
    assert by_count["valid"] is True

    with pytest.raises(registry.EvaluationBatchError) as caught:
        registry.validate_evaluation_batch(
            expected_deals=expected,
            completed_deals=expected[:2],
            deal_ids=expected[:2],
            expected_deal_sha=expected_sha,
        )
    invalid = caught.value.report
    assert invalid["status"] == "invalid" and invalid["valid"] is False
    assert invalid["completed_deals"] == 2
    assert invalid["missing_deals"] == 2
    assert invalid["missing_ids"] == [102, 103]
    assert invalid["reason"]
    storage.canonical_json(invalid)

    report = registry.validate_evaluation_batch(
        expected_deals=expected,
        completed_deals=expected[:2],
        deal_ids=expected[:2],
        expected_deal_sha=expected_sha,
        strict=False,
    )
    assert report["status"] == "invalid" and report["missing_deals"] == 2

    # 数目凑齐但换了副：同样拒绝，不能静默丢副 / 补副。
    wrong = [100, 101, 102, 999]
    report = registry.validate_evaluation_batch(
        expected_deals=expected,
        completed_deals=wrong,
        deal_ids=wrong,
        expected_deal_sha=expected_sha,
        strict=False,
    )
    assert report["status"] == "invalid"
    assert report["missing_ids"] == [103]
    assert report["extra_ids"] == [999]
    assert report["missing_deals"] == 1 and report["extra_deals"] == 1

    duplicate = [100, 100, 101, 102]
    report = registry.validate_evaluation_batch(
        expected_deals=expected,
        completed_deals=duplicate,
        strict=False,
    )
    assert report["status"] == "invalid"
    assert "重复" in str(report["reason"])

    # 给了 expected_deal_sha 却没有可核对的副清单：不能装作通过。
    report = registry.validate_evaluation_batch(
        expected_deals=4,
        completed_deals=4,
        expected_deal_sha=expected_sha,
        strict=False,
    )
    assert report["status"] == "invalid"
    assert "expected_deal_sha" in str(report["reason"])

    other_sha = registry.deal_sha256([1, 2, 3, 4])
    report = registry.validate_evaluation_batch(
        expected_deals=expected,
        completed_deals=expected,
        deal_ids=expected,
        expected_deal_sha=other_sha,
        strict=False,
    )
    assert report["status"] == "invalid"
    assert report["deal_sha256"] == expected_sha


def test_bundle_and_scan_roots_digest_change_with_content(tmp_path: Path) -> None:
    tree = tmp_path / "bundle"
    (tree / "sub").mkdir(parents=True)
    (tree / "a.txt").write_text("a", encoding="utf-8")
    (tree / "sub" / "b.txt").write_text("b", encoding="utf-8")
    first = registry.bundle_sha256([tree], base=tmp_path)
    assert registry.bundle_sha256([tree], base=tmp_path) == first
    (tree / "sub" / "b.txt").write_text("changed", encoding="utf-8")
    assert registry.bundle_sha256([tree], base=tmp_path) != first
    with pytest.raises(registry.RegistryError):
        registry.bundle_sha256([tmp_path / "missing"], base=tmp_path)

    roots = tmp_path / "roots"
    deep = roots / "archive" / "2026"
    deep.mkdir(parents=True)
    empty = registry.scan_roots_digest([roots])
    assert empty["count"] == 0
    assert empty["roots"] == [str(roots.resolve())]
    record = deep / "run-registry.json"
    record.write_text('{"kind": "synthetic"}', encoding="utf-8")
    report = registry.scan_roots_digest([roots])
    assert report["count"] == 1
    assert report["files"] == [
        {"path": str(record), "sha256": storage.sha256_file(record)}
    ]
    assert report["digest"] != empty["digest"]
    record.write_text('{"kind": "changed"}', encoding="utf-8")
    assert registry.scan_roots_digest([roots])["digest"] != report["digest"]
    with pytest.raises(registry.RegistryError):
        registry.scan_roots_digest([tmp_path / "missing"])


# ---------------------------------------------------------------------------
# 运行身份 / 登记 / 递归归档扫描 / replicate / 文件锁
# ---------------------------------------------------------------------------


def _identity(**overrides: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "batch_name": "neural-ppo-1",
        "batch_seeds_sha256": hashlib.sha256(b"neural-ppo-1-seeds").hexdigest(),
        "stage": "train",
        "models": {
            "policy": "ppo-1",
            "control": "bc-plus",
            "opponent": "ai-v16",
        },
        "code_commit": "deadbeef",
        "environment_sha256": hashlib.sha256(b"environment").hexdigest(),
    }
    fields.update(overrides)
    return registry.build_run_identity(**fields)


def _registry(tmp_path: Path, name: str = "") -> tuple[registry.RunRegistry, Path, Path]:
    runs = tmp_path / f"runs{name}"
    runs.mkdir(parents=True, exist_ok=True)
    index = tmp_path / f"index{name}"
    return registry.RunRegistry([runs], index_root=index), runs, index


def test_run_identity_and_key_include_protocol_and_every_binding_field() -> None:
    identity = _identity()
    assert set(identity) == {
        "batch_name",
        "batch_seeds_sha256",
        "stage",
        "models",
        "code_commit",
        "environment_sha256",
    }
    key = registry.run_key(identity)
    assert len(key) == 64
    assert registry.run_key(copy.deepcopy(identity)) == key
    assert registry.run_key(identity, protocol="other-protocol") != key
    assert registry.run_key(identity, protocol="other-protocol") == registry.run_key(
        identity, protocol="other-protocol"
    )
    for overrides in (
        {"batch_name": "neural-ppo-2"},
        {"batch_seeds_sha256": hashlib.sha256(b"other-seeds").hexdigest()},
        {"stage": "collect"},
        {"code_commit": "cafebabe"},
        {"environment_sha256": hashlib.sha256(b"other-env").hexdigest()},
        {"models": {"policy": "ppo-2", "control": "bc-plus", "opponent": "ai-v16"}},
    ):
        assert registry.run_key(_identity(**overrides)) != key

    missing = _identity()
    missing.pop("stage")
    with pytest.raises(registry.RegistryError, match="缺少"):
        registry.run_key(missing)
    extra = _identity()
    extra["note"] = "not part of identity"
    with pytest.raises(registry.RegistryError, match="多余|identity"):
        registry.run_key(extra)
    with pytest.raises(registry.RegistryError):
        _identity(models={})
    with pytest.raises(registry.RegistryError):
        _identity(models={"policy": object()})
    with pytest.raises(registry.RegistryError):
        registry.run_key(identity, protocol="")


def test_register_primary_writes_atomic_record_and_records_round_trip(
    tmp_path: Path,
) -> None:
    reg, runs, index = _registry(tmp_path)
    identity = _identity()
    key = registry.run_key(identity)
    run_dir = runs / "run-a"
    record = reg.register(
        run_id="run-a",
        run_dir=run_dir,
        identity=identity,
        metadata={"purpose": "test"},
    )
    assert record["kind"] == registry.REGISTRY_RECORD_KIND
    assert record["schema_version"] == registry.REGISTRY_SCHEMA_VERSION
    assert record["protocol"] == registry.DEFAULT_PROTOCOL
    assert record["run_key"] == key
    assert record["run_id"] == "run-a"
    assert record["run_dir"] == str(run_dir.resolve())
    assert record["identity"] == identity
    assert record["primary"] is True and record["replicate"] is False
    assert record["replicate_of"] is None
    assert record["status"] == "registered"
    assert record["revision"] == 0
    assert record["metadata"] == {"purpose": "test"}
    assert record["created_utc"] and record["updated_utc"]
    assert record["finished_utc"] is None

    # 记录原子写到 run_dir；没有遗留临时文件。
    record_file = run_dir / registry.REGISTRY_RECORD_FILENAME
    assert json.loads(record_file.read_text(encoding="utf-8")) == record
    assert sorted(path.name for path in run_dir.iterdir()) == [
        registry.REGISTRY_RECORD_FILENAME
    ]
    index_files = list(index.rglob(registry.REGISTRY_RECORD_FILENAME))
    assert len(index_files) == 1
    assert json.loads(index_files[0].read_text(encoding="utf-8")) == record

    assert reg.records() == [record]
    assert reg.lookup(key) == [record]
    assert reg.find_primary(key) == record
    assert registry.RunRegistry([runs], index_root=index).records() == [record]
    # 键不受 run-name / run-dir 影响：不要把它当成新 run 的 key。
    assert registry.run_key(identity) == key


def test_duplicate_key_with_changed_run_name_or_dir_is_blocked(tmp_path: Path) -> None:
    reg, runs, _ = _registry(tmp_path)
    identity = _identity()
    reg.register(run_id="run-a", run_dir=runs / "run-a", identity=identity)
    for run_id, run_dir in (
        ("run-b", runs / "renamed-run"),
        ("run-a", runs / "different-dir"),
    ):
        with pytest.raises(registry.DuplicateRunError, match="primary|已有|不能"):
            reg.register(run_id=run_id, run_dir=run_dir, identity=identity)
        assert not (run_dir / registry.REGISTRY_RECORD_FILENAME).exists()
    records = reg.records()
    assert [record["run_id"] for record in records] == ["run-a"]
    assert sum(record["primary"] for record in records) == 1


def test_archive_scan_is_recursive_and_blocks_changed_directory(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    original = registry.RunRegistry([work], index_root=tmp_path / "index-a")
    identity = _identity()
    key = registry.run_key(identity)
    original.register(run_id="run-a", run_dir=work / "run-a", identity=identity)

    # 换目录、换 run 名、归档到更深的目录：记录里的身份键不变。
    archive = tmp_path / "archive" / "2026"
    archived_run = archive / "renamed-run-a"
    archived_run.parent.mkdir(parents=True)
    shutil.move(str(work / "run-a"), str(archived_run))
    assert original.find_primary(key)["run_id"] == "run-a"  # 中心索引仍在

    # 全新的中心索引 + 多个扫描根（空工作目录 + 归档根）：靠递归扫描归档发现已有 primary。
    archived_registry = registry.RunRegistry(
        [work, tmp_path / "archive"], index_root=tmp_path / "index-b"
    )
    assert archived_registry.records()[0]["run_id"] == "run-a"
    assert archived_registry.find_primary(key)["run_id"] == "run-a"
    with pytest.raises(registry.DuplicateRunError):
        archived_registry.register(
            run_id="run-b",
            run_dir=tmp_path / "new" / "run-b",
            identity=identity,
        )
    assert [record["run_id"] for record in archived_registry.records()] == ["run-a"]


def test_different_batch_seed_sha_is_isolated(tmp_path: Path) -> None:
    reg, runs, _ = _registry(tmp_path)
    identity_a = _identity()
    identity_b = _identity(
        batch_seeds_sha256=hashlib.sha256(b"neural-ppo-2-seeds").hexdigest(),
    )
    # 两个身份只有 batch seed sha 不同；故意让它们用同一个 run_id，键仍应隔离。
    record_a = reg.register(
        run_id="shared-run-id",
        run_dir=runs / "a",
        identity=identity_a,
    )
    record_b = reg.register(
        run_id="shared-run-id",
        run_dir=runs / "b",
        identity=identity_b,
    )
    assert record_a["run_key"] != record_b["run_key"]
    assert len(reg.records()) == 2
    assert reg.find_primary(record_a["run_key"])["run_id"] == "shared-run-id"
    assert reg.find_primary(record_b["run_key"])["run_id"] == "shared-run-id"
    with pytest.raises(registry.DuplicateRunError):
        reg.register(
            run_id="run-c",
            run_dir=runs / "c",
            identity=identity_a,
        )


def test_explicit_replicate_is_marked_and_never_a_primary(tmp_path: Path) -> None:
    reg, runs, _ = _registry(tmp_path)
    identity = _identity()
    key = registry.run_key(identity)
    primary = reg.register(run_id="run-a", run_dir=runs / "run-a", identity=identity)
    replicate = reg.register(
        run_id="run-a-rep",
        run_dir=runs / "run-a-rep",
        identity=identity,
        primary=False,
        replicate_of="run-a",
    )
    assert replicate["primary"] is False
    assert replicate["replicate"] is True
    assert replicate["replicate_of"] == "run-a"
    assert replicate["run_key"] == key == primary["run_key"]
    assert replicate["status"] == "registered"
    assert replicate["revision"] == 0
    assert reg.find_primary(key)["run_id"] == "run-a"
    assert [record["run_id"] for record in reg.lookup(key)] == ["run-a", "run-a-rep"]

    # 显式 replicate 可以有自己的第二次重复验证，但 primary 永远只有一个。
    second = reg.register(
        run_id="run-a-rep-2",
        run_dir=runs / "run-a-rep-2",
        identity=identity,
        primary=False,
        replicate_of="run-a",
    )
    assert second["replicate"] is True
    assert reg.find_primary(key)["run_id"] == "run-a"
    assert len(reg.lookup(key)) == 3

    for kwargs, error in (
        (
            {
                "run_id": "run-no-target",
                "run_dir": runs / "run-no-target",
                "primary": False,
            },
            registry.ReplicateError,
        ),
        (
            {
                "run_id": "run-wrong-target",
                "run_dir": runs / "run-wrong-target",
                "primary": False,
                "replicate_of": "some-other-run",
            },
            registry.ReplicateError,
        ),
        (
            {
                "run_id": "run-marked-both",
                "run_dir": runs / "run-marked-both",
                "primary": True,
                "replicate_of": "run-a",
            },
            registry.ReplicateError,
        ),
        (
            {
                "run_id": "run-a",
                "run_dir": runs / "run-dup-id",
                "primary": False,
                "replicate_of": "run-a",
            },
            registry.DuplicateRunError,
        ),
    ):
        with pytest.raises(error):
            reg.register(identity=identity, **kwargs)
    fresh_identity = _identity(stage="evaluate")
    with pytest.raises(registry.ReplicateError):
        reg.register(
            run_id="run-fresh-rep",
            run_dir=runs / "run-fresh-rep",
            identity=fresh_identity,
            primary=False,
            replicate_of="anything",
        )
    assert [record["run_id"] for record in reg.lookup(key)] == [
        "run-a",
        "run-a-rep",
        "run-a-rep-2",
    ]
    assert reg.find_primary(registry.run_key(fresh_identity)) is None


def test_finish_updates_both_copies_and_refuses_replay(tmp_path: Path) -> None:
    reg, runs, index = _registry(tmp_path)
    identity = _identity()
    record = reg.register(
        run_id="run-a",
        run_dir=runs / "run-a",
        identity=identity,
        metadata={"phase": "start"},
    )
    finished = reg.finish(
        "run-a",
        status="completed",
        metadata={"result": "ok"},
    )
    assert finished["status"] == "completed"
    assert finished["revision"] == record["revision"] + 1
    assert finished["finished_utc"] is not None
    assert finished["metadata"] == {"phase": "start", "result": "ok"}
    assert json.loads(
        (runs / "run-a" / registry.REGISTRY_RECORD_FILENAME).read_text(encoding="utf-8")
    ) == finished
    index_file = next(index.rglob(registry.REGISTRY_RECORD_FILENAME))
    assert json.loads(index_file.read_text(encoding="utf-8")) == finished
    assert reg.records() == [finished]
    with pytest.raises(registry.RegistryError, match="已结束|已完成|重复"):
        reg.finish("run-a", status="completed")
    with pytest.raises(registry.RegistryError):
        reg.finish("missing-run", status="completed")
    with pytest.raises(registry.RegistryError, match="status"):
        reg.finish("run-a", status="not-a-status")


def test_concurrent_register_allows_only_one_primary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reg, runs, _ = _registry(tmp_path)
    identity = _identity()
    started = threading.Event()
    release = threading.Event()
    original = reg._scan_records

    def slow_scan() -> list[dict[str, Any]]:
        if threading.current_thread().name == "winner":
            started.set()
            if not release.wait(5):
                raise AssertionError("测试等待超时")
        return original()

    monkeypatch.setattr(reg, "_scan_records", slow_scan)
    results: list[dict[str, Any]] = []
    errors: list[BaseException] = []

    def winner() -> None:
        try:
            results.append(
                reg.register(run_id="run-a", run_dir=runs / "run-a", identity=identity)
            )
        except BaseException as error:  # noqa: BLE001 - 线程里记录后交主线程断言
            errors.append(error)

    thread = threading.Thread(target=winner, name="winner")
    thread.start()
    try:
        assert started.wait(5)
        with pytest.raises(registry.RegistryLockError):
            reg.register(run_id="run-b", run_dir=runs / "run-b", identity=identity)
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert errors == []
    assert [record["run_id"] for record in results] == ["run-a"]
    with pytest.raises(registry.DuplicateRunError):
        reg.register(run_id="run-c", run_dir=runs / "run-c", identity=identity)
    records = reg.records()
    assert [record["run_id"] for record in records] == ["run-a"]
    assert sum(record["primary"] for record in records) == 1


def test_malformed_archive_record_fails_closed(tmp_path: Path) -> None:
    reg, runs, _ = _registry(tmp_path)
    identity = _identity()
    malformed = runs / "archive" / "old-name" / registry.REGISTRY_RECORD_FILENAME
    malformed.parent.mkdir(parents=True)
    malformed.write_text(
        json.dumps({"kind": registry.REGISTRY_RECORD_KIND}),
        encoding="utf-8",
    )
    with pytest.raises(registry.RegistryError, match="protocol"):
        reg.register(run_id="run-a", run_dir=runs / "run-a", identity=identity)
    assert not (runs / "run-a" / registry.REGISTRY_RECORD_FILENAME).exists()


def test_finish_requires_key_when_run_id_is_reused_across_batch_keys(
    tmp_path: Path,
) -> None:
    reg, runs, _ = _registry(tmp_path)
    first = reg.register(
        run_id="shared-run-id",
        run_dir=runs / "first",
        identity=_identity(),
    )
    second = reg.register(
        run_id="shared-run-id",
        run_dir=runs / "second",
        identity=_identity(
            batch_seeds_sha256=hashlib.sha256(b"another-seed-list").hexdigest()
        ),
    )
    assert first["run_key"] != second["run_key"]
    with pytest.raises(registry.RegistryError, match="多个运行键"):
        reg.finish("shared-run-id", status="completed")
    updated = reg.finish(
        "shared-run-id", status="completed", key=first["run_key"]
    )
    assert updated["run_key"] == first["run_key"]
    assert reg.find_primary(first["run_key"])["status"] == "completed"
    assert reg.find_primary(second["run_key"])["status"] == "registered"

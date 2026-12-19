"""``ai-v18-v-teacher`` 票 02：``vteacher-v1`` 纯函数核 / 复现性 / 规则与统计测试。

本文件覆盖 `ai-v18-v-teacher` spec §10 的**票 02 单文件测试**：

1. 协议常量与哈希域 / 研究随机流 / 复核续播派生（固定域、固定字段序、不从原局 seed 派生）；
2. 选择规则 C / C0（8 个可能局面、前 4 / 后 4 两半各自严格 ``> 1e-9``、平局 / 强制回退保留 A）；
3. 主指标 / 补报的手算对照（两点 D=+3 / −2、仅第一点换招 ⇒ ``C−A=3/32``、``C−B=2/32``），
   只统计换招点的分母必须报错；回退按点去重、总回退 ≥ 39 或单因 ≥ 20 ⇒ ``readout_infeasible``；
   ``effect_positive`` / ``pass`` 公式；下界 = 0 判停；下界正但回退过多必须停；
4. 分层 cluster bootstrap 的精确有理数下界、整数 / 十进制字符串 seed、输入打乱不变；
5. 缓存 / 结果行绑定：缺键、重复点、缺测、假布尔、非严格整数、动作或下标错配一律拒绝；
6. 回合收尾只读观测点、V 边界读法、隐藏可能局面采样、研究 / 引擎随机流隔离（见文件后半）。

**不跑重活**：旧批 600 副扫描、成本试算与票 03 的 192 点 / 3,072 / 6,144 支只在
``.scratch/ai-v18-v-teacher/probe_vteacher.py`` 与受管后台任务里跑，不进本文件、不进票档。
本文件登记在 ``tests/run_all.sh`` 的 ``web`` 票档。
"""

from __future__ import annotations

import copy
import math
import random
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

from sgs_train import ddz_fit  # noqa: E402
from sgs_train import vteacher as V  # noqa: E402

from sgs.data import (  # noqa: E402
    CardTagType,
    Identity,
    Mode,
    PveConfig,
    PveVictory,
    PveVictoryKind,
    RuleConfig,
    load_content_pack,
)
from sgs.engine import Engine, RandomSource, ai_stream, dump_journal  # noqa: E402
from sgs.state import (  # noqa: E402
    ActivateSkill,
    CardTag,
    EndPhase,
    Pass,
    PlayCard,
    QueryKind,
    UseCard,
    WindowCause,
    project,
)
from support import (  # noqa: E402
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    run_queries,
)


# ---------------------------------------------------------------------------
# 夹具：合成点 / 结果行
# ---------------------------------------------------------------------------


def _synthetic_points(*, d_by_role: int = 3, z_mode: str = "mixed") -> list[dict[str, object]]:
    """192 个合成点（每身份 64 副；seed 唯一、slot_no 0…191）。"""
    points: list[dict[str, object]] = []
    for role_index, role in enumerate(V.VTEACHER_ROLES):
        for index in range(V.VTEACHER_SLOTS_PER_ROLE):
            slot_no = role_index * V.VTEACHER_SLOTS_PER_ROLE + index
            seed = role_index * 1000 + index + 1
            difference = (index % (2 * d_by_role + 1)) - d_by_role
            if z_mode == "all_b":
                z, z0 = 1, 1
            elif z_mode == "all_a":
                z, z0 = 0, 0
            else:
                z = 1 if index % 4 == 0 else 0
                z0 = 1 if index % 8 == 0 else 0
            points.append(
                {
                    "slot_no": slot_no,
                    "role": role,
                    "seed": seed,
                    "D": difference,
                    "z": z,
                    "z0": z0,
                }
            )
    return points


def _expected_point(
    *,
    slot_no: int,
    seed: int | str,
    seq: int = 10,
    seat: int = 0,
    actual: str = '{"kind":"EndPhase"}',
    actual_index: int = 0,
    challenge: str = '{"kind":"Pass"}',
    challenge_index: int = 1,
) -> dict[str, object]:
    return {
        "seed": seed,
        "seq": seq,
        "seat": seat,
        "actual": {"action": actual, "index": actual_index},
        "challenge": {"action": challenge, "index": challenge_index},
    }


def _short_rows(expected: dict[int, dict[str, object]]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for slot_no, point in expected.items():
        for action_slot in ("actual", "challenge"):
            plan = point[action_slot]
            for j in range(V.VTEACHER_SHORT_SAMPLES):
                rows.append(
                    {
                        "slot_no": slot_no,
                        "seed": point["seed"],
                        "seq": point["seq"],
                        "seat": point["seat"],
                        "slot": action_slot,
                        "action": plan["action"],
                        "index": plan["index"],
                        "j": j,
                        "kind": "boundary",
                        "u": 0.5,
                        "u0": 0.4,
                        "reason": None,
                        "u0_reason": None,
                        "root_actor_dead": False,
                    }
                )
    return rows


def _review_rows(expected: dict[int, dict[str, object]]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for slot_no, point in expected.items():
        for action_slot in ("actual", "challenge"):
            plan = point[action_slot]
            for r in V.VTEACHER_REVIEW_CONTINUATIONS:
                rows.append(
                    {
                        "slot_no": slot_no,
                        "seed": point["seed"],
                        "seq": point["seq"],
                        "seat": point["seat"],
                        "slot": action_slot,
                        "action": plan["action"],
                        "index": plan["index"],
                        "r": r,
                        "won": False,
                        "outcome": "winner",
                        "draw_reason": None,
                    }
                )
    return rows


# ---------------------------------------------------------------------------
# 1. 协议常量与哈希 / 研究随机流
# ---------------------------------------------------------------------------


def test_protocol_constants_are_pinned():
    assert V.VTEACHER_PROTOCOL == "vteacher-v1"
    assert V.VTEACHER_RESEARCH_SEED == 20261219
    assert V.VTEACHER_BOOTSTRAP_SEED == 20261220
    assert V.VTEACHER_HASH_DOMAINS == (
        "match",
        "query",
        "signature",
        "representative",
        "bootstrap",
    )
    assert V.VTEACHER_RESEARCH_PURPOSES == ("hidden", "ai", "engine")
    assert V.VTEACHER_ROLES == ("landlord", "farmer_first", "farmer_second")
    assert V.VTEACHER_SLOTS_PER_ROLE == 64
    assert V.VTEACHER_SLOT_TOTAL == 192
    assert V.VTEACHER_SHORT_SAMPLES == 8
    assert V.VTEACHER_REVIEW_CONTINUATIONS == tuple(range(500, 516))
    assert V.VTEACHER_CHOICE_DELTA == 1e-9
    assert V.VTEACHER_BOOTSTRAP_RESAMPLES == 2000
    assert V.VTEACHER_FALLBACK_TOTAL_LIMIT == 39
    assert V.VTEACHER_FALLBACK_REASON_LIMIT == 20
    assert V.VTEACHER_MAX_STEPS == 16384
    assert V.VTEACHER_MAX_ASKS == 512
    # 研究随机流不是选择哈希域；复核 r 域不与旧 qeval 域重合
    assert not (set(V.VTEACHER_HASH_DOMAINS) & set(V.VTEACHER_RESEARCH_PURPOSES))
    assert not (set(V.VTEACHER_REVIEW_CONTINUATIONS) & set(range(0, 500)))


def test_hash_domains_are_closed_and_match_stable_seed():
    for domain in V.VTEACHER_HASH_DOMAINS:
        assert V.vteacher_hash(domain, 7, "x") == ddz_fit.stable_seed(
            "vteacher-v1", domain, 7, "x"
        )
    # 字段按顺序 str()：整数与十进制字符串同值
    assert V.vteacher_hash("query", 12, 3) == V.vteacher_hash("query", "12", 3)
    assert V.vteacher_hash("match", 0, 99) != V.vteacher_hash("match", 0, 100)
    with pytest.raises(ValueError):
        V.vteacher_hash("hidden", 0, 0)  # 研究用途不是选择哈希域
    with pytest.raises(ValueError):
        V.vteacher_hash("unknown", 0)


def test_research_seed_derivation_is_pinned_and_independent_of_deal():
    assert V.vteacher_research_seed("hidden", 0, 0) == 8370199309984286750
    assert V.vteacher_research_seed("ai", 17, 7) == 456141713876254014
    assert V.vteacher_research_seed("engine", 191, 7) == 226111261483982778
    # 同 (purpose, slot_no, j) 恒同；任一字段变化即变；用途互不相同
    assert V.vteacher_research_seed("hidden", 5, 3) == V.vteacher_research_seed("hidden", 5, 3)
    assert V.vteacher_research_seed("hidden", 5, 3) != V.vteacher_research_seed("ai", 5, 3)
    assert V.vteacher_research_seed("hidden", 5, 3) != V.vteacher_research_seed("hidden", 5, 4)
    assert V.vteacher_research_seed("hidden", 5, 3) != V.vteacher_research_seed("hidden", 6, 3)
    # 签名中没有原局 seed / seq：调用参数只有 purpose / slot_no / j
    with pytest.raises(ValueError):
        V.vteacher_research_seed("review", 0, 0)
    for bad in (-1, 192, True, 1.0, "0"):
        with pytest.raises(ValueError):
            V.vteacher_research_seed("hidden", bad, 0)  # type: ignore[arg-type]
    for bad in (-1, 8, True, 1.0, "0"):
        with pytest.raises(ValueError):
            V.vteacher_research_seed("hidden", 0, bad)  # type: ignore[arg-type]


def test_review_continuation_seed_uses_new_domain_and_r_range():
    assert V.vteacher_review_continuation_seed(123, 5, 500) == 8851632092963841934
    assert V.vteacher_review_continuation_seed(0, 0, 515) == 15817495333225808837
    # 与旧 qeval_gold 域不同
    from sgs.engine import RandomSource

    old = RandomSource(123).substream("qeval_gold:5:500").randbelow(1 << 64)
    assert V.vteacher_review_continuation_seed(123, 5, 500) != old
    # seed 的整数与十进制字符串同值；r 必须在 500…515
    assert V.vteacher_review_continuation_seed("123", 5, 500) == 8851632092963841934
    for bad_r in (499, 516, 24, 400, True, 500.0, "500"):
        with pytest.raises(ValueError):
            V.vteacher_review_continuation_seed(123, 5, bad_r)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        V.vteacher_review_continuation_seed(123, -1, 500)
    with pytest.raises(ValueError):
        V.vteacher_review_continuation_seed(True, 1, 500)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 2. 选择规则 C / C0
# ---------------------------------------------------------------------------


def test_choose_requires_both_halves_strictly_above_delta():
    assert V.vteacher_choose([1e-6] * 8)["choice"] == "B"
    # 两半均值恰为 1e-9：不满足「严格大于」 ⇒ 保留 A
    at_delta = V.vteacher_choose([1e-9] * 8)
    assert at_delta["choice"] == "A"
    assert at_delta["half_agree"] is False
    # 只有一半为正 ⇒ 保留 A（策略过滤器，不是显著检验）
    one_half = V.vteacher_choose([1.0, 1.0, 1.0, 1.0, -1.0, 0.0, 0.0, 0.0])
    assert one_half["choice"] == "A"
    assert one_half["m1"] == 1.0 and one_half["m2"] == -0.25
    # 后 4 对 / 前 4 对按 j 固定分半，不按大小排序
    reversed_half = V.vteacher_choose([-1.0, -1.0, -1.0, -1.0, 1.0, 1.0, 1.0, 1.0])
    assert reversed_half["choice"] == "A"
    # 全零 / 全负
    assert V.vteacher_choose([0.0] * 8)["choice"] == "A"
    assert V.vteacher_choose([-2.0] * 8)["choice"] == "A"
    # 小正数但两半都 > 1e-9
    assert V.vteacher_choose([2e-9] * 8)["choice"] == "B"


def test_choose_fail_closed_on_bad_inputs():
    with pytest.raises(ValueError):
        V.vteacher_choose([1.0] * 7)
    with pytest.raises(ValueError):
        V.vteacher_choose([1.0] * 9)
    with pytest.raises(ValueError):
        V.vteacher_choose([float("nan")] + [1.0] * 7)
    with pytest.raises(ValueError):
        V.vteacher_choose([float("inf")] + [1.0] * 7)
    with pytest.raises(ValueError):
        V.vteacher_choose([True] + [1.0] * 7)  # type: ignore[list-item]
    with pytest.raises(TypeError):
        V.vteacher_choose("12345678")  # type: ignore[arg-type]


def test_selection_c_and_c0_use_their_own_deltas():
    deltas = [1.0] * 8
    deltas0 = [-1.0] * 8
    selected = V.vteacher_selection(deltas, deltas0)
    assert selected["C"]["choice"] == "B"
    assert selected["C0"]["choice"] == "A"
    assert selected["C"]["raw_choice"] == "B"
    assert selected["C0"]["raw_choice"] == "A"
    assert not selected["C"]["forced_a"] and not selected["C0"]["forced_a"]
    # C0 与 C 独立：只用 d0 决定 C0
    selected = V.vteacher_selection(deltas0, deltas)
    assert selected["C"]["choice"] == "A" and selected["C0"]["choice"] == "B"


def test_forced_a_keeps_raw_choice_and_forces_both_c_and_c0():
    selected = V.vteacher_selection(
        [1.0] * 8, [1.0] * 8, force_a_reason="root_actor_dead"
    )
    for key in ("C", "C0"):
        assert selected[key]["choice"] == "A"
        assert selected[key]["raw_choice"] == "B"
        assert selected[key]["forced_a"] is True
        assert selected[key]["forced_reason"] == "root_actor_dead"
    with pytest.raises(ValueError):
        V.vteacher_selection([1.0] * 8, [1.0] * 8, force_a_reason=5)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 3. 主指标 / 回退 / 判词
# ---------------------------------------------------------------------------


def test_hand_computed_metrics_from_spec():
    points = [
        {"slot_no": 1, "role": "landlord", "seed": 11, "D": 3, "z": 1, "z0": 0},
        {"slot_no": 2, "role": "landlord", "seed": 12, "D": -2, "z": 0, "z0": 0},
    ]
    metrics = V.vteacher_metrics(points)
    assert metrics["denominator"] == 16 * 2
    assert metrics["values"]["C-A"] == Fraction(3, 32)
    assert metrics["values"]["C-B"] == Fraction(2, 32)
    assert metrics["values"]["B-A"] == Fraction(1, 32)
    assert metrics["values"]["C-C0"] == Fraction(3, 32)
    assert metrics["totals"]["C-A"] == 3
    assert metrics["totals"]["C-B"] == 2
    assert metrics["pp"]["C-A"] == pytest.approx(9.375)
    assert metrics["switched"] == 1
    assert metrics["switched_rate"] == Fraction(1, 2)


def test_metrics_denominator_must_be_all_frozen_points():
    points = [
        {"slot_no": 1, "role": "landlord", "seed": 11, "D": 3, "z": 1, "z0": 0},
        {"slot_no": 2, "role": "landlord", "seed": 12, "D": -2, "z": 0, "z0": 0},
    ]
    # 全部分母显式给出 ⇒ 通过
    ok = V.vteacher_metrics(points, denominator_slots=[1, 2])
    assert ok["values"]["C-A"] == Fraction(3, 32)
    # 只统计换招点（真子集）⇒ 必须报错
    with pytest.raises(ValueError):
        V.vteacher_metrics(points, denominator_slots=[1])
    with pytest.raises(ValueError):
        V.vteacher_metrics(points, denominator_slots=[1, 1])
    with pytest.raises(ValueError):
        V.vteacher_metrics(points, denominator_slots=[1, 2, 3])


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda p: p.update(z="false"), "z"),
        (lambda p: p.update(z=2), "z"),
        (lambda p: p.update(z0=None), "z0"),
        (lambda p: p.update(D=1.0), "D"),
        (lambda p: p.update(D=True), "D"),
        (lambda p: p.update(D=17), "D"),
        (lambda p: p.update(D=-17), "D"),
    ],
)
def test_metrics_reject_fake_bool_and_non_strict_int(mutate, message):
    points = [
        {"slot_no": 1, "role": "landlord", "seed": 11, "D": 3, "z": 1, "z0": 0},
    ]
    mutate(points[0])
    with pytest.raises(ValueError, match=message):
        V.vteacher_metrics(points)


def test_metrics_accept_choice_strings_and_reject_unknown_choice():
    points = [
        {"slot_no": 1, "role": "landlord", "seed": 11, "D": 3, "C": "B", "C0": "A"},
        {"slot_no": 2, "role": "landlord", "seed": 12, "D": -2, "C": "A", "C0": "A"},
    ]
    assert V.vteacher_metrics(points)["values"]["C-A"] == Fraction(3, 32)
    bad = copy.deepcopy(points)
    bad[0]["C"] = "C"
    with pytest.raises(ValueError):
        V.vteacher_metrics(bad)
    missing = copy.deepcopy(points)
    del missing[0]["C"]
    with pytest.raises(ValueError):
        V.vteacher_metrics(missing)


def test_metrics_reject_duplicate_seed_and_missing_role():
    base = {"slot_no": 1, "role": "landlord", "seed": 11, "D": 3, "z": 1, "z0": 0}
    with pytest.raises(ValueError, match="重复 seed"):
        V.vteacher_metrics([base, {**base, "slot_no": 2}])
    with pytest.raises(ValueError):
        V.vteacher_metrics([{**base, "role": "boss"}])
    with pytest.raises(ValueError):
        V.vteacher_metrics([{**base, "seed": "abc"}])
    with pytest.raises(ValueError):
        V.vteacher_metrics([])


def test_metrics_seed_int_and_decimal_string_agree_and_order_irrelevant():
    points = [
        {"slot_no": 1, "role": "landlord", "seed": "11", "D": 3, "z": 1, "z0": 0},
        {"slot_no": 2, "role": "farmer_first", "seed": 12, "D": -2, "z": 0, "z0": 0},
    ]
    assert V.vteacher_metrics(points)["values"] == V.vteacher_metrics(
        [{**points[0], "seed": 11}, points[1]]
    )["values"]
    assert V.vteacher_metrics(list(reversed(points)))["values"] == V.vteacher_metrics(points)[
        "values"
    ]


def test_fallback_summary_dedupes_per_point_and_crosses_thresholds():
    def point(slot: int, reasons: list[str]) -> dict[str, object]:
        return {"slot_no": slot, "seed": 1000 + slot, "fallback_reasons": reasons}

    # 正常策略保留 A（空原因）不算回退
    clean = [point(i, []) for i in range(20)]
    summary = V.vteacher_fallback_summary(clean)
    assert summary["total_fallback"] == 0 and summary["infeasible"] is False

    # 同一点多个原因：各自 +1、总回退只 +1
    mixed = [point(1, ["root_actor_dead", "v_readout_error"])]
    summary = V.vteacher_fallback_summary(mixed)
    assert summary["total_fallback"] == 1
    assert summary["per_reason"]["root_actor_dead"] == 1
    assert summary["per_reason"]["v_readout_error"] == 1
    assert summary["infeasible"] is False
    # 同一原因在同一点重复出现只计 1
    dup = [point(1, ["root_actor_dead", "root_actor_dead"])]
    assert V.vteacher_fallback_summary(dup)["per_reason"]["root_actor_dead"] == 1

    # 总回退 38 不触发、39 触发（单因都 <20，纯测总回退阈值）
    under = [point(i, ["root_actor_dead"]) for i in range(19)] + [
        point(19 + i, ["v_readout_error"]) for i in range(19)
    ]
    at = [point(i, ["root_actor_dead"]) for i in range(13)] + [
        point(13 + i, ["v_readout_error"]) for i in range(13)
    ] + [point(26 + i, ["limit_exceeded"]) for i in range(13)]
    assert len(under) == 38 and len(at) == 39
    assert V.vteacher_fallback_summary(under)["infeasible"] is False
    at_summary = V.vteacher_fallback_summary(at)
    assert at_summary["infeasible"] is True
    assert at_summary["total_triggered"] is True
    assert at_summary["reasons_triggered"] == []

    # 单因 19 不触发、20 触发（即使总回退点 < 39）
    reason_19 = [point(i, ["limit_exceeded"]) for i in range(19)]
    reason_20 = [point(i, ["limit_exceeded"]) for i in range(20)]
    assert V.vteacher_fallback_summary(reason_19)["infeasible"] is False
    assert V.vteacher_fallback_summary(reason_20)["infeasible"] is True
    assert V.vteacher_fallback_summary(reason_20)["reasons_triggered"] == ["limit_exceeded"]

    # 重复 slot / 未知原因 fail-closed
    with pytest.raises(ValueError, match="重复 slot_no"):
        V.vteacher_fallback_summary([point(1, []), point(1, [])])
    with pytest.raises(ValueError, match="未知回退原因"):
        V.vteacher_fallback_summary([point(1, ["made_up"])])


def test_threshold_crossing_boundary_values():
    assert V.vteacher_threshold_crossing(total_fallback=38)["infeasible"] is False
    assert V.vteacher_threshold_crossing(total_fallback=39)["infeasible"] is True
    assert V.vteacher_threshold_crossing(reason_counts={"root_actor_dead": 19})[
        "infeasible"
    ] is False
    assert V.vteacher_threshold_crossing(reason_counts={"root_actor_dead": 20})[
        "infeasible"
    ] is True
    with pytest.raises(ValueError):
        V.vteacher_threshold_crossing()


@pytest.mark.parametrize(
    "kwargs, verdict, passed",
    [
        (
            {"data_valid": True, "quota_complete": True, "readout_infeasible": False, "lower": 1},
            "pass",
            True,
        ),
        (
            {"data_valid": True, "quota_complete": True, "readout_infeasible": False, "lower": 0},
            "evidence_insufficient",
            False,
        ),
        (
            {"data_valid": True, "quota_complete": True, "readout_infeasible": False, "lower": -1},
            "evidence_insufficient",
            False,
        ),
        (
            {"data_valid": False, "quota_complete": True, "readout_infeasible": False, "lower": 1},
            "data_invalid",
            False,
        ),
        (
            {"data_valid": True, "quota_complete": False, "readout_infeasible": False, "lower": 1},
            "quota_incomplete",
            False,
        ),
        # 下界正但回退过多必须停
        (
            {"data_valid": True, "quota_complete": True, "readout_infeasible": True, "lower": 1},
            "readout_infeasible",
            False,
        ),
        # 预算超限不产生通过判词
        (
            {
                "data_valid": True,
                "quota_complete": True,
                "readout_infeasible": False,
                "lower": 1,
                "budget_ok": False,
            },
            "budget_exceeded",
            False,
        ),
    ],
)
def test_gate_formula(kwargs, verdict, passed):
    result = V.vteacher_gate(**kwargs)
    assert result["verdict"] == verdict
    assert result["pass"] is passed
    assert result["effect_positive"] is (kwargs["lower"] > 0)


def test_gate_fail_closed_on_fake_bool_and_missing_checks():
    with pytest.raises(ValueError):
        V.vteacher_gate(
            data_valid="false",  # type: ignore[arg-type]
            quota_complete=True,
            readout_infeasible=False,
            lower=1,
        )
    with pytest.raises(ValueError):
        V.vteacher_gate(
            data_valid=True,
            quota_complete=True,
            readout_infeasible=False,
            lower=True,  # type: ignore[arg-type]
        )
    with pytest.raises(TypeError):
        V.vteacher_gate(  # type: ignore[call-arg]
            data_valid=True, quota_complete=True, lower=1
        )
    with pytest.raises(TypeError):
        V.vteacher_gate(  # type: ignore[call-arg]
            data_valid=True, quota_complete=True, readout_infeasible=False
        )


# ---------------------------------------------------------------------------
# 4. 分层 cluster bootstrap
# ---------------------------------------------------------------------------


def _reference_bootstrap(points, metric: str):
    """测试内的独立复算：按 spec §6.3 的 RNG / 下标 / 分位公式重算区间。"""
    ordered = {}
    for role in V.VTEACHER_ROLES:
        bucket = [p for p in points if p["role"] == role]
        ordered[role] = sorted(bucket, key=lambda p: V.vteacher_seed_int(p["seed"]))
    rngs = {
        role: random.Random(ddz_fit.stable_seed("vteacher-v1", "bootstrap", role, 20261220))
        for role in V.VTEACHER_ROLES
    }
    totals = []
    for _ in range(2000):
        total = 0
        for role in V.VTEACHER_ROLES:
            bucket = ordered[role]
            rng = rngs[role]
            for _draw in range(64):
                chosen = bucket[rng.randrange(64)]
                total += V.vteacher_point_contributions(chosen)[metric]
        totals.append(total)
    totals.sort()
    lower_t = Fraction(totals[49] + 39 * totals[50], 40)
    upper_t = Fraction(39 * totals[1949] + totals[1950], 40)
    denominator = 16 * 192
    return lower_t / denominator, upper_t / denominator, lower_t, upper_t


def test_bootstrap_matches_independent_recomputation():
    points = _synthetic_points()
    result = V.vteacher_bootstrap(points)
    for metric in ("C-A", "C-B", "C-C0", "B-A", "C0-A"):
        low, high, low_t, high_t = _reference_bootstrap(points, metric)
        got = result["metrics"][metric]
        assert got["lower_value"] == low
        assert got["upper_value"] == high
        assert got["lower_T"] == low_t
        assert got["upper_T"] == high_t
        assert got["lower_positive"] is (low_t > 0)
    assert result["effect_positive"] is (result["metrics"]["C-A"]["lower_T"] > 0)
    assert result["lower"] == result["metrics"]["C-A"]["lower_value"]
    assert result["upper"] == result["metrics"]["C-A"]["upper_value"]
    assert result["resamples"] == 2000
    assert result["per_role"] == 64


def test_bootstrap_is_order_and_seed_representation_invariant():
    points = _synthetic_points()
    baseline = V.vteacher_bootstrap(points)
    # 输入打乱
    shuffled = list(points)
    random.Random(20261219).shuffle(shuffled)
    assert V.vteacher_bootstrap(shuffled)["metrics"] == baseline["metrics"]
    # seed 整数 ↔ 十进制字符串
    as_strings = [{**p, "seed": str(p["seed"])} for p in points]
    assert V.vteacher_bootstrap(as_strings)["metrics"] == baseline["metrics"]


def test_bootstrap_all_zero_deltas_stop_at_zero():
    points = [
        {
            "slot_no": i,
            "role": V.VTEACHER_ROLES[i // 64],
            "seed": i + 1,
            "D": 0,
            "z": 1,
            "z0": 0,
        }
        for i in range(192)
    ]
    result = V.vteacher_bootstrap(points)
    assert result["metrics"]["C-A"]["lower_T"] == 0
    assert result["metrics"]["C-A"]["lower_positive"] is False
    assert result["effect_positive"] is False
    assert V.vteacher_gate(
        data_valid=True,
        quota_complete=True,
        readout_infeasible=False,
        lower=result["lower"],
    )["verdict"] == "evidence_insufficient"


def test_bootstrap_all_switched_positive_example():
    points = [
        {
            "slot_no": i,
            "role": V.VTEACHER_ROLES[i // 64],
            "seed": i + 1,
            "D": 1,
            "z": 1,
            "z0": 0,
        }
        for i in range(192)
    ]
    result = V.vteacher_bootstrap(points)
    # T_b = 192（每动作 D=1、全部换招）⇒ 192 / (16 × 192) = 1/16
    assert result["metrics"]["C-A"]["lower_value"] == Fraction(1, 16)
    assert result["metrics"]["C-A"]["lower_positive"] is True
    assert result["metrics"]["C-A"]["lower_pp"] == pytest.approx(6.25)
    assert result["metrics"]["C-B"]["lower_T"] == 0
    assert result["metrics"]["C-C0"]["lower_T"] == 192
    assert result["effect_positive"] is True


def test_bootstrap_fail_closed_on_quota_duplicate_and_bad_seed():
    points = _synthetic_points()
    with pytest.raises(ValueError):
        V.vteacher_bootstrap(points[:-1])
    with pytest.raises(ValueError, match="重复 seed"):
        V.vteacher_bootstrap([*points[:-1], {**points[0], "slot_no": 999}])
    with pytest.raises(ValueError):
        V.vteacher_bootstrap([{**points[0], "seed": "x"}, *points[1:]])


def test_bootstrap_quantile_formula_matches_spec():
    assert V._bootstrap_quantile(list(range(2000)), 1, 40) == Fraction(49 + 39 * 50, 40)
    assert V._bootstrap_quantile(list(range(2000)), 39, 40) == Fraction(
        39 * 1949 + 1950, 40
    )
    assert V._bootstrap_quantile([0] * 2000, 1, 40) == 0
    with pytest.raises(ValueError):
        V._bootstrap_quantile([], 1, 40)
    with pytest.raises(ValueError):
        V._bootstrap_quantile([1, 2], 2, 2)


# ---------------------------------------------------------------------------
# 5. 缓存 / 结果行绑定校验
# ---------------------------------------------------------------------------


def _cache_args(**overrides):
    args = {
        "environment_sha256": "a" * 64,
        "manifest_sha256": "b" * 64,
        "sample_domain": "short",
        "slot_no": 7,
        "seed": 12345,
        "seq": 42,
        "seat": 1,
        "action": '{"kind":"EndPhase"}',
        "index": 0,
        "j": 3,
        "r": None,
        "choices_sha256": None,
    }
    args.update(overrides)
    return args


def test_cache_key_short_and_review_shapes():
    short = V.vteacher_cache_key(**_cache_args())
    assert short["protocol"] == "vteacher-v1"
    assert short["j"] == 3 and short["r"] is None and short["choices_sha256"] is None
    review = V.vteacher_cache_key(
        **_cache_args(
            sample_domain="review",
            j=None,
            r=500,
            choices_sha256="c" * 64,
        )
    )
    assert review["r"] == 500 and review["j"] is None and review["choices_sha256"] == "c" * 64
    # 非法组合 / 越界 / 假整数 fail-closed
    with pytest.raises(ValueError):
        V.vteacher_cache_key(**_cache_args(sample_domain="test"))
    with pytest.raises(ValueError):
        V.vteacher_cache_key(**_cache_args(j=8))
    with pytest.raises(ValueError):
        V.vteacher_cache_key(**_cache_args(r=1))
    with pytest.raises(ValueError):
        V.vteacher_cache_key(**_cache_args(index=True))
    with pytest.raises(ValueError):
        V.vteacher_cache_key(**_cache_args(seed="12x"))
    with pytest.raises(ValueError):
        V.vteacher_cache_key(**_cache_args(action=""))
    with pytest.raises(ValueError):
        V.vteacher_cache_key(
            **_cache_args(sample_domain="review", j=None, r=499, choices_sha256="c" * 64)
        )
    with pytest.raises(ValueError):
        V.vteacher_cache_key(
            **_cache_args(sample_domain="review", j=None, r=500, choices_sha256="xyz")
        )


def test_cache_matches_requires_every_field_and_rejects_tampering():
    expected = V.vteacher_cache_key(**_cache_args())
    assert V.vteacher_cache_matches(dict(expected), expected) is True
    # seed 整数 ↔ 十进制字符串同值
    assert V.vteacher_cache_matches({**expected, "seed": "12345"}, expected) is True
    # 额外字段不影响匹配
    assert V.vteacher_cache_matches({**expected, "diagnostic": "x"}, expected) is True
    # 任一字段被改 / 缺失 / 类型被换 ⇒ 拒绝
    for key in V.VTEACHER_CACHE_KEYS:
        tampered = dict(expected)
        value = tampered[key]
        if key == "seed":
            tampered[key] = 99999
        elif key == "j":
            tampered[key] = 4
        elif isinstance(value, str):
            tampered[key] = value + "x"
        elif isinstance(value, int):
            tampered[key] = value + 1
        else:
            tampered[key] = "x"
        assert V.vteacher_cache_matches(tampered, expected) is False, key
        missing = dict(expected)
        del missing[key]
        assert V.vteacher_cache_matches(missing, expected) is False, key
    # 假布尔 / 非严格整数
    fake_bool = V.vteacher_cache_key(**_cache_args(sample_domain="review", j=None, r=500, choices_sha256="c" * 64))
    tampered = dict(fake_bool)
    tampered["index"] = "0"
    assert V.vteacher_cache_matches(tampered, fake_bool) is False
    tampered = dict(expected)
    tampered["index"] = 0.0
    assert V.vteacher_cache_matches(tampered, expected) is False
    tampered = dict(expected)
    tampered["seed"] = "0012345"  # 前导零也按十进制整数同值
    assert V.vteacher_cache_matches(tampered, expected) is True
    assert V.vteacher_cache_matches(None, expected) is False  # type: ignore[arg-type]


def test_won_array_problem_rejects_missing_fake_bool_and_wrong_length():
    assert V.vteacher_won_array_problem([True, False] * 8, expected_length=16) is None
    assert V.vteacher_won_array_problem([True] * 15, expected_length=16) == "won_length:15!=16"
    assert V.vteacher_won_array_problem(["false"], expected_length=1) == "won_type:0"
    assert V.vteacher_won_array_problem([0], expected_length=1) == "won_type:0"
    assert V.vteacher_won_array_problem([None], expected_length=1) == "won_missing:0"
    assert V.vteacher_won_array_problem("true", expected_length=1) == "won_not_sequence"


def test_short_rows_problem_accepts_complete_pairs_and_rejects_tampering():
    expected = {1: _expected_point(slot_no=1, seed=123)}
    rows = _short_rows(expected)
    assert V.vteacher_short_rows_problem(rows, expected_points=expected) is None

    # 缺一行
    missing = rows[:-1]
    assert V.vteacher_short_rows_problem(missing, expected_points=expected) == "rows_missing:1"
    # 重复一行
    duplicate = [*rows, dict(rows[0])]
    problem = V.vteacher_short_rows_problem(duplicate, expected_points=expected)
    assert problem is not None and problem.startswith("row_duplicate")
    # 短推演结果契约：不接受 won 代替；缺 kind / u / u0 / 原因；伪造 / 越界概率必须拒绝
    for mutate, prefix in (
        (lambda r: r.update(won=False), "row_won_unexpected"),
        (lambda r: r.pop("kind"), "row_kind_missing"),
        (lambda r: r.pop("u"), "row_u_missing"),
        (lambda r: r.pop("u0"), "row_u0_missing"),
        (lambda r: r.pop("reason"), "row_reason_missing"),
        (lambda r: r.pop("u0_reason"), "row_u0_reason_missing"),
        (lambda r: r.update(kind="other"), "row_kind"),
        (lambda r: r.update(u=True), "row_u_type"),
        (lambda r: r.update(u="0.5"), "row_u_type"),
        (lambda r: r.update(u=1.5), "row_u_range"),
        (lambda r: r.update(u=float("nan")), "row_u_range"),
        (lambda r: r.update(u=None), "row_u_none"),
        (lambda r: r.update(kind="fallback", u=0.5, reason="limit_exceeded"), "row_u_unexpected"),
        (lambda r: r.update(kind="fallback", u=None, reason="not_a_reason"), "row_reason"),
        (lambda r: r.update(kind="fallback", u=None, reason="limit_exceeded", u0=None), "row_u0_reason_missing"),
        (lambda r: r.update(kind="terminal", u=0.5, u0=0.5), "row_terminal_value"),
        (lambda r: r.update(kind="terminal", u=1.0, u0=0.0, reason=None, u0_reason=None), "row_terminal_u0_mismatch"),
        (lambda r: r.update(kind="terminal", u=1.0, u0=1.0, reason="limit_exceeded"), "row_terminal_reason"),
        (lambda r: r.update(kind="fallback", u=None, u0=0.4, reason="legal_draw", u0_reason=None), "row_legal_draw_inconsistent"),
        (lambda r: r.update(kind="fallback", u=None, u0=None, reason="legal_draw", u0_reason="root_actor_dead"), "row_legal_draw_inconsistent"),
        (lambda r: r.update(kind="fallback", u=None, u0=None, reason="root_actor_dead", u0_reason="root_actor_dead", root_actor_dead=False), "row_root_actor_dead_inconsistent"),
        (lambda r: r.update(kind="terminal", u=1.0, u0=1.0, reason=None, u0_reason=None, root_actor_dead=True), "row_root_actor_dead_inconsistent"),
        (lambda r: r.update(index=True), "row_index"),
        (lambda r: r.update(j=1.0), "row_j_type"),
        (lambda r: r.update(seq="10"), "row_seq_type"),
    ):
        tampered = copy.deepcopy(rows)
        mutate(tampered[0])
        problem = V.vteacher_short_rows_problem(tampered, expected_points=expected)
        assert problem is not None and problem.startswith(prefix), problem
    # 合法终局 / 合法平局 / root_actor_dead 行应通过
    for updates in (
        {"kind": "terminal", "u": 1.0, "u0": 1.0, "reason": None, "u0_reason": None},
        {"kind": "terminal", "u": 0.0, "u0": 0.0, "reason": None, "u0_reason": None},
        {"kind": "fallback", "u": None, "u0": None, "reason": "legal_draw", "u0_reason": "legal_draw"},
        {"kind": "fallback", "u": None, "u0": 0.4, "reason": "limit_exceeded", "u0_reason": None},
        {"kind": "fallback", "u": None, "u0": None, "reason": "root_actor_dead", "u0_reason": "root_actor_dead", "root_actor_dead": True},
        {"kind": "boundary", "u": 0.7, "u0": None, "reason": None, "u0_reason": "v_readout_error"},
    ):
        tampered = copy.deepcopy(rows)
        tampered[0].update(updates)
        assert V.vteacher_short_rows_problem(tampered, expected_points=expected) is None, updates
    # root_actor_dead 标记与结果矛盾必须拒绝
    tampered = copy.deepcopy(rows)
    tampered[0].update({"kind": "boundary", "root_actor_dead": True})
    problem = V.vteacher_short_rows_problem(tampered, expected_points=expected)
    assert problem is not None and problem.startswith("row_root_actor_dead_inconsistent"), problem
    # 动作 / 下标 / seed 错配 / 多出 r
    for mutate, prefix in (
        (lambda r: r.update(action="{\"kind\":\"Pass\"}"), "row_action"),
        (lambda r: r.update(index=1), "row_index"),
        (lambda r: r.update(seed=124), "row_seed"),
        (lambda r: r.update(r=500), "row_r_unexpected"),
        (lambda r: r.update(slot="other"), "row_action_slot"),
        (lambda r: r.update(slot_no=2), "row_slot_unknown"),
    ):
        tampered = copy.deepcopy(rows)
        mutate(tampered[0])
        problem = V.vteacher_short_rows_problem(tampered, expected_points=expected)
        assert problem is not None and problem.startswith(prefix), problem


def test_review_rows_problem_accepts_complete_pairs_and_rejects_tampering():
    expected = {5: _expected_point(slot_no=5, seed=987, seq=31, seat=2)}
    rows = _review_rows(expected)
    assert len(rows) == 2 * 16
    assert V.vteacher_review_rows_problem(rows, expected_points=expected) is None
    assert V.vteacher_review_rows_problem(rows[:-1], expected_points=expected) == "rows_missing:1"
    tampered = copy.deepcopy(rows)
    tampered[0]["r"] = 499
    problem = V.vteacher_review_rows_problem(tampered, expected_points=expected)
    assert problem is not None and problem.startswith("row_r_value")
    tampered = copy.deepcopy(rows)
    tampered[0]["j"] = 0
    problem = V.vteacher_review_rows_problem(tampered, expected_points=expected)
    assert problem is not None and problem.startswith("row_j_unexpected")
    tampered = copy.deepcopy(rows)
    tampered[0]["won"] = 1
    problem = V.vteacher_review_rows_problem(tampered, expected_points=expected)
    assert problem is not None and problem.startswith("row_won_type")
    # 复核结果契约：缺 won / outcome / 平局语义矛盾 / 假布尔 / 伪造都必须拒绝
    for mutate, prefix in (
        (lambda r: r.pop("won"), "row_won_missing"),
        (lambda r: r.pop("outcome"), "row_outcome_missing"),
        (lambda r: r.pop("draw_reason"), "row_draw_reason_missing"),
        (lambda r: r.update(outcome="other"), "row_outcome"),
        (lambda r: r.update(won="false"), "row_won_type"),
        (lambda r: r.update(won=0), "row_won_type"),
        (lambda r: r.update(won=False, outcome="draw"), "row_winner_outcome"),
        (lambda r: r.update(won=None, outcome="winner"), "row_draw_outcome"),
        (lambda r: r.update(won=True, draw_reason="round_limit"), "row_draw_reason_winner"),
        (lambda r: r.update(won=None, outcome="draw", draw_reason=""), "row_draw_reason_type"),
    ):
        tampered = copy.deepcopy(rows)
        mutate(tampered[0])
        problem = V.vteacher_review_rows_problem(tampered, expected_points=expected)
        assert problem is not None and problem.startswith(prefix), problem
    # 缺 outcome、只给 won=False 的伪造复核行必须拒绝（不能靠 won 单字段过关）
    fake = copy.deepcopy(rows)
    fake[0].pop("outcome")
    assert V.vteacher_review_rows_problem(fake, expected_points=expected) is not None
    # 合法平局：won=None 且 outcome="draw" 应接受；平局原因可空。
    draw = copy.deepcopy(rows)
    for row in draw:
        if row["r"] == 500:
            row.update(won=None, outcome="draw", draw_reason="round_limit")
    assert V.vteacher_review_rows_problem(draw, expected_points=expected) is None


# ---------------------------------------------------------------------------
# 6. 纯函数性：不依赖进程 hash 种子 / 不读文件
# ---------------------------------------------------------------------------


def test_pure_functions_are_cross_process_deterministic():
    script = (
        "import sys; sys.path.insert(0, 'tools');"
        "from sgs_train import vteacher as V;"
        "print(V.vteacher_research_seed('hidden', 3, 4), V.vteacher_hash('match', 1, 2),"
        "V.vteacher_review_continuation_seed(7, 8, 500))"
    )
    outputs = set()
    for seed_value in ("0", "1", "12345"):
        env = {"PYTHONHASHSEED": seed_value}
        completed = subprocess.run(
            [sys.executable, "-c", script],
            cwd=ROOT,
            env={**__import__("os").environ, **env},
            capture_output=True,
            text=True,
            check=True,
        )
        outputs.add(completed.stdout.strip())
    assert len(outputs) == 1


# ---------------------------------------------------------------------------
# 7. 观测点夹具：自然回合 / 额外回合 / 翻面跳过 / 濒死 / 阵亡 / 收尾钩子 / 回合边界
# ---------------------------------------------------------------------------


_PACK_108 = load_content_pack(deck_profile="standard_108")
_DODGE = cards_of_type(_PACK_108, "dodge")
_SLASH = cards_of_type(_PACK_108, "slash")
_PEACH = cards_of_type(_PACK_108, "peach")
_DUEL = cards_of_type(_PACK_108, "duel")
_DISM = cards_of_type(_PACK_108, "dismantlement")
_ALLY, _ENEMY = Identity.ALLY, Identity.ENEMY


def _pve3_rule(*, principal: int = 0, identities: tuple[Identity, ...] = (_ALLY, _ALLY, _ENEMY)) -> RuleConfig:
    return RuleConfig(
        player_count=3,
        mode=Mode.PVE,
        first_seat=0,
        pve=PveConfig(
            identities=identities,
            principal=principal,
            victory=PveVictory(kind=PveVictoryKind.ROUT),
        ),
    )


def _no_identity_rule(count: int = 2) -> RuleConfig:
    return RuleConfig(player_count=count, mode=Mode.NO_IDENTITY)


def _reveal(state: object) -> object:
    for player in state.players:  # type: ignore[attr-defined]
        player.identity_visible = True
    return state


def _find_action(query: object, predicate: object) -> object | None:
    for action in query.legal_actions:  # type: ignore[attr-defined]
        if predicate(action):  # type: ignore[operator]
            return action
    return None


class _Scripted:
    """按 handler 应答；handler 返回 None 时回落到 PassPlayer。"""

    def __init__(self, handler: object | None = None) -> None:
        self._handler = handler
        self._fallback = PassPlayer()
        self.queries: list[object] = []

    def respond(self, query: object) -> object:
        self.queries.append(query)
        if self._handler is not None:
            action = self._handler(query)  # type: ignore[operator]
            if action is not None:
                return action
        return self._fallback.respond(query)


def _park(engine: Engine, players: list[object], predicate: object, *, limit: int = 20000) -> object:
    calls = [0]

    def stop() -> bool:
        calls[0] += 1
        if calls[0] > limit:
            raise RuntimeError("park limit reached")
        return engine.pending is not None and predicate(engine.pending)  # type: ignore[operator]

    engine.run(players, stop_when=stop)
    return engine.pending


def _park_play(engine: Engine, players: list[object], seat: int = 0) -> object:
    return _park(
        engine,
        players,
        lambda query: str(query.kind) == "PLAY_PHASE" and int(query.actor) == seat,
    )


class _CountingPlayer:
    def __init__(self, inner: object, counter: list[int]) -> None:
        self._inner = inner
        self._counter = counter

    def respond(self, query: object) -> object:
        self._counter[0] += 1
        return self._inner.respond(query)  # type: ignore[attr-defined]


def _observe_injected(
    engine: Engine,
    action: object,
    players: list[object],
    *,
    step_limit: int | None = None,
    ask_limit: int | None = None,
) -> tuple[V.VTeacherTurnEndObserver, int, int]:
    """注入 action，装观测器跑到收尾；返回 (observer, 命中次数, root_turn_seq)。"""
    root_turn_seq = int(engine.state.turn_seq)
    engine.submit(action)
    asks = [0]
    wrapped = [_CountingPlayer(player, asks) for player in players]
    observer = V.VTeacherTurnEndObserver(
        engine,
        root_turn_seq=root_turn_seq,
        step_limit=step_limit,
        ask_limit=ask_limit,
        ask_count=lambda: asks[0],
    )
    hits = [0]

    def stop() -> bool:
        result = observer()
        if observer.hit:
            hits[0] += 1
        return result

    engine.run(wrapped, stop_when=stop)
    return observer, hits[0], root_turn_seq


def _two_player_engine(*, extra_turns: tuple[int, ...] = (), seed: int = 1) -> Engine:
    state = build_state(
        pack=_PACK_108,
        seats=[SeatSpec(hand=(_DODGE[0],)), SeatSpec(hand=(_DODGE[1],))],
        deck=deck_excluding(_PACK_108, _DODGE[0], _DODGE[1]),
        turn_seat=0,
        rule_config=_no_identity_rule(),
    )
    engine = Engine.from_state(state, seed=seed)
    if extra_turns:
        engine.state.extra_turns.extend(extra_turns)
    return engine


def test_observer_natural_turn_hits_once_and_is_clean() -> None:
    engine = _two_player_engine()
    players: list[object] = [PassPlayer(), PassPlayer()]
    _park_play(engine, players, 0)
    end = _find_action(engine.pending, lambda action: isinstance(action, EndPhase))
    assert end is not None
    observer, hits, root_turn_seq = _observe_injected(engine, end, players)
    assert observer.hit and hits == 1
    assert not observer.dirty and observer.limit_kind is None
    assert V.vteacher_idle_problems(engine) == []
    assert V.vteacher_at_turn_end(engine, root_turn_seq=root_turn_seq)
    flags = V.vteacher_boundary_flags(
        engine,
        root_turn_seq=root_turn_seq,
        root_round=1,
        root_turn_extra=False,
        root_seat=0,
    )
    assert flags["root_actor_alive"] is True
    assert flags["next_turn_extra"] is False
    assert flags["round_boundary"] is False
    assert flags["turn_seat"] == 1
    assert flags["alive_seats"] == [0, 1]


def test_observer_extra_turn_botu() -> None:
    import test_hero_extra_turn as extra_turn

    engine, driver = extra_turn._botu_engine(top_up=False)
    players: list[object] = [driver, PassPlayer()]
    _park_play(engine, players, 0)
    end = _find_action(engine.pending, lambda action: isinstance(action, EndPhase))
    assert end is not None
    observer, hits, root_turn_seq = _observe_injected(engine, end, players)
    assert observer.hit and hits == 1 and not observer.dirty
    flags = V.vteacher_boundary_flags(
        engine,
        root_turn_seq=root_turn_seq,
        root_round=1,
        root_turn_extra=False,
        root_seat=0,
    )
    # 一次额外回合被 _advance_turn 弹出：下一回合仍是原行动者、额外回合、队里无剩余。
    assert flags["next_turn_extra"] is True
    assert flags["extra_turns_pending"] == 0
    assert engine.state.turn_seat == 0
    assert engine.state.turn_extra is True
    assert engine.state.next_seat == 1


def test_observer_consecutive_extra_turns() -> None:
    engine = _two_player_engine(extra_turns=(0, 0), seed=3)
    players: list[object] = [PassPlayer(), PassPlayer()]
    _park_play(engine, players, 0)
    flags_list: list[dict[str, object]] = []
    hits_list: list[int] = []
    for index in range(3):
        end = _find_action(engine.pending, lambda action: isinstance(action, EndPhase))
        assert end is not None
        observer, hits, root_turn_seq = _observe_injected(engine, end, players)
        assert observer.hit
        hits_list.append(hits)
        flags_list.append(
            V.vteacher_boundary_flags(
                engine,
                root_turn_seq=root_turn_seq,
                root_round=1,
                root_turn_extra=False,
                root_seat=0,
            )
        )
        if index < 2:
            _park_play(engine, players, 0)
    assert hits_list == [1, 1, 1]
    assert flags_list[0]["next_turn_extra"] is True
    assert flags_list[0]["extra_turns_pending"] == 1
    assert flags_list[1]["next_turn_extra"] is True
    assert flags_list[1]["extra_turns_pending"] == 0
    assert flags_list[2]["next_turn_extra"] is False
    assert engine.state.turn_seat == 1


def test_observer_flip_skip_hits_after_skipped_turn() -> None:
    state = build_state(
        pack=_PACK_108,
        seats=[SeatSpec(hand=(_DODGE[0],)), SeatSpec(hand=(_DODGE[1],))],
        deck=deck_excluding(_PACK_108, _DODGE[0], _DODGE[1]),
        turn_seat=0,
        rule_config=_no_identity_rule(),
    )
    engine = Engine.from_state(state, seed=1)
    engine.set_flipped(None, 0, True)
    # 先让出牌阶段开始前的 dispatched 步骤走完（此时 _turn_pc 离开 0），再装观测器。
    for _ in range(10):
        engine._step()
        if engine._started and engine._turn_pc != 0:
            break
    assert engine._turn_pc != 0
    observer = V.VTeacherTurnEndObserver(engine, root_turn_seq=int(engine.state.turn_seq))
    hits = [0]

    def stop() -> bool:
        result = observer()
        if observer.hit:
            hits[0] += 1
        return result

    engine.run([PassPlayer(), PassPlayer()], stop_when=stop)
    assert observer.hit and hits[0] == 1 and not observer.dirty
    assert engine.state.turn_seq == 0
    assert engine.state.turn_seat == 1
    flags = V.vteacher_boundary_flags(
        engine,
        root_turn_seq=0,
        root_round=1,
        root_turn_extra=False,
        root_seat=0,
    )
    assert flags["round_boundary"] is False
    assert flags["root_actor_alive"] is True


def test_observer_near_death_rescued_in_turn() -> None:
    state = _reveal(
        build_state(
            pack=_PACK_108,
            seats=[
                SeatSpec(hp=3, hand=(_SLASH[0], _PEACH[0])),
                SeatSpec(hp=4, hand=(_DODGE[0],)),
                SeatSpec(hp=1, hand=()),
            ],
            deck=deck_excluding(_PACK_108, _SLASH[0], _PEACH[0], _DODGE[0]),
            turn_seat=0,
            rule_config=_pve3_rule(),
        )
    )
    engine = Engine.from_state(state, seed=11)

    def handler(query: object) -> object | None:
        if str(query.kind) == "RESPOND" and int(query.target) == 2:  # type: ignore[attr-defined]
            return _find_action(query, lambda action: isinstance(action, Pass))
        if str(query.kind) == "PEACH":
            return _find_action(
                query,
                lambda action: isinstance(action, UseCard) and action.card.card_id == _PEACH[0],
            )
        return None

    seat0 = _Scripted(handler)
    players: list[object] = [seat0, PassPlayer(), PassPlayer()]
    _park_play(engine, players, 0)
    action = _find_action(
        engine.pending,
        lambda action: isinstance(action, UseCard)
        and action.card.card_id == _SLASH[0]
        and 2 in action.targets,
    )
    assert action is not None
    observer, hits, _ = _observe_injected(engine, action, players)
    assert observer.hit and hits == 1 and not observer.dirty
    assert not engine.finished
    assert engine.state.player(0).alive is True
    assert any(str(query.kind) == "PEACH" for query in seat0.queries)
    flags = V.vteacher_boundary_flags(
        engine,
        root_turn_seq=1,
        root_round=1,
        root_turn_extra=False,
        root_seat=0,
    )
    assert flags["root_actor_alive"] is True


def test_observer_actor_death_in_turn() -> None:
    state = _reveal(
        build_state(
            pack=_PACK_108,
            seats=[
                SeatSpec(hp=1, hand=(_DUEL[0],)),
                SeatSpec(hp=4, hand=(_SLASH[0],)),
                SeatSpec(hp=4, hand=()),
            ],
            deck=deck_excluding(_PACK_108, _DUEL[0], _SLASH[0]),
            turn_seat=0,
            rule_config=_pve3_rule(principal=1),
        )
    )
    engine = Engine.from_state(state, seed=1)

    def handler0(query: object) -> object | None:
        if str(query.kind) == "PLAY_PHASE":
            return _find_action(
                query,
                lambda action: isinstance(action, UseCard)
                and action.card.card_id == _DUEL[0]
                and 1 in action.targets,
            )
        if str(query.kind) == "RESPOND":
            return _find_action(query, lambda action: isinstance(action, Pass))
        return None

    def handler1(query: object) -> object | None:
        if str(query.kind) == "RESPOND":
            return _find_action(
                query,
                lambda action: getattr(action, "kind", None) == "PlayCard"
                and getattr(getattr(action, "card", None), "type", None) == "slash",
            )
        if str(query.kind) == "RESPOND":
            return _find_action(query, lambda action: isinstance(action, Pass))
        return None

    seat0 = _Scripted(handler0)
    seat1 = _Scripted(handler1)
    players: list[object] = [seat0, seat1, PassPlayer()]
    _park_play(engine, players, 0)
    action = _find_action(
        engine.pending,
        lambda action: isinstance(action, UseCard)
        and action.card.card_id == _DUEL[0]
        and 1 in action.targets,
    )
    assert action is not None
    observer, hits, _ = _observe_injected(engine, action, players)
    assert observer.hit and hits == 1 and not observer.dirty
    assert not engine.finished
    assert engine.state.player(0).alive is False
    flags = V.vteacher_boundary_flags(
        engine,
        root_turn_seq=1,
        root_round=1,
        root_turn_extra=False,
        root_seat=0,
    )
    assert flags["root_actor_alive"] is False


def test_observer_wrapup_hook_qingjian() -> None:
    dism = _DISM[0]
    victim_hand = tuple(card for card in range(len(_PACK_108.deck.cards)) if card != dism)[:2]
    state = build_state(
        pack=_PACK_108,
        seats=[
            SeatSpec(hand=(dism,)),
            SeatSpec(hero="jie_luxun", hp=3, hp_max=3, hand=victim_hand),
        ],
        deck=deck_excluding(_PACK_108, dism, *victim_hand),
        turn_seat=0,
        rule_config=_no_identity_rule(),
    )
    state.player(1).granted_skills.append("hero.jie_xiahoudun.qingjian")
    engine = Engine.from_state(state, seed=7)

    def handler(query: object) -> object | None:
        if str(query.kind) == "SKILL_ACTIVATION":
            if getattr(query, "skill_id", None) == "hero.jie_luxun.qianxun":
                return _find_action(
                    query,
                    lambda action: isinstance(action, ActivateSkill)
                    and action.skill_id == "hero.jie_luxun.qianxun",
                )
            return _find_action(query, lambda action: isinstance(action, Pass))
        return None

    seat1 = _Scripted(handler)
    players: list[object] = [PassPlayer(), seat1]
    _park_play(engine, players, 0)
    action = _find_action(
        engine.pending,
        lambda action: isinstance(action, UseCard) and action.card.card_id == dism,
    )
    assert action is not None
    observer, hits, _ = _observe_injected(engine, action, players)
    assert observer.hit and hits == 1 and not observer.dirty
    # 收尾钩子（清俭）在回合收尾期间发过问；观测点仍在所有挂起清空后才命中。
    assert V.vteacher_idle_problems(engine) == []
    assert any(
        str(query.kind) in ("SKILL_ACTIVATION", "CHOOSE") for query in seat1.queries
    )


def test_observer_round_boundary_and_direct_terminal() -> None:
    # ROUND_START 待派发：锋·于禁【定乱】在回合结束后触发，下一回合开始前挂起。
    state = _reveal(
        build_state(
            pack=_PACK_108,
            seats=[SeatSpec(hero="feng_yujin", hand=(_SLASH[0],)), SeatSpec(hand=(_DODGE[0],))],
            deck=deck_excluding(_PACK_108, _SLASH[0], _DODGE[0]),
            turn_seat=0,
            rule_config=_no_identity_rule(),
        )
    )
    engine = Engine.from_state(state, seed=37)
    players: list[object] = [PassPlayer(), PassPlayer()]
    _park(engine, players, lambda query: str(query.kind) == "PLAY_PHASE" and int(query.actor) == 1)
    end = _find_action(engine.pending, lambda action: isinstance(action, EndPhase))
    assert end is not None
    observer, hits, root_turn_seq = _observe_injected(engine, end, players)
    assert observer.hit and hits == 1
    flags = V.vteacher_boundary_flags(
        engine,
        root_turn_seq=root_turn_seq,
        root_round=1,
        root_turn_extra=False,
        root_seat=1,
    )
    assert flags["round_boundary"] is True
    assert engine._round_start_pending is True

    # 直接终局：击杀最后敌人 ⇒ observer 不命中，由调用方按 terminal 处理。
    state = _reveal(
        build_state(
            pack=_PACK_108,
            seats=[SeatSpec(hp=4, hand=(_SLASH[0],)), SeatSpec(hp=4, hand=(_DODGE[0],)), SeatSpec(hp=1, hand=())],
            deck=deck_excluding(_PACK_108, _SLASH[0], _DODGE[0]),
            turn_seat=0,
            rule_config=_pve3_rule(),
        )
    )
    engine = Engine.from_state(state, seed=1)
    players = [PassPlayer(), PassPlayer(), PassPlayer()]
    _park_play(engine, players, 0)
    action = _find_action(
        engine.pending,
        lambda action: isinstance(action, UseCard)
        and action.card.card_id == _SLASH[0]
        and 2 in action.targets,
    )
    assert action is not None
    observer, hits, _ = _observe_injected(engine, action, players)
    assert not observer.hit and hits == 0 and not observer.dirty
    assert engine.finished is True
    outcome = V.vteacher_terminal_outcome(
        engine.pending_outcome, root_side="ally", seats_by_side={"ally": (0, 1), "enemy": (2,)}
    )
    assert outcome["kind"] == "terminal" and outcome["won"] is True


def test_observer_round_limit_draw_not_a_turn_end() -> None:
    import test_round_limit as round_limit

    engine = round_limit._round_limit_engine(round_no=round_limit.ROUND_LIMIT)
    players: list[object] = [PassPlayer(), PassPlayer()]
    _park(
        engine,
        players,
        lambda query: str(query.kind) == "PLAY_PHASE" and int(query.actor) == 1,
    )
    end = _find_action(engine.pending, lambda action: isinstance(action, EndPhase))
    assert end is not None
    root_turn_seq = int(engine.state.turn_seq)
    engine.submit(end)
    observer = V.VTeacherTurnEndObserver(engine, root_turn_seq=root_turn_seq)
    engine.run(players, stop_when=observer)
    assert engine.finished is True
    assert not observer.hit and not observer.dirty
    assert engine.pending_outcome is not None
    assert engine.pending_outcome.result == "draw"
    assert engine.pending_outcome.reason == "round_limit"
    assert V.vteacher_at_turn_end(engine, root_turn_seq=root_turn_seq) is False


def test_observer_step_and_ask_limits() -> None:
    # step_limit=1：注入后第一步数就超限（未到收尾）。
    state = _reveal(
        build_state(
            pack=_PACK_108,
            seats=[SeatSpec(hp=3, hand=(_SLASH[0], _PEACH[0])), SeatSpec(hp=4, hand=(_DODGE[0],)), SeatSpec(hp=1, hand=())],
            deck=deck_excluding(_PACK_108, _SLASH[0], _PEACH[0], _DODGE[0]),
            turn_seat=0,
            rule_config=_pve3_rule(),
        )
    )
    engine = Engine.from_state(state, seed=11)
    seat0 = _Scripted(
        lambda query: _find_action(query, lambda action: isinstance(action, Pass))
        if str(query.kind) == "PEACH"
        else None
    )
    players: list[object] = [seat0, PassPlayer(), PassPlayer()]
    _park_play(engine, players, 0)
    action = _find_action(
        engine.pending,
        lambda action: isinstance(action, UseCard)
        and action.card.card_id == _SLASH[0]
        and 2 in action.targets,
    )
    assert action is not None
    observer, hits, _ = _observe_injected(engine, action, players, step_limit=1)
    assert not observer.hit and hits == 0
    assert observer.limit_kind == "steps"
    assert not observer.dirty

    # ask_limit=0：第一处发问（PEACH）就超限。
    state = _reveal(
        build_state(
            pack=_PACK_108,
            seats=[SeatSpec(hp=3, hand=(_SLASH[0], _PEACH[0])), SeatSpec(hp=4, hand=(_DODGE[0],)), SeatSpec(hp=1, hand=())],
            deck=deck_excluding(_PACK_108, _SLASH[0], _PEACH[0], _DODGE[0]),
            turn_seat=0,
            rule_config=_pve3_rule(),
        )
    )
    engine = Engine.from_state(state, seed=11)
    players = [PassPlayer(), PassPlayer(), PassPlayer()]
    _park_play(engine, players, 0)
    action = _find_action(
        engine.pending,
        lambda action: isinstance(action, UseCard)
        and action.card.card_id == _SLASH[0]
        and 2 in action.targets,
    )
    assert action is not None
    observer, hits, _ = _observe_injected(engine, action, players, ask_limit=0)
    assert not observer.hit and hits == 0
    assert observer.limit_kind == "asks"


def test_stop_when_always_false_is_byte_identical() -> None:
    from ai_eval.doudizhu import doudizhu_spec
    from ai_eval.versions import load_version

    seed = 75138106322099997
    player_class = load_version("ai-v16").player_class

    def run(stop_when: object) -> Engine:
        spec = doudizhu_spec(seed)
        engine = Engine.new_game(
            seed=spec.seed,
            rule_config=spec.rule_config,
            pack=V._doudizhu_pack(),
            heroes=spec.heroes,
            hero_pool=spec.hero_pool,
            journal=True,
        )
        engine.run(
            [player_class(ai_stream(seed, seat)) for seat in range(3)],
            stop_when=stop_when,  # type: ignore[arg-type]
        )
        return engine

    straight = run(None)
    halt_driven = run(lambda: False)
    assert straight.finished and halt_driven.finished
    assert dump_journal(straight.records) == dump_journal(halt_driven.records)
    assert straight.pending_outcome == halt_driven.pending_outcome
    for name in ("_shuffle", "_select", "_hero_cards", "_deck_search", "_random_discard", "_random_skill"):
        left = getattr(straight, name)
        right = getattr(halt_driven, name)
        assert (left is None) == (right is None)
        if left is not None:
            assert left._random.getstate() == right._random.getstate()


# ---------------------------------------------------------------------------
# 8. 隐藏面：计划 / 采样 / 写回同步 / 排除 / 审计 / 研究流
# ---------------------------------------------------------------------------

_POINT0 = {
    "seed": 12974738668536216847,
    "seq": 397,
    "seat": 0,
    "role": "landlord",
    "candidates": [
        '{"answers_seq":397,"kind":"EndPhase"}',
        '{"answers_seq":397,"choices":["seat:2"],"kind":"ActivateSkill","picks":[57],"skill_id":"hero.daqiao.guose"}',
    ],
}
_POINT0["actual"] = _POINT0["candidates"][1]
_POINT0["challenge"] = _POINT0["candidates"][0]
_POINT4 = {
    "seed": 12740518356225023410,
    "seq": 166,
    "seat": 0,
    "candidates": [
        '{"answers_seq":166,"card":{"attack_range":null,"card_id":14,"color":"red","name":"桃","rank":8,"slot":null,"suit":"heart","type":"peach","virtual_sources":[]},"kind":"UseCard","targets":[0]}',
        '{"answers_seq":166,"kind":"EndPhase"}',
        '{"answers_seq":166,"choices":["seat:1"],"kind":"ActivateSkill","picks":[],"skill_id":"hero.shen_ganning.poxi"}',
    ],
}
_POINT4["actual"] = _POINT4["candidates"][0]
_POINT4["challenge"] = _POINT4["candidates"][1]
_POINT5 = {"seed": 9172080785019915029, "seq": 780, "seat": 0}
_SHEJIAN_POINT = {"seed": 81998881812789566, "seq": 21, "seat": 2}


def _replay_fixture(
    seed: int, seq: int, seat: int, **_ignored: object
) -> tuple[dict[str, object], object]:
    prefix = V.vteacher_replay_prefix(seed=seed, seq=seq, seat=seat)
    engine = prefix["engine"]
    view = project(engine.state, seat, concealed_processing=engine.processing_concealed)  # type: ignore[attr-defined]
    return prefix, view


def test_hidden_plan_and_sampling_are_view_only() -> None:
    prefix, view = _replay_fixture(**_POINT0)
    engine = prefix["engine"]
    plan = V.vteacher_hidden_plan(view, pack_card_count=len(V._doudizhu_pack().deck.cards))
    known = V.vteacher_known_card_ids(view)
    assert set(plan["unknown"]) == set(range(160)) - set(known)
    assert len(plan["slots"]) == len(plan["unknown"]) == 160 - len(known)
    sample = V.vteacher_sample_hidden(plan, slot_no=0, j=0)
    assert sorted(sample) == plan["unknown"]
    assert sample == V.vteacher_sample_hidden(plan, slot_no=0, j=0)
    assert sample != V.vteacher_sample_hidden(plan, slot_no=0, j=1)
    assert sample != V.vteacher_sample_hidden(plan, slot_no=1, j=0)
    # 老师采样只看根视角（+ 公开事实）；把真实隐藏区换成另一排列，根视角不变 ⇒ 计划 / 采样不变。
    V.vteacher_apply_hidden(engine, plan, list(reversed(plan["unknown"])), view=view)
    view_after = project(engine.state, 0, concealed_processing=engine.processing_concealed)  # type: ignore[attr-defined]
    assert V.vteacher_view_snapshot(view_after) == V.vteacher_view_snapshot(view)
    assert V.vteacher_known_card_ids(view_after) == known
    plan_after = V.vteacher_hidden_plan(view_after, pack_card_count=160)
    assert plan_after["unknown"] == plan["unknown"]
    assert plan_after["slots"] == plan["slots"]
    assert V.vteacher_sample_hidden(plan_after, slot_no=0, j=0) == sample
    assert not (set(sample) & set(known))


def test_hidden_sync_preserves_view_and_clears_presentation() -> None:
    prefix, view = _replay_fixture(**_POINT5)
    engine = prefix["engine"]
    query = prefix["query"]
    safety = V.vteacher_hidden_safety(
        engine, query, view, prior_arranged=prefix["prior_arranged"]
    )
    assert safety["ok"] and safety["plan"] is not None
    plan = safety["plan"]
    sample = V.vteacher_sample_hidden(plan, slot_no=0, j=0)
    info = V.vteacher_hidden_sync(engine, plan, sample, view=view)
    assert info["mapping_size"] > 0
    assert info["cleared_presentation"] is True
    view_after = project(engine.state, 0, concealed_processing=engine.processing_concealed)  # type: ignore[attr-defined]
    assert V.vteacher_view_snapshot(view_after) == V.vteacher_view_snapshot(view)
    assert engine._activation_frame is None
    assert not engine._stage_causes
    assert not engine._stage_cause_by_card
    assert not engine._hand_swap_cards
    assert V._slot_card_ids(engine, plan) == list(sample)
    rebuilt = engine._build_query(QueryKind.PLAY_PHASE, 0, query.timing, int(query.seq))
    assert V.vteacher_view_snapshot(rebuilt.view) == V.vteacher_view_snapshot(view)
    audit = V.vteacher_state_hidden_audit(engine, view, plan, after_sync=True)
    assert audit["reasons"] == []


def test_hidden_safety_excludes_known_history_point() -> None:
    prefix, view = _replay_fixture(**_POINT4)
    safety = V.vteacher_hidden_safety(
        prefix["engine"],
        prefix["query"],
        view,
        prior_arranged=prefix["prior_arranged"],
    )
    assert safety["ok"] is False
    assert "known_face_in_hidden_zone" in safety["reasons"]
    assert safety["audit"].get("known_history_in_hidden", 0) >= 1


def _fresh_point0() -> tuple[dict[str, object], object, object, object]:
    prefix, view = _replay_fixture(**_POINT0)
    engine = prefix["engine"]
    query = prefix["query"]
    plan = V.vteacher_hidden_plan(view, pack_card_count=160)
    return prefix, view, engine, query, plan  # type: ignore[return-value]


def test_hidden_plan_view_exclusions() -> None:
    _prefix, view, _engine, _query, _plan = _fresh_point0()
    from sgs_train.vteacher import VTeacherHiddenExclusion

    with pytest.raises(VTeacherHiddenExclusion) as processing:
        V.vteacher_hidden_plan(
            view.model_copy(update={"processing_concealed": (view.discard[0].card_id,)}),
            pack_card_count=160,
        )
    assert processing.value.reason == "processing_concealed"
    with pytest.raises(VTeacherHiddenExclusion) as borrowed:
        V.vteacher_hidden_plan(
            view.model_copy(update={"borrowed_hand": (view.self_hand[0],)}),
            pack_card_count=160,
        )
    assert borrowed.value.reason == "borrowed_hand"
    players = list(view.players)
    players[1] = players[1].model_copy(
        update={"hero_zone_count": int(players[1].hero_zone_count) + 1}
    )
    with pytest.raises(VTeacherHiddenExclusion) as hero:
        V.vteacher_hidden_plan(
            view.model_copy(update={"players": tuple(players)}), pack_card_count=160
        )
    assert hero.value.reason == "hidden_hero_zone"


def test_hidden_safety_top_dependency_reasons() -> None:
    prefix, view, engine, query, _plan = _fresh_point0()
    old = V.vteacher_hidden_safety(
        engine, query, view, prior_arranged=True
    )
    assert old["ok"] is False and old["reason"] == "deck_arrange_known_top"
    revealed_query = query.model_copy(update={"revealed": (view.self_hand[0],)})
    revealed = V.vteacher_hidden_safety(engine, revealed_query, view, prior_arranged=False)
    assert revealed["ok"] is False and revealed["reason"] == "revealed_top_or_unclassified"
    rejudge_query = query.model_copy(update={"cause": WindowCause.REJUDGE})
    rejudge = V.vteacher_hidden_safety(engine, rejudge_query, view, prior_arranged=False)
    assert rejudge["ok"] is False and rejudge["reason"] == "rejudge_deck_top_or_unclassified"


def test_hidden_safety_tag_noncard_and_ledger_exclusions() -> None:
    from sgs_train.vteacher import VTeacherHiddenExclusion

    # 1) PUBLIC_FACE 标签落在未知牌上 ⇒ known_face_in_hidden_zone
    prefix, view, engine, query, plan = _fresh_point0()
    unknown_id = int(plan["unknown"][0])
    engine.state.card_tags[unknown_id] = (
        CardTag(tag_type=CardTagType.PUBLIC_FACE, owner=0, skill_id="test.public"),
    )
    safety = V.vteacher_hidden_safety(engine, query, view, prior_arranged=False)
    assert safety["ok"] is False and "known_face_in_hidden_zone" in safety["reasons"]

    # 2) 非公开标签 ⇒ hidden_card_tag
    prefix, view, engine, query, plan = _fresh_point0()
    engine.state.card_tags[int(plan["unknown"][0])] = (
        CardTag(tag_type=CardTagType.LUOSHEN_HAND, owner=0, skill_id="test.hidden"),
    )
    safety = V.vteacher_hidden_safety(engine, query, view, prior_arranged=False)
    assert safety["ok"] is False and "hidden_card_tag" in safety["reasons"]

    # 3) 非牌隐藏信息（真实姓名 / 化身 / 秘密预测类）⇒ non_card_hidden_info
    prefix, view, engine, query, plan = _fresh_point0()
    engine.state.drawn_true_names = ("guanyu",)
    safety = V.vteacher_hidden_safety(engine, query, view, prior_arranged=False)
    assert safety["ok"] is False and "non_card_hidden_info" in safety["reasons"]

    # 4) 愁醴 / 账本不可重建 ⇒ deck_ledger_not_reconstructible
    prefix, view, engine, query, plan = _fresh_point0()
    engine.state.chouli_injected = True
    safety = V.vteacher_hidden_safety(engine, query, view, prior_arranged=False)
    assert safety["ok"] is False and "deck_ledger_not_reconstructible" in safety["reasons"]
    assert (
        V.vteacher_state_layout_problem(engine, view, pack_card_count=160)
        == "deck_ledger_not_reconstructible"
    )


def test_hidden_shejian_public_top_overlay() -> None:
    prefix, view = _replay_fixture(**_SHEJIAN_POINT)
    engine = prefix["engine"]
    safety = V.vteacher_hidden_safety(
        engine, prefix["query"], view, prior_arranged=prefix["prior_arranged"]
    )
    assert safety["ok"] is True, safety["reasons"]
    overlay = safety["audit"].get("public_top_overlay") or []
    assert overlay, "舌剑公开顶应走 overlay 而不是整询问排除"
    plan = safety["plan"]
    assert plan["extra_deck_top"] == overlay
    top_before = int(engine.state.deck[0])
    assert top_before in set(plan["known"])
    sample = V.vteacher_sample_hidden(plan, slot_no=0, j=0)
    assert top_before not in set(sample)
    V.vteacher_apply_hidden(engine, plan, sample, view=view)
    assert int(engine.state.deck[0]) == top_before
    view_after = project(engine.state, 2, concealed_processing=engine.processing_concealed)  # type: ignore[attr-defined]
    assert V.vteacher_view_snapshot(view_after) == V.vteacher_view_snapshot(view)


def test_research_engine_streams_reset() -> None:
    prefix, _view = _replay_fixture(**_POINT0)
    engine = prefix["engine"]
    seed = 123456789
    V._reset_engine_streams(engine, seed)
    assert engine._seed == seed
    for name in ("_shuffle", "_select"):
        expected = RandomSource(seed).substream(name.strip("_"))
        assert getattr(engine, name)._random.getstate() == expected._random.getstate()
    for name in ("_hero_cards", "_deck_search", "_random_discard", "_random_skill"):
        assert getattr(engine, name) is None
    state_after_first = engine._shuffle._random.getstate()
    V._reset_engine_streams(engine, seed)
    assert engine._shuffle._random.getstate() == state_after_first
    V._reset_engine_streams(engine, seed + 1)
    assert engine._shuffle._random.getstate() != state_after_first


# ---------------------------------------------------------------------------
# 9. 短推演 / 终局复核 driver：边界、回退、上限、复核对
# ---------------------------------------------------------------------------


def test_short_branch_real_hidden_and_sampled() -> None:
    real = V.vteacher_short_branch(
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        action_text=_POINT0["actual"],
        expected_candidates=_POINT0["candidates"],
        action_label="actual",
        role="landlord",
        sample_hidden=False,
    )
    assert real["kind"] == "boundary" and real["reason"] is None
    assert real["boundary_hit"] is True and real["direct_terminal"] is False
    assert real["u"] is not None and real["u0"] == real["root_v"]
    assert real["steps"] > 0 and real["prefix_steps"] > 0
    assert set(real["timings"]) >= {
        "prefix_replay",
        "hidden_safety",
        "hidden_sync",
        "readback",
        "short_rollout",
        "total",
    }
    sampled = V.vteacher_short_branch(
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        action_text=_POINT0["actual"],
        expected_candidates=_POINT0["candidates"],
        action_label="actual",
        role="landlord",
        research_slot_no=0,
        j=0,
        sample_hidden=True,
    )
    assert sampled["kind"] == "boundary" and sampled["reason"] is None
    assert sampled["root_actor_dead"] is False
    assert sampled["u"] is not None and sampled["u0"] == sampled["root_v"]
    assert sampled["timings"]["hidden_safety"] >= 0.0
    assert sampled["timings"]["hidden_sync"] >= 0.0


def test_short_branch_limits_and_hidden_exclusion() -> None:
    from sgs_train.vteacher import VTeacherHiddenExclusion

    limited = V.vteacher_short_branch(
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        action_text=_POINT0["actual"],
        expected_candidates=_POINT0["candidates"],
        sample_hidden=False,
        step_limit=1,
    )
    assert limited["kind"] == "fallback" and limited["reason"] == "limit_exceeded"
    assert limited["limit_kind"] == "steps"
    limited_ask = V.vteacher_short_branch(
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        action_text=_POINT0["actual"],
        expected_candidates=_POINT0["candidates"],
        sample_hidden=True,
        research_slot_no=0,
        j=0,
        ask_limit=0,
    )
    assert limited_ask["kind"] == "fallback" and limited_ask["reason"] == "limit_exceeded"
    assert limited_ask["limit_kind"] == "asks"
    # 已知历史回手的点：采样分支必须在注入前整询问排除。
    with pytest.raises(VTeacherHiddenExclusion) as excluded:
        V.vteacher_short_branch(
            seed=_POINT4["seed"],
            seq=_POINT4["seq"],
            seat=_POINT4["seat"],
            action_text=_POINT4["actual"],
            expected_candidates=_POINT4["candidates"],
            sample_hidden=True,
            research_slot_no=0,
            j=0,
        )
    assert excluded.value.reason == "known_face_in_hidden_zone"


def test_short_rollout_point_choices() -> None:
    point = V.vteacher_short_rollout_point(
        slot_no=0,
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        expected_candidates=_POINT0["candidates"],
        action_a=_POINT0["actual"],
        action_b=_POINT0["challenge"],
        role="landlord",
    )
    assert point["fallback_reasons"] == []
    assert point["root_actor_dead"] is False
    assert len(point["d"]) == 8 and len(point["d0"]) == 8
    assert point["C"] in ("A", "B") and point["C0"] in ("A", "B")
    assert point["C"] == V.vteacher_choose(point["d"])["choice"]
    assert point["C0"] == V.vteacher_choose(point["d0"])["choice"]
    assert len(point["branches"]) == 16
    assert point["branches_count"] == 16


def test_review_branch_and_partial_point() -> None:
    branch = V.vteacher_review_branch(
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        action_text=_POINT0["actual"],
        expected_candidates=_POINT0["candidates"],
        r=500,
        action_label="A",
        role="landlord",
    )
    assert branch["won"] in (True, False, None)
    assert branch["outcome"] in ("winner", "draw")
    assert branch["continuation_seed"] == V.vteacher_review_continuation_seed(
        _POINT0["seed"], _POINT0["seq"], 500
    )
    assert branch["continuation_keep"] >= 0
    assert branch["timings"]["total"] >= 0.0
    point = V.vteacher_review_point(
        slot_no=0,
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        expected_candidates=_POINT0["candidates"],
        action_a=_POINT0["actual"],
        action_b=_POINT0["challenge"],
        r_values=(500, 501),
        role="landlord",
    )
    assert point["pairs"] == 2
    assert point["pairs_complete"] is False
    assert point["D"] == point["W"] - point["L"]
    assert point["W"] + point["L"] + point["same_win"] + point["same_loss"] + point["draws"] == 2
    assert len(point["rows"]) == 4


# ---------------------------------------------------------------------------
# 10. 补充：轮边界 ROUND_END、V 边界口径、鹰视、泄漏 / A-B 同世界
# ---------------------------------------------------------------------------


def test_observer_round_end_boundary() -> None:
    state = _reveal(
        build_state(
            pack=_PACK_108,
            seats=[SeatSpec(hero="feng_simayi", hand=(_DODGE[0],)), SeatSpec(hand=(_DODGE[1],))],
            deck=deck_excluding(_PACK_108, _DODGE[0], _DODGE[1]),
            turn_seat=0,
            rule_config=_no_identity_rule(),
        )
    )
    engine = Engine.from_state(state, seed=21)
    players: list[object] = [PassPlayer(), PassPlayer()]
    _park(
        engine,
        players,
        lambda query: str(query.kind) == "PLAY_PHASE" and int(query.actor) == 1,
    )
    end = _find_action(engine.pending, lambda action: isinstance(action, EndPhase))
    assert end is not None
    observer, hits, root_turn_seq = _observe_injected(engine, end, players)
    assert observer.hit and hits == 1 and not observer.dirty
    assert V.vteacher_idle_problems(engine) == []
    flags = V.vteacher_boundary_flags(
        engine,
        root_turn_seq=root_turn_seq,
        root_round=1,
        root_turn_extra=False,
        root_seat=1,
    )
    assert flags["round_boundary"] is True
    assert engine._round_end_pending is not None


def test_root_reading_uses_camp_probability() -> None:
    from ai_eval.vreadout import v_readout

    cases = [
        (_POINT0["seed"], _POINT0["seq"], _POINT0["seat"], "landlord", "enemy"),
        (11851532350932652694, 667, 2, "farmer", "ally"),
        (75138106322099997, 362, 0, "farmer", "ally"),
    ]
    for seed, seq, seat, camp, side in cases:
        _prefix, view = _replay_fixture(seed=seed, seq=seq, seat=seat)
        raw = v_readout(view)
        reading = V.vteacher_root_reading(view, seat)
        assert reading["camp"] == camp
        assert reading["side"] == side
        expected = raw.p_landlord if camp == "landlord" else raw.p_farmer
        assert reading["v"] == expected
        assert reading["v"] == (reading["p_landlord"] if camp == "landlord" else reading["p_farmer"])


def test_hidden_yingshi_visible_deck_top_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    from ai_eval import director

    prefix, view = _replay_fixture(**_POINT0)
    engine = prefix["engine"]
    query = prefix["query"]
    assert not getattr(view, "deck_top", ())
    top_id = int(engine.state.deck[0])
    top_ref = engine.state.cards[top_id]
    view_with_top = view.model_copy(update={"deck_top": (top_ref,)})
    # 模拟【鹰视】：根视角暴露牌堆顶；顶牌属于已知牌、必须原位保留。
    monkeypatch.setattr(director, "_deck_top_is_public", lambda _state: True)
    safety = V.vteacher_hidden_safety(engine, query, view_with_top, prior_arranged=False)
    assert safety["ok"] is True, safety["reasons"]
    plan = safety["plan"]
    assert plan["deck_top_count"] == 1
    assert top_id in plan["known"] and top_id not in plan["unknown"]
    sample = V.vteacher_sample_hidden(plan, slot_no=0, j=0)
    assert top_id not in sample
    V.vteacher_apply_hidden(engine, plan, sample, view=view_with_top)
    assert int(engine.state.deck[0]) == top_id
    view_after = project(engine.state, 0, concealed_processing=engine.processing_concealed)
    # 合成视角没有真实鹰视技能，投影自然不暴露 deck_top；其余根可见字段必须与采样前一致。
    assert V.vteacher_view_snapshot(view_after) == V.vteacher_view_snapshot(view)


def _leak_run_branch(
    *,
    action_text: str,
    label: str,
    j: int = 0,
) -> dict[str, object]:
    return V.vteacher_short_branch(
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        action_text=action_text,
        expected_candidates=_POINT0["candidates"],
        action_label=label,
        role="landlord",
        research_slot_no=0,
        j=j,
        sample_hidden=True,
    )


def test_hidden_leak_two_worlds_full_rollout(monkeypatch: pytest.MonkeyPatch) -> None:
    """双世界泄漏回归：两局根视角 / 候选相同，交换全部未知牌 + 改变原随机消耗，分别跑完整 8j × A/B。"""
    _base_prefix, base_view = _replay_fixture(**_POINT0)
    plan = V.vteacher_hidden_plan(base_view, pack_card_count=160)
    unknown = list(plan["unknown"])
    perm_a = list(reversed(unknown))
    perm_b = unknown[1:] + unknown[:1]
    assert perm_a != perm_b
    world = {"name": "A"}
    samples_by_world: dict[str, list[tuple[int, int, tuple[int, ...]]]] = {"A": [], "B": []}
    fork_hidden: dict[str, set[tuple[int, ...]]] = {"A": set(), "B": set()}
    original_replay = V.vteacher_replay_prefix
    original_sample = V.vteacher_sample_hidden

    def spy_sample(plan_obj: object, *, slot_no: int, j: int) -> tuple[int, ...]:
        value = original_sample(plan_obj, slot_no=slot_no, j=j)  # type: ignore[arg-type]
        samples_by_world[world["name"]].append((slot_no, j, value))
        return value

    def fake_replay_prefix(**kwargs: object) -> dict[str, object]:
        name = world["name"]
        prefix = original_replay(seed=_POINT0["seed"], seq=_POINT0["seq"], seat=_POINT0["seat"])
        engine = prefix["engine"]
        view = project(engine.state, _POINT0["seat"], concealed_processing=engine.processing_concealed)
        V.vteacher_apply_hidden(engine, plan, perm_a if name == "A" else perm_b, view=view)
        assert V.vteacher_view_snapshot(view) == V.vteacher_view_snapshot(base_view)
        fork_hidden[name].add(tuple(V._slot_card_ids(engine, plan)))
        # 两局的原随机消耗 / 原 seed 记录值都不同；注入后必须被研究种子覆盖。
        for _ in range(7 if name == "A" else 23):
            engine._shuffle.randbelow(997)
            engine._select.randbelow(991)
        engine._seed = 111111 if name == "A" else 222222
        return {
            "engine": engine,
            "query": prefix["query"],
            "inner_players": prefix["inner_players"],
            "prior_arranged": prefix["prior_arranged"],
            "prefix_steps": prefix["prefix_steps"],
            "prefix_asks": prefix["prefix_asks"],
        }

    monkeypatch.setattr(V, "vteacher_replay_prefix", fake_replay_prefix)
    monkeypatch.setattr(V, "vteacher_sample_hidden", spy_sample)

    def run_world(name: str) -> dict[str, object]:
        world["name"] = name
        return V.vteacher_short_rollout_point(
            slot_no=0,
            seed=_POINT0["seed"],
            seq=_POINT0["seq"],
            seat=_POINT0["seat"],
            expected_candidates=_POINT0["candidates"],
            action_a=_POINT0["actual"],
            action_b=_POINT0["challenge"],
            role="landlord",
        )

    point_a = run_world("A")
    point_b = run_world("B")
    # 两个世界确实不同：隐藏槽分别装着 perm_a / perm_b，而不是同一世界跑两遍。
    assert fork_hidden["A"] == {tuple(perm_a)}
    assert fork_hidden["B"] == {tuple(perm_b)}
    assert fork_hidden["A"] != fork_hidden["B"]
    # 采样只读根视角 + 研究流：两世界逐项相同（16 次：8 j × A/B）。
    assert len(samples_by_world["A"]) == 16
    assert samples_by_world["A"] == samples_by_world["B"]
    # 分支读数逐项一致（排除 timings），含 8j × A/B 全部 16 支。
    def branch_map(point: dict[str, object]) -> dict[tuple[int, str], dict[str, object]]:
        return {
            (int(branch["j"]), str(branch["slot"])): {
                key: value for key, value in branch.items() if key != "timings"
            }
            for branch in point["branches"]  # type: ignore[index]
        }

    map_a = branch_map(point_a)
    map_b = branch_map(point_b)
    full_keys = {(sample_j, slot) for sample_j in range(8) for slot in ("A", "B")}
    assert set(map_a) == set(map_b) == full_keys
    for key in sorted(full_keys):
        assert map_a[key] == map_b[key], key
    # d / d0 / C / C0 与回退逐项一致。
    for key in (
        "d",
        "d0",
        "C",
        "C0",
        "C_choice",
        "C0_choice",
        "C_raw",
        "C0_raw",
        "fallback_reasons",
        "c0_fallback_reasons",
        "root_actor_dead",
        "forced_a",
    ):
        assert point_a[key] == point_b[key], key
    assert point_a["C"] == point_b["C"] == "B"
    assert point_a["C0"] == point_b["C0"] == "A"


def test_same_j_ab_share_sampled_world(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[int, int, tuple[int, ...]]] = []
    original = V.vteacher_sample_hidden

    def spy(plan: object, *, slot_no: int, j: int) -> tuple[int, ...]:
        value = original(plan, slot_no=slot_no, j=j)  # type: ignore[arg-type]
        calls.append((slot_no, j, value))
        return value

    monkeypatch.setattr(V, "vteacher_sample_hidden", spy)
    a = _leak_run_branch(action_text=_POINT0["actual"], label="A")
    b = _leak_run_branch(action_text=_POINT0["challenge"], label="B")
    assert a["kind"] == "boundary" and b["kind"] == "boundary"
    assert len(calls) == 2
    assert calls[0][:2] == calls[1][:2] == (0, 0)
    assert calls[0][2] == calls[1][2]
    first_sample = calls[0][2]
    calls.clear()
    c = _leak_run_branch(action_text=_POINT0["actual"], label="A", j=1)
    assert c["kind"] == "boundary"
    assert len(calls) == 1
    assert calls[0][:2] == (0, 1)
    assert calls[0][2] != first_sample


def test_terminal_outcome_classification() -> None:
    from types import SimpleNamespace

    from sgs_train.vteacher import VTeacherDataError

    # 合法平局 / 无胜方：C 与 C0 都保留 A，不记 0。
    draw = V.vteacher_terminal_outcome(
        SimpleNamespace(result="draw", reason="round_limit"),
        root_side="ally",
    )
    assert draw["kind"] == "fallback" and draw["reason"] == "legal_draw"
    assert draw["u"] is None and draw["draw_reason"] == "round_limit"
    # 正常终局：按根阵营折算 1 / 0；winners 必须恰为该侧全座。
    outcome = SimpleNamespace(result="winner", side="ally", winners=(0, 1))
    won = V.vteacher_terminal_outcome(
        outcome, root_side="ally", seats_by_side={"ally": (0, 1), "enemy": (2,)}
    )
    lost = V.vteacher_terminal_outcome(
        outcome, root_side="enemy", seats_by_side={"ally": (0, 1), "enemy": (2,)}
    )
    assert won["kind"] == "terminal" and won["won"] is True
    assert lost["kind"] == "terminal" and lost["won"] is False
    # 丢失终局标签 / 未知 result / 非法 side / winners 缺失或漏座 ⇒ 数据错误，不当负局。
    for bad in (
        None,
        SimpleNamespace(result="unknown"),
        SimpleNamespace(result="winner", side="neutral", winners=(0,)),
        SimpleNamespace(result="winner", side="ally", winners=None),
        SimpleNamespace(result="winner", side="ally", winners=()),
        SimpleNamespace(result="winner", side="ally", winners=(0,)),
        SimpleNamespace(result="winner", side="ally", winners=(0, 1, 2)),
    ):
        with pytest.raises(VTeacherDataError):
            V.vteacher_terminal_outcome(
                bad, root_side="ally", seats_by_side={"ally": (0, 1), "enemy": (2,)}
            )
    # 分支既非终局、也非观测点 / 超限 / 边界脏 ⇒ branch_incomplete 数据错误（不静默回退）。
    prefix, _view = _replay_fixture(**_POINT0)
    engine = prefix["engine"]
    with pytest.raises(VTeacherDataError) as incomplete:
        V._short_branch_classify(
            engine=engine,
            root_seat=0,
            root_side="enemy",
            root_v=0.5,
            root_failure_reason=None,
            seats_by_side={"enemy": (0,), "ally": (1, 2)},
            root_turn_seq=int(engine.state.turn_seq),
            root_round=int(engine.state.round),
            root_turn_extra=False,
            hit=False,
            dirty=False,
            dirty_problems=(),
            limit_kind=None,
        )
    assert incomplete.value.reason == "branch_incomplete"


def test_short_rollout_point_root_actor_dead_forces_a(monkeypatch: pytest.MonkeyPatch) -> None:
    """root_actor_dead：C 与 C0 都保留 A、仍入点；单列，不当作「策略性保留 A」回退。"""

    def fake_short_branch(**kwargs: object) -> dict[str, object]:
        return {
            "role": "landlord",
            "kind": "fallback",
            "reason": "root_actor_dead",
            "u": None,
            "u0": None,
            "u0_reason": "root_actor_dead",
            "root_actor_dead": True,
            "j": int(kwargs["j"]),
            "slot": str(kwargs["action_label"]),
            "steps": 0,
            "asks": 0,
            "prefix_steps": 0,
            "prefix_asks": 0,
            "root_side": "enemy",
            "root_camp": "landlord",
            "root_v": 0.5,
            "root_reading_failure": None,
            "action": str(kwargs["action_text"]),
            "action_index": 0,
            "direct_terminal": False,
            "boundary_hit": False,
            "boundary_dirty": False,
            "limit_exceeded": False,
            "limit_kind": None,
            "dirty_problems": (),
        }

    monkeypatch.setattr(V, "vteacher_short_branch", fake_short_branch)
    point = V.vteacher_short_rollout_point(
        slot_no=0,
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        expected_candidates=_POINT0["candidates"],
        action_a=_POINT0["actual"],
        action_b=_POINT0["challenge"],
        role="landlord",
    )
    assert point["root_actor_dead"] is True and point["forced_a"] is True
    assert point["C"] == "A" and point["C0"] == "A"
    assert point["C_raw"] is None and point["C0_raw"] is None
    assert point["fallback_reasons"] == ["root_actor_dead"]
    assert point["c0_fallback_reasons"] == ["root_actor_dead"]
    assert point["d"] == [None] * 8 and point["d0"] == [None] * 8
    assert len(point["branches"]) == 16


# ---------------------------------------------------------------------------
# 11. 192 槽匹配：按旧槽身份递归 + 逐槽资格复核（独立审查 P1-1 回归）
# ---------------------------------------------------------------------------


def test_match_slots_cross_role_augmenting_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """跨身份冲突：增广路径递归进入旧槽时必须按旧槽身份重排，不能沿用当前槽身份。"""
    monkeypatch.setattr(V, "vteacher_hash", lambda domain, *fields: int(fields[-1]))
    seeds_by_role = {
        "landlord": [10, 11, 12],
        "farmer_first": [10, 13],
        "farmer_second": [14, 15],
    }
    result = V.vteacher_match_slots(seeds_by_role, slots_per_role=2, total_slots=6)
    assert result["matched"] == 6 and result["gaps"] == []
    assignments = {item["slot_no"]: item["seed"] for item in result["slot_assignments"]}
    # 手算：slot0=12, slot1=11, slot2=13, slot3=10；增广链 2→1→0→(12) 与 3→2→(13)。
    # 后手农民两槽按标准 Kuhn 首条增广路径得到 (15, 14)。
    assert assignments == {0: 12, 1: 11, 2: 13, 3: 10, 4: 15, 5: 14}
    role_of = {0: "landlord", 1: "landlord", 2: "farmer_first", 3: "farmer_first", 4: "farmer_second", 5: "farmer_second"}
    for slot_no, seed in assignments.items():
        assert seed in seeds_by_role[role_of[slot_no]]
    assert result["hard_constraints"]["per_slot_role_valid"] is True
    assert result["hard_constraints"]["invalid_slots"] == []


def test_match_slots_192_slots_cross_role_conflicts_all_valid() -> None:
    seeds_by_role = {
        "landlord": list(range(0, 96)),
        "farmer_first": list(range(48, 144)),
        "farmer_second": list(range(96, 192)),
    }
    result = V.vteacher_match_slots(seeds_by_role)
    assert result["matched"] == 192 and result["gaps"] == []
    assert result["unique_seeds"] == 192
    assert result["adjacent_distinct_seeds"] is True
    assert len(result["slot_assignments"]) == 192
    role_by_slot = {item["slot_no"]: item["role"] for item in result["slot_assignments"]}
    seed_by_slot = {item["slot_no"]: item["seed"] for item in result["slot_assignments"]}
    for role, start, end in (
        ("landlord", 0, 64),
        ("farmer_first", 64, 128),
        ("farmer_second", 128, 192),
    ):
        for slot_no in range(start, end):
            assert role_by_slot[slot_no] == role
            assert seed_by_slot[slot_no] in seeds_by_role[role]
    assert result["hard_constraints"]["per_slot_role_valid"] is True
    assert result["hard_constraints"]["role_block_quota"] == {
        "landlord": 64,
        "farmer_first": 64,
        "farmer_second": 64,
    }


def test_match_slots_rejects_duplicate_or_unknown_seed_inputs() -> None:
    with pytest.raises(ValueError):
        V.vteacher_match_slots({"landlord": [1, 1], "farmer_first": [], "farmer_second": []})
    with pytest.raises(ValueError):
        V.vteacher_match_slots({"landlord": [1], "control": [2]})  # type: ignore[dict-item]
    with pytest.raises(ValueError):
        V.vteacher_match_slots({"landlord": [1]}, slots_per_role=2, total_slots=5)


# ---------------------------------------------------------------------------
# 12. 结果行契约：真实短推演 / 终局复核输出端到端（独立审查 P1-3 回归）
# ---------------------------------------------------------------------------


def _short_rows_from_real_point(event_slot: int = 0) -> tuple[dict[str, object], list[dict[str, object]], dict[int, dict[str, object]]]:
    point = V.vteacher_short_rollout_point(
        slot_no=event_slot,
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        expected_candidates=_POINT0["candidates"],
        action_a=_POINT0["actual"],
        action_b=_POINT0["challenge"],
        role="landlord",
    )
    rows: list[dict[str, object]] = []
    for branch in point["branches"]:
        rows.append(
            {
                "slot_no": event_slot,
                "slot": "actual" if branch["slot"] == "A" else "challenge",
                "seed": branch["seed"],
                "seq": branch["seq"],
                "seat": branch["seat"],
                "action": branch["action"],
                "index": branch["action_index"],
                "j": branch["j"],
                "kind": branch["kind"],
                "u": branch["u"],
                "u0": branch["u0"],
                "reason": branch["reason"],
                "u0_reason": branch["u0_reason"],
                "root_actor_dead": branch["root_actor_dead"],
            }
        )
    expected = {
        event_slot: {
            "seed": point["seed"],
            "seq": point["seq"],
            "seat": point["seat"],
            "actual": point["A"],
            "challenge": point["B"],
        }
    }
    return point, rows, expected


def test_short_rows_contract_accepts_real_point_and_rejects_missing_readout() -> None:
    point, rows, expected = _short_rows_from_real_point(0)
    assert point["branches_count"] == 16
    assert V.vteacher_short_rows_problem(rows, expected_points=expected) is None
    # 真实输出删任意一个读数 / 分类都必须被拒绝：不能靠 won 或绑定字段过关。
    for key in ("kind", "u", "u0", "reason", "u0_reason"):
        tampered = copy.deepcopy(rows)
        del tampered[0][key]
        problem = V.vteacher_short_rows_problem(tampered, expected_points=expected)
        assert problem is not None and problem.startswith(f"row_{key}_missing"), (key, problem)
    # 只保留绑定字段 + won=False 的伪造短推演行必须被拒绝。
    fake = {key: copy.deepcopy(rows[0][key]) for key in ("slot_no", "slot", "seed", "seq", "seat", "action", "index", "j")}
    fake["won"] = False
    problem = V.vteacher_short_rows_problem([fake], expected_points=expected)
    assert problem is not None


def test_review_rows_contract_accepts_real_point_and_draw_semantics() -> None:
    point = V.vteacher_review_point(
        slot_no=0,
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        expected_candidates=_POINT0["candidates"],
        action_a=_POINT0["actual"],
        action_b=_POINT0["challenge"],
        role="landlord",
    )
    rows: list[dict[str, object]] = []
    for row in point["rows"]:
        rows.append(
            {
                "slot_no": 0,
                "slot": "actual" if row["slot"] == "A" else "challenge",
                "seed": row["seed"],
                "seq": row["seq"],
                "seat": row["seat"],
                "action": row["action"],
                "index": row["action_index"],
                "r": row["r"],
                "won": row["won"],
                "outcome": row["outcome"],
                "draw_reason": row["draw_reason"],
            }
        )
    expected = {
        0: {
            "seed": point["seed"],
            "seq": point["seq"],
            "seat": point["seat"],
            "actual": point["A"],
            "challenge": point["B"],
        }
    }
    assert len(rows) == 32
    assert V.vteacher_review_rows_problem(rows, expected_points=expected) is None
    # 只保留绑定字段 + won=False（无 outcome）的伪造复核行必须被拒绝。
    fake = {key: copy.deepcopy(rows[0][key]) for key in ("slot_no", "slot", "seed", "seq", "seat", "action", "index", "r")}
    fake["won"] = False
    assert V.vteacher_review_rows_problem([*rows[1:], fake], expected_points=expected) is not None
    # 真实复核行里，把 r=500 一对改成合法平局（won=None, outcome=draw）应接受。
    draw = copy.deepcopy(rows)
    for row in draw:
        if row["r"] == 500:
            row.update(won=None, outcome="draw", draw_reason="round_limit")
    assert V.vteacher_review_rows_problem(draw, expected_points=expected) is None
    # 同一对里只改一个动作为平局、另一个仍 winner ⇒ won/outcome 一致但语义不完整？契约按行核，
    # 行级仍合法；配对一致性由 vteacher_review_point 的配对规则另行约束。


def test_match_invalid_is_registered_data_error() -> None:
    assert "match_invalid" in V.VTEACHER_DATA_ERROR_REASONS
    assert "match_invalid" not in V.VTEACHER_FALLBACK_REASONS
    error = V.VTeacherDataError("match_invalid", "跨身份分配")
    assert isinstance(error, V.VTeacherError)
    assert isinstance(error, RuntimeError)
    assert error.reason == "match_invalid"
    assert "match_invalid" in str(error)
    with pytest.raises(ValueError):
        V.VTeacherDataError("not_registered", "x")


def test_short_rows_cross_field_semantics() -> None:
    expected = {1: _expected_point(slot_no=1, seed=123)}
    rows = _short_rows(expected)

    def problem(**updates: object) -> str | None:
        tampered = copy.deepcopy(rows)
        tampered[0].update(updates)
        return V.vteacher_short_rows_problem(tampered, expected_points=expected)

    # 终局：U0 必须等于 U。
    assert problem(kind="terminal", u=1.0, u0=0.0, reason=None, u0_reason=None) == "row_terminal_u0_mismatch:0"
    assert problem(kind="terminal", u=1.0, u0=1.0, reason=None, u0_reason=None) is None
    assert problem(kind="terminal", u=0.0, u0=0.0, reason=None, u0_reason=None) is None
    # 合法平局：双端空值 + 两端原因一致为 legal_draw。
    assert problem(kind="fallback", u=None, u0=None, reason="legal_draw", u0_reason="legal_draw") is None
    assert problem(kind="fallback", u=None, u0=0.4, reason="legal_draw", u0_reason=None) == "row_legal_draw_inconsistent:0"
    assert problem(kind="fallback", u=None, u0=None, reason="legal_draw", u0_reason="root_actor_dead") == "row_legal_draw_inconsistent:0"
    assert problem(kind="fallback", u=None, u0=None, reason="limit_exceeded", u0_reason="legal_draw") == "row_legal_draw_inconsistent:0"
    # root_actor_dead：标志与双端回退形态必须一致。
    assert problem(
        kind="fallback", u=None, u0=None, reason="root_actor_dead", u0_reason="root_actor_dead", root_actor_dead=True
    ) is None
    assert problem(
        kind="fallback", u=None, u0=None, reason="root_actor_dead", u0_reason="root_actor_dead", root_actor_dead=False
    ) == "row_root_actor_dead_inconsistent:0"
    assert problem(kind="terminal", u=1.0, u0=1.0, reason=None, u0_reason=None, root_actor_dead=True) == "row_root_actor_dead_inconsistent:0"


# ---------------------------------------------------------------------------
# 13. 终局复核单边合法平局：保留配对、单列统计、D 不贡献；缺失标签仍是数据错误
# ---------------------------------------------------------------------------


def _fake_review_branch_factory(
    outcomes: dict[tuple[int, str], tuple[bool | None, str, str | None]],
):
    """按 (r, label) 返回 (won, outcome, draw_reason)；其余绑定字段照真实分支填。"""
    expected = list(_POINT0["candidates"])

    def fake(**kwargs: object) -> dict[str, object]:
        r = int(kwargs["r"])
        label = str(kwargs["action_label"])
        action_text = str(kwargs["action_text"])
        won, outcome, draw_reason = outcomes[(r, label)]
        return {
            "seed": V.vteacher_seed_int(kwargs["seed"]),
            "seq": int(kwargs["seq"]),
            "seat": int(kwargs["seat"]),
            "role": kwargs["role"] or "landlord",
            "r": r,
            "slot": label,
            "action": action_text,
            "action_index": expected.index(action_text),
            "won": won,
            "outcome": outcome,
            "draw_reason": draw_reason,
            "steps": 0,
            "asks": 0,
            "prefix_steps": 0,
            "prefix_asks": 0,
        }

    return fake


def test_review_point_single_sided_legal_draws(monkeypatch: pytest.MonkeyPatch) -> None:
    outcomes: dict[tuple[int, str], tuple[bool | None, str, str | None]] = {
        # A 平 / B 胜：A 侧单边平局，D 不贡献。
        (500, "A"): (None, "draw", "round_limit"),
        (500, "B"): (True, "winner", None),
        # A 负 / B 平：B 侧单边平局，D 不贡献。
        (501, "A"): (False, "winner", None),
        (501, "B"): (None, "draw", "round_limit"),
        # 唯一完整胜负对：A 负 / B 胜 ⇒ D=+1。
        (502, "A"): (False, "winner", None),
        (502, "B"): (True, "winner", None),
        # 双边合法平局。
        (503, "A"): (None, "draw", "both_decks_empty"),
        (503, "B"): (None, "draw", "both_decks_empty"),
        # A 胜 / B 平：B 侧单边平局，D 不贡献。
        (504, "A"): (True, "winner", None),
        (504, "B"): (None, "draw", "round_limit"),
    }
    monkeypatch.setattr(V, "vteacher_review_branch", _fake_review_branch_factory(outcomes))
    point = V.vteacher_review_point(
        slot_no=0,
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        expected_candidates=_POINT0["candidates"],
        action_a=_POINT0["actual"],
        action_b=_POINT0["challenge"],
        r_values=(500, 501, 502, 503, 504),
        role="landlord",
    )
    assert point["pairs"] == 5 and point["pairs_complete"] is False
    # 只有 r=502 的完整胜负对贡献 D；单边/双边平局对保留在 pairs 与 pair_rows 中。
    assert point["D"] == 1 and point["W"] == 1 and point["L"] == 0
    assert point["same_win"] == 0 and point["same_loss"] == 0
    assert point["draws"] == 4
    assert point["both_draw"] == 1
    assert point["a_draw_only"] == 1
    assert point["b_draw_only"] == 2
    assert point["one_sided_draw"] == 3
    rows = {row["r"]: row for row in point["pair_rows"]}
    assert rows[500]["draw_kind"] == "A_only" and rows[500]["D"] == 0
    assert rows[501]["draw_kind"] == "B_only" and rows[501]["D"] == 0
    assert rows[502]["draw_kind"] is None and rows[502]["D"] == 1
    assert rows[503]["draw_kind"] == "both" and rows[503]["D"] == 0
    assert rows[504]["draw_kind"] == "B_only" and rows[504]["D"] == 0


def test_review_point_missing_or_inconsistent_label_is_data_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sgs_train.vteacher import VTeacherDataError

    base_outcomes: dict[tuple[int, str], tuple[bool | None, str, str | None]] = {
        (500, "A"): (False, "winner", None),
        (500, "B"): (True, "winner", None),
    }
    # 1) 缺 won 键：vteacher_review_point 的终局标签校验必须报数据错误，不能当平局。
    fake_missing = _fake_review_branch_factory(base_outcomes)

    def missing_won(**kwargs: object) -> dict[str, object]:
        row = fake_missing(**kwargs)
        if int(kwargs["r"]) == 500 and str(kwargs["action_label"]) == "A":
            row.pop("won")
        return row

    monkeypatch.setattr(V, "vteacher_review_branch", missing_won)
    with pytest.raises(VTeacherDataError) as missing:
        V.vteacher_review_point(
            slot_no=0,
            seed=_POINT0["seed"],
            seq=_POINT0["seq"],
            seat=_POINT0["seat"],
            expected_candidates=_POINT0["candidates"],
            action_a=_POINT0["actual"],
            action_b=_POINT0["challenge"],
            r_values=(500,),
            role="landlord",
        )
    assert missing.value.reason == "missing_terminal_label"

    # 2) won=None 但 outcome 仍是 winner：标签不自洽，同样是数据错误。
    inconsistent = dict(base_outcomes)
    inconsistent[(500, "A")] = (None, "winner", None)
    monkeypatch.setattr(V, "vteacher_review_branch", _fake_review_branch_factory(inconsistent))
    with pytest.raises(VTeacherDataError) as bad:
        V.vteacher_review_point(
            slot_no=0,
            seed=_POINT0["seed"],
            seq=_POINT0["seq"],
            seat=_POINT0["seat"],
            expected_candidates=_POINT0["candidates"],
            action_a=_POINT0["actual"],
            action_b=_POINT0["challenge"],
            r_values=(500,),
            role="landlord",
        )
    assert bad.value.reason == "missing_terminal_label"

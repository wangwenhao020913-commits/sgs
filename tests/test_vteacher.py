"""``ai-v18-v-teacher`` 票 02：``vteacher-v1`` 纯函数核 / 复现性 / 规则与统计测试。

本文件覆盖 `ai-v18-v-teacher` spec §10 的**票 02 单文件测试**，并追加 H1/02a 的 observer、四层摘要、
驱动隔离与 H1 choices 测试：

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
import hashlib
import json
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
    Gender,
    Identity,
    Kingdom,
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
    Marker,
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
            "seed": V.vteacher_seed_int(kwargs["seed"]),
            "seq": int(kwargs["seq"]),
            "seat": int(kwargs["seat"]),
            "sample_hidden": True,
            "steps": 0,
            "asks": 0,
            "prefix_steps": 0,
            "prefix_asks": 0,
            "root_side": "enemy",
            "root_camp": "landlord",
            "root_v": 0.5,
            "root_reading_failure": None,
            "action": str(kwargs["action_text"]),
            "action_index": list(kwargs["expected_candidates"]).index(
                str(kwargs["action_text"])
            ),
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
            "continuation_seed": V.vteacher_review_continuation_seed(
                kwargs["seed"], int(kwargs["seq"]), r
            ),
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


# ---------------------------------------------------------------------------
# 11. 票 03：冻结工件摘要 / 链绑定 / 选择与清单 / 选择表 / 复核 / 判词
# ---------------------------------------------------------------------------


def _canonical_test_digest(payload: dict[str, object]) -> str:
    """独立于实现的 canonical JSON 摘要（测试用手算）。"""
    text = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_artifact_digest_verifies_and_rejects_stale_digest() -> None:
    from sgs_train.vteacher import VTeacherDataError

    payload = {
        "artifact": "manifest",
        "protocol": V.VTEACHER_PROTOCOL,
        "batch": {"name": "demo", "deals": 1, "sha256": "a" * 64},
        "points": [{"slot_no": 0}],
    }
    frozen = V.vteacher_freeze_artifact(payload, stage="manifest")
    expected = _canonical_test_digest(payload)
    assert frozen["manifest_sha256"] == expected
    V.vteacher_verify_artifact(frozen, stage="manifest")
    # 摘要被篡改 / 载荷被改但摘要留在旧值（旧摘要冒充）⇒ 拒绝。
    for tampered in (
        {**frozen, "manifest_sha256": "0" * 64},
        {**frozen, "points": [{"slot_no": 1}]},
        {key: value for key, value in frozen.items() if key != "manifest_sha256"},
    ):
        with pytest.raises(VTeacherDataError) as error:
            V.vteacher_verify_artifact(tampered, stage="manifest")
        assert error.value.reason == "validation_failed"
    # 工件名 / 阶段错配 ⇒ 拒绝。
    with pytest.raises(VTeacherDataError) as wrong:
        V.vteacher_verify_artifact(frozen, stage="choices")
    assert wrong.value.reason == "validation_failed"
    # 冻结时总是从当前载荷重算，不沿用旧摘要（覆盖旧文件时不会被旧摘要污染）。
    refrozen = V.vteacher_freeze_artifact(
        {**payload, "manifest_sha256": "0" * 64}, stage="manifest"
    )
    assert refrozen["manifest_sha256"] == expected
    assert refrozen == frozen
    # 同一载荷的不同键序得到同一摘要。
    reordered = {key: payload[key] for key in reversed(list(payload))}
    assert V.vteacher_artifact_digest(reordered, stage="manifest") == expected


def test_artifact_chain_rejects_bound_digest_mismatch_and_missing_upstream() -> None:
    from sgs_train.vteacher import VTeacherDataError

    manifest = V.vteacher_freeze_artifact(
        {"artifact": "manifest", "protocol": V.VTEACHER_PROTOCOL, "points": []},
        stage="manifest",
    )
    choices = V.vteacher_freeze_artifact(
        {
            "artifact": "choices",
            "protocol": V.VTEACHER_PROTOCOL,
            "manifest_sha256": manifest["manifest_sha256"],
            "points": [],
        },
        stage="choices",
    )
    review = V.vteacher_freeze_artifact(
        {
            "artifact": "review",
            "protocol": V.VTEACHER_PROTOCOL,
            "manifest_sha256": manifest["manifest_sha256"],
            "choices_sha256": choices["choices_sha256"],
            "points": [],
        },
        stage="review",
    )
    gate = V.vteacher_freeze_artifact(
        {
            "artifact": "gate",
            "protocol": V.VTEACHER_PROTOCOL,
            "manifest_sha256": manifest["manifest_sha256"],
            "choices_sha256": choices["choices_sha256"],
            "review_sha256": review["review_sha256"],
        },
        stage="gate",
    )
    V.vteacher_verify_artifact_chain(
        manifest=manifest, choices=choices, review=review, gate=gate
    )
    V.vteacher_verify_artifact_chain(manifest=manifest, choices=choices)
    # 下游绑定的上游摘要错配（旧 choices / 旧 manifest）⇒ 拒绝。
    bad_choices = {**choices, "manifest_sha256": "0" * 64}
    with pytest.raises(VTeacherDataError) as mismatch:
        V.vteacher_verify_artifact_chain(manifest=manifest, choices=bad_choices)
    assert mismatch.value.reason == "validation_failed"
    bad_review = {**review, "choices_sha256": "0" * 64}
    with pytest.raises(VTeacherDataError) as mismatch_review:
        V.vteacher_verify_artifact_chain(
            manifest=manifest, choices=choices, review=bad_review
        )
    assert mismatch_review.value.reason == "validation_failed"
    # 没冻结 choices 就出现 review / 没冻结 review 就出现 gate ⇒ 拒绝（执行顺序）。
    with pytest.raises(VTeacherDataError) as premature:
        V.vteacher_verify_artifact_chain(manifest=manifest, review=review)
    assert premature.value.reason == "validation_failed"
    with pytest.raises(VTeacherDataError) as premature_gate:
        V.vteacher_verify_artifact_chain(
            manifest=manifest, choices=choices, gate=gate
        )
    assert premature_gate.value.reason == "validation_failed"
    # 未验证摘要的下游也不允许进入链。
    tampered_choices = {**choices, "points": [{"x": 1}]}
    with pytest.raises(VTeacherDataError):
        V.vteacher_verify_artifact_chain(
            manifest=manifest, choices=tampered_choices
        )


def test_pick_query_signature_representative_use_vteacher_hash_domains() -> None:
    slot, seed, seq = 5, 1234567, 42
    seqs = [11, 3, 7, 19]
    expected_seq = min(
        seqs,
        key=lambda item: (
            ddz_fit.stable_seed("vteacher-v1", "query", slot, seed, item),
            item,
        ),
    )
    assert V.vteacher_pick_query(slot, seed, seqs) == expected_seq
    assert V.vteacher_pick_query(slot, seed, list(reversed(seqs))) == expected_seq
    assert V.vteacher_pick_query(slot, str(seed), seqs) == expected_seq
    signatures = ["sig-b", "sig-a", "sig-c"]
    expected_signature = min(
        signatures,
        key=lambda item: (
            ddz_fit.stable_seed(
                "vteacher-v1", "signature", slot, seed, seq, item
            ),
            item,
        ),
    )
    assert V.vteacher_pick_signature(slot, seed, seq, signatures) == expected_signature
    witnesses = [
        {"class": "class-b", "action": '{"kind":"Pass"}', "index": 2},
        {"class": "class-a", "action": '{"kind":"Pass"}', "index": 1},
        {"class": "class-c", "action": '{"kind":"EndPhase"}', "index": 3},
    ]
    expected_witness = min(
        witnesses,
        key=lambda item: (
            ddz_fit.stable_seed(
                "vteacher-v1",
                "representative",
                slot,
                seed,
                seq,
                expected_signature,
                item["class"],
            ),
            item["class"],
            item["action"],
        ),
    )
    picked = V.vteacher_pick_representative(
        slot, seed, seq, expected_signature, witnesses
    )
    assert picked is expected_witness
    assert V.vteacher_pick_representative(
        slot, seed, seq, expected_signature, list(reversed(witnesses))
    ) is expected_witness
    # 旧 pilot2 域不算（新协议前缀固定）。
    assert V.vteacher_pick_query(slot, seed, seqs) != min(
        seqs,
        key=lambda item: (
            ddz_fit.stable_seed("pilot2-v1", "query", slot, seed, item),
            item,
        ),
    )


def test_pick_query_signature_representative_fail_closed_on_bad_inputs() -> None:
    with pytest.raises(ValueError):
        V.vteacher_pick_query(192, 1, [1])
    with pytest.raises(ValueError):
        V.vteacher_pick_query(0, 1, [1, 1])
    with pytest.raises(ValueError):
        V.vteacher_pick_query(0, 1, [])
    with pytest.raises(ValueError):
        V.vteacher_pick_query(0, 1, [True])  # type: ignore[list-item]
    with pytest.raises(ValueError):
        V.vteacher_pick_signature(0, 1, 1, [])
    with pytest.raises(ValueError):
        V.vteacher_pick_signature(0, 1, 1, ["a", "a"])
    with pytest.raises(ValueError):
        V.vteacher_pick_signature(0, 1, 1, [""])
    with pytest.raises(ValueError):
        V.vteacher_pick_representative(0, 1, 1, "sig", [])
    with pytest.raises(ValueError):
        V.vteacher_pick_representative(
            0, 1, 1, "sig", [{"class": "", "action": '{"x":1}'}]
        )
    with pytest.raises(ValueError):
        V.vteacher_pick_representative(
            0, 1, 1, "sig", [{"class": "c", "action": ""}]
        )
    with pytest.raises(ValueError):
        V.vteacher_pick_representative(
            0,
            1,
            1,
            "sig",
            [
                {"class": "c", "action": '{"x":1}'},
                {"class": "c", "action": '{"x":1}'},
            ],
        )


def _ticket03_manifest_point(slot_no: int) -> dict[str, object]:
    role = V.VTEACHER_ROLES[slot_no // V.VTEACHER_SLOTS_PER_ROLE]
    actual = '{"kind":"Pass"}'
    challenge = '{"kind":"EndPhase"}'
    return {
        "slot_no": slot_no,
        "role": role,
        "seed": 100000 + slot_no,
        "seq": 10 + slot_no,
        "seat": slot_no % 3,
        "phase": "early",
        "candidates": [actual, challenge],
        "actual": {"action": actual, "index": 0},
        "challenge": {
            "action": challenge,
            "index": 1,
            "class": "class-0",
            "signature": "sig-0",
            "classification": "witness",
            "passing_tier": 0.5,
            "margin": 0.01,
        },
        "proof": {
            "chosen_index": 0,
            "classification": "witness",
            "alternatives": [
                {
                    "alternative_index": 1,
                    "alternative_class": "class-0",
                    "signature": "sig-0",
                    "classification": "witness",
                }
            ],
        },
        "hidden_safety": {"ok": True, "reasons": []},
        "top_dependency": {
            "kind": "PLAY_PHASE",
            "cause": None,
            "revealed": False,
            "prior_arranged": False,
            "declarations": {},
        },
        "witness_selection": {
            "signatures": ["sig-0"],
            "classes": ["class-0"],
            "selected_signature": "sig-0",
            "selected_class": "class-0",
        },
    }


def _ticket03_manifest_kwargs(
    points: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "batch": {
            "name": "ddz-teacher-pilot-3",
            "deals": 600,
            "sha256": "a" * 64,
        },
        "environment": {"git_head": "abc123", "python": "3.14", "protocol": "vteacher-v1"},
        "points": (
            list(points)
            if points is not None
            else [_ticket03_manifest_point(slot) for slot in range(192)]
        ),
        "frozen_v16": {
            "ref": "ai-v16",
            "heuristic_sha256": "261d38f" + "0" * 57,
            "weights_sha256": "ac67e2b" + "0" * 57,
            "differences": 0,
            "queries": 1000,
        },
        "selection": {"matched": 192, "gaps": []},
        "coverage_sha256": "b" * 64,
    }


def test_build_manifest_freezes_192_points_quota_and_digest() -> None:
    kwargs = _ticket03_manifest_kwargs()
    manifest = V.vteacher_build_manifest(**kwargs)  # type: ignore[arg-type]
    body = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
    assert manifest["manifest_sha256"] == _canonical_test_digest(body)
    assert manifest["protocol"] == "vteacher-v1"
    assert manifest["batch"]["name"] == "ddz-teacher-pilot-3"
    assert manifest["environment_sha256"] == _canonical_test_digest(kwargs["environment"])  # type: ignore[arg-type]
    assert [point["slot_no"] for point in manifest["points"]] == list(range(192))
    assert len({point["seed"] for point in manifest["points"]}) == 192
    for role_index, role in enumerate(V.VTEACHER_ROLES):
        slots = range(role_index * 64, (role_index + 1) * 64)
        assert all(manifest["points"][slot]["role"] == role for slot in slots)
    assert manifest["one_point_per_deal"] is True
    assert manifest["quota"] == {
        "slots": 192,
        "per_role": 64,
        "roles": list(V.VTEACHER_ROLES),
    }
    assert V.vteacher_candidates_sha256(
        manifest["points"][0]["candidates"]
    ) == manifest["points"][0]["candidates_sha256"]
    V.vteacher_verify_artifact(manifest, stage="manifest")
    # 输入顺序不改变冻结摘要。
    reversed_manifest = V.vteacher_build_manifest(
        **{**kwargs, "points": list(reversed(kwargs["points"]))}  # type: ignore[arg-type]
    )
    assert reversed_manifest == manifest
    # 下游 choices 能绑定这份摘要。
    choices = V.vteacher_freeze_artifact(
        {
            "artifact": "choices",
            "protocol": V.VTEACHER_PROTOCOL,
            "manifest_sha256": manifest["manifest_sha256"],
            "points": manifest["points"],
        },
        stage="choices",
    )
    V.vteacher_verify_artifact_chain(manifest=manifest, choices=choices)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda points: points.pop(),
        lambda points: points[1].update({"seed": points[0]["seed"]}),
        lambda points: points[1].update({"slot_no": 0}),
        lambda points: points[0].update({"role": "farmer_first"}),
        lambda points: points[0]["challenge"].update(
            {"action": points[0]["candidates"][0], "index": 0}
        ),
        lambda points: points[0]["challenge"].update({"classification": "dominated"}),
        lambda points: points[0]["hidden_safety"].update({"ok": False}),
        lambda points: points[0]["hidden_safety"].update({"reasons": ["borrowed_hand"]}),
        lambda points: points[0]["proof"].update({"classification": "dominated"}),
        lambda points: points[0]["proof"]["alternatives"][0].update(
            {"alternative_class": "other", "signature": "other"}
        ),
        lambda points: points[0]["challenge"].update({"index": 0}),
        lambda points: points[0].update({"candidates_sha256": "0" * 64}),
        lambda points: points[0].update({"candidates": ['{"b":1,"a":2}', '{"kind":"Pass"}']}),
        lambda points: points[0]["witness_selection"].update(
            {"selected_signature": "other"}
        ),
        lambda points: points[0]["top_dependency"].pop("declarations"),
        lambda points: points[0].update({"phase": ""}),
        lambda points: points[0].update({"seq": True}),
        lambda points: points[0]["actual"].update({"index": True}),
    ],
)
def test_build_manifest_rejects_incomplete_or_inconsistent_points(mutate) -> None:
    from sgs_train.vteacher import VTeacherDataError

    points = [_ticket03_manifest_point(slot) for slot in range(192)]
    mutate(points)
    with pytest.raises(VTeacherDataError) as error:
        V.vteacher_build_manifest(**_ticket03_manifest_kwargs(points))  # type: ignore[arg-type]
    assert error.value.reason == "validation_failed"


def test_build_manifest_rejects_bad_batch_env_and_frozen_v16() -> None:
    from sgs_train.vteacher import VTeacherDataError

    base = _ticket03_manifest_kwargs()
    for override in (
        {"batch": {**base["batch"], "sha256": "x" * 64}},  # type: ignore[dict-item]
        {"batch": {**base["batch"], "deals": 0}},  # type: ignore[dict-item]
        {"batch": {**base["batch"], "name": ""}},  # type: ignore[dict-item]
        {"environment": "not-a-map"},
        {"frozen_v16": {**base["frozen_v16"], "differences": 1}},  # type: ignore[dict-item]
        {"selection": "not-a-map"},
        {"coverage_sha256": "0" * 63},
    ):
        kwargs = {**base, **override}
        with pytest.raises(VTeacherDataError) as error:
            V.vteacher_build_manifest(**kwargs)  # type: ignore[arg-type]
        assert error.value.reason == "validation_failed"


def _ticket03_short_result(
    point: dict[str, object],
    d_values: list[float | None],
    d0_values: list[float | None],
    *,
    root_actor_dead: bool = False,
) -> dict[str, object]:
    branches: list[dict[str, object]] = []
    c_reasons: set[str] = set()
    c0_reasons: set[str] = set()
    recorded_d: list[float | None] = []
    recorded_d0: list[float | None] = []
    for j in range(8):
        pair_rows: dict[str, dict[str, object]] = {}
        for label, plan in (("A", point["actual"]), ("B", point["challenge"])):
            if root_actor_dead:
                kind, u, u0 = "fallback", None, None
                reason = u0_reason = "root_actor_dead"
                dead = True
            else:
                dead = False
                if d_values[j] is None:
                    kind, u, reason = "fallback", None, "limit_exceeded"
                else:
                    kind = "boundary"
                    u = 0.5 if label == "A" else 0.5 + float(d_values[j])
                    reason = None
                if d0_values[j] is None:
                    u0, u0_reason = None, "limit_exceeded"
                else:
                    u0 = 0.4 if label == "A" else 0.4 + float(d0_values[j])  # type: ignore[assignment]
                    u0_reason = None
            if u is None:
                c_reasons.add(str(reason))
            if u0 is None:
                c0_reasons.add(str(u0_reason))
            if dead:
                c_reasons.add("root_actor_dead")
                c0_reasons.add("root_actor_dead")
            branch = {
                "slot": label,
                "j": j,
                "seed": point["seed"],
                "seq": point["seq"],
                "seat": point["seat"],
                "role": point["role"],
                "action": plan["action"],
                "action_index": plan["index"],
                "kind": kind,
                "u": u,
                "u0": u0,
                "reason": reason,
                "u0_reason": u0_reason,
                "root_actor_dead": dead,
            }
            branches.append(branch)
            pair_rows[label] = branch
        recorded_d.append(
            None
            if pair_rows["A"]["u"] is None or pair_rows["B"]["u"] is None
            else float(pair_rows["B"]["u"]) - float(pair_rows["A"]["u"])
        )
        recorded_d0.append(
            None
            if pair_rows["A"]["u0"] is None or pair_rows["B"]["u0"] is None
            else float(pair_rows["B"]["u0"]) - float(pair_rows["A"]["u0"])
        )
    c_reasons_list = [r for r in V.VTEACHER_FALLBACK_REASONS if r in c_reasons]
    c0_reasons_list = [r for r in V.VTEACHER_FALLBACK_REASONS if r in c0_reasons]

    def _choice(
        deltas: list[float | None], reasons: list[str]
    ) -> str:
        if root_actor_dead or reasons or any(value is None for value in deltas):
            return "A"
        return V.vteacher_choose([float(value) for value in deltas])["choice"]  # type: ignore[arg-type]

    return {
        "slot_no": point["slot_no"],
        "seed": point["seed"],
        "seq": point["seq"],
        "seat": point["seat"],
        "role": point["role"],
        "branches": branches,
        "branches_count": 16,
        "d": recorded_d,
        "d0": recorded_d0,
        "C": _choice(recorded_d, c_reasons_list),
        "C0": _choice(recorded_d0, c0_reasons_list),
        "root_actor_dead": root_actor_dead,
        "root_v": 0.42,
        "fallback_reasons": c_reasons_list,
        "c0_fallback_reasons": c0_reasons_list,
        "max_steps": 10,
        "max_asks": 2,
        "max_prefix_steps": 5,
        "max_prefix_asks": 1,
    }


def _ticket03_choices_fixture() -> tuple[dict[str, object], dict[int, dict[str, object]]]:
    manifest = V.vteacher_build_manifest(**_ticket03_manifest_kwargs())  # type: ignore[arg-type]
    results = {
        point["slot_no"]: _ticket03_short_result(
            point, [0.2] * 8, [-0.1] * 8
        )
        for point in manifest["points"]
    }
    return manifest, results


def test_build_choices_recomputes_selection_and_freezes_manifest_binding() -> None:
    manifest, results = _ticket03_choices_fixture()
    choices = V.vteacher_build_choices(manifest=manifest, short_points=results)
    body = {key: value for key, value in choices.items() if key != "choices_sha256"}
    assert choices["choices_sha256"] == _canonical_test_digest(body)
    assert choices["manifest_sha256"] == manifest["manifest_sha256"]
    assert choices["environment_sha256"] == manifest["environment_sha256"]
    assert choices["batch"] == manifest["batch"]
    assert [point["slot_no"] for point in choices["points"]] == list(range(192))
    first = choices["points"][0]
    assert first["C"] == "B" and first["C0"] == "A"
    assert first["z"] == 1 and first["z0"] == 0
    assert first["m1"] == pytest.approx(0.2) and first["m2"] == pytest.approx(0.2)
    assert first["m1_c0"] == pytest.approx(-0.1)
    assert first["root_actor_dead"] is False and first["forced_a"] is False
    assert first["fallback_reasons"] == [] and first["c0_fallback_reasons"] == []
    assert first["short_branch_kinds"] == {
        "terminal": 0,
        "boundary": 16,
        "fallback": 0,
    }
    assert first["short_direct_terminal"] is False
    assert first["short_terminal_branches"] == 0
    assert first["sample_seeds"][0] == {
        "j": 0,
        "hidden": V.vteacher_research_seed("hidden", 0, 0),
        "ai": V.vteacher_research_seed("ai", 0, 0),
        "engine": V.vteacher_research_seed("engine", 0, 0),
    }
    assert choices["summary"]["points"] == 192
    assert choices["summary"]["switched"] == 192
    assert choices["summary"]["switched_c0"] == 0
    assert choices["summary"]["fallback_points"] == 0
    V.vteacher_verify_artifact_chain(manifest=manifest, choices=choices)
    # 结果映射的输入顺序不改变选择表摘要。
    reordered = V.vteacher_build_choices(
        manifest=manifest,
        short_points={key: results[key] for key in reversed(list(results))},
    )
    assert reordered == choices


def test_build_choices_handles_root_actor_dead_and_fallback_points() -> None:
    manifest, results = _ticket03_choices_fixture()
    results[0] = _ticket03_short_result(
        manifest["points"][0], [0.2] * 8, [0.2] * 8, root_actor_dead=True
    )
    results[1] = _ticket03_short_result(
        manifest["points"][1], [None] * 8, [0.3] * 8
    )
    choices = V.vteacher_build_choices(manifest=manifest, short_points=results)
    dead = choices["points"][0]
    assert dead["C"] == dead["C0"] == "A"
    assert dead["z"] == dead["z0"] == 0
    assert dead["root_actor_dead"] is True and dead["forced_a"] is True
    assert dead["fallback_reasons"] == ["root_actor_dead"]
    assert dead["c0_fallback_reasons"] == ["root_actor_dead"]
    fallback = choices["points"][1]
    assert fallback["C"] == "A" and fallback["C0"] == "B"
    assert fallback["fallback_reasons"] == ["limit_exceeded"]
    assert fallback["c0_fallback_reasons"] == []
    assert fallback["m1"] is None and fallback["m2"] is None
    assert fallback["z"] == 0 and fallback["z0"] == 1
    assert fallback["short_branch_kinds"]["fallback"] == 16
    assert fallback["short_branch_kinds"]["boundary"] == 0
    assert choices["summary"]["fallback_points"] == 2
    assert choices["summary"]["fallback_by_reason"]["root_actor_dead"] == 1
    assert choices["summary"]["root_actor_dead_points"] == 1


@pytest.mark.parametrize(
    "mutate",
    [
        lambda manifest, results: results.pop(0),
        lambda manifest, results: results.update({192: results[0]}),
        lambda manifest, results: results[0].update({"seed": 1}),
        lambda manifest, results: results[0].update({"seq": 1}),
        lambda manifest, results: results[0].update({"role": "farmer_first"}),
        lambda manifest, results: results[0].update({"C": "A"}),
        lambda manifest, results: results[0].update({"C0": "B"}),
        lambda manifest, results: results[0].update({"fallback_reasons": ["legal_draw"]}),
        lambda manifest, results: results[0].update({"d": [0.0] * 8}),
        lambda manifest, results: results[0]["branches"].pop(),
        lambda manifest, results: results[0]["branches"].append(results[0]["branches"][0]),
        lambda manifest, results: results[0]["branches"][0].update({"u": True}),
        lambda manifest, results: results[0]["branches"][0].update({"action": '{"kind":"EndPhase"}'}),
        lambda manifest, results: results[0]["branches"][0].update({"j": 8}),
        lambda manifest, results: results[0].update({"root_actor_dead": True}),
        lambda manifest, results: results[0].update({"root_v": 1.1}),
        lambda manifest, results: results[0].update({"branches": "bad"}),
    ],
)
def test_build_choices_rejects_missing_or_inconsistent_short_results(mutate) -> None:
    from sgs_train.vteacher import VTeacherDataError

    manifest, results = _ticket03_choices_fixture()
    mutate(manifest, results)
    with pytest.raises(VTeacherDataError) as error:
        V.vteacher_build_choices(manifest=manifest, short_points=results)
    assert error.value.reason == "validation_failed"


def test_build_choices_rejects_wrong_manifest_digest() -> None:
    from sgs_train.vteacher import VTeacherDataError

    manifest, results = _ticket03_choices_fixture()
    with pytest.raises(VTeacherDataError) as error:
        V.vteacher_build_choices(
            manifest={**manifest, "manifest_sha256": "0" * 64},
            short_points=results,
        )
    assert error.value.reason == "validation_failed"


def _ticket03_review_result(
    point: dict[str, object],
    *,
    wins_b: int = 0,
    wins_a: int = 0,
    same_win: int = 0,
    same_loss: int = 0,
    both_draw: int = 0,
    a_draw_only: int = 0,
    b_draw_only: int = 0,
) -> dict[str, object]:
    spec = [
        ("B_only_win", wins_b),
        ("A_only_win", wins_a),
        ("same_win", same_win),
        ("same_loss", same_loss),
        ("both_draw", both_draw),
        ("a_draw_only", a_draw_only),
        ("b_draw_only", b_draw_only),
    ]
    total = sum(count for _kind, count in spec)
    if total > 16:
        raise AssertionError("review 合成超过 16 对")
    spec = [(kind, count) for kind, count in spec if kind != "same_loss"]
    spec.append(("same_loss", 16 - sum(count for _kind, count in spec)))
    kinds: list[str] = []
    for kind, count in spec:
        kinds.extend([kind] * count)
    pair_rows = []
    d_value = 0
    counts = {
        "same_win": 0,
        "same_loss": 0,
        "both_draw": 0,
        "a_draw_only": 0,
        "b_draw_only": 0,
    }
    for r, kind in zip(V.VTEACHER_REVIEW_CONTINUATIONS, kinds, strict=True):
        if kind == "B_only_win":
            a_won, b_won, a_out, b_out = False, True, "winner", "winner"
            pair_d, draw_kind = 1, None
        elif kind == "A_only_win":
            a_won, b_won, a_out, b_out = True, False, "winner", "winner"
            pair_d, draw_kind = -1, None
        elif kind == "same_win":
            a_won, b_won, a_out, b_out = True, True, "winner", "winner"
            pair_d, draw_kind = 0, None
            counts["same_win"] += 1
        elif kind == "same_loss":
            a_won, b_won, a_out, b_out = False, False, "winner", "winner"
            pair_d, draw_kind = 0, None
            counts["same_loss"] += 1
        elif kind == "both_draw":
            a_won, b_won, a_out, b_out = None, None, "draw", "draw"
            pair_d, draw_kind = 0, "both"
            counts["both_draw"] += 1
        elif kind == "a_draw_only":
            a_won, b_won, a_out, b_out = None, True, "draw", "winner"
            pair_d, draw_kind = 0, "A_only"
            counts["a_draw_only"] += 1
        else:
            a_won, b_won, a_out, b_out = True, None, "winner", "draw"
            pair_d, draw_kind = 0, "B_only"
            counts["b_draw_only"] += 1
        d_value += pair_d
        pair_rows.append(
            {
                "r": r,
                "A_won": a_won,
                "B_won": b_won,
                "A_outcome": a_out,
                "B_outcome": b_out,
                "draw_kind": draw_kind,
                "D": pair_d,
            }
        )
    draws = counts["both_draw"] + counts["a_draw_only"] + counts["b_draw_only"]
    return {
        "slot_no": point["slot_no"],
        "seed": point["seed"],
        "seq": point["seq"],
        "seat": point["seat"],
        "role": point["role"],
        "pairs": 16,
        "pairs_complete": True,
        "D": d_value,
        "W": wins_b,
        "L": wins_a,
        "same_win": counts["same_win"],
        "same_loss": counts["same_loss"],
        "draws": draws,
        "both_draw": counts["both_draw"],
        "a_draw_only": counts["a_draw_only"],
        "b_draw_only": counts["b_draw_only"],
        "one_sided_draw": counts["a_draw_only"] + counts["b_draw_only"],
        "pair_rows": pair_rows,
    }


def _ticket03_review_fixture(
    *, wins_b: int = 5, wins_a: int = 2
) -> tuple[
    dict[str, object],
    dict[str, object],
    dict[str, object],
    list[dict[str, object]],
]:
    manifest, short_results = _ticket03_choices_fixture()
    choices = V.vteacher_build_choices(manifest=manifest, short_points=short_results)
    reviews = [
        _ticket03_review_result(point, wins_b=wins_b, wins_a=wins_a)
        for point in manifest["points"]
    ]
    return manifest, choices, V.vteacher_build_review(
        manifest=manifest, choices=choices, review_points=reviews
    ), reviews


def test_build_review_and_gate_chain_metrics_and_verdict() -> None:
    manifest, choices, review, _reviews = _ticket03_review_fixture()
    body = {key: value for key, value in review.items() if key != "review_sha256"}
    assert review["review_sha256"] == _canonical_test_digest(body)
    assert review["choices_sha256"] == choices["choices_sha256"]
    assert review["manifest_sha256"] == manifest["manifest_sha256"]
    assert len(review["points"]) == 192
    assert review["summary"]["points"] == 192
    assert review["summary"]["pairs"] == 192 * 16
    assert review["summary"]["D_total"] == 192 * 3
    assert review["summary"]["negative_D_points"] == 0
    V.vteacher_verify_artifact_chain(manifest=manifest, choices=choices, review=review)
    gate = V.vteacher_build_gate(
        manifest=manifest,
        choices=choices,
        review=review,
        data_valid=True,
        budget_ok=True,
    )
    gate_body = {key: value for key, value in gate.items() if key != "gate_sha256"}
    assert gate["gate_sha256"] == _canonical_test_digest(gate_body)
    assert gate["manifest_sha256"] == manifest["manifest_sha256"]
    assert gate["choices_sha256"] == choices["choices_sha256"]
    assert gate["review_sha256"] == review["review_sha256"]
    assert gate["gate"]["effect_positive"] is True
    assert gate["gate"]["pass"] is True
    assert gate["verdict"] == "pass"
    assert gate["pass"] is True
    assert gate["exit_code"] == 0
    assert gate["metrics"]["points"] == 192
    assert gate["metrics"]["denominator"] == 192 * 16
    assert gate["metrics"]["totals"]["C-A"] == 192 * 3
    # C-A = Σ z_i D_i / (16 × 192)，这里 z 全为 1、D_i 全为 3。
    assert gate["metrics"]["values"]["C-A"]["fraction"] == "3/16"
    assert gate["metrics"]["values"]["C-B"]["fraction"] == "0/1"
    assert gate["metrics"]["values"]["B-A"]["fraction"] == "3/16"
    assert gate["metrics"]["switched"] == 192
    assert gate["bootstrap"]["metrics"]["C-A"]["lower_positive"] is True
    assert gate["bootstrap"]["effect_positive"] is True
    assert gate["fallback"]["infeasible"] is False
    assert gate["checks"]["data_valid"] is True
    assert gate["checks"]["budget_ok"] is True
    # 票 03 第 6 条补报：分组指标 / 两半 / 预测与复核分母 / 正负零点 / 回退率。
    assert gate["coverage_sha256"] == manifest["coverage_sha256"]
    assert gate["breakdowns"]["by_role"]["landlord"]["points"] == 64
    assert gate["breakdowns"]["by_action_kind"]["Pass"]["points"] == 192
    assert gate["breakdowns"]["by_phase"]["early"]["points"] == 192
    assert gate["breakdowns"]["by_challenge_scope"]["single"]["points"] == 192
    assert gate["breakdowns"]["by_direct_terminal"]["no_direct_terminal"]["points"] == 192
    assert gate["breakdowns"]["by_fallback"]["no_fallback"]["points"] == 192
    assert gate["breakdowns"]["exploratory"] is True
    assert gate["breakdowns"]["by_role"]["landlord"]["totals"]["C-A"] == 64 * 3
    assert gate["half"]["C"]["both_positive"] == 192
    assert gate["half"]["C0"]["both_negative"] == 192
    assert gate["prediction"]["pairs_total"] == 192 * 8
    assert gate["prediction"]["b_better"] == 192 * 8
    assert gate["prediction"]["ties"] == 0
    assert gate["review_outcomes"]["pairs_total"] == 192 * 16
    assert gate["review_outcomes"]["b_only_wins"] == 192 * 5
    assert gate["review_outcomes"]["a_only_wins"] == 192 * 2
    assert gate["review_outcomes"]["same_loss"] == 192 * 9
    assert gate["review_outcomes"]["decisive_direction_pairs"] == 192 * 7
    assert gate["contribution_counts"]["C-A"]["positive_points"] == 192
    assert gate["contribution_counts"]["B-A"]["positive_points"] == 192
    assert gate["fallback_rate"]["decimal"] == 0.0
    assert gate["point_rates"]["denominator"] == 192
    assert gate["point_rates"]["direct_terminal"]["points"] == 0
    assert gate["point_rates"]["round_boundary"]["points"] == 0
    assert gate["point_rates"]["root_actor_dead"]["points"] == 0
    assert gate["point_rates"]["fallback"]["points"] == 0
    assert gate["breakdowns"]["by_round_boundary"]["no_round_boundary"]["points"] == 192


def test_build_review_keeps_negative_results_and_gate_stops_at_zero_lower() -> None:
    manifest, short_results = _ticket03_choices_fixture()
    choices = V.vteacher_build_choices(manifest=manifest, short_points=short_results)
    # 每个点 D = 0（8 对 A 独赢 + 8 对同类胜负）⇒ 主指标 0，下界 = 0 ⇒ 停。
    reviews = [
        _ticket03_review_result(
            point, wins_b=0, wins_a=0, same_win=4, same_loss=12
        )
        for point in manifest["points"]
    ]
    # 负结果保留：把一个点改为 B 输更多。
    reviews[0] = _ticket03_review_result(
        manifest["points"][0], wins_b=0, wins_a=4, same_win=4, same_loss=8
    )
    review = V.vteacher_build_review(
        manifest=manifest, choices=choices, review_points=reviews
    )
    assert review["points"][0]["D"] == -4
    assert review["summary"]["negative_D_points"] == 1
    assert review["summary"]["D_total"] == -4
    gate = V.vteacher_build_gate(
        manifest=manifest,
        choices=choices,
        review=review,
        data_valid=True,
    )
    assert gate["gate"]["effect_positive"] is False
    assert gate["verdict"] == "evidence_insufficient"
    assert gate["pass"] is False
    assert gate["exit_code"] == V.VTEACHER_EXIT_CODES["evidence_insufficient"]
    assert gate["gate"]["lower"]["decimal"] <= 0.0


def test_gate_stops_when_positive_lower_but_fallbacks_exceed_limit() -> None:
    manifest, short_results = _ticket03_choices_fixture()
    for slot in range(39):
        point = manifest["points"][slot]
        short_results[slot] = _ticket03_short_result(
            point, [None] * 8, [0.2] * 8
        )
    choices = V.vteacher_build_choices(manifest=manifest, short_points=short_results)
    assert choices["summary"]["fallback_points"] == 39
    reviews = [
        _ticket03_review_result(point, wins_b=5, wins_a=2)
        for point in manifest["points"]
    ]
    review = V.vteacher_build_review(
        manifest=manifest, choices=choices, review_points=reviews
    )
    gate = V.vteacher_build_gate(
        manifest=manifest,
        choices=choices,
        review=review,
        data_valid=True,
    )
    assert gate["bootstrap"]["metrics"]["C-A"]["lower_positive"] is True
    assert gate["gate"]["effect_positive"] is True
    assert gate["checks"]["readout_infeasible"] is True
    assert gate["verdict"] == "readout_infeasible"
    assert gate["pass"] is False
    assert gate["exit_code"] == V.VTEACHER_EXIT_CODES["readout_infeasible"]


def test_gate_data_invalid_and_budget_exceeded_do_not_pass() -> None:
    manifest, choices, review, _reviews = _ticket03_review_fixture()
    invalid = V.vteacher_build_gate(
        manifest=manifest,
        choices=choices,
        review=review,
        data_valid=False,
        budget_ok=True,
    )
    assert invalid["verdict"] == "data_invalid"
    assert invalid["pass"] is False and invalid["gate"]["effect_positive"] is True
    assert invalid["exit_code"] == V.VTEACHER_EXIT_CODES["data_invalid"]
    over = V.vteacher_build_gate(
        manifest=manifest,
        choices=choices,
        review=review,
        data_valid=True,
        budget_ok=False,
    )
    assert over["verdict"] == "budget_exceeded"
    assert over["pass"] is False
    assert over["exit_code"] == V.VTEACHER_EXIT_CODES["budget_exceeded"]
    with pytest.raises(ValueError):
        V.vteacher_build_gate(
            manifest=manifest,
            choices=choices,
            review=review,
            data_valid="yes",  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError):
        V.vteacher_build_gate(
            manifest=manifest,
            choices=choices,
            review=review,
            data_valid=True,
            extra_checks={"x": 1},  # type: ignore[dict-item]
        )


@pytest.mark.parametrize(
    "mutate",
    [
        lambda result: result.pop("D"),
        lambda result: result.update({"slot_no": 191}),
        lambda result: result.update({"seed": 1}),
        lambda result: result.update({"pairs_complete": False}),
        lambda result: result.update({"pairs": 15}),
        lambda result: result["pair_rows"].pop(),
        lambda result: result["pair_rows"].append(result["pair_rows"][0]),
        lambda result: result.update({"D": result["D"] + 1}),
        lambda result: result["pair_rows"][0].update({"A_won": None}),
        lambda result: result["pair_rows"][0].update({"A_outcome": "draw"}),
        lambda result: result["pair_rows"][0].update({"D": 5}),
        lambda result: result["pair_rows"][0].update({"r": 499}),
        lambda result: result.update({"W": result["W"] + 1}),
    ],
)
def test_build_review_rejects_incomplete_or_inconsistent_pairs(mutate) -> None:
    from sgs_train.vteacher import VTeacherDataError

    manifest, choices, _review, reviews = _ticket03_review_fixture()
    mutate(reviews[0])
    with pytest.raises(VTeacherDataError) as error:
        V.vteacher_build_review(
            manifest=manifest, choices=choices, review_points=reviews
        )
    assert error.value.reason == "validation_failed"


def test_build_review_rejects_wrong_choices_binding() -> None:
    from sgs_train.vteacher import VTeacherDataError

    manifest, choices, _review, reviews = _ticket03_review_fixture()
    with pytest.raises(VTeacherDataError) as error:
        V.vteacher_build_review(
            manifest=manifest,
            choices={**choices, "choices_sha256": "0" * 64},
            review_points=reviews,
        )
    assert error.value.reason == "validation_failed"


def test_build_choices_accepts_no_review_input() -> None:
    import inspect

    parameters = set(inspect.signature(V.vteacher_build_choices).parameters)
    assert parameters == {"manifest", "short_points"}, (
        "choices 必须只由已冻结 manifest + 短推演结果决定，不能从 review 反读"
    )
    # 没有 choices 时，build_review 也不能凭 review 结果反造选择表。
    manifest, short_results = _ticket03_choices_fixture()
    review_like = V.vteacher_build_choices(manifest=manifest, short_points=short_results)
    assert "D" not in review_like["points"][0]
    assert "review_sha256" not in review_like


def test_budget_check_limits_and_fail_closed() -> None:
    valid = V.vteacher_budget_check(
        total_seconds=28800,
        parent_peak_rss_kb=1024 * 1024,
        worker_peak_rss_kb=512 * 1024,
        branches=9216,
        total_retries=512,
        max_retries_per_branch=1,
        timing_short=48,
        timing_review=96,
        timing_workers=3,
    )
    assert valid["ok"] is True and valid["violations"] == []
    for override in (
        {"total_seconds": 28801},
        {"parent_peak_rss_kb": 1024 * 1024 + 1},
        {"worker_peak_rss_kb": 512 * 1024 + 1},
        {"branches": 9217},
        {"total_retries": 513},
        {"max_retries_per_branch": 2},
        {"timing_short": 47},
        {"timing_review": 95},
        {"timing_workers": 4},
        {"timing_workers": 0},
        {"branches": 143},
    ):
        kwargs = {
            "total_seconds": 28800,
            "parent_peak_rss_kb": 1024 * 1024,
            "worker_peak_rss_kb": 512 * 1024,
            "branches": 9216,
            "total_retries": 512,
            "max_retries_per_branch": 1,
            "timing_short": 48,
            "timing_review": 96,
            "timing_workers": 3,
            **override,
        }
        result = V.vteacher_budget_check(**kwargs)  # type: ignore[arg-type]
        assert result["ok"] is False and result["violations"], override
    with pytest.raises(ValueError):
        V.vteacher_budget_check(
            total_seconds=1,
            parent_peak_rss_kb=1,
            worker_peak_rss_kb=1,
            branches=True,  # type: ignore[arg-type]
            total_retries=0,
            max_retries_per_branch=0,
            timing_short=48,
            timing_review=96,
            timing_workers=3,
        )
    with pytest.raises(ValueError):
        V.vteacher_budget_check(
            total_seconds=float("nan"),
            parent_peak_rss_kb=1,
            worker_peak_rss_kb=1,
            branches=144,
            total_retries=0,
            max_retries_per_branch=0,
            timing_short=48,
            timing_review=96,
            timing_workers=3,
        )


def test_review_order_guard_rejects_premature_review_cache() -> None:
    from sgs_train.vteacher import VTeacherDataError

    V.vteacher_assert_review_order(
        None, review_cache_present=False, review_artifact_present=False
    )
    for kwargs in (
        {"review_cache_present": True},
        {"review_artifact_present": True},
    ):
        with pytest.raises(VTeacherDataError) as premature:
            V.vteacher_assert_review_order(None, **kwargs)
        assert premature.value.reason == "cache_conflict"
    manifest, short_results = _ticket03_choices_fixture()
    choices = V.vteacher_build_choices(manifest=manifest, short_points=short_results)
    V.vteacher_assert_review_order(choices, review_cache_present=True)
    with pytest.raises(VTeacherDataError) as tampered:
        V.vteacher_assert_review_order(
            {**choices, "points": []}, review_cache_present=True
        )
    assert tampered.value.reason == "validation_failed"
    with pytest.raises(ValueError):
        V.vteacher_assert_review_order(
            choices, review_cache_present="yes"  # type: ignore[arg-type]
        )


def test_v16_reference_constants_are_pinned() -> None:
    assert V.VTEACHER_V16_REF == "ai-v16"
    assert V.VTEACHER_V16_HEURISTIC_SHA256.startswith("261d38f")
    assert len(V.VTEACHER_V16_HEURISTIC_SHA256) == 64
    assert V.VTEACHER_V16_WEIGHTS_SHA256.startswith("ac67e2b9")
    assert len(V.VTEACHER_V16_WEIGHTS_SHA256) == 64


def test_point_from_branches_matches_point_rollout() -> None:
    from sgs_train.vteacher import VTeacherDataError

    short_point = V.vteacher_short_rollout_point(
        slot_no=0,
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        expected_candidates=_POINT0["candidates"],
        action_a=_POINT0["actual"],
        action_b=_POINT0["challenge"],
        role="landlord",
    )
    rebuilt_short = V.vteacher_short_point_from_branches(
        slot_no=0,
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        expected_candidates=_POINT0["candidates"],
        action_a=_POINT0["actual"],
        action_b=_POINT0["challenge"],
        branches=short_point["branches"],
        role="landlord",
    )
    for key in (
        "d",
        "d0",
        "C",
        "C0",
        "C_raw",
        "C0_raw",
        "root_actor_dead",
        "fallback_reasons",
        "c0_fallback_reasons",
        "forced_a",
        "branches_count",
        "root_v",
    ):
        assert rebuilt_short[key] == short_point[key], key
    with pytest.raises(VTeacherDataError):
        V.vteacher_short_point_from_branches(
            slot_no=0,
            seed=_POINT0["seed"],
            seq=_POINT0["seq"],
            seat=_POINT0["seat"],
            expected_candidates=_POINT0["candidates"],
            action_a=_POINT0["actual"],
            action_b=_POINT0["challenge"],
            branches=list(short_point["branches"])[:-1],
            role="landlord",
        )
    review_point = V.vteacher_review_point(
        slot_no=0,
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        expected_candidates=_POINT0["candidates"],
        action_a=_POINT0["actual"],
        action_b=_POINT0["challenge"],
        role="landlord",
    )
    rebuilt_review = V.vteacher_review_point_from_branches(
        slot_no=0,
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        expected_candidates=_POINT0["candidates"],
        action_a=_POINT0["actual"],
        action_b=_POINT0["challenge"],
        branches=review_point["rows"],
        role="landlord",
    )
    for key in (
        "D",
        "W",
        "L",
        "same_win",
        "same_loss",
        "draws",
        "both_draw",
        "a_draw_only",
        "b_draw_only",
        "one_sided_draw",
        "pairs_complete",
        "pair_rows",
    ):
        assert rebuilt_review[key] == review_point[key], key
    tampered = copy.deepcopy(list(review_point["rows"]))
    tampered[0]["continuation_seed"] = 0
    with pytest.raises(VTeacherDataError):
        V.vteacher_review_point_from_branches(
            slot_no=0,
            seed=_POINT0["seed"],
            seq=_POINT0["seq"],
            seat=_POINT0["seat"],
            expected_candidates=_POINT0["candidates"],
            action_a=_POINT0["actual"],
            action_b=_POINT0["challenge"],
            branches=tampered,
            role="landlord",
        )


def test_short_branch_rebuilds_candidates_from_actual_state_not_cached_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sgs_train.vteacher import VTeacherHiddenExclusion

    prefix, _view = _replay_fixture(**_POINT0)
    engine = prefix["engine"]
    original_build = engine._build_query
    calls = {"count": 0}

    def tampered_build(*args: object, **kwargs: object) -> object:
        query = original_build(*args, **kwargs)  # type: ignore[misc]
        calls["count"] += 1
        other_seat = 1 if int(_POINT0["seat"]) == 0 else 0
        other_view = project(
            engine.state,
            other_seat,
            concealed_processing=engine.processing_concealed,  # type: ignore[attr-defined]
        )
        return query.model_copy(update={"view": other_view})  # type: ignore[attr-defined]

    engine._build_query = tampered_build  # type: ignore[attr-defined]
    monkeypatch.setattr(
        V,
        "vteacher_replay_prefix",
        lambda **kwargs: prefix,
    )
    with pytest.raises(VTeacherHiddenExclusion) as error:
        V.vteacher_short_branch(
            seed=_POINT0["seed"],
            seq=_POINT0["seq"],
            seat=_POINT0["seat"],
            action_text=_POINT0["actual"],
            expected_candidates=_POINT0["candidates"],
            action_label="A",
            role="landlord",
            research_slot_no=0,
            j=0,
            sample_hidden=True,
        )
    assert error.value.reason == "sampling_mismatch"
    assert calls["count"] == 1


def test_gate_quota_incomplete_is_not_hardcoded_true() -> None:
    manifest, choices, review, _reviews = _ticket03_review_fixture()
    gate = V.vteacher_build_gate(
        manifest=manifest,
        choices=choices,
        review=review,
        data_valid=True,
        quota_complete=False,
        budget_ok=True,
    )
    assert gate["verdict"] == "quota_incomplete"
    assert gate["pass"] is False
    assert gate["checks"]["quota_complete"] is False
    assert gate["gate"]["quota_complete"] is False
    assert gate["exit_code"] == V.VTEACHER_EXIT_CODES["quota_incomplete"]
    with pytest.raises(ValueError):
        V.vteacher_build_gate(
            manifest=manifest,
            choices=choices,
            review=review,
            data_valid=True,
            quota_complete=1,  # type: ignore[arg-type]
        )


def test_build_manifest_validates_batch_seed_membership_when_given() -> None:
    from sgs_train.vteacher import VTeacherDataError

    kwargs = _ticket03_manifest_kwargs()
    seeds = list(range(100000, 100600))
    manifest = V.vteacher_build_manifest(
        **kwargs,  # type: ignore[arg-type]
        batch_seeds=seeds,
    )
    assert manifest["manifest_sha256"]
    with pytest.raises(VTeacherDataError) as outside:
        V.vteacher_build_manifest(
            **kwargs,  # type: ignore[arg-type]
            batch_seeds=[seed + 1 for seed in seeds],
        )
    assert outside.value.reason == "validation_failed"
    with pytest.raises(VTeacherDataError):
        V.vteacher_build_manifest(
            **kwargs,  # type: ignore[arg-type]
            batch_seeds=[*seeds[:-1], seeds[0]],
        )
    with pytest.raises(VTeacherDataError):
        V.vteacher_build_manifest(
            **kwargs,  # type: ignore[arg-type]
            batch_seeds=seeds[:-1],
        )
    # 不给 batch_seeds 时保持原有行为（通用 builder 不强行知道登记批）。
    V.vteacher_build_manifest(**kwargs)  # type: ignore[arg-type]


def test_choices_reports_round_boundary_and_direct_terminal_shares() -> None:
    manifest, results = _ticket03_choices_fixture()
    # 点 0 的一条分支带 round_boundary；点 1 的 16 条分支改成直接终局。
    results[0]["branches"][0]["flags"] = {"round_boundary": True}
    terminal = _ticket03_short_result(
        manifest["points"][1], [0.0] * 8, [0.0] * 8
    )
    for branch in terminal["branches"]:
        branch.update(
            kind="terminal",
            u=1.0,
            u0=1.0,
            reason=None,
            u0_reason=None,
            root_actor_dead=False,
        )
    results[1] = terminal
    choices = V.vteacher_build_choices(manifest=manifest, short_points=results)
    assert choices["points"][0]["round_boundary_branches"] == 1
    assert choices["points"][0]["short_round_boundary"] is True
    assert choices["points"][1]["short_direct_terminal"] is True
    assert choices["points"][1]["short_terminal_branches"] == 16
    assert choices["summary"]["round_boundary_points"] == 1
    assert choices["summary"]["round_boundary_branches"] == 1
    assert choices["summary"]["round_boundary_point_rate"] == pytest.approx(1 / 192)
    assert choices["summary"]["direct_terminal_points"] == 1
    assert choices["summary"]["direct_terminal_point_rate"] == pytest.approx(1 / 192)
    review = V.vteacher_build_review(
        manifest=manifest,
        choices=choices,
        review_points=[
            _ticket03_review_result(point) for point in manifest["points"]
        ],
    )
    gate = V.vteacher_build_gate(
        manifest=manifest, choices=choices, review=review, data_valid=True
    )
    assert gate["point_rates"]["round_boundary"]["points"] == 1
    assert gate["point_rates"]["round_boundary"]["branches"] == 1
    assert gate["point_rates"]["direct_terminal"]["points"] == 1
    assert gate["breakdowns"]["by_round_boundary"]["round_boundary"]["points"] == 1
    assert gate["breakdowns"]["by_direct_terminal"]["direct_terminal"]["points"] == 1


# ---------------------------------------------------------------------------
# 10. H1 / 02a：观测点、四层摘要、驱动隔离、H1 选择（不跑正式 H1 批）
# ---------------------------------------------------------------------------


def _h1_observe(
    engine: Engine,
    players: list[object],
    *,
    h0_turn_seq: int,
    root_seat: int = 0,
    prior_steps: int = 0,
    step_limit: int | None = None,
) -> tuple[V.VTeacherNextActorTurnEndObserver, int]:
    asks = [0]
    wrapped = [_CountingPlayer(player, asks) for player in players]
    observer = V.VTeacherNextActorTurnEndObserver(
        engine,
        h0_turn_seq=h0_turn_seq,
        root_seat=root_seat,
        prior_steps=prior_steps,
        step_limit=step_limit,
        ask_limit=None,
        ask_count=lambda: asks[0],
    )
    engine.run(wrapped, stop_when=observer)
    return observer, asks[0]


def test_h1_observer_goes_to_next_actor_turn_end() -> None:
    engine = _two_player_engine()
    players: list[object] = [PassPlayer(), PassPlayer()]
    _park_play(engine, players, 0)
    end = _find_action(engine.pending, lambda action: isinstance(action, EndPhase))
    assert end is not None
    h0, hits, h0_turn_seq = _observe_injected(engine, end, players)
    assert h0.hit and hits == 1
    h1, _asks = _h1_observe(engine, players, h0_turn_seq=h0_turn_seq)
    assert h1.hit and not h1.dirty and h1.limit_kind is None
    assert h1.target_started is True
    assert h1.target_turn_seq == h0_turn_seq + 1
    assert h1.target_actor_seat == 1
    assert h1.same_actor is False
    assert V.vteacher_idle_problems(engine) == []


def test_h1_observer_same_actor_extra_turn() -> None:
    engine = _two_player_engine(extra_turns=(0,), seed=3)
    players: list[object] = [PassPlayer(), PassPlayer()]
    _park_play(engine, players, 0)
    end = _find_action(engine.pending, lambda action: isinstance(action, EndPhase))
    assert end is not None
    h0, hits, h0_turn_seq = _observe_injected(engine, end, players)
    assert h0.hit and hits == 1
    h1, _asks = _h1_observe(engine, players, h0_turn_seq=h0_turn_seq)
    assert h1.hit and not h1.dirty and h1.limit_kind is None
    assert h1.target_started is True
    assert h1.target_turn_seq == h0_turn_seq + 1
    assert h1.target_actor_seat == 0
    assert h1.same_actor is True


def test_h1_observer_step_limit_uses_prior_steps() -> None:
    engine = _two_player_engine()
    players: list[object] = [PassPlayer(), PassPlayer()]
    _park_play(engine, players, 0)
    end = _find_action(engine.pending, lambda action: isinstance(action, EndPhase))
    assert end is not None
    h0, _hits, h0_turn_seq = _observe_injected(engine, end, players)
    assert h0.hit
    h1, _asks = _h1_observe(
        engine, players, h0_turn_seq=h0_turn_seq, prior_steps=100, step_limit=101
    )
    assert h1.limit_kind == "steps"
    assert h1.hit is False


def test_h1_layers_split_history_state_v_input_and_driver() -> None:
    from ai_eval.qreadout import q_state_features
    from sgs.state import PlayerPublic

    _prefix, view = _replay_fixture(**_POINT0)
    layers = V.vteacher_h1_layers(view, include_values=True)
    assert layers["schema"] == "vteacher-h1-layers-v2"
    state = layers["L1"]["state"]
    for forbidden in (
        "public_counts",
        "public_history",
        "processing",
        "processing_concealed",
        "borrowed_hand",
        "turn_seq",
        "round",
        "turn_extra",
        "extra_turns_pending",
        "round_boundary",
        "round_advanced",
    ):
        assert forbidden not in state
    assert state["processing_count"] == len(view.processing)
    assert "self_card_use_counts" in state
    assert set(state["players"][0]) == set(PlayerPublic.model_fields)
    assert set(layers["L2"]["value"]) == {"public_counts", "public_history"}
    assert layers["L3"]["features"] == q_state_features(view)
    assert set(layers["L1"]["groups"]) == {
        "view",
        "turn",
        "zones",
        "players",
        "self_hand",
        "self_counts",
        "visible_cards",
    }
    driver = V.vteacher_h1_driver_boundary(
        _prefix["engine"],
        root_round=int(_prefix["engine"].state.round),
        h0_turn_seq=int(_prefix["engine"].state.turn_seq),
        root_turn_extra=bool(_prefix["engine"].state.turn_extra),
        root_seat=0,
    )
    assert set(driver) == {
        "turn_seq",
        "round",
        "turn_extra",
        "extra_turns_pending",
        "round_boundary",
        "round_advanced",
    }


def test_h1_single_branch_integration() -> None:
    branch = V.vteacher_short_branch(
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        action_text=_POINT0["actual"],
        expected_candidates=_POINT0["candidates"],
        action_label="A",
        role=_POINT0["role"],
        research_slot_no=0,
        j=0,
        sample_hidden=True,
        observe_next_actor=True,
    )
    assert "h1" in branch and isinstance(branch["h1"], dict)
    assert branch["h1"]["kind"] in ("boundary", "terminal", "fallback")
    assert branch["h1"]["steps"] >= branch["steps"]
    assert branch["h0_layers"]["L1"]["sha256"]
    assert set(branch["h0_driver"]) == {
        "turn_seq",
        "round",
        "turn_extra",
        "extra_turns_pending",
        "round_boundary",
        "round_advanced",
    }
    if branch["h1"]["kind"] == "boundary":
        assert branch["h1"]["layers"]["L4"]["readable"] is True
        assert branch["h1"]["target_actor_seat"] in (0, 1, 2)


def _h1_readout_fixture(v: float = 0.5) -> dict[str, Any]:
    return {
        "root_seat": 0,
        "camp": "landlord",
        "side": "enemy",
        "v": v,
        "p_landlord": v,
        "p_farmer": 1.0 - v,
        "p_actor_side": v,
    }


def _h1_features_fixture() -> dict[str, float]:
    return {"s|deck_count": 10.0}


def _h1_layer_bundle(kind: str, *, reason: str | None = None, v: float = 0.5) -> dict[str, Any]:
    features = _h1_features_fixture()
    readout = _h1_readout_fixture(v) if kind == "boundary" else None
    l4_payload = {
        "schema": "vteacher-h1-l4-v1",
        "readable": kind == "boundary",
        "v": v if kind == "boundary" else None,
        "readout": readout,
        "reason": None if kind == "boundary" else (reason or ("direct_terminal" if kind == "terminal" else "readout_unavailable")),
    }
    return {
        "schema": "vteacher-h1-layers-v2",
        "L1": {
            "sha256": "b" * 64,
            "groups": {
                "view": "c" * 64,
                "turn": "c" * 64,
                "zones": "c" * 64,
                "players": "c" * 64,
                "self_hand": "c" * 64,
                "self_counts": "c" * 64,
                "visible_cards": "c" * 64,
            },
        },
        "L2": {"sha256": "d" * 64},
        "L3": {
            "sha256": V._canonical_value_digest(features, name="L3_q_state_features"),
            "features": features,
        },
        "L4": {
            **l4_payload,
            "sha256": V._canonical_value_digest(l4_payload, name="L4_v"),
        },
    }


def _h1_layers_v1(layers: Mapping[str, Any]) -> dict[str, Any]:
    """把当前 v2 摘要降成合法的 v1（旧六分组），用于历史/混用边界测试。"""
    legacy = copy.deepcopy(dict(layers))
    legacy["schema"] = "vteacher-h1-layers-v1"
    legacy["L1"]["groups"].pop("self_counts")
    return legacy


def _h1_driver_fixture() -> dict[str, Any]:
    return {
        "turn_seq": 2,
        "round": 1,
        "turn_extra": False,
        "extra_turns_pending": 0,
        "round_boundary": False,
        "round_advanced": False,
    }


def _h1_branch_for_point(point: Mapping[str, Any], label: str, j: int) -> dict[str, Any]:
    action = point["actual"] if label == "A" else point["challenge"]
    readout = _h1_readout_fixture(0.5)
    return {
        "seed": point["seed"],
        "seq": point["seq"],
        "seat": point["seat"],
        "role": point["role"],
        "r": None,
        "slot": label,
        "action": action,
        "action_index": list(point["candidates"]).index(action),
        "j": j,
        "sample_hidden": True,
        "kind": "boundary",
        "reason": None,
        "u": 0.5,
        "u0": 0.5,
        "u0_reason": None,
        "v": 0.5,
        "readout": readout,
        "terminal": None,
        "direct_terminal": False,
        "boundary_hit": True,
        "boundary_dirty": False,
        "limit_exceeded": False,
        "root_actor_dead": False,
        "flags": {"root_turn_seq": 1},
        "prefix_steps": 1,
        "prefix_asks": 0,
        "steps": 10,
        "asks": 1,
        "root_v": 0.5,
        "root_side": "enemy",
        "root_camp": "landlord",
        "root_reading_failure": None,
        "h0_layers": _h1_layer_bundle("boundary", v=0.5),
        "h0_driver": _h1_driver_fixture(),
        "h1": {
            "kind": "boundary",
            "u": 0.5,
            "v": 0.5,
            "readout": readout,
            "terminal": None,
            "reason": None,
            "direct_terminal": False,
            "boundary_hit": True,
            "boundary_dirty": False,
            "limit_exceeded": False,
            "root_actor_dead": False,
            "flags": {},
            "steps": 20 + j,
            "asks": 2,
            "target_turn_seq": 2,
            "target_actor_seat": 1,
            "same_actor": False,
            "same_as_h0": False,
            "target_missing": False,
            "layers": _h1_layer_bundle("boundary", v=0.5),
            "driver": _h1_driver_fixture(),
        },
    }


def _set_h1_boundary(branch: dict[str, Any], v: float) -> None:
    branch["h1"].update(
        u=v,
        v=v,
        readout=_h1_readout_fixture(v),
        layers=_h1_layer_bundle("boundary", v=v),
    )


def test_h1_point_builder_uses_h1_u_and_no_c0() -> None:
    point = _POINT0
    branches = []
    for j in range(8):
        a = _h1_branch_for_point(point, "A", j)
        b = _h1_branch_for_point(point, "B", j)
        _set_h1_boundary(a, 0.4)
        _set_h1_boundary(b, 0.6)
        branches.extend((a, b))
    result = V.vteacher_h1_point_from_branches(
        slot_no=0,
        seed=point["seed"],
        seq=point["seq"],
        seat=point["seat"],
        expected_candidates=point["candidates"],
        action_a=point["actual"],
        action_b=point["challenge"],
        branches=branches,
        role=point["role"],
    )
    assert result["C"] == "B" and result["z"] == 1
    assert result["d"] == [pytest.approx(0.2)] * 8
    assert "C0" not in result and "C0_raw" not in result
    assert result["h1_direct_terminal"] is False


def test_h1_point_builder_requires_both_halves_and_keeps_fallback() -> None:
    point = _POINT0
    branches = []
    for j in range(8):
        a = _h1_branch_for_point(point, "A", j)
        b = _h1_branch_for_point(point, "B", j)
        _set_h1_boundary(a, 0.4)
        _set_h1_boundary(b, 0.6 if j < 4 else 0.3)
        branches.extend((a, b))
    result = V.vteacher_h1_point_from_branches(
        slot_no=0,
        seed=point["seed"],
        seq=point["seq"],
        seat=point["seat"],
        expected_candidates=point["candidates"],
        action_a=point["actual"],
        action_b=point["challenge"],
        branches=branches,
        role=point["role"],
    )
    assert result["C"] == "A" and result["z"] == 0
    # fallback: H1 分支 u=None；H1 选择保留 A，回退原因保留在点内。
    a = _h1_branch_for_point(point, "A", 0)
    b = _h1_branch_for_point(point, "B", 0)
    for branch in (a, b):
        branch["h1"].update(
            kind="fallback",
            u=None,
            v=None,
            readout=None,
            reason="h1_boundary_dirty",
            boundary_hit=False,
            boundary_dirty=True,
            layers=None,
            target_turn_seq=None,
            target_actor_seat=None,
            same_actor=False,
        )
    fallback_result = V.vteacher_h1_point_from_branches(
        slot_no=0,
        seed=point["seed"],
        seq=point["seq"],
        seat=point["seat"],
        expected_candidates=point["candidates"],
        action_a=point["actual"],
        action_b=point["challenge"],
        branches=[a, b] + branches[2:],
        role=point["role"],
    )
    assert fallback_result["C"] == "A" and fallback_result["z"] == 0
    assert "h1_boundary_dirty" in fallback_result["fallback_reasons"]


def test_h1_point_builder_rejects_missing_pair() -> None:
    point = _POINT0
    branches = []
    for j in range(8):
        a = _h1_branch_for_point(point, "A", j)
        b = _h1_branch_for_point(point, "B", j)
        branches.extend((a, b))
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_point_from_branches(
            slot_no=0,
            seed=point["seed"],
            seq=point["seq"],
            seat=point["seat"],
            expected_candidates=point["candidates"],
            action_a=point["actual"],
            action_b=point["challenge"],
            branches=branches[:-1],
            role=point["role"],
        )


def test_h1_l1_ignores_history_while_l2_changes() -> None:
    _prefix, view = _replay_fixture(**_POINT0)
    history_changed = view.model_copy(update={"public_history": ()})
    before = V.vteacher_h1_layers(view, include_values=True)
    after = V.vteacher_h1_layers(history_changed, include_values=True)
    assert before["L1"]["sha256"] == after["L1"]["sha256"]
    assert before["L1"]["groups"] == after["L1"]["groups"]
    assert before["L2"]["sha256"] != after["L2"]["sha256"]
    assert before["L3"]["sha256"] == after["L3"]["sha256"]


def test_h1_point_builder_root_dead_and_direct_split() -> None:
    point = _POINT0
    branches = []
    for j in range(8):
        a = _h1_branch_for_point(point, "A", j)
        b = _h1_branch_for_point(point, "B", j)
        _set_h1_boundary(a, 0.4)
        _set_h1_boundary(b, 0.8)
        if j == 0:
            b["h1"].update(
                kind="terminal",
                direct_terminal=True,
                u=1.0,
                v=None,
                readout=None,
                terminal={
                    "kind": "terminal",
                    "reason": None,
                    "u": 1.0,
                    "outcome": "winner",
                    "winner_side": "enemy",
                    "winners": [0],
                    "won": True,
                },
                layers=_h1_layer_bundle("terminal"),
            )
        branches.extend((a, b))
    direct = V.vteacher_h1_point_from_branches(
        slot_no=0,
        seed=point["seed"],
        seq=point["seq"],
        seat=point["seat"],
        expected_candidates=point["candidates"],
        action_a=point["actual"],
        action_b=point["challenge"],
        branches=branches,
        role=point["role"],
    )
    assert direct["h1_direct_terminal"] is True
    assert direct["C"] == "B"
    # 阵亡点强制 A，不因 U 有利而换招。
    dead = []
    for j in range(8):
        a = _h1_branch_for_point(point, "A", j)
        b = _h1_branch_for_point(point, "B", j)
        for branch in (a, b):
            branch["h1"].update(
                root_actor_dead=True,
                u=None,
                v=None,
                readout=None,
                reason="root_actor_dead",
                kind="fallback",
                layers=_h1_layer_bundle("fallback", reason="root_actor_dead"),
            )
        dead.extend((a, b))
    dead_result = V.vteacher_h1_point_from_branches(
        slot_no=0,
        seed=point["seed"],
        seq=point["seq"],
        seat=point["seat"],
        expected_candidates=point["candidates"],
        action_a=point["actual"],
        action_b=point["challenge"],
        branches=dead,
        role=point["role"],
    )
    assert dead_result["C"] == "A"
    assert dead_result["z"] == 0
    assert "root_actor_dead" in dead_result["fallback_reasons"]


def test_h1_point_builder_rejects_unknown_fallback_reason() -> None:
    point = _POINT0
    branches = []
    for j in range(8):
        a = _h1_branch_for_point(point, "A", j)
        b = _h1_branch_for_point(point, "B", j)
        if j == 0:
            for branch in (a, b):
                branch["h1"].update(
                    kind="fallback",
                    u=None,
                    v=None,
                    readout=None,
                    reason="not_a_reason",
                    layers=None,
                )
        branches.extend((a, b))
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_point_from_branches(
            slot_no=0,
            seed=point["seed"],
            seq=point["seq"],
            seat=point["seat"],
            expected_candidates=point["candidates"],
            action_a=point["actual"],
            action_b=point["challenge"],
            branches=branches,
            role=point["role"],
        )


def test_h1_l4_has_independent_digest_and_unreadable_reason() -> None:
    readable = V._vteacher_h1_l4(
        {"kind": "boundary", "v": 0.4, "readout": {"v": 0.4}, "reason": None}
    )
    assert readable["readable"] is True and readable["reason"] is None
    assert len(readable["sha256"]) == 64
    terminal = V._vteacher_h1_l4(
        {"kind": "terminal", "v": None, "readout": None, "reason": None}
    )
    assert terminal["readable"] is False
    assert terminal["reason"] == "direct_terminal"
    assert len(terminal["sha256"]) == 64 and terminal["sha256"] != readable["sha256"]
    fallback = V._vteacher_h1_l4(
        {"kind": "fallback", "v": None, "readout": None, "reason": "root_actor_dead"}
    )
    assert fallback["readable"] is False and fallback["reason"] == "root_actor_dead"


def _alternate_public_field(player, name):
    """给一个 exclude 字段换一个**类型合法**的替代值（01a：不靠非法值碰运气）。"""
    if name == "armor":
        return player.armor + 99
    if name == "charge_points":
        return player.charge_points + 1
    if name == "sealed_zones":
        return () if player.sealed_zones else ("judge_1",)
    if name == "hero_zone_count":
        return player.hero_zone_count + 1
    if name in {"chained", "flipped", "wine_active", "zhichi_active"}:
        return not getattr(player, name)
    if name == "markers":
        if player.markers:
            return ()
        return (Marker(name="probe", source_seat=0, source_skill_id="probe", count=1),)
    if name == "hero":
        return "probe_other" if player.hero != "probe_other" else "probe_next"
    if name == "kingdom":
        return Kingdom.WEI if player.kingdom is not Kingdom.WEI else Kingdom.SHU
    if name == "gender":
        return Gender.MALE if player.gender is not Gender.MALE else Gender.FEMALE
    raise AssertionError(f"未覆盖的 exclude 字段：{name}")


def test_h1_l1_captures_each_player_public_field_change() -> None:
    from sgs.state import PlayerPublic

    _prefix, view = _replay_fixture(**_POINT0)
    missing = [
        name
        for name in PlayerPublic.model_fields
        if name not in view.players[0].model_dump()
    ]
    assert set(missing) == {
        "armor",
        "charge_points",
        "sealed_zones",
        "hero_zone_count",
        "chained",
        "flipped",
        "wine_active",
        "zhichi_active",
        "markers",
        "hero",
        "kingdom",
        "gender",
    }
    base = V.vteacher_h1_layers(view)["L1"]["sha256"]
    for name in missing:
        changed = _alternate_public_field(view.players[0], name)
        player = view.players[0].model_copy(update={name: changed})
        changed_view = view.model_copy(update={"players": (player,) + tuple(view.players[1:])})
        assert V.vteacher_h1_layers(changed_view)["L1"]["sha256"] != base, name


def test_h1_l1_self_card_use_counts_changes_total_and_its_group() -> None:
    _prefix, view = _replay_fixture(**_POINT0)
    base = V.vteacher_h1_layers(view)

    changed_view = view.model_copy(
        update={"self_card_use_counts": (("slash", 1),)}
    )
    changed = V.vteacher_h1_layers(changed_view)

    assert changed["L1"]["sha256"] != base["L1"]["sha256"]
    assert (
        changed["L1"]["groups"]["self_counts"]
        != base["L1"]["groups"]["self_counts"]
    )
    assert (
        changed["L1"]["groups"]["players"] == base["L1"]["groups"]["players"]
    )


def test_h1_layers_problem_accepts_v1_historical_and_v2_current() -> None:
    v2 = _h1_layer_bundle("terminal")
    assert V._h1_layers_problem(v2, kind="terminal") is None

    v1 = {
        **v2,
        "schema": "vteacher-h1-layers-v1",
        "L1": {
            **v2["L1"],
            "groups": {
                name: digest
                for name, digest in v2["L1"]["groups"].items()
                if name != "self_counts"
            },
        },
    }
    assert V._h1_layers_problem(v1, kind="terminal") is None


def test_h1_observer_target_missing_is_reachable() -> None:
    from types import SimpleNamespace

    class FakeEngine:
        finished = False
        pending = None

        def __init__(self) -> None:
            self.state = SimpleNamespace(turn_seq=2, turn_seat=None, players=())

        _turn_pc = 1

    observer = V.VTeacherNextActorTurnEndObserver(
        FakeEngine(), h0_turn_seq=1, root_seat=0
    )
    assert observer() is True
    assert observer.target_missing is True
    assert observer.target_turn_seq == 2
    assert observer.target_actor_seat is None


def test_h1_observer_flip_skip() -> None:
    engine = _two_player_engine()
    engine.set_flipped(None, 1, True)
    players: list[object] = [PassPlayer(), PassPlayer()]
    _park_play(engine, players, 0)
    end = _find_action(engine.pending, lambda action: isinstance(action, EndPhase))
    assert end is not None
    h0, _hits, h0_turn_seq = _observe_injected(engine, end, players)
    assert h0.hit
    h1, _asks = _h1_observe(engine, players, h0_turn_seq=h0_turn_seq)
    assert h1.hit and h1.target_actor_seat == 0
    assert h1.target_turn_seq == h0_turn_seq + 1


def test_h1_observer_extra_turn_actor() -> None:
    engine = _two_player_engine(extra_turns=(1,))
    players: list[object] = [PassPlayer(), PassPlayer()]
    _park_play(engine, players, 0)
    end = _find_action(engine.pending, lambda action: isinstance(action, EndPhase))
    assert end is not None
    h0, _hits, h0_turn_seq = _observe_injected(engine, end, players)
    assert h0.hit
    h1, _asks = _h1_observe(engine, players, h0_turn_seq=h0_turn_seq)
    assert h1.hit and h1.target_actor_seat == 1
    assert h1.same_actor is False


def test_h1_ask_limit_exact_over_and_prefix_isolation() -> None:
    def run(limit: int | None) -> dict[str, object]:
        return V.vteacher_short_branch(
            seed=_POINT0["seed"],
            seq=_POINT0["seq"],
            seat=_POINT0["seat"],
            action_text=_POINT0["actual"],
            expected_candidates=_POINT0["candidates"],
            action_label="A",
            role=_POINT0["role"],
            research_slot_no=0,
            j=0,
            sample_hidden=True,
            observe_next_actor=True,
            h1_ask_limit=limit,
        )

    base = run(None)
    total_asks = int(base["h1"]["asks"])  # type: ignore[index]
    assert base["h0_asks"] > 0 and base["prefix_asks"] > 0
    exact = run(total_asks)
    assert exact["h1"]["kind"] == "boundary"  # type: ignore[index]
    over = run(total_asks - 1)
    assert over["h1"]["kind"] == "fallback"  # type: ignore[index]
    assert over["h1"]["reason"] in (  # type: ignore[index]
        "h1_limit_exceeded",
        "limit_exceeded",
    )


def test_h1_branch_contract_rejects_contradictions() -> None:
    point = _POINT0
    branch = _h1_branch_for_point(point, "A", 0)
    broken = copy.deepcopy(branch)
    broken["h1"]["v"] = None
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)
    broken = copy.deepcopy(branch)
    broken["h1"].update(kind="terminal", direct_terminal=False)
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)
    broken = copy.deepcopy(branch)
    broken["h1"].update(kind="fallback", u=None, reason="root_actor_dead")
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)
    broken = copy.deepcopy(branch)
    broken["h1"]["layers"] = None
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)
    broken = copy.deepcopy(branch)
    broken["h1"].update(kind="fallback", u=None, v=None, readout=None, reason="unknown", layers=None)
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)


def test_h1_branch_contract_rejects_bad_layer_shapes_and_digests() -> None:
    branch = _h1_branch_for_point(_POINT0, "A", 0)
    mutations = (
        lambda b: b["h0_layers"]["L1"].update(groups=[]),
        lambda b: b["h0_layers"]["L1"]["groups"].pop("view"),
        lambda b: b["h0_layers"]["L1"]["groups"].update(extra="0" * 64),
        lambda b: b["h0_layers"]["L1"]["groups"].update(view="z" * 64),
        lambda b: b["h0_layers"]["L1"].update(sha256="z" * 64),
        lambda b: b["h0_layers"]["L2"].update(sha256="0" * 63 + "z"),
        lambda b: b["h0_layers"]["L3"].update(sha256="Z" * 64),
        lambda b: b["h0_layers"]["L4"].update(sha256="0" * 63 + " "),
    )
    for mutate in mutations:
        broken = copy.deepcopy(branch)
        mutate(broken)
        with pytest.raises(V.VTeacherDataError):
            V.vteacher_h1_branch_contract(broken)


def test_h1_branch_contract_rejects_v1_v2_mix() -> None:
    branch = _h1_branch_for_point(_POINT0, "A", 0)
    branch["h0_layers"] = _h1_layers_v1(branch["h0_layers"])
    with pytest.raises(V.VTeacherDataError, match="schema 混用"):
        V.vteacher_h1_branch_contract(branch)


def test_h1_point_rejects_v1_v2_mix() -> None:
    point = _POINT0
    branches = []
    for j in range(8):
        branches.extend(
            (
                _h1_branch_for_point(point, "A", j),
                _h1_branch_for_point(point, "B", j),
            )
        )
    branches[0]["h0_layers"] = _h1_layers_v1(branches[0]["h0_layers"])
    branches[0]["h1"]["layers"] = _h1_layers_v1(branches[0]["h1"]["layers"])
    with pytest.raises(V.VTeacherDataError, match="schema 混用"):
        V.vteacher_h1_point_from_branches(
            slot_no=0,
            seed=point["seed"],
            seq=point["seq"],
            seat=point["seat"],
            expected_candidates=point["candidates"],
            action_a=point["actual"],
            action_b=point["challenge"],
            branches=branches,
            role=point["role"],
        )


def test_h1_branch_contract_accepts_target_missing_fallback() -> None:
    point = _POINT0
    branch = _h1_branch_for_point(point, "A", 0)
    branch["h1"].update(
        kind="fallback",
        u=None,
        v=None,
        readout=None,
        reason="h1_target_missing",
        target_missing=True,
        target_turn_seq=2,
        target_actor_seat=None,
        same_actor=False,
        layers=None,
        boundary_hit=False,
    )
    V.vteacher_h1_branch_contract(branch)


def test_h1_feature_schema_exception_is_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise ValueError("schema boom")

    monkeypatch.setattr(V, "vteacher_h1_layers", boom)
    with pytest.raises(ValueError, match="schema boom"):
        V.vteacher_short_branch(
            seed=_POINT0["seed"],
            seq=_POINT0["seq"],
            seat=_POINT0["seat"],
            action_text=_POINT0["actual"],
            expected_candidates=_POINT0["candidates"],
            action_label="A",
            role=_POINT0["role"],
            research_slot_no=0,
            j=0,
            sample_hidden=True,
            observe_next_actor=True,
        )


def test_h1_hidden_leak_two_worlds_and_consumed_streams(monkeypatch: pytest.MonkeyPatch) -> None:
    _base_prefix, base_view = _replay_fixture(**_POINT0)
    plan = V.vteacher_hidden_plan(base_view, pack_card_count=160)
    unknown = list(plan["unknown"])
    perm_a = list(reversed(unknown))
    perm_b = unknown[1:] + unknown[:1]
    world = {"name": "A"}
    samples: dict[str, list[tuple[int, int, tuple[int, ...]]]] = {"A": [], "B": []}
    fork_hidden: dict[str, set[tuple[int, ...]]] = {"A": set(), "B": set()}
    original_replay = V.vteacher_replay_prefix
    original_sample = V.vteacher_sample_hidden

    def spy_sample(plan_obj: object, *, slot_no: int, j: int) -> tuple[int, ...]:
        value = original_sample(plan_obj, slot_no=slot_no, j=j)  # type: ignore[arg-type]
        samples[world["name"]].append((slot_no, j, value))
        return value

    def fake_replay_prefix(**kwargs: object) -> dict[str, object]:
        name = world["name"]
        prefix = original_replay(seed=_POINT0["seed"], seq=_POINT0["seq"], seat=_POINT0["seat"])
        engine = prefix["engine"]
        view = project(engine.state, _POINT0["seat"], concealed_processing=engine.processing_concealed)
        V.vteacher_apply_hidden(
            engine, plan, perm_a if name == "A" else perm_b, view=view
        )
        assert V.vteacher_view_snapshot(view) == V.vteacher_view_snapshot(base_view)
        fork_hidden[name].add(tuple(V._slot_card_ids(engine, plan)))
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
        return V.vteacher_short_branch(
            seed=_POINT0["seed"],
            seq=_POINT0["seq"],
            seat=_POINT0["seat"],
            action_text=_POINT0["actual"],
            expected_candidates=_POINT0["candidates"],
            action_label="A",
            role=_POINT0["role"],
            research_slot_no=0,
            j=0,
            sample_hidden=True,
            observe_next_actor=True,
        )

    a = run_world("A")
    b = run_world("B")
    assert fork_hidden["A"] == {tuple(perm_a)}
    assert fork_hidden["B"] == {tuple(perm_b)}
    assert fork_hidden["A"] != fork_hidden["B"]
    assert len(samples["A"]) == len(samples["B"]) == 1
    assert samples["A"] == samples["B"]
    a_clean = {k: v for k, v in a.items() if k != "timings"}
    b_clean = {k: v for k, v in b.items() if k != "timings"}
    assert a_clean == b_clean
    assert a["h1"]["layers"] == b["h1"]["layers"]  # type: ignore[index]


def _load_h1_verify():
    from sgs_train import vteacher_verify

    return vteacher_verify


def _h0_verify_point() -> dict[str, object]:
    point = dict(_POINT0)
    point["slot_no"] = 0
    point["actual"] = {
        "action": _POINT0["actual"],
        "index": list(_POINT0["candidates"]).index(_POINT0["actual"]),
    }
    point["challenge"] = {
        "action": _POINT0["challenge"],
        "index": list(_POINT0["candidates"]).index(_POINT0["challenge"]),
    }
    return point


def _h0_verify_entries() -> list[dict[str, object]]:
    point = dict(_POINT0)
    entries = []
    for j in range(8):
        for label in ("A", "B"):
            branch = _h1_branch_for_point(point, label, j)
            branch.pop("h1", None)
            branch.pop("h0_layers", None)
            branch.pop("h0_driver", None)
            entries.append(
                {
                    "slot_no": 0,
                    "action_slot": label,
                    "j": j,
                    "seed": point["seed"],
                    "seq": point["seq"],
                    "seat": point["seat"],
                    "role": point["role"],
                    "r": None,
                    "error": None,
                    "branch": branch,
                }
            )
    return entries


def test_h1_verify_entries_fault_injection() -> None:
    module = _load_h1_verify()
    manifest = {"points": [_h0_verify_point()]}
    entries = _h0_verify_entries()
    branches = module.validate_h0_entries(
        entries, manifest, source="raw", expected_slots={0}
    )
    assert len(branches) == 16
    bad = copy.deepcopy(entries)
    bad[0]["error"] = "boom"
    with pytest.raises(ValueError, match="带 error"):
        module.validate_h0_entries(bad, manifest, source="raw", expected_slots={0})
    bad = copy.deepcopy(entries)
    bad[1]["slot_no"] = 0
    bad[1]["action_slot"] = "A"
    bad[1]["j"] = 0
    with pytest.raises(ValueError, match="重复键"):
        module.validate_h0_entries(bad, manifest, source="raw", expected_slots={0})
    bad = copy.deepcopy(entries)
    bad[0]["branch"]["action_index"] = 99
    with pytest.raises(ValueError, match="任务绑定"):
        module.validate_h0_entries(bad, manifest, source="raw", expected_slots={0})
    with pytest.raises(ValueError, match="缺配对"):
        module.validate_h0_entries(entries[:-1], manifest, source="raw", expected_slots={0})


def test_h1_verify_h0_checkpoint_fault_injection() -> None:
    module = _load_h1_verify()
    manifest = {"points": [_h0_verify_point()]}
    entries = _h0_verify_entries()
    h0_branches = module.validate_h0_entries(
        entries, manifest, source="raw", expected_slots={0}
    )
    expected = module.short_expected_keys({0})
    h1_entries = []
    for entry in entries:
        branch = copy.deepcopy(entry["branch"])
        branch["h1"] = {}
        h1_entries.append({**entry, "branch": branch})
    assert module.verify_h1_h0_checkpoints(
        h1_entries, h0_branches, expected_keys=expected
    )["checked"] == 16
    with pytest.raises(ValueError, match="输入为空"):
        module.verify_h1_h0_checkpoints([], h0_branches, expected_keys=expected)
    with pytest.raises(ValueError, match="预期键集合"):
        module.verify_h1_h0_checkpoints(h1_entries, h0_branches, expected_keys=set())
    # 重复替缺：删掉一个键，再复制另一个键。
    bad = [entry for entry in h1_entries if (entry["slot_no"], entry["action_slot"], entry["j"]) != (0, "B", 7)]
    bad.append(copy.deepcopy(h1_entries[0]))
    with pytest.raises(ValueError, match="重复键"):
        module.verify_h1_h0_checkpoints(bad, h0_branches, expected_keys=expected)
    # 缺支
    with pytest.raises(ValueError, match="缺支"):
        module.verify_h1_h0_checkpoints(h1_entries[:-1], h0_branches, expected_keys=expected)
    # 任务错绑
    bad = copy.deepcopy(h1_entries)
    bad[0]["seed"] = bad[0]["seed"] + 1
    with pytest.raises(ValueError, match="seed"):
        module.verify_h1_h0_checkpoints(bad, h0_branches, expected_keys=expected)
    # 字段缺失
    bad = copy.deepcopy(h1_entries)
    del bad[0]["branch"]["u"]
    with pytest.raises(ValueError, match="缺字段"):
        module.verify_h1_h0_checkpoints(bad, h0_branches, expected_keys=expected)
    # 任务字段与 H0/外层错绑
    for name, value in (
        ("slot", "B"),
        ("j", 7),
        ("action", "tampered"),
        ("action_index", 99),
        ("sample_hidden", False),
    ):
        bad = copy.deepcopy(h1_entries)
        bad[0]["branch"][name] = value
        with pytest.raises(ValueError, match=f"任务 {name}"):
            module.verify_h1_h0_checkpoints(bad, h0_branches, expected_keys=expected)
    # U 回证失败
    bad = copy.deepcopy(h1_entries)
    bad[0]["branch"]["u"] = 0.9
    with pytest.raises(ValueError, match="回证失败"):
        module.verify_h1_h0_checkpoints(bad, h0_branches, expected_keys=expected)


def test_h1_verify_pricing_links_fault_injection() -> None:
    module = _load_h1_verify()
    manifest = {
        "manifest_sha256": "m",
        "environment_sha256": "e",
    }
    choices = {
        "choices_sha256": "c",
        "manifest_sha256": "m",
        "environment_sha256": "e",
    }
    pricing = {
        "manifest_sha256": "m",
        "choices_sha256": "c",
        "environment_sha256": "e",
    }
    module.verify_pricing_links(manifest, choices, pricing)
    pricing["choices_sha256"] = "other"
    with pytest.raises(ValueError, match="摘要关联失败"):
        module.verify_pricing_links(manifest, choices, pricing)


def test_h1_observer_round_boundary() -> None:
    state = build_state(
        pack=_PACK_108,
        seats=[SeatSpec(hand=(_DODGE[0],)), SeatSpec(hand=(_DODGE[1],))],
        deck=deck_excluding(_PACK_108, _DODGE[0], _DODGE[1]),
        turn_seat=1,
        rule_config=_no_identity_rule(),
    )
    engine = Engine.from_state(state, seed=7)
    players: list[object] = [PassPlayer(), PassPlayer()]
    _park_play(engine, players, 1)
    end = _find_action(engine.pending, lambda action: isinstance(action, EndPhase))
    assert end is not None
    h0, _hits, h0_turn_seq = _observe_injected(engine, end, players)
    assert h0.hit
    h1, _asks = _h1_observe(engine, players, h0_turn_seq=h0_turn_seq, root_seat=1)
    assert h1.hit and h1.target_actor_seat == 0
    assert h1.target_turn_seq == h0_turn_seq + 1


def test_h1_observer_dead_target_skipped() -> None:
    state = build_state(
        pack=_PACK_108,
        seats=[
            SeatSpec(hand=(_DODGE[0],)),
            SeatSpec(hand=(_DODGE[1],)),
            SeatSpec(hand=(_DODGE[2],)),
        ],
        deck=deck_excluding(_PACK_108, _DODGE[0], _DODGE[1], _DODGE[2]),
        turn_seat=0,
        rule_config=_pve3_rule(),
    )
    state.player(1).alive = False
    engine = Engine.from_state(state, seed=9)
    players: list[object] = [PassPlayer(), PassPlayer(), PassPlayer()]
    _park_play(engine, players, 0)
    end = _find_action(engine.pending, lambda action: isinstance(action, EndPhase))
    assert end is not None
    h0, _hits, h0_turn_seq = _observe_injected(engine, end, players)
    assert h0.hit
    h1, _asks = _h1_observe(engine, players, h0_turn_seq=h0_turn_seq)
    assert h1.hit and h1.target_actor_seat == 2


def test_h1_point_builder_keeps_a_on_legal_draw() -> None:
    point = _POINT0
    branches = []
    for j in range(8):
        for label in ("A", "B"):
            branch = _h1_branch_for_point(point, label, j)
            branch["h1"].update(
                kind="fallback",
                u=None,
                v=None,
                readout=None,
                reason="legal_draw",
                direct_terminal=True,
                boundary_hit=False,
                boundary_dirty=False,
                limit_exceeded=False,
                root_actor_dead=False,
                layers=_h1_layer_bundle("fallback", reason="legal_draw"),
                terminal={
                    "kind": "fallback",
                    "reason": "legal_draw",
                    "u": None,
                    "outcome": "draw",
                    "draw_reason": "round_limit",
                },
                target_turn_seq=None,
                target_actor_seat=None,
                same_actor=False,
                same_as_h0=False,
                target_missing=False,
            )
            branches.append(branch)
    result = V.vteacher_h1_point_from_branches(
        slot_no=0,
        seed=point["seed"],
        seq=point["seq"],
        seat=point["seat"],
        expected_candidates=point["candidates"],
        action_a=point["actual"],
        action_b=point["challenge"],
        branches=branches,
        role=point["role"],
    )
    assert result["C"] == "A" and result["z"] == 0
    assert "legal_draw" in result["fallback_reasons"]


def test_h1_branch_contract_rejects_u_v_out_of_range() -> None:
    point = _POINT0
    branch = _h1_branch_for_point(point, "A", 0)
    broken = copy.deepcopy(branch)
    broken["h1"]["u"] = 1.5
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)
    broken = copy.deepcopy(branch)
    broken["h1"]["v"] = -0.1
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)


def test_h1_verify_outer_task_binding_faults() -> None:
    module = _load_h1_verify()
    manifest = {"points": [_h0_verify_point()]}
    entries = _h0_verify_entries()
    for name in ("seed", "seq", "seat", "role", "r"):
        bad = copy.deepcopy(entries)
        bad[0][name] = "bad" if name == "role" else (1 if name == "seat" else 0)
        with pytest.raises(ValueError, match=name):
            module.validate_h0_entries(bad, manifest, source="raw", expected_slots={0})
    bad = copy.deepcopy(entries)
    bad[0]["branch"]["r"] = 7
    with pytest.raises(ValueError, match="任务绑定"):
        module.validate_h0_entries(bad, manifest, source="raw", expected_slots={0})


def test_h1_verify_stage_expected_keys_and_full_3072() -> None:
    module = _load_h1_verify()
    timing_keys = module.short_expected_keys({0, 64, 128})
    formal_keys = module.short_expected_keys(set(range(192)) - {0, 64, 128})
    assert len(timing_keys) == 48 and len(formal_keys) == 3024
    assert not (timing_keys & formal_keys)
    assert len(timing_keys | formal_keys) == 3072
    point = _POINT0
    h0_branches: dict[tuple[int, str, int], dict[str, object]] = {}
    h1_entries: list[dict[str, object]] = []
    for key in sorted(timing_keys | formal_keys):
        slot, label, j = key
        branch = _h1_branch_for_point(point, label, j)
        h0_branches[key] = copy.deepcopy(branch)
        h1_entries.append(
            {
                "slot_no": slot,
                "action_slot": label,
                "j": j,
                "seed": branch["seed"],
                "seq": branch["seq"],
                "seat": branch["seat"],
                "role": branch["role"],
                "r": None,
                "error": None,
                "branch": branch,
            }
        )
    timing = [entry for entry in h1_entries if (entry["slot_no"], entry["action_slot"], entry["j"]) in timing_keys]
    formal = [entry for entry in h1_entries if (entry["slot_no"], entry["action_slot"], entry["j"]) in formal_keys]
    report = module.verify_h1_h0_stages(
        timing_entries=timing, formal_entries=formal, h0_branches=h0_branches
    )
    assert report["timing"]["checked"] == 48
    assert report["formal"]["checked"] == 3024
    assert report["covered"] == report["expected_total"] == 3072


def test_h1_h0_fallback_pipeline_synthetic_slot71(monkeypatch: pytest.MonkeyPatch) -> None:
    """生成器 → 契约 → H1 点选择：合成槽 71 的 dirty / limit / legal_draw（不跑正式槽 71）。"""
    point = _POINT0

    def make_branch(case: str, label: str, j: int) -> dict[str, Any]:
        action = point["actual"] if label == "A" else point["challenge"]
        kwargs: dict[str, Any] = {}
        if case == "limit":
            kwargs.update(step_limit=1)
        if case == "legal_draw":
            original = V._short_branch_classify

            def force(**classify_kwargs: Any) -> dict[str, Any]:
                result = original(**classify_kwargs)
                engine = classify_kwargs.get("engine")
                if engine is not None and not getattr(engine, "finished", False):
                    engine.finished = True
                    result = {
                        **result,
                        "kind": "fallback",
                        "reason": "legal_draw",
                        "u": None,
                        "u0": None,
                        "u0_reason": "legal_draw",
                        "v": None,
                        "readout": None,
                        "terminal": {
                            "kind": "fallback",
                            "reason": "legal_draw",
                            "u": None,
                            "outcome": "draw",
                            "draw_reason": "round_limit",
                        },
                        "direct_terminal": True,
                        "boundary_hit": False,
                        "boundary_dirty": False,
                        "dirty_problems": [],
                        "limit_exceeded": False,
                        "root_actor_dead": False,
                        "camp_extinct_unfinished": False,
                    }
                return result

            monkeypatch.setattr(V, "_short_branch_classify", force)
        branch = V.vteacher_short_branch(
            seed=point["seed"],
            seq=point["seq"],
            seat=point["seat"],
            action_text=action,
            expected_candidates=point["candidates"],
            action_label=label,
            role=point["role"],
            research_slot_no=71,
            j=j,
            sample_hidden=True,
            observe_next_actor=True,
            **kwargs,
        )
        if case == "legal_draw":
            monkeypatch.undo()
        return branch

    def run_case(case: str) -> dict[str, Any]:
        if case == "dirty":
            monkeypatch.setattr(V, "vteacher_idle_problems", lambda engine: ["move_pending=3"])
        branches = [
            make_branch(case, label, j)
            for j in range(8)
            for label in ("A", "B")
        ]
        for branch in branches:
            assert branch["h1"]["target_missing"] is False  # type: ignore[index]
            V.vteacher_h1_branch_contract(branch)
        result = V.vteacher_h1_point_from_branches(
            slot_no=71,
            seed=point["seed"],
            seq=point["seq"],
            seat=point["seat"],
            expected_candidates=point["candidates"],
            action_a=point["actual"],
            action_b=point["challenge"],
            branches=branches,
            role=point["role"],
        )
        assert result["C"] == "A"
        return result

    for case in ("dirty", "limit", "legal_draw"):
        result = run_case(case)
        assert result["forced_a"] is True or result["C"] == "A"
        if case == "dirty":
            assert "h0_boundary_dirty" in result["fallback_reasons"]
            monkeypatch.undo()
        elif case == "limit":
            assert "h0_limit_exceeded" in result["fallback_reasons"]
        else:
            assert "legal_draw" in result["fallback_reasons"]


def _h1_terminal_branch(*, won: bool, winner_side: str, u: float | None = None) -> dict[str, Any]:
    branch = _h1_branch_for_point(_POINT0, "A", 0)
    if u is None:
        u = 1.0 if won else 0.0
    branch["h1"].update(
        kind="terminal",
        u=u,
        v=None,
        readout=None,
        reason=None,
        direct_terminal=True,
        boundary_hit=False,
        layers=_h1_layer_bundle("terminal"),
        terminal={
            "kind": "terminal",
            "reason": None,
            "u": u,
            "outcome": "winner",
            "winner_side": winner_side,
            "winners": [0 if winner_side == "enemy" else 1],
            "won": won,
        },
        target_turn_seq=None,
        target_actor_seat=None,
        same_actor=False,
        same_as_h0=False,
        target_missing=False,
    )
    return branch


def _h1_legal_draw_branch() -> dict[str, Any]:
    branch = _h1_branch_for_point(_POINT0, "A", 0)
    branch["h1"].update(
        kind="fallback",
        u=None,
        v=None,
        readout=None,
        reason="legal_draw",
        direct_terminal=True,
        boundary_hit=False,
        layers=_h1_layer_bundle("fallback", reason="legal_draw"),
        terminal={
            "kind": "fallback",
            "reason": "legal_draw",
            "u": None,
            "outcome": "draw",
            "draw_reason": "round_limit",
        },
        target_turn_seq=None,
        target_actor_seat=None,
        same_actor=False,
        same_as_h0=False,
        target_missing=False,
    )
    return branch


def test_h1_contract_boundary_cross_field_rejections() -> None:
    branch = _h1_branch_for_point(_POINT0, "A", 0)
    V.vteacher_h1_branch_contract(branch)
    broken = copy.deepcopy(branch)
    broken["h1"]["boundary_hit"] = False
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)
    broken = copy.deepcopy(branch)
    broken["h1"]["u"] = 0.6
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)
    broken = copy.deepcopy(branch)
    broken["u"] = 0.6
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)
    broken = copy.deepcopy(branch)
    broken["h1"]["readout"]["p_farmer"] = 0.6
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)
    broken = copy.deepcopy(branch)
    broken["h1"]["readout"]["p_actor_side"] = 0.4
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)


def test_h1_contract_terminal_and_legal_draw_labels() -> None:
    good = _h1_terminal_branch(won=True, winner_side="enemy", u=1.0)
    V.vteacher_h1_branch_contract(good)
    loss = _h1_terminal_branch(won=False, winner_side="ally", u=0.0)
    V.vteacher_h1_branch_contract(loss)
    broken = _h1_terminal_branch(won=False, winner_side="enemy", u=1.0)
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)
    broken = _h1_terminal_branch(won=True, winner_side="ally", u=1.0)
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)
    missing_u = copy.deepcopy(good)
    del missing_u["h1"]["terminal"]["u"]
    with pytest.raises(V.VTeacherDataError, match="u"):
        V.vteacher_h1_branch_contract(missing_u)
    draw = _h1_legal_draw_branch()
    V.vteacher_h1_branch_contract(draw)
    missing_terminal = copy.deepcopy(draw)
    del missing_terminal["h1"]["terminal"]
    with pytest.raises(V.VTeacherDataError, match="terminal"):
        V.vteacher_h1_branch_contract(missing_terminal)
    missing_u = copy.deepcopy(draw)
    del missing_u["h1"]["terminal"]["u"]
    with pytest.raises(V.VTeacherDataError, match="u"):
        V.vteacher_h1_branch_contract(missing_u)
    missing_row_u = copy.deepcopy(draw)
    del missing_row_u["h1"]["u"]
    with pytest.raises(V.VTeacherDataError, match="u 键"):
        V.vteacher_h1_branch_contract(missing_row_u)
    null_terminal = copy.deepcopy(draw)
    null_terminal["h1"]["terminal"] = None
    with pytest.raises(V.VTeacherDataError, match="terminal"):
        V.vteacher_h1_branch_contract(null_terminal)
    for field, value in (("winner_side", "enemy"), ("winners", [0]), ("won", True), ("won", False)):
        contradictory = copy.deepcopy(draw)
        contradictory["h1"]["terminal"][field] = value
        with pytest.raises(V.VTeacherDataError, match="胜方"):
            V.vteacher_h1_branch_contract(contradictory)
    row_winner = copy.deepcopy(draw)
    row_winner["h1"]["winner_side"] = "enemy"
    with pytest.raises(V.VTeacherDataError, match="胜方"):
        V.vteacher_h1_branch_contract(row_winner)


def test_h1_contract_l3_l4_structure_and_digest_rejections() -> None:
    branch = _h1_branch_for_point(_POINT0, "A", 0)
    layers = branch["h1"]["layers"]
    broken = copy.deepcopy(branch)
    broken["h1"]["layers"]["L3"]["features"] = {}
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)
    broken = copy.deepcopy(branch)
    broken["h1"]["layers"]["L3"]["features"]["s|public_history"] = 1.0
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)
    broken = copy.deepcopy(branch)
    broken["h1"]["layers"]["L3"]["features"]["s|deck_count"] = 11.0
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)
    broken = copy.deepcopy(branch)
    broken["h1"]["layers"]["L4"]["sha256"] = "f" * 64
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)
    broken = copy.deepcopy(branch)
    l4 = broken["h1"]["layers"]["L4"]
    l4["readout"] = {**l4["readout"], "v": 0.6}
    payload = {
        "schema": l4["schema"],
        "readable": l4["readable"],
        "v": l4["v"],
        "readout": l4["readout"],
        "reason": l4["reason"],
    }
    l4["sha256"] = V._canonical_value_digest(payload, name="L4_v")
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)
    assert layers["L3"]["features"]


def test_h1_point_builder_rejects_u_only_change_that_would_switch() -> None:
    point = _POINT0
    branches = []
    for j in range(8):
        a = _h1_branch_for_point(point, "A", j)
        b = _h1_branch_for_point(point, "B", j)
        _set_h1_boundary(a, 0.4)
        _set_h1_boundary(b, 0.6)
        branches.extend((a, b))
    base = V.vteacher_h1_point_from_branches(
        slot_no=0,
        seed=point["seed"],
        seq=point["seq"],
        seat=point["seat"],
        expected_candidates=point["candidates"],
        action_a=point["actual"],
        action_b=point["challenge"],
        branches=branches,
        role=point["role"],
    )
    assert base["C"] == "B"
    # 只改 U（V/readout/L4 不动）会让 A 的 d 变正、可能错误换招；契约必须拒绝。
    branches[0]["h1"]["u"] = 0.9
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_point_from_branches(
            slot_no=0,
            seed=point["seed"],
            seq=point["seq"],
            seat=point["seat"],
            expected_candidates=point["candidates"],
            action_a=point["actual"],
            action_b=point["challenge"],
            branches=branches,
            role=point["role"],
        )


def test_h1_contract_v_and_l4_v_consistency() -> None:
    branch = _h1_branch_for_point(_POINT0, "A", 0)
    broken = copy.deepcopy(branch)
    broken["h1"]["v"] = 0.6
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)
    broken = copy.deepcopy(branch)
    l4 = broken["h1"]["layers"]["L4"]
    l4["v"] = 0.6
    payload = {
        "schema": l4["schema"],
        "readable": l4["readable"],
        "v": l4["v"],
        "readout": l4["readout"],
        "reason": l4["reason"],
    }
    l4["sha256"] = V._canonical_value_digest(payload, name="L4_v")
    with pytest.raises(V.VTeacherDataError):
        V.vteacher_h1_branch_contract(broken)


def test_h1_generator_r_only_for_h1() -> None:
    h0 = V.vteacher_short_branch(
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        action_text=_POINT0["actual"],
        expected_candidates=_POINT0["candidates"],
        action_label="A",
        role=_POINT0["role"],
        research_slot_no=0,
        j=0,
        sample_hidden=True,
    )
    assert "r" not in h0
    h1 = V.vteacher_short_branch(
        seed=_POINT0["seed"],
        seq=_POINT0["seq"],
        seat=_POINT0["seat"],
        action_text=_POINT0["actual"],
        expected_candidates=_POINT0["candidates"],
        action_label="A",
        role=_POINT0["role"],
        research_slot_no=0,
        j=0,
        sample_hidden=True,
        observe_next_actor=True,
    )
    assert h1["r"] is None
    assert h1["h1"]["target_turn_seq"] is not None  # type: ignore[index]


def test_h1_generator_directly_enters_h0_checkpoint() -> None:
    module = _load_h1_verify()
    point = _POINT0
    branches: list[dict[str, object]] = []
    for j in range(8):
        for label in ("A", "B"):
            action = point["actual"] if label == "A" else point["challenge"]
            branches.append(
                V.vteacher_short_branch(
                    seed=point["seed"],
                    seq=point["seq"],
                    seat=point["seat"],
                    action_text=action,
                    expected_candidates=point["candidates"],
                    action_label=label,
                    role=point["role"],
                    research_slot_no=0,
                    j=j,
                    sample_hidden=True,
                    observe_next_actor=True,
                )
            )
    entries = []
    h0_branches = {}
    for branch in branches:
        key = (0, str(branch["slot"]), int(branch["j"]))
        assert branch["r"] is None  # 生成器自己给出，不手工补
        h0_branches[key] = branch
        entries.append(
            {
                "slot_no": 0,
                "action_slot": branch["slot"],
                "j": branch["j"],
                "seed": branch["seed"],
                "seq": branch["seq"],
                "seat": branch["seat"],
                "role": branch["role"],
                "r": branch["r"],
                "error": None,
                "branch": branch,
            }
        )
    report = module.verify_h1_h0_checkpoints(
        entries, h0_branches, expected_keys=module.short_expected_keys({0})
    )
    assert report == {"checked": 16, "matches": True, "expected": 16}

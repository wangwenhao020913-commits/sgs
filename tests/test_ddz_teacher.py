"""ai-v18 票 02：教师小样的**纯函数 / 确定性**测试（`tools/sgs_train/ddz_fit.py`）。

重活（重放 500 副、9,600 分支 rollout、诊断原型）不进本文件、也不进 `run_all.sh`：这里只钉
「签前写死的口径」——种子 4:1 切分、类型 / 阶段分层与配额、可见等价类与策略签名、分数带、
备选抽取、软标签、留一副外 / 单副占比的放大门判词、分身份 yield。全部**纯函数、固定种子、
同输入恒同输出**。
"""

from __future__ import annotations

import copy
import json
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from ai_eval import stats as ai_stats  # noqa: E402
from sgs.agents import weights  # noqa: E402
from sgs.state import QueryKind  # noqa: E402
from sgs_train import ddz_fit  # noqa: E402


# ---------------------------------------------------------------------------
# 预注册常量（票面写死的阈值；看结果不改）
# ---------------------------------------------------------------------------


def test_preregistered_teacher_constants_are_pinned():
    assert ddz_fit.VALIDATION_STRIDE == 5
    assert ddz_fit.SCREENING_PER_ROLE == {"play": 40, "respond_rescue": 20, "skill_resource": 20}
    assert ddz_fit.SCREENING_PER_DEAL == 2
    assert ddz_fit.REVIEW_PER_DEAL == 1
    assert ddz_fit.HIGH_POTENTIAL_TOTAL == 40
    assert ddz_fit.CONTROL_TOTAL == 40
    # 分数带 = 一个特征盒子的宽度（8.0 分）
    assert ddz_fit.SCORE_BAND == weights.CORRECTION_BOX / weights.WEIGHT_SCALE == 8.0
    assert ddz_fit.CORRECTION_UNIT == ddz_fit.SCORE_BAND
    assert ddz_fit.SCREENING_CONTINUATIONS == 8
    assert ddz_fit.REVIEW_CONTINUATIONS == 24
    assert ddz_fit.MIN_POSITIVE_DEALS == 10
    assert ddz_fit.MAX_SINGLE_DEAL_SHARE == 0.25
    assert ddz_fit.CLUSTER_BOOTSTRAP_RESAMPLES == 2000
    assert ddz_fit.CLUSTER_BOOTSTRAP_SEED == ai_stats.BOOTSTRAP_SEED
    # 8 / 24 条续播在新域里、互不重叠，也避开 ai-v17 recon 用过的 r=0..15
    screening = set(
        range(ddz_fit.SCREENING_CONTINUATION_OFFSET, ddz_fit.SCREENING_CONTINUATION_OFFSET + 8)
    )
    review = set(
        range(ddz_fit.REVIEW_CONTINUATION_OFFSET, ddz_fit.REVIEW_CONTINUATION_OFFSET + 24)
    )
    assert len(screening) == 8 and len(review) == 24
    assert not (screening & review)
    assert not ((screening | review) & set(range(16)))


# ---------------------------------------------------------------------------
# 种子切分 / 分层
# ---------------------------------------------------------------------------


def test_seed_split_is_deterministic_4_to_1_and_disjoint():
    seeds = list(range(1, 501))
    fit, validation = ddz_fit.split_seeds(seeds)
    assert (len(fit), len(validation)) == (400, 100)
    assert set(fit) | set(validation) == set(seeds)
    assert not (set(fit) & set(validation))
    assert list(fit) == sorted(fit) and list(validation) == sorted(validation)
    # 规则写死：升序后第 5、10、…、500 颗进内部验证侧
    assert validation == tuple(range(5, 501, 5))
    # 输入顺序无关、同输入同输出
    assert ddz_fit.split_seeds(reversed(seeds)) == (fit, validation)
    with pytest.raises(ValueError):
        ddz_fit.split_seeds([1, 1, 2])


def test_query_types_are_a_closed_partition_of_all_query_kinds():
    kinds = {kind.name for kind in QueryKind}
    assert kinds == set(ddz_fit.QUERY_TYPE_OF_KIND)  # 新增询问类型必须登记，否则 fail-closed
    for kind in kinds:
        assert ddz_fit.query_type(kind) in ddz_fit.QUERY_TYPES
    assert ddz_fit.query_type("PLAY_PHASE") == "play"
    for name in ("RESPOND", "DODGE", "PEACH"):
        assert ddz_fit.query_type(name) == "respond_rescue"
    for name in ("SKILL_ACTIVATION", "SELECT_CARDS", "SELECT_OPTION", "SELECT_OPTIONS", "DISCARD"):
        assert ddz_fit.query_type(name) == "skill_resource"
    with pytest.raises(ValueError):
        ddz_fit.query_type("NOT_A_KIND")


def test_phase_thirds_and_screening_quota_plan():
    assert [ddz_fit.phase_of(index, 9) for index in range(9)] == [
        "opening",
        "opening",
        "opening",
        "middle",
        "middle",
        "middle",
        "endgame",
        "endgame",
        "endgame",
    ]
    assert ddz_fit.phase_of(0, 1) == "opening"
    with pytest.raises(ValueError):
        ddz_fit.phase_of(9, 9)
    with pytest.raises(ValueError):
        ddz_fit.phase_of(0, 0)
    # 格内按阶段三等分，余数按 开局 → 中盘 → 残局 各 +1
    assert ddz_fit.phase_quotas(40) == {"opening": 14, "middle": 13, "endgame": 13}
    assert ddz_fit.phase_quotas(20) == {"opening": 7, "middle": 7, "endgame": 6}
    plan = ddz_fit.screening_quota_plan()
    assert sum(plan.values()) == 240
    for role in ddz_fit.ROLES:
        assert sum(value for (r, _t, _p), value in plan.items() if r == role) == 80
        for qtype, quota in ddz_fit.SCREENING_PER_ROLE.items():
            layers = [v for (r, t, _p), v in plan.items() if r == role and t == qtype]
            assert sum(layers) == quota
            assert max(layers) - min(layers) <= 1  # 阶段尽量均衡


# ---------------------------------------------------------------------------
# 动作签名 / 可见等价类
# ---------------------------------------------------------------------------


def test_action_signature_distinguishes_card_target_options_and_pass():
    card = {"type": "basic", "name": "杀", "suit": "spade", "rank": 7}
    base = {"kind": "UseCard", "card": card, "targets": [1]}
    signature = ddz_fit.action_signature
    assert signature(base) == signature(json.loads(json.dumps(base)))
    assert signature(base) != signature({**base, "targets": [2]})
    assert signature(base) != signature({**base, "targets": [1, 2]})
    assert signature(base) != signature({**base, "card": {**card, "name": "闪"}})
    # 签名只看牌名（花色 / 点数 / 实体牌 id 不进签名）
    assert signature(base) == signature({**base, "card": {**card, "suit": "heart", "rank": 2}})
    assert signature({"kind": "Pass"}) != signature(base)
    assert signature({"kind": "Pass"}) != signature({"kind": "EndPhase"})
    assert signature({"kind": "SelectCards", "picks": [0]}) != signature(
        {"kind": "SelectCards", "picks": [0, 1]}
    )
    assert signature({"kind": "SelectOptions", "choices": ["a"]}) != signature(
        {"kind": "SelectOptions", "choices": ["a", "b"]}
    )
    assert signature({"kind": "ActivateSkill", "skill_id": "s1"}) != signature(
        {"kind": "ActivateSkill", "skill_id": "s2"}
    )
    assert signature({"kind": "SelectOption", "choice": "a"}) != signature(
        {"kind": "SelectOption", "choice": "b"}
    )


def test_visible_class_merges_hidden_slots_and_duplicate_card_faces():
    hidden = (None, None, None)
    pick = lambda index: {"kind": "SelectCards", "picks": [index]}  # noqa: E731
    assert ddz_fit.visible_class(pick(0), slots=hidden) == ddz_fit.visible_class(
        pick(2), slots=hidden
    )
    assert ddz_fit.visible_class(pick(0), slots=hidden) != ddz_fit.visible_class(
        {"kind": "SelectCards", "picks": [0, 1]}, slots=hidden
    )
    # 可见牌面不同 = 不同类（可见有别的 SELECT_CARDS 不合并）
    visible = (("basic", "杀", "spade", 7), None, ("basic", "闪", "heart", 2))
    assert ddz_fit.visible_class(pick(0), slots=visible) != ddz_fit.visible_class(
        pick(2), slots=visible
    )
    # 隐藏槽位在 ArrangeCards 里一律记 *：互换隐藏槽 = 同类
    arrange = {"kind": "ArrangeCards", "order": [0, 1], "split": 1}
    assert ddz_fit.visible_class(arrange, slots=hidden) == ddz_fit.visible_class(
        {"kind": "ArrangeCards", "order": [1, 0], "split": 1}, slots=hidden
    )
    # 同牌面的两张实体牌 = 同类（不读 card_id）
    left = {"type": "basic", "name": "杀", "suit": "spade", "rank": 7, "card_id": 11}
    right = {"type": "basic", "name": "杀", "suit": "spade", "rank": 7, "card_id": 12}
    use = lambda card: {  # noqa: E731
        "kind": "UseCard",
        "card": card,
        "targets": [0],
    }
    assert ddz_fit.visible_class(use(left)) == ddz_fit.visible_class(use(right))
    # ActivateSkill.picks 是牌 id：认得出可见牌面就按牌面合并 / 区分
    cards = {11: ["basic", "杀", "spade", 7], 12: ["basic", "闪", "heart", 2]}
    first = {"kind": "ActivateSkill", "skill_id": "s", "choices": [], "picks": [11]}
    second = {"kind": "ActivateSkill", "skill_id": "s", "choices": [], "picks": [12]}
    assert ddz_fit.visible_class(first, cards=cards) != ddz_fit.visible_class(
        second, cards=cards
    )
    same = {11: ["basic", "杀", "spade", 7], 13: ["basic", "杀", "spade", 7]}
    third = {"kind": "ActivateSkill", "skill_id": "s", "choices": [], "picks": [13]}
    assert ddz_fit.visible_class(first, cards=same) == ddz_fit.visible_class(third, cards=same)


# ---------------------------------------------------------------------------
# 分数带 / 备选抽取
# ---------------------------------------------------------------------------


def _row(index, action, cls, signature, score):
    return {
        "index": index,
        "action": action,
        "class": cls,
        "signature": signature,
        "v16_score": score,
    }


def test_band_representatives_fold_classes_and_apply_the_score_band():
    rows = [
        _row(0, '{"kind":"Pass"}', "A", "pass", 5.0),
        _row(1, '{"kind":"Pass"}', "A", "pass", 4.9),
        _row(2, '{"kind":"X"}', "B", "x", 0.0),  # 差 5 分：带内
        _row(3, '{"kind":"Y"}', "C", "y", -5.0),  # 差 10 分：带外
        _row(4, '{"kind":"Z","t":1}', "D", "z", -3.0),
        _row(5, '{"kind":"Z","t":0}', "D", "z", -2.0),
    ]
    representatives = ddz_fit.band_representatives(rows, 0)
    assert [row["index"] for row in representatives] == [2, 5]
    # 同类只留一个固定代表（canonical JSON 最小：'{"kind":"Z","t":0}' < '{"kind":"Z","t":1}'）
    assert representatives[1]["class"] == "D"
    assert all(row["class"] != "A" for row in representatives)
    # 带 = 8.0 分：差 8 分整算带内、差 8.0001 算带外
    edge = [
        _row(0, '{"kind":"Pass"}', "A", "pass", 0.0),
        _row(1, '{"kind":"X"}', "B", "x", -8.0),
        _row(2, '{"kind":"Y"}', "C", "y", -8.0001),
    ]
    assert [row["index"] for row in ddz_fit.band_representatives(edge, 0)] == [1]
    with pytest.raises(ValueError):
        ddz_fit.band_representatives(rows, 99)


def test_choose_alternatives_is_fixed_seed_and_keeps_the_strategy_slot_distinct():
    representatives = [
        {"index": 2, "signature": "use:杀", "class": "B"},
        {"index": 3, "signature": "pass", "class": "C"},
        {"index": 4, "signature": "use:闪", "class": "D"},
    ]
    actual = "use:杀"
    first = ddz_fit.choose_alternatives(representatives, actual, rng_parts=(7, 8))
    assert first == ddz_fit.choose_alternatives(representatives, actual, rng_parts=(7, 8))
    assert first["competitive"] in {row["index"] for row in representatives}
    if first["strategy_different"] is not None:
        by_index = {row["index"]: row for row in representatives}
        assert by_index[first["strategy_different"]]["signature"] != actual
        assert (
            by_index[first["strategy_different"]]["signature"]
            != by_index[first["competitive"]]["signature"]
        )
        assert first["strategy_different"] != first["competitive"]
    # 没有代表 ⇒ 两个槽都空
    assert ddz_fit.choose_alternatives([], actual, rng_parts=(1,)) == {
        "competitive": None,
        "strategy_different": None,
    }
    # 只有一个代表（签名与实际不同）⇒ 策略不同槽抽不到（不拿竞争备选顶替）
    single = [{"index": 0, "signature": "other", "class": "B"}]
    assert ddz_fit.choose_alternatives(single, "pass") == {
        "competitive": 0,
        "strategy_different": None,
    }
    # 代表的签名都与实际相同 ⇒ 策略不同槽必空
    same = [
        {"index": 0, "signature": "pass", "class": "B"},
        {"index": 1, "signature": "pass", "class": "C"},
    ]
    picked = ddz_fit.choose_alternatives(same, "pass", rng_parts=(7, 8))
    assert picked["strategy_different"] is None
    # 固定种子覆盖全空间：同 rng_parts 只抽出一个确定结果
    assert {json.dumps(first, sort_keys=True)} == {
        json.dumps(ddz_fit.choose_alternatives(representatives, actual, rng_parts=(7, 8)), sort_keys=True)
    }


# ---------------------------------------------------------------------------
# 抽样（240 筛点 / 80 复核）与筛选判读
# ---------------------------------------------------------------------------


def _point(seed, seq, role="landlord", qtype="play", phase="opening", **extra):
    return {
        "seed": seed,
        "seq": seq,
        "role": role,
        "type": qtype,
        "phase": phase,
        **extra,
    }


def test_screening_selection_respects_quotas_deal_cap_and_reports_shortfall():
    quotas = {key: 0 for key in ddz_fit.screening_quota_plan()}
    quotas[("landlord", "play", "opening")] = 3
    pool = [_point(seed, seq) for seed in range(10) for seq in range(5)]
    result = ddz_fit.select_screening_points(pool, quotas=quotas)
    assert len(result["selected"]) == 3
    per_seed = Counter(point["seed"] for point in result["selected"])
    assert max(per_seed.values()) <= ddz_fit.SCREENING_PER_DEAL
    assert result["layers"]["landlord|play|opening"] == {
        "quota": 3,
        "available": 50,
        "selected": 3,
        "shortfall": 0,
    }
    # 确定性：同输入同输出
    assert result == ddz_fit.select_screening_points(pool, quotas=quotas)
    # 每副 ≤ 2：只有 1 副牌时最多取 2 个
    one_deal = [_point(seed=7, seq=seq) for seq in range(6)]
    capped = ddz_fit.select_screening_points(one_deal, quotas=quotas)
    assert len(capped["selected"]) == 2
    assert capped["layers"]["landlord|play|opening"]["shortfall"] == 1
    # 层不足单列、不跨层补（另一层再多也不拿来填这一层）
    lonely = {key: 0 for key in quotas}
    lonely[("landlord", "play", "opening")] = 2
    lonely[("farmer_first", "play", "opening")] = 1
    mixed = [_point(seed, seq, role="farmer_first") for seed in range(10) for seq in range(5)]
    filled = ddz_fit.select_screening_points(mixed, quotas=lonely)
    assert len(filled["selected"]) == 1
    assert filled["layers"]["landlord|play|opening"]["shortfall"] == 2
    assert filled["layers"]["farmer_first|play|opening"]["shortfall"] == 0


def test_review_selection_splits_pools_takes_top_gains_and_stratified_controls():
    screening = []
    for index in range(360):
        screening.append(
            {
                "seed": index,  # 每副一个点（复核每副 ≤ 1 也能取满）
                "seq": index * 7,
                "role": ddz_fit.ROLES[index % 3],
                "type": ddz_fit.QUERY_TYPES[(index // 3) % 3],
                "phase": ddz_fit.PHASES[index % 3],
                "screening_gain": 0.5 - 0.001 * index,
                "distinguishable": True,
                "switchable": True,
            }
        )
    result = ddz_fit.select_review_points(screening, high_total=6, control_total=6)
    high = result["high_potential"]
    control = result["control"]
    assert len(high) == 6 and len(control) == 6
    assert result["shortfall"]["high_potential"] == 0
    assert result["shortfall"]["control"] == 0
    seeds = [point["seed"] for point in high] + [point["seed"] for point in control]
    assert len(set(seeds)) == len(seeds)  # 每副 ≤ 1 个复核点
    # 每格对半：potential + control = screening，members 与 pools 对得上
    pools = result["pools"]
    assert sum(cell["screening"] for cell in pools.values()) == len(screening)
    for cell, entry in pools.items():
        members = result["members"][cell]
        assert entry["potential"] == len(members["potential"])
        assert entry["control"] == len(members["control"])
        assert entry["potential"] + entry["control"] == entry["screening"]
        assert entry["potential"] - entry["control"] in (0, 1)  # 奇偶时潜力池多一个
    # 高潜力必须来自潜力池：复算「潜力池内按增益降序、每副 ≤1」的前 6 个，{seed,seq} 一致
    by_key = {(point["seed"], point["seq"]): point for point in screening}
    cell_of_high = {(point["seed"], point["seq"]) for point in high}
    potential_entries = [
        by_key[(seed, seq)]
        for members in result["members"].values()
        for seed, seq in members["potential"]
    ]
    eligible = [
        point
        for point in potential_entries
        if point["screening_gain"] > 0 and point["distinguishable"] and point["switchable"]
    ]
    eligible.sort(key=lambda point: (-point["screening_gain"], point["seed"], point["seq"]))
    expected = []
    used = set()
    for point in eligible:
        if len(expected) >= 6:
            break
        if point["seed"] in used:
            continue
        used.add(point["seed"])
        expected.append((point["seed"], point["seq"]))
    assert cell_of_high == set(expected)
    # 对照点全部来自对照池
    control_pool_keys = {
        (seed, seq) for members in result["members"].values() for seed, seq in members["control"]
    }
    assert {(point["seed"], point["seq"]) for point in control} <= control_pool_keys
    # 对照配额：按格最大余数法、合计 = control_total
    assert sum(result["control_quotas"].values()) == 6
    # 不足单列、不补：池子不够时 shortfall 照实记，总数不凑
    tiny = ddz_fit.select_review_points(screening[:4], high_total=10, control_total=10)
    assert len(tiny["high_potential"]) <= 4  # 4 个格各 1 点，每格潜力池 1 个
    assert tiny["shortfall"]["high_potential"] >= 6
    assert len({point["seed"] for point in tiny["high_potential"] + tiny["control"]}) == len(
        tiny["high_potential"] + tiny["control"]
    )


def test_pick_challenge_prefers_higher_rate_and_breaks_ties_by_first_listed():
    assert ddz_fit.pick_challenge([0.25, 0.5, 0.375], [1, 2]) == 1
    assert ddz_fit.pick_challenge([0.25, 0.5, 0.5], [1, 2]) == 1  # 并列取先列的竞争备选
    assert ddz_fit.pick_challenge([0.25, None, 0.375], [1, 2]) == 2
    assert ddz_fit.pick_challenge([0.25], []) is None
    assert ddz_fit.pick_challenge([0.25, None], [1]) is None
    assert ddz_fit.screening_gain(0.25, 0.5) == pytest.approx(0.25)
    assert ddz_fit.screening_gain(None, 0.5) is None
    assert ddz_fit.win_rate([True, None, False]) == 0.5
    assert ddz_fit.win_rate([None, None]) is None


def test_paired_win_rates_use_the_common_effective_continuations():
    """验收 P1-2：筛选比较只在**双方都有结果**的续播上算（舌剑那点的实况）。

    实际动作 6/6（2 条注入失败）、挑战 6/8：配对后 = 4/6 − 6/6 = **−1/3**，不是各算各的 −0.25。
    """
    actual = [True] * 6 + [None, None]
    challenge = [True, True, True, True, False, False, True, True]
    paired = ddz_fit.paired_win_rates([actual, challenge])
    assert paired["effective"] == 6
    assert paired["positions"] == [0, 1, 2, 3, 4, 5]
    assert paired["rates"][0] == pytest.approx(1.0)
    assert paired["rates"][1] == pytest.approx(4 / 6)
    assert ddz_fit.screening_gain(paired["rates"][0], paired["rates"][1]) == pytest.approx(-1 / 3)
    # 旧口径（各算各的）会得到 6/6 − 6/8 = −0.25
    raw = [ddz_fit.win_rate(actual), ddz_fit.win_rate(challenge)]
    assert ddz_fit.screening_gain(raw[0], raw[1]) == pytest.approx(-0.25)
    # 没有共同有效续播 ⇒ 每个动作都是 None
    assert ddz_fit.paired_win_rates([[None, False], [True, None]])["rates"] == [None, None]
    assert ddz_fit.paired_win_rates([]) == {"rates": [], "effective": 0, "positions": []}
    # 全部有效时与 win_rate 同值
    assert ddz_fit.paired_win_rates([[True, False], [False, False]])["rates"] == [0.5, 0.0]


# ---------------------------------------------------------------------------
# 软标签（只用复核标签、保留负结果、W+L=0 不给方向）
# ---------------------------------------------------------------------------


def test_teacher_labels_are_soft_weighted_and_keep_negative_results():
    labels = ddz_fit.pair_labels([False] * 24, [False] * 18 + [True] * 6)
    assert labels["R"] == 24 and (labels["W"], labels["L"], labels["same"]) == (6, 0, 18)
    assert labels["p"] == pytest.approx(7 / 8)
    assert labels["weight"] == pytest.approx(6 / 24)
    assert labels["value"] == pytest.approx(6 / 24)
    assert labels["has_direction"] is True
    # 负结果保留：p < 0.5、value < 0，权重照算
    negative = ddz_fit.pair_labels([True] * 4 + [False] * 20, [False] * 24)
    assert (negative["W"], negative["L"]) == (0, 4)
    assert negative["p"] == pytest.approx(1 / 6)
    assert negative["p"] < 0.5
    assert negative["weight"] == pytest.approx(4 / 24)
    assert negative["value"] == pytest.approx(-4 / 24)
    # W+L = 0 ⇒ 不给方向（p 仍是 0.5、权重 0、value 0）
    flat = ddz_fit.pair_labels([True] * 24, [True] * 24)
    assert flat["has_direction"] is False
    assert flat["p"] == pytest.approx(0.5)
    assert flat["weight"] == 0.0 and flat["value"] == 0.0
    assert flat["same"] == 24
    # 单边缺失的续播不计 W/L/same，但 R 仍是名义条数
    partial = ddz_fit.pair_labels([None, False, False, True], [True, True, False, True])
    assert partial["R"] == 4 and (partial["W"], partial["L"], partial["same"]) == (1, 0, 2)
    with pytest.raises(ValueError):
        ddz_fit.pair_labels([True], [True, True])


# ---------------------------------------------------------------------------
# 放大门（按整副牌 cluster bootstrap / 留一副外 / 单副占比 / 分身份 yield）
# ---------------------------------------------------------------------------


def test_cluster_bootstrap_resamples_whole_deals_with_a_fixed_seed():
    values = {1: [1.0, 0.0], 2: [0.5], 3: [0.25, 0.25]}
    first = ddz_fit.cluster_bootstrap_ci(values, resamples=200, seed=7)
    assert first == ddz_fit.cluster_bootstrap_ci(values, resamples=200, seed=7)
    assert first[0] <= first[1]
    # 单副退化成该副的均值（不会把一副当多点独立抽）
    assert ddz_fit.cluster_bootstrap_ci({5: [0.25, 0.25]}, resamples=50) == (0.25, 0.25)
    with pytest.raises(ValueError):
        ddz_fit.cluster_bootstrap_ci({})


def test_layer_statistics_reports_positive_deals_leave_one_out_and_single_deal_share():
    values = {seed: [0.25] for seed in range(10)}
    stats = ddz_fit.layer_statistics([{"seed": seed, "value": 0.25} for seed in range(10)])
    assert stats["points"] == 10 and stats["deals"] == 10
    assert stats["mean"] == pytest.approx(0.25)
    assert stats["positive_deals"] == 10
    assert stats["positive_total"] == pytest.approx(2.5)
    assert stats["largest_deal_positive"] == pytest.approx(0.25)
    assert stats["largest_deal_share"] == pytest.approx(0.1)
    assert stats["leave_one_deal_out_min"] == pytest.approx(0.25)
    assert stats["leave_one_deal_out_positive"] is True
    empty = ddz_fit.layer_statistics([])
    assert empty["points"] == 0 and empty["mean"] is None and empty["ci95"] is None


def test_gate_verdict_needs_all_five_conditions_and_keeps_controls_report_only():
    good = [{"seed": index, "value": 0.25 if index % 2 == 0 else 0.125} for index in range(40)]
    verdict = ddz_fit.gate_verdict(good, good)
    assert verdict["pass"] is True
    assert all(verdict["checks"].values())
    assert verdict["thresholds"]["min_positive_deals"] == 10
    assert verdict["thresholds"]["max_single_deal_share"] == 0.25
    # 全在一副：单副占比 / 副数 / 留一副外 / 区间下界都过不了
    single = [{"seed": 7, "value": 0.25} for _ in range(40)]
    single_verdict = ddz_fit.gate_verdict(single, single)
    assert single_verdict["pass"] is False
    assert single_verdict["checks"]["enough_positive_deals"] is False
    assert single_verdict["checks"]["single_deal_share_within_cap"] is False
    assert single_verdict["checks"]["leave_one_deal_out_positive"] is False
    # 只有 9 副正收益：只卡在「≥ 10 副」这一条
    nine = [{"seed": index % 9, "value": 0.25} for index in range(36)]
    nine_verdict = ddz_fit.gate_verdict(nine, nine)
    assert nine_verdict["pass"] is False
    assert nine_verdict["checks"]["enough_positive_deals"] is False
    assert nine_verdict["checks"]["mean_positive"] is True
    # 对照层只报不设门：高潜力绿、对照显著为负 ⇒ 门仍过，但报出对照为负
    bad_control = [{"seed": index, "value": -0.25} for index in range(40)]
    mixed = ddz_fit.gate_verdict(good, bad_control)
    assert mixed["pass"] is True
    assert mixed["control_significantly_negative"] is True
    assert mixed["high_potential"]["mean"] == pytest.approx(0.1875)
    # 留一副外翻负：10 副正 + 1 副大负 ⇒ 去掉任一副正收益后均值 ≤ 0 ⇒ 门不过
    lopsided = [{"seed": 0, "value": 0.25}] * 2
    for seed in range(1, 11):
        lopsided += [{"seed": seed, "value": 0.3}, {"seed": seed, "value": 0.3}]
    lopsided += [{"seed": 100, "value": -3.0}, {"seed": 100, "value": -3.0}]
    lopsided_verdict = ddz_fit.gate_verdict(lopsided, good)
    assert lopsided_verdict["checks"]["mean_positive"] is True
    assert lopsided_verdict["checks"]["leave_one_deal_out_positive"] is False
    assert lopsided_verdict["pass"] is False


def test_yield_per_thousand_counts_distinguishable_switchable_review_positive_points():
    points = [
        {"distinguishable": True, "switchable": True, "value": 0.25},
        {"distinguishable": True, "switchable": True, "value": 0.0},
        {"distinguishable": False, "switchable": True, "value": 0.25},
        {"distinguishable": True, "switchable": False, "value": 0.25},
        {"distinguishable": True, "switchable": True, "value": -0.25},
    ]
    out = ddz_fit.yield_per_thousand(points, 1000)
    assert out["situations"] == 1
    assert out["branches"] == 1000
    assert out["per_thousand"] == pytest.approx(1.0)
    assert ddz_fit.yield_per_thousand(points, 0)["per_thousand"] is None
    # 原型换招另有一档（switch_key），不混进上面的盒内可换招
    proto = [
        {"distinguishable": True, "switchable": False, "prototype_switch": True, "value": 0.25}
    ]
    assert ddz_fit.yield_per_thousand(proto, 500, switch_key="prototype_switch")[
        "situations"
    ] == 1
    assert ddz_fit.yield_per_thousand(proto, 500)["situations"] == 0


# ---------------------------------------------------------------------------
# ai-v18-pilot2 票 01（S1）：新协议有序目标等价 + 全表首选证明
# ---------------------------------------------------------------------------


def test_pilot2_signatures_and_visible_classes_keep_raw_target_order():
    """S1：新协议按 ``preserve_target_order`` 保留 targets 原序；铁索 ``[1,2]`` / ``[2,1]``
    是两个竞争动作；旧函数 / 旧读数不改。"""
    from sgs.effects import CARD_BEHAVIORS

    assert ddz_fit.PILOT2_PROTOCOL == "pilot2-v1"
    assert ddz_fit.PILOT2_PROOF_TIERS == (0.5, 1.0, 2.0, 4.0, 8.0)
    # 有顺序语义的牌当前只有【铁索连环】——引擎变了两边一起改。
    assert {
        type_id
        for type_id, behavior in CARD_BEHAVIORS.items()
        if behavior.preserve_target_order
    } == {"iron_chain"}

    chain = {"type": "iron_chain", "name": "铁索连环", "suit": "spade", "rank": 12}
    first = {"kind": "UseCard", "card": chain, "targets": [1, 2]}
    second = {"kind": "UseCard", "card": chain, "targets": [2, 1]}
    assert ddz_fit.pilot2_action_signature(first) != ddz_fit.pilot2_action_signature(second)
    assert ddz_fit.pilot2_visible_class(first) != ddz_fit.pilot2_visible_class(second)
    # 旧协议照旧合并（旧票 02 的完整表 / 门读数要原样可复算）。
    assert ddz_fit.action_signature(first) == ddz_fit.action_signature(second)
    assert ddz_fit.visible_class(first) == ddz_fit.visible_class(second)

    # 无顺序语义的牌沿用原排序：普通【杀】换目标顺序仍是同一类。
    slash = {"type": "slash", "name": "杀", "suit": "club", "rank": 8}
    left = {"kind": "UseCard", "card": slash, "targets": [1, 2]}
    right = {"kind": "UseCard", "card": slash, "targets": [2, 1]}
    assert ddz_fit.pilot2_action_signature(left) == ddz_fit.pilot2_action_signature(right)
    assert ddz_fit.pilot2_visible_class(left) == ddz_fit.pilot2_visible_class(right)

    # 未知牌型：不猜顺序语义，沿用排序。
    anonymous = {"kind": "UseCard", "card": {"type": "unknown_x", "name": "X"}, "targets": [2, 1]}
    assert ddz_fit.pilot2_action_signature(anonymous) == ddz_fit.pilot2_action_signature(
        {**anonymous, "targets": [1, 2]}
    )

    # ARRANGE：把**本次授予的 revealed 牌面**作为可见位置传进来（读点登记为读）时，
    # 不同排列是不同的可见类；传隐藏槽（None）时才是同一类（暗槽只按张数合并）。
    revealed = (("slash", "杀", "spade", 7), ("dodge", "闪", "heart", 2))
    hidden = (None, None)
    first_order = {"kind": "ArrangeCards", "order": [0, 1], "split": 1}
    second_order = {"kind": "ArrangeCards", "order": [1, 0], "split": 1}
    assert ddz_fit.pilot2_visible_class(
        first_order, slots=revealed
    ) != ddz_fit.pilot2_visible_class(second_order, slots=revealed)
    assert ddz_fit.pilot2_visible_class(
        first_order, slots=hidden
    ) == ddz_fit.pilot2_visible_class(second_order, slots=hidden)

    # 同面实体牌在不同可见区（手里 / 武将牌区）= 不同成本语义 ⇒ 不同可见类（S1 审计发现）。
    in_hand = {"card_id": 157, "type": "dodge", "name": "闪", "suit": "diamond", "rank": 11}
    in_zone = {"card_id": 74, "type": "dodge", "name": "闪", "suit": "diamond", "rank": 11}
    zones = {157: "hand", 74: "hero_zone"}
    use_card = lambda card: {"kind": "UseCard", "card": card, "targets": []}  # noqa: E731
    assert ddz_fit.pilot2_visible_class(
        use_card(in_hand), zones=zones
    ) != ddz_fit.pilot2_visible_class(use_card(in_zone), zones=zones)
    assert ddz_fit.pilot2_visible_class(
        use_card(in_hand), zones={157: "hand", 74: "hand"}
    ) == ddz_fit.pilot2_visible_class(use_card(in_zone), zones={157: "hand", 74: "hand"})


def _proof_row(index, score, cls, features, signature=None, action=None):
    return {
        "index": index,
        "action": action
        or json.dumps(
            {"kind": "UseCard", "card": {"type": "slash", "name": "杀"}, "targets": [0]},
            sort_keys=True,
            ensure_ascii=False,
        ),
        "class": cls,
        "signature": signature or f"sig-{cls}",
        "v16_score": score,
        "features": dict(features),
    }


def _pair(result, alternative_class):
    return next(
        record
        for record in result["alternatives"]
        if record["alternative_class"] == alternative_class
    )


def test_pilot2_full_table_proof_finds_the_minimal_passing_tier_at_integer_scale():
    """S1 §3.4：五档 ``t ∈ {0.5,1,2,4,8}``、1000 倍刻度过 CorrectionTable、对全部候选重打分；
    记录最小通过档 / 最强竞争者 / 分差。"""
    actual = _proof_row(0, 0.0, "actual", {})
    b = _proof_row(1, -3.5, "b", {"g1_target_hp": 1.0})
    rows = [actual, b]
    result = ddz_fit.pilot2_first_choice_proof(rows, 0, identity="lord")
    pair = _pair(result, "b")
    assert pair["classification"] == "witness"
    assert pair["passing_tier"] == 4.0  # −3.5 + 0.5 / 1 / 2 都不 > 0，4 分档才过
    assert pair["v16_gap"] == pytest.approx(-3.5)
    assert pair["strongest_competitor"]["class"] == "actual"
    assert pair["strongest_competitor"]["index"] == 0
    assert pair["margin"] == pytest.approx(0.5)
    # 1000 倍整数刻度 + 只写当前身份块（共用 / 另一身份块为零）。
    assert pair["correction_rows"] == [
        (weights.correction_key("lord", "g1_target_hp"), 4000)
    ]
    table = weights.CorrectionTable(name="probe", rows=tuple(pair["correction_rows"]))
    assert table.value(weights.correction_key("lord", "g1_target_hp")) == 4000
    assert table.value(weights.correction_key("shared", "g1_target_hp")) is None
    assert table.value(weights.correction_key("farmer", "g1_target_hp")) is None
    assert result["classification"] == "witness"
    assert result["counts"]["witness"] == 1


def test_pilot2_full_table_proof_classifies_dominated_locked_tie_and_unresolved():
    """四类分类各一例：严格受压 / 锁定并列 / 未证实；另钉**带外动作也进全表**。"""
    # ① 严格受压：b 与 c 同特征、c 的 v16 分更高（任何权重都救不了 b）。
    rows = [
        _proof_row(0, 3.293, "actual", {"g2_dodge_left": 7.0, "g2_first_farmer": 1.0}),
        _proof_row(1, 0.0, "b", {"g2_dodge_left": 7.0}),
        _proof_row(2, 3.15, "blocker", {"g2_dodge_left": 7.0}),
    ]
    result = ddz_fit.pilot2_first_choice_proof(rows, 0, identity="farmer")
    pair = _pair(result, "b")
    assert pair["classification"] == "dominated"
    assert pair["blocked_by"]["class"] == "blocker"
    assert pair["passing_tier"] is None

    # ② 锁定并列：b 与 c 同特征同分、类键不同（[1,2] / [2,1] 就是这一类）。
    rows = [
        _proof_row(0, 0.63, "actual", {"g1_reforge": 1.0}),
        _proof_row(1, -2.1, "b", {"g1_target_hp": 1.0}),
        _proof_row(2, -2.1, "twin", {"g1_target_hp": 1.0}),
    ]
    result = ddz_fit.pilot2_first_choice_proof(rows, 0, identity="lord")
    pair = _pair(result, "b")
    assert pair["classification"] == "locked_tie"
    assert pair["blocked_by"]["class"] == "twin"
    assert pair["passing_tier"] is None

    # ③ 未证实：竞争者与 b 特征不同、却在每一档都压住 b（不是受压 / 不是并列）。
    rows = [
        _proof_row(0, 0.0, "actual", {}),
        _proof_row(1, -1.0, "b", {"g1_target_hp": 1.0}),
        _proof_row(2, 0.0, "blocker", {"g1_target_hp": 2.0}),
    ]
    result = ddz_fit.pilot2_first_choice_proof(rows, 0, identity="lord")
    pair = _pair(result, "b")
    assert pair["classification"] == "unresolved"
    assert pair["passing_tier"] is None
    assert pair["blocked_by"] is None
    assert pair["best_tier"] is not None and pair["best_margin"] <= 1e-9

    # ④ 带外动作也进全表：c 的 v16 分比实动低 10（带外），但特征更大 ⇒ 每档都压住 b。
    rows = [
        _proof_row(0, 0.0, "actual", {}),
        _proof_row(1, -1.0, "b", {"g2_lord_hand": 1.0}),
        _proof_row(2, -10.0, "out_of_band", {"g2_lord_hand": 20.0}),
    ]
    representatives = ddz_fit.pilot2_class_representatives(rows, 0)
    assert [row["class"] for row in representatives] == ["b"]
    result = ddz_fit.pilot2_first_choice_proof(rows, 0, identity="lord")
    assert result["class_count"] == 3
    assert _pair(result, "b")["classification"] == "unresolved"


def test_pilot2_full_table_proof_audits_same_class_scores_and_features():
    """同类的分数 / 特征不一致 ⇒ 先审计等价定义、不继续（响亮失败）。"""
    rows = [
        _proof_row(0, 0.0, "actual", {}),
        _proof_row(1, 1.0, "b", {"g1_target_hp": 1.0}),
        _proof_row(2, 1.5, "b", {"g1_target_hp": 1.0}),
    ]
    with pytest.raises(ValueError):
        ddz_fit.pilot2_first_choice_proof(rows, 0, identity="lord")
    with pytest.raises(ValueError):
        ddz_fit.pilot2_class_representatives(rows, 0)
    rows = [
        _proof_row(0, 0.0, "actual", {}),
        _proof_row(1, 1.0, "b", {"g1_target_hp": 1.0}),
        _proof_row(2, 1.0, "b", {"g1_target_hp": 2.0}),
    ]
    with pytest.raises(ValueError):
        ddz_fit.pilot2_first_choice_proof(rows, 0, identity="lord")
    with pytest.raises(ValueError):
        ddz_fit.pilot2_first_choice_proof(rows, 0, identity="peasant")


def test_pilot2_proof_reproduces_the_two_counterexample_explanations():
    """两个受压反例：改前改后的类间差 / 全表排名解释（spec §0.1 / §3.4）。

    第一例 ``1413406038528470113 / 1627``：改前「结束出牌」与【辉逝】同特征（只有
    ``g2_dodge_left=7``）⇒ 结束出牌被辉逝严格压住；加上 ``g4_end_play`` 后结束出牌在 4 分档
    首次压过辉逝。
    第二例 ``13196027930876530961 / 3271``：新协议把铁索 ``[1,2]`` / ``[2,1]`` 分开成两个
    竞争类，但特征仍无法区分 ⇒ 锁定并列、不能通过首选证明。
    """
    actual = _proof_row(
        1,
        3.293,
        "slash",
        {
            "g2_dodge_left": 7.0,
            "g2_first_farmer": 1.0,
            "g2_lord_hand": 6.0,
            "g2_lord_hp": 4.0,
            "g2_lord_public": 3.0,
            "g2_self_hp": 6.0,
        },
    )
    huishi = _proof_row(0, 3.15, "huishi", {"g2_dodge_left": 7.0})
    end_phase_old = _proof_row(2, 0.0, "end_phase", {"g2_dodge_left": 7.0})
    before = ddz_fit.pilot2_first_choice_proof(
        [huishi, actual, end_phase_old], 1, identity="farmer"
    )
    assert _pair(before, "end_phase")["classification"] == "dominated"
    assert _pair(before, "end_phase")["blocked_by"]["class"] == "huishi"

    # 加 g4 之后：农民侧的普通【杀】得 g4_normal_slash；结束出牌得 g4_end_play。
    actual_new = _proof_row(
        1,
        3.293,
        "slash",
        {
            "g2_dodge_left": 7.0,
            "g2_first_farmer": 1.0,
            "g2_lord_hand": 6.0,
            "g2_lord_hp": 4.0,
            "g2_lord_public": 3.0,
            "g2_self_hp": 6.0,
            "g4_normal_slash": 1.0,
        },
    )
    end_phase_new = _proof_row(
        2, 0.0, "end_phase", {"g2_dodge_left": 7.0, "g4_end_play": 1.0}
    )
    after = ddz_fit.pilot2_first_choice_proof(
        [huishi, actual_new, end_phase_new], 1, identity="farmer"
    )
    pair = _pair(after, "end_phase")
    assert pair["classification"] == "witness"
    assert pair["passing_tier"] == 4.0
    assert pair["strongest_competitor"]["class"] == "huishi"
    assert pair["margin"] == pytest.approx(4.0 - 3.15)

    # 第二例：实际 = 重铸（0.63）；[1,2] 与 [2,1] 同特征同分（−2.1）但新协议是两个类。
    reforge = _proof_row(0, 0.63, "reforge", {"g1_reforge": 1.0})
    g1_targets = {
        "g1_target_hand": 1.0,
        "g1_target_hp": 2.0,
        "g1_target_next": 1.0,
        "g1_target_public": 3.0,
    }
    target_one = _proof_row(1, 0.0, "target_one", g1_targets)
    both = _proof_row(2, -2.1, "both_12", {**g1_targets, "g4_self_becomes_chained": 1.0})
    target_self = _proof_row(3, -2.1, "self_only", {"g4_self_becomes_chained": 1.0})
    both_reversed = _proof_row(
        4, -2.1, "both_21", {**g1_targets, "g4_self_becomes_chained": 1.0}
    )
    end_phase = _proof_row(5, 0.0, "end_phase", {"g4_end_play": 1.0})
    rows = [reforge, target_one, both, target_self, both_reversed, end_phase]
    result = ddz_fit.pilot2_first_choice_proof(rows, 0, identity="lord")
    pair = _pair(result, "both_12")
    assert pair["classification"] == "locked_tie"
    assert pair["blocked_by"]["class"] == "both_21"
    # 老特征下 [1] 与 [1,2] 同特征而 [1] 分更高 ⇒ 受压；新特征把两个目标集合分开。
    old_rows = [
        _proof_row(0, 0.63, "reforge", {"g1_reforge": 1.0}),
        _proof_row(1, 0.0, "target_one", g1_targets),
        _proof_row(2, -2.1, "both_12", g1_targets),
        _proof_row(5, 0.0, "end_phase", {}),
    ]
    before_chain = ddz_fit.pilot2_first_choice_proof(old_rows, 0, identity="lord")
    assert _pair(before_chain, "both_12")["classification"] == "dominated"
    assert _pair(before_chain, "both_12")["blocked_by"]["class"] == "target_one"
    assert _pair(result, "target_one")["classification"] == "witness"


# ---------------------------------------------------------------------------
# ai-v18-pilot2 票 02（S2）：哈希域 / 配额槽 / 固定匹配 / 对照预分 / 清单与缓存
# ---------------------------------------------------------------------------


def test_pilot2_hash_domains_are_frozen_and_field_order_matters():
    """六个签收冻结的哈希域：``stable_seed("pilot2-v1", 域, 字段…)``；未知域 fail-closed。"""
    assert ddz_fit.PILOT2_HASH_DOMAINS == (
        "match",
        "query",
        "signature",
        "representative",
        "control",
        "gain_tie",
    )
    for domain in ddz_fit.PILOT2_HASH_DOMAINS:
        assert ddz_fit.pilot2_hash(domain, 7, "x", 3) == ddz_fit.stable_seed(
            "pilot2-v1", domain, 7, "x", 3
        )
    # 字段按 str() 逐项进 hash：整数与十进制字符串同值；字段顺序变了就不同。
    assert ddz_fit.pilot2_hash("query", 1, 2, 3) == ddz_fit.pilot2_hash(
        "query", "1", "2", "3"
    )
    assert ddz_fit.pilot2_hash("query", 1, 2, 3) != ddz_fit.pilot2_hash(
        "query", 3, 2, 1
    )
    assert ddz_fit.pilot2_hash("match", 0, 11) != ddz_fit.pilot2_hash("query", 0, 11)
    with pytest.raises(ValueError):
        ddz_fit.pilot2_hash("unknown", 1)


def test_pilot2_slot_plan_pins_384_ordered_slots_and_quotas():
    """配额槽枚举：role → category → subcategory → 子类内编号；240 / 96 / 48、27/27/26、16/16、8/8。"""
    assert ddz_fit.PILOT2_POINT_TOTAL == 384
    assert ddz_fit.PILOT2_PER_ROLE == 128
    assert ddz_fit.PILOT2_POTENTIAL_PER_ROLE == {
        "play": 75,
        "respond_rescue": 30,
        "skill_resource": 15,
    }
    assert ddz_fit.PILOT2_CONTROL_PER_ROLE == {
        "play": 5,
        "respond_rescue": 2,
        "skill_resource": 1,
    }
    assert ddz_fit.PILOT2_SUBCATEGORY_QUOTAS == {
        "play": {"opening": 27, "middle": 27, "endgame": 26},
        "respond_rescue": {"nullify": 16, "dodge_rescue": 16},
        "skill_resource": {"mode_choice": 8, "visible_select": 8},
    }
    assert ddz_fit.PILOT2_SCREENING_R == tuple(range(300, 308))
    assert ddz_fit.PILOT2_REVIEW_R == tuple(range(400, 424))

    slots = ddz_fit.pilot2_slot_plan()
    assert [slot["slot_no"] for slot in slots] == list(range(384))
    assert len({(s["role"], s["category"], s["subcategory"], s["index"]) for s in slots}) == 384
    assert slots[0] == {
        "slot_no": 0,
        "role": "landlord",
        "category": "play",
        "subcategory": "opening",
        "index": 0,
    }
    assert slots[26]["subcategory"] == "opening" and slots[26]["index"] == 26
    assert slots[27]["subcategory"] == "middle" and slots[27]["index"] == 0
    assert slots[53]["subcategory"] == "middle" and slots[53]["index"] == 26
    assert slots[54]["subcategory"] == "endgame" and slots[54]["index"] == 0
    assert slots[79]["subcategory"] == "endgame" and slots[79]["index"] == 25
    assert slots[80]["category"] == "respond_rescue"
    assert slots[80]["subcategory"] == "nullify" and slots[95]["index"] == 15
    assert slots[96]["subcategory"] == "dodge_rescue" and slots[111]["index"] == 15
    assert slots[112]["category"] == "skill_resource"
    assert slots[112]["subcategory"] == "mode_choice" and slots[119]["index"] == 7
    assert slots[120]["subcategory"] == "visible_select" and slots[127]["index"] == 7
    assert slots[128]["role"] == "farmer_first" and slots[128]["index"] == 0
    assert slots[383]["role"] == "farmer_second"

    counts = Counter((s["role"], s["category"]) for s in slots)
    assert counts == {
        (role, category): sum(ddz_fit.PILOT2_SUBCATEGORY_QUOTAS[category].values())
        for role in ddz_fit.ROLES
        for category in ddz_fit.QUERY_TYPES
    }
    assert {role: sum(1 for s in slots if s["role"] == role) for role in ddz_fit.ROLES} == {
        "landlord": 128,
        "farmer_first": 128,
        "farmer_second": 128,
    }
    by_category = Counter(s["category"] for s in slots)
    assert by_category == {"play": 240, "respond_rescue": 96, "skill_resource": 48}


def test_pilot2_query_subcategory_splits_the_frozen_cells():
    """子类判据：出牌按进度、响应分无懈 / 出闪或救援、技能资源只收模式选择与可见有别选牌 / 弃牌。"""
    from sgs.state import WindowCause

    # 出牌：阶段必填合法值（按该副询问进度三等分，由 phase_of 给）。
    assert ddz_fit.pilot2_query_subcategory("PLAY_PHASE", phase="opening") == "opening"
    assert ddz_fit.pilot2_query_subcategory("PLAY_PHASE", phase="middle") == "middle"
    assert ddz_fit.pilot2_query_subcategory("PLAY_PHASE", phase="endgame") == "endgame"
    with pytest.raises(ValueError):
        ddz_fit.pilot2_query_subcategory("PLAY_PHASE", phase=None)
    # 响应（P1-1 修正后的冻结口径）：明确无懈 → nullify；DODGE / PEACH / required == "dodge"
    # 的 RESPOND → dodge_rescue；**要【杀】的响应窗口不进配额**（借刀 / 决斗 / 南蛮）。
    assert (
        ddz_fit.pilot2_query_subcategory(
            "RESPOND", cause=WindowCause.NULLIFY, required="nullify"
        )
        == "nullify"
    )
    assert ddz_fit.pilot2_query_subcategory("RESPOND", cause="NULLIFY") == "nullify"
    assert ddz_fit.pilot2_query_subcategory("DODGE") == "dodge_rescue"
    assert ddz_fit.pilot2_query_subcategory("DODGE", required="dodge") == "dodge_rescue"
    assert ddz_fit.pilot2_query_subcategory("PEACH") == "dodge_rescue"
    # 万箭齐发（required == "dodge"）正确纳入出闪窗口。
    assert (
        ddz_fit.pilot2_query_subcategory(
            "RESPOND", cause="ARROW_BARRAGE", required="dodge"
        )
        == "dodge_rescue"
    )
    # 借刀杀人 / 决斗 / 南蛮入侵都要【杀】⇒ 不进响应配额（旧口径把它们误归 dodge_rescue）。
    for cause in ("BORROWED_SWORD", "DUEL", "BARBARIAN_INVASION"):
        assert (
            ddz_fit.pilot2_query_subcategory("RESPOND", cause=cause, required="slash")
            is None
        ), cause
    # 缺 required / 其他 required 值都不放宽：只有明确的 required == "dodge" 才算。
    assert ddz_fit.pilot2_query_subcategory("RESPOND", cause="ARROW_BARRAGE") is None
    assert (
        ddz_fit.pilot2_query_subcategory(
            "RESPOND", cause="DUEL", required="dodge"
        )
        == "dodge_rescue"
    )
    assert (
        ddz_fit.pilot2_query_subcategory(
            "RESPOND", cause="BARBARIAN_INVASION", required="peach"
        )
        is None
    )
    assert ddz_fit.pilot2_query_subcategory("DISCARD", visible_class_count=2) == "visible_select"
    assert ddz_fit.pilot2_query_subcategory("DISCARD", visible_class_count=1) is None
    assert (
        ddz_fit.pilot2_query_subcategory("SELECT_CARDS", visible_class_count=2)
        == "visible_select"
    )
    assert (
        ddz_fit.pilot2_query_subcategory("SELECT_CARDS", visible_class_count=1)
        is None
    )
    # 模式选择只有两条斗地主模式技能；别的技能询问 / 多选项不进 384 槽。
    assert ddz_fit.PILOT2_MODE_CHOICE_SKILLS == (
        "mode.doudizhu.feiyang",
        "doudizhu:reward",
    )
    assert (
        ddz_fit.pilot2_query_subcategory(
            "SKILL_ACTIVATION", skill_ids=["mode.doudizhu.feiyang"]
        )
        == "mode_choice"
    )
    assert (
        ddz_fit.pilot2_query_subcategory("SELECT_OPTION", skill_ids=["doudizhu:reward"])
        == "mode_choice"
    )
    assert (
        ddz_fit.pilot2_query_subcategory(
            "SKILL_ACTIVATION", skill_ids=["hero.other.skill"]
        )
        is None
    )
    assert ddz_fit.pilot2_query_subcategory("SELECT_OPTIONS") is None
    assert ddz_fit.pilot2_query_subcategory("DISTRIBUTE") is None
    assert ddz_fit.pilot2_query_subcategory("ARRANGE") is None


def test_pilot2_top_dependency_predicate_excludes_uncovered_deck_top_queries():
    """未覆盖顶牌依赖：整询问排除 + 原因；已登记声明与已覆盖的牌堆顶不误排。"""
    from sgs.state import WindowCause

    assert ddz_fit.pilot2_top_dependency_reason(kind="PLAY_PHASE") is None
    assert (
        ddz_fit.pilot2_top_dependency_reason(kind="ARRANGE") == "deck_arrange_known_top"
    )
    assert (
        ddz_fit.pilot2_top_dependency_reason(kind="PLAY_PHASE", prior_arranged=True)
        == "deck_arrange_known_top"
    )
    assert (
        ddz_fit.pilot2_top_dependency_reason(
            kind="PLAY_PHASE", revealed=("some-card",)
        )
        == "revealed_top_or_unclassified"
    )
    assert (
        ddz_fit.pilot2_top_dependency_reason(
            kind="RESPOND", cause=WindowCause.REJUDGE
        )
        == "rejudge_deck_top_or_unclassified"
    )
    assert (
        ddz_fit.pilot2_top_dependency_reason(kind="RESPOND", cause="REJUDGE")
        == "rejudge_deck_top_or_unclassified"
    )
    # 新出现、未登记的声明 ⇒ unclassified_top_dependency（按 (kind, skill_id) 报出）。
    unknown = {"deck_arrange": ["hero.new.arrange"]}
    assert ddz_fit.pilot2_unknown_top_declarations(unknown) == [
        ("deck_arrange", "hero.new.arrange")
    ]
    assert (
        ddz_fit.pilot2_top_dependency_reason(kind="PLAY_PHASE", declarations=unknown)
        == "unclassified_top_dependency"
    )
    assert ddz_fit.pilot2_unknown_top_declarations({"new_kind": ["x"]}) == [
        ("new_kind", "*")
    ]
    assert (
        ddz_fit.pilot2_top_dependency_reason(
            kind="PLAY_PHASE", declarations={"new_kind": ["x"]}
        )
        == "unclassified_top_dependency"
    )
    # 已登记的声明不排除（2026-12-19 冻结镜像）。
    known = {
        "deck_arrange": ["hero.jiangwei.guanxing"],
        "rejudge_deck_top": ["hero.mou_zhugejin.huanshi"],
        "rejudge_original_deck_top": ["hero.mou_zhugejin.huanshi"],
    }
    assert ddz_fit.pilot2_unknown_top_declarations(known) == []
    assert (
        ddz_fit.pilot2_top_dependency_reason(kind="PLAY_PHASE", declarations=known)
        is None
    )
    # 冻结后复验：同一谓词对 manifest 再跑一遍，任一冻结点命中 ⇒ 逐条报出（数据无效）。
    clean = {
        "slot_no": 0,
        "seed": 1,
        "seq": 2,
        "seat": 0,
        "kind": "PLAY_PHASE",
        "top_dependency": {
            "kind": "PLAY_PHASE",
            "cause": None,
            "revealed": False,
            "prior_arranged": False,
            "declarations": known,
        },
    }
    assert ddz_fit.pilot2_manifest_top_dependency_hits([clean]) == []
    for field, value, reason in (
        ("kind", "ARRANGE", "deck_arrange_known_top"),
        ("revealed", True, "revealed_top_or_unclassified"),
        ("cause", "REJUDGE", "rejudge_deck_top_or_unclassified"),
    ):
        dirty = copy.deepcopy(clean)
        dirty["top_dependency"][field] = value
        if field == "kind":
            dirty["kind"] = value
        hits = ddz_fit.pilot2_manifest_top_dependency_hits([dirty])
        assert len(hits) == 1 and hits[0]["reason"] == reason
        assert hits[0]["seed"] == 1 and hits[0]["seq"] == 2 and hits[0]["seat"] == 0
    dirty = copy.deepcopy(clean)
    dirty["top_dependency"]["prior_arranged"] = True
    assert ddz_fit.pilot2_manifest_top_dependency_hits([dirty])[0]["reason"] == (
        "deck_arrange_known_top"
    )
    dirty = copy.deepcopy(clean)
    dirty["top_dependency"]["declarations"] = {"deck_arrange": ["hero.new.arrange"]}
    assert ddz_fit.pilot2_manifest_top_dependency_hits([dirty])[0]["reason"] == (
        "unclassified_top_dependency"
    )
    # P1-2 fail-closed：快照缺失 / 缺键 / 类型错 / 内外 kind 不一致 ⇒ 一律
    # unclassified_top_dependency（不得把缺失信息默认成安全状态）。
    for label, mutate in (
        ("missing_snapshot", lambda point: point.pop("top_dependency")),
        (
            "missing_prior_arranged",
            lambda point: point["top_dependency"].pop("prior_arranged"),
        ),
        ("missing_revealed", lambda point: point["top_dependency"].pop("revealed")),
        (
            "missing_declarations",
            lambda point: point["top_dependency"].pop("declarations"),
        ),
        ("missing_cause", lambda point: point["top_dependency"].pop("cause")),
    ):
        dirty = copy.deepcopy(clean)
        mutate(dirty)
        hits = ddz_fit.pilot2_manifest_top_dependency_hits([dirty])
        assert len(hits) == 1, label
        assert hits[0]["reason"] == "unclassified_top_dependency", label
    # 内层 kind 改成 ARRANGE、外层保持 PLAY_PHASE ⇒ 内外不一致 ⇒ 不能读成"安全"。
    dirty = copy.deepcopy(clean)
    dirty["top_dependency"]["kind"] = "ARRANGE"
    hits = ddz_fit.pilot2_manifest_top_dependency_hits([dirty])
    assert len(hits) == 1 and hits[0]["reason"] == "unclassified_top_dependency"
    # 字段类型错误：revealed / prior_arranged 必须是严格 bool；cause 只能是 str / None；
    # kind 必须是非空 str；declarations 必须是 str → str 序列的映射。
    for field, value in (
        ("revealed", 0),
        ("revealed", "false"),
        ("prior_arranged", 1),
        ("cause", 7),
        ("kind", None),
        ("kind", ""),
        ("declarations", ["x"]),
        ("declarations", None),
    ):
        dirty = copy.deepcopy(clean)
        dirty["top_dependency"][field] = value
        hits = ddz_fit.pilot2_manifest_top_dependency_hits([dirty])
        assert len(hits) == 1, (field, value)
        assert hits[0]["reason"] == "unclassified_top_dependency", (field, value)
    for bad in (
        {"deck_arrange": "hero.jiangwei.guanxing"},
        {"deck_arrange": [1]},
        {"deck_arrange": None},
        {"deck_arrange": {"hero.jiangwei.guanxing"}},
    ):
        dirty = copy.deepcopy(clean)
        dirty["top_dependency"]["declarations"] = bad
        hits = ddz_fit.pilot2_manifest_top_dependency_hits([dirty])
        assert len(hits) == 1, bad
        assert hits[0]["reason"] == "unclassified_top_dependency", bad
    # 外层 kind 缺失 / 非字符串也 fail-closed（不默认成与内层相同）。
    for mutate in (
        lambda point: point.pop("kind"),
        lambda point: point.__setitem__("kind", None),
        lambda point: point.__setitem__("kind", "RESPOND"),
    ):
        dirty = copy.deepcopy(clean)
        mutate(dirty)
        hits = ddz_fit.pilot2_manifest_top_dependency_hits([dirty])
        assert len(hits) == 1, dirty.get("kind")
        assert hits[0]["reason"] == "unclassified_top_dependency", dirty.get("kind")
    # 快照自己不是映射（None / 列表 / 字符串 / 数字）也 fail-closed。
    for bad_snapshot in (None, [], "x", 3):
        dirty = copy.deepcopy(clean)
        dirty["top_dependency"] = bad_snapshot
        hits = ddz_fit.pilot2_manifest_top_dependency_hits([dirty])
        assert len(hits) == 1, bad_snapshot
        assert hits[0]["reason"] == "unclassified_top_dependency", bad_snapshot
    # 快照自己坏了不改变正常点的判定：混合清单只报坏点一条。
    healthy = copy.deepcopy(clean)
    healthy["slot_no"] = 1
    dirty = copy.deepcopy(clean)
    dirty["top_dependency"].pop("revealed")
    hits = ddz_fit.pilot2_manifest_top_dependency_hits([healthy, dirty])
    assert len(hits) == 1 and hits[0]["slot_no"] == 0


def test_pilot2_maximum_matching_is_fixed_order_kuhn_and_reports_gaps():
    """固定顺序 Kuhn：槽 0→383、邻接边按 ``(hash(match; slot_no, seed), seed)``；第一条增广路径。"""
    slots = ddz_fit.pilot2_slot_plan()
    cell = ("landlord", "play", "opening")
    # 两副争同一格：slot0 的邻接首边是 3（hash 序），slot1 先拿 3 被占 ⇒ 递归 slot0 让到 1。
    two = ddz_fit.pilot2_maximum_matching(slots, {1: {cell}, 3: {cell}})
    assert two["adjacency"][0] == [3, 1]
    assert two["adjacency"][1] == [3, 1]
    assert two["matches"] == {0: 1, 1: 3}
    assert two["gaps"][:2] == [2, 3] and len(two["gaps"]) == 382
    # 四副钉死的结果（每条邻接边顺序由哈希决定；dict 插入顺序无关）。
    four = ddz_fit.pilot2_maximum_matching(
        slots, {seed: {cell} for seed in (1, 2, 3, 4)}
    )
    assert four["matches"] == {0: 3, 1: 2, 2: 4, 3: 1}
    shuffled = ddz_fit.pilot2_maximum_matching(
        slots, {seed: {cell} for seed in (4, 2, 1, 3)}
    )
    assert shuffled["matches"] == four["matches"]
    assert shuffled["adjacency"] == four["adjacency"]
    # 一条边都没有 ⇒ 该槽记缺口（不随机重排、不重试）。
    none = ddz_fit.pilot2_maximum_matching(
        slots, {1: {("farmer_second", "skill_resource", "visible_select")}}
    )
    assert none["gaps"][0] == 0 and len(none["gaps"]) == 383
    with pytest.raises(ValueError):
        ddz_fit.pilot2_maximum_matching(slots[:10], {})


def test_pilot2_slot_selection_uses_hash_domains_and_collision_orders():
    """槽内：询问（query 域）→ 签名（signature 域）→ witness 可见代表（representative 域）。"""
    seqs = [3, 7, 11, 7]
    picked = ddz_fit.pilot2_pick_query(5, 100, seqs)
    assert picked == min(
        {3, 7, 11}, key=lambda seq: (ddz_fit.pilot2_hash("query", 5, 100, seq), seq)
    )
    assert ddz_fit.pilot2_pick_query(5, 100, list(reversed(seqs))) == picked

    signatures = ["sig-b", "sig-a", "sig-b"]
    chosen = ddz_fit.pilot2_pick_signature(5, 100, 7, signatures)
    assert chosen == min(
        ["sig-a", "sig-b"],
        key=lambda signature: (
            ddz_fit.pilot2_hash("signature", 5, 100, 7, signature),
            signature,
        ),
    )

    witnesses = [
        {"class": "cls-b", "action": "act-2"},
        {"class": "cls-a", "action": "act-3"},
        {"class": "cls-a", "action": "act-1"},
    ]
    representative = ddz_fit.pilot2_pick_representative(5, 100, 7, "sig-a", witnesses)
    assert representative == min(
        witnesses,
        key=lambda witness: (
            ddz_fit.pilot2_hash(
                "representative", 5, 100, 7, "sig-a", witness["class"]
            ),
            witness["class"],
            witness["action"],
        ),
    )
    # 空输入一律 fail-closed（不回落到旧分前三）。
    with pytest.raises(ValueError):
        ddz_fit.pilot2_pick_query(0, 1, [])
    with pytest.raises(ValueError):
        ddz_fit.pilot2_pick_signature(0, 1, 2, [])
    with pytest.raises(ValueError):
        ddz_fit.pilot2_pick_representative(0, 1, 2, "sig", [])


def test_pilot2_assign_controls_takes_5_2_1_per_role_and_category_by_hash():
    """对照预分：同一 384 点内按 control 域取 5 / 2 / 1，其余潜力池；与输入顺序无关。"""
    slots = ddz_fit.pilot2_slot_plan()
    points = [
        {
            "slot_no": slot["slot_no"],
            "role": slot["role"],
            "category": slot["category"],
            "subcategory": slot["subcategory"],
            "seed": 1000 + int(slot["slot_no"]),
            "seq": int(slot["slot_no"]) * 3 + 1,
        }
        for slot in slots
    ]
    labelled = ddz_fit.pilot2_assign_controls(points)
    assert len(labelled) == 384
    assert [point["slot_no"] for point in labelled] == list(range(384))
    pools = Counter(point["pool"] for point in labelled)
    assert pools == {"potential": 360, "control": 24}
    controls = Counter(
        (point["role"], point["category"])
        for point in labelled
        if point["pool"] == "control"
    )
    assert controls == {
        (role, category): ddz_fit.PILOT2_CONTROL_PER_ROLE[category]
        for role in ddz_fit.ROLES
        for category in ddz_fit.QUERY_TYPES
    }
    # 格内前 quota 个必须正是按 (hash(control; role, category, seed, seq), seed, seq) 排序的前几名。
    for role in ddz_fit.ROLES:
        for category in ddz_fit.QUERY_TYPES:
            members = [
                point
                for point in points
                if point["role"] == role and point["category"] == category
            ]
            ranked = sorted(
                members,
                key=lambda point: (
                    ddz_fit.pilot2_hash(
                        "control", role, category, point["seed"], point["seq"]
                    ),
                    point["seed"],
                    point["seq"],
                ),
            )
            quota = ddz_fit.PILOT2_CONTROL_PER_ROLE[category]
            expected = {(point["seed"], point["seq"]) for point in ranked[:quota]}
            got = {
                (point["seed"], point["seq"])
                for point in labelled
                if point["role"] == role
                and point["category"] == category
                and point["pool"] == "control"
            }
            assert got == expected
    assert ddz_fit.pilot2_assign_controls(list(reversed(points))) == labelled
    with pytest.raises(ValueError):
        ddz_fit.pilot2_assign_controls(points[:3])


def test_pilot2_manifest_digest_is_canonical_and_cache_rejects_any_field_change():
    """清单摘要是点列表顺序无关的 canonical sha256；缓存键逐项匹配、任一变化即拒绝。"""
    points = [
        {"slot_no": 1, "seed": 2000, "seq": 5, "actual": {"action": "a"}},
        {"slot_no": 0, "seed": 1000, "seq": 3, "actual": {"action": "b"}},
    ]
    digest = ddz_fit.pilot2_manifest_digest(points)
    assert len(digest) == 64
    assert digest == ddz_fit.pilot2_manifest_digest(list(reversed(points)))
    changed = [dict(points[0]), {**points[1], "seed": 1001}]
    assert digest != ddz_fit.pilot2_manifest_digest(changed)
    # 从空清单算得、同空列表同值（纯函数）。
    assert ddz_fit.pilot2_manifest_digest([]) == ddz_fit.pilot2_manifest_digest([])

    assert ddz_fit.PILOT2_CACHE_KEYS == (
        "protocol",
        "director_sha256",
        "engine_sha256",
        "reference_sha256",
        "features_sha256",
        "batch_sha256",
        "domain",
        "seed",
        "seq",
        "seat",
        "candidates_sha256",
        "actual_action",
        "challenge_action",
        "r",
    )
    cached = {
        "protocol": "pilot2-v1",
        "director_sha256": "d" * 64,
        "engine_sha256": "e" * 64,
        "reference_sha256": "r" * 64,
        "features_sha256": "f" * 64,
        "batch_sha256": "b" * 64,
        "domain": "screening",
        "seed": 12345,
        "seq": 7,
        "seat": 1,
        "candidates_sha256": "c" * 64,
        "actual_action": '{"a":1}',
        "challenge_action": '{"b":2}',
        "r": 300,
    }
    expected = dict(cached)
    assert ddz_fit.pilot2_cache_matches(cached, expected) is True
    # seed 的整数与十进制字符串同值；缓存行的额外字段 / pass 字段不参与、也不被信。
    assert ddz_fit.pilot2_cache_matches(
        {**cached, "seed": "12345", "pass": True}, expected
    )
    # 任一字段变化 ⇒ 拒绝复用。
    for key in ddz_fit.PILOT2_CACHE_KEYS:
        mutated = dict(cached)
        if key == "seed":
            mutated[key] = "12346"
        elif key == "seq":
            mutated[key] = 8
        elif key == "seat":
            mutated[key] = 2
        elif key == "r":
            mutated[key] = 301
        elif key == "protocol":
            mutated[key] = "pilot2-v2"
        elif key == "domain":
            mutated[key] = "review"
        elif key == "candidates_sha256":
            mutated[key] = "C" * 64
        elif key == "actual_action":
            mutated[key] = '{"a":2}'
        elif key == "challenge_action":
            mutated[key] = '{"b":3}'
        else:
            mutated[key] = "x" * 64
        assert ddz_fit.pilot2_cache_matches(mutated, expected) is False, key
        assert ddz_fit.pilot2_cache_matches(cached, mutated) is False, key
    # 缺键 / seed 非完整整数或十进制字符串（float）都拒绝。
    assert ddz_fit.pilot2_cache_matches(
        {key: value for key, value in cached.items() if key != "challenge_action"},
        expected,
    ) is False
    assert ddz_fit.pilot2_cache_matches({**cached, "seed": 12345.0}, expected) is False
    assert ddz_fit.pilot2_cache_matches({**cached, "seed": True}, expected) is False

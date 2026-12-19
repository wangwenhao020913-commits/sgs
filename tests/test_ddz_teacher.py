"""ai-v18 票 02：教师小样的**纯函数 / 确定性**测试（`tools/sgs_train/ddz_fit.py`）。

重活（重放 500 副、9,600 分支 rollout、诊断原型）不进本文件、也不进 `run_all.sh`：这里只钉
「签前写死的口径」——种子 4:1 切分、类型 / 阶段分层与配额、可见等价类与策略签名、分数带、
备选抽取、软标签、留一副外 / 单副占比的放大门判词、分身份 yield。全部**纯函数、固定种子、
同输入恒同输出**。
"""

from __future__ import annotations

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

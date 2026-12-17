"""训练管线的**纯 Python** 辅助（`ai-train` 票 01 / 06；`tools/sgs_train/fit.py`）。

门禁只付小钱：**不 import numpy**（仓内 `.venv` 没有；真正的 Newton / 信任域拟合在训练
venv 里跑，读数写进票面 `## Answer`），也不碰 `.scratch/`。这里钉住六件事：

1. 结局 → pair 权重（胜 1.0 / 负 `lose_weight`）的映射；
2. 信任域投影（`ε = 0` = 关闭，不能把权重拉回锚）；
3. 按**局种子**切 train / valid（互补、不交、确定性）；
4. 样本读取（`query_seed` / `data_sha256`）与报告渲染（默认配置**不**加配置行——
   默认路径必须逐字节复现 08c 的落仓 `weights_data.py`）；
5. 票 03 的语义约束：D4 向量来自**共用**局面构造器、半空间投影可行 / 幂等、报表字段；
   票 08b 起键面是**桶化键**，token 由共用构造器的 ``features.bucket`` 现算；
   票 13 起 D4 按形状 / 桶各一条（无身份 + 公开身份 2 / 3 / 5 存活；v2 基键面则是
   无身份 + 公开身份两条），公开形状带 ``敌我关系``；
6. 票 06 的局面桶：边界 / token 闭集、v3 header+row 往返、按 `u` 展开基键、未知
   schema / 桶值 / 缺 `u` 响亮失败、v2 默认路径不变；
7. 票 07 的候选矩阵：auto 阈值（键 / 字节预算）、dense / sparse 估算公式、report 字段、
   每种表示的缺省分块与 CLI 旋钮。
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from sgs.agents import features, weights  # noqa: E402
from sgs_train import fit, semantic_constraints  # noqa: E402


# ---------------------------------------------------------------------------
# 结局权重
# ---------------------------------------------------------------------------


def test_pair_weights_map_winner_and_loser_to_the_preregistered_grid():
    """胜方恒 1.0；负方 = lose_weight（1.0 = 08c 等权，0.0 = 只用胜方）。"""
    assert fit.pair_weights_from_sign([1, -1], 1.0) == [1.0, 1.0]
    assert fit.pair_weights_from_sign([1, -1], 0.25) == [1.0, 0.25]
    assert fit.pair_weights_from_sign([1, -1], 0.5) == [1.0, 0.5]
    assert fit.pair_weights_from_sign([1, -1], 0.0) == [1.0, 0.0]
    # 样本 schema 只写 ±1；0 / 负数按负方处理（只钉容错方向，不新增语义）。
    assert fit.pair_weights_from_sign([0, -7], 0.25) == [0.25, 0.25]
    assert fit.pair_weights_from_sign([], 0.25) == []


# ---------------------------------------------------------------------------
# 信任域
# ---------------------------------------------------------------------------


def test_trust_region_projection_is_a_symmetric_clip_around_the_anchor():
    """投影 = 逐键夹到 ``[anchor − ε, anchor + ε]``；锚不一定是 1。"""
    anchors = [1.0, 1.0, 1.0]
    assert fit.project_weights_to_trust_region([0.9, 1.0, 1.1], anchors, 0.05) == [
        0.95,
        1.0,
        1.05,
    ]
    # 域内原样通过（不是"总被拉向锚"）
    assert fit.project_weights_to_trust_region([0.9, 1.1], anchors[:2], 0.2) == [
        0.9,
        1.1,
    ]
    assert fit.project_weights_to_trust_region([2.0], [3.0], 0.5) == [2.5]
    # 端点本身留在域内（≤ 而不是 <）
    assert fit.project_weights_to_trust_region([1.05], [1.0], 0.05) == [1.05]


def test_trust_region_zero_means_disabled_not_pinned_to_the_anchor():
    """``ε = 0`` = 关闭：08c 的默认路径不做任何投影（把权重拉回锚会改掉 ai-v13）。"""
    assert fit.project_weights_to_trust_region([0.9, 1.1], [1.0, 1.0], 0.0) == [
        0.9,
        1.1,
    ]
    assert fit.project_weights_to_trust_region([0.9], [1.0], -1.0) == [0.9]


def test_trust_region_projection_rejects_mismatched_key_counts():
    with pytest.raises(ValueError):
        fit.project_weights_to_trust_region([1.0], [1.0, 2.0], 0.1)


def test_default_knobs_are_the_08c_reproduction_values():
    assert fit.DEFAULT_LOSE_WEIGHT == 1.0
    assert fit.DEFAULT_TRUST_REGION == 0.0
    assert fit.DEFAULT_VALID_MOD == 0
    parser = fit._build_parser()
    args = parser.parse_args(["fit", "--samples", "x.jsonl.gz", "--lambda-b", "3e5"])
    assert (args.lose_weight, args.trust_region, args.valid_mod) == (1.0, 0.0, 0)


# ---------------------------------------------------------------------------
# 按局切分
# ---------------------------------------------------------------------------


def test_train_valid_split_is_by_game_seed_complementary_and_disjoint():
    seeds = [90000, 90001, 90002, 90003, 90004, 90005, 90010]
    train, valid = fit.split_train_valid_masks(seeds, 5)
    assert len(train) == len(valid) == len(seeds)
    # 互补 ⇒ 不交且不漏：每个询问恰好落在一侧
    assert all(left != right for left, right in zip(train, valid, strict=True))
    assert [seed for seed, flag in zip(seeds, valid, strict=True) if flag] == [
        90000,
        90005,
        90010,
    ]
    # 同输入同输出（确定性）
    assert (train, valid) == fit.split_train_valid_masks(seeds, 5)
    # 0 / 负数 = 不切分：全部进 train、valid 为空
    off_train, off_valid = fit.split_train_valid_masks(seeds, 0)
    assert all(off_train) and not any(off_valid)
    assert fit.split_train_valid_masks(seeds, -3) == (off_train, off_valid)


# ---------------------------------------------------------------------------
# 样本读取：seed 与文件摘要（不换 schema）
# ---------------------------------------------------------------------------


def _write_samples(
    path: Path,
    rows: list[dict],
    schema: str = fit.SCHEMA,
    buckets: dict | None = None,
) -> Path:
    header = {
        "schema": schema,
        "players": 5,
        "mode": "identity",
        "alternatives": fit.ALTERNATIVES,
        "games_requested": len({row["s"] for row in rows}),
    }
    if buckets is not None:
        header["buckets"] = buckets
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(json.dumps(header, separators=(",", ":")) + "\n")
        for row in rows:
            handle.write(json.dumps(row, separators=(",", ":")) + "\n")
    return path


def _row(
    seed: int,
    seat: int,
    seq: int,
    y: int,
    value: float,
    others: int,
    *,
    kind: str = "play",
    u: str | None = None,
) -> dict:
    row: dict = {"s": seed, "p": seat, "k": kind}
    if u is not None:
        row["u"] = u
    row.update(
        {
            "q": seq,
            "y": y,
            "v": value,
            "c": [["b|chosen", 1.0]],
            "o": [
                [["b|other", float(index)]] for index in range(others)
            ],
        }
    )
    return row


def test_load_pair_samples_reads_the_game_seed_and_hashes_the_file(tmp_path):
    """``query_seed`` 从既有的 ``s`` 字段读（不换 schema）；``data_sha256`` = 文件字节摘要。"""
    path = _write_samples(
        tmp_path / "samples.jsonl.gz",
        [
            _row(90000, 0, 1, 1, 3.5, 2),
            _row(90000, 1, 2, -1, 4.5, 1),
            _row(90001, 0, 3, 1, 6.0, 3),
        ],
    )
    samples = fit.load_pair_samples(path)
    assert samples.queries == 3
    assert samples.games == 2
    assert list(samples.query_seed) == [90000, 90000, 90001]
    assert samples.pairs == 6
    assert samples.candidates == 9
    assert samples.scale == 4.5
    assert samples.data_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    # 默认路径不启用桶：v2 样本没有 u / header 块，读口保持空（不静默补默认桶）。
    assert samples.bucket_set == ()
    assert samples.buckets == {}


def test_load_pair_samples_rejects_a_foreign_schema(tmp_path):
    path = _write_samples(
        tmp_path / "samples.jsonl.gz",
        [_row(90000, 0, 1, 1, 3.5, 1)],
        schema="sgs.fit.samples.v1",
    )
    with pytest.raises(SystemExit):
        fit.load_pair_samples(path)


# ---------------------------------------------------------------------------
# 渲染：默认配置不得改字节
# ---------------------------------------------------------------------------


def _report(**overrides: object) -> dict:
    report = {
        "samples": 12,
        "pairs": 30,
        "keys": 2,
        "lambda_b": 1e4,
        "target_scale": 3.5,
        "integer_weights": {"b|a": 1010, "b|b": 990},
        "lose_weight": 1.0,
        "trust_region": 0.0,
        "valid_mod": 0,
        "data_sha256": "a" * 64,
    }
    report.update(overrides)
    return report


def test_render_keeps_the_default_docstring_byte_stable():
    """默认配置**不**写配置行：这是"默认路径逐字节复现 08c 落仓文件"的渲染面保证。"""
    source = fit.render_weights_data(_report())
    assert "配置：" not in source
    assert source.splitlines()[:6] == [
        '"""拟合出来的整数权重（`ai-view` 票 08c；生成文件，**不要手改**）。',
        "",
        "由 ``tools/sgs_train/fit.py`` 整块重写；每行 = ``(键, round(w × 1000))``。",
        "B 族 = 成对偏好拟合（票 08c）；A / C 族沿用 08b 第一轮的值（票 09 的输入）。",
        "样本 12 条询问 / 30 对 · 键 2 个 · λ_B = 10000.0 · 目标量纲 S = 3.5"
        "（行为克隆：选中动作恒被偏好）。",
        '"""',
    ]
    assert fit.render_weights_data(_report()) == source


def test_render_records_non_default_configuration():
    source = fit.render_weights_data(
        _report(lose_weight=0.25, trust_region=0.05, valid_mod=5)
    )
    assert "配置：" in source
    assert "lose_weight = 0.25" in source
    assert "trust_region = 0.05" in source
    assert "valid_mod = 5" in source
    assert "数据 sha256 = " + "a" * 64 in source
    # 只加一行 docstring；表本身的结构与默认渲染一致
    default_lines = fit.render_weights_data(_report()).splitlines()
    configured_lines = source.splitlines()
    assert len(configured_lines) == len(default_lines) + 1
    assert "LOSE_WEIGHT" not in source and "TRUST_REGION" not in source


# ---------------------------------------------------------------------------
# 票 03：D4 语义约束（选项 A）
# ---------------------------------------------------------------------------


_D4_ITEMS = (
    "装备先手",
    "伤害牌底价",
    "目标数",
    "期望伤害",
    "敌我关系",
)
"""D4 形状表涉及的 B 项名（含零系数的 期望伤害；测试只关心覆盖）。"""

_D4_TOKENS = ("a0p0", "a1p0", "a2p0")


def _d4_sample_keys() -> tuple[str, ...]:
    """D4 约束的样本键面：三个存活桶 × D4 项名（不手拼 ``@``）。"""
    return tuple(
        weights.bucket_key(item, token) for item in _D4_ITEMS for token in _D4_TOKENS
    )


def test_d4_constraints_cover_every_identity_shape_and_the_public_relation_term():
    """票 13：无身份 2 人 + 公开身份 2 / 3 / 5 存活（桶 a0 / a1 / a2）各有约束。"""
    keys = _d4_sample_keys()
    constraints = semantic_constraints.build("d4", keys)
    assert [constraint.name for constraint in constraints] == [
        "d4_equip_before_lethal_slash@a0p0",
        "d4_equip_before_lethal_slash_public@a0p0",
        "d4_equip_before_lethal_slash_public@a1p0",
        "d4_equip_before_lethal_slash_public@a2p0",
    ]
    for constraint in constraints:
        assert constraint.keys == keys
        assert constraint.margin == pytest.approx(semantic_constraints.D4_MARGIN)
        assert "token=" in constraint.source
        # 锚点（w = 1）的 gap 都是手写 +0.1：无身份 4.1−3−1，公开 9.1−3−1−5。
        assert constraint.gap([1.0] * len(keys)) == pytest.approx(0.1)
        assert constraint.satisfied([1.0] * len(keys))

    lookup = dict(
        zip(constraints[0].keys, constraints[0].coefficients, strict=True)
    )
    assert lookup[weights.bucket_key("装备先手", "a0p0")] == pytest.approx(4.1)
    assert lookup[weights.bucket_key("伤害牌底价", "a0p0")] == pytest.approx(-3.0)
    assert lookup[weights.bucket_key("目标数", "a0p0")] == pytest.approx(-1.0)
    assert lookup[weights.bucket_key("期望伤害", "a0p0")] == 0.0
    assert lookup[weights.bucket_key("敌我关系", "a0p0")] == 0.0

    for token, constraint in zip(("a0p0", "a1p0", "a2p0"), constraints[1:], strict=True):
        lookup = dict(zip(constraint.keys, constraint.coefficients, strict=True))
        assert lookup[weights.bucket_key("装备先手", token)] == pytest.approx(9.1)
        assert lookup[weights.bucket_key("伤害牌底价", token)] == pytest.approx(-3.0)
        assert lookup[weights.bucket_key("目标数", token)] == pytest.approx(-1.0)
        assert lookup[weights.bucket_key("期望伤害", token)] == 0.0
        # 公开身份：目标是我方阵营的敌人 ⇒ _relation_term 记 +5.0；约束系数是 equip − slash。
        assert lookup[weights.bucket_key("敌我关系", token)] == pytest.approx(-5.0)
        other = "a1p0" if token == "a0p0" else "a0p0"
        assert lookup[weights.bucket_key("装备先手", other)] == 0.0


def test_d4_constraint_takes_the_bucket_token_from_features(monkeypatch):
    """token **不是**常量：换掉 ``features.bucket``，约束键面跟着换（不手抄 ``a0p0``）。"""
    token = "a2p1"
    monkeypatch.setattr(features, "bucket", lambda _query: token)
    keys = tuple(weights.bucket_key(item, token) for item in _D4_ITEMS)
    constraints = semantic_constraints.build("d4", keys)
    assert constraints
    assert all(constraint.keys == keys for constraint in constraints)
    assert all(f"token={token}" in constraint.source for constraint in constraints)
    lookup = dict(zip(constraints[0].keys, constraints[0].coefficients, strict=True))
    assert lookup[weights.bucket_key("装备先手", token)] == pytest.approx(4.1)


def test_d4_constraint_rejects_a_sample_key_space_without_the_d4_keys():
    """样本表缺 D4 的桶键 ⇒ 约束无法展开，响亮失败（不静默丢项）。"""
    keys = _d4_sample_keys()
    with pytest.raises(SystemExit):
        semantic_constraints.build("d4", keys[:2])


def test_d4_constraints_cover_the_unbucketed_sample_key_space():
    """v2 基键面（没有 ``@token``）：无身份与公开身份各一条，公开那条带 ``敌我关系 −5``。"""
    base_keys = tuple(weights.b_key(item) for item in _D4_ITEMS)
    constraints = semantic_constraints.build("d4", base_keys)
    assert [constraint.name for constraint in constraints] == [
        "d4_equip_before_lethal_slash",
        "d4_equip_before_lethal_slash_public",
    ]
    for constraint in constraints:
        assert constraint.keys == base_keys
        assert all("@" not in key for key in constraint.keys)
        assert constraint.gap([1.0] * len(base_keys)) == pytest.approx(0.1)

    no_identity, public = constraints
    lookup = dict(zip(no_identity.keys, no_identity.coefficients, strict=True))
    assert lookup[weights.b_key("装备先手")] == pytest.approx(4.1)
    assert lookup[weights.b_key("伤害牌底价")] == pytest.approx(-3.0)
    assert lookup[weights.b_key("目标数")] == pytest.approx(-1.0)
    assert lookup[weights.b_key("敌我关系")] == 0.0
    lookup = dict(zip(public.keys, public.coefficients, strict=True))
    assert lookup[weights.b_key("装备先手")] == pytest.approx(9.1)
    assert lookup[weights.b_key("伤害牌底价")] == pytest.approx(-3.0)
    assert lookup[weights.b_key("目标数")] == pytest.approx(-1.0)
    assert lookup[weights.b_key("敌我关系")] == pytest.approx(-5.0)
    assert lookup[weights.b_key("期望伤害")] == 0.0


def test_d4_constraint_rejects_a_base_key_space_without_the_d4_keys():
    """v2 基键样本表缺 D4 键 ⇒ 同样响亮失败（显式按键面选形状，不静默换键面）。"""
    base_keys = tuple(weights.b_key(item) for item in _D4_ITEMS)
    with pytest.raises(SystemExit):
        semantic_constraints.build("d4", base_keys[:2])


def test_the_shipped_weights_satisfy_the_d4_integer_gaps():
    """票 13 的落仓验收：仓里 B 表在无身份 / 公开身份两条 D4 上的整数量化 gap ≥ 0.0499。"""
    keys = tuple(weights.b_key(item) for item in _D4_ITEMS)
    constraints = semantic_constraints.build("d4", keys)
    values = [weights.weight(key) for key in keys]
    for constraint in constraints:
        gap = constraint.gap(values)
        assert gap >= 0.0499, (constraint.name, gap)


def test_quantized_constraints_are_repaired_by_the_cheapest_grid_move():
    """票 13 的整数 gap 在边界解上会被舍入掉一格：整数表修补按最小 |a| 挪 ±1 格（ai-v16）。

    夹具 = ai-v16 10k 拟合落仓值（无身份 0.069 OK / 公开身份 0.049 < 0.0499）；修补只许
    动公开约束里 ``|a|`` 最小的「目标数」（系数 −1.0）一格，不许碰「装备先手」「敌我关系」。
    """
    keys = tuple(weights.b_key(item) for item in _D4_ITEMS)
    no_identity, public = semantic_constraints.build("d4", keys)
    anchor_int = {
        key: round(weights.anchor(key) * weights.WEIGHT_SCALE) for key in keys
    }
    quantized = {
        weights.b_key("装备先手"): 1010,
        weights.b_key("伤害牌底价"): 1011,
        weights.b_key("目标数"): 1039,
        weights.b_key("期望伤害"): 1050,
        weights.b_key("敌我关系"): 1014,
    }
    values = [
        quantized.get(key, anchor_int[key]) / weights.WEIGHT_SCALE for key in keys
    ]
    assert no_identity.satisfied(values) is True
    assert public.gap(values) < 0.0499, "夹具必须先复现舍入掉到门槛下的那一格"

    repaired, changes = fit.repair_quantized_constraints(
        quantized,
        keys=keys,
        anchor_int=anchor_int,
        constraints=(no_identity, public),
        scale=weights.WEIGHT_SCALE,
    )

    values = [
        repaired.get(key, anchor_int[key]) / weights.WEIGHT_SCALE for key in keys
    ]
    assert no_identity.satisfied(values) is True
    assert public.satisfied(values) is True
    assert public.gap(values) >= 0.0499
    assert changes == {weights.b_key("目标数"): -1}, "只该动 |a| 最小的那一格"

    again, again_changes = fit.repair_quantized_constraints(
        repaired,
        keys=keys,
        anchor_int=anchor_int,
        constraints=(no_identity, public),
        scale=weights.WEIGHT_SCALE,
    )
    assert again == repaired, "已满足的整数表再修必须原样返回（幂等）"
    assert again_changes == {}


def test_the_bucketed_d4_constraints_project_and_report_the_integer_gap():
    """D4 多条约束的投影 / report：投影后每条满足，整数量化 gap 仍 > 0。"""
    keys = _d4_sample_keys()
    constraints = semantic_constraints.build("d4", keys)
    values = [1.0] * len(keys)
    for token in _D4_TOKENS:
        values[keys.index(weights.bucket_key("伤害牌底价", token))] = 1.02
    assert not any(constraint.satisfied(values) for constraint in constraints)

    lower = [0.95] * len(keys)
    upper = [1.05] * len(keys)
    projected = semantic_constraints.project_to_feasible(
        values, constraints, lower, upper
    )
    assert all(constraint.satisfied(projected) for constraint in constraints)
    assert all(
        low - 1e-12 <= value <= high + 1e-12
        for value, low, high in zip(projected, lower, upper, strict=True)
    )
    integer = [round(value * weights.WEIGHT_SCALE) / weights.WEIGHT_SCALE for value in projected]
    for constraint in constraints:
        block = semantic_constraints.report_block(constraint, projected, integer)
        assert block["margin"] == pytest.approx(semantic_constraints.D4_MARGIN)
        assert block["gap"] >= semantic_constraints.D4_MARGIN - 1e-12
        assert block["satisfied"] is True
        assert block["integer_gap"] > 0.0
        assert block["integer_satisfied"] is True


def test_half_space_projection_is_bounded_feasible_and_idempotent():
    """半空间 × 盒子的投影：落在交集内、贴边可复现、边界上再投不变。"""
    constraint = semantic_constraints.LinearConstraint(
        name="synthetic", keys=("a", "b"), coefficients=(1.0, -1.0), margin=0.0,
        source="test",
    )
    lower = [0.95, 0.95]
    upper = [1.05, 1.05]
    values = [0.95, 1.05]  # gap = 0.95 − 1.05 = −0.1，越界但盒内可行
    projected = semantic_constraints.project_to_feasible(
        values, (constraint,), lower, upper
    )
    assert constraint.gap(projected) >= -1e-12
    assert all(lo - 1e-12 <= value <= hi + 1e-12 for value, lo, hi in zip(projected, lower, upper, strict=True))
    again = semantic_constraints.project_to_feasible(
        projected, (constraint,), lower, upper
    )
    assert again == pytest.approx(projected)


def test_report_block_records_margin_gap_and_integer_reading():
    constraint = semantic_constraints.LinearConstraint(
        name="d4", keys=("a",), coefficients=(1.0,), margin=0.02, source="test"
    )
    block = semantic_constraints.report_block(constraint, [1.02], [1.02])
    assert block["margin"] == pytest.approx(0.02)
    assert block["gap"] == pytest.approx(1.02)
    assert block["satisfied"] is True
    assert block["integer_gap"] == pytest.approx(1.02)
    assert block["integer_satisfied"] is True


def test_cli_has_no_constraint_by_default_and_accepts_d4():
    parser = fit._build_parser()
    default = parser.parse_args(["fit", "--samples", "x", "--lambda-b", "1"])
    assert default.constraint == []
    chosen = parser.parse_args(
        ["fit", "--samples", "x", "--lambda-b", "1", "--constraint", "d4"]
    )
    assert chosen.constraint == ["d4"]


def test_render_records_the_semantic_constraint_line():
    report = _report(lose_weight=0.5, trust_region=0.05, valid_mod=5)
    report["constraints"] = [
        {
            "name": "d4_equip_before_lethal_slash",
            "margin": 0.02,
            "gap": 0.0201,
            "satisfied": True,
            "integer_gap": 0.019,
            "integer_satisfied": True,
            "source": "test",
        }
    ]
    source = fit.render_weights_data(report)
    assert "语义约束：" in source
    assert "d4_equip_before_lethal_slash" in source
    assert "margin = 0.02" in source
    assert "整数量化满足 = True" in source


# ---------------------------------------------------------------------------
# 票 06：局面桶（边界 / token / v3 往返 / 键展开）
# ---------------------------------------------------------------------------


def _bucket_query(alive: int, kind: str = "PLAY_PHASE") -> SimpleNamespace:
    """只带 ``bucket`` 允许读的两样东西：``query.view.players[].alive`` + ``query.kind``。"""
    players = tuple(
        SimpleNamespace(alive=index < alive) for index in range(max(alive, 5))
    )
    return SimpleNamespace(view=SimpleNamespace(players=players), kind=kind)


def test_bucket_encodes_the_preregistered_alive_and_phase_boundaries():
    """``alive`` ≤2 / 3–4 / ≥5 = a0/a1/a2；``phase`` 用与打分器同一个 QueryKind（p0/p1）。"""
    for alive, expected in {1: "a0", 2: "a0", 3: "a1", 4: "a1", 5: "a2", 6: "a2"}.items():
        assert features.bucket(_bucket_query(alive)) == expected + "p0"
    assert features.bucket(_bucket_query(4, "DODGE")) == "a1p1"
    assert features.bucket(_bucket_query(4, "RESPOND")) == "a1p1"
    # 单维桶集也走同一条 token 语法（诊断用；预注册主集仍是 alive × phase）
    assert features.bucket(_bucket_query(4), ("alive",)) == "a1"
    assert features.bucket(_bucket_query(4, "RESPOND"), ("phase",)) == "p1"


def test_bucket_and_token_validation_fail_loudly_on_unregistered_sets():
    """空集 / 未知维度 / 重复 / 顺序不对 / 未知询问类型都不静默给空 token。"""
    query = _bucket_query(3)
    for bucket_set in ((), ("lord",), ("phase", "alive"), ("alive", "alive")):
        with pytest.raises(ValueError):
            features.bucket(query, bucket_set)
    with pytest.raises(ValueError):
        features.bucket(query, "alive")
    with pytest.raises(ValueError):
        features.bucket(_bucket_query(3, "NOT_A_QUERY_KIND"))
    assert features.validate_bucket_token("a1p0") == "a1p0"
    assert features.validate_bucket_token("a1", ("alive",)) == "a1"
    for bad in ("a3p0", "a1p2", "a1", "a1p0x", ""):
        with pytest.raises(ValueError):
            features.validate_bucket_token(bad)
    with pytest.raises(ValueError):
        features.validate_bucket_token("p0a1")


def test_the_v3_bucket_header_is_the_preregistered_shape():
    """边界与 token 语法的**唯一真源**；改这里就是改预注册（票 04 §3 / §4.3）。"""
    assert fit._buckets_header(("alive", "phase")) == {
        "version": 1,
        "set": ["alive", "phase"],
        "alive": [[1, 2], [3, 4], [5, 5]],
        "phase": ["play", "other"],
    }
    assert fit._buckets_header(("alive",)) == {
        "version": 1,
        "set": ["alive"],
        "alive": [[1, 2], [3, 4], [5, 5]],
    }


def test_v3_samples_round_trip_and_expand_each_base_key_by_its_bucket(tmp_path):
    """v3 的 ``c`` / ``o`` 仍存基键；loader 按每行 ``u`` 展开成 ``b|<项名>@<token>``。"""
    buckets = fit._buckets_header(("alive", "phase"))
    path = _write_samples(
        tmp_path / "samples-v3.jsonl.gz",
        [
            _row(90000, 0, 1, 1, 3.5, 2, kind="PLAY_PHASE", u="a0p0"),
            _row(90000, 1, 2, -1, 4.5, 1, kind="RESPOND", u="a1p1"),
        ],
        schema=fit.SCHEMA_BUCKETED,
        buckets=buckets,
    )
    samples = fit.load_pair_samples(path, bucket_set=("alive", "phase"))
    assert samples.bucket_set == ("alive", "phase")
    assert samples.buckets == buckets
    assert (samples.queries, samples.games, samples.pairs) == (2, 1, 3)
    assert samples.candidates == 5
    assert list(samples.keys) == [
        "b|chosen@a0p0",
        "b|other@a0p0",
        "b|chosen@a1p1",
        "b|other@a1p1",
    ]
    assert all("@" in key for key in samples.keys)
    assert samples.data_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()


def test_v3_metadata_is_required_and_never_silently_dropped(tmp_path):
    """v3 不给 ``--bucket-set`` / v2 硬给 ``--bucket-set`` 都响亮失败（不猜、不丢 u）。"""
    buckets = fit._buckets_header(("alive", "phase"))
    v3 = _write_samples(
        tmp_path / "v3.jsonl.gz",
        [_row(90000, 0, 1, 1, 3.5, 1, kind="PLAY_PHASE", u="a0p0")],
        schema=fit.SCHEMA_BUCKETED,
        buckets=buckets,
    )
    with pytest.raises(SystemExit):
        fit.load_pair_samples(v3)
    v2 = _write_samples(tmp_path / "v2.jsonl.gz", [_row(90000, 0, 1, 1, 3.5, 1)])
    with pytest.raises(SystemExit):
        fit.load_pair_samples(v2, bucket_set=("alive", "phase"))


def test_v3_loader_rejects_a_foreign_header_or_a_bad_token(tmp_path):
    good = fit._buckets_header(("alive", "phase"))
    mismatched = _write_samples(
        tmp_path / "mismatched.jsonl.gz",
        [_row(90000, 0, 1, 1, 3.5, 1, kind="PLAY_PHASE", u="a0p0")],
        schema=fit.SCHEMA_BUCKETED,
        buckets=dict(good, version=2),
    )
    with pytest.raises(SystemExit):
        fit.load_pair_samples(mismatched, bucket_set=("alive", "phase"))

    missing = _write_samples(
        tmp_path / "missing-u.jsonl.gz",
        [_row(90000, 0, 1, 1, 3.5, 1, kind="PLAY_PHASE")],
        schema=fit.SCHEMA_BUCKETED,
        buckets=good,
    )
    with pytest.raises(SystemExit):
        fit.load_pair_samples(missing, bucket_set=("alive", "phase"))

    bad = _write_samples(
        tmp_path / "bad-u.jsonl.gz",
        [_row(90000, 0, 1, 1, 3.5, 1, kind="PLAY_PHASE", u="a9p0")],
        schema=fit.SCHEMA_BUCKETED,
        buckets=good,
    )
    with pytest.raises(SystemExit):
        fit.load_pair_samples(bad, bucket_set=("alive", "phase"))

    conflict = _row(90000, 0, 1, 1, 3.5, 1, kind="PLAY_PHASE", u="a0p0")
    conflict["c"] = [["b|chosen@shadow", 1.0]]
    separator = _write_samples(
        tmp_path / "separator.jsonl.gz",
        [conflict],
        schema=fit.SCHEMA_BUCKETED,
        buckets=good,
    )
    with pytest.raises(SystemExit):
        fit.load_pair_samples(separator, bucket_set=("alive", "phase"))


def test_no_score_item_name_uses_the_bucket_separator():
    """``@`` 是桶键分隔符：既有的 ``Score.add`` 项名（字面量）里一个都不能有它。"""
    source = (ROOT / "src" / "sgs" / "agents" / "heuristic.py").read_text(
        encoding="utf-8"
    )
    names = re.findall(r'\.add\(\s*"([^"]*)"', source)
    assert len(names) >= 30, "扫描面退化了（字面量项名少于 30）"
    assert [name for name in names if "@" in name] == []


def test_the_cli_parses_the_bucket_set_and_keeps_v2_as_the_default():
    parser = fit._build_parser()
    collect = parser.parse_args(["collect", "--games", "1", "--out", "x"])
    assert (collect.bucket_set, collect.weights_ref) == (None, None)
    chosen = parser.parse_args(
        [
            "collect",
            "--games",
            "1",
            "--out",
            "x",
            "--bucket-set",
            "alive,phase",
            "--weights-ref",
            "ai-v13",
        ]
    )
    assert fit.parse_bucket_set(chosen.bucket_set) == ("alive", "phase")
    assert chosen.weights_ref == "ai-v13"
    fitting = parser.parse_args(["fit", "--samples", "x", "--lambda-b", "1"])
    assert fitting.bucket_set is None
    assert fit.parse_bucket_set(None) is None
    with pytest.raises(SystemExit):
        fit.parse_bucket_set("")
    with pytest.raises(SystemExit):
        fit.parse_bucket_set("alive,lord")


def test_render_records_the_bucket_set_only_for_bucketed_reports():
    report = _report(lose_weight=0.0, trust_region=0.05, valid_mod=5)
    report["buckets"] = fit._buckets_header(("alive", "phase"))
    source = fit.render_weights_data(report)
    assert "桶集：alive,phase" in source
    assert "桶集：" not in fit.render_weights_data(_report())


# ---------------------------------------------------------------------------
# 票 07：候选矩阵的表示选择（auto / dense / sparse）
# ---------------------------------------------------------------------------


def test_matrix_auto_switches_to_sparse_only_past_the_preregistered_limits():
    """auto：键 >128 **或** dense 估算 >8 GiB ⇒ sparse（design-04 的 §5.2）；显式表示不改判。

    10k 的真实形状：v3 展开后 492 键 ⇒ 27.79 GB ⇒ sparse；v2（82 键）≈4.63 GB ⇒ dense
    ——后者是"默认路径仍逐字节复现 ai-v14"的前提。
    """
    assert fit.choose_matrix_kind(7_060_912, 492, 35_000_000) == "sparse"
    assert fit.choose_matrix_kind(7_060_912, 82, 35_000_000) == "dense"
    # 键阈值本身：128 仍 dense、129 翻面（判据是严格大于）
    assert fit.choose_matrix_kind(1, 128, 4) == "dense"
    assert fit.choose_matrix_kind(1, 129, 4) == "sparse"
    # 字节预算本身：恰好 8 GiB 仍 dense，多一个候选就 sparse
    boundary = fit.DENSE_BYTE_BUDGET // (8 * 64)
    assert fit.choose_matrix_kind(boundary, 64, 1) == "dense"
    assert fit.choose_matrix_kind(boundary + 1, 64, 1) == "sparse"
    # 显式表示不被估算改判（等价性读数要同一份样本各走一遍两条路径）
    assert fit.choose_matrix_kind(1, 492, 1, requested="dense") == "dense"
    assert fit.choose_matrix_kind(1, 2, 1, requested="sparse") == "sparse"
    with pytest.raises(ValueError):
        fit.choose_matrix_kind(1, 2, 1, requested="bogus")


def test_matrix_estimates_are_the_byte_formulas_and_get_reported():
    """估算 = 口径公式；``report()`` 的字段名就是票面 07 的验收口径。"""
    candidates, keys, nnz = 7_060_912, 492, 35_000_000
    dense_bytes = fit.estimate_dense_bytes(candidates, keys)
    sparse_bytes = fit.estimate_sparse_bytes(candidates, nnz)
    assert dense_bytes == candidates * keys * 8 == 27_791_749_632
    assert sparse_bytes == nnz * 12 + (candidates + 1) * 8
    # sparse 估算只按实际 nnz 算：这就是"27.8GB → 0.48GB"的可复核口径
    assert fit.matrix_plan(candidates, keys, nnz).kind == "sparse"
    plan = fit.matrix_plan(candidates, keys, nnz)
    assert (plan.candidates, plan.keys, plan.nnz) == (candidates, keys, nnz)
    assert plan.dense_bytes_estimate == dense_bytes
    assert plan.matrix_bytes_estimate == sparse_bytes
    assert plan.report() == {
        "matrix": "sparse",
        "keys": keys,
        "nnz": nnz,
        "matrix_bytes_estimate": sparse_bytes,
        "dense_bytes_estimate": dense_bytes,
        "matrix_chunk": fit.SPARSE_DIFFERENCE_CHUNK,
    }
    # dense 侧的 report 记的是 dense 的常驻估算，不是稀疏估算
    dense_plan = fit.matrix_plan(100, 82, 500)
    assert dense_plan.report()["matrix_bytes_estimate"] == fit.estimate_dense_bytes(100, 82)


def test_matrix_plan_defaults_the_chunk_per_representation_and_rejects_bad_chunks():
    """dense 保持 08c 的 262,144（复现字节）；sparse 取 131,072；显式分块优先。"""
    dense = fit.matrix_plan(100, 82, 500)
    assert (dense.kind, dense.chunk) == ("dense", fit.DENSE_DIFFERENCE_CHUNK)
    assert fit.DENSE_DIFFERENCE_CHUNK == 262_144
    sparse = fit.matrix_plan(100, 129, 500)
    assert (sparse.kind, sparse.chunk) == ("sparse", fit.SPARSE_DIFFERENCE_CHUNK)
    assert fit.SPARSE_DIFFERENCE_CHUNK == 131_072
    tuned = fit.matrix_plan(100, 129, 500, chunk=65_536)
    assert tuned.chunk == 65_536
    assert tuned.matrix_bytes_estimate == fit.estimate_sparse_bytes(100, 500)
    for bad in (0, -1):
        with pytest.raises(ValueError):
            fit.matrix_plan(100, 129, 500, chunk=bad)


def test_cli_exposes_the_matrix_knobs_with_auto_as_the_default():
    """``--matrix`` 缺省 auto（v2 的默认路径不动）；显式 dense / sparse 用于等价性读数。"""
    parser = fit._build_parser()
    default = parser.parse_args(["fit", "--samples", "x", "--lambda-b", "1"])
    assert (default.matrix, default.matrix_chunk) == (fit.AUTO_MATRIX, None)
    assert fit.MATRIX_KINDS == ("auto", "dense", "sparse")
    forced = parser.parse_args(
        [
            "fit",
            "--samples",
            "x",
            "--lambda-b",
            "1",
            "--matrix",
            "sparse",
            "--matrix-chunk",
            "65536",
        ]
    )
    assert (forced.matrix, forced.matrix_chunk) == ("sparse", 65_536)
    with pytest.raises(SystemExit):
        parser.parse_args(["fit", "--samples", "x", "--lambda-b", "1", "--matrix", "bogus"])

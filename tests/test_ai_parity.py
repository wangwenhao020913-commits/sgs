"""AI 打分批的**票档入口**：这条守卫只要 7 s，必须跟着每次 `src/**` 改动跑。

为什么单独一片（2026-12-12 复盘 P6 的根因修复）：整份 `tests/test_heuristic_ai.py` 是
"统计类"（≈2 min+，只在全量档跑），于是这条 7 s 的守卫**从没在门禁里跑过**——sp2-zhugeke
那批 14:54 录的读数、15:16 又改了技能文件，读数当场作废却没人看见，一直到下一次全量档。

**一处实现、两处入口**：批次组装与两个常量仍住 `tests/test_heuristic_ai.py`（那段长注释就是
这根常量的来历账），本文件只放**断言**，不复制批次、不重算摘要。
"""

from __future__ import annotations

import pytest

from test_heuristic_ai import (
    PARITY_CANDIDATES,
    PARITY_DIGEST,
    parity_constants,
    record_parity_batch,
)


@pytest.fixture(scope="module")
def _scored_batch() -> tuple[list[str], list[str]]:
    """这条守卫只有一次运行（≈7 s）：两条用例共读它。"""
    return record_parity_batch()


def test_the_score_refactor_keeps_every_candidate_score_float_for_float(_scored_batch):
    """parity：分项改写前后，同一批询问逐条返回**同一 float**（不是"同一决策"）。

    摘要里的两处坐标已归一化掉（``query.seq`` / ``answers_seq``）：记录流漂移不该要求重录，
    会动的只剩分数本身。红了先查 ``Score`` 的累加次序（整段一次加 vs 逐项加），**不要直接
    重录**；确属"打分器真的改了"才用 `tools/hero_add_closeout.py --record-parity --apply`。
    """
    lines, _ = _scored_batch

    count, digest = parity_constants(lines)
    assert count == PARITY_CANDIDATES
    assert digest == PARITY_DIGEST, (
        "分项改写改了分数：先查 Score 的累加次序（整段一次加 vs 逐项加），不要重录摘要"
    )


def test_every_candidate_score_is_the_sum_of_its_own_items(_scored_batch):
    """trace 打开时，每个候选都有分项、且**分项之和 == 返回值**（同一份代码产出）。"""
    _, violations = _scored_batch

    assert not violations, "；".join(violations[:5])

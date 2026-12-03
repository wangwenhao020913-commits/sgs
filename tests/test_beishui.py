"""关键词「背水」的业务层约定（``src/sgs/skills/beishui.py``；背水批·票 01 / 02）。

三条不变量（用户 2026-12-04 口述，机制权威 = ``.scratch/beishui-batch/spec.md`` §1）：

- **B1 选项面现算**：前置成立 **且所有选项都能执行** ⇒ 闭集里多一条；否则**不出现**。
  用户 2026-12-04 追加：「其中一项不可执行时，不能背水」。
- **B2 先代价、后选项**：段序 = ``(代价?, 选项 1, 选项 2 …)``。
- **B3 先压栈、后执行**：段序定稿只写一次；代价段挂起（压帧）时，纯写入的选项段仍在
  **同一个 pass** 里跑完，最后统一把代价帧的 ``"stay"`` 上抛。
"""

from __future__ import annotations

from typing import Any

from sgs.skills.beishui import (
    BEISHUI_COST,
    BEISHUI_PLAN,
    beishui_id,
    beishui_options,
    beishui_plan,
    run_beishui,
)


class _Frame:
    """最小帧：本模块只读 ``frame.data``。"""

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}


class _Host:
    """最小宿主：本模块的回调不调任何引擎能力。"""


def test_beishui_id_is_per_skill() -> None:
    """选项 id 带技能前缀（两将的代价不同 ⇒ 不能共用一条 AI 权重 / 文案键）。"""
    assert beishui_id("yilie") == "yilie:beishui"
    assert beishui_id("zhenxi") == "zhenxi:beishui"


def test_beishui_options_need_the_precondition_and_every_option_available() -> None:
    """B1：不成立 ⇒ **不出现**（不是置灰）。"""
    plain = ("yilie:1", "yilie:2")
    full = ("yilie:1", "yilie:2", "yilie:beishui")

    assert beishui_options(plain, beishui="yilie:beishui") == full
    assert (
        beishui_options(plain, beishui="yilie:beishui", precondition=False) == plain
    )
    assert (
        beishui_options(plain, beishui="yilie:beishui", all_available=False) == plain
    )
    assert beishui_options((), beishui="yilie:beishui") == ()


def test_beishui_plan_orders_the_cost_first_and_is_frozen_once() -> None:
    """B3：段序在任何一段开始之前定稿，且**只写一次**（重入读同一份）。"""
    frame = _Frame()
    plan = beishui_plan(
        frame, chosen="yilie:beishui", options=("yilie:1", "yilie:2"), has_cost=True
    )
    assert plan == (BEISHUI_COST, "yilie:1", "yilie:2")
    assert frame.data[BEISHUI_PLAN] == plan
    # 定稿之后再问一次（模拟重入时选项答案被重新读一遍）⇒ 仍然返回同一份。
    assert (
        beishui_plan(
            frame, chosen="yilie:1", options=("yilie:1", "yilie:2"), has_cost=True
        )
        == plan
    )


def test_beishui_plan_for_a_plain_choice_is_that_option_alone() -> None:
    """选普通项 ⇒ 段序只有它自己，代价段不存在。"""
    frame = _Frame()
    plan = beishui_plan(
        frame, chosen="yilie:2", options=("yilie:1", "yilie:2"), has_cost=True
    )
    assert plan == ("yilie:2",)


def test_run_beishui_pays_then_runs_the_options_in_page_order() -> None:
    """B2：代价 → 选项 1 → 选项 2。"""
    frame = _Frame()
    seen: list[str] = []

    def cost(host: Any, f: Any) -> None:
        seen.append("cost")

    effects = {
        "yilie:1": lambda host, f: seen.append("yilie:1"),
        "yilie:2": lambda host, f: seen.append("yilie:2"),
    }
    control = run_beishui(
        _Host(),
        frame,
        chosen="yilie:beishui",
        options=("yilie:1", "yilie:2"),
        cost=cost,
        effects=effects,
    )
    assert control is None
    assert seen == ["cost", "yilie:1", "yilie:2"]


def test_run_beishui_does_not_redo_a_segment_on_reentry() -> None:
    """逐段完成位先落、再执行 ⇒ 重入一段都不重跑。"""
    frame = _Frame()
    seen: list[str] = []
    effects = {"yilie:1": lambda host, f: seen.append("yilie:1")}

    run_beishui(
        _Host(),
        frame,
        chosen="yilie:1",
        options=("yilie:1",),
        cost=None,
        effects=effects,
    )
    assert seen == ["yilie:1"]

    seen.clear()
    run_beishui(
        _Host(),
        frame,
        chosen="yilie:1",
        options=("yilie:1",),
        cost=None,
        effects=effects,
    )
    assert seen == []


def test_run_beishui_still_lands_the_options_when_the_cost_suspends() -> None:
    """B3 的"阵亡不吞效果"：代价段压帧挂起时，纯写入的选项段**同一个 pass** 跑完。

    `出牌阶段开始时` 这类帧外时机的帧不压栈（住 `_turn_data`），操作者被自己的代价打死时
    它会被回合收尾清掉、不再重入 —— 所以后续段不能等重入。
    """
    frame = _Frame()
    seen: list[str] = []

    def cost(host: Any, f: Any) -> str:
        seen.append("cost")
        return "stay"

    effects = {
        "yilie:1": lambda host, f: seen.append("yilie:1"),
        "yilie:2": lambda host, f: seen.append("yilie:2"),
    }
    control = run_beishui(
        _Host(),
        frame,
        chosen="yilie:beishui",
        options=("yilie:1", "yilie:2"),
        cost=cost,
        effects=effects,
    )
    assert control == "stay", "代价帧的挂起照旧上抛"
    assert seen == ["cost", "yilie:1", "yilie:2"], "代价之后的段不能被吞掉"


def test_run_beishui_without_a_cost_runs_only_the_chosen_option() -> None:
    """谋田豫：背水没有代价 ⇒ 段序里没有代价段，只跑那两项。"""
    frame = _Frame()
    seen: list[str] = []
    effects = {
        "zhenxi:1": lambda host, f: seen.append("zhenxi:1"),
        "zhenxi:2": lambda host, f: seen.append("zhenxi:2"),
    }
    run_beishui(
        _Host(),
        frame,
        chosen="zhenxi:beishui",
        options=("zhenxi:1", "zhenxi:2"),
        cost=None,
        effects=effects,
    )
    assert seen == ["zhenxi:1", "zhenxi:2"]
    assert frame.data[BEISHUI_PLAN] == ("zhenxi:1", "zhenxi:2")


def test_run_beishui_does_not_mark_a_suspending_segment_done() -> None:
    """**会挂起的选项段**（提问 / 搬牌）那一次不算完成：重入要回到这一段。

    代价段相反——它压出的子帧一旦结算就不会重来，故**先落位**。两条次序分开写，否则
    "段一挂起、重入时被自己的完成位跳过"（谋田豫【震袭】的实现期实测踩到过一次）。
    """
    frame = _Frame()
    attempts = {"n": 0}
    seen: list[str] = []

    def suspending(host: Any, f: Any) -> Any:
        attempts["n"] += 1
        if attempts["n"] == 1:
            seen.append("ask")
            return "stay"
        seen.append("done")
        return None

    effects = {"zhenxi:2": suspending}
    first = run_beishui(
        _Host(), frame, chosen="zhenxi:2", options=("zhenxi:2",), cost=None, effects=effects
    )
    assert first == "stay"
    assert f"beishui_done:zhenxi:2" not in frame.data, "挂起的那一次不能算完成"
    second = run_beishui(
        _Host(), frame, chosen="zhenxi:2", options=("zhenxi:2",), cost=None, effects=effects
    )
    assert second is None
    assert seen == ["ask", "done"]
    third = run_beishui(
        _Host(), frame, chosen="zhenxi:2", options=("zhenxi:2",), cost=None, effects=effects
    )
    assert third is None and seen == ["ask", "done"], "第三次不该再跑"

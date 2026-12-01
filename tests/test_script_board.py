"""棋盘的纯函数（M7 票 16；票 03 §2 的图语义 + 票 04 §1 的字段表；M8 票 04 的可达性覆盖）。

这一层只吃「大节快照 + 进度 + 标签 + 覆盖」，**每次现算**：入口（``col == 0``）/ 出口
（``col == cols-1``，均可多个）/ ``available_next`` / 当前大节推进。``available_next`` 与
入口 / 出口**不进存档**（票 04 §0 纪律 1：落盘的派生值会变成第二份真相）。

**候选集有两级合同**（M8 票 04）：``next_candidates`` 空集 = "这一步之后没有路"（结算层据此
判 ``RunEnded(reason="no_path")``）；``available_next`` 把空集升级成可读的 :class:`DeadEndError`
（无出边且非出口、出边全被标签挡住、出边全指向已结算节点、出口已关闭、大节没有入口）。
"本大节已打通"是**正常终局**，用 :class:`LayerCleared` 与死路区分开（也不返回空元组）。

**可达性覆盖**（ADR-034）：``ReachOverride{col, nodes, source}`` 只从**写它的那个节点**
（``source``）出发、只在下一列生效，**取代**边、滤掉已结算目标；进节点即消耗（写
``pending`` 的那次落盘清空它）。

测试只经 ``sgs.script`` 公开接缝；图用手搓的 ``Layer``（不读内置剧本——它会随票 28 变）。
事件改路那一段走 ``tests/support/script_mode`` 的手搓剧本库（与 ``tests/test_script_settle.py``
同一套进料），因为 ``open_reach`` / ``close_node`` 必须经**真结算**才能落进 ``RunState``。
"""

from __future__ import annotations

from typing import Any

import pytest

from sgs.data import Edge, EventOption, Grid, Layer, Node, Requirement, Script, ScriptLibrary
from sgs.script import (
    DeadEndError,
    LayerCleared,
    NodeStatus,
    Pending,
    PendingSpec,
    RevealedSpec,
    RunEnded,
    RunState,
    ScriptError,
    SettleOrder,
    ShopSpec,
    ShopStock,
    UnknownSpec,
    available_next,
    current_node,
    enter_node,
    entry_nodes,
    exit_nodes,
    layer_cleared,
    next_candidates,
    next_layer_index,
    outgoing_edges,
    progress_key,
    requirement_met,
    settle_node,
)

# 编辑期警告与 ``ReachOverride`` 没有从 ``sgs.script`` 再导出（``__init__.py`` 不在本票
# ``Touches``），测试按票 03 的同一姿态深导：名字在 ``sgs.script.board`` 里是公开的。
from sgs.script.board import single_target_warnings

from support.script_mode import completed, probe_layer
from support.script_mode import library as script_library
from support.script_mode import run_state, value_table

LAYER_ID = "l1"
"""本节的大节 id（进度键的前缀）。"""

COLS = 4
"""网格列数：``col == 0`` 是入口、``col == COLS-1`` 是出口。"""


def _node(node_id: str, row: int, col: int) -> Node:
    return Node(id=node_id, row=row, col=col, room=f"room.{node_id}")


def _edge(source: str, target: str, requires: Requirement | None = None) -> Edge:
    return Edge(
        **{
            "from": source,
            "to": target,
            "requires": requires or Requirement(),
        }
    )


def _layer() -> Layer:
    """一张两行四列的图，覆盖入口 / 多出口 / 标签条件 / 无出边的死路节点。

    ::

        entry_a ─┬─> mid_a ─┬─[flag.a]─> mid_c ──> exit_a
                 │          └─[!flag.dark]─> mid_d ─┬─> exit_a
        entry_b ─┴─> mid_b（无出边、不是出口）        └─> exit_b

    ``mid_b`` 是**故意**留的死路节点；``exit_a`` / ``exit_b`` 是**多出口**。
    """
    return Layer(
        id=LAYER_ID,
        name="大节一",
        grid=Grid(rows=2, cols=COLS),
        nodes=(
            _node("entry_a", 0, 0),
            _node("entry_b", 1, 0),
            _node("mid_a", 0, 1),
            _node("mid_b", 1, 1),
            _node("mid_c", 0, 2),
            _node("mid_d", 1, 2),
            _node("exit_a", 0, 3),
            _node("exit_b", 1, 3),
        ),
        edges=(
            _edge("entry_a", "mid_a"),
            _edge("entry_a", "mid_b"),
            _edge("entry_b", "mid_a"),
            _edge("mid_a", "mid_c", Requirement(flags=("flag.a",))),
            _edge("mid_a", "mid_d", Requirement(not_flags=("flag.dark",))),
            _edge("mid_c", "exit_a"),
            _edge("mid_d", "exit_a"),
            _edge("mid_d", "exit_b"),
        ),
    )


def _reach_layer() -> Layer:
    """四列三行：``hub`` 的出边**只**到 ``only``，而 col 2 的 ``island`` **没有入边**。

    ::

        entry(0,0) ──> hub(0,1) ──> only(0,2) ──> exit(0,3)
                                       island(1,2) ──> exit(0,3)

    ``island`` 是"本来没有连线"的那一格：仙人指路要能把它打开（ADR-034 的正例）；
    ``entry`` / ``hub`` 之外的列号差都是"不是下一列"的反例。
    """
    return Layer(
        id=LAYER_ID,
        name="覆盖大节",
        grid=Grid(rows=2, cols=4),
        nodes=(
            _node("entry", 0, 0),
            _node("hub", 0, 1),
            _node("only", 0, 2),
            _node("island", 1, 2),
            _node("exit", 0, 3),
        ),
        edges=(
            _edge("entry", "hub"),
            _edge("hub", "only"),
            _edge("only", "exit"),
            _edge("island", "exit"),
        ),
    )


def _reach(
    col: int, nodes: tuple[str, ...], *, source: str = progress_key(LAYER_ID, "hub")
):
    """一条可达性覆盖（``ReachOverride`` 不从 ``sgs.script`` 再导出，经 ``RunState`` 的字段造）。

    ``source`` 是写入方的进度键（审计 / 界面提示用），缺省 = ``l1/hub``。
    """
    return run_state(reach={"col": col, "nodes": nodes, "source": source}).reach


def _statuses(*settled: tuple[str, NodeStatus]) -> dict[str, NodeStatus]:
    """把 ``("entry_a", COMPLETED)`` 之类的对子铺成 ``node_status``（进度键）。"""
    return {progress_key(LAYER_ID, node_id): state for node_id, state in settled}


def _ids(nodes: tuple[Node, ...]) -> list[str]:
    return [node.id for node in nodes]


def test_single_target_warnings_name_the_nodes_with_only_one_way_forward() -> None:
    """编辑期警告（M8 票 04 / Q21）：出边目标唯一的节点列出来——作者该给它第二条路。

    ``_layer`` 里两个这样的节点：``entry_b``（只有一条边到 ``mid_a``）与 ``mid_c``（只有一条
    边到 ``exit_a``）。``entry_a`` / ``mid_a`` / ``mid_d`` 有两条边指向两个不同目标，不警告；
    出口没有出边，也不算"目标唯一"。警告**不判红**：单线大节是合法写法，只是更脆。
    """
    warnings = single_target_warnings(_layer())

    assert [(warning.node_id, warning.target) for warning in warnings] == [
        ("entry_b", "mid_a"),
        ("mid_c", "exit_a"),
    ]


def test_two_edges_to_the_same_target_still_warn() -> None:
    """"看起来有两条边、其实只有一条路"也是这条警告的对象（不同目标才叫选择）。"""
    layer = Layer(
        id=LAYER_ID,
        name="同目标两条边",
        grid=Grid(rows=1, cols=2),
        nodes=(_node("entry", 0, 0), _node("exit", 0, 1)),
        edges=(_edge("entry", "exit"), _edge("entry", "exit")),
    )

    assert [
        (warning.node_id, warning.target) for warning in single_target_warnings(layer)
    ] == [("entry", "exit")]


# ---------------------------------------------------------------------------
# 入口 / 出口：每次现算、均可多个
# ---------------------------------------------------------------------------


def test_entry_nodes_are_the_nodes_in_column_zero() -> None:
    assert _ids(entry_nodes(_layer())) == ["entry_a", "entry_b"]


def test_exit_nodes_are_the_nodes_in_the_last_column_and_may_be_several() -> None:
    assert _ids(exit_nodes(_layer())) == ["exit_a", "exit_b"]


def test_the_board_starts_at_the_entries() -> None:
    """``pending`` 为空、还没有已结算节点 ⇒ 可到达集 = 本大节入口。"""
    assert _ids(available_next(_layer(), node_status={})) == ["entry_a", "entry_b"]


def test_after_a_settled_node_the_candidates_are_its_outgoing_edges() -> None:
    statuses = _statuses(("entry_a", NodeStatus.COMPLETED))

    assert current_node(_layer(), node_status=statuses).id == "entry_a"
    assert _ids(available_next(_layer(), node_status=statuses)) == ["mid_a", "mid_b"]


def test_outgoing_edges_keep_the_author_order_and_name_unknown_nodes() -> None:
    layer = _layer()

    assert [(edge.from_, edge.to) for edge in outgoing_edges(layer, "mid_d")] == [
        ("mid_d", "exit_a"),
        ("mid_d", "exit_b"),
    ]
    with pytest.raises(ScriptError) as error:
        outgoing_edges(layer, "nope")
    assert error.value.rule_id == "script.board.node_not_found"


# ---------------------------------------------------------------------------
# 标签过滤：requires{flags, not_flags}
# ---------------------------------------------------------------------------


def test_requirement_met_reads_flags_and_not_flags() -> None:
    requirement = Requirement(flags=("flag.a",), not_flags=("flag.dark",))

    assert not requirement_met(requirement, ())
    assert requirement_met(requirement, ("flag.a",))
    assert not requirement_met(requirement, ("flag.a", "flag.dark"))
    assert requirement_met(Requirement(), ())


def test_missing_flags_hide_the_gated_edge_but_not_the_open_one() -> None:
    statuses = _statuses(("entry_a", NodeStatus.COMPLETED), ("mid_a", NodeStatus.COMPLETED))

    assert _ids(available_next(_layer(), node_status=statuses)) == ["mid_d"]
    assert _ids(available_next(_layer(), flags=("flag.a",), node_status=statuses)) == [
        "mid_c",
        "mid_d",
    ]


def test_not_flags_hides_the_forbidden_edge() -> None:
    statuses = _statuses(("entry_a", NodeStatus.COMPLETED), ("mid_a", NodeStatus.COMPLETED))

    assert _ids(
        available_next(_layer(), flags=("flag.a", "flag.dark"), node_status=statuses)
    ) == ["mid_c"]


# ---------------------------------------------------------------------------
# 已完成 / 已关闭：不再作为候选
# ---------------------------------------------------------------------------


def test_a_closed_node_is_not_offered_again_but_the_run_goes_on() -> None:
    """意外战败 ⇒ 节点关闭、整轮继续（票 03 §4）：关闭的节点**不再作为候选**。"""
    statuses = _statuses(("entry_a", NodeStatus.COMPLETED), ("mid_a", NodeStatus.CLOSED))

    assert current_node(_layer(), node_status=statuses).id == "mid_a"
    assert _ids(available_next(_layer(), flags=("flag.a",), node_status=statuses)) == [
        "mid_c",
        "mid_d",
    ]


def test_settled_targets_are_not_offered_again() -> None:
    """出边指向已 ``closed`` 的目标 ⇒ 不再作为候选（逐节点核对：``mid_a`` 之后）。"""
    statuses = _statuses(
        ("mid_a", NodeStatus.COMPLETED),
        ("mid_c", NodeStatus.CLOSED),
    )

    assert _ids(next_candidates(_layer(), "mid_a", flags=("flag.a",), node_status=statuses)) == [
        "mid_d"
    ]


def test_all_targets_settled_returns_an_empty_candidate_set() -> None:
    """出边全指向已结算目标 ⇒ ``next_candidates`` 返回**空元组**（M8 票 04：不再抛错）。

    空集是**结算层**的判据（``RunEnded(reason="no_path")``，见 :mod:`sgs.script.settle`）；
    ``available_next``（"替我选一个"的接口）仍把它升级成可读的 :class:`DeadEndError`，
    二者分工见模块文档。
    """
    statuses = _statuses(
        ("mid_a", NodeStatus.COMPLETED),
        ("mid_c", NodeStatus.CLOSED),
        ("mid_d", NodeStatus.COMPLETED),
    )

    assert next_candidates(_layer(), "mid_a", flags=("flag.a",), node_status=statuses) == ()


def test_a_node_without_outgoing_edges_returns_an_empty_candidate_set() -> None:
    """``mid_b`` 没有出边、也不是出口 ⇒ ``next_candidates`` 给空集（结算层据此判 ``no_path``）。"""
    statuses = _statuses(("mid_b", NodeStatus.COMPLETED))

    assert next_candidates(_layer(), "mid_b", node_status=statuses) == ()


def test_edges_blocked_by_flags_return_an_empty_candidate_set() -> None:
    """出边全被标签挡住 ⇒ ``next_candidates`` 给空集；``available_next`` 仍报可读原因。"""
    statuses = _statuses(("mid_a", NodeStatus.COMPLETED))

    assert next_candidates(_layer(), "mid_a", flags=("flag.dark",), node_status=statuses) == ()
    with pytest.raises(DeadEndError) as error:
        available_next(_layer(), flags=("flag.dark",), node_status=statuses)
    assert error.value.rule_id == "script.board.dead_end.flags_blocked"


# ---------------------------------------------------------------------------
# 可达性覆盖（M8 票 04 / ADR-034）：只在下一列生效、取代边、滤掉已关闭
# ---------------------------------------------------------------------------


def test_a_reach_override_opens_the_whole_next_column_even_without_incoming_edges() -> None:
    """仙人指路 = 下一列**全部**节点：``island`` 本来没有入边，覆盖之后也进得去。

    对照：同一进度下按边算只给得出 ``only``（``hub`` 的唯一出边）。
    """
    layer = _reach_layer()
    statuses = _statuses(("hub", NodeStatus.COMPLETED))

    assert _ids(available_next(layer, node_status=statuses)) == ["only"]
    assert _ids(
        available_next(layer, node_status=statuses, reach=_reach(2, ("only", "island")))
    ) == ["only", "island"]


def test_a_reach_override_replaces_the_edges_instead_of_joining_them() -> None:
    """覆盖**取代**边（不并集）：只点名 ``island`` 时，边上可到的 ``only`` 不再出现。"""
    statuses = _statuses(("hub", NodeStatus.COMPLETED))

    candidates = _ids(
        available_next(_reach_layer(), node_status=statuses, reach=_reach(2, ("island",)))
    )

    assert candidates == ["island"]
    assert "only" not in candidates, "边上的目标不许并进覆盖"


def test_the_reach_override_filters_out_the_closed_and_completed_nodes() -> None:
    """已关闭 / 已完成的节点**任何进入方式**都进不去（覆盖也一样）。"""
    statuses = _statuses(
        ("hub", NodeStatus.COMPLETED),
        ("island", NodeStatus.CLOSED),
        ("only", NodeStatus.COMPLETED),
    )

    assert (
        next_candidates(
            _reach_layer(),
            "hub",
            node_status=statuses,
            reach=_reach(2, ("only", "island")),
        )
        == ()
    )
    assert _ids(
        available_next(
            _reach_layer(),
            node_status=_statuses(("hub", NodeStatus.COMPLETED), ("island", NodeStatus.CLOSED)),
            reach=_reach(2, ("only", "island")),
        )
    ) == ["only"]


def test_an_override_whose_targets_are_all_settled_falls_back_to_the_edges() -> None:
    """覆盖过滤后为空 ⇒ **退回按边算**（不是死路）：票面 §3 的 fallback。"""
    statuses = _statuses(("hub", NodeStatus.COMPLETED), ("island", NodeStatus.CLOSED))

    assert _ids(
        available_next(_reach_layer(), node_status=statuses, reach=_reach(2, ("island",)))
    ) == ["only"]


def test_an_override_for_a_column_that_is_not_the_next_one_is_ignored() -> None:
    """``reach.col`` 不是写入列 + 1 ⇒ 整条覆盖被忽略（下下列 / 同列 / 更小的列都算）。"""
    layer = _reach_layer()
    statuses = _statuses(("hub", NodeStatus.COMPLETED))

    for col in (0, 1, 3):
        assert _ids(
            available_next(layer, node_status=statuses, reach=_reach(col, ("exit",)))
        ) == ["only"], f"col {col} 不是 hub 的下一列，覆盖不该生效"


def test_entering_a_node_clears_the_reach_override() -> None:
    """**进节点即消耗**（票 04 / ADR-034）：写 ``pending`` 的那一次落盘把 ``reach`` 清空。

    走真入口 ``enter_node``（不是手搓 ``model_copy``）：覆盖挂在一条**真实**的 ``RunState`` 上，
    进完节点它就是 ``None``——一次性的事实不会跨节点残留。
    """
    stale = run_state(
        reach={
            "col": 1,
            "nodes": ("draw",),
            "source": progress_key(LAYER_ID, "entry"),
        }
    )

    entered = enter_node(
        run=stale,
        library=script_library(),
        node_id="draw",
        value_table=value_table(),
    )

    assert entered.pending is not None
    assert entered.pending.node_id == progress_key(LAYER_ID, "draw")
    assert entered.reach is None, "写 pending 与清 reach 是同一次落盘"
    assert stale.reach is not None, "旧快照不变（RunState 不可变）"


# ---------------------------------------------------------------------------
# 事件改路（M8 票 04）：open_reach 写进存档、close_node 关节点、死路终局
# ---------------------------------------------------------------------------


def _event_library(*effects: dict[str, Any]) -> ScriptLibrary:
    """把 ``ev.village`` 的选项换成只带给定效果的**单选项**（改路测试用）。

    进入 ``unknown_village`` 时抽到的就是它（``ep.village`` 只有这一条），故这里只改事件内容，
    不碰房间 / 大节 / 抽取路径。
    """
    library = script_library()
    option = EventOption.model_validate({"text": "改路", "effects": list(effects)})
    event = next(item for item in library.events if item.id == "ev.village").model_copy(
        update={"options": (option,)}
    )
    events = tuple(event if item.id == "ev.village" else item for item in library.events)
    return library.model_copy(update={"events": events})


def _enter_event(library: ScriptLibrary, node_id: str = "unknown_village") -> RunState:
    """进入一个问号房（第一步就揭晓出带效果的 ``ev.village``）。"""
    return enter_node(
        run=run_state(), library=library, node_id=node_id, value_table=value_table()
    )


def _settle_event(entered: RunState, library: ScriptLibrary):
    return settle_node(
        run=entered,
        library=library,
        value_table=value_table(),
        order=SettleOrder(option=0),
    )


def test_open_reach_writes_every_node_of_the_next_column_into_the_save() -> None:
    """仙人指路：``open_reach{scope="all"}`` ⇒ 下一列**全部**节点写进 ``reach``（存档事实）。"""
    library = _event_library({"kind": "open_reach", "scope": "all"})

    result = _settle_event(_enter_event(library), library)

    run = result.run
    assert run is not None and run.reach is not None
    assert run.reach.col == 1, "unknown_village 在 col 0 ⇒ 覆盖指向 col 1"
    assert run.reach.source == progress_key(LAYER_ID, "unknown_village")
    assert _ids(
        available_next(
            probe_layer(), node_status=run.node_status, reach=run.reach
        )
    ) == ["event", "draw", "shop"]


def test_open_reach_random_one_writes_exactly_one_node_into_the_save() -> None:
    """大雾迷途：``random_one`` ⇒ 结算时抽定**一个**、写进存档；候选只有它。"""
    library = _event_library({"kind": "open_reach", "scope": "random_one"})

    run = _settle_event(_enter_event(library), library).run

    assert run is not None and run.reach is not None
    assert len(run.reach.nodes) == 1, "只开一个"
    (only,) = run.reach.nodes
    assert only in {"draw", "event", "shop"}, "抽中的必须是下一列的节点"
    assert _ids(
        available_next(probe_layer(), node_status=run.node_status, reach=run.reach)
    ) == [only]


def test_a_later_open_reach_replaces_the_earlier_one() -> None:
    """后写取代前写（Q35）：同一选项里先全开、再随机一个 ⇒ 存档里只剩后写的那条。"""
    library = _event_library(
        {"kind": "open_reach", "scope": "all"},
        {"kind": "open_reach", "scope": "random_one"},
    )

    run = _settle_event(_enter_event(library), library).run

    assert run is not None and run.reach is not None
    assert len(run.reach.nodes) == 1


def test_close_node_aimed_at_the_same_or_a_smaller_column_is_red() -> None:
    """``close_node`` 只许指向**同一大节内、列号更大**的节点（Q39）：同列当场判红。

    ``entry`` 与事件节点 ``unknown_village`` 同在 col 0（都不「更靠后」）⇒ 拒。
    """
    library = _event_library({"kind": "close_node", "node": "entry"})
    entered = _enter_event(library)

    with pytest.raises(ScriptError) as error:
        _settle_event(entered, library)

    assert error.value.rule_id == "script.settle.close_node_not_forward"
    assert progress_key(LAYER_ID, "entry") in error.value.loc


def test_close_node_shuts_a_far_node_and_the_board_moves_on_from_the_event_node() -> None:
    """``close_node`` 写进 ``node_status``，而当前节点仍是**事件节点**（不是被关掉的远处节点）。"""
    library = _event_library({"kind": "close_node", "node": "exit"})

    run = _settle_event(_enter_event(library), library).run

    assert run is not None
    assert run.node_status[progress_key(LAYER_ID, "exit")] is NodeStatus.CLOSED
    assert _ids(
        available_next(probe_layer(), node_status=run.node_status, reach=run.reach)
    ) == ["late"], "从 unknown_village 出发的边指向 late（col 2），不是被关掉的 exit"


def test_a_settlement_that_leaves_no_way_forward_ends_the_run_with_no_path() -> None:
    """可到达集为空 ⇒ ``RunEnded(reason="no_path")``（「前路断绝」），不再是 ``DeadEndError``。"""
    library = _event_library({"kind": "close_node", "node": "late"})

    result = _settle_event(_enter_event(library), library)

    assert result.run is None
    assert result.outcome == "failed"
    assert isinstance(result.events[-1], RunEnded)
    assert result.events[-1].reason == "no_path"


def test_a_defeat_that_leaves_no_way_forward_ends_the_run_with_no_path() -> None:
    """战败关掉节点之后也可能没有路了：同一条 ``no_path``（与票 02 的终局并列）。"""
    library = script_library()
    entered = enter_node(
        run=run_state(node_status=completed(LAYER_ID, "entry")),
        library=library,
        node_id="draw",
        value_table=value_table(),
    )
    blocked = dict(entered.node_status)
    blocked[progress_key(LAYER_ID, "late")] = NodeStatus.CLOSED
    blocked[progress_key(LAYER_ID, "exit")] = NodeStatus.CLOSED
    inside = entered.model_copy(update={"node_status": blocked})

    result = settle_node(
        run=inside, library=library, value_table=value_table(), order=SettleOrder(won=False)
    )

    assert result.run is None
    assert isinstance(result.events[-1], RunEnded)
    assert result.events[-1].reason == "no_path"
    assert [event.kind for event in result.events] == ["node_closed", "morale", "run_ended"]


# ---------------------------------------------------------------------------
# 死路：明确错误 + 可读原因（不是空集）
# ---------------------------------------------------------------------------


def test_a_node_without_outgoing_edges_that_is_not_an_exit_is_a_dead_end() -> None:
    """``mid_b`` 没有出边、也不是出口 ⇒ 报错；静默返回 ``[]`` 会让整轮卡死。"""
    statuses = _statuses(("entry_a", NodeStatus.COMPLETED), ("mid_b", NodeStatus.COMPLETED))

    with pytest.raises(DeadEndError) as error:
        available_next(_layer(), node_status=statuses)

    assert error.value.rule_id == "script.board.dead_end.no_outgoing_edges"
    assert "mid_b" in error.value.reason
    assert "出口" in error.value.reason


def test_edges_all_blocked_by_flags_are_a_dead_end_with_a_readable_reason() -> None:
    statuses = _statuses(("entry_a", NodeStatus.COMPLETED), ("mid_a", NodeStatus.COMPLETED))

    with pytest.raises(DeadEndError) as error:
        available_next(_layer(), flags=("flag.dark",), node_status=statuses)

    assert error.value.rule_id == "script.board.dead_end.flags_blocked"
    assert "flag.a" in error.value.reason
    assert "flag.dark" in error.value.reason


def test_a_layer_without_entries_is_a_dead_end() -> None:
    layer = Layer(
        id=LAYER_ID,
        name="无入口大节",
        grid=Grid(rows=1, cols=2),
        nodes=(_node("only", 0, 1),),
    )

    with pytest.raises(DeadEndError) as error:
        available_next(layer, node_status={})

    assert error.value.rule_id == "script.board.dead_end.no_entry"
    assert LAYER_ID in error.value.reason


def test_a_closed_exit_is_a_dead_end_not_an_empty_tuple() -> None:
    """出口节点的遭遇战输了 ⇒ 节点关闭、出边为空、大节又没打通：明确报错。"""
    statuses = _statuses(("mid_d", NodeStatus.COMPLETED), ("exit_a", NodeStatus.CLOSED))

    with pytest.raises(DeadEndError) as error:
        available_next(_layer(), node_status=statuses)

    assert error.value.rule_id == "script.board.dead_end.closed_exit"
    assert "exit_a" in error.value.reason


# ---------------------------------------------------------------------------
# 大节推进：出口结算完 ⇒ 本大节结束（多出口 = 先到先得）
# ---------------------------------------------------------------------------


def test_a_layer_is_cleared_only_by_a_completed_exit() -> None:
    layer = _layer()

    assert not layer_cleared(layer, node_status={})
    assert not layer_cleared(layer, node_status=_statuses(("mid_d", NodeStatus.COMPLETED)))
    assert not layer_cleared(layer, node_status=_statuses(("exit_a", NodeStatus.CLOSED)))
    assert layer_cleared(layer, node_status=_statuses(("exit_a", NodeStatus.COMPLETED)))
    assert layer_cleared(layer, node_status=_statuses(("exit_b", NodeStatus.COMPLETED)))


def test_a_settled_exit_clears_the_layer_instead_of_returning_no_candidates() -> None:
    """已完成的出口 ⇒ ``LayerCleared`` 信号（正常终局，与死路分开）。"""
    statuses = _statuses(("mid_d", NodeStatus.COMPLETED), ("exit_a", NodeStatus.COMPLETED))

    with pytest.raises(LayerCleared) as error:
        available_next(_layer(), node_status=statuses)

    assert error.value.rule_id == "script.board.layer_cleared"
    assert layer_cleared(_layer(), node_status=statuses)


def _script() -> Script:
    """两节：第一节是 :func:`_layer`，第二节是一进一出的最小图。"""
    second = Layer(
        id="l2",
        name="大节二",
        grid=Grid(rows=1, cols=2),
        nodes=(_node("n1", 0, 0), _node("n2", 0, 1)),
        edges=(_edge("n1", "n2"),),
    )
    return Script(
        id="huangjin",
        name="讨伐黄巾军",
        version=1,
        roster=("nengren",),
        layers=(_layer(), second),
    )


def test_the_current_layer_advances_only_after_an_exit_is_cleared() -> None:
    script = _script()
    cleared = _statuses(("exit_a", NodeStatus.COMPLETED))

    assert next_layer_index(script, layer_index=0, node_status={}) == 0
    assert next_layer_index(script, layer_index=0, node_status=cleared) == 1
    assert next_layer_index(script, layer_index=1, node_status={}) == 1


def test_the_run_is_complete_after_the_last_layer_is_cleared() -> None:
    """最后一节打通 ⇒ ``None``（通关；票 04 §6：结束即删档）。"""
    script = _script()

    statuses = {progress_key("l2", "n2"): NodeStatus.COMPLETED}

    assert next_layer_index(script, layer_index=1, node_status=statuses) is None


def test_a_script_without_layers_is_a_readable_error() -> None:
    script = Script(id="empty", name="空剧本", version=1)

    with pytest.raises(ScriptError) as error:
        next_layer_index(script, layer_index=0, node_status={})

    assert error.value.rule_id == "script.board.no_layers"


def test_an_out_of_range_layer_index_is_a_readable_error() -> None:
    with pytest.raises(ScriptError) as error:
        next_layer_index(_script(), layer_index=9, node_status={})

    assert error.value.rule_id == "script.board.layer_index_out_of_range"


# ---------------------------------------------------------------------------
# pending = 唯一的「当前」
# ---------------------------------------------------------------------------


def test_pending_names_the_current_node() -> None:
    layer = _layer()
    statuses = _statuses(("entry_a", NodeStatus.COMPLETED))
    pending = Pending(node_id=progress_key(LAYER_ID, "mid_a"), spec=_pending_spec())

    assert current_node(layer, node_status=statuses, pending=pending).id == "mid_a"


def test_asking_for_the_next_node_while_inside_one_is_a_readable_error() -> None:
    pending = Pending(node_id=progress_key(LAYER_ID, "mid_a"), spec=_pending_spec())

    with pytest.raises(ScriptError) as error:
        available_next(_layer(), node_status={}, pending=pending)

    assert error.value.rule_id == "script.board.node_in_progress"


def test_a_pending_node_from_another_layer_is_a_readable_error() -> None:
    pending = Pending(node_id=progress_key("l2", "n1"), spec=_pending_spec())

    with pytest.raises(ScriptError) as error:
        current_node(_layer(), node_status={}, pending=pending)

    assert error.value.rule_id == "script.board.pending_outside_layer"


def _pending_spec() -> PendingSpec:
    """问号房在 S_enter 态的 spec（形状由 ``tests/test_script_state.py`` 钉住）。"""
    return UnknownSpec(
        kind="unknown",
        revealed=RevealedSpec(room="room.shop", spec=ShopSpec(kind="shop", stock=ShopStock())),
    )


def test_an_unsettled_exit_has_no_next_node_yet() -> None:
    """出口还没结算 ⇒ "下一步"问早了（既不是死路，也不是已打通）。"""
    with pytest.raises(ScriptError) as error:
        next_candidates(_layer(), "exit_a", node_status={})

    assert error.value.rule_id == "script.board.node_in_progress"
    assert not isinstance(error.value, DeadEndError)


def test_raw_json_status_strings_are_accepted() -> None:
    """``node_status`` 的值可以是 JSON 里的字符串（票 04 §7 的示例），不必先转枚举。"""
    assert _ids(available_next(_layer(), node_status={"l1/entry_a": "completed"})) == [
        "mid_a",
        "mid_b",
    ]


def test_an_unknown_node_status_is_a_readable_error() -> None:
    with pytest.raises(ScriptError) as error:
        current_node(_layer(), node_status={progress_key(LAYER_ID, "entry_a"): "banished"})

    assert error.value.rule_id == "script.board.unknown_node_status"

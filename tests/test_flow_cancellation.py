"""流水线步骤的**取消态**：``Cancelled`` 与 ``Pass`` 同档（zhugejin-sp-mou 票 06 A）。

引擎对"应答者已阵亡、且不在死亡时技能窗口"的那一问返回 :data:`sgs.engine.Cancelled`
（``Engine._refuse_ask``，``game.py``）：它不是 ``Pass``、不是空选、也不是 ``SUSPEND``，
而是"这一问根本没有发生"。``src/sgs/skills/flow.py`` 的五个询问点此前只判
``host.suspended(...)`` 与 ``isinstance(answer, Pass)``，于是把哨兵当**正常答案**读字段
—— ``len(picked)`` / ``answer.choice`` / ``option_seat(answer)`` / ``tuple(answer)``
各抛一次 ``TypeError`` / ``AttributeError``，把一局从中间打断（32 种子全启发式扫在
seed 173 撞到：死者的钩子在死亡清区里被派发，确认步的应答者已经死了）。

本文件钉住修法：五个询问点收到哨兵一律返回 ``("cancel", <该步的空答案>)``。
``"cancel"`` 是 ``run_flow`` 里**既有**的第三态（"整条流水线取消、零副作用、技能可再
发动"），与 ``Pass`` 同一条出口 —— 这里**不新增**态，``"stay"`` 仍只表示挂起等应答。

夹具的宿主面刻意只实现流水线读到的那几格：``suspended`` 恒 ``False``（每一次发问都直接
给出哨兵，不走挂起）、``cancelled`` 与 :meth:`Engine.cancelled` 同一判据（哨兵身份）。
代价 / 搬牌 / delta 三条通道记在册上 —— 它们是 ``effect`` 才会碰的面，取消路径一次都不许
调用（A.4 的"零副作用"由此可静态断言）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import load_content_pack
from sgs.engine import Cancelled
from sgs.skills.flow import (
    PickCards,
    PickOption,
    PickProvide,
    PickSeats,
    SkillFlow,
    _flow_step_cards,
    _flow_step_option,
    _flow_step_provide,
    _flow_step_seats,
    run_flow,
)
from sgs.state import Zone
from sgs.timing import Timing

from support import SeatSpec, build_state, cards_of_type, deck_excluding

PACK = load_content_pack(deck_profile="standard_108")

ASK_OWNER = ("probe_flow", 0)
"""询问位置（``(flow 名, 步骤序号)``）—— 与 ``run_flow`` 传给各步执行器的那一份同形。"""


class _Frame:
    """最小的帧替身：执行器的派生参数只读 ``frame.data``。"""

    def __init__(self, **data: Any) -> None:
        self.data = data


class _CancellingHost:
    """最小宿主：**每一次**发问都直接返回引擎的取消哨兵（应答者已阵亡、窗口外）。

    只实现流水线会读到的格子：两条续跑缓存（夹具不模拟续跑 ⇒ 都没答过）、三条发问面、
    以及"代价 / 搬牌 / delta"三条**只有 effect 才碰**的通道（记在册上，取消一次都不许调）。
    """

    def __init__(self, state: Any) -> None:
        self.state = state
        self.asks: list[str] = []
        self.moves: list[Any] = []
        self.deltas: list[Any] = []

    def suspended(self, value: Any) -> bool:
        return False  # 本夹具的每一次发问都直接给哨兵，没有挂起态

    def cancelled(self, value: Any) -> bool:
        return value is Cancelled  # 与 Engine.cancelled 逐字同源：按身份比较

    def accepted_selection(self, frame: Any, *, owner: Any, key: str) -> None:
        del frame, owner, key
        return None

    def accepted_option(self, frame: Any, *, skill_id: str, actor: int) -> None:
        del frame, skill_id, actor
        return None

    def ask_selection(self, *args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        self.asks.append("selection")
        return Cancelled

    def ask_option(self, *args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        self.asks.append("option")
        return Cancelled

    def ask_seats(self, *args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        self.asks.append("seats")
        return Cancelled

    def move_in_frame(self, *args: Any, **kwargs: Any) -> None:
        self.moves.append((args, kwargs))

    def emit_frame_delta(self, *args: Any, **kwargs: Any) -> None:
        self.deltas.append((args, kwargs))


def _state(*, hand: tuple[int, ...] = ()) -> Any:
    """一座有牌、一座空的最简局面（牌堆去掉已发出去的牌）。"""
    return build_state(
        pack=PACK,
        seats=[SeatSpec(hand=hand), SeatSpec()],
        deck=deck_excluding(PACK, *hand),
        turn_seat=0,
    )


def _run(runner: Any, host: _CancellingHost, step: Any) -> tuple[str, object]:
    """按 ``run_flow`` 的调用形状跑**一步**（答案表为空、时机 = 主动技的出牌阶段）。"""
    return runner(host, _Frame(), step, 0, {}, Timing.PHASE_PLAY_IDLE, ASK_OWNER)


def test_a_flow_selection_step_turns_cancellation_into_cancel() -> None:
    """``PickCards``（``ask_selection``）：哨兵不许进 ``len(picked)``。"""
    host = _CancellingHost(_state(hand=(cards_of_type(PACK, "slash")[0],)))
    step = PickCards(zones=(Zone.HAND,), lo=1, hi=1, optional=False, key="card")

    assert _run(_flow_step_cards, host, step) == ("cancel", ())
    assert host.asks == ["selection"]


def test_a_flow_provide_step_turns_cancellation_into_cancel() -> None:
    """``PickProvide``（``ask_selection``）：提供面铺得出来，答的却是取消。"""
    host = _CancellingHost(_state(hand=(cards_of_type(PACK, "slash")[0],)))
    step = PickProvide(type_id="slash", zones=(Zone.HAND,), lo=1, hi=1, key="card")

    assert _run(_flow_step_provide, host, step) == ("cancel", ())
    assert host.asks == ["selection"]


def test_a_flow_seat_step_turns_cancellation_into_cancel() -> None:
    """``PickSeats`` 逐座档（``ask_option``）：哨兵不许进 ``option_seat(answer)``。"""
    host = _CancellingHost(_state())
    step = PickSeats(lo=1, hi=1, pool=lambda *args: (1,), key="seat")

    assert _run(_flow_step_seats, host, step) == ("cancel", ())
    assert host.asks == ["option"]


def test_a_flow_seat_set_step_turns_cancellation_into_cancel() -> None:
    """``PickSeats`` 一次问齐档（``hi > 1`` ⇒ ``_flow_step_seats_once`` 的 ``ask_seats``）。"""
    host = _CancellingHost(_state())
    step = PickSeats(lo=1, hi=2, pool=lambda *args: (1, 2), key="seat")

    assert _run(_flow_step_seats, host, step) == ("cancel", ())
    assert host.asks == ["seats"]


def test_a_flow_option_step_turns_cancellation_into_cancel() -> None:
    """``PickOption``（``ask_option``）：哨兵不许进 ``answer.choice``。"""
    host = _CancellingHost(_state())
    step = PickOption(options=("a", "b"), optional=False, key="name")

    assert _run(_flow_step_option, host, step) == ("cancel", "")
    assert host.asks == ["option"]


def test_cancellation_leaves_no_side_effects() -> None:
    """取消 = 整条流水线取消：``run_flow`` 返回 ``None``、``effect`` 不跑、桌面原样。

    与 ``Pass`` 的既有出口同形（``run_flow`` 的 ``"cancel"`` 分支）：提交点不落、代价不付、
    不搬牌、不发 delta —— 技能因此仍可再发动。
    """
    slash = cards_of_type(PACK, "slash")[0]
    state = _state(hand=(slash,))
    host = _CancellingHost(state)
    ran: list[object] = []

    def effect(host: Any, frame: Any, answers: Any) -> None:
        del host, frame
        ran.append(answers["card"])
        return None

    flow = SkillFlow(
        name="probe_flow",
        steps=(
            PickCards(zones=(Zone.HAND,), lo=1, hi=1, optional=False, key="card"),
            PickOption(options=("a",), optional=False, key="name"),
        ),
        effect=effect,
    )
    before = state.model_dump()

    assert run_flow(host, _Frame(source=0), flow, owner=0) is None
    assert host.asks == ["selection"], "取消在第一步就收口：第二步一个询问都不发"
    assert ran == [], "取消 = 零副作用：effect 一次都不跑"
    assert state.model_dump() == before, "手牌 / 牌堆 / 弃牌堆原样（没花代价、没搬牌）"
    assert host.moves == [] and host.deltas == [], "取消路径不搬牌、不发 delta"

"""免疫伤害事实的接入层下发（immune-fx 票 02）。

口径（票 02「做法」与「UI 契约」逐条）：

- 会话载荷多一个 ``prevented_events`` 键，形状 ``{seq, source, target}``；
- 与 ``damage_events`` / ``life_loss_events`` **同一套游标语义**：``after`` 等于某条的 ``seq``
  ⇒ 再取为空；超出本批上界的留到下一次轮询，一条不丢；
- 静态录像（没有 ``Engine.damage_prevented_events``）⇒ **空列表、不抛错**；
- 不按视角过滤：被免疫是公开事实；越界座位按坏数据丢弃。

取数路径（``CODING_STANDARDS.md`` §6）：主用例走**真会话 + 真引擎缓冲**（把一条被免疫的
``DAMAGE`` 帧喂进真会话的引擎，再走 ``GameRegistry.view`` 的真实载荷装配），其余走真引擎 /
静态录像喂进同一个投影函数。
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
for _entry in (REPO_ROOT / "tools", REPO_ROOT / "src"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

from sgs.data import load_content_pack  # noqa: E402
from sgs.engine import Engine  # noqa: E402
from sgs.engine.game import DamagePreventedEvent  # noqa: E402
from sgs.resolution import Tag, add_tag  # noqa: E402
from sgs.state import EndPhase, FrameKind, Pass  # noqa: E402
from sgs.timing import Timing  # noqa: E402
from sgs_web.projection import PAYLOAD_KEYS, damage_prevented_events_after  # noqa: E402
from sgs_web.serve import GameRegistry  # noqa: E402

from support import (  # noqa: E402
    PassPlayer,
    SeatSpec,
    build_state,
    deck_excluding,
    ran_timing,
    run_queries,
)

PACK = load_content_pack(deck_profile="standard_108")


def _answer(query):
    """最小合法应答：能结束阶段就结束阶段，否则放弃（与 ``support.PassPlayer`` 同规则）。"""
    if query.kind == "PLAY_PHASE":
        for action in query.legal_actions:
            if isinstance(action, EndPhase):
                return action
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    return query.legal_actions[0]


def _frame(*, amount: int = 1, source: int | None = 0) -> dict:
    """与引擎在【杀】命中时压的 ``DAMAGE`` 子帧逐字同形。"""
    return {
        "source": source,
        "targets": (1,),
        "card": None,
        "use_timing": Timing.PHASE_PLAY_IDLE,
        "target": 1,
        "channel": None,
        "nature": None,
        "chain": False,
        "amount": amount,
    }


def _engine_with_prevented_damage(*, source: int | None = 0) -> Engine:
    """真引擎 + 一条被防止的 ``DAMAGE`` 帧（压帧与引擎在【杀】命中时同形）。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4, hp_max=4), SeatSpec(hp=4, hp_max=4)],
        deck=deck_excluding(PACK),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE, _frame(source=source), timing=Timing.DAMAGE_DEAL
    )
    add_tag(engine.stack.top, Tag.PREVENTED)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda e: ran_timing(e, Timing.DAMAGE_END),
    )
    return engine


# ---------------------------------------------------------------------------
# 真实载荷：真会话 + 真引擎缓冲 ⇒ 这个键真的有内容
# ---------------------------------------------------------------------------


def _session_with_prevented_damage(*, limit: int = 200):
    """让真会话的引擎跑完一条被防止的伤害，再返回会话（载荷由 ``GameRegistry.view`` 装）。

    开局的 L0 先跑起来（引擎要先 ``_start``），再往它自己的栈里压一条与产品同形的
    ``DAMAGE`` 帧；之后照常推进到这条伤害结算完。
    """
    registry = GameRegistry(runs_dir="/tmp/unused")
    session = registry.create(
        {"player_count": 2, "ai": "random", "seed": 10, "timeout_seconds": None}
    )
    for _ in range(limit):
        if session.pending is not None or session.finished:
            break
        session.drive()

    session.engine.push_frame(
        FrameKind.DAMAGE, _frame(), timing=Timing.DAMAGE_DEAL
    )
    add_tag(session.engine.stack.top, Tag.PREVENTED)

    for _ in range(limit):
        if session.engine.damage_prevented_events:
            return registry, session
        if session.pending is None:
            session.drive()
            if session.finished:
                break
            continue
        session.submit_answer(_answer(session.pending))
        if session.finished:
            break
    raise AssertionError("会话里没跑出免疫伤害事实——构造前提变了")


def test_a_real_session_payload_carries_the_prevented_fact():
    registry, session = _session_with_prevented_damage()

    body = registry.view(session, after=-1, logs_after=0)

    assert "prevented_events" in body, "会话载荷必须有这个键（前端按它排队演出）"
    events = body["prevented_events"]
    assert len(events) == 1, f"这一次免疫恰好下发一条，实际：{events}"
    event = events[0]
    assert set(event) == {"seq", "source", "target"}, (
        f"形状必须稳定在三格（前端只按它定位座位）：{event}"
    )
    engine_event = session.engine.damage_prevented_events[0]
    assert event["seq"] == engine_event.seq, "锚点 = 引擎记下的那条记录的序号"
    assert (event["source"], event["target"]) == (
        engine_event.source,
        engine_event.target,
    ), "来源 / 目标原样下发"


def test_the_payload_key_is_registered_as_a_view_channel():
    """载荷键必须在 ``PAYLOAD_KEYS`` 里声明刷新通道（``test_web.py`` 的门禁口径）。"""
    spec = PAYLOAD_KEYS[("view", "prevented_events")]
    assert spec.channels == ("own",)


# ---------------------------------------------------------------------------
# 游标 / 上界 / 坏数据
# ---------------------------------------------------------------------------


def test_the_shape_comes_from_the_engine_buffer():
    engine = _engine_with_prevented_damage(source=0)

    events = damage_prevented_events_after(
        engine.records, after=-1, state=engine.state, events=engine.damage_prevented_events
    )

    assert len(events) == 1
    assert set(events[0]) == {"seq", "source", "target"}
    assert (events[0]["source"], events[0]["target"]) == (0, 1)


def test_the_cursor_never_repeats_an_event():
    engine = _engine_with_prevented_damage()
    first = damage_prevented_events_after(
        engine.records, after=-1, state=engine.state, events=engine.damage_prevented_events
    )

    again = damage_prevented_events_after(
        engine.records,
        after=first[0]["seq"],
        state=engine.state,
        events=engine.damage_prevented_events,
    )

    assert again == [], "用它的 seq 当游标再取就是空（轮询不重复下发）"


def test_an_event_beyond_this_batch_waits_for_the_next_poll():
    """锚点记录还没进本批 ⇒ 这一次不下发；下一次轮询（after 仍更小）照发，一条不丢。"""
    engine = _engine_with_prevented_damage()
    seq = engine.damage_prevented_events[0].seq
    early = tuple(
        record for record in engine.records if getattr(record, "seq", -1) < seq
    )

    held = damage_prevented_events_after(
        early, after=-1, state=engine.state, events=engine.damage_prevented_events
    )
    assert held == [], "锚点还没到，先攒着（超上界的留到下一次轮询）"

    delivered = damage_prevented_events_after(
        engine.records, after=-1, state=engine.state, events=engine.damage_prevented_events
    )
    assert len(delivered) == 1, "下一批里它照常下发"
    assert delivered[0]["seq"] == seq, "下发的还是同一条（没有第二条凭空出现）"


def test_out_of_range_seats_are_dropped_instead_of_delivered():
    engine = _engine_with_prevented_damage()
    bad = (
        DamagePreventedEvent(seq=engine.damage_prevented_events[0].seq, source=None, target=99),
        DamagePreventedEvent(seq=engine.damage_prevented_events[0].seq, source=99, target=0),
    )

    events = damage_prevented_events_after(
        engine.records, after=-1, state=engine.state, events=bad
    )

    assert events == [], "越界座位是坏数据：宁可不下发，也不让前端去量一张不存在的武将牌"


def test_a_static_replay_reads_no_events_and_does_not_raise():
    engine = _engine_with_prevented_damage()

    events = damage_prevented_events_after(engine.records, after=-1, state=engine.state)

    assert events == [], "只喂静态 jsonl 录像的读取方没有这一路事实（缺省空、不报错）"


def test_a_source_less_fact_keeps_none():
    engine = _engine_with_prevented_damage(source=None)

    events = damage_prevented_events_after(
        engine.records, after=-1, state=engine.state, events=engine.damage_prevented_events
    )

    assert len(events) == 1
    assert events[0]["source"] is None, "无来源伤害原样留 None（前端不猜来源）"

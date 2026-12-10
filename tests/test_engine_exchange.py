"""票 04：``Engine.exchange_hands`` —— 交换手牌 = **一次原子交换**（bingshi-shi-lusu 票 04）。

落点 = 引擎原语 + 记录流 + ``MOVE_AFTER`` 载荷（全部走外部缝）：

- 双方手牌**同时离开、同时到达**：四步登记成**一次操作**，``MOVE_AFTER`` 只派发一次；
  钩子读到的是交换后的终态（两侧同时「失去 / 获得」），没有"一侧先空"的中间态；
- 记录流只留一条 ``hand_swap``（谁和谁换了、各几张，**没有牌 id / 牌面**），
  交换的四步**不落** ``card_move``（票面 §1.2「交换不产生任何亮出事件」）；
- 挂起重入不重搬、不重落摘要（帧私有进度 + 操作游标）；
- ``a == b`` / 越界 / 死者 / 操作外的 ``silent=True`` 都是编程错误（``ValueError``）。

判据不 mock 引擎：钩子是**test-only** 的 ``MOVE_AFTER`` 锁定技（整体替换 ``CATALOG``，
样板 = ``tests/test_hero_move_after.py`` 的 ``_capture_payloads``），驱动用的是真引擎。
"""

from __future__ import annotations

import json
from types import MappingProxyType

import pytest

from sgs.data import load_content_pack
from sgs.effects import CarrierKind
from sgs.engine import Engine, dump_journal, read_journal, record_json
from sgs.engine.journal import HandSwapRecord
from sgs.skills import Hook, SkillDef, move_event
from sgs.skills import catalog as catalog_module
from sgs.skills.move_after import (
    gained_cards,
    gains_card,
    hand_count_after,
    loses_card,
    lost_cards,
)
from sgs.state import FrameKind, MoveReason, Pass, Phase, Zone, ZoneRef
from sgs.timing import Timing

from support import SeatSpec, build_state, cards_of_type, deck_excluding

PACK = load_content_pack(deck_profile="standard_108")

CAPTURE = "hero.fake.exchange_capture"
"""**test-only** 的锁定 ``MOVE_AFTER`` 钩子：把每次派发的载荷记进列表。"""

ASK = "hero.fake.exchange_ask"
"""**test-only** 的锁定 ``MOVE_AFTER`` 钩子：发一次座位多选（用来造"钩子提问"的挂起）。"""


def _cards(type_id: str) -> list[int]:
    return cards_of_type(PACK, type_id)


def _card(type_id: str) -> int:
    return _cards(type_id)[0]


def _inject(skill_id: str, hook: Hook) -> object:
    """注入一条 **test-only** 的 ``MOVE_AFTER`` 技能，返回 restore（样板见 ``test_hero_move_after``）。

    整体替换 ``CATALOG``（实例解析的内容键缓存按表身份作废），恢复时再换回去。产品代码
    不为测试加分支。
    """
    definition = SkillDef(
        skill_id=skill_id,
        locked=True,
        carrier=CarrierKind.HERO,
        hooks=(hook,),
    )
    saved = catalog_module.CATALOG
    catalog_module.CATALOG = MappingProxyType({**saved, skill_id: definition})

    def restore() -> None:
        catalog_module.CATALOG = saved

    return restore


def _capture_payloads() -> tuple[list, object]:
    """grant 一条只记录载荷的锁定钩子：返回 ``(captured, restore)``。"""
    captured: list = []

    def handler(host, frame):  # noqa: ANN001 - 钩子协议
        event = move_event(frame)
        if event is not None:
            captured.append(event)
        return None

    return captured, _inject(CAPTURE, Hook(Timing.MOVE_AFTER, handler=handler))


def _ask_once() -> object:
    """grant 一条**会提问**的锁定钩子：返回 restore。

    进入时发一次可放弃的座位多选（⇒ 引擎挂起、``"stay"`` 一路上抛）；续跑时同一问命中
    帧内答案缓存，不再发问。
    """

    def handler(host, frame):  # noqa: ANN001 - 钩子协议
        answer = host.ask_seats(
            frame,
            0,
            Timing.MOVE_AFTER,
            skill_id="exchange:ask",
            pool=(1,),
            lo=1,
            hi=1,
            optional=True,
        )
        if host.suspended(answer):
            return "stay"
        return None

    return _inject(ASK, Hook(Timing.MOVE_AFTER, handler=handler))


def _engine(hands: tuple[tuple[int, ...], ...], *, seed: int = 7):
    """``hands[i]`` = 座位 i 的手牌；牌堆去掉发出去的牌。"""
    seats = [SeatSpec(hand=tuple(hand)) for hand in hands]
    used = tuple(card for hand in hands for card in hand)
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, *used),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    return Engine.from_state(state, seed=seed), state


def _deltas(engine: Engine, delta_type: str) -> list:
    return [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == delta_type
    ]


def _move_after_records(engine: Engine) -> list:
    return [
        record
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.MOVE_AFTER
    ]


def _hands(state) -> list[list[int]]:  # noqa: ANN001 - GameState
    return [list(player.hand) for player in state.players]


# ---------------------------------------------------------------------------
# §1 一次原子交换：手牌对调 + 一条摘要 + 零 card_move
# ---------------------------------------------------------------------------


def test_two_nonempty_hands_swap_as_one_summary_with_no_card_move_and_no_card_ids():
    """两侧都有牌：手牌对调；一条 ``hand_swap`` 计数正确；交换的 card_move 为 0。

    交换是**两段**：扣置段一次派发（双方同时失去）、获得段一次派发（双方同时获得）。
    """
    a_cards = (_card("ex_nihilo"),)
    b_cards = (_card("duel"), _card("peach"))
    engine, state = _engine(((_card("slash"), _card("dodge")), a_cards, b_cards))

    captured, restore = _capture_payloads()
    state.player(0).granted_skills.append(CAPTURE)
    try:
        control = engine.exchange_hands(None, 1, 2, actor=0)
    finally:
        restore()

    assert control is None, "没有钩子提问 ⇒ 一趟跑完"
    assert _hands(state) == [
        [_card("slash"), _card("dodge")],
        list(b_cards),
        list(a_cards),
    ], "双方手牌真的对调"
    assert state.processing == [], "处理区在交换后清空"

    swaps = _deltas(engine, "hand_swap")
    assert len(swaps) == 1, f"一次交换恰一条摘要：{swaps}"
    swap = swaps[0]
    assert (swap.a, swap.b) == (1, 2)
    assert (swap.a_lost, swap.a_gained, swap.b_lost, swap.b_gained) == (1, 2, 2, 1)

    # 摘要**不含牌 id / 牌面**：类型上就没有放牌的地方（这一条是「不泄露」的机械保证）。
    payload = json.loads(record_json(swap))
    for key in ("cards", "card", "card_id", "name", "suit", "rank", "virtual_sources"):
        assert key not in payload, f"摘要泄露了牌面字段 {key}：{payload}"

    # 交换的四步一条 card_move 都不落（这次对局里本来也没有别的移动）。
    assert _deltas(engine, "card_move") == [], "交换不再产生任何 card_move"

    # 两段各一次派发，每段的载荷是那一段的两步。
    assert len(captured) == 2, f"两段各一次 MOVE_AFTER 派发：{captured}"
    loss, gain = captured
    assert [(step.from_zone, step.to_zone, step.reason) for step in loss.operation.moves] == [
        (ZoneRef(Zone.HAND, 1), ZoneRef(Zone.PROCESSING), MoveReason.LOSE),
        (ZoneRef(Zone.HAND, 2), ZoneRef(Zone.PROCESSING), MoveReason.LOSE),
    ]
    assert [step.card_ids for step in loss.operation.moves] == [a_cards, b_cards]
    assert [(step.from_zone, step.to_zone, step.reason) for step in gain.operation.moves] == [
        (ZoneRef(Zone.PROCESSING), ZoneRef(Zone.HAND, 2), MoveReason.PUT),
        (ZoneRef(Zone.PROCESSING), ZoneRef(Zone.HAND, 1), MoveReason.PUT),
    ]
    assert [step.card_ids for step in gain.operation.moves] == [a_cards, b_cards]


def test_the_loss_dispatch_happens_while_both_hands_are_empty():
    """**失去段**的派发在获得段之前：钩子读到"双方手牌都空"、两人都失去了牌、都没获得。

    这是用户 2026-12-12 的口径（【连营】要能在这个时候发动），也是"双方同时扣置"的
    可观测证据：a 的牌先到处理区不算数——一次派发里 **b 的牌也已经在处理区**。
    """
    a_cards = (_card("ex_nihilo"),)
    b_cards = (_card("duel"), _card("peach"))
    engine, state = _engine(((), a_cards, b_cards))
    seen: list[tuple] = []

    def handler(host, frame):  # noqa: ANN001 - 钩子协议
        event = move_event(frame)
        if event is None:
            return None
        seen.append(
            (
                tuple(len(host.state.player(seat).hand) for seat in (1, 2)),
                lost_cards(event, 1),
                lost_cards(event, 2),
                gained_cards(event, 1),
                gained_cards(event, 2),
            )
        )
        return None

    restore = _inject(CAPTURE, Hook(Timing.MOVE_AFTER, handler=handler))
    state.player(0).granted_skills.append(CAPTURE)
    try:
        engine.exchange_hands(None, 1, 2, actor=0)
    finally:
        restore()

    assert len(seen) == 2, f"两段各一次派发：{seen}"
    hand_counts, lost_a, lost_b, gained_a, gained_b = seen[0]
    a_refs = tuple(state.card(card_id) for card_id in a_cards)
    b_refs = tuple(state.card(card_id) for card_id in b_cards)
    assert hand_counts == (0, 0), "失去段派发时双方手牌都是空的（两张手牌都在处理区）"
    assert lost_a == a_refs and lost_b == b_refs, "两人都失去了自己的全部手牌"
    assert gained_a == () and gained_b == (), "失去段还没有任何获得"

    hand_counts, lost_a, lost_b, gained_a, gained_b = seen[1]
    assert hand_counts == (len(b_cards), len(a_cards)), "获得段派发时手牌已经到手"
    assert lost_a == () and lost_b == (), "获得段的操作里没有失去步骤"
    assert gained_a == b_refs and gained_b == a_refs


def test_a_real_lianying_is_asked_even_though_the_hand_refills_later():
    """回归（用户 2026-12-12 报障）：被交换手牌的界陆逊必须能发动【连营】。

    旧实现把「失去」与「获得」并成**一次**派发、按操作末态判失去 —— 界陆逊换进来的牌已经
    把手牌填上了，`not hand` 恒假，【连营】**永远不触发**。规则面是两段：双方同时扣置入
    处理区（此刻双方手牌都空）⇒ 失去牌的触发在这个局面结算 ⇒ 双方再同时获得。

    判据 = 询问真的发了、发问时**双方手牌都空**、最后牌确实到了对方手里。
    """
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_luxun", hp=3, hp_max=3, hand=(_card("ex_nihilo"),)),
            SeatSpec(hand=(_card("duel"),)),
            SeatSpec(hand=()),
        ],
        deck=deck_excluding(PACK, _card("ex_nihilo"), _card("duel")),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    assert engine.exchange_hands(None, 0, 1, actor=2) == "stay", "连营的「是否发动」让出控制权"

    query = engine.pending
    assert query is not None and str(query.kind) == "SKILL_ACTIVATION"
    assert str(query.skill_id) == "hero.jie_luxun.lianying"
    assert [len(player.hand) for player in state.players] == [0, 0, 0], (
        "发问时双方手牌都是空的（两张手牌都已在处理区）"
    )
    assert state.processing != [], "对照：牌在处理区里"

    engine.submit(next(action for action in query.legal_actions if isinstance(action, Pass)))
    while engine._move_pending:
        engine._flush_pending_move()
    # 帧外调用没有"承载帧重入"，由调用方续跑：获得段在第二次调用里完成。
    assert engine.exchange_hands(None, 0, 1, actor=2) is None

    asked = [
        record.query
        for record in engine.records
        if record.kind == "query"
        and str(getattr(record.query, "skill_id", "")) == "hero.jie_luxun.lianying"
    ]
    assert len(asked) == 1, "一次交换的失去段 ⇒ 连营只问一次"
    assert _hands(state) == [[_card("duel")], [_card("ex_nihilo")], []]
    assert state.processing == []
    assert len(_deltas(engine, "hand_swap")) == 1, "摘要只落一次（两段都走完）"
    # **帧外调用**（承载帧 = None）没有"本帧第几次移动"的序号，`MOVE_AFTER` 时机记录按
    # ``(时机, 这批牌, 0)`` 去重 ⇒ 获得段那一条被当成失去段的重入吞掉（钩子仍各派发一次）。
    # 有承载帧的调用两段各一条，见 `test_a_hook_question_suspends...`；产品调用点（缔盟）
    # 有承载帧。
    assert len(_move_after_records(engine)) == 1


def test_the_swapped_cards_are_concealed_while_they_sit_in_the_processing_zone():
    """票 04 的补正（用户 2026-12-12）：交换窗口里处理区的那几张牌**牌面不公开**。

    交换的四步是 ``silent``（不落 ``card_move``），但牌**真的**在处理区里：舞台的"扣置"
    集合（``Engine.processing_concealed``）按**移动形状**维护，与落不落记录无关。少了
    这一份，任何在窗口里拿到视图的人（参与方被【明哲】/【连营】问、回放走到这一步）都会
    看见处理区正面的四张牌——含对方的手牌。获得段把牌搬进手牌区时自动撤出集合。
    """
    a_card = _card("ex_nihilo")
    b_card = _card("duel")
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_luxun", hp=3, hp_max=3, hand=(a_card,)),
            SeatSpec(hand=(b_card,)),
            SeatSpec(hand=()),
        ],
        deck=deck_excluding(PACK, a_card, b_card),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    assert engine.exchange_hands(None, 0, 1, actor=2) == "stay", "连营的「是否发动」让出控制权"

    assert state.processing != [], "对照：牌在处理区里"
    assert engine.processing_concealed == frozenset({a_card, b_card}), (
        "交换扣置段的两张牌都不公开（对**所有**视角一致）"
    )

    query = engine.pending
    assert query is not None
    engine.submit(next(action for action in query.legal_actions if isinstance(action, Pass)))
    while engine._move_pending:
        engine._flush_pending_move()
    assert engine.exchange_hands(None, 0, 1, actor=2) is None

    assert state.processing == []
    assert engine.processing_concealed == frozenset(), "离开处理区即不在集合里"


def test_the_latched_hand_count_ignores_cards_drawn_by_the_hook_itself():
    """定格取在**派发之前**：钩子里插入的摸牌不会改写"操作末态的手牌数"。

    判据面 = ``MoveEvent.operation.hand_counts`` + :func:`~sgs.skills.move_after.hand_count_after`
    （引擎在 ``_operation_event`` 里填、"失去最后一张手牌"一类的判据读它）。test-only 钩子
    先把手牌摸回来再读定格：两边的读数必须一个变、一个不变。
    """
    observed: list[int] = []

    def handler(host, frame):  # noqa: ANN001 - 钩子协议
        event = move_event(frame)
        if event is None or event.reason is not MoveReason.DISCARD:
            return None  # 只认那条弃置（摸牌自己也是 MOVE_AFTER，别递归）
        host.draw_for_hand(frame, 0, 2)  # 插入结算：刚失去的手牌又被填回来
        observed.append(len(host.state.player(0).hand))
        observed.append(hand_count_after(event, 0))  # type: ignore[arg-type]
        return None

    restore = _inject(
        CAPTURE,
        Hook(Timing.MOVE_AFTER, handler=handler, forced=True),
    )
    a_cards = (_card("ex_nihilo"), _card("duel"))
    try:
        state = build_state(
            pack=PACK,
            seats=[SeatSpec(hand=a_cards), SeatSpec(hand=()), SeatSpec(hand=())],
            deck=deck_excluding(PACK, *a_cards),
            turn_seat=0,
            phase=Phase.PLAY,
        )
        engine = Engine.from_state(state, seed=7)
        engine.grant_skill(0, CAPTURE)
        engine.move_in_frame(
            None,
            state.refs(a_cards),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=0,
            actor=0,
        )
    finally:
        restore()

    assert observed == [2, 0], (
        "活状态已经被钩子摸回 2 张，定格仍是「失去最后一张手牌」那一刻的 0"
    )


def test_one_empty_side_still_swaps_and_counts_zero_on_that_side():
    """一侧空：摘要按空的一侧记 0；手牌照常对调。"""
    a_cards = (_card("ex_nihilo"), _card("duel"))
    engine, state = _engine(((), a_cards, ()))

    control = engine.exchange_hands(None, 1, 2, actor=0)

    assert control is None
    assert _hands(state) == [[], [], list(a_cards)]
    swaps = _deltas(engine, "hand_swap")
    assert len(swaps) == 1
    swap = swaps[0]
    assert (swap.a_lost, swap.a_gained, swap.b_lost, swap.b_gained) == (2, 0, 0, 2)


def test_two_empty_hands_still_record_the_zero_summary_and_dispatch_nothing():
    """两侧都空：摘要 ``0/0/0/0``（「交换了但都没牌」是合法事件），零派发、手牌不变。"""
    engine, state = _engine(((), (), ()))
    captured, restore = _capture_payloads()
    state.player(0).granted_skills.append(CAPTURE)
    try:
        control = engine.exchange_hands(None, 1, 2, actor=0)
    finally:
        restore()

    assert control is None
    assert _hands(state) == [[], [], []]
    swaps = _deltas(engine, "hand_swap")
    assert len(swaps) == 1
    assert (swaps[0].a_lost, swaps[0].a_gained) == (0, 0)
    assert (swaps[0].b_lost, swaps[0].b_gained) == (0, 0)
    assert captured == [], "四步全是空操作 ⇒ 不派发 MOVE_AFTER"
    assert _move_after_records(engine) == []


# ---------------------------------------------------------------------------
# §3 挂起 / 重入
# ---------------------------------------------------------------------------


def test_a_hook_question_suspends_and_the_resume_moves_on_to_the_gain_phase():
    """失去段的派发提问 ⇒ ``"stay"``；续跑**不重搬、不重落摘要**，而是接着走获得段。"""
    a_cards = (_card("ex_nihilo"),)
    b_cards = (_card("duel"),)
    engine, state = _engine(((), a_cards, b_cards))
    frame = engine.push_frame(
        FrameKind.SKILL,
        # 承载帧的形状与真实技能帧一致（``source`` / ``skill_id`` 给起因，钩子在它的
        # 作用域里跑）；本测试自己驱动这个"技能效果"。
        {"source": 0, "skill_id": ASK, "targets": (), "card": None},
        timing=Timing.MOVE_AFTER,
    )
    seen: list = []

    def handler(host, asked_frame):  # noqa: ANN001 - 钩子协议
        event = move_event(asked_frame)
        if event is None:
            return None
        if not any(event is known for known in seen):
            seen.append(event)
        if not loses_card(event, 1):
            return None  # 只在**失去段**问；获得段不再问
        answer = host.ask_seats(
            asked_frame,
            0,
            Timing.MOVE_AFTER,
            skill_id="exchange:ask",
            pool=(1,),
            lo=1,
            hi=1,
            optional=True,
        )
        if host.suspended(answer):
            return "stay"
        return None

    restore = _inject(ASK, Hook(Timing.MOVE_AFTER, handler=handler))
    state.player(0).granted_skills.append(ASK)
    try:
        assert engine.exchange_hands(frame, 1, 2, actor=0) == "stay", (
            "失去段的钩子提问必须一路上抛（调用方原样透传）"
        )
        assert engine.pending is not None, "真的挂起在一问上"
        assert str(engine.pending.kind) == "SELECT_OPTIONS"
        # 失去段已经完成：双方手牌都空、牌在处理区、摘要已落。
        assert [len(player.hand) for player in state.players[1:]] == [0, 0]
        assert state.processing != []
        assert len(_deltas(engine, "hand_swap")) == 1
        assert len(_move_after_records(engine)) == 1

        query = engine.pending
        engine.submit(Pass(answers_seq=query.seq))
        while engine._move_pending:
            engine._flush_pending_move()
        assert engine.pending is None

        # 承载帧原地重入：接着走获得段（不重搬失去段、不重落摘要）。
        assert engine.exchange_hands(frame, 1, 2, actor=0) is None
    finally:
        restore()

    assert _hands(state) == [[], list(b_cards), list(a_cards)], "牌只搬了一遍"
    assert state.processing == []
    assert len(_deltas(engine, "hand_swap")) == 1, "摘要只落一次"
    assert len(_move_after_records(engine)) == 2, "失去段 / 获得段各派发一次"
    assert len(_deltas(engine, "card_move")) == 0, "两段都静默，没有幻影 card_move"
    assert len(seen) == 2, "钩子看到两段各一次派发"


# ---------------------------------------------------------------------------
# §4 记录流：摘要进判别联合、canonical 序列化
# ---------------------------------------------------------------------------


def test_the_summary_is_a_journal_record_that_round_trips_byte_for_byte(tmp_path):
    """``hand_swap`` 在记录流的判别联合里：落盘 / 读回是同一条记录。

    「回放按**动作**重建状态、新 delta 不参与重建」在真实对局里的判据住
    ``tests/test_hero_lin.py::test_dimeng_swap_replays_from_actions_and_the_summary_round_trips``
    （同一份初始局面 + 磁带重跑逐字节相同）。这里只钉记录层本身：类型认得、字节相同。
    """
    a_cards = (_card("ex_nihilo"),)
    b_cards = (_card("duel"), _card("peach"))
    engine, _state = _engine(((), a_cards, b_cards))
    engine.exchange_hands(None, 1, 2, actor=0)
    written = _deltas(engine, "hand_swap")
    assert len(written) == 1

    path = tmp_path / "swap.jsonl"
    path.write_text(dump_journal(engine.records), encoding="utf-8")
    records = read_journal(path)
    swaps = [
        record for record in records if getattr(record, "delta_type", None) == "hand_swap"
    ]
    assert len(swaps) == 1, "新 delta 必须在判别联合里"
    assert isinstance(swaps[0], HandSwapRecord)
    assert record_json(swaps[0]) == record_json(written[0]), "canonical 序列化逐字节相同"
    assert not hasattr(swaps[0], "cards"), "记录类型上就没有牌的位置（不泄露的结构保证）"


# ---------------------------------------------------------------------------
# §5 编程错误
# ---------------------------------------------------------------------------


def test_the_same_seat_twice_is_a_programming_error():
    engine, _state = _engine(((), (_card("ex_nihilo"),), (_card("duel"),)))
    with pytest.raises(ValueError, match="两名不同角色"):
        engine.exchange_hands(None, 1, 1, actor=0)


def test_out_of_range_or_dead_seats_are_programming_errors():
    engine, state = _engine(((), (_card("ex_nihilo"),), (_card("duel"),)))
    with pytest.raises(ValueError, match="越界"):
        engine.exchange_hands(None, 1, 3, actor=0)
    state.player(2).alive = False
    with pytest.raises(ValueError, match="已阵亡"):
        engine.exchange_hands(None, 1, 2, actor=0)


def test_a_silent_move_outside_an_open_operation_is_a_programming_error():
    """``silent=True`` 只许在 ``begin_operation`` 开出的操作里用（没有操作 ⇒ 幽灵移动）。"""
    engine, state = _engine(((_card("ex_nihilo"),), ()))
    card = _card("ex_nihilo")
    with pytest.raises(ValueError, match="silent=True"):
        engine.move_in_frame(
            None,
            state.refs((card,)),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=0,
            silent=True,
        )
    assert state.player(0).hand == [card], "抛错之前一张牌都没搬"

    # 开好操作之后同一个调用就成立：只登记步骤、不落 card_move。
    engine.begin_operation(actor=0, frame=None)
    assert (
        engine.move_in_frame(
            None,
            state.refs((card,)),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=0,
            silent=True,
        )
        is None
    )
    engine.end_operation()
    assert state.player(0).hand == []
    assert _deltas(engine, "card_move") == [], "静默步骤不落 card_move"


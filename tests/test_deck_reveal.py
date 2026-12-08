"""框架票 02：**公开展示牌堆顶**（``show``，不移动、不动牌序）。

首个消费者 = 势陆郁生【润微】（bingshi-jie-lu-yusheng 票 01 / 02）。这里的判据只钉框架面：

- 展示前后 ``state.deck`` / ``discard`` / ``processing`` 逐字节不变（它不是 ``card_move``）；
- 记录流里恰好一条 ``ShowEventRecord``（``seat`` = 展示者、``cards`` = 牌堆顶序、
  ``from_zone`` = ``deck``）；票 02 起两种公开揭示统一成 ``show``（旧 ``deck_reveal``
  只用于读旧录像）；
- 人类下发面**照发牌面**（公开事实），且按既有卡面契约补好牌名；
- 公开面缓冲里带得回这条事实（``PlayerView.public_history`` 的载荷）。
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _bootstrap() -> None:
    for entry in (REPO_ROOT / "tools", REPO_ROOT / "src", REPO_ROOT / "tests"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))


_bootstrap()

from sgs.data import load_content_pack  # noqa: E402
from sgs.engine import (  # noqa: E402
    CardRevealRecord,
    DeckRevealRecord,
    Engine,
    ShowEventRecord,
    read_journal,
    record_json,
    wrap_delta,
)
from sgs.resolution import Frame  # noqa: E402
from sgs.state import (  # noqa: E402
    CardRevealDelta,
    Cause,
    DeckRevealDelta,
    FrameKind,
    Zone,
    ZoneRef,
    project,
)

from sgs_web.projection import visible_record  # noqa: E402
from support import SeatSpec, build_state  # noqa: E402

PACK = load_content_pack(deck_profile="standard_108")


def _engine(deck: tuple[int, ...], *, discard: tuple[int, ...] = ()) -> Engine:
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec()],
        deck=deck,
        discard=discard,
        turn_seat=0,
    )
    return Engine(state, seed=11)


def _cause() -> Cause:
    return Cause(owner=0, skill_id="hero.test.deck_reveal", source="test", trigger="test", order=0)


def _reveal(engine: Engine, count: int) -> tuple[int, ...] | None:
    frame = Frame(kind=FrameKind.SKILL)
    engine.enter_hook_cause(_cause())
    try:
        shown = engine.reveal_deck_cards(frame, seat=0, count=count)
    finally:
        engine.leave_hook_cause()
    return None if shown is None else tuple(card.card_id for card in shown)


def test_reveal_deck_cards_only_reveals_without_moving_or_reordering() -> None:
    """展示 = 只落一条公开事实：牌堆 / 弃牌堆 / 处理区一个字节都不动。"""
    deck = tuple(range(10, 30))
    engine = _engine(deck)
    before = tuple(engine.state.deck)

    shown = _reveal(engine, 3)

    assert shown == before[:3], "展示的是牌堆顶三张（自顶向下）"
    assert tuple(engine.state.deck) == before, "展示不搬牌、不动牌序"
    assert not engine.state.discard
    assert not engine.state.processing

    records = [r for r in engine.records if isinstance(r, ShowEventRecord)]
    assert len(records) == 1, "一次展示只落一条 show"
    assert records[0].seat == 0
    assert records[0].from_zone == ZoneRef(Zone.DECK), "牌堆顶展示的 from_zone = deck"
    assert tuple(card.card_id for card in records[0].cards) == before[:3]
    assert not [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) in ("card_reveal", "deck_reveal")
    ], "旧的 card_reveal / deck_reveal 不再由新代码发出"


def test_the_legacy_reveal_records_still_read_from_an_old_journal(tmp_path: Path) -> None:
    """票 02 之前录的档仍读得回：旧两个记录类留在判别联合里，新代码只是不再写它们。

    判据走**唯一反序列化器** ``read_journal``：一条真记录流的 header + 两条旧类型的
    delta 行（由 ``wrap_delta`` 按记录类构造、``record_json`` 序列化）⇒ 解析回来的仍是
    ``CardRevealRecord`` / ``DeckRevealRecord``。「旧档可播」因此不依赖任何迁移。
    """
    deck = tuple(range(10, 30))
    engine = _engine(deck)
    header = engine.journal().splitlines()[0]

    card = engine.state.card(deck[0])
    legacy = (
        wrap_delta(
            CardRevealDelta(seat=0, card=card), seq=1001, frame_id=0, depth=0
        ),
        wrap_delta(
            DeckRevealDelta(seat=0, cards=(card, engine.state.card(deck[1]))),
            seq=1002,
            frame_id=0,
            depth=0,
        ),
    )
    assert isinstance(legacy[0], CardRevealRecord)
    assert isinstance(legacy[1], DeckRevealRecord)
    path = tmp_path / "legacy-reveal.jsonl"
    path.write_text(
        "\n".join([header, *(record_json(record) for record in legacy)]) + "\n",
        encoding="utf-8",
    )

    records = read_journal(path)
    deltas = [record for record in records if record.kind == "delta"]
    assert [type(record) for record in deltas] == [CardRevealRecord, DeckRevealRecord]
    assert deltas[0].card.card_id == deck[0], "旧手牌展示的牌面照常解析"
    assert [entry.card_id for entry in deltas[1].cards] == [deck[0], deck[1]]


def test_the_deck_reveal_is_a_public_fact_with_faces() -> None:
    """下发面是公开事实：每张牌的牌面 + 牌名；展示者 = 发起展示的座位。"""
    deck = tuple(range(10, 30))
    engine = _engine(deck)
    _reveal(engine, 2)
    record = next(r for r in engine.records if isinstance(r, ShowEventRecord))

    payload = visible_record(record, viewer=0)

    assert payload is not None, "牌堆顶展示是公开事实，不得整条裁掉"
    assert payload["seat"] == 0
    assert payload["from_zone"]["zone"] == "deck"
    assert [card["card_id"] for card in payload["cards"]] == list(deck[:2])
    assert all(card.get("display_name") for card in payload["cards"])

    view = project(engine.state, 0, concealed_processing=engine.processing_concealed)
    facts = [
        event
        for event in view.public_history
        if getattr(event.payload, "delta_type", None) == "show"
    ]
    assert facts, "公开面缓冲里要带得回这条事实"
    assert facts[0].payload.seat == 0
    assert facts[0].payload.from_zone == ZoneRef(Zone.DECK)
    assert tuple(card.card_id for card in facts[0].payload.cards) == deck[:2]

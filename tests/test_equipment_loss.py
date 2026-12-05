"""座位级整局「装备区里失去过的牌数」``Player.lost_equipment_ever``（caochun-jie-wolong 票 00）。

口径（用户 2026-12-05 签「写在唯一搬牌原语 move_card」）：

- 写点 = **唯一搬牌原语** :func:`sgs.effects.primitives.move_card`：``from_zone.zone is
  Zone.EQUIP`` ⇒ ``+= len(cards)``；
- 判据只看**来源区**：去向 / 原因 / 操使者都不看（弃置 / 顶替 / 被获得 / 交给 / 被使用或
  打出 / 盖放 / 置顶 / 跨座位置入另一个装备区都算）；**进入**装备区不算；
- 座位级、整局累计（永不复位、不发 delta、不进投影 / 记录流）；
- 死者侧两条直调 ``move_card`` 的路径（阵亡清区 / 行殇）**也计入**——技能派发缺口是既有
  裁定（票 33 / 行殇 Q2），计数事实不复制它。

取数路径（``CODING_STANDARDS.md`` §6）：能走真实产出路径的都走真引擎（``move_in_frame`` /
真装备使用链），只有"死者侧直调 ``move_card``"这一条按它的真实调用形状直接调原语。
"""

from __future__ import annotations

import json

import pytest

from sgs.data import load_content_pack
from sgs.effects import EffectContext, move_card
from sgs.engine import Engine
from sgs.state import (
    MoveReason,
    QueryKind,
    UseCard,
    Zone,
    ZoneRef,
    project,
)
from sgs.state.protocol import PlayerView

from support import (
    RecordingPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    run_until,
)

PACK = load_content_pack(deck_profile="standard_108")
CROSSBOW = cards_of_type(PACK, "crossbow")[0]
QINGGANG = cards_of_type(PACK, "qinggang_sword")[0]
SLASH = cards_of_type(PACK, "slash")[0]


def _engine(seats, *, hand=(), seed: int = 11) -> tuple[Engine, object]:
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, *hand),
        turn_seat=0,
    )
    return Engine.from_state(state, seed=seed), state


def _lost(engine: Engine, seat: int = 0) -> int:
    return engine.state.player(seat).lost_equipment_ever


# ---------------------------------------------------------------------------
# 基础语义：离开装备区按**张**计，与去向 / 原因无关
# ---------------------------------------------------------------------------


def test_losing_an_equipment_card_counts_one():
    engine, state = _engine([SeatSpec(equip=(CROSSBOW,)), SeatSpec()], hand=(CROSSBOW,))

    engine.move_in_frame(
        None,
        state.refs((CROSSBOW,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
    )

    assert _lost(engine) == 1
    assert _lost(engine, 1) == 0, "座位级：只有失去牌的那个座位 +1"


def test_one_move_of_two_equipment_cards_counts_two():
    first, second = CROSSBOW, QINGGANG
    engine, state = _engine(
        [SeatSpec(equip=(first, second)), SeatSpec()], hand=(first, second)
    )

    engine.move_in_frame(
        None,
        state.refs((first, second)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
    )

    assert _lost(engine) == 2, "一次搬 N 张 ⇒ +N（不是 +1）"


def test_a_move_between_two_equipment_zones_counts_for_the_giver():
    engine, state = _engine([SeatSpec(equip=(CROSSBOW,)), SeatSpec()], hand=(CROSSBOW,))

    engine.move_in_frame(
        None,
        state.refs((CROSSBOW,)),
        to_zone=ZoneRef(Zone.EQUIP, 1),
        reason=MoveReason.PUT,
        owner=1,
    )

    assert _lost(engine, 0) == 1, "跨座位置入另一个装备区同样算离开（用户口径）"
    assert _lost(engine, 1) == 0, "进入装备区的人不计"


def test_putting_equipment_into_the_zone_does_not_count():
    engine, state = _engine([SeatSpec(hand=(CROSSBOW,)), SeatSpec()], hand=(CROSSBOW,))

    engine.move_in_frame(
        None,
        state.refs((CROSSBOW,)),
        to_zone=ZoneRef(Zone.EQUIP, 0),
        reason=MoveReason.PUT,
        owner=0,
    )

    assert _lost(engine) == 0, "**进入**装备区不是失去"


def test_equipment_used_from_the_zone_counts():
    """转化源牌"从装备区被使用"的那条移动（武圣 / 国色一类）也计。"""
    engine, state = _engine([SeatSpec(equip=(CROSSBOW,)), SeatSpec()], hand=(CROSSBOW,))

    engine.move_in_frame(
        None,
        state.refs((CROSSBOW,)),
        to_zone=ZoneRef(Zone.PROCESSING),
        reason=MoveReason.USE,
        owner=0,
    )

    assert _lost(engine) == 1


def test_an_equipment_that_returns_and_leaves_again_counts_again():
    engine, state = _engine([SeatSpec(equip=(CROSSBOW,)), SeatSpec()], hand=(CROSSBOW,))

    engine.move_in_frame(
        None,
        state.refs((CROSSBOW,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
    )
    engine.move_in_frame(
        None,
        state.refs((CROSSBOW,)),
        to_zone=ZoneRef(Zone.EQUIP, 0),
        reason=MoveReason.PUT,
        owner=0,
    )
    engine.move_in_frame(
        None,
        state.refs((CROSSBOW,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
    )

    assert _lost(engine) == 2, "同一张牌失去两次 ⇒ +2（计数的是「失去」这件事，不是牌的去重）"


def test_a_rejected_put_does_not_count():
    """撞槽抛错是编程错误兜底：这次移动**没有发生**，计数器不动。"""
    engine, state = _engine([SeatSpec(hand=(QINGGANG,), equip=(CROSSBOW,)), SeatSpec()],
                            hand=(QINGGANG, CROSSBOW))

    with pytest.raises(ValueError):
        engine.move_in_frame(
            None,
            state.refs((QINGGANG,)),
            to_zone=ZoneRef(Zone.EQUIP, 0),
            reason=MoveReason.PUT,
            owner=0,
        )

    assert _lost(engine) == 0


def test_the_dead_seat_cleanup_path_counts():
    """阵亡清区 / 行殇都**直调** ``move_card``（不派发 MOVE_AFTER）——计数照样发生。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(equip=(CROSSBOW,)), SeatSpec()],
        deck=deck_excluding(PACK, CROSSBOW),
        turn_seat=0,
    )

    move_card(
        state,
        EffectContext(actor=0, frame_id=0, depth=0),
        state.refs((CROSSBOW,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
    )

    assert state.player(0).lost_equipment_ever == 1


# ---------------------------------------------------------------------------
# 真实产出路径：使用装备牌**顶替**同槽旧装备 ⇒ 只有旧装备那一条计入
# ---------------------------------------------------------------------------


class _EquipUser:
    def __init__(self, seat: int, card_ids: tuple[int, ...]) -> None:
        self.seat = seat
        self.pending = list(card_ids)
        self._fallback = RecordingPlayer()

    def respond(self, query):
        if query.kind == "PLAY_PHASE" and self.pending:
            wanted = self.pending[0]
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.card_id == wanted:
                    self.pending.pop(0)
                    return action
        return self._fallback.respond(query)


def _run_equipment_use(*, card_ids, stop, hand=(), equip=(), seats=2, seed=1):
    used = list(hand) + list(equip)
    deck = tuple(card_id for card_id in range(len(PACK.deck.cards)) if card_id not in used)
    specs = [SeatSpec(hand=tuple(hand), equip=tuple(equip))]
    for _ in range(seats - 1):
        specs.append(SeatSpec())
    state = build_state(pack=PACK, seats=specs, deck=deck, turn_seat=0)
    engine = Engine.from_state(state, seed=seed)
    players = [_EquipUser(0, card_ids)] + [_EquipUser(seat, ()) for seat in range(1, seats)]
    run_until(engine, players, stop)
    return engine


def test_replacing_equipment_counts_the_old_card_only():
    engine = _run_equipment_use(
        card_ids=(CROSSBOW, QINGGANG),
        hand=(CROSSBOW, QINGGANG),
        stop=lambda engine: QINGGANG in engine.state.player(0).equip,
    )

    assert _lost(engine) == 1, "旧装备被顶替进弃牌堆 ⇒ +1；新装备是「进入」装备区 ⇒ 不计"


# ---------------------------------------------------------------------------
# 信息通道不变：不进投影 / 记录流
# ---------------------------------------------------------------------------


def test_the_counter_stays_out_of_the_projection_and_the_journal():
    engine, state = _engine([SeatSpec(equip=(CROSSBOW,)), SeatSpec()], hand=(CROSSBOW,))
    engine.move_in_frame(
        None,
        state.refs((CROSSBOW,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
    )

    payload = project(engine.state, 0).model_dump(mode="json")
    assert "lost_equipment_ever" not in payload, "不进 `PlayerView`"
    assert all("lost_equipment_ever" not in row for row in payload["players"]), (
        "也不进 `PlayerPublic`"
    )
    assert "lost_equipment_ever" not in PlayerView.model_fields

    journal = json.dumps(
        [record.model_dump(mode="json") for record in engine.records], ensure_ascii=False
    )
    assert "lost_equipment_ever" not in journal, "也不进记录流（回放按动作重建）"

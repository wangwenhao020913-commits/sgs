"""bug-batch-2026q5 票 00（框架）+ 票 08（陆抗移动版【谦节】）。

票 00 的两条原语：

- ``ModifierPoint.CHAIN_PREVENT``：横置**写入前**否决——状态、``chained_change`` delta、
  ``STATE_CHAINED`` 事件一律不产生；技能 id 由 :meth:`Engine.set_chained` 转成一次公告。
- ``ModifierPoint.PINDIAN_TARGET``：拼点的逐座位资格，派发点 = ``Engine.rank_compare``。

票 08 的载体：牌面（素材盘 `神话再临-雷包/陆抗√/技能.txt`，逐字）

    锁定技，当你横置时，防止之；你不能成为延时锦囊牌和其他角色拼点的目标。

用户 2026-12-05 签 R8：不新建条目（就用 `lukang_mobile`）、横置取消要墨字 + 语音、
后半句照【帷幕】不播报。
"""

from __future__ import annotations

import pytest

from sgs.data import RuleConfig, load_content_pack
from sgs.effects import check_targets
from sgs.engine import Engine
from sgs.resolution import Frame
from sgs.state import FrameKind, Phase

from support import SeatSpec, build_state, cards_of_type

PACK = load_content_pack(deck_profile="standard_108")

QIANJIE = "hero.lukang_mobile.qianjie"


def _state(*, hero: str | None = "lukang_mobile"):
    specs = [
        SeatSpec(hp=4, hp_max=4),
        SeatSpec(hero=hero, hp=4, hp_max=4),
    ]
    return build_state(
        pack=PACK,
        seats=specs,
        deck=tuple(range(40, 108)),
        turn_seat=0,
        phase=Phase.PLAY,
    )


def _chained_deltas(engine):
    return [
        record
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "chained_change"
    ]


def test_qianjie_blocks_the_chained_write_with_no_state_delta_or_event():
    """`set_chained(True)` 被否决：状态不动、delta 不落、事件不发、公告恰好一条。"""
    engine = Engine.from_state(_state(), seed=7)

    assert engine.set_chained(None, 1, True) is False
    assert engine.state.player(1).chained is False
    assert _chained_deltas(engine) == []
    activations = [
        activation
        for activation in engine.skill_activations
        if activation.skill_id == QIANJIE
    ]
    assert len(activations) == 1, "锁定技被防止时要公告一次（墨字 + 语音）"


def test_a_seat_without_qianjie_still_gets_chained():
    """没有谦节的座位照常横置（空链恒 False，既有行为不变）。"""
    engine = Engine.from_state(_state(hero=None), seed=7)

    assert engine.set_chained(None, 1, True) is True
    assert engine.state.player(1).chained is True
    assert [record.seat for record in _chained_deltas(engine)] == [1]
    assert [a for a in engine.skill_activations if a.skill_id == QIANJIE] == []


def test_qianjie_is_not_a_target_of_a_delayed_trick():
    """延时锦囊的目标池剔掉谦节持有者；非延时锦囊不受影响。"""
    state = _state()
    indulgence = state.card(cards_of_type(PACK, "indulgence")[0])
    assert check_targets(state, 0, indulgence) == (), "延时锦囊指不到谦节持有者"
    plain = _state(hero=None)
    assert check_targets(plain, 0, plain.card(indulgence.card_id)) == (1,), (
        "没有谦节时那张延时锦囊仍可以指他"
    )

    ordinary = next(
        state.card(card_id)
        for card_id in range(len(PACK.deck.cards))
        if PACK.deck.cards[card_id].type == "duel"
    )
    assert 1 in check_targets(state, 0, ordinary), "非延时锦囊照常可以指他"


def test_qianjie_cannot_be_a_pindian_target():
    """别人发起的拼点选不到谦节持有者（``rank_compare`` 压帧前逐座位过链）。"""
    engine = Engine.from_state(_state(), seed=7)

    engine.rank_compare(
        Frame(FrameKind.SKILL),
        initiator=0,
        targets=(1,),
        skill_id="test.pindian",
        title="测试拼点",
    )
    assert engine.stack.top.data["targets"] == ()


def test_a_pindian_target_without_qianjie_is_kept():
    """空链恒 True：普通拼点目标原样进帧。"""
    engine = Engine.from_state(_state(hero=None), seed=7)

    engine.rank_compare(
        Frame(FrameKind.SKILL),
        initiator=0,
        targets=(1,),
        skill_id="test.pindian",
        title="测试拼点",
    )
    assert engine.stack.top.data["targets"] == (1,)

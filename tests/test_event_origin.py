"""事件来历链（`sp2-zhugeke` 票 02）：「因此 X」类效果的**唯一结构事实**。

三层断言：

1. **原语**：``Frame.origin`` 的链形状、`frame_lineage` / `caused_by` / `proximate_cause`
   三个读口（含"嵌套的另一次伤害"那条反例 —— 最近者必须是**内层**）；
2. **零影响**：``origin`` 不进记录流（`FrameRecord` 的载荷逐字节不变）、不进帧的
   ``==`` / ``repr``（`compare=False` / `repr=False`）；
3. **真实管线**：一次真的伤害把目标打进濒死 ⇒ 那一幕濒死的**最近伤害**正是我压的那一帧，
   且中间那帧 ``LIFE_DECREASE`` 带 damage 键（【绝情】那种改写不带 ⇒ 判假）。
"""

from __future__ import annotations

import pytest

from sgs.data import load_content_pack
from sgs.engine import Engine
from sgs.resolution import Frame
from sgs.state import (
    LIFE_DECREASE_DAMAGE_KEY,
    FrameKind,
    Pass,
)
from sgs.timing import Timing

from support import SeatSpec, build_state, cards_of_type, deck_excluding

PACK = load_content_pack(deck_profile="basic_53")
SLASH = cards_of_type(PACK, "slash")
PEACH = cards_of_type(PACK, "peach")
DECK = deck_excluding(PACK, SLASH[0], PEACH[0], PEACH[1])


def _engine(*, hp_b: int = 4) -> Engine:
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4, hand=(SLASH[0],)), SeatSpec(hp=hp_b, hand=(PEACH[0],))],
        deck=DECK,
        turn_seat=0,
    )
    return Engine.from_state(state, seed=1)


def _damage(engine: Engine, *, target: int = 1, amount: int = 1) -> Frame:
    """按**主动技伤害**的载荷压一帧（与 ``skills.active._push_damage`` 逐字同形）。"""
    return engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 0,
            "targets": (target,),
            "card": None,
            "use_timing": None,
            "target": target,
            "channel": None,
            "nature": None,
            "chain": False,
            "amount": amount,
        },
        timing=Timing.DAMAGE_DEAL,
    )


def _run_until_near_death(engine: Engine) -> Frame:
    for _ in range(500):
        near = next(
            (frame for frame in engine.stack.frames if frame.kind is FrameKind.NEAR_DEATH),
            None,
        )
        if near is not None:
            return near
        if engine.finished or engine.pending is not None:
            break
        engine._step()
    raise AssertionError("没有推进到濒死帧")


def test_a_damages_lineage_is_frames_in_nesting_order() -> None:
    engine = _engine()
    outer = engine.push_frame(FrameKind.RESOLVE, {}, timing=Timing.RESOLVE_START)
    damage = _damage(engine)
    life = engine.push_frame(
        FrameKind.LIFE_DECREASE, {"target": 1, "source": 0, "amount": 1}, timing=Timing.LIFE_DECREASE_BEFORE
    )
    near = engine.push_frame(
        FrameKind.NEAR_DEATH, {"target": 1, "dying": True}, timing=Timing.NEAR_DEATH_ENTER
    )

    assert near.origin is life
    assert life.origin is damage
    assert damage.origin is outer
    assert outer.origin is None
    assert engine.frame_lineage(near) == (life, damage, outer)
    assert engine.caused_by(near, damage) is True
    assert engine.caused_by(near, outer) is True
    assert engine.caused_by(damage, near) is False
    assert engine.proximate_cause(near, FrameKind.DAMAGE) is damage
    assert engine.proximate_cause(near, FrameKind.RESOLVE) is outer
    assert engine.proximate_cause(outer, FrameKind.DAMAGE) is None


def test_proximate_cause_picks_the_nearest_damage_not_the_outer_one() -> None:
    """嵌套的另一次伤害（义云式）：最近者必须是内层，外层**不算**「因此」。"""
    engine = _engine()
    mine = _damage(engine)
    theirs = _damage(engine)
    life = engine.push_frame(
        FrameKind.LIFE_DECREASE, {"target": 1, "source": 0, "amount": 1}, timing=Timing.LIFE_DECREASE_BEFORE
    )
    near = engine.push_frame(
        FrameKind.NEAR_DEATH, {"target": 1, "dying": True}, timing=Timing.NEAR_DEATH_ENTER
    )

    assert engine.proximate_cause(near, FrameKind.DAMAGE) is theirs
    assert engine.proximate_cause(near, FrameKind.DAMAGE) is not mine
    # 传递的「子树」读法照样为真 —— 这正是两档语义必须分开的理由。
    assert engine.caused_by(near, mine) is True
    assert life.origin is theirs


def test_the_origin_is_not_a_record_fact() -> None:
    """`origin` 不进记录流：`FrameRecord` 的载荷逐字节不变（金录像因此零影响）。"""
    engine = _engine()
    outer = engine.push_frame(FrameKind.RESOLVE, {}, timing=Timing.RESOLVE_START)
    _damage(engine)

    pushes = [record for record in engine.records if record.kind == "frame"]
    assert pushes, "应当落了 push 记录"
    payload = pushes[-1].model_dump()
    assert "origin" not in payload
    assert set(payload) == {"seq", "kind", "op", "frame_id", "frame_kind", "depth", "return_to"}
    assert pushes[-1].frame_id != outer.frame_id


def test_frame_equality_and_repr_ignore_the_origin() -> None:
    engine = _engine()
    parent = engine.push_frame(FrameKind.RESOLVE, {}, timing=Timing.RESOLVE_START)
    a = Frame(kind=FrameKind.DAMAGE, frame_id=7, origin=parent)
    b = Frame(kind=FrameKind.DAMAGE, frame_id=7)

    assert a == b
    assert repr(a) == repr(b)
    assert "origin" not in repr(a)


def test_an_out_of_stack_frame_has_no_lineage() -> None:
    engine = _engine()
    loose = Frame(kind=FrameKind.DAMAGE, frame_id=99)
    assert engine.frame_lineage(loose) == ()
    assert engine.caused_by(loose, None) is False
    assert engine.proximate_cause(loose, FrameKind.DAMAGE) is None


def test_a_real_dying_chain_resolves_to_the_damage_frame_that_caused_it() -> None:
    """真实管线：1 体力角色被 1 点伤害打进濒死 ⇒ 那一幕濒死的最近伤害 = 我压的那一帧。"""
    engine = _engine(hp_b=1)
    damage = _damage(engine)
    near = _run_until_near_death(engine)

    assert engine.proximate_cause(near, FrameKind.DAMAGE) is damage
    life = engine.proximate_cause(near, FrameKind.LIFE_DECREASE)
    assert life is not None
    assert life.data.get(LIFE_DECREASE_DAMAGE_KEY) is True
    assert near.data["target"] == 1


def test_a_dying_frame_has_no_damage_ancestor_when_the_life_loss_is_rewritten() -> None:
    """【绝情】式改写：`LIFE_DECREASE` 不带 damage 键 ⇒ 「因此伤害」读法判假。

    这不是"另一个通道"：改写后的失去体力仍然是**同一帧类型**，只是**不带**
    :data:`~sgs.state.LIFE_DECREASE_DAMAGE_KEY` —— 技能侧读这一格（见票 01 §2 的使用约定）。
    """
    engine = _engine(hp_b=1)
    _damage(engine)
    life = engine.push_frame(
        FrameKind.LIFE_DECREASE,
        {"target": 1, "source": None, "amount": 1},
        timing=Timing.LIFE_DECREASE_BEFORE,
    )
    near = engine.push_frame(
        FrameKind.NEAR_DEATH, {"target": 1, "dying": True}, timing=Timing.NEAR_DEATH_ENTER
    )

    assert engine.proximate_cause(near, FrameKind.LIFE_DECREASE) is life
    assert life.data.get(LIFE_DECREASE_DAMAGE_KEY) is None

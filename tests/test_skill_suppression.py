"""单技能失效（`sp2-zhugeke` 票 03）：`SkillSuppressionPredicate.SELF`。

牌面写「**此**技能失效 / 你本回合不能再发动**此**技能」时，失效只挡**那一条**实例，
与"其所有非锁定技失效"（座位级 `ALL_NON_LOCKED`）共用同一条记录形状 / 同一个清理点。
四条既有施加者的记录与 delta 因此**逐字节不变**。
"""

from __future__ import annotations

from sgs.data import load_content_pack
from sgs.engine import Engine
from sgs.engine.journal import SkillSuppressRecord
from sgs.skills import resolve_instances
from sgs.state import (
    SkillSuppression,
    SkillSuppressionPredicate,
    SkillSuppressionScope,
)

from support import SeatSpec, build_state, deck_excluding

PACK = load_content_pack(deck_profile="basic_53")
DECK = deck_excluding(PACK)
HERO = "zhouyu"
SKILL_A = "hero.zhouyu.fanjian"
SKILL_B = "hero.zhouyu.yingzi"


def _engine() -> Engine:
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4, hero=HERO), SeatSpec(hp=4, hero=HERO)],
        deck=DECK,
        turn_seat=0,
    )
    return Engine.from_state(state, seed=1)


def _active(engine: Engine, seat: int) -> set[str]:
    """该座位**此刻解析得到**的技能 id（= 候选 / 钩子 / 修饰器看得见的那一批）。"""
    return {
        instance.skill_id
        for instance in resolve_instances(engine.state)
        if instance.owner == seat
    }


def _all(engine: Engine, seat: int) -> set[str]:
    """含失效（`include_suppressed=True`）：失效**不是失去**，实例还在。"""
    return {
        instance.skill_id
        for instance in resolve_instances(engine.state, include_suppressed=True)
        if instance.owner == seat
    }


def _suppress_records(engine: Engine) -> list[SkillSuppressRecord]:
    return [
        record for record in engine.records if isinstance(record, SkillSuppressRecord)
    ]


def test_a_self_record_suppresses_only_that_skill() -> None:
    engine = _engine()
    assert {SKILL_A, SKILL_B} <= _active(engine, 0)

    assert engine.suppress_skills(0, SKILL_A, predicate=SkillSuppressionPredicate.SELF) is True

    assert SKILL_A not in _active(engine, 0)
    assert SKILL_B in _active(engine, 0), "同座位别的技能不受影响"
    assert SKILL_A in _all(engine, 0), "失效 ≠ 失去：实例仍在（武将牌上看得见）"


def test_a_self_record_does_not_leak_to_another_seat() -> None:
    engine = _engine()
    engine.suppress_skills(0, SKILL_A, predicate=SkillSuppressionPredicate.SELF)

    assert SKILL_A in _active(engine, 1), "另一个座位的同 id 实例不受影响"


def test_a_self_record_expires_at_the_end_of_the_turn() -> None:
    engine = _engine()
    engine.suppress_skills(0, SKILL_A, predicate=SkillSuppressionPredicate.SELF)
    assert SKILL_A not in _active(engine, 0)

    engine._clear_turn_effects()  # 回合末的清理点（生产调用点 = _turn_after_end）

    assert SKILL_A in _active(engine, 0), "作用域 = TURN：回合末自动恢复"


def test_a_self_record_is_its_own_applier_and_carries_the_self_predicate() -> None:
    engine = _engine()
    engine.suppress_skills(0, SKILL_A, predicate=SkillSuppressionPredicate.SELF)

    record = _suppress_records(engine)[-1]
    assert record.skill_id == SKILL_A, "SELF 档：施加者 = 被失效者"
    assert record.predicate is SkillSuppressionPredicate.SELF
    assert record.suppressed is True
    assert record.scope is SkillSuppressionScope.TURN


def test_the_all_non_locked_record_is_unchanged() -> None:
    """既有四条施加者不传新 kwarg ⇒ 记录与 delta 的取值逐字节不变。"""
    engine = _engine()
    engine.suppress_skills(0, "hero.fake.suppressor")

    record = engine.state.player(0).suppressed_skills[-1]
    assert record == SkillSuppression(skill_id="hero.fake.suppressor")
    assert record.predicate is SkillSuppressionPredicate.ALL_NON_LOCKED

    delta = _suppress_records(engine)[-1]
    assert delta.model_dump(exclude={"seq", "frame_id", "depth"}) == {
        "kind": "delta",
        "delta_type": "skill_suppress",
        "seat": 0,
        "skill_id": "hero.fake.suppressor",
        "suppressed": True,
        "scope": SkillSuppressionScope.TURN,
        "predicate": SkillSuppressionPredicate.ALL_NON_LOCKED,
    }


def test_repeating_the_same_self_record_is_idempotent() -> None:
    engine = _engine()
    assert engine.suppress_skills(0, SKILL_A, predicate=SkillSuppressionPredicate.SELF) is True
    assert engine.suppress_skills(0, SKILL_A, predicate=SkillSuppressionPredicate.SELF) is False


def test_the_two_predicates_coexist_on_one_seat() -> None:
    """`ALL_NON_LOCKED` 与 `SELF` 是同一条记录形状的两个档，同一座位可同时持有。"""
    engine = _engine()
    engine.suppress_skills(0, "hero.fake.suppressor")
    engine.suppress_skills(0, SKILL_B, predicate=SkillSuppressionPredicate.SELF)

    records = engine.state.player(0).suppressed_skills
    assert {record.predicate for record in records} == {
        SkillSuppressionPredicate.ALL_NON_LOCKED,
        SkillSuppressionPredicate.SELF,
    }
    assert SKILL_A not in _active(engine, 0), "座位级那一档照常挡非锁定技"
    assert SKILL_B not in _active(engine, 0)


def test_the_content_key_covers_the_predicate() -> None:
    """解析缓存键包含 `predicate`：换谓词 ⇒ 键变（不读上一次的缓存）。"""
    from sgs.skills.catalog import _player_key_values  # 私有面：只在这一条断言里用

    engine = _engine()
    state = engine.state
    before = _player_key_values(state, state.player(0))
    state.player(0).suppressed_skills.append(
        SkillSuppression(skill_id=SKILL_A, predicate=SkillSuppressionPredicate.SELF)
    )
    after = _player_key_values(state, state.player(0))
    assert before != after

    state.player(0).suppressed_skills[-1] = state.player(0).suppressed_skills[
        -1
    ].model_copy(update={"predicate": SkillSuppressionPredicate.ALL_NON_LOCKED})
    assert _player_key_values(state, state.player(0)) != after

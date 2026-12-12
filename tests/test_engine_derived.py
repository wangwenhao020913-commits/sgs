"""派生技能来源（「视为拥有技能」，sp1-xiahouba 票 02；bingshi-shi-lusu 票 01 改语义）。

牌面形态（夏侯霸【豹变】）：锁定技，若你的体力值不大于 3，你**视为拥有**技能“挑衅”……
本文件的判据来源 = 用户 2026-12-11 口径（bingshi-shi-lusu 票 01 §1）：

- B 是**普通实例**：可被座位级失效单独挡住、可被 ``lose_skill`` 单独删除；
- A 被**失效** ⇒ B **同步失效**（实例仍在、``include_suppressed=True`` 能枚举到、
  per-instance 状态保留；A 恢复 ⇒ B 恢复）；
- A 被**失去** ⇒ B **失去**（不产出，per-instance 状态随 ``prune_skill_state`` 清掉）；
- 派生层**不进解析缓存**：谓词读的局面位（这里 = 体力值）不进内容键。

本文件用**合成定义**钉机制（真实载体 = 夏侯霸，断言住 ``tests/test_hero_sp1.py``）；
跨座位的附随技能（``DerivedSkill.targets`` + ``Engine.attach_skill``）另见
``tests/test_engine_attached.py``。合成定义整体替换 ``catalog.CATALOG``，缓存随表对象
更换自动作废（票 16 的既有口径）。
"""

from __future__ import annotations

from types import MappingProxyType

import pytest

from sgs.data import RuleConfig, load_content_pack
from sgs.effects import CarrierKind
from sgs.engine import Engine
from sgs.skills import (
    CATALOG,
    DerivedSkill,
    SkillDef,
    SkillSourceKind,
    instance_key,
    resolve_instances,
)
from sgs.skills import catalog as catalog_module
from sgs.skills.catalog import _resolve_cache_counters, _validate_derived_targets

from support import SeatSpec, build_state

PACK = load_content_pack(deck_profile="standard_108")

SOURCE = "test.derived.source"
DEPENDENT = "test.derived.dependent"
SUPPRESSOR = "test.derived.suppressor"


def _state(*, hp: int = 4, seats: int = 2):
    specs = [SeatSpec(hp=hp, hp_max=4)] + [
        SeatSpec() for _ in range(seats - 1)
    ]
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=tuple(range(len(PACK.deck.cards))),
        turn_seat=0,
        rule_config=RuleConfig(player_count=seats),
    )
    return state


def _install(
    monkeypatch,
    *,
    source_locked: bool = True,
    dependent_locked: bool = False,
    condition=None,
):
    """把 A（派生源）+ B（被派生）装进合成 CATALOG；返回 ``(state, engine)`` 之外的句柄。"""
    source = SkillDef(
        skill_id=SOURCE,
        locked=source_locked,
        carrier=CarrierKind.HERO,
        derived_skills=(
            DerivedSkill(
                DEPENDENT,
                condition
                if condition is not None
                else (lambda state, seat: state.player(seat).hp <= 3),
            ),
        ),
    )
    dependent = SkillDef(
        skill_id=DEPENDENT,
        locked=dependent_locked,
        carrier=CarrierKind.HERO,
    )
    monkeypatch.setattr(
        catalog_module,
        "CATALOG",
        MappingProxyType({**CATALOG, SOURCE: source, DEPENDENT: dependent}),
    )
    return source, dependent


def _ids(state, seat: int, *, include_suppressed: bool = False) -> set[str]:
    return {
        instance.skill_id
        for instance in resolve_instances(state, include_suppressed=include_suppressed)
        if instance.owner == seat
    }


def _instance(state, seat: int, skill_id: str):
    return next(
        instance
        for instance in resolve_instances(state)
        if instance.owner == seat and instance.skill_id == skill_id
    )


def _engine_with_source(monkeypatch, *, hp: int, source_locked: bool = True):
    _install(monkeypatch, source_locked=source_locked)
    state = _state(hp=hp)
    engine = Engine.from_state(state, seed=7)
    assert engine.grant_skill(0, SOURCE), "前提：合成派生源 A 真的被授予"
    return state, engine


# ---------------------------------------------------------------------------
# ① 条件成立 / 不成立
# ---------------------------------------------------------------------------


def test_a_derived_skill_appears_while_the_condition_holds(monkeypatch):
    state, _engine = _engine_with_source(monkeypatch, hp=4)

    assert DEPENDENT not in _ids(state, 0), "体力值 4 ⇒ 条件不成立，B 不在解析序里"

    state.player(0).hp = 3
    assert DEPENDENT in _ids(state, 0)

    instance = _instance(state, 0, DEPENDENT)
    assert instance.source.kind is SkillSourceKind.DERIVED
    assert instance.source.skill_id == DEPENDENT
    assert instance.definition.locked is False

    state.player(0).hp = 4
    assert DEPENDENT not in _ids(state, 0), "条件翻假 ⇒ B 立刻消失（不是等下一次换帧）"


def test_the_derived_layer_is_recomputed_even_when_the_base_is_cached(monkeypatch):
    """派生层不进内容键：体力值变了、基础层命中缓存，B 仍然按新体力值现算。"""
    state, _engine = _engine_with_source(monkeypatch, hp=3)
    assert DEPENDENT in _ids(state, 0)

    hits_before, _ = _resolve_cache_counters()
    state.player(0).hp = 4
    assert DEPENDENT not in _ids(state, 0)
    hits_after, _ = _resolve_cache_counters()

    assert hits_after > hits_before, (
        "基础层应当命中缓存（体力值不进键）；派生层再套一层现算"
    )


# ---------------------------------------------------------------------------
# ② A 被失效 ⇒ B 同步失效（状态保留）；A 被失去 ⇒ B 失去（状态 prune）
# ---------------------------------------------------------------------------


def test_suppressing_the_source_suppresses_the_derived_skill(monkeypatch):
    """A 被失效 ⇒ B 同步**无效**（不是失去）：实例仍在、状态保留；A 恢复 ⇒ B 恢复。

    反例口径（票面 §4.2）：把派生层改回"A 被失效 ⇒ 不产出"这一条立刻变红——那时
    ``include_suppressed=True`` 里也没有 B，下面的第二条断言就是它。
    """
    state, engine = _engine_with_source(monkeypatch, hp=3, source_locked=False)
    key = instance_key(_instance(state, 0, DEPENDENT))
    state.skill_state[key] = 1
    assert DEPENDENT in _ids(state, 0)

    assert engine.suppress_skills(0, SUPPRESSOR)

    assert DEPENDENT not in _ids(state, 0), "A 被失效 ⇒ B 在正常解析里看不见（= 无效）"
    assert DEPENDENT in _ids(state, 0, include_suppressed=True), (
        "无效 ≠ 失去：B 的实例还在，能枚举到"
    )
    instance = next(
        item
        for item in resolve_instances(state, include_suppressed=True)
        if item.owner == 0 and item.skill_id == DEPENDENT
    )
    assert instance.source.source_suppressed is True, (
        "B 的失效来自来源 A —— 派生层必须把这一位写在实例上"
    )
    assert state.skill_state.get(key) == 1, "per-instance 状态必须保留（失效不是失去）"

    assert engine.clear_suppression(0, SUPPRESSOR)
    assert DEPENDENT in _ids(state, 0), "A 的失效结束 ⇒ B 自动恢复"
    assert state.skill_state.get(key) == 1, "恢复后状态原样还在"


def test_losing_a_locked_source_loses_the_derived_skill(monkeypatch):
    """A 是锁定技时失效打不到它，但 ``lose_skill`` 仍然让 B **失去**（连状态一起清）。"""
    state, engine = _engine_with_source(monkeypatch, hp=3, source_locked=True)
    key = instance_key(_instance(state, 0, DEPENDENT))
    state.skill_state[key] = 1
    assert DEPENDENT in _ids(state, 0)

    assert engine.lose_skill(0, SOURCE)

    assert DEPENDENT not in _ids(state, 0)
    assert DEPENDENT not in _ids(state, 0, include_suppressed=True), (
        "A 失去 ⇒ B 失去（不是失效）：连 include_suppressed=True 也不产出"
    )
    assert key not in state.skill_state, (
        "B 失去 ⇒ per-instance 状态必须被 prune 清掉"
    )


# ---------------------------------------------------------------------------
# ③ B 仍是普通实例：单独失效 / 单独失去
# ---------------------------------------------------------------------------


def test_the_derived_skill_can_be_suppressed_on_its_own(monkeypatch):
    state, engine = _engine_with_source(monkeypatch, hp=3, source_locked=True)
    # B 非锁定 ⇒ 可被座位级失效挡住；A 锁定 ⇒ 不会被挡。
    engine.suppress_skills(0, SUPPRESSOR)

    assert DEPENDENT not in _ids(state, 0), "B 被无效"
    assert DEPENDENT in _ids(state, 0, include_suppressed=True), (
        "无效 ≠ 失去：实例还在，状态不被 prune"
    )

    engine.clear_suppression(0, SUPPRESSOR)
    assert DEPENDENT in _ids(state, 0)


def test_the_derived_skill_can_be_lost_on_its_own(monkeypatch):
    state, engine = _engine_with_source(monkeypatch, hp=3, source_locked=True)
    assert engine.lose_skill(0, DEPENDENT)

    assert DEPENDENT not in _ids(state, 0)
    assert DEPENDENT not in _ids(state, 0, include_suppressed=True), (
        "B 被单独删除 ⇒ 即使 A 仍在、条件仍成立，也不再产出"
        "（记号不是封禁：获得同一个 id 会擦掉它，派生这枚只能由获得擦）"
    )


# ---------------------------------------------------------------------------
# ④ 构造期：派生只支持一层
# ---------------------------------------------------------------------------


def test_a_derived_skill_cannot_derive_again():
    a = SkillDef(
        skill_id="test.a",
        locked=True,
        carrier=CarrierKind.HERO,
        derived_skills=(DerivedSkill("test.b"),),
    )
    b = SkillDef(
        skill_id="test.b",
        locked=True,
        carrier=CarrierKind.HERO,
        derived_skills=(DerivedSkill("test.c"),),
    )
    c = SkillDef(skill_id="test.c", locked=True, carrier=CarrierKind.HERO)

    with pytest.raises(ValueError, match="只支持一层"):
        _validate_derived_targets((a, b, c))


def test_a_derived_target_must_exist_in_the_catalog():
    a = SkillDef(
        skill_id="test.a",
        locked=True,
        carrier=CarrierKind.HERO,
        derived_skills=(DerivedSkill("test.missing"),),
    )

    with pytest.raises(ValueError, match="不在 CATALOG"):
        _validate_derived_targets((a,))

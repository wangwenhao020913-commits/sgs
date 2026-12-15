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


# ---------------------------------------------------------------------------
# mo-guanyu 票 03：`ALL_LOCKED` 谓词 + `UNTIL_OTHER_DEATH` 寿命（鸷烈境①）
#
# 机械面只在这里钉"失效记录怎么挡 / 怎么到期"；技能自己的读法 / 询问在
# tests/test_hero_mo_guanyu.py（T13 / T19 / T20）。
# ---------------------------------------------------------------------------


def _machao_engine(*, with_equipment: bool = False) -> Engine:
    """马超（锁定【马术】+ 非锁定【铁骑】）在座位 0 的一局；装备区可放【诸葛连弩】。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hp=4,
                hero="machao",
                virtual_equipment=("equip.eight_diagrams",) if with_equipment else (),
            ),
            SeatSpec(hp=4, hero=HERO),
            SeatSpec(hp=4, hero=HERO),
        ],
        deck=deck_excluding(PACK),
        turn_seat=0,
    )
    return Engine.from_state(state, seed=1)


def _drive_death(engine: Engine, seat: int) -> None:
    """走真实死亡入口（`pass_away` → DEATH 帧）并推进到死亡结算完成。"""
    from sgs.resolution import Frame
    from sgs.state import FrameKind

    from support import PassPlayer

    engine.pass_away(Frame(kind=FrameKind.DAMAGE, data={}), seat)
    player = PassPlayer()
    for _ in range(400):
        if engine.finished:
            return
        if engine.pending is not None:
            engine.submit(player.respond(engine.pending))
            continue
        if engine.stack:
            engine._step()
            continue
        if not engine._deaths_pending:
            return
        engine._step()


def test_all_locked_suppresses_locked_hero_skills_only() -> None:
    engine = _machao_engine(with_equipment=True)
    assert "hero.machao.mashu" in _active(engine, 0), "正面对照：锁定技此刻可用"
    assert "hero.machao.tieqi" in _active(engine, 0), "非锁定技"
    assert "equip.eight_diagrams" in _active(engine, 0), "装备技能"

    engine.suppress_skills(
        0,
        "hero.fake.realm",
        scope=SkillSuppressionScope.UNTIL_OTHER_DEATH,
        predicate=SkillSuppressionPredicate.ALL_LOCKED,
    )

    assert "hero.machao.mashu" not in _active(engine, 0), "锁定武将技失效"
    assert "hero.machao.tieqi" in _active(engine, 0), "非锁定武将技不受影响"
    assert "equip.eight_diagrams" in _active(engine, 0), "装备技能不受影响"
    assert "hero.machao.mashu" in _all(engine, 0), "失效 ≠ 失去：实例仍在"


def test_all_locked_blocks_a_locked_skill_granted_after_the_record() -> None:
    engine = _machao_engine()
    engine.suppress_skills(
        0,
        "hero.fake.realm",
        scope=SkillSuppressionScope.UNTIL_OTHER_DEATH,
        predicate=SkillSuppressionPredicate.ALL_LOCKED,
    )
    assert engine.grant_skill(0, "hero.jie_machao.tieqi") is True
    # 界马超【铁骑】是非锁定技；另获一条锁定技（界马超【马术】）来验"后获也挡"。
    assert "hero.jie_machao.tieqi" in _active(engine, 0)
    assert engine.grant_skill(0, "hero.jie_machao.mashu") is True
    assert "hero.jie_machao.mashu" not in _active(engine, 0), "后获的锁定技也要失效"
    assert "hero.jie_machao.mashu" in _all(engine, 0)

    assert engine.clear_suppression(0, "hero.fake.realm") is True
    assert "hero.jie_machao.mashu" in _active(engine, 0), "解除后实例照常可用"


def test_until_other_death_survives_turn_ends_and_expires_on_any_death() -> None:
    from sgs.state import SkillSuppression

    engine = _machao_engine()
    engine.suppress_skills(
        0,
        "hero.fake.realm",
        scope=SkillSuppressionScope.UNTIL_OTHER_DEATH,
        predicate=SkillSuppressionPredicate.ALL_LOCKED,
    )
    engine.suppress_skills(
        1,
        "hero.fake.realm_owner_death",
        scope=SkillSuppressionScope.UNTIL_OTHER_DEATH,
        predicate=SkillSuppressionPredicate.ALL_LOCKED,
    )
    assert "hero.machao.mashu" not in _active(engine, 0)

    engine._clear_turn_effects()
    engine._clear_turn_effects()
    assert "hero.machao.mashu" not in _active(engine, 0), "跨两次回合末仍有效"

    # 并存的一条**别的**失效（TURN 作用域，重入后又在）：死亡寿命清不得误撤它。
    engine.suppress_skills(
        0,
        "hero.machao.tieqi",
        predicate=SkillSuppressionPredicate.SELF,
    )

    _drive_death(engine, 1)

    assert engine.state.player(1).alive is False
    records = [
        record
        for player in engine.state.players
        for record in player.suppressed_skills
        if record.scope is SkillSuppressionScope.UNTIL_OTHER_DEATH
    ]
    assert records == [], "任一名角色确认死亡 ⇒ 全部 UNTIL_OTHER_DEATH 记录到期"
    assert "hero.machao.mashu" in _active(engine, 0), "退出后锁定技复原"
    assert engine.state.player(0).suppressed_skills == [
        SkillSuppression(
            skill_id="hero.machao.tieqi",
            scope=SkillSuppressionScope.TURN,
            predicate=SkillSuppressionPredicate.SELF,
        )
    ], "别的（非本寿命的）失效记录不被误撤"

    # 死亡前先加一条，验"濒死获救不退"的相反面在技能票 T12；这里只钉：没有死亡就不清。
    engine2 = _machao_engine()
    engine2.suppress_skills(
        0,
        "hero.fake.realm",
        scope=SkillSuppressionScope.UNTIL_OTHER_DEATH,
        predicate=SkillSuppressionPredicate.ALL_LOCKED,
    )
    assert "hero.machao.mashu" not in _active(engine2, 0)
    # 把座位 1 打到濒死但救回（直接回复体力，不进 DEATH 帧）⇒ 记录仍在。
    engine2.state.player(1).hp = 0
    engine2.state.player(1).hp = 1
    assert "hero.machao.mashu" not in _active(engine2, 0), "濒死本身不是死亡"


# ---------------------------------------------------------------------------
# mo-realm 票 02：鸷烈境①改由**引擎魔境**进 / 退（失效记录 = 进境副作用）
#
# 旧写法是「加 `鸷烈境` 标记 + 手落一条 `ALL_LOCKED` / `UNTIL_OTHER_DEATH` 记录」，由标记的
# 效果定义自己管进退。mo-realm 票 02 去标记化：魔境是引擎级状态（`Player.realm_id`），
# ① 的失效由 `RealmDecl.enter` 落、`RealmDecl.exit` 撤；`REALM` 来源登记在
# `_NEVER_SUPPRESSED_SOURCES`，故 ① 封不到鸷烈境自己的②③（用户 2026-12-15 裁定 Q16）。
# ---------------------------------------------------------------------------


def _guanyu_engine() -> Engine:
    """魔·关羽（座位 0）在标准牌堆里的一局（本文件其它夹具是 basic_53，不含自制将）。"""
    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=6, hero="mo_guanyu"),
            SeatSpec(hp=4, hero=HERO),
            SeatSpec(hp=4, hero=HERO),
        ],
        deck=deck_excluding(pack),
        turn_seat=0,
    )
    return Engine.from_state(state, seed=1)


def _all_locked_records(engine: Engine, seat: int) -> list[SkillSuppression]:
    return [
        record
        for record in engine.state.player(seat).suppressed_skills
        if record.predicate is SkillSuppressionPredicate.ALL_LOCKED
        and record.scope is SkillSuppressionScope.UNTIL_OTHER_DEATH
    ]


def test_the_zhelie_realm_lays_and_lifts_its_all_locked_suppression() -> None:
    """入境落 ① 的失效、退境撤销；同 id 幂等；后获锁定技照挡；REALM 自身不被 ① 封。"""
    from sgs.skills import RealmExitReason
    from sgs.skills.hero_mo_guanyu import DUQIN, MO_ZHELIE, WUMO, XIANWEI, XIONGBIAN

    engine = _guanyu_engine()
    assert {DUQIN, XIANWEI, XIONGBIAN} <= _active(engine, 0), "正面对照：三条锁定技此刻可用"
    assert MO_ZHELIE not in _active(engine, 0), "未入境 ⇒ 魔境效果不在解析里"

    assert engine.enter_realm(None, 0, MO_ZHELIE) is True
    assert engine.enter_realm(None, 0, MO_ZHELIE) is False, "同 id 幂等：不重复入境"
    active = _active(engine, 0)
    assert not {DUQIN, XIANWEI, XIONGBIAN} & active, "①：拥有者的所有锁定技失效"
    assert WUMO in active, "非锁定武将技不受影响"
    assert MO_ZHELIE in active, (
        "REALM 来源在 _NEVER_SUPPRESSED_SOURCES 里 ⇒ ① 封不到鸷烈境自己的②③"
    )
    assert {DUQIN, XIANWEI, XIONGBIAN} <= _all(engine, 0), "失效 ≠ 失去"
    records = _all_locked_records(engine, 0)
    assert len(records) == 1 and records[0].skill_id == MO_ZHELIE

    # 后获的锁定技也挡、非锁定获得技照常。
    assert engine.grant_skill(0, "hero.jie_machao.mashu") is True
    assert engine.grant_skill(0, "hero.jie_machao.tieqi") is True
    assert "hero.jie_machao.mashu" not in _active(engine, 0), "后获的锁定技也失效"
    assert "hero.jie_machao.tieqi" in _active(engine, 0), "后获的非锁定技不受影响"

    # 并存的**别的**封锁：退境时不得误撤它（按 predicate / scope 精确撤，不按座位一刀切）。
    engine.suppress_skills(0, WUMO, predicate=SkillSuppressionPredicate.SELF)
    assert WUMO not in _active(engine, 0)

    assert engine.leave_realm(None, 0, reason=RealmExitReason.REPLACED) is True
    assert engine.leave_realm(None, 0, reason=RealmExitReason.REPLACED) is False, "再退一次零动作"
    active = _active(engine, 0)
    assert {DUQIN, XIANWEI, XIONGBIAN} <= active, "退境撤销 ① 的失效（锁定技复原）"
    assert "hero.jie_machao.mashu" in active
    assert _all_locked_records(engine, 0) == [], "① 的记录随退境撤掉"
    assert [
        record
        for record in engine.state.player(0).suppressed_skills
        if record.predicate is SkillSuppressionPredicate.SELF
    ], "并存的 SELF 封锁不被误撤"
    assert WUMO not in active, "SELF 封锁照旧挡住武魔"


def test_any_confirmed_death_takes_the_zhelie_realm_out_through_the_engine() -> None:
    """鸷烈境对**任何角色**的确认死亡退境（引擎魔境生命周期，不是同时机候选）。"""
    from sgs.skills.hero_mo_guanyu import DUQIN, MO_ZHELIE

    engine = _guanyu_engine()
    engine.enter_realm(None, 0, MO_ZHELIE)
    assert DUQIN not in _active(engine, 0)

    _drive_death(engine, 1)

    assert engine.state.player(1).alive is False
    assert engine.state.player(0).realm_id is None, "别人确认死亡 ⇒ 魔境退出"
    assert engine.state.player(0).realm_order == 0, "入境序随退境归零"
    assert DUQIN in _active(engine, 0), "退境后锁定技复原"
    assert _all_locked_records(engine, 0) == []

    # 拥有者本人死亡：死亡清理那一档（同样走 leave_realm，各自只跑一次）。
    engine.enter_realm(None, 0, MO_ZHELIE)
    _drive_death(engine, 0)
    assert engine.state.player(0).alive is False
    assert engine.state.player(0).realm_id is None
    assert _all_locked_records(engine, 0) == []

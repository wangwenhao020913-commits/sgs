"""附随技能（主技能把效果延伸到**其他角色**，bingshi-shi-lusu 票 01）。

本文件钉的是**框架**（票面 §3；用户 2026-12-11 口径），不落任何武将：

- 跨座位静态目标（``DerivedSkill.targets`` 直接算局面）与运行期目标（读
  ``GameState.attached_skills``，库函数 :func:`sgs.skills.attached_holders`）；
- 记录写入口 ``Engine.attach_skill`` / ``detach_skill``：幂等 / 刷新 / 同来源多 holder 并存；
- 到期 sweep（``TURN_START``、钩子派发**之前**；自然回合与额外回合都算）；
- 来源阵亡 / 目标阵亡 / A 失去 ⇒ B 失去，记录惰性清理；
- **失效只从源头来**：A 被失效 ⇒ B 同步无效（状态保留）；持有者自己的座位级
  「非锁定技失效」**够不着**它（用户 2026-12-19 裁定，shan-caiwenji 票 02 §0）；
- 回调可读 ``frame.data["skill_source_owner"]``（缺省 = ``skill_owner``）；
- 去重 / 基础层优先 / ``instance_key`` 不因 ``source_suppressed`` 变；
- 附随技能**不**进两张价值表。

合成定义整体替换 ``catalog.CATALOG``，缓存随表对象更换自动作废（票 16 的既有口径）。
"""

from __future__ import annotations

from types import MappingProxyType

import pytest

from sgs.agents import SKILL_VALUES
from sgs.data import RuleConfig, load_content_pack, load_skill_values
from sgs.effects import CarrierKind
from sgs.engine import Engine
from sgs.skills import (
    CATALOG,
    SKILL_SOURCE_OWNER_KEY,
    DerivedSkill,
    Hook,
    SkillDef,
    SkillSourceKind,
    attached_holders,
    instance_key,
    resolve_instances,
)
from sgs.skills import catalog as catalog_module
from sgs.timing import Timing

from support import RecordingPlayer, SeatSpec, build_state, run_until

PACK = load_content_pack(deck_profile="standard_108")

SOURCE = "test.attached.source"
STATIC = "test.attached.static"
DUP = "test.attached.dup"
DEPENDENT = "test.attached.dependent"
OTHER = "test.attached.other"
SUPPRESSOR = "test.attached.suppressor"


def _state(*, seats: int = 4, hp: int = 4):
    specs = [SeatSpec(hp=hp, hp_max=4)] + [SeatSpec() for _ in range(seats - 1)]
    return build_state(
        pack=PACK,
        seats=specs,
        deck=tuple(range(len(PACK.deck.cards))),
        turn_seat=0,
        rule_config=RuleConfig(player_count=seats),
    )


def _install(
    monkeypatch,
    *,
    probe: list[dict] | None = None,
    source_locked: bool = True,
    source_handler=None,
):
    """装 A（来源）+ 静态 B + 运行期 B；``probe`` 给定时给两条 B 挂 ``TURN_START`` 探针。"""

    def handler(tag: str):
        def probe_handler(host, frame):
            state = host.state
            assert probe is not None
            probe.append(
                {
                    "tag": tag,
                    "turn_seq": state.turn_seq,
                    "seat": frame.data.get("source"),
                    "skill_owner": frame.data.get("skill_owner"),
                    "skill_source_owner": frame.data.get(SKILL_SOURCE_OWNER_KEY),
                    "dependent_holders": tuple(
                        int(instance.owner)
                        for instance in resolve_instances(
                            state, include_suppressed=True
                        )
                        if instance.skill_id == DEPENDENT
                    ),
                }
            )
            return None

        return probe_handler

    source_hooks = []
    if probe is not None:
        source_hooks.append(
            Hook(Timing.TURN_START, handler=handler("source"), forced=True)
        )
    # 让调用方在**来源技能的帧里**跑一段（验证 attach_skill 从 frame 推断 source_owner）。
    if source_handler is not None:
        source_hooks.append(
            Hook(Timing.TURN_START, handler=source_handler, forced=True)
        )
    hooks_source = tuple(source_hooks)
    hooks_dependent = (
        (Hook(Timing.TURN_START, handler=handler("dependent"), forced=True),)
        if probe is not None
        else ()
    )
    source = SkillDef(
        skill_id=SOURCE,
        locked=source_locked,
        carrier=CarrierKind.HERO,
        derived_skills=(
            DerivedSkill(
                STATIC,
                targets=lambda state, seat: tuple(
                    player.seat
                    for player in state.players
                    if player.seat != seat and player.alive
                ),
            ),
            DerivedSkill(
                # 故意重复返回座位：框架负责去重（票面 §3.1）。
                DUP,
                targets=lambda state, seat: (
                    tuple(
                        player.seat
                        for player in state.players
                        if player.seat != seat
                    )
                    + tuple(
                        player.seat
                        for player in state.players
                        if player.seat != seat
                    )
                ),
            ),
            DerivedSkill(
                DEPENDENT,
                targets=lambda state, seat: attached_holders(
                    state, seat, SOURCE, DEPENDENT
                ),
            ),
        ),
        hooks=hooks_source,
    )
    static = SkillDef(
        skill_id=STATIC,
        locked=False,
        carrier=CarrierKind.HERO,
    )
    dup = SkillDef(
        skill_id=DUP,
        locked=False,
        carrier=CarrierKind.HERO,
    )
    dependent = SkillDef(
        skill_id=DEPENDENT,
        locked=False,
        carrier=CarrierKind.HERO,
        hooks=hooks_dependent,
    )
    other = SkillDef(
        skill_id=OTHER,
        locked=False,
        carrier=CarrierKind.HERO,
    )
    monkeypatch.setattr(
        catalog_module,
        "CATALOG",
        MappingProxyType(
            {
                **CATALOG,
                SOURCE: source,
                STATIC: static,
                DUP: dup,
                DEPENDENT: dependent,
                OTHER: other,
            }
        ),
    )
    return source, static, dependent


def _engine(
    monkeypatch,
    *,
    seats: int = 4,
    probe: list[dict] | None = None,
    source_locked: bool = True,
    source_handler=None,
):
    _install(
        monkeypatch,
        probe=probe,
        source_locked=source_locked,
        source_handler=source_handler,
    )
    state = _state(seats=seats)
    engine = Engine.from_state(state, seed=7)
    assert engine.grant_skill(0, SOURCE), "前提：合成来源技能 A 真的被授予"
    return state, engine


def _ids(state, seat: int, *, include_suppressed: bool = False) -> set[str]:
    return {
        instance.skill_id
        for instance in resolve_instances(state, include_suppressed=include_suppressed)
        if instance.owner == seat
    }


def _instance(state, seat: int, skill_id: str, *, include_suppressed: bool = False):
    return next(
        instance
        for instance in resolve_instances(state, include_suppressed=include_suppressed)
        if instance.owner == seat and instance.skill_id == skill_id
    )


# ---------------------------------------------------------------------------
# ① 静态目标：跨座位「除自己外全员」不需要任何记录
# ---------------------------------------------------------------------------


def test_static_targets_put_the_skill_on_every_other_seat(monkeypatch):
    state, _engine_ = _engine(monkeypatch, seats=4)

    assert STATIC not in _ids(state, 0), "来源自己不在目标里（牌面写「除你以外」）"
    for seat in (1, 2, 3):
        assert STATIC in _ids(state, seat), "静态目标按局面直接算：除来源外全员"

    instance = _instance(state, 1, STATIC)
    assert instance.source.kind is SkillSourceKind.DERIVED
    assert instance.source.source_owner == 0
    assert instance.source.source_skill_id == SOURCE
    assert instance.source.source_suppressed is False


def test_duplicate_targets_from_a_declaration_are_deduplicated(monkeypatch):
    """``targets`` 是纯函数、可能把同一个座位返回两次；框架只产出一条实例。"""
    state, _engine_ = _engine(monkeypatch, seats=4)

    for seat in (1, 2, 3):
        count = sum(
            1
            for instance in resolve_instances(state)
            if instance.owner == seat and instance.skill_id == DUP
        )
        assert count == 1, f"座位 {seat} 上的重复目标应只产出一条实例"


# ---------------------------------------------------------------------------
# ② 运行期记录：attach / 刷新 / detach / 幂等 / 并存
# ---------------------------------------------------------------------------


def test_attach_records_a_runtime_target_and_refreshes_it(monkeypatch):
    state, engine = _engine(monkeypatch)
    assert DEPENDENT not in _ids(state, 1), "没有记录 ⇒ 运行期目标不产出 B"

    assert engine.attach_skill(
        1, DEPENDENT, source_skill_id=SOURCE, expires_on_turn_start_of=0
    )
    assert DEPENDENT in _ids(state, 1)
    assert len(state.attached_skills) == 1
    grant = state.attached_skills[0]
    assert (
        grant.holder,
        grant.skill_id,
        grant.source_owner,
        grant.source_skill_id,
    ) == (1, DEPENDENT, 0, SOURCE)
    assert grant.expires_on_turn_start_of == 0
    assert grant.granted_turn_seq == 0
    assert grant.payload == 0

    # 技能自己的进度位段（好施的"两次摸至三张"住在这一位）与刷新归零。
    grant.payload = 2
    state.turn_seq = 3
    assert engine.attach_skill(
        1, DEPENDENT, source_skill_id=SOURCE, expires_on_turn_start_of=0
    ), "同目标再挂一次 = 刷新"
    assert grant.payload == 0, "刷新把技能私有进度归零"
    assert grant.granted_turn_seq == 3

    assert not engine.attach_skill(
        1, DEPENDENT, source_skill_id=SOURCE, expires_on_turn_start_of=0
    ), "同目标、同参数、同一回合 ⇒ 幂等（记录没变）"

    assert engine.attach_skill(
        2, DEPENDENT, source_skill_id=SOURCE, expires_on_turn_start_of=0
    ), "Q5：同一 (来源, B) 挂到不同 holder ⇒ 并存"
    assert [item.holder for item in state.attached_skills] == [1, 2]
    assert DEPENDENT in _ids(state, 2)


def test_attach_inside_the_source_frame_infers_the_source_owner(monkeypatch):
    """在来源技能的帧里调用时，``source_owner`` 缺省从 ``frame.data["skill_owner"]`` 推断。"""
    seen: list[dict] = []
    done: list[bool] = []

    def attach_once(host, frame):
        if done:
            return None
        done.append(True)
        seen.append(
            {
                "skill_owner": frame.data.get("skill_owner"),
                "skill_source_owner": frame.data.get(SKILL_SOURCE_OWNER_KEY),
            }
        )
        assert host.attach_skill(1, DEPENDENT, source_skill_id=SOURCE, frame=frame)
        return None

    state, engine = _engine(monkeypatch, seats=2, source_handler=attach_once)
    run_until(engine, _passive(4), lambda host: host.state.turn_seq >= 1)

    assert seen == [{"skill_owner": 0, "skill_source_owner": 0}]
    assert state.attached_skills[0].source_owner == 0
    assert DEPENDENT in _ids(state, 1)


def test_detach_removes_the_record_the_instance_and_its_state(monkeypatch):
    state, engine = _engine(monkeypatch)
    assert engine.attach_skill(1, DEPENDENT, source_skill_id=SOURCE)
    key = instance_key(_instance(state, 1, DEPENDENT))
    state.skill_state[key] = 1

    assert engine.detach_skill(1, DEPENDENT)

    assert DEPENDENT not in _ids(state, 1, include_suppressed=True)
    assert key not in state.skill_state, "记录消失 = B 失去：per-instance 状态被 prune"
    assert not state.attached_skills
    assert not engine.detach_skill(1, DEPENDENT), "没有匹配 ⇒ 零副作用"


def test_attach_validation_fails_loudly_on_a_bad_declaration(monkeypatch):
    _state_, engine = _engine(monkeypatch)

    with pytest.raises(ValueError, match="derived_skills"):
        engine.attach_skill(1, OTHER, source_skill_id=SOURCE)
    with pytest.raises(ValueError, match="不在 CATALOG"):
        engine.attach_skill(1, DEPENDENT, source_skill_id="test.missing")


def test_attach_refuses_a_dead_target_or_a_lost_skill(monkeypatch):
    state, engine = _engine(monkeypatch)

    state.player(2).alive = False
    assert not engine.attach_skill(2, DEPENDENT, source_skill_id=SOURCE)

    # 构造"B 已单独失去"的记号：合成的 DEPENDENT 只有附随这一条载体，失去它必须先是
    # 它的持有者；而 `lose_skill` 不再为"没人拥有"的技能写记号（shan-caiwenji 票 01 §2.2）。
    state.player(1).lost_skills.append(DEPENDENT)
    assert not engine.attach_skill(1, DEPENDENT, source_skill_id=SOURCE), (
        "B 已单独失去 ⇒ 再挂也不算数（失去不可恢复）"
    )
    assert not state.attached_skills


# ---------------------------------------------------------------------------
# ③ 失效 / 失去两档：附随技能跟着来源走
# ---------------------------------------------------------------------------


def test_suppressing_the_source_suppresses_the_attached_skill(monkeypatch):
    state, engine = _engine(monkeypatch, source_locked=False)
    assert engine.attach_skill(1, DEPENDENT, source_skill_id=SOURCE)
    key = instance_key(_instance(state, 1, DEPENDENT))
    state.skill_state[key] = 7

    assert engine.suppress_skills(0, SUPPRESSOR), "A 非锁定 ⇒ 座位级失效打得到它"

    assert DEPENDENT not in _ids(state, 1), "A 被失效 ⇒ 附随技能同步无效"
    assert DEPENDENT in _ids(state, 1, include_suppressed=True), "无效 ≠ 失去"
    assert instance_key(_instance(state, 1, DEPENDENT, include_suppressed=True)) == key, (
        "instance_key 不因 source_suppressed 变（否则状态会被误 prune）"
    )
    assert state.skill_state.get(key) == 7, "失效：per-instance 状态保留"

    assert engine.clear_suppression(0, SUPPRESSOR)
    assert DEPENDENT in _ids(state, 1)
    assert state.skill_state.get(key) == 7


def test_a_locked_source_cannot_be_suppressed_so_the_attached_skill_stays(monkeypatch):
    state, engine = _engine(monkeypatch, source_locked=True)
    assert engine.attach_skill(1, DEPENDENT, source_skill_id=SOURCE)

    assert engine.suppress_skills(0, SUPPRESSOR)
    assert DEPENDENT in _ids(state, 1), (
        "A 是锁定技 ⇒ 座位级失效打不到它，附随技能照常产出"
    )
    assert engine.clear_suppression(0, SUPPRESSOR)
    assert DEPENDENT in _ids(state, 1)


def test_losing_the_source_loses_the_attached_skill(monkeypatch):
    state, engine = _engine(monkeypatch)
    assert engine.attach_skill(1, DEPENDENT, source_skill_id=SOURCE)
    key = instance_key(_instance(state, 1, DEPENDENT))
    state.skill_state[key] = 1

    assert engine.lose_skill(0, SOURCE)

    assert DEPENDENT not in _ids(state, 1)
    assert DEPENDENT not in _ids(state, 1, include_suppressed=True), (
        "A 失去 ⇒ B 失去（不是失效）"
    )
    assert key not in state.skill_state
    assert state.attached_skills, "Q6：来源失去后记录**惰性**清理，等 sweep"


def test_the_holders_seat_level_suppression_does_not_reach_the_attached_skill(
    monkeypatch,
):
    """**持有者**身上的座位级「非锁定技失效」够不着附随技能（用户 2026-12-19 裁定）。

    附随技能不是持有者**拥有的技能**，而是来源技能 A 的**效果**：它只随源头存亡
    （shan-caiwenji 票 02 §0；另一半由下一条
    :func:`test_suppressing_the_source_still_invalidates_the_attached_skill` 钉住）。

    ``lose_skill`` 那一段**原样保留**：B 已单独失去 ⇒ A 仍在也不再产出、再挂也不算数
    （§0.3 的 fail-closed 守卫，与本票无关）。
    """
    state, engine = _engine(monkeypatch)
    assert engine.attach_skill(1, DEPENDENT, source_skill_id=SOURCE)
    key = instance_key(_instance(state, 1, DEPENDENT))
    state.skill_state[key] = 1

    # B 非锁定，但它是 A 的效果：接收者自己的座位级失效不命中它。
    assert engine.suppress_skills(1, SUPPRESSOR)
    assert DEPENDENT in _ids(state, 1), "持有者的座位级失效不命中附随技能"
    assert DEPENDENT in _ids(state, 1, include_suppressed=True)
    assert state.skill_state.get(key) == 1
    assert engine.clear_suppression(1, SUPPRESSOR)
    assert DEPENDENT in _ids(state, 1)

    # B 单独失去 ⇒ A 仍在也不再产出（fail-closed：已失去 ⇒ 拒绝再挂）。
    assert engine.lose_skill(1, DEPENDENT)
    assert DEPENDENT not in _ids(state, 1, include_suppressed=True)
    assert state.skill_state.get(key) is None
    assert engine.attach_skill(1, DEPENDENT, source_skill_id=SOURCE) is False
    assert DEPENDENT not in _ids(state, 1), "重新挂也不产出：已失去 ⇒ 拒绝再挂"


def test_suppressing_the_source_still_invalidates_the_attached_skill(monkeypatch):
    """**源头**被失效那条路照旧：A 失效 ⇒ B 同步无效（实例与状态保留）。

    与上一条合起来就是裁定的两半：持有者的座位级失效够不着它，**只有**源头 A 的
    失效 / 失去动得了它。这里让两种记录**同时**存在，确认挡下 B 的是源头那一位
    （``SkillSource.source_suppressed``），不是座位级谓词。
    """
    state, engine = _engine(monkeypatch, source_locked=False)
    assert engine.attach_skill(1, DEPENDENT, source_skill_id=SOURCE)
    key = instance_key(_instance(state, 1, DEPENDENT))
    state.skill_state[key] = 1

    assert engine.suppress_skills(1, SUPPRESSOR), "持有者的座位级失效照常落记录"
    assert DEPENDENT in _ids(state, 1), "但够不着附随技能"

    assert engine.suppress_skills(0, SUPPRESSOR), "A 非锁定 ⇒ 源头自己也挨得到失效"
    assert DEPENDENT not in _ids(state, 1), "源头 A 被失效 ⇒ B 同步无效"
    instance = _instance(state, 1, DEPENDENT, include_suppressed=True)
    assert instance.source.source_suppressed is True
    assert instance.source.source_owner == 0
    assert state.skill_state.get(key) == 1, "源头失效 ≠ 失去：per-instance 状态保留"

    assert engine.clear_suppression(0, SUPPRESSOR)
    assert DEPENDENT in _ids(state, 1), "源头 A 恢复 ⇒ B 恢复"
    assert state.skill_state.get(key) == 1


# ---------------------------------------------------------------------------
# ④ 到期 sweep：自然回合 / 额外回合 / 与 TURN_START 钩子的先后
# ---------------------------------------------------------------------------


def _passive(seats: int = 2) -> list[RecordingPlayer]:
    return [RecordingPlayer() for _ in range(seats)]


def test_the_record_expires_when_the_named_seat_starts_a_turn(monkeypatch):
    state, engine = _engine(monkeypatch, seats=2)
    # 在**任何回合开始之前**挂上：到期座位 = 1，应在座位 1 自己的第一个回合开始清掉。
    assert engine.attach_skill(
        1, DEPENDENT, source_skill_id=SOURCE, expires_on_turn_start_of=1
    )

    players = _passive(2)
    run_until(engine, players, lambda host: host.state.turn_seq >= 1)
    assert state.turn_seq == 1, "座位 0 的回合开始"
    assert DEPENDENT in _ids(state, 1), "还没到座位 1 的回合 ⇒ 记录还在"

    run_until(engine, players, lambda host: host.state.turn_seq >= 2)
    assert state.turn_seq == 2, "座位 1 的回合开始"
    assert not state.attached_skills, "到期座位开始回合 ⇒ 记录被 sweep 清掉"
    assert DEPENDENT not in _ids(state, 1, include_suppressed=True)


def test_the_expiry_is_not_triggered_inside_the_same_turn(monkeypatch):
    """\"直到势鲁肃的下个回合开始\"：本回合内刚挂上的记录不在当回合提前到期。"""
    state, engine = _engine(monkeypatch, seats=2)
    players = _passive(2)
    run_until(engine, players, lambda host: host.state.turn_seq >= 1)
    assert state.turn_seat == 0

    # 座位 0 的回合里挂上、到期座位 = 0 ⇒ 座位 0 的**下一个**回合才到期（turn_seq 3）。
    assert engine.attach_skill(
        1, DEPENDENT, source_skill_id=SOURCE, expires_on_turn_start_of=0
    )
    run_until(engine, players, lambda host: host.state.turn_seq >= 2)
    assert state.turn_seq == 2 and state.turn_seat == 1, "轮到座位 1，还没到座位 0"
    assert state.attached_skills, "同一回合内（座位 0）不提前到期"

    run_until(engine, players, lambda host: host.state.turn_seq >= 3)
    assert state.turn_seq == 3 and state.turn_seat == 0
    assert not state.attached_skills


def test_an_extra_turn_also_starts_a_turn_for_the_expiry_clock(monkeypatch):
    state, engine = _engine(monkeypatch, seats=2)
    players = _passive(2)
    run_until(engine, players, lambda host: host.state.turn_seq >= 1)
    assert engine.attach_skill(
        1, DEPENDENT, source_skill_id=SOURCE, expires_on_turn_start_of=0
    )
    assert DEPENDENT in _ids(state, 1)

    engine.schedule_extra_turn(0)
    run_until(engine, players, lambda host: host.state.turn_seq >= 2)
    assert state.turn_seq == 2 and state.turn_seat == 0 and state.turn_extra, (
        "额外回合也走 TURN_START ⇒ turn_seq +1"
    )
    assert not state.attached_skills, "额外回合同样是「下个回合开始」"
    assert DEPENDENT not in _ids(state, 1, include_suppressed=True)


def test_the_sweep_runs_before_the_turn_start_hooks(monkeypatch):
    """Q3：到期清扫排在 ``TURN_START`` 钩子派发**之前**——那一刻钩子里已读不到 B。"""
    probe: list[dict] = []
    state, engine = _engine(monkeypatch, seats=2, probe=probe)
    assert engine.attach_skill(
        1, DEPENDENT, source_skill_id=SOURCE, expires_on_turn_start_of=1
    )
    probe.clear()  # 只关心回合循环开始之后的探针

    run_until(
        engine, _passive(2), lambda host: host.state.turn_seq >= 2
    )

    assert state.turn_seq == 2
    at_seat_one = [item for item in probe if item["turn_seq"] == 2]
    source_items = [item for item in at_seat_one if item["tag"] == "source"]
    dependent_items = [item for item in at_seat_one if item["tag"] == "dependent"]
    assert source_items, "来源 A 的 TURN_START 钩子照常跑"
    assert source_items[0]["dependent_holders"] == (), (
        "钩子派发时记录已被清：解析层读不到附随技能"
    )
    assert not dependent_items, "B 的 TURN_START 钩子不该再跑（记录已到期）"

    # 回调里读来源持有者：skill_owner 是**接收者**，skill_source_owner 是**来源**。
    first = [item for item in probe if item["tag"] == "dependent"]
    assert first, "到期之前 B 的 TURN_START 钩子跑过一次（座位 0 的回合开始）"
    assert first[0]["skill_owner"] == 1, "附随技能的持有者 = 接收者"
    assert first[0]["skill_source_owner"] == 0, "效果里的「你」= 来源技能的持有者"


# ---------------------------------------------------------------------------
# ⑤ 阵亡 / 去重 / 基础层优先
# ---------------------------------------------------------------------------


def test_a_dead_target_or_a_dead_source_removes_the_record_on_the_next_sweep(monkeypatch):
    state, engine = _engine(monkeypatch)
    assert engine.attach_skill(1, DEPENDENT, source_skill_id=SOURCE)
    assert engine.attach_skill(2, DEPENDENT, source_skill_id=SOURCE)
    assert DEPENDENT in _ids(state, 1) and DEPENDENT in _ids(state, 2)

    state.player(1).alive = False
    assert DEPENDENT not in _ids(state, 1), "目标阵亡 ⇒ targets 过滤掉它"
    engine._sweep_attached_skills()
    assert [item.holder for item in state.attached_skills] == [2], (
        "目标阵亡的记录被惰性清理"
    )

    state.player(0).alive = False
    assert DEPENDENT not in _ids(state, 2), "来源座位阵亡 ⇒ A 不再解析，B 也不产出"
    engine._sweep_attached_skills()
    assert not state.attached_skills, "来源阵亡的记录由同一条 sweep 清掉"


def test_the_base_layer_wins_over_a_duplicate_attached_instance(monkeypatch):
    state, engine = _engine(monkeypatch)
    assert engine.grant_skill(1, DEPENDENT), "B 已经被**获得**（基础层）"
    assert engine.attach_skill(1, DEPENDENT, source_skill_id=SOURCE)

    instances = [
        instance
        for instance in resolve_instances(state)
        if instance.owner == 1 and instance.skill_id == DEPENDENT
    ]
    assert len(instances) == 1, "同 (owner, skill_id) 只留一条"
    assert instances[0].source.kind is SkillSourceKind.GRANTED, "基础层优先"


# ---------------------------------------------------------------------------
# ⑥ 两张价值表不认识附随技能（票面 §1.6）
# ---------------------------------------------------------------------------


def test_attached_skills_never_enter_the_two_value_tables(monkeypatch):
    state, engine = _engine(monkeypatch)
    assert engine.attach_skill(1, DEPENDENT, source_skill_id=SOURCE)

    shipped = load_skill_values().skills
    assert DEPENDENT not in shipped, "出厂表（skill-values.json）不登记附随技能"
    assert STATIC not in shipped
    assert DEPENDENT not in SKILL_VALUES, "AI 语义表（SKILL_VALUES）不登记附随技能"
    assert STATIC not in SKILL_VALUES
    assert state.attached_skills, "前提：记录真的挂上了"

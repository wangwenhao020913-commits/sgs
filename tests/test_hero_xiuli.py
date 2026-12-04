"""袖里乾坤-武将组1：凌操【独进】（xiuli-qiankun-1 票 01；用户 2026-12-04 签口径）。

牌面（OL 现行 = 用户素材 = 移动版官网）：

    独进　摸牌阶段，你可以多摸X+1张牌（X为你装备区里牌数的一半，向下取整）。

钉住的合同（逐条对应票面断言）：

1. **数据面**：``heroes.xiuli.json`` 里一条凌操（吴 / 男 / 4 体力），技能恰一条且进 CATALOG；
2. **形状**：``PHASE_DRAW`` 上的钩子 + **零步**流水线（``steps == ()``）、非锁定（要问）；
3. **X 的逐值**（用户裁 A1 = **向下取整**）：n = 0/1/2/3/4/5 ⇒ 多摸 **1/1/2/2/3/3**；
4. **一次摸完**：「多摸」折进基础摸牌数 ⇒ 一次 ``card_move``，不是"摸 2 再摸 N"；
5. **放弃**：本阶段按额定 2 张摸（「可以」必含放弃）；
6. **兵粮寸断跳过摸牌阶段**：``_phase_draw`` 整段不执行 ⇒ 连「是否发动」都不问；
7. **含自己以外**的条件自校：``source`` 不是持有者 ⇒ 条件为假（不替别人摸）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import hero_skill_id, load_content_pack, load_heroes
from sgs.engine import Engine
from sgs.skills import CATALOG
from sgs.skills.hero_xiuli import dujin_extra_draws
from sgs.state import (
    ActivateSkill,
    EndPhase,
    FrameKind,
    GameState,
    MoveReason,
    Pass,
    Phase,
    QueryKind,
    UseCard,
)
from sgs.timing import Timing

# 投影（`sgs_web`）只在 ``tools/`` 下：与 ``tests/test_web.py`` 同一手法先插路径。
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
for _entry in (_ROOT / "tools", _ROOT / "src"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

from support import SeatSpec, build_state, cards_of_type, deck_excluding

PACK = load_content_pack(deck_profile="standard_108")
PACK_160 = load_content_pack(deck_profile="standard_ex_160")
"""160 张档：只有这一档有【兵粮寸断】（军争牌）。"""

LINGCAO = "lingcao"
DUJIN = hero_skill_id(LINGCAO, "dujin")


# ---------------------------------------------------------------------------
# 驱动助手
# ---------------------------------------------------------------------------


class _Script:
    """座位 0（凌操）的脚本：可指定"发动 / 放弃【独进】"，其余最小合法应答。"""

    def __init__(self, *, activate: bool = True) -> None:
        self.activate = activate
        self.activation_queries = 0
        self.dujin_queries = 0

    def respond(self, query: Any) -> Any:
        if query.kind == QueryKind.SKILL_ACTIVATION:
            self.activation_queries += 1
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == DUJIN:
                    self.dujin_queries += 1
                    if self.activate:
                        return action
                    break
            return _pass(query)
        if query.kind == QueryKind.PLAY_PHASE:
            return _end_phase(query)
        return _pass(query)


class _DeclineAll:
    """其余座位：一律放弃。"""

    def respond(self, query: Any) -> Any:
        return _pass(query)


def _end_phase(query: Any) -> Any:
    return next(a for a in query.legal_actions if isinstance(a, EndPhase))


def _pass(query: Any) -> Any:
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    return query.legal_actions[0]


def _moves(engine: Engine, reason: MoveReason) -> list:
    return [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "card_move"
        and getattr(record, "reason", None) is reason
    ]


def _draw_sizes(engine: Engine) -> list[int]:
    return [len(record.cards) for record in _moves(engine, MoveReason.DRAW)]


def _play_idle(engine: Engine, actor: int = 0) -> bool:
    return (
        engine.pending is not None
        and engine.pending.kind == QueryKind.PLAY_PHASE
        and engine.pending.actor == actor
    )


def _drive(engine: Engine, players: list[Any], stop: Any, *, limit: int = 1600) -> Engine:
    for _ in range(limit):
        if stop(engine) or engine.finished:
            return engine
        query = engine.pending
        if query is None:
            engine._step()
            continue
        engine.submit(players[query.actor].respond(query))
    raise AssertionError("推进上限内没有到达停止条件")


def _seats(*, equip: tuple[int, ...] = (), hand: tuple[int, ...] = (), others: int = 1) -> list[SeatSpec]:
    seats = [
        SeatSpec(hero=LINGCAO, hp=4, hp_max=4, hand=hand, equip=equip),
    ]
    seats.extend(SeatSpec() for _ in range(others))
    return seats


def _state(seats: list[SeatSpec], *, pack: Any = PACK, **kwargs: Any) -> GameState:
    used = {card for spec in seats for card in (*spec.hand, *spec.equip, *spec.judge)}
    kwargs.setdefault("deck", deck_excluding(pack, *used))
    kwargs.setdefault("turn_seat", 0)
    kwargs.setdefault("phase", Phase.DRAW)
    return build_state(pack=pack, seats=seats, **kwargs)


def _run(state: GameState, *, activate: bool = True) -> tuple[Engine, _Script]:
    engine = Engine.from_state(state, seed=7)
    script = _Script(activate=activate)
    players = [script] + [_DeclineAll() for _ in range(len(state.players) - 1)]
    _drive(engine, players, lambda e: _play_idle(e, 0))
    return engine, script


# ---------------------------------------------------------------------------
# 1. 数据面
# ---------------------------------------------------------------------------


def test_lingcao_is_in_the_xiuli_table_with_dujin():
    """``xiuli`` 表里一条凌操：吴 / 男 / 4 体力 / 真名凌操；技能恰一条【独进】且进 CATALOG。"""
    table = load_heroes("xiuli")
    heroes = [hero for hero in table.heroes if hero.id == LINGCAO]
    assert len(heroes) == 1
    hero = heroes[0]
    assert hero.true_name == "凌操"
    assert hero.kingdom.value == "wu"
    assert hero.gender.value == "male"
    assert hero.hp_max == 4
    assert hero.enabled is True
    assert [skill.id for skill in hero.skills] == ["dujin"]
    assert [skill.name for skill in hero.skills] == ["独进"]
    assert DUJIN in CATALOG


# ---------------------------------------------------------------------------
# 2. 形状：阶段体 + 零步流水线
# ---------------------------------------------------------------------------


def test_dujin_is_a_zero_step_flow_on_the_draw_phase():
    """``PHASE_DRAW`` 上的一条**非锁定**钩子 + 零步流水线（与【英姿】/【好施】同形）。"""
    definition = CATALOG[DUJIN]
    assert definition.locked is False, "牌面写「你可以」⇒ 必须问，不是锁定技"
    assert len(definition.hooks) == 1
    hook = definition.hooks[0]
    assert hook.timing is Timing.PHASE_DRAW
    assert hook.flow is not None
    assert hook.flow.steps == (), "零步：没有选牌 / 选人 / 选项步骤"
    assert hook.condition is not None, "阶段体必须自校「这一步是问我的」"


# ---------------------------------------------------------------------------
# 3. X 的逐值（向下取整）
# ---------------------------------------------------------------------------


def test_dujin_extra_draws_follow_floor_of_half_plus_one():
    """n = 0..5 ⇒ 多摸 1 / 1 / 2 / 2 / 3 / 3（用户 2026-12-04 的算例逐字）。"""
    equipment = [
        card_id
        for card_id in range(len(PACK.deck.cards))
        if PACK.deck.cards[card_id].type in {
            "qinggang_sword",
            "eight_diagrams",
            "chitu",
            "dilu",
        }
    ]
    state = _state(_seats(equip=tuple(equipment[:4])))
    expected = {0: 1, 1: 1, 2: 2, 3: 2, 4: 3}
    player = state.player(0)
    full = tuple(player.equip)
    for count, extra in expected.items():
        player.equip = full[:count]
        assert dujin_extra_draws(state, 0) == extra, (count, extra)
    # n = 5 是**公式行**（本仓身份场四槽，构造不出第五张；纯函数仍要算对）
    player.equip = (*full, full[0])
    assert dujin_extra_draws(state, 0) == 3


# ---------------------------------------------------------------------------
# 4–5. 端到端：一次摸完 / 放弃摸 2
# ---------------------------------------------------------------------------


def test_dujin_draws_three_cards_in_one_move_with_no_equipment():
    """0 件装备 ⇒ X = 0 ⇒ 多摸 1 张 ⇒ 一次搬 3 张（不是「摸 2 再摸 1」）。"""
    state = _state(_seats())
    engine, script = _run(state)

    assert script.dujin_queries == 1, "摸牌阶段问一次「是否发动」"
    assert _draw_sizes(engine) == [3], "多摸折进基础摸牌数 ⇒ 一次 card_move 3 张"
    assert len(state.player(0).hand) == 3


def test_declining_dujin_leaves_the_draw_at_two():
    """答放弃 ⇒ 本阶段按额定 2 张摸（「可以」必含放弃）。"""
    state = _state(_seats())
    engine, script = _run(state, activate=False)

    assert script.dujin_queries == 1
    assert _draw_sizes(engine) == [2]
    assert len(state.player(0).hand) == 2


def test_dujin_with_two_equipment_draws_four_in_one_move():
    """2 件装备 ⇒ X = 1 ⇒ 多摸 2 张 ⇒ 一次搬 4 张。"""
    equipment = cards_of_type(PACK, "eight_diagrams") + cards_of_type(PACK, "chitu")
    assert len(equipment) >= 2
    state = _state(_seats(equip=tuple(equipment[:2])))
    engine, _ = _run(state)

    assert _draw_sizes(engine) == [4]
    assert len(state.player(0).hand) == 4


def test_dujin_with_three_equipment_draws_four_too():
    """3 件装备 ⇒ X = ⌊3/2⌋ = 1 ⇒ 多摸 2 张（向下取整的判别点：向上会是 3）。"""
    equipment = (
        cards_of_type(PACK, "eight_diagrams")
        + cards_of_type(PACK, "chitu")
        + cards_of_type(PACK, "dilu")
    )
    state = _state(_seats(equip=tuple(equipment[:3])))
    engine, _ = _run(state)

    assert _draw_sizes(engine) == [4], "向下取整 ⇒ 3 件装备与 2 件装备同为多摸 2"


# ---------------------------------------------------------------------------
# 6. 兵粮寸断跳过摸牌阶段 ⇒ 连「是否发动」都不问
# ---------------------------------------------------------------------------


def test_dujin_is_never_asked_when_the_draw_phase_is_skipped():
    """【兵粮寸断】判定非梅花 ⇒ 跳过摸牌阶段，``PHASE_DRAW`` 整段不执行。"""
    shortage = cards_of_type(PACK_160, "supply_shortage")[0]
    spade = next(
        index
        for index, card in enumerate(PACK_160.deck.cards)
        if card.suit is not None
        and card.suit.value == "spade"
        and index != shortage
    )
    seats = [SeatSpec(hero=LINGCAO, hp=4, hp_max=4, judge=(shortage,))]
    seats.append(SeatSpec())
    used = {shortage, spade}
    deck = tuple(
        [spade] + [index for index in range(len(PACK_160.deck.cards)) if index not in used]
    )
    state = build_state(
        pack=PACK_160,
        seats=seats,
        deck=deck,
        turn_seat=0,
        phase=Phase.JUDGE,
    )
    engine = Engine.from_state(state, seed=7)
    script = _Script(activate=True)
    players = [script] + [_DeclineAll() for _ in range(len(state.players) - 1)]
    _drive(engine, players, lambda e: _play_idle(e, 0))

    assert script.activation_queries == 0, "跳过摸牌阶段 ⇒ 这一问整段不存在"
    assert _draw_sizes(engine) == [], "一张都不摸"
    assert len(state.player(0).hand) == 0


# ---------------------------------------------------------------------------
# 7. 条件自校：不是我的摸牌阶段 ⇒ 不问
# ---------------------------------------------------------------------------


def test_dujin_condition_only_holds_for_its_own_draw_phase():
    """``source`` 不是持有者 ⇒ 条件为假（不替别人摸牌）。"""
    from sgs.skills.hero_xiuli import _dujin_condition

    class _Host:
        pass

    class _Frame:
        def __init__(self, data: dict[str, Any]) -> None:
            self.data = data

    from sgs.skills.catalog import MATCH_OWNER_KEY

    assert _dujin_condition(
        _Host(), _Frame({MATCH_OWNER_KEY: 0, "source": 0})
    ) is True
    assert _dujin_condition(
        _Host(), _Frame({MATCH_OWNER_KEY: 0, "source": 1})
    ) is False
    assert _dujin_condition(_Host(), _Frame({"source": 0})) is False


# ===========================================================================
# 票 02：孙茹【影箭】【释衅】（xiuli-qiankun-1 票 02；用户 2026-12-04 签）
# ===========================================================================

SUNRU = "sunru"
YINGJIAN = hero_skill_id(SUNRU, "yingjian")
SHIXIN = hero_skill_id(SUNRU, "shixin")


class _YingjianScript:
    """座位 0（孙茹）的脚本：可指定"发动 / 放弃【影箭】"与"选哪个座位"，其余最小合法应答。"""

    def __init__(self, *, activate: bool = True, target: int | None = None) -> None:
        self.activate = activate
        self.target = target
        self.yingjian_queries = 0
        self.seat_queries = 0

    def respond(self, query: Any) -> Any:
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == YINGJIAN:
                    self.yingjian_queries += 1
                    if self.activate:
                        return action
                    break
            return _pass(query)
        if query.kind == QueryKind.SELECT_OPTION:
            self.seat_queries += 1
            options = [str(a.choice) for a in query.legal_actions if hasattr(a, "choice")]
            wanted = f"seat:{self.target}" if self.target is not None else None
            for option in options:
                if wanted is None or option == wanted:
                    for action in query.legal_actions:
                        if getattr(action, "choice", None) == option:
                            return action
            raise AssertionError(f"座位面里没有 {wanted}：{options}")
        if query.kind == QueryKind.PLAY_PHASE:
            return _end_phase(query)
        return _pass(query)


def _sunru_seats(*, others: int = 1, equip: tuple[int, ...] = (), hand: tuple[int, ...] = ()) -> list[SeatSpec]:
    seats = [SeatSpec(hero=SUNRU, hp=3, hp_max=3, equip=equip, hand=hand)]
    seats.extend(SeatSpec() for _ in range(others))
    return seats


def _run_sunru(
    state: GameState, *, activate: bool = True, target: int | None = None
) -> tuple[Engine, _YingjianScript]:
    engine = Engine.from_state(state, seed=7)
    script = _YingjianScript(activate=activate, target=target)
    players = [script] + [_DeclineAll() for _ in range(len(state.players) - 1)]
    _drive(engine, players, lambda e: _play_idle(e, 0))
    return engine, script


def test_sunru_is_in_the_xiuli_table_with_yingjian_and_shixin():
    """``xiuli`` 表里一条孙茹：吴 / 女 / 3 体力 / 真名孙茹；两条技能都在 CATALOG 里。"""
    table = load_heroes("xiuli")
    heroes = [hero for hero in table.heroes if hero.id == SUNRU]
    assert len(heroes) == 1
    hero = heroes[0]
    assert hero.true_name == "孙茹"
    assert hero.kingdom.value == "wu"
    assert hero.gender.value == "female"
    assert hero.hp_max == 3
    assert [skill.name for skill in hero.skills] == ["影箭", "释衅"]
    assert YINGJIAN in CATALOG and SHIXIN in CATALOG


def test_yingjian_is_a_triggered_skill_with_one_seat_step_on_the_prepare_phase():
    """`PHASE_PREPARE` 钩子 + **一步**座位流水线；非锁定 ⇒ 要问（形态 = 触发技能）。"""
    definition = CATALOG[YINGJIAN]
    assert definition.locked is False
    assert len(definition.hooks) == 1
    hook = definition.hooks[0]
    assert hook.timing is Timing.PHASE_PREPARE
    assert hook.flow is not None and len(hook.flow.steps) == 1
    step = hook.flow.steps[0]
    assert step.key == "seat" and step.lo == 1 and step.hi == 1
    assert step.optional is False, "发动之后必须选一个目标（可放弃的那一侧在发动问）"


def test_yingjian_offers_every_legal_seat_regardless_of_distance():
    """目标池 = 全体其他存活角色（距离整条豁免）。"""
    from sgs.skills.hero_xiuli import yingjian_targets

    state = _state(_sunru_seats(others=2))
    assert yingjian_targets(state, 0) == (1, 2)


def test_yingjian_does_not_revive_a_seat_that_cannot_be_targeted():
    """【空城】类"不能成为目标"照常剔除（距离豁免不等于合法性放宽）。"""
    from sgs.skills.hero_xiuli import yingjian_targets

    seats = [
        SeatSpec(hero=SUNRU, hp=3, hp_max=3),
        SeatSpec(hero="zhugeliang", hp=3, hp_max=3),  # 空城：没有手牌时不能成为目标
        SeatSpec(),
    ]
    state = _state(seats)
    state.player(1).hand = []
    assert yingjian_targets(state, 0) == (2,), "空城的座位不进池"


def test_yingjian_uses_a_pure_virtual_slash_and_hits_the_target():
    """端到端：准备阶段发动 ⇒ 目标挨 1 点（普通【杀】），孙茹自己没受伤。"""
    state = _state(_sunru_seats(others=1))
    engine, script = _run_sunru(state, target=1)

    assert script.yingjian_queries == 1, "准备阶段问一次「是否发动」"
    assert script.seat_queries == 1, "发动后问一次目标"
    assert state.player(1).hp == 3, "没人出【闪】⇒ 目标挨 1 点"
    assert state.player(0).hp == 3
    # 这一次真的"使用"了：USE 帧与 USE_ON_USE 都落记录（目标挨的那 1 点就是它造成的）
    from support import ran_timing

    assert ran_timing(engine, Timing.USE_ON_USE), "影箭要真的发起一次使用"
    # 产物的牌面 = **纯虚拟普通【杀】**（无来源实体牌、无花色 / 点数 / 颜色、无属性）
    from sgs.skills.virtual import pure_virtual_card

    product = pure_virtual_card(state, "slash")
    assert product.type == "slash", "普通【杀】，不是火 / 雷"
    assert product.is_virtual is True and product.virtual_sources == ()
    assert product.suit is None and product.rank is None and product.color is None


def test_yingjian_does_not_consume_the_play_phase_slash_quota():
    """准备阶段的这张【杀】**不占**出牌阶段的使用次数（`counts=False`）。"""
    state = _state(_sunru_seats(others=1))
    _engine, _script = _run_sunru(state, target=1)

    assert state.player(0).card_use_counts.get("slash", 0) == 0, (
        "准备阶段的【杀】不计入出牌阶段的「每回合限一次」"
    )


def test_yingjian_is_not_offered_without_a_legal_target():
    """场上只有自己（没有其他存活角色）⇒ 连「是否发动」都不问。"""
    seats = [SeatSpec(hero=SUNRU, hp=3, hp_max=3), SeatSpec(alive=False)]
    state = _state(seats)
    engine, script = _run_sunru(state)

    assert script.yingjian_queries == 0
    assert script.seat_queries == 0


def test_declining_yingjian_uses_no_card():
    """答放弃 ⇒ 一张虚拟【杀】都不发生（目标不掉血）。"""
    state = _state(_sunru_seats(others=1))
    _engine, script = _run_sunru(state, activate=False)

    assert script.yingjian_queries == 1
    assert script.seat_queries == 0, "放弃之后不该再问目标"
    assert state.player(1).hp == 4


# ---------------------------------------------------------------------------
# 释衅：锁定技 + 伤害时防止
# ---------------------------------------------------------------------------


def test_shixin_is_locked_and_hooked_on_take_damage():
    """锁定技 ⇒ 不问；钩子挂「受到伤害时」，且带播报（墨字 + 语音的锚）。"""
    definition = CATALOG[SHIXIN]
    assert definition.locked is True
    assert len(definition.hooks) == 1
    hook = definition.hooks[0]
    assert hook.timing is Timing.DAMAGE_TAKE
    assert hook.forced is True
    assert hook.announce is True, "用户 2026-12-04 裁定：防止时也要播报（墨字 + 语音）"
    assert hook.handler is not None, "锁定技的强制段是 handler，不需要流水线"


def _damage_engine(
    *, seats: list[SeatSpec], amount: int = 1, nature: Any, target: int = 0
) -> Engine:
    """压一条人为的 ``DAMAGE`` 子帧（与引擎在【杀】命中时压的形状同源）。"""
    from sgs.data import RuleConfig

    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK),
        turn_seat=0,
        rule_config=RuleConfig(player_count=len(seats)),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 1,
            "targets": (target,),
            "card": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": target,
            "channel": None,
            "nature": nature,
            "chain": False,
            "amount": amount,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    return engine


def _run_damage(engine: Engine) -> Engine:
    from support import PassPlayer, ran_timing, run_queries

    return run_queries(
        engine,
        [PassPlayer() for _ in range(len(engine.state.players))],
        lambda e: ran_timing(e, Timing.DAMAGE_END),
    )


def test_shixin_prevents_fire_damage_only():
    """火焰 ⇒ 不扣血；普通 / 雷电 ⇒ 照常扣血。"""
    from sgs.effects import DamageNature

    for nature, expected in (
        (DamageNature.FIRE, 3),
        (DamageNature.NORMAL, 2),
        (DamageNature.THUNDER, 2),
    ):
        engine = _damage_engine(
            seats=[SeatSpec(hero=SUNRU, hp=3, hp_max=3), SeatSpec()], nature=nature
        )
        _run_damage(engine)
        assert engine.state.player(0).hp == expected, nature


def test_shixin_prevents_a_two_point_fire_damage_event_once():
    """一次 2 点火焰伤害整段被防止（不是只减 1 点）。"""
    from sgs.effects import DamageNature

    engine = _damage_engine(
        seats=[SeatSpec(hero=SUNRU, hp=3, hp_max=3), SeatSpec()],
        amount=2,
        nature=DamageNature.FIRE,
    )
    _run_damage(engine)
    assert engine.state.player(0).hp == 3


def test_shixin_does_not_record_damage_taken_or_dispatch_after_take():
    """被防止的伤害**不算**受到过伤害（`damage_taken_ever` 不动）。"""
    from sgs.effects import DamageNature

    engine = _damage_engine(
        seats=[SeatSpec(hero=SUNRU, hp=3, hp_max=3), SeatSpec()], nature=DamageNature.FIRE
    )
    _run_damage(engine)
    assert engine.state.player(0).damage_taken_ever == 0
    assert engine.state.player(0).hp == 3
    # 时机记录照落一条（引擎既有形态），但**不扣血**：没有 hp_change / 没有 damage delta
    from support import ran_timing

    assert ran_timing(engine, Timing.DAMAGE_TAKE), "防止发生在「受到伤害时」"
    assert not any(
        getattr(record, "delta_type", None) == "hp_change" for record in engine.records
    ), "被防止的伤害不写体力"
    assert not any(
        getattr(record, "delta_type", None) == "damage" for record in engine.records
    ), "被防止的伤害不落 damage delta"


def test_shixin_prevented_fire_damage_leaves_the_target_chained():
    """D1 裁定 A：不重置横置（也不传导）——防止后目标仍横置。"""
    from sgs.effects import DamageNature

    seats = [SeatSpec(hero=SUNRU, hp=3, hp_max=3, chained=True), SeatSpec()]
    engine = _damage_engine(seats=seats, nature=DamageNature.FIRE)
    _run_damage(engine)

    assert engine.state.player(0).chained is True, "被防止 ⇒ 视为没受到伤害 ⇒ 不重置横置"


def test_shixin_prevents_the_vine_armor_boosted_fire_damage():
    """藤甲（受到火焰伤害 +1）也整段被防止：数值链不再求值。"""
    from sgs.data import RuleConfig
    from support import PassPlayer, ran_timing, run_queries

    armor = cards_of_type(PACK_160, "vine_armor")[0]
    state = build_state(
        pack=PACK_160,
        seats=[SeatSpec(hero=SUNRU, hp=3, hp_max=3, equip=(armor,)), SeatSpec()],
        deck=deck_excluding(PACK_160, armor),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    from sgs.effects import DamageNature

    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 1,
            "targets": (0,),
            "card": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 0,
            "channel": None,
            "nature": DamageNature.FIRE,
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    run_queries(engine, [PassPlayer(), PassPlayer()], lambda e: ran_timing(e, Timing.DAMAGE_END))
    assert engine.state.player(0).hp == 3, "藤甲 +1 也被整段防止"


# ===========================================================================
# 票 03：留赞【奋音】（xiuli-qiankun-1 票 03；用户 2026-12-04 签 R3 / R4）
# ===========================================================================

LIUZAN = "liuzan"
FENYIN = hero_skill_id(LIUZAN, "fenyin")


class _UseCards:
    """座位 0（留赞）的脚本：依次使用给定 ``card_id`` 的牌，然后结束出牌阶段。

    牌面按**构造局面的数据表**取（与 `tests/test_hero_sp8.py` 的 Script 同一手法：
    ``UseCard`` 要的是 ``CardRef``，而公开视图里看不到自己的手牌）。
    """

    def __init__(
        self, cards: tuple[int, ...], state: GameState, *, activate: bool = True
    ) -> None:
        self.cards = list(cards)
        self.state = state
        self.activate = activate
        self.fenyin_queries = 0

    def respond(self, query: Any) -> Any:
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == FENYIN:
                    self.fenyin_queries += 1
                    if self.activate:
                        return action
                    break
            return _pass(query)
        if query.kind == QueryKind.PLAY_PHASE and self.cards:
            card_id = self.cards.pop(0)
            return UseCard(
                card=self.state.card(card_id), targets=(0,), answers_seq=query.seq
            )
        if query.kind == QueryKind.PLAY_PHASE:
            return _end_phase(query)
        return _pass(query)


def _liuzan_state(cards: tuple[int, ...]) -> GameState:
    seats = [SeatSpec(hero=LIUZAN, hp=4, hp_max=4, hand=cards), SeatSpec()]
    return _state(seats, phase=Phase.PLAY)


def _run_liuzan(
    cards: tuple[int, ...], *, activate: bool = True
) -> tuple[Engine, _UseCards, GameState]:
    state = _liuzan_state(cards)
    engine = Engine.from_state(state, seed=7)
    script = _UseCards(cards, state, activate=activate)
    players = [script] + [_DeclineAll() for _ in range(len(state.players) - 1)]
    _drive(engine, players, lambda e: e.finished or _play_idle(e, 0) and not script.cards)
    return engine, script, state


def test_liuzan_is_in_the_xiuli_table_with_fenyin():
    """``xiuli`` 表里一条留赞：吴 / 男 / 4 体力 / 真名留赞；唯一技能【奋音】且进 CATALOG。"""
    table = load_heroes("xiuli")
    heroes = [hero for hero in table.heroes if hero.id == LIUZAN]
    assert len(heroes) == 1
    hero = heroes[0]
    assert hero.true_name == "留赞"
    assert hero.kingdom.value == "wu"
    assert hero.gender.value == "male"
    assert hero.hp_max == 4
    assert [skill.name for skill in hero.skills] == ["奋音"]
    assert FENYIN in CATALOG


def test_fenyin_is_a_zero_step_flow_with_two_bookkeeping_hooks_and_a_badge():
    """形状：`USE_ON_USE` 零步流水线 + 两条簿记钩子 + 座位标签（`BadgeKind.WINDOW`）。"""
    from sgs.skills import BadgeKind
    from sgs.timing import Timing as T

    definition = CATALOG[FENYIN]
    assert definition.locked is False
    assert definition.badge is BadgeKind.WINDOW
    timings = [(hook.timing, hook.bookkeeping, hook.forced) for hook in definition.hooks]
    assert (T.TURN_START, True, True) in timings, "自己的回合开始要清记录（簿记段）"
    assert (T.USE_ON_USE, True, True) in timings, "每一次使用要记颜色（簿记段）"
    optional = [hook for hook in definition.hooks if not hook.forced]
    assert len(optional) == 1 and optional[0].timing is T.USE_ON_USE
    assert optional[0].flow is not None and optional[0].flow.steps == ()


def test_fenyin_draws_when_the_colour_differs():
    """红 → 黑：第二张问一次并摸一张；记录跟到黑。"""
    red = cards_of_type(PACK, "chitu")[0]  # ♥5
    black = cards_of_type(PACK, "eight_diagrams")[0]  # ♠2
    from sgs.skills.hero_xiuli import fenyin_record

    engine, script, state = _run_liuzan((red, black))

    assert script.fenyin_queries == 1, "只有第二张（颜色不同）该问"
    assert fenyin_record(state, 0) == "black"


def test_fenyin_is_silent_when_the_colours_match():
    """红 → 红：颜色相同 ⇒ 一次都不问。"""
    red_one = cards_of_type(PACK, "chitu")[0]  # ♥5
    red_two = cards_of_type(PACK, "zhuahuang_feidian")[0]  # ♥13
    _engine, script, _state_ = _run_liuzan((red_one, red_two))

    assert script.fenyin_queries == 0


def test_fenyin_is_silent_on_the_first_card_of_the_turn():
    """本回合第一张牌没有"上一张" ⇒ 不问。"""
    red = cards_of_type(PACK, "chitu")[0]
    _engine, script, _state_ = _run_liuzan((red,))

    assert script.fenyin_queries == 0


def test_fenyin_records_the_colour_even_when_the_player_declines():
    """放弃发动也要覆盖记录：红 → 黑（放弃）→ 红 ⇒ 第三张仍该问（比的是黑）。"""
    red = cards_of_type(PACK, "chitu")[0]
    black = cards_of_type(PACK, "eight_diagrams")[0]
    red_again = cards_of_type(PACK, "zhuahuang_feidian")[0]
    from sgs.skills.hero_xiuli import fenyin_record

    _engine, script, state = _run_liuzan((red, black, red_again), activate=False)

    assert script.fenyin_queries == 2, "第二、第三张都比出了「颜色不同」（记录跟着走）"
    assert fenyin_record(state, 0) == "red"


def test_fenyin_treats_colourless_as_a_third_value():
    """R3 = 值语义：**无色与红、黑各不相同**；两张都无色 = 相同；没有记录 ⇒ 不成立。"""
    from sgs.skills.catalog import MATCH_OWNER_KEY
    from sgs.skills.hero_xiuli import (
        _FENYIN_COLORLESS,
        _FENYIN_RED,
        _FENYIN_UNSET,
        _fenyin_condition,
        _write_fenyin_code,
    )
    from sgs.skills.virtual import pure_virtual_card

    class _Frame:
        def __init__(self, data: dict[str, Any]) -> None:
            self.data = data

    class _Host:
        def __init__(self, state: GameState) -> None:
            self.state = state

    state = _state([SeatSpec(hero=LIUZAN, hp=4, hp_max=4), SeatSpec()], phase=Phase.PLAY)
    state.turn_seat = 0
    host = _Host(state)
    colourless = pure_virtual_card(state, "slash")  # 纯虚拟牌：无花色 / 点数 / 颜色
    assert colourless.color is None
    red_card = next(
        state.card(i) for i, c in enumerate(PACK.deck.cards) if c.suit and c.suit.value == "heart"
    )
    black_card = next(
        state.card(i) for i, c in enumerate(PACK.deck.cards) if c.suit and c.suit.value == "spade"
    )

    def check(record: int, card: Any) -> bool:
        _write_fenyin_code(state, 0, record)
        return _fenyin_condition(
            host, _Frame({"card": card, MATCH_OWNER_KEY: 0, "source": 0})
        )

    verdict = {
        "无色后红": check(_FENYIN_COLORLESS, red_card),
        "红后无色": check(_FENYIN_RED, colourless),
        "无色后无色": check(_FENYIN_COLORLESS, colourless),
        "无记录后红": check(_FENYIN_UNSET, red_card),
        "红后黑": check(_FENYIN_RED, black_card),
    }
    assert verdict == {
        "无色后红": True,
        "红后无色": True,
        "无色后无色": False,
        "无记录后红": False,
        "红后黑": True,
    }, verdict


def test_fenyin_does_not_fire_in_another_seats_turn():
    """「回合内」= 自己的回合：别人的回合里使用牌不触发、也不记录。"""
    from sgs.skills.catalog import MATCH_OWNER_KEY
    from sgs.skills.hero_xiuli import _fenyin_condition, _fenyin_in_scope, _write_fenyin_code

    class _Frame:
        def __init__(self, data: dict[str, Any]) -> None:
            self.data = data

    class _Host:
        def __init__(self, state: GameState) -> None:
            self.state = state

    state = _state([SeatSpec(hero=LIUZAN, hp=4, hp_max=4), SeatSpec()], phase=Phase.PLAY)
    state.turn_seat = 1  # 别人的回合
    host = _Host(state)
    red_id = next(i for i, c in enumerate(PACK.deck.cards) if c.suit and c.suit.value == "heart")
    _write_fenyin_code(state, 0, 1)  # 记录是红
    black_id = next(i for i, c in enumerate(PACK.deck.cards) if c.suit and c.suit.value == "spade")
    frame = _Frame({"card": state.card(black_id), MATCH_OWNER_KEY: 0, "source": 0})

    assert _fenyin_in_scope(host, frame) is False
    assert _fenyin_condition(host, frame) is False


def test_fenyin_badge_shows_the_four_labels_only_in_its_own_turn():
    """座位标签：无 / 红色 / 黑色 / 无色 四档；**别人的回合里不画**。"""
    from sgs.skills.hero_xiuli import (
        _FENYIN_COLORLESS,
        _FENYIN_RED,
        _FENYIN_UNSET,
        _write_fenyin_code,
    )
    from sgs_web.projection import seat_hero_tags

    state = _state([SeatSpec(hero=LIUZAN, hp=4, hp_max=4), SeatSpec()], phase=Phase.PLAY)
    state.turn_seat = 0

    def tag() -> dict[str, Any] | None:
        for entry in seat_hero_tags(state, 0):
            if entry.get("tag") == "fenyin":
                return entry
        return None

    _write_fenyin_code(state, 0, _FENYIN_UNSET)
    assert tag()["label"] == "奋音：无"
    _write_fenyin_code(state, 0, _FENYIN_RED)
    red_tag = tag()
    assert red_tag["label"] == "奋音：红色"
    assert red_tag["parts"] == [
        {"text": "奋音："},
        {"text": "红色", "tone": "red"},
    ], "parts 的拼接必须等于 label"
    _write_fenyin_code(state, 0, _FENYIN_COLORLESS)
    assert tag()["label"] == "奋音：无色"

    state.turn_seat = 1
    assert tag() is None, "别人的回合里这一格不属于他 ⇒ 不画"

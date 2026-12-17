"""一将成名-2015·曹叡【恢拓】【明鉴】【兴衰】（yijiang-2015-caorui 票 01；用户 2026-12-16 签）。

牌面（OL 现行文本 = 用户素材 ``一将成名-2015/曹叡/技能.txt`` L11–L18 逐字）：

    恢拓　当你受到伤害后，你可以令一名角色进行一次判定，若结果为：红色，其回复1点体力；
         黑色，其摸X张牌（X为此次伤害的伤害值）。
    明鉴　出牌阶段限一次，你可以将所有手牌交给一名其他角色，然后该角色的下个回合：
         手牌上限+1、出牌阶段内使用“杀”的次数上限+1。
    兴衰　主公技，限定技，当你进入濒死状态时，你可以令其他魏势力角色依次选择是否令你
         回复1点体力。选择是的角色在此次濒死结算结束后受到1点伤害。

钉住的合同（逐条对应票面 §0.2 的签）：

1. **数据面**：``heroes.yijiang_2015.json`` 一条曹叡（魏 / 男 / 3 体力 / 真名曹叡）；
   【兴衰】= ``skill_type = LIMITED`` ∧ ``lord_skill = True``（正交位，Q1）；
2. **形状**：恢拓 = ``DAMAGE_AFTER_TAKE`` 钩子 + 一步选座（触发技能）；明鉴 = A 族 +
   一步选座（主动技能、翻预发动）；兴衰 = ``NEAR_DEATH_ENTER`` 钩子 + 零步流水线；
   两条 ``carrier = MARKER`` 的标记自身效果（明鉴的下个回合加成 / 兴衰的延时段）；
3. **恢拓**：一次伤害事件只触发一次（多点也是整次，X = 最终伤害值）；红回 1 点 / 黑摸 X 张；
   只有**自己**受伤才触发；判定被终止 ⇒ 两段都不结算；
4. **明鉴**：没有手牌 / 没有其他存活角色 ⇒ 不产出候选（Q6）；交给的是**全部手牌**；
   增益只在**目标的下个回合**生效、到那个回合结束；可叠加（Q8）；
5. **兴衰**：只在该局**主公**的武将牌上出现（身份门控）；没有其他魏势力角色 ⇒ 不产出候选
   （Q4）；按「从当前回合角色起逆时针」逐座询问；**全部问完**再一次回复 N 点（Q2 / Q3）；
   答「是」者在**此次濒死结算结束后**各受 1 点**无来源**伤害（Q5）；限定技整局一次。
"""

from __future__ import annotations

from typing import Any

from sgs.data import (
    Color,
    Identity,
    Kingdom,
    RuleConfig,
    color_of_suit,
    hero_skill_id,
    load_content_pack,
    load_heroes,
)
from sgs.effects import check_count, hand_limit
from sgs.engine import Engine
from sgs.skills import (
    CATALOG,
    HUITUO,
    MINGJIAN,
    MINGJIAN_MARK,
    MINGJIAN_MARK_EFFECT,
    XINGSHUAI,
    XINGSHUAI_MARK,
    XINGSHUAI_MARK_EFFECT,
    limited_skill_used,
    resolve_instances,
)
from sgs.state import (
    ActivateSkill,
    FrameKind,
    Pass,
    Phase,
    QueryKind,
    SelectOption,
)
from sgs.timing import Timing

from support import SeatSpec, build_state, cards_of_type, deck_excluding, ran_timing, run_queries

PACK = load_content_pack(deck_profile="standard_108")

CAORUI = "caorui"
assert hero_skill_id(CAORUI, "huituo") == HUITUO
assert hero_skill_id(CAORUI, "mingjian") == MINGJIAN
assert hero_skill_id(CAORUI, "xingshuai") == XINGSHUAI


# ---------------------------------------------------------------------------
# 公共垫片
# ---------------------------------------------------------------------------


def _ids(type_name: str, count: int = 1) -> tuple[int, ...]:
    return tuple(cards_of_type(PACK, type_name)[:count])


def _first_pass(query: Any) -> Any:
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    return query.legal_actions[0]


def _judge_card(color: Color) -> int:
    """牌堆里第一张指定颜色（红 / 黑）的牌：拿它当牌堆顶的判定牌。"""
    return next(
        card_id
        for card_id, card in enumerate(PACK.deck.cards)
        if color_of_suit(card.suit) is color
    )


def _push_damage(engine: Engine, *, source: int | None, target: int, amount: int = 1) -> None:
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": source,
            "targets": (target,),
            "card": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": target,
            "channel": None,
            "nature": None,
            "chain": False,
            "amount": amount,
        },
        timing=Timing.DAMAGE_DEAL,
    )


# ---------------------------------------------------------------------------
# 1. 数据面 / 形状
# ---------------------------------------------------------------------------


def test_caorui_is_in_the_yijiang_2015_table_with_three_skills() -> None:
    table = load_heroes("yijiang_2015")
    heroes = [hero for hero in table.heroes if hero.id == CAORUI]
    assert len(heroes) == 1
    hero = heroes[0]
    assert hero.name == "曹叡"
    assert hero.true_name == "曹叡"
    assert hero.kingdom.value == "wei"
    assert hero.gender.value == "male"
    assert hero.hp_max == 3
    assert hero.version == "yijiang-2015"
    assert [skill.id for skill in hero.skills] == ["huituo", "mingjian", "xingshuai"]
    assert [skill.name for skill in hero.skills] == ["恢拓", "明鉴", "兴衰"]
    assert [skill.skill_type.value for skill in hero.skills] == [
        "NORMAL",
        "NORMAL",
        "LIMITED",
    ]
    assert [skill.lord_skill for skill in hero.skills] == [False, False, True]
    for skill_id in (
        HUITUO,
        MINGJIAN,
        XINGSHUAI,
        MINGJIAN_MARK_EFFECT,
        XINGSHUAI_MARK_EFFECT,
    ):
        assert skill_id in CATALOG


def test_huituo_is_a_damage_after_hook_with_a_seat_step() -> None:
    from sgs.skills import flow_for

    definition = CATALOG[HUITUO]
    assert definition.locked is False
    assert len(definition.hooks) == 1
    hook = definition.hooks[0]
    assert hook.timing is Timing.DAMAGE_AFTER_TAKE
    assert hook.per_point is False, "没有「1 点」限定词 ⇒ 逐事件一次"
    assert hook.flow is not None
    assert tuple(step.key for step in hook.flow.steps) == ("seat",)
    assert flow_for(HUITUO) is hook.flow


def test_mingjian_is_a_preactivated_seat_flow() -> None:
    from sgs.skills import flow_for

    definition = CATALOG[MINGJIAN]
    assert definition.preactivated is True
    assert definition.hooks == ()
    flow = flow_for(MINGJIAN)
    assert flow is not None
    assert tuple(step.key for step in flow.steps) == ("seat",)


def test_xingshuai_is_a_lord_limited_near_death_skill() -> None:
    from sgs.skills import flow_for

    definition = CATALOG[XINGSHUAI]
    assert definition.skill_type.value == "LIMITED", "限定技（整局一次）"
    assert definition.lord_skill is True, "正交的主公技位（Q1）"
    assert len(definition.hooks) == 1
    hook = definition.hooks[0]
    assert hook.timing is Timing.NEAR_DEATH_ENTER
    assert hook.flow is not None
    assert hook.flow.steps == (), "零步流水线：逐座询问住 effect"
    assert flow_for(XINGSHUAI) is hook.flow


def test_the_two_mark_effects_are_marker_carried_definitions() -> None:
    for skill_id in (MINGJIAN_MARK_EFFECT, XINGSHUAI_MARK_EFFECT):
        definition = CATALOG[skill_id]
        assert definition.carrier.value == "MARKER"
        assert definition.hooks, "标记自身效果都靠强制钩子"

    mingjian_mark = CATALOG[MINGJIAN_MARK_EFFECT]
    assert {m.point.name for m in mingjian_mark.modifiers} == {
        "COUNT_LIMIT",
        "HAND_LIMIT_REPLACE",
    }
    assert mingjian_mark.hooks[0].timing is Timing.TURN_END
    xingshuai_mark = CATALOG[XINGSHUAI_MARK_EFFECT]
    assert xingshuai_mark.hooks[0].timing is Timing.NEAR_DEATH_AFTER
    assert xingshuai_mark.hooks[0].forced is True


def test_xingshuai_exists_only_on_a_lord_hero_card() -> None:
    """主公技的身份门控（`_identity_gates_out`）：非主公的武将牌上没有【兴衰】。"""
    lord = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=CAORUI, identity=Identity.LORD)]
        + [SeatSpec(identity=Identity.REBEL) for _ in range(2)],
    )
    ids = {instance.skill_id for instance in resolve_instances(lord) if instance.owner == 0}
    assert XINGSHUAI in ids

    rebel = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=CAORUI, identity=Identity.REBEL)]
        + [SeatSpec(identity=Identity.LORD) for _ in range(2)],
    )
    ids = {
        instance.skill_id for instance in resolve_instances(rebel) if instance.owner == 0
    }
    assert XINGSHUAI not in ids, "武将牌上的主公技，非主公不产出实例"
    assert HUITUO in ids and MINGJIAN in ids


# ---------------------------------------------------------------------------
# 2. 恢拓：受伤后选一名角色判定 → 红 / 黑
# ---------------------------------------------------------------------------


class _HuituoOwner:
    """座位 0（曹叡）的应答：接受【恢拓】、座位步选 ``seat``。"""

    def __init__(self, seat: int = 1) -> None:
        self.seat = seat
        self.activations = 0
        self.seat_queries: list[Any] = []

    def respond(self, query: Any) -> Any:
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "SKILL_ACTIVATION":
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == HUITUO:
                    self.activations += 1
                    return ActivateSkill(skill_id=HUITUO, answers_seq=query.seq)
        if kind == "SELECT_OPTION" and str(getattr(query, "skill_id", "") or "").endswith(
            "huituo:seat"
        ):
            self.seat_queries.append(query)
            for action in query.legal_actions:
                if (
                    isinstance(action, SelectOption)
                    and action.choice == f"seat:{self.seat}"
                ):
                    return action
        return _first_pass(query)


def _huituo_state(*, top: int, other_hp: int = 2, other_hand: tuple[int, ...] = ()) -> Any:
    used = {top, *other_hand}
    rest = deck_excluding(PACK, *used)
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=CAORUI, hp=3, hp_max=3),
            SeatSpec(hp=other_hp, hp_max=3, hand=other_hand),
        ],
        deck=(top, *rest),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )


def _run_huituo(state: Any, *, amount: int = 1) -> tuple[Engine, _HuituoOwner]:
    engine = Engine.from_state(state, seed=1)
    owner = _HuituoOwner()
    _push_damage(engine, source=1, target=0, amount=amount)
    run_queries(
        engine,
        [owner, _PassOrFirst()],
        lambda current: current.finished
        or ran_timing(current, Timing.DAMAGE_END),
        limit=800,
    )
    return engine, owner


class _PassOrFirst:
    def respond(self, query: Any) -> Any:
        return _first_pass(query)


def test_huituo_red_heals_the_chosen_seat() -> None:
    red = _judge_card(Color.RED)
    state = _huituo_state(top=red, other_hp=2)
    engine, owner = _run_huituo(state)

    assert owner.activations == 1
    assert engine.state.player(1).hp == 3, "红 ⇒ 其回复 1 点体力（2 → 3）"
    assert owner.seat_queries, "座位步真的问了（选一名角色）"
    assert tuple(owner.seat_queries[0].options) == ("seat:0", "seat:1"), (
        "「一名角色」含自己"
    )


def test_huituo_black_draws_the_damage_amount() -> None:
    black = _judge_card(Color.BLACK)
    state = _huituo_state(top=black, other_hp=3, other_hand=())
    engine, owner = _run_huituo(state, amount=2)

    assert owner.activations == 1, "牌面没有「1 点」⇒ 一次伤害事件只触发一次"
    assert len(engine.state.player(1).hand) == 2, "黑 ⇒ 其摸 X 张（X = 此次伤害值 2）"


def test_huituo_is_not_offered_for_other_peoples_damage() -> None:
    """「当你受到伤害后」：挨打的不是持有者 ⇒ 连「是否发动」都不问。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=CAORUI, hp=3, hp_max=3),
            SeatSpec(hp=3, hp_max=3),
        ],
        deck=deck_excluding(PACK),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=1)
    seen: list[Any] = []

    class _Recorder:
        def respond(self, query: Any) -> Any:
            seen.append(query)
            return _first_pass(query)

    _push_damage(engine, source=0, target=1, amount=1)
    run_queries(
        engine,
        [_Recorder(), _PassOrFirst()],
        lambda current: current.finished or ran_timing(current, Timing.DAMAGE_END),
        limit=400,
    )
    assert not [
        query
        for query in seen
        if str(getattr(query.kind, "value", query.kind)) == "SKILL_ACTIVATION"
        and getattr(query, "skill_id", None) == HUITUO
    ], "别人受伤不该问【恢拓】"


def test_huituo_does_nothing_when_the_judgment_is_terminated() -> None:
    """判定被【讨乱】一类终止 ⇒ 红 / 黑两段都不结算。"""
    red = _judge_card(Color.RED)
    state = _huituo_state(top=red, other_hp=2)
    engine = Engine.from_state(state, seed=1)
    owner = _HuituoOwner()
    players = [owner, _PassOrFirst()]
    _push_damage(engine, source=1, target=0, amount=1)

    terminated = False
    for _ in range(20_000):
        if engine.pending is not None:
            engine.submit(players[engine.pending.actor].respond(engine.pending))
            continue
        stack = engine.stack.frames
        if (
            not terminated
            and stack
            and stack[-1].kind is FrameKind.JUDGE
            and stack[-1].data.get("skill_id") == HUITUO
        ):
            assert engine.terminate_judgment(stack[-1]) is True
            terminated = True
            continue
        if engine.finished or ran_timing(engine, Timing.DAMAGE_END):
            break
        engine._step()

    assert terminated, "前提：抓到了【恢拓】压出的那个判定帧"
    assert owner.activations, "「是否发动」照问（终止发生在判定阶段）"
    assert engine.state.player(1).hp == 2, "判定终止 ⇒ 红支不结算（仍是 2 血）"


# ---------------------------------------------------------------------------
# 3. 明鉴：交出全部手牌 → 目标的下个回合两条加成
# ---------------------------------------------------------------------------


def _mingjian_state(*, hand: tuple[int, ...], other_alive: bool = True) -> Any:
    seats = [
        SeatSpec(hero=CAORUI, hp=3, hp_max=3, hand=hand),
        SeatSpec(hero="sunquan", hp=3, hp_max=3),
    ]
    return build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, *hand),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=len(seats), first_seat=0),
    )


def _park_at_play_phase(engine: Engine, players: list[Any]) -> Engine:
    run_queries(
        engine,
        players,
        lambda current: current.pending is not None
        and current.pending.kind == QueryKind.PLAY_PHASE,
        limit=400,
    )
    return engine


def test_mingjian_is_not_offered_without_hand_cards() -> None:
    """Q6：明鉴**没有手牌就不能发动** ⇒ 连候选都不产出。"""
    from sgs.effects import legal_actions_for

    without = legal_actions_for(
        _mingjian_state(hand=()), 0, QueryKind.PLAY_PHASE, answers_seq=1
    )
    assert not [
        action
        for action in without
        if isinstance(action, ActivateSkill) and action.skill_id == MINGJIAN
    ], "没有手牌 ⇒ 不产出候选"

    dodge = _ids("dodge")[0]
    with_hand = legal_actions_for(
        _mingjian_state(hand=(dodge,)), 0, QueryKind.PLAY_PHASE, answers_seq=1
    )
    assert [
        action
        for action in with_hand
        if isinstance(action, ActivateSkill) and action.skill_id == MINGJIAN
    ], "有手牌 ⇒ 产出候选（对照）"


def test_mingjian_is_offered_with_a_hand_and_other_seats() -> None:
    dodge = _ids("dodge")[0]
    engine = Engine.from_state(_mingjian_state(hand=(dodge,)), seed=1)
    _park_at_play_phase(engine, [_PassOrFirst(), _PassOrFirst()])
    query = engine.pending
    assert query is not None
    assert MINGJIAN in (query.preactivations or {"": ()}), "有手牌 + 有其他角色 ⇒ 出现入口"


def test_mingjian_gives_the_whole_hand_and_marks_the_target() -> None:
    first = _ids("dodge")[0]
    second = _ids("peach")[0]
    engine = Engine.from_state(_mingjian_state(hand=(first, second)), seed=1)
    _park_at_play_phase(engine, [_PassOrFirst(), _PassOrFirst()])
    query = engine.pending
    assert query is not None and MINGJIAN in (query.preactivations or {})
    engine.submit(
        ActivateSkill(
            skill_id=MINGJIAN,
            picks=(),
            choices=("seat:1",),
            answers_seq=query.seq,
        )
    )
    run_queries(
        engine,
        [_PassOrFirst(), _PassOrFirst()],
        lambda current: any(
            marker.name == MINGJIAN_MARK for marker in current.state.player(1).markers
        ),
        limit=600,
    )

    state = engine.state
    assert state.player(0).hand == [], "交出的是**全部手牌**"
    assert set(state.player(1).hand) >= {first, second}, "手牌进了目标手里"
    markers = [marker for marker in state.player(1).markers if marker.name == MINGJIAN_MARK]
    assert len(markers) == 1 and markers[0].count == 1
    assert markers[0].effect == MINGJIAN_MARK_EFFECT


def test_mingjian_buff_only_works_in_the_targets_turn() -> None:
    """两条加成只在**目标的下个回合**生效（不是从给你牌那一刻就生效）。"""
    dodge = _ids("dodge")[0]
    slash = _ids("slash")[0]
    engine = Engine.from_state(_mingjian_state(hand=(dodge,)), seed=1)
    _park_at_play_phase(engine, [_PassOrFirst(), _PassOrFirst()])
    query = engine.pending
    assert query is not None
    engine.submit(
        ActivateSkill(
            skill_id=MINGJIAN, picks=(), choices=("seat:1",), answers_seq=query.seq
        )
    )
    run_queries(
        engine,
        [_PassOrFirst(), _PassOrFirst()],
        lambda current: any(
            marker.name == MINGJIAN_MARK for marker in current.state.player(1).markers
        ),
        limit=600,
    )
    state = engine.state
    base = hand_limit(state, state.player(1))
    assert state.turn_seat == 0
    assert hand_limit(state, state.player(1)) == base, "仍是曹叡的回合 ⇒ 不加"

    state.turn_seat = 1
    state.phase = Phase.PLAY
    assert hand_limit(state, state.player(1)) == base + 1, "目标的下个回合 ⇒ 手牌上限 +1"
    state.player(1).card_use_counts["slash"] = 1
    assert check_count(state, 1, state.card(slash)) is False, (
        "出牌阶段内使用【杀】的次数上限 +1（已用 1 张 ⇒ 还能再出）"
    )
    state.player(1).card_use_counts["slash"] = 2
    assert check_count(state, 1, state.card(slash)) is True, "上限是 2（已用 2 张 ⇒ 满了）"


def test_mingjian_buff_stacks_on_the_same_target() -> None:
    """Q8：多次明鉴**可叠加**（标记 count 累加 ⇒ 手牌上限按标记数加）。"""
    state = _mingjian_state(hand=())
    state.player(1).markers = ()
    engine = Engine.from_state(state, seed=1)
    engine.add_marker(
        None,
        1,
        name=MINGJIAN_MARK,
        source_seat=0,
        source_skill_id=MINGJIAN,
        effect=MINGJIAN_MARK_EFFECT,
        count=1,
    )
    engine.add_marker(
        None,
        1,
        name=MINGJIAN_MARK,
        source_seat=0,
        source_skill_id=MINGJIAN,
        effect=MINGJIAN_MARK_EFFECT,
        count=1,
    )
    engine.state.turn_seat = 1
    base = hand_limit(engine.state, engine.state.player(1))
    assert base == 3 + 2, "手牌上限 = 体力值 + 2（两次明鉴叠加）"


def test_mingjian_buff_expires_at_the_targets_turn_end() -> None:
    dodge = _ids("dodge")[0]
    engine = Engine.from_state(_mingjian_state(hand=(dodge,)), seed=1)
    _park_at_play_phase(engine, [_PassOrFirst(), _PassOrFirst()])
    query = engine.pending
    assert query is not None
    engine.submit(
        ActivateSkill(
            skill_id=MINGJIAN, picks=(), choices=("seat:1",), answers_seq=query.seq
        )
    )
    run_queries(
        engine,
        [_PassOrFirst(), _PassOrFirst()],
        lambda current: any(
            marker.name == MINGJIAN_MARK for marker in current.state.player(1).markers
        ),
        limit=600,
    )
    assert any(m.name == MINGJIAN_MARK for m in engine.state.player(1).markers)

    run_queries(
        engine,
        [_PassOrFirst(), _PassOrFirst()],
        lambda current: not any(
            marker.name == MINGJIAN_MARK for marker in current.state.player(1).markers
        ),
        limit=4000,
    )
    assert not engine.state.player(1).markers, "那个回合结束 ⇒ 标记被移去"


# ---------------------------------------------------------------------------
# 4. 兴衰：主公技 + 限定技 —— 进入濒死时逐座问「是否」，濒死结算结束后延时伤害
# ---------------------------------------------------------------------------


class _XingShuaiResponder:
    def __init__(self, *, yes: bool) -> None:
        self.yes = yes
        self.asks: list[Any] = []
        self.activations = 0

    def respond(self, query: Any) -> Any:
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "SKILL_ACTIVATION":
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == XINGSHUAI:
                    self.activations += 1
                    return ActivateSkill(skill_id=XINGSHUAI, answers_seq=query.seq)
        if kind == "SELECT_OPTION" and ":ask:" in str(getattr(query, "skill_id", "") or ""):
            self.asks.append(query)
            if self.yes:
                for action in query.legal_actions:
                    if isinstance(action, SelectOption) and action.choice == "xingshuai:yes":
                        return action
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
        return _first_pass(query)


def _xingshuai_state(
    *, kinds: tuple[Kingdom | None, ...], others_hp: tuple[int, ...]
) -> Any:
    """4 座身份局（身份局只有 4–8 人档）：座位 0 = 主公曹叡，其余三个座位给势力 / 体力。"""
    seats = [
        SeatSpec(hero=CAORUI, hp=1, hp_max=3, identity=Identity.LORD, kingdom=Kingdom.WEI)
    ]
    for index, hp in enumerate(others_hp, start=1):
        seats.append(
            SeatSpec(
                hp=hp,
                hp_max=hp,
                identity=Identity.REBEL,
                kingdom=kinds[index],
            )
        )
    assert len(seats) == 4, "身份局只有 4–8 人档"
    return build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4, first_seat=0),
    )


def _run_xingshuai(
    state: Any, *, yes: bool
) -> tuple[Engine, list[_XingShuaiResponder]]:
    engine = Engine.from_state(state, seed=1)
    players = [_XingShuaiResponder(yes=yes) for _ in range(len(state.players))]
    _push_damage(engine, source=1, target=0, amount=1)
    run_queries(
        engine,
        players,
        lambda current: current.finished
        or (
            current.state.player(1).hp < 3
            and current.state.player(2).hp < 3
            and not [
                marker
                for marker in current.state.player(0).markers
                if marker.name == XINGSHUAI_MARK
            ]
        ),
        limit=4000,
    )
    return engine, players


def test_xingshuai_is_offered_only_with_another_wei_seat() -> None:
    """Q4：没有其他魏势力角色 ⇒ 不产出候选（连「是否发动」都不问）。"""
    state = _xingshuai_state(kinds=(Kingdom.WEI, Kingdom.WU, Kingdom.SHU, Kingdom.SHU), others_hp=(3, 3, 3))
    engine = Engine.from_state(state, seed=1)
    players = [_XingShuaiResponder(yes=True) for _ in range(4)]
    _push_damage(engine, source=1, target=0, amount=1)
    run_queries(
        engine,
        players,
        lambda current: current.finished or ran_timing(current, Timing.DAMAGE_END),
        limit=600,
    )
    assert all(player.activations == 0 for player in players), "没有其他魏势力角色 ⇒ 不出现"


def test_xingshuai_asks_each_wei_seat_in_seat_order() -> None:
    state = _xingshuai_state(
        kinds=(Kingdom.WEI, Kingdom.WEI, Kingdom.WEI, Kingdom.WU),
        others_hp=(3, 3, 3),
    )
    engine = Engine.from_state(state, seed=1)
    players = [_XingShuaiResponder(yes=False) for _ in range(4)]
    _push_damage(engine, source=1, target=0, amount=1)
    run_queries(
        engine,
        players,
        lambda current: current.finished or ran_timing(current, Timing.DAMAGE_END),
        limit=1000,
    )

    asks = players[0].asks + players[1].asks + players[2].asks
    asks.sort(key=lambda query: query.seq)
    assert [query.actor for query in asks] == [1, 2], (
        "从当前回合角色（座位 0）起逆时针：座位 1 → 2"
    )
    assert all(tuple(query.options) == ("xingshuai:yes",) for query in asks)


def test_xingshuai_yes_seats_take_one_sourceless_damage_after_the_near_death_ends() -> None:
    state = _xingshuai_state(
        kinds=(Kingdom.WEI, Kingdom.WEI, Kingdom.WEI, Kingdom.WU),
        others_hp=(3, 3, 3),
    )
    engine = Engine.from_state(state, seed=1)
    players = [_XingShuaiResponder(yes=True) for _ in range(4)]
    _push_damage(engine, source=1, target=0, amount=1)
    run_queries(
        engine,
        players,
        lambda current: current.finished
        or (
            current.state.player(1).hp == 2
            and current.state.player(2).hp == 2
        ),
        limit=2000,
    )

    assert engine.state.player(0).hp == 2, "两个人答是 ⇒ 一次回复 2 点（0 → 2）"
    assert engine.state.player(1).hp == 2 and engine.state.player(2).hp == 2, (
        "答「是」的两个座位在此次濒死结算结束后各受到 1 点伤害"
    )


def test_xingshuai_damage_is_sourceless() -> None:
    """Q5：那 1 点伤害**无来源**（一手攻略逐字「1点无来源的伤害」）。"""
    state = _xingshuai_state(
        kinds=(Kingdom.WEI, Kingdom.WEI, Kingdom.WEI, Kingdom.WU),
        others_hp=(3, 3, 3),
    )
    engine = Engine.from_state(state, seed=1)
    players = [_XingShuaiResponder(yes=True) for _ in range(4)]
    _push_damage(engine, source=1, target=0, amount=1)

    seen_source: list[Any] = []
    for _ in range(20_000):
        if engine.pending is not None:
            engine.submit(players[engine.pending.actor].respond(engine.pending))
            continue
        stack = engine.stack.frames
        if (
            stack
            and stack[-1].kind is FrameKind.DAMAGE
            and stack[-1].data.get("target") in (1, 2)
            and stack[-1].data.get("amount") == 1
        ):
            seen_source.append(stack[-1].data.get("source"))
        if engine.finished or (
            engine.state.player(1).hp == 2 and engine.state.player(2).hp == 2
        ):
            break
        engine._step()

    assert seen_source, "前提：抓到了【兴衰】延时压出的伤害帧"
    assert all(source is None for source in seen_source), f"无来源；实得 {seen_source}"


def test_xingshuai_marks_the_skill_as_used_once() -> None:
    state = _xingshuai_state(
        kinds=(Kingdom.WEI, Kingdom.WEI, Kingdom.WEI, Kingdom.WU),
        others_hp=(3, 3, 3),
    )
    engine, _players = _run_xingshuai(state, yes=True)
    assert limited_skill_used(engine.state, 0, XINGSHUAI) is True, "限定技整局一次"


def test_xingshuai_does_nothing_when_everyone_says_no() -> None:
    state = _xingshuai_state(
        kinds=(Kingdom.WEI, Kingdom.WEI, Kingdom.WEI, Kingdom.WU),
        others_hp=(3, 3, 3),
    )
    engine = Engine.from_state(state, seed=1)
    players = [_XingShuaiResponder(yes=False) for _ in range(4)]
    _push_damage(engine, source=1, target=0, amount=1)
    run_queries(
        engine,
        players,
        lambda current: current.finished or ran_timing(current, Timing.DAMAGE_END),
        limit=2000,
    )
    assert engine.state.player(1).hp == 3 and engine.state.player(2).hp == 3, (
        "没人答是 ⇒ 没人受伤"
    )
    assert not [
        m for m in engine.state.player(0).markers if m.name == XINGSHUAI_MARK
    ], "全员答否 ⇒ 不挂延时段标记"


def test_xingshuai_mark_removed_after_the_after_damage() -> None:
    state = _xingshuai_state(
        kinds=(Kingdom.WEI, Kingdom.WEI, Kingdom.WEI, Kingdom.WU),
        others_hp=(3, 3, 3),
    )
    engine, _players = _run_xingshuai(state, yes=True)
    assert not [
        marker
        for marker in engine.state.player(0).markers
        if marker.name == XINGSHUAI_MARK
    ], "延时伤害结算完 ⇒ 延时段标记被移去"

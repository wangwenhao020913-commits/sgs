"""标准白板（ai-neural-pilot 票 01）：建局、属性、视角与斗地主规则回归。

本文件只测 **票 01 的白板边界**（不 import numpy/torch、不读 `.scratch` 产物）：
三座合成白板武将的体力 / 身份 / 性别 / 势力、同种子四臂一致、属性独立采样、
以及被明确拒绝的“只清将池 / 只删武将 id”两种错误建局方式。

真实引擎机制（雌雄双股剑、农民阵亡奖励、终局判定）在同一文件的后续段落，
全部走真实 `Engine` 动作与记录流，不从字段反推。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT / "tools", ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from sgs.data import (  # noqa: E402
    Gender,
    Identity,
    Kingdom,
    Mode,
    PveConfig,
    PveSeat,
    PveVictory,
    PveVictoryKind,
    RuleConfig,
    load_content_pack,
)
from sgs.engine import Engine, RandomSource, ai_stream, solve_pve_outcome  # noqa: E402
from sgs.state import (  # noqa: E402
    ActivateSkill,
    EndPhase,
    Pass,
    QueryKind,
    SelectOption,
    UseCard,
    project,
)
from sgs.timing import Timing  # noqa: E402
from sgs_doudizhu import (  # noqa: E402
    DOUDIZHU_DECK_PROFILE,
    DOUDIZHU_MODE_SKILLS,
    doudizhu_draw,
)
from sgs_neural.whiteboard import (  # noqa: E402
    WHITEBOARD_ATTR_STREAM,
    WHITEBOARD_NAME,
    WhiteboardDeal,
    sample_whiteboard_attrs,
    whiteboard_deal,
    whiteboard_engine,
    whiteboard_rule_config,
)
from ai_eval.versions import load_version  # noqa: E402
from sgs_batch import GameSpec, run_one  # noqa: E402
from support import (  # noqa: E402
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    declare_death,
    deck_excluding,
    ran_timing,
    run_queries,
)

PACK = load_content_pack(deck_profile=DOUDIZHU_DECK_PROFILE)
STANDARD_KINGDOMS = frozenset(
    {Kingdom.WEI, Kingdom.SHU, Kingdom.WU, Kingdom.QUN}
)


def test_the_whiteboard_is_three_synthetic_seats_with_mode_skills_only() -> None:
    deal = whiteboard_deal(7)
    config = deal.rule_config
    pve = config.pve

    assert isinstance(deal, WhiteboardDeal)
    assert deal.seed == 7
    assert config.mode is Mode.PVE
    assert config.player_count == 3
    assert config.pve is pve and pve is not None
    assert pve.variant == "doudizhu"
    assert pve.victory == PveVictory(kind=PveVictoryKind.ROUT)
    assert config.first_seat == deal.landlord_seat == pve.identities.index(Identity.ENEMY)
    assert pve.principal == min(
        seat for seat, identity in enumerate(pve.identities) if identity is Identity.ALLY
    )
    assert tuple(identity.value for identity in pve.identities) == deal.sides
    assert deal.sides.count("ally") == 2 and deal.sides.count("enemy") == 1
    assert deal.deck_profile == "standard_ex_160"

    # 三座都是 hero=None 的合成白板座位；性别与势力在座位表里自证。
    assert len(pve.seats) == 3
    for seat, spec in enumerate(pve.seats):
        assert spec.hero is None
        assert spec.name == WHITEBOARD_NAME
        assert spec.hp_max == 4
        assert spec.gender in {Gender.MALE, Gender.FEMALE}
        assert spec.kingdom in STANDARD_KINGDOMS
        expected_bonus = 1 if seat == deal.landlord_seat else 0
        assert spec.hp_max_bonus == expected_bonus
        assert spec.hp == 4 + expected_bonus

    # 地主恰好两条模式规则技能（飞扬 / 跋扈）；农民没有。
    assert pve.grants == tuple(
        type(pve.grants[0])(seat=deal.landlord_seat, kind="global", id=skill_id)
        for skill_id in DOUDIZHU_MODE_SKILLS
    )
    assert all(grant.seat == deal.landlord_seat for grant in pve.grants)
    # 没有武将技能授予（kind="skill"）或遗物。
    assert not [grant for grant in pve.grants if grant.kind != "global"]


def test_the_whiteboard_engine_realises_the_deal_without_real_heroes() -> None:
    seed = 11
    deal = whiteboard_deal(seed)
    engine = whiteboard_engine(seed, pack=PACK)

    assert engine.state.rule_config == deal.rule_config
    for player, spec in zip(engine.state.players, deal.rule_config.pve.seats, strict=True):
        assert player.hero is None
        assert player.gender == spec.gender
        assert player.kingdom == spec.kingdom
        assert player.hp == spec.hp
        assert player.hp_max == spec.hp_max + spec.hp_max_bonus
        assert player.identity == deal.rule_config.pve.identities[player.seat]
        assert player.identity_visible is True
        assert player.granted_skills == []
        assert player.relics == []
        if player.seat == deal.landlord_seat:
            assert player.global_skills == list(DOUDIZHU_MODE_SKILLS)
            assert (player.hp, player.hp_max) == (5, 5)
        else:
            assert player.global_skills == []
            assert (player.hp, player.hp_max) == (4, 4)


def test_the_four_arms_share_the_same_whiteboard_property_for_a_seed() -> None:
    seed = 123456789
    deals = [whiteboard_deal(seed) for _ in range(4)]
    configs = [whiteboard_rule_config(seed) for _ in range(4)]

    assert all(deal == deals[0] for deal in deals)
    assert all(config == configs[0] for config in configs)
    assert [deal.rule_config for deal in deals] == [deals[0].rule_config] * 4
    # 四臂只换参与模型；座位 / 身份 / 性别 / 势力 / 体力完全一致。
    engines = [whiteboard_engine(seed, pack=PACK) for _ in range(4)]
    summary = [
        tuple(
            (
                player.hero,
                player.hp,
                player.hp_max,
                player.identity,
                player.gender,
                player.kingdom,
                player.global_skills,
            )
            for player in engine.state.players
        )
        for engine in engines
    ]
    assert summary == [summary[0]] * 4


def test_gender_and_kingdom_are_independent_per_seat_not_an_eight_template() -> None:
    """允许全同性别 / 全同势力；不得把“席 2 总异性 / 三势力总不同”写成规则。"""
    attrs = {seed: sample_whiteboard_attrs(seed) for seed in range(600)}
    all_same_gender = [
        seed
        for seed, seats in attrs.items()
        if len({seat.gender for seat in seats}) == 1
    ]
    all_same_kingdom = [
        seed
        for seed, seats in attrs.items()
        if len({seat.kingdom for seat in seats}) == 1
    ]
    seat0_2_same_gender = [
        seed
        for seed, seats in attrs.items()
        if seats[0].gender is seats[2].gender
    ]
    same_kingdom_pair = [
        seed
        for seed, seats in attrs.items()
        if len({seat.kingdom for seat in seats}) < 3
    ]
    assert all_same_gender, "独立采样下必须存在三座全同性别的局"
    assert all_same_kingdom, "独立采样下必须存在三座全同势力的局"
    assert seat0_2_same_gender, "不得固定“席 2 总与席 0 异性”"
    assert same_kingdom_pair, "不得固定“三个势力总不同”"

    # 每座都真的经历两种性别与四个标准势力（不是固定 8 模板）。
    for seat in range(3):
        assert {rows[seat].gender for rows in attrs.values()} == {
            Gender.MALE,
            Gender.FEMALE,
        }
        assert {rows[seat].kingdom for rows in attrs.values()} == STANDARD_KINGDOMS
    # 不用神 / 魔势力，也不出现这两个枚举之外的值。
    assert all(
        row.kingdom in STANDARD_KINGDOMS
        for rows in attrs.values()
        for row in rows
    )


def test_the_attribute_stream_is_explicit_and_does_not_touch_engine_streams() -> None:
    seed = 424242
    attrs = sample_whiteboard_attrs(seed)
    stream = RandomSource(seed).substream(WHITEBOARD_ATTR_STREAM)
    expected = []
    genders = (Gender.MALE, Gender.FEMALE)
    kingdoms = (Kingdom.WEI, Kingdom.SHU, Kingdom.WU, Kingdom.QUN)
    for seat in range(3):
        gender = genders[stream.randbelow(2)]
        kingdom = kingdoms[stream.randbelow(4)]
        expected.append((gender, kingdom))
    assert [(row.gender, row.kingdom) for row in attrs] == expected

    # 同一份 seed 的身份 / 地主抽取仍然等于产品斗地主发牌器的那一份。
    draw = doudizhu_draw(seed=seed)
    deal = whiteboard_deal(seed)
    assert deal.landlord_seat == draw["landlord_seat"]
    assert tuple(identity.value for identity in deal.rule_config.pve.identities) == draw[
        "identities"
    ]
    # 白板不把产品抽到的真将装进任何座位。
    assert all(spec.hero is None for spec in deal.rule_config.pve.seats)
    assert set(draw["candidates"]) & {
        spec.hero for spec in deal.rule_config.pve.seats if spec.hero is not None
    } == set()


def test_the_whiteboard_rejects_the_engine_hero_pool_and_hero_id_shortcuts() -> None:
    seed = 19
    deal = whiteboard_deal(seed)

    # 只清空将池（hero_pool=()）仍然是“启用池抽真将”，必须被座位表互斥拒绝。
    with pytest.raises(ValueError, match="互斥"):
        Engine.new_game(
            seed=seed,
            rule_config=deal.rule_config,
            pack=PACK,
            hero_pool=(),
        )
    # 显式 heroes / 点将也不能与座位表同时生效。
    with pytest.raises(ValueError, match="互斥"):
        Engine.new_game(
            seed=seed,
            rule_config=deal.rule_config,
            pack=PACK,
            heroes=("guanyu",),
        )

    # 反例：只删 hero id、不写性别 / 势力 ⇒ 引擎回落到未知（None），属性丢了。
    stripped = deal.rule_config.model_copy(
        update={
            "pve": deal.rule_config.pve.model_copy(
                update={
                    "seats": tuple(
                        PveSeat(
                            hero=None,
                            name=WHITEBOARD_NAME,
                            hp=spec.hp,
                            hp_max=spec.hp_max,
                            hp_max_bonus=spec.hp_max_bonus,
                        )
                        for spec in deal.rule_config.pve.seats
                    )
                }
            )
        }
    )
    stripped_engine = Engine.new_game(
        seed=seed, rule_config=stripped, pack=PACK
    )
    assert all(player.hero is None for player in stripped_engine.state.players)
    assert all(player.gender is None for player in stripped_engine.state.players)
    assert all(player.kingdom is None for player in stripped_engine.state.players)
    assert any(player.gender is not None for player in whiteboard_engine(seed, pack=PACK).state.players)
    assert any(
        player.kingdom is not None for player in whiteboard_engine(seed, pack=PACK).state.players
    )


# ---------------------------------------------------------------------------
# 真实引擎机制：斗地主模式规则与装备仍保留（白板没有武将牌技能）
# ---------------------------------------------------------------------------


def _whiteboard_state(
    seed: int,
    *,
    hp: tuple[int, int, int] | None = None,
    genders: tuple[Gender, Gender, Gender] | None = None,
    hands: tuple[tuple[int, ...], ...] = ((), (), ()),
    equips: tuple[tuple[int, ...], ...] = ((), (), ()),
    turn_seat: int = 0,
):
    deal = whiteboard_deal(seed)
    pve = deal.rule_config.pve
    assert pve is not None
    seats = []
    used: list[int] = []
    for seat, spec in enumerate(pve.seats):
        seats.append(
            SeatSpec(
                hp=spec.hp if hp is None else hp[seat],
                hp_max=spec.hp_max + spec.hp_max_bonus,
                identity=pve.identities[seat],
                identity_visible=True,
                gender=spec.gender if genders is None else genders[seat],
                kingdom=spec.kingdom,
                hand=tuple(hands[seat]),
                equip=tuple(equips[seat]),
            )
        )
        used.extend(hands[seat])
        used.extend(equips[seat])
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, *used),
        turn_seat=turn_seat,
        rule_config=deal.rule_config,
    )
    return Engine.from_state(state, seed=seed), deal


def _slash_on(query, target: int) -> UseCard | None:
    for action in query.legal_actions:
        if (
            isinstance(action, UseCard)
            and action.card.type == "slash"
            and action.targets == (target,)
        ):
            return action
    return None


class _DoubleSwordAttacker:
    def __init__(self, target: int) -> None:
        self.target = target

    def respond(self, query):
        if query.kind == QueryKind.PLAY_PHASE:
            action = _slash_on(query, self.target)
            if action is not None:
                return action
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill):
                    return action
        return PassPlayer().respond(query)


class _DoubleSwordDefender:
    def respond(self, query):
        if query.kind == QueryKind.DODGE:
            return next(a for a in query.legal_actions if isinstance(a, Pass))
        return PassPlayer().respond(query)


def test_double_sword_still_triggers_for_an_opposite_gender_whiteboard_target() -> None:
    double_sword = cards_of_type(PACK, "double_sword")[0]
    slash = cards_of_type(PACK, "slash")[0]
    engine, _deal = _whiteboard_state(
        7,
        genders=(Gender.MALE, Gender.FEMALE, Gender.MALE),
        hands=((slash,), (), ()),
        equips=((double_sword,), (), ()),
    )
    run_queries(
        engine,
        [_DoubleSwordAttacker(1), _DoubleSwordDefender(), PassPlayer()],
        lambda e: e.pending is not None and e.pending.kind == QueryKind.SELECT_OPTION,
    )
    query = engine.pending
    assert query is not None and query.kind == QueryKind.SELECT_OPTION
    assert query.actor == 1, "选择权在目标"
    assert query.options == ("discard_one", "draw_one")

    # 目标选「令你摸一张」后，攻击者真摸到 1 张（不是只出现一个选项）。
    engine.submit(
        next(
            action
            for action in query.legal_actions
            if isinstance(action, SelectOption) and action.choice == "draw_one"
        )
    )
    before = len(engine.state.player(0).hand)
    run_queries(
        engine,
        [_DoubleSwordAttacker(1), _DoubleSwordDefender(), PassPlayer()],
        lambda e: len(e.state.player(0).hand) > before,
    )
    assert len(engine.state.player(0).hand) == before + 1


def test_double_sword_stays_silent_for_a_same_gender_whiteboard_target() -> None:
    double_sword = cards_of_type(PACK, "double_sword")[0]
    slash = cards_of_type(PACK, "slash")[0]
    engine, _deal = _whiteboard_state(
        7,
        genders=(Gender.MALE, Gender.MALE, Gender.MALE),
        hands=((slash,), (), ()),
        equips=((double_sword,), (), ()),
    )
    run_queries(
        engine,
        [_DoubleSwordAttacker(1), _DoubleSwordDefender(), PassPlayer()],
        lambda e: ran_timing(e, Timing.RESOLVE_AFTER_END),
    )
    assert not [
        record
        for record in engine.records
        if record.kind == "query" and record.query.kind == QueryKind.SELECT_OPTION
    ], "同性目标不得触发雌雄双股剑的选择"


def _option_queries(engine) -> list:
    return [
        record.query
        for record in engine.records
        if record.kind == "query" and record.query.kind == QueryKind.SELECT_OPTION
    ]


class _RewardPlayer:
    def __init__(self, choice: str | None = None) -> None:
        self.choice = choice

    def respond(self, query):
        if query.kind == QueryKind.SELECT_OPTION and self.choice is not None:
            for action in query.legal_actions:
                if isinstance(action, SelectOption) and action.choice == self.choice:
                    return action
            raise AssertionError(f"选项 {self.choice!r} 不在候选里")
        return PassPlayer().respond(query)


def _reward_players(choice: str | None = None) -> list:
    return [_RewardPlayer(choice), _RewardPlayer(choice), _RewardPlayer(choice)]


def _peasant_reward_query(seed: int = 11):
    engine, deal = _whiteboard_state(seed, hp=(3, 3, 3))
    pve = deal.rule_config.pve
    assert pve is not None
    dead_ally = next(
        seat for seat in range(3) if pve.identities[seat] is Identity.ALLY
    )
    survivor = next(
        seat
        for seat in range(3)
        if seat != dead_ally and pve.identities[seat] is Identity.ALLY
    )
    declare_death(engine, dead_ally)
    run_queries(
        engine,
        _reward_players(),
        lambda e: e.pending is not None and e.pending.kind == QueryKind.SELECT_OPTION,
    )
    query = engine.pending
    assert query is not None and query.kind == QueryKind.SELECT_OPTION
    return engine, query, survivor


def test_the_peasant_death_reward_survives_in_the_whiteboard() -> None:
    engine, deal = _whiteboard_state(11, hp=(3, 3, 3))
    pve = deal.rule_config.pve
    assert pve is not None
    dead_ally = next(
        seat for seat in range(3) if pve.identities[seat] is Identity.ALLY
    )
    survivor = next(
        seat
        for seat in range(3)
        if seat != dead_ally and pve.identities[seat] is Identity.ALLY
    )
    declare_death(engine, dead_ally)
    run_queries(
        engine,
        _reward_players(),
        lambda e: e.pending is not None and e.pending.kind == QueryKind.SELECT_OPTION,
    )
    query = engine.pending
    assert query is not None and query.kind == QueryKind.SELECT_OPTION
    assert query.actor == survivor
    assert query.skill_id == "doudizhu:reward"
    assert query.options == ("doudizhu:draw", "doudizhu:recover")
    assert query.option_texts == {
        "doudizhu:draw": "摸 2 张牌",
        "doudizhu:recover": "回复 1 点体力",
    }
    assert any(isinstance(action, Pass) for action in query.legal_actions), "可放弃"

    # 选「摸 2 张牌」：真的摸到两张；选择权属于存活农民，不是本票的学习策略。
    engine.submit(
        next(
            action
            for action in query.legal_actions
            if isinstance(action, SelectOption) and action.choice == "doudizhu:draw"
        )
    )
    run_queries(
        engine,
        _reward_players(),
        lambda e: len(e.state.player(survivor).hand) == 2,
    )
    assert len(engine.state.player(survivor).hand) == 2


def test_the_landlord_death_does_not_trigger_a_reward_in_the_whiteboard() -> None:
    engine, deal = _whiteboard_state(13, hp=(3, 3, 3))
    assert deal.rule_config.pve is not None
    declare_death(engine, deal.landlord_seat)
    run_queries(engine, _reward_players(), lambda e: e.finished)
    assert _option_queries(engine) == []
    outcome = engine.pending_outcome
    assert outcome is not None
    assert outcome.result == "winner"
    assert outcome.side == "ally"
    assert len(outcome.winners) == 2


def test_no_reward_when_both_peasants_are_dead_in_the_whiteboard() -> None:
    engine, deal = _whiteboard_state(17, hp=(3, 3, 3))
    pve = deal.rule_config.pve
    assert pve is not None
    allies = [seat for seat in range(3) if pve.identities[seat] is Identity.ALLY]
    declare_death(engine, allies[0])
    declare_death(engine, allies[1])
    run_queries(engine, _reward_players(), lambda e: e.finished)
    assert _option_queries(engine) == []
    outcome = engine.pending_outcome
    assert outcome is not None
    assert outcome.result == "winner"
    assert outcome.side == "enemy"
    assert outcome.winners == (deal.landlord_seat,)
    assert outcome.reason == "peasants_dead"


def test_the_reward_still_fires_when_the_landlord_dies_in_the_same_batch() -> None:
    engine, deal = _whiteboard_state(19, hp=(3, 3, 3))
    pve = deal.rule_config.pve
    assert pve is not None
    allies = [seat for seat in range(3) if pve.identities[seat] is Identity.ALLY]
    survivor = allies[0]
    dead_ally = allies[1]
    declare_death(engine, dead_ally)
    declare_death(engine, deal.landlord_seat)
    run_queries(
        engine,
        _reward_players(),
        lambda e: e.pending is not None and e.pending.kind == QueryKind.SELECT_OPTION,
    )
    query = engine.pending
    assert query is not None and query.kind == QueryKind.SELECT_OPTION
    assert query.actor == survivor
    engine.submit(
        next(
            action
            for action in query.legal_actions
            if isinstance(action, SelectOption) and action.choice == "doudizhu:draw"
        )
    )
    run_queries(engine, _reward_players(), lambda e: e.finished)
    outcome = engine.pending_outcome
    assert outcome is not None
    assert outcome.result == "winner"
    assert outcome.side == "ally"
    assert set(outcome.winners) == set(allies), "胜方包含已阵亡的农民"


def test_whiteboard_outcome_solver_keeps_the_dead_peasant_in_the_winner_side() -> None:
    deal = whiteboard_deal(23)
    pve = deal.rule_config.pve
    assert pve is not None
    alive = [deal.landlord_seat]
    outcome = solve_pve_outcome(config=pve, alive=frozenset(alive), round_no=1)
    assert outcome is not None
    assert (outcome.side, outcome.reason) == ("enemy", "peasants_dead")
    alive_without_dead_ally = [
        seat
        for seat in range(3)
        if seat != deal.landlord_seat
    ][:1]
    outcome = solve_pve_outcome(
        config=pve, alive=frozenset(alive_without_dead_ally), round_no=1
    )
    assert outcome is not None
    assert (outcome.side, outcome.reason) == ("ally", "landlord_dead")
    assert len(outcome.winners) == 2, "阵亡农民仍在获胜方名单里"


def test_a_real_whiteboard_game_that_runs_out_of_cards_is_a_draw() -> None:
    deal = whiteboard_deal(29)
    pve = deal.rule_config.pve
    assert pve is not None
    seats = [
        SeatSpec(
            hp=spec.hp,
            hp_max=spec.hp_max + spec.hp_max_bonus,
            identity=pve.identities[seat],
            identity_visible=True,
            gender=spec.gender,
            kingdom=spec.kingdom,
        )
        for seat, spec in enumerate(pve.seats)
    ]
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=(),
        discard=(),
        turn_seat=deal.landlord_seat,
        rule_config=deal.rule_config,
    )
    engine = Engine.from_state(state, seed=29)
    run_queries(engine, [PassPlayer(), PassPlayer(), PassPlayer()], lambda e: e.finished)
    outcome = engine.pending_outcome
    assert outcome is not None
    assert outcome.result == "draw"
    assert outcome.winners == ()
    assert outcome.reason == "both_decks_empty"


def test_the_player_view_and_engine_state_agree_about_the_whiteboard_seat() -> None:
    seed = 7
    deal = whiteboard_deal(seed)
    assert deal.rule_config.pve is not None
    engine = whiteboard_engine(seed, pack=PACK)
    for seat in range(3):
        view = project(engine.state, seat)
        assert view.seat == seat
        assert view.self_hand == engine.state.refs(engine.state.player(seat).hand)
        assert view.deck_count == len(engine.state.deck)
        for public, player, spec in zip(
            view.players, engine.state.players, deal.rule_config.pve.seats, strict=True
        ):
            assert public.seat == player.seat
            assert public.hp == player.hp
            assert public.hp_max == player.hp_max
            assert public.hand_count == len(player.hand)
            assert public.identity == player.identity
            assert public.gender == player.gender == spec.gender
            assert public.kingdom == player.kingdom == spec.kingdom
            assert public.hero is None and player.hero is None
            assert public.alive == player.alive


def test_a_dead_peasant_is_won_true_when_the_ally_side_wins() -> None:
    """真实批结果：种子 6 的 v16 白板局里农民 1 阵亡、农民 0 与地主 2 存活且农民胜。"""
    seed = 6
    deal = whiteboard_deal(seed)
    spec = GameSpec(
        seed=seed,
        mode=Mode.PVE,
        players=3,
        rule_config=deal.rule_config,
        deck_profile=DOUDIZHU_DECK_PROFILE,
        hero_pool=None,
    )
    version = load_version("ai-v16")

    def factory(game_spec):
        return [
            version.player_class(ai_stream(game_spec.seed, seat))
            for seat in range(game_spec.players)
        ]

    result = run_one(spec, participants_factory=factory)
    assert result.error is None, result.error
    assert result.finished
    assert result.outcome is not None
    assert result.outcome["result"] == "winner"
    assert result.outcome["side"] == "ally"
    dead_ally = next(
        seat
        for seat in result.seats
        if seat.identity == "ally" and not seat.alive
    )
    assert dead_ally.won is True, "阵亡农民仍在获胜方名单里（won 为真）"
    assert result.outcome["winners"] == [0, 1]

def test_the_peasant_reward_can_recover_one_hp_in_the_whiteboard() -> None:
    engine, query, survivor = _peasant_reward_query()
    recover = next(
        action
        for action in query.legal_actions
        if isinstance(action, SelectOption) and action.choice == "doudizhu:recover"
    )
    engine.submit(recover)
    run_queries(
        engine,
        _reward_players(),
        lambda e: e.state.player(survivor).hp == 4 or e.finished,
    )
    assert engine.state.player(survivor).hp == 4, "回复 1 点体力真的落地"
    assert engine.state.player(survivor).hand == [], "选回复 ⇒ 不摸牌"


def test_the_peasant_reward_may_be_abandoned_in_the_whiteboard() -> None:
    engine, query, survivor = _peasant_reward_query()
    abandon = next(
        action for action in query.legal_actions if isinstance(action, Pass)
    )
    engine.submit(abandon)
    run_queries(
        engine,
        _reward_players(),
        lambda e: e.finished or (e.pending is not None and e.pending.seq > query.seq),
    )
    assert engine.state.player(survivor).hp == 3, "放弃 ⇒ 不回复"
    assert engine.state.player(survivor).hand == [], "放弃 ⇒ 不摸牌"

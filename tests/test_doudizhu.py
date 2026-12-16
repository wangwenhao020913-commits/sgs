"""斗地主变体（doudizhu 票 04）：`PveConfig.variant` 的字段 / 校验矩阵与斗地主胜负求解。

落点 = 三条**公开缝**（都不碰私有实现）：

1. **进料边界**（``sgs.data`` 的 ``validate_rule_config`` / ``RuleConfig.model_validate``）：
   ``variant == "doudizhu"`` 的 fail-closed 校验矩阵（spec §2.1 / Q17）；
2. **header 的序列化**（``Header`` → ``record_json`` 的首行）：``variant=None`` **不进 JSON**
   （既有 6 条 PVE 金录像首行逐字节不变、标准局的 ``pve: null`` 不动），
   ``variant="doudizhu"`` 明明白白写在 ``rule_config.pve.variant`` 里，且 header 可回放；
3. **胜负纯函数**（``sgs.engine.solve_doudizhu_outcome`` + ``solve_pve_outcome`` 的转调）：
   地主全灭 ⇒ 农民胜（同批地主先死优先）、两农民全灭 ⇒ 地主胜、未终局 ⇒ ``None``；
   ``winners`` 列全侧座位（含已阵亡者，座位升序）。

``MODE_SITES[Mode.PVE]`` 的四格理由也在文末钉住（键仍是 ``Mode.PVE``，不新增 ``Mode`` 行）。
"""

from __future__ import annotations

import json

import pytest

from sgs.data import (
    MODE_SITE_SLOTS,
    MODE_SITES,
    DataLoadError,
    Identity,
    Mode,
    PveConfig,
    PveVictory,
    PveVictoryKind,
    RuleConfig,
    SkillGrant,
    load_content_pack,
    validate_rule_config,
)
from sgs.effects import (
    CarrierKind,
    PriorityClass,
    activation_tier_of,
    priority_class_of,
)
from sgs.engine import (
    Engine,
    Header,
    Victory,
    dump_journal,
    record_json,
    solve_doudizhu_outcome,
    solve_pve_outcome,
)
from sgs.skills import SkillSourceKind, resolve_instances
from sgs.state import (
    FrameKind,
    MoveReason,
    Pass,
    QueryKind,
    SelectOption,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from support import (
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    declare_death,
    deck_excluding,
    run_queries,
)

ALLY = Identity.ALLY
ENEMY = Identity.ENEMY


# ---------------------------------------------------------------------------
# 配置载荷：普通 PvE 与斗地主各一份最小的
# ---------------------------------------------------------------------------


def _plain_pve(**overrides):
    """普通 PvE 的 ``pve`` 载荷：1 友（主角）+ 2 敌，全歼敌人获胜（**没有** variant）。"""
    payload = {
        "identities": ["ally", "enemy", "enemy"],
        "principal": 0,
        "victory": {"kind": "rout"},
    }
    payload.update(overrides)
    return payload


def _plain_config(**overrides) -> RuleConfig:
    return validate_rule_config(
        {"mode": "pve", "player_count": 3, "pve": _plain_pve(**overrides)}
    )


def _doudizhu_pve(**overrides):
    """斗地主变体的 ``pve`` 载荷：2 友（农民）+ 1 敌（地主），主角 = 最低座号友。"""
    payload = {
        "variant": "doudizhu",
        "identities": ["ally", "ally", "enemy"],
        "principal": 0,
        "victory": {"kind": "rout"},
    }
    payload.update(overrides)
    return payload


def _doudizhu_config(**overrides) -> RuleConfig:
    return validate_rule_config(
        {"mode": "pve", "player_count": 3, "pve": _doudizhu_pve(**overrides)}
    )


# ---------------------------------------------------------------------------
# 1) variant 字段与 header 序列化（Q17：exclude_if=None ⇒ 旧 PVE 首行逐字节不变）
# ---------------------------------------------------------------------------


def test_the_variant_field_defaults_to_none_and_stays_out_of_the_dump():
    """``variant`` 缺省 = ``None``，且 ``None`` **不进序列化**（否则旧 PVE 首行会多一个键）。"""
    config = _plain_config()

    assert config.pve.variant is None
    assert "variant" not in config.model_dump(mode="json")["pve"]


def test_a_doudizhu_config_keeps_its_variant_in_the_dump():
    config = _doudizhu_config()

    assert config.pve.variant == "doudizhu"
    assert config.model_dump(mode="json")["pve"]["variant"] == "doudizhu"


def test_an_old_pve_header_has_no_variant_key_and_a_doudizhu_header_has_it():
    """首行（header）才是金录像冻结的那一行：旧 PVE 无 ``variant`` 键、斗地主局有。"""
    old = json.loads(record_json(_header(_plain_config())))
    new = json.loads(record_json(_header(_doudizhu_config())))

    assert "variant" not in old["rule_config"]["pve"], (
        "旧 PVE 的 header 不得多出 variant 键（6 条 PVE 基准逐字节不动）"
    )
    assert new["rule_config"]["pve"]["variant"] == "doudizhu"
    assert new["rule_config"]["pve"]["identities"] == ["ally", "ally", "enemy"]


def test_the_standard_mode_header_still_carries_a_null_pve_section():
    """身份 / 无身份 header 的 ``pve: null`` 不动：``variant`` 只是 ``pve`` 里面的一个键。"""
    standard = json.loads(
        record_json(
            _header(validate_rule_config({"player_count": 2, "mode": "no_identity"}))
        )
    )

    assert standard["rule_config"]["pve"] is None


def test_a_doudizhu_header_round_trips():
    """header 可回放：dump 出去的 ``rule_config`` 重新校验回来逐字段相等。"""
    config = _doudizhu_config()
    dumped = json.loads(record_json(_header(config)))["rule_config"]

    replayed = RuleConfig.model_validate(dumped)

    assert replayed == config
    assert replayed.pve.variant == "doudizhu"


def _header(config: RuleConfig) -> Header:
    return Header(
        seed=1,
        pack_id="standard",
        deck_profile="standard_108",
        rule_config=config,
    )


# ---------------------------------------------------------------------------
# 2) 变体校验矩阵（spec §2.1 / Q17：fail-closed，逐条点名 doudizhu）
# ---------------------------------------------------------------------------


def test_a_doudizhu_config_is_accepted_with_its_own_shape():
    """2 友（农民）+ 1 敌（地主）、主角 ∈ 友、ROUT、无 protected_ally / boss / rounds。"""
    config = _doudizhu_config()

    assert (config.mode, config.player_count) == (Mode.PVE, 3)
    assert config.pve.variant == "doudizhu"
    assert config.pve.identities == (ALLY, ALLY, ENEMY)
    assert config.pve.seats_of(ALLY) == (0, 1), "两名农民"
    assert config.pve.seats_of(ENEMY) == (2,), "一名地主"
    assert config.pve.principal == 0
    assert config.pve.protected_ally is None
    assert config.pve.boss is None
    assert config.pve.victory.kind is PveVictoryKind.ROUT
    assert config.pve.victory.rounds is None


@pytest.mark.parametrize("principal", [0, 1])
def test_the_principal_may_be_either_ally_seat(principal):
    """校验矩阵只要求 ``principal ∈ ALLY``（spec §2.1 的合法性一行）。

    "最低座号的友"是**接入层的构造约定**（票 09 建局时选它），不是配置形状的 fail-closed
    条件：斗地主求解器不读 ``principal``（Q20），故两种友座位都照收。
    """
    config = _doudizhu_config(principal=principal)

    assert config.pve.principal == principal
    assert config.pve.identities[principal] is ALLY


@pytest.mark.parametrize(
    ("overrides", "needle"),
    [
        ({"identities": ["ally", "enemy", "enemy"]}, "2 个 ally"),
        ({"identities": ["ally", "ally", "ally"]}, "2 个 ally"),
        ({"identities": ["ally", "ally", "lord"]}, "identities"),
        ({"identities": ["ally", "ally", "enemy", "ally"]}, "3 座"),
        ({"identities": ["ally", "ally"]}, "3 座"),
        ({"principal": 2}, "principal"),
        ({"principal": 3}, "principal"),
        ({"protected_ally": 1}, "protected_ally"),
        ({"victory": {"kind": "slay_boss"}, "boss": 2}, "rout"),
        ({"victory": {"kind": "survive_rounds", "rounds": 2}}, "rout"),
        ({"victory": {"kind": "rout_within_rounds", "rounds": 2}}, "rout"),
        ({"victory": {"kind": "rout", "rounds": 3}}, "rounds"),
        ({"boss": 2}, "boss"),
    ],
    ids=[
        "one_ally_two_enemies",
        "three_allies",
        "a_lord_seat",
        "four_seats",
        "two_seats",
        "principal_is_the_landlord",
        "principal_out_of_range",
        "protected_ally_set",
        "slay_boss",
        "survive_rounds",
        "rout_within_rounds",
        "a_rout_with_rounds",
        "a_boss_without_slay_boss",
    ],
)
def test_a_doudizhu_table_that_breaks_its_own_shape_is_rejected(overrides, needle):
    """变体自己的形状矩阵逐条 fail-closed，且报错点名 ``doudizhu``。"""
    with pytest.raises(DataLoadError) as caught:
        _doudizhu_config(**overrides)

    message = str(caught.value)
    assert "doudizhu" in message, f"拒绝必须点名 doudizhu 变体：{message}"
    assert needle in message, f"拒绝必须点名 {needle!r}：{message}"


@pytest.mark.parametrize("count", [2, 4])
def test_a_doudizhu_variant_must_have_exactly_three_seats(count):
    """``variant == "doudizhu"`` ⇒ ``player_count == 3``（跨字段那一格归 ``RuleConfig``）。"""
    with pytest.raises(DataLoadError) as caught:
        validate_rule_config(
            {"mode": "pve", "player_count": count, "pve": _doudizhu_pve()}
        )

    message = str(caught.value)
    assert "doudizhu" in message, message
    assert "player_count" in message or "3" in message, message


@pytest.mark.parametrize("variant", ["sanguosha", "", "DOUDIZHU"])
def test_a_variant_outside_the_literal_is_rejected(variant):
    """``variant`` 的值域只有 ``"doudizhu"`` 与 ``None``（Literal 的 fail-closed）。"""
    with pytest.raises(DataLoadError) as caught:
        _doudizhu_config(variant=variant)

    assert "doudizhu" in str(caught.value)


def test_a_plain_pve_table_is_not_subject_to_the_doudizhu_matrix():
    """普通 PvE（``variant=None``）照旧：1 友 + 2 敌成立，``protected_ally`` 与四类条件都还在。"""
    config = _plain_config(protected_ally=None)

    assert config.pve.variant is None
    assert config.pve.identities == (ALLY, ENEMY, ENEMY)
    with_protected = _plain_config(identities=["ally", "ally", "enemy"], protected_ally=1)
    assert with_protected.pve.protected_ally == 1, "普通 PvE 的受保护队友照旧可用"


def test_the_spec_example_doudizhu_shape_is_accepted_and_round_trips():
    """spec §2.2 的示例形状：``first_seat`` = 地主座位、地主席 ``hp_max_bonus=1`` 且 ``hp`` 已 +1。

    这两格（先手座位 / 体力加成的**取值**）是建局侧的构造约定（票 09 写），不是变体校验
    矩阵的一格：变体校验只钉身份表、胜负条件与两侧形状。这里钉的是它们**能**共存在一份
    合法配置里，且 header dump 往返逐字段相等。
    """
    config = validate_rule_config(
        {
            "mode": "pve",
            "player_count": 3,
            "first_seat": 2,
            "pve": _doudizhu_pve(
                seats=[
                    {"hero": "caocao", "hp": 4, "hp_max": 4},
                    {"hero": "liubei", "hp": 4, "hp_max": 4},
                    {"hero": "sunquan", "hp": 5, "hp_max": 4, "hp_max_bonus": 1},
                ]
            ),
        }
    )

    assert config.first_seat == 2, "地主座位 = 先手座位（spec §1.1）"
    landlord = config.pve.seats[config.first_seat]
    assert (landlord.hp, landlord.hp_max, landlord.hp_max_bonus) == (5, 4, 1)
    assert RuleConfig.model_validate(config.model_dump(mode="json")) == config


# ---------------------------------------------------------------------------
# 3) 斗地主胜负纯函数（spec §1.2 / §2.3 / Q20）
# ---------------------------------------------------------------------------


def _doudizhu_pve_config(
    *, identities=("ally", "ally", "enemy"), principal: int = 0
) -> PveConfig:
    """直接构造 ``PveConfig``（本票测试自己造配置，不经 ``RuleConfig``）。"""
    return PveConfig(
        variant="doudizhu",
        identities=tuple(Identity(side) for side in identities),
        principal=principal,
        victory=PveVictory(kind=PveVictoryKind.ROUT),
    )


def _solve(config: PveConfig, alive) -> Victory | None:
    return solve_doudizhu_outcome(config=config, alive=frozenset(alive))


def test_the_landlord_dying_hands_the_win_to_the_ally_side():
    victory = _solve(_doudizhu_pve_config(), [0, 1])

    assert victory is not None
    assert (victory.side, victory.winners, victory.reason) == (
        "ally",
        (0, 1),
        "landlord_dead",
    )


def test_the_ally_winners_include_the_peasant_that_died_first():
    """``winners`` = 获胜方**全侧座位（含已阵亡者，座位升序）**（Q20 / spec §1.2）。"""
    victory = _solve(_doudizhu_pve_config(), [0])  # 农民 1 已阵亡，地主 2 阵亡

    assert victory is not None
    assert (victory.side, victory.winners) == ("ally", (0, 1))


def test_both_peasants_dying_hands_the_win_to_the_enemy_side():
    victory = _solve(_doudizhu_pve_config(), [2])  # 只剩地主

    assert victory is not None
    assert (victory.side, victory.winners, victory.reason) == (
        "enemy",
        (2,),
        "peasants_dead",
    )


def test_the_game_goes_on_while_each_side_keeps_a_living_seat():
    config = _doudizhu_pve_config()

    assert _solve(config, [0, 1, 2]) is None
    assert _solve(config, [0, 2]) is None, "农民 1 阵亡但农民 0 还活着"
    assert _solve(config, [1, 2]) is None, "农民 0 阵亡但农民 1 还活着"


def test_winners_follow_the_identity_table_not_fixed_seats():
    """座位表怎么排，两侧就取哪些座位（求解器读 ``seats_of``，不写死 0/1/2 或地主=末座）。"""
    landlord_in_the_middle = _doudizhu_pve_config(
        identities=("ally", "enemy", "ally"), principal=0
    )

    ally_win = _solve(landlord_in_the_middle, [0, 2])
    enemy_win = _solve(landlord_in_the_middle, [1])

    assert ally_win is not None
    assert (ally_win.side, ally_win.winners) == ("ally", (0, 2))
    assert enemy_win is not None
    assert (enemy_win.side, enemy_win.winners) == ("enemy", (1,))

    landlord_first = _doudizhu_pve_config(
        identities=("enemy", "ally", "ally"), principal=1
    )

    ally_win = _solve(landlord_first, [1, 2])
    assert ally_win is not None
    assert (ally_win.side, ally_win.winners) == ("ally", (1, 2))


def test_the_solver_is_pure():
    """纯函数：同一份配置 + 同一个存活集合，两次求解逐字段相等（不读状态、不改配置）。"""
    config = _doudizhu_pve_config()

    assert _solve(config, [0, 1]) == _solve(config, [0, 1])
    assert config.variant == "doudizhu", "求解不改配置"


def test_a_batch_that_kills_the_landlord_and_both_peasants_goes_to_the_peasants():
    """同批全灭：**地主阵亡优先**（Q20 / spec §1.2）——地主死即农民胜，没有平局。"""
    config = _doudizhu_pve_config()

    victory = _solve(config, [])

    assert victory is not None
    assert (victory.side, victory.winners, victory.reason) == (
        "ally",
        (0, 1),
        "landlord_dead",
    )


# ---------------------------------------------------------------------------
# 4) `solve_pve_outcome` 转调：普通 PvE 的败因不适用于斗地主变体（spec §2.3）
# ---------------------------------------------------------------------------


def _pve_solve(config: PveConfig, alive, round_no: int = 1) -> Victory | None:
    return solve_pve_outcome(config=config, alive=frozenset(alive), round_no=round_no)


def test_solve_pve_outcome_does_not_lose_the_battle_when_the_principal_dies():
    """斗地主变体：``principal`` 只是占位 ⇒ 它阵亡**不判**敌方胜（普通 PvE 的败优先不生效）。"""
    config = _doudizhu_pve_config()  # principal = 0（农民）

    victory = _pve_solve(config, [1, 2])  # 主角阵亡，但农民 1 与地主 2 都还活着

    assert victory is None, "普通 PvE 会在这里判 enemy / principal_dead；斗地主必须继续"


def test_the_principal_dying_with_the_landlord_is_still_a_peasant_win():
    """主角（农民）与地主同批阵亡 ⇒ 按斗地主的分支判**农民胜**，不是 ``principal_dead``。"""
    config = _doudizhu_pve_config()

    victory = _pve_solve(config, [1])  # 农民 0（principal）与地主 2 阵亡，农民 1 还活着

    assert victory is not None
    assert (victory.side, victory.winners, victory.reason) == (
        "ally",
        (0, 1),
        "landlord_dead",
    )


def test_both_peasants_dying_under_solve_pve_outcome_is_a_landlord_win():
    config = _doudizhu_pve_config()

    victory = _pve_solve(config, [2])

    assert victory is not None
    assert (victory.side, victory.winners, victory.reason) == (
        "enemy",
        (2,),
        "peasants_dead",
    )


def test_the_generic_round_clock_does_not_decide_a_doudizhu_battle():
    """斗地主只全歼：``round_no`` 再大也不改判据（没有轮次上限这一条）。"""
    config = _doudizhu_pve_config()

    assert _pve_solve(config, [0, 2], round_no=99) is None
    assert _pve_solve(config, [0, 1], round_no=99) == _solve(config, [0, 1])


# ---------------------------------------------------------------------------
# 5) `MODE_SITES[Mode.PVE]` 的四格理由（键仍是 `Mode.PVE`，不新增 `Mode` 行）
# ---------------------------------------------------------------------------


def test_the_pve_mode_row_notes_the_doudizhu_fork_in_all_four_cells():
    cells = MODE_SITES[Mode.PVE]

    assert set(MODE_SITES) == set(Mode), "键仍是 Mode 的三个成员——不新增 Mode 行"
    assert set(cells) == set(MODE_SITE_SLOTS)
    missing = [
        slot
        for slot in MODE_SITE_SLOTS
        if "含 `doudizhu` 变体分叉" not in cells[slot].reason
    ]
    assert not missing, f"四格理由都该补「含 `doudizhu` 变体分叉」：缺 {missing}"


# ---------------------------------------------------------------------------
# 6) 农民阵亡奖励（spec §1.4 / §2.4 / Q8 / Q14 / 验收 A7）
#
# 落点 = ``Engine.from_state`` 的人为局面 + ``declare_death``（受控死亡入口）+ 记录流：
# 农民阵亡 ⇒ 存活的农民各问一次「摸 2 张牌 / 回复 1 点体力 / 放弃」（``optional=True``）；
# 地主阵亡 ⇒ 不问；无存活农民 ⇒ 不问；同批地主也死 ⇒ 仍问（终局宣布在批次收口之后）。
# ---------------------------------------------------------------------------

PACK = load_content_pack(deck_profile="basic_53")
"""本段的构造局面显式选 53 张档（与 ``tests/test_death.py`` 同一回归网口径）。"""

OPTION_DRAW = "doudizhu:draw"
OPTION_RECOVER = "doudizhu:recover"
REWARD_SKILL = "doudizhu:reward"


def _doudizhu_engine(*, hp=(4, 4, 4), identities=(ALLY, ALLY, ENEMY), principal=0, turn_seat=0):
    """三座斗地主局面：缺省农民（友）座位 0 / 1、地主（敌）座位 2，无手牌、牌堆满编。"""
    seats = [
        SeatSpec(hp=hp[seat], hp_max=4, identity=identity)
        for seat, identity in enumerate(identities)
    ]
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK),
        turn_seat=turn_seat,
        rule_config=_doudizhu_config(
            identities=[identity.value for identity in identities],
            principal=principal,
        ),
    )
    return Engine.from_state(state, seed=1)


class _RewardPlayer:
    """脚本参与者：选项询问按 ``choice`` 作答，其余一律最小合法应答。"""

    def __init__(self, choice: str | None = None) -> None:
        self.choice = choice

    def respond(self, query):
        if self.choice is not None and query.kind == QueryKind.SELECT_OPTION:
            for action in query.legal_actions:
                if isinstance(action, SelectOption) and action.choice == self.choice:
                    return action
            raise AssertionError(f"本问没有候选 {self.choice!r}：{list(query.legal_actions)!r}")
        return PassPlayer().respond(query)


def _players(choice: str | None = None) -> list:
    return [_RewardPlayer(choice), PassPlayer(), PassPlayer()]


def _death_pops(engine) -> list:
    return [
        record
        for record in engine.records
        if record.kind == "frame"
        and record.op == "pop"
        and record.frame_kind is FrameKind.DEATH
    ]


def _death_frame(engine):
    return next(
        record
        for record in engine.records
        if record.kind == "frame"
        and record.op == "push"
        and record.frame_kind is FrameKind.DEATH
    )


def _option_queries(engine) -> list:
    return [
        record.query
        for record in engine.records
        if record.kind == "query" and record.query.kind == QueryKind.SELECT_OPTION
    ]


def _run_to_deaths(engine, players, count: int = 1):
    run_queries(engine, players, lambda e: len(_death_pops(e)) >= count)
    return engine


def test_a_peasant_death_offers_the_surviving_peasant_two_cards_or_one_hp():
    """农民阵亡触发：存活农民收到一次可放弃的 2 选 1；选「摸 2 张」走 ``draw_for_hand``。"""
    engine = _doudizhu_engine(hp=(3, 1, 4))
    declare_death(engine, 1)  # 座位 1 = 农民（友）
    _run_to_deaths(engine, _players(OPTION_DRAW), 1)

    queries = _option_queries(engine)
    assert len(queries) == 1, "一次农民阵亡只问一次（挂起 → 应答 → 续跑不重问）"
    query = queries[0]
    assert query.actor == 0, "问的是存活的那名农民（座位 1 已阵亡）"
    assert query.skill_id == REWARD_SKILL
    assert query.options == (OPTION_DRAW, OPTION_RECOVER)
    assert query.option_texts == {OPTION_DRAW: "摸 2 张牌", OPTION_RECOVER: "回复 1 点体力"}
    assert any(isinstance(action, Pass) for action in query.legal_actions), "可放弃"
    assert query.timing is Timing.DEATH_ON

    death = _death_frame(engine)
    draws = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.frame_id == death.frame_id
        and record.reason is MoveReason.DRAW
    ]
    assert len(draws) == 1, "摸 2 张走 draw_for_hand（死亡帧里一条 card_move）"
    assert (draws[0].from_zone, draws[0].to_zone, draws[0].owner) == (
        ZoneRef(Zone.DECK),
        ZoneRef(Zone.HAND, 0),
        0,
    )
    assert len(draws[0].cards) == 2
    assert len(engine.state.player(0).hand) == 2, "摸牌真的落地"


def test_the_reward_asks_the_alive_peasant_whichever_seat_it_is():
    """应答者区间：存活农民在哪一席就问哪一席（不写死座位 0），地主在座位 0 也照问。"""
    engine = _doudizhu_engine(
        hp=(4, 3, 1), identities=(ENEMY, ALLY, ALLY), principal=1, turn_seat=1
    )
    declare_death(engine, 2)  # 座位 2 = 农民
    players = [PassPlayer(), _RewardPlayer(OPTION_DRAW), PassPlayer()]
    _run_to_deaths(engine, players, 1)

    queries = _option_queries(engine)
    assert [query.actor for query in queries] == [1], "存活农民在座位 1 ⇒ 问座位 1"
    assert len(engine.state.player(1).hand) == 2, "摸到的牌进的是被问的那名农民"
    assert len(engine.state.player(0).hand) == 0, "地主没被问、也没摸牌"


def test_the_landlord_dying_does_not_trigger_the_peasant_reward():
    """触发只看死者身份：地主（敌）阵亡 ⇒ 存活农民不被问（同段分支零动作）。"""
    engine = _doudizhu_engine(hp=(4, 4, 1))
    declare_death(engine, 2)  # 座位 2 = 地主
    _run_to_deaths(engine, _players(), 1)

    assert _option_queries(engine) == [], "地主阵亡不发农民奖励"
    assert not [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is MoveReason.DRAW
    ], "也没有白摸牌"
    tail = engine.records[-1]
    assert engine.finished
    assert tail.kind == "game_end"
    assert (tail.side, tail.winners, tail.reason) == ("ally", (0, 1), "landlord_dead")


def test_a_full_hp_peasant_is_not_offered_the_recover_option():
    """满体力时「回复 1 点体力」**不提供**（候选与选项表里都没有它）。"""
    engine = _doudizhu_engine(hp=(4, 1, 4))  # 存活农民 0 满体力
    declare_death(engine, 1)
    _run_to_deaths(engine, _players(OPTION_DRAW), 1)

    queries = _option_queries(engine)
    assert len(queries) == 1
    query = queries[0]
    assert query.options == (OPTION_DRAW,), "满体力 ⇒ 只剩「摸 2 张牌」"
    assert OPTION_RECOVER not in query.options
    assert query.option_texts == {OPTION_DRAW: "摸 2 张牌"}
    assert [
        action.choice
        for action in query.legal_actions
        if isinstance(action, SelectOption)
    ] == [OPTION_DRAW]


def test_the_peasant_may_pass_the_reward():
    """可放弃：答 ``Pass`` ⇒ 不摸牌、不回复（两档都还在的受伤农民面前放弃）。"""
    engine = _doudizhu_engine(hp=(3, 1, 4))
    declare_death(engine, 1)
    _run_to_deaths(engine, _players(), 1)  # PassPlayer 对选项问句取 Pass

    queries = _option_queries(engine)
    assert len(queries) == 1
    assert any(isinstance(action, Pass) for action in queries[0].legal_actions), "放弃是合法候选"
    assert engine.state.player(0).hand == [], "放弃 ⇒ 不摸牌"
    assert engine.state.player(0).hp == 3, "放弃 ⇒ 不回复"
    assert not [
        record
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.RECOVER_VALUE
    ], "放弃不压 RECOVER 帧"
    assert not engine.finished, "地主与另一名农民都活着 ⇒ 对局继续"


def test_the_peasant_may_recover_one_hp_instead_of_drawing():
    """选「回复 1 点体力」：回复压 ``RECOVER`` 帧、在 ``DEATH_AFTER`` 之前结算、不摸牌。"""
    engine = _doudizhu_engine(hp=(3, 1, 4))
    declare_death(engine, 1)
    _run_to_deaths(engine, _players(OPTION_RECOVER), 1)

    queries = _option_queries(engine)
    assert len(queries) == 1
    assert engine.state.player(0).hp == 4, "回复 1 点体力真的落地"
    assert engine.state.player(0).hand == [], "选回复 ⇒ 不摸牌"
    assert not [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is MoveReason.DRAW
    ]
    recover = [
        record
        for record in engine.records
        if record.kind == "frame"
        and record.op == "push"
        and record.frame_kind is FrameKind.RECOVER
    ]
    assert len(recover) == 1, "回复压 RECOVER 帧"
    death = _death_frame(engine)
    death_after = next(
        record
        for record in engine.records
        if record.kind == "timing"
        and record.frame_id == death.frame_id
        and record.timing is Timing.DEATH_AFTER
    )
    recover_value = next(
        record
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.RECOVER_VALUE
    )
    assert recover_value.seq < death_after.seq, "回复子帧先于死亡段的 DEATH_AFTER 结算"


def test_no_reward_is_offered_when_no_peasant_is_alive():
    """无存活农民 ⇒ 不问（同批两名农民都阵亡，地主存活）。"""
    engine = _doudizhu_engine(hp=(1, 1, 4))
    declare_death(engine, 0)
    declare_death(engine, 1)  # 同批两名农民都阵亡
    _run_to_deaths(engine, _players(), 2)

    assert _option_queries(engine) == [], "没有存活农民 ⇒ 一条询问都不发"
    tail = engine.records[-1]
    assert engine.finished
    assert (tail.side, tail.winners, tail.reason) == ("enemy", (2,), "peasants_dead")


def test_the_reward_question_sits_between_death_on_and_death_after():
    """时机：询问与摸牌都落在 ``death_settle_cards`` —— ``DEATH_ON`` 之后、``DEATH_AFTER`` 之前。"""
    engine = _doudizhu_engine(hp=(3, 1, 4))
    declare_death(engine, 1)
    _run_to_deaths(engine, _players(OPTION_DRAW), 1)

    death = _death_frame(engine)
    timings = [
        record
        for record in engine.records
        if record.kind == "timing" and record.frame_id == death.frame_id
    ]
    on_seq = next(record.seq for record in timings if record.timing is Timing.DEATH_ON)
    after_seq = next(
        record.seq for record in timings if record.timing is Timing.DEATH_AFTER
    )
    query = next(
        record
        for record in engine.records
        if record.kind == "query" and record.query.kind == QueryKind.SELECT_OPTION
    )
    draw = next(
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is MoveReason.DRAW
    )
    assert on_seq < query.seq < draw.seq < after_seq, (
        "奖励在 death_settle_cards 的非 dispatch 步里结算（DEATH_ON 之后 / DEATH_AFTER 之前）"
    )
    assert [record.timing for record in timings] == [
        Timing.DEATH_BEFORE_START,
        Timing.DEATH_REVEAL_IDENTITY_AFTER,
        Timing.DEATH_ON,
        Timing.DEATH_AFTER,
    ], "PVE 用的 DEATH_STEPS 段序不变（没有为奖励加一段 dispatch）"


def test_the_reward_still_fires_when_the_landlord_dies_in_the_same_batch():
    """同批里地主也阵亡、终局已定 ⇒ 只要还有存活农民照样发；宣布在批次收口（询问之后）。"""
    engine = _doudizhu_engine(hp=(3, 1, 1))
    declare_death(engine, 1)  # 农民（外层：后结算）
    declare_death(engine, 2)  # 地主（内层：先结算）⇒ 两次死亡同批
    _run_to_deaths(engine, _players(OPTION_DRAW), 2)

    queries = _option_queries(engine)
    assert len(queries) == 1, "终局已定也照发农民奖励"
    assert queries[0].actor == 0, "问的是当时仍存活的农民"
    query_record = next(
        record
        for record in engine.records
        if record.kind == "query" and record.query.kind == QueryKind.SELECT_OPTION
    )
    tail = engine.records[-1]
    assert engine.finished
    assert tail.kind == "game_end"
    assert (tail.side, tail.winners, tail.reason) == ("ally", (0, 1), "landlord_dead")
    assert query_record.seq < tail.seq, "终局宣布在死亡批次收口（奖励询问之后）"
    assert len(engine.state.player(0).hand) == 2, "同批终局已定时奖励照常兑现"


def test_a_peasant_may_recover_after_the_landlord_died_in_the_same_batch():
    """同批终局已定也要把奖励**兑现完**：回复压 ``RECOVER`` 帧不被压栈守卫拒。"""
    engine = _doudizhu_engine(hp=(3, 1, 1))
    declare_death(engine, 1)
    declare_death(engine, 2)  # 地主同批阵亡 ⇒ 检测点已置终局
    _run_to_deaths(engine, _players(OPTION_RECOVER), 2)

    queries = _option_queries(engine)
    assert len(queries) == 1
    assert OPTION_RECOVER in queries[0].options, "受伤的存活农民仍可选回复"
    assert engine.state.player(0).hp == 4, "回复 1 点真的落地"
    assert len(
        [
            record
            for record in engine.records
            if record.kind == "frame"
            and record.op == "push"
            and record.frame_kind is FrameKind.RECOVER
        ]
    ) == 1, "回复压 RECOVER 帧（终局已定也照压）"
    tail = engine.records[-1]
    assert engine.finished
    assert (tail.side, tail.winners, tail.reason) == ("ally", (0, 1), "landlord_dead")


# ---------------------------------------------------------------------------
# 7) 技能载体与来源（spec §2.5 / Q16 / Q19）
#
# 落点 = 两条公开缝：① `sgs.effects` 的两张载体表（`activation_tier_of` /
# `priority_class_of`）；② `PveConfig.grants`（`kind="global"`）→ `Player.global_skills` →
# `SkillSourceKind.GLOBAL`（不产 delta、不受非锁定技失效影响）。
# ---------------------------------------------------------------------------


def test_the_mode_carrier_lands_on_the_hero_tier_in_both_tables():
    """``CarrierKind.MODE`` = 模式规则技能（不在任何武将牌上），两张表都归武将档。

    与 ``NPC`` / ``REALM`` 同姿态：**不是**一条新的排序档——模式规则技能与同座位的武将
    技能落同一张面、顺序归玩家（Q19）；单开一档会让地主的飞扬 / 跋扈莫名排到另一个子队列。
    """
    assert activation_tier_of(CarrierKind.MODE) is PriorityClass.HERO
    assert priority_class_of(CarrierKind.MODE) is PriorityClass.HERO


GLOBAL_SKILL = "hero.zhaoyun.longdan"
"""一条**非锁定**的真实技能 id（``kind="global"`` 的样本：判据样本不能是锁定技）。"""
GRANTED_SKILL = "hero.guanyu.wusheng"
"""同一条非锁定样本走 ``kind="skill"``——对照臂：它**会**被「非锁定技失效」挡住。"""
SUPPRESSOR = "hero.jie_guanyu.yijue"


def _doudizhu_with_grants(*grants: SkillGrant) -> RuleConfig:
    """斗地主变体 + 开局授予（``grants`` 进 header，座位 2 是地主 / 敌）。"""
    return RuleConfig(
        mode=Mode.PVE,
        player_count=3,
        pve=PveConfig(
            variant="doudizhu",
            identities=(ALLY, ALLY, ENEMY),
            principal=0,
            victory=PveVictory(kind=PveVictoryKind.ROUT),
            grants=grants,
        ),
    )


def test_a_global_grant_lands_on_the_global_skill_shelf_not_the_growth_slots():
    """``kind="global"`` 写 ``Player.global_skills``（来源 ``GLOBAL``）——不是技能 / 遗物槽。

    座位 2（地主）是 ``ENEMY`` 且**不是**主角：授予照样落地（遗物 / NPC 两条座位门不作用于它）。
    """
    engine = Engine.new_game(
        seed=20261119,
        rule_config=_doudizhu_with_grants(
            SkillGrant(seat=2, kind="global", id=GLOBAL_SKILL)
        ),
        pack=PACK,
    )

    landlord = engine.state.player(2)
    assert landlord.global_skills == [GLOBAL_SKILL]
    assert not landlord.granted_skills, "模式规则技能不是「获得」的技能"
    assert not landlord.relics, "模式规则技能也不是遗物"
    sources = {
        (instance.owner, instance.skill_id): instance.source.kind
        for instance in resolve_instances(engine.state)
    }
    assert sources[(2, GLOBAL_SKILL)] is SkillSourceKind.GLOBAL


def test_a_global_grant_adds_no_delta_at_all():
    """开局写入**直接写状态、不产 delta**：``seq=1`` 仍是 ``deck_shuffle``，尾部逐字节相同。"""
    granted = Engine.new_game(
        seed=20261119,
        rule_config=_doudizhu_with_grants(
            SkillGrant(seat=2, kind="global", id=GLOBAL_SKILL)
        ),
        pack=PACK,
    )
    plain = Engine.new_game(
        seed=20261119,
        rule_config=_doudizhu_with_grants(),
        pack=PACK,
    )

    assert granted.records[1].delta_type == "deck_shuffle", "seq = 1 必是初次洗牌"
    assert granted.records[1].seq == 1
    assert dump_journal(granted.records[1:]) == dump_journal(plain.records[1:]), (
        "全局授予不落 delta：header 之后两条记录流必须逐字节相同"
    )
    assert dump_journal(granted.records[:1]) != dump_journal(plain.records[:1]), (
        "授予本身进 header（否则录像重建不出同一场）"
    )


def test_a_global_skill_sits_out_the_non_locked_skill_suppression():
    """来源 ``GLOBAL`` 在永不失效集合里：同座位的非锁定**获得**技被挡，全局规则技能照旧在。

    对照臂（``GRANTED_SKILL`` 走 ``kind="skill"``）证明这次失效**真的**生效了——不然这条
    断言只会证明"失效没落上"。
    """
    engine = Engine.new_game(
        seed=20261119,
        rule_config=_doudizhu_with_grants(
            SkillGrant(seat=2, kind="skill", id=GRANTED_SKILL),
            SkillGrant(seat=2, kind="global", id=GLOBAL_SKILL),
        ),
        pack=PACK,
    )
    engine.suppress_skills(2, SUPPRESSOR)

    instances = {
        (instance.owner, instance.skill_id): instance.source.kind
        for instance in resolve_instances(engine.state)
    }
    assert (2, GRANTED_SKILL) not in instances, "非锁定获得技确实被这次失效挡住"
    assert instances[(2, GLOBAL_SKILL)] is SkillSourceKind.GLOBAL, (
        "GLOBAL 在 _NEVER_SUPPRESSED_SOURCES 里（不受非锁定技失效影响）"
    )

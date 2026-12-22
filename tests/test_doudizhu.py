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

AI 适配回归（doudizhu 票 11 / spec §4 / `docs/agents/ai-adaptation.md` §2）在文末第 9 段：
≥32 局斗地主专属种子批的四判据（跑完 / 终局与 ``solve_doudizhu_outcome`` 一致 / 零非法应答 /
可回放）+ `_HOSTILITY` **相对观察者**的关系用例（AI 农民不打另一农民、打地主；AI 地主打农民）。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from sgs.agents import (
    HeuristicPlayer,
    TapePlayer,
    features as feature_module,
    heuristic as heuristic_scoring,
    is_designation_use,
    is_structural_answer,
    is_structured_activation,
    tape_from_journal,
    weights as weight_module,
)
from sgs.data import (
    MODE_SITE_SLOTS,
    MODE_SITES,
    DataLoadError,
    Identity,
    Mode,
    PveConfig,
    PveSeat,
    PveVictory,
    PveVictoryKind,
    RuleConfig,
    SkillGrant,
    hero_by_id,
    load_content_pack,
    validate_rule_config,
)
from sgs.effects import (
    CarrierKind,
    ModifierContext,
    ModifierPoint,
    PriorityClass,
    activation_tier_of,
    apply_modifiers,
    check_count,
    legal_actions_for,
    priority_class_of,
)
from sgs.engine import (
    Engine,
    Header,
    Victory,
    ai_stream,
    dump_journal,
    read_journal,
    record_json,
    solve_doudizhu_outcome,
    solve_pve_outcome,
)
from sgs.skills import (
    CATALOG,
    SkillSourceKind,
    mark_skill_used_this_turn,
    resolve_instances,
    skill_used_this_turn,
)
from sgs.state import (
    ActivateSkill,
    FrameKind,
    MoveReason,
    Pass,
    Phase,
    PlayPhaseQuery,
    PlayerView,
    QueryKind,
    SelectCards,
    SelectOption,
    UseCard,
    Zone,
    ZoneRef,
    project,
)
from sgs.timing import Timing

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from support import (
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    declare_death,
    deck_excluding,
    ran_timing,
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


# ---------------------------------------------------------------------------
# 8) 地主专属技能：飞扬 / 跋扈（spec §1.3 / §2.5 / Q6 / Q7；验收 A5 / A6）
#
# 落点 = 两条公开缝：① `CATALOG` 的声明（载体 / 锁定 / 全局授予的实例来源）；②
# `Engine.from_state` 的人为局面 + 记录流（`PHASE_JUDGE` 派发点 / 手牌与判定区搬牌 /
# 准备阶段摸牌 / `COUNT_LIMIT` 链）。
# ---------------------------------------------------------------------------

SKILL_PACK = load_content_pack(deck_profile="standard_108")
"""技能段显式选 108 档：``basic_53`` 没有延时锦囊（判定区铺不出牌）。"""

FEIYANG = "mode.doudizhu.feiyang"
BAHU = "mode.doudizhu.bahu"
"""两条地主专属技能（模式规则技能：`carrier = CarrierKind.MODE`、来源 GLOBAL）。"""


def _landlord_state(
    *,
    hand=(),
    judge=(),
    equip=(),
    global_skills=(FEIYANG,),
    granted_skills=(),
    turn_seat=2,
    hp=(4, 4, 4),
    phase=None,
):
    """三座斗地主局面：座位 2 = 地主（敌），手牌 / 判定区 / 装备都挂在它身上。"""
    used = (*hand, *judge, *equip)
    state = build_state(
        pack=SKILL_PACK,
        seats=[
            SeatSpec(hp=hp[0], hp_max=4, identity=ALLY),
            SeatSpec(hp=hp[1], hp_max=4, identity=ALLY),
            SeatSpec(
                hp=hp[2],
                hp_max=4,
                identity=ENEMY,
                hand=tuple(hand),
                judge=tuple(judge),
                equip=tuple(equip),
            ),
        ],
        deck=deck_excluding(SKILL_PACK, *used),
        turn_seat=turn_seat,
        phase=phase,
        rule_config=validate_rule_config(
            {
                "mode": "pve",
                "player_count": 3,
                # 地主先手（spec §1.1）：`_start` 的 `_first_seat()` 对 PvE 读
                # `rule_config.first_seat`，不读 `GameState.turn_seat`。
                "first_seat": turn_seat,
                "pve": _doudizhu_pve(
                    identities=["ally", "ally", "enemy"], principal=0
                ),
            }
        ),
    )
    state.player(2).global_skills = list(global_skills)
    state.player(2).granted_skills = list(granted_skills)
    return state


def _landlord_engine(**kwargs):
    return Engine.from_state(_landlord_state(**kwargs), seed=1)


class _FeiyangPlayer:
    """脚本：飞扬的激活询问按 ``activate`` 答；两个选牌步按区交指定的牌。"""

    def __init__(self, *, activate=True, cost=(), judge=()):
        self.activate = activate
        self.cost = tuple(cost)
        self.judge = tuple(judge)
        self.activations: list = []
        self.selections: list = []

    def respond(self, query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == FEIYANG:
            self.activations.append(query)
            if self.activate:
                return next(
                    action
                    for action in query.legal_actions
                    if isinstance(action, ActivateSkill) and action.skill_id == FEIYANG
                )
            return next(
                action for action in query.legal_actions if isinstance(action, Pass)
            )
        if query.kind == QueryKind.SELECT_CARDS:
            self.selections.append(query)
            zone = query.slots[0].ref.zone if query.slots else None
            wanted = set(self.judge if zone is Zone.JUDGE else self.cost)
            picks = tuple(
                index
                for index, slot in enumerate(query.slots)
                if slot.card is not None and slot.card.card_id in wanted
            )
            return SelectCards(picks=picks, answers_seq=query.seq)
        return PassPlayer().respond(query)


def _query_records(engine, *, skill_id=FEIYANG):
    return [
        record
        for record in engine.records
        if record.kind == "query"
        and record.query.kind == QueryKind.SKILL_ACTIVATION
        and record.query.skill_id == skill_id
    ]


def _card_moves(engine, *, reason=None, from_zone=None):
    return [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and (reason is None or record.reason is reason)
        and (from_zone is None or record.from_zone == from_zone)
    ]


def _prepare_actors(engine):
    """记录流里已经落过的 ``PHASE_PREPARE`` 时机各是谁的准备阶段（按先后）。"""
    return [
        record.actor
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.PHASE_PREPARE
    ]


def test_feiyang_offers_the_landlord_a_chance_before_any_judgment_resolves():
    """飞扬：判定阶段开始时先问一次（非锁定、可 Pass），代价弃 2 手牌、效果弃判定区 1 张。

    两张判定区牌时由**发动者选**哪一张被弃置；另一张照常进入判定结算（且整段判定发生在
    飞扬之后——派发点在 `_phase_judge` 的入口、任何 RESOLVE 帧之前）。
    """
    hand = tuple(cards_of_type(SKILL_PACK, "dodge")[:2])
    chosen = cards_of_type(SKILL_PACK, "indulgence")[0]
    kept = cards_of_type(SKILL_PACK, "lightning")[0]
    engine = _landlord_engine(hand=hand, judge=(chosen, kept))
    player = _FeiyangPlayer(cost=hand, judge=(chosen,))
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), player],
        lambda e: ran_timing(e, Timing.PHASE_DRAW_START),
    )

    assert len(player.activations) == 1, "判定阶段开始时给地主一次机会"
    activation = player.activations[0]
    assert activation.timing is Timing.PHASE_JUDGE
    assert activation.actor == 2, "问的是地主本人"
    assert any(isinstance(action, Pass) for action in activation.legal_actions), (
        "非锁定：可以放弃"
    )
    assert len(player.selections) == 2, "两步选牌：代价 2 张手牌 → 判定区 1 张"

    assert engine.state.player(2).hand == [], "代价：弃 2 张手牌"
    assert set(hand) | {chosen} <= set(engine.state.discard), "代价与飞扬弃的那张进弃牌堆"

    discarded = {
        card.card_id
        for record in _card_moves(engine, reason=MoveReason.DISCARD)
        for card in record.cards
    }
    assert set(hand) | {chosen} <= discarded, "弃置用 MoveReason.DISCARD（弃置类效果照常触发）"

    judge_discard = _card_moves(
        engine, reason=MoveReason.DISCARD, from_zone=ZoneRef(Zone.JUDGE, 2)
    )
    assert [card.card_id for record in judge_discard for card in record.cards] == [chosen], (
        "判定区选择：弃的是发动者选中的那张，不是引擎默认先判的那张"
    )

    judgment = _card_moves(
        engine, reason=MoveReason.LOSE, from_zone=ZoneRef(Zone.JUDGE, 2)
    )
    assert [card.card_id for record in judgment for card in record.cards] == [kept], (
        "另一张照常进入判定结算"
    )

    activation_seq = _query_records(engine)[0].seq
    discard_seq = judge_discard[0].seq
    judgment_seq = judgment[0].seq
    first_resolve = next(
        record
        for record in engine.records
        if record.kind == "frame"
        and record.op == "push"
        and record.frame_kind is FrameKind.RESOLVE
    )
    assert activation_seq < discard_seq < judgment_seq < first_resolve.seq, (
        "飞扬在任何判定结算之前（判定 RESOLVE 帧还没压）"
    )


def test_feiyang_is_not_offered_without_a_card_in_the_judge_zone():
    """判定区无牌 ⇒ 条件不成立，连「是否发动」都不问（不发没有候选的询问）。"""
    hand = tuple(cards_of_type(SKILL_PACK, "dodge")[:2])
    engine = _landlord_engine(hand=hand, judge=())
    player = _FeiyangPlayer(cost=hand)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), player],
        lambda e: ran_timing(e, Timing.PHASE_DRAW_START),
    )

    assert player.activations == []
    assert player.selections == []
    assert list(engine.state.player(2).hand) == list(hand), "没有白弃手牌"


def test_feiyang_is_not_offered_with_fewer_than_two_hand_cards():
    """手牌 < 2 ⇒ 付不起代价，条件不成立（判定区那张照常被判定）。"""
    hand = (cards_of_type(SKILL_PACK, "dodge")[0],)
    judge = cards_of_type(SKILL_PACK, "indulgence")[0]
    engine = _landlord_engine(hand=hand, judge=(judge,))
    player = _FeiyangPlayer(cost=hand, judge=(judge,))
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), player],
        lambda e: ran_timing(e, Timing.PHASE_DRAW_START),
    )

    assert player.activations == [], "手牌 1 张 ⇒ 不问是否发动"
    assert list(engine.state.player(2).hand) == list(hand)
    assert [
        card.card_id
        for record in _card_moves(
            engine, reason=MoveReason.LOSE, from_zone=ZoneRef(Zone.JUDGE, 2)
        )
        for card in record.cards
    ] == [judge], "没有飞扬，判定照常结算"


def test_feiyang_is_limited_to_once_per_turn():
    """「每回合限 1 次」= `_TURN_USED` 位：已落位 ⇒ 本回合不再问；回合末复位。"""
    hand = tuple(cards_of_type(SKILL_PACK, "dodge")[:2])
    judge = cards_of_type(SKILL_PACK, "indulgence")[0]

    used_state = _landlord_state(hand=hand, judge=(judge,))
    mark_skill_used_this_turn(used_state, 2, FEIYANG)
    used_engine = Engine.from_state(used_state, seed=1)
    used_player = _FeiyangPlayer(cost=hand, judge=(judge,))
    run_queries(
        used_engine,
        [PassPlayer(), PassPlayer(), used_player],
        lambda e: ran_timing(e, Timing.PHASE_DRAW_START),
    )
    assert used_player.activations == [], "本回合已用过 ⇒ 判定区有牌也不问"
    assert [
        card.card_id
        for record in _card_moves(
            used_engine, reason=MoveReason.LOSE, from_zone=ZoneRef(Zone.JUDGE, 2)
        )
        for card in record.cards
    ] == [judge], "判定区那个牌照常被判定"

    engine = _landlord_engine(hand=hand, judge=(judge,))
    player = _FeiyangPlayer(cost=hand, judge=(judge,))
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), player],
        lambda e: ran_timing(e, Timing.PHASE_DRAW_START),
    )
    assert skill_used_this_turn(engine.state, 2, FEIYANG) is True, "用后落本回合已用位"
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), player],
        lambda e: ran_timing(e, Timing.TURN_AFTER_END),
    )
    assert skill_used_this_turn(engine.state, 2, FEIYANG) is False, "回合末复位"


def test_feiyang_may_be_declined_with_pass():
    """非锁定：答 `Pass` ⇒ 零副作用（不弃手牌、判定区那张照常被判定）。"""
    hand = tuple(cards_of_type(SKILL_PACK, "dodge")[:2])
    judge = cards_of_type(SKILL_PACK, "indulgence")[0]
    engine = _landlord_engine(hand=hand, judge=(judge,))
    player = _FeiyangPlayer(activate=False, cost=hand, judge=(judge,))
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), player],
        lambda e: ran_timing(e, Timing.PHASE_DRAW_START),
    )

    assert len(player.activations) == 1, "问过一次（Pass 是合法候选）"
    assert player.selections == [], "放弃 ⇒ 一步选牌都不走"
    assert list(engine.state.player(2).hand) == list(hand), "没有弃手牌"
    assert skill_used_this_turn(engine.state, 2, FEIYANG) is False, "放弃不算用过"
    assert [
        card.card_id
        for record in _card_moves(
            engine, reason=MoveReason.LOSE, from_zone=ZoneRef(Zone.JUDGE, 2)
        )
        for card in record.cards
    ] == [judge], "放弃飞扬 ⇒ 判定区那张照常被判定"


def test_feiyang_cost_is_a_normal_discard_that_related_skills_can_react_to():
    """代价走**正常弃置**（``MoveReason.DISCARD``）⇒「失去牌后」类技能照常被问（界【连营】）。

    同时钉重入纪律：代价那批牌内联派发钩子并挂起后，续跑不重搬（手牌仍恰好为空）。
    """
    lianying = "hero.jie_luxun.lianying"
    hand = tuple(cards_of_type(SKILL_PACK, "dodge")[:2])
    judge = cards_of_type(SKILL_PACK, "indulgence")[0]
    engine = _landlord_engine(hand=hand, judge=(judge,), granted_skills=(lianying,))
    player = _FeiyangPlayer(cost=hand, judge=(judge,))
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), player],
        lambda e: ran_timing(e, Timing.PHASE_DRAW_START),
    )

    queries = [record.query for record in engine.records if record.kind == "query"]
    assert any(
        query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == lianying
        for query in queries
    ), "弃掉最后两张手牌 ⇒ 界【连营】照常被问（弃置类效果没有被吞掉）"
    assert engine.state.player(2).hand == [], "续跑没有把代价重复弃置"
    assert set(hand) <= set(engine.state.discard)
    assert engine.state.player(2).judge == [], "挂起续跑后效果照常结算"


def test_feiyang_survives_non_locked_skill_suppression():
    """来源 GLOBAL ⇒ 不受非锁定技能失效影响（A5：「不受非锁定技能失效」）。"""
    hand = tuple(cards_of_type(SKILL_PACK, "dodge")[:2])
    judge = cards_of_type(SKILL_PACK, "indulgence")[0]
    engine = _landlord_engine(hand=hand, judge=(judge,))
    engine.suppress_skills(2, SUPPRESSOR)
    player = _FeiyangPlayer(cost=hand, judge=(judge,))
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), player],
        lambda e: ran_timing(e, Timing.PHASE_DRAW_START),
    )

    assert len(player.activations) == 1, "GLOBAL 来源不受非锁定技失效影响（照常发动）"
    assert engine.state.player(2).hand == [], "照样弃了 2 张手牌"
    assert engine.state.player(2).judge == [], "照样弃了判定区那张"


def test_a_skipped_judge_phase_does_not_dispatch_phase_judge():
    """被【神速】跳过的判定阶段**没有开始** ⇒ PHASE_JUDGE 派发整段不发生、判定区的牌保留。"""
    hand = tuple(cards_of_type(SKILL_PACK, "dodge")[:2])
    judge = cards_of_type(SKILL_PACK, "indulgence")[0]
    engine = _landlord_engine(hand=hand, judge=(judge,))
    engine.skip_judge_phase(2)
    player = _FeiyangPlayer(cost=hand, judge=(judge,))
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), player],
        lambda e: ran_timing(e, Timing.PHASE_DRAW_START),
    )

    assert player.activations == [], "跳过判定阶段 ⇒ 不问飞扬"
    assert not ran_timing(engine, Timing.PHASE_JUDGE)
    assert judge in engine.state.player(2).judge, "判定区的牌保留"
    assert list(engine.state.player(2).hand) == list(hand), "也没有弃手牌"


# ---------------------------------------------------------------------------
# 跋扈（A6）
# ---------------------------------------------------------------------------


QINGJIAN = "hero.jie_xiahoudun.qingjian"
"""「获得牌后」类的真实相关技能（界夏侯惇【清俭】）：证跋扈的摸牌走正常摸牌结算。"""


def test_the_doudizhu_mode_skills_carry_the_mode_carrier_and_their_locks():
    """两条都是 ``CarrierKind.MODE``（不在任何武将牌上）；飞扬非锁定、跋扈锁定。"""
    feiyang = CATALOG[FEIYANG]
    bahu = CATALOG[BAHU]

    assert (feiyang.carrier, feiyang.locked) == (CarrierKind.MODE, False)
    assert (bahu.carrier, bahu.locked) == (CarrierKind.MODE, True)
    assert [hook.timing for hook in feiyang.hooks] == [Timing.PHASE_JUDGE]
    assert [hook.timing for hook in bahu.hooks] == [Timing.PHASE_PREPARE]
    assert [modifier.point for modifier in bahu.modifiers] == [
        ModifierPoint.COUNT_LIMIT
    ]

    state = _landlord_state(hand=(), judge=(), global_skills=(FEIYANG, BAHU))
    sources = {
        (instance.owner, instance.skill_id): instance.source.kind
        for instance in resolve_instances(state)
    }
    assert sources[(2, FEIYANG)] is SkillSourceKind.GLOBAL
    assert sources[(2, BAHU)] is SkillSourceKind.GLOBAL


def test_bahu_draws_one_card_at_the_prepare_phase():
    """锁定技 ①：**你的**准备阶段开始时立即摸 1 张（`draw_for_hand`，正常摸牌）。"""
    engine = _landlord_engine(global_skills=(BAHU,), hand=(), judge=())
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: e.pending is None
        and ran_timing(e, Timing.PHASE_PREPARE)
        and len(e.state.player(2).hand) == 1,
    )

    assert len(engine.state.player(2).hand) == 1, "准备阶段开始时摸 1 张"
    draws = _card_moves(
        engine, reason=MoveReason.DRAW, from_zone=ZoneRef(Zone.DECK)
    )
    assert len(draws) == 1
    assert draws[0].to_zone == ZoneRef(Zone.HAND, 2)
    assert len(draws[0].cards) == 1


def test_bahu_only_draws_in_the_owners_own_prepare_phase():
    """评审修复：【跋扈】① 只在自己的准备阶段摸 1 张——两个农民座位的准备阶段都不摸。

    先手设为农民座位 0 ⇒ 第 1 轮先后经过农民 0 / 农民 1 / 地主 2 的**三个**准备阶段；
    前两个阶段地主手里必须一张都不多（旧实现缺 owner/turn 自校 ⇒ 每个座位的准备阶段
    都会摸一张），第三个（地主自己的）才摸到那 1 张。
    """
    engine = _landlord_engine(
        global_skills=(BAHU,), hand=(), judge=(), turn_seat=0
    )
    players = [PassPlayer(), PassPlayer(), PassPlayer()]

    def _run_until_prepares(count: int) -> None:
        run_queries(
            engine,
            players,
            lambda e: e.pending is None and len(_prepare_actors(e)) == count,
        )

    _run_until_prepares(1)
    assert _prepare_actors(engine) == [0], "先手是农民座位 0"
    assert engine.state.player(2).hand == [], (
        "农民 0 的准备阶段：地主的【跋扈】不摸牌（`source` 不是持有者）"
    )

    _run_until_prepares(2)
    assert _prepare_actors(engine) == [0, 1]
    assert engine.state.player(2).hand == [], (
        "农民 1 的准备阶段：地主的【跋扈】也不摸牌"
    )

    _run_until_prepares(3)
    assert _prepare_actors(engine) == [0, 1, 2]
    assert len(engine.state.player(2).hand) == 1, (
        "地主自己的准备阶段：跋扈照常摸 1 张"
    )
    draws = [
        record
        for record in _card_moves(engine, reason=MoveReason.DRAW)
        if record.to_zone == ZoneRef(Zone.HAND, 2)
    ]
    assert len(draws) == 1 and len(draws[0].cards) == 1, "整段只摸到这一张"


def test_bahu_draw_is_a_normal_draw_that_related_skills_can_respond_to():
    """「可被相关技能影响」：摸牌算「获得牌」⇒ 界夏侯惇【清俭】照常被问一次。"""
    engine = _landlord_engine(
        global_skills=(BAHU,), granted_skills=(QINGJIAN,), hand=(), judge=()
    )
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: ran_timing(e, Timing.PHASE_DRAW_START),
    )

    assert len(engine.state.player(2).hand) == 1, "跋扈照常摸到那张牌"
    queries = [record.query for record in engine.records if record.kind == "query"]
    assert [(query.kind, query.skill_id) for query in queries] == [
        (QueryKind.SKILL_ACTIVATION, QINGJIAN)
    ], "「获得牌后」的钩子看到了这次摸牌（清俭在准备阶段被问）"
    assert queries[0].timing is Timing.MOVE_AFTER
    assert queries[0].actor == 2


def test_bahu_raises_the_slash_limit_by_one_and_stacks():
    """锁定技 ②：`COUNT_LIMIT` 只给持有者的【杀】+1（加式、`None` 无限保留）。"""
    state = _landlord_state(
        global_skills=(BAHU,), hand=(), judge=(), phase=Phase.PLAY
    )
    slash = state.card(cards_of_type(SKILL_PACK, "slash")[0])
    dodge = state.card(cards_of_type(SKILL_PACK, "dodge")[0])
    ctx = ModifierContext(subject=2, card=slash)

    assert apply_modifiers(ModifierPoint.COUNT_LIMIT, state, ctx, 1) == 2, "额定 +1"
    assert apply_modifiers(ModifierPoint.COUNT_LIMIT, state, ctx, 2) == 3, "加式叠加"
    assert apply_modifiers(ModifierPoint.COUNT_LIMIT, state, ctx, None) is None, (
        "`None`（无次数限制）原样保留"
    )
    assert (
        apply_modifiers(
            ModifierPoint.COUNT_LIMIT, state, ModifierContext(subject=2, card=dodge), 1
        )
        == 1
    ), "只改【杀】族"
    assert (
        apply_modifiers(
            ModifierPoint.COUNT_LIMIT, state, ModifierContext(subject=0, card=slash), 1
        )
        == 1
    ), "只改持有者本人的次数"

    state.player(2).card_use_counts["slash"] = 1
    assert check_count(state, 2, slash) is False, "已用 1 张 ⇒ 额定 1+1=2，还能再用 1 张"
    state.player(2).card_use_counts["slash"] = 2
    assert check_count(state, 2, slash) is True, "用满 2 张 ⇒ 超额"


def test_bahu_keeps_the_crossbow_unlimited():
    """【诸葛连弩】把【杀】改成无限 ⇒ 跋扈的 +1 不把 `None` 变成数字。"""
    crossbow = cards_of_type(SKILL_PACK, "crossbow")[0]
    state = _landlord_state(global_skills=(BAHU,), equip=(crossbow,))
    slash = state.card(cards_of_type(SKILL_PACK, "slash")[0])

    assert (
        apply_modifiers(
            ModifierPoint.COUNT_LIMIT,
            state,
            ModifierContext(subject=2, card=slash),
            1,
        )
        is None
    ), "连弩 + 跋扈 ⇒ 仍是无限"
    assert check_count(state, 2, slash) is False


# ---------------------------------------------------------------------------
# 9) AI 适配与种子回归（spec §4 / docs/agents/ai-adaptation.md §2；验收 A11）
#
# 四判据（与 `tests/test_all_ai_games.py` 的 108 基准组同一根尺）：
# ① 跑完（必达 game_end、不以平局收场）；
# ② 终局与 `solve_doudizhu_outcome` 一致（用终局存活集合重算，逐字段比对）；
# ③ 零非法应答（每次应答都在候选集合 / 清单 / 附带指定池里）；
# ④ 可回放（journal → `read_journal` → 磁带 → header 重建同一条记录流）。
#
# 两 AI 席用启发式（`ai:<seat>` 子流）；人类席（座位 0）用一个**确定性**驱动
# （`PassPlayer`：出牌阶段直接结束、其余取最小合法应答），故整批不依赖人类输入。
# 地主席位由种子派生（`seed % 3`）⇒ 三张座位各坐一次地主、AI 农民 / AI 地主两边都覆盖。
# ---------------------------------------------------------------------------

AI_PACK = load_content_pack()
"""斗地主批测用**默认牌堆**（票 01 起 = ``standard_ex_160``）。"""

DOUDIZHU_SEEDS: tuple[int, ...] = tuple(range(9100, 9132))
"""斗地主专属种子批：**9100..9131，32 局**。

这条带只服斗地主变体的**机械判据**（四判据 + 关系用例），不判 verdict、不打胜率
（同 `docs/agents/ai-versions.md` §3 的 PvE 批测带口径）。它避开已登记的带
（趋势带 / 实机带 / PvE 9000..9031 / PvE 基准 6101..6106），由下面的
:func:`test_the_doudizhu_seed_batch_is_thirty_two_seeds_that_miss_the_registered_bands` 钉住。
"""

DOUDIZHU_PLAYERS = 3
HUMAN_SEAT = 0
"""人类席（本批的确定性驱动）：另外两席 = AI 席（启发式）。"""

DOUDIZHU_HEROES: tuple[str, ...] = ("liubei", "caocao", "sunquan")
"""逐座位武将（固定三将，与种子无关）：种子只翻地主席位与牌堆。"""


def _doudizhu_seed_config(seed: int) -> RuleConfig:
    """每颗种子一份**完整**斗地主配置（spec §2.2）：地主席位 = ``seed % 3``。

    - ``first_seat`` = 地主座位（先手）；
    - 地主席 ``hp_max_bonus=1``、``hp`` = 武将体力 + 1（有效上限与初始体力各 +1）；
    - 地主两条技能走 ``kind="global"``（``Player.global_skills``，不占技能预算）；
    - ``principal`` = 最低座号的农民（占位；斗地主求解器不读它）。
    """
    landlord = seed % 3
    identities = tuple(ENEMY if seat == landlord else ALLY for seat in range(3))
    seats = tuple(
        _doudizhu_seat(seat, hero_id, landlord)
        for seat, hero_id in enumerate(DOUDIZHU_HEROES)
    )
    grants = tuple(
        SkillGrant(seat=landlord, kind="global", id=skill_id)
        for skill_id in (FEIYANG, BAHU)
    )
    return RuleConfig(
        player_count=DOUDIZHU_PLAYERS,
        mode=Mode.PVE,
        first_seat=landlord,
        pve=PveConfig(
            variant="doudizhu",
            identities=identities,
            principal=min(seat for seat, side in enumerate(identities) if side is ALLY),
            victory=PveVictory(kind=PveVictoryKind.ROUT),
            seats=seats,
            grants=grants,
        ),
    )


def _doudizhu_seat(seat: int, hero_id: str, landlord: int) -> PveSeat:
    """一座的 ``PveSeat``：地主座位体力与体力上限各 +1（有效上限走 ``hp_max_bonus``）。"""
    hero = hero_by_id(hero_id, pack_id=AI_PACK.pack_id)
    assert hero is not None, f"批测武将 {hero_id!r} 不在武将表里"
    base = hero.hp_max if hero.hp is None else hero.hp
    bonus = 1 if seat == landlord else 0
    return PveSeat(hero=hero_id, hp=base + bonus, hp_max=hero.hp_max, hp_max_bonus=bonus)


class _DoudizhuAnswerScan:
    """判据③的扫描器：每次应答要么在候选集合内、要么是按清单 / 附带池填的复合动作。

    与 ``test_all_ai_games._IllegalAnswerScan`` 同一口径（`spec.md` §3 的"候选 = 接受"
    唯一让开处）；`is_structural_answer` 与引擎 ``submit`` 那道闸同一形状谓词。
    """

    def __init__(self, inner) -> None:
        self._inner = inner
        self.answers = 0
        self.illegal = 0

    def respond(self, query):
        action = self._inner.respond(query)
        self.answers += 1
        if (
            action not in query.legal_actions
            and not is_structured_activation(query, action)
            and not is_designation_use(query, action)
            and not is_structural_answer(query, action)
        ):
            self.illegal += 1
        return action


def _doudizhu_participants(seed: int) -> list[_DoudizhuAnswerScan]:
    """两 AI 席 = 启发式（``ai:<seat>`` 子流），人类席 = 确定性 `PassPlayer`。"""
    return [
        _DoudizhuAnswerScan(
            PassPlayer() if seat == HUMAN_SEAT else HeuristicPlayer(ai_stream(seed, seat))
        )
        for seat in range(DOUDIZHU_PLAYERS)
    ]


def _assert_doudizhu_outcome_matches_solver(engine: Engine) -> None:
    """判据②：宣布的终局 = 用终局存活集合重算 ``solve_doudizhu_outcome`` 的答案。"""
    config = engine.state.rule_config.pve
    assert config is not None and config.variant == "doudizhu"
    alive = frozenset(player.seat for player in engine.state.players if player.alive)
    expected = solve_doudizhu_outcome(config=config, alive=alive)
    outcome = engine.pending_outcome
    assert engine.finished and outcome is not None, "局必须真的收掉"
    assert expected is not None, "终局存活集合重算不出胜负 ⇒ 引擎提前/错时收兵"
    assert (outcome.side, outcome.winners, outcome.reason) == (
        expected.side,
        expected.winners,
        expected.reason,
    ), "宣布的终局与斗地主纯求解器不一致"
    tail = engine.records[-1]
    assert tail.kind == "game_end", f"终局记录必须是流里最后一条，实得 {tail.kind}"
    assert (tail.side, tuple(tail.winners), tail.reason) == (
        expected.side,
        expected.winners,
        expected.reason,
    )


def test_the_doudizhu_seed_batch_is_thirty_two_seeds_that_miss_the_registered_bands() -> None:
    """种子批本身是验收内容：32 颗、互异、避开已登记的带、三张地主席位都坐到。"""
    assert DOUDIZHU_SEEDS == tuple(range(9100, 9132))
    assert len(set(DOUDIZHU_SEEDS)) == 32
    registered = {
        "趋势带 104..231": range(104, 232),
        "趋势带 1000..1511": range(1000, 1512),
        "趋势带 2000..2319": range(2000, 2320),
        "趋势带 3000..3211": range(3000, 3212),
        "趋势带 4000..4127": range(4000, 4128),
        "趋势带 5000..5127": range(5000, 5128),
        "实机带 7001..7099": range(7001, 7100),
        "PvE 批测带 9000..9031": range(9000, 9032),
        "PvE 基准种子 6101..6106": range(6101, 6107),
    }
    for label, band in registered.items():
        assert set(DOUDIZHU_SEEDS).isdisjoint(band), f"斗地主批测带与{label}重叠"
    assert {seed % 3 for seed in DOUDIZHU_SEEDS} == {0, 1, 2}, "三张地主席位都要坐到"


def test_the_doudizhu_batch_configs_carry_the_spec_shape() -> None:
    """整批配置都是 spec §2.2 的形状：variant / 先手 / 座位表 / 地主 +1 / 两条 GLOBAL 授予。"""
    for seed in DOUDIZHU_SEEDS:
        rule = _doudizhu_seed_config(seed)
        pve = rule.pve
        landlord = seed % 3

        assert pve is not None and pve.variant == "doudizhu"
        assert (rule.mode, rule.player_count) == (Mode.PVE, DOUDIZHU_PLAYERS)
        assert rule.first_seat == landlord, "地主先手"
        assert pve.identities == tuple(
            ENEMY if seat == landlord else ALLY for seat in range(3)
        ), "1 名地主（敌）+ 2 名农民（友）"
        assert pve.principal == min(
            seat for seat, side in enumerate(pve.identities) if side is ALLY
        ), "principal = 最低座号的农民（占位）"
        assert pve.victory.kind is PveVictoryKind.ROUT
        assert len(pve.seats) == DOUDIZHU_PLAYERS

        for seat, spec in enumerate(pve.seats):
            hero = hero_by_id(DOUDIZHU_HEROES[seat], pack_id=AI_PACK.pack_id)
            assert hero is not None
            base = hero.hp_max if hero.hp is None else hero.hp
            expected_bonus = 1 if seat == landlord else 0
            assert spec.hero == DOUDIZHU_HEROES[seat]
            assert spec.hp_max == hero.hp_max
            assert spec.hp_max_bonus == expected_bonus, "只有地主席体力上限 +1"
            assert spec.hp == base + expected_bonus, "地主席初始体力同样 +1"

        assert pve.grants == tuple(
            SkillGrant(seat=landlord, kind="global", id=skill_id)
            for skill_id in (FEIYANG, BAHU)
        ), "地主的飞扬 / 跋扈走 kind=global（写 Player.global_skills、不占技能预算）"


@pytest.mark.parametrize("seed", DOUDIZHU_SEEDS)
def test_the_doudizhu_heuristic_batch_finishes_consistently_and_replays(
    seed: int, tmp_path
) -> None:
    """四判据逐种子复核（spec §4 / `docs/agents/ai-adaptation.md` §2 / 验收 A11）。"""
    rule = _doudizhu_seed_config(seed)
    engine = Engine.new_game(seed=seed, rule_config=rule, pack=AI_PACK)
    scans = _doudizhu_participants(seed)

    engine.run(scans)

    # ① 跑完：必达 game_end、不以平局收场
    assert engine.finished, f"seed={seed} 没跑到终局"
    tail = engine.records[-1]
    assert tail.kind == "game_end", f"seed={seed} 最后一条记录不是 game_end"
    assert tail.result == "winner", f"seed={seed} 以 {tail.result} 收场（斗地主无平局）"
    # ② 终局与 solve_doudizhu_outcome 一致
    _assert_doudizhu_outcome_matches_solver(engine)
    # ③ 零非法应答
    assert all(scan.illegal == 0 for scan in scans), (
        f"seed={seed} 出现了候选集合之外的应答（逐座位次数："
        f"{[scan.illegal for scan in scans]}）"
    )
    assert sum(scan.answers for scan in scans) > 0, (
        f"seed={seed} 整局没有任何应答（断言不空转）"
    )
    # ④ 可回放：journal → 唯一反序列化器 → 磁带 → header 重建同一条记录流
    path = tmp_path / f"doudizhu-{seed}.jsonl"
    path.write_text(engine.journal(), encoding="utf-8", newline="")
    records = read_journal(path)
    header = records[0]
    replayed_seed, tape = tape_from_journal(records)
    assert replayed_seed == seed and tape, f"seed={seed} 的磁带必须带上种子与行动序列"
    assert header.kind == "header"
    assert header.rule_config == rule, (
        "header 必须自证同一份斗地主配置（variant / seats / grants）"
    )
    replay = Engine.new_game(
        seed=replayed_seed,
        rule_config=header.rule_config,
        pack=load_content_pack(header.pack_id, deck_profile=header.deck_profile),
    )
    replay.run([TapePlayer(tape)] * DOUDIZHU_PLAYERS)

    assert replay.journal() == engine.journal(), (
        f"seed={seed} 重放的记录流必须逐字节相等"
    )


# ---------------------------------------------------------------------------
# 关系用例（spec §4 / 验收 A11）：`_HOSTILITY` 是**相对观察者**的
#
# 身份值沿用友 / 敌（农民 = ally、地主 = enemy）：同一格在农民眼里是"友"、在地主眼里是
# "敌"——表按观察者分行（`table[mine][theirs]`）。两条真询问用例把两个方向都钉住：
# 农民不打另一名农民、打地主；地主两名农民都打。
# ---------------------------------------------------------------------------


def test_the_hostility_table_keeps_the_two_pve_sides_observer_relative() -> None:
    """``_HOSTILITY`` 的两行两列：农民看农民 = 友 / 看地主 = 敌；地主看农民 = 敌。

    表是"谁恨谁"的唯一真源（`docs/agents/ai-adaptation.md` §3.2）；斗地主不新增身份值，
    农民 = ``ally`` / 地主 = ``enemy``，故这四格对了整张关系面就对了。
    """
    table = heuristic_scoring._HOSTILITY

    assert table[ALLY.value][ALLY.value] == heuristic_scoring._ALLY, "农民 → 农民 = 友"
    assert table[ALLY.value][ENEMY.value] == heuristic_scoring._ENEMY, "农民 → 地主 = 敌"
    assert table[ENEMY.value][ALLY.value] == heuristic_scoring._ENEMY, "地主 → 农民 = 敌"
    assert table[ENEMY.value][ENEMY.value] == heuristic_scoring._ALLY, "地主 → 地主 = 友"


def _doudizhu_relation_rule(identities: tuple[Identity, ...]) -> RuleConfig:
    """关系用例的变体配置（无 seats / grants：关系只看身份，不看技能与加成）。"""
    return RuleConfig(
        player_count=3,
        mode=Mode.PVE,
        first_seat=next(seat for seat, side in enumerate(identities) if side is ENEMY),
        pve=PveConfig(
            variant="doudizhu",
            identities=identities,
            principal=min(seat for seat, side in enumerate(identities) if side is ALLY),
            victory=PveVictory(kind=PveVictoryKind.ROUT),
        ),
    )


def _doudizhu_relation_query(*, landlord: int, observer: int) -> PlayPhaseQuery:
    """三座斗地主局面 + 观察者的出牌阶段询问：观察者手里只有一张【杀】。

    三个座位都是 4 体力 / 0 手牌（观察者除外）⇒ 两张目标候选只差 `_score_attack` 的
    「敌我关系」那一个分项（同一张牌、相同几何：没有防具 / 手牌 / 体力差）。
    """
    identities = tuple(ENEMY if seat == landlord else ALLY for seat in range(3))
    slash = cards_of_type(AI_PACK, "slash")[0]
    state = build_state(
        pack=AI_PACK,
        rule_config=_doudizhu_relation_rule(identities),
        seats=[
            SeatSpec(identity=side, hand=(slash,) if seat == observer else ())
            for seat, side in enumerate(identities)
        ],
        deck=deck_excluding(AI_PACK, slash),
        turn_seat=observer,
    )
    for player in state.players:
        player.identity_visible = True
    actions = legal_actions_for(state, observer, QueryKind.PLAY_PHASE, answers_seq=1)
    return PlayPhaseQuery(
        seq=1,
        actor=observer,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段。",
        legal_actions=actions,
        view=project(state, observer),
    )


@pytest.mark.parametrize(("landlord", "observer"), [(2, 0), (0, 1), (1, 2)])
def test_the_doudizhu_ai_peasant_does_not_attack_the_other_peasant_and_attacks_the_landlord(
    landlord: int, observer: int
) -> None:
    """AI 农民的关系用例（真询问、真候选）：友 = 另一名农民、敌 = 地主。

    - 关系：``_identity_relation`` 对另一农民读出 ``(0, 1)``、对地主读出 ``(1, 0)``；
    - 分值：同一张【杀】的两个单目标候选只差「敌我关系」一项 ⇒ 敌目标严格高
      ``2 × _RELATION_FOCUS``，友目标低于过牌（< 0）；
    - 决策：``HeuristicPlayer.respond`` 选中的那张【杀】必须打在**地主**身上。
    """
    query = _doudizhu_relation_query(landlord=landlord, observer=observer)
    view = query.view
    other_peasant = next(seat for seat in range(3) if seat not in (landlord, observer))

    assert view.players[observer].identity is ALLY, "前提：观察者是农民（友）"
    assert heuristic_scoring._identity_relation(view, other_peasant) == (0.0, 1.0), (
        "农民 → 另一名农民 = 友"
    )
    assert heuristic_scoring._identity_relation(view, landlord) == (1.0, 0.0), (
        "农民 → 地主 = 敌"
    )

    slashes = [
        candidate
        for candidate in query.legal_actions
        if isinstance(candidate, UseCard) and candidate.card.type == "slash"
    ]
    ally_target = next((a for a in slashes if a.targets == (other_peasant,)), None)
    enemy_target = next((a for a in slashes if a.targets == (landlord,)), None)
    assert ally_target is not None and enemy_target is not None, (
        f"前提不成立：另一农民（{other_peasant}）与地主（{landlord}）都要是合法目标"
        f"（候选 {[a.targets for a in slashes]}）"
    )

    ally_score = heuristic_scoring._score_attack(ally_target, view)
    enemy_score = heuristic_scoring._score_attack(enemy_target, view)
    assert enemy_score - ally_score == pytest.approx(
        2 * heuristic_scoring._RELATION_FOCUS
    ), f"两张候选只该差关系项这一项（友 {ally_score} vs 敌 {enemy_score}）"
    assert ally_score < 0.0, (
        f"打另一名农民的【杀】必须低于过牌（实得 {ally_score}）"
    )

    action = HeuristicPlayer(ai_stream(20261119, observer)).respond(query)
    assert isinstance(action, UseCard) and action.targets == (landlord,), (
        f"AI 农民该打地主（座位 {landlord}，实得 {action!r}）"
    )


@pytest.mark.parametrize("observer", [0, 1, 2])
def test_the_doudizhu_ai_landlord_attacks_both_peasants(observer: int) -> None:
    """AI 地主的关系用例：两名农民都是**敌**（``_identity_relation`` 均为 ``(1, 0)``）。

    - 两名农民各有一张合法【杀】目标候选，且只差目标座位这一项（同几何）⇒ 分值相等且为正；
    - 真应答必须是打其中一名农民的【杀】——不是过牌，也不是打"自己人"。
    """
    query = _doudizhu_relation_query(landlord=observer, observer=observer)
    view = query.view
    peasants = [seat for seat in range(3) if seat != observer]

    assert view.players[observer].identity is ENEMY, "前提：观察者是地主（敌）"
    assert [
        heuristic_scoring._identity_relation(view, seat) for seat in peasants
    ] == [(1.0, 0.0), (1.0, 0.0)], (
        "地主看两名农民都是敌（观察者相对：同一格在农民眼里是友）"
    )

    slashes = [
        candidate
        for candidate in query.legal_actions
        if isinstance(candidate, UseCard) and candidate.card.type == "slash"
    ]
    candidates = {
        seat: next((a for a in slashes if a.targets == (seat,)), None)
        for seat in peasants
    }
    assert all(action is not None for action in candidates.values()), (
        f"前提不成立：两名农民（{peasants}）都要是合法目标"
        f"（候选 {[a.targets for a in slashes]}）"
    )

    scores = {
        seat: heuristic_scoring._score_attack(action, view)
        for seat, action in candidates.items()
    }
    assert all(score > 0.0 for score in scores.values()), (
        f"打农民的【杀】必须**高于过牌**（实得 {scores}）"
    )
    assert len(set(scores.values())) == 1, (
        f"两名农民同几何 ⇒ 分值相等（实得 {scores}）"
    )

    action = HeuristicPlayer(ai_stream(20261119, observer)).respond(query)
    assert isinstance(action, UseCard) and action.card.type == "slash", (
        f"AI 地主该出【杀】，实得 {action!r}"
    )
    assert action.targets and action.targets[0] in peasants, (
        f"AI 地主该打两名农民之一（座位 {peasants}，实得 {action.targets!r}）"
    )


# ---------------------------------------------------------------------------
# 10) 斗地主修正表（ai-v18 票 01 / spec §2.2 / ADR-047）
#
# 读点（`PlayerView.variant`）/ 零修正 = v16 / 保护性战术用例。修正表本票**初始全零**，
# 故下面所有"零修正"判据必须在 HEAD 上直接成立；后面几条把表临时换成非零行，看
# 修正**能**改什么、**不许**改什么（盒子取满也不把"打队友"变得更好）。
# ---------------------------------------------------------------------------


def _doudizhu_attack_query(
    *, landlord: int, observer: int, hp: tuple[int, int, int] = (4, 4, 4)
) -> PlayPhaseQuery:
    """三座斗地主 + 观察者手里一张【杀】（体力可指定）：保护用例的局面构造。"""
    identities = tuple(ENEMY if seat == landlord else ALLY for seat in range(3))
    slash = cards_of_type(AI_PACK, "slash")[0]
    state = build_state(
        pack=AI_PACK,
        rule_config=_doudizhu_relation_rule(identities),
        seats=[
            SeatSpec(
                identity=side,
                hp=hp[seat],
                hp_max=max(4, hp[seat]),
                hand=(slash,) if seat == observer else (),
            )
            for seat, side in enumerate(identities)
        ],
        deck=deck_excluding(AI_PACK, slash),
        turn_seat=observer,
    )
    for player in state.players:
        player.identity_visible = True
    actions = legal_actions_for(state, observer, QueryKind.PLAY_PHASE, answers_seq=1)
    return PlayPhaseQuery(
        seq=1,
        actor=observer,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段。",
        legal_actions=actions,
        view=project(state, observer),
    )


def test_the_variant_read_point_comes_from_the_rule_config_not_the_seat_count() -> None:
    """`ai-v18` 票 01：``PlayerView.variant`` 投影**建局配置**；不按人数推断、不进记录流。

    判别前提是"同人数不同变体"：3 人斗地主与 3 人普通 PvE 座位数一样，只有
    ``rule_config.pve.variant`` 分得开——按人数推会把普通 3 人局当成斗地主。
    """
    doudizhu = build_state(
        pack=AI_PACK,
        rule_config=_doudizhu_relation_rule((ALLY, ALLY, ENEMY)),
        seats=[SeatSpec(identity=side) for side in (ALLY, ALLY, ENEMY)],
        deck=deck_excluding(AI_PACK),
        turn_seat=0,
    )
    assert project(doudizhu, 0).variant == "doudizhu"

    plain_pve = RuleConfig(
        player_count=3,
        mode=Mode.PVE,
        pve=PveConfig(
            identities=(ALLY, ALLY, ENEMY),
            principal=0,
            victory=PveVictory(kind=PveVictoryKind.ROUT),
        ),
    )
    assert plain_pve.pve is not None and plain_pve.pve.variant is None
    plain = build_state(
        pack=AI_PACK,
        rule_config=plain_pve,
        seats=[SeatSpec(identity=side) for side in (ALLY, ALLY, ENEMY)],
        deck=deck_excluding(AI_PACK),
        turn_seat=0,
    )
    assert project(plain, 0).variant is None, "3 人普通 PvE 与斗地主同人数 ⇒ 推不出变体"

    identity_mode = build_state(
        pack=AI_PACK,
        rule_config=RuleConfig(player_count=5),
        seats=[SeatSpec() for _ in range(5)],
        deck=deck_excluding(AI_PACK),
        turn_seat=0,
    )
    assert project(identity_mode, 0).variant is None

    field = PlayerView.model_fields["variant"]
    assert field.exclude is True, "变体读点 exclude=True：47 + 60 条金录像零字节"
    assert field.default is None


def test_the_correction_feature_identifiers_match_their_only_sources() -> None:
    """字面量对齐：斗地主技能 id 与「摸二 / 回一」选项 id 都**只有一个真源**。

    ``features.py`` 不 import ``sgs.skills`` / ``sgs.engine``（可见面白名单，见
    ``tests/test_source_discipline.py`` 第十节），故以字面量抄一份；相等性在这里钉住——
    引擎或技能表改名时这条先红。
    """
    from sgs.engine import game as engine_game
    from sgs.skills import mode_doudizhu

    assert feature_module._FEIYANG_SKILL == mode_doudizhu.FEIYANG
    assert feature_module._REWARD_DRAW == engine_game._DOUDIZHU_REWARD_DRAW
    assert feature_module._REWARD_RECOVER == engine_game._DOUDIZHU_REWARD_RECOVER


def test_an_empty_correction_table_leaves_the_decision_path_on_the_v16_branch() -> None:
    """本票零修正（表空）：``_doudizhu_corrections`` 直接返回 ``None``（不算特征、不加分）。"""
    query = _doudizhu_attack_query(landlord=2, observer=0)

    assert weight_module.DOUDIZHU_CORRECTION.rows == (), "本票新表初始全零（拟合是票 03 的事）"
    assert weight_module.has_correction() is False
    assert heuristic_scoring._doudizhu_corrections(query, query.legal_actions) is None
    # 抽签流也不动：同一个 rng 种子，零修正下两次应答逐值相同。
    first = HeuristicPlayer(ai_stream(20261218, 0)).respond(query)
    again = HeuristicPlayer(ai_stream(20261218, 0)).respond(query)
    assert first == again


def test_a_switched_off_correction_group_or_a_plain_view_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """三条闸门：组全关 / 不是斗地主 / 表全零 ⇒ 决策路径都走 v16（不碰分数）。"""
    doudizhu = _doudizhu_attack_query(landlord=0, observer=0)
    plain = doudizhu.model_copy(
        update={"view": doudizhu.view.model_copy(update={"variant": None})}
    )
    rows = (("ddz|shared|g1_slash", 8000),)
    monkeypatch.setattr(
        weight_module,
        "DOUDIZHU_CORRECTION",
        weight_module.CorrectionTable(name="probe", rows=rows),
    )
    weight_module.correction_weight_cached.cache_clear()
    try:
        # 表非零 ⇒ 斗地主地主的【杀】**拿到**修正（闸门是通的）。
        assert heuristic_scoring._doudizhu_corrections(
            doudizhu, doudizhu.legal_actions
        ) is not None
        # 同一条询问、变体抹成 None ⇒ 一条修正都不加（身份局一个字节不动）。
        assert heuristic_scoring._doudizhu_corrections(plain, plain.legal_actions) is None
        # 三组全关 ⇒ 也不加。
        monkeypatch.setattr(
            weight_module,
            "CORRECTION_GROUP_SWITCHES",
            {"g1": False, "g2": False, "g3": False},
        )
        assert (
            heuristic_scoring._doudizhu_corrections(doudizhu, doudizhu.legal_actions)
            is None
        )
    finally:
        monkeypatch.undo()
        weight_module.correction_weight_cached.cache_clear()


def test_a_correction_row_only_reaches_the_identity_block_it_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """身份块按**座位身份**取：``ddz|lord|`` 只到地主手上，``ddz|farmer|`` 只到农民手上。"""
    landlord_query = _doudizhu_attack_query(landlord=2, observer=2)
    farmer_query = _doudizhu_attack_query(landlord=2, observer=0)
    assert feature_module.correction_identity(landlord_query.view) == "lord"
    assert feature_module.correction_identity(farmer_query.view) == "farmer"

    monkeypatch.setattr(
        weight_module,
        "DOUDIZHU_CORRECTION",
        weight_module.CorrectionTable(
            name="probe", rows=(("ddz|lord|g1_slash", 4000),)
        ),
    )
    weight_module.correction_weight_cached.cache_clear()
    try:
        landlord_slashes = [
            action
            for action in landlord_query.legal_actions
            if isinstance(action, UseCard)
        ]
        farmer_slashes = [
            action
            for action in farmer_query.legal_actions
            if isinstance(action, UseCard)
        ]
        assert landlord_slashes and farmer_slashes
        assert feature_module.doudizhu_correction(
            landlord_query, landlord_slashes[0]
        ) == pytest.approx(4.0)
        assert feature_module.doudizhu_correction(farmer_query, farmer_slashes[0]) == 0.0
    finally:
        weight_module.correction_weight_cached.cache_clear()


def test_the_doudizhu_ai_ends_the_game_when_a_lethal_attack_is_available() -> None:
    """保护用例（spec §2.6）：**能终结时不拖延**——1 体力地主挨这一【杀】即终局。

    农民手里只有一张【杀】，地主 1 体力 ⇒ 唯一能收局的动作是打地主；AI 必须选它，
    不许因为「留牌 / 过牌」的分项把它让掉。
    """
    query = _doudizhu_attack_query(landlord=2, observer=0, hp=(4, 4, 1))

    action = HeuristicPlayer(ai_stream(20261218, 0)).respond(query)

    assert isinstance(action, UseCard) and action.card.type == "slash", (
        f"有斩杀时必须出【杀】，实得 {action!r}"
    )
    assert action.targets == (2,), f"斩杀该打 1 体力地主（座位 2），实得 {action.targets!r}"


def test_a_frozen_version_reads_its_own_correction_table_in_a_real_decision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验收 2026-12-19 P0：冻结版本的修正分走**它自己的** `DOUDIZHU_ROWS`（不读主树）。

    真决策验证：地主（座位 0）手里一张【杀】，两名农民体力 4 / 2 —— v16 的两条候选同分（都
    不致死、同几何）⇒ 谁被选只由抽签决定。给冻结版本一行 `ddz|lord|g1_target_hp = +8 分/点`
    （盒子内）：4 体力那一侧 +32、2 体力那一侧 +16 ⇒ **冻结版本必须打 4 体力那个**。
    同时把**主树**的表换成反向的 −8 分/点：冻结版本若偷读主树就会改打 2 体力那个 —— 这条
    才是"不读主树"的判据。没有 `DOUDIZHU_ROWS` 的老版本必须与主树同表（空 = 零修正）。
    """
    from ai_eval.versions import load_version

    root = ROOT
    repo = tmp_path / "repo"
    (repo / "src" / "sgs" / "agents").mkdir(parents=True)
    heuristic_text = (root / "src" / "sgs" / "agents" / "heuristic.py").read_text(
        encoding="utf-8"
    )
    weights_text = (root / "src" / "sgs" / "agents" / "weights_data.py").read_text(
        encoding="utf-8"
    )
    (repo / "src" / "sgs" / "agents" / "heuristic.py").write_text(
        heuristic_text, encoding="utf-8"
    )

    def _commit(tag: str, rows: tuple[tuple[str, int], ...] | None) -> None:
        agents = repo / "src" / "sgs" / "agents"
        text = weights_text
        if rows is None:  # 老版本：没有 DOUDIZHU_ROWS 这一行
            text = text.replace(
                "DOUDIZHU_ROWS: tuple[tuple[str, int], ...] = ()\n", ""
            )
        elif rows:
            text = text.replace(
                "DOUDIZHU_ROWS: tuple[tuple[str, int], ...] = ()\n",
                f"DOUDIZHU_ROWS: tuple[tuple[str, int], ...] = {rows!r}\n",
            )
        (agents / "weights_data.py").write_text(text, encoding="utf-8")
        for args in (
            ("add", "-A"),
            ("-c", "user.name=ai-v18-test", "-c", "user.email=ai-v18@example.com",
             "commit", "-qm", tag),
            ("tag", tag),
        ):
            subprocess.run(
                ["git", "-C", str(repo), *args], capture_output=True, check=True
            )

    subprocess.run(
        ["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True
    )
    _commit("v-correction", (("ddz|lord|g1_target_hp", 8000),))
    _commit("v-old", None)

    query = _doudizhu_attack_query(landlord=0, observer=0, hp=(4, 4, 2))
    slashes = [action for action in query.legal_actions if isinstance(action, UseCard)]
    assert {tuple(a.targets) for a in slashes} == {(1,), (2,)}, (
        f"前提：两名农民（4 体力 / 2 体力）都要是合法目标（{[a.targets for a in slashes]}）"
    )

    # 主树此刻是空表 —— 再把它换成**反向**的一行，冻结版本若偷读主树就会打错人。
    monkeypatch.setattr(
        weight_module,
        "DOUDIZHU_CORRECTION",
        weight_module.CorrectionTable(
            name="main-probe", rows=(("ddz|lord|g1_target_hp", -8000),)
        ),
    )
    weight_module.correction_weight_cached.cache_clear()
    try:
        corrected = load_version(
            "v-correction", repo_root=repo, versions_dir=tmp_path / "runs"
        )
        old = load_version("v-old", repo_root=repo, versions_dir=tmp_path / "runs")

        policy = sys.modules[corrected.player_class.__module__].weight_policy
        assert policy.correction_weight_cached("g1_target_hp", "lord") == 8.0
        assert policy.has_correction() is True
        old_policy = sys.modules[old.player_class.__module__].weight_policy
        assert old_policy.correction_weight_cached("g1_target_hp", "lord") == 0.0
        assert old_policy.has_correction() is False

        action = corrected.player_class(ai_stream(20261219, 0)).respond(query)
        assert isinstance(action, UseCard) and action.targets == (1,), (
            f"冻结版本该打 4 体力那个（g1_target_hp 的 +8 分/点），实得 {action!r}"
        )

        # 老版本没有这张表 ⇒ 零修正：它与主树（此刻是反向 -8）读到的**不是**同一份，
        # 故老版本的两条候选仍同分 ⇒ 抽签决定；这里只钉"它没有拿到修正"。
        assert heuristic_scoring._doudizhu_corrections(
            query, query.legal_actions
        ) is not None, "主树此刻有非零行（前提取自上面的 monkeypatch）"
    finally:
        weight_module.correction_weight_cached.cache_clear()


def test_a_full_box_correction_never_makes_striking_the_teammate_better(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """保护用例（spec §2.6）：**修正不许把「打队友」变得更好**（盒子取满也一样）。

    修正权重全取盒子正端（每个特征 +8 分）：打队友的候选只有 ``g2_ally_damage`` 那条
    （伤害队友）能加，打地主的那一侧有地主体力 / 手牌 / 自己与队友体力 / 座次好几条——
    **同取正端也是打地主更大**。这一条钉的就是这个不等式。
    """
    query = _doudizhu_attack_query(landlord=2, observer=0)
    slashes = [
        action for action in query.legal_actions if isinstance(action, UseCard)
    ]
    ally_target = next((a for a in slashes if a.targets == (1,)), None)
    lord_target = next((a for a in slashes if a.targets == (2,)), None)
    assert ally_target is not None and lord_target is not None, (
        f"前提不成立：队友（1）与地主（2）都要是合法目标（{[a.targets for a in slashes]}）"
    )

    monkeypatch.setattr(weight_module, "has_correction", lambda: True)
    monkeypatch.setattr(
        weight_module,
        "correction_weight_cached",
        lambda feature, identity: 8.0,
    )

    ally_features = feature_module.doudizhu_features(query, ally_target)
    lord_features = feature_module.doudizhu_features(query, lord_target)
    # g4_normal_slash（pilot2 S1）对农民侧的两条【杀】都产出（打队友 / 打地主同值），
    # 不改变「打队友只多一条伤害队友」的不等式。
    assert set(ally_features) == {"g2_ally_damage", "g4_normal_slash"}, (
        f"打队友的候选只该有「伤害队友」那一条（实得 {ally_features}）"
    )
    assert "g2_ally_judge_help" not in ally_features, "杀不是解判定"
    assert (
        feature_module.doudizhu_correction(query, ally_target)
        < feature_module.doudizhu_correction(query, lord_target)
    ), "盒子取满也该打地主更大"

    action = HeuristicPlayer(ai_stream(20261119, 0)).respond(query)

    assert isinstance(action, UseCard) and action.targets == (2,), (
        f"盒子取满也该打地主，实得 {action!r}"
    )


def test_a_friendly_fire_row_set_never_switches_the_attack_to_the_teammate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """复核 2026-12-19 的**友伤反例**：把「帮队友」那两类权重取满、伤害队友取负，也不许换招。

    原反例（`335486110689537726 / 222 / 1`，马良坐 1 号；bug-batch-2026q6 票 02 新增的
    `PHASE_FINISH_END` 时机记录使记录 seq 从 222 后移为 223）给的是
    ``g2_ally_target = +8000`` / ``g2_ally_judge = +8000`` / ``g2_ally_hit = -8000``，旧特征
    把"指向队友"与"帮队友解判定"混在一起 ⇒ 「杀有兵粮寸断的队友」也吃到正分、AI 改杀队友。
    现在三类已分开（伤害 / 解判定 / 其他），同形状的边界行**换不了招**。
    """
    import ai_eval.doudizhu as doudizhu_eval
    from ai_eval.director import canonical_action, point_query
    from sgs_doudizhu import ALL_AI_SEAT, doudizhu_draw, doudizhu_rule_config

    seed = 335486110689537726
    # 固定 2026-12-19 反例的配将面（席 0 界曹仁移动版 / 席 1 马良 / 席 2 刘焉）：
    # 2026-12-23 荀攸、势桓阶进启用池后默认抽签会换人；本用例测的是 AI 修正权重，
    # 不是配将名录。身份 / 地主 / 牌堆仍走 seed，只有三名武将钉死。
    draw = doudizhu_draw(seed=seed)
    pinned = {**draw, "ai_heroes": ("maliang", "liuyan")}
    config = doudizhu_rule_config(
        draw=pinned, chosen_hero="jie_caoren_mobile", human_seat=ALL_AI_SEAT
    )
    monkeypatch.setattr(doudizhu_eval, "doudizhu_all_ai_config", lambda _seed: config)

    query = point_query(seed, seq=223, seat=1)
    rows = (
        (weight_module.correction_key("farmer", "g2_ally_judge_help"), 8000),
        (weight_module.correction_key("farmer", "g2_ally_other"), 8000),
        (weight_module.correction_key("farmer", "g2_ally_damage"), -8000),
    )
    monkeypatch.setattr(
        weight_module,
        "DOUDIZHU_CORRECTION",
        weight_module.CorrectionTable(name="friendly-fire-probe", rows=rows),
    )
    weight_module.correction_weight_cached.cache_clear()
    try:
        action = HeuristicPlayer(ai_stream(20261219, 1)).respond(query)
        assert canonical_action(action) in {
            canonical_action(item) for item in query.legal_actions
        }
        assert isinstance(action, UseCard) and action.targets == (0,), (
            f"边界权重该打 0 号地主，实得 {canonical_action(action)[:80]}"
        )
    finally:
        weight_module.correction_weight_cached.cache_clear()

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
    validate_rule_config,
)
from sgs.engine import (
    Header,
    Victory,
    record_json,
    solve_doudizhu_outcome,
    solve_pve_outcome,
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

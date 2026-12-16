"""身份发放、模式派生与主公（票 24）。

落点 = 库门面（主缝）：``RuleConfig(player_count=…)`` + ``Engine.new_game`` 产出的
**开局记录流**与 **``GameState``**。身份不是时机事件，故它只在 ``delta`` / 状态上可观测。

被测的六件事：
1. 身份逐座落在**发牌之前**、不新增时机节点，同一 seed 可复现；
2. 每个座位恰一个身份，配比 = 官方主表；
3. 主公体力与体力上限为初始值 +1，其余座位不变；
4. 先手 = 主公座位（从 state 派生，不用配置里的 ``first_seat``）；
5. 公开面里身份只对本人 / 主公 / 已死亡者可见；
6. 主公技门控接口位恒为假且可断言（M2 一个都不可发动）。
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import sgs.agents as agents
from sgs.data import (
    ContentPack,
    Identity,
    Kingdom,
    Mode,
    PveConfig,
    PveVictory,
    PveVictoryKind,
    RuleConfig,
    load_content_pack,
    roster_for,
)
from sgs.engine import INITIAL_HP, Engine, ai_stream, read_journal
from sgs.skills import (
    LORD_SKILL_IDS,
    SkillSourceKind,
    lord_skill_allowed,
    resolve_instances,
)
from sgs.state import ActivateSkill, PlayerPublic, QueryKind, SelectCards, project

from support import (
    PassPlayer,
    RecordingPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    find_action,
    run_queries,
    run_turns,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _bootstrap_tools() -> None:
    """把 ``tools/`` 放进 ``sys.path``（幂等）：投影 ``sgs_web`` 只在那边可导入。"""
    entry = REPO_ROOT / "tools"
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))


_bootstrap_tools()

from sgs_web.projection import build_skills, seat_skill_display  # noqa: E402

PACK: ContentPack = load_content_pack(deck_profile="standard_108")
SEED = 20261009


def _new(count: int, seed: int = SEED) -> Engine:
    return Engine.new_game(seed=seed, rule_config=RuleConfig(player_count=count), pack=PACK)


def _identity_records(engine):
    return [
        record
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "identity_deal"
    ]


def _lord_seat(engine) -> int:
    seats = [
        seat
        for seat, player in enumerate(engine.state.players)
        if player.identity is Identity.LORD
    ]
    assert len(seats) == 1, "身份局必须恰有一个主公座位"
    return seats[0]


@pytest.mark.parametrize("count", [4, 5, 6, 7, 8])
def test_every_seat_gets_exactly_one_identity_in_seat_order(count):
    engine = _new(count)
    deals = _identity_records(engine)

    assert [record.seat for record in deals] == list(range(count)), "逐座、按座序一条"
    assert sorted(record.identity.value for record in deals) == sorted(
        identity.value for identity in roster_for(count)
    ), "配比多重集 = 官方主表"
    assert engine.state.players[0].identity == deals[0].identity, "下标 i → 座位 i"


def test_the_deal_lands_before_the_initial_hand_and_dispatches_no_timing():
    """票 13 §3：开局流 = 洗牌 → 逐座身份 → 发牌时机 → 逐座摸牌；身份不是时机事件。"""
    engine = _new(6)
    kinds = [
        (record.kind, getattr(record, "delta_type", None), getattr(record, "timing", None))
        for record in engine.records[1:]
    ]

    assert kinds[0] == ("delta", "deck_shuffle", None), "seq = 1 仍是初次洗牌"
    assert all(entry == ("delta", "identity_deal", None) for entry in kinds[1:7]), (
        "身份发放恰好占 6 条 delta，中间不夹时机"
    )
    assert kinds[7][0] == "timing", "发牌时机紧随身份发放之后"
    assert kinds[8] == ("delta", "card_move", None), "发牌在身份之后"
    assert [record.seq for record in _identity_records(engine)] == list(range(2, 8))


def test_no_identity_mode_keeps_the_m1_opening_layout_without_identity_records():
    """2 人局（无身份局）完全不产生 ``identity_deal``：M1 六条基准的 seq 布局不变。"""
    engine = _new(2)

    assert _identity_records(engine) == []
    assert all(player.identity is None for player in engine.state.players)
    assert engine.records[1].delta_type == "deck_shuffle"
    assert engine.records[2].kind == "timing"
    assert engine.records[3].delta_type == "card_move"


def test_the_identity_deal_round_trips_through_the_journal(tmp_path):
    engine = _new(6)
    text = engine.journal()
    path = tmp_path / "identity.jsonl"
    path.write_text(text, encoding="utf-8")

    records = read_journal(path)
    deals = [
        record for record in records if getattr(record, "delta_type", None) == "identity_deal"
    ]

    assert [record.identity for record in deals] == [
        record.identity for record in _identity_records(engine)
    ], "身份是记录流 schema 的一部分：写读对称"
    assert [record.seat for record in deals] == list(range(6))


def test_wrap_delta_recognises_the_identity_delta():
    """通用包装器对第四个 ``delta_type`` 也成立（否则会静默退化成洗牌记录）。"""
    from sgs.engine import wrap_delta
    from sgs.state import IdentityDealDelta

    record = wrap_delta(
        IdentityDealDelta(seat=3, identity=Identity.RENEGADE), seq=5, frame_id=0, depth=0
    )

    assert record.kind == "delta" and record.delta_type == "identity_deal"
    assert record.seat == 3 and record.identity is Identity.RENEGADE


def _initial_shuffle(engine) -> list[int]:
    record = engine.records[1]
    assert record.delta_type == "deck_shuffle", "seq = 1 必是初次洗牌"
    return [card.card_id for card in record.cards]


def test_the_identity_deal_is_deterministic_and_does_not_move_the_shuffle_stream():
    """身份走独立子流（票 13 §3）：同一 seed 可复现，且不消耗洗牌子流。"""
    first = _new(6)
    second = _new(6)

    assert [record.identity for record in _identity_records(first)] == [
        record.identity for record in _identity_records(second)
    ]
    assert _initial_shuffle(first) == _initial_shuffle(second)
    assert _initial_shuffle(first) == _initial_shuffle(_new(2)), (
        "初次洗牌只是 (seed, shuffle) 的函数：座位数与身份发放都不扰动它"
    )


@pytest.mark.parametrize("count", [4, 5, 6, 7, 8])
def test_the_lord_has_one_extra_life_and_everyone_else_the_base(count):
    engine = _new(count)
    lord = _lord_seat(engine)

    for player in engine.state.players:
        if player.seat == lord:
            assert player.hp == INITIAL_HP + 1
            assert player.hp_max == INITIAL_HP + 1
        else:
            assert player.hp == INITIAL_HP
            assert player.hp_max == INITIAL_HP


@pytest.mark.parametrize("count", [4, 5, 6, 7, 8])
def test_every_seat_starts_with_the_uniform_four_card_hand(count):
    """票 24：起始手牌**统一 4 张**，不随人数变化（规则文档没有按人数变化的表）。"""
    engine = _new(count)

    assert [len(player.hand) for player in engine.state.players] == [4] * count
    assert len(engine.state.players[_lord_seat(engine)].hand) == 4, "主公的起始手牌也是 4"


def test_the_lord_seat_starts_the_game():
    """先手 = 主公座位（从 state 派生）；构造一个主公不在座位 0 的局面钉死这条。"""
    count = 6
    engine = _new(count)
    for player in engine.state.players:
        player.identity = Identity.REBEL
    engine.state.players[count - 1].identity = Identity.LORD

    run_turns(engine, [RecordingPlayer() for _ in range(count)], turns=1)

    starts = [
        record.actor
        for record in engine.records
        if record.kind == "timing" and record.timing.value == "TURN_START"
    ]
    assert starts[0] == count - 1, "第一个 TURN_START 的座位就是主公座位"


def test_a_run_reaches_game_end_in_every_identity_seat_count():
    """票 23 的多人可达性在身份发放落地后仍成立（胜负语义归票 25）。"""
    for count in (4, 5, 6, 7, 8):
        engine = _new(count)
        engine.run([agents.RandomPlayer(ai_stream(SEED, seat)) for seat in range(count)])

        assert engine.finished, f"{count} 人局必须收局"
        assert engine.records[-1].kind == "game_end"


# ---------------------------------------------------------------------------
# 参与者公开面：身份可见性（票 24 / 决策回票 13 §6）
# ---------------------------------------------------------------------------


def _four_seat_projection():
    """座位 0 反贼 / 1 主公 / 2 已阵亡忠臣 / 3 存活内奸；观察者由参数给。"""
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=4),
        seats=[
            SeatSpec(hp=4, identity=Identity.REBEL),
            SeatSpec(hp=4, identity=Identity.LORD),
            SeatSpec(hp=0, hp_max=4, alive=False, identity=Identity.LOYALIST),
            SeatSpec(hp=4, identity=Identity.RENEGADE),
        ],
        deck=tuple(range(10)),
    )
    return state


def test_identity_is_visible_to_self_the_lord_and_the_dead_only():
    state = _four_seat_projection()

    view = project(state, 0)

    assert [player.identity for player in view.players] == [
        Identity.REBEL,
        Identity.LORD,
        Identity.LOYALIST,
        None,
    ], "本人 / 主公 / 已死亡者可见，其余存活者不得泄露"


def test_the_lord_view_also_hides_everyone_but_self_the_lord_and_the_dead():
    state = _four_seat_projection()

    view = project(state, 1)

    assert [player.identity for player in view.players] == [
        None,
        Identity.LORD,
        Identity.LOYALIST,
        None,
    ]


def test_the_dead_are_revealed_to_everyone():
    state = _four_seat_projection()

    for viewer in range(4):
        assert project(state, viewer).players[2].identity is Identity.LOYALIST, (
            "阵亡即亮明，对所有参与者可见"
        )


def test_no_identity_mode_projects_no_identities():
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4), SeatSpec(hp=4)],
        deck=tuple(range(10)),
    )

    view = project(state, 0)

    assert [player.identity for player in view.players] == [None, None]
    assert "identity" in PlayerPublic.model_fields, "身份是公开面的字段，不是视图私有数据"


# ---------------------------------------------------------------------------
# 主公技接口位：M3 起由技能定义派生（票 24 / 决策回票 13 §4，U-13-1；票 09 转正）
# ---------------------------------------------------------------------------


def test_the_lord_skill_ids_are_now_derived_from_the_m3_definitions():
    """M2 的接口位是手抄空集；M3 票 09 转正 ⇒ 由 ``SkillDef.skill_type`` 派生（主公技清单）。"""
    assert LORD_SKILL_IDS == frozenset(
        {
            "hero.caocao.hujia",
            "hero.jie_caocao.hujia",
            "hero.liubei.jijiang",
            "hero.jie_liubei.jijiang",
            "hero.sunquan.jiuyuan",
            "hero.jie_sunquan.jiuyuan",
            # feng-zhangjiao 票 01：张角移动版【黄天】
            "hero.zhangjiao_mobile.huangtian",
            # huo-mobile-batch 票 03：袁绍移动版【血裔】
            "hero.yuanshao_mobile.xueyi",
            # lin-batch2 票 01：曹丕移动版【颂威】
            "hero.caopi_mobile.songwei",
            # jie-lin-batch 票 01：界曹丕移动版【颂威】
            "hero.jie_caopi_mobile.songwei",
            # jie-lin-batch 票 02：界董卓移动版【暴虐】
            "hero.jie_dongzhuo_mobile.baonue",
# lin-batch2 票 02：董卓移动版【暴虐】
            "hero.dongzhuo_mobile.baonue",
            # jie-feng-batch2 票 02：界张角移动版【黄天】（主公技）
            "hero.jie_zhangjiao_mobile.huangtian",
            # mou-gong-zhi-mouliubei 票 01：谋刘备【激将】（主公技）
            "hero.mou_liubei.jijiang",
            # bingshi-shi-zhonghui 票 12：势钟会【克昌】（主公技 / 锁定技，数据 + 定义在 08 / 11）。
            "hero.shi_zhonghui.kechang",
            # shanbao-sunce 票 01 / 02：标孙策 / 界孙策【制霸】（主公技）
            "hero.sunce.zhiba",
            "hero.jie_sunce.zhiba",
            # yijiang-2015-caorui 票 01：曹叡【兴衰】（主公技 + 限定技：`skill_type = LIMITED`
            # ∧ 正交位 `lord_skill = True`）。
            "hero.caorui.xingshuai",
        }
    )


@pytest.mark.parametrize("identity", list(Identity))
def test_the_lord_skill_gate_reads_identity_and_skill_type(identity):
    """`(身份==主公) ∧ (类型==主公技)`：M3 起主公可发动，其余身份与装备技能照旧为假。"""
    assert lord_skill_allowed(identity, "equip.crossbow") is False
    assert lord_skill_allowed(identity, "hero.caocao.hujia") is (identity is Identity.LORD)


def test_the_pve_sides_exist_with_their_own_labels():
    """票 07：``Identity`` 多两个**只属于 PvE** 的值，中文标签是"友" / "敌"。

    它们不参与身份局的配比（``roster_for`` 的表里没有它们）：PvE 的阵营由
    ``PveConfig.identities`` 逐座给出、开局即公开，不走身份发放那条子流。
    """
    from sgs.data import IDENTITY_LABELS

    assert (Identity.ALLY.value, Identity.ENEMY.value) == ("ally", "enemy")
    assert IDENTITY_LABELS[Identity.ALLY] == "友"
    assert IDENTITY_LABELS[Identity.ENEMY] == "敌"
    for count in (4, 5, 6, 7, 8):
        assert Identity.ALLY not in roster_for(count)
        assert Identity.ENEMY not in roster_for(count)


@pytest.mark.parametrize("identity", [Identity.ALLY, Identity.ENEMY])
def test_the_pve_sides_never_pass_the_lord_skill_gate(identity):
    """票 07：PvE 的两个新阵营对主公技门禁恒 False（主公技只在身份局的"主公"上成立）。"""
    assert lord_skill_allowed(identity, "hero.caocao.hujia") is False
    assert lord_skill_allowed(identity, "equip.crossbow") is False




# ---------------------------------------------------------------------------
# 身份可见性成为**引擎状态**（U1-04）：主公默认亮明，其余默认暗置
# ---------------------------------------------------------------------------


def test_a_new_identity_game_marks_only_the_lord_as_identity_visible():
    """``Player.identity_visible``：主公 ``True``、其余 ``False``（M5 的亮明效果写它）。"""
    engine = _new(6)
    lord = _lord_seat(engine)

    assert [player.identity_visible for player in engine.state.players].count(True) == 1
    assert engine.state.players[lord].identity_visible is True
    for player in engine.state.players:
        if player.seat != lord:
            assert player.identity_visible is False, f"非主公 {player.seat} 不得默认亮明"


def test_no_identity_mode_marks_nobody_identity_visible():
    engine = _new(2)

    assert all(player.identity is None for player in engine.state.players)
    assert all(player.identity_visible is False for player in engine.state.players)


def test_the_projection_honours_the_identity_visible_field():
    """``identity_visible=True`` 的存活非主公对**所有**参与者可见（U1-04 的第四种可见情形）。"""
    state = _four_seat_projection()
    state.players[3].identity_visible = True

    for viewer in range(4):
        assert project(state, viewer).players[3].identity is Identity.RENEGADE, (
            f"查看者 {viewer} 应看到被字段亮明的座位 3"
        )


def test_the_projection_still_hides_a_seat_whose_field_is_false():
    state = _four_seat_projection()
    state.players[3].identity_visible = False

    assert project(state, 0).players[3].identity is None
    assert project(state, 1).players[3].identity is None


# ---------------------------------------------------------------------------
# PvE 开局（M7 票 08）：阵营由 PveConfig 直给、**全部亮明**、不加主公体力、先手读配置
#
# 依据票 01 §3 / §4：PvE 的阵营不是靠**洗配比**决定的——它是剧本给出的公开事实，故不洗、
# 不查 `IDENTITY_ROSTERS`、也不消耗 `identity` 子流；开局那几条 `identity_deal` 记录**照发**
# （与身份局同一条流），值就是配置那一串。`_visible_identity` 已认 `identity_visible` 这个
# 字段，所以投影层零改动（这几条合起来就是"投影层零改动"的证据）。
# 上面身份局 / 无身份局的可见性断言一字未改：PvE 是**新增**第三档，不是替换旧口径。
# ---------------------------------------------------------------------------


def _pve_rule(
    identities: tuple[Identity, ...],
    *,
    principal: int = 0,
    first_seat: int = 0,
    protected_ally: int | None = None,
) -> RuleConfig:
    """一局 PvE 的规则配置（ROUT：全歼敌人；本文件只读开局面，不跑终局）。"""
    return RuleConfig(
        player_count=len(identities),
        mode=Mode.PVE,
        first_seat=first_seat,
        pve=PveConfig(
            identities=identities,
            principal=principal,
            protected_ally=protected_ally,
            victory=PveVictory(kind=PveVictoryKind.ROUT),
        ),
    )


def test_a_new_pve_game_deals_the_configured_sides_and_reveals_all_of_them():
    """座位身份**逐座**等于 ``PveConfig.identities``，且全部 ``identity_visible=True``。

    "等于配置"同时钉住两件事：不洗（身份局那条 ``identity`` 子流在这里一次都不消耗）、
    不走配比表（``IDENTITY_ROSTERS`` 里根本没有友 / 敌）。
    """
    rule = _pve_rule((Identity.ALLY, Identity.ENEMY, Identity.ALLY))
    engine = Engine.new_game(seed=20261119, rule_config=rule, pack=PACK)

    assert [player.identity for player in engine.state.players] == [
        Identity.ALLY,
        Identity.ENEMY,
        Identity.ALLY,
    ]
    assert all(player.identity_visible is True for player in engine.state.players), (
        "PvE 开局阵营公开：三个座位都必须亮明（票 01 §3）"
    )
    dealt = [
        (record.seat, record.identity)
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "identity_deal"
    ]
    assert dealt == [
        (0, Identity.ALLY),
        (1, Identity.ENEMY),
        (2, Identity.ALLY),
    ], "开局那几条 identity_deal 记录照发（与身份局同一条流），但值与配置逐座相同"


def test_the_pve_sides_do_not_depend_on_the_seed():
    """两个不同 seed 开出同一串身份：配置直给、不洗牌（身份局同 seed 才会洗出不同配比）。"""
    identities = (Identity.ENEMY, Identity.ALLY, Identity.ENEMY, Identity.ALLY)
    rule = _pve_rule(identities, principal=1)

    first = Engine.new_game(seed=1, rule_config=rule, pack=PACK)
    second = Engine.new_game(seed=99, rule_config=rule, pack=PACK)

    assert tuple(player.identity for player in first.state.players) == identities
    assert tuple(player.identity for player in second.state.players) == identities


def test_every_pve_viewer_sees_every_seat_side():
    """投影层零改动：三个参与者视角都看得见全桌的友 / 敌（PvE 没有"猜身份"这一步）。"""
    rule = _pve_rule((Identity.ALLY, Identity.ENEMY, Identity.ENEMY), principal=0)
    engine = Engine.new_game(seed=5, rule_config=rule, pack=PACK)
    expected = [Identity.ALLY, Identity.ENEMY, Identity.ENEMY]

    for viewer in range(3):
        view = project(engine.state, viewer)
        assert [player.identity for player in view.players] == expected, f"视角 {viewer}"


def test_a_new_pve_game_does_not_add_the_lord_bonus():
    """主公 +1 体力只在 ``identity is Identity.LORD`` 时发生 ⇒ PvE 三个座位都是初始体力。"""
    rule = _pve_rule((Identity.ALLY, Identity.ENEMY, Identity.ENEMY))
    engine = Engine.new_game(seed=7, rule_config=rule, pack=PACK)

    assert [(player.hp, player.hp_max) for player in engine.state.players] == [
        (INITIAL_HP, INITIAL_HP)
    ] * 3, "PvE 的友 / 敌不是主公，不吃那条 +1"


def test_the_pve_first_seat_comes_from_the_rule_config():
    """PvE 没有主公可扫（``_first_seat`` 的 else 支会 raise）⇒ 先手读 ``first_seat``。"""
    rule = _pve_rule((Identity.ALLY, Identity.ENEMY, Identity.ALLY), first_seat=2)
    engine = Engine.new_game(seed=11, rule_config=rule, pack=PACK)

    run_turns(engine, [RecordingPlayer() for _ in range(3)], turns=1)

    starts = [
        record.actor
        for record in engine.records
        if record.kind == "timing" and record.timing.value == "TURN_START"
    ]
    assert starts[0] == 2, "第一个 TURN_START 的座位就是配置里的 first_seat"


# ---------------------------------------------------------------------------
# 主公技门控只作用于**武将牌载体**（wuming 票 06 / 票 02 §4.4 D1–D4；用户第三轮 Q15）
#
# 用户裁定：门控**只拦武将牌载体**——获得的主公技任何身份都能发动；系统只按身份决定
# "从不从武将牌上派发"。故下面三条各钉一面：
#   ① 非主公**获得**主公技 ⇒ 实例存在、技能区列得出来（`resolve_instances` / 投影）；
#   ② 获得的主公技**能真的发动**（走【黄天】"交一张【闪】"整条路）；
#   ③ 反面对照：**武将牌载体**的主公技在非主公身上仍不产出（身份门控没有放松）。
# ---------------------------------------------------------------------------

HUANGTIAN = "hero.zhangjiao_mobile.huangtian"
"""张角移动版【黄天】的全限定 id：本票拿它当"获得来的主公技"的样例。"""


def _granted_huangtian_engine():
    """座位 0 = 非主公（群）**获得**【黄天】；座位 1 = 群、手里一张【闪】。

    座位 0 不挂武将：这条实例只可能来自 ``Player.granted_skills``（第四种来源），
    故"非主公有实例"这件事不会是武将牌残留。
    """
    dodge = cards_of_type(PACK, "dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL, kingdom=Kingdom.QUN),
            SeatSpec(
                hp=4,
                hp_max=4,
                hand=(dodge,),
                identity=Identity.REBEL,
                kingdom=Kingdom.QUN,
            ),
            SeatSpec(hp=4, hp_max=4, identity=Identity.LORD, kingdom=Kingdom.WEI),
            SeatSpec(hp=4, hp_max=4, identity=Identity.LOYALIST, kingdom=Kingdom.WEI),
        ],
        deck=deck_excluding(PACK, dodge),
        rule_config=RuleConfig(player_count=4, starting_hand_size=1),
    )
    engine = Engine.from_state(state, seed=3)
    assert engine.grant_skill(0, HUANGTIAN) is True, "获得是第四种来源的唯一写入口"
    return engine, dodge


def test_a_granted_lord_skill_exists_for_a_non_lord_and_is_listed_in_the_skills():
    """非主公获得主公技 ⇒ 实例存在（`GRANTED` 来源），技能区与详情都列得出来。"""
    engine, _dodge = _granted_huangtian_engine()

    granted = [
        instance
        for instance in resolve_instances(engine.state)
        if instance.owner == 0 and instance.skill_id == HUANGTIAN
    ]
    assert len(granted) == 1, "获得的主公技必须产出一个实例（门控只管武将牌载体）"
    assert granted[0].source.kind is SkillSourceKind.GRANTED

    session = SimpleNamespace(engine=engine, pending=None)
    listed = {entry["skill_id"]: entry for entry in build_skills(session, 0)}
    assert HUANGTIAN in listed, "可操作技能区读 `resolve_instances` ⇒ 获得的主公技要列出来"
    assert listed[HUANGTIAN]["name"] == "黄天"

    detail = {entry["skill_id"] for entry in seat_skill_display(session, 0)}
    assert HUANGTIAN in detail, "详情面的 `granted_skills` 循环本来就不过滤身份（D3 只读核对）"


def test_a_granted_lord_skill_can_be_activated_by_the_non_lord_holder():
    """获得【黄天】的非主公座位真的能发动它：别的同势力座位交一张【闪】给他。"""
    engine, dodge = _granted_huangtian_engine()
    players = [PassPlayer() for _ in range(4)]

    run_queries(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and e.pending.actor == 1,
    )
    action = find_action(
        engine.pending,
        lambda item: isinstance(item, ActivateSkill) and item.skill_id == HUANGTIAN,
    )
    assert action is not None, "座位 1 的出牌阶段应能发动座位 0 获得的主公技【黄天】"
    engine.submit(action)
    run_queries(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.SELECT_CARDS,
    )
    engine.submit(SelectCards(answers_seq=engine.pending.seq, picks=(0,)))
    run_queries(engine, players, lambda e: dodge in e.state.player(0).hand)

    assert dodge not in engine.state.player(1).hand, "交出的【闪】进了获得者的手牌"


def _hero_card_lord_skill_engine(*, identity):
    """座位 0 = 张角移动版（武将牌载体带【黄天】），身份由参数钉住。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hp=3,
                hp_max=3,
                hero="zhangjiao_mobile",
                identity=identity,
                kingdom=Kingdom.QUN,
            ),
            SeatSpec(hp=4, hp_max=4, identity=Identity.LOYALIST, kingdom=Kingdom.WEI),
        ],
        rule_config=RuleConfig(player_count=2),
    )
    return Engine.from_state(state, seed=3)


def test_a_hero_card_lord_skill_still_does_not_exist_for_a_non_lord():
    """反面对照：**武将牌载体**的主公技在非主公身上仍然不产出（门控没有放松）。"""
    engine = _hero_card_lord_skill_engine(identity=Identity.REBEL)
    session = SimpleNamespace(engine=engine, pending=None)

    instances = {
        instance.skill_id for instance in resolve_instances(engine.state) if instance.owner == 0
    }
    assert HUANGTIAN not in instances, "非主公的武将牌上根本没有主公技（语义 = 不产出）"
    listed = {entry["skill_id"] for entry in build_skills(session, 0)}
    assert HUANGTIAN not in listed
    assert "hero.zhangjiao_mobile.leiji" in listed, "同一张武将牌上的普通技能照旧产出"


def test_a_hero_card_lord_skill_still_exists_for_the_lord():
    """主公分到同一主公技 ⇒ 行为不变：武将牌载体照旧产出一个 `HERO_CARD` 实例。"""
    engine = _hero_card_lord_skill_engine(identity=Identity.LORD)

    instances = [
        instance
        for instance in resolve_instances(engine.state)
        if instance.owner == 0 and instance.skill_id == HUANGTIAN
    ]
    assert len(instances) == 1
    assert instances[0].source.kind is SkillSourceKind.HERO_CARD

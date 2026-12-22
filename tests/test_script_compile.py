"""房间编译 + 十一条子流 + 进入节点 = 抽完（M7 票 17；票 03 §3、§5 / 票 02 §3 / M8 票 11、33）。

三层断言，全部只经 ``sgs.script`` 的公开接缝：

1. **十一条子流**（票 03 §5 的表 + M8 票 11 的 ``script.convert:<节点>`` + 票 33 的
   ``script.relic:<节点>``）：名字一个不多一个不少、每条工厂派生自它自己的名字、同 seed
   同结果；「新增名字不扰动既有序列」的同形断言在 ``tests/test_rng.py``。票 11 / 33 各把一条
   从"别处直拼 / 临时决定"收进这张冻结表，既有各条的名字与派生字节一字不动。
2. **编译** ``Room → PveConfig``：座位 / 阵营 / 主角 / 保护对象 / 胜负 / Boss 座位 /
   授予 / 座位表 / 副本全局技能**逐字段**映射；同快照 + 同 seed ⇒ 同一份 header（自证）；
   两种敌人来源（固定 / 按档抽无放回）与三种缩放（房间引用、引用的 scale 覆盖、
   大节曲线按 ``from_col`` 继承 / 被房间覆盖）。
3. **进入节点 = 抽完**：一次抽完并物化进 ``pending.spec``（战斗种子 / 敌人 / 模板技能 /
   各轮奖励候选 / Boss 的那件遗物 / 商店库存 / 事件 / 问号房揭晓），同 seed 重放逐字段相同；
   可到达集算不出来时**报错**（票 16 的那个出口），不静默软锁。
4. **问号池三源**（M8 票 03）：池来源 `Room.pool` → `Layer.question_pool` → 判红；按 `weight`
   抽源再在源内抽；事件源按 `Event.columns` 与 `seen_events` 过滤、整轮不重复；事件抽完退化
   到战斗源、战斗源也空 ⇒ `EMPTY_POOL_COINS` 且节点直接完成（不产生 ``pending.spec``）。
5. **兵与覆盖**（M8 票 04 / 票 05）：`enter_node` 真的读 ``run.reach``（仙人指路 / 大雾迷途
   的覆盖在"进入下一步"那一下生效、进节点即消耗）；有兵 ⇒ 追加一个 ally 的「兵」座位
   （体力 / 起手 / 护甲 / 技能），阵亡 −1、到 0 消失，`upgrade_troop` 累积且越界判红。
   死路的终局由**结算层**收成 `RunEnded(reason="no_path")`。

进料是手搓的（``tests/support/script_mode.py``）：这一层判的是机械关系，不读内置剧本。
票 03 的新形状在文件末的第七节就地拼（``_library_with`` / ``_question_chain``）。
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from sgs.data import (
    CoinsEffect,
    Gender,
    Event,
    EventColumns,
    EventOption,
    EventPool,
    GlobalSkill,
    GlobalSkillGrant,
    GlobalSkillRef,
    GlobalSkillSide,
    GrantRelicEffect,
    Grid,
    Identity,
    Kingdom,
    Layer,
    Node,
    OpenReachEffect,
    PveSeat,
    PveVictoryKind,
    QuestionEntry,
    QuestionPool,
    QuestionSource,
    RandomSkills,
    RandomTagEffect,
    Rarity,
    Requirement,
    Room,
    RoomKind,
    MoraleEffect,
    Scale,
    ScriptLibrary,
    SetFlagsEffect,
    SkillGrant,
    TagRule,
    TagTrigger,
    UpgradeTroopEffect,
)
from sgs.engine import RandomSource
from sgs.state import ARMOR_CAP
from sgs.script import (
    CONVERT_FACTOR_TAPS,
    CONVERT_SUBSTREAM,
    EMPTY_POOL_COINS,
    RELIC_SUBSTREAM,
    SCRIPT_SUBSTREAMS,
    TAG_SUBSTREAM,
    SEED_LIMIT,
    Backpack,
    BattleSpec,
    CompiledBattle,
    EventSpec,
    NodeStatus,
    RunEnded,
    RunState,
    ScriptError,
    SettleOrder,
    ShopSpec,
    UnknownSpec,
    available_next,
    battle_stream,
    bonus_stream,
    compile_battle,
    convert_factor,
    convert_stream,
    current_node,
    draw_stream,
    enemy_stream,
    enter_node,
    equipped_skills,
    event_stream,
    held_skills,
    hero_seat,
    progress_key,
    relic_stream,
    resolve_scaling,
    reward_stream,
    roster_stream,
    settle_node,
    shop_stream,
    tag_stream,
    uniform_sample,
    unknown_stream,
    weighted_sample,
)
# ``ReachOverride``（M8 票 04）仍未从 ``sgs.script`` 再导出，故测试深导这个**数据形状**
# （``Troop`` 已再导出，这里只为与它同处一行）。补齐再导出是一行的事，留给收口。
from sgs.script.state import ReachOverride, Troop

from support.script_mode import (
    HERO,
    LAYER_ID,
    RELIC_X,
    RELIC_Y,
    SEED,
    SKILL_A,
    SKILL_B,
    SKILL_C,
    SKILL_D,
    SKILL_E,
    SKILL_F,
    SKILL_G,
    SKILL_H,
    backpack,
    completed,
    edge,
    library,
    other_hero_skill_ids,
    probe_layer,
    run_state,
    value_table,
)

NODE_KEY = progress_key(LAYER_ID, "entry")
"""主线入口的进度键：子流名里的 ``<节点>``。"""


def _draws(source: RandomSource, count: int = 5) -> list[int]:
    return [source.randbelow(1000) for _ in range(count)]


def _compile(
    room_id: str = "room.story",
    *,
    node_id: str = "entry",
    lib: ScriptLibrary | None = None,
    **overrides,
):
    """按房间 id + 节点 id 编译一场（房间与节点都取自手搓的库）。"""
    lib = library() if lib is None else lib
    layer = probe_layer()
    room = next(room for room in lib.rooms if room.id == room_id)
    node = next(node for node in layer.nodes if node.id == node_id)
    return compile_battle(
        room=room, node=node, layer=layer, library=lib, run=run_state(**overrides)
    )


def _edited_library(
    *,
    templates: dict[str, dict] | None = None,
    pools: dict[str, tuple[str, ...]] | None = None,
) -> ScriptLibrary:
    """在共用夹具上改写模板 / 技能池（模型不可变，用 ``model_copy`` 造另一份快照）。"""
    base = library()
    edited_templates = tuple(
        template.model_copy(update=templates[template.id])
        if templates and template.id in templates
        else template
        for template in base.templates
    )
    edited_pools = tuple(
        pool.model_copy(update={"skills": pools[pool.id]})
        if pools and pool.id in pools
        else pool
        for pool in base.skill_pools
    )
    return base.model_copy(
        update={"templates": edited_templates, "skill_pools": edited_pools}
    )


def _skills_by_seat(compiled: CompiledBattle) -> dict[int, tuple[str, ...]]:
    """``座位 → 经 grants 拿到的技能 id``（遗物不算；座位序同 header）。"""
    return {
        seat: tuple(
            grant.id
            for grant in compiled.pve.grants
            if grant.seat == seat and grant.kind == "skill"
        )
        for seat in range(len(compiled.pve.identities))
    }


def _enter(node_id: str, **overrides) -> RunState:
    return enter_node(
        run=run_state(**overrides),
        library=library(),
        node_id=node_id,
        value_table=value_table(),
    )


# ---------------------------------------------------------------------------
# 一、十一条子流：名字冻结、各走各的、同 seed 同结果
# ---------------------------------------------------------------------------


FACTORIES = {
    "script.roster": lambda: roster_stream(SEED),
    "script.bonus:<n>": lambda: bonus_stream(SEED, 3),
    "script.battle:<节点>": lambda: battle_stream(SEED, NODE_KEY),
    "script.enemy:<节点>:<座位>": lambda: enemy_stream(SEED, NODE_KEY, 2),
    "script.draw:<节点>": lambda: draw_stream(SEED, NODE_KEY),
    "script.event:<节点>": lambda: event_stream(SEED, NODE_KEY),
    "script.convert:<节点>": lambda: convert_stream(SEED, NODE_KEY),
    "script.relic:<节点>": lambda: relic_stream(SEED, NODE_KEY),
    "script.reward:<节点>:<n>": lambda: reward_stream(SEED, NODE_KEY, 1),
    "script.unknown:<节点>": lambda: unknown_stream(SEED, NODE_KEY),
    "script.shop:<节点>": lambda: shop_stream(SEED, NODE_KEY),
    "script.tag:<节点>": lambda: tag_stream(SEED, NODE_KEY),
}
"""十二条子流的工厂（键 = 票 03 §5 的表 + M8 票 11 的转化台 + 票 33 的事件随机遗物 +
票 34 的标签求值 / ``random_tag``）。"""

RESOLVED = {
    "script.roster": "script.roster",
    "script.bonus:<n>": "script.bonus:3",
    "script.battle:<节点>": f"script.battle:{NODE_KEY}",
    "script.enemy:<节点>:<座位>": f"script.enemy:{NODE_KEY}:2",
    "script.draw:<节点>": f"script.draw:{NODE_KEY}",
    "script.event:<节点>": f"script.event:{NODE_KEY}",
    "script.convert:<节点>": f"{CONVERT_SUBSTREAM}:{NODE_KEY}",
    "script.relic:<节点>": f"{RELIC_SUBSTREAM}:{NODE_KEY}",
    "script.reward:<节点>:<n>": f"script.reward:{NODE_KEY}:1",
    "script.unknown:<节点>": f"script.unknown:{NODE_KEY}",
    "script.shop:<节点>": f"script.shop:{NODE_KEY}",
    "script.tag:<节点>": f"{TAG_SUBSTREAM}:{NODE_KEY}",
}
"""十二条模式代入固定参数后的**字面名字**（与 ``engine/rng.py`` 的哈希派生直接对照）。"""

PATTERNS = tuple(FACTORIES)
"""本文件认识的十二条模式（顺序照票 03 §5 的表；转化台 / 事件随机遗物排在 ``event`` 之后 ——
两条都由事件效果开抽；标签子流排在最后——进节点求值与 ``random_tag`` 共用它）。"""


def test_the_ten_substream_names_are_exactly_the_ticket_table() -> None:
    """名字一个不多一个不少，且**没有** ``script.map:*``（路线不是随机结果）。

    M8 票 11 把 ``script.convert:<节点>`` 收成第十条：票 06 原先在 ``rewards.py`` 直拼这个
    字面量（"在结算时抽定"的转化因子），绕开了"名字只住 ``rng.py``、调用方拿工厂"的纪律。
    票 33 把 ``script.relic:<节点>`` 收成第十一条（事件 ``grant_relic`` 的随机形态）。

    函数名里的 "ten" 是**票 11 的历史锚点**（票 11 的 ``## Answer`` 按名字引用它）：条数
    由本函数的断言钉住，改名只会让当初的验收引用断链。
    """
    assert PATTERNS == (
        "script.roster",
        "script.bonus:<n>",
        "script.battle:<节点>",
        "script.enemy:<节点>:<座位>",
        "script.draw:<节点>",
        "script.event:<节点>",
        "script.convert:<节点>",
        "script.relic:<节点>",
        "script.reward:<节点>:<n>",
        "script.unknown:<节点>",
        "script.shop:<节点>",
        "script.tag:<节点>",
    )
    assert len(PATTERNS) == 12
    assert not any(name.startswith("script.map") for name in PATTERNS)
    assert SCRIPT_SUBSTREAMS == PATTERNS, "公开的冻结清单与测试认识的这十二条一致"


@pytest.mark.parametrize("pattern", PATTERNS)
def test_each_factory_derives_from_its_own_name(pattern: str) -> None:
    """每条工厂 = ``RandomSource(seed).substream(<它自己的名字>)``：逐位相同。

    这是「名字只住一个地方」的机械判据：工厂换个名字，这条当场变红。既有各条一字不改
    （名字没动 ⇒ 派生字节没动），后补的第十 / 第十一条与它们各走各的（见下一条）。
    """
    expected = RandomSource(SEED).substream(RESOLVED[pattern])

    assert _draws(FACTORIES[pattern]()) == _draws(expected)


def test_the_ten_resolved_names_are_pairwise_different() -> None:
    """名字代入参数后两两不同：不会有一条流被两条用途共用（同名即同序列）。

    ``script.convert:<节点>`` 必须与既有九条**两两不同**（票 11 的验收）；票 33 的
    ``script.relic:<节点>`` 同样必须与其余十条两两不同——否则"事件随机遗物"会与某条既有流的
    字节重合，"换一条流抽"就等于没换（同节点里的两拍分不清）。
    """
    resolved = list(RESOLVED.values())

    assert len(set(resolved)) == 12
    assert RESOLVED["script.convert:<节点>"] not in {
        name for pattern, name in RESOLVED.items() if pattern != "script.convert:<节点>"
    }


def test_the_convert_factor_is_reproducible_for_the_same_seed_and_node() -> None:
    """同一 ``(seed, 节点)`` 的转化因子可复现（spec §6.5：结算时抽定、进存档、续档不重抽）。

    因子只认 ``script.convert:<节点>`` 的**第一抽**，四档等距（分子 / 分母的整数对）。
    """
    node_key = progress_key(LAYER_ID, "entry")

    first = convert_factor(seed=SEED, node_key=node_key)
    second = convert_factor(seed=SEED, node_key=node_key)

    assert first == second
    assert first in CONVERT_FACTOR_TAPS
    assert _draws(convert_stream(SEED, node_key)) == _draws(
        RandomSource(SEED).substream(f"script.convert:{node_key}")
    )


def test_the_m8_new_public_names_are_reachable_from_the_subpackage_seams() -> None:
    """票 01 / 票 06 的新公开名都从 ``sgs.data`` / ``sgs.script`` 浅导入（M8 票 11）。

    跨子包只许浅导入（``tests/test_scaffold.py`` 的深导扫描兜底），故"能从子包拿到"是
    下游票（尤其票 09 的界面读 ``ConvertSpec`` 与铜钱区间）的前提。名单是**声明**：将来
    谁把这些名字搬走 / 漏导出，这条当场变红，而不是等调用方撞 import 错。
    """
    import sgs.data as data
    import sgs.script as script_mode

    data_names = (
        "QuestionPool",
        "QuestionEntry",
        "QuestionSource",
        "EventColumns",
        "GlobalSkillGrant",
        "MoraleEffect",
        "MoraleMaxEffect",
        "UpgradeTroopEffect",
        "OpenReachEffect",
        "CloseNodeEffect",
        "OpenConvertEffect",
        "StartBattleEffect",
    )
    script_names = (
        "ConvertSpec",
        "CONVERT_PICK_COUNT",
        "SkillsConverted",
        "convert_pool",
        "convert_target",
        "convert_factor",
        "convert_coins",
        "convert_coin_range",
        "convert_stream",
        "skill_kingdom",
        "RARITY_LADDER",
        "CONVERT_SUBSTREAM",
        "CONVERT_FACTOR_TAPS",
        "CONVERT_COIN_FLOOR",
    )

    assert [name for name in data_names if name not in data.__all__] == []
    assert [name for name in script_names if name not in script_mode.__all__] == []
    assert [name for name in data_names if not hasattr(data, name)] == []
    assert [name for name in script_names if not hasattr(script_mode, name)] == []


def test_the_roster_and_bonus_substreams_are_reserved_names_with_no_consumer() -> None:
    """``script.roster`` / ``script.bonus:<n>`` 是**预留名**（票 35 的裁定，不是待补的实现）。

    - ``script.roster``：内置剧本的 roster **恒为 3 名**（``_script_errors`` 钉 3 名、
      ``RunState.roster_candidates`` 恒 3），3 选 1 由玩家拍板——抽取这一层没有随机，
      所以今天没有消费者；名字先冻在票 03 §5 的表里（M8 票 11 之后共十条），留给"从更大池里抽 3"那种
      内容扩展（要另开票，不是本票的欠账）。
    - ``script.bonus:<n>``：「能人义士」的**赠送选技机制没有落地**（需要用户裁定），
      本仓不凭空实现。名字是预留位，定义在 :mod:`sgs.script.rng` 里已由
      :func:`test_each_factory_derives_from_its_own_name` 钉住。

    这条断言把"零消费者"从"忘了接线"变成**声明**：将来谁给它们接上消费者，就必须在
    这里改掉预留名清单（并说明新机制），不会悄悄长出一套没人裁过的选技随机。
    """
    reserved = ("roster_stream", "bonus_stream")
    src = Path(__file__).resolve().parent.parent / "src" / "sgs"
    call_sites = [
        f"{path.relative_to(src.parent.parent)}::{name}"
        for path in sorted(src.rglob("*.py"))
        if not (path.parent.name == "script" and path.name == "rng.py")
        for name in reserved
        if f"{name}(" in path.read_text(encoding="utf-8")
    ]

    assert call_sites == [], (
        "script.roster / script.bonus 是预留名（票 35）：生产代码里不该有消费者，"
        f"实得 {call_sites}"
    )


def test_the_same_seed_draws_the_same_sequence_from_every_script_stream() -> None:
    """同 seed ⇒ 每条流各自给自己同一串数（可复现的地基）。"""
    for pattern in PATTERNS:
        assert _draws(FACTORIES[pattern]()) == _draws(FACTORIES[pattern]()), pattern


def test_the_node_key_keeps_two_layers_apart() -> None:
    """``<节点>`` 是进度键：两层各有一个 ``n1`` 时，两条子流不共用序列。"""
    left = _draws(battle_stream(SEED, progress_key("l1", "n1")))
    right = _draws(battle_stream(SEED, progress_key("l2", "n1")))

    assert left != right


def test_a_stream_name_component_must_be_well_formed() -> None:
    with pytest.raises(ValueError):
        battle_stream(SEED, "")
    with pytest.raises(ValueError):
        reward_stream(SEED, NODE_KEY, -1)


# ---------------------------------------------------------------------------
# 二、两个取数工具：无放回、按权重
# ---------------------------------------------------------------------------


def test_uniform_sample_never_repeats_and_stops_at_the_pool_size() -> None:
    source = RandomSource(SEED).substream("probe")

    picked = uniform_sample(pool=("a", "b", "c"), count=3, source=source)

    assert sorted(picked) == ["a", "b", "c"], "无放回抽 3 个 = 池里的 3 个"
    assert len(uniform_sample(pool=("a", "b"), count=5, source=source)) == 2, "不够就有几张给几张"


def test_weighted_sample_follows_the_weights_and_never_repeats() -> None:
    """权重 0 的条目永不抽中；抽 ``count`` 个时逐张不放回（结果里没有重复）。"""
    for seed in range(20):
        source = RandomSource(seed).substream("probe")

        picked = weighted_sample(
            pool=("a", "b", "c"), weights={"a": 60, "b": 25, "c": 0}, count=2, source=source
        )

        assert sorted(picked) == ["a", "b"]
        assert "c" not in picked


def test_weighted_sample_hands_the_pool_back_when_every_weight_is_zero() -> None:
    source = RandomSource(SEED).substream("probe")

    assert weighted_sample(pool=("a", "b"), weights={"a": 0, "b": 0}, count=2, source=source) == ()


# ---------------------------------------------------------------------------
# 三、编译：房间 → PveConfig 逐字段
# ---------------------------------------------------------------------------


def test_the_compiled_battle_maps_every_field_of_the_room() -> None:
    """座位 / 阵营 / 主角 / 保护对象 / 胜负 / Boss / 座位表，逐项对得上房间数据。"""
    pve = _compile(backpack=backpack(SKILL_A, SKILL_B)).pve

    assert pve.identities == (
        Identity.ALLY,
        Identity.ALLY,
        Identity.ENEMY,
        Identity.ENEMY,
    ), "0 号主角 + 1 名 AI 队友 + 2 名敌人"
    assert pve.principal == 0, "主角恒为 0 号座（票 03 §3）"
    assert pve.protected_ally == 1, "受保护对象 = allies 里那一名队友的绝对座位"
    assert pve.victory.kind is PveVictoryKind.ROUT
    assert pve.boss is None, "rout 这类胜利条件不带 boss 座位"

    seats = pve.seats
    assert [seat.hero for seat in seats] == [HERO, None, None, None]
    assert [seat.name for seat in seats] == ["界刘备", "义军什长", "黄巾力士", "黄巾渠帅"]
    assert [(seat.hp, seat.hp_max) for seat in seats] == [(4, 4), (3, 3), (3, 3), (4, 4)]


def test_the_principal_seat_is_the_chosen_hero_from_the_hero_table() -> None:
    """主角座位 = ``run.chosen_hero`` 在武将表里的那一行（体力 / 势力 / 性别都来自数据）。"""
    principal = _compile().pve.seats[0]

    assert principal == hero_seat(HERO)
    assert (principal.hp, principal.hp_max) == (4, 4)
    assert principal.kingdom.value == "shu"
    assert principal.gender.value == "male"


def test_a_hero_seat_keeps_the_four_equipped_skills_and_the_relics() -> None:
    """4 条出战技能 + 遗物都经 ``grants`` 进 header（票 02 §10.3），遗物只授主角。"""
    compiled = _compile(backpack=backpack(SKILL_A, SKILL_B), relics=(RELIC_X, RELIC_Y))

    seat_zero = [grant for grant in compiled.pve.grants if grant.seat == 0]

    assert [(grant.kind, grant.id) for grant in seat_zero] == [
        ("skill", SKILL_A),
        ("skill", SKILL_B),
        ("relic", RELIC_X),
        ("relic", RELIC_Y),
    ]
    assert all(grant.kind == "skill" for grant in compiled.pve.grants if grant.seat != 0)


def test_the_ai_seats_get_their_template_skills_through_grants() -> None:
    """AI 座位的技能 = 模板的 ``initial_skills`` + 从技能池里抽到的（无放回）。"""
    compiled = _compile()
    per_seat = {
        seat: tuple(grant.id for grant in compiled.pve.grants if grant.seat == seat)
        for seat in range(4)
    }

    assert per_seat[1] == (SKILL_E,), "队友模板的固定技能"
    assert per_seat[3] == (SKILL_C,), "渠帅模板的固定技能（随机池为空）"
    drawn = per_seat[2]
    assert 1 <= len(drawn) <= 2, "小怪模板 random.count = [1, 2]"
    assert len(set(drawn)) == len(drawn), "无放回：同座位不重复"
    assert set(drawn) <= {SKILL_A, SKILL_B, SKILL_D}, "只从它自己的技能池里抽"


def test_the_template_random_skill_count_covers_both_ends_of_its_range() -> None:
    """``random.count = [1, 2]`` 的两端都真会发生（不是恒 1 / 恒 2）。"""
    counts = {
        len(
            [
                grant
                for grant in _compile(seed=seed).pve.grants
                if grant.seat == 2
            ]
        )
        for seed in range(40)
    }

    assert counts == {1, 2}


# ---------------------------------------------------------------------------
# 三、AI 座位技能预算 6 + 池内重复 = 权重（M7 票 03；spec D7 / D8）
# ---------------------------------------------------------------------------


def test_the_template_skill_draw_is_byte_identical_for_a_pool_without_duplicates() -> None:
    """池无重复、也不与初始重叠 ⇒ 抽签序列逐字不变（内置剧本与本夹具都是这形状）。

    ``SEED`` 下小怪座位抽到的就是这一条（旧实现在同一 seed 的读数）：新实现只把候选
    换成「池 − 初始」，而候选逐字等于 ``pool.skills`` ⇒ 同一串 ``randbelow`` 抽到同一条。
    """
    assert _skills_by_seat(_compile())[2] == (SKILL_B,)


def test_four_initial_skills_plus_one_random_compile() -> None:
    """4 初始 + ``count=[1,1]`` ⇒ 5 条 ≤ 6：编得过（票 03 D7 的直接收益）。"""
    lib = _edited_library(
        templates={
            "tpl.grunt": {
                "initial_skills": (SKILL_E, SKILL_F, SKILL_G, SKILL_H),
                "random": RandomSkills(pool="pool.grunts", count=(1, 1)),
            }
        }
    )
    skills = _skills_by_seat(_compile(lib=lib))[2]

    assert skills[:4] == (SKILL_E, SKILL_F, SKILL_G, SKILL_H)
    assert len(skills) == 5, "4 条初始 + 1 条随机"
    assert set(skills[4:]) <= {SKILL_A, SKILL_B, SKILL_D}, "只从自己的池里抽"


def test_four_initial_skills_plus_two_random_reach_the_six_skill_ceiling() -> None:
    """4 初始 + 抽到 2 条 = 6 条：上限之内，``PveConfig`` 照收。"""
    lib = _edited_library(
        templates={
            "tpl.grunt": {
                "initial_skills": (SKILL_E, SKILL_F, SKILL_G, SKILL_H),
                "random": RandomSkills(pool="pool.grunts", count=(2, 2)),
            }
        }
    )
    skills = _skills_by_seat(_compile(lib=lib))[2]

    assert len(skills) == 6
    assert len(set(skills)) == 6, "同座位不重复"
    assert skills[:4] == (SKILL_E, SKILL_F, SKILL_G, SKILL_H)


def test_a_pool_may_repeat_an_id_but_the_drawn_skills_stay_distinct() -> None:
    """池 ``[A, A, B]``：重复条目只加权；抽出的结果按 id 去重、且不含该座位的初始技能。

    这里池 ``[A, A, B]``、初始 ``[B]``，``count=[2,2]``：候选只剩两条 A（B 属初始技能），
    抽到后按首次出现去重成一条 ⇒ 结果 ``(B, A)``，条数 2 < 初始 1 + count 2（不补抽）。
    """
    lib = _edited_library(
        pools={"pool.grunts": (SKILL_A, SKILL_A, SKILL_B)},
        templates={
            "tpl.grunt": {
                "initial_skills": (SKILL_B,),
                "random": RandomSkills(pool="pool.grunts", count=(2, 2)),
            }
        },
    )
    skills = _skills_by_seat(_compile(lib=lib))[2]

    assert skills == (SKILL_B, SKILL_A)
    assert len(set(skills)) == len(skills)


def test_a_pool_with_a_repeated_id_weights_the_draw_toward_it() -> None:
    """池 ``[A, A, B]`` 的权重方向：固定 seed 序列里 A 的出现次数 > B（不断单次）。

    ``count=[1,1]``，候选 = 池（初始为空）⇒ 按条目无放回 ⇒ A 占 2/3。
    """
    lib = _edited_library(
        pools={"pool.grunts": (SKILL_A, SKILL_A, SKILL_B)},
        templates={
            "tpl.grunt": {"random": RandomSkills(pool="pool.grunts", count=(1, 1))}
        },
    )
    drawn = [
        _skills_by_seat(_compile(lib=lib, seed=seed))[2][0] for seed in range(120)
    ]

    assert set(drawn) == {SKILL_A, SKILL_B}
    assert drawn.count(SKILL_A) > drawn.count(SKILL_B), "重复条目 = 更重的权重"


def test_two_enemy_seats_may_be_granted_the_same_skill() -> None:
    """不同敌人各走自己的子流，**可以**拿到同一条：``PveConfig`` 只拒同座位重复。"""
    lib = _edited_library(
        pools={"pool.grunts": (SKILL_A,)},
        templates={
            "tpl.grunt": {"random": RandomSkills(pool="pool.grunts", count=(1, 1))},
            "tpl.brute": {
                "initial_skills": (),
                "random": RandomSkills(pool="pool.grunts", count=(1, 1)),
            },
        },
    )
    skills = _skills_by_seat(_compile(lib=lib))

    assert skills[2] == (SKILL_A,)
    assert skills[3] == (SKILL_A,), "两个敌方座位（2 / 3）拿到同一条也合法"


def test_a_template_over_six_skills_still_raises_too_many_skills() -> None:
    """``initial + random > 6`` 仍报 ``too_many_skills``（文案带 6 与主角口径）。"""
    lib = _edited_library(
        templates={
            "tpl.grunt": {
                "initial_skills": (SKILL_E, SKILL_F, SKILL_G, SKILL_H),
                "random": RandomSkills(pool="pool.grunts", count=(3, 3)),
            }
        }
    )

    with pytest.raises(ScriptError) as caught:
        _compile(lib=lib)

    assert caught.value.rule_id == "script.compile.too_many_skills"
    reason = caught.value.reason
    assert "6" in reason and "AI 座位上限 6" in reason and "主角 4" in reason


def test_the_battle_seed_is_the_first_draw_of_the_battle_stream() -> None:
    """``script.battle:<节点>`` 的第一个数就是这一场的种子（之后才是缩放）。"""
    expected = RandomSource(SEED).substream(f"script.battle:{NODE_KEY}").randbelow(1 << 64)

    assert _compile().battle_seed == expected


def test_the_same_snapshot_and_seed_compile_the_same_header() -> None:
    """同快照 + 同 seed ⇒ 同一 ``PveConfig``（header 自证：逐字段相等）。"""
    first = _compile(backpack=backpack(SKILL_A))
    second = _compile(backpack=backpack(SKILL_A))

    assert first.pve == second.pve
    assert first.battle_seed == second.battle_seed


def test_a_room_without_a_battle_is_refused() -> None:
    """非战斗房没有可编译的 ``PveConfig``（``kind`` 决定载荷，票 03 §1）。"""
    lib = library()
    layer = probe_layer()
    node = next(node for node in layer.nodes if node.id == "entry")
    event_room = next(room for room in lib.rooms if room.id == "room.event")

    with pytest.raises(ScriptError) as caught:
        compile_battle(room=event_room, node=node, layer=layer, library=lib, run=run_state())

    assert caught.value.rule_id == "script.compile.not_a_battle_room"


def test_an_unknown_room_is_not_compiled_as_a_battle() -> None:
    """问号房自己没有战斗：揭晓内层之后才谈编译（票 03 §2 的禁止递归）。"""
    lib = library()
    layer = probe_layer()
    unknown = next(room for room in lib.rooms if room.id == "room.unknown")
    node = next(node for node in layer.nodes if node.id == "unknown")

    with pytest.raises(ScriptError) as caught:
        compile_battle(room=unknown, node=node, layer=layer, library=lib, run=run_state())

    assert caught.value.rule_id == "script.compile.not_a_battle_room"
    assert unknown.kind is RoomKind.UNKNOWN


def test_compiling_a_battle_room_for_a_run_inside_one_is_refused() -> None:
    """节点内不再编译（进入节点 = 一个事务；编译只发生在进入那一步）。"""
    inside = _enter("entry")
    lib = library()
    layer = probe_layer()

    with pytest.raises(ScriptError) as caught:
        compile_battle(
            room=next(room for room in lib.rooms if room.id == "room.story"),
            node=next(node for node in layer.nodes if node.id == "entry"),
            layer=layer,
            library=lib,
            run=inside,
        )

    assert caught.value.rule_id == "script.enter.node_in_progress"


def test_the_compiled_header_passes_the_growth_limits() -> None:
    """编译出来的 header 一律过得去 ``PveConfig`` 的校验矩阵（票 09 / 票 03 D7）：
    主角每座技能 ≤4、AI 座位 ≤6。"""
    compiled = _compile(backpack=backpack(SKILL_A, SKILL_B, SKILL_C, SKILL_D))

    for seat, skills in _skills_by_seat(compiled).items():
        assert len(skills) <= (4 if seat == 0 else 6), seat
    assert isinstance(compiled.pve.seats[0], PveSeat)


def test_the_seat_table_always_lines_up_with_the_identities() -> None:
    for room_id, node_id in (
        ("room.story", "entry"),
        ("room.draw", "draw"),
        ("room.boss", "boss"),
    ):
        pve = _compile(room_id, node_id=node_id).pve

        assert len(pve.seats) == len(pve.identities)
        assert pve.identities[0] is Identity.ALLY


def test_the_boss_seat_is_the_enemy_marked_boss() -> None:
    """``slay_boss`` ⇒ ``boss`` 指向那个 ``boss: true`` 的敌方座位（绝对座位号）。"""
    pve = _compile("room.boss", node_id="boss").pve

    assert pve.victory.kind is PveVictoryKind.SLAY_BOSS
    assert pve.boss == 1
    assert pve.identities[1] is Identity.ENEMY


def test_a_grant_keeps_the_three_fields_of_ticket_09() -> None:
    """``SkillGrant`` 的形状照票 09：``{seat, kind, id}``，编译不多写一个字段。"""
    grant = _compile(backpack=backpack(SKILL_A)).pve.grants[0]

    assert isinstance(grant, SkillGrant)
    assert set(grant.model_dump()) == {"seat", "kind", "id"}
    assert (grant.seat, grant.kind, grant.id) == (0, "skill", SKILL_A)


def test_an_empty_equipped_slot_costs_nothing_in_the_header() -> None:
    """空背包 ⇒ 主角零授予（不是"四个空 id"）。"""
    compiled = _compile()

    assert [grant for grant in compiled.pve.grants if grant.seat == 0] == []


# ---------------------------------------------------------------------------
# 四、两种敌人来源
# ---------------------------------------------------------------------------


def test_a_fixed_enemy_list_keeps_the_authored_order() -> None:
    assert _compile().enemy_templates == ("tpl.grunt", "tpl.brute")


def test_the_band_draw_never_repeats_a_template_and_stays_inside_the_band() -> None:
    """按档抽：同 ``band`` 内无放回，个数落在 ``count`` 区间里（两端都会出现）。"""
    seen_counts: set[int] = set()
    for seed in range(40):
        drawn = _compile("room.draw", node_id="draw", seed=seed).enemy_templates

        seen_counts.add(len(drawn))
        assert len(set(drawn)) == len(drawn), "无放回"
        assert set(drawn) <= {"tpl.grunt", "tpl.brute"}, "只抽同 band 的模板"
    assert seen_counts == {1, 2}, "count = [1, 2] 的两端都真会发生"


def test_a_drawn_enemy_is_a_composite_seat_with_its_template_name() -> None:
    """抽到的敌人照样落成合成武将（``hero=None`` + 模板名），座位数 = 1 + 抽到的个数。"""
    compiled = _compile("room.draw", node_id="draw")
    names = {"tpl.grunt": "黄巾力士", "tpl.brute": "黄巾渠帅"}

    enemies = compiled.pve.seats[1:]
    assert len(enemies) == len(compiled.enemy_templates)
    assert [seat.hero for seat in enemies] == [None] * len(enemies)
    assert [seat.name for seat in enemies] == [
        names[template] for template in compiled.enemy_templates
    ]


# ---------------------------------------------------------------------------
# 五、缩放：房间引用 / 覆盖 / 大节曲线继承
# ---------------------------------------------------------------------------


def _bonuses(pve) -> list[tuple[int, int, int]]:
    return [(seat.hp_max_bonus, seat.draw_bonus, seat.slash_damage_bonus) for seat in pve.seats]


def test_global_skills_scale_only_the_side_they_name() -> None:
    """``gs.enemy`` 只缩放敌方座位：主角与队友一分不加，敌人的三档各自落在区间内。"""
    pve = _compile().pve

    assert _bonuses(pve)[:2] == [(0, 0, 0), (0, 0, 0)]
    for seat in pve.seats[2:]:
        assert 1 <= seat.hp_max_bonus <= 2, "hp 区间 [1, 2]"
        assert 0 <= seat.draw_bonus <= 1, "draw 区间 [0, 1]"
        assert 1 <= seat.slash_damage_bonus <= 3, "slash 区间 [1, 3]"


def test_the_scaled_values_depend_on_the_seed() -> None:
    """缩放是**抽出来的**（同 seed 同值、不同 seed 一般不同），不是写死的常数。"""
    first = _compile(seed=1).pve
    again = _compile(seed=1).pve
    other = _compile(seed=2).pve

    assert _bonuses(first) == _bonuses(again)
    assert _bonuses(first) != _bonuses(other)


def test_an_ally_side_global_skill_scales_the_ally_side_and_overrides_the_layer_curve() -> None:
    """房间写了 ``global_skills`` 就**覆盖**大节曲线（不是相加）：``gs.ally`` 的区间是定值。"""
    pve = _compile("room.ally_buff", node_id="late").pve

    assert _bonuses(pve)[:2] == [(2, 1, 0), (2, 1, 0)], (
        "友方两座都吃 gs.ally；大节 col 2 的 (1, 0, 2) 不叠加"
    )
    assert [seat.hp_max_bonus for seat in pve.seats[2:]] == [0]


def test_a_referenced_scale_overrides_the_definition_field_by_field() -> None:
    """``GlobalSkillRef.scale`` 逐档覆盖定义：覆盖成 0 就不能再抽到定义里的区间。"""
    pve = _compile("room.scale_override", node_id="draw").pve

    assert _bonuses(pve) == [(0, 0, 0), (0, 0, 0)]


def test_the_layer_curve_is_inherited_by_column() -> None:
    """大节 ``default_scaling`` 按「最后一段 ``from_col <= 当前列``」继承，只缩放敌方。"""
    early = _bonuses(_compile("room.draw", node_id="draw").pve)[1:]
    assert set(early) == {(0, 0, 0)}, "col 1 落在第一段（全 0）"

    late = _bonuses(_compile("room.draw", node_id="late").pve)[1:]
    assert late and set(late) == {(1, 0, 2)}, "col 2 落在第二段：hp +1、slash +2"


def test_a_layer_without_a_curve_scales_nothing() -> None:
    """大节没写曲线、房间也没写全局技能 ⇒ 不缩放（``resolve_scaling`` 空）。"""
    lib = library()
    deadend = next(script for script in lib.scripts if script.id == "deadend")
    layer = deadend.layers[0]

    assert layer.default_scaling == ()
    assert resolve_scaling(battle=None, layer=layer, col=0, library=lib) == ()


def test_resolve_scaling_names_the_side_and_the_span() -> None:
    """``resolve_scaling`` 把房间引用与大节曲线合成一份「对哪一侧、哪三个区间」。"""
    lib = library()
    story = next(room for room in lib.rooms if room.id == "room.story")

    resolved = resolve_scaling(battle=story.battle, layer=probe_layer(), col=0, library=lib)

    assert len(resolved) == 1
    assert resolved[0].side.value == "enemy"
    assert resolved[0].scale == Scale(hp=(1, 2), draw=(0, 1), slash=(1, 3))


# ---------------------------------------------------------------------------
# 六、进入节点 = 一次抽完（物化进 pending.spec）
# ---------------------------------------------------------------------------


def test_entering_a_battle_room_materialises_every_random_fact() -> None:
    """战斗节点一次抽完：种子 / 敌人 / 模板技能 / 各轮候选全在 ``pending.spec`` 里。"""
    run = _enter("entry")

    assert run.pending is not None
    assert run.pending.node_id == NODE_KEY
    spec = run.pending.spec
    assert isinstance(spec, BattleSpec)
    assert spec.pve.seats[0].hero == HERO
    assert spec.enemy_templates == ("tpl.grunt", "tpl.brute")
    assert spec.battle_seed == _compile().battle_seed
    assert [len(round_) for round_ in spec.rewards] == [3, 2], (
        "轮次 = 模板累加（渠帅 pick3 → 3 张）+ 房间 extra（pick2 → 2 张）"
    )
    assert spec.boss_relic is None, "非 Boss 房不发遗物"


def test_each_reward_round_offers_distinct_skills_from_the_enabled_pool() -> None:
    """每轮候选互不相同、只出已启用的技能、不重复玩家已持有的（票 02 §3）。"""
    run = _enter("entry", backpack=backpack(SKILL_A))
    assert run.pending is not None and isinstance(run.pending.spec, BattleSpec)
    rounds = run.pending.spec.rewards
    offered = [skill for round_ in rounds for skill in round_]

    assert all(len(set(round_)) == len(round_) for round_ in rounds), "一轮之内不重复"
    assert len(set(offered)) == len(offered), "整场结算的候选跨轮也不重复"
    assert set(offered) <= {SKILL_B, SKILL_C, SKILL_D, SKILL_E, SKILL_G, SKILL_H}, (
        "已持有的（A）与禁用的（F）都排除"
    )
    assert SKILL_F not in offered, "价值表里禁用的技能不进池"


def test_entering_the_same_node_twice_draws_the_same_spec() -> None:
    """同 run seed ⇒ 同 ``spec``（进入节点这件事本身是纯函数）。"""
    first = _enter("entry")
    second = _enter("entry")

    assert first.pending is not None and second.pending is not None
    assert first.pending.spec == second.pending.spec


def test_entering_a_node_nobody_offers_is_a_readable_error() -> None:
    """不在可到达集里的节点进不去（出口只在打到最后才开）。"""
    with pytest.raises(ScriptError) as caught:
        _enter("exit")

    assert caught.value.rule_id == "script.enter.unreachable_node"
    assert caught.value.loc == progress_key(LAYER_ID, "exit")


def test_entering_a_node_while_inside_one_is_a_readable_error() -> None:
    inside = _enter("entry")

    with pytest.raises(ScriptError) as caught:
        enter_node(
            run=inside, library=library(), node_id="event", value_table=value_table()
        )

    assert caught.value.rule_id == "script.enter.node_in_progress"


def test_a_dead_end_before_entering_ends_the_run_with_no_path() -> None:
    """可到达集算不出来 ⇒ **结算层**收成 ``RunEnded(reason="no_path")``（M8 票 04 / Q21）。

    票 04 把 ``DeadEndError`` 换成了 ``RunEnded``：这一步的结算返回 ``run=None`` +
    ``outcome="failed"``，整轮在"前路断绝"上结束——不是抛错让调用方去猜。可读错误那一层
    （``available_next`` 的 ``DeadEndError``）只在**交互入口**问"下一步能去哪"时才升级；
    结算之后已经没有"再进入"这一步，故这里不再期望任何异常。
    """
    deadend = library()
    entered = enter_node(
        run=run_state(script_id="deadend"),
        library=deadend,
        node_id="a",
        value_table=value_table(),
    )
    settled = settle_node(
        run=entered, library=deadend, value_table=value_table(), order=SettleOrder()
    )

    assert settled.run is None, "前路断绝 = 整轮结束（M8 票 04）：run 不再交回来"
    assert settled.outcome == "failed"
    assert settled.events[-1] == RunEnded(reason="no_path"), (
        "终局原因落在事件序列的最后一条：step 的结算顺序 = 关节点 / 扣钱 / 扣士气 / 判路"
    )


def test_entering_a_node_honours_the_reach_override_written_into_the_run() -> None:
    """``run.reach`` **真的被 ``enter_node`` 读到**（M8 票 04 的遗留接线，本票补）。

    仙人指路 / 大雾迷途把覆盖写进存档；进入下一步时 ``available_next`` 必须带上它，否则
    覆盖只是存档里的一句死话。这里从 ``unknown`` 写一条"下一列只许进 ``shop``"的覆盖：
    ``unknown`` 的出边只到 ``late``（col 2），故不读覆盖时 ``shop`` 根本不在候选里。
    """
    reach = ReachOverride(
        col=1, nodes=("shop",), source=progress_key(LAYER_ID, "unknown")
    )
    run = run_state(node_status=completed(LAYER_ID, "unknown"))
    run = run.model_copy(update={"reach": reach})

    entered = enter_node(
        run=run, library=library(), node_id="shop", value_table=value_table()
    )

    assert entered.pending is not None
    assert isinstance(entered.pending.spec, ShopSpec), (
        "覆盖点名的节点成了候选 ⇒ 真进了它，而不是按 unknown→late 的出边走"
    )
    assert entered.reach is None, "进节点即消耗（票 04 的落盘纪律）"


def test_entering_a_shop_materialises_the_whole_stock_once() -> None:
    """商店库存 6 技能 + 2 遗物，进入即物化（售完不补货 = 库存进档，票 03 §1）。"""
    run = _enter("shop", node_status=completed(LAYER_ID, "entry"))

    assert run.pending is not None
    spec = run.pending.spec
    assert isinstance(spec, ShopSpec)
    assert len(spec.stock.skills) == 6, "已启用 7 条 ⇒ 货架卖满 6 格（上限 6）"
    assert len(spec.stock.relics) == 2
    assert set(spec.stock.skills) <= {
        SKILL_A, SKILL_B, SKILL_C, SKILL_D, SKILL_E, SKILL_G, SKILL_H
    }
    assert set(spec.stock.relics) == {RELIC_X, RELIC_Y}
    assert (
        _enter("shop", node_status=completed(LAYER_ID, "entry")).pending.spec == spec
    ), "同 seed 同库存"


def test_entering_an_event_draws_one_event_from_its_pool() -> None:
    """事件节点进入即抽事件：``event_id`` 落在该事件池里，后果随机在此物化。"""
    run = _enter("event", node_status=completed(LAYER_ID, "entry"))

    assert run.pending is not None
    spec = run.pending.spec
    assert isinstance(spec, EventSpec)
    assert spec.event_id in {"ev.village", "ev.ambush"}
    assert spec.outcome_rolls == {}, "v1 的事件效果都是定值，没有可抽的后果（票 17 读法）"
    assert _enter("event", node_status=completed(LAYER_ID, "entry")).pending.spec == spec


def _single_event_library(event_id: str = "ev.ambush") -> ScriptLibrary:
    """共用夹具 + 一间**单条事件**的事件房，挂到 ``probe`` 的 ``event`` 节点上（M8 票 19）。"""
    base = library()
    room = Room(
        id="room.event.single",
        name="神秘商人",
        kind=RoomKind.EVENT,
        event=event_id,
    )
    probe = probe_layer()
    layer = probe.model_copy(
        update={
            "nodes": tuple(
                node.model_copy(update={"room": room.id}) if node.id == "event" else node
                for node in probe.nodes
            )
        }
    )
    return _library_with(layer=layer, extra_rooms=(room,))


def test_an_event_room_with_a_single_event_materialises_exactly_that_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """事件房直接挂单条事件（M8 票 19）：物化**那一条**，不抽签、不消耗 ``script.event:``。

    "不消耗子流"只能从**取数口**上断：``event_stream`` 是那一抽的唯一入口，单条事件的分支
    连工厂都不该调（连开两次因此是同一条，且不会在 ``script.event:<节点>`` 上留下任何字节）。
    """
    import sgs.script.compile as compile_module

    calls: list[str] = []
    real = compile_module.event_stream

    def spy(seed: int, node_id: str):  # noqa: ANN202 - 探针，只为记录调用
        calls.append(node_id)
        return real(seed, node_id)

    monkeypatch.setattr(compile_module, "event_stream", spy)
    lib = _single_event_library()

    first = _enter_in(lib, "event", node_status=completed(LAYER_ID, "entry"))
    second = _enter_in(lib, "event", node_status=completed(LAYER_ID, "entry"))

    assert isinstance(first.pending.spec, EventSpec)
    assert first.pending.spec.event_id == "ev.ambush", "物化的是房间写的那一条"
    assert first.pending.spec.outcome_rolls == {}, "定值效果没有可抽的后果"
    assert second.pending.spec == first.pending.spec, "连开两次同一条"
    assert calls == [], f"单条事件不许建 / 消耗 script.event: 子流：{calls}"


def test_an_event_room_with_an_event_pool_still_draws_and_consumes_its_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """池房**不变**（M8 票 19）：仍走 ``script.event:<节点>`` 抽一条，池的语义一字不动。"""
    import sgs.script.compile as compile_module

    calls: list[str] = []
    real = compile_module.event_stream

    def spy(seed: int, node_id: str):  # noqa: ANN202 - 探针，只为记录调用
        calls.append(node_id)
        return real(seed, node_id)

    monkeypatch.setattr(compile_module, "event_stream", spy)

    run = _enter("event", node_status=completed(LAYER_ID, "entry"))

    assert isinstance(run.pending.spec, EventSpec)
    assert run.pending.spec.event_id in {"ev.village", "ev.ambush"}, "池房仍按池抽"
    assert calls == [progress_key(LAYER_ID, "event")], (
        f"池房仍从 script.event:<节点> 抽一次：{calls}"
    )


def test_entering_a_question_room_reveals_the_inner_room_and_its_spec() -> None:
    """问号房进入即揭晓：内层房间 id + 内层物化 spec 一起进档（重进不重抽）。

    票 25 起第一列只抽事件，故"揭晓成战斗房"这一支摆在 col 1（``entry`` 之后）。
    """
    entries = (
        QuestionEntry(source=QuestionSource.ROOM, room="room.draw", weight=1),
    )
    room = Room(
        id="room.q.inner", name="问号（揭晓战斗）", kind=RoomKind.UNKNOWN, pool=entries
    )
    lib = _library_with(
        layer=_questions_after_entry(1, room_id=room.id), extra_rooms=(room,)
    )

    run = _enter_in(
        lib, "q0", node_status=completed(LAYER_ID, "entry")
    )

    assert run.pending is not None
    spec = run.pending.spec
    assert isinstance(spec, UnknownSpec)
    assert spec.revealed.room == "room.draw"
    assert isinstance(spec.revealed.spec, BattleSpec)
    assert spec.revealed.spec.enemy_templates, "内层战斗也已经抽完"


def test_a_question_room_that_reveals_an_event_keeps_the_event_spec() -> None:
    run = _enter("unknown")

    assert run.pending is not None
    spec = run.pending.spec
    assert isinstance(spec, UnknownSpec)
    assert spec.revealed.room == "room.event"
    assert isinstance(spec.revealed.spec, EventSpec)


def test_entering_a_boss_room_draws_the_relic_it_will_hand_over() -> None:
    """Boss 的那 1 件遗物也在进入时抽定（``None`` = 无货 ⇒ 结算折 10 铜钱）。"""
    run = _enter("boss", node_status=completed(LAYER_ID, "late"))

    assert run.pending is not None
    spec = run.pending.spec
    assert isinstance(spec, BattleSpec)
    assert spec.boss_relic in {RELIC_X, RELIC_Y}
    assert [len(round_) for round_ in spec.rewards] == [3, 3, 1], (
        "两次固定的三选一 + extra_reward 的 pick1"
    )


def test_entering_a_shop_with_no_relics_in_the_table_stocks_only_skills() -> None:
    """货架上限不是下限：表里没有遗物时库存的遗物段为空（有几张给几张）。"""
    table = value_table().model_copy(update={"relics": {}})

    run = enter_node(
        run=run_state(node_status=completed(LAYER_ID, "entry")),
        library=library(),
        node_id="shop",
        value_table=table,
    )

    assert run.pending is not None and isinstance(run.pending.spec, ShopSpec)
    assert run.pending.spec.stock.relics == ()
    assert len(run.pending.spec.stock.skills) == 6, "已启用 7 条 ⇒ 技能段照样卖满"


def test_the_backpack_reads_out_the_equipped_slots_and_everything_held() -> None:
    """背包派生读法：出战槽里有什么、整包有什么（授予与学习池都读它们）。"""
    bag = Backpack(slots=(SKILL_A, None, SKILL_B, None, SKILL_C) + (None,) * 19)

    assert equipped_skills(bag) == (SKILL_A, SKILL_B)
    assert held_skills(bag) == (SKILL_A, SKILL_B, SKILL_C)


def test_a_value_table_is_never_mutated_by_entering_a_node() -> None:
    """进入节点只读表：抽完不会把池子改坏（无副作用）。"""
    table = value_table()
    before = table.model_dump()

    assert enter_node(
        run=run_state(), library=library(), node_id="entry", value_table=table
    ).pending is not None
    assert table.model_dump() == before
    assert Rarity.COMMON in {value.rarity for value in table.skills.values()}


# ---------------------------------------------------------------------------
# 七、问号池三源 / 整轮去重 / 抽完退化（M8 票 03；spec §2 与 Q11/36、Q6、Q40）
# ---------------------------------------------------------------------------
#
# 进料就地拼：``tests/support/script_mode.py`` 是别的票的夹具，本票不改它。三类来源各一条
# 条目：事件源引用事件池、战斗源内联房间 id 列表、房间源直接引用一个商店房。


def _passing_event(event_id: str, **overrides) -> Event:
    """一条无后果的事件（抽中就结算，不关心效果）。"""
    return Event(
        id=event_id,
        name=event_id,
        options=(EventOption(text="过"),),
        **overrides,
    )


def _question_chain(count: int, *, room_id: str) -> Layer:
    """一条直线：``count`` 间问号房按列排开（进入 → 结算 → 下一间）。"""
    return Layer(
        id=LAYER_ID,
        name="问号房长廊",
        grid=Grid(rows=1, cols=count),
        nodes=tuple(
            Node(id=f"q{index}", row=0, col=index, room=room_id)
            for index in range(count)
        ),
        edges=tuple(edge(f"q{index}", f"q{index + 1}") for index in range(count - 1)),
    )


def _questions_after_entry(count: int, *, room_id: str) -> Layer:
    """``entry(0,0) → q0(0,1) → …``：问号房全部落在 **col > 0**（第一列引擎过滤之外）。

    票 25 起第一列的问号房只抽事件；"揭晓成战斗 / 商店"与"事件抽完退化到战斗"这两支
    只能摆在非第一列，故单给一条从 ``entry`` 走进去的长廊。
    """
    nodes = (
        Node(id="entry", row=0, col=0, room="room.shop"),
        *(
            Node(id=f"q{index}", row=0, col=index + 1, room=room_id)
            for index in range(count)
        ),
    )
    edges = (
        edge("entry", "q0"),
        *(edge(f"q{index}", f"q{index + 1}") for index in range(count - 1)),
    )
    return Layer(
        id=LAYER_ID,
        name="问号房长廊（非第一列）",
        grid=Grid(rows=1, cols=count + 1),
        nodes=nodes,
        edges=edges,
    )


def _library_with(
    *,
    layer: Layer | None = None,
    layers: tuple[Layer, ...] = (),
    extra_rooms: tuple[Room, ...] = (),
    extra_events: tuple[Event, ...] = (),
    extra_event_pools: tuple[EventPool, ...] = (),
    question_pools: tuple[QuestionPool, ...] = (),
    tag_rules: tuple[TagRule, ...] = (),
) -> ScriptLibrary:
    """共用夹具 + 本票的大节 / 房间 / 事件 / 问号池 / 标签规则（``probe`` 剧本换成本票给的层）。

    ``layer`` 是大节的简写；多节的场景（跨大节）用 ``layers``。``tag_rules``（M8 票 34）
    进库的共享表——标签是库级实体，与剧本无关。
    """
    base = library()
    chosen = layers or (() if layer is None else (layer,))
    scripts = tuple(
        script.model_copy(update={"layers": chosen}) if script.id == "probe" else script
        for script in base.scripts
    )
    return base.model_copy(
        update={
            "scripts": scripts,
            "rooms": base.rooms + tuple(extra_rooms),
            "events": base.events + tuple(extra_events),
            "event_pools": base.event_pools + tuple(extra_event_pools),
            "question_pools": tuple(question_pools),
            "tag_rules": base.tag_rules + tuple(tag_rules),
        }
    )


def _enter_in(lib: ScriptLibrary, node_id: str, **overrides) -> RunState:
    """用**这份**快照进入某节点（``run_state`` 的字段照样可以覆盖）。"""
    return enter_node(
        run=run_state(**overrides),
        library=lib,
        node_id=node_id,
        value_table=value_table(),
    )


def _revealed_spec(run: RunState) -> BattleSpec | EventSpec | ShopSpec:
    """问号房揭晓后的**内层** spec：事件源直接揭晓时没有内层房间，spec 就是它自己。"""
    assert run.pending is not None, "这一间还没有揭晓"
    spec = run.pending.spec
    return spec.revealed.spec if isinstance(spec, UnknownSpec) else spec


def _revealed_kind(run: RunState) -> str:
    return _revealed_spec(run).kind


def _settle_whatever(run: RunState, lib: ScriptLibrary) -> RunState:
    """按揭晓出来的内层房间结算（战斗判胜 / 事件选第一项 / 商店不买）。"""
    spec = _revealed_spec(run)
    if isinstance(spec, BattleSpec):
        order = SettleOrder(won=True)
    elif isinstance(spec, EventSpec):
        order = SettleOrder(option=0)
    else:
        order = SettleOrder()
    result = settle_node(
        run=run, library=lib, value_table=value_table(), order=order
    )
    assert result.run is not None, "长廊还没走完：结算之后整轮必须还在"
    return result.run


def _walk_question_chain(
    lib: ScriptLibrary, count: int, *, run: RunState | None = None
) -> list[RunState]:
    """按列走完 ``count`` 间问号房：返回**每一间揭晓时**的 run（最后一间停在 pending）。"""
    state = run_state() if run is None else run
    revealed: list[RunState] = []
    for index in range(count):
        state = enter_node(
            run=state, library=lib, node_id=f"q{index}", value_table=value_table()
        )
        revealed.append(state)
        if index < count - 1:
            state = _settle_whatever(state, lib)
    return revealed


def test_the_question_source_weights_produce_the_expected_share_of_reveals() -> None:
    """固定种子下 70 / 20 / 10 的三源权重落在期望区间（150 间问号房）。

    事件池放 150 条**互不相同**的事件（事件源这一侧因此不会因为"抽完"而退化，分布才是
    **权重**本身的读数）。区间按 150 个样本的噪声定：σ ≈ 3.7%（p = 0.7），故 ±15% 是 4σ。
    """
    count = 150
    pool_events = tuple(
        _passing_event(f"ev.weight{index}") for index in range(count)
    )
    entries = (
        QuestionEntry(
            source=QuestionSource.EVENT_POOL, event_pool="ep.weight", weight=70
        ),
        QuestionEntry(
            source=QuestionSource.BATTLE_POOL,
            battle_rooms=("room.draw",),
            weight=20,
        ),
        QuestionEntry(source=QuestionSource.ROOM, room="room.shop", weight=10),
    )
    room = Room(
        id="room.q.weighted", name="问号（三源）", kind=RoomKind.UNKNOWN, pool=entries
    )
    lib = _library_with(
        layer=_question_chain(count, room_id=room.id),
        extra_rooms=(room,),
        extra_events=pool_events,
        extra_event_pools=(
            EventPool(
                id="ep.weight",
                name="大事件池",
                events=tuple(event.id for event in pool_events),
            ),
        ),
    )

    kinds = Counter(_revealed_kind(state) for state in _walk_question_chain(lib, count))

    assert kinds["event"] + kinds["battle"] + kinds["shop"] == count
    assert 0.55 <= kinds["event"] / count <= 0.85, kinds
    assert 0.05 <= kinds["battle"] / count <= 0.35, kinds
    assert 0.02 <= kinds["shop"] / count <= 0.25, kinds


def test_the_same_event_never_appears_twice_in_one_run() -> None:
    """连抽 20 间问号房：同一事件整轮只出现一次，且每次都记进 ``seen_events``。"""
    count = 20
    pool_events = tuple(_passing_event(f"ev.unique{index}") for index in range(6))
    entries = (
        QuestionEntry(
            source=QuestionSource.EVENT_POOL, event_pool="ep.unique", weight=7
        ),
        QuestionEntry(
            source=QuestionSource.BATTLE_POOL,
            battle_rooms=("room.draw",),
            weight=3,
        ),
    )
    room = Room(
        id="room.q.unique", name="问号（整轮去重）", kind=RoomKind.UNKNOWN, pool=entries
    )
    lib = _library_with(
        layer=_question_chain(count, room_id=room.id),
        extra_rooms=(room,),
        extra_events=pool_events,
        extra_event_pools=(
            EventPool(
                id="ep.unique",
                name="六条事件",
                events=tuple(event.id for event in pool_events),
            ),
        ),
    )

    revealed = _walk_question_chain(lib, count)
    event_ids = [
        spec.event_id
        for spec in (_revealed_spec(state) for state in revealed)
        if isinstance(spec, EventSpec)
    ]

    assert len(event_ids) >= 3, f"20 次里 70% 是事件，实得 {event_ids}"
    assert len(event_ids) == len(set(event_ids)), f"同一事件出了两次：{event_ids}"
    assert set(event_ids) <= {event.id for event in pool_events}
    assert revealed[-1].seen_events == tuple(event_ids), "抽到的事件按序记进 seen_events"


def test_a_seen_event_is_filtered_out_before_the_pool_runs_dry() -> None:
    """已见事件直接从候选里滤掉：池里还剩一条 ⇒ 抽到的只能是那条没见过的。"""
    entries = (
        QuestionEntry(source=QuestionSource.EVENT_POOL, event_pool="ep.one", weight=1),
        QuestionEntry(
            source=QuestionSource.BATTLE_POOL,
            battle_rooms=("room.draw",),
            weight=1,
        ),
    )
    room = Room(
        id="room.q.seen", name="问号（已见过滤）", kind=RoomKind.UNKNOWN, pool=entries
    )
    lib = _library_with(
        layer=_question_chain(4, room_id=room.id), extra_rooms=(room,)
    )

    revealed = _walk_question_chain(
        # 起始带 10 铜钱：``ep.one`` 里的 ev.ambush 第一项后果要花 1 铜钱（结算会拦"钱不够"）
        lib, 4, run=run_state(coins=10, seen_events=("ev.village",))
    )
    event_ids = [
        spec.event_id
        for spec in (_revealed_spec(state) for state in revealed)
        if isinstance(spec, EventSpec)
    ]

    assert "ev.village" not in event_ids, "已见的那条一次也不许再出"
    assert set(event_ids) <= {"ev.ambush"}
    assert revealed[-1].seen_events == ("ev.village",) + tuple(event_ids), (
        "预置的那条只记一次，新抽到的按序追加"
    )


def test_an_exhausted_event_pool_degrades_to_the_battle_source() -> None:
    """事件池抽完 ⇒ 退化到战斗源：每间都揭晓成战斗，且新事件一条也不记。

    摆在 col > 0：第一列（票 25 起）会把战斗源过滤掉，那里的"事件抽完"走的是铜钱分支。
    """
    entries = (
        QuestionEntry(source=QuestionSource.EVENT_POOL, event_pool="ep.one", weight=1),
        QuestionEntry(
            source=QuestionSource.BATTLE_POOL,
            battle_rooms=("room.draw",),
            weight=1,
        ),
    )
    room = Room(
        id="room.q.degrade", name="问号（退化到战斗）", kind=RoomKind.UNKNOWN, pool=entries
    )
    lib = _library_with(
        layer=_questions_after_entry(6, room_id=room.id), extra_rooms=(room,)
    )

    revealed = _walk_question_chain(
        lib,
        6,
        run=run_state(
            node_status=completed(LAYER_ID, "entry"),
            seen_events=("ev.village", "ev.ambush"),
        ),
    )

    assert [_revealed_kind(state) for state in revealed] == ["battle"] * 6
    assert all(
        isinstance(_revealed_spec(state), BattleSpec) for state in revealed
    ), "退化的那一支是**战斗源**（战斗房编译成 PveConfig），不是铜钱"
    assert revealed[-1].seen_events == ("ev.village", "ev.ambush"), "战斗不进 seen_events"


def test_both_question_sources_empty_gives_the_coins_and_completes_the_node() -> None:
    """事件源抽空、战斗源也没有 ⇒ ``EMPTY_POOL_COINS`` 且节点**直接完成**（无 pending）。

    节点完成 = ``node_status`` 标 ``completed``、铜钱到账、``pending`` 仍为 ``None``；
    因此下一列的问号房照常进得去（不会因为"进去又没 spec"卡住）。
    """
    entries = (
        QuestionEntry(source=QuestionSource.EVENT_POOL, event_pool="ep.village", weight=1),
    )
    room = Room(
        id="room.q.broke", name="问号（池空折钱）", kind=RoomKind.UNKNOWN, pool=entries
    )
    lib = _library_with(
        layer=_question_chain(2, room_id=room.id), extra_rooms=(room,)
    )

    first = _enter_in(lib, "q0", seen_events=("ev.village",))

    assert first.pending is None, "池空走铜钱分支：不产生 pending.spec"
    assert first.coins == EMPTY_POOL_COINS
    assert first.node_status[progress_key(LAYER_ID, "q0")] is NodeStatus.COMPLETED
    assert first.seen_events == ("ev.village",), "铜钱分支不记任何事件"

    second = enter_node(
        run=first, library=lib, node_id="q1", value_table=value_table()
    )

    assert second.pending is None, "同一轮里第二间池空的问号房同样直接完成"
    assert second.coins == 2 * EMPTY_POOL_COINS
    assert second.node_status[progress_key(LAYER_ID, "q1")] is NodeStatus.COMPLETED


def test_a_coin_branch_after_a_far_close_still_starts_the_board_from_that_question_node() -> None:
    """铜钱分支也钉位置（与 ``settle._finish`` 同一条纪律）：关掉更远列的节点之后，
    ``board.current_node`` 仍从**刚完成的问号房**出发，不是被关掉的那一格。

    复发形状：事件房 ``e0`` 的 ``close_node`` 把 col 3 的 ``far`` 标 ``closed``；接着进
    col 1 的问号房 ``q1``，它的池（``ep.village``）被 ``seen_events`` 抽空 ⇒ 铜钱分支。
    没有位置钉时"最靠后已结算节点"会选中从没人站过的 ``far``（``closed`` 也算已结算），
    棋盘从此停在一格死路上。
    """
    close_event = Event(
        id="ev.close",
        name="断路",
        options=(
            EventOption.model_validate(
                {"text": "断路", "effects": [{"kind": "close_node", "node": "far"}]}
            ),
        ),
    )
    close_room = Room(
        id="room.e.close", name="断路", kind=RoomKind.EVENT, event_pool="ep.close"
    )
    empty_room = Room(
        id="room.q.empty",
        name="问号（池空）",
        kind=RoomKind.UNKNOWN,
        pool=(
            QuestionEntry(
                source=QuestionSource.EVENT_POOL, event_pool="ep.village", weight=1
            ),
        ),
    )
    layer = Layer(
        id=LAYER_ID,
        name="关远路",
        grid=Grid(rows=1, cols=4),
        nodes=(
            Node(id="e0", row=0, col=0, room=close_room.id),
            Node(id="q1", row=0, col=1, room=empty_room.id),
            Node(id="mid", row=0, col=2, room="room.shop"),
            Node(id="far", row=0, col=3, room="room.shop"),
        ),
        edges=(edge("e0", "q1"), edge("q1", "mid"), edge("mid", "far")),
    )
    lib = _library_with(
        layer=layer,
        extra_rooms=(close_room, empty_room),
        extra_events=(close_event,),
        extra_event_pools=(EventPool(id="ep.close", name="断路事件", events=("ev.close",)),),
    )

    entered = _enter_in(lib, "e0", seen_events=("ev.village",))
    settled = settle_node(
        run=entered, library=lib, value_table=value_table(), order=SettleOrder(option=0)
    ).run
    assert settled is not None
    assert settled.node_status[progress_key(LAYER_ID, "far")] is NodeStatus.CLOSED
    assert settled.reach is not None
    assert settled.reach.source == progress_key(LAYER_ID, "e0"), "事件结算钉的是事件节点"

    completed_question = enter_node(
        run=settled, library=lib, node_id="q1", value_table=value_table()
    )

    assert completed_question.pending is None, "池空走铜钱分支：这一步没有 pending.spec"
    assert completed_question.reach is not None, "铜钱分支也要钉位置（不是留 None）"
    assert completed_question.reach.source == progress_key(LAYER_ID, "q1")
    assert completed_question.reach.nodes == (), "位置钉不取代边（按 q1 的出边算）"
    assert (
        current_node(
            layer,
            node_status=completed_question.node_status,
            reach=completed_question.reach,
        ).id
        == "q1"
    ), "棋盘必须从刚完成的问号房出发，而不是被关掉、从没人站过的 far"
    assert [
        node.id
        for node in available_next(
            layer,
            node_status=completed_question.node_status,
            reach=completed_question.reach,
        )
    ] == ["mid"], "从 q1 按出边走，far 的关闭与这一步无关"


def test_an_event_outside_its_column_range_is_never_revealed() -> None:
    """``Event.columns`` 按**当前节点列**过滤（Q40：大雾迷途不出现在倒数两列）。

    同一份池：col 3 抽得到 ``ev.late``（``max = 5``）；col 12 抽不到，于是退化到战斗源。
    """
    late = _passing_event("ev.late", columns=EventColumns(min=0, max=5))
    entries = (
        QuestionEntry(source=QuestionSource.EVENT_POOL, event_pool="ep.late", weight=1),
        QuestionEntry(
            source=QuestionSource.BATTLE_POOL,
            battle_rooms=("room.draw",),
            weight=1,
        ),
    )
    room = Room(
        id="room.q.columns", name="问号（列范围）", kind=RoomKind.UNKNOWN, pool=entries
    )
    lib = _library_with(
        layer=_question_chain(13, room_id=room.id),
        extra_rooms=(room,),
        extra_events=(late,),
        extra_event_pools=(
            EventPool(id="ep.late", name="列范围事件", events=("ev.late",)),
        ),
    )

    early = enter_node(
        run=run_state(
            node_status=completed(LAYER_ID, *[f"q{index}" for index in range(3)])
        ),
        library=lib,
        node_id="q3",
        value_table=value_table(),
    )
    assert isinstance(_revealed_spec(early), EventSpec)
    assert _revealed_spec(early).event_id == "ev.late"
    assert early.pending.node_id == progress_key(LAYER_ID, "q3")

    late_column = enter_node(
        run=run_state(
            node_status=completed(LAYER_ID, *[f"q{index}" for index in range(12)])
        ),
        library=lib,
        node_id="q12",
        value_table=value_table(),
    )
    assert isinstance(_revealed_spec(late_column), BattleSpec), (
        "col 12 > columns.max = 5：事件源过滤后为空，退化到战斗源"
    )


def _gated_question_library(
    *,
    events: tuple[Event, ...],
    pool_events: tuple[str, ...],
    nodes: int = 1,
) -> ScriptLibrary:
    """一间问号房 + 它的事件池：事件级前置条件（M8 票 29）的共用进料。"""
    entries = (
        QuestionEntry(source=QuestionSource.EVENT_POOL, event_pool="ep.gated", weight=1),
    )
    room = Room(
        id="room.q.gated", name="问号（前置条件）", kind=RoomKind.UNKNOWN, pool=entries
    )
    return _library_with(
        layer=_question_chain(nodes, room_id=room.id),
        extra_rooms=(room,),
        extra_events=events,
        extra_event_pools=(
            EventPool(id="ep.gated", name="前置条件事件", events=pool_events),
        ),
    )


def _drawn_event_ids(
    lib: ScriptLibrary, node_id: str, *, seeds: int = 24, **overrides
) -> set[str]:
    """同一间问号房换 ``seeds`` 个固定种子进入，收集抽到的事件 id。"""
    return {
        _revealed_spec(_enter_in(lib, node_id, seed=seed, **overrides)).event_id
        for seed in range(seeds)
    }


def test_an_event_whose_requirement_is_unmet_is_never_drawn() -> None:
    """事件级前置条件（M8 票 29）：`requires.skills_min = 3` 时，背包 2 条只可能抽到另一条。

    用户 2026-12-01：「神秘商人需要有 3 个技能」——今天 `Event.columns` 只能限列，表达不了
    run 级条件。这里的池只有两条：一条带条件、一条不带；固定种子多次进入问号房，读数就是
    「条件不满足的事件一次也没被抽到」。
    """
    gated = _passing_event("ev.skills3", requires=Requirement(skills_min=3))
    always = _passing_event("ev.always")
    lib = _gated_question_library(
        events=(gated, always), pool_events=("ev.skills3", "ev.always")
    )

    with_two = _drawn_event_ids(lib, "q0", backpack=backpack(SKILL_A, SKILL_B))
    with_three = _drawn_event_ids(
        lib, "q0", backpack=backpack(SKILL_A, SKILL_B, SKILL_C)
    )

    assert with_two == {"ev.always"}, (
        "背包 2 条 < skills_min = 3：带条件的那条一次也不许被抽到"
    )
    assert with_three == {"ev.skills3", "ev.always"}, (
        "背包 3 条：两条都可能（固定种子多次进入）"
    )


@pytest.mark.parametrize(
    ("field", "threshold", "below", "met"),
    [
        ("coins_min", 2, {"coins": 1}, {"coins": 2}),
        ("morale_min", 3, {"morale": 2}, {"morale": 3}),
        ("troop_min", 1, {"troop": None}, {"troop": Troop(count=1)}),
    ],
)
def test_event_requirements_read_the_whole_run_state(
    field: str, threshold: int, below: dict, met: dict
) -> None:
    """`Requirement` 的三个 run 级下限逐个生效（铜钱 / 士气 / 兵），不只技能数。

    与选项灰显共用 ``rewards.requirement_unmet_reason``：不满足时整条事件不候选，
    满足时回到正常加权抽取（这里两条等权，固定种子多次两条都应出现）。
    """
    gated = _passing_event("ev.gated", requires=Requirement(**{field: threshold}))
    always = _passing_event("ev.always")
    lib = _gated_question_library(
        events=(gated, always), pool_events=("ev.gated", "ev.always")
    )

    assert _drawn_event_ids(lib, "q0", **below) == {"ev.always"}, (
        f"{field} = {threshold} 未满足时，带条件的事件不该被抽到（run={below}）"
    )
    assert _drawn_event_ids(lib, "q0", **met) == {"ev.gated", "ev.always"}, (
        f"{field} = {threshold} 满足后两条都可能（run={met}）"
    )


def test_event_requires_intersects_with_seen_events_and_columns() -> None:
    """前置条件与 ``seen_events`` / ``Event.columns`` 是**交集**，不是互相替代。

    ``ev.near`` 同时带 ``requires.skills_min = 3`` 与 ``columns.max = 1``：

    - col 0、背包 3 条 ⇒ 两条都可能（三个判据都成立）；
    - col 1、背包 3 条、``ev.near`` 已见 ⇒ 只剩另一条（去重先挡掉）；
    - col 2、背包 3 条 ⇒ 只剩另一条（列范围先挡掉）。
    """
    near = _passing_event(
        "ev.near",
        requires=Requirement(skills_min=3),
        columns=EventColumns(min=0, max=1),
    )
    always = _passing_event("ev.always")
    lib = _gated_question_library(
        events=(near, always), pool_events=("ev.near", "ev.always"), nodes=3
    )
    three = backpack(SKILL_A, SKILL_B, SKILL_C)

    assert _drawn_event_ids(lib, "q0", backpack=three) == {"ev.near", "ev.always"}, (
        "col 0：列范围与前置条件都成立 ⇒ 两条都可能"
    )
    assert _drawn_event_ids(
        lib,
        "q1",
        backpack=three,
        node_status=completed(LAYER_ID, "q0"),
        seen_events=("ev.near",),
    ) == {"ev.always"}, "col 1 + 已见过 ev.near：去重把它挡掉"
    assert _drawn_event_ids(
        lib,
        "q2",
        backpack=three,
        node_status=completed(LAYER_ID, "q0", "q1"),
    ) == {"ev.always"}, "col 2 > columns.max = 1：列范围把它挡掉"


def test_a_first_column_question_room_only_yields_events() -> None:
    """第一列的问号房由**引擎**只抽事件（Q6；用户 2026-12-01 裁定推翻"作者自觉 + 警告"）。

    池照旧写三源 70 / 20 / 10：战斗源与商店房间源在 ``col == 0`` 时，**抽源之前**就被过滤掉、
    权重按剩下的重归一。换 20 个种子逐个进，结果只可能是事件；作者不必再把池覆盖成纯事件。
    """
    entries = (
        QuestionEntry(
            source=QuestionSource.EVENT_POOL, event_pool="ep.one", weight=70
        ),
        QuestionEntry(
            source=QuestionSource.BATTLE_POOL,
            battle_rooms=("room.draw",),
            weight=20,
        ),
        QuestionEntry(source=QuestionSource.ROOM, room="room.shop", weight=10),
    )
    room = Room(
        id="room.q.first", name="问号（第一列）", kind=RoomKind.UNKNOWN, pool=entries
    )
    lib = _library_with(
        layer=_question_chain(1, room_id=room.id), extra_rooms=(room,)
    )

    revealed = [_enter_in(lib, "q0", seed=seed) for seed in range(20)]

    assert all(isinstance(_revealed_spec(state), EventSpec) for state in revealed)
    assert {_revealed_spec(state).event_id for state in revealed} <= {
        "ev.village",
        "ev.ambush",
    }


def test_the_first_column_filter_draws_exactly_like_an_event_only_pool() -> None:
    """过滤发生在抽源**之前**、且不另吃子流：三源池与"作者写成的纯事件池"同 seed 同结果。

    这条同时钉住两件事：权重在过滤后的条目上重新归一（事件条目的 70 就是轮盘总量），
    以及同一条 ``script.unknown:<节点>`` 子流没有被过滤多消耗一次位置。
    """
    three_sources = (
        QuestionEntry(
            source=QuestionSource.EVENT_POOL, event_pool="ep.one", weight=70
        ),
        QuestionEntry(
            source=QuestionSource.BATTLE_POOL,
            battle_rooms=("room.draw",),
            weight=20,
        ),
        QuestionEntry(source=QuestionSource.ROOM, room="room.shop", weight=10),
    )
    event_only = (
        QuestionEntry(
            source=QuestionSource.EVENT_POOL, event_pool="ep.one", weight=70
        ),
    )
    weighted_room = Room(
        id="room.q.weighted.first",
        name="问号（第一列三源）",
        kind=RoomKind.UNKNOWN,
        pool=three_sources,
    )
    event_room = Room(
        id="room.q.event.first",
        name="问号（第一列纯事件）",
        kind=RoomKind.UNKNOWN,
        pool=event_only,
    )
    weighted = _library_with(
        layer=_question_chain(1, room_id=weighted_room.id),
        extra_rooms=(weighted_room,),
    )
    plain = _library_with(
        layer=_question_chain(1, room_id=event_room.id),
        extra_rooms=(event_room,),
    )

    for seed in range(10):
        filtered = _enter_in(weighted, "q0", seed=seed)
        baseline = _enter_in(plain, "q0", seed=seed)
        assert filtered.pending == baseline.pending, (
            f"seed={seed}：过滤后的三源池必须与纯事件池抽到同一条事件"
        )
        assert filtered.seen_events == baseline.seen_events


def test_a_first_column_battle_only_pool_falls_back_to_the_layer_default_events() -> None:
    """房间池在第一列被滤空 ⇒ 退回大节默认池**再滤一次**（spec §2 / 票 25）。

    房间池只有战斗源；默认池是三源，过滤后只剩事件源 ⇒ 照常揭晓事件，不掉进铜钱分支。
    """
    battle_only = (
        QuestionEntry(
            source=QuestionSource.BATTLE_POOL,
            battle_rooms=("room.draw",),
            weight=1,
        ),
    )
    room = Room(
        id="room.q.fallback",
        name="问号（第一列只写战斗）",
        kind=RoomKind.UNKNOWN,
        pool=battle_only,
    )
    default = QuestionPool(
        id="qp.first",
        name="第一列默认池",
        entries=(
            QuestionEntry(
                source=QuestionSource.EVENT_POOL, event_pool="ep.one", weight=70
            ),
            QuestionEntry(
                source=QuestionSource.BATTLE_POOL,
                battle_rooms=("room.draw",),
                weight=30,
            ),
        ),
    )
    layer = _question_chain(1, room_id=room.id).model_copy(
        update={"question_pool": default.id}
    )
    lib = _library_with(
        layer=layer,
        extra_rooms=(room,),
        question_pools=(default,),
    )

    revealed = [_enter_in(lib, "q0", seed=seed) for seed in range(20)]

    assert all(isinstance(_revealed_spec(state), EventSpec) for state in revealed)
    assert {_revealed_spec(state).event_id for state in revealed} <= {
        "ev.village",
        "ev.ambush",
    }


def test_a_first_column_pool_with_no_event_source_anywhere_falls_back_to_coins() -> None:
    """房间池与大节默认池都**没有事件源** ⇒ 第一列过滤成空 ⇒ 铜钱分支（``None``，不抛错）。

    "第一列只抽事件"是引擎过滤，不是加载器判红：作者写一个纯战斗池不该让进入节点失败。
    """
    non_event = (
        QuestionEntry(
            source=QuestionSource.BATTLE_POOL,
            battle_rooms=("room.draw",),
            weight=1,
        ),
        QuestionEntry(source=QuestionSource.ROOM, room="room.shop", weight=1),
    )
    room = Room(
        id="room.q.no_events",
        name="问号（第一列没有事件源）",
        kind=RoomKind.UNKNOWN,
        pool=non_event,
    )
    default = QuestionPool(
        id="qp.no_events",
        name="没有事件源的默认池",
        entries=non_event,
    )
    layer = _question_chain(1, room_id=room.id).model_copy(
        update={"question_pool": default.id}
    )
    lib = _library_with(
        layer=layer,
        extra_rooms=(room,),
        question_pools=(default,),
    )

    state = _enter_in(lib, "q0")

    assert state.pending is None, "两轮过滤都空：不进 pending，走铜钱分支"
    assert state.coins == EMPTY_POOL_COINS
    assert state.node_status[progress_key(LAYER_ID, "q0")] is NodeStatus.COMPLETED


def test_a_question_room_after_the_first_column_still_draws_all_three_sources() -> None:
    """非第一列（``col > 0``）回归：同一份三源池照旧三种结果都会出现。"""
    count = 40
    pool_events = tuple(_passing_event(f"ev.later{index}") for index in range(count))
    entries = (
        QuestionEntry(
            source=QuestionSource.EVENT_POOL, event_pool="ep.later", weight=70
        ),
        QuestionEntry(
            source=QuestionSource.BATTLE_POOL,
            battle_rooms=("room.draw",),
            weight=20,
        ),
        QuestionEntry(source=QuestionSource.ROOM, room="room.shop", weight=10),
    )
    room = Room(
        id="room.q.later", name="问号（非第一列）", kind=RoomKind.UNKNOWN, pool=entries
    )
    lib = _library_with(
        layer=_questions_after_entry(count, room_id=room.id),
        extra_rooms=(room,),
        extra_events=pool_events,
        extra_event_pools=(
            EventPool(
                id="ep.later",
                name="非第一列事件池",
                events=tuple(event.id for event in pool_events),
            ),
        ),
    )

    revealed = _walk_question_chain(
        lib,
        count,
        run=run_state(node_status=completed(LAYER_ID, "entry")),
    )
    kinds = {_revealed_kind(state) for state in revealed}

    assert kinds == {"event", "battle", "shop"}, (
        f"第一列之外三源都照旧抽得到（回归）：{kinds}"
    )


def test_a_v1_room_entry_keeps_the_m7_semantics_and_records_the_event() -> None:
    """v1 的 ``{room, weight}`` 条目照旧：均匀抽内层房间，不套 columns / 已见过滤。

    v1 库（含内置剧本）的问号池就是这一形状。它揭晓出来的事件照样进 ``seen_events``：去重
    记的是"问号房揭晓过哪条事件"，与揭晓走的是房间源还是事件源无关；事件房自己抽的事件
    不在其列（那是事件房的随机，不是问号池的）。
    """
    run = _enter("unknown_village")

    assert isinstance(run.pending.spec, UnknownSpec)
    assert run.pending.spec.revealed.room == "room.event.village"
    assert isinstance(run.pending.spec.revealed.spec, EventSpec)
    assert run.seen_events == ("ev.village",)


def test_entering_an_event_room_does_not_touch_seen_events() -> None:
    """**事件房**抽的事件不记：进入节点只落 ``pending``（票 04 的纪律）。

    "整轮不重复"是问号池事件源的规则，不是"所有事件房共用一个去重表"——事件房是作者编排的
    确定位，它重复出同一条事件是内容写得不对，不该被问号池的账悄悄改掉。
    """
    run = _enter("event", node_status=completed(LAYER_ID, "entry"))

    assert isinstance(run.pending.spec, EventSpec)
    assert run.seen_events == (), "事件房不进去重表"


# ---------------------------------------------------------------------------
# 八、两条由本票接手的既有缺口（``compile.py`` 在同一张 Touches 里）
# ---------------------------------------------------------------------------


def test_entering_an_elite_room_materialises_a_battle_spec() -> None:
    """``RoomKind.ELITE`` 走**战斗**那一支：不是商店（票 03 的承接修补）。

    精英战在数据层已经是独立的房间种类（票 01），但 ``materialise_spec`` 当初只认
    ``story`` / ``battle``，新种类会掉进 `_shop_spec` 编出一份库存。这里钉住：进入精英房
    物化的是 ``BattleSpec``（同一份 ``battle`` 载荷 → 同一场 PvE）。
    """
    base = library()
    story = next(room for room in base.rooms if room.id == "room.story")
    elite = Room(
        id="room.elite",
        name="精英战",
        kind=RoomKind.ELITE,
        battle=story.battle,
        is_boss=False,
    )
    probe = probe_layer()
    layer = probe.model_copy(
        update={
            "nodes": tuple(
                node.model_copy(update={"room": "room.elite"})
                if node.id == "entry"
                else node
                for node in probe.nodes
            )
        }
    )
    lib = _library_with(layer=layer, extra_rooms=(elite,))

    run = _enter_in(lib, "entry")

    assert isinstance(run.pending.spec, BattleSpec), "精英房是战斗，不是商店"
    assert run.pending.spec.pve == _compile().pve, "同一份 battle 载荷 ⇒ 同一场 PvE"


def test_the_layer_default_question_pool_is_the_fallback_of_the_room_override() -> None:
    """池来源三层：``Room.pool``（覆盖）→ ``Layer.question_pool``（默认）→ 判红。

    这一条钉前两层：房间**没有**自己的池时用大节默认池；房间写了就**覆盖**默认池。
    """
    default_entries = (
        QuestionEntry(source=QuestionSource.EVENT_POOL, event_pool="ep.village", weight=1),
    )
    override_entries = (
        QuestionEntry(source=QuestionSource.EVENT_POOL, event_pool="ep.ambush", weight=1),
    )
    default_room = Room(
        id="room.q.default", name="问号（用大节默认池）", kind=RoomKind.UNKNOWN
    )
    override_room = Room(
        id="room.q.override",
        name="问号（房间覆盖池）",
        kind=RoomKind.UNKNOWN,
        pool=override_entries,
    )
    shared = {
        "extra_rooms": (default_room, override_room),
        "extra_event_pools": (
            EventPool(id="ep.ambush", name="只剩伏兵", events=("ev.ambush",)),
        ),
        "question_pools": (
            QuestionPool(id="qp.default", name="大节默认池", entries=default_entries),
        ),
    }

    def _lib_for(room_id: str) -> ScriptLibrary:
        layer = _question_chain(1, room_id=room_id).model_copy(
            update={"question_pool": "qp.default"}
        )
        return _library_with(layer=layer, **shared)

    fallback = _enter_in(_lib_for(default_room.id), "q0")
    overridden = _enter_in(_lib_for(override_room.id), "q0")

    assert isinstance(_revealed_spec(fallback), EventSpec)
    assert _revealed_spec(fallback).event_id == "ev.village", "默认池生效"
    assert isinstance(_revealed_spec(overridden), EventSpec)
    assert _revealed_spec(overridden).event_id == "ev.ambush", "房间覆盖池赢过默认池"


def test_a_question_room_without_any_question_pool_raises_the_missing_pool_red() -> None:
    """两层都没有 ⇒ 判红 ``script.enter.missing_question_pool``（不是默默给个空池）。"""
    room = Room(id="room.q.nopool", name="问号（没有池）", kind=RoomKind.UNKNOWN)
    lib = _library_with(
        layer=_question_chain(1, room_id=room.id), extra_rooms=(room,)
    )

    with pytest.raises(ScriptError) as caught:
        _enter_in(lib, "q0")

    assert caught.value.rule_id == "script.enter.missing_question_pool"
    assert caught.value.loc == "room.q.nopool"


def test_a_layer_default_that_points_nowhere_raises_the_missing_pool_red() -> None:
    """大节默认池的 id 在快照里找不到 ⇒ 同一条红（池子指丢了也是"没有池"）。"""
    room = Room(id="room.q.dangling", name="问号（池指丢）", kind=RoomKind.UNKNOWN)
    lib = _library_with(
        layer=_question_chain(1, room_id=room.id).model_copy(
            update={"question_pool": "qp.gone"}
        ),
        extra_rooms=(room,),
    )

    with pytest.raises(ScriptError) as caught:
        _enter_in(lib, "q0")

    assert caught.value.rule_id == "script.enter.missing_question_pool"
    assert caught.value.loc == f"{LAYER_ID}/question_pool"


def test_seen_events_survive_the_layer_advance() -> None:
    """跨大节（票面第 5 条）：``seen_events`` 不重置，池却按**当前大节**取。

    两节各一间问号房，池里都只有 ``ev.village``：第一节揭晓它（整轮记下），结算后推进到
    第二节；第二节的同一间问号房因为"已见"抽不出事件、也没有战斗源 ⇒ 铜钱分支，而
    ``seen_events`` 原样带过去（不因换节清空）。
    """
    events_pool = (
        QuestionEntry(source=QuestionSource.EVENT_POOL, event_pool="ep.village", weight=1),
    )
    first_room = Room(
        id="room.q.l1", name="问号（第一节）", kind=RoomKind.UNKNOWN, pool=events_pool
    )
    second_room = Room(
        id="room.q.l2", name="问号（第二节）", kind=RoomKind.UNKNOWN, pool=events_pool
    )
    first_layer = Layer(
        id=LAYER_ID,
        name="大节一",
        grid=Grid(rows=1, cols=1),
        nodes=(Node(id="q0", row=0, col=0, room=first_room.id),),
    )
    second_layer = Layer(
        id="l2",
        name="大节二",
        grid=Grid(rows=1, cols=1),
        nodes=(Node(id="r0", row=0, col=0, room=second_room.id),),
    )
    lib = _library_with(
        layers=(first_layer, second_layer), extra_rooms=(first_room, second_room)
    )

    entered = _enter_in(lib, "q0")

    assert isinstance(_revealed_spec(entered), EventSpec)
    assert _revealed_spec(entered).event_id == "ev.village"
    settled = _settle_whatever(entered, lib)  # 出口结算 ⇒ 本大节打通、推进到第 2 节

    assert settled.layer_index == 1
    assert settled.seen_events == ("ev.village",), "换节不重置已见事件"

    second = enter_node(
        run=settled, library=lib, node_id="r0", value_table=value_table()
    )

    assert second.pending is None, "第二节的事件源被 seen_events 抽空 ⇒ 铜钱分支"
    assert second.coins == settled.coins + EMPTY_POOL_COINS
    assert second.seen_events == ("ev.village",)


def test_a_coin_branch_on_an_exit_also_advances_the_layer() -> None:
    """铜钱分支也是"完成节点"：出口那一格的完成要推进大节（与 ``settle._finish`` 同一步）。

    一节一格、那一格是问号房且池已抽空 ⇒ 进节点就走铜钱分支；节点标 ``completed`` 就等于
    "本大节打通"，``layer_index`` 必须推进到下一节，否则棋盘会卡在已完成的出口上。
    """
    room = Room(
        id="room.q.exitbroke",
        name="问号（出口池空）",
        kind=RoomKind.UNKNOWN,
        pool=(
            QuestionEntry(
                source=QuestionSource.EVENT_POOL, event_pool="ep.village", weight=1
            ),
        ),
    )
    first_layer = Layer(
        id=LAYER_ID,
        name="大节一",
        grid=Grid(rows=1, cols=1),
        nodes=(Node(id="q0", row=0, col=0, room=room.id),),
    )
    second_layer = Layer(
        id="l2",
        name="大节二",
        grid=Grid(rows=1, cols=1),
        nodes=(Node(id="r0", row=0, col=0, room="room.shop"),),
    )
    lib = _library_with(
        layers=(first_layer, second_layer), extra_rooms=(room,)
    )

    run = _enter_in(lib, "q0", seen_events=("ev.village",))

    assert run.pending is None
    assert run.node_status[progress_key(LAYER_ID, "q0")] is NodeStatus.COMPLETED
    assert run.layer_index == 1, "出口那一格完成 ⇒ 推进到第 2 节"
    assert run.coins == EMPTY_POOL_COINS


# ---------------------------------------------------------------------------
# 八、兵：一个 ally 座位 + 跨战斗的养成（M8 票 05；spec §7 / Q23、Q33、Q27、Q37）
#
# 兵 = **一个随从座位**："数量 = 还能补几次"，升级共享（不按 count 各养一份）；阵亡 −1，
# 到 0 即 ``troop = None``。有兵时 ``compile_battle`` 追加一个 ally 合成座位（名「兵」，
# 每场满血，起手 / 护甲走 ``PveSeat`` 的两个新字段，技能走 ``grants``）。
# 主角阵亡时兵照常 −1（Q27：不为终局让路）。
# ---------------------------------------------------------------------------

TROOP_SEAT_NAME = "兵"
"""``compile_battle`` 追加的合成座位名（spec §7：名「兵」）。"""


def _troop(**overrides) -> Troop:
    """一个兵（缺省 = 新局的兵：1/1、2 张起手、无护甲、无技能）。"""
    return Troop(**overrides)


def test_a_troop_adds_exactly_one_allied_seat_with_its_own_numbers() -> None:
    """有兵 ⇒ 座位数 +1：追加的 ally 合成座位带体力 / 起手 / 护甲 / 技能（其余座位不动）。"""
    without = _compile()
    with_troop = _compile(
        troop=_troop(hp_max=3, start_hand=3, armor=1, skills=(SKILL_B,))
    )

    plain_seats = without.pve.seats
    seats = with_troop.pve.seats
    assert len(seats) == len(plain_seats) + 1
    assert len(with_troop.pve.identities) == len(seats), "阵营表与座位表恒等长"

    troop_seat = seats[-1]
    assert with_troop.pve.identities[-1] is Identity.ALLY, "追加的是**友方**座位"
    assert (troop_seat.hero, troop_seat.name) == (None, TROOP_SEAT_NAME), (
        "合成武将：hero 为空，名字就是「兵」"
    )
    assert (troop_seat.hp, troop_seat.hp_max) == (3, 3), "每场满血（体力不跨战斗）"
    assert (troop_seat.starting_hand_size, troop_seat.armor) == (3, 1), (
        "起手 / 护甲逐座位进 header（spec §8 的两个新字段）"
    )
    assert _skills_by_seat(with_troop)[len(seats) - 1] == (SKILL_B,), (
        "兵的技能走 grants 的同一条通道"
    )

    assert seats[:-1] == plain_seats, "追加不挤占 / 不平移任何既有座位"
    assert with_troop.pve.identities[:-1] == without.pve.identities
    assert with_troop.pve.principal == without.pve.principal
    assert with_troop.pve.protected_ally == without.pve.protected_ally
    assert with_troop.pve.boss == without.pve.boss


def test_an_upgraded_hp_max_raises_the_troop_seats_starting_hp_too() -> None:
    """``upgrade_troop{d_hp_max: +2}`` 之后编译一场战斗：兵座 ``hp == hp_max == 升级后的上限``。

    用户 2026-12-01 的第 1 条：「体力上限增量增减，也影响初始体力值」。兵**没有独立的当前
    体力**——座位在 :func:`compile_battle` 里是 ``hp = hp_max = run.troop.hp_max``（每场
    满血），所以上限的增量自动就是初始体力的增量。这条是端到端断言（run 上累积 → 编译成
    座位），不是 ``hp`` / ``hp_max`` 两个字段各写一遍的同义反复。
    """
    upgraded = run_state(troop=_troop(count=1, hp_max=2)).apply_troop_upgrade(
        UpgradeTroopEffect(kind="upgrade_troop", d_hp_max=2)
    )
    assert upgraded.troop is not None and upgraded.troop.hp_max == 4, (
        f"升级把上限 2 → 4：{upgraded.troop}"
    )

    lib = library()
    layer = probe_layer()
    room = next(room for room in lib.rooms if room.id == "room.story")
    node = next(node for node in layer.nodes if node.id == "entry")
    compiled = compile_battle(room=room, node=node, layer=layer, library=lib, run=upgraded)

    troop_seat = compiled.pve.seats[-1]
    assert (troop_seat.hp, troop_seat.hp_max) == (4, 4), (
        "升级抬的是上限，而兵每场满血 ⇒ 初始体力同步抬同样的量（实得 "
        f"{troop_seat.hp}/{troop_seat.hp_max}）"
    )


def test_no_troop_adds_no_seat() -> None:
    """没有兵 ⇒ 一个座位都不多（``RunState.troop`` 的缺省 ``None`` 不凭空造兵）。"""
    compiled = _compile()
    seats = compiled.pve.seats

    assert len(seats) == 1 + 1 + 2, "主角 + 1 名 AI 队友 + 2 个敌人（room.story 的编排）"
    assert [seat.name for seat in seats].count(TROOP_SEAT_NAME) == 0


def test_a_fallen_troop_seat_costs_one_count() -> None:
    """兵座阵亡 ⇒ ``count −1``；活下来 ⇒ 原样（Q27：主角阵亡也照常 −1，不为终局让路）。"""
    run = run_state(troop=_troop(count=3, hp_max=2))

    fallen = run.after_battle(troop_seat_alive=False)
    assert fallen.troop is not None
    assert fallen.troop.count == 2, "一个兵座 = 一条命"

    survived = run.after_battle(troop_seat_alive=True)
    assert survived.troop is not None
    assert survived.troop.count == 3


def test_a_troop_at_zero_count_disappears() -> None:
    """``count`` 到 0 ⇒ ``troop is None``（不保留一条 count=0 的死兵）。"""
    last = run_state(troop=_troop(count=1))

    fallen = last.after_battle(troop_seat_alive=False)

    assert fallen.troop is None
    assert (
        fallen.after_battle(troop_seat_alive=False).troop is None
    ), "已经没有兵时再结算一次也不出错（幂等）"


def test_upgrade_troop_accumulates_on_the_run() -> None:
    """``upgrade_troop`` **累积**（不是覆盖）：两次升级的效果相加，技能按序追加。"""
    run = run_state(
        troop=_troop(count=2, hp_max=2, start_hand=2, armor=1, skills=(SKILL_A,))
    )

    upgraded = run.apply_troop_upgrade(
        UpgradeTroopEffect(
            kind="upgrade_troop",
            d_hp_max=2,
            skills=(SKILL_B,),
            d_armor=1,
            d_start_hand=1,
        )
    )
    assert upgraded.troop == _troop(
        count=2,
        hp_max=4,
        start_hand=3,
        armor=2,
        skills=(SKILL_A, SKILL_B),
    ), "数量不动（升级共享一份养成）"

    again = upgraded.apply_troop_upgrade(
        UpgradeTroopEffect(kind="upgrade_troop", d_hp_max=1)
    )
    assert again.troop.hp_max == 5, "第二次升级接着第一次的结果累积"
    assert again.troop.skills == (SKILL_A, SKILL_B), "没写的增量不动"


def test_upgrade_troop_stops_exactly_at_the_engine_bounds() -> None:
    """边界值本身合法（技能 6 / 体力上限 10 / ``ARMOR_CAP`` / 起手 4）——"压到边界"是夹到边界内。"""
    run = run_state(
        troop=_troop(
            hp_max=9,
            start_hand=3,
            armor=ARMOR_CAP - 1,
            skills=(SKILL_A, SKILL_B, SKILL_C, SKILL_D, SKILL_E),
        )
    )

    upgraded = run.apply_troop_upgrade(
        UpgradeTroopEffect(
            kind="upgrade_troop",
            d_hp_max=1,
            d_armor=1,
            d_start_hand=1,
            skills=(SKILL_G,),
        )
    )

    assert upgraded.troop is not None
    assert (upgraded.troop.hp_max, upgraded.troop.armor, upgraded.troop.start_hand) == (
        10,
        ARMOR_CAP,
        4,
    )
    assert len(upgraded.troop.skills) == 6


@pytest.mark.parametrize(
    "start, effect, loc",
    [
        ({"hp_max": 9}, {"d_hp_max": 2}, "troop.hp_max"),
        ({"armor": ARMOR_CAP}, {"d_armor": 1}, "troop.armor"),
        ({"start_hand": 4}, {"d_start_hand": 1}, "troop.start_hand"),
        (
            {"skills": (SKILL_A, SKILL_B, SKILL_C, SKILL_D, SKILL_E, SKILL_G)},
            {"skills": (SKILL_H,)},
            "troop.skills",
        ),
    ],
    ids=["hp_max", "armor", "start_hand", "skills"],
)
def test_upgrade_troop_past_an_engine_bound_is_an_error(start, effect, loc) -> None:
    """越界**判红**，不静默截断：四个引擎边界各一条（读 ``rule_id`` + ``loc`` 认是哪一格）。"""
    run = run_state(troop=_troop(**start))

    with pytest.raises(ScriptError) as caught:
        run.apply_troop_upgrade(UpgradeTroopEffect(kind="upgrade_troop", **effect))

    assert caught.value.rule_id == "script.troop.upgrade_out_of_range"
    assert caught.value.loc == loc


def test_upgrade_troop_without_a_troop_is_an_error() -> None:
    """没有兵时升级 = 内容错误（选项该用 ``troop_min`` 灰显）：fail-closed，不静默丢弃。"""
    run = run_state(troop=None)

    with pytest.raises(ScriptError) as caught:
        run.apply_troop_upgrade(UpgradeTroopEffect(kind="upgrade_troop", d_hp_max=1))

    assert caught.value.rule_id == "script.troop.no_troop"


def test_upgrade_troop_may_not_repeat_a_skill_already_on_the_troop() -> None:
    """重复追加同一技能 ⇒ 当场判红（否则下一场编译才被 ``PveConfig`` 拒，错离现场太远）。"""
    run = run_state(troop=_troop(skills=(SKILL_A,)))

    with pytest.raises(ScriptError) as caught:
        run.apply_troop_upgrade(
            UpgradeTroopEffect(kind="upgrade_troop", skills=(SKILL_A,))
        )

    assert caught.value.rule_id == "script.troop.duplicate_skill"


# ---------------------------------------------------------------------------
# 九、剧本级全局技能：叠加 / 两种形态 / when 条件（M8 票 07；ADR-035 / spec §9）
#
# `Script.global_skills` 是**叠加**挂点：房间级 `battle.global_skills`（或它排他替换掉的
# 大节曲线）是基底，剧本级引用接在后面，加成相加；`grant` 形态给该阵营**每个座位**各一条
# 技能（占用该座位的技能预算）；`when` 在编译期求值，不满足 ⇒ **整条不出现**（不是按 0
# 应用）。进料仍走共用夹具，只把"剧本级挂点"这一格换掉。
# ---------------------------------------------------------------------------


def _library_with_script_skills(*skills: GlobalSkill) -> ScriptLibrary:
    """共用夹具 + 剧本级挂点：``probe`` 剧本按序引用每一条新技能（M8 票 07）。

    新技能同时进库的 ``global_skills`` 表（引用必须能解析）；其余剧本 / 房间一个不动。
    """
    base = library()
    references = tuple(GlobalSkillRef(skill=skill.id) for skill in skills)
    scripts = tuple(
        script.model_copy(update={"global_skills": references})
        if script.id == "probe"
        else script
        for script in base.scripts
    )
    return base.model_copy(
        update={
            "scripts": scripts,
            "global_skills": base.global_skills + tuple(skills),
        }
    )


def test_a_script_level_scale_stacks_on_top_of_the_layer_curve() -> None:
    """剧本级 ``scale`` 叠加在大节曲线之上：曲线 col 2 的 (1,0,2) + 剧本级 (1,0,0) = (2,0,2)。

    大节曲线照旧只缩放敌方；房间（``room.draw``）没写 ``global_skills`` ⇒ 曲线是**基底**，
    剧本级引用接在它上面，不是取代它。
    """
    lib = _library_with_script_skills(
        GlobalSkill(
            id="gs.script_hp",
            name="剧本级：敌人更硬",
            side=GlobalSkillSide.ENEMY,
            scale=Scale(hp=(1, 1), draw=(0, 0), slash=(0, 0)),
        )
    )

    pve = _compile("room.draw", node_id="late", lib=lib).pve

    bonuses = _bonuses(pve)
    for seat_index, identity in enumerate(pve.identities):
        if identity is Identity.ENEMY:
            assert bonuses[seat_index] == (2, 0, 2), "曲线 (1,0,2) + 剧本级 (1,0,0)"
        else:
            assert bonuses[seat_index] == (0, 0, 0), "剧本级只缩放它点名的那一侧"


def test_a_script_level_scale_stacks_on_the_room_level_and_the_curve_stays_replaced() -> None:
    """房间级 ``gs.ally`` (2/1/0) **叠加**剧本级 (+1 hp)；大节曲线仍被房间级**排他**替换。

    节点落在 col 2（曲线 (1,0,2)）：房间级写了 ``global_skills`` ⇒ 曲线整段不生效（敌方
    一分不加），这与 M7 的"继承与覆盖"语义一字不差；剧本级只往房间级的结果上加。
    """
    lib = _library_with_script_skills(
        GlobalSkill(
            id="gs.script_ally_hp",
            name="剧本级：友军更硬",
            side=GlobalSkillSide.ALLY,
            scale=Scale(hp=(1, 1), draw=(0, 0), slash=(0, 0)),
        )
    )

    pve = _compile("room.ally_buff", node_id="late", lib=lib).pve

    bonuses = _bonuses(pve)
    for seat_index, identity in enumerate(pve.identities):
        if identity is Identity.ALLY:
            assert bonuses[seat_index] == (3, 1, 0), "房间级 (2,1,0) + 剧本级 (1,0,0)"
        else:
            assert bonuses[seat_index] == (0, 0, 0), "大节曲线仍被房间级排他替换"


def test_a_room_level_grant_also_grants_every_seat_of_its_side() -> None:
    """房间级 ``battle.global_skills`` 也能引用 ``grant`` 形态（同一个解析器）：每座各一条。

    两种挂点只是**引用来源**不同；房间级的"排他"只针对缩放基底（取代大节曲线），授予照常。
    """
    base = library()
    grant_skill = GlobalSkill(
        id="gs.room_grant",
        name="房间级授予",
        side=GlobalSkillSide.ALLY,
        grant=GlobalSkillGrant(skill=SKILL_G),
    )
    story = next(room for room in base.rooms if room.id == "room.story")
    assert story.battle is not None
    patched = story.model_copy(
        update={
            "battle": story.battle.model_copy(
                update={"global_skills": (GlobalSkillRef(skill=grant_skill.id),)}
            )
        }
    )
    lib = base.model_copy(
        update={
            "rooms": tuple(
                patched if room.id == "room.story" else room for room in base.rooms
            ),
            "global_skills": base.global_skills + (grant_skill,),
        }
    )

    compiled = _compile(lib=lib)

    by_seat = _skills_by_seat(compiled)
    for seat_index, identity in enumerate(compiled.pve.identities):
        if identity is Identity.ALLY:
            assert SKILL_G in by_seat[seat_index]
        else:
            assert SKILL_G not in by_seat[seat_index]


def test_the_stacking_order_is_the_room_level_then_the_script_level() -> None:
    """叠加次序 = 房间级在前、剧本级在后，各档在**同一条** ``script.battle:<节点>`` 流上顺序抽。

    期望值不重算规则，只重放**冻结随机源**：第一抽是战斗种子；之后**逐条引用**（房间级 →
    剧本级）、每条引用里**逐座位升序**、每座 hp → draw → slash（:func:`_scaled` 的三档次序）。
    换了次序，各座位拿到的数就会不同 ⇒ 这条当场变红。
    """
    lib = _library_with_script_skills(
        GlobalSkill(
            id="gs.script_mix",
            name="剧本级：混合区间",
            side=GlobalSkillSide.ENEMY,
            scale=Scale(hp=(1, 2), draw=(0, 1)),
        )
    )

    compiled = _compile(lib=lib)

    stream = RandomSource(SEED).substream(f"script.battle:{NODE_KEY}")
    stream.randbelow(SEED_LIMIT)  # 战斗种子（第一抽）
    added: dict[int, list[int]] = {2: [0, 0, 0], 3: [0, 0, 0]}
    for spans in (  # 房间级 gs.enemy 的 hp / draw / slash，然后剧本级 gs.script_mix 的 hp / draw
        ((1, 2), (0, 1), (1, 3)),
        ((1, 2), (0, 1), None),
    ):
        for seat_index in (2, 3):  # room.story 的两个敌座
            for field, span in enumerate(spans):
                if span is not None:
                    added[seat_index][field] += stream.randint(*span)

    assert _bonuses(compiled.pve)[2:] == [
        tuple(added[2]),
        tuple(added[3]),
    ]


def test_a_script_level_grant_gives_every_seat_of_that_side_the_skill() -> None:
    """``grant`` 形态：该阵营**每个座位**各得一条技能（敌人一条都不拿）。"""
    lib = _library_with_script_skills(
        GlobalSkill(
            id="gs.script_grant",
            name="剧本级：友军各得一条技能",
            side=GlobalSkillSide.ALLY,
            grant=GlobalSkillGrant(skill=SKILL_G),
        )
    )

    compiled = _compile(lib=lib)

    by_seat = _skills_by_seat(compiled)
    for seat_index, identity in enumerate(compiled.pve.identities):
        if identity is Identity.ALLY:
            assert SKILL_G in by_seat[seat_index], "每个友方座位各一条"
            assert by_seat[seat_index].count(SKILL_G) == 1, "一座只加一条"
        else:
            assert SKILL_G not in by_seat[seat_index], "敌方座位不拿"


def test_a_script_level_grant_also_reaches_the_troop_seat() -> None:
    """兵是 ally 座位（追加在末尾）：剧本级的友方 ``grant`` 照样落到它身上。"""
    lib = _library_with_script_skills(
        GlobalSkill(
            id="gs.script_grant",
            name="剧本级：友军各得一条技能",
            side=GlobalSkillSide.ALLY,
            grant=GlobalSkillGrant(skill=SKILL_G),
        )
    )

    compiled = _compile(lib=lib, troop=_troop())

    assert compiled.pve.identities[-1] is Identity.ALLY
    assert SKILL_G in _skills_by_seat(compiled)[len(compiled.pve.seats) - 1]


def test_a_script_level_skill_whose_when_is_not_met_is_absent_from_the_pve_config() -> None:
    """``when`` 不满足 ⇒ **整条不出现**（不是按 0 应用）：士气 2 时「士气高亢」一分不加。

    spec §5 的例子：``{side: ally, when: {morale_min: 3}, scale: {draw: +1}}``。
    同一份库在士气 3 时生效 ⇒ 上面那条"不加"不是"区间本来就是 0"。
    """
    lib = _library_with_script_skills(
        GlobalSkill(
            id="gs.script_morale",
            name="士气高亢",
            side=GlobalSkillSide.ALLY,
            when=Requirement(morale_min=3),
            scale=Scale(draw=(1, 1)),
        )
    )

    unmet = _compile("room.draw", node_id="draw", lib=lib, morale=2).pve
    assert set(_bonuses(unmet)) == {(0, 0, 0)}, "条件不成立 ⇒ 整条不出现（没有按 0 抽）"

    met = _compile("room.draw", node_id="draw", lib=lib, morale=3).pve
    for seat_index, identity in enumerate(met.identities):
        if identity is Identity.ALLY:
            assert _bonuses(met)[seat_index] == (0, 1, 0), "士气 ≥3 时友方 +1 摸牌"
        else:
            assert _bonuses(met)[seat_index] == (0, 0, 0)


@pytest.mark.parametrize(
    "requirement, overrides, met",
    [
        (Requirement(flags=("flag.open",)), {}, False),
        (Requirement(flags=("flag.open",)), {"flags": ("flag.open",)}, True),
        (Requirement(not_flags=("flag.open",)), {}, True),
        (Requirement(not_flags=("flag.open",)), {"flags": ("flag.open",)}, False),
        (Requirement(coins_min=5), {"coins": 4}, False),
        (Requirement(coins_min=5), {"coins": 5}, True),
        (Requirement(morale_min=3), {"morale": 2}, False),
        (Requirement(morale_min=3), {"morale": 3}, True),
        (Requirement(skills_min=2), {"backpack": backpack(SKILL_A)}, False),
        (Requirement(skills_min=2), {"backpack": backpack(SKILL_A, SKILL_B)}, True),
        (Requirement(troop_min=1), {}, False),
        (Requirement(troop_min=1), {"troop": _troop()}, True),
    ],
    ids=[
        "flag-missing",
        "flag-present",
        "not-flag-absent",
        "not-flag-present",
        "coins-short",
        "coins-enough",
        "morale-short",
        "morale-enough",
        "skills-short",
        "skills-enough",
        "troop-absent",
        "troop-present",
    ],
)
def test_when_uses_the_shared_requirement_vocabulary(
    requirement: Requirement, overrides: dict, met: bool
) -> None:
    """``when`` 读的是**整份 run**（不是只看旗标）：六类条件各一条正反。

    房间 ``room.draw``（col 1，曲线全 0、没有房间级技能）⇒ 友方的加成只可能来自这条剧本级
    ``scale``：条件成立 = (1,0,0)、不成立 = (0,0,0)（整条不出现）。
    """
    lib = _library_with_script_skills(
        GlobalSkill(
            id="gs.script_when",
            name="条件技能",
            side=GlobalSkillSide.ALLY,
            when=requirement,
            scale=Scale(hp=(1, 1)),
        )
    )

    pve = _compile("room.draw", node_id="draw", lib=lib, **overrides).pve

    assert _bonuses(pve)[0] == ((1, 0, 0) if met else (0, 0, 0))


def test_a_conditional_grant_is_absent_from_the_grants_when_unmet() -> None:
    """``when`` 对 ``grant`` 同样成立：条件不满足时该技能**不进** ``PveConfig.grants``。"""
    lib = _library_with_script_skills(
        GlobalSkill(
            id="gs.script_grant",
            name="剧本级：友军各得一条技能",
            side=GlobalSkillSide.ALLY,
            when=Requirement(morale_min=3),
            grant=GlobalSkillGrant(skill=SKILL_G),
        )
    )

    unmet = _compile(lib=lib, morale=2)
    assert all(
        grant.id != SKILL_G for grant in unmet.pve.grants
    ), "条件不成立 ⇒ 授予整条不出现"

    met = _compile(lib=lib, morale=3)
    assert SKILL_G in _skills_by_seat(met)[0], "条件成立 ⇒ 该阵营每座各一条"


def test_a_script_grant_has_to_fit_the_seat_skill_budget() -> None:
    """``grant`` **占用该座位的技能预算**：主角满 4 条 ⇒ 第 5 条给可读拒绝（带 rule_id）。"""
    lib = _library_with_script_skills(
        GlobalSkill(
            id="gs.script_grant",
            name="剧本级：友军各得一条技能",
            side=GlobalSkillSide.ALLY,
            grant=GlobalSkillGrant(skill=SKILL_G),
        )
    )

    with pytest.raises(ScriptError) as caught:
        _compile(lib=lib, backpack=backpack(SKILL_A, SKILL_B, SKILL_C, SKILL_D))

    assert caught.value.rule_id == "script.compile.too_many_skills"
    assert "座位 0" in caught.value.reason and "4" in caught.value.reason


def test_a_global_grant_that_overflows_an_ai_seat_is_a_readable_rejection() -> None:
    """去重后 AI 座位超 6 条 ⇒ 可读 ScriptError，不让 PveConfig 的裸 ValidationError 冒出去。

    酒馆夹具的 ``tpl.grunt`` 带 4 条初始技能、随机池里再抽 2 条（= 6），剧本级敌方 grant
    再给一条不同的 ⇒ 第 7 条超限；去重（另一敌座同 id）后才计数。
    """
    base = _edited_library(
        templates={
            "tpl.grunt": {
                "initial_skills": (SKILL_E, SKILL_F, SKILL_G, SKILL_H),
                "random": RandomSkills(pool="pool.grunts", count=(2, 2)),
            }
        }
    )
    lib = _grant_library(side=GlobalSkillSide.ENEMY, skill=SKILL_C, base=base)

    with pytest.raises(ScriptError) as caught:
        _compile(lib=lib)

    assert caught.value.rule_id == "script.compile.too_many_skills"
    assert "座位 2" in caught.value.reason and "6" in caught.value.reason


# ---------------------------------------------------------------------------
# 八、通用标签系统（M8 票 34 / ADR-037）：进节点时的求值
#
# 三条用户原话的形状各一条：宝券（进商店消耗换商品）、债券两跳（未使用 +10 → 已使用 −15）、
# 受命开荒（进问号 +5）。求值发生在 **``enter_node`` 里、``pending`` 写之前**：节点 / 房间算完
# 之后才谈得上"进的是哪种房间"，而写 ``pending`` 之前意味着标签效果是**这一次进入**的一部分
# （它给的遗物 / 技能因此不会出现在同一节点刚抽出来的货架上）。
# ---------------------------------------------------------------------------


def _tag_layer() -> Layer:
    """三间商店 + 一问号房的直线：债券那两跳要**连进两次**商店。

    ``entry`` / ``shop2`` / ``shop3`` 都是商店（``room.shop``），``question`` 是自己带池的
    问号房（``room.unknown`` → 揭晓 ``room.event``）。列 0 的两个入口都直接可进。
    """
    return Layer(
        id=LAYER_ID,
        name="标签大节",
        grid=Grid(rows=2, cols=4),
        nodes=(
            Node(id="entry", row=0, col=0, room="room.shop"),
            Node(id="shop2", row=0, col=1, room="room.shop"),
            Node(id="shop3", row=0, col=2, room="room.shop"),
            Node(id="question", row=1, col=0, room="room.unknown"),
            Node(id="exit", row=0, col=3, room="room.shop"),
        ),
        edges=(
            edge("entry", "shop2"),
            edge("shop2", "shop3"),
            edge("shop3", "exit"),
        ),
    )


def _tag_library(*rules: TagRule) -> ScriptLibrary:
    """本票的进料：标签大节 + 给定的 ``tag_rules``（其余共享表沿用 ``support.script_mode``）。"""
    return _library_with(layer=_tag_layer(), tag_rules=rules)


def _baoquan() -> TagRule:
    """票面的「宝券」：进商店消耗，随机获得一件商品（``grant_relic`` 不写 id = 随机）。"""
    return TagRule(
        id="tag.baoquan",
        tag="flag.baoquan",
        name="宝券",
        text="进入商店时消耗：随机获得一件商品",
        triggers=(
            TagTrigger(
                on=RoomKind.SHOP,
                effects=(GrantRelicEffect(kind="grant_relic"),),
                consume=True,
            ),
        ),
    )


def _enter_next(lib: ScriptLibrary, run: RunState, node_id: str) -> RunState:
    """从**这一份** run 进入下一个节点（``_enter_in`` 只从 S₀ 起手）。"""
    return enter_node(
        run=run, library=lib, node_id=node_id, value_table=value_table()
    )


def test_entering_a_shop_spends_baoquan_and_hands_over_one_item() -> None:
    """用户原话第 1 条：有「宝券」进商店 ⇒ 消耗它、随机获得一件商品（这里 = 一件遗物）。"""
    lib = _tag_library(_baoquan())

    run = _enter_in(lib, "entry", flags=("flag.baoquan",))

    node_key = progress_key(LAYER_ID, "entry")
    expected = uniform_sample(
        pool=(RELIC_X, RELIC_Y), count=1, source=tag_stream(SEED, node_key)
    )[0]
    assert run.flags == (), "consume ⇒ 触发之后标签消失"
    assert run.relics == (expected,), "随机那一抽走 script.tag:<节点>"
    assert isinstance(run.pending.spec, ShopSpec), "标签效果不改变这一间是什么房间"
    assert expected not in run.pending.spec.stock.relics, (
        "标签在房间物化之前兑现：刚给的那件遗物不会再摆上同一间的货架"
    )
    assert [event.applied for event in run.tag_events] == [
        (f"获得遗物 {expected}", "消耗标签 宝券")
    ]


def test_the_bond_flips_on_the_first_shop_and_pays_off_on_the_second() -> None:
    """用户原话第 2 条：「债券-未使用」进商店 +10 并改成已使用；下一次进商店 −15 并消除。"""
    lib = _tag_library(
        TagRule(
            id="tag.bond.unused",
            tag="flag.bond_unused",
            name="债券-未使用",
            text="进入商店 +10 铜钱，然后变成已使用",
            triggers=(
                TagTrigger(
                    on=RoomKind.SHOP,
                    effects=(
                        CoinsEffect(kind="coins", amount=10),
                        SetFlagsEffect(kind="set_flags", flags=("flag.bond_used",)),
                    ),
                    consume=True,
                ),
            ),
        ),
        TagRule(
            id="tag.bond.used",
            tag="flag.bond_used",
            name="债券-已使用",
            text="进入商店 −15 铜钱并消除",
            triggers=(
                TagTrigger(
                    on=RoomKind.SHOP,
                    effects=(CoinsEffect(kind="coins", amount=-15),),
                    consume=True,
                ),
            ),
        ),
    )

    first = _enter_in(lib, "entry", coins=20, flags=("flag.bond_unused",))
    assert (first.coins, first.flags) == (30, ("flag.bond_used",)), (
        "第一跳：+10 铜钱、未使用 → 已使用、未使用那一格被消耗"
    )
    assert [event.name for event in first.tag_events] == ["债券-未使用"]
    assert first.tag_events[0].applied == (
        "铜钱 +10",
        "获得标签 flag.bond_used",
        "消耗标签 债券-未使用",
    )

    settled = _settle_whatever(first, lib)  # 商店结算（什么都不买）⇒ 节点完成、走到下一格
    second = _enter_next(lib, settled, "shop2")

    assert second.coins == 15, "第二跳：−15 铜钱"
    assert second.flags == ("flag.shop_done",), (
        "已使用那一格也被消耗；只剩房间 on_clear 的标签（flag.shop_done）"
    )
    assert [event.name for event in second.tag_events] == ["债券-已使用"]
    assert second.tag_events[0].applied == ("铜钱 -15", "消耗标签 债券-已使用")


def test_entering_a_question_room_grants_the_five_coins_of_shouming() -> None:
    """用户原话第 3 条：「受命开荒」进问号房 +5 铜钱（不消耗，每次进问号都算）。"""
    lib = _tag_library(
        TagRule(
            id="tag.shouming",
            tag="flag.shouming",
            name="受命开荒",
            text="进入问号房 +5 铜钱",
            triggers=(
                TagTrigger(
                    on=RoomKind.UNKNOWN,
                    effects=(CoinsEffect(kind="coins", amount=5),),
                ),
            ),
        )
    )

    run = _enter_in(lib, "question", flags=("flag.shouming",))

    assert run.coins == 5
    assert run.flags == ("flag.shouming",), "consume = false ⇒ 标签留着，下一次进问号再发一次"
    assert run.pending is not None, "问号房照常揭晓（标签效果不改写 pending）"
    assert [event.applied for event in run.tag_events] == [("铜钱 +5",)]


def test_an_unmet_requirement_skips_the_trigger_without_consuming_the_tag() -> None:
    """``requires`` 不成立 ⇒ 这条触发器**不触发也不消耗**（标签留给下一次机会）。"""
    lib = _tag_library(
        TagRule(
            id="tag.baoquan",
            tag="flag.baoquan",
            name="宝券",
            text="身上有 99 枚铜钱才兑现",
            triggers=(
                TagTrigger(
                    on=RoomKind.SHOP,
                    requires=Requirement(coins_min=99),
                    effects=(CoinsEffect(kind="coins", amount=10),),
                    consume=True,
                ),
            ),
        )
    )

    run = _enter_in(lib, "entry", flags=("flag.baoquan",), coins=0)

    assert (run.coins, run.flags) == (0, ("flag.baoquan",))
    assert run.tag_events == (), "没触发 ⇒ 棋盘上没有'刚才触发了什么'的回执"


def test_one_entry_fires_each_matching_trigger_exactly_once() -> None:
    """同一次进入里按触发器数组顺序各算一次；重进同一节点**不会**再算一遍。

    两条同 ``on`` 的触发器 ⇒ ``+7 +7``；拿着"已在节点里"的 run 再进一次由
    ``script.enter.node_in_progress`` 挡住（标签因此不可能被同一个节点扣两次）。
    """
    lib = _tag_library(
        TagRule(
            id="tag.twice",
            tag="flag.twice",
            name="双倍券",
            text="进商店两次各 +7",
            triggers=(
                TagTrigger(
                    on=RoomKind.SHOP,
                    effects=(CoinsEffect(kind="coins", amount=7),),
                ),
                TagTrigger(
                    on=RoomKind.SHOP,
                    effects=(CoinsEffect(kind="coins", amount=7),),
                ),
            ),
        )
    )

    run = _enter_in(lib, "entry", flags=("flag.twice",))

    assert run.coins == 14
    assert [event.applied for event in run.tag_events] == [("铜钱 +7", "铜钱 +7")], (
        "一条规则一次进入只落一条回执（两条触发器的效果按数组顺序并进去）"
    )
    with pytest.raises(ScriptError) as caught:
        _enter_next(lib, run, "entry")
    assert caught.value.rule_id == "script.enter.node_in_progress"
    assert run.coins == 14, "被挡住的那一次没有再扣一遍"


def test_the_tag_random_draw_is_reproducible_on_the_tag_substream() -> None:
    """随机效果走 ``script.tag:<节点>``：同 seed 同节点同结果，且不借用 ``script.relic``。"""
    lib = _tag_library(_baoquan())
    node_key = progress_key(LAYER_ID, "entry")
    expected = uniform_sample(
        pool=(RELIC_X, RELIC_Y), count=1, source=tag_stream(SEED, node_key)
    )[0]

    first = _enter_in(lib, "entry", flags=("flag.baoquan",))
    again = _enter_in(lib, "entry", flags=("flag.baoquan",))

    assert first.relics == again.relics == (expected,)
    assert expected == uniform_sample(
        pool=(RELIC_X, RELIC_Y),
        count=1,
        source=RandomSource(SEED).substream(f"{TAG_SUBSTREAM}:{node_key}"),
    )[0], "工厂派生自它自己的名字（名字只住 rng.py）"


def test_random_tag_inside_a_tag_trigger_grants_a_tag_that_fires_on_the_next_entry() -> None:
    """``random_tag`` 在标签触发器里也走同一条流；新挂上的标签**下一次进入**才兑现。

    "下一次"是用户原话的口径（债券两跳不能被同一拍连着算）：求值只认进入时的 ``run.flags``
    快照，故第一张券换来的第二张券要等下一间商店才开火。
    """
    lib = _tag_library(
        TagRule(
            id="tag.voucher",
            tag="flag.voucher",
            name="优惠券",
            text="进商店换一张别的券",
            triggers=(
                TagTrigger(
                    on=RoomKind.SHOP,
                    effects=(RandomTagEffect(kind="random_tag", mode="grant", count=1),),
                    consume=True,
                ),
            ),
        ),
        TagRule(
            id="tag.gift",
            tag="flag.gift",
            name="赠券",
            text="进商店 +7 铜钱",
            triggers=(
                TagTrigger(
                    on=RoomKind.SHOP,
                    effects=(CoinsEffect(kind="coins", amount=7),),
                ),
            ),
        ),
    )

    first = _enter_in(lib, "entry", flags=("flag.voucher",))

    assert first.flags == ("flag.gift",)
    assert first.coins == 0, "新挂上的赠券不在同一拍兑现"
    assert [(event.name, event.applied) for event in first.tag_events] == [
        ("优惠券", ("获得标签 flag.gift", "消耗标签 优惠券")),
    ]

    settled = _settle_whatever(first, lib)
    second = _enter_next(lib, settled, "shop2")

    assert second.coins == 7, "下一间商店才 +7"
    assert second.flags == ("flag.gift", "flag.shop_done"), (
        "顺序 = 先前的 flag.gift，再是第一间商店 on_clear 的 flag.shop_done"
    )
    assert [(event.name, event.applied) for event in second.tag_events] == [
        ("赠券", ("铜钱 +7",))
    ]


def test_a_tag_cannot_drive_the_run_to_its_end_on_entering() -> None:
    """进入节点**不是**终局转换：士气被标签打到 0 时**夹在 1**，节点照常进得去。

    终局（``RunEnded``）只由结算层发（战斗失败 / 士气归零 / 前路断绝）。标签是进节点时的
    一层奖惩，若允许它把士气打到 0，就会出现一份 ``morale == 0`` 的活档而没有任何人收终局；
    因此求值这一路把士气夹在 ``[1, morale_cap]``，而且 ``applied`` 报的是**实际**变化量
    （与 ``morale_changed`` 的既有夹取口径同形）。
    """
    lib = _tag_library(
        TagRule(
            id="tag.debt",
            tag="flag.debt",
            name="债主",
            text="进商店士气 −5",
            triggers=(
                TagTrigger(
                    on=RoomKind.SHOP,
                    effects=(MoraleEffect(kind="morale", delta=-5),),
                ),
            ),
        )
    )

    run = _enter_in(lib, "entry", flags=("flag.debt",), morale=2)

    assert run.morale == 1
    assert isinstance(run.pending.spec, ShopSpec), "节点仍然进去了（不是终局）"
    assert [event.applied for event in run.tag_events] == [("士气 -1",)]


def test_a_tag_coin_cost_is_clamped_to_what_the_player_has() -> None:
    """付不起的标签扣款**扣光为止**，不把"进商店"变成一条报错（否则那一格永远进不去）。"""
    lib = _tag_library(
        TagRule(
            id="tag.debt",
            tag="flag.debt",
            name="欠条",
            text="进商店 −15 铜钱，然后消失",
            triggers=(
                TagTrigger(
                    on=RoomKind.SHOP,
                    effects=(CoinsEffect(kind="coins", amount=-15),),
                    consume=True,
                ),
            ),
        )
    )

    run = _enter_in(lib, "entry", flags=("flag.debt",), coins=10)

    assert run.coins == 0
    assert run.flags == (), "钱不够也照样消耗（这条债结清了）"
    assert [event.applied for event in run.tag_events] == [
        ("铜钱 -10", "消耗标签 欠条")
    ]


def test_the_coin_branch_of_an_empty_question_pool_still_carries_the_tag_receipt() -> None:
    """问号池抽空 ⇒ 节点直接完成（铜钱分支）：那一脚进门的标签**照样兑现**，回执照样带上。

    标签求值在房间物化之前、与"这一间最后有没有 spec"无关；漏掉这一支会让"进问号房 +5"
    在池空的问号房里静默不生效（同一个 ``on = unknown`` 的规则，行为却看池子有没有货）。
    """
    entries = (
        QuestionEntry(source=QuestionSource.EVENT_POOL, event_pool="ep.village", weight=1),
    )
    room = Room(
        id="room.q.broke", name="问号（池空折钱）", kind=RoomKind.UNKNOWN, pool=entries
    )
    lib = _library_with(
        layer=_question_chain(1, room_id=room.id),
        extra_rooms=(room,),
        tag_rules=(
            TagRule(
                id="tag.shouming",
                tag="flag.shouming",
                name="受命开荒",
                text="进入问号房 +5 铜钱",
                triggers=(
                    TagTrigger(
                        on=RoomKind.UNKNOWN,
                        effects=(CoinsEffect(kind="coins", amount=5),),
                    ),
                ),
            ),
        ),
    )

    run = _enter_in(lib, "q0", flags=("flag.shouming",), seen_events=("ev.village",))

    assert run.pending is None, "池空仍是铜钱分支"
    assert run.coins == EMPTY_POOL_COINS + 5, "标签的 +5 与池空的折钱各记各的"
    assert [event.applied for event in run.tag_events] == [("铜钱 +5",)]


def test_an_unreachable_node_never_fires_its_tags() -> None:
    """可到达集的判定在标签求值**之前**：进不去的节点连标签都不该被看一眼。

    ``shop2`` 只从 ``entry`` 有一条入边，而这一份 run 什么都没走 ⇒ ``unreachable_node``；
    顺序反过来（先求值再判路）会让"进不去的那一格"也扣钱 / 消耗标签。
    """
    lib = _tag_library(_baoquan())

    with pytest.raises(ScriptError) as caught:
        _enter_in(lib, "shop2", flags=("flag.baoquan",))

    assert caught.value.rule_id == "script.enter.unreachable_node"


# ---------------------------------------------------------------------------
# script-batch-2 票 01 §B：模板的势力 / 性别 / 初始护甲透传到座位
# ---------------------------------------------------------------------------


def test_a_template_carries_its_kingdom_gender_and_armor_into_the_seat() -> None:
    """写了三属性的模板 ⇒ 合成武将座位带上它们（雌雄双股剑 / 离间 / 同势力技能读的就是这里）。"""
    lib = _edited_library(
        templates={
            "tpl.grunt": {
                "kingdom": Kingdom.SHU,
                "gender": Gender.FEMALE,
                "armor": 2,
            }
        }
    )

    compiled = _compile("room.story", lib=lib)

    subjects = [seat for seat in compiled.pve.seats if seat.name == "黄巾力士"]
    assert len(subjects) == 1, [seat.name for seat in compiled.pve.seats]
    seat = subjects[0]
    assert (seat.kingdom, seat.gender, seat.armor) == (Kingdom.SHU, Gender.FEMALE, 2), seat


def test_a_template_without_the_three_attributes_leaves_the_seat_blank() -> None:
    """缺省 = ``None / None / 0``：没写这三样的模板编译出的座位与今天逐字段相同（不重录）。"""
    compiled = _compile("room.story")

    grunt = next(seat for seat in compiled.pve.seats if seat.name == "黄巾力士")
    assert (grunt.kingdom, grunt.gender, grunt.armor) == (None, None, 0), grunt


# ---------------------------------------------------------------------------
# 八、兵法槽 / 授予顺序 / 最后两列不改路（script-batch-2 票 02 §C–§E）
# ---------------------------------------------------------------------------


def _pack_with_bagua_skill(skill_id: str = SKILL_E):
    """``backpack`` 的 23 号格放一条技能（兵法槽的右下角起点）。"""
    slots = list(backpack(SKILL_A).slots)
    slots[23] = skill_id
    return Backpack(slots=tuple(slots))


def test_bagua_slot_skills_join_the_troop_seats_grants() -> None:
    """兵在游戏开始前获得兵法槽里的技能（ADR-041）：接在兵自己的技能之后进 grants。"""
    compiled = _compile(
        troop=Troop(count=1, skills=(SKILL_B,)),
        backpack=_pack_with_bagua_skill(SKILL_E),
        bagua_slots=(23,),
    )
    troop_seat = len(compiled.pve.seats) - 1

    assert compiled.pve.seats[troop_seat].name == TROOP_SEAT_NAME
    assert _skills_by_seat(compiled)[troop_seat] == (SKILL_B, SKILL_E), (
        "先兵自己的技能、后兵法槽的技能，且都是 kind=skill 的授予"
    )


def test_bagua_skills_are_deduped_against_the_troops_own_skills() -> None:
    """同一条技能既在兵的升级列表里、又进兵法槽 ⇒ header 只收一次（去重保留首个位置）。"""
    compiled = _compile(
        troop=Troop(count=1, skills=(SKILL_E,)),
        backpack=_pack_with_bagua_skill(SKILL_E),
        bagua_slots=(23,),
    )
    troop_seat = len(compiled.pve.seats) - 1

    assert _skills_by_seat(compiled)[troop_seat] == (SKILL_E,)


def test_a_bagua_skill_over_the_per_seat_cap_is_a_readable_rejection() -> None:
    """兵 6 条 + 兵法槽 1 条 ⇒ 可读拒绝（带 rule_id），不是 pydantic 的裸 ``ValueError``。

    ADR-041 说"兵法槽技能不占兵的预算"，但 header 的每座上限仍按**总条数**判；超出时由
    ``compile_battle`` 先报 ``script.compile.too_many_skills``，不让裸错从校验器里冒出来。
    """
    ids = other_hero_skill_ids(7)
    with pytest.raises(ScriptError) as caught:
        _compile(
            troop=Troop(count=1, skills=ids[:6]),
            backpack=_pack_with_bagua_skill(ids[6]),
            bagua_slots=(23,),
        )

    assert caught.value.rule_id == "script.compile.too_many_skills"
    assert "兵法槽" in caught.value.reason


def _grant_global_library() -> ScriptLibrary:
    """把一条 **grant 形态**的友方全局技能挂到 ``room.ally_buff``（其余表照旧）。"""
    base = library()
    global_skill = GlobalSkill(
        id="gs.grant.ally",
        name="全局授予（友）",
        side=GlobalSkillSide.ALLY,
        grant=GlobalSkillGrant(skill=SKILL_C),
    )
    rooms = tuple(
        room.model_copy(
            update={
                "battle": room.battle.model_copy(
                    update={
                        "global_skills": (
                            *room.battle.global_skills,
                            GlobalSkillRef(skill="gs.grant.ally"),
                        )
                    }
                )
            }
        )
        if room.id == "room.ally_buff"
        else room
        for room in base.rooms
    )
    return base.model_copy(
        update={
            "rooms": rooms,
            "global_skills": (*base.global_skills, global_skill),
        }
    )


def test_the_opening_grants_are_equipped_then_relics_then_global_skills() -> None:
    """授予顺序（spec §0.2）：① 出战槽 → ② 遗物 → ③ 全局副本技能（座位 0）。"""
    compiled = _compile(
        "room.ally_buff",
        lib=_grant_global_library(),
        backpack=backpack(SKILL_A),
        relics=(RELIC_X,),
    )

    seat_zero = [
        (grant.kind, grant.id) for grant in compiled.pve.grants if grant.seat == 0
    ]
    assert seat_zero == [
        ("skill", SKILL_A),
        ("relic", RELIC_X),
        ("skill", SKILL_C),
    ], "全局技能排在遗物之后（不是拼进出战技能里）"


def test_an_event_that_changes_the_path_is_not_drawn_in_the_last_two_columns() -> None:
    """最后两列不出改路事件（script-batch-2 票 02 §E / Q18）：效果推断，不改 ``Event.columns``。"""
    reach = Event(
        id="ev.reach",
        name="ev.reach",
        options=(
            EventOption(
                text="改路",
                effects=(OpenReachEffect(kind="open_reach", scope="all"),),
            ),
        ),
    )
    plain = _passing_event("ev.plain")

    three = _gated_question_library(
        events=(reach, plain), pool_events=("ev.reach", "ev.plain"), nodes=3
    )
    assert _drawn_event_ids(
        three, "q1", node_status=completed(LAYER_ID, "q0")
    ) == {"ev.plain"}, "cols = 3 ⇒ col 1 已在最后两列，ev.reach 被过滤"
    assert _drawn_event_ids(
        three, "q2", node_status=completed(LAYER_ID, "q0", "q1")
    ) == {"ev.plain"}, "col 2 同样在最后两列"

    five = _gated_question_library(
        events=(reach, plain), pool_events=("ev.reach", "ev.plain"), nodes=5
    )
    assert _drawn_event_ids(
        five, "q1", node_status=completed(LAYER_ID, "q0")
    ) == {"ev.reach", "ev.plain"}, "cols = 5 ⇒ col 1 不在最后两列，改路事件照常可抽"


# ---------------------------------------------------------------------------
# 十、按座位对技能授予去重（bug-batch 2026q6 票 06b）
#
# 06a 起背包可以存重复技能：进入战斗的 ``compile_battle`` 必须按 ``(seat, id)`` 去重
# （与 ``PveConfig`` 的同座重复判据同键，跨 kind 也算），保留首次出现位置；不同座位的
# 同一技能各自保留。去重之后再逐座复核技能 / 遗物上限，超限给带 ``rule_id`` 的可读拒。
# ---------------------------------------------------------------------------


def _grant_library(
    *, side: GlobalSkillSide, skill: str, base: ScriptLibrary | None = None
) -> ScriptLibrary:
    """在快照上挂一条 ``grant`` 形态的剧本级全局技能（按座去重探针）。

    ``base`` 省略 = 共用夹具；给定时在它的模板 / 池子上继续挂（不丢调用方的改写）。
    """
    source = library() if base is None else base
    definition = GlobalSkill(
        id="gs.dedupe",
        name="按座去重探针",
        side=side,
        grant=GlobalSkillGrant(skill=skill),
    )
    references = (GlobalSkillRef(skill=definition.id),)
    scripts = tuple(
        script.model_copy(update={"global_skills": references})
        if script.id == "probe"
        else script
        for script in source.scripts
    )
    return source.model_copy(
        update={
            "scripts": scripts,
            "global_skills": source.global_skills + (definition,),
        }
    )


def test_duplicate_equipped_skills_grant_the_principal_seat_one_skill_and_keep_the_first_position() -> None:
    """主角出战槽两条同一技能：该座只生成一条技能授予，位置取首次出现（遗物照旧）。"""
    compiled = _compile(
        backpack=backpack(SKILL_A, SKILL_B, SKILL_A), relics=(RELIC_X,)
    )

    assert [
        (grant.kind, grant.id) for grant in compiled.pve.grants if grant.seat == 0
    ] == [
        ("skill", SKILL_A),
        ("skill", SKILL_B),
        ("relic", RELIC_X),
    ]


def test_duplicate_equipped_skills_are_deduped_before_the_principal_budget_is_checked() -> None:
    """去重后再计数：A,A,B,C + 全局 D ⇒ 去重后 4 条，正好在主角 4 条上限内。"""
    lib = _grant_library(side=GlobalSkillSide.ALLY, skill=SKILL_D)
    compiled = _compile(lib=lib, backpack=backpack(SKILL_A, SKILL_A, SKILL_B, SKILL_C))

    assert _skills_by_seat(compiled)[0] == (SKILL_A, SKILL_B, SKILL_C, SKILL_D)


def test_a_global_grant_duplicating_an_equipped_skill_does_not_take_a_second_budget_slot() -> None:
    """全局 grant 与出战槽同 id：该座只一条，且不占第 5 个技能位（4 条仍是 4 条）。"""
    lib = _grant_library(side=GlobalSkillSide.ALLY, skill=SKILL_A)
    compiled = _compile(
        lib=lib, backpack=backpack(SKILL_A, SKILL_B, SKILL_C, SKILL_D)
    )
    by_seat = _skills_by_seat(compiled)

    assert by_seat[0] == (
        SKILL_A,
        SKILL_B,
        SKILL_C,
        SKILL_D,
    ), "全局那一份被去重掉，不是把第 5 条塞进预算"
    assert SKILL_A in by_seat[1], "同一 id 在别的座位照样各得一份"


def test_a_global_grant_colliding_with_an_ally_template_skill_is_granted_once_on_that_seat() -> None:
    """全局 grant 与模板技能同 id（AI 队友）：该座一条；主角照样拿全局那一条。"""
    lib = _grant_library(side=GlobalSkillSide.ALLY, skill=SKILL_E)
    compiled = _compile(lib=lib)
    by_seat = _skills_by_seat(compiled)

    assert by_seat[1] == (SKILL_E,), "模板技能与全局授予同 id ⇒ 该座一条"
    assert by_seat[0] == (SKILL_E,), "主角拿全局授予的那一条"


def test_a_global_grant_colliding_with_an_enemy_template_skill_is_granted_once_on_that_seat() -> None:
    """全局 grant 与敌方模板技能同 id：该座一条；同侧另一座仍拿到它。"""
    lib = _grant_library(side=GlobalSkillSide.ENEMY, skill=SKILL_C)
    compiled = _compile(lib=lib)
    by_seat = _skills_by_seat(compiled)

    assert by_seat[3] == (SKILL_C,), "渠帅模板自带 SKILL_C + 全局授予同 id ⇒ 一条"
    assert by_seat[2].count(SKILL_C) == 1, "同侧另一座也要拿到它，且只一次"


def test_a_global_grant_colliding_with_a_troop_skill_is_granted_once_on_the_troop_seat() -> None:
    """全局 grant 与兵自己的技能同 id：兵座一条（兵是 ally，友方授予照样落地）。"""
    lib = _grant_library(side=GlobalSkillSide.ALLY, skill=SKILL_B)
    compiled = _compile(lib=lib, troop=_troop(skills=(SKILL_B,)))
    troop_seat = len(compiled.pve.seats) - 1

    assert compiled.pve.seats[troop_seat].name == TROOP_SEAT_NAME
    assert _skills_by_seat(compiled)[troop_seat] == (SKILL_B,)


def test_the_same_skill_on_two_seats_is_kept_once_per_seat() -> None:
    """去重键含座位：主角出战槽与兵带同一技能，两座各一条（不是全局按 id 去重）。"""
    compiled = _compile(
        backpack=backpack(SKILL_A, SKILL_A), troop=_troop(skills=(SKILL_A,))
    )
    by_seat = _skills_by_seat(compiled)

    assert by_seat[0] == (SKILL_A,), "主角座一条"
    assert by_seat[len(compiled.pve.seats) - 1] == (SKILL_A,), "兵座一条"


def test_an_equipped_skill_and_a_bagua_skill_with_the_same_id_stay_once_on_each_seat() -> None:
    """出战槽与兵法槽同技能 ⇒ 主角与兵各一条，编译成功（错误做法：全局按 id 去重）。"""
    slots = list(backpack(SKILL_E).slots)
    slots[23] = SKILL_E
    compiled = _compile(
        backpack=Backpack(slots=tuple(slots)), troop=_troop(), bagua_slots=(23,)
    )
    by_seat = _skills_by_seat(compiled)

    assert by_seat[0] == (SKILL_E,), "主角只看出战槽：一条"
    assert by_seat[len(compiled.pve.seats) - 1] == (SKILL_E,), "兵看兵法槽：一条"


def test_a_global_grant_colliding_with_a_relic_is_dropped_for_the_earlier_relic() -> None:
    """同座去重跨 kind（与 PveConfig 一致）：全局授予与遗物同 id 时保留先到的遗物。"""
    lib = _grant_library(side=GlobalSkillSide.ALLY, skill=RELIC_X)
    compiled = _compile(lib=lib, relics=(RELIC_X,))

    seat_zero = [
        (grant.kind, grant.id) for grant in compiled.pve.grants if grant.seat == 0
    ]
    assert seat_zero == [("relic", RELIC_X)], "遗物先出现 ⇒ 全局那一份被去掉"
    assert ("skill", RELIC_X) in [
        (grant.kind, grant.id) for grant in compiled.pve.grants if grant.seat == 1
    ], "别的座位同 id 仍保留（跨座位允许）"

"""技能三态：**获得 / 失去 / 失效**（M6 票 04 的引擎原语）。

规则原文（§四 L541–L551「技能的发动与结算」）只规定"技能 = 发动时机 + 发动条件 + 消耗 +
效果"与技能类型（锁定 / 非锁定 / 限定 / 觉醒），**没有**"运行时技能实例怎么增删"的条文；
本票按 `06` §5「程序化约定与偏离一手」的裁定把它落成三种互不替代的状态（`GLOSSARY.md`「技能失效」「技能失去」）：

- **获得**（``SkillSourceKind.GRANTED``）：运行时授予的**第四种来源**，与实体装备牌 /
  虚拟装备 / 武将牌并列；实例因此有 ``skill_id`` 而没有 ``card_id``。
- **失去**（``Player.lost_skills``）：实例**不再存在** —— 武将牌上的技能清单一字未动、实例
  不产出；这枚 id **不是封禁**（用户 2026-12-19 裁定）：``Engine.grant_skill`` 获得时把它
  擦掉，同一个技能可以再次获得。
- **失效**（``Player.suppressed_skills``）：实例**还在**，被座位级谓词挡在解析之外；
  "该座位所有非锁定技"这一档因此把**后获得**的技能一并挡掉。用户裁定（票 09）：
  失效只作用于**武将技能**；装备牌 / 虚拟装备带来的技能不失效（本文件的来源过滤用例钉住）。

解析顺序钉死为 **载体并集 → 去重 → 减失去 → 过失效谓词**（票面 §要做什么），本文件逐段
钉住那四步的可观测后果：

- 载体并集 / 去重：``resolve_instances`` 的 ``source.kind`` 与"同 id 只留最早来源"；
- 减失去：连续型效果（这里用【马术】的距离 −1）**立刻**回到基线；
- 失效谓词：锁定技不受"非锁定"谓词影响，非锁定技（含后获得的）一律不产出。

M6 的**获得 / 失去**：票 04 时两者都零载体，故只有结构化构造测试（按 `06` §5「程序化约定与偏离一手」的零载体规格登记）；票 06 的 ☆ 派生技能（【荐言】/【攻心】）
是**获得**的第一个真实载体（觉醒技经 ``grant_skill`` 授予），其技能侧用例住
``tests/test_hero_jie.py``；**失去**的载体随后续武将落地（断肠见
`.scratch/shan-caiwenji/issues/03-caiwenji.md`；左慈【化身】换技能走 ``revoke_skill``，
见下面"只失去这一份"一组）。失效在 M6 有真实载体（票 04 的【义绝】/【铁骑】）。
"""

from __future__ import annotations

import pytest

from sgs.data import Color, Gender, Kingdom, RuleConfig, hero_by_id, load_content_pack
from sgs.effects import distance
from sgs.engine import Engine
from sgs.skills import SkillSourceKind, hero_card_zone_key, resolve_instances
from sgs.state import SkillSuppressionScope
from sgs.state.projection import project
from sgs.timing import Timing

from support import (
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    run_until,
)

PACK = load_content_pack(deck_profile="standard_108")

MASHU = "hero.machao.mashu"
"""【马术】的**锁定技**实例：距离 −1 是"查询期从活着的实例算"的连续型效果（D9）。"""

LONGDAN = "hero.zhaoyun.longdan"
"""【龙胆】的**非锁定技**实例：失效谓词"所有非锁定技"的判据样本。"""

WUSHENG = "hero.guanyu.wusheng"
"""【武圣】同为非锁定技（第二个样本：一条失效记录盖住同一座位的多条技能）。"""

YIJUE = "hero.jie_guanyu.yijue"
"""失效记录的**施加者技能 id**（义绝的实例 id；本文件的引擎级构造不要求它已登记）。"""

JIE_TIEQI = "hero.jie_machao.tieqi"
"""第二条座位级失效的施加者（界马超【铁骑】）：与【义绝】共用同一个谓词。"""

DOUBLE_SWORD = "equip.double_sword"
"""非锁定装备技能：用来钉"失效不作用于装备牌带来的技能"。"""

EIGHT_DIAGRAMS = "equip.eight_diagrams"
"""虚拟装备的判据样本（`VIRTUAL_GRANT`，但定义是装备技能）。"""


def _engine(heroes: tuple[str | None, ...] = (), *, seats: int = 4) -> Engine:
    """``seats`` 个座位的构造局面（座位 0 起按 ``heroes`` 给武将，其余无武将）。

    牌堆给满（构造局面不摆起始手牌）：本文件的"回合末清理"用例要真的走完一个回合，
    空牌堆会在摸牌阶段触发"短摸即平局"。
    """
    specs = [
        SeatSpec(hero=heroes[index] if index < len(heroes) else None)
        for index in range(seats)
    ]
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=tuple(range(len(PACK.deck.cards))),
        turn_seat=0,
        rule_config=RuleConfig(player_count=seats),
    )
    return Engine.from_state(state, seed=7)


def _instances(state, seat: int) -> set[str]:
    return {
        instance.skill_id
        for instance in resolve_instances(state)
        if instance.owner == seat
    }


def _deltas(engine: Engine, delta_type: str) -> list:
    return [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == delta_type
    ]


# ---------------------------------------------------------------------------
# 获得：第四种来源
# ---------------------------------------------------------------------------


def test_a_granted_skill_is_a_fourth_source_and_carries_the_continuous_effect():
    engine = _engine()
    state = engine.state
    baseline = distance(state, 0, 2)
    assert baseline == 2, "4 人环上 0 到 2 的座位距离 = 2（无坐骑）"

    assert engine.grant_skill(0, MASHU) is True

    instances = [
        instance
        for instance in resolve_instances(state)
        if instance.owner == 0 and instance.skill_id == MASHU
    ]
    assert len(instances) == 1
    assert instances[0].source.kind is SkillSourceKind.GRANTED, "获得是第四种来源"
    assert instances[0].source.card_id is None, "获得不是一张牌（不造 CardRef）"
    assert distance(state, 0, 2) == baseline - 1, "连续型效果随实例在查询期生效"

    gains = _deltas(engine, "skill_gain")
    assert [(record.seat, record.skill_id) for record in gains] == [(0, MASHU)]


def test_granting_the_same_skill_twice_keeps_one_instance_and_one_delta():
    engine = _engine()
    assert engine.grant_skill(0, MASHU) is True
    assert engine.grant_skill(0, MASHU) is False, "重复授予不是一次新的状态变化"

    assert [record.skill_id for record in _deltas(engine, "skill_gain")] == [MASHU]
    assert len(
        [
            instance
            for instance in resolve_instances(engine.state)
            if instance.owner == 0 and instance.skill_id == MASHU
        ]
    ) == 1, "同 owner 同技能只留一个实例（与其余三种来源同一条去重口径）"


def test_a_granted_skill_is_suppressed_like_any_other_instance():
    """获得来的实例与其它来源同一条解析路径：失效谓词不区分来源。"""
    engine = _engine()
    engine.grant_skill(1, LONGDAN)
    assert LONGDAN in _instances(engine.state, 1)

    engine.suppress_skills(1, YIJUE)

    assert LONGDAN not in _instances(engine.state, 1), "后获得的非锁定技同样被挡"


# ---------------------------------------------------------------------------
# 回合末到期的「获得」（until_turn_end；势桓阶票的框架前置）
# ---------------------------------------------------------------------------


def _run_to_turn_after_end(engine: Engine) -> None:
    """把当前回合跑到 ``TURN_AFTER_END`` 时机（回合清理已经跑完）。"""
    run_until(
        engine,
        [PassPlayer() for _ in engine.state.players],
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.TURN_AFTER_END
            for record in e.records
        ),
    )


def test_a_skill_granted_until_turn_end_is_taken_back_at_turn_end():
    engine = _engine(seats=2)
    assert engine.grant_skill(0, MASHU, until_turn_end=True) is True
    assert MASHU in _instances(engine.state, 0)
    assert engine.state.player(0).turn_granted_skills == [MASHU]

    _run_to_turn_after_end(engine)

    assert MASHU not in _instances(engine.state, 0), "本回合结束即收回"
    assert engine.state.player(0).granted_skills == [], "granted_skills 里的那一份也清掉"
    assert engine.state.player(0).turn_granted_skills == [], "到期记录已清"
    losses = [
        (record.seat, record.skill_id) for record in _deltas(engine, "skill_lose")
    ]
    assert losses == [(0, MASHU)], "收回在记录流里是一条 skill_lose"


def test_repeating_a_temporary_grant_keeps_one_expiring_copy():
    engine = _engine(seats=2)
    assert engine.grant_skill(0, MASHU, until_turn_end=True) is True
    assert engine.grant_skill(0, MASHU, until_turn_end=True) is False
    assert engine.state.player(0).turn_granted_skills == [MASHU]
    assert [record.skill_id for record in _deltas(engine, "skill_gain")] == [MASHU]

    _run_to_turn_after_end(engine)
    assert engine.state.player(0).granted_skills == []
    assert not _instances(engine.state, 0)


def test_a_temporary_grant_does_not_downgrade_a_permanent_grant():
    engine = _engine(seats=2)
    assert engine.grant_skill(0, MASHU) is True, "先永久获得"
    assert engine.grant_skill(0, MASHU, until_turn_end=True) is False
    assert engine.state.player(0).turn_granted_skills == []

    _run_to_turn_after_end(engine)

    assert MASHU in _instances(engine.state, 0), "永久获得的那一份不因临时授予到期而消失"
    assert MASHU in engine.state.player(0).granted_skills


def test_a_permanent_grant_after_a_temporary_one_cancels_the_expiry():
    engine = _engine(seats=2)
    assert engine.grant_skill(0, MASHU, until_turn_end=True) is True
    assert engine.grant_skill(0, MASHU) is True, "永久授予擦掉到期记录"
    assert engine.state.player(0).turn_granted_skills == []
    assert [record.skill_id for record in _deltas(engine, "skill_gain")] == [MASHU]

    _run_to_turn_after_end(engine)

    assert MASHU in _instances(engine.state, 0), "升格为永久后不再被回合末收回"
    assert not _deltas(engine, "skill_lose")


def test_a_suppressed_temporary_grant_still_expires_at_turn_end():
    engine = _engine(seats=2)
    assert engine.grant_skill(0, LONGDAN, until_turn_end=True) is True
    engine.suppress_skills(0, YIJUE)
    assert LONGDAN not in _instances(engine.state, 0), "失效只是暂时挡住解析"

    _run_to_turn_after_end(engine)

    assert LONGDAN not in engine.state.player(0).granted_skills
    assert not engine.state.player(0).turn_granted_skills
    assert any(
        record.skill_id == LONGDAN for record in _deltas(engine, "skill_lose")
    ), "到期收回不依赖技能是否正在生效"


# ---------------------------------------------------------------------------
# 失去：实例移除、记号不是封禁（获得即擦掉）、连续型效果立刻消失
# ---------------------------------------------------------------------------


def test_a_lost_skill_disappears_for_good_and_its_distance_modifier_goes_with_it():
    engine = _engine(("machao",))
    state = engine.state
    assert MASHU in _instances(state, 0)
    assert distance(state, 0, 2) == 1, "马术的距离 −1 生效中"

    assert engine.lose_skill(0, MASHU) is True

    assert MASHU not in _instances(state, 0), "失去 = 实例不再存在"
    assert distance(state, 0, 2) == 2, "连续型效果随实例消失（距离回到基线）"
    assert engine.lose_skill(0, MASHU) is False, "重复失去不是一次新的状态变化"

    losses = _deltas(engine, "skill_lose")
    assert [(record.seat, record.skill_id) for record in losses] == [(0, MASHU)]


def test_a_lost_skill_comes_back_when_it_is_granted_again():
    """失去 ≠ 封禁技能名：武将牌数据一字未动，再授予 ⇒ 实例真的回来（2026-12-19 裁定）。"""
    engine = _engine(("machao",))
    engine.lose_skill(0, MASHU)
    assert MASHU not in _instances(engine.state, 0), "前置：失去之后实例不产出"
    assert distance(engine.state, 0, 2) == 2, "前置：连续型效果已随实例消失"

    assert engine.state.player(0).hero == "machao", "失去不是改武将数据"
    assert engine.grant_skill(0, MASHU) is True, "再授予是一次真的状态变化"
    assert MASHU in _instances(engine.state, 0), "获得即擦掉记号 ⇒ 实例真的回来"
    assert distance(engine.state, 0, 2) == 1, "连续型效果跟着回来"
    player = engine.state.player(0)
    assert player.lost_skills == [], "记号被获得擦掉"
    assert MASHU in player.granted_skills, "那一份进获得表（武将牌上的清单仍不动）"


def test_losing_a_granted_skill_does_not_ban_the_id():
    """获得来的技能失去 ⇒ 清掉这一份、**不**写记号；再授予真的拥有（同一个 id 可以再次获得）。"""
    engine = _engine(seats=2)
    assert engine.grant_skill(0, MASHU) is True

    assert engine.lose_skill(0, MASHU) is True

    player = engine.state.player(0)
    assert player.granted_skills == [], "失去 = 清掉获得来的那一份"
    assert player.lost_skills == [], "没有改不掉的载体还提供它 ⇒ 不写记号"
    assert MASHU not in _instances(engine.state, 0)

    assert engine.grant_skill(0, MASHU) is True
    assert MASHU in _instances(engine.state, 0), "失去没有封住这个 id"


def test_the_lost_and_granted_lists_never_overlap():
    """不变量：``granted_skills ∩ lost_skills == ∅``（连续"获得 / 失去 / 再获得"之后）。"""
    engine = _engine(seats=2)
    for _ in range(2):
        assert engine.grant_skill(0, MASHU) is True
        assert engine.lose_skill(0, MASHU) is True
        player = engine.state.player(0)
        assert not set(player.granted_skills) & set(player.lost_skills)

    # 武将牌提供的技能走另一条路：失去写记号、再获得擦掉，两表同样不重叠。
    hero_engine = _engine(("machao",))
    for _ in range(2):
        assert hero_engine.lose_skill(0, MASHU) is True
        assert hero_engine.grant_skill(0, MASHU) is True
        player = hero_engine.state.player(0)
        assert not set(player.granted_skills) & set(player.lost_skills)


def test_losing_a_skill_nobody_owns_is_a_no_op():
    """没人拥有这条技能 ⇒ ``False``、不写记号、不发 delta（不再为不存在的技能记账）。"""
    engine = _engine(seats=2)

    assert engine.lose_skill(0, MASHU) is False

    player = engine.state.player(0)
    assert player.lost_skills == [], "不为不存在的技能写记号"
    assert player.granted_skills == []
    assert _deltas(engine, "skill_lose") == [], "零变化不发 delta"


def test_losing_a_suppressed_skill_still_writes_the_mark():
    """失效 ≠ 失去：被"非锁定技失效"挡住的技能仍然是他有的技能，照样能失去。

    判据落在 ``include_suppressed=True`` 的解析上——只看正常解析的话，一条失效中的武将
    技能会被当成"没人拥有"，记不下记号（失效结束它就自己回来了）。
    """
    engine = _engine(("guanyu",), seats=2)
    engine.suppress_skills(0, YIJUE)
    assert WUSHENG not in _instances(engine.state, 0), "前置：武圣此刻不产出"
    assert WUSHENG in {
        instance.skill_id
        for instance in resolve_instances(engine.state, include_suppressed=True)
        if instance.owner == 0
    }, "前置：它仍是 seat 0 有的技能"

    assert engine.lose_skill(0, WUSHENG) is True

    assert engine.state.player(0).lost_skills == [WUSHENG]
    assert WUSHENG not in {
        instance.skill_id
        for instance in resolve_instances(engine.state, include_suppressed=True)
        if instance.owner == 0
    }, "记号写在 include_suppressed=True 的解析上"


def test_losing_a_skill_prunes_its_per_instance_state():
    """失去是"来源消失"：该实例的 ``skill_state`` 键随之清掉（与装备离场同一条清理）。"""
    engine = _engine(("machao",))
    instance = next(
        item
        for item in resolve_instances(engine.state)
        if item.owner == 0 and item.skill_id == MASHU
    )
    from sgs.skills import instance_key

    key = instance_key(instance)
    engine.state.skill_state[key] = 3

    engine.lose_skill(0, MASHU)

    assert key not in engine.state.skill_state


# ---------------------------------------------------------------------------
# 只失去"以此法获得的那一份" / 化身库 / 性别势力（shan-baozuoci 票 02；左慈）
# ---------------------------------------------------------------------------

JIE_QIANXUN = "hero.jie_luxun.qianxun"
"""【谦逊】：已登记的放置类技能，用它把"可逆失去的后果链"里的武将区清理跑出来。"""


def test_a_revoked_skill_can_be_gained_again_and_runs_the_whole_cleanup():
    """只失去"以此法获得的那一份" = 从授予表移除、不写 ``lost_skills``；后果链与 lose_skill 同一段（2018 左慈口径）。"""
    engine = _engine(seats=2)
    state = engine.state
    assert engine.grant_skill(0, JIE_QIANXUN) is True, "构造：先把【谦逊】授予座位 0"
    cards = tuple(state.deck[:2])
    engine.place_on_hero_card(
        None, owner=0, skill_id=JIE_QIANXUN, holder=0, cards=state.refs(cards)
    )
    key = hero_card_zone_key(0, JIE_QIANXUN)
    assert state.hero_zone(0, key) == cards, "构造：牌在座位 0 自己的武将牌上"
    engine.add_marker(
        None, 1, name="测试·化身", source_seat=0, source_skill_id=JIE_QIANXUN, count=1
    )

    assert engine.revoke_skill(0, JIE_QIANXUN) is True

    assert state.player(0).lost_skills == [], "这一档**不写** lost_skills"
    assert JIE_QIANXUN not in _instances(state, 0), "实例消失"
    assert state.hero_zone(0, key) == (), "武将区照常清（与永久失去同一条后果链）"
    assert state.player(1).markers == (), "它产生的标记照常清"
    losses = _deltas(engine, "skill_lose")
    assert [(record.seat, record.skill_id) for record in losses] == [(0, JIE_QIANXUN)]

    assert engine.grant_skill(0, JIE_QIANXUN) is True
    assert JIE_QIANXUN in _instances(state, 0), "再获得 ⇒ 同一个技能实例回来（左慈重选同一技能）"


def test_revoking_a_skill_that_was_not_granted_is_a_no_op():
    engine = _engine(("machao",))
    assert engine.revoke_skill(0, MASHU) is False, "武将牌自带的技能不是'获得来的''"
    assert engine.state.player(0).granted_skills == []
    assert _deltas(engine, "skill_lose") == []


def test_avatar_cards_are_held_per_seat_and_released_on_clear():
    """化身库：抽到的武将牌进座位手里、抽走的真名不再可抽；清空 = 解除禁用。"""
    engine = _engine(seats=2)
    drawn = engine.draw_hero_cards(2)
    assert len(drawn) == 2
    true_names = {hero_by_id(item).true_name for item in drawn}
    assert true_names <= set(engine.state.drawn_true_names), "抽到即入禁用集合"

    assert engine.gain_avatar_cards(0, drawn) == 2
    assert tuple(engine.state.player(0).avatar_cards) == drawn
    assert engine.gain_avatar_cards(0, drawn) == 0, "同一张不会重复进库（幂等）"

    assert engine.clear_avatar_cards(0) == drawn
    assert engine.state.player(0).avatar_cards == []
    assert engine.state.drawn_true_names == (), "失去【化身】⇒ 化身牌解除禁用（回到武将牌堆）"
    assert engine.clear_avatar_cards(0) == (), "空库再清是零动作"


def test_gender_and_kingdom_can_be_changed_at_runtime():
    engine = _engine(seats=2)
    state = engine.state

    assert engine.set_gender(0, Gender.FEMALE) is True
    assert engine.set_gender(0, Gender.FEMALE) is False, "同值不是一次变化"
    assert state.player(0).gender is Gender.FEMALE

    assert engine.set_kingdom(0, Kingdom.WU) is True
    assert engine.set_kingdom(0, Kingdom.WU) is False
    assert project(state, 1).players[0].kingdom is Kingdom.WU, "势力是公开事实（投影看得见）"


# ---------------------------------------------------------------------------
# 失效：座位级谓词（锁定技不受影响、后获得的技能一并被挡）
# ---------------------------------------------------------------------------


def test_suppression_is_seat_level_and_only_covers_non_locked_skills():
    engine = _engine(("machao", "guanyu"))
    state = engine.state
    assert engine.suppress_skills(1, YIJUE) is True

    suppressed = _instances(state, 1)
    assert WUSHENG not in suppressed, "武圣（非锁定）被挡"

    # 同一座位再获得一条非锁定技 ⇒ **同样**被这一条记录挡住（不逐技能展开）。
    engine.grant_skill(1, LONGDAN)
    assert LONGDAN not in _instances(state, 1)

    # 锁定技不受"所有**非锁定**技"这条谓词影响（马术照常产出）。
    engine.grant_skill(1, MASHU)
    assert MASHU in _instances(state, 1), "谓词只覆盖非锁定技"

    records = _deltas(engine, "skill_suppress")
    assert len(records) == 1
    assert (records[0].seat, records[0].skill_id) == (1, YIJUE)
    assert records[0].suppressed is True
    assert records[0].predicate.value == "all_non_locked"
    assert records[0].scope.value == "turn"


@pytest.mark.parametrize("suppressor", [YIJUE, JIE_TIEQI])
def test_suppression_covers_hero_skills_but_not_equipment_skills(suppressor):
    """用户裁定：失效只锁武将技能；装备技能（非锁定）照常参与解析。

    两条座位级失效的施加者【义绝】/【铁骑】共用同一个 ``_skill_is_suppressed``，
    故用参数化把"两处口径一致"钉在同一个断言上。
    """
    sword = cards_of_type(PACK, "double_sword")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="guanyu", equip=(sword,)), SeatSpec()],
        deck=deck_excluding(PACK, sword),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    assert {WUSHENG, DOUBLE_SWORD} <= _instances(state, 0)

    engine.suppress_skills(0, suppressor)

    remaining = _instances(state, 0)
    assert WUSHENG not in remaining, "武将技能（【武圣】）照常失效"
    assert DOUBLE_SWORD in remaining, "装备牌带来的技能不失效"


def test_virtual_equipment_is_immune_but_non_equipment_virtual_grants_follow_the_hero_rule():
    """`VIRTUAL_GRANT` 不是"只用于虚拟装备"：测试构造也用它授予非装备技能。

    因此不能把整个来源一刀切；按**定义**是否为装备技能区分：虚拟装备免疫，
    非装备的虚拟授予仍按武将技能处理（会被失效挡住）。
    """
    virtual_state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="guanyu", virtual_equipment=(EIGHT_DIAGRAMS,)), SeatSpec()],
        deck=tuple(range(len(PACK.deck.cards))),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    virtual_engine = Engine.from_state(virtual_state, seed=7)
    virtual_engine.suppress_skills(0, YIJUE)
    assert WUSHENG not in _instances(virtual_state, 0)
    assert EIGHT_DIAGRAMS in _instances(virtual_state, 0), "虚拟装备同样不失效"

    grant_state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="guanyu", virtual_equipment=(LONGDAN,)), SeatSpec()],
        deck=tuple(range(len(PACK.deck.cards))),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    grant_engine = Engine.from_state(grant_state, seed=7)
    grant_engine.suppress_skills(0, YIJUE)
    assert LONGDAN not in _instances(grant_state, 0), (
        "非装备的虚拟授予不是装备技能，仍受失效覆盖"
    )


def test_an_unrecognized_source_is_not_suppressed_fail_closed():
    """来源判断不了 ⇒ 不失效（fail-closed），不把未知实例误锁掉。"""
    from sgs.skills import CATALOG
    from sgs.skills.catalog import SkillInstance, SkillSource, _skill_is_suppressed
    from sgs.state import SkillSuppression

    engine = _engine(("guanyu",))
    player = engine.state.player(0)
    player.suppressed_skills.append(SkillSuppression(skill_id=YIJUE))
    instance = SkillInstance(
        owner=0,
        skill_id=WUSHENG,
        source=SkillSource(kind="UNRECOGNIZED"),
        definition=CATALOG[WUSHENG],
    )

    assert _skill_is_suppressed(player, instance) is False


def test_a_relic_instance_comes_from_the_seat_relic_shelf_and_is_never_suppressed():
    """遗物 = 第 7 种来源 ``RELIC``（M7 票 09）：住**独立遗物栏**，不算武将牌上的技能。

    两条事实一次钉住：

    - ``Player.relics`` 是遗物实例的唯一载体（``source.kind is RELIC``、带 ``skill_id``、
      **不造** ``card_id``——遗物不是牌）；
    - 它**不受**「该角色所有非锁定技失效」影响。判据样本刻意选一条**非锁定**技能：
      锁定技本来就不在 ``ALL_NON_LOCKED`` 的覆盖面里，拿它当样本证不出"失效豁免"。
    """
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="guanyu"), SeatSpec()],
        deck=tuple(range(len(PACK.deck.cards))),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    # 遗物 id 用一条**不在关羽武将牌上**的真实技能 id（内容期之前没有 `relic.*` 条目；
    # 同 id 落在武将牌上时去重会留下 HERO_CARD 那一份，证不出 RELIC 这一路）。
    state.player(0).relics = [LONGDAN]
    engine = Engine.from_state(state, seed=7)
    engine.suppress_skills(0, YIJUE)

    assert WUSHENG not in _instances(state, 0), "前提：武将牌上的非锁定技确实被挡"
    assert LONGDAN in _instances(state, 0), "遗物不受技能失效影响"

    relic = next(
        instance
        for instance in resolve_instances(state)
        if instance.owner == 0 and instance.skill_id == LONGDAN
    )
    assert relic.source.kind is SkillSourceKind.RELIC
    assert relic.source.skill_id == LONGDAN
    assert relic.source.card_id is None, "遗物不是一张牌（与虚拟装备同一姿态）"


def test_a_global_skill_instance_comes_from_the_seat_shelf_and_is_never_suppressed():
    """副本全局技能 = 第 8 种来源 ``GLOBAL``（M7 票 09；v1 只做属性缩放）。

    ``Player.global_skills`` 是它的载体（本票只落接口位：v1 的缩放数值由剧本层物化进
    ``PveConfig.seats``，票 10 / 17）。同样**不受**技能失效影响——判据样本仍是非锁定技。
    """
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="guanyu"), SeatSpec()],
        deck=tuple(range(len(PACK.deck.cards))),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    state.player(0).global_skills = [LONGDAN]
    engine = Engine.from_state(state, seed=7)
    engine.suppress_skills(0, YIJUE)

    assert WUSHENG not in _instances(state, 0), "前提：武将牌上的非锁定技确实被挡"
    assert LONGDAN in _instances(state, 0), "副本全局技能不受技能失效影响"

    global_skill = next(
        instance
        for instance in resolve_instances(state)
        if instance.owner == 0 and instance.skill_id == LONGDAN
    )
    assert global_skill.source.kind is SkillSourceKind.GLOBAL


def test_the_never_suppressed_sources_are_registered_one_by_one():
    """「失效谓词逐条登记」的代码侧真源：一张显式集合，不是散落的 if 分支。

    票 09 新增的 ``RELIC`` / ``GLOBAL`` 必须**逐条**登记进来（未知来源 fail-closed 的
    副作用不能当作登记——那是"判断不了"这条兜底，不是"这一种来源的失效豁免"的声明）。
    """
    from sgs.skills.catalog import _NEVER_SUPPRESSED_SOURCES

    assert _NEVER_SUPPRESSED_SOURCES == frozenset(
        {
            SkillSourceKind.EQUIPMENT_CARD,
            SkillSourceKind.MARKER,
            SkillSourceKind.CARD_TAG,
            SkillSourceKind.RELIC,
            SkillSourceKind.GLOBAL,
            # mo-realm 票 02：魔境效果（Q16：鸷烈境①的 ALL_LOCKED 不得封掉它自己的②③）。
            SkillSourceKind.REALM,
        }
    )


def test_the_source_kind_docstring_lists_every_never_suppressed_source():
    """文档与登记名单同步：`MARKER` 曾被写成"**唯一**不受技能失效影响的来源"，票 09 改口。"""
    import inspect

    from sgs.skills.catalog import _NEVER_SUPPRESSED_SOURCES

    doc = inspect.getdoc(SkillSourceKind) or ""

    assert "唯一不受技能失效影响" not in doc, "旧句子必须改掉（RELIC / GLOBAL 同样不受）"
    for kind in _NEVER_SUPPRESSED_SOURCES:
        assert kind.name in doc, f"登记为免疫的来源 {kind.name} 必须在来源说明里写出来"


def test_suppressing_the_same_seat_twice_does_not_stack_a_second_record():
    engine = _engine()
    assert engine.suppress_skills(1, YIJUE) is True
    assert engine.suppress_skills(1, YIJUE) is False

    assert len(_deltas(engine, "skill_suppress")) == 1


def test_suppression_expires_at_the_end_of_the_turn():
    engine = _engine(("guanyu",), seats=2)
    engine.suppress_skills(1, YIJUE)
    assert WUSHENG in _instances(engine.state, 0), "被失效的是座位 1，座位 0 不受影响"

    players = [PassPlayer() for _ in engine.state.players]
    run_until(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.TURN_AFTER_END
            for record in e.records
        ),
    )

    clears = [
        record for record in _deltas(engine, "skill_suppress") if record.suppressed is False
    ]
    assert [(record.seat, record.skill_id) for record in clears] == [(1, YIJUE)]
    assert not engine.state.player(1).suppressed_skills, "作用域 = 本回合，回合末清空"


# ---------------------------------------------------------------------------
# feng-guanyu 票 05：失效的**提前**到期——"本回合内，直到有黑色牌进入弃牌堆"
# ---------------------------------------------------------------------------


def _a_card_of(state, color: Color) -> int:
    """某颜色的一张实体牌 id（只用来喂"进弃牌堆"的写点）。"""
    return next(card.card_id for card in state.cards if card.color is color)


def test_suppression_can_expire_when_a_black_card_hits_discard():
    """``UNTIL_BLACK_DISCARD``：黑牌进弃牌堆 ⇒ 下一条 ``_step`` 开头提前解除。

    监听的唯一写点是搬牌原语的 ``Zone.DISCARD`` 分支（``GameState.note_discard_suits``），
    本用例直接调它——与 ``move_card`` 走的是同一个方法，不另造一条路径。
    """
    engine = _engine(("guanyu",), seats=2)
    state = engine.state
    assert (
        engine.suppress_skills(0, YIJUE, scope=SkillSuppressionScope.UNTIL_BLACK_DISCARD)
        is True
    )
    assert WUSHENG not in _instances(state, 0), "前置：失效已生效"

    state.note_discard_suits([state.card(_a_card_of(state, Color.BLACK))])
    engine.run(
        [PassPlayer() for _ in state.players], stop_when=lambda: True
    )  # 只推进一条 _step（开头就是到期收口）

    assert not state.player(0).suppressed_skills, "黑牌入弃牌堆 ⇒ 提前解除"
    clears = [
        record
        for record in _deltas(engine, "skill_suppress")
        if record.suppressed is False
    ]
    assert [
        (record.seat, record.skill_id, record.scope.value) for record in clears
    ] == [(0, YIJUE, "until_black_discard")], "解除在记录流里看得见，且带作用域"
    assert WUSHENG in _instances(state, 0), "解除后实例重新解析"


def test_white_cards_do_not_expire_the_until_black_discard_suppression():
    """只有**黑色**牌入弃牌堆才算到期信号。"""
    engine = _engine(("guanyu",), seats=2)
    state = engine.state
    engine.suppress_skills(0, YIJUE, scope=SkillSuppressionScope.UNTIL_BLACK_DISCARD)

    state.note_discard_suits([state.card(_a_card_of(state, Color.RED))])
    engine.run([PassPlayer() for _ in state.players], stop_when=lambda: True)

    assert state.player(0).suppressed_skills, "红牌不解除"


def test_until_black_discard_suppression_still_ends_at_turn_end():
    """没有黑牌入弃牌堆时，回合末照常兜底清（"本回合"是上限）。"""
    engine = _engine(("guanyu",), seats=2)
    engine.suppress_skills(0, YIJUE, scope=SkillSuppressionScope.UNTIL_BLACK_DISCARD)

    run_until(
        engine,
        [PassPlayer() for _ in engine.state.players],
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.TURN_AFTER_END
            for record in e.records
        ),
    )

    assert not engine.state.player(0).suppressed_skills, "回合末兜底清空"


def test_existing_turn_scope_suppression_is_unchanged():
    """``scope=TURN`` 的既有载体（【义绝】/【铁骑】）不受新档影响：红 / 黑牌都不提前解除。"""
    engine = _engine(("guanyu",), seats=2)
    state = engine.state
    engine.suppress_skills(0, YIJUE)  # 缺省 = TURN

    state.note_discard_suits([state.card(_a_card_of(state, Color.BLACK))])
    engine.run([PassPlayer() for _ in state.players], stop_when=lambda: True)

    assert state.player(0).suppressed_skills, "TURN 档只认回合末"


# ---------------------------------------------------------------------------
# 工程错误：施加者 / 座位越界在写入口就炸
# ---------------------------------------------------------------------------


def test_unknown_seats_are_rejected_by_the_write_entries():
    engine = _engine()
    with pytest.raises(IndexError):
        engine.grant_skill(9, MASHU)
    with pytest.raises(IndexError):
        engine.lose_skill(9, MASHU)
    with pytest.raises(IndexError):
        engine.suppress_skills(9, YIJUE)

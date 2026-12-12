"""结算：奖励累加 / `pick k` / **Boss 顺序** / 失败阶梯与士气（M8 票 02；ADR-033）。

本文件判四件事：

1. **奖励**：全队模板奖励累加（铜钱 + 三类 ``pick k`` 次数）再 + 房间 ``extra_reward``；
   ``pick k`` 各轮的候选数、池不足有几张给几张、池空折 3 铜钱、满包照常弹（折稀有度价）
   且可放弃；
2. **Boss 顺序**：先失去本场 4 条出战技能（从 run 彻底删、池里仍在）→ 两次三选一 →
   1 件遗物（无货折 10）→ 15 铜钱 → 再追加 ``extra_reward``。顺序**用事件序列断言**，
   不用"最终状态相等"糊过去；"失去"那一段数据关不掉；
3. **失败阶梯**（M8 换掉 M7 的两档）：Boss 败 ⇒ ``boss_loss`` 整轮结束；其余（剧情 / 精英 /
   意外战斗）⇒ 关节点 → 扣 ``min(20, coins // 2)`` → 士气 -2（精英 -3）→ 士气 ≤0 追加
   ``morale_loss``。**顺序固定**，事件序列逐条断言；
4. **士气**：胜利 +1（夹到 ``morale_cap``）；事件 ``morale`` / ``morale_max`` 改当前值与上限
   （上限提高时当前值同步 +delta），事件把士气打到 0 同样终局。

结算**不再取随机**：候选与 Boss 的遗物在进入节点时就物化了（票 04 §0 纪律 2），所以另有
一条"把同一份 ``pending`` 装进另一个 seed 的 run，结算逐事件相同"的断言——它把"节点内
不再抽签"变成可执行的判据。
"""

from __future__ import annotations

from typing import Any

import pytest

from sgs.data import (
    RELIC_PRICE,
    RARITY_PRICES,
    EventOption,
    CoinsEffect,
    GrantSkillEffect,
    Kingdom,
    Rarity,
    Reward,
    RoomKind,
    ScriptLibrary,
    SetFlagsEffect,
    StartBattleEffect,
    TagRule,
    TagTrigger,
    SkillValue,
    SkillValueTable,
    learning_pool,
)
from sgs.script import (
    EMPTY_POOL_COINS,
    REWARD_OPTION_COUNT,
    BattleSpec,
    CoinsGained,
    CoinsLost,
    ConvertSpec,
    FlagsSet,
    LoseEquipped,
    NodeClosed,
    NodeStatus,
    PickSpec,
    PickOffered,
    RelicOffered,
    RelicsGained,
    RevealedSpec,
    RunEnded,
    ScriptError,
    SettleOrder,
    SkillsGained,
    TroopChanged,
    UnknownSpec,
    accumulate,
    buy_shop_item,
    clean_pool,
    draw_candidates,
    enter_node,
    equipped_skills,
    held_skills,
    progress_key,
    relic_stream,
    round_sizes,
    tag_stream,
    settle_node,
    uniform_sample,
)
from sgs.script.rewards import convert_coin_range, convert_pool, convert_target
from sgs.script.settle import SkillsConverted
from sgs.script.state import Backpack, ConvertSpec, Pending, ShopSpec, Troop

from support.script_mode import (
    LAYER_ID,
    RELIC_X,
    RELIC_Y,
    SEED,
    SKILL_A,
    SKILL_B,
    SKILL_C,
    SKILL_D,
    SKILL_E,
    SKILL_G,
    SKILL_H,
    SAVE_LAYER_ID,
    SAVE_SCRIPT_ID,
    backpack,
    completed,
    library,
    other_hero_skill_ids,
    run_state,
    save_library,
    value_table,
)

ENTRY_KEY = progress_key(LAYER_ID, "entry")
"""主线入口（剧情战斗）的进度键。"""

VILLAGE_ROOM_KEY = progress_key(LAYER_ID, "unknown_village")
"""只揭晓村庄的入口节点：事件语义用它，才不必依赖"抽到哪条事件"。"""

PLAYED = completed(LAYER_ID, "entry")
"""让 col 1 的节点可进：入口已结算。"""


def _library():
    return library()


def _table():
    return value_table()


def _elite_library() -> ScriptLibrary:
    """把 ``room.draw`` 换成同一场战斗的 **精英房**：节点 / 大节不变，只改失败阶梯读的种类。

    精英房的**进入**编译（``compile.materialise_spec`` 仍只把 story / battle 认成战斗）
    不归本票管；这里复用同一份 ``pending``，只让结算时认到 ``kind = elite``。
    """
    lib = _library()
    rooms = tuple(
        room.model_copy(update={"kind": RoomKind.ELITE})
        if room.id == "room.draw"
        else room
        for room in lib.rooms
    )
    return lib.model_copy(update={"rooms": rooms})


def _event_library(
    *effects: dict[str, Any], requires: dict[str, Any] | None = None
) -> ScriptLibrary:
    """把 ``ev.village`` 的选项换成只带给定效果（与可选条件）的**单选项**。

    其余表照旧；进入 ``unknown_village`` 时仍然抽到 ``ev.village``（``ep.village`` 只有它），
    因此这里只改"事件内容"，不碰房间 / 大节 / 抽取路径。``requires`` 直接按
    :class:`Requirement` 的 JSON 键给（M8 票 14 的四个下限用同一套键）。
    """
    lib = _library()
    option = EventOption.model_validate(
        {"text": "士气", "requires": requires or {}, "effects": list(effects)}
    )
    event = next(item for item in lib.events if item.id == "ev.village").model_copy(
        update={"options": (option,)}
    )
    events = tuple(event if item.id == "ev.village" else item for item in lib.events)
    return lib.model_copy(update={"events": events})


def _enter(node_id: str, *, table=None, library=None, **overrides):
    return enter_node(
        run=run_state(**overrides),
        library=_library() if library is None else library,
        node_id=node_id,
        value_table=_table() if table is None else table,
    )


def _spec(run):
    assert run.pending is not None
    return run.pending.spec


def _settle(run, *, table=None, library=None, **order):
    return settle_node(
        run=run,
        library=_library() if library is None else library,
        value_table=_table() if table is None else table,
        order=SettleOrder(**order),
    )


def _kinds(result) -> list[str]:
    return [event.kind for event in result.events]


def _first_picks(spec) -> tuple[str | None, ...]:
    """每轮取第一张候选（``None`` = 该轮没有候选）。"""
    return tuple((round_[0] if round_ else None) for round_ in spec.rewards)


# ---------------------------------------------------------------------------
# 一、奖励累加：铜钱 + 三类 pick 次数 + extra_reward
# ---------------------------------------------------------------------------


def test_a_victory_accumulates_every_enemy_reward_and_the_extra_reward() -> None:
    """两条敌人奖励（2 + 3 铜钱、``pick3: 1``）+ 房间 ``extra_reward``（4 铜钱、``pick2: 1``）。

    队友模板的 9 铜钱**不计**：累加的是敌方模板（战利品），不是全桌的模板。
    """
    entered = _enter("entry")
    spec = _spec(entered)
    assert [len(round_) for round_ in spec.rewards] == [3, 2], (
        "轮次 = 渠帅的 pick3 → 3 张 + extra 的 pick2 → 2 张"
    )

    result = _settle(entered, picks=_first_picks(spec))

    assert result.run is not None and result.outcome == "continue"
    assert result.run.coins == 2 + 3 + 4, "两条敌人 + extra；队友模板的 9 不算"
    assert _kinds(result) == ["coins", "pick", "coins", "pick", "morale"], (
        "先累加模板铜钱 → 它的 k 选 1 轮次 → extra 的铜钱 → extra 的轮次 → 胜利士气 +1"
    )
    assert [event.amount for event in result.events if isinstance(event, CoinsGained)] == [5, 4]
    assert [event.round for event in result.events if isinstance(event, PickOffered)] == [0, 1]


def test_accumulate_adds_the_coins_and_all_three_pick_counts() -> None:
    """`pick k` 的**三项**都逐项相加，轮次顺序小的在前（票 03 §4 的字段语义）。"""
    packed = accumulate(
        Reward(coins=2, pick1=1),
        Reward(coins=3, pick2=2, pick3=1),
        Reward(coins=4, pick1=1),
    )

    assert packed == Reward(coins=9, pick1=2, pick2=2, pick3=1)
    assert round_sizes(packed) == (1, 1, 2, 2, 3), "pick1 → pick2 → pick3，各自重复其次数"
    assert accumulate() == Reward()


def test_the_chosen_skill_lands_in_the_first_empty_slot() -> None:
    """选中的技能进背包的**第一个空格**（= 出战槽优先，票 02 §2）。"""
    entered = _enter("entry", backpack=backpack(SKILL_G))
    spec = _spec(entered)
    first = spec.rewards[0][0]

    result = _settle(entered, picks=(first, None))

    assert result.run is not None
    assert result.run.backpack.slots[1] == first
    pick = next(event for event in result.events if isinstance(event, PickOffered))
    assert (pick.chosen, pick.coins) == (first, 0)


def test_a_victory_completes_the_node_sets_its_flags_and_clears_pending() -> None:
    """节点结算 = 一次落：``node_status`` / 房间标签 / ``pending`` 清空（票 04 §2）。"""
    entered = _enter("unknown_village")
    result = _settle(entered, option=0)

    assert result.run is not None
    assert result.run.node_status[VILLAGE_ROOM_KEY] is NodeStatus.COMPLETED
    assert result.run.pending is None
    assert "flag.event_done" in result.run.flags, "房间 on_clear.set_flags"
    assert any(
        isinstance(event, FlagsSet) and "flag.event_done" in event.flags
        for event in result.events
    )


def test_two_pick_rounds_offer_distinct_skills_and_never_repeat_across_rounds() -> None:
    spec = _spec(_enter("entry"))
    offered = [skill for round_ in spec.rewards for skill in round_]

    assert all(len(set(round_)) == len(round_) for round_ in spec.rewards)
    assert len(set(offered)) == len(offered)


def test_pick_k_offers_that_many_candidates_until_the_pool_runs_out() -> None:
    """池不足有几张给几张：只剩三张的小池里，第二轮（pick2）空。"""
    full = value_table()
    small = full.model_copy(
        update={
            "skills": {
                SKILL_A: full.skills[SKILL_A],
                SKILL_B: full.skills[SKILL_B],
                SKILL_C: full.skills[SKILL_C],
            }
        }
    )

    entered = enter_node(
        run=run_state(), library=_library(), node_id="entry", value_table=small
    )
    spec = _spec(entered)
    assert [len(round_) for round_ in spec.rewards] == [3, 0], (
        "池里 3 张：第一轮（pick3）给满 3 张，第二轮（extra 的 pick2）空"
    )

    result = _settle(entered, table=small, picks=(spec.rewards[0][0], None))

    empty = [
        event for event in result.events if isinstance(event, PickOffered) and event.round == 1
    ]
    assert empty and empty[0].candidates == ()
    assert empty[0].coins == RARITY_PRICES[Rarity.COMMON] == 3, "池空折 3 铜钱"
    assert result.run is not None
    assert result.run.coins == 5 + 4 + 3, "模板 5 + extra 4 + 空轮 3"


def test_an_empty_learning_pool_pays_three_coins_for_every_round() -> None:
    """学习池空 ⇒ 每一轮都折 3 铜钱（票 02 §3：按普通档价）。"""
    full = value_table()
    disabled = full.model_copy(
        update={
            "skills": {
                skill_id: value.model_copy(update={"enabled": False})
                for skill_id, value in full.skills.items()
            }
        }
    )

    entered = enter_node(
        run=run_state(), library=_library(), node_id="entry", value_table=disabled
    )
    spec = _spec(entered)
    assert spec.rewards == ((), ()), "池空 ⇒ 两轮都没有候选（不是少一轮）"

    result = _settle(entered, table=disabled)

    assert [event.coins for event in result.events if isinstance(event, PickOffered)] == [3, 3]
    assert result.run is not None
    assert result.run.coins == 5 + 4 + 3 + 3


def test_a_full_backpack_keeps_offering_and_converts_the_pick_to_coins() -> None:
    """满包照常弹：选中的那张折成它的稀有度价，背包一格不动。"""
    full = other_hero_skill_ids()
    entered = _enter("entry", backpack=backpack(*full))
    spec = _spec(entered)
    chosen = spec.rewards[0][0]

    result = _settle(entered, picks=(chosen, None))

    pick = next(event for event in result.events if isinstance(event, PickOffered))
    expected = RARITY_PRICES[_table().skills[chosen].rarity]
    assert (pick.chosen, pick.coins) == (chosen, expected)
    assert result.run is not None
    assert result.run.backpack.slots == backpack(*full).slots, "背包一格不动"
    assert result.run.coins == 5 + 4 + expected


def test_a_full_backpack_pick_may_still_be_abandoned() -> None:
    """满包也**可放弃**：放弃 = 不折铜钱、不进包。"""
    entered = _enter("entry", backpack=backpack(*other_hero_skill_ids()))

    result = _settle(entered, picks=(None, None))

    picks = [event for event in result.events if isinstance(event, PickOffered)]
    assert [(event.chosen, event.coins) for event in picks] == [(None, 0), (None, 0)]
    assert result.run is not None
    assert result.run.coins == 5 + 4, "放弃不折价"


def test_a_choice_that_was_never_offered_is_refused() -> None:
    entered = _enter("entry")

    with pytest.raises(ScriptError) as caught:
        _settle(entered, picks=(SKILL_A,))

    assert caught.value.rule_id == "script.settle.pick_not_offered"


def test_more_choices_than_rounds_is_refused() -> None:
    entered = _enter("entry")

    with pytest.raises(ScriptError) as caught:
        _settle(entered, picks=(SKILL_A, SKILL_B, SKILL_C))

    assert caught.value.rule_id == "script.settle.too_many_picks"


def test_missing_choices_are_treated_as_abandoned() -> None:
    """短于轮次数的选择按"放弃"补齐：结算不因为少传一个 null 就拒。"""
    entered = _enter("entry")
    spec = _spec(entered)

    result = _settle(entered, picks=(spec.rewards[0][0],))

    picks = [event for event in result.events if isinstance(event, PickOffered)]
    assert [(event.chosen is None, event.coins) for event in picks] == [(False, 0), (True, 0)]


# ---------------------------------------------------------------------------
# 二、Boss 顺序：先失去 → 两次三选一 → 遗物 → 15 铜钱 → extra
# ---------------------------------------------------------------------------


def _boss_run(**overrides):
    return _enter("boss", node_status=completed(LAYER_ID, "late"), **overrides)


def test_the_boss_settles_in_the_pinned_order() -> None:
    """**事件序列**钉死顺序：失去 → 三选一 ×2 → 遗物 → 15 铜钱 → extra 铜钱 → extra 轮次。"""
    carried = other_hero_skill_ids(2)
    entered = _boss_run(backpack=backpack(*carried))
    spec = _spec(entered)
    assert [len(round_) for round_ in spec.rewards] == [3, 3, 1], (
        "两次固定的三选一 + extra 的 pick1（池里 7 条全空着）"
    )

    result = _settle(entered, picks=_first_picks(spec))
    kinds = _kinds(result)

    assert kinds == [
        "lose_equipped",
        "pick",
        "pick",
        "relic",
        "coins",
        "coins",
        "pick",
        "morale",
    ], "Boss 的固定顺序（票 02 §8）+ extra_reward 追加在最后 + 胜利士气 +1"
    assert isinstance(result.events[0], LoseEquipped)
    assert result.events[0].skills == carried, "先失去本场的出战技能"
    assert [event.chosen is not None for event in result.events[1:3]] == [True, True]
    relic = result.events[3]
    assert isinstance(relic, RelicOffered) and relic.relic is not None
    assert result.events[4].amount == 15 and result.events[4].reason == "boss"
    assert result.events[5].amount == 6 and result.events[5].reason == "extra"
    assert result.events[6].round == 2, "extra 的 pick1 是第 2 轮"


def test_the_boss_takes_away_the_four_equipped_skills_and_keeps_them_in_the_pool() -> None:
    """失去那一步：从 run **彻底删**（4 个出战槽清空），但池里仍在（以后还能再抽到）。"""
    entered = _boss_run(backpack=backpack(SKILL_A, SKILL_B, SKILL_C, SKILL_D))
    before = learning_pool(value_table(), backpack=held_skills(entered.backpack))

    result = _settle(entered, picks=())
    assert result.run is not None
    lost = result.events[0]
    assert isinstance(lost, LoseEquipped)
    assert lost.skills == (SKILL_A, SKILL_B, SKILL_C, SKILL_D)
    assert equipped_skills(result.run.backpack) == (), "出战槽清空"

    after = learning_pool(value_table(), backpack=held_skills(result.run.backpack))
    assert set(lost.skills) <= set(after), "失去的技能回到学习池（池里仍在）"
    assert set(lost.skills) & set(before) == set(), "前置：失去之前它们不在池里"


def test_the_lose_equipped_step_cannot_be_switched_off_by_data() -> None:
    """数据一分钱不给、身上也没有出战技能 ⇒ 第一步仍是**失去**（规则段，数据关不掉）。

    走 ``plainboss`` 剧本：它唯一的房间不带 ``extra_reward``、也不带模板奖励。
    """
    entered = enter_node(
        run=run_state(script_id="plainboss"),
        library=_library(),
        node_id="entry",
        value_table=_table(),
    )
    played = settle_node(
        run=entered, library=_library(), value_table=_table(), order=SettleOrder()
    )
    assert played.run is not None
    boss = enter_node(
        run=played.run, library=_library(), node_id="boss", value_table=_table()
    )

    settled = settle_node(
        run=boss, library=_library(), value_table=_table(), order=SettleOrder()
    )

    assert _kinds(settled)[:5] == ["lose_equipped", "pick", "pick", "relic", "coins"]
    assert isinstance(settled.events[0], LoseEquipped)
    assert settled.events[0].skills == (), "没有出战技能也要有这一步（数据关不掉）"
    assert settled.events[4].amount == 15
    assert settled.outcome == "cleared", "Boss 是最后一节的出口 ⇒ 通关"
    assert _kinds(settled)[-1] == "run_ended"
    assert settled.events[-1].reason == "cleared"


def test_a_boss_room_with_no_relic_left_folds_it_into_ten_coins() -> None:
    """遗物无货 ⇒ 折 10 铜钱（票 02 §8）；它仍是遗物那一步，不变成惩罚。"""
    table = value_table().model_copy(update={"relics": {}})
    entered = _boss_run(table=table, backpack=backpack(*other_hero_skill_ids(1)))
    spec = _spec(entered)
    assert spec.boss_relic is None

    result = _settle(entered, table=table, picks=_first_picks(spec))

    relic = next(event for event in result.events if isinstance(event, RelicOffered))
    assert (relic.relic, relic.coins) == (None, RELIC_PRICE)
    assert result.run is not None
    assert result.run.relics == (), "没有遗物进栏"
    assert result.run.coins == 15 + RELIC_PRICE + 6, "Boss 15 + 折 10 + extra 6"


def test_the_boss_hands_over_its_relic_before_the_fifteen_coins() -> None:
    entered = _boss_run(backpack=backpack(SKILL_A))
    spec = _spec(entered)
    assert spec.boss_relic is not None

    result = _settle(entered, picks=_first_picks(spec))

    relic = next(event for event in result.events if isinstance(event, RelicOffered))
    assert relic.relic == spec.boss_relic
    assert result.run is not None
    assert result.run.relics == (spec.boss_relic,)
    assert _kinds(result).index("relic") < _kinds(result).index("coins")
    assert [event.amount for event in result.events if isinstance(event, CoinsGained)] == [15, 6]


def test_the_boss_battle_does_not_accumulate_template_rewards() -> None:
    """Boss 战不另给标准奖励（票 02 §8）：模板的 5 铜钱不进账，只有 15 + extra 6。"""
    entered = _boss_run(backpack=backpack(*other_hero_skill_ids(1)))

    result = _settle(entered, picks=(None, None, None))

    assert result.run is not None
    assert result.run.coins == 15 + 6


# ---------------------------------------------------------------------------
# 三、失败阶梯：剧情 / 精英 / 意外战斗 / Boss（M8 票 02 / ADR-033）
# ---------------------------------------------------------------------------


def test_a_story_defeat_closes_the_node_and_costs_twenty_coins_at_most() -> None:
    """剧情战败不再整轮结束：关节点 → 扣封顶 20 → 士气 -2 → 继续（M8 换掉 M7 的硬墙）。"""
    entered = _enter("entry", coins=100)

    result = _settle(entered, won=False)

    assert result.outcome == "continue"
    assert result.run is not None
    assert result.run.node_status[ENTRY_KEY] is NodeStatus.CLOSED
    assert result.run.pending is None
    assert result.run.coins == 80, "扣 min(20, 100 // 2) = 20（封顶，不是 50）"
    assert result.run.morale == 1, "3 - 2（剧情战不按精英算）"
    assert _kinds(result) == ["node_closed", "coins_lost", "morale"], (
        "顺序固定：关节点 → 扣钱 → 扣士气"
    )
    assert isinstance(result.events[0], NodeClosed)
    assert isinstance(result.events[1], CoinsLost) and result.events[1].amount == 20
    assert (result.events[2].amount, result.events[2].reason) == (-2, "defeat")


def test_an_elite_defeat_costs_three_morale_and_ends_the_run_at_zero() -> None:
    """精英战败：士气 -3（不是 -2）；3 → 0 ⇒ 追加 ``morale_loss``、``run is None``。"""
    entered = _enter("draw", node_status=PLAYED)

    result = settle_node(
        run=entered,
        library=_elite_library(),
        value_table=_table(),
        order=SettleOrder(won=False),
    )

    assert result.outcome == "failed" and result.run is None
    assert _kinds(result) == ["node_closed", "morale", "run_ended"]
    assert (result.events[1].amount, result.events[1].reason) == (-3, "elite_defeat")
    assert isinstance(result.events[2], RunEnded)
    assert result.events[2].reason == "morale_loss"


def test_a_boss_defeat_ends_the_run() -> None:
    """``is_boss`` ⇒ 只追加 ``boss_loss``：Boss 败不扣钱也不扣士气（失败阶梯的第一档）。"""
    entered = _boss_run(backpack=backpack(SKILL_A))

    result = _settle(entered, won=False)

    assert result.outcome == "failed" and result.run is None
    assert _kinds(result) == ["run_ended"]
    assert result.events[0].reason == "boss_loss"


def test_an_unexpected_battle_defeat_closes_the_node_and_costs_two_morale() -> None:
    """意外战败：节点 ``closed``、整轮继续、扣 min(20, coins//2)、士气 -2、不发奖。"""
    entered = _enter("draw", node_status=PLAYED, coins=7)

    result = _settle(entered, won=False)

    assert result.outcome == "continue"
    assert result.run is not None
    assert result.run.node_status[progress_key(LAYER_ID, "draw")] is NodeStatus.CLOSED
    assert result.run.coins == 7 - 7 // 2 == 4, "失去一半（向下取整）⇒ 7 - 3 = 4"
    assert result.run.morale == 1, "3 - 2"
    assert result.run.pending is None
    assert _kinds(result) == ["node_closed", "coins_lost", "morale"]
    assert isinstance(result.events[0], NodeClosed)
    assert isinstance(result.events[1], CoinsLost) and result.events[1].amount == 7 // 2
    assert (result.events[2].amount, result.events[2].reason) == (-2, "defeat")


def test_a_battle_defeat_that_drops_morale_to_zero_ends_the_run() -> None:
    """普通战败也会终局：士气 2 - 2 = 0 ⇒ ``morale_loss``（不是只有精英能终结一轮）。"""
    entered = _enter("draw", node_status=PLAYED, morale=2)

    result = _settle(entered, won=False)

    assert result.outcome == "failed" and result.run is None
    assert _kinds(result) == ["node_closed", "morale", "run_ended"]
    assert (result.events[1].amount, result.events[1].reason) == (-2, "defeat")
    assert isinstance(result.events[2], RunEnded) and result.events[2].reason == "morale_loss"


def test_an_unexpected_battle_defeat_gives_no_rewards() -> None:
    """战败不发奖：没有 pick / 没有铜钱收入 / 背包一格不动 / 0 铜钱不发扣钱事件。"""
    entered = _enter("draw", node_status=PLAYED, coins=0)
    before = entered.backpack

    result = _settle(entered, won=False)

    assert result.run is not None
    assert result.run.backpack == before
    assert not any(
        isinstance(event, (PickOffered, CoinsGained, SkillsGained)) for event in result.events
    )
    assert [event.kind for event in result.events] == ["node_closed", "morale"]


def test_picks_on_a_defeat_are_refused() -> None:
    entered = _enter("entry")

    with pytest.raises(ScriptError) as caught:
        _settle(entered, won=False, picks=(SKILL_A,))

    assert caught.value.rule_id == "script.settle.picks_on_defeat"


# ---------------------------------------------------------------------------
# 四、士气：胜利 +1
# ---------------------------------------------------------------------------


def test_a_victory_raises_morale_by_one() -> None:
    """胜 +1（M8 spec §5）：2 → 3，并落一条 ``MoraleChanged(reason="victory")``。"""
    entered = _enter("entry", morale=2)
    spec = _spec(entered)

    result = _settle(entered, picks=_first_picks(spec))

    assert result.run is not None
    assert result.run.morale == 3
    changed = [event for event in result.events if event.kind == "morale"]
    assert len(changed) == 1
    assert (changed[0].amount, changed[0].reason) == (1, "victory")
    assert result.events[-1].kind == "morale", "士气在奖励之后、节点完成之前落"


def test_a_victory_at_the_cap_does_not_raise_morale() -> None:
    """到上限不再涨：4/4 的胜利不落 ``MoraleChanged``（0 变化不发事件）。"""
    entered = _enter("entry", morale=4, morale_cap=4)
    spec = _spec(entered)

    result = _settle(entered, picks=_first_picks(spec))

    assert result.run is not None
    assert result.run.morale == 4
    assert not [event for event in result.events if event.kind == "morale"]


# ---------------------------------------------------------------------------
# 五、事件 / 商店 / 问号房的结算
# ---------------------------------------------------------------------------


def _village():
    return _enter("unknown_village")


def test_an_event_option_applies_its_effects() -> None:
    result = _settle(_village(), option=0)

    assert result.run is not None
    assert result.run.coins == 2, "ev.village 的第一个选项收下 2 铜钱"
    assert _kinds(result)[0] == "coins"


def test_a_locked_event_option_is_refused() -> None:
    """选项的 ``requires`` 与边共用同一套标签条件（票 03 §2）：不满足 ⇒ 拒。"""
    with pytest.raises(ScriptError) as caught:
        _settle(_village(), option=1)

    assert caught.value.rule_id == "script.settle.event_option_locked"


def test_an_event_option_requiring_three_skills_is_refused_with_two() -> None:
    """M8 票 14 / spec §4 + §6：``skills_min: 3`` 在背包 2 条时**不可选**。

    结算侧从"只读 flags"改成读整个 ``RunState``：背包条数不满足时与灰显读同一条判据，
    ``rule_id`` 稳定、``reason`` 写明缺几条。
    """
    lib = _event_library({"kind": "coins", "amount": 5}, requires={"skills_min": 3})
    entered = _enter("unknown_village", library=lib, backpack=backpack(SKILL_A, SKILL_B))

    with pytest.raises(ScriptError) as caught:
        _settle(entered, library=lib, option=0)

    assert caught.value.rule_id == "script.settle.event_option_locked"
    assert "缺 1 条技能" in caught.value.reason, caught.value.reason


def test_an_event_option_requiring_three_skills_is_allowed_with_three() -> None:
    """``skills_min: 3`` 在背包 3 条时可选：条件成立 ⇒ 效果照常落地（不是永远锁死）。

    出战槽也计入（``held_skills`` 的口径）：``backpack()`` 的前 4 格就是出战槽。
    """
    lib = _event_library({"kind": "coins", "amount": 5}, requires={"skills_min": 3})
    entered = _enter(
        "unknown_village",
        library=lib,
        backpack=backpack(SKILL_A, SKILL_B, SKILL_C),
    )

    result = _settle(entered, library=lib, option=0)

    assert result.run is not None and result.run.coins == 5


def test_a_coins_min_option_reports_the_shortfall_and_allows_the_floor() -> None:
    """``coins_min``：2 枚时缺 3 枚；刚好 5 枚时可选（正反同一条判据）。"""
    lib = _event_library({"kind": "coins", "amount": 5}, requires={"coins_min": 5})

    with pytest.raises(ScriptError) as caught:
        _settle(_enter("unknown_village", library=lib, coins=2), library=lib, option=0)

    assert caught.value.rule_id == "script.settle.event_option_locked"
    assert "缺 3 枚铜钱" in caught.value.reason, caught.value.reason

    result = _settle(
        _enter("unknown_village", library=lib, coins=5), library=lib, option=0
    )
    assert result.run is not None and result.run.coins == 10, "5 收下再 +5"


def test_a_morale_min_option_reports_the_shortfall_and_allows_the_floor() -> None:
    """``morale_min``：士气 2 时缺 1 点；士气 3 时可选（正反同一条判据）。"""
    lib = _event_library({"kind": "coins", "amount": 1}, requires={"morale_min": 3})

    with pytest.raises(ScriptError) as caught:
        _settle(_enter("unknown_village", library=lib, morale=2), library=lib, option=0)

    assert caught.value.rule_id == "script.settle.event_option_locked"
    assert "缺 1 点士气" in caught.value.reason, caught.value.reason

    result = _settle(
        _enter("unknown_village", library=lib, morale=3), library=lib, option=0
    )
    assert result.run is not None and result.run.coins == 1


def test_a_troop_min_option_reports_the_shortfall_and_allows_the_floor() -> None:
    """``troop_min``：没有兵时缺 1 名；有一个兵时可选（正反同一条判据）。"""
    lib = _event_library({"kind": "coins", "amount": 1}, requires={"troop_min": 1})

    with pytest.raises(ScriptError) as caught:
        _settle(_enter("unknown_village", library=lib), library=lib, option=0)

    assert caught.value.rule_id == "script.settle.event_option_locked"
    assert "缺 1 名兵" in caught.value.reason, caught.value.reason

    result = _settle(
        _enter("unknown_village", library=lib, troop=Troop()), library=lib, option=0
    )
    assert result.run is not None and result.run.coins == 1


def test_an_event_option_may_grant_a_relic_skill_and_flags() -> None:
    """解锁条件成立时，第二个选项同时给标签 / 技能 / 遗物（事件是三者唯一的组合点）。"""
    entered = _enter(
        "unknown_village", flags=("flag.event_done",), coins=0
    )

    result = _settle(entered, option=1)

    assert result.run is not None
    assert "flag.helped" in result.run.flags
    assert SKILL_B in held_skills(result.run.backpack)
    assert result.run.relics == (RELIC_Y,)
    assert any(isinstance(event, RelicsGained) for event in result.events)
    assert any(isinstance(event, SkillsGained) for event in result.events)


def test_an_event_raises_morale_within_the_cap() -> None:
    """事件效果 ``morale{delta}``：1 + 2 = 3，落 ``MoraleChanged(reason="event")``。"""
    lib = _event_library({"kind": "morale", "delta": 2})
    entered = _enter("unknown_village", library=lib, morale=1)

    result = _settle(entered, library=lib, option=0)

    assert result.run is not None and result.run.morale == 3
    assert (result.events[0].amount, result.events[0].reason) == (2, "event")


def test_an_event_morale_gain_is_clamped_to_the_cap() -> None:
    """事件加士气也夹到上限：3 + 5 ⇒ 4（``amount`` 报实际 +1）。"""
    lib = _event_library({"kind": "morale", "delta": 5})
    entered = _enter("unknown_village", library=lib, morale=3)

    result = _settle(entered, library=lib, option=0)

    assert result.run is not None and result.run.morale == 4
    assert result.events[0].amount == 1


def test_raising_the_morale_cap_also_raises_the_current_morale() -> None:
    """``morale_max{+1}``：上限 5，当前值**同步 +1**（4/4 ⇒ 5/5，Q19/20）。"""
    lib = _event_library({"kind": "morale_max", "delta": 1})
    entered = _enter("unknown_village", library=lib, morale=4, morale_cap=4)

    result = _settle(entered, library=lib, option=0)

    assert result.run is not None
    assert (result.run.morale_cap, result.run.morale) == (5, 5)
    assert (result.events[0].amount, result.events[0].reason) == (1, "event")


def test_lowering_the_morale_cap_clamps_the_current_morale() -> None:
    """``morale_max{-1}``：上限降到 3，当前值 4 ⇒ 3（减少上限时也夹）。"""
    lib = _event_library({"kind": "morale_max", "delta": -1})
    entered = _enter("unknown_village", library=lib, morale=4, morale_cap=4)

    result = _settle(entered, library=lib, option=0)

    assert result.run is not None
    assert (result.run.morale_cap, result.run.morale) == (3, 3)
    assert (result.events[0].amount, result.events[0].reason) == (-1, "event")


def test_an_event_that_drops_morale_to_zero_ends_the_run() -> None:
    """事件的士气也受"归零即终局"约束：3 - 3 ⇒ ``morale_loss``、``run is None``。"""
    lib = _event_library({"kind": "morale", "delta": -3})
    entered = _enter("unknown_village", library=lib)

    result = _settle(entered, library=lib, option=0)

    assert result.outcome == "failed" and result.run is None
    assert [event.kind for event in result.events] == ["morale", "run_ended"]
    assert result.events[0].amount == -3
    assert isinstance(result.events[1], RunEnded)
    assert result.events[1].reason == "morale_loss"


def test_an_event_option_that_costs_more_than_the_purse_is_refused() -> None:
    """事件花费超过身上铜钱 ⇒ 可读错误（``RunState.coins`` 不允许为负）。"""
    with pytest.raises(ScriptError) as caught:
        _settle(_village(), option=2)

    assert caught.value.rule_id == "script.settle.not_enough_coins"


def test_an_event_option_out_of_range_is_refused() -> None:
    with pytest.raises(ScriptError) as caught:
        _settle(_village(), option=9)

    assert caught.value.rule_id == "script.settle.event_option_out_of_range"


def test_an_event_node_must_be_settled_with_a_choice() -> None:
    with pytest.raises(ScriptError) as caught:
        _settle(_village())

    assert caught.value.rule_id == "script.settle.event_option_required"


def test_a_shop_purchase_costs_its_price() -> None:
    """买技能付稀有度价、买遗物付 10；买到的进包 / 进栏（票 02 §4、§6）。"""
    entered = _enter("shop", node_status=PLAYED, coins=40)
    spec = _spec(entered)
    skill = spec.stock.skills[0]
    relic = spec.stock.relics[0]
    price = RARITY_PRICES[value_table().skills[skill].rarity]

    result = _settle(entered, purchases=(skill, relic))

    assert result.run is not None
    assert result.run.coins == 40 - price - RELIC_PRICE
    assert skill in held_skills(result.run.backpack)
    assert result.run.relics == (relic,)
    assert any(isinstance(event, SkillsGained) for event in result.events)
    assert any(isinstance(event, RelicsGained) for event in result.events)
    assert [event.amount for event in result.events if isinstance(event, CoinsLost)] == [
        price,
        RELIC_PRICE,
    ]


def test_a_shop_refuses_what_it_does_not_stock_or_the_purse_cannot_afford() -> None:
    entered = _enter("shop", node_status=PLAYED, coins=0)
    spec = _spec(entered)

    with pytest.raises(ScriptError) as caught:
        _settle(entered, purchases=("hero.nobody.no_such_skill",))
    assert caught.value.rule_id == "script.settle.not_in_stock"

    with pytest.raises(ScriptError) as caught:
        _settle(entered, purchases=(spec.stock.skills[0],))
    assert caught.value.rule_id == "script.settle.not_enough_coins"


def test_a_shop_refuses_a_skill_already_owned_or_a_full_backpack() -> None:
    """两条护栏（票 02 §5）：满包置灰、不卖已拥有——挡的是"到了结算才发现"的旧档。"""
    entered = _enter("shop", node_status=PLAYED, coins=99)
    stock = _spec(entered).stock
    stale = entered.model_copy(
        update={"backpack": backpack(stock.skills[0])}
    )

    with pytest.raises(ScriptError) as caught:
        _settle(stale, purchases=(stock.skills[0],))
    assert caught.value.rule_id == "script.settle.already_owned"

    full = entered.model_copy(
        update={"backpack": backpack(*other_hero_skill_ids())}
    )
    with pytest.raises(ScriptError) as caught:
        _settle(full, purchases=(stock.skills[0],))
    assert caught.value.rule_id == "script.settle.backpack_full"


def test_a_shop_item_can_be_bought_alone_without_finishing_the_node() -> None:
    """剧本商店票 01：点一下立刻买——扣钱 / 入包，但节点**仍是 pending**。

    与 ``_settle(purchases=...)`` 的差别就在收尾：那条会 ``_finish``（节点 completed），
    这条只写铜钱 / 背包 / 遗物；「收摊离开」才走空清单的结算。
    """
    entered = _enter("shop", node_status=PLAYED, coins=40)
    stock = _spec(entered).stock
    skill = stock.skills[0]
    price = RARITY_PRICES[value_table().skills[skill].rarity]

    bought = buy_shop_item(run=entered, value_table=_table(), item=skill)

    assert bought.run is not entered
    assert bought.run.pending == entered.pending, "购买不完成节点：pending 原样保留"
    assert bought.run.node_status == entered.node_status, "节点状态一个字不动"
    assert bought.run.coins == 40 - price
    assert skill in held_skills(bought.run.backpack)
    assert [event.kind for event in bought.events] == ["coins_lost", "skills"]
    assert bought.events[0].amount == price

    settled = _settle(bought.run, purchases=())
    assert settled.run is not None
    assert (
        settled.run.node_status[progress_key(LAYER_ID, "shop")]
        is NodeStatus.COMPLETED
    ), "收摊（空 purchases）才完成节点"


def test_two_single_purchases_accumulate_and_a_relic_goes_to_its_own_slot() -> None:
    entered = _enter("shop", node_status=PLAYED, coins=40)
    stock = _spec(entered).stock
    skill = stock.skills[0]
    relic = stock.relics[0]
    price = RARITY_PRICES[value_table().skills[skill].rarity]

    first = buy_shop_item(run=entered, value_table=_table(), item=skill)
    second = buy_shop_item(run=first.run, value_table=_table(), item=relic)

    assert second.run.coins == 40 - price - RELIC_PRICE
    assert second.run.relics == (relic,)
    assert skill in held_skills(second.run.backpack), "第一件没有被第二件挤掉"
    assert [event.kind for event in second.events] == ["coins_lost", "relics"]
    assert second.run.pending == entered.pending


def test_a_single_purchase_refuses_bad_items_bad_nodes_and_owned_stock() -> None:
    entered = _enter("shop", node_status=PLAYED, coins=0)
    stock = _spec(entered).stock

    with pytest.raises(ScriptError) as caught:
        buy_shop_item(run=entered, value_table=_table(), item="hero.nobody.no_such_skill")
    assert caught.value.rule_id == "script.settle.not_in_stock"

    with pytest.raises(ScriptError) as caught:
        buy_shop_item(run=entered, value_table=_table(), item=stock.skills[0])
    assert caught.value.rule_id == "script.settle.not_enough_coins"

    no_pending = entered.model_copy(update={"pending": None})
    with pytest.raises(ScriptError) as caught:
        buy_shop_item(run=no_pending, value_table=_table(), item=stock.skills[0])
    assert caught.value.rule_id == "script.settle.no_pending"

    event_node = _enter("unknown_village")
    with pytest.raises(ScriptError) as caught:
        buy_shop_item(run=event_node, value_table=_table(), item=stock.skills[0])
    assert caught.value.rule_id == "script.shop.not_a_shop"

    stale = entered.model_copy(update={"backpack": backpack(stock.skills[0])})
    with pytest.raises(ScriptError) as caught:
        buy_shop_item(run=stale, value_table=_table(), item=stock.skills[0])
    assert caught.value.rule_id == "script.settle.already_owned"

    full = entered.model_copy(update={"backpack": backpack(*other_hero_skill_ids())})
    with pytest.raises(ScriptError) as caught:
        buy_shop_item(run=full, value_table=_table(), item=stock.skills[0])
    assert caught.value.rule_id == "script.settle.backpack_full"

    # 同一件买第二次：已拥有 ⇒ 拒（不双扣）。前端不会发第二次（已售），这只是护栏。
    paid = _enter("shop", node_status=PLAYED, coins=99)
    item = _spec(paid).stock.skills[0]
    once = buy_shop_item(run=paid, value_table=_table(), item=item)
    with pytest.raises(ScriptError) as caught:
        buy_shop_item(run=once.run, value_table=_table(), item=item)
    assert caught.value.rule_id == "script.settle.already_owned"


def test_a_revealed_question_room_shop_can_be_bought_from() -> None:
    """问号房揭晓出商店：购买按**内层** ShopSpec 解包（与 settle_node 同一段逻辑）。"""
    entered = _enter("shop", node_status=PLAYED, coins=40)
    inner = _spec(entered)
    pending = entered.pending
    assert pending is not None and isinstance(inner, ShopSpec)
    revealed = entered.model_copy(
        update={
            "pending": Pending(
                node_id=pending.node_id,
                spec=UnknownSpec(
                    kind="unknown",
                    revealed=RevealedSpec(room="room.shop", spec=inner),
                ),
            )
        }
    )
    item = inner.stock.skills[0]
    price = RARITY_PRICES[value_table().skills[item].rarity]

    bought = buy_shop_item(run=revealed, value_table=_table(), item=item)

    assert bought.run.coins == 40 - price
    assert item in held_skills(bought.run.backpack)
    assert bought.run.pending is not None and bought.run.pending.spec.kind == "unknown", (
        "揭晓层原样保留（购买只动账，不动节点）"
    )


def test_a_question_room_settles_by_its_revealed_room() -> None:
    """问号房按**揭晓出来的那个房间**结算（这里揭晓出事件房：要选一个选项）。"""
    entered = _enter("unknown", coins=10)

    result = _settle(entered, option=0)

    assert result.run is not None
    assert result.run.node_status[progress_key(LAYER_ID, "unknown")] is NodeStatus.COMPLETED
    assert "flag.event_done" in result.run.flags, "内层事件房的 on_clear 标签照样落"


def test_the_revealed_battle_room_is_settled_as_a_battle() -> None:
    """问号房揭晓战斗房 ⇒ 按**战斗**结算（票 25 起第一列只抽事件，故用存档大节 col 1 的那间）。"""
    lib = save_library()
    entered = _enter(
        "unknown",
        library=lib,
        script_id=SAVE_SCRIPT_ID,
        node_status=completed(SAVE_LAYER_ID, "entry"),
    )
    spec = _spec(entered)
    assert spec.revealed.spec.kind == "battle"

    result = _settle(entered, library=lib, won=False)

    assert result.outcome == "continue", "内层是意外战斗：败 ⇒ 关节点、整轮继续"
    assert result.run is not None
    assert (
        result.run.node_status[progress_key(SAVE_LAYER_ID, "unknown")] is NodeStatus.CLOSED
    )


# ---------------------------------------------------------------------------
# 六、结算不再取随机 / 指令形状 / 事务
# ---------------------------------------------------------------------------


def test_settling_the_same_run_and_order_twice_gives_the_same_result() -> None:
    entered = _enter("entry")
    spec = _spec(entered)
    order = SettleOrder(picks=_first_picks(spec))

    first = settle_node(run=entered, library=_library(), value_table=_table(), order=order)
    second = settle_node(run=entered, library=_library(), value_table=_table(), order=order)

    assert first == second


def test_settling_does_not_read_the_seed_any_more() -> None:
    """结算只吃 ``spec``：同一份 ``pending`` 装进另一个 seed 的 run，结果逐事件相同。

    这是"节点内不再取随机"的可执行判据——候选与 Boss 遗物在进入时已物化（票 04 §0）。
    """
    entered = _enter("entry")
    spec = _spec(entered)
    order = SettleOrder(picks=_first_picks(spec))
    other = run_state(seed=SEED + 1).model_copy(update={"pending": entered.pending})

    first = settle_node(run=entered, library=_library(), value_table=_table(), order=order)
    second = settle_node(run=other, library=_library(), value_table=_table(), order=order)

    assert first.events == second.events
    assert first.run is not None and second.run is not None
    assert first.run.coins == second.run.coins
    assert first.run.backpack == second.run.backpack


def test_settling_without_a_pending_node_is_a_readable_error() -> None:
    with pytest.raises(ScriptError) as caught:
        settle_node(run=run_state(), library=_library(), value_table=_table())

    assert caught.value.rule_id == "script.settle.no_pending"


def test_a_settle_order_carrying_another_rooms_fields_is_refused() -> None:
    """商店不接受 ``picks``、战斗不接受 ``option``：指令形状由房间类型决定。"""
    shop = _enter("shop", node_status=PLAYED, coins=99)
    with pytest.raises(ScriptError) as caught:
        _settle(shop, picks=(SKILL_A,))
    assert caught.value.rule_id == "script.settle.unexpected_choice"

    battle = _enter("entry")
    with pytest.raises(ScriptError) as caught:
        _settle(battle, option=1)
    assert caught.value.rule_id == "script.settle.unexpected_choice"


def test_abandon_is_refused_on_every_other_room() -> None:
    """``abandon`` 只属于转化台（M8 票 36）：别的 ``pending.spec`` 收到它判红。

    它**不**混进 ``unexpected_choice``（那是"房间没有这个字段"）：别的房间拿 ``abandon``
    当"跳过"是**另一条规则**，本字段只管转化台那一个出口。``loc`` 指结算的那个 spec 的
    ``kind``——问号房指它**揭晓出来**的那一种（``unknown_village`` ⇒ ``"event"``），
    因为真正在结算的是那份 spec。
    """
    pick_lib = _event_library({"kind": "pick_skill"})
    pick = _open_pick(pick_lib, backpack=backpack(SKILL_A))
    assert pick.run is not None
    cases = (
        ("battle", _enter("entry"), _library()),
        ("event", _village(), _library()),
        ("shop", _enter("shop", node_status=PLAYED, coins=99), _library()),
        ("pick", pick.run, pick_lib),
    )

    for kind, run, lib in cases:
        slots = run.backpack.slots
        with pytest.raises(ScriptError) as caught:
            _settle(run, library=lib, abandon=True)

        assert caught.value.rule_id == "script.settle.abandon_unsupported", kind
        assert caught.value.loc == kind
        assert "转化台" in caught.value.reason
        assert run.pending is not None, "判红前一个字节都没落（结算是一次落）"
        assert run.backpack.slots == slots, "背包一格不动"


def test_settling_a_node_twice_is_a_readable_error() -> None:
    settled = _settle(_village(), option=0)
    assert settled.run is not None

    with pytest.raises(ScriptError) as caught:
        _settle(settled.run, option=0)

    assert caught.value.rule_id == "script.settle.no_pending"


def test_a_run_survives_a_path_of_two_nodes_deterministically() -> None:
    """同 run seed + 同选择序列 ⇒ 同一条 spec 序列与同一份 RunState（票 17 的验收）。"""

    def walk() -> list[object]:
        seen: list[object] = []
        run = run_state(node_status=PLAYED, coins=40)
        entered = enter_node(
            run=run, library=_library(), node_id="shop", value_table=_table()
        )
        seen.append(entered.pending.spec if entered.pending else None)
        played = settle_node(
            run=entered, library=_library(), value_table=_table(), order=SettleOrder()
        )
        assert played.run is not None
        run = played.run
        boss = enter_node(run=run, library=_library(), node_id="exit", value_table=_table())
        seen.append(boss.pending.spec if boss.pending else None)
        spec = _spec(boss)
        settled = settle_node(
            run=boss,
            library=_library(),
            value_table=_table(),
            order=SettleOrder(picks=_first_picks(spec)),
        )
        seen.append(settled.run)
        return seen

    assert walk() == walk()


# ---------------------------------------------------------------------------
# 七、转化台：事件 ``open_convert`` → 独立 ``pending``（M8 票 06 / ADR-036）
# ---------------------------------------------------------------------------


def _convert_library() -> ScriptLibrary:
    """让 ``unknown_village`` 抽到的那条事件只带 ``open_convert``（其余表照旧）。

    "神秘商人"是事件的一个选项（ADR-036 的载体）：这里只改事件内容，房间 / 抽取路径不动，
    于是进入 ``unknown_village`` 仍然抽到 ``ev.village``。
    """
    return _event_library({"kind": "open_convert"})


def test_an_open_convert_event_opens_a_convert_pending_in_the_same_node() -> None:
    """``open_convert`` 只是"开台"：节点不结算，``pending.spec`` 换成 ``convert``。

    事件 → 转化共用"节点内推进"（spec §6）：转化台是同一个节点里的第二个 ``pending``，
    所以节点状态、房间标签、铜钱都还没落——它们等转化结算时才落。
    """
    lib = _convert_library()
    entered = _enter("unknown_village", library=lib)

    result = _settle(entered, library=lib, option=0)

    assert result.outcome == "continue" and result.run is not None
    run = result.run
    assert run.pending is not None, "事件走完只是打开转化台，还停在同一个节点"
    assert run.pending.node_id == VILLAGE_ROOM_KEY
    assert isinstance(run.pending.spec, ConvertSpec)
    assert (run.pending.spec.kind, run.pending.spec.node_room) == (
        "convert",
        "room.event.village",
    ), "node_room = 打开这个转化台的那个节点房间"
    assert VILLAGE_ROOM_KEY not in run.node_status, "转化还没结算 ⇒ 节点还没走完"
    assert run.flags == (), "房间 on_clear 的标签要等转化结算完才落"
    assert result.events == (), "开台本身没有账要记（结果槽还是问号）"


def _convert_table(*rows: tuple[str, Rarity]) -> SkillValueTable:
    """一张只装给定技能的转化进料表：``rows = ((技能 id, 稀有度), …)``，**全部启用**。

    转化的候选池 = "价值表里已启用的武将技能"，所以测试用的小表就是**全部**候选：哪一支
    该命中、池空不空，一眼能数出来。势力不归这张表管——它是技能 id 的拥有者武将的事实
    （:func:`sgs.script.rewards.skill_kingdom` 现查武将表）。
    """
    return SkillValueTable(
        schema_version=1,
        skills={
            skill_id: SkillValue(enabled=True, rarity=rarity)
            for skill_id, rarity in rows
        },
        relics={},
    )


def _opened_convert(
    *picks: str, table: SkillValueTable | None = None, **overrides: Any
) -> tuple[Any, ScriptLibrary]:
    """进入 ``unknown_village`` 并结算事件 ⇒ 停在转化台那一步（返回 ``(run, library)``）。

    ``picks`` 先塞进背包（转化只收**持有**的技能）；``table`` 同时喂给"开台"与"转化"两次
    结算，免得两次读的表悄悄不同。
    """
    lib = _convert_library()
    entry_table = _table() if table is None else table
    entered = enter_node(
        run=run_state(backpack=backpack(*picks), **overrides),
        library=lib,
        node_id="unknown_village",
        value_table=entry_table,
    )
    opened = settle_node(
        run=entered,
        library=lib,
        value_table=entry_table,
        order=SettleOrder(option=0),
    )
    assert opened.run is not None, "开台不结束这一轮"
    assert opened.run.pending is not None, "开台之后停在转化台上"
    return opened.run, lib


def _settle_conversion(run, lib, *, table: SkillValueTable, picks=None, **order):
    return settle_node(
        run=run,
        library=lib,
        value_table=table,
        order=SettleOrder(picks=() if picks is None else picks, **order),
    )


def test_three_same_kingdom_picks_draw_from_that_kingdom() -> None:
    """同势力支（spec §6.3）：三条都是蜀、稀有度不齐 ⇒ 池 = 蜀里稀有度 ≥ 投入最高档的。

    投入 A/E（普通）+ B（稀有）⇒ 最高档 = 稀有；池里只剩蜀的传说 D ⇒ 产物 D。
    "升一档"那一支只会给到史诗，"叠加"又要求稀有度全同，故拿到传说就证明走的是同势力支。

    这三条正躺在**出战槽**里（背包前 4 格）：票面 §3 明说出战槽里的技能**可以**投入，数据层
    不拦——"二次确认"是界面的责任（票 09）。
    """
    table = _convert_table(
        (SKILL_A, Rarity.COMMON),
        (SKILL_E, Rarity.COMMON),
        (SKILL_B, Rarity.RARE),
        (SKILL_D, Rarity.LEGENDARY),
    )
    picks = (SKILL_A, SKILL_E, SKILL_B)
    opened, lib = _opened_convert(*picks, table=table)

    result = _settle_conversion(opened, lib, table=table, picks=picks)

    assert result.run is not None
    converted = next(event for event in result.events if isinstance(event, SkillsConverted))
    assert converted.taken == picks, "投入的三条按玩家给的顺序记"
    assert converted.got == SKILL_D and converted.amount == 0, "同势力支：产物是蜀的传说 D"
    assert held_skills(result.run.backpack) == (SKILL_D,), "三条投入被拿走，产物进第一个空格"
    assert result.run.pending is None
    assert result.run.node_status[VILLAGE_ROOM_KEY] is NodeStatus.COMPLETED
    assert [event.kind for event in result.events] == ["converted", "flags"], (
        "转化那一条在前，节点完成时的房间标签在后"
    )


def test_three_same_rarity_picks_go_up_one_tier() -> None:
    """升档支（spec §6.4）：稀有度全同、势力不齐 ⇒ 产物稀有度 = 最高档 + 1，不限势力。

    投入 A/E（蜀，普通）+ H（吴，普通）⇒ 升到稀有；表里唯一的稀有是蜀的 B ⇒ 产物 B。
    """
    table = _convert_table(
        (SKILL_A, Rarity.COMMON),
        (SKILL_E, Rarity.COMMON),
        (SKILL_H, Rarity.COMMON),
        (SKILL_B, Rarity.RARE),
    )
    picks = (SKILL_A, SKILL_E, SKILL_H)
    opened, lib = _opened_convert(*picks, table=table)

    result = _settle_conversion(opened, lib, table=table, picks=picks)

    assert result.run is not None
    converted = next(event for event in result.events if isinstance(event, SkillsConverted))
    assert converted.got == SKILL_B
    assert table.skills[converted.got].rarity is Rarity.RARE, "恰好升一档（普通 → 稀有）"
    assert held_skills(result.run.backpack) == (SKILL_B,)


def test_same_kingdom_and_same_rarity_stacks_both() -> None:
    """叠加（spec §6.2）：三条同势力 **且** 稀有度全同 ⇒ 两条都生效（同势力**且**升一档）。

    投入 A/E/C（都是蜀、都是普通）⇒ 池必须是"蜀 ∧ 稀有"；表里那个蜀的稀有 B 因此命中。
    """
    table = _convert_table(
        (SKILL_A, Rarity.COMMON),
        (SKILL_E, Rarity.COMMON),
        (SKILL_C, Rarity.COMMON),
        (SKILL_B, Rarity.RARE),
    )
    picks = (SKILL_A, SKILL_E, SKILL_C)
    opened, lib = _opened_convert(*picks, table=table)

    result = _settle_conversion(opened, lib, table=table, picks=picks)

    assert result.run is not None
    converted = next(event for event in result.events if isinstance(event, SkillsConverted))
    assert converted.got == SKILL_B
    assert table.skills[converted.got].rarity is Rarity.RARE, "升一档"
    assert convert_target(
        picks=picks,
        owned=picks,
        value_table=table,
        seed=SEED,
        node_key=VILLAGE_ROOM_KEY,
    ) == SKILL_B, "同势力这一半也成立（B 是蜀的）"


def test_convert_with_no_shared_kingdom_or_rarity_pays_coins() -> None:
    """铜钱支：势力与稀有度**都**不齐 ⇒ 没有哪一支成立，折铜钱（spec §6.5）。

    Σ = 3 + 6 + 6 = 15 ⇒ ``floor(15 × factor)``，factor ∈ [0.5, 1.25] ⇒ {7, 11, 15, 18}。
    """
    table = _convert_table(
        (SKILL_A, Rarity.COMMON),
        (SKILL_B, Rarity.RARE),
        (SKILL_G, Rarity.RARE),
    )
    picks = (SKILL_A, SKILL_B, SKILL_G)
    opened, lib = _opened_convert(*picks, table=table)

    result = _settle_conversion(opened, lib, table=table, picks=picks)

    assert result.run is not None
    converted = next(event for event in result.events if isinstance(event, SkillsConverted))
    assert converted.got is None, "铜钱支没有技能产物"
    assert converted.amount in {15 // 2, 15 * 3 // 4, 15, 15 * 5 // 4}
    assert result.run.coins == converted.amount, "铜钱直接进账（这一笔折价不另发 CoinsGained）"
    assert not [event for event in result.events if isinstance(event, CoinsGained)]
    assert held_skills(result.run.backpack) == ()


def test_a_legendary_pool_falls_back_to_the_kingdom_branch() -> None:
    """传说退同势力（spec §6.4）：最高档已是传说 ⇒ 没有"再上一档"，退到同势力支。

    投入 A/E/C（三条都是蜀的传说）⇒ 池 = 蜀里稀有度 ≥ 传说且**未拥有**的 ⇒ 只剩 D。
    """
    table = _convert_table(
        (SKILL_A, Rarity.LEGENDARY),
        (SKILL_E, Rarity.LEGENDARY),
        (SKILL_C, Rarity.LEGENDARY),
        (SKILL_D, Rarity.LEGENDARY),
    )
    picks = (SKILL_A, SKILL_E, SKILL_C)
    opened, lib = _opened_convert(*picks, table=table)

    result = _settle_conversion(opened, lib, table=table, picks=picks)

    assert result.run is not None
    converted = next(event for event in result.events if isinstance(event, SkillsConverted))
    assert converted.got == SKILL_D, "传说不退铜钱，退到同势力那一支"
    assert table.skills[converted.got].rarity is Rarity.LEGENDARY


def test_an_empty_kingdom_pool_falls_back_to_the_coin_branch() -> None:
    """池空 ⇒ 铜钱（spec §6.3/§6.4）：同势力池空、也没有"再上一档"可退。

    投入三条蜀的传说，而表里**只有**这三条 ⇒ 同势力池空（都拥有）、传说没有上一档 ⇒ 铜钱。
    """
    table = _convert_table(
        (SKILL_A, Rarity.LEGENDARY),
        (SKILL_E, Rarity.LEGENDARY),
        (SKILL_C, Rarity.LEGENDARY),
    )
    picks = (SKILL_A, SKILL_E, SKILL_C)
    opened, lib = _opened_convert(*picks, table=table)

    result = _settle_conversion(opened, lib, table=table, picks=picks)

    assert result.run is not None
    converted = next(event for event in result.events if isinstance(event, SkillsConverted))
    assert converted.got is None and converted.amount >= 1, "铜钱保底：下限 1"
    assert result.run.coins == converted.amount


def test_the_coin_branch_stays_inside_the_half_to_five_quarters_interval() -> None:
    """铜钱区间 `[0.5, 1.25]` 与 floor（spec §6.5）：换 seed 抽到四档，逐档都落在区间里。

    Σ = 15 的四档 = 7 / 11 / 15 / 18（floor(7.5) / floor(11.25) / 15 / floor(18.75)）：
    中间两档**不是整数**，故"拿到了 11 而不是 11.25"就是 floor 的直接证据。
    """
    table = _convert_table(
        (SKILL_A, Rarity.COMMON),
        (SKILL_B, Rarity.RARE),
        (SKILL_G, Rarity.RARE),
    )
    picks = (SKILL_A, SKILL_B, SKILL_G)

    amounts = set()
    for seed in range(32):
        opened, lib = _opened_convert(*picks, table=table, seed=seed)
        result = _settle_conversion(opened, lib, table=table, picks=picks)
        converted = next(
            event for event in result.events if isinstance(event, SkillsConverted)
        )
        assert converted.amount in {7, 11, 15, 18}, "factor ∈ [0.5, 1.25] ⇒ 只有这四档"
        assert result.run is not None and result.run.coins == converted.amount
        amounts.add(converted.amount)

    assert amounts == {7, 11, 15, 18}, "四档都抽得到（区间两端都在）"
    assert convert_coin_range(picks=picks, value_table=table) == (7, 18), (
        "界面预览的区间 = floor(Σ×0.5) ~ floor(Σ×1.25)"
    )


def test_the_coin_range_derives_both_ends_from_the_factor_taps(monkeypatch: pytest.MonkeyPatch) -> None:
    """预览区间从 ``CONVERT_FACTOR_TAPS`` 现取最小 / 最大那一档（不另写 ``// 2`` / ``* 5 // 4``）。

    把表换成 ``1/4`` 与 ``3/2`` 两档：两端跟着表走，而代码一行不改——这就是"改一次档位表
    不会让预览与结算漂开"的机械证据。Σ = 15 ⇒ floor(15×1/4) = 3、floor(15×3/2) = 22。
    """
    table = _convert_table(
        (SKILL_A, Rarity.COMMON),
        (SKILL_B, Rarity.RARE),
        (SKILL_G, Rarity.RARE),
    )
    picks = (SKILL_A, SKILL_B, SKILL_G)
    monkeypatch.setattr("sgs.script.rewards.CONVERT_FACTOR_TAPS", ((1, 4), (3, 2)))

    assert convert_coin_range(picks=picks, value_table=table) == (3, 22)


def test_a_duplicate_product_folds_through_the_existing_hand_over_skill() -> None:
    """产物已拥有 ⇒ 走既有 `_hand_over_skill` 折价（spec §6.6），不另立一份折价规则。

    投入 A/E（蜀，普通）+ H（吴，普通）⇒ 升档支、池 = 表里唯一的稀有 B，而 B 已经在背包里
    （第 4 格）⇒ 折 B 的稀有度价 6 铜钱，背包不多一条。
    """
    table = _convert_table(
        (SKILL_A, Rarity.COMMON),
        (SKILL_E, Rarity.COMMON),
        (SKILL_H, Rarity.COMMON),
        (SKILL_B, Rarity.RARE),
    )
    picks = (SKILL_A, SKILL_E, SKILL_H)
    opened, lib = _opened_convert(*picks, SKILL_B, table=table)

    result = _settle_conversion(opened, lib, table=table, picks=picks)

    assert result.run is not None
    converted = next(event for event in result.events if isinstance(event, SkillsConverted))
    assert converted.got == SKILL_B
    assert converted.amount == RARITY_PRICES[Rarity.RARE] == 6, (
        "折价 = 它的稀有度价（与满包折价同一张表，票 02 §4）"
    )
    assert result.run.coins == 6
    assert held_skills(result.run.backpack) == (SKILL_B,), "重复持有不会变成两条"


def test_convert_refuses_a_pick_count_other_than_three() -> None:
    """不是 3 条就判红（spec §6：3 条换 1 条）——少了 / 多了都不猜。"""
    table = _convert_table((SKILL_A, Rarity.COMMON), (SKILL_E, Rarity.COMMON))
    opened, lib = _opened_convert(SKILL_A, SKILL_E, table=table)

    with pytest.raises(ScriptError) as caught:
        _settle_conversion(opened, lib, table=table, picks=(SKILL_A, SKILL_E))

    assert caught.value.rule_id == "script.settle.convert_pick_count"
    assert "3" in caught.value.reason and "2" in caught.value.reason
    assert opened.pending is not None, "判红不消耗任何东西（结算是一次落）"


def test_convert_refuses_a_pick_that_is_not_in_the_backpack() -> None:
    table = _convert_table(
        (SKILL_A, Rarity.COMMON),
        (SKILL_E, Rarity.COMMON),
        (SKILL_B, Rarity.RARE),
    )
    opened, lib = _opened_convert(SKILL_A, SKILL_E, table=table)

    with pytest.raises(ScriptError) as caught:
        _settle_conversion(
            opened, lib, table=table, picks=(SKILL_A, SKILL_E, SKILL_B)
        )

    assert caught.value.rule_id == "script.settle.convert_pick_not_held"
    assert caught.value.loc == SKILL_B
    assert SKILL_B in caught.value.reason


def test_convert_refuses_a_pick_without_a_kingdom() -> None:
    """无势力技能（NPC / 装备 / 遗物）不可投入（spec §6.1）：它是库里的装备 id，不在任何武将牌上。"""
    table = _table()
    opened, lib = _opened_convert(SKILL_A, SKILL_E, RELIC_X, table=table)

    with pytest.raises(ScriptError) as caught:
        _settle_conversion(
            opened, lib, table=table, picks=(SKILL_A, SKILL_E, RELIC_X)
        )

    assert caught.value.rule_id == "script.settle.convert_pick_without_kingdom"
    assert caught.value.loc == RELIC_X
    assert opened.backpack == backpack(SKILL_A, SKILL_E, RELIC_X), (
        "判红发生在拿走任何一条之前"
    )


def test_convert_refuses_the_same_pick_twice() -> None:
    table = _convert_table((SKILL_A, Rarity.COMMON), (SKILL_E, Rarity.COMMON))
    opened, lib = _opened_convert(SKILL_A, SKILL_E, table=table)

    with pytest.raises(ScriptError) as caught:
        _settle_conversion(opened, lib, table=table, picks=(SKILL_A, SKILL_A, SKILL_E))

    assert caught.value.rule_id == "script.settle.convert_duplicate_pick"


def test_convert_settles_the_picks_staged_in_the_pending() -> None:
    """界面可以把三条先存进 ``pending.spec.picks``（二次确认后 / 续档），结算不必再传一遍。

    两条通道走同一份校验：``SettleOrder.picks`` 非空时以它为准（这一拍的显式指令）。
    """
    table = _convert_table(
        (SKILL_A, Rarity.COMMON),
        (SKILL_E, Rarity.COMMON),
        (SKILL_B, Rarity.RARE),
        (SKILL_D, Rarity.LEGENDARY),
    )
    picks = (SKILL_A, SKILL_E, SKILL_B)
    opened, lib = _opened_convert(*picks, table=table)
    assert opened.pending is not None
    staged = opened.model_copy(
        update={
            "pending": Pending(
                node_id=opened.pending.node_id,
                spec=ConvertSpec(
                    kind="convert",
                    node_room="room.event.village",
                    picks=picks,
                ),
            )
        }
    )

    result = _settle_conversion(staged, lib, table=table)

    assert result.run is not None
    converted = next(event for event in result.events if isinstance(event, SkillsConverted))
    assert converted.taken == picks and converted.got == SKILL_D


def test_abandoning_the_convert_table_completes_the_node_and_takes_nothing() -> None:
    """放弃（M8 票 36；用户 2026-12-03 裁定 A）：开了台不想换 ⇒ 节点照常走完，一件都没动。

    原型那张台子的「取消（回地图）」= "这事算了、继续走"：故收尾是**投完三条那条路**
    （``completed`` + 房间 ``on_clear`` + 大节推进），而不是关节点——``closed`` 会把放弃变成
    永久损失。代价免费，也不发 ``SkillsConverted``（这一拍什么也没换）。
    """
    table = _convert_table(
        (SKILL_A, Rarity.COMMON),
        (SKILL_E, Rarity.COMMON),
        (SKILL_B, Rarity.RARE),
        (SKILL_D, Rarity.LEGENDARY),
    )
    picks = (SKILL_A, SKILL_E, SKILL_B)
    opened, lib = _opened_convert(*picks, table=table)

    result = _settle_conversion(opened, lib, table=table, abandon=True)

    assert result.outcome == "continue" and result.run is not None
    run = result.run
    assert run.pending is None, "放弃也要把节点走完（否则永远停在转化台上）"
    assert run.node_status[VILLAGE_ROOM_KEY] is NodeStatus.COMPLETED
    assert run.flags == ("flag.event_done",), "房间 on_clear 照常落"
    assert run.backpack.slots == opened.backpack.slots, "投入前后的格子逐格相同：一条都没拿走"
    assert (run.coins, run.morale) == (opened.coins, opened.morale), "放弃免费：铜钱 / 士气都不动"
    assert _kinds(result) == ["flags"], "只有房间标签；没有 SkillsConverted（什么也没换）"


def test_abandoning_finishes_the_node_exactly_like_converting_does() -> None:
    """放弃与"投完三条"是**同一条**收尾：节点状态 / 覆盖 / 大节推进逐字段同形。

    同一份 ``pending`` 各结算一次（只有"放弃 / 投三条"不同），收尾那些字段必须一一相等——
    这条就是钉"不许为放弃另写一条收尾路"的（那会造出一个永远没走完的节点）；终局判定
    （``no_path``）由下一条死路用例单独钉。
    """
    table = _convert_table(
        (SKILL_A, Rarity.COMMON),
        (SKILL_E, Rarity.COMMON),
        (SKILL_B, Rarity.RARE),
        (SKILL_D, Rarity.LEGENDARY),
    )
    picks = (SKILL_A, SKILL_E, SKILL_B)
    opened, lib = _opened_convert(*picks, table=table)

    abandoned = _settle_conversion(opened, lib, table=table, abandon=True)
    converted = _settle_conversion(opened, lib, table=table, picks=picks)

    assert abandoned.outcome == converted.outcome == "continue"
    assert abandoned.run is not None and converted.run is not None
    for field in ("node_status", "flags", "layer_index", "pending", "reach"):
        assert getattr(abandoned.run, field) == getattr(converted.run, field), (
            f"收尾的 {field} 必须与投完三条完全同形"
        )


def _convert_deadend_library() -> ScriptLibrary:
    """把 ``unknown_village`` 的出边全剪掉：转化走完那一步就是**死路终局**。

    用来判"终局判定"也在同一条收尾路上（``_finish`` 的 ``no_path``）；其余表照旧。
    """
    lib = _convert_library()
    scripts = tuple(
        script.model_copy(
            update={
                "layers": tuple(
                    layer.model_copy(
                        update={
                            "edges": tuple(
                                edge
                                for edge in layer.edges
                                if edge.from_ != "unknown_village"
                            )
                        }
                    )
                    for layer in script.layers
                )
            }
        )
        for script in lib.scripts
    )
    return lib.model_copy(update={"scripts": scripts})


def test_abandoning_a_convert_node_on_a_dead_end_ends_the_run_like_converting() -> None:
    """收尾里的**终局判定**同样只有一份：没有路的转化节点，放弃照样落 ``no_path``。

    两条路都必须是 ``failed`` + ``RunEnded(reason="no_path")``（``run=None``）——"放弃之后
    整轮直接没了"这种第二条收尾，只有在这里才会露馅。
    """
    table = _convert_table(
        (SKILL_A, Rarity.COMMON),
        (SKILL_E, Rarity.COMMON),
        (SKILL_B, Rarity.RARE),
        (SKILL_D, Rarity.LEGENDARY),
    )
    picks = (SKILL_A, SKILL_E, SKILL_B)
    lib = _convert_deadend_library()
    entered = _enter(
        "unknown_village", library=lib, table=table, backpack=backpack(*picks)
    )
    opened = _settle(entered, library=lib, table=table, option=0)
    assert opened.run is not None, "开台不结束这一轮"

    for abandon in (True, False):
        result = _settle_conversion(
            opened.run,
            lib,
            table=table,
            picks=None if abandon else picks,
            abandon=abandon,
        )

        assert result.outcome == "failed" and result.run is None
        assert _kinds(result)[-1] == "run_ended"
        assert result.events[-1].reason == "no_path"


def test_abandon_overrides_the_three_picks_given_in_the_same_settle() -> None:
    """同时给 ``abandon`` 与三条投入 ⇒ 按放弃算：``picks`` 被**忽略**而不是判红。

    界面可能先点了三条再改主意，那不是坏输入：三条一条都不拿，也不出 ``SkillsConverted``
    （那条事件是"换到了"，而这一拍什么也没换）。
    """
    table = _convert_table(
        (SKILL_A, Rarity.COMMON),
        (SKILL_E, Rarity.COMMON),
        (SKILL_B, Rarity.RARE),
        (SKILL_D, Rarity.LEGENDARY),
    )
    picks = (SKILL_A, SKILL_E, SKILL_B)
    opened, lib = _opened_convert(*picks, table=table)

    result = _settle_conversion(opened, lib, table=table, picks=picks, abandon=True)

    assert result.run is not None
    assert result.run.pending is None
    assert result.run.node_status[VILLAGE_ROOM_KEY] is NodeStatus.COMPLETED
    assert result.run.backpack.slots == opened.backpack.slots, "一条都没拿走"
    assert not [event for event in result.events if isinstance(event, SkillsConverted)], (
        "按放弃算：不出 SkillsConverted（三张投入被忽略，不是选不出产物）"
    )


def test_the_convert_pool_is_kingdom_scoped_and_skips_what_you_own() -> None:
    """池的定义（spec §6.3/§6.4）：已启用 ∧ 势力（可空 = 不限）∧ 稀有度 ∧ 未拥有。"""
    table = _convert_table(
        (SKILL_A, Rarity.COMMON),
        (SKILL_B, Rarity.RARE),
        (SKILL_C, Rarity.EPIC),
        (SKILL_G, Rarity.RARE),
    )

    assert convert_pool(
        value_table=table, kingdom=Kingdom.SHU, rarity_min=Rarity.RARE
    ) == (SKILL_B, SKILL_C), "魏的 G 是同档稀有，但同势力池不看它"
    assert convert_pool(
        value_table=table,
        kingdom=Kingdom.SHU,
        rarity_min=Rarity.RARE,
        exclude=(SKILL_B,),
    ) == (SKILL_C,), "排除已拥有"
    assert convert_pool(value_table=table, rarity_exact=Rarity.RARE) == (
        SKILL_B,
        SKILL_G,
    ), "升一档那一支不限势力"


def test_the_stacked_branch_always_draws_exactly_one_tier_up() -> None:
    """叠加的池是"同势力 ∧ **恰好**升一档"：换 seed 也只可能抽到蜀的稀有 B。

    表里还有蜀的传说 D——它属于"稀有度 ≥ 最高档"那一支（同势力），不属于"恰好 +1"这一支。
    """
    table = _convert_table(
        (SKILL_A, Rarity.COMMON),
        (SKILL_E, Rarity.COMMON),
        (SKILL_C, Rarity.COMMON),
        (SKILL_B, Rarity.RARE),
        (SKILL_D, Rarity.LEGENDARY),
    )
    picks = (SKILL_A, SKILL_E, SKILL_C)

    drawn = {
        convert_target(
            picks=picks,
            owned=picks,
            value_table=table,
            seed=seed,
            node_key=VILLAGE_ROOM_KEY,
        )
        for seed in range(16)
    }

    assert drawn == {SKILL_B}


# ---------------------------------------------------------------------------
# 八、兵：战斗结算读"兵那个座位死没死"（M8 票 05 的接线，票 06 补上）
# ---------------------------------------------------------------------------


def test_a_dead_troop_seat_costs_one_troop_after_a_victory() -> None:
    """``RunState.after_battle`` 必须由**战斗结算**调用（M8 票 05 只写了方法，没人调）。

    兵是一个随从座位（spec §7）：它阵亡 ⇒ ``count - 1``；其余字段不动。
    """
    entered = _enter("entry", troop=Troop(count=2))
    spec = _spec(entered)

    result = _settle(
        entered, picks=_first_picks(spec), troop_seat_alive=False
    )

    assert result.run is not None
    assert result.run.troop == Troop(count=1), "阵亡 -1，其余三个升级字段原样"


def test_a_dead_troop_seat_costs_one_troop_even_when_the_principal_dies() -> None:
    """主角阵亡 = 本场判负，但兵照常 -1（Q27）：失败阶梯与兵的账是两条**独立**的账。

    如果减兵写进"胜利分支"，战败那条路就会把它吞掉——这条就是钉那个位置的。
    """
    entered = _enter("draw", node_status=PLAYED, troop=Troop(count=2))

    result = _settle(entered, won=False, troop_seat_alive=False)

    assert result.outcome == "continue" and result.run is not None
    assert result.run.troop == Troop(count=1)


def test_the_last_troop_disappears_when_its_seat_dies() -> None:
    """``count`` 到 0 ⇒ ``troop is None``（兵消失，不保留一条 ``count == 0`` 的死兵）。"""
    entered = _enter("entry", troop=Troop(count=1))
    spec = _spec(entered)

    result = _settle(
        entered, picks=_first_picks(spec), troop_seat_alive=False
    )

    assert result.run is not None
    assert result.run.troop is None


def test_the_troop_is_untouched_when_its_seat_lives_or_nothing_is_reported() -> None:
    """活着 ⇒ 原样；**没报**（``None``）⇒ 也不扣：不凭猜扣兵（战报是服务端的事实）。"""
    alive_entered = _enter("entry", troop=Troop(count=2))
    alive = _settle(
        alive_entered,
        picks=_first_picks(_spec(alive_entered)),
        troop_seat_alive=True,
    )

    silent_entered = _enter("entry", troop=Troop(count=2))
    silent = _settle(silent_entered, picks=_first_picks(_spec(silent_entered)))

    assert alive.run is not None and alive.run.troop == Troop(count=2)
    assert silent.run is not None and silent.run.troop == Troop(count=2)


def test_an_event_upgrade_troop_effect_accumulates_on_the_troop() -> None:
    """事件 ``upgrade_troop`` 由结算落到兵上（票 05 的方法，票 06 接线）：累积、越界判红。"""
    lib = _event_library({"kind": "upgrade_troop", "d_hp_max": 1, "d_armor": 2})
    entered = _enter("unknown_village", library=lib, troop=Troop())

    result = _settle(entered, library=lib, option=0)

    assert result.run is not None
    assert result.run.troop == Troop(hp_max=2, armor=2)


def test_an_upgrade_troop_effect_without_a_troop_is_a_readable_error() -> None:
    """没有兵时升级 = 内容错误（选项该用 ``Requirement.troop_min`` 灰显）：fail-closed 报红。"""
    lib = _event_library({"kind": "upgrade_troop", "d_hp_max": 1})
    entered = _enter("unknown_village", library=lib)

    with pytest.raises(ScriptError) as caught:
        _settle(entered, library=lib, option=0)

    assert caught.value.rule_id == "script.troop.no_troop"


def test_a_convert_opened_by_an_event_keeps_that_events_reach_override() -> None:
    """事件 → 转化是**同一个节点**的两次结算：事件那一拍写的 ``open_reach`` 不能因此丢掉。

    两条效果写在同一个选项里（仙人指路 + 神秘商人）：转化台走完时那份覆盖仍在存档里，
    "下一步从哪儿走"照旧由它决定。
    """
    lib = _event_library({"kind": "open_reach", "scope": "all"}, {"kind": "open_convert"})
    table = _convert_table(
        (SKILL_A, Rarity.COMMON),
        (SKILL_E, Rarity.COMMON),
        (SKILL_B, Rarity.RARE),
        (SKILL_D, Rarity.LEGENDARY),
    )
    picks = (SKILL_A, SKILL_E, SKILL_B)
    entered = enter_node(
        run=run_state(backpack=backpack(*picks)),
        library=lib,
        node_id="unknown_village",
        value_table=table,
    )
    opened = settle_node(
        run=entered, library=lib, value_table=table, order=SettleOrder(option=0)
    )
    assert opened.run is not None and opened.run.reach is not None

    result = _settle_conversion(opened.run, lib, table=table, picks=picks)

    assert result.run is not None
    reach = result.run.reach
    assert reach is not None and reach.source == VILLAGE_ROOM_KEY
    assert (reach.col, reach.nodes) == (1, ("event", "draw", "shop")), (
        "仙人的覆盖原样活着（col 1 的三个节点，按 row 排）"
    )


# ---------------------------------------------------------------------------
# 九、事件内战斗：``start_battle`` 的中间态、胜利回事件收尾、失败按战斗房结算
#     （M8 票 12 / spec §4、裁定 Q3/Q17）
# ---------------------------------------------------------------------------


def _inner_battle_library(
    *effects: dict[str, Any], battle_overrides: dict[str, Any] | None = None
) -> ScriptLibrary:
    """``unknown_village`` 抽到的事件换成只带给定效果的**单选项**；其余表照旧。

    ``start_battle`` 指向 ``room.draw``（``kind == battle`` 的房间）。``battle_overrides``
    只改那间战斗房——"失败按哪间战斗房的种类结算"由它钉住，事件房一概不动。
    """
    lib = _event_library(*effects)
    if battle_overrides is None:
        return lib
    rooms = tuple(
        room.model_copy(update=battle_overrides) if room.id == "room.draw" else room
        for room in lib.rooms
    )
    return lib.model_copy(update={"rooms": rooms})


def _open_inner_battle(lib: ScriptLibrary, **overrides: Any):
    """进入 ``unknown_village`` 并结算那个带 ``start_battle`` 的选项（停在中间态）。"""
    entered = _enter("unknown_village", library=lib, **overrides)
    return _settle(entered, library=lib, option=0)


def test_a_start_battle_option_opens_the_inner_battle_pending_in_the_same_node() -> None:
    """``start_battle`` 只"挂起一场战斗"：节点不结算，``pending.spec`` 仍是战斗。

    选项 = 铜钱 +3 → 开战 → 铜钱 +7：前一半**已经执行**，后一半要等胜利才续跑。中间态
    带齐三样东西——``node_room``（事件房，胜利后回它收尾）、``battle``（失败时读它结算的
    那间 ``kind == battle`` 房间）、``option``（触发它的选项下标）。
    """
    lib = _inner_battle_library(
        {"kind": "coins", "amount": 3},
        {"kind": "start_battle", "battle": "room.draw"},
        {"kind": "coins", "amount": 7},
    )

    opened = _open_inner_battle(lib, coins=0)

    assert opened.outcome == "continue" and opened.run is not None
    run = opened.run
    assert run.pending is not None and run.pending.node_id == VILLAGE_ROOM_KEY
    spec = run.pending.spec
    assert isinstance(spec, BattleSpec)
    assert (spec.kind, spec.node_room, spec.battle) == (
        "battle",
        "room.event.village",
        "room.draw",
    ), "node_room = 事件房；battle = 那间 kind == battle 的战斗房"
    assert (spec.event_id, spec.option) == ("ev.village", 0), "续跑点要认得出是哪条事件的哪个选项"
    assert [effect.kind for effect in spec.remaining] == ["coins"]
    assert spec.remaining[0].amount == 7, "开战之后的效果还没执行，原样挂在中间态上"
    assert run.coins == 3, "开战之前的效果照常执行"
    assert VILLAGE_ROOM_KEY not in run.node_status, "事件内战斗没打完 ⇒ 节点还没走完"
    assert run.flags == (), "房间 on_clear 的标签要等事件真正收尾才落"
    assert [event.kind for event in opened.events] == ["coins", "battle_started"]
    assert (opened.events[1].battle, opened.events[1].option) == ("room.draw", 0)


def test_an_inner_battle_victory_resumes_the_event_and_runs_the_remaining_effects() -> None:
    """赢 ⇒ 回事件收尾：选项剩下的效果照常执行，事件按它自己房间的 ``on_clear`` 完成。

    铜钱 +7 是**开战之后**的那条效果：它出现在胜利的结算序列里、节点随即 ``completed``，
    才证明"中间态真的带着剩余效果回来了"，而不是事件被当成打完了。
    """
    lib = _inner_battle_library(
        {"kind": "start_battle", "battle": "room.draw"},
        {"kind": "coins", "amount": 7},
    )
    opened = _open_inner_battle(lib)

    result = _settle(opened.run, library=lib, won=True)

    assert result.outcome == "continue" and result.run is not None
    run = result.run
    assert run.pending is None, "事件收尾 ⇒ 这个节点走完了"
    assert run.node_status[VILLAGE_ROOM_KEY] is NodeStatus.COMPLETED
    assert "flag.event_done" in run.flags, "on_clear 落的是**事件房**的标签"
    assert [event.kind for event in result.events][-3:] == ["morale", "coins", "flags"], (
        "战斗胜利的士气 → 选项剩余效果 → 事件房 on_clear，顺序钉死"
    )
    remaining_coins = [
        event.amount
        for event in result.events
        if isinstance(event, CoinsGained) and event.reason == "event"
    ]
    assert remaining_coins == [7], "开战之后的效果在胜利时续跑"


def test_an_inner_battle_defeat_closes_the_event_node_and_drops_the_remaining_effects() -> None:
    """输 ⇒ 按**战斗房**的种类走失败阶梯：关节点 + 扣钱 + 扣士气，剩余效果**不执行**。

    事件房还在 ``pending`` 里（节点是那个事件节点），但"这场战斗是哪种房间"只能读
    ``start_battle`` 点名的那间：事件房没有失败代价可言。
    """
    lib = _inner_battle_library(
        {"kind": "start_battle", "battle": "room.draw"},
        {"kind": "coins", "amount": 7},
    )
    opened = _open_inner_battle(lib, coins=20)

    result = _settle(opened.run, library=lib, won=False)

    assert result.outcome == "continue" and result.run is not None
    run = result.run
    assert run.pending is None
    assert run.node_status[VILLAGE_ROOM_KEY] is NodeStatus.CLOSED, "非 Boss 战败只关节点"
    assert run.coins == 20 - 10, "扣 min(20, coins // 2) = 10"
    assert run.morale == 1, "普通战败 -2（不是精英的 -3）"
    assert [event.kind for event in result.events] == [
        "node_closed",
        "coins_lost",
        "morale",
    ], "失败阶梯的顺序：关节点 → 扣钱 → 扣士气"
    assert not [
        event for event in result.events if isinstance(event, CoinsGained)
    ], "选项后续的 +7 铜钱不执行"


def test_an_inner_battle_defeat_in_a_boss_battle_room_ends_the_run() -> None:
    """输在 ``is_boss`` 的**战斗房**里 ⇒ ``RunEnded(reason="boss_loss")``，整轮结束。

    事件房不是 Boss（它是 ``event``），只有 ``start_battle`` 点名的那间战斗房标了 Boss：
    这条就是"失败读的是战斗房"的判据——错读事件房会变成"关节点 + 扣钱扣士气 + 继续"。
    """
    lib = _inner_battle_library(
        {"kind": "start_battle", "battle": "room.draw"},
        {"kind": "coins", "amount": 7},
        battle_overrides={"is_boss": True},
    )
    opened = _open_inner_battle(lib, coins=20)

    result = _settle(opened.run, library=lib, won=False)

    assert result.run is None and result.outcome == "failed"
    assert [event.kind for event in result.events] == ["run_ended"]
    assert isinstance(result.events[0], RunEnded)
    assert result.events[0].reason == "boss_loss"


def test_a_troop_seat_that_dies_in_the_inner_battle_costs_one_troop() -> None:
    """中间态战斗也是真战斗：兵那个座位阵亡 ⇒ ``count - 1``（票 05 的 ``after_battle`` 接线）。"""
    lib = _inner_battle_library({"kind": "start_battle", "battle": "room.draw"})
    opened = _open_inner_battle(lib, troop=Troop(count=2))

    result = _settle(opened.run, library=lib, won=True, troop_seat_alive=False)

    assert result.run is not None
    assert result.run.troop == Troop(count=1), "阵亡 -1，其余三个升级字段原样"


def test_a_second_start_battle_in_one_option_chains_after_the_first() -> None:
    """同一个选项里的第二场 ``start_battle`` 不再判红：打赢第一场就挂第二场（ADR-044）。

    拍与拍按**书写顺序**走：第一场胜利 ⇒ 续跑段又遇到一场战斗 ⇒ 再挂一个 ``BattleSpec``；
    第二场打完才收尾（节点 completed）。
    """
    lib = _inner_battle_library(
        {"kind": "start_battle", "battle": "room.draw"},
        {"kind": "start_battle", "battle": "room.draw"},
    )
    opened = _open_inner_battle(lib)
    first = _spec(opened.run)
    assert isinstance(first, BattleSpec)

    second = _settle(opened.run, library=lib, won=True, picks=_first_picks(first))

    assert second.outcome == "continue" and second.run is not None
    after = _spec(second.run)
    assert isinstance(after, BattleSpec), "第二场挂成新的 pending，不是收尾"
    assert after.remaining == (), "两场之后没有尾巴"
    assert after.event_id == "ev.village" and after.option == 0, "续跑点原样带过去"

    done = _settle(second.run, library=lib, won=True, picks=_first_picks(after))

    assert done.outcome == "continue" and done.run is not None
    assert done.run.pending is None, "第二场打完 ⇒ 这个节点走完了"
    assert done.run.node_status[VILLAGE_ROOM_KEY] is NodeStatus.COMPLETED


def test_open_convert_then_start_battle_chain_in_written_order() -> None:
    """``open_convert`` 与 ``start_battle`` 同现 ⇒ 先开台、台走完再开战（ADR-044）。

    两个都不是"独占一条选项"的效果了：转化台先挂成 ``ConvertSpec``，它的续跑段里就是那场
    战斗；放弃转化之后战斗照开（``abandon`` 与投完三条同一条续跑路）。
    """
    lib = _inner_battle_library(
        {"kind": "open_convert"},
        {"kind": "start_battle", "battle": "room.draw"},
    )
    entered = _enter("unknown_village", library=lib)

    opened = _settle(entered, library=lib, option=0)

    convert = _spec(opened.run)
    assert isinstance(convert, ConvertSpec), "第一拍是转化台"
    assert [type(effect) for effect in convert.remaining] == [StartBattleEffect], (
        "战斗在转化台的续跑段里"
    )

    abandoned = _settle(opened.run, library=lib, abandon=True)

    battle = _spec(abandoned.run)
    assert isinstance(battle, BattleSpec), "放弃转化 ⇒ 接着开那场战斗"
    assert battle.node_room == "room.event.village"


def test_effects_after_open_convert_run_after_the_table() -> None:
    """写在 ``open_convert`` **之后**的效果等转化台走完才执行（ADR-044 顺带修掉的次序错误）。

    旧实现把 ``open_convert`` 当旗子、继续把后面的效果当场跑完 ⇒ 铜钱先到账、再开台；现在
    它是一拍的暂停点：开台时铜钱还是 0，放弃之后才 +7。
    """
    lib = _event_library({"kind": "open_convert"}, {"kind": "coins", "amount": 7})
    entered = _enter("unknown_village", library=lib, coins=0)

    opened = _settle(entered, library=lib, option=0)

    convert = _spec(opened.run)
    assert isinstance(convert, ConvertSpec)
    assert opened.run is not None and opened.run.coins == 0, "台没走完，后面的铜钱还没到账"
    assert [effect.kind for effect in convert.remaining] == ["coins"]
    assert convert.remaining[0].amount == 7

    done = _settle(opened.run, library=lib, abandon=True)

    assert done.run is not None and done.run.pending is None
    assert done.run.coins == 7, "续跑段在台走完之后执行"


def test_an_inner_battle_victory_keeps_the_reach_the_event_wrote_before_it() -> None:
    """事件 → 战斗 → 事件收尾是**同一个节点**的三拍：开战前写的 ``open_reach`` 不能丢。

    两份 ``pending`` 各自的结算各有一个账本；中间态与胜利续跑都要显式把覆盖接过去
    （与事件 → 转化台同一条读法）。
    """
    lib = _inner_battle_library(
        {"kind": "open_reach", "scope": "all"},
        {"kind": "start_battle", "battle": "room.draw"},
        {"kind": "coins", "amount": 7},
    )
    opened = _open_inner_battle(lib)
    assert opened.run is not None and opened.run.reach is not None

    result = _settle(opened.run, library=lib, won=True)

    assert result.run is not None
    reach = result.run.reach
    assert reach is not None and reach.source == VILLAGE_ROOM_KEY
    assert (reach.col, reach.nodes) == (1, ("event", "draw", "shop"))


# ---------------------------------------------------------------------------
# 十、兵数量增减：``troop_count{delta}``（M8 票 30；spec §7；用户 2026-12-01 裁定）
# ---------------------------------------------------------------------------


def test_a_troop_count_effect_adds_a_troop_and_emits_the_change() -> None:
    """``delta > 0`` 补一个兵：``count + delta``；``SettleEvent`` 报**实际**变化量。"""
    lib = _event_library({"kind": "troop_count", "delta": 1})
    entered = _enter("unknown_village", library=lib, troop=Troop(count=1))

    result = _settle(entered, library=lib, option=0)

    assert result.run is not None
    assert result.run.troop == Troop(count=2)
    assert [event.kind for event in result.events] == ["troop", "flags"], (
        "兵数量变化 → 事件房 on_clear 的标签"
    )
    changed = result.events[0]
    assert isinstance(changed, TroopChanged)
    assert (changed.amount, changed.reason) == (1, "event")


def test_a_troop_count_effect_removes_a_troop_and_clamps_at_zero() -> None:
    """``-3`` 从 1 个兵扣到 0：夹到 0 ⇒ ``troop = None``；事件报**实际** -1（不是 -3）。"""
    lib = _event_library({"kind": "troop_count", "delta": -3})
    entered = _enter("unknown_village", library=lib, troop=Troop(count=1))

    result = _settle(entered, library=lib, option=0)

    assert result.run is not None
    assert result.run.troop is None, "count 到 0 ⇒ 兵消失（不保留 count == 0 的死兵）"
    changed = next(event for event in result.events if isinstance(event, TroopChanged))
    assert changed.amount == -1


def test_a_troop_count_effect_clamps_at_the_three_cap() -> None:
    """``+3`` 从 2 个兵补到 3：夹在 ``TROOP_COUNT_CAP``；事件报实际 +1。"""
    lib = _event_library({"kind": "troop_count", "delta": 3})
    entered = _enter("unknown_village", library=lib, troop=Troop(count=2))

    result = _settle(entered, library=lib, option=0)

    assert result.run is not None
    assert result.run.troop == Troop(count=3)
    changed = next(event for event in result.events if isinstance(event, TroopChanged))
    assert changed.amount == 1


def test_a_troop_count_clamped_to_no_change_emits_no_event() -> None:
    """已经在 3 再加 1 = 没有变化：不落 ``TroopChanged``（与士气 0 不落事件同姿态）。"""
    lib = _event_library({"kind": "troop_count", "delta": 1})
    entered = _enter("unknown_village", library=lib, troop=Troop(count=3))

    result = _settle(entered, library=lib, option=0)

    assert result.run is not None
    assert result.run.troop == Troop(count=3)
    assert not [event for event in result.events if isinstance(event, TroopChanged)]


def test_a_troop_count_on_no_troop_builds_the_initial_troop() -> None:
    """没有兵时加兵 ⇒ 用 :class:`Troop` 的初始属性新建（count = delta，其余取缺省）。"""
    lib = _event_library({"kind": "troop_count", "delta": 2})
    entered = _enter("unknown_village", library=lib, troop=None)

    result = _settle(entered, library=lib, option=0)

    assert result.run is not None
    troop = result.run.troop
    assert troop is not None
    assert (troop.count, troop.hp_max, troop.start_hand, troop.armor, troop.skills) == (
        2,
        1,
        2,
        0,
        (),
    ), "初始属性来自 Troop()：hp_max=1 / start_hand=2 / armor=0 / skills=()"
    assert troop == Troop(count=2)


def test_a_troop_count_on_no_troop_does_not_make_a_dead_troop() -> None:
    """没有兵再扣兵 = 没有可扣的：仍是 ``None``，不落事件（不把 0 写成一条死兵）。"""
    lib = _event_library({"kind": "troop_count", "delta": -1})
    entered = _enter("unknown_village", library=lib, troop=None)

    result = _settle(entered, library=lib, option=0)

    assert result.run is not None
    assert result.run.troop is None
    assert not [event for event in result.events if isinstance(event, TroopChanged)]


# ---------------------------------------------------------------------------
# 十一、技能三选一：``pick_skill`` 的 PickSpec、候选来自奖励子流、选完续跑
#      （M8 票 30；用户 2026-12-01 裁定「打开三选一，玩家挑一条，沿用战斗奖励那张卡」）
# ---------------------------------------------------------------------------


def _open_pick(lib: ScriptLibrary, **overrides: Any):
    """进入 ``unknown_village`` 并结算那个带 ``pick_skill`` 的选项（停在 PickSpec）。"""
    entered = _enter("unknown_village", library=lib, **overrides)
    return _settle(entered, library=lib, option=0)


def test_a_pick_skill_option_opens_a_pick_pending_in_the_same_node() -> None:
    """``pick_skill`` 挂起一次三选一：节点不结算，``pending.spec`` 是 ``PickSpec``。

    中间态带齐四样：``node_room``（收尾按哪个房间）、``candidates``（三张）、
    ``remaining``（pick 之后接着跑的效果）与事件 / 选项下标（审计与回看）。
    """
    lib = _event_library(
        {"kind": "pick_skill"},
        {"kind": "coins", "amount": 7},
    )

    opened = _open_pick(lib, backpack=backpack(SKILL_A))

    assert opened.outcome == "continue" and opened.run is not None
    run = opened.run
    assert run.pending is not None and run.pending.node_id == VILLAGE_ROOM_KEY
    spec = run.pending.spec
    assert isinstance(spec, PickSpec)
    assert spec.kind == "pick"
    assert (spec.node_room, spec.event_id, spec.option, spec.round) == (
        "room.event.village",
        "ev.village",
        0,
        0,
    )
    assert 0 < len(spec.candidates) <= REWARD_OPTION_COUNT
    assert [effect.kind for effect in spec.remaining] == ["coins"]
    assert spec.remaining[0].amount == 7
    assert run.coins == 0, "pick 之前没有效果；后续 +7 还没执行"
    assert VILLAGE_ROOM_KEY not in run.node_status, "三选一没选完 ⇒ 节点还没走完"


def test_the_pick_candidates_come_from_the_reward_stream() -> None:
    """候选走 ``script.reward:<节点>:<n>``：同种子同候选，且与 ``draw_candidates`` 同源。

    同一份进料跑两次 ⇒ 候选逐字相同（冻结值）；再用奖励流的同一套抽法重算一次 ⇒ 也相同。
    池子排除已拥有的技能（与战斗奖励同一条 ``clean_pool``）。
    """
    lib = _event_library({"kind": "pick_skill"})
    owned = backpack(SKILL_A)

    first = _open_pick(lib, backpack=owned)
    second = _open_pick(lib, backpack=owned)

    assert first.run is not None and second.run is not None
    first_candidates = first.run.pending.spec.candidates
    second_candidates = second.run.pending.spec.candidates
    assert first_candidates == second_candidates, "同种子 ⇒ 同候选（子流冻结）"

    expected = draw_candidates(
        sizes=(REWARD_OPTION_COUNT,),
        pool=clean_pool(run_state(backpack=owned), _table()),
        value_table=_table(),
        seed=SEED,
        node_key=VILLAGE_ROOM_KEY,
    )[0]
    assert first_candidates == expected, "同一条奖励子流、同一套抽法"


def test_picking_one_skill_puts_it_in_the_backpack_and_runs_the_remaining_effects() -> None:
    """选一条 ⇒ 技能进背包、``PickOffered`` 记下选择，然后**续跑**选项剩下的效果并收尾。"""
    lib = _event_library(
        {"kind": "pick_skill"},
        {"kind": "coins", "amount": 7},
    )
    opened = _open_pick(lib)
    assert opened.run is not None
    candidates = opened.run.pending.spec.candidates
    chosen = candidates[-1]

    result = _settle(opened.run, library=lib, picks=(chosen,))

    assert result.outcome == "continue" and result.run is not None
    run = result.run
    assert run.pending is None, "选完回事件收尾 ⇒ 节点走完"
    assert run.node_status[VILLAGE_ROOM_KEY] is NodeStatus.COMPLETED
    assert "flag.event_done" in run.flags, "on_clear 落的是事件房的标签"
    assert chosen in held_skills(run.backpack), "技能进背包"
    assert run.coins == 7, "pick 之后的效果在**第二次结算**里续跑"
    assert [event.kind for event in result.events] == ["pick", "coins", "flags"], (
        "三选一的结果 → 选项剩余效果 → 事件房 on_clear，顺序钉死"
    )
    pick = result.events[0]
    assert isinstance(pick, PickOffered)
    assert (pick.chosen, pick.coins) == (chosen, 0)


def test_a_full_backpack_folds_the_picked_skill_through_hand_over_skill() -> None:
    """背包满 ⇒ 走既有 ``_hand_over_skill`` 折稀有度价（不另立规则），效果照常续跑。"""
    lib = _event_library(
        {"kind": "pick_skill"},
        {"kind": "coins", "amount": 7},
    )
    full = backpack(*([SKILL_A] * 24))
    opened = _open_pick(lib, backpack=full)
    assert opened.run is not None
    chosen = opened.run.pending.spec.candidates[0]
    price = RARITY_PRICES[_table().skills[chosen].rarity]

    result = _settle(opened.run, library=lib, picks=(chosen,))

    assert result.run is not None
    assert chosen not in result.run.backpack.slots, "满包装不下"
    assert result.run.coins == 7 + price, "折价记在 PickOffered.coins 里，不另发 CoinsGained"
    pick = next(event for event in result.events if isinstance(event, PickOffered))
    assert pick.coins == price
    assert result.run.pending is None and "flag.event_done" in result.run.flags


def test_a_pick_skill_settle_refuses_the_wrong_number_of_picks() -> None:
    """``picks`` 必须**恰好一条**：不选 / 选两条都判可读错误（挑一条，不是可放弃）。"""
    lib = _event_library({"kind": "pick_skill"})
    opened = _open_pick(lib)
    assert opened.run is not None
    candidates = opened.run.pending.spec.candidates

    with pytest.raises(ScriptError) as none_given:
        _settle(opened.run, library=lib)
    assert none_given.value.rule_id == "script.settle.pick_count"

    with pytest.raises(ScriptError) as too_many:
        _settle(opened.run, library=lib, picks=(candidates[0], candidates[1]))
    assert too_many.value.rule_id == "script.settle.pick_count"

    with pytest.raises(ScriptError) as abandoned:
        _settle(opened.run, library=lib, picks=(None,))
    assert abandoned.value.rule_id == "script.settle.pick_required"


def test_a_pick_skill_settle_refuses_a_skill_that_was_not_offered() -> None:
    """不在候选里的技能判可读错误（与战斗奖励同一判据：``pick_not_offered``）。"""
    lib = _event_library({"kind": "pick_skill"})
    opened = _open_pick(lib)
    assert opened.run is not None
    offered = set(opened.run.pending.spec.candidates)
    outside = next(skill for skill in _table().skills if skill not in offered)

    with pytest.raises(ScriptError) as caught:
        _settle(opened.run, library=lib, picks=(outside,))

    assert caught.value.rule_id == "script.settle.pick_not_offered"


# ---------------------------------------------------------------------------
# 十二、X 选一（票 33）：``count`` 决定候选张数，仍走 ``script.reward:<节点>:<n>``
# ---------------------------------------------------------------------------


def _expected_pick_candidates(count: int, *, owned: tuple[str, ...] = ()) -> tuple[str, ...]:
    """候选的**独立重算**：同一份 ``clean_pool`` + 同一条奖励子流 + 同一套抽法。

    期望值来自 ``draw_candidates``（既有战斗奖励那条路），不由 ``PickSpec`` 反推——这才
    证明"X 选一"没有另开一条流。
    """
    run = run_state(backpack=backpack(*owned))
    return draw_candidates(
        sizes=(count,),
        pool=clean_pool(run, _table()),
        value_table=_table(),
        seed=SEED,
        node_key=VILLAGE_ROOM_KEY,
    )[0]


@pytest.mark.parametrize("count", [1, 5])
def test_a_pick_skill_option_carries_exactly_count_candidates(count: int) -> None:
    """``pick_skill.count`` = 候选张数：1 选一的卡只有一条、5 选一有五条（用户 2026-12-01）。

    同种子同候选（子流冻结），且与 ``draw_candidates`` 逐字相同——几条候选都是**同一条**
    ``script.reward:<节点>:0`` 抽出来的，只改抽几张。
    """
    lib = _event_library({"kind": "pick_skill", "count": count})
    owned = (SKILL_A,)

    first = _open_pick(lib, backpack=backpack(*owned))
    second = _open_pick(lib, backpack=backpack(*owned))

    assert first.run is not None and second.run is not None
    spec = first.run.pending.spec
    assert isinstance(spec, PickSpec)
    assert len(spec.candidates) == count, "PickSpec 的候选数 = count"
    assert spec.candidates == second.run.pending.spec.candidates, "同种子 ⇒ 同候选"
    assert spec.candidates == _expected_pick_candidates(count, owned=owned), (
        "仍走 script.reward:<节点>:0：与战斗奖励同一套 clean_pool / draw_candidates"
    )


def test_a_one_choice_pick_still_goes_through_the_same_settle_flow() -> None:
    """``count = 1`` 不是另一条流程：候选只有一条，仍要"挑一条"才续跑（同一张卡、一个按钮）。"""
    lib = _event_library({"kind": "pick_skill", "count": 1}, {"kind": "coins", "amount": 7})
    opened = _open_pick(lib)

    assert opened.run is not None
    candidates = opened.run.pending.spec.candidates
    assert len(candidates) == 1

    with pytest.raises(ScriptError) as none_given:
        _settle(opened.run, library=lib)
    assert none_given.value.rule_id == "script.settle.pick_count", "1 选一也不许空手过"

    result = _settle(opened.run, library=lib, picks=(candidates[0],))

    assert result.run is not None and result.run.pending is None
    assert candidates[0] in held_skills(result.run.backpack)
    assert result.run.coins == 7, "选项剩下的效果照旧续跑"


# ---------------------------------------------------------------------------
# 十三、授予遗物：指定 / 随机（票 33）；随机走 ``script.relic:<节点>`` 新子流
# ---------------------------------------------------------------------------


def test_a_random_grant_relic_uses_its_own_named_substream() -> None:
    """不写 ``relic`` ⇒ 从未拥有的里随机抽一件，抽签走**新**子流 ``script.relic:<节点>``。

    判据用同一选项里的两拍：先随机给遗物、再打开 5 选一。遗物 = ``relic_stream`` 上
    ``uniform_sample`` 的逐字结果（不是奖励流）；候选 = 奖励流上的 ``draw_candidates``
    （遗物那一抽没动它）。两条流各拿各的字节，同节点互不扰动。
    """
    lib = _event_library({"kind": "grant_relic"}, {"kind": "pick_skill", "count": 5})

    result = _settle(_enter("unknown_village", library=lib), library=lib, option=0)

    assert result.run is not None
    gained = [event for event in result.events if isinstance(event, RelicsGained)]
    assert len(gained) == 1 and len(gained[0].relics) == 1
    relic = gained[0].relics[0]
    assert relic == uniform_sample(
        pool=(RELIC_X, RELIC_Y),
        count=1,
        source=relic_stream(SEED, VILLAGE_ROOM_KEY),
    )[0], "随机遗物 = script.relic:<节点> 上的一次均匀抽"
    assert result.run.relics == (relic,), "进遗物栏"
    spec = result.run.pending.spec
    assert isinstance(spec, PickSpec)
    assert spec.candidates == _expected_pick_candidates(5), (
        "随机遗物那一抽不消耗 script.reward:<节点>:0 的字节"
    )


def test_a_random_grant_relic_never_redraws_one_already_owned() -> None:
    """「从未拥有的里抽」：已有一件时只剩另一件是候选（抽签在**剩余**池上做）。"""
    lib = _event_library({"kind": "grant_relic"})

    result = _settle(
        _enter("unknown_village", library=lib, relics=(RELIC_X,)), library=lib, option=0
    )

    assert result.run is not None
    assert result.run.relics == (RELIC_X, RELIC_Y), "抽到的只可能是还没拥有的那一件"
    gained = [event for event in result.events if isinstance(event, RelicsGained)]
    assert [event.relics for event in gained] == [(RELIC_Y,)]


def test_a_random_grant_relic_with_nothing_left_folds_to_coins() -> None:
    """全部已拥有 ⇒ 走**既有**折价：10 铜钱 + 一条 ``RelicOffered(relic=None)``。

    与 Boss 那件遗物同一条兜底（同一个 :data:`RELIC_PRICE`、同一种结算事件），不新造
    "随机遗物无货"的第四种形状；遗物栏一格不动。
    """
    lib = _event_library({"kind": "grant_relic"})

    result = _settle(
        _enter("unknown_village", library=lib, relics=(RELIC_X, RELIC_Y)),
        library=lib,
        option=0,
    )

    assert result.run is not None
    assert result.run.relics == (RELIC_X, RELIC_Y), "没有新遗物"
    assert result.run.coins == RELIC_PRICE, "折价金额 = 既有遗物价"
    assert not [event for event in result.events if isinstance(event, RelicsGained)]
    offered = [event for event in result.events if isinstance(event, RelicOffered)]
    assert [(event.relic, event.coins) for event in offered] == [(None, RELIC_PRICE)]


def test_a_written_grant_relic_still_grants_exactly_that_relic() -> None:
    """写了 ``relic`` = **指定**：照旧给那一件（不抽签、不折铜钱）——随机分支不改变既有行为。"""
    lib = _event_library({"kind": "grant_relic", "relic": RELIC_Y})

    result = _settle(_enter("unknown_village", library=lib), library=lib, option=0)

    assert result.run is not None
    assert result.run.relics == (RELIC_Y,)
    assert result.run.coins == 0, "指定路径没有折价"
    assert [event.relics for event in result.events if isinstance(event, RelicsGained)] == [
        (RELIC_Y,)
    ]


# ---------------------------------------------------------------------------
# 五、第 14 种效果 ``random_tag``（M8 票 34）：随机授予 / 失去 X 个标签
#
# 候选 = 库里 ``tag_rules[].tag``（规则顺序）；抽签走 ``script.tag:<节点>``。库里的标签不够
# ``count`` 个时有几个给几个——"奖了一个空"不判红、不折铜钱（标签不是商品）。
# ---------------------------------------------------------------------------

TAG_RULES = (
    TagRule(
        id="tag.a",
        tag="flag.a",
        name="甲",
        triggers=(TagTrigger(on=RoomKind.SHOP),),
    ),
    TagRule(
        id="tag.b",
        tag="flag.b",
        name="乙",
        triggers=(TagTrigger(on=RoomKind.SHOP),),
    ),
    TagRule(
        id="tag.c",
        tag="flag.c",
        name="丙",
        triggers=(TagTrigger(on=RoomKind.SHOP),),
    ),
)
"""三条有规则的标签（``on`` 随便写商店：``random_tag`` 只读 ``tag`` 那一列）。"""


def _random_tag_library(
    *effects: dict[str, Any], tag_rules: tuple[TagRule, ...] = TAG_RULES
) -> ScriptLibrary:
    """``ev.village`` 的单选项换成给定效果，并给库挂上给定的标签规则。"""
    return _event_library(*effects).model_copy(
        update={"tag_rules": tag_rules}
    )


def test_random_tag_grant_takes_new_tags_from_the_library_in_rule_order() -> None:
    """``grant`` 只挑**当前没有**的标签；抽签 = ``script.tag:<节点>`` 上的一次无放回抽样。"""
    lib = _random_tag_library({"kind": "random_tag", "mode": "grant", "count": 2})
    run = _enter("unknown_village", library=lib)
    expected = uniform_sample(
        pool=("flag.a", "flag.b", "flag.c"),
        count=2,
        source=tag_stream(SEED, VILLAGE_ROOM_KEY),
    )

    result = _settle(run, library=lib, option=0)

    assert result.run is not None
    assert result.run.flags == expected + ("flag.event_done",), (
        "顺序 = 抽中的顺序，再接房间 on_clear 的 flag.event_done"
    )
    assert [(event.kind, getattr(event, "flags", ())) for event in result.events] == [
        ("flags", expected),
        ("flags", ("flag.event_done",)),
    ]


def test_random_tag_grant_hands_out_everything_when_the_library_has_fewer() -> None:
    """库里的标签不够 ``count`` 个 ⇒ **全挂**（集合相等；顺序是抽样顺序，不是断言对象）。"""
    lib = _random_tag_library({"kind": "random_tag", "mode": "grant", "count": 9})
    run = _enter("unknown_village", library=lib)

    result = _settle(run, library=lib, option=0)

    assert result.run is not None
    assert set(result.run.flags) == {"flag.a", "flag.b", "flag.c", "flag.event_done"}


def test_random_tag_grant_never_repeats_a_tag_already_held() -> None:
    """已持有的不进步池：``count = 2`` 但只剩两个没拿过 ⇒ 恰好补那两个。"""
    lib = _random_tag_library({"kind": "random_tag", "mode": "grant", "count": 2})
    run = _enter("unknown_village", library=lib, flags=("flag.a",))
    expected = uniform_sample(
        pool=("flag.b", "flag.c"),
        count=2,
        source=tag_stream(SEED, VILLAGE_ROOM_KEY),
    )

    result = _settle(run, library=lib, option=0)

    assert result.run is not None
    assert result.run.flags == ("flag.a",) + expected + ("flag.event_done",)


def test_random_tag_remove_takes_only_tags_that_have_a_rule() -> None:
    """``remove`` 从**持有且有规则**的标签里抽：没有规则的普通 flag 一根汗毛都不动。"""
    lib = _random_tag_library({"kind": "random_tag", "mode": "remove", "count": 9})
    run = _enter(
        "unknown_village", library=lib, flags=("flag.a", "flag.keep", "flag.c")
    )

    result = _settle(run, library=lib, option=0)

    assert result.run is not None
    assert result.run.flags == ("flag.keep", "flag.event_done"), (
        "两条有规则的都被去掉，未登记的 flag.keep 留着；顺序不变"
    )


def test_random_tag_remove_takes_exactly_count_when_there_are_more() -> None:
    """持有多于 ``count`` 个 ⇒ 恰好去掉 ``count`` 个；抽中的是 ``script.tag:<节点>`` 给出的那一个。"""
    lib = _random_tag_library({"kind": "random_tag", "mode": "remove", "count": 1})
    run = _enter(
        "unknown_village", library=lib, flags=("flag.a", "flag.b", "flag.c")
    )
    picked = uniform_sample(
        pool=("flag.a", "flag.b", "flag.c"),
        count=1,
        source=tag_stream(SEED, VILLAGE_ROOM_KEY),
    )

    result = _settle(run, library=lib, option=0)

    assert result.run is not None
    assert result.run.flags == tuple(
        flag for flag in ("flag.a", "flag.b", "flag.c") if flag not in picked
    ) + ("flag.event_done",)


def test_random_tag_with_no_rules_in_the_library_does_nothing() -> None:
    """库里一个标签规则都没有 ⇒ ``grant`` 拿不到候选、``remove`` 没有可去的：两者都静默无事。

    "未登记的 flag 只是普通条件标签"（ADR-037 的语义边界）：没有规则就没有标签层可奖惩，
    这不该变成一条报错。
    """
    lib = _random_tag_library(
        {"kind": "random_tag", "mode": "grant", "count": 3},
        {"kind": "random_tag", "mode": "remove", "count": 3},
        tag_rules=(),
    )
    run = _enter("unknown_village", library=lib, flags=("flag.keep",))

    result = _settle(run, library=lib, option=0)

    assert result.run is not None
    assert result.run.flags == ("flag.keep", "flag.event_done")
    assert [event.kind for event in result.events] == ["flags"], (
        "只有 on_clear 的那一条：两个 random_tag 都没有可动的标签，不落事件"
    )


# ---------------------------------------------------------------------------
# 十三、X 选一扩池 + 稀有度（script-batch-2 票 02 §A）
# ---------------------------------------------------------------------------


def test_a_named_pool_is_the_candidate_source_and_a_short_pool_gives_what_it_has() -> None:
    """``pick_skill.pool`` 给了就只从池条目里抽；池 3 条而 X=5 ⇒ 候选 3 张（有几张给几张）。"""
    lib = _event_library({"kind": "pick_skill", "count": 5, "pool": "pool.grunts"})
    opened = _open_pick(lib)

    assert opened.run is not None
    spec = opened.run.pending.spec
    assert isinstance(spec, PickSpec)
    assert len(spec.candidates) == 3, "池子不够 5 张：min(X, N)"
    assert set(spec.candidates) == {SKILL_A, SKILL_B, SKILL_D}, "池内条目一个不少"


def test_a_named_pool_dedupes_by_id_and_keeps_duplicates_as_weight() -> None:
    """池内重复 = 权重、不是重复候选（与模板的随机技能同一套）: 抽出来的仍是 2 条不重复。"""
    base = _library()
    pool = next(item for item in base.skill_pools if item.id == "pool.grunts")
    heavy = pool.model_copy(update={"skills": (SKILL_A, SKILL_A, SKILL_B)})
    lib = base.model_copy(
        update={
            "skill_pools": tuple(
                heavy if item.id == pool.id else item for item in base.skill_pools
            )
        }
    )
    lib = _with_village_option(lib, {"kind": "pick_skill", "count": 5, "pool": "pool.grunts"})
    opened = _open_pick(lib)

    assert opened.run is not None
    spec = opened.run.pending.spec
    assert isinstance(spec, PickSpec)
    assert set(spec.candidates) == {SKILL_A, SKILL_B}, "重复条目去重后只剩两个候选"


def test_pick_skill_rarity_exact_filters_the_named_pool() -> None:
    """``rarity = rare`` 只出稀有档（exact）：``pool.grunts`` 里只有 SKILL_B 是 rare。"""
    lib = _event_library(
        {"kind": "pick_skill", "pool": "pool.grunts", "rarity": "rare"}
    )
    opened = _open_pick(lib)

    assert opened.run is not None
    spec = opened.run.pending.spec
    assert isinstance(spec, PickSpec)
    assert spec.candidates == (SKILL_B,)


def test_pick_skill_rarity_filters_the_learning_pool_too() -> None:
    """``rarity`` 不依赖 ``pool``：不写 pool 时也只出那一档（ADR-044）。

    小表里只有 SKILL_C 是史诗 ⇒ 候选恰好 1 张（"有几张给几张"），普通 / 稀有 / 传说都不进来。
    """
    lib = _event_library({"kind": "pick_skill", "count": 3, "rarity": "epic"})
    opened = _open_pick(lib)

    spec = _spec(opened.run)
    assert isinstance(spec, PickSpec)
    assert spec.candidates == (SKILL_C,)


def test_a_rarity_with_no_leftover_skills_folds_three_coins() -> None:
    """这一档抽空了 ⇒ 沿用空池折 3 铜钱（与具名池池空同一姿态，不偷偷放宽稀有度）。"""
    lib = _event_library({"kind": "pick_skill", "rarity": "legendary"})
    opened = _open_pick(lib, backpack=backpack(SKILL_D))  # 唯一的传说已经在背包里

    spec = _spec(opened.run)
    assert isinstance(spec, PickSpec)
    assert spec.candidates == ()

    result = _settle(opened.run, library=lib)

    assert result.run is not None
    assert result.run.coins == EMPTY_POOL_COINS
    assert result.run.pending is None, "空池照样收尾"


def test_a_named_pool_never_offers_npc_carrier_skills() -> None:
    """具名池也过"可产出"门：``npc.*`` 载体的技能不进玩家三选一（ADR-044）。"""
    base = _library()
    pool = next(item for item in base.skill_pools if item.id == "pool.grunts")
    polluted = pool.model_copy(update={"skills": (SKILL_A, "npc.swift")})
    lib = base.model_copy(
        update={
            "skill_pools": tuple(
                polluted if item.id == pool.id else item for item in base.skill_pools
            )
        }
    )
    lib = _with_village_option(
        lib, {"kind": "pick_skill", "count": 3, "pool": "pool.grunts"}
    )

    opened = _open_pick(lib)

    spec = _spec(opened.run)
    assert isinstance(spec, PickSpec)
    assert spec.candidates == (SKILL_A,), "npc.swift 被排掉，只剩池里那条武将技能"


def test_an_empty_named_pool_folds_three_coins() -> None:
    """池子里的技能全已拥有 ⇒ 空池折铜钱（沿用 ``EMPTY_POOL_COINS``），节点照常收尾。"""
    lib = _event_library({"kind": "pick_skill", "pool": "pool.grunts"})
    opened = _open_pick(lib, backpack=backpack(SKILL_A, SKILL_B, SKILL_D))
    assert opened.run is not None
    spec = opened.run.pending.spec
    assert isinstance(spec, PickSpec)
    assert spec.candidates == ()

    result = _settle(opened.run, library=lib)

    assert result.run is not None
    assert result.run.coins == EMPTY_POOL_COINS
    pick = next(event for event in result.events if isinstance(event, PickOffered))
    assert (pick.candidates, pick.chosen, pick.coins) == ((), None, EMPTY_POOL_COINS)


# ---------------------------------------------------------------------------
# 十四、房间奖惩结算（script-batch-2 票 02 §B / ADR-042）
# ---------------------------------------------------------------------------


def _room_with_effects(
    lib: ScriptLibrary,
    room_id: str,
    *,
    on_clear: tuple[Any, ...] | None = None,
    on_fail: tuple[Any, ...] | None = None,
) -> ScriptLibrary:
    """把某个房间的 ``on_clear`` / ``on_fail`` 换成给定效果（其余房间原样）。"""
    update: dict[str, Any] = {}
    if on_clear is not None:
        update["on_clear"] = on_clear
    if on_fail is not None:
        update["on_fail"] = on_fail
    return lib.model_copy(
        update={
            "rooms": tuple(
                room.model_copy(update=update) if room.id == room_id else room
                for room in lib.rooms
            )
        }
    )


def _with_village_option(lib: ScriptLibrary, *effects: dict[str, Any]) -> ScriptLibrary:
    """把 ``ev.village`` 的选项换成给定效果（``unknown_village`` 仍只抽到它）。"""
    option = EventOption.model_validate(
        {"text": "效果", "requires": {}, "effects": list(effects)}
    )
    event = next(item for item in lib.events if item.id == "ev.village").model_copy(
        update={"options": (option,)}
    )
    return lib.model_copy(
        update={
            "events": tuple(
                event if item.id == "ev.village" else item for item in lib.events
            )
        }
    )


def test_a_room_on_clear_runs_the_whole_effect_list() -> None:
    """完成时奖惩不再只认 ``set_flags``：铜钱 / 给技能与标签同一条执行器、按数组顺序落。"""
    lib = _room_with_effects(
        _library(),
        "room.event.village",
        on_clear=(
            CoinsEffect(kind="coins", amount=5),
            GrantSkillEffect(kind="grant_skill", skill=SKILL_E),
            SetFlagsEffect(kind="set_flags", flags=("flag.cleared",)),
        ),
    )
    lib = _with_village_option(lib, {"kind": "coins", "amount": 1})
    entered = _enter("unknown_village", library=lib)

    result = _settle(entered, library=lib, option=0)

    assert result.run is not None
    assert result.run.coins == 1 + 5, "选项的 +1 之后，on_clear 的 +5 也落账"
    assert SKILL_E in held_skills(result.run.backpack), "on_clear 的 grant_skill 也执行"
    assert result.run.flags == ("flag.cleared",), "set_flags 仍按效果列表执行"
    assert _kinds(result) == ["coins", "coins", "skills", "flags"], "按效果数组顺序落"


def test_a_defeat_runs_on_fail_after_the_ladder_and_still_closes_the_node() -> None:
    """战败落 ``on_fail``：在失败阶梯（关节点 → 扣钱 → 扣士气）之后、节点仍是 ``closed``。"""
    lib = _room_with_effects(
        _library(),
        "room.story",
        on_fail=(
            CoinsEffect(kind="coins", amount=7),
            SetFlagsEffect(kind="set_flags", flags=("flag.fail",)),
        ),
    )
    entered = _enter("entry", library=lib, coins=100)

    result = _settle(entered, library=lib, won=False)

    assert result.outcome == "continue" and result.run is not None
    assert result.run.node_status[ENTRY_KEY] is NodeStatus.CLOSED
    assert result.run.coins == 80 + 7, "先扣 min(20, 50) = 20，再落 on_fail 的 +7"
    assert result.run.flags == ("flag.fail",)
    assert _kinds(result) == ["node_closed", "coins_lost", "morale", "coins", "flags"], (
        "失败阶梯 → on_fail 的效果顺序"
    )


def test_a_boss_defeat_does_not_run_on_fail() -> None:
    """三条终局出口之一：Boss 败 ⇒ ``boss_loss``，不落 ``RunState``，``on_fail`` 不跑。"""
    lib = _room_with_effects(
        _library(),
        "room.boss",
        on_fail=(SetFlagsEffect(kind="set_flags", flags=("flag.fail",)),),
    )
    entered = _boss_run(backpack=backpack(SKILL_A), library=lib)

    result = _settle(entered, library=lib, won=False)

    assert result.outcome == "failed" and result.run is None
    assert _kinds(result) == ["run_ended"]
    assert result.events[0].reason == "boss_loss"


def test_a_morale_loss_defeat_does_not_run_on_fail() -> None:
    """士气归零也是终局出口：不落 ``RunState`` ⇒ ``on_fail`` 不跑。"""
    lib = _room_with_effects(
        _library(),
        "room.draw",
        on_fail=(SetFlagsEffect(kind="set_flags", flags=("flag.fail",)),),
    )
    entered = _enter("draw", node_status=PLAYED, morale=2, library=lib)

    result = _settle(entered, library=lib, won=False)

    assert result.outcome == "failed" and result.run is None
    assert _kinds(result) == ["node_closed", "morale", "run_ended"]
    assert result.events[-1].reason == "morale_loss"


def test_a_no_path_defeat_does_not_run_on_fail() -> None:
    """前路断绝也是终局出口：先判路，没有路就 ``run=None``，``on_fail`` 不跑。"""
    lib = _deadend_library("room.draw", "draw")
    entered = _enter("draw", node_status=PLAYED, library=lib)

    result = _settle(entered, library=lib, won=False)

    assert result.outcome == "failed" and result.run is None
    assert _kinds(result) == ["node_closed", "morale", "run_ended"]
    assert result.events[-1].reason == "no_path"


def _deadend_library(room_id: str, node_id: str) -> ScriptLibrary:
    """把 ``node_id`` 的出边全剪掉，并给它挂一条 ``on_fail``（其余表照旧）。"""
    lib = _room_with_effects(
        _library(),
        room_id,
        on_fail=(SetFlagsEffect(kind="set_flags", flags=("flag.fail",)),),
    )
    scripts = tuple(
        script.model_copy(
            update={
                "layers": tuple(
                    layer.model_copy(
                        update={
                            "edges": tuple(
                                edge
                                for edge in layer.edges
                                if edge.from_ != node_id
                            )
                        }
                    )
                    for layer in script.layers
                )
            }
        )
        for script in lib.scripts
    )
    return lib.model_copy(update={"scripts": scripts})


# ---------------------------------------------------------------------------
# 十五、兵法槽与孙子兵法（script-batch-2 票 02 §C / ADR-041）
# ---------------------------------------------------------------------------


def test_the_sunzi_relic_opens_the_bottom_right_bagua_slot() -> None:
    """孙子兵法获得时开辟 1 个兵法槽：背包右下角（索引 23）。"""
    lib = _event_library({"kind": "grant_relic", "relic": "relic.sunzi_bingfa"})
    entered = _enter("unknown_village", library=lib, relics=())

    result = _settle(entered, library=lib, option=0)

    assert result.run is not None
    assert result.run.relics == ("relic.sunzi_bingfa",)
    assert result.run.bagua_slots == (23,)


def test_a_duplicate_sunzi_relic_does_not_open_a_second_slot() -> None:
    """重复获得沿用"重复即拒"：遗物栏不变、也不重复开槽。"""
    lib = _event_library({"kind": "grant_relic", "relic": "relic.sunzi_bingfa"})
    entered = _enter(
        "unknown_village", library=lib, relics=("relic.sunzi_bingfa",)
    )

    result = _settle(entered, library=lib, option=0)

    assert result.run is not None
    assert result.run.bagua_slots == ()
    assert result.run.relics == ("relic.sunzi_bingfa",)


def test_the_set_bagua_slot_effect_opens_slots_from_the_bottom_right() -> None:
    """事件 ``set_bagua_slot{count}``：从 23 往 0 递减占，跳过出战槽。"""
    lib = _event_library({"kind": "set_bagua_slot", "count": 3})
    entered = _enter("unknown_village", library=lib)

    result = _settle(entered, library=lib, option=0)

    assert result.run is not None
    assert result.run.bagua_slots == (21, 22, 23)


def test_set_bagua_slot_refuses_a_backpack_with_no_free_cell() -> None:
    """槽位不够 ⇒ 可读拒绝（``script.settle.no_bagua_slot``），不静默丢槽。"""
    lib = _event_library({"kind": "set_bagua_slot", "count": 1})
    entered = _enter("unknown_village", library=lib).model_copy(
        update={"bagua_slots": tuple(range(4, 24))}
    )

    with pytest.raises(ScriptError) as caught:
        _settle(entered, library=lib, option=0)

    assert caught.value.rule_id == "script.settle.no_bagua_slot"


def test_bagua_slots_survive_the_troop_dying() -> None:
    """兵阵亡到 ``troop = None``：兵法槽与槽里的技能保留（槽位是背包属性）。"""
    slots = list(backpack(SKILL_A).slots)
    slots[23] = SKILL_E
    state = (
        _enter("entry", troop=Troop(count=1), backpack=Backpack(slots=tuple(slots)))
        .model_copy(update={"bagua_slots": (23,)})
    )
    assert state.troop is not None

    after = state.after_battle(troop_seat_alive=False)

    assert after.troop is None, "count 1 → 0 ⇒ 兵消失"
    assert after.bagua_slots == (23,), "槽位是背包属性，不随兵存亡"
    assert after.backpack.slots[23] == SKILL_E, "槽里的技能也保留"


# ---------------------------------------------------------------------------
# 十六、同一个事件选项串多拍（ADR-044）
# ---------------------------------------------------------------------------


def test_two_pick_skills_in_one_option_take_their_own_draw_index() -> None:
    """连写两个 ``pick_skill`` ⇒ 串成两拍；第二抽走 ``:1``、候选里没有刚拿到的那条。

    旧行为是"第二次 pick 判红（event_pick_already_started）"；现在按书写顺序续跑，且每一抽
    各占一个 ``script.reward:<节点>:<n>`` 下标——否则两次都折铜钱时会抽出同一组候选。
    """
    lib = _event_library(
        {"kind": "pick_skill", "count": 2},
        {"kind": "pick_skill", "count": 2},
    )
    opened = _open_pick(lib, backpack=backpack(SKILL_A))
    first = _spec(opened.run)
    assert isinstance(first, PickSpec)
    assert (first.round, len(first.candidates)) == (0, 2)

    chosen = first.candidates[0]
    second = _settle(opened.run, library=lib, picks=(chosen,))

    assert second.outcome == "continue" and second.run is not None
    after = _spec(second.run)
    assert isinstance(after, PickSpec), "第二拍还是 X 选一，不是收尾"
    assert after.round == 1, "第二抽占 :1"
    assert chosen in second.run.backpack.slots
    assert chosen not in after.candidates, "刚拿到的那条不会再被抽出来"
    assert after.remaining == (), "两抽之后没有尾巴"

    done = _settle(second.run, library=lib, picks=(after.candidates[0],))

    assert done.run is not None and done.run.pending is None
    assert done.run.node_status[VILLAGE_ROOM_KEY] is NodeStatus.COMPLETED


def test_a_battle_after_a_pick_starts_its_rewards_at_the_next_index() -> None:
    """先三选一、后开战 ⇒ 战斗奖励轮次接在 ``:1`` 起（同一节点每一抽各占一个下标）。"""
    lib = _inner_battle_library(
        {"kind": "pick_skill", "count": 2},
        {"kind": "start_battle", "battle": "room.draw"},
    )
    opened = _open_pick(lib, backpack=backpack(SKILL_A))
    pick = _spec(opened.run)
    assert isinstance(pick, PickSpec)

    opened_battle = _settle(opened.run, library=lib, picks=(pick.candidates[0],))

    assert opened_battle.outcome == "continue" and opened_battle.run is not None
    battle = _spec(opened_battle.run)
    assert isinstance(battle, BattleSpec)
    assert battle.reward_offset == 1, "本场第一轮走 script.reward:<节点>:1"
    assert battle.node_room == "room.event.village" and battle.event_id == "ev.village"

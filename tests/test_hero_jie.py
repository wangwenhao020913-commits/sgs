"""M6 界将：界关羽 / 界马超（票 04）+ 界张飞（票 05）+ 界徐庶 / 界吕蒙（票 06）。

票 06 的两名界将是**觉醒技**与 ☆ 派生技能的第一批载体：

- 【潜心】（界徐庶，觉醒技）：造成伤害后若已受伤 ⇒ 上限 -1、获得 ☆【荐言】；
  强制发动（不发「是否发动」询问），两个条件是同一时机上的合取（`06` §5「程序化约定与偏离一手」裁定 1）；
- ☆【荐言】：出牌阶段限一次，逐张亮出牌堆直到符合所选类别 / 颜色，命中牌交给
  一名男性角色（含本人），其余置入弃牌堆；
- 【勤学】（界吕蒙，觉醒技）：准备阶段**或**结束阶段、手牌数减体力值 ≥ 2 ⇒ 上限 -1、
  二选一（摸两张 / 回复 1 点）、获得 ☆【攻心】；两个时机是**同一条技能的两条挂接**
  （`06` §5「程序化约定与偏离一手」裁定 2）；
- ☆【攻心】：出牌阶段限一次，观看一名其他角色的手牌，然后可展示一张红桃牌并弃置 /
  置于牌堆顶；
- 【诛害】（界徐庶）：其他角色的结束阶段若其本回合造成过伤害 ⇒ 可对其使用一张【杀】；
  **距离限制照常适用**（次数限制只在自身出牌阶段生效，W5-04；`06` §5「程序化约定与偏离一手」）；
- 【克己】（界吕蒙）：牌面与标准版逐字相同，共用同一条零步流水线与前提。


票 04 的两名界将是**技能三态**（获得 / 失去 / 失效）的引擎原语第一次真用上：

- 【武圣】②（界关羽）：方块【杀】无距离限制 ⇒ ``TARGET_POOL`` 的连续型效果；
- 【义绝】（界关羽）：弃一张牌 → 目标展示一张手牌 → 红：获得并可令其回复 / 黑：**本回合**
  其非锁定技失效 + 不能使用或打出手牌 + 你使用红桃【杀】对其伤害 +1；
- 【马术】（界马超）：与标准版逐字相同（``DISTANCE`` −1），界版只是另一个武将 id；
- 【铁骑】（界马超）：使用【杀】指定目标后 → 令其非锁定技失效 → 判定 → **由目标决定**
  是否弃一张同花色牌；不弃（或没有）⇒ 该目标不能使用【闪】响应此【杀】。

票 05 的界张飞是**限定技**（整局一次）的第一个载体：

- 【替身】（限定技）：准备阶段 → 体力回复至上限 → 摸以此法回复的体力值数张牌；
  第二次询问不再出现，"已用"在回放后一致；
- 【咆哮】①：与标准版逐字相同（无次数限制）；②：被【闪】抵消后，本回合**第一个**
  【杀】伤害事件 +1（"造成伤害时"消费，不是"使用【杀】时"）。

本文件只走外部缝：候选 / 询问序列、记录流（delta）、终局状态（手牌 / 体力 / 距离 / 目标池）。
引擎级的三态形状（获得 / 失去的零载体构造）住 ``tests/test_hero_skill_state.py``。

三条**裁定**（`06` §5「程序化约定与偏离一手」逐条登记；票 05 的账本行由票 21 写回）：

1. 【义绝】"不能使用或打出手牌"**也挡住响应**（【闪】/【桃】）——牌面写的是"使用或打出"，
   响应就是打出；故被义绝者的【闪】候选整个消失（反例：没有义绝时【闪】照常出现）。
2. 【铁骑】"除非该角色弃置一张与判定结果花色相同的牌"——**弃不弃由目标决定**：这一问的
   应答者是目标（``SELECT_CARDS`` 的 ``actor``），``Pass`` = 不弃 = 不能响应。
3. 【咆哮】②"下一次"= 触发后**第一个**由自己使用的【杀】造成的**伤害事件**：被抵消 /
   未造成伤害的那张不消费（与【酒】的使用即消费相反），多目标【杀】只有第一个目标的本次
   伤害 +1；作用域 = 本回合，回合末清掉。
"""

from __future__ import annotations

import sys
from pathlib import Path

_TOOLS = Path(__file__).resolve().parent.parent / "tools"
if str(_TOOLS) not in sys.path:  # sgs_web 住在 tools/（与 test_web.py 同一条引导）
    sys.path.insert(0, str(_TOOLS))

from sgs.agents import tape_from_journal
from sgs.data import (
    Category,
    Color,
    Gender,
    Identity,
    RuleConfig,
    Suit,
    card_category,
    color_of_suit,
    load_content_pack,
)
from sgs.effects import behavior_for, check_targets, distance, legal_actions_for
from sgs.engine import Engine
from sgs.skills import (
    JIE_MASHU,
    awakening_skill_awakened,
    JIE_TIEQI,
    YIJUE,
    YIJUE_HEAL,
    YIJUE_HEAL_OPTIONS,
    conversion_offers,
    limited_skill_used,
    resolve_instances,
    prune_skill_state,
    reset_phase_skill_state,
)
from sgs.state import (
    ActivateSkill,
    EndPhase,
    Pass,
    Phase,
    QueryKind,
    Reforge,
    SelectCards,
    SelectOption,
    UseCard,
    Zone,
)
from sgs.timing import Timing

from support import (
    PassPlayer,
    RecordingPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    ran_timing,
    run_queries,
    run_turns,
    run_until,
)

PACK = load_content_pack(deck_profile="standard_108")

JIE_WUSHENG = "hero.jie_guanyu.wusheng"


# ---------------------------------------------------------------------------
# 脚本参与者与候选 / 询问的小工具（与既有族测试同一姿态）
# ---------------------------------------------------------------------------


class Scripted:
    """先跑 ``handler``，返回 ``None`` 时退到最小应答（结束阶段 / 放弃）。"""

    def __init__(self, handler=None) -> None:
        self._handler = handler
        self._fallback = RecordingPlayer()
        self.queries = []

    def respond(self, query):
        self.queries.append(query)
        if self._handler is not None:
            action = self._handler(query)
            if action is not None:
                return action
        return self._fallback.respond(query)


def _find(query, predicate):
    for action in query.legal_actions:
        if predicate(action):
            return action
    return None


def _activate(query, skill_id: str):
    return _find(
        query,
        lambda action: isinstance(action, ActivateSkill)
        and action.skill_id == skill_id,
    )


def _seat_option(query, seat: int):
    return _find(
        query,
        lambda action: isinstance(action, SelectOption)
        and action.choice == f"seat:{seat}",
    )


def _option(query, choice: str):
    return _find(
        query,
        lambda action: isinstance(action, SelectOption) and action.choice == choice,
    )


def _slot_of(query, card_id: int) -> int:
    for index, slot in enumerate(query.slots):
        if slot.card is not None and slot.card.card_id == card_id:
            return index
    raise AssertionError(f"选择面里没有牌 {card_id}：{query.slots}")


def _pick(query, card_ids: tuple[int, ...]):
    return SelectCards(
        picks=tuple(_slot_of(query, card_id) for card_id in card_ids),
        answers_seq=query.seq,
    )


def _use_at(query, card_id: int, targets: tuple[int, ...]):
    return _find(
        query,
        lambda action: isinstance(action, UseCard)
        and action.card.card_id == card_id
        and action.targets == targets,
    )


def _decline(query):
    if query.kind in (QueryKind.RESPOND, QueryKind.DODGE, QueryKind.PEACH):
        return _find(query, lambda action: isinstance(action, Pass))
    return None


def _cards(type_id: str) -> list[int]:
    return cards_of_type(PACK, type_id)


def _first(*, type_id: str | None = None, color: Color | None = None, suit: str | None = None):
    for card_id, card in enumerate(PACK.deck.cards):
        if type_id is not None and card.type != type_id:
            continue
        if color is not None and color_of_suit(card.suit) is not color:
            continue
        if suit is not None and card.suit != suit:
            continue
        return card_id
    raise AssertionError("夹具里找不到满足条件的牌")


def _deltas(engine: Engine, delta_type: str) -> list:
    return [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == delta_type
    ]


def _queries(engine: Engine, kind: str) -> list:
    return [
        record.query
        for record in engine.records
        if record.kind == "query" and record.query.kind == kind
    ]


def _run(state, players, stop, *, seed: int = 7):
    engine = Engine.from_state(state, seed=seed)
    run_until(engine, players, stop)
    return engine


def _hero_skill_instances(state, seat: int, skill_id: str) -> list:
    from sgs.skills import resolve_instances

    return [
        instance
        for instance in resolve_instances(state)
        if instance.owner == seat and instance.skill_id == skill_id
    ]


# ---------------------------------------------------------------------------
# 界关羽【武圣】②：方块【杀】无距离限制（TARGET_POOL 连续型效果）
# ---------------------------------------------------------------------------


def _wusheng_state(hand: tuple[int, ...]):
    """4 人环：座位 0 = 界关羽（手牌 ``hand``），座位 2 在**攻击范围之外**（距离 2）。"""
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=hand, hero="jie_guanyu"),
            SeatSpec(),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=deck_excluding(PACK, *hand),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )


def test_a_diamond_slash_reaches_beyond_the_attack_range_for_jie_guanyu():
    """正面：方块【杀】的目标池 = 全部其他存活角色（无视"距离 ≤ 攻击范围"）。"""
    diamond_slash = _first(type_id="slash", suit=Suit.DIAMOND.value)
    state = _wusheng_state((diamond_slash,))
    assert distance(state, 0, 2) == 2, "4 人环上座位 0 到 2 的距离 = 2 > 攻击范围 1"

    pool = check_targets(state, 0, state.card(diamond_slash))

    assert 2 in pool, "方块【杀】无距离限制 ⇒ 座位 2 进池"


def test_a_heart_slash_keeps_the_attack_range_limit():
    """反例：花色不是方块 ⇒ 距离判据照旧（无距离限制只属于方块【杀】）。"""
    heart_slash = _first(type_id="slash", suit=Suit.HEART.value)
    state = _wusheng_state((heart_slash,))

    pool = check_targets(state, 0, state.card(heart_slash))

    assert 2 not in pool, "红桃【杀】不享受【武圣】②的无距离限制"
    assert 1 in pool


def test_the_jie_wusheng_still_converts_a_red_card_into_a_slash():
    """①与标准版逐字相同：红牌当【杀】（界关羽的实例上在同一处声明）。"""
    red = _first(type_id="peach", color=Color.RED)
    state = _wusheng_state((red,))

    offers = conversion_offers(state, 0, "slash")

    assert (red, JIE_WUSHENG) in offers


def test_losing_jie_wusheng_removes_the_no_distance_effect_at_once():
    """连续型效果不落状态：失去【武圣】⇒ 目标池立刻回到基线（D9 / 票面验收 2）。"""
    diamond_slash = _first(type_id="slash", suit=Suit.DIAMOND.value)
    state = _wusheng_state((diamond_slash,))
    engine = Engine.from_state(state, seed=1)
    assert 2 in check_targets(state, 0, state.card(diamond_slash))

    engine.lose_skill(0, JIE_WUSHENG)

    assert 2 not in check_targets(state, 0, state.card(diamond_slash)), (
        "实例没了，查询期的目标池修正随之消失"
    )


def test_suppressing_jie_wusheng_also_removes_the_no_distance_effect():
    """失效（实例仍在、被挡）与失去同一条读取路径：效果从**活着的实例**算。"""
    diamond_slash = _first(type_id="slash", suit=Suit.DIAMOND.value)
    state = _wusheng_state((diamond_slash,))
    engine = Engine.from_state(state, seed=1)

    engine.suppress_skills(0, YIJUE)

    assert 2 not in check_targets(state, 0, state.card(diamond_slash))


def test_the_hand_prohibition_blocks_use_and_play_but_not_reforge():
    """裁定边界（`06` §5「程序化约定与偏离一手」）：只挡"使用 / 打出手牌"。

    重铸、弃置、技能发动都不是"使用或打出"，被义绝者照常可以重铸（【铁索连环】）与发动
    技能——否则"不能使用或打出手牌"会顺手禁掉牌面没写的东西。
    """
    pack = load_content_pack(deck_profile="standard_ex_160")
    chain = next(
        card_id
        for card_id, card in enumerate(pack.deck.cards)
        if behavior_for(card).reforgeable
    )
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hand=(chain,), hero="jie_guanyu"),
            SeatSpec(),
        ],
        deck=tuple(
            card_id
            for card_id in range(len(pack.deck.cards))
            if card_id != chain
        ),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=1)
    before = legal_actions_for(state, 0, QueryKind.PLAY_PHASE, answers_seq=1)
    assert any(isinstance(action, UseCard) for action in before), "构造：本来能使用这张牌"

    engine.add_hand_card_prohibition(0, YIJUE)

    after = legal_actions_for(state, 0, QueryKind.PLAY_PHASE, answers_seq=1)
    assert not any(isinstance(action, UseCard) for action in after), "使用手牌被挡"
    assert any(isinstance(action, Reforge) for action in after), "重铸不是使用，照常"


# ---------------------------------------------------------------------------
# 界马超【马术】：与标准版逐字相同（连续型 DISTANCE −1）
# ---------------------------------------------------------------------------


def test_jie_mashu_drops_the_subject_side_distance_by_one():
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jie_machao"), SeatSpec(), SeatSpec(), SeatSpec()],
        deck=tuple(range(len(PACK.deck.cards))),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )

    assert distance(state, 0, 2) == 1, "马术：主体侧 −1（2 → 1）"
    assert distance(state, 2, 0) == 2, "别人算到他的距离不变（方向性）"


def test_losing_jie_mashu_returns_the_distance_to_the_baseline():
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jie_machao"), SeatSpec(), SeatSpec(), SeatSpec()],
        deck=tuple(range(len(PACK.deck.cards))),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=1)
    assert distance(state, 0, 2) == 1

    engine.lose_skill(0, JIE_MASHU)

    assert distance(state, 0, 2) == 2, "失去【马术】⇒ 距离回到基线"


# ---------------------------------------------------------------------------
# 界关羽【义绝】：三段流水线 + 红 / 黑分叉
# ---------------------------------------------------------------------------


def _yijue_state(
    *,
    owner_hand: tuple[int, ...],
    target_hand: tuple[int, ...],
    target_hp: int = 4,
    target_equip: tuple[int, ...] = (),
):
    """两人局：座位 0 = 界关羽、座位 1 = 关羽（有非锁定【武圣】，好观测失效）。"""
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=owner_hand, hero="jie_guanyu"),
            SeatSpec(
                hand=target_hand, hero="guanyu", hp=target_hp, equip=target_equip
            ),
        ],
        deck=deck_excluding(PACK, *owner_hand, *target_hand, *target_equip),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )


def _yijue_player(cost: int, target: int, *, heal: bool, extra_action=None):
    """座位 0 的脚本：发动义绝 → 弃 ``cost`` → 选 ``target`` →（红）选回复 / 不回复。"""

    def handler(query):
        if query.kind == QueryKind.PLAY_PHASE:
            action = _activate(query, YIJUE)
            if action is not None:
                return action
            if extra_action is not None:
                return extra_action(query)
            return _find(query, lambda action: isinstance(action, EndPhase))
        if query.kind == QueryKind.SELECT_CARDS:
            return _pick(query, (cost,))
        if query.kind == QueryKind.SELECT_OPTION:
            if str(query.skill_id).endswith(":seat"):
                return _seat_option(query, target)
            if query.skill_id == "yijue:heal":
                return _option(query, YIJUE_HEAL if heal else "skip")
        return None

    return Scripted(handler)


def _reveal_player(card_id: int):
    """座位 1 的脚本：只应答"展示一张手牌"那一步。"""

    def handler(query):
        if query.kind == QueryKind.SELECT_CARDS:
            return _pick(query, (card_id,))
        return None

    return Scripted(handler)


def test_yijue_black_reveal_suppresses_skills_prohibits_hand_cards_and_boosts_heart_slash():
    """黑色分支：三条效果逐一可观测（失效记录 / 手牌禁令 / 红桃【杀】+1）。"""
    cost = _first(type_id="peach")
    black = _first(type_id="dismantlement", color=Color.BLACK)
    dodge = _first(type_id="dodge")  # 目标手里有【闪】，但本回合它不能打出
    heart_slash = _first(type_id="slash", suit=Suit.HEART.value)
    equip_card = _first(type_id="serpent_spear")
    assert len({cost, black, dodge, heart_slash, equip_card}) == 5

    state = _yijue_state(
        owner_hand=(cost, heart_slash),
        target_hand=(black, dodge),
        target_equip=(equip_card,),
    )
    assert conversion_offers(state, 1, "slash"), "构造保证：目标的红【闪】本来能当【杀】"

    def owner_extra(query):
        # 义绝结算完后，同一个出牌阶段再用红桃【杀】打目标（义绝是"本回合"加伤）。
        return _use_at(query, heart_slash, (1,))

    players = [
        _yijue_player(cost, 1, heal=False, extra_action=owner_extra),
        _reveal_player(black),
    ]
    engine = _run(state, players, lambda e: e.state.player(1).hp == 2)

    # ① 失效：一条座位级记录（施加者 = 义绝），非锁定【武圣】不再产出。
    suppress = _deltas(engine, "skill_suppress")
    assert [(record.seat, record.skill_id, record.suppressed) for record in suppress] == [
        (1, YIJUE, True)
    ]
    assert conversion_offers(state, 1, "slash") == (), "武圣被挡 ⇒ 转化候选消失"
    assert not _hero_skill_instances(state, 1, "hero.guanyu.wusheng")
    assert _hero_skill_instances(state, 1, "equip.serpent_spear"), (
        "义绝也不作用于装备牌带来的技能"
    )

    # 票面验收 1：失效之后**再获得**的技能也被挡（座位级谓词，不逐技能展开）。
    assert engine.grant_skill(1, "hero.zhaoyun.longdan") is True
    assert not _hero_skill_instances(state, 1, "hero.zhaoyun.longdan"), (
        "后获得的非锁定技同一条记录一并挡住"
    )

    # ② 不能使用或打出手牌：本票裁定——**也挡住响应**，目标的【闪】候选整个消失。
    assert state.player(1).hand_card_prohibited is True
    dodge_queries = _queries(engine, QueryKind.DODGE.value)
    assert dodge_queries, "【杀】仍开【闪】窗口"
    assert all(
        not any(isinstance(action, UseCard) for action in query.legal_actions)
        for query in dodge_queries
    ), "被义绝者连【闪】都不能打出（响应 = 打出）"

    # ③ 红桃【杀】对其伤害 +1：1（基础）+ 1（义绝）= 2。
    assert state.player(1).hp == 2

    # 展示是公开事实（牌留在对方手里：黑色分支不获得）。
    reveals = _deltas(engine, "card_reveal")
    assert [(record.seat, record.card.card_id) for record in reveals] == [(1, black)]
    assert black in state.player(1).hand


def test_yijue_red_gives_the_revealed_card_and_may_heal_the_target():
    """红色分支：你**获得**展示的牌，且**可以**令其回复 1 点体力。"""
    cost = _first(type_id="slash")
    red = _first(type_id="peach", suit=Suit.HEART.value)
    assert cost != red

    state = _yijue_state(
        owner_hand=(cost,), target_hand=(red,), target_hp=3
    )
    players = [_yijue_player(cost, 1, heal=True), _reveal_player(red)]
    engine = _run(state, players, lambda e: e.state.player(1).hp == 4)

    heals = [
        query
        for query in _queries(engine, QueryKind.SELECT_OPTION.value)
        if query.skill_id == "yijue:heal"
    ]
    assert len(heals) == 1, "红色分支只问一次「是否回复」"
    assert tuple(heals[0].options) == YIJUE_HEAL_OPTIONS, "选项闭集由技能定义声明"

    assert red in state.player(0).hand, "获得的牌进了你的手牌"
    assert red not in state.player(1).hand
    assert state.player(1).hp == 4, "回复 1 点（3 → 4）"
    assert not _deltas(engine, "skill_suppress"), "红色分支不产生失效"
    assert state.player(1).hand_card_prohibited is False
    hp_changes = [record for record in _deltas(engine, "hp_change")]
    assert [record.amount for record in hp_changes] == [1]


def test_yijue_red_heal_is_optional():
    """反例："可以令其回复"⇒ 选不回复时只获得牌、体力不动。"""
    cost = _first(type_id="slash")
    red = _first(type_id="peach", suit=Suit.HEART.value)

    state = _yijue_state(owner_hand=(cost,), target_hand=(red,), target_hp=3)
    players = [_yijue_player(cost, 1, heal=False), _reveal_player(red)]
    engine = _run(state, players, lambda e: red in e.state.player(0).hand)

    assert state.player(1).hp == 3, "放弃回复"
    assert not _deltas(engine, "hp_change"), "一次体力变化都没有"


def test_yijue_black_does_not_gain_the_revealed_card():
    """反例（黑色分支）：展示的牌留在原主手里，不获得、不移动。"""
    cost = _first(type_id="slash")
    black = _first(type_id="dismantlement", color=Color.BLACK)

    state = _yijue_state(owner_hand=(cost,), target_hand=(black,))
    players = [_yijue_player(cost, 1, heal=False), _reveal_player(black)]
    _run(
        state,
        players,
        lambda e: any(
            getattr(record, "delta_type", None) == "skill_suppress"
            for record in e.records
        ),
    )

    assert black in state.player(1).hand
    assert black not in state.player(0).hand


# ---------------------------------------------------------------------------
# 座位级"不能使用或打出手牌"的**来源**（skill-display 票 00）
#
# 单一存储 = ``Player.hand_card_prohibition_sources``（施加者的技能 id，有序去重），
# ``hand_card_prohibited`` 降为派生只读属性 ⇒ ``effects/actions.py`` 与票 04 的三条既有
# 布尔断言一字不改。义绝与雄乱是两个施加者，故同一座位可以被两条技能同时命中。
# ---------------------------------------------------------------------------

XIONGLUAN = "hero.zhangxiu.xiongluan"
"""张绣【雄乱】的全限定技能 id（第二条禁令来源；它的主场在 ``test_hero_lei.py``）。"""


def _xiongluan_engine():
    """3 人局：座位 0 = 张绣发动【雄乱】打座位 1，返回到"已生效"的引擎。

    雄乱是**预发动**（清单渲得出、动作由 ``submit`` 交出——与 ``test_hero_lei.py`` 里
    它的主场同一驱动方式），故这里手工提交 ``ActivateSkill``；座位 1 的应答面 = 选人。
    """

    def handler(query):
        if query.kind == QueryKind.SELECT_OPTION:
            return _seat_option(query, 1)
        return None

    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="zhangxiu"), SeatSpec(), SeatSpec()],
        deck=deck_excluding(PACK),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    players = [Scripted(handler), PassPlayer(), PassPlayer()]
    run_queries(
        engine,
        players,
        lambda e: e.pending is not None
        and str(getattr(e.pending, "kind", "")) == "PLAY_PHASE",
    )
    query = engine.pending
    assert dict(query.preactivations).get(XIONGLUAN), "雄乱已翻预发动"
    engine.submit(
        ActivateSkill(skill_id=XIONGLUAN, choices=("seat:1",), answers_seq=query.seq)
    )
    run_queries(engine, players, lambda e: bool(e.state.player(0).sealed_zones))
    return engine


def test_the_hand_card_prohibition_records_its_source():
    """禁令记的是**施加者**：义绝 ⇒ 义绝 id、雄乱 ⇒ 雄乱 id；两条并存时按首次出现序。"""
    cost = _first(type_id="slash")
    black = _first(type_id="dismantlement", color=Color.BLACK)
    state = _yijue_state(owner_hand=(cost,), target_hand=(black,))
    engine = _run(
        state,
        [_yijue_player(cost, 1, heal=False), _reveal_player(black)],
        lambda e: e.state.player(1).hand_card_prohibited,
    )

    assert state.player(1).hand_card_prohibition_sources == (YIJUE,)

    xiongluan = _xiongluan_engine()
    assert xiongluan.state.player(1).hand_card_prohibition_sources == (XIONGLUAN,)

    # 同回合两条都命中同一座位：两个元素、按**首次出现序**，布尔语义不变。
    assert engine.add_hand_card_prohibition(1, XIONGLUAN) is True
    assert state.player(1).hand_card_prohibition_sources == (YIJUE, XIONGLUAN)
    assert state.player(1).hand_card_prohibited is True

    # 幂等：同一来源重复写不改状态（"已含该来源返回 False"）。
    assert engine.add_hand_card_prohibition(1, XIONGLUAN) is False
    assert state.player(1).hand_card_prohibition_sources == (YIJUE, XIONGLUAN)


def test_clearing_one_prohibition_keeps_the_other():
    """逐来源清除：清掉义绝那条，雄乱那条与布尔仍成立；再清雄乱 ⇒ 禁令整体解除。"""
    state = _yijue_state(owner_hand=(), target_hand=())
    engine = Engine.from_state(state, seed=1)
    assert engine.add_hand_card_prohibition(1, YIJUE) is True
    assert engine.add_hand_card_prohibition(1, XIONGLUAN) is True
    assert state.player(1).hand_card_prohibition_sources == (YIJUE, XIONGLUAN)

    assert engine.clear_hand_card_prohibitions(1, YIJUE) is True
    assert state.player(1).hand_card_prohibition_sources == (XIONGLUAN,), (
        "只清指定的那一条来源"
    )
    assert state.player(1).hand_card_prohibited is True, "另一条还在 ⇒ 仍不能使用或打出手牌"
    assert engine.clear_hand_card_prohibitions(1, YIJUE) is False, "已清的来源再清是幂等的"

    assert engine.clear_hand_card_prohibitions(1, XIONGLUAN) is True
    assert state.player(1).hand_card_prohibition_sources == ()
    assert state.player(1).hand_card_prohibited is False

    # ``source=None`` = 全清（"禁令整体到期"的口子），与逐来源清同一入口。
    assert engine.add_hand_card_prohibition(1, YIJUE) is True
    assert engine.add_hand_card_prohibition(1, XIONGLUAN) is True
    assert engine.clear_hand_card_prohibitions(1) is True
    assert state.player(1).hand_card_prohibition_sources == ()
    assert engine.clear_hand_card_prohibitions(1) is False, "本来就空 ⇒ 零动作"


def test_two_hand_card_prohibitions_coexist():
    """义绝与雄乱命中同一座位时两条来源并存、雄乱的标签照画（skill-display 票 07 / A5）。

    三段，每段一条判据：

    1. **来源有序去重**：先走**真引擎路径**落义绝（黑：弃一张 → 目标展示一张黑牌），再落
       雄乱 ⇒ ``("hero.jie_guanyu.yijue", "hero.zhangxiu.xiongluan")``，按首次出现序；
    2. **标签按「成员」判、不按「第一条」判**：义绝那条来源排在前，雄乱的标签照样出现
       （若构造器写成 ``sources[0] ==`` / ``sources == (XIONGLUAN,)``，本段就红）；只清掉
       义绝那条来源 ⇒ 雄乱的标签**还在**、布尔仍成立；
    3. **一起清**：``_clear_turn_effects`` ⇒ 两条来源都空 ⇒ 这个座位上一个标签都不剩
       （A12：派生式，没有清除事件）。

    ⚠️ 两条来源**同回合并存**在真对局里到不了：两个"本回合"分属两名角色的回合（雄乱在
    张绣的回合落、回合末清），故第 2 段用引擎的写入口 ``add_hand_card_prohibition`` 复合
    ——与 ``test_the_hand_card_prohibition_records_its_source`` 同一手法。

    ⚠️ **义绝自己的标签**（``{"tag": "yijue", "label": "义绝"}``）由票 08 的登记补上（本票
    只落雄乱那一条）；故这里对标签的断言写成**集合成员**而不是整份 ``hero_tags`` 相等 ⇒
    票 08 落地后两个标签并列，本用例**不用改**。判据两侧互不遮挡正是本票 Q12a 要钉的。
    """
    from types import SimpleNamespace

    from sgs_web.projection import visible_snapshot

    cost = _first(type_id="slash")
    black = _first(type_id="dismantlement", color=Color.BLACK)
    state = _yijue_state(owner_hand=(cost,), target_hand=(black,))
    engine = _run(
        state,
        [_yijue_player(cost, 1, heal=False), _reveal_player(black)],
        lambda e: e.state.player(1).hand_card_prohibited,
    )
    session = SimpleNamespace(engine=engine, human_seat=0, pack=PACK)

    def hero_tags(seat: int) -> list[dict]:
        return visible_snapshot(session)["players"][seat]["hero_tags"]

    xiongluan_tag = {"tag": "xiongluan", "label": "雄乱"}
    assert state.player(1).hand_card_prohibition_sources == (YIJUE,), (
        "前置：义绝先命中座位 1（真引擎路径）"
    )
    assert xiongluan_tag not in hero_tags(1), (
        "前置：只有义绝那一条来源 ⇒ 雄乱的标签不画"
    )

    # 同回合再来一条来源（雄乱打同一座位）：两条并存、雄乱照画。
    assert engine.add_hand_card_prohibition(1, XIONGLUAN) is True
    assert state.player(1).hand_card_prohibition_sources == (YIJUE, XIONGLUAN), (
        "有序去重：两条来源按首次出现序并存，不是互相覆盖"
    )
    assert state.player(1).hand_card_prohibited is True
    assert xiongluan_tag in hero_tags(1), (
        "两条来源并存时雄乱的标签照画（判据是成员关系，不是「第一条 / 唯一一条」）"
    )
    assert all(tag["tag"] != "xiongluan" for tag in hero_tags(0)), (
        "雄乱画在**目标**身上：界关羽自己的座位（0）没有它"
    )

    # 只清义绝那一条 ⇒ 雄乱的标签不受影响（两侧判据互相独立）。
    assert engine.clear_hand_card_prohibitions(1, YIJUE) is True
    assert state.player(1).hand_card_prohibition_sources == (XIONGLUAN,)
    assert state.player(1).hand_card_prohibited is True, "另一条还在 ⇒ 仍不能使用或打出手牌"
    assert xiongluan_tag in hero_tags(1), "清掉别人的来源 ⇒ 雄乱的标签**还在**"

    # 回合末一起清（两条来源同一收尾点）⇒ 标签全部消失。
    engine._clear_turn_effects()
    assert state.player(1).hand_card_prohibition_sources == ()
    assert xiongluan_tag not in hero_tags(1), "回合结束 ⇒ 雄乱的标签消失（派生式）"
    assert hero_tags(1) == [], "座位 1 上一条标签都不剩"


# ---------------------------------------------------------------------------
# 界关羽【义绝】的座位标签：黑色分支画在目标身上、红色分支不画（skill-display 票 08）
# ---------------------------------------------------------------------------


def test_yijue_marks_its_black_branch_target_until_turn_end():
    """黑色分支生效期间在**目标**座位画「义绝」，界关羽自己没有；回合末消失（票 08 / A6）。

    四条口径各一条断言（spec §5 第 08 行 / Q7⑥ / Q12a / A12）：

    - **落座位 = 目标**：黑色分支命中座位 1（被指定的那名角色）⇒ 那块武将块上恰好
      ``{"tag": "yijue", "label": "义绝"}``；发动者界关羽自己（座位 0）没有——它是画在
      别人身上的标签（``BadgeScope.ANY_SEAT``）。
    - **只写技能名**：载荷恰好 ``tag`` / ``label`` 两键，**没有** ``parts``（Q7⑥：布尔类
      标签不写效果；Q14″A：``parts`` 只在需要上色时出现）。
    - **绑禁令**（Q8/Q12a）：判据读 ``Player.hand_card_prohibition_sources``；黑色分支另落
      的 ``suppressed_skills`` / ``heart_slash_bonus_against`` **不**参与显示（两侧独立性由
      ``test_the_badge_follows_the_prohibition_not_the_suppression`` 单独钉）。
    - **生命周期是派生式**（A12）：回合末禁令来源清空 ⇒ **下一次投影**里标签就没了；全程
      没有"清除事件"、没有新 delta。

    驱动走**真引擎路径**（三步流水线 + 由目标展示一张黑牌），读口走**真产出路径**
    （``visible_snapshot`` → ``players[].hero_tags``）。
    """
    from types import SimpleNamespace

    from sgs_web.projection import visible_snapshot

    cost = _first(type_id="slash")
    black = _first(type_id="dismantlement", color=Color.BLACK)
    state = _yijue_state(owner_hand=(cost,), target_hand=(black,))
    players = [_yijue_player(cost, 1, heal=False), _reveal_player(black)]
    engine = _run(state, players, lambda e: e.state.player(1).hand_card_prohibited)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=PACK)

    def hero_tags(seat: int) -> list[dict]:
        return visible_snapshot(session)["players"][seat]["hero_tags"]

    assert state.player(1).hand_card_prohibition_sources == (YIJUE,), (
        "前置：黑色分支把义绝记成禁令来源（票 00 的读口）"
    )
    assert hero_tags(1) == [{"tag": "yijue", "label": "义绝"}], (
        "黑色分支生效期间，**目标座位**的武将块上常驻「义绝」"
    )
    assert "parts" not in hero_tags(1)[0], (
        "布尔类标签只写技能名（Q7⑥），不需要上色 ⇒ 不带 parts（Q14″A）"
    )
    assert all(tag["tag"] != "yijue" for tag in hero_tags(0)), (
        "发动者（界关羽，座位 0）自己没有这条标签"
    )

    # 回合末：禁令来源清空 ⇒ 下一次投影里标签消失（派生式，没有清除事件）。
    _advance(engine, players, lambda e: e.state.turn_seat != 0)
    assert state.player(1).hand_card_prohibition_sources == (), (
        "前置：回合末把禁令来源一起清掉"
    )
    assert hero_tags(1) == [], "回合结束 ⇒ 目标座位上的「义绝」消失"


def test_yijue_red_branch_leaves_no_badge():
    """红色分支**任何座位都不画**「义绝」：它没有本回合持续状态（票 08 / A6 的后半句）。

    "令其回复 1 点体力"是一次性结算（``_yijue_effect`` 的红分支只搬牌 + 推一次回复），
    故 Q12a 的"绑禁令"在红分支上读出来是空集。这条钉的是"红分支没有持续状态"这件事：
    若构造器改读 ``suppressed_skills``、``heart_slash_bonus_against`` 或"本回合发动过"
    之类**别的**记录，本条就会红（红分支那三格全空，唯一可能被读到的只有帧私有键）。
    """
    from types import SimpleNamespace

    from sgs_web.projection import visible_snapshot

    cost = _first(type_id="slash")
    red = _first(type_id="peach", suit=Suit.HEART.value)
    state = _yijue_state(owner_hand=(cost,), target_hand=(red,), target_hp=3)
    players = [_yijue_player(cost, 1, heal=True), _reveal_player(red)]
    engine = _run(state, players, lambda e: e.state.player(1).hp == 4)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=PACK)

    # 前置：红分支真的走完了（获得展示的牌 + 回复 1 点），不是"没发动 / 半路停住"。
    assert red in state.player(0).hand, "前置：红分支把展示的牌交给发动者"
    assert state.player(1).hp == 4, "前置：红分支的『回复 1 点』已结算"
    assert not state.player(1).suppressed_skills, "前置：红分支不落失效记录"
    assert state.player(1).hand_card_prohibition_sources == (), (
        "前置：红分支不落禁令来源"
    )
    assert state.player(0).hand_card_prohibition_sources == ()

    every_tag = [
        tag
        for player in visible_snapshot(session)["players"]
        for tag in player["hero_tags"]
    ]
    assert every_tag == [], (
        "红色分支没有本回合持续状态 ⇒ **任何座位**都不画「义绝」"
    )


def test_the_badge_follows_the_prohibition_not_the_suppression():
    """标签绑的是**禁令**，不是失效：只清一边、看另一边的反应（票 08 / Q12a / A6）。

    黑色分支一次落三条座位级记录（``suppressed_skills`` /
    ``hand_card_prohibition_sources`` / ``heart_slash_bonus_against``），用户裁定显示**只绑
    禁令**。三段落点，第 2 / 3 段各自能单独变红：

    1. **前置**：三条记录都在（失效一条 + 禁令一条 + 加伤目标）；
    2. 只清禁令来源（两条失效记录一字不动）⇒ 标签**消失**（读 ``suppressed_skills`` 的实现
       在这一段还画 ⇒ 红）；
    3. 反向：禁令回来、只清失效记录 ⇒ 标签**还在**（读"本回合发动过 / 失效"的实现在这一段
       不画 ⇒ 红）。

    逐来源清除走引擎入口 ``clear_hand_card_prohibitions``；``suppressed_skills`` 没有"逐来源
    清"的公开口子（唯一清点是回合末 ``_clear_turn_effects``），故第 3 段按既有测试的姿态直接
    清那个列表字段（``tests/test_web.py`` 的父荫用例同一手法）。
    """
    from types import SimpleNamespace

    from sgs_web.projection import visible_snapshot

    cost = _first(type_id="slash")
    black = _first(type_id="dismantlement", color=Color.BLACK)
    state = _yijue_state(owner_hand=(cost,), target_hand=(black,))
    engine = _run(
        state,
        [_yijue_player(cost, 1, heal=False), _reveal_player(black)],
        lambda e: e.state.player(1).hand_card_prohibited,
    )
    session = SimpleNamespace(engine=engine, human_seat=0, pack=PACK)

    def hero_tags(seat: int) -> list[dict]:
        return visible_snapshot(session)["players"][seat]["hero_tags"]

    yijue_tag = {"tag": "yijue", "label": "义绝"}

    # 1. 前置：黑色分支的三条记录各就各位。
    assert [record.skill_id for record in state.player(1).suppressed_skills] == [YIJUE]
    assert state.player(1).hand_card_prohibition_sources == (YIJUE,)
    assert state.player(0).heart_slash_bonus_against == [1]
    assert yijue_tag in hero_tags(1), "前置：三条都在 ⇒ 标签在"

    # 2. 只清**禁令**来源（失效记录不动）⇒ 标签消失。
    assert engine.clear_hand_card_prohibitions(1, YIJUE) is True
    assert [record.skill_id for record in state.player(1).suppressed_skills] == [YIJUE], (
        "这一段只清禁令：失效记录必须原样留着，否则本段就分不开两条判据"
    )
    assert state.player(1).hand_card_prohibited is False, "前置：布尔随来源一起落"
    assert yijue_tag not in hero_tags(1), (
        "禁令来源没了 ⇒ 标签消失（哪怕失效记录还在）"
    )

    # 3. 反向：禁令回来、只清**失效**记录 ⇒ 标签还在。
    assert engine.add_hand_card_prohibition(1, YIJUE) is True
    assert yijue_tag in hero_tags(1)
    state.player(1).suppressed_skills.clear()
    assert yijue_tag in hero_tags(1), (
        "标签绑的是禁令、不是失效：失效记录清掉之后标签照样在"
    )


# ---------------------------------------------------------------------------
# 界马超【铁骑】：失效 + 判定 + 由目标决定是否弃同花色牌
# ---------------------------------------------------------------------------


def _tieqi_state(
    *,
    target_hand: tuple[int, ...],
    judge_card: int,
    target_hero: str = "guanyu",
    target_equip: tuple[int, ...] = (),
):
    """座位 0 = 界马超（一手【杀】在后）、座位 1 = 关羽。

    牌堆顶部三张 = 摸牌阶段的两张 + 判定牌（构造局面靠"摸两张后正好轮到判定牌"定位）。
    """
    slash = _first(type_id="slash", suit=Suit.SPADE.value)
    fillers = [
        card_id
        for card_id in range(len(PACK.deck.cards))
        if card_id not in (slash, judge_card, *target_hand, *target_equip)
    ]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_machao"),
            SeatSpec(hand=target_hand, hero=target_hero, equip=target_equip),
        ],
        deck=(fillers[0], fillers[1], judge_card, *fillers[2:]),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    return state, slash


def _tieqi_owner(slash: int, *, activate: bool = True):
    def handler(query):
        if query.kind == QueryKind.PLAY_PHASE:
            action = _use_at(query, slash, (1,))
            if action is not None:
                return action
            return _find(query, lambda action: isinstance(action, EndPhase))
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == JIE_TIEQI:
            if not activate:
                return _find(query, lambda action: isinstance(action, Pass))
            return _find(
                query,
                lambda action: isinstance(action, ActivateSkill)
                and action.skill_id == JIE_TIEQI,
            )
        return None

    return Scripted(handler)


def _tieqi_target(discard: int | None):
    """座位 1 的脚本：被问"弃不弃同花色牌"时选 ``discard``；``None`` = 不弃（Pass）。"""

    def handler(query):
        if query.kind == QueryKind.SELECT_CARDS:
            if discard is None:
                return _find(query, lambda action: isinstance(action, Pass))
            return _pick(query, (discard,))
        return None

    return Scripted(handler)


def _advance(engine, players, stop):
    """逐步推进到 ``stop(engine)`` 成立；可在**两次步骤之间**停（此时 ``pending is None``）。

    与 ``tests/test_hero_response_window.py`` 的 ``_advance`` 同形：``run_until`` 只在
    **询问点**检查停止条件，而"先停到出牌阶段、再给座位换手牌"必须停在 PLAY_START 之后、
    出牌阶段询问**之前**——否则那条询问是用旧手牌构造的。
    """
    for _ in range(20_000):
        if stop(engine):
            return engine
        if engine.pending is None:
            engine._step()
            if engine.finished:
                return engine
            continue
        query = engine.pending
        engine.submit(players[query.actor].respond(query))
    raise AssertionError("步数上限内没有到达停止条件")


def _park_and_seed(state, slash: int):
    """开到**出牌阶段开始**，再把座位 0 的手牌换成一张【杀】（避开摸牌阶段的随机性）。"""
    engine = Engine.from_state(state, seed=7)
    _advance(
        engine,
        [Scripted(), Scripted()],
        lambda e: ran_timing(e, Timing.PHASE_PLAY_START),
    )
    hand = engine.state.player(0).hand
    hand.clear()
    hand.append(slash)
    return engine


def test_jie_tieqi_suppresses_and_makes_an_unmatched_target_unresponsive():
    """判定花色 = 目标没有的牌 ⇒ **仍发**弃牌询问，但只有 Pass；答完不能使用【闪】。"""
    heart_judge = _first(type_id="peach", suit=Suit.HEART.value)
    # 【闪】在标准版全是红色；取一张**不是红桃**的【闪】：判定为红桃时它不满足"同花色"，
    # 而它本身仍是一个可用的【闪】——正好用来钉"不能使用【闪】"。
    dodge = _first(type_id="dodge", suit=Suit.DIAMOND.value)
    state, slash = _tieqi_state(target_hand=(dodge,), judge_card=heart_judge)

    engine = _park_and_seed(state, slash)
    assert conversion_offers(engine.state, 1, "slash") != (), "构造：武圣本来可用"

    _advance(
        engine,
        [_tieqi_owner(slash), _tieqi_target(None)],
        lambda e: not e.stack and e.state.player(1).hp == 3,
    )

    # 失效先于判定落地：目标座位拿到一条义绝式记录（这里施加者是铁骑）。
    suppress = _deltas(engine, "skill_suppress")
    assert [(record.seat, record.skill_id) for record in suppress] == [(1, JIE_TIEQI)]
    assert conversion_offers(engine.state, 1, "slash") == ()

    assert engine.state.player(1).hp == 3, "不能使用【闪】⇒ 照常受伤"
    assert _queries(engine, QueryKind.DODGE.value) == [], "没有【闪】窗口"

    # 信息面：没有同花色牌并不等于"没有选择"——仍要问，只是合法候选只有 Pass。
    discard_queries = [
        query for query in _queries(engine, QueryKind.SELECT_CARDS.value)
        if query.actor == 1
    ]
    assert len(discard_queries) == 1, "没有同花色牌也必须发弃牌询问"
    discard = discard_queries[0]
    assert discard.slots == (), "没有同花色牌 ⇒ 选择面为空"
    assert [action.kind for action in discard.legal_actions] == ["Pass"], (
        "空候选的询问只能放弃"
    )
    actions = [
        record.action
        for record in engine.records
        if record.kind == "action"
        and getattr(record.action, "answers_seq", None) == discard.seq
    ]
    assert len(actions) == 1 and actions[0].kind == "Pass", (
        "这条询问的应答也必须落进记录流"
    )


def test_jie_tieqi_does_not_suppress_an_equipped_skill():
    """用户裁定：铁骑只锁武将技能；目标装备的武器技能仍参与解析。"""
    heart_judge = _first(type_id="peach", suit=Suit.HEART.value)
    dodge = _first(type_id="dodge", suit=Suit.DIAMOND.value)
    equip_card = _first(type_id="serpent_spear")
    state, slash = _tieqi_state(
        target_hand=(dodge,), judge_card=heart_judge, target_equip=(equip_card,)
    )
    engine = _park_and_seed(state, slash)

    _advance(
        engine,
        [_tieqi_owner(slash), _tieqi_target(None)],
        lambda e: not e.stack and e.state.player(1).hp == 3,
    )

    remaining = {
        instance.skill_id
        for instance in resolve_instances(engine.state)
        if instance.owner == 1
    }
    assert "hero.guanyu.wusheng" not in remaining, "武将技能仍被铁骑锁住"
    assert "equip.serpent_spear" in remaining, "装备技能不被铁骑锁住"


def test_jie_tieqi_lets_the_target_discard_a_matching_card_to_keep_the_dodge_window():
    """弃一张同花色的牌 ⇒ 该目标仍可使用【闪】响应（正例，裁定"弃不弃由目标决定"）。"""
    heart_judge = _first(type_id="peach", suit=Suit.HEART.value)
    heart_card = _first(type_id="dismantlement", suit=Suit.HEART.value)
    dodge = _first(type_id="dodge")
    state, slash = _tieqi_state(target_hand=(heart_card, dodge), judge_card=heart_judge)

    engine = _park_and_seed(state, slash)
    target = _tieqi_target(heart_card)

    def target_with_dodge(query):
        answer = target.respond(query)
        if query.kind == QueryKind.DODGE:
            return _find(
                query,
                lambda action: isinstance(action, UseCard)
                and action.card.card_id == dodge,
            )
        return answer

    _advance(
        engine,
        [_tieqi_owner(slash), Scripted(target_with_dodge)],
        lambda e: not e.stack and _queries(e, QueryKind.DODGE.value),
    )

    # 这一问的应答者是**目标**（弃不弃由他决定），不是使用者。
    discard_queries = [
        query
        for query in _queries(engine, QueryKind.SELECT_CARDS.value)
        if query.actor == 1
    ]
    assert discard_queries, "目标被问到弃不弃同花色牌"
    assert all(query.spec.optional for query in discard_queries), "可以 Pass（不弃）"
    assert heart_card in engine.state.discard, "同花色牌被弃置"
    assert engine.state.player(1).hp == 4, "弃了 ⇒ 用【闪】抵消，不受伤"
    assert _deltas(engine, "skill_suppress")[0].skill_id == JIE_TIEQI, "失效仍然生效"


def test_jie_tieqi_target_can_pass_and_then_cannot_use_the_dodge():
    """反例（同一构造的另一侧）：目标选择**不弃** ⇒ 不能使用【闪】，照常受伤。"""
    heart_judge = _first(type_id="peach", suit=Suit.HEART.value)
    heart_card = _first(type_id="dismantlement", suit=Suit.HEART.value)
    dodge = _first(type_id="dodge")
    state, slash = _tieqi_state(target_hand=(heart_card, dodge), judge_card=heart_judge)

    engine = _park_and_seed(state, slash)

    _advance(
        engine,
        [_tieqi_owner(slash), _tieqi_target(None)],
        lambda e: not e.stack and e.state.player(1).hp == 3,
    )

    assert heart_card in engine.state.player(1).hand, "Pass = 不弃"
    assert engine.state.player(1).hp == 3
    assert _queries(engine, QueryKind.DODGE.value) == []


def test_jie_tieqi_suppression_happens_inside_the_use_frame_and_the_frame_still_settles():
    """在飞语义（D10）：失效发生在**已开始的【杀】**帧里，该帧照常结算完毕。

    票面验收 3：失效只影响此后**新产生**的解析——本用例同时钉住两半：正在结算的【杀】
    继续走完（目标掉血），而此后新产生的候选（目标的【武圣】转化）才被挡。
    """
    heart_judge = _first(type_id="peach", suit=Suit.HEART.value)
    # 【闪】在标准版全是红色；取一张**不是红桃**的【闪】：判定为红桃时它不满足"同花色"，
    # 而它本身仍是一个可用的【闪】——正好用来钉"不能使用【闪】"。
    dodge = _first(type_id="dodge", suit=Suit.DIAMOND.value)
    state, slash = _tieqi_state(target_hand=(dodge,), judge_card=heart_judge)

    engine = _park_and_seed(state, slash)

    _advance(
        engine,
        [_tieqi_owner(slash), _tieqi_target(None)],
        lambda e: not e.stack and e.state.player(1).hp == 3,
    )

    asserts = [
        record
        for record in engine.records
        if record.kind == "frame"
        and record.frame_kind.value == "USE"
    ]
    pushes = [record for record in asserts if record.op == "push"]
    pops = [record for record in asserts if record.op == "pop"]
    assert len(pushes) == 1 and len(pops) == 1, "本次【杀】只有一个 USE 帧，且正常出栈"
    suppress = _deltas(engine, "skill_suppress")[0]
    assert suppress.frame_id == pushes[0].frame_id, (
        "失效记录落在**正在结算的 USE 帧**里（在飞语义的观测点）"
    )
    assert engine.state.player(1).hp == 3, "在飞的【杀】结算没有被失效打断"
    assert conversion_offers(engine.state, 1, "slash") == (), "此后新产生的解析才被挡"


# ---------------------------------------------------------------------------
# 界张飞【替身】：限定技（整局一次）——§十九 L2091–L2097、§四 L350–L355
#
# 【替身】= 准备阶段，你可以将体力回复至体力上限，摸以此法回复的体力值数张牌。
# 类型是**限定技**（`SkillType.LIMITED`，规则 §4.12）：整局只能发动一次。它与锁定 / 非锁定
# 正交——本技能的技能面写"你可以"，故仍是**非锁定**（发动要先问"Do you want to"）。
#
# "已用"落 per-instance 的 ``GameState.skill_state``（票 04 建好的"已用"键位），与 A 族
# 的阶段位共用一个位图；出牌阶段复位只清阶段位，整局位保留（票 05 把复位收窄）。
# ---------------------------------------------------------------------------

TISHEN = "hero.jie_zhangfei.tishen"
"""界张飞【替身】的全限定技能 id。"""

JIE_PAOXIAO = "hero.jie_zhangfei.paoxiao"
"""界张飞【咆哮】的全限定技能 id（§十九 L2091–L2094）。"""


def _zhangfei_state(
    *,
    hp: int = 4,
    hand: tuple[int, ...] = (),
    target_hand: tuple[int, ...] = (),
    target_hp: int = 4,
):
    """两人局：座位 0 = 界张飞（体力 ``hp``），座位 1 = 无武将（体力 ``target_hp``）。"""
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=hp, hand=hand, hero="jie_zhangfei"),
            SeatSpec(hp=target_hp, hand=target_hand),
        ],
        deck=deck_excluding(PACK, *hand, *target_hand),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )


def _tishen_player(*, activate: bool = True):
    """座位 0 的脚本：见到【替身】的"是否发动"就按 ``activate`` 应答，其余走最小应答。"""

    def handler(query):
        if query.kind == QueryKind.SKILL_ACTIVATION.value and query.skill_id == TISHEN:
            if activate:
                return _activate(query, TISHEN)
            return _find(query, lambda action: isinstance(action, Pass))
        return None

    return Scripted(handler)


def _tishen_queries(engine) -> list:
    """记录流里【替身】的"是否发动"询问（按出现序）。"""
    return [
        query
        for query in _queries(engine, QueryKind.SKILL_ACTIVATION.value)
        if query.skill_id == TISHEN
    ]


def test_tishen_heals_to_the_max_and_draws_the_healed_cards():
    """正例：体力 1 ⇒ 回复至上限 4（以此法回复 3），**先摸 3 张**，摸牌阶段再摸 2 张。"""
    engine = Engine.from_state(_zhangfei_state(hp=1), seed=7)
    run_queries(
        engine,
        [_tishen_player(), PassPlayer()],
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE.value,
    )

    player = engine.state.player(0)
    assert player.hp == 4, "将体力回复至体力上限"
    assert len(player.hand) == 5, "以此法回复 3 点 ⇒ 摸 3 张；摸牌阶段再摸 2 张"
    assert limited_skill_used(engine.state, 0, TISHEN) is True, "发动后落整局已用位"


def test_tishen_asks_only_once_in_the_whole_game():
    """验收 1：首次可发动；**第二次准备阶段不再出现询问**（整局一次）。

    跑完三个回合（界张飞的第二次准备阶段在第三个回合）断言"询问序列里没有第二次"。
    """
    engine = Engine.from_state(_zhangfei_state(hp=2), seed=7)
    run_turns(engine, [_tishen_player(), PassPlayer()], turns=3)

    assert len(_tishen_queries(engine)) == 1, "整局只发一次「是否发动」询问"
    assert engine.state.player(0).hp == 4, "第一次已回复至上限，第二次若又发动会露馅"


def test_declining_tishen_keeps_it_available():
    """反例（可选性）：答"不发动"⇒ 不落已用位，下一次准备阶段仍会问。"""
    engine = Engine.from_state(_zhangfei_state(hp=2), seed=7)
    run_turns(engine, [_tishen_player(activate=False), PassPlayer()], turns=3)

    assert len(_tishen_queries(engine)) == 2, "放弃不消耗限定技"
    assert engine.state.player(0).hp == 2, "没发动就一点体力都没回"
    assert limited_skill_used(engine.state, 0, TISHEN) is False


def test_a_used_limited_skill_survives_phase_resets_and_suppression():
    """"已用"是**整局**位：出牌阶段复位与技能失效都不能让它复活（票 04 的解析顺序）。"""
    engine = Engine.from_state(_zhangfei_state(hp=2), seed=7)
    run_turns(engine, [_tishen_player(), PassPlayer()], turns=3)
    assert limited_skill_used(engine.state, 0, TISHEN) is True

    reset_phase_skill_state(engine.state)
    assert limited_skill_used(engine.state, 0, TISHEN) is True, (
        "PHASE_PLAY_START 的复位只清阶段位，不碰整局位（票 05 的复位收窄）"
    )

    engine.suppress_skills(0, YIJUE)
    prune_skill_state(engine.state)
    assert limited_skill_used(engine.state, 0, TISHEN) is True, (
        "失效 ≠ 来源消失；暂时失效的实例仍算活着（include_suppressed）"
    )


def test_the_used_state_round_trips_through_a_replay():
    """验收 2：录像重放后实例状态一致——"已用"不是记录流字段，而是同一条动作重建出来的。"""
    initial = _zhangfei_state(hp=2)
    engine = Engine.from_state(initial.model_copy(deep=True), seed=7)
    run_turns(engine, [_tishen_player(), PassPlayer()], turns=3)

    seed, tape = tape_from_journal(engine.records)
    replay = Engine.from_state(initial.model_copy(deep=True), seed=seed)
    for action in tape:
        while replay.pending is None and not replay.finished:
            replay._step()
        assert not replay.finished, "磁带在下一次询问前就用尽了"
        assert action.answers_seq == replay.pending.seq
        replay.submit(action)
    while replay.pending is None and not replay.finished:
        replay._step()

    assert replay.state.skill_state == engine.state.skill_state, "per-instance 状态逐键相等"
    assert limited_skill_used(replay.state, 0, TISHEN) is True
    assert len(_tishen_queries(replay)) == 1
    assert replay.journal() == engine.journal(), "重放的记录流逐字节相等"


# ---------------------------------------------------------------------------
# 界张飞【咆哮】②：被【闪】抵消后，本回合下一次【杀】造成伤害时，此伤害 +1
#
# 【咆哮】是**锁定技**（整条技能没有"你可以"）：①无次数限制沿用标准版同一条
# ``COUNT_LIMIT`` 回调；②是本票的"下一次"状态机：
#
# - **触发**：自己使用的【杀】被【闪】抵消（``SeamKind.SLASH_CANCELED``；
#   【闪】的"使用"由引擎判定，不认牌名）；
# - **消费**：本回合**第一个**由自己使用的【杀】造成的伤害事件；`伤害被抵消 / 未造成伤害
#   的那张【杀】不消费`（与【酒】"使用即消费"相反），非【杀】伤害不消费，
#   多目标【杀】只有第一个目标的本次伤害 +1；
# - **作用域**：本回合末清掉（与【义绝】的红桃【杀】加伤同一收尾点）。
# ---------------------------------------------------------------------------


def _paoxiao_owner(slashes: list[int]):
    """座位 0 的脚本：出牌阶段逐张使用 ``slashes`` 里的【杀】（目标座位 1），用光即结束。"""

    def handler(query):
        if query.kind == QueryKind.PLAY_PHASE.value and slashes:
            action = _use_at(query, slashes[0], (1,))
            if action is not None:
                slashes.pop(0)
                return action
        return None

    return Scripted(handler)


def _one_slash_per_turn(slashes: list[int]):
    """座位 0 的脚本：每个出牌阶段只用一张【杀】（模拟"本回合"的边界）。"""

    state = {"spent": False}

    def handler(query):
        if query.kind == QueryKind.PLAY_PHASE.value:
            if not state["spent"] and slashes:
                action = _use_at(query, slashes[0], (1,))
                if action is not None:
                    state["spent"] = True
                    slashes.pop(0)
                    return action
            state["spent"] = False
            return _find(query, lambda action: isinstance(action, EndPhase))
        if query.kind in (
            QueryKind.RESPOND.value,
            QueryKind.DODGE.value,
            QueryKind.PEACH.value,
        ):
            return _decline(query)
        return None

    return Scripted(handler)


def _dodge_player(*dodges: int):
    """座位 1 的脚本：按序打出给定的【闪】；没有可打 / 其它询问一律放弃。"""

    pending = list(dodges)

    def handler(query):
        if query.kind == QueryKind.DODGE.value and pending:
            card_id = pending[0]
            action = _find(
                query,
                lambda action: isinstance(action, UseCard)
                and action.card.card_id == card_id,
            )
            if action is not None:
                pending.pop(0)
                return action
        return _decline(query)

    return Scripted(handler)


def test_paoxiao_boosts_the_next_slash_damage_after_a_dodge():
    """正面：第一张【杀】被【闪】抵消 ⇒ 第二张【杀】的伤害 1 + 1 = 2。"""
    slash1, slash2 = _cards("slash")[:2]
    dodge = _cards("dodge")[0]
    engine = Engine.from_state(
        _zhangfei_state(hand=(slash1, slash2), target_hand=(dodge,)), seed=7
    )

    run_until(
        engine,
        [_paoxiao_owner([slash1, slash2]), _dodge_player(dodge)],
        lambda e: e.state.player(1).hp == 2,
    )

    assert engine.state.player(1).hp == 2, "第二张【杀】造成 1 + 1 点伤害"
    assert slash1 in engine.state.discard and slash2 in engine.state.discard, "两张都用了"


def test_without_a_dodge_the_slash_is_plain_damage():
    """反例（触发条件）：没有【闪】抵消 ⇒ 伤害不加（+1 不是无条件常驻）。"""
    slash = _cards("slash")[0]
    engine = Engine.from_state(_zhangfei_state(hand=(slash,)), seed=7)

    run_until(
        engine,
        [_paoxiao_owner([slash]), _dodge_player()],
        lambda e: e.state.player(1).hp == 3,
    )

    assert engine.state.player(1).hp == 3, "普通【杀】1 点伤害"


def test_a_dodged_slash_does_not_consume_the_paoxiao_bonus():
    """消费语义：+1 只在**造成伤害**时消费——被抵消的第二张【杀】不消费它。

    第一张被抵消（挂上 +1）→ 第二张也被抵消（没造成伤害，不消费）→ 第三张命中 ⇒ 2 点。
    若按【酒】的"使用即消费"，第三张只会造成 1 点（本条会红）。
    """
    slash1, slash2, slash3 = _cards("slash")[:3]
    dodge1, dodge2 = _cards("dodge")[:2]
    engine = Engine.from_state(
        _zhangfei_state(
            hand=(slash1, slash2, slash3), target_hand=(dodge1, dodge2)
        ),
        seed=7,
    )

    run_until(
        engine,
        [_paoxiao_owner([slash1, slash2, slash3]), _dodge_player(dodge1, dodge2)],
        lambda e: e.state.player(1).hp == 2,
    )

    assert engine.state.player(1).hp == 2, "第三张【杀】仍带 +1（1 + 1）"


def test_the_paoxiao_bonus_expires_at_the_end_of_the_turn():
    """作用域：+1 是"**本回合**下一次"，回合结束即清（下一回合的【杀】不再加伤）。"""
    slash1, slash2 = _cards("slash")[:2]
    dodge = _cards("dodge")[0]
    engine = Engine.from_state(
        _zhangfei_state(hand=(slash1, slash2), target_hand=(dodge,)), seed=7
    )

    run_turns(
        engine,
        [_one_slash_per_turn([slash1, slash2]), _dodge_player(dodge)],
        turns=3,
    )

    assert engine.state.player(1).hp == 3, "回合 1 被抵消、+1 没用掉；回合 3 的【杀】只造成 1 点"


# ---------------------------------------------------------------------------
# 界徐庶 / 界吕蒙（M6 票 06）：觉醒技 + ☆ 派生技能 + 【诛害】
#
# 规则原文（§十九 L2127–L2161；§四 L357–L370 的 4.12「技能类型」）：
#
#     觉醒技：满足条件时强制发动，通常为一次性转变。
#     潜心：觉醒技，当你造成伤害后，若你已受伤，你减 1 点体力上限，然后获得技能"荐言"。
#     ☆荐言：出牌阶段限一次，…
#     勤学：觉醒技，准备阶段或结束阶段，若你的手牌数减体力值至少为 2，你减 1 点体力
#           上限并选择一项：1. 摸两张牌；2. 回复 1 点体力。若如此做，你获得技能"攻心"。
#     ☆攻心：出牌阶段限一次，…
#     诛害：其他角色的结束阶段，若该角色本回合造成过伤害，你可以对其使用一张【杀】。
#
# 三处裁定（`06` §5「程序化约定与偏离一手」逐条登记）：
# 1. 【潜心】"造成伤害后"是**归属**判据（本次伤害来源 = 持有者），"若你已受伤"是
#    **状态**判据（hp < hp_max）；两者是同一时机上的**合取**，先判归属再判状态，
#    任一不成立就整条不触发（没有部分效果）。
# 2. 【勤学】"准备阶段或结束阶段"是**同一条技能的两条挂接**（一个 SkillDef、两条 Hook），
#    不是两条技能；任一阶段满足条件即觉醒，觉醒后另一阶段的挂接不再触发（"已觉醒"位）。
# 3. 【诛害】"对其使用一张【杀】"的**距离限制照常适用**（票面裁定，覆盖部分社区攻略的
#    "无距离限制"读法）：只能从手牌选目标合法（在攻击范围内）的那张。**次数不是闸门**：
#    这一次使用发生在**别人的**结束阶段，按 W5-04 的用户裁定（只有自身出牌阶段才计【杀】
#    次数），`check_count` 在那里恒不设限。
#
# ☆ 技能的实例**只**来自觉醒时的 `grant_skill`（"获得"来源）：武将牌载体不产出它
# （数据侧 `granted_by` 排除，见 `tests/data/test_heroes_validation.py`）。
# ---------------------------------------------------------------------------

XUSHU_ZHUHAI = "hero.jie_xushu.zhuhai"
XUSHU_QIANXUE = "hero.jie_xushu.qianxue"
XUSHU_JIANYAN = "hero.jie_xushu.jianyan"
LVMENG_KEJI = "hero.jie_lvmeng.keji"
LVMENG_QINXUE = "hero.jie_lvmeng.qinxue"
LVMENG_GONGXIN = "hero.jie_lvmeng.gongxin"


def _xushu_state(*, hp: int = 3, hand: tuple[int, ...] = (), target_hand: tuple[int, ...] = ()):
    """两人局：座位 0 = 界徐庶（体力 ``hp``），座位 1 = 无武将。"""
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=hp, hand=hand, hero="jie_xushu"),
            SeatSpec(hand=target_hand, gender=Gender.MALE),
        ],
        deck=deck_excluding(PACK, *hand, *target_hand),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )


def _slash_owner(slashes: list[int], target: int = 1):
    """座位 0 的脚本：出牌阶段逐张使用 ``slashes`` 里的【杀】，用光即结束。"""

    def handler(query):
        if query.kind == QueryKind.PLAY_PHASE.value and slashes:
            action = _use_at(query, slashes[0], (target,))
            if action is not None:
                slashes.pop(0)
                return action
        return None

    return Scripted(handler)


def _activation_queries(engine, skill_id: str) -> list:
    return [
        query
        for query in _queries(engine, QueryKind.SKILL_ACTIVATION.value)
        if query.skill_id == skill_id
    ]


def test_qianxue_awakens_without_asking_and_reduces_the_max_hp():
    """验收 1 + 2：条件满足 ⇒ **不发"是否发动"询问**，上限 -1，体力不自动回。"""
    from sgs.state.projection import project

    slash = _cards("slash")[0]
    state = _xushu_state(hp=3, hand=(slash,))
    assert _hero_skill_instances(state, 0, XUSHU_JIANYAN) == [], "未觉醒时☆技能没有实例"

    engine = Engine.from_state(state, seed=7)
    run_until(engine, [_slash_owner([slash]), Scripted()], lambda e: e.state.player(1).hp == 3)

    assert _activation_queries(engine, XUSHU_QIANXUE) == [], "觉醒是强制的：连询问都不发"
    player = engine.state.player(0)
    assert (player.hp, player.hp_max) == (3, 3), "上限 -1；体力值不自动回血"
    hp_max_deltas = _deltas(engine, "hp_max_change")
    assert [(delta.seat, delta.before, delta.after) for delta in hp_max_deltas] == [(0, 4, 3)]
    assert project(engine.state, 1).players[0].hp_max == 3, "投影与记录流同一条事实"
    assert player.granted_skills == [XUSHU_JIANYAN]
    assert _hero_skill_instances(engine.state, 0, XUSHU_JIANYAN) != [], "觉醒后立刻有实例"


def test_qianxue_needs_you_to_be_injured_when_the_damage_lands():
    """反例（已受伤）：满体力造成伤害 ⇒ 不觉醒（上限与技能都不动）。"""
    slash = _cards("slash")[0]
    engine = Engine.from_state(_xushu_state(hp=4, hand=(slash,)), seed=7)
    run_until(engine, [_slash_owner([slash]), Scripted()], lambda e: e.state.player(1).hp == 3)

    player = engine.state.player(0)
    assert player.hp_max == 4
    assert player.granted_skills == []
    assert _deltas(engine, "hp_max_change") == []
    assert _hero_skill_instances(engine.state, 0, XUSHU_JIANYAN) == []


def test_qianxue_does_not_trigger_when_someone_else_deals_the_damage():
    """反例（归属）：**别人**造成伤害 ⇒ 持有者的潜心不触发。"""
    slash = _cards("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=3, hero="jie_xushu"), SeatSpec(hand=(slash,))],
        deck=deck_excluding(PACK, slash),
        turn_seat=1,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    run_until(
        engine,
        [PassPlayer(), _slash_owner([slash], target=0)],
        lambda e: e.state.player(0).hp == 2,
    )

    assert engine.state.player(0).hp_max == 4, "挨打不是『你造成伤害』"
    assert engine.state.player(0).granted_skills == []


def test_qianxue_awakens_only_once():
    """一次性转变：觉醒后再造成伤害，上限不再减、☆ 只授予一次。"""
    slash1, slash2 = _cards("slash")[:2]
    engine = Engine.from_state(_xushu_state(hp=3, hand=(slash1, slash2)), seed=7)
    run_turns(engine, [_one_slash_per_turn([slash1, slash2]), PassPlayer()], turns=3)

    player = engine.state.player(0)
    assert player.hp_max == 3, "只减一次"
    assert player.granted_skills == [XUSHU_JIANYAN]
    assert len(_deltas(engine, "hp_max_change")) == 1
    assert len(_deltas(engine, "skill_gain")) == 1


# ---------------------------------------------------------------------------
# ☆【荐言】：觉醒后立刻可用（构造：觉醒当回合即发动）
# ---------------------------------------------------------------------------


def _xushu_awakened_state(
    *,
    hand: tuple[int, ...] = (),
    target_hand: tuple[int, ...] = (),
    gender: Gender | None = Gender.MALE,
    deck: tuple[int, ...] | None = None,
):
    """座位 0 = 已觉醒的界徐庶（直接 ``grant_skill``，觉醒本身另有专门用例）。

    ``deck`` 用来造"荐言亮牌时两堆合计不足"的局面（票 11）；缺省 = 全牌堆。
    """
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=3, hand=hand, hero="jie_xushu"),
            SeatSpec(hand=target_hand, gender=gender),
        ],
        deck=deck if deck is not None else deck_excluding(PACK, *hand, *target_hand),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    engine.grant_skill(0, XUSHU_JIANYAN)
    return engine


def _jianyan_player(*, choice: str, recipient: int | None):
    """座位 0 的脚本：发动【荐言】→ 选类别 / 颜色 → 选受赠者（``None`` = 不发动）。"""

    def handler(query):
        if query.kind == QueryKind.PLAY_PHASE.value:
            action = _activate(query, XUSHU_JIANYAN)
            if action is not None and recipient is not None:
                return action
            return None
        if query.kind == QueryKind.SELECT_OPTION.value and str(query.skill_id) == "jianyan:type":
            return _option(query, choice)
        if query.kind == QueryKind.SELECT_OPTION.value and str(query.skill_id) == "jianyan:seat":
            return _seat_option(query, recipient)
        return None

    return Scripted(handler)


def test_the_awakened_star_skill_is_available_in_the_very_same_turn():
    """验收 3：觉醒当回合即可发动 ☆【荐言】（授予是运行时事实，不是下一回合才生效）。"""
    slash = _cards("slash")[0]
    engine = Engine.from_state(_xushu_state(hp=3, hand=(slash,)), seed=7)
    provoked = {"done": False}

    def handler(query):
        if query.kind == QueryKind.PLAY_PHASE.value:
            if not provoked["done"]:
                action = _use_at(query, slash, (1,))
                if action is not None:
                    provoked["done"] = True
                    return action
            action = _activate(query, XUSHU_JIANYAN)
            if action is not None:
                return action
            return _find(query, lambda action: isinstance(action, EndPhase))
        if query.kind == QueryKind.SELECT_OPTION.value and str(query.skill_id) == "jianyan:type":
            return _option(query, "trick")
        if query.kind == QueryKind.SELECT_OPTION.value and str(query.skill_id) == "jianyan:seat":
            return _seat_option(query, 1)
        return None

    run_until(
        engine,
        [Scripted(handler), PassPlayer()],
        lambda e: bool(e.state.player(1).hand),
    )

    assert engine.state.player(0).granted_skills == [XUSHU_JIANYAN]
    got = engine.state.player(1).hand

    assert len(got) == 1
    assert card_category(PACK.pack_id, engine.state.card(got[0]).type).value == "trick", (
        "觉醒当回合的【荐言】已经能送出锦囊牌"
    )


def test_jianyan_reveals_until_a_match_and_discards_the_rest():
    """亮牌口径：逐张亮出直到符合；命中的给受赠者，其余置入弃牌堆。"""
    engine = _xushu_awakened_state()
    run_until(
        engine,
        [_jianyan_player(choice="trick", recipient=1), PassPlayer()],
        lambda e: bool(e.state.player(1).hand),
    )

    dealt = engine.state.player(1).hand
    assert len(dealt) == 1
    assert card_category(PACK.pack_id, engine.state.card(dealt[0]).type) is Category.TRICK

    # 亮牌发生在摸牌阶段之后（摸牌阶段摸走的 2 张已在手里），故牌堆序 = 初始序减去那 2 张。
    drawn = set(engine.state.player(0).hand)
    deck_order = [card_id for card_id in deck_excluding(PACK) if card_id not in drawn]
    first_trick = next(
        card_id
        for card_id in deck_order
        if card_category(PACK.pack_id, PACK.deck.cards[card_id].type) is Category.TRICK
    )
    revealed_before = tuple(
        card_id for card_id in deck_order[: deck_order.index(first_trick)]
    )
    assert engine.state.discard == list(revealed_before), (
        "命中之前的亮牌全部置入弃牌堆（牌堆序确定，可逐张核对）"
    )


def test_jianyan_ends_in_a_draw_when_both_decks_are_short():
    """票 11 / R3：荐言亮完两堆仍无匹配 ⇒ ``both_decks_empty`` 平局。

    摸牌阶段把仅有的两张摸走后，荐言逐张 ``need_open_cards(1)`` 立刻短牌；旧实现返回
    ``None``、把（空的）亮牌弃掉后游戏继续。用户 2026-11-29 裁定「所有情况下的短牌必须
    判平局」⇒ 平局后不再发选人询问、不再搬牌。
    """
    engine = _xushu_awakened_state(deck=(60, 61))
    run_until(
        engine,
        [_jianyan_player(choice="basic", recipient=1), PassPlayer()],
        lambda e: e.finished,
    )

    assert engine.finished
    tail = engine.records[-1]
    assert (tail.kind, tail.result, tail.reason) == (
        "game_end",
        "draw",
        "both_decks_empty",
    )
    seat_queries = [
        record.query
        for record in engine.records
        if record.kind == "query"
        and record.query.kind == QueryKind.SELECT_OPTION
        and str(getattr(record.query, "skill_id", "")) == "jianyan:seat"
    ]
    assert seat_queries == [], "平局后不再问受赠者"


def test_jianyan_may_give_the_card_to_a_male_including_itself():
    """「令一名男性角色获得」：受赠者池含发动者本人（男性）。"""
    engine = _xushu_awakened_state()
    before = len(engine.state.player(0).hand)
    run_until(
        engine,
        [_jianyan_player(choice="basic", recipient=0), PassPlayer()],
        lambda e: len(e.state.player(0).hand) == before + 3,
    )
    assert len(engine.state.player(0).hand) == before + 3, "摸牌阶段 2 张 + 荐言牌 1 张（留给自己）"


def test_jianyan_needs_a_male_recipient_and_the_star_skill_does_not_exist_before_awakening():
    """反例（觉醒前 / 无男性）：没有实例就没有候选；有实例但无男性也不进候选。"""
    plain = Engine.from_state(_xushu_state(hp=3), seed=7)
    run_until(plain, [PassPlayer(), PassPlayer()], lambda e: e.pending is not None and e.pending.kind == QueryKind.PLAY_PHASE.value)
    assert _activate(plain.pending, XUSHU_JIANYAN) is None, "觉醒前武将牌上没有 ☆【荐言】"

    awakened = _xushu_awakened_state(gender=Gender.FEMALE)
    run_until(awakened, [PassPlayer(), PassPlayer()], lambda e: e.pending is not None and e.pending.kind == QueryKind.PLAY_PHASE.value)
    assert _activate(awakened.pending, XUSHU_JIANYAN) is None, "没有男性角色 ⇒ 付不起，不进候选"


def test_jianyan_matches_by_color_too():
    """「类别或颜色」是一条闭集：选"红色"时第一张红牌即为命中。"""
    engine = _xushu_awakened_state()
    run_until(
        engine,
        [_jianyan_player(choice="red", recipient=1), PassPlayer()],
        lambda e: bool(e.state.player(1).hand),
    )
    card = engine.state.card(engine.state.player(1).hand[0])
    assert color_of_suit(card.suit) is Color.RED


# ---------------------------------------------------------------------------
# 界吕蒙【勤学】：两个阶段同一条技能 → 上限 -1 + 二选一 → ☆【攻心】立刻可用
# ---------------------------------------------------------------------------


def _lvmeng_state(*, hp: int = 1, hp_max: int = 4, hand: tuple[int, ...] = (), target_hand: tuple[int, ...] = (), turn_seat: int = 0):
    """两人局：座位 0 = 界吕蒙（体力 ``hp`` / 上限 ``hp_max``，手牌 ``hand``），座位 1 = 无武将。

    ``hp_max`` 默认 4（界吕蒙的牌面上限）；票 04 的"上限归零"用例把它压到 1。
    """
    return build_state(
        pack=PACK,
        seats=[SeatSpec(hp=hp, hp_max=hp_max, hand=hand, hero="jie_lvmeng"), SeatSpec(hand=target_hand, gender=Gender.MALE)],
        deck=deck_excluding(PACK, *hand, *target_hand),
        turn_seat=turn_seat,
        rule_config=RuleConfig(player_count=2),
    )


def _qinxue_player(choice: str):
    """座位 0 的脚本：见到【勤学】的选项就按 ``choice`` 应答。"""

    def handler(query):
        if query.kind == QueryKind.SELECT_OPTION.value and str(query.skill_id) == "qinxue:choice":
            return _option(query, choice)
        return None

    return Scripted(handler)


def test_qinxue_awakens_in_the_prepare_phase_and_draws_two():
    """验收 1 + 3：准备阶段强制觉醒（无"是否发动"询问），摸两张，☆【攻心】立刻可用。"""
    hand = tuple(_cards("dodge")[:3])
    engine = Engine.from_state(
        _lvmeng_state(hp=1, hand=hand, target_hand=(_cards("dodge")[3],)), seed=7
    )
    run_until(
        engine,
        [_qinxue_player("draw_two"), PassPlayer()],
        lambda e: e.pending is not None and e.pending.kind == QueryKind.PLAY_PHASE.value,
    )

    player = engine.state.player(0)
    assert _activation_queries(engine, LVMENG_QINXUE) == [], "觉醒是强制的：不发「是否发动」"
    assert (player.hp, player.hp_max) == (1, 3), "上限 -1；体力值不自动回"
    assert player.granted_skills == [LVMENG_GONGXIN]
    assert len(player.hand) == 3 + 2 + 2, "选『摸两张』；随后摸牌阶段再摸两张"
    assert _activate(engine.pending, LVMENG_GONGXIN) is not None, "觉醒当回合即可发动☆【攻心】"


def test_qinxue_can_recover_one_instead():
    """另一项：回复 1 点体力（上限 -1 之后），☆ 照样授予。"""
    hand = tuple(_cards("dodge")[:3])
    engine = Engine.from_state(_lvmeng_state(hp=1, hand=hand), seed=7)
    run_until(
        engine,
        [_qinxue_player("recover_one"), PassPlayer()],
        lambda e: LVMENG_GONGXIN in e.state.player(0).granted_skills,
    )

    player = engine.state.player(0)
    assert (player.hp, player.hp_max) == (2, 3)
    assert player.granted_skills == [LVMENG_GONGXIN]


def test_qinxue_needs_hand_minus_hp_at_least_two():
    """反例（条件）：手牌数减体力值 < 2 ⇒ 连选项询问都不发（两个阶段都不满足）。"""
    engine = Engine.from_state(_lvmeng_state(hp=2), seed=7)
    run_until(engine, [_qinxue_player("draw_two"), PassPlayer()], lambda e: ran_timing(e, Timing.TURN_AFTER_END))

    assert engine.state.player(0).hp_max == 4
    assert engine.state.player(0).granted_skills == []
    assert [
        q for q in _queries(engine, QueryKind.SELECT_OPTION.value) if str(q.skill_id).startswith("qinxue:")
    ] == []


def test_qinxue_at_a_max_hp_of_one_dies_without_asking_or_granting():
    """票 04：上限**已经是 1** 时【勤学】**照减**到 0 ⇒ 直接死亡；残余段一律不结算。

    用户 2026-11-07 的「体力为1也不兜底，必须扣减」：不新增"上限大于 1 才减"的守卫。
    减死之后：不再问二选一、不再摸牌 / 回复、不再授予 ☆【攻心】，且**不进濒死**。
    """
    hand = tuple(_cards("dodge")[:3])
    engine = Engine.from_state(_lvmeng_state(hp=1, hp_max=1, hand=hand), seed=7)
    run_until(
        engine,
        [_qinxue_player("draw_two"), PassPlayer()],
        lambda e: not e.state.player(0).alive,
    )

    player = engine.state.player(0)
    assert (player.alive, player.hp, player.hp_max) == (False, 0, 0), "上限 1 → 0：体力置 0 + 死亡"
    assert player.granted_skills == [], "减死之后不再授予 ☆【攻心】"
    assert [
        q for q in _queries(engine, QueryKind.SELECT_OPTION.value) if str(q.skill_id).startswith("qinxue:")
    ] == [], "减死之后不再问二选一"
    assert not [
        record
        for record in engine.records
        if record.kind == "timing" and record.timing.value.startswith("NEAR_DEATH")
    ], "上限归零不进濒死（规则 L431–433）"


def test_qinxue_hooks_both_the_prepare_and_the_finish_phase():
    """裁定 2：**同一条技能**的两条挂接——准备阶段不满足时，结束阶段仍会触发。"""
    hand = tuple(_cards("dodge")[:4])
    # hp 3：准备阶段 4 - 3 = 1 < 2（不触发）；摸牌阶段 +2 ⇒ 结束阶段 6 - 3 = 3 ≥ 2。
    engine = Engine.from_state(_lvmeng_state(hp=3, hand=hand), seed=7)
    run_until(
        engine,
        [_qinxue_player("draw_two"), PassPlayer()],
        lambda e: LVMENG_GONGXIN in e.state.player(0).granted_skills,
    )

    player = engine.state.player(0)
    assert player.granted_skills == [LVMENG_GONGXIN]
    assert len(_deltas(engine, "hp_max_change")) == 1
    assert _activation_queries(engine, LVMENG_QINXUE) == []


def test_qinxue_adjusts_the_hp_when_it_was_full():
    """规则 §四 4.15：减上限前**满体力** ⇒ 体力值同步下调到新上限（不自动回血）。"""
    hand = tuple(_cards("dodge")[:5])  # 5 - 4 = 1 < 2 —— 不够；改用 6 张
    hand = tuple(_cards("dodge")[:6])
    engine = Engine.from_state(_lvmeng_state(hp=4, hand=hand), seed=7)
    run_until(
        engine,
        [_qinxue_player("draw_two"), PassPlayer()],
        lambda e: LVMENG_GONGXIN in e.state.player(0).granted_skills,
    )

    player = engine.state.player(0)
    assert (player.hp, player.hp_max) == (3, 3), "满体力减上限 ⇒ 体力同步下调"
    hp_changes = _deltas(engine, "hp_change")
    assert [(delta.before, delta.after) for delta in hp_changes] == [(4, 3)]
    assert [(delta.before, delta.after) for delta in _deltas(engine, "hp_max_change")] == [(4, 3)]


# ---------------------------------------------------------------------------
# ☆【攻心】：观看 → 展示红桃 → 弃置 / 置于牌堆顶
# ---------------------------------------------------------------------------


def _gongxin_state(*, target_hand: tuple[int, ...], target_hero: str | None = None):
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_lvmeng"),
            SeatSpec(hand=target_hand, gender=Gender.MALE, hero=target_hero),
        ],
        deck=deck_excluding(PACK, *target_hand),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    engine.grant_skill(0, LVMENG_GONGXIN)
    return engine


def _heart_and_black() -> tuple[int, int]:
    heart = _first(suit=Suit.HEART.value)
    black = next(
        card_id
        for card_id in _cards("slash")
        if color_of_suit(PACK.deck.cards[card_id].suit) is Color.BLACK
    )
    return heart, black


def _gongxin_player(*, heart: int | None, option: str | None):
    """座位 0 的脚本：发动【攻心】→ 选座位 1 →（可选）选红桃 → 选处置方式。

    ``heart=None`` = 看完整副手牌后**放弃展示**（不再表示"不发动"）：用户裁定「可以」必含
    放弃出口，所以这条路径现在真的会发出一条（可能可选槽为空的）观看询问。
    """

    def handler(query):
        if query.kind == QueryKind.PLAY_PHASE.value:
            return _activate(query, LVMENG_GONGXIN)
        if query.kind == QueryKind.SELECT_OPTION.value and str(query.skill_id) == "gongxin:seat":
            return _seat_option(query, 1)
        if query.kind == QueryKind.SELECT_CARDS.value:
            if heart is None:
                return _find(query, lambda action: isinstance(action, Pass))
            return _pick(query, (heart,))
        if query.kind == QueryKind.SELECT_OPTION.value and str(query.skill_id) == "gongxin:option":
            return _option(query, option)
        return None

    return Scripted(handler)


def test_gongxin_watches_the_whole_hand_and_discards_the_shown_heart():
    """观看 = 整副手牌授予这一次询问；展示的红桃被弃置（公开事实）。"""
    heart, black = _heart_and_black()
    engine = _gongxin_state(target_hand=(black, heart))
    run_until(
        engine,
        [_gongxin_player(heart=heart, option="discard"), PassPlayer()],
        lambda e: heart in e.state.discard,
    )

    watch = [
        query
        for query in _queries(engine, QueryKind.SELECT_CARDS.value)
        if str(query.skill_id).startswith("hero.jie_lvmeng.gongxin")
    ]
    assert len(watch) == 1
    assert {card.card_id for card in watch[0].revealed} == {black, heart}, "整副手牌都在这次询问里授予"
    assert [slot.card.card_id for slot in watch[0].slots if slot.card] == [heart], "可选槽只铺红桃"
    assert [(delta.seat, delta.card.card_id) for delta in _deltas(engine, "card_reveal")] == [
        (1, heart)
    ], "展示是公开事实"
    assert heart in engine.state.discard
    assert heart not in engine.state.player(1).hand


def test_gongxin_can_put_the_heart_on_top_of_the_deck():
    """另一项：置于牌堆顶（下一张牌堆顶就是它）。"""
    heart, black = _heart_and_black()
    engine = _gongxin_state(target_hand=(black, heart))
    run_until(
        engine,
        [_gongxin_player(heart=heart, option="deck_top"), PassPlayer()],
        lambda e: e.state.deck and e.state.deck[0] == heart,
    )

    assert engine.state.deck[0] == heart, "展示的红桃被置于牌堆顶"
    assert heart not in engine.state.player(1).hand


def test_gongxin_deck_top_lands_on_top_after_a_suspending_move_after_hook():
    """回归（本 effort 票 01）：目标是**陆逊**、手牌只剩这一张红桃 ⇒ hand→DECK 触发【连营】。

    牌离开目标手牌、去向是牌堆。这次移动要先问【连营】"是否发动"（非锁定技）⇒ 挂起；
    续跑时流水线**从头重跑**第一步，按活状态重算的座位池（``_gongxin_targets`` =
    手牌非空的其他角色）已经不含目标了 —— 修复前整条流因此被判 ``"cancel"``
    （"零副作用、技能可再发动"）返回 ``None``：``effect`` 不再重入、尾部原语永远不跑，
    牌停在牌堆底。断言落在**活状态的牌堆首位**上（不是"不变量没炸"）。

    票 02 起"进牌堆"与"置于顶"是**一次**移动（落点进记录），故这条回归只剩"续跑不丢
    effect 尾部"这一个判据；"挂起也劈不开两步"由
    :func:`test_gongxin_deck_top_is_one_atomic_move_that_records_the_landing_spot` 钉住。
    """
    heart = _first(suit=Suit.HEART.value)
    engine = _gongxin_state(target_hand=(heart,), target_hero="luxun")
    seat0 = _gongxin_player(heart=heart, option="deck_top")
    seat1 = PassPlayer()
    ledger: list[tuple[str, str | None]] = []
    top_chosen = False
    for _ in range(2000):
        query = engine.pending
        if query is None:
            engine._step()
            continue
        if top_chosen and query.kind == QueryKind.PLAY_PHASE.value:
            # 【攻心】的 SKILL 帧已出栈、控制权回到出牌阶段：牌堆还没被下一次摸牌动过。
            break
        action = (seat0 if query.actor == 0 else seat1).respond(query)
        ledger.append((query.kind, getattr(action, "choice", None)))
        if isinstance(action, SelectOption) and action.choice == "deck_top":
            top_chosen = True
        engine.submit(action)
    else:
        raise AssertionError("步数上限内【攻心】没有收尾")

    assert top_chosen, f"夹具必须真的走到『置于牌堆顶』那一问；实际应答链 = {ledger}"
    assert QueryKind.SKILL_ACTIVATION.value in [kind for kind, _ in ledger], (
        "牌离开手牌后【连营】先问『是否发动』——这就是这次挂起的来源"
    )
    assert engine.state.player(1).hand == [], "目标是失去最后一张手牌（【连营】的触发条件）"
    assert engine.state.deck[0] == heart, (
        "『置于牌堆顶』必须真的落到 state.deck 首位；"
        f"实际首位 = {engine.state.deck[0]}，这张红桃在牌堆第 "
        f"{engine.state.deck.index(heart)} 位（共 {len(engine.state.deck)} 张）"
    )


def test_gongxin_deck_top_is_one_atomic_move_that_records_the_landing_spot():
    """票 02：置顶 = **一次**跨区移动 ⇒ 挂起劈不开"进牌堆"与"置于顶"，记录自己带落点。

    局面与上一条同款（目标 = 陆逊、只剩这一张红桃 ⇒ hand→DECK 触发【连营】的提问），但断言
    停在**挂起点**上、而不是收局之后：

    - 牌必须**已经**在 ``state.deck[0]``。旧实现是"先追加到牌堆尾 → 钩子提问挂起 → 续跑才
      ``place_on_deck(to_top=True)``"，故挂起点上牌还在牌堆底——这就是"一次挂起劈开两步"的
      可观测形状；
    - 钩子的移动载荷（``_move_pending[-1].event``）带 ``to_top``，钩子因此看得见落点；
    - 记录流里这张红桃**恰一条** ``card_move``，且它写着 ``to_top = True``。fuzz 重建器只读
      delta 就能落到堆顶（``SelectOption(deck_top)`` 的特判已删）。
    """
    heart = _first(suit=Suit.HEART.value)
    engine = _gongxin_state(target_hand=(heart,), target_hero="luxun")
    seat0 = _gongxin_player(heart=heart, option="deck_top")
    seat1 = PassPlayer()
    top_chosen = False
    suspended = False
    for _ in range(2000):
        query = engine.pending
        if query is None:
            engine._step()
            continue
        if top_chosen and query.kind == QueryKind.SKILL_ACTIVATION.value:
            # 停在【连营】的『是否发动』：这次移动已经搬完、钩子的提问还没被应答。
            suspended = True
            break
        action = (seat0 if query.actor == 0 else seat1).respond(query)
        if isinstance(action, SelectOption) and action.choice == "deck_top":
            top_chosen = True
        engine.submit(action)
    else:
        raise AssertionError("步数上限内没有走到『置于牌堆顶』之后的挂起点")

    assert top_chosen and suspended, "夹具必须真的走到『置于牌堆顶』并触发【连营】的提问"
    assert engine.state.deck[0] == heart, (
        "挂起点上牌就必须已经在牌堆顶（一次原子移动，不是搬进牌堆尾再等续跑置顶）；"
        f"实际首位 = {engine.state.deck[0]}，这张红桃在牌堆第 "
        f"{engine.state.deck.index(heart)} 位（共 {len(engine.state.deck)} 张）"
    )
    assert engine._move_pending, "钩子的提问把这次移动挂在挂起栈上"
    assert engine._move_pending[-1].event.to_top is True, (
        "钩子能看见落点：MOVE_AFTER 的移动载荷带 to_top"
    )

    def moves_of_the_heart() -> list:
        return [
            record
            for record in _deltas(engine, "card_move")
            if heart in [card.card_id for card in record.cards]
        ]

    moves = moves_of_the_heart()
    assert len(moves) == 1, f"这张红桃只被搬一次（实际 {len(moves)} 条 card_move）"
    assert moves[0].to_zone.zone is Zone.DECK, "移动的目标区域是牌堆"
    assert moves[0].to_top is True, "记录自己说得出『落到牌堆顶』（重建器只读 delta）"

    # 续跑到底：没有第二步再挪一次牌，牌仍在牌堆顶。
    for _ in range(2000):
        query = engine.pending
        if query is None:
            engine._step()
            continue
        if query.kind == QueryKind.PLAY_PHASE.value:
            break
        engine.submit((seat0 if query.actor == 0 else seat1).respond(query))
    else:
        raise AssertionError("步数上限内【攻心】没有收尾")
    assert engine.state.deck[0] == heart, "续跑之后牌仍在牌堆顶（置顶不是另一步）"
    assert len(moves_of_the_heart()) == 1, "整条流水线里这张红桃只被搬一次"


def test_gongxin_may_pass_on_the_heart_and_handles_a_hand_without_hearts():
    """反例：可以看完不展示（Pass）；手牌全是黑色 ⇒ 仍然发一条**空选择面**的观看询问。

    用户裁定 2026-10-31：只要目标有手牌就必须能观看——没有红桃不再跳过询问，弹窗展示
    整副手牌、唯一出口是「放弃」（Pass）。两个武将（界吕蒙 / 神吕蒙移动版）共用这条流水线。
    """
    heart, black = _heart_and_black()
    engine = _gongxin_state(target_hand=(black, heart))
    run_until(
        engine,
        [_gongxin_player(heart=None, option=None), PassPlayer()],
        lambda e: e.state.turn_seat == 1,
    )
    assert heart in engine.state.player(1).hand, "不展示就不动目标的牌"
    assert _deltas(engine, "card_reveal") == []

    all_black = tuple(
        card_id
        for card_id in _cards("slash")
        if color_of_suit(PACK.deck.cards[card_id].suit) is Color.BLACK
    )[:2]
    engine = _gongxin_state(target_hand=all_black)
    run_until(
        engine,
        [_gongxin_player(heart=None, option=None), PassPlayer()],
        lambda e: e.state.turn_seat == 1,
    )
    watch = [
        query for query in _queries(engine, QueryKind.SELECT_CARDS.value) if query.actor == 0
    ]
    assert len(watch) == 1, "没有红桃 ⇒ 仍发一条观看询问（0 个可选槽）"
    assert watch[0].slots == ()
    assert {card.card_id for card in watch[0].revealed} == set(all_black), "整副手牌仍授予"
    assert [action.kind for action in watch[0].legal_actions] == ["Pass"]


# ---------------------------------------------------------------------------
# 界徐庶【诛害】：其他角色的结束阶段 → 对其使用一张【杀】（距离 / 次数照常）
# ---------------------------------------------------------------------------


def _zhuhai_state(*, turn_seat: int = 2, weapon: int | None = None, slash_count: int = 0):
    """4 人环：座位 0 = 界徐庶；``turn_seat`` 的回合角色造成伤害后进入结束阶段。

    座位 0 与座位 2 的距离是 2（4 人环），故"有没有武器"决定【诛害】付不付得起。
    """
    # 4 人局是身份局：先手 = 主公座位，故把"当前回合角色"设成主公。
    identities = [
        Identity.REBEL,
        Identity.REBEL,
        Identity.REBEL,
        Identity.REBEL,
    ]
    identities[turn_seat] = Identity.LORD
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hp=4,
                hero="jie_xushu",
                equip=((weapon,) if weapon is not None else ()),
                identity=identities[0],
            ),
            SeatSpec(identity=identities[1]),
            SeatSpec(hp=4, identity=identities[2]),
            SeatSpec(hp=4, identity=identities[3]),
        ],
        deck=deck_excluding(PACK, *(() if weapon is None else (weapon,))),
        turn_seat=turn_seat,
        rule_config=RuleConfig(player_count=4),
    )


def _zhuhai_turn(*, slash: int, target: int, use: bool = True):
    """当前回合角色的脚本：出牌阶段对 ``target`` 使用 ``slash``；其余最小应答。"""

    def handler(query):
        if use and query.kind == QueryKind.PLAY_PHASE.value:
            action = _use_at(query, slash, (target,))
            if action is not None:
                return action
        return None

    return Scripted(handler)


def _zhuhai_owner(*, slash: int, activate: bool = True, target: int = 2):
    """座位 0 的脚本：见到【诛害】的"是否发动"就按 ``activate`` 应答；选牌给 ``slash``。"""

    def handler(query):
        if query.kind == QueryKind.SKILL_ACTIVATION.value and query.skill_id == XUSHU_ZHUHAI:
            if activate:
                return _activate(query, XUSHU_ZHUHAI)
            return _find(query, lambda action: isinstance(action, Pass))
        if query.kind == QueryKind.SELECT_CARDS.value:
            return _pick(query, (slash,))
        return None

    return Scripted(handler)


def test_zhuhai_lets_the_owner_use_a_slash_against_the_turn_player():
    """正例：该角色本回合造成过伤害 ⇒ 结束阶段可对其使用一张【杀】。"""
    turn_slash = _cards("slash")[0]
    zhuhai_slash = _cards("slash")[1]
    weapon = _cards("green_dragon_blade")[0]
    state = _zhuhai_state(turn_seat=2, weapon=weapon)
    engine = Engine.from_state(state, seed=7)
    engine.state.player(0).hand.append(zhuhai_slash)
    engine.state.deck.remove(zhuhai_slash)
    engine.state.player(2).hand.append(turn_slash)
    engine.state.deck.remove(turn_slash)

    run_until(
        engine,
        [
            _zhuhai_owner(slash=zhuhai_slash),
            PassPlayer(),
            _zhuhai_turn(slash=turn_slash, target=3),
            PassPlayer(),
        ],
        lambda e: e.state.player(2).hp == 3,
    )

    assert engine.state.player(3).hp == 3, "回合角色先对座位 3 造成过伤害"
    assert engine.state.player(2).hp == 3, "【诛害】的【杀】命中了回合角色"
    assert zhuhai_slash in engine.state.discard
    assert engine.state.player(0).card_use_counts.get("slash", 0) == 1, "这一次使用计入次数"


def test_zhuhai_respects_distance_but_the_slash_count_only_binds_the_owners_play_phase():
    """距离照常判；【杀】的次数限制只在**他自己出牌阶段**生效（W5-04 用户裁定 2026-10-30）。

    【诛害】的使用发生在**别人的**结束阶段，故座位 0 的 ``slash`` 计数不再是闸门
    （距离仍然照常：够不着时连"是否发动"都不问）。
    """
    turn_slash = _cards("slash")[0]
    zhuhai_slash = _cards("slash")[1]

    # 距离：无武器时座位 0 到座位 2 是 2 > 攻击范围 1。
    state = _zhuhai_state(turn_seat=2)
    engine = Engine.from_state(state, seed=7)
    engine.state.player(0).hand.append(zhuhai_slash)
    engine.state.deck.remove(zhuhai_slash)
    engine.state.player(2).hand.append(turn_slash)
    engine.state.deck.remove(turn_slash)
    run_until(
        engine,
        [
            _zhuhai_owner(slash=zhuhai_slash),
            PassPlayer(),
            _zhuhai_turn(slash=turn_slash, target=3),
            PassPlayer(),
        ],
        lambda e: ran_timing(e, Timing.TURN_AFTER_END),
    )
    assert _activation_queries(engine, XUSHU_ZHUHAI) == [], "够不着 ⇒ 不进候选"
    assert engine.state.player(2).hp == 4

    # 次数（W5-04）：距离 1（座位 1 的回合），座位 0 的计数键上还留着 1——但这不是他的
    # 出牌阶段，故次数不设限：照常问"是否发动"，【杀】也真的打出去。
    state = _zhuhai_state(turn_seat=1)
    engine = Engine.from_state(state, seed=7)
    engine.state.player(0).hand.append(zhuhai_slash)
    engine.state.deck.remove(zhuhai_slash)
    engine.state.player(0).card_use_counts["slash"] = 1
    engine.state.player(1).hand.append(turn_slash)
    engine.state.deck.remove(turn_slash)
    run_until(
        engine,
        [
            _zhuhai_owner(slash=zhuhai_slash),
            _zhuhai_turn(slash=turn_slash, target=2),
            PassPlayer(),
            PassPlayer(),
        ],
        lambda e: ran_timing(e, Timing.TURN_AFTER_END),
    )
    assert _activation_queries(engine, XUSHU_ZHUHAI), (
        "别人的回合里【杀】次数不是闸门（W5-04 裁定）"
    )
    assert engine.state.player(1).hp == 3, "【诛害】的【杀】命中当前回合角色"


def test_zhuhai_needs_the_turn_player_to_have_dealt_damage():
    """反例（条件）：该角色本回合没造成过伤害 ⇒ 不触发。"""
    turn_slash = _cards("slash")[0]
    zhuhai_slash = _cards("slash")[1]
    state = _zhuhai_state(turn_seat=1)
    engine = Engine.from_state(state, seed=7)
    engine.state.player(0).hand.append(zhuhai_slash)
    engine.state.deck.remove(zhuhai_slash)

    run_until(
        engine,
        [
            _zhuhai_owner(slash=zhuhai_slash),
            _zhuhai_turn(slash=turn_slash, target=2, use=False),
            PassPlayer(),
            PassPlayer(),
        ],
        lambda e: ran_timing(e, Timing.TURN_AFTER_END),
    )

    assert _activation_queries(engine, XUSHU_ZHUHAI) == []
    assert zhuhai_slash in engine.state.player(0).hand


def test_the_awakened_state_and_the_star_grant_round_trip_through_a_replay():
    """觉醒位 / 授予 / 上限：录像重放后同一份事实（没有动作字段，按同一条触发重建）。"""
    hand = tuple(_cards("dodge")[:3])
    initial = _lvmeng_state(
        hp=1, hand=hand, target_hand=(_cards("dodge")[3],)
    )
    engine = Engine.from_state(initial.model_copy(deep=True), seed=7)
    run_until(
        engine,
        [_qinxue_player("draw_two"), PassPlayer()],
        lambda e: e.pending is not None and e.pending.kind == QueryKind.PLAY_PHASE.value,
    )

    seed, tape = tape_from_journal(engine.records)
    replay = Engine.from_state(initial.model_copy(deep=True), seed=seed)
    for action in tape:
        while replay.pending is None and not replay.finished:
            replay._step()
        assert not replay.finished, "磁带在下一次询问前就用尽了"
        assert action.answers_seq == replay.pending.seq
        replay.submit(action)
    while replay.pending is None and not replay.finished:
        replay._step()

    assert replay.state.skill_state == engine.state.skill_state, "per-instance 状态逐键相等"
    assert awakening_skill_awakened(replay.state, 0, LVMENG_QINXUE) is True
    assert replay.state.player(0).hp_max == 3
    assert replay.state.player(0).granted_skills == [LVMENG_GONGXIN]
    assert replay.journal() == engine.journal(), "重放的记录流逐字节相等"


def test_the_star_skills_have_no_instance_before_the_awakening():
    """验收 4（负向）：觉醒前武将牌上没有 ☆ 技能（载体的结构事实，不是"有但不生效"）。"""
    xushu = _xushu_state(hp=3)
    assert _hero_skill_instances(xushu, 0, XUSHU_JIANYAN) == []

    lvmeng = _lvmeng_state(hp=1, hand=tuple(_cards("dodge")[:3]))
    assert _hero_skill_instances(lvmeng, 0, LVMENG_GONGXIN) == []

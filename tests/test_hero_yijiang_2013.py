"""一将成名-2013：满宠【峻刑】【御策】（yijiang-2013-manchong-caochong 票 01；用户 2026-12-05 签 Q1–Q7）。

牌面（用户素材 ``一将成名-2013/满宠/技能.txt`` 逐字）：

    峻刑　出牌阶段限一次，你可以弃置任意张手牌，令一名其他角色选择一项：
          1.弃置一张与你弃置的牌类别均不同的手牌；2.翻面，摸等量的牌。
    御策　当你受到伤害后，你可以展示一张手牌，令伤害来源选择一项：
          1.弃置一张与你展示的牌类别不同的手牌；2.令你回复1点体力。

钉住的合同（逐条对应票面断言）：

1. **数据面**：``heroes.yijiang_2013.json`` 一条满宠（魏 / 男 / 3 体力 / 真名满宠），
   技能恰两条且进 ``CATALOG``；
2. **风格**：峻刑 = A 族两步清单（``card`` → ``seat``，已翻预发动）；御策 = ``DAMAGE_AFTER_TAKE``
   钩子 + 一步清单（展示），两条都翻预发动；
3. **峻刑 Q1**：目标那张手牌的大类必须与你弃置的**每一张**都不同（弃基本 ⇒ 目标基本牌不算）；
4. **峻刑 Q2 / 御策 Q5**：闭集收窄到只剩一项时**仍然问**；
5. **峻刑 Q3**：等量 = 实际弃置张数（翻面 + 摸 X）；
6. **御策 Q6**：展示只落 ``card_reveal``，牌不离开手牌；
7. **御策 Q4**：没有伤害来源时整条不触发；
8. **御策 Q5**：整次伤害一起防止 / 回复 1 点（多点伤害只触发一次）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import RuleConfig, hero_skill_id, load_content_pack, load_heroes
from sgs.engine import Engine
from sgs.skills import CATALOG
from sgs.state import (
    ActivateSkill,
    EndPhase,
    FrameKind,
    MoveReason,
    Pass,
    Phase,
    QueryKind,
    SelectCards,
    SelectOption,
)
from sgs.timing import Timing

from support import PassPlayer, SeatSpec, build_state, deck_excluding, run_queries

PACK = load_content_pack(deck_profile="standard_108")

MANCHONG = "manchong"
JUNXING = hero_skill_id(MANCHONG, "junxing")
YUCE = hero_skill_id(MANCHONG, "yuce")


# ---------------------------------------------------------------------------
# 驱动助手
# ---------------------------------------------------------------------------


def _ids(type_name: str, count: int = 1) -> tuple[int, ...]:
    from support import cards_of_type

    return tuple(cards_of_type(PACK, type_name)[:count])


def _pass_or_first(query: Any) -> Any:
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    return query.legal_actions[0]


def _end_phase(query: Any) -> Any:
    return next(a for a in query.legal_actions if isinstance(a, EndPhase))


def _skill_frame_popped(engine: Engine) -> bool:
    return any(
        record.kind == "frame"
        and record.op == "pop"
        and record.frame_kind is FrameKind.SKILL
        for record in engine.records
    )


def _deltas(engine: Engine, delta_type: str) -> list:
    return [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == delta_type
    ]


def _manchong_state(
    *,
    hand: tuple[int, ...] = (),
    other: SeatSpec | None = None,
    hp: int = 3,
    hp_max: int = 3,
    deck: tuple[int, ...] = (),
    phase: Any = Phase.PLAY,
):
    """两座局面：座位 0 = 满宠（3/3），座位 1 = 另一名角色（``other``）。"""
    other = other or SeatSpec()
    used = (*hand, *other.hand, *other.equip, *other.judge)
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=MANCHONG, hp=hp, hp_max=hp_max, hand=hand),
            other,
        ],
        deck=deck if deck else deck_excluding(PACK, *used),
        turn_seat=0,
        phase=phase,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )


def _park_at_play_phase(state: Any) -> Engine:
    engine = Engine.from_state(state, seed=1)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda e: e.pending is not None
        and str(getattr(e.pending.kind, "value", e.pending.kind)) == "PLAY_PHASE",
    )
    return engine


def _manifest_options(step: Any) -> tuple[str, ...]:
    seen: list[str] = []
    for row in step.pool:
        for option in row.options:
            if option not in seen:
                seen.append(option)
    return tuple(seen)


class _JunxingOwner:
    """座位 0（满宠）的应答：提交复合动作（选牌 + 选目标）；其余结束 / 放弃。"""

    def __init__(self, *, card: int, seat: int) -> None:
        self.card = card
        self.seat = seat
        self.activations = 0

    def respond(self, query: Any) -> Any:
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "PLAY_PHASE":
            if JUNXING not in query.preactivations:
                return _end_phase(query)
            self.activations += 1
            return ActivateSkill(
                skill_id=JUNXING,
                picks=(self.card,),
                choices=(f"seat:{self.seat}",),
                answers_seq=query.seq,
            )
        return _pass_or_first(query)


class _JunxingTarget:
    """座位 1（目标）的应答：二选一 + （选了弃牌时）挑一张合法手牌。"""

    def __init__(self, choice: str) -> None:
        self.choice = choice
        self.choice_queries: list = []
        self.pick_queries: list = []

    def respond(self, query: Any) -> Any:
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "SELECT_OPTION" and str(query.skill_id or "").endswith("junxing:choice"):
            self.choice_queries.append(query)
            for action in query.legal_actions:
                if isinstance(action, SelectOption) and action.choice == self.choice:
                    return action
        if kind == "SELECT_CARDS":
            self.pick_queries.append(query)
            return SelectCards(picks=(0,), answers_seq=query.seq)
        return _pass_or_first(query)


def _run_junxing(
    state: Any, *, owner: _JunxingOwner, target: _JunxingTarget
) -> Engine:
    engine = Engine.from_state(state, seed=1)
    run_queries(engine, [owner, target], _skill_frame_popped)
    return engine


# ---------------------------------------------------------------------------
# 1. 数据面 / 形状
# ---------------------------------------------------------------------------


def test_manchong_is_in_the_yijiang_2013_table_with_junxing_and_yuce() -> None:
    table = load_heroes("yijiang_2013")
    heroes = [hero for hero in table.heroes if hero.id == MANCHONG]
    assert len(heroes) == 1
    hero = heroes[0]
    assert hero.name == "满宠"
    assert hero.true_name == "满宠"
    assert hero.kingdom.value == "wei"
    assert hero.gender.value == "male"
    assert hero.hp_max == 3
    assert hero.version == "yijiang-2013"
    assert [skill.id for skill in hero.skills] == ["junxing", "yuce"]
    assert [skill.name for skill in hero.skills] == ["峻刑", "御策"]
    assert JUNXING in CATALOG and YUCE in CATALOG


def test_junxing_is_a_two_step_preactivated_flow() -> None:
    from sgs.skills import flow_for

    definition = CATALOG[JUNXING]
    assert definition.preactivated is True
    flow = flow_for(JUNXING)
    assert flow is not None
    assert tuple(step.key for step in flow.steps) == ("card", "seat")


def test_yuce_is_a_damage_after_hook_with_a_show_step() -> None:
    definition = CATALOG[YUCE]
    assert definition.preactivated is True
    assert len(definition.hooks) == 1
    hook = definition.hooks[0]
    assert hook.timing is Timing.DAMAGE_AFTER_TAKE
    assert hook.flow is not None
    assert tuple(step.key for step in hook.flow.steps) == ("card",)


def test_junxing_manifest_exposes_the_card_and_seat_steps() -> None:
    card = _ids("dodge")[0]
    state = _manchong_state(hand=(card,))
    engine = _park_at_play_phase(state)
    query = engine.pending
    assert JUNXING in query.preactivations
    first, second = tuple(query.preactivations[JUNXING])
    assert str(card) in _manifest_options(first)
    assert set(_manifest_options(second)) == {"seat:1"}


# ---------------------------------------------------------------------------
# 2. 峻刑：二选一 + 等量
# ---------------------------------------------------------------------------


def test_junxing_discards_your_cards_and_lets_the_target_flip() -> None:
    card = _ids("dodge")[0]
    state = _manchong_state(hand=(card,), other=SeatSpec(hand=()))
    engine = _run_junxing(
        state,
        owner=_JunxingOwner(card=card, seat=1),
        target=_JunxingTarget("junxing:flip"),
    )

    assert engine.state.player(1).flipped is True, "选② ⇒ 目标翻面"
    assert len(engine.state.player(1).hand) == 1, "并摸等量（1 张）"
    assert card in engine.state.discard, "你弃置的那张进了弃牌堆"
    assert card not in engine.state.player(0).hand


def test_junxing_target_option_one_requires_a_different_category() -> None:
    """弃了基本牌 ⇒ 目标手里的基本牌**不合法**（Q1 = 与每一张都比）。"""
    basic = _ids("slash")[0]
    other_basic = _ids("dodge")[0]
    equip = _ids("jueying")[0]
    state = _manchong_state(
        hand=(basic,), other=SeatSpec(hand=(other_basic, equip))
    )
    target = _JunxingTarget("junxing:discard")
    engine = _run_junxing(
        state, owner=_JunxingOwner(card=basic, seat=1), target=target
    )

    assert tuple(target.choice_queries[0].options) == (
        "junxing:discard",
        "junxing:flip",
    )
    query = target.pick_queries[0]
    assert [slot.card.card_id for slot in query.slots] == [equip], (
        "表里只能铺「与你弃置的牌类别均不同」的那张（基本牌不合法）"
    )
    assert equip in engine.state.discard
    assert other_basic in engine.state.player(1).hand, "同类基本牌没被弃"
    assert engine.state.player(1).flipped is False


def test_junxing_offers_only_the_flip_when_no_target_card_fits() -> None:
    """Q2：目标没有合法手牌 ⇒ 闭集只剩翻面，**仍然问**。"""
    basic = _ids("slash")[0]
    other_basic = _ids("dodge")[0]
    state = _manchong_state(hand=(basic,), other=SeatSpec(hand=(other_basic,)))
    target = _JunxingTarget("junxing:flip")
    engine = _run_junxing(
        state, owner=_JunxingOwner(card=basic, seat=1), target=target
    )

    assert tuple(target.choice_queries[0].options) == ("junxing:flip",)
    assert engine.state.player(1).flipped is True
    assert other_basic in engine.state.player(1).hand


def test_junxing_draws_as_many_as_you_discarded() -> None:
    """Q3：弃两张 ⇒ 等量 = 2（目标摸两张）。"""
    first = _ids("dodge")[0]
    second = _ids("peach")[0]
    state = _manchong_state(hand=(first, second), other=SeatSpec(hand=()))
    engine = Engine.from_state(state, seed=1)

    class _Owner(_JunxingOwner):
        def respond(self, query: Any) -> Any:
            kind = str(getattr(query.kind, "value", query.kind))
            if kind == "PLAY_PHASE":
                if JUNXING not in query.preactivations:
                    return _end_phase(query)
                return ActivateSkill(
                    skill_id=JUNXING,
                    picks=(first, second),
                    choices=("seat:1",),
                    answers_seq=query.seq,
                )
            return _pass_or_first(query)

    run_queries(engine, [_Owner(card=first, seat=1), _JunxingTarget("junxing:flip")], _skill_frame_popped)
    assert len(engine.state.player(1).hand) == 2, "等量 = 弃置张数 2"


# ---------------------------------------------------------------------------
# 3. 御策：展示 + 来源二选一
# ---------------------------------------------------------------------------


def _damage_engine(
    *, seats: list[SeatSpec], amount: int = 1, source: int | None = 1, target: int = 0
) -> Engine:
    """压一条人为的 ``DAMAGE`` 子帧（与【释衅】的测试同一手法）。"""
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, *[card for spec in seats for card in (*spec.hand, *spec.equip)]),
        turn_seat=0,
        rule_config=RuleConfig(player_count=len(seats)),
    )
    engine = Engine.from_state(state, seed=7)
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
    return engine


class _YuceOwner:
    """座位 0（满宠）的应答：发动御策 + 选一张手牌展示；其余放弃 / 结束。"""

    def __init__(self, *, card: int) -> None:
        self.card = card
        self.activations = 0

    def respond(self, query: Any) -> Any:
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "SKILL_ACTIVATION":
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == YUCE:
                    self.activations += 1
                    return ActivateSkill(
                        skill_id=YUCE,
                        picks=(self.card,),
                        answers_seq=query.seq,
                    )
        if kind == "PLAY_PHASE":
            return _end_phase(query)
        return _pass_or_first(query)


class _YuceSource:
    """座位 1（伤害来源）的应答：二选一 + （选了弃牌时）挑一张合法手牌。"""

    def __init__(self, choice: str) -> None:
        self.choice = choice
        self.choice_queries: list = []
        self.pick_queries: list = []

    def respond(self, query: Any) -> Any:
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "SELECT_OPTION" and str(query.skill_id or "").endswith("yuce:choice"):
            self.choice_queries.append(query)
            for action in query.legal_actions:
                if isinstance(action, SelectOption) and action.choice == self.choice:
                    return action
        if kind == "SELECT_CARDS":
            self.pick_queries.append(query)
            return SelectCards(picks=(0,), answers_seq=query.seq)
        return _pass_or_first(query)


def _run_yuce(engine: Engine, *, owner: _YuceOwner, source: _YuceSource) -> Engine:
    run_queries(
        engine,
        [owner, source],
        lambda e: e.finished
        or (e.pending is not None and e.pending.kind == QueryKind.PLAY_PHASE)
        or ran_damage_end(e),
    )
    return engine


def ran_damage_end(engine: Engine) -> bool:
    return any(
        record.kind == "timing" and record.timing is Timing.DAMAGE_END
        for record in engine.records
    )


def test_yuce_reveals_a_hand_card_and_the_source_discards_a_different_category() -> None:
    shown = _ids("slash")[0]
    other_basic = _ids("dodge")[0]
    equip = _ids("jueying")[0]
    engine = _damage_engine(
        seats=[
            SeatSpec(hero=MANCHONG, hp=3, hp_max=3, hand=(shown,)),
            SeatSpec(hand=(other_basic, equip)),
        ]
    )
    source = _YuceSource("yuce:discard")
    _run_yuce(engine, owner=_YuceOwner(card=shown), source=source)

    reveals = [record for record in _deltas(engine, "card_reveal") if record.card.card_id == shown]
    assert len(reveals) == 1, "展示落一条 card_reveal"
    assert shown in engine.state.player(0).hand, "展示不移动牌（Q6）"
    assert tuple(source.choice_queries[0].options) == ("yuce:discard", "yuce:recover")
    assert [slot.card.card_id for slot in source.pick_queries[0].slots] == [equip]
    assert equip in engine.state.discard
    assert engine.state.player(0).hp == 2, "来源弃牌 ⇒ 不回复（3 − 1 点伤害）"


def test_yuce_recovers_instead_when_the_source_chooses_so() -> None:
    shown = _ids("slash")[0]
    other_basic = _ids("dodge")[0]
    engine = _damage_engine(
        seats=[
            SeatSpec(hero=MANCHONG, hp=2, hp_max=3, hand=(shown,)),
            SeatSpec(hand=(other_basic,)),
        ]
    )
    _run_yuce(engine, owner=_YuceOwner(card=shown), source=_YuceSource("yuce:recover"))

    assert engine.state.player(0).hp == 2, "2 − 1 伤害 + 1 回复"


def test_yuce_offers_only_the_recovery_when_the_source_cannot_discard() -> None:
    """Q5：来源手里全是同一大类 ⇒ 只剩「令你回复1点体力」，仍然问。"""
    shown = _ids("slash")[0]
    other_basic = _ids("dodge")[0]
    engine = _damage_engine(
        seats=[
            SeatSpec(hero=MANCHONG, hp=2, hp_max=3, hand=(shown,)),
            SeatSpec(hand=(other_basic,)),
        ]
    )
    source = _YuceSource("yuce:recover")
    _run_yuce(engine, owner=_YuceOwner(card=shown), source=source)

    assert tuple(source.choice_queries[0].options) == ("yuce:recover",)
    assert engine.state.player(0).hp == 2


def test_yuce_is_not_offered_without_a_hand_card_or_a_source() -> None:
    """Q4：没有手牌可展示 / 伤害没有来源 ⇒ 整条不触发。"""
    # 没有手牌
    engine = _damage_engine(
        seats=[SeatSpec(hero=MANCHONG, hp=3, hp_max=3, hand=()), SeatSpec(hand=())]
    )
    owner = _YuceOwner(card=_ids("slash")[0])
    _run_yuce(engine, owner=owner, source=_YuceSource("yuce:recover"))
    assert owner.activations == 0, "手里没牌 ⇒ 展示不了 ⇒ 不触发"

    # 没有来源
    shown = _ids("slash")[0]
    engine = _damage_engine(
        seats=[
            SeatSpec(hero=MANCHONG, hp=3, hp_max=3, hand=(shown,)),
            SeatSpec(hand=(_ids("dodge")[0],)),
        ],
        source=None,
    )
    owner = _YuceOwner(card=shown)
    _run_yuce(engine, owner=owner, source=_YuceSource("yuce:recover"))
    assert owner.activations == 0, "无伤害来源 ⇒ 没有可问的对象 ⇒ 不触发"


def test_yuce_fires_once_per_damage_event() -> None:
    """Q5：一次 2 点伤害只触发一次（per_point=False），整次一起结算。"""
    shown = _ids("slash")[0]
    other_basic = _ids("dodge")[0]
    engine = _damage_engine(
        seats=[
            SeatSpec(hero=MANCHONG, hp=3, hp_max=3, hand=(shown,)),
            SeatSpec(hand=(other_basic,)),
        ],
        amount=2,
    )
    owner = _YuceOwner(card=shown)
    _run_yuce(engine, owner=owner, source=_YuceSource("yuce:discard"))

    assert owner.activations == 1, "一次伤害事件只有一次「是否发动」"


# ---------------------------------------------------------------------------
# 4. 曹冲：称象 / 仁心（yijiang-2013-manchong-caochong 票 02）
# ---------------------------------------------------------------------------

CAOCHONG = "caochong"
CHENGXIANG = hero_skill_id(CAOCHONG, "chengxiang")
RENXIN = hero_skill_id(CAOCHONG, "renxin")


def _rank_cards(*ranks: int) -> tuple[int, ...]:
    """按点数挑实体牌（同一点数取第一张；用例里只用小点数，标准 108 恒够）。"""
    picked: list[int] = []
    used: set[int] = set()
    for rank in ranks:
        for index, card in enumerate(PACK.deck.cards):
            if card.rank == rank and index not in used:
                used.add(index)
                picked.append(index)
                break
        else:  # pragma: no cover - 标准 108 一定有
            raise AssertionError(f"标准 108 里找不到点数 {rank}")
    return tuple(picked)


def _caochong_state(
    *, hand: tuple[int, ...] = (), equip: tuple[int, ...] = (), top: tuple[int, ...] = ()
):
    """两座局面：座位 0 = 曹冲（3/3）、座位 1 = 另一名角色；``top`` 是牌堆顶的四张。"""
    used = (*hand, *equip)
    rest = deck_excluding(PACK, *used, *top)
    return build_state(
        pack=PACK,
        seats=[SeatSpec(hero=CAOCHONG, hp=3, hp_max=3, hand=hand, equip=equip), SeatSpec()],
        deck=(*top, *rest),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )


def _push_damage(engine: Engine, *, source: int, target: int, amount: int = 1) -> None:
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


class _ChengxiangDriver:
    """座位 0（曹冲）：发动称象 + 选一组处理区里的牌；``picks`` 是槽位下标。"""

    def __init__(self, picks: tuple[int, ...]) -> None:
        self.picks = picks
        self.activations = 0
        self.pick_queries: list = []

    def respond(self, query: Any) -> Any:
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "SKILL_ACTIVATION":
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == CHENGXIANG:
                    self.activations += 1
                    return ActivateSkill(
                        skill_id=CHENGXIANG, answers_seq=query.seq
                    )
        if kind == "SELECT_CARDS":
            self.pick_queries.append(query)
            return SelectCards(picks=self.picks, answers_seq=query.seq)
        return _pass_or_first(query)


def _run_chengxiang(engine: Engine, driver: _ChengxiangDriver) -> Engine:
    run_queries(
        engine,
        [driver, PassPlayer()],
        lambda e: e.finished or ran_damage_end(e),
    )
    return engine


def test_caochong_is_in_the_yijiang_2013_table_with_chengxiang_and_renxin() -> None:
    table = load_heroes("yijiang_2013")
    heroes = [hero for hero in table.heroes if hero.id == CAOCHONG]
    assert len(heroes) == 1
    hero = heroes[0]
    assert hero.name == "曹冲"
    assert hero.true_name == "曹冲"
    assert hero.kingdom.value == "wei"
    assert hero.gender.value == "male"
    assert hero.hp_max == 3
    assert hero.version == "yijiang-2013"
    assert [skill.id for skill in hero.skills] == ["chengxiang", "renxin"]
    assert [skill.name for skill in hero.skills] == ["称象", "仁心"]
    assert CHENGXIANG in CATALOG and RENXIN in CATALOG


def test_chengxiang_is_a_zero_step_flow_and_renxin_a_damage_take_hook() -> None:
    from sgs.skills import flow_for

    chengxiang = CATALOG[CHENGXIANG]
    assert chengxiang.preactivated is False, "零步流水线 + 手写多选面 ⇒ 不翻预发动"
    assert flow_for(CHENGXIANG).steps == ()

    renxin = CATALOG[RENXIN]
    assert renxin.preactivated is True
    hook = renxin.hooks[0]
    assert hook.timing is Timing.DAMAGE_TAKE
    assert tuple(step.key for step in flow_for(RENXIN).steps) == ("card",)


def test_chengxiang_reveals_four_and_gains_a_legal_subset() -> None:
    top = _rank_cards(3, 7, 8, 2)
    engine = Engine.from_state(_caochong_state(top=top), seed=7)
    _push_damage(engine, source=1, target=0)
    driver = _ChengxiangDriver(picks=(0, 3))  # 3 + 2 = 5 ≤ 13
    _run_chengxiang(engine, driver)

    assert driver.activations == 1
    query = driver.pick_queries[0]
    assert [slot.card.card_id for slot in query.slots] == list(top), "面 = 亮出的那四张"
    assert query.spec.max_rank_sum == 13
    assert query.spec.total == (0, 4)
    hand = set(engine.state.player(0).hand)
    assert set(top[:1]) <= hand and set(top[3:]) <= hand
    assert top[1] in engine.state.discard and top[2] in engine.state.discard


def test_chengxiang_rejects_the_subsets_over_thirteen() -> None:
    top = _rank_cards(3, 7, 8, 2)
    engine = Engine.from_state(_caochong_state(top=top), seed=7)
    _push_damage(engine, source=1, target=0)
    driver = _ChengxiangDriver(picks=())
    _run_chengxiang(engine, driver)

    legal = {
        tuple(action.picks)
        for action in driver.pick_queries[0].legal_actions
        if isinstance(action, SelectCards)
    }
    ranks = {0: 3, 1: 7, 2: 8, 3: 2}
    for picks in legal:
        assert sum(ranks[index] for index in picks) <= 13, picks
    assert (1, 2) not in legal, "7 + 8 = 15 ⇒ 不在候选里"
    assert (0, 1, 3) in legal, "3 + 7 + 2 = 12 ⇒ 合法"
    assert () in legal, "0 张也合法"


def test_chengxiang_can_gain_nothing() -> None:
    top = _rank_cards(3, 7, 8, 2)
    engine = Engine.from_state(_caochong_state(top=top), seed=7)
    _push_damage(engine, source=1, target=0)
    driver = _ChengxiangDriver(picks=())
    _run_chengxiang(engine, driver)

    assert list(engine.state.player(0).hand) == []
    assert all(card in engine.state.discard for card in top), "全部置入弃牌堆"


def test_pick_completions_grey_the_card_that_would_exceed_the_sum() -> None:
    """预览口径（与前端同一份判据）：选 3 + 7 之后，8 不再出现在任何合法补全里、2 仍在。"""
    from sgs.effects import pick_completions
    from sgs.state import CardRef, SelectionSpec, Slot, Zone, ZoneRef

    ranks = (3, 7, 8, 2)
    slots = tuple(
        Slot(
            ref=ZoneRef(Zone.PROCESSING),
            card=CardRef(
                card_id=100 + index,
                type="slash",
                name="杀",
                suit="spade",
                rank=rank,
            ),
        )
        for index, rank in enumerate(ranks)
    )
    spec = SelectionSpec(zones=(Zone.PROCESSING,), total=(0, 4), max_rank_sum=13)
    completions = pick_completions(slots, spec, (0, 1))
    reachable = {index for combo in completions for index in combo}
    assert 3 in reachable, "2 仍亮（10 + 2 ≤ 13）"
    assert 2 not in reachable, "8 置灰（10 + 8 > 13）"
    assert (0, 1, 2) not in completions


def test_chengxiang_short_deck_ends_in_a_draw() -> None:
    top = _rank_cards(3)
    state = _caochong_state(top=())
    state.deck = list(top)  # 牌堆只剩 1 张、弃牌堆空
    engine = Engine.from_state(state, seed=7)
    _push_damage(engine, source=1, target=0)
    driver = _ChengxiangDriver(picks=())
    _run_chengxiang(engine, driver)

    assert engine.finished
    tail = engine.records[-1]
    assert tail.kind == "game_end"
    assert tail.result == "draw" and tail.reason == "both_decks_empty"


def test_a_cancelled_chengxiang_pick_still_discards_the_revealed_cards() -> None:
    """取消 ≠ 空选：不获得任何牌，但**已经亮出的四张**必须收进弃牌堆（票 02）。

    `ask_selection` 的取消哨兵出现在 `need_open_cards` **之后**（四张已进处理区）；只"停段
    不搬"会让它们永久留在处理区（终局 `_teardown_processing` 才收）。手压一条 SKILL 帧 +
    让持有者在窗口外阵亡 ⇒ 这一问被引擎取消，直接调提交点覆盖该分支。
    """
    from sgs.skills.hero_yijiang_2013 import _chengxiang_effect

    top = _rank_cards(3, 7, 8, 2)
    engine = Engine.from_state(_caochong_state(top=top), seed=7)
    frame = engine.push_frame(
        FrameKind.SKILL,
        {"skill_owner": 0, "source": 0, "skill_id": CHENGXIANG},
        timing=Timing.DAMAGE_AFTER_TAKE,
    )
    engine.state.player(0).alive = False  # 窗口外阵亡 ⇒ 这一问被取消

    assert _chengxiang_effect(engine, frame, {}) is None
    assert list(engine.state.processing) == [], "亮出的四张不许留在处理区"
    assert set(top) <= set(engine.state.discard), "不获得 ⇒ 四张全部置入弃牌堆"
    assert list(engine.state.player(0).hand) == [], "取消不是'获得其中若干张'"


class _RenxinDriver:
    """座位 0（曹冲）：发动仁心并选指定的装备牌；其余放弃。"""

    def __init__(self, card: int) -> None:
        self.card = card
        self.activations = 0

    def respond(self, query: Any) -> Any:
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "SKILL_ACTIVATION":
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == RENXIN:
                    self.activations += 1
                    return ActivateSkill(
                        skill_id=RENXIN, picks=(self.card,), answers_seq=query.seq
                    )
        return _pass_or_first(query)


def _renxin_engine(
    *,
    hand: tuple[int, ...] = (),
    equip: tuple[int, ...] = (),
    target_hp: int = 1,
    amount: int = 1,
    flipped: bool = False,
) -> Engine:
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=CAOCHONG, hp=3, hp_max=3, hand=hand, equip=equip),
            SeatSpec(hp=target_hp, hp_max=4),
        ],
        deck=deck_excluding(PACK, *hand, *equip),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    if flipped:
        state.player(0).flipped = True
    engine = Engine.from_state(state, seed=7)
    _push_damage(engine, source=1, target=1, amount=amount)
    return engine


def test_renxin_costs_a_flip_and_an_equipment_card_and_prevents_the_damage() -> None:
    equipment = _ids("jueying")[0]
    basic = _ids("dodge")[0]
    engine = _renxin_engine(hand=(equipment, basic))
    driver = _RenxinDriver(equipment)
    run_queries(engine, [driver, PassPlayer()], lambda e: ran_damage_end(e))

    assert driver.activations == 1
    assert equipment in engine.state.discard, "弃置的是那张装备牌"
    assert basic in engine.state.player(0).hand, "非装备牌不在面里、也没被弃"
    assert engine.state.player(0).flipped is True, "翻面"
    assert engine.state.player(1).hp == 1, "整次伤害被防止"
    assert engine.state.player(1).damage_taken_ever == 0


def test_renxin_takes_an_equipment_card_from_the_equip_zone() -> None:
    equipment = _ids("jueying")[0]
    engine = _renxin_engine(equip=(equipment,))
    driver = _RenxinDriver(equipment)
    run_queries(engine, [driver, PassPlayer()], lambda e: ran_damage_end(e))

    assert driver.activations == 1
    assert equipment in engine.state.discard


def test_renxin_toggles_a_back_facing_hero_card_back_to_the_front() -> None:
    equipment = _ids("jueying")[0]
    engine = _renxin_engine(hand=(equipment,), flipped=True)
    driver = _RenxinDriver(equipment)
    run_queries(engine, [driver, PassPlayer()], lambda e: ran_damage_end(e))

    assert engine.state.player(0).flipped is False, "背面朝上时翻面 = 翻回正面（toggle）"
    assert engine.state.player(1).hp == 1, "照样防止"


def test_renxin_prevents_the_whole_damage_once() -> None:
    equipment = _ids("jueying")[0]
    engine = _renxin_engine(hand=(equipment,), amount=4)
    driver = _RenxinDriver(equipment)
    run_queries(engine, [driver, PassPlayer()], lambda e: ran_damage_end(e))

    assert engine.state.player(1).hp == 1, "4 点也是整次防止"
    assert driver.activations == 1


def test_renxin_only_fires_for_another_character_at_one_hp() -> None:
    equipment = _ids("jueying")[0]
    # 目标体力 2：条件不成立
    engine = _renxin_engine(hand=(equipment,), target_hp=2)
    driver = _RenxinDriver(equipment)
    run_queries(engine, [driver, PassPlayer()], lambda e: ran_damage_end(e))
    assert driver.activations == 0
    assert engine.state.player(1).hp == 1, "照常扣血"

    # 没有装备牌：条件不成立
    engine = _renxin_engine(hand=(_ids("dodge")[0],))
    driver = _RenxinDriver(equipment)
    run_queries(engine, [driver, PassPlayer()], lambda e: ran_damage_end(e))
    assert driver.activations == 0

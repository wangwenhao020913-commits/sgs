"""SP武将组3·SP蔡文姬（sp3-caiwenji 票 01）：【陈情】【默识】。

口径 = 用户 2026-12-14 签的 Q1–Q7（票面 ``.scratch/sp3-caiwenji/issues/01-caiwenji.md``
§0.2）：

- **Q1 = 排除两个**：陈情的「另一名其他角色」= 排除持有者与濒死者；
- **Q2 = 手牌 + 装备**：陈情「弃置四张牌」恰好 4 张、两区都可点；
- **Q3 = 记录口径**：默识按牌名记、只记使用（含视为使用 / 转化产物）、作用域 = 本回合出牌阶段；
- **Q4 = 第一张不可用 ⇒ 整条不发动**（酒已喝 / 桃满血 / 无懈无目标 / 杀无目标 …）；
- **Q5 = 产物**：类型 / 属性随记录，花色 / 点数 / 颜色随所用的那张手牌；
- **Q6 = 两段都能放弃**：放弃第一段 ⇒ 第二段不问、不能单独发动；
- **Q7 = 按"新开的一幕濒死"触发**：同一座位被护栏拦住；另一座位插入照常触发。

三条断言的形状：**声明面**（钩子 / 流水线 / 可见性）、**引擎真路径**（`Engine` + 脚本
参与者，不手写结算）、**产品读口**（`descriptions.json` / AI 三张表）。
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parent.parent


def _bootstrap() -> None:
    for entry in (REPO_ROOT / "tools", REPO_ROOT / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))


_bootstrap()

from sgs.agents import heuristic  # noqa: E402
from sgs.data import Identity, RuleConfig, load_content_pack, load_heroes  # noqa: E402
from sgs.engine import Engine  # noqa: E402
from sgs.skills import CATALOG  # noqa: E402
from sgs.skills import hero_sp3  # noqa: E402
from sgs.skills.catalog import (  # noqa: E402
    MATCH_OWNER_KEY,
    BadgeKind,
    mark_round_skill_used,
    round_skill_uses,
)
from sgs_web import projection  # noqa: E402
from sgs.skills.hero_sp3 import (  # noqa: E402
    CAIWENJI_SP,
    CHENQING,
    MOSHI,
    moshi_recorded_types,
)
from sgs.skills.virtual import pure_virtual_card  # noqa: E402
from sgs.state import (  # noqa: E402
    ActivateSkill,
    EndPhase,
    Pass,
    Phase,
    SelectCards,
    SelectOption,
    UseCard,
)
from sgs.timing import Timing  # noqa: E402
from sgs_web.descriptions import SKILL_DESCRIPTIONS  # noqa: E402

from support import (  # noqa: E402
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    ran_timing,
    run_queries,
)

PACK = load_content_pack(deck_profile="standard_108")
HERO = CAIWENJI_SP
CARDS = PACK.deck.cards
SLASHES = cards_of_type(PACK, "slash")
DODGES = cards_of_type(PACK, "dodge")
PEACHES = cards_of_type(PACK, "peach")
SLASH = SLASHES[0]
DODGE = DODGES[0]
PEACH = PEACHES[0]

_SUIT_CARDS: dict[str, int] = {}
for _index, _card in enumerate(CARDS):
    if _card.type in ("slash", "dodge", "peach") and _card.suit is not None:
        _SUIT_CARDS.setdefault(_card.suit.value, _index)
FOUR_SUITS = tuple(_SUIT_CARDS[suit] for suit in ("heart", "diamond", "club", "spade"))
"""四张不同花色的实体牌（陈情弃置面用）。"""

HEART_CARDS = tuple(
    index
    for index, card in enumerate(CARDS)
    if card.type in ("slash", "dodge", "peach") and card.suit.value == "heart"
)[:4]
"""四张同花色实体牌（"不是四色"的对照组）。"""


# ---------------------------------------------------------------------------
# 公共垫片
# ---------------------------------------------------------------------------


class _Driver:
    """脚本参与者：按构造好的计划作答，记下每一次询问。"""

    def __init__(
        self,
        *,
        use: tuple[int, ...] = (),
        use_target: int | None = None,
        activate: str | None = None,
        seat_pick: str | None = None,
        discard_ids: tuple[int, ...] = (),
        first_pick: int | None = None,
        second_pick: int | None = None,
    ) -> None:
        self.use = list(use)
        self.use_target = use_target
        self.activate = activate
        self.seat_pick = seat_pick
        self.discard_ids = tuple(discard_ids)
        self.first_pick = first_pick
        self.second_pick = second_pick
        self.queries: list = []

    @staticmethod
    def _kind(query) -> str:
        return str(getattr(query.kind, "value", query.kind))

    @staticmethod
    def _skill(query) -> str:
        return str(getattr(query, "skill_id", "") or "")

    def _card_action(self, query, card_id: int | None):
        if card_id is None:
            return None
        for action in query.legal_actions:
            if not isinstance(action, SelectCards):
                continue
            ids = {
                query.slots[position].card.card_id
                for position in action.picks
                if position < len(query.slots)
                and query.slots[position].card is not None
            }
            if ids == {card_id}:
                return action
        return None

    def respond(self, query):
        self.queries.append(query)
        kind = self._kind(query)
        skill = self._skill(query)
        if kind == "PLAY_PHASE":
            if self.use:
                card_id = self.use[0]
                for action in query.legal_actions:
                    if (
                        isinstance(action, UseCard)
                        and action.card.card_id == card_id
                        and (self.use_target is None or action.targets == (self.use_target,))
                    ):
                        self.use.pop(0)
                        return action
            for action in query.legal_actions:
                if isinstance(action, EndPhase):
                    return action
        if kind == "SKILL_ACTIVATION" and self.activate is not None:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == self.activate:
                    return action
        if kind == "SELECT_OPTION":
            if self.seat_pick is not None:
                for action in query.legal_actions:
                    if isinstance(action, SelectOption) and str(action.choice) == self.seat_pick:
                        self.seat_pick = None
                        return action
            for action in query.legal_actions:
                if isinstance(action, SelectOption) and str(action.choice).startswith("seat:"):
                    return action
        if kind == "SELECT_CARDS":
            if skill.endswith(":discard") and self.discard_ids:
                for action in query.legal_actions:
                    if not isinstance(action, SelectCards):
                        continue
                    ids = {
                        query.slots[position].card.card_id
                        for position in action.picks
                        if position < len(query.slots)
                        and query.slots[position].card is not None
                    }
                    if ids == set(self.discard_ids):
                        self.discard_ids = ()
                        return action
            if skill.endswith(":second-card"):
                picked = self._card_action(query, self.second_pick)
                if picked is not None:
                    self.second_pick = None
                    return picked
                for action in query.legal_actions:
                    if isinstance(action, Pass):
                        return action
            if not skill:
                picked = self._card_action(query, self.first_pick)
                if picked is not None:
                    self.first_pick = None
                    return picked
                if self.first_pick is None:
                    for action in query.legal_actions:
                        if isinstance(action, Pass):
                            return action
            picks = [action for action in query.legal_actions if isinstance(action, SelectCards)]
            if picks:
                return max(picks, key=lambda action: len(action.picks))
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        for action in query.legal_actions:
            if isinstance(action, EndPhase):
                return action
        return query.legal_actions[0]


class _Host:
    """只带技能回调用到的那几个属性的最小宿主。"""

    def __init__(self, state) -> None:
        self.state = state

    def suspended(self, value) -> bool:
        return False

    def cancelled(self, value) -> bool:
        return False


def _frame(**data) -> SimpleNamespace:
    return SimpleNamespace(data=dict(data))


def _state(*, seats, turn_seat: int = 0, phase=None):
    used = {card for spec in seats for card in (*spec.hand, *spec.equip, *spec.judge)}
    return build_state(
        pack=PACK,
        seats=list(seats),
        deck=deck_excluding(PACK, *sorted(used)),
        turn_seat=turn_seat,
        phase=phase,
        rule_config=RuleConfig(player_count=len(seats), first_seat=0),
    )


def _four_card_engine(*, deck_head, chosen_id: str = "seat:0", extra_hand=()):
    """攻击者在 0 号、濒死者在 1 号、蔡文姬在 2 号的四座局。"""
    seats = [
        SeatSpec(hand=(SLASH, *extra_hand), identity=Identity.LORD),
        SeatSpec(hp=1, hp_max=4, identity=Identity.LOYALIST),
        SeatSpec(hero=HERO, hp=3, hp_max=3, identity=Identity.REBEL),
        SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL),
    ]
    engine = Engine.from_state(
        build_state(
            pack=PACK,
            seats=seats,
            deck=(*deck_head, *deck_excluding(PACK, *deck_head, SLASH, *extra_hand)),
            turn_seat=0,
            rule_config=RuleConfig(player_count=4, first_seat=0),
        ),
        seed=1,
    )
    attacker = _Driver(use=(SLASH,), use_target=1, discard_ids=tuple(deck_head))
    owner = _Driver(activate=CHENQING, seat_pick=chosen_id)
    return engine, [attacker, _Driver(), owner, _Driver()], attacker, owner


# ---------------------------------------------------------------------------
# 数据面 / 声明面
# ---------------------------------------------------------------------------


def test_caiwenji_sp_is_in_the_sp3_table_with_two_skills() -> None:
    heroes = {hero.id: hero for hero in load_heroes("sp3").heroes}
    assert HERO in heroes, "sp3 表里没有 SP蔡文姬"
    hero = heroes[HERO]
    assert (hero.name, hero.true_name, hero.hp_max) == ("SP蔡文姬", "蔡文姬", 3)
    assert str(hero.kingdom) == "Kingdom.WEI" and str(hero.gender) == "Gender.FEMALE"
    assert hero.version == "sp3" and hero.enabled is True
    assert [(skill.id, skill.name) for skill in hero.skills] == [
        ("chenqing", "陈情"),
        ("moshi", "默识"),
    ]


def test_the_two_skills_are_normal_unlocked_hooks() -> None:
    for skill_id in (CHENQING, MOSHI):
        definition = CATALOG[skill_id]
        assert definition.locked is False, f"{skill_id}：牌面没有「锁定技」"
    chenqing = {hook.timing: hook for hook in CATALOG[CHENQING].hooks}
    assert set(chenqing) == {Timing.NEAR_DEATH_ENTER}
    assert chenqing[Timing.NEAR_DEATH_ENTER].condition is not None
    moshi = {hook.timing: hook for hook in CATALOG[MOSHI].hooks}
    assert set(moshi) == {Timing.USE_ON_USE, Timing.TURN_START, Timing.PHASE_FINISH}
    for timing in (Timing.USE_ON_USE, Timing.TURN_START):
        assert moshi[timing].forced is True and moshi[timing].bookkeeping is True
        assert moshi[timing].flow is None and moshi[timing].handler is not None
    assert moshi[Timing.PHASE_FINISH].condition is not None
    flow = CATALOG[MOSHI].hooks[2].flow
    assert flow is not None and [step.key for step in flow.steps] == ["card"]
    assert CATALOG[MOSHI].hooks[2].flow.steps[0].optional is True, "Q6：第一段可放弃"
    assert CATALOG[CHENQING].hooks[0].flow is not None
    assert CATALOG[CHENQING].hooks[0].flow.steps == (), "陈情是零步流水线"
    assert CATALOG[MOSHI].badge is BadgeKind.WINDOW, "默识的座位标签（用户点名的组件）"
    assert MOSHI in projection.BADGE_PROVIDERS, "BADGE_PROVIDERS 缺默识的构造器"
    assert set(CATALOG[CHENQING].step_requirements or {}) == {"seat", "discard"}
    assert set(CATALOG[MOSHI].step_requirements or {}) == {
        "card",
        "target",
        "designation",
        "second-card",
    }


def test_the_descriptions_and_ai_tables_cover_both_skills() -> None:
    assert CHENQING in SKILL_DESCRIPTIONS and "每轮限一次" in SKILL_DESCRIPTIONS[CHENQING]
    assert MOSHI in SKILL_DESCRIPTIONS and "第一张" in SKILL_DESCRIPTIONS[MOSHI]
    for skill_id in (CHENQING, MOSHI):
        assert skill_id in heuristic.SKILL_VALUES, f"SKILL_VALUES 缺 {skill_id}"
    for prefix in (
        "hero.caiwenji_sp.moshi:target",
        "hero.caiwenji_sp.moshi:designation",
    ):
        assert prefix in heuristic._HOSTILE_SEAT_STEPS, f"_HOSTILE_SEAT_STEPS 缺 {prefix}"


# ---------------------------------------------------------------------------
# 陈情：Q1 / Q2 / Q7（真引擎）
# ---------------------------------------------------------------------------


def test_chenqing_fires_for_another_characters_near_death_and_can_save_it() -> None:
    engine, players, attacker, owner = _four_card_engine(deck_head=FOUR_SUITS)
    run_queries(
        engine,
        players,
        lambda e: ran_timing(e, Timing.TURN_END) or e.finished,
        limit=20_000,
    )

    offers = [
        query
        for query in owner.queries
        if _Driver._kind(query) == "SKILL_ACTIVATION"
        and _Driver._skill(query) == CHENQING
    ]
    assert offers, "另一名角色进入濒死 ⇒ 陈情要问"
    assert any(
        isinstance(action, ActivateSkill) and action.skill_id == CHENQING
        for action in offers[0].legal_actions
    )
    seat_queries = [
        query
        for query in owner.queries
        if _Driver._kind(query) == "SELECT_OPTION"
        and _Driver._skill(query).endswith(":seat")
    ]
    assert seat_queries, "选「另一名其他角色」那一问必须出现"
    seat_choices = {
        str(action.choice)
        for action in seat_queries[0].legal_actions
        if isinstance(action, SelectOption)
    }
    assert seat_choices == {"seat:0", "seat:3"}, (
        f"Q1：排除持有者（2）与濒死者（1）；实得 {seat_choices}"
    )

    discard_queries = [
        query
        for query in attacker.queries
        if _Driver._kind(query) == "SELECT_CARDS"
        and _Driver._skill(query).endswith(":discard")
    ]
    assert discard_queries, "被令角色要自己选四张"
    spec = discard_queries[0].spec
    assert spec.total == (4, 4)
    assert set(spec.zones) == {"hand", "equip"} or len(spec.zones) == 2, (
        f"Q2：手牌 + 装备；实得 {spec.zones}"
    )
    assert engine.state.player(1).alive is True
    assert engine.state.player(1).hp == 1, "四色弃置 ⇒ 视为使用【桃】回复 1 点"
    assert round_skill_uses(engine.state, 2, CHENQING) == 1, "每轮限一次：发动即计数"


def test_chenqing_without_four_suits_does_not_use_a_peach() -> None:
    engine, players, _attacker, _owner = _four_card_engine(deck_head=HEART_CARDS)
    run_queries(
        engine,
        players,
        lambda e: ran_timing(e, Timing.TURN_END) or e.finished,
        limit=20_000,
    )
    assert engine.state.player(1).alive is False, "四张同花色 ⇒ 不视为使用【桃】"


def test_chenqing_is_not_offered_when_no_third_character_exists() -> None:
    seats = [
        SeatSpec(hero=HERO, hand=(SLASH,), hp=3, hp_max=3, identity=Identity.LORD),
        SeatSpec(hp=1, hp_max=4, identity=Identity.REBEL),
    ]
    engine = Engine.from_state(
        build_state(
            pack=PACK,
            seats=seats,
            deck=deck_excluding(PACK, SLASH),
            turn_seat=0,
            rule_config=RuleConfig(player_count=2, first_seat=0),
        ),
        seed=1,
    )
    owner = _Driver(use=(SLASH,), use_target=1, activate=CHENQING)
    players = [owner, _Driver()]
    run_queries(engine, players, lambda e: e.finished or not e.state.player(1).alive)
    assert not [
        query
        for query in owner.queries
        if _Driver._kind(query) == "SKILL_ACTIVATION"
        and _Driver._skill(query) == CHENQING
    ], "没有第三个角色 ⇒ 连「是否发动」都不问"


def test_chenqing_condition_respects_the_round_limit() -> None:
    state = _state(
        seats=[
            SeatSpec(hero=HERO, hp=3, hp_max=3),
            SeatSpec(hp=1),
            SeatSpec(hp=4),
            SeatSpec(hp=4),
        ]
    )
    host = _Host(state)
    frame = _frame(**{MATCH_OWNER_KEY: 0, "target": 1})
    assert hero_sp3._chenqing_condition(host, frame) is True
    mark_round_skill_used(state, 0, CHENQING)
    assert hero_sp3._chenqing_condition(host, frame) is False, "每轮限一次"


def test_chenqing_skips_the_peach_when_the_dying_character_is_already_saved() -> None:
    """G11：弃置段把濒死者救回（或已死）⇒ 桃段不发生（不重复回复）。"""
    state = _state(
        seats=[
            SeatSpec(hero=HERO, hp=3, hp_max=3),
            SeatSpec(hp=0, hp_max=4),
            SeatSpec(hp=4),
            SeatSpec(hp=4),
        ]
    )
    state.player(1).hp = 1  # 已被别的效果救回
    host = _Host(state)
    frame = _frame(**{MATCH_OWNER_KEY: 0, "target": 1, "skill_owner": 0})
    frame.data[hero_sp3._CHENQING_STAGE] = "peach"
    frame.data[hero_sp3._CHENQING_SEAT] = 2
    frame.data[hero_sp3._CHENQING_DISCARD] = FOUR_SUITS
    frame.data[hero_sp3._CHENQING_PEACH_DONE] = False
    result = hero_sp3._chenqing_effect(host, frame, {})
    assert result is None
    assert state.player(1).hp == 1, "没有第二次回复"


# ---------------------------------------------------------------------------
# 默识：记录口径（Q3）
# ---------------------------------------------------------------------------


def _play_state(*, hand=(SLASH,)) -> tuple[object, _Host]:
    state = _state(seats=[SeatSpec(hero=HERO, hand=tuple(hand), hp=2, hp_max=3), SeatSpec()])
    state.phase = Phase.PLAY
    state.turn_seat = 0
    return state, _Host(state)


def test_moshi_records_only_uses_in_the_owners_play_phase() -> None:
    state, host = _play_state()
    hero_sp3._moshi_note(
        host,
        _frame(**{MATCH_OWNER_KEY: 0, "source": 0, "card": pure_virtual_card(state, "fire_slash")}),
    )
    assert moshi_recorded_types(state, 0) == ("fire_slash",), "按牌名记（火杀 ≠ 杀）"

    hero_sp3._moshi_note(
        host,
        _frame(**{MATCH_OWNER_KEY: 0, "source": 1, "card": pure_virtual_card(state, "slash")}),
    )
    assert moshi_recorded_types(state, 0) == ("fire_slash",), "别人用的不记"

    state.phase = Phase.DRAW
    hero_sp3._moshi_note(
        host,
        _frame(**{MATCH_OWNER_KEY: 0, "source": 0, "card": pure_virtual_card(state, "peach")}),
    )
    assert moshi_recorded_types(state, 0) == ("fire_slash",), "不是自己的出牌阶段不记"

    hero_sp3._moshi_reset(host, _frame(**{MATCH_OWNER_KEY: 0}))
    assert moshi_recorded_types(state, 0) == (), "TURN_START 清零"


def test_moshi_records_at_most_two_names_in_order() -> None:
    state, host = _play_state()
    for type_id in ("slash", "peach", "dodge"):
        hero_sp3._moshi_note(
            host,
            _frame(**{MATCH_OWNER_KEY: 0, "source": 0, "card": pure_virtual_card(state, type_id)}),
        )
    assert moshi_recorded_types(state, 0) == ("slash", "peach"), "只留前两张（按使用顺序）"


def test_moshi_only_records_basic_and_normal_trick_cards() -> None:
    """用户报障的序列：藤甲 → 乐不思蜀 → 杀 → 白银狮子 → 铁索连环 ⇒ 记录 = 杀、铁索连环。

    装备牌（藤甲 / 白银狮子）与延时锦囊（乐不思蜀）**不占**第一 / 第二槽——记录只认
    基本牌与普通锦囊（"使用过的第一张**基本牌**或**普通锦囊牌**"）。
    """
    state, host = _play_state()
    # 藤甲 / 白银狮子 / 铁索连环是**军争**牌（108 档没有），而钩子只读 ``card.type``，
    # 故这里直接给牌面替身；过滤判据与牌堆档位无关。
    sequence = ("vine_armor", "indulgence", "slash", "silver_lion", "iron_chain")
    for type_id in sequence:
        card = SimpleNamespace(type=type_id)
        hero_sp3._moshi_note(
            host,
            _frame(**{MATCH_OWNER_KEY: 0, "source": 0, "card": card}),
        )
    assert moshi_recorded_types(state, 0) == ("slash", "iron_chain"), (
        f"装备 / 延时锦囊不得挤掉基本牌 / 普通锦囊的位置；实得 {moshi_recorded_types(state, 0)}"
    )


def test_the_moshi_badge_lists_the_recorded_card_names() -> None:
    """用户点名的组件：「默识1：杀；默识2：铁索连环」（只记到一张就只画第一段）。"""
    state = _state(seats=[SeatSpec(hero=HERO, hand=(DODGE,), hp=2, hp_max=3), SeatSpec(hp=4)])
    empty = [
        tag
        for tag in projection.seat_hero_tags(state, 0)
        if tag.get("tag") == "moshi"
    ]
    assert empty == [], "两张都空 ⇒ 不画"

    hero_sp3._write(
        state,
        0,
        MOSHI,
        set_mask=hero_sp3._set_slot(0, 0, hero_sp3._MOSHI_TYPE_INDEX["slash"]),
    )
    labels = [
        tag["label"]
        for tag in projection.seat_hero_tags(state, 0)
        if tag.get("tag") == "moshi"
    ]
    assert labels == ["默识1：杀"], f"只记到第一张；实得 {labels}"

    hero_sp3._write(
        state,
        0,
        MOSHI,
        set_mask=hero_sp3._set_slot(0, 1, hero_sp3._MOSHI_TYPE_INDEX["iron_chain"]),
    )
    labels = [
        tag["label"]
        for tag in projection.seat_hero_tags(state, 0)
        if tag.get("tag") == "moshi"
    ]
    assert labels == ["默识1：杀；默识2：铁索连环"], f"实得 {labels}"


def test_moshi_does_not_record_played_cards() -> None:
    timings = {hook.timing for hook in CATALOG[MOSHI].hooks}
    assert Timing.PLAY_ON_PLAY not in timings, "Q3：打出不算"


# ---------------------------------------------------------------------------
# 默识：Q4 / Q5 / Q6（真引擎）
# ---------------------------------------------------------------------------


def _moshi_engine(*, record, hand, owner_hp: int = 2):
    """座位 0 = 蔡文姬；记录在**出牌阶段结束后**手写（绕开 TURN_START 的清零）。"""
    seats = [
        SeatSpec(hero=HERO, hand=tuple(hand), hp=owner_hp, hp_max=3, identity=Identity.LORD),
        SeatSpec(hp=4, hp_max=4, identity=Identity.LOYALIST),
        SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL),
        SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL),
    ]
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, *hand),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4, first_seat=0),
    )
    engine = Engine.from_state(state, seed=1)
    driver = _Driver(
        activate=MOSHI,
        first_pick=hand[0],
        second_pick=hand[1] if len(hand) > 1 else None,
        seat_pick="seat:1",
    )
    return engine, [driver, _Driver(), _Driver(), _Driver()], driver, record


def _write_record(engine, record) -> None:
    mask = 0
    for slot, type_id in enumerate(record):
        mask |= hero_sp3._set_slot(0, slot, hero_sp3._MOSHI_TYPE_INDEX[type_id])
    hero_sp3._write(engine.state, 0, MOSHI, set_mask=mask)


def test_moshi_copies_the_first_and_second_recorded_cards() -> None:
    hand = (DODGE, PEACH)
    engine, players, driver, record = _moshi_engine(record=("slash", "peach"), hand=hand)
    run_queries(engine, players, lambda e: ran_timing(e, Timing.PHASE_PLAY_END), limit=20_000)
    _write_record(engine, record)
    run_queries(engine, players, lambda e: ran_timing(e, Timing.TURN_END) or e.finished, limit=20_000)

    offers = [
        query
        for query in driver.queries
        if _Driver._kind(query) == "SKILL_ACTIVATION" and _Driver._skill(query) == MOSHI
    ]
    assert offers, "有记录 + 第一张可用 ⇒ 默识要问"
    events = [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "card_event"
        and getattr(record, "seat", None) == 0
    ]
    products = [event.product for event in events if event.mode == "USE"]
    assert [product.type for product in products] == ["slash", "peach"], (
        f"两次使用的产物 = 记录的第一 / 第二张；实得 {[p.type for p in products]}"
    )
    first_product, second_product = products
    source_dodge = engine.state.card(DODGE)
    source_peach = engine.state.card(PEACH)
    assert first_product.suit == source_dodge.suit, "Q5：花色随所用的那张手牌"
    assert second_product.suit == source_peach.suit
    assert engine.state.player(1).hp == 3, "第一张当【杀】打中座位 1"
    assert engine.state.player(0).hp == 3, "第二张当【桃】回复自己"


def test_moshi_product_keeps_the_recorded_attribute() -> None:
    hand = (DODGE,)
    engine, players, _driver, record = _moshi_engine(record=("fire_slash",), hand=hand)
    run_queries(engine, players, lambda e: ran_timing(e, Timing.PHASE_PLAY_END), limit=20_000)
    _write_record(engine, record)
    run_queries(engine, players, lambda e: ran_timing(e, Timing.TURN_END) or e.finished, limit=20_000)
    events = [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "card_event"
        and getattr(record, "seat", None) == 0
    ]
    assert [event.product.type for event in events if event.mode == "USE"] == ["fire_slash"]


def test_moshi_is_not_offered_when_the_first_recorded_card_is_unusable() -> None:
    engine, players, driver, record = _moshi_engine(record=("wine",), hand=(DODGE,))
    run_queries(engine, players, lambda e: ran_timing(e, Timing.PHASE_PLAY_END), limit=20_000)
    engine.state.player(0).card_use_counts["wine"] = 1  # 本回合已经喝过酒
    _write_record(engine, record)
    run_queries(engine, players, lambda e: ran_timing(e, Timing.TURN_END) or e.finished, limit=20_000)
    assert not [
        query
        for query in driver.queries
        if _Driver._kind(query) == "SKILL_ACTIVATION" and _Driver._skill(query) == MOSHI
    ], "Q4：第一张不可用 ⇒ 整条不能发动"


def test_moshi_first_segment_can_be_declined() -> None:
    engine, players, driver, record = _moshi_engine(record=("slash",), hand=(DODGE,))
    driver.first_pick = None
    run_queries(engine, players, lambda e: ran_timing(e, Timing.PHASE_PLAY_END), limit=20_000)
    _write_record(engine, record)
    run_queries(engine, players, lambda e: ran_timing(e, Timing.TURN_END) or e.finished, limit=20_000)
    events = [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "card_event"
        and getattr(record, "seat", None) == 0
    ]
    assert [event.product.type for event in events if event.mode == "USE"] == [], (
        "Q6：放弃第一段 ⇒ 没有任何使用"
    )


def test_moshi_does_not_fire_on_another_players_end_phase() -> None:
    state = _state(
        seats=[SeatSpec(hero=HERO, hand=(DODGE,), hp=2, hp_max=3), SeatSpec(hp=4)],
    )
    hero_sp3._write(
        state, 0, MOSHI, set_mask=hero_sp3._set_slot(0, 0, hero_sp3._MOSHI_TYPE_INDEX["slash"])
    )
    host = _Host(state)
    own = _frame(**{MATCH_OWNER_KEY: 0, "source": 0})
    other = _frame(**{MATCH_OWNER_KEY: 0, "source": 1})
    assert hero_sp3._moshi_condition(host, own) is True
    assert hero_sp3._moshi_condition(host, other) is False, "仅自己的结束阶段"


def test_moshi_requires_a_hand_card_for_the_first_segment() -> None:
    state = _state(seats=[SeatSpec(hero=HERO, hand=(), hp=2, hp_max=3), SeatSpec(hp=4)])
    hero_sp3._write(
        state, 0, MOSHI, set_mask=hero_sp3._set_slot(0, 0, hero_sp3._MOSHI_TYPE_INDEX["slash"])
    )
    host = _Host(state)
    frame = _frame(**{MATCH_OWNER_KEY: 0, "source": 0})
    assert hero_sp3._moshi_condition(host, frame) is False

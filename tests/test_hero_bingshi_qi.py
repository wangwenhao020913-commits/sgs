"""兵势篇-奇包·势邓艾：数据 / 描述 / 素材 / 三条技能（bingshi-qi-dengai 票 01）。

本文件钉三件事：

1. 数据 / 素材面：新包只追加在末位、武将行 / 技能类型 / 蓄力声明（0/0/1）/ 三条技能定义；
   ``descriptions.json`` 的三条描述；立绘与 7 条原皮语音（屯田 2 / 凿险 2 / 急袭 2 / 阵亡 1）。
2. 【屯田】① 失去非伤害类牌逐张 +1；② 手写 X（可超过存活角色数）+ 先付点（立刻触发
   【凿险】）→ 选 1..min(X, 存活数) 名 → 逐名「牌堆优先、弃牌堆补缺、仍无则弹提示」取红桃；
   ③ 0/0 也算满、任何角色的回合开始都触发、摸 1 再上限 +1。
3. 【凿险】3/5/7 三个门槛累计、只在弃牌堆取、拿到一张就让「获得牌后」先结算；【急袭】本回合
   目标记录（初始目标）+ 回合末触发 + 弃当前回合角色一张（不含判定区）+ 目标 = 记录 ∩ 存活 ∩
   顺手牵羊合法目标（距离豁免）+ 视为使用多目标【顺手牵羊】。
"""

from __future__ import annotations

import json
from pathlib import Path

from sgs.data import (
    HERO_SUPPLEMENT_PACK_IDS,
    Gender,
    Kingdom,
    RuleConfig,
    SkillType,
    load_content_pack,
    load_heroes,
)
from sgs.engine import Engine
from sgs.skills import CATALOG, CHARGE_SPENT_KEY, MATCH_OWNER_KEY, ChargeSpent
from sgs.skills.active import _tuntian_lost, _tuntian_lost_condition
from sgs.skills.hero_bingshi_qi import (
    JIXI,
    SHI_DENGAI,
    ZAOXIAN,
    _jixi_note_use,
    _zaoxian_condition,
    _zaoxian_spend,
    is_damage_card,
    is_non_damage_card,
)
from sgs.skills.move_after import MOVE_EVENT_KEY, MoveEvent, MoveOperation, MoveStep
from sgs.state import (
    ActivateSkill,
    EndPhase,
    MoveReason,
    Pass,
    Phase,
    QueryKind,
    SelectCards,
    SelectOption,
    SelectOptions,
    UseCard,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from support import SeatSpec, build_state, cards_of_type, deck_excluding
from support.scripts import PassPlayer

REPO_ROOT = Path(__file__).resolve().parent.parent
PORTRAIT_DIR = REPO_ROOT / "pic" / "portraits" / "邓艾" / "势邓艾"
DESCRIPTIONS_PATH = REPO_ROOT / "tools" / "sgs_web" / "descriptions.json"

PACK = "bingshi_qi"
HERO = SHI_DENGAI
TUNTIAN = f"hero.{HERO}.tuntian"

CONTENT_PACK = load_content_pack(deck_profile="standard_108")
VOICE_COUNTS = {"屯田": 2, "凿险": 2, "急袭": 2, "阵亡": 1}
"""原皮语音条数（用户素材盘 `台词/`；无胜利语音）。"""


# ---------------------------------------------------------------------------
# 1. 数据 / 描述 / 素材
# ---------------------------------------------------------------------------


def _hero():
    table = load_heroes(PACK)
    hero = table.by_id(HERO)
    assert hero is not None, f"{PACK} 表里应有 {HERO}"
    return hero


def test_the_bingshi_qi_pack_is_appended_at_the_end() -> None:
    """新包只追加在末位：既有包的并集位置不变 ⇒ 固定种子配将不动。"""
    assert HERO_SUPPLEMENT_PACK_IDS.count(PACK) == 1
    assert HERO_SUPPLEMENT_PACK_IDS[-1] == PACK, "新包必须追加在末位"

    table = load_heroes(PACK)
    assert table.pack_id == PACK
    assert table.schema_version == 1
    assert [hero.id for hero in table.heroes] == [HERO]


def test_the_hero_and_three_skills() -> None:
    hero = _hero()
    assert hero.enabled is True
    assert hero.name == "势邓艾"
    assert hero.true_name == "邓艾", "与标准 / 界邓艾同真名 ⇒ 一局只出一个"
    assert hero.kingdom is Kingdom.WEI
    assert hero.gender is Gender.MALE
    assert hero.hp_max == 4
    assert hero.version == "bingshi-qi"

    assert [(skill.id, skill.name) for skill in hero.skills] == [
        ("tuntian", "屯田"),
        ("zaoxian", "凿险"),
        ("jixi", "急袭"),
    ]
    assert [skill.skill_type for skill in hero.skills] == [
        SkillType.NORMAL,
        SkillType.NORMAL,
        SkillType.NORMAL,
    ]


def test_tuntian_declares_charge_0_0_cost_1() -> None:
    """屯田是蓄力技（0/0）：数据、`CATALOG` 与 A 族声明三者同值。"""
    tuntian = next(skill for skill in _hero().skills if skill.id == "tuntian")
    assert tuntian.charge is not None
    assert (tuntian.charge.x, tuntian.charge.y, tuntian.charge.cost) == (0, 0, 1)
    assert [skill.id for skill in _hero().skills if skill.charge is not None] == ["tuntian"]

    definition = CATALOG[TUNTIAN]
    assert definition.charge is not None
    assert (definition.charge.x, definition.charge.y, definition.charge.cost) == (0, 0, 1)


def test_zaoxian_is_a_locked_charge_spent_seam_skill() -> None:
    """凿险 = 锁定技 + 消耗蓄力点接缝（无钩子 / 无流水线 / 第一个 Seam.condition 消费者）。"""
    definition = CATALOG[ZAOXIAN]
    assert definition.locked is True
    assert definition.skill_type is SkillType.NORMAL, "锁定是正交位，不是 SkillType"
    assert definition.hooks == ()
    assert definition.seams, "凿险要靠消耗蓄力点接缝触发"
    assert len(definition.seams) == 1
    seam = definition.seams[0]
    assert seam.kind.value == "CHARGE_SPENT"
    assert seam.forced is True
    assert seam.condition is _zaoxian_condition


def test_jixi_hooks_the_use_bookkeeping_and_turn_end() -> None:
    """急袭 = USE_ON_USE 簿记（强制、静默）+ TURN_END 触发（零步流水线）。"""
    definition = CATALOG[JIXI]
    assert definition.locked is False
    assert [(hook.timing, hook.forced, hook.bookkeeping) for hook in definition.hooks] == [
        (Timing.USE_ON_USE, True, True),
        (Timing.TURN_END, False, False),
    ]
    assert definition.hooks[1].flow is not None
    assert definition.hooks[1].flow.name == "shi_dengai_jixi"


def test_descriptions_json_has_the_three_skills() -> None:
    descriptions = json.loads(DESCRIPTIONS_PATH.read_text(encoding="utf-8"))["skills"]
    for skill_id in (TUNTIAN, ZAOXIAN, JIXI):
        assert skill_id in descriptions, f"descriptions.json 缺 {skill_id}"
    assert descriptions[TUNTIAN].startswith("蓄力技，（0/0）")
    assert "无中生有" in descriptions[ZAOXIAN]
    assert "顺手牵羊" in descriptions[JIXI]


def test_the_portrait_and_the_seven_original_voice_lines_are_present() -> None:
    assert (PORTRAIT_DIR / "势邓艾.jpg").is_file(), "立绘：形象.jpg → 邓艾/势邓艾/势邓艾.jpg"
    for skill, count in VOICE_COUNTS.items():
        directory = PORTRAIT_DIR / "voice" / skill
        files = sorted(directory.glob("*.mp3"))
        assert len(files) == count, f"语音 {skill} 应有 {count} 条，实得 {len(files)}"
    assert not (PORTRAIT_DIR / "voice" / "胜利").exists(), "素材盘没有胜利语音"


def test_damage_card_classification() -> None:
    """伤害类 = 杀族 + 伤害类普通锦囊 + 闪电；其余一切非伤害。"""
    damage_types = {
        "slash": True,
        "duel": True,
        "fire_attack": True,
        "barbarian_invasion": True,
        "arrow_barrage": True,
        "lightning": True,
        "peach": False,
        "dodge": False,
        "nullify": False,
        "ex_nihilo": False,
        "dismantlement": False,
        "snatch": False,
        "qinggang_sword": False,
    }
    for type_id, expected in damage_types.items():
        ids = cards_of_type(CONTENT_PACK, type_id)
        if not ids:
            continue
        card = _probe_card(type_id)
        assert is_damage_card(card) is expected, f"{type_id} 的分类错"
        assert is_non_damage_card(card) is (not expected)


def _probe_card(type_id: str):
    card_id = cards_of_type(CONTENT_PACK, type_id)[0]
    state = build_state(
        pack=CONTENT_PACK,
        seats=[SeatSpec(hp=4), SeatSpec(hp=4)],
        turn_seat=0,
    )
    return state.card(card_id)


# ---------------------------------------------------------------------------
# 2. 驱动 / 脚本夹具
# ---------------------------------------------------------------------------


def _drive(engine: Engine, players: list, stop, *, limit: int = 4000) -> Engine:
    for _ in range(limit):
        if stop(engine) or engine.finished:
            return engine
        query = engine.pending
        if query is None:
            engine._step()
            continue
        engine.submit(players[query.actor].respond(query))
    raise AssertionError("推进上限内没有到达停止条件")


def _players(count: int) -> list:
    return [PassPlayer() for _ in range(count)]


def _end_phase(query):
    for action in query.legal_actions:
        if isinstance(action, EndPhase):
            return action
    return query.legal_actions[0]


def _pass(query):
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    return _end_phase(query)


def _board(
    *,
    hand0: tuple[int, ...] = (),
    hand1: tuple[int, ...] = (),
    hand2: tuple[int, ...] = (),
    discard: tuple[int, ...] = (),
    deck: tuple[int, ...] | None = None,
    phase: Phase = Phase.PLAY,
    turn_seat: int = 0,
    hp0: int = 4,
    seats: int = 2,
    judge0: tuple[int, ...] = (),
    rule_config: RuleConfig | None = None,
) -> object:
    specs = [
        SeatSpec(hero=HERO, hp=hp0, hp_max=4, hand=tuple(hand0), judge=tuple(judge0)),
        SeatSpec(hand=tuple(hand1)),
    ]
    if seats >= 3:
        specs.append(SeatSpec(hand=tuple(hand2)))
    state = build_state(
        pack=CONTENT_PACK,
        seats=specs,
        deck=(
            deck_excluding(CONTENT_PACK, *hand0, *hand1, *hand2, *discard, *judge0)
            if deck is None
            else deck
        ),
        discard=tuple(discard),
        turn_seat=turn_seat,
        phase=phase,
        rule_config=rule_config,
    )
    return state


def _prepare(
    state,
    *,
    points: int | None = None,
    cap_bonus: int | None = None,
    seed: int = 7,
    seat: int = 0,
) -> Engine:
    """从人为局面起跑到座位 ``seat`` 的出牌阶段；``points`` 在候选构造之前落池。"""
    engine = Engine.from_state(state, seed=seed)
    engine._step()  # GAME_START（蓄力点播种 0）
    if points is not None:
        state.player(0).charge_points = points
    if cap_bonus is not None:
        state.player(0).charge_cap_bonus = cap_bonus
    _drive(
        engine,
        _players(len(state.players)),
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and e.pending.actor == seat,
    )
    return engine


class _TuntianScript:
    """座位 0 的屯田脚本：点技能 → X（可选）→ 座位（可选）；也能只用一张牌（① 的测试）。"""

    def __init__(
        self,
        state,
        *,
        activate: bool = True,
        amount: str | None = "3 点",
        seats: tuple[str, ...] = ("seat:0",),
        play_type: str | None = None,
    ) -> None:
        self.state = state
        self.activate = activate
        self.amount = amount
        self.seats = tuple(seats)
        self.play_type = play_type
        self.activated = False
        self.answered = False
        self.seated = False
        self.used = False
        self.amount_options: tuple[str, ...] = ()
        self.seat_options: tuple[str, ...] = ()
        self.seat_limits: tuple[int, int] = (0, 0)
        self.ex_nihilo_at_seat: bool | None = None

    def respond(self, query):
        if query.kind == QueryKind.PLAY_PHASE:
            if self.activate and not self.activated:
                for action in query.legal_actions:
                    if isinstance(action, ActivateSkill) and action.skill_id == TUNTIAN:
                        self.activated = True
                        return action
            if self.play_type is not None:
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.type == self.play_type:
                        self.play_type = None
                        self.used = True
                        return action
            return _end_phase(query)
        if (
            query.kind == QueryKind.SELECT_OPTION
            and getattr(query, "skill_id", "") == f"{TUNTIAN}:amount"
        ):
            self.amount_options = tuple(query.options)
            self.answered = True
            if self.amount is None:
                return _pass(query)
            return SelectOption(choice=self.amount, answers_seq=query.seq)
        if (
            query.kind == QueryKind.SELECT_OPTIONS
            and getattr(query, "skill_id", "") == f"{TUNTIAN}:seat"
        ):
            self.seat_options = tuple(query.options)
            self.seat_limits = (
                query.min_selected,
                query.max_selected or len(query.options),
            )
            self.seated = True
            self.ex_nihilo_at_seat = any(
                self.state.card(card_id).name == "无中生有"
                for card_id in self.state.player(0).hand
            )
            return SelectOptions(choices=self.seats, answers_seq=query.seq)
        return _pass(query)


class _JixiScript:
    """座位 0 的急袭脚本：先用一张牌 → 回合末发动 → 弃牌 → 选目标；也能只出牌。"""

    def __init__(
        self,
        state,
        *,
        activate: bool = True,
        targets: tuple[str, ...] = ("seat:1",),
        play_type: str | None = "slash",
        target_seat: int = 1,
    ) -> None:
        self.state = state
        self.activate = activate
        self.targets = tuple(targets)
        self.play_type = play_type
        self.target_seat = target_seat
        self.used = False
        self.activated = False
        self.targets_chosen = False
        self.target_options: tuple[str, ...] = ()
        self.target_limits: tuple[int, int] = (0, 0)
        self.discard_specs: list = []
        self.choices = 0

    def respond(self, query):
        if query.kind == QueryKind.PLAY_PHASE:
            if self.play_type is not None:
                for action in query.legal_actions:
                    if (
                        isinstance(action, UseCard)
                        and action.card.type == self.play_type
                        and self.target_seat in action.targets
                    ):
                        self.play_type = None
                        self.used = True
                        return action
            return _end_phase(query)
        if (
            query.kind == QueryKind.SKILL_ACTIVATION
            and getattr(query, "skill_id", "") == JIXI
        ):
            if self.activate:
                self.activated = True
                for action in query.legal_actions:
                    if isinstance(action, ActivateSkill) and action.skill_id == JIXI:
                        return action
            return _pass(query)
        if query.kind == QueryKind.SELECT_CARDS:
            self.choices += 1
            spec = getattr(query, "spec", None)
            if spec is not None:
                self.discard_specs.append(spec)
            return SelectCards(picks=(0,), answers_seq=query.seq)
        if (
            query.kind == QueryKind.SELECT_OPTIONS
            and getattr(query, "skill_id", "") == f"{JIXI}:target"
        ):
            self.targets_chosen = True
            self.target_options = tuple(query.options)
            self.target_limits = (
                query.min_selected,
                query.max_selected or len(query.options),
            )
            return SelectOptions(choices=self.targets, answers_seq=query.seq)
        return _pass(query)


# ---------------------------------------------------------------------------
# 3. 【屯田】①：失去非伤害类牌
# ---------------------------------------------------------------------------


def _move_event(state, *card_ids: int, owner: int = 0) -> MoveEvent:
    cards = tuple(state.card(card_id) for card_id in card_ids)
    from_zone = ZoneRef(Zone.HAND, owner)
    to_zone = ZoneRef(Zone.DISCARD)
    step = MoveStep(
        cards=cards,
        from_zone=from_zone,
        to_zone=to_zone,
        reason=MoveReason.DISCARD,
        owner=owner,
        actor=owner,
    )
    operation = MoveOperation(cause=None, actor=owner, moves=(step,))
    return MoveEvent(
        cards=cards,
        from_zone=from_zone,
        to_zone=to_zone,
        reason=MoveReason.DISCARD,
        owner=owner,
        after_holder=None,
        actor=owner,
        operation=operation,
    )


class _Frame:
    def __init__(self, **data) -> None:
        self.data = dict(data)


class _TuntianGainHost:
    def __init__(self, state) -> None:
        self.state = state
        self.gains: list[tuple[int, int]] = []
        self.announced: list[tuple[int, str]] = []

    def gain_charge(self, frame, seat: int, amount: int):
        del frame
        self.gains.append((int(seat), int(amount)))
        return True

    def announce_skill(self, seat: int, skill_id: str, targets=(), *, variant=None):
        del targets, variant
        self.announced.append((int(seat), skill_id))


def test_tuntian_lost_gains_one_per_non_damage_card_and_condition_is_owner_scoped() -> None:
    """一次操作失去桃 + 杀 ⇒ 只加 1 点；条件换成别人 ⇒ 假（逐张、非伤害类）。"""
    state = _board()
    peach = cards_of_type(CONTENT_PACK, "peach")[0]
    slash = cards_of_type(CONTENT_PACK, "slash")[0]
    event = _move_event(state, peach, slash, owner=0)
    frame = _Frame(**{MATCH_OWNER_KEY: 0, MOVE_EVENT_KEY: event})
    assert _tuntian_lost_condition(None, frame) is True

    frame.data[MATCH_OWNER_KEY] = 1
    assert _tuntian_lost_condition(None, frame) is False

    host = _TuntianGainHost(state)
    _tuntian_lost(host, _Frame(skill_owner=0, **{MOVE_EVENT_KEY: event}))
    assert host.gains == [(0, 1)], "桃 +1；杀（伤害类）不算"
    assert host.announced == [(0, TUNTIAN)]


def test_tuntian_lost_does_not_gain_for_a_damage_card() -> None:
    state = _board()
    slash = cards_of_type(CONTENT_PACK, "slash")[0]
    event = _move_event(state, slash, owner=0)
    frame = _Frame(**{MATCH_OWNER_KEY: 0, MOVE_EVENT_KEY: event})
    assert _tuntian_lost_condition(None, frame) is False
    host = _TuntianGainHost(state)
    _tuntian_lost(host, _Frame(skill_owner=0, **{MOVE_EVENT_KEY: event}))
    assert host.gains == []


def test_tuntian_lost_integration_with_a_peach_use() -> None:
    """用【桃】（非伤害类）⇒ ① 的钩子真的挂上，+1 点（受上限夹取）。"""
    peach = cards_of_type(CONTENT_PACK, "peach")[0]
    state = _board(hand0=(peach,), hp0=3)
    engine = _prepare(state, points=0, cap_bonus=2)
    script = _TuntianScript(state, activate=False, play_type="peach")
    _drive(
        engine,
        [script] + _players(1),
        lambda e: script.used
        and e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE,
    )
    assert state.player(0).charge_points == 1
    assert engine.finished is False


def test_tuntian_lost_integration_with_a_slash_use() -> None:
    """用【杀】（伤害类）⇒ ① 不触发。"""
    slash = cards_of_type(CONTENT_PACK, "slash")[0]
    dodge = cards_of_type(CONTENT_PACK, "dodge")[0]
    state = _board(hand0=(slash,), hand1=(dodge,))
    engine = _prepare(state, points=0, cap_bonus=2)
    script = _TuntianScript(state, activate=False, play_type="slash")
    _drive(
        engine,
        [script, PassPlayer()],
        lambda e: script.used
        and e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE,
    )
    assert state.player(0).charge_points == 0


# ---------------------------------------------------------------------------
# 4. 【屯田】② + 【凿险】
# ---------------------------------------------------------------------------


def _named_cards() -> tuple[int, int, int]:
    return (
        cards_of_type(CONTENT_PACK, "ex_nihilo")[0],
        cards_of_type(CONTENT_PACK, "nullify")[0],
        cards_of_type(CONTENT_PACK, "harvest")[0],
    )


def test_tuntian_x_options_seat_cap_and_spend() -> None:
    """X = 1..当前点数（可超过存活数）；付点后选 1..min(X, 存活数) 名。"""
    ex_nihilo, _nullify, _grace = _named_cards()
    state = _board(discard=(ex_nihilo,))
    engine = _prepare(state, points=3, cap_bonus=4)
    script = _TuntianScript(state, amount="3 点", seats=("seat:0",))
    _drive(
        engine,
        [script, PassPlayer()],
        lambda e: script.seated
        and e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and state.player(0).charge_points == 0,
    )
    assert script.amount_options == ("1 点", "2 点", "3 点")
    assert script.seat_options == ("seat:0", "seat:1")
    assert script.seat_limits == (1, 2), "X=3 > 存活数 2 ⇒ 选座上限被存活数夹住"
    assert state.player(0).charge_points == 0
    assert state.player(0).charge_cap_bonus == 4, "② 不改上限；③ 没满不触发"
    assert script.ex_nihilo_at_seat is True, "先付点 / 凿险拿牌 ⇒ 选座时无中已在手（顺序）"
    assert any(
        state.card(card_id).name == "无中生有" for card_id in state.player(0).hand
    )


def test_tuntian_x_pass_costs_nothing() -> None:
    """X 那一问 Pass ⇒ 不扣点（A 族发起位已落是另一回事）。"""
    state = _board()
    engine = _prepare(state, points=3, cap_bonus=4)
    script = _TuntianScript(state, amount=None)
    _drive(
        engine,
        [script, PassPlayer()],
        lambda e: script.answered
        and e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE,
    )
    assert script.seated is False
    assert state.player(0).charge_points == 3


def test_tuntian_heart_takes_the_deck_first() -> None:
    """同一次「获得红桃牌」：牌堆里有机会先拿牌堆的；弃牌堆的留着。"""
    hearts = [
        card_id
        for card_id, card in enumerate(CONTENT_PACK.deck.cards)
        if card.suit == "heart"
    ]
    known, other = hearts[0], hearts[1]
    non_hearts = [
        card_id for card_id, card in enumerate(CONTENT_PACK.deck.cards) if card.suit != "heart"
    ]
    deck = tuple((non_hearts[0], non_hearts[1], known) + tuple(non_hearts[2:]))
    state = _board(hand0=(), discard=(other,), deck=deck)
    engine = _prepare(state, points=1, cap_bonus=2)
    script = _TuntianScript(state, amount="1 点", seats=("seat:0",))
    _drive(
        engine,
        [script, PassPlayer()],
        lambda e: script.seated
        and e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and state.player(0).charge_points == 0,
    )
    assert known in state.player(0).hand, "牌堆里那张红桃被拿走"
    assert other in state.discard, "弃牌堆里那张红桃没被碰"


def test_tuntian_heart_falls_back_to_the_discard_pile() -> None:
    """牌堆没有红桃 ⇒ 从弃牌堆补；牌堆优先的次序不变。"""
    hearts = [
        card_id
        for card_id, card in enumerate(CONTENT_PACK.deck.cards)
        if card.suit == "heart"
    ]
    other = hearts[0]
    non_hearts = [
        card_id for card_id, card in enumerate(CONTENT_PACK.deck.cards) if card.suit != "heart"
    ]
    state = _board(hand0=(), discard=(other,), deck=tuple(non_hearts))
    engine = _prepare(state, points=1, cap_bonus=2)
    script = _TuntianScript(state, amount="1 点", seats=("seat:0",))
    _drive(
        engine,
        [script, PassPlayer()],
        lambda e: script.seated
        and e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and state.player(0).charge_points == 0,
    )
    assert other in state.player(0).hand, "弃牌堆里那张红桃补上了"
    assert other not in state.discard


def test_tuntian_heart_shortfall_shows_a_private_notice() -> None:
    """牌堆 / 弃牌堆都没有红桃 ⇒ 发私有「不足」提示（不静默跳过、不退点）。"""
    non_hearts = [
        card_id for card_id, card in enumerate(CONTENT_PACK.deck.cards) if card.suit != "heart"
    ]
    state = _board(hand0=(), discard=(), deck=tuple(non_hearts))
    engine = _prepare(state, points=1, cap_bonus=2)
    script = _TuntianScript(state, amount="1 点", seats=("seat:0",))
    _drive(
        engine,
        [script, PassPlayer()],
        lambda e: script.seated
        and e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and state.player(0).charge_points == 0,
    )
    notices = engine.card_notices
    assert notices, "取不到红桃必须落一条私有提示"
    assert notices[-1].seat == 0 and notices[-1].wanted == 1 and notices[-1].taken == 0


def _tuntian_threshold(amount: int) -> tuple[str, ...]:
    ex_nihilo, nullify, grace = _named_cards()
    expected: list[str] = []
    if amount >= 3:
        expected.append("无中生有")
    if amount >= 5:
        expected.append("无懈可击")
    if amount >= 7:
        expected.append("五谷丰登")
    return tuple(expected)


def test_tuntian_zaoxian_thresholds_are_cumulative_and_discard_only() -> None:
    """凿险的门槛累计：3 → 无中，5 → 无中 + 无懈，7 → 三张；都只从弃牌堆拿。"""
    ex_nihilo, nullify, grace = _named_cards()
    for amount in (3, 4, 5, 7):
        state = _board(discard=(ex_nihilo, nullify, grace))
        engine = _prepare(state, points=7, cap_bonus=8)
        script = _TuntianScript(
            state, amount=f"{amount} 点", seats=("seat:0",)
        )
        _drive(
            engine,
            [script, PassPlayer()],
            lambda e: script.seated
            and e.pending is not None
            and e.pending.kind == QueryKind.PLAY_PHASE
            and state.player(0).charge_points == 7 - amount,
        )
        names = [state.card(card_id).name for card_id in state.player(0).hand]
        for wanted in _tuntian_threshold(amount):
            assert wanted in names, f"X={amount} 应拿到 {wanted}，实得 {names}"
        assert state.player(0).charge_cap_bonus == 8
        if amount >= 3:
            assert script.ex_nihilo_at_seat is True


def test_tuntian_spending_two_does_not_trigger_zaoxian() -> None:
    """X=2 < 3 ⇒ 凿险不出现；无中仍在弃牌堆。"""
    ex_nihilo, _nullify, _grace = _named_cards()
    state = _board(discard=(ex_nihilo,))
    engine = _prepare(state, points=7, cap_bonus=8)
    script = _TuntianScript(state, amount="2 点", seats=("seat:0",))
    _drive(
        engine,
        [script, PassPlayer()],
        lambda e: script.seated
        and e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and state.player(0).charge_points == 5,
    )
    assert all(
        state.card(card_id).name != "无中生有" for card_id in state.player(0).hand
    )
    assert ex_nihilo in state.discard


def test_zaoxian_condition_owner_and_amount() -> None:
    frame = _Frame(
        **{
            MATCH_OWNER_KEY: 0,
            CHARGE_SPENT_KEY: ChargeSpent(seat=0, amount=3, before=3, after=0),
        }
    )
    assert _zaoxian_condition(None, frame) is True

    frame.data[MATCH_OWNER_KEY] = 1
    assert _zaoxian_condition(None, frame) is False

    frame.data[MATCH_OWNER_KEY] = 0
    frame.data[CHARGE_SPENT_KEY] = ChargeSpent(seat=0, amount=2, before=2, after=0)
    assert _zaoxian_condition(None, frame) is False


class _ZaoxianHost:
    def __init__(self, state) -> None:
        self.state = state
        self.requests: list = []
        self.announced: list[tuple[int, str]] = []

    def request_named_cards(self, frame, request):
        self.requests.append(request)
        return (self.state.card(0),)

    def announce_skill(self, seat: int, skill_id: str, targets=(), *, variant=None):
        del targets, variant
        self.announced.append((int(seat), skill_id))


def test_zaoxian_handler_takes_each_threshold_in_order_from_discard_only() -> None:
    """7 点 ⇒ 无中 → 无懈 → 五谷；每次取到一张就 ``"stay"`` 让获得牌钩子先跑完。"""
    state = _board()
    host = _ZaoxianHost(state)
    frame = _Frame(
        **{
            MATCH_OWNER_KEY: 0,
            CHARGE_SPENT_KEY: ChargeSpent(seat=0, amount=7, before=7, after=0),
        }
    )
    results = []
    for _ in range(5):
        result = _zaoxian_spend(host, frame)
        results.append(result)
        if result is None:
            break
    assert results == ["stay", "stay", "stay", None]
    assert [request.names for request in host.requests] == [
        ("无中生有",),
        ("无懈可击",),
        ("五谷丰登",),
    ]
    assert all(request.zones == (Zone.DISCARD,) for request in host.requests)
    assert all(request.to_seat == 0 for request in host.requests)
    assert host.announced == [(0, ZAOXIAN)] * 3


# ---------------------------------------------------------------------------
# 5. 【屯田】③：回合开始、满则摸 1 且上限 +1（0/0 也算满）
# ---------------------------------------------------------------------------


def test_tuntian_turn_start_at_zero_zero_draws_and_raises_the_cap() -> None:
    state = _board()
    engine = _prepare(state, points=0, cap_bonus=0)
    assert state.player(0).charge_points == 0
    assert state.player(0).charge_cap_bonus == 1, "0/0 已满 ⇒ 上限 +1"
    assert len(state.player(0).hand) == 3, "摸牌阶段 2 + ③ 的 1"


def test_tuntian_turn_start_triggers_at_another_characters_turn_start() -> None:
    state = _board(
        turn_seat=1,
        rule_config=RuleConfig(player_count=2, first_seat=1),
    )
    engine = _prepare(state, points=0, cap_bonus=0, seat=1)
    assert state.player(0).charge_cap_bonus == 1, "别人回合开始也触发"
    assert len(state.player(0).hand) == 1, "③ 摸的那一张（不是座位 1 的摸牌）"
    assert engine.finished is False


def test_tuntian_turn_start_does_not_trigger_when_not_full() -> None:
    state = _board()
    engine = _prepare(state, points=0, cap_bonus=2)
    assert state.player(0).charge_cap_bonus == 2
    assert len(state.player(0).hand) == 2, "只有摸牌阶段的 2 张"


# ---------------------------------------------------------------------------
# 6. 【急袭】
# ---------------------------------------------------------------------------


def _jixi_discard_query_spec(script: _JixiScript):
    assert script.discard_specs, "急袭应当问一次弃牌"
    return script.discard_specs[0]


def test_jixi_own_turn_end_discards_and_steals_with_a_virtual_snatch() -> None:
    """自己的回合末也发动（Q8）：弃当前回合角色一张（手牌 + 装备，不含判定），
    然后对记录里的合法目标用多目标无距离【顺手牵羊】。"""
    slash = cards_of_type(CONTENT_PACK, "slash")[0]
    peach = cards_of_type(CONTENT_PACK, "peach")[0]
    dodge = cards_of_type(CONTENT_PACK, "dodge")[0]
    indulgence = cards_of_type(CONTENT_PACK, "indulgence")[0]
    state = _board(
        hand0=(slash, peach),
        hand1=(dodge,),
        seats=2,
        judge0=(indulgence,),
    )
    engine = _prepare(state, points=0, cap_bonus=0)
    script = _JixiScript(state)
    _drive(
        engine,
        [script, PassPlayer()],
        lambda e: script.choices >= 2
        and any(
            state.card(card_id).type == "dodge"
            for card_id in state.player(0).hand
        ),
    )
    assert script.activated is True, "自己的回合末也有候选"
    assert script.targets_chosen is True
    spec = _jixi_discard_query_spec(script)
    assert spec.zones == (Zone.HAND, Zone.EQUIP), "不含判定区"
    assert spec.seats is None, "自己的手牌 = 牌面直选（不是位置窗口）"
    assert "dodge" in [state.card(card_id).type for card_id in state.player(0).hand]


def test_jixi_does_not_offer_when_the_recorded_target_has_no_cards() -> None:
    """目标池还要过顺手牵羊的合法目标：记录里的目标空手空装 ⇒ 不产生候选。"""
    slash = cards_of_type(CONTENT_PACK, "slash")[0]
    state = _board(hand0=(slash,), hand1=(), seats=2)
    engine = _prepare(state, points=0, cap_bonus=0)
    script = _JixiScript(state)
    _drive(
        engine,
        [script, PassPlayer()],
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.TURN_END
            for record in engine.records
        ),
    )
    assert script.used is True
    assert script.activated is False, "没有合法目标 ⇒ 连是否发动都不问"


def test_jixi_can_take_multiple_recorded_targets() -> None:
    """南蛮指定两个其他角色 ⇒ 选择面 1..2 名；两个目标各被顺手牵羊一次。"""
    barbarian = cards_of_type(CONTENT_PACK, "barbarian_invasion")[0]
    peach = cards_of_type(CONTENT_PACK, "peach")[0]
    dodge1 = cards_of_type(CONTENT_PACK, "dodge")[0]
    dodge2 = cards_of_type(CONTENT_PACK, "dodge")[1]
    state = _board(
        hand0=(barbarian, peach), hand1=(dodge1,), hand2=(dodge2,), seats=3
    )
    engine = _prepare(state, points=0, cap_bonus=0)
    script = _JixiScript(
        state,
        targets=("seat:1", "seat:2"),
        play_type="barbarian_invasion",
        target_seat=1,
    )
    _drive(
        engine,
        [script, PassPlayer(), PassPlayer()],
        lambda e: script.choices >= 3
        and sum(
            1
            for card_id in state.player(0).hand
            if state.card(card_id).type == "dodge"
        )
        >= 2,
    )
    assert script.target_options == ("seat:1", "seat:2")
    assert script.target_limits == (1, 2), "「任意名」= 1..合法目标数"
    assert state.player(0).hand and all(
        card_id in state.player(0).hand for card_id in (dodge1, dodge2)
    ), "两个目标各失一张"


class _JixiStubHost:
    """急袭 effect 的垫片宿主：钉「别人回合末」时弃牌面是跨座位、隐藏手牌。"""

    def __init__(self, state) -> None:
        self.state = state
        self.selection_specs: list = []
        self.face_calls: list = []
        self.moves: list = []
        self.seat_asks: list = []
        self.start: tuple | None = None

    def ask_selection(self, frame, *, owner, key, actor, timing, spec, build_face=None, **kw):
        del frame, owner, key, timing, kw
        self.selection_specs.append((spec, actor))
        if build_face is not None:
            build_face()
        face_seat = self.face_calls[-1][0] if self.face_calls else actor
        card_id = self.state.player(face_seat).hand[0]
        return (card_id,)

    def selection_face(self, seat, zones, *, reveal_hand=False, seats=None):
        self.face_calls.append((int(seat), tuple(zones), bool(reveal_hand), seats))
        return ((), ())

    def suspended(self, answer):
        del answer
        return False

    def cancelled(self, answer):
        del answer
        return False

    def move_in_frame(self, frame, cards, *, to_zone, reason, owner, actor):
        del frame
        self.moves.append((tuple(cards), to_zone, reason, owner, actor))
        return None

    def ask_seats(self, frame, actor, timing, *, skill_id, pool, lo, hi, optional):
        del frame, actor, timing, optional
        self.seat_asks.append((skill_id, tuple(pool), lo, hi))
        return (1,)

    def start_use(self, card, *, source, targets, use_timing):
        self.start = (card, source, tuple(targets), use_timing)


def test_jixi_other_turn_discard_uses_a_hidden_position_window() -> None:
    """当前回合角色是别人 ⇒ 弃置面 = 位置窗口（``seats=(turn,)``、``reveal_hand=False``）。"""
    hand0 = (cards_of_type(CONTENT_PACK, "peach")[0],)
    hand1 = (cards_of_type(CONTENT_PACK, "dodge")[0],)
    state = _board(hand0=hand0, hand1=hand1, turn_seat=1)
    state.player(0).charge_points = 0
    state.player(0).charge_cap_bonus = 0
    # 本回合（当前回合 = 座位 1）邓艾用牌指定过座位 1。
    _jixi_note_use(
        type("H", (), {"state": state})(),
        _Frame(skill_owner=0, targets=(1,)),
    )
    host = _JixiStubHost(state)
    result = _JixiEffectRunner.run(host, _Frame(skill_owner=0, source=1))
    assert result == "stay", "start_use 之后让出，等虚拟【顺手牵羊】结算"
    spec, actor = host.selection_specs[0]
    assert spec.zones == (Zone.HAND, Zone.EQUIP), "急袭弃牌只看手牌 + 装备"
    assert spec.seats == (1,), "跨座位 ⇒ 位置窗口"
    assert actor == 0, "问的是邓艾（发动者）"
    assert host.face_calls[0][0] == 1
    assert host.face_calls[0][2] is False, "别人的手牌是隐藏槽"
    assert host.seat_asks and host.seat_asks[0][1] == (1,)
    assert host.start is not None and host.start[2] == (1,)


class _JixiEffectRunner:
    """只调用急袭 effect 的 hand-written 回调（不跑引擎）。"""

    @staticmethod
    def run(host, frame):
        from sgs.skills.hero_bingshi_qi import _jixi_effect

        return _jixi_effect(host, frame, None)

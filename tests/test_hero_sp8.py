"""SP武将组8：刘焉【图射】/【立牧】（sp8-liuyan 票 01；用户 2026-11-17 签口径）。

**【图射】一组**（零步流水线：``USE_AFTER_DESIGNATE_TARGET`` 钩子 + 摸 X 张）：

- 闸门是**产物大类不是装备牌**，不是"有没有目标"——用户逐字口径：「装备牌也是指定目标的，
  但是该技能限制了『非装备牌』」⇒ 装备牌照样把自己指定为目标、仍**不触发**；反过来
  自用的非装备牌（桃 / 无中生有 / 酒 / 闪电 / 转化【乐不思蜀】）照样触发、X = 1；
- X = 本次使用的**座位目标数**（含自己），一次使用只问一次；
- 「若你没有基本牌」读**触发时**的手牌（此时这张牌已进处理区）；
- Q-A：0 个座位目标的使用（无懈可击）**不发询问**。

**【立牧】一组**（A 族 + 零步流水线：① 的选牌 / 使用手写在提交点；② 是两条常驻修饰器）：

- ① 方片牌可来自**手牌或装备区**，转化【乐不思蜀】落**自己**的判定区，**然后**回复 1 点
  （回复严格排在使用结算完之后 —— 次序断言 `card_move → hp_change`）；
- ① 的两个闸门（用户逐字）：**自身判定区已有【乐不思蜀】** / **判定区被废除** ⇒ 不能发动
  （落在**候选阶段**，不是发动后取消）；同一阶段可再发动（牌面无"限一次"），真正挡住第二次
  的是判定区同名；
- ② 读法 **R1**（用户 2026-11-17 签）：「没有距离限制」只豁免**牌自身的额定距离**，
  【杀】的攻击范围照旧；超出攻击范围的目标（杀 / 顺）一律不可选。

驱动纪律：脚本玩家只应答**被测那一步**，其余走最小合法应答（放弃 / 结束出牌阶段）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import (
    Category,
    Identity,
    RuleConfig,
    Suit,
    card_category,
    hero_skill_id,
    load_content_pack,
)
from sgs.effects import (
    ModifierPoint,
    attack_range,
    check_count,
    check_targets,
    distance,
    legal_actions_for,
)
from sgs.engine import Engine
from sgs.skills import CATALOG
from sgs.skills.catalog import MATCH_OWNER_KEY
from sgs.skills.hero_sp8 import _tushe_condition
from sgs.skills.virtual import pure_virtual_card
from sgs.state import (
    SEALED_SLOT_IDS,
    ActivateSkill,
    EndPhase,
    GameState,
    Pass,
    Phase,
    QueryKind,
    SelectCards,
    SelectOption,
    UseCard,
    Zone,
)
from sgs.timing import Timing
from support import (
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    ran_timing,
    run_queries,
)

PACK = load_content_pack(deck_profile="standard_108")

LIUYAN = "liuyan"
TUSHE = hero_skill_id("liuyan", "tushe")
LIMU = hero_skill_id("liuyan", "limu")

LUZHI = "lu_zhi"
QINGZHONG = hero_skill_id("lu_zhi", "qingzhong")
WEIJING = hero_skill_id("lu_zhi", "weijing")


# ---------------------------------------------------------------------------
# 构造与驱动助手
# ---------------------------------------------------------------------------


def _is_basic(card_id: int) -> bool:
    return card_category(PACK.pack_id, PACK.deck.cards[card_id].type) is Category.BASIC


def _diamond(*, basic: bool) -> int:
    """一张方片牌（``basic`` 选基本牌 / 非基本牌）。"""
    for card_id, card in enumerate(PACK.deck.cards):
        if card.suit is Suit.DIAMOND and _is_basic(card_id) is basic:
            return card_id
    raise AssertionError("标准 108 里找不到对应方片牌")


def _non_basic(*, exclude: tuple[int, ...] = ()) -> int:
    """一张非基本牌（当填充牌 / 上手牌用）。"""
    for card_id, card in enumerate(PACK.deck.cards):
        if card_id not in exclude and not _is_basic(card_id):
            return card_id
    raise AssertionError("标准 108 里找不到非基本牌")


def _non_basics(n: int) -> tuple[int, ...]:
    """``n`` 张互不相同的非基本牌（填充手牌用；牌 id 不能重复）。"""
    picked: list[int] = []
    for card_id in range(len(PACK.deck.cards)):
        if _is_basic(card_id):
            continue
        picked.append(card_id)
        if len(picked) == n:
            return tuple(picked)
    raise AssertionError(f"标准 108 里找不到 {n} 张非基本牌")


def _event_id(card_type: str) -> int:
    return cards_of_type(PACK, card_type)[0]


class Script:
    """座位 0 的脚本：可指定"打哪张牌 / 发动哪条技能 / 选哪张牌"，其余最小合法应答。"""

    def __init__(
        self,
        state: GameState,
        *,
        use_card: int | None = None,
        targets: tuple[int, ...] = (),
        activate: tuple[str, ...] = (),
        picks: tuple[int, ...] = (),
        choices: tuple[str, ...] = (),
        answer: tuple[str, ...] = ("tushe",),
        pick_card: int | None = None,
        pick_diamond: bool = False,
    ) -> None:
        self._state = state
        self.use_card = use_card
        self.targets = targets
        self.activate = list(activate)
        self.picks = picks
        self.choices = choices
        self.answer = answer
        self.pick_card = pick_card
        self.pick_diamond = pick_diamond
        self.used = False
        self.activation_queries = 0
        self.select_queries = 0

    def respond(self, query):
        if query.kind == "PLAY_PHASE":
            if self.use_card is not None and not self.used:
                self.used = True
                return UseCard(
                    card=self._state.card(self.use_card),
                    targets=self.targets,
                    answers_seq=query.seq,
                )
            for skill_id in self.activate:
                manifests = dict(getattr(query, "preactivations", None) or ())
                if manifests.get(skill_id):
                    # 已翻预发动：技能骨架不在 ``legal_actions`` 里，提交的是**复合动作**
                    # （与界面"点技能 → 选源牌 → 确认"同一条校验器）。
                    self.activate.remove(skill_id)
                    return ActivateSkill(
                        skill_id=skill_id,
                        picks=self.picks,
                        choices=self.choices,
                        answers_seq=query.seq,
                    )
                action = find_action(
                    query,
                    lambda a: isinstance(a, ActivateSkill) and a.skill_id == skill_id,
                )
                if action is not None:
                    self.activate.remove(skill_id)
                    return action
            return _end_phase(query)
        if query.kind == "SKILL_ACTIVATION":
            for skill_id in self.answer:
                action = find_action(
                    query,
                    lambda a: isinstance(a, ActivateSkill)
                    and a.skill_id == hero_skill_id(LIUYAN, skill_id),
                )
                if action is not None:
                    self.activation_queries += 1
                    return action
            return _pass(query)
        if query.kind == "SELECT_CARDS":
            self.select_queries += 1
            index = self._pick_index(query)
            return SelectCards(picks=(index,), answers_seq=query.seq)
        return _pass(query)

    def _pick_index(self, query) -> int:
        for index, slot in enumerate(query.slots):
            card = getattr(slot, "card", None)
            if card is None:
                continue
            if self.pick_diamond and card.suit == Suit.DIAMOND.value:
                return index
            if self.pick_card is not None and card.card_id == self.pick_card:
                return index
        raise AssertionError("选择面里没有要找的那张牌（局面构造坏了）")


def _end_phase(query):
    return next(a for a in query.legal_actions if isinstance(a, EndPhase))


def _pass(query):
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    return query.legal_actions[0]


def find_action(query, predicate):
    for action in query.legal_actions:
        if predicate(action):
            return action
    return None


def _seats(
    *,
    hand: tuple[int, ...] = (),
    equip: tuple[int, ...] = (),
    judge: tuple[int, ...] = (),
    hp: int = 3,
    hp_max: int = 3,
    others: int = 1,
) -> list[SeatSpec]:
    identity = Identity.LORD if others > 1 else None
    seats = [
        SeatSpec(
            hero=LIUYAN,
            hand=hand,
            equip=equip,
            judge=judge,
            hp=hp,
            hp_max=hp_max,
            identity=identity,
        )
    ]
    seats.extend(SeatSpec() for _ in range(others))
    if others > 1:
        # 身份局必须先发出一个主公座位（票 13 §4）；其余座位给最小合法身份。
        seats[2] = SeatSpec(identity=Identity.REBEL)
        for index in range(3, len(seats)):
            seats[index] = SeatSpec(identity=Identity.RENEGADE)
    return seats


def _state(
    seats: list[SeatSpec],
    *,
    deck: tuple[int, ...],
    phase: Phase = Phase.PLAY,
    turn_seat: int = 0,
) -> GameState:
    return build_state(
        pack=PACK,
        seats=seats,
        deck=deck,
        turn_seat=turn_seat,
        phase=phase,
        rule_config=RuleConfig(player_count=len(seats), first_seat=turn_seat),
    )


def _stop_when(predicate):
    """停止判据工厂：引擎**空闲**（无待答询问、结算栈已空）且 ``predicate`` 成立。

    注意不能只写"栈空"——刚构造的引擎也是栈空 + 无询问，会立刻停（本票实测踩过）。
    """

    def stop(engine: Engine) -> bool:
        return (
            engine.pending is None
            and not engine.stack.frames
            and predicate(engine)
        )

    return stop


def _run(engine: Engine, players: list[Any], stop) -> Engine:
    """推进到 ``stop`` 成立（每位询问按脚本应答）。"""
    return run_queries(engine, players, stop)


def _hand(engine: Engine, seat: int = 0) -> tuple[int, ...]:
    return tuple(engine.state.player(seat).hand)


def _first_index(engine: Engine, predicate) -> int | None:
    for index, record in enumerate(engine.records):
        if predicate(record):
            return index
    return None


# ---------------------------------------------------------------------------
# 数据面
# ---------------------------------------------------------------------------


def test_liuyan_is_in_the_sp8_table_with_two_skills():
    """数据面：``sp8`` 表里一条刘焉（群 / 男 / 3 体力），技能恰两条且都在 CATALOG 里。"""
    from sgs.data import load_heroes

    table = load_heroes("sp8")
    heroes = [hero for hero in table.heroes if hero.id == LIUYAN]
    assert len(heroes) == 1
    hero = heroes[0]
    assert hero.true_name == "刘焉"
    assert hero.kingdom.value == "qun"
    assert hero.gender.value == "male"
    assert hero.hp_max == 3
    assert hero.version == "sp8"
    assert hero.enabled
    assert {skill.id for skill in hero.skills} == {"tushe", "limu"}
    assert TUSHE in CATALOG and LIMU in CATALOG


def test_tushe_declares_the_card_text_verbatim_and_never_preactivates():
    """【图射】牌面逐字（OL 现行）+ ``preactivated=False``（零步 ⇒ 清单渲不出，不能翻）。"""
    definition = CATALOG[TUSHE]
    assert definition.locked is False
    assert definition.preactivated is False
    assert definition.requirement == (
        "当你使用非装备牌指定目标后，若你没有基本牌，则你可以摸X张牌"
        "（X为此牌指定的目标数）。"
    )


def test_limu_declares_the_card_text_verbatim_and_has_both_limit_modifiers():
    """【立牧】牌面逐字 + ② 的两个修饰器（距离 / 次数）都挂在这条声明上。"""
    definition = CATALOG[LIMU]
    assert definition.locked is False
    assert definition.requirement.startswith("出牌阶段，你可以将一张方片牌当【乐不思蜀】")
    points = {modifier.point for modifier in definition.modifiers}
    assert ModifierPoint.TARGET_RANGE_EXEMPT in points
    assert ModifierPoint.COUNT_EXEMPT in points


# ---------------------------------------------------------------------------
# 图射：触发条件
# ---------------------------------------------------------------------------


class _Host:
    """只带 ``state`` 的最小宿主（条件只读这一面）。"""

    def __init__(self, state: GameState) -> None:
        self.state = state


class _Frame:
    def __init__(self, **data: Any) -> None:
        self.data = data


def test_tushe_is_not_offered_when_the_use_has_no_seat_targets():
    """Q-A（用户 2026-11-17 签）：0 个座位目标的使用（无懈可击）不触发。

    正面对照一起断：同一张牌面、把目标补成 1 个 ⇒ 条件成立（防"恒假的假绿"）。
    """
    trick = _event_id("dismantlement")
    state = _state(_seats(hand=()), deck=deck_excluding(PACK, trick))
    host = _Host(state)
    card = state.card(trick)
    assert (
        _tushe_condition(
            host,
            _Frame(**{MATCH_OWNER_KEY: 0, "source": 0, "targets": (), "card": card}),
        )
        is False
    ), "0 个座位目标 ⇒ 不触发（X = 0 不摸）"
    assert (
        _tushe_condition(
            host,
            _Frame(**{MATCH_OWNER_KEY: 0, "source": 0, "targets": (1,), "card": card}),
        )
        is True
    ), "同一张牌面、1 个目标 ⇒ 条件成立"


def test_tushe_draws_one_after_using_a_self_targeted_trick():
    """自用的非装备牌（【无中生有】目标是自己）照样触发，X = 1（含自己）。"""
    card = _event_id("ex_nihilo")
    state = _state(_seats(hand=(card,)), deck=deck_excluding(PACK, card))
    script = Script(state, use_card=card, targets=(0,), answer=("tushe",))
    expected = 1 + 2 - 1 + 2 + 1  # 起始 1 → 摸牌 +2 → 用掉 −1 → 它自己摸 2 → 图射摸 1
    engine = _run(
        Engine.from_state(state, seed=7),
        [script, Script(state)],
        _stop_when(lambda e: len(_hand(e)) == expected),
    )

    assert script.activation_queries == 1, "图射该问一次"
    assert len(_hand(engine)) == expected


def test_tushe_draws_one_per_target_and_asks_once_for_a_three_target_card():
    """三目标锦囊：【图射】只问**一次**、X = 3（不是逐目标触发）。"""
    card = _event_id("barbarian_invasion")
    state = _state(
        _seats(hand=(card,), others=3), deck=deck_excluding(PACK, card)
    )
    script = Script(state, use_card=card, targets=(1, 2, 3), answer=("tushe",))
    players = [script] + [Script(state) for _ in range(3)]
    expected = 1 + 2 - 1 + 3  # 起始 1 + 摸牌 2 − 用掉 1 + 图射 3（三个目标）
    engine = _run(
        Engine.from_state(state, seed=7),
        players,
        _stop_when(lambda e: len(_hand(e)) == expected),
    )

    assert script.activation_queries == 1, "一张多目标牌只问一次"
    assert len(_hand(engine)) == expected


def test_tushe_is_not_offered_on_an_equipment_card_even_though_it_targets_itself():
    """用户口径：装备牌**照样指定自己为目标**，挡它的是牌面的「非装备牌」。

    反例对照：换成一张非装备牌（同一次使用、同一个目标）⇒ 会问。
    """
    equip = _event_id("crossbow")
    state = _state(_seats(hand=(equip,)), deck=deck_excluding(PACK, equip))
    script = Script(state, use_card=equip, targets=(0,), answer=("tushe",))
    expected = 1 + 2 - 1  # 起始 1 + 摸牌 2 − 用掉 1（不摸）
    engine = _run(
        Engine.from_state(state, seed=7),
        [script, Script(state)],
        _stop_when(lambda e: equip in tuple(e.state.player(0).equip)),
    )

    assert script.activation_queries == 0, "装备牌不触发【图射】"
    assert list(engine.state.player(0).equip) == [equip], "先确认这张装备真的用出去了"
    assert len(_hand(engine)) == expected


def test_tushe_is_not_offered_while_a_basic_card_remains_in_hand():
    """「若你没有基本牌」：手里还留着基本牌 ⇒ 不触发、不摸。"""
    duel = _event_id("duel")
    slash = _event_id("slash")
    state = _state(
        _seats(hand=(duel, slash)), deck=deck_excluding(PACK, duel, slash)
    )
    script = Script(state, use_card=duel, targets=(1,), answer=("tushe",))
    engine = _run(
        Engine.from_state(state, seed=7),
        [script, Script(state)],
        _stop_when(lambda e: duel not in _hand(e)),
    )

    assert script.activation_queries == 0, "手里还有【杀】⇒ 条件假"
    assert slash in _hand(engine), "基本牌还在手里（只是不许发动）"


def test_tushe_reads_the_hand_after_the_used_card_left_it():
    """触发时那张牌**已经**离开手牌（进处理区）——它就是"最后一张基本牌"时条件成立。

    【无中生有】是锦囊，故这里用一张方片【闪】：用立牧把它当【乐不思蜀】用掉，手牌随即
    没有基本牌 ⇒ 图射触发（见立牧组的交互用例）；本用例先断"用它之后手牌无基本牌"这个事实。
    """
    dodge = None
    for card_id, card in enumerate(PACK.deck.cards):
        if card.type == "dodge":
            dodge = card_id
            break
    assert dodge is not None
    state = _state(_seats(hand=(dodge,)), deck=deck_excluding(PACK, dodge))
    # 直接构造"这张牌已离开手牌"的局面：把这张【闪】当作刚使用的牌，手牌里只剩一张锦囊。
    filler = _non_basic(exclude=(dodge,))
    state_with_filler = _state(
        _seats(hand=(filler,)), deck=deck_excluding(PACK, filler)
    )
    assert (
        _tushe_condition(
            _Host(state_with_filler),
            _Frame(
                **{
                    MATCH_OWNER_KEY: 0,
                    "source": 0,
                    "targets": (0,),
                    "card": state.card(dodge),
                }
            ),
        )
        is True
    )
    assert (
        _tushe_condition(
            _Host(state),
            _Frame(
                **{
                    MATCH_OWNER_KEY: 0,
                    "source": 0,
                    "targets": (0,),
                    "card": state.card(filler),
                }
            ),
        )
        is False
    ), "同一局面里手牌还有基本牌 ⇒ 假（条件读的是当时的手牌）"


# ---------------------------------------------------------------------------
# 立牧 ①：落判定区 + 回复
# ---------------------------------------------------------------------------


def test_limu_puts_the_converted_indulgence_into_own_judge_zone_then_recovers():
    """① 方片牌 → 转化【乐不思蜀】落**自己**的判定区，**然后**回复 1 点体力。"""
    diamond = _diamond(basic=False)
    filler = _non_basic(exclude=(diamond,))
    state = _state(
        _seats(hand=(diamond, filler), hp=2, hp_max=3),
        deck=deck_excluding(PACK, diamond, filler),
    )
    script = Script(state, activate=(LIMU,), picks=(diamond,), answer=())
    engine = _run(
        Engine.from_state(state, seed=7),
        [script, Script(state)],
        _stop_when(lambda e: bool(e.state.player(0).judge) and e.state.player(0).hp == 3),
    )

    player = engine.state.player(0)
    assert list(player.judge) == [diamond], "方片牌（实体来源牌）落在自己的判定区"
    assert engine.state.virtual_judge[diamond].type == "indulgence", "它在判定阶段按【乐不思蜀】结算"
    assert player.hp == 3, "然后回复 1 点体力"
    assert diamond not in player.hand
    # 「然后」的次序：先落判定区，后回复（两个 delta 的先后）
    judge_at = _first_index(
        engine, lambda record: record.kind == "delta"
        and record.delta_type == "card_move"
        and record.to_zone.zone is Zone.JUDGE
        and any(card.card_id == diamond for card in record.cards)
    )
    hp_at = _first_index(
        engine, lambda record: record.kind == "delta" and record.delta_type == "hp_change"
    )
    assert judge_at is not None and hp_at is not None
    assert judge_at < hp_at, "回复必须排在使用结算（判定区落位）之后"


def test_limu_may_take_the_diamond_card_from_the_equip_zone():
    """① 的区域默认：手牌 **或** 装备区的方片牌（官方攻略同口径）。"""
    weapon = _diamond_equipment()
    state = _state(
        _seats(equip=(weapon,), hp=3, hp_max=3),
        deck=deck_excluding(PACK, weapon),
    )
    script = Script(state, activate=(LIMU,), picks=(weapon,), answer=())
    engine = _run(
        Engine.from_state(state, seed=7),
        [script, Script(state)],
        _stop_when(lambda e: bool(e.state.player(0).judge)),
    )

    player = engine.state.player(0)
    assert weapon not in player.equip
    assert weapon in player.judge, "装备区的方片牌也能当【乐不思蜀】"
    assert engine.state.virtual_judge[weapon].type == "indulgence"


def _diamond_equipment() -> int:
    """一张方片**装备牌**（牌名大类读内容包，不抄牌名表）。"""
    for card_id, card in enumerate(PACK.deck.cards):
        if card.suit is not Suit.DIAMOND:
            continue
        if card_category(PACK.pack_id, card.type) is Category.EQUIPMENT:
            return card_id
    raise AssertionError("标准 108 里找不到方片装备牌")


def test_limu_is_not_offered_when_own_judge_zone_already_holds_an_indulgence():
    """用户口径：自身有【乐不思蜀】时不能发动（判定区不能放两张同名延时锦囊）。

    直测**候选面**：引擎起跑会先跑判定阶段、把判定区那张【乐不思蜀】判掉，故这里不经过
    整局驱动，直接调候选回调（``ctx`` 只给候选期那几格）。
    """
    from sgs.effects import CandidateScope, ModifierContext
    from sgs.skills.active import _limu_offers

    diamond = _diamond(basic=False)
    indulgence = _event_id("indulgence")
    state = _state(
        _seats(hand=(diamond,), judge=(indulgence,)),
        deck=deck_excluding(PACK, diamond, indulgence),
    )
    ctx = ModifierContext(
        subject=0, owner=0, skill_id=LIMU, scope=CandidateScope.PLAY
    )
    assert _limu_offers(state, ctx, ()) == (), "判定区已有【乐不思蜀】⇒ 不产出候选"
    state.player(0).judge = []
    assert _limu_offers(state, ctx, ()) != (), "判定区一空 ⇒ 候选回来（正面对照）"


def test_limu_is_not_offered_when_the_judge_zone_is_abolished():
    """用户口径：判定区被废除时不能发动（候选回调不产出 ⇒ 出牌阶段不列它的清单）。

    可用性住在**候选回调**（`_limu_offers`）：引擎只给"产出了骨架"的技能渲清单，故判据
    要经过出牌阶段询问看，不能直接调 `preactivation_for`（它只渲步骤、不判可用性）。
    """
    diamond = _diamond(basic=False)

    def offered(*, sealed: bool) -> bool:
        state = _state(_seats(hand=(diamond,)), deck=deck_excluding(PACK, diamond))
        if sealed:
            state.player(0).sealed_zones = tuple(SEALED_SLOT_IDS)
        players = [Script(state), Script(state)]
        query = _first_play_phase(Engine.from_state(state, seed=7), players)
        return LIMU in dict(getattr(query, "preactivations", None) or ())

    assert offered(sealed=False), "正面对照：判定区正常时立牧有清单（= 可用）"
    assert not offered(sealed=True), "判定区被废除 ⇒ 立牧不可用"


def test_limu_preactivation_manifest_lists_only_diamond_cards():
    """界面入口：立牧已翻预发动 ⇒ 列表恰一格「选一张方片牌」，候选**只有方片**。

    这就是"点技能按钮直接进预发动"那一侧的数据面（与【奇袭】共用的清单形状）：
    清单的候选、复合动作的校验器、执行器的选择面读**同一份** `PickCards.suits` 过滤。
    """
    from sgs.skills.preactivation import preactivation_for

    diamond = _diamond(basic=False)
    other = _non_basic(exclude=(diamond,))
    state = _state(
        _seats(hand=(diamond, other), hp=3, hp_max=3),
        deck=deck_excluding(PACK, diamond, other),
    )
    steps = preactivation_for(state, 0, LIMU)
    assert [step.name for step in steps] == ["card"], "立牧的清单只有一格选牌步"
    options = {option for row in steps[0].pool for option in row.options}
    assert options == {str(diamond)}, "只铺方片（另一张非方片不出现）"


def _first_play_phase(engine: Engine, players: list[Any]):
    """跑到第一个出牌阶段询问（不提交），返回那条询问。"""
    for _ in range(2_000):
        query = engine.pending
        if query is not None and query.kind == "PLAY_PHASE":
            return query
        if query is None:
            engine._step()
            continue
        engine.submit(players[query.actor].respond(query))
    raise AssertionError("没有走到出牌阶段询问")


def test_limu_second_use_is_not_offered_while_the_judge_zone_holds_one():
    """同一阶段可再发动（无「限一次」），但判定区同名把第二次挡在**候选阶段**。"""
    diamond = _diamond(basic=False)
    filler = _non_basic(exclude=(diamond,))
    state = _state(
        _seats(hand=(diamond, filler, filler), hp=3, hp_max=3),
        deck=deck_excluding(PACK, diamond, filler),
    )
    script = Script(state, activate=(LIMU,), picks=(diamond,), answer=())
    engine = Engine.from_state(state, seed=7)
    _run(engine, [script, Script(state)], lambda e: bool(e.state.player(0).judge))
    # 第一次发动收尾后仍在同一出牌阶段：候选里不该再有立牧。
    query = _first_play_phase(engine, [Script(state), Script(state)])
    assert not [
        action
        for action in query.legal_actions
        if isinstance(action, ActivateSkill) and action.skill_id == LIMU
    ]


def test_limu_converted_indulgence_triggers_tushe():
    """交互：立牧① 的转化【乐不思蜀】是"非装备牌 + 1 个目标（自己）" ⇒ 图射触发、摸 1 张。"""
    diamond = _diamond(basic=True)  # 方片【闪】/【杀】/【桃】：手里唯一的基本牌
    filler = _non_basic(exclude=(diamond,))
    top = (_non_basic(exclude=(diamond, filler)), _non_basic(exclude=(diamond, filler)))
    state = _state(
        _seats(hand=(diamond, filler), hp=3, hp_max=3),
        deck=(top[0], top[1], *deck_excluding(PACK, diamond, filler, *top)),
    )
    script = Script(
        state, activate=(LIMU,), picks=(diamond,), answer=("tushe",)
    )
    expected = 2 + 2 - 1 + 1  # 起始 2 + 摸牌 2（两张非基本）− 用掉 1 + 图射 1
    engine = _run(
        Engine.from_state(state, seed=7),
        [script, Script(state)],
        _stop_when(lambda e: len(_hand(e)) == expected and bool(e.state.player(0).judge)),
    )

    assert script.activation_queries == 1, "转化【乐不思蜀】指定自己为目标 ⇒ 图射问一次"
    player = engine.state.player(0)
    assert player.hp == 3
    assert diamond in player.judge
    # 起始 2 + 摸牌阶段 2（两张非基本）− 用掉 1 + 图射 1 = 4
    assert len(player.hand) == 2 + 2 - 1 + 1


# ---------------------------------------------------------------------------
# 立牧 ②：读法 R1（攻击范围内；只豁免牌自身的额定距离 + 次数）
# ---------------------------------------------------------------------------


def _four_seats(*, hand=(), equip=(), judge=(), hp=4, hp_max=4) -> GameState:
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero=LIUYAN,
                hand=hand,
                equip=equip,
                judge=judge,
                hp=hp,
                hp_max=hp_max,
                identity=Identity.LORD,
            ),
            SeatSpec(identity=Identity.LOYALIST),
            SeatSpec(identity=Identity.REBEL, hand=(_non_basic(),)),
            SeatSpec(identity=Identity.RENEGADE),
        ],
        deck=deck_excluding(PACK, *hand, *equip, *judge),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4, first_seat=0),
    )
    return state


def test_distance_between_seat_zero_and_two_is_two():
    """先确认局面：4 人环上座位 0 → 座位 2 的距离是 2（R1 的分歧点靠它）。"""
    state = _four_seats()
    assert distance(state, 0, 2) == 2
    assert distance(state, 0, 1) == 1
    assert attack_range(state, 0) == 1


def test_slash_still_cannot_reach_outside_attack_range_while_limu_is_active():
    """R1：② 不豁免【杀】的攻击范围（与 R2 的分歧点）。"""
    indulgence = _event_id("indulgence")
    slash = _event_id("slash")
    banned = _four_seats(hand=(slash,), judge=(indulgence,))
    plain = _four_seats(hand=(slash,))
    card = banned.card(slash)
    assert 2 not in check_targets(banned, 0, card), "立牧生效时仍打不到攻击范围外"
    assert check_targets(banned, 0, card) == check_targets(plain, 0, card)


def test_snatch_reaches_a_target_in_attack_range_but_beyond_rated_distance():
    """R1：② 豁免顺 / 兵的**额定距离** ⇒ 装备 2 距离武器后，能顺到距离 2 的角色。"""
    indulgence = _event_id("indulgence")
    snatch = _event_id("snatch")
    weapon = _event_id("qinggang_sword")  # 攻击范围 2
    active = _four_seats(hand=(snatch,), equip=(weapon,), judge=(indulgence,))
    idle = _four_seats(hand=(snatch,), equip=(weapon,))
    card = active.card(snatch)
    assert 2 in check_targets(active, 0, card), "攻击范围内、距离 2 ⇒ 顺手牵羊可用"
    assert 2 not in check_targets(idle, 0, card), "判定区为空 ⇒ 回到额定距离 1"


def test_snatch_cannot_reach_outside_attack_range_even_while_limu_is_active():
    """R1 与 R3 的唯一分歧：目标在**攻击范围外** ⇒ 顺也不可用（先筛人、再豁免额定距离）。"""
    indulgence = _event_id("indulgence")
    snatch = _event_id("snatch")
    state = _four_seats(hand=(snatch,), judge=(indulgence,))
    assert attack_range(state, 0) == 1
    assert 2 not in check_targets(state, 0, state.card(snatch))


def test_slash_count_is_exempt_while_the_judge_zone_has_a_card():
    """② 的「没有次数限制」：判定区有牌时，本阶段第 2 张【杀】不再超额。"""
    indulgence = _event_id("indulgence")
    slash = _event_id("slash")
    active = _four_seats(hand=(slash,), judge=(indulgence,))
    idle = _four_seats(hand=(slash,))
    card = active.card(slash)
    # 先把"本回合已用 1 张【杀】"落进座位事实（出牌阶段计数键）。
    for state in (active, idle):
        state.player(0).card_use_counts["slash"] = 1
    assert check_count(active, 0, card, targets=(1,)) is False, "立牧生效 ⇒ 不超额"
    assert check_count(idle, 0, card, targets=(1,)) is True, "判定区为空 ⇒ 照常超额"


def test_limu_effects_stop_when_the_judge_zone_is_empty():
    """② 是**连续**的：判定区一空，距离 / 次数立刻回到常规。"""
    indulgence = _event_id("indulgence")
    snatch = _event_id("snatch")
    weapon = _event_id("qinggang_sword")
    state = _four_seats(hand=(snatch,), equip=(weapon,), judge=())
    state.player(0).judge = [indulgence]
    card = state.card(snatch)
    assert 2 in check_targets(state, 0, card)
    state.player(0).judge = []
    assert 2 not in check_targets(state, 0, card)


# ---------------------------------------------------------------------------
# 立牧② × 转化牌（用户 2026-11-17 报障：判区有【乐不思蜀】的丈八刘焉用不了丈八蛇矛）
# ---------------------------------------------------------------------------


def _zhangba_state(*, judge: tuple[int, ...] = (), slash_used: int = 0) -> GameState:
    """刘焉装备【丈八蛇矛】、两张手牌可转化：用于验"按目标豁免次数"也覆盖**转化牌**。"""
    spear = _event_id("serpent_spear")
    hand = (_event_id("dismantlement"), _event_id("harvest"))
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero=LIUYAN,
                hand=hand,
                equip=(spear,),
                judge=judge,
                hp=3,
                hp_max=3,
            ),
            SeatSpec(hero="guojia", hand=(cards_of_type(PACK, "slash")[0],)),
        ],
        deck=deck_excluding(PACK, *hand, spear, *judge),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    state.player(0).card_use_counts["slash"] = slash_used
    return state


def _transformed_slashes(state: GameState) -> list[Any]:
    """出牌阶段候选里**转化出来**的【杀】（丈八蛇矛的产物）。"""
    actions = legal_actions_for(state, 0, QueryKind.PLAY_PHASE, answers_seq=1)
    return [
        action
        for action in actions
        if isinstance(action, UseCard)
        and getattr(action.card, "is_virtual", False)
        and action.card.type == "slash"
    ]


def test_zhangba_conversion_is_offered_when_limu_lifts_the_slash_count():
    """报障回归：判定区有牌（立牧② 生效）+ 本阶段已用过【杀】⇒ 丈八蛇矛仍能转化出【杀】。

    候选生成器此前对**转化牌**只问 ``check_count``（没有目标维度 ⇒ ``COUNT_EXEMPT`` 不参与），
    于是整条丢弃；现在真牌与转化牌共用 ``usable_target_pool``（按目标收窄的那一趟）。
    """
    state = _zhangba_state(judge=(_event_id("indulgence"),), slash_used=1)
    slashes = _transformed_slashes(state)
    assert slashes, "立牧② 豁免次数 ⇒ 丈八蛇矛的转化【杀】该有候选"
    assert all(action.targets == (1,) for action in slashes), "目标仍须在攻击范围内"


def test_zhangba_conversion_stays_closed_without_limu():
    """反例（对照）：没有立牧② 时，次数用尽 ⇒ 转化【杀】照旧没有候选（既有行为不动）。"""
    state = _zhangba_state(slash_used=1)
    assert _transformed_slashes(state) == []


def test_check_usable_reads_the_target_scoped_count_exemption():
    """源牌级置灰同一条判据：次数用尽时"还有可豁免的目标"⇒ 这张（转化）牌仍算可用。"""
    from sgs.effects import check_usable
    from sgs.skills.virtual import transformed_card

    spear = _event_id("serpent_spear")
    hand = (_event_id("dismantlement"), _event_id("harvest"))
    spent = _zhangba_state(slash_used=1)
    active = _zhangba_state(judge=(_event_id("indulgence"),), slash_used=1)
    product = transformed_card(spent, (hand[0], hand[1]), "slash")
    ref = transformed_card(active, (hand[0], hand[1]), "slash")
    assert check_usable(spent, 0, product, require_targets=False) is False
    assert check_usable(active, 0, ref, require_targets=False) is True
    del spear

# ===========================================================================
# 鲁芝（sp8-luzhi 票 01；用户 2026-12-13 签 Q1–Q8）
#
# 两条技能的形状：
# - 【清忠】两个帧外时机钩子（``PHASE_PLAY_START`` 可选摸两张 / ``PHASE_PLAY_END`` 强制交换）；
# - 【卫境】A 族主动档（选目标 → 纯虚拟普通【杀】）+ 五扇 USE 窗口的提供者面（纯虚拟【闪】），
#   两个入口共用「每轮限一次」。
# ===========================================================================


def _luzhi_seats(
    *,
    hand: tuple[int, ...] = (),
    others: tuple[tuple[int, ...], ...] = ((), (), ()),
    hp: int = 3,
    hp_max: int = 3,
) -> list[SeatSpec]:
    """座位 0 = 鲁芝；``others`` 逐个给其余座位的初始手牌（默认 3 名，身份局最小合法档）。"""
    assert len(others) == 3, "身份局的构成表只有 4..8 人档 ⇒ 至少 3 名其他角色"
    seats = [
        SeatSpec(hero=LUZHI, hand=hand, hp=hp, hp_max=hp_max, identity=Identity.LORD)
    ]
    seats.append(SeatSpec(hand=others[0]))
    seats.append(SeatSpec(hand=others[1], identity=Identity.REBEL))
    seats.append(SeatSpec(hand=others[2], identity=Identity.RENEGADE))
    seats.extend(SeatSpec() for _ in range(len(others) - 3))
    return seats


def _luzhi_state(seats: list[SeatSpec]) -> GameState:
    """按座位手牌裁掉牌堆里的同名牌（牌 id 必须全局唯一，否则交换会搬错牌）。"""
    used = tuple(card for seat in seats for card in seat.hand)
    return build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, *used),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=len(seats), first_seat=0),
    )


class _LuzhiScript:
    """鲁芝一侧的脚本：清忠答发动 / 放弃；卫境在出牌阶段提交复合动作；座位问按 ``seat_pick``。"""

    def __init__(
        self,
        *,
        qingzhong: bool = True,
        weijing: bool = False,
        seat_pick: int = 0,
        use_card: int | None = None,
        use_target: int | None = None,
    ) -> None:
        self.qingzhong = qingzhong
        self.weijing = weijing
        self.seat_pick = seat_pick
        self.use_card = use_card
        self.use_target = use_target
        self.asks: list = []
        self.seat_questions: list = []
        self.play_queries: list = []

    def respond(self, query):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "SKILL_ACTIVATION":
            action = find_action(
                query,
                lambda a: isinstance(a, ActivateSkill) and a.skill_id == QINGZHONG,
            )
            if action is not None:
                self.asks.append(query)
                if self.qingzhong:
                    return action
                return _pass(query)
            return _pass(query)
        if kind == "PLAY_PHASE":
            self.play_queries.append(query)
            if self.use_card is not None:
                cards = [
                    a
                    for a in query.legal_actions
                    if isinstance(a, UseCard)
                    and a.card.card_id == self.use_card
                ]
                if cards:
                    self.use_card = None
                    return cards[0]
            if self.weijing:
                manifests = dict(getattr(query, "preactivations", None) or ())
                if manifests.get(WEIJING):
                    self.weijing = False
                    target = 1 if self.use_target is None else self.use_target
                    return ActivateSkill(
                        skill_id=WEIJING,
                        picks=(),
                        choices=(f"seat:{target}",),
                        answers_seq=query.seq,
                    )
            return _end_phase(query)
        if kind == "SELECT_OPTION":
            self.seat_questions.append(query)
            choices = [a for a in query.legal_actions if isinstance(a, SelectOption)]
            return choices[min(self.seat_pick, len(choices) - 1)]
        return _pass(query)


class _PassAll:
    """其余座位：一律放弃 / 最小合法应答。"""

    def respond(self, query):
        return _pass(query)


def _drive_luzhi(
    seats: list[SeatSpec],
    *,
    script: _LuzhiScript | None = None,
    stop=None,
) -> tuple[Engine, _LuzhiScript]:
    """跑到 ``stop``（缺省：出牌阶段结束那一问跑完）。"""
    state = _luzhi_state(seats)
    engine = Engine.from_state(state, seed=7)
    owner = script or _LuzhiScript()
    players = [owner] + [_PassAll() for _ in range(len(seats) - 1)]
    run_queries(
        engine,
        players,
        stop or _stop_when(lambda e: ran_timing(e, Timing.PHASE_PLAY_END)),
        limit=20_000,
    )
    return engine, owner


def _deltas(engine: Engine, delta_type: str) -> list:
    return [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == delta_type
    ]


def _swapped(engine: Engine) -> bool:
    """阶段末那一问跑完、且交换摘要已落（停在弃牌阶段**之前**）。"""
    return ran_timing(engine, Timing.PHASE_PLAY_END) and bool(
        _deltas(engine, "hand_swap")
    )


# ---------------------------------------------------------------------------
# 数据面
# ---------------------------------------------------------------------------


def test_luzhi_is_in_the_sp8_table_with_two_skills():
    """数据面：``sp8`` 表里一条鲁芝（魏 / 男 / 3 体力），技能恰两条且都在 CATALOG 里。"""
    from sgs.data import load_heroes

    table = load_heroes("sp8")
    heroes = [hero for hero in table.heroes if hero.id == LUZHI]
    assert len(heroes) == 1
    hero = heroes[0]
    assert hero.true_name == "鲁芝"
    assert hero.kingdom.value == "wei"
    assert hero.gender.value == "male"
    assert hero.hp_max == 3
    assert hero.version == "sp8"
    assert hero.enabled
    assert {skill.id for skill in hero.skills} == {"qingzhong", "weijing"}
    assert QINGZHONG in CATALOG and WEIJING in CATALOG


def test_the_descriptions_cover_the_two_skills():
    """``descriptions.json`` 两条都在（缺了前端会印 id）。"""
    import json
    from pathlib import Path

    path = (
        Path(__file__).resolve().parent.parent / "tools" / "sgs_web" / "descriptions.json"
    )
    skills = json.loads(path.read_text(encoding="utf-8"))["skills"]
    assert QINGZHONG in skills and WEIJING in skills
    assert "除你以外" in skills[QINGZHONG]
    assert "普通【杀】" in skills[WEIJING]


# ---------------------------------------------------------------------------
# 【清忠】声明面
# ---------------------------------------------------------------------------


def test_qingzhong_is_two_frame_external_hooks_on_one_declaration():
    """一条声明装两段：阶段初可选摸牌、阶段末强制交换（牌面第二段没有「可以」）。"""
    definition = CATALOG[QINGZHONG]
    assert definition.locked is False
    hooks = {hook.timing: hook for hook in definition.hooks}
    assert set(hooks) == {Timing.PHASE_PLAY_START, Timing.PHASE_PLAY_END}
    assert hooks[Timing.PHASE_PLAY_START].forced is False, "「你可以摸两张牌」要问"
    assert hooks[Timing.PHASE_PLAY_END].forced is True, "「然后…交换手牌」是强制段"
    assert definition.requirement == (
        "出牌阶段开始时，你可以摸两张牌，然后本阶段结束时，"
        "你与一名全场手牌数最少的角色（除你以外）交换手牌。"
    )
    assert definition.step_requirements["seat"] == (
        "与一名全场手牌数最少的角色（除你以外）交换手牌"
    )


# ---------------------------------------------------------------------------
# 【清忠】引擎级：摸两张 + 阶段末交换
# ---------------------------------------------------------------------------

# 记号：一局从「回合开始」跑 ⇒ 鲁芝先摸牌阶段 2 张，再被清忠问一次、接受后再摸 2 张。


def test_qingzhong_swaps_with_the_unique_fewest_other_without_asking():
    """唯一最少者 ⇒ **不发问**、阶段末强制交换（Q4 / Q8）。"""
    pool = _non_basics(7)
    engine, owner = _drive_luzhi(
        _luzhi_seats(
            hand=(), others=(pool[:1], pool[1:4], pool[4:7])
        ),
        stop=_stop_when(_swapped),
    )

    assert len(owner.asks) == 1, "出牌阶段开始时问一次「是否发动」"
    assert owner.seat_questions == [], "唯一最少者 ⇒ 不发座位问（直提）"
    assert len(engine.state.player(0).hand) == 1, "鲁芝拿到座位 1 那 1 张"
    assert len(engine.state.player(1).hand) == 4, "座位 1 拿到鲁芝的 4 张（摸牌 2 + 清忠 2）"
    swaps = _deltas(engine, "hand_swap")
    assert len(swaps) == 1
    swap = swaps[0]
    assert (swap.a, swap.b) == (0, 1)
    assert (swap.a_lost, swap.a_gained, swap.b_lost, swap.b_gained) == (4, 1, 1, 4)


def test_qingzhong_lists_every_tied_minimum_and_swaps_with_the_pick():
    """并列最少 ⇒ 全部列进候选、选谁就与谁换（《规则集》「合法目标数超过额定数则自行选择」）。"""
    pool = _non_basics(4)
    engine, owner = _drive_luzhi(
        _luzhi_seats(
            hand=(), others=(pool[:1], pool[1:2], pool[2:4])
        ),
        script=_LuzhiScript(seat_pick=1),
        stop=_stop_when(_swapped),
    )

    assert len(owner.seat_questions) == 1, "并列 ⇒ 问一次"
    options = owner.seat_questions[0].options
    assert tuple(options) == ("seat:1", "seat:2"), f"两名并列者都要列出来：{options}"
    assert len(engine.state.player(0).hand) == 1
    assert len(engine.state.player(2).hand) == 4, "选了座位 2 ⇒ 与座位 2 交换"
    assert len(engine.state.player(1).hand) == 1, "座位 1 没被选中，手牌不动"
    swaps = _deltas(engine, "hand_swap")
    assert len(swaps) == 1 and (swaps[0].a, swaps[0].b) == (0, 2)


def test_qingzhong_never_swaps_with_the_holder_herself():
    """Q1「除你以外」：鲁芝即使手牌数更少也不进池（池里只有别的存活角色）。"""
    pool = _non_basics(17)
    engine, owner = _drive_luzhi(
        _luzhi_seats(
            hand=(), others=(pool[:5], pool[5:11], pool[11:17])
        ),
        stop=_stop_when(_swapped),
    )

    assert owner.seat_questions == [], "唯一最少者（座位 1 的 5 张）⇒ 不问"
    swap = _deltas(engine, "hand_swap")[0]
    assert (swap.a, swap.b) == (0, 1), "与手牌最少**的其他**角色换，不是与自己"
    assert len(engine.state.player(0).hand) == 5, "拿到座位 1 的 5 张"
    assert len(engine.state.player(1).hand) == 4, "鲁芝手牌 4 张（摸牌 2 + 清忠 2）给出去"


def test_qingzhong_declining_draws_nothing_and_swaps_nothing():
    """「你可以」的放弃出口：两段都不发生（连待交换位都不落）。"""
    pool = _non_basics(3)
    engine, owner = _drive_luzhi(
        _luzhi_seats(hand=(), others=(pool[:1], pool[1:2], pool[2:3])),
        script=_LuzhiScript(qingzhong=False),
        stop=_stop_when(lambda e: ran_timing(e, Timing.PHASE_PLAY_END)),
    )

    assert len(owner.asks) == 1
    assert len(engine.state.player(0).hand) == 2, "只摸到摸牌阶段的基础 2 张"
    assert _deltas(engine, "hand_swap") == [], "放弃 ⇒ 零交换"
    assert owner.seat_questions == []


def test_qingzhong_a_skipped_play_phase_does_not_fire():
    """被【乐不思蜀】跳过出牌阶段 ⇒ 阶段体与边界都不派发（连问都不问）。"""
    state = _luzhi_state(_luzhi_seats(hand=()))
    engine = Engine.from_state(state, seed=7)
    engine.skip_play_phase(0)
    script = _LuzhiScript()
    players = [script, _PassAll(), _PassAll(), _PassAll()]
    run_queries(
        engine,
        players,
        _stop_when(lambda e: ran_timing(e, Timing.TURN_END)),
        limit=20_000,
    )

    assert script.asks == [], "跳过出牌阶段 ⇒ 清忠不发动"
    assert _deltas(engine, "hand_swap") == []


# ---------------------------------------------------------------------------
# 【清忠】池与位段（纯函数 / 登记）
# ---------------------------------------------------------------------------


def test_qingzhong_pool_excludes_the_holder_and_dead_seats():
    """池 = 除鲁芝外的**存活**角色里手牌数最少者；并列全给、死者不进。"""
    from sgs.skills.hero_sp8 import qingzhong_fewest_others

    pool = _non_basics(4)
    state = _luzhi_state(
        _luzhi_seats(hand=(), others=(pool[:1], pool[1:2], ()))
    )
    state.player(3).alive = False
    assert qingzhong_fewest_others(state, 0) == (1, 2), "座位 3 已阵亡、不进池"
    assert 0 not in qingzhong_fewest_others(state, 0)


def test_qingzhong_pending_bit_is_phase_scoped_and_registered():
    """待交换位 = bit 202，并入阶段掩码（出牌阶段起点复位）。"""
    import sgs.skills.catalog as catalog_module

    assert catalog_module._QINGZHONG_PENDING == 1 << 202
    assert catalog_module._QINGZHONG_PENDING & catalog_module._PHASE_STATE_MASK


# ---------------------------------------------------------------------------
# 【卫境】声明面
# ---------------------------------------------------------------------------


def test_weijing_keeps_the_active_and_passive_entries_on_one_declaration():
    """一条声明装齐：A 族主动档 + 五扇窗口的提供者 + 每轮额度（Q2 / Q5 / Q6）。"""
    from sgs.skills import PROVIDERS
    from sgs.skills.active import WEIJING_PROVIDER_WINDOWS

    definition = CATALOG[WEIJING]
    assert definition.locked is False
    assert definition.per_round_limit is True, "每轮限一次（缺这一位轮次不进记录流）"
    assert definition.requirement == (
        "每轮限一次，当你需要使用【杀】或【闪】时，你可以视为使用一张普通【杀】或【闪】。"
    )
    assert definition.step_requirements["seat"] == "选择视为使用【杀】的目标"
    points = {modifier.point for modifier in definition.modifiers}
    assert ModifierPoint.CANDIDATES in points, "被动入口由 CANDIDATES 追加"
    assert WEIJING in PROVIDERS, "被动入口走提供者面"
    assert tuple(WEIJING_PROVIDER_WINDOWS.keys) == (
        "dodge",
        "borrowed_sword",
        "luanwu",
        "taoxin",
        "mou_taoxin",
    ), "Q6：三扇「打出」窗口不接"
    from sgs.skills.active import WEIJING_FLOW

    assert [type(step).__name__ for step in WEIJING_FLOW.steps] == ["PickSeats"]


def test_weijing_payable_gates_the_round_budget_and_the_card_name():
    """付得起的三道判据：本轮额度 ∧ 产物能当这一问的牌。"""
    from sgs.effects import CandidateScope, ModifierContext
    from sgs.skills.active import _weijing_payable
    from sgs.skills.catalog import mark_round_skill_used, round_skill_uses

    state = _luzhi_state(_luzhi_seats(hand=()))
    ctx = ModifierContext(
        subject=0, owner=0, scope=CandidateScope.DODGE, skill_id=WEIJING
    )
    assert _weijing_payable(state, ctx, "dodge") is True
    assert _weijing_payable(state, ctx, "slash") is True, "【杀】族窗口也能由它付"
    assert _weijing_payable(state, ctx, "peach") is False, "求桃不参与"

    mark_round_skill_used(state, 0, WEIJING)
    assert round_skill_uses(state, 0, WEIJING) == 1
    assert _weijing_payable(state, ctx, "dodge") is False, "两个入口共用同一份额度（Q2）"


# ---------------------------------------------------------------------------
# 【卫境】引擎级：主动档 / 【闪】窗口 / 不接「打出」
# ---------------------------------------------------------------------------


def test_weijing_active_entry_uses_a_pure_virtual_slash():
    """主动档：点技能 → 选目标 → 视为使用一张普通【杀】；计入出牌阶段次数（Q5 / Q7）。"""
    from sgs.skills.catalog import round_skill_uses

    seats = _luzhi_seats(hand=())
    before = _luzhi_state(seats).player(1).hp
    engine, owner = _drive_luzhi(
        seats,
        script=_LuzhiScript(qingzhong=False, weijing=True, use_target=1),
        stop=_stop_when(lambda e: ran_timing(e, Timing.TURN_END)),
    )

    assert owner.play_queries, "前提：进过出牌阶段"
    assert round_skill_uses(engine.state, 0, WEIJING) == 1, "每轮一次被扣掉"
    assert engine.state.player(0).card_use_counts.get("slash") == 1, "Q7：计入【杀】的次数"
    assert engine.state.player(1).hp == before - 1, "座位 1 无手牌 ⇒ 挨了这 1 点伤害"
    assert len(engine.state.player(0).hand) == 2, "只摸牌阶段 2 张（虚拟牌不耗手牌）"


def _dodge_window_offers(type_id: str) -> list[Any]:
    """让座位 1 对座位 0 使用一张 ``type_id``，回座位 0 那一问的候选技能 id。"""
    state = _luzhi_state(_luzhi_seats(hand=()))
    engine = Engine.from_state(state, seed=21)
    engine.start_use(pure_virtual_card(state, type_id), source=1, targets=(0,))
    players = [_PassAll(), _PassAll(), _PassAll(), _PassAll()]
    for _ in range(160):
        if engine.pending is None:
            if engine.finished:
                break
            engine._step()
            continue
        query = engine.pending
        offers = [
            getattr(action, "skill_id", None)
            for action in query.legal_actions
            if isinstance(action, ActivateSkill)
        ]
        if query.actor == 0 and offers:
            return offers
        engine.submit(players[query.actor].respond(query))
    return []


def test_weijing_is_offered_in_the_dodge_window():
    """【杀】要【闪】那一扇（``dodge``，``modes = USE``）⇒ 点得出卫境。"""
    assert WEIJING in _dodge_window_offers("slash")


def test_weijing_is_not_offered_in_the_play_card_windows():
    """Q6：万箭的「打出【闪】」、南蛮 / 决斗的「打出【杀】」都不接（牌面写「使用」）。"""
    for type_id in ("arrow_barrage", "barbarian_invasion", "duel"):
        assert WEIJING not in _dodge_window_offers(type_id), type_id


def test_weijing_active_entry_respects_the_slash_count():
    """Q7：本阶段【杀】的次数用满 ⇒ 卫境的主动入口在候选阶段就不出现。

    次数在**出牌阶段起点**复位，故不能预置 ``card_use_counts``（会被复位段弹掉）：
    先真刀真枪用掉一张【杀】，再看回到出牌阶段的那一问里还有没有卫境。
    """
    slash = _event_id("slash")
    state = _luzhi_state(_luzhi_seats(hand=(slash,)))
    engine = Engine.from_state(state, seed=7)
    script = _LuzhiScript(qingzhong=False, use_card=slash, use_target=1)
    run_queries(
        engine,
        [script, _PassAll(), _PassAll(), _PassAll()],
        _stop_when(lambda e: ran_timing(e, Timing.TURN_END)),
        limit=20_000,
    )
    assert script.play_queries, "前提：进过出牌阶段"
    assert script.use_card is None, "前提：那张【杀】真的用出去了"
    used = engine.state.player(0).card_use_counts.get("slash")
    assert used == 1, f"前提：【杀】的次数已用满（实得 {used}）"
    assert not any(
        isinstance(action, ActivateSkill) and action.skill_id == WEIJING
        for query in script.play_queries
        for action in query.legal_actions
    ), "次数用满 ⇒ 主动入口在候选阶段就不出现"


def test_qingzhong_announces_ink_and_voice_when_the_swap_happens():
    """演出（用户 2026-12-13 窗口裁定）：**交换手牌那一刻**飘一次墨字 + 语音。

    三条一起钉：① ``Engine.skill_activations`` 里恰好一条【清忠】（座位 = 持有者、`ink=True`）；
    ② 它的锚点挂在**出牌阶段结束**那一步（不早于 `PHASE_PLAY_END` 的时机记录 ⇒ 不是"是否
    发动"那一次）；③ 放弃发动 ⇒ 一条都没有（"没换就不飘"）。
    """
    pool = _non_basics(7)
    seats = _luzhi_seats(hand=(), others=(pool[:1], pool[1:4], pool[4:7]))
    engine, _owner = _drive_luzhi(seats, stop=_stop_when(_swapped))

    acts = [a for a in engine.skill_activations if a.skill_id == QINGZHONG]
    assert len(acts) == 1, "一次发动只飘一次（挂起续跑不重飘）"
    assert acts[0].seat == 0, "公告的座位 = 技能持有者"
    assert acts[0].ink is True, "墨字 + 语音一起放"
    swap_seq = _deltas(engine, "hand_swap")[0].seq
    assert acts[0].seq <= swap_seq, "公告在交换那一刻（不晚于摘要）"
    play_end = [
        record.seq
        for record in engine.records
        if getattr(record, "timing", None) is not None
        and getattr(record.timing, "value", None) == "PHASE_PLAY_END"
    ]
    assert play_end, "前提：走到了出牌阶段结束"
    assert acts[0].seq >= play_end[-1], "公告挂在出牌阶段结束那一步（不是阶段开始时）"

    declined, _ = _drive_luzhi(
        seats,
        script=_LuzhiScript(qingzhong=False),
        stop=_stop_when(lambda e: ran_timing(e, Timing.PHASE_PLAY_END)),
    )
    assert [
        a for a in declined.skill_activations if a.skill_id == QINGZHONG
    ] == [], "放弃发动 ⇒ 不飘墨字"

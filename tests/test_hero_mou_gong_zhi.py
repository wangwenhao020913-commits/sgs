"""谋攻篇-知包·谋田豫（背水批·票 02）：【震袭】的机械面。

牌面（用户录入，逐字）：

    每回合限一次，当你使用【杀】指定目标后，你可选择一项：1. 弃置其至多X张手牌（X为你与其
    的距离）；2. 移动其场上的一张牌。若其的体力值大于你或者其为全场体力值最高的角色，则你
    可以背水。

用户 2026-12-04 的四条裁定：Q13 = 只列能执行的选项 + **一项不可执行时不能背水**；
Q10 = 小选项按钮组、移动那一步「先点场上牌、再点目的地角色」；Q9 = 按钮写「背水」；
Q11/§1 = 多目标【杀】加一步选目标（单目标不问）。

【扬师】命中 E2 ⇒ 摘出到票 03（`attack_range()` 无座位级加式），本文件不覆盖它。
"""

from __future__ import annotations

from typing import Any

from sgs.data import load_content_pack
from sgs.engine import Engine
from sgs.skills.hero_mou_gong_zhi import (
    MOU_TIANYU,
    ZHENXI,
    ZHENXI_BEISHUI,
    ZHENXI_DISCARD,
    ZHENXI_MOVE,
)
from sgs.state import (
    ActivateSkill,
    EndPhase,
    Pass,
    Phase,
    QueryKind,
    SelectCards,
    SelectOption,
    UseCard,
)
from support import SeatSpec, build_state, cards_of_type, deck_excluding, run_turns, run_until

PACK = load_content_pack(deck_profile="standard_108")

SLASH = cards_of_type(PACK, "slash")[0]
PEACH = cards_of_type(PACK, "peach")[0]
EQUIP_A = cards_of_type(PACK, "qinggang_sword")[0]
EQUIP_B = cards_of_type(PACK, "eight_diagrams")[0]


def _deck(*used: int) -> tuple[int, ...]:
    return deck_excluding(PACK, *used)


class Driver:
    """最小应答器：能用【杀】就用；被问是否发动就发动；选项 / 选牌按配置作答。"""

    def __init__(
        self,
        *,
        slash: int | None = SLASH,
        activation: tuple[str, ...] = (ZHENXI,),
        option: str | None = None,
        seat: int | None = None,
        pick: int | None = None,
    ) -> None:
        self.slash = slash
        self.activation = activation
        self.option = option
        self.seat = seat
        self.pick = pick
        self.option_queries: list[Any] = []
        self.card_queries: list[Any] = []

    def respond(self, query):
        if query.kind == QueryKind.PLAY_PHASE:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill):
                    continue
                if isinstance(action, UseCard) and action.card.card_id == self.slash:
                    return action
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        if query.kind == QueryKind.SKILL_ACTIVATION:
            if getattr(query, "skill_id", None) in self.activation:
                for action in query.legal_actions:
                    if isinstance(action, ActivateSkill):
                        return action
            return next(a for a in query.legal_actions if isinstance(a, Pass))
        if query.kind == QueryKind.SELECT_OPTION:
            self.option_queries.append(query)
            if self.option is not None:
                for action in query.legal_actions:
                    if isinstance(action, SelectOption) and action.choice == self.option:
                        return action
            if self.seat is not None:
                for action in query.legal_actions:
                    if isinstance(action, SelectOption) and action.choice == f"seat:{self.seat}":
                        return action
            return next(a for a in query.legal_actions if isinstance(a, SelectOption))
        if query.kind == QueryKind.SELECT_CARDS:
            self.card_queries.append(query)
            if self.pick is not None:
                for action in query.legal_actions:
                    if not isinstance(action, SelectCards) or not action.picks:
                        continue
                    face = {
                        query.slots[index].card.card_id
                        for index in action.picks
                        if query.slots[index].card is not None
                    }
                    if self.pick in face:
                        return action
            for action in query.legal_actions:
                if isinstance(action, SelectCards) and action.picks:
                    return action
            return next(a for a in query.legal_actions if isinstance(a, Pass))
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def _board(
    *,
    seat0_hp: int = 4,
    seat0_hand: tuple[int, ...] = (SLASH,),
    seat1_hp: int = 5,
    seat1_hand: tuple[int, ...] = (),
    seat1_equip: tuple[int, ...] = (),
) -> Any:
    used = (*seat0_hand, *seat1_hand, *seat1_equip)
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=MOU_TIANYU, hand=seat0_hand, hp=seat0_hp, hp_max=seat0_hp),
            SeatSpec(
                hero="machao",
                hand=seat1_hand,
                equip=seat1_equip,
                hp=seat1_hp,
                hp_max=seat1_hp,
            ),
        ],
        deck=_deck(*used),
        turn_seat=0,
        phase=Phase.PLAY,
    )


def _offered(query: Any) -> tuple[str, ...]:
    return tuple(
        action.choice
        for action in query.legal_actions
        if isinstance(action, SelectOption)
    )


def _options_seen(engine: Engine, hero: Driver) -> tuple[str, ...]:
    """跑一回合，返回【震袭】选项步实际给出的闭集（没问过 ⇒ 空元组）。"""
    _run(engine, [hero, Driver(slash=None, activation=())])
    for query in hero.option_queries:
        if str(query.skill_id).rsplit(":", 1)[-1] == "option":
            return _offered(query)
    return ()


def _run(engine: Engine, players: list[Any], stop=None) -> Engine:
    if stop is not None:
        return run_until(engine, players, stop)
    return run_turns(engine, players, turns=1)


def test_zhenxi_lists_only_the_executable_option() -> None:
    """只列能执行的那一项：其没有手牌 ⇒ 只剩「移动」。"""
    engine = Engine.from_state(
        _board(seat1_hand=(), seat1_equip=(EQUIP_A,)), seed=301
    )
    offered = _options_seen(engine, Driver())
    assert offered == (ZHENXI_MOVE,)


def test_zhenxi_missing_an_option_also_removes_beishui() -> None:
    """用户 Q13：**一项不可执行时不能背水**（前置成立也不行）。"""
    engine = Engine.from_state(
        _board(seat1_hand=(PEACH,), seat1_equip=()), seed=302
    )
    offered = _options_seen(engine, Driver())
    assert offered == (ZHENXI_DISCARD,), "其场上没牌 ⇒ ② 不出现，背水也不出现"


def test_zhenxi_offers_beishui_only_with_both_options_and_the_hp_precondition() -> None:
    """两项都能执行 + 前置成立（其体力 > 你 / 其是全场最高）⇒ 三项都在。"""
    engine = Engine.from_state(
        _board(seat1_hp=5, seat1_hand=(PEACH,), seat1_equip=(EQUIP_A,)), seed=303
    )
    offered = _options_seen(engine, Driver())
    assert offered == (ZHENXI_DISCARD, ZHENXI_MOVE, ZHENXI_BEISHUI)


def test_zhenxi_beishui_is_hidden_when_the_hp_precondition_fails() -> None:
    """两项都能执行、但体力前置不成立（其 4 = 我 4、且不是全场唯一最高）⇒ 只有两项。

    两人局里"全场最高"会并列成立，故这里用三人局把前置做成确实不成立。
    """
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=MOU_TIANYU, hand=(SLASH,), hp=4, hp_max=4),
            SeatSpec(
                hero="machao", hand=(PEACH,), equip=(EQUIP_A,), hp=4, hp_max=4
            ),
            SeatSpec(hero="guanyu", hp=6, hp_max=6),
        ],
        deck=_deck(SLASH, PEACH, EQUIP_A),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=304)
    offered = _options_seen(engine, Driver())
    assert offered == (ZHENXI_DISCARD, ZHENXI_MOVE)


def test_zhenxi_discards_up_to_the_distance() -> None:
    """选项① 弃置其一张手牌（X = 距离 = 1）。"""
    engine = Engine.from_state(
        _board(seat1_hp=5, seat1_hand=(PEACH,), seat1_equip=()), seed=305
    )
    hero = Driver(option=ZHENXI_DISCARD, pick=PEACH)
    _run(engine, [hero, Driver(slash=None, activation=())])
    assert PEACH in engine.state.discard, "那张手牌进了弃牌堆"
    assert PEACH not in engine.state.player(1).hand


def test_zhenxi_moves_a_field_card_to_another_character() -> None:
    """选项② 把其装备区的牌移到**另一名角色**（这里 = 谋田豫自己）的对应槽。"""
    engine = Engine.from_state(
        _board(seat1_hp=5, seat1_hand=(), seat1_equip=(EQUIP_A,)), seed=306
    )
    hero = Driver(option=ZHENXI_MOVE, pick=EQUIP_A, seat=0)
    _run(engine, [hero, Driver(slash=None, activation=())])
    assert EQUIP_A in engine.state.player(0).equip, "牌挪到了谋田豫的武器槽"
    assert not engine.state.player(1).equip


def test_zhenxi_beishui_runs_both_options_in_page_order() -> None:
    """背水：先弃其手牌，再移动其场上的牌（无代价、两项都做）。"""
    engine = Engine.from_state(
        _board(seat1_hp=5, seat1_hand=(PEACH,), seat1_equip=(EQUIP_A,)), seed=307
    )
    hero = Driver(option=ZHENXI_BEISHUI, pick=EQUIP_A, seat=0)
    _run(engine, [hero, Driver(slash=None, activation=())])
    assert PEACH in engine.state.discard, "①先把它那张手牌弃掉"
    assert EQUIP_A in engine.state.player(0).equip, "②再把装备挪走"
    assert not engine.state.player(1).equip


def test_zhenxi_is_once_per_turn() -> None:
    """每回合限一次：同一回合的第二张【杀】不再问。"""
    engine = Engine.from_state(
        _board(seat0_hand=(SLASH, SLASH), seat1_hp=5, seat1_hand=(PEACH, PEACH)),
        seed=308,
    )
    hero = Driver(option=ZHENXI_DISCARD, pick=PEACH)
    _run(engine, [hero, Driver(slash=None, activation=())])
    asked = [
        query
        for query in hero.option_queries
        if str(query.skill_id).rsplit(":", 1)[-1] == "option"
    ]
    assert len(asked) == 1, "只问了一次选项（第二张【杀】不再触发）"

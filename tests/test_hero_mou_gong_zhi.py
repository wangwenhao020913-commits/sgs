"""谋攻篇-知包·谋田豫（背水批·票 02 / 票 03）：【震袭】【扬师】的机械面。

牌面（用户录入，逐字）：

    每回合限一次，当你使用【杀】指定目标后，你可选择一项：1. 弃置其至多X张手牌（X为你与其
    的距离）；2. 移动其场上的一张牌。若其的体力值大于你或者其为全场体力值最高的角色，则你
    可以背水。

    锁定技，当你受到伤害后，若你的攻击范围内包含所有其他角色，则你从牌堆中获得一张【杀】；
    否则，你的攻击范围+1。

用户 2026-12-04 的四条裁定：Q13 = 只列能执行的选项 + **一项不可执行时不能背水**；
Q10 = 小选项按钮组、移动那一步「先点场上牌、再点目的地角色」；Q9 = 按钮写「背水」；
Q11/§1 = 多目标【杀】加一步选目标（单目标不问）。

【扬师】原先因 E2（`attack_range()` 无座位级加式）摘出到票 03，随该票落地：本文件后半段
覆盖两个分支、条件自校、杀族派生与「牌堆无【杀】」的兜底。
"""

from __future__ import annotations

from typing import Any

from sgs.data import load_content_pack, load_heroes
from sgs.engine import Engine
from sgs.effects import attack_range, behavior_for, is_slash
from sgs.skills.hero_mou_gong_zhi import (
    MOU_TIANYU,
    YANGSHI,
    ZHENXI,
    ZHENXI_BEISHUI,
    ZHENXI_DISCARD,
    ZHENXI_MOVE,
)
from sgs.state import (
    ActivateSkill,
    EndPhase,
    FrameKind,
    Pass,
    Phase,
    QueryKind,
    SelectCards,
    SelectOption,
    UseCard,
)
from sgs.timing import Timing
from support import SeatSpec, build_state, cards_of_type, deck_excluding, run_turns, run_until

PACK = load_content_pack(deck_profile="standard_108")
PACK_160 = load_content_pack(deck_profile="standard_ex_160")
"""军争档：只为【扬师】的「杀族」用例（火【杀】/ 雷【杀】只在这一档里）。"""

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


# ---------------------------------------------------------------------------
# 扬师（票 03）：锁定技 + 强制伤害后钩子，两分支互斥
# ---------------------------------------------------------------------------


def _damage_payload(target: int, amount: int) -> dict[str, Any]:
    """与引擎同形的 ``DAMAGE`` 子帧载荷（同 `test_hero_damage_after.py::_damage_frame`）。"""
    return {
        "source": 1 if target == 0 else 0,
        "targets": (target,),
        "target": target,
        "card": None,
        "channel": None,
        "use_timing": Timing.PHASE_PLAY_IDLE,
        "nature": "NORMAL",
        "chain": False,
        "amount": amount,
    }


def _damage_ends(engine: Engine) -> int:
    return sum(
        1
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.DAMAGE_END
    )


def _pass_or_first(query: Any) -> Any:
    """最小合法应答：响应 / 濒死窗口放弃，其余取候选里第一个。"""
    if query.kind in (QueryKind.RESPOND, QueryKind.DODGE, QueryKind.PEACH):
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
    return query.legal_actions[0]


def _deal(engine: Engine, *, target: int = 0, amount: int = 1) -> Engine:
    """压一个 ``DAMAGE`` 子帧并推进到它出栈（手写推进，同 `test_hero_damage_after.py`）。"""
    before = _damage_ends(engine)
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_payload(target, amount),
        timing=Timing.DAMAGE_DEAL,
    )
    for _ in range(20_000):
        if _damage_ends(engine) > before:
            return engine
        if engine.pending is None:
            engine._step()
            if engine.finished:
                return engine
            continue
        query = engine.pending
        engine.submit(_pass_or_first(query))
    raise AssertionError("步数上限内没有走到伤害帧结束")


def _yangshi_board(
    *,
    seats: int = 4,
    pack: Any = PACK,
    deck: tuple[int, ...] | None = None,
    hero: str = MOU_TIANYU,
) -> Engine:
    """座位 0 = 谋田豫、其余为无伤害后技能的陪练（座位数决定座位距离）。"""
    fillers = ("machao", "guanyu", "zhangfei", "zhaoyun", "huatuo")
    specs = [SeatSpec(hero=hero, hp=4, hp_max=4)]
    for index in range(seats - 1):
        specs.append(SeatSpec(hero=fillers[index], hp=4, hp_max=4))
    state = build_state(
        pack=pack,
        seats=specs,
        deck=(deck if deck is not None else tuple(range(len(pack.deck.cards)))),
    )
    return Engine.from_state(state, seed=401)


def _yangshi_activations(engine: Engine) -> int:
    """记录流里【扬师】的"是否发动"询问条数（锁定技应当恒 0）。"""
    return sum(
        1
        for record in engine.records
        if record.kind == "query"
        and record.query.kind == QueryKind.SKILL_ACTIVATION
        and record.query.skill_id == YANGSHI
    )


def test_yangshi_adds_one_to_the_attack_range_permanently() -> None:
    """6 人局无武器 ⇒ 范围 1 够不到距离 3 的座位 ⇒ 分支②：攻击范围 +1，且**永久累计**。

    6 人环上座位 0 到座位 3 的距离是 3 ⇒ 第一次 +1 之后（范围 2）仍不覆盖全场，第二次
    伤害再 +1（范围 3）——加成不回落、也不换分支。
    """
    engine = _yangshi_board(seats=6)
    assert attack_range(engine.state, 0) == 1

    _deal(engine, target=0)
    assert engine.state.player(0).attack_range_bonus == 1
    assert attack_range(engine.state, 0) == 2, "无武器 = 1 + 加式"
    assert _yangshi_activations(engine) == 0, "锁定技不问「是否发动」"

    # 第二次伤害事件：范围 2 仍够不到距离 3 ⇒ 再 +1（加成不回落，回合末也不清）。
    _deal(engine, target=0)
    assert engine.state.player(0).attack_range_bonus == 2
    assert attack_range(engine.state, 0) == 3


def test_yangshi_takes_a_slash_once_the_range_covers_everyone() -> None:
    """2 人局距离 1 ≤ 范围 1 ⇒ 分支①：从牌堆获得一张【杀】，攻击范围不涨。"""
    engine = _yangshi_board(seats=2)
    hand_before = tuple(engine.state.player(0).hand)
    deck_before = tuple(engine.state.deck)

    _deal(engine, target=0)

    hand = tuple(engine.state.player(0).hand)
    assert len(hand) == len(hand_before) + 1, "恰好领一张"
    gained = engine.state.card(next(card for card in hand if card not in hand_before))
    assert is_slash(behavior_for(gained)), "领到的必须是【杀】（按族判）"
    assert gained.card_id not in engine.state.deck, "那张牌离开了牌堆"
    assert set(engine.state.deck) == set(deck_before) - {gained.card_id}
    assert engine.state.player(0).attack_range_bonus == 0, "分支①不加攻击范围"
    assert attack_range(engine.state, 0) == 1
    assert _yangshi_activations(engine) == 0


def test_yangshi_does_not_fire_when_someone_else_is_hurt() -> None:
    """条件自校：别人挨打 ⇒ 攻击范围与手牌都不动（否则任何人挨打谋田豫都白拿）。"""
    engine = _yangshi_board(seats=2)
    hand_before = tuple(engine.state.player(0).hand)

    _deal(engine, target=1)

    assert engine.state.player(0).attack_range_bonus == 0
    assert engine.state.player(1).attack_range_bonus == 0
    assert tuple(engine.state.player(0).hand) == hand_before, "没领牌"
    assert _yangshi_activations(engine) == 0


def test_yangshi_takes_fire_and_thunder_slash_too() -> None:
    """「获得一张【杀】」按**族**判：牌堆只剩火【杀】/ 雷【杀】时照样领得到。

    牌名从当前内容包派生（`is_slash` + `CardRef.name`），不手抄「杀 / 火杀 / 雷杀」；
    手抄清单的实现在这条用例上会因为只匹配「杀」而一张都领不到。
    """
    fire = cards_of_type(PACK_160, "fire_slash")[0]
    thunder = cards_of_type(PACK_160, "thunder_slash")[0]
    engine = _yangshi_board(seats=2, pack=PACK_160, deck=(fire, thunder))
    hand_before = tuple(engine.state.player(0).hand)

    _deal(engine, target=0)

    hand = tuple(engine.state.player(0).hand)
    assert len(hand) == len(hand_before) + 1
    gained = engine.state.card(next(card for card in hand if card not in hand_before))
    assert gained.type in ("fire_slash", "thunder_slash"), (
        f"领到的是属性【杀】才对：{gained!r}"
    )


def test_yangshi_does_nothing_when_the_deck_has_no_slash() -> None:
    """牌堆里一张【杀】都没有 ⇒ 分支①**该次不发生**（不取弃牌堆、不判平局、不涨范围）。"""
    dodges = tuple(cards_of_type(PACK, "dodge")[:5])
    engine = _yangshi_board(seats=2, deck=dodges)
    hand_before = tuple(engine.state.player(0).hand)

    _deal(engine, target=0)

    assert tuple(engine.state.player(0).hand) == hand_before
    assert engine.state.player(0).attack_range_bonus == 0, "分支①不落到分支②"
    assert not engine.finished, "短牌不判平局（账本 L1627 的 Q3 = A）"
    assert _yangshi_activations(engine) == 0


def test_yangshi_triggers_once_per_damage_event_not_per_point() -> None:
    """牌面无「1 点」⇒ 逐**事件**一次：受 3 点伤害也只领一张 / 只 +1。"""
    engine = _yangshi_board(seats=2, deck=tuple(range(len(PACK.deck.cards))))
    hand_before = tuple(engine.state.player(0).hand)

    _deal(engine, target=0, amount=3)

    assert len(engine.state.player(0).hand) == len(hand_before) + 1, "3 点伤害只领 1 张"
    assert engine.state.player(0).attack_range_bonus == 0

    engine4 = _yangshi_board(seats=4)
    _deal(engine4, target=0, amount=3)
    assert engine4.state.player(0).attack_range_bonus == 1, "3 点伤害只 +1"


# ---------------------------------------------------------------------------
# 谋刘备（mou-gong-zhi-mouliubei 票 01）：【仁德】（蓄力技 0/8）/【激将】（主公技）
#
# 【章武】命中 C1 + E2（蓄力点上限没有修正位）⇒ 摘出，数据面也因此**不登记**它
# （`.scratch/mou-gong-zhi-mouliubei/issues/02-zhangwu-charge-cap.md`）。
# ---------------------------------------------------------------------------

from sgs.data import Identity  # noqa: E402  （本段专用）
from sgs.skills import charge_capability  # noqa: E402
from sgs.skills.active import (  # noqa: E402
    RENDE_MOU,
    RENDE_MOU_MODE_BASIC,
    RENDE_MOU_MODE_GIVE,
    _mark_gave_to,
    _rende_mou_modes,
    _rende_mou_targets,
)
from sgs.skills.hero_mou_gong_zhi import (  # noqa: E402
    JIJIANG_MOU,
    JIJIANG_MOU_SKIP,
    jijiang_mou_ally_pool,
    jijiang_mou_mark_skip,
    jijiang_mou_pending_seats,
)

LIUBEI = "mou_liubei"


def _liubei_board(
    *,
    seat0_hand: tuple[int, ...] = (SLASH,),
    seat0_charge: int = 0,
    seat1_hp: int = 4,
    seat1_kingdom: Any = None,
    seat1_hero: str | None = "machao",
    phase: Any = None,
) -> Any:
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero=LIUBEI,
                identity=Identity.LORD,
                hand=seat0_hand,
                hp=4,
                hp_max=4,
            ),
            SeatSpec(
                hero=seat1_hero,
                kingdom=seat1_kingdom,
                hp=seat1_hp,
                hp_max=seat1_hp,
            ),
        ],
        deck=_deck(*seat0_hand),
        turn_seat=0,
        phase=phase,
    )


def test_mou_rende_declares_the_charge_block_zero_over_eight() -> None:
    """【仁德】= 蓄力技（0/8）：初值 0、上限 8、一次消耗 2（数据面与代码声明逐值一致）。"""
    state = _liubei_board()
    pool = charge_capability(state, 0)
    assert pool is not None
    assert (pool.points, pool.cap, pool.cost) == (0, 8, 2)
    assert RENDE_MOU == "hero.mou_liubei.rende"


def test_rende_play_phase_start_grants_exactly_two_points() -> None:
    """①：出牌阶段开始时获得 2 点（强制、每个出牌阶段一次）。"""
    engine = Engine.from_state(
        _liubei_board(seat0_hand=(), phase=Phase.PREPARE), seed=901
    )
    _run(engine, [Driver(slash=None, activation=()), Driver(slash=None, activation=())])
    assert engine.state.player(0).charge_points == 2


def test_rende_modes_require_two_points_for_the_basic_entry() -> None:
    """③ 的主动档要 2 点：0 点时只有「交出牌」一档；2 点时两档都在。"""
    state = _liubei_board()
    assert _rende_mou_modes(state, 0) == (RENDE_MOU_MODE_GIVE,)
    state.player(0).charge_points = 2
    assert _rende_mou_modes(state, 0) == (RENDE_MOU_MODE_GIVE, RENDE_MOU_MODE_BASIC)


def test_rende_seat_pool_excludes_this_phases_recipient() -> None:
    """②「此阶段未以此法获得过牌」：给过的座位从池里消失（位段随出牌阶段复位）。"""
    state = _liubei_board()
    assert _rende_mou_targets(state, None, 0, ()) == (1,)
    _mark_gave_to(state, 0, RENDE_MOU, 1)
    assert _rende_mou_targets(state, None, 0, ()) == ()


def test_jijiang_is_a_lord_skill_on_the_hero_card() -> None:
    """【激将】是主公技：只有身份 = 主公时从武将牌产出。"""
    from sgs.skills import resolve_instances

    lord = _liubei_board()
    assert any(i.skill_id == JIJIANG_MOU for i in resolve_instances(lord))
    plain = _liubei_board()
    plain.player(0).identity = None
    assert not any(i.skill_id == JIJIANG_MOU for i in resolve_instances(plain))


def test_jijiang_ally_pool_needs_shu_range_and_hp() -> None:
    """盟友池 = 其他蜀势力 ∧ 攻击范围含目标 ∧ 体力 ≥ 你（其 = 盟友自己时不算）。"""
    from sgs.data import Kingdom

    state = _liubei_board(seat1_kingdom=Kingdom.SHU, seat1_hp=4)
    state.turn_seat = 0
    assert jijiang_mou_ally_pool(state, 0, 0) == (1,), "座位 1 是蜀、体力 4 ≥ 4、距离 1 ≤ 范围 1"
    assert jijiang_mou_ally_pool(state, 0, 1) == (), "其 = 盟友自己 ⇒ 不算"
    state.player(1).hp = 3
    assert jijiang_mou_ally_pool(state, 0, 0) == (), "体力 3 < 4 ⇒ 不满足「不小于你」"
    state.player(1).hp = 4
    state.player(1).kingdom = Kingdom.WEI
    assert jijiang_mou_ally_pool(state, 0, 0) == (), "不是蜀势力 ⇒ 不进池"


def test_jijiang_skip_is_recorded_on_the_skill_and_cleared_when_consumed() -> None:
    """选项 2 的"欠一次跳过"住激将自己的 `skill_state`，投影的标签读同一份。"""
    state = _liubei_board()
    assert jijiang_mou_pending_seats(state, 0) == frozenset()
    jijiang_mou_mark_skip(state, 0, 1)
    assert jijiang_mou_pending_seats(state, 0) == frozenset({1})
    from sgs.skills.hero_mou_gong_zhi import _jijiang_mou_clear_skip

    _jijiang_mou_clear_skip(state, 0, 1)
    assert jijiang_mou_pending_seats(state, 0) == frozenset()
    assert JIJIANG_MOU_SKIP == "jijiang_mou:skip"


def test_mou_liubei_data_registers_two_skills_and_zhangwu_is_abstracted() -> None:
    """数据面：仁德 + 激将（【章武】摘出、不登记 ⇒ 加载期引用闭合）。"""
    heroes = load_heroes("mou_gong_zhi").heroes
    hero = next(h for h in heroes if h.id == LIUBEI)
    assert hero.true_name == "刘备"
    assert [skill.id for skill in hero.skills] == ["rende", "jijiang"]
    assert hero.skills[0].charge is not None
    assert hero.skills[0].charge.y == 8

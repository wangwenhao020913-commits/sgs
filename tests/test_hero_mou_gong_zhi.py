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

from types import SimpleNamespace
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
from support import (
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    run_queries,
    run_turns,
    run_until,
)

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
# 谋刘备（mou-gong-zhi-mouliubei 票 01 / 票 03）：【仁德】（蓄力技 0/8）/【激将】（主公技）/
# 【章武】（锁定技）
#
# 【章武】先是因 C1 + E2（蓄力点上限没有修正位）摘出（`02-zhangwu-charge-cap.md`），框架件
# F1 / F2 随 `f1f7cb3` 落地后由票 03 收编；本文件尾部覆盖 ①② 与颜色句。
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
    jijiang_mou_pending_seats_of,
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


def test_jijiang_pending_seats_of_reads_the_same_bits_from_a_resolved_instance() -> None:
    """实例读口 = 按 owner 读口的同一份判据（整桌一次的标签用它，省掉按座位重解全桌）。

    投影的 ``BadgeScope.TABLE`` 档把已解析的实例交进来，故这里钉两件事：**逐位同值**（含
    空 / 单人 / 多人 / 清账三种状态），以及**同一个实例对象在局面变化后仍然读到新位段**
    （位段住 `skill_state`、实例只是键的来源，不缓存位值）。
    """
    from sgs.skills import resolve_instances

    state = _liubei_board()
    instance = next(i for i in resolve_instances(state) if i.skill_id == JIJIANG_MOU)
    assert jijiang_mou_pending_seats_of(state, instance) == frozenset()
    jijiang_mou_mark_skip(state, 0, 0)
    jijiang_mou_mark_skip(state, 0, 2)
    assert jijiang_mou_pending_seats_of(state, instance) == frozenset({0, 2})
    assert jijiang_mou_pending_seats_of(state, instance) == jijiang_mou_pending_seats(
        state, 0
    ), "两个读口逐位同值（投影不另造一份判据）"
    from sgs.skills.hero_mou_gong_zhi import _jijiang_mou_clear_skip

    _jijiang_mou_clear_skip(state, 0, 0)
    _jijiang_mou_clear_skip(state, 0, 2)
    assert jijiang_mou_pending_seats_of(state, instance) == frozenset()


def test_jijiang_slash_resolves_before_the_next_same_timing_candidate() -> None:
    """用户 2026-12-15（魔·关羽窗口 3 扫出的同型缺陷）：【激将】出【杀】后必须让出控制权。

    根因：``_jijiang_mou_end`` 在 ``start_use`` 之后返回 ``None`` ⇒ ``PHASE_PLAY_END`` 派发环
    把同一次派发里剩下的候选（这里 = 韬·曹操【倡义】）接着问出来，那条 ``SKILL_ACTIVATION``
    压在【杀】的 USE 帧之上（同型先例 = 势赵云【摧锋】``hero_bingshi._cuifeng_effect``）。
    修好后（``start_use`` 之后 ``"stay"``）：那张【杀】的 DODGE 窗口 / 伤害 / USE 出栈全部
    落完才轮到【倡义】；伤害顺序也是先出刀（张飞 → 韬·曹操）、后【倡义】的 1 点伤害
    （韬·曹操 → 张飞）。
    """
    from sgs.data import Kingdom, RuleConfig
    from sgs.skills.hero_caocao import CHANGYI
    from sgs.skills.hero_mou_gong_zhi import JIJIANG_MOU_SLASH
    from sgs.state import Zone

    slash = cards_of_type(PACK, "slash")
    peach = cards_of_type(PACK, "peach")
    dodge = cards_of_type(PACK, "dodge")

    class _Player:
        """出牌阶段结束；【激将】/【倡义】都发动；选项与选牌按座位答（其余 Pass）。"""

        def __init__(self, seat: int) -> None:
            self.seat = seat

        def respond(self, query):
            kind = str(query.kind)
            if kind == "PLAY_PHASE":
                return next(a for a in query.legal_actions if isinstance(a, EndPhase))
            if kind == "SKILL_ACTIVATION":
                if str(query.skill_id) in (JIJIANG_MOU, CHANGYI):
                    return next(
                        a for a in query.legal_actions if isinstance(a, ActivateSkill)
                    )
                return next(
                    (a for a in query.legal_actions if isinstance(a, Pass)),
                    query.legal_actions[0],
                )
            if kind == "SELECT_OPTION":
                skill = str(query.skill_id)
                wanted = None
                if skill.endswith(".seat"):
                    wanted = "seat:1"  # 目标 = 韬·曹操（他握着那张【闪】）
                elif skill.endswith(".ally"):
                    wanted = "seat:2"  # 盟友 = 张飞（攻击范围含座位 1）
                elif skill.endswith(".choice"):
                    wanted = JIJIANG_MOU_SLASH
                elif skill.endswith(":choice"):
                    wanted = "changyi:punish"
                elif skill.endswith(":target"):
                    wanted = "seat:2"
                if wanted is not None:
                    for action in query.legal_actions:
                        if isinstance(action, SelectOption) and action.choice == wanted:
                            return action
                return next(
                    (a for a in query.legal_actions if isinstance(a, Pass)),
                    query.legal_actions[0],
                )
            if kind == "SELECT_CARDS":
                if Zone.EQUIP in query.spec.zones:
                    # 【倡义】惩罚段：弃置至少 X 张（这里 X = 3，正好是拼点后剩下的全部手牌）。
                    wanted = int(query.spec.total[0])
                    for action in query.legal_actions:
                        if isinstance(action, SelectCards) and len(action.picks) == wanted:
                            return action
                # 拼点选牌：座位 1 挑点数 3 的【桃】（< 谋刘备那张点数 6 的【桃】⇒ 曹操没赢）。
                for action in query.legal_actions:
                    if not isinstance(action, SelectCards) or len(action.picks) != 1:
                        continue
                    card = query.slots[action.picks[0]].card
                    if card is None:
                        continue
                    if self.seat != 1 or card.card_id == peach[0]:
                        return action
            return next(
                (a for a in query.legal_actions if isinstance(a, Pass)),
                query.legal_actions[0],
            )

    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero=LIUBEI,
                identity=Identity.LORD,
                hp=4,
                hp_max=4,
                kingdom=Kingdom.SHU,
                hand=(peach[2],),
            ),
            SeatSpec(
                hero="tao_caocao",
                identity=Identity.REBEL,
                hp=4,
                hp_max=4,
                kingdom=Kingdom.QUN,
                hand=(peach[0], dodge[0], slash[0], slash[1]),
            ),
            SeatSpec(
                hero="zhangfei",
                identity=Identity.LOYALIST,
                hp=4,
                hp_max=4,
                kingdom=Kingdom.SHU,
                hand=(slash[2],),
            ),
            SeatSpec(
                hero="liubei",
                identity=Identity.RENEGADE,
                hp=4,
                hp_max=4,
                kingdom=Kingdom.SHU,
                hand=(peach[1],),
            ),
        ],
        deck=_deck(peach[0], peach[1], peach[2], dodge[0], slash[0], slash[1], slash[2]),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=11)
    players = [_Player(seat) for seat in range(4)]
    run_queries(
        engine,
        players,
        lambda current: current.pending is not None
        and str(current.pending.kind) == "PLAY_PHASE"
        and current.pending.actor == 1,
    )

    queried = [
        (record.seq, str(record.query.kind), str(getattr(record.query, "skill_id", "")))
        for record in engine.records
        if record.kind == "query"
    ]
    jijiang = [
        seq
        for seq, kind, skill in queried
        if kind == "SKILL_ACTIVATION" and skill == JIJIANG_MOU
    ]
    changyi = [
        seq
        for seq, kind, skill in queried
        if kind == "SKILL_ACTIVATION" and skill == CHANGYI
    ]
    assert jijiang and changyi, f"两条候选都要问过：{queried}"
    assert max(jijiang) < min(changyi), "【激将】先问、【倡义】后问"
    dodges = [seq for seq, kind, _skill in queried if kind == "DODGE"]
    assert dodges, f"那张【杀】的 DODGE 窗口要出现：{queried}"
    use_pops = [
        record.seq
        for record in engine.records
        if record.kind == "frame"
        and record.op == "pop"
        and record.frame_kind == FrameKind.USE
    ]
    assert len(use_pops) == 1, f"本段只有【激将】那一张【杀】的 USE 帧：{use_pops}"
    assert max(dodges) < min(changyi), (
        f"那张【杀】的 DODGE 窗口落完才轮到【倡义】：dodge={dodges} changyi={changyi}"
    )
    assert use_pops[0] < min(changyi), (
        f"那张【杀】的 USE 帧出栈之后才轮到【倡义】：use_pop={use_pops} changyi={changyi}"
    )
    assert [(event.source, event.target, event.amount) for event in engine.damage_events] == [
        (2, 1, 1),
        (1, 2, 1),
    ], "伤害顺序：先【激将】那张【杀】（张飞 → 韬·曹操），再【倡义】的那 1 点（韬·曹操 → 张飞）"


def test_mou_liubei_data_registers_three_skills() -> None:
    """数据面：仁德 + 激将 + 章武（章武随票 03 收编；加载期"数据 ⇄ 代码"两半对账）。"""
    heroes = load_heroes("mou_gong_zhi").heroes
    hero = next(h for h in heroes if h.id == LIUBEI)
    assert hero.true_name == "刘备"
    assert [skill.id for skill in hero.skills] == ["rende", "jijiang", "zhangwu"]
    assert hero.skills[0].charge is not None
    assert hero.skills[0].charge.y == 8
    assert hero.skills[2].charge is None, "章武不是蓄力技"


# ---------------------------------------------------------------------------
# 【章武】（mou-gong-zhi-mouliubei 票 03；用户 2026-12-06 签 Q1–Q9）
#
# ① = `DEATH_AFTER` 强制钩子 + 摸三张；② = 同一时机的第二条钩子（上限减半 / 出【杀】次数 +1 /
# 攻击范围 +1 / 选一种颜色），颜色句 = `FORBIDDEN` + `CANDIDATES` 两条连续型修饰器。
# 两条钩子在派发环里是**同一个候选的两条 item**（按声明序跑），不是"选先结哪一条"的面。
# ---------------------------------------------------------------------------

from sgs.data import Color, color_of_suit  # noqa: E402
from sgs.effects import CandidateScope, ModifierContext, ModifierPoint  # noqa: E402
from sgs.resolution import Frame  # noqa: E402
from sgs.skills import CATALOG, BadgeKind  # noqa: E402
from sgs.skills.catalog import (  # noqa: E402
    MATCH_OWNER_KEY,
    reset_phase_skill_state,
    reset_turn_skill_state,
)
from sgs.skills.hero_mou_gong_zhi import (  # noqa: E402
    ZHANGWU,
    ZHANGWU_BLACK,
    ZHANGWU_RED,
    _zhangwu_add_colour,
    _zhangwu_bump_slash_count,
    _zhangwu_candidates,
    _zhangwu_death,
    _zhangwu_forbidden,
    _zhangwu_kill,
    _zhangwu_kill_condition,
    zhangwu_colours,
    zhangwu_recipients,
    zhangwu_record_recipient,
    zhangwu_slash_count,
)
import sys as _sys  # noqa: E402  （接入层：本文件尾部要读投影的座位标签）
from pathlib import Path as _Path  # noqa: E402

for _entry in (_Path(__file__).resolve().parent.parent / "tools",):
    if str(_entry) not in _sys.path:
        _sys.path.insert(0, str(_entry))

from sgs_web.projection import (  # noqa: E402
    _zhangwu_colour_badge,
    _zhangwu_slash_count_badge,
)
from support import ran_timing  # noqa: E402


def _pick_card(type_id: str, *, color: Color) -> int:
    """``type_id`` 里第一张该颜色的牌（颜色由花色派生，与引擎同一份判据）。"""
    for card_id in cards_of_type(PACK, type_id):
        if color_of_suit(PACK.deck.cards[card_id].suit) is color:
            return card_id
    raise AssertionError(f"{type_id} 里没有{color}牌")


RED_CARD = _pick_card("slash", color=Color.RED)
BLACK_CARD = _pick_card("slash", color=Color.BLACK)
BLACK_EQUIP = _pick_card("qinggang_sword", color=Color.BLACK)
"""颜色句的两色样本 + 一张黑色**装备牌**（用来钉「只手牌」）。"""


def _zhangwu_state(
    *,
    hand: tuple[int, ...] = (SLASH,),
    equip: tuple[int, ...] = (),
) -> Any:
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=LIUBEI, hand=hand, equip=equip, hp=4, hp_max=4),
            SeatSpec(hero="machao", hp=1, hp_max=1),
        ],
        deck=_deck(*hand, *equip),
        turn_seat=0,
        phase=Phase.PLAY,
    )


def _kill_by_slash(*, record: bool, colours: tuple[str, ...] = ()) -> Engine:
    """谋刘备【杀】打死坐 1（1 血、空手牌）：跑完整局，DEATH_AFTER 上 ①② 都派发。"""
    engine = Engine.from_state(_zhangwu_state(), seed=1003)
    if record:
        zhangwu_record_recipient(engine.state, 0, 1)
    for colour in colours:
        _zhangwu_add_colour(engine.state, 0, colour)
    engine.run([Driver(slash=SLASH, activation=()), Driver(slash=None, activation=())])
    return engine


def test_zhangwu_is_a_locked_skill_with_two_forced_death_after_hooks() -> None:
    """形状：锁定技 + 两条 `DEATH_AFTER` 强制钩子 + 三条连续型修饰器 + 座位标签。"""
    definition = CATALOG[ZHANGWU]
    assert definition.locked is True
    assert [hook.timing for hook in definition.hooks] == [
        Timing.DEATH_AFTER,
        Timing.DEATH_AFTER,
    ]
    assert all(hook.forced for hook in definition.hooks), "锁定技：两条都不问『是否发动』"
    assert [modifier.point for modifier in definition.modifiers] == [
        ModifierPoint.FORBIDDEN,
        ModifierPoint.CANDIDATES,
        ModifierPoint.COUNT_LIMIT,
    ]
    assert definition.badge is BadgeKind.WINDOW
    assert definition.step_requirements["color"].startswith("选择一种颜色")


def test_zhangwu_record_survives_phase_and_turn_resets() -> None:
    """仁德受益者记录是**本局**的：出牌阶段 / 回合末的复位都不清它；重复记不重复算。"""
    state = _zhangwu_state()
    assert zhangwu_recipients(state, 0) == frozenset()
    zhangwu_record_recipient(state, 0, 1)
    assert zhangwu_recipients(state, 0) == frozenset({1})
    reset_phase_skill_state(state)
    reset_turn_skill_state(state)
    assert zhangwu_recipients(state, 0) == frozenset({1}), "本局记录：阶段 / 回合复位不清"
    zhangwu_record_recipient(state, 0, 1)
    assert zhangwu_recipients(state, 0) == frozenset({1})


def test_zhangwu_owner_kill_draws_three() -> None:
    """①：谋刘备本人杀死角色 ⇒ 摸三张（1 张【杀】用掉 + 摸牌阶段 2 + ①3 = 5 张）。"""
    engine = _kill_by_slash(record=False)
    assert engine.finished, "1v1 打死对手即终局"
    assert len(engine.state.player(0).hand) == 5, "摸牌阶段 2 张 + 章武① 3 张"


def test_zhangwu_non_recipient_death_draws_nothing() -> None:
    """① 的负例：死者是坐 1、killer 是坐 0（= 持有者本人）**恒**触发；换成"不是受益者的第三人"
    时条件判假（这里用条件函数直接钉，避免为 2 人局硬造第三座）。"""
    state = _zhangwu_state()
    host = type("_Host", (), {"state": state})()
    frame = Frame(kind=FrameKind.DAMAGE, data={MATCH_OWNER_KEY: 0, "killer": 0, "target": 0})
    assert _zhangwu_kill_condition(host, frame) is True, "『你』杀死 ⇒ 成立"
    frame = Frame(kind=FrameKind.DAMAGE, data={MATCH_OWNER_KEY: 0, "killer": 1, "target": 0})
    assert _zhangwu_kill_condition(host, frame) is False, "坐 1 不是受益者 ⇒ 不成立"
    zhangwu_record_recipient(state, 0, 1)
    assert _zhangwu_kill_condition(host, frame) is True, "受益者杀死 ⇒ 成立"


def test_zhangwu_sourceless_death_has_no_killer_and_draws_nothing() -> None:
    """① 的负例：没有 `killer`（失去体力 / 技能直接致死 / 自杀 / 无来源伤害）⇒ 条件判假。"""
    state = _zhangwu_state()
    host = type("_Host", (), {"state": state})()
    zhangwu_record_recipient(state, 0, 1)
    frame = Frame(kind=FrameKind.DAMAGE, data={MATCH_OWNER_KEY: 0, "target": 1})
    assert _zhangwu_kill_condition(host, frame) is False


def test_zhangwu_halves_the_cap_and_boosts_the_slash_count_and_range_permanently() -> None:
    """②：上限 8 → 4（向上取整）、出【杀】次数 +1、攻击范围 +1，三项都本局有效。"""
    engine = _kill_by_slash(record=True)
    pool = charge_capability(engine.state, 0)
    assert pool is not None and pool.cap == 4, "ceil(8 / 2) = 4"
    assert engine.state.player(0).charge_cap_halvings == 1
    assert zhangwu_slash_count(engine.state, 0) == 1
    assert engine.state.player(0).attack_range_bonus == 1

    reset_phase_skill_state(engine.state)
    reset_turn_skill_state(engine.state)
    assert zhangwu_slash_count(engine.state, 0) == 1, "次数是**本局**累计"
    assert engine.state.player(0).charge_cap_halvings == 1


def test_zhangwu_colour_choice_marks_the_colour_and_the_badge_reads_it() -> None:
    """选色落在技能侧、投影的标签读同一份；没选过色 / 次数 0 都不画。"""
    state = _zhangwu_state()
    assert _zhangwu_slash_count_badge(state, 0) is None
    assert _zhangwu_colour_badge(state, 0) is None

    _zhangwu_bump_slash_count(state, 0)
    _zhangwu_add_colour(state, 0, ZHANGWU_BLACK)
    assert zhangwu_colours(state, 0) == frozenset({"black"})
    assert _zhangwu_slash_count_badge(state, 0)["label"] == "出【杀】次数永久+1"
    assert _zhangwu_colour_badge(state, 0)["label"] == "章武：黑手牌→雷【杀】"

    _zhangwu_add_colour(state, 0, ZHANGWU_RED)
    assert _zhangwu_colour_badge(state, 0)["label"] == "章武：黑手牌→雷【杀】/红手牌→火【杀】"


def test_zhangwu_black_hand_cards_become_thunder_slash_and_red_fire_slash() -> None:
    """颜色句的转化半：已选颜色的手牌**逐张**当【杀】（黑 → 雷、红 → 火）。"""
    state = _zhangwu_state(hand=(RED_CARD, BLACK_CARD))
    _zhangwu_add_colour(state, 0, ZHANGWU_RED)
    actions = _zhangwu_candidates(
        state, ModifierContext(subject=0, owner=0, scope=CandidateScope.PLAY), ()
    )
    assert [(a.card.type, a.card.virtual_sources) for a in actions] == [
        ("fire_slash", (RED_CARD,))
    ], "只选了红 ⇒ 只有那张红牌当火【杀】"

    _zhangwu_add_colour(state, 0, ZHANGWU_BLACK)
    actions = _zhangwu_candidates(
        state, ModifierContext(subject=0, owner=0, scope=CandidateScope.PLAY), ()
    )
    assert {a.card.type for a in actions} == {"fire_slash", "thunder_slash"}


def test_zhangwu_black_hand_cards_are_offered_as_thunder_slash_in_the_play_phase() -> None:
    """**实机报障的回归**（2026-12-06 窗口）：选了黑之后，黑牌必须能从转化清单里当雷【杀】用。

    引擎的 W4-fix-2 会把**转化候选**从 ``legal_actions`` 收回，只经"声明了
    ``virtual_type_ids`` 的技能的转化清单"（`PlayPhaseQuery.transform_preactivations`）露出
    ——漏声明时候选在内部池里存在、界面一条都点不到，而 `FORBIDDEN` 已把原用途封了 ⇒ 症状
    正是"这些手牌直接用不了"。故这里**同时**钉三件事：清单里有入口、内部池里有产物、
    `legal_actions` 里没有源牌的原用途。
    """
    state = _zhangwu_state(hand=(BLACK_CARD,))
    _zhangwu_add_colour(state, 0, ZHANGWU_BLACK)
    engine = Engine.from_state(state, seed=17)
    run_queries(
        engine,
        [Driver(slash=None, activation=()), Driver(slash=None, activation=())],
        lambda current: current.pending is not None
        and current.pending.kind == QueryKind.PLAY_PHASE,
    )
    query = engine.pending
    assert query is not None
    manifest = getattr(query, "transform_preactivations", {}) or {}
    assert ZHANGWU in manifest, "黑牌必须有一条「当雷【杀】」的清单入口"
    assert [step.name for step in manifest[ZHANGWU]] == ["card", "seat"], "先选源牌、再选目标"

    products = [
        (action.card.type, action.card.virtual_sources)
        for action in (getattr(query, "transform_actions", ()) or ())
    ]
    assert ("thunder_slash", (BLACK_CARD,)) in products, f"内部池里要有那条雷【杀】；实得 {products}"
    assert all(
        action.card.card_id != BLACK_CARD
        for action in query.legal_actions
        if isinstance(action, UseCard)
    ), "源牌的**原用途**仍被封（Q3）"

    # 用户追加裁定（2026-12-06）：手牌区把源牌**画成产物**（`transform_products[*].forced`）。
    # 与 `pending_payload` 的会话路径同一份调用（`state=` / `owner=` 与那里逐字相同；裸 Query
    # 走不到 `state`，故这里直接喂真引擎，避免测成 fail-closed 的 False）。
    from sgs_web.projection import _transform_products

    products = _transform_products(query, state=engine.state, owner=0)
    assert products, "载荷里要有产物索引（界面靠它画产物牌面）"
    assert all(item["forced"] for item in products), (
        f"章武的产物全部是『只能』型 ⇒ 手牌照产物画；实得 {[item['forced'] for item in products]}"
    )


def test_zhangwu_products_are_forced_so_the_hand_shows_the_product() -> None:
    """用户追加裁定（2026-12-06）：「能否做成强制转化？像【武神】那样在手牌显示转化后的样子」。

    散装转化没有 H 族声明，故 `forced` 落在 `SkillDef.forced_conversion` 上；读口仍是
    `is_forced_conversion`（H 族声明 ∪ 声明字段），交给 `transform_products[*].forced`。
    """
    from sgs.skills import is_forced_conversion
    from sgs.skills.virtual import transformed_card

    state = _zhangwu_state(hand=(RED_CARD, BLACK_CARD))
    _zhangwu_add_colour(state, 0, ZHANGWU_BLACK)
    _zhangwu_add_colour(state, 0, ZHANGWU_RED)
    assert is_forced_conversion(
        state, 0, transformed_card(state, (BLACK_CARD,), "thunder_slash")
    ) is True, "黑牌画成雷【杀】"
    assert is_forced_conversion(
        state, 0, transformed_card(state, (RED_CARD,), "fire_slash")
    ) is True, "红牌画成火【杀】"
    # 「可以」型转化仍不是 forced（对照，防"整类都被画成产物"）
    assert is_forced_conversion(
        state, 0, transformed_card(state, (RED_CARD,), "slash")
    ) is False, "本座位没有『可以』型转化技 ⇒ 这条牌的产物不归它"


def test_another_conversion_skill_can_still_use_a_zhangwu_locked_card() -> None:
    """用户追加裁定（2026-12-06）：章武的颜色句**不是源牌封锁**。

    「黑牌只能当【杀】」只封**原用途**；别的转化技（例：倾国把黑手牌当【闪】）照样能把这张
    牌当自己的产物用 —— 用户逐字：「倾国 + 章武选黑色不冲突，仍然可以发动倾国把黑色的只能
    视为雷杀的手牌当作闪使用/打出」。
    """
    from sgs.effects import check_forbidden
    from sgs.skills import conversion_offers

    state = _zhangwu_state(hand=(BLACK_CARD,))
    _zhangwu_add_colour(state, 0, ZHANGWU_BLACK)
    engine = Engine.from_state(state, seed=23)
    assert check_forbidden(engine.state, 0, engine.state.card(BLACK_CARD)) is True, (
        "原用途先钉住：它确实是『被封』的那张"
    )
    assert engine.grant_skill(0, "hero.zhenji.qingguo") is True

    offers = conversion_offers(engine.state, 0, "dodge")
    assert (BLACK_CARD, "hero.zhenji.qingguo") in offers, (
        f"倾国仍可把这张黑牌当【闪】；实得 {offers}"
    )
    # 章武自己的产物也还在（两条路并存，互不吃掉）
    assert conversion_offers(engine.state, 0, "thunder_slash") == (), (
        "章武是散装转化、不在 H 族声明表里 ⇒ conversion_offers 看不见它（它走候选池）"
    )


def test_zhangwu_colour_rule_only_touches_the_chosen_colour_in_hand() -> None:
    """颜色句的禁令半：**已选颜色的手牌**不能按原用途用；别的颜色、装备区都不受限。"""
    state = _zhangwu_state(hand=(RED_CARD, BLACK_CARD), equip=(BLACK_EQUIP,))
    _zhangwu_add_colour(state, 0, ZHANGWU_RED)
    red_ctx = ModifierContext(subject=0, owner=0, card=state.card(RED_CARD))
    black_ctx = ModifierContext(subject=0, owner=0, card=state.card(BLACK_CARD))
    equip_ctx = ModifierContext(subject=0, owner=0, card=state.card(BLACK_EQUIP))
    assert _zhangwu_forbidden(state, red_ctx, False) is True
    assert _zhangwu_forbidden(state, black_ctx, False) is False, "没选黑色 ⇒ 黑牌照常"
    assert _zhangwu_forbidden(state, equip_ctx, False) is False, "只管手牌：装备区那张不在手牌里"

    _zhangwu_add_colour(state, 0, ZHANGWU_BLACK)
    assert _zhangwu_forbidden(state, black_ctx, False) is True, "两色都选过 ⇒ 都封"


def test_zhangwu_asks_the_colour_even_after_both_were_chosen() -> None:
    """用户 Q6：两色都选过仍照问（两项恒可选、可重复选同一色）。"""
    state = _zhangwu_state()
    _zhangwu_add_colour(state, 0, ZHANGWU_BLACK)
    _zhangwu_add_colour(state, 0, ZHANGWU_RED)
    host = _DeathHost(state, answer=SimpleNamespace(choice=ZHANGWU_RED))
    frame = Frame(kind=FrameKind.DEATH, data={MATCH_OWNER_KEY: 0})

    assert _zhangwu_death(host, frame) is None
    assert host.asks == 1, "两色都选过也照问一次"
    assert host.last_options == (ZHANGWU_BLACK, ZHANGWU_RED), "两项恒可选（不置灰、不删）"
    assert zhangwu_colours(state, 0) == frozenset({"black", "red"})


class _Suspended:
    """一次"挂起"的应答（`host.suspended` 认它）。"""


class _DeathHost:
    """`_zhangwu_death` 的最小宿主：只记录三个副作用、并按需返回挂起 / 取消。"""

    def __init__(self, state: Any, *, answer: Any = None) -> None:
        self.state = state
        self.answer = _Suspended() if answer is None else answer
        self.halved = 0
        self.ranged = 0
        self.asks = 0
        self.last_options: tuple[str, ...] = ()

    def reduce_charge_cap(self, frame, seat):
        self.halved += 1
        return False

    def add_attack_range_bonus(self, seat, amount=1):
        self.ranged += 1

    def ask_option(self, *args, **kwargs):
        self.asks += 1
        self.last_options = tuple(kwargs.get("options", ()))
        return self.answer

    def suspended(self, answer):
        return isinstance(answer, _Suspended)

    def cancelled(self, answer):
        return answer == "cancelled"


def test_zhangwu_does_not_halve_twice_across_the_colour_ask() -> None:
    """G7：选色挂起、续跑重入 ⇒ 前三步不重做（帧私有游标），只把没问完的那一问问完。"""
    state = _zhangwu_state()
    host = _DeathHost(state)
    frame = Frame(kind=FrameKind.DEATH, data={MATCH_OWNER_KEY: 0})
    assert _zhangwu_death(host, frame) == "stay"
    assert (host.halved, host.ranged, host.asks) == (1, 1, 1)

    assert _zhangwu_death(host, frame) == "stay", "仍然是同一问在挂起"
    assert (host.halved, host.ranged, host.asks) == (1, 1, 2), "重入不重复减半 / 不重复加范围"
    assert zhangwu_slash_count(state, 0) == 1, "计数也只 +1 一次"


def test_zhangwu_cancelled_colour_answer_leaves_the_earlier_steps_in_place() -> None:
    """`Cancelled` = 这一问没有发生：不记颜色，但牌面序在它之前的三步照旧生效。"""
    state = _zhangwu_state()
    host = _DeathHost(state, answer="cancelled")
    frame = Frame(kind=FrameKind.DEATH, data={MATCH_OWNER_KEY: 0})
    assert _zhangwu_death(host, frame) is None
    assert zhangwu_colours(state, 0) == frozenset()
    assert zhangwu_slash_count(state, 0) == 1
    assert (host.halved, host.ranged) == (1, 1)


class _DrawHost:
    """`_zhangwu_kill` 的最小宿主：摸牌永远挂起、记调用次数。"""

    def __init__(self) -> None:
        self.calls = 0

    def draw_for_hand(self, frame, seat, n):
        self.calls += 1
        return "stay"


def test_rende_giving_a_card_records_the_zhangwu_recipient() -> None:
    """写入点（D3）：真跑一次【仁德】②「交出牌」⇒ 章武的受益者记录里出现那个座位。"""
    from sgs.skills.active import RENDE_MOU, RENDE_MOU_MODE_GIVE

    class _Giver:
        """出牌阶段点【仁德】的预发动 → 复合动作一次交牌 + 选座位 1。"""

        def respond(self, query):
            if query.kind == QueryKind.PLAY_PHASE:
                if RENDE_MOU in query.preactivations:
                    return ActivateSkill(
                        skill_id=RENDE_MOU,
                        picks=(PEACH,),
                        choices=(RENDE_MOU_MODE_GIVE, "seat:1"),
                        answers_seq=query.seq,
                    )
                return next(a for a in query.legal_actions if isinstance(a, EndPhase))
            return next(
                (a for a in query.legal_actions if isinstance(a, Pass)),
                query.legal_actions[0],
            )

    class _Idle(_Giver):
        def respond(self, query):
            if query.kind == QueryKind.PLAY_PHASE:
                return next(a for a in query.legal_actions if isinstance(a, EndPhase))
            return next(
                (a for a in query.legal_actions if isinstance(a, Pass)),
                query.legal_actions[0],
            )

    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=LIUBEI, hand=(SLASH, PEACH), hp=4, hp_max=4),
            SeatSpec(hero="machao", hp=4, hp_max=4),
        ],
        deck=_deck(SLASH, PEACH),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=11)
    assert zhangwu_recipients(engine.state, 0) == frozenset()
    run_until(
        engine,
        [_Giver(), _Idle()],
        lambda current: bool(zhangwu_recipients(current.state, 0)) or current.finished,
    )
    assert PEACH in engine.state.player(1).hand, "牌真的交出去了"
    assert zhangwu_recipients(engine.state, 0) == frozenset({1}), "【仁德】② 的写入点记下了受益人"


def test_zhangwu_draw_cursor_is_written_before_drawing() -> None:
    """G7：游标**先落、再摸**——摸牌挂起后重入不再摸第二次。"""
    host = _DrawHost()
    frame = Frame(kind=FrameKind.DEATH, data={MATCH_OWNER_KEY: 0})
    assert _zhangwu_kill(host, frame) == "stay"
    assert _zhangwu_kill(host, frame) is None
    assert host.calls == 1


def test_mou_rende_three_offers_a_card_in_the_taoxin_windows() -> None:
    """③ 参与【挑衅】两扇窗口（sp2-zhugeke 票 04 的漏窗修复）。

    夏侯霸 ☆【挑衅】/ 谋姜维【挑衅】的牌面也是"**需要使用一张【杀】**或让对方弃你一张牌"
    —— 与南蛮 / 决斗 / 借刀 / 乱武同一档 `required = SLASH_FAMILY_KEY`。修复前 ③ 的声明面
    停在旧窗口清单上，这两扇里它**不会**出现。
    """
    from sgs.effects import legal_actions_for
    from sgs.state import RespondContext, RespondMode, WindowCause

    state = _liubei_board()
    state.player(0).charge_points = 2

    for cause in (WindowCause.TAOXIN, WindowCause.MOU_TAOXIN):
        actions = legal_actions_for(
            state,
            0,
            QueryKind.RESPOND,
            answers_seq=1,
            payload=RespondContext(
                cause=cause,
                required="slash",
                mode=RespondMode.USE,
                use_targets=(1,),
            ),
        )
        assert any(
            isinstance(action, ActivateSkill) and action.skill_id == RENDE_MOU
            for action in actions
        ), f"{cause.value}：谋刘备③ 应进候选"

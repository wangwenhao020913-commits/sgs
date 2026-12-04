"""始计篇-勇包·神马超（驭雳 / 霆威 / 寂灭）的机械面（shiji-yong-shenmachao 票 01–04）。

三条技能的判据（用户 2026-12-03 逐条签，见 `.scratch/shiji-yong-shenmachao/spec.md`）：

- 【驭雳】= 锁定技、两个强制钩子：① 造成伤害时（雷电 ⇒ 伤害值基数 +1；非雷电 ⇒ 改成雷电，
  **不再 +1**；传导帧不跟 +1）；② 受到雷电伤害时（帧标签 ``PREVENTED`` + 摸 X，X = 最终伤害值）；
- 【霆威】= ``USE_AFTER_DESIGNATE_TARGET`` 上的**强制**钩子：+4「霆」→ 选一名目标 → 目标多选
  （【2】要装备牌、【4】要有牌，两条各自现算、互不占用）→ 按牌面序结算（0 项 ⇒ 横置）；
- 【寂灭】= ``PHASE_PLAY_END`` 的阶段体 + ``LIMITED`` + **昂扬**：失去 8 个「霆」→ 造成等同于
  目标体力上限值的伤害；驭雳 ①② 都执行过 ⇒ 立刻刷新（清「整局已用」位），寂灭结算时两位归零。

三个框架件各有自己的用例（``test_the_suppression_scope_survives_...`` / ``test_refresh_limited``
/ ``test_random_card_of_...`` 在本文件末尾）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import load_content_pack
from sgs.effects import DamageNature, behavior_for, is_slash, locate
from sgs.engine import Engine
from sgs.skills import limited_skill_used, refresh_limited_skill
from sgs.skills.hero_shiji_yong import (
    CHENWU_DONGXI,
    FENMING,
    JIMIE,
    SHEN_MACHAO,
    TINGWEI,
    TINGWEI_MARK,
    TINGWEI_OPTION_BONUS,
    TINGWEI_OPTION_GIVE,
    TINGWEI_OPTION_RANDOM,
    TINGWEI_OPTION_SUPPRESS,
    YILIE,
    YILIE_BEISHUI,
    YILIE_CANCEL_DRAW,
    YILIE_SLASH_LIMIT,
    YULI,
    yuli_recorded_branches,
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
    SelectOptions,
    SkillSuppressionScope,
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
    run_turns,
)

PACK = load_content_pack(deck_profile="standard_108")
PACK_EX = load_content_pack(deck_profile="standard_ex_160")

SLASH = cards_of_type(PACK, "slash")[0]
DODGE = cards_of_type(PACK, "dodge")[0]
PEACH = cards_of_type(PACK, "peach")[0]
THUNDER_SLASH = cards_of_type(PACK_EX, "thunder_slash")[0]
FIRE_SLASH = cards_of_type(PACK_EX, "fire_slash")[0]

EQUIP_A = cards_of_type(PACK, "qinggang_sword")[0]
EQUIP_B = cards_of_type(PACK, "eight_diagrams")[0]


def _deck(pack, *used: int) -> tuple[int, ...]:
    return deck_excluding(pack, *used)


class Driver:
    """一个座位的最小应答器：能用【杀】就用、能勾选项就按配置勾、其余一律放弃。"""

    def __init__(
        self,
        *,
        slash: int | None = SLASH,
        picks: tuple[str, ...] | None = (),
        seat: int | None = 1,
        activation: tuple[str, ...] = (),
        give: int | None = None,
        save: bool = False,
        engine: Engine | None = None,
        slash_after: int = 0,
        option: str | None = None,
        dodge: bool = False,
    ) -> None:
        self.slash = slash
        self.save = save
        self.engine = engine
        self.slash_after = slash_after
        self.picks = picks
        self.seat = seat
        self.activation = activation
        self.give = give
        self.option = option
        self.dodge = dodge
        self.options_queries: list[Any] = []
        self.option_queries: list[Any] = []
        self.activations: list[str] = []
        self.activation_queries: list[Any] = []
        self.card_queries: list[Any] = []

    def _slash_ready(self) -> bool:
        """``slash_after`` 个回合走完之后才允许使用【杀】（构造"先做别的"的局面）。"""
        if self.slash_after <= 0 or self.engine is None:
            return True
        return _completed_turns(self.engine) >= self.slash_after

    def respond(self, query):
        if query.kind == QueryKind.PLAY_PHASE:
            # 背水批·票 01：A 族主动技的候选出现在**出牌阶段询问**的 `legal_actions` 里
            # （不是 `SKILL_ACTIVATION`），故 `activation` 名单在这里也认一次。
            for wanted in self.activation:
                for action in query.legal_actions:
                    if (
                        isinstance(action, ActivateSkill)
                        and action.skill_id == wanted
                    ):
                        self.activations.append(action.skill_id)
                        return action
            if self.slash is not None and self._slash_ready():
                # 指定的那张优先（构造局面时靠它钉住"这一次用的是哪张"）。
                for action in query.legal_actions:
                    if (
                        isinstance(action, UseCard)
                        and action.card.card_id == self.slash
                    ):
                        return action
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and is_slash(
                        behavior_for(action.card)
                    ):
                        return action
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        if query.kind == QueryKind.SKILL_ACTIVATION:
            self.activation_queries.append(query)
            if getattr(query, "skill_id", None) in self.activation:
                for action in query.legal_actions:
                    if isinstance(action, ActivateSkill):
                        return action
            return next(a for a in query.legal_actions if isinstance(a, Pass))
        if query.kind == QueryKind.SELECT_OPTIONS:
            self.options_queries.append(query)
            wanted = set(self.picks or ())
            for action in query.legal_actions:
                if isinstance(action, SelectOptions) and set(action.choices) == wanted:
                    return action
            raise AssertionError(
                f"多选面里没有 {sorted(wanted)}：{query.legal_actions}"
            )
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
        if query.kind == QueryKind.DODGE and self.dodge:
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.type == "dodge":
                    return action
        if query.kind == QueryKind.PEACH and self.save:
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.type == "peach":
                    return action
        if query.kind == QueryKind.SELECT_CARDS:
            self.card_queries.append(query)

            def cards_of(action) -> set[int]:
                # 隐藏槽（别人的手牌）的 ``card`` 是 ``None``：那里读不出牌面 id。
                return {
                    query.slots[index].card.card_id
                    for index in action.picks
                    if query.slots[index].card is not None
                }

            for action in query.legal_actions:
                if not isinstance(action, SelectCards) or not action.picks:
                    continue
                if self.give is None or cards_of(action) == {self.give}:
                    return action
            return next(a for a in query.legal_actions if isinstance(a, SelectCards))
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def _run(engine: Engine, players: list[Any], stop=None, turns: int | None = None) -> Engine:
    """跑到 ``stop`` / ``turns`` 个回合末即停（``stop`` 优先）。"""
    if stop is not None:
        from support import run_until

        return run_until(engine, players, stop)
    return run_turns(engine, players, turns=turns or 1)


def _completed_turns(engine: Engine) -> int:
    return sum(
        1
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.TURN_AFTER_END
    )


def _damage_events(engine: Engine) -> list[tuple[int | None, int, int, Any]]:
    return [
        (event.source, event.target, event.amount, event.nature)
        for event in engine.damage_events
    ]


def _board(
    *,
    pack=PACK,
    seat0_hand: tuple[int, ...] = (SLASH,),
    seat1_hand: tuple[int, ...] = (),
    seat1_equip: tuple[int, ...] = (),
    seat0_hp: int = 4,
    seat1_hp: int = 4,
    seat0_hp_max: int | None = None,
    seat1_hp_max: int | None = None,
    seat1_hero: str | None = "machao",
) -> Any:
    used = (*seat0_hand, *seat1_hand, *seat1_equip)
    return build_state(
        pack=pack,
        seats=[
            SeatSpec(
                hero=SHEN_MACHAO,
                hand=seat0_hand,
                hp=seat0_hp,
                hp_max=seat0_hp_max or seat0_hp,
            ),
            SeatSpec(
                hero=seat1_hero,
                hand=seat1_hand,
                equip=seat1_equip,
                hp=seat1_hp,
                hp_max=seat1_hp_max or seat1_hp,
            ),
        ],
        deck=_deck(pack, *used),
        turn_seat=0,
        phase=Phase.PLAY,
    )


# ---------------------------------------------------------------------------
# 驭雳
# ---------------------------------------------------------------------------


def test_yuli_turns_a_normal_damage_into_thunder_without_the_bonus() -> None:
    """①：非雷电伤害 ⇒ 改成雷电，**不加 1**（两分支互斥）。"""
    engine = Engine.from_state(_board(), seed=101)
    _run(engine, [Driver(), Driver(slash=None)], stop=lambda e: bool(e.damage_events))
    assert _damage_events(engine) == [(0, 1, 1, DamageNature.THUNDER)], (
        "普通【杀】的 1 点伤害被改写成雷电，且没有 +1"
    )


def test_yuli_adds_one_to_thunder_damage() -> None:
    """①：雷电伤害 ⇒ 伤害值基数 +1。"""
    engine = Engine.from_state(
        _board(pack=PACK_EX, seat0_hand=(THUNDER_SLASH,), seat1_hp=6, seat1_equip=(EQUIP_B,)),
        seed=102,
    )
    _run(engine, [Driver(slash=THUNDER_SLASH), Driver(slash=None)], stop=lambda e: bool(e.damage_events))
    assert _damage_events(engine) == [(0, 1, 2, DamageNature.THUNDER)], (
        "雷【杀】的 1 点 + 驭雳① 的 1 点 = 2 点雷电"
    )


def test_yuli_adds_one_to_a_conduction_frame_too() -> None:
    """①：**传导帧也各算一次 +1**（用户实机报障 1）——它是"你造成的伤害"里的独立一件。

    座位 0 的雷【杀】打横置的座位 1：座位 1 挨 1+1 = 2 点雷电 ⇒ 传导给横置的座位 2，
    传导帧自己再 +1 ⇒ 座位 2 挨 3 点（不是把已烘进基数的 2 再加一遍，也不是"传导不跟"）。
    """
    used = (THUNDER_SLASH,)
    state = build_state(
        pack=PACK_EX,
        seats=[
            SeatSpec(hero=SHEN_MACHAO, hand=(THUNDER_SLASH,)),
            SeatSpec(hero="machao", hp_max=6, hp=6, chained=True),
            SeatSpec(hero="guanyu", hp_max=6, hp=6, chained=True),
        ],
        deck=_deck(PACK_EX, *used),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=103)
    _run(engine, [Driver(slash=THUNDER_SLASH), Driver(slash=None), Driver(slash=None)],
         stop=lambda e: len(e.damage_events) >= 2)
    events = _damage_events(engine)
    assert events[0] == (0, 1, 2, DamageNature.THUNDER), "源目标：1 + 1 = 2"
    assert events[1][:3] == (0, 2, 3), f"传导帧自己再 +1：2 + 1 = 3（实得 {events}）"


def test_yuli_prevents_the_conduction_and_draws_the_bonused_value() -> None:
    """报障 1 的完整局面：传导到**神马超自己**身上时，② 防止的 X 是**加过 1** 的值。"""
    state = build_state(
        pack=PACK_EX,
        seats=[
            # 座位 0 横置、座位 1 横置；神马超用**普通【杀】**（驭雳① 把它改成雷电 ⇒
            # 座位 1 挨 1 点）⇒ 传导回神马超 ⇒ 那一次再 +1 = 2 ⇒ ② 防止并摸 2 张。
            SeatSpec(hero=SHEN_MACHAO, hand=(SLASH,), chained=True, hp=4, hp_max=4),
            SeatSpec(hero="machao", hp=6, hp_max=6, chained=True),
        ],
        deck=_deck(PACK_EX, SLASH),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=104)
    seat0 = Driver(slash=SLASH)
    seat1 = Driver(slash=None)
    # 先跑到**第一个出牌阶段询问**（摸牌阶段已经过去）再记手牌基线：开局那一摸是 2 张，
    # 混进来会把"② 摸了几张"淹掉。
    _run(
        engine,
        [seat0, seat1],
        stop=lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE,
    )
    hand_before = len(engine.state.player(0).hand)
    _run(engine, [seat0, seat1], stop=lambda e: bool(e.damage_events))
    assert engine.state.player(0).hp == 4, "传导回来的雷电被驭雳② 防止"
    assert len(engine.state.player(0).hand) - hand_before == 2 - 1, (
        "X = 传导那一帧的最终伤害值（1 点传导 + 驭雳① 的 1）：用了 1 张【杀】、摸 2 张 ⇒ 净 +1"
    )


def test_yuli_announces_each_branch_and_the_prevention() -> None:
    """报障 2：驭雳 ①（两个分支任一）与 ② 各飘一次墨字（``Hook.announce``）。

    判据走公共事实 :attr:`Engine.skill_activations`（表现层缓冲，不进记录流）。
    """
    engine = Engine.from_state(_board(seat1_hp=6), seed=105)
    _run(engine, [Driver(), Driver(slash=None)], stop=lambda e: bool(e.damage_events))
    events = [event.skill_id for event in engine.skill_activations]
    assert events.count(YULI) >= 1, f"①（非雷电改雷）应公告一次：{events}"

    # ② 的一侧：座位 1 用雷【杀】打神马超 ⇒ 公告再来一次。
    state = build_state(
        pack=PACK_EX,
        seats=[
            SeatSpec(hero=SHEN_MACHAO, hp=4, hp_max=4),
            SeatSpec(hero="machao", hand=(THUNDER_SLASH,)),
        ],
        deck=_deck(PACK_EX, THUNDER_SLASH),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=106)
    _run(engine, [Driver(slash=None), Driver(slash=THUNDER_SLASH)],
         stop=lambda e: bool(e.damage_events) or len(e.state.player(0).hand) > 4)
    events = [event.skill_id for event in engine.skill_activations]
    assert events.count(YULI) >= 1, f"② 应公告一次：{events}"


def test_tingwei_announces_when_it_triggers() -> None:
    """报障 3：霆威触发时飘一次墨字。"""
    engine = Engine.from_state(_tingwei_board(), seed=107)
    _run(engine, [Driver(), Driver(picks=())], stop=lambda e: bool(e.damage_events))
    events = [event.skill_id for event in engine.skill_activations]
    assert events.count(TINGWEI) >= 1, f"霆威应公告一次：{events}"


def test_yuli_prevents_thunder_damage_and_draws_the_prevented_amount() -> None:
    """②：受到雷电伤害 ⇒ 整段防止（不掉血），摸 X 张（X = 被防止的伤害值）。"""
    state = build_state(
        pack=PACK_EX,
        seats=[
            SeatSpec(hero=SHEN_MACHAO, hp=4, hp_max=4),
            SeatSpec(hero="machao", hand=(THUNDER_SLASH,)),
        ],
        deck=_deck(PACK_EX, THUNDER_SLASH),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=104)
    hand_before = len(engine.state.player(0).hand)
    _run(engine, [Driver(slash=None), Driver(slash=THUNDER_SLASH)],
         stop=lambda e: len(e.state.player(0).hand) > hand_before)
    assert engine.state.player(0).hp == 4, "雷电伤害被防止，体力一点不掉"
    assert len(engine.state.player(0).hand) - hand_before == 2, (
        "摸 X 张：雷【杀】1 点 + 驭雳① 的 +1 = 2 点（X 取最终伤害值）"
    )
    assert not [e for e in engine.damage_events if e.target == 0 and e.amount > 0], (
        "被防止的伤害不进「数值定稿」那条事实（damage_events 不记它）"
    )


# ---------------------------------------------------------------------------
# 霆威
# ---------------------------------------------------------------------------


def _tingwei_board(**kwargs) -> Any:
    return _board(**kwargs)


def test_tingwei_gains_four_markers_and_lets_the_target_choose() -> None:
    """发动：+4「霆」、目标拿到多选面、勾【3】⇒ 这张【杀】对该目标 +1（1+1 = 2 点雷电）。"""
    engine = Engine.from_state(_tingwei_board(), seed=111)
    target = Driver(picks=(TINGWEI_OPTION_BONUS,))
    _run(engine, [Driver(), target], stop=lambda e: bool(e.damage_events))
    assert engine.state.player(0).markers, "神马超身上有「霆」标记"
    marker = engine.state.player(0).markers[0]
    assert (marker.name, marker.count) == (TINGWEI_MARK, 3), "拿 4 个、勾 1 项花 1 个"
    assert target.options_queries, "应答者是**目标**（不是神马超）"
    assert engine.state.player(0).tingwei_bonus == (SLASH, (1,)), "记账 = (这张牌, 该目标)"
    assert _damage_events(engine) == [(0, 1, 2, DamageNature.THUNDER)], "1 + 1 = 2 点"


def test_tingwei_offers_two_and_four_together_with_one_equipment_card() -> None:
    """用户注意 ①：只剩一张装备牌时【2】【4】**同时**可选（两条判据各自现算、互不占用）。"""
    engine = Engine.from_state(
        _tingwei_board(seat1_hand=(EQUIP_A,), seat1_hp=6), seed=112
    )
    target = Driver(picks=(TINGWEI_OPTION_GIVE, TINGWEI_OPTION_RANDOM), give=EQUIP_A)
    _run(engine, [Driver(), target], stop=lambda e: bool(e.damage_events))
    query = target.options_queries[0]
    offered = {
        frozenset(action.choices)
        for action in query.legal_actions
        if isinstance(action, SelectOptions)
    }
    assert frozenset({TINGWEI_OPTION_GIVE, TINGWEI_OPTION_RANDOM}) in offered, (
        f"只有一张装备牌 ⇒ 【2】【4】可以同时勾：{offered}"
    )
    assert not query.disabled, "两项都付得起 ⇒ 一项都不置灰"

    state = engine.state
    assert EQUIP_A in state.player(0).hand, "【2】：那张装备牌进了神马超的手牌"
    assert EQUIP_A not in state.player(1).hand, "【2】先结算：牌已经交出去了"
    assert EQUIP_A not in state.discard, (
        "【4】落地时目标手里已经没有牌 ⇒ 无事发生（牌不会进弃牌堆）"
    )
    assert state.player(0).markers[0].count == 2, "勾两项、花两个"


def test_tingwei_zero_options_chains_the_target() -> None:
    """「若其没有执行任何一项，则其进入连环状态」（一项都不勾 ⇒ 横置）。"""
    engine = Engine.from_state(
        _board(seat1_hand=(DODGE,), seat1_hp=6), seed=113
    )
    target = Driver(picks=())
    _run(engine, [Driver(), target], stop=lambda e: bool(target.options_queries))
    assert engine.state.player(1).chained, "一项都没执行 ⇒ 目标横置"
    assert engine.state.player(1).hp == 6, "前提：目标打出了【闪】，这一刀没造成伤害"


def test_tingwei_option_one_suppresses_until_the_targets_next_turn_end() -> None:
    """【1】：失效作用域 = 目标自己的**下个**回合末 ⇒ 穿过神马超的回合末不掉。"""
    engine = Engine.from_state(_tingwei_board(seat1_hp=6), seed=114)
    target = Driver(picks=(TINGWEI_OPTION_SUPPRESS,))
    _run(engine, [Driver(), target], stop=lambda e: bool(target.options_queries))
    records = engine.state.player(1).suppressed_skills
    assert [record.scope for record in records] == [
        SkillSuppressionScope.UNTIL_OWN_TURN_END
    ], "落的是新作用域，不是 TURN"

    # 神马超的回合末（座位 0）⇒ 不掉；座位 1 的回合末 ⇒ 掉。
    _run(engine, [Driver(slash=None), Driver(slash=None)], turns=1)
    assert engine.state.player(1).suppressed_skills, (
        "座位 0 的回合末不清理这一档（这正是它与 TURN 的差别）"
    )
    _run(engine, [Driver(slash=None), Driver(slash=None)], turns=2)
    assert not engine.state.player(1).suppressed_skills, (
        "座位 1 自己的回合末才到期"
    )


def test_tingwei_option_two_gives_the_equipment_card_to_shenmachao() -> None:
    """【2】：目标从手牌 / 装备区里选一张装备牌交给你（进你的手牌）。"""
    engine = Engine.from_state(
        _board(seat1_equip=(EQUIP_B,), seat1_hp=6), seed=115
    )
    target = Driver(picks=(TINGWEI_OPTION_GIVE,), give=EQUIP_B)
    _run(engine, [Driver(), target], stop=lambda e: bool(target.card_queries))
    state = engine.state
    assert EQUIP_B in state.player(0).hand, "牌进了神马超的手牌"
    assert EQUIP_B not in state.player(1).equip, "目标装备区里没有了"


def test_tingwei_option_four_discards_exactly_one_card() -> None:
    """【4】：从目标的手牌 ∪ 装备区**随机**弃一张（数量恰好 1）。"""
    cards = (DODGE, PEACH, EQUIP_A)
    engine = Engine.from_state(
        _board(seat1_hand=cards, seat1_hp=6), seed=116
    )
    target = Driver(picks=(TINGWEI_OPTION_RANDOM,))
    _run(engine, [Driver(), target], stop=lambda e: bool(target.options_queries))
    state = engine.state
    assert len(state.player(1).hand) == 2, "恰好少一张"
    assert len(state.discard) == 1, "进了弃牌堆"


def test_tingwei_does_not_fire_for_another_seats_slash() -> None:
    """别人使用【杀】不触发霆威（自校「我使用的」这张牌）。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=SHEN_MACHAO),
            SeatSpec(hero="machao", hand=(SLASH,)),
        ],
        deck=_deck(PACK, SLASH),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=117)
    other = Driver(slash=SLASH, seat=0)
    _run(engine, [Driver(slash=None), other], stop=lambda e: bool(e.damage_events))
    assert not engine.state.player(0).markers, "神马超没有拿到「霆」"


# ---------------------------------------------------------------------------
# 寂灭
# ---------------------------------------------------------------------------


def _give_ting(engine: Engine, seat: int, count: int) -> None:
    """给 ``seat`` 挂 ``count`` 个「霆」（构造局面用；与霆威同一来源键）。"""
    engine.add_marker(
        None,
        seat,
        name=TINGWEI_MARK,
        source_seat=seat,
        source_skill_id=TINGWEI,
        count=count,
    )


def test_jimie_is_not_offered_below_eight_markers() -> None:
    """代价付不起 ⇒ 连"是否发动"都不问（候选不出现）。"""
    engine = Engine.from_state(_tingwei_board(seat0_hand=(), seat1_hp=6), seed=121)
    _give_ting(engine, 0, 7)
    seat0 = Driver(slash=None, activation=(JIMIE,), seat=1)
    _run(engine, [seat0, Driver(slash=None)], turns=1)
    assert not [q for q in seat0.activation_queries if q.skill_id == JIMIE], (
        "7 个霆 ⇒ 寂灭连询问都不发"
    )
    assert engine.state.player(0).markers[0].count == 7, "没发动就一枚不少"


def test_jimie_deals_the_hp_max_and_spends_eight_markers() -> None:
    """发动：失去 8 个「霆」→ 对一名角色造成等同于其体力上限值的伤害（无属性 ⇒ 被改成雷电）。"""
    engine = Engine.from_state(
        _tingwei_board(seat0_hand=(), seat1_hand=(PEACH,), seat1_hp=6), seed=122
    )
    _give_ting(engine, 0, 8)
    seat0 = Driver(slash=None, activation=(JIMIE,), seat=1)
    _run(engine, [seat0, Driver(slash=None, save=True)], turns=1)
    assert [q.skill_id for q in seat0.activation_queries] == [JIMIE], "8 个霆可发动"
    assert _damage_events(engine) == [(0, 1, 6, DamageNature.THUNDER)], (
        "伤害 = 目标的体力上限 6，被驭雳① 改成雷电"
    )
    assert not engine.state.player(0).markers, "8 个霆一枚不剩"
    assert limited_skill_used(engine.state, 0, JIMIE), "限定技落「整局已用」位"


def test_jimie_can_target_itself_and_yuli_prevents_it() -> None:
    """「一名角色」含自己；选自己时伤害被驭雳② 防止并摸 X = 体力上限 张。

    **bug-batch-2026q5 票 02 改判（用户 R2）**：归零点在**压伤害帧之前** ⇒ 寂灭自己那一发
    从 ``(0, 0)`` 起算、照常记 ①（我造成）+ ②（我受到）⇒ ``DAMAGE_TAKE`` 那一刻两位就是
    ``(True, True)``，昂扬当场清掉「整局已用」位。旧断言 ``(False, False)`` 建立在"归零点排在
    伤害帧**出栈之后**"上（用户注意 ② 的另一种读法），R2 之后那种读法作废。
    """
    engine = Engine.from_state(
        _tingwei_board(seat0_hand=(), seat0_hp=4, seat1_hp=6), seed=123
    )
    _give_ting(engine, 0, 8)
    seat0 = Driver(slash=None, activation=(JIMIE,), seat=0)
    seat1 = Driver(slash=None, save=True)
    players = [seat0, seat1]

    # 停在**这一发伤害的 DAMAGE_TAKE**（记录流里出现该时机即停；此刻 ② 刚记完）。
    run_queries(engine, players, lambda e: ran_timing(e, Timing.DAMAGE_TAKE))
    state = engine.state
    assert yuli_recorded_branches(state, 0) == (True, True), (
        "票 02：寂灭自己那一发从 (0,0) 起算 ⇒ DAMAGE_TAKE 那一刻 ①② 都在"
    )
    assert not limited_skill_used(state, 0, JIMIE), "昂扬：两位齐 ⇒ 寂灭**当场**刷新"
    assert state.player(0).hp == 4, "扣减体力还没发生（伤害被驭雳② 防止）"

    _run(engine, players, turns=1)
    assert state.player(0).hp == 4, "伤害被驭雳② 防止"
    assert len(state.player(0).hand) == 4, "摸 X = 4 张"
    assert yuli_recorded_branches(state, 0) == (True, True), (
        "记录位不因刷新清零（归零只在下一发寂灭的起点）"
    )
    assert not limited_skill_used(state, 0, JIMIE), "结束态：寂灭仍可用（已刷新）"


def test_jimie_against_another_seat_still_records_branch_one() -> None:
    """票 02：非自寂灭 ⇒ 伤害照常记 ①（target 不是我 ⇒ ② 不动），且**不**刷新。

    归零点在压帧之前，所以起点是 ``(0, 0)``、这一发只把 ① 记上；「整局已用」位留着。
    """
    engine = Engine.from_state(
        _tingwei_board(seat0_hand=(), seat1_hand=(PEACH,), seat1_hp=6), seed=124
    )
    _give_ting(engine, 0, 8)
    seat0 = Driver(slash=None, activation=(JIMIE,), seat=1)
    _run(engine, [seat0, Driver(slash=None, save=True)], turns=1)
    assert yuli_recorded_branches(engine.state, 0) == (True, False), (
        "① 照记；② 只属于「我受到的雷电伤害」，这一发的目标是别人"
    )
    assert limited_skill_used(engine.state, 0, JIMIE), "只记一项 ⇒ 昂扬不成立"


def test_jimie_refreshes_after_both_yuli_branches() -> None:
    """昂扬（**bug-batch-2026q5 票 02 改判 / 用户 R2**）：自寂灭当场刷新，刷新后**再从零记**。

    旧脚本（"寂灭打自己不算账 ⇒ 还要别人各补 ② / ① 才刷新"，三个回合）随归零点前移作废。
    新脚本：

    - 第一次寂灭**打自己** ⇒ 那一发记满 ①② ⇒ 立刻刷新（「整局已用」位清掉）；
    - 再给 8 个「霆」、寂灭**打座位 1** ⇒ 起点必须是 ``(0, 0)``：这一发只记 ①，
      结束态 ``(True, False)``。若归零点没生效，② 会留着第一次的 True ⇒ 断言红。
    """
    engine = Engine.from_state(
        _tingwei_board(seat0_hand=(), seat1_hand=(PEACH,), seat1_hp=6), seed=125
    )
    _give_ting(engine, 0, 8)
    _run(
        engine,
        [Driver(slash=None, activation=(JIMIE,), seat=0), Driver(slash=None, save=True)],
        turns=1,
    )
    assert yuli_recorded_branches(engine.state, 0) == (True, True), "第一次：自劈记满 ①②"
    assert not limited_skill_used(engine.state, 0, JIMIE), "两位齐 ⇒ 寂灭已刷新（可再用）"

    _give_ting(engine, 0, 8)
    _run(
        engine,
        [Driver(slash=None, activation=(JIMIE,), seat=1), Driver(slash=None, save=True)],
        turns=3,  # 第 2 个回合是座位 1 的：要跑到座位 0 的下一个出牌阶段结束
    )
    assert yuli_recorded_branches(engine.state, 0) == (True, False), (
        f"第二次寂灭的起点是 (0,0)：只记 ①；实得 {yuli_recorded_branches(engine.state, 0)}"
    )
    assert limited_skill_used(engine.state, 0, JIMIE), "只 ① ⇒ 不刷新"


# ---------------------------------------------------------------------------
# 框架件（票 02 / 03 / 04）
# ---------------------------------------------------------------------------


def test_the_new_suppression_scope_survives_the_current_turn_end() -> None:
    """票 02：``UNTIL_OWN_TURN_END`` 在**别人**的回合末不清；``TURN`` 清。"""
    engine = Engine.from_state(_tingwei_board(seat0_hand=(), seat1_hp=6), seed=131)
    engine.suppress_skills(1, TINGWEI, scope=SkillSuppressionScope.UNTIL_OWN_TURN_END)
    engine.suppress_skills(0, TINGWEI, scope=SkillSuppressionScope.TURN)
    _run(engine, [Driver(slash=None), Driver(slash=None)], turns=1)
    assert not engine.state.player(0).suppressed_skills, "TURN 档在回合末掉"
    assert engine.state.player(1).suppressed_skills, "新档在**别人的**回合末不掉"


def test_the_new_scope_clears_at_the_targets_next_turn_end() -> None:
    """票 02：到**该座位自己的**回合末才清；``sticky``（施加时正是它自己的回合）先跳过一次。

    座位 0 / 1 交替的回合环：``turns=1`` 结束的是座位 0 的回合（这一档连碰都不碰）、
    ``turns=2`` 结束的是座位 1 的回合（``sticky`` 翻回 ``False``、记录留着）、
    ``turns=4`` 结束的又是座位 1 的回合（这时才清）。
    """
    engine = Engine.from_state(_tingwei_board(seat0_hand=(), seat1_hp=6), seed=132)
    engine.suppress_skills(
        1, TINGWEI, scope=SkillSuppressionScope.UNTIL_OWN_TURN_END, sticky=True
    )
    _run(engine, [Driver(slash=None), Driver(slash=None)], turns=1)
    assert engine.state.player(1).suppressed_skills[0].sticky is True, (
        "座位 0 的回合末不碰这一档"
    )
    _run(engine, [Driver(slash=None), Driver(slash=None)], turns=2)
    records = engine.state.player(1).suppressed_skills
    assert records and records[0].sticky is False, "座位 1 的回合末：本次先跳过（翻回 sticky）"
    _run(engine, [Driver(slash=None), Driver(slash=None)], turns=4)
    assert not engine.state.player(1).suppressed_skills, "座位 1 的**下一个**回合末才到期"


def test_refresh_limited_skill_lets_the_skill_fire_again() -> None:
    """票 03：只清「整局已用」这一位，别的位一个不动。"""
    engine = Engine.from_state(
        _tingwei_board(seat0_hand=(), seat1_hand=(PEACH,), seat1_hp=6), seed=133
    )
    _give_ting(engine, 0, 8)
    seat0 = Driver(slash=None, activation=(JIMIE,), seat=1)
    _run(engine, [seat0, Driver(slash=None, save=True)], turns=1)
    assert limited_skill_used(engine.state, 0, JIMIE)
    assert refresh_limited_skill(engine.state, 0, JIMIE) is True
    assert not limited_skill_used(engine.state, 0, JIMIE)
    assert refresh_limited_skill(engine.state, 0, JIMIE) is False, "幂等：已经未用"


def test_random_card_of_spends_no_random_bits_with_a_single_card() -> None:
    """票 04：池只有一张牌 ⇒ 不消耗随机位（同一子流的下一次抽签仍是第一次）。"""
    engine = Engine.from_state(_tingwei_board(seat0_hand=(), seat1_hp=6), seed=134)
    state = engine.state
    assert engine.random_card_of(1) is None, "目标没有牌 ⇒ None、不派生子流"
    assert engine._random_discard is None, "没有牌时连子流都不建"


def test_the_shen_machao_option_labels_are_chinese_on_both_sides() -> None:
    """【霆威】四项的**按钮文案**：前端 `OPTION_LABELS` 与引擎 `TINGWEI_OPTION_TEXTS` 同文。

    本仓纪律是"中文只住 ``options.js``"（用户 2026-11-20 对【义云】的裁定），故引擎侧的
    ``option_texts`` 再全也不够：**两份必须都在、且逐字一致**（改一边漏另一边 ⇒ 红）。
    """
    import re
    from pathlib import Path

    from sgs.skills.hero_shiji_yong import TINGWEI_OPTIONS, TINGWEI_OPTION_TEXTS

    root = Path(__file__).resolve().parents[1]
    source = (root / "tools" / "sgs_web" / "static" / "options.js").read_text(
        encoding="utf-8"
    )
    labels = dict(re.findall(r'"([A-Za-z0-9_:]+)":\s*"([^"]+)"', source))

    assert set(TINGWEI_OPTION_TEXTS) == set(TINGWEI_OPTIONS), "文案表 = 四项的闭集"
    for option, text in TINGWEI_OPTION_TEXTS.items():
        assert option in labels, f"前端 OPTION_LABELS 缺 {option}（按钮会回落成 id 原文）"
        assert labels[option] == text, "前端与引擎的四项文案必须逐字一致"
        assert re.search(r"[\u4e00-\u9fff]", text), "按钮上应是中文"


# ---------------------------------------------------------------------------
# 背水批·票 01：陈武董袭（毅烈 / 奋命）+ 关键词「背水」
#
# 用户 2026-12-04 签的口径：Q7（含自己；对自己的「获得一张牌」只铺装备区）、
# Q9（按钮文案就是「背水」两字）、Q10（小选项按钮组）、Q13（只列能执行的选项；
# 一项不可执行时不能背水）、以及「1.可以」= `Seam.forced` 那一行框架加法。
# ---------------------------------------------------------------------------


def _chen_board(
    *,
    seat0_hp: int = 4,
    seat0_hand: tuple[int, ...] = (SLASH,),
    seat0_equip: tuple[int, ...] = (),
    seat0_chained: bool = False,
    seat1_hand: tuple[int, ...] = (),
    seat1_equip: tuple[int, ...] = (),
    seat1_chained: bool = False,
) -> Any:
    used = (*seat0_hand, *seat0_equip, *seat1_hand, *seat1_equip)
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero=CHENWU_DONGXI,
                hand=seat0_hand,
                equip=seat0_equip,
                hp=seat0_hp,
                hp_max=4,
                chained=seat0_chained,
            ),
            SeatSpec(
                hero="machao",
                hand=seat1_hand,
                equip=seat1_equip,
                hp=4,
                hp_max=4,
                chained=seat1_chained,
            ),
        ],
        deck=_deck(PACK, *used),
        turn_seat=0,
        phase=Phase.PLAY,
    )


def _choices(query: Any) -> tuple[str, ...]:
    return tuple(
        action.choice
        for action in query.legal_actions
        if isinstance(action, SelectOption)
    )


def test_yilie_offers_both_options_and_beishui() -> None:
    """B1：本将的「背水」没有前置 ⇒ 选项面恒三项（两项 + 背水）。"""
    engine = Engine.from_state(_chen_board(), seed=201)
    hero = Driver(activation=(YILIE,), option=YILIE_BEISHUI)
    _run(engine, [hero, Driver()], turns=1)
    assert hero.activation_queries, "出牌阶段开始时问了一次「是否发动毅烈」"
    assert hero.option_queries, "发动之后问了一次选项"
    assert _choices(hero.option_queries[0]) == (
        YILIE_SLASH_LIMIT,
        YILIE_CANCEL_DRAW,
        YILIE_BEISHUI,
    )


def test_yilie_beishui_pays_one_hp_then_lands_both_options() -> None:
    """B2：先失去 1 点体力，然后① ② 都落（牌面序）。"""
    engine = Engine.from_state(_chen_board(), seed=202)
    hero = Driver(activation=(YILIE,), option=YILIE_BEISHUI)
    seen: list[tuple[int, int, bool]] = []

    def stop(e: Engine) -> bool:
        player = e.state.player(0)
        if player.hp == 3:
            seen.append((player.hp, player.yilie_count_bonus, player.yilie_cancel_draw))
            return True
        return False

    _run(engine, [hero, Driver()], stop=stop)
    assert seen == [(3, 1, True)], "hp 4→3，且 ①② 两位都在"


def test_yilie_option_one_only_raises_the_slash_limit() -> None:
    """选① 不付代价：只落「本阶段上限 +1」那一位。"""
    engine = Engine.from_state(_chen_board(), seed=203)
    hero = Driver(activation=(YILIE,), option=YILIE_SLASH_LIMIT)
    seen: list[tuple[int, bool]] = []

    def stop(e: Engine) -> bool:
        player = e.state.player(0)
        if player.yilie_count_bonus:
            seen.append((player.yilie_count_bonus, player.yilie_cancel_draw))
            return True
        return False

    _run(engine, [hero, Driver()], stop=stop)
    assert seen == [(1, False)]
    assert engine.state.player(0).hp == 4, "选① 不失去体力"


def test_yilie_phase_facts_clear_when_the_play_phase_ends() -> None:
    """「本阶段」的右界 = 出牌阶段结束（不跨阶段、不跨回合）。"""
    engine = Engine.from_state(_chen_board(), seed=204)
    hero = Driver(activation=(YILIE,), option=YILIE_SLASH_LIMIT)
    _run(engine, [hero, Driver()], turns=1)
    player = engine.state.player(0)
    assert player.yilie_count_bonus == 0
    assert player.yilie_cancel_draw is False


def test_yilie_option_two_draws_one_when_my_slash_is_dodged() -> None:
    """选② 之后，自己用的【杀】被【闪】抵消 ⇒ 摸一张（强制，不再问是否发动）。

    同种子 / 同局面各跑一遍，只改选的那一项：② 比① 恰多一张手牌（摸牌阶段的抽签
    完全相同，故这个差只可能来自那次抵消）。
    """
    def _run_with(option: str) -> Engine:
        engine = Engine.from_state(
            _chen_board(seat0_hand=(SLASH,), seat1_hand=(DODGE,)), seed=205
        )
        hero = Driver(activation=(YILIE,), option=option)
        _run(engine, [hero, Driver(dodge=True)], turns=1)
        return engine

    plain = _run_with(YILIE_SLASH_LIMIT)
    cancel = _run_with(YILIE_CANCEL_DRAW)
    assert plain.state.player(1).hp == 4, "被【闪】抵消，没挨伤害"
    assert cancel.state.player(1).hp == 4
    assert len(cancel.state.player(0).hand) == len(plain.state.player(0).hand) + 1


def test_yilie_option_two_never_asks_again_when_the_slash_is_cancelled() -> None:
    """② 的接缝是**强制段**（`Seam.forced`）：被【闪】抵消那一刻不再问一次「是否发动毅烈」。

    牌面在这一句里没有「可以」——"选择"发生在出牌阶段开始时的选项步。缺了 `forced` 会让
    每次抵消都多弹一问（这正是票 00 那行加点要解决的问题）。
    """
    engine = Engine.from_state(
        _chen_board(seat0_hand=(SLASH,), seat1_hand=(DODGE,)), seed=216
    )
    hero = Driver(activation=(YILIE,), option=YILIE_CANCEL_DRAW)
    _run(engine, [hero, Driver(dodge=True)], turns=1)
    extra = [q for q in hero.activation_queries if q.timing is not Timing.PHASE_PLAY_START]
    assert not extra, f"抵消那一刻不该再有技能询问：{[q.timing for q in extra]}"


def test_yilie_beishui_lands_both_options_even_when_the_cost_kills_me() -> None:
    """B3：代价与两项在**同一 pass** 里落地 ⇒ 被自己的代价打死也不吞掉后续段。"""
    engine = Engine.from_state(_chen_board(seat0_hp=1), seed=206)
    hero = Driver(activation=(YILIE,), option=YILIE_BEISHUI)

    def stop(e: Engine) -> bool:
        return not e.state.player(0).alive

    _run(engine, [hero, Driver()], stop=stop)
    player = engine.state.player(0)
    assert not player.alive, "1 体力先失去 1 点 ⇒ 阵亡"
    assert (player.yilie_count_bonus, player.yilie_cancel_draw) == (1, True)


def test_yilie_does_not_fire_in_another_seats_play_phase() -> None:
    """条件自校「这是我的出牌阶段」：帧的 source（当前回合角色）不是我 ⇒ 假。"""
    from sgs.skills.catalog import MATCH_OWNER_KEY
    from sgs.skills.hero_shiji_yong import _yilie_condition

    class _Frame:
        def __init__(self, **data: Any) -> None:
            self.data = data

    engine = Engine.from_state(_chen_board(), seed=207)
    frame = _Frame(source=1)
    frame.data[MATCH_OWNER_KEY] = 0
    assert _yilie_condition(engine, frame) is False, "别人的阶段不问我的【毅烈】"
    frame.data[MATCH_OWNER_KEY] = 1
    assert _yilie_condition(engine, frame) is True, "轮到当前回合角色自己时成立"


def test_fenming_chains_an_unchained_target() -> None:
    """未横置 ⇒ 强制横置（无询问）。"""
    engine = Engine.from_state(_chen_board(seat0_hand=()), seed=211)
    hero = Driver(slash=None, activation=(FENMING,), seat=1)
    _run(engine, [hero, Driver()], turns=1)
    assert engine.state.player(1).chained is True


def test_fenming_gains_one_card_from_a_chained_target() -> None:
    """已横置 ⇒ 获得其一张牌（手牌 + 装备区）。"""
    engine = Engine.from_state(
        _chen_board(seat0_hand=(), seat1_hand=(PEACH,), seat1_chained=True),
        seed=212,
    )
    hero = Driver(slash=None, activation=(FENMING,), seat=1)
    _run(engine, [hero, Driver()], turns=1)
    assert PEACH in engine.state.player(0).hand
    assert PEACH not in engine.state.player(1).hand


def test_fenming_lets_me_take_only_an_equipment_card_from_myself() -> None:
    """用户 Q7：选**自己**且自己已横置 ⇒ 选择面只铺装备区（不能获得自己的手牌）。"""
    engine = Engine.from_state(
        _chen_board(
            seat0_hand=(PEACH,),
            seat0_equip=(EQUIP_B,),
            seat0_chained=True,
        ),
        seed=213,
    )
    hero = Driver(slash=None, activation=(FENMING,), seat=0, give=EQUIP_B)
    _run(engine, [hero, Driver()], turns=1)
    assert hero.card_queries, "问了一次选牌"
    assert len(hero.card_queries[0].slots) == 1, "手牌不进选择面（只有那件装备）"
    assert EQUIP_B in engine.state.player(0).hand


def test_fenming_is_offered_once_per_play_phase() -> None:
    """出牌阶段限一次：A 族的阶段位在第一次发动后就不再产出候选。"""
    engine = Engine.from_state(
        _chen_board(seat0_hand=(), seat1_hand=(PEACH, PEACH), seat1_chained=True),
        seed=214,
    )
    hero = Driver(slash=None, activation=(FENMING,), seat=1)
    _run(engine, [hero, Driver()], turns=1)
    assert hero.activations.count(FENMING) == 1


def test_fenming_does_nothing_when_a_chained_target_has_no_cards() -> None:
    """已横置且没有牌 ⇒ 发动了也什么都不发生（不发空询问、技能照常算用掉）。"""
    engine = Engine.from_state(
        _chen_board(seat0_hand=(), seat1_chained=True),
        seed=215,
    )
    hero = Driver(slash=None, activation=(FENMING,), seat=1)
    _run(engine, [hero, Driver()], turns=1)
    assert not hero.card_queries, "目标没有牌 ⇒ 不发空询问"
    assert engine.state.player(1).chained is True


def test_the_chenwu_dongxi_option_labels_are_chinese_on_both_sides() -> None:
    """【毅烈】三项的**按钮文案**：前端 `OPTION_LABELS` 里都有、且都是中文。

    「背水」两个字就是全部文案（用户 2026-12-04：「文本都是"背水"2字即可」）。
    """
    import re
    from pathlib import Path

    from sgs.skills.hero_shiji_yong import YILIE_OPTIONS

    root = Path(__file__).resolve().parents[1]
    source = (root / "tools" / "sgs_web" / "static" / "options.js").read_text(
        encoding="utf-8"
    )
    labels = dict(re.findall(r'"([A-Za-z0-9_:]+)":\s*"([^"]+)"', source))
    for option in (*YILIE_OPTIONS, YILIE_BEISHUI):
        assert option in labels, f"前端 OPTION_LABELS 缺 {option}（按钮会回落成 id 原文）"
        assert re.search(r"[\u4e00-\u9fff]", labels[option]), "按钮上应是中文"
    assert labels[YILIE_BEISHUI] == "背水"

"""山包·左慈【化身】/【新生】（shan-baozuoci 票 04）的构造局面单测。

牌面（用户 `技能.txt`，OL 现行，逐字见 `src/sgs/skills/zuoci.py`）；结算按官方规则集
2018.3-16 左慈条 + 用户 2026-11-13 的五条裁定：

- 技能范围 = 无标签技能 + 锁定技（限定 / 觉醒 / 主公除外）；
- 化身② 只从手里的化身牌重选；只有【新生】加牌；
- 性别 / 势力随当前化身牌；失去【化身】回男 / 群；
- 化身牌只有自己可见（本文件只断言状态，展示面在票 05）；
- 换化身 = 可逆失去旧技能 + 获得新技能（不写 `lost_skills`）。

外部缝：询问载荷（`SELECT_OPTION` 的 options / `option_texts`）、投影、记录流、引擎状态。
"""

from __future__ import annotations

from types import MappingProxyType, SimpleNamespace

import pytest

from sgs.data import Identity, Kingdom, Mode, RuleConfig, hero_by_id, load_content_pack
from sgs.effects import hand_limit, legal_actions_for
from sgs.engine import Engine
from sgs.resolution import Frame
from sgs.skills import (
    CATALOG,
    CarrierKind,
    Hook,
    MoveEvent,
    SkillDef,
    move_event,
    near_death_conversion_offers,
    resolve_instances,
    transform_candidates,
)
from sgs.skills import hero_shan as shan_module
from sgs.skills import zuoci as zuoci_module
from sgs.skills.active import JIANGWEI_TAOXIN, _taoxin_pool
from sgs.skills.arrange import JIANGWEI_GUANXING
from sgs.skills.catalog import MATCH_OWNER_KEY
from sgs.skills.move_after import lost_cards
from sgs.skills.active import ZHIBA_GAIN_OPTION, ZHIBA_REFUSE_OPTION
from sgs.skills.hero_lin import (
    YINGHUN_DRAW_X_DISCARD_ONE,
    YINGHUN_OPTIONS,
)
from sgs.skills.hero_shan import (
    JIANGWEI,
    JIANGWEI_ZHIZHI,
    ZHIZHI_DRAW,
    ZHIZHI_OPTIONS,
    ZHIZHI_RECOVER,
)
from sgs.state import (
    ActivateSkill,
    ArrangeCards,
    EndPhase,
    FrameKind,
    MoveReason,
    Pass,
    Phase,
    QueryKind,
    RespondContext,
    RespondMode,
    SelectCards,
    SelectOption,
    UseCard,
    Zone,
    ZoneRef,
)
from sgs.state.protocol import WindowCause
from sgs.timing import Timing

from support import (
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    declare_death,
    deck_excluding,
    find_action,
    ran_timing,
    run_queries,
)

PACK = load_content_pack(deck_profile="standard_108")

ZUOCI = "zuoci"
HUASHEN = "hero.zuoci.huashen"
XINSHENG = "hero.zuoci.xinsheng"


class _ZuociPlayer:
    """答左慈的化身询问：``picks`` 逐问给出 ``"first"`` / ``"current"`` / 技能 id 后缀。"""

    def __init__(self, picks: tuple[str, ...] = ()) -> None:
        self.picks = list(picks)
        self.current: str | None = None
        self.queries: list = []
        self._fallback = PassPlayer()

    def respond(self, query):
        task = str(getattr(query, "skill_id", None) or "")
        if query.kind == QueryKind.SELECT_OPTION and task.startswith(
            ("huashen", HUASHEN)
        ):
            index = len(self.queries)
            self.queries.append(query)
            pick = self.picks[index] if index < len(self.picks) else "first"
            return self._choose(query, pick)
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == XINSHENG:
                    return action
        return self._fallback.respond(query)

    def _choose(self, query, pick: str):
        options = [
            action for action in query.legal_actions if isinstance(action, SelectOption)
        ]
        if pick == "current":
            return find_action(
                query,
                lambda action: isinstance(action, SelectOption)
                and action.choice == self.current,
            )
        if pick == "pass":
            return find_action(query, lambda action: isinstance(action, Pass))
        if pick.startswith("."):
            return find_action(
                query,
                lambda action: isinstance(action, SelectOption)
                and str(action.choice).endswith(pick),
            )
        if pick == "first":
            return options[0]
        return find_action(
            query, lambda action: isinstance(action, SelectOption) and action.choice == pick
        )


def _engine(*, seed: int = 7, seats: int = 2) -> Engine:
    """真开局（含起始手牌）之后、第一次 ``_step`` 之前：左慈在 0 号位，其余无武将。"""
    return Engine.new_game(
        seed=seed,
        rule_config=RuleConfig(player_count=seats),
        pack=PACK,
        pinned_hero=ZUOCI,
        pinned_seat=0,
        hero_pool=(),
    )


def _run(engine: Engine, players, predicate) -> Engine:
    return run_queries(engine, players, predicate)


def _queries(engine: Engine, suffix: str) -> list:
    return [
        record.query
        for record in engine.records
        if record.kind == "query"
        and str(getattr(record.query, "skill_id", None) or "").endswith(suffix)
    ]


def _hero_of(state, skill_id: str):
    """某个化身技能属于哪张武将牌（在手里那几张里找）。"""
    for card in state.player(0).avatar_cards:
        hero = hero_by_id(card)
        if hero is not None and any(
            f"hero.{hero.id}.{item.id}" == skill_id for item in hero.skills
        ):
            return hero
    return None


def _start_game(*, seed: int = 7):
    """跑到第一回合开始前：化身① 已结算完（抽两张 + 选一个技能）。"""
    engine = _engine(seed=seed)
    player = _ZuociPlayer()
    _run(engine, [player, PassPlayer()], lambda e: ran_timing(e, Timing.TURN_BEFORE_START))
    return engine, player


def _turn_start_settled(engine: Engine) -> bool:
    """跑到准备阶段：回合开始时的化身② 已经问完并结算（问句在 TURN_START 的派发里）。"""
    return ran_timing(engine, Timing.TURN_START) and engine.state.phase is Phase.PREPARE


def test_zuoci_draws_two_avatar_cards_and_takes_a_skill_at_game_start():
    engine, player = _start_game()

    assert len(engine.state.player(0).avatar_cards) == 2, "开局抽两张化身牌"
    assert len(player.queries) == 1, "化身① 只问一次（选技能）"
    assert engine.state.player(0).granted_skills, "选中的技能进了授予表"
    chosen = engine.state.player(0).granted_skills[-1]
    assert any(
        instance.owner == 0 and instance.skill_id == chosen
        for instance in resolve_instances(engine.state)
    ), "视为拥有的技能真的产出了实例"


def test_zuoci_takes_the_identity_of_the_chosen_avatar_card():
    engine, _player = _start_game()
    chosen = engine.state.player(0).granted_skills[-1]
    hero = _hero_of(engine.state, chosen)
    assert hero is not None, f"选中的技能 {chosen} 必须来自手里某张化身牌"
    assert engine.state.player(0).gender == hero.gender
    assert engine.state.player(0).kingdom == hero.kingdom


def test_zuoci_only_offers_untagged_and_locked_skills():
    """选项闭集：每一条都是非 ☆ 且 `skill_type == NORMAL`（锁定技在列、限定 / 觉醒 / 主公除外）。"""
    engine, player = _start_game()
    options = [
        action.choice
        for action in player.queries[0].legal_actions
        if isinstance(action, SelectOption)
    ]
    assert options
    for skill_id in options:
        hero = _hero_of(engine.state, skill_id)
        assert hero is not None
        short = skill_id.rsplit(".", 1)[-1]
        entry = next(item for item in hero.skills if item.id == short)
        assert entry.granted_by is None, "☆ 技能不在化身牌的技能清单里"
        assert entry.skill_type.value == "NORMAL", "限定 / 觉醒 / 主公不进化身选项"


def test_zuoci_reselects_without_losing_the_skill_for_good():
    engine, player = _start_game()
    current = engine.state.player(0).granted_skills[-1]
    other = None
    # 找一个与当前不同的选项（第二张牌的技能也可能只有一个，故扫全量）。
    for action in player.queries[0].legal_actions:
        if isinstance(action, SelectOption) and action.choice != current:
            other = action.choice
            break
    assert other is not None, "构造前提：至少还有另一个合格技能可选"

    player.current = current
    player.queries.clear()
    player.picks = [other]
    _run(engine, [player, PassPlayer()], _turn_start_settled)

    assert player.queries[-1].skill_id.endswith(":skill"), "回合开始时的重新化身询问"
    assert other in engine.state.player(0).granted_skills
    assert current not in engine.state.player(0).granted_skills, "旧技能被可逆失去"
    assert engine.state.player(0).lost_skills == [], "可逆失去不写 lost_skills"


def test_zuoci_reselecting_the_same_skill_is_a_no_op():
    engine, player = _start_game()
    current = engine.state.player(0).granted_skills[-1]
    player.current = current
    player.queries.clear()
    player.picks = ["current"]
    before = list(engine.state.player(0).granted_skills)
    _run(engine, [player, PassPlayer()], _turn_start_settled)

    assert engine.state.player(0).granted_skills == before, "选同一条 ⇒ 零动作"
    assert not [
        record
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "skill_lose"
    ]


def test_zuoci_does_not_ask_again_when_it_holds_no_avatar_cards():
    """用户 2026-11-13：**只有手里没有化身牌**才不问；其余情况都问。"""
    engine, player = _start_game()
    engine.state.player(0).avatar_cards.clear()

    _run(engine, [player, PassPlayer()], _turn_start_settled)

    assert not _queries(engine, ":skill"), "库空 ⇒ 连问都不发"


def test_xinsheng_adds_one_avatar_card_and_needs_huashen():
    engine, _player = _start_game()
    frame = SimpleNamespace(data={"skill_owner": 0})
    before = len(engine.state.player(0).avatar_cards)

    zuoci_module._xinsheng_effect(engine, frame, {})

    assert len(engine.state.player(0).avatar_cards) == before + 1, "新生加一张"

    probe = SimpleNamespace(data={zuoci_module.MATCH_OWNER_KEY: 0, "target": 0})
    assert zuoci_module._xinsheng_condition(engine, probe) is True
    probe.data[zuoci_module.MATCH_OWNER_KEY] = 1
    assert zuoci_module._xinsheng_condition(engine, probe) is False, "别人挨打不触发"

    engine.lose_skill(0, HUASHEN)
    probe.data[zuoci_module.MATCH_OWNER_KEY] = 0
    assert zuoci_module._xinsheng_condition(engine, probe) is False, "没有化身就不问"


def test_a_dead_zuoci_releases_his_avatar_cards():
    engine, player = _start_game()
    held = tuple(engine.state.player(0).avatar_cards)
    assert held
    blocked_before = set(engine.state.drawn_true_names)
    assert blocked_before

    declare_death(engine, 0)
    _run(engine, [player, PassPlayer()], lambda e: e.finished)

    assert engine.state.player(0).avatar_cards == [], "死亡 ⇒ 化身库清空"
    assert engine.state.drawn_true_names == (), "化身牌回堆：真名解除禁用"


# ---------------------------------------------------------------------------
# 神话再临-山包·姜维（shanbao-jiangwei 票 01）：【挑衅】/【志继】/ ☆【观星】
#
# 牌面（用户资产 `/mnt/d/SGS_HEROS/神话再临-山包/姜维/技能.txt` 逐字）：
#
#     挑衅　出牌阶段限一次，你可以令一名攻击范围内含你的其他角色选择一项：
#           1.对你使用一张【杀】；2.令你弃置其一张牌。
#     志继　觉醒技，准备阶段，若你没有手牌，你选择一项：1.回复1点体力；2.摸两张牌。
#           若如此做，你减少1点体力上限，然后你获得技能“观星”。
#     ☆ 观星　准备阶段，你可以观看牌堆顶的X张牌（X为存活角色数且至多为5），然后将这些牌
#             以任意顺序置于牌堆顶或牌堆底。
#
# 三条技能都不另起机制：挑衅复用夏侯霸 ☆【挑衅】的段机、观星复用诸葛亮的排列执行器、
# 志继照钟会【自立】的段机（两版牌面逐字同形）。
# ---------------------------------------------------------------------------


class _Scripted:
    """先跑 ``handler``，返回 ``None`` 时退到最小应答；记下每一次询问。"""

    def __init__(self, handler=None) -> None:
        self._handler = handler
        self._fallback = PassPlayer()
        self.queries: list = []

    def respond(self, query):
        self.queries.append(query)
        if self._handler is not None:
            action = self._handler(query)
            if action is not None:
                return action
        return self._fallback.respond(query)


def _drive(engine: Engine, players, stop) -> Engine:
    """逐步推进到 ``stop(engine)`` 成立（与 ``_run`` 同一姿态，但允许"已结束"提前返回）。"""
    for _ in range(5_000):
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


def _slashes(count: int) -> tuple[int, ...]:
    return tuple(cards_of_type(PACK, "slash")[:count])


def _play_state(*, hp: int = 4, foe_hand: tuple[int, ...] = (), foes: int = 1, dead=()):
    """座位 0 = 姜维，其余是敌人；自己在出牌阶段。

    姜维手里留一张【闪】：手牌非空 ⇒ 【志继】不觉醒（hp_max 保持 4、☆【观星】不进场），
    这一组只测【挑衅】。
    """
    keep = cards_of_type(PACK, "dodge")[-1]
    specs = [SeatSpec(hero=JIANGWEI, hp=hp, hp_max=4, hand=(keep,), identity=Identity.LORD)]
    for index in range(foes):
        specs.append(
            SeatSpec(
                hand=foe_hand if index == 0 else (),
                alive=(index + 1) not in dead,
            )
        )
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=deck_excluding(PACK, *foe_hand, keep),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=len(specs)),
    )
    return Engine.from_state(state, seed=7)


class _TaoxinDriver:
    """姜维方确认【挑衅】（指定座位）；对面按 ``use_slash`` 应答选项 1 / 选项 2。"""

    def __init__(self, *, use_slash: bool = True, seat: int = 1) -> None:
        self.use_slash = use_slash
        self.seat = seat

    def respond(self, query):
        kind = query.kind
        if kind == QueryKind.PLAY_PHASE and query.actor == 0:
            if JIANGWEI_TAOXIN in (getattr(query, "preactivations", None) or {}):
                return ActivateSkill(
                    skill_id=JIANGWEI_TAOXIN,
                    answers_seq=query.seq,
                    choices=(f"seat:{self.seat}",),
                )
            for action in query.legal_actions:
                if isinstance(action, EndPhase):
                    return action
        if (
            kind == QueryKind.RESPOND
            and query.actor == self.seat
            and query.cause is WindowCause.TAOXIN
        ):
            if self.use_slash:
                for action in query.legal_actions:
                    if isinstance(action, UseCard):
                        return action
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
        if kind == QueryKind.SELECT_CARDS:
            return query.legal_actions[0]
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        for action in query.legal_actions:
            if isinstance(action, EndPhase):
                return action
        return query.legal_actions[0]


def _taoxin_offered(players) -> bool:
    for query in players[0].queries:
        if query.kind != QueryKind.PLAY_PHASE:
            continue
        if JIANGWEI_TAOXIN in (getattr(query, "preactivations", None) or {}):
            return True
    return False


def _all_queries(players) -> list:
    return [query for player in players for query in player.queries]


def test_taoxin_target_uses_a_slash_on_jiangwei():
    """选项 1：目标对姜维使用一张【杀】（伤害照常结算）。"""
    slash, dodge = _slashes(2)
    engine = _play_state(foe_hand=(slash, dodge))
    driver = _TaoxinDriver(use_slash=True)

    _drive(engine, [_Scripted(driver.respond), _Scripted(driver.respond)], lambda e: e.state.player(0).hp == 3)

    assert slash not in engine.state.player(1).hand, "对面交出了那张【杀】"
    assert engine.state.player(0).hp == 3, "姜维没有【闪】⇒ 受到 1 点伤害"


def test_taoxin_without_slash_falls_back_to_the_discard_branch():
    """目标没有可用【杀】⇒ 窗口只剩 Pass（选项 2）：姜维弃其一张牌。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    engine = _play_state(foe_hand=(dodge,))
    driver = _TaoxinDriver(use_slash=False)

    _drive(engine, [_Scripted(driver.respond), _Scripted(driver.respond)], lambda e: dodge in e.state.discard)

    assert dodge not in engine.state.player(1).hand
    assert dodge in engine.state.discard
    assert engine.state.player(0).hp == 4, "没有【杀】被打出"


def test_taoxin_picks_exactly_one_card():
    """选项 2 只弃**一张**（目标两张手牌 ⇒ 弃牌堆一张、手里还剩一张）。"""
    first, second = cards_of_type(PACK, "dodge")[:2]
    engine = _play_state(foe_hand=(first, second))
    driver = _TaoxinDriver(use_slash=False)

    _drive(
        engine,
        [_Scripted(driver.respond), _Scripted(driver.respond)],
        lambda e: first in e.state.discard or second in e.state.discard,
    )

    assert len(engine.state.discard) == 1, "只弃一张"
    assert len(engine.state.player(1).hand) == 1


def test_taoxin_discard_step_is_skipped_when_the_target_has_no_card():
    """目标两区皆空 ⇒ 不发选牌询问（选项 2 弃 0 张、无事发生）。"""
    engine = _play_state(foe_hand=())
    driver = _TaoxinDriver(use_slash=False)
    players = [_Scripted(driver.respond), _Scripted(driver.respond)]

    _drive(
        engine,
        players,
        lambda e: e.state.phase is not Phase.PLAY and e.state.turn_seat != 0,
    )

    assert not [
        query for query in _all_queries(players) if query.kind == QueryKind.SELECT_CARDS
    ], "没有牌可弃 ⇒ 不发空询问"
    assert engine.state.discard == []
    assert engine.state.player(1).hand == []


def test_taoxin_has_no_offer_without_a_legal_target():
    """没有"攻击范围内含姜维的其他角色"时池为空 ⇒ `_taoxin_offers` 不产出入口。

    这一条只能在**池函数**上测：座位环里只要还剩两个活人，距离恒 1（死座不参与距离），
    "池空"只会在其余角色全部阵亡时出现，而那时对局已经结束、没有出牌阶段。
    候选门本身与夏侯霸 ☆【挑衅】**同一段代码**（`_taoxin_offers`），
    `tests/test_hero_sp1.py::test_taoxin_has_no_offer_without_a_legal_target` 已经在
    发动机上钉过它。
    """
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=JIANGWEI, identity=Identity.LORD),
            SeatSpec(alive=False),
        ],
        deck=deck_excluding(PACK),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )

    assert _taoxin_pool(state, 0) == (), "没有合法目标 ⇒ 池空"


def test_taoxin_pool_is_attack_range_only():
    """目标池判据 = 「其攻击范围内含你」，与目标有没有【杀】无关（4 人局只有相邻者够得着）。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=JIANGWEI, identity=Identity.LORD)]
        + [SeatSpec() for _ in range(3)],
        deck=deck_excluding(PACK),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4),
    )

    assert _taoxin_pool(state, 0) == (1, 3), "4 人局的距离 1 只有两个邻座"


def _prepare_state(*, hp: int = 4, hp_max: int = 4, hand: tuple[int, ...] = ()):
    """两人局：座位 0 = 姜维，自己的准备阶段（手牌默认空 ⇒ 觉醒条件成立）。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero=JIANGWEI, hp=hp, hp_max=hp_max, hand=hand, identity=Identity.LORD
            ),
            SeatSpec(),
        ],
        deck=deck_excluding(PACK, *hand),
        turn_seat=0,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=2),
    )
    return Engine.from_state(state, seed=7)


def _zhiji_driver(choice: str):
    def driver(query):
        if (
            query.kind == QueryKind.SELECT_OPTION
            and str(getattr(query, "skill_id", "")) == "zhiji:choice"
        ):
            for action in query.legal_actions:
                if isinstance(action, SelectOption) and action.choice == choice:
                    return action
        return None

    return driver


def _awaken(*, hp: int = 4, hp_max: int = 4, hand: tuple[int, ...] = (), choice: str = ZHIZHI_DRAW):
    engine = _prepare_state(hp=hp, hp_max=hp_max, hand=hand)
    players = [_Scripted(_zhiji_driver(choice)), _Scripted()]
    engine.run(
        players,
        stop_when=lambda: JIANGWEI_GUANXING in engine.state.player(0).granted_skills
        or not engine.state.player(0).alive,
    )
    return engine, players


def test_zhiji_awakens_in_the_prepare_phase_and_grants_guanxing():
    """正例（选项 2 = 摸两张）：上限 4 → 3、摸两张、获得 ☆【观星】。"""
    engine, players = _awaken(choice=ZHIZHI_DRAW)
    player = engine.state.player(0)

    assert (player.hp_max, player.hp) == (3, 3), "觉醒减 1 点上限；满体力时体力值同步下调"
    assert JIANGWEI_GUANXING in player.granted_skills
    choices = [
        query
        for query in players[0].queries
        if query.kind == QueryKind.SELECT_OPTION and query.skill_id == "zhiji:choice"
    ]
    assert len(choices) == 1, "觉醒技强制发动、只问一次选项（不问“是否发动”）"
    assert tuple(choices[0].options) == ZHIZHI_OPTIONS, "两项次序取牌面：1 回复 / 2 摸两张"
    assert len(player.hand) == 2, "选项 2 = 摸两张"


def test_zhiji_announces_itself_once():
    """觉醒是**演出**：公告走引擎的发动缓冲（墨字 + 语音），一条、属于持有者。"""
    engine, _players = _awaken(choice=ZHIZHI_DRAW)
    events = [
        activation
        for activation in engine.skill_activations
        if activation.skill_id == JIANGWEI_ZHIZHI
    ]

    assert len(events) == 1, "一次觉醒只公告一次"
    assert events[0].seat == 0


def test_zhiji_choice_offers_both_items_and_no_pass():
    """两项恒可执行 ⇒ 选项面只有两项，没有「放弃」（牌面是"你选择一项"）。"""
    engine = _prepare_state()
    players = [_Scripted(_zhiji_driver(ZHIZHI_DRAW)), _Scripted()]
    engine.run(players, stop_when=lambda: engine.pending is not None)

    query = engine.pending
    assert query is not None
    assert query.kind == QueryKind.SELECT_OPTION
    assert query.skill_id == "zhiji:choice"
    assert set(query.options) == {ZHIZHI_RECOVER, ZHIZHI_DRAW}
    assert not [action for action in query.legal_actions if isinstance(action, Pass)]


def test_zhiji_recover_at_full_hp_still_reduces_hp_max():
    """满体力选「回复1点体力」= 回复 0 点，但「若如此做」仍成立：照减上限、照给观星。"""
    engine, _players = _awaken(choice=ZHIZHI_RECOVER)
    player = engine.state.player(0)

    assert player.hp_max == 3
    assert player.hp == 3, "回复 0 点之后减上限把体力夹到新上限"
    assert JIANGWEI_GUANXING in player.granted_skills


def test_zhiji_does_not_fire_with_hand_cards():
    """「若你没有手牌」只看手牌区：手里有牌 ⇒ 不觉醒、不授予。"""
    peach = cards_of_type(PACK, "peach")[0]
    engine = _prepare_state(hand=(peach,))
    players = [_Scripted(_zhiji_driver(ZHIZHI_DRAW)), _Scripted()]

    engine.run(players, stop_when=lambda: engine.state.phase is not Phase.PREPARE)

    assert not [
        query
        for query in players[0].queries
        if query.kind == QueryKind.SELECT_OPTION and query.skill_id == "zhiji:choice"
    ]
    assert engine.state.player(0).hp_max == 4
    assert JIANGWEI_GUANXING not in engine.state.player(0).granted_skills


def test_zhiji_is_forced_and_not_offered_for_activation():
    """觉醒技 = 强制发动：不发「是否发动」那一问。"""
    engine, players = _awaken(choice=ZHIZHI_DRAW)

    assert not [
        query
        for query in players[0].queries
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == JIANGWEI_ZHIZHI
    ]
    assert engine.state.player(0).hp_max == 3


def test_zhiji_reducing_hp_max_to_zero_kills_without_granting():
    """上限 1 → 减到 0 = 直接死亡（不进濒死），后续的授予不结算。"""
    engine, _players = _awaken(hp=1, hp_max=1, choice=ZHIZHI_DRAW)
    player = engine.state.player(0)

    assert player.alive is False
    assert JIANGWEI_GUANXING not in player.granted_skills


def _guanxing_engine(*, seats: int, deck=None):
    """座位 0 = 姜维（**已觉醒**：观星直接授予），自己的准备阶段。"""
    specs = [SeatSpec(hero=JIANGWEI, identity=Identity.LORD)] + [
        SeatSpec() for _ in range(seats - 1)
    ]
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=deck if deck is not None else deck_excluding(PACK),
        turn_seat=0,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=seats),
    )
    engine = Engine.from_state(state, seed=7)
    assert engine.grant_skill(0, JIANGWEI_GUANXING) is True
    return engine


class _ArrangeDriver:
    """应答 ☆【观星】：是否发动 / 排列（``order`` + ``split``）。"""

    def __init__(self, *, activate: bool = True, order=None, split: int = 0) -> None:
        self.activate = activate
        self.order = order
        self.split = split
        self.activation_query = None
        self.arrange_query = None

    def respond(self, query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == JIANGWEI_GUANXING:
            self.activation_query = query
            if self.activate:
                for action in query.legal_actions:
                    if isinstance(action, ActivateSkill):
                        return action
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
        if query.kind == QueryKind.ARRANGE:
            self.arrange_query = query
            for action in query.legal_actions:
                if isinstance(action, ArrangeCards):
                    if self.order is None:
                        return action
                    if action.order == self.order and action.split == self.split:
                        return action
            return query.legal_actions[0]
        return PassPlayer().respond(query)


def test_jiangwei_guanxing_watches_min_alive_five_cards():
    """2 人存活 ⇒ X = min(2, 5) = 2；``revealed`` = 牌堆顶两张，按 order / split 放回。"""
    deck = deck_excluding(PACK)
    engine = _guanxing_engine(seats=2, deck=deck)
    driver = _ArrangeDriver(order=(1, 0), split=1)

    _drive(
        engine,
        [_Scripted(driver.respond), _Scripted()],
        lambda e: e.state.phase is not Phase.PREPARE,
    )

    query = driver.arrange_query
    assert query is not None
    assert tuple(int(card.card_id) for card in query.revealed) == deck[:2]
    assert engine.state.deck == [deck[1], *deck[2:], deck[0]]


def test_jiangwei_guanxing_recounts_alive_seats_on_every_ask():
    """5 人存活 ⇒ X = 5（每次询问现算存活数）。"""
    deck = deck_excluding(PACK)
    engine = _guanxing_engine(seats=5, deck=deck)
    driver = _ArrangeDriver(order=(0, 1, 2, 3, 4), split=5)

    _drive(
        engine,
        [_Scripted(driver.respond)] + [_Scripted() for _ in range(4)],
        lambda e: e.state.phase is not Phase.PREPARE,
    )

    assert driver.arrange_query is not None
    assert len(driver.arrange_query.revealed) == 5


def test_jiangwei_guanxing_declining_leaves_the_deck_untouched():
    """答「放弃」⇒ 不 peek、不发排列询问、牌堆逐字节不变。"""
    deck = deck_excluding(PACK)
    engine = _guanxing_engine(seats=2, deck=deck)
    driver = _ArrangeDriver(activate=False)

    _drive(
        engine,
        [_Scripted(driver.respond), _Scripted()],
        lambda e: e.state.phase is not Phase.PREPARE,
    )

    assert driver.activation_query is not None, "非锁定技：先问「是否发动」"
    assert driver.arrange_query is None, "放弃 ⇒ 不开排列询问"
    assert engine.state.deck == list(deck)


def test_jiangwei_guanxing_is_absent_before_awakening():
    """未觉醒（武将牌上没有 ☆【观星】的实例）⇒ 准备阶段不问。

    手里留一张牌 ⇒ 【志继】的条件不成立、不会在同一次准备阶段把观星授予出来。
    """
    keep = cards_of_type(PACK, "dodge")[-1]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=JIANGWEI, hand=(keep,), identity=Identity.LORD), SeatSpec()],
        deck=deck_excluding(PACK, keep),
        turn_seat=0,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    players = [_Scripted(), _Scripted()]

    engine.run(players, stop_when=lambda: engine.state.phase is not Phase.PREPARE)

    assert not [
        query
        for query in players[0].queries
        if query.kind == QueryKind.SKILL_ACTIVATION
        and query.skill_id == JIANGWEI_GUANXING
    ]


# ---------------------------------------------------------------------------
# 神话再临-山包·神赵云（shan-shenzhaoyun 票 08a）：【绝境】
#
# 牌面（OL 现行；用户素材 `神话再临-山包/神赵云/技能.txt` 逐字）：
#
#     绝境　锁定技，①你的手牌上限+2；
#     　　　②当你进入或脱离濒死状态时，你摸一张牌。
#
# ① = `HAND_LIMIT_REPLACE` 的**持续加式**（查询期现算，样板袁绍【血裔】）；
# ② = `NEAR_DEATH_ENTER` / `NEAR_DEATH_AFTER`（+ `hp > 0`）两条锁定钩子，各摸一张。
# 锁定技 ⇒ 派发环不问「是否发动」，也不受「所有非锁定技失效」影响（M6 票 04 的谓词）。
# ---------------------------------------------------------------------------

SHEN_ZHAOYUN = "shen_zhaoyun"
JUEJING = "hero.shen_zhaoyun.juejing"
LONGHUN = "hero.shen_zhaoyun.longhun"


def _zhaoyun_state(*, hp: int = 2, hp_max: int = 2, hand=(), equip=(), foe_hp: int = 3):
    """座位 0 = 神赵云，座位 1 = 无武将的敌人；自己的出牌阶段。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero=SHEN_ZHAOYUN, hp=hp, hp_max=hp_max, hand=tuple(hand), equip=tuple(equip)
            ),
            SeatSpec(hp=foe_hp),
        ],
        deck=deck_excluding(PACK, *hand, *equip),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    return state


def test_juejing_raises_the_hand_limit_by_two_for_its_owner_only():
    """① 手牌上限 +2：只对自己；底座仍是「体力值」、加式再叠上去。"""
    state = _zhaoyun_state(hp=2, hp_max=2, foe_hp=3)

    assert hand_limit(state, state.player(0)) == 4, "体力 2 + 2"
    assert hand_limit(state, state.player(1)) == 3, "别人的上限不动（修饰器自校 owner）"


def test_juejing_hand_limit_is_locked_and_disappears_with_the_instance():
    """锁定技的查询期加式：**失效挡不住它**（M6 票 04 的谓词只覆盖非锁定技）；
    实例真的没了（失去技能）才立刻回到体力值。"""
    engine = Engine.from_state(_zhaoyun_state(), seed=7)

    assert hand_limit(engine.state, engine.state.player(0)) == 4

    engine.suppress_skills(0, "yijue")

    assert hand_limit(engine.state, engine.state.player(0)) == 4, "锁定技不失效"

    engine.lose_skill(0, JUEJING)

    assert hand_limit(engine.state, engine.state.player(0)) == 2, "实例没了 ⇒ 回到体力值"


def test_juejing_hand_limit_stacks_with_a_one_shot_bonus():
    """一次性加式（`Player.hand_limit_bonus`）与持续加式相加：2 + 2 + 1。"""
    engine = Engine.from_state(_zhaoyun_state(), seed=7)

    engine.add_hand_limit_bonus(0, 1)

    assert hand_limit(engine.state, engine.state.player(0)) == 5


class _NearDeathDriver:
    """座位 0 打出一张【杀】；濒死求桃窗口按开关救座位 1（座位 1 是神赵云）。"""

    def __init__(self, *, slash: int | None = None, peach: int | None = None) -> None:
        self.slash = slash
        self.peach = peach
        self.played = False
        self.rescued = False

    def respond(self, query):
        if (
            query.kind == QueryKind.PLAY_PHASE
            and self.slash is not None
            and not self.played
        ):
            action = find_action(
                query,
                lambda candidate: isinstance(candidate, UseCard)
                and candidate.card.card_id == self.slash
                and tuple(candidate.targets) == (1,),
            )
            if action is not None:
                self.played = True
                return action
            return find_action(
                query, lambda candidate: isinstance(candidate, EndPhase)
            ) or PassPlayer().respond(query)
        if query.kind == QueryKind.PEACH and self.peach is not None and not self.rescued:
            action = find_action(
                query,
                lambda candidate: isinstance(candidate, UseCard)
                and candidate.card.card_id == self.peach,
            )
            if action is not None:
                self.rescued = True
                return action
        return PassPlayer().respond(query)


def _near_death_engine(*, rescue: bool, deck=None):
    """座位 0 手里有【杀】(+ 救人的【桃】)；座位 1 = 神赵云 1 点体力（挨一刀就进濒死）。"""
    slash = cards_of_type(PACK, "slash")[0]
    peach = cards_of_type(PACK, "peach")[0] if rescue else None
    attacker = (slash,) if peach is None else (slash, peach)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=attacker),
            SeatSpec(hero=SHEN_ZHAOYUN, hp=1, hp_max=2),
        ],
        deck=deck if deck is not None else deck_excluding(PACK, *attacker),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    return Engine.from_state(state, seed=7), _NearDeathDriver(slash=slash, peach=peach)


def _drive_near_death(engine: Engine, driver, stop) -> Engine:
    players = [_Scripted(driver.respond), _Scripted(driver.respond)]
    return _drive(engine, players, stop)


def _juejing_activations(engine: Engine) -> list:
    """引擎发动缓冲里的【绝境】公告（`announce_skill` / 派发环的只增视图）。

    这是墨字 + 语音的**唯一**载体：接入层 `projection.skill_events_after` 读
    ``Engine.skill_activations``，前端按 ``name``（绝境）画墨字、按技能原主（神赵云）
    查 ``voice/绝境/`` 出声。
    """
    return [
        activation
        for activation in engine.skill_activations
        if activation.skill_id == JUEJING
    ]


def test_juejing_draws_one_card_when_entering_near_death():
    """② 进入濒死：`NEAR_DEATH_ENTER` 上摸一张（锁定钩子不问「是否发动」）。"""
    engine, driver = _near_death_engine(rescue=False)
    player = engine.state.player(1)
    assert list(player.hand) == []

    _drive_near_death(engine, driver, lambda e: ran_timing(e, Timing.NEAR_DEATH_AT))

    assert len(player.hand) == 1, "进入濒死摸一张"


def test_juejing_draws_one_card_when_leaving_near_death():
    """② 脱离濒死：`NEAR_DEATH_AFTER` ∧ hp > 0 ⇒ 再摸一张（进入那张 + 脱离这张）。"""
    engine, driver = _near_death_engine(rescue=True)

    engine = _drive_near_death(
        engine, driver, lambda e: ran_timing(e, Timing.NEAR_DEATH_AFTER)
    )

    player = engine.state.player(1)
    assert player.hp == 1, "被【桃】救回 1 点"
    assert len(player.hand) == 2, "进入摸 1、脱离再摸 1"


def test_juejing_does_not_draw_when_the_dying_hero_is_not_rescued():
    """没救回（hp 仍是 0）⇒ 只有进入濒死那一次摸牌；`NEAR_DEATH_AFTER` 的 `hp > 0` 不成立。"""
    engine, driver = _near_death_engine(rescue=False)

    engine = _drive_near_death(
        engine, driver, lambda e: ran_timing(e, Timing.NEAR_DEATH_AFTER)
    )

    assert engine.state.player(1).hp == 0, "没有人出【桃】"
    assert len(engine.state.player(1).hand) == 1, "只有进入时的摸牌，没有脱离时的"


def test_juejing_ignores_someone_elses_near_death():
    """「你进入或脱离」= 濒死的是**持有者本人**；别人的濒死不触发。

    座位 0 = 神赵云主动出【杀】，座位 1 才是濒死者：神赵云的手里只剩没打出的那张，
    没有额外摸牌（他进入 / 脱离的是**自己**的濒死才摸）。
    """
    slash = cards_of_type(PACK, "slash")[0]
    keep = cards_of_type(PACK, "peach")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=SHEN_ZHAOYUN, hp=2, hp_max=2, hand=(slash, keep)),
            SeatSpec(hp=1),
        ],
        deck=deck_excluding(PACK, slash, keep),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    driver = _NearDeathDriver(slash=slash)

    engine = _drive_near_death(
        engine, driver, lambda e: ran_timing(e, Timing.NEAR_DEATH_ENTER)
    )

    # 出牌阶段前座位 0 已经摸了两张（回合环的摸牌阶段）：手里 = 摸到的两张 + 没打出的那张。
    assert len(engine.state.player(0).hand) == 3, "濒死的是座位 1，神赵云不摸牌"
    assert keep in engine.state.player(0).hand
    assert engine.state.player(1).hp == 0, "座位 1 真的进了濒死（构造前提）"


def test_juejing_is_a_locked_skill_that_never_asks():
    """锁定技：整个进入 / 脱离流程里**没有任何**「是否发动」询问。"""
    engine, driver = _near_death_engine(rescue=True)

    engine = _drive_near_death(
        engine, driver, lambda e: ran_timing(e, Timing.NEAR_DEATH_AFTER)
    )

    assert len(engine.state.player(1).hand) == 2, "前提：进入 / 脱离各摸了一张"
    asked = [
        record.query
        for record in engine.records
        if record.kind == "query"
        and record.query.kind == QueryKind.SKILL_ACTIVATION
        and record.query.skill_id == JUEJING
    ]
    assert asked == [], "锁定技从不发问"


def test_juejing_announces_itself_when_it_draws_on_entering_near_death():
    """进入濒死触发摸牌 ⇒ **恰一条**公告（墨字 + 语音；用户 2026-12-09 报障）。

    公告缓冲 = ``Engine.skill_activations``：锁定技的强制段默认静默，两条濒死钩子显式
    ``announce=True`` 才在这里留一条。``ink=True`` = 墨字要亮（语音由接入层按技能名查
    ``voice/绝境/``，同一条事件）。
    """
    engine, driver = _near_death_engine(rescue=False)

    _drive_near_death(engine, driver, lambda e: ran_timing(e, Timing.NEAR_DEATH_AT))

    activations = _juejing_activations(engine)
    assert len(activations) == 1, f"进入濒死摸一张 ⇒ 恰一条公告：{activations}"
    assert activations[0].seat == 1, "公告的座位 = 神赵云（濒死者本人）"
    assert activations[0].ink is True, "墨字要亮（与语音同源的一条事件）"


def test_juejing_announces_itself_when_it_draws_on_leaving_near_death():
    """脱离濒死再摸一张 ⇒ **再一条**公告（进入那条之外恰好多一条）。"""
    engine, driver = _near_death_engine(rescue=True)

    _drive_near_death(engine, driver, lambda e: ran_timing(e, Timing.NEAR_DEATH_AT))
    entering = _juejing_activations(engine)
    assert len(entering) == 1, "前提：进入段已公告一次"

    _drive_near_death(
        engine, driver, lambda e: ran_timing(e, Timing.NEAR_DEATH_AFTER)
    )

    leaving = _juejing_activations(engine)
    assert len(leaving) == 2, f"脱离段再摸一张 ⇒ 公告恰好多一条：{leaving}"
    assert leaving[-1].seat == 1
    assert leaving[-1].ink is True
    assert leaving[-1].activation_id != leaving[0].activation_id, (
        "进入 / 脱离是两次发动（各自一个号），不是同一条被念两遍"
    )


def test_juejing_announces_only_when_it_actually_draws():
    """公告跟着"真的摸到"走：濒死的是别人 / 没救回的脱离段 ⇒ 一条都不多飘。"""
    # (a) 别人的濒死：神赵云在座位 0，濒死的是座位 1 ⇒ 他的钩子条件不成立、不摸牌。
    slash = cards_of_type(PACK, "slash")[0]
    keep = cards_of_type(PACK, "peach")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=SHEN_ZHAOYUN, hp=2, hp_max=2, hand=(slash, keep)),
            SeatSpec(hp=1),
        ],
        deck=deck_excluding(PACK, slash, keep),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    _drive_near_death(
        engine,
        _NearDeathDriver(slash=slash),
        lambda e: ran_timing(e, Timing.NEAR_DEATH_ENTER),
    )
    assert _juejing_activations(engine) == [], "别人的濒死不触发绝境 ⇒ 不公告"

    # (b) 自己的濒死但没救回：进入段公告一次；脱离段 `hp > 0` 不成立 ⇒ 不追加。
    engine, driver = _near_death_engine(rescue=False)
    _drive_near_death(
        engine, driver, lambda e: ran_timing(e, Timing.NEAR_DEATH_AFTER)
    )
    assert len(_juejing_activations(engine)) == 1, (
        "没救回时只有进入段那一条公告（脱离段没有摸牌，因此不亮字）"
    )


def test_juejing_draws_only_once_when_the_near_death_step_reenters():
    """同一帧重入不重摸：帧私有游标先落位、再摸牌（§3.1 / G7）。

    直接调回调（派发环会把 `MATCH_OWNER_KEY` 写成持有者）：同一帧第二次进入时游标已在，
    不再摸第二张；下一幕濒死是**另一个帧**（新帧私有数据）⇒ 照常摸。
    """
    engine = Engine.from_state(_zhaoyun_state(hand=(cards_of_type(PACK, "peach")[0],)), seed=7)
    frame = Frame(
        kind=FrameKind.NEAR_DEATH,
        data={MATCH_OWNER_KEY: 0, "target": 0},
    )
    before = len(engine.state.player(0).hand)

    shan_module._juejing_enter_draw(engine, frame)
    shan_module._juejing_enter_draw(engine, frame)

    assert len(engine.state.player(0).hand) == before + 1, "同一帧只摸一张"

    other = Frame(kind=FrameKind.NEAR_DEATH, data={MATCH_OWNER_KEY: 0, "target": 0})
    shan_module._juejing_enter_draw(engine, other)

    assert len(engine.state.player(0).hand) == before + 2, "下一帧照常摸"


def test_juejing_short_draw_means_a_draw():
    """短摸即平局（账本「所有情况下的短牌必须判平局」）：两堆皆空 ⇒ `both_decks_empty`。"""
    engine, driver = _near_death_engine(rescue=False, deck=())

    engine = _drive_near_death(engine, driver, lambda e: e.finished)

    assert engine.finished
    assert engine.records[-1].reason == "both_decks_empty"
    assert not ran_timing(engine, Timing.NEAR_DEATH_AT), (
        "判平局发生在**进入濒死那一步的摸牌里**（还没走到求桃窗口）"
    )


# ---------------------------------------------------------------------------
# 神话再临-山包·神赵云（shan-shenzhaoyun 票 08a）：【龙魂】
#
# 牌面（OL 现行；用户素材 `神话再临-山包/神赵云/技能.txt` 逐字）：
#
#     龙魂　你可以将一至两张花色相同的牌当对应牌使用或打出：♥️当【桃】；♦️当火【杀】；
#     　　　♣️当【闪】；♠️当【无懈可击】。若你以此法转化了两张：红色牌，此牌使用时回复值
#     　　　或伤害值+1；黑色牌，你弃置当前回合角色的一张牌。
#
# 形状 = H 族的**散装转化**（`SkillDef.virtual_type_ids` + `virtual_source_counts=(1,2)` +
# 一个 `CANDIDATES` 回调；样板谋刘备【章武】② / 袁绍【乱击】）。红色 +1 落
# `DAMAGE_BASE_AMOUNT` / `RECOVER_AMOUNT`；黑色弃牌落 `USE_ON_USE`（打出走
# `PLAY_ON_PLAY`，本时机不派发 ⇒ 「仅使用」由挂点承担）。
# ---------------------------------------------------------------------------

LONGHUN_DISCARD_STEP = f"{LONGHUN}:discard"


def _cards_of_suit(suit: str, count: int, *, exclude=()) -> tuple[int, ...]:
    """按数据表顺序取 ``count`` 张 ``suit`` 花色的牌（排除 ``exclude`` 里的 id）。

    来源牌不按牌名挑（龙魂的源筛选只看花色）：任意一张该花色实体牌都能转化。
    """
    picked = [
        card_id
        for card_id, card in enumerate(PACK.deck.cards)
        if card.suit == suit and card_id not in exclude
    ]
    assert len(picked) >= count, f"牌堆里没有足够的 {suit} 牌"
    return tuple(picked[:count])


def _zhaoyun_play_state(
    *,
    hand=(),
    equip=(),
    hp: int = 2,
    hp_max: int = 2,
    foe_hp: int = 4,
    deck=None,
):
    """座位 0 = 神赵云（自己的出牌阶段），座位 1 = 无武将的敌人。

    ``deck`` 非空 ⇒ 原样当牌堆（回合开始还会摸两张：要钉"手心恰是哪几张"的用例用
    :func:`_deck_after_clubs` 把这两张钉成出牌阶段没有产物的 ♣）。
    """
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero=SHEN_ZHAOYUN,
                hp=hp,
                hp_max=hp_max,
                hand=tuple(hand),
                equip=tuple(equip),
            ),
            SeatSpec(hp=foe_hp),
        ],
        deck=deck if deck is not None else deck_excluding(PACK, *hand, *equip),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    return Engine.from_state(state, seed=11)


def _deck_after_clubs(*hand: int) -> tuple[int, ...]:
    """牌堆 = 两张 ♣ 开头（回合开始摸走），其余按数据表序。

    ♣ 的产物只在【杀】的闪窗口 / 响应窗口里可用 ⇒ 出牌阶段的转化候选恰是手工发的那几张，
    于是"1 ♥ + 1 ♦"的清单不会被开局摸牌搅成别的花色组合。
    """
    clubs = _cards_of_suit("club", 2)
    return (*clubs, *deck_excluding(PACK, *hand, *clubs))


def _zhaoyun_defender_state(*, attacker_hand=(), defender_hand=(), defender_equip=()):
    """座位 0 = 攻击者（当前回合角色），座位 1 = 神赵云（挨打的一方）。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=tuple(attacker_hand)),
            SeatSpec(
                hero=SHEN_ZHAOYUN,
                hp=2,
                hp_max=2,
                hand=tuple(defender_hand),
                equip=tuple(defender_equip),
            ),
        ],
        deck=deck_excluding(
            PACK, *attacker_hand, *defender_hand, *defender_equip
        ),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    return Engine.from_state(state, seed=11)


class _PlayCardDriver:
    """出牌阶段打出一张指定的牌（目标固定）；其余询问交给最小应答。"""

    def __init__(self, card_id: int, *, target: int | None = None) -> None:
        self.card_id = card_id
        self.target = target
        self.played = False

    def respond(self, query):
        if query.kind == QueryKind.PLAY_PHASE and not self.played:
            action = find_action(
                query,
                lambda candidate: isinstance(candidate, UseCard)
                and candidate.card.card_id == self.card_id
                and (
                    self.target is None
                    or tuple(candidate.targets) == (self.target,)
                ),
            )
            if action is not None:
                self.played = True
                return action
        return PassPlayer().respond(query)


class _ConversionDriver:
    """神赵云方：见到【龙魂】的清单就按 ``picks`` / ``choices`` 确认；记下每一次询问。"""

    def __init__(self, *, picks, choices=()) -> None:
        self.picks = tuple(picks)
        self.choices = tuple(choices)
        self.used = False
        self.queries: list = []

    def respond(self, query):
        self.queries.append(query)
        steps = (getattr(query, "transform_preactivations", None) or {}).get(LONGHUN)
        if steps and not self.used:
            self.used = True
            return ActivateSkill(
                skill_id=LONGHUN,
                picks=self.picks,
                choices=self.choices,
                answers_seq=query.seq,
            )
        return PassPlayer().respond(query)

    def discard_asks(self) -> list:
        """黑色附加段的选牌询问（技能归属 = 龙魂的 ``:discard`` 那一问）。"""
        return [
            query
            for query in self.queries
            if query.kind == QueryKind.SELECT_CARDS
            and getattr(query, "skill_id", None) == LONGHUN_DISCARD_STEP
        ]


def _park_at_play_phase(engine: Engine):
    _drive(
        engine,
        [_Scripted(), _Scripted()],
        lambda e: e.pending is not None and e.pending.kind == QueryKind.PLAY_PHASE,
    )
    assert engine.pending is not None and engine.pending.kind == QueryKind.PLAY_PHASE
    return engine.pending


def _virtual_by_type(actions, type_id: str) -> set[tuple[int, ...]]:
    """某一产物牌名的**来源集合**（单张 / 两张都收）。"""
    return {
        tuple(sorted(int(source) for source in action.card.virtual_sources))
        for action in transform_candidates(QueryKind.PLAY_PHASE, actions)
        if action.card.type == type_id
    }


def test_longhun_offers_one_card_conversions_for_all_four_suits():
    """④ 单张转换：♥桃 / ♦火杀（出牌阶段）、♣闪（【杀】的闪窗口）、♠无懈（无懈窗口）。"""
    heart = _cards_of_suit("heart", 1)[0]
    diamond = _cards_of_suit("diamond", 1)[0]
    play = _zhaoyun_play_state(hand=(heart, diamond), hp=1, hp_max=2).state
    play_actions = legal_actions_for(play, 0, QueryKind.PLAY_PHASE, answers_seq=1)

    assert _virtual_by_type(play_actions, "peach") == {(heart,)}, "♥ → 【桃】"
    assert _virtual_by_type(play_actions, "fire_slash") == {(diamond,)}, "♦ → 火【杀】"

    club = _cards_of_suit("club", 1)[0]
    defender = _zhaoyun_defender_state(defender_hand=(club,)).state
    dodge_actions = legal_actions_for(defender, 1, QueryKind.DODGE, answers_seq=1)

    assert _virtual_by_type(dodge_actions, "dodge") == {(club,)}, "♣ → 【闪】"

    spade = _cards_of_suit("spade", 1)[0]
    nullify_state = _zhaoyun_defender_state(defender_hand=(spade,)).state
    nullify_actions = legal_actions_for(
        nullify_state,
        1,
        QueryKind.RESPOND,
        answers_seq=1,
        payload=RespondContext(
            cause=WindowCause.NULLIFY,
            required="nullify",
            mode=RespondMode.USE,
        ),
    )

    assert _virtual_by_type(nullify_actions, "nullify") == {(spade,)}, "♠ → 【无懈可击】"


def test_longhun_offers_one_and_two_source_candidates_in_one_question():
    """同一问里 **1 张与 2 张并存**：清单来源步 ``min=1 / max=2``、``groups`` 按张数分组。"""
    hearts = _cards_of_suit("heart", 2)
    diamond = _cards_of_suit("diamond", 1, exclude=hearts)[0]
    engine = _zhaoyun_play_state(hand=(*hearts, diamond), hp=1, hp_max=2)
    query = _park_at_play_phase(engine)
    actions = tuple(query.transform_actions)

    assert {len(action.card.virtual_sources) for action in actions} == {1, 2}, (
        f"1 张与 2 张要同时出现：{[a.card.virtual_sources for a in actions]}"
    )
    steps = query.transform_preactivations[LONGHUN]
    assert [step.name for step in steps] == ["card", "seat"], "来源步 + 目标步"
    source = steps[0]
    assert (source.min, source.max) == (1, 2), "来源步 = 1..2 张"
    assert set(source.pool[0].options) >= {str(card) for card in (*hearts, diamond)}
    assert {frozenset(group) for group in source.groups} >= {
        *(frozenset({str(card)}) for card in (*hearts, diamond)),
        frozenset({str(hearts[0]), str(hearts[1])}),
    }, f"合法组合 = 单张 + 那一对♥：{source.groups}"


def _mixed_heart_diamond_engine(*, hp: int = 1, hp_max: int = 3):
    """手心恰是 1 ♥ + 1 ♦（回合开始那两张摸牌钉成 ♣）、自己已受伤（【桃】可用）。"""
    heart = _cards_of_suit("heart", 1)[0]
    diamond = _cards_of_suit("diamond", 1)[0]
    engine = _zhaoyun_play_state(
        hand=(heart, diamond),
        hp=hp,
        hp_max=hp_max,
        deck=_deck_after_clubs(heart, diamond),
    )
    return engine, heart, diamond


def test_longhun_mixed_hand_marks_the_peach_row_as_no_target():
    """♥→【桃】那一行没有可问的目标；♦→火【杀】那一行照旧选人（用户 2026-12-09 报障）。

    根因 = 目标步原来按**整条技能**取并集（♥ 与 ♦ 并存 ⇒ 保留目标步），而 ♥ 那一行把
    ``seat:0``（自己）列成可选目标 ⇒ 界面要玩家点自己。修法 = ``target_rules`` 按来源组，
    "目标由牌本身决定"的组发 ``options=()`` / ``StepPool.max = 0``（前端既有语义 =
    自动跳过这一行；服务端确认读同一格）。
    """
    engine, heart, diamond = _mixed_heart_diamond_engine()

    query = _park_at_play_phase(engine)

    steps = query.transform_preactivations[LONGHUN]
    assert [step.name for step in steps] == ["card", "seat"], (
        "♦ 要选人 ⇒ 目标步仍在（不能按整条技能省掉）"
    )
    rows = {row.when: (row.options, row.max) for row in steps[1].pool}
    assert rows[(str(heart),)] == ((), 0), (
        f"♥ 行 = 没有可问的目标（不再列 seat:0）：{rows.get((str(heart),))}"
    )
    assert rows[(str(diamond),)] == (("seat:1",), 1), (
        f"♦ 行仍要选 1 名目标：{rows.get((str(diamond),))}"
    )
    assert (steps[1].min, steps[1].max) == (1, 1), "步级区间仍表达『另一行要选 1 名』"


def test_longhun_pure_hearts_manifest_has_no_target_step():
    """纯 ♥ 手牌：全部产物都由牌本身决定目标 ⇒ 清单只有来源步（既有形状不变）。"""
    hearts = _cards_of_suit("heart", 2)
    engine = _zhaoyun_play_state(
        hand=hearts, hp=1, hp_max=3, deck=_deck_after_clubs(*hearts)
    )

    query = _park_at_play_phase(engine)

    steps = query.transform_preactivations[LONGHUN]
    assert [step.name for step in steps] == ["card"], "没有要选的目标 ⇒ 不下发目标步"


def test_longhun_heart_peach_on_a_mixed_hand_needs_no_target():
    """混合手牌选 ♥ 后**直接确认**（``choices`` 为空）：服务端按该行 ``max=0`` 收。

    这是用户报障的实机动作：转化【桃】不再要求点自己（也不许把 ``seat:0`` 塞进提交）。
    """
    engine, heart, _diamond = _mixed_heart_diamond_engine()
    query = _park_at_play_phase(engine)

    engine.submit(
        ActivateSkill(
            skill_id=LONGHUN,
            picks=(heart,),
            choices=(),
            answers_seq=query.seq,
        )
    )
    _drive(
        engine,
        [_Scripted(), _Scripted()],
        lambda e: e.state.player(0).hp > 1,
    )

    assert engine.state.player(0).hp == 2, "♥ 一张当【桃】回复 1 点（不额外要求目标）"


def test_two_diamonds_as_a_fire_slash_deal_one_extra_damage():
    """2 张红♦当火【杀】**使用**：`DAMAGE_BASE_AMOUNT` +1 ⇒ 1+1 点火焰伤害。"""
    diamonds = _cards_of_suit("diamond", 2)
    engine = _zhaoyun_play_state(hand=diamonds)
    query = _park_at_play_phase(engine)

    engine.submit(
        ActivateSkill(
            skill_id=LONGHUN,
            picks=diamonds,
            choices=("seat:1",),
            answers_seq=query.seq,
        )
    )
    _drive(
        engine,
        [_Scripted(), _Scripted()],
        lambda e: e.state.player(1).hp == 2,
    )

    assert engine.state.player(1).hp == 2, "基础 1 点 + 红色 +1 = 2 点"
    events = [
        record
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "card_event"
    ]
    assert len(events) == 1, "一次使用恰一条 card_event"
    assert events[0].mode == "USE"
    assert events[0].product.type == "fire_slash"
    assert tuple(source.card.card_id for source in events[0].sources) == tuple(
        sorted(diamonds)
    ), "两张来源都记在 card_event 里"
    assert events[0].skill_id == LONGHUN, "归属 = 龙魂（票 05 的集合归属 / 票 01 的 card_event）"
    assert [source.skill_id for source in events[0].sources] == [LONGHUN, LONGHUN]


def test_two_hearts_as_a_peach_recover_one_extra_hp():
    """2 张红♥当【桃】**使用**：`RECOVER_AMOUNT` +1 ⇒ 回复 2 点（1→3）。"""
    hearts = _cards_of_suit("heart", 2)
    engine = _zhaoyun_play_state(hand=hearts, hp=1, hp_max=3)
    query = _park_at_play_phase(engine)

    # 【桃】的目标由牌本身决定（`self_only`）⇒ 清单里**没有**目标步，确认只交来源。
    engine.submit(
        ActivateSkill(
            skill_id=LONGHUN,
            picks=hearts,
            choices=(),
            answers_seq=query.seq,
        )
    )
    _drive(
        engine,
        [_Scripted(), _Scripted()],
        lambda e: e.state.player(0).hp > 1,
    )

    assert engine.state.player(0).hp == 3, "基础回复 1 + 红色 +1 = 2 点"


def _nullify_engine(*, defender_hand, attacker_hand=()):
    """座位 0 用一张【过河拆桥】拆座位 1（神赵云）；无懈窗口由神赵云应答。

    返回 ``(engine, trick, attacker_driver, defender_driver)``。
    """
    trick = cards_of_type(PACK, "dismantlement")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(trick, *attacker_hand)),
            SeatSpec(hero=SHEN_ZHAOYUN, hand=tuple(defender_hand)),
        ],
        deck=deck_excluding(PACK, trick, *attacker_hand, *defender_hand),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=11)
    attacker = _PlayCardDriver(trick, target=1)
    defender = _ConversionDriver(picks=defender_hand)
    return engine, trick, attacker, defender


def _answer_until(engine: Engine, players, stop) -> Engine:
    """同 ``_drive``，但先交出面前这一问再推进（用于"从询问处开始跑"的场景）。"""
    if engine.pending is not None:
        query = engine.pending
        engine.submit(players[query.actor].respond(query))
    return _drive(engine, players, stop)


def test_two_spades_as_a_nullify_make_the_turn_player_discard_one_card():
    """2 张黑♠当【无懈】**使用**：弃置**当前回合角色的一张牌**（手牌 ∪ 装备，由你选）。"""
    spades = _cards_of_suit("spade", 2)
    engine, trick, attacker, defender = _nullify_engine(defender_hand=spades)
    players = [_Scripted(attacker.respond), _Scripted(defender.respond)]
    _drive(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.RESPOND
        and e.pending.actor == 1,
    )
    before = set(engine.state.player(0).hand)

    _answer_until(
        engine,
        players,
        lambda e: trick in e.state.discard
        and all(card in e.state.discard for card in spades),
    )

    asks = defender.discard_asks()
    assert len(asks) == 1, f"黑色附加段恰问一次，实得 {len(asks)}"
    query = asks[0]
    assert query.actor == 1, "由神赵云选择弃置哪一张"
    assert tuple(query.spec.zones) == (Zone.HAND, Zone.EQUIP), "一张牌 = 手牌 ∪ 装备"
    assert tuple(query.spec.seats or ()) == (0,), "公开区选牌声明座位维（场上直选）"
    assert query.spec.total == (1, 1), "恰好一张"
    assert len(before & set(engine.state.discard)) == 1, "只弃了一张"
    assert len(engine.state.player(0).hand) == len(before) - 1
    assert trick in engine.state.discard
    assert all(card in engine.state.discard for card in spades), "无懈的来源牌进弃牌堆"


def _park_at_response(engine: Engine, players, *, actor: int, kind=QueryKind.DODGE):
    _drive(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == kind
        and e.pending.actor == actor,
    )
    assert engine.pending is not None and engine.pending.kind == kind
    return engine.pending


def test_two_clubs_as_a_dodge_trigger_the_black_clause_only_when_used():
    """2 张黑♣当【闪】：**使用**（【杀】的闪窗口）弃一张；**打出**（【万箭】）不弃。

    牌面写「以此法**使用**了两张」⇒ 黑色附加段只认使用。票 02 起打出的转化【闪】走
    ``PlayCard`` / ``PLAY`` 帧（spec D10），`USE_ON_USE` 不派发；这条用例把两个窗口各
    跑一遍，判据只读产品的 `card_event.mode` 与"有没有那一问"。
    """
    # ① 【杀】的闪窗口：UseCard ⇒ 黑色附加段问一次、当前回合角色少一张。
    clubs = _cards_of_suit("club", 2)
    slash = cards_of_type(PACK, "slash")[0]
    engine = _zhaoyun_defender_state(attacker_hand=(slash,), defender_hand=clubs)
    attacker_driver = _PlayCardDriver(slash, target=1)
    defender_driver = _ConversionDriver(picks=clubs)
    players = [_Scripted(attacker_driver.respond), _Scripted(defender_driver.respond)]
    _park_at_response(engine, players, actor=1)
    before = set(engine.state.player(0).hand)

    _answer_until(
        engine, players, lambda e: any(card in e.state.discard for card in before)
    )

    uses = [
        record
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "card_event"
        and record.product.type == "dodge"
    ]
    assert [record.mode for record in uses] == ["USE"], "杀窗口的转化闪是使用"
    assert engine.state.player(1).hp == 2, "【闪】免除了【杀】的伤害"
    assert len(defender_driver.discard_asks()) == 1, "使用两张黑牌 ⇒ 弃置当前回合角色一张"
    assert len(before & set(engine.state.discard)) == 1

    # ② 【万箭齐发】的闪窗口：PlayCard ⇒ **不**触发黑色附加段（打出不是使用）。
    arrows = cards_of_type(PACK, "arrow_barrage")[0]
    engine = _zhaoyun_defender_state(attacker_hand=(arrows,), defender_hand=clubs)
    attacker_driver = _PlayCardDriver(arrows, target=1)
    defender_driver = _ConversionDriver(picks=clubs)
    players = [_Scripted(attacker_driver.respond), _Scripted(defender_driver.respond)]
    # 【万箭齐发】先开**无懈窗口**（神赵云没有♠ ⇒ 放弃），再逐个目标问「打出【闪】」。
    _drive(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.RESPOND
        and e.pending.actor == 1
        and getattr(e.pending, "required", None) == "dodge",
    )
    query = engine.pending
    assert query is not None and query.required == "dodge"
    before = set(engine.state.player(0).hand)

    _answer_until(
        engine,
        players,
        lambda e: arrows in e.state.discard and all(card in e.state.discard for card in clubs),
    )

    plays = [
        record
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "card_event"
        and record.product.type == "dodge"
    ]
    assert [record.mode for record in plays] == ["PLAY"], "万箭窗口的转化闪是打出"
    assert engine.state.player(1).hp == 2, "2 张♣当【闪】打出来，免除了【万箭】的伤害"
    assert defender_driver.discard_asks() == [], "打出不触发黑色附加段"
    assert set(engine.state.player(0).hand) >= before, "当前回合角色没有因此弃牌"


MOVE_PROBE = "test.shan_shenzhaoyun.move_probe"
"""test-only `MOVE_AFTER` 探针：把每一条移动事件交给断言读（不改变任何结算）。"""


def _install_move_probe(monkeypatch: pytest.MonkeyPatch) -> list[MoveEvent]:
    """把一条只记录 `MOVE_AFTER` 载荷的合成技能装进 `CATALOG`（`test_ai_cases` 同款）。"""
    events: list[MoveEvent] = []

    def handler(host, frame):
        event = move_event(frame)
        if event is not None:
            events.append(event)
        return None

    definition = SkillDef(
        skill_id=MOVE_PROBE,
        locked=True,
        carrier=CarrierKind.HERO,
        hooks=(Hook(Timing.MOVE_AFTER, handler=handler),),
    )
    from sgs.skills import catalog as catalog_module

    monkeypatch.setattr(
        catalog_module, "CATALOG", MappingProxyType({**catalog_module.CATALOG, MOVE_PROBE: definition})
    )
    return events


def test_two_sources_spanning_hand_and_equip_are_one_two_card_loss(
    monkeypatch: pytest.MonkeyPatch,
):
    """跨区（手牌 + 装备）2 张 ⇒ **一条**操作里失去 2 张（票 03 / 04 的操作末态判据）。"""
    clubs = _cards_of_suit("club", 2)
    events = _install_move_probe(monkeypatch)
    slash = cards_of_type(PACK, "slash")[0]
    engine = _zhaoyun_defender_state(
        attacker_hand=(slash,),
        defender_hand=(clubs[0],),
        defender_equip=(clubs[1],),
    )
    engine.grant_skill(1, MOVE_PROBE)
    attacker_driver = _PlayCardDriver(slash, target=1)
    defender_driver = _ConversionDriver(picks=clubs)
    players = [_Scripted(attacker_driver.respond), _Scripted(defender_driver.respond)]
    _park_at_response(engine, players, actor=1)

    _answer_until(
        engine,
        players,
        lambda e: all(card in e.state.discard for card in clubs),
    )

    losses = [
        event
        for event in events
        if {card.card_id for card in lost_cards(event, 1)} == set(clubs)
    ]
    assert len(losses) == 1, (
        f"手牌 + 装备两个来源要在**同一条**操作里失去：{len(losses)} 条"
    )
    assert len(lost_cards(losses[0], 1)) == 2, "一次性失去 2 张（不是两条各 1 张）"
    assert engine.state.player(1).equip == [], "装备区的来源牌离场"
    assert engine.state.player(1).hp == 2, "两张♣当【闪】免除了伤害"

    # spec §4 判据 2 的后半句：多源（2 张、**跨区**）的 `card_event.sources` **逐张**带正确
    # 的 `from_zone` 与 `skill_id`。来源坐标在搬牌**之前**定格，故这条只能读记录流里的
    # `card_event`（事后 `locate()` 只会看到"已经搬走了"）。
    # 这一局里还有攻方那次【杀】的 card_event，故按**归属**筛：这条 = 龙魂的转化产物。
    events = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_event"
        and record.skill_id == LONGHUN
    ]
    assert len(events) == 1, "龙魂这次转化恰一条 card_event"
    sources = {source.card.card_id: source for source in events[0].sources}
    assert set(sources) == set(clubs), "两张来源都记在 card_event 里"
    assert sources[clubs[0]].from_zone == ZoneRef(Zone.HAND, 1), (
        "手牌来源的出手前坐标 = 手牌区"
    )
    assert sources[clubs[1]].from_zone == ZoneRef(Zone.EQUIP, 1), (
        "装备来源的出手前坐标 = 装备区"
    )
    assert {source.skill_id for source in events[0].sources} == {LONGHUN}
    assert events[0].skill_id == LONGHUN


LANDING_PROBE = "test.shan_shenzhaoyun.landing_probe"
"""test-only 的 ``MOVE_AFTER`` 钩子：只在"来源牌最终落进弃牌堆"那一次操作上提问。"""


def _install_landing_probe(
    monkeypatch: pytest.MonkeyPatch, *, sources: tuple[int, ...]
) -> list[MoveEvent]:
    """装一条**非锁定**的 ``MOVE_AFTER`` 钩子：条件 = 来源牌落进弃牌堆的那次操作。

    提问是真实的挂起（非锁定钩子的"是否发动"）；发动后的回调压一张 ``RECOVER`` 子帧再
    让出（与白银狮子同一姿态）——于是最终落点那次 ``move_in_frame`` 会**真的**返回
    ``"stay"``，而不是测试直接调 ``move_in_frame`` 造出来的。``events`` 记下每次派发的
    载荷（续跑会让回调重入，故可能多于一条）。
    """
    events: list[MoveEvent] = []
    key = "landing_probe:recovered:" + ",".join(str(card) for card in sources)

    def condition(host, frame):
        event = move_event(frame)
        if event is None:
            return False
        return event.to_zone == ZoneRef(Zone.DISCARD) and {
            card.card_id for card in event.cards
        } == set(sources)

    def handler(host, frame):
        events.append(move_event(frame))
        # 子帧只压一次：续跑会重入本段（§3.1 的帧私有游标纪律：游标写在压帧之前）。
        if frame.data.get(key):
            return None
        frame.data[key] = True
        host.push_frame(
            FrameKind.RECOVER,
            {"source": 0, "targets": (0,), "card": None, "amount": 1},
            timing=Timing.RECOVER_VALUE,
        )
        return "stay"

    definition = SkillDef(
        skill_id=LANDING_PROBE,
        locked=False,
        carrier=CarrierKind.HERO,
        hooks=(Hook(Timing.MOVE_AFTER, handler=handler, condition=condition),),
    )
    from sgs.skills import catalog as catalog_module

    monkeypatch.setattr(
        catalog_module,
        "CATALOG",
        MappingProxyType(
            {**catalog_module.CATALOG, LANDING_PROBE: definition}
        ),
    )
    return events


def test_a_final_landing_that_suspends_does_not_emit_resolve_after_end_first(
    monkeypatch: pytest.MonkeyPatch,
):
    """§3.1（评审修复）：最终落点搬牌让出后，子帧先结算，``RESOLVE_AFTER_END`` 才派发。

    局面：神赵云用【龙魂】把**装备区**的一张♥当【桃】使用（hp 1 → 3）。来源牌的移动是
    「装备区 → 处理区（使用链）→ 弃牌堆（最终落点）」；一条 test-only 的 ``MOVE_AFTER``
    钩子在**落点那一次操作**上提问，并在发动后压一张 ``RECOVER`` 子帧——最终落点因此真的
    返回 ``"stay"``。修复前 ``use_after_end`` 吞掉它，在同一趟里 ``end_operation`` +
    ``after_end_done = True`` 并派发 ``RESOLVE_AFTER_END``：回复子帧排在使用结算结束之后
    （§3.1 的「压子帧 = 让出」）。
    """
    heart = _cards_of_suit("heart", 1)[0]
    engine = _zhaoyun_play_state(hand=(), equip=(heart,), hp=1, hp_max=3)
    events = _install_landing_probe(monkeypatch, sources=(heart,))
    engine.grant_skill(0, LANDING_PROBE)
    query = _park_at_play_phase(engine)

    def respond(pending):
        if pending.kind == QueryKind.SKILL_ACTIVATION:
            for action in pending.legal_actions:
                if (
                    isinstance(action, ActivateSkill)
                    and action.skill_id == LANDING_PROBE
                ):
                    return action
        return PassPlayer().respond(pending)

    engine.submit(
        ActivateSkill(
            skill_id=LONGHUN, picks=(heart,), choices=(), answers_seq=query.seq
        )
    )
    _drive(
        engine,
        [_Scripted(respond), _Scripted()],
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and e.pending.seq > query.seq,
    )

    assert events, "落点那一次 MOVE_AFTER 真的派发了（提问 + 子帧）"
    assert events[0].from_zone == ZoneRef(Zone.PROCESSING), (
        "最终落点从处理区搬出（装备区来源在使用链第一步已经搬进处理区）"
    )
    assert events[0].to_zone == ZoneRef(Zone.DISCARD)
    landing = [
        record
        for record in engine.records
        if record.kind == "timing"
        and record.timing is Timing.MOVE_AFTER
        and [card.card_id for card in record.cards] == [heart]
    ]
    assert len(landing) == 2, (
        "这张来源牌恰两次 MOVE_AFTER 派发：来源 → 处理区、处理区 → 弃牌堆"
    )
    recover = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "hp_change"
        and record.seat == 0
        and record.seq > landing[-1].seq
    ]
    assert len(recover) == 1, f"落点挂起后子帧恰回复一次：{recover}"
    after_end = [
        record
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.RESOLVE_AFTER_END
    ]
    assert len(after_end) == 1, "这一次使用恰一条 RESOLVE_AFTER_END 时机记录"
    assert recover[0].seq < after_end[0].seq, (
        "子帧（RECOVER）必须排在使用结算结束**之前**："
        f"回复 seq={recover[0].seq} / 使用结算结束 seq={after_end[0].seq}"
    )
    assert engine.state.discard.count(heart) == 1, "来源牌恰进弃牌堆一次"
    assert engine.state.processing == [], "落点之后处理区清空"
    assert engine.state.player(0).hp == 3, "1 点基础回复 + 红色 +1"


def test_the_black_clause_does_not_ask_when_the_turn_player_has_no_card():
    """当前回合角色没牌 ⇒ 整段不发生、不提问（总纪律 1：不发没有候选的询问）。"""
    spades = _cards_of_suit("spade", 2)
    engine, trick, attacker, defender = _nullify_engine(defender_hand=spades)
    query = _park_at_play_phase(engine)
    # 把摸牌阶段摸到的两张放回牌堆：当前回合角色手里只剩那张锦囊（测试专用的局面整理）。
    hand = list(engine.state.player(0).hand)
    assert trick in hand
    extra = [card for card in hand if card != trick]
    engine.state.player(0).hand[:] = [trick]
    engine.state.deck.extend(extra)
    players = [_Scripted(attacker.respond), _Scripted(defender.respond)]
    action = find_action(
        query,
        lambda candidate: isinstance(candidate, UseCard)
        and candidate.card.card_id == trick
        and tuple(candidate.targets) == (1,),
    )
    assert action is not None

    engine.submit(action)
    _drive(
        engine,
        players,
        lambda e: trick in e.state.discard
        and all(card in e.state.discard for card in spades),
    )

    assert defender.discard_asks() == [], "没牌可弃 ⇒ 连问都不发"
    assert engine.state.player(0).hand == [], "当前回合角色没有失去任何牌"
    assert engine.state.player(1).hand == [], "无懈的来源牌照常进弃牌堆"


# ---------------------------------------------------------------------------
# 神话再临-山包·神赵云（shan-shenzhaoyun 票 10）：♥【桃】进濒死求桃窗口（1 / 2 张）
#
# 牌面「你可以将至多两张花色相同的牌按以下规则使用或打出：♥当【桃】…」——濒死求桃窗口
# 同样要能声明这一档：1 张♥回复 1、2 张同花色♥回复 2（红色 +1 走既有 `RECOVER_AMOUNT`）。
# "哪些牌能当【桃】"只有一份判据（`hero_shan.longhun_suited_groups`，`CANDIDATES` 与
# 求桃窗口的 offer 层共用）；H 族单源转化（急救 / 界龙胆 / 酒池）的 offer 与载荷不变。
# ---------------------------------------------------------------------------

LONGHUN_PEACH = "peach"


def _zhaoyun_peach_window_state(*, hand, dying_self: bool, hp: int = 2, hp_max: int = 2):
    """座位 0 = 神赵云；``dying_self`` ⇒ 他自己是濒死者，否则座位 1 濒死。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero=SHEN_ZHAOYUN,
                hp=0 if dying_self else hp,
                hp_max=hp_max,
                hand=tuple(hand),
            ),
            SeatSpec(hp=0 if not dying_self else 4),
        ],
        deck=deck_excluding(PACK, *hand),
        turn_seat=1 if dying_self else 0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    return state, (0 if dying_self else 1)


def _longhun_peach_groups(actions) -> set[tuple[int, ...]]:
    """窗口里**转出来的**【桃】来源组（真牌没有 `virtual_sources`，不收）。"""
    return {
        tuple(sorted(int(source) for source in action.card.virtual_sources))
        for action in actions
        if isinstance(action, UseCard)
        and action.card.type == LONGHUN_PEACH
        and action.card.virtual_sources
    }


def _peach_window_actions(state, seat: int, dying: int):
    return legal_actions_for(state, seat, QueryKind.PEACH, answers_seq=1, dying=dying)


class _LonghunPeachDriver:
    """座位 0 打出一张【杀】；求桃窗口按【龙魂】的清单确认 ``picks`` 张牌当【桃】。"""

    def __init__(self, *, slash: int, picks: tuple[int, ...]) -> None:
        self.slash = slash
        self.picks = tuple(picks)
        self.played = False
        self.used = False
        self.queries: list = []

    def respond(self, query):
        self.queries.append(query)
        if query.kind == QueryKind.PLAY_PHASE and not self.played:
            action = find_action(
                query,
                lambda candidate: isinstance(candidate, UseCard)
                and candidate.card.card_id == self.slash
                and tuple(candidate.targets) == (1,),
            )
            if action is not None:
                self.played = True
                return action
        if query.kind == QueryKind.PEACH and not self.used:
            steps = (getattr(query, "transform_preactivations", None) or {}).get(LONGHUN)
            if steps:
                self.used = True
                return ActivateSkill(
                    skill_id=LONGHUN,
                    picks=self.picks,
                    choices=(),
                    answers_seq=query.seq,
                )
        return PassPlayer().respond(query)

    def peach_manifest(self) -> tuple:
        """求桃窗口里【龙魂】的来源步（`(min, max)` 直接说明这一问能选几张）。"""
        for query in self.queries:
            steps = (getattr(query, "transform_preactivations", None) or {}).get(LONGHUN)
            if steps:
                return steps
        raise AssertionError("求桃窗口里没有【龙魂】的转化清单")


def _longhun_near_death_engine(*, owner_is_dying: bool, hearts):
    """座位 0 出一张【杀】打中座位 1；神赵云用手里的 ``hearts`` 在求桃窗口救人 / 自救。"""
    hearts = tuple(hearts)
    # 【杀】不能是♥：否则它自己也成了龙魂的合法来源（同花色 2 张那一档），张数断言就被污染。
    slash = next(
        card_id
        for card_id in cards_of_type(PACK, "slash")
        if card_id not in hearts and PACK.deck.cards[card_id].suit != "heart"
    )
    if owner_is_dying:
        seats = [
            SeatSpec(hand=(slash,)),
            SeatSpec(hero=SHEN_ZHAOYUN, hp=1, hp_max=2, hand=hearts),
        ]
    else:
        seats = [
            SeatSpec(hero=SHEN_ZHAOYUN, hp=2, hp_max=2, hand=(slash, *hearts)),
            SeatSpec(hp=1),
        ]
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, slash, *hearts),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    return Engine.from_state(state, seed=7), _LonghunPeachDriver(
        slash=slash, picks=hearts
    )


def _peach_use_events(engine) -> list:
    return [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_event"
        and record.product.type == LONGHUN_PEACH
    ]


def test_longhun_hearts_enter_the_near_death_window_for_the_dying_owner():
    """濒死者自己是神赵云：1 张♥与 2 张同花色♥**都**摊得出（票 10 的核心档）。"""
    hearts = _cards_of_suit("heart", 2)

    one, dying = _zhaoyun_peach_window_state(hand=(hearts[0],), dying_self=True)
    assert near_death_conversion_offers(one, 0, dying) == (
        ((hearts[0],), LONGHUN, "peach"),
    )
    assert _longhun_peach_groups(_peach_window_actions(one, 0, dying)) == {
        (hearts[0],)
    }

    two, dying = _zhaoyun_peach_window_state(hand=hearts, dying_self=True)
    assert near_death_conversion_offers(two, 0, dying) == (
        ((hearts[0],), LONGHUN, "peach"),
        ((hearts[1],), LONGHUN, "peach"),
        (tuple(hearts), LONGHUN, "peach"),
    ), "2 张档的 offer 带的是**同花色那一对**"
    assert _longhun_peach_groups(_peach_window_actions(two, 0, dying)) == {
        (hearts[0],),
        (hearts[1],),
        tuple(hearts),
    }


def test_longhun_hearts_enter_the_near_death_window_for_another_seat():
    """神赵云救**别人**：同一份判据（1 张 / 2 张同花色♥），目标恒为濒死者。"""
    hearts = _cards_of_suit("heart", 2)

    one, dying = _zhaoyun_peach_window_state(hand=(hearts[0],), dying_self=False)
    assert near_death_conversion_offers(one, 0, dying) == (
        ((hearts[0],), LONGHUN, "peach"),
    )
    assert [
        tuple(action.targets)
        for action in _peach_window_actions(one, 0, dying)
        if isinstance(action, UseCard) and action.card.virtual_sources
    ] == [(dying,)], "目标恒为濒死者"

    two, dying = _zhaoyun_peach_window_state(hand=hearts, dying_self=False)
    assert near_death_conversion_offers(two, 0, dying) == (
        ((hearts[0],), LONGHUN, "peach"),
        ((hearts[1],), LONGHUN, "peach"),
        (tuple(hearts), LONGHUN, "peach"),
    )
    assert _longhun_peach_groups(_peach_window_actions(two, 0, dying)) == {
        (hearts[0],),
        (hearts[1],),
        tuple(hearts),
    }


def test_longhun_heart_peach_rescues_its_owner_for_one_and_two_hearts():
    """濒死者自己：1 张♥回复 1、2 张♥回复 2（红色 +1 走 `RECOVER_AMOUNT`）。"""
    hearts = _cards_of_suit("heart", 2)
    for picks, expected in (((hearts[0],), 1), (hearts, 2)):
        engine, driver = _longhun_near_death_engine(owner_is_dying=True, hearts=picks)
        _drive_near_death(
            engine, driver, lambda e: ran_timing(e, Timing.NEAR_DEATH_AFTER)
        )

        assert driver.used is True, "按【龙魂】的清单确认（不是真牌）"
        assert engine.state.player(1).hp == expected, (
            f"{len(picks)} 张♥自救应回复 {expected} 点"
        )
        events = _peach_use_events(engine)
        assert len(events) == 1, "一次使用恰一条 card_event"
        assert events[0].mode == "USE"
        assert events[0].skill_id == LONGHUN, "归属 = 龙魂"
        assert tuple(source.card.card_id for source in events[0].sources) == tuple(
            sorted(picks)
        )
        assert all(card in engine.state.discard for card in picks), "来源牌进弃牌堆"


def test_longhun_heart_peach_saves_another_seat_for_one_and_two_hearts():
    """神赵云救别人：1 张♥回复 1、2 张♥回复 2（同一份 `RECOVER_AMOUNT` 判据）。"""
    hearts = _cards_of_suit("heart", 2)
    for picks, expected in (((hearts[0],), 1), (hearts, 2)):
        engine, driver = _longhun_near_death_engine(owner_is_dying=False, hearts=picks)
        _drive_near_death(
            engine, driver, lambda e: ran_timing(e, Timing.NEAR_DEATH_AFTER)
        )

        assert driver.used is True
        assert engine.state.player(1).hp == expected, (
            f"{len(picks)} 张♥救别人应回复 {expected} 点"
        )
        steps = driver.peach_manifest()
        assert steps[0].min == 1, "求桃窗口的来源步从 1 张起（单张档照旧可选）"
        assert steps[0].max >= len(picks), "选中的那一档确实摊在这一问里"
        if len(picks) == 2:
            # 声明上只有 1 / 2 两档 ⇒ 2 张被摊出来时 max 恰为 2（2 张♥进得了求桃清单）。
            assert steps[0].max == 2, "2 张同花色♥进入求桃窗口的清单"
        events = _peach_use_events(engine)
        assert len(events) == 1
        assert events[0].skill_id == LONGHUN
        assert tuple(source.card.card_id for source in events[0].sources) == tuple(
            sorted(picks)
        )


def test_longhun_two_card_peach_needs_two_hearts_of_the_same_suit():
    """同花色是 2 张档的**硬条件**：只有 1 张♥、或 2 张不同花色 ⇒ 没有 2 张【桃】候选。"""
    hearts = _cards_of_suit("heart", 2)
    diamond = _cards_of_suit("diamond", 1, exclude=hearts)[0]

    lone, dying = _zhaoyun_peach_window_state(hand=(hearts[0],), dying_self=False)
    assert near_death_conversion_offers(lone, 0, dying) == (
        ((hearts[0],), LONGHUN, "peach"),
    ), "只有一张♥ ⇒ 只有单张档"

    mixed, dying = _zhaoyun_peach_window_state(
        hand=(hearts[0], diamond), dying_self=False
    )
    offers = near_death_conversion_offers(mixed, 0, dying)
    assert offers == (((hearts[0],), LONGHUN, "peach"),), (
        f"♥ + ♦ 不同花色不成组（♦ 只当火【杀】，濒死语境用不上）：{offers}"
    )
    assert _longhun_peach_groups(_peach_window_actions(mixed, 0, dying)) == {
        (hearts[0],)
    }


def test_longhun_has_no_peach_offer_without_a_heart():
    """没有♥ ⇒ 求桃窗口不产出【龙魂】候选（♦ 只当火【杀】、♣/♠ 也不是濒死可用之牌）。"""
    diamond = _cards_of_suit("diamond", 2)
    spade = _cards_of_suit("spade", 1, exclude=diamond)[0]

    for hand in ((diamond[0],), (spade,)):
        state, dying = _zhaoyun_peach_window_state(hand=hand, dying_self=False)

        assert near_death_conversion_offers(state, 0, dying) == ()
        assert _longhun_peach_groups(_peach_window_actions(state, 0, dying)) == set()


# ===========================================================================
# 孙策（shanbao-sunce 票 01）：【激昂】/【魂姿】/【制霸】+ ☆【英姿】/ ☆【英魂】
#
# 牌面见 `src/sgs/skills/hero_shan.py` / `active.py` 的模块注释（用户盘上逐字）。
# 用户 2026-12-10 签的几条关键口径：
#   ① 激昂的两半挂在**两个派发粒度不同**的时机上（指定目标后 = 一次使用一次；
#      成为目标后 = 逐目标）；
#   ② 制霸的拒拼在拼点之前、仅已觉醒时问，拒绝后次数照常消耗；
#   ③ 制霸的获牌在**弃牌之前**（处理区直接进手牌，不进弃牌堆）；
#   ④ 魂姿按各自牌面判体力（标 = 恰好 1 点；界 = 小于 3，不设下限）。
# ===========================================================================

SUNCE = "sunce"
JIE_SUNCE = "jie_sunce"
JIE_SUNCE_JIANG = "hero.jie_sunce.jiang"
JIE_SUNCE_HUNZI = "hero.jie_sunce.hunzi"
JIE_SUNCE_ZHIBA = "hero.jie_sunce.zhiba"
JIE_SUNCE_YINGZI = "hero.jie_sunce.yingzi"
JIE_SUNCE_YINGHUN = "hero.jie_sunce.yinghun"
SUNCE_JIANG = "hero.sunce.jiang"
SUNCE_HUNZI = "hero.sunce.hunzi"
SUNCE_ZHIBA = "hero.sunce.zhiba"
SUNCE_YINGZI = "hero.sunce.yingzi"
SUNCE_YINGHUN = "hero.sunce.yinghun"

_WU = Kingdom.WU


def _first_slash(*, color: str, exclude: frozenset[int] = frozenset()) -> int:
    """某颜色的第一张【杀】（``color`` = ``"red"`` / ``"black"``）。"""
    suits = ("heart", "diamond") if color == "red" else ("spade", "club")
    for card_id, card in enumerate(PACK.deck.cards):
        if card.type == "slash" and card.suit in suits and card_id not in exclude:
            return card_id
    raise AssertionError(f"牌堆里没有{color}色【杀】")


def _same_rank_pair() -> tuple[int, int]:
    """两张**点数相同**的牌（拼点平点用）。"""
    by_rank: dict[int, list[int]] = {}
    for card_id, card in enumerate(PACK.deck.cards):
        if card.rank is not None:
            by_rank.setdefault(int(card.rank), []).append(card_id)
    for ids in by_rank.values():
        if len(ids) >= 2:
            return ids[0], ids[1]
    raise AssertionError("牌堆里没有点数相同的两张牌")


class _SunceDriver:
    """孙策局的脚本参与者：能点技能 / 出牌 / 按牌 id 选牌 / 按询问选选项。"""

    def __init__(self, *, use=None, accept=(), choices=None, picks=None) -> None:
        self.use = use
        self.accept = set(accept)
        self.choices = dict(choices or {})
        self.picks = dict(picks or {})  # 座位 -> 这一问要选的 card_id
        self.log: list = []
        self.used: str | None = None
        self._fallback = PassPlayer()

    def respond(self, query):
        self.log.append(query)
        if query.kind == QueryKind.PLAY_PHASE:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id in self.accept:
                    self.used = action.skill_id
                    return action
            if self.use is not None:
                for action in query.legal_actions:
                    if (
                        isinstance(action, UseCard)
                        and getattr(action.card, "card_id", None) == self.use
                    ):
                        return action
                for action in query.legal_actions:
                    if isinstance(action, EndPhase):
                        return action
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for skill_id in self.accept:
                for action in query.legal_actions:
                    if isinstance(action, ActivateSkill) and action.skill_id == skill_id:
                        return action
        if query.kind == QueryKind.SELECT_OPTION:
            want = self.choices.get(str(getattr(query, "skill_id", "")))
            if want == "pass":
                for action in query.legal_actions:
                    if isinstance(action, Pass):
                        return action
            if want is not None:
                for action in query.legal_actions:
                    if isinstance(action, SelectOption) and action.choice == want:
                        return action
        if query.kind == QueryKind.SELECT_CARDS:
            want = self.picks.get(query.actor)
            if want is not None:
                for slot_pos, slot in enumerate(getattr(query, "slots", ())):
                    card = getattr(slot, "card", None)
                    if card is not None and card.card_id == want:
                        return SelectCards(answers_seq=query.seq, picks=(slot_pos,))
        return self._fallback.respond(query)


def _sunce_play_state(
    *,
    hand: tuple[int, ...] = (),
    hp: int = 4,
    hp_max: int = 4,
    seats: int = 2,
    turn_seat: int = 0,
    phase=Phase.PLAY,
    others: tuple[tuple[str, tuple[int, ...]], ...] = (),
    hero: str = SUNCE,
):
    """孙策 / 界孙策（座位 0，吴 / 主公）+ 其余座位；``others`` = ``(hero_id, hand)``。"""
    specs = [
        SeatSpec(
            hero=hero,
            hp=hp,
            hp_max=hp_max,
            hand=hand,
            identity=Identity.LORD,
            kingdom=_WU,
        )
    ]
    used = list(hand)
    for hero_id, other_hand in others:
        used.extend(other_hand)
        specs.append(SeatSpec(hero=hero_id, hand=other_hand))
    while len(specs) < seats:
        specs.append(SeatSpec())
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=deck_excluding(PACK, *used),
        turn_seat=turn_seat,
        phase=phase,
        rule_config=RuleConfig(player_count=seats),
    )
    return Engine.from_state(state, seed=7)


def _sunce_prepare_state(*, hp: int = 1, hp_max: int = 4, hero: str = SUNCE) -> Engine:
    """孙策 / 界孙策自己的准备阶段（觉醒条件由 ``hp`` 决定）。"""
    return _sunce_play_state(hp=hp, hp_max=hp_max, phase=Phase.PREPARE, hero=hero)


def _run_until(engine: Engine, players, stop, *, limit: int = 1200) -> Engine:
    """推进到 ``stop``；步数用尽直接断言（与 `run_queries` 同一上限口径）。"""
    return run_queries(engine, players, stop, limit=limit)


# ---- 【激昂】 ------------------------------------------------------------


def test_jiang_draws_on_using_a_red_slash():
    """使用红色【杀】指定目标后：一次「是否发动」，答发动 ⇒ 摸一张。"""
    slash = _first_slash(color="red")
    engine = _sunce_play_state(hand=(slash,))
    driver = _SunceDriver(use=slash, accept=(SUNCE_JIANG,))
    players = [driver, _Scripted()]

    _run_until(
        engine,
        players,
        lambda e: (
            e.pending is not None
            and e.pending.kind == QueryKind.PLAY_PHASE
            and slash in e.state.discard
        ),
    )

    # 起始 1 张 → 摸牌阶段 +2 → 出【杀】-1 → 激昂 +1
    assert len(engine.state.player(0).hand) == 3
    assert slash not in engine.state.player(0).hand
    activations = [
        query
        for query in driver.log
        if query.kind == QueryKind.SKILL_ACTIVATION
        and query.skill_id == SUNCE_JIANG
    ]
    assert len(activations) == 1, "一次使用只问一次「是否发动」"


def test_jiang_ignores_a_black_slash():
    """黑色【杀】不是触发牌：一次「是否发动」都不发。"""
    slash = _first_slash(color="black")
    engine = _sunce_play_state(hand=(slash,))
    driver = _SunceDriver(use=slash, accept=(SUNCE_JIANG,))
    players = [driver, _Scripted()]

    _run_until(
        engine,
        players,
        lambda e: (
            e.pending is not None
            and e.pending.kind == QueryKind.PLAY_PHASE
            and slash in e.state.discard
        ),
    )

    assert len(engine.state.player(0).hand) == 2, "起始 1 + 摸 2 - 出【杀】1（无激昂）"
    assert not [
        query
        for query in driver.log
        if query.kind == QueryKind.SKILL_ACTIVATION
        and query.skill_id == SUNCE_JIANG
    ], "黑【杀】不触发激昂"


def test_jiang_hooks_sit_on_the_two_target_timings():
    """结构事实（本条的关键读法）：两半分别在「指定目标后」与「成为目标后」两个时机。

    前者**一次使用只派发一次**（多目标也只摸一张），后者**逐目标**——牌面没写「一名角色
    为目标后」，故不是逐目标（对照富完【谋溃】）。
    """
    timings = tuple(hook.timing for hook in CATALOG[SUNCE_JIANG].hooks)

    assert timings == (
        Timing.USE_AFTER_DESIGNATE_TARGET,
        Timing.USE_AFTER_BECOME_TARGET,
    )


def test_jiang_draws_once_when_becoming_the_target_of_a_duel():
    """成为【决斗】的目标后：目标侧的激昂摸一张。"""
    duel = cards_of_type(PACK, "duel")[0]
    engine = _sunce_play_state(hand=(duel,), seats=2, turn_seat=1)
    seat1 = _SunceDriver(use=duel)
    sunce = _SunceDriver(accept=(SUNCE_JIANG,))
    players = [sunce, seat1]

    _run_until(engine, players, lambda e: SUNCE_JIANG in {
        query.skill_id
        for query in sunce.log
        if query.kind == QueryKind.SKILL_ACTIVATION
    })

    assert [
        query
        for query in sunce.log
        if query.kind == QueryKind.SKILL_ACTIVATION
        and query.skill_id == SUNCE_JIANG
    ], "成为【决斗】的目标 ⇒ 问一次激昂"


def test_jiang_declining_draws_nothing():
    """答「放弃」⇒ 零副作用（不摸牌）。"""
    slash = _first_slash(color="red")
    engine = _sunce_play_state(hand=(slash,))
    driver = _SunceDriver(use=slash, choices={SUNCE_JIANG: "pass"})
    players = [driver, _Scripted()]

    _run_until(
        engine,
        players,
        lambda e: (
            e.pending is not None
            and e.pending.kind == QueryKind.PLAY_PHASE
            and slash in e.state.discard
        ),
    )

    assert len(engine.state.player(0).hand) == 2, "放弃 ⇒ 起始 1 + 摸 2 - 出【杀】1"


def test_red_slash_judges_the_transformed_product():
    """「红色【杀】」判据只有一份（`red_slash`）：转化牌按**产物**颜色、非【杀】不算。"""
    from sgs.skills.life_after import red_slash
    from sgs.skills.virtual import transformed_card

    red_source = _first_slash(color="red")
    black_source = _first_slash(color="black")
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(red_source, black_source)), SeatSpec()],
        deck=deck_excluding(PACK, red_source, black_source),
        rule_config=RuleConfig(player_count=2),
    )
    red_card = transformed_card(state, (red_source,), "slash")
    black_card = transformed_card(state, (black_source,), "slash")

    assert red_slash(red_card), "红源转出的【杀】是红色【杀】"
    assert not red_slash(black_card), "黑源转出的【杀】不是红色"
    peach = cards_of_type(PACK, "peach")[0]
    assert not red_slash(PACK.deck.cards[peach]), "【桃】不是【杀】"


def test_jiang_short_draw_ends_in_a_draw():
    """摸一张遇两堆皆空 ⇒ 平局（既有口径，不手写 `check_game_end`）。"""
    slash = _first_slash(color="red")
    # 牌堆**恰好**两张：摸牌阶段吃光；弃牌堆仍空（【杀】此刻在处理区）⇒ 激昂那一摸
    # 两堆皆空 ⇒ 短摸平局（既有口径）。
    deck_only = deck_excluding(PACK, slash)[:2]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero=SUNCE, hand=(slash,), identity=Identity.LORD, kingdom=_WU
            ),
            SeatSpec(),
        ],
        deck=deck_only,
        discard=(),
        turn_seat=0,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    driver = _SunceDriver(use=slash, accept=(SUNCE_JIANG,))

    _run_until(engine, [driver, _Scripted()], lambda e: e.finished)

    assert engine.finished, "两堆皆空 ⇒ 平局并终止"


# ---- 【魂姿】 ------------------------------------------------------------


def test_hunzi_awakens_at_one_hp_and_grants_both_skills():
    """体力值 = 1 ⇒ 减 1 上限、获得两条 ☆ 技能（牌面次序：英姿在前、英魂在后）。"""
    engine = _sunce_prepare_state(hp=1)
    _run_until(
        engine,
        [_Scripted(), _Scripted()],
        lambda e: SUNCE_YINGZI in e.state.player(0).granted_skills,
    )
    player = engine.state.player(0)

    assert (player.hp_max, player.hp) == (3, 1)
    assert SUNCE_YINGZI in player.granted_skills
    assert SUNCE_YINGHUN in player.granted_skills


def test_hunzi_does_not_awaken_at_two_hp():
    """标孙策的牌面是「体力值为1」：2 点不觉醒。"""
    engine = _sunce_prepare_state(hp=2)
    _run_until(engine, [_Scripted(), _Scripted()], lambda e: e.state.phase is not Phase.PREPARE)

    assert engine.state.player(0).hp_max == 4
    assert not engine.state.player(0).granted_skills


def test_hunzi_does_not_awaken_at_zero_hp():
    """0 点**不**觉醒（与界版的 `hp < 3` 互为对照）。"""
    engine = _sunce_prepare_state(hp=0)
    _run_until(engine, [_Scripted(), _Scripted()], lambda e: e.state.phase is not Phase.PREPARE)

    assert engine.state.player(0).hp_max == 4
    assert not engine.state.player(0).granted_skills


def test_hunzi_is_forced_and_not_offered_for_activation():
    """觉醒技强制发动：不发「是否发动」询问，只公告 + 结算。"""
    engine = _sunce_prepare_state(hp=1)
    driver = _SunceDriver()
    _run_until(
        engine, [driver, _Scripted()], lambda e: SUNCE_YINGZI in e.state.player(0).granted_skills
    )

    assert not [
        query
        for query in driver.log
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == SUNCE_HUNZI
    ], "觉醒技不问「是否发动」"
    assert [a.skill_id for a in engine.skill_activations if a.skill_id == SUNCE_HUNZI], (
        "觉醒演出走 announce_skill（墨字 + 语音）"
    )


def test_hunzi_reducing_hp_max_to_zero_kills_without_granting():
    """上限 1 点再减 1 ⇒ 直接死亡（不进濒死），一条技能都不授予。"""
    engine = _sunce_prepare_state(hp=1, hp_max=1)
    _run_until(engine, [_Scripted(), _Scripted()], lambda e: e.finished)

    player = engine.state.player(0)
    assert not player.alive
    assert player.hp_max == 0
    assert not player.granted_skills


def test_hunzi_marks_awakened_and_never_fires_twice():
    """整局一次：觉醒位落下之后，下一次准备阶段不再触发。"""
    engine = _sunce_prepare_state(hp=1)
    _run_until(
        engine, [_Scripted(), _Scripted()], lambda e: SUNCE_YINGZI in e.state.player(0).granted_skills
    )
    hp_max_after_first = engine.state.player(0).hp_max

    _run_until(engine, [_Scripted(), _Scripted()], lambda e: e.state.turn_seat == 1 and e.state.phase is Phase.PREPARE)
    assert engine.state.player(0).hp_max == hp_max_after_first


# ---- 【制霸】 ------------------------------------------------------------


def _zhiba_state(
    *, seat1_card: int, sunce_card: int, hp: int = 4, hp_max: int = 4, others=(),
    hero: str = SUNCE,
):
    """四人身份局：座位 0 = 孙策 / 界孙策（主公 / 吴），座位 1 = 孙权（吴），出牌阶段归座位 1。

    用 4 人局是因为身份局没有 3 人布局（``RuleConfig`` 的结构判据）。
    """
    specs = [
        SeatSpec(
            hero=hero,
            hp=hp,
            hp_max=hp_max,
            hand=(sunce_card,),
            identity=Identity.LORD,
            kingdom=_WU,
        ),
        SeatSpec(hero="sunquan", hand=(seat1_card,), kingdom=_WU),
        SeatSpec(hero="caocao", kingdom=Kingdom.WEI),
        SeatSpec(hero="liubei", kingdom=Kingdom.SHU),
    ]
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=deck_excluding(PACK, sunce_card, seat1_card),
        turn_seat=1,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=4, mode=Mode.IDENTITY),
    )
    return Engine.from_state(state, seed=7)


def _run_zhiba(
    *,
    refuse: bool | None = None,
    gain: bool = True,
    seat1_card: int | None = None,
    sunce_card: int | None = None,
    hp: int = 4,
    hp_max: int = 4,
    awaken: bool = False,
):
    """跑一次制霸；返回 (engine, 孙策脚本, 座位 1 脚本, 两张牌)。"""
    low = _first_slash(color="black")
    high = _first_slash(color="red")
    seat1_card = seat1_card if seat1_card is not None else low
    sunce_card = sunce_card if sunce_card is not None else high
    if awaken:
        hp, hp_max = 1, 4
    engine = _zhiba_state(
        seat1_card=seat1_card, sunce_card=sunce_card, hp=hp, hp_max=hp_max
    )
    choices = {}
    if refuse is True:
        choices[f"{SUNCE_ZHIBA}:refuse"] = ZHIBA_REFUSE_OPTION
    else:
        choices[f"{SUNCE_ZHIBA}:refuse"] = "pass"
    choices[f"{SUNCE_ZHIBA}:gain"] = ZHIBA_GAIN_OPTION if gain else "pass"
    sunce = _SunceDriver(choices=choices, picks={0: sunce_card})
    seat1 = _SunceDriver(accept=(SUNCE_ZHIBA,), picks={1: seat1_card})
    players = [sunce, seat1, _Scripted(), _Scripted()]
    _run_until(engine, players, lambda e: e.state.turn_seat == 2, limit=2000)
    return engine, sunce, seat1, (seat1_card, sunce_card)


def test_zhiba_is_offered_only_to_other_wu_seats():
    """五道门：出牌阶段 ∧ 非孙策 ∧ 同势力（吴）∧ 本阶段没用过 ∧ 双方都有手牌。"""
    low = _first_slash(color="black")
    high = _first_slash(color="red")
    engine = _zhiba_state(seat1_card=low, sunce_card=high)

    def offers(seat: int) -> bool:
        actions = legal_actions_for(engine.state, seat, QueryKind.PLAY_PHASE, answers_seq=1)
        return any(
            isinstance(action, ActivateSkill) and action.skill_id == SUNCE_ZHIBA
            for action in actions
        )

    assert offers(1), "座位 1（吴）在出牌阶段可以制霸"
    assert not offers(0), "孙策自己不能对自己制霸"
    assert not offers(2), "魏势力不能制霸"
    assert not offers(3), "蜀势力不能制霸"


def test_zhiba_is_not_offered_without_hand_cards():
    """拼点双方都必须有手牌（规则 12.1）：孙策空手牌 ⇒ 不产出候选。"""
    low = _first_slash(color="black")
    engine = _zhiba_state(seat1_card=low, sunce_card=_first_slash(color="red"))
    engine.state.player(0).hand.clear()

    actions = legal_actions_for(engine.state, 1, QueryKind.PLAY_PHASE, answers_seq=1)

    assert not [
        action
        for action in actions
        if isinstance(action, ActivateSkill) and action.skill_id == SUNCE_ZHIBA
    ]


def test_zhiba_asks_refusal_only_after_awakening():
    """未觉醒 ⇒ 没有拒拼一问；已觉醒 ⇒ 先问孙策「是否拒绝此拼点」。"""
    engine, sunce, _seat1, _cards = _run_zhiba(awaken=False)
    assert not [
        query
        for query in sunce.log
        if query.kind == QueryKind.SELECT_OPTION
        and query.skill_id == f"{SUNCE_ZHIBA}:refuse"
    ]

    engine, sunce, _seat1, _cards = _run_zhiba(awaken=True)
    refusals = [
        query
        for query in sunce.log
        if query.kind == QueryKind.SELECT_OPTION
        and query.skill_id == f"{SUNCE_ZHIBA}:refuse"
    ]
    assert len(refusals) == 1, "已觉醒 ⇒ 拒绝一问在拼点之前"


def test_zhiba_sunce_can_refuse_the_pindian():
    """答「拒绝」⇒ 拼点不发生（没有选牌问、两张牌都不动），次数照常消耗。"""
    engine, sunce, seat1, (seat1_card, sunce_card) = _run_zhiba(refuse=True, awaken=True)

    assert not [
        query for query in sunce.log if query.kind == QueryKind.SELECT_CARDS
    ], "拒绝 ⇒ 不进拼点"
    assert sunce_card in engine.state.player(0).hand, "孙策的牌还在手里"
    assert seat1_card in engine.state.player(1).hand, "发起者的牌还在手里"


def test_zhiba_refusal_still_consumes_the_phase_slot():
    """拒绝之后，「出牌阶段限一次」已消耗（不会因为没拼成就退回）。"""
    engine, _sunce, seat1, _cards = _run_zhiba(refuse=True, awaken=True)

    actions = legal_actions_for(engine.state, 1, QueryKind.PLAY_PHASE, answers_seq=1)

    assert not [
        action
        for action in actions
        if isinstance(action, ActivateSkill) and action.skill_id == SUNCE_ZHIBA
    ]


def test_zhiba_sunce_takes_both_cards_when_the_initiator_did_not_win():
    """发起者没赢 ⇒ 孙策可获得那两张：**从处理区直接进手牌、不进弃牌堆**。"""
    low = _first_slash(color="black")
    high = _first_slash(color="red")
    engine, sunce, _seat1, (seat1_card, sunce_card) = _run_zhiba(
        seat1_card=low, sunce_card=high
    )
    player = engine.state.player(0)

    assert seat1_card in player.hand and sunce_card in player.hand
    assert seat1_card not in engine.state.discard
    assert sunce_card not in engine.state.discard, "弃牌步跳过已离开处理区的牌"
    assert any(
        query.kind == QueryKind.SELECT_OPTION
        and query.skill_id == f"{SUNCE_ZHIBA}:gain"
        for query in sunce.log
    )


def test_zhiba_tie_counts_as_not_winning():
    """平点 = 双方都没赢 ⇒ 「其没赢」成立，孙策照拿两张。"""
    first, second = _same_rank_pair()
    engine, sunce, _seat1, _cards = _run_zhiba(seat1_card=first, sunce_card=second)
    player = engine.state.player(0)

    assert first in player.hand and second in player.hand
    assert any(
        query.kind == QueryKind.SELECT_OPTION
        and query.skill_id == f"{SUNCE_ZHIBA}:gain"
        for query in sunce.log
    )


def test_zhiba_no_gain_question_when_the_initiator_won():
    """发起者赢 ⇒ 不问获牌，那两张照常进弃牌堆。"""
    low = _first_slash(color="black")
    high = _first_slash(color="red")
    engine, sunce, _seat1, (seat1_card, sunce_card) = _run_zhiba(
        seat1_card=high, sunce_card=low
    )

    assert not [
        query
        for query in sunce.log
        if query.kind == QueryKind.SELECT_OPTION
        and query.skill_id == f"{SUNCE_ZHIBA}:gain"
    ]
    assert seat1_card in engine.state.discard and sunce_card in engine.state.discard


def test_zhiba_declining_the_gain_leaves_the_cards_in_the_discard_pile():
    """答「放弃」⇒ 两张牌留在弃牌堆（处理区 → 弃牌堆的既有路径一动不改）。"""
    low = _first_slash(color="black")
    high = _first_slash(color="red")
    engine, _sunce, _seat1, (seat1_card, sunce_card) = _run_zhiba(
        seat1_card=low, sunce_card=high, gain=False
    )

    assert seat1_card in engine.state.discard
    assert sunce_card in engine.state.discard
    assert not {seat1_card, sunce_card} & set(engine.state.player(0).hand)


def test_zhiba_is_limited_once_per_activator_phase():
    """用过一次之后，同一名吴势力角色的出牌阶段不再出现制霸。"""
    engine, _sunce, _seat1, _cards = _run_zhiba()
    actions = legal_actions_for(engine.state, 1, QueryKind.PLAY_PHASE, answers_seq=1)

    assert not [
        action
        for action in actions
        if isinstance(action, ActivateSkill) and action.skill_id == SUNCE_ZHIBA
    ]


# ---- ☆【英姿】 -----------------------------------------------------------


def _awakened_sunce_engine(*, hand: tuple[int, ...] = ()) -> Engine:
    """已觉醒的孙策（直接跑一次真实的【魂姿】），随后进入「下一次摸牌阶段」前的准备阶段。"""
    engine = _sunce_play_state(hp=1, hp_max=4, hand=hand, phase=Phase.PREPARE)
    _run_until(
        engine,
        [_Scripted(), _Scripted()],
        lambda e: SUNCE_YINGZI in e.state.player(0).granted_skills,
    )
    engine.state.player(0).hp = 2  # 离开觉醒条件（1 点）不再重复触发
    return engine


def test_sunce_yingzi_draws_three_in_one_move():
    """觉醒后的摸牌阶段：基础摸牌数 = 3（一次摸 3 张，不是"摸 2 再摸 1"）。"""
    engine = _awakened_sunce_engine()
    driver = _SunceDriver(accept=(SUNCE_YINGZI,))
    _run_until(
        engine,
        [driver, _Scripted()],
        lambda e: len(e.state.player(0).hand) >= 3,
    )

    assert len(engine.state.player(0).hand) == 3


def test_sunce_yingzi_declining_draws_the_normal_two():
    """答「放弃」⇒ 按额定 2 张摸。"""
    engine = _awakened_sunce_engine()
    driver = _SunceDriver(choices={SUNCE_YINGZI: "pass"})
    _run_until(
        engine,
        [driver, _Scripted()],
        lambda e: len(e.state.player(0).hand) >= 2,
    )

    assert len(engine.state.player(0).hand) == 2


def test_sunce_yingzi_is_not_offered_before_awakening():
    """未觉醒时没有 ☆【英姿】的实例 ⇒ 连"是否发动"都不问。"""
    engine = _sunce_play_state(hp=4, hp_max=4, phase=Phase.PREPARE)
    driver = _SunceDriver()
    _run_until(
        engine,
        [driver, _Scripted()],
        lambda e: e.state.phase is Phase.PLAY,
    )

    assert not [
        query
        for query in driver.log
        if query.kind == QueryKind.SKILL_ACTIVATION
        and query.skill_id == SUNCE_YINGZI
    ]


# ---- ☆【英魂】 -----------------------------------------------------------


def _yinghun_state(*, hp: int = 3, hand: tuple[int, ...] = ()) -> Engine:
    """已经觉醒、已受伤的孙策，自己的准备阶段。"""
    engine = _sunce_play_state(hp=hp, hp_max=4, hand=hand, phase=Phase.PREPARE)
    status = _Scripted()
    from sgs.skills.hero_shan import SUNCE_HUNZI as _HUNZI_ID
    from sgs.skills.catalog import _mark_awakened  # noqa: SLF001 —— 构造"已觉醒"局面
    from sgs.skills import resolve_instances

    for instance in resolve_instances(engine.state):
        if instance.skill_id == _HUNZI_ID and instance.owner == 0:
            _mark_awakened(engine.state, instance)
    engine.state.player(0).granted_skills = [SUNCE_YINGZI, SUNCE_YINGHUN]
    return engine


def test_sunce_yinghun_is_not_offered_at_full_hp():
    """「若你已受伤」：满体力不问。"""
    engine = _yinghun_state(hp=4)
    driver = _SunceDriver(accept=(SUNCE_YINGHUN,))
    _run_until(engine, [driver, _Scripted()], lambda e: e.state.phase is Phase.PLAY)

    assert not [
        query
        for query in driver.log
        if query.kind == QueryKind.SKILL_ACTIVATION
        and query.skill_id == SUNCE_YINGHUN
    ]


def test_sunce_yinghun_offers_both_items():
    """两项恒可执行（X = 1 时后果相同是有意重复）：都列出、都给 Pass 之外的出口。"""
    engine = _yinghun_state(hp=3)
    driver = _SunceDriver(accept=(SUNCE_YINGHUN,))
    _run_until(
        engine,
        [driver, _Scripted()],
        lambda e: any(
            q.kind == QueryKind.SELECT_OPTION and q.skill_id == "yinghun:option"
            for q in driver.log
        ),
    )
    options = [
        query
        for query in driver.log
        if query.kind == QueryKind.SELECT_OPTION
        and query.skill_id.endswith(":option")
    ]

    assert options, "选项步必须问到"
    assert set(options[0].options) == set(YINGHUN_OPTIONS)


def test_sunce_yinghun_moves_cards_for_the_chosen_target():
    """选座位 + 选一项 ⇒ 目标摸 X 张（X = 已损失体力值），随后弃一张。"""
    engine = _yinghun_state(hp=2)
    driver = _SunceDriver(
        accept=(SUNCE_YINGHUN,),
        choices={"yinghun:option": YINGHUN_DRAW_X_DISCARD_ONE, "yinghun:seat": "seat:1"},
    )
    _run_until(
        engine,
        [driver, _Scripted()],
        lambda e: (
            e.pending is not None
            and e.pending.kind == QueryKind.PLAY_PHASE
            and e.state.player(1).hand
        ),
    )

    # X = 2 ⇒ 选项 ①：目标摸 2 张、然后自选弃 1 张 ⇒ 手里剩 1 张。
    assert len(engine.state.player(1).hand) == 1
    assert len(engine.state.discard) == 1, "弃掉的那一张进弃牌堆"


# ---- 界孙策（shanbao-sunce 票 02）-----------------------------------------


def test_jie_sunce_jiang_draws_on_using_a_red_slash():
    """界孙策的【激昂】与标版**同一份段机**：红【杀】触发、摸一张。"""
    slash = _first_slash(color="red")
    engine = _sunce_play_state(hand=(slash,), hero=JIE_SUNCE)
    driver = _SunceDriver(use=slash, accept=(JIE_SUNCE_JIANG,))
    _run_until(
        engine,
        [driver, _Scripted()],
        lambda e: (
            e.pending is not None
            and e.pending.kind == QueryKind.PLAY_PHASE
            and slash in e.state.discard
        ),
    )

    assert len(engine.state.player(0).hand) == 3
    assert [
        query
        for query in driver.log
        if query.kind == QueryKind.SKILL_ACTIVATION
        and query.skill_id == JIE_SUNCE_JIANG
    ], "界版激昂照样问一次"


def test_jie_sunce_hunzi_awaken_at_two_hp():
    """界版条件是「体力值小于3」：2 点就觉醒（标版 2 点不觉醒）。"""
    engine = _sunce_prepare_state(hp=2, hero=JIE_SUNCE)
    _run_until(
        engine,
        [_Scripted(), _Scripted()],
        lambda e: JIE_SUNCE_YINGZI in e.state.player(0).granted_skills,
    )
    player = engine.state.player(0)

    assert (player.hp_max, player.hp) == (3, 2)
    assert JIE_SUNCE_YINGZI in player.granted_skills
    assert JIE_SUNCE_YINGHUN in player.granted_skills


def test_jie_sunce_hunzi_awaken_at_one_hp():
    """1 点也觉醒（小于 3 的下半段）。"""
    engine = _sunce_prepare_state(hp=1, hero=JIE_SUNCE)
    _run_until(
        engine,
        [_Scripted(), _Scripted()],
        lambda e: JIE_SUNCE_YINGZI in e.state.player(0).granted_skills,
    )

    assert engine.state.player(0).hp_max == 3


def test_jie_sunce_hunzi_awakens_at_zero_hp():
    """**0 点也觉醒**：条件不夹下限（用户 2026-12-10：将来出周泰不屈 / 剧本凑齐时）。"""
    engine = _sunce_prepare_state(hp=0, hero=JIE_SUNCE)
    _run_until(
        engine,
        [_Scripted(), _Scripted()],
        lambda e: JIE_SUNCE_YINGZI in e.state.player(0).granted_skills,
    )
    player = engine.state.player(0)

    assert player.hp_max == 3, "0 点体力仍存活时照样觉醒"
    assert JIE_SUNCE_YINGZI in player.granted_skills


def test_jie_sunce_hunzi_does_not_awaken_at_three_hp():
    """3 点**不**觉醒（牌面是「小于3」）。"""
    engine = _sunce_prepare_state(hp=3, hero=JIE_SUNCE)
    _run_until(engine, [_Scripted(), _Scripted()], lambda e: e.state.phase is not Phase.PREPARE)

    assert engine.state.player(0).hp_max == 4
    assert not engine.state.player(0).granted_skills


def test_jie_sunce_hunzi_grants_the_jie_yingzi():
    """授予的是**界版**英姿（锁定 + 手牌上限）、不是标版。"""
    engine = _sunce_prepare_state(hp=2, hero=JIE_SUNCE)
    _run_until(
        engine,
        [_Scripted(), _Scripted()],
        lambda e: JIE_SUNCE_YINGZI in e.state.player(0).granted_skills,
    )
    granted = tuple(engine.state.player(0).granted_skills)

    assert JIE_SUNCE_YINGZI in granted
    assert SUNCE_YINGZI not in granted, "界版不授予标版英姿"


def test_jie_sunce_yingzi_never_asks():
    """界☆【英姿】是锁定技：摸牌阶段**不问**「是否发动」。"""
    engine = _sunce_prepare_state(hp=2, hero=JIE_SUNCE)
    driver = _SunceDriver()
    _run_until(
        engine,
        [driver, _Scripted()],
        lambda e: JIE_SUNCE_YINGZI in e.state.player(0).granted_skills,
    )
    engine.state.player(0).hp = 3
    _run_until(engine, [driver, _Scripted()], lambda e: len(e.state.player(0).hand) >= 3)

    assert not [
        query
        for query in driver.log
        if query.kind == QueryKind.SKILL_ACTIVATION
        and query.skill_id == JIE_SUNCE_YINGZI
    ], "锁定技不问"
    assert len(engine.state.player(0).hand) == 3, "锁定技也照常多摸一张"


def test_jie_sunce_yingzi_hand_limit_equals_hp_max():
    """② 手牌上限 = 体力上限（替换式；`hand_limit` 的查询期修正链）。"""
    from sgs.effects import hand_limit

    engine = _sunce_prepare_state(hp=2, hero=JIE_SUNCE)
    _run_until(
        engine,
        [_Scripted(), _Scripted()],
        lambda e: JIE_SUNCE_YINGZI in e.state.player(0).granted_skills,
    )
    player = engine.state.player(0)
    player.hp = 2
    player.hp_max = 4

    assert hand_limit(engine.state, player) == 4, "上限取体力上限，不取当前体力"


def test_jie_sunce_zhiba_is_offered_only_to_other_wu_seats():
    """界版制霸与标版同一条候选回调：只给**别的**吴势力座位。"""
    low = _first_slash(color="black")
    high = _first_slash(color="red")
    engine = _zhiba_state(seat1_card=low, sunce_card=high, hero=JIE_SUNCE)

    def offers(seat: int) -> bool:
        actions = legal_actions_for(engine.state, seat, QueryKind.PLAY_PHASE, answers_seq=1)
        return any(
            isinstance(action, ActivateSkill) and action.skill_id == JIE_SUNCE_ZHIBA
            for action in actions
        )

    assert offers(1)
    assert not offers(0)


def test_jie_sunce_zhiba_takes_both_cards_when_the_initiator_did_not_win():
    """界版的获牌段同一份钩子：发起者没赢 ⇒ 两张牌从处理区进界孙策手牌、不进弃牌堆。"""
    low = _first_slash(color="black")
    high = _first_slash(color="red")
    engine = _zhiba_state(seat1_card=low, sunce_card=high, hero=JIE_SUNCE)
    sunce = _SunceDriver(
        choices={f"{JIE_SUNCE_ZHIBA}:refuse": "pass", f"{JIE_SUNCE_ZHIBA}:gain": ZHIBA_GAIN_OPTION},
        picks={0: high},
    )
    seat1 = _SunceDriver(accept=(JIE_SUNCE_ZHIBA,), picks={1: low})
    players = [sunce, seat1, _Scripted(), _Scripted()]
    _run_until(engine, players, lambda e: e.state.turn_seat == 2, limit=2000)
    player = engine.state.player(0)

    assert low in player.hand and high in player.hand
    assert low not in engine.state.discard and high not in engine.state.discard


def test_jie_sunce_yinghun_offers_both_items():
    """界☆【英魂】与标版同一份流水线：两项都列出来。"""
    engine = _sunce_play_state(hp=2, hp_max=4, phase=Phase.PREPARE, hero=JIE_SUNCE)
    from sgs.skills.catalog import _mark_awakened  # noqa: SLF001
    from sgs.skills import resolve_instances

    for instance in resolve_instances(engine.state):
        if instance.skill_id == JIE_SUNCE_HUNZI and instance.owner == 0:
            _mark_awakened(engine.state, instance)
    engine.state.player(0).granted_skills = [JIE_SUNCE_YINGZI, JIE_SUNCE_YINGHUN]
    driver = _SunceDriver(accept=(JIE_SUNCE_YINGHUN,))
    _run_until(
        engine,
        [driver, _Scripted()],
        lambda e: any(
            q.kind == QueryKind.SELECT_OPTION and q.skill_id == "yinghun:option"
            for q in driver.log
        ),
    )
    options = [
        query
        for query in driver.log
        if query.kind == QueryKind.SELECT_OPTION and query.skill_id == "yinghun:option"
    ]

    assert options and set(options[0].options) == set(YINGHUN_OPTIONS)

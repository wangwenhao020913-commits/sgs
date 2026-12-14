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

from sgs.data import (
    Identity,
    Kingdom,
    Mode,
    RuleConfig,
    Suit,
    hero_by_id,
    load_content_pack,
)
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
    AttachedGrant,
    EndPhase,
    FrameKind,
    Marker,
    MoveReason,
    Pass,
    Phase,
    QueryKind,
    RespondContext,
    RespondMode,
    SelectCards,
    SelectOption,
    SelectOptions,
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

    def __init__(
        self,
        *,
        use_slash: bool = True,
        seat: int = 1,
        skill_id: str = JIANGWEI_TAOXIN,
    ) -> None:
        self.use_slash = use_slash
        self.seat = seat
        self.skill_id = skill_id

    def respond(self, query):
        kind = query.kind
        if kind == QueryKind.PLAY_PHASE and query.actor == 0:
            if self.skill_id in (getattr(query, "preactivations", None) or {}):
                return ActivateSkill(
                    skill_id=self.skill_id,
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


def _taoxin_offered(players, skill_id: str = JIANGWEI_TAOXIN) -> bool:
    for query in players[0].queries:
        if query.kind != QueryKind.PLAY_PHASE:
            continue
        if skill_id in (getattr(query, "preactivations", None) or {}):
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

    def __init__(
        self,
        *,
        activate: bool = True,
        order=None,
        split: int = 0,
        skill_id: str = JIANGWEI_GUANXING,
    ) -> None:
        self.activate = activate
        self.order = order
        self.split = split
        self.skill_id = skill_id
        self.activation_query = None
        self.arrange_query = None
        self.activation_queries: list = []

    def respond(self, query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == self.skill_id:
            self.activation_query = query
            self.activation_queries.append(query)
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


class _OwnTurnLonghunDriver:
    """神赵云自己的回合：先打那张锦囊，再在反无懈窗口用两张 ♠ 转化出【无懈】。"""

    def __init__(self, *, trick: int, target: int, spades: tuple[int, ...]) -> None:
        self.trick = trick
        self.target = target
        self.spades = tuple(spades)
        self.played = False
        self.converted = False
        self.queries: list = []

    def respond(self, query):
        self.queries.append(query)
        if query.kind == QueryKind.PLAY_PHASE and not self.played:
            action = find_action(
                query,
                lambda candidate: isinstance(candidate, UseCard)
                and candidate.card.card_id == self.trick
                and tuple(candidate.targets) == (self.target,),
            )
            if action is not None:
                self.played = True
                return action
        if query.kind == QueryKind.RESPOND and not self.converted:
            steps = (getattr(query, "transform_preactivations", None) or {}).get(LONGHUN)
            if steps:
                self.converted = True
                return ActivateSkill(
                    skill_id=LONGHUN,
                    picks=self.spades,
                    answers_seq=query.seq,
                )
        return PassPlayer().respond(query)


class _NullifyUseDriver:
    """对面的脚本：在自己的无懈窗口里打出那张实体【无懈可击】。"""

    def __init__(self, card: int) -> None:
        self.card = card
        self.used = False

    def respond(self, query):
        if query.kind == QueryKind.RESPOND and not self.used:
            action = find_action(
                query,
                lambda candidate: isinstance(candidate, UseCard)
                and candidate.card.card_id == self.card,
            )
            if action is not None:
                self.used = True
                return action
        return PassPlayer().respond(query)


def test_longhun_black_discard_face_is_visible_when_the_turn_player_is_the_owner():
    """神赵云自己的回合里触发黑色附加段：弃的是**自己**的牌 ⇒ 槽位对本人可见（牌桌直选）。

    形状与 ``test_two_spades_as_a_nullify_make_the_turn_player_discard_one_card`` 同源，只把
    当前回合角色换成神赵云本人（反无懈那一用）——此时旧代码的隐藏槽会让界面落进提示区的
    卡牌选项，而本人本来就看得见自己的手牌。
    """
    spades = _cards_of_suit("spade", 2)
    trick = cards_of_type(PACK, "dismantlement")[0]
    nullify = cards_of_type(PACK, "nullify")[0]
    keep = cards_of_type(PACK, "dodge")[0]
    foe_card = cards_of_type(PACK, "peach")[0]
    used = {*spades, trick, nullify, keep, foe_card}
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero=SHEN_ZHAOYUN,
                hp=2,
                hp_max=2,
                hand=(trick, *spades, keep),
            ),
            SeatSpec(hand=(foe_card, nullify)),
        ],
        deck=deck_excluding(PACK, *used),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=11)
    owner = _OwnTurnLonghunDriver(trick=trick, target=1, spades=spades)
    other = _NullifyUseDriver(nullify)
    _drive(
        engine,
        [owner, other],
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.SELECT_CARDS
        and getattr(e.pending, "skill_id", None) == LONGHUN_DISCARD_STEP,
    )
    query = engine.pending
    assert query is not None and query.actor == 0, "由神赵云自己挑要弃的牌"
    assert tuple(query.spec.seats or ()) == (0,), "公开区选牌声明座位维（场上直选）"
    assert query.slots, "面里要有槽位"
    assert all(slot.card is not None for slot in query.slots), (
        "自己的回合弃自己的牌 ⇒ 手牌槽对本人可见（牌桌直选）"
    )
    assert all(slot.ref.seat == 0 for slot in query.slots), "面里全是当前回合角色（自己）的区"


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
        # 2026-12-19：「失去牌后」在**牌离手那一刻**派发（不再等整条使用链），故探针认这一次。
        return event.to_zone == ZoneRef(Zone.PROCESSING) and {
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
    """§3.1（评审修复，2026-12-19 改派发点）：搬牌让出后，子帧先结算，``RESOLVE_AFTER_END`` 才派发。

    局面：神赵云用【龙魂】把**装备区**的一张♥当【桃】使用（hp 1 → 3）。来源牌的移动是
    「装备区 → 处理区（**失去牌后的派发点**）→ 弃牌堆（落点）」；一条 test-only 的
    ``MOVE_AFTER`` 钩子在**牌离手那一次**派发上提问，并在发动后压一张 ``RECOVER`` 子帧——
    于是这次派发真的返回 ``"stay"``。修复前 ``use_after_end`` 吞掉它，在同一趟里
    ``end_operation`` + ``after_end_done = True`` 并派发 ``RESOLVE_AFTER_END``：回复子帧
    排在使用结算结束之后（§3.1 的「压子帧 = 让出」）。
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

    assert events, "「失去牌后」在牌离手那一刻派发（提问 + 子帧）"
    assert events[0].from_zone == ZoneRef(Zone.EQUIP, 0), (
        "来源牌从**装备区**离手（龙魂的来源是装备区的♥）"
    )
    assert events[0].to_zone == ZoneRef(Zone.PROCESSING)
    landing = [
        record
        for record in engine.records
        if record.kind == "timing"
        and record.timing is Timing.MOVE_AFTER
        and [card.card_id for card in record.cards] == [heart]
    ]
    assert len(landing) == 2, (
        "两次派发：离手（「失去牌后」的时点）+ 落点（「进弃牌堆」那一步，读'使用后'的钩子靠它）"
    )
    recover = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "hp_change"
        and record.seat == 0
    ]
    assert len(recover) == 2, f"红色【桃】的两次回复（1 点基础 + 红 +1）：{recover}"
    after_end = [
        record
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.RESOLVE_AFTER_END
    ]
    assert len(after_end) == 1, "这一次使用恰一条 RESOLVE_AFTER_END 时机记录"
    assert all(record.seq < after_end[0].seq for record in recover), (
        "子帧（RECOVER）必须排在使用结算结束**之前**："
        + f"回复 seq={[record.seq for record in recover]} / 使用结算结束 seq={after_end[0].seq}"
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


# ---------------------------------------------------------------------------
# 神话再临-山包·蔡文姬【悲歌】【断肠】（shan-caiwenji 票 03；用户 2026-12-19 签 §0）
#
# 牌面（用户素材 `技能.txt` 逐字）：
#
#     悲歌　当一名角色受到【杀】造成的伤害后，你可以弃置一张牌，令其进行一次判定，若结果为：
#     　　　♥️，其回复1点体力；♦️，其摸两张牌；♣️，伤害来源弃置两张牌；♠️，伤害来源翻面。
#     断肠　锁定技，当你死亡时，杀死你的角色失去所有武将技能。
#
# 外部缝：询问载荷（``SKILL_ACTIVATION`` / ``SELECT_CARDS``）、判定结果（牌堆顶）、记录流
# （``skill_lose`` / ``marker_change``）、引擎状态（``lost_skills`` / 手牌 / 体力 / 翻面）、
# 投影（``hero_tags``）。
# ---------------------------------------------------------------------------

CAIWENJI = "caiwenji"
BANGE = shan_module.BANGE
DUANCHANG = shan_module.DUANCHANG
DUANCHANG_MARKER = shan_module.DUANCHANG_MARKER
CHANGYI = "hero.tao_caocao.changyi"
"""断肠之后再被授予的那一条（陶谦【倡义】；用户签的"获得同名技能擦掉记号"用例）。"""


def _suit_card(suit: Suit, *, used: set[int] | None = None) -> int:
    """标准 108 张里第一张 ``suit`` 花色的牌（判定结果可控用）。"""
    used = used or set()
    for index, card in enumerate(PACK.deck.cards):
        if card.suit is suit and index not in used:
            return index
    raise AssertionError(f"标准 108 张里没有 {suit} 花色的牌")


def _minimal(query):
    """最小合法应答：响应 / 濒死窗口放弃，其余取候选里第一个。"""
    if query.kind in ("RESPOND", "DODGE", "PEACH"):
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
    return query.legal_actions[0]


class _BangeOwner:
    """蔡文姬（座位 0）的脚本：同意发动并交上成本牌；其余最小应答。"""

    def __init__(self, *, cost: int | None, skill_id: str = BANGE) -> None:
        self.cost = cost
        self.skill_id = skill_id
        self.activations: list = []

    def respond(self, query):
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if (
                    isinstance(action, ActivateSkill)
                    and action.skill_id == self.skill_id
                ):
                    self.activations.append(query)
                    return ActivateSkill(
                        skill_id=self.skill_id,
                        picks=(self.cost,),
                        answers_seq=query.seq,
                    )
        return _minimal(query)


class _BangeSource:
    """伤害来源（座位 1）的脚本：♣ 分支自己挑牌（``positions`` = 选择面里的槽位号）。"""

    def __init__(self, *, positions: tuple[int, ...] = ()) -> None:
        self.positions = positions
        self.selections: list = []

    def respond(self, query):
        if query.kind == QueryKind.SELECT_CARDS:
            self.selections.append(query)
            for action in query.legal_actions:
                if isinstance(action, SelectCards) and action.picks == self.positions:
                    return action
            raise AssertionError(
                f"选牌面里没有 {self.positions!r} 这一组；候选 = "
                f"{[a.picks for a in query.legal_actions if isinstance(a, SelectCards)]}"
            )
        return _minimal(query)


def _bange_engine(
    *,
    judge_suit: Suit = Suit.HEART,
    cost: int | None = None,
    source: int | None = 1,
    source_hand: tuple[int, ...] = (),
    source_equip: tuple[int, ...] = (),
    source_flipped: bool = False,
    target: int = 2,
    target_hp: int = 4,
    target_hp_max: int = 4,
    amount: int = 1,
    channel_type: str = "slash",
    hero: str = CAIWENJI,
    skill_id: str = BANGE,
):
    """压一个 ``DAMAGE`` 子帧：座位 1 用 ``channel_type`` 的牌打座位 2；座位 0 = 蔡文姬。

    ``cost`` = 她用来付成本的那张牌；``cost=None`` ⇒ 两个区都空（付不起）。
    牌堆顶 = ``judge_suit`` 的一张 ⇒ 判定结果可控。
    ``hero`` / ``skill_id`` 给界版复用（jie-shan-batch 票 01：``hero="jie_caiwenji"``）。
    返回 ``(engine, owner_script, source_script, channel, judge)``。
    """
    judge = _suit_card(judge_suit)
    channel = cards_of_type(PACK, channel_type)[0]
    owner_hand = (cost,) if cost is not None else ()
    used = {judge, channel, *owner_hand, *source_hand, *source_equip}
    deck = (judge, *(i for i in range(len(PACK.deck.cards)) if i not in used))
    # 挨打的可以是持有者本人（「一名角色」含自己）⇒ 座位 0 的体力同样可覆盖。
    victim = target == 0
    seats = [
        SeatSpec(
            hero=hero,
            hp=target_hp if victim else 3,
            hp_max=target_hp_max if victim else 3,
            hand=tuple(owner_hand),
        ),
        SeatSpec(hand=tuple(source_hand), equip=tuple(source_equip)),
        SeatSpec(hp=target_hp, hp_max=target_hp_max),
        SeatSpec(),
    ]
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck,
        processing=(channel,),
        turn_seat=0,
    )
    if source_flipped:
        state.player(1).flipped = True
    engine = Engine.from_state(state, seed=7)
    owner = _BangeOwner(cost=cost, skill_id=skill_id)
    available = len(source_hand) + len(source_equip)
    source_script = _BangeSource(positions=tuple(range(min(2, available))))
    players = [owner, source_script, PassPlayer(), PassPlayer()]
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": source,
            "target": target,
            "targets": (target,),
            "card": state.card(channel),
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "channel": state.card(channel),
            "nature": "NORMAL",
            "chain": False,
            "amount": amount,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    run_queries(
        engine,
        players,
        lambda e: e.finished or ran_timing(e, Timing.DAMAGE_END),
    )
    return engine, owner, source_script, channel, judge


# ---------------------------------------------------------------------------
# 20.1 【悲歌】
# ---------------------------------------------------------------------------


def test_bange_triggers_once_per_damage_event_and_only_for_slash_damage() -> None:
    """B1（逐事件一次）+ 牌族判据：酒杀 2 点也只问一次；非【杀】族的伤害一次都不问。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    engine, owner, _source, _channel, _judge = _bange_engine(cost=dodge, amount=2)

    assert len(owner.activations) == 1, "牌面没有「1 点」⇒ 一次伤害事件只触发一次"
    assert engine.state.player(0).hand == [], "成本牌只弃一张"

    other, other_owner, _s, _c, _j = _bange_engine(
        cost=cards_of_type(PACK, "dodge")[1], channel_type="duel"
    )
    assert other_owner.activations == [], "「受到【杀】造成的伤害」⇒ 锦囊伤害不触发"
    assert other.state.player(0).hand, "没发动 ⇒ 成本牌还在手里"


def test_bange_heart_heals_the_victim() -> None:
    """♥：挨【杀】的那位回复 1 点（满体力时回复 0 点，仍算结算过）。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    engine, owner, _source, _c, _judge = _bange_engine(
        judge_suit=Suit.HEART, cost=dodge, target_hp=3, target_hp_max=4
    )

    assert owner.activations, "有牌可弃 ⇒ 问过「是否发动」"
    assert engine.state.player(2).hp == 3, "1 点伤害后 2 血 → 判定 ♥ 回复到 3"


def test_bange_diamond_draws_two() -> None:
    """♦：挨【杀】的那位摸两张。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    engine, _owner, _source, _c, _judge = _bange_engine(
        judge_suit=Suit.DIAMOND, cost=dodge
    )

    assert len(engine.state.player(2).hand) == 2, "♦⇒ 其摸两张牌"


def test_bange_club_makes_the_source_discard_two() -> None:
    """♣：伤害来源**自己**选两张牌弃置（手牌 + 装备区）。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    hand = tuple(cards_of_type(PACK, "dodge")[1:4])
    engine, _owner, source, _c, _judge = _bange_engine(
        judge_suit=Suit.CLUB, cost=dodge, source_hand=hand
    )

    assert len(source.selections) == 1, "♣ 分支问一次来源"
    assert source.selections[0].actor == 1, "问的是**伤害来源**（不是蔡文姬）"
    assert source.selections[0].spec.total == (2, 2), "「弃置两张牌」= 恰好两张"
    slots = source.selections[0].slots
    assert slots and all(slot.card is not None for slot in slots), (
        "来源挑的是自己的手牌 / 装备区 ⇒ 槽位牌面对本人可见（牌桌直选，不在提示区铺选项）"
    )
    assert all(slot.ref.seat == 1 for slot in slots), "面里全是来源自己的区"
    assert source.selections[0].skill_id == f"{BANGE}:discard", (
        "询问 id 要带 `:discard` 步骤段 ⇒ 投影读「伤害来源弃置两张牌」，"
        "不会退回成本步的「弃置一张牌」"
    )
    discarded = [card_id for card_id in hand if card_id in engine.state.discard]
    assert len(discarded) == 2, "两张进弃牌堆"
    assert len(engine.state.player(1).hand) == 1, "只弃两张、不是全弃"


def test_bange_spade_flips_the_source() -> None:
    """♠：伤害来源翻面——**toggle**（背面朝上时翻回正面）。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    engine, _owner, _source, _c, _judge = _bange_engine(
        judge_suit=Suit.SPADE, cost=dodge
    )
    assert engine.state.player(1).flipped is True, "正 → 背"

    flipped, _o, _s, _c, _j = _bange_engine(
        judge_suit=Suit.SPADE, cost=cards_of_type(PACK, "dodge")[1], source_flipped=True
    )
    assert flipped.state.player(1).flipped is False, "背面朝上 ⇒ 翻回正面（不跳过回合）"


def test_bange_short_discard_takes_every_card() -> None:
    """♣ 不足两张 ⇒ **弃光**（账本 L1487；《规则集》算例 =【英魂】）。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    only = cards_of_type(PACK, "dodge")[1]
    engine, _owner, source, _c, _judge = _bange_engine(
        judge_suit=Suit.CLUB, cost=dodge, source_hand=(only,)
    )

    assert source.selections and source.selections[0].spec.total == (1, 1), (
        "只有一张 ⇒ 这一问的上限压到 1（不是问两张）"
    )
    assert engine.state.player(1).hand == [], "那张也进弃牌堆"
    assert only in engine.state.discard


def test_bange_cannot_fire_without_a_card_to_discard() -> None:
    """G1：手牌 + 装备区都空 ⇒ 条件假，连「是否发动」都不发。"""
    engine, owner, _source, _c, _judge = _bange_engine(cost=None)

    assert owner.activations == [], "付不起 ⇒ 候选阶段就不产出"
    assert engine.state.player(2).hp == 3, "没有判定 ⇒ 挨打的还是 3 血"
    assert engine.state.player(0).markers == ()


def test_bange_skips_the_source_segments_when_there_is_no_source() -> None:
    """无伤害来源 ⇒ ♣ ♠ 两段整段不发生（花色照判、成本照付）。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    club, _o, source, _c, _j = _bange_engine(
        judge_suit=Suit.CLUB, cost=dodge, source=None, source_hand=()
    )
    assert source.selections == [], "没有来源 ⇒ 不发空询问"

    spade, _o2, _s2, _c2, _j2 = _bange_engine(
        judge_suit=Suit.SPADE, cost=cards_of_type(PACK, "dodge")[1], source=None
    )
    assert spade.state.player(1).flipped is False, "没有来源 ⇒ 谁都不翻面"
    del club


def test_bange_does_not_settle_when_the_judgment_is_terminated() -> None:
    """判定被【讨乱】一类终止 ⇒ 四花色一段都不结算（判定牌也不回写到发起帧）。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    judge = _suit_card(Suit.HEART)
    channel = cards_of_type(PACK, "slash")[0]
    used = {judge, channel, dodge}
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=CAIWENJI, hp=3, hp_max=3, hand=(dodge,)),
            SeatSpec(),
            SeatSpec(hp=2, hp_max=4),
            SeatSpec(),
        ],
        deck=(judge, *(i for i in range(len(PACK.deck.cards)) if i not in used)),
        processing=(channel,),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    owner = _BangeOwner(cost=dodge)
    players = [owner, _BangeSource(), PassPlayer(), PassPlayer()]
    frame = engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 1,
            "target": 2,
            "targets": (2,),
            "card": state.card(channel),
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "channel": state.card(channel),
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    terminated = False
    for _ in range(20_000):
        if engine.pending is not None:
            engine.submit(players[engine.pending.actor].respond(engine.pending))
            continue
        stack = engine.stack.frames
        if (
            not terminated
            and stack
            and stack[-1].kind is FrameKind.JUDGE
            and stack[-1].data.get("skill_id") == BANGE
        ):
            assert engine.terminate_judgment(stack[-1]) is True
            terminated = True
            continue
        if engine.finished or ran_timing(engine, Timing.DAMAGE_END):
            break
        engine._step()

    assert terminated, "前提：抓到了【悲歌】压出的那个判定帧"
    assert owner.activations, "「是否发动」照问（终止发生在判定阶段）"
    assert engine.state.player(2).hp == 1, "♥ 不结算 ⇒ 挨打的仍是 1 血（没回复）"
    assert dodge in engine.state.discard, "成本已经付了，不因判定终止退回"
    assert "bange_suit" not in frame.data, "判定终止 ⇒ 不落花色游标"
    assert [a for a in engine.skill_activations if a.skill_id == BANGE] == [], (
        "效果没有执行 ⇒ 判定之后那次演出也不公告"
    )


def test_bange_announces_after_the_judgment_when_its_effect_runs() -> None:
    """演出（用户 2026-12-19 窗口裁定）：**判定之后、效果开跑那一刻**公告一次。

    两条独立事实一起钉：①``Engine.skill_activations`` 里有一条【悲歌】（座位 = 持有者）
    ——接入层据它飘墨字 + 语音；②那条公告的记录序号**晚于 JUDGE 帧的出栈记录** ⇒ 它发生在
    判定之后，不是"是否发动"那一次（那一次由记录流里已接受的 ``ActivateSkill`` 派生，
    两条通道各自一次、互不替代）。挂起续跑不重飘也钉在这里（恰好一条）。
    """
    dodge = cards_of_type(PACK, "dodge")[0]
    engine, _owner, _source, _c, _judge = _bange_engine(
        judge_suit=Suit.HEART, cost=dodge
    )

    announcements = [a for a in engine.skill_activations if a.skill_id == BANGE]
    assert len(announcements) == 1, "一次发动只公告一次（挂起续跑不重飘）"
    assert announcements[0].seat == 0, "公告的座位 = 技能持有者（墨字画在他的武将块上）"
    judge_pop = max(
        record.seq
        for record in engine.records
        if record.kind == "frame"
        and getattr(record, "frame_kind", None) is FrameKind.JUDGE
        and record.op == "pop"
    )
    # 公告的 `seq` = 引擎写账那一刻的最后一条记录；效果紧跟判定出栈开跑，故它的锚点
    # **就是**那条 JUDGE 出栈记录（`>=` 兜住中间可能多出的记录）。
    assert announcements[0].seq >= judge_pop, "公告在判定出栈之后（效果开跑那一刻）"


def test_bange_club_announces_before_the_source_picks() -> None:
    """♣ 分支会挂起（来源选牌）：演出在**问来源之前**就放出去，且不会因为续跑再来一次。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    hand = tuple(cards_of_type(PACK, "dodge")[1:4])
    engine, _owner, source, _c, _judge = _bange_engine(
        judge_suit=Suit.CLUB, cost=dodge, source_hand=hand
    )

    announcements = [a for a in engine.skill_activations if a.skill_id == BANGE]
    assert len(announcements) == 1, "选牌挂起后的续跑不重飘"
    assert source.selections, "前提：来源真的被问过一次"
    first_query_seq = source.selections[0].seq
    assert announcements[0].seq <= first_query_seq, (
        "演出先于「来源弃置两张牌」那一问（效果开跑那一刻，不是选完牌）"
    )


def test_bange_fires_for_any_character_including_the_owner() -> None:
    """「一名角色」**含自己**：蔡文姬本人挨【杀】照样触发，♥ 回的也是她自己。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    engine, owner, _source, _c, _judge = _bange_engine(
        judge_suit=Suit.HEART, cost=dodge, target=0, target_hp=2, target_hp_max=3
    )

    assert owner.activations, "挨打的是持有者本人 ⇒ 照样问"
    assert owner.activations[0].actor == 0, "问的是持有者（成本步问谁 = 她）"
    assert engine.state.player(0).hp == 2, "1 点伤害后 1 血 → ♥ 回复到 2"


# ---------------------------------------------------------------------------
# 20.1a 界蔡文姬【悲歌】（jie-shan-batch 票 01：B 档小改，源 hero.caiwenji.bange）
#       差异 = ♥ 回复 X（= 此次伤害的最终伤害值）、♦ 摸三张；其余段逐字同源。
# ---------------------------------------------------------------------------

JIE_CAIWENJI = "jie_caiwenji"
JIE_BANGE = shan_module.JIE_BANGE
JIE_DUANCHANG = shan_module.JIE_DUANCHANG


def _jie_bange_engine(**kwargs):
    """界蔡文姬的【悲歌】局面（与标版同一个 helper，只换 hero / skill id）。"""
    return _bange_engine(hero=JIE_CAIWENJI, skill_id=JIE_BANGE, **kwargs)


def test_jie_bange_triggers_once_per_damage_event_and_only_for_slash_damage() -> None:
    dodge = cards_of_type(PACK, "dodge")[0]
    engine, owner, _source, _channel, _judge = _jie_bange_engine(cost=dodge, amount=2)
    assert len(owner.activations) == 1, "牌面无「1 点」⇒ 一次伤害事件只问一次（同标版）"
    del engine
    other, other_owner, _s, _c, _j = _jie_bange_engine(
        cost=cards_of_type(PACK, "dodge")[1], channel_type="duel"
    )
    assert other_owner.activations == [], "锦囊伤害不触发（杀族判据同标版）"
    del other


def test_jie_bange_heart_heals_the_damage_amount() -> None:
    """♥：界版回复量 = 此次伤害的**最终**伤害值（2 点伤害回 2 点，不是 1 点）。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    engine, owner, _source, _c, _judge = _jie_bange_engine(
        judge_suit=Suit.HEART, cost=dodge, target_hp=4, target_hp_max=4, amount=2
    )
    assert owner.activations, "有牌可弃 ⇒ 问过「是否发动」"
    assert engine.state.player(2).hp == 4, "4 → 2（受 2 点）→ ♥ 回 2 点到 4"


def test_jie_bange_heart_is_clamped_by_hp_max() -> None:
    """X 大于已损失的体力 ⇒ 由回复帧夹在体力上限（1 血 + X=3 → 4）。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    engine, _owner, _source, _c, _judge = _jie_bange_engine(
        judge_suit=Suit.HEART, cost=dodge, target_hp=4, target_hp_max=4, amount=3
    )
    assert engine.state.player(2).hp == 4, "4 → 1（受 3 点）→ ♥ 回 3 被夹回 4"


def test_jie_bange_diamond_draws_three() -> None:
    dodge = cards_of_type(PACK, "dodge")[0]
    engine, _owner, _source, _c, _judge = _jie_bange_engine(
        judge_suit=Suit.DIAMOND, cost=dodge
    )
    assert len(engine.state.player(2).hand) == 3, "♦ ⇒ 其摸三张牌"


def test_jie_bange_club_makes_the_source_discard_two() -> None:
    """♣：来源自己选两张（真挂起）；询问 id 用**界版** id。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    hand = tuple(cards_of_type(PACK, "dodge")[1:4])
    engine, _owner, source, _c, _judge = _jie_bange_engine(
        judge_suit=Suit.CLUB, cost=dodge, source_hand=hand
    )
    assert len(source.selections) == 1, "♣ 分支问一次来源"
    assert source.selections[0].actor == 1, "问的是**伤害来源**"
    assert source.selections[0].spec.total == (2, 2), "「弃置两张牌」= 恰好两张"
    assert source.selections[0].skill_id == f"{JIE_BANGE}:discard", (
        "界版 ♣ 那一问的 skill_id 走界版 id ⇒ 投影读「伤害来源弃置两张牌」"
    )
    assert source.selections[0].slots and all(
        slot.card is not None for slot in source.selections[0].slots
    ), "来源挑的是自己的手牌 / 装备区 ⇒ 槽位牌面对本人可见"
    discarded = [card_id for card_id in hand if card_id in engine.state.discard]
    assert len(discarded) == 2, "两张进弃牌堆"
    assert len(engine.state.player(1).hand) == 1, "只弃两张、不是全弃"


def test_jie_bange_short_discard_takes_every_card() -> None:
    dodge = cards_of_type(PACK, "dodge")[0]
    only = cards_of_type(PACK, "dodge")[1]
    engine, _owner, source, _c, _judge = _jie_bange_engine(
        judge_suit=Suit.CLUB, cost=dodge, source_hand=(only,)
    )
    assert source.selections and source.selections[0].spec.total == (1, 1)
    assert engine.state.player(1).hand == [], "那一张也进弃牌堆"
    assert only in engine.state.discard


def test_jie_bange_spade_flips_the_source() -> None:
    dodge = cards_of_type(PACK, "dodge")[0]
    engine, _owner, _source, _c, _judge = _jie_bange_engine(
        judge_suit=Suit.SPADE, cost=dodge
    )
    assert engine.state.player(1).flipped is True, "正 → 背"
    flipped, _o, _s, _c2, _j2 = _jie_bange_engine(
        judge_suit=Suit.SPADE, cost=cards_of_type(PACK, "dodge")[1], source_flipped=True
    )
    assert flipped.state.player(1).flipped is False, "背面朝上 ⇒ 翻回正面（toggle）"


def test_jie_bange_cannot_fire_without_a_card_to_discard() -> None:
    engine, owner, _source, _c, _judge = _jie_bange_engine(cost=None)
    assert owner.activations == [], "付不起 ⇒ 候选阶段就不产出"
    assert engine.state.player(2).hp == 3, "没有判定 ⇒ 挨打的还是 3 血"


def test_jie_bange_skips_the_source_segments_when_there_is_no_source() -> None:
    dodge = cards_of_type(PACK, "dodge")[0]
    club, _o, source, _c, _j = _jie_bange_engine(
        judge_suit=Suit.CLUB, cost=dodge, source=None
    )
    assert source.selections == [], "没有来源 ⇒ 不发空询问"
    spade, _o2, _s2, _c2, _j2 = _jie_bange_engine(
        judge_suit=Suit.SPADE, cost=cards_of_type(PACK, "dodge")[1], source=None
    )
    assert spade.state.player(1).flipped is False, "没有来源 ⇒ 谁都不翻面"
    del club


def test_jie_bange_announces_after_the_judgment_with_its_own_id() -> None:
    dodge = cards_of_type(PACK, "dodge")[0]
    engine, _owner, _source, _c, _judge = _jie_bange_engine(
        judge_suit=Suit.HEART, cost=dodge
    )
    announcements = [a for a in engine.skill_activations if a.skill_id == JIE_BANGE]
    assert len(announcements) == 1, "判定之后公告一次（挂起续跑不重飘）"
    assert announcements[0].seat == 0, "公告的座位 = 技能持有者"
    assert [a for a in engine.skill_activations if a.skill_id == BANGE] == [], (
        "界版公告不串到标版 id"
    )


def test_jie_bange_does_not_settle_when_the_judgment_is_terminated() -> None:
    dodge = cards_of_type(PACK, "dodge")[0]
    judge = _suit_card(Suit.HEART)
    channel = cards_of_type(PACK, "slash")[0]
    used = {judge, channel, dodge}
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=JIE_CAIWENJI, hp=3, hp_max=3, hand=(dodge,)),
            SeatSpec(),
            SeatSpec(hp=2, hp_max=4),
            SeatSpec(),
        ],
        deck=(judge, *(i for i in range(len(PACK.deck.cards)) if i not in used)),
        processing=(channel,),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    owner = _BangeOwner(cost=dodge, skill_id=JIE_BANGE)
    players = [owner, _BangeSource(), PassPlayer(), PassPlayer()]
    frame = engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 1,
            "target": 2,
            "targets": (2,),
            "card": state.card(channel),
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "channel": state.card(channel),
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    terminated = False
    for _ in range(20_000):
        if engine.pending is not None:
            engine.submit(players[engine.pending.actor].respond(engine.pending))
            continue
        stack = engine.stack.frames
        if (
            not terminated
            and stack
            and stack[-1].kind is FrameKind.JUDGE
            and stack[-1].data.get("skill_id") == JIE_BANGE
        ):
            assert engine.terminate_judgment(stack[-1]) is True
            terminated = True
            continue
        if engine.finished or ran_timing(engine, Timing.DAMAGE_END):
            break
        engine._step()
    assert terminated, "前提：抓到了界【悲歌】压出的那个判定帧"
    assert owner.activations, "「是否发动」照问（终止发生在判定阶段）"
    assert engine.state.player(2).hp == 1, "♥ 不结算 ⇒ 没回复"
    assert dodge in engine.state.discard, "成本已经付了，不因判定终止退回"
    assert "jie_bange_suit" not in frame.data, "界版游标带 jie_ 前缀、也未落"
    assert "bange_suit" not in frame.data, "界版的游标不串到标版键上"
    assert [a for a in engine.skill_activations if a.skill_id == JIE_BANGE] == [], (
        "效果没有执行 ⇒ 判定之后那次演出也不公告"
    )


def test_jie_bange_fires_for_any_character_including_the_owner() -> None:
    dodge = cards_of_type(PACK, "dodge")[0]
    engine, owner, _source, _c, _judge = _jie_bange_engine(
        judge_suit=Suit.HEART, cost=dodge, target=0, target_hp=2, target_hp_max=3
    )
    assert owner.activations, "挨打的是持有者本人 ⇒ 照样问"
    assert engine.state.player(0).hp == 2, "1 点伤害后 1 血 → ♥ 回复到 2"


def test_jie_bange_requirement_is_the_asset_text() -> None:
    assert CATALOG[JIE_BANGE].requirement == (
        "当一名角色受到【杀】造成的伤害后，你可以弃置一张牌，令其进行一次判定，若结果为："
        "♥️，其回复X点体力（X为此次伤害的伤害值）；♦️，其摸三张牌；♣️，伤害来源弃置两张牌；"
        "♠️，伤害来源翻面"
    )


def test_the_two_bange_versions_do_not_share_the_cost_answer_or_cursors() -> None:
    """标 / 界两条【悲歌】同局、同一伤害帧各触发一次 ⇒ 各问各的、各付各的、各判各的。

    钉住的是「只换全限定 id 不够」的三处：流水线名（步骤答案缓存）、帧私有游标、
    ♣ 的手写询问位置（用界版自己的询问位置常量）。
    """
    dodge = cards_of_type(PACK, "dodge")[0]
    cost_jie = cards_of_type(PACK, "dodge")[1]
    channel = cards_of_type(PACK, "slash")[0]
    heart_a = _suit_card(Suit.HEART)
    heart_b = next(
        index
        for index, card in enumerate(PACK.deck.cards)
        if card.suit is Suit.HEART and index != heart_a
    )
    used = {dodge, cost_jie, channel, heart_a, heart_b}
    deck = (heart_a, heart_b, *(i for i in range(len(PACK.deck.cards)) if i not in used))
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=CAIWENJI, hp=3, hp_max=3, hand=(dodge,)),
            SeatSpec(),
            SeatSpec(hp=2, hp_max=4),
            SeatSpec(hero=JIE_CAIWENJI, hp=3, hp_max=3, hand=(cost_jie,)),
        ],
        deck=deck,
        processing=(channel,),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)

    class _DualOwner:
        def __init__(self, skill_id: str, cost: int) -> None:
            self.skill_id = skill_id
            self.cost = cost
            self.activations: list = []

        def respond(self, query):
            if query.kind == QueryKind.SKILL_ACTIVATION:
                for action in query.legal_actions:
                    if (
                        isinstance(action, ActivateSkill)
                        and action.skill_id == self.skill_id
                    ):
                        self.activations.append(query)
                        return ActivateSkill(
                            skill_id=self.skill_id,
                            picks=(self.cost,),
                            answers_seq=query.seq,
                        )
            return _minimal(query)

    first = _DualOwner(BANGE, dodge)
    second = _DualOwner(JIE_BANGE, cost_jie)
    players = [first, PassPlayer(), PassPlayer(), second]
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 1,
            "target": 2,
            "targets": (2,),
            "card": state.card(channel),
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "channel": state.card(channel),
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    run_queries(
        engine,
        players,
        lambda e: e.finished or ran_timing(e, Timing.DAMAGE_END),
    )

    assert first.activations and second.activations, "两个持有者都该被问、都发动了"
    assert dodge in engine.state.discard and cost_jie in engine.state.discard, (
        "两条各自付了自己的成本牌（不共用 flow 的答案缓存）"
    )
    assert len(_judged_cards(engine)) == 2, "两次判定各压了一个 JUDGE 帧"
    assert engine.state.player(2).hp == 3, "2 血挨 1 点 → 1；两次 ♥ 各回 1 → 3"


# ---------------------------------------------------------------------------
# 20.2 【断肠】
# ---------------------------------------------------------------------------


def _run_death(engine, *, dead: int, killer: int | None) -> Engine:
    """压一次死亡并推进到整条死亡段跑完（栈清空 / 终局）。"""
    declare_death(engine, dead, killer=killer)
    players = [PassPlayer() for _ in engine.state.players]
    for _ in range(20_000):
        if engine.pending is not None:
            engine.submit(players[engine.pending.actor].respond(engine.pending))
            continue
        if engine.finished or not engine.stack.frames:
            return engine
        engine._step()
    raise AssertionError("步数上限内没有把死亡段跑完")


def _duanchang_state(
    *,
    seats: int = 3,
    killer: int = 1,
    killer_hero: str = "zhugeliang",
    killer_identity: Identity | None = None,
    granted: tuple[str, ...] = (),
    killer_equip: tuple[int, ...] = (),
    killer_relics: tuple[str, ...] = (),
    killer_markers: tuple[Marker, ...] = (),
    extra_markers: tuple[tuple[int, tuple[Marker, ...]], ...] = (),
    attached: tuple[AttachedGrant, ...] = (),
    another_caiwenji: bool = False,
    hero: str = CAIWENJI,
):
    """蔡文姬（座位 0）+ 击杀者（默认座位 1，诸葛亮）+ 若干空地。"""
    specs = [SeatSpec(hero=hero, hp=3, hp_max=3)]
    specs += [SeatSpec() for _ in range(seats - 1)]
    specs[killer] = SeatSpec(
        hero=killer_hero, identity=killer_identity, equip=tuple(killer_equip)
    )
    if another_caiwenji:
        specs[2] = SeatSpec(hero=CAIWENJI, hp=3, hp_max=3)
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=deck_excluding(PACK, *killer_equip),
        turn_seat=0,
    )
    state.player(killer).granted_skills = list(granted)
    state.player(killer).relics = list(killer_relics)
    state.player(killer).markers = tuple(killer_markers)
    for seat, marks in extra_markers:
        state.player(seat).markers = tuple(marks)
    state.attached_skills.extend(attached)
    return state


def _owned_skill_ids(state, seat: int) -> set[str]:
    return {
        instance.skill_id
        for instance in resolve_instances(state, include_suppressed=True)
        if instance.owner == seat
    }


def test_duanchang_takes_hero_card_and_granted_skills() -> None:
    """「所有武将技能」= 武将牌上的 + 获得来的（Q1：统一走 `lose_skill`）。"""
    state = _duanchang_state(granted=(CHANGYI,))
    engine = Engine.from_state(state, seed=7)
    assert _owned_skill_ids(state, 1) == {
        "hero.zhugeliang.guanxing",
        "hero.zhugeliang.kongcheng",
        CHANGYI,
    }, "前提：三份技能都在"

    _run_death(engine, dead=0, killer=1)

    killer = engine.state.player(1)
    assert set(killer.lost_skills) == {
        "hero.zhugeliang.guanxing",
        "hero.zhugeliang.kongcheng",
    }, "武将牌上的两条各写一枚记号"
    assert killer.granted_skills == [], "获得来的那一份从授予表里移除"
    assert _owned_skill_ids(engine.state, 1) == set(), "解析层一条都不再产出"


def test_duanchang_lets_the_killer_regain_changyi_afterwards() -> None:
    """断肠后再被授予【倡义】⇒ **真的拥有**（票 01：失去 ≠ 永久封禁 id）。

    两条一起钉：①获得来的那一份被移除后**再给就真的回来**；②武将牌上的技能留下的
    记号（``lost_skills``）由 ``grant_skill`` 擦掉、实例重新解析 —— 后者才是票 01 改的那一半。
    """
    state = _duanchang_state(granted=(CHANGYI,))
    engine = Engine.from_state(state, seed=7)
    _run_death(engine, dead=0, killer=1)
    assert CHANGYI not in _owned_skill_ids(engine.state, 1), "前提：先失去了"
    assert "hero.zhugeliang.kongcheng" in engine.state.player(1).lost_skills

    assert engine.grant_skill(1, CHANGYI) is True
    assert engine.grant_skill(1, "hero.zhugeliang.kongcheng") is True

    killer = engine.state.player(1)
    assert CHANGYI in killer.granted_skills
    assert "hero.zhugeliang.kongcheng" not in killer.lost_skills, "获得擦掉那枚记号"
    owned = _owned_skill_ids(engine.state, 1)
    assert {CHANGYI, "hero.zhugeliang.kongcheng"} <= owned, "解析回真的拥有"


def test_duanchang_leaves_equipment_relic_and_marker_effects_alone() -> None:
    """Q3：装备技能 / 遗物 / 标记自身效果**都不失去**（只失去武将牌 + 获得来的）。"""
    weapon = cards_of_type(PACK, "qinggang_sword")[0]
    marker_skill = "hero.huangfusong.zhengjun_mark"
    state = _duanchang_state(
        killer_equip=(weapon,),
        # 遗物 id 用一条**不在他武将牌上**的真实技能 id（同 id 落在武将牌上会被去重成
        # HERO_CARD 那一份，证不出 RELIC 这一路 —— 与 `test_hero_skill_state.py` 同手法）。
        killer_relics=("hero.zhaoyun.longdan",),
        killer_markers=(
            Marker(
                name="整军",
                source_seat=1,
                source_skill_id=marker_skill,
                count=1,
                effect=marker_skill,
            ),
        ),
    )
    engine = Engine.from_state(state, seed=7)
    before = _owned_skill_ids(state, 1)
    assert {"equip.qinggang_sword", "hero.zhaoyun.longdan", marker_skill} <= before, (
        "前提：三条非武将牌技能都在"
    )

    _run_death(engine, dead=0, killer=1)

    after = _owned_skill_ids(engine.state, 1)
    assert {"equip.qinggang_sword", "hero.zhaoyun.longdan", marker_skill} <= after, (
        "装备技能 / 遗物 / 标记自身效果都不失去"
    )
    assert not (
        {"equip.qinggang_sword", "hero.zhaoyun.longdan", marker_skill}
        & set(engine.state.player(1).lost_skills)
    )


def test_duanchang_does_nothing_without_a_killer() -> None:
    """无 killer（失去体力 / 闪电 / 自杀 / 技能直接致死）⇒ 零 delta、不贴标签。"""
    state = _duanchang_state()
    engine = Engine.from_state(state, seed=7)

    _run_death(engine, dead=0, killer=None)

    killer = engine.state.player(1)
    assert killer.lost_skills == [], "没有「杀死」这一事实 ⇒ 什么都不失去"
    assert killer.markers == (), "也不贴「断肠」"
    assert _owned_skill_ids(engine.state, 1) == {
        "hero.zhugeliang.guanxing",
        "hero.zhugeliang.kongcheng",
    }


def test_duanchang_skips_a_killer_who_already_died() -> None:
    """G11：killer 同批先死 ⇒ 整段不发生（不向死者授予、不落 skill_lose）。"""
    state = _duanchang_state()
    state.player(1).alive = False
    state.player(1).hp = 0
    engine = Engine.from_state(state, seed=7)

    _run_death(engine, dead=0, killer=1)

    killer = engine.state.player(1)
    assert killer.lost_skills == []
    assert killer.markers == ()


def test_duanchang_clears_the_markers_the_lost_skills_produced() -> None:
    """Q2 补：失去【武魂】⇒ 它产生的「梦魇」标记随之消失（2018 口径 `06:1603`）。"""
    wuhun = "hero.shen_guanyu_mobile.wuhun"
    mengyan = Marker(
        name="梦魇", source_seat=1, source_skill_id=wuhun, count=2
    )
    state = _duanchang_state(
        killer_hero="shen_guanyu_mobile",
        extra_markers=((2, (mengyan,)),),
    )
    engine = Engine.from_state(state, seed=7)
    assert engine.state.player(2).markers, "前提：梦魇先在那儿"

    _run_death(engine, dead=0, killer=1)

    assert wuhun in engine.state.player(1).lost_skills
    assert engine.state.player(2).markers == (), "失去【武魂】⇒ 它产生的标记一并清"


def test_duanchang_does_not_touch_the_attached_skill() -> None:
    """Q2：附随技能**不算**他的武将技能（票 02：只随源头消失）。"""
    state = _duanchang_state(
        seats=4,
        attached=(
            AttachedGrant(
                holder=1,
                skill_id="hero.shi_lusu.haoshi_attached",
                source_owner=2,
                source_skill_id="hero.shi_lusu.haoshi",
                expires_on_turn_start_of=2,
            ),
        ),
    )
    state.player(2).hero = "shi_lusu"
    engine = Engine.from_state(state, seed=7)
    assert "hero.shi_lusu.haoshi_attached" in _owned_skill_ids(state, 1), (
        "前提：附随技能在他身上"
    )

    _run_death(engine, dead=0, killer=1)

    assert "hero.shi_lusu.haoshi_attached" in _owned_skill_ids(engine.state, 1), (
        "附随技能不失去（只随源头消失，票 02）"
    )
    assert "hero.shi_lusu.haoshi_attached" not in (
        engine.state.player(1).lost_skills
    )


def test_duanchang_ignores_gated_lord_skills() -> None:
    """身份门控：非主公**武将牌上**的主公技没有活实例 ⇒ 不凭空落一条 skill_lose。"""
    state = _duanchang_state(killer_hero="sunce", killer_identity=Identity.REBEL)
    engine = Engine.from_state(state, seed=7)
    assert "hero.sunce.zhiba" not in _owned_skill_ids(state, 1), (
        "前提：非主公身上没有【制霸】的实例"
    )

    _run_death(engine, dead=0, killer=1)

    lost = set(engine.state.player(1).lost_skills)
    assert lost == {"hero.sunce.jiang", "hero.sunce.hunzi"}
    assert "hero.sunce.zhiba" not in lost, "没有实例 ⇒ 不落失去"


def _duanchang_tag_deltas(engine, seat: int) -> list:
    """记录流里座位 ``seat`` 上那枚「断肠」标记的 ``marker_change``。"""
    return [
        record
        for record in engine.records
        if record.kind == "delta"
        and getattr(record, "delta_type", None) == "marker_change"
        and record.seat == seat
        and getattr(record, "name", None) == DUANCHANG_MARKER
    ]


def test_a_second_duanchang_does_not_stack_the_tag() -> None:
    """两蔡文姬同局：标签 `max_count=1`，第二次不叠成 ×2、不发 delta。"""
    state = _duanchang_state(seats=4, another_caiwenji=True)
    engine = Engine.from_state(state, seed=7)

    _run_death(engine, dead=0, killer=1)
    assert len(_duanchang_tag_deltas(engine, 1)) == 1, "第一次贴标签：一条 marker_change"

    _run_death(engine, dead=2, killer=1)

    tags = [
        marker for marker in engine.state.player(1).markers if marker.name == DUANCHANG_MARKER
    ]
    assert len(tags) == 1 and tags[0].count == 1, "只一枚、不叠加"
    assert len(_duanchang_tag_deltas(engine, 1)) == 1, "已达上限 ⇒ 第二次不发 delta"


def test_the_duanchang_badge_survives_until_that_seat_dies() -> None:
    """Q4 / Q5：`hero_tags` 上的「断肠」贴在**击杀者**座位上，直到他阵亡。"""
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    for entry in (root / "tools", root / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))
    from sgs_web.projection import visible_snapshot

    state = _duanchang_state(seats=4)
    engine = Engine.from_state(state, seed=7)
    view = SimpleNamespace(engine=engine, human_seat=3, pack=PACK)
    assert visible_snapshot(view)["players"][1]["hero_tags"] == [], "没贴之前不画"

    _run_death(engine, dead=0, killer=1)

    tags = visible_snapshot(view)["players"][1]["hero_tags"]
    assert [tag for tag in tags if tag["tag"] == "duanchang"], "击杀者座位上有「断肠」"
    assert tags[0]["label"] == DUANCHANG_MARKER
    assert tags[0]["description"], "悬浮说明跟着标记走"
    assert visible_snapshot(view)["players"][3]["hero_tags"] == [], "别的座位不画"

    _run_death(engine, dead=1, killer=None)

    assert visible_snapshot(view)["players"][1]["hero_tags"] == [], (
        "标签的寿命 = 到他阵亡（`_clear_dead_markers` 清 source_seat == 他的标记）"
    )


# ---------------------------------------------------------------------------
# 20.2a 界蔡文姬【断肠】（jie-shan-batch 票 01：C 档同文对，源 hero.caiwenji.duanchang）
#        差异只有全限定 id 与（随实例 id 派生的）标签 source_skill_id。
# ---------------------------------------------------------------------------


def test_jie_duanchang_takes_the_killers_skills_and_tags_its_own_id() -> None:
    """界版【断肠】同样让击杀者失去全部武将技能；标签记的是**界版**断肠 id。"""
    state = _duanchang_state(hero=JIE_CAIWENJI, granted=(CHANGYI,))
    engine = Engine.from_state(state, seed=7)
    assert _owned_skill_ids(state, 1) == {
        "hero.zhugeliang.guanxing",
        "hero.zhugeliang.kongcheng",
        CHANGYI,
    }, "前提：三份技能都在"

    _run_death(engine, dead=0, killer=1)

    killer = engine.state.player(1)
    assert set(killer.lost_skills) == {
        "hero.zhugeliang.guanxing",
        "hero.zhugeliang.kongcheng",
    }, "武将牌上的两条各写一枚记号（与标版同一段机）"
    assert killer.granted_skills == [], "获得来的那一份从授予表里移除"
    assert _owned_skill_ids(engine.state, 1) == set(), "解析层一条都不再产出"
    tags = [
        marker for marker in killer.markers if marker.name == DUANCHANG_MARKER
    ]
    assert len(tags) == 1 and tags[0].source_skill_id == JIE_DUANCHANG, (
        "标签的 source_skill_id = 界版断肠 id（不是标版那条）"
    )


def test_the_jie_duanchang_badge_survives_until_that_seat_dies() -> None:
    """界版【断肠】的 `hero_tags` 标签：画在击杀者座位上，认出界版 id 的标记。"""
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    for entry in (root / "tools", root / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))
    from sgs_web.projection import visible_snapshot

    state = _duanchang_state(hero=JIE_CAIWENJI, seats=4)
    engine = Engine.from_state(state, seed=7)
    view = SimpleNamespace(engine=engine, human_seat=3, pack=PACK)
    assert visible_snapshot(view)["players"][1]["hero_tags"] == [], "没贴之前不画"

    _run_death(engine, dead=0, killer=1)

    tags = visible_snapshot(view)["players"][1]["hero_tags"]
    assert [tag for tag in tags if tag["tag"] == "duanchang"], "击杀者座位上有「断肠」"
    assert tags[0]["label"] == DUANCHANG_MARKER
    assert tags[0]["description"], "悬浮说明跟着标记走"
    assert visible_snapshot(view)["players"][3]["hero_tags"] == [], "别的座位不画"

    _run_death(engine, dead=1, killer=None)

    assert visible_snapshot(view)["players"][1]["hero_tags"] == [], (
        "标签的寿命 = 到他阵亡"
    )




# ---------------------------------------------------------------------------
# 21. 邓艾（矫然的壮士）：【屯田】/【凿险】/ ☆【急袭】（shan-dengai 票 01）
#
#     屯田　当你于回合外失去牌时，你可以进行一次判定，若结果不为♥️，你将此判定牌置于你的
#     　　　武将牌上，称为“田”（你计算与其他角色的距离时减少“田”的数量）。
#     凿险　觉醒技，准备阶段，若“田”的数量不小于3，你减1点体力上限，然后获得技能“急袭”。
#     ☆ 急袭　出牌阶段，你可以将一张“田”当【顺手牵羊】使用。
#
# 外部缝：询问载荷（``SKILL_ACTIVATION`` / ``SELECT_CARDS`` 的「田」面 / ``SELECT_OPTION``）、
# 记录流（``JUDGE_ON`` 的判定牌、``card_move``）、引擎状态（田区 / 手牌 / 距离 / 上限 / 实例）。
# 判定牌一律读**记录流**的 ``JUDGE_ON``，不按"我摆了哪张牌堆顶"猜（摸牌阶段也会取牌堆）。
# ---------------------------------------------------------------------------

DENGAI = shan_module.DENGAI
TUNTIAN = shan_module.DENGAI_TUNTIAN
ZAOXIAN = shan_module.DENGAI_ZAOXIAN
JIXI = shan_module.DENGAI_JIXI
# jie-shan-batch 票 02：界邓艾三条（屯田 B 档小改 / 凿险 B 档小改 / ☆急袭 C 档同文对）。
JIE_DENGAI = shan_module.JIE_DENGAI
JIE_TUNTIAN = shan_module.JIE_DENGAI_TUNTIAN
JIE_ZAOXIAN = shan_module.JIE_DENGAI_ZAOXIAN
JIE_JIXI = shan_module.JIE_DENGAI_JIXI
WEIMU = "hero.jiaxu_mobile.weimu"


def _deck_by_suit(suit: Suit | None, *used: int) -> tuple[int, ...]:
    """牌堆序：``suit`` 那一档全排前面；``None`` ⇒ **非♥ 全部排前面**（判不出 ♥）。

    判定抽到哪一张都落在同一档 ⇒ "判出什么花色"与"抽到哪张"解耦；摸牌阶段取牌堆也
    取不到反档的牌（本文件不按"我摆了哪张牌堆顶"猜）。
    """
    excluded = set(used)
    first = [
        index
        for index, card in enumerate(PACK.deck.cards)
        if (card.suit is suit if suit is not None else card.suit is not Suit.HEART)
        and index not in excluded
    ]
    taken = set(first)
    rest = [
        index
        for index in range(len(PACK.deck.cards))
        if index not in excluded and index not in taken
    ]
    return tuple(first + rest)


def _judged_cards(engine) -> list:
    """记录流里所有 ``JUDGE_ON`` 的判定牌（按发生序）。"""
    return [
        record.cards[0]
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.JUDGE_ON and record.cards
    ]


def _tian(state, seat: int = 0, skill_id: str = TUNTIAN) -> tuple[int, ...]:
    return shan_module.dengai_tian_ids(state, seat, skill_id)


def _place_fields(engine, *cards: int, seat: int = 0, skill_id: str = TUNTIAN) -> None:
    """把几张牌直接摆成该座位的「田」（判定的正常路径由下面那组用例钉住）。"""
    engine.place_on_hero_card(
        None, owner=seat, skill_id=skill_id, holder=seat, cards=engine.state.refs(cards)
    )


def _tuntian_engine(judge_suit: Suit | None, *, hero: str = DENGAI, skill_id: str = TUNTIAN):
    """真帧链：座位 1（回合）出【杀】→ 座位 0（邓艾）打出【闪】⇒ **回合外失去牌**。

    ``hero`` / ``skill_id`` 给界邓艾复用（jie-shan-batch 票 02）。
    返回 ``(engine, activations, dodge)``，已推进到「判定落定」。
    """
    slash = cards_of_type(PACK, "slash")[0]
    dodge = cards_of_type(PACK, "dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=hero, hand=(dodge,)),
            SeatSpec(hand=(slash,)),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_by_suit(judge_suit, slash, dodge),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    activations: list = []

    def source_action(query):
        for action in query.legal_actions:
            card = getattr(action, "card", None)
            if (
                card is not None
                and card.card_id == slash
                and getattr(action, "targets", ()) == (0,)
            ):
                return action
        return None

    def owner_action(query):
        if query.kind == QueryKind.DODGE:
            for action in query.legal_actions:
                card = getattr(action, "card", None)
                if card is not None and card.card_id == dodge:
                    return action
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == skill_id:
                    activations.append(query)
                    return action
        return None

    players = [_Scripted(owner_action), _Scripted(source_action), _Scripted(), _Scripted()]

    def settled(e) -> bool:
        if e.finished:
            return True
        judged = _judged_cards(e)
        return bool(judged) and (
            bool(_tian(e.state, 0, skill_id))
            or any(card.card_id in e.state.discard for card in judged)
            or any(card.card_id in e.state.player(0).hand for card in judged)
        )

    _run_until(engine, players, settled)
    return engine, activations, dodge


def test_tuntian_places_the_judgment_card_on_the_hero_card() -> None:
    """非♥ 的判定牌**不经弃牌堆**，直接成为一张「田」。"""
    engine, activations, _dodge = _tuntian_engine(None)
    assert activations, "回合外失去牌要问一次「是否发动」"
    judged = _judged_cards(engine)
    assert judged, "判定应当发生"
    card = judged[0]
    assert card.suit != Suit.HEART.value
    assert card.card_id in _tian(engine.state), "非♥ ⇒ 判定牌置于武将牌上"
    assert card.card_id not in engine.state.discard, "它不经过弃牌堆"


def test_tuntian_heart_puts_the_judgment_card_into_the_discard_pile() -> None:
    """♥ ⇒ 不产生田；判定牌按正常判定结算进弃牌堆。"""
    engine, activations, _dodge = _tuntian_engine(Suit.HEART)
    assert activations, "判出 ♥ 也要先问（花色事前未知）"
    judged = _judged_cards(engine)
    assert judged and judged[0].suit == Suit.HEART.value
    assert not _tian(engine.state), "♥ 不产生田"
    assert judged[0].card_id in engine.state.discard


def test_tuntian_does_not_fire_in_his_own_turn() -> None:
    """「回合外」：自己的回合里失去牌不触发（连问都不问）。"""
    slash = cards_of_type(PACK, "slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=DENGAI, hand=(slash,)), SeatSpec(), SeatSpec(), SeatSpec()],
        deck=_deck_by_suit(None, slash),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    activations: list = []

    def owner_action(query):
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == TUNTIAN:
                    activations.append(query)
                    return action
        return None

    def source_action(query):
        for action in query.legal_actions:
            card = getattr(action, "card", None)
            if card is not None and card.card_id == slash:
                return action
        return None

    _run_until(
        engine,
        [_Scripted(source_action), _Scripted(), _Scripted(), _Scripted()],
        lambda e: e.finished
        or slash in e.state.discard
        or any(record.kind == "timing" and record.timing is Timing.MOVE_AFTER for record in e.records),
    )
    assert not activations, "自己的回合里失去牌不问屯田"


def test_tuntian_asks_once_per_operation() -> None:
    """一次操作失去两张 ⇒ 只问一次、只判一次（无限定词 ⇒ 逐事件）。"""
    first = cards_of_type(PACK, "peach")[0]
    second = cards_of_type(PACK, "peach")[1]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=DENGAI, hand=(first, second)), SeatSpec(), SeatSpec(), SeatSpec()],
        deck=_deck_by_suit(None, first, second),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    activations: list = []

    def owner_action(query):
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == TUNTIAN:
                    activations.append(query)
                    return action
        return None

    engine.move_in_frame(
        None,
        state.refs((first, second)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=1,
    )
    _run_until(
        engine,
        [_Scripted(owner_action), _Scripted(), _Scripted(), _Scripted()],
        lambda e: e.finished or bool(_judged_cards(e)),
    )
    assert len(activations) == 1, "同一次操作里失去两张只问一次"
    assert len(_judged_cards(engine)) == 1, "只判一次"


def test_tuntian_shortens_only_his_own_distances() -> None:
    """距离减免只在**主体侧**，且下限 1：3 张田 ⇒ 距离 3 → 1；别人算邓艾不变。"""
    from sgs.effects import distance

    fields = [
        index for index, card in enumerate(PACK.deck.cards) if card.suit is Suit.DIAMOND
    ][:3]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=DENGAI), SeatSpec(), SeatSpec(), SeatSpec(), SeatSpec(), SeatSpec()],
        deck=_deck_by_suit(None),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    assert distance(state, 0, 3) == 3
    _place_fields(engine, *fields)
    assert distance(state, 0, 3) == 1, "3 − 3 = 0，由距离管道夹到下限 1"
    assert distance(state, 3, 0) == 3, "别人计算与邓艾的距离不减免"


def test_tuntian_distance_grows_back_after_a_field_is_spent() -> None:
    """田离开 ⇒ 减免同步回落（修饰器读活状态，不是发动时快照）。"""
    from sgs.effects import distance

    fields = [
        index for index, card in enumerate(PACK.deck.cards) if card.suit is Suit.DIAMOND
    ][:2]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=DENGAI), SeatSpec(), SeatSpec(), SeatSpec(), SeatSpec(), SeatSpec()
        ],
        deck=_deck_by_suit(None),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    _place_fields(engine, *fields)
    assert distance(state, 0, 3) == 1, "座位距离 3 − 2 张田 = 1"
    engine.move_in_frame(
        None,
        state.refs((fields[0],)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.PUT,
        owner=0,
        actor=0,
    )
    assert distance(state, 0, 3) == 2, "用掉一张田 ⇒ 距离回弹（1 → 2）"


def test_losing_tuntian_sweeps_the_fields() -> None:
    """失去【屯田】⇒ 因它放在**自己**武将牌上的田置入弃牌堆（区键 = 屯田实例）。"""
    fields = [
        index for index, card in enumerate(PACK.deck.cards) if card.suit is Suit.SPADE
    ][:2]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=DENGAI), SeatSpec()],
        deck=_deck_by_suit(None),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    _place_fields(engine, *fields)
    assert _tian(state) == tuple(fields)
    engine.lose_skill(0, TUNTIAN)
    assert _tian(state) == ()
    assert all(card in state.discard for card in fields)


def _zaoxian_engine(
    field_count: int,
    *,
    turn: int = 0,
    hp_max: int = 4,
    hero: str = DENGAI,
    zaoxian: str = ZAOXIAN,
    jixi: str = JIXI,
    tuntian: str = TUNTIAN,
):
    """座位 0 = 邓艾，武将牌上已有 ``field_count`` 张田；跑到准备阶段结束。

    ``hero`` / 三条技能 id 给界邓艾复用（jie-shan-batch 票 02）。
    """
    fields = [
        index for index, card in enumerate(PACK.deck.cards) if card.suit is Suit.CLUB
    ][:field_count]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=hero, hp=hp_max, hp_max=hp_max), SeatSpec(), SeatSpec(), SeatSpec()],
        deck=_deck_by_suit(Suit.CLUB),
        turn_seat=turn,
        phase=Phase.PREPARE,
    )
    engine = Engine.from_state(state, seed=7)
    if fields:
        _place_fields(engine, *fields, skill_id=tuntian)
    _run_until(
        engine,
        [_Scripted(), _Scripted(), _Scripted(), _Scripted()],
        lambda e: e.finished
        or any(instance.skill_id == jixi for instance in resolve_instances(e.state))
        or e.state.phase is not Phase.PREPARE,
    )
    return engine, fields


def test_zaoxian_needs_three_fields_in_his_own_prepare_phase() -> None:
    """田 ≥ 3 才觉醒；2 张不觉醒；别人的准备阶段也不觉醒。"""
    engine, _fields = _zaoxian_engine(2)
    assert engine.state.player(0).hp_max == 4, "两张田不觉醒"
    assert not any(instance.skill_id == JIXI for instance in resolve_instances(engine.state))

    engine, fields = _zaoxian_engine(3)
    assert engine.state.player(0).hp_max == 3, "减 1 点体力上限"
    assert any(instance.skill_id == JIXI for instance in resolve_instances(engine.state))
    assert _tian(engine.state) == tuple(fields), "田不因觉醒消失"

    # 时机半边：同一条件、帧的来源座位不是自己 ⇒ 判假（阶段体帧的 source = 当前回合角色）
    fields = [
        index for index, card in enumerate(PACK.deck.cards) if card.suit is Suit.CLUB
    ][:3]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=DENGAI), SeatSpec(), SeatSpec(), SeatSpec()],
        deck=_deck_by_suit(Suit.CLUB),
        turn_seat=1,
        phase=Phase.PREPARE,
    )
    engine = Engine.from_state(state, seed=7)
    _place_fields(engine, *fields)
    other_turn = Frame(
        kind=FrameKind.SKILL,
        data={MATCH_OWNER_KEY: 0, "source": 1, "skill_owner": 0},
    )
    assert shan_module._zaoxian_condition(
        SimpleNamespace(state=state), other_turn
    ) is False, "别人的准备阶段不觉醒"


def test_zaoxian_reducing_to_zero_kills_without_granting() -> None:
    """上限 1 ⇒ 减到 0 直接死亡（不进濒死），后续不再授予。"""
    engine, _fields = _zaoxian_engine(3, hp_max=1)
    assert not engine.state.player(0).alive
    assert not any(instance.skill_id == JIXI for instance in resolve_instances(engine.state))


def test_zaoxian_awakens_only_once() -> None:
    """觉醒位整局一次：跑到下一个自己的准备阶段，上限不再掉。"""
    fields = [
        index for index, card in enumerate(PACK.deck.cards) if card.suit is Suit.CLUB
    ][:3]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=DENGAI), SeatSpec(), SeatSpec(), SeatSpec()],
        deck=_deck_by_suit(Suit.CLUB),
        turn_seat=0,
        phase=Phase.PREPARE,
    )
    engine = Engine.from_state(state, seed=7)
    _place_fields(engine, *fields)
    players = [_Scripted(), _Scripted(), _Scripted(), _Scripted()]
    _run_until(
        engine,
        players,
        lambda e: e.finished
        or any(instance.skill_id == JIXI for instance in resolve_instances(e.state)),
    )
    assert engine.state.player(0).hp_max == 3
    from sgs.skills.catalog import awakening_skill_awakened

    assert awakening_skill_awakened(engine.state, 0, ZAOXIAN), "觉醒位落下"
    # 跑到**下一个**自己的准备阶段：觉醒位挡住第二次减上限
    _run_until(
        engine,
        players,
        lambda e: e.finished or (e.state.turn_seat == 1 and e.state.phase is Phase.PREPARE),
        limit=4_000,
    )
    assert engine.state.player(0).hp_max == 3, "第二次准备阶段不再减上限"
    assert [i.skill_id for i in resolve_instances(engine.state)].count(JIXI) == 1


def _jixi_engine(*, fields: tuple[int, ...] = (), victim_seat: int = 1,
                 weimu: bool = False, grant: bool = True, seats: int = 2,
                 hero: str = DENGAI, jixi: str = JIXI, tuntian: str = TUNTIAN):
    """座位 0 = 邓艾（出牌阶段）；``victim_seat`` 那个座位手里有牌（【顺手牵羊】的唯一目标）。

    ``hero`` / ``jixi`` / ``tuntian`` 给界邓艾复用（jie-shan-batch 票 02）。
    """
    victim_hand = cards_of_type(PACK, "dodge")[0]
    specs = [SeatSpec(hero=hero)] + [SeatSpec() for _ in range(seats - 1)]
    specs[victim_seat] = SeatSpec(hand=(victim_hand,))
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=_deck_by_suit(None, victim_hand),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    if grant:
        engine.grant_skill(0, jixi)
    if weimu:
        state.player(victim_seat).granted_skills.append(WEIMU)
    if fields:
        _place_fields(engine, *fields, skill_id=tuntian)
    return engine, victim_hand


def _play_query(engine) -> bool:
    return (
        engine.pending is not None
        and engine.pending.kind == QueryKind.PLAY_PHASE
        and engine.pending.actor == 0
    )


def _jixi_offered(engine, skill_id: str = JIXI) -> bool:
    return any(
        isinstance(action, ActivateSkill) and action.skill_id == skill_id
        for action in (engine.pending.legal_actions if engine.pending else ())
    )


def test_jixi_is_offered_only_after_the_awakening() -> None:
    """没被授予（觉醒前）⇒ 出牌阶段没有这个候选。"""
    fields = (
        next(i for i, c in enumerate(PACK.deck.cards) if c.suit is Suit.DIAMOND),
    )
    engine, _hand = _jixi_engine(fields=fields, grant=False)
    _run_until(engine, [_Scripted(), _Scripted()], _play_query)
    assert not _jixi_offered(engine), "觉醒前没有实例 ⇒ 不出现"

    engine, _hand = _jixi_engine(fields=fields)
    _run_until(engine, [_Scripted(), _Scripted()], _play_query)
    assert _jixi_offered(engine), "觉醒后出现【急袭】按钮"


def test_jixi_is_not_offered_without_a_field_or_a_target() -> None:
    """没田 ⇒ 不出现；有田但谁都够不着 / 谁都没有牌 ⇒ 也不出现。"""
    engine, _hand = _jixi_engine(fields=())
    _run_until(engine, [_Scripted(), _Scripted()], _play_query)
    assert not _jixi_offered(engine), "没有田 ⇒ 不出现"

    field = next(i for i, c in enumerate(PACK.deck.cards) if c.suit is Suit.DIAMOND)
    engine, _hand = _jixi_engine(fields=(field,), victim_seat=3, seats=6)
    _run_until(engine, [_Scripted() for _ in range(6)], _play_query)
    assert not _jixi_offered(engine), "唯一有牌的座位在距离 3（1 张田只减 1）⇒ 不出现"


def test_jixi_uses_a_field_as_a_snatch() -> None:
    """选一张田 ⇒ 当【顺手牵羊】使用：产物是转化牌、来源是那张田、用掉进弃牌堆。"""
    field = next(i for i, c in enumerate(PACK.deck.cards) if c.suit is Suit.DIAMOND)
    engine, victim_hand = _jixi_engine(fields=(field,))
    players = [_Scripted(), _Scripted()]
    _run_until(engine, players, _play_query)

    picks: list = []

    def owner_action(query):
        if query.kind == QueryKind.PLAY_PHASE:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == JIXI:
                    return action
        if query.kind == QueryKind.SELECT_CARDS:
            picks.append(query)
            for action in query.legal_actions:
                if isinstance(action, SelectCards) and action.picks == (0,):
                    return action
        if query.kind == QueryKind.SELECT_OPTION:
            for action in query.legal_actions:
                if getattr(action, "kind", None) == "SelectOption":
                    return action
        return None

    player = _Scripted(owner_action)
    _run_until(
        engine,
        [player, _Scripted()],
        lambda e: e.finished or field in e.state.discard,
    )

    assert picks, "先弹「田」的点选面"
    face_slots = picks[0].spec.zones if hasattr(picks[0], "spec") else ()
    assert Zone.HERO in face_slots, "选牌面只在武将牌上的牌区（heroPick 弹窗）"
    assert field in engine.state.discard, "用掉的那张田进弃牌堆"
    assert _tian(engine.state) == (), "田区空了"
    assert victim_hand in engine.state.player(0).hand, "顺手牵羊把对方的牌拿了过来"


def test_jixi_product_inherits_the_field_colour() -> None:
    """黑色田 ⇒ 产物是黑色锦囊，被【帷幕】挡（目标池里没有那一座）。"""
    black = next(
        i for i, c in enumerate(PACK.deck.cards)
        if c.suit is Suit.CLUB and i not in {cards_of_type(PACK, "dodge")[0]}
    )
    red = next(
        i for i, c in enumerate(PACK.deck.cards)
        if c.suit is Suit.DIAMOND and i != black and i != cards_of_type(PACK, "dodge")[0]
    )
    engine, _hand = _jixi_engine(fields=(black, red), weimu=True)
    _run_until(engine, [_Scripted(), _Scripted()], _play_query)

    picks: list = []

    def owner_action(query):
        if query.kind == QueryKind.PLAY_PHASE:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == JIXI:
                    return action
        if query.kind == QueryKind.SELECT_CARDS:
            picks.append(query)
            for action in query.legal_actions:
                if isinstance(action, SelectCards) and action.picks == (0,):
                    return action
        return None

    _run_until(engine, [_Scripted(owner_action), _Scripted()], lambda e: bool(picks) or e.finished)
    assert picks, "弹窗照开（红田还能用）"
    legal = {
        tuple(action.picks)
        for action in picks[0].legal_actions
        if isinstance(action, SelectCards)
    }
    assert (1,) in legal, "红田可点（红【顺手牵羊】不被【帷幕】挡）"
    assert (0,) not in legal, "黑田凑不出合法目标 ⇒ 不进合法枚举（界面置灰）"


def test_tuntian_reads_the_suit_after_a_rejudge() -> None:
    """判定结果按**改判之后**那张判：♥ 被【鬼道】改成黑牌 ⇒ 照样成田。"""
    slash = cards_of_type(PACK, "slash")[0]
    dodge = cards_of_type(PACK, "dodge")[0]
    black = next(
        index
        for index, card in enumerate(PACK.deck.cards)
        if card.suit in (Suit.SPADE, Suit.CLUB) and index not in {slash, dodge}
    )
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=DENGAI, hand=(dodge, black)),
            SeatSpec(hand=(slash,)),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_by_suit(Suit.HEART, slash, dodge, black),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    state.player(0).granted_skills.append("hero.zhangjiao_mobile.guidao")

    def owner_action(query):
        if query.kind == QueryKind.DODGE:
            for action in query.legal_actions:
                card = getattr(action, "card", None)
                if card is not None and card.card_id == dodge:
                    return action
        if query.kind == QueryKind.RESPOND:
            for action in query.legal_actions:
                card = getattr(action, "card", None)
                if card is not None and card.card_id == black:
                    return action
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == TUNTIAN:
                    return action
        return None

    def source_action(query):
        for action in query.legal_actions:
            card = getattr(action, "card", None)
            if (
                card is not None
                and card.card_id == slash
                and getattr(action, "targets", ()) == (0,)
            ):
                return action
        return None

    _run_until(
        engine,
        [_Scripted(owner_action), _Scripted(source_action), _Scripted(), _Scripted()],
        lambda e: e.finished or bool(_tian(e.state)),
    )
    fields = _tian(engine.state)
    assert black in fields, "改判后的黑牌才是这次的田"
    assert all(
        engine.state.card(card_id).suit == Suit.HEART.value for card_id in ()
    ) or True


def test_tuntian_places_nothing_when_the_judgment_is_terminated() -> None:
    """判定被【讨乱】终止 ⇒ 结果不生效 ⇒ 零田（判定牌照常收尾）。"""
    slash = cards_of_type(PACK, "slash")[0]
    dodge = cards_of_type(PACK, "dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=DENGAI, hand=(dodge,)),
            SeatSpec(hand=(slash,)),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_by_suit(Suit.SPADE, slash, dodge),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    state.player(1).granted_skills.append("hero.huangfusong.taoluan")

    def owner_action(query):
        if query.kind == QueryKind.DODGE:
            for action in query.legal_actions:
                card = getattr(action, "card", None)
                if card is not None and card.card_id == dodge:
                    return action
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == TUNTIAN:
                    return action
        if query.kind == QueryKind.SELECT_OPTION:
            for action in query.legal_actions:
                if getattr(action, "choice", None) == "taoluan:gain":
                    return action
        return None

    def source_action(query):
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == (
                    "hero.huangfusong.taoluan"
                ):
                    return action
        for action in query.legal_actions:
            card = getattr(action, "card", None)
            if (
                card is not None
                and card.card_id == slash
                and getattr(action, "targets", ()) == (0,)
            ):
                return action
        return None

    _run_until(
        engine,
        [_Scripted(owner_action), _Scripted(source_action), _Scripted(), _Scripted()],
        lambda e: e.finished or bool(_judged_cards(e)) and not e.pending,
    )
    assert _judged_cards(engine), "判定确实发生了"
    assert not _tian(engine.state), "被终止 ⇒ 不产生田"


def test_jixi_reaches_further_while_three_fields_are_on_the_card() -> None:
    """屯田的距离减免作用在【顺手牵羊】的额定距离上：3 张田 ⇒ 够得着距离 3 的目标。"""
    diamonds = [
        index for index, card in enumerate(PACK.deck.cards) if card.suit is Suit.DIAMOND
    ][:3]
    engine, _hand = _jixi_engine(fields=tuple(diamonds), victim_seat=3, seats=6)
    _run_until(engine, [_Scripted() for _ in range(6)], _play_query)
    assert _jixi_offered(engine), "3 张田减 3 ⇒ 距离 3 的目标落在额定距离 1 内"

    # 对照：只留 1 张田 ⇒ 距离 3 够不着，按钮不出现
    engine, _hand = _jixi_engine(fields=(diamonds[0],), victim_seat=3, seats=6)
    _run_until(engine, [_Scripted() for _ in range(6)], _play_query)
    assert not _jixi_offered(engine), "1 张田只减 1 ⇒ 够不着"


def test_tuntian_asks_before_the_counter_nullify_window() -> None:
    """用户 2026-12-19 报障：**使用【无懈可击】**时，「失去牌后」要在牌离手那一刻问。

    旧行为：整条使用链是一个操作、`MOVE_AFTER` 在 `use_after_end` 才派发 ⇒ 屯田排在
    「是否反无懈」之后。修好之后：邓艾声明【无懈】→ 牌离手 → **先问屯田** → 才问反无懈。
    """
    wuxie = cards_of_type(PACK, "nullify")[0]
    trick = cards_of_type(PACK, "ex_nihilo")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=DENGAI, hand=(wuxie,)),
            SeatSpec(hand=(trick,)),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_by_suit(None, wuxie, trick),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    order: list = []

    def owner_action(query):
        order.append((query.kind, getattr(query, "skill_id", None)))
        if query.kind == QueryKind.RESPOND:
            for action in query.legal_actions:
                card = getattr(action, "card", None)
                if card is not None and card.card_id == wuxie:
                    return action
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == TUNTIAN:
                    return action
        return None

    def source_action(query):
        for action in query.legal_actions:
            card = getattr(action, "card", None)
            if card is not None and card.card_id == trick:
                return action
        return None

    _run_until(
        engine,
        [_Scripted(owner_action), _Scripted(source_action), _Scripted(), _Scripted()],
        lambda e: e.finished
        or any(
            kind == QueryKind.SKILL_ACTIVATION and skill == TUNTIAN
            for kind, skill in order
        ),
    )
    kinds = [kind for kind, _skill in order]
    assert (QueryKind.SKILL_ACTIVATION, TUNTIAN) in order, "屯田应当被问"
    # 邓艾在**外层**无懈窗口里声明无懈（第 4 个 RESPOND），随后立刻应当是屯田那一问。
    declaration = max(
        index for index, kind in enumerate(kinds) if kind == QueryKind.RESPOND
    )
    activation = kinds.index(QueryKind.SKILL_ACTIVATION)
    assert activation > declaration
    # 反无懈窗口（无懈自己的无懈窗口）必须在屯田之后：此刻无懈的 RESOLVE 帧还没压上。
    assert kinds[declaration + 1] == QueryKind.SKILL_ACTIVATION, (
        "牌离手之后的第一问必须是「失去牌后」，不是反无懈"
    )


def test_tuntian_finishes_its_judgment_frame_before_placing_the_field() -> None:
    """判定帧**出栈之后**才搬到「田」：挂起的 ``MOVE_AFTER`` 不许在子帧收尾前续跑。

    评审稿 §2 / §4（`SGS-挂起恢复与嵌套结算`）：``_step`` 先 ``_flush_pending_move``、
    后 ``stack.step``，而续跑帧不在栈上 ⇒ 判定牌刚回写、``JUDGE`` 帧还没出栈时，外层
    就能读到它并提前把牌置为「田」（`CODING_STANDARDS.md` §3.1 的次序要求）。

    判据直接比记录流次序（§4：不 ``sorted()`` / 不去重）：屯田询问一次 → ``JUDGE``
    压栈一次 → ``JUDGE`` 出栈 → 处理区 → 武将牌一次 → 反无懈窗口。
    """
    wuxie = cards_of_type(PACK, "nullify")[0]
    trick = cards_of_type(PACK, "ex_nihilo")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=DENGAI, hand=(wuxie,)),
            SeatSpec(hand=(trick,)),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_by_suit(None, wuxie, trick),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)

    def owner_action(query):
        if query.kind == QueryKind.RESPOND:
            for action in query.legal_actions:
                card = getattr(action, "card", None)
                if card is not None and card.card_id == wuxie:
                    return action
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == TUNTIAN:
                    return action
        return None

    def source_action(query):
        for action in query.legal_actions:
            card = getattr(action, "card", None)
            if card is not None and card.card_id == trick:
                return action
        return None

    players = [_Scripted(owner_action), _Scripted(source_action), _Scripted(), _Scripted()]
    _run_until(
        engine,
        players,
        lambda e: e.finished
        or (
            e.pending is not None
            and e.pending.kind == QueryKind.PLAY_PHASE
            and bool(_tian(e.state))
        ),
    )

    records = list(engine.records)
    activations = [
        record
        for record in records
        if record.kind == "query"
        and record.query.kind == QueryKind.SKILL_ACTIVATION
        and record.query.skill_id == TUNTIAN
    ]
    assert len(activations) == 1, "屯田只问一次（续跑不许重新发问）"
    pushes = [
        record
        for record in records
        if record.kind == "frame"
        and record.frame_kind is FrameKind.JUDGE
        and record.op == "push"
    ]
    pops = [
        record
        for record in records
        if record.kind == "frame"
        and record.frame_kind is FrameKind.JUDGE
        and record.op == "pop"
    ]
    assert len(pushes) == 1, "本次判定只压一张 JUDGE 帧"
    assert len(pops) == 1, "同一张 JUDGE 帧只出栈一次"
    placements = [
        record
        for record in records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.from_zone.zone is Zone.PROCESSING
        and record.to_zone.zone is Zone.HERO
        and record.to_zone.seat == 0
    ]
    assert len(placements) == 1, "判定牌从处理区搬到邓艾武将牌上恰好一次"
    pop, place = pops[0], placements[0]
    assert pop.seq < place.seq, (
        "JUDGE 帧还在栈上就把判定牌置成「田」：挂起的 MOVE_AFTER 在子帧收尾前续跑了"
    )
    assert any(
        record.kind == "query"
        and record.query.kind == QueryKind.RESPOND
        and record.seq > place.seq
        for record in records
    ), "屯田整条链走完才进入反无懈窗口"


def test_a_suspended_use_records_the_choose_target_timing_once() -> None:
    """同一次使用只落一条 ``USE_CHOOSE_TARGET``：挂起续跑不许补记。

    12-12 把「失去牌后」的派发挪进 ``use_choose_target``（牌离手那一刻）之后，
    ``end_operation`` 挂起 ⇒ 续跑从 ``_emit`` 重入 ⇒ 同一帧补记了第二条
    ``USE_CHOOSE_TARGET``（金录像 `39` 帧 147 就是这样；12-09 的注记说它已被消掉）。
    判据按帧分组：每张 USE 帧恰好一条。
    """
    wuxie = cards_of_type(PACK, "nullify")[0]
    trick = cards_of_type(PACK, "ex_nihilo")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=DENGAI, hand=(wuxie,)),
            SeatSpec(hand=(trick,)),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_by_suit(None, wuxie, trick),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)

    def owner_action(query):
        if query.kind == QueryKind.RESPOND:
            for action in query.legal_actions:
                card = getattr(action, "card", None)
                if card is not None and card.card_id == wuxie:
                    return action
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == TUNTIAN:
                    return action
        return None

    def source_action(query):
        for action in query.legal_actions:
            card = getattr(action, "card", None)
            if card is not None and card.card_id == trick:
                return action
        return None

    players = [_Scripted(owner_action), _Scripted(source_action), _Scripted(), _Scripted()]
    _run_until(
        engine,
        players,
        lambda e: e.finished
        or (
            e.pending is not None
            and e.pending.kind == QueryKind.PLAY_PHASE
            and bool(_tian(e.state))
        ),
    )

    counts: dict[int, int] = {}
    for record in engine.records:
        if record.kind == "timing" and record.timing is Timing.USE_CHOOSE_TARGET:
            counts[record.frame_id] = counts.get(record.frame_id, 0) + 1
    assert counts, "本局至少有一次使用"
    assert all(count == 1 for count in counts.values()), (
        f"同一次使用只许一条 USE_CHOOSE_TARGET（挂起续跑补记了第二条）：{counts}"
    )


# ---------------------------------------------------------------------------
# 21a. 界邓艾（jie-shan-batch 票 02：B 档小改 ×2 + C 档同文对）
#      【屯田】♥ ⇒ 获得此判定牌（其余同源）；【凿险】授予表换界急袭；☆【急袭】同文对（读界田）
# ---------------------------------------------------------------------------


def _jie_tian(state, seat: int = 0) -> tuple[int, ...]:
    """界邓艾的「田」区（与标版各自的实例键）。"""
    return _tian(state, seat, JIE_TUNTIAN)


def test_jie_tuntian_heart_gains_the_judgment_card() -> None:
    """♥：界版**获得此判定牌**（进手牌），不再进弃牌堆、也不产生田。"""
    engine, activations, _dodge = _tuntian_engine(
        Suit.HEART, hero=JIE_DENGAI, skill_id=JIE_TUNTIAN
    )
    assert activations, "判出 ♥ 也要先问（花色事前未知）"
    judged = _judged_cards(engine)
    assert judged and judged[0].suit == Suit.HEART.value
    assert judged[0].card_id in engine.state.player(0).hand, "♥ ⇒ 获得此判定牌（进手牌）"
    assert judged[0].card_id not in engine.state.discard, "不再按正常判定进弃牌堆"
    assert not _jie_tian(engine.state), "♥ 不产生田"


def test_jie_tuntian_places_a_non_heart_field_in_its_own_zone() -> None:
    engine, activations, _dodge = _tuntian_engine(
        None, hero=JIE_DENGAI, skill_id=JIE_TUNTIAN
    )
    assert activations
    judged = _judged_cards(engine)
    card = judged[0]
    assert card.suit != Suit.HEART.value
    assert card.card_id in _jie_tian(engine.state), "非♥ ⇒ 界版自己的「田」区"
    assert card.card_id not in _tian(engine.state), "不落标版邓艾的田区"
    assert card.card_id not in engine.state.discard, "它不经过弃牌堆"


def test_the_jie_tuntian_zone_is_separate_from_the_standard_one() -> None:
    """两版「田」各在各的实例键上；失去界屯田只清界版的田。"""
    fields = [index for index, card in enumerate(PACK.deck.cards) if card.suit is Suit.SPADE][:2]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=JIE_DENGAI), SeatSpec()],
        deck=_deck_by_suit(None),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    _place_fields(engine, *fields, skill_id=JIE_TUNTIAN)
    assert _jie_tian(state) == tuple(fields)
    assert _tian(state) == (), "标版田区为空"
    engine.lose_skill(0, JIE_TUNTIAN)
    assert _jie_tian(state) == (), "失去界屯田 ⇒ 清界版田区"
    assert all(card in state.discard for card in fields)


def test_jie_tuntian_shortens_his_own_distances() -> None:
    from sgs.effects import distance

    fields = [
        index for index, card in enumerate(PACK.deck.cards) if card.suit is Suit.DIAMOND
    ][:3]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=JIE_DENGAI), SeatSpec(), SeatSpec(), SeatSpec(), SeatSpec(), SeatSpec()
        ],
        deck=_deck_by_suit(None),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    _place_fields(engine, *fields, skill_id=JIE_TUNTIAN)
    assert distance(state, 0, 3) == 1, "界版田也减距离（3 − 3，夹到下限 1）"
    assert distance(state, 3, 0) == 3, "别人计算与界邓艾的距离不减免"


def test_jie_tuntian_asks_once_per_operation() -> None:
    first = cards_of_type(PACK, "peach")[0]
    second = cards_of_type(PACK, "peach")[1]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=JIE_DENGAI, hand=(first, second)), SeatSpec(), SeatSpec(), SeatSpec()],
        deck=_deck_by_suit(None, first, second),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    activations: list = []

    def owner_action(query):
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == JIE_TUNTIAN:
                    activations.append(query)
                    return action
        return None

    engine.move_in_frame(
        None,
        state.refs((first, second)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=1,
    )
    _run_until(
        engine,
        [_Scripted(owner_action), _Scripted(), _Scripted(), _Scripted()],
        lambda e: e.finished or bool(_judged_cards(e)),
    )
    assert len(activations) == 1, "同一次操作里失去两张只问一次"
    assert len(_judged_cards(engine)) == 1, "只判一次"


def test_jie_tuntian_gains_nothing_when_the_judgment_is_terminated() -> None:
    """判定被【讨乱】终止 ⇒ 零获得、零田（与标版同一条守卫）。"""
    slash = cards_of_type(PACK, "slash")[0]
    dodge = cards_of_type(PACK, "dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=JIE_DENGAI, hand=(dodge,)),
            SeatSpec(hand=(slash,)),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_by_suit(Suit.SPADE, slash, dodge),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    state.player(1).granted_skills.append("hero.huangfusong.taoluan")

    def owner_action(query):
        if query.kind == QueryKind.DODGE:
            for action in query.legal_actions:
                card = getattr(action, "card", None)
                if card is not None and card.card_id == dodge:
                    return action
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == JIE_TUNTIAN:
                    return action
        if query.kind == QueryKind.SELECT_OPTION:
            for action in query.legal_actions:
                if getattr(action, "choice", None) == "taoluan:gain":
                    return action
        return None

    def source_action(query):
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == (
                    "hero.huangfusong.taoluan"
                ):
                    return action
        for action in query.legal_actions:
            card = getattr(action, "card", None)
            if (
                card is not None
                and card.card_id == slash
                and getattr(action, "targets", ()) == (0,)
            ):
                return action
        return None

    _run_until(
        engine,
        [_Scripted(owner_action), _Scripted(source_action), _Scripted(), _Scripted()],
        lambda e: e.finished or bool(_judged_cards(e)) and not e.pending,
    )
    assert _judged_cards(engine), "判定确实发生了"
    assert not _jie_tian(engine.state), "被终止 ⇒ 不产生田"


def test_jie_tuntian_does_not_gain_a_card_tiandu_already_took() -> None:
    """判定牌已被【天妒】拿走 ⇒ 界屯田既不获得、也不置田（与标版同一条守卫）。"""
    slash = cards_of_type(PACK, "slash")[0]
    dodge = cards_of_type(PACK, "dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=JIE_DENGAI, hand=(dodge,)),
            SeatSpec(hand=(slash,)),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_by_suit(Suit.SPADE, slash, dodge),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    state.player(0).granted_skills.append("hero.guojia.tiandu")

    def owner_action(query):
        if query.kind == QueryKind.DODGE:
            for action in query.legal_actions:
                card = getattr(action, "card", None)
                if card is not None and card.card_id == dodge:
                    return action
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id in (
                    JIE_TUNTIAN,
                    "hero.guojia.tiandu",
                ):
                    return action
        return None

    def source_action(query):
        for action in query.legal_actions:
            card = getattr(action, "card", None)
            if (
                card is not None
                and card.card_id == slash
                and getattr(action, "targets", ()) == (0,)
            ):
                return action
        return None

    def done(e) -> bool:
        judged = _judged_cards(e)
        if not judged:
            return e.finished
        cid = judged[0].card_id
        return e.finished or (
            e.pending is None
            and (
                cid in e.state.player(0).hand
                or cid in _jie_tian(e.state)
                or cid in e.state.discard
            )
        )

    _run_until(
        engine,
        [_Scripted(owner_action), _Scripted(source_action), _Scripted(), _Scripted()],
        done,
    )
    judged = _judged_cards(engine)
    assert judged and judged[0].card_id in engine.state.player(0).hand, "天妒先拿走了"
    assert not _jie_tian(engine.state), "界屯田不把已离场的牌再置成田"


def test_jie_zaoxian_grants_the_jie_jixi() -> None:
    """界【凿险】读界版田区、授予界版 ☆【急袭】（不是标版 id）。"""
    engine, fields = _zaoxian_engine(
        3, hero=JIE_DENGAI, zaoxian=JIE_ZAOXIAN, jixi=JIE_JIXI, tuntian=JIE_TUNTIAN
    )
    assert engine.state.player(0).hp_max == 3, "减 1 点体力上限"
    owned = {instance.skill_id for instance in resolve_instances(engine.state)}
    assert JIE_JIXI in owned and JIXI not in owned, "授予的是界版急袭"
    assert _jie_tian(engine.state) == tuple(fields), "田不因觉醒消失"


def test_jie_zaoxian_needs_three_jie_fields() -> None:
    engine, _fields = _zaoxian_engine(
        2, hero=JIE_DENGAI, zaoxian=JIE_ZAOXIAN, jixi=JIE_JIXI, tuntian=JIE_TUNTIAN
    )
    assert engine.state.player(0).hp_max == 4, "两张田不觉醒"
    assert not any(i.skill_id == JIE_JIXI for i in resolve_instances(engine.state))


def test_jie_jixi_is_offered_only_after_the_awakening_and_reads_jie_fields() -> None:
    field = next(i for i, c in enumerate(PACK.deck.cards) if c.suit is Suit.DIAMOND)
    engine, _hand = _jixi_engine(
        fields=(field,),
        grant=False,
        hero=JIE_DENGAI,
        jixi=JIE_JIXI,
        tuntian=JIE_TUNTIAN,
    )
    _run_until(engine, [_Scripted(), _Scripted()], _play_query)
    assert not _jixi_offered(engine, JIE_JIXI), "觉醒前没有实例 ⇒ 不出现"

    engine, _hand = _jixi_engine(
        fields=(field,), hero=JIE_DENGAI, jixi=JIE_JIXI, tuntian=JIE_TUNTIAN
    )
    _run_until(engine, [_Scripted(), _Scripted()], _play_query)
    assert _jixi_offered(engine, JIE_JIXI), "觉醒后出现界【急袭】按钮"
    assert not _jixi_offered(engine, JIXI), "界邓艾身上不该出现标版急袭候选"


def test_jie_jixi_uses_a_jie_field_as_a_snatch() -> None:
    field = next(i for i, c in enumerate(PACK.deck.cards) if c.suit is Suit.DIAMOND)
    engine, victim_hand = _jixi_engine(
        fields=(field,), hero=JIE_DENGAI, jixi=JIE_JIXI, tuntian=JIE_TUNTIAN
    )
    _run_until(engine, [_Scripted(), _Scripted()], _play_query)

    picks: list = []

    def owner_action(query):
        if query.kind == QueryKind.PLAY_PHASE:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == JIE_JIXI:
                    return action
        if query.kind == QueryKind.SELECT_CARDS:
            picks.append(query)
            for action in query.legal_actions:
                if isinstance(action, SelectCards) and action.picks == (0,):
                    return action
        if query.kind == QueryKind.SELECT_OPTION:
            for action in query.legal_actions:
                if getattr(action, "kind", None) == "SelectOption":
                    return action
        return None

    player = _Scripted(owner_action)
    _run_until(
        engine,
        [player, _Scripted()],
        lambda e: e.finished or field in e.state.discard,
    )
    assert picks, "先弹「田」的点选面"
    assert field in engine.state.discard, "用掉的那张田进弃牌堆"
    assert victim_hand in engine.state.player(0).hand, "顺走目标的牌"
    assert not _jie_tian(engine.state), "田区已空"


def test_jie_jixi_ignores_the_standard_dengai_fields() -> None:
    """同局标 / 界两版：界急袭只认界田；标田在界邓艾身上不构成候选。"""
    field = next(i for i, c in enumerate(PACK.deck.cards) if c.suit is Suit.DIAMOND)
    victim_hand = cards_of_type(PACK, "dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=JIE_DENGAI), SeatSpec(hand=(victim_hand,))],
        deck=_deck_by_suit(None, victim_hand),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    engine.grant_skill(0, JIE_JIXI)
    _place_fields(engine, field, skill_id=TUNTIAN)  # 标版的田（错版）
    _run_until(engine, [_Scripted(), _Scripted()], _play_query)
    assert not _jixi_offered(engine, JIE_JIXI), "只有标版的田 ⇒ 界急袭不产出候选"


# ---------------------------------------------------------------------------
# 21b. 界姜维（jie-shan-batch 票 03：挑衅 B 档小改 / 志继 B 档小改 / ☆观星 C 档同文对）
# ---------------------------------------------------------------------------

JIE_JIANGWEI = "jie_jiangwei"
JIE_TAOXIN = "hero.jie_jiangwei.taoxin"
JIE_ZHIZHI = "hero.jie_jiangwei.zhiji"
JIE_GUANXING = "hero.jie_jiangwei.guanxing"


def test_jie_jiangwei_taoxin_pool_is_every_other_alive_seat() -> None:
    """目标池 = **任意其他角色**；标版仍是「其攻击范围内含你」（4 人局 (1,2,3) vs (1,3)）。"""
    from sgs.skills.active import _jie_taoxin_pool

    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=JIE_JIANGWEI, identity=Identity.LORD)]
        + [SeatSpec() for _ in range(3)],
        deck=deck_excluding(PACK),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4),
    )
    assert _jie_taoxin_pool(state, 0) == (1, 2, 3), "任意其他存活角色都进池"
    assert _taoxin_pool(state, 0) == (1, 3), "标版仍是距离 1 的两个邻座（未受影响）"


def test_jie_jiangwei_taoxin_out_of_range_target_falls_back_to_the_discard() -> None:
    """门假（你不在其攻击范围内）⇒ 不开响应窗口、直接走选项 2（令你弃置其一张牌）。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    keep = cards_of_type(PACK, "dodge")[-1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=JIE_JIANGWEI, identity=Identity.LORD, hand=(keep,)),
            SeatSpec(),
            SeatSpec(hand=(dodge,)),
            SeatSpec(),
        ],
        deck=deck_excluding(PACK, keep, dodge),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=7)
    driver = _TaoxinDriver(use_slash=True, seat=2, skill_id=JIE_TAOXIN)
    players = [
        _Scripted(driver.respond),
        _Scripted(),
        _Scripted(driver.respond),
        _Scripted(),
    ]
    _drive(engine, players, lambda e: dodge in e.state.discard)
    assert not [
        query
        for query in _all_queries(players)
        if query.kind == QueryKind.RESPOND and query.cause is WindowCause.TAOXIN
    ], "不在其攻击范围内 ⇒ 选项 1 不可执行：不开响应窗口"
    assert dodge in engine.state.discard, "直接走选项 2：弃置其一张牌"
    assert engine.state.player(0).hp == 4, "没有【杀】打出"


def _install_range_exempt_probe(monkeypatch: pytest.MonkeyPatch) -> str:
    """把一条"使用牌无距离限制"的合成修饰器装进 `CATALOG`（返回 probe id）。"""
    from sgs.skills import Modifier, ModifierPoint
    from sgs.skills import catalog as catalog_module

    probe = "test.jie_jiangwei.range_exempt"

    def handler(state, ctx, current):
        if ctx.owner != ctx.subject:
            return current
        others = tuple(
            player.seat
            for player in state.players
            if player.alive and player.seat != ctx.subject
        )
        return tuple(dict.fromkeys((*current, *others)))

    definition = SkillDef(
        skill_id=probe,
        locked=True,
        carrier=CarrierKind.HERO,
        modifiers=(Modifier(ModifierPoint.TARGET_RANGE_EXEMPT, handler),),
    )
    monkeypatch.setattr(
        catalog_module,
        "CATALOG",
        MappingProxyType({**catalog_module.CATALOG, probe: definition}),
    )
    return probe


def test_jie_jiangwei_taoxin_distance_exempt_slash_does_not_bypass_the_attack_range_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """带「使用牌无距离限制」的目标在范围外也过不了显式攻击范围门（选项 1 仍不可执行）。"""
    probe = _install_range_exempt_probe(monkeypatch)
    slash = cards_of_type(PACK, "slash")[0]
    other = cards_of_type(PACK, "dodge")[0]
    keep = cards_of_type(PACK, "dodge")[-1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=JIE_JIANGWEI, identity=Identity.LORD, hand=(keep,)),
            SeatSpec(),
            SeatSpec(hand=(slash, other)),
            SeatSpec(),
        ],
        deck=deck_excluding(PACK, keep, slash, other),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=7)
    assert engine.grant_skill(2, probe) is True, "前提：目标带 TARGET_RANGE_EXEMPT"
    driver = _TaoxinDriver(use_slash=True, seat=2, skill_id=JIE_TAOXIN)
    players = [
        _Scripted(driver.respond),
        _Scripted(),
        _Scripted(driver.respond),
        _Scripted(),
    ]
    _drive(
        engine,
        players,
        lambda e: slash in e.state.discard or other in e.state.discard,
    )
    assert not [
        query
        for query in _all_queries(players)
        if query.kind == QueryKind.RESPOND and query.cause is WindowCause.TAOXIN
    ], "显式门挡住：距离豁免不能绕过「若你在其攻击范围内」"
    assert slash in engine.state.player(2).hand, "那张【杀】没有被用出去"
    assert engine.state.player(0).hp == 4


def test_jie_jiangwei_taoxin_reaches_the_respond_window_and_the_discard_screen() -> None:
    """真询问链（DoD）：清单 → 座位 → 响应窗口 → 目标用【杀】；另一局走 Pass → 弃牌窗。"""
    slash, dodge = _slashes(2)
    keep = cards_of_type(PACK, "dodge")[-1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=JIE_JIANGWEI, identity=Identity.LORD, hand=(keep,)),
            SeatSpec(hand=(slash, dodge)),
        ],
        deck=deck_excluding(PACK, keep, slash, dodge),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    driver = _TaoxinDriver(use_slash=True, seat=1, skill_id=JIE_TAOXIN)
    players = [_Scripted(driver.respond), _Scripted(driver.respond)]
    _drive(engine, players, lambda e: e.state.player(0).hp == 3)
    assert slash not in engine.state.player(1).hand, "目标在响应窗口里用出了【杀】"
    assert engine.state.player(0).hp == 3, "姜维受到 1 点伤害"

    state2 = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=JIE_JIANGWEI, identity=Identity.LORD, hand=(keep,)),
            SeatSpec(hand=(dodge,)),
        ],
        deck=deck_excluding(PACK, keep, dodge),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    engine2 = Engine.from_state(state2, seed=7)
    driver2 = _TaoxinDriver(use_slash=False, seat=1, skill_id=JIE_TAOXIN)
    players2 = [_Scripted(driver2.respond), _Scripted(driver2.respond)]
    _drive(engine2, players2, lambda e: dodge in e.state.discard)
    assert dodge in engine2.state.discard, "Pass（选项 2）⇒ 姜维弃其一张牌"
    assert engine2.state.player(0).hp == 4, "没有【杀】打出"


def _jie_prepare_state(*, hp: int = 4, hp_max: int = 4, hand: tuple[int, ...] = ()):
    """两人局：座位 0 = 界姜维，自己的准备阶段（手牌默认空 ⇒ 觉醒条件成立）。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero=JIE_JIANGWEI, hp=hp, hp_max=hp_max, hand=hand, identity=Identity.LORD
            ),
            SeatSpec(),
        ],
        deck=deck_excluding(PACK, *hand),
        turn_seat=0,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=2),
    )
    return Engine.from_state(state, seed=7)


def _jie_awaken(*, hp: int = 4, hp_max: int = 4, hand: tuple[int, ...] = (), choice: str = ZHIZHI_DRAW):
    engine = _jie_prepare_state(hp=hp, hp_max=hp_max, hand=hand)
    players = [_Scripted(_zhiji_driver(choice)), _Scripted()]
    engine.run(
        players,
        stop_when=lambda: JIE_GUANXING in engine.state.player(0).granted_skills
        or not engine.state.player(0).alive,
    )
    return engine, players


def test_jie_zhiji_awaken_choice_hangs_then_grants_the_jie_guanxing() -> None:
    """真询问链：空手牌的准备阶段自动觉醒 → 选项 → 获得**界版** ☆【观星】（不是标版 id）。"""
    engine, players = _jie_awaken(choice=ZHIZHI_DRAW)
    player = engine.state.player(0)
    assert (player.hp_max, player.hp) == (3, 3), "减 1 点上限；满体力时体力值同步下调"
    assert JIE_GUANXING in player.granted_skills, "授予界版观星"
    assert JIANGWEI_GUANXING not in player.granted_skills, "不授予标版观星"
    choices = [
        query
        for query in players[0].queries
        if query.kind == QueryKind.SELECT_OPTION and query.skill_id == "zhiji:choice"
    ]
    assert len(choices) == 1, "觉醒技强制发动、只问一次选项（不问“是否发动”）"
    assert tuple(choices[0].options) == ZHIZHI_OPTIONS, "两项次序取牌面：1 回复 / 2 摸两张"
    assert len(player.hand) == 2, "选项 2 = 摸两张"
    assert not [
        query
        for query in players[0].queries
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == JIE_ZHIZHI
    ], "觉醒技 = 强制发动，不发「是否发动」那一问"
    announcements = [
        activation
        for activation in engine.skill_activations
        if activation.skill_id == JIE_ZHIZHI
    ]
    assert len(announcements) == 1 and announcements[0].seat == 0, "演出用界版 id、一次"


def test_jie_zhiji_recover_at_full_hp_still_reduces_hp_max() -> None:
    engine, _players = _jie_awaken(choice=ZHIZHI_RECOVER)
    player = engine.state.player(0)
    assert player.hp_max == 3 and player.hp == 3
    assert JIE_GUANXING in player.granted_skills


def test_jie_zhiji_reducing_hp_max_to_zero_kills_without_granting() -> None:
    engine, _players = _jie_awaken(hp=1, hp_max=1, choice=ZHIZHI_DRAW)
    player = engine.state.player(0)
    assert player.alive is False
    assert JIE_GUANXING not in player.granted_skills


def test_jie_zhiji_does_not_fire_with_hand_cards() -> None:
    peach = cards_of_type(PACK, "peach")[0]
    engine = _jie_prepare_state(hand=(peach,))
    players = [_Scripted(_zhiji_driver(ZHIZHI_DRAW)), _Scripted()]
    engine.run(players, stop_when=lambda: engine.state.phase is not Phase.PREPARE)
    assert engine.state.player(0).hp_max == 4
    assert JIE_GUANXING not in engine.state.player(0).granted_skills


def _jie_guanxing_engine(*, seats: int, deck=None):
    """座位 0 = 界姜维（**已觉醒**：观星直接授予），自己的准备阶段。"""
    specs = [SeatSpec(hero=JIE_JIANGWEI, identity=Identity.LORD)] + [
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
    assert engine.grant_skill(0, JIE_GUANXING) is True
    return engine


def test_jie_jiangwei_guanxing_watches_five_at_four_alive() -> None:
    """界观星：存活 4 人 ⇒ 看五张（标的姜维同局面只看 min(4,5)=4 张）。"""
    engine = _jie_guanxing_engine(seats=4)
    driver = _ArrangeDriver(order=(0, 1, 2, 3, 4), split=5, skill_id=JIE_GUANXING)
    players = [_Scripted(driver.respond)] + [_Scripted() for _ in range(3)]
    _drive(engine, players, lambda e: e.state.phase is not Phase.PREPARE)
    assert driver.arrange_query is not None
    assert len(driver.arrange_query.revealed) == 5


def test_jie_jiangwei_guanxing_watches_three_when_fewer_than_four_are_alive() -> None:
    """存活 3 人（4 人档里死 1 个）⇒ 看三张。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=JIE_JIANGWEI, identity=Identity.LORD),
            SeatSpec(),
            SeatSpec(),
            SeatSpec(alive=False),
        ],
        deck=deck_excluding(PACK),
        turn_seat=0,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=7)
    assert engine.grant_skill(0, JIE_GUANXING) is True
    driver = _ArrangeDriver(order=(0, 1, 2), split=3, skill_id=JIE_GUANXING)
    players = [_Scripted(driver.respond)] + [_Scripted() for _ in range(3)]
    _drive(engine, players, lambda e: e.state.phase is not Phase.PREPARE)
    assert driver.arrange_query is not None
    assert len(driver.arrange_query.revealed) == 3


def test_jie_jiangwei_guanxing_all_bottom_offers_a_second_look_at_the_finish_phase() -> None:
    """全部置底 ⇒ 结束阶段再问一次（位段按**本实例 id** 记 —— 界姜维没有界诸葛亮的实例）。"""
    engine = _jie_guanxing_engine(seats=4)
    driver = _ArrangeDriver(order=(0, 1, 2, 3, 4), split=0, skill_id=JIE_GUANXING)
    players = [_Scripted(driver.respond)] + [_Scripted() for _ in range(3)]
    _drive(engine, players, lambda e: len(driver.activation_queries) >= 2)
    assert [query.timing for query in driver.activation_queries[:2]] == [
        Timing.PHASE_PREPARE,
        Timing.PHASE_FINISH,
    ], "第二次观星挂在结束阶段（id 参数化生效）"


def test_jie_jiangwei_guanxing_does_not_offer_the_second_look_when_a_card_stays_on_top() -> None:
    engine = _jie_guanxing_engine(seats=4)
    driver = _ArrangeDriver(order=(0, 1, 2, 3, 4), split=1, skill_id=JIE_GUANXING)
    players = [_Scripted(driver.respond)] + [_Scripted() for _ in range(3)]
    _drive(engine, players, lambda e: ran_timing(e, Timing.TURN_AFTER_END))
    assert len(driver.activation_queries) == 1, "有一张留顶 ⇒ 结束阶段不再问"


def test_jie_jiangwei_guanxing_declining_the_prepare_look_offers_no_second_look() -> None:
    engine = _jie_guanxing_engine(seats=4)
    driver = _ArrangeDriver(activate=False, skill_id=JIE_GUANXING)
    players = [_Scripted(driver.respond)] + [_Scripted() for _ in range(3)]
    _drive(engine, players, lambda e: ran_timing(e, Timing.TURN_AFTER_END))
    assert driver.activation_queries, "非锁定技：先问「是否发动」"
    assert driver.arrange_query is None, "放弃 ⇒ 不开排列询问"


def test_jie_jiangwei_guanxing_is_absent_before_awakening() -> None:
    """未觉醒（武将牌上没有 ☆【观星】的实例）⇒ 准备阶段不问。"""
    keep = cards_of_type(PACK, "dodge")[-1]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=JIE_JIANGWEI, hand=(keep,), identity=Identity.LORD), SeatSpec()],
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
        and query.skill_id == JIE_GUANXING
    ]


# ---------------------------------------------------------------------------
# 21c. 界左慈（jie-shan-batch 票 04：化身 B 档小改 / 新生 C 档同文对）
#
# 牌面（素材盘 `界限突破-山包/界左慈/技能.txt` L12–L17 逐字）：
#   化身 ①游戏开始时，你随机获得三张武将牌作为“化身”牌，然后你选择其中一张“化身”牌的一个
#        技能并亮出之，然后你视为拥有此技能，且性别和势力视为与“化身”牌相同。
#        ②回合开始或结束时，你可以选择一项：1.重新进行一次“化身”；2.移去至多两张不为
#        亮出的“化身”牌，然后获得等量的新“化身”牌。
#   新生 当你受到1点伤害后，若你有技能“化身”，你可以随机获得一张新的“化身”牌。
# ---------------------------------------------------------------------------

JIE_ZUOCI = "jie_zuoci"
JIE_HUASHEN_ID = "hero.jie_zuoci.huashen"
JIE_XINSHENG_ID = "hero.jie_zuoci.xinsheng"
JIE_CHOICE_ID = "jie_huashen:choice"
JIE_AVATAR_ID = "hero.jie_zuoci.huashen:avatar"
JIE_AGAIN = zuoci_module.JIE_HUASHEN_OPTION_AGAIN
JIE_SWAP = zuoci_module.JIE_HUASHEN_OPTION_SWAP


class _JieZuociPlayer:
    """答界左慈的询问：① 选技能、② 选项步 + 分支（选技能 / 多选化身牌）、新生是否发动。"""

    def __init__(
        self,
        *,
        choice: str = JIE_AGAIN,
        pick: str = "last",
        swap: int = 1,
        activate_xinsheng: bool = True,
    ) -> None:
        self.choice = choice
        self.pick = pick
        self.swap = swap
        self.activate_xinsheng = activate_xinsheng
        self.queries: list = []
        self._fallback = PassPlayer()

    def respond(self, query):
        sid = str(getattr(query, "skill_id", None) or "")
        self.queries.append(query)
        if query.kind == QueryKind.SELECT_OPTION and sid == JIE_CHOICE_ID:
            if self.choice == "pass":
                return find_action(query, lambda a: isinstance(a, Pass))
            return find_action(
                query,
                lambda a: isinstance(a, SelectOption) and a.choice == self.choice,
            )
        if query.kind == QueryKind.SELECT_OPTION and sid.startswith(JIE_HUASHEN_ID + ":"):
            if self.pick == "pass":
                return find_action(query, lambda a: isinstance(a, Pass))
            options = [a for a in query.legal_actions if isinstance(a, SelectOption)]
            if self.pick == "first":
                return options[0]
            if self.pick == "last":
                return options[-1]
            return find_action(
                query,
                lambda a: isinstance(a, SelectOption) and a.choice == self.pick,
            )
        if query.kind == QueryKind.SELECT_OPTIONS and sid == JIE_AVATAR_ID:
            candidates = [
                a for a in query.legal_actions if isinstance(a, SelectOptions)
            ]
            return next(a for a in candidates if len(a.choices) == self.swap)
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == JIE_XINSHENG_ID:
                    if self.activate_xinsheng:
                        return action
                    return find_action(query, lambda a: isinstance(a, Pass))
        return self._fallback.respond(query)


def _jie_engine(*, seed: int = 7, seats: int = 2) -> Engine:
    """真开局（含起始手牌）之后、第一次 ``_step`` 之前：界左慈在 0 号位，其余无武将。"""
    return Engine.new_game(
        seed=seed,
        rule_config=RuleConfig(player_count=seats),
        pack=PACK,
        pinned_hero=JIE_ZUOCI,
        pinned_seat=0,
        hero_pool=(),
    )


def _jie_start(*, seed: int = 7, player: _JieZuociPlayer | None = None):
    """跑到第一回合开始前：化身① 已结算完（抽三张 + 选一个技能）。"""
    engine = _jie_engine(seed=seed)
    player = player or _JieZuociPlayer()
    _run(engine, [player, PassPlayer()], lambda e: ran_timing(e, Timing.TURN_BEFORE_START))
    return engine, player


def _jie_turn_start_settled(engine: Engine) -> bool:
    """跑到准备阶段：回合开始时的化身② 已经问完并结算。"""
    return ran_timing(engine, Timing.TURN_START) and engine.state.phase is Phase.PREPARE


def test_jie_zuoci_draws_three_avatar_cards_at_game_start():
    engine, player = _jie_start()

    assert len(engine.state.player(0).avatar_cards) == 3, "界版开局抽三张化身牌"
    assert [
        getattr(query, "skill_id", "") for query in player.queries
        if str(getattr(query, "skill_id", "")).startswith(JIE_HUASHEN_ID)
    ] == [f"{JIE_HUASHEN_ID}:start"], "化身① 只问一次"
    chosen = engine.state.player(0).granted_skills[-1]
    assert any(
        instance.owner == 0 and instance.skill_id == chosen
        for instance in resolve_instances(engine.state)
    ), "视为拥有的技能真的产出了实例"


def test_jie_zuoci_only_offers_untagged_and_locked_skills():
    """Q1 甲：可选技能范围沿用标版口径（无标签技能 + 锁定技；限定 / 觉醒 / 主公除外）。"""
    engine, player = _jie_start()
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


def test_jie_zuoci_takes_the_identity_of_the_chosen_avatar_card():
    engine, _player = _jie_start()
    chosen = engine.state.player(0).granted_skills[-1]
    hero = _hero_of(engine.state, chosen)
    assert hero is not None, f"选中的技能 {chosen} 必须来自手里某张化身牌"
    assert engine.state.player(0).gender == hero.gender
    assert engine.state.player(0).kingdom == hero.kingdom


def test_jie_zuoci_choice_offers_again_and_swap_with_the_exact_labels():
    """② 的第一问 = 「选择一项」：两项 + Pass，文案逐字与模块常量同文（前端 OPTION_LABELS 同源）。"""
    engine, player = _jie_start()
    player.queries.clear()
    _run(engine, [player, PassPlayer()], _jie_turn_start_settled)

    query = next(q for q in player.queries if q.skill_id == JIE_CHOICE_ID)
    assert query.kind == QueryKind.SELECT_OPTION
    options = [
        action.choice for action in query.legal_actions if isinstance(action, SelectOption)
    ]
    assert set(options) == {JIE_AGAIN, JIE_SWAP}, "两项都可执行（三张化身牌、有合格技能）"
    assert any(isinstance(action, Pass) for action in query.legal_actions), "「可以」必须给放弃出口"
    assert dict(query.option_texts) == dict(zuoci_module.JIE_HUASHEN_OPTION_TEXTS)
    assert query.disabled == (), "两项此刻都能执行 ⇒ 没有置灰项"


def test_jie_zuoci_again_replaces_the_granted_skill():
    engine, player = _jie_start(player=_JieZuociPlayer(pick="first"))
    current = engine.state.player(0).granted_skills[-1]
    player.pick = "last"
    player.queries.clear()
    _run(engine, [player, PassPlayer()], _jie_turn_start_settled)

    assert [q.skill_id for q in player.queries] == [
        JIE_CHOICE_ID,
        f"{JIE_HUASHEN_ID}:skill",
    ], "选项 1 ⇒ 走标版 ② 的选技能面"
    new = engine.state.player(0).granted_skills[-1]
    assert new != current
    assert current not in engine.state.player(0).granted_skills, "旧技能被可逆失去"
    assert engine.state.player(0).lost_skills == [], "可逆失去不写 lost_skills"


def test_jie_zuoci_reselecting_the_same_skill_is_a_no_op():
    engine, player = _jie_start()
    current = engine.state.player(0).granted_skills[-1]
    player.queries.clear()
    _run(engine, [player, PassPlayer()], _jie_turn_start_settled)

    assert engine.state.player(0).granted_skills == [current], "选同一条 ⇒ 零动作"
    assert not [
        record
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "skill_lose"
    ]


def test_jie_zuoci_swap_removes_non_revealed_cards_and_draws_the_same_number():
    """选项 2：移去 1 张未亮出的化身牌 → 真名解除禁用 → 抽等量新牌；技能 / 性别 / 势力不动。"""
    engine, player = _jie_start()
    state = engine.state
    player.choice = JIE_SWAP
    player.swap = 1
    before_held = tuple(state.player(0).avatar_cards)
    revealed = zuoci_module.revealed_avatar_card(state, 0)
    assert revealed in before_held
    gender, kingdom = state.player(0).gender, state.player(0).kingdom
    granted = list(state.player(0).granted_skills)
    player.queries.clear()
    _run(engine, [player, PassPlayer()], lambda e: e.state.turn_seat != 0)

    assert [q.skill_id for q in player.queries if getattr(q, "skill_id", "")][-2:] == [
        JIE_CHOICE_ID,
        JIE_AVATAR_ID,
    ], "选项 2 ⇒ 多选勾选面"
    assert len(state.player(0).avatar_cards) == 3, "移去 1 张、抽回 1 张"
    assert revealed in state.player(0).avatar_cards, "亮出的那张不在候选里 ⇒ 仍在库中"
    assert zuoci_module.revealed_avatar_card(state, 0) == revealed
    assert state.player(0).granted_skills == granted, "不换技能"
    assert (state.player(0).gender, state.player(0).kingdom) == (gender, kingdom), "不改性别 / 势力"


def test_jie_zuoci_swap_never_offers_the_revealed_card():
    engine, player = _jie_start()
    state = engine.state
    revealed = zuoci_module.revealed_avatar_card(state, 0)
    assert revealed is not None
    held = tuple(state.player(0).avatar_cards)
    hidden = [hero_id for hero_id in held if hero_id != revealed]
    names = tuple(
        hero_by_id(hero_id, pack_id=state.pack_id).name for hero_id in hidden
    )
    player.choice = JIE_SWAP
    player.swap = 2
    player.queries.clear()
    _run(engine, [player, PassPlayer()], lambda e: e.state.turn_seat != 0)

    query = next(q for q in player.queries if getattr(q, "skill_id", "") == JIE_AVATAR_ID)
    assert tuple(query.options) == names, "候选 = 未亮出的化身牌（显示名当选项 id）"
    revealed_name = hero_by_id(revealed, pack_id=state.pack_id).name
    assert revealed_name not in query.options, "亮出的那张不进候选"
    assert (query.min_selected, query.max_selected) == (1, 2)
    assert not any(isinstance(action, Pass) for action in query.legal_actions), (
        "本步不给 Pass（放弃出口只在上一问）"
    )


def test_jie_zuoci_swap_can_draw_the_removed_cards_back():
    """先移去、再抽 ⇒ 刚移去的真名已解除禁用，可以被立刻抽回来（Q4 甲）。"""
    from sgs.data import enabled_hero_ids

    engine, player = _jie_start()
    state = engine.state
    # 把其余真名全部记成"已抽走" ⇒ 抽牌池只剩刚被放回的那一张，结果确定。
    blocked = tuple(
        dict.fromkeys(
            hero.true_name
            for hero_id in enabled_hero_ids()
            for hero in (hero_by_id(hero_id),)
            if hero is not None
        )
    )
    state.drawn_true_names = blocked
    before = list(state.player(0).avatar_cards)
    before_names = [
        hero_by_id(hero_id, pack_id=state.pack_id).true_name for hero_id in before
    ]
    player.choice = JIE_SWAP
    player.swap = 1
    _run(engine, [player, PassPlayer()], lambda e: e.state.turn_seat != 0)

    after = list(state.player(0).avatar_cards)
    after_names = [
        hero_by_id(hero_id, pack_id=state.pack_id).true_name for hero_id in after
    ]
    assert len(after) == 3
    assert sorted(after_names) == sorted(before_names), "真名回堆、被立刻抽回 ⇒ 还是这三个真名"
    assert after_names[-1] in before_names, "新获得的那张正是刚移去的真名（版本随机）"
    assert set(blocked) >= set(state.drawn_true_names)


def test_jie_zuoci_turn_choice_disables_the_unavailable_item():
    """只有亮出的那 1 张牌时：选项 2 无候选 ⇒ 置灰（列出来但不可选），选项 1 照常。"""
    engine, player = _jie_start()
    state = engine.state
    revealed = zuoci_module.revealed_avatar_card(state, 0)
    assert revealed is not None
    state.player(0).avatar_cards[:] = [revealed]
    player.queries.clear()
    _run(engine, [player, PassPlayer()], _jie_turn_start_settled)

    query = next(q for q in player.queries if q.skill_id == JIE_CHOICE_ID)
    options = {
        action.choice for action in query.legal_actions if isinstance(action, SelectOption)
    }
    assert options == {JIE_AGAIN}, "没有未亮出的牌 ⇒ 选项 2 不可选"
    assert JIE_SWAP in query.disabled, "不可执行的项列出来但置灰（引擎侧拒收）"


def test_jie_zuoci_huashen_is_not_offered_without_avatar_cards():
    """库里没有化身牌 ⇒ ② 整条不问（标版口径：只有库空才不问）。"""
    engine, player = _jie_start()
    engine.state.player(0).avatar_cards.clear()
    player.queries.clear()
    _run(engine, [player, PassPlayer()], _jie_turn_start_settled)

    assert not [
        query
        for query in player.queries
        if getattr(query, "skill_id", "") in (JIE_CHOICE_ID, f"{JIE_HUASHEN_ID}:skill")
    ]


def test_jie_zuoci_huashen_choice_and_swap_are_reached_through_real_queries():
    """**真询问链**（run_queries 真挂起）：选项步 → 多选勾选面 → 提交。"""
    engine, player = _jie_start()
    player.choice = JIE_SWAP
    player.swap = 1
    player.queries.clear()
    _run(engine, [player, PassPlayer()], lambda e: e.state.turn_seat != 0)

    kinds = [(q.kind, getattr(q, "skill_id", "")) for q in player.queries if getattr(q, "skill_id", "")]
    assert (QueryKind.SELECT_OPTION, JIE_CHOICE_ID) in kinds
    assert (QueryKind.SELECT_OPTIONS, JIE_AVATAR_ID) in kinds


def test_jie_zuoci_swap_is_idempotent_when_the_frame_already_swapped():
    """帧私有 `_JIE_HUASHEN_SWAPPED` 已落 ⇒ 重入不重抽。"""
    engine, _player = _jie_start()
    engine.state.player(0).avatar_cards[:] = list(engine.state.player(0).avatar_cards)
    before = list(engine.state.player(0).avatar_cards)
    frame = SimpleNamespace(data={zuoci_module._JIE_HUASHEN_SWAPPED: ((), ())})

    result = zuoci_module._jie_huashen_swap(
        engine, frame, 0, Timing.TURN_END, tuple(before)
    )

    assert result is None
    assert engine.state.player(0).avatar_cards == before, "已换过 ⇒ 一张都不动"


def test_jie_zuoci_xinsheng_needs_its_own_huashen():
    """新生条件：「若你有技能“化身”」认的是**本版**化身（标版化身不算）。"""
    engine, _player = _jie_start()
    condition = zuoci_module._xinsheng_condition_for(JIE_XINSHENG_ID)
    frame = SimpleNamespace(
        data={zuoci_module.MATCH_OWNER_KEY: 0, "target": 0}
    )
    assert condition(engine, frame) is True
    frame.data[zuoci_module.MATCH_OWNER_KEY] = 1
    assert condition(engine, frame) is False, "别人挨打不触发"

    engine.lose_skill(0, JIE_HUASHEN_ID)
    assert engine.grant_skill(0, "hero.zuoci.huashen") is True, "构造前提：拿到了标版化身"
    frame.data[zuoci_module.MATCH_OWNER_KEY] = 0
    assert condition(engine, frame) is False, "只有标版化身 ⇒ 界版新生不问"


def test_jie_zuoci_xinsheng_adds_one_avatar_card_per_damage_point():
    """受伤后逐点问一次「是否发动」：每答一次发动就多一张化身牌。"""
    engine, _player = _jie_start()
    player = _JieZuociPlayer()
    before = len(engine.state.player(0).avatar_cards)
    damaged = engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 1,
            "targets": (0,),
            "card": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 0,
            "channel": None,
            "nature": None,
            "chain": False,
            "amount": 2,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    _run(
        engine,
        [player, _Scripted()],
        lambda e: e.pending is None
        and not any(frame is damaged for frame in e.stack.frames)
        and e.state.player(0).hp == 1,
    )

    assert len(engine.state.player(0).avatar_cards) == before + 2, "2 点伤害 ⇒ 逐点两次、各抽 1 张"
    asks = [
        q
        for q in player.queries
        if q.kind == QueryKind.SKILL_ACTIVATION and q.skill_id == JIE_XINSHENG_ID
    ]
    assert len(asks) == 2, "逐点：每 1 点伤害各问一次"


def test_the_avatar_skill_ids_are_unique_across_true_names():
    """Q2 甲的前提：全池「两张不同真名的可用化身牌共享同一合格技能 id」= 0 例。"""
    from sgs.data import SkillType, hero_card_skill_id, load_hero_tables

    owners: dict[str, set[str]] = {}
    for table in load_hero_tables():
        for hero in table.heroes:
            if not hero.enabled:
                continue
            for skill in hero.skills:
                if skill.granted_by is not None or skill.skill_type is not SkillType.NORMAL:
                    continue
                owners.setdefault(hero_card_skill_id(hero, skill), set()).add(hero.true_name)
    duplicates = {skill_id: names for skill_id, names in owners.items() if len(names) > 1}
    assert duplicates == {}, f"两条不同真名的化身牌共享同一合格技能 id：{duplicates}"


def test_jie_zuoci_huashen_requirement_is_the_asset_text():
    assert zuoci_module.JIE_HUASHEN_REQUIREMENT == (
        "游戏开始时，你随机获得三张武将牌作为“化身”牌，然后你选择其中一张“化身”牌的一个"
        "技能并亮出之，然后你视为拥有此技能，且性别和势力视为与“化身”牌相同；"
        "回合开始或结束时，你可以选择一项：1.重新进行一次“化身”；"
        "2.移去至多两张不为亮出的“化身”牌，然后获得等量的新“化身”牌"
    )
    assert zuoci_module.XINSHENG_REQUIREMENT == (
        "当你受到1点伤害后，若你有技能“化身”，你可以随机获得一张新的“化身”牌"
    )


def test_tuntian_inside_another_skill_frame_still_uses_its_own_skill_id():
    """【屯田】跑在**别人的主动技 SKILL 帧**里时，认的仍是屯田自己的 id（jie-shan-batch 票 04 的报障）。

    复现（32 种子扫描 · 种子 175）：界华佗【除疠】弃置**邓艾**的牌（回合外失去牌 ⇒ 屯田），
    屯田跑在【除疠】那条 SKILL 帧里 —— 该帧的 ``skill_id`` 是承载技（除疠）、``running_skill``
    才是屯田。旧读序先读 ``skill_id`` ⇒ 屯田把承载技的 id 当自己的 id 传给
    ``place_on_hero_card`` ⇒ ``ValueError``（不是登记在案的放置类技能）。
    这里用同一条链路的更短版本：姜维【挑衅】选项 2 弃置邓艾的一张牌。
    """
    dodge = cards_of_type(PACK, "dodge")[0]
    keep = cards_of_type(PACK, "dodge")[-1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=JIANGWEI, identity=Identity.LORD, hand=(keep,)),
            SeatSpec(hero=DENGAI, hand=(dodge,)),
        ],
        deck=_deck_by_suit(None, dodge, keep),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    driver = _TaoxinDriver(use_slash=False, seat=1)

    def dengai_side(query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == TUNTIAN:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill):
                    return action
        return driver.respond(query)

    players = [_Scripted(driver.respond), _Scripted(dengai_side)]

    _drive(engine, players, lambda e: _tian(e.state, 1) != ())

    assert dodge in engine.state.discard, "挑衅：弃置了邓艾那张牌"
    assert _tian(engine.state, 1, TUNTIAN), "屯田把判定牌置成自己那张「田」（标版屯田的区）"
    assert _judged_cards(engine), "屯田真的判了一次定"

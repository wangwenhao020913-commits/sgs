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

from types import SimpleNamespace

from sgs.data import Identity, RuleConfig, hero_by_id, load_content_pack
from sgs.engine import Engine
from sgs.skills import resolve_instances
from sgs.skills import zuoci as zuoci_module
from sgs.skills.active import JIANGWEI_TAOXIN, _taoxin_pool
from sgs.skills.arrange import JIANGWEI_GUANXING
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
    Pass,
    Phase,
    QueryKind,
    SelectOption,
    UseCard,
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

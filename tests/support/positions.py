"""构造局面的入口：把「座位 / 体力 / 手牌 / 牌堆序 / 阶段」写成 ``GameState``。

纯函数、直接调用，不引 fixture 魔法（票 12 §6）。人为指定的局面**不要求** 53 张牌
全部就位：牌守恒是整局不变量（票 11 §4），由 fuzz 与基准断言，
构造局面单测只关心被测那条链。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sgs.data import (
    ContentPack,
    Gender,
    Identity,
    Kingdom,
    Mode,
    PveConfig,
    PveVictory,
    PveVictoryKind,
    RuleConfig,
    load_content_pack,
)
from sgs.effects import behavior_for, is_slash
from sgs.engine import Engine, instantiate_cards
from sgs.resolution import Frame
from sgs.state import (
    ActivateSkill,
    EndPhase,
    FrameKind,
    GameState,
    Pass,
    Phase,
    Player,
    Query,
    SelectCards,
    SelectOption,
    UseCard,
)
from sgs.timing import Timing

from .scripts import PassPlayer, find_action, run_queries

__all__ = [
    "M1_DECK_PROFILE",
    "PeachInPlayPhasePlayer",
    "RecordingPlayer",
    "SeatSpec",
    "SequenceHalt",
    "DAMAGE_WINDOW_SCENE_SKILL",
    "STATE_SCENE_SKILL",
    "build_state",
    "cards_of_type",
    "d4_actions",
    "d4_card",
    "d4_pack",
    "d4_query",
    "d4_session",
    "deck_excluding",
    "deck_with_inert_top",
    "damage_window_engine",
    "declare_death",
    "finish_phase_end_engine",
    "inert_draws",
    "lethal_play_query",
    "lethal_play_session",
    "move_after_engine",
    "pindian_engine",
    "judge_effective_engine",
    "JUDGE_EFFECTIVE_SCENE_SKILL",
    "maxlife_engine",
    "maxlife_decrease_engine",
    "round_start_engine",
    "round_end_engine",
    "ROUND_END_SCENE_SKILL",
    "play_phase_peach_engine",
    "play_standard",
    "run_turns",
    "run_until",
    "state_engine",
    "turn_loop_engine",
]

M1_DECK_PROFILE = "basic_53"
"""M1 单测**显式选中的档位**（票 16 §9）：产品默认档翻到 108 后，M1 回归网仍跑 53 张切片。"""


@dataclass(frozen=True)
class SeatSpec:
    """一个座位的构造参数；``hand`` / ``equip`` / ``judge`` 都是 ``card_id`` 元组。"""

    hp: int = 4
    hp_max: int = 4
    hand: tuple[int, ...] = ()
    equip: tuple[int, ...] = ()
    judge: tuple[int, ...] = ()
    alive: bool = True
    identity: Identity | None = None
    identity_visible: bool = False
    """身份是否已对全桌亮明；PvE 的公开身份局面把它置真（照真开局的 ``_initial_player``）。"""
    gender: Gender | None = None
    hero: str | None = None
    kingdom: Kingdom | None = None
    virtual_equipment: tuple[str, ...] = ()
    chained: bool = False
    """是否横置（M5-03 的连环状态；构造局面时直接给定，不必先打一张铁索）。"""


def cards_of_type(pack: ContentPack, type_id: str) -> list[int]:
    """按数据表顺序给出某牌名的全部 ``card_id``。"""
    return [index for index, card in enumerate(pack.deck.cards) if card.type == type_id]


def deck_excluding(pack: ContentPack, *used: int) -> tuple[int, ...]:
    """牌堆序去掉已经发到座位上的牌（``build_state(deck=...)`` 的常用写法）。

    界将各单测原先各带一份逐字节相同的实现（M6）；这里收成唯一实现，调用方传自己的
    ``PACK``——不给 ``pack`` 参数就分不清 108 / 160 档。
    """
    excluded = set(used)
    return tuple(
        card_id for card_id in range(len(pack.deck.cards)) if card_id not in excluded
    )


def build_state(
    *,
    pack: ContentPack,
    seats: list[SeatSpec],
    deck: tuple[int, ...] = (),
    discard: tuple[int, ...] = (),
    processing: tuple[int, ...] = (),
    turn_seat: int | None = None,
    phase=None,
    rule_config: RuleConfig | None = None,
) -> GameState:
    """把人为指定的局面写成 ``GameState``（``card_id`` 即数据表里的下标）。"""
    cards = instantiate_cards(pack)
    players = tuple(
        Player(
            seat=seat,
            hp=spec.hp,
            hp_max=spec.hp_max,
            alive=spec.alive,
            hand=list(spec.hand),
            equip=list(spec.equip),
            judge=list(spec.judge),
            identity=spec.identity,
            identity_visible=spec.identity_visible,
            gender=spec.gender,
            hero=spec.hero,
            kingdom=spec.kingdom,
            virtual_equipment=tuple(spec.virtual_equipment),
            chained=spec.chained,
        )
        for seat, spec in enumerate(seats)
    )
    return GameState(
        rule_config=rule_config if rule_config is not None else RuleConfig(),
        pack_id=pack.pack_id,
        deck_profile=pack.deck_profile,
        cards=cards,
        players=players,
        deck=list(deck),
        discard=list(discard),
        processing=list(processing),
        turn_seat=turn_seat,
        phase=phase,
    )


def _end_phase_or_first(query: Query):
    """能结束阶段就结束阶段，否则取候选里的第一个（候选已按稳定键排序）。"""
    for candidate in query.legal_actions:
        if candidate.kind == "EndPhase":
            return candidate
    return query.legal_actions[0]


@dataclass
class RecordingPlayer:
    """确定性脚本玩家：录下每一次询问，并总是给同一个规则化的应答。

    默认策略：能结束阶段就结束阶段，否则取候选里的第一个（候选已按稳定键排序）。
    """

    seen: list[Query] = field(default_factory=list)

    def respond(self, action_query: Query):
        self.seen.append(action_query)
        return _end_phase_or_first(action_query)


def play_standard(seed: int = 7, *, pack: ContentPack | None = None, ai: str = "random"):
    """用标准内容包跑完一整局（两个随机玩家），返回跑完的引擎（便于读记录流）。

    重洗落地后（票 23）牌堆会被弃牌堆无限补足，只有**进攻**才会收局；
    随机玩家会真的打死一方，故这一局仍必达 ``game_end``。
    需要"跑到第 N 个回合为止"的结构性单测请用 :func:`run_turns`。

    ``ai``（票 13）选参与者档位：``"random"``（缺省，M2 基准与确定性探针的口径）或
    ``"heuristic"``（规则启发式）；两档都按座位走 ``ai:<seat>`` 子流（票 12）。
    """
    import sgs.agents as agents
    from sgs.engine import ai_stream

    resolved_pack = pack if pack is not None else load_content_pack(deck_profile=M1_DECK_PROFILE)
    rule_config = RuleConfig()
    engine = Engine.new_game(seed=seed, rule_config=rule_config, pack=resolved_pack)
    player = agents.HeuristicPlayer if ai == "heuristic" else agents.RandomPlayer
    participants = [
        player(ai_stream(seed, seat)) for seat in range(rule_config.player_count)
    ]
    engine.run(participants)
    return engine


class SequenceHalt(Exception):
    """测试用的跳出信号：**重洗落地后，被动局面不再因牌堆耗尽自然终止**（票 23）。

    谁都不进攻时牌堆会被弃牌堆无限补足，故被动整局没有终局；需要"跑前几个回合"
    的结构性单测用 :func:`run_turns` 主动在回合边界跳出。
    """


class _TurnLimitedPlayer:
    """包装参与者：走完 ``turns`` 个回合后，在下一个询问处抛出 :class:`SequenceHalt`。"""

    def __init__(self, inner, engine, *, turns: int) -> None:
        self._inner = inner
        self._engine = engine
        self._turns = turns

    def respond(self, query: Query):
        if _completed_turns(self._engine) >= self._turns:
            raise SequenceHalt
        return self._inner.respond(query)


def _completed_turns(engine) -> int:
    return sum(
        1
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.TURN_AFTER_END
    )


class _StopWhenPlayer:
    """包装参与者：``stop(engine)`` 一成立，就在下一个询问处抛出 :class:`SequenceHalt`。"""

    def __init__(self, inner, engine, stop) -> None:
        self._inner = inner
        self._engine = engine
        self._stop = stop

    def respond(self, query: Query):
        if self._stop(self._engine):
            raise SequenceHalt
        return self._inner.respond(query)


def run_until(engine, participants, stop):
    """跑到 ``stop(engine)`` 成立即停（由参与者抛出 :class:`SequenceHalt` 中止）。"""
    wrapped = [_StopWhenPlayer(player, engine, stop) for player in participants]
    try:
        engine.run(wrapped)
    except SequenceHalt:
        pass
    return engine


def run_turns(engine, participants, *, turns: int = 1):
    """跑到 ``turns`` 个完整回合即停；不要求终局（票 23 的被动局面没有终局）。"""
    wrapped = [_TurnLimitedPlayer(player, engine, turns=turns) for player in participants]
    try:
        engine.run(wrapped)
    except SequenceHalt:
        pass
    return engine


# ---------------------------------------------------------------------------
# 时机覆盖清单的两个构造局面来源（票 25 / 票 12 §6）
# ---------------------------------------------------------------------------


class PeachInPlayPhasePlayer:
    """出牌阶段主动使用【桃】；其余询问走最小合法应答（结束阶段 / 放弃）。

    仅用于场景 7（:func:`play_phase_peach_engine`）：它是「出牌阶段主动使用【桃】回复 1 点
    体力」的驱动，故【桃】优先于一切、且只挑 ``type == "peach"`` 的 ``UseCard``。
    """

    def respond(self, query: Query):
        for candidate in query.legal_actions:
            if isinstance(candidate, UseCard) and candidate.card.type == "peach":
                return candidate
        return _end_phase_or_first(query)


def turn_loop_engine(seed: int = 1):
    """一个完整回合的引擎（人为局面从准备阶段起跑，票 12 §6 的构造局面单测 8）。

    ``RecordingPlayer`` 每步都结束阶段，故这一回合只经历阶段轮换与摸牌 / 弃牌，
    不碰使用结算。记录流是 L0 ``GAME_START`` / L1 / L2 可见节点的实测来源。
    """
    state = build_state(
        pack=load_content_pack(deck_profile=M1_DECK_PROFILE),
        seats=[SeatSpec(hp=4, hand=(40, 41, 42, 43)), SeatSpec(hp=4)],
        deck=tuple(range(10)),
        turn_seat=0,
        phase=Phase.PREPARE,
    )
    engine = Engine.from_state(state, seed=seed)
    run_turns(engine, [RecordingPlayer(), RecordingPlayer()], turns=1)
    return engine


def move_after_engine(seed: int = 7):
    """场景 8（票 07，D 族）：陆逊在出牌阶段使用唯一的手牌，触发【连营】摸牌。

    "失去牌后"是**内联时机**（不建帧），它的记录流只在当前局面存在注册在该时机上的
    实例时才会出现。这个构造局面就是 :data:`~sgs.timing.DISPATCH_WHITELIST` 里
    ``MOVE_AFTER`` 的**实测来源**：座位 0 手里只有一张【桃】、体力未满，它被使用后
    手牌归零 ⇒ 【连营】摸 1 张（于是同一帧里还有一次"摸牌"移动）。
    """
    pack = load_content_pack(deck_profile=M1_DECK_PROFILE)
    peach = cards_of_type(pack, "peach")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=3, hp_max=4, hero="luxun"), SeatSpec()],
        deck=tuple(card_id for card_id in range(len(pack.deck.cards)) if card_id != peach),
        turn_seat=0,
        phase=Phase.PREPARE,
    )
    engine = Engine.from_state(state, seed=seed)
    players = [_MoveAfterPlayer(peach), _MoveAfterPlayer(peach)]
    for _ in range(2_000):
        if any(
            record.kind == "timing" and record.timing is Timing.MOVE_AFTER
            for record in engine.records
        ):
            return engine
        if engine.pending is None:
            engine._step()
            if engine.finished:
                return engine
            continue
        query = engine.pending
        engine.submit(players[query.actor].respond(query))
    return engine


class _MoveAfterPlayer:
    """场景 8 的脚本玩家：出牌阶段用指定的那张牌；技能询问一律发动；其余最小应答。"""

    def __init__(self, card_id: int) -> None:
        self._card_id = card_id

    def respond(self, query: Query):
        if query.kind == "PLAY_PHASE":
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.card_id == self._card_id:
                    return action
        if query.kind == "SKILL_ACTIVATION":
            for action in query.legal_actions:
                if action.kind == "ActivateSkill":
                    return action
        return _end_phase_or_first(query)


def maxlife_engine(seed: int = 7):
    """场景 9（wuming 票 04）：``Engine.raise_hp_max`` 推一个 ``MAXLIFE`` 帧并跑完。

    L11 的"加体力上限"的**首个真实载体 = 票 01 的【天成】**（`src/sgs/skills/start.py`）；这里
    仍用直接调**唯一写入口**的构造局面，因为它给出**最小帧 + 两条时机记录**的定长记录流：
    一次上限变化就是一条 ``MAXLIFE`` 帧、``MAXLIFE_INCREASE_BEFORE`` / ``_AFTER`` 各一条，
    正好当 :data:`~sgs.timing.DISPATCH_WHITELIST` 那两个节点的**实测来源**（【天成】的记录流
    还混着展示 / 询问 / 回复，不是这个节点的最小证据）。座位 0 = 3 上限 / 2 体力（已受伤），
    加 1 点 ⇒ 上限 4、体力不动。

    先跑 L0「游戏开始时」派发再调写入口：``Engine.from_state`` 的 ``_started`` 是假，
    不先 `_step` 一次的话帧会压在任何开局记录之前（记录次序仍是合法的，但场景意图是
    "游戏内的上限变化"）。减侧两个时机不在本场景里——它们今天不解封。
    """
    state = build_state(
        pack=load_content_pack(deck_profile=M1_DECK_PROFILE),
        seats=[SeatSpec(hp=2, hp_max=3), SeatSpec()],
        deck=tuple(range(10)),
        turn_seat=0,
        phase=Phase.PREPARE,
    )
    engine = Engine.from_state(state, seed=seed)
    engine._step()  # L0 派发（GAME_START）：开局那一步，不碰结算栈
    engine.raise_hp_max(0, 1)
    for _ in range(20):
        if not engine.stack:
            break
        engine._step()
    assert any(
        record.kind == "timing" and record.timing is Timing.MAXLIFE_INCREASE_AFTER
        for record in engine.records
    ), "场景没跑完 MAXLIFE 帧：加体力上限后的时机必须真的落进记录流"
    return engine


def maxlife_decrease_engine(seed: int = 7):
    """场景 9b（bingshi-shi-zhonghui 票 06）：``Engine.reduce_hp_max`` 推 ``MAXLIFE`` 帧并跑完。

    与 :func:`maxlife_engine` 同姿态：直接调**唯一写入口**的构造局面给出最小定长记录流
    （一次减上限 = 一条 ``MAXLIFE`` 帧、``MAXLIFE_DECREASE_BEFORE`` / ``_AFTER`` 各一条 +
    ``hp_max_change`` + 夹取那条 ``hp_change``），正好当 dispatch 白名单里那两个节点的
    **实测来源**（既有减上限技能都混着伤害 / 觉醒 / 询问，不是最小证据）。座位 0 = 4 上限 /
    4 体力（满），减 1 点 ⇒ 上限 3、体力夹到 3（``MAXLIFE_HP_LOSS_KEY == 1``）。

    先跑 L0「游戏开始时」派发再调写入口（与 ``maxlife_engine`` 同一条理由）：帧因此压在
    "游戏内"的时点上，不抢在开局记录之前。
    """
    state = build_state(
        pack=load_content_pack(deck_profile=M1_DECK_PROFILE),
        seats=[SeatSpec(hp=4, hp_max=4), SeatSpec()],
        deck=tuple(range(10)),
        turn_seat=0,
        phase=Phase.PREPARE,
    )
    engine = Engine.from_state(state, seed=seed)
    engine._step()  # L0 派发（GAME_START）：开局那一步，不碰结算栈
    carrier = Frame(kind=FrameKind.SKILL, frame_id=0)
    assert engine.reduce_hp_max(carrier, 0, 1) == "stay", "reduce_hp_max 压帧后必须让出"
    for _ in range(20):
        if not engine.stack:
            break
        engine._step()
    assert any(
        record.kind == "timing" and record.timing is Timing.MAXLIFE_DECREASE_AFTER
        for record in engine.records
    ), "场景没跑完 MAXLIFE 帧：减体力上限后的时机必须真的落进记录流"
    return engine


def play_phase_peach_engine(seed: int = 1):
    """场景 7：座位 0 体力 3（未满）且手握一张【桃】，在**出牌阶段主动**使用它回复。

    回复走【桃】自己的使用链（L4 / L5）压出的 ``RECOVER`` 帧（L10），与濒死窗口里
    出【桃】（基准 03 / 04）互为独立来源。摸到的两张牌即使含【杀】也不使用：驱动玩家
    只看【桃】与结束阶段。
    """
    pack = load_content_pack(deck_profile=M1_DECK_PROFILE)
    peach = cards_of_type(pack, "peach")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=3, hp_max=4, hand=(peach,)), SeatSpec(hp=4)],
        deck=tuple(card_id for card_id in range(len(pack.deck.cards)) if card_id != peach),
        turn_seat=0,
        phase=Phase.PREPARE,
    )
    engine = Engine.from_state(state, seed=seed)
    run_turns(engine, [PeachInPlayPhasePlayer(), PeachInPlayPhasePlayer()], turns=1)
    return engine


# ---------------------------------------------------------------------------
# 受控死亡入口（票 25 / 决策回票 14 §9）
# ---------------------------------------------------------------------------


def declare_death(engine: Engine, seat: int, *, killer: int | None = None) -> None:
    """把一次死亡**直接压进**引擎（不经过濒死 / 伤害链）。

    M2 没有天然嵌套死亡的路径，故"同批同时死亡"只能这样造（票 14 §9）：先声明一个死亡，
    在它的检测点之后再声明第二个，两次死亡就落在同一批里——引擎的压栈守卫在胜负判定后
    **只放行 DEATH 帧**，正是为了让这条路径成立。``killer`` 写进合成帧的 ``damage_source``，
    死亡段据此在 `DEATH_BEFORE_START` 定格 killer。

    本函数只用于构造局面单测；真实对局里死亡一律由濒死帧压入（票 22）。
    """
    frame = Frame(kind=FrameKind.NEAR_DEATH, data={"target": seat, "damage_source": killer})
    engine.enter_death(frame, seat)


class PindianPlayer:
    """出牌阶段发动【天义】→ 选座位 1 → 拼点选第一张；其余最小合法应答。

    仅用于场景 10（:func:`pindian_engine`）：它把 ``RANK_COMPARE`` 帧跑完，给出
    ``RANK_COMPARE_ON`` / ``RANK_COMPARE_RESULT_AFTER`` 两个节点的**最小实测来源**。
    """

    def respond(self, query):
        if query.kind == "PLAY_PHASE":
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == "hero.taishici.tianyi":
                    return action
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        if query.kind == "SELECT_OPTION":
            for action in query.legal_actions:
                if isinstance(action, SelectOption) and action.choice == "seat:1":
                    return action
        if query.kind == "SELECT_CARDS":
            for action in query.legal_actions:
                if isinstance(action, SelectCards):
                    return action
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


class _RoundStartPlayer:
    """场景 11 的脚本玩家：能结束阶段就结束阶段，其余放弃 / 取第一个候选。"""

    def respond(self, query: Query):
        if query.kind == "PLAY_PHASE":
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def round_start_engine(seed: int = 7):
    """场景 11（feng-yujin 票 02）：「每轮开始时」的帧外派发（``Timing.ROUND_START``）。

    座位 0 = 锋·于禁（【定乱】是 ``ROUND_START`` 的**首个载体**）。轮边界派发是**惰性**的
    ——没有载体的对局一条记录都不落（标准 47 条金录像逐字节不变），故这个构造局面就是
    :data:`~sgs.timing.DISPATCH_WHITELIST` 里 ``ROUND_START`` 的**实测来源**。驱动到第一轮
    开始的那条记录出现即返回（共享技的"是否发动"由脚本玩家放弃，不影响节点本身）。
    """
    pack = load_content_pack(deck_profile=M1_DECK_PROFILE)
    slash = cards_of_type(pack, "slash")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hero="feng_yujin", hand=(slash,)), SeatSpec()],
        deck=tuple(
            card_id for card_id in range(len(pack.deck.cards)) if card_id != slash
        ),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=seed)
    players = (_RoundStartPlayer(), _RoundStartPlayer())
    for _ in range(2_000):
        if any(
            record.kind == "timing" and record.timing is Timing.ROUND_START
            for record in engine.records
        ):
            return engine
        if engine.pending is None:
            engine._step()
            if engine.finished:
                return engine
            continue
        query = engine.pending
        engine.submit(players[query.actor].respond(query))
    return engine


def pindian_engine(seed: int = 7):
    """场景 10（huo-taishici-xunyu 票 03）：太史慈【天义】跑一次拼点。

    座位 0 = 太史慈（手里一张全场点数最高的牌）、座位 1 一张最低的 ⇒ 拼点必分胜负；
    记录流里出现 ``RANK_COMPARE_ON`` / ``RANK_COMPARE_RESULT_AFTER`` 各一条与一条
    ``pindian`` delta。这是 L15 两个节点的**实测来源**（`tests/test_timing_coverage.py`）。
    """
    pack = load_content_pack(deck_profile=M1_DECK_PROFILE)
    order = sorted(range(len(pack.deck.cards)), key=lambda cid: pack.deck.cards[cid].rank)
    high, low = order[-1], order[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=4, hp_max=4, hand=(high,), hero="taishici"),
            SeatSpec(hp=4, hp_max=4, hand=(low,)),
        ],
        deck=tuple(cid for cid in range(len(pack.deck.cards)) if cid not in (high, low)),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=seed)
    players = [PindianPlayer(), PindianPlayer()]
    for _ in range(2_000):
        if any(
            record.kind == "timing" and record.timing is Timing.RANK_COMPARE_RESULT_AFTER
            for record in engine.records
        ):
            return engine
        if engine.pending is None:
            engine._step()
            if engine.finished:
                break
            continue
        engine.submit(players[engine.pending.actor].respond(engine.pending))
    raise AssertionError("场景没跑出拼点：RANK_COMPARE_RESULT_AFTER 必须真的落进记录流")


STATE_SCENE_SKILL = "hero.fake.state_flag"
"""场景 12 用的合成技能 id（只活在 ``CATALOG`` 的**临时**注入里，随场景结束恢复）。"""


def state_engine(seed: int = 7):
    """场景 12（chenqun-guyong 票 03 / W2）：状态位写入口的**惰性派发**实测来源。

    ``STATE_FLIPPED`` / ``STATE_CHAINED`` 解封的机械判据是"写入口真的会派发"，而派发是
    **惰性**的（当前局面没有注册实例时一条记录都不落）⇒ 这个来源必须临时注入一条同时挂在
    两个时机上的合成技能。不做 ``monkeypatch``：本函数要被
    ``tests/support/timing_coverage.py`` 的 ``lru_cache`` 直接调用，故用 ``try/finally``
    临时替换 ``CATALOG``（替换即让 :func:`~sgs.skills.resolve_instances` 的内容键缓存整批
    作废，恢复时再作废一次）。

    脚本：座位 0 拿到合成技能，然后依次写"横置座位 0 / 横置座位 1 / 翻面座位 0"——三个
    **真的变了**的状态位写入口各派发一次（两个座位各一次 = 读法一的粒度）。记录流因此含
    ``STATE_CHAINED`` ×2 与 ``STATE_FLIPPED`` ×1，两者都是
    :data:`~sgs.timing.DISPATCH_WHITELIST` 里那两个节点的实测来源。
    """
    from types import MappingProxyType

    from sgs.effects import CarrierKind
    from sgs.skills import Hook, SkillDef, state_change
    from sgs.skills import catalog as catalog_module

    def handler(host, frame):
        state_change(frame)  # 读一次载荷：被解封的是"钩子真的能被叫醒"，不只是记录
        return None

    definition = SkillDef(
        skill_id=STATE_SCENE_SKILL,
        locked=True,
        carrier=CarrierKind.HERO,
        hooks=(
            Hook(Timing.STATE_FLIPPED, handler=handler),
            Hook(Timing.STATE_CHAINED, handler=handler),
        ),
    )
    saved = catalog_module.CATALOG
    catalog_module.CATALOG = MappingProxyType({**saved, STATE_SCENE_SKILL: definition})
    try:
        state = build_state(
            pack=load_content_pack(deck_profile=M1_DECK_PROFILE),
            seats=[SeatSpec(), SeatSpec()],
            deck=tuple(range(10)),
            turn_seat=0,
            phase=Phase.PREPARE,
        )
        engine = Engine.from_state(state, seed=seed)
        engine.grant_skill(0, STATE_SCENE_SKILL)
        engine.set_chained(None, 0, True)
        engine.set_chained(None, 1, True)
        engine.set_flipped(None, 0, True)
        for _ in range(50):
            if all(
                any(
                    record.kind == "timing" and record.timing is timing
                    for record in engine.records
                )
                for timing in (Timing.STATE_CHAINED, Timing.STATE_FLIPPED)
            ):
                break
            assert engine.pending is None, "合成锁定技不问发动：场景不该有询问"
            engine._step()
    finally:
        catalog_module.CATALOG = saved
    return engine


DAMAGE_WINDOW_SCENE_SKILL = "hero.fake.damage_window"
"""场景 13 用的合成技能 id（只活在 ``CATALOG`` 的**临时**注入里，随场景结束恢复）。"""


def damage_window_engine(seed: int = 7):
    """场景 13（yijiang-2011-xusheng-chunhua 票 90）：L7 帧首两步的**惰性派发**实测来源。

    ``DAMAGE_BEFORE_START`` / ``DAMAGE_START`` 解封的机械判据是"``DAMAGE`` 帧真的会 dispatch
    它们"，而派发是**惰性**的（没有注册实例时一条记录都不落 ⇒ 47 条标准金录像逐字节不变）
    ⇒ 这个来源必须临时注入一条同时挂在两个时机上的合成技能。做法与
    :func:`state_engine` 逐字同形（不 monkeypatch：本函数被
    ``tests/support/timing_coverage.py`` 的 ``lru_cache`` 直接调用，故用 ``try/finally``
    临时替换 ``CATALOG``，替换即让 :func:`~sgs.skills.resolve_instances` 的内容键缓存作废）。

    脚本：座位 0 拿到合成技能，然后**压一条最小 DAMAGE 帧**（来源 0、目标 1、1 点、非传导），
    跑到栈空。记录流因此含 ``DAMAGE_BEFORE_START`` / ``DAMAGE_START`` 各一条——
    两者都是 :data:`~sgs.timing.DISPATCH_WHITELIST` 里那两个节点的实测来源。

    合成技能是**锁定技**（``locked=True``）⇒ 不问"是否发动"，场景不会出现询问；
    它的回调只读一次帧（证明被解封的是"钩子真的能被叫醒"，不只是记录）。
    """
    from types import MappingProxyType

    from sgs.effects import CarrierKind
    from sgs.skills import Hook, SkillDef
    from sgs.skills import catalog as catalog_module

    def handler(host, frame):
        del host
        # 读一次帧私有：这条钩子真的拿到了"这一次伤害"的上下文。
        frame.data.get("target")
        return None

    definition = SkillDef(
        skill_id=DAMAGE_WINDOW_SCENE_SKILL,
        locked=True,
        carrier=CarrierKind.HERO,
        hooks=(
            Hook(Timing.DAMAGE_BEFORE_START, handler=handler),
            Hook(Timing.DAMAGE_START, handler=handler),
        ),
    )
    saved = catalog_module.CATALOG
    catalog_module.CATALOG = MappingProxyType({**saved, DAMAGE_WINDOW_SCENE_SKILL: definition})
    try:
        state = build_state(
            pack=load_content_pack(deck_profile=M1_DECK_PROFILE),
            seats=[SeatSpec(), SeatSpec()],
            deck=tuple(range(10)),
            turn_seat=0,
            phase=Phase.PREPARE,
        )
        engine = Engine.from_state(state, seed=seed)
        engine.grant_skill(0, DAMAGE_WINDOW_SCENE_SKILL)
        engine._step()  # L0 派发（GAME_START）：先让开局那一步过去
        engine.push_frame(
            FrameKind.DAMAGE,
            {
                "source": 0,
                "targets": (1,),
                "target": 1,
                "card": None,
                "channel": None,
                "nature": None,
                "chain": False,
                "amount": 1,
            },
            timing=Timing.DAMAGE_DEAL,
        )
        for _ in range(50):
            if not engine.stack:
                break
            assert engine.pending is None, "合成锁定技不问发动：场景不该有询问"
            engine._step()
        assert any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_START
            for record in engine.records
        ), "场景没跑完 DAMAGE 帧：伤害结算开始时的时机必须真的落进记录流"
    finally:
        catalog_module.CATALOG = saved
    return engine


JUDGE_EFFECTIVE_SCENE_SKILL = "hero.fake.judge_effective"
"""场景 14 用的合成技能 id（只活在 ``CATALOG`` 的**临时**注入里，随场景结束恢复）。"""


def judge_effective_engine(seed: int = 7):
    """场景 14（huangfusong 票 02）：``JUDGE_CARD_EFFECT``（判定牌**生效时**）的实测来源。

    新时点的派发是**惰性**的（``timing_hooks_present`` 为假 ⇒ 连时机记录都不落，47 条
    标准金录像因此逐字节不变）⇒ 来源必须临时注入一条挂在它上面的合成技能。做法与
    :func:`damage_window_engine` 逐字同形（不 monkeypatch：本函数被
    ``tests/support/timing_coverage.py`` 的 ``lru_cache`` 直接调用，故用 ``try/finally``
    临时替换 ``CATALOG``）。

    脚本：直接压一条**最小 JUDGE 帧**（被判定者 0、无后果 op）——不借任何武将技能，
    因此不产生询问；帧跑完时记录流里含 ``JUDGE_CARD_EFFECT`` 一条。
    """
    from types import MappingProxyType

    from sgs.effects import CarrierKind
    from sgs.skills import Hook, SkillDef
    from sgs.skills import catalog as catalog_module

    def handler(host, frame):
        del host
        # 读一次帧私有：被解封的是"钩子真的能在生效时被叫醒"，不只是记录。
        frame.data.get("judge_card")
        return None

    definition = SkillDef(
        skill_id=JUDGE_EFFECTIVE_SCENE_SKILL,
        locked=True,
        carrier=CarrierKind.HERO,
        hooks=(Hook(Timing.JUDGE_CARD_EFFECT, handler=handler),),
    )
    saved = catalog_module.CATALOG
    catalog_module.CATALOG = MappingProxyType(
        {**saved, JUDGE_EFFECTIVE_SCENE_SKILL: definition}
    )
    try:
        state = build_state(
            pack=load_content_pack(deck_profile=M1_DECK_PROFILE),
            seats=[SeatSpec(), SeatSpec()],
            deck=tuple(range(10)),
            turn_seat=0,
            phase=Phase.PREPARE,
        )
        engine = Engine.from_state(state, seed=seed)
        engine.grant_skill(0, JUDGE_EFFECTIVE_SCENE_SKILL)
        engine.push_frame(
            FrameKind.JUDGE,
            {
                "subject": 0,
                "targets": (0,),
                "source": None,
                "card": None,
                "judge_card": None,
                "use_timing": Timing.PHASE_PREPARE,
                "after": None,
            },
            timing=Timing.JUDGE_ON,
        )
        for _ in range(50):
            if not engine.stack:
                break
            assert engine.pending is None, "合成锁定技不问发动：场景不该有询问"
            engine._step()
        assert any(
            record.kind == "timing" and record.timing is Timing.JUDGE_CARD_EFFECT
            for record in engine.records
        ), "场景没跑完 JUDGE 帧：判定牌生效时的时机必须真的落进记录流"
    finally:
        catalog_module.CATALOG = saved
    return engine


ROUND_END_SCENE_SKILL = "hero.fake.round_end"
"""场景 15 用的合成技能 id（只活在 ``CATALOG`` 的**临时**注入里，随场景结束恢复）。"""


def round_end_engine(seed: int = 7):
    """场景 15（feng-simayi 票 03）：``ROUND_END``（**每轮结束时**）的实测来源。

    新时点的派发是**惰性**的（``timing_hooks_present`` 为假 ⇒ 连时机记录都不落，47 条
    标准金录像因此逐字节不变）⇒ 来源必须临时注入一条挂在它上面的合成技能。做法与
    :func:`judge_effective_engine` 逐字同形（不 monkeypatch：本函数被
    ``tests/support/timing_coverage.py`` 的 ``lru_cache`` 直接调用，故用 ``try/finally``
    临时替换 ``CATALOG``）。

    脚本：两人局、座位 0 拿到合成锁定技（**不问发动** ⇒ 场景里没有它的询问），两个座位都用
    :class:`_RoundStartPlayer`（能结束阶段就结束阶段）。第 1 圈走完（座位 1 的回合结束后、
    轮次 +1 之前）派发一次 ``ROUND_END``，记录流里因此恰有一条。
    """
    from types import MappingProxyType

    from sgs.effects import CarrierKind
    from sgs.skills import Hook, SkillDef
    from sgs.skills import catalog as catalog_module

    def handler(host, frame):
        del host
        # 读一次帧：被解封的是"钩子真的在轮边界被叫醒"，不只是记录。
        frame.data.get("source")
        return None

    definition = SkillDef(
        skill_id=ROUND_END_SCENE_SKILL,
        locked=True,
        carrier=CarrierKind.HERO,
        hooks=(Hook(Timing.ROUND_END, handler=handler),),
    )
    saved = catalog_module.CATALOG
    catalog_module.CATALOG = MappingProxyType(
        {**saved, ROUND_END_SCENE_SKILL: definition}
    )
    try:
        state = build_state(
            pack=load_content_pack(deck_profile=M1_DECK_PROFILE),
            seats=[SeatSpec(), SeatSpec()],
            deck=tuple(range(20)),
            turn_seat=0,
            rule_config=RuleConfig(player_count=2, first_seat=0),
        )
        engine = Engine.from_state(state, seed=seed)
        engine.grant_skill(0, ROUND_END_SCENE_SKILL)
        players = (_RoundStartPlayer(), _RoundStartPlayer())
        for _ in range(2_000):
            if any(
                record.kind == "timing" and record.timing is Timing.ROUND_END
                for record in engine.records
            ):
                break
            if engine.finished:
                break
            if engine.pending is None:
                engine._step()
                continue
            query = engine.pending
            engine.submit(players[query.actor].respond(query))
        assert any(
            record.kind == "timing" and record.timing is Timing.ROUND_END
            for record in engine.records
        ), "场景没走完一圈：每轮结束时的时机必须真的落进记录流"
    finally:
        catalog_module.CATALOG = saved
    return engine


# ---------------------------------------------------------------------------
# bug-batch-2026q6 票 02：L2.23 ``PHASE_FINISH_END`` 解封（结束阶段结束时）
# ---------------------------------------------------------------------------


def finish_phase_end_engine(seed: int = 7):
    """场景 16（bug-batch-2026q6 票 02）：``PHASE_FINISH_END`` 的实测来源。

    该时机**从 ``EMPTY_LOG`` 解封**（票 02 把马良【自书】①的结算点从 ``TURN_END`` 移到
    "其他角色的结束阶段结束时"）。派发是**惰性**的（没有注册实例时连时机记录都不落 ⇒
    47 条标准金录像逐字节不变）⇒ 来源必须是**真实载体**：座位 1 = 马良；座位 0 走完自己的
    一个回合，在出牌阶段给马良一张牌（回合外获得 ⇒ 自书①打「自书」标记），结束阶段结束时
    自书①把它弃置，记录流里因此出现一条 ``PHASE_FINISH_END``。驱动到该回合的 ``TURN_END``
    出现即返回（``PHASE_FINISH`` / ``PHASE_FINISH_END`` / ``TURN_END`` 三条记录都在里面）。
    """
    from sgs.state import MoveReason, Zone, ZoneRef

    pack = load_content_pack(deck_profile="standard_108")
    tagged = cards_of_type(pack, "peach")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(), SeatSpec(hero="maliang")],
        deck=deck_excluding(pack, tagged) + (tagged,),
        turn_seat=0,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=seed)
    players = (_RoundStartPlayer(), _RoundStartPlayer())

    def drive(stop) -> None:
        for _ in range(2_000):
            if stop():
                return
            if engine.pending is None:
                engine._step()
                if engine.finished:
                    return
                continue
            query = engine.pending
            engine.submit(players[query.actor].respond(query))
        raise AssertionError("场景没有在本回合内到达预期时点")

    drive(
        lambda: any(
            record.kind == "timing" and record.timing is Timing.PHASE_PLAY_START
            for record in engine.records
        )
    )
    # 回合开始清扫已过：回合外获得一张牌 ⇒ 自书①给它打「自书」标记。
    engine.move_in_frame(
        None,
        engine.state.refs((tagged,)),
        to_zone=ZoneRef(Zone.HAND, 1),
        reason=MoveReason.DRAW,
        owner=1,
        actor=0,
    )
    drive(
        lambda: any(
            record.kind == "timing" and record.timing is Timing.TURN_END
            for record in engine.records
        )
    )
    assert any(
        record.kind == "timing" and record.timing is Timing.PHASE_FINISH_END
        for record in engine.records
    ), "场景没走到结束阶段结束时：PHASE_FINISH_END 必须真的落进记录流"
    assert tagged in engine.state.discard, "结束阶段结束时自书①把它弃置"
    return engine


# ---------------------------------------------------------------------------
# 票 03 选项 A 把 D4 写成 fit 的线性约束；约束向量必须从**同一个**局面构造器生成，
# 不许在训练脚本里手抄一份特征。故构造器住这里（测试支撑），`test_ai_cases.py` 与
# `tools/sgs_train/semantic_constraints.py` 都调它。
#
# 票 08b 起 D4 的桶也走同一个询问：token 由 ``features.bucket(query)`` 算（本局面 = 2 人 /
# PLAY_PHASE ⇒ ``a0p0``），桶键由 ``weights.bucket_key(项名, token)`` 拼。这里**不**导出
# 硬编码 token，训练与测试都从构造器的询问现算，避免"夹具改了、约束还钉着旧桶"。
# ---------------------------------------------------------------------------


def inert_draws(pack: ContentPack, *, count: int, used: set[int]) -> tuple[int, ...]:
    """牌堆顶 ``count`` 张「惰性牌」（【闪】）：出牌阶段没有使用候选，摸到它们不改变决策面。

    避开 ``used``（构造在座位上的实体牌）保证一局里不出现重复的实体牌。
    """
    top = tuple(card_id for card_id in cards_of_type(pack, "dodge") if card_id not in used)[
        :count
    ]
    assert len(top) == count, "牌堆顶的惰性【闪】不够（构造局面写错了）"
    return top


def deck_with_inert_top(pack: ContentPack, *, seats, count: int) -> tuple[int, ...]:
    """牌堆序：顶上 ``count`` 张惰性牌 + 其余不重复的实体牌（构造局面共用）。"""
    used = {card_id for spec in seats for card_id in (*spec.hand, *spec.equip)}
    top = inert_draws(pack, count=count, used=used)
    reserved = used | set(top)
    return (
        *top,
        *(card_id for card_id in range(len(pack.deck.cards)) if card_id not in reserved),
    )


def lethal_play_session(
    *, pack, seats, ai_seat: int, inert: int, rule_config: RuleConfig | None = None
):
    """推进到 ``ai_seat`` 的**第一个** ``PLAY_PHASE``，返回 ``(engine, query)``。

    与 D1 / D3 同一驱动姿态：真局面 → ``Engine.from_state`` → ``run_queries`` → 真
    ``HeuristicPlayer.respond``；本文件不抄候选。返回 engine 供"两步链"真的提交第一步。
    ``rule_config`` 缺省 = 按座位数派生的标准配置（2 人无身份）；公开身份 / PvE 局面传入
    自己的配置（``mode`` / ``pve`` 进 header，身份亮明也要有它的位置）。
    """
    state = build_state(
        pack=pack,
        rule_config=(
            rule_config if rule_config is not None else RuleConfig(player_count=len(seats))
        ),
        seats=seats,
        deck=deck_with_inert_top(pack, seats=seats, count=inert),
        turn_seat=ai_seat,
    )
    engine = Engine.from_state(state, seed=7)
    run_queries(
        engine,
        [PassPlayer() for _ in seats],
        lambda current: current.pending is not None
        and current.pending.kind == "PLAY_PHASE"
        and current.pending.actor == ai_seat,
    )
    query = engine.pending
    assert query is not None, "推进器在到达 AI 的出牌阶段前就停了"
    return engine, query


def lethal_play_query(*, pack, seats, ai_seat: int, inert: int):
    """只要询问的简写（两/三步链另走 :func:`lethal_play_session`）。"""
    return lethal_play_session(pack=pack, seats=seats, ai_seat=ai_seat, inert=inert)[1]


_D4_PACK: ContentPack | None = None


def d4_pack() -> ContentPack:
    """D4 专用牌堆档（军争 160）：古锭刀 / 青釭剑 / 藤甲只在这一档。"""
    global _D4_PACK
    if _D4_PACK is None:
        _D4_PACK = load_content_pack(deck_profile="standard_ex_160")
    return _D4_PACK


def d4_card(type_id: str) -> int:
    """D4 牌堆里某牌名的**第一张** ``card_id``（数据表下标）。"""
    return cards_of_type(d4_pack(), type_id)[0]


def _d4_public_rule(player_count: int) -> RuleConfig:
    """公开身份 D4 局的规则配置：PvE + 2 友 1 敌起步（座位 0 友 / 座位 1 敌 / 其余友）。

    座位 0 是 AI（也是主角），座位 1 是唯一目标（敌），其余座位是友方。PvE 开局身份全部
    ``identity_visible``（照真开局，不是本 fixture 自己发明语义）。
    """
    return RuleConfig(
        player_count=player_count,
        mode=Mode.PVE,
        pve=PveConfig(
            identities=tuple(
                Identity.ENEMY if seat == 1 else Identity.ALLY
                for seat in range(player_count)
            ),
            principal=0,
            victory=PveVictory(kind=PveVictoryKind.ROUT),
        ),
    )


def d4_session(
    *,
    hand: tuple[int, ...] | None = None,
    target_hp: int = 2,
    target_hand: tuple[int, ...] = (),
    target_equip: tuple[int, ...] = (),
    public_identity: bool = False,
    alive: int | None = None,
):
    """D4 局面：AI = 座位 0（先手），默认握【古锭刀】+【杀】；座位 1 是唯一目标。

    默认是**无身份 2 人局**（``public_identity=False``）：关系项为 0，判据只剩"这一刀打不
    打得死"；目标只有一个 ⇒ 候选面里没有第二个目标可分心。默认 ``target_hp=2``、0 手 =
    D4 的「装刀才斩杀」局面。

    ``public_identity=True`` 是**公开身份**版（PvE：座位 0 = 我方 AI、座位 1 = 敌方目标、
    其余友方；至少 3 座）。``alive`` 是存活人数（缺省 3）：
    - ``alive=2`` ⇒ 第 3 座阵亡 ⇒ 桶 ``a0p0``（2 人存活）；
    - ``alive=3`` ⇒ 3 座全活 ⇒ 桶 ``a1p0``；
    - ``alive=5`` ⇒ 5 座全活 ⇒ 桶 ``a2p0``。

    三者都让【杀】多出 ``敌我关系 5.0``（公开友 / 敌 ⇒ 确定的 ±1；见
    ``heuristic._identity_relation``）——这正是票 13 的缺口：D4 约束的 fixture 原先是
    无身份 2 人局，约束向量里读不到这个 B 项。
    """
    if hand is None:
        hand = (d4_card("ancient_scimitar"), d4_card("slash"))
    if public_identity:
        if alive is None:
            alive = 3
        if not 2 <= alive <= 8:
            raise ValueError(f"D4 公开身份局的 alive 必须在 [2, 8]：实得 {alive}")
        seat_count = max(3, alive)
        seats = [
            SeatSpec(
                hp=4,
                hp_max=4,
                hand=hand,
                identity=Identity.ALLY,
                identity_visible=True,
            )
        ]
        for seat in range(1, seat_count):
            is_target = seat == 1
            is_alive = seat < alive
            seats.append(
                SeatSpec(
                    hp=target_hp if is_target else (4 if is_alive else 0),
                    hp_max=4,
                    hand=tuple(target_hand) if is_target else (),
                    equip=tuple(target_equip) if is_target else (),
                    alive=is_alive,
                    identity=Identity.ENEMY if is_target else Identity.ALLY,
                    identity_visible=True,
                )
            )
        return lethal_play_session(
            pack=d4_pack(),
            seats=seats,
            ai_seat=0,
            inert=2,
            rule_config=_d4_public_rule(seat_count),
        )
    seats = [
        SeatSpec(hp=4, hp_max=4, hand=hand),
        SeatSpec(
            hp=target_hp,
            hp_max=4,
            hand=tuple(target_hand),
            equip=tuple(target_equip),
        ),
    ]
    return lethal_play_session(pack=d4_pack(), seats=seats, ai_seat=0, inert=2)


def d4_query(**kwargs):
    """只要 D4 询问（约束提取用；两步链另走 :func:`d4_session`）。

    桶 token 由调用方从返回的询问经 ``features.bucket`` 现算（票 08b），本函数不返回
    硬编码的 ``a0p0``。
    """
    return d4_session(**kwargs)[1]


def d4_actions(query) -> tuple[UseCard, UseCard]:
    """D4 询问里"使用【古锭刀】"与"对**目标座位 1** 出【杀】"的两条真实候选。

    公开身份局里其余友方也会进【杀】的合法目标，故【杀】按 **目标座位 1** 选（不是"第一条
    【杀】"）：D4 要的是那一刀与它对应的关系项（公开敌人 = +5.0）。不手抄候选面。
    """
    equipment = find_action(
        query,
        lambda action: isinstance(action, UseCard)
        and action.card.card_id == d4_card("ancient_scimitar"),
    )
    slash = find_action(
        query,
        lambda action: isinstance(action, UseCard)
        and is_slash(behavior_for(action.card))
        and action.targets == (1,),
    )
    if equipment is None or slash is None:
        raise AssertionError("D4 夹具失效：候选面里没有古锭刀或对座位 1 的【杀】")
    return equipment, slash

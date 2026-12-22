"""D 族：失去牌后（票 07）。

落点与票 07 §验收一致，全部走**外部缝**：

- ``Engine.from_state`` 的人为局面 + 脚本玩家驱动的**记录流**（``MOVE_AFTER`` 时机事件与
  紧随其后的摸牌）；
- 终局状态（手牌数、装备区、弃牌堆）。

两条武将技能的逐字语义（票 07 §要做什么 6）：

- 陆逊【连营】：``from_zone == HAND ∧ to_zone != HAND ∧`` 移动后 ``hand`` 为空 ⇒ 摸 1 张；
- 孙尚香【枭姬】：``from_zone == EQUIP``（**含顶替**：先旧后新的两条移动里，旧装备那条
  算失去）⇒ 摸 2 张。

"失去"与 :class:`~sgs.state.MoveReason` **无关**（使用 / 弃置 / 交给 / 被获得 / 重铸 /
顶替全算），**摸牌不算**（票 07 §要做什么 5 / R5-Q3）；无提供者时**零派发**
（票 07 §验收 3，记录流逐字节不变由 ``tests/test_replays.py`` 的 34 条基准钉住）。

**来源清单**（票 33 补了最后一条，判据一律落在**来源区**，不按技能名写白名单）：使用 /
打出 / 弃置（含弃牌阶段）/ 交给 / 被拿走 / 重铸 / 顶替 / 判定区收尾 / **死亡奖惩的弃置**
（主公杀忠臣 ⇒ 主公弃置所有牌，存活者一侧）。死者自己的区域清空**不派发**（裁定见
`开发文档/06` §5「程序化约定与偏离一手」）。

**时点精确的局面这样造**：先跑到"自己的出牌阶段开始"（摸牌阶段已过完），再把手牌种进
座位（:func:`_seed_hand`）——与 ``support.build_state`` 的人为局面同一姿态，只是把种牌
推迟到回合跑起来之后。这样"掉最后一张手牌"才是真的只有那一张。

**判据怎么读**：技能都是"移动后"的时点性质，故断言读**记录流**——某条移动之后
"牌堆 → 该座手牌"的摸牌事件（:func:`_draws_to`）才是技能真的摸了牌的证据；"停在某一微步
再数手牌"会随停在哪个微步漂移，不作为主判据。
"""

from __future__ import annotations

from sgs.data import Identity, RuleConfig, load_content_pack
from sgs.engine import Engine
from sgs.state import (
    ActivateSkill,
    EndPhase,
    MoveReason,
    Pass,
    Phase,
    QueryKind,
    SelectOption,
    SelectOptions,
    UseCard,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from support import SeatSpec, build_state, cards_of_type, declare_death

PACK = load_content_pack(deck_profile="standard_108")

JIE_LUXUN = "jie_luxun"
JIE_SUNSHANGXIANG = "jie_sunshangxiang"

LIANYING = "hero.luxun.lianying"
XIAOJI = "hero.sunshangxiang.xiaoji"
JIE_LIANYING = "hero.jie_luxun.lianying"
JIE_XIAOJI = "hero.jie_sunshangxiang.xiaoji"

MOVE_AFTER = Timing.MOVE_AFTER

ZHIHENG = "hero.sunquan.zhiheng"
"""孙权【制衡】：跨来源区（手牌 + 装备区）一次弃置的多段站点（票 03）。"""

CAPTURE = "hero.fake.capture_move_operation"
"""**test-only** 的锁定 ``MOVE_AFTER`` 钩子：把每次派发的载荷记进列表。"""

PLACEMENT = "hero.fake.placement_composite"
"""**test-only** 的非锁定 ``MOVE_AFTER`` 钩子：条件 = 这次操作里有"置入我的装备区"。"""


def _cards(type_id: str) -> list[int]:
    return cards_of_type(PACK, type_id)


def _deck_excluding(*used: int) -> tuple[int, ...]:
    excluded = set(used)
    return tuple(card_id for card_id in range(len(PACK.deck.cards)) if card_id not in excluded)


def _activate(query):
    """技能发动询问：把候选里的 ``ActivateSkill`` 交回去（"你可以"由玩家决定）。"""
    if query.kind != "SKILL_ACTIVATION":
        return None
    for action in query.legal_actions:
        if getattr(action, "kind", None) == "ActivateSkill":
            return action
    return None


def _pass_or_end(query):
    """最小合法应答：响应窗口放弃、出牌阶段结束阶段、弃牌阶段取第一个候选。"""
    if query.kind in ("RESPOND", "DODGE", "PEACH"):
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
    if query.kind == "PLAY_PHASE":
        for action in query.legal_actions:
            if isinstance(action, EndPhase):
                return action
    return query.legal_actions[0]


class Scripted:
    """先跑 ``handler``；返回 ``None`` 时先试技能发动、再退到 :func:`_pass_or_end`。"""

    def __init__(self, handler=None) -> None:
        self._handler = handler

    def respond(self, query):
        if self._handler is not None:
            action = self._handler(query)
            if action is not None:
                return action
        action = _activate(query)
        if action is not None:
            return action
        return _pass_or_end(query)


def _advance(engine, players, stop) -> Engine:
    """逐步推进到 ``stop(engine)`` 成立（同 ``tests/test_near_death.py`` 的手写推进）。"""
    for _ in range(20_000):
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


def _at_play_phase(engine, players) -> Engine:
    """跑到**出牌阶段开始**（摸牌阶段已过完）：此刻种下手牌才是最精确的时点。"""
    return _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.PHASE_PLAY_START
            for record in e.records
        ),
    )


def _seed_hand(engine, seat: int, cards: tuple[int, ...]) -> None:
    """把测试要用的手牌**换成** ``cards``（构造局面的入口，不新增领域机制）。

    先丢掉摸牌阶段发进来的牌：时点精确的局面（"手里就这一张"）必须这样起步，否则
    "掉最后一张"根本不成立。
    """
    hand = engine.state.player(seat).hand
    hand.clear()
    hand.extend(cards)


def _own_play_phase(state, cards: tuple[int, ...], *, seat: int = 0, seed: int = 7):
    """建局并跑到 ``seat`` 的出牌阶段开始，种下 ``cards``；返回 ``(engine, players)``。"""
    players = [Scripted(), Scripted()]
    engine = _at_play_phase(Engine.from_state(state, seed=seed), players)
    _seed_hand(engine, seat, cards)
    return engine, players


# ---------------------------------------------------------------------------
# 记录流读取
# ---------------------------------------------------------------------------


def _after(engine, card_id: int) -> list:
    """``card_id`` 那条 ``MOVE_AFTER`` 记录之后的所有记录（"那次时点之后发生了什么"）。"""
    for position, record in enumerate(engine.records):
        if record.kind != "timing" or record.timing is not MOVE_AFTER:
            continue
        if [card.card_id for card in record.cards] == [card_id]:
            return list(engine.records[position + 1 :])
    return []


def _drawn_to(records, seat: int) -> list[int]:
    """这批记录里"牌堆 → ``seat`` 手牌"的摸牌（``DRAW``）带的牌 id。"""
    return [
        card.card_id
        for record in records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason.value == "DRAW"
        and record.to_zone.zone.value == "hand"
        and record.to_zone.seat == seat
        for card in record.cards
    ]


def _xiaoji_asks(engine) -> int:
    """【枭姬】一共问了几次（派发环的"是否发动" + 逐张触发的"再来一次"）。

    判据读记录流里那两条询问的 ``skill_id``：第 1 张是技能 id 本身，第 2 张起带
    ``:again:<n>`` 后缀。数的是"玩家被问了几次"，不是"摸了几张"——后者会掩盖"问一次
    却摸两次"的实现。
    """
    return sum(
        1
        for record in engine.records
        if record.kind == "query"
        and record.query.kind in ("SKILL_ACTIVATION", "SELECT_OPTION")
        and str(getattr(record.query, "skill_id", "")).startswith(XIAOJI)
    )


def _move_after_cards(engine) -> list[int]:
    """记录流里全部 ``MOVE_AFTER`` 记录带的牌 id（顺序 = 派发顺序）。"""
    return [
        card.card_id
        for record in engine.records
        if record.kind == "timing" and record.timing is MOVE_AFTER
        for card in record.cards
    ]


def _timings(engine, timing: Timing) -> list:
    """记录流里 ``timing`` 的 ``(frame_id, depth)`` 序列（票 07 §验收 4 的 depth 判据）。"""
    return [
        (record.frame_id, record.depth)
        for record in engine.records
        if record.kind == "timing" and record.timing is timing
    ]


def _move_after_records(engine) -> list:
    return [
        record
        for record in engine.records
        if record.kind == "timing" and record.timing is MOVE_AFTER
    ]


def _moves_of(engine, card_id: int) -> list[tuple[str, str, str]]:
    return [
        (record.from_zone.zone.value, record.to_zone.zone.value, record.reason.value)
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and [card.card_id for card in record.cards] == [card_id]
    ]


def _lost(engine, card_id: int, from_zone: str = "hand") -> bool:
    """``card_id`` 已经离开 ``from_zone``（那条 ``card_move`` 已记下）。"""
    return any(entry[0] == from_zone for entry in _moves_of(engine, card_id))


def _settled(engine, card_id: int, from_zone: str = "hand") -> bool:
    """停止条件：这次失去**已经结算完**（``card_id`` 离开原区、且结算栈已空）。

    "栈空"是"钩子里的摸牌也已经落地"的可判决据：插入结算（技能摸牌 / 判定）都压栈，
    栈回归空说明这一整段跑完了。停在"刚记下 card_move"会看不到钩子后来摸的那张牌。
    """
    return _lost(engine, card_id, from_zone) and not engine.stack and engine.pending is None


def _hand(engine, seat: int) -> tuple[int, ...]:
    return tuple(engine.state.player(seat).hand)


def _play_phase_player(card_id: int, *, seat: int = 0):
    """出牌阶段只用 ``card_id``（座位匹配时）；没有它就**结束出牌阶段**。

    刻意不退回"取候选里的第一张"：那些候选是随机摸到的牌，会在被测链跑起来之前把
    局面改道（把要用的那张牌弃掉、或替被测角色打出别的牌）。
    """

    def handler(query):
        if query.kind == "PLAY_PHASE" and query.actor == seat:
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.card_id == card_id:
                    return action
            # 借刀（W5-02b）：裸候选已收回，合法动作只在附带指定池里。
            for action in getattr(query, "designation_actions", ()):
                if isinstance(action, UseCard) and action.card.card_id == card_id:
                    return action
            for action in query.legal_actions:
                if isinstance(action, EndPhase):
                    return action
        return None

    return handler


# ---------------------------------------------------------------------------
# 陆逊【连营】：掉最后一张手牌 ⇒ 摸 1 张；掉到还剩 ≥1 张 ⇒ 不触发
# ---------------------------------------------------------------------------


def test_lianying_draws_when_the_hand_empties_on_use():
    """使用掉最后一张手牌（手牌 → 处理区）⇒ 恰一次"失去牌后"、摸 1 张（票 07 §验收 1）。"""
    peach = _cards("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=3, hero="luxun"), SeatSpec()],
        deck=_deck_excluding(peach),
        turn_seat=0,
    )
    engine, _ = _own_play_phase(state, (peach,))
    players = [Scripted(_play_phase_player(peach)), Scripted()]

    _advance(engine, players, lambda e: _settled(e, peach) and len(_hand(e, 0)) == 1)

    assert _moves_of(engine, peach)[0] == ("hand", "processing", "USE"), "先失去那张牌"
    assert _drawn_to(_after(engine, peach), 0) != [], "连营真的摸了牌"
    assert len(_hand(engine, 0)) == 1, "掉光后手牌恰一张（林牌由 :func:`_own_play_phase` 种下）"


def test_lianying_does_not_fire_while_cards_remain_in_hand():
    """掉到还剩 ≥1 张 ⇒ 不触发（票 07 §验收 1 的反面对照，断言非空转）。"""
    first, second = _cards("peach")[0], _cards("peach")[1]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=3, hero="luxun"), SeatSpec()],
        deck=_deck_excluding(first, second),
        turn_seat=0,
    )
    engine, _ = _own_play_phase(state, (first, second))
    players = [Scripted(_play_phase_player(first)), Scripted()]

    _advance(engine, players, lambda e: _settled(e, first))

    assert _moves_of(engine, first)[0] == ("hand", "processing", "USE")
    assert _drawn_to(_after(engine, first), 0) == [], "手牌没空 ⇒ 连营没摸牌"
    assert _hand(engine, 0) == (second,), "第二张还在手里"


def test_lianying_ignores_the_draw_phase_move():
    """摸牌（牌堆 → 手牌）**不算失去**（票 07 §验收 1 的"摸牌把手牌从 0 变 1 不触发"）。

    sp5-pangtong-liuqi 报障修复后，摸牌阶段**派发** ``MOVE_AFTER``（载荷 = 摸到的那几张，
    ``reason = DRAW``）："获得牌 / 摸牌后"类技能（【清俭】【展骥】）按规则必须看得到它。
    连营这种"失去牌后"的判据仍是假 ⇒ 不触发、也不多摸。
    """
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="luxun"), SeatSpec()],
        deck=_deck_excluding(),
        turn_seat=0,
    )
    players = [Scripted(), Scripted()]
    engine = _at_play_phase(Engine.from_state(state, seed=7), players)

    assert len(_hand(engine, 0)) == 2, "摸牌阶段把手牌从 0 变 2（没有种牌，保留原样）"
    assert len(_move_after_cards(engine)) == 2, (
        "摸牌**派发** MOVE_AFTER（载荷 = 摸到的两张）；连营的『失去牌后』判据为假 ⇒ 不再多摸"
    )


def test_lianying_fires_when_a_discard_empties_the_hand():
    """弃置掉最后一张手牌（手牌 → 弃牌堆）⇒ 摸 1 张（票 07 §验收 1 的"弃置"）。

    座位 0 是陆逊（【连营】的载体），这次弃置直接经移动入口发起——与【制衡】/【贯石斧】
    的弃置走的是同一个 ``move_in_frame``；断言的是"失去"这条判据本身。
    """
    peach = _cards("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="luxun"), SeatSpec()],
        deck=_deck_excluding(peach),
        turn_seat=0,
    )
    engine, _ = _own_play_phase(state, (peach,))
    engine.move_in_frame(
        None,
        engine.state.refs((peach,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=0,
    )
    # 这次移动的钩子会问"是否发动【连营】"；引擎在帧外发出询问，故用驱动循环应答它。
    _advance(engine, [Scripted(), Scripted()], lambda e: _drawn_to(_after(e, peach), 0) != [])

    assert ("hand", "discard", "DISCARD") in _moves_of(engine, peach), "弃置走同一个移动入口"
    assert peach in _move_after_cards(engine), "弃置算失去牌后"
    assert _drawn_to(_after(engine, peach), 0) != [], "弃光 ⇒ 连营摸牌"
    assert len(_hand(engine, 0)) == 1, "弃光后手牌恰一张"


def test_lianying_fires_when_the_discard_phase_empties_the_hand():
    """**弃牌阶段**的弃置也走同一个移动入口（票 07 §验收 1 的"弃置"，`frame=None` 那条路）。

    体力 1、手牌 2 张 ⇒ 弃牌阶段一次弃 1 张；断言弃置那条移动确实落进了记录流，
    且这一次移动派发了 ``MOVE_AFTER`` 时机（是否有提供者都按"每次移动一条"落）。
    """
    first, second = _cards("peach")[0], _cards("peach")[1]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=1, hero="luxun"), SeatSpec()],
        deck=_deck_excluding(first, second),
        turn_seat=0,
    )
    engine, _ = _own_play_phase(state, (first, second))

    def discard_all(query):
        if query.kind == "DISCARD":
            return query.legal_actions[0]
        return None

    _advance(
        engine,
        [Scripted(discard_all), Scripted()],
        lambda e: _lost(e, first) and first in _move_after_cards(e),
    )

    assert ("hand", "discard", "DISCARD") in _moves_of(engine, first), "弃置走同一个移动入口"


def test_lianying_fires_when_the_last_hand_card_is_given_to_another_character():
    """交给（手牌 → 别人手牌）也触发【连营】（票 07 §验收 1 的"交给"一侧）。

    座位 0 用制衡把唯一的手牌弃掉之后，那批牌**再从处理区进了目标的手牌**——
    这条路径上"归属变成目标"的那次移动同样算失去（与"使用 / 弃置"并列的来源）。
    本用例只验"手牌 → 别人手牌"这条移动形状：由座位 0 直接发起一次交给。
    """
    filler = _cards("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="luxun"), SeatSpec()],
        deck=_deck_excluding(filler),
        turn_seat=0,
    )
    engine, _ = _own_play_phase(state, (filler,))
    # 直接经移动入口发起"交给"（交给的语义载体在票 04 的【仁德】里；本票只验失去判据）。
    engine.move_in_frame(
        None,
        engine.state.refs((filler,)),
        to_zone=ZoneRef(Zone.HAND, 1),
        reason=MoveReason.PUT,
        owner=1,
        actor=0,
    )
    engine._flush_pending_move()

    assert ("hand", "hand", "PUT") in _moves_of(engine, filler), "交给 = 手牌 → 目标手牌"
    assert filler in engine.state.player(1).hand, "目标拿到了那张牌"
    assert filler in _move_after_cards(engine), "交给也算失去牌后"


def test_lianying_fires_when_the_borrowed_weapon_is_handed_over():
    """交给（装备区 → 别人手牌）也算失去：与移动原因无关（票 07 §要做什么 5）。

    座位 0 用【借刀杀人】逼持刀的陆逊交出武器：武器从陆逊的**装备区**进座位 0 的手牌区，
    这次移动的 ``reason = LOSE`` 与"使用 / 弃置"都不同，判定只看区域。
    """
    borrowed, weapon, filler = (
        _cards("borrowed_sword")[0],
        _cards("crossbow")[0],
        _cards("peach")[0],
    )
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(borrowed, filler)), SeatSpec(equip=(weapon,), hero="luxun")],
        deck=_deck_excluding(borrowed, weapon, filler),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)

    _advance(
        engine,
        [Scripted(_play_phase_player(borrowed, seat=0)), Scripted()],
        lambda e: _settled(e, weapon, from_zone="equip") and weapon in _hand(e, 0),
    )

    assert ("equip", "hand", "LOSE") in _moves_of(engine, weapon), "武器被交出"
    assert weapon in _hand(engine, 0), "武器进了使用者的手牌区"
    assert weapon in _move_after_cards(engine), "交给也算失去"


def test_lianying_does_not_fire_when_another_seat_empties_its_hand():
    """【连营】写的是"**你**失去最后的手牌"：别人掉光手牌不关持有者的事（票 14 §2）。

    反例的形状：座位 0 是陆逊且**手里有牌**，座位 1 掉光最后一张手牌。触发判据必须
    落在"失去牌的那个座位 == 技能持有者"，否则这条询问会替陆逊摸牌（票 13 实测的
    种子 18 崩溃正是这条越界触发把外层应答吃掉）。
    """
    filler, other = _cards("peach")[0], _cards("peach")[1]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="luxun", hand=(filler,)), SeatSpec(hand=(other,))],
        deck=_deck_excluding(filler, other),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    engine.move_in_frame(
        None,
        engine.state.refs((other,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=1,
        actor=1,
    )
    # 挂起的"失去牌后"派发也要跑完（`_settled` 只看栈与询问，看不到 `_move_pending`）。
    _advance(engine, [Scripted(), Scripted()], lambda e: _settled(e, other) and not e._move_pending)

    assert ("hand", "discard", "DISCARD") in _moves_of(engine, other), "座位 1 掉光手牌"
    assert other in _move_after_cards(engine), "失去牌后照记"
    assert _drawn_to(_after(engine, other), 0) == [], "不是陆逊失去的牌 ⇒ 连营不摸"
    assert _hand(engine, 0) == (filler,), "陆逊的手牌一张没动"


# ---------------------------------------------------------------------------
# 统一约定（票 14 §1）：内联 `MOVE_AFTER` 挂起后，调用方**必须让出控制权**
# ---------------------------------------------------------------------------


def test_an_equipment_hook_that_suspends_on_move_after_yields_control():
    """装备技逐张弃目标装备、目标又是孙尚香时，必须**让出控制权**（票 14 §1）。

    寒冰剑的两次弃置都是 ``MOVE_AFTER`` 的来源；目标每一次掉装备都会问"是否发动
    【枭姬】"。``_ice_sword`` 若忽略 ``"stay"``，就会在第一条应答被消费之前继续问
    第二张，把两次询问的应答错位（票 14 已知缺陷族的同一形状）。

    判据：两张装备各进弃牌堆一次；两次"失去装备"各触发一次【枭姬】（共摸 4 张）。
    """
    horse, horse2, slash, ice = (
        _cards("chitu")[0],
        _cards("dawan")[0],
        _cards("slash")[0],
        _cards("ice_sword")[0],
    )
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(slash,), equip=(ice,)),
            SeatSpec(hero="sunshangxiang", equip=(horse, horse2)),
        ],
        deck=_deck_excluding(horse, horse2, slash, ice),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.card_id == slash:
                    return action
            return None
        if query.kind == "SKILL_ACTIVATION":
            for action in query.legal_actions:
                if getattr(action, "kind", None) == "ActivateSkill":
                    return action
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
        if query.kind == "SELECT_CARDS":
            for action in query.legal_actions:
                if getattr(action, "kind", None) == "SelectCards":
                    return action
        return None

    def defender(query):
        if query.kind == "DODGE":
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
        return None

    engine = Engine.from_state(state, seed=7)
    players = [Scripted(attacker), Scripted(defender)]
    # 两张装备是**两次独立移动** ⇒ 各触发一次【枭姬】⇒ 共 4 张（票 23 评审把旧的 `>= 2`
    # 收紧成"恰好两次"：`>= 2` 会让"第二次移动静默不摸"这种缺陷照样绿）。
    _advance(engine, players, lambda e: len(_drawn_to(e.records, 1)) >= 4)

    assert _moves_of(engine, horse).count(("equip", "discard", "DISCARD")) == 1, "同一张牌不搬第二遍"
    assert horse in engine.state.discard, "被寒冰剑弃掉的坐骑进了弃牌堆"
    after = _after(engine, horse)
    activations = [
        index
        for index, record in enumerate(after)
        if record.kind == "query"
        and record.query.kind == "SKILL_ACTIVATION"
        and record.query.actor == 1
    ]
    assert activations, "目标掉装备触发【枭姬】的『是否发动』询问"
    assert after[activations[0] + 1].kind == "action", (
        "让出控制权：询问之后紧接着就是它的应答——寒冰剑没有在应答被消费之前另发询问"
    )
    assert len(_drawn_to(after, 1)) == 4, "两次失去各摸 2 张（不是只摸第一次的 2 张）"


# ---------------------------------------------------------------------------
# 孙尚香【枭姬】：失去装备区里的一张牌 ⇒ 摸 2 张（含顶替）
# ---------------------------------------------------------------------------


def test_xiaoji_fires_when_equipment_is_taken_by_snatch():
    """被【顺手牵羊】拿走装备 ⇒ 摸 2 张（票 07 §验收 2）。"""
    snatch, weapon, filler = (
        _cards("snatch")[0],
        _cards("crossbow")[0],
        _cards("peach")[0],
    )
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(snatch, filler)), SeatSpec(equip=(weapon,), hero="sunshangxiang")],
        deck=_deck_excluding(snatch, weapon, filler),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)

    _advance(
        engine,
        [Scripted(_play_phase_player(snatch, seat=0)), Scripted()],
        lambda e: _settled(e, weapon, from_zone="equip") and weapon in _hand(e, 0),
    )

    assert ("equip", "hand", "LOSE") in _moves_of(engine, weapon), "装备被拿走"
    assert not engine.state.player(1).equip, "装备区那张没了"
    assert len(_drawn_to(_after(engine, weapon), 1)) == 2, "枭姬摸 2 张"


def test_xiaoji_fires_on_replacement_even_though_the_equipment_is_not_discarded():
    """**顶替**（同槽先旧后新）触发【枭姬】：旧装备那条移动算失去（票 07 §验收 2 / R6-Q2）。

    座位 0 的装备区已有一匹进攻马，自己再使用同槽的另一匹进攻马 ⇒ 旧装备**先失去**、
    新装备再置入。旧装备那条移动的 ``reason`` 是 ``LOSE``（不是弃置），判定仍只看区域。

    **移动同时落地、派发只一次**（票 03 / spec D5；票 04 起使用链 + 顶替合成一条操作、
    **三条**移动）：票 03 之前新装备的 ``PUT`` 要等旧装备的"失去后"（【枭姬】的提问）结算完
    才跑，记录流里那张摸牌因此夹在两条 ``card_move`` 中间；现在它们同属一个操作 ⇒ 走到
    "旧装备进弃牌堆"那一刻时**新装备已经入槽**，【枭姬】的提问发生在全部移动之后。两条移动的
    **物理次序仍是先旧后新**，见
    ``test_replacing_an_equipment_is_one_operation_of_three_moves_and_one_dispatch``。
    """
    old_horse, new_horse = _cards("chitu")[0], _cards("dawan")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(new_horse,), equip=(old_horse,), hero="sunshangxiang"),
            SeatSpec(),
        ],
        deck=_deck_excluding(old_horse, new_horse),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)

    _advance(
        engine,
        [Scripted(_play_phase_player(new_horse, seat=0)), Scripted()],
        lambda e: old_horse in e.state.discard,
    )

    assert ("equip", "discard", "LOSE") in _moves_of(engine, old_horse), "顶替 = 旧装备失去"
    assert old_horse in engine.state.discard, "旧装备进了弃牌堆"
    assert new_horse in engine.state.player(0).equip, (
        "票 03：两条移动同时落地 —— 旧装备失去时新装备已在装备区（派发在它们之后）"
    )
    _advance(
        engine,
        [Scripted(), Scripted()],
        lambda e: new_horse in e.state.player(0).equip and not e._move_pending,
    )
    assert new_horse in engine.state.player(0).equip, "新装备置入"
    # MOVE_AFTER 载荷的首条兼容字段 = 使用链的第一条（新装备 手牌 → 处理区），故按它取
    # "这次派发之后"的记录（旧装备那条在操作的第 2 步、不是首条）。
    assert len(_drawn_to(_after(engine, new_horse), 0)) == 2, "枭姬摸 2 张"


def test_xiaoji_fires_once_per_equipment_card_lost_in_the_same_move():
    """**一次移动失去两张装备** ⇒ 触发**两次**【枭姬】，共摸 4 张（D-8，官方明确）。

    牌面是"当你失去装备区里的**一张**牌后"⇒ 逐张触发，而一次弃置搬的是一**批**牌。
    《官方规则集》「依次」条的原文举例：「装备区里有 X 张牌的主公孙尚香……一次性弃置所有
    的牌，然后至多可以发动 X 次【枭姬】摸 2X 张牌」。故触发次数 = 这次失去的**张数**，
    不是"这次移动"。
    """
    horse, horse2 = _cards("chitu")[0], _cards("dawan")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(equip=(horse, horse2), hero="sunshangxiang"), SeatSpec()],
        deck=_deck_excluding(horse, horse2),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    engine.move_in_frame(
        None,
        engine.state.refs((horse, horse2)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=0,
    )

    _advance(engine, [Scripted(), Scripted()], lambda e: not e._move_pending)

    assert not engine.state.player(0).equip, "两张装备都进了弃牌堆"
    assert _xiaoji_asks(engine) == 2, "两张装备 ⇒ 恰好两问（第 1 张是『是否发动』，第 2 张是再来一次）"
    assert len(_drawn_to(engine.records, 0)) == 4, "两张装备各触发一次 ⇒ 摸 2×2 张"


def test_xiaoji_keeps_activating_after_a_qingjian_ask_suspends_mid_draws():
    """嵌套挂起（票 25）：【枭姬】逐张发动时，第二张的摸牌触发【清俭】⇒ 外层接着跑完。

    形状：外层的"失去装备"派发已经挂在栈上，续跑里【枭姬】摸牌（内层）又触发清俭发问。
    旧单槽实现会让内层覆盖外层（外层的"第二张还要不要发动"永久丢失）；改成栈之后，
    栈顶是内层、栈底是外层，内层答完再续外层。判据 = 两张装备仍各触发一次、共摸 4 张。

    清俭是**授予**给孙尚香的：当前内容里没有同时持这两个技能的武将，本用例是**机制级**
    构造（同"失去装备 + 清俭"的嵌套形状），不声称对局里可达。
    """
    horse, horse2 = _cards("chitu")[0], _cards("dawan")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(equip=(horse, horse2), hero="sunshangxiang"), SeatSpec()],
        deck=_deck_excluding(horse, horse2),
        turn_seat=0,
    )
    state.player(0).granted_skills.append("hero.jie_xiahoudun.qingjian")
    engine = Engine.from_state(state, seed=7)
    qingjian: list = []

    def pass_qingjian(query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == (
            "hero.jie_xiahoudun.qingjian"
        ):
            qingjian.append(query)
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
        return None

    engine.move_in_frame(
        None,
        engine.state.refs((horse, horse2)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=0,
    )

    # 内层（清俭的那次摸牌派发）必须排在栈顶、外层（丢弃装备）在栈底：续跑先内层、
    # 再回到外层继续"第二张要不要发动"。
    _advance(engine, [Scripted(pass_qingjian), Scripted()], lambda e: len(e._move_pending) == 2)
    assert len(engine._move_pending) == 2, "外层（弃装备）+ 内层（枭姬摸牌）都挂起了"
    inner = engine._move_pending[-1].event
    outer = engine._move_pending[-2].event
    assert inner.to_zone.zone is Zone.HAND, "栈顶 = 内层的摸牌派发"
    assert outer.to_zone.zone is Zone.DISCARD, "栈底 = 外层的弃装备派发"

    _advance(
        engine,
        [Scripted(pass_qingjian), Scripted()],
        lambda e: not e._move_pending,
    )

    assert _xiaoji_asks(engine) == 2, "两张装备各一次『是否发动』"
    # 同一帧 + 同一时机的发动答案按帧内缓存（与 ``ask_option`` 的范围键是另一条轴），
    # 故第二张的摸牌复用第一次的 Pass、不再发问；本用例只关心外层有没有接着跑完。
    assert len(qingjian) == 1, "清俭的发动询问发生一次，内层据此挂起"
    assert len(_drawn_to(engine.records, 0)) == 4, "内层答完后外层继续 ⇒ 两张装备共摸 4 张"
    assert not engine._move_pending, "两层都续跑完，挂起栈清空"


def test_xiaoji_lets_the_owner_stop_after_the_first_card():
    """「至多 X 次」的出口：第 2 张那一问答「放弃」⇒ 不再摸（票 23 评审补的断言）。

    牌面写"至多可以发动 X 次"，故放弃是**玩家能选的**，不是"一律全发动"。三张装备时：
    第 1 问（派发环的"是否发动"）答发动 ⇒ 摸 2；第 2 问答放弃 ⇒ 停；第 3 张不再问。
    """
    horses = (_cards("chitu")[0], _cards("dawan")[0], _cards("dilu")[0])
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(equip=horses, hero="sunshangxiang"), SeatSpec()],
        deck=_deck_excluding(*horses),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    engine.move_in_frame(
        None,
        engine.state.refs(horses),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=0,
    )

    def decline_the_repeat(query):
        if query.kind == "SELECT_OPTION":
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
        return None

    _advance(
        engine,
        [Scripted(decline_the_repeat), Scripted()],
        lambda e: not e._move_pending,
    )

    assert _xiaoji_asks(engine) == 2, "第 1 问答发动、第 2 问答放弃 ⇒ 停在第 2 问"
    assert len(_drawn_to(engine.records, 0)) == 2, "放弃后再也不摸（只拿了第 1 张的 2 张）"


def test_xiaoji_counts_each_of_two_separate_moves_in_the_same_frame():
    """同一帧里**两次**独立的失去（【寒冰剑】逐张弃两张）各算一次（票 23 评审的回归）。

    逐张触发的游标若只按技能 id 分桶，第二次移动会读到第一次的游标（`done >= total`）
    而静默不摸；按"这批牌的 id"分桶后两次都会摸。
    """
    horse, horse2 = _cards("chitu")[0], _cards("dawan")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(equip=(horse, horse2), hero="sunshangxiang"), SeatSpec()],
        deck=_deck_excluding(horse, horse2),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    for card in (horse, horse2):
        engine.move_in_frame(
            None,
            engine.state.refs((card,)),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=0,
            actor=0,
        )
        _advance(engine, [Scripted(), Scripted()], lambda e: not e._move_pending)

    assert _xiaoji_asks(engine) == 2, "两次移动各一问"
    assert len(_drawn_to(engine.records, 0)) == 4, "两次各摸 2 张"


def test_xiaoji_ignores_equipment_entering_the_equip_zone():
    """装备从手牌进入装备区**不**触发【枭姬】（票 07 §验收 2 的反面对照）。

    用手牌里的装备牌装备：两条移动是手牌 → 处理区 → 装备区，``from_zone`` 都不是装备区；
    摸牌阶段那两张更不是失去 ⇒ 一条 ``MOVE_AFTER`` 都不该有。
    """
    weapon = _cards("crossbow")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(weapon,), hero="sunshangxiang"), SeatSpec()],
        deck=_deck_excluding(weapon),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)

    _advance(
        engine,
        [Scripted(_play_phase_player(weapon, seat=0)), Scripted()],
        lambda e: e.state.player(0).equip and weapon in e.state.player(0).equip,
    )

    assert weapon in engine.state.player(0).equip, "装备进了装备区"
    assert [entry[0] for entry in _moves_of(engine, weapon)] == ["hand", "processing"], (
        "两条移动的来源都不是装备区"
    )
    assert _drawn_to(_after(engine, weapon), 0) == [], "装备进场不是失去 ⇒ 枭姬没摸牌"


def test_xiaoji_does_not_fire_when_another_seat_loses_equipment():
    """【枭姬】写的是"**你**失去装备区里的一张牌"：别人掉装备不关持有者的事（票 14 §2）。

    与【连营】同一处越界：触发判据必须落在"失去牌的那个座位 == 技能持有者"。
    """
    filler, weapon = _cards("peach")[0], _cards("crossbow")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="sunshangxiang", hand=(filler,)), SeatSpec(equip=(weapon,))],
        deck=_deck_excluding(filler, weapon),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    engine.move_in_frame(
        None,
        engine.state.refs((weapon,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=1,
        actor=1,
    )
    _advance(engine, [Scripted(), Scripted()], lambda e: _settled(e, weapon, from_zone="equip") and not e._move_pending)

    assert ("equip", "discard", "DISCARD") in _moves_of(engine, weapon), "座位 1 掉了装备"
    assert _drawn_to(_after(engine, weapon), 0) == [], "不是孙尚香失去的牌 ⇒ 枭姬不摸"
    assert _hand(engine, 0) == (filler,), "孙尚香的手牌一张没动"


# ---------------------------------------------------------------------------
# 帧外收尾移动也经同一个移动入口（code-review C1）
# ---------------------------------------------------------------------------


def _judge_card_left_for_processing(engine, card_id: int) -> bool:
    """延时锦囊那次帧外收尾移动已经落进记录流（判定区 → 处理区）。"""
    return ("judge", "processing", "LOSE") in _moves_of(engine, card_id)


def test_a_delayed_trick_leaving_the_judge_zone_dispatches_move_after():
    """判定阶段循环的帧外收尾移动也派发"失去牌后"（code-review C1）。

    局面上有 D 族提供者（座位 1 的陆逊）时，延时锦囊 JUDGE→PROCESSING 这次移动必须落
    一条 ``MOVE_AFTER`` 记录。票 07 把这三处帧外直调点登记为范围外缺口；C1 把
    ``Engine._move_cards`` 收口到 :meth:`Engine.move_in_frame` 后，这一处不再绕开移动入口。
    """
    indulgence = _cards("indulgence")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(judge=(indulgence,)), SeatSpec(hero="luxun")],
        deck=_deck_excluding(indulgence),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)

    _advance(
        engine,
        [Scripted(), Scripted()],
        lambda e: _judge_card_left_for_processing(e, indulgence),
    )

    assert indulgence in _move_after_cards(engine), (
        "判定区 → 处理区（帧外收尾）也经移动入口派发失去牌后"
    )


def test_the_judge_zone_move_stays_silent_without_a_move_after_provider():
    """无提供者 ⇒ 本次帧外移动零派发（票 07 §验收 3；M2 的 34 条基准逐字节不变）。"""
    indulgence = _cards("indulgence")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(judge=(indulgence,)), SeatSpec()],
        deck=_deck_excluding(indulgence),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)

    _advance(
        engine,
        [Scripted(), Scripted()],
        lambda e: _judge_card_left_for_processing(e, indulgence),
    )

    assert indulgence not in _move_after_cards(engine), "无提供者 ⇒ 一个时机事件都不发"


# ---------------------------------------------------------------------------
# 重入不重放移动（code-review 复核）：挂起后恢复恰一条 `card_move`、零同区 delta
# ---------------------------------------------------------------------------


def _same_zone_moves(engine) -> list[tuple[str, str]]:
    """记录流里 ``from_zone == to_zone`` 的 ``card_move``（**幻影 delta** 的形状）。"""
    return [
        (record.from_zone.zone.value, record.to_zone.zone.value)
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.from_zone == record.to_zone
    ]


class _AutoActivate:
    """整局随机驱动：技能一律发动、可选选牌取第一项、其余可选一律放弃。

    与基准录制用的随机参与者不同——这里要的是**确定性地**走到底，好让"钩子提问把移动
    挂起"这件事必然发生；判据只读记录流，故应答策略不进入被测行为。
    """

    def respond(self, query):
        for action in query.legal_actions:
            if getattr(action, "kind", None) == "ActivateSkill":
                return action
        for action in query.legal_actions:
            if getattr(action, "kind", None) == "SelectCards":
                return action
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def test_a_move_that_suspends_on_move_after_is_not_replayed_when_it_resumes():
    """``MOVE_AFTER`` 钩子提问而挂起、恢复后**不得重放 ``move_card``**（code-review 复核）。

    钩子（承载帧上的移动触发【连营】的"是否发动"）把控制权交还驱动循环之后，
    ``_flush_pending_move`` 先消费应答并清掉挂起状态；承载帧上的效果游标随即**原地重入**
    同一个 op，op 于是再调一次 :meth:`~sgs.engine.game.Engine.move_in_frame`。
    那一次**不是新的移动**（牌已在处理区）：第二遍 ``move_card`` 只记下一条
    ``processing → processing`` 的幻影 delta——"这次移动已经发生"必须比"挂起状态还在"
    活得更久。判据机械：挂起时已经落地的 ``card_move`` 序列在续跑后**逐条不变**（没有多出
    一条，也没有任何 ``from_zone == to_zone`` 的记录）。

    票 04 起"使用一张牌"是**一条操作**（``手牌 → 处理区 → 弃牌堆``），派发在最终落点之后，
    故挂起时这条操作的两条移动都已经落地；这不是判据放宽，而是被测形状变了（票 03 的
    「票 04 必须知道的」(a)/(c)）——"不重放"仍由"续跑前后序列逐条相同"钉住。

    局面取 M3 基准同款的**多武将局**（含座位 0 的陆逊【连营】，它是 D 族提问的提供者），
    故本用例钉住的是基准里真实出现过的缺陷路径，而不是只在测试里成立的形状。
    """
    # 种子 63 → 26（W5-02b）：借刀裸候选收回 / 转化清单进借刀窗口后，63 那局的对局走向
    # 改变，"承载帧上挂起"不再出现；按本仓纪律**重新选种**而不是放宽判据：26 在同样四名
    # 武将下仍走到挂起，且记录条数更少（632）。判据一字未改。
    # 更早的注释（保留来历）：种子 63 是**在当前实现下**仍能走到"承载帧上挂起"的那个
    # （原用 76）。76 依赖【遗计】在**别人**受伤时也触发（那是 bug，本轮已修）来把局面推成
    # "陆逊手牌见底、连营提问"；修掉之后同一颗种子的对局走向变了，承载帧挂起不再出现——
    # 测试会在 `_advance` 的步数上限后读到 `_move_pending` 为空而以 TypeError 假红。
    # 换种子保住了这条判据针对的**回归路径**（挂起后不得重放 move_card / 幻影 delta）。
    engine = Engine.new_game(
        seed=26,
        pack=PACK,
        heroes=("guojia", "caocao", "simayi", "luxun"),
        rule_config=RuleConfig(player_count=4),
    )
    players = [_AutoActivate() for _ in range(4)]

    def suspended_on_a_carried_frame(candidate) -> bool:
        if not candidate._move_pending:
            return False
        pending_frame = candidate._move_pending[-1].carrying
        return pending_frame is not None and pending_frame.frame_id != 0

    _advance(engine, players, suspended_on_a_carried_frame)

    key = engine._move_pending[-1].key
    card_id = key[1][0]
    moved = _moves_of(engine, card_id)
    assert moved, f"挂起前这次移动已经落地：{moved}"
    assert engine.pending is not None and engine.pending.kind == "SKILL_ACTIVATION", (
        "钩子的『是否发动』把这次移动挂起"
    )

    # 恢复：先让驱动循环消费那条应答，再推进承载帧——这是重放的充分条件。
    engine.submit(players[engine.pending.actor].respond(engine.pending))
    engine._step()

    assert _moves_of(engine, card_id) == moved, (
        f"同一次操作只搬一遍：重入不是第二次移动（{moved} → {_moves_of(engine, card_id)}）"
    )
    assert _same_zone_moves(engine) == [], "重入不得留下 processing → processing 之类的幻影 delta"
    assert not engine._move_pending, "挂起状态已经收尾"


# ---------------------------------------------------------------------------
# 死亡奖惩的弃置也派发"失去牌后"（票 33：主公杀忠臣 ⇒ 主公弃置所有牌）
# ---------------------------------------------------------------------------
#
# 判据是**来源区**（手牌 / 装备区），不是技能名、也不是"这次弃置是谁发起的"：
# 主公是**存活角色**，`_lord_discards_everything` 的弃置是规则动作，故它经移动入口
# （`Engine.move_in_frame`，承载帧 = 死亡帧）派发 `MOVE_AFTER`——与弃牌阶段、判定收尾、
# 装备顶替同一条判据。阵亡者**自己**的区域清空仍是帧外直调（死者一侧维持现状，裁定见
# `开发文档/06` §5「程序化约定与偏离一手」）。


def _lord_kills_loyalist(*, hero: str, hand=(), equip=(), dead_hand=()):
    """5p 身份局：座位 0 = 主公（``hero``）、座位 1 = 忠臣；主公杀死忠臣。

    死亡用受控入口 ``support.declare_death``（同 ``tests/test_victory.py``）：本族要钉的是
    "奖惩的弃置派不派发"，濒死 / 伤害链本身不是被测面。
    """
    seats = [
        SeatSpec(hp=3, hand=tuple(hand), equip=tuple(equip), hero=hero, identity=Identity.LORD),
        SeatSpec(hand=tuple(dead_hand), identity=Identity.LOYALIST),
        SeatSpec(identity=Identity.REBEL),
        SeatSpec(identity=Identity.REBEL),
        SeatSpec(identity=Identity.RENEGADE),
    ]
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=_deck_excluding(*hand, *equip, *dead_hand),
        rule_config=RuleConfig(player_count=5),
    )
    engine = Engine.from_state(state, seed=7)
    declare_death(engine, 1, killer=0)
    return engine


def _five_players(handler=None) -> list:
    """5 个座位各自的应答脚本：座位 0（主公）挂被测钩子的应答，其余走缺省。"""
    return [Scripted(handler), Scripted(), Scripted(), Scripted(), Scripted()]


def _moves_touching(engine, card_id: int) -> list:
    """记录流里**含** ``card_id`` 的 ``card_move``（一次搬一批时 ``_moves_of`` 读不到）。"""
    return [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and any(card.card_id == card_id for card in record.cards)
    ]


def _timing_records(engine, timing: Timing) -> list:
    """记录流里 ``timing`` 的全部 ``timing`` 记录（重入不得多发一条）。"""
    return [
        record
        for record in engine.records
        if record.kind == "timing" and record.timing is timing
    ]


def _queries(engine, kind: str, *, skill_id: str | None = None, prefix: str | None = None) -> list:
    """记录流里某类询问的 ``query``；按 ``skill_id`` **精确**（``skill_id``）或**前缀**（``prefix``）筛。

    发动询问按技能 id 精确认（``hero.<武将>.<短 id>``）；逐座选人那类询问的 id 带
    ``:seat:<n>`` 后缀，故按前缀认。两种筛选共用同一趟扫描，"问了几次"只有一个读法。
    """
    found: list = []
    for record in engine.records:
        if record.kind != "query" or record.query.kind != kind:
            continue
        actual = str(getattr(record.query, "skill_id", ""))
        if skill_id is not None and actual != skill_id:
            continue
        if prefix is not None and not actual.startswith(prefix):
            continue
        found.append(record.query)
    return found


def _pick_our_own_seat(query):
    """界【连营】座位多选那一步只点座位 0（主公会自己摸）。

    选人询问的 ``skill_id`` 是 ``<短 id>:seat``（table-ux-overhaul 票 13 起一次问齐），
    故按前缀认；发动询问交给 :class:`Scripted` 的缺省逻辑（``_activate``）——本问只钉
    "那一问之后选谁"。
    """
    if query.kind == "SELECT_OPTIONS" and str(getattr(query, "skill_id", "")).startswith(
        "lianying:seat"
    ):
        return SelectOptions(choices=("seat:0",), answers_seq=query.seq)
    return None


def _assert_penalty_discard(
    engine, card_id: int, *, seat: int, from_zone: Zone, skill_id: str, draws: int
):
    """奖惩弃置的共同判据：恰一条 ``card_move``、恰一条 ``DEATH_ON``、恰一次发动询问、钩子摸了牌。

    两条技能用例共用这一份（各自技能特有的断言留在用例里）：这样"挂起 → 应答 → 续跑"
    的幂等（`CODING_STANDARDS.md` §3）在两族上钉的是同一组读数。``seat`` 是**失去牌 /
    收下摸牌**的座位（本组用例里恒为主公座位 0，但显式传，不在 helper 里藏"主公 = 0"）。
    """
    moves = _moves_touching(engine, card_id)
    assert len(moves) == 1, f"这次失去恰一条 card_move（挂起续跑不重放搬牌）：{moves}"
    assert (moves[0].from_zone.zone, moves[0].to_zone.zone, moves[0].reason) == (
        from_zone,
        Zone.DISCARD,
        MoveReason.DISCARD,
    ), "奖惩的弃置仍是来源区 → 弃牌堆 / 弃置"
    assert len(_timing_records(engine, Timing.DEATH_ON)) == 1, (
        "奖惩里挂起、续跑回来不重发 DEATH_ON 时机记录"
    )
    assert len(_queries(engine, "SKILL_ACTIVATION", skill_id=skill_id)) == 1, (
        "只问一次，续跑不重问"
    )
    assert card_id in _move_after_cards(engine), "这次弃置派发了『失去牌后』"
    assert len(_drawn_to(_after(engine, card_id), seat)) == draws, f"{skill_id} 的摸牌数"


def test_lianying_fires_when_the_lord_kills_a_loyalist_and_loses_the_whole_hand():
    """主公杀忠臣 ⇒ 主公弃置所有手牌 = **一次"失去牌后"**（票 33 §现象）。

    旧行为：`_lord_discards_everything` 直接调 ``move_card``，只记 delta、不派发
    ``MOVE_AFTER`` ⇒ 界陆逊的【连营】整条静默（实机 seed=7032 的 seq 3245 之后没有任何
    ``lianying`` 询问）。判据读**记录流**：弃置之后的发动询问 + 那次"牌堆 → 主公手牌"的摸牌。

    同时钉住挂起 / 续跑的三条纪律（`CODING_STANDARDS.md` §3）：这唯一一条 ``card_move``、
    唯一一条 ``DEATH_ON`` 记录、唯一一次发动询问与唯一一次逐座选人；以及死者一侧的 Ⅰ.a
    维持现状（那张牌照样搬走，但一条 ``MOVE_AFTER`` 都不派发）。
    """
    peach, dead_card = _cards("peach")[0], _cards("peach")[1]
    engine = _lord_kills_loyalist(hero=JIE_LUXUN, hand=(peach,), dead_hand=(dead_card,))
    players = _five_players(_pick_our_own_seat)

    _advance(engine, players, lambda e: e.pending is not None)

    assert engine.pending is not None and engine.pending.kind == "SKILL_ACTIVATION"
    assert engine.pending.skill_id == JIE_LIANYING, (
        "主公失去最后的手牌 ⇒ 界陆逊【连营】的『是否发动』出现在弃置之后"
    )

    _advance(engine, players, lambda e: not e.stack)

    _assert_penalty_discard(
        engine, peach, seat=0, from_zone=Zone.HAND, skill_id=JIE_LIANYING, draws=1
    )
    assert len(_queries(engine, "SELECT_OPTIONS", prefix="lianying:seat")) == 1, (
        "X = 1 ⇒ 座位多选只问一次"
    )
    assert len(engine.state.player(0).hand) == 1, "主公手牌从 0 变 1"
    dead_moves = _moves_touching(engine, dead_card)
    assert len(dead_moves) == 1, f"死者的牌恰搬一次（续跑不重搬）：{dead_moves}"
    assert dead_card not in _move_after_cards(engine), (
        "死者自己的区域清空不派发『失去牌后』（`开发文档/06` §5「程序化约定与偏离一手」的裁定）"
    )


def test_xiaoji_fires_when_the_lord_kills_a_loyalist_and_loses_the_equipment():
    """同形：界孙尚香当主公杀忠臣 ⇒ 弃置装备区那张 ⇒ 【枭姬】摸 2 张（票 33 §影响面）。

    判据落在**来源区**：这次移动的 ``from_zone`` 是装备区，去向与原因都不参与触发判据。
    """
    horse = _cards("chitu")[0]
    engine = _lord_kills_loyalist(hero=JIE_SUNSHANGXIANG, equip=(horse,))
    players = _five_players()

    _advance(engine, players, lambda e: e.pending is not None)

    assert engine.pending is not None and engine.pending.kind == "SKILL_ACTIVATION"
    assert engine.pending.skill_id == JIE_XIAOJI, (
        "主公失去装备区里的牌 ⇒ 界孙尚香【枭姬】的『是否发动』出现在弃置之后"
    )

    _advance(engine, players, lambda e: not e.stack)

    _assert_penalty_discard(
        engine, horse, seat=0, from_zone=Zone.EQUIP, skill_id=JIE_XIAOJI, draws=2
    )
    assert not engine.state.player(0).equip, "装备区那张没了"


def test_the_penalty_moves_every_frozen_group_once_when_a_later_group_suspends():
    """**游标承重**的用例（票 33 评审补的；票 10 改成整批一条操作后的形状）：
    手牌组先搬完、装备区那张随后（同一操作内），整批派发里的【枭姬】询问挂起 ⇒ 续跑不重搬手牌组。

    票 33 时是"挂起发生在**后面**那一组（装备区）"；票 10 起三区是**一条操作**，两组的
    ``card_move`` 先全部落地、``MOVE_AFTER`` 只在整批之后派发一次，挂起发生在那次派发上。
    冻结的分组与 ``_LORD_PENALTY_MOVED`` 游标仍须承重：若删掉游标从头再来，手牌组会再搬
    一遍——而 ``_OPERATION_CURSOR`` 只记**最近一次**移动，兜不住更早的组，于是那张牌会在
    弃牌堆里被"再搬一次"、留下 ``discard → discard`` 的幻影 delta。
    判据 = 手牌恰一条 ``card_move``、无同区 delta、组序仍是 手牌 → 装备区（逐来源区各一条）。
    """
    peach, horse = _cards("peach")[0], _cards("chitu")[0]
    engine = _lord_kills_loyalist(
        hero=JIE_SUNSHANGXIANG, hand=(peach,), equip=(horse,)
    )
    players = _five_players()

    _advance(engine, players, lambda e: e.pending is not None)
    assert engine.pending is not None and engine.pending.kind == "SKILL_ACTIVATION"
    assert engine.pending.skill_id == JIE_XIAOJI, "整批派发里【枭姬】的询问（装备区那一步的失去）"

    _advance(engine, players, lambda e: not e.stack)

    hand_moves = _moves_touching(engine, peach)
    assert len(hand_moves) == 1, f"手牌组只搬一次：{hand_moves}"
    assert len(_moves_touching(engine, horse)) == 1, "装备组也只搬一次"
    assert hand_moves[0].seq < _moves_touching(engine, horse)[0].seq, (
        "组序仍是 手牌 → 装备区（每条来源区各一条 delta）"
    )
    assert _same_zone_moves(engine) == [], "重入不得留下 discard → discard 之类的幻影 delta"
    assert engine.state.player(0).equip == [], "装备区被清空"
    assert peach not in engine.state.player(0).hand, "手牌组那张已经进了弃牌堆"
    # 整批只有一条 MOVE_AFTER（票 10）：兼容字段 `cards` 取**首条移动**（手牌组那张）。
    assert len(_drawn_to(_after(engine, peach), 0)) == 2, "枭姬仍摸 2 张"
    assert len(engine.state.player(0).hand) == 2, "手牌 = 【枭姬】摸回来的那两张"


# ---------------------------------------------------------------------------
# 票 03：一次操作 = 一个事件 = 一次 `MOVE_AFTER` 派发
#
# 入口有两种：一次 ``move_in_frame`` 调用（含跨区分组）自动是一个操作；
# ``Engine.begin_operation`` / ``end_operation`` 把**多次**调用登记进同一条操作。
# 单移动操作与票 07 逐字段相同，多段站点（制衡 / 丈八 / 顶替 / 阵亡清区）只派发一次。
# ---------------------------------------------------------------------------


def _inject_move_after_skill(skill_id: str, handler, *, locked: bool, condition=None):
    """注入一条 **test-only** 的 ``MOVE_AFTER`` 技能，返回 restore。

    样板 = ``tests/test_hero_jie_qun.py`` 的 ``_kill_on_discard``：整体替换 ``CATALOG``
    （实例解析的内容键缓存按表身份作废），恢复时再换回去。产品代码不为测试加分支。
    """
    from types import MappingProxyType

    from sgs.effects import CarrierKind
    from sgs.skills import Hook, SkillDef
    from sgs.skills import catalog as catalog_module

    definition = SkillDef(
        skill_id=skill_id,
        locked=locked,
        carrier=CarrierKind.HERO,
        hooks=(Hook(Timing.MOVE_AFTER, handler=handler, condition=condition),),
    )
    saved = catalog_module.CATALOG
    catalog_module.CATALOG = MappingProxyType({**saved, skill_id: definition})

    def restore() -> None:
        catalog_module.CATALOG = saved

    return restore


def _capture_payloads() -> tuple[list, object]:
    """grant 一条只记录载荷的锁定钩子：返回 ``(captured, restore)``。"""
    from sgs.skills import move_event

    captured: list = []

    def handler(host, frame):
        event = move_event(frame)
        if event is not None:
            captured.append(event)
        return None

    return captured, _inject_move_after_skill(CAPTURE, handler, locked=True)


def _drain(engine) -> None:
    """把内联派发的挂起全部跑完（构造局面里没有脚本玩家，直接续跑）。"""
    while engine._move_pending:
        engine._flush_pending_move()


def test_a_single_move_keeps_the_same_payload_fields_and_gains_one_operation_step():
    """单移动 = 一个操作一条移动：既有字段逐字段不变，新载荷另带 ``operation``。

    票 03 的硬约束：单移动操作与票 07 **逐字节相同**。故这里钉两件事：
    ① ``MoveEvent`` 的七个兼容字段（``cards`` / ``from_zone`` / ``to_zone`` / ``reason`` /
    ``owner`` / ``after_holder`` / ``actor`` / ``to_top``）与那次移动的实参一致；
    ② ``operation.moves`` 恰一条、逐字段等于这些兼容字段（新键是额外帧私有）。
    """
    card = _cards("peach")[0]
    captured, restore = _capture_payloads()
    try:
        state = build_state(
            pack=PACK,
            seats=[SeatSpec(hand=(card,)), SeatSpec()],
            deck=_deck_excluding(card),
            turn_seat=0,
        )
        state.player(0).granted_skills.append(CAPTURE)
        engine = Engine.from_state(state, seed=7)
        engine.move_in_frame(
            None,
            engine.state.refs((card,)),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=0,
            actor=0,
        )
        _drain(engine)
    finally:
        restore()

    assert len(captured) == 1, f"一次移动恰一次派发：{captured}"
    event = captured[0]
    assert event.cards == (engine.state.card(card),)
    assert event.from_zone == ZoneRef(Zone.HAND, 0)
    assert event.to_zone == ZoneRef(Zone.DISCARD)
    assert event.reason is MoveReason.DISCARD
    assert event.owner == 0
    assert event.after_holder is None
    assert event.actor == 0
    assert event.to_top is False

    operation = event.operation
    assert operation is not None, "引擎必须填操作载荷（票 03）"
    assert len(operation.moves) == 1, "单移动操作恰一条 MoveStep"
    step = operation.moves[0]
    assert (step.cards, step.from_zone, step.to_zone, step.reason, step.owner) == (
        event.cards,
        event.from_zone,
        event.to_zone,
        event.reason,
        event.owner,
    ), "首条移动的兼容字段与 MoveStep 同源"
    assert (step.actor, operation.actor) == (event.actor, event.actor)
    assert [record.cards[0].card_id for record in _move_after_records(engine)] == [card], (
        "单移动仍恰一条 MOVE_AFTER 时机记录，载荷仍是那张牌"
    )


def test_a_move_call_across_two_source_zones_is_one_operation_of_two_steps():
    """跨来源区（手牌 + 装备区）**一次调用** ⇒ 一个操作、两条移动、一次派发。

    票 03 的入口 a：``_move_in_frame_by_zone`` 的每条分组移动是操作里的**一条**
    ``MoveStep``；载荷的 ``operation.moves`` 两条都在，``MOVE_AFTER`` 只派发一次
    （首条兼容字段 = 第一组的牌）。
    """
    hand_card, equip_card = _cards("peach")[0], _cards("chitu")[0]
    captured, restore = _capture_payloads()
    try:
        state = build_state(
            pack=PACK,
            seats=[SeatSpec(hand=(hand_card,), equip=(equip_card,)), SeatSpec()],
            deck=_deck_excluding(hand_card, equip_card),
            turn_seat=0,
        )
        state.player(0).granted_skills.append(CAPTURE)
        engine = Engine.from_state(state, seed=7)
        control = engine.move_in_frame(
            None,
            engine.state.refs((hand_card, equip_card)),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=0,
            actor=0,
        )
        _drain(engine)
    finally:
        restore()

    assert control is None, "一次调用跑完就返回 None"
    assert hand_card in engine.state.discard and equip_card in engine.state.discard
    assert len(captured) == 1, f"跨区两批 = 一个操作、一次派发：{captured}"
    event = captured[0]
    steps = event.operation.moves
    assert [step.card_ids for step in steps] == [(hand_card,), (equip_card,)], (
        "载荷里两条移动都在（来源区首次出现的先后）"
    )
    assert [step.from_zone.zone for step in steps] == [Zone.HAND, Zone.EQUIP]
    assert event.cards == (engine.state.card(hand_card),), "首条兼容字段 = 第一组"
    assert [record.cards[0].card_id for record in _move_after_records(engine)] == [hand_card]


def test_zhiheng_discarding_a_hand_card_and_an_equipment_is_one_operation_of_two_steps():
    """**制衡**弃"一张手牌 + 一张装备" ⇒ 一个操作、两条移动、一次派发（不是两次"各 1 张"）。

    多段站点 = ``_move_by_source``（票 03 点名）：它按来源区逐组搬，票 03 之前每组各派发
    一次，钩子会把"弃一张手牌"与"弃一张装备"读成两次失去。
    """
    hand_card, equip_card = _cards("peach")[0], _cards("chitu")[0]
    captured, restore = _capture_payloads()
    try:
        state = build_state(
            pack=PACK,
            seats=[
                SeatSpec(hand=(hand_card,), equip=(equip_card,), hero="sunquan"),
                SeatSpec(),
            ],
            deck=_deck_excluding(hand_card, equip_card),
            turn_seat=0,
        )
        state.player(0).granted_skills.append(CAPTURE)

        def driver(query):
            if query.kind == QueryKind.PLAY_PHASE and query.actor == 0:
                # 预发动清单的复合动作：一次提交"弃哪两张"（W4-2）。
                return ActivateSkill(
                    skill_id=ZHIHENG,
                    picks=(hand_card, equip_card),
                    choices=(),
                    answers_seq=query.seq,
                )
            return None

        engine = Engine.from_state(state, seed=7)
        _advance(
            engine,
            [Scripted(driver), Scripted()],
            lambda e: hand_card in e.state.discard
            and equip_card in e.state.discard
            and not e.stack,
        )
    finally:
        restore()

    hits = [event for event in captured if event.reason is MoveReason.DISCARD]
    assert len(hits) == 1, f"两个来源区 = 一个操作；实得 {len(hits)} 次派发"
    event = hits[0]
    steps = event.operation.moves
    assert [step.from_zone.zone for step in steps] == [Zone.HAND, Zone.EQUIP]
    assert [step.card_ids for step in steps] == [(hand_card,), (equip_card,)]
    touching = [
        record
        for record in _move_after_records(engine)
        if [card.card_id for card in record.cards] in ([hand_card], [equip_card])
    ]
    assert len(touching) == 1, f"制衡这一次弃置恰一条 MOVE_AFTER 记录：{touching}"


def test_lianying_and_xiaoji_share_one_selection_face_on_a_cross_zone_discard():
    """**同一座**上同时有【连营】与【枭姬】：制衡弃光手牌 + 装备 ⇒ 一条操作、一次派发、
    **同一张选先面**；连营只一次，枭姬按**装备张数**逐张（选一次后再问 N−1 次）。

    形状（票 04 的构造测试；化身 / PvE 可造）：座位 0 = 孙权（制衡）+ 授予的【连营】【枭姬】，
    手牌 1 张、装备 2 件。制衡一次弃三张 ⇒ ``_move_by_source`` 把"手牌组"与"装备组"登记进
    **同一条操作**，``MOVE_AFTER`` 只派发一次（不是"手牌一次、装备一次"）：
    - 【连营】"失去**最后**的手牌" ⇒ 一次（手牌只丢 1 张、操作末态手牌为空）；
    - 【枭姬】"失去装备区里的**一张**牌" ⇒ 逐张，**两次**（两条装备在同一操作里）。
    首面里两条**同时**出现（都可放弃）；选连营后重估，枭姬还在面上、按剩余张数再问
    N−1 次——连营只问一次（"连营只一次"是"失去最后的手牌"这**一个**事实）。
    """
    hand_card, horse, horse2 = (
        _cards("peach")[0],
        _cards("chitu")[0],
        _cards("dawan")[0],
    )
    state = build_state(
        pack=PACK,
        seats=[
            # 手牌由 :func:`_seed_hand` 在出牌阶段开始时种下（"手里就这一张"必须精确）。
            SeatSpec(equip=(horse, horse2), hero="sunquan"),
            SeatSpec(),
        ],
        deck=_deck_excluding(hand_card, horse, horse2),
        turn_seat=0,
    )
    state.player(0).granted_skills.extend((LIANYING, XIAOJI))
    faces: list[frozenset[str]] = []
    zhiheng_submitted = False
    finished: list[bool] = []

    def driver(query):
        nonlocal zhiheng_submitted
        if query.kind == QueryKind.PLAY_PHASE and query.actor == 0:
            if zhiheng_submitted:
                # 制衡这一整段（弃置派发 + 制衡自己的摸牌）已经跑完，回到出牌阶段空闲点。
                finished.append(True)
                return next(action for action in query.legal_actions if isinstance(action, EndPhase))
            zhiheng_submitted = True
            return ActivateSkill(
                skill_id=ZHIHENG,
                picks=(hand_card, horse, horse2),
                choices=(),
                answers_seq=query.seq,
            )
        if query.kind == QueryKind.SKILL_ACTIVATION:
            ids = frozenset(
                action.skill_id
                for action in query.legal_actions
                if isinstance(action, ActivateSkill)
            )
            faces.append(ids)
            # 先连营（"失去最后的手牌"）后枭姬（逐张）；两条都在同一张面上。
            for wanted in (LIANYING, XIAOJI):
                for action in query.legal_actions:
                    if isinstance(action, ActivateSkill) and action.skill_id == wanted:
                        return action
        if query.kind == QueryKind.SELECT_OPTION:
            # 【枭姬】第 2 张起的"是否再发动一次"（``<技能>:again:<n>``）。
            for action in query.legal_actions:
                if isinstance(action, SelectOption):
                    return action
        return None

    engine, _players = _own_play_phase(state, (hand_card,))
    _advance(
        engine,
        [Scripted(driver), Scripted()],
        lambda e: bool(finished) and e.pending is None and not e._move_pending,
    )

    assert hand_card in engine.state.discard, "手牌那一组被弃置"
    assert horse in engine.state.discard and horse2 in engine.state.discard, "装备那一组被弃置"
    # 一条操作、一次派发：两条装备与那张手牌各恰一条 MOVE_AFTER 记录（同一载荷）。
    touching = [
        record
        for record in _move_after_records(engine)
        if [card.card_id for card in record.cards] == [hand_card]
    ]
    assert len(touching) == 1, f"制衡这一次弃置恰一条 MOVE_AFTER 记录：{touching}"
    # 同一张选先面：第一次面里连营 + 枭姬都在（都可放弃）；选连营后重估，面收窄成枭姬。
    assert faces, "派发必须问过一次技能面"
    assert faces[0] == frozenset((LIANYING, XIAOJI)), (
        f"连营与枭姬必须在**同一张**选先面上（一次操作一次派发）：{faces}"
    )
    assert any(face == frozenset((XIAOJI,)) for face in faces[1:]), (
        f"选连营后重估，枭姬仍在面上（它按装备张数逐张发动）：{faces}"
    )
    # 【枭姬】逐张：两件装备 = 两问（第 1 张『是否发动』+ 第 2 张『再来一次』）；
    # 【连营】只问一次（"失去最后的手牌"是一个事实，不是逐张）。
    assert _xiaoji_asks(engine) == 2, "两件装备 ⇒ 枭姬恰好两问"
    assert sum(1 for face in faces if LIANYING in face) == 1, "连营只问一次"
    # 摸牌账：连营 1 张 + 枭姬 2 次 × 2 张 + 制衡自己的 3 张。
    draws = _drawn_to(_after(engine, hand_card), 0)
    assert len(draws) == 1 + 2 * 2 + 3, f"连营一次 + 枭姬逐张 + 制衡摸三张：{draws}"


def test_a_serpent_spear_use_from_hand_and_ling_is_one_operation():
    """**丈八 + 锦帆**：一张手牌 + 一张「铃」当【杀】⇒ 来源跨区、但**同一个操作**。

    ``_move_virtual_sources`` 按来源区分组（手牌一组、武将牌上的铃一组），票 03 之前每组
    各派发一次；现在两条分组移动登记进同一条操作、派发一次（载荷里两条都在）。

    **牌的 id 是刻意挑的**：``virtual_sources`` 按 id 排序，故这里让**手牌那一组排在前面**
    （``peach[0]=4 < dodge[2]=25``）——于是"铃离开武将牌上"那一步是操作的**第二条**移动，
    【锦帆】③ 因此必须按**整条操作**读才看得见（票 03 的回归：只读首条兼容字段会漏掉这一步，
    检索同花色牌的强制段静默不发生）。这条用例把"一个操作、一次派发"与"③ 仍触发一次"
    一起钉住。
    """
    from sgs.skills import hero_card_zone_key
    from sgs.state import HeroCardZone

    spear = _cards("serpent_spear")[0]
    hand_card, ling = _cards("peach")[0], _cards("dodge")[2]
    assert hand_card < ling, "刻意的牌序：手牌那一组必须是操作的首条移动"
    captured, restore = _capture_payloads()
    try:
        state = build_state(
            pack=PACK,
            seats=[
                SeatSpec(hand=(hand_card,), equip=(spear,), hero="xing_ganning"),
                SeatSpec(),
            ],
            deck=_deck_excluding(spear, hand_card, ling),
            turn_seat=0,
        )
        key = hero_card_zone_key(0, "hero.xing_ganning.jinfan")
        state.player(0).hero_cards[key] = HeroCardZone(
            skill_id="hero.xing_ganning.jinfan", owner=0, cards=[ling]
        )
        state.player(0).granted_skills.append(CAPTURE)

        def attacker(query):
            if query.kind == QueryKind.PLAY_PHASE and query.actor == 0:
                # 转化候选已从 legal_actions 收回，按**清单**确认（W4-fix-2）。
                steps = query.transform_preactivations.get("equip.serpent_spear")
                if steps:
                    target = steps[-1].pool[0].options[0].removeprefix("seat:")
                    return ActivateSkill(
                        skill_id="equip.serpent_spear",
                        picks=(hand_card, ling),
                        choices=(f"seat:{target}",),
                        answers_seq=query.seq,
                    )
            return None

        engine = Engine.from_state(state, seed=7)
        _advance(
            engine,
            [Scripted(attacker), Scripted()],
            lambda e: hand_card in e.state.discard and ling in e.state.discard and not e.stack,
        )
    finally:
        restore()

    legs = [
        event
        for event in captured
        if len(event.operation.moves) == 2
        and {step.to_zone.zone for step in event.operation.moves} == {Zone.PROCESSING}
    ]
    assert len(legs) == 1, f"来源 → 处理区这一趟 = 一个操作、一次派发：{captured}"
    steps = legs[0].operation.moves
    assert [step.from_zone.zone for step in steps] == [Zone.HAND, Zone.HERO], (
        "来源跨手牌与手牌等价区（铃），按区分组但归属同一个操作（手牌那组在前）"
    )
    assert [step.card_ids for step in steps] == [(hand_card,), (ling,)], "载荷里两条来源都在"

    # 【锦帆】③ 按**整条操作**读：铃那一步虽排在第二条，仍要检索一张同花色的牌（恰好一次）。
    gains = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is MoveReason.PUT
        and record.from_zone.zone is Zone.DECK
        and record.to_zone.zone is Zone.HAND
        and record.to_zone.seat == 0
    ]
    assert len(gains) == 1, f"锦帆③ 恰触发一次（不是零次、也不是每步各一次）：{gains}"
    assert gains[0].cards[0].suit == engine.state.card(ling).suit, (
        "检索的那张按**铃自己的花色**取"
    )
    assert gains[0].cards[0].card_id != ling


def test_replacing_an_equipment_is_one_operation_of_three_moves_and_one_dispatch():
    """**顶替** = 一条操作里的三条移动（票 04 的 (c)）：新装备 ``手牌 → 处理区``、
    旧装备 ``LOSE`` → 弃牌堆、新装备 ``PUT`` → 装备区。

    物理次序仍是**先旧后新**（记录流里两条 ``card_move`` 的先后不变），``MOVE_AFTER`` 只派发
    **一次**、载荷带三条；这次派发会被【枭姬】的问句**挂起**，承载帧（``use_after_end``）
    续跑时**既不重派发、也不重搬**。

    票 04 之前外层没有"使用链操作"，故顶替自己那条操作只有两条移动；04a 把整条使用链开成
    一条操作之后 ``move_used_card_to_equip_zone`` 的 ``begin_operation`` **加入**了它 ⇒ 三条
    （正是票 03 「票 04 必须知道的」(c) 写下的形状）。
    """
    old_horse, new_horse = _cards("chitu")[0], _cards("dawan")[0]
    captured, restore = _capture_payloads()
    try:
        state = build_state(
            pack=PACK,
            seats=[
                SeatSpec(hand=(new_horse,), equip=(old_horse,), hero="sunshangxiang"),
                SeatSpec(),
            ],
            deck=_deck_excluding(old_horse, new_horse),
            turn_seat=0,
        )
        state.player(0).granted_skills.append(CAPTURE)
        engine = Engine.from_state(state, seed=7)
        _advance(
            engine,
            [Scripted(_play_phase_player(new_horse, seat=0)), Scripted()],
            lambda e: new_horse in e.state.player(0).equip and not e._move_pending,
        )
    finally:
        restore()

    ops = [event for event in captured if len(event.operation.moves) == 3]
    assert len(ops) == 1, f"顶替 = 一个操作：{[[s.to_zone for s in e.operation.moves] for e in captured]}"
    event = ops[0]
    assert [
        (step.card_ids, step.from_zone.zone, step.to_zone.zone, step.reason)
        for step in event.operation.moves
    ] == [
        ((new_horse,), Zone.HAND, Zone.PROCESSING, MoveReason.USE),
        ((old_horse,), Zone.EQUIP, Zone.DISCARD, MoveReason.LOSE),
        ((new_horse,), Zone.PROCESSING, Zone.EQUIP, MoveReason.PUT),
    ], "使用链 + 顶替的三条移动都在载荷里（首条 = 手牌 → 处理区）"
    assert event.cards == (engine.state.card(new_horse),), "首条兼容字段 = 使用链的第一条"

    # 记录流的次序仍是先旧后新（两条 card_move 各自一条）。
    assert _moves_of(engine, old_horse) == [("equip", "discard", "LOSE")]
    assert _moves_of(engine, new_horse) == [
        ("hand", "processing", "USE"),
        ("processing", "equip", "PUT"),
    ]
    old_move = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and [card.card_id for card in record.cards] == [old_horse]
        and record.reason is MoveReason.LOSE
    ]
    new_move = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and [card.card_id for card in record.cards] == [new_horse]
        and record.reason is MoveReason.PUT
    ]
    assert old_move and new_move and old_move[0].seq < new_move[0].seq, "物理次序先旧后新"

    # 挂起续跑：不重搬、不重派发。
    assert _same_zone_moves(engine) == [], "重入不得留下同区幻影 delta"
    assert len(old_move) == 1 and len(new_move) == 1, "两条移动各搬恰一次"
    touching = [
        record
        for record in _move_after_records(engine)
        if [card.card_id for card in record.cards] == [new_horse]
    ]
    assert len(touching) == 1, f"这次操作恰一条 MOVE_AFTER 记录（不是两次）：{touching}"
    assert len(_drawn_to(_after(engine, new_horse), 0)) == 2, (
        "【枭姬】仍摸 2 张（派发被问句挂起后跑完）"
    )


def test_the_placement_composite_hook_and_xiaoji_share_one_selection_face():
    """"置入我的装备区"的**合成钩子**与【枭姬】在**同一张选先面**（票 03 的构造测试）。

    顶替的两条移动在同一个操作里：(a) 旧装备离开装备区（【枭姬】的触发面）、(b) 新装备
    置入**我的**装备区（合成钩子的触发面）。票 03 之前它们是两次派发、两张面各一条候选；
    一次操作一次派发之后，两条条件成立的可选项合成**一张面**（``_dispatch`` 的同档面），
    故玩家在这一步同时看到两条——票 04 的"一次失去 2 张 ⇒ 同一张选先面"就靠它。
    """
    from sgs.skills import move_event, operation_steps
    from sgs.skills.catalog import MATCH_OWNER_KEY

    old_horse, new_horse = _cards("chitu")[0], _cards("dawan")[0]
    seen: list = []

    def placement_handler(host, frame):
        seen.append(move_event(frame))
        return None

    def placed_into_my_equip(host, frame):
        owner = frame.data.get(MATCH_OWNER_KEY)
        if owner is None:
            return False
        return any(
            step.to_zone.zone is Zone.EQUIP and step.to_zone.seat == owner
            for step in operation_steps(move_event(frame))
        )

    restore = _inject_move_after_skill(
        PLACEMENT, placement_handler, locked=False, condition=placed_into_my_equip
    )
    try:
        state = build_state(
            pack=PACK,
            seats=[
                SeatSpec(hand=(new_horse,), equip=(old_horse,), hero="sunshangxiang"),
                SeatSpec(),
            ],
            deck=_deck_excluding(old_horse, new_horse),
            turn_seat=0,
        )
        state.player(0).granted_skills.append(PLACEMENT)
        engine = Engine.from_state(state, seed=7)
        _advance(
            engine,
            [Scripted(_play_phase_player(new_horse, seat=0)), Scripted()],
            lambda e: new_horse in e.state.player(0).equip and not e._move_pending,
        )
    finally:
        restore()

    faces = [
        record
        for record in engine.records
        if record.kind == "query"
        and record.query.kind == "SKILL_ACTIVATION"
        and {
            action.skill_id
            for action in record.query.legal_actions
            if isinstance(action, ActivateSkill)
        }
        >= {XIAOJI, PLACEMENT}
    ]
    assert len(faces) == 1, (
        "顶替的两条触发条件必须合成**同一张**选先面（一次操作一次派发）："
        f"{[record.query.legal_actions for record in engine.records if record.kind == 'query']}"
    )
    assert seen, "合成钩子真的跑了（它的条件读的是整条操作的 to_zone）"
    assert len(seen[0].operation.moves) == 3, (
        "它看到的载荷带顶替的三条移动（使用链的手牌 → 处理区 + 旧 → 弃牌堆 + 新 → 装备区）"
    )

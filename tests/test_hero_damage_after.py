"""B 族：伤害后触发、逐点触发与【奸雄】/【反馈】/【遗计】（票 05）。

落点与票 05 §验收一致，全部走**外部缝**：

- **记录流**：``DAMAGE_AFTER_TAKE`` 的时机事件序列（逐点触发在记录流里就是同一帧里
  **多条** ``DAMAGE_AFTER_TAKE``，故"触发了几轮"读它最直接）；
- **询问缝**：``SKILL_ACTIVATION`` 的**次数**（【遗计】2 次、【奸雄】1 次）、
  ``SELECT_CARDS`` 的选择面（``query.slots`` 的隐藏槽 / 可见槽、``revealed`` 授予）；
- **终局状态**：手牌 / 装备 / 处理区 / 牌堆（"拿到的是哪张牌""牌去哪了"）。

**时点精确的局面这样造**：人为局面 + 直接压一个 ``FrameKind.DAMAGE`` 子帧（与引擎在
【杀】命中时压的形状逐字相同：``amount`` / ``target`` / ``source`` / ``card`` /
``channel``），再推进入栈。这使"受到 2 点伤害"是一个精确构造的事实，不必先跑一遍
【杀】与【闪】的窗口。

**判据怎么读**：''伤害被减为 0''读**帧标签**（:data:`~sgs.resolution.Tag.PREVENTED`，
【寒冰剑】类效果打的）；''逐点''读 ``DAMAGE_AFTER_TAKE`` 记录条数与技能询问条数；
''没泄露''读**别人**座位询问里的 ``view`` 与记录流里有没有带牌面的移动。
"""

from __future__ import annotations

from sgs.data import Suit, load_content_pack
from sgs.engine import Engine
from sgs.resolution import Tag, add_tag
from sgs.state import (
    ActivateSkill,
    EndPhase,
    FrameKind,
    MoveReason,
    Pass,
    Phase,
    SelectCards,
    SelectCardsQuery,
    SelectOption,
    UseCard,
    Zone,
    ZoneRef,
    project,
)
from sgs.timing import Timing

from support import SeatSpec, build_state, cards_of_type, deck_excluding

PACK = load_content_pack(deck_profile="standard_108")

JIANXIONG = "hero.caocao.jianxiong"
FANKUI = "hero.simayi.fankui"
YIJI = "hero.guojia.yiji"
LIANYING = "hero.luxun.lianying"
QINGJIAN = "hero.jie_xiahoudun.qingjian"
"""跨座位的两条 ``MOVE_AFTER`` 钩子（§4.16 两级顺序回归用；票 05）。"""

DAMAGE_AFTER_TAKE = Timing.DAMAGE_AFTER_TAKE


def _cards(type_id: str) -> list[int]:
    return cards_of_type(PACK, type_id)


def _deck_excluding(*used: int) -> tuple[int, ...]:
    excluded = set(used)
    return tuple(card_id for card_id in range(len(PACK.deck.cards)) if card_id not in excluded)


def _advance(engine, players, stop) -> Engine:
    """逐步推进到 ``stop(engine)`` 成立（同 ``tests/test_hero_move_after.py`` 的手写推进）。"""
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


def _pass_or_first(query):
    """最小合法应答：响应 / 濒死窗口放弃，其余取候选里第一个。"""
    if query.kind in ("RESPOND", "DODGE", "PEACH"):
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
    return query.legal_actions[0]


class Scripted:
    """技能发动一律同意；``select``（``(query, round) -> Action``）应答**选牌与选座**询问。"""

    def __init__(self, select=None, *, activate: bool = True) -> None:
        self._select = select
        self.activate = activate
        self.activation_queries: list = []
        self.selections: list = []
        self.options: list = []

    def respond(self, query):
        if query.kind == "SKILL_ACTIVATION":
            self.activation_queries.append(query)
            if self.activate:
                for action in query.legal_actions:
                    if getattr(action, "kind", None) == "ActivateSkill":
                        return action
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
        if query.kind == "SELECT_CARDS" and self._select is not None:
            self.selections.append(query)
            return self._select(query, len(self.selections) - 1)
        # 「交给谁」走 `SELECT_OPTION`（见 `damage_after._yiji`）：也要能交回给测试的
        # 选座回调，否则它会落到下面的 `_pass_or_first` 上、静默选第一个座位。
        if query.kind == "SELECT_OPTION" and self._select is not None:
            self.options.append(query)
            return self._select(query, len(self.options) - 1)
        return _pass_or_first(query)


def _damage_frame(state, card: int | None, *, amount: int, source: int | None):
    """与引擎同形的 ``DAMAGE`` 子帧载荷。"""
    channel = state.card(card) if card is not None else None
    return {
        "source": source,
        "targets": (1,),
        "card": channel,
        "use_timing": Timing.PHASE_PLAY_IDLE,
        "target": 1,
        "channel": channel,
        "nature": "NORMAL",
        "chain": False,
        "amount": amount,
    }


def _damage_engine(
    *,
    target: SeatSpec | None = None,
    source_seat: SeatSpec | None = None,
    seats_after: int = 0,
    amount: int = 1,
    card: int | None = None,
    processing: tuple[int, ...] | None = None,
    source: int | None = 0,
    deck: tuple[int, ...] | None = None,
    prevented: bool = False,
    seed: int = 7,
):
    """压一个 ``DAMAGE`` 子帧并推进到它出栈；返回 ``(engine, players)``。

    座位 0 是伤害来源，座位 1 是被伤害者（``target`` 覆盖它的 ``SeatSpec``）。
    """
    if card is None:
        card = _cards("slash")[0]
    if processing is None:
        processing = (card,)
    specs = (
        [source_seat if source_seat is not None else SeatSpec()]
        + [target if target is not None else SeatSpec()]
        + [SeatSpec() for _ in range(seats_after)]
    )
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=(
            deck
            if deck is not None
            else _deck_excluding(card, *processing)
        ),
        processing=processing,
    )
    engine = Engine.from_state(state, seed=seed)
    players = [Scripted() for _ in range(len(specs))]
    frame = engine.push_frame(
        FrameKind.DAMAGE, _damage_frame(state, card, amount=amount, source=source),
        timing=Timing.DAMAGE_DEAL,
    )
    if prevented:
        add_tag(frame, Tag.PREVENTED)
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )
    return engine, players


def _timings(engine, timing: Timing) -> list:
    return [
        record
        for record in engine.records
        if record.kind == "timing" and record.timing is timing
    ]


def _activation_count(engine, skill_id: str) -> int:
    return sum(
        1
        for record in engine.records
        if record.kind == "query"
        and record.query.kind == "SKILL_ACTIVATION"
        and record.query.skill_id == skill_id
    )


def _zones_of(state, card_id: int) -> list[tuple[str, int | None]]:
    """``card_id`` 现在落在哪些区（六区坐标）。"""
    found: list[tuple[str, int | None]] = []
    if card_id in state.deck:
        found.append(("deck", None))
    if card_id in state.processing:
        found.append(("processing", None))
    if card_id in state.discard:
        found.append(("discard", None))
    for player in state.players:
        if card_id in player.hand:
            found.append(("hand", player.seat))
        if card_id in player.equip:
            found.append(("equip", player.seat))
        if card_id in player.judge:
            found.append(("judge", player.seat))
    return found


def _total_cards(state) -> int:
    return (
        len(state.deck)
        + len(state.discard)
        + len(state.processing)
        + sum(len(p.hand) + len(p.equip) + len(p.judge) for p in state.players)
    )


def _pick_slot(query: SelectCardsQuery, predicate) -> SelectCards:
    """选 ``query.slots`` 里第一个满足 ``predicate`` 的槽位（隐藏槽 / 可见槽各一用）。"""
    index = next(i for i, slot in enumerate(query.slots) if predicate(slot))
    return next(
        action
        for action in query.legal_actions
        if isinstance(action, SelectCards) and action.picks == (index,)
    )


# ---------------------------------------------------------------------------
# ① 逐点触发（票 05 §验收 1）
# ---------------------------------------------------------------------------


def test_two_points_of_damage_ask_yiji_twice_and_jianxiong_once():
    """受到 2 点伤害 ⇒【遗计】被问 2 次（逐点）；【奸雄】只在第一轮有机会。"""
    card = _cards("slash")[0]
    engine, _players = _damage_engine(target=SeatSpec(hero="guojia"), amount=2, card=card)

    assert len(_timings(engine, DAMAGE_AFTER_TAKE)) == 1, "一条时机记录覆盖逐点派发"
    assert _activation_count(engine, YIJI) == 2, "【遗计】逐点 ⇒ 问 2 次"

    card = _cards("slash")[1]
    engine, _players = _damage_engine(target=SeatSpec(hero="caocao"), amount=2, card=card)

    assert len(_timings(engine, DAMAGE_AFTER_TAKE)) == 1
    assert _activation_count(engine, JIANXIONG) == 1, "非逐点 ⇒ 只在第一轮问一次"


def test_one_point_of_damage_asks_both_once():
    """受到 1 点伤害 ⇒ 两者各 1 次（``06`` §1 的关键验证）。"""
    engine, _players = _damage_engine(target=SeatSpec(hero="guojia"), amount=1)
    assert _activation_count(engine, YIJI) == 1

    engine, _players = _damage_engine(target=SeatSpec(hero="caocao"), amount=1)
    assert _activation_count(engine, JIANXIONG) == 1


# ---------------------------------------------------------------------------
# ② 伤害减为 0 ⇒ B 族一次都不触发（票 05 §验收 2）
# ---------------------------------------------------------------------------


def test_a_prevented_damage_never_triggers_the_family():
    """【寒冰剑】类"防止此伤害"⇒ 帧标签 ``PREVENTED`` ⇒ B 族一次都不问、牌不搬。

    时机记录本身照落一条（M2 的【寒冰剑】路径就是这样，改它会动既有基准），被挡掉的是
    **派发**——这正是"伤害为 0 即防止"的既有语义不被"受到伤害后"的时点绕开。
    """
    slash = _cards("slash")[0]
    engine, _players = _damage_engine(
        target=SeatSpec(hero="caocao"), card=slash, prevented=True
    )

    assert _activation_count(engine, JIANXIONG) == 0, "B 族一次都不问"
    assert engine.state.processing == [slash], "防止伤害 ⇒【奸雄】不搬牌"
    assert engine.state.player(1).hand == []


# ---------------------------------------------------------------------------
# ③ 【奸雄】拿到的正是造成伤害的那张牌（票 05 §验收 3）
# ---------------------------------------------------------------------------


def test_jianxiong_takes_the_card_that_dealt_the_damage():
    slash = _cards("slash")[0]
    engine, _players = _damage_engine(target=SeatSpec(hero="caocao"), card=slash)

    assert _activation_count(engine, JIANXIONG) == 1
    assert slash in engine.state.player(1).hand, "牌从处理区进了曹操的手牌"
    assert engine.state.processing == []
    assert slash not in engine.state.discard, "不是被弃置，而是被获得"
    assert _zones_of(engine.state, slash) == [("hand", 1)]


def test_jianxiong_is_skipped_when_the_card_is_no_longer_in_the_processing_zone():
    """牌已被移走（【寒冰剑】类效果 / 已被别人获得）⇒ 跳过且不报错。"""
    slash = _cards("slash")[0]
    other = _cards("peach")[0]
    engine, _players = _damage_engine(
        target=SeatSpec(hero="caocao"), card=slash, processing=(other,)
    )

    assert engine.state.player(1).hand == []
    assert _activation_count(engine, JIANXIONG) == 0, "找不到那张牌 ⇒ 连问都不问"
    assert engine.state.processing == [other]


# ---------------------------------------------------------------------------
# ③b 【奸雄】要走完**真实使用链**才交付（本轮报障；上方三条只压 DAMAGE 帧，
#     照不到 USE 帧的 L5.6，那正是这个 bug 藏身处）
# ---------------------------------------------------------------------------


class _SlashUser:
    """出牌阶段对 ``target`` 使用手里那张【杀】（只用一次），随后立即结束阶段。

    "随后结束阶段"是刻意的：摸牌阶段已经补了两张牌，若不结束，通用脚本会接着打出它们，
    引入第二次伤害、第二次【奸雄】询问——那测的就不是这条链了。
    """

    def __init__(self, target: int) -> None:
        self._target = target
        self.used = False

    def respond(self, query):
        if query.kind == "PLAY_PHASE":
            if not self.used:
                for action in query.legal_actions:
                    if (
                        isinstance(action, UseCard)
                        and action.card.type == "slash"
                        and self._target in (action.targets or ())
                    ):
                        self.used = True
                        return action
            for action in query.legal_actions:
                if isinstance(action, EndPhase):
                    return action
        return _pass_or_first(query)


class _CaoCaoResponder:
    """曹操的应答器：【奸雄】按 ``activate`` 决定发动与否，其余交给通用脚本。"""

    def __init__(self, *, activate: bool) -> None:
        self.activate = activate
        self.asked = 0

    def respond(self, query):
        if query.kind == "SKILL_ACTIVATION":
            if getattr(query, "skill_id", None) == JIANXIONG:
                self.asked += 1
                if self.activate:
                    for action in query.legal_actions:
                        if getattr(action, "kind", None) == "ActivateSkill":
                            return action
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
        return _pass_or_first(query)


def _jianxiong_full_use(*, activate: bool):
    """座位 0 对座位 1（曹操）使用一张真【杀】，跑完**整条使用链**直到本回合结束。"""
    slash = _cards("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(slash,)), SeatSpec(hero="caocao")],
        deck=_deck_excluding(slash),
        turn_seat=0,
        phase=Phase.PREPARE,
    )
    engine = Engine.from_state(state, seed=7)
    caocao = _CaoCaoResponder(activate=activate)
    players = [_SlashUser(1), caocao]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.TURN_AFTER_END
            for record in e.records
        ),
    )
    return engine, caocao, slash


def _slash_moves(engine, slash: int) -> list[tuple[Zone, Zone]]:
    return [
        (record.from_zone.zone, record.to_zone.zone)
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and slash in [card.card_id for card in record.cards]
    ]


def test_jianxiong_keeps_the_card_through_the_whole_use_chain():
    """报障原文：「有时候奸雄发动但是无法获得牌」。

    上方三条只压一个 ``DAMAGE`` 子帧，照不到外层 ``USE`` 帧的 L5.6。真实对局里
    【杀】的实体牌在 ``use_after_end`` 才离开处理区，而 :meth:`Engine.move_processing_card_to_discard`
    当时**不核牌还在不在处理区**：牌已被【奸雄】搬进曹操手里，它仍照着"处理区 → 弃牌堆"
    再记一条 ``hand(曹操) → discard`` 的移动——发动了，牌却没了。

    判据：整条使用链走完，那张【杀】在曹操手里、且**没有**一条把它从曹操手里搬走的移动。
    """
    engine, caocao, slash = _jianxiong_full_use(activate=True)

    assert caocao.asked == 1, "【奸雄】被问了一次"
    assert slash in engine.state.player(1).hand, "使用链走完，那张【杀】必须仍在曹操手里"
    assert slash not in engine.state.discard, "L5.6 不得把已被【奸雄】拿走的牌再弃掉"
    assert _slash_moves(engine, slash) == [
        (Zone.HAND, Zone.PROCESSING),
        (Zone.PROCESSING, Zone.HAND),
    ], "牌的轨迹只该是 手牌→处理区→曹操手牌"


def test_without_jianxiong_the_slash_still_goes_to_discard():
    """正面对照：不发动【奸雄】时，【杀】照旧在"使用结算结束后"进弃牌堆。"""
    engine, caocao, slash = _jianxiong_full_use(activate=False)

    assert caocao.asked == 1, "问过一次（答了不发动）"
    assert slash in engine.state.discard
    assert slash not in engine.state.player(1).hand
    assert _slash_moves(engine, slash) == [
        (Zone.HAND, Zone.PROCESSING),
        (Zone.PROCESSING, Zone.DISCARD),
    ]


# ---------------------------------------------------------------------------
# ④ 【反馈】的选取面：来源为空不进候选；手牌隐藏槽 + 装备可见槽（票 05 §验收 4）
# ---------------------------------------------------------------------------


def test_fankui_is_not_offered_when_the_damage_has_no_source():
    engine, _players = _damage_engine(
        target=SeatSpec(hero="simayi"), card=_cards("slash")[0], source=None
    )

    assert _activation_count(engine, FANKUI) == 0


def test_fankui_is_not_offered_when_the_source_has_no_cards():
    engine, _players = _damage_engine(target=SeatSpec(hero="simayi"), source=0)

    assert _activation_count(engine, FANKUI) == 0, "来源无牌可拿 ⇒ 不进候选"


def test_fankui_offers_the_sources_hand_hidden_and_equip_visible():
    """来源有手牌 + 装备 ⇒ 选取面覆盖两区；手牌槽 ``card is None``、装备槽可见。"""
    slash = _cards("slash")[0]
    source_hand = (_cards("peach")[0], _cards("peach")[1])
    source_equip = (_cards("crossbow")[0],)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=source_hand, equip=source_equip),
            SeatSpec(hero="simayi"),
        ],
        deck=_deck_excluding(slash, *source_hand, *source_equip),
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, amount=1, source=0),
        timing=Timing.DAMAGE_DEAL,
    )

    def select(query, _round):
        return _pick_slot(query, lambda slot: slot.card is None)

    players = [Scripted(), Scripted(select)]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )

    assert _activation_count(engine, FANKUI) == 1
    assert len(players[1].selections) == 1, "【反馈】只问一次选牌"
    query = players[1].selections[0]
    hidden = [slot for slot in query.slots if slot.card is None]
    visible = [slot for slot in query.slots if slot.card is not None]

    assert len(hidden) == 2, "来源的两张手牌是隐藏槽（只有位置）"
    assert all(slot.ref.zone is Zone.HAND for slot in hidden)
    assert len(visible) == 1, "来源的装备是可见槽"
    assert visible[0].card.card_id == source_equip[0]
    assert visible[0].ref == ZoneRef(Zone.EQUIP, 0)
    owner_hand = list(engine.state.player(1).hand)
    assert len(owner_hand) == 1, "选中隐藏槽并结算后才揭晓：那张手牌进了司马懿手里"
    assert owner_hand[0] in source_hand
    remaining = [card_id for card_id in source_hand if card_id != owner_hand[0]]
    assert sorted(engine.state.player(0).hand) == sorted(remaining)
    assert engine.state.player(0).equip == list(source_equip), "装备没被动过"


def test_fankui_can_take_a_visible_equipment_card():
    """选取面覆盖两区：也能拿走**装备区**那张可见牌。"""
    slash = _cards("slash")[0]
    source_hand = (_cards("peach")[0],)
    source_equip = (_cards("crossbow")[0],)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=source_hand, equip=source_equip),
            SeatSpec(hero="simayi"),
        ],
        deck=_deck_excluding(slash, *source_hand, *source_equip),
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, amount=1, source=0),
        timing=Timing.DAMAGE_DEAL,
    )

    def select(query, _round):
        return _pick_slot(query, lambda slot: slot.card is not None)

    players = [Scripted(), Scripted(select)]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )

    assert source_equip[0] in engine.state.player(1).hand
    assert engine.state.player(0).equip == []


# ---------------------------------------------------------------------------
# ④b 【反馈】必须自校持有者（票 13；用户实机报障）
#
# 夹具约定：座位 0 = 伤害来源、座位 1 = 挨打者、**座位 2 = 司马懿**——
# 受伤的那个人不是持有者。旧条件读 ``frame.data.get("skill_owner")``（条件求值期还没写）
# ⇒ 判据退化成"来源有牌"，于是座位 2 的实例也会被问"是否发动"，答发动后**真去拿来源的牌**。
# ---------------------------------------------------------------------------


def _foreign_damage_with_simayi(*, equip: tuple[int, ...] = ()):
    """座位 0 打座位 1；司马懿（持【反馈】）在座位 2，手里有牌的是**来源**。

    返回 ``(engine, players, source_hand)``：来源的手牌固定两张
    （覆盖"隐藏槽"与"装备可见槽"两种选取面），装备由 ``equip`` 给。
    """
    slash = _cards("slash")[0]
    source_hand = (_cards("peach")[0], _cards("peach")[1])
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=source_hand, equip=equip),
            SeatSpec(),
            SeatSpec(hero="simayi"),
        ],
        deck=_deck_excluding(slash, *source_hand, *equip),
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, amount=1, source=0),
        timing=Timing.DAMAGE_DEAL,
    )
    players = [Scripted(), Scripted(), Scripted()]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )
    return engine, players, source_hand


def test_foreign_damage_does_not_offer_fankui_to_the_unhurt_owner():
    """**别人受伤 ⇒ 司马懿不该被问【反馈】**（票 13；用户原话「任何角色受到伤害都会触发」）。

    判据：受伤的是座位 1、装【反馈】的是座位 2（司马懿），且**来源手里有牌**
    ⇒ 一次"是否发动"都不该问。旧条件在条件求值期读 ``skill_owner``（那时还没写），
    退化成"伤害有来源且有牌"，这条就会变红。
    """
    engine, _players, source_hand = _foreign_damage_with_simayi()

    assert _activation_count(engine, FANKUI) == 0, (
        "受伤的是座位 1、装【反馈】的是座位 2 ⇒ 不该问；问了就说明触发条件没自校持有者"
    )
    # 那 4 条既有【反馈】用例断言的事一件也没发生（见下一条）。
    assert source_hand and all(card in engine.state.player(0).hand for card in source_hand)


def test_foreign_damage_moves_no_card_for_fankui():
    """**别人受伤时，那 4 条既有【反馈】用例断言的事一件也不发生**（票 13）。

    四条既有用例分别钉：无来源不询问 / 来源无牌不询问 / 隐藏手牌槽 + 结算后进司马懿手 /
    装备可见槽可拿。这里把"来源有手牌 + 有装备"的最好条件摆出来，但受伤的不是司马懿：

    - 没有 SKILL_ACTIVATION 询问（对应前两条"不进候选"）；
    - 司马懿一张选牌询问都不发（对应后两条的选取面）；
    - 来源的手牌与装备**原封不动**（旧行为会把牌真搬进司马懿手里）。
    """
    equip = (_cards("crossbow")[0],)
    engine, players, source_hand = _foreign_damage_with_simayi(equip=equip)

    assert _activation_count(engine, FANKUI) == 0
    assert players[2].selections == [], "没有『是否发动』就没有后续选牌询问"
    assert sorted(engine.state.player(0).hand) == sorted(source_hand), "来源的手牌一张不少"
    assert engine.state.player(0).equip == list(equip), "来源的装备一件不少"
    assert engine.state.player(2).hand == [], "司马懿没有拿到任何牌"


# ---------------------------------------------------------------------------
# ⑤ 【遗计】看牌堆顶 2 张：不泄露、交给后牌守恒（票 05 §验收 5）
# ---------------------------------------------------------------------------


def _yiji_give_to(owner_seat: int):
    """在【遗计】"交给谁"的 ``SELECT_OPTION`` 询问里选 ``owner_seat``。"""

    def choose(query):
        wanted = f"seat:{owner_seat}"
        for action in query.legal_actions:
            if getattr(action, "choice", None) == wanted:
                return action
        raise AssertionError(
            f"候选里没有 {wanted}：{[getattr(a, 'choice', None) for a in query.legal_actions]}"
        )

    return choose


def _yiji_select(query, _round_index):
    """【遗计】的应答：每轮把面内**第一张**交给郭嘉自己（一轮一张）。

    一轮有**两问**：先选牌（``SELECT_CARDS``）、再选"交给谁"（``SELECT_OPTION``）。
    """
    if query.kind == "SELECT_OPTION":
        return _yiji_give_to(1)(query)   # 座位 1 = 郭嘉（本文件的遗计夹具）
    return next(
        action
        for action in query.legal_actions
        if isinstance(action, SelectCards) and action.picks == (0,)
    )


def test_yiji_sees_the_top_two_cards_and_gives_them_away_without_leaking_them():
    slash = _cards("slash")[0]
    deck = _deck_excluding(slash)
    top = deck[:2]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hero="guojia")],
        deck=deck,
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, amount=1, source=0),
        timing=Timing.DAMAGE_DEAL,
    )
    players = [Scripted(), Scripted(_yiji_select)]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )

    assert _activation_count(engine, YIJI) == 1, "1 点伤害 ⇒ 只问一次"
    assert len(players[1].selections) == 2, "一次触发里两张亮牌**各选一次**"
    first, second = players[1].selections

    assert tuple(card.card_id for card in first.revealed) == top, "授予牌堆顶 2 张（自顶向下）"
    assert first.view.deck_count == len(deck), "授予不改牌堆张数"
    assert all(slot.card is not None for slot in first.slots), "观看的牌面在面内可见"
    assert tuple(card.card_id for card in second.revealed) == (top[1],), (
        "第二轮铺的是**本点剩余的那张亮牌**，不重新观看牌堆顶"
    )
    revealed_queries = [
        record.query
        for record in engine.records
        if record.kind == "query" and record.query.revealed
    ]
    assert revealed_queries == [first, second], "牌面只出现在被授予的那两次选牌询问里"
    # **观看本身不产 delta**：授予的牌面只在上面那两次询问的 ``revealed`` 里；带牌面的
    # ``card_move`` 只有"交给"那两条（观看不搬牌）。
    moved = [
        tuple(card.card_id for card in record.cards)
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and set(card.card_id for card in record.cards) & set(top)
    ]
    assert moved == [(top[0],), (top[1],)], "观看不搬牌；两张各有一条'交给'移动"

    assert engine.state.player(1).hand == [top[0], top[1]], "两张都进了郭嘉手里（结算后揭晓）"
    assert engine.state.deck == list(deck[2:]), "被观看的牌离开牌堆顶，其余顺序不变"
    assert _total_cards(engine.state) == len(PACK.deck.cards), "牌守恒仍成立"


def test_yiji_ends_in_a_draw_when_both_decks_are_short():
    """票 11 / R3：遗计观看两张而两堆合计只有一张 ⇒ ``both_decks_empty`` 平局。

    旧实现 ``if not seen`` 只挡住"一张都没有"；只有一张时静默少给一张、游戏继续。
    用户 2026-11-29 收口裁定「所有情况下的短牌必须判平局」。
    """
    slash = _cards("slash")[0]
    spare = next(i for i in range(len(PACK.deck.cards)) if i != slash)
    engine, _players = _damage_engine(
        target=SeatSpec(hero="guojia"), deck=(spare,)
    )

    assert _activation_count(engine, YIJI) == 1, "技能照常被问过发动"
    assert engine.finished
    tail = engine.records[-1]
    assert (tail.kind, tail.result, tail.reason) == (
        "game_end",
        "draw",
        "both_decks_empty",
    )
    assert not [
        record
        for record in engine.records
        if record.kind == "query" and record.query.kind == "SELECT_CARDS"
    ], "平局后不再发选牌询问"
    assert engine.state.player(1).hand == [], "平局后不再交牌"


def test_yiji_pick_step_has_no_pass_and_both_cards_must_be_given_away():
    """U2-12 / D9.1：选牌步**不可放弃**——候选面里没有 ``Pass``，两张都必然分配。

    旧行为（票 15）给这一步 ``optional=True``，``Pass`` = 剩下的亮牌留在牌堆顶；D9.1 把
    "你可以"限定在技能发动询问上，发动之后必然要把这两张交出去。故这里钉三件事：

    - **发动询问的 ``Pass`` 仍在**（"你可以"仍可拒绝发动）；
    - 两轮的 ``SELECT_CARDS`` 候选里**没有** ``Pass``，且每条候选都是选 1~2 张；
    - 按最保守的答法（每轮选第一张、交给郭嘉自己）走完，两张亮牌都进了收牌人的手牌，
      牌堆正好少两张、总牌数守恒。

    "超时把剩下的牌交给自己"在接入层（``sgs_web.timeout``），由 ``tests/test_web.py`` 钉；
    本文件只钉引擎侧不再提供任何"收手"出口。
    """
    slash = _cards("slash")[0]
    deck = _deck_excluding(slash)
    top = deck[:2]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hero="guojia")],
        deck=deck,
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, amount=1, source=0),
        timing=Timing.DAMAGE_DEAL,
    )
    players = [Scripted(), Scripted(_yiji_select)]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )

    activation = players[1].activation_queries
    assert activation, "1 点伤害必然有【遗计】的发动询问（前置）"
    assert any(isinstance(action, Pass) for action in activation[0].legal_actions), (
        "发动询问仍可放弃：'你可以'只到这个询问为止（D9.1）"
    )

    rounds = players[1].selections
    assert len(rounds) == 2, "一次触发里两轮：每轮都要选牌，不能 Pass 收尾"
    for index, query in enumerate(rounds):
        assert query.kind == "SELECT_CARDS"
        assert all(isinstance(action, SelectCards) for action in query.legal_actions), (
            f"第 {index + 1} 轮的候选只应有 SelectCards：{query.legal_actions}"
        )
        assert not any(isinstance(action, Pass) for action in query.legal_actions), (
            f"第 {index + 1} 轮不得再有 Pass（U2-12 / D9.1 删掉的就是它）"
        )
    assert {len(action.picks) for action in rounds[0].legal_actions} == {1, 2}, (
        "第一轮面里两张亮牌 ⇒ 选 1 张 / 选 2 张都是合法答案"
    )
    assert {len(action.picks) for action in rounds[1].legal_actions} == {1}, (
        "第二轮只剩没交出的那一张 ⇒ 只能选 1 张"
    )

    assert engine.state.player(1).hand == [top[0], top[1]], "两张都进了郭嘉手里"
    assert engine.state.deck == list(deck[2:]), "两张都被交出：牌堆只少这两张"
    assert _total_cards(engine.state) == len(PACK.deck.cards), "牌守恒仍成立"


def test_yiji_later_round_is_mandatory_and_keeps_the_committed_round():
    """已提交的轮次不回滚；剩下的那张**不能被跳过**（U2-12 / D9.1）。

    旧契约（票 16）用轮内 ``Pass`` 停止循环；删掉 ``Pass`` 后第二轮必须应答。这里钉：

    - 第 1 轮选 1 张、交给座位 0 ⇒ 这一轮**已提交**（牌离堆、进收牌人手牌、``yiji_given``
      前进）；
    - 第 2 轮对剩下的那张亮牌**没有** ``Pass``；应答后第二张也交出去 ⇒ 循环在两张都分配
      完后收尾，不会多问第三轮，也不会把第 1 轮回滚。
    """
    slash = _cards("slash")[0]
    deck = _deck_excluding(slash)
    top = deck[:2]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hero="guojia"), SeatSpec()],
        deck=deck,
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)
    frame = engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, amount=1, source=0),
        timing=Timing.DAMAGE_DEAL,
    )

    rounds: list = []

    def first_round_commits_then_the_rest_is_mandatory(query, round_index):
        if query.kind == "SELECT_OPTION":
            return _yiji_give_to(0)(query)
        rounds.append(query)
        return next(
            action
            for action in query.legal_actions
            if isinstance(action, SelectCards) and action.picks == (0,)
        )

    yiji_player = Scripted(first_round_commits_then_the_rest_is_mandatory)
    players = [Scripted(), yiji_player, Scripted()]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )

    assert len(rounds) == 2, "恰好两轮：两张都分配完才收尾，不得多问第三轮"
    for index, query in enumerate(rounds):
        assert not any(isinstance(action, Pass) for action in query.legal_actions), (
            f"第 {index + 1} 轮没有 Pass（D9.1：全程不可放弃）"
        )
    assert top[0] in engine.state.player(0).hand, "已提交的第 1 轮**仍在**（牌没被回滚）"
    assert top[1] in engine.state.player(0).hand, "第 2 轮必须把剩下的那张也交出去"
    assert top[0] not in engine.state.player(1).hand, "已交出的那张不该退回持有者手里"
    assert engine.state.deck == list(deck[2:]), "两张都离堆：牌堆只少这两张"
    assert frame.data.get("yiji_given:0") == (top[0], top[1]), (
        f"进度游标必须按批前进到两张：{frame.data.get('yiji_given:0')}"
    )
    assert _total_cards(engine.state) == len(PACK.deck.cards)

    # 轮次游标不回退：第 2 轮的面只铺剩下的那一张（不是把两张又铺一遍）。
    faces = [[slot.card.card_id for slot in query.slots] for query in rounds]
    assert faces == [[top[0], top[1]], [top[1]]], (
        f"第 1 轮是两张亮牌、第 2 轮只剩没交出的那张，实得 {faces}"
    )


def test_yiji_sees_a_fresh_top_two_on_each_damage_point():
    """逐点 ⇒ 每一轮各看一次牌堆顶（上一轮拿走的牌不再出现），且每点两张都发得出去。"""
    slash = _cards("slash")[0]
    deck = _deck_excluding(slash)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hero="guojia")],
        deck=deck,
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, amount=2, source=0),
        timing=Timing.DAMAGE_DEAL,
    )
    players = [Scripted(), Scripted(_yiji_select)]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )

    assert len(players[1].selections) == 4, "2 点伤害 × 每点两张 ⇒ 四次选牌"
    first_a, first_b, second_a, second_b = players[1].selections
    assert tuple(card.card_id for card in first_a.revealed) == deck[:2]
    assert tuple(card.card_id for card in first_b.revealed) == (deck[1],), "第一点的第二张"
    assert tuple(card.card_id for card in second_a.revealed) == deck[2:4], "第二点看新的牌堆顶"
    assert tuple(card.card_id for card in second_b.revealed) == (deck[3],), "第二点的第二张"
    assert engine.state.player(1).hand == [deck[0], deck[1], deck[2], deck[3]]
    assert _total_cards(engine.state) == len(PACK.deck.cards)


# ---------------------------------------------------------------------------
# ⑥ 濒死优先于"受到伤害后"（票 05 §验收 6）
# ---------------------------------------------------------------------------


def test_near_death_timings_precede_damage_after_take_in_the_record_stream():
    """一次打到 0 体力的伤害：``NEAR_DEATH_*`` 三个时机都排在 ``DAMAGE_AFTER_TAKE`` 之前。

    濒死窗口里由**受伤者自己出【桃】**救回 1 点体力——这样伤害链才走得到"受到伤害后"，
    否则整条链在终局清栈时被丢弃（死亡路径，见 ``test_death.py``），时序无从观察。
    """
    slash = _cards("slash")[0]
    peach = _cards("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(),
            SeatSpec(hp=1, hp_max=4, hero="caocao", hand=(peach,)),
        ],
        deck=_deck_excluding(slash, peach),
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, amount=1, source=0),
        timing=Timing.DAMAGE_DEAL,
    )

    def select(query, _round):
        del query
        raise AssertionError("本局不该有选牌询问")

    class Rescuer(Scripted):
        def respond(self, query):
            if query.kind == "PEACH":
                for action in query.legal_actions:
                    if getattr(action, "kind", None) == "UseCard":
                        return action
            return super().respond(query)

    players = [Scripted(), Rescuer(select)]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )

    assert engine.state.player(1).hp == 1, "被救回 1 点，伤害链走完"
    order = [
        record.timing
        for record in engine.records
        if record.kind == "timing"
        and record.timing
        in (
            Timing.NEAR_DEATH_ENTER,
            Timing.NEAR_DEATH_AT,
            Timing.NEAR_DEATH_AFTER,
            DAMAGE_AFTER_TAKE,
        )
    ]

    assert order[-1] is DAMAGE_AFTER_TAKE, "受到伤害后排在濒死之后"
    assert order[:3] == [
        Timing.NEAR_DEATH_ENTER,
        Timing.NEAR_DEATH_AT,
        Timing.NEAR_DEATH_AFTER,
    ]
    assert _activation_count(engine, JIANXIONG) == 1


# ---------------------------------------------------------------------------
# ①b 伤害后技能必须**自校持有者**（本轮用户报障；`CODING_STANDARDS.md` 规则 1 的落点）
# ---------------------------------------------------------------------------


def test_foreign_damage_does_not_offer_yiji_to_the_unhurt_owner():
    """**别人受伤 ⇒ 郭嘉不该被问【遗计】**。

    报障原文：「遗计的发动条件似乎是场上任一角色受到伤害」。核实为真：``_dispatch``
    遍历**每个存活玩家**的实例，只按 ``timing`` / ``per_point`` / ``condition`` 过滤
    （`catalog.py` 的派发环），而 ``_yiji_condition`` 当时恒返回 ``True``——
    于是任何人挨打，郭嘉都会被问一次，而【遗计】的回调会把牌堆顶的牌**移动给郭嘉**：
    等于"别人挨打、郭嘉白拿牌"。

    判据：手里装【遗计】的是**座位 0**，挨打的是**座位 1** ⇒ 一次都不该问。
    这条判据对**所有**伤害后技能成立（【奸雄】【反馈】同缺口，另案处理）。
    """
    # 夹具的座位约定：座位 0 = 伤害来源，座位 1 = 被伤害者（`target` 覆盖**座位 1**）。
    # 故郭嘉装在**座位 1 = 挨打的那个**，另需一个"别人挨打"的局面 ⇒ 让郭嘉装在来源座位 0。
    # 注意：武将必须在**建局时**装上；跑完再写 `hero` 不会解析出技能实例，那样的断言会假绿。
    engine, _players = _damage_engine(target=SeatSpec(), source_seat=SeatSpec(hero="guojia"), amount=1)

    assert _activation_count(engine, YIJI) == 0, (
        "受伤的是座位 1、装【遗计】的是座位 0（郭嘉）⇒ 不该问；"
        "问了就说明触发条件没自校持有者"
    )


def _yiji_select_then_seat(seat: int):
    """【遗计】的两问应答：先选面内第一张，再选把这张交出去的座位。"""

    def respond(query, round_index):
        if query.kind == "SELECT_OPTION":
            return _yiji_give_to(seat)(query)
        return next(
            action
            for action in query.legal_actions
            if isinstance(action, SelectCards) and action.picks == (0,)
        )

    return respond


def test_yiji_gives_the_card_to_the_chosen_character_not_always_the_owner():
    """【遗计】"将这些牌**交给任意角色**"（规则 993 / `三国杀详细规则.txt:958`）。

    报障原文：「也没法选择座次交给别人」。核实为真：现行实现一轮只问"选面内哪一张"，
    然后 ``move_in_frame(..., to_zone=ZoneRef(Zone.HAND, owner))``——**去向被写死成郭嘉自己**，
    "交给谁"这一步根本不存在。

    判据：把牌交给**另一个角色**，那张牌必须落进**他的**手牌、而不是郭嘉的。
    """
    slash = _cards("slash")[0]
    deck = _deck_excluding(slash)
    top = deck[:2]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hero="guojia"), SeatSpec()],
        deck=deck,
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, amount=1, source=0),
        timing=Timing.DAMAGE_DEAL,
    )
    giver = 1      # 郭嘉（持有者）
    receiver = 2   # 另一个角色：牌该交给他
    players = [Scripted(), Scripted(_yiji_select_then_seat(receiver)), Scripted()]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )

    assert top[0] in engine.state.player(receiver).hand, (
        "交出去的牌必须落进被选中的角色手里"
    )
    assert top[0] not in engine.state.player(giver).hand, "不该还给持有者"


def _yiji_plan(picks: list[int], seats: list[int]):
    """按计划应答【遗计】的逐轮两问：``picks[i]`` 选面内第几张，``seats[i]`` 交给谁。

    ``Scripted`` 传进来的 ``round_index`` 是**每类询问各自**的出现序号（选牌与选座各数各的），
    故两个计划各按自己的下标取。
    """

    def respond(query, round_index):
        if query.kind == "SELECT_OPTION":
            return _yiji_give_to(seats[round_index])(query)
        wanted = picks[round_index]
        return next(
            action
            for action in query.legal_actions
            if isinstance(action, SelectCards) and action.picks == (wanted,)
        )

    return respond


def test_yiji_distributes_both_revealed_cards_within_one_damage_point():
    """一次受伤触发亮 2 张 ⇒ **两张都要能各自选座交出**（本轮报障）。

    报障原文：「展示的两张牌只能选择1张获得」。核实为真：``_yiji`` 一轮只处理一张，
    下一轮的"观看"由**下一个伤害点**驱动——1 点伤害只有一轮，故第二张永远发不出去；
    2 点伤害则第二轮**重新观看牌堆顶**（第一张已被移走）⇒ 两张亮牌被换成另一对。

    判据：1 点伤害、亮出 ``top[0]`` / ``top[1]``；第一张交给座位 0，第二张交给座位 2。
    """
    slash = _cards("slash")[0]
    deck = _deck_excluding(slash)
    top = deck[:2]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hero="guojia"), SeatSpec()],
        deck=deck,
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, amount=1, source=0),
        timing=Timing.DAMAGE_DEAL,
    )
    yiji_player = Scripted(_yiji_plan(picks=[0, 0], seats=[0, 2]))
    players = [Scripted(), yiji_player, Scripted()]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )

    assert top[0] in engine.state.player(0).hand, "第一张应交给座位 0"
    assert top[1] in engine.state.player(2).hand, (
        "第二张（仍是这次亮出的那张）必须也能交出——只能交一张说明一轮只处理一张"
    )
    assert top[0] not in engine.state.player(1).hand
    assert top[1] not in engine.state.player(1).hand

    faces = [[slot.card.name for slot in query.slots] for query in yiji_player.selections]
    assert len(faces) == 2, f"一次 1 点伤害应有**两轮**选牌（两张各一次），实得 {faces}"
    assert faces[1] == [engine.state.card(top[1]).name], (
        f"第二轮的选择面必须是**剩余的那张亮牌**，而不是重新观看牌堆顶：{faces[1]}"
    )


def test_yiji_rounds_in_one_damage_point_do_not_share_the_seat_answer():
    """同一点内的两轮"交给谁"各有各的缓存键 ⇒ 第 2 轮不会读回第 1 轮的座位答案（票 11）。

    ``ask_option`` 的答案缓存键是 ``(skill_id, actor)``：两轮若同名，第 2 轮会**直接命中**
    第 1 轮那条 ``SelectOption``（不重发询问）⇒ 两张牌都交给第一个人。故手写回调把
    ``skill_id`` 写成 ``yiji:give:<点号>:<轮号>``（票 05 的逐轮缓存键）。这里把**真实询问
    里的键形状**与"两张牌各自去向"绑在同一处断言里。
    """
    slash = _cards("slash")[0]
    deck = _deck_excluding(slash)
    top = deck[:2]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hero="guojia"), SeatSpec()],
        deck=deck,
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, amount=1, source=0),
        timing=Timing.DAMAGE_DEAL,
    )
    yiji_player = Scripted(_yiji_plan(picks=[0, 0], seats=[0, 2]))
    players = [Scripted(), yiji_player, Scripted()]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )

    assert [query.skill_id for query in yiji_player.options] == ["yiji:give:0:0", "yiji:give:0:1"], (
        "同一点的两轮'交给谁'必须各有各的缓存键（点号 + 轮号），否则第 2 轮读回第 1 轮的答案"
    )
    assert top[0] in engine.state.player(0).hand, "第 1 轮：交给座位 0"
    assert top[1] in engine.state.player(2).hand, (
        "第 2 轮的座位答案（2）必须被采纳，而不是读回第 1 轮的答案（0）"
    )


# ---------------------------------------------------------------------------
# ⑦ 【遗计】一次交出两张 / 一张一交（票 15：用户口径"允许同时选择两张牌"）
# ---------------------------------------------------------------------------


def _yiji_pick_slots(count: int, receiver: int = 2):
    """一次在面里选中前 ``count`` 个槽位，并把这一批**一起**交给 ``receiver``。

    两个问法各应答一次（选牌 → 给谁），正是"一次交出两张"的形状：若实现退回"一轮一张"，
    选牌面里就**没有** ``picks=(0, 1)`` 这条候选，本应答器会当场炸掉（红）。
    """

    def respond(query, _round_index):
        if query.kind == "SELECT_OPTION":
            return _yiji_give_to(receiver)(query)
        picks = tuple(range(count))
        return next(
            action
            for action in query.legal_actions
            if isinstance(action, SelectCards) and action.picks == picks
        )

    return respond


def test_yiji_two_cards_can_be_picked_together_and_given_to_one_character():
    """**一次交出两张**：选牌面允许 ``picks=(0, 1)``，两张**一次移动**给同一名角色。

    用户口径（`acceptance.md` §C）："一次给出这两张牌时就需要**允许同时选择两张牌**
    （目前不行）"。故判据是三条：面内有那条双选候选、两张各只有**一条**移动记录
    （分两次给是**操作路径**，不是规则手续）、且两张都落进**同一名**角色手里。
    """
    slash = _cards("slash")[0]
    deck = _deck_excluding(slash)
    top = deck[:2]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hero="guojia"), SeatSpec()],
        deck=deck,
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, amount=1, source=0),
        timing=Timing.DAMAGE_DEAL,
    )
    giver, receiver = 1, 2
    players = [Scripted(), Scripted(_yiji_pick_slots(2)), Scripted()]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )

    assert engine.state.player(receiver).hand == [top[0], top[1]], (
        "一次交出的两张必须**一起**落进被选中的那一座"
    )
    assert engine.state.player(giver).hand == [], "交出去就不留在持有者手里"
    assert engine.state.deck == list(deck[2:]), "两张亮牌都离开牌堆顶"
    moves = [
        tuple(card.card_id for card in record.cards)
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and set(card.card_id for card in record.cards) & set(top)
    ]
    assert moves == [(top[0], top[1])], (
        f"两张只该有一条'交给'移动（同一名角色一次给）：{moves}"
    )


def test_yiji_one_card_at_a_time_can_choose_a_different_character_each_round():
    """**一张一交**：第一轮只选一张交给座位 0，第二轮把剩下的那张交给座位 2。

    与上一条共用同一段实现，故这里额外钉两件"别弄丢"的旧行为：两轮的面各是
    "本点剩余亮牌"，且两轮的"交给谁"答案不串味（票 11 的逐轮缓存键）。
    """
    slash = _cards("slash")[0]
    deck = _deck_excluding(slash)
    top = deck[:2]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hero="guojia"), SeatSpec()],
        deck=deck,
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, amount=1, source=0),
        timing=Timing.DAMAGE_DEAL,
    )
    yiji_player = Scripted(_yiji_plan(picks=[0, 0], seats=[0, 2]))
    players = [Scripted(), yiji_player, Scripted()]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )

    assert top[0] in engine.state.player(0).hand, "第一轮：交给座位 0"
    assert top[1] in engine.state.player(2).hand, "第二轮：剩下的那张交给**另一名**角色（座位 2）"
    assert engine.state.player(1).hand == [], "两张都交出去了"
    assert [tuple(card.card_id for card in query.revealed) for query in yiji_player.selections] == [
        top,
        (top[1],),
    ], "第一轮看两张、第二轮只看剩余的那张（不重新观看牌堆顶）"


# ---------------------------------------------------------------------------
# ⑧ 【遗计】私密观看：牌面只授予**技能拥有者**（票 15：其它视角 / 公开面都不得出现）
# ---------------------------------------------------------------------------


def test_yiji_watched_cards_reach_only_the_owner_view_and_stay_out_of_the_public_surface():
    """**私密观看**：观看不写任何视角快照 —— 其它座位读不出这两张，持有者拿在手里。

    用户口径（`acceptance.md` §C）："仅此技能拥有者观看，其他人不可见"。引擎侧的通道是
    询问的 ``revealed`` 授予（不写 ``PlayerView``、不落带牌面的 delta），故两条判据：
    其它座位的视角快照里**读不出**这两张（它们在牌堆顶，只有数量）；带牌面的移动只有
    "交给"那一条，且"观看"本身零搬牌。**"授予"这一半由谁看得见**（别人的载荷必须抹掉
    牌面）由接入层的 `tests/test_web.py::test_the_watched_cards_are_private_to_the_pending_seat`
    钉。
    """
    slash = _cards("slash")[0]
    deck = _deck_excluding(slash)
    top = deck[:2]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hero="guojia"), SeatSpec()],
        deck=deck,
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, amount=1, source=0),
        timing=Timing.DAMAGE_DEAL,
    )
    giver = 1
    players = [Scripted(), Scripted(_yiji_select), Scripted()]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )

    assert engine.state.player(giver).hand == [top[0], top[1]], "持有者拿在手里（观看后揭晓）"
    # ① 其它座位的视角快照：只读得出牌堆**数量**，读不出这两张亮牌。
    for seat in (0, 2):
        view = project(engine.state, seat)
        visible = _view_card_ids(view)
        assert not (visible & set(top)), (
            f"座位 {seat} 的视角里不该出现观看的牌面："
            f"{[engine.state.card(c).name for c in visible & set(top)]}"
        )
    # ② 公开记录流：观看**零搬牌**——带这两张牌面的移动只有"交给"那两条。
    watched_moves = [
        tuple(card.card_id for card in record.cards)
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and set(card.card_id for card in record.cards) & set(top)
    ]
    assert watched_moves == [(top[0],), (top[1],)], (
        f"观看不搬牌；两张各有一条'交给'移动：{watched_moves}"
    )


def _view_card_ids(view) -> set[int]:
    """``PlayerView`` 里所有**带牌面**的 ``CardRef`` 的 id（自己手牌 + 公开区）。"""
    refs = list(view.self_hand) + list(view.discard) + list(view.processing)
    for player in view.players:
        refs += list(player.equip) + list(player.judge)
    return {int(ref.card_id) for ref in refs}


def test_foreign_damage_does_not_offer_jianxiong_to_the_unhurt_owner():
    """**别人受伤 ⇒ 曹操不该被问【奸雄】**（与【遗计】同一个缺口）。

    派发环会给**每个存活玩家**的实例求条件，而 ``_jianxiong_condition`` 只判"渠道牌还在
    处理区"，没判"受伤的是不是曹操"——于是任何人挨打，曹操都能顺手把那张牌拿走。
    同族的【反馈】没有这个缺口：它自带"来源不是自己"的守卫（``_fankui_source``）。
    """
    engine, _players = _damage_engine(target=SeatSpec(), source_seat=SeatSpec(hero="caocao"), amount=1)

    assert _activation_count(engine, JIANXIONG) == 0, (
        "受伤的是座位 1、装【奸雄】的是座位 0（曹操）⇒ 不该问"
    )


# ---------------------------------------------------------------------------
# ⑨ 夏侯惇【刚烈】（M6 P0 票 01）：受伤后判定，非红桃 ⇒ **伤害来源**二选一
#
# 官方 §九 L960–961：「当你受到伤害后，你可以进行判定，若结果不为红桃，则伤害来源
# 选择一项：弃置两张手牌，或受到你造成的 1 点伤害。」
#
# 与同族三条的差别只有两处，都在**询问面**上：判定结果要看**花色**（红桃终止；方块是
# 红色但**不**终止），且选项 / 选牌问的是**伤害来源**（``actor`` = 来源，不是技能持有者）。
# ---------------------------------------------------------------------------

GANGLIE = "hero.xiahoudun.ganglie"

HEARTS = Suit.HEART
DIAMOND = Suit.DIAMOND
SPADE = Suit.SPADE

GANGGLIE_OPTIONS = ("discard_two", "take_damage")
"""【刚烈】的两个选项文本：弃置两张手牌 / 受到你造成的 1 点伤害。"""


def _suit_card(suit: Suit, *, used: set[int] | None = None) -> int:
    """标准 108 张里第一张 ``suit`` 花色的牌 id（判定牌可控用）。"""
    used = used or set()
    for index, card in enumerate(PACK.deck.cards):
        if card.suit is suit and index not in used:
            return index
    raise AssertionError(f"标准 108 张里没有 {suit} 花色的牌")


class _GanglieSource:
    """伤害来源的脚本：应答【刚烈】的选项步与"弃两张手牌"的选牌步。"""

    def __init__(self, *, choice: str | None = None) -> None:
        self.choice = choice
        self.options: list = []
        self.selections: list = []

    def respond(self, query):
        if query.kind == "SELECT_OPTION" and str(query.skill_id).startswith("ganglie"):
            self.options.append(query)
            for action in query.legal_actions:
                if isinstance(action, SelectOption) and action.choice == self.choice:
                    return action
            return query.legal_actions[0]
        if query.kind == "SELECT_CARDS":
            self.selections.append(query)
            for action in query.legal_actions:
                if isinstance(action, SelectCards) and len(action.picks) == 2:
                    return action
            raise AssertionError("【刚烈】的「弃两张手牌」没有两选的候选")
        return _pass_or_first(query)


def _ganglie_engine(
    *,
    judge_suit: Suit = SPADE,
    source_hand: tuple[int, ...] = (),
    target: int = 1,
    holder: int = 1,
    source: int | None = 0,
    seats: int = 2,
    amount: int = 1,
    choice: str | None = None,
):
    """压一个 DAMAGE 子帧（打向 ``target``），推进到**该帧出栈**。

    ``holder`` 座位是夏侯惇；``target`` 是挨打的人（正例两者相同，反例用它造"别人挨打"）。
    牌堆顶 = ``judge_suit`` 的一张 ⇒【刚烈】的判定结果可控。
    返回 ``(engine, 来源脚本, 判定牌 id)``。
    """
    judge = _suit_card(judge_suit)
    channel = _cards("slash")[0]
    specs = [SeatSpec() for _ in range(seats)]
    if source is not None:
        specs[source] = SeatSpec(hand=tuple(source_hand))
    specs[holder] = SeatSpec(hero="xiahoudun")
    used = {judge, channel, *source_hand}
    deck = tuple(index for index in range(len(PACK.deck.cards)) if index not in used)
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=(judge, *deck),
        processing=(channel,),
    )
    engine = Engine.from_state(state, seed=7)
    source_player = _GanglieSource(choice=choice)
    players = [Scripted() for _ in range(seats)]
    if source is not None:
        players[source] = source_player
    frame = engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": source,
            "targets": (target,),
            "card": state.card(channel),
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": target,
            "channel": state.card(channel),
            "nature": "NORMAL",
            "chain": False,
            "amount": amount,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "frame"
            and record.op == "pop"
            and record.frame_id == frame.frame_id
            for record in e.records
        ),
    )
    return engine, source_player, judge


def _damage_deal_records(engine) -> list[tuple[int | None, tuple[int, ...]]]:
    """``DAMAGE_DEAL`` 时机记录的 ``(actor, targets)`` 序列。"""
    return [
        (record.actor, tuple(record.targets))
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.DAMAGE_DEAL
    ]


def test_ganglie_does_nothing_when_the_judgment_is_a_heart():
    """红桃 ⇒ 判定终止，**连"二选一"都不问**（规则"若结果不为红桃"）。"""
    hand = tuple(_cards("dodge")[:2])
    engine, source, judge = _ganglie_engine(
        judge_suit=HEARTS, source_hand=hand, choice="take_damage"
    )

    assert _activation_count(engine, GANGLIE) == 1, "受伤后问一次「是否发动」"
    assert source.options == [], "红桃 ⇒ 不结算，不向伤害来源发选项询问"
    assert engine.state.player(0).hp == 4, "伤害来源不掉血"
    assert engine.state.player(0).hand == list(hand), "伤害来源不弃牌"
    assert judge in engine.state.discard, "判定牌照常入弃牌堆"


def test_ganglie_a_diamond_is_not_a_heart_so_the_source_takes_one_damage():
    """方块是**红色但不是红桃** ⇒ 仍要结算（"不为红桃"不是"为黑色"）。"""
    hand = tuple(_cards("dodge")[:2])
    engine, source, _judge = _ganglie_engine(
        judge_suit=DIAMOND, source_hand=hand, choice="take_damage"
    )

    assert len(source.options) == 1, "非红桃 ⇒ 向伤害来源发一次二选一"
    assert source.options[0].options == GANGGLIE_OPTIONS
    assert source.options[0].actor == 0, "问的是**伤害来源**，不是技能持有者"
    assert engine.state.player(0).hp == 3, "选「受到你造成的 1 点伤害」⇒ 来源掉 1 点"
    assert engine.state.player(0).hand == list(hand), "没选弃牌 ⇒ 手牌一张不少"
    assert _damage_deal_records(engine) == [(0, (1,)), (1, (0,))], (
        "第二次伤害的来源（actor）必须是夏侯惇，目标必须是伤害来源"
    )


def test_ganglie_a_spade_makes_the_source_discard_two_hand_cards():
    """黑桃 ⇒ 非红桃；选「弃置两张手牌」⇒ 来源自己选牌、进弃牌堆，他不掉血。"""
    hand = tuple(_cards("dodge")[:2])
    engine, source, judge = _ganglie_engine(
        judge_suit=SPADE, source_hand=hand, choice="discard_two"
    )

    assert len(source.options) == 1
    assert source.options[0].options == GANGGLIE_OPTIONS
    assert len(source.selections) == 1, "弃两张手牌要问来源选哪两张"
    assert source.selections[0].actor == 0
    assert len(engine.state.player(0).hand) == 0
    assert set(hand) <= set(engine.state.discard)
    assert engine.state.player(0).hp == 4
    assert judge in engine.state.discard


def test_ganglie_offers_only_the_damage_option_when_the_source_has_one_hand_card():
    """手牌不足两张 ⇒ 只剩「受到 1 点伤害」一个选项（规则允不出的选项不给）。"""
    hand = (_cards("dodge")[0],)
    engine, source, _judge = _ganglie_engine(
        judge_suit=SPADE, source_hand=hand, choice="take_damage"
    )

    assert len(source.options) == 1
    assert source.options[0].options == ("take_damage",)
    assert engine.state.player(0).hand == list(hand), "不够两张 ⇒ 不弃牌"
    assert engine.state.player(0).hp == 3


def test_ganglie_is_not_offered_when_the_damage_has_no_source():
    """无来源伤害（【闪电】一类）⇒ 没有"伤害来源"可问 ⇒ 不发动（连询问都不发）。"""
    engine, _source, _judge = _ganglie_engine(source=None, seats=2)

    assert _activation_count(engine, GANGLIE) == 0
    assert not any(
        record.kind == "query" and record.query.kind == "SELECT_OPTION"
        for record in engine.records
    )


def test_ganglie_is_not_offered_when_someone_else_takes_the_damage():
    """**别人受伤 ⇒ 夏侯惇不被问**（条件必须自校"受伤的是不是持有者"）。"""
    engine, _source, _judge = _ganglie_engine(target=2, holder=1, seats=3)

    assert _activation_count(engine, GANGLIE) == 0
    assert engine.state.player(2).hp == 3, "别人照常掉血（伤害本身不受影响）"


# ---------------------------------------------------------------------------
# ⑦ 同一时机多名角色：**先逐角色**（当前回合角色起逆时针），同一角色内部才按优先级
#    规则原文 = `三国杀详细规则.txt` §4.16「同一时机涉及多个角色时的两级顺序」（票 04
#    落地）；本票（05）把它落到派发链序上。回归住在本文件是票面指定的落点（§5）——
#    与上面那条「NEAR_DEATH 先于 DAMAGE_AFTER」同属"时机次序"判据家族。
# ---------------------------------------------------------------------------


def _multi_actor_move_engine():
    """一次 ``hand(2) → hand(3)`` 的移动同时点亮**两个不同座位**的 ``MOVE_AFTER`` 钩子。

    局面（`.scratch/flow-resume-step-cancel/probe_order_multi_actor.py` 已证可达）：

    - 座位 0 = 当前回合角色，无技能；
    - 座位 1 = 无技能；
    - 座位 2 = 标陆逊，手里**恰好一张** ⇒ 失去最后的手牌 ⇒ 【连营】；
    - 座位 3 = 界夏侯惇 ⇒ 摸牌阶段外获得牌 ⇒ 【清俭】。

    真实对局里这个移动形状就是【反馈】（把伤害来源的一张牌搬进自己手牌）；这里直接经
    移动入口复刻它，省掉"先造成伤害再答两问"的脚手架。返回 ``(engine, players, asks)``，
    ``asks`` 是**询问序列本身**（``(actor, skill_id)`` 按记录流先后）。
    """
    card = _cards("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(),
            SeatSpec(),
            SeatSpec(hand=(card,), hero="luxun"),
            SeatSpec(hero="jie_xiahoudun"),
        ],
        deck=_deck_excluding(card),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    players = [Scripted() for _ in range(4)]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.PHASE_PLAY_START
            for record in e.records
        ),
    )
    engine.move_in_frame(
        None,
        engine.state.refs((card,)),
        to_zone=ZoneRef(Zone.HAND, 3),
        reason=MoveReason.LOSE,
        owner=3,
        actor=3,
    )

    def asks() -> list[tuple[int, str]]:
        return [
            (record.query.actor, record.query.skill_id)
            for record in engine.records
            if record.kind == "query"
            and record.query.kind == "SKILL_ACTIVATION"
            and record.query.skill_id in (LIANYING, QINGJIAN)
        ]

    _advance(engine, players, lambda e: len(asks()) == 2)
    return engine, players, asks


def test_a_multi_actor_move_after_is_asked_seat_by_seat_from_the_turn_seat():
    """同一时机两个座位都能派发 ⇒ 先问环上更早的座位（座位 2，不是字典序更小的座位 3）。

    规则（§4.16 两级顺序）：**先逐角色**——从当前回合角色起逆时针，对每一名角色处理完
    这个时机，再轮到下一名角色；**同一角色内部**多个技能才按优先级选一条。两级不可
    互换：不是"先按优先级把不同角色的技能排成一队"。当前回合角色 = 座位 0 ⇒ 环是
    ``0 → 1 → 2 → 3`` ⇒ 座位 2 先被问。

    旧实现按实例全序 ``(priority_class, skill_id, owner)`` 派发，两条都是武将档（0）
    ⇒ 比 ``skill_id``：``hero.jie_xiahoudun.qingjian`` < ``hero.luxun.lianying``
    ⇒ **座位 3 先被问**，与座次顺序相反。

    判据比较**询问序列本身**（`CODING_STANDARDS.md` §4：不 ``sorted()`` / 不去重）：
    先问谁、问的是哪条技能，两件事实一起断。
    """
    _engine, _players, asks = _multi_actor_move_engine()

    assert asks() == [(2, LIANYING), (3, QINGJIAN)], (
        "同一 MOVE_AFTER 上两名角色都能派发时，链序必须按「当前回合角色起逆时针」"
        f"逐角色（座位 2 先于座位 3）；实得询问序列 {asks()}"
    )


def _equipment_vs_hero_move_engine():
    """一次 ``equip(2) → hand(3)`` 同时点亮两个**档位方向与座次方向相反**的 ``MOVE_AFTER`` 钩子。

    上一条形状（``hand(2) → hand(3)``）的两条钩子**同是武将档**（0），故它只钉住了"不按
    ``skill_id`` 排"这一半；「两级**不可互换**」（§4.16）还要求"不按优先级把不同角色的技能
    排成一队"。要分辨这一半，档位方向必须与座次方向相反。钩子清单里只有 6 条
    ``MOVE_AFTER``，能凑出这个形状的配对只有一对（白银狮子是装备档、界【清俭】是武将档）：

    白银狮子只住在 ``standard_ex_160`` 档，故本用例自带这个档（档位纪律：显式选档）。局面：

    - 座位 0 = 当前回合角色，无技能；座位 1 无技能；
    - 座位 2 = 已受伤（2/4）且装着**白银狮子**（``equip.silver_lion``，
      ``priority_class = 1`` **装备档**）⇒ 失去它 ⇒ 压 ``RECOVER`` 帧回复 1 点；
    - 座位 3 = 界夏侯惇（``hero.jie_xiahoudun.qingjian``，``priority_class = 0`` **武将档**）
      ⇒ 这张牌进了自己的手牌区 ⇒ 【清俭】的"是否发动"询问。

    座位环 = ``0 → 1 → 2 → 3``（``turn_seat = 0``）：**座位优先** ⇒ 座位 2 的装备钩子先
    落（压 ``RECOVER`` 帧）；**优先级优先** ⇒ 座位 3 的武将钩子先落（先发【清俭】询问）。

    返回 ``(engine, players, order, hp_deltas)``：``order`` 是记录流里这两件事的先后
    （原样读记录流，不 ``sorted()`` / 不去重）。
    """
    pack = load_content_pack(deck_profile="standard_ex_160")
    silver = cards_of_type(pack, "silver_lion")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(),
            SeatSpec(),
            SeatSpec(hp=2, hp_max=4, equip=(silver,)),
            SeatSpec(hero="jie_xiahoudun"),
        ],
        deck=deck_excluding(pack, silver),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    # 本判据只读**次序**，故【清俭】一律不发动（答 ``Pass``）：它的选择面与次序无关。
    players = [Scripted(activate=False) for _ in range(4)]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.PHASE_PLAY_START
            for record in e.records
        ),
    )
    engine.move_in_frame(
        None,
        engine.state.refs((silver,)),
        to_zone=ZoneRef(Zone.HAND, 3),
        reason=MoveReason.LOSE,
        owner=3,
        actor=3,
    )

    def order() -> list[tuple]:
        marks: list[tuple] = []
        for record in engine.records:
            if (
                record.kind == "frame"
                and record.op == "push"
                and record.frame_kind is FrameKind.RECOVER
            ):
                marks.append(("silver_lion_recover",))
            elif (
                record.kind == "query"
                and record.query.kind == "SKILL_ACTIVATION"
                and record.query.skill_id == QINGJIAN
            ):
                marks.append(("qingjian_ask", record.query.actor))
        return marks

    def hp_deltas() -> list[tuple[int, int, int]]:
        return [
            (record.seat, record.before, record.after)
            for record in engine.records
            if record.kind == "delta" and record.delta_type == "hp_change"
        ]

    # 记录流要收齐三件事才停：回复落 hp、``RECOVER`` 出栈、界【清俭】的询问。依赖门控
    # （用户 2026-12-12 签）让"兄弟钩子"排在回复结算之后，故不能停在 hp 一变就收。
    def settled(e) -> bool:
        records = e.records
        asked = any(
            record.kind == "query"
            and record.query.kind == "SKILL_ACTIVATION"
            and record.query.skill_id == QINGJIAN
            for record in records
        )
        popped = any(
            record.kind == "frame"
            and record.frame_kind is FrameKind.RECOVER
            and record.op == "pop"
            for record in records
        )
        return bool(hp_deltas()) and asked and popped

    _advance(engine, players, settled)
    return engine, players, order, hp_deltas


def test_a_seat_major_chain_beats_priority_class_across_role_boundaries():
    """§4.16 两级顺序**不可互换**：座位环名次先于``priority_class``，即使优先级相反。

    座位 2 = 白银狮子（装备档 1）、座位 3 = 界【清俭】（武将档 0），两者在同一次
    ``equip(2) → hand(3)`` 上同时触发，座次方向（2 在 3 之前）与档位方向（0 在 1 之前）
    **相反**。§4.16 明写「不是『先按优先级把不同角色的技能排成一队』」⇒ 必须是座位 2 的
    ``RECOVER`` 帧先进记录流，界【清俭】的询问在后。

    判据比较**记录流次序本身**（`CODING_STANDARDS.md` §4：不 ``sorted()`` / 不去重）：
    两件事的先后就是这条判据要断的东西，故直接比序列。
    """
    _engine, _players, order, hp_deltas = _equipment_vs_hero_move_engine()

    assert order() == [("silver_lion_recover",), ("qingjian_ask", 3)], (
        "座位 2（装备档 1）与座位 3（武将档 0）在同一次移动上同时触发时，链序必须"
        "**先逐角色**（座位 2 先于座位 3），不许按 priority_class 把两名角色排成一队；"
        f"实得记录流次序 {order()}"
    )
    # 座位 2 的钩子不是空响：回复真的落了 hp（2 → 3），故上面那条"RECOVER 帧在询问之前"
    # 断的是真事件；【清俭】答的是 Pass，故没有第二条 hp 变动。
    assert hp_deltas() == [(2, 2, 3)]


def test_a_sibling_hook_waits_until_the_pushed_recover_frame_finishes():
    """§3.1 依赖门控（用户 2026-12-12 签）：子帧先结算完，兄弟钩子才被问。

    座位 2 的【白银狮子】压出 ``RECOVER``，座位 3 的【清俭】是同一轮派发的下一个钩子。
    旧形状：续跑发生在回复结算之前 ⇒ 【清俭】先问、回复后落地。判据 = 回复的 ``hp_change``
    与 ``RECOVER`` 出栈都排在【清俭】询问之前（记录流次序，不排序 / 不去重）。
    """
    engine, _players, _order, _hp_deltas = _equipment_vs_hero_move_engine()

    records = list(engine.records)
    ask = next(
        record
        for record in records
        if record.kind == "query"
        and record.query.kind == "SKILL_ACTIVATION"
        and record.query.skill_id == QINGJIAN
    )
    hp = next(
        record
        for record in records
        if record.kind == "delta" and record.delta_type == "hp_change"
    )
    pop = next(
        record
        for record in records
        if record.kind == "frame"
        and record.frame_kind is FrameKind.RECOVER
        and record.op == "pop"
    )
    assert hp.seq < ask.seq, "回复先落地，兄弟钩子后才被问（旧形状：先问清俭、回复后落地）"
    assert pop.seq < ask.seq, "RECOVER 帧出栈并收尾之后，同一次派发才续跑"


def test_yiji_does_not_move_the_same_cards_again_when_the_receiver_relocates_one():
    """【遗计】交出两张 ⇒ 收牌人的【清俭】把其中一张转交别人，遗计**不得再搬一遍**。

    ``move_in_frame`` 返回 ``"stay"`` 的意思是「牌**已经搬完**了，只是『失去牌后』的钩子
    挂起了」（它的重入守卫是 ``_OPERATION_CURSOR`` + "牌已在目标区"两个条件）。旧实现把「这一批
    已交出」的进度记在这次移动**之后**，于是重入时又搬一遍——而此时【清俭】已经把其中一张
    搬去了别的座位，两张的来源区不同 ⇒ ``ValueError: 一次 move_card 只能有一个来源区域``
    （wuming 票 01 的 5 人局实测：郭嘉 + 界夏侯惇 同场，新武将入池改变了发将 ⇒ 既有崩溃被
    踩到。本用例把那条路径钉成 2 人构造局面，不依赖种子）。
    """
    slash = _cards("slash")[0]
    deck = _deck_excluding(slash)
    top = deck[:2]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jie_xiahoudun"), SeatSpec(hero="guojia")],
        deck=deck,
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, amount=1, source=0),
        timing=Timing.DAMAGE_DEAL,
    )
    handled: dict[str, int] = {}

    def yiji_select(query, _index):
        """一次把两张交给座位 0（界夏侯惇 = 【清俭】的持有者、本次移动的收牌人）。"""
        if query.kind == "SELECT_OPTION":
            return _yiji_give_to(0)(query)
        return next(
            action
            for action in query.legal_actions
            if isinstance(action, SelectCards) and action.picks == (0, 1)
        )

    def qingjian_select(query, _index):
        """【清俭】从刚到手的两张里挑一张，转交给**座位 1**（郭嘉）。"""
        if query.kind != "SELECT_CARDS":
            wanted = "seat:1"
            return next(
                action
                for action in query.legal_actions
                if getattr(action, "choice", None) == wanted
            )
        index = next(
            i
            for i, slot in enumerate(query.slots)
            if slot.card is not None and slot.card.card_id in set(top)
        )
        handled["moved"] = query.slots[index].card.card_id
        return next(
            action
            for action in query.legal_actions
            if isinstance(action, SelectCards) and action.picks == (index,)
        )

    players = [Scripted(qingjian_select), Scripted(yiji_select)]
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )

    relocated = handled["moved"]
    survivor = next(card_id for card_id in top if card_id != relocated)
    assert relocated in engine.state.player(1).hand, "【清俭】把这张转交给了郭嘉"
    assert survivor in engine.state.player(0).hand, "另一张留在收牌人手里（没被再搬一次）"
    assert _total_cards(engine.state) == len(PACK.deck.cards), "牌守恒仍成立"
    assert engine.state.deck == list(deck[2:]), "两张亮牌没有回到牌堆"


# ---------------------------------------------------------------------------
# ⑦ 界郭嘉【遗计】= 预发动分配（bug-batch 2026q4 票 03 / spec R7 + R8）
#
# 复合动作的编码（R8）：``picks`` = 第一轮选牌 ++ 第二轮选牌；``choices`` = 模式
# （``other`` / ``self``）++ 每一轮的收牌座位。故"两张一次给一人"与"分两轮给一人"在
# **界面上**是两条路（选 2 张 + 1 人 / 各选 1 张 + 各点 1 人），结果等价。
# ---------------------------------------------------------------------------

JIE_YIJI = "hero.jie_guojia.yiji"
JIE_YIJI_OTHER = "other"
JIE_YIJI_SELF = "self"


def _jie_yiji_hand() -> tuple[int, int, int]:
    """界郭嘉受伤**之前**的手牌（三张；摸牌由 prelude 在清单之前做）。"""
    return (_cards("slash")[1], _cards("peach")[1], _cards("dodge")[1])


def _jie_yiji_bare_activation(query) -> ActivateSkill:
    """这一问里那条**裸**「是否发动」候选（无 picks / choices；两段式的第一问用它）。"""
    return next(
        action
        for action in query.legal_actions
        if isinstance(action, ActivateSkill) and action.skill_id == JIE_YIJI
    )


def _jie_yiji_second_ask(engine, players):
    """在第一问上答「发动」，推进到**带清单的第二问**（bug-batch 票 12 的两段式）。

    判据 = 同一个 ``skill_id`` 的下一问**带清单**（``preactivation`` 非空）：第一问只问
    「是否发动」、清单要等 prelude 摸两张之后才铺得出来。
    """
    query = engine.pending
    assert query is not None and getattr(query, "skill_id", None) == JIE_YIJI
    assert not (getattr(query, "preactivation", ()) or ()), "第一问不带清单"
    engine.submit(_jie_yiji_bare_activation(query))
    _advance(
        engine,
        players,
        lambda e: e.pending is not None
        and getattr(e.pending, "skill_id", None) == JIE_YIJI
        and bool(getattr(e.pending, "preactivation", ())),
    )
    assert engine.pending is not None, "接受之后必须有带清单的第二问"
    return engine.pending


def _jie_yiji_ready(
    *, seats_after: int = 1, hand: tuple[int, ...] | None = None, accept: bool = True
):
    """压一个 1 点伤害、推进到界【遗计】的「是否发动」询问。

    返回 ``(engine, players, 摸到的两张)``。bug-batch 票 12 起「是否发动」是**两问**：
    第一问不带清单（拒绝 ⇒ **零摸牌**），接受之后才摸两张。``accept=True``（缺省）⇒ 在
    第一问上答「发动」、停在**带清单的第二问**：到达这一问时，持有者的手牌 = 受伤前
    手牌 ++ 牌堆顶两张，清单的选牌池也铺的是这一份（票 03 / 票 10 的锚读的都是它）。
    ``accept=False`` ⇒ 停在**第一问**（票 12 的两条新锚：拒绝零摸牌 / 只有接受才摸牌）。
    ``hand`` 给 0 / 1 张的局面（票面「可发动性」两条锚）。
    """
    if hand is None:
        hand = _jie_yiji_hand()
    slash = _cards("slash")[0]
    top = (_cards("peach")[0], _cards("dodge")[0])
    specs = [
        SeatSpec(),
        SeatSpec(hp=3, hp_max=3, hero="jie_guojia", hand=hand),
        *[SeatSpec() for _ in range(seats_after)],
    ]
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=(*top, *_deck_excluding(slash, *hand, *top)),
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)
    players = [Scripted() for _ in specs]
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, amount=1, source=0),
        timing=Timing.DAMAGE_DEAL,
    )
    _advance(
        engine,
        players,
        lambda e: e.pending is not None
        and getattr(e.pending, "skill_id", None) == JIE_YIJI,
    )
    assert engine.pending is not None, "受伤后必须停在界【遗计】的「是否发动」"
    if accept:
        _jie_yiji_second_ask(engine, players)
    return engine, players, top


def _jie_yiji_action(query, *, picks=(), choices=()) -> ActivateSkill:
    """按清单拼一次复合动作（``answers_seq`` 取当前询问）。"""
    return ActivateSkill(
        skill_id=JIE_YIJI,
        picks=tuple(picks),
        choices=tuple(choices),
        answers_seq=query.seq,
    )


def _finish_damage(engine, players) -> None:
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )


def _put_moves(engine) -> list[tuple[tuple[int, ...], int | None]]:
    """记录流里**交给别人**的搬牌：``(牌 id, 收件座位)`` 按发生次序。"""
    out: list[tuple[tuple[int, ...], int | None]] = []
    for record in engine.records:
        if record.kind != "delta" or record.delta_type != "card_move":
            continue
        if record.reason is not MoveReason.PUT:
            continue
        out.append(
            (
                tuple(card.card_id for card in record.cards),
                record.to_zone.seat,
            )
        )
    return out


def _card_moves(engine, reason: MoveReason) -> list[tuple[int, int]]:
    """记录流里指定原因的搬牌：``(记录序号, 牌 id)``（每张牌一项，按发生次序）。

    顺序锚（票面「要做什么 6」第一条）读的是**记录序**，不是批内快照：摸两张必须出现在
    任何 ``PUT`` 之前。
    """
    return [
        (index, card.card_id)
        for index, record in enumerate(engine.records)
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is reason
        for card in record.cards
    ]


def _jie_yiji_card_options(query, step_name: str) -> set[int]:
    """界【遗计】清单里某一步铺出的**手牌候选**（``StepPool.options`` 的并集）。

    读的是询问自带的清单 —— 也就是玩家真正看到的那一份。摸牌若仍在清单之后，这里会少
    掉牌堆顶那两张（票 10 的报障形态）。
    """
    for step in query.preactivation:
        if step.name == step_name:
            return {int(card_id) for row in step.pool for card_id in row.options}
    raise AssertionError(f"清单里没有 {step_name!r} 这一步")


def test_jie_yiji_draws_before_the_distribution_steps():
    """顺序锚：两条摸牌（``DRAW``）出现在**任何** ``PUT`` 之前。

    票面「要做什么 1」：摸两张在清单的牌池之前 —— 询问下发时两张已经在手，分配步才铺得
    出它们。按**记录序**断言（摸牌 → 询问 → 应答 → 逐张 PUT）。
    """
    h1, _h2, _h3 = _jie_yiji_hand()
    engine, players, top = _jie_yiji_ready()
    query = engine.pending

    engine.submit(
        _jie_yiji_action(query, picks=(h1,), choices=(JIE_YIJI_OTHER, "seat:0"))
    )
    _finish_damage(engine, players)

    draws = _card_moves(engine, MoveReason.DRAW)
    puts = _card_moves(engine, MoveReason.PUT)
    assert [card_id for _index, card_id in draws] == list(top), "先摸牌堆顶两张"
    assert len(puts) == 1, "只交了一张"
    assert max(index for index, _card_id in draws) < min(
        index for index, _card_id in puts
    ), f"两条摸牌必须先于任何 PUT（记录序：draws={draws} puts={puts}）"


def test_jie_yiji_can_give_a_card_that_was_just_drawn():
    """新摸的牌可被选中：受伤前只有 1 张手牌，把**刚摸到的那张**交出去。

    构造：手牌 = 1 张；牌堆顶两张 = ``top``。询问下发时手牌已是 3 张，清单的 ``give1``
    池里既有原来那张、也有 ``top`` 两张 —— 选 ``top[0]`` 提交，PUT 的就是它。
    """
    only = _jie_yiji_hand()[0]
    engine, players, top = _jie_yiji_ready(hand=(only,))
    query = engine.pending

    assert engine.state.player(1).hand == [only, *top], "摸牌已在询问之前发生"
    options = _jie_yiji_card_options(query, "give1")
    assert options == {only, *top}, f"选牌池必须是摸牌后的整手牌：{options}"

    engine.submit(
        _jie_yiji_action(query, picks=(top[0],), choices=(JIE_YIJI_OTHER, "seat:0"))
    )
    _finish_damage(engine, players)

    assert _put_moves(engine) == [((top[0],), 0)], "交出去的正是刚摸到的那张"
    assert engine.state.player(0).hand == [top[0]]
    assert engine.state.player(1).hand == [only, top[1]], "原来那张与另一张新牌留在手里"
    assert _total_cards(engine.state) == len(PACK.deck.cards)


def test_jie_yiji_is_offered_with_one_hand_card_and_can_give_one():
    """可发动性（1 张手牌）：清单非空，且可以**只交 1 张**（原来的那张）。"""
    only = _jie_yiji_hand()[0]
    engine, players, top = _jie_yiji_ready(hand=(only,))
    query = engine.pending

    assert query is not None and query.skill_id == JIE_YIJI, "1 张手牌也必须问「是否发动」"
    assert {step.name for step in query.preactivation} >= {
        "give_mode",
        "give1",
        "seat1",
    }, "清单必须有选项步与第一轮选牌 / 选人"
    assert len(_jie_yiji_card_options(query, "give1")) == 3, "1 + 刚摸的 2"

    engine.submit(
        _jie_yiji_action(query, picks=(only,), choices=(JIE_YIJI_OTHER, "seat:0"))
    )
    _finish_damage(engine, players)

    assert _put_moves(engine) == [((only,), 0)], "只交 1 张是合法的一次分配"
    assert engine.state.player(1).hand == list(top), "摸到的两张留在手里"


def test_jie_yiji_is_offered_with_no_hand_cards():
    """可发动性（0 张手牌）：照常问「是否发动」，摸两张后能交 1~2 张。"""
    engine, players, top = _jie_yiji_ready(hand=())
    query = engine.pending

    assert query is not None and query.skill_id == JIE_YIJI, "0 张手牌也发得动"
    assert _jie_yiji_card_options(query, "give1") == set(top), (
        "摸两张发生在清单的牌池之前，故 0 张手牌时清单也非空"
    )
    assert {"give2", "seat2"} <= {step.name for step in query.preactivation}

    engine.submit(
        _jie_yiji_action(
            query, picks=top, choices=(JIE_YIJI_OTHER, "seat:0")
        )
    )
    _finish_damage(engine, players)

    assert _put_moves(engine) == [((top[0],), 0), ((top[1],), 0)], "两张都交给同一人"
    assert engine.state.player(1).hand == [], "两张都交出去了"
    assert _total_cards(engine.state) == len(PACK.deck.cards)


def test_jie_yiji_gives_two_cards_to_one_seat_in_one_submit():
    """两张给一人：选 2 张 + 1 人 ⇒ **一次** ``ActivateSkill`` 两条 ``card_move`` 到同一人。"""
    h1, h2, h3 = _jie_yiji_hand()
    engine, players, top = _jie_yiji_ready()
    query = engine.pending

    engine.submit(
        _jie_yiji_action(
            query, picks=(h1, h2), choices=(JIE_YIJI_OTHER, "seat:0")
        )
    )
    _finish_damage(engine, players)

    assert _put_moves(engine) == [((h1,), 0), ((h2,), 0)], (
        "一次提交里两张牌各一条 PUT，收件人都是座位 0"
    )
    assert set(engine.state.player(0).hand) == {h1, h2}
    assert engine.state.player(1).hand == [h3, *top], "只摸两张，没交出去的留在手里"
    assert _total_cards(engine.state) == len(PACK.deck.cards), "牌守恒仍成立"


def test_jie_yiji_distributes_one_card_to_two_seats_in_two_rounds():
    """两人各一张（分两轮）：第一轮 1 张 + A；第二轮 1 张 + B。"""
    h1, h2, h3 = _jie_yiji_hand()
    engine, players, top = _jie_yiji_ready(seats_after=2)
    query = engine.pending

    assert [step.name for step in query.preactivation][:3] == [
        "give_mode",
        "give1",
        "seat1",
    ], "清单第一步是「交给别人 / 留给自己」的选项步"
    assert {"give2", "seat2"} <= {step.name for step in query.preactivation}, (
        "第二轮的两步要在清单里（玩家据此再选一张 + 再点一人）"
    )

    engine.submit(
        _jie_yiji_action(
            query,
            picks=(h1, h2),
            choices=(JIE_YIJI_OTHER, "seat:0", "seat:2"),
        )
    )
    _finish_damage(engine, players)

    assert _put_moves(engine) == [((h1,), 0), ((h2,), 2)], (
        "两张分两轮：各 1 张，收件人按 choices 的座位次序配对"
    )
    assert engine.state.player(0).hand == [h1]
    assert engine.state.player(2).hand == [h2]
    assert engine.state.player(1).hand == [h3, *top]


def test_jie_yiji_can_give_two_cards_to_the_same_seat_in_two_rounds():
    """同一人分两次：两轮都给 A ⇒ A 收到 2 张，且清单里第二轮步骤确实出现过。"""
    h1, h2, h3 = _jie_yiji_hand()
    engine, players, top = _jie_yiji_ready()
    query = engine.pending
    manifest = [step.name for step in query.preactivation]
    assert manifest == ["give_mode", "give1", "seat1", "give2", "seat2"], (
        "清单快照：第二轮（``give2`` / ``seat2``）在玩家选牌之前就在清单里——"
        f"『两轮给同一人』因此是**界面上真的走了第二轮**，不只是结果等价：{manifest}"
    )

    engine.submit(
        _jie_yiji_action(
            query,
            # 两轮各 1 张、座位都点 A：choices 里两个相同的 seat（R8 的"分两次给同一人"）。
            picks=(h1, h2),
            choices=(JIE_YIJI_OTHER, "seat:0", "seat:0"),
        )
    )
    _finish_damage(engine, players)

    assert _put_moves(engine) == [((h1,), 0), ((h2,), 0)]
    assert set(engine.state.player(0).hand) == {h1, h2}
    assert engine.state.player(1).hand == [h3, *top]


def test_jie_yiji_keeps_the_two_drawn_cards_when_the_owner_picks_self():
    """留给自己：摸两张已在询问之前发生 ⇒ 零 PUT，但**保留**摸到的两张。

    旧名 ``test_jie_yiji_keeps_the_cards_when_the_owner_picks_self`` 不存在（superseded-by
    本测试：票 10 起摸牌在清单之前，故 ``self`` 不再等于"什么都没发生"）。
    """
    h1, h2, h3 = _jie_yiji_hand()
    engine, players, top = _jie_yiji_ready()
    query = engine.pending

    engine.submit(_jie_yiji_action(query, choices=(JIE_YIJI_SELF,)))
    _finish_damage(engine, players)

    assert _put_moves(engine) == [], "选「留给自己」⇒ 一张都不交出去"
    assert engine.state.player(1).hand == [h1, h2, h3, *top], "两张摸进自己手里"
    assert engine.state.player(0).hand == []
    assert _total_cards(engine.state) == len(PACK.deck.cards)


def test_jie_yiji_cancelling_after_the_draw_keeps_the_drawn_cards():
    """取消**已接受之后**的分配（``Pass`` 落在第二问）：零 PUT，但摸到的两张留在手里。

    票 12 的两段式：「是否发动」是第一问（拒绝 ⇒ 零摸牌，见
    :func:`test_jie_yiji_declining_the_activation_draws_nothing`）；本测试停在**带清单的
    第二问**上放弃 ⇒ 摸牌已由 ``prelude`` 在"接受之后"发生，故只保证**零 PUT**，不回退
    摸牌 —— 票面「要做什么 3」：不再宣称零副作用。

    旧名 ``test_jie_yiji_cancelling_the_preactivation_leaves_no_side_effect`` 不存在
    （superseded-by 本测试：它断言的"不摸牌"正是票 10 否掉的旧读法）。
    """
    hand = _jie_yiji_hand()
    engine, players, top = _jie_yiji_ready()
    query = engine.pending
    deck_after_draw = list(engine.state.deck)

    assert query.preactivation, "本测试放弃的是**接受之后**的清单那一问"
    engine.submit(Pass(answers_seq=query.seq))
    _finish_damage(engine, players)

    assert _put_moves(engine) == [], "放弃发动 ⇒ 一条 PUT 都没有"
    assert engine.state.player(1).hand == [*hand, *top], "摸到的两张留在手里"
    assert list(engine.state.deck) == deck_after_draw, "取消不再摸第二次，牌堆不动"
    assert _total_cards(engine.state) == len(PACK.deck.cards)


def test_jie_yiji_declining_the_activation_draws_nothing():
    """拒绝发动 ⇒ **零摸牌**：手牌 / 牌堆不变、``card_move`` 零条、后续也不再问。

    票 12 修的正是票 10 的次生缺陷：摸两张原先跑在「是否发动」询问**之前**，于是选
    「不发动」会白摸两张（牌面「你可以摸两张牌」的「可以」覆盖整条技能）。
    """
    hand = _jie_yiji_hand()
    engine, players, _top = _jie_yiji_ready(accept=False)
    query = engine.pending
    deck_before = list(engine.state.deck)

    assert getattr(query, "skill_id", None) == JIE_YIJI, "第一问仍是「是否发动」"
    assert not (getattr(query, "preactivation", ()) or ()), "第一问不带清单"
    assert engine.state.player(1).hand == list(hand), "询问期间手牌还没多出两张"
    assert list(engine.state.deck) == deck_before, "询问期间牌堆也不动"

    engine.submit(Pass(answers_seq=query.seq))
    _finish_damage(engine, players)

    assert engine.state.player(1).hand == list(hand), "拒绝发动 ⇒ 手牌不变"
    assert list(engine.state.deck) == deck_before, "拒绝发动 ⇒ 牌堆不变"
    moves = [
        record
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "card_move"
    ]
    assert moves == [], f"拒绝发动 ⇒ 一条 card_move 都没有（实得 {len(moves)} 条）"
    asks = [
        record.query
        for record in engine.records
        if record.kind == "query" and getattr(record.query, "skill_id", None) == JIE_YIJI
    ]
    assert len(asks) == 1, "拒绝之后不再问（第二问只在接受之后才发）"
    assert _put_moves(engine) == [], "拒绝发动 ⇒ 零 PUT"
    assert _total_cards(engine.state) == len(PACK.deck.cards), "牌守恒仍成立"


def test_jie_yiji_draws_only_after_the_activation_is_accepted():
    """摸两张只在**接受之后**：第一问时手牌不变、记录序里 DRAW 晚于已接受的应答。

    两段式（票 12）：第一问只问「是否发动」（无清单）⇒ 答裸 ``ActivateSkill`` ⇒ prelude
    摸两张 ⇒ 第二问才带摸牌后的四步清单。判据两半：状态（第一问不多牌、第二问多牌）与
    记录序（DRAW 出现在那条**已接受**的 ``ActivateSkill`` 之后）。
    """
    hand = _jie_yiji_hand()
    engine, players, top = _jie_yiji_ready(accept=False)
    first = engine.pending
    deck_before = list(engine.state.deck)

    assert not (getattr(first, "preactivation", ()) or ()), "第一问不带清单"
    assert engine.state.player(1).hand == list(hand), "第一问时还没摸"
    assert engine.state.deck[:2] == list(top), "牌堆顶两张尚未被摸走"

    engine.submit(_jie_yiji_bare_activation(first))
    second = _advance(
        engine,
        players,
        lambda e: e.pending is not None
        and getattr(e.pending, "skill_id", None) == JIE_YIJI
        and bool(getattr(e.pending, "preactivation", ())),
    ).pending

    assert engine.state.player(1).hand == [*hand, *top], "接受之后才多出两张"
    assert list(engine.state.deck) == deck_before[2:], "牌堆顶两张已被摸走"
    assert second is not None and second.preactivation, "第二问带清单"
    assert [step.name for step in second.preactivation][:3] == [
        "give_mode",
        "give1",
        "seat1",
    ], "清单是摸牌后的四步（选项 + 第一轮 + 第二轮）"

    draws = _card_moves(engine, MoveReason.DRAW)
    assert [card_id for _index, card_id in draws] == list(top), "接受的正是牌堆顶两张"
    accepted = [
        index
        for index, record in enumerate(engine.records)
        if record.kind == "action" and record.accepted
    ]
    assert accepted, "第一问的「发动」必须先落一条已接受的动作"
    assert min(index for index, _card_id in draws) > min(accepted), (
        "记录序：DRAW 在**接受**之后（改前它在第一问之前）"
    )


def test_jie_fangzhu_cross_zone_discard_is_one_operation() -> None:
    """票 09：界【放逐】②弃"手牌一张 + 装备一张" ⇒ **一条操作、一次 ``MOVE_AFTER`` 派发**。

    记录流仍按来源区两条 ``card_move``；座位 2 的【弘援】② 只被问一次（整批 2 张失去）。
    旧实现按区手写循环 ⇒ 两条操作各 1 张 ⇒ 弘援② 不触发、时机被派发两次。
    """
    hand = _cards("dodge")[0]
    equip = cards_of_type(PACK, "chitu")[0]
    slash = _cards("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(hand,), equip=(equip,)),
            SeatSpec(hero="jie_caopi_mobile", hp=4, hp_max=5),
            SeatSpec(hp=4, hero="mou_zhugejin"),
        ],
        deck=_deck_excluding(hand, equip, slash),
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)

    def target_select(query, _index):
        if query.kind == "SELECT_OPTION":
            return next(
                action
                for action in query.legal_actions
                if isinstance(action, SelectOption)
                and str(action.choice) == "fangzhu_discard_hp"
            )
        return next(
            action
            for action in query.legal_actions
            if isinstance(action, SelectCards) and len(action.picks) == 2
        )

    def caopi_select(query, _index):
        if query.kind == "SELECT_OPTION":
            return next(
                action
                for action in query.legal_actions
                if isinstance(action, SelectOption)
                and str(action.choice) == "seat:0"
            )
        return _pass_or_first(query)

    players = [
        Scripted(select=target_select),
        Scripted(select=caopi_select),
        Scripted(),
    ]
    engine.push_frame(
        FrameKind.DAMAGE,
        _damage_frame(state, slash, amount=1, source=0),
        timing=Timing.DAMAGE_DEAL,
    )
    _advance(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )

    moves = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is MoveReason.DISCARD
        and record.from_zone.seat == 0
        and record.to_zone == ZoneRef(Zone.DISCARD)
    ]
    assert len(moves) == 2, "按来源区两条 card_move（手牌一条 / 装备一条）"
    assert {record.from_zone.zone for record in moves} == {Zone.HAND, Zone.EQUIP}
    assert all(record.owner == 0 for record in moves), "归属 = 弃置者（座位 0）"
    assert hand in engine.state.discard and equip in engine.state.discard
    assert equip not in engine.state.player(0).equip

    asks = [
        record
        for record in engine.records
        if record.kind == "query"
        and str(getattr(record.query, "skill_id", "")).startswith(
            "hongyuan:activate_loss"
        )
    ]
    assert len(asks) == 1, "跨区一次失去 2 张 ⇒ 弘援② 只被问一次"

    dispatches = [
        record
        for record in engine.records
        if record.kind == "timing"
        and record.timing is Timing.MOVE_AFTER
        and any(card.card_id in {hand, equip} for card in record.cards)
    ]
    assert len(dispatches) == 1, "整批一次 MOVE_AFTER 派发"
    assert dispatches[0].actor == 0, "操使者 = 弃置者（座位 0）"

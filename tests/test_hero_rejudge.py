"""I 族：改判与判定牌（票 11）。

落点与票 11 §验收一致，全部走**外部缝**：

- ``Engine.from_state`` 的人为局面 + 脚本玩家驱动的**记录流**（``RESPOND`` 询问的
  成因与对象、判定结果、牌的去向）；
- 跨层只读查询 ``rejudge_capable_seats`` / ``rejudge_skill_ids`` / ``REJUDGE_SKILL_IDS``
  与 ``WindowCause.REJUDGE`` 的公开形状。

两条技能的逐字语义（票 11 §要做什么 ③）：

- 司马懿【鬼才】（非锁定）：``JUDGE_CARD_BEFORE_EFFECT`` 的**改判循环窗口**——
  打出一张**手牌**代替判定牌（代替 = 原判定牌进弃牌堆）；
- 郭嘉【天妒】（非锁定）：``JUDGE_CARD_AFTER_EFFECT`` 获得**此判定牌**（最终生效的那张）。

循环窗口的三条纪律（票 11 §要做什么 ② 与规则 11.3）：

- 每次替代后窗口**重开**（新的判定牌成为新的"生效前"）；
- **同一次判定**里每名可改判的角色只有一次响应机会（放弃后不能再响应）；
- 窗口**绑帧**：窗口内若有人死亡，应答者区间按存活重滤。
"""

from __future__ import annotations

from contextlib import contextmanager
from types import MappingProxyType

from sgs.data import Color, color_of_suit, hero_skill_id, load_content_pack
from sgs.engine import Engine
from sgs.effects import CarrierKind
from sgs.skills import (
    CATALOG,
    REJUDGE_SKILL_IDS,
    RejudgeChooser,
    RejudgeSource,
    SkillDef,
    rejudge_capable_seats,
    rejudge_skill_ids,
)
from sgs.skills.rejudge import GUIDAO, JIE_GUIDAO, JIE_GUICAI
from sgs.state import (
    ActivateSkill,
    EndPhase,
    FrameKind,
    Pass,
    SelectCards,
    SelectOption,
    SubstituteJudgeCard,
    WindowCause,
)
from sgs.timing import Timing

from support import SeatSpec, build_state, cards_of_type, run_turns

PACK = load_content_pack(deck_profile="standard_108")

GUICAI = hero_skill_id("simayi", "guicai")
TIANDU = hero_skill_id("guojia", "tiandu")
LIANYING = hero_skill_id("luxun", "lianying")

INDULGENCE = cards_of_type(PACK, "indulgence")[0]


# ---------------------------------------------------------------------------
# 构造与读取助手
# ---------------------------------------------------------------------------


def _first_by_color(type_id: str, *, black: bool) -> int:
    wanted = Color.BLACK if black else Color.RED
    return next(
        card_id
        for card_id in cards_of_type(PACK, type_id)
        if color_of_suit(PACK.deck.cards[card_id].suit) is wanted
    )


def _card_id(*, black: bool) -> int:
    """一张黑 / 红牌（判定结果只看颜色，取【杀】的某种颜色即可）。"""
    return _first_by_color("slash", black=black)


def _reds(count: int) -> list[int]:
    """``count`` 张互不相同的红牌（可当手牌，也可当判定牌）。"""
    reds = [
        card_id
        for card_id in range(len(PACK.deck.cards))
        if card_id != INDULGENCE
        and color_of_suit(PACK.deck.cards[card_id].suit) is Color.RED
    ]
    return reds[:count]


def _deck(first: int, *used: int) -> tuple[int, ...]:
    """``first`` 放第 1 张（判定阶段的判定牌），其余牌接在后面。"""
    excluded = {first, *used}
    return (first, *(card_id for card_id in range(len(PACK.deck.cards)) if card_id not in excluded))


def _find(query, predicate):
    for action in query.legal_actions:
        if predicate(action):
            return action
    return None


def _queries(engine, kind):
    return [
        record.query
        for record in engine.records
        if record.kind == "query" and record.query.kind == kind
    ]


def _first_turn(engine):
    """座位 0 的回合记录，直到该回合的 ``TURN_AFTER_END`` 为止。"""
    out = []
    for record in engine.records:
        out.append(record)
        if record.kind == "timing" and record.timing is Timing.TURN_AFTER_END:
            break
    return out


def _timings(records):
    return [record.timing for record in records if record.kind == "timing"]


def _respond_queries(engine, cause):
    return [
        query for query in _queries(engine, "RESPOND") if getattr(query, "cause", None) is cause
    ]


def _fallback(query):
    if query.kind == "PLAY_PHASE":
        return _find(query, lambda action: isinstance(action, EndPhase)) or query.legal_actions[0]
    if query.kind in ("DODGE", "RESPOND", "PEACH"):
        return _find(query, lambda action: isinstance(action, Pass)) or query.legal_actions[0]
    return query.legal_actions[0]


class Scripted:
    """一个座位：先跑 ``handler``；返回 ``None`` 时退到最小合法应答（响应一律放弃）。"""

    def __init__(self, handler=None) -> None:
        self._handler = handler

    def respond(self, query):
        if self._handler is not None:
            action = self._handler(query)
            if action is not None:
                return action
        return _fallback(query)


def _activate(query, skill_id: str):
    if query.kind != "SKILL_ACTIVATION" or query.skill_id != skill_id:
        return None
    return _find(query, lambda action: isinstance(action, ActivateSkill))


def _play(query, card_id: int):
    if query.kind != "RESPOND" or query.cause is not WindowCause.REJUDGE:
        return None
    return _find(
        query,
        lambda action: isinstance(action, SubstituteJudgeCard)
        and action.card.card_id == card_id,
    )


def _judgment_state(*, seats, deck, turn_seat: int = 0):
    """座位 0 的判定阶段带一张【乐不思蜀】；``deck[0]`` 就是判定牌。"""
    return build_state(
        pack=PACK,
        seats=seats,
        deck=deck,
        turn_seat=turn_seat,
    )


# ---------------------------------------------------------------------------
# ① 能力来源：REJUDGE_SKILL_IDS 由 CATALOG 派生、座位集合随实例生死变化
# ---------------------------------------------------------------------------


def test_rejudge_skill_ids_are_derived_from_the_skill_definitions():
    """``REJUDGE_SKILL_IDS`` 是 ``rejudge_skill_ids(CATALOG)`` 的快照，不是手抄名单。"""
    assert REJUDGE_SKILL_IDS == rejudge_skill_ids(CATALOG)
    assert GUICAI in REJUDGE_SKILL_IDS, "【鬼才】带改判能力标记"
    assert TIANDU not in REJUDGE_SKILL_IDS, "【天妒】只在生效后拿牌，不是改判能力"

    fake = SkillDef(
        skill_id="hero.fake.ghost",
        locked=False,
        carrier=CarrierKind.HERO,
        rejudge_capable=True,
    )
    injected = MappingProxyType({**CATALOG, fake.skill_id: fake})
    assert rejudge_skill_ids(injected) == REJUDGE_SKILL_IDS | {fake.skill_id}


def test_rejudge_capable_seats_resolves_live_instances_and_drops_the_dead():
    state = _judgment_state(
        seats=[SeatSpec(hero="simayi"), SeatSpec(hero="guojia"), SeatSpec()],
        deck=_deck(_card_id(black=True)),
    )

    assert rejudge_capable_seats(state) == (0,), "只有【鬼才】的持有者进座位集合"
    state.player(0).alive = False
    assert rejudge_capable_seats(state) == (), "武将阵亡 ⇒ 改判来源消失、自动出队"


def test_window_cause_has_the_rejudge_value():
    """``WindowCause`` 闭集只许增：M3 加 ``REJUDGE``（票 11）。"""
    assert WindowCause.REJUDGE.value == "REJUDGE"


# ---------------------------------------------------------------------------
# ② 单人改判：询问弹出、结果按新牌算、原判定牌进弃牌堆
# ---------------------------------------------------------------------------


def test_a_single_rejudge_replaces_the_judge_card_and_changes_the_result():
    """判定为黑 ⇒ 乐不思蜀跳阶段；司马懿改判成红 ⇒ 结果按新牌算（票 11 §验收 1）。"""
    original = _card_id(black=True)
    replacement = _card_id(black=False)
    state = _judgment_state(
        seats=[
            SeatSpec(hp=4, judge=(INDULGENCE,)),
            SeatSpec(hp=4, hero="simayi", hand=(replacement,)),
        ],
        deck=_deck(original, replacement),
    )

    def rejudger(query):
        return _play(query, replacement)

    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [Scripted(), Scripted(rejudger)], turns=1)

    turn = _first_turn(engine)
    window = _respond_queries(engine, WindowCause.REJUDGE)
    assert [query.actor for query in window] == [1], "改判询问弹给有能力的座位"
    assert Timing.PHASE_PLAY_START in _timings(turn), (
        "判定牌生效前被改成红 ⇒ 本回合不跳过出牌阶段"
    )
    assert original in engine.state.discard, "原判定牌进弃牌堆"
    assert replacement in engine.state.discard, "结算结束后新判定牌进弃牌堆"
    assert replacement not in engine.state.player(1).hand, "替代的手牌已离开手牌"


def test_a_pass_leaves_the_original_judge_card_in_effect():
    """放弃改判 ⇒ 结果照原判定牌算（正面对照）。"""
    original = _card_id(black=True)
    replacement = _card_id(black=False)
    state = _judgment_state(
        seats=[
            SeatSpec(hp=4, judge=(INDULGENCE,)),
            SeatSpec(hp=4, hero="simayi", hand=(replacement,)),
        ],
        deck=_deck(original, replacement),
    )

    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [Scripted(), Scripted()], turns=1)

    assert _respond_queries(engine, WindowCause.REJUDGE), "有能力的座位要被问一次"
    assert original in engine.state.discard
    assert Timing.PHASE_PLAY_START not in _timings(_first_turn(engine)), (
        "未改判 ⇒ 黑判定照常跳过本回合的出牌阶段"
    )


# ---------------------------------------------------------------------------
# ③ 循环：替代后窗口重开、另一名能力者可再改；每座位对同一次判定只有一次机会
# ---------------------------------------------------------------------------


def _two_rejudgers(*, turn_seat: int = 0):
    """两名【鬼才】持有者（同一武将不同座位 = 两个实例），各持一张互不相同的红牌。"""
    original = _card_id(black=True)
    first, second = _reds(2)
    state = _judgment_state(
        seats=[
            SeatSpec(hp=4, judge=(INDULGENCE,), hero="simayi", hand=(first,)),
            SeatSpec(hp=4, hero="simayi", hand=(second,)),
        ],
        deck=_deck(original, first, second),
        turn_seat=turn_seat,
    )
    return original, first, second, state


def test_the_window_reopens_for_the_other_capable_seat_after_a_substitution():
    """座位 0 改判后窗口重开，座位 1 可再改（票 11 §验收 2）。"""
    original, first, second, state = _two_rejudgers()

    def replays(query):
        return _play(query, first) or _play(query, second)

    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [Scripted(replays), Scripted(replays)], turns=1)

    window = _respond_queries(engine, WindowCause.REJUDGE)
    assert [query.actor for query in window] == [0, 1], "逆时针、替代后重开"
    assert original in engine.state.discard, "被替代掉的原判定牌进弃牌堆"
    assert first in engine.state.discard, "第一次替代的牌也被第二次替代掉"
    assert second in engine.state.discard, "最终生效的牌在结算结束后入弃牌堆"


def test_a_seat_that_passed_is_not_asked_again_after_another_substitutes():
    """放弃后不能再响应：座位 0 放弃、座位 1 替代后，窗口重开也不再问座位 0（规则 11.3）。"""
    original, _first, second, state = _two_rejudgers()

    def second_only(query):
        return _play(query, second)

    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [Scripted(), Scripted(second_only)], turns=1)

    window = _respond_queries(engine, WindowCause.REJUDGE)
    assert [query.actor for query in window] == [0, 1], "座位 0 放弃后不再被问第二次"
    assert original in engine.state.discard, "座位 1 替代 ⇒ 原判定牌进弃牌堆"


def test_a_seat_is_asked_at_most_once_per_judgment():
    """同一座位改判过一次后不再被问第二次（票 11 §验收 3）。"""
    original = _card_id(black=True)
    first, second = _reds(2)
    state = _judgment_state(
        seats=[
            SeatSpec(hp=4, judge=(INDULGENCE,), hero="simayi", hand=(first, second)),
            SeatSpec(hp=4),
        ],
        deck=_deck(original, first, second),
    )

    def rejudger(query):
        return _play(query, first) or _play(query, second)

    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [Scripted(rejudger), Scripted()], turns=1)

    window = _respond_queries(engine, WindowCause.REJUDGE)
    assert [query.actor for query in window] == [0], "只有一个能力者 ⇒ 只问一次，不因循环重问"
    assert second in engine.state.player(0).hand, "第二轮没有把第二张也打掉"


# ---------------------------------------------------------------------------
# ④ 无能力者：队列恒空、无询问、无额外日志节点
# ---------------------------------------------------------------------------


def test_without_a_rejudge_skill_the_window_stays_empty_and_silent():
    """无改判能力者 ⇒ 队列恒空、无询问，判定三时点序不变（票 11 §验收 4 / 7）。"""
    original = _card_id(black=True)
    state = _judgment_state(
        seats=[SeatSpec(hp=4, judge=(INDULGENCE,)), SeatSpec(hp=4)],
        deck=_deck(original),
    )

    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [Scripted(), Scripted()], turns=1)

    assert _respond_queries(engine, WindowCause.REJUDGE) == [], "队列恒空 ⇒ 不构造询问"
    judge_timings = [
        timing for timing in _timings(_first_turn(engine)) if timing.value.startswith("JUDGE_")
    ]
    assert judge_timings == [
        Timing.JUDGE_ON,
        Timing.JUDGE_CARD_BEFORE_EFFECT,
        Timing.JUDGE_CARD_AFTER_EFFECT,
    ], "判定帧的整体时点序不变"


def test_the_judge_timing_order_is_unchanged_even_when_someone_rejudges():
    """有人改判也不插新时点：仍是 ON → BEFORE → AFTER（票 11 §验收 7）。"""
    original = _card_id(black=True)
    replacement = _card_id(black=False)
    state = _judgment_state(
        seats=[
            SeatSpec(hp=4, judge=(INDULGENCE,)),
            SeatSpec(hp=4, hero="simayi", hand=(replacement,)),
        ],
        deck=_deck(original, replacement),
    )

    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [Scripted(), Scripted(lambda q: _play(q, replacement))], turns=1)

    judge_timings = [
        timing for timing in _timings(_first_turn(engine)) if timing.value.startswith("JUDGE_")
    ]
    assert judge_timings == [
        Timing.JUDGE_ON,
        Timing.JUDGE_CARD_BEFORE_EFFECT,
        Timing.JUDGE_CARD_AFTER_EFFECT,
    ]


# ---------------------------------------------------------------------------
# ⑤ 窗口绑帧：窗口内有人死亡 ⇒ 应答者区间重滤
# ---------------------------------------------------------------------------


def test_a_seat_that_dies_inside_the_window_is_not_asked():
    """座位 0 应答时座位 1 死亡 ⇒ 重开时重滤应答者，死者不再被问（票 11 §验收 5）。"""
    original, _first, _second, state = _two_rejudgers()
    holder: dict[str, Engine] = {}

    def killer(query):
        if query.kind == "RESPOND" and query.cause is WindowCause.REJUDGE:
            holder["engine"].state.player(1).alive = False
            return _find(query, lambda action: isinstance(action, Pass))
        return None

    engine = Engine.from_state(state, seed=1)
    holder["engine"] = engine
    run_turns(engine, [Scripted(killer), Scripted()], turns=1)

    window = _respond_queries(engine, WindowCause.REJUDGE)
    assert [query.actor for query in window] == [0], "死者按存活重滤 ⇒ 不再被问"
    assert original in engine.state.discard, "无人替代 ⇒ 原判定牌照常进弃牌堆"


# ---------------------------------------------------------------------------
# ⑥ 天妒：拿到最终生效的那张判定牌
# ---------------------------------------------------------------------------


def test_tiandu_takes_the_judge_card_and_keeps_it_out_of_the_discard():
    """郭嘉【天妒】获得此判定牌（票 11 §验收 6）。"""
    judge_card = _card_id(black=True)
    state = _judgment_state(
        seats=[SeatSpec(hp=3, hp_max=3, hero="guojia", judge=(INDULGENCE,)), SeatSpec(hp=4)],
        deck=_deck(judge_card),
    )

    def taker(query):
        return _activate(query, TIANDU)

    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [Scripted(taker), Scripted()], turns=1)

    assert judge_card in engine.state.player(0).hand, "生效后获得此判定牌"
    assert judge_card not in engine.state.discard, "已被获得 ⇒ 不再入弃牌堆"


def test_tiandu_is_not_offered_when_the_judgment_is_someone_elses():
    """【天妒】只在**自己的**判定牌生效后触发（正面对照）。"""
    judge_card = _card_id(black=True)
    state = _judgment_state(
        seats=[SeatSpec(hp=4, judge=(INDULGENCE,)), SeatSpec(hp=3, hp_max=3, hero="guojia")],
        deck=_deck(judge_card),
    )

    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [Scripted(), Scripted()], turns=1)

    assert all(query.skill_id != TIANDU for query in _queries(engine, "SKILL_ACTIVATION"))
    assert judge_card in engine.state.discard


def test_tiandu_takes_the_final_card_after_a_rejudge_and_not_the_discarded_original():
    """被改判掉的原牌不触发天妒；天妒拿到的是最终生效的那张（票 11 §验收 6）。"""
    original = _card_id(black=True)
    replacement = _card_id(black=False)
    state = _judgment_state(
        seats=[
            SeatSpec(hp=3, hp_max=3, hero="guojia", judge=(INDULGENCE,)),
            SeatSpec(hp=4, hero="simayi", hand=(replacement,)),
        ],
        deck=_deck(original, replacement),
    )

    def rejudger(query):
        return _play(query, replacement)

    def taker(query):
        return _activate(query, TIANDU)

    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [Scripted(taker), Scripted(rejudger)], turns=1)

    assert _respond_queries(engine, WindowCause.REJUDGE), "先改判"
    assert replacement in engine.state.player(0).hand, "天妒拿最终生效的那张"
    assert replacement not in engine.state.discard
    assert original in engine.state.discard, "被替代掉的原牌照旧进弃牌堆"


# ---------------------------------------------------------------------------
# ⑦ 改判「代替」的可重入（code-review C2）
# ---------------------------------------------------------------------------


def test_a_rejudge_that_suspends_mid_substitution_still_discards_the_original_card():
    """替代的第一段移动挂起后，重入必须把**原判定牌**送进弃牌堆（code-review C2）。

    改判者同时持有【鬼才】（虚拟授予）与【连营】：替代用的最后一张手牌离开手牌时
    【连营】提问 ⇒ ``substitute_judge_card`` 的第一段移动挂起。旧实现在重入时把已经
    写进 ``judge_card`` 的新牌当成原判定牌，真正的原牌因此**滞留处理区**——本用例钉住
    "原牌进弃牌堆、处理区不留牌"。
    """
    original = _card_id(black=True)
    replacement = _card_id(black=False)
    state = _judgment_state(
        seats=[
            SeatSpec(hp=4, judge=(INDULGENCE,)),
            SeatSpec(
                hp=4,
                hero="luxun",
                hand=(replacement,),
                virtual_equipment=(GUICAI,),
            ),
        ],
        deck=_deck(original, replacement),
    )

    engine = Engine.from_state(state, seed=1)
    run_turns(engine, [Scripted(), Scripted(lambda query: _play(query, replacement))], turns=1)

    assert [query.actor for query in _respond_queries(engine, WindowCause.REJUDGE)] == [1], (
        "虚拟授予的【鬼才】让座位 1 进改判窗口"
    )
    assert any(
        query.kind == "SKILL_ACTIVATION" and query.skill_id == LIANYING
        for query in _queries(engine, "SKILL_ACTIVATION")
    ), "替代的手牌离手 ⇒ 【连营】真的提了问（挂起路径被走到）"
    assert original in engine.state.discard, "原判定牌必须进弃牌堆"
    assert original not in engine.state.processing, "原判定牌不得滞留处理区"
    assert replacement in engine.state.discard, "结算结束后新判定牌进弃牌堆"


# ---------------------------------------------------------------------------
# ⑧ 框架票 03：改判窗口的「选牌者」与「候选源」两维
#
# SP / 谋【缓释】本身是两张武将票的落点；本票只交**框架面**。这一节用两条合成改判技
# （`CATALOG` 的临时注入）把两个维度各自单独跑一遍，故"框架能表达"与"某条武将技能
# 已经接上"是两件事。
# ---------------------------------------------------------------------------

SUBJECT_CHOOSER_SKILL = "hero.fake.rejudge_subject"
"""合成改判技：``chooser = SUBJECT``（SP【缓释】的选牌者维）。"""

DECK_TOP_SKILL = "hero.fake.rejudge_deck_top"
"""合成改判技：``sources = (DECK_TOP,)``（谋【缓释】的候选源维）。"""


def _synthetic_rejudge_skill(skill_id: str) -> SkillDef:
    subject = skill_id == SUBJECT_CHOOSER_SKILL
    return SkillDef(
        skill_id=skill_id,
        locked=False,
        carrier=CarrierKind.HERO,
        rejudge_capable=True,
        rejudge_chooser=RejudgeChooser.SUBJECT if subject else RejudgeChooser.SELF,
        rejudge_sources=() if subject else (RejudgeSource.DECK_TOP,),
        requirement="用一张牌代替此判定牌",
    )


@contextmanager
def _with_rejudge_skills(*skill_ids: str):
    """临时把合成改判技并进 ``CATALOG``（替换即让 ``resolve_instances`` 的缓存作废）。"""
    from sgs.skills import catalog as catalog_module

    saved = catalog_module.CATALOG
    catalog_module.CATALOG = MappingProxyType(
        {
            **saved,
            **{
                skill_id: _synthetic_rejudge_skill(skill_id)
                for skill_id in skill_ids
            },
        }
    )
    try:
        yield
    finally:
        catalog_module.CATALOG = saved


def _window_queries(engine):
    """改判窗口在记录流里的询问（按出现序；别的窗口的卡片询问不算）。

    普通档 = ``RESPOND`` / ``REJUDGE``；扩展档的三步流 = 带合成技能 id 的 ``SELECT_*``。
    """
    wanted = {SUBJECT_CHOOSER_SKILL, DECK_TOP_SKILL}
    out = []
    for record in engine.records:
        if record.kind != "query":
            continue
        query = record.query
        if query.kind == "RESPOND" and getattr(query, "cause", None) is WindowCause.REJUDGE:
            out.append(query)
            continue
        skill_id = getattr(query, "skill_id", None)
        if isinstance(skill_id, str) and skill_id.split(":", 1)[0] in wanted:
            out.append(query)
    return out


def _judge_frame_on_stack(engine) -> bool:
    """栈上还有 JUDGE 帧在飞（手压的判定帧跑完 = 它出栈了）。"""
    return any(frame.kind is FrameKind.JUDGE for frame in engine.stack.frames)


def _drive_judgment_frame(engine, players) -> None:
    """手压一条 JUDGE 帧之后把它跑到出栈（查询逐条交给 ``players``）。"""
    for _ in range(300):
        if not _judge_frame_on_stack(engine):
            return
        query = engine.pending
        if query is None:
            engine._step()
            continue
        engine.submit(players[query.actor].respond(query))
    raise AssertionError("手压的 JUDGE 帧没有跑完")


def _deck_with_top(top: int, *used: int) -> tuple[int, ...]:
    """``top`` 放**第 2 张**（第 1 张是判定牌），其余牌接在后面。"""
    excluded = {top, *used}
    return (top, *(card_id for card_id in range(len(PACK.deck.cards)) if card_id not in excluded))


def test_a_rejudge_skill_can_let_the_judged_seat_pick_the_card():
    """SP 版三步流：问持有者 → 被判定者挑一张 → 再问持有者（用户 2026-12-05 Q5）。"""
    original = _card_id(black=True)
    picked, other = _reds(2)
    state = _judgment_state(
        seats=[SeatSpec(hp=4, judge=(INDULGENCE,)), SeatSpec(hp=4, hand=(picked, other))],
        deck=_deck(original, picked, other),
    )

    def owner(query):
        if query.kind == "SELECT_OPTION" and str(query.skill_id).startswith(
            SUBJECT_CHOOSER_SKILL
        ):
            return _find(query, lambda action: isinstance(action, SelectOption))
        return None

    def subject(query):
        if query.kind == "SELECT_CARDS" and query.skill_id == SUBJECT_CHOOSER_SKILL:
            return _find(query, lambda action: isinstance(action, SelectCards))
        return None

    with _with_rejudge_skills(SUBJECT_CHOOSER_SKILL):
        engine = Engine.from_state(state, seed=1)
        engine.grant_skill(1, SUBJECT_CHOOSER_SKILL)
        run_turns(engine, [Scripted(subject), Scripted(owner)], turns=1)

    window = _window_queries(engine)
    assert [query.kind for query in window] == [
        "SELECT_OPTION",
        "SELECT_CARDS",
        "SELECT_OPTION",
    ], "三步流：问持有者是否发动 → 被判定者挑牌 → 再问持有者是否改判"
    assert [query.actor for query in window] == [1, 0, 1], (
        "挑牌的是被判定者；问发动 / 确认的是能力持有者"
    )
    pick = window[1]
    assert pick.skill_id == SUBJECT_CHOOSER_SKILL, "挑牌面归属那条改判技能"
    assert {slot.card.card_id for slot in pick.slots} == {picked, other}, (
        "面铺的是能力持有者的手牌（不是被判定者自己的）"
    )
    assert {card.card_id for card in pick.revealed} == {picked, other}, (
        "观看授予随这一问走：牌面只发给挑牌者"
    )
    assert all(query.kind != "RESPOND" for query in window), (
        "SUBJECT 档不走 SubstituteJudgeCard 的 RESPOND 候选表"
    )
    assert picked not in engine.state.player(1).hand, "选中的牌离开持有者的手牌"
    assert original in engine.state.discard, "被代替的原判定牌进弃牌堆"
    assert picked in engine.state.discard, "结算结束后新判定牌进弃牌堆"
    assert Timing.PHASE_PLAY_START in _timings(_first_turn(engine)), (
        "新判定牌是红的 ⇒ 本回合不跳过出牌阶段"
    )


def test_the_owner_can_decline_after_the_subject_picked_the_card():
    """三步流的第 ③ 问可以放弃：选中的牌留在原处、判定不变（用户 2026-12-05 Q5）。"""
    original = _card_id(black=True)
    picked, other = _reds(2)
    state = _judgment_state(
        seats=[SeatSpec(hp=4, judge=(INDULGENCE,)), SeatSpec(hp=4, hand=(picked, other))],
        deck=_deck(original, picked, other),
    )

    def owner(query):
        if query.kind != "SELECT_OPTION":
            return None
        if str(query.skill_id).endswith(":activate"):
            return _find(query, lambda action: isinstance(action, SelectOption))
        if str(query.skill_id).endswith(":confirm"):
            return _find(query, lambda action: isinstance(action, Pass))
        return None

    def subject(query):
        if query.kind == "SELECT_CARDS" and query.skill_id == SUBJECT_CHOOSER_SKILL:
            return _find(query, lambda action: isinstance(action, SelectCards))
        return None

    with _with_rejudge_skills(SUBJECT_CHOOSER_SKILL):
        engine = Engine.from_state(state, seed=1)
        engine.grant_skill(1, SUBJECT_CHOOSER_SKILL)
        run_turns(engine, [Scripted(subject), Scripted(owner)], turns=1)

    assert [query.kind for query in _window_queries(engine)] == [
        "SELECT_OPTION",
        "SELECT_CARDS",
        "SELECT_OPTION",
    ], "三步都走到，第 ③ 问被放弃"
    assert picked in engine.state.player(1).hand, "放弃 ⇒ 选中的牌留在持有者手里"
    assert picked not in engine.state.discard, "选中的牌没有被搬走"
    assert Timing.PHASE_PLAY_START not in _timings(_first_turn(engine)), (
        "判定仍是原来的黑牌 ⇒ 乐不思蜀照常跳过出牌阶段"
    )


def test_the_rejudge_chance_is_counted_per_capable_holder_not_per_picker():
    """机会按**能力持有者**记：被判定者替他挑完牌之后，自己的改判机会仍然在。

    手压一条 ``subject = 0``、``turn_seat = 2`` 的 JUDGE 帧，使队列从座位 2（SP 档的
    持有者）起：先走三步流，再轮到座位 0（司马懿）自己的【鬼才】。
    """
    original = _card_id(black=True)
    picked, other = _reds(2)
    own = next(
        card_id
        for card_id in cards_of_type(PACK, "slash")
        if card_id not in {original, picked, other}
    )
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=4, hero="simayi", hand=(own,)),
            SeatSpec(hp=4),
            SeatSpec(hp=4, hand=(picked, other)),
        ],
        deck=_deck(original, picked, other, own),
        turn_seat=2,
    )

    holder: dict[str, Engine] = {}
    observed: list[tuple[bool, bool]] = []

    def owner(query):
        if query.kind == "SELECT_OPTION" and str(query.skill_id).startswith(
            SUBJECT_CHOOSER_SKILL
        ):
            return _find(query, lambda action: isinstance(action, SelectOption))
        return None

    def subject(query):
        if query.kind == "SELECT_CARDS" and query.skill_id == SUBJECT_CHOOSER_SKILL:
            return _find(query, lambda action: isinstance(action, SelectCards))
        if query.kind == "RESPOND" and getattr(query, "cause", None) is WindowCause.REJUDGE:
            # 第二次改判被问的那一刻，**上一次的改判事件必须已经搬完牌**（窗口要等
            # REJUDGE 子帧出栈后才重开）：原判定牌在弃牌堆、新判定牌在处理区。
            engine = holder["engine"]
            observed.append(
                (original in engine.state.discard, picked in engine.state.processing)
            )
        return None

    with _with_rejudge_skills(SUBJECT_CHOOSER_SKILL):
        engine = Engine.from_state(state, seed=1)
        holder["engine"] = engine
        engine.grant_skill(2, SUBJECT_CHOOSER_SKILL)
        engine._step()  # GAME_START：先让开局那一步过去，再把座位环挪到 2
        engine.state.turn_seat = 2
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
        _drive_judgment_frame(
            engine, [Scripted(subject), Scripted(), Scripted(owner)]
        )

    window = _window_queries(engine)
    assert [(query.kind, query.actor) for query in window] == [
        ("SELECT_OPTION", 2),
        ("SELECT_CARDS", 0),
        ("SELECT_OPTION", 2),
        ("RESPOND", 0),
    ], (
        "座位 2 的三步流先走；被判定者（座位 0）替它挑完牌之后，**自己的**改判机会"
        "（座位 0 的 RESPOND）仍然在——选牌者不是一次新的响应机会"
    )
    assert window[-1].cause is WindowCause.REJUDGE
    assert [action.kind for action in window[-1].legal_actions if action.kind != "Pass"], (
        ["SubstituteJudgeCard"]
    )
    assert observed == [(True, True)], (
        "第二次改判被问之前，上一次的改判事件已经搬完牌（窗口等 REJUDGE 子帧出栈后才重开）"
    )


def test_two_holders_picking_in_one_judgment_frame_do_not_share_an_answer():
    """同一判定帧里两名持有者各挑一张：两问各有一份面、各记各的答案（票 22 的口径）。

    ``_ask_rejudge_pick`` 的询问位置是模块级 ``_ASK_REJUDGE_PICK``（一处调用点），逐实例
    维度（能力持有者 + 技能 id）由 ``key`` 承担。这条用例钉住"位置与名字的分工不丢隔离"：
    两名持有者的手牌不同，第二问必须**重新问**——``key`` 一旦丢了"持有者 + 技能"维度，第二问
    会命中第一问的答案（少一问，且把第一问挑中的牌再搬一次）。
    """
    original = _card_id(black=True)
    first_pick, first_other, second_pick, second_other = _reds(4)
    state = _judgment_state(
        seats=[
            SeatSpec(hp=4, judge=(INDULGENCE,)),
            SeatSpec(hp=4, hand=(first_pick, first_other)),
            SeatSpec(hp=4, hand=(second_pick, second_other)),
        ],
        deck=_deck(original, first_pick, first_other, second_pick, second_other),
    )

    def subject(query):
        if query.kind == "SELECT_CARDS" and query.skill_id == SUBJECT_CHOOSER_SKILL:
            # 两问都由被判定者挑：各取**自己那份面**的第一张。
            return _find(
                query,
                lambda action: isinstance(action, SelectCards) and action.picks == (0,),
            )
        return None

    def holder(query):
        if query.kind == "SELECT_OPTION" and str(query.skill_id).startswith(
            SUBJECT_CHOOSER_SKILL
        ):
            # ① 是否发动 / ③ 是否用这张改判：两问都接受（每问一个选项 + Pass）。
            return _find(query, lambda action: isinstance(action, SelectOption))
        return None

    with _with_rejudge_skills(SUBJECT_CHOOSER_SKILL):
        engine = Engine.from_state(state, seed=1)
        engine.grant_skill(1, SUBJECT_CHOOSER_SKILL)
        engine.grant_skill(2, SUBJECT_CHOOSER_SKILL)
        run_turns(
            engine, [Scripted(subject), Scripted(holder), Scripted(holder)], turns=1
        )

    picks = [query for query in _window_queries(engine) if query.kind == "SELECT_CARDS"]
    assert len(picks) == 2, (
        "两名持有者各一次机会 ⇒ 两问；第二问命中第一问的答案会只剩一问"
    )
    assert {frozenset(slot.card.card_id for slot in pick.slots) for pick in picks} == {
        frozenset({first_pick, first_other}),
        frozenset({second_pick, second_other}),
    }, "每问的面是**各自持有者**的手牌（共用缓存槽会把两问换成同一份面）"
    assert picks[0].actor == picks[1].actor == 0, "挑牌的都是被判定者"
    assert first_pick not in engine.state.player(1).hand, "第一名持有者被挑中的牌离手"
    assert second_pick not in engine.state.player(2).hand, "第二名持有者被挑中的牌离手"
    assert first_other in engine.state.player(1).hand
    assert second_other in engine.state.player(2).hand
    assert first_pick in engine.state.discard and second_pick in engine.state.discard, (
        "两张被挑中的牌都当过了改判牌（第二张是最终判定牌），最终都进弃牌堆"
    )


def test_a_rejudge_skill_can_offer_the_top_card_of_the_deck_as_a_candidate():
    """谋版候选源：观看牌堆顶一张，候选面 = 这张 + 持有者的手牌（先观看再选择）。"""
    original = _card_id(black=True)
    top, hand = _reds(2)
    state = _judgment_state(
        seats=[SeatSpec(hp=4, judge=(INDULGENCE,)), SeatSpec(hp=4, hand=(hand,))],
        deck=(original, *_deck_with_top(top, original, hand)),
    )

    def picker(query):
        if query.kind == "SELECT_CARDS" and query.skill_id == DECK_TOP_SKILL:
            index = next(
                index
                for index, slot in enumerate(query.slots)
                if slot.ref.zone.value == "deck"
            )
            return _find(
                query,
                lambda action: isinstance(action, SelectCards)
                and action.picks == (index,),
            )
        return None

    with _with_rejudge_skills(DECK_TOP_SKILL):
        engine = Engine.from_state(state, seed=1)
        engine.grant_skill(1, DECK_TOP_SKILL)
        run_turns(engine, [Scripted(), Scripted(picker)], turns=1)

    window = _window_queries(engine)
    assert [query.kind for query in window] == ["SELECT_CARDS"], (
        "来源扩展只多一张候选，不发额外的是否发动"
    )
    pick = window[0]
    assert pick.actor == 1
    assert pick.skill_id == DECK_TOP_SKILL
    deck_slots = [slot for slot in pick.slots if slot.ref.zone.value == "deck"]
    assert len(deck_slots) == 1 and deck_slots[0].card.card_id == top, (
        "候选面里要有观看的那张牌堆顶（不是盲槽）"
    )
    assert {slot.card.card_id for slot in pick.slots} == {top, hand}
    assert {card.card_id for card in pick.revealed} == {top, hand}, (
        "整张候选面都已观看 ⇒ 走 revealed 授予"
    )
    assert top not in engine.state.deck, "选中的牌堆顶牌离开牌堆"
    assert original in engine.state.discard, "被替换掉的原判定牌进弃牌堆"
    assert hand in engine.state.player(1).hand, "没被选的那张手牌留在手里"
    assert Timing.PHASE_PLAY_START in _timings(_first_turn(engine)), (
        "新判定牌是红的 ⇒ 本回合不跳过出牌阶段"
    )


def test_the_top_card_is_watched_once_across_the_suspension():
    """观看牌堆顶**只做一次**：询问挂起重入时复用首跑定格的那一张。

    重看不只是白看一次：牌堆刚被洗过时第二次会看到另一张牌，玩家两次看到的面就不是
    同一份了。这里把 ``need_deck_cards`` 计数；卡面在**应答到达后**（替代搬牌会内联
    派发【连营】并挂起）重入窗口，计数仍必须是 1。
    """
    original = _card_id(black=True)
    top, hand = _reds(2)
    state = _judgment_state(
        seats=[
            SeatSpec(hp=4, judge=(INDULGENCE,)),
            SeatSpec(hp=4, hand=(hand,), virtual_equipment=(LIANYING,)),
        ],
        deck=(original, *_deck_with_top(top, original, hand)),
    )

    def pick_hand(query):
        if query.kind == "SELECT_CARDS" and query.skill_id == DECK_TOP_SKILL:
            index = next(
                index
                for index, slot in enumerate(query.slots)
                if slot.ref.zone.value == "hand"
            )
            return _find(
                query,
                lambda action: isinstance(action, SelectCards)
                and action.picks == (index,),
            )
        return None

    with _with_rejudge_skills(DECK_TOP_SKILL):
        engine = Engine.from_state(state, seed=1)
        engine.grant_skill(1, DECK_TOP_SKILL)
        watched: list[int] = []
        real_peek = engine.need_deck_cards

        def counting_peek(frame, n):
            watched.append(int(n))
            return real_peek(frame, n)

        engine.need_deck_cards = counting_peek
        run_turns(engine, [Scripted(), Scripted(pick_hand)], turns=1)

    assert watched == [1], "牌堆顶只观看一次（挂起重入复用帧私有定格）"
    assert any(
        query.kind == "SKILL_ACTIVATION" and query.skill_id == LIANYING
        for query in _queries(engine, "SKILL_ACTIVATION")
    ), "替代的手牌离手 ⇒ 【连营】真的提了问（挂起路径被走到）"
    assert hand not in engine.state.player(1).hand, "选中的是手牌那张"
    assert original in engine.state.discard


def test_the_existing_four_rejudge_skills_keep_their_old_behaviour():
    """四条既有改判技全部落在缺省档：一类 RESPOND，候选仍是 SubstituteJudgeCard + Pass。"""
    for skill_id in (GUICAI, JIE_GUICAI, GUIDAO, JIE_GUIDAO):
        definition = CATALOG[skill_id]
        assert definition.rejudge_chooser is RejudgeChooser.SELF, skill_id
        assert definition.rejudge_sources == (), skill_id

    original = _card_id(black=True)
    replacement = _card_id(black=False)
    state = _judgment_state(
        seats=[
            SeatSpec(hp=4, judge=(INDULGENCE,)),
            SeatSpec(hp=4, hero="simayi", hand=(replacement,)),
        ],
        deck=_deck(original, replacement),
    )
    engine = Engine.from_state(state, seed=1)
    run_turns(
        engine, [Scripted(), Scripted(lambda query: _play(query, replacement))], turns=1
    )

    window = _window_queries(engine)
    assert [query.kind for query in window] == ["RESPOND"], (
        "普通档仍是老形态的一问 RESPOND，没有多出 SELECT_OPTION / SELECT_CARDS"
    )
    assert [query.actor for query in window] == [1]
    assert {action.kind for action in window[0].legal_actions} == {
        "SubstituteJudgeCard",
        "Pass",
    }, "候选表逐字不变"
    assert original in engine.state.discard
    assert replacement not in engine.state.player(1).hand


def test_the_rejudge_queue_keeps_the_counter_clockwise_order_when_a_subject_chooser_is_present():
    """扩展档留在**同一个** ``rejudge_askers`` 队列里，不抢到窗口前面（规则 §11.3 L1264）。

    三个座位都有改判能力（0 / 1 = 【鬼才】，2 = SUBJECT 档）：队列从当前回合角色 0 起是
    ``0 → 1 → 2``（逆时针）。若扩展档走"先派发 / 先开窗"的路线，座位 2 会抢到 0、1 之前。
    """
    original = _card_id(black=True)
    picked, other = _reds(2)
    first, second = _reds(4)[2:]
    state = _judgment_state(
        seats=[
            SeatSpec(hp=4, judge=(INDULGENCE,), hero="simayi", hand=(first,)),
            SeatSpec(hp=4, hero="simayi", hand=(second,)),
            SeatSpec(hp=4, hand=(picked, other)),
        ],
        deck=_deck(original, picked, other, first, second),
    )

    def owner(query):
        if query.kind == "SELECT_OPTION" and str(query.skill_id).startswith(
            SUBJECT_CHOOSER_SKILL
        ):
            return _find(query, lambda action: isinstance(action, SelectOption))
        return None

    def subject(query):
        if query.kind == "SELECT_CARDS" and query.skill_id == SUBJECT_CHOOSER_SKILL:
            return _find(query, lambda action: isinstance(action, SelectCards))
        return None

    with _with_rejudge_skills(SUBJECT_CHOOSER_SKILL):
        engine = Engine.from_state(state, seed=1)
        engine.grant_skill(2, SUBJECT_CHOOSER_SKILL)
        run_turns(
            engine, [Scripted(subject), Scripted(), Scripted(owner)], turns=1
        )

    window = _window_queries(engine)
    assert [(query.kind, query.actor) for query in window] == [
        ("RESPOND", 0),
        ("RESPOND", 1),
        ("SELECT_OPTION", 2),
        ("SELECT_CARDS", 0),
        ("SELECT_OPTION", 2),
    ], (
        "队列从当前回合角色（0）起逆时针：0 号、1 号的【鬼才】都先问完，才轮到座位 2 的"
        "缓释三步流——扩展档没有因为「先看牌堆 / 先问别人」而插到窗口前面"
    )

"""「免疫伤害」事实缓冲 ``Engine.damage_prevented_events``（immune-fx 票 01）。

口径（本票票面「裁定记录」逐条，`.scratch/immune-fx/issues/01-engine-prevented-fact-and-seam.md`）：

- 一次伤害被免疫 ⇒ **恰好一条** :class:`~sgs.engine.game.DamagePreventedEvent`，
  字段面只有 ``seq`` / ``source`` / ``target`` 三格（不带伤害值、不带属性、不带技能身份）；
- 判据 = 帧标签 ``Tag.PREVENTED`` **或** 数值定稿后 ``amount <= 0``。后者就是「被 -1 磨到 0」
  那条路——引擎在 ``damage_after_deal`` / ``damage_after_take`` 里本来就把两者当一回事
  （``if amount <= 0 or has_tag(frame, Tag.PREVENTED)``），本票只是把它提成一个判据；
- 事实**不进记录流**（进了就会改基准字节），锚点 ``seq`` 取定稿那一刻最后一条记录的序号；
- 新接缝 ``SeamKind.DAMAGE_PREVENTED`` 与事实**同一个落点**；今天**没有载体** ⇒ 零记录。

两条取数路径（`CODING_STANDARDS.md` §6「读取方断言走真实产出路径」）：

- **真实使用链**：装备【寒冰剑】打一刀，``Tag.PREVENTED`` 由 ``DAMAGE_DEAL`` 的钩子置上
  （证明"钩子在 DEAL 置标签 ⇒ 定稿处读得到"，而不是只在人造帧上成立）；
- 其余几条走人为局面 + 直接压一个 ``FrameKind.DAMAGE`` 子帧（与引擎在【杀】命中时压的形状
  逐字相同，先例见 ``tests/test_damage_events.py``）：它们钉的是"-1 归零 / 无来源 / 接缝"
  这几件与使用链无关的事。
"""

from __future__ import annotations

from types import MappingProxyType

import pytest

from sgs.data import load_content_pack
from sgs.effects import CarrierKind
from sgs.engine import Engine
from sgs.engine.game import DamagePreventedEvent
from sgs.resolution import Tag, add_tag
from sgs.skills import Hook, SeamKind, SkillDef
from sgs.skills import catalog as catalog_module
from sgs.state import ActivateSkill, FrameKind, Pass, SelectCards
from sgs.timing import Timing

from support import (
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    find_action,
    ran_timing,
    run_queries,
)

PACK = load_content_pack(deck_profile="standard_108")
SLASH = cards_of_type(PACK, "slash")[0]
ICE_SWORD = cards_of_type(PACK, "ice_sword")[0]


def _prevented_frame(*, amount: int = 1, source: int | None = 0) -> dict:
    """与引擎在【杀】命中时压的 ``DAMAGE`` 子帧逐字同形（无渠道牌，渠道与本票无关）。"""
    return {
        "source": source,
        "targets": (1,),
        "card": None,
        "use_timing": Timing.PHASE_PLAY_IDLE,
        "target": 1,
        "channel": None,
        "nature": None,
        "chain": False,
        "amount": amount,
    }


def _engine_with_frame(*, amount: int = 1, source: int | None = 0, prevented: bool = True) -> Engine:
    """人为局面：座位 0 = 来源、座位 1 = 目标；压一条 ``amount`` 点的 ``DAMAGE`` 子帧。

    ``prevented`` 为真时把 ``Tag.PREVENTED`` 先置上（模拟"钩子已经把这次伤害防止了"）。
    """
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4, hp_max=4), SeatSpec(hp=4, hp_max=4)],
        deck=deck_excluding(PACK),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        _prevented_frame(amount=amount, source=source),
        timing=Timing.DAMAGE_DEAL,
    )
    if prevented:
        add_tag(engine.stack.top, Tag.PREVENTED)
    return engine


def _damage_until_end(engine: Engine) -> Engine:
    return run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda e: ran_timing(e, Timing.DAMAGE_END),
    )


def _timings(engine: Engine, timing: Timing) -> list:
    return [
        record
        for record in engine.records
        if record.kind == "timing" and record.timing is timing
    ]


_AFTER_HOOKS_SKILL = "test.damage_prevented_after_hooks"


def _engine_with_after_hooks(
    monkeypatch, *, amount: int = 1, prevented: bool = True
) -> tuple[Engine, list[Timing]]:
    """``DAMAGE_AFTER_DEAL`` / ``DAMAGE_AFTER_TAKE`` 各挂一条**测试钩子**。

    临时注入一条锁定技（与 ``test_damage_events._rewrite_engine`` 同一姿态）：
    ``calls`` 按派发顺序记下实际跑到的时机。锁定技不问 ⇒ 钩子命中即执行。
    """
    calls: list[Timing] = []

    def record(timing: Timing):
        def handler(host, frame):
            del host, frame
            calls.append(timing)
            return None

        return handler

    definition = SkillDef(
        skill_id=_AFTER_HOOKS_SKILL,
        locked=True,
        carrier=CarrierKind.HERO,
        hooks=(
            Hook(Timing.DAMAGE_AFTER_DEAL, handler=record(Timing.DAMAGE_AFTER_DEAL)),
            Hook(Timing.DAMAGE_AFTER_TAKE, handler=record(Timing.DAMAGE_AFTER_TAKE)),
        ),
    )
    monkeypatch.setattr(
        catalog_module,
        "CATALOG",
        MappingProxyType({**catalog_module.CATALOG, _AFTER_HOOKS_SKILL: definition}),
    )
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4, hp_max=4), SeatSpec(hp=4, hp_max=4)],
        deck=deck_excluding(PACK),
    )
    engine = Engine.from_state(state, seed=7)
    engine.grant_skill(0, _AFTER_HOOKS_SKILL)
    engine.push_frame(
        FrameKind.DAMAGE,
        _prevented_frame(amount=amount),
        timing=Timing.DAMAGE_DEAL,
    )
    if prevented:
        add_tag(engine.stack.top, Tag.PREVENTED)
    return engine, calls


@pytest.mark.parametrize(
    ("amount", "prevented"),
    [(1, True), (0, False)],
    ids=["prevented-tag", "final-amount-zero"],
)
def test_a_prevented_hit_dispatches_neither_after_deal_nor_after_take(
    monkeypatch, amount: int, prevented: bool
):
    """防止伤害（标签 / 定稿 0）⇒ 造伤后、受到伤害后的钩子一个都不派发。

    两个时机各仍只是**一条**时机记录（既有记录形状不变）。
    """
    engine, calls = _engine_with_after_hooks(
        monkeypatch, amount=amount, prevented=prevented
    )

    _damage_until_end(engine)

    assert calls == [], f"被防止的伤害不许派发造伤后 / 受到伤害后钩子，实得 {calls}"
    assert len(_timings(engine, Timing.DAMAGE_AFTER_DEAL)) == 1, "时机记录照旧一条"
    assert len(_timings(engine, Timing.DAMAGE_AFTER_TAKE)) == 1, "时机记录照旧一条"


def test_a_normal_hit_still_dispatches_both_after_hooks(monkeypatch):
    """正面对照：这两条测试钩子确实挂上了 ⇒ 普通伤害照常派发。"""
    engine, calls = _engine_with_after_hooks(monkeypatch, amount=1, prevented=False)

    _damage_until_end(engine)

    assert calls == [Timing.DAMAGE_AFTER_DEAL, Timing.DAMAGE_AFTER_TAKE]
    assert engine.state.player(1).hp == 3, "普通伤害照常扣血"


# ---------------------------------------------------------------------------
# 真实使用链：【寒冰剑】命中一刀 ⇒ 恰好一条
# ---------------------------------------------------------------------------


class _IceSwordDriver:
    """只答寒冰剑那几问的最小参与者：接受发动、逐轮选牌；被砍的一方放弃【闪】。"""

    def respond(self, query):
        if query.kind == "DODGE":
            pass_ = find_action(query, lambda action: isinstance(action, Pass))
            return pass_ if pass_ is not None else query.legal_actions[0]
        if query.kind == "SKILL_ACTIVATION":
            chosen = find_action(query, lambda action: isinstance(action, ActivateSkill))
            return chosen if chosen is not None else query.legal_actions[0]
        if query.kind == "SELECT_CARDS":
            chosen = find_action(query, lambda action: isinstance(action, SelectCards))
            return chosen if chosen is not None else query.legal_actions[0]
        return query.legal_actions[0]


def test_a_real_ice_sword_hit_records_exactly_one_fact():
    """``Tag.PREVENTED`` 在 **DAMAGE_DEAL 的钩子**里置上 ⇒ 定稿处照样读得到。"""
    first, second = cards_of_type(PACK, "peach")[0], cards_of_type(PACK, "peach")[1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH,), equip=(ICE_SWORD,)),
            SeatSpec(hand=(first, second)),
        ],
        deck=deck_excluding(PACK, SLASH, ICE_SWORD, first, second),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)
    engine.start_use(state.card(SLASH), source=0, targets=(1,))

    # 座位 0 要**接受**寒冰剑的发动（PassPlayer 会放弃它，那一刀就照常扣血），
    # 座位 1 只需在【闪】窗口放弃。
    run_queries(
        engine,
        [_IceSwordDriver(), PassPlayer()],
        lambda e: ran_timing(e, Timing.DAMAGE_END),
    )

    assert len(engine.damage_prevented_events) == 1, "一刀被防止 ⇒ 恰好一条事实（不是逐点、不重复）"
    event = engine.damage_prevented_events[0]
    assert isinstance(event, DamagePreventedEvent)
    assert (event.source, event.target) == (0, 1), "谁砍的、砍谁：两格都要有"
    assert engine.state.player(1).hp == 4, "规则面照常：防止伤害不扣血"
    assert engine.damage_events == (), "被防止的伤害**不是**伤害事件（既有断言继续成立）"


# ---------------------------------------------------------------------------
# 判据：标签 / 归零，两条路都算
# ---------------------------------------------------------------------------


def test_a_prevented_frame_records_one_fact():
    engine = _engine_with_frame(amount=1, prevented=True)

    _damage_until_end(engine)

    assert len(engine.damage_prevented_events) == 1
    assert (engine.damage_prevented_events[0].source, engine.damage_prevented_events[0].target) == (0, 1)
    assert engine.state.player(1).hp == 4


def test_a_hit_reduced_to_zero_also_counts_as_immune():
    """用户口径（Q2）：被 -1 磨到 0 的伤害也算"免疫伤害"。

    这条路与"被防止"在**记录流上形态不同**（它照压扣血帧、发一条 ``hp_change(before == after)``），
    本票只统一**观测**，不动结算（Q5）。
    """
    engine = _engine_with_frame(amount=0, prevented=False)

    _damage_until_end(engine)

    assert len(engine.damage_prevented_events) == 1, "归零也算一次免疫"
    assert engine.state.player(1).hp == 4, "0 点伤害本来就不掉血"
    assert engine.damage_events == (), "0 点伤害不是伤害事件（既有口径）"


def test_a_normal_hit_records_no_fact():
    engine = _engine_with_frame(amount=1, prevented=False)

    _damage_until_end(engine)

    assert engine.damage_prevented_events == (), "没被防止、数值 > 0 ⇒ 这条通道一声不响"
    assert engine.state.player(1).hp == 3


def test_a_source_less_prevented_hit_keeps_none():
    """无来源伤害（判定类）照样记，``source`` 留 ``None``——引擎不替它猜一个来源。"""
    engine = _engine_with_frame(source=None, prevented=True)

    _damage_until_end(engine)

    assert len(engine.damage_prevented_events) == 1
    assert engine.damage_prevented_events[0].source is None


# ---------------------------------------------------------------------------
# 锚点与"不进记录流"
# ---------------------------------------------------------------------------


def test_the_anchor_seq_is_a_record_that_really_exists_in_this_batch():
    engine = _engine_with_frame(prevented=True)

    _damage_until_end(engine)

    seqs = {record.seq for record in engine.records if getattr(record, "seq", None) is not None}
    assert engine.damage_prevented_events[0].seq in seqs, (
        "锚点必须是本批里真实存在的一条记录：前端「回放到它才演」才有落点"
    )


def test_the_fact_does_not_enter_the_record_stream():
    engine = _engine_with_frame(prevented=True)

    _damage_until_end(engine)

    kinds = {record.kind for record in engine.records}
    assert kinds <= {"header", "timing", "delta", "query", "action", "frame", "game_end"}, (
        f"记录流的 kind 闭集不许被这条事实撑开：{kinds}"
    )
    assert not any("prevent" in str(getattr(record, "delta_type", "")) for record in engine.records)


# ---------------------------------------------------------------------------
# 接缝：与事实同一个落点，且今天没有载体
# ---------------------------------------------------------------------------


def test_the_seam_is_dispatched_exactly_once_at_the_same_point(monkeypatch):
    """``SeamKind.DAMAGE_PREVENTED`` 每次免疫派发一次；没免疫的那一刀一次都不派发。"""
    seen: list[SeamKind] = []
    original = Engine.dispatch_seam

    def spy(self, frame, kind):
        seen.append(kind)
        return original(self, frame, kind)

    monkeypatch.setattr(Engine, "dispatch_seam", spy)

    engine = _engine_with_frame(prevented=True)
    _damage_until_end(engine)
    assert seen == [SeamKind.DAMAGE_PREVENTED], f"免疫时要开一次接缝，实得 {seen}"

    seen.clear()
    engine = _engine_with_frame(amount=1, prevented=False)
    _damage_until_end(engine)
    assert seen == [], f"普通伤害不开接缝（守卫在接缝之前），实得 {seen}"


def test_the_seam_adds_no_record_when_it_has_no_carrier():
    """今天没有任何技能挂 ``DAMAGE_PREVENTED`` ⇒ 接缝不发记录，基准因此一个字节不变。"""
    engine = _engine_with_frame(prevented=True)

    _damage_until_end(engine)

    assert all("seam" not in str(getattr(record, "timing", "")) for record in engine.records)


@pytest.mark.parametrize("amount", [1, 2, 3])
def test_one_fact_per_damage_event_regardless_of_amount(amount: int):
    engine = _engine_with_frame(amount=amount, prevented=True)

    _damage_until_end(engine)

    assert len(engine.damage_prevented_events) == 1, "逐点不是事实的粒度：一次伤害事件恰好一条"

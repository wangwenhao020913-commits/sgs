"""票 02：**应答归属** —— 被接受的应答只能交给接受它的那一问。

侦察（`.scratch/nullify-provider-gap/issues/01-recon-which-hook-offers-fankui.md`）：
固定种子批里，`SKILL_ACTIVATION`「是否发动界司马懿【反馈】」（actor=1、
`Timing.DAMAGE_AFTER_TAKE`）的合法应答 `ActivateSkill('hero.jie_simayi.fankui')` 被
`Engine.ask` 无条件交还给了**下一问**（无懈收集式窗口，actor=4）；那个窗口的候选里根本
没有这条动作，于是 `provider_registered` 的 fail-closed 分支抛 `NotImplementedError`，
整局作废。根因不是候选生成，而是**应答 ↔ 询问没有绑定**。

本文件钉住引擎级的四条不变量（都由 `Engine.ask` / `Engine.submit` 承载）：

1. **不跨问**：应答只由它自己那一问取走。换一问（不同 kind / actor / 发问帧）⇒ 引擎
   照常建询问并挂起，绝不把上一条应答当成本问的回答；
2. **不重问**：被孤立的应答**留着**，等它那一问重入时取走 —— `CODING_STANDARDS.md` §3
   「已经问过、并记在帧里的决定，续跑时不许重新问」；
3. **带帧的 `ask_query` 窗口也要有身份**（票 02 复审）：`steps._dodge_window` 的【闪】与
   求桃走 `ask_query(frame=…)`，同一 actor 在不同帧的两问不得互换应答；
4. **续跑帧仍是同一问**：`MOVE_AFTER` 的续跑帧（`Engine._resume_frame`）从承载帧复制帧
   私有数据、`frame_id` 却是 0，故它必须仍认得出"这一问还是同一问"——旧实现在那里靠
   "有应答就交还"恰好也能取到，本修法必须显式保住它。
"""

from __future__ import annotations

from sgs.data import load_content_pack
from sgs.engine import Engine
from sgs.resolution import Frame
from sgs.skills import (
    CATALOG,
    ActivationCandidate,
    ActivationPlan,
    MoveEvent,
    SkillInstance,
    SkillSource,
    SkillSourceKind,
)
from sgs.state import (
    ActivateSkill,
    DodgeContext,
    FrameKind,
    MoveReason,
    Pass,
    QueryKind,
    RespondMode,
    SkillActivationContext,
    WindowCause,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from support import SeatSpec, build_state, deck_excluding

PACK = load_content_pack(deck_profile="standard_108")

FANKUI = "hero.jie_simayi.fankui"
"""界司马懿【反馈】：本票的承载技能（`DamageAfterSkill`，**不是**牌的提供者）。"""

ZISHU = "hero.maliang.zishu"
YINGYUAN = "hero.maliang.yingyuan"
"""马良【自书】/【应援】：ai-qeval 票 10 的同帧换面（锁定技面 → 可选技面）现场。"""


def _engine() -> Engine:
    """两人空场：这几条询问都不需要真牌 / 真技能，只需要"问得出来"。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec()],
        deck=deck_excluding(PACK),
        turn_seat=0,
    )
    return Engine.from_state(state, seed=1)


def _candidate(
    skill_id: str, *, owner: int = 0, optional: bool = True
) -> ActivationCandidate:
    """一条 :class:`ActivationCandidate`（定义取自 ``CATALOG``；只问面本身，不带项）。"""
    definition = CATALOG[skill_id]
    return ActivationCandidate(
        instance=SkillInstance(
            owner=owner,
            skill_id=skill_id,
            source=SkillSource(kind=SkillSourceKind.HERO_CARD, skill_id=skill_id),
            definition=definition,
        ),
        plan=ActivationPlan(optional=optional),
        items=(),
        forced=not optional,
    )


def _ask_skill_activation(engine: Engine, frame: Frame):
    """本票的那一问：actor=1 的"是否发动【反馈】"（生产形状带承载帧）。"""
    return engine.ask_query(
        QueryKind.SKILL_ACTIVATION,
        1,
        Timing.DAMAGE_AFTER_TAKE,
        frame=frame,
        payload=SkillActivationContext(skill_id=FANKUI),
    )


def _ask_dodge_window(engine: Engine, frame: Frame):
    """`steps._dodge_window` 的那一问（`ask_query(frame=…)` 的生产形状）。"""
    return engine.ask_query(
        QueryKind.DODGE,
        0,
        Timing.RESOLVE_BEFORE_EFFECT,
        frame=frame,
        payload=DodgeContext(),
    )


def _ask_nullify_window(engine: Engine, frame: Frame):
    """无懈收集式窗口的那一问（`steps._collected_response_window` 的载荷形状）。"""
    return engine.ask_respond(
        frame,
        0,
        Timing.RESOLVE_BEFORE_EFFECT,
        engine.respond_context(
            frame,
            0,
            cause=WindowCause.NULLIFY,
            required="nullify",
            target=0,
            mode=RespondMode.USE,
        ),
    )


def _queries(engine: Engine, kind: QueryKind) -> list:
    """记录流里这一类的询问（重问会多一条）。"""
    return [
        record.query
        for record in engine.records
        if record.kind == "query" and record.query.kind == kind
    ]


def test_an_accepted_answer_is_not_returned_to_a_different_question():
    """【反馈】那一问的应答不得被无懈窗口吃掉（kind 与 actor 都不同）。"""
    engine = _engine()
    feedback_frame = Frame(kind=FrameKind.DAMAGE, data={"source": 0}, frame_id=160)
    assert engine.suspended(_ask_skill_activation(engine, feedback_frame)), "第一问应当挂起"
    activation = ActivateSkill(skill_id=FANKUI, answers_seq=engine.pending.seq)
    engine.submit(activation)

    nullify_frame = Frame(kind=FrameKind.RESOLVE, data={"source": 0}, frame_id=202)
    returned = _ask_nullify_window(engine, nullify_frame)

    assert engine.suspended(returned), (
        "无懈窗口拿到了【反馈】那一问的应答（应答没有被绑到接受它的那一问）："
        f"{returned!r}"
    )
    assert engine.pending is not None
    assert engine.pending.kind == QueryKind.RESPOND
    assert engine.pending.actor == 0
    assert all(isinstance(action, Pass) for action in engine.pending.legal_actions), (
        "合成局面里无懈窗口只该有 Pass——这条同时反证：被吞掉的那条应答**不在**本问候选里"
    )

    # 两问各自取走自己的应答（§3：同一问只问一次，重入取回决定）。
    nullify_answer = Pass(answers_seq=engine.pending.seq)
    engine.submit(nullify_answer)
    assert _ask_nullify_window(engine, nullify_frame) == nullify_answer, (
        "无懈窗口重入时取回的是**它自己**那条应答"
    )
    assert _ask_skill_activation(engine, feedback_frame) == activation, (
        "【反馈】那一问重入时取回它被接受的那条应答，而不是重问"
    )
    assert len(_queries(engine, QueryKind.SKILL_ACTIVATION)) == 1, "【反馈】只问一次"
    assert len(_queries(engine, QueryKind.RESPOND)) == 1, "无懈窗口只问一次"


def test_an_answer_does_not_cross_to_the_same_question_in_another_frame():
    """同一 actor、同一条无懈窗口：**另一帧**的那一问不得取走本帧的应答。"""
    engine = _engine()
    frame_a = Frame(kind=FrameKind.RESOLVE, data={"source": 0}, frame_id=101)
    frame_b = Frame(kind=FrameKind.RESOLVE, data={"source": 0}, frame_id=202)

    assert engine.suspended(_ask_nullify_window(engine, frame_a))
    answer_a = Pass(answers_seq=engine.pending.seq)
    engine.submit(answer_a)

    returned = _ask_nullify_window(engine, frame_b)
    assert engine.suspended(returned), (
        "B 帧的无懈窗口拿到了 A 帧那一问的应答（应答跨帧错配）："
        f"{returned!r}"
    )
    assert engine.pending is not None
    answer_b = Pass(answers_seq=engine.pending.seq)
    engine.submit(answer_b)

    assert _ask_nullify_window(engine, frame_a) == answer_a, "A 帧取回自己那条"
    assert _ask_nullify_window(engine, frame_b) == answer_b, "B 帧取回自己那条"
    assert len(_queries(engine, QueryKind.RESPOND)) == 2, "两帧各问一次，都不重问"


def test_two_dodge_windows_in_different_frames_do_not_share_an_answer():
    """`ask_query` 的【闪】窗口带承载帧：同一 actor 的两帧不得互换应答（复审 finding 1）。"""
    engine = _engine()
    frame_a = Frame(kind=FrameKind.RESOLVE, data={"source": 0}, frame_id=303)
    frame_b = Frame(kind=FrameKind.RESOLVE, data={"source": 0}, frame_id=404)

    assert engine.suspended(_ask_dodge_window(engine, frame_a))
    answer_a = Pass(answers_seq=engine.pending.seq)
    engine.submit(answer_a)

    returned = _ask_dodge_window(engine, frame_b)
    assert engine.suspended(returned), (
        "B 帧的【闪】窗口拿到了 A 帧那一问的应答（`ask_query` 没有承载帧身份）："
        f"{returned!r}"
    )
    assert engine.pending is not None
    answer_b = Pass(answers_seq=engine.pending.seq)
    engine.submit(answer_b)

    assert _ask_dodge_window(engine, frame_a) == answer_a, "A 帧取回自己那条"
    assert _ask_dodge_window(engine, frame_b) == answer_b, "B 帧取回自己那条"
    assert len(_queries(engine, QueryKind.DODGE)) == 2, "两帧各问一次，都不重问"


def test_a_cached_activation_answer_is_reasked_when_its_skill_leaves_the_face():
    """同一帧的第二次「是否发动」：旧答案里的技能不在新面里 ⇒ 作废重问，不许原样交回。

    ai-qeval 票 10（seed 1066137739158200645）：马良【自书】/【应援】同帧两次
    ``MOVE_AFTER``，第一次面里只有带锁定的候选、选中【自书】，第二次的面换成
    【应援】——缓存键不含派发范围（票 23 的既定口径，**不动**），旧答案原样交回让
    派发环的成员判定抛「应答的技能不在本轮候选里」。修法 = 只沿用**仍是本面合法动作**
    的旧答案：面没变时照旧沿用（票 23 的裁定），面变了就按缓存未命中重问。
    """
    engine = _engine()
    frame = Frame(kind=FrameKind.RESOLVE, data={}, frame_id=41)
    zishu = _candidate(ZISHU, optional=False)
    yingyuan = _candidate(YINGYUAN, optional=True)
    dispatch = dict(timing=Timing.MOVE_AFTER, key="MOVE_AFTER", depth=0, seat=0, round=0)

    assert engine.suspended(
        engine.ask_skill_activation(frame, (zishu,), allow_pass=False, **dispatch)
    ), "第一面应当发问"
    accepted = ActivateSkill(skill_id=ZISHU, answers_seq=engine.pending.seq)
    engine.submit(accepted)

    # 同一张面重入（挂起续跑 / 同面第二次触发）：票据 23 的裁定，沿用旧答案、不重问。
    assert engine.ask_skill_activation(frame, (zishu,), allow_pass=False, **dispatch) == accepted
    assert len(_queries(engine, QueryKind.SKILL_ACTIVATION)) == 1, "同一张面只问一次"

    # 同一帧的下一次派发：候选换成【应援】；旧答案【自书】不在新面里 ⇒ 必须重问。
    returned = engine.ask_skill_activation(frame, (yingyuan,), allow_pass=True, **dispatch)
    assert engine.suspended(returned), (
        "新面拿到的是上一次派发的旧答案（【自书】不在本轮候选里）："
        f"{returned!r}"
    )
    assert engine.pending is not None
    offered = [
        action.skill_id
        for action in engine.pending.legal_actions
        if isinstance(action, ActivateSkill)
    ]
    assert offered == [YINGYUAN], "新面只铺【应援】"
    assert any(isinstance(action, Pass) for action in engine.pending.legal_actions), (
        "可选面应当有 Pass"
    )

    fresh = ActivateSkill(skill_id=YINGYUAN, answers_seq=engine.pending.seq)
    engine.submit(fresh)
    assert engine.ask_skill_activation(frame, (yingyuan,), allow_pass=True, **dispatch) == fresh, (
        "新面重入取回的是新答案"
    )
    assert len(_queries(engine, QueryKind.SKILL_ACTIVATION)) == 2, "两张面各问一次"


def test_a_cached_pass_does_not_outlive_a_face_that_forbids_passing():
    """缓存里的 ``Pass`` 在新面**不给放弃**时同样作废（同一张面的合法动作判定）。"""
    engine = _engine()
    frame = Frame(kind=FrameKind.RESOLVE, data={}, frame_id=42)
    optional_face = (_candidate(YINGYUAN, optional=True),)
    forced_face = (_candidate(ZISHU, optional=False),)
    dispatch = dict(timing=Timing.MOVE_AFTER, key="MOVE_AFTER", depth=0, seat=0, round=0)

    assert engine.suspended(
        engine.ask_skill_activation(frame, optional_face, allow_pass=True, **dispatch)
    )
    declined = Pass(answers_seq=engine.pending.seq)
    engine.submit(declined)
    assert (
        engine.ask_skill_activation(frame, optional_face, allow_pass=True, **dispatch)
        == declined
    ), "同一张面重入取回 Pass"

    returned = engine.ask_skill_activation(frame, forced_face, allow_pass=False, **dispatch)
    assert engine.suspended(returned), "全强制面拿到旧 Pass（本面不给放弃）：必须重问"
    assert engine.pending is not None
    assert not any(isinstance(action, Pass) for action in engine.pending.legal_actions), (
        "全强制面没有 Pass"
    )
    accepted = ActivateSkill(skill_id=ZISHU, answers_seq=engine.pending.seq)
    engine.submit(accepted)
    assert (
        engine.ask_skill_activation(frame, forced_face, allow_pass=False, **dispatch)
        == accepted
    )


def test_the_move_after_continuation_frame_still_takes_its_own_answer():
    """`MOVE_AFTER` 的续跑帧是**同一问**：仍取回自己的应答，不重问（§3）。"""
    engine = _engine()
    carrying = Frame(kind=FrameKind.RESOLVE, data={"source": 0}, frame_id=41)
    assert engine.suspended(_ask_nullify_window(engine, carrying))
    accepted = Pass(answers_seq=engine.pending.seq)
    engine.submit(accepted)

    event = MoveEvent(
        cards=(engine.state.card(0),),
        from_zone=ZoneRef(Zone.HAND, 0),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        after_holder=None,
        actor=0,
    )
    continuation = Engine._resume_frame(carrying, event)
    assert continuation.frame_id == 0, "续跑帧的帧号恒为 0（冻结基准的坐标，不能改）"

    assert _ask_nullify_window(engine, continuation) == accepted, (
        "续跑帧是同一问：它必须取回自己的应答，而不是把玩家再问一遍"
    )
    assert len(_queries(engine, QueryKind.RESPOND)) == 1, "续跑不得重问"

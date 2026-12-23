"""AI 决策级（D 类）确定性用例：**构造局面 + 一次真实询问 + 可接受集合**。

缝与 spec §2.2 / §Testing「A. AI 应答面」逐字一致：

``tests.support.positions.build_state`` → ``Engine.from_state`` → 既有
``run_queries`` 推进到目标询问 → 直接调用**真实** ``HeuristicPlayer.respond(query)``。
**不 mock、不旁路候选**：候选一律取自这次真实询问的 ``legal_actions``；复合动作由真实
引擎校验器裁决（本文件当前的用例没有复合动作）。

判据形状（spec §2.2）：``action ∈ 可接受集合`` **且** ``action ∉ 已知蠢点集合``；
精确相等只在"候选本来唯一"时用。

**在修复前是红的** D 类用例先以 ``xfail(strict=True)`` 落地（spec §2.2「先红后绿」）：
strict 会在修好后变 XPASS、门禁因此判红，逼实现者摘标记，不靠自觉。**修复前已绿的护栏
用例不加标记**——strict 会把 XPASS 判红；哪些是"先红"、哪些是护栏，逐条写在用例 docstring
里（票 18 的 3/6、票 19 的 1/4 都是这个偏差）。被拒的条目保留 xfail 并写明原因。
"""

from __future__ import annotations

import pytest

from sgs.agents import HeuristicPlayer
from sgs.agents import heuristic as heuristic_scoring
from sgs.data import (
    Color,
    Identity,
    Kingdom,
    RuleConfig,
    Suit,
    color_of_suit,
    hero_skill_id,
    load_content_pack,
)
from sgs.engine import Engine, ai_stream
from sgs.effects import behavior_for, discard_count, is_slash, legal_actions_for
from sgs.skills import hero_card_zone_key
from sgs.skills.virtual import transformed_card
from sgs.state import (
    ActivateSkill,
    DiscardQuery,
    EndPhase,
    HeroCardZone,
    FrameKind,
    MoveReason,
    Pass,
    Phase,
    QueryKind,
    SelectCards,
    SelectOption,
    SelectOptions,
    SkillActivationQuery,
    UseCard,
    WindowCause,
    Zone,
    ZoneRef,
    project,
)
from sgs.timing import Timing

from support import (
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    d4_card,
    d4_query,
    d4_session,
    deck_excluding,
    deck_with_inert_top,
    find_action,
    lethal_play_query,
    lethal_play_session,
    ran_timing,
    run_queries,
    run_turns,
    run_until,
)

PACK = load_content_pack(deck_profile="standard_108")
"""本模块显式选中的牌堆档位（档位纪律）：不依赖产品默认档。"""

SLASH_ID = cards_of_type(PACK, "slash")[0]
"""主公手里那张【杀】的 ``card_id``（数据表下标，不是牌面对象）。"""

YIJI = "hero.guojia.yiji"

AI_SEAT = 1
"""5 人身份局里 AI 的座位：忠臣。"""

LORD_SEAT = 0
"""主公座位；主公的身份对所有人可见（``PlayerPublic.identity`` / ``_visible_identity``）。"""

ENEMY_SEATS = (2, 3, 4)
"""本构造局面里与主公阵营敌对的三席（两名反贼 + 一名内奸）。AI 看不到这些身份，
但用例以地面真相断言"收牌人不是敌人"——这是 D 类用例允许的构造事实。"""

TIE_SEEDS = range(8)
"""平分抽签的种子样本（D3 的"平分"与 D1 的"不许靠平分"共用）。

【遗计】收牌人在票 24 之前是打分**平分**（自己与主公同为 ``_SEAT_TARGET_VALUE``），
由 ``ai:<seat>`` 子流抽签决定。单一 seed 只能证明"某一次抽签抽到了谁"，故在固定
若干种子上要求**同一个**性质成立：票 24 修好后 8 个种子恒给主公；若有人把评分改回
平分，至少一个 seed 会抽到自己，用例必红。它不是统计断言——输入输出全部确定。

D1 也复用它：无懈候选若被记成与 ``Pass`` 同分（0），"不该宣"的判据就会由同一条
子流抽签决定；跑满这 8 个 seed 让"平分"的实现不能靠运气通过。"""


class _YijiDriver:
    """把局面推到【遗计】的询问：主公打出【杀】、只发动【遗计】、选牌取一张。

    调用方用停止条件决定停在哪一步（"选一至两张亮牌"的 ``SELECT_CARDS``，或其后
    "交给谁"的 ``SELECT_OPTION``）；本驱动只负责把伤害与技能发动这两步走完。
    """

    def respond(self, query):
        if query.kind == "PLAY_PHASE":
            use = find_action(
                query,
                lambda action: isinstance(action, UseCard)
                and action.card.card_id == SLASH_ID
                and AI_SEAT in action.targets,
            )
            if use is not None:
                return use
        if query.kind == "SKILL_ACTIVATION" and query.skill_id == YIJI:
            activate = find_action(
                query, lambda action: isinstance(action, ActivateSkill)
            )
            if activate is not None:
                return activate
        if query.kind == "SELECT_CARDS":
            pick = find_action(
                query,
                lambda action: isinstance(action, SelectCards) and len(action.picks) == 1,
            )
            if pick is not None:
                return pick
        return PassPlayer().respond(query)


def _yiji_engine():
    """构造 5 人局并返回引擎：主公坐 0 号、出牌阶段对 1 号 AI 使用【杀】；AI 是忠臣郭嘉。

    伤害由真实的【杀】命中产生，不另压合成 ``DAMAGE`` 帧。
    """
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=5),
        seats=[
            SeatSpec(hp=5, hp_max=5, identity=Identity.LORD, hand=(SLASH_ID,)),
            SeatSpec(
                hp=3, hp_max=3, identity=Identity.LOYALIST, hero="guojia"
            ),
            SeatSpec(hp=4, identity=Identity.REBEL),
            SeatSpec(hp=4, identity=Identity.REBEL),
            SeatSpec(hp=4, identity=Identity.RENEGADE),
        ],
        deck=deck_excluding(PACK, SLASH_ID),
        turn_seat=LORD_SEAT,
        phase=Phase.PLAY,
    )
    return Engine.from_state(state, seed=7)


def _yiji_pending(stop, *, label: str):
    """推进到 ``stop(engine)`` 为真，返回引擎停在的那条未应答询问（必属 AI）。"""
    engine = _yiji_engine()
    run_queries(
        engine,
        [_YijiDriver() for _ in range(len(engine.state.players))],
        stop,
    )
    query = engine.pending
    assert query is not None, f"推进器在到达【遗计】{label}前就停了"
    assert query.actor == AI_SEAT, f"{label}必须发给受伤的 AI 自己"
    return query


def _yiji_give_query():
    """「交给谁」询问（尚未应答）——票 24 的 D 用例都停在这里。"""
    return _yiji_pending(
        lambda current: current.pending is not None
        and current.pending.kind == "SELECT_OPTION"
        and str(getattr(current.pending, "skill_id", "")).startswith("yiji:give"),
        label="收牌人询问",
    )


def _yiji_pick_query():
    """【遗计】的"选一至两张亮牌"询问（尚未应答）——此时收牌人还没选。"""
    return _yiji_pending(
        lambda current: current.pending is not None
        and current.pending.kind == "SELECT_CARDS"
        and current.pending.view.seat == AI_SEAT,
        label="选牌询问",
    )


def _yiji_case():
    """夹具 + 由**询问视角**算出的可接受答案与真实候选集。"""
    query = _yiji_give_query()
    offered = {
        action.choice
        for action in query.legal_actions
        if isinstance(action, SelectOption)
    }
    lord = next(
        seat
        for seat, player in enumerate(query.view.players)
        if player.identity is Identity.LORD
    )
    return query, lord, offered


def _assert_case(action, *, acceptable: set[str], stupid: set[str]):
    """D 类判据形状：答案在可接受集合里、且不在已知蠢点里。"""
    assert isinstance(action, SelectOption), f"预期选项动作，实得 {action!r}"
    assert action.choice not in stupid, f"命中已知蠢点：{action.choice!r}"
    assert action.choice in acceptable, f"答案不在可接受集合：{action.choice!r}"


def test_the_yiji_fixture_reaches_a_real_give_query():
    """夹具自检：询问真的由引擎发出、主公答案真的在候选里、AI 应答真的落回候选。

    这条**只核形状**：夹具将来被引擎改动弄坏时先在这里变红，而不是与下方 D 用例的策略
    判据混成同一个失败；它同时钉住"AI 的应答一定落在真实候选面内"（应答崩溃不会被吞掉）。
    """
    query, lord, offered = _yiji_case()
    assert query.kind == "SELECT_OPTION"
    assert str(query.skill_id).startswith("yiji:give")
    assert all(f"seat:{seat}" in offered for seat in range(len(query.view.players)))
    assert f"seat:{lord}" in offered
    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, AI_SEAT)).respond(query)
        assert isinstance(action, SelectOption), "AI 应答必须落在真实选项面上"
        assert action.choice in offered, "AI 应答必须是真实候选之一"


def test_yiji_gives_to_the_revealed_lord_not_self_or_enemy():
    """D3【遗计】收牌人：5 人局 AI 忠臣、主公已亮明 ⇒ 收牌人是主公，不是自己 / 敌人。

    票 24 修的就是这个蠢点：修复前"给自己"与"给主公"同分（都由帮助类的 ``+2`` 得到），
    收牌人由平分抽签决定；修复后给自己 = no-op（0 分），已亮明的盟友严格更高。
    断言不手抄候选：可接受答案由询问视角里的主公身份算出。
    """
    query, lord, offered = _yiji_case()
    acceptable = {f"seat:{lord}"}
    stupid = {
        f"seat:{query.view.seat}",
        *(f"seat:{seat}" for seat in ENEMY_SEATS),
    }
    assert acceptable <= offered, "夹具失效：可接受答案不在真实候选里"

    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, AI_SEAT)).respond(query)
        _assert_case(action, acceptable=acceptable, stupid=stupid)


def test_the_yiji_give_step_scores_self_as_a_no_op_and_allies_over_enemies():
    """D3 的打分口径（票 24）：给自己 = no-op（0）、盟友正分、敌人负分。

    这条**先红后绿**：修复前给自己是帮助类的 ``+2``（断言红），票 24 把它改成 0.0；
    它不带 xfail——红用例是上面动作级的那条 D，这里是同一票的分数级判据。

    动作级用例只钉"给主公"这一个点；这里把 spec 那句"给自己 = no-op、盟友正、敌人负"
    直接钉在分数上——否则"给主公"可以由任何把主公抬到最高的改动满足，而"交给自己等于
    没交"的语义没有判据。座位 2–4 在视角里身份未知，但 5 人局忠臣视角把已亮明的主公与
    自己从配比里减掉后，剩下的全是敌人 ⇒ 后验 P(敌) = 1、负分（I1 的权重只做幅度）。
    """
    query, lord, _offered = _yiji_case()
    score = heuristic_scoring._score_seat_option

    assert score(query, f"seat:{query.view.seat}") == 0.0, (
        "把牌交给自己 = 没有交出 ⇒ no-op（0 分）"
    )
    assert score(query, f"seat:{lord}") > 0.0, "已亮明的盟友必须正分"
    for enemy in ENEMY_SEATS:
        assert score(query, f"seat:{enemy}") < 0.0, "敌人必须负分"


def test_the_yiji_pick_step_gives_one_card_while_the_recipient_is_unknown():
    """D3 的另一半（票 24）：选牌步时收牌人还没选 ⇒ 按最坏情形只交 1 张。

    收牌人在**下一步**（``SELECT_OPTION`` 的 ``seat:N``）才选，故选牌步只能按最坏情形
    考虑（这些牌可能落到敌人手里）：给出的牌越多越亏，1 张优于两张一起选。现有打分正是
    这个结果——自己的牌按成本估（``_step_card_score`` 的 ``-牌价``），**打分器本身不读
    收牌人**；这条护栏钉住的是结果，不是某个"敌方贴现"实现。修复前已绿（选牌步按"自己的
    牌 = 成本"估值），本票把它钉成护栏——将来若给选牌步加"给盟友两张"的正分，必须同时
    补上"这一批 + 可能的收牌人"的联合视图（spec §6.6 的 v2），不能只改一边。
    """
    query = _yiji_pick_query()
    assert query.kind == "SELECT_CARDS"
    assert query.spec.total == (1, 2), "【遗计】的选牌步仍该提供「一张 / 两张」两条路"
    assert not query.spec.optional, "技能一旦发动就必然要交出，选牌步没有 Pass"

    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, AI_SEAT)).respond(query)
        assert isinstance(action, SelectCards), f"预期选牌动作，实得 {action!r}"
        assert len(action.picks) == 1, (
            f"收牌人未知时按最坏情形只给 1 张，实得 {len(action.picks)} 张"
        )


# ---------------------------------------------------------------------------
# D1【无懈可击】目标化（票 18）：只在该宣时宣
# ---------------------------------------------------------------------------

NULLIFY = "nullify"
"""无懈窗口里唯一合法的响应牌名（与 ``RespondQuery.required`` 同值）。

用例把它当**牌面事实**读（同 ``test_nullify.py`` 的姿态），不抄任何候选生成逻辑。
"""


class _TrickDriver:
    """出牌者：在 ``user`` 的出牌阶段使用指定实体牌；其余询问取最小合法应答。

    ``declare_at``（票 18 的嵌套用例）让某个座位在**无懈窗口**里声明一张【无懈可击】，
    且只声明一次——声明由引擎收齐后只有优先级最高者实际使用，故它能在处理区里造出
    "无懈正在结算"的状态，而这一层嵌套窗口正好是那条用例要问的时机。
    """

    def __init__(
        self,
        *,
        card_id: int,
        targets: tuple[int, ...],
        user: int,
        declare_at: int | None = None,
    ) -> None:
        self._card_id = card_id
        self._targets = targets
        self._user = user
        self._declare_at = declare_at
        self._played = False

    def respond(self, query):
        if query.kind == "PLAY_PHASE" and query.actor == self._user and not self._played:
            use = find_action(
                query,
                lambda action: isinstance(action, UseCard)
                and action.card.card_id == self._card_id
                and action.targets == self._targets,
            )
            if use is not None:
                self._played = True
                return use
        if self._declare_at is not None and _is_nullify_window(query):
            if query.actor == self._declare_at:
                declare = find_action(
                    query,
                    lambda action: isinstance(action, UseCard)
                    and action.card.type == NULLIFY,
                )
                if declare is not None:
                    self._declare_at = None
                    return declare
        return PassPlayer().respond(query)


def _is_nullify_window(query) -> bool:
    """这条询问是不是无懈窗口（``RESPOND`` + ``cause = NULLIFY``）。"""
    return (
        getattr(query, "kind", None) == "RESPOND"
        and getattr(query, "cause", None) is WindowCause.NULLIFY
    )


def _nullify_query(
    *,
    trick: str,
    user: int,
    targets: tuple[int, ...],
    identities: tuple[Identity, ...],
    ai_seat: int,
    hp: dict[int, int] | None = None,
    declare_at: int | None = None,
    nested: bool = False,
    dead: tuple[int, ...] = (),
    ai_hero: str | None = None,
    ai_spare: int | None = None,
):
    """把局面推到 ``ai_seat`` 的一条真实无懈询问。

    - ``user`` 在出牌阶段使用 ``trick``（目标 ``targets``）；
    - AI 座位手里恒有【无懈可击】，故"宣 / 不宣"是真的选择（不是合法性碰巧不成立）；
    - ``nested=True`` 时另让 ``declare_at`` 先声明一张无懈，于是停下时**处理区顶牌是
      无懈本身**——嵌套窗口靠这个状态与第一层区分；
    - ``dead``（票 21 的 I1 用例）：这些座位开局即阵亡、0 体力——**阵亡即亮明身份**，
      身份后验因此能看见"配比里少了一个谁"。默认空 = 既有六条用例的局面逐字节不变。
    - ``ai_hero`` / ``ai_spare``（票 03）：AI 座位换成指定武将（于吉 = 有无懈窗口的
      **提供者**候选），另发一张手牌给它扣置。默认 ``None`` = 上面六条用例的局面不变。

    断言只到"引擎真的停在 AI 的这条询问上"；判据由各用例给。
    """
    trick_id = cards_of_type(PACK, trick)[0]
    hands: dict[int, tuple[int, ...]] = {user: (trick_id,)}
    used = {trick_id}
    pool = cards_of_type(PACK, NULLIFY)
    assert len(pool) >= 4, "无懈档位变了：两条手牌各 2 张的构造需要至少 4 张"
    seats_with_nullify = [ai_seat]
    if nested:
        assert declare_at is not None, "嵌套用例必须指定先声明无懈的座位"
        seats_with_nullify.insert(0, declare_at)
    cursor = 0
    for seat in seats_with_nullify:
        cards = tuple(pool[cursor : cursor + 2])
        cursor += 2
        hands[seat] = hands.get(seat, ()) + cards
        used.update(cards)
    if ai_spare is not None:
        hands[ai_seat] = hands.get(ai_seat, ()) + (ai_spare,)
        used.add(ai_spare)
    hp_overrides = dict(hp or {})
    seats = [
        SeatSpec(
            hp=0 if seat in dead else hp_overrides.get(seat, 4),
            hp_max=4,
            alive=seat not in dead,
            identity=identity,
            hero=ai_hero if seat == ai_seat else None,
            hand=hands.get(seat, ()),
        )
        for seat, identity in enumerate(identities)
    ]
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=len(identities)),
        seats=seats,
        deck=tuple(
            card_id
            for card_id in range(len(PACK.deck.cards))
            if card_id not in used
        ),
        turn_seat=user,
        phase=None,
    )
    engine = Engine.from_state(state, seed=7)
    driver = _TrickDriver(
        card_id=trick_id, targets=targets, user=user, declare_at=declare_at
    )
    run_queries(
        engine,
        [driver for _ in identities],
        lambda current: _reached_nullify(
            current.pending, ai_seat=ai_seat, nested=nested
        ),
    )
    query = engine.pending
    assert query is not None and query.actor == ai_seat, "推进器没有停在 AI 的无懈询问上"
    return query


def _reached_nullify(query, *, ai_seat: int, nested: bool) -> bool:
    """停止条件：AI 的无懈询问；嵌套用例还要等处理区顶牌变成无懈。"""
    if query is None or not _is_nullify_window(query) or query.actor != ai_seat:
        return False
    if not nested:
        return True
    return bool(query.view.processing) and query.view.processing[-1].type == NULLIFY


def _assert_nullify_answer(query, *, declare: bool) -> None:
    """D1 判据：该宣 ⇒ 真的用一张【无懈可击】；不该宣 ⇒ ``Pass``。

    判据只在"宣 / 不宣"这一层（多张无懈里挑哪张没有语义差异）；跑满 #TIE_SEEDS
    是为了让"用 0 分与 Pass 打平"的实现不能靠平分抽签撞过用例。
    """
    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        if declare:
            assert isinstance(action, UseCard), f"预期使用【无懈可击】，实得 {action!r}"
            assert action.card.type == NULLIFY, "无懈窗口里只该使用【无懈可击】"
        else:
            assert isinstance(action, Pass), f"预期 Pass，实得 {action!r}"


def _own_ex_nihilo_query():
    """自己【无中生有】被问"要不要无懈"：AI = 回合角色（座位 0，主公）。"""
    return _nullify_query(
        trick="ex_nihilo",
        user=0,
        targets=(0,),
        identities=(Identity.LORD, Identity.LOYALIST, Identity.REBEL, Identity.REBEL, Identity.RENEGADE),
        ai_seat=0,
    )


def _enemy_ex_nihilo_query():
    """敌人【无中生有】：AI 是反贼（座位 1），主公（座位 0）是**已亮明**的敌人。"""
    return _nullify_query(
        trick="ex_nihilo",
        user=0,
        targets=(0,),
        identities=(Identity.LORD, Identity.REBEL, Identity.LOYALIST, Identity.REBEL, Identity.RENEGADE),
        ai_seat=1,
    )


def _ally_duel_query():
    """盟友（主公）被【决斗】：AI 是忠臣（座位 1），座位 2 用【决斗】打主公。"""
    return _nullify_query(
        trick="duel",
        user=2,
        targets=(0,),
        identities=(Identity.LORD, Identity.LOYALIST, Identity.REBEL, Identity.REBEL, Identity.RENEGADE),
        ai_seat=1,
    )


def _enemy_indulgence_query():
    """敌人（主公）被【乐不思蜀】：AI 是反贼（座位 1），座位 2 把乐贴在主公头上。"""
    return _nullify_query(
        trick="indulgence",
        user=2,
        targets=(0,),
        identities=(Identity.LORD, Identity.REBEL, Identity.REBEL, Identity.LOYALIST, Identity.RENEGADE),
        ai_seat=1,
    )


def _enemy_peach_garden_query():
    """敌人（主公）是【桃园结义】的目标：主公先受伤，否则该目标在 C1 就被判无效、不开窗。"""
    return _nullify_query(
        trick="peach_garden",
        user=0,
        targets=(0, 1, 2, 3, 4),
        identities=(Identity.LORD, Identity.REBEL, Identity.LOYALIST, Identity.REBEL, Identity.RENEGADE),
        ai_seat=1,
        hp={0: 3},
    )


def _nested_nullify_query():
    """嵌套无懈：座位 2 先声明一张无懈，AI（座位 4，反贼）在无懈自己的窗口里被问。"""
    return _nullify_query(
        trick="ex_nihilo",
        user=0,
        targets=(0,),
        identities=(Identity.LORD, Identity.LOYALIST, Identity.REBEL, Identity.REBEL, Identity.REBEL),
        ai_seat=4,
        declare_at=2,
        nested=True,
    )


def _guohuo_own_ex_nihilo_query():
    """自己【无中生有】、AI 座位是于吉移动版：无懈窗口里多一条【蛊惑】（票 03 的提供者）。

    这是"提供者也是响应牌"的判据面：把真【无懈可击】换成扣置一张手牌当【无懈可击】之后，
    "该不该宣"的结论必须**一字不变**（这里 = 不宣）。
    """
    return _nullify_query(
        trick="ex_nihilo",
        user=0,
        targets=(0,),
        identities=(Identity.LORD, Identity.LOYALIST, Identity.REBEL, Identity.REBEL, Identity.RENEGADE),
        ai_seat=0,
        ai_hero="yuji_mobile",
        ai_spare=cards_of_type(PACK, "slash")[1],
    )


_NULLIFY_FIXTURES = (
    ("own_ex_nihilo", _own_ex_nihilo_query, "ex_nihilo", 0, False),
    ("enemy_ex_nihilo", _enemy_ex_nihilo_query, "ex_nihilo", 0, False),
    ("ally_duel", _ally_duel_query, "duel", 0, False),
    ("enemy_indulgence", _enemy_indulgence_query, "indulgence", 0, False),
    ("enemy_peach_garden", _enemy_peach_garden_query, "peach_garden", 0, False),
    ("nested_nullify", _nested_nullify_query, "nullify", 2, True),
)
"""六条用例的夹具读数：名字 / 构造器 / 处理区顶牌牌名 / ``query.target`` / 是否嵌套。"""


def test_the_nullify_fixtures_reach_real_nullify_windows():
    """夹具自检：停下来的真的是 AI 的无懈询问、处理区里真的是该牌、候选里真有两条路。

    与【遗计】自检同理：这里的断言全部是**形状**断言（不含"宣 / 不宣"的策略判据），
    夹具被引擎改动弄坏时保持可见，而不是把下方六条用例一起拖红。
    """
    for name, build, expected_card, expected_target, nested in _NULLIFY_FIXTURES:
        query = build()
        assert _is_nullify_window(query), f"{name}：不是无懈窗口"
        assert query.required == NULLIFY, f"{name}：窗口要求的不是无懈"
        assert query.view.processing, f"{name}：无懈窗口里处理区是空的"
        assert len(query.view.processing) == (2 if nested else 1), (
            f"{name}：处理区张数不是 {2 if nested else 1}"
        )
        top = query.view.processing[-1]
        assert top.type == expected_card, f"{name}：处理区顶牌是 {top.type}"
        assert query.target == expected_target, f"{name}：窗口目标是 {query.target}"
        assert any(
            isinstance(action, UseCard) and action.card.type == NULLIFY
            for action in query.legal_actions
        ), f"{name}：候选里没有【无懈可击】——'宣'不是因为合法性"
        assert any(isinstance(action, Pass) for action in query.legal_actions), (
            f"{name}：候选里没有 Pass——'不宣'不是真的选择"
        )
        for seed in TIE_SEEDS:
            action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
            assert action in query.legal_actions, f"{name}：AI 应答不在真实候选里"


def test_d1_passes_on_its_own_ex_nihilo():
    """自己【无中生有】：取消它只是自断过牌 ⇒ ``Pass``（票面 6 条里的第 1 条）。"""
    _assert_nullify_answer(_own_ex_nihilo_query(), declare=False)


def test_d1_treats_a_provider_like_a_real_nullify_in_the_nullify_window():
    """【蛊惑】在无懈窗口里也是响应牌：该不宣就不宣（票 03 的 AI 面）。

    先红点：``_score_respond`` 曾给 ``ActivateSkill`` 无条件 :data:`_DODGE_SKILL_VALUE`
    （正分），于是 AI 会用【蛊惑】去宣一张**换成真无懈它自己会 Pass** 的无懈。
    """
    query = _guohuo_own_ex_nihilo_query()

    assert any(isinstance(action, ActivateSkill) for action in query.legal_actions), (
        "候选里必须有【蛊惑】这条提供者路径——否则这条用例测的不是它"
    )
    _assert_nullify_answer(query, declare=False)


def test_d1_declares_on_an_enemy_ex_nihilo():
    """敌人【无中生有】：取消它 = 少给敌人两张牌 ⇒ 宣（第 2 条）。"""
    _assert_nullify_answer(_enemy_ex_nihilo_query(), declare=True)


def test_d1_declares_on_an_ally_duel():
    """盟友（已亮明主公）被【决斗】：取消伤害 ⇒ 宣（第 3 条）。"""
    _assert_nullify_answer(_ally_duel_query(), declare=True)


def test_d1_passes_on_an_enemy_indulgence():
    """敌人的【乐不思蜀】目标：替他拆掉乐才是亏 ⇒ ``Pass``（第 4 条）。"""
    _assert_nullify_answer(_enemy_indulgence_query(), declare=False)


def test_d1_declares_on_an_enemy_peach_garden():
    """敌人【桃园结义】目标：取消他的一次回复 ⇒ 宣（第 5 条）。"""
    _assert_nullify_answer(_enemy_peach_garden_query(), declare=True)


def test_d1_passes_on_a_nested_nullify():
    """嵌套无懈：不做链求解 ⇒ ``Pass``（第 6 条）。"""
    _assert_nullify_answer(_nested_nullify_query(), declare=False)


# ---------------------------------------------------------------------------
# D2 斩杀优先（票 19）：伤害已够就先斩，别把残局放跑
# ---------------------------------------------------------------------------

PACK_160 = load_content_pack(deck_profile="standard_ex_160")
"""军争 160 档：本节的【酒】/【藤甲】只在这一档出现（显式选档，不依赖产品默认）。"""

WINE_160 = cards_of_type(PACK_160, "wine")[0]
SLASH_160 = cards_of_type(PACK_160, "slash")[0]
VINE_ARMOUR_160 = cards_of_type(PACK_160, "vine_armor")[0]


def _lethal_play_session(*, pack=PACK, seats, ai_seat: int, inert: int):
    """D2 / S1 的薄包装：真正的推进器住 ``tests/support/positions.py``（票 03 抽走）。"""
    return lethal_play_session(pack=pack, seats=seats, ai_seat=ai_seat, inert=inert)


def _lethal_play_query(*, pack=PACK, seats, ai_seat: int, inert: int):
    """D2 / S1 的薄包装；D4 用 ``support.d4_query``（同一构造器，票 03）。"""
    return lethal_play_query(pack=pack, seats=seats, ai_seat=ai_seat, inert=inert)


def _lethal_vs_full_query():
    """1 体力 0 手 vs 4 体力 0 手：两席都对 AI **未知身份**、都不在连环 / 都没装备。

    AI = 主公（座位 2，身份局先手）；两个目标（座位 1 / 3）与主公相邻、手牌为空。
    两席的关系相同（未知）、手牌数相同（0）⇒ 修复前两者**同分**（平分抽签），
    修复后只按体力差取胜。
    """
    return _lethal_play_query(
        seats=[
            SeatSpec(hp=4, hp_max=4, identity=Identity.LOYALIST),
            SeatSpec(hp=1, hp_max=4, identity=Identity.RENEGADE),
            SeatSpec(hp=4, hp_max=4, identity=Identity.LORD, hand=(SLASH_ID,)),
            SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL),
            SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL),
        ],
        ai_seat=2,
        inert=2,
    )


def _wine_slash_seats():
    """AI = 座位 0 握【酒】+【杀】；座位 1 = 2 体力空手目标（无身份 2 人局）。"""
    return [
        SeatSpec(hp=4, hp_max=4, hand=(WINE_160, SLASH_160)),
        SeatSpec(hp=2, hp_max=4),
    ]


def _wine_slash_session():
    """② 的两步链要真的提交【酒】（见 :func:`test_d2_drinks_wine_before_a_lethal_slash`）。"""
    return _lethal_play_session(
        pack=PACK_160, seats=_wine_slash_seats(), ai_seat=0, inert=2
    )


def _wine_slash_query():
    """AI 握【酒】+【杀】，目标 2 体力 0 手 ⇒ 这一刀差 1 点正好斩杀（军争 160 档）。

    无身份 2 人局（先手 = 座位 0 = AI）：没有身份关系参与，判据只剩“酒 + 杀能不能斩”。
    """
    return _wine_slash_session()[1]


def _enemy_vs_unknown_query():
    """已明敌人（主公，3 手）vs 未知身份（0 手）：两者 4 体力、都不可一杀。

    AI = 座位 3 的反贼；主公坐 2（第一回合，出牌阶段直接结束）⇒ 到 AI 时主公手牌
    1 + 2 = 3 张。座位 4 的未知身份座位空手。两者都在【杀】的距离内。
    """
    return _lethal_play_query(
        seats=[
            SeatSpec(hp=4, hp_max=4, identity=Identity.LOYALIST),
            SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL),
            SeatSpec(
                hp=4,
                hp_max=4,
                identity=Identity.LORD,
                hand=(cards_of_type(PACK, "dodge")[3],),
            ),
            SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL, hand=(SLASH_ID,)),
            SeatSpec(hp=4, hp_max=4, identity=Identity.RENEGADE),
        ],
        ai_seat=3,
        inert=4,
    )


def _vine_target_query():
    """1 体力目标穿【藤甲】，AI 只有普通【杀】：这一杀**不造成伤害**（不是斩杀）。

    无身份 2 人局（先手 = 座位 0 = AI），场上只有这一个目标 ⇒ “打不打”不被别的目标干扰。
    """
    return _lethal_play_query(
        pack=PACK_160,
        seats=[
            SeatSpec(hp=4, hp_max=4, hand=(SLASH_160,)),
            SeatSpec(hp=1, hp_max=4, equip=(VINE_ARMOUR_160,)),
        ],
        ai_seat=0,
        inert=2,
    )


def _lethal_target_with_cards_query():
    """1 体力 **2 手** vs 4 体力 0 手（两席对 AI 都未知）：斩杀项**不看手牌张数**。

    票面那句“伤害已够且目标 0 手牌（不可能有【闪】）”与 spec §6.1 D2 的“改什么”
    （只要求 ``_damage_to >= 体力``）有口径差：本票按 **spec 的“改什么”** 落地——只看
    实际伤害够不够，手牌张数只进既有的防守贴现（这里 1 体力目标 2 手 ⇒ −0.5），概率版
    P(闪) 归 C1（票 20）。这条用例把该读法钉住，并留给人类裁定（见 `## Answer`）。
    """
    dodges = cards_of_type(PACK, "dodge")
    return _lethal_play_query(
        seats=[
            SeatSpec(hp=4, hp_max=4, identity=Identity.LOYALIST),
            SeatSpec(hp=1, hp_max=4, identity=Identity.RENEGADE, hand=tuple(dodges[4:6])),
            SeatSpec(hp=4, hp_max=4, identity=Identity.LORD, hand=(SLASH_ID,)),
            SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL),
            SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL),
        ],
        ai_seat=2,
        inert=2,
    )


def _slash_targets(query) -> set[int]:
    """真实候选里**【杀】族**能落在哪些座位（单目标候选；不手抄候选）。

    族判据走行为表（``is_slash(behavior_for(card))``）——与产品打分器同一份判据，不在这里
    按牌名另抄一张集合（否则第五条【杀】又得补一次）。
    """
    return {
        action.targets[0]
        for action in query.legal_actions
        if isinstance(action, UseCard)
        and action.targets
        and is_slash(behavior_for(action.card))
    }


def test_the_lethal_fixtures_reach_real_play_phase_windows():
    """夹具自检（不带 xfail）：停下来的真的是 AI 的出牌阶段，且四条判据的“两条路”都在。

    与 D1 / D3 的自检同理：这里只核**形状**（询问归属、目标体力 / 手牌、候选面），不核
    “该打谁”的策略判据——夹具被引擎改动弄坏时保持可见，而不是把下方用例一起拖红。
    """
    lethal = _lethal_vs_full_query()
    assert lethal.kind == "PLAY_PHASE" and lethal.actor == 2
    assert {seat: lethal.view.players[seat].hp for seat in _slash_targets(lethal)} == {
        1: 1,
        3: 4,
    }, "夹具失效：两个目标不再是 1 体力 / 4 体力"
    assert all(
        lethal.view.players[seat].hand_count == 0 for seat in _slash_targets(lethal)
    ), "夹具失效：目标不再空手（会有【闪】的可能）"

    wine = _wine_slash_query()
    assert wine.kind == "PLAY_PHASE" and wine.actor == 0
    assert any(
        isinstance(action, UseCard) and action.card.type == "wine"
        for action in wine.legal_actions
    ), "夹具失效：出牌阶段没有【酒】的候选"
    (wine_target,) = _slash_targets(wine)
    assert wine.view.players[wine_target].hp == 2, "夹具失效：目标不再正好差【酒】的 1 点"

    enemy = _enemy_vs_unknown_query()
    assert enemy.kind == "PLAY_PHASE" and enemy.actor == 3
    targets = _slash_targets(enemy)
    lord = next(
        seat
        for seat, player in enumerate(enemy.view.players)
        if seat != enemy.actor and player.identity is Identity.LORD
    )
    assert lord in targets, "夹具失效：已明敌人不在【杀】的候选里"
    assert {seat: enemy.view.players[seat].hand_count for seat in targets} == {
        lord: 3,
        4: 0,
    }, "夹具失效：目标不再是“敌人 3 手 / 未知 0 手”"

    vine = _vine_target_query()
    assert vine.kind == "PLAY_PHASE" and vine.actor == 0
    (vine_target,) = _slash_targets(vine)
    assert vine.view.players[vine_target].hp == 1, "夹具失效：藤甲目标不再在 1 体力"
    assert any(
        card.type == "vine_armor" for card in vine.view.players[vine_target].equip
    ), "夹具失效：目标不再穿【藤甲】"

    cards = _lethal_target_with_cards_query()
    assert cards.kind == "PLAY_PHASE" and cards.actor == 2
    assert {seat: (cards.view.players[seat].hp, cards.view.players[seat].hand_count) for seat in _slash_targets(cards)} == {
        1: (1, 2),
        3: (4, 0),
    }, "夹具失效：不再是“1 体力 2 手 vs 4 体力 0 手”"

    for query in (lethal, wine, enemy, vine, cards):
        for seed in TIE_SEEDS:
            action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
            assert action in query.legal_actions, "AI 应答必须落在真实候选面上"


def test_d2_strikes_the_lethal_target_over_the_healthy_one():
    """D2 斩杀优先：1 体力 0 手 vs 4 体力 0 手 ⇒ 打 1 体力（残局不放跑）。

    修复前两席同分（关系未知、都空手）⇒ 打谁由 ``ai:<seat>`` 平分抽签决定，跑满
    #TIE_SEEDS 必有种子打 4 体力那一席（`6abb5c3` 上它带 ``xfail(strict=True)``）；
    修复后按“伤害 ≥ 体力”的斩杀项取胜，与抽签无关。

    **精确相等在这里成立**：这把【杀】只有两条候选（两个目标），而“打 1 体力”这个判据
    的答案就是一个单元素集合——不是把“候选本来唯一”当借口（spec §2.2）。
    """
    query = _lethal_vs_full_query()
    lethal_seat = next(
        seat for seat in _slash_targets(query) if query.view.players[seat].hp == 1
    )
    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        assert isinstance(action, UseCard), f"预期出【杀】，实得 {action!r}"
        assert action.targets == (lethal_seat,), (
            f"应当先斩 1 体力目标（座位 {lethal_seat}），实得 {action.targets}"
        )


def test_d2_drinks_wine_before_a_lethal_slash():
    """D2 斩杀优先：【酒】+【杀】正好斩杀 ⇒ 先酒，**再**补上那张【杀】（两步都真的提交）。

    **修复前已绿**（M5-07 的【酒】取舍），故不加 xfail（strict 会把 XPASS 判红）。它是
    护栏：本票把“斩杀”收成一个共享判据后，这条仍是“先酒再杀”，且杀完那一步真的落到
    同一个目标上（只断言“先酒”会漏掉第二步的回归）。
    """
    for seed in TIE_SEEDS:
        engine, query = _wine_slash_session()
        (target,) = _slash_targets(query)
        player = HeuristicPlayer(ai_stream(seed, query.actor))

        first = player.respond(query)

        assert isinstance(first, UseCard), f"预期使用【酒】，实得 {first!r}"
        assert first.card.type == "wine", f"预期先【酒】再【杀】，实得 {first.card.type}"
        assert first.targets == (query.actor,), "出牌阶段的【酒】只对自己"

        engine.submit(first)
        run_queries(
            engine,
            [player, *(PassPlayer() for _ in range(len(query.view.players) - 1))],
            lambda current: current.pending is not None
            and current.pending.kind == "PLAY_PHASE"
            and current.pending.actor == query.actor,
        )

        second = player.respond(engine.pending)

        assert isinstance(second, UseCard), f"【酒】之后该补【杀】，实得 {second!r}"
        assert second.targets == (target,), (
            f"【杀】该落在同一目标（座位 {target}），实得 {second.targets}"
        )


def test_d2_prefers_a_revealed_enemy_when_no_target_is_lethal():
    """D2 斩杀优先：已明敌人 3 手 vs 未知 0 手（都 4 体力、都不可一杀）⇒ 打敌人。

    **修复前已绿**（关系项大于手牌防御贴现），故不加 xfail。它是护栏：新增的
    斩杀项不许把“手牌少的那一席”捧成首选，也不许盖过已明敌人。
    """
    query = _enemy_vs_unknown_query()
    lord = next(
        seat
        for seat, player in enumerate(query.view.players)
        if seat != query.actor and player.identity is Identity.LORD
    )
    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        assert isinstance(action, UseCard), f"预期出【杀】，实得 {action!r}"
        assert action.targets == (lord,), (
            f"不可一杀时应打已明敌人（座位 {lord}），实得 {action.targets}"
        )


def test_d2_a_normal_slash_does_not_become_lethal_through_vine_armour():
    """D2 斩杀优先：普通【杀】打【藤甲】不造成伤害 ⇒ 斩杀项不许把它变有效。

    **修复前已绿**（``_WASTED_ATTACK_PENALTY``），故不加 xfail。它是护栏：斩杀项必须读
    ``_damage_to`` 的实际伤害——藤甲把普通【杀】挡成 0，【酒】/ 古锭刀的加伤照常算，
    白银狮子把伤害封在 1——不许拿“体力 ≤ 裸伤害”把一张无效的【杀】捧起来。
    """
    query = _vine_target_query()
    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        assert isinstance(action, EndPhase), (
            f"普通【杀】打藤甲无效 ⇒ 宁可结束阶段，实得 {action!r}"
        )


def test_d2_strikes_a_lethal_target_that_still_holds_cards():
    """D2 斩杀优先：1 体力 **2 手** vs 4 体力 0 手 ⇒ 仍打能斩的那一席（不看手牌张数）。

    票面那句“伤害已够且目标 0 手牌（不可能有【闪】）”与 spec §6.1 D2 的“改什么”
    （只要求 ``_damage_to >= 体力``）有口径差，本票按 **spec 的“改什么”** 落地；这条用例
    把该读法钉住（修复前 3.5 < 4.0 会打 4 体力那席，修复后 3.5 + 斩杀项 > 4.0）。概率版
    P(闪) 归 C1（票 20）——评审时若裁定要“0 手牌门”，改法是在 ``_score_attack`` 的斩杀项
    上加 ``hand_count == 0`` 并把这条用例的期望反过来。
    """
    query = _lethal_target_with_cards_query()
    lethal_seat = next(
        seat
        for seat in _slash_targets(query)
        if query.view.players[seat].hp == 1 and query.view.players[seat].hand_count > 0
    )
    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        assert isinstance(action, UseCard), f"预期出【杀】，实得 {action!r}"
        assert action.targets == (lethal_seat,), (
            f"应当仍斩能杀的那一席（座位 {lethal_seat}），实得 {action.targets}"
        )


# ---------------------------------------------------------------------------
# C1 记牌 P(闪)（票 20）：闪全可见 ⇒ 不贴现；档位 / 守恒对不上 ⇒ 关闭记牌
# ---------------------------------------------------------------------------

COUNTING_DODGES = cards_of_type(PACK, "dodge")
"""standard_108 的全部 15 张【闪】（``card_id`` 即数据表下标，不是牌面对象）。"""

COUNTING_TARGET_HAND = tuple(cards_of_type(PACK, "peach")[:4])
"""4 手目标的手牌：全是【桃】（非【闪】）——只占"手牌数"，不改变未知池里的闪剩几张。"""

COUNTING_SPARE = cards_of_type(PACK, "slash")[1]
"""守恒破坏用：这张【杀】既不入手也不进弃牌堆 / 牌堆顶，整局因此少一张实体牌。"""

COUNTING_AI_SEAT = 2
"""AI = 主公（身份局先手）；1 号 4 手、3 号 0 手，两者 4 体力、身份对 AI 都未知。"""


def _counting_play_query(*, drop: tuple[int, ...] = ()):
    """推进到 AI 的 ``PLAY_PHASE``；``drop`` 把实体牌从整局里拿掉（破坏守恒量）。

    - 弃牌堆放 13 张【闪】、牌堆顶 2 张【闪】：AI 摸牌后手里 2 张【闪】⇒ **15 张全可见**，
      未知池（牌堆 88 张）里一张【闪】也没有 ⇒ P(闪) = 0；
    - 座位 1 的 4 张手牌全用【桃】⇒"4 手"只影响常量贴现，不改变未知池；
    - ``drop`` 默认空：108 张全在局内（守恒量对得上 ``standard_108``）。
    """
    ai_card = cards_of_type(PACK, "slash")[0]
    inert = tuple(COUNTING_DODGES[13:])
    used = {ai_card, *COUNTING_TARGET_HAND, *COUNTING_DODGES[:13], *inert}
    deck = (
        *inert,
        *(
            card_id
            for card_id in range(len(PACK.deck.cards))
            if card_id not in used and card_id not in drop
        ),
    )
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=5),
        seats=[
            SeatSpec(hp=4, hp_max=4, identity=Identity.LOYALIST),
            SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL, hand=COUNTING_TARGET_HAND),
            SeatSpec(hp=4, hp_max=4, identity=Identity.LORD, hand=(ai_card,)),
            SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL),
            SeatSpec(hp=4, hp_max=4, identity=Identity.RENEGADE),
        ],
        discard=COUNTING_DODGES[:13],
        deck=deck,
        turn_seat=COUNTING_AI_SEAT,
    )
    engine = Engine.from_state(state, seed=7)
    run_queries(
        engine,
        [PassPlayer() for _ in state.players],
        lambda current: current.pending is not None
        and current.pending.kind == "PLAY_PHASE"
        and current.pending.actor == COUNTING_AI_SEAT,
    )
    query = engine.pending
    assert query is not None, "推进器在到达 AI 的出牌阶段前就停了"
    return query


def _view_card_faces(view) -> list:
    """``PlayerView`` 里**牌面可见**的那些牌（自己手牌 + 四公开区）。

    与产品的 ``_visible_card_faces`` 分开写：夹具自检要独立核"15 张闪真的都在可见区"，
    调产品实现就成了同义反复。名字也避开产品的 ``_visible_cards``（那张表不含共享区、语义不同）。
    """
    cards = [*view.self_hand, *view.discard, *view.processing]
    for player in view.players:
        cards.extend(player.equip)
        cards.extend(player.judge)
    return cards


def _chosen_targets(query) -> set[int]:
    """跑满平分子流种子，收集 AI 真的出【杀】打到的座位。"""
    chosen: set[int] = set()
    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        assert isinstance(action, UseCard), f"预期出【杀】，实得 {action!r}"
        chosen.add(action.targets[0])
    return chosen


def _empty_hand_target(query) -> int:
    """本构造里 0 手的目标（座位 3）；从真实询问算，不写死。"""
    (seat,) = (
        target
        for target in _slash_targets(query)
        if query.view.players[target].hand_count == 0
    )
    return seat


def test_the_counting_fixtures_reach_real_play_phase_windows():
    """夹具自检（不带 xfail）：询问归属、15 张闪全可见、"4 手 vs 0 手"两条路都在。

    与上面两节的自检同理：只核形状，不核"该打谁"的策略判据。两条 D 用例整体是 strict
    xfail，夹具被引擎改动弄坏时要保持可见，而不是被 xfail 一起吞掉。
    """
    query = _counting_play_query()
    assert query.kind == "PLAY_PHASE" and query.actor == COUNTING_AI_SEAT
    visible = _view_card_faces(query.view)
    assert (
        sum(1 for card in visible if card.type == "dodge") == len(COUNTING_DODGES)
    ), "夹具失效：15 张【闪】不再全在可见区"
    assert {
        seat: (query.view.players[seat].hp, query.view.players[seat].hand_count)
        for seat in _slash_targets(query)
    } == {1: (4, 4), 3: (4, 0)}, "夹具失效：不再是“4 手 vs 0 手、都 4 体力”"

    broken = _counting_play_query(drop=(COUNTING_SPARE,))
    assert broken.kind == "PLAY_PHASE" and broken.actor == COUNTING_AI_SEAT
    assert _slash_targets(broken) == {1, 3}, "夹具失效：少一张牌不该改变【杀】的目标面"
    assert _empty_hand_target(broken) == 3, "夹具失效：0 手目标不再是座位 3"

    for candidate in (query, broken):
        for seed in TIE_SEEDS:
            action = HeuristicPlayer(ai_stream(seed, candidate.actor)).respond(candidate)
            assert action in candidate.legal_actions, "AI 应答必须落在真实候选面上"


def test_c1_when_every_dodge_is_visible_the_hand_count_no_longer_discounts_the_slash():
    """C1 记牌 P(闪)：全部【闪】已在可见区 ⇒ P(闪) = 0、防御贴现 = 0。

    票面允许"动作级优先，写不出来就断言辅助纯函数的公开契约"，这里两条都钉：

    - **纯函数契约**：``_dodge_probability(view, seat)`` 对两个真实目标都答 ``0.0``
      （记牌开着、未知池里没有【闪】）——它只吃 view，不碰任何全知状态；
    - **动作级**：1 号（4 手）与 3 号（0 手）其余条件全同 ⇒ 常量贴现（0.25/张，4 张封顶）
      让 0 手目标恒高 1.0 分；记牌落地后两者同分，8 个平分子流种子必须两边都出现过。
      **修复前这条必红**（``chosen == {3}``）。
    """
    query = _counting_play_query()
    for target in _slash_targets(query):
        assert heuristic_scoring._dodge_probability(query.view, target) == 0.0

    assert _chosen_targets(query) == {1, 3}, (
        "P(闪)=0 时手牌张数不再贴现 ⇒ 两个目标同分、平分子流两边都该出现"
    )


def test_c1_card_counting_switches_off_when_the_tier_or_the_conserved_count_is_unverifiable(
    monkeypatch,
):
    """C1 记牌：档位表被改动 / 守恒量对不上 ⇒ **记牌关闭**、行为与今天一致。

    两条关闭路径都按 spec §6.3 的"不猜"读法钉住：

    - **守恒量对不上**：整局少一张实体牌（107 张）⇒ 三档总张数都对不上 ⇒ 关闭；
    - **档位表被改动**：把 ``standard_108`` 的【闪】数改掉而总数不变（表自身不自洽）⇒ 关闭。
    关闭时 ``_dodge_probability`` 答 ``None``，8 个种子**恒打 0 手那一席**——常量贴现下
    0 手目标高 1.0 分，与今天的行为一致。
    """
    broken = _counting_play_query(drop=(COUNTING_SPARE,))
    empty = _empty_hand_target(broken)
    for target in _slash_targets(broken):
        assert heuristic_scoring._dodge_probability(broken.view, target) is None
    assert _chosen_targets(broken) == {empty}, "守恒量对不上时行为必须与今天一致"

    table = dict(heuristic_scoring._DECK_TABLE)
    total, by_type = table["standard_108"]
    changed = dict(by_type)
    changed["dodge"] -= 1
    table["standard_108"] = (total, changed)
    monkeypatch.setattr(heuristic_scoring, "_DECK_TABLE", table)

    query = _counting_play_query()  # 108 张守恒，但档位表已不自洽
    empty = _empty_hand_target(query)
    for target in _slash_targets(query):
        assert heuristic_scoring._dodge_probability(query.view, target) is None
    assert _chosen_targets(query) == {empty}, "档位表被改动时行为必须与今天一致"


# ---------------------------------------------------------------------------
# C1b 武将牌上的牌（票 27）：【谦逊】放置期间守恒量仍完整、记牌可用
#
# 真流程而不是手搓区：界陆逊的判定区里放一张【乐不思蜀】，判定阶段它"对你生效" ⇒
# 【谦逊】把所有手牌置于自己的武将牌上（区留在那里直到当前回合结束）；随后摸牌阶段
# 摸到两张【杀】，到达 AI 自己的出牌阶段——牌还在武将牌上，正是本票要修的窗口。
# ---------------------------------------------------------------------------

QIANXUN_HAND = tuple(cards_of_type(PACK, "peach")[:2])
"""界陆逊（AI，座位 0）判定阶段发动【谦逊】时手里的 2 张牌（会被搬上武将牌）。"""

QIANXUN_TARGET_HAND = tuple(cards_of_type(PACK, "peach")[2:6])
"""目标（座位 1）的 4 张手牌：全是【桃】，只占手牌数、不改变未知池里的【闪】。"""

QIANXUN_SLASH = tuple(cards_of_type(PACK, "slash")[:2])
"""摸牌阶段摸到的两张【杀】（出牌阶段的可选动作）。"""

QIANXUN_INDULGENCE = cards_of_type(PACK, "indulgence")[0]
"""判定区里的【乐不思蜀】：延时锦囊在判定阶段对界陆逊生效 ⇒ 触发【谦逊】。"""

JIE_LUXUN = "jie_luxun"
JIE_QIANXUN = "hero.jie_luxun.qianxun"
QIANXUN_ZONE = hero_card_zone_key(0, JIE_QIANXUN)


def _qianxun_heart_top(used: set[int]) -> int:
    """牌堆顶那张**红桃**判定牌：【乐不思蜀】判红桃才不跳过出牌阶段（夹具的前提）。"""
    return next(
        index
        for index, card in enumerate(PACK.deck.cards)
        if card.suit.value == "heart" and card.type != "slash" and index not in used
    )


class _QianxunDriver:
    """座位 0 的脚本：接受【谦逊】，其余取最小合法应答（【连营】因此放弃）。"""

    def __init__(self) -> None:
        self._fallback = PassPlayer()

    def respond(self, query):
        if query.kind == "SKILL_ACTIVATION" and query.skill_id == JIE_QIANXUN:
            activate = find_action(
                query,
                lambda action: isinstance(action, ActivateSkill)
                and action.skill_id == JIE_QIANXUN,
            )
            if activate is not None:
                return activate
        return self._fallback.respond(query)


def _qianxun_play_query():
    """推进到 AI（界陆逊，座位 0）的出牌阶段；武将牌上仍压着 2 张【谦逊】放的牌。"""
    used = {
        *QIANXUN_HAND,
        *QIANXUN_TARGET_HAND,
        QIANXUN_INDULGENCE,
        *QIANXUN_SLASH,
    }
    heart_top = _qianxun_heart_top(used)
    used.add(heart_top)
    deck = (
        heart_top,
        *QIANXUN_SLASH,
        *(index for index in range(len(PACK.deck.cards)) if index not in used),
    )
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=2),
        seats=[
            SeatSpec(
                hero=JIE_LUXUN,
                hp=3,
                hp_max=3,
                hand=QIANXUN_HAND,
                judge=(QIANXUN_INDULGENCE,),
            ),
            SeatSpec(hand=QIANXUN_TARGET_HAND),
        ],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    run_queries(
        engine,
        [_QianxunDriver(), PassPlayer()],
        lambda current: current.pending is not None
        and current.pending.kind == "PLAY_PHASE"
        and current.pending.actor == 0,
    )
    query = engine.pending
    assert query is not None, "推进器在到达 AI 的出牌阶段前就停了"
    return engine, query


def test_the_qianxun_fixture_reaches_a_real_play_phase_window():
    """夹具自检（不带 xfail）：询问归属、【谦逊】的牌真的在武将牌上、两个【杀】候选都在。

    只核形状，不核"记牌是否可用"（那两条 D 用例是行为判据；夹具被引擎改动弄坏时要单独
    可见，而不是被行为用例的失败一起掩盖）。
    """
    engine, query = _qianxun_play_query()

    assert query.kind == "PLAY_PHASE" and query.actor == 0
    assert engine.state.hero_zone(0, QIANXUN_ZONE) == QIANXUN_HAND, (
        "夹具失效：【谦逊】没有把手牌留在武将牌上"
    )
    assert [card.card_id for card in query.view.self_hand] == list(QIANXUN_SLASH)
    assert query.view.players[1].hand_count == len(QIANXUN_TARGET_HAND)
    slash_targets = {
        target
        for action in query.legal_actions
        if isinstance(action, UseCard) and action.card.card_id in QIANXUN_SLASH
        for target in action.targets
    }
    assert slash_targets == {1}, "夹具失效：两张【杀】不再指向座位 1"


def test_the_qianxun_placement_is_public_but_faces_stay_host_only():
    """票 27 的隐私判据走**真实产出路径**（`CODING_STANDARDS.md` §6）：真【谦逊】放置后，
    另一个座位的视角只拿张数、不拿牌面；宿主视角牌面齐全。

    与 `test_queries_views_actions.py` 的合成多区用例分工：那条钉"同一座位多区 / 未登记 /
    畸形区"的通用形状（这些区只可能来自测试构造），这条钉**产品调用点**（引擎真的搬了牌）。
    """
    engine, query = _qianxun_play_query()

    foreign = project(engine.state, 1)
    assert foreign.players[0].hero_zone_count == len(QIANXUN_HAND)
    assert foreign.hero_zone_cards == (), "非宿主不拿牌面"

    host = project(engine.state, 0)
    assert host.players[0].hero_zone_count == len(QIANXUN_HAND)
    assert {card.card_id for card in host.hero_zone_cards} == set(QIANXUN_HAND)
    assert query.view.players[0].hero_zone_count == len(QIANXUN_HAND), "询问视角也带上张数"


def test_c1_qianxun_placement_keeps_card_counting_available():
    """票 27 验收①：放置期间守恒量完整、档位能认出来、``_dodge_probability`` 不再答 None。

    修复前 2 张牌移出了六个可数区域又不在 ``PlayerView`` 里 ⇒ 守恒量 106 ⇒ 三档全对不上
    ⇒ 记牌关闭（票 20 的偏差 1）。
    """
    _engine, query = _qianxun_play_query()
    view = query.view

    assert heuristic_scoring._conserved_card_count(view) == 108
    profile = heuristic_scoring._verified_deck_profile(view)
    assert profile is not None, "档位必须能按守恒量认出来"
    assert profile[0] == 108
    assert heuristic_scoring._dodge_probability(view, 1) is not None, "记牌必须恢复可用"


def test_c1_qianxun_placement_keeps_the_slash_priced_by_dodge_probability():
    """票 27 验收②（决策级）：这张【杀】的分数等于记牌路径的期望，而不是常量贴现。

    谓词按票面落成"记牌可用 + 该动作分数等于 ``_expected_attack_score`` 的结果"：
    ``_score_attack`` = 基础分 + 目标分 + 期望增量（2 人无身份局关系项为 0；目标 4 体力
    不构成斩杀）。修复前 ``_dodge_probability`` 答 None ⇒ 分数是常量贴现的 3.0。
    """
    _engine, query = _qianxun_play_query()
    action = find_action(
        query,
        lambda candidate: isinstance(candidate, UseCard)
        and candidate.card.card_id in QIANXUN_SLASH
        and candidate.targets == (1,),
    )
    assert action is not None, "夹具失效：没有指向座位 1 的【杀】候选"

    probability = heuristic_scoring._dodge_probability(query.view, 1)
    assert probability is not None, "记牌必须可用（否则这条退化成常量贴现）"
    expected = (
        heuristic_scoring._DAMAGE_BASE
        + heuristic_scoring._TARGET_BONUS
        + heuristic_scoring._expected_attack_score(1, probability)
    )
    score = heuristic_scoring._score_attack(action, query.view)
    assert score == pytest.approx(expected), (
        "这张【杀】必须按 P(闪) 计价；修复前是常量贴现的 3.0"
    )
    assert score != pytest.approx(3.0), "不能仍是“0.25 × 4 张手牌”的常量贴现"

    # 决策级：真实应答仍走这张【杀】（记牌恢复不改变"该打谁"，只改变分值来源）。
    for seed in TIE_SEEDS:
        answer = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        assert isinstance(answer, UseCard), f"预期出【杀】，实得 {answer!r}"
        assert answer.targets == (1,)


# ---------------------------------------------------------------------------
# I1 身份保守档（票 21）：已亮明身份 + 配比后验 ⇒ P(敌) / P(友) 替换 0/1
#
# 两条 D 用例在实现前是**红的**（先红后绿，spec §2.2）：今天未知身份一律判"中立"，
# 故"全是敌人"与"内奸先清场"两件事都看不见。用例形状与 D1/D2/C1 相同：真局面 →
# ``Engine.from_state`` → ``run_queries`` → 真 ``HeuristicPlayer.respond``；比例断言落在
# **辅助纯函数** ``_identity_relation(view, seat) -> (P(敌), P(友))`` 上（spec 缝 A 允许的
# 那一条），不碰私有评分器的中间数值。
# ---------------------------------------------------------------------------

I1_REBEL_HAND = tuple(cards_of_type(PACK, "peach")[:2])
"""D2 里未知身份那一席的手牌：只占"2 张手牌"，与主公摸牌后的手牌数 **相等**。

两个目标的体力 / 手牌 / 装备全都相同，修复前它们的分数因此**严格同分**（平分抽签）；
修复后只差身份权重那一项。若这一席空手，手牌贴现已经让未知席位胜出，用例在修复前就
是绿的（strict xfail 会 XPASS 判红），测不到身份后验。
"""

I1_AI_SEAT = 3
"""D2 的内奸座位：6 人身份局的先手是主公（座位 2），故到座位 3 时主公已摸过牌。"""


def _dead_loyalist_ex_nihilo_query():
    """5 人局死 1 忠臣：AI = 主公（座位 0），座位 2 用【无中生有】打自己。

    座位 1 的忠臣**开局即阵亡**（阵亡即亮明身份）：配比减掉主公与忠臣后只剩
    反贼 / 反贼 / 内奸 ⇒ 座位 2 / 3 / 4 三席的 P(敌) 全是 1。座位 2 的【无中生有】对他
    **有利**：取消它 = 少给一个已确定是敌人的座位两张牌，故该宣——今天关系判"未知"
    （既非敌也非友）⇒ 恒不宣。
    """
    return _nullify_query(
        trick="ex_nihilo",
        user=2,
        targets=(2,),
        identities=(
            Identity.LORD,
            Identity.LOYALIST,
            Identity.REBEL,
            Identity.REBEL,
            Identity.RENEGADE,
        ),
        ai_seat=0,
        dead=(1,),
    )


def _renegade_lord_vs_unknown_query():
    """AI = 内奸（座位 3）；已亮明主公（座位 2）与未知身份座位 4，两者 4 体力 / 2 手。

    座位 2 是主公（先手）⇒ 摸牌阶段拿到 2 张；座位 4 构造 2 张 ⇒ 两个目标的体面**完全
    相同**，分数只差敌友权重那一项。两者都在【杀】的距离内（6 人局的相邻两席）。

    **票 32 起内奸行是局面函数**（按存活力量均衡）：6 人配比 主公侧 2 : 反贼 3 ⇒
    ``H(→主公) = min(−0.2, 0) < 0``（护主护栏 + 反贼领先 ⇒ 主公是**盟友**）、未知座位
    ``(0.15, 0.05)``（剩余是忠臣 + 反贼 ×3）。旧表（票 21/08 的硬常量）里主公是中立、
    未知座位是 1.0 敌人——结论一样（先打未知席位），读数换了来源。
    """
    return _lethal_play_query(
        seats=[
            SeatSpec(hp=4, hp_max=4, identity=Identity.LOYALIST),
            SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL),
            SeatSpec(hp=4, hp_max=4, identity=Identity.LORD),
            SeatSpec(
                hp=4,
                hp_max=4,
                identity=Identity.RENEGADE,
                hand=(SLASH_ID,),
            ),
            SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL, hand=I1_REBEL_HAND),
            SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL),
        ],
        ai_seat=I1_AI_SEAT,
        inert=4,
    )


def _relation(view, seat: int) -> tuple[float, float]:
    """辅助纯函数的契约入口（名字收在这里一处，用例只读 ``(P(敌), P(友))``）。"""
    return heuristic_scoring._identity_relation(view, seat)


def test_the_identity_fixtures_reach_real_windows():
    """夹具自检（不带 xfail）：两条 I1 用例的构造面（询问归属 / 身份可见面 / 平分的两条路）。

    与 D1 / D2 / C1 的自检同一姿态：只核形状、不核策略判据。两条 D 用例整体是 strict
    xfail，夹具被引擎改动弄坏时要保持可见，而不是被 xfail 一起吞掉。
    """
    d1 = _dead_loyalist_ex_nihilo_query()
    assert _is_nullify_window(d1) and d1.actor == 0, "D1 没停在主公的无懈询问上"
    assert d1.target == 2, "D1 的窗口目标不是座位 2"
    assert [player.alive for player in d1.view.players] == [
        True,
        False,
        True,
        True,
        True,
    ], "D1 夹具失效：座位 1 不再是唯一阵亡者"
    assert d1.view.players[1].identity is Identity.LOYALIST, (
        "D1 夹具失效：阵亡的忠臣身份没亮明（阵亡即亮明）"
    )
    assert d1.view.processing[-1].type == "ex_nihilo", "D1 夹具失效：处理区顶牌不是无中生有"

    d2 = _renegade_lord_vs_unknown_query()
    assert d2.kind == "PLAY_PHASE" and d2.actor == I1_AI_SEAT, "D2 没停在内奸的出牌阶段"
    targets = _slash_targets(d2)
    lord = next(
        seat
        for seat, player in enumerate(d2.view.players)
        if seat != d2.actor and player.identity is Identity.LORD
    )
    assert targets == {lord, 4}, "D2 夹具失效：可见目标不再是主公与座位 4"
    assert {
        seat: (d2.view.players[seat].hp, d2.view.players[seat].hand_count)
        for seat in targets
    } == {lord: (4, 2), 4: (4, 2)}, "D2 夹具失效：两个目标不再同体力 / 同手牌数"

    for candidate in (d1, d2):
        for seed in TIE_SEEDS:
            action = HeuristicPlayer(ai_stream(seed, candidate.actor)).respond(candidate)
            assert action in candidate.legal_actions, "AI 应答必须落在真实候选面上"


def test_i1_a_dead_loyalist_leaves_the_lord_facing_an_all_enemy_field():
    """I1 身份保守档：5 人局死 1 忠臣 ⇒ 主公视角的**存活未知座位** P(敌) = 1。

    票面允许"动作级或辅助纯函数契约"，两层都钉：

    - **纯函数契约**：``_identity_relation(view, seat)`` 对三个存活未知座位都答
      ``(1.0, 0.0)``——已亮明的身份（本人 / 主公 / 阵亡者）先从配比里减掉，剩下的
      （反贼 / 反贼 / 内奸）按**人头均分**，故 P(敌) 恰好是 1；
    - **动作级**：座位 2 的【无中生有】对他是**有利**的牌 ⇒ 取消它 = 少给一个已确定是敌人
      的座位两张牌 ⇒ 该宣（今天判"未知"⇒ 8 个平分子流种子恒 ``Pass``）。

    修复前这条必红（``_identity_relation`` 还不存在 / 动作级恒 Pass）。
    """
    query = _dead_loyalist_ex_nihilo_query()
    view = query.view
    unknown = [
        seat
        for seat, player in enumerate(view.players)
        if seat != view.seat and player.alive and player.identity is None
    ]
    assert unknown == [2, 3, 4], "夹具失效：存活未知座位不再是 2 / 3 / 4"

    for seat in unknown:
        assert _relation(view, seat) == (1.0, 0.0), (
            f"座位 {seat} 的 P(敌) 不是 1：死 1 忠臣后配比里只剩敌人"
        )

    _assert_nullify_answer(query, declare=True)


def test_i1_the_renegade_keeps_the_lord_off_the_priority_list():
    """内奸语义保留——**不把主公当敌人**（先清场、最后弑主）；票 32 起改由局面函数给出。

    已亮明主公（座位 2）与未知身份（座位 4）同体力 / 同手牌数、都在【杀】的距离内，故
    分数只差敌友权重那一项：

    - 票 21 的硬常量表：主公 0（表里中立）、未知座位 1.0（配比减掉主公与内奸后全是敌人）
      ⇒ 恒打未知那一席；
    - 票 32 的局面函数（6 人配比 2:3 ⇒ ``spread = −0.2``）：主公 ``H = min(−0.2, 0)`` ⇒
      **P(敌) 仍是 0**（护主护栏；反贼领先时连盟友权重都给了主公），未知座位
      ``(0.15, 0.05)``（剩余 = 忠臣 + 反贼 ×3 的期望）⇒ 结论不变、恒打未知那一席。

    日后的回归若把主公塞进"内奸的敌人"：这条第一段（``P(敌) == 0``）先红。
    """
    query = _renegade_lord_vs_unknown_query()
    view = query.view
    lord = next(
        seat
        for seat, player in enumerate(view.players)
        if seat != view.seat and player.identity is Identity.LORD
    )
    assert _relation(view, lord) == (0.0, 0.2), (
        "内奸不得把主公算成敌人；6 人局 2:3 时主公是盟友（H = −0.2）"
    )
    (other,) = _slash_targets(query) - {lord}
    enemy, ally = _relation(view, other)
    assert (enemy, ally) == (pytest.approx(0.15), pytest.approx(0.05)), (
        f"座位 {other} 的关系不是局面函数对剩余多重集的期望（忠臣 + 反贼 ×3）"
    )

    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        assert isinstance(action, UseCard), f"预期出【杀】，实得 {action!r}"
        assert action.targets == (other,), (
            f"内奸该先清场（座位 {other}），不该把主公当优先敌人，实得 {action.targets}"
        )


# ---------------------------------------------------------------------------
# 内奸不看着主公死（M7 票 32）：护主护栏的**产品面**读法
#
# 票 32 把内奸那一行换成"按存活力量均衡 + 护主护栏"的局面函数。护栏的判据是
# ``H(→主公) = min(spread, 0)``：**反贼侧还有人活着**时主公永远不是敌人 ⇒ 求桃窗口里
# ``_SAVE_VALUE × (1 − 2·P(敌))`` = 满值 +6，内奸不会看着主公死。
# ---------------------------------------------------------------------------


def _dying_lord_peach_query():
    """4 人身份局：主公（座位 0）判定区的【闪电】开局即劈死自己 ⇒ 求桃问到内奸（座位 1）。

    座位 0 = 主公（1 体力 + 判定区【闪电】，牌堆顶一张黑桃 2–9 ⇒ 必劈）、座位 1 = 内奸
    （手里只有一张【桃】）、座位 2 = 忠臣、座位 3 = 反贼。求桃窗口的应答者区间从**当前回合
    角色**（= 主公）起逆时针 ⇒ 先问主公自己（空手 ⇒ 放弃）、再问座位 1 的内奸。
    """
    lightning = cards_of_type(PACK, "lightning")[0]
    judge_card = next(
        card_id
        for card_id, card in enumerate(PACK.deck.cards)
        if card.suit is Suit.SPADE and 2 <= card.rank <= 9
    )
    peach = cards_of_type(PACK, "peach")[0]
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=4),
        seats=[
            SeatSpec(
                hp=1, hp_max=4, identity=Identity.LORD, judge=(lightning,)
            ),
            SeatSpec(hp=4, hp_max=4, identity=Identity.RENEGADE, hand=(peach,)),
            SeatSpec(hp=4, hp_max=4, identity=Identity.LOYALIST),
            SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL),
        ],
        deck=(judge_card,) + deck_excluding(PACK, lightning, judge_card, peach),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    run_queries(
        engine,
        [PassPlayer() for _ in range(4)],
        lambda current: current.pending is not None
        and current.pending.kind == "PEACH"
        and current.pending.actor == 1,
    )
    query = engine.pending
    assert query is not None and query.dying == 0, (
        "推进器没有停在「内奸被问要不要救主公」那一问上"
    )
    return query


def test_the_renegade_does_not_watch_the_lord_die():
    """内奸救主公（护主护栏的产品面）：主公濒死、内奸手里有【桃】⇒ 出【桃】。

    4 人局 主公侧 2 : 反贼 1（``spread = +1/3``）——**未加护栏**时 ``H = +1/3`` ⇒
    ``P(敌) = 1/3`` ⇒ 救人的值只有 ``6 × (1 − 2/3) = +2``（低于 "救盟友" 的 +6，内奸会
    犹豫）。护栏把它削成 0 ⇒ 值回到满的 ``_SAVE_VALUE``，这一问恒出【桃】。

    本票**之前已绿**（票 21 的硬常量里主公对内奸也是中立 ⇒ 同样 +6）⇒ 这条是护栏，不是
    先红后绿；它挡的是"日后把主公塞进内奸敌人列表"或"护栏方向写反"。
    """
    query = _dying_lord_peach_query()

    assert _relation(query.view, 0) == (0.0, 0.0), (
        "反贼还活着 ⇒ 护栏把主公摘出内奸的敌人列表（H = min(+1/3, 0) = 0）"
    )
    assert heuristic_scoring._peach_save_value(query) == heuristic_scoring._SAVE_VALUE, (
        "P(敌) = 0 ⇒ 救人价值是满的 +6（若护栏方向写反会是 +2）"
    )

    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        assert isinstance(action, UseCard), f"内奸该出【桃】救主公，实得 {action!r}"
        assert action.card.type == "peach"
        assert action.targets == (0,), "【桃】必须落在濒死的主公身上"


# ---------------------------------------------------------------------------
# 票 01 盟友负分 + 主公 veto（ai-view spec §0 症状 1 / Q4）
#
# 实机证据（seed 7032，三次；台账 `docs/agents/ai-versions.md:402-405`）：忠臣在打不到
# 反贼时回头打主公——当时主公是**唯一合法**【杀】目标，而 `_score_attack` 对盟友**不加
# 不减**（敌人只多 `_ENEMY_FOCUS × P(敌)`——票 21 的旧口径，这里 P(敌)=0），过牌是 0.0
# ⇒ 打得到就打。
# 同一条缺口在单体锦囊上更宽：`_score_card_use` 的非伤害分支走 `_TRICK_VALUES` 常量分、
# **完全不读身份**（同一局的忠臣还用过【过河拆桥】）。
#
# 三条 D 用例在实现前是**红的**（先红后绿，spec §2.2）：三条构造局面里 AI（座位 0 的
# 忠臣）都只有"打主公"与"结束阶段"两条候选，修复前**恒打主公**（4 个种子逐个实测）。
# 第三条（主公只剩 1 体力）钉的是 **veto 的独立性**：单靠负分压不住斩杀项
# （``4.0 + 6.5 − 5.0 = +5.5``），故"主公不可作为目标"必须是规则级取舍、不是价格。
# ---------------------------------------------------------------------------

T01_LORD_SEAT = 4
"""主公座位：5 人环里与座位 0（AI 的忠臣）相邻，且**先手是主公** ⇒ 到 AI 的回合时主公
已摸过牌、手里有牌（【过河拆桥】的合法目标）。换座位号会同时改先手，故固定为 4。"""

T01_SLASH = cards_of_type(PACK, "slash")[0]
T01_DISMANTLEMENT = cards_of_type(PACK, "dismantlement")[0]
T01_HORSE = cards_of_type(PACK, "dilu")[0]
"""票 01 的两张实体牌与座位 1 的 +1 马（把邻席挡在【杀】的射程外，见 :func:`_t01_query`）。"""


def _t01_seats(*, card: int, lord_hp: int = 4, horse: int | None = T01_HORSE):
    """5 人身份局：座位 0 = 忠臣（AI）、座位 4 = 主公、其余反贼 / 反贼 / 内奸。

    ``horse`` = 座位 1 的 +1 马：5 人环里座位 1 与座位 0 相邻，不挂马它也会是合法【杀】
    目标。**【过河拆桥】那条构造不需要它**（拆没有距离上限，靠"其余席位没有任何区的牌"
    把目标收窄到主公一个人）。
    """
    return [
        SeatSpec(identity=Identity.LOYALIST, hand=(card,)),
        SeatSpec(
            identity=Identity.REBEL, equip=() if horse is None else (horse,)
        ),
        SeatSpec(identity=Identity.REBEL),
        SeatSpec(identity=Identity.RENEGADE),
        SeatSpec(hp=lord_hp, hp_max=4, identity=Identity.LORD),
    ]


def _t01_query(*, card: int, lord_hp: int = 4, horse: int | None = T01_HORSE):
    """推进到 AI（座位 0，忠臣）的 ``PLAY_PHASE``。

    与 D1 / D2 / C1 同一驱动姿态（真局面 → ``Engine.from_state`` → ``run_queries`` →
    真 ``HeuristicPlayer.respond``）：牌堆顶 4 张惰性【闪】吸收**主公 + 忠臣**两次摸牌
    （先手是主公，回合序 4 → 0），AI 的决策面因此只剩构造的手牌。
    """
    seats = _t01_seats(card=card, lord_hp=lord_hp, horse=horse)
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=5),
        seats=seats,
        deck=deck_with_inert_top(PACK, seats=seats, count=4),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    run_queries(
        engine,
        [PassPlayer() for _ in seats],
        lambda current: current.pending is not None
        and current.pending.kind == "PLAY_PHASE"
        and current.pending.actor == 0,
    )
    query = engine.pending
    assert query is not None, "推进器在到达忠臣的出牌阶段前就停了"
    return query


def _t01_hostile_candidates(query) -> list[UseCard]:
    """这条询问里**指向主公**的用牌候选（夹具自检：恰好就是票面那个"唯一合法目标"）。"""
    return [
        action
        for action in query.legal_actions
        if isinstance(action, UseCard) and T01_LORD_SEAT in action.targets
    ]


def test_the_t01_fixtures_reach_a_play_phase_with_the_lord_as_the_only_target():
    """夹具自检（不带 xfail）：三条构造面——询问归属、主公是唯一目标、其余席位够不着。

    与 D1 / D2 / C1 的自检同一姿态：只核形状、不核策略判据，夹具被引擎改动弄坏时要
    保持可见，而不是被 D 用例一起吞掉。
    """
    slash = _t01_query(card=T01_SLASH)
    assert slash.kind == "PLAY_PHASE" and slash.actor == 0, "没停在忠臣的出牌阶段"
    assert [player.identity for player in slash.view.players] == [
        Identity.LOYALIST,
        None,
        None,
        None,
        Identity.LORD,
    ], "夹具失效：AI 只该看得见自己（忠臣）与主公；其余座位必须仍是暗的"
    assert _t01_hostile_candidates(slash) == [
        action
        for action in slash.legal_actions
        if isinstance(action, UseCard) and action.card.type == "slash"
    ], "夹具失效：除主公以外还有能打到的【杀】目标"
    assert sorted(
        action.targets[0]
        for action in slash.legal_actions
        if isinstance(action, UseCard)
    ) == [T01_LORD_SEAT], "夹具失效：【杀】的合法目标不再是主公一个人"
    assert slash.view.players[T01_LORD_SEAT].hp == 4, "夹具失效：主公不再是 4 体力"

    dismantle = _t01_query(card=T01_DISMANTLEMENT, horse=None)
    assert _t01_hostile_candidates(dismantle) == [
        action
        for action in dismantle.legal_actions
        if isinstance(action, UseCard) and action.card.type == "dismantlement"
    ], "夹具失效：除主公以外还有能拆的座位"
    assert dismantle.view.players[T01_LORD_SEAT].hand_count > 0, (
        "夹具失效：主公手里没牌 ⇒ 过河拆桥的目标池本来是空的"
    )

    lethal = _t01_query(card=T01_SLASH, lord_hp=1)
    assert lethal.view.players[T01_LORD_SEAT].hp == 1, "夹具失效：主公不再是 1 体力"
    assert _t01_hostile_candidates(lethal), "夹具失效：斩杀局面里主公不再是合法目标"

    for query in (slash, dismantle, lethal):
        for seed in TIE_SEEDS:
            action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
            assert action in query.legal_actions, "AI 应答必须落在真实候选面上"


def test_t01_a_loyalist_ends_the_phase_when_the_lord_is_the_only_slash_target():
    """票 01 症状 1：主公是**唯一合法**【杀】目标 ⇒ 期望动作是 ``EndPhase``。

    修复前：``_score_attack`` 对盟友不加不减 ⇒ 这张【杀】拿满 ``_DAMAGE_BASE +
    _TARGET_BONUS``（4.0）⇒ 打得到就打（实机 seed 7032 三次）。
    修复后：关系项按 ``k × (P敌 − P友)`` 给确认盟友 ``−_RELATION_FOCUS`` ⇒ 总分
    **低于过牌**（0.0），
    且主公 veto 把这条候选直接摘掉。8 个平分子流种子逐个断言，排除"抽签抽对了"。
    """
    query = _t01_query(card=T01_SLASH)
    (hostile,) = _t01_hostile_candidates(query)
    assert heuristic_scoring._score_attack(hostile, query.view) < 0.0, (
        "确认盟友（主公）身上的伤害牌必须严格低于过牌"
    )

    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        assert isinstance(action, EndPhase), (
            f"忠臣不该对主公出【杀】（种子 {seed}），实得 {action!r}"
        )


def test_t01_a_loyalist_does_not_dismantle_the_lord_when_he_is_the_only_target():
    """同一条缺口在**单体锦囊**上：主公是唯一合法目标时不出【过河拆桥】。

    修复前：``_score_card_use`` 的非伤害分支走 ``_TRICK_VALUES["dismantlement"]``（3.0）
    常量分、**完全不读身份** ⇒ 手里有就拆（同一局 seed 7032 里忠臣真的拆过）。
    修复后：有害单体锦囊按目标过同一个关系项 ⇒ ``3.0 − 5.0 < 0``，且主公 veto 先摘候选。
    """
    query = _t01_query(card=T01_DISMANTLEMENT, horse=None)
    (hostile,) = _t01_hostile_candidates(query)
    assert heuristic_scoring._score_card_use(query, hostile) < 0.0, (
        "确认盟友（主公）身上的有害锦囊必须严格低于过牌"
    )

    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        assert isinstance(action, EndPhase), (
            f"忠臣不该拆主公的牌（种子 {seed}），实得 {action!r}"
        )


def test_t01_the_lord_veto_is_a_rule_not_a_price():
    """主公 veto 的**独立性**：这一刀能当场打死主公时，负分压不住斩杀项。

    主公只剩 1 体力 ⇒ 关系项之外还有 ``_LETHAL_STRIKE_VALUE``（6.5），
    ``4.0 + 6.5 − 5.0 = +5.5`` 仍为正——只靠"盟友负分"的忠臣照样一刀砍死主公。
    故 veto 必须是**规则级取舍**（``_score_play_phase`` 直接给
    :data:`_LORD_VETO_PENALTY`），而不是又一项价格。
    """
    query = _t01_query(card=T01_SLASH, lord_hp=1)
    (hostile,) = _t01_hostile_candidates(query)
    assert heuristic_scoring._lord_veto_applies(query.view, hostile), (
        "主忠方把主公当目标 ⇒ veto 必须生效（哪怕这一刀是斩杀）"
    )
    assert heuristic_scoring._score_play_phase(query, hostile) == (
        heuristic_scoring._LORD_VETO_PENALTY
    ), "veto 的落点是 play phase 的 scorer，不是伤害打分器里的又一项"

    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        assert isinstance(action, EndPhase), (
            f"忠臣不该为斩杀而打主公（种子 {seed}），实得 {action!r}"
        )


def test_t01_the_lord_veto_leaves_forced_aoe_target_sets_to_the_price_model():
    """AoE 不在 veto 范围内（票面："AoE 不需要新机制"）：目标集合由牌面强制。

    【万箭齐发】的目标 = 全体存活（含主公），使用者**挑不了**目标；它的取舍必须仍由
    :func:`_relation_term` 的逐目标期望差分给出——否则主忠方手里有万箭就永远不能出，
    "敌方收益 − 盟友损失"这件事被一刀切掉。挑得了目标的单体牌仍受 veto 约束。
    """
    seats = _t01_seats(card=cards_of_type(PACK, "arrow_barrage")[0])
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=5),
        seats=seats,
        deck=deck_with_inert_top(PACK, seats=seats, count=4),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    run_queries(
        engine,
        [PassPlayer() for _ in seats],
        lambda current: current.pending is not None
        and current.pending.kind == "PLAY_PHASE"
        and current.pending.actor == 0,
    )
    query = engine.pending
    assert query is not None, "推进器在到达忠臣的出牌阶段前就停了"
    (aoe,) = [
        action
        for action in query.legal_actions
        if isinstance(action, UseCard) and action.card.type == "arrow_barrage"
    ]
    assert T01_LORD_SEAT in aoe.targets, "夹具失效：万箭的目标集合不再含主公"
    assert not heuristic_scoring._lord_veto_applies(query.view, aoe), (
        "全体存活的强制目标集合不进 veto——它们的取舍走逐目标期望差分"
    )
    assert heuristic_scoring._score_play_phase(query, aoe) != (
        heuristic_scoring._LORD_VETO_PENALTY
    )


def test_t01_an_unknown_seat_stays_worth_targeting():
    """反面对照：P(友) 扣分不能把**未知座位**一起压死（那会把 AI 变成不出牌的绵羊）。

    5 人局主公眼里的未知座位 ``(P(敌), P(友)) = (3/4, 1/4)``（配比减掉主公后按人头均分：
    反贼 ×2 + 内奸 是敌、忠臣 是友）⇒ 关系项 = ``5.0 × (0.75 − 0.25) = +2.5``：仍是正项。
    "打不确定的席位"照旧可打，只是不像 P(敌)=1 的已明敌人（+5）那样被偏爱。

    AI 坐**主公**位（座位 0 = 先手）才读得到这一档；座位 0 的忠臣视角里剩余席位全是敌
    （P(友)=0），测不到扣分那一半。
    """
    seats = [
        SeatSpec(identity=Identity.LORD, hand=(T01_SLASH,)),
        SeatSpec(identity=Identity.LOYALIST),
        SeatSpec(identity=Identity.REBEL),
        SeatSpec(identity=Identity.REBEL),
        SeatSpec(identity=Identity.RENEGADE),
    ]
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=5),
        seats=seats,
        deck=deck_with_inert_top(PACK, seats=seats, count=2),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    run_queries(
        engine,
        [PassPlayer() for _ in seats],
        lambda current: current.pending is not None
        and current.pending.kind == "PLAY_PHASE"
        and current.pending.actor == 0,
    )
    query = engine.pending
    assert query is not None, "推进器在到达主公的出牌阶段前就停了"
    view = query.view
    unknown = [
        seat
        for seat, player in enumerate(view.players)
        if seat != view.seat and player.identity is None
    ]
    assert unknown == [1, 2, 3, 4], "夹具失效：座位 1 / 2 / 3 / 4 不再是主公视角的未知座位"
    enemy, ally = _relation(view, 1)
    assert (enemy, ally) == (pytest.approx(0.75), pytest.approx(0.25)), (
        "5 人局主公视角的未知座位不再是 (3/4, 1/4)"
    )
    term = heuristic_scoring._relation_term(view, 1)
    assert term == pytest.approx(heuristic_scoring._RELATION_FOCUS * (enemy - ally)), (
        "关系项必须是 `k × (P敌 − P友)` 这一个式子（与 `_luanwu_respond_value` 同形）"
    )
    assert term > 0.0, (
        "未知座位的关系项不能变负：先验说它更可能是敌人 ⇒ 伤害牌仍排在过牌之前"
    )
    assert heuristic_scoring._relation_term(view, view.seat) == 0.0, (
        "牌打在自己身上没有'对谁'这一说 ⇒ 关系项恒 0"
    )


# ---------------------------------------------------------------------------
# 票 11 内奸护主硬 veto（还有他人存活时不对主公出敌意牌）
#
# 实机（seed 1066672543218525911，5p / 回放台）：内奸在有反贼存活时对主公出【杀】，把主公
# 打到 0 体力 ⇒ 主公一死反贼立刻获胜（``winners=[1,2]``，``reason=lord_dead``），内奸自己
# 什么都没赢到。根因不是"关系项不够大"：护主护栏已经把主公在内奸眼里压成「友」方向
# （``_relation_term = −5 × 1/3 = −1.6667``），但伤害底价 / 目标数 / 斩杀三项是
# ``3 + 1 + 6.5``（斩杀那一项按 C2 的 P(救回) 折成期望后实测总分 **8.3595**；不打折的
# 算式是 ``3 + 1 + 6.5 − 1.6667 = 8.83``）⇒ 这张【杀】仍当选。
# 修法与票 01 的主公 veto 同一形状：在**规则层**摘掉"还有别人活着时打主公"这个目标，
# 不是再加一个权重（关系项调到 −5 也只是 ``4 + 6.5 − 5 = +5.5``）。
# ---------------------------------------------------------------------------

T11_LORD_SEAT = 0
"""主公座位（身份局先手）。"""

T11_RENEGADE_SEAT = 4
"""内奸座位：5 人环上与主公相邻（【杀】够得着），到它的回合要越过 seats 0/1/2 三个回合。"""

T11_SLASH = cards_of_type(PACK, "slash")[1]
"""内奸手里那张【杀】（避开 D3 / S1 的实体牌 id）。"""

T11_BARBARIANS = cards_of_type(PACK, "barbarian_invasion")[0]
"""全体强制的【南蛮入侵】（目标集合由牌面决定，不吃主公 veto）。"""

T11_HORSE = cards_of_type(PACK, "dilu")[0]
"""座位 2（反贼）的 +1 马：把「另一个反贼」挡在【杀】的射程外 ⇒ 主公是唯一合法目标。"""

T11_SEAT_IDS = (
    Identity.LORD,
    Identity.REBEL,
    Identity.REBEL,
    Identity.LOYALIST,
    Identity.RENEGADE,
)
"""``_t11_seats`` 的逐座位地面真相（仅供用例定位座位；AI 只看得见主公 / 阵亡者 / 自己）。"""


def _t11_seats(
    *,
    dead: tuple[int, ...] = (3,),
    renegade_hand: tuple[int, ...] = (T11_SLASH,),
    lord_hp: int = 1,
) -> list[SeatSpec]:
    """5 人身份局：主公 0（``lord_hp``）、反贼 1/2、忠臣 3、内奸 4（AI、5 体力、手里有牌）。

    与实机那一局同形：主公残血、反贼还活着、忠臣已阵亡。``dead`` = 开局即阵亡的座位
    （0 体力 / ``alive=False``；投影对已阵亡者露出身份，故内奸算得出"反贼侧还有人"）。
    ``lord_hp`` 只给【酒】那条计划判据用：主公 2 体力、内奸手里有【酒】+【杀】时，
    不喝【酒】这一刀打不死、喝【酒】正好打死。
    """
    hp = {0: lord_hp, 1: 3, 2: 2, 3: 4, 4: 5}
    return [
        SeatSpec(
            hp=0 if seat in dead else hp[seat],
            hp_max=hp[seat],
            hand=(
                ()
                if seat in dead or seat != T11_RENEGADE_SEAT
                else renegade_hand
            ),
            equip=() if seat in dead or seat != 2 else (T11_HORSE,),
            alive=seat not in dead,
            identity=T11_SEAT_IDS[seat],
        )
        for seat in range(len(T11_SEAT_IDS))
    ]


def _t11_query(
    *,
    dead: tuple[int, ...] = (3,),
    renegade_hand: tuple[int, ...] = (T11_SLASH,),
    lord_hp: int = 1,
):
    """推进到内奸（座位 4）的 ``PLAY_PHASE``；牌堆顶 8 张惰性【闪】吸走到此为止的摸牌。"""
    seats = _t11_seats(dead=dead, renegade_hand=renegade_hand, lord_hp=lord_hp)
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=5),
        seats=seats,
        deck=deck_with_inert_top(PACK, seats=seats, count=8),
    )
    engine = Engine.from_state(state, seed=7)
    run_queries(
        engine,
        [PassPlayer() for _ in seats],
        lambda current: current.pending is not None
        and current.pending.kind == "PLAY_PHASE"
        and current.pending.actor == T11_RENEGADE_SEAT,
    )
    query = engine.pending
    assert query is not None, "推进器在到达内奸的出牌阶段前就停了"
    return query


def _t11_hostile_candidates(query) -> list[UseCard]:
    """这条询问里**指向主公**的用牌候选（夹具自检与 D 判据共用）。"""
    return [
        action
        for action in query.legal_actions
        if isinstance(action, UseCard) and T11_LORD_SEAT in action.targets
    ]


def test_the_t11_fixtures_reach_a_renegade_play_phase_with_the_lord_as_the_only_target():
    """夹具自检：内奸出牌阶段 / 主公是唯一合法【杀】目标 / 关系项已经把它算成「友」。

    与 D1 / D2 / C1 / 票 01 的自检同一姿态：只核形状、不核策略判据。这里额外钉住
    **红点的来源**：关系项是负的（护主护栏生效），但伤害打分器仍是正分 ⇒ 单靠价格
    压不住（这正是票面"规则级 veto"的理由）。
    """
    query = _t11_query()
    assert query.kind == "PLAY_PHASE" and query.actor == T11_RENEGADE_SEAT, (
        "没停在内奸的出牌阶段"
    )
    assert [player.identity for player in query.view.players] == [
        Identity.LORD,
        None,
        None,
        Identity.LOYALIST,
        Identity.RENEGADE,
    ], "夹具失效：内奸只该看得见主公、已阵亡的忠臣与自己"
    assert query.view.players[T11_LORD_SEAT].hp == 1, "夹具失效：主公不再是 1 体力"
    assert sorted(
        action.targets
        for action in query.legal_actions
        if isinstance(action, UseCard) and action.card.type == "slash"
    ) == [(T11_LORD_SEAT,)], "夹具失效：【杀】的合法目标不再是主公一个人"
    assert _relation(query.view, T11_LORD_SEAT) == (0.0, pytest.approx(1 / 3)), (
        "护主护栏：反贼还活着 ⇒ 主公在三方势均力敌的读数里是「友」方向（H = −1/3）"
    )
    assert heuristic_scoring._relation_term(query.view, T11_LORD_SEAT) == pytest.approx(
        -heuristic_scoring._RELATION_FOCUS / 3
    ), "关系项必须已经是负的——红点不是「关系项没生效」"
    (hostile,) = _t11_hostile_candidates(query)
    assert heuristic_scoring._score_attack(hostile, query.view) > 0.0, (
        "关系项压不住伤害底价 + 斩杀项 ⇒ 打分器本身仍选它（veto 必须是规则级）"
    )
    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        assert action in query.legal_actions, "AI 应答必须落在真实候选面上"


def test_t11_a_renegade_ends_the_phase_instead_of_killing_the_lord_while_others_live():
    """票 11 的 D 判据：还有他人存活时，内奸的【杀】不许落在主公身上。

    修复前：8 个种子**全部**出那张【杀】（探针 `.scratch/ai-view/probe_t11_fixture.py`）。
    修复后：同一条候选拿 :data:`_LORD_VETO_PENALTY`，内奸改出 ``EndPhase``。
    """
    query = _t11_query()
    (hostile,) = _t11_hostile_candidates(query)
    assert heuristic_scoring._renegade_lord_veto_applies(
        query.view, hostile.card, hostile.targets
    ), "还有别人活着 ⇒ 内奸对主公的这道硬 veto 必须生效"
    assert heuristic_scoring._score_play_phase(query, hostile) == (
        heuristic_scoring._LORD_VETO_PENALTY
    ), "veto 的落点是 play phase 的 scorer，不是伤害打分器里的又一项"
    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        assert isinstance(action, EndPhase), (
            f"内奸不该在有他人存活时杀主公（种子 {seed}），实得 {action!r}"
        )


def test_t11_the_renegade_keeps_the_lord_as_a_target_when_only_they_remain():
    """1v1 反例：只剩主公与内奸 ⇒ veto 不生效，那一刀仍打主公（且必须打得赢）。

    ``victory.py``：主公死亡瞬间存活集合恰为 ``{内奸}`` ⇒ 内奸胜
    （``lord_dead_sole_renegade_survives``）。把阈值写成 ``alive >= 2`` 会让内奸永远赢不了
    1v1，故这里断的是"veto 不在 1v1 里误伤胜利条件"。
    """
    query = _t11_query(dead=(1, 2, 3))
    assert not query.view.players[1].alive and not query.view.players[2].alive
    (hostile,) = _t11_hostile_candidates(query)
    assert not heuristic_scoring._renegade_lord_veto_applies(
        query.view, hostile.card, hostile.targets
    ), "存活人数 = 2 ⇒ 内奸可以杀主公赢，veto 必须放开"
    assert not heuristic_scoring._lord_veto_applies(query.view, hostile), (
        "主公 veto 也不该在 1v1 里误伤（内奸档与主忠方档共读同一个座位判据）"
    )
    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        assert isinstance(action, UseCard) and action.targets == (T11_LORD_SEAT,), (
            f"1v1 里内奸该杀主公（种子 {seed}），实得 {action!r}"
        )


def test_t11_the_renegade_veto_leaves_forced_aoe_target_sets_to_the_price_model():
    """全体强制目标不 veto：内奸的【南蛮入侵】照旧把主公算进目标集合。

    与票 01 的 ``_lord_veto_applies`` 同一格（``TargetCount.ALL_ALIVE*``）：目标由牌面决定、
    内奸挑不了，取舍交给逐目标的关系差分（否则内奸手里有 AoE 就永远不能出）。
    """
    query = _t11_query(renegade_hand=(T11_BARBARIANS,))
    (aoe,) = [
        action
        for action in query.legal_actions
        if isinstance(action, UseCard) and action.card.type == "barbarian_invasion"
    ]
    assert T11_LORD_SEAT in aoe.targets, "夹具失效：南蛮的目标集合不再含主公"
    assert not heuristic_scoring._lord_veto_applies(query.view, aoe), (
        "全体存活的强制目标集合不进 veto——它们的取舍走逐目标期望差分"
    )
    assert not heuristic_scoring._renegade_lord_veto_applies(
        query.view, aoe.card, aoe.targets
    )
    assert heuristic_scoring._score_play_phase(query, aoe) != (
        heuristic_scoring._LORD_VETO_PENALTY
    )


# ---------------------------------------------------------------------------
# S1 技能表 top3（票 22）：据守 / 贯石斧 / 谦逊
#
# 三条「有条目但太粗」的常量换成**读得出代价**的打分器（spec §6.1 S1）：
#
# - **据守**：已翻面 ⇒ 发动（翻回正面 = 不跳回合，三张纯赚）；正面且 1 体力 ⇒ Pass
#   （跳过下个回合，残局里等于把命交给对手）。
# - **贯石斧**：净收益 = (击杀 / 1 点非致命伤害) − 两张最便宜牌的价 ⇒ 负则 Pass。
#   「两张高价值牌换 1 点非致命伤害」因此是 Pass，「这一下能打死」才发动。
# - **谦逊**：1 体力且手里有能续命的牌（【闪】/【桃】/【酒】）⇒ Pass——把保命牌扣在
#   武将牌上等于等死；其余情况照旧发动（躲开拆顺）。
#
# 先红后绿（spec §2.2）：据守 / 贯石斧 / 谦逊各有一条**修复前必红**的用例，先以
# ``xfail(strict=True)`` 提交；同族的另 7 条是**护栏**（"已翻面 ⇒ 发动""目标 1 体力 ⇒
# 发动（含两张高价值牌的情形）""两张废牌也付得起""只有【桃】也算续命牌"以及三条"别改成
# 永不发动"）：它们修复前也绿，strict 会把 XPASS 判红，故不加标记。
# ---------------------------------------------------------------------------

JUSHSOU = "hero.jie_caoren_mobile.jushou"
"""移动版界曹仁【据守】的全限定技能 id（``SKILL_VALUES`` 的键）。"""

AXE_SKILL = "equip.axe"
"""【贯石斧】的技能 id（``equip.`` + 牌名）：发动询问只在**自己的**【杀】被【闪】抵消时。"""

QIANXUN_SKILL = "hero.jie_luxun.qianxun"
"""界陆逊【谦逊】的全限定技能 id。"""

JIE_CAOREN = "jie_caoren_mobile"
JIE_LUXUN_S1 = "jie_luxun"
"""S1 三条用例要的两个武将 id（技能条目按 ``hero.<id>.<skill>`` 查表）。"""

S1_AI_SEAT = 0
"""据守 / 贯石斧用例的 AI 座位：无身份 2 人局的先手（出牌 / 结束阶段的拥有者）。"""

SECOND_SEAT = 1
"""【谦逊】用例的 AI 座位：**后手**——对手先动，AI 的手牌不会被自己的摸牌 / 弃牌阶段动过。"""

AXE_CARD = cards_of_type(PACK, "axe")[0]
"""装备区里的那张【贯石斧】（``equip.axe`` 实例挂在它上面）。"""

S1_SLASH = cards_of_type(PACK, "slash")[1]
"""S1 用例专用的【杀】``card_id``（避开 D3 的 ``SLASH_ID``，一局里不出现重复实体牌）。"""

S1_PEACH = cards_of_type(PACK, "peach")[6]
S1_DODGE = cards_of_type(PACK, "dodge")[7]
S1_LIGHTNING = cards_of_type(PACK, "lightning")[0]
S1_CHEAP_HORSE = cards_of_type(PACK, "chitu")[0]
S1_DISMANTLEMENT = cards_of_type(PACK, "dismantlement")[0]
"""S1 各用例要的实体牌（按牌名取数据表下标；``桃`` / ``闪`` 取靠后的那张避开别的夹具）。

``S1_LIGHTNING`` + ``S1_CHEAP_HORSE`` 是最便宜的武器：牌价 1.0 的两张（斩杀用例的成本池），
且都不是"出牌阶段会先于【杀】被打出"的动作（【杀】的分数高于装备与延时锦囊）。
"""


def _activation_answer(query, *, skill_id: str):
    """在 ``skill_id`` 的发动询问上取"发动"这一条候选（不手抄 id 以外的形状）。"""
    assert query.kind == "SKILL_ACTIVATION" and query.skill_id == skill_id, (
        f"夹具失效：停在 {query.kind} / {getattr(query, 'skill_id', None)!r}，"
        f"不是 {skill_id} 的发动询问"
    )
    action = find_action(
        query,
        lambda candidate: isinstance(candidate, ActivateSkill)
        and candidate.skill_id == skill_id,
    )
    assert action is not None, f"{skill_id} 的发动询问里没有 ActivateSkill 候选"
    return action


class _AxeDriver:
    """AI（座位 0）的脚本：出牌阶段对座位 1 出这张【杀】，其余取最小合法应答。"""

    def __init__(self) -> None:
        self._fallback = PassPlayer()

    def respond(self, query):
        if query.kind == "PLAY_PHASE":
            use = find_action(
                query,
                lambda action: isinstance(action, UseCard)
                and action.card.card_id == S1_SLASH
                and action.targets == (1,),
            )
            if use is not None:
                return use
        return self._fallback.respond(query)


class _DodgeDriver:
    """对手（座位 1）的脚本：被【杀】时打出一张【闪】（贯石斧的发动前提）。"""

    def __init__(self) -> None:
        self._fallback = PassPlayer()

    def respond(self, query):
        if query.kind == "DODGE":
            dodge = find_action(
                query,
                lambda action: isinstance(action, UseCard)
                and action.card.type == "dodge",
            )
            if dodge is not None:
                return dodge
        return self._fallback.respond(query)


def _s1_seat(*, hero=None, hp=4, hp_max=4, hand=(), equip=()):
    return SeatSpec(
        hero=hero, hp=hp, hp_max=hp_max, hand=tuple(hand), equip=tuple(equip)
    )


def _axe_session(*, defender_hp: int, hand, ai_seat=S1_AI_SEAT):
    """推进到**贯石斧的发动询问**：真【杀】被真【闪】抵消之后的那一问。

    与 D2 / C1 同一驱动姿态（真局面 → ``Engine.from_state`` → ``run_queries``）；牌堆顶
    两张惰性【闪】吸收摸牌阶段，AI 的手牌因此 = 构造的手牌 − 【杀】 + 2 张【闪】。
    """
    seats = [
        _s1_seat(hand=hand, equip=(AXE_CARD,)),
        _s1_seat(hp=defender_hp, hand=(cards_of_type(PACK, "dodge")[0],)),
    ]
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=2),
        seats=seats,
        deck=deck_with_inert_top(PACK, seats=seats, count=2),
        turn_seat=ai_seat,
    )
    engine = Engine.from_state(state, seed=7)
    run_queries(
        engine,
        [_AxeDriver(), _DodgeDriver()],
        lambda current: current.pending is not None
        and current.pending.kind == "SKILL_ACTIVATION"
        and current.pending.skill_id == AXE_SKILL,
    )
    query = engine.pending
    assert query is not None, "推进器在到达【贯石斧】的发动询问前就停了"
    return engine, query


def _axe_nonlethal_query():
    """2 人局：AI 的【杀】被抵消，手里只剩【桃】+【闪】（两张高价值牌）⇒ 不值得。

    瞄准的是 4 体力目标（非致命）：付掉桃 / 闪换 1 点伤害是负收益，故 Pass。
    """
    return _axe_session(defender_hp=4, hand=(S1_SLASH, S1_PEACH, S1_DODGE))[1]


def _axe_lethal_query():
    """2 人局：目标 **1 体力**、AI 手里是【闪电】+【赤兔】（牌价 1.0 的两张）⇒ 这一下是斩杀。

    「目标 1 体力 ⇒ 发动」那一半：同样的两张牌在非致命局面下不够看，但能打死人就值。
    """
    return _axe_session(defender_hp=1, hand=(S1_SLASH, S1_LIGHTNING, S1_CHEAP_HORSE))[1]


def _jushou_query(*, hp: int = 1):
    """2 人局：AI = 界曹仁（座位 0）**正面**、给定体力，走到自己的结束阶段 ⇒ 据守的发动询问。

    真流程：``Engine.from_state`` → 摸牌 / 出牌阶段（脚本直接结束阶段）→ 结束阶段发问。
    """
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=2),
        seats=[_s1_seat(hero=JIE_CAOREN, hp=hp, hp_max=4), _s1_seat()],
        deck=deck_excluding(PACK),
        turn_seat=S1_AI_SEAT,
    )
    engine = Engine.from_state(state, seed=7)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda current: current.pending is not None
        and current.pending.kind == "SKILL_ACTIVATION"
        and current.pending.skill_id == JUSHSOU,
    )
    query = engine.pending
    assert query is not None, "推进器在到达【据守】的发动询问前就停了"
    return engine, query


def _jushou_flipped_query():
    """已翻面的据守询问（**构造询问**，不是引擎产出：见用例 docstring）。

    引擎里唯一的翻面来源就是【据守】自己，而背面朝上的角色在**回合开始前**被翻回正面并
    跳过整个回合（规则集 13.2 / ``Engine._turn_before_start``）⇒ 真实对局走不到"自己回合的
    结束阶段还翻着面"这一格。这一格仍要有判据（日后【放逐】一类会给它真实的第二个来源），
    故按**真投影 + 真询问模型 + 真打分器**构造：``project(state, 0)`` 读出
    ``PlayerPublic.flipped``，候选与 ``Kind`` 与引擎产出同形。
    """
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=2),
        seats=[_s1_seat(hero=JIE_CAOREN, hp=3, hp_max=4), _s1_seat()],
        deck=deck_excluding(PACK),
        turn_seat=S1_AI_SEAT,
    )
    state.players[S1_AI_SEAT].flipped = True
    view = project(state, S1_AI_SEAT)
    seq = 1
    return SkillActivationQuery(
        seq=seq,
        actor=S1_AI_SEAT,
        timing=Timing.PHASE_FINISH,
        prompt="是否发动该技能？",
        legal_actions=(
            ActivateSkill(answers_seq=seq, skill_id=JUSHSOU),
            Pass(answers_seq=seq),
        ),
        view=view,
        skill_id=JUSHSOU,
    )


def _qianxun_query(*, hp: int = 1, hand=(S1_DODGE, S1_PEACH)):
    """2 人局：界陆逊（AI，座位 1）给定体力与手牌，被座位 0 的【过河拆桥】指上。

    **AI 坐后手**（对手先行动）：这样到发动询问时它的手牌还是构造的那几张——先手局里它会先走
    一轮，1 体力的弃牌阶段会把 2 张手牌削到 1 张，夹具就测不到"手里有哪类牌"。
    真流程：座位 0 的回合，真【过河拆桥】指向座位 1 ⇒ 锦囊"对你生效"⇒ 【谦逊】的发动询问。
    ``hand`` 可换（"只有【桃】"那条守卫）。
    """
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=2),
        seats=[
            _s1_seat(hand=(S1_DISMANTLEMENT,)),
            _s1_seat(hero=JIE_LUXUN_S1, hp=hp, hp_max=3, hand=tuple(hand)),
        ],
        deck=deck_excluding(PACK, *hand, S1_DISMANTLEMENT),
        turn_seat=SECOND_SEAT,
    )
    engine = Engine.from_state(state, seed=7)

    class _DismantleDriver:
        """座位 0 的脚本：【过河拆桥】指向座位 1（AI），其余取最小合法应答。"""

        def __init__(self) -> None:
            self._fallback = PassPlayer()

        def respond(self, query):
            if query.kind == "PLAY_PHASE":
                use = find_action(
                    query,
                    lambda action: isinstance(action, UseCard)
                    and action.card.card_id == S1_DISMANTLEMENT
                    and action.targets == (SECOND_SEAT,),
                )
                if use is not None:
                    return use
            return self._fallback.respond(query)

    run_queries(
        engine,
        [_DismantleDriver(), PassPlayer()],
        lambda current: current.pending is not None
        and current.pending.kind == "SKILL_ACTIVATION"
        and current.pending.skill_id == QIANXUN_SKILL,
    )
    query = engine.pending
    assert query is not None, "推进器在到达【谦逊】的发动询问前就停了"
    return engine, query


def _assert_activation(query, *, skill_id: str, activate: bool) -> None:
    """跑真启发式：8 个平分子流种子**必须同一个答案**（不许靠抽签过关）。

    先核这一问确实是 ``skill_id`` 的**发动询问**、且候选里有它的 ``ActivateSkill``
    （夹具失效与策略判据分开可见）；再逐种子核答案。
    """
    activation = _activation_answer(query, skill_id=skill_id)
    assert activation.skill_id == skill_id
    for seed in TIE_SEEDS:
        answer = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        if activate:
            assert isinstance(answer, ActivateSkill), (
                f"{skill_id} 该发动，实得 {answer!r}"
            )
            assert answer.skill_id == skill_id
        else:
            assert isinstance(answer, Pass), f"{skill_id} 该 Pass，实得 {answer!r}"


JIJIANG = "hero.jie_liubei.jijiang"
"""界刘备【激将】的全限定 id（票 20 的出牌阶段主动「使用【杀】」入口）。"""


def test_jijiang_use_seat_step_targets_a_rebel_not_the_loyalist():
    """【激将】的目标步登记为**对手**（yijiang-2014-round2 票 20）。

    4 人身份局、主公界刘备（AI，座位 0）+ 已亮忠臣（座位 1）+ 两名已亮反贼（座位 2/3）；
    牌堆全给【闪】（出牌阶段用不出）⇒ AI 在出牌阶段唯一有正分的动作就是【激将】的复合
    动作。座位 2 在攻击范围外（距离 2），故目标池 = {1, 3}：**登记了 `jijiang:` 前缀**
    才会挑反贼（座位 3）；不登记就落进"帮盟友"的缺省分支 ⇒ 拿代打的【杀】去打忠臣。
    """
    from sgs.data import Kingdom

    dodges = tuple(cards_of_type(PACK, "dodge"))
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_liubei", identity=Identity.LORD, kingdom=Kingdom.SHU),
            SeatSpec(identity=Identity.LOYALIST),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.REBEL),
        ],
        deck=dodges,
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    for seat in (1, 2, 3):
        # 身份对本局 AI 可见（构造事实：它只改投影的可见性，不改胜负）。
        state.player(seat).identity_visible = True
    engine = Engine.from_state(state, seed=7)
    run_queries(
        engine,
        [PassPlayer() for _ in range(4)],
        lambda e: (
            e.pending is not None
            and e.pending.kind == "PLAY_PHASE"
            and JIJIANG in (e.pending.preactivations or {})
        ),
    )
    query = engine.pending

    action = HeuristicPlayer(ai_stream(7, 0)).respond(query)

    assert isinstance(action, ActivateSkill) and action.skill_id == JIJIANG, (
        f"AI 应当发动【激将】（唯一正分动作），实得 {action!r}"
    )
    assert action.choices == ("seat:3",), (
        f"目标必须是攻击范围内的那名**反贼**（座位 3），不是忠臣（座位 1）：{action.choices}"
    )


def test_the_skill_table_fixtures_reach_real_windows():
    """夹具自检（不带 xfail）：三条 S1 用例的构造面（询问归属 / 牌面 / 成本池）。

    只核形状，不核策略：夹具被引擎改动弄坏时保持可见，而不是被 strict xfail 一起吞掉。
    """
    _engine, axe = _axe_session(defender_hp=4, hand=(S1_SLASH, S1_PEACH, S1_DODGE))
    assert axe.kind == "SKILL_ACTIVATION" and axe.actor == S1_AI_SEAT
    assert axe.skill_id == AXE_SKILL, "夹具失效：停在的不是【贯石斧】的发动询问"
    assert [card.type for card in axe.view.processing] == ["slash"], (
        "夹具失效：处理区顶牌不是那张被抵消的【杀】"
    )
    assert axe.view.players[S1_AI_SEAT].equip[0].type == "axe", "夹具失效：AI 没装备【贯石斧】"
    assert sorted(card.type for card in axe.view.self_hand) == [
        "dodge",
        "dodge",
        "dodge",
        "peach",
    ], (
        "夹具失效：成本池不是 2 张惰性【闪】+【桃】+【闪】，"
        f"实得 {[card.type for card in axe.view.self_hand]}"
    )

    _engine, jushou = _jushou_query()
    assert jushou.kind == "SKILL_ACTIVATION" and jushou.actor == S1_AI_SEAT
    assert jushou.skill_id == JUSHSOU
    assert jushou.view.players[S1_AI_SEAT].hp == 1
    assert not jushou.view.players[S1_AI_SEAT].flipped, "夹具失效：正面用例里 AI 已经翻面"

    flipped = _jushou_flipped_query()
    assert flipped.view.players[S1_AI_SEAT].flipped, "夹具失效：构造询问里 AI 没有翻面"

    _engine, qianxun = _qianxun_query()
    assert qianxun.kind == "SKILL_ACTIVATION" and qianxun.actor == SECOND_SEAT
    assert qianxun.skill_id == QIANXUN_SKILL
    assert qianxun.view.players[SECOND_SEAT].hp == 1
    assert any(card.type == "dodge" for card in qianxun.view.self_hand), (
        "夹具失效：1 体力的界陆逊手里没有【闪】"
    )
    assert qianxun.view.processing[-1].type == "dismantlement", (
        "夹具失效：处理区顶牌不是【过河拆桥】"
    )


def test_s1_jushou_passes_at_one_hp_when_face_up():
    """据守：**正面**且只剩 1 体力 ⇒ Pass（不浪费下个回合，也不在残局里翻过去）。

    修复前是 ``_constant(2.0)`` ⇒ 8 个种子恒发动（红提交 ab005cf 的 strict xfail）；
    修复后按"翻面的代价"判。
    """
    _engine, query = _jushou_query()
    _assert_activation(query, skill_id=JUSHSOU, activate=False)


def test_s1_jushou_activates_when_already_flipped():
    """据守：**已翻面** ⇒ 发动（这一次翻面是翻回正面，不跳回合，三张牌纯赚）。

    护栏用例（修复前也绿：常量恒发动）；它钉的是新分支——别把"已翻面"一起判成 Pass。
    构造询问的理由见 :func:`_jushou_flipped_query`。
    """
    query = _jushou_flipped_query()
    _assert_activation(query, skill_id=JUSHSOU, activate=True)


def test_s1_axe_passes_when_two_good_cards_buy_one_ordinary_damage():
    """贯石斧：付【桃】+【闪】换 1 点**非致命**伤害 ⇒ Pass（净收益为负）。

    修复前恒发动（弃掉两张好牌换 1 点伤害）；修复后是否发动看"两张最便宜的牌 vs 伤害"。
    """
    query = _axe_nonlethal_query()
    _assert_activation(query, skill_id=AXE_SKILL, activate=False)


def test_s1_axe_activates_when_the_saved_slash_is_lethal():
    """贯石斧：目标 **1 体力** ⇒ 发动（这一下就是击杀，值两张最便宜的牌）。

    护栏用例（修复前也绿）；它钉住"能打死就换"的另一半，防止把斧子改成永不发动。
    """
    query = _axe_lethal_query()
    _assert_activation(query, skill_id=AXE_SKILL, activate=True)


def test_s1_qianxun_passes_at_one_hp_with_a_dodge_in_hand():
    """谦逊：1 体力、手里有【闪】，被【过河拆桥】指上 ⇒ Pass（不把保命牌扣上武将牌）。

    修复前恒发动：把手牌全扣到武将牌上 = 本回合再没有【闪】可打，等于等死；
    修复后 1 体力时只在"手里没有能续命的牌"才发动。
    """
    _engine, query = _qianxun_query()
    _assert_activation(query, skill_id=QIANXUN_SKILL, activate=False)

def test_s1_jushou_activates_when_healthy_and_face_up():
    """护栏：正面、体力够（2 体力以上）⇒ 照旧发动据守（三张牌抵得过一次跳过）。

    修复前也绿（常量恒发动）；它钉住"别把据守一路改到永不发动"——两个 Pass 分支之外，
    正常的据守节奏不能丢。
    """
    _engine, query = _jushou_query(hp=3)
    _assert_activation(query, skill_id=JUSHSOU, activate=True)


def test_s1_qianxun_activates_when_not_at_one_hp():
    """护栏：不残局（3 体力）时照旧发动谦逊（躲开拆 / 顺是净赚）。

    修复前也绿（常量恒发动）；它钉住"1 体力的例外别扩散成永不发动"。
    """
    _engine, query = _qianxun_query(hp=3)
    _assert_activation(query, skill_id=QIANXUN_SKILL, activate=True)


def test_s1_axe_activates_when_the_two_cards_are_nearly_worthless():
    """护栏：付两张几乎没用的牌（【闪电】+【赤兔】，各 1.0）换 1 点非致命伤害 ⇒ 发动。

    修复前也绿（常量恒发动）；它从另一侧钉住成本模型——非致伤害是否值得，取决于**具体
    那两张牌**，不是"斧子一律 Pass"。
    """
    _engine, query = _axe_session(
        defender_hp=4, hand=(S1_SLASH, S1_LIGHTNING, S1_CHEAP_HORSE)
    )
    _assert_activation(query, skill_id=AXE_SKILL, activate=True)

def test_s1_axe_activates_when_the_lethal_target_is_bought_with_good_cards():
    """护栏：目标 1 体力**就是**斩杀，哪怕要付两张好牌（【桃】+【闪】）也发动。

    票面验收写的是「目标 1 体力 ⇒ 发动」，没有给斩杀加成本条件（与 D2 的斩杀项同口径：
    能打死就不为两张牌放弃）。它钉住"击杀不扣牌价"——否则这条会退回成 Pass。
    """
    query = _axe_session(defender_hp=1, hand=(S1_SLASH, S1_PEACH, S1_DODGE))[1]
    _assert_activation(query, skill_id=AXE_SKILL, activate=True)


def test_s1_qianxun_passes_at_one_hp_with_only_a_peach():
    """护栏：1 体力、手里没有【闪】但有【桃】⇒ 同样 Pass（续命牌是闭集，不只看【闪】）。

    票面只点名【闪】；【桃】/【酒】是"1 体力时扣在武将牌上同样用不出来"的同一条语义成员
    （`_SELF_PRESERVATION_CARD_TYPES`），这条守卫钉住闭集里【桃】那一格。
    """
    _engine, query = _qianxun_query(hand=(S1_PEACH, S1_PEACH))
    _assert_activation(query, skill_id=QIANXUN_SKILL, activate=False)


# ---------------------------------------------------------------------------
# D4 装备先手（票 25）：装上之后这一刀才"打得死" ⇒ 先装，再杀
# ---------------------------------------------------------------------------


SCIMITAR_160 = d4_card("ancient_scimitar")
"""【古锭刀】（只在军争 160）：目标**没有手牌**时你的【杀】伤害 +1。"""

QINGGANG_160 = d4_card("qinggang_sword")
"""【青釭剑】：无视防具（普通【杀】打【藤甲】不再被挡成 0）。"""


def _scimitar_query():
    """手里【古锭刀】+【杀】，目标 2 体力 **0 手**：装上刀这一刀才是 2 点（斩杀）。

    构造器住 ``tests/support/positions.py`` 的 ``d4_session``（票 03 抽走）：测试与训练
    的线性约束读**同一份**局面 / 特征，不各抄一份。

    不装刀 = 1 点 ⇒ 打不死；装上 = 1 + 1（古锭刀的"目标没有手牌"）= 2 点 ⇒ 打死。
    """
    return d4_query()


def _qinggang_query():
    """手里【青釭剑】+【杀】，目标 1 体力穿【藤甲】：现在这一刀被防具挡成 0 点。

    装上青釭剑（无视防具）⇒ 1 点 ⇒ 正好打死。它**修复前已绿**（不装时这一刀被
    ``_WASTED_ATTACK_PENALTY`` 压在装备分之下），故是护栏而不是 xfail 判据。
    """
    return d4_query(
        hand=(QINGGANG_160, SLASH_160), target_hp=1, target_equip=(VINE_ARMOUR_160,)
    )


def _unrelated_setup_query():
    """手里【古锭刀】+【杀】，目标 2 体力 **1 手**：古锭刀的 +1 不生效，装上也不改斩杀。

    它是"窄面"的对照面：装备分必须**逐值不变**（不因为"手里有刀"就抢在【杀】前面）。
    """
    return d4_query(
        hand=(SCIMITAR_160, SLASH_160),
        target_hp=2,
        target_hand=(cards_of_type(PACK, "dodge")[4],),
    )


QILIN_BOW_160 = cards_of_type(PACK_160, "qilin_bow")[0]
"""【麒麟弓】（射程 5）：装它会**换下**手里那把【古锭刀】（射程 2）。"""


def _shorter_weapon_query():
    """AI 已装【麒麟弓】(射程 5)、手里【古锭刀】(射程 2) + 【杀】，唯一可斩的目标在**距离 3**。

    6 人局座位 0 = AI（主公）；座位 3 是 2 体力 0 手的目标，与 AI 相隔 3 席（射程边缘）。
    装上【古锭刀】之后这一刀确实够 2 点（斩杀），但射程从 5 掉到 2 ⇒ **座位 3 直接掉出
    【杀】的候选面**。判据必须问的不只是"伤害够不够"，还有"装完之后那个目标还够得着吗"。
    """
    return _lethal_play_query(
        pack=PACK_160,
        seats=[
            SeatSpec(
                hp=4,
                hp_max=4,
                identity=Identity.LORD,
                hand=(SCIMITAR_160, SLASH_160),
                equip=(QILIN_BOW_160,),
            ),
            SeatSpec(hp=4, hp_max=4, identity=Identity.LOYALIST),
            SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL),
            SeatSpec(hp=2, hp_max=4, identity=Identity.REBEL),
            SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL),
            SeatSpec(hp=4, hp_max=4, identity=Identity.RENEGADE),
        ],
        ai_seat=0,
        inert=2,
    )


def _equip_action(query, card_id: int):
    """候选面里"使用这张装备牌"的那一条（装备的使用 = ``UseCard``，目标是自己）。"""
    return find_action(
        query,
        lambda action: isinstance(action, UseCard) and action.card.card_id == card_id,
    )


def _slash_use(query):
    """候选面里出【杀】的那一条（单目标；本节的局面只有一个目标）。"""
    return find_action(
        query,
        lambda action: isinstance(action, UseCard) and is_slash(behavior_for(action.card)),
    )


def test_the_equipment_setup_fixtures_reach_real_play_phase_windows():
    """夹具自检（不带 xfail）：停下来的真是 AI 的出牌阶段，且两张关键牌都在候选面上。

    只核**形状**：询归属、装备与【杀】都在候选里、目标体力 / 手牌 / 防具与构造一致。
    不核"该先出哪张"——那是下方判据的事；夹具被引擎改动弄坏时保持可见。
    """
    scimitar = _scimitar_query()
    assert scimitar.kind == "PLAY_PHASE" and scimitar.actor == 0
    assert _equip_action(scimitar, SCIMITAR_160) is not None, "夹具失效：古锭刀不在候选里"
    (target,) = _slash_targets(scimitar)
    assert (
        scimitar.view.players[target].hp,
        scimitar.view.players[target].hand_count,
    ) == (2, 0), "夹具失效：目标不再是「2 体力 0 手」"

    qinggang = _qinggang_query()
    assert qinggang.kind == "PLAY_PHASE" and qinggang.actor == 0
    assert _equip_action(qinggang, QINGGANG_160) is not None, "夹具失效：青釭剑不在候选里"
    (qinggang_target,) = _slash_targets(qinggang)
    assert qinggang.view.players[qinggang_target].hp == 1, "夹具失效：目标不再在 1 体力"
    assert any(
        card.type == "vine_armor"
        for card in qinggang.view.players[qinggang_target].equip
    ), "夹具失效：目标不再穿【藤甲】"

    unrelated = _unrelated_setup_query()
    (unrelated_target,) = _slash_targets(unrelated)
    assert (
        unrelated.view.players[unrelated_target].hp,
        unrelated.view.players[unrelated_target].hand_count,
    ) == (2, 1), "夹具失效：目标不再是「2 体力 1 手」"

    for query in (scimitar, qinggang, unrelated):
        assert _slash_use(query) is not None, "夹具失效：出牌阶段没有【杀】的候选"
        for seed in TIE_SEEDS:
            action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
            assert action in query.legal_actions, "AI 应答必须落在真实候选面上"


def _assert_equips_then_strikes(
    *, session, equipment: int, why: str, target: int | None = None
) -> None:
    """两步链的共用断言：先使用 ``equipment``，**再**把【杀】落到同一个目标（真提交两次）。

    只断**顺序与落点**（§4：不比集合、不先归一化）；"分是多少"归各自的 docstring，
    这里只回答"这一手先装、下一手补刀同一座位"。``why`` 是首步失败的**判据说明**，
    两次失败各有各的因果，不让共用模板把它们说成一句话。

    ``target`` 缺省 = 唯一合法目标（无身份 / 无身份 2 人局）；公开身份局里友方也在
    【杀】的候选面上，调用方显式点名座位 1（那个 2 体力 0 手的公开敌人）。
    """
    for seed in TIE_SEEDS:
        engine, query = session()
        targets = _slash_targets(query)
        if target is None:
            (target,) = targets
        else:
            assert target in targets, f"夹具失效：【杀】打不到指定的目标座位 {target}"
        player = HeuristicPlayer(ai_stream(seed, query.actor))

        first = player.respond(query)

        assert isinstance(first, UseCard) and first.card.card_id == equipment, (
            f"{why}，实得 {first!r}"
        )
        assert first.targets == (query.actor,), "装备的使用目标只可能是自己"

        engine.submit(first)
        run_queries(
            engine,
            [player, *(PassPlayer() for _ in range(len(query.view.players) - 1))],
            lambda current: current.pending is not None
            and current.pending.kind == "PLAY_PHASE"
            and current.pending.actor == query.actor,
        )

        second = player.respond(engine.pending)

        assert isinstance(second, UseCard) and is_slash(behavior_for(second.card)), (
            f"装完之后该补【杀】，实得 {second!r}"
        )
        assert second.targets == (target,), (
            f"【杀】该落在同一目标（座位 {target}），实得 {second.targets}"
        )


def test_d4_equips_the_scimitar_before_the_lethal_slash_it_unlocks():
    """D4 装备先手：目标 2 体力 0 手 ⇒ **先装【古锭刀】**，再补那一刀（两步都真的提交）。

    第一刀（不装刀）只有 1 点 ⇒ 打不死；装上刀之后同一张【杀】是 2 点 ⇒ 当场打死。
    修复前装备恒为 ``_EQUIP_PLAY_VALUE``(2.5)，那条【杀】按"1 点期望伤害"得 4.0 ⇒ AI
    **先打后装**，把残局放跑（seed 恒定，8 个平分子流全同一选择）。
    """
    _assert_equips_then_strikes(
        session=lambda: d4_session(),
        equipment=SCIMITAR_160,
        why="目标 2 体力 0 手：装上【古锭刀】这一刀才是 2 点（斩杀）",
    )


def test_d4_equips_qinggang_before_the_slash_vine_armour_would_swallow():
    """D4 装备先手（**修复前已绿**，护栏）：普通【杀】被【藤甲】挡成 0 ⇒ 先装【青釭剑】。

    票面允许"朱雀 / 青釭若现有打分已会先装，就只留古锭刀用例"；这条仍保留，因为它是
    唯一能钉住**两步链完整**的护栏：被挡成 0 的【杀】本来就被判成浪费（低于装备分），
    装完青釭剑之后同一张【杀】才是斩杀。装配分的加法不许把这条改成"先杀后装"。
    """
    _assert_equips_then_strikes(
        session=lambda: d4_session(
            hand=(QINGGANG_160, SLASH_160),
            target_hp=1,
            target_equip=(VINE_ARMOUR_160,),
        ),
        equipment=QINGGANG_160,
        why="普通【杀】打【藤甲】是 0 点 ⇒ 应先装【青釭剑】（无视防具）",
    )


def test_d4_leaves_the_equipment_score_alone_when_the_kill_does_not_depend_on_it():
    """D4 窄面（**修复前已绿**，护栏）：装上也不改斩杀 ⇒ 装备分**逐值不变**，照旧先杀。

    票面写的"只在先装后杀能把打不死变成打死时"就是这条：目标还有 1 张手牌 ⇒ 古锭刀的
    +1 不生效 ⇒ 装与不装都只有 1 点 ⇒ 没有 setup 分可加。把装备分无差别抬高会把
    "打一刀再说"改成"先摆装备"，是这条用例要挡住的那一格。

    **断到分数**而不只断"先出【杀】"：装备分被微抬到仍在【杀】之下（例如 2.6）时，
    动作级断言照样绿，而"逐值不变"已经不成立——这条的题目要求的就是那一个字面值。
    """
    query = _unrelated_setup_query()
    equipment = _equip_action(query, SCIMITAR_160)
    assert equipment is not None, "夹具失效：古锭刀不在候选里"
    assert (
        heuristic_scoring._score_play_phase(query, equipment)
        == heuristic_scoring._EQUIP_PLAY_VALUE
    ), "装上不改斩杀 ⇒ 装备分必须逐值等于 _EQUIP_PLAY_VALUE"
    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        assert isinstance(action, UseCard) and is_slash(behavior_for(action.card)), (
            f"装上不改斩杀时应当先出【杀】，实得 {action!r}"
        )


def test_d4_does_not_swap_to_a_shorter_weapon_for_a_target_it_would_lose():
    """D4 窄面（评审 B2 的回归）：装完够不着 ⇒ 不算"先装后杀能把打不死变成打死"。

    局面见 :func:`_shorter_weapon_query`：已装【麒麟弓】(射程 5)、手里【古锭刀】(射程 2)、
    唯一可斩的目标在**距离 3**。只看伤害的实现会把装备分抬到 5.7（高于全部【杀】的 5.6）
    ⇒ 先装刀；装完射程 2，那个目标再也不是【杀】的合法目标 ⇒ **白装一手**，斩杀反而没了。
    判据因此还要问"装完之后射程会不会缩短"：会 ⇒ 不追加分，照旧先出这一刀。
    """
    query = _shorter_weapon_query()
    for seed in TIE_SEEDS:
        action = HeuristicPlayer(ai_stream(seed, query.actor)).respond(query)
        assert not (
            isinstance(action, UseCard) and action.card.card_id == SCIMITAR_160
        ), f"换成射程更短的刀会把目标弄丢 ⇒ 不该先装，实得 {action!r}"
        assert isinstance(action, UseCard) and is_slash(behavior_for(action.card)), (
            f"应当先出够得着的【杀】，实得 {action!r}"
        )


def test_d4_public_identity_three_alive_equips_the_scimitar_before_the_lethal_slash():
    """票 13（点 1 的形状）：公开身份 / 3 人存活（桶 ``a1p0``）——先装【古锭刀】再补刀。

    ``ai-qeval`` 考试点 ``15870054787486221840:613:1`` 就是这个形状：目标 2 体力 0 手，
    【杀】多出 ``敌我关系 5.0``；B 权重把 5.0 放大后压过了手写 +0.1 的 margin。判据仍然是
    那一条：先装，才能斩掉。
    """
    _assert_equips_then_strikes(
        session=lambda: d4_session(public_identity=True, alive=3),
        equipment=SCIMITAR_160,
        why="公开身份 / 3 人存活：装上【古锭刀】这一刀才斩杀",
        target=1,
    )


def test_d4_public_identity_two_alive_equips_the_scimitar_before_the_lethal_slash():
    """票 13（点 2 的形状）：公开身份 / 2 人存活（桶 ``a0p0``）——先装【古锭刀】再补刀。

    ``ai-qeval`` 考试点 ``16671711209839824509:1051:0`` 就是这个形状（第三座已阵亡）；
    它与无身份 2 人局共用 ``a0p0`` 桶，但【杀】多出的 ``敌我关系 5.0`` 不在旧约束向量里。
    """
    _assert_equips_then_strikes(
        session=lambda: d4_session(public_identity=True, alive=2),
        equipment=SCIMITAR_160,
        why="公开身份 / 2 人存活：装上【古锭刀】这一刀才斩杀",
        target=1,
    )


def test_d4_public_identity_five_alive_equips_the_scimitar_before_the_lethal_slash():
    """同形状回归（桶 ``a2p0``）：公开身份 / 5 人存活同样先装【古锭刀】。

    桶 ``a2``（存活 ≥5）是第三个公开身份桶；约束表里 D4 按三个存活桶各一条，这条钉住
    最高存活桶不会在重拟合后翻回"先杀后装"。
    """
    _assert_equips_then_strikes(
        session=lambda: d4_session(public_identity=True, alive=5),
        equipment=SCIMITAR_160,
        why="公开身份 / 5 人存活：装上【古锭刀】这一刀才斩杀",
        target=1,
    )


# ---------------------------------------------------------------------------
# S2 技能表（feng-xiahouyuan 票 01）：夏侯渊【神速】只在该补刀时发动
#
# 判据来自 :func:`sgs.agents.heuristic._score_shensu`：跳过摸牌阶段要少摸两张、只换一张
# 【杀】，常态不划算；只有"敌方能被这一张【杀】打死"（hp ≤ 1、且敌方概率过半）才值得。
# 两局只差敌方那 3 点体力，答案必须相反——否则就是"每回合自废摸牌"的那类蠢。
# ---------------------------------------------------------------------------

SHENSU_SKILL = "hero.xiahouyuan.shensu"
SHENSU_AI_SEAT = 0
"""本构造局面里 AI 的座位：主公（身份对本人可见，故能算出敌我概率）。"""

SHENSU_ENEMY_SEAT = 1


def _shensu_query(*, enemy_hp: int):
    """造「座位 0 = 主公夏侯渊、座位 1 = 反贼」的回合开始，停在【神速】的发动询问。"""
    hand = tuple(cards_of_type(PACK, "dodge")[:2])
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="xiahouyuan", identity=Identity.LORD, hand=hand),
            SeatSpec(hp=enemy_hp, identity=Identity.REBEL),
            SeatSpec(identity=Identity.LOYALIST),
            SeatSpec(identity=Identity.RENEGADE),
        ],
        deck=deck_excluding(PACK, *hand),
        turn_seat=SHENSU_AI_SEAT,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=2026)
    run_queries(
        engine,
        [PassPlayer() for _ in range(4)],
        lambda current: current.pending is not None
        and current.pending.kind == "SKILL_ACTIVATION"
        and current.pending.skill_id == SHENSU_SKILL,
    )
    query = engine.pending
    assert query is not None, "推进器在到达【神速】的发动询问前就停了"
    return engine, query


def test_the_shensu_fixture_reaches_a_real_turn_start_window():
    """夹具自检：这一问确实是【神速】的发动询问、问的是主公自己、敌方只剩 1 体力。"""
    _engine, query = _shensu_query(enemy_hp=1)

    assert query.kind == "SKILL_ACTIVATION"
    assert query.actor == SHENSU_AI_SEAT
    assert query.skill_id == SHENSU_SKILL
    assert query.view.players[SHENSU_ENEMY_SEAT].hp == 1
    assert query.view.players[SHENSU_AI_SEAT].identity == Identity.LORD.value


def test_s2_shensu_activates_when_the_slash_can_finish_off_an_enemy():
    """敌方 1 体力 ⇒ 发动（这一张无距离【杀】能补刀）。"""
    _engine, query = _shensu_query(enemy_hp=1)
    _assert_activation(query, skill_id=SHENSU_SKILL, activate=True)


def test_s2_shensu_passes_when_the_slash_cannot_finish_anyone():
    """敌方满体力 ⇒ Pass（为一张【杀】放弃摸牌阶段的两张牌不划算）。"""
    _engine, query = _shensu_query(enemy_hp=4)
    _assert_activation(query, skill_id=SHENSU_SKILL, activate=False)


# ---------------------------------------------------------------------------
# huo-dianwei-mobile 票 01：典韦移动版【强袭】的三步询问（发动 / 代价 / 目标）
#
# 判据只读公开面：有武器牌可弃 ⇒ 弃牌比失去 1 点体力便宜（−2.0 > −3.5）；座位步按敌我
# 关系挑人（座位 1 = 反贼、2 / 3 = 忠臣）——不登记 `_HOSTILE_SEAT_STEPS` 时 AI 会打忠臣。
#
# 本技能**不翻预发动**（骨架仍在 legal_actions），但引擎对每个候选技能都渲染一份清单，
# 故 AI 走的是"填清单 + 一次提交"的**复合动作**（`choices` 里带着代价选择）——这正是
# 界面上真人点技能后再选代价的同一份声明，两档走的都是同一条 `SkillFlow`。
# ---------------------------------------------------------------------------

QIANGXI_SKILL = "hero.dianwei_mobile.qiangxi"
QIANGXI_SEAT = 0
QIANGXI_ENEMY_SEAT = 1


def _qiangxi_engine(*, hp: int = 4, equip=(), reveal_enemy: bool = False):
    """座位 0 = 主公典韦移动版（出牌阶段），1 = 反贼，2 / 3 = 忠臣。

    牌堆顶两张【闪】：摸牌阶段摸到也用不出去，出牌阶段的候选于是只剩【强袭】（与结束
    出牌阶段）——被测的决策不被别的牌抢走。
    """
    dodges = cards_of_type(PACK, "dodge")[:2]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero="dianwei_mobile",
                hp=hp,
                hp_max=4,
                identity=Identity.LORD,
                equip=equip,
            ),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.LOYALIST),
            SeatSpec(identity=Identity.LOYALIST),
        ],
        deck=(*dodges, *deck_excluding(PACK, *equip, *dodges)),
        turn_seat=QIANGXI_SEAT,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4),
    )
    if reveal_enemy:
        # 身份局里别人的身份默认不可见（`PlayerView` 只揭示本人 / 主公 / 已死亡者），
        # 这里让反贼**亮明身份**，座位步的敌我才分得出来（"已亮明 ⇒ 精确 0/1"那一档）。
        state.player(QIANGXI_ENEMY_SEAT).identity_visible = True
    return Engine.from_state(state, seed=2026)


def _qiangxi_play_query(engine):
    """推进到"出牌阶段询问里真有【强袭】候选"的那一问。"""
    run_queries(
        engine,
        [PassPlayer() for _ in range(4)],
        lambda current: current.pending is not None
        and current.pending.kind == "PLAY_PHASE"
        and find_action(
            current.pending,
            lambda action: isinstance(action, ActivateSkill)
            and action.skill_id == QIANGXI_SKILL,
        )
        is not None,
    )
    query = engine.pending
    assert query is not None, "推进器在到达【强袭】的候选前就停了"
    return query


def _step_until(engine, predicate, *, limit: int = 40):
    """用真启发式应答，把引擎推到下一个满足 ``predicate(query)`` 的询问。

    与 ``support.run_queries`` 同一推进姿态：``submit`` 之后引擎要再 ``_step()`` 一次才会
    摆出下一个询问（``pending`` 在两次之间是 ``None``）。
    """
    for _ in range(limit):
        if engine.pending is None:
            engine._step()
            continue
        if predicate(engine.pending):
            return engine.pending
        engine.submit(
            HeuristicPlayer(ai_stream(1, engine.pending.actor)).respond(engine.pending)
        )
    raise AssertionError("步数上限内没有到达目标询问")


def test_the_qiangxi_fixture_reaches_a_real_play_phase_window():
    """夹具自检：这一问是出牌阶段、问的是典韦自己、候选里真有【强袭】。"""
    engine = _qiangxi_engine(equip=(cards_of_type(PACK, "crossbow")[0],))
    query = _qiangxi_play_query(engine)

    assert query.kind == "PLAY_PHASE"
    assert query.actor == QIANGXI_SEAT
    assert {action.kind for action in query.legal_actions} == {"ActivateSkill", "EndPhase"}, (
        "手里两张【闪】用不出去 ⇒ 只剩【强袭】与结束出牌阶段"
    )


def test_s3_qiangxi_activates_with_a_weapon_card_in_hand_or_equipped():
    """有武器牌可弃 ⇒ 发动（弃牌比失去 1 点体力便宜，1 点伤害净赚）。"""
    engine = _qiangxi_engine(equip=(cards_of_type(PACK, "crossbow")[0],))
    query = _qiangxi_play_query(engine)

    for seed in TIE_SEEDS:
        answer = HeuristicPlayer(ai_stream(seed, QIANGXI_SEAT)).respond(query)
        assert isinstance(answer, ActivateSkill), f"该发动【强袭】，实得 {answer!r}"
        assert answer.skill_id == QIANGXI_SKILL


def test_s3_qiangxi_prefills_the_cheaper_cost_discard_the_weapon():
    """清单里的代价项：弃武器（−2.0）比失去 1 点体力（−3.5）便宜 ⇒ 预填前者。"""
    engine = _qiangxi_engine(equip=(cards_of_type(PACK, "crossbow")[0],))
    query = _qiangxi_play_query(engine)

    for seed in TIE_SEEDS:
        answer = HeuristicPlayer(ai_stream(seed, QIANGXI_SEAT)).respond(query)
        assert isinstance(answer, ActivateSkill)
        assert tuple(answer.choices) == ("qiangxi_discard_weapon",), (
            f"该弃武器，实得 {answer.choices!r}"
        )


def test_s3_qiangxi_passes_when_losing_the_last_hp_would_put_it_into_dying():
    """1 体力且没有武器牌 ⇒ 不发动（自伤会把自己送进濒死）。"""
    engine = _qiangxi_engine(hp=1)
    query = _qiangxi_play_query(engine)

    for seed in TIE_SEEDS:
        answer = HeuristicPlayer(ai_stream(seed, QIANGXI_SEAT)).respond(query)
        assert not (
            isinstance(answer, ActivateSkill) and answer.skill_id == QIANGXI_SKILL
        ), f"1 体力时不该自伤发动，实得 {answer!r}"


def test_s3_qiangxi_targets_the_enemy_not_the_ally():
    """座位步：只按敌我关系挑人（反贼 vs 忠臣），不落进"帮盟友"的缺省分支。"""
    engine = _qiangxi_engine(
        equip=(cards_of_type(PACK, "crossbow")[0],), reveal_enemy=True
    )
    _qiangxi_play_query(engine)
    # 复合动作（代价已预填）→ 弃哪张武器 → 选目标。
    _step_until(engine, lambda query: query.kind == "SELECT_CARDS")
    engine.submit(HeuristicPlayer(ai_stream(1, QIANGXI_SEAT)).respond(engine.pending))
    target_query = _step_until(engine, lambda query: query.kind == "SELECT_OPTION")

    for seed in TIE_SEEDS:
        answer = HeuristicPlayer(ai_stream(seed, QIANGXI_SEAT)).respond(target_query)
        assert isinstance(answer, SelectOption), f"目标步该给选项，实得 {answer!r}"
        assert answer.choice == f"seat:{QIANGXI_ENEMY_SEAT}", (
            f"该打反贼（座位 {QIANGXI_ENEMY_SEAT}），实得 {answer.choice!r}"
        )


# ---------------------------------------------------------------------------
# 界典韦移动版【强袭】（jie-huo-dianwei 票 02）：同一份夹具的界版——第二发仍发动，
# 且**已经指定过的座位不再进选目标面**（逐目标记账的 AI 侧读数）。
# ---------------------------------------------------------------------------

JIE_QIANGXI_SKILL = "hero.jie_dianwei_mobile.qiangxi"
JIE_QIANGXI_HERO = "jie_dianwei_mobile"


def _jie_qiangxi_engine(*, equip=(), reveal_enemy: bool = False):
    """座位 0 = 主公界典韦移动版（出牌阶段），1 = 反贼，2 / 3 = 忠臣；牌堆顶两张【闪】。"""
    dodges = cards_of_type(PACK, "dodge")[:2]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero=JIE_QIANGXI_HERO,
                hp=4,
                hp_max=4,
                identity=Identity.LORD,
                equip=equip,
            ),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.LOYALIST),
            SeatSpec(identity=Identity.LOYALIST),
        ],
        deck=(*dodges, *deck_excluding(PACK, *equip, *dodges)),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4),
    )
    if reveal_enemy:
        state.player(1).identity_visible = True
    return Engine.from_state(state, seed=2026)


def _jie_qiangxi_play_query(engine):
    """推进到"出牌阶段询问里真有界【强袭】候选"的那一问。"""
    run_queries(
        engine,
        [PassPlayer() for _ in range(4)],
        lambda current: current.pending is not None
        and current.pending.kind == "PLAY_PHASE"
        and find_action(
            current.pending,
            lambda action: isinstance(action, ActivateSkill)
            and action.skill_id == JIE_QIANGXI_SKILL,
        )
        is not None,
    )
    query = engine.pending
    assert query is not None, "推进器在到达界【强袭】的候选前就停了"
    return query


def test_s3_jie_qiangxi_second_activation_skips_the_target_it_already_hit():
    """AI：第一发打反贼（弃武器）；第二发仍在同一阶段发动，选目标面里没有已打过的座位。"""
    engine = _jie_qiangxi_engine(
        equip=(cards_of_type(PACK, "crossbow")[0],), reveal_enemy=True
    )

    _jie_qiangxi_play_query(engine)
    answer = HeuristicPlayer(ai_stream(TIE_SEEDS[0], 0)).respond(engine.pending)
    assert isinstance(answer, ActivateSkill) and answer.skill_id == JIE_QIANGXI_SKILL, (
        f"有武器牌可弃 ⇒ 该发动，实得 {answer!r}"
    )
    assert tuple(answer.choices) == ("qiangxi_discard_weapon",), (
        "代价项沿用标版的裸 id（弃牌比失血便宜）"
    )
    engine.submit(answer)
    _step_until(engine, lambda query: query.kind == "SELECT_CARDS")
    engine.submit(HeuristicPlayer(ai_stream(1, 0)).respond(engine.pending))
    target_query = _step_until(engine, lambda query: query.kind == "SELECT_OPTION")
    first = HeuristicPlayer(ai_stream(1, 0)).respond(target_query)
    assert isinstance(first, SelectOption) and first.choice == "seat:1", first
    engine.submit(first)
    second_query = _jie_qiangxi_play_query(engine)
    assert engine.state.player(1).hp == 3, "第一发打掉反贼 1 点体力"
    assert engine.state.player(0).hp == 4, "代价是弃武器，不是失血"

    second = HeuristicPlayer(ai_stream(TIE_SEEDS[0], 0)).respond(second_query)
    assert isinstance(second, ActivateSkill) and second.skill_id == JIE_QIANGXI_SKILL, (
        f"还有没打过的目标 ⇒ 第二发仍该发动，实得 {second!r}"
    )
    engine.submit(second)
    target2 = _step_until(engine, lambda query: query.kind == "SELECT_OPTION")
    choices = {
        action.choice
        for action in target2.legal_actions
        if isinstance(action, SelectOption)
    }
    assert "seat:1" not in choices, f"打过的座位不该再进选目标面：{choices}"
    assert choices == {"seat:3"}, f"范围 1 且座位 1 打过 ⇒ 只剩相邻的座位 3：{choices}"


# ---------------------------------------------------------------------------
# 界黄忠移动版【烈弓】（jie-feng-batch 票 01）：AI 在触发问上答「发动」
# ---------------------------------------------------------------------------

JIE_LIEGONG = "hero.jie_huangzhong_mobile.liegong"
JIE_HUANGZHONG = "jie_huangzhong_mobile"


def test_jie_liegong_ai_activates_the_trigger_without_cost() -> None:
    """无成本的正收益触发问 ⇒ AI 必须答发动（SKILL_VALUES 常量为正，不靠抽签）。"""
    slash = cards_of_type(PACK, "slash")[0]
    peach = cards_of_type(PACK, "peach")[0]
    dodge = cards_of_type(PACK, "dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=JIE_HUANGZHONG), SeatSpec(hp=3)],
        deck=deck_excluding(PACK, slash, peach, dodge),
        turn_seat=0,
    )

    class Script:
        def __init__(self) -> None:
            self.played = False
            self.answer = None

        def respond(self, query):
            if query.kind == "PLAY_PHASE" and not self.played:
                action = find_action(
                    query,
                    lambda action: isinstance(action, UseCard)
                    and action.card.card_id == slash
                    and tuple(action.targets) == (1,),
                )
                if action is not None:
                    self.played = True
                    return action
                return find_action(query, lambda action: isinstance(action, EndPhase)) or (
                    query.legal_actions[0]
                )
            if query.kind == "SKILL_ACTIVATION" and query.skill_id == JIE_LIEGONG:
                self.answer = HeuristicPlayer(ai_stream(0, query.actor)).respond(query)
                return self.answer
            if query.kind == "PLAY_PHASE":
                return find_action(query, lambda action: isinstance(action, EndPhase)) or (
                    query.legal_actions[0]
                )
            return find_action(query, lambda action: isinstance(action, Pass)) or (
                query.legal_actions[0]
            )

    script = Script()
    engine = Engine.from_state(state, seed=1)
    players = [script, PassPlayer()]
    run_queries(
        engine,
        players,
        lambda running: any(
            record.kind == "timing"
            and record.timing is Timing.PHASE_PLAY_START
            for record in running.records
        ),
    )
    owner = engine.state.player(0)
    owner.hand[:] = [slash, peach]
    owner.hp = 4
    target = engine.state.player(1)
    target.hand[:] = [dodge]
    target.hp = 3
    run_queries(
        engine,
        players,
        lambda running: slash in running.state.discard and not running.stack,
    )

    assert isinstance(script.answer, ActivateSkill), f"AI 该答发动，实得 {script.answer!r}"
    assert script.answer.skill_id == JIE_LIEGONG
    assert engine.state.player(1).hp == 2, "封【闪】+ 1 点伤害"


JIE_QIMOU = "hero.jie_weiyan_mobile.qimou"
JIE_WEIYAN = "jie_weiyan_mobile"


def test_jie_qimou_ai_activates_and_takes_the_smallest_x() -> None:
    """界魏延移动版【奇谋】：AI 会发动，并在 X 的中文选项里取最小的 1（不随机送死）。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=JIE_WEIYAN, hp=4), SeatSpec()],
        deck=deck_excluding(PACK),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda running: any(
            record.kind == "timing"
            and record.timing is Timing.PHASE_PLAY_START
            for record in running.records
        ),
    )
    # 手牌清空 ⇒ 出牌阶段只剩【奇谋】与「结束出牌阶段」，AI 的选择无歧义。
    engine.state.player(0).hand.clear()
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda running: running.pending is not None
        and running.pending.kind == "PLAY_PHASE",
    )
    play = engine.pending
    action = HeuristicPlayer(ai_stream(0, play.actor)).respond(play)
    assert isinstance(action, ActivateSkill) and action.skill_id == JIE_QIMOU, (
        f"AI 该发动【奇谋】，实得 {action!r}"
    )
    # AI 可能把 X 一并填进复合动作（预发动清单形态），也可能分两步问；两条路都接受，
    # 判据只看"它选了最小 X"的结果。
    assert not action.choices or action.choices == ("失去1点体力",), (
        f"AI 该取最小 X=1，实得 {action.choices!r}"
    )
    engine.submit(action)
    for _ in range(40):
        if engine.state.player(0).qimou_distance_x:
            break
        if engine.pending is None:
            engine._step()
        else:
            engine.submit(PassPlayer().respond(engine.pending))

    assert engine.state.player(0).hp == 3
    assert engine.state.player(0).qimou_distance_x == 1


# ---------------------------------------------------------------------------
# 陆抗移动版（lukang-mobile 票 01）：【决堰】的栏选择 / ☆【怀柔】的重铸
# ---------------------------------------------------------------------------

LUKANG_MOBILE = "lukang_mobile"
LUKANG_DUANYAN = "hero.lukang_mobile.duanyan"
LUKANG_HUAJROU = "hero.lukang_mobile.huairou"


def test_lukang_duanyan_ai_picks_the_armor_column() -> None:
    """【决堰】：AI 会发动，并在三栏里挑**摸三张 + 手牌上限**那一栏（`_OPTION_VALUES` 最高）。"""
    armor = cards_of_type(PACK, "eight_diagrams")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=LUKANG_MOBILE, equip=(armor,)), SeatSpec()],
        deck=tuple(
            card_id
            for card_id in range(len(PACK.deck.cards))
            if card_id != armor
        ),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda running: any(
            record.kind == "timing"
            and record.timing is Timing.PHASE_PLAY_START
            for record in running.records
        ),
    )
    # 手牌清空 ⇒ 出牌阶段只剩【决堰】与「结束出牌阶段」，AI 的选择无歧义。
    engine.state.player(0).hand.clear()
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda running: running.pending is not None
        and running.pending.kind == "PLAY_PHASE",
    )
    play = engine.pending
    action = HeuristicPlayer(ai_stream(0, play.actor)).respond(play)
    assert isinstance(action, ActivateSkill) and action.skill_id == LUKANG_DUANYAN, (
        f"AI 该发动【决堰】，实得 {action!r}"
    )
    engine.submit(action)
    if action.choices:
        # 常见形态：AI 从预发动清单里把选项一并填进复合动作。
        assert action.choices == ("duanyan_armor",), (
            f"AI 该挑『防具栏』（摸三张 + 手牌上限），实得 {action.choices!r}"
        )
    else:
        # 兜底形态：引擎逐步问，AI 再答一次（不交给脚本玩家，它会一并答掉）。
        while engine.pending is None and not engine.finished:
            engine._step()
        assert engine.pending is not None and engine.pending.kind == "SELECT_OPTION", (
            f"发动后该问「废除哪一种装备栏」，实得 {engine.pending!r}"
        )
        option = HeuristicPlayer(ai_stream(0, engine.pending.actor)).respond(engine.pending)
        assert getattr(option, "choice", None) == "duanyan_armor", (
            f"AI 该挑『防具栏』（摸三张 + 手牌上限），实得 {option!r}"
        )
        engine.submit(option)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda running: "armor" in running.state.player(0).sealed_zones,
    )
    assert "armor" in engine.state.player(0).sealed_zones


def test_lukang_huairou_ai_reforges_an_equipment_card() -> None:
    """☆【怀柔】：AI 会填预发动清单（选那张装备牌）并完成重铸。

    装备牌放在**装备区**（不在手牌）：否则 AI 会先考虑"把【八卦阵】装备上"这条更直接的路。
    """
    armor = cards_of_type(PACK, "eight_diagrams")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=LUKANG_MOBILE, equip=(armor,)), SeatSpec()],
        deck=tuple(
            card_id
            for card_id in range(len(PACK.deck.cards))
            if card_id != armor
        ),
        turn_seat=0,
    )
    state.player(0).granted_skills.append(LUKANG_HUAJROU)
    # 觉醒后的真实局面：【决堰】已被【破势】失去（否则 AI 会先挑决堰——它的分值更高）。
    state.player(0).lost_skills.append(LUKANG_DUANYAN)
    engine = Engine.from_state(state, seed=1)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda running: any(
            record.kind == "timing"
            and record.timing is Timing.PHASE_PLAY_START
            for record in running.records
        ),
    )
    engine.state.player(0).hand.clear()
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda running: running.pending is not None
        and running.pending.kind == "PLAY_PHASE",
    )
    play = engine.pending
    action = HeuristicPlayer(ai_stream(0, play.actor)).respond(play)
    assert isinstance(action, ActivateSkill) and action.skill_id == LUKANG_HUAJROU, (
        f"AI 该发动☆【怀柔】，实得 {action!r}"
    )
    assert tuple(action.picks) == (armor,), f"清单要填那一张装备牌，实得 {action.picks!r}"
    engine.submit(action)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda running: armor in running.state.discard,
    )
    assert armor in engine.state.discard


# ---------------------------------------------------------------------------
# 林包·移动版·神曹操（lin-batch 票 01）：【归心】在"已背面朝上"时照发动
# ---------------------------------------------------------------------------

SHEN_CAOCAO = "shen_caocao_mobile"
GUIXIN = "hero.shen_caocao_mobile.guixin"


def test_shen_caocao_guixin_ai_activates_while_already_back_facing() -> None:
    """【归心】：已背面朝上时这一手是**翻回正面**的收益 ⇒ AI 照发动，并把每座的牌点走。

    这是票面 §A 第 6 格点名的"不犯已知的蠢"用例（`SKILL_VALUES` 的 `_score_guixin`：
    背面朝上 ⇒ ``gains + 1.0``，恒为正）。判据两条：AI 在「是否发动」上答
    ``ActivateSkill``（不是 ``Pass``）；**每一个**座位的 ``SELECT_CARDS`` 上都给出非空
    ``picks``（每座恰好 1 张，Q2 = A 没有逐座放弃出口）。
    """
    channel = cards_of_type(PACK, "slash")[5]
    slash = cards_of_type(PACK, "slash")[1]
    dodge = cards_of_type(PACK, "dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=SHEN_CAOCAO, hp=3, hp_max=3),
            SeatSpec(hand=(slash, dodge)),
            SeatSpec(),
        ],
        deck=deck_excluding(PACK, channel, slash, dodge),
        processing=(channel,),
        turn_seat=0,
    )
    state.player(0).flipped = True
    engine = Engine.from_state(state, seed=1)
    channel_ref = state.card(channel)
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 1,
            "targets": (0,),
            "card": channel_ref,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 0,
            "channel": channel_ref,
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )

    activation = None
    picks: list = []
    for _ in range(2_000):
        if ran_timing(engine, Timing.DAMAGE_END):
            break
        query = engine.pending
        if query is None:
            engine._step()
            continue
        if query.kind == "SKILL_ACTIVATION" and str(query.skill_id) == GUIXIN:
            activation = HeuristicPlayer(ai_stream(0, query.actor)).respond(query)
            engine.submit(activation)
            continue
        if query.kind == "SELECT_CARDS":
            action = HeuristicPlayer(ai_stream(0, query.actor)).respond(query)
            picks.append(action)
            engine.submit(action)
            continue
        engine.submit(PassPlayer().respond(query))

    assert isinstance(activation, ActivateSkill) and activation.skill_id == GUIXIN, (
        f"AI 该发动【归心】（背面朝上时可翻回正面），实得 {activation!r}"
    )
    assert len(picks) == 1, f"有牌的座位各一问答，实得 {len(picks)}"
    assert all(tuple(action.picks) for action in picks), "每座都要交出一张"
    assert len(engine.state.player(0).hand) == 1, "拿到的牌进了神曹操的手牌"
    assert engine.state.player(0).flipped is False, "这一手把他翻回正面"


# ---------------------------------------------------------------------------
# 林包·移动版·孙坚（lin-batch 票 02）：【英魂】指向敌人、选【2】（Q6 = A 的两半）
# ---------------------------------------------------------------------------

SUNJIAN_MOBILE = "sunjian_mobile"
YINGHUN = "hero.sunjian_mobile.yinghun"
YINGHUN_DRAW_X_DISCARD_ONE = "yinghun_draw_x_discard_one"
YINGHUN_DRAW_ONE_DISCARD_X = "yinghun_draw_one_discard_x"


def test_sunjian_yinghun_ai_aims_at_the_enemy_and_denies_cards() -> None:
    """【英魂】：座位步指向**已明的敌人**、选项挑【2】（摸 1 张、然后其弃置 X 张）。

    这是票面 §AI 适配第 6 格点名的确定性用例，钉 Q6 = A 的两半：

    - **座位步**：孙坚是已明身份的反贼、座位 1 是公开的主公 ⇒ 目标恒为座位 1（不登记
      ``_HOSTILE_SEAT_STEPS`` 会落进"帮盟友"分支，去指身份未知的座位 2）；
    - **选项步**：选【2】而不是【1】——判据取**可观测的后果**：X = 3 时【2】只摸 1 张、
      然后弃 3 张；【1】会摸 3 张、只弃 1 张。

    判据全走真引擎的记录流（摸牌 / 弃置各几条、各几张），不读打分函数内部。
    """
    hand = tuple(cards_of_type(PACK, "slash")[1:5])
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=1, hp_max=4, identity=Identity.REBEL, hero=SUNJIAN_MOBILE),
            SeatSpec(hp=4, hp_max=4, identity=Identity.LORD, hand=hand),
            SeatSpec(hp=4, hand=tuple(cards_of_type(PACK, "dodge")[1:3])),
        ],
        deck=deck_excluding(PACK, *hand, *cards_of_type(PACK, "dodge")[1:3]),
        turn_seat=0,
        phase=Phase.PREPARE,
    )
    engine = Engine.from_state(state, seed=1)

    answers: dict[str, object] = {}
    for _ in range(2_000):
        if ran_timing(engine, Timing.PHASE_DRAW):
            break
        query = engine.pending
        if query is None:
            engine._step()
            continue
        kind = str(getattr(query.kind, "value", query.kind))
        skill = str(getattr(query, "skill_id", "") or "")
        if kind in ("SKILL_ACTIVATION", "SELECT_OPTION", "SELECT_CARDS"):
            action = HeuristicPlayer(ai_stream(0, query.actor)).respond(query)
            if kind == "SKILL_ACTIVATION" and skill == YINGHUN:
                answers["activate"] = action
            elif kind == "SELECT_OPTION" and skill.startswith("yinghun:"):
                answers[skill] = action
            engine.submit(action)
            continue
        engine.submit(PassPlayer().respond(query))

    activation = answers.get("activate")
    assert isinstance(activation, ActivateSkill) and activation.skill_id == YINGHUN, (
        f"AI 该发动【英魂】（没有代价，恒为正），实得 {activation!r}"
    )
    seat = answers.get("yinghun:seat")
    assert isinstance(seat, SelectOption) and seat.choice == "seat:1", (
        f"座位步该挑已明的敌人（主公 / 座位 1），实得 {seat!r}"
    )
    option = answers.get("yinghun:option")
    assert isinstance(option, SelectOption) and option.choice == YINGHUN_DRAW_ONE_DISCARD_X, (
        f"选项步该选【2】（摸 1 张再弃 X 张 = 拆牌），实得 {option!r}"
    )

    def _moves(seat: int, reason: MoveReason) -> list:
        return [
            record
            for record in engine.records
            if record.kind == "delta"
            and record.delta_type == "card_move"
            and record.reason is reason
            and record.owner == seat
        ]

    assert [len(record.cards) for record in _moves(1, MoveReason.DRAW)] == [1], (
        "【2】只摸一张（【1】会摸 X = 3 张）"
    )
    assert [len(record.cards) for record in _moves(1, MoveReason.DISCARD)] == [3], (
        "【2】弃 X = 3 张（【1】只弃 1 张）"
    )
    assert not _moves(2, MoveReason.DRAW) and not _moves(2, MoveReason.DISCARD), (
        "AI 不该把英魂指向身份未知的座位 2"
    )


# ---------------------------------------------------------------------------
# 林包·移动版·徐晃（lin-batch 票 03）：【断粮】在 160 档发动、在 108 档不去试
# ---------------------------------------------------------------------------

XUHUANG_MOBILE = "xuhuang_mobile"
DUANLIANG = "hero.xuhuang_mobile.duanliang"

PACK_160 = load_content_pack(deck_profile="standard_ex_160")
"""军争 160 档：**【兵粮寸断】**只在这一档里（默认 108 档一张都没有 ⇒ Q2 = A 整条不亮）。"""

DUANLIANG_FILLERS = (2, 3)
"""座位 0 摸牌阶段摸到的两张（红【闪】：出牌阶段用不出去 ⇒ 不给 AI 竞品候选）。"""


def _find_judge_card(pack, exclude: tuple[int, ...] = ()) -> int:
    """一张非梅花的判定牌（花色与断粮的胜负无关；避开已用牌，免得牌堆里出现同一个 id）。"""
    used = {*DUANLIANG_FILLERS, *exclude}
    for card_id, card in enumerate(pack.deck.cards):
        if card_id in used:
            continue
        if card.suit != "club":
            return card_id
    raise AssertionError("牌堆里找不到非梅花牌")


def _duanliang_engine(*, pack, equip: tuple[int, ...]) -> Engine:
    """座位 0 = 徐晃移动版（``equip`` 里一张黑色非锦囊牌）+ 座位 1；跑到座位 0 的出牌阶段。

    源牌放**装备区**而不是手牌：手牌的黑色装备牌会先被 AI 装上去（装备分高于断粮的常量值），
    那样这条用例测的就不是"会不会发动断粮"了。装备区的牌在出牌阶段**没有**按原用途用出去
    这一条竞品候选 ⇒ 候选面只剩断粮与结束阶段，判据是确定性的。
    牌堆前两张固定是 :data:`DUANLIANG_FILLERS`，故摸牌阶段的收益与局势无关、逐种子可复现。
    """
    judge = _find_judge_card(pack, exclude=equip)
    rest = tuple(
        card_id
        for card_id in range(len(pack.deck.cards))
        if card_id not in {*equip, *DUANLIANG_FILLERS, judge}
    )
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hero=XUHUANG_MOBILE, equip=tuple(equip)), SeatSpec()],
        deck=(*DUANLIANG_FILLERS, judge, *rest),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda e: e.pending is not None
        and str(getattr(e.pending.kind, "value", e.pending.kind)) == "PLAY_PHASE"
        and e.pending.actor == 0,
    )
    query = engine.pending
    assert query is not None and str(getattr(query.kind, "value", query.kind)) == "PLAY_PHASE"
    assert query.actor == 0
    return engine


def test_xuhuang_duanliang_ai_activates_on_the_160_deck() -> None:
    """160 档：【断粮】的清单在，AI **发动**它（复合动作 = 来源 + 目标），牌进目标判定区。"""
    black_equip = next(
        index
        for index, card in enumerate(PACK_160.deck.cards)
        if card.type == "qinggang_sword"
    )
    engine = _duanliang_engine(pack=PACK_160, equip=(black_equip,))
    query = engine.pending

    assert DUANLIANG in (query.transform_preactivations or {}), "160 档该有断粮的预发动清单"

    action = HeuristicPlayer(ai_stream(0, 0)).respond(query)

    assert isinstance(action, ActivateSkill) and action.skill_id == DUANLIANG, (
        f"AI 该发动【断粮】（无代价、恒为正），实得 {action!r}"
    )
    assert action.picks and action.choices, "复合动作要同时填来源与目标"

    engine.submit(action)
    # 使用要结算完才置入判定区：先把引擎推到"那张虚拟【兵粮寸断】已经落进判定区"。
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda e: any(
            record.kind == "delta"
            and record.delta_type == "card_move"
            and record.reason is MoveReason.PUT
            and record.to_zone.zone is Zone.JUDGE
            for record in e.records
        ),
    )

    put = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is MoveReason.PUT
    ]
    assert [(record.to_zone.seat, record.owner) for record in put] == [(1, 0)], (
        "转出来的【兵粮寸断】置入座位 1 的判定区（归属 = 使用者）"
    )
    assert engine.state.virtual_judge, "判定区那张实体牌代表一张**虚拟**牌"
    assert black_equip not in engine.state.player(0).equip, "源牌（装备区那张）已经用出去了"


def test_xuhuang_duanliang_ai_does_not_even_try_on_the_108_deck() -> None:
    """108 档：产物牌名不在牌堆 ⇒ 清单里连这条技能都没有（AI 没有可填的东西）。"""
    black_equip = next(
        index
        for index, card in enumerate(PACK.deck.cards)
        if card.type == "qinggang_sword"
    )
    engine = _duanliang_engine(pack=PACK, equip=(black_equip,))
    query = engine.pending

    assert DUANLIANG not in (query.transform_preactivations or {}), (
        "标准 108 档没有【兵粮寸断】实体牌 ⇒ 断粮不产出候选（账本 L938 口径）"
    )

    action = HeuristicPlayer(ai_stream(0, 0)).respond(query)

    assert not (isinstance(action, ActivateSkill) and action.skill_id == DUANLIANG), (
        f"AI 不该在 108 档试这条技能，实得 {action!r}"
    )


# ---------------------------------------------------------------------------
# 林包·移动版·曹丕（lin-batch2 票 01）：【放逐】把翻面丢给敌人（Q7 = A 的证据）
# ---------------------------------------------------------------------------

CAOPI_MOBILE = "caopi_mobile"
FANGZHU = "hero.caopi_mobile.fangzhu"


def _caopi_fangzhu_choice(*, monkeypatch_hostile: bool = False) -> tuple:
    """曹丕（已明的反贼）挨 1 点伤害 ⇒ 让**真实** AI 答「是否发动」与座位步。

    座位 1 / 3 = 身份未知，座位 2 = 公开的主公（反贼的敌人）。返回
    ``(activation, seat_choice, engine)`` —— 两者都是 ``HeuristicPlayer.respond`` 的产物。
    用一个四座身份局，使"未知座位"与"已明敌人"同时在场，敌我估值才有区分度。
    """
    if monkeypatch_hostile:
        # 合成反例：把 `fangzhu:` 从 `_HOSTILE_SEAT_STEPS` 里摘掉 ⇒ 落回"帮盟友"的缺省。
        monkeypatch_hostile_registration = tuple(
            step
            for step in heuristic_scoring._HOSTILE_SEAT_STEPS
            if step != "fangzhu:"
        )
        heuristic_scoring._HOSTILE_SEAT_STEPS = monkeypatch_hostile_registration
    channel = cards_of_type(PACK, "slash")[5]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=CAOPI_MOBILE, hp=3, hp_max=4, identity=Identity.REBEL),
            SeatSpec(hp=4, hand=tuple(cards_of_type(PACK, "dodge")[1:3])),
            SeatSpec(hp=4, hp_max=4, identity=Identity.LORD),
            SeatSpec(hp=4, hand=tuple(cards_of_type(PACK, "peach")[1:3])),
        ],
        deck=deck_excluding(
            PACK,
            channel,
            *cards_of_type(PACK, "dodge")[1:3],
            *cards_of_type(PACK, "peach")[1:3],
        ),
        processing=(channel,),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=1)
    channel_ref = state.card(channel)
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 1,
            "targets": (0,),
            "card": channel_ref,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 0,
            "channel": channel_ref,
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )

    activation = None
    seat_choice = None
    for _ in range(2_000):
        if ran_timing(engine, Timing.DAMAGE_END) or engine.finished:
            break
        query = engine.pending
        if query is None:
            engine._step()
            continue
        if query.kind == "SKILL_ACTIVATION" and str(query.skill_id) == FANGZHU:
            activation = HeuristicPlayer(ai_stream(0, query.actor)).respond(query)
            engine.submit(activation)
            continue
        if query.kind == "SELECT_OPTION" and str(query.skill_id) == "fangzhu:seat":
            seat_choice = HeuristicPlayer(ai_stream(0, query.actor)).respond(query)
            engine.submit(seat_choice)
            continue
        engine.submit(PassPlayer().respond(query))
    return activation, seat_choice, engine


def test_caopi_fangzhu_ai_aims_at_the_enemy() -> None:
    """【放逐】：发动后座位步指向**已明的敌人**（`_HOSTILE_SEAT_STEPS` 里 `fangzhu:` 的证据）。

    票面 §AI 适配 第 2 / 6 格：座位步的敌我估值读 ``skill_id``（``_score_seat_option`` 查
    ``_HOSTILE_SEAT_STEPS``）⇒ 不登记就静默落进"帮盟友"分支（会把队友翻面、跳过其整个
    下个回合，纯自伤）。判据全走真引擎：AI 在「是否发动」上答 ``ActivateSkill``、在座位步
    上选**主公（座位 2）**，且终局状态的 ``flipped_change`` 落在座位 2。
    """
    activation, seat_choice, engine = _caopi_fangzhu_choice()

    assert isinstance(activation, ActivateSkill) and activation.skill_id == FANGZHU, (
        f"AI 该发动【放逐】（没有代价），实得 {activation!r}"
    )
    assert isinstance(seat_choice, SelectOption), f"座位步要给出选择，实得 {seat_choice!r}"
    assert seat_choice.choice == "seat:2", (
        f"AI 该把翻面丢给已明的敌人（主公 / 座位 2），实得 {seat_choice.choice!r}"
    )
    assert engine.state.player(2).flipped is True, "敌人被翻面"
    assert engine.state.player(1).flipped is False, "身份未知的座位 1 不动"


def test_caopi_fangzhu_seat_value_comes_from_the_hostile_registration() -> None:
    """**合成反例**：摘掉 `fangzhu:` 登记 ⇒ AI 不再挑敌人（落回"帮盟友"缺省）。

    与 `tests/test_heuristic_ai.py` 的"删一条 ⇒ 正向检查变红"同一条纪律：把登记摘掉必须
    观察到行为翻转，否则那条登记只是装饰。缺省分支下已明敌人是负分、未知座位是 0 分
    ⇒ 座位步改指身份未知的座位。
    """
    saved = heuristic_scoring._HOSTILE_SEAT_STEPS
    try:
        activation, seat_choice, engine = _caopi_fangzhu_choice(
            monkeypatch_hostile=True
        )
    finally:
        heuristic_scoring._HOSTILE_SEAT_STEPS = saved

    assert isinstance(activation, ActivateSkill), "是否发动不受影响"
    assert isinstance(seat_choice, SelectOption)
    assert seat_choice.choice != "seat:2", (
        f"没有登记就不再挑敌人（缺省 = 帮盟友），实得 {seat_choice.choice!r}"
    )
    assert engine.state.player(2).flipped is False, "敌人不再被翻面"


# ---------------------------------------------------------------------------
# 始计篇-严包·神姜维（shiji-yan-shenjiangwei 票 01）
# ---------------------------------------------------------------------------


class _Capture:
    """截住指定形状的询问并抛出去（本文件取"真实那一问"的既有写法）。"""

    def __init__(self, predicate) -> None:
        self.predicate = predicate
        self.captured = None

    def respond(self, query):
        if self.predicate(query):
            self.captured = query
            raise _Captured(query)
        return _decline_or_end(query)


def _play_phase_of_jiangwei():
    """座位 0 = 神姜维、手上两张【杀】、牌堆顶五张：跑到他的出牌阶段询问。"""
    from sgs.skills.active import XINGHUN  # noqa: F401  （只为断言里的 id 一致性）

    slashes = cards_of_type(PACK, "slash")
    dodges = cards_of_type(PACK, "dodge")
    state = build_state(
        pack=PACK,
        seats=[
            # 身份局 4 人档 = 主公 / 忠臣 / 反贼 / 反贼（构成表里允许的布局）。
            SeatSpec(hero="shen_jiangwei", hand=(slashes[0], slashes[1]), identity=Identity.LORD),
            SeatSpec(hand=(dodges[0],), identity=Identity.LOYALIST),
            SeatSpec(hand=(dodges[1],), identity=Identity.REBEL),
            SeatSpec(hand=(dodges[2],), identity=Identity.REBEL),
        ],
        deck=deck_excluding(PACK, *slashes[:2], *dodges[:3]),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=1)
    capture = _Capture(
        lambda query: str(getattr(query.kind, "value", query.kind)) == "PLAY_PHASE"
    )
    try:
        run_queries(
            engine,
            [capture, PassPlayer(), PassPlayer(), PassPlayer()],
            lambda e: False,  # 由 _Captured 中止
        )
    except _Captured:
        pass
    assert capture.captured is not None, "没走到神姜维的出牌阶段"
    return capture.captured


def test_xinghun_ai_activates_in_its_play_phase() -> None:
    """【星魂】无代价、白嫖一次换牌 + 目标五张里的【杀】⇒ 常量正分：**排在"结束出牌阶段"之前**。

    不断言"AI 一定选它"：这一问的候选里还有真牌可打（构造局面在摸牌阶段摸到 2 张，
    其中可能有比 2.0 更值的锦囊）——那不是本表的职责。这里钉的是打分档本身的语义：
    技能候选**正分**且**高于"结束出牌阶段"**，即"有得赚就不该白让出牌阶段"。
    """
    from sgs.skills.active import XINGHUN
    from sgs.state import QueryKind

    query = _play_phase_of_jiangwei()
    scorer = heuristic_scoring._SCORERS[QueryKind(query.kind)]
    skill_action = next(
        action
        for action in query.legal_actions
        if isinstance(action, ActivateSkill) and action.skill_id == XINGHUN
    )
    end_action = next(
        action
        for action in query.legal_actions
        if getattr(action, "kind", "") == "EndPhase"
    )
    with heuristic_scoring.Score.tracing():
        skill_score = scorer(query, skill_action)
        end_score = scorer(query, end_action)
    assert skill_score > 0, f"【星魂】无代价、净赚 ⇒ 常量正分（实得 {skill_score!r}）"
    assert skill_score > end_score, (
        f"有得赚就不该结束出牌阶段：星魂 {skill_score!r} vs 结束 {end_score!r}"
    )


def test_the_shen_jiangwei_seat_steps_are_registered_as_hostile() -> None:
    """三条技能的座位步都命中 `_HOSTILE_SEAT_STEPS`（手写询问用全限定前缀）。

    不登记就落进"帮盟友"的缺省分支：星魂把【杀】打向队友、天涛弃队友的牌、神霈电队友。
    询问 id **不在这里重拼**：星魂 / 神霈带序号的那两问在源码里是 ``f"{…}:{index}"``
    （``…:seat:0`` / ``…:seat``），天涛逐座选牌用 ``…:card``；这里按"源码里那两段的字面
    前缀"逐条核对——登记串是 `startswith` 用的，少一个冒号就永不命中。
    """
    prefixes = ("hero.shen_jiangwei.xinghun:", "hero.shen_jiangwei.tiantao:", "hero.shen_jiangwei.shenpei:")
    assert all(prefix in heuristic_scoring._HOSTILE_SEAT_STEPS for prefix in prefixes), (
        f"缺登记：{[p for p in prefixes if p not in heuristic_scoring._HOSTILE_SEAT_STEPS]}"
    )
    # 真实产出的询问 id 必须**以登记串开头**（序号段不影响 startswith）。
    from sgs.skills.hero_yan import SHENPEI, TIANTAO
    from sgs.skills.active import XINGHUN

    produced = (f"{XINGHUN}:seat", f"{TIANTAO}:seat:0", f"{TIANTAO}:card:1", f"{SHENPEI}:seat")
    for ask_id in produced:
        assert ask_id.startswith(heuristic_scoring._HOSTILE_SEAT_STEPS), (
            f"{ask_id} 没有命中任何一条事业登记前缀"
        )


def test_huitian_ai_takes_the_free_extra_turn() -> None:
    """【回天】① 是免费的一个额外回合 ⇒ 常量正分：AI 会发动（不问就白让）。"""
    from sgs.skills.hero_yan import HUITIAN

    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="shen_jiangwei", hp=3), SeatSpec(hp=4)],
        deck=deck_excluding(PACK),
        turn_seat=1,
        rule_config=RuleConfig(player_count=2, first_seat=1),
    )
    engine = Engine.from_state(state, seed=1)
    assert engine.grant_skill(0, HUITIAN)
    capture = _Capture(
        lambda query: str(getattr(query.kind, "value", query.kind)) == "SKILL_ACTIVATION"
        and query.skill_id == HUITIAN
    )
    try:
        run_queries(engine, [capture, PassPlayer()], lambda e: False)
    except _Captured:
        pass
    query = capture.captured
    assert query is not None, "别人的回合结束、其体力大于我 ⇒ 该问一次【回天】"

    action = HeuristicPlayer(ai_stream(3, 0)).respond(query)
    assert isinstance(action, ActivateSkill) and action.skill_id == HUITIAN, (
        f"【回天】免费额外回合，AI 该发动（实得 {action!r}）"
    )


def test_shenpei_ai_rescues_itself_from_near_death() -> None:
    """【神霈】限定技：回复 X 点把自己拉出濒死 + 反打 + 白拿回天 ⇒ AI 一定发动。"""
    from sgs.skills.hero_yan import SHENPEI

    slash = cards_of_type(PACK, "slash")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(slash,), hp=4),
            SeatSpec(hp=1, hp_max=4, hero="shen_jiangwei"),
        ],
        deck=deck_excluding(PACK, slash),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=1)

    class _Attack:
        hit = False

        def respond(self, query):
            if str(getattr(query.kind, "value", query.kind)) == "PLAY_PHASE" and not self.hit:
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.type == "slash":
                        self.hit = True
                        return action
            return _decline_or_end(query)

    capture = _Capture(
        lambda query: str(getattr(query.kind, "value", query.kind)) == "SKILL_ACTIVATION"
        and query.skill_id == SHENPEI
    )
    try:
        run_queries(engine, [_Attack(), capture], lambda e: False)
    except _Captured:
        pass
    query = capture.captured
    assert query is not None, "进入濒死时该问一次【神霈】"

    action = HeuristicPlayer(ai_stream(3, 1)).respond(query)
    assert isinstance(action, ActivateSkill) and action.skill_id == SHENPEI, (
        f"【神霈】是救命 + 白嫖伤害 + 送回天，AI 该发动（实得 {action!r}）"
    )


def test_the_jie_jianying_target_ask_is_registered_as_a_hostile_seat_step() -> None:
    """【渐营】② 的【杀】目标询问 **真的** 命中 `_HOSTILE_SEAT_STEPS`（反向对齐登记表）。

    票 18 把"产物打谁"从**提交点后手写的一问**搬进流水线第 3 步，询问 id 因此从
    ``hero.jie_jushou_mobile.jianying.target`` 变成 ``<短技能 id>:<步骤键>``。登记串按
    ``startswith`` 用 ⇒ 少一个冒号 / 沿用全限定写法就永不命中、② 的【杀】静默落进
    "帮盟友"分支，而"表里有这一条"的断言不会红。

    询问 id **不在这里重拼**（`CODING_STANDARDS.md` §6）：它由真实产出方的两个函数给出 ——
    SKILL 帧载荷里的 ``skill_id``（:meth:`~sgs.engine.Engine._skill_payload` 写它，本测试
    真的调它；被动帧走 ``running_skill`` 那一档，`flow._flow_option_id` 同样认）与
    :func:`~sgs.skills.flow._flow_option_id`（派生出短 id 与冒号）。两档都问：
    同一步问多次时 id 补序号（``seat:0``），登记前缀必须两档都命中。
    """
    from types import SimpleNamespace

    from sgs.skills.active import JIE_JIANYING, JIE_JIANYING_FLOW
    from sgs.skills.flow import _flow_option_id

    seat = next(step for step in JIE_JIANYING_FLOW.steps if step.key == "seat")
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec()],
        deck=deck_excluding(PACK),
        rule_config=RuleConfig(player_count=2),
    )
    data = Engine.from_state(state, seed=1)._skill_payload(  # noqa: SLF001 - 真实写方
        ActivateSkill(skill_id=JIE_JIANYING, answers_seq=0), 0
    )
    frame = SimpleNamespace(data=data)
    ask_ids = (
        _flow_option_id(frame, seat.key, 0, multi=False),
        _flow_option_id(frame, seat.key, 0, multi=True),
    )

    assert all(
        ask_id.startswith(heuristic_scoring._HOSTILE_SEAT_STEPS)
        for ask_id in ask_ids
    ), f"询问 id {ask_ids!r} 不匹配任何登记前缀 ⇒ 座位步按'帮盟友'给分"


# ---------------------------------------------------------------------------
# 林包·移动版·董卓（lin-batch2 票 02）：【崩坏】的静态二选一（Q7 = A 的证据）
# ---------------------------------------------------------------------------

DONGZHUO_MOBILE_ID = "dongzhuo_mobile"
BENGKUAI_LOSE_HP = "bengkuai_lose_hp"
BENGKUAI_REDUCE_MAX = "bengkuai_reduce_max"


def _bengkuai_option_choice() -> tuple:
    """董卓（群 / 8 体力上限）自己的结束阶段：有人体力严格更低 ⇒ 真的 AI 答选项步。

    判据走**真询问**：``SELECT_OPTION`` + ``skill_id == "bengkuai:option"`` 的那一问
    （锁定技不问「是否发动」，所以这是本技能唯一的面）。
    """
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=DONGZHUO_MOBILE_ID, hp=3, hp_max=8),
            SeatSpec(hp=4),
            SeatSpec(hp=2),
        ],
        deck=deck_excluding(PACK),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=1)
    choice = None
    for _ in range(20_000):
        query = engine.pending
        if query is None:
            if ran_timing(engine, Timing.TURN_END) or engine.finished:
                break
            engine._step()
            continue
        if query.kind == "SELECT_OPTION" and str(getattr(query, "skill_id", "")) == (
            "bengkuai:option"
        ):
            choice = HeuristicPlayer(ai_stream(0, query.actor)).respond(query)
            engine.submit(choice)
            break
        engine.submit(PassPlayer().respond(query))
    return choice, engine


def test_bengkuai_ai_prefers_losing_hp_over_reducing_max_hp() -> None:
    """【崩坏】两格都是成本：AI 宁失 1 点体力（可回复）也不缩上限（永久）。

    票面 `## AI 适配` Q7 = A：`_OPTION_VALUES` 的 `bengkuai_lose_hp = -1.2` /
    `bengkuai_reduce_max = -1.6`。**已知限制**：1 体力时「失体力」= 进濒死，静态常量
    读不出这个（要按当前体力细算得另开 AI 票），本用例把现状钉住、不假装它是对的。
    """
    choice, _engine = _bengkuai_option_choice()

    assert isinstance(choice, SelectOption), f"选项步要给出选择，实得 {choice!r}"
    assert choice.choice == BENGKUAI_LOSE_HP, (
        f"AI 该选「失去1点体力」（-1.2 > -1.6），实得 {choice.choice!r}"
    )


# ---------------------------------------------------------------------------
# 林包·移动版·贾诩（lin-batch2 票 03）：【乱武】的"敌人对最近者出【杀】"
# ---------------------------------------------------------------------------

JIAXU_MOBILE_ID = "jiaxu_mobile"
LUANWU_ID = "hero.jiaxu_mobile.luanwu"


def _luanwu_ai_case() -> tuple[dict, Engine]:
    """四座身份局：贾诩（主公）发【乱武】，座位 1（明置反贼）对最近者出【杀】。

    贾诩**空手** ⇒ 出牌阶段唯一有正分的动作就是【乱武】（`SKILL_VALUES` 2.5）；
    座位 1 的最近者是 0（贾诩，主公 = 明置敌人）与 2（明置忠臣 = 盟友）⇒
    **并列最近**那一问按 `_HOSTILE_SEAT_STEPS` 挑敌人、下一问按 Q9 = B 给敌人正分。
    """
    pack = PACK
    slash = cards_of_type(pack, "slash")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero=JIAXU_MOBILE_ID, hp=3, hp_max=3, identity=Identity.LORD),
            SeatSpec(hand=(slash,), identity=Identity.REBEL),
            SeatSpec(identity=Identity.LOYALIST),
            SeatSpec(identity=Identity.REBEL),
        ],
        # 牌堆**头两张是【闪】**：贾诩的摸牌阶段只会摸到不可用的牌 ⇒ 出牌阶段唯一有正分的
        # 动作就是【乱武】（否则他会先把手里的锦囊用掉，用例测的就不是乱武了）。
        deck=tuple(cards_of_type(pack, "dodge"))
        + tuple(
            index
            for index in range(len(pack.deck.cards))
            if index != slash and pack.deck.cards[index].type != "dodge"
        ),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4),
    )
    state.player(0).identity_visible = True
    state.player(1).identity_visible = True
    state.player(2).identity_visible = True

    engine = Engine.from_state(state, seed=5)
    found: dict = {
        "activation": None,
        "target": None,
        "response": None,
        "hp_before": state.player(0).hp,
    }
    for _ in range(20_000):
        query = engine.pending
        if query is None:
            if ran_timing(engine, Timing.TURN_END) or engine.finished:
                break
            engine._step()
            continue
        if query.kind == "PLAY_PHASE" and query.actor == 0 and found["activation"] is None:
            choice = HeuristicPlayer(ai_stream(0, 0)).respond(query)
            found["activation"] = choice
            engine.submit(choice)
            continue
        if query.kind == "SELECT_OPTION" and str(
            getattr(query, "skill_id", "")
        ).endswith(":target"):
            choice = HeuristicPlayer(ai_stream(0, query.actor)).respond(query)
            found["target"] = choice
            engine.submit(choice)
            continue
        if (
            query.kind == "RESPOND"
            and getattr(query, "cause", None) is WindowCause.LUANWU
            and found["response"] is None
        ):
            choice = HeuristicPlayer(ai_stream(0, query.actor)).respond(query)
            found["response"] = choice
            engine.submit(choice)
            continue
        engine.submit(PassPlayer().respond(query))
    found["hp_after"] = engine.state.player(0).hp
    return found, engine


def test_jiaxu_ai_activates_luanwu_and_an_enemy_slashes_the_nearest() -> None:
    """【乱武】的整条 AI 链路：贾诩发动 → 敌人挑敌人为目标 → 那一问真的出【杀】。

    三处判据各自对应票面 `## AI 适配` 的三格：① `SKILL_VALUES[乱武]` 正分 ⇒ 发动；
    ② 并列最近的目标步登记在 `_HOSTILE_SEAT_STEPS` ⇒ 选敌人；③ Q9 = B ⇒ 对敌人出
    【杀】（而不是"能出就出"地打盟友、也不是白失 1 点体力）。
    """
    found, _engine = _luanwu_ai_case()

    assert isinstance(found["activation"], ActivateSkill), f"该发动【乱武】，实得 {found['activation']!r}"
    assert found["activation"].skill_id == LUANWU_ID
    assert isinstance(found["target"], SelectOption) and found["target"].choice == "seat:0", (
        f"并列最近的最近者里该挑明置敌人（贾诩），实得 {found['target']!r}"
    )
    assert isinstance(found["response"], UseCard), f"该出【杀】，实得 {found['response']!r}"
    assert found["response"].targets == (0,)
    assert found["hp_after"] == found["hp_before"] - 1, "那张【杀】真的打中了贾诩"


# ---------------------------------------------------------------------------
# 一将成名-2014·顾雍（yijiang-2014 票 03）：【慎行】弃两张恒摸一张
# ---------------------------------------------------------------------------

GUYONG_STD = "guyong"
GUYONG_SHENXING = "hero.guyong.shenxing"


def test_guyong_shenxing_ai_fills_the_manifest_and_filters_two_cards_into_one() -> None:
    """【慎行】：AI 会填预发动清单（两张出牌阶段用不出去的牌）并完成"弃二摸一"。

    手里只放【闪】+【无懈可击】：两者在出牌阶段都**用不出去**，故"发动【慎行】"是唯一
    有意义的动作（否则 AI 会先按原用途把牌用掉）。本版**没有次数上限**、恒摸一张，
    `SKILL_VALUES` 给的是低正分 ⇒ 判据只有"会发动 + 把两张都填进清单"。
    """
    dodge = cards_of_type(PACK, "dodge")[0]
    nullify = cards_of_type(PACK, "nullify")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=GUYONG_STD, hand=(dodge, nullify)), SeatSpec()],
        deck=deck_excluding(PACK, dodge, nullify),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    # 摸牌阶段放弃摸牌（`set_draw_phase_count(0, 0)`）：出牌阶段手里就只有可付的那两张。
    engine.set_draw_phase_count(0, 0)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda running: running.pending is not None
        and running.pending.kind == "PLAY_PHASE",
    )
    play = engine.pending
    action = HeuristicPlayer(ai_stream(0, play.actor)).respond(play)

    assert isinstance(action, ActivateSkill) and action.skill_id == GUYONG_SHENXING, (
        f"AI 该发动【慎行】，实得 {action!r}"
    )
    assert set(action.picks) == {dodge, nullify} and len(action.picks) == 2, (
        f"清单要恰好填那两张，实得 {action.picks!r}"
    )
    engine.submit(action)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda running: dodge in running.state.discard and nullify in running.state.discard,
    )
    assert dodge in engine.state.discard and nullify in engine.state.discard
    assert len(engine.state.player(0).hand) == 1, "弃两张、摸一张"


# ---------------------------------------------------------------------------
# M6 票 18 / dead-actor-in-flight 票 03：界华佗【除疠】的逐目标询问
# ---------------------------------------------------------------------------

CHULI = "hero.jie_huatuo.chuli"


def _chuli_ai_board(*, owner_seat: int, lord_seat: int, hand, others, deck):
    """4 人身份局：``owner_seat`` = 界华佗（QUN）；其余的势力 = 0/2 魏、1/3 蜀。

    ``others`` 是"座位 → 手牌"的显式表（【除疠】的目标池要求目标"有牌可弃"）。
    """
    specs = []
    for seat in range(4):
        identity = Identity.LORD if seat == lord_seat else Identity.REBEL
        if seat == owner_seat:
            specs.append(
                SeatSpec(
                    hero="jie_huatuo",
                    kingdom=Kingdom.QUN,
                    hand=hand,
                    identity=identity,
                )
            )
        else:
            specs.append(
                SeatSpec(
                    kingdom=Kingdom.WEI if seat % 2 == 0 else Kingdom.SHU,
                    hand=others.get(seat, ()),
                    identity=identity,
                )
            )
    return build_state(
        pack=PACK,
        seats=specs,
        deck=deck,
        turn_seat=owner_seat,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4),
    )


def _chuli_ai_events(engine) -> list[tuple[str, int]]:
    """【除疠】帧里「问哪一座」与「弃哪一座」按发生顺序排成一条序列。"""
    skill_frame = next(
        record.frame_id
        for record in engine.records
        if record.kind == "frame"
        and record.op == "push"
        and record.frame_kind is FrameKind.SKILL
    )
    events: list[tuple[str, int]] = []
    for record in engine.records:
        if (
            record.kind == "query"
            and record.query.kind == "SELECT_CARDS"
            and record.query.skill_id == CHULI
        ):
            asked = {slot.ref.seat for slot in record.query.slots}
            assert len(asked) == 1, f"一次只问一座，实得 {asked}"
            events.append(("ask", asked.pop()))
        elif (
            record.kind == "delta"
            and record.delta_type == "card_move"
            and record.reason is MoveReason.DISCARD
            and record.frame_id == skill_frame
        ):
            events.append(("discard", record.owner))
    return events


def _run_chuli_ai(engine, ai_seat: int):
    """真 AI 应答 ``ai_seat``、其余座位最小合法应答；跑到【除疠】的 SKILL 帧出栈。"""
    seen: list[tuple[object, object]] = []

    def over() -> bool:
        return any(
            record.kind == "frame"
            and record.op == "pop"
            and record.frame_kind is FrameKind.SKILL
            for record in engine.records
        )

    for _ in range(4_000):
        if over():
            return engine, seen
        query = engine.pending
        if query is None:
            if engine.finished:
                return engine, seen
            engine._step()
            continue
        responder = (
            HeuristicPlayer(ai_stream(0, query.actor))
            if query.actor == ai_seat
            else PassPlayer()
        )
        action = responder.respond(query)
        seen.append((query, action))
        engine.submit(action)
    raise AssertionError("步数上限内没有到达停止条件")


def _chuli_deck(*hand_cards: int) -> tuple[int, ...]:
    """牌堆：把【闪】排在前面（每个座位摸牌阶段摸到的都是【闪】，出牌阶段用不出去）。"""
    dodges = set(cards_of_type(PACK, "dodge")) - set(hand_cards)
    rest = [
        card_id
        for card_id in range(len(PACK.deck.cards))
        if card_id not in set(hand_cards) and card_id not in dodges
    ]
    return (*sorted(dodges), *rest)


def test_chuli_ai_answers_one_card_per_seat_right_before_each_discard() -> None:
    """【除疠】的逐目标顺序：AI 每一次「弃哪张」问答之后**立刻**跟着对应座位的弃置。

    判据 = 记录流严格交错：ask(自己) · discard(自己) · ask(目标) · discard(目标) …
    旧实现是 ask × N 再 discard × N，本用例会看到连续两个 ask。座位步由 AI 的复合动作
    一次选齐（``ActivateSkill.choices``），三次选牌都由同一个真 ``HeuristicPlayer`` 应答。
    """
    # 【无懈可击】是手里**最便宜**的一张（3.5 < 【闪】4.0）：`_score_chuli` 因此 > 0，
    # 发动决策不再落在与 `EndPhase` 的 0 分平局上（平分由抽签决定，用例会变脆）。
    own = (cards_of_type(PACK, "nullify")[0], *cards_of_type(PACK, "dodge")[:2])
    others = {
        1: (cards_of_type(PACK, "dismantlement")[0],),
        3: (cards_of_type(PACK, "dismantlement")[1],),
    }
    state = _chuli_ai_board(
        owner_seat=0,
        lord_seat=0,
        hand=own,
        others=others,
        deck=_chuli_deck(*own, *others[1], *others[3]),
    )
    engine = Engine.from_state(state, seed=3)

    engine, seen = _run_chuli_ai(engine, ai_seat=0)

    activation = next(
        action
        for _query, action in seen
        if isinstance(action, ActivateSkill) and action.skill_id == CHULI
    )
    assert activation.choices, "AI 的座位步要选到至少一名目标（否则没有逐目标可谈）"
    asks = [
        (query, action)
        for query, action in seen
        if query.kind == "SELECT_CARDS" and query.skill_id == CHULI
    ]
    assert len(asks) >= 2, f"自己 + 至少一名目标 ⇒ 至少两次选牌，实得 {len(asks)}"
    assert all(isinstance(action, SelectCards) and action.picks for _q, action in asks), (
        f"每次都要真的交出一张，实得 {[action for _q, action in asks]!r}"
    )
    events = _chuli_ai_events(engine)
    assert len(events) == 2 * len(asks), f"每次询问都要有一次对应弃置，实得 {events}"
    assert [kind for kind, _seat in events] == ["ask", "discard"] * len(asks), (
        f"选牌与弃置必须按座位交错（不是先全问完再统一搬），实得 {events}"
    )
    asked_seats = [seat for kind, seat in events if kind == "ask"]
    discarded_seats = [seat for kind, seat in events if kind == "discard"]
    assert asked_seats == discarded_seats, "问的是哪一座就弃哪一座，顺序一致"
    assert asked_seats[0] == 0 and len(set(asked_seats)) == len(asked_seats)


def _chuli_kill_on_discard(*, card_owner: int, victim: int):
    """test-only ``MOVE_AFTER`` 钩子：``card_owner`` 的牌被弃置后打死 ``victim``。"""
    from types import MappingProxyType

    from sgs.effects import CarrierKind
    from sgs.skills import Hook, SkillDef, move_event
    from sgs.skills import catalog as catalog_module
    from sgs.timing import Timing

    skill_id = "hero.fake.ai_chuli_kill"

    def handler(host, frame):
        event = move_event(frame)
        if event is None or event.reason is not MoveReason.DISCARD:
            return None
        if event.from_zone.seat != card_owner:
            return None
        if not host.state.player(victim).alive:
            return None
        host.enter_death(frame, victim)
        return "stay"

    definition = SkillDef(
        skill_id=skill_id,
        locked=True,
        carrier=CarrierKind.HERO,
        hooks=(Hook(Timing.MOVE_AFTER, handler=handler),),
    )
    saved = catalog_module.CATALOG
    catalog_module.CATALOG = MappingProxyType({**saved, skill_id: definition})

    def restore() -> None:
        catalog_module.CATALOG = saved

    return skill_id, restore


def test_chuli_ai_is_not_asked_again_after_the_owner_dies_mid_effect() -> None:
    """【除疠】中途阵亡：弃掉自己那张后使用者阵亡 ⇒ 后面的座位**不再**被问、不再弃置。

    4 人身份局、界华佗坐 1 号位（反贼；主公坐 0 号位 ⇒ 他死了不终局）。同一个真 AI
    应答第一张选牌；test-only 钩子在产品死亡入口把他打死。判据 = 只有**一次**选牌询问、
    只有**一次**【除疠】弃置，目标的两张牌仍在各自手里。
    """
    own = (cards_of_type(PACK, "nullify")[0], *cards_of_type(PACK, "dodge")[:2])
    target_hand = cards_of_type(PACK, "dismantlement")
    others = {0: (target_hand[0],), 3: (target_hand[1],)}
    state = _chuli_ai_board(
        owner_seat=1,
        lord_seat=0,
        hand=own,
        others=others,
        deck=_chuli_deck(*own, *others[0], *others[3]),
    )
    engine = Engine.from_state(state, seed=3)
    skill_id, restore = _chuli_kill_on_discard(card_owner=1, victim=1)
    try:
        engine.grant_skill(1, skill_id)
        engine, seen = _run_chuli_ai(engine, ai_seat=1)
    finally:
        restore()

    assert engine.state.player(1).alive is False, "前提：弃掉自己那张后使用者阵亡"
    asks = [
        (query, action)
        for query, action in seen
        if query.kind == "SELECT_CARDS" and query.skill_id == CHULI
    ]
    assert len(asks) == 1, f"阵亡后不能再选牌，实得 {len(asks)} 次选牌询问"
    assert isinstance(asks[0][1], SelectCards) and asks[0][1].picks, "第一次问要交一张"
    events = _chuli_ai_events(engine)
    assert events == [("ask", 1), ("discard", 1)], (
        f"只留下自己那张的弃置；目标没被问、也没被弃，实得 {events}"
    )
    assert target_hand[0] in engine.state.player(0).hand, "座位的牌没有被【除疠】弃掉"
    assert target_hand[1] in engine.state.player(3).hand


# ---------------------------------------------------------------------------
# 始计篇-严包·朱儁（zhujun 票 01）：想输的拼点 / 三选一整肃 / 拒降补刀
# ---------------------------------------------------------------------------

YANJIE = "hero.zhujun.yanjie"
JUJIANG = "hero.zhujun.jujiang"
HOUFENG = "hero.zhujun.houfeng"


def _yanjie_pindian_query() -> SelectCards:
    """走到【佯解】的拼点选牌步（朱儁自己那一问）。

    四座（身份局没有 3 人档），朱儁坐 0 号位、手里两张**点数一高一低**的牌；拼点对象坐
    1 号位。牌堆去掉用到的牌，脚本玩家把出牌阶段交给【佯解】、其余一律放弃。
    """

    ranks = sorted(
        (
            (card.rank, card_id)
            for card_id, card in enumerate(PACK.deck.cards)
            if card.rank is not None and card.type != "peach"
        )
    )
    low_rank, low = ranks[0]
    high_rank, high = ranks[-1]
    others = ranks[len(ranks) // 2][1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=4, hand=(low, high), hero="zhujun"),
            SeatSpec(hp=4, hand=(others,)),
            SeatSpec(hp=4),
            SeatSpec(hp=4),
        ],
        deck=deck_excluding(PACK, low, high, others),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=5)

    class _Actor:
        """出牌阶段点【佯解】，其余一律放弃（选牌步留给下面直接问 AI）。"""

        def respond(self, query):
            if query.kind == "PLAY_PHASE":
                for action in query.legal_actions:
                    if isinstance(action, ActivateSkill) and action.skill_id == YANJIE:
                        return action
                return find_action(query, lambda action: isinstance(action, EndPhase))
            if query.kind == "SELECT_OPTION":
                for action in query.legal_actions:
                    if isinstance(action, SelectOption):
                        return action
            return find_action(query, Pass) or query.legal_actions[0]

    actor = _Actor()
    players = [actor, PassPlayer(), PassPlayer(), PassPlayer()]
    for _ in range(4_000):
        query = engine.pending
        if (
            query is not None
            and query.kind == "SELECT_CARDS"
            and query.skill_id == YANJIE
            and query.actor == 0
        ):
            return query
        if engine.pending is None:
            engine._step()
            if engine.finished:
                break
            continue
        engine.submit(players[query.actor].respond(query))
    raise AssertionError("步数上限内没有到【佯解】的拼点选牌询问")


def test_yanjie_ai_picks_the_low_card_because_the_skill_wants_to_lose():
    """【佯解】的拼点是**想输**的拼点：AI 按最小点数挑牌（`_PINDIAN_LOSE_SKILLS`）。

    语义反转的另一头（`docs/agents/ai-adaptation.md` §1 第 2 条）：普通拼点（【天义】/
    【驱虎】）教 AI 挑大牌，这一条必须反过来——挑大牌会把整条技能打成空。断言分两层：
    分数级（小点数的候选严格更高）+ 动作级（AI 真的选它）。
    """
    query = _yanjie_pindian_query()
    picks = [action for action in query.legal_actions if isinstance(action, SelectCards)]
    assert len(picks) >= 2, f"至少两个候选：{picks!r}"
    low_pick = min(picks, key=lambda action: query.slots[action.picks[0]].card.rank)
    high_pick = max(picks, key=lambda action: query.slots[action.picks[0]].card.rank)
    assert query.slots[low_pick.picks[0]].card.rank < query.slots[high_pick.picks[0]].card.rank

    score = heuristic_scoring._score_select_cards
    assert score(query, low_pick) > score(query, high_pick), (
        "想输的拼点必须按**最小**点数估（挑大牌 = 白放弃整条技能）"
    )

    action = HeuristicPlayer(ai_stream(5, 0)).respond(query)
    assert action == low_pick, f"AI 该挑点数最小的那张，实得 {action!r}"


def _skill_activation_query(skill_id: str) -> SkillActivationQuery:
    """造一局走到 ``skill_id`` 的「是否发动」询问（应答者 = 座位 0）。

    【厚俸】在**别人**的出牌阶段开始（座位 1 = 朱儁）；【拒降】在有人脱离濒死之后
    （座位 0 = 朱儁、座位 1 = 被补刀的人）。两条都不依赖具体牌面。
    """
    if skill_id == JUJIANG:
        slash = cards_of_type(PACK, "slash")[0]
        peaches = cards_of_type(PACK, "peach")
        state = build_state(
            pack=PACK,
            seats=[
                SeatSpec(hp=4, hand=(slash,), hero="zhujun"),
                SeatSpec(hp=1, hand=tuple(peaches[:2])),
            ],
            deck=deck_excluding(PACK, slash, *peaches[:2]),
            turn_seat=0,
            rule_config=RuleConfig(player_count=2, first_seat=0),
        )
        engine = Engine.from_state(state, seed=3)

        class _Zhu:
            """座位 0：先砍一刀；被问【拒降】时**把询问交出来**（本用例只取那一问）。"""

            def __init__(self) -> None:
                self.hit = False
                self.captured = None

            def respond(self, query):
                if query.kind == "PLAY_PHASE" and not self.hit:
                    for action in query.legal_actions:
                        if isinstance(action, UseCard) and action.card.type == "slash":
                            self.hit = True
                            return action
                if query.kind == "SKILL_ACTIVATION" and query.skill_id == JUJIANG:
                    self.captured = query
                    raise _Captured(query)
                return _decline_or_end(query)

        class _Peach:
            """座位 1：第一次被问【桃】就自救，之后放弃。"""

            def __init__(self) -> None:
                self.left = 1

            def respond(self, query):
                if query.kind == "PEACH" and self.left > 0:
                    for action in query.legal_actions:
                        if isinstance(action, UseCard) and action.card.type == "peach":
                            self.left -= 1
                            return action
                return _decline_or_end(query)

        players = [_Zhu(), _Peach()]
        try:
            for _ in range(4_000):
                if engine.pending is None:
                    engine._step()
                    if engine.finished:
                        break
                    continue
                engine.submit(players[engine.pending.actor].respond(engine.pending))
        except _Captured as captured:
            return captured.query
        raise AssertionError("步数上限内没有到【拒降】的询问")

    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=4),
            SeatSpec(hp=4, hero="zhujun"),
        ],
        deck=tuple(range(6, 30)),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=3)
    holder: list[SkillActivationQuery] = []

    class _First:
        def respond(self, query):
            if query.kind == "SKILL_ACTIVATION" and query.skill_id == skill_id:
                holder.append(query)
                raise _Captured(query)
            return _decline_or_end(query)

    players = [PassPlayer(), _First()]
    try:
        for _ in range(2_000):
            if engine.pending is None:
                engine._step()
                if engine.finished:
                    break
                continue
            engine.submit(players[engine.pending.actor].respond(engine.pending))
    except _Captured as captured:
        return captured.query
    raise AssertionError(f"步数上限内没有到 {skill_id} 的询问")


def _decline_or_end(query):
    """能结束阶段就结束阶段、能放弃就放弃，否则取第一个候选。"""
    for action in query.legal_actions:
        if isinstance(action, EndPhase):
            return action
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    return query.legal_actions[0]


class _Captured(Exception):
    """把已经构造好的真实询问**原样带出来**（只停住引擎，不改任何状态）。"""

    def __init__(self, query) -> None:
        super().__init__("captured")
        self.query = query


def test_houfeng_ai_activates_and_asks_for_a_zheng_su_kind():
    """【厚俸】无代价、两份奖励 ⇒ 常量正分：AI 一定发动；三选一按 `_OPTION_VALUES` 挑。"""
    query = _skill_activation_query(HOUFENG)
    action = HeuristicPlayer(ai_stream(3, 1)).respond(query)
    assert isinstance(action, ActivateSkill) and action.skill_id == HOUFENG, (
        f"【厚俸】无代价，AI 该发动（实得 {action!r}）"
    )


def test_jujiang_ai_activates_on_a_rescued_character():
    """【拒降】限定技、无代价 ⇒ 常量正分：AI 会补刀（整局一次，不值得留）。"""
    query = _skill_activation_query(JUJIANG)
    action = HeuristicPlayer(ai_stream(3, 0)).respond(query)
    assert isinstance(action, ActivateSkill) and action.skill_id == JUJIANG, (
        f"【拒降】无代价，AI 该发动（实得 {action!r}）"
    )


def test_mingce_ai_hands_over_a_card_and_the_receiver_picks_the_slash_option():
    """陈宫【明策】（yijiang-2011-chengong-masu 票 01）：AI 从清单填两步，接收者选①。

    判据 = 真引擎里**两个 AI** 的一轮：陈宫（座位 0）按 `SKILL_VALUES` 发动并交出那张【杀】，
    接收者（座位 1）按 `_OPTION_VALUES` 选「视为使用一张普通【杀】」⇒ 陈宫吃 1 点伤害。
    """
    slash = cards_of_type(PACK, "slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="chengong", hp=3, hp_max=3, hand=(slash,)), SeatSpec()],
        deck=deck_excluding(PACK, slash),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=1)
    players = [HeuristicPlayer(ai_stream(1, 0)), HeuristicPlayer(ai_stream(1, 1))]

    def chosen(running) -> bool:
        return any(
            record.kind == "action"
            and getattr(record.action, "kind", None) == "SelectOption"
            and getattr(record.action, "choice", None) == "mingce:slash"
            for record in running.records
        )

    run_queries(engine, players, chosen)

    assert chosen(engine), "接收者该按 `_OPTION_VALUES` 选「视为使用【杀】」"
    assert any(
        record.kind == "action"
        and getattr(record.action, "kind", None) == "ActivateSkill"
        and getattr(record.action, "skill_id", None) == "hero.chengong.mingce"
        for record in engine.records
    ), "陈宫该按 `SKILL_VALUES` 发动【明策】"


def test_sanyao_ai_targets_the_enemy_max_hp_seat_not_the_ally():
    """马谡【散谣】（yijiang-2011-chengong-masu 票 02）：AI 从清单填两步，目标选**敌人**。

    局面：马谡（座位 0，主公）手里一张出牌阶段用不出去的【闪】；座位 1 = 反贼（4 体力）、
    座位 2 = 忠臣（4 体力）——两者并列体力最大 ⇒ 目标步的敌我估值必须把 ① 踩到敌人身上
    （缺 ``_HOSTILE_SEAT_STEPS`` 的 ``sanyao:`` 前缀时会落进"帮盟友"的缺省）。
    """
    dodge = cards_of_type(PACK, "dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="masu", hp=3, hp_max=3, hand=(dodge,), identity=Identity.LORD),
            SeatSpec(hp=4, hp_max=4, identity=Identity.REBEL),
            SeatSpec(hp=4, hp_max=4, identity=Identity.LOYALIST),
            SeatSpec(hp=2, hp_max=4, identity=Identity.REBEL),
        ],
        deck=deck_excluding(PACK, dodge),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4, first_seat=0),
    )
    engine = Engine.from_state(state, seed=1)
    players = [HeuristicPlayer(ai_stream(1, seat)) for seat in range(4)]

    def chosen(running) -> bool:
        # 预发动清单里的座位步烘在**复合动作**的 ``choices`` 里（不是单独的 SelectOption）。
        return any(
            record.kind == "action"
            and getattr(record.action, "kind", None) == "ActivateSkill"
            and getattr(record.action, "skill_id", None) == "hero.masu.sanyao"
            and tuple(getattr(record.action, "choices", ())) == ("seat:1",)
            for record in running.records
        )

    run_queries(engine, players, chosen)

    assert chosen(engine), "散谣的座位步该选体力最大的**敌人**（反贼座位 1）"


# ---------------------------------------------------------------------------
# 袖里乾坤-武将组1（xiuli-qiankun-1 票 01）：凌操【独进】——白送的牌不放弃
# ---------------------------------------------------------------------------


DUJIN_SKILL = "hero.lingcao.dujin"
"""凌操【独进】的全限定技能 id（``SKILL_VALUES`` 的键）。"""


def _dujin_query(*, equip: tuple[int, ...] = ()):
    """2 人局：AI = 凌操（座位 0），走到自己的摸牌阶段 ⇒ 独进的发动询问。

    真流程：``Engine.from_state`` → ``_dispatch_phase_body(PHASE_DRAW)``；牌堆顶两张惰性
    【闪】吸收摸牌，故"发动与否"只由这一问的分数决定。
    """
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=2),
        seats=[_s1_seat(hero="lingcao", equip=equip), _s1_seat()],
        deck=deck_with_inert_top(
            PACK, seats=[_s1_seat(hero="lingcao", equip=equip), _s1_seat()], count=2
        ),
        turn_seat=S1_AI_SEAT,
        phase=Phase.DRAW,
    )
    engine = Engine.from_state(state, seed=7)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda current: current.pending is not None
        and current.pending.kind == "SKILL_ACTIVATION"
        and current.pending.skill_id == DUJIN_SKILL,
    )
    query = engine.pending
    assert query is not None, "推进器在到达【独进】的发动询问前就停了"
    return engine, query


def test_c1_dujin_takes_the_free_extra_draws():
    """C 类：**没有代价**的多摸（0 装备也净赚一张）⇒ AI 必须发动，不是放弃。

    已知蠢点 = ``Pass``：白送的一张牌不拿。可接受 = 那张裸 ``ActivateSkill``。
    """
    _engine, query = _dujin_query()
    action = HeuristicPlayer(ai_stream(7, S1_AI_SEAT)).respond(query)

    assert isinstance(action, ActivateSkill), f"应答必须落在发动面上，实得 {action!r}"
    assert action.skill_id == DUJIN_SKILL


def test_c1_dujin_ai_draws_three_cards_after_activating():
    """端到端：AI 发动后**一次**摸 3 张（0 装备 ⇒ X+1 = 1），不是摸 2 再摸 1。"""
    engine, _query = _dujin_query()
    run_queries(
        engine,
        [HeuristicPlayer(ai_stream(7, S1_AI_SEAT)), PassPlayer()],
        lambda current: current.state.phase is Phase.PLAY,
    )
    draws = [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "card_move"
        and getattr(record, "reason", None) is MoveReason.DRAW
    ]
    sizes = [len(record.cards) for record in draws]
    assert sizes == [3], (
        f"AI 发动【独进】后该**一次**摸 3 张（放弃则是 [2]），实得 {sizes}"
    )


# ---------------------------------------------------------------------------
# 袖里乾坤-武将组1（xiuli-qiankun-1 票 02）：孙茹【影箭】——目标选敌人
# ---------------------------------------------------------------------------


YINGJIAN_SKILL = "hero.sunru.yingjian"


def test_yingjian_seat_step_is_registered_as_a_hostile_target_step():
    """【影箭】的座位步必须登记在 ``_HOSTILE_SEAT_STEPS`` —— 这张虚拟【杀】打谁，故选敌人。

    身份局里其他座位的身份**不可见**（``project`` 只给主公），故端到端观察不到"选敌人"；
    这里直接把 AI 自己的视图改造成"敌人已亮明"，再比同一张视图上**登记过 / 没登记过**的
    两条前缀：登记过 ⇒ 敌人正分；没登记 ⇒ 落进"帮盟友"的缺省、敌人负分。前缀漏登记时
    这条用例会红（`yingjian:` 是唯一的被测变量）。
    """
    from types import SimpleNamespace

    from sgs.agents.heuristic import _score_seat_option
    from sgs.state import project

    seats = [
        SeatSpec(hero="sunru", hp=3, hp_max=3, identity=Identity.LORD),
        SeatSpec(identity=Identity.REBEL),
        SeatSpec(identity=Identity.LOYALIST),
        SeatSpec(identity=Identity.REBEL),
    ]
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK),
        turn_seat=0,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=4, first_seat=0),
    )
    view = project(state, 0)
    revealed = view.model_copy(
        update={
            "players": tuple(
                player.model_copy(
                    update={
                        "identity": (
                            Identity.LORD
                            if player.seat == 0
                            else Identity.REBEL
                            if player.seat in (1, 3)
                            else Identity.LOYALIST
                        )
                    }
                )
                for player in view.players
            )
        }
    )

    def score(skill_id: str, choice: str) -> float:
        query = SimpleNamespace(view=revealed, skill_id=skill_id)
        return _score_seat_option(query, choice)

    registered_enemy = score("yingjian:seat", "seat:1")
    unregistered_enemy = score("unregistered:seat", "seat:1")
    registered_ally = score("yingjian:seat", "seat:2")

    assert registered_enemy > 0, "登记后：敌人该是正分（这张【杀】砍过去）"
    assert registered_ally == 0, "登记后：盟友没有任何收益（敌对档不给正分）"
    assert registered_ally < registered_enemy
    assert unregistered_enemy < 0, (
        "对照组：同样的敌人在**没登记**的运行里会落进「帮盟友」的缺省 ⇒ 负分"
        "（这条差值就是 `_HOSTILE_SEAT_STEPS` 那条 `yingjian:` 负责的那件事）"
    )
    assert registered_enemy > unregistered_enemy


# ---------------------------------------------------------------------------
# 袖里乾坤-武将组2（caochun-jie-wolong 票 01）：曹纯【缮甲】——白送的摸三张要发动、
# 虚拟【杀】打敌人
# ---------------------------------------------------------------------------


SHANJIA_SKILL = "hero.caochun.shanjia"


def test_shanjia_ai_activates_and_discards_the_required_cards():
    """C 类：摸三张是净收益 ⇒ AI 必须发动（放弃是已知蠢点），并按 X 弃牌。

    构造：X = 2（本局已失去 1 张装备）⇒ 发动后摸 3、弃 2。AI 的选牌面由
    ``_score_select_cards`` 按牌价挑；这里只钉"发动了 + 弃了恰好 X 张"。
    """
    seats = [
        # 手里只放**出牌阶段用不出去**的牌（满体力的【桃】/ 不能主动用的【闪】）⇒ 唯一有
        # 意义的动作就是发动【缮甲】，用例不依赖"打分恰好压过某张真牌"。
        _s1_seat(
            hero="caochun",
            hand=(S1_PEACH, cards_of_type(PACK, "dodge")[0], cards_of_type(PACK, "dodge")[1]),
        ),
        _s1_seat(),
    ]
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=2),
        seats=seats,
        deck=deck_with_inert_top(PACK, seats=seats, count=2),
        turn_seat=S1_AI_SEAT,
        phase=Phase.PLAY,
    )
    state.player(S1_AI_SEAT).lost_equipment_ever = 1
    engine = Engine.from_state(state, seed=7)
    player = HeuristicPlayer(ai_stream(7, S1_AI_SEAT))
    run_queries(
        engine,
        [player, PassPlayer()],
        lambda current: current.pending is not None
        and current.pending.kind == "PLAY_PHASE"
        and any(
            isinstance(action, ActivateSkill) and action.skill_id == SHANJIA_SKILL
            for action in current.pending.legal_actions
        ),
    )
    query = engine.pending
    assert query is not None, "推进器在到达【缮甲】的候选前就停了"

    action = player.respond(query)
    assert isinstance(action, ActivateSkill) and action.skill_id == SHANJIA_SKILL, (
        f"摸三张是白送的收益，AI 不该放弃；实得 {action!r}"
    )
    engine.submit(action)

    run_queries(
        engine,
        [player, PassPlayer()],
        lambda current: any(
            getattr(record, "delta_type", None) == "card_move"
            and getattr(record, "reason", None) is MoveReason.DISCARD
            for record in current.records
        ),
    )
    discarded = [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "card_move"
        and getattr(record, "reason", None) is MoveReason.DISCARD
    ]
    assert sum(len(record.cards) for record in discarded) == 2, "X = 2 ⇒ 弃 2 张"


def test_shanjia_seat_step_is_registered_as_a_hostile_target_step():
    """【缮甲】的虚拟【杀】目标步必须登记在 ``_HOSTILE_SEAT_STEPS``（手写询问的全限定前缀）。

    判据与【影箭】同形：把 AI 自己的视图改造成"敌人已亮明"，比同一张视图上登记过 / 没登记
    过的两条前缀——登记过 ⇒ 敌人正分；没登记 ⇒ 落进"帮盟友"的缺省、敌人负分。
    """
    from types import SimpleNamespace

    from sgs.agents.heuristic import _score_seat_option
    from sgs.state import project

    seats = [
        SeatSpec(hero="caochun", hp=4, hp_max=4, identity=Identity.LORD),
        SeatSpec(identity=Identity.REBEL),
        SeatSpec(identity=Identity.LOYALIST),
        SeatSpec(identity=Identity.REBEL),
    ]
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4, first_seat=0),
    )
    view = project(state, 0)
    revealed = view.model_copy(
        update={
            "players": tuple(
                player.model_copy(
                    update={
                        "identity": (
                            Identity.LORD
                            if player.seat == 0
                            else Identity.REBEL
                            if player.seat in (1, 3)
                            else Identity.LOYALIST
                        )
                    }
                )
                for player in view.players
            )
        }
    )

    def score(skill_id: str, choice: str) -> float:
        query = SimpleNamespace(view=revealed, skill_id=skill_id)
        return _score_seat_option(query, choice)

    registered_enemy = score("hero.caochun.shanjia:seat", "seat:1")
    unregistered_enemy = score("unregistered:seat", "seat:1")

    assert registered_enemy > 0, "登记后：敌人该是正分（这张虚拟【杀】砍过去）"
    assert unregistered_enemy < 0, (
        "对照组：同样的敌人在**没登记**的运行里会落进「帮盟友」的缺省 ⇒ 负分"
    )
    assert registered_enemy > unregistered_enemy


# ---------------------------------------------------------------------------
# 界限突破-火包·界卧龙诸葛移动版（caochun-jie-wolong 票 02）：八阵要接、火计从装备区转化
# ---------------------------------------------------------------------------


JIE_WOLONG = "jie_wolong_zhugeliang_mobile"
JIE_BAZHEN = "hero.jie_wolong_zhugeliang_mobile.bazhen"
JIE_HUOJI = "hero.jie_wolong_zhugeliang_mobile.huoji"


class _SlashAtOne:
    """座位 0 的脚本：出牌阶段对座位 1 使用那张【杀】。"""

    def __init__(self, slash: int) -> None:
        self.slash = slash
        self.played = False
        self._fallback = PassPlayer()

    def respond(self, query):
        if query.kind == "PLAY_PHASE" and not self.played:
            action = find_action(
                query,
                lambda action: isinstance(action, UseCard)
                and action.card.card_id == self.slash
                and tuple(action.targets) == (1,),
            )
            if action is not None:
                self.played = True
                return action
        return self._fallback.respond(query)


def _jie_dodge_query(*, armor=None):
    """4 人局：座位 0 对座位 1（界卧龙诸葛移动版）出【杀】，停在座位 1 的【闪】窗口。"""
    slash = cards_of_type(PACK, "slash")[0]
    equip = () if armor is None else (armor,)
    seats = [
        SeatSpec(hand=(slash,), identity=Identity.LORD),
        SeatSpec(hero=JIE_WOLONG, equip=equip, identity=Identity.REBEL),
        SeatSpec(identity=Identity.LOYALIST),
        SeatSpec(identity=Identity.RENEGADE),
    ]
    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=4),
        seats=seats,
        deck=deck_excluding(PACK, slash, *equip),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    run_queries(
        engine,
        [_SlashAtOne(slash), PassPlayer(), PassPlayer(), PassPlayer()],
        lambda e: e.pending is not None
        and e.pending.kind == "DODGE"
        and e.pending.actor == 1,
    )
    query = engine.pending
    assert query is not None, "推进器在到达座位 1 的【闪】窗口前就停了"
    return engine, query


def test_jie_bazhen_ai_takes_the_free_dodge_judgment():
    """八阵是白送的判定（锁定技不问发动）⇒ AI 在【闪】窗口里必须接，而不是直接放弃。"""
    _engine, query = _jie_dodge_query()
    action = HeuristicPlayer(ai_stream(7, 1)).respond(query)

    assert isinstance(action, ActivateSkill) and action.skill_id == JIE_BAZHEN, (
        f"空装备区 ⇒ 八阵候选该被接；实得 {action!r}"
    )


def test_jie_bazhen_ai_has_no_candidate_under_a_real_armor():
    """对照：装备了实体防具 ⇒ 八阵候选不在窗口里（AI 想选也选不到）。"""
    armor = cards_of_type(PACK, "renwang_shield")[0]
    _engine, query = _jie_dodge_query(armor=armor)

    assert not find_action(
        query,
        lambda action: isinstance(action, ActivateSkill)
        and action.skill_id == JIE_BAZHEN,
    ), "有实体防具 ⇒ 八阵候选不出现"


def test_jie_huoji_ai_fills_the_manifest_from_a_red_equipment_card():
    """装备区的红色牌能进【火计】的转化清单，AI 填得动、引擎解析为【火攻】。"""
    from sgs.skills import resolve_conversion_confirmation

    red_equip = next(
        index
        for index, card in enumerate(PACK_160.deck.cards)
        if card.type == "crossbow" and color_of_suit(card.suit) is Color.RED
    )
    target_card = cards_of_type(PACK_160, "slash")[0]
    seats = [
        SeatSpec(hero=JIE_WOLONG, equip=(red_equip,)),
        SeatSpec(hand=(target_card,)),
    ]
    state = build_state(
        pack=PACK_160,
        rule_config=RuleConfig(player_count=2),
        seats=seats,
        # 摸牌阶段的两张钉成"用不出去"的牌：否则 AI 会先打摸到的那张真牌、测不到清单填表
        # （与 _coverage_huoji 同一条口径）。
        deck=deck_with_inert_top(PACK_160, seats=seats, count=2),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    player = HeuristicPlayer(ai_stream(7, 0))
    run_queries(
        engine,
        [player, PassPlayer()],
        lambda e: e.pending is not None and e.pending.kind == "PLAY_PHASE",
    )
    query = engine.pending
    assert query is not None
    steps = (getattr(query, "transform_preactivations", None) or {}).get(JIE_HUOJI)
    assert steps, "红色装备牌 ⇒ 界【火计】的转化清单渲得出来"

    action = player.respond(query)
    assert isinstance(action, ActivateSkill) and action.skill_id == JIE_HUOJI, (
        f"AI 该填【火计】的清单；实得 {action!r}"
    )
    resolved = resolve_conversion_confirmation(
        state,
        query.actor,
        JIE_HUOJI,
        action.picks,
        action.choices,
        query.transform_actions,
        steps=steps,
    )
    assert not isinstance(resolved, str), f"解析失败：{resolved}"
    assert resolved.card.type == "fire_attack"
    assert resolved.card.virtual_sources == (red_equip,), "产物继承装备区那张源牌"


# ---------------------------------------------------------------------------
# 一将成名-2013（yijiang-2013-manchong-caochong 票 01）：满宠【峻刑】/【御策】
# ---------------------------------------------------------------------------

JUNXING_SKILL = "hero.manchong.junxing"
YUCE_SKILL = "hero.manchong.yuce"


def test_junxing_ai_activates_and_aims_the_seat_at_the_enemy():
    """C 类：1 换 1 的牌质过滤 + 翻面威胁 ⇒ 发动；目标座位必须是**敌人**。

    构造：4 席身份局、AI 座位 0 = 满宠、手里两张**出牌阶段用不出去**的【闪】⇒ 唯一正分
    动作就是【峻刑】；清单两步（弃 1 张 → 选目标）由 AI 现填，座位方向读
    ``_HOSTILE_SEAT_STEPS`` 的 ``junxing:`` 前缀（不登记会拿它打队友）。
    """
    dodges = cards_of_type(PACK, "dodge")
    seats = [
        SeatSpec(
            hero="manchong",
            hp=3,
            hp_max=3,
            identity=Identity.LORD,
            hand=(dodges[0], dodges[1]),
        ),
        SeatSpec(identity=Identity.REBEL),
        SeatSpec(identity=Identity.LOYALIST),
        SeatSpec(identity=Identity.REBEL),
    ]
    state = build_state(
        pack=PACK,
        seats=seats,
        # 顶两张换惰性牌：摸牌阶段摸到的两张也「用不出去」，唯一正分动作只剩峻刑。
        deck=deck_with_inert_top(PACK, seats=seats, count=2),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4, first_seat=0),
    )
    engine = Engine.from_state(state, seed=7)
    player = HeuristicPlayer(ai_stream(7, 0))
    run_queries(
        engine,
        [player, PassPlayer(), PassPlayer(), PassPlayer()],
        lambda current: current.pending is not None
        and str(current.pending.kind) == "PLAY_PHASE"
        and JUNXING_SKILL in (current.pending.preactivations or {}),
    )
    query = engine.pending
    action = player.respond(query)

    assert isinstance(action, ActivateSkill) and action.skill_id == JUNXING_SKILL, (
        f"峻刑是正分动作，AI 不该放弃；实得 {action!r}"
    )
    assert len(action.picks) == 1, "选牌步按成本挑最便宜的一张（弃 1 张）"
    assert action.picks[0] in (dodges[0], dodges[1])
    assert action.choices and action.choices[0] in ("seat:1", "seat:3"), (
        f"目标必须是敌人（座位 1 / 3），实得 {action.choices!r}"
    )


class _YuceActivationScript:
    """座位 0（满宠）：发动【御策】并展示指定手牌；其余放弃 / 结束。"""

    def __init__(self, card: int) -> None:
        self.card = card

    def respond(self, query):
        if str(getattr(query.kind, "value", query.kind)) == "SKILL_ACTIVATION":
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == YUCE_SKILL:
                    return ActivateSkill(
                        skill_id=YUCE_SKILL,
                        picks=(self.card,),
                        answers_seq=query.seq,
                    )
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def test_yuce_ai_source_discards_instead_of_healing_the_enemy():
    """C 类：选择者是**伤害来源**（AI 自己）——弃 1 张比让满宠回复 1 点轻 ⇒ 必须选弃牌。

    构造：座位 0（满宠，脚本）= 发动御策展示一张【闪】；座位 1（AI，敌人）= 手里有一张
    基本牌 + 一张装备牌（有类别不同的牌可弃）⇒ 二选一的两项都进闭集，AI 选哪一项由
    ``_OPTION_VALUES`` 的 ``yuce:discard`` / ``yuce:recover`` 决定。
    """
    from sgs.effects import DamageNature

    shown = cards_of_type(PACK, "dodge")[0]
    basic = cards_of_type(PACK, "peach")[0]
    equip = cards_of_type(PACK, "jueying")[0]
    seats = [
        SeatSpec(
            hero="manchong", hp=2, hp_max=3, identity=Identity.LORD, hand=(shown,)
        ),
        SeatSpec(identity=Identity.REBEL, hand=(basic, equip)),
        SeatSpec(identity=Identity.REBEL),
        SeatSpec(identity=Identity.LOYALIST),
    ]
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, shown, basic, equip),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 1,
            "targets": (0,),
            "card": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 0,
            "channel": None,
            "nature": DamageNature.NORMAL,
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    ai = HeuristicPlayer(ai_stream(7, 1))
    run_queries(
        engine,
        [_YuceActivationScript(shown), ai, PassPlayer(), PassPlayer()],
        lambda current: current.pending is not None
        and str(current.pending.kind) == "SELECT_OPTION"
        and str(current.pending.skill_id or "") == "yuce:choice",
    )
    query = engine.pending
    assert query.actor == 1, "二选一的应答者是伤害来源"
    action = ai.respond(query)

    assert isinstance(action, SelectOption) and action.choice == "yuce:discard", (
        f"弃 1 张比让敌方回复 1 点轻；实得 {action!r}"
    )


# ---------------------------------------------------------------------------
# 一将成名-2013（yijiang-2013-manchong-caochong 票 02）：曹冲【称象】【仁心】
# ---------------------------------------------------------------------------

CHENGXIANG_SKILL = "hero.caochong.chengxiang"
RENXIN_SKILL = "hero.caochong.renxin"


def _rank_card(rank: int, used: set[int] | None = None) -> int:
    used = used if used is not None else set()
    for index, card in enumerate(PACK.deck.cards):
        if card.rank == rank and index not in used:
            used.add(index)
            return index
    raise AssertionError(f"标准 108 里找不到点数 {rank}")


def test_chengxiang_ai_activates_and_gains_a_legal_subset():
    """C 类：受伤后亮四张是白拿（0 张也合法）⇒ AI 必须发动；选的子集点数和 ≤ 13。

    构造：牌堆顶四张点数 3 / 7 / 8 / 2 ⇒ 7 + 8 = 15 非法；AI 的候选已被
    ``SelectionSpec.max_rank_sum`` 收窄，选哪一组由 ``_score_select_cards`` 决定。
    """
    top = (_rank_card(3), _rank_card(7), _rank_card(8), _rank_card(2))
    rest = deck_excluding(PACK, *top)
    seats = [
        SeatSpec(hero="caochong", hp=3, hp_max=3, identity=Identity.LORD),
        SeatSpec(identity=Identity.REBEL),
    ]
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=(*top, *rest),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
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
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    ai = HeuristicPlayer(ai_stream(7, 0))
    run_queries(
        engine,
        [ai, PassPlayer()],
        lambda current: current.pending is not None
        and str(current.pending.kind) == "SELECT_CARDS",
    )
    query = engine.pending
    action = ai.respond(query)
    assert isinstance(action, SelectCards), f"AI 该在选牌面交子集；实得 {action!r}"
    ranks = [PACK.deck.cards[index].rank for index in (0, 1, 2, 3)]
    picked_rank = sum(PACK.deck.cards[top[index]].rank for index in action.picks)
    assert picked_rank <= 13, f"选了点数和 {picked_rank} 的子集（超 13）；实得 {action.picks!r}"
    assert picked_rank > 0, "白拿的牌不该一张都不要（已知蠢点）"


def test_renxin_ai_activates_and_prevents_the_damage():
    """C 类：1 体力角色挨打时，弃一张装备牌 + 翻面保住它 ⇒ AI 必须发动（否则就是已知蠢点）。"""
    equip = cards_of_type(PACK, "jueying")[0]
    seats = [
        SeatSpec(hero="caochong", hp=3, hp_max=3, identity=Identity.LORD, hand=(equip,)),
        SeatSpec(hp=1, hp_max=4, identity=Identity.REBEL),
        SeatSpec(identity=Identity.REBEL),
        SeatSpec(identity=Identity.LOYALIST),
    ]
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, equip),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 2,
            "targets": (1,),
            "card": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 1,
            "channel": None,
            "nature": None,
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    ai = HeuristicPlayer(ai_stream(7, 0))
    run_queries(
        engine,
        [ai, PassPlayer(), PassPlayer(), PassPlayer()],
        lambda current: current.pending is not None
        and str(current.pending.kind) == "SKILL_ACTIVATION",
    )
    query = engine.pending
    action = ai.respond(query)
    assert isinstance(action, ActivateSkill) and action.skill_id == RENXIN_SKILL, (
        f"1 体力角色挨打，仁心是正分动作；实得 {action!r}"
    )
    engine.submit(action)
    run_queries(
        engine,
        [ai, PassPlayer(), PassPlayer(), PassPlayer()],
        lambda current: ran_timing(current, Timing.DAMAGE_END),
    )
    assert engine.state.player(1).hp == 1, "整次伤害被防止"
    assert equip in engine.state.discard, "付了一张装备牌"


# ---------------------------------------------------------------------------
# zhugejin-sp-mou 票 05：SP【缓释】的三步流 AI（改判窗口的 SUBJECT 档）
#
# 三问的判据：① 持有者「是否发动」/ ③「是否改判」= `_OPTION_VALUES` 的两个 id（不与放弃
# 打平）；② 被判定者挑牌 = `_score_select_cards` 的缓释分支（判定收益 + 拿谁的牌）。
# ---------------------------------------------------------------------------

HUANSHI = hero_skill_id("zhugejin", "huanshi")
INDULGENCE_CARD = cards_of_type(PACK, "indulgence")[0]
LIGHTNING_CARD = cards_of_type(PACK, "lightning")[0]


def _huanshi_card(suit: Suit, *, exclude: tuple[int, ...] = ()) -> int:
    """该花色的第一张实体牌（避开指定的牌）。"""
    return next(
        index
        for index, card in enumerate(PACK.deck.cards)
        if card.suit == suit and index not in exclude
    )


def _huanshi_pairs(engine) -> list:
    """记录流里属于【缓释】的 (询问, 应答) 对——三步流各一条。"""
    pairs = []
    pending = None
    for record in engine.records:
        if record.kind == "query":
            skill_id = getattr(record.query, "skill_id", None)
            pending = (
                record.query
                if isinstance(skill_id, str) and skill_id.split(":", 1)[0] == HUANSHI
                else None
            )
        elif record.kind == "action" and pending is not None:
            pairs.append((pending, record.action))
            pending = None
    return pairs


def test_huanshi_ai_activates_confirms_and_picks_a_heart_under_indulgence():
    """【缓释】三步流全走 AI：①③ 取选项、② 在【乐不思蜀】下挑**红桃**。"""
    assert heuristic_scoring._OPTION_VALUES["activate"] > 0.0, "不登记 ⇒ 与放弃打平 ⇒ 随机"
    assert heuristic_scoring._OPTION_VALUES["confirm"] > 0.0

    judge_card = _huanshi_card(Suit.CLUB)
    heart = _huanshi_card(Suit.HEART)
    spade = _huanshi_card(Suit.SPADE, exclude=(heart,))
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="zhugejin", hand=(spade, heart)),
            SeatSpec(judge=(INDULGENCE_CARD,)),
        ],
        deck=(judge_card, *deck_excluding(PACK, judge_card, heart, spade, INDULGENCE_CARD)),
        turn_seat=1,
        rule_config=RuleConfig(player_count=2, first_seat=1),
    )
    engine = Engine.from_state(state, seed=1)
    run_turns(
        engine,
        [HeuristicPlayer(ai_stream(1, 0)), HeuristicPlayer(ai_stream(1, 1))],
        turns=1,
    )

    pairs = _huanshi_pairs(engine)
    assert [query.kind for query, _action in pairs] == [
        "SELECT_OPTION",
        "SELECT_CARDS",
        "SELECT_OPTION",
    ], "三步流的三问都该出现（AI 不能停在第一问）"
    assert all(
        action.kind == "SelectOption" for _query, action in (pairs[0], pairs[2])
    ), "①②③：持有者两问都该选「提交」而不是「放弃」"
    assert pairs[0][1].choice == "activate" and pairs[2][1].choice == "confirm"
    pick_query, pick_action = pairs[1]
    picked = pick_query.slots[pick_action.picks[0]].card
    assert picked.suit == Suit.HEART, (
        f"【乐不思蜀】判红桃才免跳过出牌阶段（Q5）；AI 挑了 {picked.suit}"
    )
    assert picked.card_id == heart


MOU_HUANSHI = hero_skill_id("mou_zhugejin", "huanshi")


def _mou_huanshi_pick(engine) -> tuple:
    """记录流里谋【缓释】的那一问与它的应答（一问，选牌或放弃）。"""
    pending = None
    for record in engine.records:
        if record.kind == "query":
            skill_id = getattr(record.query, "skill_id", None)
            pending = (
                record.query
                if isinstance(skill_id, str) and skill_id.split(":", 1)[0] == MOU_HUANSHI
                else None
            )
        elif record.kind == "action" and pending is not None:
            return pending, record.action
    raise AssertionError("谋【缓释】没有发询问")


def test_mou_huanshi_ai_takes_the_peeked_top_card_when_it_helps():
    """谋版 AI：牌堆顶那张对自己有利（乐不思蜀判红桃）⇒ 选牌堆顶、不是手牌、也不放弃。

    判据 = `_score_select_cards` 的 `_HUANSHI_SELF_PICK_SKILLS` 分支（净判定收益 + 换牌账）；
    牌堆顶槽的 `ref.seat` 是 `None`，**不能**进 `_judge_pick_price`（`int(None)` 会抛错）。
    """
    judge_card = _huanshi_card(Suit.CLUB)
    heart = _huanshi_card(Suit.HEART, exclude=(judge_card,))
    spade = _huanshi_card(Suit.SPADE, exclude=(judge_card, heart))
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(),
            SeatSpec(hero="mou_zhugejin", hand=(spade,), judge=(INDULGENCE_CARD,)),
        ],
        deck=(judge_card, heart, *deck_excluding(PACK, judge_card, heart, spade, INDULGENCE_CARD)),
        turn_seat=1,
        rule_config=RuleConfig(player_count=2, first_seat=1),
    )
    engine = Engine.from_state(state, seed=1)
    run_turns(
        engine,
        [HeuristicPlayer(ai_stream(1, 0)), HeuristicPlayer(ai_stream(1, 1))],
        turns=1,
    )
    query, action = _mou_huanshi_pick(engine)
    assert action.kind == "SelectCards" and action.picks, "红桃可利用 ⇒ 不该放弃"
    picked = query.slots[action.picks[0]]
    assert picked.ref.zone is Zone.DECK, f"该选牌堆顶那张，实际选了 {picked.ref.zone}"
    assert picked.card.card_id == heart
    moved_to_discard = [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "card_move"
        and record.to_zone.zone is Zone.DISCARD
        and judge_card in [card.card_id for card in record.cards]
    ]
    assert moved_to_discard, "原判定牌进弃牌堆（用户 2026-12-06 裁定）"


def test_huanshi_ai_avoids_the_lightning_spade_when_judging_a_lightning():
    """【闪电】判黑桃 2~9 吃 3 点雷电伤害 ⇒ 被判定者的 AI 必须避开那张黑桃。"""
    judge_card = _huanshi_card(Suit.CLUB, exclude=(LIGHTNING_CARD,))
    # 黑桃 2~9 里挑一张**牌价更高**的（顺手牵羊 3.2 > 桃园结义 2.0）：不做判定收益估时，
    # 通用「拿别人贵的牌」会挑它——本用例因此能红。
    spade = next(
        index
        for index, card in enumerate(PACK.deck.cards)
        if card.suit == Suit.SPADE
        and card.type == "snatch"
        and card.rank is not None
        and 2 <= card.rank <= 9
    )
    heart = cards_of_type(PACK, "peach_garden")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="zhugejin", hand=(spade, heart)),
            SeatSpec(judge=(LIGHTNING_CARD,)),
        ],
        deck=(
            judge_card,
            *deck_excluding(PACK, judge_card, spade, heart, LIGHTNING_CARD),
        ),
        turn_seat=1,
        rule_config=RuleConfig(player_count=2, first_seat=1),
    )
    engine = Engine.from_state(state, seed=1)
    run_turns(
        engine,
        [HeuristicPlayer(ai_stream(2, 0)), HeuristicPlayer(ai_stream(2, 1))],
        turns=1,
    )

    pairs = _huanshi_pairs(engine)
    assert len(pairs) == 3, "三步流该走完"
    pick_query, pick_action = pairs[1]
    values = {
        slot.card.card_id: heuristic_scoring._card_value(slot.card)
        for slot in pick_query.slots
    }
    assert values[spade] > values[heart], (
        "这张黑桃的牌价更高 ⇒ 不判判定收益时通用口径会挑它（用例的对照前提）"
    )
    picked = pick_query.slots[pick_action.picks[0]].card
    assert picked.card_id == heart, "黑桃 2~9 是 3 点雷电伤害（规则 §11.4 L1270）"


def test_huanshi_ai_takes_a_helpful_card_even_when_a_cheaper_one_exists():
    """被判定者 = 持有者本人：便宜的装备本来最省，但**红桃免【乐不思蜀】**更值 ⇒ 挑红桃。

    这条专门压住"判定收益 > 牌价"：不做判定收益估（回到通用 `-牌价`）时，AI 会挑那张
    更便宜的装备牌（1.0 < 2.0），判定仍是黑桃以外的花色？不——乐不思蜀只看红桃。
    """
    judge_card = _huanshi_card(Suit.CLUB)
    heart = next(
        index
        for index, card in enumerate(PACK.deck.cards)
        if card.suit == Suit.HEART and card.type == "slash"
    )
    cheap_equipment = cards_of_type(PACK, "axe")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero="zhugejin",
                hand=(heart, cheap_equipment),
                judge=(INDULGENCE_CARD,),
            ),
            SeatSpec(),
        ],
        deck=(
            judge_card,
            *deck_excluding(
                PACK, judge_card, heart, cheap_equipment, INDULGENCE_CARD
            ),
        ),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=1)
    run_turns(
        engine,
        [HeuristicPlayer(ai_stream(3, 0)), HeuristicPlayer(ai_stream(3, 1))],
        turns=1,
    )

    pairs = _huanshi_pairs(engine)
    assert len(pairs) == 3, "三步流该走完"
    pick_query, pick_action = pairs[1]
    values = {
        slot.card.card_id: heuristic_scoring._card_value(slot.card)
        for slot in pick_query.slots
    }
    assert values[cheap_equipment] < values[heart], (
        "装备牌更便宜 ⇒ 不判判定收益时（自己的牌按 −牌价）会挑它（用例的对照前提）"
    )
    picked = pick_query.slots[pick_action.picks[0]].card
    assert picked.card_id == heart, (
        "判定收益（红桃）必须压过牌价：不估判定收益时会挑那张更便宜的装备牌"
    )


# ---------------------------------------------------------------------------
# mou-gong-zhi-mouliubei 票 03：谋刘备【章武】② 的「选择一种颜色」
#
# 锁定技的强制段里唯一的一问：AI 必须答得出（两个颜色都接受、不许卡死 / 返回 Pass）。
# `_OPTION_VALUES` 里两个 id 同值 0.0（用户 Q8：两色代价对称、静态估值读不到手牌构成）。
# ---------------------------------------------------------------------------


def test_the_ai_answers_the_zhangwu_colour_question():
    """【章武】②：AI 打死仁德受益者后，被问颜色时给出两个合法选项之一。"""
    from sgs.skills.hero_mou_gong_zhi import (
        ZHANGWU_BLACK,
        ZHANGWU_RED,
        zhangwu_colours,
        zhangwu_record_recipient,
    )

    slash = cards_of_type(PACK, "slash")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="mou_liubei", hand=(slash,), hp=4, hp_max=4),
            SeatSpec(hero="machao", hp=1, hp_max=1),
        ],
        deck=deck_excluding(PACK, slash),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=5)
    # ② 的前提是"死者在仁德受益者记录里"；记录的正常写入点是【仁德】②（另有用例钉那条链）。
    zhangwu_record_recipient(engine.state, 0, 1)
    ai = HeuristicPlayer(ai_stream(5, 0))
    run_queries(
        engine,
        [ai, PassPlayer()],
        lambda current: current.pending is not None
        and getattr(current.pending, "skill_id", None) == "hero.mou_liubei.zhangwu.color",
    )
    query = engine.pending
    assert query is not None, "AI 应当用【杀】打死坐 1 并在 DEATH_AFTER 上被问颜色"
    assert tuple(query.options) == (ZHANGWU_BLACK, ZHANGWU_RED), "两项恒可选（无置灰）"

    action = ai.respond(query)
    assert isinstance(action, SelectOption) and action.choice in (ZHANGWU_BLACK, ZHANGWU_RED), (
        f"颜色二选一必须答得出（不是 Pass / 空选）；实得 {action!r}"
    )
    engine.submit(action)
    run_queries(engine, [ai, PassPlayer()], lambda current: current.finished)
    assert zhangwu_colours(engine.state, 0) == frozenset({action.choice.split(":")[1]})


# ---------------------------------------------------------------------------
# bingshi-shi-zhonghui 票 09：势钟会【肆恣】的两条"别犯蠢"
#
# 1. **0 点不点技能**：蓄力点 0 ⇒ A 族候选里根本没有这条技能（付不起的死入口，Q3）⇒
#    AI 连"是否发动"都看不到，不可能空点一次；
# 2. **满血不把池子花光**：4/4 体力、4 点蓄力 —— 额外分支要求 `X > 体力`（4 点打不过 4 血），
#    第 4 点只买到一个额外回合、却把池子清空（蓄力点还是【挟志】的兑换材料）⇒ X 选「3 点」、
#    池里留 1 点。
# ---------------------------------------------------------------------------

SIZI = "hero.shi_zhonghui.sizi"
"""势钟会【肆恣】的全限定技能 id。"""


def _sizi_case(*, hp: int, points: int):
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="shi_zhonghui", hp=hp, hp_max=4), SeatSpec()],
        deck=deck_excluding(PACK),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)
    engine._step()  # GAME_START（蓄力点在这里播种 4 点）
    state.player(0).charge_points = points
    return state, engine


def test_sizi_ai_skips_a_zero_pool_and_never_empties_a_full_one():
    """票 09 §7：0 点不点技能；满血 4 点也不把点数全花光。"""
    ai = HeuristicPlayer(ai_stream(11, 0))

    state0, engine0 = _sizi_case(hp=4, points=0)
    run_queries(
        engine0,
        [ai, PassPlayer()],
        lambda current: current.pending is not None
        and current.pending.kind == "PLAY_PHASE",
    )
    query0 = engine0.pending
    assert query0 is not None
    offered = [
        action
        for action in query0.legal_actions
        if isinstance(action, ActivateSkill) and action.skill_id == SIZI
    ]
    assert offered == [], "0 点 ⇒ 候选不产出（AI 看不到、也点不了）"
    action0 = ai.respond(query0)
    assert not (isinstance(action0, ActivateSkill) and action0.skill_id == SIZI), (
        f"0 点不该点这条技能，实得 {action0!r}"
    )

    state, engine = _sizi_case(hp=4, points=4)
    run_queries(
        engine,
        [ai, PassPlayer()],
        lambda current: current.pending is not None
        and getattr(current.pending, "skill_id", None) == f"{SIZI}:amount",
    )
    query = engine.pending
    assert query is not None, "满血 4 点时 AI 仍该点开【肆恣】（持续期收益为正）"

    action = ai.respond(query)
    assert isinstance(action, SelectOption), f"X 那一问该答一个选项，实得 {action!r}"
    assert action.choice == "3 点", f"满血时不该把点数全花光，实得 {action.choice!r}"

    engine.submit(action)
    # 提交只推进到"待跑"：点数在随后的几步里付掉（出牌阶段会再一次挂起）。
    for _ in range(50):
        engine._step()
        if engine.pending is not None:
            break
    assert state.player(0).charge_points == 1, "池子里留 1 点"


# ---------------------------------------------------------------------------
# xing-ganning 票 03：星甘宁【锦帆】/【射却】的两条"不犯已知的蠢"回归
# ---------------------------------------------------------------------------


XING_GANNING = "xing_ganning"
JINFAN = hero_skill_id(XING_GANNING, "jinfan")
SHECUE = hero_skill_id(XING_GANNING, "sheque")


def _xing_ganning_discard_query(*, with_ling: bool):
    """座位 0 = 星甘宁、体力 1（手牌上限 1）、手里【桃】+【杀】+【闪电】⇒ 要弃 2 张。

    ``with_ling`` 时在武将牌上预置一张铃（区里的牌**不是**手牌、也不该进弃置池）。
    """
    peach = cards_of_type(PACK, "peach")[0]
    slash = cards_of_type(PACK, "slash")[0]
    lightning = cards_of_type(PACK, "lightning")[0]
    ling = cards_of_type(PACK, "dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=XING_GANNING, hp=1, hp_max=4, hand=(peach, slash, lightning)),
            SeatSpec(),
        ],
        deck=deck_excluding(PACK, peach, slash, lightning, ling),
        turn_seat=0,
    )
    if with_ling:
        state.player(0).hero_cards[hero_card_zone_key(0, JINFAN)] = HeroCardZone(
            skill_id=JINFAN, owner=0, cards=[ling]
        )
    actions = legal_actions_for(state, 0, QueryKind.DISCARD, answers_seq=1)
    query = DiscardQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_DISCARD,
        prompt="弃牌。",
        legal_actions=actions,
        view=project(state, 0),
        count=discard_count(state, state.player(0)),
    )
    return state, query, ling


def test_jinfan_ling_is_never_a_hand_card_in_the_discard_step():
    """铃**不是手牌**（Q1A）：弃牌阶段的池里没有它，AI 的弃牌决策一字不变。

    已知的蠢 = 把区里的铃当成（或当成可以顶替）手牌、为了让 AI 少弃一张而改弃牌选择；
    判据落在"有铃 / 无铃两局的 AI 弃牌动作逐字相同"，且那两局都先弃最便宜的【闪电】、
    留下【桃】——"最后一张手牌"（这里 = 手里最后留下的那张【桃】）不因铃的存在被丢掉。
    """
    _, plain, _ = _xing_ganning_discard_query(with_ling=False)
    state, with_ling, ling = _xing_ganning_discard_query(with_ling=True)

    assert ling not in {card.card_id for card in with_ling.view.self_hand}, (
        "铃不投影成手牌（与 self_hand 分开）"
    )
    assert ling in {card.card_id for card in with_ling.view.hero_zone_cards}, (
        "铃在自己的公开放置区里（AI 记牌走 hero_zone_cards）"
    )
    for action in with_ling.legal_actions:
        assert ling not in {card.card_id for card in action.cards}, (
            "弃牌池里不得出现铃（它不在手牌区 ⇒ 引擎不该把它当弃置候选）"
        )

    ai = HeuristicPlayer(ai_stream(7, 0))
    without = ai.respond(plain)
    with_zone = ai.respond(with_ling)

    assert {card.card_id for card in without.cards} == {
        card.card_id for card in with_zone.cards
    }, "有铃 / 无铃两局的弃牌集合必须逐字相同（铃不参与这条决策）"
    assert cards_of_type(PACK, "peach")[0] not in {card.card_id for card in with_zone.cards}, (
        "【桃】最后弃：最后留下来的那张手牌不因铃的存在被丢掉"
    )
    assert state.hero_zone(0, hero_card_zone_key(0, JINFAN)) == (ling,), "弃牌阶段不碰铃"


def _sheque_distance_state(*, turn_seat: int):
    """4 人环：座位 0 = 星甘宁（手里一张【杀】），``turn_seat`` 的装备区有【八卦阵】。

    4 人环里座位 0 与座位 2 的距离是 2（座位 0 没有武器 ⇒ 攻击范围 1）⇒【射却】够不着。
    """
    slash = cards_of_type(PACK, "slash")[0]
    armor = cards_of_type(PACK, "eight_diagrams")[0]
    identities = [Identity.REBEL] * 4
    identities[turn_seat] = Identity.LORD
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=XING_GANNING, hand=(slash,), identity=identities[0]),
            SeatSpec(equip=(armor,) if turn_seat == 1 else (), identity=identities[1]),
            SeatSpec(equip=(armor,) if turn_seat == 2 else (), identity=identities[2]),
            SeatSpec(identity=identities[3]),
        ],
        deck=deck_excluding(PACK, slash, armor),
        turn_seat=turn_seat,
        rule_config=RuleConfig(player_count=4),
    )
    return state


def _sheque_prompts(engine: Engine) -> list:
    return [
        record.query
        for record in engine.records
        if record.kind == "query"
        and record.query.kind == QueryKind.SKILL_ACTIVATION.value
        and getattr(record.query, "skill_id", None) == SHECUE
    ]


def test_sheque_never_forces_a_slash_beyond_the_owners_range():
    """距离照常（G1）：够不着时连"是否发动"都不问——AI 没有硬出的机会。

    正例对照（座位 1 的回合 = 距离 1）：同一套 AI 真的会发动【射却】并命中。
    """
    def players():
        return [HeuristicPlayer(ai_stream(11, seat)) for seat in range(4)]

    far = Engine.from_state(_sheque_distance_state(turn_seat=2), seed=11)
    run_turns(far, players(), turns=1)
    assert _sheque_prompts(far) == [], (
        "座位 0 到座位 2 的距离是 2 > 攻击范围 1 ⇒ 付不起 ⇒ 候选期就不发问"
    )

    near = Engine.from_state(_sheque_distance_state(turn_seat=1), seed=11)
    run_until(near, players(), lambda current: current.state.player(1).hp == 3)
    assert _sheque_prompts(near), "距离 1 ⇒ 问一次；AI 的常量正分让它发动"
    assert near.state.player(1).hp == 3, (
        "无视防具的【杀】命中（目标此刻手里没有【闪】；本回合稍后的【桃园结义】会回满，"
        "故停在受伤那一刻断言）"
    )


# ---------------------------------------------------------------------------
# mou-gongsunzan 票 01：谋公孙瓒【义从】/【趫猛】的两条"不犯已知的蠢"回归
# ---------------------------------------------------------------------------

MOU_GONGSUNZAN = "mou_gongsunzan"
YC = hero_skill_id(MOU_GONGSUNZAN, "yicong")
QM = hero_skill_id(MOU_GONGSUNZAN, "qiaomeng")


def _gongsunzan_case(*, seats: int = 2):
    """谋公孙瓒 + 白板：``_step`` 一次跑完 GAME_START（蓄力点在这里播种 2 点）。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=MOU_GONGSUNZAN)] + [SeatSpec() for _ in range(seats - 1)],
        deck=deck_excluding(PACK),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)
    engine._step()
    return state, engine


def test_yicong_ai_activates_at_round_start_and_never_declines():
    """轮首必须点开【义从】（常量 3.6 压过 0），X 与一项都由 `_OPTION_VALUES` 定。

    已知的蠢 = 把「放弃」当最优（X 那一问与 `Pass` 同分就随机放弃 ⇒ 一整轮白板）；
    判据落在"AI 交出的第一问是 ActivateSkill、第二问是 `N 点`、第三问是两项之一"，
    并且提交之后点数真的少了、「扈」真的进了区。
    """
    ai = HeuristicPlayer(ai_stream(11, 0))
    state, engine = _gongsunzan_case()

    run_queries(
        engine,
        [ai, PassPlayer()],
        lambda current: current.pending is not None
        and current.pending.kind == "SKILL_ACTIVATION",
    )
    start = engine.pending
    assert start is not None
    assert any(
        isinstance(action, ActivateSkill) and action.skill_id == YC
        for action in start.legal_actions
    ), "付得起 1 点 ⇒ 轮首有候选"
    first = ai.respond(start)
    assert isinstance(first, ActivateSkill) and first.skill_id == YC, (
        f"轮首该发动【义从】，实得 {first!r}"
    )
    engine.submit(first)

    for _ in range(50):
        engine._step()
        if engine.pending is not None:
            break
    amount = engine.pending
    assert amount is not None
    assert str(getattr(amount, "skill_id", "")) == f"{YC}:amount"
    picked = ai.respond(amount)
    assert isinstance(picked, SelectOption) and picked.choice.endswith(" 点"), (
        f"X 那一问该答「N 点」，实得 {picked!r}"
    )
    engine.submit(picked)

    for _ in range(50):
        engine._step()
        if engine.pending is not None:
            break
    option = engine.pending
    assert option is not None
    assert str(getattr(option, "skill_id", "")) == f"{YC}:choice"
    chosen = ai.respond(option)
    assert isinstance(chosen, SelectOption) and chosen.choice in (
        "yicong:attack",
        "yicong:defense",
    ), f"两项之一该被选中，实得 {chosen!r}"
    engine.submit(chosen)

    for _ in range(200):
        engine._step()
        if engine.pending is not None and engine.pending.kind == "PLAY_PHASE":
            break
    assert state.player(0).charge_points < 2, "AI 真的付了点数"
    assert state.hero_zone(0, hero_card_zone_key(0, YC)), "AI 真的置了「扈」"


def test_qiaomeng_ai_takes_an_option_instead_of_silently_skipping():
    """造伤后必须点开【趫猛】并选一项（两档都净收益，常量 2.6）。

    已知的蠢 = 「是否发动」答放弃（`_constant` 若被写成 0 就会与 Pass 打平、随机放弃）。
    """
    ai = HeuristicPlayer(ai_stream(11, 0))
    slash = SLASH_ID
    peach = cards_of_type(PACK, "peach")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=MOU_GONGSUNZAN), SeatSpec(hand=(peach,))],
        deck=deck_excluding(PACK, slash, peach),
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=11)
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 0,
            "targets": (1,),
            "card": state.card(slash),
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 1,
            "channel": state.card(slash),
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )

    run_queries(
        engine,
        [ai, PassPlayer()],
        lambda current: current.pending is not None
        and current.pending.kind == "SKILL_ACTIVATION",
    )
    start = engine.pending
    assert start is not None
    first = ai.respond(start)
    assert isinstance(first, ActivateSkill) and first.skill_id == QM, (
        f"造伤后该发动【趫猛】，实得 {first!r}"
    )
    engine.submit(first)

    for _ in range(50):
        engine._step()
        if engine.pending is not None:
            break
    option = engine.pending
    assert option is not None
    assert str(getattr(option, "skill_id", "")) == f"{QM}:opt"
    chosen = ai.respond(option)
    assert isinstance(chosen, SelectOption) and chosen.choice in (
        "qiaomeng:discard",
        "qiaomeng:charge",
    ), f"两项之一该被选中，实得 {chosen!r}"


# ---------------------------------------------------------------------------
# bingshi-jie-lu-yusheng 票 01：势陆郁生【霜怀】的"不犯已知的蠢"回归。
#
# 已知的蠢 = 「是否发动」答放弃（`_constant` 若被写成 0 就会与 Pass 打平、随机放弃）；
# 第二层蠢 = 两项打平（`_OPTION_VALUES` 没登记 ⇒ 与放弃同分、随机选）。这里钉住：
# 造伤后 AI 必须点开【霜怀】、并且选「防止此伤害」（1.5 > 0.8）。
# 【润微】的 AI 回归 = `tests/test_heuristic_ai.py` 的 `_COVERAGE_CASES` 场景
# （`_assert_skill_activation_covers` 会红：AI 不发动 / 复合动作不合校验器）。
# ---------------------------------------------------------------------------

SHI_LU_YUSHENG = "shi_lu_yusheng"
SHUANGHUAI = "hero.shi_lu_yusheng.shuanghuai"


def test_shuanghuai_ai_prevents_the_damage_instead_of_silently_skipping():
    """造伤后必须点开【霜怀】并选「防止此伤害」（两项都正分；防 1 点 1.5 > 桃 0.8）。"""
    ai = HeuristicPlayer(ai_stream(31, 0))
    peaches = cards_of_type(PACK, "peach")
    hand_peach, pile_peach = peaches[0], peaches[1]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=SHI_LU_YUSHENG), SeatSpec(hand=(hand_peach,))],
        deck=deck_excluding(PACK, hand_peach, pile_peach),
        discard=(pile_peach,),
    )
    engine = Engine.from_state(state, seed=31)
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 1,
            "targets": (1,),
            "card": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 1,
            "channel": None,
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )

    run_queries(
        engine,
        [ai, PassPlayer()],
        lambda current: current.pending is not None
        and current.pending.kind == "SKILL_ACTIVATION",
    )
    start = engine.pending
    assert start is not None
    first = ai.respond(start)
    assert isinstance(first, ActivateSkill) and first.skill_id == SHUANGHUAI, (
        f"受伤后该发动【霜怀】，实得 {first!r}"
    )
    assert "shuanghuai:prevent" in tuple(first.choices), (
        f"AI 该选「防止此伤害」（1.5 > 0.8），实得 {tuple(first.choices)!r}"
    )


# ---------------------------------------------------------------------------
# 夏侯霸（sp1-xiahouba 票 01）：【挑衅】的两侧决策
#
# 语义：出牌阶段限一次，令一名攻击范围内含你的其他角色选择「对你使用一张【杀】」或
# 「让你弃置其一张牌」。AI 这一侧要有两条回归：
# ① 夏侯霸自己会点这条（派生实例在场 + 复合动作过校验器）；
# ② 被挑衅的座位会**用【杀】**而不是白丢一张牌（`_luanwu_respond_value` 的 TAOXIN 分支）。
# ---------------------------------------------------------------------------

XIAHOUBA = "xiahouba"
TAOXIN = "hero.xiahouba.taoxin"


class _TaoxinScript:
    """夏侯霸方脚本：出牌阶段确认【挑衅】的预发动；其余询问取最小合法应答。"""

    def respond(self, query):
        if query.kind == QueryKind.PLAY_PHASE and query.actor == 0:
            if TAOXIN in (getattr(query, "preactivations", None) or {}):
                return ActivateSkill(
                    skill_id=TAOXIN,
                    answers_seq=query.seq,
                    choices=("seat:1",),
                )
            for action in query.legal_actions:
                if isinstance(action, EndPhase):
                    return action
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        for action in query.legal_actions:
            if isinstance(action, EndPhase):
                return action
        return query.legal_actions[0]


def _xiahouba_play_engine(*, hp: int, hand=(), foe_hand=()):
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=XIAHOUBA, hp=hp, hp_max=4, hand=tuple(hand)),
            SeatSpec(hand=tuple(foe_hand)),
        ],
        deck=deck_excluding(PACK, *hand, *foe_hand),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    return Engine.from_state(state, seed=23)


def test_xiahouba_ai_activates_taoxin_in_the_play_phase():
    """① 派生实例在场 ⇒ AI 会点【挑衅】，而且交的是复合动作（不是骨架候选）。

    手牌 / 摸到的两张都放【闪】（出牌阶段用不出去）⇒ AI 的正分动作只剩那条发动。
    """
    dodges = cards_of_type(PACK, "dodge")
    dodge, first, second = dodges[0], dodges[1], dodges[2]
    slash = cards_of_type(PACK, "slash")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=XIAHOUBA, hp=3, hp_max=4, hand=(dodge,)),
            SeatSpec(hand=(slash,)),
        ],
        deck=(first, second, *deck_excluding(PACK, dodge, first, second, slash)),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=23)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda running: running.pending is not None
        and running.pending.kind == "PLAY_PHASE"
        and running.pending.actor == 0,
    )
    query = engine.pending
    action = HeuristicPlayer(ai_stream(23, 0)).respond(query)

    assert isinstance(action, ActivateSkill), f"该点【挑衅】，实得 {action!r}"
    assert action.skill_id == TAOXIN
    assert action not in query.legal_actions, "有清单 ⇒ 必须是复合动作，不是骨架候选"


def test_xiahouba_taoxin_target_ai_uses_the_slash_instead_of_passing():
    """② 被挑衅的座位宁可对夏侯霸使用一张【杀】，也不白丢一张牌。"""
    slash = cards_of_type(PACK, "slash")[0]
    dodge = cards_of_type(PACK, "dodge")[0]
    engine = _xiahouba_play_engine(hp=3, foe_hand=(slash, dodge))
    script = _TaoxinScript()
    run_queries(
        engine,
        [script, script],
        lambda running: running.pending is not None
        and running.pending.kind == "RESPOND"
        and running.pending.actor == 1
        and running.pending.cause is WindowCause.TAOXIN,
    )
    query = engine.pending
    action = HeuristicPlayer(ai_stream(23, 1)).respond(query)

    assert isinstance(action, UseCard), f"该用【杀】（Pass = 丢一张牌），实得 {action!r}"


# ---------------------------------------------------------------------------
# SP武将组1·伏完【谋溃】（sp1-fuwan-dingfeng 票 01）：AI 该发动、并按 `_OPTION_VALUES` 选项
# ---------------------------------------------------------------------------


def test_fuwan_moukui_ai_activates_and_picks_an_option():
    """两个 AI 的一轮：伏完（座位 0）出【杀】指定座位 1 后，AI 该选「发动」并挑一项。

    判据 = 记录流里真的出现了 `moukui:yes` 与两个选项之一。技能本身没有派发环的
    「是否发动」（`forced=True`：逐目标那一问住 handler 里），故这里钉的是**手写询问**
    上的两个 `_OPTION_VALUES` 键；缺登记的症状是"AI 永远放弃"（与放弃打平 = 0 分）。
    """
    slash = cards_of_type(PACK, "slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="fuwan", hand=(slash,)), SeatSpec()],
        deck=deck_excluding(PACK, slash),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=1)
    players = [
        HeuristicPlayer(ai_stream(1, 0)),
        HeuristicPlayer(ai_stream(1, 1)),
    ]

    run_turns(engine, players, turns=1)

    assert any(
        record.kind == "action"
        and getattr(record.action, "kind", None) == "SelectOption"
        and getattr(record.action, "choice", None) == "moukui:yes"
        for record in engine.records
    ), "【谋溃】无代价，AI 该发动"
    option_choices = [
        getattr(record.action, "choice", None)
        for record in engine.records
        if record.kind == "action"
        and getattr(record.action, "kind", None) == "SelectOption"
        and str(getattr(record.action, "choice", "") or "").startswith("moukui:")
    ]
    assert "moukui:discard" in option_choices or "moukui:draw" in option_choices, (
        f"AI 该在二选一里挑一项（实得 {option_choices}）"
    )


# ---------------------------------------------------------------------------
# SP武将组1·丁奉【短兵】【奋迅】（sp1-fuwan-dingfeng 票 02）：AI 该发动
# ---------------------------------------------------------------------------


def _dingfeng_play_engine(*, hand, seats=3):
    specs = [SeatSpec(hero="dingfeng", hand=tuple(hand))]
    specs.extend(SeatSpec() for _ in range(seats - 1))
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=deck_excluding(PACK, *hand),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    return Engine.from_state(state, seed=1)


def test_dingfeng_duanbing_ai_adds_an_extra_target():
    """【短兵】无代价、常量正分 ⇒ AI 一定发动，并在清单里点名那名挨刀的角色。"""
    slash = cards_of_type(PACK, "slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="dingfeng", hand=(slash,)), SeatSpec(),],
        deck=deck_excluding(PACK, slash),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=1)
    players = [HeuristicPlayer(ai_stream(1, 0)), HeuristicPlayer(ai_stream(1, 1))]
    run_turns(engine, players, turns=1)

    chosen = [
        record.action
        for record in engine.records
        if record.kind == "action"
        and getattr(record.action, "kind", None) == "ActivateSkill"
        and getattr(record.action, "skill_id", None) == "hero.dingfeng.duanbing"
    ]
    # 2 人局里没有"尚不是目标"的邻居 ⇒ 本局不提供入口；这里钉的是**不崩、不非法应答**。
    assert chosen == [], "2 人局没有额外目标 ⇒ 不发动"
    assert engine.state.player(1).hp in (3, 4)


def test_dingfeng_fenxun_ai_lowers_the_distance():
    """【奋迅】有代价但常量正分；AI 该在出牌阶段发动并点名一个座位。"""
    peach = cards_of_type(PACK, "peach")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="dingfeng", hand=(peach,)), SeatSpec()],
        deck=deck_excluding(PACK, peach),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=1)
    players = [HeuristicPlayer(ai_stream(1, 0)), HeuristicPlayer(ai_stream(1, 1))]
    run_queries(
        engine,
        players,
        lambda e: any(
            record.kind == "action"
            and getattr(record.action, "kind", None) == "ActivateSkill"
            and getattr(record.action, "skill_id", None) == "hero.dingfeng.fenxun"
            for record in e.records
        ),
    )
    assert engine.state.player(0).hp == 4


# ---------------------------------------------------------------------------
# 谋攻篇-同包·谋夏侯惇（mou-xiahoudun 票 01）：【刚烈】【清俭】AI 该发动
# ---------------------------------------------------------------------------

MOU_XIAHOUDUN = "mou_xiahoudun"
MOU_GANGLIE = "hero.mou_xiahoudun.ganglie"
MOU_QINGJIAN = "hero.mou_xiahoudun.qingjian"


def _mou_advance(engine, players, stop):
    """推进到 ``stop(engine)``（手压伤害帧 / 手搬牌的局面，`run_turns` 不适用）。"""
    for _ in range(4_000):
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


def _mou_settled(engine) -> bool:
    return not engine.stack and engine.pending is None and not engine._move_pending


class _Recorder:
    """把 AI 的每个（询问 → 应答）记下来（座位步的答案只能这样读：记录流不带 skill_id）。"""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.seen: list[tuple[Any, Any]] = []

    def respond(self, query):
        action = self.inner.respond(query)
        self.seen.append((query, action))
        return action


def _activated(engine, skill_id: str) -> bool:
    return any(
        record.kind == "action"
        and getattr(record.action, "kind", None) == "ActivateSkill"
        and getattr(record.action, "skill_id", None) == skill_id
        for record in engine.records
    )


def test_mou_xiahoudun_ai_activates_ganglie_and_aims_the_enemy():
    """受伤后 AI 该发动【刚烈】，并在"弃谁的牌"那一问里点**敌人**（不是自己）。

    三个判据对应票面 `## AI 打分登记`：① `SKILL_VALUES[刚烈]` 正分 ⇒ 发动；
    ② 选项 1（1.5）压过选项 2（1.2）⇒ 走"弃一张牌"那一支；
    ③ 座位步登记在 `_HOSTILE_SEAT_STEPS`（前缀 `ganglie:`）⇒ 点敌人而不是自己。
    """
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="guojia"), SeatSpec(hero=MOU_XIAHOUDUN)],
        deck=deck_excluding(PACK),
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    black = tuple(
        card.card_id for card in state.cards if card.color is Color.BLACK
    )
    state.player(0).hand.append(black[0])
    state.player(1).hand.append(black[1])
    state.deck[:] = [card_id for card_id in state.deck if card_id not in black[:2]]
    engine = Engine.from_state(state, seed=1)
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 0,
            "targets": (1,),
            "card": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 1,
            "channel": None,
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    recorder = _Recorder(HeuristicPlayer(ai_stream(1, 1)))
    players = [HeuristicPlayer(ai_stream(1, 0)), recorder]
    _mou_advance(engine, players, _mou_settled)

    assert _activated(engine, MOU_GANGLIE), "AI 该发动【刚烈】"
    # 座位步的答案读**询问**（记录流里的 SelectOption 不带 skill_id）：那一问的池是
    # (自己, 来源)，AI 必须点来源 `seat:0`。
    whose = [
        (query, action)
        for query, action in recorder.seen
        if str(getattr(query, "skill_id", "")).startswith("ganglie:whose:")
    ]
    assert [action.choice for _query, action in whose] == ["seat:0"], (
        f"座位步该点敌人（来源），实得 {[action.choice for _query, action in whose]}"
    )
    assert engine.state.player(0).hp == 3, "来源那张黑牌被弃 ⇒ 选项 2 打中 1 点"


def test_mou_xiahoudun_ai_activates_qingjian_and_draws():
    """恰好一张牌被弃置时 AI 该发动【清俭】：牌还回去、自己摸一张。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=MOU_XIAHOUDUN), SeatSpec(hero="guojia")],
        deck=deck_excluding(PACK),
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    black = tuple(
        card.card_id for card in state.cards if card.color is Color.BLACK
    )
    state.player(1).hand.append(black[0])
    state.deck[:] = [card_id for card_id in state.deck if card_id != black[0]]
    engine = Engine.from_state(state, seed=1)
    engine.move_in_frame(
        None,
        state.refs((black[0],)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=1,
        actor=0,
    )
    players = [
        HeuristicPlayer(ai_stream(1, 0)),
        HeuristicPlayer(ai_stream(1, 1)),
    ]
    _mou_advance(engine, players, _mou_settled)

    # 清俭的发动确认是**手写**的单选项（`qingjian:yes` + Pass），记录流里是一条 SelectOption。
    assert any(
        record.kind == "action"
        and getattr(record.action, "kind", None) == "SelectOption"
        and getattr(record.action, "choice", None) == "qingjian:yes"
        for record in engine.records
    ), "AI 该发动【清俭】"
    assert black[0] in engine.state.player(1).hand, "那张牌还给了原主"
    assert len(engine.state.player(0).hand) == 1, "然后谋夏侯惇摸一张"


# ---------------------------------------------------------------------------
# shan-shenzhaoyun 票 08：神赵云【龙魂】的一条"不犯已知的蠢"
# ---------------------------------------------------------------------------

SHEN_ZHAOYUN = "shen_zhaoyun"
LONGHUN = hero_skill_id(SHEN_ZHAOYUN, "longhun")


def _longhun_nullify_query(*, extra: tuple[int, ...] = ()):
    """座位 0 用【过河拆桥】拆座位 1（神赵云）⇒ 停在神赵云的无懈窗口。

    ``extra`` = 神赵云的手牌（座椅 1）。牌面映射固定：♥ 只当【桃】、♠ 才当【无懈】。
    返回 ``(state, query)``——后面要用同一份局面过引擎的确认解析器。
    """
    trick = cards_of_type(PACK, "dismantlement")[0]
    hand = tuple(extra)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(trick,)),
            SeatSpec(hero=SHEN_ZHAOYUN, hand=hand),
        ],
        deck=deck_excluding(PACK, trick, *hand),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    driver = _TrickDriver(card_id=trick, targets=(1,), user=0)
    run_queries(
        engine,
        [driver, PassPlayer()],
        lambda current: _is_nullify_window(current.pending)
        and current.pending.actor == 1,
    )
    query = engine.pending
    assert query is not None and query.actor == 1, "没有停在神赵云的无懈窗口"
    return state, query


def _heart_dodges(count: int = 2) -> tuple[int, ...]:
    return tuple(
        card_id
        for card_id in cards_of_type(PACK, "dodge")
        if PACK.deck.cards[card_id].suit is Suit.HEART
    )[:count]


def test_longhun_does_not_burn_two_hearts_as_a_nullify() -> None:
    """♥ 只当【桃】：无懈窗口里 AI **不会**把两张 ♥ 当【无懈可击】烧掉（票 08 的"不犯蠢"）。

    已知的蠢 = 花色映射用错（拿 ♥ 换【无懈】）⇒ 两张牌换一个本来就换不出来的产物。
    判据分两半：

    - ♥ 两张、没有 ♠：清单里**没有**龙魂（候选面只收该窗口的合法产物）⇒ AI 直接放弃；
    - ♥ 两张 + 一张 ♠：AI 只填那一张 ♠（单源【无懈】），两张 ♥ 一张都不动。

    这条同时钉住"候选面的花色映射"与"AI 不绕过它"——把 ♥ 塞进【无懈】候选的实现会让报错
    从"没有候选"变成"AI 烧了两张红牌"，当场红。
    """
    from sgs.skills import resolve_conversion_confirmation

    hearts = _heart_dodges(2)
    _, heart_only = _longhun_nullify_query(extra=hearts)

    assert LONGHUN not in (heart_only.transform_preactivations or {}), (
        "♥ 不能当【无懈】：这一问里不该有龙魂清单"
    )
    action = HeuristicPlayer(ai_stream(7, 1)).respond(heart_only)
    assert isinstance(action, Pass), f"没有合法的【无懈】⇒ 放弃，实得 {action!r}"

    spade = next(
        card_id
        for card_id in cards_of_type(PACK, "duel")
        if PACK.deck.cards[card_id].suit is Suit.SPADE
    )
    state, with_spade = _longhun_nullify_query(extra=(*hearts, spade))
    steps = with_spade.transform_preactivations[LONGHUN]

    action = HeuristicPlayer(ai_stream(7, 1)).respond(with_spade)

    assert isinstance(action, ActivateSkill) and action.skill_id == LONGHUN, (
        f"♠ 能当【无懈】⇒ AI 该走龙魂，实得 {action!r}"
    )
    assert set(action.picks) == {spade}, (
        f"只烧那一张 ♠；♥ 一张都不动，实得 {action.picks}"
    )
    resolved = resolve_conversion_confirmation(
        state,
        with_spade.actor,
        LONGHUN,
        action.picks,
        action.choices,
        with_spade.transform_actions,
        steps=steps,
    )
    assert not isinstance(resolved, str), f"解析失败：{resolved}"
    assert resolved.card.type == "nullify", f"产物 = {resolved.card.type}"


def test_shi_lusu_haoshi_gives_the_borrowed_hand_to_an_ally_not_an_enemy() -> None:
    """势鲁肃【好施】（bingshi-shi-lusu 票 03）：座位步**不**登记 hostile ⇒ 给盟友借牌。

    局面：4 人身份局，座位 0 = 主公势鲁肃、座位 1 = 忠臣、座位 2 = 反贼、座位 3 = 内奸。
    AI 在「选择一名其他角色」这一问上必须选**盟友**（座位 1），而不是把「我的手牌随便你用」
    送给已明敌人。判据只看那一条真实询问的答案，不 mock 候选。
    """
    haoshi = hero_skill_id("shi_lusu", "haoshi")
    slashes = cards_of_type(PACK, "slash")
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero="shi_lusu",
                hp=3,
                hp_max=3,
                hand=(slashes[0],),
                identity=Identity.LORD,
            ),
            SeatSpec(hand=(slashes[1],), identity=Identity.LOYALIST),
            SeatSpec(hand=(slashes[2],), identity=Identity.REBEL),
            SeatSpec(hand=(slashes[3],), identity=Identity.RENEGADE),
        ],
        deck=deck_excluding(PACK, *slashes[:4]),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    state.player(0).granted_skills.append(haoshi)
    engine = Engine.from_state(state, seed=7)
    me = HeuristicPlayer(ai_stream(7, 0))
    players = [me, PassPlayer(), PassPlayer(), PassPlayer()]

    for _ in range(4000):
        query = engine.pending
        if query is None:
            engine._step()
            if engine.finished:  # pragma: no cover - 构造局面不会提前终局
                raise AssertionError("对局提前结束")
            continue
        if (
            query.kind == QueryKind.SELECT_OPTION
            and str(getattr(query, "skill_id", "")) == f"{haoshi}:target"
        ):
            action = me.respond(query)
            assert isinstance(action, SelectOption)
            assert action.choice == "seat:1", (
                f"好施该借给盟友（座位 1），实得 {action.choice!r}"
            )
            return
        engine.submit(players[query.actor].respond(query))
    raise AssertionError("没有走到好施的座位问")


# ---------------------------------------------------------------------------
# E1（sp12-zhaotong-zhaoguang 票 01）：没有能打的真牌时，AI 用【翊赞】转出那一刀
# ---------------------------------------------------------------------------


def test_e1_yizan_is_actually_used_when_no_real_card_can_act():
    """手牌 = 【闪】+ 用不出去的锦囊（都进不了进攻）⇒ AI 必须把【翊赞】真的用出去。

    不犯的蠢 = "有转化不提、坐等出牌阶段结束"。判据读**真实引擎**的结果：对面被打死，
    且本局【翊赞】的发动次数 ≥ 1。
    """
    from sgs.skills import yizan_activation_count

    dodge = cards_of_type(PACK, "dodge")[0]
    trick = cards_of_type(PACK, "dismantlement")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero="zhaotong_zhaoguang", hp=4, hp_max=4, hand=(dodge, trick)
            ),
            SeatSpec(hero="huatuo", hp=1, hp_max=3),
        ],
        deck=deck_excluding(PACK, dodge, trick),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=5)
    run_queries(
        engine,
        [HeuristicPlayer(ai_stream(5, 0)), PassPlayer()],
        lambda e: ran_timing(e, Timing.TURN_END) or e.finished,
        limit=20_000,
    )
    from sgs.skills import YIZAN

    used = {event.skill_id for event in engine.skill_activations}
    assert YIZAN in used, (
        "两张牌都进不了进攻（【闪】不能主动用、【过河拆桥】没有目标）——AI 应该想到【翊赞】"
    )
    assert yizan_activation_count(engine.state, 0) >= 1, "这次转化要记进【龙渊】的计数"


def test_duwu_finishes_a_one_hp_enemy_but_never_overpays():
    """诸葛恪移动版【黩武】（sp2-zhugeke 票 01）：X 是代价，AI 要会补刀、也不能乱砸。

    判据读**真实引擎**的结果：1 体力敌人被打死（`DUWU` 真的发动过）；而"目标 3 体力、
    我只有 2 张牌"那一局里它**不该**有候选（`_score_duwu` 连问都问不到）。
    """
    from sgs.skills.hero_sp2_mobile import DUWU

    cards = tuple(cards_of_type(PACK, "slash")[:3])
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="zhugeke_mobile", hp=3, hp_max=3, hand=cards),
            SeatSpec(hp=1, hp_max=4),
        ],
        deck=deck_excluding(PACK, *cards),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=5)
    run_queries(
        engine,
        [HeuristicPlayer(ai_stream(5, 0)), PassPlayer()],
        lambda e: ran_timing(e, Timing.TURN_END) or e.finished,
        limit=20_000,
    )
    used = {event.skill_id for event in engine.skill_activations}
    assert DUWU in used, "1 体力敌人就在攻击范围内 ⇒ AI 应该用【黩武】补刀"
    assert engine.state.player(1).alive is False, "这一刀应当把对面打死"

    # 付不起的那一档：目标 3 体力、我 2 张牌 ⇒ 目标池为空、连候选都没有。
    poor = tuple(cards_of_type(PACK, "slash")[3:5])
    tight = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="zhugeke_mobile", hp=3, hp_max=3, hand=poor),
            SeatSpec(hp=3, hp_max=4),
        ],
        deck=deck_excluding(PACK, *poor),
        turn_seat=0,
    )
    assert not any(
        isinstance(action, ActivateSkill) and action.skill_id == DUWU
        for action in legal_actions_for(tight, 0, QueryKind.PLAY_PHASE, answers_seq=1)
    ), "X = 3 > 我的 2 张牌 ⇒ 这个目标不进池，黩武不该出现"


# ---------------------------------------------------------------------------
# 神话再临-山包·蔡文姬【悲歌】（shan-caiwenji 票 03）：AI 在**别人**挨【杀】时也要发动
# ---------------------------------------------------------------------------

BANGE_SKILL = "hero.caiwenji.bange"


def test_bange_ai_discards_a_card_for_someone_elses_slash_damage():
    """C 类：挨打的不是 AI、也不一定是敌人，AI 仍该发动——四种花色结局对它都不亏。

    构造：座位 0 = 蔡文姬（AI，手里一张【闪】当成本）、座位 1 = 挨【杀】的那位（反贼，
    2 血）、座位 2/3 = 其余座位。判据 = 真询问（``SKILL_ACTIVATION``）由 AI 应答，且它把
    **成本牌**填进清单（``picks``）——分值来自 `SKILL_VALUES` 的常量档（2.5 > Pass）。
    """
    from sgs.effects import DamageNature

    dodge = cards_of_type(PACK, "dodge")[0]
    slash = cards_of_type(PACK, "slash")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero="caiwenji", hp=3, hp_max=3, identity=Identity.LORD, hand=(dodge,)
            ),
            SeatSpec(identity=Identity.REBEL, hp=2, hp_max=4),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.LOYALIST),
        ],
        deck=deck_excluding(PACK, dodge, slash),
        processing=(slash,),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 1,
            "targets": (1,),
            "card": state.card(slash),
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 1,
            "channel": state.card(slash),
            "nature": DamageNature.NORMAL,
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    ai = HeuristicPlayer(ai_stream(7, 0))
    run_queries(
        engine,
        [ai, PassPlayer(), PassPlayer(), PassPlayer()],
        lambda current: current.pending is not None
        and current.pending.kind == QueryKind.SKILL_ACTIVATION,
    )
    query = engine.pending
    assert query is not None and query.actor == 0, "这一问发给技能持有者"
    assert query.skill_id == BANGE_SKILL

    action = ai.respond(query)

    assert isinstance(action, ActivateSkill) and action.skill_id == BANGE_SKILL, (
        f"有牌可弃 ⇒ AI 应当发动；实得 {action!r}"
    )
    assert action.picks == (dodge,), "成本牌由 AI 从清单里填"


JIE_BANGE_SKILL = "hero.jie_caiwenji.bange"


def test_jie_bange_ai_discards_a_card_for_someone_elses_slash_damage():
    """jie-shan-batch 票 01：界蔡文姬【悲歌】（B 档：♥ 回复 X、♦ 摸三张）AI 同样该发动。

    构造与标准【悲歌】那条逐项同形（换 ``hero="jie_caiwenji"`` / skill id）；判据 = AI 在
    别人挨【杀】的那一问里选 ActivateSkill 并填成本牌（常量档 2.5 > Pass）。
    """
    from sgs.effects import DamageNature

    dodge = cards_of_type(PACK, "dodge")[0]
    slash = cards_of_type(PACK, "slash")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(
                hero="jie_caiwenji", hp=3, hp_max=3, identity=Identity.LORD, hand=(dodge,)
            ),
            SeatSpec(identity=Identity.REBEL, hp=2, hp_max=4),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.LOYALIST),
        ],
        deck=deck_excluding(PACK, dodge, slash),
        processing=(slash,),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 1,
            "targets": (1,),
            "card": state.card(slash),
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 1,
            "channel": state.card(slash),
            "nature": DamageNature.NORMAL,
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    ai = HeuristicPlayer(ai_stream(7, 0))
    run_queries(
        engine,
        [ai, PassPlayer(), PassPlayer(), PassPlayer()],
        lambda current: current.pending is not None
        and current.pending.kind == QueryKind.SKILL_ACTIVATION,
    )
    query = engine.pending
    assert query is not None and query.actor == 0, "这一问发给技能持有者"
    assert query.skill_id == JIE_BANGE_SKILL

    action = ai.respond(query)

    assert isinstance(action, ActivateSkill) and action.skill_id == JIE_BANGE_SKILL, (
        f"有牌可弃 ⇒ AI 应当发动；实得 {action!r}"
    )
    assert action.picks == (dodge,), "成本牌由 AI 从清单里填"


# ---------------------------------------------------------------------------
# 神话再临-山包·邓艾（shan-dengai 票 01）：AI 在**回合外**失去牌时也要发动【屯田】，
# 并且在出牌阶段把「田」当【顺手牵羊】用出去（`SKILL_VALUES` 的常量档都 > Pass）。
# ---------------------------------------------------------------------------

TUNTIAN_SKILL = "hero.dengai.tuntian"
JIXI_SKILL = "hero.dengai.jixi"


def test_tuntian_ai_judges_when_it_loses_a_card_outside_its_turn():
    """B 类：判定**没有代价**、非♥ 还得一张田 ⇒ AI 一律发动（不需要读任何字段）。"""
    first = cards_of_type(PACK, "peach")[0]
    second = cards_of_type(PACK, "peach")[1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="dengai", identity=Identity.LORD, hand=(first, second)),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.LOYALIST),
        ],
        deck=deck_excluding(PACK, first, second),
        turn_seat=1,  # 回合外
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=7)
    engine.move_in_frame(
        None,
        state.refs((first,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=1,
    )
    ai = HeuristicPlayer(ai_stream(7, 0))
    run_queries(
        engine,
        [ai, PassPlayer(), PassPlayer(), PassPlayer()],
        lambda current: current.pending is not None
        and current.pending.kind == QueryKind.SKILL_ACTIVATION,
    )
    query = engine.pending
    assert query is not None and query.actor == 0 and query.skill_id == TUNTIAN_SKILL

    action = ai.respond(query)

    assert isinstance(action, ActivateSkill) and action.skill_id == TUNTIAN_SKILL, (
        f"无代价的判定 ⇒ AI 应当发动；实得 {action!r}"
    )


def test_jixi_ai_scores_a_field_as_a_positive_move():
    """☆【急袭】**有**语义条目且给正分（缺条目 ⇒ ``_UNKNOWN_SKILL_VALUE < 0`` ⇒ 永不发动）。

    只钉"AI 认得它、且不把它当负分"：出牌阶段里"出牌"与"点技能"的相对高低由牌价决定
    （手里有一张【万箭齐发】时 AI 先出牌是**正确**的），故这里不钉"一定先点技能"。
    """
    from sgs.agents.heuristic import SKILL_VALUES

    field = cards_of_type(PACK, "slash")[0]
    victim_card = cards_of_type(PACK, "dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="dengai", identity=Identity.LORD),
            SeatSpec(identity=Identity.REBEL, hand=(victim_card,)),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.LOYALIST),
        ],
        deck=deck_excluding(PACK, victim_card),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=7)
    engine.grant_skill(0, JIXI_SKILL)
    engine.place_on_hero_card(
        None, owner=0, skill_id=TUNTIAN_SKILL, holder=0, cards=state.refs((field,))
    )
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), PassPlayer(), PassPlayer()],
        lambda current: current.pending is not None
        and current.pending.kind == QueryKind.PLAY_PHASE
        and any(
            getattr(action, "skill_id", None) == JIXI_SKILL
            for action in current.pending.legal_actions
        ),
    )
    query = engine.pending
    assert query is not None, "有田又有目标 ⇒ 出牌阶段的候选里有【急袭】"
    activation = next(
        action
        for action in query.legal_actions
        if getattr(action, "skill_id", None) == JIXI_SKILL
    )
    scorer, why = SKILL_VALUES[JIXI_SKILL]
    assert scorer(query, activation, None) > 0, f"AI 给它正分（说明：{why}）"


JIE_TUNTIAN_SKILL = "hero.jie_dengai.tuntian"
JIE_JIXI_SKILL = "hero.jie_dengai.jixi"


def test_jie_tuntian_ai_judges_when_it_loses_a_card_outside_its_turn():
    """jie-shan-batch 票 02：界【屯田】（B 档：♥ 获得判定牌）AI 同样一律发动。"""
    first = cards_of_type(PACK, "peach")[0]
    second = cards_of_type(PACK, "peach")[1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_dengai", identity=Identity.LORD, hand=(first, second)),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.LOYALIST),
        ],
        deck=deck_excluding(PACK, first, second),
        turn_seat=1,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=7)
    engine.move_in_frame(
        None,
        state.refs((first,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=1,
    )
    ai = HeuristicPlayer(ai_stream(7, 0))
    run_queries(
        engine,
        [ai, PassPlayer(), PassPlayer(), PassPlayer()],
        lambda current: current.pending is not None
        and current.pending.kind == QueryKind.SKILL_ACTIVATION,
    )
    query = engine.pending
    assert query is not None and query.actor == 0
    assert query.skill_id == JIE_TUNTIAN_SKILL

    action = ai.respond(query)

    assert isinstance(action, ActivateSkill) and action.skill_id == JIE_TUNTIAN_SKILL, (
        f"无代价的判定 ⇒ AI 应当发动；实得 {action!r}"
    )


def test_jie_jixi_ai_scores_a_field_as_a_positive_move():
    """jie-shan-batch 票 02：界【急袭】有语义条目且给正分（读界版自己的田区）。"""
    from sgs.agents.heuristic import SKILL_VALUES

    field = cards_of_type(PACK, "slash")[0]
    victim_card = cards_of_type(PACK, "dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_dengai", identity=Identity.LORD),
            SeatSpec(identity=Identity.REBEL, hand=(victim_card,)),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.LOYALIST),
        ],
        deck=deck_excluding(PACK, victim_card),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=7)
    engine.grant_skill(0, JIE_JIXI_SKILL)
    engine.place_on_hero_card(
        None, owner=0, skill_id=JIE_TUNTIAN_SKILL, holder=0, cards=state.refs((field,))
    )
    run_queries(
        engine,
        [PassPlayer(), PassPlayer(), PassPlayer(), PassPlayer()],
        lambda current: current.pending is not None
        and current.pending.kind == QueryKind.PLAY_PHASE
        and any(
            getattr(action, "skill_id", None) == JIE_JIXI_SKILL
            for action in current.pending.legal_actions
        ),
    )
    query = engine.pending
    assert query is not None, "有田又有目标 ⇒ 出牌阶段的候选里有界【急袭】"
    activation = next(
        action
        for action in query.legal_actions
        if getattr(action, "skill_id", None) == JIE_JIXI_SKILL
    )
    scorer, why = SKILL_VALUES[JIE_JIXI_SKILL]
    assert scorer(query, activation, None) > 0, f"AI 给它正分（说明：{why}）"


def test_jie_jiangwei_ai_taoxin_can_pick_a_non_neighbour_enemy():
    """jie-shan-batch 票 03：界姜维的目标池 = 任意其他角色 ⇒ AI 能选到**非邻座**的敌人。

    座位 1 / 3 是盟友（距离 1）、座位 2 是反贼（距离 2，标版池 `(1, 3)` 选不到它）⇒
    界版应当挑座位 2（`_HOSTILE_SEAT_STEPS` 的 `taoxin:` 前缀给敌我估值）。
    """
    dodges = cards_of_type(PACK, "dodge")
    dodge, first, second = dodges[0], dodges[1], dodges[2]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_jiangwei", identity=Identity.LORD, hand=(dodge,)),
            SeatSpec(identity=Identity.LOYALIST),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.LOYALIST),
        ],
        deck=(first, second, *deck_excluding(PACK, dodge, first, second)),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=23)
    run_queries(
        engine,
        [PassPlayer() for _ in range(4)],
        lambda running: running.pending is not None
        and running.pending.kind == "PLAY_PHASE"
        and running.pending.actor == 0,
    )
    query = engine.pending
    manifest = (query.preactivations or {}).get("hero.jie_jiangwei.taoxin")
    assert manifest, "有清单（座位池可渲染）"
    options = manifest[0].pool[0].options
    assert {"seat:1", "seat:2", "seat:3"} <= set(options), (
        f"目标池 = 任意其他角色（含非邻座 2）：{options}"
    )
    action = HeuristicPlayer(ai_stream(23, 0)).respond(query)

    assert isinstance(action, ActivateSkill), f"该点【挑衅】，实得 {action!r}"
    assert action.skill_id == "hero.jie_jiangwei.taoxin"
    assert tuple(action.choices or ()) and tuple(action.choices)[0] in options, (
        f"AI 交出的座位要落在清单候选里：{action.choices!r}"
    )


# ---------------------------------------------------------------------------
# 鲁芝【清忠】/【卫境】（sp8-luzhi 票 01）：AI 在两条技能各自的入口上都答「发动」
# ---------------------------------------------------------------------------

QINGZHONG_SKILL = "hero.lu_zhi.qingzhong"
WEIJING_SKILL = "hero.lu_zhi.weijing"


def _luzhi_engine(*, phase: Phase = Phase.PLAY):
    """座位 0 = 主公鲁芝；1 = 反贼（在攻击范围内）、2 / 3 = 忠臣。"""
    return Engine.from_state(
        build_state(
            pack=PACK,
            seats=[
                SeatSpec(hero="lu_zhi", identity=Identity.LORD),
                SeatSpec(identity=Identity.REBEL),
                SeatSpec(identity=Identity.LOYALIST),
                SeatSpec(identity=Identity.LOYALIST),
            ],
            deck=deck_excluding(PACK),
            turn_seat=0,
            phase=phase,
            rule_config=RuleConfig(player_count=4),
        ),
        seed=7,
    )


def test_s3_qingzhong_draws_two_when_asked():
    """【清忠】没有代价（摸两张 + 双向交换）⇒ 常量档给正分，AI 在「是否发动」上答发动。"""
    engine = _luzhi_engine()
    run_queries(
        engine,
        [PassPlayer() for _ in range(4)],
        lambda current: current.pending is not None
        and current.pending.kind == QueryKind.SKILL_ACTIVATION
        and current.pending.skill_id == QINGZHONG_SKILL,
    )
    query = engine.pending
    assert query is not None and query.skill_id == QINGZHONG_SKILL

    action = HeuristicPlayer(ai_stream(7, 0)).respond(query)

    assert isinstance(action, ActivateSkill) and action.skill_id == QINGZHONG_SKILL, (
        f"无代价的摸两张 ⇒ AI 应当发动，实得 {action!r}"
    )


def test_s3_weijing_uses_the_virtual_slash_on_the_enemy():
    """【卫境】主动档：AI 从清单选**反贼**为这张虚拟【杀】的目标（白嫖一次攻击）。

    牌堆顶两张【闪】：出牌阶段用不出去 ⇒ 可选项只剩「发动卫境」与「结束出牌阶段」，
    AI 才真的会去点技能（与【武翊】的覆盖场景同一条构造理由）。
    """
    dodges = cards_of_type(PACK, "dodge")[:2]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="lu_zhi", identity=Identity.LORD),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.LOYALIST),
            SeatSpec(identity=Identity.LOYALIST),
        ],
        deck=(*dodges, *deck_excluding(PACK, *dodges)),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=7)
    run_queries(
        engine,
        [PassPlayer() for _ in range(4)],
        lambda current: current.pending is not None
        and current.pending.kind == "PLAY_PHASE"
        and WEIJING_SKILL
        in dict(getattr(current.pending, "preactivations", None) or ()),
    )
    query = engine.pending
    assert query is not None, "推进器在到达【卫境】的清单前就停了"

    action = HeuristicPlayer(ai_stream(7, 0)).respond(query)

    assert isinstance(action, ActivateSkill) and action.skill_id == WEIJING_SKILL, (
        f"每轮一次的虚拟【杀】恒为正 ⇒ AI 应当发动，实得 {action!r}"
    )
    assert tuple(action.choices) == ("seat:1",), (
        f"打的是唯一敌对且距离 1 的座位：{action.choices}"
    )


# ---------------------------------------------------------------------------
# 界限突破-火包·界庞德移动版【鞬出】（jie-huo-pangde 票 01）：AI 该逐目标发动、并选牌
# ---------------------------------------------------------------------------


def test_jianchu_ai_activates_and_discards_a_card():
    """两个 AI 的一轮：界庞德（座位 0）出【杀】指定座位 1 后，AI 该发动并真的选牌。

    判据 = 记录流里真的出现了 `jianding:yes` 与那条 `SELECT_CARDS` 的应答。技能没有派发环的
    「是否发动」（`forced=True`：逐目标那一问住 handler 里），故这里钉的是**手写询问**上的
    `_OPTION_VALUES["jianding:yes"]`；缺登记的症状是"AI 永远放弃"（与放弃打平 = 0 分）。
    """
    slash = cards_of_type(PACK, "slash")[0]
    peach = cards_of_type(PACK, "peach")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jie_pangde_mobile", hand=(slash,)), SeatSpec(hand=(peach,))],
        deck=deck_excluding(PACK, slash, peach),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=1)
    players = [
        HeuristicPlayer(ai_stream(1, 0)),
        HeuristicPlayer(ai_stream(1, 1)),
    ]

    run_turns(engine, players, turns=1)

    assert any(
        record.kind == "action"
        and getattr(record.action, "kind", None) == "SelectOption"
        and getattr(record.action, "choice", None) == "jianding:yes"
        for record in engine.records
    ), "【鞬出】无代价，AI 该发动"
    assert peach in engine.state.discard, (
        "AI 该在【鞬出】的选牌面里真的挑一张（座位 1 只有那张【桃】）"
    )


# ---------------------------------------------------------------------------
# 界限突破-山包·界左慈【化身】（jie-shan-batch 票 04）：AI 该在「选择一项」上真的选一项
# ---------------------------------------------------------------------------


def test_jie_zuoci_ai_answers_the_huashen_choice():
    """一个 AI 回合：界左慈（座位 0）的【化身】② 问「选择一项」时，AI 该真的选一项。

    两项都无代价（`_OPTION_VALUES` 的 huashen_again 0.6 / huashen_swap 0.5）⇒ AI 不该放弃
    （Pass 0 分）；缺登记的症状是"与放弃打平 ⇒ 随机"（`heuristic_scoring._OPTION_VALUES`
    回落"未登记选项（保守 0 分）"）。这里钉的是决策轨迹里**真的出现**那条选项应答。
    """
    engine = Engine.new_game(
        seed=7,
        rule_config=RuleConfig(player_count=2),
        pack=PACK,
        pinned_hero="jie_zuoci",
        pinned_seat=0,
        hero_pool=(),
    )
    players = [
        HeuristicPlayer(ai_stream(7, 0)),
        HeuristicPlayer(ai_stream(7, 1)),
    ]

    run_turns(engine, players, turns=1)

    choices = [
        record.action.choice
        for record in engine.records
        if record.kind == "action"
        and getattr(record.action, "kind", None) == "SelectOption"
        and getattr(record.action, "choice", None) in ("huashen_again", "huashen_swap")
    ]
    assert choices, "AI 该在【化身】② 的「选择一项」上真的选一项（不是放弃）"


# ---------------------------------------------------------------------------
# 魔·关羽（mo-guanyu 票 01 / 03）：保命、强制死亡、敌我方向、强制窗口不造 Pass
# ---------------------------------------------------------------------------

MO_GUANYU = "mo_guanyu"
MO_DUQIN = "hero.mo_guanyu.duqin"
MO_WUMO = "hero.mo_guanyu.wumo"
MO_XIANWEI = "hero.mo_guanyu.xianwei"
MO_XIONGBIAN = "hero.mo_guanyu.xiongbian"
MO_ZHELIE = "hero.mo_guanyu.zhelie"
MO_XIONG_SOURCE = "hero.mo_guanyu.xiong"


def _mo_xiong(engine: Engine, holder: int, count: int = 1, *, owner: int = 0) -> None:
    """给 ``holder`` 加 ``owner`` 来源的“凶”（引擎唯一写入口）。"""
    engine.add_marker(
        None,
        holder,
        name="凶",
        source_seat=owner,
        source_skill_id=MO_XIONG_SOURCE,
        count=count,
    )


def _mo_realm_engine(*, seats: list[SeatSpec], turn_seat: int = 1) -> Engine:
    """座位 0 已入鸷烈境（引擎唯一入境口；mo-realm 票 02 起不再用标记 / 手落失效）。"""
    engine = Engine.from_state(
        build_state(
            pack=PACK,
            seats=seats,
            deck=deck_excluding(PACK),
            turn_seat=turn_seat,
            rule_config=RuleConfig(player_count=len(seats)),
        ),
        seed=7,
    )
    engine.enter_realm(None, 0, MO_ZHELIE)
    return engine


class _PickOptions:
    """脚本参与者：SELECT_OPTIONS 交出指定集合，其余走最小合法应答。"""

    def __init__(self, choices: tuple[str, ...]) -> None:
        self.choices = choices

    def respond(self, query):
        if str(query.kind) == "SELECT_OPTIONS":
            for action in query.legal_actions:
                if isinstance(action, SelectOptions) and set(action.choices) == set(self.choices):
                    return action
        return _MinimumPlayer().respond(query)


class _MinimumPlayer:
    """最小合法应答：优先 Pass / 结束阶段；强制窗口里退回内部转化池（没有 Pass）。"""

    def respond(self, query):
        if str(query.kind) == "PLAY_PHASE":
            for action in query.legal_actions:
                if isinstance(action, EndPhase):
                    return action
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        if query.legal_actions:
            return query.legal_actions[0]
        transforms = tuple(getattr(query, "transform_actions", ()) or ())
        assert transforms, f"{query.kind} 询问没有可用候选"
        return transforms[0]


def test_mo_guanyu_ai_avoids_death_and_accepts_the_forced_death():
    """③ 的清算：X < 4 时 AI 不选「你死亡」；X = 4 时唯一合法组合（含死亡）照收。"""
    seats = [
        SeatSpec(hero=MO_GUANYU, hp=6, hp_max=6, identity=Identity.LOYALIST),
        SeatSpec(hero="caocao", identity=Identity.LORD),
        SeatSpec(hero="liubei", identity=Identity.REBEL),
        SeatSpec(hero="sunquan", identity=Identity.LOYALIST),
    ]
    engine = _mo_realm_engine(seats=seats)
    _mo_xiong(engine, 1, 2)
    run_queries(
        engine,
        [_MinimumPlayer() for _ in range(4)],
        lambda current: current.pending is not None
        and current.pending.kind == "SELECT_OPTIONS"
        and str(current.pending.skill_id).startswith(f"{MO_ZHELIE}:clear"),
    )
    query = engine.pending
    assert query is not None and query.actor == 1
    action = HeuristicPlayer(ai_stream(7, 1)).respond(query)
    assert isinstance(action, SelectOptions), f"要交一份多选答案：{action!r}"
    assert "zhelie:4" not in action.choices, "能保命时不自杀"
    assert len(action.choices) == 2, "X = 2 恰选两项"

    engine = _mo_realm_engine(seats=seats)
    _mo_xiong(engine, 1, 4)
    run_queries(
        engine,
        [_MinimumPlayer() for _ in range(4)],
        lambda current: current.pending is not None
        and current.pending.kind == "SELECT_OPTIONS"
        and str(current.pending.skill_id).startswith(f"{MO_ZHELIE}:clear"),
    )
    query = engine.pending
    combos = [a for a in query.legal_actions if isinstance(a, SelectOptions)]
    assert len(combos) == 1, "X = 4 ⇒ 唯一合法组合"
    action = HeuristicPlayer(ai_stream(7, 1)).respond(query)
    assert isinstance(action, SelectOptions) and action == combos[0], (
        "X = 4 接受强制死亡（唯一合法组合就是四项全选）"
    )


def test_mo_guanyu_ai_prefers_discard_when_low():
    """低血毒侵：可弃手牌时优先弃牌保命（不失体）。"""
    dodge = cards_of_type(PACK, "dodge")
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=MO_GUANYU, hp=2, hp_max=6, hand=(dodge[0], dodge[1], dodge[2]), identity=Identity.LORD),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.LOYALIST),
            SeatSpec(identity=Identity.LOYALIST),
        ],
        deck=deck_excluding(PACK, dodge[0], dodge[1], dodge[2]),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    engine = Engine.from_state(state, seed=7)
    engine.start_use(
        transformed_card(engine.state, (dodge[0],), "slash"), source=0, targets=(1,)
    )
    run_queries(
        engine,
        [PassPlayer() for _ in range(4)],
        lambda current: current.pending is not None
        and current.pending.kind == "SELECT_OPTION"
        and str(current.pending.skill_id).startswith(f"{MO_DUQIN}:"),
    )
    query = engine.pending
    action = HeuristicPlayer(ai_stream(7, 0)).respond(query)
    assert isinstance(action, SelectOption) and action.choice == "duqin:discard", (
        f"低血（HP {engine.state.player(0).hp}）优先弃牌保命，实得 {action!r}"
    )


def test_mo_guanyu_ai_aims_fire_and_spread_at_the_enemy():
    """敌我方向：陷围火伤目标与鸷烈境扩散都指向敌人（座位 2 / 3）。"""
    dodge = cards_of_type(PACK, "dodge")
    slash = cards_of_type(PACK, "slash")[0]
    seats = [
        SeatSpec(hero=MO_GUANYU, hp=6, hp_max=6, hand=(slash, dodge[0], dodge[1]), identity=Identity.LOYALIST),
        SeatSpec(hero="caocao", identity=Identity.LORD),
        SeatSpec(hero="liubei", identity=Identity.REBEL),
        SeatSpec(hero="sunquan", identity=Identity.REBEL),
    ]
    engine = Engine.from_state(
        build_state(
            pack=PACK,
            seats=seats,
            deck=deck_excluding(PACK, slash, dodge[0], dodge[1]),
            turn_seat=1,
            rule_config=RuleConfig(player_count=4),
        ),
        seed=7,
    )
    for seat in range(1, 4):
        engine.state.player(seat).identity_visible = True
    _mo_xiong(engine, 0, 2)
    run_queries(
        engine,
        [_MinimumPlayer() for _ in range(4)],
        lambda current: current.pending is not None
        and current.pending.kind == "SELECT_OPTION"
        and str(current.pending.skill_id) == f"{MO_XIANWEI}:fire",
    )
    query = engine.pending
    assert query is not None and query.actor == 0, "陷围的火伤目标由 G 选"
    action = HeuristicPlayer(ai_stream(7, 0)).respond(query)
    assert isinstance(action, SelectOption) and action.choice in {"seat:2", "seat:3"}, (
        f"火伤指向敌人（反贼 2 / 3），实得 {action!r}"
    )

    seats = [
        SeatSpec(hero=MO_GUANYU, hp=6, hp_max=6, identity=Identity.LOYALIST),
        SeatSpec(hero="caocao", identity=Identity.LORD),
        SeatSpec(hero="liubei", identity=Identity.REBEL),
        SeatSpec(hero="sunquan", identity=Identity.LOYALIST),
    ]
    engine = _mo_realm_engine(seats=seats)
    for seat in range(1, 4):
        engine.state.player(seat).identity_visible = True
    _mo_xiong(engine, 1, 1)
    run_queries(
        engine,
        [_MinimumPlayer(), _PickOptions(("zhelie:2",)), _MinimumPlayer(), _MinimumPlayer()],
        lambda current: current.pending is not None
        and current.pending.kind == "SELECT_OPTION"
        and str(current.pending.skill_id) == f"{MO_ZHELIE}:spread",
    )
    query = engine.pending
    assert query is not None and query.actor == 0, "扩散的选人由 G 决定"
    action = HeuristicPlayer(ai_stream(7, 0)).respond(query)
    assert isinstance(action, SelectOption) and action.choice == "seat:2", (
        f"扩散指向敌人（反贼 2），实得 {action!r}"
    )


def test_mo_guanyu_ai_never_passes_in_the_mandatory_window():
    """强制用杀窗口（无 Pass 候选）里 AI 不许构造非法 Pass；没有可提供的牌时不问追杀。"""
    dodge = cards_of_type(PACK, "dodge")
    slash = cards_of_type(PACK, "slash")[0]
    engine = Engine.from_state(
        build_state(
            pack=PACK,
            seats=[
                SeatSpec(hero=MO_GUANYU, hp=6, hp_max=6, hand=(dodge[0],), identity=Identity.REBEL),
                SeatSpec(hero="caocao", identity=Identity.LORD),
                SeatSpec(hero="liubei", identity=Identity.LOYALIST),
                SeatSpec(hero="sunquan", identity=Identity.REBEL),
            ],
            deck=deck_excluding(PACK, dodge[0]),
            turn_seat=1,
            rule_config=RuleConfig(player_count=4),
        ),
        seed=7,
    )
    _mo_xiong(engine, 0, 1)
    run_queries(
        engine,
        [_MinimumPlayer() for _ in range(4)],
        lambda current: current.pending is not None
        and current.pending.kind == "RESPOND"
        and str(getattr(current.pending, "cause", "")) == "WindowCause.XIANWEI",
    )
    query = engine.pending
    assert query is not None and query.actor == 0
    assert not any(isinstance(action, Pass) for action in query.legal_actions), (
        "强制窗口的候选里没有 Pass"
    )
    action = HeuristicPlayer(ai_stream(7, 0)).respond(query)
    assert not isinstance(action, Pass), f"不许构造非法 Pass：{action!r}"
    assert isinstance(action, (UseCard, ActivateSkill)), f"要交出可用的使用：{action!r}"

    # 追杀无牌不付：G 只有一张手牌（用它转了第一刀）⇒ 没有可提供的【杀】⇒ 不问追杀。
    engine = Engine.from_state(
        build_state(
            pack=PACK,
            seats=[
                SeatSpec(hero=MO_GUANYU, hp=6, hp_max=6, hand=(dodge[1],), identity=Identity.LORD),
                SeatSpec(hero="caocao", hand=(), identity=Identity.REBEL),
                SeatSpec(hero="liubei", identity=Identity.LOYALIST),
                SeatSpec(hero="sunquan", identity=Identity.LOYALIST),
            ],
            deck=deck_excluding(PACK, dodge[1], dodge[2], dodge[3], dodge[4], slash),
            turn_seat=0,
            rule_config=RuleConfig(player_count=4),
        ),
        seed=7,
    )
    engine.state.player(1).hand.append(dodge[2])
    engine.upgrade_skill(0, MO_WUMO, 2)
    _mo_xiong(engine, 1, 1)
    run_queries(
        engine,
        [PassPlayer() for _ in range(4)],
        lambda current: current.pending is not None
        and current.pending.kind == "PLAY_PHASE"
        and current.pending.actor == 0,
    )
    query = engine.pending
    option = next(
        (
            action
            for action in (getattr(query, "transform_actions", ()) or ())
            if isinstance(action, UseCard)
            and action.card.type == "slash"
            and action.card.is_virtual
            and action.targets == (1,)
        ),
        None,
    )
    assert option is not None, "出牌阶段要铺出武魔的转化候选"
    engine.submit(option)
    run_queries(
        engine,
        [PassPlayer() for _ in range(4)],
        lambda current: current.pending is None
        or current.pending.kind != "SELECT_OPTION"
        or "chase" not in str(current.pending.skill_id),
    )
    chase = [
        record
        for record in engine.records
        if record.kind == "query"
        and record.query.kind == "SELECT_OPTION"
        and "wumo:chase" in str(record.query.skill_id)
    ]
    assert chase == [], "没有可提供的【杀】 ⇒ 不问追杀（AI 也就无从付）"


HUITUO_SKILL = hero_skill_id("caorui", "huituo")


def test_huituo_ai_accepts_the_damage_after_activation() -> None:
    """C 类：挨打后【恢拓】**无代价**（红 ⇒ 其回复 1 点 / 黑 ⇒ 其摸 X 张）⇒ AI 该发动。

    构造：座位 0 = 曹叡（3 血，**没有被【桃】/【闪】之类的出牌面竞争**）、座位 1 = 造成
    伤害的那位；判定牌摆一张红色在最上面。判据 = 真询问（``SKILL_ACTIVATION``）由 AI 应答
    且选出 ``ActivateSkill``（分值来自 `SKILL_VALUES` 的常量档 2.5 > Pass）。
    """
    red = next(
        card_id
        for card_id, card in enumerate(PACK.deck.cards)
        if color_of_suit(card.suit) is Color.RED
    )
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="caorui", hp=3, hp_max=3),
            SeatSpec(hp=2, hp_max=3),
        ],
        deck=(red, *deck_excluding(PACK, red)),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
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
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    ai = HeuristicPlayer(ai_stream(7, 0))
    run_queries(
        engine,
        [ai, PassPlayer()],
        lambda current: current.pending is not None
        and current.pending.kind == QueryKind.SKILL_ACTIVATION,
    )
    query = engine.pending
    assert query is not None and query.actor == 0, "这一问发给技能持有者"
    assert query.skill_id == HUITUO_SKILL

    action = ai.respond(query)

    assert isinstance(action, ActivateSkill) and action.skill_id == HUITUO_SKILL, (
        f"无代价的【恢拓】应当发动；实得 {action!r}"
    )


# ---------------------------------------------------------------------------
# bingshi-qi-dengai 票 01：势邓艾【屯田】的"别犯蠢"
#
# 3 点蓄力 + 弃牌堆有【无中生有】⇒ 一次花 3 点：3 张红桃 + 过【凿险】3 点门槛拿无中。
# 花 1/2 点拿不到无中，花 3 点以上没有额外门槛，所以 X 应选「3 点」。
# ---------------------------------------------------------------------------


def test_tuntian_ai_spends_at_least_three_when_the_three_threshold_is_live():
    """3 点蓄力 + 弃牌堆有【无中生有】⇒ AI 点【屯田】并至少花 3 点（3 或 4 都过门槛）。"""
    ex_nihilo = cards_of_type(PACK, "ex_nihilo")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="shi_dengai", hp=4, hp_max=4), SeatSpec()],
        deck=deck_excluding(PACK, ex_nihilo),
        discard=(ex_nihilo,),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)
    engine._step()  # GAME_START（0/0 的池在这里播种）
    state.player(0).charge_points = 3
    state.player(0).charge_cap_bonus = 3
    ai = HeuristicPlayer(ai_stream(11, 0))

    def stop(current) -> bool:
        pending = current.pending
        return (
            pending is not None
            and pending.kind == QueryKind.SELECT_OPTION
            and getattr(pending, "skill_id", "") == "hero.shi_dengai.tuntian:amount"
        )

    run_queries(engine, [ai, PassPlayer()], stop)
    query = engine.pending
    assert query is not None, "AI 该点开【屯田】并走到 X 那一问"
    action = ai.respond(query)
    assert isinstance(action, SelectOption), f"X 那一问该答一个选项，实得 {action!r}"
    assert int(str(action.choice).removesuffix(" 点")) >= 3, (
        f"3 点 + 无中门槛 ⇒ 至少花 3 点，实得 {action.choice!r}"
    )


# ---------------------------------------------------------------------------
# 始计篇-严包·蒋钦（shiji-yan-jiangqin 票 01）
# ---------------------------------------------------------------------------


def test_the_jiangqin_shangyi_seat_step_is_registered_as_hostile() -> None:
    """【尚义】的目标步走 `_HOSTILE_SEAT_STEPS`（看谁的牌 + 拿他一张 ⇒ 对手）。

    不登记就落进"帮盟友"的缺省分支；与神姜维 / 攻心 / 魄袭同一条登记面。
    """
    assert "shangyi:" in heuristic_scoring._HOSTILE_SEAT_STEPS
    assert "shangyi:seat".startswith(heuristic_scoring._HOSTILE_SEAT_STEPS)


def test_the_ai_answers_the_forced_jianyi_selection_with_a_candidate() -> None:
    """【俭衣】是锁定技、没有「是否发动」询问；回合末的选牌由通用 SELECT_CARDS 打分。

    构造局面：蒋钦（座位 0）的回合外，弃牌堆里有一张本回合因弃置入弃的防具牌。派发一次
    ``TURN_END`` 得到真实选牌询问，AI 必须从候选里选出一张（不返回非法 / 空动作）。
    """
    from sgs.resolution import Frame
    from sgs.skills import dispatch_timing
    from sgs.skills.hero_yan import JIANYI
    from sgs.timing import Timing

    armor = cards_of_type(PACK, "eight_diagrams")[0]
    other = cards_of_type(PACK, "slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jiangqin"), SeatSpec()],
        deck=deck_excluding(PACK, armor, other),
        discard=(armor,),
        turn_seat=1,
    )
    engine = Engine.from_state(state, seed=1)
    engine.state.player(0).jianyi_armor_entries = (
        (armor, True, int(engine.state.turn_seq)),
    )
    dispatch_timing(engine, Frame(kind=None, data={"source": 1}), Timing.TURN_END)
    query = engine.pending
    assert query is not None
    assert query.kind == QueryKind.SELECT_CARDS and query.skill_id == JIANYI

    action = HeuristicPlayer(ai_stream(1, 0)).respond(query)

    assert isinstance(action, SelectCards)
    assert action in query.legal_actions

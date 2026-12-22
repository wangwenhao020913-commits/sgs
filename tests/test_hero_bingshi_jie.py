"""兵势篇-节包：势赵云【武翊】【摧锋】（bingshi-jie 票 01）。

用户 2026-11-18 签的 13 条口径（票面「用户裁定」表）里，本文件逐条钉住能被机械断言的那些：

- **Q1** = 属性【杀】并入【杀】：四个牌名 ⇒ X 上限 4；
- **Q2** = ① 的两个窗口共用「每轮限一次」（响应面只有被【杀】要求**使用**【闪】那一扇；
  「视为**使用**」⇒ 万箭 / 南蛮 / 决斗的**打出**窗口不参与，用户 2026-11-18 复核）；
- **Q3** = 出牌阶段只给【杀】（预发动清单里**没有**【闪】这一项）；
- **Q5** = ④ 回填到 4（多于 4 自己选弃、少于 4 摸到 4），不碰手牌上限；
- **Q6** = 摧锋在**自己**的回合末不提供候选（门槛 = 【决斗】不能指定自己为目标）；
- **Q7 / Q8** = +X 动态、卡牌级（双方都吃）——票面注意 2 的 ``1+2+1+1=5`` 逐字复现；
- **Q10** = 座位标签「武翊 X」常驻（X = 0 也画）。
"""

from __future__ import annotations

from typing import Any

import pytest

from sgs.data import CardTagType, RuleConfig, SkillType, hero_skill_id, load_content_pack
from sgs.effects import (
    CandidateScope,
    ModifierContext,
    ModifierPoint,
    check_count,
    check_targets,
)
from sgs.engine import Engine
from sgs.skills import CATALOG, PROVIDERS
from sgs.skills.active import (
    _wuyi_name_of,
    _wuyi_range_exempt,
    _wuyi_unlimited_basics,
)
from sgs.skills.hero_bingshi import (
    GONGMO,
    SHI_HUANJIE,
    ZHENGSHUO,
    _cuifeng_condition,
    _cuifeng_damage_bonus,
    _gongmo_condition,
)
from sgs.skills.qice import SHI_HUANJIE_QICE, XUNYOU_QICE
from sgs.skills.virtual import pure_virtual_card
from sgs.state import (
    ActivateSkill,
    RespondMode,
    CardRef,
    CardTag,
    EndPhase,
    FrameKind,
    GameState,
    MoveReason,
    Pass,
    Phase,
    PlayCard,
    DiscardCards,
    QueryKind,
    Reforge,
    SelectCards,
    SelectOption,
    UseCard,
    Zone,
    ZoneRef,
)
from sgs.resolution import Frame, Tag, has_tag
from sgs.skills.catalog import MATCH_OWNER_KEY
from sgs.skills.move_after import MOVE_EVENT_KEY, MoveEvent
from sgs.timing import Timing

from support import (
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    run_queries,
)

PACK = load_content_pack(deck_profile="standard_108")
PACK_160 = load_content_pack(deck_profile="standard_ex_160")

WUYI = hero_skill_id("shi_zhaoyun", "wuyi")
CUIFENG = hero_skill_id("shi_zhaoyun", "cuifeng")
HERO = "shi_zhaoyun"


# ---------------------------------------------------------------------------
# 数据面 / 声明面
# ---------------------------------------------------------------------------


def test_the_pack_ships_the_hero_with_both_skills() -> None:
    """数据面：兵势篇-节包装载得出势赵云（真名赵云、蜀、4 体力），两条技能都在 CATALOG 里。"""
    from sgs.data import hero_by_id, hero_skill_ids

    hero = hero_by_id(HERO)
    assert hero is not None
    assert hero.name == "势赵云"
    assert hero.true_name == "赵云"
    assert hero.hp_max == 4
    assert hero_skill_ids(HERO) == (WUYI, CUIFENG)
    assert WUYI in CATALOG and CUIFENG in CATALOG


def test_wuyi_keeps_all_four_faces_on_one_declaration() -> None:
    """武翊：每轮限次 / 座位标签 / 三条强制钩子 / 两个修饰器 + 提供者，**一条声明**装齐。"""
    definition = CATALOG[WUYI]
    assert definition.per_round_limit is True
    assert definition.badge is not None
    assert [hook.timing for hook in definition.hooks] == [
        Timing.USE_ON_USE,
        Timing.PLAY_ON_PLAY,
        Timing.MOVE_AFTER,
    ]
    assert all(hook.forced for hook in definition.hooks), "④ 与计数都不问「是否发动」"
    points = {modifier.point for modifier in definition.modifiers}
    assert points == {
        ModifierPoint.CANDIDATES,
        ModifierPoint.COUNT_LIMIT,
        ModifierPoint.TARGET_RANGE_EXEMPT,
    }
    assert WUYI in PROVIDERS, "① 的【闪】那一半走提供者面（`dodge` 窗口）"


def test_cuifeng_declares_the_round_limit_and_the_card_level_bonus() -> None:
    """摧锋：每轮限次 + 四条钩子 + 一个 `DAMAGE_DEAL_AMOUNT` 修饰器。"""
    definition = CATALOG[CUIFENG]
    assert definition.per_round_limit is True
    assert [hook.timing for hook in definition.hooks] == [
        Timing.TURN_END,
        Timing.PLAY_ON_PLAY,
        Timing.TURN_START,
        Timing.RESOLVE_AFTER_END,
    ]
    assert {modifier.point for modifier in definition.modifiers} == {
        ModifierPoint.DAMAGE_DEAL_AMOUNT
    }


# ---------------------------------------------------------------------------
# 武翊：X 的牌名口径（Q1）
# ---------------------------------------------------------------------------


def _card(pack, type_id: str) -> Any:
    for card in pack.deck.cards:
        if card.type == type_id:
            return card
    raise AssertionError(f"{type_id} 不在牌堆里")


def test_wuyi_counts_only_four_names_and_merges_attribute_slashes() -> None:
    """Q1 = A：X 只数【杀】【闪】【桃】【酒】；火【杀】/ 雷【杀】并入【杀】。"""
    assert _wuyi_name_of(PACK_160, _card(PACK_160, "slash")) == "slash"
    assert _wuyi_name_of(PACK_160, _card(PACK_160, "fire_slash")) == "slash"
    assert _wuyi_name_of(PACK_160, _card(PACK_160, "thunder_slash")) == "slash"
    assert _wuyi_name_of(PACK_160, _card(PACK_160, "dodge")) == "dodge"
    assert _wuyi_name_of(PACK_160, _card(PACK_160, "peach")) == "peach"
    assert _wuyi_name_of(PACK_160, _card(PACK_160, "wine")) == "wine"
    assert _wuyi_name_of(PACK_160, _card(PACK_160, "duel")) is None, "锦囊不算"


# ---------------------------------------------------------------------------
# 武翊：②③ 的门槛（查询期）
# ---------------------------------------------------------------------------


def _wuyi_state(*, names: tuple[str, ...], seats: int = 3) -> GameState:
    specs = [SeatSpec(hero=HERO)]
    specs.extend(SeatSpec() for _ in range(seats - 1))
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=deck_excluding(PACK),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    state.player(0).wuyi_names = names
    return state


def test_wuyi_second_and_third_tiers_are_query_time_gates() -> None:
    """② 无次数限制（X≥2）与 ③ 无距离限制（X≥3）都是**查询期**现算。"""
    slash = pure_virtual_card(_wuyi_state(names=()), "slash")
    for names, expect_tier2, expect_tier3 in (
        (("slash",), False, False),
        (("slash", "dodge"), True, False),
        (("slash", "dodge", "peach"), True, True),
    ):
        state = _wuyi_state(names=names)
        ctx = ModifierContext(subject=0, owner=0, card=slash)
        assert (_wuyi_unlimited_basics(state, ctx, 1) is None) is expect_tier2
        exempt = _wuyi_range_exempt(state, ctx, ())
        assert (len(exempt) == 3) is expect_tier3


def test_wuyi_second_tier_lifts_the_slash_use_limit() -> None:
    """②：X ≥ 2 之后同一回合能连续出【杀】（引擎的 `check_count` 读同一条修饰器）。"""
    state = _wuyi_state(names=("slash",))
    slash = pure_virtual_card(state, "slash")
    state.player(0).card_use_counts["slash"] = 1
    assert check_count(state, 0, slash) is True, "X = 1 时照常受 1 张的限制"
    state.player(0).wuyi_names = ("slash", "dodge")
    assert check_count(state, 0, slash) is False, "X ≥ 2 之后无次数限制"


def test_wuyi_third_tier_lets_the_virtual_slash_reach_anyone() -> None:
    """③：X ≥ 3 之后目标池不再受距离限制（求值点就在 `check_targets` 的 ②）。"""
    state = _wuyi_state(names=("slash", "dodge"))
    slash = pure_virtual_card(state, "slash")
    near = check_targets(state, 0, slash)
    state.player(0).wuyi_names = ("slash", "dodge", "peach")
    far = check_targets(state, 0, slash)
    assert set(near) <= set(far)
    assert set(far) == {1, 2}, "三座全在攻击范围内"


# ---------------------------------------------------------------------------
# 摧锋：发动门槛（Q6）与每轮限两次
# ---------------------------------------------------------------------------


class _Frame:
    def __init__(self, **data: Any) -> None:
        self.data = dict(data)


class _Host:
    def __init__(self, state: GameState) -> None:
        self.state = state


def _cuifeng_state(*, round_uses: int = 0) -> GameState:
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=HERO), SeatSpec(), SeatSpec()],
        deck=deck_excluding(PACK),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    if round_uses:
        from sgs.skills.catalog import instance_key, resolve_instances

        for instance in resolve_instances(state):
            if instance.skill_id == CUIFENG and instance.owner == 0:
                state.round_use_counts[instance_key(instance)] = round_uses
    return state


def test_cuifeng_is_a_gate_on_my_own_turn_end() -> None:
    """Q6 = B：触发面看**每个**回合末，但当前回合角色是自己时不提供候选。"""
    from sgs.skills.catalog import MATCH_OWNER_KEY

    state = _cuifeng_state()
    host = _Host(state)
    other_turn = _Frame(**{MATCH_OWNER_KEY: 0, "source": 1})
    own_turn = _Frame(**{MATCH_OWNER_KEY: 0, "source": 0})
    assert _cuifeng_condition(host, other_turn) is True, "别人的回合末可以发动"
    assert _cuifeng_condition(host, own_turn) is False, "自己的回合末是门槛"


def test_cuifeng_stops_after_two_in_a_round() -> None:
    """「每轮限两次」：第三次同一轮不再提供候选。"""
    from sgs.skills.catalog import MATCH_OWNER_KEY

    host = _Host(_cuifeng_state(round_uses=2))
    frame = _Frame(**{MATCH_OWNER_KEY: 0, "source": 1})
    assert _cuifeng_condition(host, frame) is False


# ---------------------------------------------------------------------------
# 摧锋：+X 的卡牌级与动态（Q7 / Q8）
# ---------------------------------------------------------------------------


def test_cuifeng_bonus_is_card_level_and_live() -> None:
    """+X 只认**那张牌**，且 X 每次现读（`cui_feng_plays`）。"""
    state = _cuifeng_state()
    duel = pure_virtual_card(state, "duel")
    state.player(0).cui_feng_duel = int(duel.card_id)
    state.player(0).cui_feng_plays = 4

    # 赵云是来源（决斗赢的那一侧）⇒ 加。
    assert _cuifeng_damage_bonus(
        state, ModifierContext(subject=0, target=1, owner=0, card=duel), 1
    ) == 5
    # 赵云是**受伤**那一侧、来源是对手（`subject=1`）⇒ 同样加（卡牌级）。
    assert _cuifeng_damage_bonus(
        state, ModifierContext(subject=1, target=0, owner=0, card=duel), 1
    ) == 5
    # X 变了立刻跟着变（动态）。
    state.player(0).cui_feng_plays = 1
    assert _cuifeng_damage_bonus(
        state, ModifierContext(subject=0, target=1, owner=0, card=duel), 1
    ) == 2
    # 别的牌不吃这张记账。
    other = pure_virtual_card(state, "slash")
    assert _cuifeng_damage_bonus(
        state, ModifierContext(subject=0, target=1, owner=0, card=other), 1
    ) == 1


# ---------------------------------------------------------------------------
# 武翊 ① 的【闪】窗口（Q2）：只认"使用【闪】"那一问，不替玩家"打出【闪】"
# ---------------------------------------------------------------------------


def _dodge_window_offers(type_id: str) -> list[Any]:
    """让座位 1 对座位 0 使用一张 ``type_id``，回座位 0 那一问的候选（技能 id 列表）。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=HERO), SeatSpec()],
        deck=deck_excluding(PACK),
        turn_seat=1,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=1),
    )
    state.player(0).wuyi_names = ("slash",)
    engine = Engine.from_state(state, seed=21)
    engine.start_use(pure_virtual_card(state, type_id), source=1, targets=(0,))

    class _Pass:
        def respond(self, query):
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
            return query.legal_actions[0]

    players = [_Pass(), _Pass()]
    for _ in range(120):
        if engine.pending is None:
            engine._step()
            if engine.finished:
                break
            continue
        query = engine.pending
        offers = [
            getattr(action, "skill_id", None)
            for action in query.legal_actions
            if isinstance(action, ActivateSkill)
        ]
        if query.actor == 0 and offers:
            return offers
        engine.submit(players[query.actor].respond(query))
    return []


def test_wuyi_is_offered_when_a_slash_asks_for_a_used_dodge() -> None:
    """① 的响应面：被【杀】要求**使用**【闪】时点得出武翊（唯一的响应窗口）。"""
    assert "hero.shi_zhaoyun.wuyi" in _dodge_window_offers("slash")


@pytest.mark.parametrize("type_id", ("arrow_barrage", "barbarian_invasion", "duel"))
def test_wuyi_does_not_answer_play_card_windows(type_id: str) -> None:
    """反例：牌面写「视为**使用**」⇒ 万箭 / 南蛮 / 决斗的"**打出**"窗口不参与。

    用户 2026-11-18 复核逐字：「武翊确实只能使用而非打出」（先按"也该能打出"放开过四扇，
    同日回退）。
    """
    assert "hero.shi_zhaoyun.wuyi" not in _dodge_window_offers(type_id)


def test_wuyi_provider_only_answers_slash_or_dodge_requests() -> None:
    """反例：窗口要的牌名不是【杀】/【闪】（求桃 / 无懈）⇒ 不参与（产物牌名收口）。"""
    from sgs.skills.active import _wuyi_dodge_payable

    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=HERO), SeatSpec()],
        deck=deck_excluding(PACK),
        turn_seat=0,
    )
    state.player(0).wuyi_names = ("slash",)
    ctx = ModifierContext(subject=0, owner=0, scope=CandidateScope.DODGE)
    assert _wuyi_dodge_payable(state, ctx, "dodge") is True
    assert _wuyi_dodge_payable(state, ctx, "slash") is False, "打出【杀】的窗口不参与"
    assert _wuyi_dodge_payable(state, ctx, "peach") is False
    played = ModifierContext(
        subject=0, owner=0, scope=CandidateScope.DODGE, respond_mode=RespondMode.PLAY
    )
    assert _wuyi_dodge_payable(state, played, "dodge") is False, "万箭的「打出【闪】」不参与"


# ---------------------------------------------------------------------------
# 引擎级：武翊 ④ 把手牌数拉回 4（Q5）
# ---------------------------------------------------------------------------


class _Script:
    """最小脚本：出牌阶段打一张【杀】（若合法）、其余放弃 / 结束阶段。"""

    def __init__(self, *, slash_target: int | None = None, killer: bool = False) -> None:
        self.slash_target = slash_target
        self.killer = killer
        self.play_queries = 0

    def respond(self, query):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "SKILL_ACTIVATION":
            if getattr(query, "skill_id", None) == CUIFENG:
                return next(
                    action
                    for action in query.legal_actions
                    if isinstance(action, ActivateSkill)
                    and action.skill_id == CUIFENG
                )
            return next(
                action for action in query.legal_actions if isinstance(action, Pass)
            )
        if kind == "PLAY_PHASE":
            self.play_queries += 1
            if self.slash_target is not None and self.play_queries == 1:
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.type == "slash":
                        return action
            return next(
                action for action in query.legal_actions if isinstance(action, EndPhase)
            )
        if kind == "SELECT_CARDS":
            for action in query.legal_actions:
                if isinstance(action, SelectCards):
                    return action
            return Pass()
        if kind == "RESPOND":
            for action in query.legal_actions:
                if isinstance(action, PlayCard) and action.card.type == "slash":
                    return action
            return next(
                action for action in query.legal_actions if isinstance(action, Pass)
            )
        return next(
            (
                action
                for action in query.legal_actions
                if not isinstance(action, PlayCard)
            ),
            query.legal_actions[0],
        )


def _finish_turn(engine, players, *, turns: int = 1):
    """跑到 ``turns`` 个完整回合（``TURN_AFTER_END``）为止（与【镇骨】组的驱动同一条）。"""

    def stop(e) -> bool:
        return sum(
            1
            for record in e.records
            if record.kind == "timing" and record.timing is Timing.TURN_AFTER_END
        ) >= turns

    run_queries(engine, players, stop)


# ---------------------------------------------------------------------------
# 实机报障：两套"产生【杀】"的技能同时在场时，转化清单的步骤预览把界面拖进死路
# ---------------------------------------------------------------------------


def _play_phase_payload(*, with_serpent_spear: bool):
    """出牌阶段的第一问 + 网页载荷（武翊已解锁；可选装【丈八蛇矛】多一份转化清单）。"""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    from sgs_web.projection import pending_payload  # noqa: E402

    hand = cards_of_type(PACK, "dodge")[:2]
    equip = (cards_of_type(PACK, "serpent_spear")[0],) if with_serpent_spear else ()
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=HERO, hand=tuple(hand), equip=equip),
            SeatSpec(),
        ],
        deck=deck_excluding(PACK, *hand, *equip),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    state.player(0).wuyi_names = ("slash",)
    engine = Engine.from_state(state, seed=31)
    players = [_Script(), _Script()]
    run_queries(engine, players, lambda e: _is_kind(e.pending, "PLAY_PHASE"))
    return engine, pending_payload(engine.pending, human_seat=0)


def test_preview_flag_is_off_when_a_conversion_manifest_shares_the_query() -> None:
    """实机报障（2026-11-18）：【武翊】的清单 + 【丈八蛇矛】的转化清单同在出牌阶段时，载荷曾
    按 any 声明 `preview`（有一份有流水线就置真）⇒ 点【丈八蛇矛】发一次预览、端点按"没有
    预发动清单"拒掉、界面落到「取不到候选，请重试」。判据必须是 **all**：这一问下发的每份
    清单都有流水线才声明。"""
    engine, payload = _play_phase_payload(with_serpent_spear=True)
    assert engine.pending is not None
    assert "preview" not in payload, "混合了没有流水线的转化清单 ⇒ 整问都不该声明步骤预览"


def test_preview_flag_stays_on_when_every_manifest_is_flow_backed() -> None:
    """正面控制：同一局面**不装**丈八（只剩武翊那份有流水线的清单）⇒ 照旧声明 `preview`。"""
    engine, payload = _play_phase_payload(with_serpent_spear=False)
    assert engine.pending is not None
    assert payload.get("preview") is True


class _RecastScript:
    """最小脚本：出牌阶段**重铸**指定的那张牌；`SELECT_CARDS` 按面挑 ``picks`` 张。"""

    def __init__(self, *, reforge_card: int | None = None, picks: int = 1) -> None:
        self.reforge_card = reforge_card
        self.picks = picks
        self.discard_queries: list[Any] = []
        self.probe: Any = None
        """可选回调：在**应答之前**看一眼这一问（`query_context` 只在挂起期间可算）。"""

    def respond(self, query):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "PLAY_PHASE":
            if self.reforge_card is not None:
                for action in query.legal_actions:
                    if isinstance(action, Reforge) and action.card.card_id == self.reforge_card:
                        self.reforge_card = None
                        return action
            return next(
                action for action in query.legal_actions if isinstance(action, EndPhase)
            )
        if kind == "SELECT_CARDS":
            self.discard_queries.append(query)
            if self.probe is not None:
                self.probe(query)
            for action in query.legal_actions:
                if isinstance(action, SelectCards) and len(action.picks) == self.picks:
                    return action
            return next(
                action for action in query.legal_actions if isinstance(action, SelectCards)
            )
        if kind == "DISCARD":
            self.discard_queries.append(query)
            return next(
                action
                for action in query.legal_actions
                if isinstance(action, DiscardCards) and len(action.cards) == query.count
            )
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def _run_turn(engine, players, *, turns: int = 1):
    def stop(e) -> bool:
        return sum(
            1
            for record in e.records
            if record.kind == "timing" and record.timing is Timing.TURN_AFTER_END
        ) >= turns

    run_queries(engine, players, stop)


def test_wuyi_fixes_the_hand_again_after_the_reforge_draw() -> None:
    """实机报障（用户 2026-11-18）：重铸依次做"失去一张 → 摸一张"，④ 在同一帧里要回填**两次**。

    手里 4 张（含【铁索连环】）⇒ 重铸失去它（3）→ ④ 补到 4 → 重铸自己摸 1（5）→ ④ 必须
    再问一次"将手牌数调整为4张"。旧实现在同一条帧里复用了第一次的询问答案（那几张牌早已
    不在手里），表现为"手牌 5 了却没有弃牌询问"。
    """
    recast = cards_of_type(PACK_160, "iron_chain")[0]
    others = cards_of_type(PACK_160, "dodge")[:3]
    state = build_state(
        pack=PACK_160,
        seats=[SeatSpec(hero=HERO, hand=(recast, *others)), SeatSpec()],
        deck=deck_excluding(PACK_160, recast, *others),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=61)
    script = _RecastScript(reforge_card=recast)
    contexts: list[dict[str, Any]] = []

    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    from sgs_web.projection import query_context  # noqa: E402

    script.probe = lambda query: contexts.append(query_context(engine, query) or {})
    players = [script, _Script()]
    # 摸牌阶段会先把牌补到 6 张——那一段与本票无关（会先触发一次④）。故等进到出牌阶段，
    # 再把"已解锁 + 手牌恰 4 张（含铁索）"摆好。
    run_queries(engine, players, lambda e: _is_kind(e.pending, "PLAY_PHASE"))
    state.player(0).wuyi_names = ("slash", "dodge", "peach", "wine")
    state.player(0).hand = [recast, *others]
    # 重铸在第一次出牌阶段询问里打出；它的两次④询问由脚本自己答（每次弃 1 张），
    # 跑完回到出牌阶段。
    engine.submit(script.respond(engine.pending))
    run_queries(engine, players, lambda e: _is_kind(e.pending, "PLAY_PHASE"))

    assert len(script.discard_queries) == 1, "重铸的摸牌之后必须再问一次"
    assert script.discard_queries[0].spec.total == (1, 1)
    assert len(engine.state.player(0).hand) == 4, "弃回 4 张"
    # 询问文案取技能的分步文案（用户 2026-11-18 逐字：不要"从选择面里选择要交出的牌"）
    assert contexts, "选牌询问应当被记录"
    assert contexts[0]["requirement"] == "将手牌数调整为4张", contexts[0]


def test_the_discard_phase_asks_once_and_does_not_refill_chase() -> None:
    """实机报障（用户 2026-11-18）：弃牌阶段只做一次"弃置至手牌上限"，不因④回填而反复问。

    局面：体力 3（手牌上限 3）、武翊已解锁第 4 档。摸牌阶段拿到 4 张 ⇒ 弃 1 张；④ 立刻把
    手牌补回 4 —— 旧实现按"计数仍 > 上限"再问一次，于是摸一张弃一张无限循环。
    """
    hand = cards_of_type(PACK, "dodge")[:2]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=HERO, hand=tuple(hand), hp=3, hp_max=3),
            SeatSpec(hp=4, hp_max=4),
        ],
        deck=deck_excluding(PACK, *hand),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    state.player(0).wuyi_names = ("slash", "dodge", "peach", "wine")
    engine = Engine.from_state(state, seed=62)
    script = _RecastScript()
    players = [script, _Script()]
    _run_turn(engine, players)

    assert len(script.discard_queries) == 1, "弃牌阶段只问一次"
    assert len(engine.state.player(0).hand) == 4, "弃一张后 ④ 补回 4"


def _is_kind(pending, name: str) -> bool:
    return pending is not None and str(
        getattr(pending.kind, "value", pending.kind)
    ) == name


def _play_one_slash_from_hand(*, names: tuple[str, ...], seed: int) -> Any:
    """把局面前推到出牌阶段的第一问，再把"4 张手牌（含一张【杀】）"摆好并打出那张【杀】。

    为什么要**手动摆牌**：引擎从回合起点跑起（准备 / 判定 / 摸牌），摸牌阶段会先给 2 张；
    本组要钉的是"用掉一张之后手牌数变成几"，故等出牌阶段到齐了再把牌面摆成确定值。
    返回**打完这张【杀】、回到出牌阶段**的引擎（此时 ④ 的回填已经跑完）。
    """
    slash = cards_of_type(PACK, "slash")[0]
    fillers = [
        card_id
        for card_id in range(len(PACK.deck.cards))
        if PACK.deck.cards[card_id].type != "slash"
    ][:3]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=HERO, hand=(slash, *fillers)),
            SeatSpec(),
        ],
        deck=deck_excluding(PACK, slash, *fillers),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=seed)
    players = [_Script(slash_target=1), _Script()]
    run_queries(engine, players, lambda e: _is_kind(e.pending, "PLAY_PHASE"))

    state.player(0).hand = [slash, *fillers]
    state.player(0).wuyi_names = names
    players[0].play_queries = 0
    engine.submit(players[0].respond(engine.pending))
    run_queries(engine, players, lambda e: _is_kind(e.pending, "PLAY_PHASE"))
    return engine


def test_wuyi_restores_the_hand_to_four_after_a_use() -> None:
    """④：X ≥ 4 时，使用一张手牌后手牌数立刻回到 4（从牌堆补 1 张）。"""
    engine = _play_one_slash_from_hand(
        names=("slash", "dodge", "peach", "wine"), seed=11
    )
    assert len(engine.state.player(0).hand) == 4, "用掉 1 张后立刻补回 4"


def test_wuyi_does_not_touch_the_hand_before_the_fourth_name() -> None:
    """反例：X < 4 时④不生效——用掉一张就是 3 张。"""
    engine = _play_one_slash_from_hand(names=("slash",), seed=12)
    assert len(engine.state.player(0).hand) == 3, "没解锁第 4 档就不回填"
    assert engine.state.player(0).wuyi_names == ("slash",), "牌名不重复记"


# ---------------------------------------------------------------------------
# 引擎级：摧锋的伤害 = 1 + X（Q7 / Q8 的逐字场景）
# ---------------------------------------------------------------------------


def test_cuifeng_duel_deals_one_plus_the_live_slash_count() -> None:
    """用户注意 2 的逐字场景：本回合已有 2 张打出，决斗里双方各打出 1 张 ⇒ 1+4 = 5 点。"""
    from sgs.skills.catalog import MATCH_OWNER_KEY

    slashes = cards_of_type(PACK, "slash")[:3]
    state = build_state(
        pack=PACK,
        # 座位 0 = 势赵云（回合外）；座位 1 = 当前回合角色（6 体力，挨 5 点后还剩 1）。
        seats=[
            SeatSpec(hero=HERO, hand=tuple(slashes[:2])),
            SeatSpec(hp=6, hp_max=6, hand=(slashes[2],)),
        ],
        deck=deck_excluding(PACK, *slashes),
        turn_seat=1,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=1),
    )
    engine = Engine.from_state(state, seed=13)
    players = [_Script(), _Script()]
    # 先走到当前回合的出牌阶段（`TURN_START` 的簿记在它之前就跑完了、会把计数清 0），
    # 再摆"本回合此前已打出 2 张【杀】"。
    run_queries(engine, players, lambda e: _is_kind(e.pending, "PLAY_PHASE"))
    engine.state.player(0).cui_feng_plays = 2
    _finish_turn(engine, players)

    assert engine.state.player(1).hp == 1, "1（基础）+ 4（本回合打出）= 5 点"
    assert engine.state.player(0).cui_feng_duel is None, "一次使用结算完就清账"


def test_cuifeng_is_not_offered_on_my_own_turn_end_in_a_real_turn() -> None:
    """Q6 = B 的引擎级对照：自己的回合末**没有**这条「是否发动」询问。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=HERO), SeatSpec()],
        deck=deck_excluding(PACK),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=14)
    players = [_Script(), _Script()]
    _finish_turn(engine, players)

    asked = [
        record
        for record in engine.records
        if record.kind == "query"
        and getattr(record.query, "skill_id", None) == CUIFENG
    ]
    assert asked == [], "自己的回合末不提供候选"


def test_the_wuyi_badge_shows_the_unlocked_name_count() -> None:
    """Q10：座位标签「武翊 X」常驻，X = 0 也画（与【勤政】同一条 fail-closed 例外）。"""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    from sgs_web.projection import BADGE_PROVIDERS  # noqa: E402

    builder = BADGE_PROVIDERS[WUYI][0][1]
    state = _wuyi_state(names=())
    assert builder(state, 0) == {"tag": "wuyi", "label": "武翊 0"}
    state.player(0).wuyi_names = ("slash", "dodge")
    assert builder(state, 0) == {"tag": "wuyi", "label": "武翊 2"}


# ---------------------------------------------------------------------------
# 兵势篇-节包·势陆郁生（bingshi-jie-lu-yusheng 票 01）：【润微】【霜怀】
# ---------------------------------------------------------------------------

LU_YUSHENG = "shi_lu_yusheng"
RUNWEI = hero_skill_id(LU_YUSHENG, "runwei")
SHUANGHUAI = hero_skill_id(LU_YUSHENG, "shuanghuai")


def _lu_engine(*, hand=(), hand1=(), equip=(), discard=(), tally=3):
    """三座局面：0 = 势陆郁生、1/2 = 别人；``hand1`` 是 1 号的手牌。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=LU_YUSHENG, hand=hand, equip=equip),
            SeatSpec(hand=hand1),
            SeatSpec(),
        ],
        deck=deck_excluding(PACK, *hand, *hand1, *equip, *discard),
        discard=discard,
        turn_seat=0,
    )
    del tally
    return state, Engine.from_state(state, seed=1)


def test_the_pack_ships_lu_yusheng_with_both_skills() -> None:
    """数据面：势陆郁生（真名陆郁生、吴、女、3 体力）两条技能都在 CATALOG 里。"""
    from sgs.data import hero_by_id, hero_skill_ids

    hero = hero_by_id(LU_YUSHENG)
    assert hero is not None
    assert hero.name == "势陆郁生"
    assert hero.true_name == "陆郁生"
    assert hero.kingdom == "wu"
    assert hero.hp_max == 3
    assert hero_skill_ids(LU_YUSHENG) == (RUNWEI, SHUANGHUAI)
    assert RUNWEI in CATALOG and SHUANGHUAI in CATALOG


def test_runwei_declares_the_preactivation_and_the_three_hooks() -> None:
    """润微：A 族 + 预发动 + `MOVE_AFTER` / `PHASE_PLAY_END` / `TURN_START` 三条钩子。"""
    definition = CATALOG[RUNWEI]
    assert definition.preactivated is True
    assert [hook.timing for hook in definition.hooks] == [
        Timing.MOVE_AFTER,
        Timing.PHASE_PLAY_END,
        Timing.TURN_START,
    ]
    assert definition.hooks[0].forced and definition.hooks[0].bookkeeping
    assert definition.hooks[1].forced and not definition.hooks[1].bookkeeping
    assert definition.hooks[2].forced and definition.hooks[2].bookkeeping


def test_shuanghuai_declares_the_damage_take_hook_and_the_option_step() -> None:
    """霜怀：`DAMAGE_TAKE` 钩子 + 一步选项；预发动（清单渲得出）。"""
    definition = CATALOG[SHUANGHUAI]
    assert definition.preactivated is True
    assert [hook.timing for hook in definition.hooks] == [Timing.DAMAGE_TAKE]
    assert definition.hooks[0].condition is not None
    assert definition.hooks[0].flow is not None
    assert len(definition.hooks[0].flow.steps) == 1


def test_runwei_marks_every_seat_that_gained_a_card_this_turn() -> None:
    """Q4 严格：**任何**进手牌的移动（含摸牌）都记进「本回合获得过牌」掩码。"""
    from sgs.skills.active import (
        _runwei_gained_seats,
        _runwei_mark_gained,
        _runwei_move,
    )
    from sgs.skills.move_after import MOVE_EVENT_KEY, MoveEvent

    state, engine = _lu_engine(hand1=cards_of_type(PACK, "dodge")[:1])
    card_id = int(state.player(1).hand[0])
    frame = Frame(
        kind=FrameKind.SKILL,
        data={
            MATCH_OWNER_KEY: 0,
            "skill_owner": 0,
            MOVE_EVENT_KEY: MoveEvent(
                cards=(state.card(card_id),),
                from_zone=ZoneRef(Zone.DECK),
                to_zone=ZoneRef(Zone.HAND, 2),
                reason=MoveReason.DRAW,
                owner=2,
                after_holder=2,
                actor=2,
            ),
        },
    )
    _runwei_move(engine, frame)
    assert _runwei_gained_seats(state, 0) == frozenset({2})

    # 自己的摸牌同样计入（兵粮寸断跳摸牌才有区别——那是"没发生获得"，不是特判）。
    _runwei_mark_gained(state, 0, 0)
    assert _runwei_gained_seats(state, 0) == frozenset({0, 2})


def test_runwei_tag_follows_the_card_and_is_cleared_when_it_leaves_the_hand() -> None:
    """Q5：标记随牌；牌离开手牌 ⇒ 标记立刻消失（不是等阶段末）。"""
    from sgs.skills.active import _runwei_move

    hand = cards_of_type(PACK, "dodge")[:1]
    state, engine = _lu_engine(hand1=hand)
    card_id = int(state.player(1).hand[0])
    engine.add_card_tag(
        card_id,
        CardTag(tag_type=CardTagType.RUNWEI, owner=0, skill_id=RUNWEI),
    )
    assert state.has_card_tag(card_id, CardTagType.RUNWEI)

    frame = Frame(
        kind=FrameKind.SKILL,
        data={
            MATCH_OWNER_KEY: 0,
            "skill_owner": 0,
            MOVE_EVENT_KEY: MoveEvent(
                cards=(state.card(card_id),),
                from_zone=ZoneRef(Zone.HAND, 1),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=1,
                after_holder=None,
                actor=1,
            ),
        },
    )
    _runwei_move(engine, frame)
    assert not state.has_card_tag(card_id, CardTagType.RUNWEI), "离手即失标"


def test_runwei_accumulates_every_card_lost_in_one_operation() -> None:
    """票 04b：累计读**整条操作失去的张数**，不是首条移动的 ``len(event.cards)``。

    构造：X = 2；一次跨区分组的操作弃掉手牌 1 + 装备 1 ⇒ 一次记 2 ⇒ 「每阶段限一次」的
    再次发动解锁。旧读法取首条移动的 ``len(event.cards)``（跨区分组里恰好 1）⇒ 停在 1。
    """
    from sgs.skills.active import (
        _runwei_bump_activation,
        _runwei_flags,
        _runwei_move,
        _runwei_write,
    )
    from sgs.skills.catalog import (
        _RUNWEI_EXTRA,
        _RUNWEI_LAST_GAIN_MASK,
        _RUNWEI_LAST_GAIN_SHIFT,
        _RUNWEI_LOST_MASK,
        _RUNWEI_LOST_SHIFT,
    )
    from sgs.skills.move_after import MoveOperation, MoveStep

    hand_card = cards_of_type(PACK, "dodge")[0]
    equip_card = cards_of_type(PACK, "eight_diagrams")[0]
    state, engine = _lu_engine(hand=(hand_card,), equip=(equip_card,))
    _runwei_bump_activation(state, 0)
    flags = _runwei_flags(state, 0)
    _runwei_write(
        state,
        0,
        (flags & ~_RUNWEI_LAST_GAIN_MASK) | (2 << _RUNWEI_LAST_GAIN_SHIFT),
    )
    steps = (
        MoveStep(
            cards=(state.card(hand_card),),
            from_zone=ZoneRef(Zone.HAND, 0),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=0,
            actor=0,
        ),
        MoveStep(
            cards=(state.card(equip_card),),
            from_zone=ZoneRef(Zone.EQUIP, 0),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=0,
            actor=0,
        ),
    )
    frame = Frame(
        kind=FrameKind.SKILL,
        data={
            MATCH_OWNER_KEY: 0,
            "skill_owner": 0,
            MOVE_EVENT_KEY: MoveEvent(
                cards=steps[0].cards,
                from_zone=steps[0].from_zone,
                to_zone=steps[0].to_zone,
                reason=steps[0].reason,
                owner=0,
                after_holder=None,
                actor=0,
                operation=MoveOperation(cause=None, actor=0, moves=steps),
            ),
        },
    )

    _runwei_move(engine, frame)

    lost = (_runwei_flags(state, 0) & _RUNWEI_LOST_MASK) >> _RUNWEI_LOST_SHIFT
    assert lost == 2, "一条操作里失去 2 张 ⇒ 累计 +2（不是首条那 1 张）"
    assert _runwei_flags(state, 0) & _RUNWEI_EXTRA, "累计到 X = 2 ⇒ 第二次发动解锁"


def test_runwei_phase_end_discards_my_tagged_cards_and_clears_the_rest() -> None:
    """Q5 寿命②：本阶段末弃置**我手里**的润微牌；别人手里的标记一并清掉。"""
    from sgs.skills.active import _runwei_phase_end

    mine = cards_of_type(PACK, "dodge")[:2]
    theirs = cards_of_type(PACK, "peach")[:1]
    state, engine = _lu_engine(hand=mine, hand1=theirs)
    for card_id in (*mine, *state.player(1).hand):
        engine.add_card_tag(
            int(card_id),
            CardTag(tag_type=CardTagType.RUNWEI, owner=0, skill_id=RUNWEI),
        )
    frame = Frame(
        kind=FrameKind.SKILL,
        data={MATCH_OWNER_KEY: 0, "skill_owner": 0, "source": 0},
    )
    _runwei_phase_end(engine, frame)

    assert not state.player(0).hand or all(
        card_id not in state.player(0).hand for card_id in mine
    ), "我手里的润微牌被弃置"
    assert all(int(card_id) in state.discard for card_id in mine)
    assert not any(
        state.has_card_tag(int(card_id), CardTagType.RUNWEI)
        for card_id in state.player(1).hand
    ), "别人手里的润微标记也在本阶段末清掉"


def test_runwei_second_activation_is_gated_by_the_extra_bit_and_the_strict_pool() -> None:
    """Q3/Q4：失去 X 张后解锁再次发动；目标池排除本回合获得过牌的座位。"""
    from sgs.effects import ModifierContext
    from sgs.skills.active import (
        _runwei_bump_activation,
        _runwei_mark_gained,
        _runwei_offers,
        _runwei_write,
    )
    from sgs.skills.catalog import _RUNWEI_EXTRA

    state, _engine = _lu_engine()
    ctx = ModifierContext(
        owner=0, subject=0, scope=CandidateScope.PLAY, skill_id=RUNWEI
    )
    assert _runwei_offers(state, ctx, ()) != (), "首次发动有候选"

    _runwei_bump_activation(state, 0)
    assert _runwei_offers(state, ctx, ()) == (), "用掉首次、未解锁 ⇒ 无候选"

    _runwei_write(state, 0, (state.skill_state[_key(state)] | _RUNWEI_EXTRA))
    assert _runwei_offers(state, ctx, ()) != (), "解锁后再次可发动"

    _runwei_mark_gained(state, 0, 0)
    _runwei_mark_gained(state, 0, 1)
    _runwei_mark_gained(state, 0, 2)
    assert _runwei_offers(state, ctx, ()) == (), "全场都获得过牌 ⇒ 目标池空、不提供候选"


def _key(state: GameState) -> str:
    from sgs.skills.active import _runwei_state_key

    key = _runwei_state_key(state, 0)
    assert key is not None
    return key


def test_shuanghuai_option_two_is_greyed_without_a_peach() -> None:
    """Q10 = A：弃牌堆没有【桃】⇒ 第 2 项列出但置灰；有【桃】⇒ 两项都亮。"""
    from sgs.skills.hero_bingshi import _shuanghuai_disabled

    peach = cards_of_type(PACK, "peach")[0]
    state, _engine = _lu_engine(discard=(peach,))
    assert _shuanghuai_disabled(state, None, 0, {}) == ()
    state.discard.clear()
    assert _shuanghuai_disabled(state, None, 0, {}) == ("shuanghuai:peach",)


def test_shuanghuai_first_activation_has_no_follow_up_and_prevents_the_whole_damage() -> None:
    """Q9 = A：首次无"上一次"⇒ 不比较、无额外效果；Q11：选项效果先结算（防止整次伤害）。"""
    from sgs.skills.hero_bingshi import _shuanghuai_effect, _shuanghuai_last

    state, engine = _lu_engine()
    hand_before = len(state.player(0).hand)
    frame = Frame(
        kind=FrameKind.DAMAGE,
        data={"target": 1, "skill_owner": 0, "source": 0, "targets": (1,), "amount": 1},
    )
    engine.stack.push(frame)
    _shuanghuai_effect(engine, frame, {"choice": "shuanghuai:prevent"})

    from sgs.resolution import has_tag

    assert has_tag(frame, Tag.PREVENTED), "整次伤害被防止"
    assert _shuanghuai_last(state, 0) == 1, "记下这一次的受伤角色"
    assert len(state.player(0).hand) == hand_before, "首次没有各摸一张"
    assert len(state.player(1).hand) == 0, "首次没有各摸一张"


def test_shuanghuai_same_character_draws_for_both_and_different_loses_one_hp() -> None:
    """Q11：相同 ⇒ 你与其各摸一张；不同 ⇒ 你失去 1 点体力（压 LIFE_DECREASE 子帧）。"""
    from sgs.skills.hero_bingshi import _shuanghuai_effect, _shuanghuai_set_last

    state, engine = _lu_engine()
    _shuanghuai_set_last(state, 0, 1)
    hand0, hand1 = len(state.player(0).hand), len(state.player(1).hand)
    frame = Frame(
        kind=FrameKind.DAMAGE,
        data={"target": 1, "skill_owner": 0, "source": 2, "targets": (1,), "amount": 1},
    )
    engine.stack.push(frame)
    _shuanghuai_effect(engine, frame, {"choice": "shuanghuai:prevent"})
    assert len(state.player(0).hand) == hand0 + 1
    assert len(state.player(1).hand) == hand1 + 1

    _shuanghuai_set_last(state, 0, 2)
    other = Frame(
        kind=FrameKind.DAMAGE,
        data={"target": 1, "skill_owner": 0, "source": 2, "targets": (1,), "amount": 1},
    )
    engine.stack.push(other)
    control = _shuanghuai_effect(engine, other, {"choice": "shuanghuai:prevent"})
    assert control == "stay"
    assert engine.stack.top.kind is FrameKind.LIFE_DECREASE
    assert engine.stack.top.data["target"] == 0 and engine.stack.top.data["amount"] == 1


def test_shuanghuai_condition_checks_other_seat_distance_and_the_turn_limit() -> None:
    """触发面：其他角色、距离 ≤ 1、每回合一次；自己受伤 / 距离 2 都不触发。"""
    from sgs.skills.hero_bingshi import _shuanghuai_condition

    state, engine = _lu_engine()
    state.player(1).hp = 3
    frame = Frame(
        kind=FrameKind.DAMAGE,
        data={MATCH_OWNER_KEY: 0, "target": 1, "source": 2, "targets": (1,), "amount": 1},
    )
    assert _shuanghuai_condition(engine, frame) is True
    frame.data["target"] = 0
    assert _shuanghuai_condition(engine, frame) is False, "其他角色（不含自己）"

    frame.data["target"] = 2
    state.player(2).hp = 3
    # 三座局里 0↔2 的座位距离 = 1（相邻）；把 2 号改到"距离 2"需要第四座。
    state4, engine4 = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=LU_YUSHENG), SeatSpec(), SeatSpec(), SeatSpec()],
        deck=deck_excluding(PACK),
        turn_seat=0,
    ), None
    # 四座局里 0↔2 = 2 ⇒ 不触发；0↔1 = 1 ⇒ 触发。
    engine4 = Engine.from_state(state4, seed=2)
    frame4 = Frame(
        kind=FrameKind.DAMAGE,
        data={MATCH_OWNER_KEY: 0, "target": 2, "source": 1, "targets": (2,), "amount": 1},
    )
    assert _shuanghuai_condition(engine4, frame4) is False, "距离 2 不触发"
    frame4.data["target"] = 1
    assert _shuanghuai_condition(engine4, frame4) is True


def test_using_equipment_cards_through_the_engine_does_not_count_as_losing() -> None:
    """2026-12-08 专有规则（第二窗报障修复）：**走真实的使用链**上装备不算失去。

    使用装备牌的真实形状是「手牌 → 处理区 → 自己的装备区」（``move_used_card_to_processing``
    然后 ``move_used_card_to_equip_zone``）。只按第一跳的去向判，每一次上装备都会被算成
    「失去一张」——那次报障就是 3 件装备 + 1 次顶替 + 1 次重铸 = 5 ≥ X（4），第二次润微
    提前解锁。**票 04 起判据读操作末态**（``lost_cards``）：整条使用链是一条操作，末态在
    自己的装备区 ⇒ 不算失去（``MoveEvent.use_card`` 已删除）；不能按卡牌类型猜，否则
    【武圣】把红色装备当【杀】使用的那种操作（末态在弃牌堆）会被吞掉。

    同一条真实链上，**被顶替的旧装备**仍要算失去（它离开的是装备区、进的是弃牌堆）。
    """
    from sgs.skills.active import (
        _runwei_bump_activation,
        _runwei_flags,
        _runwei_write,
    )
    from sgs.skills.catalog import (
        _RUNWEI_EXTRA,
        _RUNWEI_LAST_GAIN_MASK,
        _RUNWEI_LAST_GAIN_SHIFT,
        _RUNWEI_LOST_MASK,
        _RUNWEI_LOST_SHIFT,
    )

    armor = cards_of_type(PACK, "eight_diagrams")[0]
    armor2 = cards_of_type(PACK, "renwang_shield")[0]
    weapon = cards_of_type(PACK, "serpent_spear")[0]
    slash = cards_of_type(PACK, "slash")[0]
    state, engine = _lu_engine(hand=(armor, armor2, weapon, slash))

    def at_play_phase(candidate: Any) -> bool:
        return candidate.pending is not None and str(
            getattr(candidate.pending.kind, "value", candidate.pending.kind)
        ) == "PLAY_PHASE"

    players = [PassPlayer(), PassPlayer(), PassPlayer()]
    run_queries(engine, players, at_play_phase)
    # 阶段位要在**进入出牌阶段之后**写：阶段初的 reset 会清掉 _RUNWEI_* 那几位。
    _runwei_bump_activation(state, 0)
    flags = _runwei_flags(state, 0)
    _runwei_write(
        state,
        0,
        (flags & ~_RUNWEI_LAST_GAIN_MASK) | (2 << _RUNWEI_LAST_GAIN_SHIFT),
    )

    def lost() -> int:
        return (_runwei_flags(state, 0) & _RUNWEI_LOST_MASK) >> _RUNWEI_LOST_SHIFT

    def use(card_id: int) -> None:
        action = next(
            candidate
            for candidate in engine.pending.legal_actions
            if isinstance(candidate, UseCard) and candidate.card.card_id == card_id
        )
        engine.submit(action)
        run_queries(engine, players, at_play_phase)

    use(armor)
    assert lost() == 0, "上装备（真实使用链：手牌 → 处理区 → 自己的装备区）不算失去"
    use(weapon)
    assert lost() == 0, "第二件装备同样不算"
    assert not (_runwei_flags(state, 0) & _RUNWEI_EXTRA), "X = 2 还没解锁"
    use(armor2)
    assert lost() == 1, "被顶替的旧装备算失去；顶上来的那件仍不算"
    assert armor in state.discard and armor2 in state.player(0).equip
    assert not (_runwei_flags(state, 0) & _RUNWEI_EXTRA), "只失去 1 张，仍未解锁"
    # 使用【杀】/ 锦囊仍算失去（真正的落点是弃牌堆）——累计到 X 才解锁第二次。
    use(slash)
    assert lost() == 2, "使用【杀】算失去"
    assert _runwei_flags(state, 0) & _RUNWEI_EXTRA, "失去 X = 2 张 ⇒ 第二次发动解锁"


# ---------------------------------------------------------------------------
# 兵势篇-节包·势桓阶（2026-12-23）：【共谋】/【正朔】/ ☆【奇策】
# ---------------------------------------------------------------------------

KANPO_WOLONG = hero_skill_id("wolong_zhugeliang", "kanpo")
"""标·卧龙诸葛【看破】的全限定技能 id（【共谋】授予目标的那一份）。"""


def _huanjie_prepare(
    *,
    hand0=(),
    hand1=(),
    hero1: str | None = None,
    equip1=(),
    judge1=(),
    discard=(),
):
    """两人局：座位 0 = 势桓阶、座位 1 = 目标；停在准备阶段。"""
    used = (*hand0, *hand1, *equip1, *judge1, *discard)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=SHI_HUANJIE, hand=tuple(hand0)),
            SeatSpec(
                hero=hero1,
                hand=tuple(hand1),
                equip=tuple(equip1),
                judge=tuple(judge1),
            ),
        ],
        deck=deck_excluding(PACK, *used),
        discard=tuple(discard),
        turn_seat=0,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=2),
    )
    return state, Engine.from_state(state, seed=7)


class _GongmouScript:
    """脚本：准备阶段接受【共谋】，并在目标步点座位 ``target``；其余走最小应答。"""

    def __init__(self, *, target: int = 1) -> None:
        self.target = target
        self.queries: list[Any] = []

    def respond(self, query):
        self.queries.append(query)
        if (
            query.kind == QueryKind.SKILL_ACTIVATION
            and getattr(query, "skill_id", None) == GONGMO
        ):
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == GONGMO:
                    return action
        if (
            query.kind == QueryKind.SELECT_OPTION
            and getattr(query, "skill_id", None) == f"{GONGMO}:seat"
        ):
            wanted = f"seat:{self.target}"
            for action in query.legal_actions:
                if isinstance(action, SelectOption) and str(action.choice) == wanted:
                    return action
        return PassPlayer().respond(query)


def _advance_to_play(engine, players, *, after: int = -1):
    """推进到一条序号晚于 ``after`` 的 PLAY_PHASE 询问（真询问链，不直接调 effect）。"""
    run_queries(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and e.pending.seq > after,
    )
    assert engine.pending is not None
    return engine.pending


def _finish_the_turn(engine, players) -> None:
    run_queries(
        engine,
        players,
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.TURN_AFTER_END
            for record in e.records
        ),
    )


def test_the_pack_ships_shi_huanjie_and_his_star_qice_entry() -> None:
    """数据 / 声明：4 体力魏男、真名桓阶；【共谋】【正朔】在武将牌上，☆【奇策】只经获得。"""
    from sgs.data import hero_by_id, hero_card_skill_ids, hero_skill_ids

    hero = hero_by_id(SHI_HUANJIE)
    assert hero is not None
    assert (hero.name, hero.true_name, hero.version) == (
        "势桓阶",
        "桓阶",
        "bingshi-jie",
    )
    assert (hero.kingdom.value, hero.gender.value, hero.hp_max) == ("wei", "male", 4)
    assert [skill.id for skill in hero.skills] == ["gongmou", "zhengshuo", "qice"]
    assert [skill.skill_type for skill in hero.skills] == [
        SkillType.NORMAL,
        SkillType.LIMITED,
        SkillType.NORMAL,
    ]
    assert hero.skills[2].granted_by == "gongmou"
    assert hero_card_skill_ids(SHI_HUANJIE) == (GONGMO, ZHENGSHUO)
    assert hero_skill_ids(SHI_HUANJIE) == (
        GONGMO,
        ZHENGSHUO,
        SHI_HUANJIE_QICE,
    )
    assert GONGMO in CATALOG and ZHENGSHUO in CATALOG and SHI_HUANJIE_QICE in CATALOG
    assert CATALOG[GONGMO].hooks and CATALOG[GONGMO].hooks[0].timing is Timing.PHASE_PREPARE
    assert CATALOG[ZHENGSHUO].skill_type is SkillType.LIMITED
    assert CATALOG[SHI_HUANJIE_QICE].flow is CATALOG[XUNYOU_QICE].flow, (
        "势桓阶与荀攸的两条奇策共用同一条流水线"
    )
    assert CATALOG[SHI_HUANJIE_QICE].skill_id != XUNYOU_QICE


def test_gongmou_only_asks_in_my_own_prepare_phase_and_with_another_alive_seat():
    """时机 / 池的边界：别人的准备阶段不问；没有其他存活角色也不问。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=SHI_HUANJIE), SeatSpec()],
        deck=deck_excluding(PACK),
        turn_seat=0,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=2),
    )
    host = _Host(state)
    own = _Frame(**{MATCH_OWNER_KEY: 0, "source": 0})
    other = _Frame(**{MATCH_OWNER_KEY: 0, "source": 1})
    assert _gongmo_condition(host, own) is True
    assert _gongmo_condition(host, other) is False, "不是自己的准备阶段"
    state.player(1).alive = False
    assert _gongmo_condition(host, own) is False, "没有其他存活角色"


def test_gongmou_exchanges_hands_grants_both_skills_and_expires_them_at_turn_end():
    """真询问链：准备阶段点发动 → 点目标 → 交换 → 自己得奇策 / 目标得看破 → 回合末收回。

    目标**没有手牌**也合法（用户 2026-12-23 裁定）。
    """
    source_card = cards_of_type(PACK, "peach")[0]
    state, engine = _huanjie_prepare(hand0=(source_card,), hand1=())
    players = [_GongmouScript(), PassPlayer()]

    play = _advance_to_play(engine, players)

    assert play.actor == 0
    assert state.player(1).hand == [source_card], "空手目标照样被选中并完成交换"
    assert state.player(1).granted_skills == [KANPO_WOLONG]
    assert state.player(0).granted_skills == [SHI_HUANJIE_QICE]
    assert state.player(0).turn_granted_skills == [SHI_HUANJIE_QICE]
    assert state.player(1).turn_granted_skills == [KANPO_WOLONG]
    assert SHI_HUANJIE_QICE in (play.preactivations or {}), "获得后出牌阶段出现 ☆奇策"
    gains = [
        (record.seat, record.skill_id)
        for record in engine.records
        if getattr(record, "delta_type", None) == "skill_gain"
    ]
    assert gains == [(0, SHI_HUANJIE_QICE), (1, KANPO_WOLONG)]

    _finish_the_turn(engine, players)

    assert state.player(0).granted_skills == []
    assert state.player(1).granted_skills == [], "看破也随本回合结束收回"
    assert state.player(0).turn_granted_skills == []
    assert state.player(1).turn_granted_skills == []


def test_gongmou_grants_the_separate_qice_id_and_it_runs_the_shared_flow():
    """☆【奇策】用**势桓阶自己的 id** 进入预发动清单，并在同一回合里实际发动一次。"""
    peaches = cards_of_type(PACK, "peach")
    state, engine = _huanjie_prepare(hand0=(peaches[0],), hand1=(peaches[1],))
    players = [_GongmouScript(), PassPlayer()]

    play = _advance_to_play(engine, players)
    assert state.player(1).hand == [peaches[0]], "双向交换：目标拿到发起者的原手牌"
    assert len(state.player(0).hand) == 3, "发起者拿到目标的原手牌 + 摸牌阶段的 2 张"
    assert SHI_HUANJIE_QICE in (play.preactivations or {})

    engine.submit(
        ActivateSkill(
            skill_id=SHI_HUANJIE_QICE,
            picks=(),
            choices=("无中生有",),
            answers_seq=play.seq,
        )
    )
    after = _advance_to_play(engine, players, after=play.seq)

    assert len(state.player(0).hand) == 2, "奇策耗掉全部 3 张手牌，【无中生有】再摸 2 张"
    assert SHI_HUANJIE_QICE not in (after.preactivations or {}), "本阶段已用过"
    assert SHI_HUANJIE_QICE in state.player(0).granted_skills, "仍是同一回合的临时获得"

    _finish_the_turn(engine, players)
    assert state.player(0).granted_skills == []


def test_gongmou_does_not_remove_a_targets_own_kanpo_when_the_grant_expires():
    """目标本来就有武将牌上的【看破】：到期只收回**本次获得的那一份**，本体技能还在。"""
    from sgs.skills import resolve_instances

    card = cards_of_type(PACK, "slash")[0]
    state, engine = _huanjie_prepare(
        hand0=(card,),
        hand1=(),
        hero1="wolong_zhugeliang",
        discard=(cards_of_type(PACK, "dodge")[0],),
    )
    players = [_GongmouScript(), PassPlayer()]
    _advance_to_play(engine, players)
    assert KANPO_WOLONG in state.player(1).granted_skills

    _finish_the_turn(engine, players)

    held = {
        instance.skill_id
        for instance in resolve_instances(state)
        if instance.owner == 1
    }
    assert KANPO_WOLONG in held, "目标武将牌自带的【看破】不因临时授予到期而消失"
    assert KANPO_WOLONG not in state.player(1).granted_skills


def _huanjie_play(*, hand0=(), hand1=(), equip0=(), equip1=(), judge1=(), discard=()):
    """两人局：座位 0 的势桓阶在出牌阶段；座位 1 可带装备 / 判定区。"""
    used = (*hand0, *hand1, *equip0, *equip1, *judge1, *discard)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=SHI_HUANJIE, hand=tuple(hand0), equip=tuple(equip0)),
            SeatSpec(hand=tuple(hand1), equip=tuple(equip1), judge=tuple(judge1)),
        ],
        deck=deck_excluding(PACK, *used),
        discard=tuple(discard),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    return state, Engine.from_state(state, seed=7)


def test_zhengshuo_discards_all_hands_shuffles_the_whole_deck_and_draws_four():
    """真询问链：限定技 → 全员弃光手牌 → 系统洗牌 → 全员各摸四张；装备 / 判定不动。"""
    slashes = cards_of_type(PACK, "slash")[:2]
    armor = cards_of_type(PACK, "eight_diagrams")[0]
    judge = cards_of_type(PACK, "indulgence")[0]
    old_discard = tuple(cards_of_type(PACK, "dodge")[:2])
    state, engine = _huanjie_play(
        hand0=tuple(slashes),
        hand1=(),
        equip0=(armor,),
        judge1=(judge,),
        discard=old_discard,
    )
    players = [PassPlayer(), PassPlayer()]
    play = _advance_to_play(engine, players)

    hands_before = tuple(tuple(player.hand) for player in state.players)
    deck_before = tuple(state.deck)
    discard_before = tuple(state.discard)
    equip_before = (tuple(state.player(0).equip), tuple(state.player(1).equip))
    judge_before = (tuple(state.player(0).judge), tuple(state.player(1).judge))
    assert hands_before[1] == (), "座位 1 此刻没有手牌：照样要摸四张"

    action = next(
        candidate
        for candidate in play.legal_actions
        if isinstance(candidate, ActivateSkill) and candidate.skill_id == ZHENGSHUO
    )
    before = len(engine.records)
    engine.submit(action)
    after = _advance_to_play(engine, players, after=play.seq)

    assert [len(player.hand) for player in state.players] == [4, 4], "所有角色各摸四张"
    assert (tuple(state.player(0).equip), tuple(state.player(1).equip)) == equip_before
    assert (tuple(state.player(0).judge), tuple(state.player(1).judge)) == judge_before

    new_records = engine.records[before:]
    shuffles = [
        record
        for record in new_records
        if getattr(record, "delta_type", None) == "deck_shuffle"
    ]
    assert len(shuffles) == 1, "一次正朔只洗一次牌"
    shuffle = shuffles[0]
    assert shuffle.from_zone is None, "系统洗牌记录整副牌堆（不是只记录并入段）"
    expected_cards = set(deck_before) | set(discard_before) | {
        card_id for hand in hands_before for card_id in hand
    }
    assert {card.card_id for card in shuffle.cards} == expected_cards
    assert len(shuffle.cards) == len(expected_cards), "洗的是整副牌堆"
    assert armor not in expected_cards and judge not in expected_cards
    assert len(state.deck) == len(expected_cards) - 8, "八张摸牌来自洗后的牌堆"

    shuffle_index = new_records.index(shuffle)
    before_shuffle = [
        record
        for record in new_records[:shuffle_index]
        if getattr(record, "delta_type", None) == "card_move"
    ]
    after_shuffle = [
        record
        for record in new_records[shuffle_index + 1 :]
        if getattr(record, "delta_type", None) == "card_move"
    ]
    discarded_ids = {
        card.card_id for record in before_shuffle for card in record.cards
    }
    assert discarded_ids == {card_id for hand in hands_before for card_id in hand}
    assert all(record.to_zone.zone is Zone.DISCARD for record in before_shuffle)
    assert after_shuffle and all(record.to_zone.zone is Zone.HAND for record in after_shuffle)

    assert not any(
        isinstance(candidate, ActivateSkill) and candidate.skill_id == ZHENGSHUO
        for candidate in after.legal_actions
    ), "限定技整局一次，发动后不再出现"


def test_shi_huanjie_descriptions_portrait_and_voices_are_present() -> None:
    """文案 / 立绘 / 语音都已落仓（语音取自用户指定的皮肤语音目录）。"""
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    descriptions = json.loads(
        (root / "tools" / "sgs_web" / "descriptions.json").read_text(encoding="utf-8")
    )["skills"]
    for skill_id in (GONGMO, ZHENGSHUO, SHI_HUANJIE_QICE):
        assert skill_id in descriptions, f"descriptions.json 缺 {skill_id}"

    portrait_dir = root / "pic" / "portraits" / "桓阶" / "势桓阶"
    assert (portrait_dir / "势桓阶.jpg").is_file(), "立绘：形象.jpg → 桓阶/势桓阶/"
    expected = {
        "共谋": ("势桓阶_共谋_1.mp3", "势桓阶_共谋_2.mp3"),
        "正朔": ("势桓阶_正朔_1.mp3", "势桓阶_正朔_2.mp3"),
        "奇策": ("势桓阶_奇策_1.mp3", "势桓阶_奇策_2.mp3"),
        "阵亡": ("势桓阶_阵亡_1.mp3", "势桓阶_阵亡_2.mp3"),
        "胜利": ("势桓阶_胜利_1.mp3", "势桓阶_胜利_2.mp3"),
    }
    for category, names in expected.items():
        files = sorted(path.name for path in (portrait_dir / "voice" / category).glob("*.mp3"))
        assert files == sorted(names), f"{category} 语音实得 {files}"

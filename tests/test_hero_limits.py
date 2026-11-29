"""P 族：限制豁免（M6 票 02）——【咆哮】无次数限制 / 【奇才】无距离限制。

规则原文：§十七 L1656–1711（17.2 "无次数限制" / 17.3 "无距离限制"）与 §九 L995 / L1014。
两条都是**锁定技**（没有"是否发动"询问），落点全部是外部缝：

- ``check_count``（次数闸门）与 ``legal_actions_for``（候选与闸门同源）；
- ``check_targets``（距离是目标池第 0 层的条件）；
- 真引擎的一整段出牌阶段（【咆哮】同回合连用两张【杀】）。

【咆哮】的判据是【杀】**家族**（:func:`sgs.effects.is_slash`），与【诸葛连弩】同一条链；
【奇才】的判据是**锦囊牌**（数据文件的牌名大类），且只豁免距离条件、**不**动攻击范围
——"无距离限制"是条件豁免而不是数值修正（§十七 L1699–1708）。
"""

from __future__ import annotations

from types import MappingProxyType

from sgs.data import load_content_pack
from sgs.effects import (
    CarrierKind,
    Modifier,
    ModifierPoint,
    check_count,
    check_targets,
    legal_actions_for,
)
from sgs.engine import Engine
from sgs.skills import catalog as catalog_module
from sgs.skills.catalog import SkillDef
from sgs.skills.limits import JIE_PAOXIAO
from sgs.state import EndPhase, Pass, Phase, QueryKind, UseCard
from sgs.timing import Timing

from support import PassPlayer, SeatSpec, build_state, cards_of_type, ran_timing, run_until
from test_skills import _deck_excluding

PACK = load_content_pack(deck_profile="standard_108")
PACK_EX = load_content_pack(deck_profile="standard_ex_160")
"""军争牌（【酒】/【兵粮寸断】）只在 160 档里，故这两条用例显式换档（档位纪律）。"""


def _cards(type_id: str) -> list[int]:
    return cards_of_type(PACK, type_id)


def _cards_ex(type_id: str) -> list[int]:
    return cards_of_type(PACK_EX, type_id)


def _deck_without(pack, *card_ids: int) -> tuple[int, ...]:
    excluded = set(card_ids)
    return tuple(index for index in range(len(pack.deck.cards)) if index not in excluded)


def _play_candidates(state, seat: int = 0):
    return legal_actions_for(state, seat, QueryKind.PLAY_PHASE, answers_seq=1)


def _uses_of(actions, card_id: int) -> list[UseCard]:
    return [
        action
        for action in actions
        if isinstance(action, UseCard) and action.card.card_id == card_id
    ]


# ---------------------------------------------------------------------------
# 张飞【咆哮】：你于出牌阶段内使用【杀】无次数限制（§九 L995；§十七 17.2 ④）
# ---------------------------------------------------------------------------


def _slash_state(
    *, hero: str | None, used: int, turn_seat: int = 0, phase=Phase.PLAY
) -> object:
    """两张【杀】在手；``used`` = 座位 0 已用【杀】数，``turn_seat`` / ``phase`` = 谁的什么阶段。"""
    first, second = _cards("slash")[:2]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(first, second), hero=hero), SeatSpec()],
        deck=_deck_excluding(first, second),
        turn_seat=turn_seat,
        phase=phase,
    )
    state.player(0).card_use_counts["slash"] = used
    return state


def test_paoxiao_lifts_the_slash_count_limit_after_the_first_slash():
    """正例：已用一张【杀】后，张飞的【杀】仍过闸门、仍进候选。"""
    state = _slash_state(hero="zhangfei", used=1)
    first, second = state.player(0).hand

    assert not check_count(state, 0, state.card(first)), "咆哮：不受【杀】次数上限约束"
    actions = _play_candidates(state)
    assert _uses_of(actions, first) and _uses_of(actions, second), (
        "两张【杀】都该在候选里"
    )


def test_without_paoxiao_the_slash_limit_still_bites():
    """反例：同局面去掉【咆哮】⇒ 已用一张后第二张【杀】过不了闸门、进不了候选。"""
    state = _slash_state(hero=None, used=1)
    first = state.player(0).hand[0]

    assert check_count(state, 0, state.card(first)), "无技能 ⇒ 额定每回合 1 张"
    assert not _uses_of(_play_candidates(state), first)


def test_paoxiao_does_not_lift_the_wine_limit():
    """族判据只认【杀】：【酒】的每回合一次（``wine`` 计数键）不受【咆哮】影响。"""
    wine = _cards_ex("wine")[0]
    state = build_state(
        pack=PACK_EX,
        seats=[SeatSpec(hand=(wine,), hero="zhangfei"), SeatSpec()],
        deck=_deck_without(PACK_EX, wine),
        turn_seat=0,
    )
    state.player(0).card_use_counts["wine"] = 1

    assert check_count(state, 0, state.card(wine)), "咆哮不豁免【酒】的每回合一次"


class _SlashSpam:
    """出牌阶段能用【杀】就用（目标座位 1），否则结束阶段；响应一律放弃。"""

    def __init__(self) -> None:
        self.used: list[int] = []

    def respond(self, query):
        if query.kind == QueryKind.PLAY_PHASE:
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.type == "slash":
                    self.used.append(action.card.card_id)
                    return action
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def test_paoxiao_lets_zhangfei_use_two_slashes_in_one_play_phase():
    """整局链：同一出牌阶段真的用掉两张【杀】，各造成 1 点（计数落在 ``slash`` 键）。"""
    first, second = _cards("slash")[:2]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(first, second), hero="zhangfei"),
            SeatSpec(hp=4, hp_max=4),
        ],
        deck=_deck_excluding(first, second),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    player = _SlashSpam()

    run_until(
        engine, [player, PassPlayer()], lambda e: ran_timing(e, Timing.PHASE_DISCARD_START)
    )

    assert player.used == [first, second], "同一出牌阶段依手牌序各用一次"
    assert engine.state.player(1).hp == 2, "两张【杀】都命中"
    assert engine.state.player(0).card_use_counts.get("slash") == 2


def test_without_paoxiao_the_second_slash_never_becomes_a_candidate():
    """反例的整局链：无【咆哮】时同一脚本只用得出一张，第二张留在手里。"""
    first, second = _cards("slash")[:2]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(first, second)), SeatSpec(hp=4, hp_max=4)],
        deck=_deck_excluding(first, second),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    player = _SlashSpam()

    run_until(
        engine, [player, PassPlayer()], lambda e: ran_timing(e, Timing.PHASE_DISCARD_START)
    )

    assert player.used == [first], "额度已满 ⇒ 第二张【杀】不进候选"
    assert engine.state.player(1).hp == 3
    assert engine.state.player(0).card_use_counts.get("slash") == 1
    assert second in engine.state.player(0).hand, "没用出去的【杀】还在手里"


# ---------------------------------------------------------------------------
# 次数限制的**适用范围**（W5-04）：只在"他自己的出牌阶段"读计数
# ---------------------------------------------------------------------------


def test_the_slash_count_binds_only_the_owners_own_play_phase():
    """「每回合限一次」只约束**他自己出牌阶段**的主动使用（W5-04 用户裁定 2026-10-30）。

    §3.5 L183–L185 / §17.1 L1659 的"每回合限一次"在裁定下收窄：响应、其他阶段、其他角色
    回合里的【杀】使用**不计次数、也不受次数限制**。计数键仍只在该座位自己的 ``TURN_START``
    重置；陈旧计数只是不再被错误的窗口读到（W5-04 的实机根因）。
    """
    slash = _cards("slash")[0]
    own_play = _slash_state(hero=None, used=1, turn_seat=0, phase=Phase.PLAY)
    other_play = _slash_state(hero=None, used=1, turn_seat=1, phase=Phase.PLAY)
    own_judge = _slash_state(hero=None, used=1, turn_seat=0, phase=Phase.JUDGE)

    assert check_count(own_play, 0, own_play.card(slash)), (
        "自己的出牌阶段：已用 1 张 ⇒ 第二张不能再出"
    )
    assert not check_count(other_play, 0, other_play.card(slash)), (
        "别人的回合：即便计数键上还留着上一回合的 1，也不查次数"
    )
    assert not check_count(own_judge, 0, own_judge.card(slash)), (
        "自己的回合但不在出牌阶段：响应 / 技能驱动的使用同样不查次数"
    )


def test_narrowing_the_slash_limit_leaves_other_count_keys_alone():
    """只收窄【杀】族：【酒】的每回合一次照旧读计数（包括在别人的回合里）。"""
    wine = _cards_ex("wine")[0]
    state = build_state(
        pack=PACK_EX,
        seats=[SeatSpec(hand=(wine,)), SeatSpec()],
        deck=_deck_without(PACK_EX, wine),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    state.player(0).card_use_counts["wine"] = 1

    assert check_count(state, 0, state.card(wine)), (
        "【酒】的计数键不是【杀】族，语义不动：已用一次 ⇒ 仍受限"
    )


# ---------------------------------------------------------------------------
# 黄月英【奇才】：你使用锦囊牌无距离限制（§九 L1014）
# ---------------------------------------------------------------------------


def _snatch_state(*, hero: str | None) -> object:
    """【顺手牵羊】在手、座位 2 在距离 2（4 人局：0→2 = 2，0→1 / 0→3 = 1）。

    【顺手牵羊】另有"目标区域里有牌"的第 0 层过滤，故每个候选座位都放一张手牌。
    """
    snatch = _cards("snatch")[0]
    hand = _cards("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(snatch,), hero=hero),
            SeatSpec(hand=(hand,)),
            SeatSpec(hand=(hand + 1,)),
            SeatSpec(hand=(hand + 2,)),
        ],
        deck=_deck_excluding(snatch, hand, hand + 1, hand + 2),
        turn_seat=0,
    )
    return state


def test_qicai_lets_a_trick_reach_a_target_beyond_its_distance_limit():
    """正例：【顺手牵羊】额定距离上限 1；【奇才】把它豁免到"任意其他角色"。"""
    state = _snatch_state(hero="huangyueying")
    snatch = state.player(0).hand[0]

    assert check_targets(state, 0, state.card(snatch)) == (1, 2, 3), (
        "奇才：距离不再是目标条件（1 与 2 都在池里）"
    )
    actions = _play_candidates(state)
    assert {target for action in _uses_of(actions, snatch) for target in action.targets} == {
        1,
        2,
        3,
    }


def test_without_qicai_the_trick_distance_limit_still_bites():
    """反例：同局面去掉【奇才】⇒ 距离 2 的座位不在池里。"""
    state = _snatch_state(hero=None)
    snatch = state.player(0).hand[0]

    assert check_targets(state, 0, state.card(snatch)) == (1, 3), (
        "无技能 ⇒ 只能选距离 1 内的座位"
    )


def test_qicai_also_lifts_the_delayed_trick_distance_limit():
    """【兵粮寸断】同是"距离 1 以内"的锦囊 ⇒ 同一个挂点（不是按牌名白名单）。"""
    shortage = _cards_ex("supply_shortage")[0]
    state = build_state(
        pack=PACK_EX,
        seats=[
            SeatSpec(hand=(shortage,), hero="huangyueying"),
            SeatSpec(),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=_deck_without(PACK_EX, shortage),
        turn_seat=0,
    )

    assert check_targets(state, 0, state.card(shortage)) == (1, 2, 3)


def test_qicai_does_not_widen_the_slash_attack_range():
    """反例：奇才只豁免锦囊的距离条件，【杀】仍按攻击范围（1）取目标。"""
    slash = _cards("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(slash,), hero="huangyueying"), SeatSpec(), SeatSpec(), SeatSpec()],
        deck=_deck_excluding(slash),
        turn_seat=0,
    )

    assert check_targets(state, 0, state.card(slash)) == (1, 3), (
        "【杀】的距离条件不受奇才影响（邻居 1 / 3；距离 2 的座位够不到）"
    )


# ---------------------------------------------------------------------------
# 目标维度（lei-batch 票 04 的 ``COUNT_EXEMPT``）：``None`` 与 ``()`` 不可折叠
# ---------------------------------------------------------------------------


def _install(monkeypatch, *definitions: SkillDef) -> None:
    """把构造的技能并进 ``catalog.CATALOG``（与 ``tests/test_hero_skills.py`` 同姿态）。"""
    monkeypatch.setattr(
        catalog_module,
        "CATALOG",
        MappingProxyType({**catalog_module.CATALOG, **{d.skill_id: d for d in definitions}}),
    )


def test_check_count_keeps_no_target_dimension_distinct_from_an_empty_target_set(
    monkeypatch,
):
    """``check_count(targets=...)``：``None`` = 没有目标维度（不问豁免），``()`` = 有维度但空（照常问）。

    ``modifiers.py`` 明文"别把'未给'读成'目标集合为空 ⇒ 豁免'"。两条记录面一起钉：

    - ``COUNT_LIMIT`` 一定派发，回调读到的 ``ctx.use_targets`` 必须分别是 ``None`` /
      ``()`` / ``(1,)``——旧实现把 ``None`` 写成 ``()``，回调无法区分"未给"与"给了空集合"；
    - ``COUNT_EXEMPT`` 只在**给了目标维度**时派发：``None`` 不进链，``()`` 照常进链
      （这份构造的修饰器把显式空集合读成豁免——产品里没有这种牌，它只钉派发契约）。
    """
    seen: list[tuple[int, ...] | None] = []
    exempt_seen: list[tuple[int, ...] | None] = []

    def limit_handler(state, ctx, current):
        del state
        seen.append(ctx.use_targets)
        return current

    def exempt_handler(state, ctx, current):
        del state
        exempt_seen.append(ctx.use_targets)
        return True if ctx.use_targets == () else current

    fake = SkillDef(
        skill_id="test.count_context_target_dimension",
        locked=True,
        carrier=CarrierKind.EQUIPMENT,
        modifiers=(
            Modifier(ModifierPoint.COUNT_LIMIT, limit_handler),
            Modifier(ModifierPoint.COUNT_EXEMPT, exempt_handler),
        ),
    )
    _install(monkeypatch, fake)
    slash = _cards("slash")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(slash,), virtual_equipment=(fake.skill_id,)),
            SeatSpec(),
        ],
        deck=_deck_without(PACK, slash),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    state.player(0).card_use_counts["slash"] = 1  # 额度用尽（额定每回合 1 张）

    assert check_count(state, 0, state.card(slash)) is True, (
        "没有目标维度 ⇒ 不问 COUNT_EXEMPT ⇒ 照常超额"
    )
    assert check_count(state, 0, state.card(slash), targets=()) is False, (
        "空目标集合是**显式给出的目标维度** ⇒ 照常派发；回调把'这次使用没有目标'读成豁免"
    )
    assert check_count(state, 0, state.card(slash), targets=(1,)) is True

    assert seen == [None, (), (1,)], (
        "ctx.use_targets 必须原样保留调用方给的目标维度（None ≠ ()）"
    )
    assert exempt_seen == [(), (1,)], (
        "COUNT_EXEMPT 只在给了目标维度时派发：None 不进链，() 与 (1,) 进链"
    )


# ---------------------------------------------------------------------------
# 界张飞【咆哮】：公告 = 效果级（bug-batch-2026q4 票 06 / spec §1 R5）
# ---------------------------------------------------------------------------


def test_jie_paoxiao_stays_silent_on_other_seats_damage():
    """别人造成伤害 ⇒ 不公告；自己造成【杀】伤害 ⇒ 只由使用帧公告一条（07 的载体）。

    票 06 / R5-③：``DAMAGE_AFTER_TAKE`` 上的旧钩子**没有 ``condition``** ⇒ 任何角色受到
    伤害都建候选、都写一条发动事实（实机报障：谁的【杀】都闪一次咆哮）。本票只补自校
    （来源 = 持有者 ∧ 渠道牌是【杀】族），**不**给它加播。票 07 / R6 把自己的【杀】公告
    挂到**使用**帧（``USE_ON_USE`` + ``announce=True``）上，故本用例也钉住"同一件事只公告
    一次"：伤害结算不在这条 ``DAMAGE_AFTER_TAKE`` 钩子上再叠一条。
    """
    from sgs.skills import CATALOG
    from support import run_queries

    # ---- ① 别人（座位 1）用【杀】打座位 0：旧钩子会闪，新条件连候选都不建 ----
    first, second = _cards("slash")[:2]
    other = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_zhangfei", hp=4, hp_max=4),
            SeatSpec(hero="zhangfei", hand=(first, second)),
        ],
        deck=_deck_excluding(first, second),
        turn_seat=1,
    )
    other_engine = Engine.from_state(other, seed=31)
    run_until(
        other_engine,
        [PassPlayer(), _SlashSpam()],
        lambda e: e.state.player(0).hp < 4,
    )
    assert [e.skill_id for e in other_engine.skill_activations if e.skill_id == JIE_PAOXIAO] == [], (
        "别人造成伤害：DAMAGE_AFTER_TAKE 的 condition 自校不成立 ⇒ 不建候选、不公告"
    )

    # ---- ② 自己（座位 0）用【杀】造成伤害：使用帧公告一条，伤害帧不叠 ----
    slash = _cards("slash")[0]
    own = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="jie_zhangfei", hand=(slash,)), SeatSpec(hp=4, hp_max=4)],
        deck=_deck_excluding(slash),
        turn_seat=0,
    )
    own_engine = Engine.from_state(own, seed=32)
    # 先走到自己的出牌阶段（回合起点的清理会把"置过而没用掉"的标记抹掉，故标记要在
    # TURN_START 之后才置），再置 +1 标记、出一张【杀】。
    run_queries(
        own_engine,
        [PassPlayer(), PassPlayer()],
        lambda e: e.pending is not None
        and e.pending.kind == "PLAY_PHASE"
        and e.pending.actor == 0,
    )
    own_engine.set_paoxiao_bonus(0, True)
    spam = _SlashSpam()
    run_queries(
        own_engine,
        [spam, PassPlayer()],
        lambda e: e.pending is not None
        and e.pending.kind == "PLAY_PHASE"
        and e.pending.actor == 0
        and bool(spam.used),
    )
    assert own_engine.state.player(1).hp == 2, "前提：自己的【杀】命中，且 +1 真的加上"
    assert own_engine.state.player(0).paoxiao_bonus is False, (
        "钩子真的跑过（+1 标记被消费）——否则『静默』证明不了什么"
    )
    announced = [e.skill_id for e in own_engine.skill_activations if e.skill_id == JIE_PAOXIAO]
    assert announced == [JIE_PAOXIAO], (
        "自己的【杀】**使用**时公告一条（07 的 `USE_ON_USE` 载体）；"
        "06 修过的 `DAMAGE_AFTER_TAKE` 消费钩子仍然静默 ⇒ 同一件事只公告一次"
    )

    hook = next(
        hook
        for hook in CATALOG[JIE_PAOXIAO].hooks
        if hook.timing is Timing.DAMAGE_AFTER_TAKE
    )
    assert hook.condition is not None, (
        "旧钩子没有 condition ⇒ 任何伤害都建候选；本票补自校（来源是我 ∧ 渠道牌是【杀】族）"
    )
    assert hook.announce is False, (
        "自己的【杀】公告挂在 `USE_ON_USE` 那条只公告钩子上；这条消费钩子不得再加播"
    )


# ---------------------------------------------------------------------------
# 界张飞【咆哮】：公告 = 自己每次使用【杀】时（bug-batch-2026q4 票 07 / R6）
# ---------------------------------------------------------------------------


class _UseAnyCard:
    """出牌阶段使用指定的那张牌（``card_id``），否则结束阶段；响应一律放弃。

    不取"候选里的第一个 ``UseCard``"：出牌阶段之前还有一个摸牌阶段，那两张牌混在同一条
    候选里——本类只认调用方点名的那一张，断言才不会被摸牌阶段带偏。
    """

    def __init__(self, card_id: int) -> None:
        self.card_id = card_id
        self.used: list[int] = []

    def respond(self, query):
        if query.kind == QueryKind.PLAY_PHASE:
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.card_id == self.card_id:
                    self.used.append(action.card.card_id)
                    return action
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def _paoxiao_announcements(engine) -> list[str]:
    """发动缓冲里属于界张飞【咆哮】的那些条目（公告不进记录流，只在这里看得到）。"""
    return [e.skill_id for e in engine.skill_activations if e.skill_id == JIE_PAOXIAO]


def test_jie_paoxiao_announces_only_on_its_own_slash():
    """票 07 / R6：自己使用【杀】⇒ 公告 1 次；别人用【杀】/ 自己用锦囊 ⇒ 0 次。

    判据走**牌族**（``is_slash(behavior_for(card))``）而不是牌名白名单：公告钩子挂在
    ``USE_ON_USE`` 上，条件自校"使用者 = 持有者"；与 06 修过的 ``DAMAGE_AFTER_TAKE``
    条件钩子**不是**同一条通道（那条没有 ``announce``）⇒ 同一张【杀】只公告一次。
    """
    # ---- ① 自己的【杀】⇒ 恰好一次 ----
    slash = _cards("slash")[0]
    own = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_zhangfei", hand=(slash,)),
            SeatSpec(hp=4, hp_max=4),
        ],
        deck=_deck_excluding(slash),
        turn_seat=0,
    )
    engine = Engine.from_state(own, seed=41)
    player = _SlashSpam()
    run_until(engine, [player, PassPlayer()], lambda e: e.state.player(1).hp == 3)

    assert player.used == [slash], "前提：自己的【杀】真的用出去并命中"
    assert _paoxiao_announcements(engine) == [JIE_PAOXIAO], (
        "自己使用【杀】⇒ 恰好一条公告（使用帧播；伤害帧的 DAMAGE_AFTER_TAKE 不叠）"
    )

    # ---- ② 别人的【杀】⇒ 0 次 ----
    first, second = _cards("slash")[:2]
    other = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_zhangfei", hp=4, hp_max=4),
            SeatSpec(hero="zhangfei", hand=(first, second)),
        ],
        deck=_deck_excluding(first, second),
        turn_seat=1,
    )
    other_engine = Engine.from_state(other, seed=42)
    run_until(
        other_engine,
        [PassPlayer(), _SlashSpam()],
        lambda e: e.state.player(0).hp < 4,
    )
    assert _paoxiao_announcements(other_engine) == [], "别人的【杀】不是我的效果，不公告"

    # ---- ③ 自己的锦囊 ⇒ 0 次（判族不认牌名） ----
    trick = _cards("ex_nihilo")[0]
    trick_state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_zhangfei", hand=(trick,)),
            SeatSpec(hp=4, hp_max=4),
        ],
        deck=_deck_excluding(trick),
        turn_seat=0,
    )
    trick_engine = Engine.from_state(trick_state, seed=43)
    user = _UseAnyCard(trick)
    run_until(trick_engine, [user, PassPlayer()], lambda e: bool(user.used))

    assert user.used == [trick], "前提：自己的锦囊真的用出去"
    assert _paoxiao_announcements(trick_engine) == [], "锦囊不是【杀】族，不公告"

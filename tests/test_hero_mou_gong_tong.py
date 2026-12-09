"""谋攻篇-同包：谋刘赪【掠影】【莺舞】（mou-gong-tong 票 01）。

用户 2026-11-21 签的 Q1–Q10（票面 §7）里能被机械钉住的那些：

- **Q2** = ② 逐目标折算：一名目标 1 个标记、两名目标 2 个、> 两名目标也只 2 个；
- **Q3** = 两条技能共用**一个**「椎」池，来源 = 掠影（失去掠影整池清空、失效不动）；
- **Q4** = ① 没有合法目标时，强制的"移去 2 个 + 摸 1 张"照做，只是不发"是否视为使用"那一问；
- **Q6** = 「若你拥有技能『掠影』」= **实例还在**（失效仍算拥有，失去才不算）；
- **Q7** = 每阶段计数复用 `catalog._PHASE_USE_MASK` 位段（不动共享代码），出牌阶段起点复位；
- **Q8** = 「无次数限制的【杀】」= `counts=False`（不占次数、也不受上限）。

时机面另钉两条（票面「本票的工程口径」第 1、2 条）：② 在**指定目标时**
（`USE_DESIGNATE_TARGET`，不是铁骑 / 烈弓的「指定目标后」），① 在 `RESOLVE_AFTER_END`。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Color, RuleConfig, SkillType, hero_by_id, hero_skill_ids, load_content_pack
from sgs.engine import Engine
from sgs.skills import CATALOG
from sgs.skills.catalog import (
    MATCH_OWNER_KEY,
    instance_key,
    reset_phase_skill_state,
    resolve_instances,
)
from sgs.skills.hero_mou_gong import (
    _DAMAGE_TRICKS,
    _lveying_finish_condition,
    _lveying_gain,
    _lveying_target_condition,
    _mark_phase_use,
    _marker_count,
    _phase_uses,
    _yingwu_finish_condition,
    _yingwu_gain,
    _yingwu_target_condition,
    LVEYING,
    MARKER,
    YINGWU,
)
from sgs.state import (
    EndPhase,
    FrameKind,
    GameState,
    MoveReason,
    Pass,
    Phase,
    PlayCard,
    SelectCards,
    SelectOption,
    UseCard,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from support import SeatSpec, build_state, cards_of_type, deck_excluding, run_queries

PACK = load_content_pack(deck_profile="standard_108")
PACK_160 = load_content_pack(deck_profile="standard_ex_160")
HERO = "mou_liucheng"


class _Host:
    """条件 / 回调只需要 ``state``（``_Host`` = 真实引擎也行，两者同形）。"""

    def __init__(self, state: GameState) -> None:
        self.state = state


class _Frame:
    """条件 / 回调只读 ``frame.data``（外加 `add_marker` 用的 ``frame_id``）。"""

    def __init__(self, **data: Any) -> None:
        self.data = dict(data)
        self.frame_id = 1


def _state(*, seats: int = 3, turn_seat: int = 0, phase: Phase = Phase.PLAY) -> GameState:
    specs = [SeatSpec(hero=HERO)]
    specs.extend(SeatSpec() for _ in range(seats - 1))
    return build_state(
        pack=PACK,
        seats=specs,
        deck=deck_excluding(PACK),
        turn_seat=turn_seat,
        phase=phase,
    )


def _state_160(*, seats: int = 3, turn_seat: int = 0, phase: Phase = Phase.PLAY) -> GameState:
    """160 档局面（多出【火攻】【铁索连环】【兵粮寸断】）。"""
    specs = [SeatSpec(hero=HERO)]
    specs.extend(SeatSpec() for _ in range(seats - 1))
    return build_state(
        pack=PACK_160,
        seats=specs,
        deck=deck_excluding(PACK_160),
        turn_seat=turn_seat,
        phase=phase,
    )


def _card(state: GameState, type_id: str) -> Any:
    """牌堆里第一张该牌名的 ``CardRef``（牌型判据只读 ``type``）。"""
    for card in state.cards:
        if card.type == type_id:
            return card
    raise AssertionError(f"{type_id} 不在牌堆里")


def _frame_for(
    state: GameState,
    *,
    card: Any,
    targets: tuple[int, ...],
    owner: int = 0,
    source: int | None = None,
) -> _Frame:
    return _Frame(
        **{
            MATCH_OWNER_KEY: owner,
            "source": owner if source is None else source,
            "card": card,
            "targets": targets,
            # 受伤后类技能（谋夏侯惇【刚烈】）读帧的 `target` 判"受伤的是不是我"。
            "target": targets[0] if targets else None,
        }
    )


def _markers(state: GameState, seat: int = 0) -> int:
    return _marker_count(state, seat)


# ---------------------------------------------------------------------------
# 数据面 / 声明面
# ---------------------------------------------------------------------------


def test_the_pack_ships_the_hero_with_both_skills() -> None:
    """数据面：谋攻篇-同包装载得出谋刘赪（真名刘赪、群、女、3 体力），两条技能都在 CATALOG。"""
    hero = hero_by_id(HERO)
    assert hero is not None
    assert hero.name == "谋刘赪"
    assert hero.true_name == "刘赪"
    assert hero.kingdom.value == "qun"
    assert hero.gender.value == "female"
    assert hero.hp_max == 3
    assert hero_skill_ids(HERO) == (LVEYING, YINGWU)
    assert LVEYING in CATALOG and YINGWU in CATALOG


def test_both_skills_are_two_forced_hooks() -> None:
    """声明面：每条技能 = 两个**强制**钩子（牌面无「可」）；② 是簿记段、① 不是。"""
    for skill_id in (LVEYING, YINGWU):
        definition = CATALOG[skill_id]
        assert definition.skill_type is SkillType.NORMAL
        assert definition.locked is False
        assert [hook.timing for hook in definition.hooks] == [
            Timing.USE_DESIGNATE_TARGET,
            Timing.RESOLVE_AFTER_END,
        ]
        assert all(hook.forced for hook in definition.hooks), "牌面没有「可以」⇒ 触发段不由玩家确认"
        assert definition.hooks[0].bookkeeping is True, "② 只是记账（加一个标记），不上脸"
        assert definition.hooks[1].bookkeeping is False, "① 有真效果（移去 / 摸牌 / 可选视为使用）"
        assert set(definition.step_requirements) == {"use", "target"}


def test_the_damage_trick_list_is_the_official_one() -> None:
    """伤害类锦囊 = 2022 第三章 L66 的官方名单里本仓有牌面的那四张（其余五张尚无牌堆数据）。"""
    types_160 = {card.type for card in PACK_160.deck.cards}
    assert _DAMAGE_TRICKS <= types_160, "名单里的牌名必须都在本仓牌堆里，否则是写错了 id"
    assert _DAMAGE_TRICKS == {"duel", "fire_attack", "barbarian_invasion", "arrow_barrage"}
    types_108 = {card.type for card in PACK.deck.cards}
    assert _DAMAGE_TRICKS - types_108 == {"fire_attack"}, "108 档没有【火攻】，它只在 160 档"
    for type_id in (
        "dismantlement",
        "snatch",
        "ex_nihilo",
        "nullify",
        "peach_garden",
        "borrowed_sword",
        "harvest",
        "iron_chain",
    ):
        assert type_id in types_160
        assert type_id not in _DAMAGE_TRICKS, "非伤害类普通锦囊不能被算进伤害名单"


# ---------------------------------------------------------------------------
# ② 的条件：自己的出牌阶段 / 额度 / 牌型 / 目标
# ---------------------------------------------------------------------------


def test_lveying_marker_needs_my_own_play_phase() -> None:
    """「出牌阶段限两次」⇒ 只在自己的出牌阶段（2022 第二章 L81；账本界【渐营】② 同一口径）。"""
    slash = _card(_state(), "slash")
    own = _state()
    other_turn = _state(turn_seat=1)
    wrong_phase = _state(phase=Phase.DRAW)
    assert _lveying_target_condition(_Host(own), _frame_for(own, card=slash, targets=(1,)))
    assert not _lveying_target_condition(
        _Host(other_turn), _frame_for(other_turn, card=slash, targets=(1,))
    ), "别人的出牌阶段不算"
    assert not _lveying_target_condition(
        _Host(wrong_phase), _frame_for(wrong_phase, card=slash, targets=(1,))
    ), "自己的摸牌阶段也不算"


def test_lveying_marker_needs_my_own_slash() -> None:
    """条件自校：不是我使用的【杀】、或那不是【杀】、或没有目标 ⇒ 不触发。"""
    state = _state()
    slash = _card(state, "slash")
    dismantlement = _card(state, "dismantlement")
    host = _Host(state)
    assert not _lveying_target_condition(
        host, _frame_for(state, card=slash, targets=(1,), source=1)
    ), "别人用的【杀】不给我标记"
    assert not _lveying_target_condition(
        host, _frame_for(state, card=dismantlement, targets=(1,))
    ), "锦囊不是【杀】"
    assert not _lveying_target_condition(host, _frame_for(state, card=slash, targets=()))


def test_gaining_markers_is_capped_at_two_per_play_phase() -> None:
    """用户裁定：一名目标 1 个、两名目标 2 个、> 两名目标也只 2 个；满额后不再给。"""
    state = _state(seats=4)
    slash = _card(state, "slash")
    engine = Engine.from_state(state, seed=7)

    _lveying_gain(engine, _frame_for(state, card=slash, targets=(1,)))
    assert _markers(state) == 1
    assert _phase_uses(state, 0, LVEYING) == 1

    _lveying_gain(engine, _frame_for(state, card=slash, targets=(1, 2)))
    assert _markers(state) == 2
    assert _phase_uses(state, 0, LVEYING) == 2

    _lveying_gain(engine, _frame_for(state, card=slash, targets=(1, 2, 3)))
    assert _markers(state) == 2, "额度用完 ⇒ 第三个目标也给不了标记"
    assert _phase_uses(state, 0, LVEYING) == 2


def test_gaining_merges_the_markers_into_one_pool_entry() -> None:
    """Q3 = A：两条技能都以掠影为来源 ⇒ 同名同来源合并成**一条**（`椎×2`，不是两条）。"""
    state = _state(seats=4)
    slash = _card(state, "slash")
    engine = Engine.from_state(state, seed=8)
    _lveying_gain(engine, _frame_for(state, card=slash, targets=(1, 2, 3)))
    entries = [marker for marker in state.player(0).markers if marker.name == MARKER]
    assert len(entries) == 1
    assert entries[0].count == 2
    assert entries[0].source_skill_id == LVEYING


def test_yingwu_counts_a_trick_that_targets_itself() -> None:
    """「指定一名角色」含自己 ⇒【无中生有】（目标是自己）照给 1 个标记。"""
    state = _state()
    ex_nihilo = _card(state, "ex_nihilo")
    engine = Engine.from_state(state, seed=9)
    assert _yingwu_target_condition(_Host(state), _frame_for(state, card=ex_nihilo, targets=(0,)))
    _yingwu_gain(engine, _frame_for(state, card=ex_nihilo, targets=(0,)))
    assert _markers(state) == 1


def test_yingwu_ignores_damage_tricks() -> None:
    """决斗 / 南蛮入侵 / 万箭齐发 / 火攻是**伤害类**普通锦囊 ⇒ ② 的条件为假。"""
    state = _state()
    for type_id in ("duel", "barbarian_invasion", "arrow_barrage"):
        card = _card(state, type_id)
        assert not _yingwu_target_condition(
            _Host(state), _frame_for(state, card=card, targets=(1,))
        ), type_id
    state_160 = _state_160()
    assert not _yingwu_target_condition(
        _Host(state_160),
        _frame_for(state_160, card=_card(state_160, "fire_attack"), targets=(1,)),
    ), "火攻"


def test_yingwu_needs_the_lveying_skill() -> None:
    """「若你拥有技能『掠影』」：失去掠影 ⇒ 不拥有（Q6 = A）。"""
    state = _state()
    ex_nihilo = _card(state, "ex_nihilo")
    engine = Engine.from_state(state, seed=11)
    engine.lose_skill(0, LVEYING)
    assert not _yingwu_target_condition(
        _Host(state), _frame_for(state, card=ex_nihilo, targets=(0,))
    )


def test_yingwu_still_gains_while_skills_are_suppressed() -> None:
    """技能**失效** ≠ 失去：失效仍算"拥有"（GLOSSARY「技能失效」）。"""
    state = _state()
    ex_nihilo = _card(state, "ex_nihilo")
    engine = Engine.from_state(state, seed=12)
    engine.suppress_skills(0, "hero.jie_machao.tieqi")
    assert _yingwu_target_condition(
        _Host(state), _frame_for(state, card=ex_nihilo, targets=(0,))
    ), "失效的掠影仍算「拥有」"


def test_markers_vanish_when_lveying_is_lost() -> None:
    """Q3 = A：「椎」的池挂在掠影上——失去掠影整池清空，失效不动标记。"""
    state = _state()
    slash = _card(state, "slash")
    engine = Engine.from_state(state, seed=13)
    _lveying_gain(engine, _frame_for(state, card=slash, targets=(1, 2)))
    assert _markers(state) == 2

    engine.suppress_skills(0, "hero.jie_machao.tieqi")
    assert _markers(state) == 2, "失效（无效）不动标记"

    state.player(0).suppressed_skills.clear()
    engine.lose_skill(0, LVEYING)
    assert _markers(state) == 0, "失去掠影 ⇒ 因它产生的标记全清"


def test_the_phase_counter_is_reset_by_the_play_phase_start() -> None:
    """Q7：每阶段计数住在 `_PHASE_USE_MASK` 位段，出牌阶段起点由既有复位点清掉。"""
    state = _state()
    for _ in range(2):
        _mark_phase_use(state, 0, LVEYING)
    assert _phase_uses(state, 0, LVEYING) == 2
    reset_phase_skill_state(state)
    assert _phase_uses(state, 0, LVEYING) == 0
    _mark_phase_use(state, 0, LVEYING)
    assert _phase_uses(state, 0, YINGWU) == 0, "按实例键分桶，两条技能互不串"


def test_the_phase_counter_lives_on_the_instance_key() -> None:
    """计数住 `skill_state[instance_key]`（与界顾雍移动版【慎行】同一段、同一复位点）。"""
    state = _state()
    _mark_phase_use(state, 0, YINGWU)
    keys = [
        instance_key(instance)
        for instance in resolve_instances(state, include_suppressed=True)
        if instance.owner == 0 and instance.skill_id == YINGWU
    ]
    assert len(keys) == 1
    assert state.skill_state.get(keys[0], 0) >> 32 == 1


# ---------------------------------------------------------------------------
# ① 的条件
# ---------------------------------------------------------------------------


def test_finish_needs_two_markers() -> None:
    """「椎」< 2 ⇒ 连条件都不成立（不发帧、不摸牌）。"""
    state = _state()
    slash = _card(state, "slash")
    host = _Host(state)
    assert not _lveying_finish_condition(host, _frame_for(state, card=slash, targets=(1,)))
    engine = Engine.from_state(state, seed=14)
    engine.add_marker(None, 0, name=MARKER, source_seat=0, source_skill_id=LVEYING, count=2)
    assert _lveying_finish_condition(host, _frame_for(state, card=slash, targets=(1,)))


def test_finish_is_not_limited_to_the_play_phase() -> None:
    """① 不锁阶段（OL 文本；移动版把「出牌阶段内」写在整条技能开头，见账本行 5）。"""
    state = _state(turn_seat=1, phase=Phase.DISCARD)
    engine = Engine.from_state(state, seed=15)
    engine.add_marker(None, 0, name=MARKER, source_seat=0, source_skill_id=LVEYING, count=2)
    host = _Host(state)
    assert _lveying_finish_condition(host, _frame_for(state, card=_card(state, "slash"), targets=(1,)))
    assert _yingwu_finish_condition(
        host, _frame_for(state, card=_card(state, "dismantlement"), targets=(1,))
    )


def test_yingwu_finish_fires_on_a_used_nullify() -> None:
    """【无懈可击】是普通锦囊（非伤害类）⇒ ① 触发；它不指定角色 ⇒ ② 永不因它触发。"""
    state = _state()
    nullify = _card(state, "nullify")
    engine = Engine.from_state(state, seed=16)
    engine.add_marker(None, 0, name=MARKER, source_seat=0, source_skill_id=LVEYING, count=2)
    host = _Host(state)
    assert _yingwu_finish_condition(host, _frame_for(state, card=nullify, targets=(1,)))
    assert not _yingwu_target_condition(
        host, _frame_for(state, card=nullify, targets=())
    ), "无懈的额定目标数是 0 ⇒ 它从不指定一名角色为目标"


# ---------------------------------------------------------------------------
# 端到端：① 的段机（移去 → 摸 → 问 → 选目标 → 视为使用）
# ---------------------------------------------------------------------------


class _Script:
    """最小脚本：按顺序打出指定的牌名，然后答 `SELECT_OPTION` / `SELECT_CARDS`。"""

    def __init__(
        self,
        *,
        plays: tuple[str, ...] = (),
        target: int = 1,
        accept: bool = True,
        slash_count: int = 0,
    ) -> None:
        self.plays = list(plays)
        self.target = target
        self.accept = accept
        self.slash_count = slash_count
        self.engine: Any = None
        self._armed = False
        self.options: list[str] = []

    @staticmethod
    def _passable(query: Any) -> Any:
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]

    def respond(self, query: Any) -> Any:
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "PLAY_PHASE":
            if self.slash_count and not self._armed:
                # 【杀】的次数在**出牌阶段起点**被复位，故摆局面只能在第一问这里补记。
                self._armed = True
                self.engine.state.player(0).card_use_counts["slash"] = self.slash_count
            for wanted in list(self.plays):
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.type == wanted:
                        self.plays.remove(wanted)
                        return action
            return next(action for action in query.legal_actions if isinstance(action, EndPhase))
        if kind == "SELECT_OPTION":
            skill_id = str(getattr(query, "skill_id", "") or "")
            self.options.append(skill_id)
            if skill_id.endswith(":target"):
                for action in query.legal_actions:
                    if isinstance(action, SelectOption) and action.choice == f"seat:{self.target}":
                        return action
                raise AssertionError(f"目标座位不在候选里：{query.legal_actions!r}")
            if self.accept:
                for action in query.legal_actions:
                    if isinstance(action, SelectOption):
                        return action
            return self._passable(query)
        if kind == "SELECT_CARDS":
            for action in query.legal_actions:
                if isinstance(action, SelectCards):
                    return action
            return self._passable(query)
        if kind == "RESPOND":
            for action in query.legal_actions:
                if isinstance(action, PlayCard) and action.card.type == "slash":
                    return action
            return self._passable(query)
        return self._passable(query)


def _battle(
    *,
    plays: tuple[str, ...],
    target: int = 1,
    accept: bool = True,
    seed: int = 21,
    slash_count: int = 0,
    hand_extra: tuple[str, ...] = (),
):
    """两人局：座 0 = 谋刘赪（手里摆 `plays` 的牌，另可加 `hand_extra` 只握不打）。"""
    hand = tuple(cards_of_type(PACK, type_id)[0] for type_id in plays)
    hand += tuple(cards_of_type(PACK, type_id)[0] for type_id in hand_extra)
    prey = cards_of_type(PACK, "dodge")[:2]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=HERO, hand=hand), SeatSpec(hand=tuple(prey))],
        deck=deck_excluding(PACK, *hand, *prey),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    if slash_count:
        state.player(0).card_use_counts["slash"] = slash_count
    engine = Engine.from_state(state, seed=seed)
    script = _Script(plays=plays, target=target, accept=accept, slash_count=slash_count)
    script.engine = engine
    players = [script, _Script()]

    def stop(e: Any) -> bool:
        return (
            e.pending is not None
            and str(getattr(e.pending.kind, "value", e.pending.kind)) == "PLAY_PHASE"
            and bool(script.options)
        )

    run_queries(engine, players, stop)
    return engine, script


def test_a_trick_and_a_slash_pay_for_a_virtual_dismantlement() -> None:
    """端到端：先【无中生有】（莺舞② +1）再【杀】（掠影② +1）⇒ 掠影① 移去 2、摸 1、
    问一次"是否视为使用【过河拆桥】"、选目标、真的使用；那张虚拟【过河拆桥】结算结束后
    又触发莺舞②（新的非伤害类普通锦囊）⇒ 最终余 1 个标记。
    """
    engine, script = _battle(plays=("ex_nihilo", "slash"))
    state = engine.state
    assert [item.split(":")[-1] for item in script.options] == ["use", "target"]
    assert _markers(state) == 1, "无中生有 +1、杀 +1、掠影① 移去 2、虚拟拆桥 +1"
    assert _phase_uses(state, 0, YINGWU) == 2, "无中生有 1 次 + 虚拟【过河拆桥】1 次"
    assert _phase_uses(state, 0, LVEYING) == 1, "只有【杀】那一次（虚拟拆桥不是【杀】）"


def test_declining_the_virtual_dismantlement_keeps_the_spend_and_the_draw() -> None:
    """「可以」= 必含放弃出口：放弃 ⇒ 标记照扣、牌照摸，只是不视为使用。"""
    engine, script = _battle(plays=("ex_nihilo", "slash"), accept=False)
    state = engine.state
    assert script.options and script.options[0].endswith(":use")
    assert _markers(state) == 0, "放弃之后没有新的锦囊使用 ⇒ 不再加标记"
    assert _phase_uses(state, 0, YINGWU) == 1, "只有【无中生有】那一次"


def test_the_virtual_slash_counts_toward_the_slash_limit() -> None:
    """Q8（用户 2026-11-21 修订）：莺舞① 的「无次数限制」= 规则 §17.2 的 **② 档**——
    **越过上限也能用，但照常计入次数**。

    局面：本阶段【杀】的次数已经用完（记账 1），两张非伤害类普通锦囊攒出两颗「椎」⇒
    莺舞① 出虚拟【杀】：这一发照发（技能自己发起的使用不查 ``check_count``），而
    `card_use_counts["slash"]` 由 1 变 2。
    """
    engine, script = _battle(plays=("ex_nihilo", "dismantlement"), slash_count=1)
    state = engine.state
    assert [item.split(":")[-1] for item in script.options] == ["use", "target"]
    assert state.player(0).card_use_counts.get("slash") == 2, "产物【杀】照常计入次数"
    assert _markers(state) == 1, "虚拟【杀】又触发掠影②（+1）"
    assert _phase_uses(state, 0, LVEYING) == 1


def test_the_virtual_slash_first_blocks_a_physical_slash_afterwards() -> None:
    """用户 2026-11-21 口径的实机形态：**先**出莺舞① 的「无次数限制」【杀】⇒ 计入 1 次
    ⇒ 手里那张实体【杀】随后**不可用**（达到本阶段上限）。
    """
    engine, script = _battle(
        plays=("ex_nihilo", "dismantlement"),
        hand_extra=("slash",),
    )
    state = engine.state
    assert [item.split(":")[-1] for item in script.options] == ["use", "target"]
    assert state.player(0).card_use_counts.get("slash") == 1, "虚拟【杀】计入 1 次"
    pending = engine.pending
    assert pending is not None
    assert str(getattr(pending.kind, "value", pending.kind)) == "PLAY_PHASE"
    usable = {
        str(action.card.type)
        for action in pending.legal_actions
        if isinstance(action, UseCard)
    }
    assert "slash" not in usable, "额度已满 ⇒ 实体【杀】不再出现在候选里"


# ---------------------------------------------------------------------------
# 谋夏侯惇（mou-xiahoudun 票 01）：【刚烈】【清俭】
#
# 裁定来源 = `.scratch/mou-xiahoudun/issues/01-mou-xiahoudun.md`（用户 2026-12-08 签）：
# 逐事件触发；链式续跑（黑 ⇒ 选项 2；手牌数相同 ⇒ 选项 1）；手牌数的读点 = **造成伤害事件
# 完全结算完之后**；清俭「这批恰好一张」；额度按角色 id 记在技能侧、轮边界刷新。
# ---------------------------------------------------------------------------

XIAHOUDUN = "mou_xiahoudun"
MOU_GANGLIE_ID = "hero.mou_xiahoudun.ganglie"
MOU_QINGJIAN_ID = "hero.mou_xiahoudun.qingjian"


def _ids_by_color(color) -> list[int]:
    """108 档里按颜色给 ``card_id``（按数据表顺序）。"""
    from sgs.data import color_of_suit

    return [
        index
        for index, card in enumerate(PACK.deck.cards)
        if color_of_suit(card.suit) is color
    ]


class _MouAnswer:
    """谋夏侯惇两条技能的脚本应答；其余询问取最小合法应答。

    ``activate``：允许发动的技能 id 集合；``option`` / ``card``：``SELECT_OPTION`` /
    ``SELECT_CARDS`` 的应答函数（缺省取 Pass / 最少张）。
    """

    def __init__(self, *, activate=(), option=None, card=None) -> None:
        self.activate = frozenset(activate)
        self._option = option
        self._card = card
        self.seen: list[Any] = []

    def respond(self, query):
        self.seen.append(query)
        if query.kind == "SKILL_ACTIVATION":
            if query.skill_id in self.activate:
                for action in query.legal_actions:
                    if getattr(action, "kind", None) == "ActivateSkill":
                        return action
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
        if query.kind == "SELECT_OPTION" and self._option is not None:
            return self._option(query)
        if query.kind == "SELECT_CARDS" and self._card is not None:
            return self._card(query)
        return _pass_or_first(query)


def _pass_or_first(query):
    """最小合法应答：响应 / 濒死放弃、出牌阶段直接结束、弃牌阶段挑最少张。"""
    if query.kind == "PLAY_PHASE":
        for action in query.legal_actions:
            if isinstance(action, EndPhase):
                return action
    if query.kind in ("RESPOND", "DODGE", "PEACH"):
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
    if query.kind == "DISCARD":
        return min(
            query.legal_actions, key=lambda action: len(getattr(action, "cards", ()))
        )
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    return query.legal_actions[0]


def _advance(engine, players, stop) -> Engine:
    """推进到 ``stop(engine)`` 成立（与 `test_hero_damage_after.py` 同一手写推进）。"""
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


def _damage_engine(*, source: SeatSpec, target: SeatSpec, amount: int = 1):
    """压一个与引擎同形的 ``DAMAGE`` 子帧；座位 0 = 来源、座位 1 = 受伤者（谋夏侯惇）。"""
    used = (
        tuple(source.hand)
        + tuple(source.equip)
        + tuple(source.judge)
        + tuple(target.hand)
        + tuple(target.equip)
        + tuple(target.judge)
    )
    state = build_state(
        pack=PACK,
        seats=[source, target, SeatSpec()],
        deck=deck_excluding(PACK, *used),
    )
    engine = Engine.from_state(state, seed=7)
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
            "amount": amount,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    return engine


def _settled(engine) -> bool:
    """栈空、没有待答询问、也没有挂起的"失去牌后"续跑（`test_hero_move_after.py` 同口径）。"""
    return not engine.stack and engine.pending is None and not engine._move_pending


def _run_damage(engine, players):
    """跑到**整条结算链出空**——刚烈会压一条嵌套的伤害子帧，只看第一条 ``DAMAGE_END``
    会在子帧那一步就停（链的"手牌数相同 ⇒ 再执行选项 1"就还没发生）。"""
    return _advance(engine, players, _settled)


def _whose_queries(player) -> list[Any]:
    return [
        query
        for query in player.seen
        if query.kind == "SELECT_OPTION"
        and str(getattr(query, "skill_id", "")).startswith("ganglie:whose:")
    ]


def _accept_qingjian(query):
    """【清俭】的发动确认（单选项 + Pass）：选「发动」。"""
    for action in query.legal_actions:
        if getattr(action, "choice", None) == "qingjian:yes":
            return action
    return _pass_or_first(query)


def _pick_option(choice: str):
    """返回"选某个选项 id"的应答函数。"""

    def _answer(query):
        for action in query.legal_actions:
            if getattr(action, "choice", None) == choice:
                return action
        return _pass_or_first(query)

    return _answer


def _pick_black_own_card(query):
    """自己手牌是可见槽 ⇒ 按颜色挑那一张（黑优先，没有黑就挑第一张）。"""
    single = [action for action in query.legal_actions if len(action.picks) == 1]
    for action in single:
        slot = query.slots[action.picks[0]]
        if slot.card is not None and slot.card.color is Color.BLACK:
            return action
    return single[0]


def _own_and_source(*, own: tuple[int, ...], enemy: tuple[int, ...], enemy_hero="guojia"):
    return SeatSpec(hero=enemy_hero, hand=enemy), SeatSpec(hero=XIAHOUDUN, hand=own)


def test_the_pack_ships_mou_xiahoudun_with_both_skills() -> None:
    """数据面：谋攻篇-同包装着谋夏侯惇（真名夏侯惇、魏、男、4 体力），两条技能都在 CATALOG。"""
    hero = hero_by_id(XIAHOUDUN)
    assert hero is not None
    assert hero.name == "谋夏侯惇"
    assert hero.true_name == "夏侯惇"
    assert hero.kingdom.value == "wei"
    assert hero.gender.value == "male"
    assert hero.hp_max == 4
    assert hero_skill_ids(XIAHOUDUN) == (MOU_GANGLIE_ID, MOU_QINGJIAN_ID)
    assert MOU_GANGLIE_ID in CATALOG and MOU_QINGJIAN_ID in CATALOG


def test_mou_xiahoudun_declarations() -> None:
    """声明面：刚烈 = 受伤后**逐事件**钩子；清俭 = 失去牌后钩子 + 每轮额度标记。"""
    ganglie = CATALOG[MOU_GANGLIE_ID]
    assert ganglie.locked is False and ganglie.skill_type is SkillType.NORMAL
    assert [hook.timing for hook in ganglie.hooks] == [Timing.DAMAGE_AFTER_TAKE]
    assert ganglie.hooks[0].per_point is False, "牌面没有「1 点」⇒ 逐事件，不是逐点"
    assert ganglie.hooks[0].handler is not None and ganglie.hooks[0].flow is None
    assert set(ganglie.step_requirements) == {"choice", "whose", "card"}
    qingjian = CATALOG[MOU_QINGJIAN_ID]
    assert qingjian.locked is False
    assert [hook.timing for hook in qingjian.hooks] == [Timing.MOVE_AFTER]
    assert qingjian.hooks[0].forced is True, "「是否发动」由 handler 手写问（逐次移动一问）"
    assert set(qingjian.step_requirements) == {"activate"}
    assert qingjian.per_round_limit is True, "每轮每名角色一次 ⇒ 轮次要落 turn_change"


def test_ganglie_is_not_offered_without_a_damage_source() -> None:
    """无来源（【闪电】一类）/ 来源是自己 / 来源已阵亡 / 受伤的不是我 ⇒ 条件恒假（L1932）。"""
    from sgs.skills.hero_mou_gong import _mou_ganglie_condition

    slash = _card(_state(), "slash")
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=XIAHOUDUN), SeatSpec(), SeatSpec(alive=False)],
        deck=deck_excluding(PACK),
    )
    assert _mou_ganglie_condition(
        _Host(state), _frame_for(state, card=slash, targets=(0,), owner=0, source=1)
    )
    assert not _mou_ganglie_condition(
        _Host(state), _frame_for(state, card=slash, targets=(0,), owner=0, source=None)
    ), "无来源 ⇒ 不触发"
    assert not _mou_ganglie_condition(
        _Host(state), _frame_for(state, card=slash, targets=(0,), owner=0, source=0)
    ), "来源是自己 ⇒ 不触发"
    assert not _mou_ganglie_condition(
        _Host(state), _frame_for(state, card=slash, targets=(0,), owner=0, source=2)
    ), "来源已阵亡 ⇒ 不触发"
    assert not _mou_ganglie_condition(
        _Host(state), _frame_for(state, card=slash, targets=(0,), owner=1, source=0)
    ), "受伤的不是持有者 ⇒ 不触发"


def test_ganglie_triggers_once_per_damage_event() -> None:
    """牌面无「1 点」⇒ 一次受 2 点伤害只问**一次**「是否发动」（与标 / 界刚烈的逐点不同）。"""
    black = _ids_by_color(Color.BLACK)
    red = _ids_by_color(Color.RED)
    source, target = _own_and_source(enemy=(black[0],), own=(red[0],))
    engine = _damage_engine(source=source, target=target, amount=2)
    players = [_MouAnswer(activate=()), _MouAnswer(activate=()), _MouAnswer()]
    _run_damage(engine, players)
    asked = [q for q in players[1].seen if q.kind == "SKILL_ACTIVATION"]
    assert [q.skill_id for q in asked] == [MOU_GANGLIE_ID], "2 点伤害只问一次"


def test_ganglie_black_discard_runs_option_two() -> None:
    """选项 1 弃到黑牌 ⇒ 强制接选项 2：来源受到 1 点（弃的是自己的牌 ⇒ 选人步省略）。"""
    black = _ids_by_color(Color.BLACK)
    source, target = _own_and_source(enemy=(), own=(black[0],))
    engine = _damage_engine(source=source, target=target)
    players = [
        _MouAnswer(activate=()),
        _MouAnswer(activate=(MOU_GANGLIE_ID,), option=_pick_option("弃置一张牌")),
        _MouAnswer(),
    ]
    _run_damage(engine, players)
    state = engine.state
    assert black[0] in state.discard, "自己那张黑牌被弃"
    assert state.player(0).hp == 3, "黑牌 ⇒ 选项 2 对伤害来源造成 1 点"
    assert not _whose_queries(players[1]), "只有自己一侧有牌 ⇒ 不出现选人步"


def test_ganglie_red_discard_ends_the_chain() -> None:
    """弃到红牌 ⇒ 不执行选项 2（来源不掉血）、链收口。"""
    red = _ids_by_color(Color.RED)
    source, target = _own_and_source(enemy=(), own=(red[0],))
    engine = _damage_engine(source=source, target=target)
    players = [
        _MouAnswer(activate=()),
        _MouAnswer(activate=(MOU_GANGLIE_ID,), option=_pick_option("弃置一张牌")),
        _MouAnswer(),
    ]
    _run_damage(engine, players)
    state = engine.state
    assert red[0] in state.discard
    assert state.player(0).hp == 4, "红牌 ⇒ 选项 2 不执行"
    assert not _whose_queries(players[1]), "选项 1（自己侧）只有一步"


def test_ganglie_equal_hands_run_option_one_again_with_a_fresh_ask_id() -> None:
    """手牌数相同 ⇒ 回到选项 1；第 2 轮的询问 id 与第 1 轮**不同**（不会读回上一轮答案）。"""
    black = _ids_by_color(Color.BLACK)
    red = _ids_by_color(Color.RED)
    # 自己的手牌 2 张（黑 + 红）、来源 1 张：弃黑后 1 : 1 ⇒ 打完手牌数仍相同 ⇒ 再执行一次。
    source, target = _own_and_source(enemy=(red[1],), own=(black[0], red[0]))
    engine = _damage_engine(source=source, target=target)
    players = [
        _MouAnswer(activate=()),
        _MouAnswer(
            activate=(MOU_GANGLIE_ID,),
            option=_pick_option("弃置一张牌"),
            card=_pick_black_own_card,
        ),
        _MouAnswer(),
    ]
    _run_damage(engine, players)
    asked = _whose_queries(players[1])
    assert len(asked) == 2, f"黑牌 ⇒ 打完手牌数相同 ⇒ 再执行一次选项 1，实得 {len(asked)} 次"
    assert asked[0].skill_id != asked[1].skill_id, "两轮各一个询问身份（G8）"


def test_ganglie_whose_step_is_skipped_when_only_one_side_has_cards() -> None:
    """选项 1 只有自己一侧有牌 ⇒ 不发"选谁"那一问（直提）。"""
    black = _ids_by_color(Color.BLACK)
    source, target = _own_and_source(enemy=(), own=(black[0],))
    engine = _damage_engine(source=source, target=target)
    players = [
        _MouAnswer(activate=()),
        _MouAnswer(activate=(MOU_GANGLIE_ID,), option=_pick_option("弃置一张牌")),
        _MouAnswer(),
    ]
    _run_damage(engine, players)
    assert not _whose_queries(players[1]), "只剩一侧有牌 ⇒ 不出现选人步"
    assert black[0] in engine.state.discard, "自己的黑牌被弃（唯一的合法选择）"


def test_ganglie_option_one_is_absent_when_no_card_can_be_discarded() -> None:
    """两侧都没牌 ⇒ 选项闭集只剩选项 2（删掉而不是置灰）。"""
    from sgs.skills.hero_mou_gong import _mou_ganglie_options

    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=XIAHOUDUN), SeatSpec(), SeatSpec()],
        deck=deck_excluding(PACK),
    )
    assert _mou_ganglie_options(state, 0, 1) == ("对伤害来源造成1点伤害",)


def test_ganglie_hand_count_is_read_after_nested_damage_after_skills() -> None:
    """用户的郭嘉算例：手牌数在**伤害事件完全结算之后**读——遗计摸两张会改掉判据。"""
    black = _ids_by_color(Color.BLACK)
    red = _ids_by_color(Color.RED)
    # 自己 2 张（弃 1 张黑后剩 1）、郭嘉 1 张 ⇒ 遗计之前是 1 : 1（相同）；遗计把两张牌收进
    # 郭嘉手里后是 1 : 3（不同）⇒ 不再执行选项 1。
    source, target = _own_and_source(enemy=(red[1],), own=(black[0], red[0]))
    engine = _damage_engine(source=source, target=target)

    def card(query):
        # 遗计的两张亮牌一次收齐（`picks` 两个）⇒ 全给同一个座位。
        for action in query.legal_actions:
            if len(action.picks) == 2:
                return action
        return _pick_black_own_card(query)

    def option(query):
        skill = str(getattr(query, "skill_id", ""))
        if skill.startswith("yiji:give:"):
            return _pick_option("seat:0")(query)
        return _pick_option("弃置一张牌")(query)

    players = [
        _MouAnswer(activate=("hero.guojia.yiji",), option=option, card=card),
        _MouAnswer(activate=(MOU_GANGLIE_ID,), option=_pick_option("弃置一张牌"), card=card),
        _MouAnswer(),
    ]
    _run_damage(engine, players)
    assert len(engine.state.player(0).hand) == 3, "遗计把两张牌收进了郭嘉手里"
    assert len(_whose_queries(players[1])) == 1, (
        "手牌数在遗计之后读 ⇒ 1 : 3 不同 ⇒ 不再执行选项 1"
    )


def _discard_engine(*, victim: SeatSpec, discard_count: int):
    """造一个"谋夏侯惇在座、某角色被弃 N 张牌"的局面，并直接压一条弃置移动。

    比走完整回合干净：弃牌阶段的弃置是"弃到上限"的循环，清俭把牌还回去会让它再弃一次。
    """
    specs = [SeatSpec(hero=XIAHOUDUN), victim, SeatSpec()]
    used = tuple(victim.hand) + tuple(victim.equip) + tuple(victim.judge)
    state = build_state(pack=PACK, seats=specs, deck=deck_excluding(PACK, *used))
    engine = Engine.from_state(state, seed=7)
    engine.move_in_frame(
        None,
        state.refs(tuple(victim.hand[:discard_count])),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=1,
        actor=0,
    )
    return engine


def test_qingjian_gains_back_the_discarded_card_and_draws_one() -> None:
    """恰好一张被弃置 ⇒ 清俭把那张还给原主、然后持有者摸一张。"""
    black = _ids_by_color(Color.BLACK)
    engine = _discard_engine(
        victim=SeatSpec(hero="guojia", hand=(black[0],)), discard_count=1
    )
    players = [
        _MouAnswer(activate=(), option=_accept_qingjian),
        _MouAnswer(activate=()),
        _MouAnswer(),
    ]
    _advance(engine, players, _settled)
    state = engine.state
    assert black[0] in state.player(1).hand, "那张牌还给了原主"
    assert black[0] not in state.discard
    assert len(state.player(0).hand) == 1, "然后你摸一张（座位 0 = 谋夏侯惇）"
    assert any(
        q.kind == "SELECT_OPTION"
        and str(getattr(q, "skill_id", "")) == "qingjian:activate"
        for q in players[0].seen
    ), "清俭被问过一次（座位 0 是持有者）"


def test_qingjian_is_not_offered_when_two_cards_are_discarded_at_once() -> None:
    """「仅一张」= 这批恰好一张 ⇒ 一次弃两张时整条不触发。"""
    black = _ids_by_color(Color.BLACK)
    engine = _discard_engine(
        victim=SeatSpec(hero="guojia", hand=(black[0], black[1])), discard_count=2
    )
    players = [
        _MouAnswer(activate=(), option=_accept_qingjian),
        _MouAnswer(activate=()),
        _MouAnswer(),
    ]
    _advance(engine, players, _settled)
    assert black[0] in engine.state.discard and black[1] in engine.state.discard
    assert not any(
        q.kind == "SELECT_OPTION"
        and str(getattr(q, "skill_id", "")) == "qingjian:activate"
        for q in players[0].seen
    ), "一次弃两张不触发清俭"


def test_qingjian_is_not_offered_for_a_refoge_or_a_replaced_equipment() -> None:
    """重铸 / 顶替不算「弃置」：条件恒假（账本 L1185 / L1363）；别人动手弃置则算。"""
    from sgs.skills.hero_mou_gong import _mou_qingjian_condition
    from sgs.skills.move_after import MOVE_EVENT_KEY, MoveEvent

    black = _ids_by_color(Color.BLACK)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=XIAHOUDUN), SeatSpec(hand=(black[0],)), SeatSpec()],
        deck=deck_excluding(PACK, black[0]),
    )
    card = state.cards[black[0]]

    def _event(reason, *, actor):
        return MoveEvent(
            cards=(card,),
            from_zone=ZoneRef(Zone.HAND, 1),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=reason,
            owner=1,
            after_holder=None,
            actor=actor,
        )

    def _frame(event):
        return _Frame(**{MOVE_EVENT_KEY: event, MATCH_OWNER_KEY: 0})

    assert _mou_qingjian_condition(
        _Host(state), _frame(_event(MoveReason.DISCARD, actor=1))
    ), "直接弃置算弃置"
    assert not _mou_qingjian_condition(
        _Host(state), _frame(_event(MoveReason.REFORGE, actor=1))
    ), "重铸不算弃置"
    assert not _mou_qingjian_condition(
        _Host(state), _frame(_event(MoveReason.LOSE, actor=None))
    ), "顶替（没有操使者的 LOSE）不算弃置"
    assert _mou_qingjian_condition(
        _Host(state), _frame(_event(MoveReason.LOSE, actor=0))
    ), "别人动手弃置（LOSE + 弃牌堆 + 有操使者）算弃置"


def test_qingjian_reads_the_single_lost_card_after_a_non_discard_step() -> None:
    """票 04b：一条操作里"被弃置的那张"不是首条移动 ⇒ 照常触发，且还回去的正是它。

    构造：同一角色先把手牌里的【赤兔】置入**自己的装备区**（不是失去、也不是弃置），再把
    另一张手牌弃进弃牌堆。旧读法取首条移动的 ``len(move.cards)`` / ``move.cards[0]`` ⇒
    把【赤兔】当成"被弃置的那张"（它不在弃牌堆）⇒ 还牌与摸牌都静默落空。
    """
    horse = cards_of_type(PACK, "chitu")[0]
    discarded = next(
        card_id for card_id in _ids_by_color(Color.BLACK) if card_id != horse
    )
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=XIAHOUDUN),
            SeatSpec(hero="guojia", hand=(horse, discarded)),
            SeatSpec(),
        ],
        deck=deck_excluding(PACK, horse, discarded),
    )
    engine = Engine.from_state(state, seed=7)
    engine.begin_operation(None, 1)
    engine.move_in_frame(
        None,
        state.refs((horse,)),
        to_zone=ZoneRef(Zone.EQUIP, 1),
        reason=MoveReason.PUT,
        owner=1,
        actor=1,
    )
    engine.move_in_frame(
        None,
        state.refs((discarded,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=1,
        actor=1,
    )
    assert engine.end_operation() == "stay", "清俭的手写确认把这条操作的派发挂起"

    players = [
        _MouAnswer(activate=(), option=_accept_qingjian),
        _MouAnswer(activate=()),
        _MouAnswer(),
    ]
    _advance(engine, players, _settled)

    assert discarded in state.player(1).hand, "被弃置的那张还给了原主"
    assert discarded not in state.discard
    assert horse in state.player(1).equip, "先置入装备区的那张没有被当成被弃置的牌"
    assert len(state.player(0).hand) == 1, "然后你摸一张（座位 0 = 谋夏侯惇）"
    assert any(
        q.kind == "SELECT_OPTION"
        and str(getattr(q, "skill_id", "")) == "qingjian:activate"
        for q in players[0].seen
    ), "清俭被问过一次"


def test_qingjian_does_not_fire_for_a_cross_zone_two_card_operation() -> None:
    """「仅一张」按**整条操作**算：一条跨区操作弃掉手牌 1 + 装备 1 ⇒ 整条不触发（票 04b）。

    旧读法只看首条移动的张数（跨区分组里恰好 1 张）⇒ 误判成"仅一张"并去还那张牌。
    """
    horse = cards_of_type(PACK, "chitu")[0]
    other = cards_of_type(PACK, "dawan")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=XIAHOUDUN),
            SeatSpec(hero="guojia", hand=(other,), equip=(horse,)),
            SeatSpec(),
        ],
        deck=deck_excluding(PACK, other, horse),
    )
    engine = Engine.from_state(state, seed=7)
    engine.begin_operation(None, 1)
    engine.move_in_frame(
        None,
        state.refs((other,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=1,
        actor=1,
    )
    engine.move_in_frame(
        None,
        state.refs((horse,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=1,
        actor=1,
    )
    assert engine.end_operation() is None, "一条操作失去 2 张 ⇒ 清俭不该触发、不该发问"
    assert other in state.discard and horse in state.discard


def test_qingjian_round_record_is_keyed_by_the_character_id() -> None:
    """额度按**角色 id**（武将 id）记在技能侧；轮次清空即刷新（轮边界，不按座位位段）。"""
    from sgs.skills.catalog import reset_round_skill_state
    from sgs.skills.hero_mou_gong import (
        _mark_qingjian_used,
        _qingjian_record_key,
        _qingjian_used,
    )

    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=XIAHOUDUN), SeatSpec(hero="guojia"), SeatSpec()],
        deck=deck_excluding(PACK),
    )
    key = _qingjian_record_key(state, 0, 1)
    assert key is not None
    instance = next(
        instance
        for instance in resolve_instances(state, include_suppressed=True)
        if instance.owner == 0 and instance.skill_id == MOU_QINGJIAN_ID
    )
    assert key.startswith(instance_key(instance)), "键挂在技能实例键上（技能侧）"
    assert key.endswith("#guojia"), "键按角色 id（Player.hero），不是座位号"
    assert key != _qingjian_record_key(state, 0, 0), "不同角色各一格"
    assert not _qingjian_used(state, 0, 1)
    _mark_qingjian_used(state, 0, 1)
    assert _qingjian_used(state, 0, 1), "记过之后本轮不再对同一角色发动"
    assert not _qingjian_used(state, 0, 0), "别的角色不受影响"
    reset_round_skill_state(state)
    assert not _qingjian_used(state, 0, 1), "轮次 +1 时整表清空 ⇒ 新轮第一次发动读 0"


def test_qingjian_asks_again_after_a_pass_inside_the_same_frame() -> None:
    """用户 2026-12-08 窗口报障：刚烈的链里同一帧两次弃置，**放弃**第一次后第二次必须再问。

    根因：引擎「是否发动」的答案缓存不含"这次派发的范围"（账本 L1255 的既有裁定）⇒ 同一帧
    第二次"恰好一张被弃置"复用第一次的 Pass。修法 = 清俭的确认走**手写** `ask_option`
    （缓存键带 `_DISPATCH_SCOPE`，M6 票 20）⇒ 逐次移动一问、放弃不记额度。
    """
    black = _ids_by_color(Color.BLACK)
    # 自己 2 张黑（弃 1 后 1 : 1）、来源 1 张：黑牌 ⇒ 选项 2 ⇒ 手牌数相同 ⇒ 链第二圈再弃一张。
    source, target = _own_and_source(enemy=(_ids_by_color(Color.RED)[0],), own=(black[0], black[1]))
    engine = _damage_engine(source=source, target=target)
    players = [
        _MouAnswer(activate=()),
        _MouAnswer(
            activate=(MOU_GANGLIE_ID,),
            option=_pick_option("弃置一张牌"),
            card=_pick_black_own_card,
        ),
        _MouAnswer(),
    ]
    _run_damage(engine, players)
    asks = [
        query
        for query in players[1].seen
        if query.kind == "SELECT_OPTION"
        and str(getattr(query, "skill_id", "")) == "qingjian:activate"
    ]
    assert len(asks) == 2, f"两次单张弃置各问一次（放弃不挡下一次），实得 {len(asks)} 次"
    assert not engine.state.round_use_counts, "放弃不记本轮额度"
    assert black[0] in engine.state.discard and black[1] in engine.state.discard, "牌留在弃牌堆"


def test_qingjian_returns_the_dismantled_card_without_a_second_discard() -> None:
    """用户 2026-12-09 报障：过河拆桥拆走一张【杀】，清俭把它还给原主后**不再被弃置**。

    根因在引擎：``move_in_frame`` 的重入判据把"每张牌都还在目标区"当成移动**身份**的一部分，
    而 ``MOVE_AFTER`` 的钩子本来就能把刚搬的牌再挪走（清俭"令其获得之"）。钩子一挪走，
    承载帧上的 op 重入时认不出"这次移动已经搬完" ⇒ 整条 op 重放，牌被第二次搬进弃牌堆。
    修法在唯一搬牌入口（身份只认 head + 标记消费一次 + 派发期间保存/还原），本用例钉住
    技能侧的可观测结果：那张牌只有**一次**「手牌 → 弃牌堆」的移动、最后回到原主手里。
    """
    dismantlement = cards_of_type(PACK, "dismantlement")[0]
    slash = cards_of_type(PACK, "slash")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=XIAHOUDUN, hand=(dismantlement,)),
            SeatSpec(hero="guojia", hand=(slash,)),
        ],
        deck=deck_excluding(PACK, dismantlement, slash),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=1)

    class _Player(_MouAnswer):
        def respond(self, query):
            skill = str(getattr(query, "skill_id", ""))
            if query.kind == "PLAY_PHASE":
                self.seen.append(query)
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.card_id == dismantlement:
                        return action
                for action in query.legal_actions:
                    if isinstance(action, EndPhase):
                        return action
            if skill == "qingjian:activate":
                self.seen.append(query)
                return _accept_qingjian(query)
            if query.kind == "SELECT_CARDS":
                self.seen.append(query)
                return query.legal_actions[0]
            return super().respond(query)

    players = [_Player(), _MouAnswer(activate=())]

    def _settled_after_the_confirm(e) -> bool:
        asked = any(
            query.kind == "SELECT_OPTION"
            and str(getattr(query, "skill_id", "")) == "qingjian:activate"
            for query in players[0].seen
        )
        return asked and _settled(e)

    _advance(engine, players, _settled_after_the_confirm)
    moves = [
        (
            record.from_zone.zone.value,
            record.to_zone.zone.value,
            tuple(card.card_id for card in record.cards),
        )
        for record in engine.records
        if getattr(record, "kind", None) == "delta"
        and getattr(record, "delta_type", None) == "card_move"
    ]
    discard_moves = [
        move for move in moves if move[0] == "hand" and move[1] == "discard" and move[2] == (slash,)
    ]
    assert slash in engine.state.player(1).hand, "清俭把那张【杀】还给了原主"
    assert len(discard_moves) == 1, f"那张牌只该被弃置一次，实得 {discard_moves}"

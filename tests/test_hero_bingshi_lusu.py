"""兵势篇-节包·势鲁肃：【好施】/【缔盟】（bingshi-shi-lusu 票 03）。

本文件钉的是**武将语义**（框架的 01/02/04 各有自己的单测）：

- 【好施】= 结束阶段挂**附随技能**（「借来的手牌」池）+ 目标借牌把势鲁肃手牌打空时的
  「前两次摸至三张」强制钩子；到期 = 势鲁肃的下个回合开始；
- 【缔盟】= 两次选座（含自己、两人手牌差 ≤ 3）→ 一次原子交换 → 二选一（选项 1 在
  交换后两人手牌数相等时**置灰**；选项 2 恒可选，X=0 / 不足则全弃）。

外部缝优先：候选 / 询问载荷（``disabled`` / ``option_texts``）、引擎状态、记录流；
只有 G7 的"挂起重入不重复摸"用合成 host 直接打 `_haoshi_draw_effect` 的帧内游标。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import MappingProxyType

import pytest

from sgs.data import (
    Identity,
    RuleConfig,
    SkillType,
    Suit,
    load_content_pack,
    load_heroes,
)
from sgs.engine import Engine
from sgs.effects import CarrierKind, borrowed_hand_cards
from sgs.effects.actions import _required_hand
from sgs.resolution import Frame
from sgs.skills import CATALOG, JIE_TIEQI, Hook, SkillDef
from sgs.skills import catalog as catalog_module
from sgs.skills.hero_bingshi_lusu import (
    DIMENG,
    HAOSHI,
    HAOSHI_ATTACHED,
    _dimeng_first_pool,
    _dimeng_second_pool,
    _haoshi_draw_effect,
)
from sgs.skills.move_after import MoveEvent
from sgs.state import (
    ActivateSkill,
    AttachedGrant,
    EndPhase,
    FrameKind,
    MoveReason,
    Pass,
    Phase,
    QueryKind,
    SelectCards,
    SelectOption,
    SkillSuppression,
    UseCard,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from support import (
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    run_until,
)

PACK = load_content_pack(deck_profile="standard_108")
SEED = 7

_HAOSHI_TARGET_ASK = f"{HAOSHI}:target"
_DIMENG_CHOICE_ASK = f"{DIMENG}:choice"
LIANYING = "hero.luxun.lianying"


def _cards(type_id: str, count: int) -> tuple[int, ...]:
    return tuple(cards_of_type(PACK, type_id)[:count])


REPO_ROOT = Path(__file__).resolve().parent.parent
PORTRAIT_DIR = REPO_ROOT / "pic" / "portraits" / "鲁肃" / "势鲁肃"
DESCRIPTIONS_PATH = REPO_ROOT / "tools" / "sgs_web" / "descriptions.json"


# ---------------------------------------------------------------------------
# 数据 / 文案 / 素材（票面 §3）
# ---------------------------------------------------------------------------


def test_the_hero_row_is_enabled_with_two_normal_skills() -> None:
    """势鲁肃 / 吴 / 男 / 3 体力 / 两条 NORMAL 技能；附随技**不**写进武将面。"""
    hero = load_heroes("bingshi_shi").by_id("shi_lusu")
    assert hero is not None
    assert hero.name == "势鲁肃" and hero.true_name == "鲁肃"
    assert hero.enabled is True
    assert (hero.hp_max, hero.gender.value, hero.kingdom.value) == (3, "male", "wu")
    assert [(skill.id, skill.name, skill.skill_type) for skill in hero.skills] == [
        ("haoshi", "好施", SkillType.NORMAL),
        ("dimeng", "缔盟", SkillType.NORMAL),
    ]
    assert all(skill.id != "haoshi_attached" for skill in hero.skills), (
        "附随技不是武将牌上的技能"
    )


def test_the_descriptions_cover_both_skills() -> None:
    """按钮 / 悬停文案：主技能两条 + 附随技能一条（附随技的 requirement 由服务端下发）。"""
    data = json.loads(DESCRIPTIONS_PATH.read_text(encoding="utf-8"))
    skills = data["skills"]
    for skill_id in (HAOSHI, DIMENG, HAOSHI_ATTACHED):
        assert skill_id in skills, f"descriptions.json 缺 {skill_id}"
        assert skills[skill_id].strip()
    assert "结束阶段" in skills[HAOSHI] and "出牌阶段限一次" in skills[DIMENG]


def test_the_dimeng_option_labels_are_chinese_on_both_sides() -> None:
    """【缔盟】两个选项的按钮文案：前端 `OPTION_LABELS` 与引擎 `_DIMENG_OPTION_TEXTS` 同文。"""
    from sgs.skills.hero_bingshi_lusu import _DIMENG_OPTION_TEXTS

    source = (
        REPO_ROOT / "tools" / "sgs_web" / "static" / "options.js"
    ).read_text(encoding="utf-8")
    labels = dict(re.findall(r'"([A-Za-z0-9_:]+)":\s*"([^"]+)"', source))
    for option, text in _DIMENG_OPTION_TEXTS.items():
        assert option in labels, f"前端 OPTION_LABELS 缺 {option}（按钮会回落成 id 原文）"
        assert labels[option] == text, "前端与引擎的文案必须逐字一致"
        assert re.search(r"[\u4e00-\u9fff]", text), "按钮上应是中文"


def test_the_portrait_and_voice_files_exist() -> None:
    """立绘 + 5 条技能语音（好施 3 / 缔盟 2；**阵亡缺，不接**）。"""
    portrait = PORTRAIT_DIR / "势鲁肃.jpg"
    assert portrait.is_file() and portrait.stat().st_size > 0
    for skill_name, count in (("好施", 3), ("缔盟", 2)):
        folder = PORTRAIT_DIR / "voice" / skill_name
        names = sorted(path.name for path in folder.glob("*.mp3"))
        assert names == [
            f"势鲁肃_{skill_name}_{index}.mp3" for index in range(1, count + 1)
        ]
    assert not (PORTRAIT_DIR / "voice" / "阵亡").exists(), "阵亡无素材，不接"


# ---------------------------------------------------------------------------
# 局面构造
# ---------------------------------------------------------------------------


def _two_seat_state(
    *,
    source_hand: tuple[int, ...] = (),
    target_hand: tuple[int, ...] = (),
    target_equip: tuple[int, ...] = (),
    source_hp: int = 3,
    turn_seat: int = 1,
    phase: Phase | None = Phase.DRAW,
):
    """两人局（无身份）：座位 0 = 势鲁肃、座位 1 = 目标 / 借牌者。"""
    used = (*source_hand, *target_hand, *target_equip)
    return build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="shi_lusu", hp=source_hp, hp_max=3, hand=source_hand),
            SeatSpec(hand=target_hand, equip=target_equip),
        ],
        deck=deck_excluding(PACK, *used),
        turn_seat=turn_seat,
        phase=phase,
        rule_config=RuleConfig(player_count=2, first_seat=turn_seat),
    )


def _four_seat_state(
    *,
    owner_hand: tuple[int, ...] = (),
    owner_equip: tuple[int, ...] = (),
    hands: tuple[tuple[int, ...], ...] = ((), (), ()),
    owner_hp: int = 3,
):
    """四人身份局（势鲁肃当主公，只为让引擎有先手）：座位 0 = 势鲁肃。"""
    identities = (
        Identity.LORD,
        Identity.LOYALIST,
        Identity.REBEL,
        Identity.RENEGADE,
    )
    used = (*owner_hand, *owner_equip, *(card for hand in hands for card in hand))
    seats = [
        SeatSpec(
            hero="shi_lusu",
            hp=owner_hp,
            hp_max=3,
            hand=owner_hand,
            equip=owner_equip,
            identity=identities[0],
        )
    ]
    seats += [
        SeatSpec(hand=hand, identity=identity)
        for hand, identity in zip(hands, identities[1:], strict=True)
    ]
    return build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, *used),
        turn_seat=0,
        phase=Phase.DRAW,
        rule_config=RuleConfig(player_count=4),
    )


def _grant_haoshi(
    state,
    holder: int = 1,
    *,
    source: int = 0,
    payload: int = 2,
    expires_on_turn_start_of: int | None = None,
):
    """直接写附随记录（先给来源一条 HAOSHI 实例，否则派生层不产出 B）。

    ``expires_on_turn_start_of`` 缺省 ``None``：除到期那一条用例外，测试都在**回合中途**
    直接挂记录，不能让引擎在起跑的第一条 ``TURN_START`` 就把它 sweep 掉。
    """
    if HAOSHI not in state.player(source).granted_skills:
        state.player(source).granted_skills.append(HAOSHI)
    state.attached_skills.append(
        AttachedGrant(
            holder=holder,
            skill_id=HAOSHI_ATTACHED,
            source_owner=source,
            source_skill_id=HAOSHI,
            expires_on_turn_start_of=expires_on_turn_start_of,
            granted_turn_seq=state.turn_seq,
            payload=payload,
        )
    )
    return state.attached_skills[-1]


def _grant_for(state, holder: int = 1):
    return next(grant for grant in state.attached_skills if grant.holder == holder)


def _minimal(query):
    """最小合法应答：先 Pass / 结束阶段，否则取第一个候选。"""
    if query.kind == QueryKind.PLAY_PHASE:
        return next(a for a in query.legal_actions if isinstance(a, EndPhase))
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    return query.legal_actions[0]


def _drive(engine, players, stop, *, limit: int = 4000):
    for _ in range(limit):
        if stop(engine):
            return engine
        if engine.finished:
            raise AssertionError("对局提前结束（构造局面失效）")
        query = engine.pending
        if query is None:
            engine._step()
            continue
        engine.submit(players[query.actor].respond(query))
    raise AssertionError("推进上限内没有到达停止条件")


class _HaoshiDriver(PassPlayer):
    """其余按 PassPlayer；被问【好施】时发动并选 ``target``。"""

    def __init__(self, *, target: int = 1, activate: bool = True):
        self.target = target
        self.activate = activate
        self.asks: list = []

    def respond(self, query):
        if query.kind == QueryKind.SKILL_ACTIVATION and str(
            getattr(query, "skill_id", "")
        ) == HAOSHI:
            self.asks.append(query)
            if self.activate:
                return next(
                    a
                    for a in query.legal_actions
                    if getattr(a, "skill_id", None) == HAOSHI
                )
            return next(a for a in query.legal_actions if isinstance(a, Pass))
        if (
            query.kind == QueryKind.SELECT_OPTION
            and str(getattr(query, "skill_id", "")) == _HAOSHI_TARGET_ASK
        ):
            return next(
                a
                for a in query.legal_actions
                if isinstance(a, SelectOption) and a.choice == f"seat:{self.target}"
            )
        return super().respond(query)


def _run_finish_ask(engine, *, target: int = 1, activate: bool = True):
    """直接跑一次结束阶段派发（状态已停在 FINISH；复用阶段体帧的重入语义）。"""
    driver = _HaoshiDriver(target=target, activate=activate)
    seen: list = []
    for _ in range(20):
        control = engine._phase_finish()
        if control != "stay":
            return seen
        query = engine.pending
        seen.append(query)
        engine.submit(driver.respond(query))
    raise AssertionError("结束阶段派发没有收口")


# ---------------------------------------------------------------------------
# 【好施】
# ---------------------------------------------------------------------------


def test_haoshi_attaches_and_expires_on_source_next_turn_start() -> None:
    """结束阶段挂附随记录；**势鲁肃的下个回合开始**时 sweep 清掉（票面 §1 / G11）。"""
    state = _two_seat_state(source_hand=_cards("slash", 1), turn_seat=0)
    state.player(0).granted_skills.append(HAOSHI)
    engine = Engine.from_state(state, seed=SEED)
    source = _HaoshiDriver(target=1)

    _drive(
        engine,
        [source, PassPlayer()],
        lambda e: bool(state.attached_skills),
    )
    grant = _grant_for(state, 1)
    assert (grant.holder, grant.source_owner, grant.skill_id) == (
        1,
        0,
        HAOSHI_ATTACHED,
    )
    assert grant.expires_on_turn_start_of == 0
    assert grant.payload == 2, "每次发动刷新两次机会"

    _drive(
        engine,
        [source, PassPlayer()],
        lambda e: e.state.turn_seq >= 3,
    )
    assert state.turn_seq >= 3
    assert not state.attached_skills, "势鲁肃的下个回合开始 ⇒ 附随记录被清"


def test_haoshi_target_can_use_and_play_the_source_hand_as_if_hand_cards() -> None:
    """借来的手牌：出牌阶段能用、响应窗口能打出（两个候选面走同一条读口）。"""
    slash = _cards("slash", 1)[0]
    state = _two_seat_state(source_hand=(slash,), turn_seat=1)
    _grant_haoshi(state)
    engine = Engine.from_state(state, seed=SEED)
    players = [PassPlayer(), PassPlayer()]

    _drive(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and e.pending.actor == 1,
    )
    query = engine.pending
    action = next(
        a
        for a in query.legal_actions
        if isinstance(a, UseCard) and a.card.card_id == slash
    )
    engine.submit(action)
    _drive(
        engine,
        players,
        lambda e: e.pending is None and slash not in e.state.player(0).hand,
    )

    assert slash not in state.player(0).hand, "用掉时从**来源**手牌离场"
    assert slash not in state.player(1).hand, "借来的牌不进持有者的手牌"

    # 「打出」候选面：同一条 `borrowed_hand_cards` 读口，把来源的【闪】送进响应窗口。
    dodge = _cards("dodge", 1)[0]
    play_state = _two_seat_state(source_hand=(dodge,), turn_seat=1)
    _grant_haoshi(play_state)
    assert dodge in [
        card.card_id for card in _required_hand(play_state, 1, "dodge")
    ], "【闪】响应窗口从借来的手牌取牌"


def _settle_until(engine, players, predicate, *, limit: int = 800) -> None:
    for _ in range(limit):
        if predicate():
            return
        if engine.finished:
            raise AssertionError("对局提前结束")
        if engine.pending is None:
            engine._step()
        else:
            engine.submit(_minimal(engine.pending))
    raise AssertionError("结算没有到达目标状态")


def _submit_borrowed_use(engine, card_id: int) -> None:
    query = engine.pending
    assert (
        query is not None
        and query.kind == QueryKind.PLAY_PHASE
        and query.actor == 1
    ), "没停在借牌者的出牌阶段"
    engine.submit(
        next(
            a
            for a in query.legal_actions
            if isinstance(a, UseCard) and a.card.card_id == card_id
        )
    )


def test_haoshi_draws_to_three_only_twice_per_activation() -> None:
    """前两次因此失去最后一张手牌 ⇒ 摸到 3；第三次不再摸（payload 逐次减到 0）。"""
    tricks = _cards("ex_nihilo", 3)
    if len(tricks) < 3:  # pragma: no cover - standard_108 恒有三张
        pytest.skip("standard 牌堆里没有三张【无中生有】")
    first, second, third = tricks
    state = _two_seat_state(source_hand=(first,), turn_seat=1)
    grant = _grant_haoshi(state)
    engine = Engine.from_state(state, seed=SEED)
    players = [PassPlayer(), PassPlayer()]

    _drive(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and e.pending.actor == 1,
    )
    _submit_borrowed_use(engine, first)
    _settle_until(
        engine,
        players,
        lambda: grant.payload == 1 and len(state.player(0).hand) == 3,
    )
    assert len(state.player(0).hand) == 3, "第一次：摸到三张"
    how_announced = [
        item for item in engine.skill_activations if item.skill_id == HAOSHI
    ]
    assert len(how_announced) == 1 and how_announced[0].ink, (
        "摸到三张后公告一次「好施」（墨字 + 语音）"
    )

    # 第二次：把来源手牌压回一张，再用掉它。
    state.discard.extend(state.player(0).hand)
    state.player(0).hand.clear()
    _put_in_hand(state, 0, second)
    _drive(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and e.pending.actor == 1,
    )
    _submit_borrowed_use(engine, second)
    _settle_until(
        engine,
        players,
        lambda: grant.payload == 0 and len(state.player(0).hand) == 3,
    )
    assert len(state.player(0).hand) == 3, "第二次：仍然摸到三张"

    # 第三次：payload = 0 ⇒ 摸至三张那一段不出现，手牌保持为空。
    state.deck.extend(state.player(0).hand)
    state.player(0).hand.clear()
    _put_in_hand(state, 0, third)
    _drive(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and e.pending.actor == 1,
    )
    _submit_borrowed_use(engine, third)
    _settle_until(
        engine,
        players,
        lambda: grant.payload == 0 and not state.player(0).hand,
    )
    assert not state.player(0).hand, "第三次不再摸（次数已经用完）"
    assert len(
        [item for item in engine.skill_activations if item.skill_id == HAOSHI]
    ) == 2, "第三次没有摸牌 ⇒ 不演出（只有前两次各一条）"


def _put_in_hand(state, seat: int, card_id: int) -> None:
    """测试构造：把牌从牌堆 / 弃牌堆挪进手牌（不经过摸牌事件，避免额外触发『获得牌后』）。"""
    for zone in (state.deck, state.discard):
        if card_id in zone:
            zone.remove(card_id)
    state.player(seat).hand.append(card_id)


def test_haoshi_other_causes_of_emptying_the_source_hand_do_not_trigger() -> None:
    """势鲁肃**自己**用掉最后一张手牌 ⇒ 不算「因此」，次数与牌数都不动。"""
    slash = _cards("slash", 1)[0]
    state = _two_seat_state(source_hand=(slash,), turn_seat=0)
    grant = _grant_haoshi(state)
    engine = Engine.from_state(state, seed=SEED)
    players = [PassPlayer(), PassPlayer()]

    _drive(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and e.pending.actor == 0,
    )
    # 构造「最后一张手牌」：摸牌阶段摸到的两张先放进弃牌堆，只留那张【杀】。
    for card_id in list(state.player(0).hand):
        if card_id != slash:
            state.player(0).hand.remove(card_id)
            state.discard.append(card_id)
    engine.submit(
        next(
            a
            for a in engine.pending.legal_actions
            if isinstance(a, UseCard) and a.card.card_id == slash
        )
    )
    _settle_until(
        engine,
        players,
        lambda: not state.player(0).hand and engine.pending is not None,
    )

    assert not state.player(0).hand
    assert grant.payload == 2, "不是附随技能的持有者使用 ⇒ 不消耗次数"
    assert state.attached_skills, "附随记录仍在"


def test_haoshi_reactivation_refreshes_two_chances() -> None:
    """同一目标再次发动 ⇒ 01 的刷新把 payload 归零，本技能再写回 2。"""
    state = _two_seat_state(source_hand=_cards("slash", 2), turn_seat=0)
    state.player(0).granted_skills.append(HAOSHI)
    engine = Engine.from_state(state, seed=SEED)

    _run_finish_ask(engine, target=1)
    grant = _grant_for(state, 1)
    assert grant.payload == 2
    grant.payload = 1  # 假设第一次已经用掉一次

    engine._turn_data.pop("phase_finish", None)
    _run_finish_ask(engine, target=1)
    assert _grant_for(state, 1).payload == 2, "每次发动刷新两次"


def test_haoshi_not_offered_without_other_alive() -> None:
    """没有其他存活角色 ⇒ 候选不产出（G1）。"""
    state = _two_seat_state(source_hand=_cards("slash", 1), turn_seat=0)
    state.player(1).alive = False
    state.player(0).granted_skills.append(HAOSHI)
    engine = Engine.from_state(state, seed=SEED)

    seen = _run_finish_ask(engine, activate=True)

    assert not state.attached_skills
    assert not any(
        query.kind == QueryKind.SKILL_ACTIVATION
        and getattr(query, "skill_id", None) == HAOSHI
        for query in seen
    ), "没有其他存活角色时连『是否发动』都不问"


def test_haoshi_may_target_with_empty_source_hand() -> None:
    """势鲁肃手牌为空仍可发动（G2）：附随技能照给，只是池子为空。"""
    state = _two_seat_state(source_hand=(), turn_seat=0)
    state.player(0).granted_skills.append(HAOSHI)
    engine = Engine.from_state(state, seed=SEED)

    _run_finish_ask(engine, target=1)

    assert _grant_for(state, 1).payload == 2
    assert borrowed_hand_cards(state, 1) == (), "来源手牌空 ⇒ 池子空"


def test_haoshi_attached_pool_follows_source_state() -> None:
    """**源头**失效 / 失去 / 来源阵亡 / 到期 ⇒ 池子空（01/02 的通道，本技能只消费）。

    持有者自己的座位级「非锁定技失效」不在其列：附随技能是**来源技能的效果**，不是持有者
    拥有的技能，只随源头存亡（用户 2026-12-19 裁定，shan-caiwenji 票 02 §0）。
    """
    slash = _cards("slash", 1)[0]
    state = _two_seat_state(source_hand=(slash,), turn_seat=1)
    _grant_haoshi(state)
    engine = Engine.from_state(state, seed=SEED)

    assert borrowed_hand_cards(state, 1) == (slash,)

    state.player(1).suppressed_skills.append(
        SkillSuppression(skill_id="test.haoshi.suppressor")
    )
    assert borrowed_hand_cards(state, 1) == (slash,), (
        "持有者的座位级失效不命中附随技能 ⇒ 池子照旧"
    )
    state.player(1).suppressed_skills.clear()

    state.player(0).suppressed_skills.append(
        SkillSuppression(skill_id="test.haoshi.suppressor")
    )
    assert borrowed_hand_cards(state, 1) == (), "源头好施失效 ⇒ 附随同步无效、池空"
    state.player(0).suppressed_skills.clear()

    state.player(0).lost_skills.append(HAOSHI)
    assert borrowed_hand_cards(state, 1) == (), "来源失去好施 ⇒ 附随失去"
    state.player(0).lost_skills.clear()

    state.player(0).alive = False
    assert borrowed_hand_cards(state, 1) == (), "来源阵亡"
    state.player(0).alive = True

    assert engine.detach_skill(1, HAOSHI_ATTACHED), "提前移除记录"
    assert borrowed_hand_cards(state, 1) == (), "记录被清（到期 / detach）"

    _grant_haoshi(state, expires_on_turn_start_of=0)
    state.turn_seq = 1
    state.turn_seat = 0
    engine._sweep_attached_skills()
    assert borrowed_hand_cards(state, 1) == ()


class _TieqiDriver(PassPlayer):
    """座位 0 的脚本：出牌阶段对座位 1 用那张【杀】，被问【铁骑】时发动；其余最小应答。"""

    def __init__(self, slash: int) -> None:
        self.slash = slash

    def respond(self, query):
        if query.kind == QueryKind.PLAY_PHASE:
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.card_id == self.slash:
                    return action
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == JIE_TIEQI:
            return next(
                action
                for action in query.legal_actions
                if isinstance(action, ActivateSkill) and action.skill_id == JIE_TIEQI
            )
        return super().respond(query)


def test_jie_tieqi_does_not_invalidate_the_borrowed_hand() -> None:
    """界马超【铁骑】落下的座位级「非锁定技失效」**够不着**附随好施（shan-caiwenji 票 02 §0）。

    真载体、真路径：座位 0 = 界马超（手里一张【杀】）、座位 1 = 曹操（借牌者）、
    座位 2 = 势鲁肃（【好施】的来源）；座位 3 只是陪跑（身份局最小 4 座）。牌堆第 3 张是
    红色判定牌（摸牌阶段取走前两张、判定取到它），故【铁骑】的「失效 → 判定 → 目标决定
    弃牌」整段走完；座位 1 不弃牌、也没有【闪】，照常掉 1 点体力。停止条件 = 这次【杀】
    结算完且目标真的掉了血。

    **判据**：失效记录落在座位 1 身上之后，``borrowed_hand_cards(1)`` 照旧非空——附随技能
    不是曹操拥有的技能，只随源头（座位 2 的【好施】）存亡。改回旧口径（座位级失效也挡
    ``DERIVED``）这一条立刻变红。
    """
    slash = _cards("slash", 1)[0]
    borrow = _cards("slash", 2)[1]
    judge_card = next(
        card_id
        for card_id, card in enumerate(PACK.deck.cards)
        if card.type == "peach" and card.suit == Suit.HEART.value
    )
    fillers = [
        card_id
        for card_id in range(len(PACK.deck.cards))
        if card_id not in (slash, borrow, judge_card)
    ]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="jie_machao", hand=(slash,), identity=Identity.LORD),
            SeatSpec(identity=Identity.LOYALIST),
            SeatSpec(
                hero="shi_lusu",
                hp=3,
                hp_max=3,
                hand=(borrow,),
                identity=Identity.REBEL,
            ),
            SeatSpec(identity=Identity.RENEGADE),
        ],
        deck=(fillers[0], fillers[1], judge_card, *fillers[2:]),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4, first_seat=0),
    )
    _grant_haoshi(state, holder=1, source=2)
    assert borrowed_hand_cards(state, 1) == (borrow,), "前提：好施的池子本来开口"

    engine = Engine.from_state(state, seed=SEED)
    run_until(
        engine,
        [_TieqiDriver(slash), PassPlayer(), PassPlayer(), PassPlayer()],
        lambda host: not host.stack and host.state.player(1).hp == 3,
    )

    assert [record.skill_id for record in state.player(1).suppressed_skills] == [
        JIE_TIEQI
    ], "前提：铁骑的座位级失效记录真的落在曹操身上"
    assert borrowed_hand_cards(state, 1) == (borrow,), (
        "持有者的座位级失效不命中附随技能 ⇒ 借来的手牌仍可点"
    )


def test_haoshi_reentry_does_not_draw_twice() -> None:
    """G7：摸牌挂起后重入同一事件 ⇒ 游标先落位，不重复减次数 / 不重复摸。"""
    slash = _cards("slash", 1)[0]
    state = _two_seat_state(source_hand=(), turn_seat=1)
    grant = _grant_haoshi(state)
    event = MoveEvent(
        cards=(state.card(slash),),
        from_zone=ZoneRef(Zone.HAND, 0),
        to_zone=ZoneRef(Zone.PROCESSING),
        reason=MoveReason.USE,
        owner=0,
        after_holder=None,
        actor=1,
    )
    frame = Frame(
        kind=FrameKind.RESOLVE,
        data={
            "hook_owner": 1,
            "skill_source_owner": 0,
            "source": 1,
            "move_event": event,
            "running_skill": HAOSHI_ATTACHED,
        },
    )

    class _Host:
        def __init__(self):
            self.state = state
            self.draws: list[tuple[int, int]] = []
            self.announced: list[tuple[int, str, tuple[int, ...]]] = []

        def draw_for_hand(self, frame, seat, count):
            del frame
            self.draws.append((seat, count))
            return "stay"

        def announce_skill(self, seat, skill_id, targets=()):
            self.announced.append((int(seat), str(skill_id), tuple(targets)))

    host = _Host()
    assert _haoshi_draw_effect(host, frame, None) == "stay"
    assert host.draws == [(0, 3)]
    assert grant.payload == 1, "次数先减、再摸（重入不重复减）"

    assert host.announced == [], "摸牌挂起期间还没到「摸牌后」，不演出"

    assert _haoshi_draw_effect(host, frame, None) is None
    assert host.draws == [(0, 3)], "同一事件重入不重复摸"
    assert host.announced == [(0, HAOSHI, (1,))], "续跑收口后补一次「摸牌后」的演出"


def test_haoshi_two_card_use_counts_once() -> None:
    """G5：丈八蛇矛把**两张**借来的牌一次用掉 ⇒ 一次失去事件、一次减次数、一次摸到 3。"""
    cards = _cards("slash", 2)
    spear = _cards("serpent_spear", 1)[0]
    state = _two_seat_state(
        source_hand=cards, target_equip=(spear,), turn_seat=1
    )
    grant = _grant_haoshi(state)
    engine = Engine.from_state(state, seed=SEED)
    players = [PassPlayer(), PassPlayer()]

    _drive(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and e.pending.actor == 1,
    )
    query = engine.pending
    steps = query.transform_preactivations.get("equip.serpent_spear")
    assert steps, "丈八蛇矛的转化清单下发（借来的两张牌可当来源）"
    target = str(steps[1].pool[0].options[0]).removeprefix("seat:")
    engine.submit(
        ActivateSkill(
            skill_id="equip.serpent_spear",
            picks=(cards[0], cards[1]),
            choices=(f"seat:{target}",),
            answers_seq=query.seq,
        )
    )
    _settle_until(
        engine,
        players,
        lambda: grant.payload == 1 and len(state.player(0).hand) == 3,
    )

    assert not state.player(0).hand or len(state.player(0).hand) == 3
    assert grant.payload == 1, "一次操作只算一次（不是两张各一次）"


# ---------------------------------------------------------------------------
# 【缔盟】
# ---------------------------------------------------------------------------


def _submit_dimeng(engine, first: int, second: int) -> None:
    query = engine.pending
    engine.submit(
        ActivateSkill(
            skill_id=DIMENG,
            picks=(),
            choices=(f"seat:{first}", f"seat:{second}"),
            answers_seq=query.seq,
        )
    )


def _drive_to_choice(engine, players):
    """提交缔盟后一路推进到「选择一项」；返回 `(query, 之前的询问序列)`。"""
    seen: list = []
    for _ in range(1600):
        if engine.finished:
            raise AssertionError("对局提前结束")
        query = engine.pending
        if query is None:
            engine._step()
            continue
        seen.append(query)
        if (
            query.kind == QueryKind.SELECT_OPTION
            and getattr(query, "skill_id", None) == _DIMENG_CHOICE_ASK
        ):
            return query, seen
        if query.kind == QueryKind.SKILL_ACTIVATION:
            engine.submit(next(a for a in query.legal_actions if isinstance(a, Pass)))
        elif query.kind == QueryKind.SELECT_OPTION:
            engine.submit(
                next(a for a in query.legal_actions if isinstance(a, SelectOption))
            )
        elif query.kind == QueryKind.SELECT_CARDS:
            engine.submit(
                next(a for a in query.legal_actions if isinstance(a, SelectCards))
            )
        else:
            engine.submit(_minimal(query))
    raise AssertionError("没有推进到【缔盟】的选项询问")


def _dimeng_world(*, owner_hand=(), hands=((), (), ()), owner_hp=3, owner_equip=()):
    state = _four_seat_state(
        owner_hand=owner_hand,
        owner_equip=owner_equip,
        hands=hands,
        owner_hp=owner_hp,
    )
    state.player(0).granted_skills.append(DIMENG)
    engine = Engine.from_state(state, seed=SEED)
    players = [PassPlayer() for _ in state.players]
    _drive(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and e.pending.actor == 0,
    )
    return state, engine, players


def _hand(*card_ids: int) -> tuple[int, ...]:
    return tuple(card_ids)


def _set_hand(state, seat: int, card_ids: tuple[int, ...]) -> None:
    """测试构造：把某座位的手牌设成指定几张（多出来的进弃牌堆、缺的从牌堆拿）。

    走完整回合到出牌阶段时，势鲁肃的摸牌阶段已经摸过两张；要让「X = 已损失体力值 /
    手牌差」这类用例的数字可控，就在到达出牌阶段之后重设一次手牌。
    """
    wanted = set(card_ids)
    for card_id in card_ids:
        for zone in (state.deck, state.discard):
            if card_id in zone:
                zone.remove(card_id)
    for card_id in list(state.player(seat).hand):
        if card_id not in wanted:
            state.player(seat).hand.remove(card_id)
            state.discard.append(card_id)
    state.player(seat).hand = list(card_ids)


def test_dimeng_not_offered_without_a_legal_pair() -> None:
    """活人 ≥ 2、但任意两人的手牌差都 > 3 ⇒ 候选不产出（G1 / [S4]）。"""
    slashes = _cards("slash", 20)
    state, engine, players = _dimeng_world(
        hands=(
            _hand(*slashes[:6]),
            _hand(*_cards("dodge", 10)),
            _hand(*slashes[6:20]),
        ),
    )
    _set_hand(state, 0, ())
    # 座位 0 = 0、1 = 6、2 = 10、3 = 14：任意一对的差都 > 3。
    assert [len(p.hand) for p in state.players] == [0, 6, 10, 14]
    preactivations = getattr(engine.pending, "preactivations", {}) or {}
    assert DIMENG not in preactivations
    assert not any(
        getattr(a, "skill_id", None) == DIMENG for a in engine.pending.legal_actions
    )


def test_dimeng_second_pool_excludes_first_and_respects_gap() -> None:
    """第二名的池 = 排除第一名 ∧ 与第一名的手牌差 ≤ 3；第一名池 = 有合法搭档。"""
    state = _four_seat_state(
        owner_hand=(),
        hands=(
            _hand(*_cards("slash", 1)),
            _hand(*_cards("dodge", 5)),
            (),
        ),
    )
    # 座位 1 = 1 张、座位 2 = 5 张、座位 3 = 0 张：1↔2 差 4（非法）、1↔3 差 1（合法）、
    # 2↔3 差 5（非法）。
    frame = Frame(kind=FrameKind.RESOLVE, data={"preactivation_answers": {"first": (1,)}})

    second = _dimeng_second_pool(state, frame, 0, ())
    assert 1 not in second, "不能与第一名相同"
    assert 2 not in second, "座位 2 与座位 1 差 4 ⇒ 不进池"
    assert {0, 3} <= set(second), "座位 0 / 3 与座位 1 的差 ≤ 3 ⇒ 进池"

    first = _dimeng_first_pool(state, None, 0, ())
    assert 2 not in first, "座位 2 没有合法搭档（对 1 / 3 都 > 3）"
    assert {1, 3} <= set(first)


def test_dimeng_includes_self_as_one_of_the_two() -> None:
    """「两名角色」**含自己**（用户 §4.3.1）：座位 0 与座位 1 可以成对。"""
    state, engine, players = _dimeng_world(
        hands=(_cards("peach", 3), (), ()),
    )
    _set_hand(state, 0, _cards("slash", 2))
    _submit_dimeng(engine, 0, 1)
    query, _seen = _drive_to_choice(engine, players)

    assert query.kind == QueryKind.SELECT_OPTION
    swaps = [
        r for r in engine.records if getattr(r, "delta_type", "") == "hand_swap"
    ]
    assert len(swaps) == 1
    assert 0 in (swaps[0].a, swaps[0].b), "交换的一方是势鲁肃自己"


def test_dimeng_option_one_is_greyed_when_counts_are_equal() -> None:
    """交换后两人手牌数相同 ⇒ 选项 1 置灰、选项 2 仍可点（用户 §4.2.1 / §4.3.4）。"""
    state, engine, players = _dimeng_world(
        hands=(
            _cards("peach", 1),
            _cards("dodge", 1),
            (),
        ),
    )
    _set_hand(state, 0, _cards("slash", 1))
    _submit_dimeng(engine, 1, 2)
    query, _seen = _drive_to_choice(engine, players)

    assert query.options == ("dimeng:draw", "dimeng:discard")
    assert query.disabled == ("dimeng:draw",), "较少者不存在 ⇒ 选项 1 置灰"
    assert query.option_texts == {
        "dimeng:draw": "摸 X 张牌（X 为已损失体力值）",
        "dimeng:discard": "弃置 X 张牌（不足则全弃）",
    }
    assert {
        a.choice for a in query.legal_actions if isinstance(a, SelectOption)
    } == {"dimeng:discard"}, "置灰项不进候选，选项 2 恒可选"


def test_dimeng_option_two_always_legal_at_zero_and_short() -> None:
    """X = 0 时选项 2 恒可选：不铺选牌面、不弃牌（「不足则全弃」的全弃分支）。"""
    state, engine, players = _dimeng_world(
        hands=(
            _cards("slash", 1),
            _cards("dodge", 2),
            (),
        ),
    )
    _set_hand(state, 0, ())
    _submit_dimeng(engine, 1, 2)
    query, _seen = _drive_to_choice(engine, players)
    assert query.disabled == (), "两人手牌数不同 ⇒ 选项 1 仍可选"
    assert "dimeng:discard" in {
        a.choice for a in query.legal_actions if isinstance(a, SelectOption)
    }
    engine.submit(
        next(
            a
            for a in query.legal_actions
            if getattr(a, "choice", None) == "dimeng:discard"
        )
    )
    assert tuple(state.player(0).hand) == () and tuple(state.player(0).equip) == ()


def test_dimeng_option_two_discards_hand_and_equipment() -> None:
    """X > 可弃张数 ⇒ **全弃**（手牌 + 装备区），不铺选牌面；恰好等于也全弃。"""
    hand_card = _cards("slash", 1)[0]
    equip = _cards("eight_diagrams", 1)[0]
    state, engine, players = _dimeng_world(
        owner_equip=(equip,),
        hands=(
            _cards("peach", 1),
            _cards("dodge", 2),
            (),
        ),
        owner_hp=1,  # X = 2
    )
    _set_hand(state, 0, (hand_card,))
    _submit_dimeng(engine, 1, 2)
    query, _seen = _drive_to_choice(engine, players)
    assert query.disabled == ()
    engine.submit(
        next(
            a
            for a in query.legal_actions
            if getattr(a, "choice", None) == "dimeng:discard"
        )
    )
    _settle_until(
        engine,
        players,
        lambda: not state.processing
        and not state.player(0).hand
        and not state.player(0).equip,
    )
    assert hand_card in state.discard and equip in state.discard
    events = [
        item
        for item in engine.skill_activations
        if item.skill_id == DIMENG and item.ink
    ]
    assert len(events) == 1, "执行选项 2 时公告一次「缔盟」"
    assert events[0].seat == 0 and events[0].targets == ()


def test_dimeng_option_one_draws_lost_hp_after_swap() -> None:
    """选项 1 的目标 = **交换后**手牌较少的那一个；摸 X = 势鲁肃已损失的体力值。"""
    hand_one = _cards("peach", 1)[0]
    hand_three = _cards("dodge", 3)
    state, engine, players = _dimeng_world(
        hands=(
            (hand_one,),
            hand_three,
            (),
        ),
        owner_hp=1,  # X = 2
    )
    _set_hand(state, 0, ())
    _submit_dimeng(engine, 1, 2)
    query, _seen = _drive_to_choice(engine, players)
    engine.submit(
        next(
            a
            for a in query.legal_actions
            if getattr(a, "choice", None) == "dimeng:draw"
        )
    )
    _settle_until(engine, players, lambda: len(state.player(2).hand) == 3)
    # 交换后：座位 1 拿到 3 张、座位 2 拿到 1 张 ⇒ 较少者 = 座位 2，摸 2。
    assert tuple(state.player(1).hand) == hand_three
    assert len(state.player(2).hand) == 1 + 2
    events = [
        item
        for item in engine.skill_activations
        if item.skill_id == DIMENG and item.ink
    ]
    assert len(events) == 1, "执行选项 1 时公告一次「缔盟」"
    assert events[0].seat == 0 and events[0].targets == (2,)


def test_dimeng_swap_is_one_atomic_event_and_triggers_fire() -> None:
    """交换 = 一条 `hand_swap`、零 `card_move`；「失去牌后」在双方手牌都空时派发。"""
    swapped = _cards("slash", 2)
    state, engine, players = _dimeng_world(
        hands=(
            swapped,
            _cards("peach", 1),
            (),
        ),
    )
    _set_hand(state, 0, ())
    state.player(1).granted_skills.append(LIANYING)  # 失去最后一张手牌 ⇒ 会问
    _submit_dimeng(engine, 1, 2)
    _query, seen = _drive_to_choice(engine, players)

    swaps = [
        r for r in engine.records if getattr(r, "delta_type", "") == "hand_swap"
    ]
    assert len(swaps) == 1, "交换只留一条摘要"
    assert not any(
        getattr(r, "delta_type", "") == "card_move"
        and any(int(card.card_id) in swapped for card in getattr(r, "cards", ()))
        for r in engine.records
    ), "交换的四步静默、不落 card_move"
    assert any(
        r.kind == "timing" and r.timing is Timing.MOVE_AFTER for r in engine.records
    )
    assert any(
        query.kind == QueryKind.SKILL_ACTIVATION
        and getattr(query, "skill_id", None) == LIANYING
        for query in seen
    ), "扣置段（双方手牌都空）触发「失去最后一张手牌」"


def test_dimeng_death_mid_settlement_is_segment_by_segment(monkeypatch) -> None:
    """交换的扣置段里一人阵亡 ⇒ 已搬的牌不退回、选项仍问**势鲁肃**（G11 / ADR-031）。"""
    state, engine, players = _dimeng_world(
        hands=(
            _cards("slash", 1),
            _cards("peach", 1),
            (),
        ),
    )
    _set_hand(state, 0, ())

    # 合成一个**强制、不问**的 ``MOVE_AFTER`` 探针：扣置段（第一段）结算时把座位 1 置死。
    # 不能用【连营】一类会提问的钩子——那会把交换挂起，重入时 `exchange_hands` 的入口
    # 校验会拒绝死者（框架票 04 的输入契约；本测试只钉本技能的段行为）。
    probe_id = "test.dimeng.death_probe"
    killed: list[int] = []

    def kill(host, frame):
        del frame
        if not killed:
            killed.append(1)
            host.state.player(1).alive = False
        return None

    probe = SkillDef(
        skill_id=probe_id,
        locked=False,
        carrier=CarrierKind.HERO,
        hooks=(Hook(Timing.MOVE_AFTER, handler=kill, forced=True),),
    )
    monkeypatch.setattr(
        catalog_module,
        "CATALOG",
        MappingProxyType({**CATALOG, probe_id: probe}),
    )
    state.player(1).granted_skills.append(probe_id)

    _submit_dimeng(engine, 1, 2)
    query, _seen = _drive_to_choice(engine, players)

    assert killed == [1], "扣置段确实把座位 1 置死了"
    assert query is not None, "交换完成后仍要问势鲁肃选项（不向死者发问）"
    assert query.actor == 0
    # 已搬的牌不退回：座位 2 拿到座位 1 的牌；座位 1 的获得段被死者闸挡下（牌留在处理区）。
    assert len(state.player(1).hand) == 0
    assert len(state.player(2).hand) == 1
    assert any(
        r.kind == "delta" and getattr(r, "delta_type", "") == "hand_swap"
        for r in engine.records
    )

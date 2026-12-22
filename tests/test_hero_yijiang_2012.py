"""一将成名-2012·钟会：【权计】/【自立】/ ☆【排异】（yijiang-2012-zhonghui 票 01）。

票面 = ``.scratch/yijiang-2012-zhonghui/issues/01-zhonghui.md``（用户 2026-12-06 一次签）。
牌面权威 = 用户资产 ``技能.txt`` 逐字：

    权计　当你受到1点伤害后，你可以摸一张牌并将一张手牌置于你的武将牌上，称为“权”
          （你的手牌上限增加“权”的数量）。
    自立　觉醒技，准备阶段，若“权”的数量不小于3，你选择一项：1.回复1点体力；2.摸两张牌。
          若如此做，你减1点体力上限，获得技能“排异”。
    ☆ 排异　出牌阶段限一次，你可以移去一张“权”，令一名角色摸两张牌，然后若该角色的手牌数
            大于你，你对其造成1点伤害。

五条判据（票面 §1–§3，全部走**外部缝**——询问、记录流、座位上的状态）：

1. 【权计】的"摸一张"在**清单的牌池之前**（``SkillFlow.prelude``）：拒绝发动 = 零摸牌，
   接受之后清单铺得出刚摸的那张（两段式询问）；
2. 「1 点」⇒ **逐点**：一次受 2 点 = 两次完整发动；
3. 【权计】的手牌上限 = 手牌上限修正链上的**持续加式**，加数 = 本技能区的张数；
4. 【自立】是**觉醒技**（不问"是否发动"）⇒ 选项 → 减 1 上限 → 授予 ☆【排异】；
   上限减到 0 ⇒ 直接死亡、不授予（账本 L1449 / 票 04 的"减死即收尾"）；
5. 【排异】的代价 = 武将牌上的「权」→ **弃牌堆**（``MoveReason.PUT``），由**玩家自选**哪一张
   （heroPick 面）；"然后若该角色的手牌数大于你"在**摸完两张之后现算**。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from sgs.data import (
    Color,
    Gender,
    Identity,
    Kingdom,
    RuleConfig,
    SkillType,
    color_of_suit,
    hero_skill_ids,
    load_content_pack,
    load_heroes,
)
from sgs.effects import hand_limit
from sgs.engine import Engine
from sgs.skills import CATALOG, hero_card_zone_key
from sgs.skills.hero_yijiang_2012 import (
    XUNYOU,
    ZHIYU,
    ZILI_DRAW,
    ZILI_OPTIONS,
    ZILI_RECOVER,
    ZHONGHUI_PAIYI,
    ZHONGHUI_QUANJI,
    ZHONGHUI_ZILI,
    quanji_count,
    quanji_zone_key,
)
from sgs.skills.qice import XUNYOU_QICE
from sgs.state import (
    ActivateSkill,
    EndPhase,
    FrameKind,
    HeroCardZone,
    Pass,
    Phase,
    QueryKind,
    SelectCards,
    SelectOption,
    Zone,
)
from sgs.timing import Timing

from support import PassPlayer, SeatSpec, build_state, cards_of_type, deck_excluding, run_turns, run_until

REPO_ROOT = Path(__file__).resolve().parent.parent
DESCRIPTIONS_PATH = REPO_ROOT / "tools" / "sgs_web" / "descriptions.json"
PORTRAIT_DIR = REPO_ROOT / "pic" / "portraits" / "荀攸" / "荀攸"

PACK = load_content_pack(deck_profile="standard_108")
"""108 档内容包（既有单测的同一份；牌 id 一律按牌名查）。"""

HERO = "zhong_hui"
"""钟会的武将 id（``files/heroes.yijiang_2012.json``）。"""

ZONE = quanji_zone_key(0, ZHONGHUI_QUANJI)
"""座位 0 的「权」区键（（座位, 技能实例）的规范文本）。"""


# ---------------------------------------------------------------------------
# 夹具：局面 / 驱动 / 询问定位
# ---------------------------------------------------------------------------


class Scripted:
    """先跑 ``handler``，返回 ``None`` 时退到最小应答；记下每一次询问。"""

    def __init__(self, handler=None) -> None:
        self._handler = handler
        self._fallback = PassPlayer()
        self.queries: list[Any] = []

    def respond(self, query):
        self.queries.append(query)
        if self._handler is not None:
            action = self._handler(query)
            if action is not None:
                return action
        return self._fallback.respond(query)


def _find(query, predicate):
    for action in query.legal_actions:
        if predicate(action):
            return action
    return None


def _bare(query, skill_id: str) -> ActivateSkill:
    """这一问里某条技能的**裸**候选（无 picks / choices；两段式的第一问用它）。"""
    return _find(
        query,
        lambda action: isinstance(action, ActivateSkill) and action.skill_id == skill_id,
    )


def _skill_queries(player: Scripted, skill_id: str) -> list:
    return [
        query
        for query in player.queries
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == skill_id
    ]


def _advance(engine, players, stop) -> None:
    run_until(engine, players, stop)


def _pending_is(engine, skill_id: str, *, manifest: bool | None = None) -> bool:
    query = engine.pending
    if query is None or getattr(query, "skill_id", None) != skill_id:
        return False
    if manifest is None:
        return True
    return bool(getattr(query, "preactivation", ()) or ()) is manifest


def _damage_ready(*, hand: tuple[int, ...], amount: int = 1, hp: int = 4, hp_max: int | None = None):
    """两人局：座位 0 = 钟会（受伤者），座位 1 = 伤害来源；压一个 DAMAGE 子帧。

    返回 ``(engine, players)``，停在**第一问**（裸的「是否发动」）。
    """
    if hp_max is None:
        hp_max = hp
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=HERO, hp=hp, hp_max=hp_max, hand=tuple(hand)),
            SeatSpec(),
        ],
        deck=deck_excluding(PACK, *hand),
        # 自己在出牌阶段：伤害帧解完之后回到本阶段的询问，不会被"下一回合的摸牌"污染
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    players = [Scripted(), Scripted()]
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 1,
            "targets": (0,),
            "card": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 0,
            "channel": None,
            "nature": "NORMAL",
            "chain": False,
            "amount": amount,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    _advance(engine, players, lambda e: _pending_is(e, ZHONGHUI_QUANJI))
    assert engine.pending is not None, "受伤 1 点后必须问【权计】"
    return engine, players


def _hero_zone(engine, seat: int = 0, skill_id: str = ZHONGHUI_QUANJI) -> tuple[int, ...]:
    return engine.state.hero_zone(seat, quanji_zone_key(seat, skill_id))


def _pick_card(query, card_id: int) -> SelectCards:
    """从这一问的**候选**里挑出"只选这张牌"的那条（``picks`` 是**面内位置**，不是牌 id）。"""
    index = next(
        position
        for position, slot in enumerate(query.slots)
        if int(slot.card.card_id) == int(card_id)
    )
    action = _find(
        query,
        lambda candidate: isinstance(candidate, SelectCards)
        and tuple(int(picked) for picked in candidate.picks) == (index,),
    )
    assert action is not None, f"候选里没有只选 {card_id} 这一条：{query.legal_actions}"
    return action


def _add_zone(state, seat: int, cards: tuple[int, ...], skill_id: str = ZHONGHUI_QUANJI) -> str:
    """直接构造一个「权」区（区是**状态**：构造局面允许直接写）。"""
    key = quanji_zone_key(seat, skill_id)
    state.player(seat).hero_cards[key] = HeroCardZone(
        skill_id=skill_id, owner=seat, cards=list(cards)
    )
    return key


def _damage_end(engine) -> bool:
    return any(
        record.kind == "timing" and record.timing is Timing.DAMAGE_END
        for record in engine.records
    )


def _move_deltas(engine, *, zone: Zone):
    return [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.to_zone.zone is zone
    ]


# ---------------------------------------------------------------------------
# ① 数据面：新包 / 三条技能 / 放置声明
# ---------------------------------------------------------------------------


def test_the_zhonghui_data_entry_lands_in_the_catalog():
    """数据文件 + CATALOG + 三条技能 id 三处一致；【权计】是放置类技能。"""
    hero = load_heroes("yijiang_2012").by_id(HERO)
    assert hero is not None
    assert (hero.name, hero.true_name, hero.version) == ("钟会", "钟会", "yijiang-2012")
    assert (hero.kingdom, hero.gender, hero.hp_max) == (Kingdom.WEI, Gender.MALE, 4)
    assert [skill.id for skill in hero.skills] == ["quanji", "zili", "paiyi"]
    assert [skill.skill_type for skill in hero.skills] == [
        SkillType.NORMAL,
        SkillType.AWAKENING,
        SkillType.NORMAL,
    ]
    assert hero.skills[2].granted_by == "zili", "☆【排异】由【自立】授予"
    placement = hero.skills[0].placement
    assert placement is not None and placement.extra_effect, "「权」同时加手牌上限"
    assert hero_skill_ids(HERO) == (ZHONGHUI_QUANJI, ZHONGHUI_ZILI, ZHONGHUI_PAIYI)
    for skill_id in (ZHONGHUI_QUANJI, ZHONGHUI_ZILI, ZHONGHUI_PAIYI):
        assert skill_id in CATALOG
    assert CATALOG[ZHONGHUI_QUANJI].places_on_hero_card
    assert CATALOG[ZHONGHUI_ZILI].skill_type is SkillType.AWAKENING


# ---------------------------------------------------------------------------
# ② 【权计】：摸一张（prelude，清单之前）→ 选一张手牌置于武将牌上
# ---------------------------------------------------------------------------


def _answer_quanji(engine, players, card_id: int) -> None:
    """一问二答：先「发动」⇒ 摸一张 ⇒ 在**手牌**上点一张 ⇒ 置于武将牌上。"""
    query = engine.pending
    assert query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == ZHONGHUI_QUANJI
    engine.submit(_bare(query, ZHONGHUI_QUANJI))
    _advance(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.SELECT_CARDS,
    )
    engine.submit(_pick_card(engine.pending, card_id))
    _advance(
        engine,
        players,
        lambda e: (
            e.pending is not None
            and getattr(e.pending, "skill_id", None) == ZHONGHUI_QUANJI
        )
        or _damage_end(e),
    )


def test_quanji_draws_one_then_places_the_picked_hand_card():
    """接受发动 ⇒ 先摸一张（选牌面里就有它）⇒ 选中的那张进武将牌上的「权」区。"""
    hand = (cards_of_type(PACK, "slash")[1], cards_of_type(PACK, "peach")[1])
    engine, players = _damage_ready(hand=hand)
    drawn = engine.state.deck[0]

    query = engine.pending
    assert not (getattr(query, "preactivation", ()) or ()), "零步流水线：这一问不带清单"
    engine.submit(_bare(query, ZHONGHUI_QUANJI))
    _advance(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.SELECT_CARDS,
    )
    face = engine.pending
    slots = tuple(int(slot.card.card_id) for slot in face.slots)
    assert drawn in slots, "刚摸的那张在选牌面里（摸牌发生在询问之前）"
    assert set(hand) <= set(slots)
    engine.submit(_pick_card(face, drawn))
    _advance(engine, players, _damage_end)

    assert _hero_zone(engine) == (drawn,), "摸到的那张被放上武将牌（称“权”）"
    assert drawn not in engine.state.player(0).hand
    assert set(hand) <= set(engine.state.player(0).hand), "原来的两张手牌还在"
    plays = _move_deltas(engine, zone=Zone.HERO)
    assert len(plays) == 1
    assert plays[0].from_zone.zone is Zone.HAND
    assert plays[0].to_zone.seat == 0


def test_quanji_declining_the_activation_draws_nothing():
    """拒绝发动 ⇒ **零摸牌**（摸牌住 effect，接受之后才跑）。"""
    hand = (cards_of_type(PACK, "slash")[1],)
    engine, players = _damage_ready(hand=hand)
    query = engine.pending
    engine.submit(_find(query, lambda action: isinstance(action, Pass)))

    # **应答之后立刻**看状态：再往后跑就是"下一回合的摸牌阶段"，与这条技能无关。
    assert tuple(engine.state.player(0).hand) == hand, "拒绝之后手牌一张不多"
    assert _hero_zone(engine) == ()


def test_quanji_fires_once_per_damage_point():
    """「受到 1 点伤害后」⇒ 逐点：一次受 2 点 = 两次完整发动（两问、两张“权”）。"""
    first = cards_of_type(PACK, "slash")[1]
    second = cards_of_type(PACK, "peach")[1]
    engine, players = _damage_ready(hand=(first, second), amount=2)

    _answer_quanji(engine, players, first)
    _answer_quanji(engine, players, second)

    assert _hero_zone(engine) == (first, second), "两点各攒一张，且逐点各问一次"
    asks = [
        record
        for record in engine.records
        if record.kind == "query"
        and getattr(record.query, "skill_id", None) == ZHONGHUI_QUANJI
    ]
    assert len(asks) == 2, "每个伤害点各问一次「是否发动」"


def test_quanji_short_draw_ends_in_a_draw():
    """接受发动之后两堆皆空 ⇒ 摸牌即平局（账本 L1080 的"短摸即平局"）。

    局面：牌堆只剩 0 张、弃牌堆也空（只剩这一张技能要摸的牌）⇒ 摸牌那一步直接终局，
    选牌询问一张都不发。
    """
    hand = (cards_of_type(PACK, "slash")[1],)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=HERO, hp=4, hp_max=4, hand=hand), SeatSpec()],
        deck=(),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    players = [Scripted(), Scripted()]
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 1,
            "targets": (0,),
            "card": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 0,
            "channel": None,
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    _advance(engine, players, lambda e: _pending_is(e, ZHONGHUI_QUANJI))
    engine.submit(_bare(engine.pending, ZHONGHUI_QUANJI))
    _advance(engine, players, lambda e: e.finished)

    assert engine.finished
    ends = [record for record in engine.records if record.kind == "game_end"]
    assert len(ends) == 1, "终局只落一条 game_end"
    assert ends[0].result == "draw" and ends[0].reason == "both_decks_empty"
    assert _hero_zone(engine) == ()


# ---------------------------------------------------------------------------
# ③ 【权计】：手牌上限 = 修正链 + 「权」的张数（连续型加式）
# ---------------------------------------------------------------------------


def test_quanji_raises_the_hand_limit_by_the_number_of_quan_cards():
    """查询期现算：区里几张「权」，手牌上限就加几；牌被移去 ⇒ 立刻回落。"""
    quan = (cards_of_type(PACK, "slash")[0], cards_of_type(PACK, "dodge")[0])
    hand = (cards_of_type(PACK, "peach")[2],)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=HERO, hp=4, hp_max=4, hand=hand), SeatSpec()],
        deck=deck_excluding(PACK, *hand, *quan),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    base = hand_limit(engine.state, engine.state.player(0))
    assert base == 4, "没有「权」时 = 当前体力值"

    _add_zone(engine.state, 0, quan)
    assert hand_limit(engine.state, engine.state.player(0)) == base + 2
    assert quanji_count(engine.state, 0, ZHONGHUI_QUANJI) == 2

    engine.state.player(0).hero_cards[ZONE].cards.pop()
    assert hand_limit(engine.state, engine.state.player(0)) == base + 1, "查询期现算，不缓存"


# ---------------------------------------------------------------------------
# ④ 【自立】：觉醒技 —— 选项 → 减 1 上限 → 授予 ☆【排异】
# ---------------------------------------------------------------------------


def _zili_ready(*, quan: int = 3, hp: int = 4, hp_max: int = 4, choice: str = ZILI_DRAW):
    """两人局：座位 0 = 钟会，自己的准备阶段，武将牌上有 ``quan`` 张「权」。"""
    hand = (cards_of_type(PACK, "peach")[0],)
    spare = deck_excluding(PACK, *hand)[:quan]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=HERO, hp=hp, hp_max=hp_max, hand=hand), SeatSpec()],
        deck=deck_excluding(PACK, *hand, *spare),
        turn_seat=0,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=2),
    )
    if quan:
        _add_zone(state, 0, tuple(spare[:quan]))

    def driver(query):
        if query.kind == QueryKind.SELECT_OPTION and query.skill_id == "zili:choice":
            return SelectOption(choice=choice, answers_seq=query.seq)
        return None

    engine = Engine.from_state(state, seed=7)
    players = [Scripted(driver), Scripted()]
    # 逐步骤让出：觉醒一授予 ☆【排异】就停，避免"下一回合的摸牌"污染手牌断言。
    engine.run(
        players,
        stop_when=lambda: ZHONGHUI_PAIYI in engine.state.player(0).granted_skills
        or not engine.state.player(0).alive,
    )
    return engine, players


def test_zili_awakens_in_the_prepare_phase_and_grants_paiyi():
    """正例（选项 2 = 摸两张）：上限 4 → 3、摸两张、获得 ☆【排异】。"""
    engine, players = _zili_ready(choice=ZILI_DRAW)
    player = engine.state.player(0)

    assert (player.hp_max, player.hp) == (3, 3), "觉醒减 1 点上限；满体力时体力值同步下调"
    assert ZHONGHUI_PAIYI in player.granted_skills
    choices = [
        query
        for query in players[0].queries
        if query.kind == QueryKind.SELECT_OPTION and query.skill_id == "zili:choice"
    ]
    assert len(choices) == 1, "觉醒技强制发动、只问一次选项（不问“是否发动”）"
    assert tuple(choices[0].options) == ZILI_OPTIONS
    assert len(player.hand) == 3, "选项 2 = 摸两张（原手牌 1 + 2）"


def test_zili_announces_itself_before_the_option():
    """觉醒是**演出**（用户 2026-12-06 口径）：准备阶段满足条件 ⇒ 先公告「自立」（墨字 +
    语音），再问选项。公告走引擎的发动缓冲（`announce_skill` ⇒ `ink=True`），
    记录流不进、金录像不动。
    """
    engine, _players = _zili_ready(choice=ZILI_DRAW)
    events = [
        activation
        for activation in engine.skill_activations
        if activation.skill_id == ZHONGHUI_ZILI
    ]
    assert len(events) == 1, "一次觉醒只公告一次"
    assert events[0].seat == 0
    assert getattr(events[0], "ink", True) is not False, "要亮墨字（语音同一条通道）"


def test_zili_declining_the_option_is_impossible():
    """觉醒技不问"是否发动"：选项没有 `Pass`（整条技能强制）。"""
    engine, players = _zili_ready(choice=ZILI_DRAW)
    choices = [
        query
        for query in players[0].queries
        if query.kind == QueryKind.SELECT_OPTION and query.skill_id == "zili:choice"
    ]
    assert choices, "选项照常问"
    assert all(action.kind != "Pass" for action in choices[0].legal_actions)


def test_zili_recovers_one_when_you_pick_the_heal():
    """选项 1 = 回复 1 点体力（已受伤时才看得出来）；减上限与授予照做。"""
    engine, _players = _zili_ready(hp=2, hp_max=4, choice=ZILI_RECOVER)
    player = engine.state.player(0)
    assert player.hp == 3, "回复 1 点"
    assert player.hp_max == 3, "再减 1 点上限"
    assert ZHONGHUI_PAIYI in player.granted_skills


def test_zili_does_not_fire_below_three_quan():
    """「权」不到 3 张 ⇒ 连选项都不问（觉醒条件不成立）。"""
    engine, players = _zili_ready(quan=2)
    player = engine.state.player(0)
    assert not [
        query
        for query in players[0].queries
        if query.kind == QueryKind.SELECT_OPTION and query.skill_id == "zili:choice"
    ]
    assert player.hp_max == 4
    assert ZHONGHUI_PAIYI not in player.granted_skills


def test_zili_death_at_zero_hp_max_does_not_grant_paiyi():
    """上限减到 0 ⇒ 体力置 0、直接死亡、不进入濒死，且**不再授予**【排异】（账本 L1449）。"""
    engine, _players = _zili_ready(hp=1, hp_max=1, choice=ZILI_DRAW)
    player = engine.state.player(0)
    assert player.hp_max == 0
    assert player.hp == 0
    assert not player.alive
    assert ZHONGHUI_PAIYI not in player.granted_skills


# ---------------------------------------------------------------------------
# ⑤ ☆【排异】：移去一张「权」→ 一名角色摸两张 → 手牌更多的话再吃 1 点伤害
# ---------------------------------------------------------------------------


def _paiyi_ready(
    *, quan: tuple[int, ...] = (), hand: tuple[int, ...] = (), target_hand: tuple[int, ...] = ()
):
    """两人局：座位 0 = 钟会（出牌阶段；已授予 ☆【排异】），座位 1 = 目标。

    注意：``phase=Phase.PLAY`` 的回合仍会**先走一遍摸牌阶段**（座位 0 摸 2），故
    "目标手牌数大于你"要靠 ``target_hand`` 多给目标一张来构造。
    """
    if not quan:
        quan = (cards_of_type(PACK, "slash")[0],)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=HERO, hp=4, hp_max=4, hand=hand),
            SeatSpec(hand=target_hand),
        ],
        deck=deck_excluding(PACK, *quan, *hand, *target_hand),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    _add_zone(state, 0, quan)
    state.player(0).granted_skills = list(state.player(0).granted_skills) + [ZHONGHUI_PAIYI]
    engine = Engine.from_state(state, seed=7)
    players = [Scripted(), Scripted()]
    _advance(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and _find(
            e.pending,
            lambda action: isinstance(action, ActivateSkill)
            and action.skill_id == ZHONGHUI_PAIYI,
        )
        is not None,
    )
    return engine, players


def _run_paiyi(engine, players, *, target: int, before=None):
    """点【排异】→ 选一张「权」→ 点一名角色 → 回到出牌阶段（返回 engine/players）。"""
    play_phase = _play_paiyi(engine, players)
    _advance(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.SELECT_CARDS,
    )
    engine.submit(_pick_card(engine.pending, _hero_zone(engine)[0]))
    _advance(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.SELECT_OPTION,
    )
    if before is not None:
        before()
    engine.submit(SelectOption(choice=f"seat:{target}", answers_seq=engine.pending.seq))
    _advance(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and e.pending.seq != play_phase.seq,
    )
    return engine, players


def _play_paiyi(engine, players) -> None:
    """在出牌阶段提交 ☆【排异】的发动骨架。"""
    query = engine.pending
    action = _find(
        query,
        lambda candidate: isinstance(candidate, ActivateSkill)
        and candidate.skill_id == ZHONGHUI_PAIYI,
    )
    assert action is not None
    engine.submit(action)
    return query


def test_paiyi_is_not_offered_without_a_quan_card():
    """没有「权」⇒ 候选阶段就不进池（连按钮都没有）。"""
    hand = (cards_of_type(PACK, "peach")[3],)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=HERO, hp=4, hp_max=4, hand=hand), SeatSpec()],
        deck=deck_excluding(PACK, *hand),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    state.player(0).granted_skills = list(state.player(0).granted_skills) + [ZHONGHUI_PAIYI]
    engine = Engine.from_state(state, seed=7)
    players = [Scripted(), Scripted()]
    _advance(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.PLAY_PHASE,
    )
    assert (
        _find(
            engine.pending,
            lambda action: isinstance(action, ActivateSkill) and action.skill_id == ZHONGHUI_PAIYI,
        )
        is None
    ), "没有“权”时【排异】不产出候选"


def test_paiyi_asks_for_the_quan_card_in_a_modal_face_then_the_seat():
    """**先付代价、再选人**：两张面依次到达，且第一张是 `heroPick` 弹窗面（不是清单步骤）。

    这条是 2026-12-06 窗口报障的回归钉：把「移去一张权」写成流水线步骤 ⇒ 界面把它当
    **牌桌选牌步**（清单模式只支持手牌 / 装备 / 公开区），武将牌上的牌点不动 = 死路。
    改判据 = **零步流水线 + 手写询问**，于是第一问是 `SELECT_CARDS` 且槽位全来自
    `zone === "hero"`（弹窗），第二问是座位面。
    """
    quan = (cards_of_type(PACK, "slash")[0],)
    engine, players = _paiyi_ready(quan=quan)
    play_phase = _play_paiyi(engine, players)

    # 出牌阶段这一问：**没有**清单（零步）⇒ 直提态，技能按钮点得动。
    assert not play_phase.preactivations.get(ZHONGHUI_PAIYI), "零步技能不下发清单"

    _advance(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.SELECT_CARDS,
    )
    cards_query = engine.pending
    slots = tuple(cards_query.slots)
    assert slots and all(slot.ref.zone is Zone.HERO for slot in slots), (
        "武将牌上的牌面（弹窗判据 = 每槽都是 hero 区）"
    )
    assert tuple(int(slot.card.card_id) for slot in slots) == quan
    engine.submit(_pick_card(cards_query, quan[0]))

    _advance(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.SELECT_OPTION,
    )
    seat_query = engine.pending
    assert tuple(seat_query.options) == ("seat:0", "seat:1"), "第二名角色（含自己）"
    engine.submit(SelectOption(choice="seat:1", answers_seq=seat_query.seq))
    _advance(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and e.pending.seq != play_phase.seq,
    )


def test_paiyi_moves_the_quan_card_and_deals_damage_when_target_holds_more():
    """正例：移去「权」进弃牌堆 → 目标摸两张 → 其手牌数大于你 ⇒ 吃 1 点伤害。"""
    quan = (cards_of_type(PACK, "slash")[0],)
    target_hand = (cards_of_type(PACK, "dodge")[1],)
    engine, players = _paiyi_ready(quan=quan, target_hand=target_hand)
    engine, players = _run_paiyi(engine, players, target=1)

    assert _hero_zone(engine) == (), "「权」被移去"
    discards = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.to_zone.zone is Zone.DISCARD
        and record.from_zone.zone is Zone.HERO
    ]
    assert len(discards) == 1, "移去 = 武将牌上的牌置入弃牌堆（§15.2）"
    assert engine.state.player(1).hp == 3, "目标手牌数（1 + 摸 2）大于你（2）⇒ 1 点伤害"
    assert any(
        record.kind == "timing" and record.timing is Timing.DAMAGE_AFTER_TAKE
        for record in engine.records
    )


def test_paiyi_targeting_itself_never_deals_damage():
    """目标是自己 ⇒ 两边手牌数是同一个数，「大于」恒假 ⇒ 只摸两张、不掉血。"""
    quan = (cards_of_type(PACK, "slash")[0],)
    engine, players = _paiyi_ready(quan=quan)
    before = None
    engine, players = _run_paiyi(engine, players, target=0, before=lambda: len(engine.state.player(0).hand))

    assert engine.state.player(0).hp == 4, "对自己发动不掉血"
    assert not any(
        record.kind == "timing" and record.timing is Timing.DAMAGE_AFTER_TAKE
        for record in engine.records
    )


# ---------------------------------------------------------------------------
# ⑥ 荀攸：数据面 / 【奇策】 / 【智愚】
# ---------------------------------------------------------------------------


def test_the_xunyou_data_entry_lands_in_the_catalog():
    """荀攸在 OL 一将成名-2012 表；两个技能都走同一条声明的 id 派生。"""
    hero = load_heroes("yijiang_2012").by_id(XUNYOU)
    assert hero is not None
    assert (hero.name, hero.true_name, hero.version) == ("荀攸", "荀攸", "yijiang-2012")
    assert (hero.kingdom, hero.gender, hero.hp_max) == (Kingdom.WEI, Gender.MALE, 3)
    assert [skill.id for skill in hero.skills] == ["qice", "zhiyu"]
    assert [skill.skill_type for skill in hero.skills] == [
        SkillType.NORMAL,
        SkillType.NORMAL,
    ]
    assert hero_skill_ids(XUNYOU) == (XUNYOU_QICE, ZHIYU)
    assert CATALOG[XUNYOU_QICE].preactivated, "奇策已翻预发动（清单 = 牌名步）"
    assert CATALOG[XUNYOU_QICE].flow is not None
    assert CATALOG[ZHIYU].hooks and CATALOG[ZHIYU].hooks[0].timing is Timing.DAMAGE_AFTER_TAKE


def _xunyou_play_ready(*, hand, other_hands=(), identities=None, player_count=2):
    """两人 / 多人出牌阶段：座位 0 = 荀攸，到 PLAY_PHASE 询问即停。"""
    used = tuple(hand) + tuple(cid for group in other_hands for cid in group)
    seats = [
        SeatSpec(
            hero=XUNYOU,
            hp=3,
            hp_max=3,
            hand=tuple(hand),
            identity=identities[0] if identities else None,
        )
    ]
    for index, cards in enumerate(other_hands, start=1):
        seats.append(
            SeatSpec(
                hand=tuple(cards),
                identity=identities[index] if identities else None,
            )
        )
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck_excluding(PACK, *used),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=player_count),
    )
    engine = Engine.from_state(state, seed=7)
    players = [Scripted() for _ in seats]
    _advance(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.PLAY_PHASE,
    )
    return engine, players


def _qice_act(query, name: str) -> ActivateSkill:
    return ActivateSkill(
        skill_id=XUNYOU_QICE,
        picks=(),
        choices=(name,),
        answers_seq=query.seq,
    )


def test_qice_lists_every_normal_trick_and_greys_what_is_unusable():
    """牌名步 = 本包全部普通锦囊；此刻用不了的（【无懈可击】等）也在、但置灰。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    engine, _ = _xunyou_play_ready(hand=(dodge,))
    steps = engine.pending.preactivations[XUNYOU_QICE]
    assert len(steps) == 1
    step = steps[0]
    assert step.kind == "option"
    row = step.pool[0]
    assert "无懈可击" in row.options, "牌名闭集列全，不删掉此刻不能用的"
    assert "无懈可击" in row.disabled, "出牌阶段没有合法目标的牌名必须置灰"
    # 奇策的选项 id 就是牌面中文名；没有另建 OPTION_LABELS。
    assert "无中生有" in row.options and "无中生有" not in row.disabled


def test_qice_uses_all_hand_cards_for_the_chosen_trick_and_is_once_per_phase():
    """真询问链：牌名步 → 提交 → （无中）空窗 → 使用 → 回到出牌阶段后不再出现。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    engine, players = _xunyou_play_ready(hand=(dodge,))
    play_phase = engine.pending
    before = tuple(engine.state.player(0).hand)
    assert before, "构造局面在出牌阶段至少有牌"
    engine.submit(_qice_act(play_phase, "无中生有"))

    # 无中生有会先开无懈窗口；此时所有手牌已被当作来源压进处理区。
    _advance(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.RESPOND,
    )
    assert not engine.state.player(0).hand, "奇策把**所有**手牌当成了这张锦囊"
    assert all(card_id in engine.state.processing for card_id in before)

    # 递完无懈窗口后，【无中生有】结算摸两张，再回到同一个出牌阶段。
    _advance(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and e.pending.actor == 0
        and e.pending.seq > play_phase.seq,
    )
    assert len(engine.state.player(0).hand) == 2, "无中生有摸了 2 张"
    assert XUNYOU_QICE not in (engine.pending.preactivations or {}), "出牌阶段限一次"


def test_qice_asks_for_a_target_when_more_than_one_is_legal():
    """单目标奇策：有三名合法目标时由玩家点场上武将（真实 SELECT_OPTION 链）。"""
    ids = tuple(cards_of_type(PACK, kind)[0] for kind in ("dodge", "slash", "peach", "dismantlement"))
    engine, players = _xunyou_play_ready(
        hand=(ids[0],),
        other_hands=tuple((card_id,) for card_id in ids[1:]),
        identities=(Identity.LORD, Identity.REBEL, Identity.REBEL, Identity.REBEL),
        player_count=4,
    )
    engine.submit(_qice_act(engine.pending, "过河拆桥"))
    _advance(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.SELECT_OPTION
        and getattr(e.pending, "skill_id", None) == f"{XUNYOU_QICE}:target",
    )
    query = engine.pending
    assert tuple(query.options) == ("seat:1", "seat:2", "seat:3")
    # 点一名合法目标即提交，随后进入这张【过河拆桥】的无懈窗口。
    engine.submit(SelectOption(choice="seat:1", answers_seq=query.seq))
    _advance(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.RESPOND,
    )


def _zhiyu_damage_ready(*, hand, source_hand, draw_card):
    """座位 0 = 荀攸受到座位 1 的 1 点伤害；到【智愚】的「是否发动」询问即停。"""
    used = tuple(hand) + tuple(source_hand) + (draw_card,)
    deck = (draw_card,) + tuple(
        card_id for card_id in deck_excluding(PACK, *used) if card_id != draw_card
    )
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero=XUNYOU, hp=3, hp_max=3, hand=tuple(hand)),
            SeatSpec(hand=tuple(source_hand)),
        ],
        deck=deck,
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    players = [Scripted(), Scripted()]
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 1,
            "targets": (0,),
            "card": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 0,
            "channel": None,
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    _advance(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.SKILL_ACTIVATION
        and e.pending.skill_id == ZHIYU,
    )
    return engine, players


def test_zhiyu_draws_reveals_and_makes_the_source_discard_when_colors_match():
    """同色：摸一张 + 一次展示全部手牌（含新摸的那张）→ 伤害来源选一张自己的手牌弃置。"""
    peaches = cards_of_type(PACK, "peach")
    hand = tuple(peaches[:2])
    draw_card = peaches[2]
    source_card = cards_of_type(PACK, "slash")[0]
    engine, players = _zhiyu_damage_ready(
        hand=hand, source_hand=(source_card,), draw_card=draw_card
    )
    engine.submit(_bare(engine.pending, ZHIYU))
    _advance(
        engine,
        players,
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.SELECT_CARDS
        and e.pending.actor == 1,
    )
    query = engine.pending
    assert query.skill_id == ZHIYU
    assert draw_card in engine.state.player(0).hand
    assert set(engine.state.player(0).hand) == {*hand, draw_card}

    reveals = [
        card.card_id
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "show"
        for card in record.cards
    ]
    assert set(reveals) == {*hand, draw_card}, "展示所有手牌是一批、在摸牌之后"

    engine.submit(_pick_card(query, source_card))
    _advance(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.PLAY_PHASE,
    )
    assert not engine.state.player(1).hand, "伤害来源弃掉了那张手牌"
    assert source_card in engine.state.discard


def test_zhiyu_does_not_ask_for_a_discard_when_hand_colors_differ():
    """颜色不全同：仍展示全部手牌，但不触发来源弃牌。"""
    all_cards = range(len(PACK.deck.cards))
    red = next(
        card_id
        for card_id in all_cards
        if color_of_suit(PACK.deck.cards[card_id].suit) is Color.RED
    )
    black = next(
        card_id
        for card_id in all_cards
        if color_of_suit(PACK.deck.cards[card_id].suit) is Color.BLACK
    )
    draw_card = next(
        card_id
        for card_id in all_cards
        if card_id not in {red, black}
        and color_of_suit(PACK.deck.cards[card_id].suit) is Color.RED
    )
    source_card = next(
        card_id for card_id in all_cards if card_id not in {red, black, draw_card}
    )
    hand = (red, black)
    engine, players = _zhiyu_damage_ready(
        hand=hand, source_hand=(source_card,), draw_card=draw_card
    )
    engine.submit(_bare(engine.pending, ZHIYU))
    _advance(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.PLAY_PHASE,
    )
    assert {red, black, draw_card} <= set(engine.state.player(0).hand)
    assert engine.state.player(1).hand == [source_card]
    assert not any(
        query.kind == QueryKind.SELECT_CARDS
        for query in players[1].queries
    ), "颜色不全同 ⇒ 不向伤害来源要牌"
    reveals = [
        card.card_id
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "show"
        for card in record.cards
    ]
    assert set(reveals) == {red, black, draw_card}



def test_xunyou_descriptions_portrait_and_voices_are_present():
    """文案 / 立绘 / 语音都已落仓；荀攸**没有胜利语音**，阵亡只有一条。"""
    descriptions = json.loads(DESCRIPTIONS_PATH.read_text(encoding="utf-8"))["skills"]
    for skill_id in (XUNYOU_QICE, ZHIYU):
        assert skill_id in descriptions, f"descriptions.json 缺 {skill_id}"
    assert (PORTRAIT_DIR / "荀攸.jpg").is_file(), "立绘：形象.jpg → 荀攸/荀攸/荀攸.jpg"
    for skill, count in {"奇策": 2, "智愚": 2, "阵亡": 1}.items():
        files = sorted((PORTRAIT_DIR / "voice" / skill).glob("*.mp3"))
        assert len(files) == count, f"{skill} 语音应有 {count} 条，实得 {files}"
        assert all(path.name.startswith(f"荀攸_{skill}_") for path in files)

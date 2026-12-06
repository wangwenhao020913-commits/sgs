"""界一将成名-2012·界钟会：【权计】（**两个触发面**）/【自立】/ ☆【排异】（yijiang-2012-zhonghui 票 02）。

票面 = ``.scratch/yijiang-2012-zhonghui/issues/02-jie-zhonghui.md``（用户 2026-12-06 一次签）。
牌面权威 = 用户资产 ``技能.txt`` 逐字：

    权计　出牌阶段结束时，若你的手牌数大于体力值，或当你受到1点伤害后，你可以摸一张牌并将
          一张手牌置于你的武将牌上，称为“权”（你的手牌上限增加“权”的数量）。
    自立　觉醒技，准备阶段，若“权”的数量不小于3，你选择一项：1.回复1点体力；2.摸两张牌。
          若如此做，你减1点体力上限，获得技能“排异”。
    ☆ 排异　出牌阶段限一次，你可以移去一张“权”，令一名角色摸两张牌，然后若该角色的手牌数
            大于你，你对其造成1点伤害。

与标钟会的**唯一文本差异** = 【权计】多一个触发面；【自立】/ ☆【排异】逐字相同 ⇒ 共用回调、
各持 skill id。本文件钉四件事：

1. **触发①**（出牌阶段结束时）只在「手牌数 > 体力值」时问；被【乐不思蜀】跳过的出牌阶段
   没有这个时点（`shapes.md` §3.1 的 `PHASE_PLAY_END` 行）；
2. **触发②**（受伤后）**不看手牌数**（票 02 的 Q1 = 读法 A：句读上「若」只约束前一半）；
3. 手牌上限的加数取**界**的「权」区（与标版的区互不相干）；
4. ☆【排异】读的也是**界**的「权」区（`_PAIYI_QUANJI` 按 skill id 查）。
"""

from __future__ import annotations

from typing import Any

import pytest

from sgs.data import Gender, Kingdom, RuleConfig, SkillType, hero_skill_ids, load_content_pack, load_heroes
from sgs.effects import hand_limit
from sgs.engine import Engine
from sgs.skills import CATALOG, hero_card_zone_key
from sgs.skills.hero_yijiang_2012 import (
    JIE_ZHONGHUI_PAIYI,
    JIE_ZHONGHUI_QUANJI,
    JIE_ZHONGHUI_ZILI,
    ZHONGHUI_QUANJI,
    ZILI_DRAW,
    quanji_zone_key,
)
from sgs.state import (
    ActivateSkill,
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

from support import PassPlayer, SeatSpec, build_state, cards_of_type, deck_excluding, run_until

PACK = load_content_pack(deck_profile="standard_108")
HERO = "jie_zhong_hui"
JIE_ZONE = quanji_zone_key(0, JIE_ZHONGHUI_QUANJI)
BIAO_ZONE = quanji_zone_key(0, ZHONGHUI_QUANJI)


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


def _advance(engine, players, stop) -> None:
    run_until(engine, players, stop)


def _add_zone(state, cards: tuple[int, ...], skill_id: str = JIE_ZHONGHUI_QUANJI, seat: int = 0) -> str:
    key = quanji_zone_key(seat, skill_id)
    state.player(seat).hero_cards[key] = HeroCardZone(
        skill_id=skill_id, owner=seat, cards=list(cards)
    )
    return key


def _zone(engine, skill_id: str = JIE_ZHONGHUI_QUANJI, seat: int = 0) -> tuple[int, ...]:
    return engine.state.hero_zone(seat, quanji_zone_key(seat, skill_id))


# ---------------------------------------------------------------------------
# ① 数据面：界包 / 三条技能 / 放置声明 / ☆ 的授予者
# ---------------------------------------------------------------------------


def test_the_jie_zhonghui_data_entry_lands_in_the_catalog():
    hero = load_heroes("jie_yijiang_2012").by_id(HERO)
    assert hero is not None
    assert (hero.name, hero.true_name, hero.version) == ("界钟会", "钟会", "jie-yijiang-2012")
    assert (hero.kingdom, hero.gender, hero.hp_max) == (Kingdom.WEI, Gender.MALE, 4)
    assert [skill.id for skill in hero.skills] == ["quanji", "zili", "paiyi"]
    assert [skill.skill_type for skill in hero.skills] == [
        SkillType.NORMAL,
        SkillType.AWAKENING,
        SkillType.NORMAL,
    ]
    assert hero.skills[2].granted_by == "zili"
    assert hero.skills[0].placement is not None and hero.skills[0].placement.extra_effect
    assert hero_skill_ids(HERO) == (JIE_ZHONGHUI_QUANJI, JIE_ZHONGHUI_ZILI, JIE_ZHONGHUI_PAIYI)
    for skill_id in (JIE_ZHONGHUI_QUANJI, JIE_ZHONGHUI_ZILI, JIE_ZHONGHUI_PAIYI):
        assert skill_id in CATALOG
    assert CATALOG[JIE_ZHONGHUI_QUANJI].places_on_hero_card
    assert len(CATALOG[JIE_ZHONGHUI_QUANJI].hooks) == 2, "界【权计】两个触发面"


# ---------------------------------------------------------------------------
# ② 触发①：出牌阶段结束时 ∧ 手牌数 > 体力值
# ---------------------------------------------------------------------------


def _turn_ready(*, hand: tuple[int, ...], hp: int = 4):
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=HERO, hp=hp, hp_max=hp, hand=hand), SeatSpec()],
        deck=deck_excluding(PACK, *hand),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    return engine, [Scripted(), Scripted()]


def _quanji_asks(engine) -> list:
    return [
        record
        for record in engine.records
        if record.kind == "query"
        and getattr(record.query, "skill_id", None) == JIE_ZHONGHUI_QUANJI
    ]


def test_jie_quanji_fires_at_play_phase_end_only_when_hand_exceeds_hp():
    """手牌 5 > 体力 4（摸牌阶段还会再 +2）⇒ 出牌阶段结束时问一次【权计】。"""
    hand = tuple(cards_of_type(PACK, "dodge")[:5])
    engine, players = _turn_ready(hand=hand)
    engine.run(players, stop_when=lambda: bool(_quanji_asks(engine)))
    assert _quanji_asks(engine), "手牌多于体力 ⇒ 出牌阶段结束时必须问"
    query = engine.pending
    assert query is not None and query.skill_id == JIE_ZHONGHUI_QUANJI
    assert query.timing is Timing.PHASE_PLAY_END, "触发面 = 出牌阶段结束时"


def test_jie_quanji_stays_silent_at_play_phase_end_when_hand_is_small():
    """手牌 0（摸牌阶段后 2）≤ 体力 4 ⇒ 出牌阶段结束时**不问**。"""
    engine, players = _turn_ready(hand=())
    engine.run(players, stop_when=lambda: _completed_turns(engine) >= 1)
    assert not _quanji_asks(engine), "手牌不多于体力 ⇒ 这个触发面不成立"
    assert _zone(engine) == ()


def _completed_turns(engine) -> int:
    return sum(
        1
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.TURN_AFTER_END
    )


# ---------------------------------------------------------------------------
# ③ 触发②：受伤后**不看手牌数**（Q1 的读法 A）
# ---------------------------------------------------------------------------


def _damage_ready(*, hand: tuple[int, ...], hp: int = 4):
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=HERO, hp=hp, hp_max=hp, hand=hand), SeatSpec()],
        deck=deck_excluding(PACK, *hand),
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
        and getattr(e.pending, "skill_id", None) == JIE_ZHONGHUI_QUANJI,
    )
    return engine, players


def test_jie_quanji_damage_side_ignores_the_hand_count():
    """受伤侧是独立触发：手里只有 1 张（≤ 体力 4）也照问（票 02 Q1 = 读法 A）。"""
    hand = (cards_of_type(PACK, "slash")[1],)
    engine, players = _damage_ready(hand=hand)
    query = engine.pending
    assert query is not None and query.skill_id == JIE_ZHONGHUI_QUANJI
    assert query.timing is Timing.DAMAGE_AFTER_TAKE
    engine.submit(_find(query, lambda action: isinstance(action, ActivateSkill)))

    _advance(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.SELECT_CARDS,
    )
    face = engine.pending
    face_cards = {int(slot.card.card_id) for slot in face.slots}
    assert set(hand) <= face_cards, "原手牌在面上"
    assert len(face.slots) == len(hand) + 1, "摸牌在询问之前 ⇒ 面上多一张（刚摸的那张）"
    engine.submit(
        _find(
            face,
            lambda candidate: isinstance(candidate, SelectCards) and len(candidate.picks) == 1,
        )
    )
    _advance(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.PLAY_PHASE,
    )
    assert len(_zone(engine)) == 1, "受伤侧不看手牌数 ⇒ 照常攒一张「权」"


# ---------------------------------------------------------------------------
# ④ 手牌上限：只加**界**的「权」
# ---------------------------------------------------------------------------


def test_jie_quanji_hand_limit_reads_the_jie_zone_only():
    hand = (cards_of_type(PACK, "peach")[2],)
    quan = (cards_of_type(PACK, "slash")[0], cards_of_type(PACK, "dodge")[0])
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=HERO, hp=4, hp_max=4, hand=hand), SeatSpec()],
        deck=deck_excluding(PACK, *hand, *quan),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    engine = Engine.from_state(state, seed=7)
    base = hand_limit(engine.state, engine.state.player(0))
    assert base == 4

    _add_zone(engine.state, quan[:1], ZHONGHUI_QUANJI)  # 标版【权计】的区：不算
    assert hand_limit(engine.state, engine.state.player(0)) == base, "标版的区不加界钟会的上限"

    _add_zone(engine.state, quan)
    assert hand_limit(engine.state, engine.state.player(0)) == base + 2, "界的区加 2"


# ---------------------------------------------------------------------------
# ⑤ 【自立】/ ☆【排异】：读**界**的区
# ---------------------------------------------------------------------------


def _zili_ready(*, quan: int = 3, choice: str = ZILI_DRAW):
    hand = (cards_of_type(PACK, "peach")[0],)
    spare = deck_excluding(PACK, *hand)[:quan]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=HERO, hp=4, hp_max=4, hand=hand), SeatSpec()],
        deck=deck_excluding(PACK, *hand, *spare),
        turn_seat=0,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=2),
    )
    if quan:
        _add_zone(state, tuple(spare[:quan]))

    def driver(query):
        if query.kind == QueryKind.SELECT_OPTION and query.skill_id == "zili:choice":
            return SelectOption(choice=choice, answers_seq=query.seq)
        return None

    engine = Engine.from_state(state, seed=7)
    players = [Scripted(driver), Scripted()]
    engine.run(
        players,
        stop_when=lambda: JIE_ZHONGHUI_PAIYI in engine.state.player(0).granted_skills
        or not engine.state.player(0).alive,
    )
    return engine, players


def test_jie_zili_awakens_and_grants_the_jie_paiyi():
    engine, players = _zili_ready(choice=ZILI_DRAW)
    player = engine.state.player(0)
    assert (player.hp_max, player.hp) == (3, 3)
    assert JIE_ZHONGHUI_PAIYI in player.granted_skills
    announcements = [
        activation
        for activation in engine.skill_activations
        if activation.skill_id == JIE_ZHONGHUI_ZILI
    ]
    assert len(announcements) == 1, "觉醒自动演出一次（墨字 + 语音）"


def test_jie_zili_needs_the_jie_quan_zone():
    """把 3 张「权」放在**标版**的区里 ⇒ 界的【自立】不触发（区按实例独立，账本 L1236）。"""
    hand = (cards_of_type(PACK, "peach")[0],)
    spare = deck_excluding(PACK, *hand)[:3]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=HERO, hp=4, hp_max=4, hand=hand), SeatSpec()],
        deck=deck_excluding(PACK, *hand, *spare),
        turn_seat=0,
        phase=Phase.PREPARE,
        rule_config=RuleConfig(player_count=2),
    )
    _add_zone(state, tuple(spare), ZHONGHUI_QUANJI)
    engine = Engine.from_state(state, seed=7)
    players = [Scripted(), Scripted()]
    engine.run(players, stop_when=lambda: _completed_turns(engine) >= 1)
    assert engine.state.player(0).hp_max == 4, "标版的区不算界的「权」"
    assert JIE_ZHONGHUI_PAIYI not in engine.state.player(0).granted_skills


def _paiyi_ready(*, quan: tuple[int, ...] = (), quan_skill: str = JIE_ZHONGHUI_QUANJI):
    if not quan:
        quan = (cards_of_type(PACK, "slash")[0],)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero=HERO, hp=4, hp_max=4), SeatSpec()],
        deck=deck_excluding(PACK, *quan),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2),
    )
    _add_zone(state, quan, quan_skill)
    state.player(0).granted_skills = list(state.player(0).granted_skills) + [JIE_ZHONGHUI_PAIYI]
    engine = Engine.from_state(state, seed=7)
    players = [Scripted(), Scripted()]
    _advance(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.PLAY_PHASE,
    )
    return engine, players


def test_jie_paiyi_is_not_offered_when_only_the_biao_zone_has_quan():
    """只有**标版**的区里有牌 ⇒ 界的【排异】不进候选（按钮不亮）。"""
    engine, players = _paiyi_ready(quan_skill=ZHONGHUI_QUANJI)
    assert (
        _find(
            engine.pending,
            lambda action: isinstance(action, ActivateSkill)
            and action.skill_id == JIE_ZHONGHUI_PAIYI,
        )
        is None
    ), "标版的区不喂界的【排异】"


def test_jie_paiyi_picks_a_card_from_the_jie_zone():
    """正例：候选出现；点开之后选牌面只铺**界**的「权」区。"""
    quan = (cards_of_type(PACK, "slash")[0],)
    engine, players = _paiyi_ready(quan=quan)
    action = _find(
        engine.pending,
        lambda candidate: isinstance(candidate, ActivateSkill)
        and candidate.skill_id == JIE_ZHONGHUI_PAIYI,
    )
    assert action is not None, "界版有「权」⇒ 候选必须出现"
    engine.submit(action)
    _advance(
        engine,
        players,
        lambda e: e.pending is not None and e.pending.kind == QueryKind.SELECT_CARDS,
    )
    slots = tuple(engine.pending.slots)
    assert all(slot.ref.zone is Zone.HERO for slot in slots)
    assert all(slot.ref.skill_instance == JIE_ZONE for slot in slots), (
        "区键 = 界钟会的【权计】实例（不是标版那条）"
    )
    assert tuple(int(slot.card.card_id) for slot in slots) == quan

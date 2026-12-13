"""借来的手牌（bingshi-shi-lusu 票 02；用户 2026-12-11 签「算目标使用 / 打出，和鹰视一样」）。

本文件钉的是**框架**（票面 §3），不落任何武将——首个真实载体是 03 的势鲁肃【好施】附随技：

- **声明面**：``SkillDef.borrowed_hand``（缺省 ``False``；挂**附随技能**，来源 = 01 的
  ``SkillInstance.source.source_owner``）；
- **读口唯一**：``borrowed_hand_groups`` / ``borrowed_hand_cards``——存活附随实例 +
  来源座位非空且不是自己 + 来源存活，纯读；
- **消费点**：``_usable_hand``（出牌阶段 / 借刀 / 求桃）与 ``_hand_like_sources``
  （【闪】/ 无懈 / 南蛮 / 万箭 / 决斗 / 借刀的响应窗口）——两处共用同一条过滤链；
- **不是手牌**（与鹰视 / 铃同姿态）：手牌数 / 上限 / 弃牌阶段 / 拆顺 / ``from_hand`` 帧戳
  全都不变，用掉时从**来源**手牌离场；
- **归属分离**（票面 §3.3）：搬牌的 ``owner`` = 来源座位、``actor`` = 持有者，``from_zone``
  记来源座位的手牌区（``locate`` 自然给出，不另加特判）；
- **自见**：``PlayerView.borrowed_hand`` + 网页 ``players[].borrowed_hand`` 只给持有者，
  别人的视角里恒空 / ``null``。

合成定义整体替换 ``catalog.CATALOG``，缓存随表对象更换自动作废（票 16 的既有口径）。
"""

from __future__ import annotations

from types import MappingProxyType, SimpleNamespace

import pytest

from sgs.agents import HeuristicPlayer
from sgs.agents import heuristic as heuristic_scoring
from sgs.data import RuleConfig, load_content_pack
from sgs.effects import (
    CarrierKind,
    UseContext,
    borrowed_hand_cards,
    borrowed_hand_groups,
    discard_count,
    hand_count,
    hand_limit,
    legal_actions_for,
)
from sgs.effects.actions import _required_hand, _usable_hand
from sgs.engine import Engine, ai_stream
from sgs.engine.game import _card_from_hand
from sgs.skills import (
    CATALOG,
    SKILL_SOURCE_OWNER_KEY,
    DerivedSkill,
    Hook,
    SkillDef,
    attached_holders,
    hero_card_zone_key,
)
from sgs.skills import catalog as catalog_module
from sgs.skills.move_after import lost_cards, move_event
from sgs.state import (
    AttachedGrant,
    HeroCardZone,
    PlayPhaseQuery,
    QueryKind,
    SkillSuppression,
    UseCard,
    Zone,
    ZoneRef,
    project,
)
from sgs.timing import Timing

from support import RecordingPlayer, SeatSpec, build_state, cards_of_type, deck_excluding, run_until

PACK = load_content_pack(deck_profile="standard_108")

MAIN = "test.borrowed.main"
"""合成的**主技能** A（来源技能；持有者 = 来源座位）。"""

BORROW = "test.borrowed.hand"
"""合成的**附随技能** B（``borrowed_hand=True``；持有者 = 能借牌的那个人）。"""

DECK_TOP = "test.borrowed.deck_top"
"""合成的牌堆顶载体（只为"四条来源的顺序"那一条；口径见 ``tests/test_deck_top.py``）。"""

ZONE = "test.borrowed.zone"
"""合成的手牌等价区载体（同上，只为顺序那条）。"""


@pytest.fixture
def borrowed_world(monkeypatch: pytest.MonkeyPatch) -> dict[str, list]:
    """注入合成定义，并给 A / B 各挂一条探针（验证两边的时机各触发一次）。"""
    probe: dict[str, list] = {"lost": [], "used": []}

    def on_lost(host, frame) -> None:
        event = move_event(frame)
        lost = lost_cards(event, 0, zone=Zone.HAND) if event is not None else ()
        probe["lost"].append(
            {
                "owner": None if event is None else event.owner,
                "actor": None if event is None else event.actor,
                "cards": tuple(int(card.card_id) for card in lost),
            }
        )

    def on_used(host, frame) -> None:
        probe["used"].append(
            {
                "source": frame.data.get("source"),
                "skill_owner": frame.data.get("skill_owner"),
                "skill_source_owner": frame.data.get(SKILL_SOURCE_OWNER_KEY),
            }
        )

    main = SkillDef(
        skill_id=MAIN,
        locked=False,
        carrier=CarrierKind.HERO,
        derived_skills=(
            DerivedSkill(
                BORROW,
                targets=lambda state, source: attached_holders(state, source, MAIN, BORROW),
            ),
        ),
        hooks=(Hook(Timing.MOVE_AFTER, handler=on_lost, forced=True),),
    )
    borrow = SkillDef(
        skill_id=BORROW,
        locked=False,
        carrier=CarrierKind.HERO,
        borrowed_hand=True,
        hooks=(Hook(Timing.USE_ON_USE, handler=on_used, forced=True),),
    )
    deck = SkillDef(
        skill_id=DECK_TOP,
        locked=False,
        carrier=CarrierKind.HERO,
        deck_top=lambda state, seat: (1, 1),
    )
    zone = SkillDef(
        skill_id=ZONE,
        locked=False,
        carrier=CarrierKind.HERO,
        places_on_hero_card=True,
        hand_equivalent_zone=True,
    )
    monkeypatch.setattr(
        catalog_module,
        "CATALOG",
        MappingProxyType(
            {**CATALOG, MAIN: main, BORROW: borrow, DECK_TOP: deck, ZONE: zone}
        ),
    )
    return probe


def _state(*, source_hand=(), holder_hand=(), seats: int = 2):
    """两人局：座位 0 = 来源（持 A），座位 1 = 附随 B 的持有者。"""
    used = (*source_hand, *holder_hand)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=tuple(source_hand)),
            SeatSpec(hand=tuple(holder_hand)),
            *[SeatSpec() for _ in range(seats - 2)],
        ],
        deck=deck_excluding(PACK, *used),
        turn_seat=1,
        rule_config=RuleConfig(player_count=seats),
    )
    state.player(0).granted_skills.append(MAIN)
    state.attached_skills.append(
        AttachedGrant(
            holder=1, skill_id=BORROW, source_owner=0, source_skill_id=MAIN
        )
    )
    return state


def _slashes(count: int) -> tuple[int, ...]:
    return tuple(cards_of_type(PACK, "slash")[:count])


# ---------------------------------------------------------------------------
# ① 读口：存活实例 + 来源座位 + 来源存活 + 手牌原序
# ---------------------------------------------------------------------------


def test_the_reader_returns_the_source_hand_in_order(borrowed_world) -> None:
    """B 的持有者拿到**来源座位的手牌原序**；分组逐来源、``skill_id`` 是 B 自己。"""
    hand = _slashes(2)
    state = _state(source_hand=hand)

    assert borrowed_hand_cards(state, 1) == hand
    assert borrowed_hand_groups(state, 1) == ((0, BORROW, MAIN, hand),)
    assert borrowed_hand_cards(state, 0) == (), "来源自己：自己的手牌已由 _usable_hand 第一段给"
    assert borrowed_hand_groups(state, 0) == ()


def test_without_a_declaration_the_reader_is_empty() -> None:
    """没有声明 ⇒ 两个读口恒空（既有对局逐字节不变的那条保证）。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec()],
        deck=deck_excluding(PACK),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    assert borrowed_hand_cards(state, 0) == ()
    assert borrowed_hand_groups(state, 0) == ()


def test_the_pool_follows_the_attached_skill_channels(borrowed_world) -> None:
    """失效（只从源头）/ 单独失去 B / 来源失去 A / 来源阵亡 / 记录被清（到期）⇒ 池为空。

    这几条都是 01 的通道，本票只消费：读口按**存活实例** + ``source_owner`` 判，不另写
    一套"附随技能还在不在"。**持有者**自己的座位级失效不在这儿：它够不着附随技能
    （用户 2026-12-19 裁定，shan-caiwenji 票 02 §0），池子照旧开口。
    """
    state = _state(source_hand=_slashes(1))
    assert borrowed_hand_cards(state, 1) != ()

    state.player(1).suppressed_skills.append(
        SkillSuppression(skill_id="test.borrowed.suppressor")
    )
    assert borrowed_hand_cards(state, 1) != (), "持有者的座位级失效不命中附随技能"
    state.player(1).suppressed_skills.clear()

    state.player(0).suppressed_skills.append(
        SkillSuppression(skill_id="test.borrowed.suppressor")
    )
    assert borrowed_hand_cards(state, 1) == (), "源头 A 失效 ⇒ B 同步无效、不开口"
    state.player(0).suppressed_skills.clear()

    state.player(1).lost_skills.append(BORROW)
    assert borrowed_hand_cards(state, 1) == (), "B 单独失去"
    state.player(1).lost_skills.clear()

    state.player(0).lost_skills.append(MAIN)
    assert borrowed_hand_cards(state, 1) == (), "来源失去 A ⇒ B 失去"
    state.player(0).lost_skills.clear()

    state.player(0).alive = False
    assert borrowed_hand_cards(state, 1) == (), "来源座位阵亡"
    state.player(0).alive = True

    state.attached_skills.clear()
    assert borrowed_hand_cards(state, 1) == (), "记录被清（到期 / detach）⇒ B 失去"


def test_the_readers_are_pure(borrowed_world) -> None:
    """纯读：不搬牌、不消耗随机数、不改任何状态（候选 / 投影 / AI 会反复调它）。"""
    state = _state(source_hand=_slashes(2))
    before = state.model_dump(mode="json")
    borrowed_hand_cards(state, 1)
    borrowed_hand_groups(state, 1)
    assert state.model_dump(mode="json") == before


def test_the_record_expiry_empties_the_pool(borrowed_world) -> None:
    """到期 = 01 的引擎记录管：到目标座位的 ``TURN_START`` 后池为空（不靠主技能钩子）。"""
    state = _state(source_hand=_slashes(1))
    engine = Engine.from_state(state, seed=11)
    assert engine.attach_skill(
        1, BORROW, source_skill_id=MAIN, expires_on_turn_start_of=1
    ), "前提：合成附随技能挂得上（B 在 A 的声明里）"
    assert borrowed_hand_cards(state, 1) == _slashes(1)

    run_until(
        engine,
        [RecordingPlayer(), RecordingPlayer()],
        lambda host: host.state.turn_seq >= 2,
    )
    assert state.turn_seq == 2, "座位 1 的回合开始"
    assert not state.attached_skills, "到期座位开始回合 ⇒ 记录被 sweep 清掉"
    assert borrowed_hand_cards(state, 1) == ()


# ---------------------------------------------------------------------------
# ② 消费点：四条来源、同一条过滤链
# ---------------------------------------------------------------------------


def test_the_candidate_pool_orders_the_four_sources(borrowed_world) -> None:
    """``_usable_hand`` 的顺序 = 手牌 → 手牌等价区 → **借来的手牌** → 牌堆顶（票面 §3.2）。"""
    own, zone_card, borrowed = (
        _slashes(2)[0],
        cards_of_type(PACK, "peach")[0],
        _slashes(2)[1],
    )
    top = _slashes(3)[2]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(own,)),
            SeatSpec(),
            SeatSpec(hand=(borrowed,)),
            SeatSpec(),
        ],
        deck=(top, *deck_excluding(PACK, own, zone_card, borrowed, top)),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    state.player(0).granted_skills.extend((DECK_TOP, ZONE))
    state.player(2).granted_skills.append(MAIN)
    state.attached_skills.append(
        AttachedGrant(holder=0, skill_id=BORROW, source_owner=2, source_skill_id=MAIN)
    )
    state.player(0).hero_cards[hero_card_zone_key(0, ZONE)] = HeroCardZone(
        skill_id=ZONE, owner=0, cards=[zone_card]
    )

    pool = [
        card.card_id for card in _usable_hand(state, 0, UseContext.PLAY_PHASE)
    ]
    assert pool == [own, zone_card, borrowed, top]


def test_the_borrowed_card_walks_the_same_filter_chain(borrowed_world) -> None:
    """同一张牌：出牌阶段不可用（【闪】）⇒ 不进池；【闪】响应窗口 ⇒ 进候选（同一条闸门）。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    state = _state(source_hand=(dodge,))

    assert all(
        card.card_id != dodge
        for card in _usable_hand(state, 1, UseContext.PLAY_PHASE)
    ), "【闪】在出牌阶段不可用 ⇒ 四条来源一起被过滤"
    assert dodge in [
        card.card_id for card in _required_hand(state, 1, "dodge")
    ], "响应窗口（_hand_like_sources）从借来的手牌取牌"


# ---------------------------------------------------------------------------
# ③ 归属：用掉时从来源手牌离场，owner / actor 分离，不是手牌
# ---------------------------------------------------------------------------


def _drive_borrowed_use(engine: Engine, card_id: int) -> tuple[int, ...] | None:
    """跑到持有者（座位 1）的出牌阶段，提交"用那张借来的牌"。

    返回**提交那一刻**持有者的手牌（``None`` = 没走到出牌阶段）：用它断言"用掉前后
    持有者的手牌一张不多一张不少"。
    """
    for _ in range(4000):
        query = engine.pending
        if query is None:
            engine._step()
            if engine.finished:
                return False
            continue
        if query.kind == QueryKind.PLAY_PHASE and query.actor == 1:
            action = next(
                (
                    candidate
                    for candidate in query.legal_actions
                    if isinstance(candidate, UseCard)
                    and candidate.card.card_id == card_id
                ),
                None,
            )
            assert action is not None, "借来的牌必须出现在持有者的出牌阶段候选里"
            snapshot = tuple(int(card_id) for card_id in engine.state.player(1).hand)
            engine.submit(action)
            return snapshot
        for candidate in query.legal_actions:
            if getattr(candidate, "kind", "") == "EndPhase":
                engine.submit(candidate)
                break
            if getattr(candidate, "kind", "") == "Pass":
                engine.submit(candidate)
                break
        else:
            engine.submit(query.legal_actions[0])
    return None  # pragma: no cover - 构造局面失效


def test_using_a_borrowed_card_moves_it_out_of_the_source_hand(borrowed_world) -> None:
    """端到端：持有者用来源的【杀】⇒ 来源手牌 −1、持有者手牌不变；``owner`` / ``actor`` 分离。

    ``from_hand`` 帧戳不置（票面 §3.3）：判据是**使用者**的手牌区，这张牌不在里面。
    """
    slash = _slashes(1)[0]
    state = _state(source_hand=(slash,))
    # 先手 = 座位 1（持有者），他会在摸牌阶段摸两张；来源座位的【杀】始终在**来源**手里。
    state.rule_config = RuleConfig(player_count=2, first_seat=1)
    engine = Engine.from_state(state, seed=5)

    hand_before = _drive_borrowed_use(engine, slash)
    assert hand_before is not None, "没走到持有者的出牌阶段（构造局面失效）"
    for _ in range(400):
        if slash not in engine.state.player(0).hand:
            break
        if engine.pending is not None:
            engine.submit(engine.pending.legal_actions[-1])
        else:
            engine._step()

    assert slash not in engine.state.player(0).hand, "用掉时从**来源**手牌离场"
    assert slash not in engine.state.player(1).hand, "借来的牌没有进持有者的手牌"
    assert tuple(engine.state.player(1).hand) == hand_before, (
        "用掉前后持有者的手牌一张不多一张不少（借来的牌不占他的手牌数 / 上限）"
    )
    assert discard_count(engine.state, engine.state.player(1)) <= hand_limit(
        engine.state, engine.state.player(1)
    )

    moves = [
        record
        for record in engine.records
        if record.kind == "delta"
        and getattr(record, "delta_type", "") == "card_move"
        and slash in [int(card.card_id) for card in record.cards]
    ]
    assert moves, "用掉借来的牌要落一条 card_move"
    first = moves[0]
    assert first.from_zone == ZoneRef(Zone.HAND, 0), "``from_zone`` 记**来源座位**的手牌区"
    assert first.to_zone == ZoneRef(Zone.PROCESSING), "使用链把牌搬进处理区"
    assert first.owner == 0, "搬牌归属 = 来源座位（票面 §3.3）"


def test_the_two_ends_each_trigger_once(borrowed_world) -> None:
    """来源的「失去牌后」与持有者的「使用牌后」各触发一次，且 actor = 持有者。"""
    probe = borrowed_world
    slash = _slashes(1)[0]
    state = _state(source_hand=(slash,))
    state.rule_config = RuleConfig(player_count=2, first_seat=1)
    engine = Engine.from_state(state, seed=5)
    assert _drive_borrowed_use(engine, slash) is not None
    # 「失去牌后」在**牌离手那一刻**派发（用户 2026-12-19 裁定，`b0478e4` 起），比同一条
    # 使用链里的 ``USE_ON_USE`` 更早 ⇒ 不能一见 ``lost`` 就收兵，否则永远看不到持有者那一侧。
    # 两个探针都到齐再停（各触发一次仍是下面的断言判据）。
    for _ in range(400):
        both_ends = any(
            slash in item["cards"] for item in probe["lost"]
        ) and any(item["source"] == 1 for item in probe["used"])
        if both_ends:
            break
        if engine.pending is not None:
            engine.submit(engine.pending.legal_actions[-1])
        else:
            engine._step()

    lost = [item for item in probe["lost"] if slash in item["cards"]]
    assert lost, "来源座位的「失去牌后」必须触发（按 from_zone.seat 判，不看 owner 由谁写）"
    assert lost[0]["owner"] == 0 and lost[0]["actor"] == 1, (
        "MOVE_AFTER 载荷：owner = 来源座位、actor = 使用者"
    )

    used = [item for item in probe["used"] if item["source"] == 1]
    assert used, "持有者的「使用牌后」必须触发（USE 帧的 source 是他）"
    assert used[0]["skill_owner"] == 1, "触发用的是附随技能 B（持有者 = 座位 1）"
    assert used[0]["skill_source_owner"] == 0, "效果里的「你」仍是来源技能 A 的持有者"


def test_the_borrowed_card_is_not_a_hand_card(borrowed_world) -> None:
    """**不是手牌**：``from_hand`` 判据答 False，持有者手牌区里没有它。"""
    slash = _slashes(1)[0]
    peach = cards_of_type(PACK, "peach")[0]
    state = _state(source_hand=(slash,), holder_hand=(peach,))
    card = state.card(slash)
    assert _card_from_hand(state, 1, card) is False
    assert slash not in state.player(1).hand
    assert hand_count(state, state.player(1)) == 1, "持有者只有自己那张【桃】，借来的不计数"
    assert hand_limit(state, state.player(1)) == state.player(1).hp
    assert discard_count(state, state.player(1)) <= 0, "弃牌阶段不读借来的牌"


# ---------------------------------------------------------------------------
# ④ 自见：PlayerView / 网页载荷只给持有者
# ---------------------------------------------------------------------------


def test_the_view_gives_the_borrowed_hand_only_to_the_holder(borrowed_world) -> None:
    """``PlayerView.borrowed_hand`` 是**自见面**：持有者拿到牌面，别人拿到空元组。"""
    hand = _slashes(2)
    state = _state(source_hand=hand, seats=4)

    mine = project(state, 1)
    assert tuple(card.card_id for card in mine.borrowed_hand) == hand
    assert project(state, 0).borrowed_hand == (), "来源座位自己的视角里没有这一格"
    assert project(state, 2).borrowed_hand == (), "第三座位也看不到"


def test_the_web_payload_is_holder_only(borrowed_world) -> None:
    """网页载荷同一条裁法：非持有者拿到 ``null``（牌面根本不出服务端）。"""
    import sys

    sys.path.insert(0, "tools")
    from sgs_web.projection import seat_borrowed_hand

    hand = _slashes(2)
    state = _state(source_hand=hand)
    session = SimpleNamespace(engine=SimpleNamespace(state=state))

    owner = seat_borrowed_hand(session, 1, viewer=1)
    assert owner is not None and len(owner) == 1
    entry = owner[0]
    assert entry["skill_id"] == BORROW
    assert entry["source"] == 0, "逐来源一条：来源座位随载荷下发（有读取方 = 额外手牌区标签）"
    assert entry["count"] == len(hand)
    assert entry["hand_equivalent"] is True, "借来的牌恒可当手牌用 ⇒ 额外手牌区开口"
    assert [card["card_id"] for card in entry["cards"]] == list(hand)
    assert entry["cards"] and "card_id" in entry["cards"][0], "牌面走同一份 card_payload 契约"

    assert seat_borrowed_hand(session, 1, viewer=0) is None, "别人拿不到牌面（不是发过去再藏）"
    assert seat_borrowed_hand(session, 0, viewer=1) is None, "来源座位不是持有者"


# ---------------------------------------------------------------------------
# ⑤ AI：读点 = 读；牌面进"已出现"；普通出牌打分能用
# ---------------------------------------------------------------------------


def test_the_ai_sees_the_borrowed_card_and_can_use_it(borrowed_world) -> None:
    """持有者（AI）的视图里有借来的牌，普通出牌打分因此直接用它当候选。"""
    slash = _slashes(1)[0]
    state = _state(source_hand=(slash,))
    view = project(state, 1)

    assert tuple(card.card_id for card in view.borrowed_hand) == (slash,)
    faces = {card.card_id for card in heuristic_scoring._visible_card_faces(view)}
    assert slash in faces, "借来的牌进「已出现的牌」（持有者看得见 ⇒ 未知池变小）"
    assert heuristic_scoring._conserved_card_count(view) == len(PACK.deck.cards), (
        "守恒量不重复计：这几张仍按来源座位的 hand_count 算"
    )

    actions = legal_actions_for(state, 1, QueryKind.PLAY_PHASE, answers_seq=1)
    query = PlayPhaseQuery(
        seq=1,
        actor=1,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段。",
        legal_actions=tuple(actions),
        view=view,
    )
    action = HeuristicPlayer(ai_stream(7, 1)).respond(query)
    assert isinstance(action, UseCard) and action.card.card_id == slash, (
        "手里 0 张、借来的那张是唯一的伤害牌 ⇒ AI 直接用它"
    )

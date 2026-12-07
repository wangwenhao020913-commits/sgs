"""锋·司马懿 票 02：**牌堆顶的可视 / 可消费源区**（``SkillDef.deck_top``）。

用户 2026-12-07 签字的口径（票面 `.scratch/feng-simayi/issues/02-c1-deck-top-consumable.md`）：

- **可见 ≠ 观看**（``GLOSSARY.md`` 的「观看牌堆顶」是逐次授予）：本特性是**常驻派生面**；
- **可用 ≠ 手牌**（Q1 = A）：用掉的那张从牌堆顶离场、不入手牌——手牌数 / 上限 / 弃牌阶段 /
  拆顺 / ``from_hand`` 帧戳都不变，也**不算**"使用 / 打出手牌"；
- **自见**（Q2 / Q22）：牌面只给持有者（``PlayerView.deck_top`` / 网页 ``players[].deck_top``），
  别的座位拿到空元组 / ``null``；
- **AI 同权**（Q3 = A）：读点表登记 ``PlayerView.deck_top``。

本文件钉框架本身（首个真实载体 = 【鹰视】，见票 01）。
"""

from __future__ import annotations

from types import MappingProxyType, SimpleNamespace

import pytest

from sgs.data import RuleConfig, load_content_pack
from sgs.effects import CarrierKind, deck_top_cards, deck_top_playable_cards, legal_actions_for
from sgs.effects.actions import _uses_hand_card, check_usable
from sgs.skills import CATALOG, SkillDef
from sgs.skills import catalog as catalog_module
from sgs.state import QueryKind, SkillSuppression, UseCard, Zone, project
from sgs.state.protocol import PlayerView

from support import SeatSpec, build_state, deck_excluding

PACK = load_content_pack(deck_profile="standard_108")

DECK_TOP = "hero.fake_alpha.yingshi"
"""合成的牌堆顶载体（真载体 = 03 票后的锋·司马懿【鹰视】）。"""


def _resolver(visible_by_level: dict[int, tuple[int, int]]):
    """按**等级**回答 ``(可见, 可用)`` 的纯函数（与真实技能同一形状）。"""

    def resolve(state, seat: int) -> tuple[int, int]:
        level = int(state.player(seat).skill_levels.get(DECK_TOP, 1))
        return visible_by_level.get(level, (0, 0))

    return resolve


def _deck_skill(*, visible: int = 1, playable: int = 0, by_level=None) -> SkillDef:
    return SkillDef(
        skill_id=DECK_TOP,
        locked=False,
        carrier=CarrierKind.HERO,
        deck_top=_resolver(by_level or {1: (visible, playable)}),
    )


@pytest.fixture
def deck_catalog(monkeypatch: pytest.MonkeyPatch):
    """把合成的牌堆顶定义注入 ``CATALOG``（缓存按表对象身份整批失效）。"""
    def install(definition: SkillDef) -> None:
        monkeypatch.setattr(
            catalog_module, "CATALOG", MappingProxyType({**CATALOG, DECK_TOP: definition})
        )

    install(_deck_skill(visible=1, playable=1, by_level={1: (1, 0), 2: (1, 1), 3: (2, 2)}))
    return install


def _state(*, hands=((), ()), granted=((0, DECK_TOP),), turn_seat: int = 0):
    used = [card for hand in hands for card in hand]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=tuple(hands[0])),
            SeatSpec(hand=tuple(hands[1])),
        ],
        deck=deck_excluding(PACK, *used),
        turn_seat=turn_seat,
        rule_config=RuleConfig(player_count=2),
    )
    for seat, skill_id in granted:
        state.player(seat).granted_skills.append(skill_id)
    return state


# ---------------------------------------------------------------------------
# ① 读口：声明 + 存活实例 + 等级现算 + 夹取
# ---------------------------------------------------------------------------


def test_the_readers_are_empty_without_a_declaration() -> None:
    """没有载体 ⇒ 两个读口恒空（既有对局逐字节不变的那条保证）。"""
    state = _state(granted=())
    assert deck_top_cards(state, 0) == ()
    assert deck_top_playable_cards(state, 0) == ()


def test_the_readers_follow_the_level_and_clamp_playable_to_visible(deck_catalog) -> None:
    """可见 / 可用张数按**当前等级**现算；可用张数被夹到可见张数以内。"""
    state = _state()
    top_two = tuple(state.deck[:2])

    assert deck_top_cards(state, 0) == top_two[:1], "1 级：只可见 1 张"
    assert deck_top_playable_cards(state, 0) == (), "1 级：看不见也用不了"

    state.player(0).skill_levels[DECK_TOP] = 2
    assert deck_top_cards(state, 0) == top_two[:1], "2 级：仍只可见 1 张"
    assert deck_top_playable_cards(state, 0) == top_two[:1], "2 级：这 1 张可用"

    state.player(0).skill_levels[DECK_TOP] = 3
    assert deck_top_cards(state, 0) == top_two, "3 级：牌堆顶两张都可见"
    assert deck_top_playable_cards(state, 0) == top_two, "3 级：两张都可用"


def test_a_playable_count_above_the_visible_count_is_clamped(deck_catalog) -> None:
    """声明写得越界（可用 > 可见）⇒ 读口夹掉，绝不让玩家用到看不见的牌。"""
    deck_catalog(_deck_skill(by_level={1: (1, 3)}))
    state = _state()
    assert deck_top_cards(state, 0) == tuple(state.deck[:1])
    assert deck_top_playable_cards(state, 0) == tuple(state.deck[:1])


def test_a_suppressed_or_lost_skill_gives_nothing(deck_catalog) -> None:
    """失效 / 失去 ⇒ 不可见也不用（与 :func:`~sgs.effects.hand_like_cards` 同一条判据）。"""
    state = _state()
    state.player(0).skill_levels[DECK_TOP] = 3
    assert deck_top_playable_cards(state, 0) != ()

    state.player(0).suppressed_skills.append(SkillSuppression(skill_id="hero.fake.suppressor"))
    assert deck_top_cards(state, 0) == (), "失效 ⇒ 不可见"
    assert deck_top_playable_cards(state, 0) == (), "失效 ⇒ 不可用"

    state.player(0).suppressed_skills.clear()
    state.player(0).granted_skills.clear()  # 失去
    assert deck_top_cards(state, 0) == (), "失去 ⇒ 没有实例"
    assert deck_top_playable_cards(state, 0) == ()


def test_the_readers_are_pure(deck_catalog) -> None:
    """纯读：不搬牌、不消耗随机数、不改任何状态（它会被候选 / 投影 / AI 反复调用）。"""
    state = _state()
    state.player(0).skill_levels[DECK_TOP] = 3
    before = state.model_dump(mode="json")
    deck_top_cards(state, 0)
    deck_top_playable_cards(state, 0)
    assert state.model_dump(mode="json") == before


# ---------------------------------------------------------------------------
# ② 消费点：出牌阶段候选 + 不是手牌
# ---------------------------------------------------------------------------


def test_the_deck_top_card_is_a_play_phase_candidate(deck_catalog) -> None:
    """出牌阶段候选里出现"用牌堆顶那张"——玩家 / AI 因此点得到它。"""
    state = _state()
    state.player(0).skill_levels[DECK_TOP] = 2
    top = state.deck[0]
    actions = legal_actions_for(state, 0, QueryKind.PLAY_PHASE, answers_seq=0)
    uses = [a for a in actions if isinstance(a, UseCard) and a.card.card_id == top]
    assert uses, "牌堆顶那张应作为 UseCard 出现在出牌阶段候选里"


def test_the_deck_top_card_is_not_a_hand_card(deck_catalog) -> None:
    """**不是手牌**（Q1 = A）：``from_hand`` / 手牌计数 / 手牌禁令都不认它。"""
    state = _state()
    state.player(0).skill_levels[DECK_TOP] = 2
    top = state.deck[0]
    action = next(
        a
        for a in legal_actions_for(state, 0, QueryKind.PLAY_PHASE, answers_seq=0)
        if isinstance(a, UseCard) and a.card.card_id == top
    )
    assert _uses_hand_card(state, 0, action) is False, "它不在手牌区 ⇒ 不算使用手牌"
    assert not state.player(0).hand, "它没有进手牌"


def test_check_usable_answers_for_the_deck_top_card(deck_catalog) -> None:
    """``check_usable``（置灰判据）对牌堆顶那张照常回答"能不能用"。"""
    state = _state()
    state.player(0).skill_levels[DECK_TOP] = 2
    card = state.card(state.deck[0])
    assert isinstance(check_usable(state, 0, card), bool)


# ---------------------------------------------------------------------------
# ③ 自见：PlayerView / 网页载荷只给持有者
# ---------------------------------------------------------------------------


def test_the_view_gives_the_deck_top_only_to_its_owner(deck_catalog) -> None:
    """``PlayerView.deck_top`` 是**自见面**：持有者拿到牌面，别人拿到空元组。"""
    state = _state(granted=((0, DECK_TOP),))
    state.player(0).skill_levels[DECK_TOP] = 3

    mine = project(state, 0)
    assert isinstance(mine, PlayerView)
    assert tuple(card.card_id for card in mine.deck_top) == tuple(state.deck[:2]), (
        "持有者（3 级）拿到牌堆顶两张"
    )
    assert project(state, 1).deck_top == (), "别人的视角里没有牌堆顶的牌面"


def test_the_web_payload_is_owner_only(deck_catalog) -> None:
    """网页载荷同一条裁法：非持有者拿到 ``null``（牌面根本不出服务端）。"""
    import sys

    sys.path.insert(0, "tools")
    from sgs_web.projection import seat_deck_top

    state = _state()
    state.player(0).skill_levels[DECK_TOP] = 2
    session = SimpleNamespace(engine=SimpleNamespace(state=state))

    owner = seat_deck_top(session, 0, viewer=0)
    assert owner is not None
    assert owner["skill_id"] == DECK_TOP
    assert owner["count"] == 1
    assert owner["hand_equivalent"] is True, "2 级可当手牌用 ⇒ 服务端给额外手牌区开口"
    assert owner["cards"] and "card_id" in owner["cards"][0], "牌面走同一份 card_payload 契约"

    assert seat_deck_top(session, 0, viewer=1) is None, "别人拿不到牌面（不是发过去再藏）"

    state.player(0).skill_levels[DECK_TOP] = 1
    level_one = seat_deck_top(session, 0, viewer=0)
    assert level_one is not None and "hand_equivalent" not in level_one, (
        "1 级只有可见、没有可用 ⇒ 不进额外手牌区（但仍画武将块那一行）"
    )


def test_the_deck_top_cards_stay_in_the_deck_and_are_not_counted_as_hand(deck_catalog) -> None:
    """它仍在牌堆里（``deck_count`` 已含它）⇒ 不能算进"已出现的牌"，否则记牌重复计。"""
    from sgs.agents import heuristic

    state = _state()
    state.player(0).skill_levels[DECK_TOP] = 3
    view = project(state, 0)
    faces = heuristic._visible_card_faces(view)
    ids = {card.card_id for card in faces}
    assert not (ids & {card.card_id for card in view.deck_top}), (
        "牌堆顶的牌不进 _visible_card_faces（它们还在 deck_count 里）"
    )


def test_using_the_deck_top_card_consumes_it_from_the_deck(deck_catalog) -> None:
    """端到端：从牌堆顶"当手牌"打出那张牌 ⇒ 它**离开牌堆**，且没有进过手牌区。

    候选生成只证明"点得到"；这一条证明"点下去真的用掉"（``DECK → PROCESSING`` 的唯一搬牌
    路径）。用掉的是一张【杀】：目标座位由引擎按常规规则给出。
    """
    from sgs.engine.game import Engine
    from support import cards_of_type

    pack = PACK
    slash = cards_of_type(pack, "slash")[0]
    # 构造局面已带手牌（``from_state`` 不再发起始手牌）；座位 0 的摸牌阶段摸 2 张 ⇒ 那张【杀】
    # 放在牌堆第 3 张，出牌阶段开始时恰好是牌堆顶（否则它会被摸进手牌，测的就不是"从牌堆顶用"）。
    rest = list(deck_excluding(pack, slash))
    deck = tuple(rest[:2]) + (slash,) + tuple(rest[2:])
    state = build_state(
        pack=pack,
        seats=[SeatSpec(), SeatSpec()],
        deck=deck,
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=3)
    engine.grant_skill(0, DECK_TOP)
    engine.state.player(0).skill_levels[DECK_TOP] = 2

    used = False
    for _ in range(4000):
        query = engine.pending
        if query is None:
            engine._step()
            if engine.finished:
                break
            continue
        if query.kind == QueryKind.PLAY_PHASE and query.actor == 0:
            try:
                action = next(
                    a
                    for a in query.legal_actions
                    if isinstance(a, UseCard) and a.card.card_id == slash
                )
            except StopIteration:  # pragma: no cover - 候选应恒在
                raise AssertionError("出牌阶段候选里没有牌堆顶那张【杀】")
            engine.submit(action)
            used = True
            # 提交后继续推进：使用帧的"手牌 → 处理区"那一步在后续 ``_step`` 里跑。
            for _ in range(200):
                if slash not in engine.state.deck:
                    break
                if engine.pending is not None:
                    engine.submit(_pass_or_end(engine.pending))
                else:
                    engine._step()
            break
        engine.submit(_pass_or_end(query))

    assert used, "没走到出牌阶段（构造局面失效）"
    assert slash not in engine.state.deck, "用掉的那张必须离开牌堆"
    assert slash not in engine.state.player(0).hand, "它没有进过手牌"


def _pass_or_end(query):
    """脚本应答：能结束阶段就结束阶段，能放弃就放弃，否则取第一个合法项。"""
    from sgs.state import EndPhase, Pass

    for action in query.legal_actions:
        if isinstance(action, EndPhase):
            return action
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    return query.legal_actions[0]


def test_the_deck_top_card_is_a_response_window_source(deck_catalog) -> None:
    """响应窗口（【闪】/ 万箭 / 南蛮 / 决斗 / 借刀 / 无懈 / 求桃）也从牌堆顶取牌。

    实机报障（用户 2026-12-07）：二级【鹰视】时牌堆顶那张在出牌阶段能点，却**挡不住**
    南蛮 / 【杀】。根因 = 五扇窗口走 `_required_hand` / `_required_cards` 的
    ``extra_cards``，而那里只并了手牌等价区。本用例直接钉**共用的那道闸门**。
    """
    from sgs.effects.actions import _required_hand

    state = _state()
    state.player(0).skill_levels[DECK_TOP] = 2
    # 把牌堆顶做成一张【闪】（从全副牌里挑一张，其余按序跟上）
    pack = PACK
    dodge = next(
        index for index, card in enumerate(pack.deck.cards) if card.type == "dodge"
    )
    rest = [card_id for card_id in range(len(pack.deck.cards)) if card_id != dodge]
    state.deck = [dodge, *rest]
    assert _required_hand(state, 0, "dodge") and _required_hand(state, 0, "dodge")[-1].card_id == dodge, (
        "牌堆顶的【闪】必须进【闪】窗口的候选"
    )


def test_the_deck_top_card_can_be_a_conversion_source(deck_catalog) -> None:
    """丈八蛇矛「两张手牌当【杀】」：牌堆顶"如手牌般"的那张也能当来源。

    用户 2026-12-07 报障：二级【鹰视】时牌堆顶那张在出牌阶段能单独用，但**当不了**蛇矛的
    转化来源。判据与 `_usable_hand` 同一条：`deck_top_playable_cards` 必须并进转化源池
    （蛇矛 / H 族转化 / "提供一张 B"）。
    """
    from sgs.data import RuleConfig
    from sgs.skills import CATALOG
    from sgs.state import QueryKind, UseCard

    from support import SeatSpec, build_state, deck_excluding

    pack = PACK
    equip_id = next(
        index for index, card in enumerate(pack.deck.cards) if card.type == "serpent_spear"
    )
    hand_id = next(
        index for index, card in enumerate(pack.deck.cards) if card.type == "peach"
    )
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hero="feng_simayi", equip=(equip_id,), hand=(hand_id,)), SeatSpec()],
        deck=deck_excluding(pack, equip_id, hand_id),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    state.player(0).granted_skills.append(DECK_TOP)
    state.player(0).skill_levels[DECK_TOP] = 3
    top = state.deck[0]
    actions = legal_actions_for(state, 0, QueryKind.PLAY_PHASE, answers_seq=0)
    sources = [
        tuple(int(card_id) for card_id in action.card.virtual_sources)
        for action in actions
        if isinstance(action, UseCard) and action.card.virtual_sources
    ]
    assert any(top in group for group in sources), (
        "牌堆顶那张必须能进蛇矛的转化来源组（与手牌同一条判据）"
    )
    assert CATALOG["equip.serpent_spear"].virtual_type_ids, "蛇矛的虚拟牌名声明在这里"


def test_a_hand_plus_deck_top_serpent_spear_slash_actually_moves(deck_catalog) -> None:
    """端到端：蛇矛的两张来源**跨区**（一张手牌 + 一张牌堆顶）时也要真的能搬牌。

    用户 2026-12-07 报障：取 1 张鹰视牌 + 1 张手牌当【杀】，报
    ``取增量失败：一次 move_card 只能有一个来源区域``。根因 = 使用链用**一条**移动搬全部
    来源实体牌（手牌 / 牌堆顶是两个区 ⇒ ``move_card`` 直接拒绝）。修法 = 引擎
    ``_move_virtual_sources`` 按**当前所在区**分组、逐组搬（同区来源仍是一组 ⇒ 旧记录不变）。
    """
    from sgs.engine.game import Engine
    from sgs.state import ActivateSkill
    from sgs.timing import Timing
    from support import PassPlayer, cards_of_type, run_queries

    spear = cards_of_type(PACK, "serpent_spear")[0]
    hand_card = cards_of_type(PACK, "peach")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(hand_card,), equip=(spear,)), SeatSpec()],
        deck=tuple(deck_excluding(PACK, spear, hand_card)),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=2)
    engine.grant_skill(0, DECK_TOP)
    engine.state.player(0).skill_levels[DECK_TOP] = 3

    class _Owner:
        """座位 0：出牌阶段用蛇矛把「手牌 + 牌堆顶」两张当【杀】；其余取最小合法项。"""

        activated = False
        top: int | None = None

        def respond(self, query):
            if query.kind == QueryKind.PLAY_PHASE:
                steps = query.transform_preactivations.get("equip.serpent_spear")
                if steps:
                    top = deck_top_playable_cards(engine.state, 0)[0]
                    self.top = int(top)
                    target = str(steps[1].pool[0].options[0]).removeprefix("seat:")
                    self.activated = True
                    return ActivateSkill(
                        skill_id="equip.serpent_spear",
                        picks=(hand_card, top),
                        choices=(f"seat:{target}",),
                        answers_seq=query.seq,
                    )
            return _pass_or_end(query)

    owner = _Owner()
    run_queries(
        engine,
        [owner, PassPlayer()],
        lambda e: any(
            record.kind == "timing" and record.timing is Timing.DAMAGE_END
            for record in e.records
        ),
    )

    assert owner.activated, "没走到「用蛇矛转化」这一步（构造局面失效）"
    assert hand_card not in engine.state.player(0).hand, "手牌那张离开了手牌区"
    moves = [
        [int(card.card_id) for card in record.cards]
        for record in engine.records
        if record.kind == "delta" and getattr(record, "delta_type", "") == "card_move"
    ]
    assert hand_card != owner.top, "两张来源必须来自不同区（这正是报障的排法）"
    assert [hand_card] in moves, "手牌那张各自一条 card_move（来源区不同 ⇒ 两条）"
    assert [owner.top] in moves, "牌堆顶那张也各自一条 card_move"
    assert owner.top not in engine.state.deck, "牌堆顶那张真的离开了牌堆"
    assert engine.state.player(1).hp == 3, "前置：这次转化【杀】真的命中了"

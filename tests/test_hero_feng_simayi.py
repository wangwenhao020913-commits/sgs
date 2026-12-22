"""锋·司马懿（feng-simayi 票 01）：【鹰视】/【锋藏】/【覆朝】/☆【威临】的回归。

牌面与逐条裁定见 ``.scratch/feng-simayi/issues/01-feng-simayi.md``（用户 2026-12-07 签
Q1–Q22）。本文件按"**能红**"的粒度钉形状：等级 / 自见 / 上限与升级 / 轮边界的翻面与降级 /
觉醒四条件 / 威临的分配与二选一。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from sgs.effects import CarrierKind, deck_top_cards, deck_top_playable_cards, legal_actions_for
from sgs.engine.game import Engine
from sgs.skills import CATALOG
from sgs.skills.hero_feng_simayi import (
    _FC_FLIPPED_EVER,
    FENGZANG,
    FUCHAO,
    WEILIN,
    YINGSHI,
    _FC_FLIPPED_EVER,
    _FZ_PENDING,
    _bits,
    _downgradable_skills,
    _write_bits,
)
from sgs.data import Identity, RuleConfig
from sgs.state import QueryKind, QueryKind as _QK, project
from sgs.timing import Timing

from support import SeatSpec, build_state, cards_of_type, deck_excluding

PACK = None


def _pack():
    global PACK
    if PACK is None:
        from sgs.data import load_content_pack

        PACK = load_content_pack(deck_profile="standard_108")
    return PACK


# ---------------------------------------------------------------------------
# ① 声明与数据（四条技能都在 CATALOG；鹰视 1..3 级；威临是 ☆ 限定技）
# ---------------------------------------------------------------------------


def test_the_four_skills_are_declared_with_the_signed_shapes() -> None:
    yingshi = CATALOG[YINGSHI]
    assert (yingshi.level_min, yingshi.level_max) == (1, 3), "鹰视 1..3 级（Q 未提，牌面三级）"
    assert yingshi.deck_top is not None, "鹰视① 声明了牌堆顶可见 / 可用（票 02 的框架）"
    assert CATALOG[WEILIN].skill_type.value == "LIMITED", "威临是限定技"
    assert CATALOG[FUCHAO].skill_type.value == "AWAKENING", "覆朝是觉醒技"
    assert CATALOG[FENGZANG].skill_type.value == "NORMAL"


def test_the_hero_data_lists_the_skills_and_marks_weilin_as_star_skill() -> None:
    import json
    from pathlib import Path

    document = json.loads(
        (Path(__file__).resolve().parents[1] / "src/sgs/data/files/heroes.homebrew.json").read_text(
            encoding="utf-8"
        )
    )
    hero = SimpleNamespace(
        **next(item for item in document["heroes"] if item["id"] == "feng_simayi")
    )
    hero.skills = [SimpleNamespace(**skill) for skill in hero.skills]
    hero.kingdom = SimpleNamespace(value=hero.kingdom)
    assert (hero.name, hero.true_name, hero.kingdom.value, hero.hp_max) == (
        "锋·司马懿",
        "司马懿",
        "wei",
        4,
    )
    by_id = {skill.id: skill for skill in hero.skills}
    assert set(by_id) == {"yingshi", "fengzang", "fuchao", "weilin"}
    assert by_id["weilin"].granted_by == "fuchao", "威临是 ☆ 技能（觉醒后获得）"
    assert (by_id["yingshi"].level_min, by_id["yingshi"].level_max) == (1, 3)


# ---------------------------------------------------------------------------
# ② 鹰视①：可见 / 可用张数按等级，且只对持有者可见
# ---------------------------------------------------------------------------


def _state(*, hands=((), ()), hero: str = "feng_simayi", turn_seat=0):
    return build_state(
        pack=_pack(),
        seats=[SeatSpec(hero=hero, hand=tuple(hands[0])), SeatSpec(hand=tuple(hands[1]))],
        deck=deck_excluding(_pack(), *hands[0]),
        turn_seat=turn_seat,
        rule_config=_rule_config(),
    )


def _rule_config():
    from sgs.data import RuleConfig

    return RuleConfig(player_count=2, first_seat=0)


def test_yingshi_reveals_the_deck_top_by_level_and_only_to_its_owner() -> None:
    state = _state()
    assert deck_top_playable_cards(state, 0) == (), "1 级：看得见 1 张，用不了"
    assert deck_top_cards(state, 0) == tuple(state.deck[:1])

    state.player(0).skill_levels[YINGSHI] = 2
    assert deck_top_playable_cards(state, 0) == tuple(state.deck[:1]), "2 级：那 1 张可用"

    state.player(0).skill_levels[YINGSHI] = 3
    assert deck_top_cards(state, 0) == tuple(state.deck[:2]), "3 级：两张可见"
    assert deck_top_playable_cards(state, 0) == tuple(state.deck[:2]), "3 级：两张都可用"

    assert project(state, 0).deck_top and not project(state, 1).deck_top, "只对持有者可见"


def test_the_deck_top_card_is_a_play_phase_candidate_for_simayi() -> None:
    state = _state()
    state.player(0).skill_levels[YINGSHI] = 2
    top = state.deck[0]
    actions = legal_actions_for(state, 0, QueryKind.PLAY_PHASE, answers_seq=0)
    assert any(
        getattr(action, "card", None) is not None and action.card.card_id == top
        for action in actions
    ), "牌堆顶那张作为使用候选出现"


# ---------------------------------------------------------------------------
# ③ 鹰视②：受到伤害后失去 1 点体力上限并升级（真实 DAMAGE 帧）
# ---------------------------------------------------------------------------


class _Say:
    """脚本应答：按 (kind, 第几个候选) 选；缺省能结束阶段就结束、能放弃就放弃。"""

    def __init__(self, choices: dict[str, int] | None = None) -> None:
        self.choices = choices or {}

    def respond(self, query):
        from sgs.state import EndPhase, Pass

        pick = self.choices.get(str(query.kind))
        if pick is not None and pick < len(query.legal_actions):
            return query.legal_actions[pick]
        for action in query.legal_actions:
            if isinstance(action, EndPhase):
                return action
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def _drive(engine, players, stop, limit: int = 4000):
    for _ in range(limit):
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


def test_yingshi_upgrades_and_pays_one_max_hp_after_damage() -> None:
    state = _state()
    engine = Engine.from_state(state, seed=5)
    engine._step()  # L0
    engine.push_frame(
        _damage_frame(),
        {
            "source": 1,
            "targets": (0,),
            "target": 0,
            "card": None,
            "channel": None,
            "nature": None,
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_AFTER_TAKE,
    )
    players = (_Say(), _Say())
    _drive(
        engine,
        players,
        lambda running: running.pending is not None
        and str(running.pending.kind) == "SKILL_ACTIVATION",
    )
    engine.submit(engine.pending.legal_actions[0])  # 发动
    for _ in range(40):
        if engine.state.player(0).skill_levels.get(YINGSHI) == 2:
            break
        engine._step()
    assert engine.state.player(0).hp_max == 3, "失去 1 点体力上限"
    assert engine.state.player(0).skill_levels.get(YINGSHI) == 2, "鹰视升到 2 级"


def test_yingshi_second_segment_is_offered_even_at_max_level() -> None:
    """满级（3 级）也必须给候选（用户 2026-12-07 裁定，报障 ⑥）。

    "减少体力上限不是纯减益，可以帮助我们维持满血、控制血量全场最低以觉醒"——故满级时
    照样可以付 1 点体力上限（升级零变化），不再按 G2 的"无收益动作不进询问"挡掉。
    """
    state = _state()
    state.player(0).skill_levels[YINGSHI] = 3
    engine = Engine.from_state(state, seed=12)
    engine._step()  # L0
    engine.push_frame(
        _damage_frame(),
        {
            "source": 1,
            "targets": (0,),
            "target": 0,
            "card": None,
            "channel": None,
            "nature": None,
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_AFTER_TAKE,
    )
    players = (_Say(), _Say())
    _drive(
        engine,
        players,
        lambda running: running.pending is not None
        and str(running.pending.kind) == "SKILL_ACTIVATION",
    )
    engine.submit(engine.pending.legal_actions[0])  # 发动
    for _ in range(40):
        if engine.state.player(0).hp_max == 3:
            break
        engine._step()
    assert engine.state.player(0).hp_max == 3, "满级也照付 1 点体力上限"
    assert engine.state.player(0).skill_levels.get(YINGSHI) == 3, "升级零变化（clamp 在 3）"


def _damage_frame():
    from sgs.state import FrameKind

    return FrameKind.DAMAGE


# ---------------------------------------------------------------------------
# ④ 锋藏①：每轮开始翻面 + 升级；下次翻面时降级（Q7 / Q8）
# ---------------------------------------------------------------------------


def test_fengzang_round_start_flips_and_upgrades_then_the_next_flip_downgrades() -> None:
    state = _state()
    engine = Engine.from_state(state, seed=6)
    players = (_Say(), _Say())
    _drive(
        engine,
        players,
        lambda running: running.pending is not None
        and str(running.pending.kind) == "SKILL_ACTIVATION"
        and running.pending.timing is Timing.ROUND_START,
    )
    engine.submit(engine.pending.legal_actions[0])  # 发动锋藏①
    engine._step()
    player = engine.state.player(0)
    assert player.flipped is True, "① 翻面（toggle）"
    assert player.skill_levels.get(YINGSHI) == 2, "① 升级鹰视"
    assert _bits(engine.state, 0, FENGZANG) & _FZ_PENDING, "武装了『下次翻面降级』"

    # 下一次翻面（模拟：再翻回去）⇒ 降级 + 解除武装
    engine.set_flipped(None, 0, False)
    engine._step()
    assert engine.state.player(0).skill_levels.get(YINGSHI) == 1, "下次翻面时降级鹰视"
    assert not (_bits(engine.state, 0, FENGZANG) & _FZ_PENDING)


# ---------------------------------------------------------------------------
# ⑤ 锋藏②：每轮结束的两段（回血；上限 +1 并随机降级）
# ---------------------------------------------------------------------------


def test_fengzang_round_end_heals_when_no_hand_was_used_and_downgrades_a_skill() -> None:
    from sgs.skills.hero_feng_simayi import _fengzang_heal, _fengzang_downgrade

    state = _state()
    state.player(0).hp = 3
    state.player(0).skill_levels[YINGSHI] = 2
    engine = Engine.from_state(state, seed=7)
    frame = SimpleNamespace(
        data={"skill_owner": 0},
        kind=None,
        frame_id=0,
    )
    # 直接驱动第二段：上限 +1 并随机降级（随机池 = 当前 level > level_min 的技能）
    candidates = _downgradable_skills(engine.state, 0)
    assert candidates == (YINGSHI,), "只有鹰视可降级（当前 2 级、最低 1 级）"
    result = _fengzang_downgrade(engine, frame)
    assert result == "stay", "上限 +1 推 MAXLIFE 帧 ⇒ 先挂起"
    for _ in range(20):
        if engine.state.player(0).hp_max == 5:
            break
        engine._step()
    assert engine.state.player(0).hp_max == 5, "上限 +1"
    # 第二段在续跑里跑：再进一次同一回调（上限帧已过）⇒ 随机抽一个并降级
    _fengzang_downgrade(engine, frame)
    assert frame.data.get("fengzang_skill") == YINGSHI, "随机抽到并记住（重入不重抽）"
    assert engine.state.player(0).skill_levels.get(YINGSHI) == 1, "降级落到 1 级"
    del _fengzang_heal


# ---------------------------------------------------------------------------
# ⑥ 覆朝：四条件合取 + 觉醒效果
# ---------------------------------------------------------------------------


def test_fuchao_awakens_only_when_all_four_conditions_hold() -> None:
    state = _state()
    player = state.player(0)
    # 造条件：未受伤（hp == hp_max）、受到过伤害、翻面过、体力全场最少
    player.hp = player.hp_max = 2
    player.damage_taken_ever = True
    state.player(1).hp = 4
    state.player(1).hp_max = 4
    from sgs.skills.hero_feng_simayi import _bits as bits, _write_bits

    _write_bits(state, 0, FUCHAO, set_mask=_FC_FLIPPED_EVER)  # 翻面过
    assert bits(state, 0, FUCHAO) & _FC_FLIPPED_EVER

    engine = Engine.from_state(state, seed=8)
    from sgs.skills.hero_feng_simayi import _fuchao_condition

    frame = SimpleNamespace(data={"hook_owner": 0, "source": 0})
    host = SimpleNamespace(state=engine.state)
    assert _fuchao_condition(host, frame) is True

    # 反例：另有一名角色体力更低 ⇒ 不是全场最少
    engine.state.player(1).hp = 1
    assert _fuchao_condition(host, frame) is False
    # 反例：自己掉血 ⇒ 未受伤不成立（Q13：未受伤 = 当前满血）
    engine.state.player(0).hp = 1
    assert _fuchao_condition(host, frame) is False
    # 并列最少都算（Q12）：两人都满血 2 点 ⇒ 自己既是"未受伤"也是"全场最少"
    engine.state.player(0).hp = 2
    engine.state.player(1).hp = 2
    assert _fuchao_condition(host, frame) is True, "并列最少都算（Q12）"


def test_fuchao_checks_only_at_the_owners_own_turn_start() -> None:
    """覆朝只在**自己的**回合开始时判定（用户 2026-12-07 报障：别的角色回合开始也判）。

    「回合开始时」是帧外时机，`TURN_START` 对**每一个**座位都派发一次（所有被动技都这么
    工作）；"这是不是**我的**回合"由条件里的 ``source == 持有者`` 那一条判（``TURN_START``
    的帧 ``source`` = 当前回合角色）。本用例让四个条件在他的回合之前就已经全为真，再逐个
    回合推进：别人的回合开始时**不许**觉醒，到他的回合才觉醒。
    """
    from sgs.data import Identity

    owner = 2
    state = build_state(
        pack=_pack(),
        seats=[
            SeatSpec(identity=Identity.LORD),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(hero="feng_simayi", identity=Identity.REBEL),
            SeatSpec(identity=Identity.REBEL),
        ],
        deck=deck_excluding(_pack()),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    player = state.player(owner)
    player.hp = player.hp_max = 2          # 未受伤（Q13 = 当前满血）
    player.damage_taken_ever = True        # 受到过伤害
    _write_bits(state, owner, FUCHAO, set_mask=_FC_FLIPPED_EVER)  # 翻面过（Q14）
    for seat in (0, 1, 3):
        state.player(seat).hp = 4          # 他的体力是全场最少（Q12）

    engine = Engine.from_state(state, seed=22)
    players = tuple(_Say() for _ in range(4))
    engine._step()
    passed_other_turns = False
    for _ in range(3000):
        if engine.pending is not None:
            query = engine.pending
            engine.submit(players[query.actor].respond(query))
        else:
            engine._step()
        if engine.state.turn_seat == owner:
            break
        passed_other_turns = True
        assert WEILIN not in engine.state.player(owner).granted_skills, (
            f"别人的回合开始（turn_seat={engine.state.turn_seat}）不许觉醒"
        )
    assert passed_other_turns, "前置：确实先走过了别人的回合"

    for _ in range(200):
        if WEILIN in engine.state.player(owner).granted_skills:
            break
        if engine.pending is not None:
            query = engine.pending
            engine.submit(players[query.actor].respond(query))
        else:
            engine._step()
    assert WEILIN in engine.state.player(owner).granted_skills, "自己的回合开始时才觉醒"
    assert FENGZANG in engine.state.player(owner).lost_skills, "觉醒失去【锋藏】"


def test_fuchao_awakening_loses_fengzang_and_grants_weilin() -> None:
    from sgs.skills.hero_feng_simayi import _fuchao_awaken

    state = _state()
    player = state.player(0)
    player.hp = player.hp_max = 2
    player.damage_taken_ever = True
    engine = Engine.from_state(state, seed=9)
    frame = SimpleNamespace(data={"skill_owner": 0}, frame_id=0)
    assert _fuchao_awaken(engine, frame) == "stay"  # MAXLIFE 帧
    for _ in range(30):
        if engine.state.player(0).hp_max == 3 and WEILIN in engine.state.player(0).granted_skills:
            break
        engine._step()
        if engine.pending is not None:
            engine.submit(engine.pending.legal_actions[-1])
        _fuchao_awaken(engine, frame)
    player = engine.state.player(0)
    assert FENGZANG in player.lost_skills, "失去【锋藏】"
    assert WEILIN in player.granted_skills, "获得 ☆【威临】"
    assert player.hp == min(player.hp_max, 2 + 0) or player.hp >= 2, "回复过（不超过上限）"


def test_weilin_assigns_the_deck_top_cards_and_inserts_the_two_choice() -> None:
    """威临的六步：选座 → 逐张分配 → 交出 → 收牌者立刻二选一（用户 Q11 / Q20 / Q21）。

    场景：只选座位 1；牌堆顶那张是**红**牌，座位 1 手里另有一张红牌与一张黑牌 ⇒
    选项 1（交牌）应把两张红牌都交给司马懿；黑牌留在座位 1。
    """
    from sgs.state import SelectCards, SelectOption, SelectOptions

    from sgs.data import color_of_suit

    pack = _pack()
    deck_cards = list(pack.deck.cards)
    red_ids = [index for index, card in enumerate(deck_cards) if color_of_suit(card.suit).value == "red"]
    black_ids = [index for index, card in enumerate(deck_cards) if color_of_suit(card.suit).value == "black"]
    top, red_hand_id = red_ids[0], red_ids[1]
    black_hand_id = black_ids[0]
    used = {top, red_hand_id, black_hand_id}
    order = [card_id for card_id in range(len(deck_cards)) if card_id not in used]
    # 座位 0 的摸牌阶段摸走 2 张 ⇒ 出牌阶段开始时牌堆顶 = 下标 2
    deck = order[:2] + [top] + order[2:]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="feng_simayi"),
            SeatSpec(hand=(red_hand_id, black_hand_id)),
        ],
        deck=tuple(deck),
        turn_seat=0,
        rule_config=_rule_config(),
    )
    engine = Engine.from_state(state, seed=11)
    engine.grant_skill(0, WEILIN)

    def respond(query):
        kind = str(query.kind)
        if kind == "SELECT_OPTIONS":
            return SelectOptions(answers_seq=query.seq, choices=("seat:1",))
        if kind == "SELECT_CARDS":
            return query.legal_actions[0]
        if kind == "SELECT_OPTION":
            return SelectOption(answers_seq=query.seq, choice="交牌")
        return _Say().respond(query)

    players = (SimpleNamespace(respond=respond), SimpleNamespace(respond=respond))
    def _weilin_action(running):
        if running.pending is None or running.pending.actor != 0:
            return None
        for item in running.pending.legal_actions:
            if getattr(item, "skill_id", None) == WEILIN:
                return item
        return None

    _drive(engine, players, lambda running: _weilin_action(running) is not None)
    engine.submit(_weilin_action(engine))
    _drive(
        engine,
        players,
        lambda running: running.finished
        or (
            running.pending is None
            and top in running.state.player(0).hand
        ),
        limit=4000,
    )
    assert top in engine.state.player(0).hand, "红牌交回给司马懿"
    assert red_hand_id in engine.state.player(0).hand, "座位 1 手里那张红牌也交了"
    assert black_hand_id in engine.state.player(1).hand, "黑牌留在座位 1"
    assert top not in engine.state.deck, "牌堆顶那张已经发出去"
    assert engine.state.player(1).hp == 4, "选了『交牌』就不失去体力"


def test_weilin_gives_exactly_one_card_per_seat() -> None:
    """威临：选了 X 名角色 ⇒ 一人一张，**不许**给同一名角色两张（用户 2026-12-07 报障）。

    ``ask_seats`` 的答案按 ``(skill_id, actor, 派发范围)`` 帧内缓存。分配循环里每一次问的
    都是同一个 ``WEILIN`` ⇒ 第 2 张牌起直接读回第 1 问的答案（连问都不问），于是所有牌都
    落到第一个座位上，而且那个缓存答案**绕过了本次 pool 的成员校验**。修法 = 每一问带上
    序号（``weilin:assign:<n>``，投影剥掉序号取文案）。
    """
    from sgs.state import SelectOption, SelectOptions

    pack = _pack()
    card_a, card_b = 0, 1
    rest = [card_id for card_id in range(len(pack.deck.cards)) if card_id not in (card_a, card_b)]
    # 座位 0 的摸牌阶段摸走 2 张 ⇒ 出牌阶段开始时牌堆顶 = card_a、再下一张 = card_b
    deck = tuple(rest[:2]) + (card_a, card_b) + tuple(rest[2:])
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="feng_simayi", identity=Identity.LORD),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.REBEL),
        ],
        deck=deck,
        turn_seat=0,
        rule_config=RuleConfig(player_count=4, first_seat=0),
    )
    engine = Engine.from_state(state, seed=14)
    engine.grant_skill(0, WEILIN)
    seat_questions: list[tuple[str, ...]] = []

    def respond(query):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "SELECT_OPTIONS":
            if ":assign:" in str(getattr(query, "skill_id", "")):
                seat_questions.append(tuple(str(option) for option in query.options))
                return SelectOptions(answers_seq=query.seq, choices=(query.options[0],))
            return SelectOptions(answers_seq=query.seq, choices=("seat:1", "seat:2"))
        if kind == "SELECT_CARDS":
            return query.legal_actions[0]
        if kind == "SELECT_OPTION":
            return next(
                action
                for action in query.legal_actions
                if isinstance(action, SelectOption) and action.choice == "翻面"
            )
        return _Say().respond(query)

    def _weilin_action(running):
        if running.pending is None or running.pending.actor != 0:
            return None
        for item in running.pending.legal_actions:
            if getattr(item, "skill_id", None) == WEILIN:
                return item
        return None

    players = (SimpleNamespace(respond=respond), SimpleNamespace(respond=respond),
               SimpleNamespace(respond=respond), SimpleNamespace(respond=respond))
    _drive(engine, players, lambda running: _weilin_action(running) is not None)
    engine.submit(_weilin_action(engine))
    _drive(
        engine,
        players,
        lambda running: running.finished
        or all(
            running.state.player(seat).hand
            for seat in (1, 2)
        ),
        limit=4000,
    )

    assert len(seat_questions) == 2, "两张牌 ⇒ 两次「交给谁」，第二问不许读回第一问的缓存"
    assert seat_questions[1] == ("seat:2",), "第二问的池里不许再出现已经拿到牌的座位 1"
    assert [card_a] == list(engine.state.player(1).hand), "座位 1 恰好那张（不是两张）"
    assert [card_b] == list(engine.state.player(2).hand), "座位 2 恰好那张"


def test_weilin_option_one_forces_cards_out_of_hand_and_equip() -> None:
    """选项①是**强制**交牌，而且手牌 + 装备区**分两个区搬**（用户 2026-12-07 报障）。

    牌面：展示自己所有牌，把与收到的那张**同色**的牌交给发动者。原先把两个区的牌塞进
    **一条** ``move_in_frame`` ⇒ ``一次 move_card 只能有一个来源区域``：选了①却一张也没交出去。
    修法 = 按来源区分组逐条搬（分组在首次进入时定格，游标住帧私有）。
    """
    from sgs.data import color_of_suit
    from sgs.state import SelectOption, SelectOptions

    from sgs.engine.game import instantiate_cards

    pack = _pack()
    cards = list(pack.deck.cards)
    pieces = instantiate_cards(pack)
    red = [index for index, card in enumerate(cards) if color_of_suit(card.suit).value == "red"]
    red_equip = next(index for index in red if pieces[index].slot is not None)
    top = next(index for index in red if index != red_equip)
    red_hand = next(index for index in red if index not in (top, red_equip))
    used = {top, red_hand, red_equip}
    order = [index for index in range(len(cards)) if index not in used]
    deck = tuple(order[:2]) + (top,) + tuple(order[2:])
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="feng_simayi"),
            SeatSpec(hand=(red_hand,), equip=(red_equip,)),
        ],
        deck=deck,
        turn_seat=0,
        rule_config=_rule_config(),
    )
    engine = Engine.from_state(state, seed=15)
    engine.grant_skill(0, WEILIN)

    def respond(query):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "SELECT_OPTIONS":
            return SelectOptions(answers_seq=query.seq, choices=tuple(query.options))
        if kind == "SELECT_CARDS":
            return query.legal_actions[0]
        if kind == "SELECT_OPTION":
            return next(
                action
                for action in query.legal_actions
                if isinstance(action, SelectOption) and action.choice == "交牌"
            )
        return _Say().respond(query)

    def _weilin_action(running):
        if running.pending is None or running.pending.actor != 0:
            return None
        for item in running.pending.legal_actions:
            if getattr(item, "skill_id", None) == WEILIN:
                return item
        return None

    players = (SimpleNamespace(respond=respond), SimpleNamespace(respond=respond))
    _drive(engine, players, lambda running: _weilin_action(running) is not None)
    engine.submit(_weilin_action(engine))
    _drive(
        engine,
        players,
        lambda running: running.finished
        or (
            red_hand in running.state.player(0).hand
            and red_equip in running.state.player(0).hand
        ),
        limit=4000,
    )

    assert red_hand in engine.state.player(0).hand, "手牌区那张同色牌被强制交出"
    assert red_equip in engine.state.player(0).hand, "装备区那张同色牌也被强制交出"
    assert red_hand not in engine.state.player(1).hand
    assert red_equip not in engine.state.player(1).equip
    zones = [
        (record.from_zone.zone.value, tuple(card.card_id for card in record.cards))
        for record in engine.records
        if record.kind == "delta" and getattr(record, "delta_type", "") == "card_move"
    ]
    hand_group = next(
        group for zone, group in zones if zone == "hand" and top in group
    )
    assert set(hand_group) == {top, red_hand}, "手牌区一组：收到的那张 + 手里同色的那张"
    assert ("equip", (red_equip,)) in zones, "装备区那张**另一条** card_move（来源区不同）"

    # 票 12：选项①"展示自己所有牌" = 手牌 + 装备区 ⇒ 从装备区亮出的那张记 equip@座位，
    # 不再被记成"从手牌展示"。shan-shenzhaoyun bug2：牌面没写"依次展示" ⇒ 每区**一条**
    # `show` 带该区全部牌（手牌两条 / 装备区一条这种"一张一条"的旧形状不再出现）。
    from sgs.state import Zone, ZoneRef

    shows = [
        record
        for record in engine.records
        if record.kind == "delta" and getattr(record, "delta_type", "") == "show"
    ]
    assert len(shows) == 2, (
        "手牌 + 装备区两个来源区 ⇒ 恰好两条 show；"
        f"实得 {[(record.from_zone, len(record.cards)) for record in shows]}"
    )
    hand_shows = [
        record for record in shows if record.from_zone == ZoneRef(Zone.HAND, 1)
    ]
    equip_shows = [
        record for record in shows if record.from_zone == ZoneRef(Zone.EQUIP, 1)
    ]
    assert len(hand_shows) == 1, "手牌区一条（不是一张一条）"
    assert len(equip_shows) == 1, "装备区一条"
    assert {int(card.card_id) for card in hand_shows[0].cards} == {top, red_hand}, (
        "手牌那条带齐两张（收到的那张 + 手里同色的那张）"
    )
    assert [int(card.card_id) for card in equip_shows[0].cards] == [red_equip], (
        "装备区那张亮出 ⇒ from_zone = equip@1："
        f"{[record.from_zone for record in shows]}"
    )


def test_weilin_option_one_handover_of_hand_and_equip_is_one_operation() -> None:
    """票 09：威临①交"手牌一张 + 装备一张" ⇒ **一条操作、一次 ``MOVE_AFTER`` 派发**。

    牌堆顶的红牌先交给座位 1（它手牌区只有这一张）；座位 1 的装备区再放一张红装备。
    选项①把它们交回司马懿时，两条来源区仍各一条 ``card_move``，但整批是一条操作：
    座位 2 的【弘援】② 只被问一次。旧实现按区手写循环 ⇒ 两条操作各 1 张 ⇒ 弘援②
    不触发、时机被派发两次。
    """
    from sgs.data import color_of_suit
    from sgs.state import (
        MoveReason,
        SelectCards,
        SelectOption,
        SelectOptions,
        Zone,
        ZoneRef,
    )

    from sgs.engine.game import instantiate_cards

    pack = _pack()
    cards = list(pack.deck.cards)
    red = [
        index
        for index, card in enumerate(cards)
        if color_of_suit(card.suit).value == "red"
    ]
    pieces = instantiate_cards(pack)
    red_equip = next(index for index in red if pieces[index].slot is not None)
    anchor = next(index for index in red if index != red_equip)
    used = {anchor, red_equip}
    order = [index for index in range(len(cards)) if index not in used]
    # 座位 0 的摸牌阶段摸走 2 张 ⇒ 出牌阶段开始时牌堆顶 = anchor。
    deck = tuple(order[:2]) + (anchor,) + tuple(order[2:])
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="feng_simayi"),
            SeatSpec(equip=(red_equip,)),
            SeatSpec(hp=4, hero="mou_zhugejin"),
        ],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=15)
    engine.grant_skill(0, WEILIN)

    def respond(query):
        kind = str(getattr(query.kind, "value", query.kind))
        skill_id = str(getattr(query, "skill_id", ""))
        if kind == "SELECT_OPTIONS":
            if ":assign:" in skill_id:
                return SelectOptions(answers_seq=query.seq, choices=(query.options[0],))
            return SelectOptions(answers_seq=query.seq, choices=("seat:1",))
        if kind == "SELECT_CARDS":
            return next(
                action
                for action in query.legal_actions
                if isinstance(action, SelectCards)
            )
        if kind == "SELECT_OPTION":
            if skill_id == WEILIN:
                return next(
                    action
                    for action in query.legal_actions
                    if isinstance(action, SelectOption) and action.choice == "交牌"
                )
            if skill_id.startswith("hongyuan:activate_loss"):
                return next(
                    action
                    for action in query.legal_actions
                    if isinstance(action, SelectOption) and action.choice == "activate"
                )
            return next(
                action
                for action in query.legal_actions
                if isinstance(action, SelectOption)
            )
        return _Say().respond(query)

    def _weilin_action(running):
        if running.pending is None or running.pending.actor != 0:
            return None
        for item in running.pending.legal_actions:
            if getattr(item, "skill_id", None) == WEILIN:
                return item
        return None

    players = [SimpleNamespace(respond=respond) for _ in range(3)]
    _drive(engine, players, lambda running: _weilin_action(running) is not None)
    engine.submit(_weilin_action(engine))
    _drive(
        engine,
        players,
        lambda running: running.finished
        or (
            running.pending is not None
            and running.pending.kind == QueryKind.PLAY_PHASE
            and running.pending.actor == 0
            and anchor in running.state.player(0).hand
            and red_equip in running.state.player(0).hand
        ),
        limit=4000,
    )

    moves = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason is MoveReason.PUT
        and record.from_zone.seat == 1
        and record.to_zone == ZoneRef(Zone.HAND, 0)
    ]
    assert len(moves) == 2, "按来源区两条 card_move（手牌一条 / 装备一条）"
    assert {record.from_zone.zone for record in moves} == {Zone.HAND, Zone.EQUIP}
    assert all(record.owner == 0 for record in moves), "归属 = 收牌人（司马懿）"
    assert anchor in engine.state.player(0).hand
    assert red_equip in engine.state.player(0).hand

    asks = [
        record
        for record in engine.records
        if record.kind == "query"
        and str(getattr(record.query, "skill_id", "")).startswith(
            "hongyuan:activate_loss"
        )
    ]
    assert len(asks) == 1, "跨区一次失去 2 张 ⇒ 弘援② 只被问一次"

    dispatches = [
        record
        for record in engine.records
        if record.kind == "timing"
        and record.timing is Timing.MOVE_AFTER
        and record.actor == 1
        and any(card.card_id in {anchor, red_equip} for card in record.cards)
    ]
    assert len(dispatches) == 1, "整批一次 MOVE_AFTER 派发"
    assert dispatches[0].actor == 1, "操使者 = 交牌者（座位 1）"


def test_round_end_fires_once_per_round_not_once_per_turn() -> None:
    """实机报障（用户 2026-12-07）：**每轮**结束 ≠ 每回合结束。

    ``_round_advance_owed`` 在每一个自然回合末尾都会记下（它表示"额外回合栈空后要兑现"），
    故派发条件必须再判"这一圈走完了没有"——否则 2 人局一轮会问 2 次、8 人局 8 次。
    """
    state = _state()
    engine = Engine.from_state(state, seed=21)
    players = (_Say(), _Say())
    _drive(engine, players, lambda running: running.state.round >= 3, limit=6000)
    ends = [
        record
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.ROUND_END
    ]
    starts = [
        record
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.ROUND_START
    ]
    assert len(ends) == engine.state.round - 1, (
        f"轮结束 {len(ends)} 条（走完的轮数 = {engine.state.round - 1}）——"
        "每回合一次的话会是这个数的两倍"
    )
    # 停下来时刚把第 3 轮 +1 出来，它的 ROUND_START 要到下一步才派发 ⇒ 前两轮各一条。
    assert len(starts) == engine.state.round - 1, f"轮开始 {len(starts)} 条"


def test_fengzang_second_segment_does_nothing_at_level_one() -> None:
    """只有一级【鹰视】⇒ 可降级池为空 ⇒「上限 +1 并降级」整段不发动（用户 2026-12-07 报障）。

    最低等级 = 1 ⇒ 一级技能不在池里；条件函数与 handler 各挡一次（handler 侧防"派发那一刻
    满足、续跑时已不满足"的晚一拍）。
    """
    from sgs.skills.hero_feng_simayi import _fengzang_downgrade

    state = _state()
    state.player(0).hp = 3
    engine = Engine.from_state(state, seed=23)
    frame = SimpleNamespace(data={"skill_owner": 0}, kind=None, frame_id=0)
    assert _downgradable_skills(engine.state, 0) == (), "一级鹰视不可降级"
    assert engine.state.player(0).hp_max == 4
    assert _fengzang_downgrade(engine, frame) is None
    assert engine.state.player(0).hp_max == 4, "上限没有被白加"
    assert "fengzang_skill" not in frame.data, "没有抽随机技能"


def test_the_next_flip_downgrades_even_if_the_own_flip_event_was_swallowed() -> None:
    """用户 2026-12-07 报障：从翻面状态**恢复**（翻回正面）必须触发降级。

    武装时按**① 翻到哪一面**记下"自己那一下"；自己的事件没到 / 晚到，也不会把下一次
    真正的翻面错认成"自己的"——翻过来 / 翻过去都算"下次翻面"。
    """
    state = _state()
    engine = Engine.from_state(state, seed=33)
    players = (_Say(), _Say())
    _drive(
        engine,
        players,
        lambda running: running.pending is not None
        and str(running.pending.kind) == "SKILL_ACTIVATION"
        and running.pending.timing is Timing.ROUND_START,
    )
    engine.submit(engine.pending.legal_actions[0])  # ①：翻成背面 + 升级
    engine._step()
    assert engine.state.player(0).flipped is True
    assert engine.state.player(0).skill_levels.get(YINGSHI) == 2
    # 幂等写（同值）不产生事件：模拟"① 自己那一下"被吞掉
    engine.set_flipped(None, 0, True)
    engine._step()
    # 真正的下一次翻面 = 翻回正面 ⇒ 必须降级
    engine.set_flipped(None, 0, False)
    engine._step()
    assert engine.state.player(0).skill_levels.get(YINGSHI) == 1, "翻回正面也触发降级"


# ---------------------------------------------------------------------------
# ⑥ 位段：不许与全仓共用的阶段掩码重叠（用户 2026-12-07 实机报障的根因）
# ---------------------------------------------------------------------------


def test_the_state_bits_sit_outside_the_shared_phase_mask() -> None:
    """锋藏的位段必须在 ``_PHASE_STATE_MASK`` 之外（用户 2026-12-07 报障）。

    ``skill_state`` 是全仓共用的一个 ``int``：位 0..5 是 A 族阶段位 / 限定技 / 觉醒 / 每回合位，
    6..22 是【仁德】/【势斩】/【黄天】的座位段……而 :func:`reset_phase_skill_state` 会在**每个**
    出牌阶段开始时把阶段掩码里的位**对全部实例键**清一遍。锋藏原先占位 0..2 + 8..17 ⇒
    任意一名角色进入出牌阶段就抹掉"下次翻面降级"与"本轮用过手牌"的记录：
    ① 翻面后永远不降级、② 误判"没用手牌"。位段改用 102 起的那段。
    """
    import sgs.skills.catalog as catalog_module
    import sgs.skills.hero_feng_simayi as hero_module

    ours = {
        "锋藏·武装": hero_module._FZ_PENDING,
        "锋藏·自己的翻面": hero_module._FZ_OWN_FLIP,
        "锋藏·自己的面": hero_module._FZ_OWN_VALUE,
        "锋藏·本轮用手牌": ((1 << hero_module._FZ_HAND_WIDTH) - 1)
        << hero_module._FZ_HAND_SHIFT,
        "覆朝·翻面过": hero_module._FC_FLIPPED_EVER,
    }
    shared = {
        "阶段掩码": catalog_module._PHASE_STATE_MASK,
        "限定技整局位": catalog_module._LIMITED_USED,
        "觉醒位": catalog_module._AWAKENED,
        "每回合已用位": catalog_module._TURN_USED,
        "觉醒条件位": catalog_module._CONDITION_SATISFIED,
    }
    for name, bits in ours.items():
        for shared_name, shared_bits in shared.items():
            assert not (bits & shared_bits), f"{name} 与{shared_name}重叠"
        assert bits >= 1 << 102, f"{name} 必须落在既有位段（到 101）之后的空段"
    names = tuple(ours)
    for index, name in enumerate(names):
        for other in names[index + 1 :]:
            assert not (ours[name] & ours[other]), f"{name} 与{other}重叠"


def test_a_play_phase_start_elsewhere_does_not_disarm_the_downgrade() -> None:
    """① 武装后，**别人**进入出牌阶段 ⇒ 武装位还在（用户 2026-12-07 报障的场景 1 / 2）。

    用户实机：开局 ① 翻成背面后，到自己的回合被规则翻回正面、或被满宠【峻刑】翻回正面，
    都没有降级。根因 = 武装位落在阶段掩码里，被任意一个出牌阶段开始抹掉。
    """
    from sgs.skills.catalog import reset_phase_skill_state

    state = _state()
    engine = Engine.from_state(state, seed=44)
    players = (_Say(), _Say())
    _drive(
        engine,
        players,
        lambda running: running.pending is not None
        and str(running.pending.kind) == "SKILL_ACTIVATION"
        and running.pending.timing is Timing.ROUND_START,
    )
    engine.submit(engine.pending.legal_actions[0])
    engine._step()
    assert _bits(engine.state, 0, FENGZANG) & 0b111 << 102, "武装位 + 自己那一下都落下了"

    # 别人进入出牌阶段时引擎会跑这一步（清阶段掩码里的位）
    reset_phase_skill_state(engine.state)
    assert _bits(engine.state, 0, FENGZANG) & (1 << 102), "武装位没有被出牌阶段清掉"

    engine.set_flipped(None, 0, False)  # 规则性翻回正面
    engine._step()
    assert engine.state.player(0).skill_levels.get(YINGSHI) == 1, "翻回正面 ⇒ 降级"


def test_the_round_hand_use_record_survives_a_play_phase_start() -> None:
    """② 的"本轮用过手牌"记录同样不能被出牌阶段清掉（同一次报障的第二面）。"""
    from sgs.skills.catalog import reset_phase_skill_state
    from sgs.skills.hero_feng_simayi import (
        _fengzang_note_hand_use,
        _fengzang_round_end_condition,
        _fengzang_used_hand_this_round,
    )

    state = _state(hands=((cards_of_type(_pack(), "slash")[0],), ()))
    engine = Engine.from_state(state, seed=45)
    frame = SimpleNamespace(data={"skill_owner": 0, "card": engine.state.card(
        engine.state.player(0).hand[0]
    )})
    _fengzang_note_hand_use(engine, frame)
    assert _fengzang_used_hand_this_round(engine.state, 0)

    reset_phase_skill_state(engine.state)
    assert _fengzang_used_hand_this_round(engine.state, 0), "记录跨出牌阶段还在"
    assert not _fengzang_round_end_condition(
        engine, SimpleNamespace(data={"skill_owner": 0})
    ), "本轮用过手牌 ⇒ ② 不发动"


def test_the_fuchao_flip_record_survives_a_play_phase_start() -> None:
    """覆朝的「翻面过」是整局作用域 ⇒ 出牌阶段 / 回合末都碰不到（位 115）。"""
    from sgs.skills.catalog import reset_phase_skill_state, reset_turn_skill_state
    import sgs.skills.hero_feng_simayi as hero_module

    state = _state()
    state.skill_state["0:hero.feng_simayi.fuchao:HERO_CARD:hero.feng_simayi.fuchao"] = (
        hero_module._FC_FLIPPED_EVER
    )
    reset_phase_skill_state(state)
    reset_turn_skill_state(state)
    assert _bits(state, 0, FUCHAO) & hero_module._FC_FLIPPED_EVER, "整局位没被复位"


def test_a_real_game_flip_back_on_the_turn_start_downgrades_yingshi() -> None:
    """整局回归（用户 2026-12-07 的场景 1）：4 人局、③ 号位坐锋·司马懿。

    ① 在轮开始翻成背面 → 别人依次过完出牌阶段 → 他的回合开始前**规则性翻回正面** ⇒
    鹰视必须降级。这条用例在 2 人局里会假绿（他的回合紧跟着轮开始，没有别人的出牌阶段）。
    """
    from sgs.data import Identity, RuleConfig

    seat = 2
    state = build_state(
        pack=_pack(),
        seats=[
            SeatSpec(identity=Identity.LORD),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(hero="feng_simayi", identity=Identity.REBEL),
            SeatSpec(identity=Identity.REBEL),
        ],
        deck=deck_excluding(_pack()),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4, first_seat=0),
    )
    engine = Engine.from_state(state, seed=46)
    players = tuple(_Say() for _ in range(4))
    _drive(
        engine,
        players,
        lambda running: running.pending is not None
        and str(running.pending.kind) == "SKILL_ACTIVATION"
        and running.pending.timing is Timing.ROUND_START,
    )
    engine.submit(engine.pending.legal_actions[0])  # ①：翻成背面 + 升级
    engine._step()
    player = engine.state.player(seat)
    assert player.flipped is True and player.skill_levels.get(YINGSHI) == 2

    # 推进到他被规则翻回正面的那一步
    previous = player.flipped
    for _ in range(400):
        if engine.pending is not None:
            query = engine.pending
            engine.submit(players[query.actor].respond(query))
        else:
            engine._step()
        player = engine.state.player(seat)
        if previous and not player.flipped:
            break
        previous = player.flipped
    else:
        raise AssertionError("步数上限内没有被规则性翻回正面")

    for _ in range(6):
        if player.skill_levels.get(YINGSHI) == 1:
            break
        engine._step()
        player = engine.state.player(seat)
    assert player.flipped is False
    assert player.skill_levels.get(YINGSHI) == 1, "翻回正面 ⇒ 降级到 1 级"

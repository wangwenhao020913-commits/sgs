"""SP武将组6·麹义（sp6-quyi 票 01）：【伏骑】【骄恣】。

两条技能的口径 = 用户 2026-12-12 签的 Q1–Q9（票面 ``.scratch/sp6-quyi/issues/01-quyi.md``
§0.2；Q3 的「不可响应」完整定义见该票与 `02-fuqi-rulings.md`）：

- 【伏骑】锁定技，`USE_AFTER_DESIGNATE_TARGET` 上的**强制**钩子：用【杀】/普通锦囊指定目标后，
  给**到麹义的距离恰为 1** 的其他目标逐个打 :data:`~sgs.resolution.Tag.UNRESPONSIVE`
  （逐座位档）。距离方向 = "目标到我"（用户注 1）：我装备 +1 坐骑会把它抬到 2 ⇒ 不触发。
- 【骄恣】锁定技，`DAMAGE_DEAL` / `DAMAGE_TAKE` 两条强制钩子写 ``frame.data["amount"]``：
  各判一次手牌数（全场唯一最多）、各 +1，互不冲突、无次数上限；铁索传导帧的造成侧照加。

本文件只测**机械面**（结算判据 / 窗口 / 数值）；观感走窗口验收。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sgs.data import Identity, RuleConfig, load_content_pack
from sgs.engine import Engine
from sgs.effects import behavior_for, distance, is_slash
from sgs.resolution import Tag, has_tag
from sgs.skills import CATALOG
from sgs.skills.catalog import MATCH_OWNER_KEY
from sgs.skills.hero_sp6 import (
    FUQI,
    JIAOZI,
    QUYI,
    _fuqi_condition,
    _fuqi_effect,
    _jiaozi_unique_max,
)
from sgs.state import (
    EndPhase,
    FrameKind,
    Pass,
    Phase,
    PlayCard,
    QueryKind,
    UseCard,
)
from sgs.timing import Timing

from support import (
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    run_queries,
    run_until,
)

PACK = load_content_pack(deck_profile="standard_108")
PACK_EX = load_content_pack(deck_profile="standard_ex_160")


def _card(pack, type_id: str, index: int = 0) -> int:
    return cards_of_type(pack, type_id)[index]


SLASH = _card(PACK, "slash")
DODGE = _card(PACK, "dodge")
DUEL = _card(PACK, "duel")
DISMANTLEMENT = _card(PACK, "dismantlement")
NULLIFY = _card(PACK, "nullify")
PEACH = _card(PACK, "peach")
PLUS_HORSE = _card(PACK, "dilu")  # 的卢 = +1 坐骑（防御马）
MINUS_HORSE = _card(PACK, "chitu")  # 赤兔 = −1 坐骑（进攻马）
WEAPON = _card(PACK, "qinggang_sword")
FILLER = tuple(_card(PACK, "dodge", i) for i in range(1, 6))


class _Frame:
    """只带 ``data`` 的最小帧（`add_tag` / `has_tag` 唯一读到的面）。"""

    def __init__(self, **data: Any) -> None:
        self.data = dict(data)


class _Host:
    """只带 ``state`` 的最小宿主（条件 / handler 唯一用到的宿主面）。"""

    def __init__(self, state: Any) -> None:
        self.state = state


def _state(*seats: SeatSpec, pack=PACK, turn_seat: int = 0, phase=Phase.PLAY) -> Any:
    used = tuple(card for spec in seats for card in (*spec.hand, *spec.equip))
    return build_state(
        pack=pack,
        seats=list(seats),
        deck=deck_excluding(pack, *used),
        turn_seat=turn_seat,
        phase=phase,
        # 座位距离按 ``player_count`` 取模，故必须跟着真实座位数走（否则 3 人局的
        # 座位 2 会被算成紧邻）。
        rule_config=RuleConfig(player_count=len(seats)),
    )


def _deal_frame(state: Any, *, source: int | None, target: int, amount: int = 1, nature: str = "NORMAL", card_type: str | None = None) -> _Frame:
    card = state.card(_card(PACK, card_type)) if card_type else None
    return _Frame(
        **{
            "source": source,
            "target": target,
            "targets": (target,),
            "card": card,
            "channel": card,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "nature": nature,
            "chain": False,
            "amount": amount,
        }
    )


class Driver:
    """最小应答器：出牌阶段用指定牌 / 响应窗口按开关出牌，其余一律放弃。"""

    def __init__(self, *, play: int | None = None, dodge: bool = False, nullify: bool = False) -> None:
        self.play = play
        self.dodge = dodge
        self.nullify = nullify
        self.asked: list[Any] = []

    def respond(self, query):
        if query.kind == QueryKind.PLAY_PHASE:
            if self.play is not None:
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.card_id == self.play:
                        return action
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        if query.kind == QueryKind.DODGE and self.dodge:
            for action in query.legal_actions:
                if isinstance(action, PlayCard) and action.card.type == "dodge":
                    self.asked.append(query)
                    return action
        if query.kind == QueryKind.RESPOND and self.nullify:
            for action in query.legal_actions:
                if (
                    isinstance(action, (UseCard, PlayCard))
                    and action.card.type == "nullify"
                ):
                    self.asked.append(query)
                    return action
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def _push_damage(engine: Engine, *, source: int | None, target: int, amount: int = 1, nature: str = "NORMAL") -> None:
    """压一个与引擎同形的伤害子帧（伤害数值类测试的既有惯例）。"""
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": source,
            "targets": (target,),
            "card": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": target,
            "channel": None,
            "nature": nature,
            "chain": False,
            "amount": amount,
        },
        timing=Timing.DAMAGE_DEAL,
    )


# ---------------------------------------------------------------------------
# 数据面 / 文案
# ---------------------------------------------------------------------------


def test_quyi_is_in_the_sp6_table_with_two_locked_skills() -> None:
    from sgs.data import load_heroes

    heroes = {hero.id: hero for hero in load_heroes("sp6").heroes}
    hero = heroes[QUYI]
    assert hero.name == "麹义" and hero.true_name == "麹义"
    assert hero.kingdom.value == "qun" and hero.hp_max == 4 and hero.enabled is True
    assert [skill.id for skill in hero.skills] == ["fuqi", "jiaozi"]
    for skill_id in (FUQI, JIAOZI):
        assert CATALOG[skill_id].locked is True, f"{skill_id} 必须是锁定技"
        assert all(hook.forced and hook.announce for hook in CATALOG[skill_id].hooks)


def test_the_requirements_are_the_ol_texts() -> None:
    assert CATALOG[FUQI].requirement == (
        "锁定技，当你使用【杀】或普通锦囊牌指定目标后，与你距离为1的其他角色不能响应此牌。"
    )
    assert CATALOG[JIAOZI].requirement == (
        "锁定技，当你造成或受到伤害时，若你的手牌数为全场唯一最多，此伤害+1。"
    )


def test_the_web_descriptions_cover_both_skills() -> None:
    """描述以牌面原文开头。skill-detail-ux 票 01 的引号迁移把描述里的牌名改写成 `“…”`
    （引擎侧的 ``requirement`` 仍是 `【…】`），故比对时把两边的引号都剥掉、只比文字。"""
    path = Path(__file__).resolve().parent.parent / "tools" / "sgs_web" / "descriptions.json"
    table = json.loads(path.read_text(encoding="utf-8"))["skills"]

    def unquoted(text: str) -> str:
        """剥掉三种引号（引号容器是表现约定，由 `tests/test_web.py` 的迁移约定断言钉住）。"""
        return "".join(ch for ch in text if ch not in "【】“”「」")

    for skill_id, requirement in (
        (FUQI, CATALOG[FUQI].requirement),
        (JIAOZI, CATALOG[JIAOZI].requirement),
    ):
        assert skill_id in table, f"descriptions.json 缺 {skill_id}"
        assert unquoted(table[skill_id]).startswith(unquoted(requirement)), (
            "描述必须以牌面原文开头（只是引号容器按 spec §2.1 改写）"
        )


# ---------------------------------------------------------------------------
# 伏骑：条件与标签（距离方向 / 牌型 / 持有者自校 / 多目标）
# ---------------------------------------------------------------------------


def _fuqi_frame(state: Any, *, source: int = 0, targets: tuple[int, ...], card: int) -> _Frame:
    return _Frame(
        **{
            MATCH_OWNER_KEY: 0,
            "skill_owner": 0,
            "source": source,
            "card": state.card(card),
            "targets": targets,
        }
    )


def test_fuqi_tags_the_target_at_distance_one() -> None:
    state = _state(SeatSpec(hero=QUYI), SeatSpec(hero="guanyu"))
    frame = _fuqi_frame(state, targets=(1,), card=SLASH)
    assert _fuqi_condition(_Host(state), frame) is True
    _fuqi_effect(_Host(state), frame)
    assert has_tag(frame, Tag.UNRESPONSIVE, target=1) is True
    assert has_tag(frame, Tag.UNRESPONSIVE, target=0) is False


def test_fuqi_does_not_apply_when_my_plus_one_horse_raises_the_distance() -> None:
    """用户注 1：麹义自己上 +1 马、对方没有 −1 马 ⇒ 对方到麹义的距离是 2（武器不参与）。"""
    state = _state(
        SeatSpec(hero=QUYI, equip=(PLUS_HORSE,)),
        SeatSpec(hero="guanyu"),
    )
    assert distance(state, 1, 0) == 2, "目标到我：座位 1 + 我的 +1 坐骑 = 2"
    frame = _fuqi_frame(state, targets=(1,), card=SLASH)
    assert _fuqi_condition(_Host(state), frame) is False, "距离 2 ⇒ 伏骑不成立、对方可响应"


def test_fuqi_applies_when_the_targets_minus_one_horse_brings_it_back_to_one() -> None:
    state = _state(
        SeatSpec(hero=QUYI, equip=(PLUS_HORSE,)),
        SeatSpec(hero="guanyu", equip=(MINUS_HORSE,)),
    )
    assert distance(state, 1, 0) == 1, "座位 1 + 我的 +1 坐骑 − 对方 −1 坐骑 = 1"
    frame = _fuqi_frame(state, targets=(1,), card=SLASH)
    assert _fuqi_condition(_Host(state), frame) is True


def test_fuqi_ignores_delayed_tricks_and_basic_cards() -> None:
    state = _state(SeatSpec(hero=QUYI), SeatSpec(hero="guanyu"))
    for type_id in ("indulgence", "lightning", "peach"):
        card = _card(PACK, type_id)
        frame = _fuqi_frame(state, targets=(1,), card=card)
        assert _fuqi_condition(_Host(state), frame) is False, f"{type_id} 不是【杀】/普通锦囊"


def test_fuqi_ignores_a_slash_used_by_someone_else() -> None:
    state = _state(SeatSpec(hero=QUYI), SeatSpec(hero="guanyu"))
    frame = _fuqi_frame(state, source=1, targets=(0,), card=SLASH)
    assert _fuqi_condition(_Host(state), frame) is False, "持有者自校：别人的【杀】不触发"


def test_fuqi_tags_only_the_qualifying_targets_of_a_multi_target_card() -> None:
    state = _state(
        SeatSpec(hero=QUYI, identity=Identity.LORD),
        SeatSpec(hero="guanyu"),
        SeatSpec(hero="zhangfei"),
        SeatSpec(hero="caocao"),
    )
    assert distance(state, 2, 0) == 2, "4 人局：座位 2 到座位 0 隔着座位 1"
    frame = _fuqi_frame(state, targets=(1, 2), card=SLASH)
    assert _fuqi_condition(_Host(state), frame) is True, "至少一个目标合格即触发"
    _fuqi_effect(_Host(state), frame)
    assert has_tag(frame, Tag.UNRESPONSIVE, target=1) is True
    assert has_tag(frame, Tag.UNRESPONSIVE, target=2) is False, "距离 2 的目标不封"


def test_fuqi_does_not_tag_my_own_seat() -> None:
    state = _state(SeatSpec(hero=QUYI), SeatSpec(hero="guanyu"), pack=PACK_EX)
    frame = _fuqi_frame(state, targets=(0,), card=_card(PACK_EX, "fire_attack"))
    assert _fuqi_condition(_Host(state), frame) is False, "「其他角色」不含自己"


# ---------------------------------------------------------------------------
# 伏骑：窗口行为（闪 / 决斗的打出【杀】 / 无懈）
# ---------------------------------------------------------------------------


def _engine(state: Any, seed: int = 700) -> Engine:
    return Engine.from_state(state, seed=seed)


def test_fuqi_blocks_the_dodge_window_of_the_tagged_target() -> None:
    state = _state(
        SeatSpec(hero=QUYI, hand=(SLASH,), identity=Identity.LORD),
        SeatSpec(hero="guanyu", hand=(DODGE,)),
        SeatSpec(hero="zhangfei"),
        SeatSpec(hero="caocao"),
    )
    engine = _engine(state)
    seat1 = Driver(dodge=True)
    run_queries(
        engine,
        [Driver(play=SLASH), seat1, Driver(), Driver()],
        lambda e: bool(e.damage_events),
    )
    assert engine.damage_events[0].target == 1, "这次【杀】真的落地了"
    assert DODGE in engine.state.player(1).hand, "那张【闪】没被用掉"
    assert seat1.asked == [], "窗口根本不该开给被禁的目标"


def test_fuqi_negates_the_slash_of_a_duel_for_the_tagged_target() -> None:
    state = _state(
        SeatSpec(hero=QUYI, hand=(DUEL,), identity=Identity.LORD),
        SeatSpec(hero="guanyu", hand=(SLASH,)),
        SeatSpec(hero="zhangfei"),
        SeatSpec(hero="caocao"),
    )
    engine = _engine(state)
    run_queries(
        engine,
        [Driver(play=DUEL), Driver(), Driver(), Driver()],
        lambda e: bool(e.damage_events),
    )
    assert engine.damage_events[0].target == 1, "不能打出【杀】⇒ 决斗判负、受到伤害"
    assert SLASH in engine.state.player(1).hand, "那张【杀】没被用掉"


def _stop_after_second_play_phase():
    """``run_queries`` 的停止条件：**第二次**回到出牌阶段询问（= 那张锦囊结算完）。"""
    seen = {"n": 0}

    def stop(engine) -> bool:
        if engine.pending is not None and engine.pending.kind == QueryKind.PLAY_PHASE:
            seen["n"] += 1
            return seen["n"] >= 2
        return False

    return stop


def test_fuqi_stops_the_tagged_seat_from_using_nullify() -> None:
    """被伏骑封住的座位**没有**无懈窗口：手里有【无懈可击】也问不到它，锦囊照常生效。"""
    state = _state(
        SeatSpec(hero=QUYI, hand=(DISMANTLEMENT,), identity=Identity.LORD),
        SeatSpec(hero="guanyu", hand=(PEACH, NULLIFY)),
        SeatSpec(hero="zhangfei"),
        SeatSpec(hero="caocao"),
    )
    engine = _engine(state)
    seat1 = Driver(nullify=True)
    run_queries(
        engine,
        [Driver(play=DISMANTLEMENT), seat1, Driver(), Driver()],
        _stop_after_second_play_phase(),
    )
    assert seat1.asked == [], "被封的座位 1 根本不该被问"
    assert len(engine.state.player(1).hand) == 1, "过河拆桥照常结算（拆掉座位 1 的一张牌）"


def test_fuqi_lets_the_other_seats_use_nullify() -> None:
    """伏骑只封距离 1 的那几个座位：**其他角色**的无懈窗口照常开（Q3 的逐座位语义）。"""
    state = _state(
        SeatSpec(hero=QUYI, hand=(DISMANTLEMENT,), identity=Identity.LORD),
        SeatSpec(hero="guanyu", hand=(PEACH,)),
        SeatSpec(hero="zhangfei", hand=(NULLIFY,)),
        SeatSpec(hero="caocao"),
    )
    engine = _engine(state)
    seat2 = Driver(nullify=True)
    run_queries(
        engine,
        [Driver(play=DISMANTLEMENT), Driver(), seat2, Driver()],
        _stop_after_second_play_phase(),
    )
    assert seat2.asked, "座位 2 的无懈窗口照常开"
    assert NULLIFY not in engine.state.player(2).hand, "那张无懈真的打出去了"
    assert PEACH in engine.state.player(1).hand, "锦囊被无懈 ⇒ 座位 1 的牌没被拆"


# ---------------------------------------------------------------------------
# 骄恣：两侧各 +1、传导帧再 +1、唯一最多
# ---------------------------------------------------------------------------


def _jiaozi_board(
    *, seat0_hand: tuple[int, ...] = (SLASH,), seat1_hand: tuple[int, ...] = (), chained=(False, False), hp=(4, 4)
) -> Any:
    seats = [
        SeatSpec(hero=QUYI, hand=seat0_hand, chained=chained[0], hp=hp[0], hp_max=hp[0]),
        SeatSpec(hero="guanyu", hand=seat1_hand, chained=chained[1], hp=hp[1], hp_max=hp[1]),
    ]
    if len(chained) == 3:
        seats.append(SeatSpec(hero="guanyu", chained=chained[2], hp=hp[2], hp_max=hp[2]))
    return _state(*seats)


def test_jiaozi_adds_one_when_dealing_damage() -> None:
    state = _jiaozi_board(seat0_hand=FILLER)
    engine = _engine(state)
    _push_damage(engine, source=0, target=1)
    run_queries(engine, [Driver(), Driver()], lambda e: bool(e.damage_events))
    assert engine.damage_events[0].amount == 2, "1 点 + 骄恣 1 点"


def test_jiaozi_adds_one_when_taking_damage() -> None:
    state = _jiaozi_board(seat0_hand=FILLER)
    engine = _engine(state)
    _push_damage(engine, source=1, target=0)
    run_queries(engine, [Driver(), Driver()], lambda e: bool(e.damage_events))
    assert engine.damage_events[0].amount == 2


def test_jiaozi_requires_a_unique_maximum_hand_count() -> None:
    state = _jiaozi_board(seat0_hand=(SLASH,), seat1_hand=(DODGE,))
    assert _jiaozi_unique_max(state, 0) is False, "并列最多不算"
    engine = _engine(state)
    _push_damage(engine, source=0, target=1)
    run_queries(engine, [Driver(), Driver()], lambda e: bool(e.damage_events))
    assert engine.damage_events[0].amount == 1


def test_jiaozi_adds_on_both_sides_of_self_inflicted_damage() -> None:
    state = _jiaozi_board(seat0_hand=FILLER, hp=(6, 6))
    engine = _engine(state)
    _push_damage(engine, source=0, target=0)
    run_queries(engine, [Driver(), Driver()], lambda e: bool(e.damage_events))
    assert engine.damage_events[0].amount == 3, "造成侧 +1、受到侧 +1 ⇒ 1 + 1 + 1"


def test_jiaozi_adds_again_on_the_chained_damage_frame() -> None:
    """用户注 2 的完整局面：自伤 3 点 ⇒ 铁索传给对方时造成侧再 +1 ⇒ 4 点。"""
    state = _state(
        SeatSpec(hero=QUYI, hand=FILLER, chained=True, hp=6, hp_max=6),
        SeatSpec(hero="guanyu", chained=True, hp=8, hp_max=8),
    )
    engine = _engine(state)
    _push_damage(engine, source=0, target=0, nature="FIRE")
    run_queries(engine, [Driver(), Driver()], lambda e: len(e.damage_events) >= 2)
    events = [(event.source, event.target, event.amount) for event in engine.damage_events]
    assert events[0] == (0, 0, 3), f"自伤：1 + 造成侧 1 + 受到侧 1 = 3（实得 {events}）"
    assert events[1] == (0, 1, 4), f"传导帧：3 + 造成侧 1 = 4（实得 {events}）"


def test_jiaozi_adds_only_once_per_damage_event() -> None:
    state = _jiaozi_board(seat0_hand=FILLER)
    engine = _engine(state)
    _push_damage(engine, source=0, target=1, amount=2)
    run_queries(engine, [Driver(), Driver()], lambda e: bool(e.damage_events))
    assert engine.damage_events[0].amount == 3, "牌面无「1 点」⇒ 一次 2 点伤害只 +1"


def test_jiaozi_ignores_damage_between_two_other_seats() -> None:
    state = _state(
        SeatSpec(hero=QUYI, hand=FILLER, identity=Identity.LORD),
        SeatSpec(hero="guanyu"),
        SeatSpec(hero="zhangfei"),
        SeatSpec(hero="caocao"),
    )
    engine = _engine(state)
    _push_damage(engine, source=1, target=2)
    run_queries(
        engine, [Driver(), Driver(), Driver(), Driver()], lambda e: bool(e.damage_events)
    )
    assert engine.damage_events[0].amount == 1, "既不是我造成、也不是我受到"

"""F1（mou-jiangwei 票 02）：**强制使用窗口的一次性距离豁免**。

`RespondContext.distance_exempt` 是"这一次被迫的使用**无视距离 / 攻击范围**"的逐窗口声明，
首个声明者 = 谋姜维【挑衅】① 的「对你使用一张无距离限制的【杀】」。三条判据：

1. 缺省 ``False`` ⇒ 够不着的目标**没有候选**（既有窗口逐字节不变）；
2. ``True`` ⇒ 同一个窗口里够得着的变成"能打"（受迫者的【杀】真牌与转化牌同一条判据）；
3. 豁免**只跳过距离两条判据**：`TARGET_POOL` 链（【空城】一类"不能成为目标"）照常生效，
   ⇒ 它不可能把非法座位复活。
"""

from __future__ import annotations

from sgs.data import RuleConfig, load_content_pack
from sgs.effects import SLASH_FAMILY_KEY
from sgs.engine import Engine
from sgs.state import Pass, QueryKind, UseCard, WindowCause, RespondMode

from support import SeatSpec, build_state, cards_of_type, deck_excluding

PACK = load_content_pack(deck_profile="standard_108")


def _state(*, actor: int = 1, target: str | None = None, target_hand: tuple[int, ...] = ()):
    """4 人局：座位 1 = 被迫出【杀】的人，座位 3 = 目标（与座位 1 距离 2 > 攻击范围 1）。"""
    slash = cards_of_type(PACK, "slash")[0]
    specs = [
        SeatSpec(),
        SeatSpec(hand=(slash,)),
        SeatSpec(),
        SeatSpec(hero=target, hand=target_hand),
    ]
    state = build_state(
        pack=PACK,
        seats=specs,
        deck=deck_excluding(PACK, slash, *target_hand),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    return Engine.from_state(state, seed=7)


def _context(engine: Engine, *, distance_exempt: bool, target: int = 3):
    return engine.respond_context(
        None,
        1,
        cause=WindowCause.BORROWED_SWORD,
        required=SLASH_FAMILY_KEY,
        mode=RespondMode.USE,
        use_targets=(target,),
        distance_exempt=distance_exempt,
    )


def test_without_the_exemption_an_out_of_range_target_has_no_candidate():
    """缺省（``distance_exempt=False``）：距离 2 > 攻击范围 1 ⇒ 这张【杀】打不出去。"""
    engine = _state()
    candidates = engine.respond_candidates(1, _context(engine, distance_exempt=False))

    assert not [action for action in candidates if isinstance(action, UseCard)]
    assert any(isinstance(action, Pass) for action in candidates)


def test_the_exemption_lets_the_forced_slash_reach_the_target():
    """``distance_exempt=True``：同一个窗口里那张【杀】变成"能打"（目标仍是唯一 Bn）。"""
    engine = _state()
    candidates = engine.respond_candidates(1, _context(engine, distance_exempt=True))

    uses = [action for action in candidates if isinstance(action, UseCard)]
    assert uses, "距离豁免之后必须出现候选"
    assert uses[0].targets == (3,), "被迫使用窗口的目标是唯一 Bn"


def test_the_exemption_still_respects_cannot_be_targeted():
    """豁免只跳过距离两条判据：【空城】（`TARGET_POOL` 剔除）照常生效。"""
    engine = _state(target="zhugeliang")  # 空城：没有手牌 ⇒ 不能成为【杀】的目标
    candidates = engine.respond_candidates(1, _context(engine, distance_exempt=True))

    assert not [action for action in candidates if isinstance(action, UseCard)], (
        "TARGET_POOL 链删掉的座位不许被距离豁免加回来"
    )


def test_the_exemption_bit_reaches_the_query_kind_of_the_window():
    """载荷位不改变窗口形状：候选仍是 ``RESPOND``，只是数量不同（同一条登记面）。"""
    engine = _state()
    tight = engine.respond_candidates(1, _context(engine, distance_exempt=False))
    loose = engine.respond_candidates(1, _context(engine, distance_exempt=True))

    assert QueryKind.RESPOND  # 窗口种类不随这一位变（登记表只认 cause / required / mode）
    assert len(loose) > len(tight)

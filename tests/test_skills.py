"""技能机制与装备触发效果（施工票 30）。

落点与票 17 §"测试缝"一致：

- **规则函数 / 只读真源**（少量直接单测，M1 先例）：``target_is_effective`` 的青釭剑 ×
  仁王盾、``transformed_slash`` 的转化牌面事实、``legal_actions_for`` 的提供者序列、
  ``resolve_instances`` / ``instance_key`` / ``prune_skill_state`` 的实例模型。
- **库门面**（唯一"真"缝）：``Engine.from_state`` 的人为局面 + 脚本玩家，断言记录流里的
  发动询问、判定帧、伤害扣减 / 防止、牌移动与虚拟牌。

不测 ``CATALOG`` / 修饰器挂点 / ``OPS`` 注册表的内部结构（票 17 §"明确不开的缝"）；
行为全部经候选、询问、时机与 delta 流观测。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from sgs.data import Color, Gender, RuleConfig, load_content_pack
from sgs.effects import (
    legal_actions_for,
    target_is_effective,
)
from sgs.engine import Engine, IllegalActionError
from sgs.resolution import Tag, has_tag
from sgs.skills import (
    CATALOG,
    instance_key,
    is_equipped,
    prune_skill_state,
    resolve_instances,
    transformed_card,
    transformed_slash,
)
from sgs.skills import catalog as catalog_module
from sgs.state import (
    ActivateSkill,
    DodgeContext,
    FrameKind,
    Pass,
    PlayCard,
    Phase,
    QueryKind,
    SelectCards,
    SelectOption,
    SelectOptionContext,
    SelectOptions,
    UseCard,
    Zone,
)
from sgs.timing import Timing

from support import (
    PassPlayer,
    RecordingPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    ran_timing,
    run_until,
)

PACK = load_content_pack(deck_profile="standard_108")


def _cards(type_id: str) -> list[int]:
    return cards_of_type(PACK, type_id)


def _first_by_color(type_id: str, *, black: bool) -> int:
    from sgs.data import color_of_suit

    wanted = Color.BLACK if black else Color.RED
    return next(
        card_id
        for card_id in _cards(type_id)
        if color_of_suit(PACK.deck.cards[card_id].suit) is wanted
    )


QINGGANG = _cards("qinggang_sword")[0]
RENWANG = _cards("renwang_shield")[0]
ICE_SWORD = _cards("ice_sword")[0]
QILIN = _cards("qilin_bow")[0]
DOUBLE_SWORD = _cards("double_sword")[0]
GREEN_DRAGON = _cards("green_dragon_blade")[0]
AXE = _cards("axe")[0]
EIGHT_DIAGRAMS = _cards("eight_diagrams")[0]
SERPENT = _cards("serpent_spear")[0]
CROSSBOW = _cards("crossbow")[0]
JUYING = _cards("jueying")[0]
CHITU = _cards("chitu")[0]
SLASH = _cards("slash")[0]
BLACK_SLASH = _first_by_color("slash", black=True)
RED_SLASH = _first_by_color("slash", black=False)


# ---------------------------------------------------------------------------
# 脚本玩家
# ---------------------------------------------------------------------------


class Scripted:
    """一个座位：先跑 ``handler``，返回 ``None`` 时退到最小应答（结束阶段 / 放弃）。"""

    def __init__(self, handler=None) -> None:
        self._handler = handler
        self._fallback = RecordingPlayer()

    def respond(self, query):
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


def _deck_excluding(*used: int) -> tuple[int, ...]:
    """其余全部实体牌（不够会短摸平局，构造局面必须把牌堆补满）。"""
    excluded = set(used)
    return tuple(card_id for card_id in range(len(PACK.deck.cards)) if card_id not in excluded)


def _judge_deck(judge_card: int, *, used: tuple[int, ...] = ()) -> tuple[int, ...]:
    """把 ``judge_card`` 放在**第 3 张**：摸牌阶段先取走前两张，判定取到的就是它。"""
    excluded = set(used) | {judge_card}
    fillers = [card_id for card_id in range(len(PACK.deck.cards)) if card_id not in excluded]
    first, second = fillers[0], fillers[1]
    rest = [card_id for card_id in fillers[2:]]
    return (first, second, judge_card, *rest)


def _run(state, players, stop, seed: int = 1):
    engine = Engine.from_state(state, seed=seed)
    run_until(engine, players, stop)
    return engine


def _slash_use(query, card_id: int, target: int):
    return _find(
        query,
        lambda action: isinstance(action, UseCard)
        and action.card.card_id == card_id
        and action.targets == (target,),
    )


def _select_slot_of(query, card_id: int):
    """挑**可见槽**上那张实体牌的动作（按槽位序号选中它）。

    隐藏槽（``slot.card is None``）认不出牌面，故本 helper 只服务"目标装备区"这类
    可见面的用例（票 10 的【麒麟弓】/【寒冰剑】驱动脚本）。
    """
    for index, slot in enumerate(query.slots):
        if slot.card is not None and slot.card.card_id == card_id:
            return _find(
                query, lambda action, i=index: isinstance(action, SelectCards) and action.picks == (i,)
            )
    return None


def _use_frame_popped(engine) -> bool:
    return any(
        record.kind == "frame" and record.op == "pop" and record.frame_kind is FrameKind.USE
        for record in engine.records
    )


def _has_query(engine, kind: str, *, skill_id: str | None = None) -> bool:
    for record in engine.records:
        if record.kind != "query" or record.query.kind != kind:
            continue
        if skill_id is None or getattr(record.query, "skill_id", None) == skill_id:
            return True
    return False


def _moves_of(engine, card_id: int) -> list[tuple[str, str, str]]:
    return [
        (record.from_zone.zone.value, record.to_zone.zone.value, record.reason.value)
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and [card.card_id for card in record.cards] == [card_id]
    ]


# ---------------------------------------------------------------------------
# 青釭剑 × 仁王盾：EFFECTIVENESS 链上的 ignore_armor（票 07 §3 / 票 30）
# ---------------------------------------------------------------------------


def test_qinggang_sword_makes_a_black_slash_ignore_the_targets_renwang_shield():
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(equip=(QINGGANG,)), SeatSpec(equip=(RENWANG,))],
        turn_seat=0,
    )

    assert target_is_effective(state, state.card(BLACK_SLASH), 0, 1) is True, (
        "青釭剑在 EFFECTIVENESS 链上先置 ignore_armor，仁王盾不再把黑杀判为无效"
    )


def test_qinggang_sword_only_ignores_armor_for_its_holders_own_slash():
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(equip=(QINGGANG, RENWANG))],
        turn_seat=0,
    )

    assert target_is_effective(state, state.card(BLACK_SLASH), 0, 1) is False, (
        "青釭剑在目标身上：它不压制自己的防具，座位 0 的黑杀照常被仁王盾挡下"
    )


def test_qinggang_sword_does_not_change_effectiveness_for_non_slash_cards():
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(equip=(QINGGANG,)), SeatSpec(equip=(RENWANG,))],
        turn_seat=0,
    )

    assert target_is_effective(state, state.card(RED_SLASH), 0, 1) is True


# ---------------------------------------------------------------------------
# 寒冰剑：防止伤害 + 依次弃两张（帧级 prevented）
# ---------------------------------------------------------------------------


def test_ice_sword_prevents_the_damage_and_discards_two_of_the_targets_cards():
    first, second = _cards("slash")[1], _cards("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH,), equip=(ICE_SWORD,)),
            SeatSpec(hand=(first, second)),
        ],
        deck=_deck_excluding(SLASH, ICE_SWORD, first, second),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        if query.kind == "SKILL_ACTIVATION":
            return _find(query, lambda action: isinstance(action, ActivateSkill))
        if query.kind == "SELECT_CARDS":
            return _find(query, lambda action: isinstance(action, SelectCards))
        return None

    def defender(query):
        if query.kind == "DODGE":
            return _find(query, lambda action: isinstance(action, Pass))
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(defender)],
        lambda engine: _use_frame_popped(engine),
    )

    assert engine.state.player(1).hp == 4, "防止伤害 ⇒ 不扣体力"
    assert not any(
        record.kind == "delta" and record.delta_type == "hp_change" for record in engine.records
    ), "防止伤害不新增 delta"
    assert not any(
        record.kind == "frame" and record.frame_kind is FrameKind.LIFE_DECREASE
        for record in engine.records
    ), "防止伤害不新增时机 / 帧"
    assert _has_query(engine, "SKILL_ACTIVATION", skill_id="equip.ice_sword")
    assert _moves_of(engine, first) == [("hand", "discard", "DISCARD")]
    assert _moves_of(engine, second) == [("hand", "discard", "DISCARD")]


def test_ice_sword_clamps_to_the_targets_available_cards():
    """池不足退化：目标只有一张牌 ⇒ 只弃一张，不卡死（票 19 §6）。"""
    only = _cards("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(SLASH,), equip=(ICE_SWORD,)), SeatSpec(hand=(only,))],
        deck=_deck_excluding(SLASH, ICE_SWORD, only),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        if query.kind == "SKILL_ACTIVATION":
            return _find(query, lambda action: isinstance(action, ActivateSkill))
        if query.kind == "SELECT_CARDS":
            return _find(query, lambda action: isinstance(action, SelectCards))
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(lambda q: _find(q, lambda a: isinstance(a, Pass)) if q.kind == "DODGE" else None)],
        lambda engine: _use_frame_popped(engine),
    )

    assert _moves_of(engine, only) == [("hand", "discard", "DISCARD")]
    assert engine.state.player(1).hp == 4


def test_ice_sword_two_rounds_cannot_pick_the_same_card():
    """两轮**不能选同一张牌**（票 10 的守门测试）：第一轮搬走的那张不再出现在第二轮的面里。

    驱动脚本两轮都**先试着挑同一个可见槽**（``JUYING``）：只要第一轮的弃置是**立即搬走**
    （迁移前后的既定语义），第二轮的面里就没有它，脚本退到"挑第一个槽"从而拿走 ``CHITU``。
    若改成"先收集两张、提交点再一起弃"，第二轮的面里 ``JUYING`` 还在，它会被选第二遍
    ——``CHITU`` 一张都不动，断言立刻变红。
    """
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH,), equip=(ICE_SWORD,)),
            SeatSpec(equip=(JUYING, CHITU)),
        ],
        deck=_deck_excluding(SLASH, ICE_SWORD, JUYING, CHITU),
        turn_seat=0,
    )

    rounds: list[int] = []

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        if query.kind == "SKILL_ACTIVATION":
            return _find(query, lambda action: isinstance(action, ActivateSkill))
        if query.kind == "SELECT_CARDS":
            rounds.append(len(query.slots))
            return _select_slot_of(query, JUYING) or _find(
                query, lambda action: isinstance(action, SelectCards)
            )
        return None

    engine = _run(
        state,
        [
            Scripted(attacker),
            Scripted(lambda q: _find(q, lambda a: isinstance(a, Pass)) if q.kind == "DODGE" else None),
        ],
        lambda engine: _use_frame_popped(engine),
    )

    assert len(rounds) == 2, "固定两轮（目标有两张牌）"
    assert rounds[1] == 1, "第二轮的面里第一轮那张已经不在了（逐张立即搬走）"
    assert _moves_of(engine, JUYING) == [("equip", "discard", "DISCARD")]
    assert _moves_of(engine, CHITU) == [("equip", "discard", "DISCARD")]
    assert engine.state.player(1).hp == 4, "防止伤害照旧"


def test_ice_sword_asks_nothing_when_the_target_has_no_cards():
    """目标没牌 ⇒ **不发没有候选的询问**，但"防止此伤害"照旧（票 10）。"""
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(SLASH,), equip=(ICE_SWORD,)), SeatSpec()],
        deck=_deck_excluding(SLASH, ICE_SWORD),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        if query.kind == "SKILL_ACTIVATION":
            return _find(query, lambda action: isinstance(action, ActivateSkill))
        return None

    engine = _run(
        state,
        [
            Scripted(attacker),
            Scripted(lambda q: _find(q, lambda a: isinstance(a, Pass)) if q.kind == "DODGE" else None),
        ],
        lambda engine: _use_frame_popped(engine),
    )

    assert _has_query(engine, "SKILL_ACTIVATION", skill_id="equip.ice_sword")
    assert not _has_query(engine, "SELECT_CARDS"), "池为空 ⇒ 一个选牌询问都不发"
    assert engine.state.player(1).hp == 4, "没有牌可弃也照样防止伤害"


def test_ice_sword_round_two_asks_again_after_an_inline_suspension():
    """"每轮提交"（票 16）在这个手写循环里的形状 = **帧内游标 + 每轮独立缓存键**。

    第 1 轮立即搬走（= 提交）；搬掉的若是装备，`move_in_frame` 会内联派发【枭姬】并
    **挂起**，钩子带 ``"stay"`` 重入。重入时游标已在**搬牌之前**前进到 1，故问的是
    ``ice_sword:1``（第 2 轮、面里已经少了第 1 轮那张），而不是因入口刚置的
    ``Tag.PREVENTED`` 短路掉这次询问 —— 也不会把已提交的第 1 轮再搬一遍。
    """
    only = _cards("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH,), equip=(ICE_SWORD,)),
            SeatSpec(hero="sunshangxiang", hand=(only,), equip=(JUYING,)),
        ],
        deck=_deck_excluding(SLASH, ICE_SWORD, JUYING, only),
        turn_seat=0,
    )

    faces: list[tuple[int, bool]] = []  # (面内槽数, 这一步有没有 Pass 候选)

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        if query.kind == "SKILL_ACTIVATION":
            return _find(query, lambda action: isinstance(action, ActivateSkill))
        if query.kind == "SELECT_CARDS":
            round_index = len(faces)
            faces.append(
                (len(query.slots), any(isinstance(a, Pass) for a in query.legal_actions))
            )
            if round_index == 0:
                return _select_slot_of(query, JUYING)
            return _find(
                query, lambda action: isinstance(action, SelectCards) and action.picks == (0,)
            )
        return None

    def defender(query):
        if query.kind in ("DODGE", "SKILL_ACTIVATION"):
            # 拒绝【枭姬】：它**被问到**本身即证明"弃置装备"内联挂起过（重入的驱动源）。
            return _find(query, lambda action: isinstance(action, Pass))
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(defender)],
        lambda engine: _use_frame_popped(engine),
    )

    assert _has_query(engine, "SKILL_ACTIVATION", skill_id="hero.sunshangxiang.xiaoji"), (
        "第 1 轮搬装备触发【枭姬】：钩子挂起 ⇒ _ice_sword 必须重入"
    )
    assert [slots for slots, _ in faces] == [2, 1], (
        "两轮各一问：第 1 轮的面 = 手牌 + 装备；第 2 轮的面只剩手牌（第 1 轮那张已立即搬走）"
    )
    assert not any(passable for _, passable in faces), (
        "弃置两张是强制的（``optional=False``）⇒ 寒冰剑的轮内没有 Pass 候选"
    )
    assert _moves_of(engine, JUYING) == [("equip", "discard", "DISCARD")], (
        "已提交的第 1 轮不因挂起 / 重入而回滚或重放"
    )
    assert _moves_of(engine, only) == [("hand", "discard", "DISCARD")]
    assert engine.state.player(1).hp == 4, "防止伤害照旧（``PREVENTED`` 只置一次、不短路）"


class _IceSwordHost:
    """【寒冰剑】两轮循环的最小宿主（只实现 :func:`_ice_sword` 用到的那几张面）。

    "轮内没有答案"这条出口经真实引擎走不到（``optional=False`` ⇒ 没有 ``Pass`` 候选，
    池空又由 ``has_zone_cards`` 提前挡住），故把断言直接钉在**循环本身**上：给宿主喂
    逐轮的答案，看已提交的轮在"下一轮没有答案"时是否被回滚。
    """

    def __init__(self, state, answers) -> None:
        self.state = state
        self._answers = list(answers)
        self.keys: list[str] = []
        self.moves: list[tuple[int, ...]] = []

    @staticmethod
    def suspended(value):
        return value == "SUSPEND"

    def has_zone_cards(self, seat: int) -> bool:
        return bool(self.state.player(seat).hand or self.state.player(seat).equip)

    def ask_selection(self, frame, *, owner, key, actor, timing, spec, build_face):
        del frame, owner, actor, timing, spec, build_face
        self.keys.append(key)
        return self._answers.pop(0) if self._answers else ()

    def move_in_frame(self, frame, refs, *, to_zone, reason, owner, actor):
        del frame, to_zone, reason, owner, actor
        self.moves.append(tuple(ref.card_id for ref in refs))
        return None


def test_ice_sword_a_round_without_an_answer_stops_the_loop_and_keeps_the_committed_round():
    """取消 / 无答案**只停循环**，不撤销已应用的轮次（票 16 的"每轮提交"）。

    第 1 轮答了牌（立即搬走 = 提交）、第 2 轮没有答案 ⇒ 循环收尾；已提交的第 1 轮留在
    弃牌堆里，也没有第三个缓存键。``Tag.PREVENTED`` 在入口置上（重复置入幂等）。
    """
    first, second = _cards("peach")[0], _cards("peach")[1]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hand=(first, second))],
        turn_seat=0,
    )
    host = _IceSwordHost(state, [(first,), ()])
    frame = SimpleNamespace(data={"target": 1, "skill_owner": 0})

    assert catalog_module._ice_sword(host, frame) is None

    assert host.keys == ["ice_sword:0", "ice_sword:1"], "每轮一个独立缓存键"
    assert host.moves == [(first,)], "第 2 轮无答案只停循环：已提交的第 1 轮不回滚"
    assert frame.data["ice_sword_done"] == 1, "游标停在已提交的那个轮次上"
    assert frame.data["ice_sword_finished"] is True, "无答案 ⇒ 本帧收尾，不再问"
    assert has_tag(frame, Tag.PREVENTED), "入口置一次（重复置入是幂等的）"


def test_ice_sword_a_suspended_move_resumes_at_the_next_round_without_replaying_it():
    """``"stay"`` 透传 + 重入续跑：搬牌挂起时**不重放**已提交的轮，续跑从下一轮的键接上。

    宿主第 1 次 ``move_in_frame`` 返回 ``"stay"``（模拟内联挂起）。重入（同一个帧再调一次
    ``_ice_sword``）时，游标已在搬牌之前前进 ⇒ 直接问 ``ice_sword:1``（第 2 轮），已提交的
    那张不会被重放；两轮共用同一个帧标签袋。
    """
    first, second = _cards("peach")[0], _cards("peach")[1]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec(hand=(first, second))],
        turn_seat=0,
    )

    class _Suspending(_IceSwordHost):
        def move_in_frame(self, frame, refs, *, to_zone, reason, owner, actor):
            del frame, to_zone, reason, owner, actor
            self.moves.append(tuple(ref.card_id for ref in refs))
            return "stay" if len(self.moves) == 1 else None

    host = _Suspending(state, [(first,), (second,)])
    frame = SimpleNamespace(data={"target": 1, "skill_owner": 0})

    assert catalog_module._ice_sword(host, frame) == "stay", "搬牌挂起 ⇒ 让出控制权"
    assert host.keys == ["ice_sword:0"]
    assert host.moves == [(first,)]
    assert frame.data["ice_sword_done"] == 1
    assert "ice_sword_finished" not in frame.data, "挂起不是收尾"

    assert catalog_module._ice_sword(host, frame) is None, "续跑走完第 2 轮"
    assert host.keys == ["ice_sword:0", "ice_sword:1"], "续跑从下一轮的键接上"
    assert host.moves == [(first,), (second,)], "已提交的第 1 轮不重放"
    assert frame.data["ice_sword_finished"] is True
    assert has_tag(frame, Tag.PREVENTED)
    assert frame.data["ice_sword_finished"] is True


# ---------------------------------------------------------------------------
# 麒麟弓：造成伤害时可弃目标一张坐骑
# ---------------------------------------------------------------------------


def test_qilin_bow_discards_a_mount_of_the_damage_target():
    mount = JUYING
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(SLASH,), equip=(QILIN,)), SeatSpec(equip=(mount,))],
        deck=_deck_excluding(SLASH, QILIN, mount),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        if query.kind == "SKILL_ACTIVATION":
            return _find(query, lambda action: isinstance(action, ActivateSkill))
        if query.kind == "SELECT_CARDS":
            return _find(query, lambda action: isinstance(action, SelectCards))
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(lambda q: _find(q, lambda a: isinstance(a, Pass)) if q.kind == "DODGE" else None)],
        lambda engine: _use_frame_popped(engine),
    )

    assert _has_query(engine, "SKILL_ACTIVATION", skill_id="equip.qilin_bow")
    assert _moves_of(engine, mount) == [("equip", "discard", "DISCARD")]
    assert engine.state.player(1).hp == 3, "麒麟弓只弃坐骑，不防止伤害"


def test_qilin_bow_offers_only_the_targets_mounts():
    """选取面**只**铺目标的坐骑槽（票 10）：同区的武器 / 防具不进面，也不能被弃。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH,), equip=(QILIN,)),
            SeatSpec(equip=(QINGGANG, JUYING)),
        ],
        deck=_deck_excluding(SLASH, QILIN, QINGGANG, JUYING),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        if query.kind == "SKILL_ACTIVATION":
            return _find(query, lambda action: isinstance(action, ActivateSkill))
        if query.kind == "SELECT_CARDS":
            return _select_slot_of(query, JUYING) or _find(
                query, lambda action: isinstance(action, SelectCards)
            )
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(lambda q: _find(q, lambda a: isinstance(a, Pass)) if q.kind == "DODGE" else None)],
        lambda engine: _use_frame_popped(engine),
    )

    step = _cost_step_query(engine, actor=0)
    assert _offered_card_ids(step) == [JUYING], "面里只有坐骑（武器【青釭剑】不在其中）"
    assert tuple(step.spec.seats or ()) == (1,), (
        "公开区选牌必须声明座位维（spec.seats）⇒ 前端 public-zone-pick 在牌桌上直选"
    )
    assert _moves_of(engine, JUYING) == [("equip", "discard", "DISCARD")]
    assert _moves_of(engine, QINGGANG) == [], "同区的非坐骑一张都不动"
    assert QINGGANG in engine.state.player(1).equip


def test_declining_a_non_locked_activation_skips_the_hook():
    """答 ``Pass``（不发动）⇒ 技能不生效（`GLOSSARY.md` 的**发动**）。"""
    mount = JUYING
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(SLASH,), equip=(QILIN,)), SeatSpec(equip=(mount,))],
        deck=_deck_excluding(SLASH, QILIN, mount),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        if query.kind == "SKILL_ACTIVATION":
            return _find(query, lambda action: isinstance(action, Pass))
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(lambda q: _find(q, lambda a: isinstance(a, Pass)) if q.kind == "DODGE" else None)],
        lambda engine: _use_frame_popped(engine),
    )

    assert _has_query(engine, "SKILL_ACTIVATION", skill_id="equip.qilin_bow")
    assert not _has_query(engine, "SELECT_CARDS"), "不发动 ⇒ 不构造弃坐骑的选取询问"
    assert mount in engine.state.player(1).equip
    assert engine.state.player(1).hp == 3, "不发动麒麟弓 ⇒ 照常受伤"


def test_the_slash_canceled_seam_only_fires_for_the_slash_owner():
    """【青龙偃月刀】只对**持有者自己**的【杀】被抵消时生效（票 12 §4）。"""
    dodge = _cards("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH,)),
            SeatSpec(hand=(dodge,), equip=(GREEN_DRAGON,)),
        ],
        deck=_deck_excluding(SLASH, dodge, GREEN_DRAGON),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        return None

    def defender(query):
        if query.kind == "DODGE":
            return _find(query, lambda action: isinstance(action, UseCard))
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(defender)],
        lambda engine: _use_frame_popped(engine),
    )

    assert not _has_query(engine, "SKILL_ACTIVATION", skill_id="equip.green_dragon_blade"), (
        "被抵消的是座位 0 的【杀】，座位 1 的青龙偃月刀不得被问"
    )
    slash_actions = [
        record
        for record in engine.records
        if record.kind == "action"
        and getattr(record.action, "kind", None) == "UseCard"
        and record.action.card.type == "slash"
    ]
    assert len(slash_actions) == 1, "没有续杀"
    assert engine.state.player(1).hp == 4, "闪抵消，未受伤"


def test_renwang_shield_blocks_a_transformed_black_slash():
    """两张黑牌的丈八蛇矛【杀】仍有黑色，被【仁王盾】挡（U-4 的裁定）。"""
    from sgs.data import color_of_suit

    blacks = [
        card_id
        for card_id in _cards("slash")
        if color_of_suit(PACK.deck.cards[card_id].suit) is Color.BLACK
    ]
    state = build_state(
        pack=PACK, seats=[SeatSpec(equip=(RENWANG,)), SeatSpec()], turn_seat=0
    )
    card = transformed_slash(state, (blacks[0], blacks[1]))

    assert card.color is Color.BLACK
    assert target_is_effective(state, card, 1, 0) is False, "转化黑杀照常被仁王盾挡"


# ---------------------------------------------------------------------------
# 雌雄双股剑：SELECT_OPTION（选择权在目标）+ 性别判据
# ---------------------------------------------------------------------------


def test_double_sword_offers_the_choice_to_the_target_of_opposite_gender():
    other = _cards("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH,), equip=(DOUBLE_SWORD,), gender=Gender.MALE),
            SeatSpec(hand=(other,), gender=Gender.FEMALE),
        ],
        deck=_deck_excluding(SLASH, DOUBLE_SWORD, other),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        if query.kind == "SKILL_ACTIVATION":
            return _find(query, lambda action: isinstance(action, ActivateSkill))
        return None

    def defender(query):
        if query.kind == "DODGE":
            return _find(query, lambda action: isinstance(action, Pass))
        if query.kind == "SELECT_OPTION":
            return _find(query, lambda action: isinstance(action, SelectOption) and action.choice == "draw_one")
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(defender)],
        lambda engine: _use_frame_popped(engine),
    )

    option_query = next(
        record.query
        for record in engine.records
        if record.kind == "query" and record.query.kind == "SELECT_OPTION"
    )
    assert option_query.options == ("discard_one", "draw_one")
    assert option_query.actor == 1, "选择权在目标"
    assert any(
        record.kind == "action"
        and getattr(record.action, "kind", None) == "SelectOption"
        and record.action.choice == "draw_one"
        for record in engine.records
    )


def test_double_sword_hides_the_discard_option_when_the_target_has_no_hand_cards():
    """付不起的组合不进候选（票 19 §6）：目标无手牌 ⇒ 只剩"令你摸一张"。"""
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH,), equip=(DOUBLE_SWORD,), gender=Gender.MALE),
            SeatSpec(gender=Gender.FEMALE),
        ],
        deck=_deck_excluding(SLASH, DOUBLE_SWORD),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        if query.kind == "SKILL_ACTIVATION":
            return _find(query, lambda action: isinstance(action, ActivateSkill))
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(lambda q: _find(q, lambda a: isinstance(a, Pass)) if q.kind == "DODGE" else None)],
        lambda engine: _use_frame_popped(engine),
    )

    option_query = next(
        record.query
        for record in engine.records
        if record.kind == "query" and record.query.kind == "SELECT_OPTION"
    )
    assert option_query.options == ("draw_one",)
    assert not _has_query(engine, "SELECT_CARDS"), (
        "只剩「令其摸一张」这一支 ⇒ 没有「选一张手牌」的步骤（票 17 复现核对第 2 条）"
    )


def test_double_sword_does_not_trigger_for_same_gender_targets():
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH,), equip=(DOUBLE_SWORD,), gender=Gender.MALE),
            SeatSpec(gender=Gender.MALE),
        ],
        deck=_deck_excluding(SLASH, DOUBLE_SWORD),
        turn_seat=0,
    )

    engine = _run(
        state,
        [
            Scripted(lambda q: _slash_use(q, SLASH, 1) if q.kind == "PLAY_PHASE" else None),
            Scripted(lambda q: _find(q, lambda a: isinstance(a, Pass)) if q.kind == "DODGE" else None),
        ],
        lambda engine: _use_frame_popped(engine),
    )

    assert not _has_query(engine, "SELECT_OPTION")
    assert not _has_query(engine, "SKILL_ACTIVATION", skill_id="equip.double_sword")


def test_double_sword_discards_the_chosen_card_to_the_discard_pile():
    """目标答"弃一张手牌" ⇒ 那张牌真进弃牌堆，且使用者**不**摸牌（票 17 复现核对第 3 条）。

    与上面那条"令其摸一张"的用例互斥：一次使用只冻结一份应答，故两条分支各一条用例。
    这条同时钉住"选中的牌立即搬走"——只断言"问了"会让"答了却什么都不发生"（票 13 的
    【流离】事故）照样通过。
    """
    other = _cards("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH,), equip=(DOUBLE_SWORD,), gender=Gender.MALE),
            SeatSpec(hand=(other,), gender=Gender.FEMALE),
        ],
        deck=_deck_excluding(SLASH, DOUBLE_SWORD, other),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        if query.kind == "SKILL_ACTIVATION":
            return _find(query, lambda action: isinstance(action, ActivateSkill))
        return None

    def defender(query):
        if query.kind == "DODGE":
            return _find(query, lambda action: isinstance(action, Pass))
        if query.kind == "SELECT_OPTION":
            return _find(
                query,
                lambda action: isinstance(action, SelectOption)
                and action.choice == "discard_one",
            )
        if query.kind == "SELECT_CARDS":
            return _find(query, lambda action: isinstance(action, SelectCards))
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(defender)],
        lambda engine: _use_frame_popped(engine),
    )

    option_query = next(
        record.query
        for record in engine.records
        if record.kind == "query" and record.query.kind == "SELECT_OPTION"
    )
    assert option_query.options == ("discard_one", "draw_one")
    assert option_query.actor == 1, "选择权在目标"
    assert _moves_of(engine, other) == [("hand", "discard", "DISCARD")], (
        "目标选中的那张手牌必须真的落进弃牌堆（答了却无事发生是票 13 的【流离】事故）"
    )
    assert not any(
        record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason.value == "draw"
        and record.to_zone.seat == 0
        and record.seq > option_query.seq
        for record in engine.records
    ), "目标是弃牌而不是让使用者摸牌；询问之后使用者这条链上不该有摸牌"


def test_double_sword_does_not_reask_the_option_after_a_suspended_discard():
    """【雌雄双股剑】弃最后一张手牌触发【连营】挂起；续跑不得再向同一目标问选项。

    票 11（ai-qeval 票 06 的 sealed 参考局撞到）：目标弃掉最后一张手牌后
    ``move_in_frame`` 派发失去牌后钩子并挂起；续跑重新进入 ``_double_sword`` 时
    目标手里已没有牌 ⇒ 选项从 ``(discard_one, draw_one)`` 变成 ``(draw_one,)``。
    旧代码在挂起后仍以同一个 ``skill_id`` / actor 再问一次，帧内缓存里的旧答案
    ``discard_one`` 被缓存护栏判成非法（RuntimeError）。本用例走真实引擎：
    目标界陆逊、【连营】接受并挂起，续跑后只应看到**一次**选项询问。
    """
    jie_luxun = "jie_luxun"
    lianying = "hero.jie_luxun.lianying"
    other = _cards("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH,), equip=(DOUBLE_SWORD,), gender=Gender.FEMALE),
            SeatSpec(
                hero=jie_luxun,
                gender=Gender.MALE,
                hp=3,
                hp_max=3,
                hand=(other,),
            ),
        ],
        deck=_deck_excluding(SLASH, DOUBLE_SWORD, other),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    option_queries: list[tuple[str, ...]] = []
    lianying_prompts: list[str] = []

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        if query.kind == "SKILL_ACTIVATION":
            return _find(query, lambda action: isinstance(action, ActivateSkill))
        return None

    def defender(query):
        if query.kind == "DODGE":
            return _find(query, lambda action: isinstance(action, Pass))
        if query.kind == "SELECT_OPTION" and query.skill_id == "equip.double_sword":
            option_queries.append(tuple(query.options))
            return _find(
                query,
                lambda action: isinstance(action, SelectOption)
                and action.choice == "discard_one",
            )
        if query.kind == "SELECT_CARDS":
            return _find(query, lambda action: isinstance(action, SelectCards))
        if query.kind == "SKILL_ACTIVATION" and query.skill_id == lianying:
            lianying_prompts.append(lianying)
            # 放弃【连营】：目标的手牌留在空的状态，挂起续跑时选项只剩 draw_one
            return _find(query, lambda action: isinstance(action, Pass))
        if query.kind == "SELECT_OPTIONS" and query.skill_id.startswith("lianying:"):
            return SelectOptions(choices=("seat:1",), answers_seq=query.seq)
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(defender)],
        lambda engine: _use_frame_popped(engine),
    )

    assert option_queries == [("discard_one", "draw_one")], (
        "续跑不得以变化的选项再问同一目标（旧缓存 discard_one 不在 (draw_one,) 里会红）"
    )
    assert lianying_prompts == [lianying], "弃最后一张手牌 ⇒ 界陆逊【连营】真的被问到"
    assert engine.state.player(1).hand == [], "放弃【连营】⇒ 目标手牌保持为空"
    assert _moves_of(engine, other) == [("hand", "discard", "DISCARD")]


def test_double_sword_discard_face_is_visible_to_the_target():
    """【雌雄双股剑】弃手牌那一步挑的是**目标自己的区** ⇒ 选择面必须铺**可见槽**。

    spec §1 #7 / 票 09 ①：隐藏槽（``slot.card is None`` + 位置打乱）是"挑别人的手牌"的形状；
    这一步的挑牌人**就是**手牌持有者本人，隐藏槽把界面挤进"未知区域只有位置"的那张面。
    ``Engine.selection_face(..., reveal_hand=True)`` 的注释**早点名**本技能是它的消费者
    （``engine/game.py`` 的 ``selection_face`` 文档串），代码却漏传 ⇒ 本条钉住"覆盖了"。

    断言读的是**真实面**（引擎记录流里的那条 ``SELECT_CARDS`` 询问），不是合成载荷：
    每一槽都带牌面，且槽位顺序 = 目标手牌顺序（``reveal_hand=True`` 分支逐张按手牌铺，
    隐藏分支则逐槽 ``card=None`` + ``select_shift`` 打乱位置）。
    """
    other = _cards("peach")[0]
    dodge = _cards("dodge")[0]
    duel = _cards("duel")[0]
    hand = (other, dodge, duel)
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH,), equip=(DOUBLE_SWORD,), gender=Gender.MALE),
            SeatSpec(hand=hand, gender=Gender.FEMALE),
        ],
        deck=_deck_excluding(SLASH, DOUBLE_SWORD, *hand),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        if query.kind == "SKILL_ACTIVATION":
            return _find(query, lambda action: isinstance(action, ActivateSkill))
        return None

    def defender(query):
        if query.kind == "DODGE":
            return _find(query, lambda action: isinstance(action, Pass))
        if query.kind == "SELECT_OPTION":
            return _find(
                query,
                lambda action: isinstance(action, SelectOption)
                and action.choice == "discard_one",
            )
        if query.kind == "SELECT_CARDS":
            return _find(query, lambda action: isinstance(action, SelectCards))
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(defender)],
        lambda engine: _use_frame_popped(engine),
    )

    discard_query = next(
        record.query
        for record in engine.records
        if record.kind == "query" and record.query.kind == "SELECT_CARDS"
    )
    assert discard_query.actor == 1, "这一步问的是目标自己"
    assert [slot.ref.seat for slot in discard_query.slots] == [1] * len(hand), (
        "面铺的是目标自己的手牌区"
    )
    assert all(slot.card is not None for slot in discard_query.slots), (
        "reveal_hand 没生效：自己挑自己的手牌却拿到隐藏槽（界面因此开「未知区域窗」）"
    )
    assert [slot.card.card_id for slot in discard_query.slots] == list(hand), (
        "可见槽按手牌顺序铺开（隐藏槽走的是打乱后的位置序）"
    )


class _DoubleSwordHost:
    """【雌雄双股剑】逐目标循环的最小宿主（只实现 ``_double_sword`` 用到的那几张面）。

    多目标的【杀】在本引擎里只可能由【方天画戟】造出（与【雌雄双股剑】同槽、装不到一起），
    故"逐目标循环"无法经一次真实使用驱动；这里直接给出手写的 USE 帧数据（形状与引擎派发时
    写进帧的 ``source`` / ``targets`` 同源），把断言钉在**循环本身**上。
    """

    def __init__(self, state, choices: dict[int, str]) -> None:
        self.state = state
        self._choices = choices
        self.options: list[tuple[int, tuple[str, ...]]] = []
        self.selections: list[int] = []
        self.moves: list[tuple[int, ...]] = []
        self.draws: list[tuple[int, int]] = []

    @staticmethod
    def suspended(value):
        return value == "SUSPEND"

    def ask_option(self, frame, actor, timing, *, skill_id, options):
        del frame, timing, skill_id
        self.options.append((actor, tuple(options)))
        return SimpleNamespace(choice=self._choices[actor])

    def ask_selection(self, frame, *, owner, key, actor, timing, spec, build_face):
        del frame, owner, key, timing, spec, build_face
        self.selections.append(actor)
        return (self.state.player(actor).hand[0],)

    def move_in_frame(self, frame, refs, *, to_zone, reason, owner, actor):
        del frame, to_zone, reason, owner, actor
        self.moves.append(tuple(ref.card_id for ref in refs))
        return None

    def draw_for_hand(self, frame, seat, count):
        del frame
        self.draws.append((seat, count))


def test_double_sword_asks_each_opposite_gender_target_once():
    """【雌雄双股剑】逐目标推进：**只问异性**、每个目标恰好一次、已处理的不重复问（票 11）。

    目标表 = ``(1, 2, 3)``：座位 1 / 3 是女性、座位 2 是男性（与使用者同性）⇒ 座位 2 一个
    询问都不发；座位 1 答"弃一张"、座位 3 答"令使用者摸一张" ⇒ 各走各的提交动作。
    """
    first, same_gender, second = _cards("peach")[0], _cards("slash")[1], _cards("peach")[1]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH,), equip=(DOUBLE_SWORD,), gender=Gender.MALE),
            SeatSpec(hand=(first,), gender=Gender.FEMALE),
            SeatSpec(hand=(same_gender,), gender=Gender.MALE),
            SeatSpec(hand=(second,), gender=Gender.FEMALE),
        ],
        deck=_deck_excluding(SLASH, DOUBLE_SWORD, first, same_gender, second),
        turn_seat=0,
    )
    host = _DoubleSwordHost(state, choices={1: "discard_one", 3: "draw_one"})
    frame = SimpleNamespace(
        data={"source": 0, "targets": (1, 2, 3), "card": state.card(SLASH)}
    )

    assert catalog_module._double_sword(host, frame) is None

    assert [actor for actor, _ in host.options] == [1, 3], (
        "逐个异性目标、按目标序：同性的座位 2 一个询问都不发，每个目标只问一次"
    )
    assert host.options[0][1] == ("discard_one", "draw_one")
    assert host.selections == [1], "只有答'弃一张'的目标才进选牌步"
    assert host.moves == [(first,)], "选中的那张立即搬走（逐轮提交）"
    assert host.draws == [(0, 1)], "答'令使用者摸一张' ⇒ 使用者摸一张"
    assert frame.data["double_sword_cursor"] == 3, "游标推进到目标表末尾"

    # 重入（同一个帧再跑一遍）：已处理完的目标不再被问第二次（游标是唯一进度真源）。
    assert catalog_module._double_sword(host, frame) is None
    assert [actor for actor, _ in host.options] == [1, 3]


# ---------------------------------------------------------------------------
# 八卦阵：需要【闪】的提供者序列 + 惰性判定（帧内接缝）
# ---------------------------------------------------------------------------


def test_eight_diagrams_is_offered_once_in_the_dodge_window():
    state = build_state(
        pack=PACK, seats=[SeatSpec(), SeatSpec(equip=(EIGHT_DIAGRAMS,))], turn_seat=0
    )

    offered = legal_actions_for(state, 1, QueryKind.DODGE, answers_seq=1)
    assert any(
        isinstance(action, ActivateSkill) and action.skill_id == "equip.eight_diagrams"
        for action in offered
    ), "提供者序列把八卦阵追加进需要【闪】的候选"

    used = legal_actions_for(
        state,
        1,
        QueryKind.DODGE,
        answers_seq=1,
        payload=DodgeContext(providers_used=("equip.eight_diagrams",)),
    )
    assert not any(isinstance(action, ActivateSkill) for action in used), (
        "每提供者只问一次：问过之后不再提供"
    )


def test_a_red_eight_diagrams_judgment_satisfies_the_dodge():
    red = _first_by_color("slash", black=False)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(SLASH,)), SeatSpec(equip=(EIGHT_DIAGRAMS,))],
        deck=_judge_deck(red, used=(SLASH, EIGHT_DIAGRAMS)),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        return None

    def defender(query):
        if query.kind == "DODGE":
            return _find(query, lambda action: isinstance(action, ActivateSkill))
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(defender)],
        lambda engine: _use_frame_popped(engine),
    )

    assert engine.state.player(1).hp == 4, "红色判定满足需要 ⇒ 【杀】被抵消"
    assert any(
        record.kind == "timing" and record.timing is Timing.JUDGE_CARD_AFTER_EFFECT
        for record in engine.records
    ), "选中才惰性压判定帧"


def test_a_black_eight_diagrams_judgment_falls_through_to_the_real_dodge_window():
    black = _first_by_color("slash", black=True)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(SLASH,)), SeatSpec(equip=(EIGHT_DIAGRAMS,))],
        deck=_judge_deck(black, used=(SLASH, EIGHT_DIAGRAMS)),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        return None

    dodges = {"count": 0}

    def defender(query):
        if query.kind == "DODGE":
            dodges["count"] += 1
            if dodges["count"] == 1:
                return _find(query, lambda action: isinstance(action, ActivateSkill))
            return _find(query, lambda action: isinstance(action, Pass))
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(defender)],
        lambda engine: _use_frame_popped(engine),
    )

    assert dodges["count"] == 2, "黑色判定 ⇒ 该提供者机会用尽、重问真牌窗口"
    second = [
        record.query
        for record in engine.records
        if record.kind == "query" and record.query.kind == "DODGE"
    ][1]
    assert not any(isinstance(action, ActivateSkill) for action in second.legal_actions)
    assert engine.state.player(1).hp == 3, "没闪 ⇒ 照常受伤"


# ---------------------------------------------------------------------------
# 青龙偃月刀 / 贯石斧：【杀】被抵消时的帧内接缝
# ---------------------------------------------------------------------------


def test_green_dragon_blade_uses_another_slash_on_the_same_target():
    second_slash = _cards("slash")[1]
    dodge = _cards("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH, second_slash), equip=(GREEN_DRAGON,)),
            SeatSpec(hand=(dodge,)),
        ],
        deck=_deck_excluding(SLASH, second_slash, GREEN_DRAGON, dodge),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1) or _slash_use(query, second_slash, 1)
        if query.kind == "SKILL_ACTIVATION":
            return _find(query, lambda action: isinstance(action, ActivateSkill))
        return None

    dodges = {"used": False}

    def defender(query):
        if query.kind == "DODGE" and not dodges["used"]:
            dodges["used"] = True
            return _find(query, lambda action: isinstance(action, UseCard))
        if query.kind == "DODGE":
            return _find(query, lambda action: isinstance(action, Pass))
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(defender)],
        lambda engine: engine.state.player(1).hp < 4,
    )

    assert _has_query(engine, "SKILL_ACTIVATION", skill_id="equip.green_dragon_blade")
    assert engine.state.player(1).hp == 3, "续杀无距离限制、命中造成 1 点伤害"
    assert engine.state.player(0).card_use_counts.get("slash", 0) == 1, (
        "续杀不计次数（票 12）：本回合【杀】的计数只算最初那张"
    )


def test_axe_discards_two_cards_to_keep_the_damage_after_a_dodge():
    extra = _cards("peach")[0]
    extra2 = _cards("peach")[1]
    dodge = _cards("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH, extra, extra2), equip=(AXE,)),
            SeatSpec(hand=(dodge,)),
        ],
        deck=_deck_excluding(SLASH, extra, extra2, AXE, dodge),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        if query.kind == "SKILL_ACTIVATION":
            # 票 09：成本已不在发动候选里（恒一条裸骨架），两张牌改由发动后的 SELECT_CARDS 步问。
            return _find(query, lambda action: isinstance(action, ActivateSkill))
        return None

    def defender(query):
        if query.kind == "DODGE":
            return _find(query, lambda action: isinstance(action, UseCard))
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(defender)],
        lambda engine: engine.state.player(1).hp < 4,
    )

    assert _has_query(engine, "SKILL_ACTIVATION", skill_id="equip.axe")
    assert engine.state.player(1).hp == 3, "弃两张后此【杀】依然造成伤害"
    discarded = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason.value == "DISCARD"
        and record.from_zone.seat == 0
    ]
    assert sum(len(record.cards) for record in discarded) == 2, "成本恰是两张牌"
    assert AXE in engine.state.player(0).equip, "武器本身不能当成本"

    resolve_id = next(
        record.frame_id
        for record in engine.records
        if record.kind == "frame"
        and record.op == "push"
        and record.frame_kind is FrameKind.RESOLVE
    )
    timings = [
        record.timing
        for record in engine.records
        if record.kind == "timing" and record.frame_id == resolve_id
    ]
    assert Timing.RESOLVE_EFFECT not in timings, "贯石斧跳『生效时』"
    assert Timing.RESOLVE_AFTER_EFFECT in timings, "直进『生效后』"


# ---------------------------------------------------------------------------
# 青龙偃月刀 / 贯石斧的**成本步**（票 09）：候选恒一条骨架，成本由流水线步骤问
#
# 迁移前：成本被**烘进发动询问的候选**（青龙 = 每张手牌【杀】一条；
# 贯石斧 = 手牌 ∪ 装备区的 C(n,2) 条两张组合）。迁移后发动询问回到裸"是否发动"，
# "挑哪张 / 弃哪两张"改由发动后的 ``SELECT_CARDS`` 步问 —— 形状与票 04【制衡】同源。
# ---------------------------------------------------------------------------


def _activation_actions(engine, skill_id: str):
    """记录流里 ``skill_id`` 那条 ``SKILL_ACTIVATION`` 询问的候选。"""
    for record in engine.records:
        if (
            record.kind == "query"
            and record.query.kind == "SKILL_ACTIVATION"
            and record.query.skill_id == skill_id
        ):
            return record.query.legal_actions
    raise AssertionError(f"记录流里没有 {skill_id} 的 SKILL_ACTIVATION 询问")


def _activation_offers(engine, skill_id: str) -> list[ActivateSkill]:
    """那条发动询问里**真候选**（不含 ``Pass``）的形状 —— 票 09 起恒一条裸骨架。"""
    return [
        action
        for action in _activation_actions(engine, skill_id)
        if isinstance(action, ActivateSkill)
    ]


def _cost_step_query(engine, *, actor: int = 0):
    """成本步的 ``SELECT_CARDS`` 询问（``actor`` = 发动者）。

    **不**按 ``query.skill_id`` 找：被动技的帧没有 ``skill_id``（派发环只写
    ``running_skill``），故该字段是 ``None``——文案由投影读帧的 ``running_skill`` 取
    （`projection._skill_of_query` 的第二档）。测试按"这一步是哪个询问"定位。
    """
    for record in engine.records:
        if (
            record.kind == "query"
            and record.query.kind == "SELECT_CARDS"
            and record.query.actor == actor
        ):
            return record.query
    raise AssertionError(f"记录流里没有 actor={actor} 的 SELECT_CARDS 询问")


def _offered_card_ids(query) -> list[int]:
    """选择面可见槽上的实体牌 id（隐藏槽是 ``None``）。"""
    return [slot.card.card_id for slot in query.slots if slot.card is not None]


def _slash_cost_driver(*, use: int, activation=None):
    """出牌阶段对座位 1 使用 ``use`` 的脚本；座位 1 用【闪】抵消（第一次）。"""

    def driver(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, use, 1)
        if query.kind == "SKILL_ACTIVATION" and activation is not None:
            return activation(query)
        if query.kind == "DODGE":
            return _find(query, lambda action: isinstance(action, UseCard))
        return None

    return driver


def test_green_dragon_offer_is_a_single_skeleton_candidate_however_many_slashes():
    """票 09：发动候选不再"每张手牌【杀】一条"，恒一条骨架 —— 手里 6 张【杀】也一样。"""
    slashes = tuple(_cards("slash")[:6])
    dodge = _cards("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=slashes, equip=(GREEN_DRAGON,)), SeatSpec(hand=(dodge,))],
        deck=_deck_excluding(*slashes, GREEN_DRAGON, dodge),
        turn_seat=0,
    )

    engine = _run(
        state,
        [Scripted(_slash_cost_driver(use=slashes[0])), Scripted(None)],
        lambda engine: engine.state.player(1).hp < 4,
    )

    offers = _activation_offers(engine, "equip.green_dragon_blade")
    assert len(offers) == 1, "每张【杀】一条候选的枚举消失：候选恒一条"
    assert offers[0].picks == () and offers[0].choices == (), "载荷为空，改由发动后的步骤问"

    step = _cost_step_query(engine)
    offered = _offered_card_ids(step)
    assert offered and all(card_id in slashes for card_id in offered), (
        "【青龙】的选取面只铺【杀】（手牌里的【桃】【万箭齐发】都不进面）"
    )
    assert step.spec.total == (1, 1), "这一步恰要一张；候选数是恒定的，不随【杀】张数增长"
    assert engine.state.player(1).hp == 3, "续杀照常造成伤害"


def test_axe_offer_is_a_single_skeleton_candidate_however_many_cards():
    """票 09：发动候选不再枚举 C(手牌 + 装备, 2)，恒一条骨架 —— 8 张牌也一样。"""
    others = _cards("peach")[:7]
    hand = (SLASH, *others)
    assert len(hand) == 8, "手牌 8 张 ⇒ 旧形状 C(8, 2) = 28 条两张组合"
    dodge = _cards("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=hand, equip=(AXE,)), SeatSpec(hand=(dodge,))],
        deck=_deck_excluding(*hand, AXE, dodge),
        turn_seat=0,
    )

    engine = _run(
        state,
        [Scripted(_slash_cost_driver(use=SLASH)), Scripted(None)],
        lambda engine: engine.state.player(1).hp < 4,
    )

    offers = _activation_offers(engine, "equip.axe")
    assert len(offers) == 1, "两张组合的枚举消失：候选恒一条"
    assert offers[0].picks == () and offers[0].choices == (), "载荷为空，改由发动后的步骤问"

    step = _cost_step_query(engine)
    assert step.spec.total == (2, 2), "成本步恰要两张（手牌 ∪ 装备区）"
    assert len(step.slots) > 2, "选择面是此刻真铺的牌（上限由它解析出来）"
    assert engine.state.player(1).hp == 3, "弃两张后此【杀】依然造成伤害"


def test_green_dragon_declining_the_activation_asks_for_nothing_and_stays_put():
    """发动询问答 ``Pass`` ⇒ 零副作用，选牌步一个都不发（票 09 的取消出口）。"""
    second_slash = _cards("slash")[1]
    dodge = _cards("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH, second_slash), equip=(GREEN_DRAGON,)),
            SeatSpec(hand=(dodge,)),
        ],
        deck=_deck_excluding(SLASH, second_slash, GREEN_DRAGON, dodge),
        turn_seat=0,
    )

    engine = _run(
        state,
        [
            Scripted(
                _slash_cost_driver(
                    use=SLASH,
                    activation=lambda query: _find(query, lambda a: isinstance(a, Pass)),
                )
            ),
            Scripted(None),
        ],
        lambda engine: _use_frame_popped(engine),
    )

    assert _has_query(engine, "SKILL_ACTIVATION", skill_id="equip.green_dragon_blade")
    assert not _has_query(engine, "SELECT_CARDS"), "不发动 ⇒ 不构造续杀的选取询问"
    assert second_slash in engine.state.player(0).hand, "成本没动"


def test_axe_declining_the_activation_asks_for_nothing_and_stays_put():
    """发动询问答 ``Pass`` ⇒ 零副作用，选牌步一个都不发（票 09 的取消出口）。"""
    extra, extra2 = _cards("peach")[0], _cards("peach")[1]
    dodge = _cards("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH, extra, extra2), equip=(AXE,)),
            SeatSpec(hand=(dodge,)),
        ],
        deck=_deck_excluding(SLASH, extra, extra2, AXE, dodge),
        turn_seat=0,
    )

    engine = _run(
        state,
        [
            Scripted(
                _slash_cost_driver(
                    use=SLASH,
                    activation=lambda query: _find(query, lambda a: isinstance(a, Pass)),
                )
            ),
            Scripted(None),
        ],
        lambda engine: _use_frame_popped(engine),
    )

    assert _has_query(engine, "SKILL_ACTIVATION", skill_id="equip.axe")
    assert not _has_query(engine, "SELECT_CARDS"), "不发动 ⇒ 不构造弃两张的选取询问"
    assert AXE in engine.state.player(0).equip, "成本没动"
    assert engine.state.player(1).hp == 4, "没发动 ⇒ 闪抵消，未受伤"


def _dodge_driver(query):
    """座位 1 的应答脚本：闪窗口打出【闪】，其余不插手。"""
    if query.kind == "DODGE":
        return _find(query, lambda action: isinstance(action, UseCard))
    return None


def test_green_dragon_without_a_slash_in_hand_is_never_asked():
    """付不起（手里没有第二张【杀】）⇒【青龙偃月刀】**连发动询问都不发**（票 12 §6）。

    票 09 票面明写的覆盖缺口：``available=False`` 时 :func:`~sgs.skills.catalog._dispatch`
    直接 ``continue`` —— 既不进候选、也不构造 ``SKILL_ACTIVATION``。既有用例只覆盖
    "非持有者不问"与"发动询问答 ``Pass``"，没有覆盖判据本身为假这一档。

    牌堆前两张显式放【桃】：自己的回合会摸 2 张，不能让它们碰巧是【杀】——
    那样"手里没有第二张【杀】"这个前提就没了（判据读的是**摸牌后**的手牌）。
    """
    dodge = _cards("dodge")[0]
    fillers = tuple(_cards("peach")[:2])
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(SLASH,), equip=(GREEN_DRAGON,)), SeatSpec(hand=(dodge,))],
        deck=(*fillers, *_deck_excluding(SLASH, GREEN_DRAGON, dodge, *fillers)),
        turn_seat=0,
    )

    engine = _run(
        state,
        [Scripted(_slash_cost_driver(use=SLASH)), Scripted(_dodge_driver)],
        lambda engine: _use_frame_popped(engine),
    )

    assert not _has_query(engine, "SKILL_ACTIVATION", skill_id="equip.green_dragon_blade"), (
        "手里没有第二张【杀】⇒ 付不起 ⇒ 连发动询问都不发（票 09 的 available 判据）"
    )
    assert not _has_query(engine, "SELECT_CARDS"), "没有发动询问 ⇒ 更没有成本步询问"
    assert engine.state.player(1).hp == 4, "闪抵消，且没有续杀"
    assert GREEN_DRAGON in engine.state.player(0).equip


def test_axe_with_only_one_card_is_never_asked():
    """付不起（手牌 ∪ 装备区只有 1 张）⇒【贯石斧】**连发动询问都不发**（票 12 §6）。

    与【青龙】同一条判据：``_axe_plan`` 的 ``available`` 读与成本步**同源**的槽位数
    （``zone_pool_size ≥ 2``）。**为什么走【借刀杀人】而不走自己的出牌阶段**：正常回合的
    摸牌阶段会给斧主补 2 张手牌，接缝处池恒 ≥ 2（"付不起"在自己回合里造不出来）；
    借刀窗口里斧主用掉唯一一张【杀】后手牌为空、装备区只剩武器自己 ⇒ 池 = 1。
    先手必须钉在座位 1（借刀使用者）：否则引擎的 ``_first_seat`` 会把回合还给座位 0、
    先给它摸 2 张，"只有 1 张"的前提当场失效。
    """
    from sgs.state import WindowCause

    borrowed = _cards("borrowed_sword")[0]
    dodge = _cards("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH,), equip=(AXE,)),
            SeatSpec(hand=(borrowed,)),
            SeatSpec(hand=(dodge,)),
        ],
        deck=_deck_excluding(SLASH, AXE, borrowed, dodge),
        turn_seat=1,
        rule_config=RuleConfig(first_seat=1),
    )

    def _borrowed_user(query):
        if query.kind == "PLAY_PHASE":
            direct = _find(
                query,
                lambda action: isinstance(action, UseCard)
                and action.card.card_id == borrowed
                and action.targets == (0,),
            )
            if direct is not None:
                return direct
            # W5-02b：借刀入口只剩附带指定清单（裸候选已收回）。
            for action in getattr(query, "designation_actions", ()):
                if (
                    isinstance(action, UseCard)
                    and action.card.card_id == borrowed
                    and action.targets == (0,)
                ):
                    return action
        return None

    def _axe_owner(query):
        if getattr(query, "cause", None) is WindowCause.BORROWED_SWORD:
            return _find(
                query,
                lambda action: isinstance(action, UseCard)
                and action.card.type == "slash"
                and action.targets == (2,),
            )
        return None

    engine = _run(
        state,
        [Scripted(_axe_owner), Scripted(_borrowed_user), Scripted(_dodge_driver)],
        lambda engine: SLASH in engine.state.discard,
    )

    assert not _has_query(engine, "SKILL_ACTIVATION", skill_id="equip.axe"), (
        "手牌 ∪ 装备区不足两张 ⇒ 付不起 ⇒ 连发动询问都不发"
    )
    assert not _has_query(engine, "SELECT_CARDS"), "没有发动询问 ⇒ 更没有成本步询问"
    assert engine.state.player(2).hp == 4, "闪抵消，未受伤"
    assert AXE in engine.state.player(0).equip


def test_serpent_spear_transformed_play_ignores_the_slash_limit():
    """打出不占使用次数（票 19 §2）：次数用尽仍可从候选里打出转化【杀】。

    下半段是 W5-04 的推论：同一张转化【杀】在**借刀窗口**里照样是"使用"的候选——
    那个窗口发生在**别人的**出牌阶段（``turn_seat=1`` ∧ ``phase=PLAY``），次数限制按用户
    裁定（只有自身出牌阶段才受次数限制）本来就不适用；它与第一段"打出不占次数"是两条
    不同的闸门。
    """
    from sgs.state import RespondContext, RespondMode, WindowCause

    first, second = _cards("peach")[0], _cards("peach")[1]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(first, second), equip=(SERPENT,)), SeatSpec()],
        deck=_deck_excluding(first, second, SERPENT),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    state.player(0).card_use_counts["slash"] = 99  # 次数已用尽

    played = legal_actions_for(
        state,
        0,
        QueryKind.RESPOND,
        answers_seq=1,
        payload=RespondContext(
            cause=WindowCause.BARBARIAN_INVASION, required="slash", mode=RespondMode.PLAY
        ),
    )
    used = legal_actions_for(
        state,
        0,
        QueryKind.RESPOND,
        answers_seq=1,
        payload=RespondContext(
            cause=WindowCause.BORROWED_SWORD,
            required="slash",
            mode=RespondMode.USE,
            use_targets=(1,),
        ),
    )

    assert any(
        isinstance(action, PlayCard) and action.card.card_id < 0 for action in played
    ), "打出不计次数 ⇒ 转化【杀】仍在候选中"
    assert any(
        isinstance(action, UseCard) and action.card.card_id < 0 for action in used
    ), "借刀窗口在别人的回合 ⇒ 次数不是闸门（W5-04），转化【杀】照样可被使用"


def test_eight_diagrams_is_offered_in_the_arrow_barrage_dodge_window():
    """票 10 §5.5：两个"需要【闪】"seam 共用同一套嵌法（``DODGE`` 与【万箭齐发】）。"""
    from sgs.state import RespondContext, RespondMode, WindowCause

    state = build_state(
        pack=PACK, seats=[SeatSpec(), SeatSpec(equip=(EIGHT_DIAGRAMS,))], turn_seat=0
    )

    actions = legal_actions_for(
        state,
        1,
        QueryKind.RESPOND,
        answers_seq=1,
        payload=RespondContext(
            cause=WindowCause.ARROW_BARRAGE, required="dodge", mode=RespondMode.PLAY
        ),
    )

    assert any(
        isinstance(action, ActivateSkill) and action.skill_id == "equip.eight_diagrams"
        for action in actions
    )


# ---------------------------------------------------------------------------
# 丈八蛇矛：转化牌 / 虚拟牌
# ---------------------------------------------------------------------------


def test_a_transformed_slash_is_virtual_has_no_rank_and_inherits_a_common_color():
    from sgs.data import color_of_suit

    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()], turn_seat=0)
    blacks = [
        card_id
        for card_id in _cards("slash")
        if color_of_suit(PACK.deck.cards[card_id].suit) is Color.BLACK
    ]
    reds = [
        card_id
        for card_id in _cards("slash")
        if color_of_suit(PACK.deck.cards[card_id].suit) is Color.RED
    ]
    black_one, black_two = blacks[0], blacks[1]
    red_one = reds[0]

    same_color = transformed_slash(state, (black_one, black_two))
    mixed = transformed_slash(state, (black_one, red_one))

    assert same_color.is_virtual and same_color.card_id < 0
    assert same_color.rank is None and same_color.suit is None
    assert same_color.color is Color.BLACK, "同色 ⇒ 有颜色但无花色"
    assert same_color.virtual_sources == tuple(sorted((black_one, black_two)))
    assert mixed.color is None, "异色 ⇒ 无色"
    assert transformed_slash(state, (black_one, black_two)).card_id == same_color.card_id, (
        "同一组来源恒得同一个负 id（确定性）"
    )


# ---------------------------------------------------------------------------
# W6 / F1（yijiang-2014-round2 票 06）：牌面的**效果侧覆盖**（读法 A）
# ---------------------------------------------------------------------------


def _heart_two(state):
    """牌堆里的那张**红桃 2**（用户实例「红桃 2 ⇒ 梅花 2」的来源牌，不写死牌 id）。"""
    return next(
        card_id
        for card_id in range(len(state.cards))
        if state.card(card_id).suit == "heart" and state.card(card_id).rank == 2
    )


def test_a_face_override_rewrites_the_suit_derives_the_color_and_keeps_the_source_rank():
    """读法 A：效果侧指定产物的**花色**；颜色跟派生，点数仍是**来源牌**的点数。

    用户实例（`issues/06-jie-jianying-conversion.md` §Answer）：红桃 2 用【渐营】② 转成
    【杀】、花色视为上次使用的梅花 ⇒ 产物是**梅花 2**（不是梅花 A）。
    """
    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()], turn_seat=0)
    source = _heart_two(state)
    origin = state.card(source)
    assert (origin.suit, origin.rank, origin.color) == ("heart", 2, Color.RED)

    overridden = transformed_card(state, (source,), "slash", suit="club")

    assert overridden.suit == "club", "花色 = 效果指定的花色（上一张牌的花色）"
    assert overridden.color is Color.BLACK, "颜色跟**覆盖后**的花色派生（不出现红桃 + 黑）"
    assert overridden.rank == 2, "点数仍继承来源牌：红桃 2 ⇒ 梅花 2，不是梅花 A"
    assert overridden.virtual_sources == (source,), "来源牌不变"


def test_a_color_override_alone_gives_a_suitless_product_a_color():
    """F1 的第二个参数：多源产物本来**无色**，效果要它黑 ⇒ 只给 ``color``（没有花色可派生）。"""
    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()], turn_seat=0)
    black = _first_by_color("slash", black=True)
    red = _first_by_color("slash", black=False)

    face = transformed_card(state, (black, red), "slash", color=Color.BLACK)

    assert (face.suit, face.rank, face.color) == (None, None, Color.BLACK), (
        "花色 / 点数仍按多源规则恒无；颜色 = 效果指定的颜色"
    )


def test_without_a_face_override_a_transformed_card_keeps_the_rule_16_3_face():
    """缺省 ``suit=None, color=None`` = §16.3 的派生，逐字节不变（E1 的纪律面）。

    单源 ⇒ 源牌花色 / 点数 / 颜色；多源 ⇒ 花色点数恒无、同色才有颜色；纯虚拟 ⇒ 三者皆无。
    显式传两个 ``None`` 必须与**不传**得到同一张 ``CardRef``（默认值不是第二套派生）。
    """
    from sgs.data import color_of_suit
    from sgs.skills.virtual import virtual_dodge

    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()], turn_seat=0)
    source = _heart_two(state)
    origin = state.card(source)

    single = transformed_card(state, (source,), "slash")
    assert single == transformed_card(state, (source,), "slash", suit=None, color=None)
    assert (single.suit, single.rank, single.color) == (
        origin.suit,
        origin.rank,
        origin.color,
    ), "单源 ⇒ 继承原牌花色 / 点数 / 颜色"

    blacks = [
        card_id
        for card_id in _cards("slash")
        if color_of_suit(PACK.deck.cards[card_id].suit) is Color.BLACK
    ]
    black_one, black_two = blacks[0], blacks[1]
    red_one = _first_by_color("slash", black=False)
    same_color = transformed_card(state, (black_one, black_two), "slash")
    assert same_color == transformed_card(
        state, (black_one, black_two), "slash", suit=None, color=None
    )
    assert (same_color.suit, same_color.rank, same_color.color) == (
        None,
        None,
        Color.BLACK,
    ), "多源 ⇒ 花色点数恒无、同色才有颜色"
    mixed = transformed_card(state, (black_one, red_one), "slash")
    assert (mixed.suit, mixed.rank, mixed.color) == (None, None, None), "多源异色 ⇒ 无色"

    pure = virtual_dodge(state)
    assert (pure.suit, pure.rank, pure.color) == (None, None, None), "纯虚拟 ⇒ 三者皆无"


def test_virtual_card_id_namespaces_do_not_collide():
    from sgs.skills.virtual import virtual_card_id, virtual_dodge

    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()], turn_seat=0)

    assert virtual_dodge(state).card_id != transformed_slash(state, (0, 1)).card_id, (
        "纯虚拟牌与来源 (0,1) 的转化牌不得撞 id"
    )
    assert virtual_card_id(kind=0, sources=(0, 1), card_count=108) != virtual_card_id(
        kind=1, sources=(), card_count=108
    )


def test_serpent_spear_offers_a_transformed_slash_candidate():
    first, second = _cards("peach")[0], _cards("peach")[1]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(first, second), equip=(SERPENT,)), SeatSpec()],
        deck=_deck_excluding(first, second, SERPENT),
        turn_seat=0,
    )

    actions = legal_actions_for(state, 0, QueryKind.PLAY_PHASE, answers_seq=1)
    virtual = [
        action
        for action in actions
        if isinstance(action, UseCard) and action.card.card_id < 0
    ]

    assert virtual, "装备丈八蛇矛且有两张手牌 ⇒ 追加转化【杀】候选"
    assert virtual[0].card.virtual_sources == (first, second)


def test_serpent_spear_consumes_both_source_cards_and_stays_out_of_conservation():
    first, second = _cards("peach")[0], _cards("peach")[1]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(first, second), equip=(SERPENT,)), SeatSpec()],
        deck=_deck_excluding(first, second, SERPENT),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            # W4-fix-2：转化候选已从 `legal_actions` 收回，按**清单**确认（服务端解析成
            # 那条普通 `UseCard(虚拟牌, 目标)`）。
            steps = query.transform_preactivations.get("equip.serpent_spear")
            if steps:
                target = steps[1].pool[0].options[0].removeprefix("seat:")
                return ActivateSkill(
                    skill_id="equip.serpent_spear",
                    picks=(first, second),
                    choices=(f"seat:{target}",),
                    answers_seq=query.seq,
                )
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(lambda q: _find(q, lambda a: isinstance(a, Pass)) if q.kind == "DODGE" else None)],
        lambda engine: _use_frame_popped(engine),
    )

    both = [
        (record.from_zone.zone.value, record.to_zone.zone.value, record.reason.value)
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and [card.card_id for card in record.cards] == [first, second]
    ]
    assert both == [
        ("hand", "processing", "USE"),
        ("processing", "discard", "USE"),
    ], "一条 delta 带两张来源牌（票 12 §Q21）"
    assert engine.state.player(1).hp == 3

    everywhere = [
        *engine.state.deck,
        *engine.state.discard,
        *engine.state.processing,
        *(card_id for player in engine.state.players for card_id in player.hand),
        *(card_id for player in engine.state.players for card_id in player.equip),
        *(card_id for player in engine.state.players for card_id in player.judge),
    ]
    assert sorted(everywhere) == list(range(len(PACK.deck.cards))), (
        "虚拟牌不参与牌守恒：两张来源实体牌仍恰在一处"
    )


# ---------------------------------------------------------------------------
# 技能实例模型（票 07 §6）：键 / 去重 / 来源清理 / 虚拟装备并集
# ---------------------------------------------------------------------------


def test_skill_instances_are_keyed_by_owner_skill_and_source():
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(equip=(CROSSBOW,)), SeatSpec(equip=(CROSSBOW,))],
        turn_seat=0,
    )

    instances = resolve_instances(state)

    assert len(instances) == 2, "两个人各拿同一个技能 ⇒ 两个实例，互不串状态"
    keys = sorted(instance_key(instance) for instance in instances)
    assert keys == [
        f"0:equip.crossbow:EQUIPMENT_CARD:{CROSSBOW}",
        f"1:equip.crossbow:EQUIPMENT_CARD:{CROSSBOW}",
    ]


def test_a_virtual_grant_is_deduped_behind_the_earliest_surviving_source():
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(equip=(CROSSBOW,), virtual_equipment=("equip.crossbow",)),
            SeatSpec(),
        ],
        turn_seat=0,
    )

    instances = resolve_instances(state)

    assert [instance.owner for instance in instances] == [0]
    assert instances[0].source.card_id == CROSSBOW, "实体装备来源在虚拟授予之前 ⇒ 胜出"


def test_prune_skill_state_drops_state_whose_source_is_gone():
    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()], turn_seat=0)
    state.skill_state["0:equip.crossbow:EQUIPMENT_CARD:0"] = 3

    prune_skill_state(state)

    assert state.skill_state == {}, "来源（装备）已不在 ⇒ per-instance 状态随 source 清理"


def test_is_equipped_reads_the_physical_equipment_zone():
    state = build_state(
        pack=PACK, seats=[SeatSpec(equip=(SERPENT,)), SeatSpec()], turn_seat=0
    )

    from sgs.state import SlotKind

    assert is_equipped(state, 0, SlotKind.WEAPON) is True
    assert is_equipped(state, 0, SlotKind.ARMOR) is False
    assert is_equipped(state, 1, SlotKind.WEAPON) is False


def test_virtual_equipment_unions_with_physical_equipment_without_occupying_a_zone(monkeypatch):
    """虚拟装备不占牌守恒、与实体装备并集决定"已装备"（票 07 §6 / 票 30）。

    M2 没有虚拟装备的生产者，故用 monkeypatch 装一个带 ``virtual_slot`` 的假技能，
    只验证**并集判定**与"不进装备区"两条结构事实。
    """
    from types import MappingProxyType

    from sgs.effects import CarrierKind
    from sgs.skills import catalog as catalog_module
    from sgs.skills.catalog import SkillDef
    from sgs.state import SlotKind

    fake = SkillDef(
        skill_id="test.virtual_armor",
        locked=True,
        carrier=CarrierKind.EQUIPMENT,
        virtual_slot=SlotKind.ARMOR,
    )
    monkeypatch.setattr(
        catalog_module,
        "CATALOG",
        MappingProxyType({**catalog_module.CATALOG, fake.skill_id: fake}),
    )
    state = build_state(
        pack=PACK, seats=[SeatSpec(virtual_equipment=(fake.skill_id,))], turn_seat=0
    )

    assert is_equipped(state, 0, SlotKind.ARMOR) is True, "虚拟授予也算已装备"
    assert is_equipped(state, 0, SlotKind.WEAPON) is False
    assert state.player(0).equip == [], "虚拟装备不是牌、不进装备区"
    assert all(
        instance.source.kind.value == "VIRTUAL_GRANT"
        for instance in resolve_instances(state)
    )


def test_every_equipment_card_has_a_skill_and_vice_versa():
    """``CATALOG`` 按**载体**分区：装备 / 武将 / 标记效果 / 牌标签效果 / 遗物 / NPC / 魔境 / 模式规则技能。

    票 03 之前武将那半是空的，故这条断言当时写作"``CATALOG`` 恰等于装备集合"；
    现在改成按 ``carrier`` 分区（载体是技能定义上的字段），M3 的后续票再往武将那半
    加技能时这条**不会**跟着改。M7 票 26 起多出**第五类**：遗物（``CarrierKind.RELIC``，
    六条 ``relic.*``；script-batch-2 票 02 起七条）——它住独立遗物栏、不是武将牌上的技能，
    故与其余四半不相交。
    M7 票 27 起多出**第六类**：NPC 技能（``CarrierKind.NPC``，四条 ``npc.*``）——只授敌方
    座位、不在任何武将牌上，故与其余五半都不相交。
    doudizhu 票 06 起多出**第八类**：模式规则技能（``CarrierKind.MODE``，条目由票 07 落：
    地主的 ``mode.doudizhu.feiyang`` / ``mode.doudizhu.bahu``）——不在任何武将牌上、也不
    属于玩家成长面（实例住 ``Player.global_skills``、来源 ``GLOBAL``），故同样单列一档。
    """
    from sgs.effects import CarrierKind
    from sgs.skills import EQUIPMENT_CARD_TYPE_IDS

    equipment = {
        skill_id
        for skill_id, definition in CATALOG.items()
        if definition.carrier is CarrierKind.EQUIPMENT
    }
    heroes = {
        skill_id
        for skill_id, definition in CATALOG.items()
        if definition.carrier is CarrierKind.HERO
    }

    # lei-shenganning 票 01 起多出**第三类**目录条目：标记自身效果的定义
    # （`carrier = CarrierKind.MARKER`，`Marker.effect` 指向它）。它不是任何角色"拥有"的
    # 技能，故不进上面两半；三分区仍然覆盖整张 `CATALOG`。
    markers = {
        skill_id
        for skill_id, definition in CATALOG.items()
        if definition.carrier is CarrierKind.MARKER
    }

    # feng-yujin 票 03 起多出**第四类**：牌标签自身效果的定义
    # （`carrier = CarrierKind.CARD_TAG`，`CardTagSpec.effect` 指向它）。与标记效果同一姿态
    # ——不是任何角色"拥有"的技能，故不进技能两半；四分区仍然覆盖整张 `CATALOG`。
    card_tags = {
        skill_id
        for skill_id, definition in CATALOG.items()
        if definition.carrier is CarrierKind.CARD_TAG
    }

    # M7 票 26 起多出**第五类**：遗物（`carrier = CarrierKind.RELIC`，M7 票 26）。遗物住
    # 独立遗物栏、**不算武将牌上的技能**，故同样不进技能两半；五分区仍然覆盖整张 `CATALOG`。
    relics = {
        skill_id
        for skill_id, definition in CATALOG.items()
        if definition.carrier is CarrierKind.RELIC
    }

    # M7 票 27 起多出**第六类**：NPC 技能（`carrier = CarrierKind.NPC`，只授敌方座位）。
    # 它既不是任何武将牌上的技能、也不属于玩家成长面，故同样单列一档；六分区仍然覆盖
    # 整张 `CATALOG`。
    npc_skills = {
        skill_id
        for skill_id, definition in CATALOG.items()
        if definition.carrier is CarrierKind.NPC
    }

    # mo-realm 票 02 起多出**第七类**：魔境效果（`carrier = CarrierKind.REALM`，两条：
    # 鸷烈境 / 幽思境）。魔境是**引擎级状态**（`Player.realm_id`），不是任何武将牌上的
    # 技能，故同样单列一档；七分区仍然覆盖整张 `CATALOG`。
    realms = {
        skill_id
        for skill_id, definition in CATALOG.items()
        if definition.carrier is CarrierKind.REALM
    }

    # doudizhu 票 06 起多出**第八类**：模式规则技能（`carrier = CarrierKind.MODE`）。它不在
    # 任何武将牌上、也不属于玩家成长面（实例住 `Player.global_skills`、来源 `GLOBAL`），
    # 故与前面七档同一姿态单列一档；八分区仍然覆盖整张 `CATALOG`。票 07 落两条地主专属
    # 技能（飞扬 / 跋扈）⇒ 第八类是一个精确的小集合。
    modes = {
        skill_id
        for skill_id, definition in CATALOG.items()
        if definition.carrier is CarrierKind.MODE
    }

    assert equipment == {f"equip.{card_type}" for card_type in EQUIPMENT_CARD_TYPE_IDS}
    assert not equipment & heroes, "两类载体的技能 id 前缀各一套，不相交"
    assert not markers & (equipment | heroes), "标记效果定义与技能两半不相交"
    assert not card_tags & (equipment | heroes | markers), "牌标签效果定义与前三半不相交"
    assert not relics & (equipment | heroes | markers | card_tags), "遗物定义与其余四半不相交"
    assert not npc_skills & (equipment | heroes | markers | card_tags | relics), (
        "NPC 技能定义与其余五半不相交"
    )
    assert not realms & (equipment | heroes | markers | card_tags | relics | npc_skills), (
        "魔境效果定义与其余六半不相交"
    )
    assert not modes & (
        equipment | heroes | markers | card_tags | relics | npc_skills | realms
    ), "模式规则技能定义与其余七半不相交"
    assert set(CATALOG) == (
        equipment | heroes | markers | card_tags | relics | npc_skills | realms | modes
    )
    assert modes == {"mode.doudizhu.feiyang", "mode.doudizhu.bahu"}, (
        "模式规则技能只有斗地主的两条地主专属技能（票 07）"
    )
    assert markers == {
        "hero.shen_ganning.jieying_mark",
        # yijiang-2011-xusheng-chunhua 票 01：徐盛 / 界徐盛【破军】的**归还段**——当前回合
        # 结束时把扣在目标武将牌上的牌还给它，并与该座位自己的回合末技能同面选先后。
        "hero.xusheng_mobile.pojun_return",
        # 票 03：界徐盛【破军】的归还段（同一套「当前回合结束时还给目标」）。
        "hero.jie_xusheng_mobile.pojun_return",
        # zhujun 票 02：整肃的两条**标记自身效果**（奖励段 + 座位标签）——
        # 界面归属：标签画在**标记持有者**身上（`BADGE_PROVIDERS` 按效果 id 登记），
        # 奖励段与该座位的武将技能段同档（标记载体的激活档缺省 = 武将档，mo-realm 票 01；
        # zhujun 票 02 那行显式 `dispatch_tier=HERO` 已随合档清掉）由玩家选先后。
        "hero.huangfusong.zhengjun_mark",
        "hero.zhujun.houfeng_mark",
        # mou-jiangwei 票 01：谋姜维【志继】授出的「北伐」**标记自身效果**——目标池限制 +
        # 来源的下个回合开始时清扫。界面归属：标记 chip（`players[].markers`，与「营」同格），
        # 不是技能按钮，故不进任何武将的技能面。
        "hero.mou_jiangwei.beifa",
        # yijiang-2015-caorui 票 01：曹叡的两条**标记自身效果**——【明鉴】的「下个回合」
        # 两条修饰器 + 到期清扫（界面归属：标记 chip = 「明鉴」，挂目标的座位）；
        # 【兴衰】的 `NEAR_DEATH_AFTER` 延时段（界面归属：标记 chip = 「兴衰」，挂曹叡身上、
        # 只在本次濒死结算里存在）。
        "hero.caorui.mingjian_mark",
        "hero.caorui.xingshuai_mark",
        # mo-guanyu 票 03 / 04 的「鸷烈境」**已移出本清单**（mo-realm 票 02 去标记化：魔境
        # 是引擎级状态，效果改走 `carrier = REALM`，见下面 `realms` 分区）。
    }, (
        "标记自身效果的定义（「营」/【破军】的归还段）；新增一条要同时想清楚它在界面上的归属"
    )
    assert realms == {
        # mo-guanyu 票 03 / 04 + mo-realm 票 02：魔·关羽的「鸷烈境」（进 / 退境副作用 + ②③
        # 的 `TURN_END` 一个强制候选；界面归属 = 座位上的魔境标签）。
        "hero.mo_guanyu.zhelie",
        # mo-realm 票 02：魔曹植的「幽思境」（回合末收益是 `TURN_END` 的强制候选）。
        "hero.mo_caozhi.yousijing",
    }, "两条魔境效果的定义（REALM 载体）：鸷烈境 / 幽思境"
    assert card_tags == {"hero.feng_yujin.dingluan_mark"}, (
        "唯一一条牌标签自身效果的定义（「【定乱】牌」）"
    )
    assert relics == {
        "relic.damage_dealt",
        "relic.distance",
        "relic.extra_draw",
        "relic.extra_start_hand",
        "relic.hand_limit",
        "relic.peach_heal",
        # script-batch-2 票 02（ADR-041）：孙子兵法只在剧本层开兵法槽，引擎侧无效果。
        "relic.sunzi_bingfa",
    }, "七条遗物（M7 票 26 + script-batch-2 票 02）：载体 RELIC、id 走 relic.* 前缀"
    assert npc_skills == {"npc.fury", "npc.guard", "npc.swift", "npc.wrath"}, (
        "四条 NPC 技能（M7 票 27）：载体 NPC、id 走 npc.* 前缀、只授敌方座位"
    )
    assert {
        "hero.guanyu.wusheng",
        "hero.zhaoyun.longdan",
        "hero.daqiao.guose",
        "hero.huatuo.jijiu",
    } <= heroes, "票 03 的 H 族四条技能已在目录里"


def test_the_new_query_and_action_kinds_round_trip_through_the_journal(tmp_path):
    """v2 报文白名单：``SKILL_ACTIVATION`` / ``SELECT_OPTION`` 随询问与行动落盘、可反序列化。"""
    from sgs.engine import dump_journal, read_journal

    other = _cards("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH,), equip=(DOUBLE_SWORD,), gender=Gender.MALE),
            SeatSpec(hand=(other,), gender=Gender.FEMALE),
        ],
        deck=_deck_excluding(SLASH, DOUBLE_SWORD, other),
        turn_seat=0,
    )

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        if query.kind == "SKILL_ACTIVATION":
            return _find(query, lambda action: isinstance(action, ActivateSkill))
        return None

    def defender(query):
        if query.kind == "DODGE":
            return _find(query, lambda action: isinstance(action, Pass))
        if query.kind == "SELECT_OPTION":
            return _find(query, lambda action: isinstance(action, SelectOption))
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(defender)],
        lambda engine: _use_frame_popped(engine),
    )
    text = engine.journal()
    path = tmp_path / "game.jsonl"
    path.write_text(text, encoding="utf-8")

    assert _has_query(engine, "SKILL_ACTIVATION", skill_id="equip.double_sword")
    assert _has_query(engine, "SELECT_OPTION")
    assert dump_journal(read_journal(path)) == text


# ---------------------------------------------------------------------------
# W4-2：【青龙偃月刀】/【贯石斧】的预发动（清单 + 复合动作）
# ---------------------------------------------------------------------------


def _activation_query_of(engine, skill_id: str):
    return next(
        record.query
        for record in engine.records
        if record.kind == "query"
        and record.query.kind == "SKILL_ACTIVATION"
        and record.query.skill_id == skill_id
    )


def test_green_dragon_preactivation_costs_a_converted_slash_source():
    """清单的一步 = **一张【杀】**；转化来源（【龙胆】的【闪】）以**来源实体牌 id** 出现。

    W4-2 的口径：复合动作的 ``picks`` 是"代价牌 id"，而虚拟【杀】背后没有实体牌——界面
    点的是那张【闪】。故清单候选 / 校验器都用来源 id，效果体拿到的仍是虚拟【杀】。
    """
    dodge_cost = _cards("dodge")[0]
    defender_dodge = _cards("dodge")[1]
    green_dragon = _cards("green_dragon_blade")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH, dodge_cost), equip=(green_dragon,), hero="zhaoyun"),
            SeatSpec(hand=(defender_dodge,)),
        ],
        deck=_deck_excluding(SLASH, dodge_cost, defender_dodge, green_dragon),
        turn_seat=0,
    )
    captured: dict[str, object] = {}

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        if (
            query.kind == "SKILL_ACTIVATION"
            and query.skill_id == "equip.green_dragon_blade"
        ):
            captured["steps"] = tuple(query.preactivation)
            return ActivateSkill(
                skill_id="equip.green_dragon_blade",
                picks=(dodge_cost,),
                answers_seq=query.seq,
            )
        return None

    dodged = {"used": False}

    def defender(query):
        if query.kind == "DODGE" and not dodged["used"]:
            dodged["used"] = True
            return _find(query, lambda action: isinstance(action, UseCard))
        if query.kind == "DODGE":
            return _find(query, lambda action: isinstance(action, Pass))
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(defender)],
        lambda engine: engine.state.player(1).hp < 4,
    )

    steps = captured["steps"]
    assert [step.name for step in steps] == ["card"]
    assert steps[0].zones == (Zone.HAND, Zone.EQUIP), (
        "提供步的区域 = 手牌 ∪ 装备（W4-3 的区域默认；W4 评审处置 C.6 让 zones 与池同源）"
    )
    assert (steps[0].min, steps[0].max) == (1, 1)
    assert set(_step_options(steps[0])) == {str(dodge_cost)}, (
        "【龙胆】把【闪】转成【杀】⇒ 候选是**来源**那张【闪】，不是虚拟牌的负 id"
    )

    assert dodge_cost not in engine.state.player(0).hand, "来源牌真的离手（虚拟【杀】用它当来源）"
    assert engine.state.player(1).hp == 3, "续杀命中"


def _step_options(step) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(option for row in step.pool for option in row.options)
    )


def test_axe_preactivation_costs_exactly_two_cards_as_one_composite():
    """【贯石斧】：清单一步 = 两张牌（手牌 ∪ 装备区）；确认 = 一个复合动作。"""
    extra, extra2 = _cards("peach")[0], _cards("peach")[1]
    dodge = _cards("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH, extra, extra2), equip=(AXE,)),
            SeatSpec(hand=(dodge,)),
        ],
        deck=_deck_excluding(SLASH, extra, extra2, AXE, dodge),
        turn_seat=0,
    )
    captured: dict[str, object] = {}

    def attacker(query):
        if query.kind == "PLAY_PHASE":
            return _slash_use(query, SLASH, 1)
        if query.kind == "SKILL_ACTIVATION" and query.skill_id == "equip.axe":
            captured["steps"] = tuple(query.preactivation)
            captured["hand"] = tuple(card.card_id for card in query.view.self_hand)
            return ActivateSkill(
                skill_id="equip.axe",
                picks=(extra, extra2),
                answers_seq=query.seq,
            )
        return None

    def defender(query):
        if query.kind == "DODGE":
            return _find(query, lambda action: isinstance(action, UseCard))
        return None

    engine = _run(
        state,
        [Scripted(attacker), Scripted(defender)],
        lambda engine: engine.state.player(1).hp < 4,
    )

    steps = captured["steps"]
    assert [step.name for step in steps] == ["card"]
    assert steps[0].zones == (Zone.HAND, Zone.EQUIP)
    assert (steps[0].min, steps[0].max) == (2, 2)
    assert set(_step_options(steps[0])) == {str(card_id) for card_id in captured["hand"]}, (
        "同一局面下池 = **其余牌**（手牌；装备区只剩武器自己）；武器本身被排除"
    )
    assert str(AXE) not in _step_options(steps[0]), "武器本身不能当成本（按装备卡 id 排除）"

    assert engine.state.player(1).hp == 3, "弃两张后此【杀】依然造成伤害"
    assert AXE in engine.state.player(0).equip, "武器本身不能当成本"
    cost_moves = [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and record.reason.value == "DISCARD"
        and record.from_zone is not None
        and record.from_zone.seat == 0
    ]
    assert sorted(
        card.card_id for record in cost_moves for card in record.cards
    ) == sorted((extra, extra2)), "恰好两张手牌当成本"


def test_axe_cannot_pay_with_its_own_equipment_card():
    """【贯石斧】不能弃置**自身**（W4-fix-3 用户裁定，**偏离官方 FAQ**）。

    代价步的池按"这张技能对应的装备卡 id"排除武器本身（不写死牌名）；校验器读同一份
    池 ⇒ 把武器当成本提交会被拒，且零状态改动。
    """
    extra, extra2 = _cards("peach")[0], _cards("peach")[1]
    dodge = _cards("dodge")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH, extra, extra2), equip=(AXE,)),
            SeatSpec(hand=(dodge,)),
        ],
        deck=_deck_excluding(SLASH, extra, extra2, AXE, dodge),
        turn_seat=0,
    )
    def defender(query):
        if query.kind == "DODGE":
            return _find(query, lambda action: isinstance(action, UseCard))
        return None

    def driver(query):
        if query.kind == QueryKind.PLAY_PHASE:
            return _slash_use(query, SLASH, 1)
        return None

    engine = _run(
        state,
        [Scripted(driver), Scripted(defender)],
        lambda running: running.pending is not None
        and running.pending.kind == "SKILL_ACTIVATION"
        and running.pending.skill_id == "equip.axe",
    )
    query = engine.pending
    assert query is not None

    steps = tuple(query.preactivation)
    assert str(AXE) not in _step_options(steps[0]), "清单里也不铺武器自己"

    baseline = json.dumps(engine.state.model_dump(mode="json"), sort_keys=True)
    with pytest.raises(IllegalActionError) as caught:
        engine.submit(
            ActivateSkill(
                skill_id="equip.axe",
                picks=(AXE, extra),  # 武器本身当成本 ⇒ 不合法
                answers_seq=query.seq,
            )
        )

    assert "不在可选范围内" in caught.value.message
    assert json.dumps(engine.state.model_dump(mode="json"), sort_keys=True) == baseline, (
        "拒绝后零状态改动"
    )
    assert engine.pending is query, "询问原样还在"
    rejected = engine.records[-1]
    assert rejected.accepted is False and "预发动校验失败" in rejected.reason
    assert AXE in engine.state.player(0).equip, "拒绝后武器仍装备着"


def test_axe_with_only_its_own_card_plus_one_other_is_never_asked():
    """池排除自身后，"手牌 1 张 + 武器自己"= **付不起** ⇒ 连发动询问都不发。

    【借刀杀人】窗口里斧主用掉唯一一张【杀】后，手里还有 1 张牌、装备区只剩武器自己。
    旧口径（武器可弃自身）池 = 2 ⇒ 会发询问；W4-fix-3 起池 = 1（只有那张手牌）。
    """
    from sgs.state import WindowCause

    borrowed = _cards("borrowed_sword")[0]
    dodge = _cards("dodge")[0]
    extra = _cards("peach")[0]
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH, extra), equip=(AXE,)),
            SeatSpec(hand=(borrowed,)),
            SeatSpec(hand=(dodge,)),
        ],
        deck=_deck_excluding(SLASH, AXE, borrowed, dodge, extra),
        turn_seat=1,
        rule_config=RuleConfig(first_seat=1),
    )

    def _borrowed_user(query):
        if query.kind == "PLAY_PHASE":
            direct = _find(
                query,
                lambda action: isinstance(action, UseCard)
                and action.card.card_id == borrowed
                and action.targets == (0,),
            )
            if direct is not None:
                return direct
            # W5-02b：借刀入口只剩附带指定清单（裸候选已收回）。
            for action in getattr(query, "designation_actions", ()):
                if (
                    isinstance(action, UseCard)
                    and action.card.card_id == borrowed
                    and action.targets == (0,)
                ):
                    return action
        return None

    def _axe_owner(query):
        if getattr(query, "cause", None) is WindowCause.BORROWED_SWORD:
            return _find(
                query,
                lambda action: isinstance(action, UseCard)
                and action.card.type == "slash"
                and action.targets == (2,),
            )
        return None

    engine = _run(
        state,
        [Scripted(_axe_owner), Scripted(_borrowed_user), Scripted(_dodge_driver)],
        lambda engine: SLASH in engine.state.discard,
    )

    assert not _has_query(engine, "SKILL_ACTIVATION", skill_id="equip.axe"), (
        "排除自身后池 = 1（只剩那张手牌）⇒ 付不起 ⇒ 连发动询问都不发"
    )
    assert not _has_query(engine, "SELECT_CARDS"), "没有发动询问 ⇒ 更没有成本步询问"
    assert AXE in engine.state.player(0).equip
    assert extra in engine.state.player(0).hand


# ---------------------------------------------------------------------------
# W4-fix-3：求桃窗口的收口形状（真【桃】可直接点 / 急救只经技能入口）
# ---------------------------------------------------------------------------

JIJIU = "hero.huatuo.jijiu"


def _real_red(type_id: str) -> int:
    return _first_by_color(type_id, black=False)


def test_the_peach_window_offers_only_real_peaches_and_a_hand_peach_rescues():
    """求桃窗口（W4-fix-2 收口后）：候选面 = **真牌**的使用 + 放弃，转化【桃】只经【急救】清单。

    这条同时钉三件事：
    1. 真【桃】在候选里、可被"点手牌"选中（前端 ``PEACH`` 已进 ``HAND_PICK_KINDS``）；
    2. ``legal_actions`` 里**没有**转化【桃】（``virtual_sources`` 非空的使用）；
    3. 选项**不再重复**：同一张牌名 + 同一目标只有一条（旧形状是真桃 + 急救桃两条）。
    """
    real_peach = _real_red("peach")
    red_dodge = _real_red("dodge")
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hand=(SLASH,)),
            SeatSpec(hp=1),
            SeatSpec(hand=(real_peach, red_dodge), hero="huatuo"),
        ],
        deck=_deck_excluding(SLASH, real_peach, red_dodge),
        turn_seat=0,
    )
    captured: dict[str, object] = {}

    def attacker(query):
        if query.kind == QueryKind.PLAY_PHASE:
            return _slash_use(query, SLASH, 1)
        return None

    def huatuo(query):
        """华佗：点手牌【桃】= 选中候选里那条真牌使用（不点急救的转化入口）。"""
        if query.kind != QueryKind.PEACH:
            return None
        captured["query"] = query
        return _find(
            query,
            lambda action: isinstance(action, UseCard)
            and action.card.card_id == real_peach
            and action.targets == (1,),
        )

    engine = _run(
        state,
        [Scripted(attacker), Scripted(None), Scripted(huatuo)],
        lambda running: running.state.player(1).hp == 1
        and real_peach in running.state.discard,
    )

    query = captured["query"]
    assert query.actor == 2, "求桃询问问到回合外的华佗"
    assert query.legal_actions, "候选面不为空"

    uses = [action for action in query.legal_actions if isinstance(action, UseCard)]
    assert [action.card.card_id for action in uses] == [real_peach], (
        "真【桃】是唯一的使用候选（转化【桃】不在候选面）"
    )
    assert all(action.card.type == "peach" and not action.card.is_virtual for action in uses)
    assert not any(
        action.card.is_virtual for action in query.legal_actions if getattr(action, "card", None)
    ), "候选里没有虚拟牌（急救只经技能入口）"
    assert any(isinstance(action, Pass) for action in query.legal_actions), "放弃仍在"

    labels = [
        (action.card.name, tuple(action.targets))
        for action in query.legal_actions
        if isinstance(action, (UseCard, PlayCard))
    ]
    assert len(labels) == len(set(labels)), f"选项不得重复：{labels}"
    assert labels == [("桃", (1,))], "选项 = 一条『使用【桃】→ 座位 1』"

    steps = query.transform_preactivations[JIJIU]
    assert [step.name for step in steps] == ["card"], "急救无目标步（濒死者由窗口固定）"
    assert set(_step_options(steps[0])) == {str(real_peach), str(red_dodge)}, (
        "急救的来源 = 两张红色牌；它只出现在技能清单里，不进候选面"
    )

    assert engine.state.player(1).hp == 1, "真【桃】把濒死者救回 1 点"
    assert real_peach in engine.state.discard, "用掉的是手牌里的那张真【桃】"


# ---------------------------------------------------------------------------
# 询问策略位：B 类（强制生效非牌类）的**目标维度**（table-ux-overhaul 票 02 §4）
# ---------------------------------------------------------------------------


def test_a_forced_skill_with_no_legal_target_is_not_run_and_records_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """强制技能"必选而无合法目标"⇒ 连候选都不造，派发环不跑它。

    判据的声明点是 :attr:`~sgs.skills.catalog.ActivationPlan.mandatory_targets`：空元组 =
    必选而无合法目标 ⇒ :func:`~sgs.skills.catalog.activation_plan` 把它压成
    ``available=False``，:func:`~sgs.skills.catalog._activation_candidates` 因此连候选都不
    产出。与"flow 的目标步 ``"cancel"`` 静默跳过"**行为等价**：记录流逐字节相同
    （``dump_journal`` 对照断言）。两组在表现层也都不出声了（用户 2026-12-13：
    "确认发动、真的成交了才出行"）：取消 / 空转的强制段不再产出一条"I 跑过了"的发动事实
    （``engine.skill_activations``，表现层专用、不进记录流）。

    载体是合成的一条锁定技：真实目录里今天**没有**"强制段 + 必选目标步"的技能（普查：
    ``locked`` / ``Hook.forced`` 的流水线全是无步骤或选项步），故这里按
    ``test_an_unknown_locked_skill_gets_the_effect_without_any_table`` 的同一姿态合成。
    """
    from types import MappingProxyType

    from sgs.engine import dump_journal
    from sgs.skills import CarrierKind, Hook, SkillDef
    from sgs.skills import catalog as catalog_module
    from sgs.skills.catalog import ActivationPlan
    from sgs.skills.flow import PickSeats, SkillFlow

    synthetic = "test.ask02.forced_without_target"

    def _no_target(state, frame, owner, chosen):  # noqa: ANN001 - 与 SeatPool 协议一致
        del state, frame, owner, chosen
        return ()

    def _effect(host, frame, answers):  # noqa: ANN001 - 与 FlowEffect 协议一致
        del host, frame, answers
        return None

    flow = SkillFlow(
        name="test_ask02_forced_without_target",
        steps=(PickSeats(lo=1, hi=1, pool=_no_target, optional=False, key="seat"),),
        effect=_effect,
    )
    definitions = dict(catalog_module.CATALOG)
    definitions[synthetic] = SkillDef(
        skill_id=synthetic,
        locked=True,
        carrier=CarrierKind.HERO,
        # 强制段默认静默（bug-batch 票 06 / R5-③）⇒ 对照组要观察"它真的跑过"就得显式
        # 声明公告；这是本用例的**观察口**，不改变被测判据（必选目标步的门控）。
        hooks=(Hook(Timing.PHASE_DRAW, flow=flow, announce=True),),
    )
    monkeypatch.setattr(catalog_module, "CATALOG", MappingProxyType(definitions))

    def _engine() -> Engine:
        state = build_state(
            pack=PACK,
            seats=[SeatSpec(), SeatSpec()],
            deck=tuple(range(60, 108)),
            turn_seat=0,
            phase=Phase.DRAW,
        )
        state.player(0).granted_skills.append(synthetic)
        return Engine.from_state(state, seed=3)

    def _announced(engine: Engine) -> list[str]:
        return [event.skill_id for event in engine.skill_activations]

    # 对照组：强制段照跑，flow 在必选目标步静默取消 —— 记录流里什么都没有，**发动缓冲
    # 里也没有**（用户 2026-12-13：取消的段不算一次发动）。旧口径在这里会记一条空转公告。
    control = _engine()
    run_until(control, [PassPlayer(), PassPlayer()], lambda e: ran_timing(e, Timing.PHASE_DRAW))
    assert not _announced(control), "取消的强制段不算发动：缓冲必须为空"

    # 新口径：计划声明"必选目标"，此刻无合法目标 ⇒ available=False ⇒ 不跑。
    monkeypatch.setattr(
        catalog_module,
        "ACTIVATION_PLANS",
        MappingProxyType(
            {
                **dict(catalog_module.ACTIVATION_PLANS),
                synthetic: lambda state, frame, instance: ActivationPlan(
                    mandatory_targets=()
                ),
            }
        ),
    )
    gated = _engine()
    run_until(gated, [PassPlayer(), PassPlayer()], lambda e: ran_timing(e, Timing.PHASE_DRAW))

    assert synthetic not in _announced(gated), "必选而无合法目标时不得空跑这条强制技能"
    assert dump_journal(gated.records) == dump_journal(control.records), (
        "行为等价：跳过的是空转，不是任何一条记录（记录流必须逐字节不变）"
    )


# ---------------------------------------------------------------------------
# 技能公告 = 效果级，不是候选级（bug-batch-2026q4 票 06 / spec §1 R5）
# ---------------------------------------------------------------------------


def test_a_bookkeeping_hook_never_announces(monkeypatch: pytest.MonkeyPatch) -> None:
    """`Hook.bookkeeping=True` 的簿记段跑完**绝不**写发动事实（R5-②）。

    判据落在公共面：同一形状的强制钩子声明 ``bookkeeping`` 之后，引擎的发动缓冲
    （:attr:`Engine.skill_activations`，不进记录流）不新增。对照组 = **同一条钩子**去掉
    ``bookkeeping`` 而显式声明 ``announce=True``（R5-③ 的"要公告必须声明"）⇒ 恰好一条，
    证明这条用例观察得到公告、不是恒空。

    票 06 之前 ``bookkeeping`` 只对**面**生效：派发环仍以 ``announce=True`` 跑它，于是
    【凤魄】清理段 / 界吴懿三条记账段这种"只记账"的段每跑一次就闪一次（实机报障）。
    """
    from types import MappingProxyType

    from sgs.skills import CarrierKind, Hook, SkillDef

    bookkeeping_id = "test.announce06.bookkeeping"
    control_id = "test.announce06.control"
    calls: dict[str, int] = {bookkeeping_id: 0, control_id: 0}

    def _definition(skill_id: str, *, bookkeeping: bool) -> SkillDef:
        def _effect(host, frame, *, skill_id=skill_id):  # noqa: ANN001 - handler 协议
            del host, frame
            calls[skill_id] += 1
            return None

        return SkillDef(
            skill_id=skill_id,
            locked=False,
            carrier=CarrierKind.HERO,
            hooks=(
                Hook(
                    Timing.PHASE_DRAW,
                    handler=_effect,
                    forced=True,
                    bookkeeping=bookkeeping,
                    announce=True,
                ),
            ),
        )

    definitions = dict(catalog_module.CATALOG)
    definitions[bookkeeping_id] = _definition(bookkeeping_id, bookkeeping=True)
    definitions[control_id] = _definition(control_id, bookkeeping=False)
    monkeypatch.setattr(catalog_module, "CATALOG", MappingProxyType(definitions))

    def _run(skill_id: str) -> Engine:
        state = build_state(
            pack=PACK,
            seats=[SeatSpec(), SeatSpec()],
            deck=tuple(range(60, 108)),
            turn_seat=0,
            phase=Phase.DRAW,
        )
        state.player(0).granted_skills.append(skill_id)
        engine = Engine.from_state(state, seed=5)
        run_until(
            engine,
            [PassPlayer(), PassPlayer()],
            lambda e: ran_timing(e, Timing.PHASE_DRAW),
        )
        return engine

    bookkeeping = _run(bookkeeping_id)
    assert calls[bookkeeping_id] >= 1, "簿记段必须真的跑过（否则本用例没测到东西）"
    assert [e.skill_id for e in bookkeeping.skill_activations] == [], (
        "簿记段不是一次可见效果：bookkeeping=True ⇒ 一条发动事实都不写"
    )

    control = _run(control_id)
    assert calls[control_id] >= 1, "对照组必须真的跑过"
    assert [e.skill_id for e in control.skill_activations] == [control_id], (
        "同形状但显式 announce=True 的强制段仍要公告一次（对照组证明观察得到公告）"
    )


def test_a_forced_announce_only_hook_is_dispatched_once_and_announced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """票 06 给票 07 的 API 约定：``forced=True`` + 空 handler + ``announce`` 谓词。

    07 会给纯修饰器技能挂"只公告"的钩子（【咆哮】的自有【杀】、【义从】的体力跨 2），
    它们**不做任何事**、只要求"这一帧被派发一次并公告一次"。这条钉住三件事：

    1. 谓词形状就是 ``(state, frame) -> bool``，在候选生成时对该帧求值；
    2. 谓词为真 ⇒ handler 恰好跑一次、发动缓冲恰好一条（不重复、不静默）；
    3. 谓词为假 ⇒ handler 照跑（空操作），但**不公告**——公告与派发解耦。
    """
    from types import MappingProxyType

    from sgs.skills import CarrierKind, Hook, SkillDef

    announced_id = "test.announce06.announce_only_true"
    silent_id = "test.announce06.announce_only_false"
    runs: dict[str, int] = {announced_id: 0, silent_id: 0}

    def _definition(skill_id: str, flag: bool) -> SkillDef:
        def _noop(host, frame, *, skill_id=skill_id):  # noqa: ANN001 - handler 协议
            del host, frame
            runs[skill_id] += 1
            return None

        def _announce(state, frame, *, flag=flag):  # noqa: ANN001 - 只读谓词
            del state, frame
            return flag

        return SkillDef(
            skill_id=skill_id,
            locked=False,
            carrier=CarrierKind.HERO,
            hooks=(
                Hook(
                    Timing.PHASE_DRAW,
                    handler=_noop,
                    forced=True,
                    announce=_announce,
                ),
            ),
        )

    definitions = dict(catalog_module.CATALOG)
    definitions[announced_id] = _definition(announced_id, True)
    definitions[silent_id] = _definition(silent_id, False)
    monkeypatch.setattr(catalog_module, "CATALOG", MappingProxyType(definitions))

    def _run(skill_id: str) -> Engine:
        state = build_state(
            pack=PACK,
            seats=[SeatSpec(), SeatSpec()],
            deck=tuple(range(60, 108)),
            turn_seat=0,
            phase=Phase.DRAW,
        )
        state.player(0).granted_skills.append(skill_id)
        engine = Engine.from_state(state, seed=6)
        run_until(
            engine,
            [PassPlayer(), PassPlayer()],
            lambda e: ran_timing(e, Timing.PHASE_DRAW),
        )
        return engine

    announced = _run(announced_id)
    assert runs[announced_id] == 1, "只公告的强制钩子必须真的被派发一次（空 handler 也算）"
    assert [e.skill_id for e in announced.skill_activations] == [announced_id], (
        "谓词为真 ⇒ 恰好一条公告（不多不少）"
    )

    silent = _run(silent_id)
    assert runs[silent_id] == 1, "谓词为假时钩子照跑（只公告的钩子也是强制段）"
    assert [e.skill_id for e in silent.skill_activations] == [], (
        "谓词为假 ⇒ 不公告：公告与派发解耦，07 的『自己的杀』才能只在自己那一帧飘"
    )

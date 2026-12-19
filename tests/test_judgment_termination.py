"""终止判定（皇甫嵩票 02）：L14 第四时机 + ``Engine.terminate_judgment`` 的机械面。

用户 2026-12-02 的裁定（`issues/02-zhongzhi-panding.md` §0，逐字）要求：

- 终止后**不执行"判定生效后"以及之后的所有时点** ⇒ 天妒 / 颂威这类"生效后"钩子不触发；
- 洛神 / 慧识 / 雷击这类"读判定结果"的技能，**本次判定的结果也不生效**（洛神不能拿这张牌、
  慧识不加体力上限也不能拿牌）；
- **延时类锦囊**被终止 ⇒ 这张锦囊不生效，**仍挂在对应的区域**（闪电不移动到下一个人）。

本文件用一条**合成锁定技**（挂在 ``JUDGE_CARD_EFFECT`` 上，handler 只调
``host.terminate_judgment(frame)``）当"谁在终止"——被解封的时机与终止原语因此各占一个
独立判据，不依赖【讨乱】自己的形状（那条技能的用例住 ``tests/test_hero_yan.py``）。
"""

from __future__ import annotations

from contextlib import contextmanager
from types import MappingProxyType
from typing import Any, Iterator

from sgs.data import ContentPack, Suit, load_content_pack
from sgs.effects import CarrierKind, locate
from sgs.engine import Engine
from sgs.skills import Hook, SkillDef
from sgs.skills import catalog as catalog_module
from sgs.state import EndPhase, FrameKind, Pass, Phase, Query, QueryKind, Zone, ZoneRef
from sgs.timing import Timing

from support import (
    PassPlayer,
    RecordingPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    run_turns,
)

PACK = load_content_pack(deck_profile="standard_108")
INDULGENCE = cards_of_type(PACK, "indulgence")
LIGHTNING = cards_of_type(PACK, "lightning")

TERMINATOR = "hero.fake.terminate_judgment"
"""合成终止技：唯一动作 = 在 ``JUDGE_CARD_EFFECT`` 上终止当前判定。"""

AFTER_EFFECT_HOOK_SKILL = "hero.fake.after_effect"
"""合成"生效后"技：证明终止之后这个时点整段不执行（它只在记录流里留一条自身标记）。"""


def _find_card(
    pack: ContentPack,
    *,
    suit: str | None = None,
    spade_rank_in: tuple[int, int] | None = None,
    exclude: tuple[int, ...] = (),
) -> int:
    for index, card in enumerate(pack.deck.cards):
        if index in exclude:
            continue
        if suit is not None and card.suit.value != suit:
            continue
        if spade_rank_in is not None:
            low, high = spade_rank_in
            if card.suit is not Suit.SPADE or not low <= card.rank <= high:
                continue
        return index
    raise AssertionError("标准 108 张里找不到满足条件的牌")


BLACK = _find_card(PACK, suit="spade", exclude=tuple(INDULGENCE))
NON_HEART = _find_card(PACK, suit="spade", exclude=tuple(INDULGENCE))
SPADE_IN_RANGE = _find_card(PACK, spade_rank_in=(2, 9), exclude=tuple(INDULGENCE))


@contextmanager
def synthetic_skills() -> Iterator[None]:
    """临时注入两条合成技能（``CATALOG`` 替换即让实例缓存整批作废）。"""
    terminate_calls: list[Any] = []

    def terminate(host: Any, frame: Any) -> Any:
        terminate_calls.append(frame.frame_id)
        host.terminate_judgment(frame)
        return None

    def after_effect(host: Any, frame: Any) -> Any:
        del host, frame
        return None

    definitions = {
        TERMINATOR: SkillDef(
            skill_id=TERMINATOR,
            locked=True,
            carrier=CarrierKind.HERO,
            hooks=(Hook(Timing.JUDGE_CARD_EFFECT, handler=terminate),),
        ),
        AFTER_EFFECT_HOOK_SKILL: SkillDef(
            skill_id=AFTER_EFFECT_HOOK_SKILL,
            locked=True,
            carrier=CarrierKind.HERO,
            hooks=(Hook(Timing.JUDGE_CARD_AFTER_EFFECT, handler=after_effect),),
        ),
    }
    saved = catalog_module.CATALOG
    catalog_module.CATALOG = MappingProxyType({**saved, **definitions})
    try:
        yield
    finally:
        catalog_module.CATALOG = saved


def _timings(records: list[Any]) -> list[Timing]:
    return [record.timing for record in records if record.kind == "timing"]


def _first_turn(engine: Engine) -> list[Any]:
    out: list[Any] = []
    for record in engine.records:
        out.append(record)
        if record.kind == "timing" and record.timing is Timing.TURN_AFTER_END:
            break
    return out


def _judge_engine(
    *,
    seat0: SeatSpec,
    deck: tuple[int, ...],
    heroes: tuple[str, ...] = (),
) -> Engine:
    """座位 0 的第一个回合（准备阶段起步）；``seat0.judge`` = 待结算的延时锦囊。"""
    seats = [seat0, SeatSpec()]
    state = build_state(
        pack=PACK,
        seats=seats,
        deck=deck,
        turn_seat=0,
        phase=Phase.PREPARE,
    )
    engine = Engine.from_state(state, seed=1)
    for index, hero in enumerate(heroes):
        engine.grant_skill(index, hero)
    return engine


# ---------------------------------------------------------------------------
# 1. 时点本身：JUDGE_CARD_EFFECT 在「生效前」之后、「生效后」之前
# ---------------------------------------------------------------------------


def test_a_terminated_judgment_skips_the_after_effect_timing_and_discards_the_card() -> None:
    """终止 ⇒ 「生效后」整步不执行，判定牌照常入弃牌堆（否则牌悬在处理区）。"""
    with synthetic_skills():
        engine = _judge_engine(seat0=SeatSpec(hp=4), deck=(BLACK, 20, 21, 22))
        engine.grant_skill(0, TERMINATOR)
        engine.push_frame(
            FrameKind.JUDGE,
            {
                "subject": 0,
                "targets": (0,),
                "source": None,
                "card": None,
                "judge_card": None,
                "use_timing": Timing.PHASE_PREPARE,
                "after": None,
            },
            timing=Timing.JUDGE_ON,
        )
        for _ in range(30):
            if not engine.stack:
                break
            assert engine.pending is None
            engine._step()

    timings = _timings(engine.records)
    assert Timing.JUDGE_CARD_EFFECT in timings, "新时点真的派发了"
    assert Timing.JUDGE_CARD_AFTER_EFFECT not in timings, "终止后「生效后」这个时点不存在"
    assert locate(engine.state, BLACK) == ZoneRef(Zone.DISCARD), "判定牌照常收尾"


def test_the_after_effect_hook_never_fires_after_a_termination() -> None:
    """合成"生效后"技当作天妒 / 颂威的同形替身：终止后一条都不派发。"""
    with synthetic_skills():
        engine = _judge_engine(seat0=SeatSpec(hp=4), deck=(BLACK, 20, 21, 22))
        engine.grant_skill(0, TERMINATOR)
        engine.grant_skill(0, AFTER_EFFECT_HOOK_SKILL)
        engine.push_frame(
            FrameKind.JUDGE,
            {
                "subject": 0,
                "targets": (0,),
                "source": None,
                "card": None,
                "judge_card": None,
                "use_timing": Timing.PHASE_PREPARE,
                "after": None,
            },
            timing=Timing.JUDGE_ON,
        )
        for _ in range(30):
            if not engine.stack:
                break
            assert engine.pending is None
            engine._step()

    assert Timing.JUDGE_CARD_AFTER_EFFECT not in _timings(engine.records)


def test_without_a_terminator_the_after_effect_timing_still_fires() -> None:
    """对照臂：同一局面不挂终止技 ⇒ 三个原有判定时点与「生效后」照旧。"""
    engine = _judge_engine(seat0=SeatSpec(hp=4), deck=(BLACK, 20, 21, 22))
    engine.push_frame(
        FrameKind.JUDGE,
        {
            "subject": 0,
            "targets": (0,),
            "source": None,
            "card": None,
            "judge_card": None,
            "use_timing": Timing.PHASE_PREPARE,
            "after": None,
        },
        timing=Timing.JUDGE_ON,
    )
    for _ in range(30):
        if not engine.stack:
            break
        assert engine.pending is None
        engine._step()

    timings = _timings(engine.records)
    assert Timing.JUDGE_CARD_AFTER_EFFECT in timings
    assert Timing.JUDGE_CARD_EFFECT not in timings, "无载体 ⇒ 惰性派发：连记录都不落"


# ---------------------------------------------------------------------------
# 2. 延时锦囊：不生效、仍挂在判定区（闪电不移动）
# ---------------------------------------------------------------------------


def test_a_terminated_indulgence_does_not_skip_the_play_phase_and_stays_in_place() -> None:
    with synthetic_skills():
        engine = _judge_engine(
            seat0=SeatSpec(hp=4, judge=(INDULGENCE[0],)),
            deck=(NON_HEART, 20, 21, 22),
        )
        engine.grant_skill(0, TERMINATOR)
        run_turns(engine, [PassPlayer(), PassPlayer()], turns=1)

    turn = _first_turn(engine)
    assert Timing.PHASE_PLAY_START in _timings(turn), "判定不生效 ⇒ 不跳过出牌阶段"
    assert locate(engine.state, INDULGENCE[0]) == ZoneRef(Zone.JUDGE, 0), "牌仍挂在判定区"


def test_a_terminated_lightning_takes_no_damage_and_does_not_move_on() -> None:
    with synthetic_skills():
        engine = _judge_engine(
            seat0=SeatSpec(hp=4, judge=(LIGHTNING[0],)),
            deck=(SPADE_IN_RANGE, 20, 21, 22),
        )
        engine.grant_skill(0, TERMINATOR)
        run_turns(engine, [PassPlayer(), PassPlayer()], turns=1)

    turn = _first_turn(engine)
    assert engine.state.player(0).hp == 4, "闪电不造成伤害"
    assert locate(engine.state, LIGHTNING[0]) == ZoneRef(Zone.JUDGE, 0), "闪电不移动到下一个人"
    assert not [
        record
        for record in turn
        if record.kind == "delta" and record.delta_type == "hp_change"
    ]


# ---------------------------------------------------------------------------
# 3. 技能判定：洛神不拿牌、不再问"是否继续"
# ---------------------------------------------------------------------------


class _LuoshenPlayer:
    """座位 0：发动【洛神】；之后一路 ``Pass``（终止后不可能再问"是否继续"）。"""

    def __init__(self) -> None:
        self.repeat_queries: list[Any] = []

    def respond(self, query: Query):
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == "hero.zhenji.luoshen":
            for action in query.legal_actions:
                if getattr(action, "kind", None) == "ActivateSkill":
                    return action
            return next(a for a in query.legal_actions if isinstance(a, Pass))
        if query.kind == QueryKind.SELECT_OPTION:
            self.repeat_queries.append(query)
        if query.kind == QueryKind.PLAY_PHASE:
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def test_luoshen_cannot_take_the_card_and_never_asks_to_continue() -> None:
    """黑桃判定被终止：洛神不能拿这张牌，也不会再问"是否继续"。"""
    with synthetic_skills():
        engine = _judge_engine(
            seat0=SeatSpec(hp=4, hero="zhenji"),
            deck=(BLACK, 20, 21, 22, 23, 24),
        )
        engine.grant_skill(0, TERMINATOR)
        player = _LuoshenPlayer()
        run_turns(engine, [player, PassPlayer()], turns=1)

    turn = _first_turn(engine)
    assert [t for t in _timings(turn) if t is Timing.JUDGE_CARD_EFFECT], "判定确实被终止"
    assert not player.repeat_queries, "没有继续问「是否继续」"
    assert locate(engine.state, BLACK) == ZoneRef(Zone.DISCARD), "判定牌不进洛神手牌"


# ---------------------------------------------------------------------------
# 4. 技能侧收尾分支：刚烈（读 `judgment_terminated`；少了它会白打 1 点伤害）
# ---------------------------------------------------------------------------


class _GangliePlayer:
    """伤害来源座位的脚本：一路 ``Pass``；【刚烈】的选项询问只记账（终止后不该出现）。"""

    def __init__(self) -> None:
        self.options: list[Any] = []

    def respond(self, query: Query):
        if query.kind == QueryKind.SELECT_OPTION and str(query.skill_id).startswith("ganglie"):
            self.options.append(query)
        if query.kind == QueryKind.SKILL_ACTIVATION and str(query.skill_id).startswith(
            "hero.xiahoudun.ganglie"
        ):
            for action in query.legal_actions:
                if getattr(action, "kind", None) == "ActivateSkill":
                    return action
                if isinstance(action, Pass):
                    return action
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def test_ganglie_takes_no_damage_and_asks_nothing_when_its_judgment_is_terminated() -> None:
    """终止 ⇒【刚烈】的"不为红桃"不成立：既不问二选一，也不白打来源 1 点伤害。

    少了技能侧那支 ``judgment_terminated``，判不出花色会被读成"不是红桃"——一次被终止的
    判定反而让来源掉 1 点（或被迫弃两张牌），这是本票最危险的一处静默错。
    """
    channel = cards_of_type(PACK, "slash")[0]
    specs = [SeatSpec(hand=()), SeatSpec(hero="xiahoudun")]
    used = {BLACK, channel}
    deck = tuple(index for index in range(len(PACK.deck.cards)) if index not in used)
    with synthetic_skills():
        state = build_state(
            pack=PACK,
            seats=specs,
            deck=(BLACK, *deck),
            processing=(channel,),
        )
        engine = Engine.from_state(state, seed=7)
        engine.grant_skill(1, TERMINATOR)
        engine.push_frame(
            FrameKind.DAMAGE,
            {
                "source": 0,
                "targets": (1,),
                "card": state.card(channel),
                "use_timing": Timing.PHASE_PLAY_IDLE,
                "target": 1,
                "channel": state.card(channel),
                "nature": "NORMAL",
                "chain": False,
                "amount": 1,
            },
            timing=Timing.DAMAGE_DEAL,
        )
        # 两个座位都用同一个脚本：座位 1 是夏侯惇（要答"是否发动"），座位 0 是来源
        # （只有终止失效时才会收到"弃两张 / 受 1 点"的二选一）。
        players = [_GangliePlayer(), _GangliePlayer()]
        source = players[0]
        for _ in range(2_000):
            if engine.pending is None and not engine.stack:
                break
            if engine.pending is None:
                engine._step()
                if engine.finished:
                    break
                continue
            query = engine.pending
            engine.submit(players[query.actor].respond(query))

    assert engine.state.player(1).hp == 3, "伤害本身照常扣血（刚烈不救自己）"
    assert source.options == [], "终止 ⇒ 不问「弃两张 / 受 1 点」"
    assert engine.state.player(0).hp == 4, "终止 ⇒ 来源不掉血"
    assert Timing.JUDGE_CARD_EFFECT in _timings(engine.records), "这次判定确实被终止"


# ---------------------------------------------------------------------------
# 5. 转化延时锦囊（【国色】）：判定被终止、牌回判定区后 virtual_judge 映射不能丢
# ---------------------------------------------------------------------------


def test_a_terminated_transformed_delayed_trick_keeps_its_virtual_identity() -> None:
    """终止判定把**转化**延时锦囊放回判定区 ⇒ ``virtual_judge`` 映射要跟着回来。

    回归（2026-12-19；`ai-v18-pilot2` 票 02 的 600 副扫描在 seed `10735513317523515757`
    发现）：大乔【国色】把【酒】当【乐不思蜀】放进判定区；皇甫嵩【讨乱】终止这次判定后
    牌回判定区，`virtual_judge` 映射却被离开判定区那一步清掉 ⇒ 下一次判定把实体【酒】当
    延时锦囊结算（`resolve_wine` 的 `source=None` → `state.player(None)` TypeError）。

    这里用 `standard_ex_160` 的【酒】+ 合成终止技复现同一形状（**来源牌就是判定区那张实体
    【酒】**，与真实【国色】一致）：跑过座位 0 的第二轮判定，断言牌仍在判定区且映射仍指向
    这张【乐不思蜀】（修前第二轮判它就抛 TypeError）。
    """
    from sgs.data import load_content_pack as _load_pack
    from sgs.skills.virtual import transformed_card

    pack = _load_pack(deck_profile="standard_ex_160")
    wine = cards_of_type(pack, "wine")[0]
    with synthetic_skills():
        state = build_state(
            pack=pack,
            seats=[SeatSpec(hp=4, judge=(wine,)), SeatSpec(hp=4)],
            deck=deck_excluding(pack, wine),
            turn_seat=0,
            phase=Phase.PREPARE,
        )
        product = transformed_card(state, (wine,), "indulgence")
        assert product.virtual_sources == (wine,), "产物来源 = 判定区那张实体牌（真实【国色】场景）"
        state.virtual_judge[wine] = product
        engine = Engine.from_state(state, seed=1)
        engine.grant_skill(0, TERMINATOR)
        # 两席：座 0 第一回合 → 座 1 回合 → 座 0 第二回合（同一张判定区的牌再判一次）。
        run_turns(engine, [PassPlayer(), PassPlayer()], turns=3)

    assert locate(engine.state, wine) == ZoneRef(Zone.JUDGE, 0), "终止后牌仍挂在判定区"
    effective = engine.state.virtual_judge.get(wine)
    assert effective is not None and effective.type == "indulgence", (
        "转化延时锦囊的 virtual_judge 映射必须跟着牌回到判定区（否则下一轮按实体【酒】结算）"
    )
    assert effective.virtual_sources == (wine,), "恢复的映射仍指向同一张来源实体牌"

"""skills-voice 票 02：8 条"纯修饰器"技能的**只公告钩子** + 整军变体。

背景（`.scratch/skills-voice/spec.md` §1 Q9 / Q12、票面 `02-modifier-anchors.md`）：

- 这 8 条（无双×2 / 肉林 / 空城×2 / 公清 / 救援 / 咆哮）今天**一条事件都不产**——它们是纯
  ``Modifier``，从不进派发环；可它们有台词素材；
- 用户口径是"**只有真的产生效果时才亮/响**"（肉林对男性不响、公清没改数值不响、救援不是它
  加的不响）⇒ 判据必须是**修饰器自己的那个条件**，不能是"修饰器被求值了"；
- 所以每条技能挂一条**只公告钩子**：空 handler + ``forced=True`` + ``announce=True`` +
  自校 ``condition``（范式 = 界张飞【咆哮】`limits.py`）。

本文件的纪律：**每条都成对写**——"命中"证明谓词不是恒假的假绿，"不命中"证明修饰器没生效时
不响。谓词的读法一律走**真的派发**（``sgs.skills.dispatch_timing``）+ 真的引擎（
``Engine.from_state``），故判据不生效时连候选都不建；只有空城那几条"边沿"用例需要直接喂
合成帧（引擎不可能产生"手牌已空又有一张手牌离开"的移动）。

整军（``hero.huangfusong.zhengjun``）不在 8 条里：它的锚点是**整肃判定出结果那一刻**，
带 ``variant``（``成功`` / ``失败``）——失败时奖励段根本不跑，故不能挂在奖励段上。
"""

from __future__ import annotations

import pytest

from support import SeatSpec, build_state, cards_of_type

from sgs.data import (
    Gender,
    Identity,
    Kingdom,
    SkillType,
    load_content_pack,
)
from sgs.engine import Engine
from sgs.resolution import Frame
from sgs.skills import CATALOG, dispatch_timing
from sgs.skills.move_after import MOVE_EVENT_KEY, MoveEvent
from sgs.skills.zhengsu import (
    ZHENGJUN,
    ZHENGJUN_FAILURE_VARIANT,
    ZHENGJUN_MARK,
    ZHENGJUN_SUCCESS_VARIANT,
    new_marker,
    note_use,
)
from sgs.state import FrameKind, MoveReason, Zone, ZoneRef
from sgs.timing import Timing

PACK = load_content_pack(deck_profile="basic_53")
PACK_108 = load_content_pack(deck_profile="standard_108")
"""【决斗】只在 108 张档里；其余用例统一走 53 张切片（与各武将单测同一档）。"""
SLASHES = cards_of_type(PACK, "slash")
PEACH = cards_of_type(PACK, "peach")[0]

WUSHUANG = "hero.lvbu.wushuang"
JIE_WUSHUANG = "hero.jie_lvbu.wushuang"
ROULIN = "hero.dongzhuo_mobile.roulin"
GONGQING = "hero.panjun.gongqing"
JIUYUAN = "hero.sunquan.jiuyuan"
PAOXIAO = "hero.zhangfei.paoxiao"
KONGCHENG = "hero.zhugeliang.kongcheng"
JIE_KONGCHENG = "hero.jie_zhugeliang.kongcheng"

ANNOUNCE_ONLY_TIMINGS: dict[str, Timing] = {
    WUSHUANG: Timing.USE_AFTER_DESIGNATE_TARGET,
    JIE_WUSHUANG: Timing.USE_AFTER_DESIGNATE_TARGET,
    ROULIN: Timing.USE_AFTER_DESIGNATE_TARGET,
    GONGQING: Timing.DAMAGE_TAKE,
    JIUYUAN: Timing.RECOVER_VALUE,
    PAOXIAO: Timing.USE_ON_USE,
    KONGCHENG: Timing.MOVE_AFTER,
    JIE_KONGCHENG: Timing.MOVE_AFTER,
}
"""8 条修饰器技能 → 它们那条只公告钩子的时机（票面逐条点名的锚点）。"""


# ---------------------------------------------------------------------------
# 合成局面 / 派发小工具
# ---------------------------------------------------------------------------


def _deck(*used: int) -> tuple[int, ...]:
    """牌堆序去掉已经发到座位上的牌（与各武将单测同一写法）。"""
    return tuple(card_id for card_id in range(len(PACK.deck.cards)) if card_id not in used)


def _engine(
    seats: list[SeatSpec], *, turn_seat: int = 0, deck=None, seed: int = 1, pack=None
):
    pack = PACK if pack is None else pack
    state = build_state(
        pack=pack,
        seats=seats,
        deck=tuple(range(len(pack.deck.cards))) if deck is None else deck,
        turn_seat=turn_seat,
    )
    return Engine.from_state(state, seed=seed)


def _dispatch(engine: Engine, timing: Timing, *, kind: FrameKind, **data) -> Frame:
    """在合成帧上派发一个时机（真的走派发环 + 真的引擎缓冲）。"""
    frame = Frame(kind=kind, data=dict(data))
    dispatch_timing(engine, frame, timing)
    return frame


def _announced(engine: Engine) -> list[tuple[str, str | None]]:
    """发动缓冲里的 ``(技能 id, 变体)``（公告不进记录流，只在这里看得到）。"""
    return [(event.skill_id, event.variant) for event in engine.skill_activations]


def _use_frame(engine: Engine, *, source: int, card, targets=()) -> None:
    """一次"使用牌"的 ``USE`` 帧载荷（``source`` / ``card`` / ``targets`` 三件事实）。"""
    _dispatch(
        engine,
        Timing.USE_ON_USE,
        kind=FrameKind.USE,
        source=source,
        card=engine.state.card(card),
        targets=tuple(targets),
    )


# ---------------------------------------------------------------------------
# ① 声明形状：每条都是"空 handler + forced + announce + condition"
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("skill_id", sorted(ANNOUNCE_ONLY_TIMINGS))
def test_each_modifier_skill_carries_exactly_one_announce_only_hook(skill_id):
    """8 条各**恰好一条**只公告钩子，且形态与票面逐字一致（空 handler / forced / announce）。

    "空 handler"是硬要求：公告由派发环落**帧外缓冲**，handler 自己一个字都不许做——否则
    "只公告"就会偷偷混进规则结算。这里**真的调用一次**它（``handler(None, None)``）来证明
    它既不读 host 也不读 frame。
    """
    definition = CATALOG[skill_id]
    hooks = definition.hooks

    assert len(hooks) == 1, f"{skill_id} 只许有那一条只公告钩子"
    hook = hooks[0]
    assert hook.timing is ANNOUNCE_ONLY_TIMINGS[skill_id]
    assert hook.forced is True, "不问「是否发动」：修饰器没有发动形态"
    assert hook.announce is True, "公告由 `announce` 这一个声明承担"
    assert hook.condition is not None, "必须自校「真的生效」，不能求值即响"
    assert hook.flow is None and hook.handler is not None, "只公告钩子的形状 = 空 handler"
    assert hook.handler(None, None) is None, "空实现：不碰 host / frame"


@pytest.mark.parametrize("skill_id", sorted(ANNOUNCE_ONLY_TIMINGS))
def test_the_announce_only_hook_leaves_the_modifiers_untouched(skill_id):
    """加公告**不碰规则**：每条技能的修饰器挂点与改造前逐点相同（判据只有回调自己）。"""
    from sgs.effects import ModifierPoint

    points = {modifier.point for modifier in CATALOG[skill_id].modifiers}
    expected = {
        WUSHUANG: {ModifierPoint.RESPONSE_COUNT},
        JIE_WUSHUANG: {ModifierPoint.RESPONSE_COUNT},
        ROULIN: {ModifierPoint.RESPONSE_COUNT},
        GONGQING: {ModifierPoint.DAMAGE_CAP, ModifierPoint.DAMAGE_TAKE_AMOUNT},
        JIUYUAN: {ModifierPoint.RECOVER_AMOUNT},
        PAOXIAO: {ModifierPoint.COUNT_LIMIT},
        KONGCHENG: {ModifierPoint.TARGET_POOL},
        JIE_KONGCHENG: {ModifierPoint.TARGET_POOL},
    }[skill_id]
    assert points == expected
    assert CATALOG[skill_id].locked is True, "8 条都是锁定技（不问「是否发动」）"


# ---------------------------------------------------------------------------
# ② 无双：这一次的响应张数真的翻倍了吗
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("skill_id, hero", [(WUSHUANG, "lvbu"), (JIE_WUSHUANG, "jie_lvbu")])
def test_wushuang_announces_when_its_own_slash_doubles_the_response(skill_id, hero):
    """命中：持有者自己用【杀】⇒ 目标的【闪】窗口真的要两张 ⇒ 一条公告（标准 / 界同判据）。"""
    slash = SLASHES[0]
    engine = _engine(
        [SeatSpec(hero=hero), SeatSpec(hero="guanyu"), SeatSpec()],
        deck=_deck(slash),
    )
    _dispatch(
        engine,
        Timing.USE_AFTER_DESIGNATE_TARGET,
        kind=FrameKind.USE,
        source=0,
        card=engine.state.card(slash),
        targets=(1,),
    )

    assert _announced(engine) == [(skill_id, None)]


def test_wushuang_stays_silent_for_another_characters_slash():
    """不命中：别人用的【杀】不归吕布管 ⇒ 0 条（持有者自校）。"""
    slash = SLASHES[0]
    engine = _engine(
        [SeatSpec(hero="lvbu"), SeatSpec(hero="guanyu"), SeatSpec()],
        deck=_deck(slash),
        turn_seat=1,
    )
    _dispatch(
        engine,
        Timing.USE_AFTER_DESIGNATE_TARGET,
        kind=FrameKind.USE,
        source=1,
        card=engine.state.card(slash),
        targets=(2,),
    )

    assert _announced(engine) == []


def test_wushuang_stays_silent_for_a_card_that_is_not_slash_or_duel():
    """不命中：自己用的【桃】不在 ``card_types`` 里 ⇒ 响应张数没变 ⇒ 不响（判族不认人名）。"""
    engine = _engine(
        [SeatSpec(hero="lvbu"), SeatSpec(hero="guanyu"), SeatSpec()],
        deck=_deck(PEACH),
    )
    _use_frame(engine, source=0, card=PEACH)
    _dispatch(
        engine,
        Timing.USE_AFTER_DESIGNATE_TARGET,
        kind=FrameKind.USE,
        source=0,
        card=engine.state.card(PEACH),
        targets=(0,),
    )

    assert _announced(engine) == []


def test_wushuang_announces_when_it_is_the_one_challenged_to_a_duel():
    """命中：**别人对吕布用【决斗】**——牌面"成为其他角色【决斗】的目标后"也要两张 ⇒ 响。

    这一格钉住"判据与修饰器同一个条件"：只写 ``owner == subject`` 的近似判据会漏掉它
    （那一半改的是**对手**的响应张数）。
    """
    duel = cards_of_type(PACK_108, "duel")[0]
    engine = _engine(
        [SeatSpec(hero="lvbu"), SeatSpec(hero="guanyu"), SeatSpec()],
        deck=tuple(
            card_id for card_id in range(len(PACK_108.deck.cards)) if card_id != duel
        ),
        turn_seat=1,
        pack=PACK_108,
    )
    _dispatch(
        engine,
        Timing.USE_AFTER_DESIGNATE_TARGET,
        kind=FrameKind.USE,
        source=1,
        card=engine.state.card(duel),
        targets=(0,),
    )

    assert _announced(engine) == [(WUSHUANG, None)]


def test_wushuang_stays_silent_for_a_duel_between_two_other_characters():
    """不命中：两个**别的**角色在决斗（与吕布无关）⇒ 修饰器不动张数 ⇒ 不响。"""
    duel = cards_of_type(PACK_108, "duel")[0]
    engine = _engine(
        [SeatSpec(hero="lvbu"), SeatSpec(hero="guanyu"), SeatSpec(hero="zhaoyun")],
        deck=tuple(
            card_id for card_id in range(len(PACK_108.deck.cards)) if card_id != duel
        ),
        turn_seat=1,
        pack=PACK_108,
    )
    _dispatch(
        engine,
        Timing.USE_AFTER_DESIGNATE_TARGET,
        kind=FrameKind.USE,
        source=1,
        card=engine.state.card(duel),
        targets=(2,),
    )

    assert _announced(engine) == []


# ---------------------------------------------------------------------------
# ③ 肉林：另一侧真的是女性吗（双向）
# ---------------------------------------------------------------------------


def _roulin_engine(*, dongzhuo_seat_gender, other_gender, source):
    """座位 0 = 董卓移动版，座位 1 = 另一名角色（性别按参数给），``source`` 是这次【杀】的使用者。"""
    slash = SLASHES[1]
    engine = _engine(
        [
            SeatSpec(hero="dongzhuo_mobile", gender=dongzhuo_seat_gender),
            SeatSpec(hero="guanyu", gender=other_gender),
            SeatSpec(),
        ],
        deck=_deck(slash),
        turn_seat=source,
    )
    target = 1 if source == 0 else 0
    _dispatch(
        engine,
        Timing.USE_AFTER_DESIGNATE_TARGET,
        kind=FrameKind.USE,
        source=source,
        card=engine.state.card(slash),
        targets=(target,),
    )
    return engine


def test_roulin_announces_when_dongzhuo_slashes_a_female_character():
    """命中：董卓对**女性**角色出【杀】⇒ 她要两张【闪】⇒ 一条公告。"""
    engine = _roulin_engine(
        dongzhuo_seat_gender=Gender.MALE,
        other_gender=Gender.FEMALE,
        source=0,
    )

    assert _announced(engine) == [(ROULIN, None)]


def test_roulin_stays_silent_when_dongzhuo_slashes_a_male_character():
    """不命中：**对男性出【杀】**⇒ 修饰器没改张数 ⇒ 0 条（票面验收表第一行）。"""
    engine = _roulin_engine(
        dongzhuo_seat_gender=Gender.MALE,
        other_gender=Gender.MALE,
        source=0,
    )

    assert _announced(engine) == []


def test_roulin_announces_when_a_female_character_slashes_dongzhuo():
    """命中：**女性角色对董卓出【杀】**（双向判据的另一半）⇒ 一条公告。"""
    engine = _roulin_engine(
        dongzhuo_seat_gender=Gender.MALE,
        other_gender=Gender.FEMALE,
        source=1,
    )

    assert _announced(engine) == [(ROULIN, None)]


def test_roulin_stays_silent_when_a_male_character_slashes_dongzhuo():
    """不命中：男角色对董卓出【杀】⇒ 另一侧不是女性 ⇒ 0 条。"""
    engine = _roulin_engine(
        dongzhuo_seat_gender=Gender.MALE,
        other_gender=Gender.MALE,
        source=1,
    )

    assert _announced(engine) == []


# ---------------------------------------------------------------------------
# ④ 公清：这一次伤害的数值真的被改了吗
# ---------------------------------------------------------------------------


def _gongqing_engine(*, attack_range_bonus: int, amount: int, source: int = 0):
    engine = _engine(
        [SeatSpec(hero="guanyu"), SeatSpec(hero="panjun", hp=4), SeatSpec()],
    )
    engine.state.player(source).attack_range_bonus = attack_range_bonus
    _dispatch(
        engine,
        Timing.DAMAGE_TAKE,
        kind=FrameKind.DAMAGE,
        source=source,
        target=1,
        targets=(1,),
        amount=amount,
        channel=engine.state.card(SLASHES[0]),
        nature=None,
    )
    return engine


def test_gongqing_announces_when_the_range_caps_a_multi_point_damage():
    """命中：来源攻击范围 1 < 3 且伤害 2 点 ⇒ 封顶真的把它压成 1 ⇒ 一条公告。"""
    assert _announced(_gongqing_engine(attack_range_bonus=0, amount=2)) == [(GONGQING, None)]


def test_gongqing_stays_silent_when_the_cap_would_not_change_the_number():
    """不命中：范围 < 3 但伤害本来就只有 1 点 ⇒ ``min(1, 1)`` 没改数值 ⇒ 0 条。"""
    assert _announced(_gongqing_engine(attack_range_bonus=0, amount=1)) == []


def test_gongqing_stays_silent_at_exactly_range_three():
    """不命中：来源攻击范围**恰恰 3** ⇒ 两支都不成立（票面验收表「距离 3 ⇒ 0 条」）。"""
    assert _announced(_gongqing_engine(attack_range_bonus=2, amount=2)) == []


def test_gongqing_announces_when_the_range_adds_one():
    """命中：来源攻击范围 4 > 3 ⇒ 加式恒定 +1 ⇒ 一条公告（哪怕伤害只有 1 点）。"""
    assert _announced(_gongqing_engine(attack_range_bonus=3, amount=1)) == [(GONGQING, None)]


def test_gongqing_stays_silent_when_someone_else_takes_the_damage():
    """不命中：挨打的不是潘濬 ⇒ 修饰器不改这一帧（``owner != target``）⇒ 0 条。"""
    engine = _engine(
        [SeatSpec(hero="guanyu"), SeatSpec(hp=4), SeatSpec(hero="panjun")],
    )
    _dispatch(
        engine,
        Timing.DAMAGE_TAKE,
        kind=FrameKind.DAMAGE,
        source=0,
        target=1,
        targets=(1,),
        amount=2,
        channel=engine.state.card(SLASHES[0]),
        nature=None,
    )

    assert _announced(engine) == []


# ---------------------------------------------------------------------------
# ⑤ 救援：这一次回复真的是它加的那 1 点吗
# ---------------------------------------------------------------------------


def _jiuyuan_engine(*, source: int = 0, rescuer_kingdom=Kingdom.WU, extra_bonus: bool = False):
    """座位 1 = 主公孙权（吴），座位 0 = 用【桃】的那个人（势力按参数给）。"""
    engine = _engine(
        [
            SeatSpec(kingdom=rescuer_kingdom),
            SeatSpec(
                hero="sunquan",
                hp=2,
                kingdom=Kingdom.WU,
                identity=Identity.LORD,
            ),
            SeatSpec(),
        ],
        deck=_deck(PEACH),
    )
    if extra_bonus:
        # 链上**还有**一条 +1（遗物【桃】回复 +1）：救援只认自己那一条，不重复记。
        engine.state.player(0).granted_skills.append("relic.peach_heal")
    _dispatch(
        engine,
        Timing.RECOVER_VALUE,
        kind=FrameKind.RECOVER,
        source=source,
        targets=(1,),
        card=engine.state.card(PEACH),
        amount=1,
    )
    return engine


def test_jiuyuan_announces_when_a_wu_character_peaches_sunquan():
    """命中：其他吴势力角色对孙权用【桃】⇒ 回复量 +1 ⇒ 一条公告。"""
    assert _announced(_jiuyuan_engine()) == [(JIUYUAN, None)]


def test_jiuyuan_stays_silent_for_a_non_wu_rescuer():
    """不命中：非吴势力角色用【桃】⇒ ``same_kingdom`` 假 ⇒ 0 条。"""
    assert _announced(_jiuyuan_engine(rescuer_kingdom=Kingdom.SHU)) == []


def test_jiuyuan_stays_silent_when_sunquan_peaches_himself():
    """不命中：孙权**自己**对自己用【桃】（「其他吴势力角色」的"其他"）⇒ 0 条。"""
    assert _announced(_jiuyuan_engine(source=1)) == []


def test_jiuyuan_announces_once_even_when_another_bonus_is_on_the_chain():
    """命中且不重复：别人也 +1（遗物）⇒ 仍只有**救援那一条**（判据只问自己的回调）。"""
    assert _announced(_jiuyuan_engine(extra_bonus=True)) == [(JIUYUAN, None)]


def test_jiuyuan_silence_when_the_recovery_is_not_a_peach():
    """不命中：不是【桃】（例如【桃园结义】一类的回复）⇒ 牌名闭集不命中 ⇒ 0 条。"""
    engine = _engine(
        [
            SeatSpec(kingdom=Kingdom.WU),
            SeatSpec(
                hero="sunquan",
                hp=2,
                kingdom=Kingdom.WU,
                identity=Identity.LORD,
            ),
            SeatSpec(),
        ],
    )
    _dispatch(
        engine,
        Timing.RECOVER_VALUE,
        kind=FrameKind.RECOVER,
        source=0,
        targets=(1,),
        card=None,
        amount=1,
    )

    assert _announced(engine) == []


# ---------------------------------------------------------------------------
# ⑥ 咆哮（标准张飞）：自己使用【杀】族时播（照界张飞那一条，同一个谓词对象）
# ---------------------------------------------------------------------------


def test_paoxiao_announces_on_its_own_slash():
    """命中：张飞自己用【杀】⇒ 次数上限被抬（与【咆哮】修饰器同一个条件）⇒ 一条公告。"""
    slash = SLASHES[0]
    engine = _engine(
        [SeatSpec(hero="zhangfei", hand=(slash,)), SeatSpec(hp=4), SeatSpec()],
        deck=_deck(slash),
    )
    _use_frame(engine, source=0, card=slash, targets=(1,))

    assert _announced(engine) == [(PAOXIAO, None)]


def test_paoxiao_stays_silent_for_another_characters_slash():
    """不命中：别人用【杀】⇒ ``ctx.owner != ctx.subject``，上限没被抬 ⇒ 0 条。"""
    slash = SLASHES[0]
    engine = _engine(
        [SeatSpec(hero="zhangfei"), SeatSpec(hero="guanyu", hand=(slash,)), SeatSpec()],
        deck=_deck(slash),
        turn_seat=1,
    )
    _use_frame(engine, source=1, card=slash, targets=(0,))

    assert _announced(engine) == []


def test_paoxiao_stays_silent_for_a_non_slash_card():
    """不命中：自己用【桃】⇒ 不在【杀】族里 ⇒ 0 条。"""
    engine = _engine(
        [SeatSpec(hero="zhangfei"), SeatSpec(hp=2), SeatSpec()],
        deck=_deck(PEACH),
    )
    _use_frame(engine, source=0, card=PEACH, targets=(0,))

    assert _announced(engine) == []


def test_paoxiao_and_jie_paoxiao_share_one_predicate_object():
    """标准 / 界【咆哮①】**逐字同义** ⇒ 两条声明共用同一个条件对象（不是两份抄写）。"""
    standard = [hook for hook in CATALOG[PAOXIAO].hooks if hook.condition is not None]
    jie = [
        hook
        for hook in CATALOG["hero.jie_zhangfei.paoxiao"].hooks
        if hook.condition is not None and hook.announce is True
    ]
    assert len(standard) == 1 and len(jie) == 1
    assert standard[0].condition is jie[0].condition


# ---------------------------------------------------------------------------
# ⑦ 空城：手牌 **非空 → 空** 的那一次（边沿，不是"当前为空"）
# ---------------------------------------------------------------------------


def _kongcheng_engine(hero: str, *, hand: tuple[int, ...]):
    used = tuple(hand)
    return _engine(
        [SeatSpec(hero=hero, hand=used), SeatSpec(), SeatSpec()],
        deck=_deck(*used),
    )


@pytest.mark.parametrize("skill_id, hero", [(KONGCHENG, "zhugeliang"), (JIE_KONGCHENG, "jie_zhugeliang")])
def test_kongcheng_announces_when_the_hand_goes_from_full_to_empty(skill_id, hero):
    """命中：手牌 1 → 0（弃牌阶段的帧外移动）⇒ 一条公告（标准 / 界同判据）。"""
    hand = (SLASHES[0],)
    engine = _kongcheng_engine(hero, hand=hand)
    engine.move_in_frame(
        None,
        engine.state.refs(hand),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=0,
    )

    assert engine.state.player(0).hand == []
    assert _announced(engine) == [(skill_id, None)]


def test_kongcheng_stays_silent_when_the_hand_does_not_become_empty():
    """不命中：手牌 2 → 1（没变空）⇒ 0 条——判据是**边沿**，不是"这次移动"本身。"""
    hand = (SLASHES[0], SLASHES[2])
    engine = _kongcheng_engine("zhugeliang", hand=hand)
    engine.move_in_frame(
        None,
        engine.state.refs((hand[0],)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=0,
    )

    assert len(engine.state.player(0).hand) == 1
    assert _announced(engine) == []


def test_kongcheng_stays_silent_when_another_characters_hand_is_emptied():
    """不命中：**别人**的手牌变空 ⇒ 0 条（持有者自校：移动的来源区不是我）。"""
    other_hand = (SLASHES[0],)
    engine = _kongcheng_engine("zhugeliang", hand=())
    engine.state.deck = tuple(
        card_id for card_id in engine.state.deck if card_id not in other_hand
    )
    engine.state.player(1).hand = list(other_hand)
    engine.move_in_frame(
        None,
        engine.state.refs(other_hand),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=1,
        actor=1,
    )

    assert engine.state.player(1).hand == []
    assert _announced(engine) == []


def test_kongcheng_is_silent_when_the_hand_was_already_empty():
    """不命中（边沿的反面）：手牌**本来就是 0**，再来一条"从我手牌区离开"的空载荷 ⇒ 0 条。

    引擎不会产生"手牌已空却还有牌离开"的移动（``move_card`` 拒绝空批），故这里直接喂
    合成的移动载荷：这正是"已经为 0 时再判空不许重复记"那一格。
    """
    engine = _kongcheng_engine("zhugeliang", hand=())
    frame = Frame(
        kind=FrameKind.RESOLVE,
        data={
            "source": 0,
            "targets": (),
            "card": None,
            MOVE_EVENT_KEY: MoveEvent(
                cards=(),
                from_zone=ZoneRef(Zone.HAND, 0),
                to_zone=ZoneRef(Zone.DISCARD),
                reason=MoveReason.DISCARD,
                owner=0,
                after_holder=None,
                actor=0,
            ),
        },
    )
    dispatch_timing(engine, frame, Timing.MOVE_AFTER)

    assert _announced(engine) == []


# ---------------------------------------------------------------------------
# ⑧ 整军：整肃判定出结果那一刻 + 变体
# ---------------------------------------------------------------------------


def _zhengjun_engine(*, succeed: bool, turn_seat: int = 0, with_marker: bool = True):
    """座位 0 = 皇甫嵩，身上挂一枚「整肃-变阵」；``succeed`` 决定它已成功 / 未成功。

    「变阵」的成功条件 = 出牌阶段内用过 ≥2 张**同花色**的牌，故成功侧先记两张黑桃的使用。
    """
    state = build_state(pack=PACK, seats=[SeatSpec(hero="huangfusong"), SeatSpec(), SeatSpec()],
                        turn_seat=turn_seat)
    if with_marker:
        marker = new_marker("zhengjun:bianzhen", source_seat=0, source_skill_id=ZHENGJUN)
        state.player(0).markers = (marker,)
        if succeed:
            spades = [
                card_id
                for card_id, card in enumerate(PACK.deck.cards)
                if card.suit.value == "spade"
            ][:2]
            for card_id in spades:
                note_use(state.player(0), PACK.deck.cards[card_id])
    return Engine.from_state(state, seed=1)


def _discard_end(engine: Engine) -> None:
    _dispatch(
        engine,
        Timing.PHASE_DISCARD_END,
        kind=FrameKind.RESOLVE,
        source=engine.state.turn_seat,
        targets=(),
        card=None,
    )


def test_zhengjun_announces_a_successful_verdict_with_the_success_variant():
    """命中（成功）：整肃判定成功 ⇒ **一条**事件，``variant="成功"``，技能 id = 整军本体。"""
    engine = _zhengjun_engine(succeed=True)
    _discard_end(engine)

    events = [event for event in engine.skill_activations if event.skill_id == ZHENGJUN]
    assert len(events) == 1, "成功只许一条（奖励段不再单独产事件）"
    assert events[0].variant == ZHENGJUN_SUCCESS_VARIANT == "成功"
    assert events[0].seat == 0
    assert events[0].ink is True, "墨字几次台词就几次；本票不碰 ink 轴"


def test_zhengjun_announces_a_failed_verdict_with_the_failure_variant():
    """命中（失败）：整肃没成功 ⇒ 奖励段**根本不跑**，但判定那一刻仍记一条 ``variant="失败"``。"""
    engine = _zhengjun_engine(succeed=False)
    _discard_end(engine)

    events = [event for event in engine.skill_activations if event.skill_id == ZHENGJUN]
    assert len(events) == 1
    assert events[0].variant == ZHENGJUN_FAILURE_VARIANT == "失败"
    assert engine.state.player(0).markers == (), "失败即清（既有行为）：标记当场被移去"


def test_zhengjun_stays_silent_without_a_task():
    """不命中：身上没有整肃标记 ⇒ 没有判定可言 ⇒ 0 条。"""
    engine = _zhengjun_engine(succeed=True, with_marker=False)
    _discard_end(engine)

    assert [event.skill_id for event in engine.skill_activations if event.skill_id == ZHENGJUN] == []


def test_zhengjun_stays_silent_outside_my_discard_phase():
    """不命中：不是我的弃牌阶段结束（判定不归我）⇒ 0 条，且标记保留到我的回合。"""
    engine = _zhengjun_engine(succeed=True, turn_seat=1)
    _discard_end(engine)

    assert [event.skill_id for event in engine.skill_activations if event.skill_id == ZHENGJUN] == []
    assert engine.state.player(0).markers != ()


def test_zhengjun_judgment_hook_is_not_the_reward_segment():
    """形状：整军那条公告不挂在奖励段的条件上——它的条件是"轮到我 + 有这枚标记"。

    失败时奖励段（``_reward_condition_for``）为假、清扫段为真；公告必须**两支都跑**，
    故它是标记定义上**独立的一条**（且排第一，才能在被清扫之前读到判定结果）。
    """
    hooks = CATALOG[ZHENGJUN_MARK].hooks
    assert len(hooks) == 3, "清扫段 / 奖励段 / 整军判定公告"
    assert hooks[0].bookkeeping is True and hooks[0].forced is True
    assert hooks[0].announce is False, "公告由 handler 自己带 variant 落，不走候选级 announce"


# ---------------------------------------------------------------------------
# ⑨ 变体透传：引擎缓冲里的缺省与显式值
# ---------------------------------------------------------------------------


def test_announce_skill_carries_the_variant_into_the_activation_buffer():
    """``Engine.announce_skill(..., variant=...)`` 原样落进 ``SkillActivation.variant``。

    handler 自己算得出变体的那一类（今天的唯一载体 = 整军）走这条入口；缺省 = ``None``
    （不分变体）——老读者看到的是与改造前等价的载荷。
    """
    engine = _engine([SeatSpec(hero="huangfusong"), SeatSpec(), SeatSpec()])
    engine.announce_skill(0, ZHENGJUN, variant=ZHENGJUN_SUCCESS_VARIANT)
    engine.announce_skill(0, ZHENGJUN)

    assert [event.variant for event in engine.skill_activations] == ["成功", None]


def test_skill_definitions_keep_their_original_skill_types():
    """回归护栏：加公告没顺手改技能类型（救援是主公技，其余是普通技）。"""
    for skill_id in (WUSHUANG, ROULIN, GONGQING, PAOXIAO, KONGCHENG):
        assert CATALOG[skill_id].skill_type is SkillType.NORMAL
    assert CATALOG[JIUYUAN].skill_type is SkillType.LORD


# ---------------------------------------------------------------------------
# ⑩ 惰性时机的记录纪律：空城在场**不许**让 MOVE_AFTER 的时机记录出现
# ---------------------------------------------------------------------------


def test_kongcheng_does_not_light_the_move_after_timing_record():
    """空城是**纯表现**提供者 ⇒ 派发照跑，但记录流里**不出现** ``MOVE_AFTER`` 时机记录。

    这是 41-hero-guanxing 那条金的根因（陆逊阵亡后守卫本该为假，空城的钩子把它顶成真、
    于是多落一条记录），故单独留一条盯着：
    ``Hook.announce_only`` ⇒ 「要不要落记录」判据（``move_after_providers``）为假、
    「要不要派发」判据（``move_after_dispatchable``）为真。
    """
    hand = (SLASHES[0],)
    engine = _kongcheng_engine("zhugeliang", hand=hand)
    # 只有空城这一位提供者：局面里没有任何"真效果"的 MOVE_AFTER 技能（无陆逊 / 孙尚香）。
    engine.move_in_frame(
        None,
        engine.state.refs(hand),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=0,
    )

    assert [(event.skill_id, event.variant) for event in engine.skill_activations] == [
        (KONGCHENG, None)
    ], "边沿照样被观察到（派发没被吞）"
    assert [
        record
        for record in engine.records
        if getattr(record, "kind", None) == "timing"
        and record.timing is Timing.MOVE_AFTER
    ] == [], "纯表现提供者不落时机记录（47 条金录像逐字节不变的那一条）"


def test_a_real_move_after_provider_still_records_alongside_kongcheng():
    """反面对照：同一局里还有**真效果**提供者（【连营】）⇒ 时机记录照旧落一条。"""
    hand = (SLASHES[0],)
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hero="zhugeliang", hand=hand), SeatSpec(hero="luxun"), SeatSpec()],
        deck=_deck(*hand),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    engine.move_in_frame(
        None,
        state.refs(hand),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
        actor=0,
    )

    records = [
        record
        for record in engine.records
        if getattr(record, "kind", None) == "timing"
        and record.timing is Timing.MOVE_AFTER
    ]
    # 陆逊的【连营】是**非锁定**技 ⇒ 这一次移动被问一句「是否发动」，问句挂在 MOVE_AFTER 上，
    # 故派发会挂起（`"stay"`）——记录本身已经落了。
    assert len(records) == 1, "有真效果提供者 ⇒ MOVE_AFTER 时机记录照落（M3 既有语义）"
